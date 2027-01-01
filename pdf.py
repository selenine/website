"""
pdf.py — a post's PDF, typeset with Typst

A post compiles to a paper by itself: theme/pdf.typ has the look. What Typst can't
work out, this passes on: the title block's details, the site's diagrams (Typst
doesn't draw the HTML labels inside SVGs, so they are set over the drawing), and
the code, highlighted as it is on the site.
"""

import json
import re
import subprocess
import xml.etree.ElementTree as etree

from pygments.token import Comment, Keyword, Operator

SVG_NS = "{http://www.w3.org/2000/svg}"
etree.register_namespace("", SVG_NS[1:-1])

COLUMN = 232  # pt: a figure's width in theme/pdf.typ, inside its frame
MIN_LABEL = 4.8  # pt: a diagram's labels are enlarged to this if the column makes them
# smaller; much more and they run into each other


def string(s):
    """A Typst string literal."""
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def markup(s):
    """A diagram's label as Typst markup. Maths is Typst's already."""
    parts = re.split(r"(\$[^$]+\$)", re.sub(r"\s+", " ", s))
    return "".join(x if i % 2 else re.sub(r"([\\`*_{}\[\]()#+\-.!$<>@=~/|:;,&%^])", r"\\\1", x) for i, x in enumerate(parts))


def code_lines(tokens):
    """Pygments tokens as Typst, one piece of content a line."""
    lines = [""]
    for kind, text in tokens:
        style = "comment" if kind in Comment and kind not in Comment.Preproc else ""
        if kind in Keyword or kind in Operator.Word or kind is Comment.Preproc:
            style = "keyword"
        for i, piece in enumerate(text.split("\n")):
            if i:
                lines.append("")
            if piece:
                lines[-1] += f"#{style}({string(piece)});" if style else f"#{string(piece)};"
    return [f"[{line}]" for line in lines]


class Diagrams:
    """Turns SVGs into calls to diagram() in theme/pdf.typ."""

    def __init__(self, css):
        self._read_css(css)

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
        return f"diagram({self.standalone(svg, grow)}, {width}, {height}, {labels})"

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
        out = markup(element.text or "")
        for kid in element:
            if kid.tag == SVG_NS + "svg":
                tail, kid.tail = kid.tail, None
                kid.extend(defs)
                out += f"#icon({self.standalone(kid)}, {float(kid.get('width'))} * unit);#h(8 * unit);{markup(tail or '')}"
            else:
                out += markup("".join(kid.itertext()) + (kid.tail or ""))
        return f"[{out.strip()}]"


def resize(name, value, grow):
    """A CSS value, with font sizes (in px) multiplied by grow."""
    return f"{float(value[:-2]) * grow:.2f}px" if name == "font-size" and value.endswith("px") else value


def write_pdf(source, root, out, site, diagrams, listings):
    """Typeset a post to `out`. site is what theme/pdf.typ wants to know, diagrams
    the SVGs as Typst by path, and listings the lines of code_lines() by language
    and code. Returns the warnings; raises RuntimeError if Typst is missing or
    can't compile it."""

    def table(items):
        return "(" + "".join(f"{string(k)}: {v}, " for k, v in items.items()) + ")" if items else "(:)"

    main = (
        '#import "/theme/pdf.typ": *\n'
        f"#diagrams.update({table(diagrams)})\n"
        f"#listings.update({table({k: '(' + ', '.join(v) + ',)' for k, v in listings.items()})})\n"
        f"#include {string('/' + source.relative_to(root).as_posix())}\n"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        # a fixed date, so an unchanged post gives an unchanged file
        result = subprocess.run(
            ["typst", "compile", "--root", root, "--font-path", root / "theme/fonts",
             "--input", f"site={json.dumps(site)}", "--creation-timestamp", "0", "-", out],
            input=main, capture_output=True, text=True,
        )
    except FileNotFoundError:
        raise RuntimeError("typst not found") from None
    if result.returncode != 0:
        raise RuntimeError("\n".join(line[:200] for line in result.stderr.strip().splitlines()))
    return re.findall(r"^warning: (.+)", result.stderr, re.MULTILINE)
