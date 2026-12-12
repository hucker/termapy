"""Built-in plugin: screenshot commands (ss.svg, ss.png, ss.txt + folder ops).

All three need a rendered surface and a loaded config whose ``ss/``
they write to, so they declare ``CapabilitySet.SCREEN_CAPTURE`` and rely
on dispatch's capability gate to produce a clean error where either is
missing.  Each is one handler in every
frontend (registry ``one-handler-per-command``), reaching the screen
through ``ctx.ui``: ``export_screenshot`` for the SVG and PNG,
``get_screen_text`` for the text.

The ``list / explore / show / clear`` folder operations come from
``folder_ops.build_folder_subcommands("ss")`` -- one uniform family
shared with every other top-level folder plugin.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import termapy
from termapy.folder_ops import build_folder_subcommands, stamped_path
from termapy.folders import SS, ensure_folder
from termapy.help_dynamic import compose, folder_line
from termapy.plugins import CapabilitySet, CmdResult, Command, UsageError
from termapy.scripting import parse_count_arg, select_lines

if TYPE_CHECKING:
    from collections.abc import Callable

    from termapy.plugins import PluginContext

# The font Rich's SVG asks for, shipped with termapy so a PNG reads the same
# on every machine; OFL.txt beside the faces is their license.
_FONT_DIR = Path(termapy.__file__).parent / "fonts"
_FONT_FILES = ("FiraCode-Regular.ttf", "FiraCode-Bold.ttf")
_FONT_FAMILY = "Fira Code"

# resvg-py is the png extra, so an install without it answers /ss.png
# with this, and the SVG and text screenshots are unaffected.
PNG_EXTRA_MISSING = (
    "PNG screenshots need the png extra, which is not installed: "
    'pip install "termapy[png]", or uv tool install "termapy[png]"'
)


def _ss_long_help(ctx: PluginContext) -> str:
    """Green one-liner showing the count of saved screenshots."""
    return folder_line(ctx, "ss", noun="screenshot")


def _ss_long_help_with_prose(prose: str) -> Callable[[PluginContext], str]:
    """Build a callable that puts the ss/ screenshot count above a subcommand's own prose."""

    def _long(ctx: PluginContext) -> str:
        return compose(_ss_long_help(ctx), prose)

    return _long


_SS_SVG_PROSE = (
    "Saves the whole screen as drawn, title bar and buttons included, to a\n"
    "new file in ss/ named for the name and the date and time."
)

_SS_PNG_PROSE = (
    "Saves the screen as {prefix}ss.svg does, drawn as a PNG in the Fira\n"
    "Code font that ships with termapy, so it looks the same on every\n"
    "machine.  Needs the png extra."
)

_SS_TXT_PROSE = (
    "Saves the output pane's text: the whole scrollback, not only what is\n"
    "in view.  N>0 saves the last N lines, N<0 the first N; omit N for all\n"
    "of them."
)


def svg_to_png(svg: str) -> bytes:
    """Draw a screenshot's SVG text into PNG bytes, at the SVG's own size.

    resvg does the drawing.  It draws a family it cannot find (the title's
    ``arial``, which it does not match even on Windows) in the generic
    serif face, so that face is Fira Code too.  Every character Fira Code
    has is drawn the same with or without the system's fonts.

    Args:
        svg: The SVG document, as ``ctx.ui.export_screenshot`` returns it.

    Returns:
        The PNG file's bytes.

    Raises:
        ImportError: resvg-py, the png extra, is not installed.
    """
    import resvg_py  # loaded by the first PNG, not at startup (flag-paths-light)

    return resvg_py.svg_to_bytes(
        svg_string=svg,
        font_files=[str(_FONT_DIR / name) for name in _FONT_FILES],
        serif_family=_FONT_FAMILY,
    )


# ── Handlers ─────────────────────────────────────────────────────────────────
# A handler's docstring is its developer help: /help.dev <command> prints it
# and developer /search indexes it, so keep it true (registry handler-docstring).


def _handler_svg(ctx: PluginContext, args: str) -> CmdResult:
    """Save a timestamped SVG screenshot of the terminal.

    Writes ``<ss_dir>/<name>_<YYYYmmdd_HHMMSS>.svg`` and answers with the
    resolved path on the result channel, so ``.silent`` saves without a
    word, then tells the host the folder changed, so the SS button's
    counts follow.

    Args:
        ctx: Plugin context: the screen, the ss/ folder and the output.
        args: Optional name stem; defaults to ``"screenshot"``.

    Returns:
        ``CmdResult.ok(value=path)``, the SVG's full path.
    """
    base = args.strip() or "screenshot"
    svg = ctx.ui.export_screenshot()
    path = stamped_path(ensure_folder(ctx.fs.ss_dir), base, ".svg").resolve()
    path.write_text(svg, encoding="utf-8")
    ctx.internal.folder_changed(SS)
    ctx.io.result(f"SVG screenshot saved: {path}", "green")
    return CmdResult.ok(value=str(path))


def _handler_png(ctx: PluginContext, args: str) -> CmdResult:
    """Save a timestamped PNG screenshot of the terminal.

    The screen's SVG, the one ``/ss.svg`` saves, drawn into pixels by
    ``svg_to_png``.  Writes ``<ss_dir>/<name>_<YYYYmmdd_HHMMSS>.png`` and
    answers with the resolved path on the result channel, so ``.silent``
    saves without a word, then tells the host the folder changed, so the
    SS button's counts follow.

    Args:
        ctx: Plugin context: the screen, the ss/ folder and the output.
        args: Optional name stem; defaults to ``"screenshot"``.

    Without the png extra it fails with ``PNG_EXTRA_MISSING``, the
    install hint, and writes nothing.

    Returns:
        ``CmdResult.ok(value=path)``, the PNG's full path.
    """
    base = args.strip() or "screenshot"
    svg = ctx.ui.export_screenshot()
    try:
        png = svg_to_png(svg)
    except ImportError:
        return CmdResult.fail(msg=PNG_EXTRA_MISSING)
    path = stamped_path(ensure_folder(ctx.fs.ss_dir), base, ".png").resolve()
    path.write_bytes(png)
    ctx.internal.folder_changed(SS)
    ctx.io.result(f"PNG screenshot saved: {path}", "green")
    return CmdResult.ok(value=str(path))


def _handler_txt(ctx: PluginContext, args: str) -> CmdResult:
    """Save a timestamped plain-text screenshot of the terminal scrollback.

    Writes the screen's text, ``ctx.ui.get_screen_text``, to
    ``<ss_dir>/<name>_<YYYYmmdd_HHMMSS>.txt``.  An optional integer selects
    a slice: ``N>0`` saves the last N lines (most recent), ``N<0`` the
    first N; omit it for the whole buffer.  Answers with the line count and
    the resolved path on the result channel (``.silent`` says nothing),
    then tells the host the folder changed, so the SS button's counts
    follow.

    Args:
        ctx: Plugin context: the screen, the ss/ folder and the output.
        args: Optional name stem and/or line count; name defaults to
            ``"screenshot"``.

    Returns:
        ``CmdResult.ok(value=path)``, the text file's full path.

    Raises:
        UsageError: The count is not an integer.
    """
    try:
        base, count = parse_count_arg(args, "screenshot")
    except ValueError as e:
        raise UsageError(str(e)) from None
    raw = ctx.ui.get_screen_text()
    text = "\n".join(select_lines(raw.splitlines(), count))
    path = stamped_path(ensure_folder(ctx.fs.ss_dir), base, ".txt").resolve()
    path.write_text(text, encoding="utf-8")
    ctx.internal.folder_changed(SS)
    saved = len(text.splitlines())
    ctx.io.result(f"Text screenshot saved ({saved} lines): {path}", "green")
    return CmdResult.ok(value=str(path))


# ── COMMAND (must be at end of file) ──────────────────────────────────────────
COMMAND = Command(
    group="terminal",
    name="ss",
    help="Screenshot tools: save SVG/PNG/text, manage folder.",
    intro=(
        "Save what is on screen as an SVG or PNG image or as text, and manage "
        "the screenshots kept in this config's ss/ folder."
    ),
    long_help=_ss_long_help,
    # Bare /ss is the SS button: open ss/, or list it where there is no
    # desktop to open it on.
    bare_sub="explore",
    bare_without_desktop="list",
    # /help ss ends with /ss.list's table.  explore and list both come
    # from build_folder_subcommands("ss") at the end of sub_commands.
    help_list="list",
    sub_commands={
        "svg": Command(
            args="{name}",
            help="Save an SVG screenshot of the terminal.",
            long_help=_ss_long_help_with_prose(_SS_SVG_PROSE),
            handler=_handler_svg,
            needs=CapabilitySet.SCREEN_CAPTURE,
        ),
        "png": Command(
            args="{name}",
            help="Save a PNG screenshot of the terminal.",
            long_help=_ss_long_help_with_prose(_SS_PNG_PROSE),
            handler=_handler_png,
            needs=CapabilitySet.SCREEN_CAPTURE,
        ),
        "txt": Command(
            args="{name} {N}",
            help="Save a text screenshot (optionally last/first N lines).",
            long_help=_ss_long_help_with_prose(_SS_TXT_PROSE),
            handler=_handler_txt,
            needs=CapabilitySet.SCREEN_CAPTURE,
        ),
        **build_folder_subcommands("ss"),
    },
)
