"""Where there is no desktop the user sees (SSH, a --web tab on the network), what would open a desktop app prints or lists in the pane instead.

Registry ``links-print-without-desktop``: a link never names a command that
opens a viewer, an editor or a file manager on a screen nobody is looking
at.  The click rules themselves are pinned in ``test_folder_links.py``;
this file drives the places that use them: the TUI's Log, SS and Cap
buttons, the capture's completion line, the log lists, and ``/show``,
which prints and so needs no desktop at all.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest
from cfg_on_disk import write_config
from pilot_wait import until
from textual.widgets import Button

from termapy.capture import CaptureResult
from termapy.cli import CLITerminal
from termapy.config import cmd_prefix
from termapy.folders import LOG_TAIL_LINES


def _set_desktop(ctx, desktop: bool) -> list[str]:
    """Give ``ctx`` a desktop or take it away, and record what ``ctx.fs.open_file`` opens.

    CapabilitySet is frozen, so a changed copy goes into the context and
    every handle's snapshot.  ``_open_file_impl`` is the host's seam (wired
    to ``open_with_system`` in production); a list stands in for the viewer.
    """
    ctx.capabilities = replace(ctx.capabilities, gui_apps=desktop)
    ctx.sync_capabilities()
    opened: list[str] = []
    ctx.fs._open_file_impl = lambda path: opened.append(str(path))
    return opened


def _tui(tmp_path: Path):
    """A TUI over a bare DEMO-port config that does not connect at load."""
    from termapy.app import SerialTerminal

    cfg, config_path = write_config(tmp_path, "rig", eol="\r", auto_connect=False)
    cfg["_config_path"] = str(config_path)
    app = SerialTerminal(cfg, str(config_path))
    app.repl.global_root = tmp_path
    return app, config_path


@pytest.fixture
def cli(tmp_path):
    """A CLI host over a bare config, not connected: the commands here read files."""
    cfg, config_path = write_config(tmp_path, "rig", eol="\r", auto_connect=False)
    cfg["_config_path"] = str(config_path)
    terminal = CLITerminal(cfg, str(config_path), no_color=True, term_width=120)
    terminal.repl.global_root = tmp_path
    return terminal


@pytest.mark.rule("links-print-without-desktop")
def test_the_log_ss_and_cap_buttons_print_and_list_in_the_pane(tmp_path):
    """With no desktop, Log, SS and Cap run bare /log, /ss and /cap, which print and list; nothing opens, and the tooltips say so."""

    async def scenario():
        # Arrange
        app, config_path = _tui(tmp_path)
        for folder, name in (("cap", "boot.txt"), ("ss", "screen.svg")):
            (config_path.parent / folder).mkdir()
            (config_path.parent / folder / name).write_text("x\n", encoding="utf-8")
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            opened = _set_desktop(app.repl.ctx, False)
            app._sync_file_buttons()
            ran: dict[str, object] = {}
            prefix = cmd_prefix(app.cfg)
            app.repl.add_post_dispatch_observer(
                lambda line, result: ran.update({line.removeprefix(prefix): result.value})
            )

            # Act
            for button in ("#btn-log", "#btn-ss-dir", "#btn-cap-dir"):
                await pilot.click(button)
            await until(pilot, lambda: len(ran) == 3)

            # Assert
            assert sorted(ran) == ["cap", "log", "ss"], "each button runs its bare command"
            counts = {name: isinstance(value, int) for name, value in ran.items()}
            assert counts == {"cap": True, "log": True, "ss": True}, (
                "each answered with a count, as a list or a print does, never an opened path"
            )
            text = app._get_screen_text()
            assert "boot.txt" in text and "screen.svg" in text, "the two folders are listed"
            assert opened == [], "no viewer and no file manager"
            tips = [
                str(app.query_one(button, Button).tooltip)
                for button in ("#btn-log", "#btn-ss-dir", "#btn-cap-dir")
            ]
            assert [tip.split(" (")[0].rstrip(".") for tip in tips] == [
                f"Print the log's last {LOG_TAIL_LINES} lines",
                "List screenshots",
                "List captures",
            ], "each tooltip says what a press does here"

    asyncio.run(scenario())


@pytest.mark.rule("links-print-without-desktop")
@pytest.mark.parametrize(("desktop", "expected"), [(True, "cap.show"), (False, "cap.dump")])
def test_the_capture_line_links_its_file(tmp_path, desktop, expected):
    """A capture's completion line links its file: to the viewer on a desktop, to a print without one."""

    async def scenario():
        # Arrange
        app, config_path = _tui(tmp_path)
        async with app.run_test() as pilot:
            await pilot.pause()
            _set_desktop(app.repl.ctx, desktop)
            capture = config_path.parent / "cap" / "boot.txt"
            capture.parent.mkdir()
            capture.write_text("hello\n", encoding="utf-8")
            result = CaptureResult(path=capture, byte_count=6, raw=False, lines=1)

            # Act
            app._on_capture_complete(result)
            await until(pilot, lambda: "Capture complete" in app._get_screen_text())

            # Assert
            actual = [link.command for link in app._links.values()]
            assert actual == [f"{expected} boot.txt"], "the path is the line's one link"

    asyncio.run(scenario())


@pytest.mark.rule("links-print-without-desktop")
def test_a_log_list_row_prints_the_logs_newest_lines(cli):
    """/log.list's names open the log on a desktop and print its newest lines without one."""
    # Arrange
    log = Path(cli.ctx.config_path).with_suffix(".log")
    log.write_text("one\ntwo\n", encoding="utf-8")

    # Act: the handler's answer, whose view dispatch would print and drop
    handler = cli.repl.ctx.internal.plugins["log.list"].handler
    actual = {}
    for desktop in (True, False):
        _set_desktop(cli.ctx, desktop)
        view = handler(cli.ctx, "").view
        assert view is not None, "a list answers a table"
        link = view.columns[0].link(view.records[0])
        actual[desktop] = None if link is None else link.command

    # Assert
    expected = {True: f"log.show {log.name}", False: f"log.dump {log.name} {LOG_TAIL_LINES}"}
    assert actual == expected


@pytest.mark.rule("links-print-without-desktop")
def test_show_prints_with_no_desktop_and_stays_out_of_a_confined_session(cli, tmp_path):
    """/show prints a file where there is no desktop; a confined session, which may not read the whole machine, refuses it."""
    # Arrange
    notes = tmp_path / "notes.txt"
    notes.write_text("hello from notes\n", encoding="utf-8")
    _set_desktop(cli.ctx, False)

    # Act
    shown = cli.repl.dispatch_full(f"/show {notes}")
    shown_cfg = cli.repl.dispatch_full("/show.cfg")
    cli.ctx.capabilities = replace(cli.ctx.capabilities, filesystem_unconfined=False)
    cli.ctx.sync_capabilities()
    confined = cli.repl.dispatch_full(f"/show {notes}")

    # Assert
    actual = (shown.success, shown_cfg.success, confined.success)
    assert actual == (True, True, False), "it needs host-wide file access, not a desktop"
    assert "filesystem_unconfined" in confined.error, confined.error


@pytest.mark.rule("links-print-without-desktop")
def test_a_bare_form_that_opens_a_desktop_app_has_a_twin(cli):
    """Every bare form whose command needs a desktop declares what runs without one: /log, /log.diag, /ss, /cap."""
    # Arrange
    plugins = cli.repl.ctx.internal.plugins

    # Act
    desktop_bare = sorted(
        name
        for name, plugin in plugins.items()
        if plugin.bare_command in plugins and plugins[plugin.bare_command].needs.gui_apps
    )
    without_twin = [name for name in desktop_bare if not plugins[name].bare_without_desktop]

    # Assert
    assert without_twin == [], "declare bare_without_desktop, the terminal's version"
    assert desktop_bare == ["cap", "log", "log.diag", "ss"], "the probe: the guard has work"
    twins = {name: plugins[name].bare_command_here(gui_apps=False) for name in desktop_bare}
    assert twins == {
        "cap": "cap.list",
        "log": f"log.dump {LOG_TAIL_LINES}",
        "log.diag": f"log.diag.dump {LOG_TAIL_LINES}",
        "ss": "ss.list",
    }


@pytest.mark.rule("links-print-without-desktop")
@pytest.mark.parametrize(
    ("bare_sub", "twin", "message"),
    [
        ("show", "nosuch", "bare_without_desktop 'nosuch' names no subcommand"),
        ("list", "list", "needs a bare_sub that needs a desktop"),
        ("show", "show", "'show' itself needs a desktop"),
    ],
)
def test_the_loader_holds_the_twin_to_its_shape(bare_sub, twin, message):
    """A twin must name a subcommand, sit beside a bare form that needs a desktop, and need none itself."""
    from termapy.plugins import CapabilitySet, CmdResult, Command
    from termapy.plugins.loader import command_entries

    # Arrange
    def handler(ctx, args):
        return CmdResult.ok(value="")

    command = Command(
        name="probe",
        help="Probe the twin.",
        bare_sub=bare_sub,
        bare_without_desktop=twin,
        sub_commands={
            "show": Command(help="Open it.", handler=handler, needs=CapabilitySet.GUI_APPS),
            "list": Command(help="List them.", handler=handler),
        },
    )

    # Act / Assert
    with pytest.raises(ValueError, match=message):
        command_entries(command, "test")


@pytest.mark.rule("links-print-without-desktop")
def test_bare_cap_opens_on_a_desktop_and_lists_without_one(cli):
    """Bare /cap opens cap/ in the file manager on a desktop and lists it, opening nothing, without one."""
    # Arrange
    opened = _set_desktop(cli.ctx, True)

    # Act
    on_desktop = cli.repl.dispatch_full("/cap")
    opened_on_desktop = list(opened)
    opened = _set_desktop(cli.ctx, False)
    without = cli.repl.dispatch_full("/cap")

    # Assert
    actual = (on_desktop.success, len(opened_on_desktop), without.success, opened, without.value)
    assert actual == (True, 1, True, [], 0), "the folder opened once, then was listed (empty)"
