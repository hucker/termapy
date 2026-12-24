"""A script that cannot be read is refused in words in every frontend, and the session goes on.

Until 2026-12-12 a ``.run`` file that was not UTF-8 (a degree sign in an
older Windows code page, or the UTF-16 that Windows PowerShell's ``>``
writes) ended the TUI, whether it was run or opened in the editor, and left
the CLI and MCP believing a script still ran.  So did a ``/run.profile``
whose timing file could not be made.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from cfg_on_disk import write_config
from pilot_wait import dispatch_on_worker, until

from termapy.cli import CLITerminal
from termapy.folders import read_script_text
from termapy.mcp.server import MCPHost
from termapy.pickers import on_proto_picked, on_script_picked

_CP1252 = "# Title\n/print 25\xb0C\n".encode("cp1252")
_REFUSED = "bad.run is not UTF-8 text (line 2, byte 0xB0); save it as UTF-8"


def _config(tmp_path: Path) -> tuple[dict, Path]:
    """A DEMO config whose run/ holds one script that is not UTF-8 and one that is."""
    cfg, config_path = write_config(tmp_path, "rig", eol="\r", auto_connect=False)
    run = config_path.parent / "run"
    run.mkdir()
    (run / "bad.run").write_bytes(_CP1252)
    (run / "good.run").write_text("/print good ran\n", encoding="utf-8")
    return cfg, config_path


def _host(tmp_path: Path, frontend: str) -> CLITerminal | MCPHost:
    """A CLI or MCP host on ``_config``."""
    cfg, config_path = _config(tmp_path)
    if frontend == "cli":
        host = CLITerminal(cfg, str(config_path), no_color=True, term_width=120)
    else:
        host = MCPHost(cfg, str(config_path), verbose=False)
    host.repl.global_root = tmp_path
    return host


def _tui(tmp_path: Path):
    """A TUI on ``_config``."""
    from termapy.app import SerialTerminal

    cfg, config_path = _config(tmp_path)
    cfg["_config_path"] = str(config_path)
    app = SerialTerminal(cfg, str(config_path))
    app.repl.global_root = tmp_path
    return app


class TestReadScriptText:
    @pytest.mark.rule("script-text-one-reader")
    @pytest.mark.parametrize(
        ("data", "where"),
        [
            (_CP1252, "line 2, byte 0xB0"),
            ("/print hi\n".encode("utf-16"), "line 1, byte 0xFF"),
        ],
        ids=["code-page", "utf-16"],
    )
    def test_another_encoding_is_named_with_the_place(self, tmp_path, data, where):
        """A file in another encoding raises one sentence: the file, the line, the byte and the fix."""
        # Arrange
        path = tmp_path / "bad.run"
        path.write_bytes(data)

        # Act
        with pytest.raises(ValueError) as caught:
            read_script_text(path)

        # Assert
        assert str(caught.value) == f"bad.run is not UTF-8 text ({where}); save it as UTF-8"

    @pytest.mark.rule("script-text-one-reader")
    def test_a_byte_order_mark_and_crlf_are_read(self, tmp_path):
        """What Notepad saves reads as plain lines."""
        # Arrange
        path = tmp_path / "ok.run"
        path.write_bytes("\ufeff/print 25\xb0C\r\n/cls\r\n".encode())

        # Act / Assert
        assert read_script_text(path) == "/print 25\xb0C\n/cls\n"


class TestRun:
    @pytest.mark.rule("script-ends-clean")
    @pytest.mark.parametrize("frontend", ["cli", "mcp"])
    @pytest.mark.parametrize("command", ["run", "run.profile"])
    def test_a_bad_script_is_refused_and_the_next_one_runs(self, tmp_path, frontend, command):
        """/run on a file that is not UTF-8 fails with the place, twice, and nothing counts as running."""
        # Arrange
        host = _host(tmp_path, frontend)
        host.ctx.ns("flags")["echo_repl"] = True

        # Act
        seen = []
        for _ in range(2):
            result = host.repl.dispatch(f"{command} bad")
            seen.append((result.success, result.error, host.repl.in_script))
        after = host.repl.dispatch("run good")

        # Assert
        assert seen == [(False, f"Script error: {_REFUSED}", False)] * 2
        assert (after.success, host.repl.in_script) == (True, False), after.error
        assert host.repl.echo_repl is True, "the user's command echo is as it was"

    @pytest.mark.rule("script-ends-clean")
    def test_a_script_runs_on_past_a_bad_one(self, tmp_path, capsys):
        """A nested /run of a bad file prints its error, and the outer script's next line runs."""
        # Arrange
        host = _host(tmp_path, "cli")
        outer = Path(host.config_path).parent / "run" / "outer.run"
        outer.write_text("/run bad\n/print went on\n", encoding="utf-8")

        # Act
        host.repl.dispatch("run outer")

        # Assert
        said = " ".join(capsys.readouterr().out.split())
        assert _REFUSED in said and "went on" in said, said
        assert host.repl.in_script is False

    @pytest.mark.rule("script-ends-clean")
    @pytest.mark.parametrize("frontend", ["cli", "mcp"])
    def test_a_profile_that_cannot_be_written_runs_nothing(self, tmp_path, frontend):
        """/run.profile whose prof/ cannot be made runs no line, and the next /run works."""
        # Arrange -- a file stands where the folder goes
        host = _host(tmp_path, frontend)
        folder = Path(host.config_path).parent
        (folder / "prof").write_text("in the way", encoding="utf-8")
        (folder / "run" / "mark.run").write_text("/print ran > mark.txt\n", encoding="utf-8")

        # Act
        host.repl.dispatch("run.profile mark")
        stuck, ran = host.repl.in_script, (folder / "cap" / "mark.txt").exists()
        after = host.repl.dispatch("run mark")

        # Assert
        assert (stuck, ran) == (False, False), "it ended before its first line"
        assert after.success is True, after.error
        assert (folder / "cap" / "mark.txt").exists(), "the same script runs without the timing"

    @pytest.mark.rule("script-ends-clean")
    def test_a_one_shot_run_exits_1(self, tmp_path, capsys):
        """termapy --run bad.run says why and exits 1, so a CI step sees it."""
        # Arrange
        cfg, config_path = _config(tmp_path)
        script = config_path.parent / "run" / "bad.run"
        host = CLITerminal(
            cfg, str(config_path), no_color=True, term_width=200, run_script=str(script)
        )
        host.repl.global_root = tmp_path

        # Act
        host.run()

        # Assert
        assert host._run_exit_code == 1
        assert _REFUSED in capsys.readouterr().out

    @pytest.mark.rule("script-ends-clean")
    def test_the_tui_stays_up(self, tmp_path):
        """In the TUI a bad script and a profile that cannot be written each say why, and the next script runs."""

        async def scenario():
            # Arrange
            app = _tui(tmp_path)
            (Path(app.config_path).parent / "prof").write_text("in the way", encoding="utf-8")
            async with app.run_test(size=(160, 40)) as pilot:
                await pilot.pause()

                # Act
                refused, _ = await dispatch_on_worker(pilot, app, "/run bad")
                await dispatch_on_worker(pilot, app, "/run.profile good")
                said = await until(
                    pilot,
                    lambda: (
                        app._get_screen_text().count("Script error: ") == 2
                        and not app.repl.in_script
                    ),
                )
                await dispatch_on_worker(pilot, app, "/run good")
                ran = await until(pilot, lambda: "good ran" in app._get_screen_text())

                # Assert
                assert (refused.success, refused.error) == (False, f"Script error: {_REFUSED}")
                assert (said, ran) == (True, True), app._get_screen_text()

        asyncio.run(scenario())


def _editor_ready(app) -> bool:
    """The file editor is on top and has finished its setup: its Cancel button has its tooltip."""
    from termapy.dialogs.file_editor import FileEditor

    screen = app.screen
    if not isinstance(screen, FileEditor):
        return False
    cancel = screen.query(f"#{screen.IDS}-cancel")
    return bool(cancel) and cancel.first().tooltip is not None


class TestEdit:
    @pytest.mark.rule("script-text-one-reader")
    @pytest.mark.rule("affordance-dispatches")
    @pytest.mark.parametrize(
        ("folder", "name", "pick"),
        [("run", "bad.run", on_script_picked), ("proto", "bad.pro", on_proto_picked)],
        ids=["run", "proto"],
    )
    def test_no_editor_opens_over_text_it_cannot_read(self, tmp_path, folder, name, pick):
        """/edit and the picker's Edit open a good file, and on a bad one say why and leave it alone."""
        from termapy.dialogs.file_editor import FileEditor

        async def scenario():
            # Arrange
            app = _tui(tmp_path)
            place = Path(app.config_path).parent / folder
            place.mkdir(exist_ok=True)
            bad, fine = place / name, place / f"fine{Path(name).suffix}"
            bad.write_bytes(_CP1252)
            fine.write_text("# Fine\n", encoding="utf-8")
            async with app.run_test(size=(160, 40)) as pilot:
                await pilot.pause()

                # Act
                typed, _ = await dispatch_on_worker(pilot, app, f"/edit {folder}/{name}")
                pick(app, ("edit", str(bad)))
                said = await until(
                    pilot, lambda: app._get_screen_text().count("Cannot edit: ") == 2
                )
                opened_on_bad = isinstance(app.screen, FileEditor)
                pick(app, ("edit", str(fine)))
                # Wait for the editor's setup, not only its screen: the app
                # closing mid-mount removes the widgets its setup looks up.
                opened = await until(pilot, lambda: _editor_ready(app), seconds=15)

                # Assert
                assert typed.success is False and typed.error.startswith(
                    f"Cannot edit: {name} is not UTF-8 text (line 2"
                ), typed.error
                actual = (said, opened_on_bad, opened)
                assert actual == (True, False, True), app._get_screen_text()
                assert bad.read_bytes() == _CP1252, "the file is as it was"

        asyncio.run(scenario())
