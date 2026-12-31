#!/usr/bin/env python3
"""
ssg.py — minimal static site generator

Usage:
  python ssg.py build          build site → docs/
  python ssg.py serve [port]   build + serve locally (default 8080)
  python ssg.py new "Title"    scaffold a new post   (add --note for a note)

  Posts marked "draft: true" are left out of build and serve; add --all to
  include them.

  Each post also gets a PDF, posts/<slug>/assets/<name>.pdf, made with Typst
  (see pdf.py). Without Typst its PDF button prints from the browser instead.

Source layout:
  config.yml                   site metadata + nav
  reading.yml                  reading list (optional) → reading.html
  glossary.yml                 glossary terms (optional) → glossary.html
  pages/about.md               static pages
  pages/YYYY-MM-DD-slug/       post directory
    index.Rmd                  post content (YAML frontmatter + R Markdown)
    figures/                   knitr figure output (auto-generated)
    assets/                    static images, etc.

Front matter (all optional except title):
  draft: true                  unfinished: only built with --all
  kind: research note | essay | note
  field, description, abstract, affiliation, code, lead_figure, lead_caption
  series: "Name"   part: 2   series_upcoming: ["Title of a later part"]
  revisions:       - {date: 2027-01-10, note: "Corrected the constant in Theorem 1."}
  from: slug       became: slug          (notes: where it came from / went)

Markdown extras:
  :::thm Name {#label} / :::dfn Name / :::rmk Name
    → amsthm-style blocks (plain / definition / remark), named freely and
      sharing one counter: ":::dfn" then ":::thm Lemma (Pinsker)" gives
      "Definition 1." then "Lemma 2 (Pinsker)."
  :::pf [Name]                 → proof, "Proof." … ∎
    :::step Summary            → a collapsible step inside a proof, (i) (ii) …
  @label                       → "Theorem 2", "Figure 3", "§2.1" as a link with
                                 a hover preview; labels come from {#label}
                                 on environments, images and headings
  \\label{eq:x} / \\eqref{eq:x}  → numbered equations (MathJax, AMS style)
  [[term]] or [[text|term]]    → glossary link with a hover definition
  :::details [Name]            → collapsible <details>; default "Details"
  :::epigraph                  → opening quote; end with a "— Author" line
  :::marginfig                 → an image set in the margin, numbered with figures
  :::parallel [Caption]        → side-by-side texts, containing
    :::original [lang]  /  :::translation
  :::dialogue                  → lines written "Speaker: text"
  :::anything                  → <div class="anything"> (content is markdown)
  :aside[text]                 → numbered margin note, inline mid-paragraph. It
                                 can run over several lines and hold any of the
                                 Markdown here: display maths, tables, lists,
                                 code, images, ::: blocks, …
  ![caption](path){#fig-x}     → numbered figure with a caption
  $...$  and  $$...$$          → rendered by MathJax
  ```lang  fenced code         → syntax-highlighted via Pygments
  "text", 'text', -- and ---   → curly quotes, en and em dashes, except in code
                                 and maths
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
import textwrap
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
from markdown.extensions.toc import TocExtension, slugify as toc_slugify
from markdown.inlinepatterns import InlineProcessor
from markdown.preprocessors import Preprocessor
from markdown.treeprocessors import Treeprocessor
from markdown.util import HTML_PLACEHOLDER_RE
import xml.etree.ElementTree as etree
from pygments.formatters import HtmlFormatter

from pdf import MATH_RE, write_pdf

ROOT = Path(__file__).parent
PAGES_DIR = ROOT / "pages"
THEME_DIR = ROOT / "theme"
OUT_DIR = ROOT / "docs"

# Site-wide data filled in by cmd_build
GLOSSARY = {}  # slug → {"term", "definition", "aliases"}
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


# ── Markdown extension: fenced divs (:::class ... :::) ────────────────────────


# Theorem-like environments: class → default name when none is given.
ENV_DEFAULTS = {"thm": "Theorem", "dfn": "Definition", "rmk": "Remark", "pf": "Proof"}

# Collapsible environments: class → default summary when no name is given.
COLLAPSIBLE_DEFAULTS = {"details": "Details"}

# A trailing {#label} on an opening line, image or heading.
LABEL_RE = re.compile(r"\s*\{#([A-Za-z][\w:.-]*)\}\s*$")


class FencedDivPreprocessor(Preprocessor):
    """Convert :::class\n...\n::: to <div class='class' markdown='1'>...</div>.

    For the environments in ENV_DEFAULTS the rest of the opening line is the
    instance's name, optionally followed by a parenthesised note and a
    {#label}. All numbered environments share one counter, so a definition
    then a theorem gives Definition 1, Theorem 2. Proofs are not numbered.
    Labels are recorded in md.ssg_refs for @label cross-references.

    Margin notes (md.ssg_notes) are converted when their mark is reached, so
    environments in them are counted in reading order. They are then set as
    blocks at the end of the text, for NotePlacer to move into place.
    """

    OPEN = re.compile(r"^:::(\w+)(?:[ \t]+(.*?))?\s*$")
    CLOSE = re.compile(r"^:::\s*$")
    NAME = re.compile(r"^(.*?)\s*(\(.*\))?$")
    # lines that can't take an inline label in front of them
    BLOCK_START = re.compile(r"^(SSGMATH\d+ENDMATH$|```|<|[-+*] |\d+\. |#|>)")
    LANG = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]+)?$")

    def run(self, lines):
        self.count = 0
        self.notes = {}
        out = self._convert(lines)
        for n in range(len(self.md.ssg_notes)):  # any marked elsewhere, as in a name
            self._convert_note(n)
        for n, note in self.notes.items():
            out += ["", f'<div class="aside-note" data-note="{n}" markdown="1">', "", *note, "", "</div>"]
        return out

    def _convert_note(self, n):
        if n not in self.notes:
            self.notes[n] = []
            self.notes[n] = self._convert(self.md.ssg_notes[n].split("\n"))

    def _label(self, cls, arg, anchor):
        if cls not in ENV_DEFAULTS:
            return ""
        m = self.NAME.match(arg or "")
        name = m.group(1) or ENV_DEFAULTS[cls]
        note = f" {m.group(2)}" if m.group(2) else ""
        if cls == "pf":
            ref, label = name, f"{name}{note}."
        else:
            self.count += 1
            ref, label = f"{name} {self.count}", f"{name} {self.count}{note}."
        if anchor:
            self.md.ssg_refs[anchor] = ref
        return label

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
                for mark in NOTE_MARK_RE.finditer(lines[i]):
                    self._convert_note(int(mark.group(1)))
                out.append(lines[i])
                i += 1
                continue
            cls = m.group(1)
            arg = m.group(2) or ""
            lm = LABEL_RE.search(arg)
            anchor = lm.group(1) if lm else ""
            if lm:
                arg = arg[: lm.start()]
            label = self._label(cls, arg, anchor)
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
            id_attr = f' id="{anchor}"' if anchor else ""
            if cls in COLLAPSIBLE_DEFAULTS:
                name = arg.strip() or COLLAPSIBLE_DEFAULTS[cls]
                out += [
                    f'<details{id_attr} markdown="1">',
                    f'<summary markdown="span">{name}</summary>',
                    '<div class="details-body" markdown="1">',
                    "",
                    *inner,
                    "",
                    "</div>",
                    "</details>",
                ]
                continue
            if cls == "step":
                out += [
                    f'<details class="step"{id_attr} markdown="1">',
                    f'<summary markdown="span">{arg.strip() or "Step"}</summary>',
                    '<div class="step-body" markdown="1">',
                    "",
                    *inner,
                    "",
                    "</div>",
                    "</details>",
                    "",
                ]
                continue
            if label:
                inner = self._prefix(inner, label)
            extra = ""
            if cls == "original" and self.LANG.match(arg.strip()):
                extra = f' lang="{arg.strip()}"'
            if cls == "parallel" and arg.strip():
                inner = [f'<p class="parallel-caption" markdown="span">{arg.strip()}</p>', ""] + inner
            out += [f'<div class="{cls}"{id_attr}{extra} markdown="1">', "", *inner, "", "</div>"]
        return out


# ── Margin notes ──────────────────────────────────────────────────────────────

NOTE_MARK_RE = re.compile(r":SSGNOTE(\d+):")

# What can hold a bracket that isn't a note's: code, maths and escapes.
_NOTE_TOKEN_RE = re.compile(
    r"""
      ^[ \t>]*(?P<fence>`{3,}|~{3,})[^\n]*\n.*?^[ \t>]*(?P=fence)(?=[ \t]*(?:\]|$))
    | (?<![\\`])(?P<ticks>`+)(?!`)(?:(?!\n[ \t]*\n).)+?(?<!`)(?P=ticks)(?!`)
    | \\.
    | \$\$.+?\$\$
    | \$(?:\\[^\n]|[^\\$\n])+\$
    | (?P<note>:aside\[)
    | (?P<open>\[)
    | (?P<close>\])
    """,
    re.DOTALL | re.MULTILINE | re.VERBOSE,
)


def extract_notes(text, notes=None):
    """Take each :aside[…] out of the text, leaving a mark. This comes before
    anything reads the text as blocks, so a note can hold blank lines, tables and
    so on without ending the paragraph it is in. Returns (text, notes)."""
    notes = [] if notes is None else notes
    out, pos = "", 0
    start = depth = 0
    tokens = _NOTE_TOKEN_RE.finditer(text)
    while True:
        m = next(tokens, None)
        if m is None:
            if not depth:
                return out + text[pos:], notes
            # never closed: leave it as it is, and look for notes after it
            print(f"  warn  margin note has no closing bracket: {text[start:start + 50]!r}")
            depth = 0
            tokens = _NOTE_TOKEN_RE.finditer(text, start + len(":aside["))
        elif not depth:
            if m.group("note"):
                start, depth = m.start(), 1
        elif m.group("note") or m.group("open"):
            depth += 1
        elif m.group("close"):
            depth -= 1
            if not depth:
                n = len(notes)
                notes.append("")  # keep the place: a note inside this one comes after it
                inner = _outdent(text[start + len(":aside[") : m.start()], text[:start])
                notes[n] = extract_notes(inner, notes)[0]
                out += text[pos:start] + f":SSGNOTE{n}:"
                pos = m.end()


def _outdent(note, before):
    """A note's lines without the indent (or >) of the list or quote it is in."""
    first, _, rest = note.partition("\n")
    quotes = re.match(r"(?:[ \t]*>)*", before[before.rfind("\n") + 1 :]).group().count(">")
    rest = re.sub(rf"^(?:[ \t]*> ?){{0,{quotes}}}", "", rest, flags=re.MULTILINE)
    return f"{first.strip()}\n{textwrap.dedent(rest)}".strip()


class NoteMarkProcessor(InlineProcessor):
    def handleMatch(self, m, data):
        return etree.Element("sup", {"class": "aside-ref", "data-note": m.group(1)}), m.start(0), m.end(0)


class NoteHeadingProcessor(Treeprocessor):
    """Headings in notes become bold lines, so they stay out of the contents."""

    def run(self, root):
        for note in root.iter("div"):
            if note.get("data-note"):
                for el in list(note.iter()):
                    if re.fullmatch(r"h[1-6]", str(el.tag)):
                        bold = etree.Element("strong")
                        bold.text, el.text = el.text, None
                        bold.extend(list(el))
                        el[:] = [bold]
                        el.tag = "p"
                        add_class(el, "aside-heading")


class NotePlacer(Treeprocessor):
    """Moves each note to just after its mark, numbering them in reading order.
    A note of plain text is a <span>; one with blocks in it is a <div>, which
    set_notes then makes room for."""

    def run(self, root):
        self.notes = {}
        self.count = 0
        for parent in list(root.iter()):
            for el in list(parent):
                if el.tag == "div" and el.get("data-note"):
                    self.notes[el.attrib.pop("data-note")] = el
                    parent.remove(el)
        self._place(root)

    def _place(self, parent, outer=None):
        """outer: when inside a note, the list of notes to put after that one."""
        i = 0
        while i < len(parent):
            el = parent[i]
            i += 1
            if el.tag != "sup" or not el.get("data-note"):
                self._place(el, outer)
                continue
            note = self.notes.pop(el.attrib.pop("data-note"), None)
            if note is None:
                continue
            self.count += 1
            el.text = str(self.count)
            placed = [self._number(note, el.text)]
            self._place(placed[0], placed)
            if outer is not None:
                outer += placed
                continue
            placed[-1].tail, el.tail = el.tail, None
            for note in placed:
                parent.insert(i, note)
                i += 1

    def _number(self, note, number):
        """Set the number at the start of the note's text, or on its own if the
        note starts with something else (an equation, a table, …)."""
        note.tail = None
        first = note[0] if len(note) else None
        lead = note
        if first is None:
            note.tag = "span"
        elif first.tag == "p" and not self._stands_alone(first):
            lead = first
            if len(note) == 1:
                note, note.tag, note.tail = first, "span", None
                add_class(note, "aside-note")
        for parent in list(note.iter()):
            for i, el in enumerate(parent):
                if el.tag == "table":  # so that a wide one scrolls
                    wrap = etree.Element("div", {"class": "table-scroll"})
                    wrap.tail, el.tail = el.tail, None
                    parent[i] = wrap
                    wrap.append(el)
        num = etree.Element("span", {"class": "aside-num"})
        num.text, num.tail, lead.text = number, lead.text, None
        lead.insert(0, num)
        return note

    def _stands_alone(self, p):
        """Is the paragraph just an image, a display equation, or a placeholder
        for a block of code or HTML?"""
        text = (p.text or "").strip()
        if len(p):
            return len(p) == 1 and p[0].tag == "img" and not text and not (p[0].tail or "").strip()
        if m := re.fullmatch(r"SSGMATH(\d+)ENDMATH", text):
            return not re.match(r"\$[^$]", self.md.ssg_math[int(m.group(1))])
        if m := HTML_PLACEHOLDER_RE.fullmatch(text):
            html = self.md.htmlStash.rawHtmlBlocks[int(m.group(1))]
            return self.md.postprocessors["raw_html"].isblocklevel(str(html))
        return False


def add_class(el, name):
    el.set("class", f"{name} {el.get('class', '')}".strip())


def lift_notes(html):
    """Take the margin notes out of rendered HTML → (html, notes), leaving
    SSGLIFTED0 and so on. set_notes puts them back."""
    out, notes, pos = [], [], 0
    for m in re.finditer(r'<(div|span) class="aside-note[ "]', html):
        if m.start() < pos:
            continue
        depth = 0
        for tag in re.finditer(rf"<(/?){m.group(1)}\b[^>]*>", html[m.start() :]):
            depth += -1 if tag.group(1) else 1
            if depth == 0:
                out += [html[pos : m.start()], f"SSGLIFTED{len(notes)}END"]
                pos = m.start() + tag.end()
                notes.append(html[m.start() : pos])
                break
    return "".join(out) + html[pos:], notes


def set_notes(html, notes):
    """Put lifted notes back. A <p> can't contain a <div>, so a paragraph with a
    block note in it becomes <div class="para">, styled the same."""

    def _para(m):
        if not any(notes[int(n)].startswith("<div") for n in re.findall(r"SSGLIFTED(\d+)END", m.group(2))):
            return m.group(0)
        attrs = m.group(1)
        attrs = attrs.replace('class="', 'class="para ', 1) if 'class="' in attrs else f' class="para"{attrs}'
        return f"<div{attrs}>{m.group(2)}</div>"

    html = re.sub(r"<p((?:\s[^>]*)?)>((?:(?!</p>).)*)</p>", _para, html, flags=re.DOTALL)
    return re.sub(r"SSGLIFTED(\d+)END", lambda m: notes[int(m.group(1))], html)


class GlossaryInlineProcessor(InlineProcessor):
    """[[term]] or [[shown text|term]] → a link to the glossary entry. The
    href starts with SSGROOT/, replaced with the page's root path later."""

    def __init__(self, md):
        super().__init__(r"\[\[([^\]|\n]+?)(?:\|([^\]\n]+?))?\]\]", md)

    def handleMatch(self, m, data):
        shown = m.group(1).strip()
        entry = lookup_term((m.group(2) or m.group(1)).strip())
        if not entry:
            print(f"  warn  glossary term not found: {shown!r}")
            el = etree.Element("span")
            el.text = shown
            return el, m.start(0), m.end(0)
        self.md.ssg_terms.add(entry["slug"])
        a = etree.Element(
            "a",
            {
                "class": "gloss",
                "href": f"SSGROOT/glossary.html#g-{entry['slug']}",
                "data-term": entry["slug"],
            },
        )
        a.text = shown
        return a, m.start(0), m.end(0)


class FencedDivExtension(Extension):
    def extendMarkdown(self, md):
        md.ssg_refs = {}
        md.ssg_terms = set()
        md.ssg_notes, md.ssg_math = [], []  # filled in by render()
        md.preprocessors.register(FencedDivPreprocessor(md), "fenced_div", 175)
        # above links (160) so they don't claim the brackets; below code (190)
        md.inlinePatterns.register(GlossaryInlineProcessor(md), "glossary", 177)
        md.inlinePatterns.register(NoteMarkProcessor(NOTE_MARK_RE.pattern, md), "note_mark", 175)
        # after inline (20), either side of toc (5)
        md.treeprocessors.register(NoteHeadingProcessor(md), "note_heading", 15)
        md.treeprocessors.register(NotePlacer(md), "note_placer", 4)


# ── Math protection ────────────────────────────────────────────────────────────

_PLACEHOLDER = "SSGMATH{}ENDMATH"

# One left-to-right scan, so a `$` inside code or written \$ never opens math.
_MATH_RE = re.compile(
    r"""
      ^(?P<fence>`{3,}|~{3,})[^\n]*\n.*?^(?P=fence)[ ]*$      # fenced code
    | (?<![\\`])(?P<ticks>`+)(?!`)(?:(?!\n[ \t]*\n).)+?
      (?<!`)(?P=ticks)(?!`)                                  # inline code
    | \\\$                                                   # escaped dollar
    | (?P<display>\$\$.+?\$\$)
    | (?P<inline>\$(?:\\[^\n]|[^\\$\n])+\$)
    """,
    re.DOTALL | re.MULTILINE | re.VERBOSE,
)


def protect_math(text, stash):
    """Replace LaTeX math with placeholders so markdown can't mangle it, adding
    it to stash. Code is left alone."""

    def store_display(m):
        tex = m.group(0)
        # A labelled display equation is numbered: MathJax's AMS mode only
        # numbers equation-type environments, not bare $$…$$.
        inner = tex[2:-2]
        if "\\label{" in inner and "\\begin{" not in inner:
            tex = "\\begin{equation}" + inner + "\\end{equation}"
        stash.append(tex)
        # Surround display math with blank lines so it becomes its own block.
        # Otherwise the nl2br extension turns the newlines flanking the
        # collapsed placeholder into <br>, forcing a stray line break after
        # every display equation.
        return f"\n\n{_PLACEHOLDER.format(len(stash) - 1)}\n\n"

    def store_inline(m):
        stash.append(m.group(0))
        return _PLACEHOLDER.format(len(stash) - 1)

    def store(m):
        if m.group("display"):
            return store_display(m)
        if m.group("inline"):
            return store_inline(m)
        return m.group(0)

    return _MATH_RE.sub(store, text)


def restore_math(html, stash):
    """Put the math back, escaped: in $a<b$ the browser would read <b as a tag."""
    for i, orig in enumerate(stash):
        html = html.replace(_PLACEHOLDER.format(i), escape(orig, quote=False))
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

def heading_slug(value, separator):
    """Heading id, leaving out math (still a numbered placeholder here)."""
    return toc_slugify(re.sub(r"SSGMATH\d+ENDMATH", "", value), separator)


def make_md():
    return markdown.Markdown(
        extensions=[
            FencedCodeExtension(),
            FencedDivExtension(),
            TableExtension(),
            TocExtension(permalink=False, slugify=heading_slug),
            FootnoteExtension(BACKLINK_TEXT="↑"),
            CodeHiliteExtension(
                css_class="codehilite",
                guess_lang=False,
                pygments_lang_class=True,
                pygments_formatter=LangHtmlFormatter,
            ),
            MarkdownInHtmlExtension(),
            "attr_list",
            "nl2br",
        ]
    )


def render(text):
    """Markdown → (html, toc, md). md.ssg_refs holds environment labels and
    md.ssg_terms the glossary terms used. Pass the HTML through lift_notes and
    set_notes before using it."""
    md = make_md()
    text, notes = extract_notes(text)
    text = protect_math(text, md.ssg_math)
    md.ssg_notes = [protect_math(note, md.ssg_math) for note in notes]
    html = md.convert(text)
    while NOTE_MARK_RE.search(html):  # in raw HTML, which isn't read as Markdown
        html = NOTE_MARK_RE.sub(lambda m: f":aside[{md.ssg_notes[int(m.group(1))]}]", html)
    return restore_math(html, md.ssg_math), restore_math(md.toc, md.ssg_math), md


def render_markdown(text):
    html, toc, _ = render(text)
    return set_notes(*lift_notes(html)), toc


def render_inline(text):
    """Markdown for one line of text, without the wrapping <p>."""
    html, _ = render_markdown(re.sub(r"\s*\n\s*", " ", str(text).strip()))
    return re.sub(r"^\s*<p>(.*)</p>\s*$", r"\1", html, flags=re.DOTALL)


# ── Quotes and dashes ─────────────────────────────────────────────────────────

_TAG_RE = re.compile(
    r"""<(?P<code>pre|code|script|style|textarea)\b.*?</(?P=code)>
      | <!--.*?-->
      | <(?P<close>/?)(?P<tag>[a-zA-Z][\w-]*)(?P<attrs>(?:[^>"']|"[^"]*"|'[^']*')*)>""",
    re.DOTALL | re.VERBOSE,
)
# Tags a quotation can run through: "<em>word</em>" is read as "word". Any other
# tag separates the text on its two sides, as a space would.
_PROSE_TAGS = {"a", "b", "strong", "i", "em", "sup", "sub", "u", "s", "mark", "small", "del", "ins"}


def smarten(html):
    """Straight quotes → curly ones, -- → – and --- → —, in text only (never in
    tags, code or maths)."""
    main, notes, spans = [], [], []
    out, pos = main, 0  # lists of (character, its start and end in html)
    for m in [*_TAG_RE.finditer(html), None]:
        text = html[pos : m.start() if m else None]
        text = MATH_RE.sub(lambda x: "x" * len(x.group()), text)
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


_BLOCK_IMG_RE = re.compile(r"<p>\s*(<img\b[^>]*?>)\s*</p>")


def inline_figures(html: str, base_dir: Path, start=1, refs=None) -> str:
    """Turn a standalone block image into a numbered <figure> whose caption
    is its alt text. An {#id} on the image moves to the figure and becomes a
    cross-reference target ("Figure n").

    A local .svg marked theme-aware (a `data-themed` attribute on its root) is
    inlined — its markup spliced into the page — so it inherits the page theme
    via style.css. Other images stay as <img> (grayscale diagrams rely on the
    light-mode invert filter, which would be lost if inlined).
    """
    counter = [start - 1]

    def _repl(m):
        img = m.group(1)
        alt_m = re.search(r'alt="([^"]*)"', img)
        src_m = re.search(r'src="([^"]*)"', img)
        id_m = re.search(r'\sid="([^"]*)"', img)
        alt = alt_m.group(1) if alt_m else ""
        src = src_m.group(1) if src_m else ""
        fid = id_m.group(1) if id_m else ""
        if id_m:
            img = img.replace(id_m.group(0), "")
        counter[0] += 1
        n = counter[0]
        if fid and refs is not None:
            refs[fid] = f"Figure {n}"
        caption = f"<figcaption><b>Figure {n}.</b> {alt}</figcaption>" if alt else ""
        media = themed_svg(src, base_dir) or img
        id_attr = f' id="{fid}"' if fid else ""
        return f'<figure{id_attr}><div class="fig-media">{media}</div>{caption}</figure>'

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


def number_sections(html: str, toc: str, refs=None):
    """Number headings n / n.m / n.m.k, counting from the highest level the
    document actually uses, and mirror the numbers into the TOC links.
    Numbered headings become cross-reference targets ("§n").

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
            if refs is not None:
                refs.setdefault(id_m.group(1), f"§{num}")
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


_XREF_RE = re.compile(r"(?<![\w.@/:\\-])@([A-Za-z][\w:.-]*\w|[A-Za-z])")
_XREF_SKIP = {"code", "pre", "a", "script", "style", "summary"}


def resolve_xrefs(html: str, refs: dict) -> str:
    """@label → <a class="xref" href="#label">Theorem 2</a>, in text only
    (never inside code, links or scripts). Unknown labels are left alone, so
    e-mail addresses and stray @s are safe."""
    if not refs:
        return html
    out, depth = [], 0
    for part in re.split(r"(<[^>]+>)", html):
        if part.startswith("<"):
            m = re.match(r"<(/?)([a-zA-Z][\w-]*)", part)
            if m and m.group(2).lower() in _XREF_SKIP and not part.endswith("/>"):
                depth = max(0, depth - 1) if m.group(1) else depth + 1
            out.append(part)
        elif depth == 0 and "@" in part:
            out.append(
                _XREF_RE.sub(
                    lambda x: (
                        f'<a class="xref" href="#{x.group(1)}">{refs[x.group(1)]}</a>'
                        if x.group(1) in refs
                        else x.group(0)
                    ),
                    part,
                )
            )
        else:
            out.append(part)
    return "".join(out)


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
    """Tag the closing "— Author, Work" paragraph of a block quote or epigraph."""

    def _tag(body):
        return re.sub(
            r"<p>((?:—|&mdash;)(?:(?!</p>).)*</p>)\s*$",
            r'<p class="attribution">\1',
            body,
            flags=re.DOTALL,
        )

    html = re.sub(
        r"<blockquote>(.*?)</blockquote>",
        lambda m: f"<blockquote>{_tag(m.group(1))}</blockquote>",
        html,
        flags=re.DOTALL,
    )
    return re.sub(
        r'(<div class="epigraph"[^>]*>)(.*?)(</div>)',
        lambda m: m.group(1) + _tag(m.group(2).rstrip()) + m.group(3),
        html,
        flags=re.DOTALL,
    )


def mark_dialogue(html: str) -> str:
    """In a :::dialogue block, "Speaker: text" paragraphs get a speaker label."""

    speaker = r"[A-Z][^:<\n]{0,40}"

    def _speakers(m):
        # consecutive lines are one paragraph (nl2br): split them per speaker
        body = re.sub(rf"<br />\s*(?={speaker}:\s)", "</p>\n<p>", m.group(2))
        body = re.sub(rf"<p>({speaker}):\s*", r'<p><span class="speaker">\1.</span> ', body)
        return m.group(1) + body + m.group(3)

    return re.sub(
        r'(<div class="dialogue"[^>]*>)(.*?)(</div>)', _speakers, html, flags=re.DOTALL
    )


def has_math(text):
    """True if the text has TeX outside code (a `$` in R code doesn't count)."""
    text = re.sub(r"^```.*?^```[ \t]*$", "", str(text), flags=re.DOTALL | re.MULTILINE)
    text = re.sub(r"`[^`\n]*`", "", text)
    return bool(
        re.search(r"\$\$|\$[^\s$][^$\n]*?\$|\\\(|\\\[|\\begin\{|\\eqref\{|\\ref\{", text)
    )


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
    {term, definition, aliases: [..]}. Definitions are markdown."""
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
            # YAML block scalars keep line breaks, which nl2br would turn into <br>
            "definition": re.sub(r"(?<!\n)\n(?!\n)", " ", str(it.get("definition", "")).strip()),
            "aliases": [str(a) for a in it.get("aliases", []) or []],
        }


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
    venue, type (paper, book, …), field, take (markdown), url, status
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
            '<script>MathJax={tex:{inlineMath:[["$","$"],["\\\\(","\\\\)"]],tags:"ams"},'
            'options:{skipHtmlTags:["script","noscript","style","textarea","pre","code"]}};</script>'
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
    return smarten(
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
                "date": date,
                "kind": kind,
                "is_note": kind == "note",
                "is_draft": bool(meta.get("draft")),
                "read_time": read_time(body_text(text)),
                "headings": [],
                "excerpt": "",
            }
        )

    posts.sort(key=lambda p: p["date"], reverse=True)
    return posts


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
            f'<span class="rev-note">{render_inline(note)}</span></li>'
        )
    return (
        '<section class="revisions" id="revisions" aria-label="Revisions">'
        f'<p class="revisions-label">Revisions</p><ol>{rows}</ol></section>'
    )


# Prints from the reader's browser; replaced by a link once there is a PDF.
PDF_BUTTON = '<button type="button" class="print-link">PDF</button>'


def add_pdf(post, cfg, html, out_dir):
    """Make the post's PDF and return its HTML, linking to it."""
    name = re.sub(r"^\d{4}-\d{2}-\d{2}-?", "", post["slug"]) or post["slug"]
    css = load_css()
    if (post["dir"] / "style.css").exists():
        css += (post["dir"] / "style.css").read_text()
    url = f"{cfg['base_url'].rstrip('/')}/posts/{post['slug']}/" if cfg["base_url"] else ""
    try:
        warnings = write_pdf(html, post, css, ROOT, out_dir / "assets" / f"{name}.pdf", url)
    except RuntimeError as e:
        print(f"  warn  no PDF for {post['slug']}: {e}")
        return html
    for w in warnings:
        print(f"  warn  {name}.pdf: {w}")
    print(f"  pdf   → posts/{post['slug']}/assets/{name}.pdf")
    return html.replace(PDF_BUTTON, f'<a class="print-link" href="assets/{name}.pdf">PDF</a>')


def build_post(post, cfg, older=None, newer=None, series=None):
    text = knit_rmd(post["path"])
    _, body = parse_frontmatter(text)
    meta = post["meta"]
    is_note = post["is_note"]
    is_essay = post["kind"] == "essay"
    out_dir, root_rel = out_path_for_post(post)

    lead = "" if is_note else meta.get("lead_figure", "")
    content_html, toc_html, md = render(body)
    refs = md.ssg_refs
    content_html = inline_figures(content_html, post["dir"], start=2 if lead else 1, refs=refs)
    content_html = mark_knitr_output(content_html)
    content_html, notes = lift_notes(content_html)
    content_html, *notes = [mark_dialogue(mark_attributions(x)) for x in [content_html, *notes]]
    content_html = set_notes(content_html, notes)
    content_html, toc_html = number_sections(content_html, toc_html, refs)
    content_html = resolve_xrefs(content_html, refs)
    content_html = content_html.replace("SSGROOT/", root_rel)
    for term in md.ssg_terms:
        GLOSSARY_USES.setdefault(term, {})[post["slug"]] = post

    # for search: headings and the opening text
    prose = re.sub(
        r'<sup class="aside-ref">.*?</sup>|SSGLIFTED\d+END|<sup id="fnref.*?</sup>',
        "",
        lift_notes(smarten(content_html))[0],
        flags=re.DOTALL,
    )
    post["headings"] = [
        re.sub(r"\s+", " ", strip_tags(h)).strip()
        for h in re.findall(r"<h[1-4][^>]*>(.*?)</h[1-4]>", prose, re.DOTALL)
    ]
    post["excerpt"] = re.sub(r"\s+", " ", strip_tags(prose)).strip()[:600]

    title = meta.get("title", post["slug"])
    subtitle = meta.get("description", meta.get("subtitle", ""))
    abstract = "" if is_note else meta.get("abstract", "")
    math = (
        has_math(body)
        or has_math(str(abstract))
        # glossary previews may show maths even if the post has none
        or any(has_math(GLOSSARY[t]["definition"]) for t in md.ssg_terms)
    )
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
            media = themed_svg(lead, post["dir"]) or f'<img src="{lead}" alt="{escape(caption)}">'
            header += (
                f'<figure class="lead-figure"><div class="fig-media">{media}</div>'
                f"<figcaption><b>Figure 1.</b> {caption}</figcaption></figure>"
            )
        header += "</header>"

        # ── contents
        if "<li" in toc_html:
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
        rev_html = resolve_xrefs(revisions_html(revs), refs) if revs else ""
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

    # Copy everything in the post directory, including the .Rmd source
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
        body_html = add_pdf(post, cfg, body_html, out_dir)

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
        take = render_inline(r["take"]) if r.get("take") else ""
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
        defn, _ = render_markdown(e["definition"])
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
        items += f'<div class="gloss-entry" id="g-{slug}"><dt>{e["term"]}</dt><dd>{defn}{used}</dd></div>'
    return f'<dl class="glossary">{items}</dl>'


def build_page(rmd_file, cfg, posts=None):
    """Build a static page from pages/name.md, or from (stem, meta) for a
    generated page with no source file."""
    if isinstance(rmd_file, tuple):
        stem, meta, body = rmd_file[0], rmd_file[1], ""
    else:
        stem = rmd_file.stem
        meta, body = parse_frontmatter(rmd_file.read_text())

    content_html, _ = render_markdown(body)
    math = has_math(body)
    if meta.get("layout") == "glossary":
        math = math or any(has_math(e["definition"]) for e in GLOSSARY.values())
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
        math=math,
        page_id=stem,
    )

    out_name = stem + ".html"
    (OUT_DIR / out_name).write_text(html)
    print(f"  page  → {out_name}")


def write_glossary_index():
    data = {}
    for slug, e in GLOSSARY.items():
        defn, _ = render_markdown(e["definition"])
        data[slug] = {"term": smarten(e["term"]), "html": smarten(defn), "uses": len(GLOSSARY_USES.get(slug, {}))}
    (OUT_DIR / "glossary-index.js").write_text("window.__GLOSSARY__ = " + json.dumps(data) + ";")


def write_search_index(posts, cfg):
    """Everything searchable, with the text to match and to show as a snippet."""
    items = []
    for p in posts:
        m = p["meta"]
        text = " ".join(
            smarten(str(x))
            for x in [m.get("description", ""), m.get("abstract", ""), " · ".join(p["headings"])]
            if x
        )
        if p["is_note"] or not text.strip():
            text = (text + " " + p["excerpt"]).strip()
        items.append(
            {
                "title": strip_tags(smarten(str(m.get("title", p["slug"])))).strip(),
                "url": f"posts/{p['slug']}/index.html",
                "kind": "note" if p["is_note"] else "post",
                "field": str(m.get("field", "")),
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
                "text": " ".join(smarten(str(r.get(k, ""))) for k in ("authors", "venue", "take")),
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
                "text": re.sub(r"\s+", " ", strip_tags(smarten(render_markdown(e["definition"])[0]))).strip(),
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
    (OUT_DIR / "style.css").write_text(load_css())
    print("  css   → style.css")

    # Copy theme assets (js, etc.) to output root
    for item in THEME_DIR.iterdir():
        if item.suffix in (".js",):
            shutil.copy2(item, OUT_DIR / item.name)
    (OUT_DIR / "fonts").mkdir(exist_ok=True)
    for font in (THEME_DIR / "fonts").glob("*.woff2"):
        shutil.copy2(font, OUT_DIR / "fonts" / font.name)
    print("  theme → copied")

    posts = find_posts()
    if not drafts:
        for post in [p for p in posts if p["is_draft"]]:
            out_dir, _ = out_path_for_post(post)
            if out_dir.exists():
                shutil.rmtree(out_dir)
            print(f"  draft → skipped {post['slug']}")
        posts = [p for p in posts if not p["is_draft"]]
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
    sources = sorted(PAGES_DIR.glob("*.md")) if PAGES_DIR.exists() else []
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
    rmd_file = post_dir / "index.Rmd"
    if rmd_file.exists():
        print(f"Already exists: {rmd_file}")
        return
    if note:
        rmd_file.write_text(f"""---
title: "{title}"
date: {today}
draft: true   # remove when finished
kind: note
field: ""
# from: 2026-01-01-some-post      # what it grew out of
# became: 2026-02-01-later-post   # what it turned into
---

A short observation. Notes can use maths, code, glossary links and
:aside[margin notes] like posts do.
""")
        print(f"Created: {rmd_file}")
        return
    rmd_file.write_text(f"""---
title: "{title}"
description: |
  One-line summary of the post.
author: ""
date: {today}
draft: true   # remove when finished
field: ""
kind: research note   # or: essay, note
# abstract: |
#   What the post shows, in two sentences.
# code: https://github.com/…
# lead_figure: assets/lead.svg
# lead_caption: One-sentence takeaway of the whole post.
# series: "Series name"
# part: 1
# series_upcoming: ["Title of a later part"]
# revisions:
#   - date: {today}
#     note: What changed.
---

:::epigraph
An optional opening quote.

— Author, *Work*
:::

Write your post here.

## Section heading {{#sec-intro}}

Body text. Inline math: $E = mc^2$. A numbered equation:

$$
\\int_0^\\infty e^{{-x^2}} \\, dx = \\frac{{\\sqrt{{\\pi}}}}{{2}} \\label{{eq:gauss}}
$$

```{{r example-plot, echo=FALSE}}
# R code chunks work here; JS widgets become PNG via webshot2
```

:::thm Theorem {{#thm-main}}
State a theorem here. *Markdown* works inside.
:::

:::pf
The idea of the proof.

:::step First step
The working.
:::

:::step Second step
More working.
:::
:::

By @thm-main and \\eqref{{eq:gauss}}, see @sec-intro.
""")
    print(f"Created: {rmd_file}")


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
    main()
