"""/app.speedtest: the rows each frontend times, the loopback row, its JSON rows, and the TUI's test screen."""

from __future__ import annotations

import asyncio
import io
import json
from dataclasses import replace
from pathlib import Path

import pytest
from cfg_on_disk import write_config
from pilot_wait import dispatch_on_worker, until
from textual.widgets import RichLog

from termapy import speed_test
from termapy.cli import CLITerminal
from termapy.defaults import default_cfg
from termapy.release import VERSION


@pytest.fixture
def cli(tmp_path):
    """A CLI on a DEMO config, left unconnected: the speed test needs no session port."""
    cfg = {**default_cfg(), "serial": {**default_cfg()["serial"], "port": "DEMO"}}
    config_path = tmp_path / "rig" / "rig.cfg"
    config_path.parent.mkdir()
    config_path.write_text(json.dumps(cfg))
    terminal = CLITerminal(cfg, str(config_path), no_color=True, term_width=120)
    # The checkout has a real termapy_cfg/plugin/; keep it out of the lifecycle.
    terminal.repl.global_root = tmp_path
    return terminal


def _rows(result) -> dict[str, dict]:
    """A speed test answer's JSON rows, by layer."""
    assert result.success is True, result.error
    assert isinstance(result.data, dict), "the JSON is the machine and the rows"
    return {row["layer"]: row for row in result.data["layers"]}


# A machine with every fact read.
_MACHINE = speed_test.Machine(
    os="Windows 11 (10.0.26300)",
    cpu="AMD Ryzen 9 7940HS",
    threads=16,
    memory_bytes=32 * 2**30,
    power_mode="Balanced",
    on_battery=False,
    battery_saver=False,
    gpus=("NVIDIA GeForce RTX 4080 Laptop GPU", "AMD Radeon 780M"),
    termapy="0.86.0",
    python="3.15.0 (cpython, GIL build)",
    terminal="vscode 1.150.0",
    screen=(120, 40),
)


def _machine(**changes) -> speed_test.Machine:
    """The machine with every fact read, changed by ``changes``."""
    return replace(_MACHINE, **changes)


class TestLayers:
    @pytest.mark.rule("SPEED-LAYERS")
    def test_each_load_line_is_the_stated_size(self):
        """Every load line, with its CR LF, is LINE_BYTES long, and each one is different."""
        # Act
        lines = speed_test.load_lines(speed_test.LINES)

        # Assert
        assert {len(line) + 2 for line in lines} == {speed_test.LINE_BYTES}
        assert len(set(lines)) == speed_test.LINES, "no two lines alike"

    @pytest.mark.rule("SPEED-LAYERS")
    def test_the_log_row_leaves_no_file_twice_running(self, tmp_path):
        """The log row appends every line to a scratch file in the folder, then deletes it, and does so again."""
        # Act
        first = speed_test.log_layer(tmp_path, 200)
        second = speed_test.log_layer(tmp_path, 200)

        # Assert
        actual = [(layer.name, layer.lines) for layer in (first, second)]
        assert actual == [("log", 200), ("log", 200)]
        assert list(tmp_path.iterdir()) == [], "the scratch file is deleted"

    @pytest.mark.rule("SPEED-LAYERS")
    def test_the_terminal_row_writes_the_load_a_line_at_a_time(self):
        """The terminal row writes each load line with a newline, in order."""
        # Arrange
        stream = io.StringIO()
        expected = "".join(f"{line}\n" for line in speed_test.load_lines(5))

        # Act
        layer = speed_test.terminal_layer(stream, 5, budget_s=60.0)

        # Assert
        assert stream.getvalue() == expected
        assert layer.lines == 5

    @pytest.mark.rule("SPEED-LAYERS")
    def test_the_terminal_row_stops_at_its_budget(self):
        """With its time spent, the terminal row stops and counts only the lines it wrote."""
        # Arrange
        stream = io.StringIO()

        # Act
        layer = speed_test.terminal_layer(stream, 100, budget_s=0.0)

        # Assert
        assert layer.lines == 1, "one line, then the budget check stops it"
        assert stream.getvalue().count("\n") == 1


class TestMachine:
    @pytest.mark.rule("SPEED-MACHINE")
    def test_the_notes_name_machine_graphics_and_software(self):
        """Three lines name the machine: OS, CPU with threads, memory and power mode; the GPUs; termapy, Python, terminal and screen size."""
        # Act
        actual = _machine().notes()

        # Assert
        expected = [
            "Machine:  Windows 11 (10.0.26300), AMD Ryzen 9 7940HS (16 threads), 32.0 GB, "
            "power mode Balanced",
            "Graphics: NVIDIA GeForce RTX 4080 Laptop GPU, AMD Radeon 780M",
            "Software: termapy 0.86.0, Python 3.15.0 (cpython, GIL build), vscode 1.150.0, "
            "120 x 40",
        ]
        assert actual == expected

    @pytest.mark.rule("SPEED-MACHINE")
    def test_a_fact_not_read_is_left_out_and_battery_is_named(self):
        """With no GPU, memory, power mode, terminal or screen read the line leaves them out; running on battery saver says so."""
        # Act
        actual = _machine(
            memory_bytes=None,
            power_mode=None,
            on_battery=True,
            battery_saver=True,
            gpus=None,
            terminal=None,
            screen=None,
        ).notes()

        # Assert
        expected = [
            "Machine:  Windows 11 (10.0.26300), AMD Ryzen 9 7940HS (16 threads), on battery, "
            "battery saver on",
            "Software: termapy 0.86.0, Python 3.15.0 (cpython, GIL build)",
        ]
        assert actual == expected, "no Graphics line with no GPU read"

    @pytest.mark.rule("SPEED-MACHINE")
    def test_the_json_keeps_each_fact_typed(self):
        """The JSON names each fact once, numbers as numbers, the screen as columns and rows, and a fact not read as null."""
        # Act
        actual = _machine(power_mode=None).record()

        # Assert
        assert actual["memory_bytes"] == 32 * 2**30
        assert actual["threads"] == 16
        assert actual["gpus"] == ["NVIDIA GeForce RTX 4080 Laptop GPU", "AMD Radeon 780M"]
        assert actual["screen"] == {"columns": 120, "rows": 40}
        assert actual["power_mode"] is None
        assert json.loads(json.dumps(actual)) == actual, "plain JSON"

    @pytest.mark.rule("SPEED-MACHINE")
    def test_this_machine_reads_its_os_termapy_and_python(self):
        """On any OS the machine names its OS, termapy's version, Python's build and the CPU threads; no field names the machine."""
        # Act
        machine = speed_test.read_machine((80, 24))

        # Assert
        assert machine.os, "the OS is read everywhere"
        assert machine.termapy == VERSION
        assert machine.python == speed_test.python_build()
        assert machine.screen == (80, 24)
        assert "hostname" not in machine.record() and "user" not in machine.record()


class TestPortRow:
    @pytest.mark.rule("SPEED-PORT")
    @pytest.mark.sw_loopback
    def test_loop_carries_every_line_twice_running(self):
        """sw_loopback: the port row on loop:// gets every line back intact, and a second run does the same."""
        # Arrange
        port_test = speed_test.PortTest(speed_test.LOOPBACK, 115200)

        # Act
        first = port_test.run(200)
        second = port_test.run(200)

        # Assert
        actual = [(layer.name, layer.lines, layer.lost) for layer in (first, second)]
        assert actual == [("port", 200, 0), ("port", 200, 0)]

    @pytest.mark.rule("SPEED-PORT")
    def test_a_changed_or_missing_line_is_lost(self):
        """Only lines that come back exactly as sent count; one changed and one missing leave two lost."""
        # Arrange
        sink = speed_test.PortSink(5)
        lines = speed_test.load_lines(5)

        # Act
        sink.record([*lines[:3], lines[3].replace("test", "TEST")])

        # Assert
        assert (sink.intact, sink.count - sink.intact) == (3, 2)
        assert not sink.done.is_set(), "the row waits for lines still missing"

    @pytest.mark.rule("SPEED-PORT")
    def test_a_port_that_sends_back_no_load_line_fails(self):
        """A port that is no loopback, the DEMO device here, returns no load line, and the row says so."""
        # Arrange
        port_test = speed_test.PortTest("DEMO", 115200)

        # Act
        with pytest.raises(speed_test.SpeedTestError) as raised:
            port_test.run(3)

        # Assert
        assert str(raised.value) == (
            "no line came back on DEMO: port= names a loopback adapter, its TX joined to its RX"
        )


class TestCommand:
    @pytest.mark.rule("SPEED-LAYERS")
    @pytest.mark.sw_loopback
    def test_the_cli_answers_cpu_port_and_log(self, cli, capsys):
        """sw_loopback: the CLI's /app.speedtest is a table of cpu, port on loop:// and log; with no terminal attached there is no terminal row."""
        # Act
        result = cli.repl.dispatch_full("/app.speedtest lines=300")

        # Assert
        out = capsys.readouterr().out
        rows = _rows(result)
        assert "Speed Test on loop:// - 3 layers" in out
        assert list(rows) == ["cpu", "port", "log"], "captured output is no terminal"
        assert (rows["port"]["lines"], rows["port"]["lost"]) == (300, 0), "lines= is the load"
        assert rows["log"]["lines"] == 300
        assert result.value == 3, "the value counts the rows"
        folder = Path(cli.ctx.config_path).parent
        assert [path.name for path in folder.iterdir()] == ["rig.cfg"], (
            "the log row's scratch file is gone"
        )

    @pytest.mark.rule("SPEED-LAYERS")
    @pytest.mark.rule("SPEED-MACHINE")
    @pytest.mark.sw_loopback
    def test_json_is_the_machine_and_the_rows(self, cli):
        """sw_loopback: --json is the machine's facts and the table's rows, each row with the same keys, a number not timed null."""
        # Act
        result = cli.repl.dispatch_full("/app.speedtest lines=100 --json")

        # Assert
        rows = _rows(result)
        assert set(result.data) == {"machine", "layers"}
        assert set(result.data["machine"]) == set(_machine().record()), "every machine fact"
        keys = {"layer", "lines", "lines_per_s", "ms", "fps", "lost"}
        assert all(set(row) == keys for row in rows.values()), "one shape for every row"
        assert rows["cpu"]["lines"] is None and rows["cpu"]["lost"] is None
        assert isinstance(rows["port"]["lines_per_s"], int)

    @pytest.mark.rule("SPEED-MACHINE")
    @pytest.mark.sw_loopback
    def test_the_machine_lines_follow_the_rows(self, cli, capsys):
        """sw_loopback: under the CLI's rows come the machine's lines, the OS first and termapy's version on the Software line."""
        # Act
        result = cli.repl.dispatch_full("/app.speedtest lines=50")

        # Assert
        assert result.success is True, result.error
        out = [line.strip() for line in capsys.readouterr().out.splitlines() if line.strip()]
        rows_end = next(index for index, line in enumerate(out) if line.startswith("log "))
        notes = out[rows_end + 1 :]
        assert notes[0].startswith(f"Machine:  {result.data['machine']['os']}, ")
        assert notes[-1].startswith(f"Software: termapy {VERSION}, Python ")
        assert len(notes) in (2, 3), "Machine, Graphics where a GPU is read, Software"

    @pytest.mark.rule("SPEED-MACHINE")
    @pytest.mark.sw_loopback
    def test_withheld_host_info_leaves_the_machine_out(self, cli, capsys):
        """sw_loopback: where host_info is withheld (MCP by default) the rows show and the machine does not, in the text or the JSON."""
        # Arrange
        cli.ctx.capabilities = replace(cli.ctx.capabilities, host_info=False)

        # Act
        result = cli.repl.dispatch_full("/app.speedtest lines=50")

        # Assert
        assert list(_rows(result)) == ["cpu", "port", "log"]
        assert result.data["machine"] is None
        out = capsys.readouterr().out
        assert "Machine:" not in out and "Software:" not in out

    @pytest.mark.rule("SPEED-LAYERS")
    @pytest.mark.sw_loopback
    def test_with_no_config_there_is_no_log_row(self, cli):
        """sw_loopback: with no config loaded there is no config folder, so the log row is left out."""
        # Arrange
        cli.ctx.config_path = ""

        # Act
        result = cli.repl.dispatch_full("/app.speedtest lines=50")

        # Assert
        assert list(_rows(result)) == ["cpu", "port"]

    @pytest.mark.rule("SPEED-PORT")
    def test_the_sessions_own_port_is_refused(self, cli):
        """port= naming the config's own port fails before anything is sent: that port is a device."""
        # Act
        result = cli.repl.dispatch_full("/app.speedtest port=demo")

        # Assert
        assert result.success is False
        assert result.error == (
            "demo is this config's port: port= names a loopback adapter, its TX joined to its RX"
        )

    @pytest.mark.rule("SPEED-PORT")
    @pytest.mark.sw_loopback
    def test_withheld_device_writes_refuse_a_named_port_only(self, cli):
        """sw_loopback: without device_writes a named port is refused; the in-process loop:// still runs."""
        # Arrange
        cli.ctx.capabilities = replace(cli.ctx.capabilities, device_writes=False)

        # Act
        named = cli.repl.dispatch_full("/app.speedtest port=COM250")
        loop = cli.repl.dispatch_full("/app.speedtest lines=50")

        # Assert
        assert named.success is False
        assert "requires the device_writes capability" in named.error
        assert list(_rows(loop)) == ["cpu", "port", "log"]


class TestTui:
    @pytest.mark.rule("SPEED-LAYERS")
    @pytest.mark.rule("SPEED-PORT")
    @pytest.mark.sw_loopback
    def test_the_tui_adds_its_rows_and_leaves_the_session_alone(self, tmp_path):
        """sw_loopback: twice running, the TUI times port, rx, pane and screen on a test screen, closes it, and shows the table with the TUI's size; the session's line count and log never see the load."""
        # Arrange
        from termapy.app import SerialTerminal
        from termapy.dialogs.speed_screen import SpeedScreen

        cfg, path = write_config(tmp_path, "proj", title="proj")
        cfg["_config_path"] = str(path)
        app = SerialTerminal(cfg, str(path))
        app.repl.global_root = tmp_path

        async def scenario():
            async with app.run_test(size=(110, 34)) as pilot:
                await until(pilot, lambda: app.is_running)
                counted = app._line_counter

                for run in ("first", "second"):
                    # Act
                    result, _ = await dispatch_on_worker(
                        pilot, app, "/app.speedtest lines=300", seconds=60.0
                    )

                    # Assert
                    rows = _rows(result)
                    expected = ["cpu", "port", "log", "rx", "pane", "screen"]
                    assert list(rows) == expected, f"{run} run, headless: no terminal row"
                    actual = (rows["port"]["lines"], rows["port"]["lost"], rows["pane"]["lines"])
                    assert actual == (300, 0, 300), f"{run} run: every line through"
                    assert rows["screen"]["fps"] is not None
                    assert not isinstance(app.screen, SpeedScreen), f"{run} run: screen closed"
                    screen = result.data["machine"]["screen"]
                    assert screen == {"columns": 110, "rows": 34}, "the TUI's own size"

                log = app.query_one("#output", RichLog)
                shown = [strip.text.rstrip() for strip in log.lines]
                assert any(line.startswith("rx ") for line in shown), "the table reached the pane"
                # The pane wraps a long line: read the last Software line's words.
                last = max(i for i, line in enumerate(shown) if line.startswith("Software: "))
                words = " ".join(shown[last:]).split()
                assert words[-3:] == ["110", "x", "34"], "the TUI's size ends the Software line"
                assert not any("termapy speed test" in line for line in shown), (
                    "no load line in the session's pane"
                )
                assert app._line_counter == counted, "the session's line count is unchanged"
                log_path = app.session_log.path
                assert log_path is not None, "the session keeps a log"
                assert "termapy speed test" not in log_path.read_text(encoding="utf-8"), (
                    "no load line in the session log"
                )

        asyncio.run(scenario())
