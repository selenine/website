# /// script
# dependencies = ["fonttools", "brotli"]
# ///
"""Make the site's fonts from New Computer Modern (Book and Bold, 10pt):

    uv run theme/fonts/make.py PATH/TO/newcomputermodern/otf

Each style becomes three files: a small .woff2 that every page loads, with common
accents; a -More.woff2 with the font's other accents and alphabets, which browsers
fetch only for a page that uses them (see unicode-range in theme.css); and an .otf
with everything, for the PDFs. Unlike the originals, Book is the family's regular
weight, so they go by a name of their own: NCM Book.

The font for equations, NCM Math, is for the site only, as Typst has its own copy.
"""
import sys
from pathlib import Path

from fontTools import subset
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

FAMILY = "NCM Book"
STYLES = {"Book": "Regular", "BookItalic": "Italic", "Bold": "Bold", "BoldItalic": "Bold Italic"}
FEATURES = "kern liga locl ccmp mark mkmk lnum onum pnum tnum smcp c2sc case".split()

MARKS = [(0x300, 0x36F)]
MAIN = MARKS + [
    (0x20, 0x7E), (0xA0, 0x17F), (0x218, 0x21B), (0x2C6, 0x2DD),  # Latin
    (0x391, 0x3C9),  # Greek
    (0x2000, 0x2044), (0x2070, 0x208E), (0x20AC, 0x20AC), (0x2100, 0x22FF), (0xFB00, 0xFB06),
]
MORE = MARKS + [
    (0x180, 0x217), (0x21C, 0x2C5), (0x2DE, 0x2FF), (0x1D00, 0x1EFF),  # Latin, phonetics
    (0x370, 0x390), (0x3CA, 0x3FF), (0x1F00, 0x1FFF),  # Greek
    (0x400, 0x52F),  # Cyrillic
    (0x2045, 0x206F), (0x20A0, 0x20AB), (0x20AD, 0x20CF), (0x2C60, 0x2C7F), (0xA720, 0xA7FF),
]

MATH_FEATURES = "ssty dtls flac kern ccmp mark mkmk".split()
MATH = [
    (0x20, 0x7E), (0x300, 0x338), (0x20D0, 0x20DC), (0x391, 0x3F5),  # Latin, accents, Greek
    (0x2010, 0x2044), (0x2061, 0x2064), (0x2100, 0x21D5), (0x2200, 0x22FF),  # symbols
    (0x2308, 0x230B), (0x23B0, 0x23E1), (0x27E6, 0x27E9),  # brackets and braces
    (0x1D400, 0x1D4CF), (0x1D538, 0x1D56B), (0x1D6A4, 0x1D755),  # bold, italic, script, double-struck
]
MORE_MATH = [
    (0xA0, 0xFF), (0x20DD, 0x20FF), (0x21D6, 0x21FF), (0x2300, 0x2307), (0x230C, 0x23AF), (0x23E2, 0x23FF),
    (0x25A0, 0x25FF), (0x27C0, 0x27E5), (0x27EA, 0x27FF), (0x2900, 0x297F), (0x2980, 0x2AFF),
    (0x1D4D0, 0x1D537), (0x1D56C, 0x1D6A3), (0x1D756, 0x1D7FF),
]


def widen_accents(font):
    """Some accents (bar, dot, arrow) have no width and are drawn to the left of
    where they are put. Browsers misplace those, so give them a width."""
    glyphs, widths = font.getGlyphSet(), font["hmtx"]
    top = font["CFF "].cff.topDictIndex[0]
    attachment = font["MATH"].table.MathGlyphInfo.MathTopAccentAttachment
    for name, value in zip(attachment.TopAccentCoverage.glyphs, attachment.TopAccentAttachment):
        bounds = BoundsPen(glyphs)
        glyphs[name].draw(bounds)
        if widths[name][0] or not bounds.bounds or bounds.bounds[2] > 0:
            continue
        left, _, right, _ = bounds.bounds
        width = round(-left - right)  # as much space on both sides
        old = top.CharStrings[name]
        pen = T2CharStringPen(width - old.private.nominalWidthX, glyphs)
        glyphs[name].draw(TransformPen(pen, (1, 0, 0, 1, width, 0)))
        top.CharStrings[name] = pen.getCharString(old.private, old.globalSubrs)
        widths[name] = (width, round(left + width))
        value.Value += width


def cut(path, ranges, style, family=FAMILY, features=FEATURES, drop=("MATH", "FFTM", "PfEd")):
    font = TTFont(path)
    options = subset.Options(layout_features=features, notdef_outline=True, drop_tables=list(drop))
    subsetter = subset.Subsetter(options)
    subsetter.populate(unicodes=[c for a, b in ranges for c in range(a, b + 1)])
    subsetter.subset(font)

    postscript = f"{family.replace(' ', '')}-{style.replace(' ', '')}"
    names = {1: family, 2: style, 3: f"{postscript}; from {path.stem}", 4: f"{family} {style}", 6: postscript}
    for i in (*names, 16, 17, 21, 22):
        font["name"].removeNames(nameID=i)
    for i, name in names.items():
        font["name"].setName(name, i, 3, 1, 0x409)
    cff = font["CFF "].cff
    cff.fontNames[0] = postscript
    cff.topDictIndex[0].FamilyName, cff.topDictIndex[0].FullName = family, f"{family} {style}"

    bold, italic = "Bold" in style, "Italic" in style
    font["OS/2"].usWeightClass = 700 if bold else 400
    font["OS/2"].fsSelection = italic | bold << 5 | (not bold and not italic) << 6
    font["head"].macStyle = bold | italic << 1
    font.recalcTimestamp = False
    return font, postscript


if __name__ == "__main__":
    source, out = Path(sys.argv[1]), Path(__file__).parent
    for original, style in STYLES.items():
        path = source / f"NewCM10-{original}.otf"
        for ranges, suffix in ((MAIN, ".woff2"), (MORE, "-More.woff2"), (MAIN + MORE, ".otf")):
            font, name = cut(path, ranges, style)
            font.flavor = "woff2" if suffix.endswith("woff2") else None
            font.save(out / f"{name}{suffix}")
    for ranges, suffix in ((MATH, ".woff2"), (MORE_MATH, "-More.woff2")):
        font, name = cut(source / "NewCMMath-Book.otf", ranges, "Book", "NCM Math", MATH_FEATURES, ("FFTM", "PfEd"))
        widen_accents(font)
        font.flavor = "woff2"
        font.save(out / f"{name}{suffix}")
