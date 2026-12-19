"""Unit tests for CLITerminal - hooks, helpers, output, and dispatch."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest
from person_capabilities import person_capabilities

from termapy.cli import CLITerminal
from termapy.cli_modes import PortsArgs, WatchPortsArgs
from termapy.cli_prompt import PlainFileHistory
from termapy.defaults import default_cfg
from termapy.folders import RUN
from termapy.migration import CURRENT_CONFIG_VERSION, VERSION_KEY
from termapy.plugins import CapabilitySet, CmdResult, Command
from termapy.plugins.capabilities import STATE_MESSAGES, environment_capabilities

pytestmark = pytest.mark.slow  # subprocess-spawning + CLITerminal end-to-end


# -- Fixtures ----------------------------------------------------------------


@pytest.fixture
def cli(tmp_path):
    """Create a CLITerminal wired to the DEMO simulator.

    Uses a real SerialEngine with port="DEMO" so FakeSerial stands in
    for real hardware.  Tests that need a disconnected state can set
    ``cli.engine._is_connected = False`` (or call ``cli._disconnect()``).
    Tests that need a connected state can call ``cli._connect()``.
    """
    # Serial keys (port, baud_rate) live nested under cfg["serial"]
    # post-v22; the merge into DEFAULT_CFG must target the sub-dict
    # explicitly or those keys get silently created at the top level
    # where pyserial / open_serial won't find them.
    default_serial = default_cfg()["serial"]
    assert isinstance(default_serial, dict), "DEFAULT_CFG['serial'] is a dict"
    cfg = {
        **default_cfg(),
        "serial": {**default_serial, "port": "DEMO", "baud_rate": 115200},
        "eol": "\r",
    }
    config_path = tmp_path / "test_cfg" / "test.cfg"
    config_path.parent.mkdir()
    config_path.write_text(json.dumps(cfg))

    terminal = CLITerminal(cfg, str(config_path), no_color=True, term_width=80)
    # Started as run() starts it, so the session variables are registered;
    # a temp global root keeps the checkout's termapy_cfg/plugin/ out.
    terminal.repl.global_root = tmp_path
    terminal._fire_app_start()
    # After the start: its config load prunes empty data folders, and the
    # tests write into these.
    for sub in ("plugin", "ss", "run", "proto", "cap", "prof"):
        (config_path.parent / sub).mkdir(exist_ok=True)
    return terminal


def _grant_gui_apps(cli):
    """Grant the gui_apps capability on the CLI context.

    /run.profile.show and .explore are gated on gui_apps in two places:
    the command's ``needs`` (read from ctx.capabilities by the dispatcher)
    and ``ctx.fs.open_file`` (read from the handle's snapshot).  CapabilitySet
    is frozen, so union a fresh set and re-snapshot it into every handle, as
    the hosts do.  Lets these tests exercise the open behavior on a headless
    host (CI has no DISPLAY).
    """
    # A CLI with a desktop has both: its system editor is its file editor.
    cli.ctx.capabilities = cli.ctx.capabilities.union(
        CapabilitySet(gui_apps=True, file_editor=True)
    )


@pytest.mark.rule("web-is-an-environment")
def test_the_cli_publishes_its_row(cli):
    """The CLI's ctx.capabilities is the CLI row of the one table, so the gate and /help agree."""
    assert cli.ctx.capabilities == environment_capabilities("CLI"), "one owner"
    assert cli.ctx.environment == "CLI", "the column /help marks current"


# -- Output methods ----------------------------------------------------------


class TestOutput:
    def test_write_plain(self, cli, capsys):
        """Plain write output lands on stdout with the text intact."""
        # Act
        cli.write("hello world")

        # Assert
        actual = capsys.readouterr().out
        assert "hello world" in actual, "text appears in stdout"

    def test_write_with_color(self, cli, capsys):
        """A color argument styles the line but never drops its text."""
        # Act
        cli.write("error msg", "red")

        # Assert
        actual = capsys.readouterr().out
        assert "error msg" in actual, "text appears even with color arg"

    def test_status_indented(self, cli, capsys):
        """Status lines reach stdout, the same channel as plain output."""
        # Act
        cli.status("info line")

        # Assert
        actual = capsys.readouterr().out
        assert "info line" in actual, "status text appears"

    def test_status_with_color(self, cli, capsys):
        """A colored status line still carries its text through to stdout."""
        # Act
        cli.status("warning", "yellow")

        # Assert
        actual = capsys.readouterr().out
        assert "warning" in actual, "colored status appears"

    def test_raw_output(self, cli, capsys):
        """Raw output bypasses Rich and reaches stdout verbatim."""
        # Act
        cli._raw("raw text")

        # Assert
        actual = capsys.readouterr().out
        assert "raw text" in actual, "raw text bypasses Rich"

    def test_err_output(self, cli, capsys):
        """Error text goes to stderr, not stdout, so pipes stay clean."""
        # Act
        cli._err("error text")

        # Assert
        actual = capsys.readouterr().err
        assert "error text" in actual, "error goes to stderr"


# -- /delay: one builtin, the CLI only draws its bar -----------------------


class TestDelay:
    @pytest.mark.rule("plugin-never-clears-stop")
    def test_inside_a_paste_delay_leaves_the_stop_to_the_paste(self, cli):
        """An Escape during a paste ends a pasted /delay at once and stays set, so the paste ends too."""
        # Arrange -- a paste is sending lines, and Escape has asked for a stop
        stop = cli.repl._script_stop
        cli.repl.pasting = True
        stop.set()
        try:
            # Act
            cli.repl.dispatch_full("/delay 500ms")

            # Assert
            assert stop.is_set(), "the paste still sees the stop and ends"
        finally:
            cli.repl.pasting = False
            stop.clear()

    def test_short_delay(self, cli, capsys):
        """A valid duration like 10ms waits, reports success with the seconds, and says it is done."""
        # Act
        result = cli.repl.dispatch_full("/delay 10ms")

        # Assert
        assert (result.success, result.value) == (True, 0.01), "short delay completes ok"
        assert "Delay 10ms done." in capsys.readouterr().out

    def test_msg_prints_first_and_takes_the_rest_of_the_line(self, cli, capsys):
        """msg= is printed before the wait, verbatim to the end of the line, and the done line names the duration."""
        # Arrange
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/delay 10ms msg=Waiting for reboot: copy=3 files...")

        # Assert
        assert result.success, result.error
        lines = [line.strip() for line in capsys.readouterr().out.splitlines() if line.strip()]
        first = lines.index("Waiting for reboot: copy=3 files...")
        assert lines[first + 1] == "Delay 10ms done.", "the message comes first, the duration after"

    @pytest.mark.parametrize("line", ["/delay 10ms msg=", "/delay.silent 10ms msg=Waiting"])
    def test_no_msg_line_when_empty_or_silent(self, cli, capsys, line):
        """An empty msg= prints no line, and .silent prints nothing at all."""
        capsys.readouterr()
        assert cli.repl.dispatch_full(line).success
        out = capsys.readouterr().out
        assert "Waiting" not in out
        assert not any(line.strip() == "" for line in out.splitlines()), "no blank message line"

    def test_invalid_duration(self, cli):
        """An unparseable duration fails through the duration reader instead of sleeping a default."""
        # Act
        result = cli.repl.dispatch_full("/delay xyz")

        # Assert
        assert not result.success, "invalid duration fails"
        assert "invalid duration: 'xyz'" in result.error

    def test_silent_waits_without_output(self, cli, capsys):
        """/delay.silent is the universal level suffix: it waits and prints nothing."""
        # Arrange
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/delay.silent 10ms")

        # Assert
        assert result.success, "silent delay completes ok"
        assert "Delay" not in capsys.readouterr().out, "no done line at silent"

    def test_silent_still_refuses_a_bad_duration(self, cli):
        """The silent variant still fails on a bad duration; silent is not lenient."""
        # Act
        result = cli.repl.dispatch_full("/delay.silent bad")

        # Assert
        assert not result.success, "invalid duration fails"


# -- /term.color (portable device-color toggle) -----------------------------


class TestTermColor:
    """/term.color is now a portable builtin backed by flags['color']."""

    def test_color_on(self, cli):
        """The on token sets flags[color] from off."""
        # Arrange
        cli.repl.ctx.ns("flags")["color"] = False

        # Act
        result = cli.repl.dispatch("term.color on")

        # Assert
        assert result.success, "command succeeds"
        assert cli.repl.ctx.ns("flags")["color"] is True, "color enabled"

    def test_color_off(self, cli):
        """The off token clears flags[color] from on."""
        # Arrange
        cli.repl.ctx.ns("flags")["color"] = True

        # Act
        result = cli.repl.dispatch("term.color off")

        # Assert
        assert result.success, "command succeeds"
        assert cli.repl.ctx.ns("flags")["color"] is False, "color disabled"

    @pytest.mark.rule("color-off-is-all-color")
    def test_the_console_follows_the_flag(self, cli):
        """The CLI console goes plain when color is off and colored when on, at the next print."""
        # Arrange -- the fixture starts under --no-color
        assert cli.console.no_color is True, "starts plain under --no-color"

        # Act / Assert -- on: a print finds the console colored again
        cli.repl.dispatch("term.color on")
        cli.write("colored")
        assert cli.console.no_color is False, "on re-enables the console's color"

        # Act / Assert -- off: the next print is plain
        cli.repl.dispatch("term.color off")
        cli.status("plain")
        assert cli.console.no_color is True, "off makes every print plain, as --no-color does"

    def test_color_bare_queries(self, cli):
        """A bare /term.color only queries; it must not flip the setting."""
        # Arrange
        cli.repl.ctx.ns("flags")["color"] = True

        # Act -- bare invocation QUERIES; it must NOT mutate
        cli.repl.dispatch("term.color")

        # Assert
        assert cli.repl.ctx.ns("flags")["color"] is True, "bare query leaves state"

    def test_color_toggle_verb(self, cli):
        """Only the explicit toggle verb flips the current color state."""
        # Arrange
        cli.repl.ctx.ns("flags")["color"] = True

        # Act
        cli.repl.dispatch("term.color toggle")

        # Assert
        assert cli.repl.ctx.ns("flags")["color"] is False, "toggle verb flips"

    def test_color_invalid_arg_errors(self, cli):
        """An unknown token errors with the standard message and leaves state alone."""
        # Arrange
        cli.repl.ctx.ns("flags")["color"] = True

        # Act
        result = cli.repl.dispatch("term.color 2")

        # Assert -- invalid arg errors, never a silent flip
        assert result.success is False, "invalid arg fails"
        assert (
            result.error == "Invalid value: 2 (use on/off/true/false/yes/no/1/0/y/n/t/f or toggle)"
        ), "clear msg"
        assert cli.repl.ctx.ns("flags")["color"] is True, "state unchanged"


class TestTermHex:
    """/term.hex reaches the CLI's display; it used to be honored by the TUI alone."""

    @pytest.mark.rule("hex-view-wire-bytes")
    def test_the_cli_prints_a_reply_as_its_bytes(self, cli, capsys):
        """With /term.hex on, the CLI prints the DEMO reply as its wire bytes while expect still sees the line."""
        # Arrange
        cli._connect()
        cli.repl.dispatch("term.hex on")
        capsys.readouterr()  # drop the connect output

        # Act -- DEMO answers AT with OK CR LF; the row prints before the
        # line reaches the watcher, so the match means the row is out
        cli.ctx.serial.send("AT")
        matched = cli.repl.wait_for_match(lambda line: line == "OK", timeout=2.0)
        cli._disconnect()
        printed = capsys.readouterr().out.splitlines()

        # Assert
        assert matched == "OK", "the decoded line reaches the expect watcher"
        assert "4F 4B 0D 0A" in printed, f"the CLI ignored /term.hex, printed {printed!r}"
        assert "OK" not in printed, "the decoded line is not printed as well"


# -- /term.raw --------------------------------------------------------------------


class TestRaw:
    @pytest.mark.rule("state-answered-by-gate")
    @pytest.mark.parametrize(
        "route",
        [
            pytest.param(lambda cli: cli._dispatch("/term.raw hello"), id="typed"),
            pytest.param(lambda cli: cli.repl.dispatch("term.raw hello"), id="dispatched"),
        ],
    )
    def test_raw_not_connected(self, cli, route):
        """/term.raw with no open port is the gate's answer by either route, typed text included."""
        # Arrange -- fixture is disconnected by default.
        # Act
        result = route(cli)

        # Assert
        assert not result.success, "fails when disconnected"
        assert result.error == STATE_MESSAGES["serial_connected"], (
            "the gate answered; a typed /term.raw past it would reach the write and say 'Send error: ...'"
        )

    def test_raw_no_args(self, cli):
        """/term.raw with no payload renders the usage line instead of sending."""
        # Arrange -- connect to DEMO so the "no args" branch is reached.
        cli._connect()

        # Act
        result = cli._dispatch("/term.raw")

        # Assert
        assert not result.success, "a bare /term.raw is a usage error"
        assert "Usage:" in result.error, "the dispatcher renders the declaration"

    @pytest.mark.parametrize(
        "route",
        [
            pytest.param(lambda cli: cli._dispatch("/term.raw AT"), id="typed"),
            pytest.param(lambda cli: cli.repl.dispatch("term.raw AT"), id="dispatched"),
        ],
    )
    def test_raw_sends_data(self, cli, route):
        """/term.raw writes the payload byte-for-byte with no line ending, by either route."""
        # Arrange -- real connect to DEMO.  FakeSerial records bytes
        # in ``_input_buf`` until it sees a line ending, so with none
        # sent the bytes sit there where we can verify them.
        cli._connect()

        # Act
        result = route(cli)

        # Assert
        assert result.success, "command succeeds"
        actual = bytes(cli.engine.port_obj._input_buf)
        assert actual == b"AT", f"bytes sent verbatim, got {actual!r}"


# -- Hook: run ---------------------------------------------------------------


class TestHookRun:
    @pytest.mark.rule("bare-declared")
    @pytest.mark.parametrize("command", ["run", "proto", "cfg"])
    def test_bare_picker_command_lists_without_a_picker(self, cli, command, tmp_path, monkeypatch):
        """With no picker in the CLI, bare /run, /proto and /cfg run their .list, the picker's contents."""
        # Arrange -- a script, a protocol file, and a config root of our own:
        # /cfg.list reads the config root, which must not be the checkout's.
        parent = Path(cli.config_path).parent
        (parent / "run" / "boot.run").write_text("/print hi\n", encoding="utf-8")
        (parent / "proto" / "probe.pro").write_text("", encoding="utf-8")
        cfg_root = tmp_path / "cfg_root"
        (cfg_root / "bench").mkdir(parents=True)
        (cfg_root / "bench" / "bench.cfg").write_text("{}", encoding="utf-8")
        monkeypatch.setenv("TERMAPY_CFG_DIR", str(cfg_root))

        # Act
        bare = cli.repl.dispatch(command)
        listed = cli.repl.dispatch(f"{command}.list")

        # Assert
        assert bare.success, f"bare /{command}: {bare.error}"
        assert bare.value == listed.value, f"bare /{command} is /{command}.list"
        assert bare.value, f"/{command}.list found something to list"

    def test_run_list_enumerates_scripts(self, cli, capsys):
        """/run.list shows every .run file in the config's run/ folder."""
        # Arrange
        run_dir = Path(cli.config_path).parent / "run"
        (run_dir / "test1.run").write_text("/echo hello")
        (run_dir / "test2.run").write_text("/echo world")

        # Act
        cli.repl.dispatch("run.list")

        # Assert
        actual = capsys.readouterr().out
        assert "test1.run" in actual, "first script listed"
        assert "test2.run" in actual, "second script listed"

    def test_run_file_not_found(self, cli):
        """Running a script that does not exist fails instead of silently doing nothing."""
        # Act -- /run <nonexistent> goes through the builtin handler,
        # which delegates to engine.start_script for resolution.
        result = cli.repl.dispatch("run nonexistent.run")

        # Assert
        assert not result.success, "missing script fails"


# -- /edit.cfg in CLI (audit item #3) ---------------------------------------


class TestEditCfgCallableInCli:
    """``/edit.cfg`` is a sub_command of the ``edit`` built-in (see
    ``builtins/commands/edit.py``), the one /edit in every frontend: the
    TUI opens it in its config editor, the CLI in the system editor
    (``ctx.internal.edit_file``).  MCP hides it via ``needs.file_editor``.

    The CLI/MCP parity audit (notes/cli-mcp-parity-audit.md, item 3)
    initially flagged this as a gap; verification showed it already
    works.  These tests pin the behavior so a refactor of the
    ``edit`` builtin cannot silently regress CLI access.
    """

    def test_edit_cfg_registered_in_cli(self, cli):
        """The CLI exposes edit.cfg, gated on file_editor (a desktop, in the CLI)."""
        # Arrange / Act
        plugin = cli.repl.commands.get("edit.cfg")

        # Assert
        assert plugin is not None, "edit.cfg present in CLI plugin set"
        assert plugin.needs.file_editor, (
            "edit.cfg needs file_editor so a CLI without a desktop and MCP correctly gate it"
        )

    def test_edit_cfg_opens_config_file_when_gui_apps_available(self, cli):
        """With gui_apps granted, edit.cfg opens the live config path exactly once."""
        # Arrange -- force the gui_apps gate open and capture the impl
        # call without spawning a real editor.
        cli.ctx.capabilities = person_capabilities(gui_apps=True, file_editor=True)
        opened = []
        cli.ctx.fs._open_file_impl = lambda path: opened.append(path)

        # Act
        result = cli.repl.dispatch("edit.cfg")

        # Assert
        assert result.success, "edit.cfg dispatches cleanly"
        assert len(opened) == 1, "open_file called exactly once"
        assert Path(opened[0]) == Path(cli.config_path), (
            "opens the live config file, not a stale path"
        )

    @pytest.mark.rule("file-name-default-ext")
    def test_edit_needs_the_extension(self, cli):
        """/edit foo bails even when run/foo.run exists; its folders are mixed, so it needs foo.run."""
        # Arrange
        cli.ctx.capabilities = person_capabilities(gui_apps=True, file_editor=True)
        opened = []
        cli.ctx.fs._open_file_impl = lambda path: opened.append(path)
        scripts_dir = cli.ctx.fs.folder(RUN)
        scripts_dir.mkdir(parents=True, exist_ok=True)
        (scripts_dir / "foo.run").write_text("/print hi\n")

        # Act
        bare = cli.repl.dispatch("edit foo")
        named = cli.repl.dispatch("edit foo.run")

        # Assert
        assert bare.success is False, "a bare stem names no folder, so /edit bails"
        assert bare.error == "File not found: foo"
        assert named.success, named.error
        assert [Path(path).name for path in opened] == ["foo.run"], (
            "only the named form opened a file"
        )


# -- /run.profile.* ----------------------------------------------------------


class TestRunProfile:
    """``/run.profile`` and its ``prof/`` folder family, one builtin in every frontend.

    Until 2026-10-16 the TUI and the CLI each registered hooks with a
    hand-written copy of the folder family (review 2026-10-15, D8); the
    folder subcommands are now ``build_folder_subcommands("prof")``.
    """

    def test_list_empty_prof_dir(self, cli, capsys):
        """An empty prof/ folder lists as an empty state, not an error."""
        # Act
        result = cli.repl.dispatch("run.profile.list")

        # Assert
        actual = capsys.readouterr().out
        assert result.success, "empty prof/ is a success, not an error"
        assert "prof/ - empty" in actual, "reports the empty state in the one listing format"

    def test_list_enumerates_csvs(self, cli, capsys):
        """Every profile CSV in prof/ appears in the listing."""
        # Arrange
        prof_dir = cli.repl.prof_dir
        prof_dir.mkdir(exist_ok=True)
        (prof_dir / "first.csv").write_text("")
        (prof_dir / "second.csv").write_text("")

        # Act
        cli.repl.dispatch("run.profile.list")

        # Assert
        actual = capsys.readouterr().out
        assert "first.csv" in actual, "first profile listed"
        assert "second.csv" in actual, "second profile listed"

    def test_dump_empty_prof_dir_says_empty(self, cli, capsys):
        """Dumping with no profiles answers as every folder family does: an empty prof/, not an error."""
        # Act
        result = cli.repl.dispatch("run.profile.dump")

        # Assert
        assert (result.success, result.value) == (True, ""), "nothing to dump is an empty answer"
        assert "prof/ is empty." in capsys.readouterr().out, "and says so"

    @pytest.mark.rule("noop-says-so")
    def test_an_empty_folder_says_so_where_quiet_and_a_redirect_read(self, cli):
        """/run.profile.dump.quiet on an empty prof/ still answers 'prof/ is empty.', on the result channel.

        The line was output, which .quiet hides and a redirect never
        reads (review 2026-11-26, F22).
        """
        # Arrange
        lines: list[str] = []

        # Act
        cli.repl.dispatch_to("/run.profile.dump.quiet", lines.append)

        # Assert
        assert lines == ["prof/ is empty."], "the no-op's one line reaches a quiet caller"

    def test_dump_prints_newest_csv(self, cli, capsys):
        """With no name given, dump prints the newest CSV's contents."""
        # Arrange
        prof_dir = cli.repl.prof_dir
        prof_dir.mkdir(exist_ok=True)
        prof_path = prof_dir / "demo.csv"
        prof_path.write_text("step,dt_ms\n0,1.5\n")

        # Act
        cli.repl.dispatch("run.profile.dump")

        # Assert
        actual = capsys.readouterr().out
        assert "step,dt_ms" in actual, "header line printed"
        assert "0,1.5" in actual, "data line printed"

    @pytest.mark.rule("file-name-default-ext")
    def test_dump_takes_a_name_without_its_extension(self, cli):
        """/run.profile.dump boot finds prof/boot.csv."""
        # Arrange
        prof_dir = cli.repl.prof_dir
        prof_dir.mkdir(exist_ok=True)
        (prof_dir / "boot.csv").write_text("step,dt_ms\n")

        # Act
        result = cli.repl.dispatch("run.profile.dump boot")

        # Assert
        assert (result.success, result.value) == (True, "step,dt_ms\n"), result.error

    def test_cmd_is_one_command_never_split(self, cli):
        """A /run.profile.cmd argument is one command string: an escaped newline in it does not make two lines."""
        # Act
        result = cli.repl.dispatch(r"run.profile.cmd /print one\n/print two")

        # Assert
        assert result.success, result.error
        [timings] = cli.repl.prof_dir.glob("*.csv")
        rows = timings.read_text(encoding="utf-8").splitlines()[1:]
        actual = [row.partition(",")[2] for row in rows]
        assert actual == [r"/print one\n/print two"], "one line ran and was timed"

    def test_dump_named_file_not_found(self, cli):
        """A named profile that is missing fails rather than dumping another."""
        # Act
        result = cli.repl.dispatch("run.profile.dump missing.csv")

        # Assert
        assert not result.success, "named file that doesn't exist fails"

    def test_show_no_profiles_says_empty(self, cli, capsys):
        """Show with nothing in prof/ answers as every folder family does and opens nothing."""
        # Arrange
        _grant_gui_apps(cli)
        opened: list[str] = []
        cli.ctx.fs._open_file_impl = opened.append

        # Act
        result = cli.repl.dispatch("run.profile.show")

        # Assert
        assert (result.success, opened) == (True, []), "an empty prof/ opens nothing"
        assert "prof/ is empty." in capsys.readouterr().out, "and says so"

    def test_show_opens_newest(self, cli):
        """Show opens the newest CSV by mtime, not by name order."""
        # Arrange -- explicitly stagger mtimes via os.utime; Windows
        # NTFS mtime resolution is coarse enough that two write_text()
        # calls in the same tick land on the same timestamp, and the
        # sort by mtime falls back to alphabetical (where 'newer' <
        # 'older'), causing the wrong file to be picked as "newest."
        import os

        prof_dir = cli.repl.prof_dir
        prof_dir.mkdir(exist_ok=True)
        older = prof_dir / "older.csv"
        older.write_text("")
        os.utime(older, (1_000_000.0, 1_000_000.0))
        newest = prof_dir / "newer.csv"
        newest.write_text("")
        os.utime(newest, (2_000_000.0, 2_000_000.0))
        _grant_gui_apps(cli)
        # Record what gets opened through the real ctx.fs.open_file seam:
        # the host wires _open_file_impl to open_with_system; swap in a real
        # recorder so the handler runs end-to-end but nothing launches.  No
        # mock -- opened is a plain list, _open_file_impl is the seam field.
        opened: list[str] = []
        cli.ctx.fs._open_file_impl = opened.append

        # Act
        result = cli.repl.dispatch("run.profile.show")

        # Assert
        actual = Path(result.value)
        expected = newest.resolve()
        assert result.success, "show succeeds when prof/ has files"
        assert actual == expected, f"returns newest .csv path, got {actual}"
        assert opened == [str(newest)], "opened the newest .csv via ctx.fs.open_file"

    def test_explore_opens_prof_dir(self, cli):
        """Explore opens the prof/ folder itself and returns its path."""
        # Arrange
        prof_dir = cli.repl.prof_dir
        _grant_gui_apps(cli)
        opened: list[str] = []
        cli.ctx.fs._open_file_impl = opened.append

        # Act
        result = cli.repl.dispatch("run.profile.explore")

        # Assert
        actual = Path(result.value)
        expected = prof_dir.resolve()
        assert result.success, "explore succeeds"
        assert actual == expected, f"returns prof/ dir path, got {actual}"
        assert [Path(path) for path in opened] == [prof_dir], (
            "opened prof/ folder via ctx.fs.open_file"
        )

    def test_cmd_empty_fails_with_usage(self, cli, capsys):
        """Profiling with no command fails and prints the usage line."""
        # Act
        result = cli.repl.dispatch("run.profile.cmd")

        # Assert
        assert not result.success, "empty arg fails"
        actual = capsys.readouterr().out
        assert "Usage:" in actual, "usage message shown"


# -- Hook: log.clear ---------------------------------------------------------


# -- Connect / Disconnect ---------------------------------------------------


class TestConnect:
    def test_connect_already_connected(self, cli, capsys):
        """A second connect warns instead of reopening the port."""
        # Arrange -- connect once for real, then try again.
        cli._connect()
        capsys.readouterr()  # drain the first-connect banner

        # Act
        cli._connect()

        # Assert
        actual = capsys.readouterr().out
        assert "Already connected" in actual, "warns already connected"

    def test_connect_success(self, cli, capsys):
        """Connecting to DEMO announces it and leaves the engine connected."""
        # Act -- real DEMO connect, no mocks.
        cli._connect()

        # Assert
        actual = capsys.readouterr().out
        assert "Connected" in actual, "reports connection"
        assert cli.engine.is_connected, "engine reports connected state"

    def test_connect_failure(self, cli, capsys):
        """A port that cannot open reports the failure and stays disconnected."""
        # Arrange -- switch the port to DEMO_FAIL, the reserved name
        # open_serial() treats as a simulated open failure.  Exercises
        # the real connect-failure path without needing broken hardware
        # or a mocked open_fn.
        # Port lives at cfg["serial"]["port"] post-v22.
        cli.cfg["serial"]["port"] = "DEMO_FAIL"
        cli.repl._cfg_data["serial"]["port"] = "DEMO_FAIL"

        # Act
        cli._connect()

        # Assert
        actual = capsys.readouterr().out
        assert "Cannot open" in actual, "reports failure"
        assert not cli.engine.is_connected, "engine remains disconnected"

    def test_connect_with_port(self, cli):
        """An explicit port argument is written back into the serial cfg section."""
        # Act -- override with another port name (still DEMO) so the
        # cfg-update branch runs.
        cli._connect(port="DEMO")

        # Assert
        assert cli.cfg["serial"]["port"] == "DEMO", "port updated in config at migrated location"
        assert cli.engine.is_connected, "engine connected after override"

    def test_port_connect_command_reports_failure(self, cli):
        """/port.connect returns a failing result on open failure, not a false ok."""
        # R2607-02: the /port.connect COMMAND must return a failing
        # CmdResult when the port can't open.  It previously returned ok()
        # unconditionally, so scripts and MCP saw a false success.
        # DEMO_FAIL is the reserved simulated-open-failure port.
        # Arrange
        cli.cfg["serial"]["port"] = "DEMO_FAIL"
        cli.repl._cfg_data["serial"]["port"] = "DEMO_FAIL"

        # Act
        result = cli.repl.dispatch("port.connect")

        # Assert
        assert not result.success, "connect must report failure when the port cannot open"
        assert not cli.engine.is_connected, "engine remains disconnected on failure"

    def test_port_connect_command_reports_success(self, cli):
        """/port.connect returns ok and connects when the port opens."""
        # Act -- the happy path still returns ok.
        result = cli.repl.dispatch("port.connect DEMO")

        # Assert
        assert result.success, "connect to DEMO reports success"
        assert cli.engine.is_connected, "engine connected after a successful connect"

    def test_disconnect_not_connected(self, cli, capsys):
        """Disconnecting while closed warns rather than failing silently."""
        # Arrange -- fixture is disconnected by default.
        # Act
        cli._disconnect()

        # Assert
        actual = capsys.readouterr().out
        assert STATE_MESSAGES["serial_connected"] in actual, "warns not connected"

    def test_disconnect_success(self, cli, capsys):
        """Disconnect closes the engine and announces it."""
        # Arrange -- real connect, then real disconnect.
        cli._connect()
        capsys.readouterr()  # drain connect banner

        # Act
        cli._disconnect()

        # Assert
        assert not cli.engine.is_connected, "engine reports disconnected"
        actual = capsys.readouterr().out
        assert "Disconnected" in actual, "reports disconnection"


# -- typed device line -------------------------------------------------------


class TestTypedLine:
    def test_not_connected(self, cli, capsys):
        """A line typed while disconnected warns instead of being dropped silently."""
        # Arrange -- fixture is disconnected by default.
        # Act
        cli._dispatch("AT")

        # Assert
        actual = capsys.readouterr().out
        assert STATE_MESSAGES["serial_connected"] in actual, "warns not connected"

    def test_sends_with_line_ending(self, cli, capsys):
        """Typed lines get the cfg eol appended, proven by DEMO answering OK."""
        # Arrange -- real DEMO connect; DEMO responds to AT<CRLF> with
        # OK<CRLF>.  Seeing "OK" in stdout proves that (a) the bytes
        # were sent, (b) DEMO recognized them as a complete AT command,
        # which means the line ending was applied correctly.
        cli._connect()
        cli.cfg["eol"] = "\r\n"

        # Act
        cli._dispatch("AT")

        # Assert -- reader thread drains DEMO's response into stdout.
        # Poll briefly since the background reader runs on its own
        # thread.
        import time

        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline:
            actual = capsys.readouterr().out
            if "OK" in actual:
                return
            time.sleep(0.02)
        pytest.fail(f"expected OK in stdout, got {actual!r}")


# -- Capture helpers ---------------------------------------------------------


class TestCapture:
    def test_start_capture_already_active(self, cli, tmp_path):
        """A second capture is refused while one is still running."""
        # Arrange -- start a real capture against tmp_path, then try
        # to start a second one.  The second call must be rejected.
        first = tmp_path / "first.txt"
        started = cli._start_capture(path=first, file_mode="w", mode="text", duration=1.0)
        assert started is True, "first capture starts cleanly"

        # Act -- try to start another while the first is still active.
        second = tmp_path / "second.txt"
        actual = cli._start_capture(path=second, file_mode="w", mode="text", duration=1.0)

        # Assert
        assert actual is False, "returns False when already active"
        cli._stop_capture()

    def test_start_capture_success(self, cli, tmp_path):
        """Starting a capture creates the file and marks the engine active."""
        # Arrange
        cap_path = tmp_path / "cap.txt"

        # Act
        actual = cli._start_capture(path=cap_path, file_mode="w", mode="text", duration=1.0)

        # Assert -- real file was created, real engine reports active.
        assert actual is True, "returns True on success"
        assert cli.capture.active, "engine reports active capture"
        assert cap_path.exists(), "capture file created on disk"
        cli._stop_capture()

    def test_stop_capture(self, cli, tmp_path, capsys):
        """Stop flushes the file and prints Capture complete exactly once."""
        # Arrange -- real text capture of three bytes.
        cap_path = tmp_path / "cap.txt"
        cli._start_capture(path=cap_path, file_mode="w", mode="text", duration=1.0)
        cli.capture.feed_text(["abc"])
        capsys.readouterr()  # drain "Capture started" status

        # Act
        cli._stop_capture()

        # Assert -- real engine closed, file has expected contents,
        # user-facing status line announces completion.
        assert not cli.capture.active, "engine reports inactive after stop"
        assert cap_path.read_text() == "abc\n", "captured line written"
        actual = capsys.readouterr().out
        # Exactly once: the message is owned by the CaptureEngine on_complete
        # callback.  _stop_capture used to ALSO print it -> a visible double.
        assert actual.count("Capture complete") == 1, (
            "reports completion exactly once (no double-print)"
        )


# -- apply_port_effects ------------------------------------------------------


class TestApplyPortEffects:
    def test_cfg_update(self, cli):
        """A cfg_update effect lands in the serial cfg section, not the top level."""
        # Arrange
        effects = {"cfg_update": {"baud_rate": 9600}}

        # Act
        cli._apply_port_effects(effects)

        # Assert
        assert cli.repl._cfg_data["serial"]["baud_rate"] == 9600, (
            "config updated at migrated location (cfg['serial']['baud_rate'])"
        )

    def test_empty_effects(self, cli):
        """An empty effects dict is a harmless no-op."""
        # Act / Assert - no exception on empty effects
        cli._apply_port_effects({})


# -- Confirm -----------------------------------------------------------------


class TestConfirm:
    def test_confirm_yes(self, cli):
        """Answering y at the prompt confirms."""
        # Arrange -- someone at a terminal
        cli.can_ask = True

        # Act
        with patch("builtins.input", return_value="y"):
            actual = cli._confirm("Continue?")

        # Assert
        assert actual is True, "y means yes"

    @pytest.mark.rule("ask-at-a-terminal")
    def test_no_answers_no_at_a_terminal_without_asking(self, cli, capsys):
        """Under --no a question is a no even with someone at the terminal, shown as the answer typed, never read from stdin."""
        # Arrange -- someone at a terminal; pytest's stdin refuses a read
        cli.can_ask = True
        cli._assume_no = True

        # Act
        actual = cli._confirm("Continue?")

        # Assert
        assert actual is False, "--no answers no"
        assert "Continue? [y/N] n (--no)" in capsys.readouterr().out, "the answer shown as typed"

    @pytest.mark.rule("ask-at-a-terminal")
    def test_yes_and_no_together_is_a_usage_error(self, capsys):
        """--yes and --no are one answer or the other: both together exit 2 with argparse's reason."""
        # Arrange
        from termapy.entry import build_parser

        # Act
        with pytest.raises(SystemExit) as refused:
            build_parser().parse_intermixed_args(["--yes", "--no", "--ports"])

        # Assert
        assert refused.value.code == 2, "a usage error"
        assert "not allowed with argument -y/--yes" in capsys.readouterr().err

    def test_confirm_no(self, cli):
        """Answering n at the prompt declines."""
        # Arrange -- someone at a terminal
        cli.can_ask = True

        # Act
        with patch("builtins.input", return_value="n"):
            actual = cli._confirm("Continue?")

        # Assert
        assert actual is False, "n means no"

    def test_confirm_empty(self, cli):
        """A bare Enter defaults to no, so destructive actions need a real yes."""
        # Act
        with patch("builtins.input", return_value=""):
            actual = cli._confirm("Continue?")

        # Assert
        assert actual is False, "empty defaults to no"

    def test_confirm_eof(self, cli):
        """EOF on stdin declines instead of raising, so piped input fails closed."""
        # Act
        with patch("builtins.input", side_effect=EOFError):
            actual = cli._confirm("Continue?")

        # Assert
        assert actual is False, "EOF returns False"


# -- History / prompt session ------------------------------------------------


class TestHistory:
    def test_history_path(self, cli):
        """History path is derived from config path."""
        # Act
        actual = cli._history_path()

        # Assert
        assert actual.endswith("test.history"), "history file uses config stem"

    def test_completion_off_keeps_a_prompt_without_the_extras(self, cli):
        """build_session with completion off is still a prompt_toolkit session (history, editing) with no completer or suggestions."""
        from prompt_toolkit.application import create_app_session
        from prompt_toolkit.input import DummyInput
        from prompt_toolkit.output import DummyOutput

        from termapy.cli_prompt import build_session

        # Act -- headless prompt_toolkit, so no terminal is needed
        with create_app_session(input=DummyInput(), output=DummyOutput()):
            on = build_session(cli.repl, cli.prefix, cli._history_path())
            off = build_session(cli.repl, cli.prefix, cli._history_path(), completion=False)

        # Assert
        assert on.completer is not None and on.auto_suggest is not None, "on: the extras"
        assert off.completer is None and off.auto_suggest is None, "off: no extras"
        assert off.history is not None, "off keeps the history: a prompt, never a plain input()"

    def test_build_session_creates_completer(self, cli):
        """Completer class is wired with repl and prefix."""
        from termapy.cli_prompt import _TermapyCompleter

        # Act
        completer = _TermapyCompleter(cli.repl, cli.prefix)

        # Assert
        assert completer._prefix == "/", "prefix wired"
        assert completer._repl is cli.repl, "repl wired"


class TestRunAnswersForItsLines:
    """/run fails when a line of its script failed, a nested script's included (registry run-answers-for-its-lines)."""

    @staticmethod
    def _script(cli, name: str, text: str) -> None:
        """Write ``run/<name>.run`` in the rig's config folder."""
        run = Path(cli.config_path).parent / "run"
        run.mkdir(exist_ok=True)
        (run / f"{name}.run").write_text(f"# Script\n{text}", encoding="utf-8")

    @staticmethod
    def _block_prof(cli) -> None:
        """Put a file where the rig's prof/ folder goes, so /run.profile cannot open its timing file."""
        prof = Path(cli.config_path).parent / "prof"
        shutil.rmtree(prof, ignore_errors=True)
        prof.write_text("in the way", encoding="utf-8")

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_failed_line_fails_the_run_after_the_rest_ran(self, cli, capsys):
        """/run s, whose first line fails, runs the next line and then fails with the count."""
        # Arrange
        self._script(cli, "s", "/nosuchcmd\n/print after\n")

        # Act
        result = cli.repl.dispatch_full("/run s")

        # Assert
        assert (result.success, result.error) == (False, "s.run: 1 line failed")
        assert "after" in capsys.readouterr().out, "the line after the failure ran"

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_nested_scripts_failures_count_toward_the_outer_run(self, cli):
        """A failed line in a nested /run adds to the outer run's count; the nested /run line itself succeeds."""
        # Arrange
        self._script(cli, "inner", "/nosuchcmd\n")
        self._script(cli, "outer", "/nosuchcmd\n/run inner\n/print end\n")

        # Act
        result = cli.repl.dispatch_full("/run outer")

        # Assert
        assert (result.success, result.error) == (False, "outer.run: 2 lines failed")

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_stop_between_lines_fails_the_run(self, cli, capsys):
        """A run that a stop ended between two lines did not finish, though none of its lines failed."""
        # Arrange
        self._script(cli, "s", "/print before\n/stop\n/print after\n")

        # Act
        result = cli.repl.dispatch_full("/run s")

        # Assert
        assert (result.success, result.error) == (False, "s.run did not finish")
        assert "after" not in capsys.readouterr().out, "the line after the stop never ran"

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_ctrl_c_in_a_line_fails_the_run(self, cli, capsys):
        """A Ctrl+C in the middle of a line ends the run as a stop does, and the run did not finish."""

        # Arrange
        def _interrupt(ctx, args: str) -> CmdResult:
            """Raise as a Ctrl+C in the middle of a command does."""
            raise KeyboardInterrupt

        cli.repl.register_hook(Command(name="ctrl_c", help="Raise a Ctrl+C.", handler=_interrupt))
        self._script(cli, "s", "/print before\n/ctrl_c\n/print after\n")

        # Act
        result = cli.repl.dispatch_full("/run s")
        out = capsys.readouterr().out

        # Assert
        assert (result.success, result.error) == (False, "s.run did not finish")
        assert "Script interrupted" in out, out
        assert "after" not in out, "the line after the Ctrl+C never ran"

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_script_error_fails_the_run(self, cli):
        """/run.profile whose timing file cannot be made runs nothing, and the run did not finish."""
        # Arrange -- a file stands where the prof/ folder goes
        self._block_prof(cli)
        self._script(cli, "mark", "/print ran\n")

        # Act
        result = cli.repl.dispatch_full("/run.profile mark")

        # Assert
        assert (result.success, result.error) == (False, "mark.run did not finish")

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_nested_script_that_did_not_finish_fails_its_line(self, cli, capsys):
        """A nested run that ended early with no failed line of its own fails its /run line, which counts once."""
        # Arrange
        self._block_prof(cli)
        self._script(cli, "mark", "/print ran\n")
        self._script(cli, "outer", "/run.profile mark\n/print end\n")

        # Act
        result = cli.repl.dispatch_full("/run outer")
        out = capsys.readouterr().out

        # Assert
        assert (result.success, result.error) == (False, "outer.run: 1 line failed")
        assert "mark.run did not finish" in out, out
        assert "end" in out, "the outer run went on past the failed line"

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_nested_run_that_stopped_after_a_failed_line_counts_it_once(self, cli):
        """The nested /run line succeeds when a line of its own already counted, so one failure is one."""
        # Arrange
        self._script(cli, "inner", "/nosuchcmd\n/stop\n")
        self._script(cli, "outer", "/run inner\n/print end\n")

        # Act
        result = cli.repl.dispatch_full("/run outer")

        # Assert
        assert (result.success, result.error) == (False, "outer.run: 1 line failed")

    @pytest.mark.rule("run-answers-for-its-lines")
    @pytest.mark.parametrize(
        ("body", "expected"),
        [
            ("/print ok\n", (True, 0, True)),
            ("/nosuchcmd\n/nosuchcmd.two\n", (False, 2, True)),
            ("/stop\n/print after\n", (False, 0, False)),
        ],
        ids=["passed", "lines-failed", "ended-early"],
    )
    def test_the_run_answers_its_count_as_data(self, cli, body, expected):
        """/run answers its path as value, and the path, its failed lines and whether it finished as data."""
        # Arrange
        self._script(cli, "s", body)
        path = str((Path(cli.config_path).parent / "run" / "s.run").resolve())

        # Act
        result = cli.repl.dispatch_full("/run s")

        # Assert -- the lines it lists have their own tests (TestRunListsItsLines)
        success, failed, finished = expected
        counts = {key: result.data[key] for key in ("path", "failed", "finished")}
        actual = (result.success, str(result.value), counts)
        assert actual == (success, path, {"path": path, "failed": failed, "finished": finished})

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_captured_nested_run_counts_its_failure_once(self, cli):
        """$(R) <- /run inner --json answers as a plain /run inner line does: its failed line counts once, R holds the count."""
        # Arrange
        self._script(cli, "inner", "/nosuchcmd\n")
        self._script(
            cli,
            "outer",
            "$(R) <- /run inner --json\n/assert R.data.failed == 1 msg=Inner count\n/print end\n",
        )

        # Act
        result = cli.repl.dispatch_full("/run outer")

        # Assert
        assert (result.success, result.error) == (False, "outer.run: 1 line failed")

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_run_that_never_started_has_no_data(self, cli):
        """/run of a script that is not there answers why, with nothing to count."""
        # Act
        result = cli.repl.dispatch_full("/run nosuch")

        # Assert
        assert (result.success, result.value, result.data) == (False, "", None)

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_clean_run_answers_as_it_started(self, cli):
        """/run of a script whose lines all succeed answers success."""
        # Arrange
        self._script(cli, "s", "/print ok\n")

        # Act
        result = cli.repl.dispatch_full("/run s")

        # Assert
        assert result.success, result.error


class TestRunListsItsLines:
    """/run's data lists each line it ran and every failed line, a nested script's included (registry run-answers-for-its-lines)."""

    _script = staticmethod(TestRunAnswersForItsLines._script)

    @pytest.mark.rule("capture-reads-the-flag")
    def test_a_failed_run_captured_with_json_reads_by_path(self, cli, capsys):
        """$(B) <- /run bad --json at the prompt keeps the failed run's envelope, so its failure reads by path."""
        # Arrange
        self._script(cli, "bad", "/nosuchcmd\n")
        cli.repl.dispatch_full("$(B) <- /run bad --json")
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("/print $(B.data.failed) at line $(B.data.failures.0.line)")
        out = capsys.readouterr().out

        # Assert
        assert out.strip().splitlines()[-1].strip() == "1 at line 2", out

    @staticmethod
    def _path(cli, name: str) -> str:
        """The full path of ``run/<name>.run`` in the rig's config folder."""
        return str((Path(cli.config_path).parent / "run" / f"{name}.run").resolve())

    @staticmethod
    def _rows(lines: list[dict]) -> list[tuple]:
        """Each line's record less its time, which no test can fix."""
        return [(row["line"], row["cmd"], row["success"], row["error"]) for row in lines]

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_the_run_lists_each_line_by_its_place_in_the_file(self, cli):
        """Each command the run reached, at its line in the file, as written, with how it went; blanks and comments are not lines."""
        # Arrange -- the "# Script" header is line 1
        self._script(cli, "s", "/print $(CFG)\n\n# a note\n/nosuchcmd\n")
        unknown = cli.repl.dispatch_full("/nosuchcmd").error

        # Act
        result = cli.repl.dispatch_full("/run s")

        # Assert
        data = result.data
        actual = (data["total"], data["ran"], data["csv"], self._rows(data["lines"]))
        expected = (
            2,
            2,
            None,
            [(2, "/print $(CFG)", True, None), (5, "/nosuchcmd", False, unknown)],
        )
        assert actual == expected
        assert all(isinstance(row["elapsed_s"], float) for row in data["lines"]), data

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_nested_failure_is_listed_once_with_its_own_path(self, cli):
        """An inner script's failed line is in the outer run's failures with the inner path, once; the /run line succeeded."""
        # Arrange
        self._script(cli, "inner", "/print in\n/nosuchcmd\n")
        self._script(cli, "outer", "/run inner\n/print end\n")
        unknown = cli.repl.dispatch_full("/nosuchcmd").error

        # Act
        result = cli.repl.dispatch_full("/run outer")

        # Assert
        data = result.data
        actual = (data["failed"], data["failures"], self._rows(data["lines"]))
        expected = (
            1,
            [{"path": self._path(cli, "inner"), "line": 3, "cmd": "/nosuchcmd", "error": unknown}],
            [(2, "/run inner", True, None), (3, "/print end", True, None)],
        )
        assert actual == expected

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_line_a_stop_cut_short_is_the_last_listed(self, cli):
        """A hard /assert miss fails its line and stops the run: it is listed last, and the line after it never ran."""
        # Arrange
        self._script(cli, "s", "/print before\n/assert CFG == nope\n/print after\n")

        # Act
        result = cli.repl.dispatch_full("/run s")

        # Assert
        data = result.data
        listed = [row["cmd"] for row in data["lines"]]
        failed = [row["cmd"] for row in data["failures"]]
        actual = (data["finished"], data["total"], data["ran"], listed, failed)
        expected = (False, 3, 2, ["/print before", "/assert CFG == nope"], ["/assert CFG == nope"])
        assert actual == expected

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_device_lines_time_takes_in_its_reply(self, cli):
        """A device line is timed until its reply goes quiet, not only its send: at least the 100 ms quiet gap, CSV included."""
        # Arrange -- this file's rig starts unconnected
        assert cli._connect() is True, "precondition: the DEMO port opens"
        self._script(cli, "s", "AT\n")

        # Act
        cli.repl.dispatch_full("/run.profile s")

        # Assert -- the CSV's one row: "<seconds>,AT"
        csv = next(cli.repl.prof_dir.glob("*.csv")).read_text(encoding="utf-8").splitlines()
        seconds, cmd = csv[1].split(",", 1)
        assert cmd == "AT", csv
        assert float(seconds) >= 0.1, f"the reply wait is part of the line's time: {csv}"

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_profiled_run_names_its_csv_and_keeps_long_lines_whole(self, cli):
        """/run.profile adds its CSV's path; a line over 60 characters is whole in the data and cut only in the CSV."""
        # Arrange
        long_line = "/print " + "x" * 70
        self._script(cli, "s", long_line + "\n")

        # Act
        result = cli.repl.dispatch_full("/run.profile s")

        # Assert
        csv = Path(result.data["csv"]).read_text(encoding="utf-8").splitlines()
        actual = (result.data["lines"][0]["cmd"], csv[1].split(",", 1)[1])
        expected = (long_line, long_line[:57] + "...")
        assert actual == expected

    @pytest.mark.rule("run-answers-for-its-lines")
    @pytest.mark.parametrize(
        ("command", "body"),
        [("/run.profile s --json", "/print ok\n"), ("/run s --json", "/nosuchcmd\n")],
        ids=["profile", "failed-line"],
    )
    def test_a_run_with_json_prints_only_its_envelope(self, cli, capsys, command, body):
        """A run's own lines (the profile, a failed line's error) go into its envelope, so stdout is one JSON object."""
        # Arrange
        self._script(cli, "s", body)
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full(command)
        out = capsys.readouterr().out

        # Assert
        envelope = json.loads(out)
        assert envelope["cmd"] == command.removesuffix(" --json"), out

    @pytest.mark.rule("run-answers-for-its-lines")
    @pytest.mark.rule("redirect-is-cap-out")
    def test_a_redirected_profile_is_a_json_file(self, cli):
        """/run.profile s --json > p.json writes the run's envelope, lines and all, to cap/p.json."""
        # Arrange
        self._script(cli, "s", "/print ok\n")

        # Act
        cli.repl.dispatch_full("/run.profile s --json > p.json")

        # Assert
        saved = Path(cli.config_path).parent / "cap" / "p.json"
        envelope = json.loads(saved.read_text(encoding="utf-8"))
        actual = (envelope["cmd"], [row["cmd"] for row in envelope["data"]["lines"]])
        assert actual == ("/run.profile s", ["/print ok"])


class TestANestedRunLineAsTyped:
    """A nested /run line in a script takes --json, a level flag and > file as it does typed (registry json-flag-reaches-the-command)."""

    _script = staticmethod(TestRunAnswersForItsLines._script)

    @pytest.mark.rule("json-flag-reaches-the-command")
    @pytest.mark.parametrize("flag", ["--json", "--quiet"])
    def test_a_universal_flag_on_a_nested_run_runs_it(self, cli, capsys, flag):
        """/run inner --json or --quiet in a script runs inner, where the runner refused the flag as unknown."""
        # Arrange
        self._script(cli, "inner", "/print inner-ran\n")
        self._script(cli, "outer", f"/run inner {flag}\n")
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/run outer")
        out = capsys.readouterr().out

        # Assert
        assert (result.success, result.error) == (True, ""), out
        assert "inner-ran" in out, f"the nested script ran: {out}"

    @pytest.mark.rule("json-flag-reaches-the-command")
    def test_a_nested_run_with_json_prints_its_envelope(self, cli, capsys):
        """/run inner --json in a script prints inner's envelope, its lines as data, as typed."""
        # Arrange
        self._script(cli, "inner", "/print inner-ran\n")
        self._script(cli, "outer", "/run inner --json\n")
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("/run outer")
        out = capsys.readouterr().out

        # Assert -- the CLI indents a script line's output by two spaces
        lines = [line.strip() for line in out.splitlines()]
        envelopes = [json.loads(line) for line in lines if line.startswith("{")]
        actual = [
            (envelope["cmd"], [row["cmd"] for row in envelope["data"]["lines"]])
            for envelope in envelopes
        ]
        assert actual == [("/run inner", ["/print inner-ran"])], out

    @pytest.mark.rule("redirect-is-cap-out")
    def test_a_nested_run_with_a_redirect_writes_its_output(self, cli):
        """/run inner > inner.txt in a script writes what inner printed to cap/inner.txt."""
        # Arrange
        self._script(cli, "inner", "/print inner-ran\n")
        self._script(cli, "outer", "/run inner > inner.txt\n")

        # Act
        result = cli.repl.dispatch_full("/run outer")

        # Assert
        saved = Path(cli.config_path).parent / "cap" / "inner.txt"
        assert result.success, result.error
        assert saved.read_text(encoding="utf-8").splitlines() == ["inner-ran"]

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_nested_run_with_json_counts_its_failure_once(self, cli):
        """A failed line in /run inner --json counts once toward the outer run, listed with inner's path."""
        # Arrange
        self._script(cli, "inner", "/nosuchcmd\n")
        self._script(cli, "outer", "/run inner --json\n/print end\n")

        # Act
        result = cli.repl.dispatch_full("/run outer")

        # Assert
        inner = str((Path(cli.config_path).parent / "run" / "inner.run").resolve())
        actual = (result.error, [row["path"] for row in result.data["failures"]])
        assert actual == ("outer.run: 1 line failed", [inner])


class TestJsonInAScript:
    """A .run line's --json answers as it does typed; inside a /run --json the one envelope is the run's."""

    @staticmethod
    def _script(cli, text: str) -> None:
        """Write ``run/s.run`` in the rig's config folder."""
        run = Path(cli.config_path).parent / "run"
        run.mkdir(exist_ok=True)
        (run / "s.run").write_text(f"# Script\n{text}", encoding="utf-8")

    @pytest.mark.rule("json-flag-reaches-the-command")
    def test_a_script_line_with_json_prints_its_envelope(self, cli, capsys):
        """/run s, whose line is /print hello --json, prints that line's envelope, not the plain text.

        The flag was stripped and ignored for every line a /run ran, since
        the line dispatched inside /run's handler (review 2026-11-26, F22).
        """
        # Arrange
        self._script(cli, "/print hello --json\n")
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/run s")
        lines = [line.strip() for line in capsys.readouterr().out.splitlines() if line.strip()]

        # Assert
        assert result.success, result.error
        envelopes = [json.loads(line) for line in lines if line.startswith("{")]
        actual = [(envelope["cmd"], envelope["value"]) for envelope in envelopes]
        assert actual == [("/print hello", "hello")], f"the line's own envelope: {lines}"

    @pytest.mark.rule("json-flag-reaches-the-command")
    def test_a_run_with_json_is_one_envelope(self, cli, capsys):
        """/run s --json prints the run's one envelope; the line's own --json adds none inside it."""
        # Arrange
        self._script(cli, "/print hello --json\n")
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("/run s --json")
        out = capsys.readouterr().out

        # Assert -- the whole of stdout is the one object
        envelope = json.loads(out)
        assert envelope["cmd"] == "/run s", "the envelope belongs to the outermost command"
        assert not any("{" in line for line in envelope["output_lines"]), (
            "no envelope nested inside it"
        )


class TestReceivedJson:
    """At a terminal the CLI lays out a device's JSON line as the TUI does; a pipe gets it as received."""

    def test_a_terminal_lays_out_a_json_line_and_leaves_text(self, cli, capsys):
        """At a terminal a JSON line prints over several lines by default; a text line prints as it came."""
        # Arrange -- what a CLI at a terminal sets (capsys is not one)
        cli.repl.screen_json = True
        capsys.readouterr()

        # Act
        cli._show_rx(['{"result":{"temp":21.4}}', "plain text"])

        # Assert
        lines = capsys.readouterr().out.splitlines()
        assert '    "temp": 21.4' in lines, f"laid out: {lines}"
        assert "plain text" in lines, "a line that is not JSON prints as it came"

    def test_a_pipe_prints_the_line_as_it_came(self, cli, capsys):
        """Into a pipe a JSON line prints on one line as received, whatever json_fmt.indent says."""
        assert cli.repl.screen_json is False, "capsys stands in for a pipe"
        cli.repl.store_cfg("json_fmt.indent", 4)
        capsys.readouterr()
        cli._show_rx(['{"result":1}'])
        assert '{"result":1}' in capsys.readouterr().out.splitlines()


class TestFileCompletion:
    """The CLI's Tab completer reads ``Command.files``, not a table of its own."""

    @pytest.mark.rule("file-arg-declared")
    def test_proto_run_completes_from_proto(self, cli):
        """/proto.run Tab-completes .pro names, so the completer is not wired to run/ alone."""
        from prompt_toolkit.completion import CompleteEvent
        from prompt_toolkit.document import Document

        from termapy.cli_prompt import _TermapyCompleter

        # Arrange
        proto_dir = Path(cli.config_path).parent / "proto"
        (proto_dir / "alpha.pro").write_text("", encoding="utf-8")
        (proto_dir / "beta.pro").write_text("", encoding="utf-8")
        completer = _TermapyCompleter(cli.repl, cli.prefix)

        # Act
        completions = completer.get_completions(Document("/proto.run a"), CompleteEvent())
        actual = [(completion.text, completion.start_position) for completion in completions]

        # Assert
        expected = [("alpha.pro", -1)]
        assert actual == expected, "only the matching .pro, replacing the typed partial"

    @pytest.mark.rule("file-arg-declared")
    def test_profile_hooks_keep_their_declarations(self, cli):
        """/run.profile and /run.profile.dump declare the folders their file argument completes from."""
        profile = cli.repl.plugin_for("run.profile")
        dump = cli.repl.plugin_for("run.profile.dump")
        assert profile is not None and dump is not None, "both are registered"
        assert profile.files == "run", "/run.profile completes run/ scripts"
        assert dump.files == "prof", "/run.profile.dump completes prof/ results"


class TestEditTwins:
    """The noun-first edit commands are the ``/edit.<folder>`` commands under a second name."""

    @pytest.mark.parametrize(
        ("twin", "original", "file"),
        [
            ("run.edit", "edit.run", "run/probe.run"),
            ("proto.edit", "edit.proto", "proto/probe.pro"),
            ("plugin.edit", "edit.plugin", "plugin/probe.py"),
        ],
    )
    def test_both_spellings_open_the_same_file(self, cli, twin, original, file):
        """/<folder>.edit and /edit.<folder> hand the same existing file to the editor."""
        # Arrange
        path = Path(cli.config_path).parent / file
        path.write_text("", encoding="utf-8")
        _grant_gui_apps(cli)
        opened: list[str] = []
        cli.ctx.fs._open_file_impl = lambda opened_path: opened.append(str(opened_path))

        # Act
        for command in (twin, original):
            cli.repl.dispatch(f"{command} probe")

        # Assert
        assert opened == [str(path), str(path)], "both spellings open the existing file"

    def test_a_missing_name_fails_the_same_under_both_spellings(self, cli):
        """/run.edit opens existing scripts only: a new name is File not found, as with /edit.run."""
        # Arrange
        _grant_gui_apps(cli)

        # Act
        twin = cli.repl.dispatch("run.edit nope")
        original = cli.repl.dispatch("edit.run nope")

        # Assert
        assert twin.error == "File not found: nope", "/run.edit no longer creates a script"
        assert original.error == twin.error, "both spellings fail alike"

    def test_bare_lists_the_folder_under_both_spellings(self, cli):
        """With no picker in the CLI, bare /proto.edit lists proto/ exactly as /edit.proto does."""
        # Arrange
        (Path(cli.config_path).parent / "proto" / "a.pro").write_text("", encoding="utf-8")
        _grant_gui_apps(cli)

        # Act
        twin = cli.repl.dispatch("proto.edit")
        original = cli.repl.dispatch("edit.proto")

        # Assert
        assert [record["name"] for record in twin.data] == ["a.pro"], (
            "bare /proto.edit lists the folder"
        )
        assert [record["name"] for record in original.data] == ["a.pro"], (
            "both spellings list alike"
        )
        assert original.value == twin.value == 1, "and count alike"

    @pytest.mark.parametrize("folder", ["run", "proto", "plugin", "viz", "firmware"])
    def test_an_edit_leaf_has_no_list_or_explore_of_its_own(self, cli, folder):
        """/edit.<folder> is one leaf: listing and opening the folder are /<folder>.list's and .explore's, not a second copy."""
        # Act
        results = [cli.repl.dispatch(f"edit.{folder}.{sub}") for sub in ("list", "explore")]

        # Assert
        actual = [result.error.split(" -- ")[0] for result in results]
        expected = [f"Unknown command: edit.{folder}.{sub}" for sub in ("list", "explore")]
        assert actual == expected, "the folder family's commands are the only ones"

    def test_the_bare_edit_help_leaves_the_bare_form_to_its_line(self, cli):
        """/edit.run's prose never restates its bare form, which the SYNOPSIS line declares, nor promises MCP a listing."""
        # Arrange
        from termapy.folder_ops import edit_command

        long_help = edit_command("run").long_help

        # Act
        text = long_help(cli.ctx) if callable(long_help) else long_help

        # Assert
        assert isinstance(text, str), "a long help is text"
        assert "bare" not in text.lower(), f"the bare line says it once: {text}"
        assert "MCP" not in text, (
            "AVAILABLE says MCP: no, so the help does not promise MCP a listing"
        )

    def test_a_folder_without_a_picker_says_its_bare_listing(self, cli):
        """/edit.plugin has no picker, so its prose says a bare call lists plugin/."""
        # Arrange
        from termapy.folder_ops import edit_command

        long_help = edit_command("plugin").long_help

        # Act
        text = long_help(cli.ctx) if callable(long_help) else long_help

        # Assert
        assert "Bare lists plugin/." in str(text), text

    def test_cfg_edit_opens_the_current_config(self, cli):
        """/cfg.edit opens the loaded config, the file /edit.cfg opens."""
        # Arrange
        _grant_gui_apps(cli)
        opened: list[str] = []
        cli.ctx.fs._open_file_impl = lambda opened_path: opened.append(str(opened_path))

        # Act
        for command in ("cfg.edit", "edit.cfg"):
            cli.repl.dispatch(command)

        # Assert
        expected = [str(Path(cli.config_path))] * 2
        assert opened == expected, "both spellings open the current config"


@pytest.mark.rule("bare-declared")
class TestBareForms:
    """A bare command's behavior is declared, and /help states it in one wording."""

    @pytest.mark.rule("bare-declared")
    @pytest.mark.parametrize(
        ("command", "line"),
        [
            ("run", "/run -- bare: opens the Run picker in the TUI; elsewhere runs /run.list"),
            (
                "proto",
                "/proto -- bare: opens the Proto picker in the TUI; elsewhere runs /proto.list",
            ),
            ("cfg", "/cfg -- bare: opens the Cfg picker in the TUI; elsewhere runs /cfg.list"),
            ("port", "/port -- bare: opens the Port picker in the TUI; elsewhere runs /port.list"),
            (
                "cfg.load",
                "/cfg.load -- bare: opens the Cfg picker in the TUI; elsewhere runs /cfg.list",
            ),
            (
                "proto.run",
                "/proto.run -- bare: opens the Proto picker in the TUI; elsewhere runs /proto.list",
            ),
            (
                "run.edit",
                "/run.edit -- bare: opens the Run picker in the TUI; elsewhere runs /run.list",
            ),
            ("cfg.new", "/cfg.new -- bare: opens the Setup picker in the TUI"),
            ("ss", "/ss -- bare: runs /ss.explore"),
            ("cap", "/cap -- bare: runs /cap.explore"),
            ("log", "/log -- bare: runs /log.show"),
            ("mem", "/mem -- bare: runs /mem.info"),
        ],
    )
    def test_help_states_the_bare_form(self, cli, capsys, command, line):
        """/help prints a declared bare form as a SYNOPSIS line, the same way for every command."""
        cli.repl.dispatch(f"help {command}")
        assert line in capsys.readouterr().out, f"/help {command} states what bare /{command} does"

    def test_a_command_without_a_bare_form_prints_no_bare_line(self, cli, capsys):
        """A command that declares no bare form gets no bare line."""
        cli.repl.dispatch("help print")
        assert "-- bare:" not in capsys.readouterr().out, "no declaration, no line"

    @pytest.mark.parametrize("folder", ["ss", "cap"])
    def test_bare_ss_and_cap_open_their_folders(self, cli, folder):
        """Bare /ss and /cap do what the SS and Cap buttons do: open the folder."""
        # Arrange
        _grant_gui_apps(cli)
        opened: list[str] = []
        cli.ctx.fs._open_file_impl = lambda opened_path: opened.append(str(opened_path))

        # Act
        result = cli.repl.dispatch(folder)

        # Assert
        expected = [str(Path(cli.config_path).parent / folder)]
        assert result.success, result.error
        assert opened == expected, f"bare /{folder} opened {folder}/"

    def test_bare_log_is_log_show(self, cli, tmp_path):
        """Bare /log does what the Log button does, /log.show: in the CLI, which keeps no log, both say so alike."""
        # Arrange -- the CLI has no session log, so no system viewer is launched
        _grant_gui_apps(cli)

        # Act
        bare = cli.repl.dispatch("log")
        shown = cli.repl.dispatch("log.show")

        # Assert
        assert "keeps no session log" in bare.error, f"bare /log ran /log.show: {bare.error}"
        assert bare.error.replace("/log ", "/log.show ") == shown.error, (
            "bare /log and /log.show are one behavior"
        )


# -- Hook registration ------------------------------------------------------


class TestNoSessionLog:
    """D3: the CLI keeps no session log, and every /log command and $(CFG.LOG_FILE) agrees."""

    @pytest.mark.parametrize(
        "command",
        [
            "log.delete",
            "log.fingerprint",
            "log.start",
            "log.stop",
            "edit.log",
        ],
    )
    def test_the_cli_keeps_no_session_log(self, cli, command):
        """Every command on the session log is refused by the gate, for want of session_log.

        Until 2026-10-16 they read the TUI's <cfg>.log, so a CLI could dump
        or delete another frontend's log (review 2026-10-15, D3); then each
        answered "No log file." itself while /help called them available.
        """
        # Arrange -- grant what else they need, so session_log is the gap
        _grant_gui_apps(cli)

        # Act
        result = cli.repl.dispatch_full(f"/{command}")

        # Assert
        assert cli.session_log_path() is None, "the CLI writes no session log"
        expected = (
            f"/{command} requires the session_log capability, a session log (the TUI's or "
            "the MCP server's; the CLI keeps none); not available in this environment"
        )
        assert (result.success, result.error) == (False, expected)

    @pytest.mark.parametrize("command", ["log.dump", "log.show"])
    def test_bare_reads_nothing_and_points_at_the_list(self, cli, command):
        """Bare /log.dump and /log.show in the CLI read no other frontend's log as its own, and say where the logs are.

        A name from /log.list reaches the TUI's or MCP's log; bare means this
        frontend's, which the CLI has not (review 2026-10-15, D3).
        """
        # Arrange
        _grant_gui_apps(cli)

        # Act
        result = cli.repl.dispatch_full(f"/{command}")

        # Assert
        expected = "This frontend keeps no session log; /log.list names the config's"
        assert (result.success, result.error) == (False, expected)

    def test_cfg_log_file_is_empty_in_the_cli(self, cli):
        """$(CFG.LOG_FILE) names nothing in the CLI, which keeps no session log."""
        from termapy.variables import expand_vars

        assert expand_vars(cli.repl.ctx, "$(CFG.LOG_FILE)") == "", "nothing to name"


class TestExitFromAScript:
    """/exit and /app.tui end a CLI session from a script, not only typed at the prompt.

    Until 2026-10-16 the prompt loop matched the typed words, and dispatched
    from a ``.run`` file or ``-e`` ``/exit`` was a no-op, so the script went
    on (review 2026-10-15, D10).
    """

    @staticmethod
    def _run_script(cli, body: str) -> CmdResult:
        """Write ``body`` to run/bye.run and run it through /run."""
        (Path(cli.config_path).parent / "run" / "bye.run").write_text(body, encoding="utf-8")
        return cli.repl.dispatch("run bye.run")

    def test_exit_stops_the_script_and_ends_the_session(self, cli, capsys):
        """The line after /exit never runs, and the session is asked to end."""
        # Act
        self._run_script(cli, "/print before\n/exit\n/print after\n")

        # Assert
        out = capsys.readouterr().out
        assert "before" in out, "the line before /exit ran"
        assert "after" not in out, "the script stopped at /exit"
        assert (cli._exit_requested, cli.switch_to) == (True, None), "a plain exit, no mode switch"

    def test_tui_in_a_script_switches_to_the_tui(self, cli, capsys):
        """/app.tui in a script stops it and hands the mode loop the TUI."""
        # Act
        self._run_script(cli, "/app.tui\n/print after\n")

        # Assert
        assert "after" not in capsys.readouterr().out, "the script stopped at /app.tui"
        assert (cli._exit_requested, cli.switch_to) == (True, "tui")


class TestConfirmInAScript:
    """/confirm in a CLI script is answered at a terminal or by --yes, and a No stops the script.

    Until 2026-10-16 the script runner called ``ctx.ui.confirm`` itself, the
    CLI did not declare ``confirm_dialog``, and the run died with "Script
    error: ctx.ui.confirm requires confirm_dialog capability".  The CLI's
    y/n prompt is its confirmation now, and /confirm is the one plugin.
    """

    @staticmethod
    def _run(tmp_path, *flags: str, piped: str = "") -> str:
        """Run a script that confirms between two prints, with ``flags`` on the line and ``piped`` on a stdin that is no terminal."""
        import subprocess
        import sys as _sys

        script = tmp_path / "ask.run"
        script.write_text("/print before\n/confirm go?\n/print reached-the-end\n", encoding="utf-8")
        cfg_root = tmp_path / "cfg"
        cfg_root.mkdir()
        result = subprocess.run(
            [
                _sys.executable,
                "-c",
                "import sys; "
                f"sys.argv = ['termapy', '--cli', '--demo', *{list(flags)!r}, '--run', {str(script)!r}, "
                f"'--no-color', '--cfg-dir', {str(cfg_root)!r}]; "
                "from termapy.entry import main; main()",
            ],
            input=piped,
            capture_output=True,
            text=True,
            timeout=30,
        )
        return result.stdout + result.stderr

    def test_yes_continues_the_script(self, tmp_path):
        """Under --yes the line after /confirm runs."""
        out = self._run(tmp_path, "--yes")
        assert "reached-the-end" in out, out
        assert "Script error" not in out, "the prompt is the CLI's confirmation"

    @pytest.mark.rule("ask-at-a-terminal")
    def test_a_piped_yes_is_no_answer(self, tmp_path):
        """A y on a stdin that is no terminal answers nothing: the confirm is a no and the script stops before the next line."""
        out = self._run(tmp_path, piped="y\n")
        assert "No terminal to answer on, so no." in out, out
        assert "Canceled." in out, "a declined confirm stops the run"
        assert "reached-the-end" not in out, "the line after it never runs"
        assert "Script error" not in out, "the prompt is the CLI's confirmation"


class TestAQuestionInAPipedSession:
    """``termapy --cli < cmds.txt``: stdin holds the commands, so a question never reads its answer there."""

    @pytest.mark.rule("ask-at-a-terminal")
    def test_the_line_after_a_question_still_runs(self, tmp_path):
        """A question among piped commands is a no, and the next line runs as a command instead of being taken as the answer."""
        # Arrange
        import subprocess
        import sys as _sys

        cfg_root = tmp_path / "cfg"
        other = cfg_root / "other" / "other.cfg"
        other.parent.mkdir(parents=True)
        other.write_text(json.dumps({"title": "other"}), encoding="utf-8")
        commands = "/cfg.delete other\n/print after-the-question\n"

        # Act
        result = subprocess.run(
            [
                _sys.executable,
                "-c",
                "import sys; "
                f"sys.argv = ['termapy', '--cli', '--demo', '--no-color', '--cfg-dir', {str(cfg_root)!r}]; "
                "from termapy.entry import main; main()",
            ],
            input=commands,
            capture_output=True,
            text=True,
            timeout=30,
        )

        # Assert
        assert "No terminal to answer on, so no." in result.stderr, result.stderr
        # A piped line is not echoed, so its output shows only if it ran.
        assert "after-the-question" in result.stdout, (
            "the next command ran, not read as the answer: " + result.stdout
        )
        assert other.is_file(), "the no kept the config"


class TestHookRegistration:
    def test_hooks_registered(self, cli):
        """All expected CLI hooks are registered."""
        # Arrange
        expected = {
            # /delay is a builtin since 2026-10-16 (D2), not a CLI hook, and
            # term.color is a portable builtin (see TestTermColor).
            "run",
            "run.profile",
            # /run.profile.* is the run builtin's since 2026-10-16 (D8).
            "run.profile.cmd",
            "run.profile.dump",
            "run.profile.list",
            "run.profile.show",
            "run.profile.explore",
            "demo",
            "demo.force",
            "term.raw",
            "help.open",
            "term.completion",
        }

        # Assert
        for name in expected:
            assert name in cli.repl.commands, f"hook {name} not registered"


# -- --version / --help CLI flags ------------------------------------------


class TestCliCompletionHook:
    """``/term.completion`` is a setting command: bare queries, a vocabulary token sets, toggle flips, anything else fails."""

    def test_bare_queries_without_changing_anything(self, cli):
        """A bare /term.completion reports the cfg state and leaves it alone."""
        cli.cfg["cli_completion"] = True
        result = cli.repl.dispatch("term.completion")
        assert (result.success, result.value) == (True, True)
        assert cli.cfg["cli_completion"] is True, "a query never mutates"

    def test_off_disables_and_drops_the_session(self, cli):
        """off records the cfg value and drops the prompt session so the next prompt is plain."""
        cli.cfg["cli_completion"] = True
        result = cli.repl.dispatch("term.completion off")
        assert (result.value, cli.cfg["cli_completion"], cli._session) == (False, False, None)

    def test_toggle_flips(self, cli):
        """toggle flips the cfg value from off to on."""
        cli.cfg["cli_completion"] = False
        result = cli.repl.dispatch("term.completion toggle")
        assert (result.value, cli.cfg["cli_completion"]) == (True, True)

    def test_an_unknown_token_fails_instead_of_querying(self, cli):
        """A typo fails with the setting message; it used to read as a bare query and return ok."""
        cli.cfg["cli_completion"] = True
        result = cli.repl.dispatch("term.completion maybe")
        assert result.success is False, "a token outside the vocabulary is refused"
        assert (
            result.error
            == "Invalid value: maybe (use on/off/true/false/yes/no/1/0/y/n/t/f or toggle)"
        )
        assert cli.cfg["cli_completion"] is True, "state unchanged on a refused token"


class TestVersionFlag:
    """``termapy --version`` is argparse's built-in version action.

    Cheap regression guard: the entry parser keeps the ``--version``
    flag wired to a real version string, not "unknown" or a crash.
    """

    @pytest.mark.parametrize("flag", ["--version", "-v", "-V"])
    def test_version_exits_zero_and_prints_termapy_version(
        self,
        capsys,
        monkeypatch,
        flag,
    ):
        """--version, -v and -V each exit 0 and print termapy, release.VERSION and the release month."""
        # Arrange
        monkeypatch.setattr("sys.argv", ["termapy", flag])
        from termapy.entry import main
        from termapy.release import VERSION, release_month

        # Act
        with pytest.raises(SystemExit) as exc:
            main()

        # Assert
        assert exc.value.code == 0, "--version exits 0"
        actual = capsys.readouterr().out.strip()
        expected = f"termapy {VERSION} ({release_month()})"
        assert actual == expected

    def test_the_verbose_level_is_long_only(self):
        """--verbose sets the verbose output level; -v is the version, never the level."""
        # Arrange
        from termapy.entry import build_parser

        parser = build_parser()

        # Act
        verbose = parser.parse_args(["--verbose"])
        short = parser.parse_args(["-v"])

        # Assert
        actual = (verbose.output_level, short.output_level, short.version)
        assert actual == ("verbose", None, True), "-v asks for the version, --verbose for the level"


class TestHelpFlag:
    """``termapy --help`` is argparse's built-in help action.

    Catches regressions where someone deletes a flag definition or
    breaks the argparse setup.  We assert structural shape (many
    lines, key flag names present) rather than exact text so help
    string tweaks don't break the test.
    """

    def test_help_exits_zero_and_produces_substantive_output(
        self,
        capsys,
        monkeypatch,
    ):
        """--help exits 0 with a multi-line block, not a stub."""
        # Arrange
        monkeypatch.setattr("sys.argv", ["termapy", "--help"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit) as exc:
            main()

        # Assert
        out = capsys.readouterr().out
        lines = out.splitlines()
        assert exc.value.code == 0, "--help exits 0"
        assert len(lines) >= 40, (
            f"--help should produce a substantive multi-line block "
            f"(>= 40 lines); got {len(lines)} lines"
        )

    def test_help_groups_the_flags_by_job(self, capsys, monkeypatch):
        """--help prints five groups by job, in order, and a sample flag sits under each one's title."""
        # Arrange
        monkeypatch.setattr("sys.argv", ["termapy", "--help"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit):
            main()
        out = capsys.readouterr().out
        titles = [
            "Start a Session",
            "Run One Thing and Exit",
            "Settings",
            "Ask About the Machine (No Session, No Port Opened)",
            "Running Termapys",
        ]
        positions = [out.index(f"\n{title}:") for title in titles]

        # Assert
        assert positions == sorted(positions), "the five groups, in this order"
        under = {}
        for flag in ("--demo", "--run", "--quiet", "--ports", "--stop"):
            # The flag's own row starts a line, short form first when it has one; the name also appears inside other rows' text.
            # argparse writes a short form's metavar before Python 3.13 (`-r RUN, --run RUN`), not from 3.13 (`-r, --run RUN`).
            match = re.search(rf"^  (?:-\w[^,\n]*, )?{re.escape(flag)}\b", out, re.MULTILINE)
            assert match is not None, f"{flag} has a row"
            # The nearest title above the row, by position.
            under[flag] = max(
                (pos, title) for title, pos in zip(titles, positions) if pos < match.start()
            )[1]
        assert under == {
            "--demo": "Start a Session",
            "--run": "Run One Thing and Exit",
            "--quiet": "Settings",
            "--ports": "Ask About the Machine (No Session, No Port Opened)",
            "--stop": "Running Termapys",
        }, "each sample flag under its group's title"

    @pytest.mark.rule("flag-twins-declared")
    def test_help_names_each_twin_flags_command(self, capsys, monkeypatch, cli):
        """Every FLAG_TWINS flag is a --help row ending in the twin sentence, its twin is a registered command, and the CLI page's row names it too."""
        # Arrange
        from termapy import cli as cli_module
        from termapy.entry import FLAG_TWINS, main

        monkeypatch.setattr("sys.argv", ["termapy", "--help"])
        page = (Path(cli_module.__file__).parent / "help" / "cli.md").read_text(encoding="utf-8")

        # Act
        with pytest.raises(SystemExit):
            main()
        out = " ".join(capsys.readouterr().out.split())  # argparse wraps; compare on one line

        # Assert
        for flag, command in FLAG_TWINS.items():
            assert re.search(rf"(^|[\s\[]){re.escape(flag)}\b", out), f"{flag} is a flag"
            assert f"Same as -e /{command}, without a session." in out, f"{flag} names its twin"
            assert command in cli.repl.commands, f"{flag}'s twin /{command} is a registered command"
            assert f"Same as `-e /{command}`" in page, (
                f"the CLI page's row for {flag} names its twin"
            )

    def test_help_documents_every_major_flag(self, capsys, monkeypatch):
        """Every user-facing flag in the curated set appears in --help."""
        # Arrange
        monkeypatch.setattr("sys.argv", ["termapy", "--help"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit):
            main()

        # Assert -- the curated set is the user-facing surface area:
        # if any of these disappear from --help, somebody removed or
        # broke the argparse wiring.
        out = capsys.readouterr().out
        for flag in (
            "--version",
            "--cfg-dir",
            "--demo",
            "--new",
            "--cli",
            "--run",
            "--exec",
            "--ports",
            "--info",
            "--watch",
            "--validate-profile",
            "--mcp",
        ):
            assert flag in out, f"--help should document {flag!r}; missing from output"

    def test_help_mentions_program_description(self, capsys, monkeypatch):
        """The parser description saying what termapy is survives in --help."""
        # Arrange
        monkeypatch.setattr("sys.argv", ["termapy", "--help"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit):
            main()

        # Assert -- argparse renders the parser's description string
        # near the top.  Catches "someone wiped the description" too.
        out = capsys.readouterr().out
        assert "serial terminal" in out.lower(), "--help should mention what termapy is"


# -- --info CLI flag ---------------------------------------------------------


class TestInfoFlag:
    """Tests for the --info one-shot diagnostic flag in app.main().

    The --info flag prints serial-port chip identification to stdout
    and exits without launching the TUI or CLI interactive modes.  See
    plan: --info CLI flag for one-shot serial port chip diagnostics.
    """

    def test_info_no_args_exits_cleanly(self, capsys, monkeypatch):
        """Bare --info exits 0 or 1 with output whatever ports the machine has."""
        # Arrange - bare --info should query all ports.  We can't
        # assume the test machine has any serial ports, so we just
        # confirm the call exits with 0 or 1 (both are valid: 0 if
        # any port is connected, 1 if none) and produces some output.
        monkeypatch.setattr("sys.argv", ["termapy", "--info"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit) as exc:
            main()

        # Assert
        out = capsys.readouterr().out
        actual_code = exc.value.code
        assert actual_code in (0, 1), f"--info exited cleanly, got {actual_code}"
        assert out, "--info produced some stdout output"

    def test_info_with_unknown_port_exits_nonzero(self, capsys, monkeypatch):
        """--info on an unknown port exits 1 with a not-found message."""
        # Arrange - a port name that almost certainly doesn't exist
        # on any test runner.
        monkeypatch.setattr("sys.argv", ["termapy", "--info=DEFINITELY_NOT_A_PORT_999"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit) as exc:
            main()

        # Assert
        out = capsys.readouterr().out
        actual_code = exc.value.code
        expected_code = 1
        assert actual_code == expected_code, "unknown port exits with status 1"
        assert "No port matching" in out, "prints the not-found message"

    def test_info_with_equals_syntax(self, capsys, monkeypatch):
        """The --info=NAME form passes NAME through to the lookup."""
        # Arrange - --info=NAME should parse the same as --info NAME.
        monkeypatch.setattr("sys.argv", ["termapy", "--info=COM_DOES_NOT_EXIST"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit):
            main()

        # Assert
        out = capsys.readouterr().out
        assert "COM_DOES_NOT_EXIST" in out, "named port appears in output"

    def test_info_with_space_syntax(self, capsys, monkeypatch):
        """The --info NAME form parses the same as --info=NAME."""
        # Arrange - --info NAME should parse the same as --info=NAME.
        monkeypatch.setattr("sys.argv", ["termapy", "--info", "ANOTHER_FAKE_PORT"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit):
            main()

        # Assert
        out = capsys.readouterr().out
        assert "ANOTHER_FAKE_PORT" in out, "named port appears in output"

    def test_info_help_text_appears(self, capsys, monkeypatch):
        """--help documents the --info flag."""
        # Arrange - --help output should mention the new --info flag.
        monkeypatch.setattr("sys.argv", ["termapy", "--help"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit) as exc:
            main()

        # Assert
        out = capsys.readouterr().out
        actual_code = exc.value.code
        expected_code = 0
        assert actual_code == expected_code, "--help exits with status 0"
        assert "--info" in out, "--info flag is documented in --help"


# -- --ports CLI flag (one-line-per-port table) ------------------------------


def _synthetic_facts(*entries):
    """Build a list[ChipFacts] from (device, manufacturer, model, vid_pid, serial) tuples."""
    from termapy.port_control import ChipFacts

    out = []
    for device, manufacturer, model, vid_pid, serial in entries:
        out.append(
            ChipFacts(
                device=device,
                description=f"USB Serial Port ({device})",
                manufacturer=manufacturer,
                chip=model,
                vid_pid=vid_pid,
                serial_number=serial,
                speed="Full-Speed",
            )
        )
    return out


class TestPortsFlag:
    """Tests for --ports: print a one-line-per-port table and exit.

    These drive ``main()`` with a patched ``sys.argv``, so they cover the
    argparse-to-handler wiring rather than the listing behavior, and they
    take their fleet from ``TERMAPY_DEMO_FLEET`` (COM3 FTDI, COM4 Silicon
    Labs, COM7 Microsoft).  That is the right lever *here*: injection
    cannot reach through a process entry point, which is the whole reason
    the environment layer exists -- see ``port_control.resolve_port_source``.
    Tests about what the listing does hand a fleet in through ``source=``
    instead; see ``tests/test_cli_improvements.py``.
    """

    def test_ports_prints_header_and_one_row_per_port(self, capsys, monkeypatch):
        """--ports prints the header and a row per fleet port with aliased vendors."""
        # Arrange -- DEMO_FLEET gives a deterministic 3-port roster.
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        monkeypatch.setattr("sys.argv", ["termapy", "--ports"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit) as exc:
            main()

        # Assert
        out = capsys.readouterr().out
        actual_code = exc.value.code
        assert actual_code == 0, "--ports with ports found exits 0"
        assert "PORT" in out and "MFG" in out and "VID:PID" in out, "header row printed"
        assert "COM3" in out and "COM4" in out and "COM7" in out, "every demo-fleet port appears"
        assert "MSFT" in out, "Microsoft manufacturer gets aliased to MSFT"
        assert "FTDI FT232R" in out, "chip model rendered"

    @pytest.mark.rule("flag-twin-is-its-command")
    def test_ports_with_no_ports_is_an_empty_answer(self, capsys):
        """An empty fleet prints the no-ports marker and exits 0, as /port.list answers an empty list."""
        # Arrange -- an empty fleet.  The env hook can't express this
        # case (it always returns three ports), so this one drives the
        # handler directly and hands the emptiness in.

        from termapy import cli_flags

        args = PortsArgs(ports="*", json=False)

        # Act
        with pytest.raises(SystemExit) as exc:
            cli_flags.run_ports(args, source=lambda: [])

        # Assert
        out = capsys.readouterr().out
        assert exc.value.code == 0, "an empty list is an answer; it exited 1 until 2026-11-28"
        assert "(no ports found)" in out, "prints the empty marker"

    def test_ports_filter_matches_one(self, capsys, monkeypatch):
        """A --ports=NAME filter emits only the matching port's row."""
        # Arrange -- --ports=COM4 on the DEMO_FLEET 3-port roster.
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        monkeypatch.setattr("sys.argv", ["termapy", "--ports=COM4"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit) as exc:
            main()

        # Assert
        out = capsys.readouterr().out
        assert exc.value.code == 0, "filter hit exits 0"
        assert "COM4" in out, "matched port in output"
        # COM3 and COM7 should NOT appear as data rows.  The header
        # text "PORT" might accidentally match so we check the row.
        data_lines = [data_line for data_line in out.splitlines() if data_line.startswith("COM")]
        assert all("COM4" in data_line for data_line in data_lines), (
            f"only COM4 row emitted, got: {data_lines}"
        )

    @pytest.mark.rule("port-name-one-compare")
    @pytest.mark.skipif(os.name != "nt", reason="Windows port-name rules")
    def test_ports_filter_matches_the_name_as_windows_opens_it(self, capsys):
        """--ports=com4 lists COM4, the port Windows would open for that name."""

        from termapy import cli_flags
        from termapy.port_control import _build_demo_fleet

        args = PortsArgs(ports="com4", json=False)
        with pytest.raises(SystemExit) as exc:
            cli_flags.run_ports(args, source=_build_demo_fleet)
        rows = [line for line in capsys.readouterr().out.splitlines() if line.startswith("COM")]
        assert exc.value.code == 0, "a match exits 0"
        assert [row.split()[0] for row in rows] == ["COM4"], (
            "the listed spelling, and only that port"
        )

    @pytest.mark.rule("flag-twin-is-its-command")
    def test_ports_filter_matching_nothing_is_an_empty_answer(self, capsys, monkeypatch):
        """A filter with no match exits 0 with the empty table, as a filter is read everywhere (name-one-matcher)."""
        # Arrange -- DEMO_FLEET ports exist but NOPE999 doesn't match.
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        monkeypatch.setattr("sys.argv", ["termapy", "--ports=NOPE999"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit) as exc:
            main()

        # Assert
        out = capsys.readouterr().out
        assert exc.value.code == 0, "it exited 1 with 'No port matching' until 2026-11-28"
        assert "(no ports found)" in out, "the empty table"

    @pytest.mark.rule("flag-twin-is-its-command")
    def test_ports_json_is_the_data_of_port_list(self, capsys):
        """--ports PATTERN --json prints the records /port.list PATTERN answers with, from one gather that probes nothing."""
        # Arrange
        import json

        from termapy import cli_flags, port_control
        from termapy.port_control import _build_demo_fleet

        args = PortsArgs(ports="COM4", json=True)

        # Act
        with pytest.raises(SystemExit) as exc:
            cli_flags.run_ports(args, source=_build_demo_fleet)
        flag = json.loads(capsys.readouterr().out)
        command = port_control.list_port_records("COM4", source=_build_demo_fleet)

        # Assert
        assert exc.value.code == 0, "the flag succeeded"
        assert flag == command, "one record set, the in_use probe skipped in both"
        assert [record["in_use"] for record in flag] == [None], "no port was opened to probe it"

    @pytest.mark.rule("port-table-one-engine")
    def test_ports_prints_the_port_list_table_below_its_title(self, capsys):
        """--ports prints /port.list's header, rule and rows for the same fleet, with no title line."""
        # Arrange

        from termapy import cli_flags, port_control
        from termapy.plugins.views import TableView
        from termapy.port_control import _build_demo_fleet
        from termapy.port_format import PORT_TABLE_COLUMNS

        records = tuple(port_control.list_port_records("", source=_build_demo_fleet))
        view = TableView("Ports", "port", PORT_TABLE_COLUMNS, records)
        expected = [text for text, _ in view.lines(cli_flags._PIPED_ROW_WIDTH)[1:]]

        # Act
        with pytest.raises(SystemExit):
            cli_flags.run_ports(PortsArgs(ports="*", json=False), source=_build_demo_fleet)

        # Assert
        assert capsys.readouterr().out.splitlines() == expected, "the table /port.list prints"

    def test_ports_help_mentions_flag(self, capsys, monkeypatch):
        """--help documents the --ports flag."""
        # Arrange
        monkeypatch.setattr("sys.argv", ["termapy", "--help"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit):
            main()

        # Assert
        out = capsys.readouterr().out
        assert "--ports" in out, "--ports is in --help"


# -- --watch CLI flag (tricky: loop + KeyboardInterrupt) ---------------------


class TestWatchFlag:
    """Tests for --watch: event-line monitor with Ctrl+C exit."""

    def test_the_watch_flag_reaches_the_handler(self, monkeypatch):
        """argparse routes --watch to run_watch exactly once."""
        # Arrange -- the wiring half: argparse to run_watch, and nothing
        # more.  A recorder stands in for the handler because the real
        # one loops until interrupted, and the only lever that could stop
        # it from out here is time.sleep -- which is the SHARED module
        # object, so patching it reaches every thread in the process.  A
        # reader thread in a parallel test slept on it and took the
        # KeyboardInterrupt meant for this loop.
        from termapy import cli_flags

        monkeypatch.setattr("sys.argv", ["termapy", "--watch"])
        seen = []

        def _record(args, **kwargs):
            seen.append(args)
            raise SystemExit(0)  # the real handler always exits

        monkeypatch.setattr(cli_flags, "run_watch", _record)
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit) as exc:
            main()

        # Assert
        assert exc.value.code == 0, "--watch exits 0"
        assert len(seen) == 1, f"--watch dispatches to run_watch once; got {seen}"

    def test_watch_exits_cleanly_on_keyboard_interrupt(self, capsys, monkeypatch):
        """Ctrl+C ends the watch loop with exit 0 after the baseline is shown."""
        # Arrange -- the behavior half: drive the handler directly with a
        # fleet that raises on the second look, standing in for the
        # user's Ctrl+C.  The poll interval is set to zero rather than
        # patching time.sleep, which would be global.

        from termapy import cli_flags

        monkeypatch.setattr(cli_flags, "_WATCH_INTERVAL_S", 0)
        baseline = _synthetic_facts(
            ("COM3", "FTDI", "FTDI FT232R", "0403:6001", "ABC"),
        )
        looks = [0]

        def _snapshots():
            looks[0] += 1
            if looks[0] == 1:
                return baseline
            raise KeyboardInterrupt

        # Act
        with pytest.raises(SystemExit) as exc:
            cli_flags.run_watch(WatchPortsArgs(), source=_snapshots)

        # Assert
        out = capsys.readouterr().out
        assert exc.value.code == 0, "Ctrl+C exits 0"
        assert "monitoring 1 port" in out, "baseline banner printed"
        # Baseline rows have a blank event marker and the full state row.
        # State column shows "-" because fast-gather (used by --watch) skips
        # _check_in_use to keep the poll loop fast on multi-port systems.
        assert "COM3" in out, "baseline has COM3"
        assert "FTDI FT232R" in out, "baseline emits chip column"

    def test_watch_emits_add_and_remove_events(self, capsys, monkeypatch):
        """A changed snapshot emits a + line for the arrival and - for the loss."""
        # Arrange -- scripted sequence: baseline (1 port), then second
        # snapshot adds COM4 and removes COM3, then KeyboardInterrupt.

        from termapy import cli_flags

        baseline = _synthetic_facts(
            ("COM3", "FTDI", "FTDI FT232R", "0403:6001", "ABC"),
        )
        changed = _synthetic_facts(
            ("COM4", "FTDI", "FTDI FT230X", "0403:6015", "XYZ"),
        )
        call_count = [0]

        def _snapshots():
            call_count[0] += 1
            if call_count[0] == 1:
                return baseline
            if call_count[0] == 2:
                return changed
            raise KeyboardInterrupt

        # Zero the poll interval rather than patching time.sleep, which
        # is the shared module object and would reach other threads.
        monkeypatch.setattr(cli_flags, "_WATCH_INTERVAL_S", 0)

        # Act
        with pytest.raises(SystemExit):
            cli_flags.run_watch(WatchPortsArgs(), source=_snapshots)

        # Assert -- '+' marker line for COM4 add, '-' marker line for
        # COM3 remove.  The marker is the first non-timestamp char
        # on the line.
        out = capsys.readouterr().out
        added_marker = [line for line in out.splitlines() if "] +" in line and "COM4" in line]
        removed_marker = [line for line in out.splitlines() if "] -" in line and "COM3" in line]
        assert added_marker, f"expected a '+ COM4' marker line, got: {out!r}"
        assert removed_marker, f"expected a '- COM3' marker line, got: {out!r}"

    def test_watch_help_mentions_flag(self, capsys, monkeypatch):
        """--help documents the --watch flag."""
        # Arrange
        monkeypatch.setattr("sys.argv", ["termapy", "--help"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit):
            main()

        # Assert
        out = capsys.readouterr().out
        assert "--watch" in out, "--watch in --help"

    @pytest.mark.rule("watch-sessions-from-crumbs")
    def test_watch_sessions_reaches_its_handler_and_not_the_ports(self, monkeypatch):
        """--watch sessions dispatches to run_watch_sessions, never to the port watch."""
        # Arrange -- recorders, as for --watch: the real handlers loop until Ctrl+C.
        from termapy import cli_flags

        monkeypatch.setattr("sys.argv", ["termapy", "--watch", "sessions"])
        seen = []

        def _record(name):
            def _handler(args, **kwargs):
                seen.append(name)
                raise SystemExit(0)  # the real handlers always exit

            return _handler

        monkeypatch.setattr(cli_flags, "run_watch_sessions", _record("sessions"))
        monkeypatch.setattr(cli_flags, "run_watch", _record("ports"))
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit):
            main()

        # Assert
        assert seen == ["sessions"], "the session watch, once"

    def test_watch_takes_only_ports_or_sessions(self, capsys, monkeypatch):
        """--watch with any other word is a usage error naming the choices."""
        # Arrange
        monkeypatch.setattr("sys.argv", ["termapy", "--watch", "configs"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit) as exc:
            main()

        # Assert
        assert exc.value.code == 2, "a usage error"
        assert "sessions" in capsys.readouterr().err, "the error names the choices"


@pytest.mark.parametrize(
    ("argv", "error"),
    [
        (["--listen", "localhost"], "--listen needs --serve"),
        (["--version", "--serve", "DEMO"], "use --version or --serve, not both"),
        (["--bogus"], "unrecognized arguments: --bogus"),
    ],
)
def test_a_usage_error_is_its_line_and_a_pointer(argv, error, capsys, monkeypatch):
    """A command line that does not parse prints its error and where the flags are, never argparse's usage block."""
    # Arrange
    monkeypatch.setattr("sys.argv", ["termapy", *argv])
    from termapy.entry import main

    # Act
    with pytest.raises(SystemExit) as exc:
        main()

    # Assert
    actual = capsys.readouterr().err.splitlines()
    expected = [f"termapy: error: {error}", "(termapy --help lists every flag)"]
    assert exc.value.code == 2, "a usage error"
    assert actual == expected, "the error line alone, then the pointer"


# -- Architectural guarantee: CLI flags do not import Textual ---------------


class TestCliFreeOfTextual:
    """Importing termapy.entry must not transitively import Textual.

    Guards the performance promise: ``termapy --ports`` should pay
    pyserial's import cost and nothing more.  Regressions here mean a
    CLI one-shot would suddenly take 300+ms and load 40MB of Textual.
    """

    @pytest.mark.rule("ui-layer-textual")
    def test_entry_import_does_not_load_textual(self):
        """The entry point, the root of every CLI one-shot, stays Textual-free."""
        # Arrange -- subprocess isolates the import graph.
        import subprocess
        import sys as _sys

        # Act
        result = subprocess.run(
            [
                _sys.executable,
                "-c",
                "import termapy.entry; "
                "import sys; "
                "assert 'textual' not in sys.modules, "
                "    list(m for m in sys.modules if m.startswith('textual'))",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )

        # Assert
        assert result.returncode == 0, (
            f"importing termapy.entry loaded textual.\n"
            f"stdout: {result.stdout}\nstderr: {result.stderr}"
        )

    def test_cli_flags_import_does_not_load_textual(self):
        """The one-shot flag handlers import without pulling in Textual."""
        # Arrange
        import subprocess
        import sys as _sys

        # Act
        result = subprocess.run(
            [
                _sys.executable,
                "-c",
                "import termapy.cli_flags; import sys; assert 'textual' not in sys.modules",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )

        # Assert
        assert result.returncode == 0, (
            f"importing termapy.cli_flags loaded textual.\n"
            f"stdout: {result.stdout}\nstderr: {result.stderr}"
        )

    def test_port_format_import_does_not_load_textual(self):
        """The port table formatter imports without pulling in Textual."""
        # Arrange
        import subprocess
        import sys as _sys

        # Act
        result = subprocess.run(
            [
                _sys.executable,
                "-c",
                "import termapy.port_format; import sys; assert 'textual' not in sys.modules",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )

        # Assert
        assert result.returncode == 0, (
            f"importing termapy.port_format loaded textual.\n"
            f"stdout: {result.stdout}\nstderr: {result.stderr}"
        )


# The heavy imports a path must not pay for, and what each costs (measured
# 2026-10-17): a UI framework it never shows, or a library only another
# path needs.  elftools is wanted only by /sym.import of an ELF.
_HEAVY = (
    "textual",
    "prompt_toolkit",
    "rich",
    "importlib.metadata",
    "frist",
    "elftools",
    "logging",
)

# Libraries only a handler needs: the transfer engines and the host's facts.
# A plugin's module body runs at every start, so each is imported in its
# handler and no path loads it before that command runs.
_HANDLER_ONLY = (
    "yesterwind_xyzmodem",
    "asyncio",
    "termapy.vendor.xmodem",
    "termapy.vendor.ymodem",
    "termapy.zmodem_transport",
    "platform",
    "socket",
)

# What a raw port send (registry port-text-sends-raw) must not load: it reads
# a config, opens the port, sends one line and prints the answer, so the
# command system, the protocol package and every UI are dead weight.
_RAW_SEND_FORBIDDEN = (
    "termapy.plugins",
    "termapy.repl",
    "termapy.capture",
    "termapy.protocol",
    "textual",
    "prompt_toolkit",
    "pygments",
    "rich",
    "crcglot",
    "importlib.metadata",
)


# A stdout that says it is a terminal, as the probe's own pipe cannot: Windows
# has no pty, so this is how a test reaches the path a person at a terminal takes.
_AT_A_TERMINAL = (
    "import io\n"
    "class _Terminal(io.TextIOWrapper):\n"
    "    def isatty(self):\n"
    "        return True\n"
    "sys.stdout = _Terminal(sys.__stdout__.buffer, encoding='utf-8', errors='replace', line_buffering=True)\n"
)


def _loaded_after(
    *argv: str,
    cwd: Path,
    families: tuple[str, ...] = _HEAVY,
    fleet: bool = True,
    tty: bool = False,
) -> set[str]:
    """Run ``termapy <argv>`` in a subprocess; return which of ``families`` (``_HEAVY`` by default) it loaded.

    ``fleet`` hands the run the demo fleet (``TERMAPY_DEMO_FLEET``); False
    enumerates this machine's real ports.  ``tty`` runs it as if stdout were
    a terminal (``_AT_A_TERMINAL``).
    """
    body = (
        (_AT_A_TERMINAL if tty else "") + "sys.argv = ['termapy', *json.loads(sys.argv[1])]\n"
        "from termapy.entry import main\n"
        "try:\n"
        "    main()\n"
        "except SystemExit:\n"
        "    pass\n"
    )
    return _loaded_by(body, json.dumps(list(argv)), cwd=cwd, families=families, fleet=fleet)


def _loaded_by(
    body: str,
    argument: str,
    *,
    cwd: Path,
    families: tuple[str, ...] = _HEAVY,
    fleet: bool = True,
) -> set[str]:
    """Run ``body`` in a fresh interpreter, ``argument`` its ``sys.argv[1]``; return which of ``families`` it loaded.

    ``body`` runs after ``import json, sys``.  ``fleet`` as for ``_loaded_after``.
    """
    import os
    import subprocess
    import sys as _sys

    code = (
        "import json, sys\n" + body + f"heavy = {families!r}\n"
        "loaded = [family for family in heavy if any("
        "name == family or name.startswith(family + '.') for name in sys.modules)]\n"
        "sys.__stdout__.write('\\nLOADED=' + json.dumps(loaded) + '\\n')\n"
        # Flushed now: a stand-in terminal closes the shared buffer at exit.
        "sys.__stdout__.flush()\n"
    )
    env = {key: value for key, value in os.environ.items() if key != "TERMAPY_DEMO_FLEET"}
    if fleet:
        env["TERMAPY_DEMO_FLEET"] = "1"
    result = subprocess.run(
        [_sys.executable, "-c", code, argument],
        cwd=cwd,
        env=env,
        input="",
        capture_output=True,
        text=True,
        timeout=60,
    )
    marker = [line for line in result.stdout.splitlines() if line.startswith("LOADED=")]
    assert marker, f"the probe did not finish:\n{result.stdout}\n{result.stderr}"
    return set(json.loads(marker[-1][len("LOADED=") :]))


@pytest.mark.rule("flag-paths-light")
class TestPathsStayLight:
    """Each path loads only what it shows.

    The print-and-exit flags load no UI framework (``cli_flags``' contract)
    and neither ``importlib.metadata`` (no path needs it: the version is
    ``release.VERSION``) nor
    ``frist`` (only file ages need it) nor ``logging`` (the diagnostic log,
    which no flag opens, loads it at its first record); a CLI one-shot never builds a
    prompt, so it loads no prompt_toolkit.  Each was found loaded on
    2026-10-17, through a transitive import: Rich via ``termapy.markup``,
    frist via ``scripting``'s tables, metadata via ``entry``'s parser.
    A library only a handler needs (``_HANDLER_ONLY``) is imported in the
    handler, because a plugin's module body runs at every start: found
    2026-11-20, when a one-shot that printed a line imported asyncio for
    a ZMODEM transfer.
    """

    @pytest.mark.parametrize("flag", ["--ports", "--usb", "--alive", "--stop", "--help"])
    def test_print_and_exit_flags_load_nothing_heavy(self, tmp_path, flag):
        """--ports, --usb, --alive, --stop and --help load no UI framework, no metadata and no frist."""
        # Act
        actual = _loaded_after(flag, cwd=tmp_path)

        # Assert
        assert actual == set(), f"{flag} loaded {sorted(actual)}"

    def test_watch_sessions_looks_load_nothing_heavy(self, tmp_path):
        """--watch sessions' looks, at the breadcrumbs and a session's log, load nothing heavy.

        The watch runs until Ctrl+C, so the probe makes two of its looks
        itself, at a session it leaves for its own process; the flag's
        dispatch is ``entry``'s, which ``--alive`` covers.
        """
        # Arrange
        body = (
            "import os\n"
            "where = json.loads(sys.argv[1])\n"
            "os.environ['TERMAPY_STATE_DIR'] = where['state']\n"
            "from pathlib import Path\n"
            "from termapy import breadcrumbs, cli_flags\n"
            "from termapy.session_watch import SessionWatch\n"
            "log = Path(where['log'])\n"
            "log.write_text('', encoding='utf-8')\n"
            "path = breadcrumbs.crumb_path(os.getpid())\n"
            "path.parent.mkdir(parents=True)\n"
            "crumb = {'pid': os.getpid(), 'token': breadcrumbs.process_token(os.getpid()),\n"
            "         'started': '2026-11-30T09:00:00', 'frontend': 'cli', 'log': str(log)}\n"
            "path.write_text(json.dumps(crumb), encoding='utf-8')\n"
            "watch = SessionWatch('verbose')\n"
            "watch.baseline(breadcrumbs.read_running())\n"
            "with log.open('a', encoding='utf-8') as fh:\n"
            "    fh.write('[2026-11-30 09:00:01.000] > /app.ver\\n')\n"
            "assert any('/app.ver' in line for line in watch.poll(breadcrumbs.read_running()))\n"
        )
        where = {"state": str(tmp_path / "state"), "log": str(tmp_path / "rig.mcp.log")}

        # Act
        actual = _loaded_by(body, json.dumps(where), cwd=tmp_path)

        # Assert
        assert actual == set(), f"--watch sessions loaded {sorted(actual)}"

    def test_ports_on_this_machines_ports_loads_nothing_heavy(self, tmp_path):
        """--ports enumerating the real ports, no demo fleet, is as light as with one."""
        # Act
        actual = _loaded_after("--ports", cwd=tmp_path, fleet=False)

        # Assert
        assert actual == set(), f"--ports loaded {sorted(actual)}"

    def test_ports_at_a_terminal_loads_only_rich(self, tmp_path):
        """At a terminal --ports loads Rich for its color and nothing else heavy."""
        # Act
        actual = _loaded_after("--ports", cwd=tmp_path, tty=True)

        # Assert
        assert actual == {"rich"}, f"--ports at a terminal loaded {sorted(actual)}"

    def test_a_table_flags_width_at_a_terminal_loads_no_shutil(self, tmp_path):
        """At a terminal a table flag's width comes from COLUMNS and os, never shutil and its three compressors.

        Measured on the width alone: a library may load shutil on its own
        (argparse formatting its usage on Python 3.11, platformdirs' POSIX
        module), which the rule does not promise against.
        """
        # Arrange
        import os
        import subprocess
        import sys as _sys

        code = (
            "import json, sys\n" + _AT_A_TERMINAL + "from termapy import cli_flags\n"
            "before = 'shutil' in sys.modules\n"
            "cli_flags._table_row_width()\n"
            "sys.__stdout__.write('\\nSHUTIL=' + json.dumps([before, 'shutil' in sys.modules]) + '\\n')\n"
            "sys.__stdout__.flush()\n"
        )
        # No COLUMNS, so the width is asked of the terminal: the path that used shutil.
        env = {key: value for key, value in os.environ.items() if key != "COLUMNS"}

        # Act
        result = subprocess.run(
            [_sys.executable, "-c", code],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        marker = [line for line in result.stdout.splitlines() if line.startswith("SHUTIL=")]

        # Assert
        assert marker, f"the probe did not finish:\n{result.stdout}\n{result.stderr}"
        actual = json.loads(marker[-1][len("SHUTIL=") :])
        assert actual == [False, False], (
            "no shutil before the width (so the probe can see one) and none after"
        )

    def test_info_loads_only_rich(self, tmp_path):
        """--info loads Rich, to flatten the /port.chip page, and nothing else heavy."""
        # Act
        actual = _loaded_after("--info", cwd=tmp_path)

        # Assert
        assert actual == {"rich"}, f"--info loaded {sorted(actual)}"

    def test_check_loads_only_rich(self, tmp_path):
        """--check validates a config with none of the heavy imports but Rich, which checks echo_fmt's markup."""
        # Arrange
        cfg_path = tmp_path / "probe" / "probe.cfg"
        cfg_path.parent.mkdir()
        cfg_path.write_text(json.dumps({VERSION_KEY: CURRENT_CONFIG_VERSION}), encoding="utf-8")

        # Act
        actual = _loaded_after("--check", str(cfg_path), cwd=tmp_path)

        # Assert
        assert actual == {"rich"}, f"--check loaded {sorted(actual)}"

    def test_version_loads_nothing_heavy(self, tmp_path):
        """--version reads release.VERSION, so it loads no importlib.metadata and nothing else heavy."""
        # Act
        actual = _loaded_after("--version", cwd=tmp_path)

        # Assert
        assert actual == set(), f"--version loaded {sorted(actual)}"

    @pytest.mark.sw_loopback
    @pytest.mark.rule("port-text-sends-raw")
    def test_a_raw_port_send_loads_none_of_the_command_system(self, tmp_path):
        """termapy loop:// -e hello sends and reads with no plugin system, REPL, capture, protocol package, UI or crcglot loaded."""
        # Act
        actual = _loaded_after(
            "--cfg-dir",
            str(tmp_path),
            "loop://",
            "-e",
            "hello",
            cwd=tmp_path,
            families=_RAW_SEND_FORBIDDEN,
        )

        # Assert
        assert actual == set(), f"a raw port send loaded {sorted(actual)}"

    @pytest.mark.rule("flag-paths-light")
    def test_protocol_loads_no_code_generator(self):
        """Importing termapy.protocol loads no crcglot language module; codegen loads only its own."""
        # Arrange -- a subprocess isolates the import graph
        import subprocess
        import sys as _sys

        # Act
        result = subprocess.run(
            [
                _sys.executable,
                "-c",
                "import sys, termapy.protocol; "
                "print(sorted(m for m in sys.modules if m.startswith('crcglot.lang')))",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )

        # Assert
        assert result.stdout.strip() == "[]", (
            f"termapy.protocol loaded generators: {result.stdout}{result.stderr}"
        )

    @pytest.mark.sw_loopback
    def test_serve_loads_none_of_the_command_system(self, tmp_path):
        """--serve serves loading no plugin framework, REPL engine, UI, code generator or package metadata: a server needs none of the system."""
        import socket
        import subprocess
        import sys as _sys

        # Arrange -- a free TCP port; the probe waits until it answers, then
        # interrupts the server as Ctrl+C does and reports what had loaded.
        with socket.create_server(("127.0.0.1", 0)) as free:
            tcp_port = free.getsockname()[1]
        forbidden = (
            "termapy.plugins",
            "termapy.repl",
            "textual",
            "rich",
            "prompt_toolkit",
            "frist",
            "crcglot",
            "pygments",
            "mcp",
            "importlib.metadata",
        )
        code = (
            "import _thread, json, socket, sys, threading, time\n"
            f"sys.argv = ['termapy', '--serve', 'loop://={tcp_port}', '--listen', '127.0.0.1']\n"
            "def probe():\n"
            "    deadline = time.monotonic() + 30\n"
            "    while time.monotonic() < deadline:\n"
            "        try:\n"
            f"            socket.create_connection(('127.0.0.1', {tcp_port}), timeout=0.5).close()\n"
            "            break\n"
            "        except OSError:\n"
            "            time.sleep(0.02)\n"
            "    time.sleep(0.5)\n"
            "    _thread.interrupt_main()\n"
            "threading.Thread(target=probe, daemon=True).start()\n"
            "from termapy.entry import main\n"
            "try:\n"
            "    main()\n"
            "except (SystemExit, KeyboardInterrupt):\n"
            "    pass\n"
            f"families = {forbidden!r}\n"
            "loaded = [family for family in families if any("
            "name == family or name.startswith(family + '.') for name in sys.modules)]\n"
            "sys.__stdout__.write('\\nLOADED=' + json.dumps(loaded) + '\\n')\n"
        )

        # Act
        result = subprocess.run(
            [_sys.executable, "-c", code],
            cwd=tmp_path,
            env={**os.environ, "TERMAPY_STATE_DIR": str(tmp_path / "state")},
            capture_output=True,
            text=True,
            timeout=60,
        )

        # Assert
        marker = [line for line in result.stdout.splitlines() if line.startswith("LOADED=")]
        assert marker, f"the probe did not finish:\n{result.stdout}\n{result.stderr}"
        assert "->" in result.stdout, "the server listened and printed its banner"
        assert json.loads(marker[0].removeprefix("LOADED=")) == [], "nothing of the command system"

    @pytest.mark.parametrize(
        "tail", [["-e", "/print hi"], ["--json", "-e", "/print hi"], ["--run", "SCRIPT"]]
    )
    def test_cli_one_shot_loads_no_prompt(self, tmp_path, tail):
        """A one-shot, -e or --json -e or --run, never shows a prompt, so prompt_toolkit (and Textual) stay out."""
        # Arrange
        cfg_root = tmp_path / "cfg"
        cfg_root.mkdir()
        script = tmp_path / "hi.run"
        script.write_text("# Hi\n/print hi\n", encoding="utf-8")
        argv = [str(script) if word == "SCRIPT" else word for word in tail]

        # Act
        actual = _loaded_after("--cli", "--demo", "--cfg-dir", str(cfg_root), *argv, cwd=tmp_path)

        # Assert
        assert "prompt_toolkit" not in actual, "no prompt is built for -e"
        assert "textual" not in actual, "and the CLI never loads Textual"

    def test_cli_one_shot_loads_no_handler_library(self, tmp_path):
        """A --cli -e one-shot loads no library only a handler needs: the transfer engines and the host's facts wait for their command."""
        # Arrange
        cfg_root = tmp_path / "cfg"
        cfg_root.mkdir()

        # Act
        actual = _loaded_after(
            "--cli",
            "--demo",
            "--cfg-dir",
            str(cfg_root),
            "-e",
            "/print hi",
            cwd=tmp_path,
            families=(*_HANDLER_ONLY, "elftools"),
        )

        # Assert
        assert actual == set(), f"the one-shot loaded {sorted(actual)}"
        assert "elftools" not in actual, "the ELF reader loads only for an ELF import"


@pytest.mark.rule("history-one-mechanism")
class TestPlainFileHistory:
    """One history file per cfg, plain lines, read and written by history_nav for the TUI and CLI alike."""

    def test_store_appends_plain_line(self, tmp_path):
        """Entries are stored as bare lines, the TUI's format, with no timestamps."""
        # Arrange
        path = tmp_path / "dev.history"
        hist = PlainFileHistory(str(path))

        # Act
        hist.store_string("/port.list")
        hist.store_string("/term.send hello")

        # Assert -- no timestamps, no + prefixes: the TUI's exact format
        actual = path.read_text(encoding="utf-8")
        expected = "/port.list\n/term.send hello\n"
        assert actual == expected, "plain lines only"

    def test_load_yields_newest_first(self, tmp_path):
        """Loading reverses the file to newest first, as prompt_toolkit expects."""
        # Arrange -- a TUI-written file (plain lines, oldest first)
        path = tmp_path / "dev.history"
        path.write_text("first\nsecond\nthird\n", encoding="utf-8")

        # Act
        actual = list(PlainFileHistory(str(path)).load_history_strings())

        # Assert -- prompt_toolkit contract: newest first
        expected = ["third", "second", "first"]
        assert actual == expected, "reversed for prompt_toolkit"

    def test_a_repeated_line_is_one_entry_as_in_the_tui(self, tmp_path):
        """A line the prompt accepts twice is one entry, moved to the newest place, as the TUI keeps it."""
        # Arrange
        path = tmp_path / "dev.history"
        hist = PlainFileHistory(str(path))

        # Act -- prompt_toolkit's own call for each accepted line
        for line in ["/a", "/b", "/a", "/a"]:
            hist.append_string(line)

        # Assert
        assert hist.get_strings() == ["/b", "/a"], "deduped, newest last"
        assert path.read_text(encoding="utf-8") == "/b\n/a\n", "the file says the same"

    def test_each_prompt_sees_what_another_session_wrote(self, tmp_path):
        """The history is read again at every prompt, so a line written meanwhile is one Up away."""

        async def collect(hist: PlainFileHistory) -> list[str]:
            return [line async for line in hist.load()]

        # Arrange -- the CLI loaded its history, then another session entered a line
        path = tmp_path / "dev.history"
        hist = PlainFileHistory(str(path))
        hist.append_string("/mine")
        asyncio.run(collect(hist))
        with path.open("a", encoding="utf-8") as history:
            history.write("/theirs\n")

        # Act -- the next prompt loads again
        actual = asyncio.run(collect(hist))

        # Assert
        assert actual == ["/theirs", "/mine"], "the other session's line is the first Up"

    def test_missing_file_yields_nothing(self, tmp_path):
        """A missing history file loads as empty, not an error."""
        # Act
        actual = list(PlainFileHistory(str(tmp_path / "absent.history")).load_history_strings())

        # Assert
        assert actual == [], "no file, no history, no error"

    def test_multiline_input_flattened(self, tmp_path):
        """Embedded newlines become spaces so one entry stays one line."""
        # Arrange
        path = tmp_path / "dev.history"
        hist = PlainFileHistory(str(path))

        # Act -- plain-lines format cannot hold embedded newlines
        hist.store_string("line1\nline2")

        # Assert
        actual = path.read_text(encoding="utf-8")
        assert actual == "line1 line2\n", "newlines flattened to spaces"

    def test_tui_reads_cli_written_file_as_lines(self, tmp_path):
        """A CLI-written history reads back in the TUI as exactly its commands."""
        # Arrange -- CLI writes via PlainFileHistory
        path = tmp_path / "dev.history"
        hist = PlainFileHistory(str(path))
        hist.store_string("/run at_demo")
        hist.store_string("/ping")

        # Act -- the TUI loader is a plain splitlines() read
        actual = path.read_text(encoding="utf-8").splitlines()

        # Assert -- byte-level interop: TUI sees exactly the commands
        expected = ["/run at_demo", "/ping"]
        assert actual == expected, "TUI plain-lines loader sees CLI entries"


class TestWebFlag:
    """--web [[HOST:]PORT] chooses where the web server listens: this machine by default."""

    @pytest.mark.parametrize(
        ("argv", "expected"),
        [
            (["--web"], ("localhost", 8000)),
            (["--web", "9000"], ("localhost", 9000)),
            (["--web", "192.168.1.50"], ("192.168.1.50", 8000)),
            (["--web", "192.168.1.50:9000"], ("192.168.1.50", 9000)),
            (["--web", "fe80::1"], ("fe80::1", 8000)),
            (["--web", "[fe80::1]:9000"], ("fe80::1", 9000)),
            ([], None),
        ],
        ids=[
            "bare: this machine, the default port",
            "a port alone",
            "a network address, the default port",
            "address and port",
            "an IPv6 address",
            "an IPv6 address and port, bracketed",
            "no --web",
        ],
    )
    def test_the_address_reads_as_host_and_port(self, argv, expected):
        """Digits alone are a port; anything else is a host with an optional :PORT."""
        from termapy.entry import build_parser

        assert build_parser().parse_args(argv).web == expected

    @pytest.mark.parametrize(
        ("address", "reason"),
        [
            ("0.0.0.0", "give this machine's own address"),
            ("::", "give this machine's own address"),
            ("[::]:9000", "give this machine's own address"),
            ("0.0.0.0:9000", "give this machine's own address"),
            ("192.168.1.50:http", "Invalid port: http"),
            ("192.168.1.50:70000", "Invalid port: 70000"),
            (":9000", "Invalid address: :9000"),
        ],
    )
    def test_a_bad_address_is_refused_with_the_reason(self, address, reason, capsys):
        """A wildcard, a bad port or a missing host is a usage error that says what is wrong."""
        # Arrange
        from termapy.entry import build_parser

        # Act
        with pytest.raises(SystemExit) as exit_info:
            build_parser().parse_args(["--web", address])

        # Assert
        assert exit_info.value.code == 2, "a usage error"
        assert reason in capsys.readouterr().err


class TestWatchPortWidth:
    """Column widths: the port, mfg, description and chip floors grown to the fleet."""

    def test_floor_wins_over_short_devices(self):
        """Short port names never shrink the column below the floor."""
        # Arrange / Act -- explicit floor so the test is platform-free
        from termapy.cli_flags import _watch_port_width

        actual = _watch_port_width(["COM3", "COM10"], floor=6)

        # Assert
        assert actual == 6, "short names never shrink below the floor"

    def test_longest_device_wins_over_floor(self):
        """A device name longer than the floor sets the column width."""
        # Arrange / Act
        from termapy.cli_flags import _watch_port_width

        actual = _watch_port_width(["/dev/cu.Bluetooth-Incoming-Port", "/dev/ttyUSB0"], floor=6)

        # Assert
        expected = len("/dev/cu.Bluetooth-Incoming-Port")
        assert actual == expected, "fleet's longest name sets the width"

    def test_empty_fleet_gives_the_floor(self):
        """With no ports at start, the width is the floor so later rows pad."""
        # Arrange / Act -- watch can start with zero ports
        from termapy.cli_flags import _watch_port_width

        actual = _watch_port_width([], floor=32)

        # Assert
        assert actual == 32, "no ports -> floor, so later rows still pad"

    def test_mac_shaped_fleet_aligns_columns(self, capsys, monkeypatch):
        """Mixed-length macOS names pad to one width so later columns align."""
        # Arrange -- the reported defect: macOS device names vary wildly
        # in length (COMxxx never does), so the port column must be
        # padded to the fleet max or every later column drifts per row.

        from termapy import cli_flags

        fleet = _synthetic_facts(
            ("/dev/cu.Bluetooth-Incoming-Port", "-", "-", "0000:0000", "-"),
            ("/dev/cu.usbserial-BG03U7VT", "FTDI", "FTDI FT232R / FT245R", "0403:6001", "BG03U7VT"),
            ("/dev/cu.wlan-debug", "-", "-", "0000:0000", "-"),
        )
        monkeypatch.setattr(cli_flags, "_WATCH_INTERVAL_S", 0)
        looks = [0]

        def _snapshots():
            looks[0] += 1
            if looks[0] == 1:
                return fleet
            raise KeyboardInterrupt

        # Act
        with pytest.raises(SystemExit):
            cli_flags.run_watch(WatchPortsArgs(), source=_snapshots)

        # Assert -- every state row's post-port columns start at the SAME
        # offset.  The state column value is deterministic here ("-" or
        # "closed"), but the alignment claim is about position, so anchor
        # on the vid_pid column value, unique per row and present in all.
        out = capsys.readouterr().out
        # Match on the shown name: macOS shows ``usbserial-...`` for
        # ``/dev/cu.usbserial-...`` (port_short_name), Windows the path as is.
        from termapy.port_control import port_short_name

        shown = [port_short_name(f.device) for f in fleet]
        rows = [line for line in out.splitlines() if any(name in line for name in shown)]
        assert len(rows) == 3, "one state row per fleet port"
        vid_offsets = {
            row.find("0403:6001") if "0403:6001" in row else row.find("0000:0000") for row in rows
        }
        assert len(vid_offsets) == 1, (
            f"vid_pid column at one offset across rows; got {sorted(vid_offsets)}"
        )

    def test_late_long_arrival_grows_the_column(self, capsys, monkeypatch):
        """A long late arrival grows the column for all later rows; it never shrinks."""
        # Arrange -- baseline is one short name; snapshot 2 adds a much
        # longer one; snapshot 3 re-emits an event on the SHORT port
        # (open-state flip).  Grow-only width means the snapshot-3 row
        # must align with the long row, not with the baseline.

        from termapy import cli_flags

        short = _synthetic_facts(
            ("/dev/ttyUSB0", "FTDI", "FTDI FT232R", "0403:6001", "AAA"),
        )
        long_fleet = short + _synthetic_facts(
            ("/dev/cu.usbserial-VERYLONGNAME0123456789", "FTDI", "FTDI FT230X", "0403:6015", "BBB"),
        )
        flipped = [replace(facts, in_use="yes") for facts in long_fleet]
        monkeypatch.setattr(cli_flags, "_WATCH_INTERVAL_S", 0)
        snapshots = [short, long_fleet, flipped]
        looks = [0]

        def _feed():
            looks[0] += 1
            if looks[0] <= len(snapshots):
                return snapshots[looks[0] - 1]
            raise KeyboardInterrupt

        # Act
        with pytest.raises(SystemExit):
            cli_flags.run_watch(WatchPortsArgs(), source=_feed)

        # Assert -- rows printed AFTER the long arrival share one
        # vid_pid offset (grown width); the baseline row keeps its
        # smaller offset (append-only: the seam is expected).
        out = capsys.readouterr().out
        state_rows = [line for line in out.splitlines() if "0403:" in line]
        assert len(state_rows) >= 3, f"baseline + add + flip rows; got:\n{out}"
        baseline_offset = state_rows[0].index("0403:6001")
        grown_offsets = {row.index("0403:") for row in state_rows[1:]}
        assert len(grown_offsets) == 1, (
            f"post-growth rows share one offset; got {sorted(grown_offsets)}"
        )
        assert grown_offsets.pop() > baseline_offset, (
            "the seam: post-growth offset exceeds the baseline's"
        )

    def test_a_long_chip_name_widens_its_column(self, capsys, monkeypatch):
        """A chip or description longer than its floor widens the column, so every row stays aligned.

        Found 2026-10-31: the Pico and Espressif chip names are longer than
        the fixed CHIP width, and pushed the rest of their rows right.
        """
        # Arrange -- one chip name past the 32-column floor, one under it

        from termapy import cli_flags

        fleet = _synthetic_facts(
            ("COM5", "MSFT", "Raspberry Pi Pico MicroPython firmware", "2E8A:0005", "E665"),
            ("COM7", "FTDI", "FTDI FT232R / FT245R", "0403:6001", "BG03U7VTA"),
        )
        fleet[1].description = "A description far past the eighteen-column floor"
        monkeypatch.setattr(cli_flags, "_WATCH_INTERVAL_S", 0)
        looks = [0]

        def _snapshots():
            looks[0] += 1
            if looks[0] == 1:
                return fleet
            raise KeyboardInterrupt

        # Act
        with pytest.raises(SystemExit):
            cli_flags.run_watch(WatchPortsArgs(), source=_snapshots)

        # Assert -- anchor on the speed column, present in both rows
        out = capsys.readouterr().out
        rows = [line for line in out.splitlines() if "Full-Speed" in line]
        assert len(rows) == 2, f"one state row per port; got:\n{out}"
        offsets = {row.index("Full-Speed") for row in rows}
        assert len(offsets) == 1, f"SPEED starts at one offset on every row; got {sorted(offsets)}"

    def test_a_shorter_fleet_never_shrinks_a_column(self):
        """Grow-only: widths a session reached stay when only shorter cells are present."""
        # Arrange
        from termapy.cli_flags import _watch_widths

        wide = _watch_widths(_synthetic_facts(("COM5", "MSFT", "x" * 50, "2E8A:0005", "E665")))
        short_fleet = _synthetic_facts(("COM7", "FTDI", "FTDI FT232R", "0403:6001", "BG03"))

        # Act
        actual = _watch_widths(short_fleet, start=wide)["chip"]

        # Assert
        assert actual == 50, "the chip column keeps the width it grew to"


class TestDemoFlag:
    """``termapy --demo`` keeps the demo as the user left it, as ``/demo`` and ``termapy demo`` do."""

    def test_demo_keeps_a_change_to_the_demo_config(self, tmp_path):
        """A title saved in the demo config is still there at the next --demo; only /demo.force resets it."""
        # Arrange -- the first --demo writes the demo, then the user changes it
        cfg_root = tmp_path / "cfg"
        cfg_root.mkdir()
        first = TestNewFlag._run(
            tmp_path, "--cli", "--demo", "-e", "/print hi", env_cfg_dir=cfg_root
        )
        assert first.returncode == 0, f"the first --demo writes the demo: {first.stderr}"
        demo_cfg = cfg_root / "demo" / "demo.cfg"
        data = json.loads(demo_cfg.read_text(encoding="utf-8"))
        data["title"] = "my bench"
        demo_cfg.write_text(json.dumps(data), encoding="utf-8")

        # Act
        result = TestNewFlag._run(
            tmp_path, "--cli", "--demo", "-e", "/cfg title", env_cfg_dir=cfg_root
        )

        # Assert
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "my bench", "the second --demo kept the user's title"


class TestNewFlag:
    """``termapy --new NAME PORT [SETTING ...]`` end to end, through main() in a subprocess.

    The process runs in ``tmp_path`` with no ``TERMAPY_CFG_DIR``, so the
    config lands where a user's would: a new ``./termapy_cfg`` in the
    current folder.  ``-e /app.ver`` stands in for the frontend: it loads
    the new config and exits without opening the port, which no TUI can
    do in a test.  ``--check`` takes no ``--new`` (registry
    ``cli-modes-one-table``), so a check of the new config is its own run.
    """

    @staticmethod
    def _run(cwd: Path, *argv: str, env_cfg_dir: Path | None = None):
        """Run ``termapy <argv>`` in ``cwd`` with stdin a pipe, not a terminal."""
        import os
        import subprocess
        import sys as _sys

        env = {key: value for key, value in os.environ.items() if key != "TERMAPY_CFG_DIR"}
        if env_cfg_dir is not None:
            env["TERMAPY_CFG_DIR"] = str(env_cfg_dir)
        return subprocess.run(
            [
                _sys.executable,
                "-c",
                f"import sys; sys.argv = ['termapy', *{list(argv)!r}]; "
                "from termapy.entry import main; main()",
            ],
            cwd=cwd,
            env=env,
            input="",
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_new_creates_a_project_config_that_loads(self, tmp_path):
        """--new makes ./termapy_cfg/NAME/NAME.cfg from the settings, and the config passes --check."""
        # Act
        result = self._run(tmp_path, "--new", "mydev", "COM9", "9600", "E71", "-e", "/app.ver")
        check = self._run(tmp_path, "--check", "mydev")

        # Assert
        cfg_path = tmp_path / "termapy_cfg" / "mydev" / "mydev.cfg"
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert result.returncode == 0, result.stderr
        assert json.loads(check.stdout) == {"status": "ok"}, "the new config passes --check"
        assert data["title"] == "mydev"
        assert data["serial"]["port"] == "COM9"
        assert data["serial"]["baud_rate"] == 9600
        assert (data["serial"]["parity"], data["serial"]["byte_size"]) == ("E", 7)
        assert data["auto_connect"] is True, "--new starts connected"
        assert (cfg_path.parent / ".gitignore").is_file(), "the folder is set up like any config"

    def test_new_with_only_a_port_takes_the_defaults(self, tmp_path):
        """Baud and frame left off are 115200 8N1."""
        # Act
        result = self._run(tmp_path, "--new", "mydev", "COM9", "-e", "/app.ver")

        # Assert
        cfg_path = tmp_path / "termapy_cfg" / "mydev" / "mydev.cfg"
        serial_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))["serial"]
        assert result.returncode == 0, result.stderr
        assert (serial_cfg["baud_rate"], serial_cfg["parity"], serial_cfg["byte_size"]) == (
            115200,
            "N",
            8,
        )

    def test_existing_config_without_a_terminal_is_not_changed(self, tmp_path):
        """With stdin a pipe there is no one to ask, so the answer is no: exit 1, nothing changed."""
        # Arrange
        self._run(tmp_path, "--new", "mydev", "COM9", "-e", "/app.ver")
        cfg_path = tmp_path / "termapy_cfg" / "mydev" / "mydev.cfg"
        before = cfg_path.read_text(encoding="utf-8")

        # Act
        result = self._run(tmp_path, "--new", "mydev", "COM4", "-e", "/app.ver")

        # Assert
        assert result.returncode == 1
        assert "Overwrite mydev.cfg?" in result.stderr, "the question is shown, with its answer"
        assert cfg_path.read_text(encoding="utf-8") == before, "the config is untouched"

    def test_new_without_a_port_is_a_usage_error(self, tmp_path):
        """Settings with no port exit 2 and create nothing."""
        # Act
        result = self._run(tmp_path, "--new", "mydev", "115200", "8N1")

        # Assert
        assert result.returncode == 2
        assert "A port is required" in result.stderr
        assert not (tmp_path / "termapy_cfg").exists(), "nothing is created"

    def test_new_with_a_positional_config_is_a_usage_error(self, tmp_path):
        """--new names its own config, so a second one on the line exits 2."""
        # Act
        result = self._run(tmp_path, "other.cfg", "--new", "mydev", "COM9")

        # Assert
        assert result.returncode == 2
        assert "use other.cfg or --new to name the config, not both" in result.stderr

    def test_cfg_dir_from_the_environment_wins(self, tmp_path):
        """TERMAPY_CFG_DIR is where the config goes when it is set, as for any config."""
        # Arrange
        cfg_root = tmp_path / "configs"
        cfg_root.mkdir()

        # Act
        result = self._run(
            tmp_path, "--new", "mydev", "COM9", "-e", "/app.ver", env_cfg_dir=cfg_root
        )

        # Assert
        assert result.returncode == 0, result.stderr
        assert (cfg_root / "mydev" / "mydev.cfg").is_file(), "created under TERMAPY_CFG_DIR"
        assert not (tmp_path / "termapy_cfg").exists(), "no ./termapy_cfg when an override is set"


class TestCfgNewCommand:
    """``/cfg.new NAME PORT [SETTING ...]`` in the CLI: creates where /cfg.list looks, asks first.

    Driven through ``--cli -e`` in a subprocess, whose piped stdin is no
    terminal: the overwrite question is answered by ``--yes``, or No.
    """

    @staticmethod
    def _run(cfg_root: Path, command: str, *flags: str):
        """Run one command in a ``--demo`` session over ``cfg_root``, with ``flags`` (``--yes``) on the line.

        ``--demo`` gives the session a config that connects, so the one-shot
        reaches the command whatever else is in the folder.
        """
        import subprocess
        import sys as _sys

        return subprocess.run(
            [
                _sys.executable,
                "-c",
                "import sys; "
                f"sys.argv = ['termapy', '--cli', '--demo', '--cfg-dir', {str(cfg_root)!r}, "
                f"*{list(flags)!r}, '-e', {command!r}]; "
                "from termapy.entry import main; main()",
            ],
            input="",
            capture_output=True,
            text=True,
            timeout=30,
        )

    @staticmethod
    def _existing(cfg_root: Path) -> tuple[Path, Path]:
        """A config ``mydev`` with a run script beside its .cfg."""
        cfg_path = cfg_root / "mydev" / "mydev.cfg"
        (cfg_path.parent / "run").mkdir(parents=True)
        cfg_path.write_text(json.dumps({"title": "old"}), encoding="utf-8")
        script = cfg_path.parent / "run" / "x.run"
        script.write_text("/print hi\n", encoding="utf-8")
        return cfg_path, script

    def test_cfg_new_creates_the_config_and_does_not_load_it(self, tmp_path):
        """/cfg.new writes NAME/NAME.cfg from /port.connect's settings and reports it."""
        # Act
        result = self._run(tmp_path, "/cfg.new mydev COM9 9600 E71")

        # Assert
        data = json.loads((tmp_path / "mydev" / "mydev.cfg").read_text(encoding="utf-8"))
        assert result.returncode == 0, result.stdout + result.stderr
        assert "Created config mydev." in result.stdout
        assert data["title"] == "mydev"
        assert (data["serial"]["port"], data["serial"]["baud_rate"]) == ("COM9", 9600)
        assert data["auto_connect"] is True, "a named port connects on load"

    @pytest.mark.rule("config-created-once")
    def test_cfg_new_yes_replaces_the_cfg_and_keeps_the_scripts(self, tmp_path):
        """A yes to the question, by --yes, replaces mydev.cfg; the run script stays."""
        # Arrange
        cfg_path, script = self._existing(tmp_path)

        # Act
        result = self._run(tmp_path, "/cfg.new mydev COM9", "--yes")

        # Assert
        assert result.returncode == 0, result.stdout + result.stderr
        assert "Overwrite mydev.cfg? Other files are kept." in result.stdout, "the shared question"
        assert json.loads(cfg_path.read_text(encoding="utf-8"))["title"] == "mydev"
        assert script.is_file(), "the run script is kept"

    @pytest.mark.rule("config-created-once")
    def test_cfg_new_no_changes_nothing_and_fails(self, tmp_path):
        """No terminal to answer and no --yes is a no: the config is as it was and the command fails."""
        # Arrange
        cfg_path, _ = self._existing(tmp_path)

        # Act
        result = self._run(tmp_path, "/cfg.new mydev COM9")

        # Assert
        assert result.returncode == 1
        assert "Config not changed: mydev" in result.stdout
        assert json.loads(cfg_path.read_text(encoding="utf-8"))["title"] == "old"

    def test_cfg_new_without_a_port_fails(self, tmp_path):
        """Settings with no port are refused and nothing is created."""
        # Act
        result = self._run(tmp_path, "/cfg.new mydev 115200 8N1")

        # Assert
        assert result.returncode == 1
        assert "A port is required" in result.stdout
        assert not (tmp_path / "mydev").exists(), "nothing is created"


class TestCfgDeleteAndRename:
    """``/cfg.delete`` and ``/cfg.rename`` in a CLI ``--demo`` session, where demo is the active config."""

    _run = staticmethod(TestCfgNewCommand._run)

    @staticmethod
    def _other(cfg_root: Path) -> Path:
        """A second config, ``other``, with a run script."""
        cfg_path = cfg_root / "other" / "other.cfg"
        (cfg_path.parent / "run").mkdir(parents=True)
        cfg_path.write_text(json.dumps({"title": "other"}), encoding="utf-8")
        (cfg_path.parent / "run" / "x.run").write_text("/print hi\n", encoding="utf-8")
        return cfg_path

    @pytest.mark.rule("config-deleted-once")
    def test_cfg_delete_yes_removes_the_whole_folder(self, tmp_path):
        """A yes, by --yes, deletes other/ with its run script, and says how much went."""
        # Arrange
        cfg_path = self._other(tmp_path)

        # Act
        result = self._run(tmp_path, "/cfg.delete other", "--yes")

        # Assert
        assert result.returncode == 0, result.stdout + result.stderr
        assert "Delete config 'other' and its folder" in result.stdout, "the shared question"
        assert "Deleted config other (2 files)." in result.stdout
        assert not cfg_path.parent.exists(), "the folder is gone"

    @pytest.mark.rule("config-deleted-once")
    def test_cfg_delete_no_keeps_the_config(self, tmp_path):
        """No one to answer and no --yes keeps everything, and the command fails."""
        # Arrange
        cfg_path = self._other(tmp_path)

        # Act
        result = self._run(tmp_path, "/cfg.delete other")

        # Assert
        assert result.returncode == 1
        assert "Config not deleted: other" in result.stdout
        assert cfg_path.is_file(), "the config is kept"

    @pytest.mark.rule("config-deleted-once")
    @pytest.mark.rule("ask-at-a-terminal")
    def test_cfg_delete_under_no_keeps_the_config_and_says_so(self, tmp_path):
        """--no answers the delete question no in the transcript, with no stderr note, and the config stays."""
        # Arrange
        cfg_path = self._other(tmp_path)

        # Act
        result = self._run(tmp_path, "/cfg.delete other", "--no")

        # Assert
        assert result.returncode == 1, "a declined delete fails"
        assert "Delete config 'other' and its folder" in result.stdout, "the shared question"
        assert "[y/N] n (--no)" in result.stdout, "the answer shown as typed"
        assert "No terminal to answer on" not in result.stderr, (
            "an answer was given, none was missing"
        )
        assert cfg_path.is_file(), "the config is kept"

    @pytest.mark.rule("config-deleted-once")
    def test_cfg_delete_of_the_active_config_leaves_no_config_loaded(self, tmp_path):
        """The session's own config goes too, after the yes: the session is left with none, as a start that finds none."""
        # Act
        result = self._run(tmp_path, "/cfg.delete demo", "--yes")

        # Assert
        assert result.returncode == 0, result.stdout + result.stderr
        assert "Delete config 'demo' and its folder" in result.stdout, "the shared question"
        assert "Deleted config demo" in result.stdout, "the deletion is reported"
        assert STATE_MESSAGES["config_loaded"] in result.stdout, "and that no config is loaded"
        assert not (tmp_path / "demo").exists(), "nothing of the session recreated the folder"

    def test_cfg_rename_moves_folder_and_file(self, tmp_path):
        """/cfg.rename takes other/other.cfg to renamed/renamed.cfg, run script included."""
        # Arrange
        self._other(tmp_path)

        # Act
        result = self._run(tmp_path, "/cfg.rename other renamed")

        # Assert
        assert result.returncode == 0, result.stdout + result.stderr
        assert "Renamed config: other -> renamed" in result.stdout
        assert (tmp_path / "renamed" / "renamed.cfg").is_file()
        assert (tmp_path / "renamed" / "run" / "x.run").is_file(), "the folder moved whole"
        assert not (tmp_path / "other").exists()

    def test_cfg_rename_never_overwrites(self, tmp_path):
        """Renaming onto an existing config fails and both stay as they were."""
        # Arrange
        cfg_path = self._other(tmp_path)

        # Act
        result = self._run(tmp_path, "/cfg.rename other demo")

        # Assert
        assert result.returncode == 1
        assert "Rename failed: Config already exists: demo" in result.stdout
        assert cfg_path.is_file(), "other is untouched"

    @pytest.mark.rule("config-deleted-once")
    def test_cfg_rename_of_the_active_config_loads_it_under_the_new_name(self, tmp_path):
        """The session's own config moves, folder and all, and the session loads it under the new name."""
        # Act
        result = self._run(tmp_path, "/cfg.rename demo bench")

        # Assert
        assert result.returncode == 0, result.stdout + result.stderr
        assert "Renamed config: demo -> bench" in result.stdout
        assert "Loaded config: bench" in result.stdout, "the session follows it"
        assert (tmp_path / "bench" / "bench.cfg").is_file(), "the config moved"
        assert not (tmp_path / "demo").exists(), "nothing of the session stayed behind in demo/"


@pytest.mark.rule("table-fits-the-frontend")
class TestOutputWidth:
    """The CLI tells dispatch how wide a table row may be."""

    def test_a_named_width_less_the_gutter(self):
        """--term-width 60 leaves 58 columns for a row: the console's width less the two-space indent."""
        from termapy.defaults import default_cfg

        terminal = CLITerminal(default_cfg(), "", no_color=True, term_width=60, zero_config=True)
        assert terminal.ctx.io.width() == 58

    def test_a_pipe_has_no_width(self):
        """With no --term-width and stdout not a terminal (as under pytest), a table shows every column."""
        from termapy.defaults import default_cfg

        terminal = CLITerminal(default_cfg(), "", no_color=True, zero_config=True)
        assert terminal.ctx.io.width() is None


class TestNoOpSaysSo:
    """A CLI command with nothing to do says so and still succeeds, so a script for another frontend runs."""

    @pytest.mark.rule("noop-says-so")
    @pytest.mark.parametrize(
        ("line", "said", "value"),
        [
            ("/app.cli", "Already in the CLI.", "cli"),
            ("/cap.stop", "No capture running.", 0),
            ("/find.clear", "No search to clear.", "closed"),
            ("/term.log a note", "No session log here: nothing written.", ""),
        ],
    )
    def test_a_no_op_says_so_and_succeeds(self, cli, capsys, line, said, value):
        """Each answers with one line saying nothing happened, never a blank success."""
        # Act
        result = cli.repl.dispatch_full(line)

        # Assert
        assert (result.success, result.value) == (True, value), result.error
        assert said in capsys.readouterr().out, "the line says nothing happened"

    @pytest.mark.rule("noop-says-so")
    def test_cap_stop_answers_with_what_the_capture_wrote(self, cli, tmp_path, capsys):
        """/cap.stop's value is the bytes written and its data the file and lines; stopped again, it says none runs."""
        # Arrange -- a text capture of two lines
        cap_path = tmp_path / "cap.txt"
        assert cli._start_capture(path=cap_path, file_mode="w", mode="text", duration=5.0)
        cli.capture.feed_text(["one", "two"])

        # Act
        first = cli.repl.dispatch_full("/cap.stop")
        capsys.readouterr()
        second = cli.repl.dispatch_full("/cap.stop")

        # Assert
        assert first.value == cap_path.stat().st_size, "the value is the bytes on disk"
        assert (first.data["path"], first.data["lines"]) == (str(cap_path), 2), (
            "the file and its lines"
        )
        assert (second.success, second.value) == (True, 0), "a second stop finds none running"
        assert "No capture running." in capsys.readouterr().out, "and says so"

    @pytest.mark.rule("json-is-a-shape")
    def test_cap_stop_prints_its_line_once_as_its_answer(self, cli, tmp_path, capsys):
        """/cap.stop prints the completion line once, as its answer, not a second time on the host's status."""
        # Arrange
        cap_path = tmp_path / "cap.txt"
        assert cli._start_capture(path=cap_path, file_mode="w", mode="text", duration=5.0)
        cli.capture.feed_text(["one"])
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("/cap.stop")

        # Assert
        actual = capsys.readouterr().out.count("Capture complete")
        assert actual == 1, "the command's answer, and no host line beside it"

    @pytest.mark.rule("json-is-a-shape")
    def test_cap_stop_json_holds_its_line_in_the_envelope(self, cli, tmp_path, capsys):
        """Under --json the completion line is in output_lines and nothing prints outside the envelope."""
        # Arrange
        cap_path = tmp_path / "cap.txt"
        assert cli._start_capture(path=cap_path, file_mode="w", mode="text", duration=5.0)
        cli.capture.feed_text(["one"])
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("/cap.stop --json")

        # Assert -- the whole of stdout parses as the one object
        envelope = json.loads(capsys.readouterr().out)
        assert envelope["value"] == cap_path.stat().st_size, "the value is the bytes"
        assert any("Capture complete" in line for line in envelope["output_lines"]), (
            "the completion line rides inside the envelope"
        )

    @pytest.mark.rule("json-is-a-shape")
    def test_cap_stop_silent_prints_nothing(self, cli, tmp_path, capsys):
        """--silent stops the capture and prints nothing, the completion line included."""
        # Arrange
        cap_path = tmp_path / "cap.txt"
        assert cli._start_capture(path=cap_path, file_mode="w", mode="text", duration=5.0)
        cli.capture.feed_text(["one"])
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/cap.stop --silent")

        # Assert
        assert (result.success, cli.capture.active) == (True, False), "the capture stopped"
        assert capsys.readouterr().out == "", "the level silences the answer"


@pytest.mark.rule("serve-listen-named")
class TestServeFlags:
    """--serve's grammar at the parser: --listen's address, and what --serve stands beside."""

    @pytest.mark.parametrize(
        ("address", "message"),
        [
            ("0.0.0.0", "0.0.0.0 listens everywhere but gives a client no address to name"),
            ("::", ":: listens everywhere but gives a client no address to name"),
            ("::0", "::0 listens everywhere but gives a client no address to name"),
            ("0000::", "0000:: listens everywhere but gives a client no address to name"),
            (
                "::ffff:0.0.0.0",
                "::ffff:0.0.0.0 listens everywhere but gives a client no address to name",
            ),
            ("192.168.1.57:2217", "192.168.1.57:2217 names a TCP port"),
        ],
    )
    def test_listen_refuses_a_wildcard_and_a_port(self, address, message, capsys, monkeypatch):
        """--listen takes one address a client can name: a wildcard and a HOST:PORT are usage errors."""
        # Arrange
        monkeypatch.setattr("sys.argv", ["termapy", "--serve", "DEMO", "--listen", address])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit) as exc:
            main()

        # Assert
        assert exc.value.code == 2, "argparse's usage exit"
        assert message in capsys.readouterr().err

    def test_serve_needs_listen_and_lists_the_addresses(self, capsys, monkeypatch):
        """With no --listen nothing is guessed: a usage error lists the addresses to name, localhost first."""
        # Arrange
        monkeypatch.setattr("sys.argv", ["termapy", "--serve", "DEMO"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit) as exc:
            main()

        # Assert
        err = capsys.readouterr().err
        assert exc.value.code == 2, "argparse's usage exit, before anything listens"
        assert "--serve needs --listen, the address clients connect to:" in err
        assert "--listen localhost" in err and "this machine only" in err, "localhost is a choice"
        assert "e.g. termapy --serve DEMO --listen " in err, "an example with the user's own ports"

    def test_a_bare_serve_lists_the_ports_to_share(self, capsys, monkeypatch):
        """--serve with no port names the ports there are to pick from, and DEMO."""
        # Arrange
        monkeypatch.setattr("sys.argv", ["termapy", "--serve", "--listen", "localhost"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit) as exc:
            main()

        # Assert
        err = capsys.readouterr().err
        assert exc.value.code == 2, "argparse's usage exit"
        assert "--serve needs a port to share: " in err and "or DEMO, the simulator" in err

    @pytest.mark.rule("serve-detaches")
    def test_detach_needs_serve(self, capsys, monkeypatch):
        """--detach alone is a usage error: it is how --serve runs in the background."""
        # Arrange
        monkeypatch.setattr("sys.argv", ["termapy", "--detach"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit) as exc:
            main()

        # Assert
        assert exc.value.code == 2
        assert "--detach needs --serve" in capsys.readouterr().err

    def test_listen_needs_serve(self, capsys, monkeypatch):
        """--listen alone is a usage error: it is where --serve listens."""
        # Arrange
        monkeypatch.setattr("sys.argv", ["termapy", "--listen", "192.168.1.57"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit) as exc:
            main()

        # Assert
        assert exc.value.code == 2
        assert "--listen needs --serve" in capsys.readouterr().err

    @pytest.mark.parametrize(
        ("extra", "expected"),
        [
            (["--demo"], "--serve takes no --demo"),
            (["--cli"], "use --cli or --serve, not both"),
            (["-e", "/print", "hi"], "use -e or --serve, not both"),
        ],
    )
    def test_serve_stands_alone(self, extra, expected, capsys, monkeypatch):
        """--serve runs no session, so a session flag beside it is a usage error naming that flag."""
        # Arrange
        monkeypatch.setattr("sys.argv", ["termapy", "--serve", "DEMO", *extra])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit) as exc:
            main()

        # Assert
        assert exc.value.code == 2
        assert expected in capsys.readouterr().err

    def test_a_bad_entry_is_a_usage_error(self, capsys, monkeypatch):
        """An entry parse_entries refuses is reported as argparse reports a bad flag, before any port opens."""
        # Arrange
        monkeypatch.setattr("sys.argv", ["termapy", "--serve", "COM3=2300", "COM4=2300"])
        from termapy.entry import main

        # Act
        with pytest.raises(SystemExit) as exc:
            main()

        # Assert
        assert exc.value.code == 2
        assert "--serve: TCP port named twice: 2300" in capsys.readouterr().err


def _free_tcp_port() -> int:
    """A TCP port nothing on this machine listens on, for a server a test starts."""
    import socket

    with socket.create_server(("127.0.0.1", 0)) as probe:
        return probe.getsockname()[1]


@pytest.mark.rule("serve-detaches")
@pytest.mark.slow  # a --serve process
class TestServeDetach:
    """--serve --detach starts the server as a process of its own and returns once it listens."""

    @pytest.fixture
    def isolated(self, tmp_path, monkeypatch) -> dict[str, str]:
        """The child's breadcrumbs and logs in this test's folder, and this process reading the same ones."""
        state, diag = tmp_path / "state", tmp_path / "diag"
        monkeypatch.setenv("TERMAPY_STATE_DIR", str(state))
        monkeypatch.setenv("TERMAPY_DIAG_DIR", str(diag))
        return {**os.environ, "TERMAPY_STATE_DIR": str(state), "TERMAPY_DIAG_DIR": str(diag)}

    @pytest.mark.sw_loopback
    def test_it_returns_once_the_server_listens_and_stop_serve_stops_it(self, isolated, tmp_path):
        """The command exits 0 naming the PID, the URL and the output file; the server answers, writes there, and leaves when asked."""
        import socket
        import subprocess
        import sys as _sys

        from termapy import breadcrumbs

        # Arrange
        tcp_port = _free_tcp_port()
        command = [_sys.executable, "-m", "termapy", "--serve", f"loop://={tcp_port}"]
        command += ["--listen", "127.0.0.1", "--detach"]

        try:
            # Act
            started = subprocess.run(
                command, env=isolated, capture_output=True, text=True, timeout=60
            )
            answered = socket.create_connection(("127.0.0.1", tcp_port), timeout=2)
            answered.close()
            outcome = breadcrumbs.stop_sessions(
                breadcrumbs.select(breadcrumbs.read_running(), "serve")
            )

            # Assert
            assert started.returncode == 0, started.stderr
            assert "running in the background, PID" in started.stdout
            assert f"rfc2217://127.0.0.1:{tcp_port}" in started.stdout, "where a client connects"
            output = next((tmp_path / "diag").glob("*-serve*.log"))
            assert str(output) in started.stdout, "the output file is named"
            if _sys.platform != "win32":
                # Renamed for the server's PID, so the diag log prune keeps it
                # while the server runs; Windows keeps an open file's name.
                from termapy import diag_log

                assert diag_log._pid_of(output) is not None, output.name
            assert len(outcome.left) == 1 and not outcome.refused, "it left when asked"
            assert "termapy --serve (prototype)" in output.read_text(encoding="utf-8"), (
                "its banner went to the file"
            )
            with pytest.raises(OSError):
                socket.create_connection(("127.0.0.1", tcp_port), timeout=0.5)
        finally:
            for crumb in breadcrumbs.read_running():
                if crumb.frontend == "serve":
                    try:
                        os.kill(crumb.pid, 15)
                    except OSError:
                        pass

    def test_a_server_that_cannot_start_says_why(self, isolated):
        """A port that will not open: the server's own reason is printed and its exit code returned, nothing left running."""
        import subprocess
        import sys as _sys

        from termapy import breadcrumbs

        # Act
        started = subprocess.run(
            [
                _sys.executable,
                "-m",
                "termapy",
                "--serve",
                f"nosuchport={_free_tcp_port()}",
                "--listen",
                "127.0.0.1",
                "--detach",
            ],
            env=isolated,
            capture_output=True,
            text=True,
            timeout=60,
        )

        # Assert
        assert started.returncode == 1
        assert "Cannot open nosuchport" in started.stderr, "the server's own reason"
        assert "stopped as it started (exit 1)" in started.stderr
        assert [crumb for crumb in breadcrumbs.read_running() if crumb.frontend == "serve"] == []


class TestJsonOnMachineFlags:
    """--json makes every machine flag's answer JSON, as the --help group header says."""

    @staticmethod
    def _main(monkeypatch, *argv: str) -> int:
        monkeypatch.setattr("sys.argv", ["termapy", *argv])
        from termapy.entry import main

        with pytest.raises(SystemExit) as exc:
            main()
        return int(exc.value.code or 0)

    @pytest.mark.rule("json-flag-reaches-the-command")
    def test_info_json_is_the_port_record(self, capsys, monkeypatch):
        """--info PORT --json prints the page's record, /port.chip --json's data."""
        # Arrange
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")

        # Act
        code = self._main(monkeypatch, "--info", "COM3", "--json")

        # Assert
        record = json.loads(capsys.readouterr().out)
        assert (code, record["device"]) == (0, "COM3")

    @pytest.mark.rule("data-structured-twin")
    def test_info_json_is_the_ports_record_and_more_typed_facts(self, capsys, monkeypatch):
        """--info COM3 --json has every --ports --json fact under the same name and value, and its numbers as numbers."""
        # Arrange
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        self._main(monkeypatch, "--ports", "COM3", "--json")
        expected = json.loads(capsys.readouterr().out)[0]

        # Act
        self._main(monkeypatch, "--info", "COM3", "--json")
        record = json.loads(capsys.readouterr().out)

        # Assert
        actual = {key: record[key] for key in expected}
        assert actual == expected, "one name and one value per fact in both documents"
        assert record["max_baud_rate"] == 3_000_000, "a number, not '3,000,000 baud'"
        assert (record["vid"], record["pid"]) == (0x0403, 0x6001), "the USB ids as numbers"

    @pytest.mark.rule("data-structured-twin")
    def test_info_json_says_in_use_as_a_bool(self, capsys, monkeypatch):
        """--info DEMO --json probes the simulator: in_use is false, not "no", and the unknown facts are null."""
        # Act
        code = self._main(monkeypatch, "--info", "DEMO", "--json")

        # Assert
        record = json.loads(capsys.readouterr().out)
        assert (code, record["in_use"], record["permissions"]) == (0, False, "ok")
        actual = [record[key] for key in ("vid_pid", "speed", "max_baud_rate", "latency_timer_ms")]
        assert actual == [None, None, None, None], "a simulator has no USB facts: null, not text"

    @pytest.mark.rule("json-flag-reaches-the-command")
    def test_info_json_miss_keeps_stdout_empty(self, capsys, monkeypatch):
        """--info of an absent port with --json exits 1 with the problem on stderr, nothing on stdout."""
        # Arrange
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")

        # Act
        code = self._main(monkeypatch, "--info", "COM99", "--json")

        # Assert
        captured = capsys.readouterr()
        assert (code, captured.out) == (1, ""), "stdout stays JSON-only"
        assert "COM99" in captured.err, "the problem names the port"

    @pytest.mark.rule("json-flag-reaches-the-command")
    def test_alive_json_is_the_session_list(self, capsys, monkeypatch, tmp_path):
        """--alive --json prints the session records as a list, empty when nothing runs."""
        # Arrange
        monkeypatch.setenv("TERMAPY_STATE_DIR", str(tmp_path))

        # Act
        code = self._main(monkeypatch, "--alive", "--json")

        # Assert
        assert (code, json.loads(capsys.readouterr().out)) == (0, [])

    @pytest.mark.rule("json-flag-reaches-the-command")
    def test_version_json_names_the_version(self, capsys, monkeypatch):
        """--version --json prints one object with the version and the ISO release date."""
        # Arrange
        from termapy.release import RELEASE_DATE

        # Act
        code = self._main(monkeypatch, "--version", "--json")

        # Assert
        record = json.loads(capsys.readouterr().out)
        assert (code, bool(record["version"])) == (0, True)
        assert record["released"] == RELEASE_DATE, "the record carries the release date"


class TestEditConfined:
    """/edit stays in the config's folders where the host is confined (a --web session served to the network)."""

    @staticmethod
    def _confine(cli) -> list:
        from termapy.plugins import CapabilitySet

        cli.ctx.capabilities = CapabilitySet(interactive=True, file_editor=True, edit_files=True)
        opened: list = []
        cli.ctx.fs._open_file_impl = lambda path: opened.append(path)
        return opened

    @pytest.mark.rule("web-network-confined")
    @pytest.mark.parametrize("name", ["../../outside.run", "run/../../../outside.run"])
    def test_a_name_that_leaves_the_folder_is_refused(self, cli, name):
        """A .. name is refused with the confinement sentence before anything is looked up or opened."""
        # Arrange
        opened = self._confine(cli)
        outside = cli.ctx.fs.folder(RUN).parent.parent / "outside.run"
        outside.write_text("# Outside\n", encoding="utf-8")

        # Act
        result = cli.repl.dispatch(f"edit {name}")

        # Assert
        assert (result.success, opened) == (False, []), result.error
        assert "outside the config sandbox" in result.error, "the refusal says why"

    @pytest.mark.rule("web-network-confined")
    def test_an_absolute_name_is_refused(self, cli, tmp_path):
        """An absolute path is refused the same way."""
        # Arrange
        opened = self._confine(cli)
        outside = tmp_path / "abs.run"
        outside.write_text("# Abs\n", encoding="utf-8")

        # Act
        result = cli.repl.dispatch(f"edit {outside}")

        # Assert
        assert (result.success, opened) == (False, []), result.error
