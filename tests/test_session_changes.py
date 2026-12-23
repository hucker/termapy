"""What a session changed from its config file, and saving it (registry ``session-changes-one-diff``).

``config.session_changes`` is the one answer, through
``TerminalHost.session_changes``; the setting buttons' ``*`` and the config
editor's prompt read it, and ``TerminalHost.save_session_changes`` writes
it.  Driven on the connected DEMO rig (``cli``), which starts with
``--no-color``, a launch overlay, over a config whose ``color`` is on.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from termapy.defaults import default_cfg

pytestmark = pytest.mark.rule("session-changes-one-diff")


def _paths(cli) -> list[str]:
    """The paths of what the session changed, in order."""
    return [change.path for change in cli.session_changes()]


def test_a_fresh_load_has_no_changes(cli):
    """Right after a load nothing differs, the launch's --no-color included."""
    assert cli.session_changes() == [], "a load is where counting starts"


def test_each_kind_of_setter_is_a_change(cli):
    """A config setter, a port setter and a flag setter each count, in CFG_KEYS order, with both values."""
    # Arrange
    for line in ("/term.timestamps on", "/port.baud_rate 9600", "/term.echo on"):
        assert cli.repl.dispatch_full(line).success, line

    # Act
    actual = [(change.path, change.saved, change.session) for change in cli.session_changes()]

    # Assert
    expected = [
        ("serial.baud_rate", 115200, 9600),
        ("echo", False, True),
        ("timestamps", False, True),
    ]
    assert actual == expected, "echo is read from its flag; its config value stays as loaded"


def test_a_change_undone_is_no_change(cli):
    """On then off again, twice over, leaves nothing to save."""
    seen = []
    for _ in range(2):
        cli.repl.dispatch_full("/term.timestamps on")
        cli.repl.dispatch_full("/term.timestamps off")
        seen.append(_paths(cli))
    assert seen == [[], []], "back where the file is, nothing differs"


@pytest.mark.rule("CFG-SAVE")
def test_a_launch_overlay_is_never_a_change(cli):
    """--no-color seeded color off over the file's on: color on, or off again, is no change."""
    seen = []
    for line in ("/term.color on", "/term.color off"):
        cli.repl.dispatch_full(line)
        seen.append(_paths(cli))
    assert seen == [[], []], "on is the file's value and off is the launch's"


@pytest.mark.rule("CFG-SAVE")
def test_a_save_writes_the_changes_over_the_file_as_written(cli):
    """Save puts the session's values in and leaves the rest as the file has it, a $(env.X) template included."""
    # Arrange
    path = Path(cli.config_path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["title"] = "$(env.PATH)"
    path.write_text(json.dumps(raw), encoding="utf-8")
    for line in ("/term.timestamps on", "/term.echo on"):
        cli.repl.dispatch_full(line)

    # Act
    saved = cli.save_session_changes()

    # Assert
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert [change.path for change in saved] == ["echo", "timestamps"], "what was written"
    actual = (on_disk["echo"], on_disk["timestamps"], on_disk["title"])
    assert actual == (True, True, "$(env.PATH)"), "the changes in, the template kept"
    assert cli.cfg["echo"] is True, "a flag key's config value is brought up to its flag"


@pytest.mark.rule("CFG-SAVE")
def test_a_second_save_writes_nothing(cli):
    """Twice in a row: after a save nothing is left, and a second save leaves the file byte for byte."""
    # Arrange
    cli.repl.dispatch_full("/term.eol crlf")
    cli.save_session_changes()
    before = Path(cli.config_path).read_bytes()

    # Act
    second = cli.save_session_changes()

    # Assert
    actual = (second, cli.session_changes(), Path(cli.config_path).read_bytes())
    assert actual == ([], [], before), "the save made the file the new starting point"


def test_a_load_ends_the_changes(cli):
    """A load of the same config starts counting again from its file."""
    # Arrange
    cli.repl.dispatch_full("/term.timestamps on")

    # Act
    result = cli._switch_to_cfg_path(cli.config_path)

    # Assert
    assert result.success, result.error
    assert cli.session_changes() == [], "a load ends where a fresh start would"


@pytest.mark.rule("scratch-config-port-is-name")
def test_a_scratch_sessions_port_is_never_a_change(tmp_path):
    """In a scratch session the port is the config's name: a port set for the session is not offered for saving, another setting is."""

    from termapy.cli import CLITerminal

    # Arrange
    default_serial = default_cfg()["serial"]
    assert isinstance(default_serial, dict), "DEFAULT_CFG['serial'] is a dict"
    cfg = {**default_cfg(), "serial": {**default_serial, "port": "DEMO"}}
    config_path = tmp_path / "scratch-DEMO" / "scratch-DEMO.cfg"
    config_path.parent.mkdir()
    config_path.write_text(json.dumps(cfg))
    terminal = CLITerminal(cfg, str(config_path), no_color=True, term_width=120)
    terminal.repl.global_root = tmp_path

    # Act
    for line in ("/cfg port COM9", "/term.timestamps on"):
        assert terminal.repl.dispatch_full(line).success, line

    # Assert
    assert _paths(terminal) == ["timestamps"], "the port is the name; timestamps is a change"


@pytest.mark.rule("on-connect-is-the-config")
def test_what_the_configs_own_commands_set_is_no_change(cli):
    """A setter an on-connect command runs, a config key, a port setting or a flag, is the config's: nothing is unsaved."""
    # Act
    with cli._config_owns_its_changes():
        for line in ("/term.timestamps on", "/port.baud_rate 9600", "/term.echo on"):
            assert cli.repl.dispatch_full(line).success, line

    # Assert
    assert cli.session_changes() == [], "the config's own commands moved the baseline with them"


@pytest.mark.rule("on-connect-is-the-config")
def test_a_change_before_or_after_the_on_connect_run_still_counts(cli):
    """Only what the run moved is folded: a setting changed before it and one changed after it are both unsaved."""
    # Arrange -- a flag the CLI has (/term.line_no is the TUI's alone)
    assert cli.repl.dispatch_full("/term.echo on").success

    # Act
    with cli._config_owns_its_changes():
        cli.repl.dispatch_full("/term.timestamps on")
    cli.repl.dispatch_full("/term.hex on")

    # Assert
    assert sorted(_paths(cli)) == ["echo", "hex"], "the user's two changes, not the config's one"


@pytest.mark.rule("on-connect-is-the-config")
def test_two_on_connect_runs_in_a_row_leave_nothing_unsaved(cli):
    """A reconnect runs the commands again: twice over, each run is folded and nothing is unsaved."""
    seen = []
    for _ in range(2):
        with cli._config_owns_its_changes():
            cli.repl.dispatch_full("/term.timestamps on")
            cli.repl.dispatch_full("/term.echo on")
        seen.append(_paths(cli))
    assert seen == [[], []], "the second run moves nothing and folds nothing"


@pytest.mark.rule("cfg-save-one-way")
@pytest.mark.rule("CFG-SAVE")
def test_cfg_save_writes_what_the_session_changed(cli):
    """/cfg.save writes a config key and a flag key, answers how many with their values, and counting starts again."""
    # Arrange
    cli.repl.dispatch_full("/term.timestamps on")
    cli.repl.dispatch_full("/term.echo on")

    # Act
    result = cli.repl.dispatch_full("/cfg.save")

    # Assert
    on_disk = json.loads(Path(cli.config_path).read_text(encoding="utf-8"))
    assert (result.success, result.value) == (True, 2), result.error
    assert result.data == [
        {"key": "echo", "value": True},
        {"key": "timestamps", "value": True},
    ], "each saved key with its value, in CFG_KEYS order"
    assert (on_disk["echo"], on_disk["timestamps"]) == (True, True), "both reached the file"
    assert cli.session_changes() == [], "the file and the session agree again"


@pytest.mark.rule("cfg-save-one-way")
def test_a_saves_answer_names_the_file_then_each_setting_and_value(cli, capsys):
    """A save answers with the config's path, then each key = value as /cfg answers it, never bare key names."""
    # Arrange
    cli.repl.dispatch_full("/cfg title bench")
    cli.repl.dispatch_full("/term.timestamps on")
    capsys.readouterr()

    # Act
    cli.repl.dispatch_full("/cfg.save")

    # Assert
    expected = f"Saved to {cli.config_path}: title = bench, timestamps = on"
    assert expected in capsys.readouterr().out


@pytest.fixture
def scratch(tmp_path):
    """A CLI session on scratch-DEMO, as ``termapy DEMO`` makes one, not connected."""
    from cfg_on_disk import write_config

    from termapy.cli import CLITerminal

    cfg, path = write_config(tmp_path, "scratch-DEMO", auto_connect=False)
    terminal = CLITerminal(cfg, str(path), no_color=True, term_width=120)
    terminal.repl.global_root = tmp_path
    yield terminal
    terminal.engine.disconnect()


@pytest.mark.rule("cfg-save-one-way")
def test_a_named_save_keeps_the_settings_under_the_name(scratch, tmp_path):
    """/cfg.save bench saves, then renames scratch-DEMO to bench; a later save lands in bench."""
    # Arrange
    bench = tmp_path / "bench" / "bench.cfg"
    scratch.repl.dispatch_full("/term.timestamps on")

    # Act -- name it at the save, then change and save again
    named = scratch.repl.dispatch_full("/cfg.save bench")
    scratch.repl.dispatch_full("/term.echo on")
    again = scratch.repl.dispatch_full("/cfg.save")

    # Assert
    on_disk = json.loads(bench.read_text(encoding="utf-8"))
    assert (named.success, named.value) == (True, 1), named.error
    assert (again.success, again.value) == (True, 1), again.error
    assert scratch.config_path == str(bench), "the session is on the named config"
    assert not (tmp_path / "scratch-DEMO").exists(), "the scratch config moved, not copied"
    assert (on_disk["timestamps"], on_disk["echo"]) == (True, True), "both saves reached bench"
    assert scratch.session_changes() == [], "the file and the session agree"


@pytest.mark.rule("cfg-save-one-way")
def test_a_named_save_with_nothing_changed_still_names_it(scratch, tmp_path, capsys):
    """With nothing to save, /cfg.save bench says so and still renames the scratch config."""
    # Act
    result = scratch.repl.dispatch_full("/cfg.save bench")

    # Assert
    out = capsys.readouterr().out
    assert (result.success, result.value) == (True, 0), result.error
    assert "Nothing to save." in out and "Renamed config: scratch-DEMO -> bench" in out, out
    assert scratch.config_path == str(tmp_path / "bench" / "bench.cfg")


@pytest.mark.rule("cfg-save-one-way")
def test_a_project_config_is_not_named_at_save(cli):
    """A name on a project config fails before anything is saved, pointing at /cfg.rename."""
    # Arrange
    cli.repl.dispatch_full("/term.timestamps on")

    # Act
    result = cli.repl.dispatch_full("/cfg.save bench")

    # Assert
    on_disk = json.loads(Path(cli.config_path).read_text(encoding="utf-8"))
    assert (result.success, result.error) == (
        False,
        "rig is not a scratch config; /cfg.rename rig bench renames it",
    )
    assert on_disk["timestamps"] is False, "nothing was saved"
    assert _paths(cli) == ["timestamps"], "the change is still the session's"


@pytest.mark.rule("cfg-save-one-way")
def test_naming_needs_manage_files(scratch):
    """Where renaming files is withheld (MCP), a named save fails before anything is saved."""
    # Arrange
    from dataclasses import replace

    scratch.repl.ctx.capabilities = replace(scratch.repl.ctx.capabilities, manage_files=False)
    scratch.repl.dispatch_full("/term.timestamps on")

    # Act
    result = scratch.repl.dispatch_full("/cfg.save bench")

    # Assert
    assert result.success is False
    assert "manage_files" in result.error, result.error
    assert _paths(scratch) == ["timestamps"], "nothing was saved"


@pytest.mark.rule("leave-asks-unsaved")
def test_a_scratch_sessions_question_offers_a_name(scratch, capsys):
    """In a scratch session the CLI's leave question says /cfg.save <name> names the config too."""
    # Arrange -- the session started with -y
    scratch._assume_yes = True
    scratch.repl.dispatch_full("/term.timestamps on")
    capsys.readouterr()

    # Act
    scratch._switch_to_cfg_path(scratch.config_path)

    # Assert
    expected = (
        "Load without saving timestamps? "
        "(/cfg.save keeps them, /cfg.save <name> names this config too) [y/N] y (--yes)"
    )
    assert expected in capsys.readouterr().out


@pytest.mark.rule("cfg-save-one-way")
def test_cfg_save_twice_in_a_row_writes_once(cli, capsys):
    """The second save in a row finds nothing: it answers 0 and says so."""
    # Arrange
    cli.repl.dispatch_full("/term.timestamps on")
    first = cli.repl.dispatch_full("/cfg.save")
    capsys.readouterr()

    # Act
    second = cli.repl.dispatch_full("/cfg.save")

    # Assert
    assert (first.value, second.value) == (1, 0), "the first saved one setting, the second none"
    assert "Nothing to save." in capsys.readouterr().out


@pytest.mark.rule("leave-asks-unsaved")
@pytest.mark.rule("CFG-ASK")
def test_a_cli_load_asks_before_dropping_unsaved_settings(cli, capsys):
    """/cfg.load with a setting unsaved asks first; under --yes the answer is yes and the load goes on."""
    # Arrange -- the session started with -y
    cli._assume_yes = True
    cli.repl.dispatch_full("/term.timestamps on")
    capsys.readouterr()

    # Act
    result = cli._switch_to_cfg_path(cli.config_path)

    # Assert
    out = capsys.readouterr().out
    assert result.success, result.error
    assert "Load without saving timestamps? (/cfg.save keeps them) [y/N] y (--yes)" in out, out
    assert cli.session_changes() == [], "the load dropped the change, as answered"


@pytest.mark.rule("leave-asks-unsaved")
@pytest.mark.rule("CFG-ASK")
def test_a_cli_exit_asks_only_where_someone_can_answer(cli, capsys):
    """/exit with a setting unsaved leaves without a word with no one to answer, and asks when -y can."""
    # Arrange
    cli.repl.dispatch_full("/term.timestamps on")
    capsys.readouterr()

    # Act -- a pipe first (the rig's stdin), then the same session under -y
    cli.repl.dispatch_full("/exit")
    piped = (capsys.readouterr().out, cli._exit_requested)
    cli._exit_requested = False
    cli._assume_yes = True
    cli.repl.dispatch_full("/exit")
    asked = (capsys.readouterr().out, cli._exit_requested)

    # Assert
    assert "without saving" not in piped[0] and piped[1], "no one to ask: it leaves"
    assert "Exit without saving timestamps?" in asked[0] and asked[1], "asked, then left on yes"


def _piped_session(cfg_root: Path, flags: list[str], lines: list[str]):
    """A CLI session on the demo device, ``flags`` on its command line, ``lines`` typed through a pipe."""
    import subprocess
    import sys

    argv = ["termapy", "--cli", "--demo", "--no-color", "--cfg-dir", str(cfg_root), *flags]
    return subprocess.run(
        [
            sys.executable,
            "-c",
            f"import sys; sys.argv = {argv!r}; from termapy.entry import main; main()",
        ],
        input="".join(f"{line}\n" for line in lines),
        capture_output=True,
        text=True,
        timeout=30,
    )


_UNSAVED = "Exit without saving timestamps? (/cfg.save keeps them) [y/N]"


@pytest.mark.rule("leave-asks-unsaved")
@pytest.mark.rule("CFG-ASK")
def test_quit_asks_and_yes_leaves(tmp_path):
    """/quit with a setting unsaved asks as /exit does; -y answers yes and the session ends."""
    # Act
    result = _piped_session(tmp_path, ["--yes"], ["/term.timestamps on", "/quit", "/print never"])

    # Assert
    assert "Exit without saving" in result.stdout, result.stdout
    assert "keeps them) [y/N] y (--yes)" in result.stdout, "answered by -y"
    assert "never" not in result.stdout, "the session left at /quit"


@pytest.mark.rule("leave-asks-unsaved")
@pytest.mark.rule("CFG-ASK")
def test_quit_asks_and_no_keeps_the_session(tmp_path):
    """--no answers /quit's question no: the session goes on, and the end of the input then leaves without asking again."""
    # Act
    result = _piped_session(
        tmp_path, ["--no"], ["/term.timestamps on", "/quit", "/print still-here"]
    )

    # Assert
    assert result.stdout.count("Exit without saving") == 1, result.stdout
    assert "keeps them) [y/N] n (--no)" in result.stdout, "answered by --no"
    assert "still-here" in result.stdout, "the no kept the session"
    assert result.returncode == 0, result.stderr


@pytest.mark.rule("leave-asks-unsaved")
def test_with_no_one_to_answer_quit_leaves_without_asking(tmp_path):
    """Piped with neither -y nor --no, no one can keep the session: /quit leaves without a question."""
    # Act
    result = _piped_session(tmp_path, [], ["/term.timestamps on", "/quit", "/print never"])

    # Assert
    assert "without saving" not in result.stdout, result.stdout
    assert "never" not in result.stdout, "the session left at /quit"


@pytest.mark.rule("leave-asks-unsaved")
@pytest.mark.parametrize(
    ("at_a_terminal", "key", "asked"),
    [
        (False, KeyboardInterrupt, True),
        (True, EOFError, True),
        (False, EOFError, False),
    ],
    ids=["ctrl-c", "ctrl-d at a terminal", "end of piped input"],
)
def test_ctrl_c_and_ctrl_d_ask_where_a_key_was_pressed(cli, capsys, at_a_terminal, key, asked):
    """Ctrl+C and Ctrl+D at a terminal ask as /exit does, answered here by -y; the end of piped input leaves without asking."""
    # Arrange -- the keys cannot travel down a pipe, so input() presses them once
    from unittest.mock import patch

    cli.can_ask, cli._assume_yes = at_a_terminal, True
    cli.repl.dispatch_full("/term.timestamps on")
    capsys.readouterr()
    presses: list[str] = []

    def prompt(text: str) -> str:
        presses.append(text)
        if len(presses) > 1:  # it should have left at the first; end the loop as a stop does
            cli._exit_requested = True
            raise EOFError
        raise key()

    # Act
    with patch("builtins.input", side_effect=prompt):
        cli._run_interactive()

    # Assert
    out = capsys.readouterr().out
    assert (f"{_UNSAVED} y (--yes)" in out) is asked, out
    assert len(presses) == 1, "it left at the first key"


@pytest.mark.rule("CFG-SAVE")
@pytest.mark.xfail(
    strict=True,
    reason="CFG-SAVE is not met yet: the CLI loop turns echo off for itself, and /cfg.save "
    "writes that as the user's change (found 2026-12-23)",
)
def test_a_save_from_the_cli_keeps_the_files_echo(tmp_path):
    """/cfg.save with nothing changed leaves echo as the file has it, though the CLI turns its own echo off."""
    # Act
    result = _piped_session(tmp_path, [], ["/cfg.save"])

    # Assert
    saved = json.loads((tmp_path / "demo" / "demo.cfg").read_text(encoding="utf-8"))
    assert result.returncode == 0, result.stderr
    assert saved["echo"] is True, f"the demo config's echo stays on: {result.stdout}"
