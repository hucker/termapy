"""Unit tests for TerminalHost - context builders, serial I/O, hooks."""

from __future__ import annotations

import json
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from serial import SerialException

from termapy.capture import CaptureEngine
from termapy.defaults import default_cfg
from termapy.folders import FOLDERS
from termapy.plugins import CmdResult, Command, InternalHandle, LifecycleHook, PluginContext
from termapy.plugins.capabilities import STATE_MESSAGES
from termapy.repl import ReplEngine
from termapy.serial_engine import SerialEngine
from termapy.terminal_host import TerminalHost

# -- Concrete stub for testing -----------------------------------------------


class _StubHost(TerminalHost):
    """Minimal concrete TerminalHost for testing base class methods."""

    def __init__(self, cfg: dict, config_path: str, engine, repl, capture):
        self.cfg = cfg
        self.config_path = config_path
        self._engine = engine
        self.repl = repl
        self._capture = capture
        self.prefix = "/"
        self._output: list[str] = []
        self._markup: list[str] = []
        self._status_msgs: list[str] = []
        self._log_msgs: list[tuple[str, str]] = []

    def write(self, text: str, color: str = "") -> None:
        self._output.append(text)

    def write_markup(self, text: str) -> None:
        self._markup.append(text)

    def status(self, text: str, color: str = "") -> None:
        self._status_msgs.append(text)

    def _log(self, direction: str, text: str) -> None:
        self._log_msgs.append((direction, text))

    def _start_reader(self) -> None:
        pass

    def _confirm(self, message: str) -> bool:
        return True


# -- Fixtures ----------------------------------------------------------------


@pytest.fixture
def host(tmp_path):
    """Create a _StubHost with mocked engines."""
    cfg = {
        "port": "COM99",
        "baud_rate": 115200,
        "eol": "\r",
        "encoding": "utf-8",
        "cmd_prefix": "/",
    }
    config_path = tmp_path / "test_cfg" / "test.cfg"
    config_path.parent.mkdir()
    config_path.write_text(json.dumps(cfg))
    for sub in ("plugin", "ss", "run", "proto", "cap", "prof"):
        (config_path.parent / sub).mkdir(exist_ok=True)

    mock_engine = MagicMock(spec=SerialEngine)
    mock_engine.is_connected = False
    mock_engine.serial_port = None
    mock_engine.port_obj = None
    mock_engine.last_error = ""

    mock_capture = MagicMock(spec=CaptureEngine)
    mock_capture.active = False

    repl = ReplEngine(cfg, str(config_path), write=lambda t, c="": None)

    h = _StubHost(cfg, str(config_path), mock_engine, repl, mock_capture)
    return h


# -- _build_internal_handle -------------------------------------------------------


class TestBuildSerialHandle:
    """Serial lifecycle verbs delegate to the host (moved off ctx.internal)."""

    def test_connect_callback_wired(self, host):
        """ctx.serial.connect reaches host._connect with the port name unchanged and the status line left quiet."""
        # Arrange
        host._connect = MagicMock()

        # Act
        serial = host._build_plugin_context(host._build_internal_handle()).serial
        serial.connect("COM1")

        # Assert
        # connect delegates to host (the mock method raises on mismatch);
        # report=False because the command answers for a failure itself.
        host._connect.assert_called_once_with("COM1", report=False)

    def test_disconnect_callback_wired(self, host):
        """ctx.serial.disconnect reaches host._disconnect."""
        # Arrange
        host._disconnect = MagicMock()

        # Act
        serial = host._build_plugin_context(host._build_internal_handle()).serial
        serial.disconnect()

        # Assert
        # disconnect delegates to host
        host._disconnect.assert_called_once()

    def test_apply_port_effects_wired(self, host):
        """ctx.serial.apply_port_effects reaches host._apply_port_effects."""
        # Arrange
        host._apply_port_effects = MagicMock()

        # Act
        serial = host._build_plugin_context(host._build_internal_handle()).serial
        serial.apply_port_effects({"cfg_update": {"port": "COM2"}})

        # Assert
        # apply_port_effects delegates to host
        host._apply_port_effects.assert_called_once()


class TestBuildInternalHandle:
    def test_returns_internal_handle(self, host):
        """_build_internal_handle yields the InternalHandle type that ctx.internal expects."""
        # Act
        api = host._build_internal_handle()

        # Assert
        assert isinstance(api, InternalHandle), "returns InternalHandle instance"

    def test_start_capture_wired(self, host):
        """InternalHandle.start_capture forwards its keyword args to host._start_capture."""
        # Arrange
        host._start_capture = MagicMock(return_value=True)

        # Act
        api = host._build_internal_handle()
        api.start_capture(mode="text", path="/tmp/x")

        # Assert
        # start_capture delegates to host
        host._start_capture.assert_called_once_with(mode="text", path="/tmp/x")

    def test_script_stop_event_wired(self, host):
        """script_stop_event is the REPL's own stop event, not a copy, so a stop propagates."""
        # Act
        api = host._build_internal_handle()

        # Assert
        assert api.script_stop_event is host.repl._script_stop, (
            "script_stop_event is repl's stop event"
        )


# -- _build_plugin_context ---------------------------------------------------


class TestBuildPluginContext:
    def test_returns_plugin_context(self, host):
        """_build_plugin_context yields a real PluginContext for handlers."""
        # Arrange
        api = host._build_internal_handle()

        # Act
        ctx = host._build_plugin_context(api)

        # Assert
        assert isinstance(ctx, PluginContext), "returns PluginContext instance"

    def test_cfg_wired(self, host):
        """ctx.cfg is the host's live cfg dict, so a handler's edits are the host's."""
        # Arrange
        api = host._build_internal_handle()

        # Act
        ctx = host._build_plugin_context(api)

        # Assert
        assert ctx.cfg is host.cfg, "cfg is the host's cfg dict"

    def test_config_path_wired(self, host):
        """ctx.config_path carries the host's config path."""
        # Arrange
        api = host._build_internal_handle()

        # Act
        ctx = host._build_plugin_context(api)

        # Assert
        assert ctx.config_path == host.config_path, "config_path matches host"

    def test_serial_write_wired(self, host):
        """ctx.serial.write sends bytes through the engine's port unchanged."""
        # Arrange
        api = host._build_internal_handle()
        ctx = host._build_plugin_context(api)
        host.engine.serial_port = MagicMock()

        # Act
        ctx.serial.write(b"\x01\x02")

        # Assert
        # serial.write delegates through host
        host.engine.serial_port.write.assert_called_once_with(b"\x01\x02")

    def test_directories_wired(self, host):
        """Every ctx.fs data folder, one per FOLDERS row, is under the host's config folder."""
        # Arrange
        api = host._build_internal_handle()

        # Act
        ctx = host._build_plugin_context(api)

        # Assert
        actual = {spec.name: ctx.fs.folder(spec.name) for spec in FOLDERS}
        expected = {spec.name: Path(host.config_path).parent / spec.name for spec in FOLDERS}
        assert actual == expected, "each folder is its row under the config's folder"

    def test_is_connected_wired(self, host):
        """ctx.serial.is_connected reads live engine state, set after the context was built."""
        # Arrange
        api = host._build_internal_handle()
        ctx = host._build_plugin_context(api)
        host.engine.is_connected = True

        # Act
        actual = ctx.serial.is_connected()

        # Assert
        assert actual is True, "is_connected reflects engine state"

    def test_confirm_wired(self, host):
        """With the confirm_dialog capability, ctx.ui.confirm returns host._confirm's answer."""
        # Arrange -- TUI capability is needed for ctx.ui.confirm
        api = host._build_internal_handle()
        ctx = host._build_plugin_context(api)
        from termapy.plugins import CapabilitySet

        ctx.capabilities = CapabilitySet(confirm_dialog=True)
        ctx.ui.capabilities = ctx.capabilities

        # Act
        actual = ctx.ui.confirm("proceed?")

        # Assert
        assert actual is True, "confirm delegates to host._confirm (returns True in stub)"


class TestALoadMovesTheFolders:
    """A config load sets the config's path once, and every ctx.fs folder follows it."""

    def test_every_folder_is_the_loaded_configs(self, cli, tmp_path):
        """After /cfg.load, each FOLDERS row resolves under the new config's folder, none under the old."""
        # Arrange
        second = tmp_path / "second" / "second.cfg"
        second.parent.mkdir()
        second.write_text(json.dumps({**default_cfg(), "auto_connect": False}), encoding="utf-8")

        # Act
        result = cli.repl.dispatch(f"cfg.load {second}")

        # Assert
        assert result.success, result.error
        actual = {spec.name: cli.repl.ctx.fs.folder(spec.name) for spec in FOLDERS}
        expected = {spec.name: second.parent / spec.name for spec in FOLDERS}
        assert actual == expected, "every folder follows the load"


# -- _init_flags -------------------------------------------------------------


class TestInitFlags:
    def test_device_echo_seeded_from_cfg_when_allowed(self, host):
        """On an echoing host, cfg echo=True seeds the echo flag; output_level starts normal."""
        # Arrange -- device_echo_allowed=True (TUI/CLI); flags["echo"] is
        # seeded from cfg['echo'], the same pattern as hex_mode.
        host.cfg["echo"] = True
        api = host._build_internal_handle()
        host.ctx = host._build_plugin_context(api)

        # Act
        host._init_flags(device_echo_allowed=True)

        # Assert
        flags = host.ctx.ns("flags")
        assert flags["echo"] is True, "echo seeded True from cfg['echo']"
        assert flags["output_level"] == "normal", "output_level defaults to normal"

    def test_device_echo_off_when_cfg_off(self, host):
        """cfg echo=False keeps device echo off even on a host allowed to echo."""
        # Arrange -- host may echo, but cfg says off -> flag off.
        host.cfg["echo"] = False
        api = host._build_internal_handle()
        host.ctx = host._build_plugin_context(api)

        # Act
        host._init_flags(device_echo_allowed=True)

        # Assert
        assert host.ctx.ns("flags")["echo"] is False, (
            "echo seeded from cfg (off) even when the host may echo"
        )

    def test_device_echo_forced_off_for_non_echoing_host(self, host):
        """A non-echoing host (MCP) forces device echo off even when cfg turns it on."""
        # Arrange -- MCP passes device_echo_allowed=False; force off
        # regardless of cfg (no terminal to echo to).
        host.cfg["echo"] = True
        api = host._build_internal_handle()
        host.ctx = host._build_plugin_context(api)

        # Act
        host._init_flags(device_echo_allowed=False)

        # Assert
        assert host.ctx.ns("flags")["echo"] is False, (
            "echo forced off for MCP even when cfg['echo'] is True"
        )

    def test_echo_repl_from_host_default_not_cfg(self, host):
        """echo_repl comes from the host default, independent of the cfg device-echo key."""
        # Arrange -- echo_repl is session-only with a per-host default:
        # TUI passes True, CLI/MCP False.  It is not read from cfg.
        host.cfg["echo"] = False  # device echo unrelated to repl echo
        api = host._build_internal_handle()
        host.ctx = host._build_plugin_context(api)

        # Act
        host._init_flags(echo_repl=True)

        # Assert
        flags = host.ctx.ns("flags")
        assert flags["echo_repl"] is True, "echo_repl set from the host default"
        assert flags["echo"] is False, "device echo independent of repl echo"

    def test_echo_repl_off_by_host_default(self, host):
        """A host default of False (CLI, MCP) leaves REPL echo off."""
        # Arrange -- CLI/MCP pass echo_repl=False.
        api = host._build_internal_handle()
        host.ctx = host._build_plugin_context(api)

        # Act
        host._init_flags(echo_repl=False)

        # Assert
        assert host.ctx.ns("flags")["echo_repl"] is False, (
            "echo_repl off when the host default is False"
        )

    def test_hex_mode_from_cfg(self, host):
        """The hex display flag is seeded from cfg, the same way device echo is."""
        # Arrange
        host.cfg["hex"] = True
        api = host._build_internal_handle()
        host.ctx = host._build_plugin_context(api)

        # Act
        host._init_flags()

        # Assert
        flags = host.ctx.ns("flags")
        assert flags["hex"] is True, "hex_mode read from cfg"


# -- _serial_write / ctx.serial.send -------------------------------------------


class TestSerialIO:
    @pytest.mark.rule("tx-only-what-went-out")
    def test_serial_write_no_port(self, host):
        """A write with no open port raises Not connected and notifies no TX observer."""
        # Arrange
        host.engine.serial_port = None

        # Act / Assert
        with pytest.raises(SerialException, match=re.escape(STATE_MESSAGES["serial_connected"])):
            host._serial_write(b"hello")
        host.engine.notify_tx.assert_not_called()

    @pytest.mark.rule("tx-only-what-went-out")
    def test_failed_write_notifies_no_tx_observer(self, host):
        """A write the port refuses raises to the caller and reaches no TX observer."""
        # Arrange
        host.engine.serial_port = MagicMock()
        host.engine.serial_port.write.side_effect = SerialException("simulated unplug")

        # Act / Assert
        with pytest.raises(SerialException, match="simulated unplug"):
            host._serial_write(b"AT\r")
        host.engine.notify_tx.assert_not_called()

    def test_serial_write_with_port(self, host):
        """_serial_write sends the bytes verbatim and tells TX observers what went out."""
        # Arrange
        host.engine.serial_port = MagicMock()

        # Act
        host._serial_write(b"\x01\x02")

        # Assert
        # bytes written to port
        host.engine.serial_port.write.assert_called_once_with(b"\x01\x02")
        # TX observers notified
        host.engine.notify_tx.assert_called_once_with(b"\x01\x02")

    def test_ctx_send_appends_line_ending(self, host):
        """The host's ctx.serial.send appends the configured eol (CR here) and writes the line to its port."""
        # Arrange
        host.engine.serial_port = MagicMock()
        ctx = host._build_plugin_context(host._build_internal_handle())

        # Act
        ctx.serial.send("AT")

        # Assert
        expected = b"AT\r"
        # text + line_ending encoded and written
        host.engine.serial_port.write.assert_called_once_with(expected)

    def test_ctx_send_custom_encoding(self, host):
        """The host's ctx.serial.send reads the encoding and eol from the live cfg, set after the context was built."""
        # Arrange
        host.engine.serial_port = MagicMock()
        ctx = host._build_plugin_context(host._build_internal_handle())
        host.cfg["encoding"] = "ascii"
        host.cfg["eol"] = "\n"

        # Act
        ctx.serial.send("OK")

        # Assert
        expected = b"OK\n"
        # custom encoding and line ending used
        host.engine.serial_port.write.assert_called_once_with(expected)


# -- _dispatch ---------------------------------------------------------------


class TestDispatch:
    def test_dispatch_delegates_to_repl(self, host):
        """_dispatch runs the full REPL pipeline and hands back the handler's CmdResult."""
        # Arrange
        api = host._build_internal_handle()
        host.ctx = host._build_plugin_context(api)
        host.repl.set_context(host.ctx)
        host._init_flags()  # echo state irrelevant to this delegation test
        host.repl.register_hook(
            Command(name="ping", help="test", handler=lambda ctx, args: CmdResult.ok(value="pong")),
            source="test",
        )

        # Act
        result = host._dispatch("/ping")

        # Assert
        assert result.success is True, "dispatch returns success"
        assert result.value == "pong", "dispatch returns handler value"


# -- _apply_port_effects -----------------------------------------------------


class TestApplyPortEffects:
    def test_cfg_update(self, host):
        """A cfg_update key with no serial block to route into lands at the cfg top level."""
        # Act
        host._apply_port_effects({"cfg_update": {"baud_rate": 9600}})

        # Assert
        assert host.repl._cfg_data["baud_rate"] == 9600, "cfg updated"

    def test_empty_effects(self, host):
        """An effects dict with no cfg_update is a harmless no-op."""
        # Act - should not raise
        host._apply_port_effects({})


# -- _start_capture / _stop_capture ------------------------------------------


class TestCapture:
    def test_start_when_already_active(self, host):
        """A second capture start is refused with a status message, never stacked."""
        # Arrange
        host.capture.active = True

        # Act
        actual = host._start_capture(mode="text", path="/tmp/x")

        # Assert
        assert actual is False, "returns False when already active"
        assert "already active" in host._status_msgs[0].lower(), "shows message"

    def test_start_failure(self, host):
        """When the capture engine cannot start, _start_capture returns False."""
        # Arrange
        host.capture.active = False
        host.capture.start.return_value = False

        # Act
        actual = host._start_capture(mode="text", path="/tmp/x")

        # Assert
        assert actual is False, "returns False on engine failure"

    def test_start_success(self, host):
        """A started capture returns True and announces itself on the status line."""
        # Arrange
        host.capture.active = False
        host.capture.start.return_value = True

        # Act
        actual = host._start_capture(mode="text", path="/tmp/cap.txt")

        # Assert
        assert actual is True, "returns True on success"
        assert any("Capture started" in status_msg for status_msg in host._status_msgs), (
            "shows started message"
        )

    def test_stop_delegates_message_to_on_complete(self, host):
        """_stop_capture emits no completion line itself; on_complete owns it, so none doubles."""
        # Arrange -- the completion message is owned by the CaptureEngine
        # on_complete callback (fired inside stop()), NOT by _stop_capture.
        # This mocked engine never fires on_complete, so _stop_capture must
        # emit nothing itself -- proving it can't double the real callback.
        mock_result = MagicMock()
        mock_result.error = ""
        host.capture.stop.return_value = mock_result

        # Act
        host._stop_capture()

        # Assert
        host.capture.stop.assert_called_once()
        assert not any("Capture complete" in status_msg for status_msg in host._status_msgs), (
            "_stop_capture must not emit the message (on_complete owns it)"
        )

    def test_stop_no_result(self, host):
        """Stopping when the engine returns no result produces no status message."""
        # Arrange
        host.capture.stop.return_value = None

        # Act
        host._stop_capture()

        # Assert
        assert len(host._status_msgs) == 0, "no message when nothing to stop"


# -- _hook_help_open ---------------------------------------------------------


class TestHookHelpOpen:
    def test_unknown_topic(self, host):
        """A topic with no built HTML page fails as an unknown help topic."""
        # Act
        result = host._hook_help_open(None, "__does_not_exist__")

        # Assert
        assert result.success is False, "fails for unknown topic"
        assert "Unknown help topic" in result.error, "error mentions topic"

    def test_empty_topic_opens_the_index_from_the_help_server(self, host):
        """No topic opens index.html at the help server's address, and the answer is that URL."""
        # Arrange -- the help server's address stands in, so no process starts here
        # (tests/test_help_server.py starts real ones); webbrowser.open opens nothing
        with (
            patch("termapy.help_server.ensure", return_value="http://127.0.0.1:8080"),
            patch("webbrowser.open") as mock_open,
        ):
            # Act
            result = host._hook_help_open(None, "")

        # Assert
        assert result.success is True, "succeeds for empty topic (index)"
        mock_open.assert_called_once_with("http://127.0.0.1:8080/index.html")
        assert result.value == "http://127.0.0.1:8080/index.html", "the answer is the URL opened"

    def test_a_help_server_that_will_not_start_fails_with_its_reason(self, host):
        """A help server that stops as it starts is the command's failure, and no browser opens."""
        from termapy.help_server import HelpServerError

        # Arrange
        failure = HelpServerError("The help server stopped as it started (exit 1)")
        with (
            patch("termapy.help_server.ensure", side_effect=failure),
            patch("webbrowser.open") as mock_open,
        ):
            # Act
            result = host._hook_help_open(None, "cli")

        # Assert
        assert result.error == "The help server stopped as it started (exit 1)"
        mock_open.assert_not_called()


# -- _hook_log_delete ---------------------------------------------------------


class _LoggingHost(_StubHost):
    """A host whose session log is ``log_file`` (None: keeps none), recording each stop and start.

    ``running`` is whether the log is being written when the command runs.
    """

    log_file: Path | None = None
    running: bool = True
    stops: int = 0
    starts: int = 0

    def session_log_path(self) -> Path | None:
        return self.log_file

    def _stop_session_log(self) -> bool:
        self.stops += 1
        was_running, self.running = self.running, False
        return was_running

    def _start_session_log(self) -> bool:
        self.starts += 1
        was_stopped, self.running = not self.running, True
        return was_stopped


class TestLogDelete:
    """/log.delete removes the frontend's own session log through ctx.internal (review 2026-10-15, D3)."""

    @staticmethod
    def _delete(host, log_file: Path | None, running: bool = True):
        """Run /log.delete's handler against ``host``'s real handle wiring."""
        from termapy.builtins.commands.log import _handler_delete

        logging_host = _LoggingHost(
            host.cfg, host.config_path, host.engine, host.repl, host.capture
        )
        logging_host.log_file = log_file
        logging_host.running = running
        ctx = logging_host._build_plugin_context(logging_host._build_internal_handle())
        return logging_host, _handler_delete(ctx, "")

    def test_a_log_not_written_yet_is_not_found(self, host, tmp_path):
        """A frontend with a log that does not exist yet answers in the standard phrasing, as /log.dump does."""
        # Arrange
        log_file = tmp_path / "session.log"

        # Act
        _, result = self._delete(host, log_file)

        # Assert
        assert (result.success, result.error) == (False, f"Log file not found: {log_file}")

    def test_deletes_the_frontends_log_after_letting_go_of_it(self, host, tmp_path):
        """The frontend's log is stopped, then removed, and the deleted path is the value."""
        # Arrange
        log_file = tmp_path / "session.log"
        log_file.write_text("session log data")

        # Act
        logging_host, result = self._delete(host, log_file)

        # Assert
        assert result.success, result.error
        assert not log_file.exists(), "log file deleted"
        assert logging_host.stops == 1, "the frontend stopped the log first, and it stays stopped"
        assert result.value == str(log_file.resolve())

    def test_a_delete_the_os_refuses_fails_with_its_reason(self, host, tmp_path):
        """An OSError from the delete fails the command with the OS's message (a folder cannot be unlinked)."""
        # Arrange -- a folder where the log should be: it exists, unlink refuses
        folder = tmp_path / "session.log"
        folder.mkdir()

        # Act
        _, result = self._delete(host, folder)

        # Assert
        assert result.success is False, "fails on OSError"
        assert result.error.startswith("Delete failed: "), result.error

    def test_a_failed_delete_leaves_a_running_log_running(self, host, tmp_path):
        """The delete stops the log to remove the file; when the OS refuses, the log is started again."""
        # Arrange -- a folder where the log should be: it exists, unlink refuses
        folder = tmp_path / "session.log"
        folder.mkdir()

        # Act
        logging_host, result = self._delete(host, folder)

        # Assert
        assert result.success is False, "the delete failed"
        actual = (logging_host.stops, logging_host.starts, logging_host.running)
        assert actual == (1, 1, True), "a failed delete leaves the log as it was: running"

    def test_a_failed_delete_leaves_a_stopped_log_stopped(self, host, tmp_path):
        """A log already stopped when the delete fails is not started by it."""
        # Arrange
        folder = tmp_path / "session.log"
        folder.mkdir()

        # Act
        logging_host, result = self._delete(host, folder, running=False)

        # Assert
        assert result.success is False, "the delete failed"
        actual = (logging_host.starts, logging_host.running)
        assert actual == (0, False), "a failed delete leaves the log as it was: stopped"


# -- _fire_app_start ------------------------------------------------------------


class _PrestartHost(_StubHost):
    """A host whose pre-start work leaves a marker among the lines it captures."""

    def _on_app_prestart(self) -> None:
        self._status_msgs.append("PRESTART")


@pytest.mark.rule("prestart-before-start")
class TestFireAppStart:
    """The host's pre-start, then on_app_prestart, then on_app_start."""

    def test_variables_are_registered_before_the_frontends_prestart(
        self, host, tmp_path, monkeypatch
    ):
        """The shared pre-start registers $(FRONT_END) and $(CFG) before the frontend's own runs."""
        # Arrange -- private copies: the variable stores are process-wide
        from termapy import variables

        monkeypatch.setattr(variables, "_LAUNCH_VARS", dict(variables._LAUNCH_VARS))
        monkeypatch.setattr(variables, "_CONTEXT_VARS", dict(variables._CONTEXT_VARS))
        repl = ReplEngine(
            host.cfg, host.config_path, write=lambda t, c="": None, global_root=tmp_path
        )
        seen: dict[str, str] = {}

        class _NamedHost(_StubHost):
            front_end = "probe"

            def _on_app_prestart(self) -> None:
                seen["front_end"] = variables.launch_var("FRONT_END") or ""
                seen["cfg"] = variables.expand_vars(self.ctx, "$(CFG)")

        start_host = _NamedHost(host.cfg, host.config_path, host.engine, repl, host.capture)
        start_host.ctx = start_host._build_plugin_context(start_host._build_internal_handle())
        repl.set_context(start_host.ctx)
        start_host._init_flags()

        # Act
        start_host._fire_app_start()

        # Assert
        assert seen["front_end"] == "probe", "each host names itself, once, in the shared step"
        assert seen["cfg"] == "test", "the CFG variables answer for this host's config"

    def test_prestart_runs_before_the_config_load(self, host, tmp_path):
        """The frontend's pre-start work and its hooks finish before the config load prints."""
        # Arrange -- a temp global root: the checkout's termapy_cfg/plugin must not load
        repl = ReplEngine(
            host.cfg, host.config_path, write=lambda t, c="": None, global_root=tmp_path
        )
        host.cfg["quiet_start"] = False  # the table on screen marks the config load
        start_host = _PrestartHost(host.cfg, host.config_path, host.engine, repl, host.capture)
        start_host.ctx = start_host._build_plugin_context(start_host._build_internal_handle())
        repl.set_context(start_host.ctx)
        start_host._init_flags()
        lines = start_host._status_msgs
        for event in ("on_app_prestart", "on_app_start"):
            repl.register_lifecycle_hook(
                LifecycleHook(event, lambda ctx, event=event: lines.append(event))
            )
        (Path(host.config_path).parent / "plugin" / "hello.py").write_text(
            "from termapy.plugins import CmdResult, Command\n\n\n"
            "def _handler(ctx, args):\n"
            '    return CmdResult.ok(value="")\n\n\n'
            'COMMAND = Command(name="hello", help="test", handler=_handler)\n',
            encoding="utf-8",
        )
        marks = {"PRESTART", "on_app_prestart", "Loaded - 1 file", "on_app_start"}

        # Act
        start_host._fire_app_start()

        # Assert
        actual = [line for line in lines if line in marks]
        expected = ["PRESTART", "on_app_prestart", "Loaded - 1 file", "on_app_start"]
        assert actual == expected, (
            "the host's pre-start work, its hooks, the config load's table, then the start hooks"
        )
