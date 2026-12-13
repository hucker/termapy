"""The fonts in what a browser shows, an SVG screenshot's and the ``--web`` page's, fetched from no other site.

Rich's SVG export links its font from Cloudflare and textual-serve's page
links its own from Google; here each is replaced by a copy that is
already at hand (registry ``browser-fetches-nothing``).
"""

from __future__ import annotations

import base64
import re
from pathlib import Path

# The font a screenshot is drawn in: Fira Code without the symbols it joins
# characters into, named apart from it so an installed Fira Code is not
# used instead (registry screenshot-as-shown).  scripts/build_fonts.py
# makes the files; OFL.txt beside them is their license.
FAMILY = "Fira Code Plain"
_FOLDER = Path(__file__).parent / "fonts"
PNG_FONTS = (_FOLDER / "FiraCodePlain-Regular.ttf", _FOLDER / "FiraCodePlain-Bold.ttf")
CARRIED_FONTS = (_FOLDER / "FiraCodePlain-Regular.woff2", _FOLDER / "FiraCodePlain-Bold.woff2")
_WEIGHTS = (400, 700)

_FONT_FACE = re.compile(r"\s*@font-face\s*\{[^}]*\}")
_RICH_FAMILIES = "font-family: Fira Code, monospace;"
_FAMILIES = f"font-family: {FAMILY}, Fira Code, monospace;"

_STYLE_SHEET_LINK = re.compile(r'<link\b[^>]*\bhref="(https?://[^"]*)"[^>]*>')

# textual-serve ships this file and does not use it.  The upright face alone:
# the terminal paints before a second file has loaded, and keeps that text in
# the fallback font.  The browser slants and thickens this one, as it did
# with the one face Google sent.
_WEB_FACE = """<style>
      @font-face {
        font-family: "Roboto Mono";
        font-weight: 400;
        src: url("static/fonts/RobotoMono-VariableFont_wght.ttf") format("truetype");
      }
    </style>
"""


def _with_faces(svg: str, faces: str) -> str:
    """``svg`` with ``faces`` as the only fonts its style sheet loads; the drawing is not touched."""
    before, opened, rest = svg.partition("<style>")
    style, closed, drawing = rest.partition("</style>")
    style = _FONT_FACE.sub("", style).replace(_RICH_FAMILIES, _FAMILIES)
    return f"{before}{opened}{faces}{style}{closed}{drawing}"


def carry_font(svg: str) -> str:
    """Put the screenshot font inside an SVG, so it looks the same everywhere and fetches nothing.

    Args:
        svg: An SVG document as Rich's ``Console.export_svg`` writes it.

    Returns:
        The document with the Regular and Bold faces in its style sheet,
        about 46 KB more, in place of the links to them.
    """
    faces = ""
    for path, weight in zip(CARRIED_FONTS, _WEIGHTS, strict=True):
        font = base64.b64encode(path.read_bytes()).decode("ascii")
        faces += f"""
    @font-face {{
        font-family: "{FAMILY}";
        src: url(data:font/woff2;base64,{font}) format("woff2");
        font-weight: {weight};
    }}"""
    return _with_faces(svg, faces)


def drop_fonts(svg: str) -> str:
    """Take the fonts out of an SVG screenshot: what a figure in the help is.

    A page that shows a picture loads no font for it, and the figures
    would make the package over 1 MB larger if each carried one.

    Args:
        svg: An SVG screenshot, from ``carry_font`` or from Rich.

    Returns:
        The document with its fonts named and none loaded.
    """
    return _with_faces(svg, "")


def use_own_font(page: str, server: str) -> str:
    """Make textual-serve's page load its font from the server it came from.

    Args:
        page: The page's HTML.
        server: The server's own address, ``http://127.0.0.1:8000``.

    Returns:
        The page without the style sheets linked from other sites, and
        with the font textual-serve ships.  Its address is relative: a
        browser refuses a font from ``127.0.0.1`` on a page it opened as
        ``localhost``.
    """
    page = _STYLE_SHEET_LINK.sub(
        lambda link: link[0] if link[1].startswith(f"{server}/") else "", page
    )
    return page.replace("</head>", f"{_WEB_FACE}  </head>", 1)
