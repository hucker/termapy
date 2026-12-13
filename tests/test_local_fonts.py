"""What termapy hands a browser brings its own fonts, and a screenshot shows what the terminal showed.

The classes follow the six examples approved on 2026-12-12, before the
code was written.  These tests read the page and the files; how they look
was compared by eye and by pixel in Chrome, once, and is not checked here.
"""

from __future__ import annotations

import asyncio
import base64
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import textual_serve
from cfg_on_disk import write_config
from pilot_wait import dispatch_on_worker, until
from textual.widgets import RichLog

from termapy import local_fonts
from termapy.builtins.commands.ss import svg_to_png

if TYPE_CHECKING:
    from collections.abc import Generator

ROOT = Path(__file__).resolve().parent.parent
FIGURES = sorted([*(ROOT / "src/termapy/help/img").glob("*.svg"), *(ROOT / "img").glob("*.svg")])
WEB_STATIC = Path(textual_serve.__file__).parent / "static"

# An XML namespace is a name, not an address anything fetches.
_ADDRESS = re.compile(r"(?<!xmlns=\")https?://[^\"'\s)<]+")


def _outside_addresses(style_or_page: str, own: str = "") -> list[str]:
    """The web addresses in ``style_or_page`` that are not ``own``."""
    return [
        address
        for address in _ADDRESS.findall(style_or_page)
        if not (own and address.startswith(f"{own}/"))
    ]


def _style(svg: str) -> str:
    """An SVG screenshot's style sheet, the one place it names a font."""
    return svg.partition("<style>")[2].partition("</style>")[0]


def _get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=10) as reply:
        return reply.read()


@contextmanager
def _serving(tmp_path: Path, *command: str) -> Generator[str]:
    """Run ``command`` (``{port}`` is filled in), a web server of this test's own; yield its address once it answers."""
    with socket.create_server(("127.0.0.1", 0)) as probe:
        port = probe.getsockname()[1]
    env = {
        **os.environ,
        "TERMAPY_STATE_DIR": str(tmp_path / "state"),
        "TERMAPY_DIAG_DIR": str(tmp_path / "diag"),
    }
    said = tmp_path / "server.txt"
    with said.open("w", encoding="utf-8") as output:
        server = subprocess.Popen(
            [sys.executable, *(part.replace("{port}", str(port)) for part in command)],
            env=env,
            stdout=output,
            stderr=output,
        )
        try:
            deadline = time.monotonic() + 60
            while True:
                try:
                    _get(f"http://127.0.0.1:{port}/")
                    break
                except urllib.error.URLError:
                    assert server.poll() is None and time.monotonic() < deadline, (
                        f"the server answers: {said.read_text(encoding='utf-8', errors='replace')}"
                    )
                    time.sleep(0.1)
            yield f"http://127.0.0.1:{port}"
        finally:
            server.kill()
            server.wait(10)


@pytest.mark.slow  # each starts a web server process
class TestWebPage:
    """Examples 1 and 5: the --web page, with its font and without."""

    @pytest.mark.rule("browser-fetches-nothing")
    def test_the_web_page_loads_everything_from_its_own_server(self, tmp_path):
        """termapy --web: every address in the page and its files is the server's own, and the font is there."""
        # Arrange / Act
        command = ("-m", "termapy", "--web", "127.0.0.1:{port}", "--demo")
        with _serving(tmp_path, *command, "--cfg-dir", str(tmp_path / "cfg")) as own:
            page = _get(f"{own}/").decode("utf-8")
            loaded = re.findall(r'(?:href|src)="([^"]+\.(?:css|js))"', page)
            files = [_get(url).decode("utf-8") for url in loaded]
            fonts = re.findall(r'@font-face[^}]*url\("([^"]+)"\)', page)
            font = _get(f"{own}/{fonts[0]}") if fonts else b""

        # Assert
        assert _outside_addresses(page, own) == []
        assert len(files) == 2, f"the style sheet and the script: {loaded}"
        for text in files:
            assert not re.search(r"(?:url\(|@import|fetch\()\s*[\"']?https?:", text), (
                "a file of the page loads nothing from elsewhere"
            )
        assert fonts == ["static/fonts/RobotoMono-VariableFont_wght.ttf"], (
            "the upright face alone: the terminal paints before a second one has loaded"
        )
        assert font[:4] == b"\x00\x01\x00\x00", "the server has the font the page names"

    @pytest.mark.rule("browser-fetches-nothing")
    def test_without_the_font_file_the_page_still_asks_nobody_else(self, tmp_path):
        """A textual-serve without its font files: the page is served, names only its own server, and falls back to monospace."""
        # Arrange
        static = tmp_path / "static"
        shutil.copytree(WEB_STATIC, static, ignore=shutil.ignore_patterns("fonts"))
        start = (
            "from termapy.web_server import WebServer; "
            f"WebServer('unused', host='127.0.0.1', port={{port}}, statics_path={str(static)!r}).serve()"
        )

        # Act
        with _serving(tmp_path, "-c", start) as own:
            page = _get(f"{own}/").decode("utf-8")
            with pytest.raises(urllib.error.HTTPError) as missing:
                _get(f"{own}/static/fonts/RobotoMono-VariableFont_wght.ttf")

        # Assert
        assert missing.value.code == 404, "the font really is missing"
        assert _outside_addresses(page, own) == []
        script = (WEB_STATIC / "js" / "textual.js").read_text(encoding="utf-8")
        family = re.search(r"fontFamily:\"('Roboto Mono'[^\"]*)\"", script)
        assert family and family[1].endswith("monospace"), "the terminal has a font to fall back to"

    def test_without_the_web_extra_the_answer_is_the_install_command(self, tmp_path):
        """termapy --web where textual-serve is not installed: exit 1 and the pip and uv commands, as before."""
        # Arrange: None in sys.modules is how Python spells "not installed".
        start = (
            "import sys; sys.modules['textual_serve'] = None; "
            "sys.argv = ['termapy', '--web', '--demo']; "
            "from termapy.entry import main; main()"
        )

        # Act
        answer = subprocess.run(
            [sys.executable, "-c", start],
            env={**os.environ, "TERMAPY_CFG_DIR": str(tmp_path)},
            capture_output=True,
            text=True,
            timeout=60,
        )

        # Assert
        assert answer.returncode == 1, answer.stderr
        assert "pip install termapy[web]" in answer.stdout


def _screenshot(tmp_path: Path, command: str, line: str) -> Path:
    """The file ``command`` saves of a TUI showing ``line``, as the device sent it."""
    from termapy.app import SerialTerminal

    cfg, config_path = write_config(tmp_path, auto_connect=False)
    saved: list[Path] = []

    async def scenario():
        app = SerialTerminal(cfg, config_path=str(config_path))
        app.repl.global_root = tmp_path  # not this checkout's own plugins
        async with app.run_test(size=(116, 35)) as pilot:
            await pilot.pause()
            app.repl.ctx.io.output(line)
            log = app.query_one("#output", RichLog)
            await until(pilot, lambda: any(line in strip.text for strip in log.lines))
            result, _ = await dispatch_on_worker(pilot, app, command, 30.0)
            assert result.success, result.error
            saved.append(Path(result.value))

    asyncio.run(scenario())
    return saved[0]


class TestSvgScreenshot:
    """Examples 2 and 4: an SVG screenshot brings its font, and shows what that font lacks in the viewer's."""

    @pytest.mark.rule("browser-fetches-nothing")
    def test_a_screenshot_carries_its_font(self, tmp_path):
        """/ss.svg saves a file with both faces in it, no outside address, and under 50 KB more than without them."""
        # Arrange
        shipped = {path.read_bytes() for path in local_fonts.CARRIED_FONTS}

        # Act
        path = _screenshot(tmp_path, "/ss.svg", "AT+INFO")
        svg = path.read_text(encoding="utf-8")

        # Assert
        style = _style(svg)
        assert _outside_addresses(style) == []
        carried = re.findall(r"url\(data:font/woff2;base64,([^)]+)\)", style)
        assert {base64.b64decode(font) for font in carried} == shipped
        assert len(carried) == 2, "Regular and Bold, each once"
        assert f'font-family: "{local_fonts.FAMILY}"' in style, "the faces are named"
        assert re.search(rf"-matrix {{\s*font-family: {local_fonts.FAMILY},.* monospace;", style), (
            "the text asks for the carried font first, and for the viewer's monospace last"
        )
        added = len(svg.encode()) - len(local_fonts.drop_fonts(svg).encode())
        assert added < 50_000, "the approved size: an ordinary screen grows from about 48 to 94 KB"

    @pytest.mark.rule("screenshot-as-shown")
    @pytest.mark.parametrize(
        "line",
        [
            "x -> y != z >= 0",
            "温度 \U0001f600 Ω",
            '@font-face{src:url("https://example.com/a.woff")}',
            "</style> font-family: Fira Code, monospace;",
        ],
        ids=["joined pairs", "Chinese, emoji, Greek", "a font rule", "the end of a style"],
    )
    def test_the_text_of_the_screen_is_untouched(self, tmp_path, line):
        """A device line stays as sent in the SVG's text, one that looks like a style sheet included."""
        import html

        # Arrange / Act
        svg = _screenshot(tmp_path, "/ss.svg", line).read_text(encoding="utf-8")

        # Assert
        runs = re.findall(r"<text[^>]*>([^<]*)</text>", svg)
        shown = html.unescape("".join(runs)).replace("\xa0", " ")
        assert line in shown, "the characters the terminal showed"

    @pytest.mark.rule("screenshot-as-shown")
    def test_the_carried_fonts_join_nothing(self):
        """The fonts an SVG carries have no substitution table, which is what draws ``->`` as one symbol."""
        for path in local_fonts.CARRIED_FONTS:
            assert "GSUB" not in _woff2_tables(path.read_bytes()), path.name


# A WOFF2 file names its tables by number (W3C WOFF2, "Known Table Tags").
_WOFF2_GLYF, _WOFF2_LOCA, _WOFF2_GSUB, _WOFF2_SPELLED_OUT = 10, 11, 28, 63


def _woff2_tables(font: bytes) -> set[str]:
    """The tables a WOFF2 file holds, ``GSUB`` by name and the others by their number."""
    assert font[:4] == b"wOF2", "a WOFF2 file"
    at, tables = 48, set()

    def skip_number() -> None:
        nonlocal at
        while font[at] & 0x80:
            at += 1
        at += 1

    for _ in range(int.from_bytes(font[12:14], "big")):
        tag, version = font[at] & 0x3F, font[at] >> 6
        at += 1
        if tag == _WOFF2_SPELLED_OUT:
            tables.add(font[at : at + 4].decode("ascii"))
            at += 4
        else:
            tables.add("GSUB" if tag == _WOFF2_GSUB else str(tag))
        skip_number()
        packed = version != 3 if tag in (_WOFF2_GLYF, _WOFF2_LOCA) else version != 0
        if packed:
            skip_number()
    return tables


def _png(*runs: tuple[int, str]) -> bytes:
    """The PNG of text runs, each ``(column, text)``, in a screenshot's font.

    A character is 1200 of the font's 1950 units wide, so at 19.5 pixels a
    column is exactly 12 and a run lands on the same pixels as its parts.
    """
    texts = "".join(f'<text x="{12 * column}" y="30">{text}</text>' for column, text in runs)
    return svg_to_png(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 40"><style>'
        f"text {{ font-family: {local_fonts.FAMILY}, monospace; font-size: 19.5px; }}"
        f"</style><g>{texts}</g></svg>"
    )


class TestPngScreenshot:
    """Examples 3 and 4: a PNG draws the characters the terminal showed, each by itself."""

    @pytest.mark.rule("screenshot-as-shown")
    @pytest.mark.parametrize(
        "pair", ["-&gt;", "!=", "&gt;=", "==", "&lt;-", "..", "www", "0xFF", "&lt;Rec&gt;"]
    )
    def test_a_png_draws_each_character_by_itself(self, pair):
        """Characters drawn as one run are the same pixels as drawn one at a time, with or without Fira Code installed."""
        # Arrange
        apart = re.findall(r"&\w+;|.", pair)

        # Act
        together = _png((0, pair))

        # Assert
        assert together == _png(*enumerate(apart)), f"{pair} is drawn as {len(apart)} characters"
        assert together != _png((0, " ")), "and is drawn at all"

    @pytest.mark.rule("screenshot-as-shown")
    def test_the_whole_screen_is_drawn_in_the_shipped_font(self, tmp_path):
        """/ss.png saves a PNG that differs from the same screen drawn in the system's monospace font."""
        # Arrange
        svg = _screenshot(tmp_path, "/ss.svg", "x -> y != z >= 0").read_text(encoding="utf-8")

        # Act
        shipped = svg_to_png(svg)
        fallback = svg_to_png(svg.replace(local_fonts.FAMILY, "No Such Font"))

        # Assert
        assert shipped != fallback, "the family the screenshot names is the one that ships"

    @pytest.mark.rule("screenshot-as-shown")
    @pytest.mark.parametrize(
        "character",
        [
            pytest.param("Ω", id="Greek, in the font a PNG is drawn in"),
            pytest.param(
                "✗",
                id="in the system's fonts only",
                marks=pytest.mark.skipif(
                    sys.platform == "linux", reason="a Linux runner may have no other font"
                ),
            ),
        ],
    )
    def test_a_character_the_font_lacks_is_still_drawn(self, character):
        """A character is drawn as itself, not as the empty box of one that no font has."""
        nowhere = "\U000e0fff"  # a code point assigned to nothing
        actual = _png((0, character))
        assert actual != _png((0, nowhere)) and actual != _png((0, " "))


class TestFigures:
    """Example 6: the pictures in the help and the README."""

    @pytest.mark.rule("browser-fetches-nothing")
    @pytest.mark.parametrize("figure", FIGURES, ids=lambda path: path.stem)
    def test_a_figure_asks_nobody_for_a_font(self, figure):
        """A figure names its font and loads none: opened on its own it asks no site for anything."""
        svg = figure.read_text(encoding="utf-8")
        assert "@font-face" not in _style(svg)
        assert _outside_addresses(_style(svg)) == []

    def test_there_are_figures_to_check(self):
        """The help's figures and the README's are both found."""
        folders = {path.parent.name for path in FIGURES}
        assert len(FIGURES) > 20 and len({path.parent for path in FIGURES}) == 2, folders

    @pytest.mark.rule("browser-fetches-nothing")
    def test_a_new_figure_is_a_screenshot_without_the_font(self, tmp_path):
        """drop_fonts, which the figure scripts use, takes the faces out of a screenshot and leaves the rest."""
        # Arrange
        svg = _screenshot(tmp_path, "/ss.svg", "AT+INFO").read_text(encoding="utf-8")

        # Act
        figure = local_fonts.drop_fonts(svg)

        # Assert
        assert "@font-face" not in figure and "base64" not in figure
        assert figure.partition("</style>")[2] == svg.partition("</style>")[2]
        assert local_fonts.FAMILY in _style(figure), "it still names the font"
