#!/usr/bin/env python3
"""
ssg.py — minimal static site generator, for posts written in Typst

Usage:
  python ssg.py build          build site → docs/
  python ssg.py serve [port]   build + serve locally (default 8080)
  python ssg.py new "Title"    scaffold a new post   (add --note for a note)

  Posts marked "draft: true" are left out of build and serve; add --all to
  include them.

  Each post also gets a PDF, posts/<slug>/assets/<name>.pdf (see pdf.py).
  theme/web.typ and theme/pdf.typ make the page and the paper of the same source.

Source layout:
  config.yml                   site metadata + nav
  reading.yml                  reading list (optional) → reading.html
  glossary.yml                 glossary terms (optional) → glossary.html
  pages/about.typ              static pages
  pages/YYYY-MM-DD-slug/       post directory
    index.typ                  post content
    assets/                    static images, etc.

  Text in the .yml files (the site's abstract, glossary definitions, takes) is
  Typst markup too. Quote it there or use a | block, as " #" starts a comment in YAML.

Front matter, as arguments of post (all optional except title). Text can be a
"string", or [content] with markup in it:
  #import "/theme/post.typ": *
  #show: post.with(title: "…", date: "2027-01-10", …)

  draft: true                  unfinished: only built with --all
  kind: "research note" | "essay" | "note"
  field, description, abstract, author, affiliation, code
  lead_figure: image("assets/lead.svg")   lead_caption: […]
  series: "Name"   part: 2   series_upcoming: ("Title of a later part",)
  revisions: ((date: "2027-01-10", note: [Corrected the constant in @thm-main.]),)
  from: "slug"     became: "slug"         (notes: where it came from / went)

On top of Typst's own markup:
  #thm[…] <label>  #dfn[…]  #rmk[…]
    → amsthm-style blocks (plain / definition / remark), named freely and
      sharing one counter: #dfn[…] then #thm(name: "Lemma", note: [Pinsker])[…]
      gives "Definition 1." then "Lemma 2 (Pinsker)."
  #pf[…]                       → proof, "Proof." … ∎  (name and note as above)
    #step[Summary][…]          → a collapsible step inside a proof, (i) (ii) …
  @label                       → "Theorem 2", "Figure 3", "§2.1", "(1)" as a link
                                 with a hover preview
  $ … $ <eq:x>                 → an equation is numbered if it has a label
  #gloss("term")  #gloss("term")[text]
                               → glossary link with a hover definition
  #details[Name][…]            → collapsible; #details[…] is called "Details"
  #epigraph(attribution: […])[…]                    → opening quote
  #quote(block: true, attribution: […])[…]          → block quote
  #parallel(caption: […], original(lang: "la")[…], translation[…])
                               → side-by-side texts
  #dialogue[/ Speaker: text]   → one item a line
  #div("anything")[…]          → <div class="anything">
  #aside[…]                    → numbered margin note. It can hold anything a post
                                 can: figures, equations, tables, code, …
  #aside(numbered: false)[…]   → the same without a number, e.g. for a figure
  #figure(image("assets/x.svg"), caption: […]) <fig-x>   → numbered figure
  #web-image("https://…", alt: "…")                 → an image from elsewhere
  #chunk(```r …```, output: ```…```)                → code with its output below
  #divider                     → a short rule
  ```lang  raw block           → syntax-highlighted via Pygments
  = References                 → left without a number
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
import unicodedata
import xml.etree.ElementTree as etree
from html import escape, unescape
from pathlib import Path

import yaml
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_by_name
from pygments.util import ClassNotFound

from pdf import Diagrams, code_lines, string, write_pdf

ROOT = Path(__file__).parent
PAGES_DIR = ROOT / "pages"
THEME_DIR = ROOT / "theme"
OUT_DIR = ROOT / "docs"

# Site-wide data filled in by cmd_build
GLOSSARY = {}  # slug → {"term", "html", "aliases"}
GLOSSARY_USES = {}  # slug → {post slug: post}
READING = []  # reading-list entries
POSTS_BY_SLUG = {}

# ── CSS ───────────────────────────────────────────────────────────────────────


def load_css():
    path = THEME_DIR / "theme.css"
    if path.exists():
        return path.read_text()
    raise FileNotFoundError("theme/theme.css not found")


def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")


# ── Typst → HTML ──────────────────────────────────────────────────────────────


class TypstError(RuntimeError):
    pass


def typst(source):
    """Compile a .typ file, or a string of Typst, to the HTML of its body."""
    is_file = isinstance(source, Path)
    try:
        result = subprocess.run(
            ["typst", "compile", "--root", ROOT, "--features", "html", "--format", "html",
             "--input", "target=web", "--diagnostic-format", "short", source if is_file else "-", "-"],
            input=None if is_file else source, capture_output=True, text=True,
        )
    except FileNotFoundError:
        raise TypstError("typst not found: see https://github.com/typst/typst#installation") from None
    if result.returncode != 0:
        raise TypstError("\n".join(x for x in result.stderr.splitlines() if "under active development" not in x))
    for line in result.stderr.splitlines():
        if "warning: " in line and "html export is under active development" not in line:
            print(f"  warn  {line}")
    html = re.search(r"<body>(.*)</body>", result.stdout, re.DOTALL).group(1)
    html = html.replace('<span style="white-space: pre-wrap">&#x20;</span>', " ")
    return _MATH_RE.sub(_fix_math, html)


MATH_CSS_HEAD = "\n/* ── Equations: Typst's own styles, added by ssg.py ── */\n"


def math_css():
    """The styles Typst's equations rely on."""
    result = subprocess.run(
        ["typst", "compile", "--features", "html", "--format", "html", "-", "-"],
        input="$x$", capture_output=True, text=True,
    )
    styles = re.search(r"<style>(.*?)</style>", result.stdout, re.DOTALL)
    return styles.group(1) if styles else ""


_MATH_RE = re.compile(r"<math\b[^>]*>.*?</math>", re.DOTALL)
_TALL = {"mfrac", "msqrt", "mroot", "munder", "munderover", "mtable"}
_FENCES = set("()[]{}|‖⟨⟩⌊⌋⌈⌉")
# From NCM Math, in em: the gap under each accent, and how far a letter leans over what
# is to the right of it.
_ACCENTS = {"\u0302": 0.07, "\u0303": 0.11, "\u0304": 0.16, "\u0305": 0.18, "\u0306": 0.14, "\u0307": 0.12,
            "\u0308": 0.13, "\u030a": 0.1, "\u030c": 0.13, "\u20d6": 0.07, "\u20d7": 0.07}
_LEAN = {
    c: lean
    for lean, letters in {0.21: "𝑉𝑌𝑽𝒀", 0.14: "𝐹𝑃𝑇𝑊𝑭𝑷𝑻𝑾𝛤𝛲𝛵𝛶", 0.1: "𝐽𝑀𝑁𝑈𝑓𝑱𝑴𝑵𝑼𝒇𝛭𝛮𝛹𝜏𝝉", 0.07: "𝐶𝐸𝐻𝐼𝐾𝑆𝑋𝑍𝑪𝑯𝑰𝑲𝒁𝛱𝜁𝜈𝜍𝜕"}.items()
    for c in letters
}


def _fix_math(m):
    """Adjust an equation where browsers would set it differently from Typst. The
    classes are in theme.css."""
    math = etree.fromstring(m.group())
    for el in list(math.iter()):
        if el.tag == "mrow" and not any(x.tag in _TALL for x in el.iter()):
            # brackets stretch even around something short, and get too wide
            for mo in el.iter("mo"):
                if mo.text in _FENCES:
                    mo.set("stretchy", "false")
        elif el.tag == "mover" and el.get("accent"):
            # so do accents, which are also set too low
            el[1].set("stretchy", "true" if len("".join(el[0].itertext())) > 1 else "false")
            el[1].set("class", "accent")
            el[1].set("style", f"--gap: {_ACCENTS.get(el[1].text, 0.1)}em")
        elif el.tag in ("munder", "munderover") and (el[0].text or "").strip().isalpha():
            # limits are too close to a word like "max"
            el[1].set("class", "limit")
        elif el.tag in ("msup", "msubsup") and el[0].text in _LEAN:
            # a superscript runs into a letter that leans; its own em is 0.7 of the letter's
            el[-1].set("class", "after-lean")
            el[-1].set("style", f"--lean: {_LEAN[el[0].text] / 0.7:.2f}em")
        elif el.tag in ("msqrt", "mroot"):
            # a root's bar is too close to a low letter
            strut = etree.Element("mspace", height="0.6em")
            if el.tag == "mroot":
                row = etree.Element("mrow")
                row.append(el[0])
                el[0] = row
                row.insert(0, strut)
            else:
                el.insert(0, strut)
    # a thin space between a word and a tall bracket, as in TeX
    for row in math.iter():
        for word, fence in itertools.pairwise(row):
            if fence.tag != "mrow" or not len(fence) or fence[0].text not in _FENCES or fence[0].get("stretchy"):
                continue
            word = word[0] if word.tag in ("munder", "munderover") else word
            if word.tag == "mo" and (word.text or "").strip().isalpha() and word.get("rspace") == "0em":
                word.set("rspace", "0.16666666666666666em")
    return etree.tostring(math, encoding="unicode")


_PART_RE = re.compile(r'<site-part data-name="([^"]*)">(.*?)</site-part>', re.DOTALL)


def load_typ(path):
    """(front matter, body) of a post or page. Front matter with markup in it
    comes as HTML."""
    html = typst(path)
    parts = dict(_PART_RE.findall(html))
    if "meta" not in parts:
        raise TypstError(f"{path.relative_to(ROOT)}: no #show: post.with(…)")

    def fill(value):
        if isinstance(value, dict):
            if set(value) == {"html"}:
                return finish(parts[value["html"]])
            return {k: fill(v) for k, v in value.items()}
        if isinstance(value, list):
            return [fill(v) for v in value]
        return escape(value, quote=False) if isinstance(value, str) else value

    meta = fill(json.loads(unescape(re.sub(r"</?code>", "", parts["meta"]))))
    endnotes = html.rpartition("</site-part>")[2]
    return meta, parts["body"] + footnotes(endnotes)


def render_all(texts):
    """A list of strings of Typst markup, such as glossary definitions → HTML."""
    if not any(texts):
        return [""] * len(texts)
    parts = "".join(
        f"#lib.part({string(str(i))}, lib.paragraphs(eval({string(text)}, mode: \"markup\", scope: dictionary(lib))))\n"
        for i, text in enumerate(texts)
    )
    html = typst(f'#import "/theme/web.typ" as lib\n#show: lib.rules\n{parts}')
    return [finish(part) for _, part in _PART_RE.findall(html)]


def unwrap(html):
    """A single paragraph without its <p>."""
    return re.sub(r"^\s*<p>((?:(?!<p>).)*)</p>\s*$", r"\1", html, flags=re.DOTALL)


def finish(html, base_dir=None, terms=None):
    """What web.typ leaves to do: notes, footnotes, figures, code, tables and
    glossary links. Terms used are added to terms."""
    html = set_code(html)
    html = set_figures(html, base_dir)
    html = set_glossary_links(html, set() if terms is None else terms)
    html = re.sub(
        r'<(t[hd])([^>]*)><site-cell data-align="(\w+)">(.*?)</site-cell></\1>',
        r'<\1\2 style="text-align: \3;">\4</\1>', html, flags=re.DOTALL,
    )
    html = html.replace(' role="doc-noteref"><a ', '><a class="footnote-ref" ')
    html = re.sub(r'<a (href="#[^"]*">)(\()?', lambda m: f'<a class="{"eqref" if m[2] else "xref"}" {m[1]}{m[2] or ""}', html)
    return place_notes(html)


def balanced(html, tag, start):
    """The end of the element that starts at start."""
    depth = 0
    for m in re.finditer(rf"<(/?){tag}\b[^>]*>", html[start:]):
        depth += -1 if m.group(1) else 1
        if depth == 0:
            return start + m.end()
    return len(html)


# ── Margin notes ──────────────────────────────────────────────────────────────

_NOTE_OPEN_RE = re.compile(r'<span class="aside-note" data-numbered="(true|false)">')
_BLOCK_RE = re.compile(r"<(?:p|div|ul|ol|dl|table|figure|pre|blockquote|details|hr|h\d)\b")


def place_notes(html):
    """Number the margin notes in reading order, and put a mark before each. A
    note inside another goes after it. One with blocks in it is a <div>, which a
    <p> can't contain, so its paragraph becomes <div class="para">, styled the
    same."""
    count = 0

    def place(html):
        """→ (html with marks, the notes of each mark)"""
        nonlocal count
        out, notes, pos = "", [], 0
        while m := _NOTE_OPEN_RE.search(html, pos):
            end = balanced(html, "span", m.start())
            number = ""
            if m.group(1) == "true":
                count += 1
                number = str(count)
            inner, nested = place(html[m.end() : end - len("</span>")])
            inner = re.sub(r"SSGNOTE\d+END", "", inner)
            out += html[pos : m.start()]
            if number:
                out += f'<sup class="aside-ref">{number}</sup>'
            out += f"SSGNOTE{len(notes)}END"
            notes.append(set_note(inner.strip(), number) + "".join(nested))
            pos = end
        return out + html[pos:], notes

    html, notes = place(html)

    def paragraph(m):
        text = m.group(2)
        found = [notes[int(n)] for n in re.findall(r"SSGNOTE(\d+)END", text)]
        if not any(note.startswith("<div") or "</span><div" in note for note in found):
            return m.group(0)
        if not re.sub(r"SSGNOTE\d+END", "", text).strip():
            return text  # nothing else in it
        return f'<div class="para"{m.group(1)}>{text}</div>'

    html = re.sub(r"<p((?:\s[^>]*)?)>((?:(?!</p>).)*)</p>", paragraph, html, flags=re.DOTALL)
    return re.sub(r"SSGNOTE(\d+)END", lambda m: notes[int(m.group(1))], html)


def set_note(inner, number):
    """A note, with its number at the start of its text, or on its own if it
    starts with something else (an equation, a table, …)."""
    num = f'<span class="aside-num">{number}</span>' if number else ""
    cls = "aside-note" if number else "aside-note is-unnumbered"
    if not _BLOCK_RE.search(inner):
        return f'<span class="{cls}">{num}{inner}</span>'
    inner = re.sub(r"<table.*?</table>", r'<div class="table-scroll">\g<0></div>', inner, flags=re.DOTALL)
    if not _BLOCK_RE.match(inner):  # its first words, before a block
        inner = re.sub(rf"^.*?(?={_BLOCK_RE.pattern})", r"<p>\g<0></p>", inner, count=1, flags=re.DOTALL)
    if inner.startswith("<p>"):
        return f'<div class="{cls}"><p>{num}{inner[3:]}</div>'
    return f'<div class="{cls}">{num}{inner}</div>'


def without_notes(html):
    """HTML without its margin notes and footnote marks, for search and the contents."""
    html = re.sub(r'<sup class="aside-ref">.*?</sup>|<sup id="[^"]*"><a class="footnote-ref".*?</sup>', "", html)
    while m := re.search(r'<(div|span) class="aside-note[ "]', html):
        html = html[: m.start()] + html[balanced(html, m.group(1), m.start()) :]
    return html


def footnotes(html):
    """Typst's list of footnotes, each with its way back at the end."""
    start = html.find('<section role="doc-endnotes">')
    if start < 0:
        return ""
    items, pos = "", html.index("<li", start)
    while html.startswith("<li", pos):
        end = balanced(html, "li", pos)
        m = re.match(r'(<li[^>]*>)(<p>)?<sup role="doc-backlink"><a href="([^"]*)">.*?</a></sup>(.*)</li>$', html[pos:end], re.DOTALL)
        back = f'&#160;<a class="footnote-backref" href="{m.group(3)}" title="Jump back to the text">↑</a>'
        text = m.group(4) if m.group(2) else f"{m.group(4)}</p>"
        cut = text.rindex("</p>") if text.endswith("</p>") else len(text)
        items += f"{m.group(1)}<p>{text[:cut]}{back}{text[cut:]}</li>"
        pos = end
    return f'<div class="footnote"><hr><ol>{items}</ol></div>'


# ── Glossary links ────────────────────────────────────────────────────────────


def set_glossary_links(html, terms):
    """Point each #gloss("term") at its entry. The href starts with SSGROOT/,
    replaced with the page's root path later."""

    def link(m):
        entry = lookup_term(unescape(m.group(1)))
        if not entry:
            print(f"  warn  glossary term not found: {unescape(m.group(1))!r}")
            return f"<span>{m.group(2)}</span>"
        terms.add(entry["slug"])
        return (
            f'<a class="gloss" data-term="{entry["slug"]}" href="SSGROOT/glossary.html#g-{entry["slug"]}">'
            f"{m.group(2)}</a>"
        )

    return re.sub(r'<a class="gloss" data-term="([^"]*)">(.*?)</a>', link, html, flags=re.DOTALL)


# ── Code ──────────────────────────────────────────────────────────────────────


class CodeFormatter(HtmlFormatter):
    """Puts the language on <code> (class="language-x") so main.js can label the
    block, and each line in a span that knows its indent, so that a long one
    wraps to just past its own start."""

    def __init__(self, lang, **options):
        super().__init__(cssclass="codehilite", wrapcode=True, **options)
        self.code_lang = lang

    def _wrap_code(self, inner):
        yield 0, f'<code class="language-{escape(self.code_lang)}">'
        for is_line, line in inner:
            if is_line:
                text = unescape(re.sub(r"<[^>]+>", "", line)).expandtabs(4)
                indent = len(text) - len(text.lstrip(" "))
                line = f'<span class="line" style="--indent: {indent}">{line}</span>'
            yield is_line, line
        yield 0, "</code>"


def lexer_for(lang):
    try:
        return get_lexer_by_name(lang or "text")
    except ClassNotFound:
        return get_lexer_by_name("text")


_CODE_RE = re.compile(r'<pre data-lang(?:="([^"]*)")?>(.*?)</pre>', re.DOTALL)


def set_code(html):
    """Highlight the code blocks, and fold the output of a #chunk into its code."""

    def block(m):
        lang = m.group(1) or "text"
        return highlight(unescape(m.group(2)), lexer_for(lang), CodeFormatter(lang))

    def chunk(m):
        code, *output = _CODE_RE.findall(m.group(1))
        html = block(_CODE_RE.search(m.group(1))).rstrip().removesuffix("</div>")
        return html + "".join(f'<pre class="code-output"><code>{text}\n</code></pre>' for _, text in output) + "</div>"

    html = re.sub(r"<site-chunk>(.*?)</site-chunk>", chunk, html, flags=re.DOTALL)
    return _CODE_RE.sub(block, html)


def code_listings(html):
    """The same blocks for the PDF, by language and code: see theme/pdf.typ."""
    return {
        f"{lang}\n{unescape(text)}": code_lines(lexer_for(lang).get_tokens(unescape(text)))[:-1]
        for lang, text in _CODE_RE.findall(html)
    }


# ── Quotes and dashes ─────────────────────────────────────────────────────────

_TAG_RE = re.compile(
    r"""<(?P<code>pre|code|script|style|textarea|math)\b.*?</(?P=code)>
      | <!--.*?-->
      | <(?P<close>/?)(?P<tag>[a-zA-Z][\w-]*)(?P<attrs>(?:[^>"']|"[^"]*"|'[^']*')*)>""",
    re.DOTALL | re.VERBOSE,
)
# Tags a quotation can run through: "<em>word</em>" is read as "word". Any other
# tag separates the text on its two sides, as a space would.
_PROSE_TAGS = {"a", "b", "strong", "i", "em", "sup", "sub", "u", "s", "mark", "small", "del", "ins"}


def smarten(html):
    """Straight quotes → curly ones, -- → – and --- → —, in text only (never in
    tags, code or maths). Typst has done so for what is written in it: this is for
    titles and the like."""
    main, notes, spans = [], [], []
    out, pos = main, 0  # lists of (character, its start and end in html)
    for m in [*_TAG_RE.finditer(html), None]:
        text = html[pos : m.start() if m else None]
        for c in re.finditer(r"&#?\w+;|.", text, re.DOTALL):
            out.append((unescape(c.group())[0], pos + c.start(), pos + c.end()))
        if not m:
            break
        pos = m.end()
        if m.group("code"):
            out.append(("x", pos, pos))
        elif m.group("tag") in ("span", "div") and not m.group("close"):
            spans.append(out)
            if "aside-note" in m.group("attrs"):  # read apart from the sentence it is in
                out = notes
            out.append((" ", pos, pos))
        elif m.group("tag") in ("span", "div"):
            out.append((" ", pos, pos))
            out = spans.pop() if spans else main
        elif m.group("tag") and m.group("tag") not in _PROSE_TAGS:
            out.append((" ", pos, pos))

    chars = main + [(" ", 0, 0)] + notes
    text = "".join(c for c, _, _ in chars)
    # each step swaps characters one for one, so they stay in line with chars
    text = re.sub(r"(?<!\w)'(?=(?:\d\ds?|em|tis|twas|til|cause)\b)", "’", text, flags=re.IGNORECASE)
    text = re.sub(
        r"""(?:(?<![^\s(\[{])["']+(?=\S)|(?<=[-–—/])["']+(?=\w))""",
        lambda x: x.group().replace('"', "“").replace("'", "‘"),
        text,
    )
    text = text.replace('"', "”").replace("'", "’")
    text = re.sub(r"(?<!-)---(?!-)", "—\0\0", text)  # \0: nothing in that place
    text = re.sub(r"(?<!-)--(?!-)", "–\0", text)

    parts, pos = [], 0
    for start, end, new in sorted((a, b, n) for n, (c, a, b) in zip(text, chars) if n != c):
        parts += [html[pos:start], new.strip("\0")]
        pos = end
    return "".join(parts) + html[pos:]


# ── Figures ───────────────────────────────────────────────────────────────────


def set_figures(html, base_dir):
    """A local .svg marked theme-aware (a `data-themed` attribute on its root) is
    inlined — its markup spliced into the page — so it inherits the page theme
    via style.css. Other images stay as <img> (grayscale diagrams rely on the
    light-mode invert filter, which would be lost if inlined), described by their
    captions if they have no alt text."""

    def figure(m):
        src = unescape(re.search(r'src="([^"]*)"', m.group(2)).group(1))
        if base_dir and (svg := themed_svg(src, base_dir)):
            return m.group(1) + svg + m.group(3)
        caption = re.sub(r"^<b>.*?</b>\s*", "", m.group(4) or "")
        img = re.sub(r' alt(?:="")?(?=[ >])', lambda _: f' alt="{escape(text_of(caption))}"', m.group(2))
        return m.group(1) + img + m.group(3)

    return re.sub(
        r'(<div class="fig-media">)(<img\b[^>]*>)(</div>(?=(?:<figcaption>(.*?)</figcaption>)?))',
        figure, html, flags=re.DOTALL,
    )


def themed_svg(src, base_dir: Path, maths=True):
    """Return the markup of a local theme-aware SVG, or None. The maths in its
    labels is rendered, unless maths is false."""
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
    svg = re.sub(r"^<\?xml[^>]*\?>\s*", "", svg)
    labels = list(dict.fromkeys(_SVG_MATH_RE.findall(svg)))
    if not maths or not labels:
        return svg
    rendered = dict(zip(labels, map(unwrap, render_all(labels))))
    return _SVG_MATH_RE.sub(lambda m: rendered[m.group()], svg)


_SVG_MATH_RE = re.compile(r"\$[^$<]+\$")  # in the labels of diagrams

# ── Headings ──────────────────────────────────────────────────────────────────

_HEADING_RE = re.compile(r'<h([1-6])((?: id="([^"]*)")?) class="(sec-[^"]*)">(.*?)</h\1>', re.DOTALL)


def heading_slug(html):
    """A heading's id, from its words but not its number or maths."""
    html = re.sub(r'<span class="secnum">.*?</span>|<math.*?</math>', "", html, flags=re.DOTALL)
    text = unicodedata.normalize("NFKD", unescape(re.sub(r"<[^>]+>", "", html))).encode("ascii", "ignore").decode()
    return re.sub(r"[-\s]+", "-", re.sub(r"[^\w\s-]", "", text).strip().lower())


def contents(html):
    """Give the headings ids, and list them. → (html, contents)"""
    used, items = set(re.findall(r'\sid="([^"]*)"', html)), []

    def heading(m):
        level, label, classes, inner = m.group(1), m.group(3), m.group(4), m.group(5)
        slug = anchor = label or heading_slug(inner)
        n = 0
        while not label and (anchor in used or not anchor):
            n += 1
            anchor = f"{slug}_{n}"
        used.add(anchor)
        text = re.sub(r"</?a\b[^>]*>", "", without_notes(inner))
        items.append((int(level), f'<a href="#{anchor}">{text}</a>'))
        return f'<h{level} id="{anchor}" class="{classes}">{inner}</h{level}>'

    def nested(items):
        out = ""
        while items:
            level, link = items[0]
            end = next((i for i, item in enumerate(items) if i and item[0] <= level), len(items))
            out += f"<li>{link}{nested(items[1:end])}</li>"
            items = items[end:]
        return f"<ul>{out}</ul>" if out else ""

    html = _HEADING_RE.sub(heading, html)
    return html, f'<div class="toc">{nested(items)}</div>' if items else ""


# ── Site data: config, glossary, reading list ────────────────────────────────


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
    nav = [{"text": "writing", "href": "blog.html"}]
    if (ROOT / "reading.yml").exists():
        nav.append({"text": "reading", "href": "reading.html"})
    nav += [
        {"text": "software", "href": "projects.html"},
        {"text": "about", "href": "about.html"},
    ]
    cfg.setdefault("nav", nav)
    if cfg.get("cv"):
        cfg["nav"].append({"text": "cv.pdf", "href": cfg["cv"]})
    return cfg


def load_glossary():
    """glossary.yml: either {Term: definition} or a list of
    {term, definition, aliases: [..]}. Definitions are Typst markup."""
    GLOSSARY.clear()
    path = ROOT / "glossary.yml"
    if not path.exists():
        return
    data = yaml.safe_load(path.read_text()) or {}
    items = (
        [{"term": k, "definition": v} for k, v in data.items()]
        if isinstance(data, dict)
        else data
    )
    for it in items:
        term = str(it.get("term", "")).strip()
        if not term:
            continue
        slug = slugify(term)
        GLOSSARY[slug] = {
            "term": term,
            "slug": slug,
            "definition": str(it.get("definition", "")).strip(),
            "aliases": [str(a) for a in it.get("aliases", []) or []],
        }
    # once all the terms are known, as definitions can link to each other
    for entry, html in zip(GLOSSARY.values(), render_all([e["definition"] for e in GLOSSARY.values()])):
        entry["html"] = html


def lookup_term(key):
    k = slugify(key)
    if k in GLOSSARY:
        return GLOSSARY[k]
    for entry in GLOSSARY.values():
        if k in (slugify(a) for a in entry["aliases"]):
            return entry
    return None


def load_reading():
    """reading.yml: a list of entries. Keys: title (required), authors, year,
    venue, type (paper, book, …), field, take (Typst markup), url, status
    ("reading" for the current pile), read (year or date finished),
    note / post (slug of a note or post written about it)."""
    READING.clear()
    path = ROOT / "reading.yml"
    if not path.exists():
        return
    for it in yaml.safe_load(path.read_text()) or []:
        if not it.get("title"):
            continue
        it = dict(it)
        it["id"] = slugify(it.get("id") or it["title"])
        READING.append(it)
    for it, take in zip(READING, render_all([str(it.get("take") or "") for it in READING])):
        it["take"] = unwrap(take)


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
    title, body_html, cfg, root_rel="", page_id="", head_extra=""
):
    if "<math" in body_html:
        head_extra += f'<link rel="preload" href="{root_rel}fonts/NCMMath-Book.woff2" as="font" type="font/woff2" crossorigin>'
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
    return smarten(
        _load_base_template()
        .replace("%%TITLE%%", escape(text_of(full_title), quote=False))
        .replace("%%ROOT_REL%%", root_rel)
        .replace("%%HEAD_EXTRA%%", head_extra)
        .replace("%%NAV_BRAND%%", brand)
        .replace("%%NAV_ITEMS%%", nav_items_html(cfg, root_rel, page_id))
        .replace("%%BODY%%", body_html)
        .replace("%%FOOTER_LEFT%%", footer_left)
        .replace("%%FOOTER_LINKS%%", footer_links)
        .replace("%%PAGE_ID%%", page_id)
        .replace("SSGROOT/", root_rel)
    )


# ── Utilities ─────────────────────────────────────────────────────────────────


# "↗" drawn as SVG: neither site font has the glyph, and the fallback is an emoji.
EXT_ARROW = (
    '<svg class="ext-arrow" aria-hidden="true" width="9" height="9" viewBox="0 0 10 10" '
    'fill="none" stroke="currentColor" stroke-width="1.4"><path d="M2 8L8 2M3.5 2H8V6.5"/></svg>'
)


def read_time(html):
    """Estimate reading time in minutes (200 wpm), code left out. Each symbol in
    an equation counts as a word, but not its brackets."""
    html = re.sub(r"<pre\b.*?</pre>", "", html, flags=re.DOTALL)
    words = len(re.findall(r"\w+", strip_tags(_MATH_RE.sub(" ", html))))
    for equation in _MATH_RE.findall(html):
        words += len(re.findall(r"<m[inot](?:ext)?\b[^>]*>[^<()\[\]]", equation))
    minutes = max(1, round(words / 200))
    return f"{minutes} min"


def fmt_date(d):
    return d.isoformat() if d.year > 1970 else ""


def to_date(raw):
    if isinstance(raw, datetime.date):
        return raw
    try:
        return datetime.date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None


def cap_first(s):
    s = str(s).strip()
    return s[:1].upper() + s[1:]


def label_case(s):
    """Capitalise a field for a label; short abbreviations ("ml") go upper."""
    s = str(s).strip()
    return s.upper() if len(s) <= 3 and s.isalpha() else cap_first(s)


def strip_tags(html):
    return unescape(re.sub(r"<[^>]+>", " ", html))


def text_of(html):
    """HTML as plain text, its maths in ordinary letters."""
    html = _MATH_RE.sub(lambda m: unicodedata.normalize("NFKC", re.sub(r"<[^>]+>", "", m.group())), html)
    html = re.sub(r"</?(?:a|b|code|em|i|strong)\b[^>]*>", "", html)  # these can be next to a comma
    return re.sub(r"\s+", " ", strip_tags(html)).strip()


def abstract_block(inner, anchor=""):
    """An "Abstract." paragraph block, of HTML or a line of plain text."""
    inner = inner if "<p>" in inner else f"<p>{inner}</p>"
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
        f'<li class="{cls}" data-kind="post" data-field="{escape(str(field))}"><a href="{href}">'
        f'<span class="row-num">{num}</span>'
        f'<span class="row-title">{title}</span>{field_html}'
        f'<span class="row-leader" aria-hidden="true"></span>'
        f'<time class="row-date" datetime="{date}">{date}</time>'
        f"</a></li>"
    )


def note_row(p, href):
    """A note: date first, then title and field — lighter than a post row."""
    title = p["meta"].get("title", p["slug"])
    field = p["meta"].get("field", "")
    date = fmt_date(p["date"])
    field_html = f'<span class="row-field">{field}</span>' if field else ""
    return (
        f'<li class="note-row" data-kind="note" data-field="{escape(str(field))}"><a href="{href}">'
        f'<time class="row-date" datetime="{date}">{date}</time>'
        f'<span class="row-title">{title}</span>{field_html}</a></li>'
    )


def filter_group(key, label, options, all_label="all"):
    """A row of italic text toggles. options: [(value, text)]."""
    buttons = f'<button type="button" data-value="" aria-pressed="true">{all_label}</button>'
    buttons += "".join(
        f'<button type="button" data-value="{escape(v)}" aria-pressed="false">{t}</button>'
        for v, t in options
    )
    return (
        f'<div class="filter-group" role="group" aria-label="{label}" data-key="{key}">'
        f'<span class="filter-label">{label}</span>{buttons}</div>'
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


def find_posts(drafts=False):
    """Return (posts, drafts left out): post dicts sorted newest first, and the
    slugs of any drafts, unless drafts is true. Those aren't even compiled, so a
    half-written one is never in the way.

    Posts are dated subdirectories inside pages/ (name starts with YYYY-MM-DD).
    """
    posts, skipped = [], []
    if not PAGES_DIR.exists():
        return posts, skipped

    for entry in sorted(PAGES_DIR.iterdir()):
        slug = entry.name
        if not entry.is_dir() or not re.match(r"^\d{4}-\d{2}-\d{2}", slug):
            continue
        source_file = next(iter([p for p in [entry / "index.typ"] if p.exists()] or sorted(entry.glob("*.typ"))), None)
        if source_file is None:
            continue
        if not drafts and re.search(r"^\s*draft:\s*true\b", source_file.read_text(), re.MULTILINE):
            skipped.append(slug)
            continue

        meta, body = load_typ(source_file)
        date = to_date(meta["date"]) if "date" in meta else None
        if date is None:
            date = date_from_slug(slug) or datetime.date(1970, 1, 1)

        kind = str(meta.get("kind", "research note")).strip().lower()
        posts.append(
            {
                "slug": slug,
                "path": source_file,
                "dir": source_file.parent,
                "meta": meta,
                "body": body,
                "date": date,
                "kind": kind,
                "is_note": kind == "note",
                "is_draft": bool(meta.get("draft")),
                "read_time": read_time(body),
                "headings": [],
                "excerpt": "",
            }
        )

    posts.sort(key=lambda p: p["date"], reverse=True)
    return posts, skipped


def find_series(posts):
    """slug → {"name", "parts": [post…], "index", "upcoming": [title…]}."""
    groups = {}
    for p in posts:
        name = p["meta"].get("series")
        if name and not p["is_note"]:
            groups.setdefault(str(name), []).append(p)
    out = {}
    for name, parts in groups.items():
        parts.sort(key=lambda p: (p["meta"].get("part", 0) or 0, p["date"]))
        upcoming = []
        for p in parts:
            for t in p["meta"].get("series_upcoming", []) or []:
                if t not in upcoming:
                    upcoming.append(str(t))
        for i, p in enumerate(parts):
            out[p["slug"]] = {"name": name, "parts": parts, "index": i, "upcoming": upcoming}
    return out


def out_path_for_post(post):
    """Return (out_dir, root_rel) for a post."""
    slug = post["slug"]
    out_dir = OUT_DIR / "posts" / slug
    return out_dir, "../../"


# ── Builders ──────────────────────────────────────────────────────────────────


def nav_link(p, label, cls):
    return (
        f'<a class="{cls}" href="../{p["slug"]}/index.html">'
        f'<span class="post-nav-label">{label}</span>'
        f"{p['meta'].get('title', p['slug'])}</a>"
    )


def revisions_of(post):
    """[(version, date, note)], newest first; v1 is the first publication."""
    revs = []
    for r in post["meta"].get("revisions", []) or []:
        if isinstance(r, dict):
            d = to_date(r.get("date", ""))
            note = r.get("note") or r.get("change") or ""
        else:
            d, note = None, str(r)
        revs.append((d, str(note)))
    if not revs:
        return []
    revs.sort(key=lambda r: r[0] or datetime.date.min)
    out = [(1, post["date"], "First published.")]
    out += [(i + 2, d, note) for i, (d, note) in enumerate(revs)]
    return list(reversed(out))


def revisions_html(revs):
    rows = ""
    for v, d, note in revs:
        cls = ' class="is-current"' if v == revs[0][0] else ""
        ds = fmt_date(d) if d else ""
        rows += (
            f'<li{cls}><span class="rev-v">v{v}</span>'
            f'<time class="rev-date" datetime="{ds}">{ds}</time>'
            f'<span class="rev-note">{note}</span></li>'
        )
    return (
        '<section class="revisions" id="revisions" aria-label="Revisions">'
        f'<p class="revisions-label">Revisions</p><ol>{rows}</ol></section>'
    )


# Prints from the reader's browser; replaced by a link once there is a PDF.
PDF_BUTTON = '<button type="button" class="print-link">PDF</button>'


def add_pdf(post, cfg, html, out_dir, label, author, details):
    """Make the post's PDF and return its HTML, linking to it."""
    name = re.sub(r"^\d{4}-\d{2}-\d{2}-?", "", post["slug"]) or post["slug"]
    css = load_css()
    if (post["dir"] / "style.css").exists():
        css += (post["dir"] / "style.css").read_text()
    site = {
        "label": label,
        "author": author,
        "details": details,
        "url": f"{cfg['base_url'].rstrip('/')}/posts/{post['slug']}/" if cfg["base_url"] else "",
        "terms": {
            term: entry["slug"]
            for term in map(unescape, re.findall(r'<a class="gloss" data-term="([^"]*)"', post["body"]))
            if (entry := lookup_term(term))
        },
    }
    diagrams = {
        path: Diagrams(css).diagram(svg)
        for path in re.findall(r'<img src="([^"]*)"', post["body"] + str(post["meta"].get("lead_figure", "")))
        if (svg := themed_svg(path, post["dir"], maths=False))
    }
    try:
        warnings = write_pdf(
            post["path"], ROOT, out_dir / "assets" / f"{name}.pdf", site, diagrams, code_listings(post["body"])
        )
    except RuntimeError as e:
        print(f"  warn  no PDF for {post['slug']}: {e}")
        return html
    for w in warnings:
        print(f"  warn  {name}.pdf: {w}")
    print(f"  pdf   → posts/{post['slug']}/assets/{name}.pdf")
    return html.replace(PDF_BUTTON, f'<a class="print-link" href="assets/{name}.pdf">PDF</a>')


def build_post(post, cfg, older=None, newer=None, series=None):
    meta = post["meta"]
    is_note = post["is_note"]
    is_essay = post["kind"] == "essay"
    out_dir, root_rel = out_path_for_post(post)

    lead = "" if is_note else meta.get("lead_figure", "")
    terms = set()
    content_html, toc_html = contents(finish(post["body"], post["dir"], terms))
    content_html = content_html
    for term in terms:
        GLOSSARY_USES.setdefault(term, {})[post["slug"]] = post

    # for search: headings and the opening text
    prose = without_notes(content_html)
    post["headings"] = [text_of(h) for h in re.findall(r"<h[1-4][^>]*>(.*?)</h[1-4]>", prose, re.DOTALL)]
    post["excerpt"] = text_of(prose)[:600]

    title = meta.get("title", post["slug"])
    subtitle = meta.get("description", meta.get("subtitle", ""))
    abstract = "" if is_note else meta.get("abstract", "")
    author = meta.get("author", cfg.get("author", ""))
    if isinstance(author, list):
        author = ", ".join(a["name"] if isinstance(a, dict) else a for a in author)
    field = meta.get("field", "")
    kind = post["kind"]
    revs = [] if is_note else revisions_of(post)
    published = " · ".join(x for x in [fmt_date(post["date"]), post["read_time"]] if x)
    print_url = ""
    if cfg.get("base_url"):
        url = f"{cfg['base_url'].rstrip('/')}/posts/{post['slug']}/"
        print_url = f'<p class="print-only print-url">{url}</p>'

    # ── prev / next (a series navigates within itself)
    post_nav = ""
    if series:
        parts, i = series["parts"], series["index"]
        links = ""
        if i > 0:
            links += nav_link(parts[i - 1], f"← Part {i}", "post-nav-older")
        if i + 1 < len(parts):
            links += nav_link(parts[i + 1], f"Part {i + 2} →", "post-nav-newer")
        elif series["upcoming"]:
            links += (
                f'<span class="post-nav-newer is-upcoming"><span class="post-nav-label">Part {i + 2} →</span>'
                f'{series["upcoming"][0]}, forthcoming</span>'
            )
        post_nav = f'<nav class="post-nav" aria-label="Series">{links}</nav>' if links else ""
    elif older or newer:
        what = " note" if is_note else ""
        links = ""
        if older:
            links += nav_link(older, f"← Previous{what}", "post-nav-older")
        if newer:
            links += nav_link(newer, f"Next{what} →", "post-nav-newer")
        aria = "More notes" if is_note else "More posts"
        post_nav = f'<nav class="post-nav" aria-label="{aria}">{links}</nav>'

    if is_note:
        label = " · ".join(x for x in ["Note", label_case(field) if field else ""] if x)
        header = (
            f'<header class="note-header"><p class="post-label">{label}</p>'
            f'<h1 class="note-title">{title}</h1>'
            f'<p class="note-meta">{published}</p></header>'
        )
        # where the note came from and went: reading entries that cite it,
        # plus from: / became: slugs in its front matter
        prov = []
        sources = [
            f'<a class="xref" href="{root_rel}reading.html#r-{r["id"]}">{r["title"]}</a>'
            for r in READING
            if r.get("note") == post["slug"]
        ]
        froms = meta.get("from") or []
        for s in [froms] if isinstance(froms, str) else froms:
            if s in POSTS_BY_SLUG:
                q = POSTS_BY_SLUG[s]
                sources.append(f'<a class="xref" href="../{s}/index.html">{q["meta"].get("title", s)}</a>')
        if sources:
            prov.append("Grew out of: " + ", ".join(sources))
        became = meta.get("became")
        if became in POSTS_BY_SLUG:
            q = POSTS_BY_SLUG[became]
            prov.append(
                f'Later became: <a class="xref" href="../{became}/index.html">{q["meta"].get("title", became)}</a>'
            )
        prov_html = f'<p class="note-provenance">{" · ".join(prov)}</p>' if prov else ""
        body_html = (
            f'<article class="post post--note">'
            f'<div class="post-layout">'
            f'<div class="toc-spacer" aria-hidden="true"></div>'
            f'<div class="post-article">{header}'
            f'<div class="post-body">{content_html}</div>{prov_html}{print_url}{post_nav}</div>'
            f'<div class="post-margin" aria-hidden="true"></div>'
            f"</div></article>"
        )
    else:
        # ── header: label · title · subtitle · byline · series · lead figure
        label = " · ".join(label_case(x) for x in [field, kind] if x)
        cells = []
        if author:
            cells.append(("Author", author, ""))
        affiliation = meta.get("affiliation", cfg.get("affiliation", ""))
        if affiliation:
            cells.append(("Affiliation", affiliation, ""))
        cells.append(("Published", published, "num"))
        if revs:
            v, d, _ = revs[0]
            cells.append(
                ("Version", f'<a class="version-link" href="#revisions">v{v} · {fmt_date(d) if d else ""}</a>', "num")
            )
        if series:
            total = len(series["parts"]) + len(series["upcoming"])
            cells.append(("Series", f'{series["name"]}, part {series["index"] + 1} of {total}', ""))
        if is_essay and field:
            cells.append(("Field", label_case(field), ""))
        source = []
        code = meta.get("code", "")
        if code:
            code_text = re.sub(r"^https?://(www\.)?", "", code).rstrip("/")
            source.append(f'<a class="code-link" href="{code}">{code_text}{EXT_ARROW}</a>')
        elif not is_essay:
            source.append(f'<a class="code-link" href="{post["path"].name}">{post["path"].name}</a>')
        source.append(PDF_BUTTON)
        cells.append(("Source", " · ".join(source), ""))
        byline = "".join(
            f'<div><dt>{k}</dt><dd class="{c}">{v}</dd></div>' if c else f"<div><dt>{k}</dt><dd>{v}</dd></div>"
            for k, v, c in cells
        )

        header = '<header class="post-header">'
        if label:
            header += f'<p class="post-label">{label}</p>'
        header += f'<h1 class="post-title">{title}</h1>'
        if subtitle:
            header += f'<p class="post-subtitle">{subtitle}</p>'
        header += f'<dl class="byline" style="--cols: {len(cells)}">{byline}</dl>'
        # printed papers carry the online address in the title block
        header += print_url
        if series:
            items = ""
            for i, p in enumerate(series["parts"]):
                t = p["meta"].get("title", p["slug"])
                n = f'<span class="series-n">{i + 1}</span>'
                if i == series["index"]:
                    items += f'<li><span aria-current="page">{n}{t}</span></li>'
                else:
                    items += f'<li><a href="../{p["slug"]}/index.html">{n}{t}</a></li>'
            for j, t in enumerate(series["upcoming"]):
                items += (
                    f'<li class="is-upcoming"><span class="series-n">{len(series["parts"]) + j + 1}</span>'
                    f"{t} <i>· forthcoming</i></li>"
                )
            header += (
                f'<nav class="series-box" aria-label="Series">'
                f'<p class="series-label">In this series — {series["name"]}</p><ol>{items}</ol></nav>'
            )
        if lead:
            caption = meta.get("lead_caption", "")
            figure = f'<div class="fig-media">{lead}</div><figcaption><b>Figure 1.</b> {caption}</figcaption>'
            header += f'<figure class="lead-figure">{set_figures(figure, post["dir"])}</figure>'
        header += "</header>"

        # ── contents
        if toc_html:
            if abstract:
                toc_html = toc_html.replace("<ul>", '<ul><li><a href="#abstract">Abstract</a></li>', 1)
            if revs:
                before, _, after = toc_html.rpartition("</ul>")
                toc_html = before + '<li><a href="#revisions">Revisions</a></li></ul>' + after
            toc = (
                f'<aside class="post-toc" id="post-toc" aria-label="Contents">'
                f'<p class="toc-label">Contents</p>{toc_html}</aside>'
            )
            toc_toggle = (
                '<button class="toc-toggle" id="toc-toggle" type="button" '
                'aria-controls="post-toc" aria-expanded="false">contents</button>'
            )
        else:
            toc = '<div class="toc-spacer" aria-hidden="true"></div>'
            toc_toggle = ""

        abstract_html = abstract_block(abstract, anchor="abstract") if abstract else ""
        rev_html = revisions_html(revs) if revs else ""
        body_html = (
            f'<article class="post{" has-lead" if lead else ""}">'
            f"{header}"
            f'<div class="post-layout">'
            f"{toc}"
            f'<div class="post-article">{abstract_html}'
            f'<div class="post-body">{content_html}</div>{rev_html}{post_nav}</div>'
            f'<div class="post-margin" aria-hidden="true"></div>'
            f"</div></article>"
            f"{toc_toggle}"
        )

    out_dir.mkdir(parents=True, exist_ok=True)

    # Copy everything in the post directory, including its .typ source
    # (the byline's Source link points at it).
    for asset in post["dir"].iterdir():
        dst = out_dir / asset.name
        if asset.is_dir():
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(asset, dst)
        else:
            shutil.copy2(asset, dst)

    if not is_note:
        details = " · ".join(text_of(v) for k, v, _ in cells if k not in ("Author", "Source"))
        body_html = add_pdf(post, cfg, body_html, out_dir, text_of(label), text_of(author), details)

    # A post's own stylesheet (e.g. for its diagrams) sits next to index.typ.
    head_extra = ""
    if (post["dir"] / "style.css").exists():
        head_extra = '<link rel="stylesheet" href="style.css">'

    html = render_page(
        title,
        body_html,
        cfg,
        root_rel=root_rel,
        page_id="note" if is_note else "post",
        head_extra=head_extra,
    )
    (out_dir / "index.html").write_text(html)
    print(f"  {'note' if is_note else 'post'}  → posts/{post['slug']}/index.html")


def build_index(posts, cfg):
    author = cfg.get("author") or cfg["title"]
    rev = datetime.date.today().strftime("%Y-%m")
    posts = [p for p in posts if not p["is_note"]]

    head = f'<p class="kicker">{cfg["kicker"]} · rev. {rev}</p>'
    head += f'<h1 class="home-name">{author}</h1>'
    if cfg["role"]:
        head += f'<p class="home-role">{cfg["role"]}</p>'
    if cfg["abstract"]:
        head += abstract_block(render_all([cfg["abstract"]])[0])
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
            # all projects; CSS shows at most two rows of them
            f"{software_grid(projects)}"
            f'<p class="more-link"><a href="projects.html">all software →</a></p>'
            f"</section>"
        )

    body = (
        f'<div class="home split"><div class="split-head">{head}</div>'
        f'<div class="split-body">{main}</div></div>'
    )
    html = render_page(cfg["title"], body, cfg, root_rel="", page_id="index")
    (OUT_DIR / "index.html").write_text(html)
    print("  index → index.html")


def writing_main(posts):
    """Writing page: posts by year, then notes; filters for kind and field."""
    full = [p for p in posts if not p["is_note"]]
    notes = [p for p in posts if p["is_note"]]
    fields = sorted({str(p["meta"]["field"]) for p in posts if p["meta"].get("field")})
    filters = ""
    if notes and full:
        filters += filter_group("kind", "show", [("post", "posts"), ("note", "notes")], "everything")
    if fields:
        filters += filter_group("field", "field", [(f, f) for f in fields])
    filters = f'<div class="filters" data-filters>{filters}</div>' if filters else ""

    main, sec = "", 0
    if full:
        sec += 1
        groups, n = "", 0
        for year, year_posts in itertools.groupby(full, key=lambda p: p["date"].year):
            rows = ""
            for p in year_posts:
                n += 1
                rows += post_row(p, n, f"posts/{p['slug']}/index.html", newest=n == 1)
            label = year if year > 1970 else "undated"
            groups += (
                f'<section class="year-group" data-filter-scope aria-labelledby="y{label}">'
                f'<h3 class="year-head" id="y{label}">{label}</h3>'
                f'<ol class="post-rows">{rows}</ol></section>'
            )
        main += (
            f'<section class="writing-section" data-filter-scope id="posts">'
            f'<h2 class="section-head"><span class="secnum">{sec}</span>Posts '
            f'<span class="section-count">{len(full)}</span></h2>{groups}</section>'
        )
    if notes:
        sec += 1
        rows = "".join(note_row(p, f"posts/{p['slug']}/index.html") for p in notes)
        main += (
            f'<section class="writing-section" data-filter-scope id="notes">'
            f'<h2 class="section-head"><span class="secnum">{sec}</span>Notes '
            f'<span class="section-count">{len(notes)}</span></h2>'
            f'<ol class="note-rows">{rows}</ol></section>'
        )
    return filters, main


def reading_main():
    """Reading page: "Reading now", then by year finished; type and field filters."""
    types = sorted({str(r.get("type", "")) for r in READING if r.get("type")})
    fields = sorted({str(r.get("field", "")) for r in READING if r.get("field")})
    filters = ""
    if len(types) > 1:
        filters += filter_group("type", "type", [(t, t + "s") for t in types])
    if fields:
        filters += filter_group("field", "field", [(f, f) for f in fields])
    filters = f'<div class="filters" data-filters>{filters}</div>' if filters else ""

    def year_of(r):
        d = to_date(r.get("read", "")) if r.get("read") else None
        if d:
            return d.year
        try:
            return int(str(r.get("read", ""))[:4])
        except ValueError:
            return 0

    def item(r):
        title = r["title"]
        if r.get("url"):
            title = f'<a href="{r["url"]}">{title}</a>'
        bits = [x for x in [r.get("authors"), f'({r["year"]})' if r.get("year") else ""] if x]
        cite = " ".join(str(b) for b in bits)
        cite = f"{cite}. <i>{title}</i>." if cite else f"<i>{title}</i>."
        if r.get("venue"):
            cite += f' {r["venue"]}.'
        field = f' <span class="row-field">{r["field"]}</span>' if r.get("field") else ""
        links = []
        for key in ("note", "post"):
            s = r.get(key)
            if s in POSTS_BY_SLUG:
                q = POSTS_BY_SLUG[s]
                what = "note" if q["is_note"] else ("essay" if q["kind"] == "essay" else "post")
                links.append(f'<a class="xref" href="posts/{s}/index.html">→ {what}: {q["meta"].get("title", s)}</a>')
        take = r["take"]
        take_html = f'<p class="reading-take">{take} {" ".join(links)}</p>' if (take or links) else ""
        return (
            f'<li class="reading-item" id="r-{r["id"]}" data-type="{escape(str(r.get("type", "")))}" '
            f'data-field="{escape(str(r.get("field", "")))}">'
            f'<p class="reading-cite">{cite}{field}</p>{take_html}</li>'
        )

    now = [r for r in READING if str(r.get("status", "")).lower() == "reading"]
    done = [r for r in READING if r not in now]
    done.sort(key=year_of, reverse=True)
    main = ""
    if now:
        main += (
            '<section class="year-group" data-filter-scope><h2 class="year-head">Reading now</h2>'
            f'<ul class="reading-list">{"".join(item(r) for r in now)}</ul></section>'
        )
    for year, rs in itertools.groupby(done, key=year_of):
        label = year or "earlier"
        main += (
            f'<section class="year-group" data-filter-scope><h2 class="year-head">{label}</h2>'
            f'<ul class="reading-list">{"".join(item(r) for r in rs)}</ul></section>'
        )
    return filters, main


def glossary_main():
    items = ""
    for slug, e in sorted(GLOSSARY.items(), key=lambda kv: kv[1]["term"].lower()):
        uses = sorted(GLOSSARY_USES.get(slug, {}).values(), key=lambda p: p["date"], reverse=True)
        used = ""
        if uses:
            used = (
                '<p class="gloss-uses">Used in: '
                + ", ".join(
                    f'<a href="posts/{p["slug"]}/index.html">{p["meta"].get("title", p["slug"])}</a>'
                    for p in uses
                )
                + "</p>"
            )
        items += f'<div class="gloss-entry" id="g-{slug}"><dt>{e["term"]}</dt><dd>{e["html"]}{used}</dd></div>'
    return f'<dl class="glossary">{items}</dl>'


def build_page(source, cfg, posts=None):
    """Build a static page from pages/name.typ, or from (stem, meta) for a
    generated page with no source file."""
    if isinstance(source, tuple):
        stem, meta, body = *source, ""
    else:
        stem = source.stem
        meta, body = load_typ(source)

    content_html = contents(finish(body, PAGES_DIR))[0]
    # sections are numbered in posts only
    content_html = re.sub(r'(<h\d[^>]*) class="sec-[^"]*">(?:<span class="secnum">.*?</span>)?', r"\1>", content_html)
    title = meta.get("title", stem.replace("-", " ").title())
    intro = (
        f'<div class="page-intro prose">{content_html}</div>' if body.strip() else ""
    )
    heading = f'<h1 class="page-title">{title}</h1>'

    layout = meta.get("layout")
    if layout == "projects":
        head, main = heading + intro, software_grid(cfg.get("projects", []))
    elif layout == "blog":
        filters, main = writing_main(posts or [])
        head = heading + intro + filters
    elif layout == "reading":
        filters, main = reading_main()
        head = heading + intro + filters
    elif layout == "glossary":
        head, main = heading + intro, glossary_main()
    else:
        head, main = heading, f'<div class="prose">{content_html}</div>'

    html = render_page(
        title,
        f'<div class="page split"><div class="split-head">{head}</div>'
        f'<div class="split-body">{main}</div></div>',
        cfg,
        root_rel="",
        page_id=stem,
    )

    out_name = stem + ".html"
    (OUT_DIR / out_name).write_text(html)
    print(f"  page  → {out_name}")


def write_glossary_index():
    data = {}
    for slug, e in GLOSSARY.items():
        data[slug] = {"term": smarten(e["term"]), "html": smarten(e["html"]), "uses": len(GLOSSARY_USES.get(slug, {}))}
    (OUT_DIR / "glossary-index.js").write_text("window.__GLOSSARY__ = " + json.dumps(data) + ";")


def write_search_index(posts, cfg):
    """Everything searchable, with the text to match and to show as a snippet."""
    items = []
    for p in posts:
        m = p["meta"]
        text = " ".join(
            text_of(smarten(str(x)))
            for x in [m.get("description", ""), m.get("abstract", ""), " · ".join(p["headings"])]
            if x
        )
        if p["is_note"] or not text.strip():
            text = (text + " " + p["excerpt"]).strip()
        items.append(
            {
                "title": text_of(smarten(str(m.get("title", p["slug"])))),
                "url": f"posts/{p['slug']}/index.html",
                "kind": "note" if p["is_note"] else "post",
                "field": text_of(str(m.get("field", ""))),
                "text": re.sub(r"\s+", " ", text)[:1500],
            }
        )
    for r in READING:
        items.append(
            {
                "title": strip_tags(smarten(str(r["title"]))).strip(),
                "url": f"reading.html#r-{r['id']}",
                "kind": "reading",
                "field": str(r.get("field", "")),
                "text": " ".join(text_of(smarten(str(r.get(k, "")))) for k in ("authors", "venue", "take")),
            }
        )
    for proj in cfg.get("projects", []):
        items.append(
            {
                "title": proj.get("name", ""),
                "url": proj.get("href", proj.get("url", "#")),
                "kind": "software",
                "field": str(proj.get("lang", "")),
                "text": strip_tags(smarten(str(proj.get("description", "")))),
            }
        )
    for slug, e in GLOSSARY.items():
        items.append(
            {
                "title": smarten(e["term"]),
                "url": f"glossary.html#g-{slug}",
                "kind": "glossary",
                "field": "",
                "text": text_of(smarten(e["html"])),
            }
        )
    (OUT_DIR / "search-index.js").write_text(
        "window.__SEARCH_INDEX__ = " + json.dumps(items) + ";"
    )
    print("  index → search-index.js")


# ── Build ─────────────────────────────────────────────────────────────────────


def cmd_build(drafts=False):
    """Build the site. Drafts are skipped unless drafts is true, and any
    output an earlier build left for them is removed."""
    cfg = load_config()
    load_glossary()
    load_reading()
    GLOSSARY_USES.clear()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # Write CSS
    (OUT_DIR / "style.css").write_text(load_css() + MATH_CSS_HEAD + math_css())
    print("  css   → style.css")

    # Copy theme assets (js, etc.) to output root
    for item in THEME_DIR.iterdir():
        if item.suffix in (".js",):
            shutil.copy2(item, OUT_DIR / item.name)
    (OUT_DIR / "fonts").mkdir(exist_ok=True)
    for font in (THEME_DIR / "fonts").glob("*.woff2"):
        shutil.copy2(font, OUT_DIR / "fonts" / font.name)
    print("  theme → copied")

    posts, skipped = find_posts(drafts)
    for slug in skipped:
        if (OUT_DIR / "posts" / slug).exists():
            shutil.rmtree(OUT_DIR / "posts" / slug)
        print(f"  draft → skipped {slug}")
    POSTS_BY_SLUG.clear()
    POSTS_BY_SLUG.update({p["slug"]: p for p in posts})
    series = find_series(posts)

    # Build posts. Notes and posts each get their own previous/next chain
    # (both lists newest first: older = next index, newer = previous index).
    for group in ([p for p in posts if not p["is_note"]], [p for p in posts if p["is_note"]]):
        for i, post in enumerate(group):
            build_post(
                post,
                cfg,
                older=group[i + 1] if i + 1 < len(group) else None,
                newer=group[i - 1] if i > 0 else None,
                series=series.get(post["slug"]),
            )

    # Pages come after posts: the writing page, glossary and search use what
    # the posts' builds collected.
    sources = sorted(PAGES_DIR.glob("*.typ")) if PAGES_DIR.exists() else []
    stems = {s.stem for s in sources}
    for src in sources:
        build_page(src, cfg, posts=posts)
    if READING and "reading" not in stems:
        build_page(("reading", {"title": "Reading", "layout": "reading"}), cfg)
    if GLOSSARY and "glossary" not in stems:
        build_page(("glossary", {"title": "Glossary", "layout": "glossary"}), cfg)

    write_glossary_index()
    write_search_index(posts, cfg)
    build_index(posts, cfg)

    n_notes = sum(p["is_note"] for p in posts)
    n_drafts = sum(p["is_draft"] for p in posts)
    incl = f", including {n_drafts} draft(s)," if n_drafts else ""
    print(f"\nBuilt {len(posts) - n_notes} post(s) and {n_notes} note(s){incl} → {OUT_DIR}/")


# ── Serve ─────────────────────────────────────────────────────────────────────


def cmd_serve(port=8080, drafts=False):
    cmd_build(drafts)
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


def cmd_new(title, note=False):
    today = datetime.date.today().isoformat()
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    name = f"{today}-{slug}"
    post_dir = PAGES_DIR / name
    post_dir.mkdir(parents=True, exist_ok=True)
    typ_file = post_dir / "index.typ"
    if typ_file.exists():
        print(f"Already exists: {typ_file}")
        return
    if note:
        typ_file.write_text(f"""\
#import "/theme/post.typ": *

#show: post.with(
  title: {string(title)},
  date: "{today}",
  draft: true,  // remove when finished
  kind: "note",
  field: "",
  // from: "2026-01-01-some-post",     // what it grew out of
  // became: "2026-02-01-later-post",  // what it turned into
)

A short observation. Notes can use maths, code, glossary links and
#aside[margin notes] like posts do.
""")
        print(f"Created: {typ_file}")
        return
    typ_file.write_text(f"""\
#import "/theme/post.typ": *

#show: post.with(
  title: {string(title)},
  description: "One-line summary of the post.",
  author: "",
  date: "{today}",
  draft: true,  // remove when finished
  field: "",
  kind: "research note",  // or: essay, note
  // abstract: [What the post shows, in two sentences.],
  // code: "https://github.com/…",
  // lead_figure: image("assets/lead.svg"),
  // lead_caption: [One-sentence takeaway of the whole post.],
  // series: "Series name",
  // part: 1,
  // series_upcoming: ("Title of a later part",),
  // revisions: ((date: "{today}", note: [What changed.]),),
)

#epigraph(attribution: [Author, _Work_])[An optional opening quote.]

Write your post here.

= Section heading <sec-intro>

Body text. Inline math: $E = m c^2$. A numbered equation:

$ integral_0^oo e^(-x^2) dif x = sqrt(pi) / 2 $ <eq:gauss>

#aside[A margin note. It can hold anything a post can, such as a figure.]

#thm[State a theorem here. _Markup_ works inside.] <thm-main>

#pf[
  The idea of the proof.

  #step[First step][The working.]
  #step[Second step][More working.]
]

By @thm-main and @eq:gauss, see @sec-intro.
""")
    print(f"Created: {typ_file}")


# ── Entry point ───────────────────────────────────────────────────────────────


def main():
    args = sys.argv[1:]
    drafts = "--all" in args
    if not args or args[0] in ("build", "--all"):
        cmd_build(drafts)
    elif args[0] == "serve":
        rest = [a for a in args[1:] if a != "--all"]
        port = int(rest[0]) if rest else 8080
        cmd_serve(port, drafts)
    elif args[0] == "new":
        rest = [a for a in args[1:] if a != "--note"]
        if not rest:
            print('Usage: python ssg.py new "Post Title" [--note]')
            sys.exit(1)
        cmd_new(" ".join(rest), note="--note" in args)
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except TypstError as e:
        sys.exit(f"\n{e}")
