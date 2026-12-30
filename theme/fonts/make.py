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
"""
import sys
from pathlib import Path

from fontTools import subset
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


def cut(path, ranges, style):
    font = TTFont(path)
    options = subset.Options(layout_features=FEATURES, notdef_outline=True, drop_tables=["MATH", "FFTM", "PfEd"])
    subsetter = subset.Subsetter(options)
    subsetter.populate(unicodes=[c for a, b in ranges for c in range(a, b + 1)])
    subsetter.subset(font)

    postscript = f"NCMBook-{style.replace(' ', '')}"
    names = {1: FAMILY, 2: style, 3: f"{postscript}; from {path.stem}", 4: f"{FAMILY} {style}", 6: postscript}
    for i in (*names, 16, 17, 21, 22):
        font["name"].removeNames(nameID=i)
    for i, name in names.items():
        font["name"].setName(name, i, 3, 1, 0x409)
    cff = font["CFF "].cff
    cff.fontNames[0] = postscript
    cff.topDictIndex[0].FamilyName, cff.topDictIndex[0].FullName = FAMILY, f"{FAMILY} {style}"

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
