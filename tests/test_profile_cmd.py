"""/run.profile.cmd takes its temporary script away again, however the run ends.

The command times one line by writing it to run/ as a one-line script.
Until 2026-12-12 that file stayed until the next config load swept it, so
``/run.list`` and the Run picker offered it as one of the user's scripts.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from cfg_on_disk import write_config
from pilot_wait import dispatch_on_worker, start_on_worker, until

from termapy.cli import CLITerminal
from termapy.folders import PROFILE_TMP_GLOB
from termapy.mcp.server import MCPHost


def _config(tmp_path: Path) -> tuple[dict, Path]:
    """A config whose run/ holds one script of the user's, ``mine.run``."""
    cfg, config_path = write_config(tmp_path, "rig", eol="\r", auto_connect=False)
    run = config_path.parent / "run"
    run.mkdir()
    (run / "mine.run").write_text("/print mine\n", encoding="utf-8")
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


def _temps(tmp_path: Path) -> list[str]:
    """The temporary scripts in the config's run/."""
    return [path.name for path in (tmp_path / "rig" / "run").glob(PROFILE_TMP_GLOB)]


@pytest.mark.rule("script-ends-clean")
@pytest.mark.parametrize("frontend", ["cli", "mcp"])
def test_two_profiled_commands_leave_no_script(tmp_path, frontend):
    """Run twice, /run.profile.cmd leaves run/ and /run.list with the user's script alone."""
    # Arrange
    host = _host(tmp_path, frontend)

    # Act
    results = [host.repl.dispatch("run.profile.cmd /print hi") for _ in range(2)]
    listed = host.repl.dispatch("run.list").data

    # Assert
    assert [result.success for result in results] == [True, True], results[0].error
    assert _temps(tmp_path) == [], "no temporary script is left in run/"
    assert [record["name"] for record in listed] == ["mine.run"], "nor listed"
    assert len(list((tmp_path / "rig" / "prof").glob("*.csv"))) == 2, "both runs were timed"


@pytest.mark.rule("run-answers-for-its-lines")
@pytest.mark.parametrize("frontend", ["cli", "mcp"])
def test_the_answer_names_no_deleted_file(tmp_path, frontend):
    """The value is the command's time, and the data its line, naming no path: the temporary script is gone."""
    result = _host(tmp_path, frontend).repl.dispatch("run.profile.cmd /print hi")

    data = result.data or {}
    lines = [row["cmd"] for row in data.get("lines", [])]
    actual = (result.success, type(result.value), "path" in data, lines)
    assert actual == (True, float, False, ["/print hi"]), result.error


@pytest.mark.rule("script-ends-clean")
def test_a_failed_command_leaves_no_script(tmp_path, capsys):
    """A command that fails while it is timed leaves nothing in run/, twice."""
    # Arrange
    host = _host(tmp_path, "cli")

    # Act
    for _ in range(2):
        host.repl.dispatch("run.profile.cmd /nosuch")

    # Assert
    assert capsys.readouterr().out.count("Unknown command: nosuch") == 2, "it ran and failed"
    assert _temps(tmp_path) == []


@pytest.mark.rule("script-ends-clean")
def test_a_run_that_cannot_be_timed_leaves_no_script(tmp_path, capsys):
    """A run that ends before its first line, its timing file refused, leaves nothing in run/."""
    # Arrange -- a file stands where the prof/ folder goes
    host = _host(tmp_path, "cli")
    (tmp_path / "rig" / "prof").write_text("in the way", encoding="utf-8")

    # Act
    host.repl.dispatch("run.profile.cmd /print hi")

    # Assert
    assert "Script error: " in capsys.readouterr().out, "the run ended in its setup"
    assert _temps(tmp_path) == []


@pytest.mark.rule("script-ends-clean")
def test_a_refused_run_leaves_no_script(tmp_path, capsys):
    """Refused because scripts are nested too deep, the command takes its script away itself: no run ends."""
    # Arrange -- each level profiles a command, then runs itself one level down
    host = _host(tmp_path, "cli")
    deep = tmp_path / "rig" / "run" / "deep.run"
    deep.write_text("/run.profile.cmd /print hi\n/run deep\n", encoding="utf-8")

    # Act
    host.repl.dispatch("run deep")

    # Assert
    said = capsys.readouterr().out
    assert said.count("Script nesting too deep") == 2, "the last level's two lines were refused"
    assert _temps(tmp_path) == []


@pytest.mark.rule("script-ends-clean")
def test_a_config_load_leaves_no_script_in_the_old_config(tmp_path):
    """A timed /cfg.load ends in another config, and the config it left has nothing in run/."""
    # Arrange
    host = _host(tmp_path, "cli")
    _, other = write_config(tmp_path, "other", eol="\r", auto_connect=False)

    # Act
    host.repl.dispatch(f"run.profile.cmd /cfg.load {other}")

    # Assert
    assert Path(host.config_path) == other, "the load happened"
    assert _temps(tmp_path) == [], "a load sweeps only the config it loads"


@pytest.mark.rule("script-ends-clean")
def test_the_tui_takes_the_script_away_when_the_run_ends(tmp_path):
    """In the TUI the script is gone once its run finishes, and once it is stopped part way."""
    from termapy.app import SerialTerminal

    async def scenario():
        # Arrange
        cfg, config_path = _config(tmp_path)
        cfg["_config_path"] = str(config_path)
        app = SerialTerminal(cfg, str(config_path))
        app.repl.global_root = tmp_path
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.pause()

            # Act -- one run that finishes, then one stopped part way
            finished, _ = await dispatch_on_worker(pilot, app, "/run.profile.cmd /print hi")
            ended = await until(pilot, lambda: not app.repl.in_script)
            after_finish = _temps(tmp_path)

            worker, _ = start_on_worker(app, "/run.profile.cmd /delay 30s")
            timed = tmp_path / "rig" / "prof"
            await until(pilot, lambda: len(list(timed.glob("*.csv"))) == 2)
            running = app.repl.in_script
            app.repl.script_stop_event.set()
            stopped = await until(pilot, lambda: not worker.is_alive() and not app.repl.in_script)
            after_stop = _temps(tmp_path)

            # Assert
            assert finished.success is True, finished.error
            assert (ended, running, stopped) == (True, True, True), "one finished, one was stopped"
            assert (after_finish, after_stop) == ([], []), "neither left its script"
            assert len(list(timed.glob("*.csv"))) == 2, "both runs were timed"

    asyncio.run(scenario())
