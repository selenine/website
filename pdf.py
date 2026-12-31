"""
pdf.py — a post's PDF, typeset with Typst

ssg.py has already resolved the site's own Markdown (notes, theorems, numbers,
cross-references) by the time a post is HTML, so the PDF is made from that:
the HTML is rewritten as calls to the functions in theme/pdf.typ, which holds
the look. Maths stays LaTeX, set by the mitex package (downloaded by Typst the
first time).
"""

import re
import subprocess
import xml.etree.ElementTree as etree
from html.parser import HTMLParser
from urllib.parse import urljoin

SVG_NS = "{http://www.w3.org/2000/svg}"
etree.register_namespace("", SVG_NS[1:-1])

VOID = {"br", "hr", "img", "input", "meta", "link", "wbr", "col", "source"}
HIDDEN = {"script", "style", "nav", "button", "aside"}
INLINE = {"a", "b", "strong", "i", "em", "code", "span", "sup", "sub", "br", "u", "s", "kbd", "time", "small", "mark"}

# The code tokens theme.css sets apart (Pygments classes).
KEYWORDS = {"k", "kc", "kd", "kn", "kp", "kr", "kt", "ow", "cp"}
COMMENTS = {"c", "c1", "ch", "cm", "cs", "cpf"}

COLUMN = 232  # pt: a figure's width in theme/pdf.typ, inside its frame
MIN_LABEL = 4.8  # pt: a diagram's labels are enlarged to this if the column makes them
# smaller; much more and they run into each other

MATH_RE = re.compile(
    r"""\$\$(?P<display>.+?)\$\$
      | (?P<block>\\begin\{(?P<env>(?:equation|align|gather|multline|alignat|flalign)\*?)\}.*?\\end\{(?P=env)\})
      | (?<!\\)\$(?P<inline>[^$]+?)(?<!\\)\$
      | \\\((?P<paren>.+?)\\\)
      | \\\[(?P<bracket>.+?)\\\]
      | \\eqref\{(?P<ref>[^}]+)\}""",
    re.DOTALL | re.VERBOSE,
)


# ── HTML → tree ───────────────────────────────────────────────────────────────


class Node:
    def __init__(self, tag, attrs=()):
        self.tag = tag
        self.attrs = {k: v or "" for k, v in attrs}
        self.classes = set(self.attrs.get("class", "").split())
        self.kids = []

    def all(self):
        for kid in self.kids:
            if isinstance(kid, Node):
                yield kid
                yield from kid.all()

    def find(self, cls):
        return next((n for n in self.all() if cls in n.classes), None)

    def text(self):
        return "".join(k if isinstance(k, str) else k.text() for k in self.kids)


class TreeBuilder(HTMLParser):
    """HTML to Nodes. Inline SVGs are cut out first, as they are XML: node n
    of tag "svg" stands for self.svgs[n]."""

    def __init__(self, html):
        super().__init__()
        self.svgs = []
        self.root = Node("root")
        self.open = [self.root]
        self.feed(self._cut_svgs(html))
        self.close()

    def _cut_svgs(self, html):
        out, pos, depth, start = [], 0, 0, 0
        for m in re.finditer(r"<svg\b|</svg>", html):
            if m.group() == "</svg>":
                depth -= 1
                if depth == 0:
                    self.svgs.append(html[start : m.end()])
                    out.append(f'<img data-svg="{len(self.svgs) - 1}">')
                    pos = m.end()
            else:
                if depth == 0:
                    start = m.start()
                    out.append(html[pos:start])
                depth += 1
        return "".join(out) + html[pos:]

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs)
        self.open[-1].kids.append(node)
        if tag not in VOID:
            self.open.append(node)

    def handle_startendtag(self, tag, attrs):
        self.open[-1].kids.append(Node(tag, attrs))

    def handle_endtag(self, tag):
        for i in range(len(self.open) - 1, 0, -1):
            if self.open[i].tag == tag:
                del self.open[i:]
                return

    def handle_data(self, data):
        self.open[-1].kids.append(data)


# ── Tree → Typst ──────────────────────────────────────────────────────────────


def string(s):
    """A Typst string literal."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def markup(s):
    """Plain text as Typst markup. Quotes are left alone, to be curled."""
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"(?<!-)---(?!-)", "—", s)
    s = re.sub(r"(?<!-)--(?!-)", "–", s)
    return re.sub(r"([\\`*_{}\[\]()#+\-.!$<>@=~/|:;,&%^])", r"\\\1", s)


def is_blank(kid):
    return isinstance(kid, str) and not kid.strip()


class Converter:
    def __init__(self, html, css, folder, url):
        tree = TreeBuilder(html)
        self.root, self.svgs = tree.root, tree.svgs
        self.folder = folder  # the post's, from the root Typst is given
        self.url = url  # where the post will be online, if known
        self.ids = {n.attrs["id"]: n for n in self.root.all() if "id" in n.attrs}
        self.equations = set(re.findall(r"\\label\{([^}]+)\}", self.root.text()))
        self.footnotes = set()
        self.links = {}  # address → its number in the list at the end
        self.warnings = []
        self._read_css(css)

    # ── inline

    def text(self, s):
        out, pos = "", 0
        for m in MATH_RE.finditer(s):
            out += markup(s[pos : m.start()].replace("\\$", "$")) + self.math(m)
            pos = m.end()
        return out + markup(s[pos:].replace("\\$", "$"))

    def math(self, m):
        if m["ref"]:
            if m["ref"] not in self.equations:
                self.warnings.append(f"unknown equation: {m['ref']}")
                return "(??)"
            return f"\\(#ref(label({string(m['ref'])}), supplement: none);\\)"
        tex = m["inline"] or m["paren"]
        if tex:
            return f"#mi({string(tex.strip())});"
        tex = m["display"] or m["bracket"] or m["block"]
        labels = re.findall(r"\\label\{([^}]+)\}", tex)
        tex = re.sub(r"\\label\{[^}]+\}", "", tex)
        tex = re.sub(r"\\(begin|end)\{equation\*?\}", "", tex).strip()
        numbered = labels or (m["env"] and not m["env"].endswith("*"))
        out = f"#mitex({string(tex)}{', numbering: "(1)"' if numbered else ''})"
        self.equations -= set(labels[1:])  # one number per block
        return out + (f"#label({string(labels[0])});" if labels else ";")

    def inline(self, kids):
        out = ""
        for kid in kids:
            if isinstance(kid, str):
                out += self.text(kid)
                continue
            note = self.note(kid)
            if note is not None:
                out = out.rstrip() + note if note else out
            else:
                out += self.inline_node(kid)
        return out

    def note(self, node):
        """A margin note or footnote as a Typst footnote; None if it isn't one."""
        if "aside-ref" in node.classes or "aside-num" in node.classes:
            return ""
        if "aside-note" in node.classes:
            body = self.blocks(node.kids) if node.tag == "div" else self.inline(node.kids)
            return f"#footnote[{body.strip()}];"
        ref = node.kids[0] if node.tag == "sup" and node.kids else None
        if not (isinstance(ref, Node) and "footnote-ref" in ref.classes):
            return None
        name = ref.attrs["href"][1:]
        if name in self.footnotes:
            return f"#footnote(label({string(name)}));"
        self.footnotes.add(name)
        body = " ".join(self.inline(p.kids).strip() for p in self.ids[name].kids if isinstance(p, Node))
        return f"#footnote[{body}]#label({string(name)});"

    def inline_node(self, node):
        tag, cls = node.tag, node.classes
        if tag in HIDDEN or "footnote-backref" in cls or "secnum" in cls:
            return ""
        if tag == "br":
            return " \\\n"
        if tag == "img":
            return self.image(node)
        if tag in ("code", "kbd"):
            return f"#code({string(node.text())});"
        body = self.inline(node.kids)
        if "id" in node.attrs:
            body = self.anchor(node) + body
        if "env-label" in cls:
            return f"#env-label(kind)[{body}];"
        if "speaker" in cls:
            return f"#speaker[{body}];"
        if tag == "a":
            href = node.attrs.get("href", "")
            if href.startswith("#") and href[1:] in self.ids:
                return f"#link(label({string(href[1:])}))[{body}];"
            href = urljoin(self.url, href)
            if not re.match(r"https?://", href):
                return body
            number = self.links.setdefault(href, len(self.links) + 1)
            return f"#ext({string(href)}, {number})[{body}];"
        wrap = {"em": "emph", "i": "emph", "strong": "strong", "b": "strong", "sup": "super", "sub": "sub",
                "u": "underline", "s": "strike"}.get(tag)
        return f"#{wrap}[{body}];" if wrap else body

    def anchor(self, node):
        return f"#anchor({string(node.attrs['id'])});" if "id" in node.attrs else ""

    # ── blocks

    def blocks(self, kids, kind="", float=False):
        """Block-level content. A paragraph carries on after a display equation
        if it starts in lower case ("where x is …"), so isn't indented."""
        out, after_math, loose = "", False, []

        def flush():
            nonlocal out, after_math
            if any(not is_blank(k) for k in loose):
                out += "\n\n" + self.inline(loose).strip()
                after_math = False
            loose.clear()

        for kid in kids:
            if isinstance(kid, str) or kid.tag in INLINE or "aside-note" in kid.classes:
                loose.append(kid)
                continue
            flush()
            if "para" in kid.classes or kid.tag == "p" and not kid.classes:
                source = kid.text().strip()
                display = re.fullmatch(MATH_RE, source)
                is_math = bool(display and (display["display"] or display["block"] or display["bracket"]))
                joined = is_math or (after_math and source[:1].islower())
                out += ("\n" if joined else "\n\n") + self.anchor(kid) + self.inline(kid.kids).strip()
                after_math = is_math
            else:
                after_math = False
                out += "\n\n" + self.block(kid, float)
        flush()
        return f"#let kind = {string(kind)}\n{out.strip()}" if kind else out.strip()

    def block(self, node, float=False):
        tag, cls = node.tag, node.classes
        if tag in HIDDEN or cls & {"footnote", "print-only"}:
            return ""
        if re.fullmatch(r"h[1-6]", tag):
            return self.heading(node)
        if tag == "figure":
            return self.figure(node, float)
        if tag == "img":
            return self.image(node)
        if tag in ("ul", "ol"):
            items = [k for k in node.kids if isinstance(k, Node)]
            args = "".join(f"[{self.anchor(li)}{self.blocks(li.kids)}], " for li in items)
            start = f"start: {int(node.attrs['start'])}, " if "start" in node.attrs else ""
            return f"#{'enum' if tag == 'ol' else 'list'}({start}{args})"
        if tag == "table":
            return self.table(node)
        if "codehilite" in cls or tag == "pre":
            return self.listing(node)
        if tag == "hr":
            return "#divider"
        if tag == "details":
            return self.details(node)
        if "parallel" in cls:
            caption = node.find("parallel-caption")
            sides = [k for k in node.kids if isinstance(k, Node) and k is not caption]
            columns = "".join(
                f"[{'#set text(style: \"italic\")' if 'original' in s.classes else ''}\n{self.blocks(s.kids)}], "
                for s in sides
            )
            return f"#parallel({f'[{self.inline(caption.kids)}]' if caption else 'none'}, {columns})"
        if "attribution" in cls:
            return f"#attribution[{self.inline(node.kids)}]"
        for kind in ("thm", "dfn", "rmk"):
            if kind in cls:
                return f"#theorem({string(kind)})[{self.anchor(node)}{self.blocks(node.kids, kind)}]"
        if "pf" in cls:
            return self.proof(node)
        body = self.anchor(node) + self.blocks(node.kids)
        for name, function in (("epigraph", "epigraph"), ("dialogue", "dialogue")):
            if name in cls:
                return f"#{function}[{body}]"
        return f"#quotation[{body}]" if tag == "blockquote" else body

    def heading(self, node):
        level = next((int(c[4:]) for c in node.classes if re.fullmatch(r"sec-\d", c)), int(node.tag[1]))
        number = node.find("secnum")
        numbering = f"(..) => {string(number.text().strip())}" if number else "none"
        return f"#heading(level: {level}, numbering: {numbering})[{self.anchor(node)}{self.inline(node.kids).strip()}]"

    def proof(self, node):
        out, steps = "", 0
        kids = [k for k in node.kids if not is_blank(k)]
        for kid in kids:
            if isinstance(kid, Node) and "step" in kid.classes:
                steps += 1
                summary, body = self.summary(kid)
                out += f"\n\n#step[({roman(steps)})][{summary}][{body}]"
            else:
                out += "\n\n" + self.blocks([kid])
        return f"#proof[{self.anchor(node)}#let kind = \"pf\"\n{out.strip()}#qed]"

    def summary(self, node):
        head = next(k for k in node.kids if isinstance(k, Node) and k.tag == "summary")
        return self.inline(head.kids).strip(), self.blocks([k for k in node.kids if k is not head])

    def details(self, node):
        summary, body = self.summary(node)
        return f"#details[{self.anchor(node)}{summary}][{body}]"

    def table(self, node):
        rows = [n for n in node.all() if n.tag == "tr"]
        cells = [[c for c in r.kids if isinstance(c, Node)] for r in rows]
        width = max(map(len, cells))
        aligns = []
        for c in cells[0]:
            m = re.search(r"text-align:\s*(left|center|right)", c.attrs.get("style", ""))
            aligns.append(m[1] if m else "left")
        header = cells.pop(0) if cells[0][0].tag == "th" else []
        body = "".join(f"[{self.inline(c.kids).strip()}], " for r in cells for c in r + [Node("td")] * (width - len(r)))
        head = "".join(f"[{self.inline(c.kids).strip()}], " for c in header)
        return f"#data-table({width}, ({', '.join(aligns)},), ({head}), {body})"

    def listing(self, node):
        pres = [node] if node.tag == "pre" else [n for n in node.all() if n.tag == "pre"]
        code = [p for p in pres if "knitr-out" not in p.classes]
        output = [p for p in pres if "knitr-out" in p.classes]
        lang = re.search(r"language-(\S+)", " ".join(c for n in node.all() for c in n.classes))
        lines = node.text().strip("\n").count("\n") + 1
        extra = f", output: [{''.join(self.tokens(p) for p in output)}]" if output else ""
        body = "".join(self.tokens(p) for p in code)
        return f"#listing({string(lang[1] if lang else 'code')}, short: {str(lines <= 45).lower()}{extra})[{body}]"

    def tokens(self, pre):
        parts = []

        def walk(node, style):
            for kid in node.kids:
                if isinstance(kid, Node):
                    walk(kid, "keyword" if kid.classes & KEYWORDS else "comment" if kid.classes & COMMENTS else style)
                else:
                    parts.append((kid, style))

        walk(pre, "")
        while parts and not parts[-1][0].strip("\n"):
            parts.pop()
        out = ""
        for s, style in parts:
            for i, line in enumerate(s.split("\n")):
                out += "#linebreak();" if i else ""
                if line:
                    out += f"#{style}({string(line)});" if style else f"#{string(line)};"
        return out

    # ── figures

    def figure(self, node, float):
        caption = next((n for n in node.all() if n.tag == "figcaption"), None)
        body = "".join(self.image(n) for n in node.all() if n.tag == "img")
        args = f", caption: [{self.anchor(node)}{self.inline(caption.kids)}]" if caption else ""
        return f"#fig(float: {str(float).lower()}{args})[{body}]"

    def image(self, node):
        if "data-svg" in node.attrs:
            return self.diagram(self.svgs[int(node.attrs["data-svg"])])
        src = node.attrs.get("src", "")
        if re.match(r"(https?:)?//|data:", src):
            self.warnings.append(f"left out an image from the web: {src[:60]}")
            return self.text(node.attrs.get("alt", ""))
        # printed as it is, though the site inverts images in light mode
        return f"#pic({string(f'{self.folder}/{src}')});"

    def _read_css(self, css):
        """Keep what applies to inline SVGs: rules for ".fig-media svg …", with
        the theme's variables filled in."""
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
        css = re.sub(r"@[^{}]+\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", css)
        rules = re.findall(r"([^{}]+)\{([^{}]*)\}", css)
        light = next((body for selector, body in rules if selector.strip() == ":root"), "")
        names = dict(re.findall(r"(--[\w-]+):\s*([^;]+);", light))
        self.svg_rules = []
        for selectors, body in rules:
            body = re.sub(r"var\((--[\w-]+)\)", lambda m: names.get(m[1], ""), body)
            for selector in selectors.split(","):
                m = re.search(r"\.fig-media svg\s+(.+)", selector.strip())
                if m:
                    self.svg_rules.append((m[1], dict(re.findall(r"([\w-]+):\s*([^;]+);", body))))

    def standalone(self, svg, grow=1):
        """An SVG element as a file of its own, with the CSS it relies on."""
        style = etree.Element(SVG_NS + "style")
        style.text = "".join(
            f"{selector} {{{';'.join(f'{k}:{resize(k, v, grow)}' for k, v in rule.items())}}}" for selector, rule in self.svg_rules
        )
        svg.insert(0, style)
        return string(etree.tostring(svg, encoding="unicode"))

    def label_style(self, element):
        style = {}
        classes = set(element.get("class", "").split())
        for selector, rule in self.svg_rules:
            if re.fullmatch(r"(\.[\w-]+)+", selector) and set(selector[1:].split(".")) <= classes:
                style.update(rule)
        return style

    def diagram(self, source):
        svg = etree.fromstring(source)
        x0, y0, width, height = map(float, svg.get("viewBox").split())
        defs = svg.findall(SVG_NS + "defs")  # arrowheads, used by the labels' icons too
        text = float(next((r["font-size"][:-2] for s, r in self.svg_rules if s == "text" and "font-size" in r), 0))
        grow = max(1, MIN_LABEL / (text * COLUMN / width)) if text else 1
        labels = ""
        for parent in list(svg.iter()):
            for fo in parent.findall(SVG_NS + "foreignObject"):
                x, y, w, h = (float(fo.get(k, 0)) for k in ("x", "y", "width", "height"))
                labels += f"\n({x - x0}, {y - y0}, {w}, {h}, unit => {self.label(fo[0], defs, grow)}), "
                parent.remove(fo)
        return f"#diagram({self.standalone(svg, grow)}, {width}, {height}, {labels});"

    def label(self, element, defs, grow):
        style = self.label_style(element)
        size = float(re.match(r"[\d.]+", style.get("font-size", "14"))[0]) * grow
        args = [f"size: {size} * unit", "number-type: \"lining\""]
        args.append("font: mono" if "Mono" in style.get("font-family", "") else "font: serif")
        if style.get("font-style") == "italic":
            args.append('style: "italic"')
        if re.fullmatch(r"#\w+", style.get("color", "")):
            args.append(f'fill: rgb("{style["color"]}")')
        items = [e for e in element if e.tag != SVG_NS + "svg"]
        parts = [self.label_item(e, defs) for e in items or [element]]
        return f"text({', '.join(args)}, ({', '.join(parts)},).join(h(22 * unit)))"

    def label_item(self, element, defs):
        out = self.text(element.text or "")
        for kid in element:
            if kid.tag == SVG_NS + "svg":
                tail, kid.tail = kid.tail, None
                kid.extend(defs)
                out += f"#icon({self.standalone(kid)}, {float(kid.get('width'))} * unit);#h(8 * unit);{self.text(tail or '')}"
            else:
                out += self.text("".join(kid.itertext()) + (kid.tail or ""))
        return f"[{out.strip()}]"

    # ── the whole post

    def document(self, meta):
        def part(cls):
            node = self.root.find(cls)
            return f"[{self.inline(node.kids).strip()}]" if node else "none"

        fields = {}
        for row in (self.root.find("byline") or Node("dl")).kids:
            if isinstance(row, Node):
                fields[row.kids[0].text()] = row.kids[1].text().strip()
        author = fields.pop("Author", None)
        fields.pop("Source", None)
        title = self.root.find("post-title")
        abstract, lead, url = (self.root.find(c) for c in ("abstract", "lead-figure", "print-url"))
        args = {
            "title": part("post-title"),
            "plain-title": string(title.text()),
            "label": part("post-label"),
            "subtitle": part("post-subtitle"),
            "author": string(author) if author else "none",
            "details": f"[{markup(' · '.join(fields.values()))}]",
            "url": f"[{markup(url.text())}]" if url else "none",
            "date": "datetime(year: {0.year}, month: {0.month}, day: {0.day})".format(meta["date"]),
        }
        if lead:
            args["lead"] = f"[{self.figure(lead, False)}]"
        if abstract:
            label = abstract.find("abstract-label")
            label.kids, label.classes = [], set()
            args["abstract"] = f"[{self.anchor(abstract)}{self.blocks(abstract.kids)}]"
        body = self.blocks(self.root.find("post-body").kids, float=True)
        history = self.root.find("revisions")
        if history:
            rows = ""
            for li in (n for n in history.all() if n.tag == "li"):
                version, date, note = (k for k in li.kids if isinstance(k, Node))
                rows += f"[{markup(version.text())}], [{markup(date.text())}], [{self.inline(note.kids)}], "
            body += f"\n\n{self.anchor(history)}#revisions({rows})"
        if self.links:
            body += f"\n\n#links({', '.join(map(string, self.links))})"
        given = "".join(f"  {k}: {v},\n" for k, v in args.items())
        return f'#import "/theme/pdf.typ": *\n#show: paper.with(\n{given})\n\n{body}\n'


def resize(name, value, grow):
    """A CSS value, with font sizes (in px) multiplied by grow."""
    return f"{float(value[:-2]) * grow:.2f}px" if name == "font-size" and value.endswith("px") else value


def roman(n):
    out = ""
    for value, letters in ((10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
        out += letters * (n // value)
        n %= value
    return out


def write_pdf(html, post, css, root, out, url):
    """Typeset a post's HTML to `out`. Returns the warnings; raises RuntimeError
    if Typst is missing or can't compile it."""
    converter = Converter(html, css, "/" + post["dir"].relative_to(root).as_posix(), url)
    source = converter.document({"date": post["date"]})
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        # a fixed date, so an unchanged post gives an unchanged file
        result = subprocess.run(
            ["typst", "compile", "--root", root, "--font-path", root / "theme/fonts",
             "--creation-timestamp", "0", "-", out],
            input=source, capture_output=True, text=True,
        )
    except FileNotFoundError:
        raise RuntimeError("typst not found") from None
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip())
    return converter.warnings + re.findall(r"^warning: (.+)", result.stderr, re.MULTILINE)
