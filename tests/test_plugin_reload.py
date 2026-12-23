"""Folder plugins reload when a file changes, at an entry point and never inside one.

Until 2026-12-22 a saved plugin needed a ``/cfg.load`` or a restart.  Now each
entry point (a typed or clicked line, a CLI line, an MCP call) first compares
the plugin folders with what the last load saw, and loads them again when a
file is new, changed or removed: never while a script or a paste runs or a
command executes, so everything one entry point runs uses one version of the
code (registry ``plugin-reload-between-entries``).  A reload fires
``on_config_load`` for the folder plugins and keeps ``ctx.ns()``.  A line that
answers with a JSON envelope carries the reload's lines in ``output_lines``
(``envelope-is-the-whole-answer``), and ``/plugin.reload`` loads on request,
a script included.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from termapy import load_report
from termapy.cli import CLITerminal
from termapy.defaults import default_cfg
from termapy.mcp.server import MCPHost
from termapy.plugins import LifecycleHook, format_usage

pytestmark = pytest.mark.rule("plugin-reload-between-entries")

_VER = '''\
from termapy.plugins import CmdResult, Command

VERSION = "{version}"


def _handler(ctx, args):
    """Answer this file's version and note the call."""
    ctx.ns("reload_test").setdefault("seen", []).append(VERSION)
    return CmdResult.ok(value=VERSION)


def on_config_load(ctx):
    """Note the load this version saw."""
    ctx.ns("reload_test").setdefault("loads", []).append(VERSION)


COMMAND = Command("Answer the version.", name="ver", handler=_handler)
'''

# Copies ver.next over ver.py, then runs /ver from inside its own handler.
_REWRITE = '''\
from pathlib import Path

from termapy.plugins import CmdResult, Command


def _handler(ctx, args):
    """Save ver.next as ver.py, then answer what /ver answers now."""
    folder = Path(__file__).parent
    (folder / "ver.py").write_text((folder / "ver.next").read_text())
    return CmdResult.ok(value=ctx.internal.dispatch("ver").value)


COMMAND = Command("Rewrite ver.py.", name="rewrite", handler=_handler)
'''

_BLINK = '''\
from termapy.plugins import CmdResult, Command


def _handler(ctx, args):
    """Answer blink."""
    return CmdResult.ok(value="blink")


COMMAND = Command("Answer blink.", name="blink", handler=_handler)
'''


def _save(path: Path, text: str) -> None:
    """Save as a quick editor does: the new time one microsecond after the file's last one.

    The same second as the last save, so a cache keyed by whole seconds and
    size cannot tell a same-size edit from the old file.
    """
    before = path.stat().st_mtime_ns if path.exists() else time.time_ns()
    path.write_text(text, encoding="utf-8")
    os.utime(path, ns=(before + 1000, before + 1000))


def _rig(tmp_path: Path) -> Path:
    """A config folder whose plugin/ holds ver.py at v1; the config's path."""
    config_path = tmp_path / "rig" / "rig.cfg"
    (config_path.parent / "plugin").mkdir(parents=True)
    _save(config_path.parent / "plugin" / "ver.py", _VER.format(version="v1"))
    config_path.write_text(json.dumps(default_cfg()))
    return config_path


@pytest.fixture
def plugins(tmp_path) -> Path:
    """The rig's plugin/ folder."""
    return tmp_path / "rig" / "plugin"


@pytest.fixture
def cli(tmp_path) -> CLITerminal:
    """A CLI session, no port open, started on the rig the way CLITerminal.run() starts."""
    config_path = _rig(tmp_path)
    made = CLITerminal(default_cfg(), str(config_path), no_color=True, term_width=120)
    # The checkout has a real termapy_cfg/plugin/; keep it out of the lifecycle.
    made.repl.global_root = tmp_path
    made.repl.fire_lifecycle("on_app_start")
    return made


@pytest.fixture
def host(tmp_path) -> Iterator[MCPHost]:
    """An MCP host started on the rig."""
    config_path = _rig(tmp_path)
    made = MCPHost(default_cfg(), str(config_path), verbose=False)
    made.repl.global_root = tmp_path
    made._fire_app_start()
    yield made


def _ver(cli: CLITerminal) -> str:
    """Run /ver as a typed line does; its value."""
    result = cli.repl.dispatch_full("/ver")
    assert result.success, f"/ver runs: {result.error}"
    return str(result.value)


def _reload_lines(text: str) -> list[str]:
    """The reload lines in printed output."""
    return [
        line.strip() for line in text.splitlines() if line.strip().startswith("Reloaded plugins:")
    ]


def test_an_edited_plugin_runs_its_new_code_each_time(cli, plugins, capsys):
    """Two saves in a row: the next line after each runs the saved code, after one reload line each."""
    # Arrange
    assert _ver(cli) == "v1"
    capsys.readouterr()

    # Act
    actual = []
    for version in ("v22", "v333"):
        _save(plugins / "ver.py", _VER.format(version=version))
        actual.append(_ver(cli))

    # Assert
    assert actual == ["v22", "v333"], "each line runs the code saved before it"
    expected = ["Reloaded plugins: ver.py (rig, changed)"] * 2
    assert _reload_lines(capsys.readouterr().out) == expected


def test_a_same_size_edit_in_the_same_second_runs_its_new_code(cli, plugins):
    """A save the same size as the last one, in the same second, still runs: no bytecode cache answers for it."""
    # Arrange
    assert _ver(cli) == "v1"

    # Act
    _save(plugins / "ver.py", _VER.format(version="v2"))

    # Assert
    assert _ver(cli) == "v2", "the reload executes the saved source, not the cached v1"


def test_a_new_and_a_removed_file_reload_in_one_line(cli, plugins, capsys):
    """A file added and a file deleted are one reload: the new command runs, the removed one is gone."""
    # Arrange
    capsys.readouterr()

    # Act
    _save(plugins / "blink.py", _BLINK)
    (plugins / "ver.py").unlink()
    blink = cli.repl.dispatch_full("/blink")
    ver = cli.repl.dispatch_full("/ver")

    # Assert
    expected = ["Reloaded plugins: blink.py (rig, new), ver.py (rig, removed)"]
    assert _reload_lines(capsys.readouterr().out) == expected
    assert blink.value == "blink", "the new file's command runs on the line that found it"
    assert not ver.success
    assert ver.error.startswith("Unknown command: ver"), ver.error


def test_a_broken_save_says_so_and_the_next_save_restores(cli, plugins, capsys):
    """A save with a syntax error reports it and drops the command; the next good save brings it back."""
    # Arrange
    assert _ver(cli) == "v1"
    capsys.readouterr()

    # Act
    _save(plugins / "ver.py", "def broken(\n")
    broken = cli.repl.dispatch_full("/ver")
    printed = capsys.readouterr().out
    _save(plugins / "ver.py", _VER.format(version="v22"))

    # Assert
    assert "Plugin error: ver.py: SyntaxError" in printed, printed
    assert not broken.success
    assert broken.error.startswith("Unknown command: ver"), broken.error
    assert _ver(cli) == "v22", "the fixed file loads at the next line"


def test_a_script_finishes_on_the_code_it_started_with(cli, plugins, tmp_path):
    """A save made by a script's own line waits for the script to end; the next line runs it."""
    # Arrange
    _save(plugins / "rewrite.py", _REWRITE)
    (plugins / "ver.next").write_text(_VER.format(version="v22"))
    run_folder = tmp_path / "rig" / "run"
    run_folder.mkdir()
    (run_folder / "edit.run").write_text("# Edit Then Ask\n/rewrite\n/ver\n")

    # Act
    script = cli.repl.dispatch_full("/run edit")
    after = _ver(cli)

    # Assert
    assert script.success, script.error
    actual = cli.ctx.ns("reload_test")["seen"]
    expected = ["v1", "v1", "v22"]
    assert actual == expected, "both calls in the script ran v1, the line after it v22"
    assert after == "v22"


def test_a_command_finishes_on_the_code_it_started_with(cli, plugins):
    """A command that saves a plugin and runs it from its own handler still runs the old code."""
    # Arrange
    _save(plugins / "rewrite.py", _REWRITE)
    (plugins / "ver.next").write_text(_VER.format(version="v22"))

    # Act
    inside = cli.repl.dispatch_full("/rewrite")

    # Assert
    assert inside.value == "v1", "no reload inside a running command"
    assert _ver(cli) == "v22", "the next line reloads"


def test_a_paste_runs_on_the_code_it_started_with(cli, plugins):
    """While a paste runs, its lines run the code it started with; the line after it reloads."""
    # Arrange
    cli.repl.pasting = True
    _save(plugins / "ver.py", _VER.format(version="v22"))

    # Act
    during = _ver(cli)
    cli.repl.pasting = False
    after = _ver(cli)

    # Assert
    assert (during, after) == ("v1", "v22")


def test_a_reload_fires_on_config_load_for_the_folder_plugins_only(cli, plugins):
    """The reloaded plugins' on_config_load runs, the app's does not, and ctx.ns() keeps its contents."""
    # Arrange
    app_loads: list[str] = []
    cli.repl.register_lifecycle_hook(
        LifecycleHook("on_config_load", lambda ctx: app_loads.append("app"), source="app")
    )
    assert _ver(cli) == "v1"

    # Act
    _save(plugins / "ver.py", _VER.format(version="v22"))
    assert _ver(cli) == "v22"

    # Assert
    state = cli.ctx.ns("reload_test")
    assert state["loads"] == ["v22"], "the reloaded plugin's hook ran once"
    assert app_loads == [], "an app hook is not a folder plugin"
    assert state["seen"] == ["v1", "v22"], "the namespace survived the reload"


def test_an_unchanged_folder_reloads_nothing(cli, capsys):
    """Lines with no save between them print no reload line and fire no hook."""
    # Act
    versions = [_ver(cli) for _ in range(3)]

    # Assert
    assert versions == ["v1"] * 3
    assert _reload_lines(capsys.readouterr().out) == []
    assert "loads" not in cli.ctx.ns("reload_test"), "no on_config_load without a change"


def test_trusted_plugins_only_never_reads_a_saved_plugin(tmp_path, plugins):
    """Under TERMAPY_TRUSTED_PLUGINS_ONLY a plugin saved during the session never loads."""
    # Arrange: the engine's trusted_only is the env var, read at import.
    config_path = _rig(tmp_path)
    session = CLITerminal(default_cfg(), str(config_path), no_color=True, term_width=120)
    session.repl.global_root = tmp_path
    session.repl.trusted_only = True
    session.repl.fire_lifecycle("on_app_start")

    # Act
    _save(plugins / "blink.py", _BLINK)
    result = session.repl.dispatch_full("/blink")

    # Assert
    assert not result.success
    assert result.error.startswith("Unknown command: blink"), result.error


def test_an_mcp_call_shows_the_reload_in_its_output(host, plugins):
    """An agent that saves a plugin and calls it gets the command's answer, the reload line first in its output."""
    # Arrange
    _save(plugins / "blink.py", _BLINK)

    # Act
    response = asyncio.run(host.run_command_async("/blink", "normal", 8.0))

    # Assert
    assert response["success"], response["error"]
    assert response["value"] == "blink"
    actual = [line["text"] for line in response["output_lines"]][:1]
    assert actual == ["Reloaded plugins: blink.py (rig, new)"], "the reload line comes first"


def _envelopes(text: str) -> list[dict]:
    """Each printed line, parsed: every one must be a JSON envelope."""
    return [json.loads(line) for line in text.splitlines() if line.strip()]


@pytest.mark.rule("envelope-is-the-whole-answer")
def test_a_json_line_carries_the_reload_in_its_envelope(cli, plugins, capsys):
    """A save, then a --json line: one envelope is printed, the reload line first in its output_lines."""
    # Arrange
    capsys.readouterr()
    _save(plugins / "ver.py", _VER.format(version="v22"))

    # Act
    cli.repl.dispatch_full("/ver --json")

    # Assert
    [envelope] = _envelopes(capsys.readouterr().out)
    assert envelope["value"] == "v22"
    assert envelope["output_lines"] == ["Reloaded plugins: ver.py (rig, changed)"]


@pytest.mark.rule("envelope-is-the-whole-answer")
def test_a_json_line_after_a_broken_save_carries_the_error(cli, plugins, capsys):
    """A broken save, then a --json line: the envelope says why the command failed and holds the load's error."""
    # Arrange
    capsys.readouterr()
    _save(plugins / "ver.py", "def broken(\n")

    # Act
    cli.repl.dispatch_full("/ver --json")

    # Assert
    [envelope] = _envelopes(capsys.readouterr().out)
    assert envelope["success"] is False
    assert envelope["error"].startswith("Unknown command: ver"), envelope["error"]
    reload_line, error_line = envelope["output_lines"][:2]
    assert reload_line == "Reloaded plugins: ver.py (rig, changed)"
    assert error_line.startswith("Plugin error: ver.py: SyntaxError"), error_line


@pytest.mark.rule("envelope-is-the-whole-answer")
def test_a_json_device_line_carries_the_reload_in_its_envelope(tmp_path, capsys):
    """A save, then a device line with --json on the DEMO port: its envelope holds the reload line."""
    # Arrange
    config_path = _rig(tmp_path)
    default_serial = default_cfg()["serial"]
    assert isinstance(default_serial, dict), "DEFAULT_CFG['serial'] is a dict"
    cfg = {**default_cfg(), "serial": {**default_serial, "port": "DEMO", "baud_rate": 115200}}
    session = CLITerminal(cfg, str(config_path), no_color=True, term_width=120)
    session.repl.global_root = tmp_path
    session.repl.fire_lifecycle("on_app_start")
    assert session._connect() is True, "the DEMO port opens"
    capsys.readouterr()
    _save(config_path.parent / "plugin" / "ver.py", _VER.format(version="v22"))

    # Act
    try:
        session.repl.dispatch_full("AT --json")
    finally:
        session._disconnect()

    # Assert: the request's echo ({"cmd": "AT"}) prints first, then the envelope.
    [envelope] = [
        json.loads(line)
        for line in capsys.readouterr().out.splitlines()
        if '"output_lines"' in line
    ]
    assert envelope["value"] == "OK", envelope
    assert envelope["output_lines"][:1] == ["Reloaded plugins: ver.py (rig, changed)"]


def test_plugin_reload_lists_each_file_and_runs_its_hook(cli):
    """/plugin.reload with nothing saved loads each file again: a row per file, its on_config_load run, ctx.ns() kept."""
    # Arrange
    assert _ver(cli) == "v1"

    # Act
    result = cli.repl.dispatch_full("/plugin.reload")

    # Assert
    assert result.success, result.error
    assert result.value == 1, "one row per plugin file"
    actual = [(row["file"], row["change"]) for row in result.data]
    assert actual == [("plugin/ver.py", "")], "nothing changed since the config loaded"
    state = cli.ctx.ns("reload_test")
    assert state["loads"] == ["v1"], "the file's on_config_load ran"
    assert state["seen"] == ["v1"], "the namespace survived the reload"


def test_plugin_reload_runs_inside_a_script(cli, plugins, tmp_path):
    """A script that edits a plugin and asks for /plugin.reload runs the edit on its next line."""
    # Arrange
    _save(plugins / "rewrite.py", _REWRITE)
    (plugins / "ver.next").write_text(_VER.format(version="v22"))
    run_folder = tmp_path / "rig" / "run"
    run_folder.mkdir()
    (run_folder / "test.run").write_text("# Edit And Reload\n/rewrite\n/plugin.reload\n/ver\n")

    # Act
    script = cli.repl.dispatch_full("/run test")

    # Assert
    assert script.success, script.error
    actual = cli.ctx.ns("reload_test")["seen"]
    assert actual == ["v1", "v22"], "the rewrite's own call ran v1, the line after the reload v22"


def test_plugin_reload_fails_on_a_file_that_does_not_load(cli, plugins):
    """/plugin.reload over a file with a syntax error fails, naming the file."""
    # Arrange
    _save(plugins / "ver.py", "def broken(\n")

    # Act
    result = cli.repl.dispatch_full("/plugin.reload")

    # Assert
    assert not result.success
    assert result.error == "Plugin failed to load: plugin/ver.py"


def test_plugin_reload_under_trusted_plugins_only_says_so(tmp_path, capsys):
    """Under TERMAPY_TRUSTED_PLUGINS_ONLY, /plugin.reload loads nothing, says why in one line and succeeds."""
    # Arrange: the engine's trusted_only is the env var, read at import.
    config_path = _rig(tmp_path)
    session = CLITerminal(default_cfg(), str(config_path), no_color=True, term_width=120)
    session.repl.global_root = tmp_path
    session.repl.trusted_only = True
    session.repl.fire_lifecycle("on_app_start")
    capsys.readouterr()

    # Act
    result = session.repl.dispatch_full("/plugin.reload")

    # Assert
    assert result.success, result.error
    expected = "TERMAPY_TRUSTED_PLUGINS_ONLY is set: no plugin folder is read."
    assert capsys.readouterr().out.strip() == expected


def test_plugin_reload_refuses_an_argument(cli):
    """/plugin.reload takes no argument: one is a usage error."""
    # Act
    result = cli.repl.dispatch_full("/plugin.reload now")

    # Assert
    assert not result.success
    assert result.error == format_usage("/", "plugin.reload", cli.repl.commands["plugin.reload"])


def test_plugin_reload_marks_a_changed_file_until_the_next_reload(cli, plugins, capsys):
    """A saved file is CHANGE changed in the next /plugin.reload, though the line's check loaded it, and blank in the one after."""
    # Arrange
    _save(plugins / "ver.py", _VER.format(version="v22"))
    capsys.readouterr()

    # Act
    first = cli.repl.dispatch_full("/plugin.reload")
    printed = capsys.readouterr().out
    second = cli.repl.dispatch_full("/plugin.reload")

    # Assert
    assert [row["change"] for row in first.data] == ["changed"]
    assert [row["change"] for row in second.data] == [""], "nothing changed since the last reload"
    header = next(line.split() for line in printed.splitlines() if "CHANGE" in line)
    assert header == ["KIND", "NAME", "LAYER", "FILE", "COUNT", "CHANGE", "NOTE"]


def test_plugin_reload_lists_a_new_file_and_a_removed_one(cli, plugins):
    """A file added and a file deleted are a new row and a removed row, the removed one with no count."""
    # Arrange
    _save(plugins / "blink.py", _BLINK)
    (plugins / "ver.py").unlink()

    # Act
    result = cli.repl.dispatch_full("/plugin.reload")

    # Assert
    assert result.success, result.error
    actual = [(row["file"], row["layer"], row["change"]) for row in result.data]
    expected = [("plugin/blink.py", "rig", "new"), ("plugin/ver.py", "rig", "removed")]
    assert actual == expected


def test_plugin_reload_colors_each_row_by_what_changed(cli, plugins):
    """A new or changed file's row is green, a removed file's dim and an unchanged file's plain, every cell."""
    # Arrange
    _save(plugins / "blink.py", _BLINK)
    _save(plugins / "rewrite.py", _REWRITE)
    cli.repl.dispatch_full("/plugin.reload")
    _save(plugins / "ver.py", _VER.format(version="v22"))
    _save(plugins / "wink.py", _BLINK.replace('name="blink"', 'name="wink"'))
    (plugins / "rewrite.py").unlink()

    # Act
    result = cli.repl.dispatch_full("/plugin.reload")

    # Assert
    assert result.success, result.error
    actual = {}
    view = load_report.reload_result(result.data).view
    assert view is not None
    for pieces, _ in view.segment_lines(clickable=False):
        text = "".join(piece.text for piece in pieces)
        for row in result.data:
            if row["file"] in text:
                actual[row["file"]] = {piece.style for piece in pieces if piece.text.strip()}
    expected = {
        "plugin/blink.py": {""},
        "plugin/ver.py": {"green"},
        "plugin/wink.py": {"green"},
        "plugin/rewrite.py": {"dim"},
    }
    assert actual == expected
