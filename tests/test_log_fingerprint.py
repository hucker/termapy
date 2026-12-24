"""``/log.fingerprint``: the session provenance report and each of its sections.

Runs on the ``CLITerminal`` DEMO rig.  The CLI has no session log, so
the report is read through ``--show``, which echoes it to the terminal;
the handler had no test at all until this file (2026-10-12).  Since
2026-10-16 the command declares ``session_log``, which the CLI lacks, so
the rig grants it: these tests are about the report's content, not about
which frontend may write it.
"""

from __future__ import annotations

import json
import os
import re
import socket
import sys
import sysconfig
from pathlib import Path

import pytest

from termapy.builtins.commands import _host_facts as host
from termapy.cli import CLITerminal
from termapy.defaults import default_cfg
from termapy.plugins import CapabilitySet


def _make(tmp_path, connect: bool) -> CLITerminal:
    """A CLI on the DEMO port, connected or not, its cfg folder under tmp_path."""
    default_serial = default_cfg()["serial"]
    assert isinstance(default_serial, dict), "DEFAULT_CFG['serial'] is a dict"
    cfg = {**default_cfg(), "serial": {**default_serial, "port": "DEMO", "baud_rate": 115200}}
    config_path = tmp_path / "rig" / "rig.cfg"
    config_path.parent.mkdir()
    config_path.write_text(json.dumps(cfg))
    terminal = CLITerminal(cfg, str(config_path), no_color=True, term_width=120)
    # The checkout has a real termapy_cfg/plugin/; keep it out of the lifecycle.
    terminal.repl.global_root = tmp_path
    caps = terminal.ctx.capabilities.union(CapabilitySet(session_log=True))
    terminal.ctx.capabilities = caps
    if connect:
        assert terminal._connect() is True, "the DEMO port opens"
    return terminal


@pytest.fixture
def cli(tmp_path):
    """A connected CLI on the DEMO port."""
    terminal = _make(tmp_path, connect=True)
    yield terminal
    terminal._disconnect()


def _section(out: str, title: str) -> list[str]:
    """The indented lines under ``title:`` up to the next blank line."""
    lines = out.splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == title) + 1
    body = []
    for line in lines[start:]:
        if not line.strip():
            break
        body.append(line.strip())
    return body


class TestFingerprint:
    def test_show_echoes_every_section(self, cli, capsys, tmp_path):
        """--show prints the report: identity, terminal, config, serial port, and runtime flags, framed by markers."""
        # Act
        result = cli.repl.dispatch_full("/log.fingerprint --show")

        # Assert
        out = capsys.readouterr().out
        assert result.success is True, result.error
        assert "=== Termapy session fingerprint ===" in out and "=== end fingerprint ===" in out
        for key in ("Termapy Version", "Python", "Platform", "OS Name", "CPU Check"):
            assert key in out, f"{key} line"
        config = _section(out, "Config:")
        assert any(line.startswith("Config Name") and line.endswith("rig") for line in config), (
            config
        )
        assert any(
            line.startswith("Config Path") and line.endswith("rig.cfg") for line in config
        ), config
        assert any(line.startswith("Line Ending") and line.endswith("'\\r'") for line in config), (
            config
        )
        serial = _section(out, "Serial port:")
        assert any(line.startswith("Connected") and line.endswith("True") for line in serial), (
            serial
        )
        assert any(line.startswith("Port Name") and line.endswith("DEMO") for line in serial), (
            serial
        )
        assert any(line.startswith("Baud Rate") and line.endswith("115200") for line in serial), (
            serial
        )
        assert any(line.startswith("DTR") for line in serial), "control lines are reported"
        assert "Runtime flags:" in out
        assert result.value == (
            out.count("\n", out.index("=== Termapy"), out.index("=== end") + 1) + 1
        ), "the value is the line count of the report"

    @pytest.mark.rule("record-one-format")
    def test_json_answers_with_the_facts(self, cli, capsys):
        """--json carries the fingerprint as data with real types, and prints no page beside the envelope."""
        # Act
        result = cli.repl.dispatch_full("/log.fingerprint --show --json")

        # Assert
        out = capsys.readouterr().out
        data = result.data
        assert isinstance(data, dict), "the facts, not a line count alone"
        actual = (
            data["config"]["name"],
            data["serial"]["port"],
            data["serial"]["baudrate"],
            data["serial"]["connected"],
            data["config"]["line_ending"],
        )
        assert actual == ("rig", "DEMO", 115200, True, "\r"), "each fact in its own JSON type"
        assert "=== Termapy session fingerprint ===" not in out, "the page is the view, not data"

    @pytest.mark.rule("LOG-FINGERPRINT")
    def test_with_no_session_log_the_page_shows_and_says_why(self, cli, capsys):
        """With no session log to write into, the page prints on screen under a line that says why."""
        # Arrange -- the rig's frontend keeps no session log
        assert cli.ctx.internal.session_log_path() is None, "the rig has no session log"

        # Act
        result = cli.repl.dispatch_full("/log.fingerprint")

        # Assert
        out = capsys.readouterr().out
        assert result.success is True, result.error
        assert "No session log until a config is loaded" in out, out
        assert "Fingerprint written to" not in out, "nothing was written, so it says nothing was"
        assert "=== Termapy session fingerprint ===" in out, "the page is shown instead"

    def test_disconnected_port_is_reported_as_such(self, tmp_path, capsys):
        """With no port open the serial section says so instead of reading parameters."""
        terminal = _make(tmp_path, connect=False)
        terminal.repl.dispatch_full("/log.fingerprint --show")
        serial = _section(capsys.readouterr().out, "Serial port:")
        assert any(line.startswith("Connected") and line.endswith("False") for line in serial), (
            serial
        )
        assert any("port handle" in line and "not available" in line for line in serial), serial

    def test_terminal_section_lists_a_recognized_variable(self, cli, capsys, monkeypatch):
        """A recognized terminal variable appears under Terminal: with its value."""
        # The environment is the input here, not a code path being replaced.
        monkeypatch.setenv("TERM_PROGRAM", "termapy-probe")
        cli.repl.dispatch_full("/log.fingerprint --show")
        terminal = _section(capsys.readouterr().out, "Terminal:")
        assert any(
            line.startswith("TERM_PROGRAM") and line.endswith("termapy-probe") for line in terminal
        ), terminal

    def test_runtime_flags_list_the_session_toggles(self, cli, capsys):
        """Flags the session has set appear under Runtime flags:, one per line."""
        cli.repl.ctx.ns("flags")["hex"] = True
        cli.repl.dispatch_full("/log.fingerprint --show")
        flags = _section(capsys.readouterr().out, "Runtime flags:")
        assert any(line.startswith("hex") and line.endswith("True") for line in flags), flags


def _line(lines: list[str], label: str) -> str:
    """The value of the line labeled ``label``, after its colon; a label is padded to its section's widest."""
    line = next(line for line in lines if line.split(":", 1)[0].strip() == label)
    return line.split(":", 1)[1].strip()


def _this_terminal() -> dict[str, int] | None:
    """The size of the terminal this test process writes to, or None when it has none."""
    stream = sys.__stdout__
    if stream is None:
        return None
    try:
        size = os.get_terminal_size(stream.fileno())
    except (OSError, ValueError):
        return None
    return {"columns": size.columns, "rows": size.lines}


class TestWhereItRuns:
    """What a slow or broken session's report needs to be compared with a good one."""

    @pytest.mark.rule("LOG-FINGERPRINT")
    def test_the_report_names_the_python_and_the_cpu_count(self, cli, capsys):
        """The report names how Python was built, the interpreter (home as ~) and the CPU count."""
        # Arrange
        build = "free-threaded" if sysconfig.get_config_var("Py_GIL_DISABLED") else "GIL build"
        executable = Path(sys.executable)
        try:
            shown = str(Path("~") / executable.relative_to(Path.home()))
        except ValueError:
            shown = str(executable)  # an interpreter outside the home folder, as on CI

        # Act
        cli.repl.dispatch_full("/log.fingerprint --show")

        # Assert
        lines = [line.strip() for line in capsys.readouterr().out.splitlines()]
        actual = (build in _line(lines, "Python"), _line(lines, "Executable"), _line(lines, "CPUs"))
        expected = (True, shown, str(os.cpu_count()))
        assert actual == expected

    @pytest.mark.rule("LOG-FINGERPRINT")
    def test_the_terminal_section_gives_its_size(self, cli, capsys):
        """The terminal's size heads Terminal:, or the report says there is no terminal."""
        # Arrange
        size = _this_terminal()
        expected = f"{size['columns']} x {size['rows']}" if size else "(no terminal)"

        # Act
        result = cli.repl.dispatch_full("/log.fingerprint --show --json")
        cli.repl.dispatch_full("/log.fingerprint --show")

        # Assert
        terminal = _section(capsys.readouterr().out, "Terminal:")
        assert _line(terminal, "Terminal Size") == expected
        assert isinstance(result.data, dict)
        assert result.data["terminal"]["size"] == size, "columns and rows as numbers"

    @pytest.mark.rule("LOG-FINGERPRINT")
    def test_a_python_or_textual_setting_is_listed(self, cli, capsys, monkeypatch):
        """A Python or Textual environment variable that is set is listed with its value; others are not."""
        # The environment is the input here, not a code path being replaced.
        monkeypatch.setenv("TEXTUAL", "devtools")
        monkeypatch.setenv("PYTHONDEVMODE", "1")
        monkeypatch.setenv("TERM_PROGRAM", "termapy-probe")

        # Act
        result = cli.repl.dispatch_full("/log.fingerprint --show --json")
        cli.repl.dispatch_full("/log.fingerprint --show")

        # Assert
        listed = _section(capsys.readouterr().out, "Python and Textual variables:")
        actual = (_line(listed, "TEXTUAL"), _line(listed, "PYTHONDEVMODE"))
        assert actual == ("devtools", "1")
        assert not any(line.startswith("TERM_PROGRAM") for line in listed), "a terminal variable"
        assert isinstance(result.data, dict)
        assert result.data["variables"]["TEXTUAL"] == "devtools"

    @pytest.mark.rule("LOG-FINGERPRINT")
    def test_with_no_setting_the_report_says_none_is_set(self, cli, capsys, monkeypatch):
        """With no Python or Textual variable in the environment, the section says none is set."""
        # The environment is the input here, not a code path being replaced.
        for name in list(os.environ):
            if name.upper().startswith(("PYTHON", "TEXTUAL")):
                monkeypatch.delenv(name)

        # Act
        cli.repl.dispatch_full("/log.fingerprint --show")

        # Assert
        listed = _section(capsys.readouterr().out, "Python and Textual variables:")
        assert listed == ["(none set)"]

    @pytest.mark.rule("LOG-FINGERPRINT")
    def test_the_cpu_check_times_python_here(self, cli, capsys):
        """The CPU check gives the best of three timings of a million additions, as text and as a number."""
        # Act
        result = cli.repl.dispatch_full("/log.fingerprint --show --json")
        cli.repl.dispatch_full("/log.fingerprint --show")

        # Assert
        lines = [line.strip() for line in capsys.readouterr().out.splitlines()]
        assert re.fullmatch(
            r"1,000,000 additions in \d+ ms \(best of 3\)", _line(lines, "CPU Check")
        )
        assert isinstance(result.data, dict)
        check = result.data["cpu_check"]
        assert check["additions"] == 1_000_000 and check["best_ms"] > 0, check


class TestNamesNoOne:
    """The fingerprint holds no host name, user name or network address (LOG-FINGERPRINT)."""

    @pytest.mark.rule("LOG-FINGERPRINT")
    def test_no_host_name_and_the_home_folder_is_a_tilde(self, cli, capsys, monkeypatch):
        """Neither the page nor the data holds the host name or the home folder; a path under home starts with ~."""
        # Arrange -- the environment is the input here, not a code path being replaced.
        home = str(Path.home())
        monkeypatch.setenv("PYTHONPATH", str(Path.home() / "lib"))
        monkeypatch.setenv("SSH_CONNECTION", "192.0.2.10 50000 192.0.2.20 22")

        # Act
        result = cli.repl.dispatch_full("/log.fingerprint --show --json")
        cli.repl.dispatch_full("/log.fingerprint --show")

        # Assert
        out = capsys.readouterr().out
        page = out[out.index("=== Termapy session fingerprint ===") :]
        data = json.dumps(result.data)
        hostname = socket.gethostname()
        assert "Hostname" not in page
        assert hostname not in page and hostname not in data, "the machine's name"
        assert home.lower() not in page.lower(), "the home folder names the user"
        assert json.dumps(home).strip('"').lower() not in data.lower(), "nor in the data"
        assert "192.0.2.10" not in page and "192.0.2.10" not in data, "SSH_CONNECTION's addresses"
        listed = _section(page, "Python and Textual variables:")
        assert _line(listed, "PYTHONPATH") == str(Path("~") / "lib")


class TestMachineSections:
    """Graphics and Power: read on Windows, said to be unread elsewhere."""

    @pytest.mark.rule("LOG-FINGERPRINT")
    @pytest.mark.skipif(
        sys.platform != "win32", reason="the GPU, display and power readers are Windows'"
    )
    def test_on_windows_graphics_and_power_are_read(self, cli, capsys):
        """On Windows the report names the CPU, the GPUs with their drivers, the power source and mode."""
        # Act
        result = cli.repl.dispatch_full("/log.fingerprint --show --json")
        cli.repl.dispatch_full("/log.fingerprint --show")

        # Assert
        out = capsys.readouterr().out
        lines = [line.strip() for line in out.splitlines()]
        graphics = _section(out, "Graphics:")
        power = _section(out, "Power:")
        assert _line(lines, "CPU Name") != "(unavailable)"
        assert any(line.startswith(("GPU 1", "GPU ")) for line in graphics), graphics
        assert any(line.startswith("GPU Preference") for line in graphics), graphics
        assert [line.split(":", 1)[0].strip() for line in power] == [
            "Power Source",
            "Power Mode",
            "Battery Saver",
        ]
        data = result.data
        assert isinstance(data, dict)
        assert isinstance(data["graphics"]["gpus"], list) and isinstance(data["power"], dict)
        assert data["memory"]["total_bytes"] > data["memory"]["free_bytes"] > 0

    @pytest.mark.rule("LOG-FINGERPRINT")
    @pytest.mark.skipif(sys.platform == "win32", reason="Windows reads these")
    def test_elsewhere_the_sections_say_they_were_not_read(self, cli, capsys):
        """Off Windows the Graphics and Power sections say they were not read, and their data is null."""
        # Act
        result = cli.repl.dispatch_full("/log.fingerprint --show --json")
        cli.repl.dispatch_full("/log.fingerprint --show")

        # Assert
        out = capsys.readouterr().out
        actual = (_section(out, "Graphics:"), _section(out, "Power:"))
        assert actual == (["(not read on this OS)"], ["(not read on this OS)"])
        assert isinstance(result.data, dict)
        assert (result.data["graphics"], result.data["power"]) == (None, None)


class TestWindowsCodes:
    """The Windows codes the readers turn into the names Settings shows."""

    def test_a_driver_date_reads_as_iso(self):
        """A driver date as Windows writes it reads as year-month-day; anything else as none."""
        actual = [host.iso_date(text) for text in ("9-16-2025", "12-1-2024", "", None, "2025-09")]
        assert actual == ["2025-09-16", "2024-12-01", None, None, None]

    def test_a_gpu_preference_reads_as_its_settings_name(self):
        """GpuPreference 0, 1 and 2 read as Settings names them, among other pairs; a value without one as none."""
        values = (
            "GpuPreference=0;",
            "SwapEffectUpgradeEnable=1;GpuPreference=1;",
            "GpuPreference=2;",
            "GpuPreference=7;",
            "SwapEffectUpgradeEnable=1;",
        )
        actual = [host.gpu_preference(value) for value in values]
        expected = ["Let Windows decide", "Power saving", "High performance", "7", None]
        assert actual == expected

    def test_a_power_scheme_reads_as_its_power_mode(self):
        """Each overlay scheme on Microsoft's power slider page reads as its Settings name; an unknown one as itself."""
        schemes = (
            "961CC777-2547-4F9D-8174-7D86181B8A7A",
            "00000000-0000-0000-0000-000000000000",
            "ded574b5-45a0-4f42-8737-46345c09c238",
            "12345678-0000-0000-0000-000000000000",
        )
        actual = [host.power_mode(scheme) for scheme in schemes]
        expected = [
            "Best power efficiency",
            "Balanced",
            "Best performance",
            "12345678-0000-0000-0000-000000000000",
        ]
        assert actual == expected
