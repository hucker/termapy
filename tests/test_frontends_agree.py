"""What every frontend does alike, where until 2026-12-12 only the TUI did it.

The surface pass of 2026-12-12 found behavior wired into one frontend: a
``/cfg`` serial key reached the open port, and a load said its config's
warnings, only in the TUI; the CLI ran its on-connect commands once, at
start.  Each is now a host method, and the tests here run it in every
frontend that lacked it.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from pathlib import Path
from threading import get_ident

import pytest
from cfg_on_disk import write_config
from pilot_wait import dispatch_on_worker, start_on_worker, until

from termapy.cli import CLITerminal
from termapy.config import validate_config
from termapy.demo import FakeSerial
from termapy.mcp.server import MCPHost
from termapy.pickers import on_script_picked


def _host(tmp_path: Path, frontend: str, port: str = "DEMO") -> CLITerminal | MCPHost:
    """A CLI or MCP host on a config naming ``port`` that does not connect at load."""
    cfg, config_path = write_config(tmp_path, "rig", port=port, eol="\r", auto_connect=False)
    if frontend == "cli":
        host = CLITerminal(cfg, str(config_path), no_color=True, term_width=120)
    else:
        host = MCPHost(cfg, str(config_path), verbose=False)
    host.repl.global_root = tmp_path
    return host


def _waited(predicate: Callable[[], object], seconds: float = 5.0) -> bool:
    """Poll ``predicate`` until it is truthy or ``seconds`` pass; return the last answer."""
    end = time.monotonic() + seconds
    while not predicate() and time.monotonic() < end:
        time.sleep(0.01)
    return bool(predicate())


class _RefusingPort(FakeSerial):
    """A DEMO port whose driver takes only 115200, keeping a refused rate as pyserial's setter does."""

    @property
    def baudrate(self) -> int:
        """The rate last asked for, refused or not."""
        return self._baudrate

    @baudrate.setter
    def baudrate(self, rate: int) -> None:
        self._baudrate = rate
        if rate != 115200:
            raise OSError(f"the driver refused {rate}")


class _RefusingHost(CLITerminal):
    """A CLI whose port is a ``_RefusingPort``."""

    def _open_serial(self, cfg: dict) -> _RefusingPort:
        return _RefusingPort()


@pytest.mark.rule("one-handler-per-command")
@pytest.mark.parametrize("frontend", ["cli", "mcp"])
@pytest.mark.parametrize(
    ("line", "attributes"),
    [
        ("cfg baud_rate 9600", {"baudrate": 9600}),
        ("cfg serial.baud_rate 9600", {"baudrate": 9600}),
        ("cfg byte_size 7", {"bytesize": 7}),
        ("cfg parity E", {"parity": "E"}),
        ("cfg stop_bits 2", {"stopbits": 2}),
        ("cfg flow_control rtscts", {"rtscts": True, "xonxoff": False}),
    ],
)
def test_a_port_setting_changes_the_open_port_in_place(tmp_path, frontend, line, attributes):
    """/cfg <port setting> sets the port that is open, as /port.* does, where the CLI and MCP kept the old setting and the TUI reopened it."""
    # Arrange
    host = _host(tmp_path, frontend)
    assert host._connect() is True, "the DEMO port opens"
    opened = host.engine.port_obj

    # Act -- twice, since a second set finds the value already there
    results = [host.repl.dispatch(line).success for _ in range(2)]

    # Assert
    actual = {name: getattr(opened, name) for name in attributes}
    assert (results, actual) == ([True, True], attributes), "the open port runs the setting"
    assert host.engine.port_obj is opened, (
        "the port was never closed, so no on-connect command reran"
    )
    host._disconnect()


@pytest.mark.sw_loopback
@pytest.mark.rule("one-handler-per-command")
@pytest.mark.parametrize("frontend", ["cli", "mcp"])
@pytest.mark.parametrize("key", ["port", "serial.port"])
def test_a_new_port_reopens(tmp_path, frontend, key):
    """/cfg port on an open port closes it and opens the one named, by either spelling of the key."""
    # Arrange
    host = _host(tmp_path, frontend)
    assert host._connect() is True, "the DEMO port opens"
    opened = host.engine.port_obj

    # Act
    result = host.repl.dispatch(f"cfg {key} loop://")

    # Assert
    actual = (result.success, host.engine.open_device)
    assert actual == (True, "loop://"), "the named port is the open one"
    assert host.engine.port_obj is not opened, "the old port was closed"
    host._disconnect()


@pytest.mark.rule("one-handler-per-command")
@pytest.mark.rule("failure-is-failure")
def test_a_setting_the_port_refuses_fails_and_changes_nothing(tmp_path):
    """/cfg with a value the driver refuses fails with its reason, and the config and the port keep the old one."""
    # Arrange
    cfg, config_path = write_config(tmp_path, "rig", eol="\r", auto_connect=False)
    host = _RefusingHost(cfg, str(config_path), no_color=True, term_width=120)
    host.repl.global_root = tmp_path
    assert host._connect() is True, "the port opens at 115200"

    # Act
    result = host.repl.dispatch("cfg baud_rate 9600")

    # Assert
    actual = (result.success, result.error, host.cfg["serial"]["baud_rate"])
    assert actual == (False, "Port error: the driver refused 9600", 115200)
    rate = getattr(host.engine.port_obj, "baudrate", None)
    assert rate == 115200, "the next setting does not resend the refused rate"
    assert host.session_changes() == [], "nothing is left to save"
    host._disconnect()


@pytest.mark.rule("one-handler-per-command")
def test_a_port_setting_changes_the_open_port_in_place_in_the_tui(tmp_path):
    """The TUI sets the open port as the CLI and MCP do, where it closed and reopened it and reran the on-connect commands."""

    async def scenario():
        from termapy.app import SerialTerminal

        # Arrange
        cfg, config_path = write_config(
            tmp_path, "rig", eol="\r", auto_connect=False, on_connect_cmd="/print on-connect ran"
        )
        cfg["_config_path"] = str(config_path)
        app = SerialTerminal(cfg, str(config_path))
        app.repl.global_root = tmp_path
        async with app.run_test() as pilot:
            await pilot.pause()
            connected, _ = await dispatch_on_worker(pilot, app, "/port.connect")
            assert connected.success, "the DEMO port opens"
            await until(pilot, lambda: "on-connect ran" in app._get_screen_text())
            opened = app._engine.port_obj

            # Act
            result, _ = await dispatch_on_worker(pilot, app, "/cfg baud_rate 9600")

            # Assert
            actual = (result.success, getattr(opened, "baudrate", None))
            assert actual == (True, 9600), "the open port runs the new rate"
            assert app._engine.port_obj is opened, "the port was never closed"
            app._disconnect()

    asyncio.run(scenario())


@pytest.mark.rule("one-handler-per-command")
@pytest.mark.parametrize("frontend", ["cli", "mcp"])
def test_a_load_says_the_configs_warnings(tmp_path, frontend, capsys, monkeypatch):
    """/cfg.load says each warning the config has, where only the TUI said them."""
    # Arrange -- a second config whose custom_buttons_side is no side, in
    # the folder MCP takes a config name from (as tests/test_mcp_cfg_load.py)
    monkeypatch.setenv("TERMAPY_CFG_DIR", str(tmp_path))
    host = _host(tmp_path, frontend)
    odd, _ = write_config(tmp_path, "odd", custom_buttons_side="nonsense", auto_connect=False)
    expected = [f"Config warning: {warning}" for warning in validate_config(odd)]
    assert expected, "precondition: the config has a warning to say"
    capsys.readouterr()

    # Act
    if frontend == "cli":
        result = host.repl.dispatch("cfg.load odd")
        said = capsys.readouterr().out
    else:
        assert isinstance(host, MCPHost)
        reply = asyncio.run(host.run_command_async("/cfg.load odd", "normal", 8.0))
        result = reply["success"]
        said = "\n".join(line["text"] for line in reply["output_lines"])

    # Assert
    assert result, f"the config loads: {said}"
    actual = [line for line in expected if line in said]
    assert actual == expected, "each warning is said once the load has read it"


@pytest.mark.rule("one-handler-per-command")
@pytest.mark.rule("on-connect-is-the-config")
def test_the_cli_runs_on_connect_commands_on_every_connect(tmp_path, capsys):
    """A second /port.connect runs cli_on_connect_cmd again, as the TUI and MCP do, where the CLI ran it once, at start."""
    # Arrange
    cfg, config_path = write_config(
        tmp_path, "rig", eol="\r", auto_connect=False, cli_on_connect_cmd="/print on-connect ran"
    )
    host = CLITerminal(cfg, str(config_path), no_color=True, term_width=120)
    host.repl.global_root = tmp_path
    capsys.readouterr()

    # Act
    for line in ("port.connect", "port.disconnect", "port.connect"):
        assert host.repl.dispatch(line).success, line
    said = capsys.readouterr().out

    # Assert
    assert said.count("on-connect ran") == 2, "once for each connect"
    assert host.session_changes() == [], "what the config's own commands set is no change"
    host._disconnect()


@pytest.mark.rule("affordance-dispatches")
def test_the_cfg_pickers_load_is_cfg_load(tmp_path):
    """The Cfg picker's Load runs /cfg.load, so the load answers as the typed command does, where the picker applied it itself."""

    async def scenario():
        from termapy.app import SerialTerminal

        # Arrange
        cfg, config_path = write_config(tmp_path, "rig", eol="\r", auto_connect=False)
        cfg["_config_path"] = str(config_path)
        _, other_path = write_config(tmp_path, "other", eol="\r", auto_connect=False)
        app = SerialTerminal(cfg, str(config_path))
        app.repl.global_root = tmp_path
        async with app.run_test() as pilot:
            await pilot.pause()

            # Act -- what the picker's dismiss hands its callback
            app._on_config_picked(("load", str(other_path)))
            await until(pilot, lambda: "Loaded config: other" in app._get_screen_text())

            # Assert
            actual = (app.config_path, "Loaded config: other" in app._get_screen_text())
            assert actual == (str(other_path), True), "the command loaded it and said so"

    asyncio.run(scenario())


def _tui(tmp_path: Path):
    """A TUI on a DEMO config that does not connect at load."""
    from termapy.app import SerialTerminal

    cfg, config_path = write_config(tmp_path, "rig", eol="\r", auto_connect=False)
    cfg["_config_path"] = str(config_path)
    app = SerialTerminal(cfg, str(config_path))
    app.repl.global_root = tmp_path
    return app


@pytest.mark.rule("affordance-dispatches")
def test_the_palettes_clear_screen_is_cls(tmp_path):
    """The palette's Clear Screen runs /cls, so line numbering starts again, where it only emptied the pane."""

    async def scenario():
        # Arrange -- seven lines numbered so far
        app = _tui(tmp_path)
        async with app.run_test() as pilot:
            await pilot.pause()
            app._line_counter = 7

            # Act
            app._palette_clear()
            await until(pilot, lambda: app._line_counter == 0)

            # Assert
            assert app._line_counter == 0, "the next line is numbered 1"

    asyncio.run(scenario())


@pytest.mark.rule("commands-off-main")
def test_a_palette_entry_runs_its_command_off_main(tmp_path):
    """A palette entry's command runs on a worker, as typed input does, where it ran on main and could freeze the screen."""

    async def scenario():
        # Arrange
        app = _tui(tmp_path)
        threads: list[int] = []
        async with app.run_test() as pilot:
            await pilot.pause()
            app.repl.add_post_dispatch_observer(lambda line, result: threads.append(get_ident()))
            main = get_ident()

            # Act
            app._palette_term_info()
            await until(pilot, lambda: threads)

            # Assert
            assert threads and threads[0] != main, "the command ran off the main thread"

    asyncio.run(scenario())


@pytest.mark.rule("affordance-dispatches")
def test_a_screenshot_key_is_refused_while_a_command_runs(tmp_path):
    """Ctrl+S during a running command answers Busy and saves nothing, even when the command ends soon after, where each press was held and saved late."""

    async def scenario():
        # Arrange -- a command that runs until the test stops it
        app = _tui(tmp_path)
        ss = tmp_path / "rig" / "ss"

        def refusals() -> int:
            return app._get_screen_text().count(app._BUSY_MSG)

        async with app.run_test() as pilot:
            await pilot.pause()
            worker, _ = start_on_worker(app, "/delay 30s")
            # The echo is written once the command holds the guard.
            await until(pilot, lambda: "/delay 30s" in app._get_screen_text())

            # Act -- three presses, then the command ends sooner than a
            # typed line would have waited for it
            for _ in range(3):
                app.action_screenshot()
            deadline = time.monotonic() + app._DISPATCH_WAIT_S * 0.6
            await until(pilot, lambda: refusals() == 3 or time.monotonic() > deadline)
            app.repl.script_stop_event.set()
            await until(pilot, lambda: not worker.is_alive())
            await until(pilot, lambda: ss.exists(), seconds=0.5)

            # Assert
            actual = (worker.is_alive(), refusals(), ss.exists())
            assert actual == (False, 3, False), "each press was refused and none was saved late"

    asyncio.run(scenario())


@pytest.mark.rule("affordance-dispatches")
def test_a_script_picked_while_one_runs_is_refused_aloud(tmp_path):
    """The Run picker's Run is /run: a script runs from a path with a space, and one picked while it runs is answered, where the refusal was dropped."""

    async def scenario():
        # Arrange
        app = _tui(tmp_path / "two words")
        run = tmp_path / "two words" / "rig" / "run"
        run.mkdir()
        first, second = run / "first.run", run / "second.run"
        first.write_text("/print first ran\n/delay 30s\n", encoding="utf-8")
        second.write_text("/print second ran\n", encoding="utf-8")
        async with app.run_test(size=(160, 40)) as pilot:
            await pilot.pause()

            # Act -- the delay holds the first script while the second is picked
            on_script_picked(app, ("run", str(first)))
            await until(pilot, lambda: "first ran" in app._get_screen_text())
            on_script_picked(app, ("run", str(second)))

            def answered() -> bool:
                text = app._get_screen_text()
                return app._BUSY_MSG in text or "A script is already running" in text

            await until(pilot, answered)

            # Assert
            actual = (answered(), "second ran" in app._get_screen_text())
            app.repl.script_stop_event.set()
            await until(pilot, lambda: not app.repl.in_script)
            assert actual == (True, False), "the second pick was refused, and said so"

    asyncio.run(scenario())


@pytest.mark.rule("affordance-dispatches")
def test_the_port_button_is_port_connect(tmp_path):
    """The port button runs /port.connect, so the line is the command's, where it opened the port itself."""

    async def scenario():
        # Arrange
        app = _tui(tmp_path)
        async with app.run_test() as pilot:
            await pilot.pause()

            # Act
            app._btn_title_right()
            await until(pilot, lambda: app.is_connected)
            await until(pilot, lambda: "/port.connect" in app._get_screen_text())

            # Assert
            actual = (app.is_connected, "/port.connect" in app._get_screen_text())
            assert actual == (True, True), "the button ran the command"
            app._disconnect()

    asyncio.run(scenario())


@pytest.mark.sw_loopback
@pytest.mark.rule("capture-ends-on-time")
@pytest.mark.parametrize("frontend", ["cli", "mcp"])
@pytest.mark.rule("CAP-TEXT")
def test_a_timed_text_capture_ends_on_time(tmp_path, frontend):
    """/cap.text ends when its timeout runs out on a quiet device, where the CLI and MCP recorded until /cap.stop."""
    # Arrange
    host = _host(tmp_path, frontend, port="loop://")
    assert host._connect() is True, "the loopback opens"
    cap = Path(host.config_path).parent / "cap"

    # Act -- twice: the second start needs the first capture gone
    ended = []
    for name in ("a.txt", "b.txt"):
        started = host.repl.dispatch(f"cap.text {name} timeout=500ms")
        assert started.success is True, started.error
        host.ctx.serial.write(b"in time\r\n")
        ended.append(_waited(lambda: not host.capture.active))
        host.ctx.serial.write(b"late\r\n")
        assert _waited(lambda: "late" in list(host.repl._recent_lines)), "the late line arrived"
        host.repl._recent_lines.clear()

    # Assert
    assert ended == [True, True], "no /cap.stop was needed"
    actual = [(cap / name).read_text(encoding="utf-8") for name in ("a.txt", "b.txt")]
    assert actual == ["in time\n"] * 2, "each file holds its own time and nothing after it"
    host._disconnect()


@pytest.mark.sw_loopback
@pytest.mark.rule("capture-ends-on-time")
@pytest.mark.parametrize("frontend", ["cli", "mcp"])
def test_a_binary_capture_ends_at_its_safety_timeout(tmp_path, frontend):
    """/cap.bin with a device that falls short ends at timeout=, writes what came and lets go of the port."""
    # Arrange
    host = _host(tmp_path, frontend, port="loop://")
    assert host._connect() is True, "the loopback opens"
    cap = Path(host.config_path).parent / "cap"

    # Act
    started = host.repl.dispatch("cap.bin short.bin bytes=100 timeout=500ms")
    claimed = host.engine.serial_claimed
    host.ctx.serial.write(b"abc")
    ended = _waited(lambda: not host.capture.active)
    host.ctx.serial.write(b"after\r\n")

    # Assert
    assert (started.success, claimed, ended) == (True, True, True), started.error
    assert (cap / "short.bin").read_bytes() == b"abc", "the three bytes that came are in the file"
    assert host.engine.serial_claimed is False, "the port is free again"
    assert _waited(lambda: "after" in list(host.repl._recent_lines)), (
        "the next line is a line again, not a byte of the capture"
    )
    host._disconnect()


@pytest.mark.sw_loopback
@pytest.mark.rule("capture-ends-with-the-port")
@pytest.mark.parametrize("frontend", ["cli", "mcp"])
@pytest.mark.rule("CAP-PORT")
def test_closing_the_port_ends_the_capture(tmp_path, frontend):
    """/port.disconnect ends a running capture and writes what it holds, as the TUI always did."""
    # Arrange
    host = _host(tmp_path, frontend, port="loop://")
    cap = Path(host.config_path).parent / "cap"

    # Act -- twice: a capture left behind refused the next one
    left = []
    for name in ("a.bin", "b.bin"):
        assert host._connect() is True, "the loopback opens"
        started = host.repl.dispatch(f"cap.bin {name} bytes=100")
        assert started.success is True, started.error
        host.ctx.serial.write(b"abc")
        assert _waited(lambda: bytes(host.capture._buf) == b"abc"), "the capture holds the bytes"
        host.repl.dispatch("port.disconnect")
        left.append((host.capture.active, host.engine.serial_claimed))

    # Assert
    assert left == [(False, False)] * 2, "no capture and no claim outlive the port"
    actual = [(cap / name).read_bytes() for name in ("a.bin", "b.bin")]
    assert actual == [b"abc"] * 2, "what had arrived is in the file"


@pytest.mark.sw_loopback
@pytest.mark.rule("capture-ends-with-the-port")
def test_leaving_the_cli_writes_what_a_capture_holds(tmp_path):
    """A --run script that ends during a capture leaves the bytes that came in the file, where they were lost."""
    # Arrange
    cfg, config_path = write_config(tmp_path, "rig", port="loop://", eol="\r", auto_connect=False)
    script = tmp_path / "short.run"
    script.write_text("/cap.bin held.bin bytes=100\nhello\n/delay 300ms\n", encoding="utf-8")
    host = CLITerminal(cfg, str(config_path), no_color=True, term_width=120, run_script=str(script))
    host.repl.global_root = tmp_path

    # Act
    host.run()

    # Assert
    actual = (config_path.parent / "cap" / "held.bin").read_bytes()
    assert actual == b"hello\r", "the bytes the loopback returned"
    assert host.capture.active is False, "the capture ended with the session"


@pytest.mark.rule("capture-ends-on-time")
@pytest.mark.parametrize("frontend", ["cli", "mcp"])
def test_an_end_reported_late_spares_the_next_capture(tmp_path, frontend):
    """The reader's word that a capture is done, heard after another started, ends nothing."""
    # Arrange
    host = _host(tmp_path, frontend)
    assert host._connect() is True, "the DEMO port opens"
    assert host.repl.dispatch("cap.text next.txt timeout=60s").success is True

    # Act
    host._capture_done()

    # Assert
    assert host.capture.active is True, "the capture that runs now has not finished"
    host._disconnect()


@pytest.mark.rule("capture-ends-on-time")
def test_an_end_reported_late_spares_the_next_capture_in_the_tui(tmp_path):
    """The TUI hears the reader through a queue, so a capture stopped and started again in between keeps running."""

    async def scenario():
        # Arrange
        app = _tui(tmp_path)
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app._connect() is True, "the DEMO port opens"
            started, _ = await dispatch_on_worker(pilot, app, "/cap.text next.txt timeout=60s")
            assert started.success is True, started.error

            # Act
            app._rx_enqueue(("capdone",))
            drained = await until(pilot, lambda: not app._rx_events and not app._rx_posted)

            # Assert
            actual = (drained, app._capture.active)
            assert actual == (True, True), "the capture that runs now has not finished"
            await dispatch_on_worker(pilot, app, "/cap.stop")

    asyncio.run(scenario())
