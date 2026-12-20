"""Tests for ReplEngine internals: start_script, run_script, properties."""

import contextlib
import json
import re
import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from termapy.plugins import (
    CapabilitySet,
    CmdResult,
    Command,
    PluginContext,
    PluginInfo,
    TransformInfo,
)
from termapy.plugins.capabilities import STATE_MESSAGES
from termapy.plugins.loader import _flatten_command
from termapy.plugins.params import ParamSpec
from termapy.repl import ReplEngine, _parse_flags, _resolve_flag


def _recorder(called: list[bool]):
    """A handler that notes it ran and answers an empty success, as every handler answers a CmdResult."""

    def _handler(ctx: PluginContext, args: str) -> CmdResult:
        """Record the call."""
        called.append(True)
        return CmdResult.ok(value="")

    return _handler


@pytest.fixture
def engine(tmp_path):
    """Create a basic ReplEngine with a temp config."""
    cfg = {"port": "COM4", "baud_rate": 115200, "eol": "\r"}
    config_path = tmp_path / "sub" / "test.cfg"
    config_path.parent.mkdir()
    config_path.write_text(json.dumps(cfg))
    for sub in ("plugin", "ss", "run"):
        (config_path.parent / sub).mkdir(exist_ok=True)
    output = []
    eng = ReplEngine(cfg, str(config_path), lambda t, c=None: output.append((t, c)))
    # Seed the engine-reserved `flags` namespace with the defaults that
    # app.py._build_context would set in production.
    flags = eng.ctx.ns("flags")
    flags["echo"] = True
    flags["output_level"] = "verbose"
    flags["hex"] = False
    # Bare engines default to CONFINED caps (no host); these script tests
    # model the OPERATOR, so grant filesystem_unconfined like a real host
    # (both the ctx field and the fs handle hold the CapabilitySet).
    from termapy.plugins import CapabilitySet

    caps = CapabilitySet(filesystem_unconfined=True)
    eng.ctx.capabilities = caps
    return eng, output


# -- start_script ----------------------------------------------------------


class TestStartScript:
    def test_no_filename(self, engine):
        """An empty filename fails with usage and never starts a run."""
        # Arrange
        eng, output = engine

        # Act
        path, result = eng.start_script("")

        # Assert
        assert path is None, "no path on missing filename"
        assert not result.success, "failure result"
        assert "Usage" in result.error, "error message"

    def test_file_not_found(self, engine):
        """A missing script is refused with a not-found error and no path."""
        # Arrange
        eng, output = engine

        # Act
        path, result = eng.start_script("nonexistent.txt")

        # Assert
        assert path is None, "no path when file missing"
        assert not result.success, "failure result"
        assert "not found" in result.error.lower(), "error message"

    def test_file_found_directly(self, engine, tmp_path):
        """An existing absolute path is used as-is and bumps the script depth to 1."""
        # Arrange
        eng, output = engine
        script = tmp_path / "test_script.txt"
        script.write_text("rev\n")

        # Act
        path, result = eng.start_script(str(script))

        # Assert
        assert path == script, "returns the script path"
        assert result.success, "success result"
        assert eng._script_depth == 1, "marks script as running"

    def test_file_found_in_scripts_dir(self, engine):
        """A bare name resolves against the config's run/ folder, not the cwd."""
        # Arrange
        eng, output = engine
        scripts_dir = eng.scripts_dir
        scripts_dir.mkdir(exist_ok=True)
        script = scripts_dir / "init.txt"
        script.write_text("rev\n")

        # Act
        path, result = eng.start_script("init.txt")

        # Assert
        assert path == script, "resolves relative to scripts dir"
        assert result.success, "success result"
        assert eng._script_depth == 1, "marks script as running"

    @pytest.mark.rule("file-name-default-ext")
    def test_a_dotted_stem_finds_its_run_file(self, engine):
        """/run v1.2 finds run/v1.2.run, which the old "no suffix" rule never tried."""
        # Arrange
        eng, output = engine
        eng.scripts_dir.mkdir(exist_ok=True)
        script = eng.scripts_dir / "v1.2.run"
        script.write_text("rev\n")

        # Act
        path, result = eng.start_script("v1.2")

        # Assert
        assert result.success, result.error
        assert path == script, ".2 is part of the stem, so .run is still tried"

    def test_max_depth_exceeded(self, engine, tmp_path):
        """At the nesting limit a further /run is refused as too deep, not started."""
        # Arrange
        eng, output = engine
        eng._script_depth = eng._max_script_depth
        script = tmp_path / "test.txt"
        script.write_text("rev\n")

        # Act
        path, result = eng.start_script(str(script))

        # Assert
        assert path is None, "no path when max depth reached"
        assert not result.success, "failure result"
        assert "too deep" in result.error.lower(), "error message"


# -- Properties ------------------------------------------------------------


class TestProperties:
    def test_ss_dir(self, engine):
        """Screenshots land in the config's ss/ folder."""
        eng, _ = engine
        actual = eng.ss_dir
        assert actual.name == "ss", "correct subdir name"
        assert actual.exists(), "directory exists"

    def test_scripts_dir(self, engine):
        """Scripts resolve from the config's run/ folder."""
        eng, _ = engine
        actual = eng.scripts_dir
        assert actual.name == "run", "correct subdir name"

    def test_ss_dir_no_config(self):
        """With no config path the screenshot folder falls back to the cwd."""
        eng = ReplEngine({}, "", lambda t, c=None: None)
        assert eng.ss_dir == Path("."), "falls back to cwd"

    def test_scripts_dir_no_config(self):
        """With no config path the scripts folder falls back to the cwd."""
        eng = ReplEngine({}, "", lambda t, c=None: None)
        assert eng.scripts_dir == Path("."), "falls back to cwd"

    def test_echo_default_true(self, engine):
        """A fresh engine echoes by default."""
        eng, _ = engine
        assert eng.echo is True, "echo enabled by default"

    def test_in_script_default_false(self, engine):
        """A fresh engine reports no script in progress."""
        eng, _ = engine
        assert eng.in_script is False, "no script running by default"


# -- register_plugin / register_hook ----------------------------------------


class TestRegisterPlugin:
    def test_register_plugin(self, engine):
        """A registered plugin becomes dispatchable under its own name."""
        # Arrange
        eng, _ = engine
        info = PluginInfo(name="test", args="", help="Test.", handler=lambda ctx, args: None)

        # Act
        eng.register_plugin(info)

        # Assert
        assert "test" in eng.commands, "plugin registered by name"

    def test_register_plugin_overrides(self, engine):
        """Re-registering a name replaces the handler -- later layers win."""
        # Arrange
        eng, _ = engine

        def h1(ctx, args):
            return None

        def h2(ctx, args):
            return None

        eng.register_plugin(PluginInfo(name="x", args="", help="", handler=h1))

        # Act
        eng.register_plugin(PluginInfo(name="x", args="", help="", handler=h2))

        # Assert
        assert eng.commands["x"].handler is h2, "second handler replaced first"

    def test_register_hook(self, engine):
        """An app hook is stored as a plugin with its args and a built-in source."""
        # Arrange
        eng, _ = engine
        handler = MagicMock()

        # Act
        eng.register_hook(Command(name="my_test", args="<arg>", help="Test hook.", handler=handler))

        # Assert
        assert "my_test" in eng.commands, "hook registered as plugin"
        assert eng.commands["my_test"].args == "<arg>", "args preserved"
        assert eng.commands["my_test"].source == "built-in", "default source"

    def test_a_hook_is_built_as_a_loaded_command_is(self, engine):
        """A hook's entries are the loader's for the same Command, so every field reaches a hook."""
        # Arrange
        eng, _ = engine

        def _handler(ctx, args):
            """Answer nothing."""
            return CmdResult.ok(value="")

        command = Command(
            name="probe",
            help="Probe.",
            handler=_handler,
            intro="A family of probes.",
            maturity="preview",
            safety="mutable",
            runs_lines=True,
            sub_commands={
                "set": Command(
                    help="Set.",
                    params=[ParamSpec("value", type="int", positional=True)],
                    handler=_handler,
                    uses_port=True,
                ),
            },
        )
        expected = {info.name: info for info in _flatten_command(command, "probe", "", "app")}

        # Act
        eng.register_hook(command, source="app")

        # Assert
        actual = {name: eng.commands[name] for name in expected}
        assert actual == expected, "a hook and a loaded plugin go through one flatten path"

    def test_a_dotted_hook_joins_its_family(self, engine):
        """A dotted hook takes its family's group and maturity, as a loaded subcommand does, and its parent lists it."""
        # Arrange
        eng, _ = engine

        def _handler(ctx, args):
            """Answer nothing."""
            return CmdResult.ok(value="")

        eng.register_hook(
            Command(
                name="family", help="Family.", handler=_handler, group="tools", maturity="preview"
            )
        )

        # Act
        eng.register_hook(Command(name="family.sub", help="Sub.", handler=_handler))

        # Assert
        sub = eng.commands["family.sub"]
        assert (sub.group, sub.maturity) == ("tools", "preview"), "the family's, not the defaults"
        assert eng.commands["family"].children == ("family.sub",), "the parent lists the hook"

    def test_a_hook_with_nothing_to_run_is_refused(self, engine):
        """A hook with no handler and no subcommands fails at registration and registers nothing."""
        # Arrange
        eng, _ = engine

        # Act / Assert
        with pytest.raises(ValueError, match="a hook needs a handler or subcommands"):
            eng.register_hook(Command(name="empty", help="Empty."))
        assert "empty" not in eng.commands, "nothing half-registered"


# -- _apply_cfg -------------------------------------------------------------


class TestApplyCfg:
    def test_apply_cfg_with_callback(self, engine):
        """A cfg change updates the value and fires the after-cfg hook, printing nothing: the command answers."""
        # Arrange
        eng, output = engine
        callback_calls = []
        eng._after_cfg = lambda key, val: callback_calls.append((key, val))

        # Act
        eng._apply_cfg("baud_rate", 9600)

        # Assert
        assert eng.cfg["baud_rate"] == 9600, "config value updated"
        assert callback_calls == [("baud_rate", 9600)], "callback invoked"
        assert [t for t, _ in output if "9600" in t or "session" in t] == [], (
            "the engine prints nothing; the command that applied it answers with the value"
        )


# -- run_script --------------------------------------------------------------


@pytest.mark.rule("blocking-commands-need-sctx")
def test_only_nested_runs_are_intercepted_by_the_script_runner():
    """A script line dispatches like any other unless it runs a nested script.

    /delay, /expect and /confirm were intercepted until 2026-10-16, second
    copies that behaved differently from the dispatched commands (review
    2026-10-15, D1 and D2); stopping the run is open to any command through
    ``ctx.internal.script_stop_event``.
    """
    assert set(ReplEngine._BLOCKING_COMMANDS) == {"run", "run.profile"}


class TestRunScript:
    def _make_engine(self, tmp_path, script_text, connected=True):
        """Create an engine with mock serial context and a script file."""
        cfg = {
            "port": "COM4",
            "baud_rate": 115200,
            "eol": "\r",
            "encoding": "utf-8",
        }
        config_path = tmp_path / "dev" / "dev.cfg"
        config_path.parent.mkdir()
        config_path.write_text(json.dumps(cfg))
        for sub in ("plugin", "ss", "run"):
            (config_path.parent / sub).mkdir(exist_ok=True)
        output = []
        eng = ReplEngine(cfg, str(config_path), lambda t, c=None: output.append((t, c)))
        serial_writes = []
        from termapy.plugins import IOHandle, SerialHandle

        ctx = PluginContext(
            cfg=cfg,
            config_path=str(config_path),
            io=IOHandle(_write=lambda t, c=None: output.append((t, c))),
            serial=SerialHandle(
                is_connected=lambda: connected,
                write=lambda data: serial_writes.append(data),
                wait_idle=lambda **kw: None,
            ),
        )
        eng.set_context(ctx)
        # Seed the `flags` namespace (would be done by app.py._build_context).
        flags = ctx.ns("flags")
        flags["echo"] = True
        flags["echo_repl"] = True
        flags["output_level"] = "verbose"
        flags["hex"] = False
        script = tmp_path / "test.run"
        script.write_text(script_text)
        eng._script_depth = 1
        return eng, output, serial_writes, script

    def test_serial_commands(self, tmp_path):
        """Bare lines go to serial in order with the eol, and the run clears its depth."""
        # Arrange
        eng, output, writes, script = self._make_engine(tmp_path, "ATZ\nAT+INFO\n")

        # Act
        eng.run_script(script)

        # Assert
        assert len(writes) == 2, "both commands sent"
        assert writes[0] == b"ATZ\r", "first command with line ending"
        assert writes[1] == b"AT+INFO\r", "second command with line ending"
        assert any("finished" in t for t, _ in output), "completion message"
        assert eng._script_depth == 0, "script flag cleared"

    def test_comments_and_blanks_skipped(self, tmp_path):
        """Comment and blank lines never reach the device."""
        # Arrange
        eng, output, writes, script = self._make_engine(tmp_path, "# comment\n\nATZ\n")

        # Act
        eng.run_script(script)

        # Assert
        assert len(writes) == 1, "only the serial command sent"
        assert writes[0] == b"ATZ\r", "comment and blank skipped"

    def test_repl_command(self, tmp_path):
        """A slash line runs as a REPL command and sends nothing to serial."""
        # Arrange
        eng, output, writes, script = self._make_engine(tmp_path, "/print hello\n")

        # Act
        eng.run_script(script)

        # Assert
        assert any("hello" in t for t, _ in output), "REPL command executed"
        assert len(writes) == 0, "nothing sent to serial"

    def test_echo_repl_forced_off_in_script_then_restored(self, tmp_path):
        """Scripts run with echo_repl off; the interactive value returns after the run."""
        # Arrange -- interactive echo_repl on; a script's slash-commands
        # should be quiet (forced off), with the interactive value
        # restored when the outermost script ends.  _make_engine pre-sets
        # depth=1 to exercise run_script in isolation; reset to 0 so we
        # drive the REAL outermost entry via start_script.
        eng, output, writes, script = self._make_engine(tmp_path, "/print hi\n")
        flags = eng.ctx.ns("flags")
        eng._script_depth = 0
        # start_script resolves through the fs sandbox; grant operator
        # (unconfined) caps so the absolute script path is accepted.
        caps = CapabilitySet(filesystem_unconfined=True)
        eng.ctx.capabilities = caps
        assert flags["echo_repl"] is True, "precondition: interactive echo_repl on"

        # Act -- outermost entry forces echo_repl off for the run...
        path, result = eng.start_script(str(script))
        forced = flags["echo_repl"]
        eng.run_script(path)  # ...and the exit restores it

        # Assert
        assert result.success, "script started"
        assert forced is False, "echo_repl forced off for the script body"
        assert flags["echo_repl"] is True, (
            "interactive echo_repl restored after the outermost script"
        )

    def _outermost(self, eng):
        """Reset to the real outermost entry and grant unconfined caps for the path."""
        eng._script_depth = 0
        caps = CapabilitySet(filesystem_unconfined=True)
        eng.ctx.capabilities = caps

    def _echo_during_body(self, eng, script):
        """The value of the echo_repl flag while the script body runs.

        Command echo is a ``dispatch_full`` behavior keyed on this flag; the
        script runner's job is to have it set during the body, which this
        captures through the per-line dispatch callback.
        """
        seen: list[bool] = []

        def _dispatch(line, report=True):
            seen.append(eng.ctx.ns("flags").get("echo_repl", False))
            return eng.dispatch(line, report=report)

        eng.run_script(script, dispatch=_dispatch, echo=getattr(self, "_echo_arg", False))
        return seen

    def test_run_echo_turns_command_echo_on_for_the_run_then_restores(self, tmp_path):
        """run --echo sets echo_repl for the body even with it off interactively; it is restored after."""
        # Arrange -- interactive echo_repl OFF, so only --echo could set it
        eng, output, writes, script = self._make_engine(tmp_path, "/print hi\n")
        flags = eng.ctx.ns("flags")
        flags["echo_repl"] = False
        self._outermost(eng)
        path, result = eng.start_script(str(script))
        self._echo_arg = True

        # Act -- the flag is sampled on each dispatched line
        during = self._echo_during_body(eng, path)

        # Assert
        assert result.success, "script started"
        assert during == [True], "echo_repl on for the body, so dispatch_full echoes the command"
        assert flags["echo_repl"] is False, "the interactive value (off) is restored after the run"

    def test_run_without_echo_leaves_the_body_quiet(self, tmp_path):
        """Without --echo the body runs with echo_repl off -- the default, so no command echo."""
        # Arrange
        eng, output, writes, script = self._make_engine(tmp_path, "/print hi\n")
        eng.ctx.ns("flags")["echo_repl"] = False
        self._outermost(eng)
        path, result = eng.start_script(str(script))
        self._echo_arg = False

        # Act
        during = self._echo_during_body(eng, path)

        # Assert
        assert result.success, "script started"
        assert during == [False], "echo_repl stays off, so the body is quiet"

    def test_delay_command(self, tmp_path):
        """/delay inside a script runs and confirms the pause."""
        # Arrange
        eng, output, writes, script = self._make_engine(tmp_path, "/delay 1ms\n")

        # Act
        eng.run_script(script)

        # Assert
        assert any("Delay" in t for t, _ in output), "delay confirmation shown"

    def test_invalid_delay(self, tmp_path):
        """A bad /delay duration reports the duration reader's error instead of crashing the run."""
        # Arrange
        eng, output, writes, script = self._make_engine(tmp_path, "/delay bad_value\n")

        # Act
        eng.run_script(script)

        # Assert
        assert any("invalid duration: 'bad_value'" in t for t, _ in output), "error message shown"

    @pytest.mark.rule("run-ends-only-at-a-stop")
    def test_a_failing_line_does_not_stop_the_script(self, tmp_path):
        """A failing line prints its error and the lines after it run; only a stop ends a script."""
        # Arrange
        eng, output, writes, script = self._make_engine(
            tmp_path, "/print first\n/nope\n/print last\n"
        )

        # Act
        eng.run_script(script)

        # Assert
        texts = [t for t, _ in output]
        failure = next(i for i, t in enumerate(texts) if "Unknown command: nope" in t)
        last = next(i for i, t in enumerate(texts) if t == "last")
        assert failure < last, "the line after the failure ran"
        assert not any("stopped" in t.lower() for t in texts), "a failure is not a stop"

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_the_run_answers_how_many_lines_failed(self, tmp_path):
        """run_script answers the count of failed lines and that it ran to its end, for every frontend to read."""
        # Arrange
        eng, output, writes, script = self._make_engine(
            tmp_path, "/nope\n/print middle\n/nope.again\n"
        )

        # Act
        run = eng.run_script(script)

        # Assert
        assert (run.failed, run.finished) == (2, True), "two of the three lines failed, all ran"

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_run_answers_its_full_path_however_the_config_was_given(self):
        """A run whose config path was relative answers the full path, the same in value and data."""
        # Arrange
        from termapy.repl import ScriptRun

        relative = Path("run") / "s.run"

        # Act
        result = ScriptRun(1, finished=True).answer(relative)

        # Assert
        full = relative.resolve()
        assert (result.value, result.data["path"]) == (full, str(full))

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_profiled_run_answers_its_full_csv_path_however_the_config_was_given(self):
        """A profiled run whose config path was relative names its CSV in full, as it does the script."""
        # Arrange
        from termapy.repl import ScriptRun

        relative = Path("prof") / "rig_20261216_120000.csv"

        # Act
        result = ScriptRun(0, finished=True, csv=relative).answer(Path("run") / "s.run")

        # Assert
        assert result.data["csv"] == str(relative.resolve())

    def test_script_stop(self, tmp_path):
        """A stop set before the run sends no lines and reports the script stopped."""
        # Arrange
        eng, output, writes, script = self._make_engine(tmp_path, "ATZ\nAT+INFO\n")
        eng._script_stop.set()

        # Act
        eng.run_script(script)

        # Assert
        assert len(writes) == 0, "no commands sent after stop"
        assert any("stopped" in t.lower() for t, _ in output), "stop message"

    def test_not_connected_skips_serial(self, tmp_path):
        """Serial lines are dropped while disconnected, and the run still unwinds."""
        # Arrange
        eng, output, writes, script = self._make_engine(tmp_path, "ATZ\n", connected=False)

        # Act
        eng.run_script(script)

        # Assert
        assert len(writes) == 0, "nothing sent when disconnected"
        assert eng._script_depth == 0, "script flag cleared"

    def test_script_error(self, tmp_path):
        """An unreadable script reports an error and still clears the depth."""
        # Arrange
        eng, output, _, _ = self._make_engine(tmp_path, "ATZ\n")
        bad_path = tmp_path / "nonexistent.run"

        # Act
        eng.run_script(bad_path)

        # Assert
        assert any("error" in t.lower() for t, _ in output), "error message shown"
        assert eng._script_depth == 0, "script flag cleared on error"


# -- Transform chains -------------------------------------------------------


class TestTransformChains:
    def test_builtin_env_var_transform_loaded(self, engine):
        """A bare engine ships the env_var and var transforms on both chains."""
        # Arrange
        eng, _ = engine

        # Assert
        assert eng.has_repl_transforms is True, "env_var + var REPL transforms loaded"
        assert eng.has_serial_transforms is True, "var serial transform loaded"
        names = [transform_info.name for transform_info in eng.registry.transforms]
        assert "env_var" in names, "env_var transform registered"
        assert "var" in names, "var transform registered"

    def test_repl_transform_registered(self, engine):
        """A REPL-only transform adds to the REPL chain without dropping serial ones."""
        # Arrange
        eng, _ = engine

        # Act
        eng.register_transform(
            TransformInfo(
                name="upper",
                help="test",
                repl=lambda _ctx, s: s.upper(),
            )
        )

        # Assert
        assert eng.has_repl_transforms is True, "REPL transform registered"
        assert eng.has_serial_transforms is True, "var serial transform already loaded"

    def test_a_transform_gets_the_sessions_context(self, engine):
        """Both chains hand a transform the engine's context, which is where session state lives."""
        # Arrange
        eng, _ = engine
        seen = []

        def _probe(ctx, text):
            seen.append(ctx)
            return text

        eng.register_transform(TransformInfo(name="probe", help="test", repl=_probe, serial=_probe))

        # Act
        eng.transform_repl("line")
        eng.transform_serial("line")

        # Assert
        assert len(seen) == 2, "one call per chain"
        assert all(ctx is eng.ctx for ctx in seen), "each call carried the engine's context"

    def test_serial_transform_registered(self, engine):
        """A serial-only transform adds to the serial chain without dropping REPL ones."""
        # Arrange
        eng, _ = engine

        # Act
        eng.register_transform(
            TransformInfo(
                name="strip_atz",
                help="test",
                serial=lambda _ctx, s: s.replace("ATZ", "AT"),
            )
        )

        # Assert
        assert eng.has_serial_transforms is True, "serial transform registered"
        assert eng.has_repl_transforms is True, "env_var + var REPL transforms loaded"

    def test_repl_transform_applied(self, engine):
        """transform_repl runs a registered REPL transform over the line."""
        # Arrange
        eng, _ = engine
        eng.register_transform(
            TransformInfo(
                name="upper",
                help="test",
                repl=lambda _ctx, s: s.upper(),
            )
        )

        # Act
        actual = eng.transform_repl("hello world")

        # Assert
        expected = "HELLO WORLD"
        assert actual == expected, "REPL transform uppercased"

    def test_serial_transform_applied(self, engine):
        """transform_serial runs a registered serial transform over the line."""
        # Arrange
        eng, _ = engine
        eng.register_transform(
            TransformInfo(
                name="replacer",
                help="test",
                serial=lambda _ctx, s: s.replace("$port", "COM4"),
            )
        )

        # Act
        actual = eng.transform_serial("connect $port")

        # Assert
        expected = "connect COM4"
        assert actual == expected, "serial transform replaced $port"

    def test_chain_order_matches_registration(self, engine):
        """Transforms compose in registration order, first registered applied first."""
        # Arrange
        eng, _ = engine
        eng.register_transform(
            TransformInfo(
                name="first",
                help="test",
                repl=lambda _ctx, s: s + " [A]",
            )
        )
        eng.register_transform(
            TransformInfo(
                name="second",
                help="test",
                repl=lambda _ctx, s: s + " [B]",
            )
        )

        # Act
        actual = eng.transform_repl("cmd")

        # Assert
        expected = "cmd [A] [B]"
        assert actual == expected, "transforms applied in registration order"

    def test_transforms_independent(self, engine):
        """A dual transform's REPL function never runs on serial lines, nor vice versa."""
        # Arrange - one transform with both repl and serial functions
        eng, _ = engine
        eng.register_transform(
            TransformInfo(
                name="dual",
                help="test",
                repl=lambda _ctx, s: "REPL:" + s,
                serial=lambda _ctx, s: "SER:" + s,
            )
        )

        # Act
        actual_repl = eng.transform_repl("test")
        actual_serial = eng.transform_serial("test")

        # Assert - each path applies only its own function
        assert actual_repl == "REPL:test", "repl transform applied, not serial"
        assert actual_serial == "SER:test", "serial transform applied, not repl"

    def test_identity_when_no_transforms(self, engine):
        """With only the built-ins, plain text passes through both chains unchanged."""
        # Arrange
        eng, _ = engine

        # Act
        actual_repl = eng.transform_repl("hello")
        actual_serial = eng.transform_serial("hello")

        # Assert
        assert actual_repl == "hello", "passthrough with no transforms"
        assert actual_serial == "hello", "passthrough with no transforms"

    def test_both_chains_on_one_transform(self, engine):
        """One transform can supply different functions for the REPL and serial chains."""
        # Arrange
        eng, _ = engine
        eng.register_transform(
            TransformInfo(
                name="dual",
                help="test",
                repl=lambda _ctx, s: s.upper(),
                serial=lambda _ctx, s: s.lower(),
            )
        )

        # Act
        actual_repl = eng.transform_repl("Hello")
        actual_serial = eng.transform_serial("Hello")

        # Assert
        assert actual_repl == "HELLO", "REPL uppercased"
        assert actual_serial == "hello", "serial lowercased"

    def test_transform_infos_tracked(self, engine):
        """Each registered transform is recorded by name, appended at the end."""
        # Arrange
        eng, _ = engine
        before = len(eng.registry.transforms)
        eng.register_transform(
            TransformInfo(
                name="vars",
                help="Expand variables.",
                repl=lambda _ctx, s: s,
            )
        )

        # Assert
        assert len(eng.registry.transforms) == before + 1, "new transform added"
        assert eng.registry.transforms[-1].name == "vars", "correct name tracked"


# -- dispatch_full -------------------------------------------------------------


class TestDispatchFull:
    """Tests for the full command dispatch pipeline."""

    @pytest.fixture
    def dispatch_env(self, tmp_path):
        """Create an engine with capture lists for all dispatch callbacks."""
        cfg = {
            "port": "COM4",
            "baud_rate": 115200,
            "eol": "\r",
            "encoding": "utf-8",
        }
        config_path = tmp_path / "cfg" / "test.cfg"
        config_path.parent.mkdir()
        config_path.write_text(json.dumps(cfg))
        for sub in ("plugin", "ss", "run"):
            (config_path.parent / sub).mkdir(exist_ok=True)

        output = []
        eng = ReplEngine(cfg, str(config_path), lambda t, c=None: output.append((t, c)))

        # Capture lists for callbacks
        logged = []
        echoed = []
        statuses = []
        serial_writes = []

        from termapy.plugins import IOHandle, SerialHandle

        ctx = PluginContext(
            cfg=cfg,
            config_path=str(config_path),
            io=IOHandle(_write=lambda t, c=None: output.append((t, c))),
            serial=SerialHandle(
                is_connected=lambda: True,
                write=lambda data: serial_writes.append(data),
            ),
        )
        eng.set_context(ctx)
        # Seed the `flags` namespace (would be done by app.py._build_context).
        flags = ctx.ns("flags")
        flags["echo"] = True
        flags["echo_repl"] = True
        flags["output_level"] = "verbose"
        flags["hex"] = False

        def do_dispatch(cmd, connected=True):
            eng.dispatch_full(
                cmd,
                log=lambda d, t: logged.append((d, t)),
                echo_markup=echoed.append,
                status=lambda t, c: statuses.append((t, c)),
                serial_write=serial_writes.append,
                is_connected=lambda: connected,
            )

        return (
            eng,
            output,
            logged,
            echoed,
            statuses,
            serial_writes,
            do_dispatch,
        )

    def test_serial_command_sent(self, dispatch_env):
        """A bare line is sent with the eol and is not logged as a REPL command."""
        # Arrange
        eng, output, logged, echoed, statuses, writes, do = dispatch_env

        # Act
        do("ATZ")

        # Assert
        assert writes == [b"ATZ\r"], "command encoded with line ending"
        assert len(logged) == 0, "serial commands not logged through dispatch"

    def test_a_device_line_goes_as_written(self, dispatch_env):
        """A bare line keeps its indentation and inner spacing: pasted code needs its indent."""
        # Arrange
        eng, output, logged, echoed, statuses, writes, do = dispatch_env

        # Act
        do("    print('a  b')")

        # Assert
        assert writes == [b"    print('a  b')\r"], "the line reaches the wire unchanged"

    def test_term_send_sends_its_text_literally(self, dispatch_env):
        """/term.send keeps the spacing of its text, as its literal-send contract says."""
        # Arrange
        eng, output, logged, echoed, statuses, writes, do = dispatch_env

        # Act
        do("/term.send   a  b")

        # Assert
        assert writes == [b"  a  b\r"], "only the one blank after the name is the separator"

    def test_empty_line_sends_line_ending(self, dispatch_env):
        """An empty line sends just the eol rather than tripping the empty-send guard."""
        # Arrange -- send_bare_enter forwards an empty line; it should send
        # just the configured line ending (not error on /term.send's empty
        # guard, which was the pre-fix behavior in non-request mode).
        eng, output, logged, echoed, statuses, writes, do = dispatch_env

        # Act
        do("")

        # Assert
        assert writes == [b"\r"], "empty bare line sends the configured line ending"

    def test_an_empty_line_is_echoed_like_any_device_line(self, dispatch_env):
        """With echo on, the bare line ending an empty line sends shows as an empty echo line."""
        # Arrange
        eng, output, logged, echoed, statuses, writes, do = dispatch_env

        # Act
        do("")

        # Assert
        assert len(echoed) == 1, f"one echo line for the bare line ending: {echoed}"

    def test_repl_command_dispatched(self, dispatch_env):
        """A slash command is logged and echoed but never sent to the device."""
        # Arrange
        eng, output, logged, echoed, statuses, writes, do = dispatch_env

        # Act
        do("/help")

        # Assert
        assert len(writes) == 0, "not sent to serial"
        assert any(">" in d for d, _ in logged), "logged as REPL command"
        assert any("/help" in t for t in echoed), "echoed"

    def test_raw_sends_exactly_its_text(self, dispatch_env):
        """A typed /term.raw writes its text as typed, with no line ending."""
        # Arrange
        eng, output, logged, echoed, statuses, writes, do = dispatch_env

        # Act -- a leading space, a variable, a template and a flag
        do("/term.raw  $(X) {seq1} --json")

        # Assert
        expected = [b" $(X) {seq1} --json"]
        assert writes == expected, (
            "the payload must reach the wire untouched: no eol, no expansion, "
            "no flag stripping, leading space kept"
        )

    def test_bare_raw_renders_usage_and_sends_nothing(self, dispatch_env):
        """A /term.raw with no text is a usage error, never an empty send."""
        # Arrange
        eng, output, logged, echoed, statuses, writes, do = dispatch_env

        # Act
        do("/term.raw ")

        # Assert
        assert writes == [], "nothing is sent"
        assert any("Usage:" in str(text) for text, _ in output), (
            f"the dispatcher renders the usage line, got {output!r}"
        )

    @pytest.mark.rule("tx-only-what-went-out")
    def test_failed_empty_line_send_returns_a_failure(self, dispatch_env):
        """A failed empty-line send comes back as a result, not an exception."""
        # Arrange
        eng, output, logged, echoed, statuses, writes, do = dispatch_env

        def _unplugged(data: bytes) -> None:
            raise OSError("simulated unplug")

        # Act -- called directly: do() would bridge the recording writer in
        result = eng.dispatch_full("", serial_write=_unplugged)

        # Assert
        assert result.success is False, "the failed write is a failed command"
        assert "simulated unplug" in result.error, "the cause is named"

    def test_echo_off_suppresses_output(self, dispatch_env):
        """With echo_repl off a slash command is not echoed."""
        # Arrange -- /help is a REPL command, so its echo is gated by
        # echo_repl (device-command echo lives on the separate `echo` flag).
        eng, output, logged, echoed, statuses, writes, do = dispatch_env
        eng.ctx.ns("flags")["echo_repl"] = False

        # Act
        do("/help")

        # Assert
        assert len(echoed) == 0, "no REPL echo when echo_repl disabled"

    def test_not_connected_blocks_send(self, dispatch_env):
        """A bare line while disconnected sends nothing and shows Disconnected."""
        # Arrange
        eng, output, logged, echoed, statuses, writes, do = dispatch_env

        # Act
        eng.dispatch_full(
            "ATZ",
            status=lambda t, c: statuses.append((t, c)),
            serial_write=writes.append,
            is_connected=lambda: False,
        )

        # Assert
        assert len(writes) == 0, "nothing sent"
        assert any(STATE_MESSAGES["serial_connected"] in t for t, _ in statuses), "error shown"

    def test_serial_write_error(self, dispatch_env):
        """An OSError from the writer surfaces as a Send error, not an exception."""
        # Arrange — bare-line input goes through /term.send via dispatch_full
        # fallthrough.  dispatch_full bridges its serial_write callback to
        # ctx.serial.write for the duration of the call, so passing a bad
        # serial_write here exercises the handler's error path.  The error
        # comes back via CmdResult.fail and dispatch displays it through
        # the engine's write callback (output), not the _status callback.
        eng, output, logged, echoed, statuses, writes, do = dispatch_env

        def bad_write(data):
            raise OSError("port closed")

        # Act
        eng.dispatch_full(
            "ATZ",
            status=lambda t, c: statuses.append((t, c)),
            serial_write=bad_write,
            is_connected=lambda: True,
        )

        # Assert
        assert any("Send error" in t for t, _ in output), (
            "error reported via engine's write callback"
        )

    def test_echo_input_config(self, dispatch_env):
        """Device commands echo through the configured echo_fmt template."""
        # Arrange
        eng, output, logged, echoed, statuses, writes, do = dispatch_env
        eng._cfg_data["echo"] = True
        eng._cfg_data["echo_fmt"] = "> {cmd}"

        # Act
        do("ATZ")

        # Assert
        assert any("> ATZ" in t for t in echoed), "input echoed"

    def test_every_route_echoes_through_the_configured_format(self, dispatch_env):
        """A slash command, a directive and a device line all honour echo_fmt.

        The three directive branches spelled ``[cyan]> {cmd}`` by hand and
        ignored the format entirely, so a user who set one saw two
        different echo styles depending on what they typed -- and a user
        on a custom cmd_prefix saw the wrong marker (found 2026-10-29,
        reviewing the echo sites for duplication).
        """
        # Arrange
        eng, output, logged, echoed, statuses, writes, do = dispatch_env
        eng._cfg_data["echo"] = True
        eng._cfg_data["echo_fmt"] = "## {cmd} ##"
        eng.ctx.ns("flags")["echo_repl"] = True

        # Act -- a device line, a slash command, and the two directive
        # branches a user can reach: a rewrite and a refusal.
        do("ATZ")
        do("/print hi")
        do("$(FOO) = bar")
        do("$(FOO) =")

        # Assert
        for expected in (
            "## ATZ ##",
            "## /print hi ##",
            "## $(FOO) = bar ##",
            "## $(FOO) = ##",
        ):
            assert any(expected in line for line in echoed), (
                f"{expected!r} is missing: one route is not using the one builder. "
                f"echoed={echoed!r}"
            )

    def test_custom_line_ending(self, dispatch_env):
        """The configured eol, not a hardcoded CR, terminates each sent line."""
        # Arrange
        eng, output, logged, echoed, statuses, writes, do = dispatch_env
        eng._cfg_data["eol"] = "\r\n"

        # Act
        do("ATZ")

        # Assert
        assert writes == [b"ATZ\r\n"], "uses configured line ending"

    def test_repl_command_echo_silent_suppressed(self, dispatch_env):
        """A .silent command is not echoed even with echo_repl on."""
        # Arrange
        eng, output, logged, echoed, statuses, writes, do = dispatch_env

        # Act
        do("/term.echo.silent off")

        # Assert - .silent commands should not be echoed even with echo on
        assert not any("echo.silent" in t for t in echoed), "suppressed"

    def test_repl_command_echo_follows_the_silent_flag_too(self, dispatch_env):
        """--silent hides the echo exactly as .silent does; --quiet still echoes the typed line."""
        # Arrange
        eng, output, logged, echoed, statuses, writes, do = dispatch_env

        # Act
        do("/print hidden-line --silent")
        do("/print shown-line --quiet")

        # Assert
        assert not any("hidden-line" in t for t in echoed), "--silent is not echoed"
        assert any("shown-line" in t for t in echoed), "quiet hides output, not the typed line"

    def test_a_silent_suffix_before_json_is_still_not_echoed(self, dispatch_env):
        """/cmd.silent.json is silent: the .json after the level does not bring the echo back."""
        # Arrange
        eng, output, logged, echoed, statuses, writes, do = dispatch_env

        # Act
        do("/print.silent.json hidden-line")

        # Assert
        assert not any("hidden-line" in t for t in echoed), ".silent.json is not echoed"

    def test_device_echo_follows_echo_flag_not_echo_repl(self, dispatch_env):
        """Device echo stays on with echo on even when echo_repl is off."""
        # Arrange - device-command echo is gated by `echo`; turning REPL
        # echo off must not silence it (the two echoes are independent).
        eng, output, logged, echoed, statuses, writes, do = dispatch_env
        flags = eng.ctx.ns("flags")
        flags["echo"] = True
        flags["echo_repl"] = False

        # Act
        do("ATZ")

        # Assert
        assert any("ATZ" in t for t in echoed), "device command echoed on echo flag"

    def test_device_echo_off_when_echo_flag_off(self, dispatch_env):
        """echo off silences device echo even when echo_repl is on."""
        # Arrange - echo off suppresses device echo even with echo_repl on.
        eng, output, logged, echoed, statuses, writes, do = dispatch_env
        flags = eng.ctx.ns("flags")
        flags["echo"] = False
        flags["echo_repl"] = True

        # Act
        do("ATZ")

        # Assert
        assert not any("ATZ" in t for t in echoed), "no device echo when echo off"

    def test_repl_echo_follows_echo_repl_not_echo_flag(self, dispatch_env):
        """Slash-command echo stays on with echo_repl on even when echo is off."""
        # Arrange - REPL/slash echo is gated by echo_repl; device echo off
        # must not silence it (the two echoes are independent).
        eng, output, logged, echoed, statuses, writes, do = dispatch_env
        flags = eng.ctx.ns("flags")
        flags["echo"] = False
        flags["echo_repl"] = True

        # Act
        do("/help")

        # Assert
        assert any("/help" in t for t in echoed), "REPL command echoed on echo_repl flag"


# ── wait_for_match / feed_lines ──────────────────────────────────


class TestWaitForMatch:
    def test_immediate_from_buffer(self, engine):
        """Match found in recent_lines buffer returns immediately."""
        # Arrange
        eng, _ = engine
        eng._recent_lines.append("OK")

        # Act
        actual = eng.wait_for_match(lambda line: "OK" in line, timeout=0.05)

        # Assert
        assert actual == "OK", "found in buffer"

    def test_timeout_returns_none(self, engine):
        """No match within timeout returns None."""
        # Arrange
        eng, _ = engine

        # Act
        actual = eng.wait_for_match(lambda line: "NOPE" in line, timeout=0.05)

        # Assert
        assert actual is None, "timed out"

    def test_match_via_feed_lines(self, engine):
        """Match found via feed_lines from another thread."""
        import threading

        # Arrange
        eng, _ = engine
        result = [None]

        def wait():
            result[0] = eng.wait_for_match(lambda line: "OK" in line, timeout=2.0)

        # Act
        t = threading.Thread(target=wait)
        t.start()
        import time

        time.sleep(0.05)  # let wait_for_match install predicate
        eng.feed_lines(["OK"])
        t.join(timeout=2.0)

        # Assert
        assert result[0] == "OK", "matched via feed_lines"

    def test_regex_predicate(self, engine):
        """Regex predicate matches correctly."""
        import re

        # Arrange
        eng, _ = engine
        eng._recent_lines.append("+TEMP: 23.5C")

        # Act
        actual = eng.wait_for_match(lambda line: bool(re.search(r"\d+\.\d+C", line)), timeout=0.05)

        # Assert
        assert actual == "+TEMP: 23.5C", "regex matched"


class TestFeedLines:
    def test_strips_ansi(self, engine):
        """Feed lines strips ANSI escape codes before buffering."""
        # Arrange
        eng, _ = engine

        # Act
        eng.feed_lines(["\x1b[32mOK\x1b[0m"])

        # Assert
        actual = list(eng._recent_lines)
        assert actual == ["OK"], "ANSI stripped"

    def test_buffers_without_predicate(self, engine):
        """Lines are buffered even when no predicate is active."""
        # Arrange
        eng, _ = engine
        assert eng._expect_predicate is None, "no predicate"

        # Act
        eng.feed_lines(["line1", "line2"])

        # Assert
        actual = list(eng._recent_lines)
        assert actual == ["line1", "line2"], "buffered"


class TestTakeRecentLines:
    def test_the_matching_line_is_kept_and_the_rest_stays(self, engine):
        """take_recent_lines returns the lines through the match, the match last; the lines after stay for the next take."""
        # Arrange
        eng, _ = engine
        eng.feed_lines(["boot", "ready: board", "after"])

        # Act
        first = eng.take_recent_lines(re.compile("^ready"))
        second = eng.take_recent_lines()

        # Assert
        assert first == (["boot", "ready: board"], True), "the ready line ends the take and is kept"
        assert second == (["after"], False), "a line after the match is not lost"

    def test_twice_without_a_match_takes_each_line_once(self, engine):
        """A take with no match empties the buffer; the next take gets only what came since."""
        # Arrange
        eng, _ = engine
        eng.feed_lines(["one", "two"])

        # Act
        first = eng.take_recent_lines(re.compile("never"))
        eng.feed_lines(["three"])
        second = eng.take_recent_lines(re.compile("never"))

        # Assert
        assert (first, second) == ((["one", "two"], False), (["three"], False))


class TestParseFlags:
    """Pure-function tests for the flag parser."""

    def test_no_declared_flags_passthrough(self):
        """With no declared flags, args are returned untouched."""
        # Arrange
        declared: dict[str, str] = {}

        # Act
        remaining, active, err = _parse_flags("foo --bar baz", declared)

        # Assert
        assert remaining == "foo --bar baz", "args unchanged"
        assert active == set(), "no flags recorded"
        assert err is None, "no error"

    def test_known_flag_stripped(self):
        """A declared flag is removed from args and recorded in the active set."""
        # Arrange
        declared = {"--table": "Use lookup table."}

        # Act
        remaining, active, err = _parse_flags("crc16-cms --table", declared)

        # Assert
        assert remaining == "crc16-cms", "flag stripped from args"
        assert active == {"--table"}, "flag recorded"
        assert err is None, "no error"

    def test_unknown_flag_returns_error_with_suggestion(self):
        """A typo close to a declared flag yields a 'did you mean' hint."""
        # Arrange
        declared = {"--table": "Use lookup table."}

        # Act
        _, _, err = _parse_flags("crc16-cms --tablet", declared)

        # Assert
        assert err is not None, "unknown flag should error"
        assert "--tablet" in err, "names the bad flag"
        assert "--table" in err, "suggests the close match"

    def test_alias_resolves_to_canonical(self):
        """Short aliases point at the canonical flag name."""
        # Arrange
        declared = {"--verbose": "Verbose mode.", "-v": "--verbose"}

        # Act
        remaining, active, err = _parse_flags("/run test.run -v", declared)

        # Assert
        assert "-v" not in remaining, "alias stripped"
        assert active == {"--verbose"}, "alias resolved to canonical"
        assert err is None, "no error"

    def test_double_dash_stops_parsing(self):
        """Tokens after ``--`` are treated as literal even if they look like flags."""
        # Arrange
        declared = {"--foo": "Foo."}

        # Act
        remaining, active, err = _parse_flags("a -- --foo b", declared)

        # Assert
        assert remaining == "a --foo b", "post-`--` tokens preserved"
        assert active == set(), "no flags consumed"
        assert err is None, "no error"

    def test_negative_number_not_a_flag(self):
        """Leading dash on a numeric token is not a flag lookup."""
        # Arrange
        declared = {"--foo": "Foo."}

        # Act
        remaining, active, err = _parse_flags("-5 --foo", declared)

        # Assert
        assert remaining == "-5", "negative number stays positional"
        assert active == {"--foo"}, "real flag still consumed"
        assert err is None, "no error"

    def test_resolve_flag_passthrough(self):
        """Canonical flag lookup returns the same name."""
        # Arrange
        declared = {"--table": "Use lookup table."}

        # Act
        actual = _resolve_flag("--table", declared)

        # Assert
        assert actual == "--table", "canonical resolves to itself"


class TestDispatchFlags:
    """Dispatch-level flag integration tests (parser + ctx.flag wiring)."""

    @pytest.fixture
    def flag_env(self, tmp_path):
        """Engine with a flag-declaring plugin registered; captures calls."""
        cfg = {"port": "COM4", "baud_rate": 115200}
        config_path = tmp_path / "test.cfg"
        config_path.write_text(json.dumps(cfg))

        output = []
        eng = ReplEngine(cfg, str(config_path), lambda t, c=None: output.append((t, c)))
        from termapy.plugins import IOHandle

        ctx = PluginContext(
            cfg=cfg,
            config_path=str(config_path),
            io=IOHandle(
                _write=lambda t, c=None: output.append((t, c)),
                _write_markup=lambda t: output.append((t, "markup")),
            ),
        )
        eng.set_context(ctx)

        # Capture what the handler saw.
        calls: list[tuple[str, set[str]]] = []

        def handler(ctx, args):
            calls.append((args, set(ctx._active_flags)))

        eng.register_plugin(
            PluginInfo(
                name="flag_test",
                args="<positional>",
                help="Test flag parsing.",
                handler=handler,
                flags={
                    "--table": "Use lookup table.",
                    "--verbose": "Verbose.",
                    "-v": "--verbose",
                },
            )
        )
        return eng, ctx, calls, output

    def test_flag_stripped_before_handler(self, flag_env):
        """Handler receives args without the flag token."""
        # Arrange
        eng, ctx, calls, _ = flag_env

        # Act
        eng.dispatch("flag_test crc16-cms --table")

        # Assert
        actual_args, actual_flags = calls[0]
        assert actual_args == "crc16-cms", "flag stripped"
        assert actual_flags == {"--table"}, "flag recorded on ctx"

    def test_ctx_flag_helper_returns_bool(self, flag_env):
        """ctx.flag() reports presence of a declared flag."""
        # Arrange
        eng, ctx, calls, _ = flag_env
        observed: list[bool] = []

        def handler(ctx, args):
            observed.append(ctx.flag("--table"))

        eng.register_plugin(
            PluginInfo(
                name="ft2",
                args="",
                help="h",
                handler=handler,
                flags={"--table": "Use table."},
            )
        )

        # Act
        eng.dispatch("ft2 --table")
        eng.dispatch("ft2")

        # Assert
        actual = observed
        expected = [True, False]
        assert actual == expected, f"{actual} == {expected}"

    def test_alias_resolves_via_ctx_flag(self, flag_env):
        """Short alias ``-v`` sets the canonical ``--verbose`` on the context."""
        # Arrange
        eng, ctx, calls, _ = flag_env

        # Act
        eng.dispatch("flag_test target -v")

        # Assert
        _, actual_flags = calls[0]
        assert actual_flags == {"--verbose"}, "alias canonicalized"

    def test_unknown_flag_is_failure_not_crash(self, flag_env):
        """Typos on declared-flag commands fail cleanly with a suggestion."""
        # Arrange
        eng, ctx, calls, output = flag_env

        # Act
        result = eng.dispatch("flag_test x --tablet")

        # Assert
        assert result.success is False, "unknown flag fails"
        assert "--tablet" in result.error, "names the bad flag"
        assert "--table" in result.error, "suggests the real flag"
        assert len(calls) == 0, "handler not called"

    def test_active_flags_reset_between_dispatches(self, flag_env):
        """ctx._active_flags is cleared after each command so state doesn't leak."""
        # Arrange
        eng, ctx, calls, _ = flag_env

        # Act
        eng.dispatch("flag_test x --table")
        # Next call on a command with no declared flags should see empty set.
        eng.register_plugin(
            PluginInfo(
                name="no_flags",
                args="",
                help="h",
                handler=lambda c, a: calls.append((a, set(c._active_flags))),
            )
        )
        eng.dispatch("no_flags")

        # Assert - the second handler invocation observed a clean slate.
        _, second_flags = calls[-1]
        assert second_flags == set(), "flags reset before next dispatch"


class TestDispatchCapabilities:
    """Dispatch-level capability gate tests."""

    @pytest.fixture
    def cap_env(self, tmp_path):
        """Engine with a configurable context capability set."""
        cfg = {"port": "COM4", "baud_rate": 115200}
        config_path = tmp_path / "test.cfg"
        config_path.write_text(json.dumps(cfg))

        output = []
        eng = ReplEngine(cfg, str(config_path), lambda t, c=None: output.append((t, c)))
        from termapy.plugins import IOHandle

        ctx = PluginContext(
            cfg=cfg,
            config_path=str(config_path),
            io=IOHandle(
                _write=lambda t, c=None: output.append((t, c)),
                _write_markup=lambda t: output.append((t, "markup")),
            ),
        )
        eng.set_context(ctx)
        return eng, ctx, output

    @pytest.mark.rule("oneshot-connects-on-need")
    @pytest.mark.rule("uses-port-declared")
    def test_needs_port_reads_the_declaration(self, cap_env):
        """A device line, a command declaring serial_connected and one declaring uses_port need the port; any other command, unknown ones included, does not."""
        # Arrange
        eng, _, _ = cap_env

        # Act
        actual = {
            line: eng.needs_port(line)
            for line in (
                "AT+VER",
                "/term.send AT",
                "/term.send.quiet AT",
                "/term.raw AT",
                "/proto.crc.find cmd=AT+PKT",
                "/proto.send 01 02",
                "/port.list",
                "/help",
                "/nope",
            )
        }

        # Assert
        expected = {
            "AT+VER": True,
            "/term.send AT": True,
            "/term.send.quiet AT": True,
            "/term.raw AT": True,
            "/proto.crc.find cmd=AT+PKT": True,
            "/proto.send 01 02": True,
            "/port.list": False,
            "/help": False,
            "/nope": False,
        }
        assert actual == expected

    def test_no_needs_runs_anywhere(self, cap_env):
        """A command with the default empty needs runs in a default env."""
        # Arrange
        eng, ctx, _ = cap_env
        called = []
        eng.register_plugin(
            PluginInfo(
                name="plain",
                args="",
                help="h",
                handler=_recorder(called),
            )
        )

        # Act
        result = eng.dispatch("plain")

        # Assert
        assert result.success is True, "default needs met by default env"
        assert called == [True], "handler invoked"

    def test_missing_capability_fails_with_message(self, cap_env):
        """Command gated when env lacks a declared capability."""
        # Arrange
        eng, ctx, _ = cap_env
        ctx.capabilities = CapabilitySet()  # explicit baseline, no extras
        called = []
        eng.register_plugin(
            PluginInfo(
                name="blocker",
                args="",
                help="h",
                handler=_recorder(called),
                needs=CapabilitySet(block_until=True),
            )
        )

        # Act
        result = eng.dispatch("blocker")

        # Assert
        assert result.success is False, "capability gap fails dispatch"
        assert "block_until" in result.error, "names the missing capability"
        assert called == [], "handler never invoked"

    def test_satisfied_capability_runs(self, cap_env):
        """Command runs when env provides the declared capability."""
        # Arrange
        eng, ctx, _ = cap_env
        ctx.capabilities = CapabilitySet(block_until=True)
        called = []
        eng.register_plugin(
            PluginInfo(
                name="blocker",
                args="",
                help="h",
                handler=_recorder(called),
                needs=CapabilitySet(block_until=True),
            )
        )

        # Act
        result = eng.dispatch("blocker")

        # Assert
        assert result.success is True, "env satisfies needs"
        assert called == [True], "handler invoked"

    def test_restricted_baseline_gates_ordinary_command(self, cap_env):
        """Flipping a baseline capability off gates commands that didn't
        declare anything special, while a dynamic capability is live.

        The fixture has a config loaded, so ``config_loaded`` is live: until
        2026-10-16 the engine merged the dynamic fields with ``union``, which
        re-granted every baseline the sandbox had turned off.
        """
        # Arrange - sandbox environment without serial_io.
        eng, ctx, _ = cap_env
        ctx.capabilities = CapabilitySet(serial_io=False)
        called = []
        # Ordinary command: default CapabilitySet() has serial_io=True.
        eng.register_plugin(
            PluginInfo(
                name="sender",
                args="",
                help="h",
                handler=_recorder(called),
            )
        )

        # Act
        result = eng.dispatch("sender")

        # Assert - sandbox's baseline gap is detected.
        assert result.success is False, "sandbox gates the command"
        assert "serial_io" in result.error, "reports baseline gap"
        assert called == [], "handler never invoked"

    @pytest.mark.rule("failure-is-failure")
    def test_a_closed_port_answers_not_connected(self, cap_env):
        """A command that needs an open port answers Disconnected., as handlers do.

        The gate used to name the capability (``requires: serial_connected
        (not available in this environment)``), which reads as a permanent
        environment limit for what is session state (review 2026-10-15, S5).
        """
        # Arrange -- the context's serial handle reports no open port
        eng, _, _ = cap_env
        called = []
        eng.register_plugin(
            PluginInfo(
                name="sender",
                args="",
                help="h",
                handler=_recorder(called),
                needs=CapabilitySet.SERIAL_CONNECTED,
            )
        )

        # Act
        result = eng.dispatch("sender")

        # Assert
        assert (result.success, result.error) == (False, STATE_MESSAGES["serial_connected"]), (
            "the state, not the environment"
        )
        assert called == [], "handler never invoked"

    def test_a_closed_port_with_another_gap_names_the_environment(self, cap_env):
        """When an environment need is missing too, the gate names every gap: connecting would not help."""
        # Arrange -- no interactive session and no open port
        eng, ctx, _ = cap_env
        ctx.capabilities = CapabilitySet()
        eng.register_plugin(
            PluginInfo(
                name="xfer",
                args="",
                help="h",
                handler=lambda c, a: None,
                needs=CapabilitySet.SERIAL_INTERACTIVE,
            )
        )

        # Act
        result = eng.dispatch("xfer")

        # Assert
        expected = (
            "/xfer requires the serial_connected, interactive capabilities; "
            "not available in this environment"
        )
        assert result.error == expected

    def _register_needing(self, eng, needs, called):
        """Register a ``lister`` that records each run, declaring ``needs``."""
        eng.register_plugin(
            PluginInfo(
                name="lister",
                args="",
                help="h",
                handler=_recorder(called),
                needs=needs,
            )
        )

    @pytest.mark.rule("test-messages-through-owner")
    @pytest.mark.rule("state-answered-by-gate")
    def test_the_gates_answers_read_exactly_so(self):
        """The one place the answers' text is pinned; scripts and agents match on it.

        Every other test compares against ``STATE_MESSAGES``, so changing
        what a user reads is this one deliberate edit, not a sweep.
        """
        assert STATE_MESSAGES == {
            "config_loaded": "No config loaded.",
            "serial_connected": "Disconnected.",
            "port_settings": "Not available on a socket:// port: it carries bytes, not port settings or lines.",
            "local_timing": "Not available on a network port: the network changes the timing.",
            "profile_loaded": "No profile loaded.",
            "symbols_loaded": "No symbols loaded.",
            "capture_idle": "Capture already active - use {prefix}cap.stop first.",
            "script_idle": "Not available in a script.",
        }

    @pytest.mark.rule("state-answered-by-gate")
    def test_no_config_answers_no_config_loaded(self, cap_env):
        """A command that needs a config answers No config loaded. before its handler runs."""
        # Arrange -- the session has no config
        eng, ctx, _ = cap_env
        ctx.config_path = ""
        called = []
        self._register_needing(eng, CapabilitySet.CONFIG_LOADED, called)

        # Act
        result = eng.dispatch("lister")

        # Assert
        assert (result.success, result.error) == (False, STATE_MESSAGES["config_loaded"]), (
            "the state, not the environment"
        )
        assert called == [], "handler never invoked"

    @pytest.mark.rule("state-answered-by-gate")
    def test_no_config_and_no_port_answers_the_config_first(self, cap_env):
        """Missing both, the gate names the config, since loading one may open the port."""
        # Arrange -- no config, and the context reports no open port
        eng, ctx, _ = cap_env
        ctx.config_path = ""
        self._register_needing(eng, CapabilitySet(config_loaded=True, serial_connected=True), [])

        # Act
        result = eng.dispatch("lister")

        # Assert
        assert result.error == STATE_MESSAGES["config_loaded"], "the config before the port"

    @pytest.mark.rule("state-answered-by-gate")
    def test_loading_a_config_opens_the_gate(self, cap_env):
        """config_loaded is read per dispatch: the command refused without a config runs once one is loaded."""
        # Arrange
        eng, ctx, _ = cap_env
        config_path = ctx.config_path
        called = []
        self._register_needing(eng, CapabilitySet.CONFIG_LOADED, called)

        # Act -- unload, try; load, try again
        ctx.config_path = ""
        refused = eng.dispatch("lister")
        ctx.config_path = config_path
        ran = eng.dispatch("lister")

        # Assert
        assert refused.error == STATE_MESSAGES["config_loaded"], "refused while no config is loaded"
        assert ran.success, f"runs once the config is back: {ran.error}"
        assert called == [True], "the handler ran once, for the second dispatch"


class TestOneScriptAtATime:
    """T6: two outermost scripts must not run against one device.

    ``_run_script`` is a non-exclusive worker and the picker launch path
    took no lock, so a second launch simply started a second run -- two
    command streams interleaving on one port and one shared
    ``PluginContext``.  The engine now owns the rule for every frontend:
    the thread executing the run owns it, nesting is that same thread, and
    anyone else is refused.
    """

    def _engine(self, tmp_path, script_text="/print hi\n"):
        """A run-ready engine at depth 0 with operator filesystem caps."""
        # Reuse the run_script harness -- same engine shape, same script on
        # disk.  It pre-sets depth=1 so run_script can be driven in
        # isolation; these tests drive the real outermost entry instead.
        eng, output, writes, script = TestRunScript()._make_engine(tmp_path, script_text)
        eng._script_depth = 0
        caps = CapabilitySet(filesystem_unconfined=True)
        eng.ctx.capabilities = caps
        return eng, output, script

    @pytest.mark.rule("script-single-owner")
    def test_a_second_launch_from_another_thread_is_refused(self, tmp_path):
        """Another thread's launch mid-run is refused as already running, depth unchanged."""
        # Arrange -- a run in progress, owned by this thread
        eng, _, script = self._engine(tmp_path)
        path, first = eng.start_script(str(script))
        assert first.success and path is not None, "precondition: first run started"

        # Act -- the picker path, a button, or another frontend
        box: list = []
        other = threading.Thread(target=lambda: box.append(eng.start_script(str(script))))
        other.start()
        other.join(5)

        # Assert
        second_path, second = box[0]
        assert second_path is None, "the second launch must not get a script path"
        assert second.success is False, (
            "a second outermost script would interleave two command streams onto one device"
        )
        assert "already running" in second.error, (
            f"the refusal should say why, got {second.error!r}"
        )
        assert eng._script_depth == 1, "the refused launch must not bump the depth"

    def test_nesting_on_the_owning_thread_is_allowed(self, tmp_path):
        """A nested /run on the owning thread is allowed and deepens the run to 2."""
        # Arrange
        eng, _, script = self._engine(tmp_path)
        eng.start_script(str(script))

        # Act -- what a nested /run does: same thread, inline
        nested_path, nested = eng.start_script(str(script))

        # Assert
        assert nested.success is True, "a nested /run on the owning thread is legal"
        assert nested_path is not None, "nesting resolves the script path"
        actual = eng._script_depth
        assert actual == 2, f"nesting deepens the run, got depth {actual}"

    @pytest.mark.rule("script-single-owner")
    def test_ownership_is_released_when_the_run_ends(self, tmp_path):
        """A finished run releases ownership so another thread can start the next one."""
        # Arrange -- one complete run, start to finish
        eng, _, script = self._engine(tmp_path)
        path, _ = eng.start_script(str(script))
        eng.run_script(path)
        assert eng._script_depth == 0, "precondition: the run finished"

        # Act -- a different thread launches the next one
        box: list = []
        other = threading.Thread(target=lambda: box.append(eng.start_script(str(script))))
        other.start()
        other.join(5)

        # Assert
        _, result = box[0]
        assert result.success is True, (
            "ownership must be released at the end of the run, or the first "
            "script permanently locks out every later one"
        )

    def test_the_running_thread_owns_the_run_not_the_launching_one(self, tmp_path):
        """A run launched on one thread and run on another is owned by the running one.

        If ownership stayed with the launching thread, every nested ``/run``
        would be refused as a second script.
        """
        # Arrange
        eng, _, script = self._engine(tmp_path, "/print outer\n")
        path, _ = eng.start_script(str(script))  # launched on THIS thread

        # Act -- the run happens somewhere else, then nests from there
        nested: list = []

        def run_elsewhere() -> None:
            eng.run_script(path)
            # depth is back to 0 here; nesting mid-run is covered above.
            nested.append(eng.start_script(str(script)))

        worker = threading.Thread(target=run_elsewhere)
        worker.start()
        worker.join(5)

        # Assert
        _, result = nested[0]
        assert result.success is True, (
            "the thread that executes the script owns it; a launch from that "
            "thread must not be mistaken for a competing frontend"
        )


def _wire_script_slots(eng) -> None:
    """Wire the ctx.internal script slots a real host provides.

    ``TestRunScript._make_engine`` builds a PluginContext with the io and
    serial handles only, so ``ctx.internal`` keeps its inert defaults --
    ``in_script`` always False and a stop event of its own.  ``/stop`` and
    ``/repeat`` both read those, so without this they cannot interact at
    all.  These slots are exactly what
    ``TerminalHost._build_internal_handle`` sets in production.
    """
    internal = eng.ctx.internal
    internal.in_script = lambda: eng.in_script
    internal.in_sequence = lambda: eng.in_sequence
    internal.script_stop_event = eng._script_stop
    # /repeat re-dispatches its cmd= through ctx.dispatch, which is an inert
    # lambda on a bare engine; route it back into the engine the way
    # dispatch_full does for a slash command.
    eng.ctx.dispatch = lambda line: eng.dispatch(
        line[len(eng.prefix) :] if line.startswith(eng.prefix) else line
    )


class TestRepeatDoesNotEraseAScriptStop:
    """T3: ``/repeat`` cleared the engine's shared stop event.

    A stop requested mid-repeat was acknowledged in the UI, erased by
    ``/repeat`` on its way out, and the enclosing script ran to completion.
    """

    def test_a_stop_inside_repeat_aborts_the_script(self, tmp_path):
        """A /stop inside /repeat stays set and aborts the lines after the repeat."""
        # Arrange -- /stop fires on the first iteration; the line after the
        # repeat must never run.
        eng, output, writes, script = TestRunScript()._make_engine(
            tmp_path, "/repeat count=5 cmd=/stop\n/print SHOULD-NOT-RUN\n"
        )
        _wire_script_slots(eng)

        # Act
        eng.run_script(script)

        # Assert
        text = " ".join(t for t, _ in output)
        assert "SHOULD-NOT-RUN" not in text, (
            "/repeat must leave the script's stop flag set so the enclosing "
            f"run aborts. Output was: {text!r}"
        )
        assert eng._script_stop.is_set(), (
            "the stop belongs to the script; /repeat must not consume it"
        )

    def test_interactive_repeat_still_clears_a_stale_stop(self, tmp_path):
        """Outside a script /repeat IS the outermost cancellable operation.

        A stale ``set()`` from an earlier Escape would otherwise abort the
        next ``/repeat`` before its first iteration.
        """
        # Arrange -- no script running, stop flag left set by an earlier run
        eng, output, writes, _ = TestRunScript()._make_engine(tmp_path, "")
        _wire_script_slots(eng)
        eng._script_depth = 0
        eng._script_stop.set()

        # Act
        result = eng.dispatch("repeat count=2 cmd=/print tick")

        # Assert
        assert result.success is True, "an interactive repeat runs"
        actual = result.value
        assert actual == 2, f"both iterations should run, got {actual!r}"


# -- Universal --json flag --------------------------------------------------


class TestJsonFlag:
    """``--json`` on any command renders the result as a JSON envelope."""

    def _last_envelope(self, output):
        """Parse the last written line as the JSON envelope."""
        assert output, "an envelope line was written"
        text, _color = output[-1]
        return json.loads(text)

    @pytest.mark.rule("envelope-is-the-whole-answer")
    def test_a_clicking_frontend_sends_its_linked_lines_into_the_envelope(self, engine):
        """With a segments writer installed, as the TUI has, /help --json puts its linked lines in output_lines and prints none beside the envelope."""
        # Arrange -- a frontend that can click: a linked line would land here
        eng, output = engine
        leaked: list = []
        eng.ctx.io._write_segments = lambda segments, color=None: leaked.append(segments)

        # Act
        eng.dispatch("help --json")

        # Assert
        envelope = self._last_envelope(output)
        assert leaked == [], "no linked line printed beside the envelope"
        captured = envelope["output_lines"]
        assert any(line.startswith("/help.idioms") for line in captured), (
            f"the linked idioms line is captured, not printed: {captured}"
        )

    @pytest.mark.rule("envelope-is-the-whole-answer")
    def test_silent_withholds_linked_lines_too(self, engine):
        """--silent prints nothing at all, a clickable row included."""
        # Arrange
        eng, output = engine
        leaked: list = []
        eng.ctx.io._write_segments = lambda segments, color=None: leaked.append(segments)
        output.clear()

        # Act
        eng.dispatch("help --silent")

        # Assert
        assert leaked == [] and output == [], "silent means silent on every channel"

    @pytest.mark.rule("json-is-a-shape")
    @pytest.mark.parametrize(
        ("level", "lines"),
        [
            ("normal", ["the answer", "the detail"]),
            ("quiet", ["the answer"]),
            ("silent", []),
        ],
    )
    def test_the_level_decides_how_much_and_json_the_shape(self, engine, level, lines):
        """The lines a level prints as text are the lines the envelope carries; --silent prints no envelope either."""
        # Arrange -- a command with an answer and a detail line
        eng, output = engine

        def _handler(ctx, args):
            """Answer with a detail line beside it."""
            ctx.io.result("the answer")
            ctx.io.output("the detail")
            return CmdResult.ok(value="the answer")

        eng.register_hook(
            Command(name="shape_probe", help="Answer with a detail line.", handler=_handler)
        )
        output.clear()

        # Act
        eng.dispatch(f"shape_probe --{level}")
        as_text = [text for text, _ in output]
        output.clear()
        eng.dispatch(f"shape_probe --{level} --json")
        envelopes = [json.loads(text) for text, _ in output]

        # Assert
        assert as_text == lines, "the level decides which lines print as text"
        if level == "silent":
            assert envelopes == [], "silent prints no envelope"
        else:
            carried = [(envelope["value"], envelope["output_lines"]) for envelope in envelopes]
            assert carried == [("the answer", lines)], "one envelope carrying the same lines"

    def test_converted_command_envelope(self, engine):
        """A data-producing command gives the fixed seven-key envelope with data, no prose."""
        # Arrange
        eng, output = engine
        eng.dispatch("var.set PORT COM9")
        output.clear()

        # Act
        result = eng.dispatch("var --json")

        # Assert
        envelope = self._last_envelope(output)
        expected_keys = {
            "cmd",
            "success",
            "error",
            "value",
            "data",
            "output_lines",
            "elapsed_s",
        }
        assert set(envelope.keys()) == expected_keys, (
            "terminal envelope is the fixed seven-key core"
        )
        assert envelope["success"] is True, "dispatch succeeded"
        assert envelope["data"]["user"] == {"PORT": "COM9"}, "structured namespaces in data"
        assert envelope["output_lines"] == [], "converted command: data only, no captured prose"
        assert result.data is not None, "CmdResult carries data too"

    def test_unconverted_command_answer_is_captured(self, engine):
        """A command without data has its prose captured into output_lines, flattened."""
        # Arrange -- /print.r has no data, and prints markup; in JSON mode
        # its whole answer must arrive in the envelope, not print above it.
        # (/help would be the natural pick but its landscape reads
        # ctx.internal.plugins, which only a HOST wires -- empty in this
        # bare engine.)
        eng, output = engine
        output.clear()

        # Act
        eng.dispatch("print.r [bold]echo[/] on --json")

        # Assert
        assert len(output) == 1, "one line total: the envelope IS the answer, no prose printed"
        envelope = self._last_envelope(output)
        assert envelope["data"] is None, "no structured form for /print.r"
        actual = [line.strip() for line in envelope["output_lines"]]
        expected = ["echo on"]
        assert actual == expected, "the printed line is captured with its markup flattened"

    def test_unknown_command_is_enveloped(self, engine):
        """An unknown command fails inside the envelope, with no extra red error line."""
        # Arrange
        eng, output = engine

        # Act
        result = eng.dispatch("nope_not_a_command --json")

        # Assert
        envelope = self._last_envelope(output)
        assert envelope["success"] is False, "failure carried in the field"
        assert "Unknown command" in envelope["error"], "error in the field"
        assert envelope["data"] is None, "no data for a failed lookup"
        assert not any(color == "red" for _text, color in output), (
            "no separate red error line: error is a field, not a second render"
        )
        assert result.success is False, "CmdResult still reports failure"

    def test_flag_stripped_from_args(self, engine):
        """--json is removed before the handler sees args and is absent from cmd."""
        # Arrange -- /print echoes its args; the flag must not be in them
        eng, output = engine

        # Act
        eng.dispatch("print hello --json")

        # Assert
        envelope = self._last_envelope(output)
        assert envelope["value"] == "hello", "--json removed before the handler"
        assert "--json" not in envelope["cmd"], "cmd shows the effective call"

    def test_wants_data_restored_after_dispatch(self, engine):
        """--json sets wants_data for one call only; the session stays prose."""
        # Arrange
        eng, output = engine

        # Act
        eng.dispatch("var --json")

        # Assert
        assert eng.ctx._wants_data is False, "per-call flag restored; the session default is prose"

    def test_silent_suppresses_the_envelope(self, engine):
        """--silent wins over --json: nothing renders, but the result keeps its data."""
        # Arrange
        eng, output = engine
        output.clear()

        # Act -- silent gates the result channel the envelope rides on
        result = eng.dispatch("var --json --silent")

        # Assert
        assert output == [], "--silent wins: nothing rendered"
        assert result.data is not None, "the data still exists on the result"

    def test_quiet_still_emits_the_envelope(self, engine):
        """--quiet still prints the envelope, since it rides the result channel."""
        # Arrange -- result channel shows at quiet+
        eng, output = engine
        output.clear()

        # Act
        eng.dispatch("var --json --quiet")

        # Assert
        envelope = self._last_envelope(output)
        assert envelope["success"] is True, "envelope rides the result channel"


class TestRequestModeSessionJson:
    """``request_mode`` is the session dial: termapy commands envelope too."""

    @pytest.fixture(autouse=True)
    def _front_end_not_mcp(self, monkeypatch):
        """Isolate FRONT_END: a sibling MCP test file on this worker leaves
        the module-global at "mcp", and the render gate would then skip the
        envelope these tests assert on."""
        from termapy import variables as _variables

        monkeypatch.setattr(_variables, "_LAUNCH_VARS", dict(_variables._LAUNCH_VARS))
        _variables.set_launch_var("FRONT_END", "test")

    def test_termapy_command_envelopes_without_flag(self, engine):
        """With request_mode on, a plain command renders an envelope with no --json."""
        # Arrange
        eng, output = engine
        eng._apply_cfg("request_mode", True)
        output.clear()

        # Act -- no --json flag; the session mode alone does it
        result = eng.dispatch("var")

        # Assert
        text, _color = output[-1]
        envelope = json.loads(text)
        assert envelope["success"] is True, "termapy command enveloped"
        assert "data" in envelope, "structured data field present"
        assert result.data is not None, "converted command produced data"

    def test_off_returns_to_prose(self, engine):
        """Turning request_mode back off restores plain prose output."""
        # Arrange
        eng, output = engine
        eng._apply_cfg("request_mode", True)
        eng._apply_cfg("request_mode", False)
        output.clear()

        # Act
        eng.dispatch("print hello")

        # Assert -- plain prose, not an envelope
        text, _color = output[-1]
        with pytest.raises(json.JSONDecodeError):
            json.loads(text)

    def test_mcp_frontend_skips_the_render(self, engine, monkeypatch):
        """Under MCP no envelope is printed, since MCP's response already carries it."""
        # Arrange -- MCP delivers data on its outer response envelope;
        # rendering here too would duplicate it into output_lines.
        from termapy import variables as _variables

        eng, output = engine
        monkeypatch.setattr(_variables, "_LAUNCH_VARS", dict(_variables._LAUNCH_VARS))
        _variables.set_launch_var("FRONT_END", "mcp")
        eng._apply_cfg("request_mode", True)
        output.clear()

        # Act
        result = eng.dispatch("var")

        # Assert -- data still produced (wants_data is MCP's session
        # default), but no envelope line printed by the dispatcher
        assert all(not text.lstrip().startswith("{") for text, _color in output), (
            "no dispatcher-rendered envelope under MCP"
        )
        assert result.value, "value still flows to the MCP response"


# -- seq counters across threads ------------------------------------------------


@contextlib.contextmanager
def _contended():
    """Threads take turns as often as the interpreter allows, so a race shows with the GIL too.

    On a free-threaded build the threads run at once and the switch
    interval is moot; with a GIL a thread otherwise keeps it for 5 ms,
    which hides a window a few bytecodes wide.
    """
    before = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        yield
    finally:
        sys.setswitchinterval(before)


def _run_together(*bodies) -> list[BaseException]:
    """Run each body on a thread of its own, all released at once; the exceptions they raised."""
    errors: list[BaseException] = []
    start = threading.Barrier(len(bodies))

    def runner(body) -> None:
        start.wait()
        try:
            body()
        except BaseException as e:  # noqa: BLE001 -- the test asserts on whatever a body raised
            errors.append(e)

    threads = [threading.Thread(target=runner, args=(body,)) for body in bodies]
    with _contended():
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
    return errors


@pytest.mark.rule("seq-expansion-atomic")
class TestSeqCountersAcrossThreads:
    """Every command expands its line on its own thread; the seq counters hold through all of them."""

    def test_increments_on_several_threads_lose_none(self, engine):
        """Eight threads bumping {seq1+} 500 times each leave counter 1 at 4000."""
        # Arrange
        eng, _output = engine
        threads, rounds = 8, 500

        def bump() -> None:
            for _ in range(rounds):
                eng._expand_template("step {seq1+}")

        # Act
        errors = _run_together(*[bump] * threads)

        # Assert
        assert errors == [], "no thread failed"
        actual = eng.ctx.ns("seq")[1]
        expected = threads * rounds
        assert actual == expected, "an increment read before another's write-back is lost"

    def test_a_line_without_seq_never_hides_a_counter(self, engine):
        """A reader of counter 1 sees it throughout while another thread expands plain lines (the 3.15t failure)."""
        # Arrange
        eng, _output = engine
        seq = eng.ctx.ns("seq")
        seq[1] = 5
        seen: list[object] = []
        done = threading.Event()

        def expand_plain_lines() -> None:
            try:
                for _ in range(5000):
                    eng._expand_template("port.dtr")
            finally:
                done.set()

        def read_the_counter() -> None:
            while not done.is_set():
                seen.append(seq.get(1))

        # Act
        errors = _run_together(expand_plain_lines, read_the_counter)

        # Assert
        assert errors == [], "no thread failed"
        actual = {value for value in seen if value != 5}
        assert actual == set(), "a line with no {seq} wrote the counters and hid one"

    def test_a_config_load_on_another_thread_breaks_no_expansion(self, engine):
        """Expansions go on while another thread empties and reseeds the namespace, as a load does (the 3.14t failure)."""
        # Arrange
        eng, _output = engine

        def expand() -> None:
            for _ in range(3000):
                eng._expand_template("step {seq1+} at {starttime}")

        def load() -> None:
            for _ in range(3000):
                eng.ctx._reset_namespaces()
                eng.ctx.ns("seq")["_start_time"] = "20261203_000000"

        # Act
        errors = _run_together(expand, load)

        # Assert
        assert errors == [], "an expansion raised while the namespace was being emptied"

    def test_threads_asking_for_one_new_namespace_get_the_same_dict(self, engine):
        """Eight threads asking for the same 2000 new namespaces get one dict per name, so no write lands in a lost one."""
        # Arrange
        eng, _output = engine
        names = [f"fresh{i}" for i in range(2000)]
        got: dict[str, set[int]] = {name: set() for name in names}

        def ask() -> None:
            for name in names:
                got[name].add(id(eng.ctx.ns(name)))

        # Act
        errors = _run_together(*[ask] * 8)

        # Assert
        assert errors == [], "no thread failed"
        actual = [name for name, ids in got.items() if len(ids) > 1]
        assert actual == [], "two dicts under one name: a write to the first is lost"
