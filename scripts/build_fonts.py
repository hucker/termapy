"""Build the screenshot fonts in ``src/termapy/fonts`` from a Fira Code release.

Run with:
    uvx --from "fonttools[woff]" --python 3.14 \\
        python scripts/build_fonts.py <folder of the release's .ttf files>

Input:
    ``ttf/`` of Fira_Code_v6.2.zip, from
    https://github.com/tonsky/FiraCode/releases/tag/6.2

Outputs (committed to the repo):
    FiraCodePlain-Regular.ttf, FiraCodePlain-Bold.ttf
        Every character Fira Code has.  ``/ss.png`` draws in them.
    FiraCodePlain-Regular.woff2, FiraCodePlain-Bold.woff2
        The characters a terminal mostly shows, small enough for every
        SVG screenshot to carry both.

Two things differ from Fira Code, so a screenshot shows the characters
the terminal showed.  The layout features are gone: they draw ``->``,
``!=`` and ``>=`` as one symbol each, and resvg has no way to turn them
off.  The family is named Fira Code Plain: an installed Fira Code is
picked over a font file of the same name.

The dependency is ephemeral via ``uvx``; it never enters pyproject.toml
or uv.lock.  Re-run only for a new Fira Code release.
"""

from __future__ import annotations

import sys
from pathlib import Path

from fontTools import subset  # ty: ignore[unresolved-import] -- a uvx dependency, never locked
from fontTools.ttLib import TTFont  # ty: ignore[unresolved-import] -- a uvx dependency, never locked

FONTS_DIR = Path(__file__).resolve().parents[1] / "src" / "termapy" / "fonts"
WEIGHTS = ("Regular", "Bold")

# The characters an SVG screenshot carries: all that termapy itself draws.
# The rest (Greek, Cyrillic, ...) are drawn in the viewer's own fonts.
CARRIED = (
    range(0x0020, 0x0180),  # Latin
    range(0x2000, 0x2070),  # dashes, quotes, bullets
    range(0x2190, 0x2200),  # arrows
    range(0x2500, 0x2800),  # line drawing, blocks, shapes, symbols, more arrows
)

# What joins and moves characters: substitution, positioning, and their classes.
_LAYOUT_TABLES = ["GSUB", "GPOS", "GDEF"]

# The entries of a font's name table that spell its family.
_FAMILY_NAME_IDS = (1, 3, 4, 6, 16)


def build(source: Path, target: Path, characters: set[int] | None = None) -> None:
    """Write ``source`` to ``target`` without its layout features, renamed, with only ``characters`` if given."""
    font = TTFont(source, recalcTimestamp=False)  # the same input writes the same file
    options = subset.Options(hinting=False, name_IDs=["*"])
    options.drop_tables += _LAYOUT_TABLES
    subsetter = subset.Subsetter(options)
    subsetter.populate(unicodes=characters or set(font.getBestCmap()))
    subsetter.subset(font)
    for record in font["name"].names:
        if record.nameID in _FAMILY_NAME_IDS:
            name = record.toUnicode()
            record.string = name.replace("FiraCode", "FiraCodePlain").replace(
                "Fira Code", "Fira Code Plain"
            )
    font.flavor = "woff2" if target.suffix == ".woff2" else None
    font.save(target)
    print(f"wrote {target} ({target.stat().st_size:,} bytes, {len(font.getBestCmap())} characters)")


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    release = Path(sys.argv[1])
    carried = {code for block in CARRIED for code in block}
    for weight in WEIGHTS:
        source = release / f"FiraCode-{weight}.ttf"
        build(source, FONTS_DIR / f"FiraCodePlain-{weight}.ttf")
        build(source, FONTS_DIR / f"FiraCodePlain-{weight}.woff2", carried)
    return 0


if __name__ == "__main__":
    sys.exit(main())
