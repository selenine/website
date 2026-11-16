#!/usr/bin/env python3
"""
ssg.py — minimal static site generator

Usage:
  python ssg.py build          build site → docs/
  python ssg.py serve [port]   build + serve locally (default 8080)
  python ssg.py new "Title"    scaffold a new post

Source layout:
  config.yml                   site metadata + nav
  pages/about.md               static pages
  _posts/YYYY-MM-DD-slug/      post directory
    index.Rmd                  post content (YAML frontmatter + R Markdown)
    figures/                   knitr figure output (auto-generated)
    assets/                    static images, etc.

Markdown extras:
  :::thm Name / :::dfn Name / :::rmk Name
    → amsthm-style blocks (plain / definition / remark), named freely and
      numbered per name: ":::thm Lemma (Pinsker)" → "Lemma 1 (Pinsker)."
  :::pf [Name]                 → proof, "Proof." … ∎
  :::anything                  → <div class="anything"> (content is markdown)
  $...$  and  $$...$$          → rendered by MathJax
  ```lang  fenced code         → syntax-highlighted via Pygments
"""

import datetime
import http.server
import itertools
import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
from html import escape, unescape
from pathlib import Path

import markdown
import yaml
from markdown.extensions import Extension
from markdown.extensions.codehilite import CodeHiliteExtension
from markdown.extensions.fenced_code import FencedCodeExtension
from markdown.extensions.footnotes import FootnoteExtension
from markdown.extensions.md_in_html import MarkdownInHtmlExtension
from markdown.extensions.tables import TableExtension
from markdown.extensions.toc import TocExtension
from markdown.preprocessors import Preprocessor
from pygments.formatters import HtmlFormatter

ROOT = Path(__file__).parent
PAGES_DIR = ROOT / "pages"
THEME_DIR = ROOT / "theme"
OUT_DIR = ROOT / "docs"

# ── CSS ───────────────────────────────────────────────────────────────────────


def load_css():
    path = THEME_DIR / "theme.css"
    if path.exists():
        return path.read_text()
    raise FileNotFoundError("theme/theme.css not found")


# ── Markdown extension: fenced divs (:::class ... :::) ────────────────────────


# Theorem-like environments: class → default name when none is given.
ENV_DEFAULTS = {"thm": "Theorem", "dfn": "Definition", "rmk": "Remark", "pf": "Proof"}


class FencedDivPreprocessor(Preprocessor):
    """Convert :::class\n...\n::: to <div class='class' markdown='1'>...</div>.

    For the environments in ENV_DEFAULTS the rest of the opening line is the
    instance's name, optionally followed by a parenthesised note. Each name
    keeps its own counter, so ":::thm Lemma" twice gives Lemma 1, Lemma 2.
    Proofs are not numbered.
    """

    OPEN = re.compile(r"^:::(\w+)(?:[ \t]+(.*?))?\s*$")
    CLOSE = re.compile(r"^:::\s*$")
    NAME = re.compile(r"^(.*?)\s*(\(.*\))?$")
    # lines that can't take an inline label in front of them
    BLOCK_START = re.compile(r"^(SSGMATH\d+ENDMATH$|```|<|[-+*] |\d+\. |#|>)")

    def run(self, lines):
        self.counts = {}
        return self._convert(lines)

    def _label(self, cls, arg):
        if cls not in ENV_DEFAULTS:
            return ""
        m = self.NAME.match(arg or "")
        name = m.group(1) or ENV_DEFAULTS[cls]
        note = f" {m.group(2)}" if m.group(2) else ""
        if cls == "pf":
            return f"{name}{note}."
        n = self.counts[name] = self.counts.get(name, 0) + 1
        return f"{name} {n}{note}."

    def _prefix(self, lines, label):
        span = f'<span class="env-label">{label}</span>'
        for j, line in enumerate(lines):
            if not line.strip():
                continue
            if self.BLOCK_START.match(line.lstrip()):
                return lines[:j] + [span, ""] + lines[j:]
            return lines[:j] + [f"{span} {line.lstrip()}"] + lines[j + 1 :]
        return [span]

    def _convert(self, lines):
        out, i = [], 0
        while i < len(lines):
            m = self.OPEN.match(lines[i])
            if not m:
                out.append(lines[i])
                i += 1
                continue
            cls = m.group(1)
            label = self._label(cls, m.group(2))
            i += 1
            depth, inner = 1, []
            while i < len(lines):
                if self.OPEN.match(lines[i]):
                    depth += 1
                elif self.CLOSE.match(lines[i]):
                    depth -= 1
                    if depth == 0:
                        i += 1
                        break
                inner.append(lines[i])
                i += 1
            inner = self._convert(inner)
            if label:
                inner = self._prefix(inner, label)
            out += [f'<div class="{cls}" markdown="1">', "", *inner, "", "</div>"]
        return out


class FencedDivExtension(Extension):
    def extendMarkdown(self, md):
        md.preprocessors.register(FencedDivPreprocessor(md), "fenced_div", 175)


# ── Math protection ────────────────────────────────────────────────────────────

_PLACEHOLDER = "SSGMATH{}ENDMATH"


def protect_math(text):
    """Replace LaTeX math with placeholders so markdown can't mangle it."""
    stash = []

    def store_display(m):
        stash.append(m.group(0))
        # Surround display math with blank lines so it becomes its own block.
        # Otherwise the nl2br extension turns the newlines flanking the
        # collapsed placeholder into <br>, forcing a stray line break after
        # every display equation.
        return f"\n\n{_PLACEHOLDER.format(len(stash) - 1)}\n\n"

    def store_inline(m):
        stash.append(m.group(0))
        return _PLACEHOLDER.format(len(stash) - 1)

    text = re.sub(r"\$\$[\s\S]+?\$\$", store_display, text)
    text = re.sub(r"\$[^\$\n]+?\$", store_inline, text)
    return text, stash


def restore_math(html, stash):
    for i, orig in enumerate(stash):
        html = html.replace(_PLACEHOLDER.format(i), orig)
    return html


# ── Markdown rendering ─────────────────────────────────────────────────────────


class LangHtmlFormatter(HtmlFormatter):
    """HtmlFormatter that puts the fence language on <code> (class="language-x")
    so main.js can label the block. Stock Pygments ignores `lang_str`."""

    def __init__(self, lang_str="", **options):
        super().__init__(**options)
        self.lang_str = lang_str

    def _wrap_code(self, inner):
        yield 0, f'<code class="{self.lang_str}">' if self.lang_str else "<code>"
        yield from inner
        yield 0, "</code>"


def make_md():
    return markdown.Markdown(
        extensions=[
            FencedCodeExtension(),
            FencedDivExtension(),
            TableExtension(),
            TocExtension(permalink=False),
            FootnoteExtension(BACKLINK_TEXT="↑"),
            CodeHiliteExtension(
                css_class="codehilite",
                guess_lang=False,
                pygments_lang_class=True,
                pygments_formatter=LangHtmlFormatter,
            ),
            MarkdownInHtmlExtension(),
            "nl2br",
        ]
    )


def render_markdown(text):
    text, stash = protect_math(text)
    md = make_md()
    html = md.convert(text)
    html = restore_math(html, stash)
    return html, md.toc


# ── Rmd support ───────────────────────────────────────────────────────────────


def knit_rmd(rmd_file: Path) -> Path:
    """Run knitr on an .Rmd file and return the path to the output .md file.

    HTML widgets (plotly, leaflet, etc.) are saved as PNG screenshots via
    webshot2 — install it in R with: install.packages('webshot2')
    Figures go into figures/ inside the post directory.
    """
    out_md = rmd_file.parent / (rmd_file.stem + ".knit.md")
    r_script = (
        "knitr::opts_chunk$set("
        "  dev = 'png',"
        "  fig.path = 'figures/',"
        "  screenshot.opts = list(delay = 2)"
        ");"
        f"knitr::knit('{rmd_file.name}', output = '{out_md.name}')"
    )
    result = subprocess.run(
        ["Rscript", "--vanilla", "-e", r_script],
        cwd=rmd_file.parent,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"knitr failed for {rmd_file.name}:\n{result.stderr}")
    text = out_md.read_text()
    out_md.unlink()
    return text


def extract_asides(html: str):
    """Pull <aside>…</aside> and <div class="aside">…</div> out of html.

    Returns (cleaned_html, [aside_html, ...]).
    """
    asides = []

    def _collect(m):
        asides.append(m.group(0))
        return ""

    html = re.sub(r"<aside\b[^>]*>.*?</aside>", _collect, html, flags=re.DOTALL)
    html = re.sub(
        r'<div\s+class=["\']aside["\'][^>]*>.*?</div>',
        _collect,
        html,
        flags=re.DOTALL,
    )
    return html, asides


def wrap_details(html: str) -> str:
    def _replace(m):
        summary = m.group(1)
        body = m.group(2)
        return f'<details>{summary}<div class="details-body">{body}</div></details>'

    return re.sub(
        r"<details\b[^>]*>(.*?</summary>)(.*?)</details>",
        _replace,
        html,
        flags=re.DOTALL,
    )


def number_asides(html: str) -> str:
    counter = [0]

    def _sub(m):
        counter[0] += 1
        n = counter[0]
        return (
            f'<sup class="aside-ref">{n}</sup>'
            f'<span class="aside-note"><span class="aside-num">{n}</span>{m.group(1)}</span>'
        )

    return re.sub(r"<aside\b[^>]*>(.*?)</aside>", _sub, html, flags=re.DOTALL)


_BLOCK_IMG_RE = re.compile(r"<p>\s*(<img\b[^>]*?>)\s*</p>")


def inline_figures(html: str, base_dir: Path) -> str:
    """Turn a standalone block image into a <figure> with a <figcaption> built
    from its alt text, so the caption renders visibly.

    A local .svg marked theme-aware (a `data-themed` attribute on its root) is
    inlined — its markup spliced into the page — so it inherits the page theme
    via style.css. Other images stay as <img> (grayscale diagrams rely on the
    light-mode invert filter, which would be lost if inlined).
    """

    def _repl(m):
        img = m.group(1)
        alt_m = re.search(r'alt="([^"]*)"', img)
        src_m = re.search(r'src="([^"]*)"', img)
        alt = alt_m.group(1) if alt_m else ""
        src = src_m.group(1) if src_m else ""
        caption = f"<figcaption>{alt}</figcaption>" if alt else ""
        media = themed_svg(src, base_dir) or img
        return f'<figure><div class="fig-media">{media}</div>{caption}</figure>'

    return _BLOCK_IMG_RE.sub(_repl, html)


def themed_svg(src, base_dir: Path):
    """Return the markup of a local theme-aware SVG, or None."""
    if not src.lower().endswith(".svg") or src.startswith(
        ("http://", "https://", "//")
    ):
        return None
    svg_path = base_dir / src
    if not svg_path.exists():
        return None
    svg = svg_path.read_text().strip()
    if "data-themed" not in svg:
        return None
    # drop any XML prolog so the markup splices cleanly into HTML
    return re.sub(r"^<\?xml[^>]*\?>\s*", "", svg)


_HEADING_RE = re.compile(r"<h([1-6])([^>]*)>(.*?)</h\1>", re.DOTALL)


def number_sections(html: str, toc: str):
    """Number headings n / n.m / n.m.k, counting from the highest level the
    document actually uses, and mirror the numbers into the TOC links.

    A heading titled "References" is left unnumbered and tagged so the list
    after it gets reference styling.
    """
    levels = [int(m.group(1)) for m in _HEADING_RE.finditer(html)]
    if not levels:
        return html, toc
    top = min(levels)
    counters = [0] * 6
    nums = {}

    def _sub(m):
        level, attrs, inner = int(m.group(1)), m.group(2), m.group(3)
        depth = level - top
        cls = f"sec-{depth + 1}"
        text = re.sub(r"<[^>]+>", "", inner).strip()
        if text.lower() == "references":
            return f'<h{level}{attrs} class="{cls} references">{inner}</h{level}>'
        if depth > 2:
            return f'<h{level}{attrs} class="{cls}">{inner}</h{level}>'
        counters[depth] += 1
        for d in range(depth + 1, 6):
            counters[d] = 0
        num = ".".join(str(c) for c in counters[: depth + 1])
        id_m = re.search(r'id="([^"]*)"', attrs)
        if id_m:
            nums[id_m.group(1)] = num
        return f'<h{level}{attrs} class="{cls}"><span class="secnum">{num}</span>{inner}</h{level}>'

    html = _HEADING_RE.sub(_sub, html)
    toc = re.sub(
        r'<a href="#([^"]+)">',
        lambda m: (
            m.group(0)
            + (
                f'<span class="secnum">{nums[m.group(1)]}</span>'
                if m.group(1) in nums
                else ""
            )
        ),
        toc,
    )
    return html, toc


_CODE_PAIR_RE = re.compile(
    r'(<div class="codehilite"><pre>(?:(?!</pre>).)*</pre>)</div>\s*'
    r'<div class="codehilite"><pre>(?:<span></span>)?<code(?: class="language-text")?>'
    r"((?:(?!</code>).)*)</code></pre></div>",
    re.DOTALL,
)


def mark_knitr_output(html: str) -> str:
    """Fold a knitr output block (every line starts with ##) into the code
    block before it, so the two render as one box."""

    def _merge(m):
        text = unescape(re.sub(r"<[^>]+>", "", m.group(2)))
        lines = [l for l in text.splitlines() if l.strip()]
        if not lines or not all(l.startswith("##") for l in lines):
            return m.group(0)
        return (
            f'{m.group(1)}<pre class="knitr-out"><code>{m.group(2)}</code></pre></div>'
        )

    return _CODE_PAIR_RE.sub(_merge, html)


def mark_attributions(html: str) -> str:
    """Tag a block quote's closing "— Author, Work" paragraph."""

    def _bq(m):
        body = re.sub(
            r"<p>((?:—|&mdash;)(?:(?!</p>).)*</p>)\s*$",
            r'<p class="attribution">\1',
            m.group(1),
            flags=re.DOTALL,
        )
        return f"<blockquote>{body}</blockquote>"

    return re.sub(r"<blockquote>(.*?)</blockquote>", _bq, html, flags=re.DOTALL)


def has_math(text):
    return bool(re.search(r"\$", text))


# ── Frontmatter ───────────────────────────────────────────────────────────────


def parse_frontmatter(text):
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    raw = text[4:end].strip()
    body = text[end + 4 :].lstrip("\n")
    try:
        meta = yaml.safe_load(raw) or {}
    except Exception:
        meta = {}
    return meta, body


# ── Config ────────────────────────────────────────────────────────────────────


def load_config():
    cfg_file = ROOT / "config.yml"
    cfg = {}
    if cfg_file.exists():
        with open(cfg_file) as f:
            cfg = yaml.safe_load(f) or {}
    cfg.setdefault("title", "untitled")
    cfg.setdefault("description", "")
    cfg.setdefault("author", "")
    cfg.setdefault("base_url", "")
    for key in ("role", "abstract", "now", "orcid", "github", "email"):
        cfg.setdefault(key, "")
    cfg.setdefault("kicker", "Notes &amp; essays · mostly machine learning")
    cfg.setdefault("home_posts", 5)
    cfg.setdefault(
        "nav",
        [
            {"text": "writing", "href": "blog.html"},
            {"text": "software", "href": "projects.html"},
            {"text": "about", "href": "about.html"},
        ],
    )
    if cfg.get("cv"):
        cfg["nav"].append({"text": "cv.pdf", "href": cfg["cv"]})
    return cfg


# ── HTML templates ─────────────────────────────────────────────────────────────


def nav_items_html(cfg, root_rel, page_id=""):
    items = ""
    for item in cfg["nav"]:
        href = item["href"]
        current = ' aria-current="page"' if href == f"{page_id}.html" else ""
        if not href.startswith(("http://", "https://", "mailto:")):
            href = root_rel + href
        items += f'<a href="{href}"{current}>{item["text"]}</a>'
    return items


_BASE_TEMPLATE = None


def _load_base_template():
    global _BASE_TEMPLATE
    if _BASE_TEMPLATE is None:
        _BASE_TEMPLATE = (THEME_DIR / "base.html").read_text()
    return _BASE_TEMPLATE


def render_page(
    title, body_html, cfg, root_rel="", math=False, page_id="", head_extra=""
):
    math_snippet = ""
    if math:
        math_snippet = (
            '<script>MathJax={tex:{inlineMath:[["$","$"],["\\\\(","\\\\)"]]},'
            'options:{skipHtmlTags:["script","noscript","style","textarea","pre"]}};</script>'
            '<script id="MathJax-script" async '
            'src="https://cdn.jsdelivr.net/npm/mathjax@3/es5/tex-chtml.js"></script>'
        )
    site_title = cfg["title"]
    full_title = f"{title} — {site_title}" if title != site_title else site_title
    brand = site_title
    year = datetime.date.today().year
    author = cfg.get("author", "")
    footer_left = f"&copy; {year} {author}".strip()
    contacts = []
    if cfg["email"]:
        contacts.append(("mail", f"mailto:{cfg['email']}", cfg["email"]))
    if cfg["github"]:
        contacts.append(("git", f"https://github.com/{cfg['github']}", cfg["github"]))
    if cfg["orcid"]:
        contacts.append(("orcid", f"https://orcid.org/{cfg['orcid']}", cfg["orcid"]))
    footer_links = "".join(
        f'<span class="contact"><span class="contact-key">{k}</span>'
        f'<a href="{href}">{text}</a></span>'
        for k, href, text in contacts
    )
    return (
        _load_base_template()
        .replace("%%TITLE%%", full_title)
        .replace("%%ROOT_REL%%", root_rel)
        .replace("%%MATH%%", math_snippet)
        .replace("%%HEAD_EXTRA%%", head_extra)
        .replace("%%NAV_BRAND%%", brand)
        .replace("%%NAV_ITEMS%%", nav_items_html(cfg, root_rel, page_id))
        .replace("%%BODY%%", body_html)
        .replace("%%FOOTER_LEFT%%", footer_left)
        .replace("%%FOOTER_LINKS%%", footer_links)
        .replace("%%PAGE_ID%%", page_id)
    )


# ── Utilities ─────────────────────────────────────────────────────────────────


# "↗" drawn as SVG: neither site font has the glyph, and the fallback is an emoji.
EXT_ARROW = (
    '<svg class="ext-arrow" aria-hidden="true" width="9" height="9" viewBox="0 0 10 10" '
    'fill="none" stroke="currentColor" stroke-width="1.4"><path d="M2 8L8 2M3.5 2H8V6.5"/></svg>'
)


def body_text(text):
    """Prose of a post source: no frontmatter, no fenced code chunks."""
    _, body = parse_frontmatter(text)
    return re.sub(r"^```.*?^```[ \t]*$", "", body, flags=re.DOTALL | re.MULTILINE)


def read_time(text):
    """Estimate reading time in minutes (200 wpm)."""
    words = len(re.findall(r"\w+", text))
    minutes = max(1, round(words / 200))
    return f"{minutes} min"


def fmt_date(d):
    return d.isoformat() if d.year > 1970 else ""


def cap_first(s):
    s = str(s).strip()
    return s[:1].upper() + s[1:]


def abstract_block(text, anchor=""):
    """An "Abstract." paragraph block; text is markdown (math allowed)."""
    # YAML block scalars keep line breaks, which nl2br would turn into <br>
    text = re.sub(r"(?<!\n)\n(?!\n)", " ", str(text).strip())
    inner, _ = render_markdown(text)
    inner = re.sub(
        r"^\s*<p>", '<p><span class="abstract-label">Abstract.</span> ', inner, count=1
    )
    id_attr = f' id="{anchor}"' if anchor else ""
    return f'<section class="abstract"{id_attr} aria-label="Abstract">{inner}</section>'


def post_row(p, num, href, newest=False):
    """One numbered row: number · title · field · leader · date."""
    title = p["meta"].get("title", p["slug"])
    field = p["meta"].get("field", "")
    date = fmt_date(p["date"])
    cls = "post-row is-newest" if newest else "post-row"
    field_html = f'<span class="row-field">{field}</span>' if field else ""
    return (
        f'<li class="{cls}" data-field="{escape(str(field))}"><a href="{href}">'
        f'<span class="row-num">{num}</span>'
        f'<span class="row-title">{title}</span>{field_html}'
        f'<span class="row-leader" aria-hidden="true"></span>'
        f'<time class="row-date" datetime="{date}">{date}</time>'
        f"</a></li>"
    )


def software_grid(projects):
    items = ""
    for proj in projects:
        name = proj.get("name", "")
        href = proj.get("href", "")
        lang = proj.get("lang", "")
        name_html = f'<a href="{href}">{name}</a>' if href else name
        lang_html = f' <span class="sw-lang">{lang}</span>' if lang else ""
        items += (
            f'<div class="sw-item"><p class="sw-name">{name_html}{lang_html}</p>'
            f'<p class="sw-desc">{proj.get("description", "")}</p></div>'
        )
    return f'<div class="software-grid">{items}</div>'


# ── Post discovery ─────────────────────────────────────────────────────────────


def date_from_slug(slug):
    """Extract date from YYYY-MM-DD-slug or return None."""
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", slug)
    if m:
        try:
            return datetime.date.fromisoformat(m.group(1))
        except ValueError:
            pass
    return None


def find_posts():
    """Return list of post dicts sorted newest first.

    Posts are dated subdirectories inside pages/ (name starts with YYYY-MM-DD).
    """
    posts = []
    if not PAGES_DIR.exists():
        return posts

    for entry in PAGES_DIR.iterdir():
        if not entry.is_dir():
            continue
        slug = entry.name
        if not re.match(r"^\d{4}-\d{2}-\d{2}", slug):
            continue

        rmd_file = entry / "index.Rmd"
        if rmd_file.exists():
            source_file = rmd_file
        else:
            candidates = sorted(entry.glob("*.Rmd"))
            if not candidates:
                continue
            source_file = candidates[0]

        text = source_file.read_text()
        meta, _ = parse_frontmatter(text)

        date = None
        if "date" in meta:
            raw = meta["date"]
            if isinstance(raw, datetime.date):
                date = raw
            else:
                try:
                    date = datetime.date.fromisoformat(str(raw)[:10])
                except ValueError:
                    pass
        if date is None:
            date = date_from_slug(slug) or datetime.date(1970, 1, 1)

        posts.append(
            {
                "slug": slug,
                "path": source_file,
                "dir": source_file.parent,
                "meta": meta,
                "date": date,
                "read_time": read_time(body_text(text)),
            }
        )

    posts.sort(key=lambda p: p["date"], reverse=True)
    return posts


def out_path_for_post(post):
    """Return (out_dir, root_rel) for a post."""
    slug = post["slug"]
    out_dir = OUT_DIR / "posts" / slug
    return out_dir, "../../"


# ── Builders ──────────────────────────────────────────────────────────────────


def build_post(post, cfg, older=None, newer=None):
    text = knit_rmd(post["path"])
    _, body = parse_frontmatter(text)
    meta = post["meta"]

    content_html, toc_html = render_markdown(body)
    content_html = inline_figures(content_html, post["dir"])
    content_html = number_asides(content_html)
    content_html = wrap_details(content_html)
    content_html = mark_knitr_output(content_html)
    content_html = mark_attributions(content_html)
    content_html, toc_html = number_sections(content_html, toc_html)

    title = meta.get("title", post["slug"])
    subtitle = meta.get("description", meta.get("subtitle", ""))
    abstract = meta.get("abstract", "")
    math = has_math(body) or has_math(str(abstract))
    author = meta.get("author", cfg.get("author", ""))
    if isinstance(author, list):
        author = ", ".join(a["name"] if isinstance(a, dict) else a for a in author)
    field = meta.get("field", "")
    kind = str(meta.get("kind", "research note")).strip()
    is_essay = kind.lower() == "essay"

    # ── header: label · title · subtitle · byline · lead figure
    label = " · ".join(cap_first(x) for x in [field, kind] if x)
    cells = []
    if author:
        cells.append(("Author", author, ""))
    affiliation = meta.get("affiliation", cfg.get("affiliation", ""))
    if affiliation:
        cells.append(("Affiliation", affiliation, ""))
    published = " · ".join(x for x in [fmt_date(post["date"]), post["read_time"]] if x)
    cells.append(("Published", published, "mono"))
    if is_essay:
        if field:
            cells.append(("Field", cap_first(field), ""))
    else:
        code = meta.get("code", "")
        if code:
            code_text = re.sub(r"^https?://(www\.)?", "", code).rstrip("/")
        else:
            code, code_text = post["path"].name, post["path"].name
        cells.append(
            (
                "Code",
                f'<a class="code-link" href="{code}">{code_text}{EXT_ARROW}</a>',
                "mono",
            )
        )
    byline = "".join(
        f'<div><dt>{k}</dt><dd class="{c}">{v}</dd></div>'
        if c
        else f"<div><dt>{k}</dt><dd>{v}</dd></div>"
        for k, v, c in cells
    )

    header = '<header class="post-header">'
    if label:
        header += f'<p class="post-label">{label}</p>'
    header += f'<h1 class="post-title">{title}</h1>'
    if subtitle:
        header += f'<p class="post-subtitle">{subtitle}</p>'
    header += f'<dl class="byline" style="--cols: {len(cells)}">{byline}</dl>'
    lead = meta.get("lead_figure", "")
    if lead:
        caption = meta.get("lead_caption", "")
        media = (
            themed_svg(lead, post["dir"])
            or f'<img src="{lead}" alt="{escape(caption)}">'
        )
        header += (
            f'<figure class="lead-figure"><div class="fig-media">{media}</div>'
            f"<figcaption><b>Figure 1.</b> {caption}</figcaption></figure>"
        )
    header += "</header>"

    # ── contents
    if "<li" in toc_html:
        if abstract:
            toc_html = toc_html.replace(
                "<ul>",
                '<ul><li><a href="#abstract"><span class="secnum">0</span>Abstract</a></li>',
                1,
            )
        toc = (
            f'<aside class="post-toc" id="post-toc" aria-label="Contents">'
            f'<p class="toc-label">Contents</p>{toc_html}</aside>'
        )
        toc_toggle = (
            '<button class="toc-toggle" id="toc-toggle" type="button" '
            'aria-controls="post-toc" aria-expanded="false">§ contents</button>'
        )
    else:
        toc = '<div class="toc-spacer" aria-hidden="true"></div>'
        toc_toggle = ""

    # ── prev / next
    post_nav = ""
    if older or newer:
        links = ""
        if older:
            links += (
                f'<a class="post-nav-older" href="../{older["slug"]}/index.html">'
                f'<span class="post-nav-label">← Previous</span>'
                f"{older['meta'].get('title', older['slug'])}</a>"
            )
        if newer:
            links += (
                f'<a class="post-nav-newer" href="../{newer["slug"]}/index.html">'
                f'<span class="post-nav-label">Next →</span>'
                f"{newer['meta'].get('title', newer['slug'])}</a>"
            )
        post_nav = f'<nav class="post-nav" aria-label="More posts">{links}</nav>'

    abstract_html = abstract_block(abstract, anchor="abstract") if abstract else ""
    body_html = (
        f'<article class="post{" has-lead" if lead else ""}">'
        f"{header}"
        f'<div class="post-layout">'
        f"{toc}"
        f'<div class="post-article">{abstract_html}'
        f'<div class="post-body">{content_html}</div>{post_nav}</div>'
        f'<div class="post-margin" aria-hidden="true"></div>'
        f"</div></article>"
        f"{toc_toggle}"
    )

    out_dir, root_rel = out_path_for_post(post)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Copy everything in the post directory, including the .Rmd source
    # (the byline's Code link points at it).
    for asset in post["dir"].iterdir():
        dst = out_dir / asset.name
        if asset.is_dir():
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(asset, dst)
        else:
            shutil.copy2(asset, dst)

    # A post's own stylesheet (e.g. for its diagrams) sits next to index.Rmd.
    head_extra = ""
    if (post["dir"] / "style.css").exists():
        head_extra = '<link rel="stylesheet" href="style.css">'

    html = render_page(
        title,
        body_html,
        cfg,
        root_rel=root_rel,
        math=math,
        page_id="post",
        head_extra=head_extra,
    )
    (out_dir / "index.html").write_text(html)
    print(f"  post  → posts/{post['slug']}/index.html")


def build_index(posts, cfg):
    author = cfg.get("author") or cfg["title"]
    rev = datetime.date.today().strftime("%Y-%m")

    head = f'<p class="kicker">{cfg["kicker"]} · rev. {rev}</p>'
    head += f'<h1 class="home-name">{author}</h1>'
    if cfg["role"]:
        head += f'<p class="home-role">{cfg["role"]}</p>'
    if cfg["abstract"]:
        head += abstract_block(cfg["abstract"])
    if cfg["now"]:
        head += (
            '<section class="now" aria-label="Now"><p><b>Definition 1</b> (Now). '
            f"<i>{cfg['now']}</i></p></section>"
        )

    main, sec = "", 0
    if posts:
        sec += 1
        rows = "".join(
            post_row(
                p, f"{sec}.{i + 1}", f"posts/{p['slug']}/index.html", newest=i == 0
            )
            for i, p in enumerate(posts[: cfg["home_posts"]])
        )
        main += (
            f'<section id="writing" class="home-section">'
            f'<h2 class="section-head"><span class="secnum">{sec}</span>Writing</h2>'
            f'<ol class="post-rows">{rows}</ol>'
            f'<p class="more-link"><a href="blog.html">all writing, by year or field →</a></p>'
            f"</section>"
        )
    projects = cfg.get("projects", [])
    if projects:
        sec += 1
        main += (
            f'<section id="software" class="home-section">'
            f'<h2 class="section-head"><span class="secnum">{sec}</span>Software</h2>'
            f"{software_grid(projects[:4])}"
            f"</section>"
        )

    body = (
        f'<div class="home split"><div class="split-head">{head}</div>'
        f'<div class="split-body">{main}</div></div>'
    )
    html = render_page(cfg["title"], body, cfg, root_rel="", page_id="index")
    (OUT_DIR / "index.html").write_text(html)
    print("  index → index.html")


def build_page(rmd_file, cfg, posts=None):
    """Build a static page from pages/name.md."""
    text = rmd_file.read_text()
    meta, body = parse_frontmatter(text)

    content_html, _ = render_markdown(body)
    math = has_math(body)
    title = meta.get("title", rmd_file.stem.replace("-", " ").title())
    intro = (
        f'<div class="page-intro prose">{content_html}</div>' if body.strip() else ""
    )
    heading = f'<h1 class="page-title">{title}</h1>'

    if meta.get("layout") == "projects":
        head, main = heading + intro, software_grid(cfg.get("projects", []))
    elif meta.get("layout") == "blog":
        posts = posts or []
        fields = sorted(
            {str(p["meta"]["field"]) for p in posts if p["meta"].get("field")}
        )
        filter_html = ""
        if fields:
            buttons = (
                '<button type="button" data-field="" aria-pressed="true">all</button>'
            )
            buttons += "".join(
                f'<button type="button" data-field="{escape(f)}" aria-pressed="false">{f}</button>'
                for f in fields
            )
            filter_html = (
                f'<div class="field-filter" role="group" aria-label="Filter by field">'
                f"{buttons}</div>"
            )
        groups, n = "", 0
        for year, year_posts in itertools.groupby(posts, key=lambda p: p["date"].year):
            rows = ""
            for p in year_posts:
                n += 1
                rows += post_row(p, n, f"posts/{p['slug']}/index.html", newest=n == 1)
            label = year if year > 1970 else "undated"
            groups += (
                f'<section class="year-group" aria-labelledby="y{label}">'
                f'<h2 class="year-head" id="y{label}">{label}</h2>'
                f'<ol class="post-rows">{rows}</ol></section>'
            )
        head, main = heading + intro + filter_html, groups
    else:
        head, main = heading, f'<div class="prose">{content_html}</div>'

    html = render_page(
        title,
        f'<div class="page split"><div class="split-head">{head}</div>'
        f'<div class="split-body">{main}</div></div>',
        cfg,
        root_rel="",
        math=math,
        page_id=rmd_file.stem,
    )

    out_name = rmd_file.stem + ".html"
    (OUT_DIR / out_name).write_text(html)
    print(f"  page  → {out_name}")


# ── Build ─────────────────────────────────────────────────────────────────────


def cmd_build():
    cfg = load_config()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # Write CSS
    (OUT_DIR / "style.css").write_text(load_css())
    print("  css   → style.css")

    # Copy theme assets (js, etc.) to output root
    for item in THEME_DIR.iterdir():
        if item.suffix in (".js",):
            shutil.copy2(item, OUT_DIR / item.name)
    print("  theme → copied")

    # Find posts first so blog page can reference them
    posts = find_posts()

    # Write search index (posts + projects) for cmd+k search
    search_items = []
    for p in posts:
        search_items.append(
            {
                "title": p["meta"].get("title", p["slug"]),
                "url": f"posts/{p['slug']}/index.html",
                "kind": "post",
            }
        )
    for proj in cfg.get("projects", []):
        search_items.append(
            {
                "title": proj.get("name", ""),
                "url": proj.get("href", proj.get("url", "#")),
                "kind": "project",
            }
        )
    (OUT_DIR / "search-index.js").write_text(
        "window.__SEARCH_INDEX__ = " + json.dumps(search_items) + ";"
    )
    print("  index → search-index.js")

    # Build pages
    if PAGES_DIR.exists():
        for rmd_file in sorted(PAGES_DIR.glob("*.md")):
            build_page(rmd_file, cfg, posts=posts)

    # Build posts (sorted newest-first, so older = higher index, newer = lower index)
    for i, post in enumerate(posts):
        build_post(
            post,
            cfg,
            older=posts[i + 1] if i + 1 < len(posts) else None,
            newer=posts[i - 1] if i > 0 else None,
        )

    # Build index
    build_index(posts, cfg)

    print(f"\nBuilt {len(posts)} post(s) → {OUT_DIR}/")


# ── Serve ─────────────────────────────────────────────────────────────────────


def cmd_serve(port=8080):
    cmd_build()
    os.chdir(OUT_DIR)
    handler = http.server.SimpleHTTPRequestHandler

    class QuietHandler(handler):
        def log_message(self, fmt, *args):
            pass  # suppress request logs

    with socketserver.TCPServer(("", port), QuietHandler) as httpd:
        print(f"\nServing at http://localhost:{port}/  (Ctrl+C to stop)\n")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")


# ── New post scaffold ─────────────────────────────────────────────────────────


def cmd_new(title):
    today = datetime.date.today().isoformat()
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    name = f"{today}-{slug}"
    post_dir = PAGES_DIR / name
    post_dir.mkdir(parents=True, exist_ok=True)
    rmd_file = post_dir / "index.Rmd"
    if rmd_file.exists():
        print(f"Already exists: {rmd_file}")
        return
    rmd_file.write_text(f"""---
title: "{title}"
description: |
  One-line summary of the post.
author: ""
date: {today}
field: ""
kind: research note   # or: essay
# abstract: |
#   What the post shows, in two sentences.
# code: https://github.com/…
# lead_figure: assets/lead.svg
# lead_caption: One-sentence takeaway of the whole post.
---

Write your post here.

## Section heading

Body text. Inline math: $E = mc^2$. Display math:

$$
\\int_0^\\infty e^{{-x^2}} \\, dx = \\frac{{\\sqrt{{\\pi}}}}{{2}}
$$

```{{r example-plot, echo=FALSE}}
# R code chunks work here; JS widgets become PNG via webshot2
```

:::thm Theorem
State a theorem here. *Markdown* works inside.
:::

:::pf
Proof follows.
:::
""")
    print(f"Created: {rmd_file}")


# ── Entry point ───────────────────────────────────────────────────────────────


def main():
    args = sys.argv[1:]
    if not args or args[0] == "build":
        cmd_build()
    elif args[0] == "serve":
        port = int(args[1]) if len(args) > 1 else 8080
        cmd_serve(port)
    elif args[0] == "new":
        if len(args) < 2:
            print('Usage: python ssg.py new "Post Title"')
            sys.exit(1)
        cmd_new(" ".join(args[1:]))
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main()
