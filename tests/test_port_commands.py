"""The /port command family driven through the dispatcher on the CLI DEMO rig.

Until 2026-10-12 the port plugin's output path had never run in-process:
the CLI gold script and the subprocess tests named the commands, but
coverage showed ``_apply`` and every handler below ``/port.list`` as
unexecuted, and eight of them (the signal reads, ``/port.flow_control``,
``/port.help``, ``/port.mode``, ``/port.usb``) were named by no test at
all.  These tests drive each command the way a user or a script does --
``repl.dispatch_full`` on a ``CLITerminal`` connected to the DEMO port
(``conftest.py``'s ``cli``) -- and pin the scriptable
``value``, the printed line and the side effect on the open port and the
session cfg.  The chip commands run against the ``TERMAPY_DEMO_FLEET``
roster, the environment layer that exists precisely because a dispatched
command has no ``source=`` to inject.
"""

from __future__ import annotations

import json
import shutil
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from termapy.cli import CLITerminal
from termapy.config import load_config, setup_demo_config
from termapy.demo import FakeSerial
from termapy.plugins import CmdResult
from termapy.plugins.capabilities import STATE_MESSAGES, refusal_text


def _demo_port(cli: CLITerminal) -> FakeSerial:
    """The FakeSerial the rig holds open, typed for attribute asserts."""
    port = cli.engine.port_obj
    assert isinstance(port, FakeSerial), "the DEMO engine opens a FakeSerial"
    return port


# ── help and the bare root ──────────────────────────────────────────────────


class TestHelp:
    def test_port_help_renders_the_port_page(self, cli, capsys):
        """/port.help is /help port: the man page for the family, with the resolved name as the value."""
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.help")
        assert result.value == "port", "the resolved name, so a script can confirm the match"
        assert "port.connect" in capsys.readouterr().out, "the page lists the subcommands"

    @pytest.mark.rule("bare-declared")
    def test_bare_port_lists_without_a_picker(self, cli):
        """A bare /port runs /port.list where no picker exists (the CLI); the TUI opens its picker."""
        bare = cli.repl.dispatch_full("/port")
        listed = cli.repl.dispatch_full("/port.list")
        assert bare.success, bare.error
        assert bare.value == listed.value, "bare /port is /port.list"

    def test_a_name_after_port_is_not_a_connect(self, cli):
        """/port COM4 fails naming the subcommands and the open port stays: /port.connect opens a port by name."""
        # Arrange
        before = cli.engine.open_device

        # Act
        result = cli.repl.dispatch_full("/port COM4")

        # Assert
        assert not result.success, "a name after /port is a subcommand, and COM4 is none"
        assert "/port takes no argument; COM4 is not a subcommand" in result.error, (
            "says /port takes nothing and names what was typed"
        )
        assert "connect" in result.error, "and lists connect among the subcommands"
        actual = (cli.engine.is_connected, cli.engine.open_device)
        assert actual == (True, before), "the open port did not move"

    def test_the_space_form_is_port_connect(self, cli):
        """/port connect DEMO answers as /port.connect DEMO does: the family's subcommand, spelled with a space."""
        spaced = cli.repl.dispatch_full("/port connect DEMO")
        dotted = cli.repl.dispatch_full("/port.connect DEMO")
        assert (spaced.success, spaced.value) == (dotted.success, dotted.value), (
            "the space form redirects to the dotted one"
        )

    @pytest.mark.rule("flag-twin-is-its-command")
    def test_port_list_reads_its_pattern_as_ports_does(self, cli, monkeypatch):
        """/port.list FTDI lists the FTDI port alone, the filter --ports applies, and none matching is an empty answer."""
        # Arrange -- the three-port demo fleet: COM3 FTDI, COM4 Silicon Labs, COM7
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")

        # Act
        ftdi = cli.repl.dispatch_full("/port.list FTDI")
        nothing = cli.repl.dispatch_full("/port.list nosuch")

        # Assert
        assert [record["device"] for record in ftdi.data] == ["COM3"], "it ignored the pattern"
        assert (nothing.success, nothing.value) == (True, 0), (
            "a filter matching nothing is no failure"
        )

    @pytest.mark.rule("port-list-one-door")
    def test_the_port_picker_lists_what_port_list_lists(self, cli, monkeypatch):
        """The picker's rows start with /port.list's ports, from the one door, then its own extras (the loopback)."""
        # Arrange
        from termapy import port_control
        from termapy.dialogs._common import _port_facts

        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")

        # Act
        listed = [record["device"] for record in cli.repl.dispatch_full("/port.list").data]
        picker = [fact.device for fact in _port_facts()]

        # Assert
        assert picker[: len(listed)] == listed, "the same ports, in the same order"
        assert picker[-1] == port_control.loopback_port_facts().device, (
            "then what only a picker offers"
        )


# ── read-only input signals ─────────────────────────────────────────────────


class TestSignals:
    def test_each_signal_reads_the_port_level(self, cli):
        """/port.cts, /port.dsr, /port.ri and /port.cd each return the live level as 0 or 1."""
        port = _demo_port(cli)
        for signal in ("cts", "dsr", "ri", "cd"):
            result = cli.repl.dispatch_full(f"/port.{signal}")
            expected = int(getattr(port, signal))
            assert result.value == expected, f"{signal} mirrors the port"

    def test_a_value_is_refused_as_read_only(self, cli, capsys):
        """An input signal takes no argument: the command fails saying so, printed once, with no level."""
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.dsr 1")
        assert (result.success, result.error) == (False, "DSR is read-only"), (
            "a refusal is a failure"
        )
        assert capsys.readouterr().out.count("DSR is read-only") == 1, "dispatch prints it, once"
        assert result.value == "", "a refusal is not a scriptable level"

    def test_disconnected_reports_not_connected(self, cli, capsys):
        """Without an open port a signal read fails with Disconnected and returns no level."""
        cli._disconnect()
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.cd")
        assert STATE_MESSAGES["serial_connected"] in capsys.readouterr().out
        assert (result.success, result.error) == (False, STATE_MESSAGES["serial_connected"]), (
            "no port, no level"
        )
        assert result.value == ""


# ── DTR / RTS ───────────────────────────────────────────────────────────────


class TestHardwareLines:
    def test_bare_reads_the_level(self, cli):
        """/port.dtr with no argument returns the live level as 0 or 1."""
        port = _demo_port(cli)
        port.dtr = True
        result = cli.repl.dispatch_full("/port.dtr")
        assert result.value == 1

    def test_a_value_sets_the_line(self, cli, capsys):
        """/port.dtr off drives the line low and answers the new level, 0, as the value too."""
        port = _demo_port(cli)
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.dtr off")
        assert port.dtr is False, "the line followed the command"
        assert capsys.readouterr().out.strip() == "0", "the answer is the level alone"
        assert result.value == 0, "a set answers the level it set"

    def test_an_unknown_token_is_refused(self, cli, capsys):
        """A token outside the 0/1/on/off set changes nothing and names the valid forms."""
        port = _demo_port(cli)
        port.rts = True
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.rts maybe")
        assert (
            "Invalid RTS value: maybe (use on/off/true/false/yes/no/1/0/y/n/t/f or toggle)"
            in capsys.readouterr().out
        )
        assert result.success is False, "a refused value fails the command"
        assert port.rts is True, "a refused value leaves the line alone"

    def test_toggle_twice_flips_and_flips_back(self, cli, capsys):
        """/port.dtr toggle twice: the line flips, then flips back, each answering the level it left."""
        # Arrange
        port = _demo_port(cli)
        port.dtr = True
        capsys.readouterr()

        # Act
        first = cli.repl.dispatch_full("/port.dtr toggle")
        first_level = port.dtr
        second = cli.repl.dispatch_full("/port.dtr toggle")

        # Assert
        actual = (first.value, first_level, second.value, port.dtr)
        expected = (0, False, 1, True)
        assert actual == expected, "the second toggle starts from the first's level"
        assert capsys.readouterr().out.split() == ["0", "1"], "each answer is the level alone"

    def test_a_pulse_sets_each_value_and_answers_the_last(self, cli, capsys):
        """/port.rts on ~10ms off pulses the line and answers 0, the level it leaves, as the value too."""
        # Arrange
        port = _demo_port(cli)
        port.rts = False
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/port.rts on ~10ms off")

        # Assert
        actual = (result.success, result.value, port.rts, capsys.readouterr().out.strip())
        expected = (True, 0, False, "0")
        assert actual == expected, "the answer is the last level alone"

    def test_toggle_in_json_answers_the_new_level(self, cli, capsys):
        """--json answers a toggle with the level it set, as a number."""
        # Arrange
        port = _demo_port(cli)
        port.rts = False
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("/port.rts toggle --json")
        envelope = json.loads(capsys.readouterr().out.strip().splitlines()[-1])

        # Assert
        assert (envelope["success"], envelope["value"]) == (True, 1)
        assert port.rts is True, "the line followed the toggle"

    def test_disconnected_reports_not_connected(self, cli, capsys):
        """A line read or set without an open port fails with Disconnected."""
        cli._disconnect()
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.dtr 1")
        assert STATE_MESSAGES["serial_connected"] in capsys.readouterr().out
        assert result.success is False, "nothing was set"

    @pytest.mark.parametrize(
        ("command", "level"),
        [
            ("dtr", True),
            ("dtr", False),
            ("cts", None),  # an input: the DEMO port's own level, read-only
        ],
    )
    def test_help_shows_the_level_the_command_returns(self, cli, capsys, command, level):
        """/help's CURRENT STATE for a line or signal is the 0/1 the command returns, not pyserial's True/False."""
        # Arrange
        if level is not None:
            setattr(_demo_port(cli), command, level)
        expected = cli.repl.dispatch_full(f"/port.{command}").value
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full(f"/help port.{command}")

        # Assert
        actual = capsys.readouterr().out
        assert f"CURRENT STATE\n  {expected}\n" in actual, (
            f"help and /port.{command} agree:\n{actual}"
        )
        assert expected in (0, 1), "the command answers 0 or 1"


# ── frame properties ────────────────────────────────────────────────────────


class TestProperties:
    def test_bare_reads_the_live_value(self, cli):
        """/port.baud_rate with no argument returns the open port's baud rate."""
        result = cli.repl.dispatch_full("/port.baud_rate")
        assert result.value == 115200

    def test_a_value_sets_the_port_and_the_session_cfg(self, cli, capsys):
        """/port.baud_rate 9600 changes the open port and the session cfg together."""
        port = _demo_port(cli)
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/port.baud_rate 9600")

        # Assert
        assert (port.baudrate, cli.cfg["serial"]["baud_rate"]) == (9600, 9600), "port and cfg agree"
        assert capsys.readouterr().out.strip() == "9600", "the answer is the rate alone"
        assert result.value == 9600, "a set answers the rate it set"

    def test_parity_is_upper_cased_before_validation(self, cli):
        """/port.parity e is parity E: the letter is normalized, not rejected."""
        port = _demo_port(cli)
        cli.repl.dispatch_full("/port.parity e")
        assert (port.parity, cli.cfg["serial"]["parity"]) == ("E", "E")

    def test_a_value_outside_the_valid_set_is_refused(self, cli, capsys):
        """A data-bits value outside 5-8 is refused with the valid set, and nothing changes."""
        port = _demo_port(cli)
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.byte_size 9")
        assert "Invalid data bits: 9 (use 5, 6, 7, 8, cycle)" in capsys.readouterr().out
        assert result.success is False, "a refused value fails the command"
        assert (port.bytesize, cli.cfg["serial"]["byte_size"]) == (8, 8), (
            "refused value applied nowhere"
        )

    @pytest.mark.rule("failure-is-failure")
    def test_a_non_number_is_refused(self, cli, capsys):
        """A baud rate that is not an integer fails by name, printed once.

        Until 2026-10-16 every /port.* setter printed its refusal and
        returned success, so a script or agent read a typo as applied.
        """
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.baud_rate fast")
        assert (result.success, result.error) == (False, "Invalid baud rate: fast"), (
            "a refusal is a failure"
        )
        assert capsys.readouterr().out.count("Invalid baud rate: fast") == 1, (
            "dispatch prints it, once"
        )

    def test_json_carries_the_refusal(self, cli, capsys):
        """A refused set answers --json with success false and the reason in error."""
        capsys.readouterr()
        cli.repl.dispatch_full("/port.baud_rate fast --json")
        envelope = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert (envelope["success"], envelope["error"]) == (False, "Invalid baud rate: fast")

    def test_disconnected_read_shows_the_cfg_value(self, cli, capsys):
        """Without an open port the cfg value is the answer, the bare number a script captures too."""
        cli._disconnect()
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.baud_rate")
        assert capsys.readouterr().out.strip() == "115200", "the config's rate, nothing beside it"
        assert result.value == 115200, "scripts get the number"


class TestCycle:
    """cycle moves an enum port setting to its next value in declared order, wrapping, on the port and the cfg."""

    @pytest.mark.parametrize(
        ("command", "start", "expected"),
        [
            ("parity", "N", ["E", "O"]),
            ("parity", "S", ["N", "E"]),
            ("byte_size", "7", [8, 5]),
            ("stop_bits", "1", [1.5, 2]),
            ("baud_rate", "460800", [921600, 110]),
            ("flow_control", "xonxoff", ["manual", "none"]),
        ],
    )
    def test_two_cycles_step_twice_and_wrap(self, cli, command, start, expected):
        """Each cycle starts from the last one's value, and the last value wraps to the first."""
        # Arrange
        assert cli.repl.dispatch_full(f"/port.{command} {start}").success, start

        # Act
        actual = [cli.repl.dispatch_full(f"/port.{command} cycle").value for _ in range(2)]

        # Assert
        assert actual == expected, f"{command} from {start}"
        assert cli.cfg["serial"][command] == expected[-1], "the session cfg holds the last value"

    def test_cycle_reaches_the_port(self, cli):
        """A cycled parity is the open port's parity, not only the config's."""
        port = _demo_port(cli)
        cli.repl.dispatch_full("/port.parity cycle")
        assert port.parity == "E", "the port moved from N to E"

    def test_cycle_without_a_port_is_refused(self, cli):
        """With the port closed a cycle changes nothing and says Disconnected, as a set does."""
        cli._disconnect()
        result = cli.repl.dispatch_full("/port.parity cycle")
        assert (result.success, result.error) == (False, STATE_MESSAGES["serial_connected"]), (
            "a cycle needs the port like any set"
        )
        assert cli.cfg["serial"]["parity"] == "N", "the config is untouched"


# ── /port.mode ──────────────────────────────────────────────────────────────


class TestMode:
    def test_bare_shows_baud_and_frame(self, cli):
        """/port.mode with no argument reports the configured baud and frame as one token pair."""
        result = cli.repl.dispatch_full("/port.mode")
        assert result.value == "115200 8N1"

    def test_bare_data_carries_each_field(self, cli):
        """Bare /port.mode's data is the frame field by field, baud and custom as /port.baud_rate spells them."""
        # Act
        result = cli.repl.dispatch_full("/port.mode")

        # Assert
        actual = result.data
        expected = {
            "baud_rate": 115200,
            "custom": False,
            "byte_size": 8,
            "parity": "N",
            "stop_bits": 1,
        }
        assert actual == expected, "four frame facts with their JSON types, no prose to parse"

    def test_bare_data_follows_a_set(self, cli):
        """After /port.mode 9600 E71, bare /port.mode's data reports the new frame."""
        # Act
        cli.repl.dispatch_full("/port.mode 9600 E71")
        result = cli.repl.dispatch_full("/port.mode")

        # Assert
        actual = result.data
        expected = {
            "baud_rate": 9600,
            "custom": False,
            "byte_size": 7,
            "parity": "E",
            "stop_bits": 1,
        }
        assert actual == expected, "the data is read at the query, not cached"

    def test_baud_and_frame_apply_to_the_port_and_the_cfg(self, cli):
        """/port.mode 9600 E71 sets all four frame fields on the port and in the session cfg."""
        port = _demo_port(cli)

        # Act
        result = cli.repl.dispatch_full("/port.mode 9600 E71")

        # Assert
        actual_port = (port.baudrate, port.parity, port.bytesize, port.stopbits)
        assert actual_port == (9600, "E", 7, 1), "the open port carries the new frame"
        serial = cli.cfg["serial"]
        actual_cfg = (
            serial["baud_rate"],
            serial["parity"],
            serial["byte_size"],
            serial["stop_bits"],
        )
        assert actual_cfg == (9600, "E", 7, 1), "the session cfg agrees with the port"
        assert result.value == "9600 7E1", "a set answers the frame it set"

    def test_a_frame_alone_keeps_the_baud(self, cli):
        """/port.mode N82 changes the frame and leaves the baud rate as it was."""
        port = _demo_port(cli)
        result = cli.repl.dispatch_full("/port.mode N82")
        assert (port.baudrate, port.stopbits) == (115200, 2)
        assert result.value == "115200 8N2", "a set answers the frame it set"

    def test_a_bad_token_is_refused(self, cli, capsys):
        """A token that is neither a baud rate nor a frame is refused with an example, and nothing changes."""
        port = _demo_port(cli)
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.mode fast")
        assert "Invalid mode argument: fast (use e.g. 9600 N81)" in capsys.readouterr().out
        assert result.success is False, "a refused line fails the command"
        assert port.baudrate == 115200, "a refused line applies nothing"

    def test_two_frames_are_refused(self, cli, capsys):
        """Two frame tokens on one line are a duplicate, not a last-wins."""
        capsys.readouterr()
        cli.repl.dispatch_full("/port.mode N81 E71")
        assert "Duplicate mode: E71" in capsys.readouterr().out

    def test_disconnected_set_reports_not_connected(self, cli, capsys):
        """A mode set without an open port says Disconnected and leaves the cfg alone."""
        cli._disconnect()
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.mode 9600")
        assert STATE_MESSAGES["serial_connected"] in capsys.readouterr().out
        assert result.success is False, "nothing was set"
        assert cli.cfg["serial"]["baud_rate"] == 115200, "the cfg did not move without a port"


# ── /port.flow_control ──────────────────────────────────────────────────────


class TestFlowControl:
    def test_bare_shows_the_configured_mode(self, cli):
        """/port.flow_control with no argument reports the cfg mode."""
        result = cli.repl.dispatch_full("/port.flow_control")
        assert result.value == "none"

    def test_rtscts_sets_the_port_and_the_cfg(self, cli, capsys):
        """/port.flow_control rtscts turns on the hardware handshake on the port and records it in the cfg."""
        port = _demo_port(cli)
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("/port.flow_control rtscts")

        # Assert
        assert (port.rtscts, port.xonxoff) == (True, False), "hardware on, software off"
        assert cli.cfg["serial"]["flow_control"] == "rtscts"
        assert capsys.readouterr().out.strip() == "rtscts", "the answer is the mode alone"

    def test_xonxoff_replaces_rtscts(self, cli):
        """Switching to xonxoff turns the hardware handshake off: the modes are exclusive."""
        port = _demo_port(cli)
        cli.repl.dispatch_full("/port.flow_control rtscts")
        cli.repl.dispatch_full("/port.flow_control xonxoff")
        assert (port.rtscts, port.xonxoff) == (False, True)

    def test_an_unknown_mode_is_refused(self, cli, capsys):
        """A mode outside none/rtscts/xonxoff/manual is refused with the valid set, and nothing changes."""
        port = _demo_port(cli)
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.flow_control bogus")
        assert (
            "Invalid flow control: bogus (use none/rtscts/xonxoff/manual/cycle)"
            in capsys.readouterr().out
        )
        assert result.success is False, "a refused mode fails the command"
        assert (port.rtscts, cli.cfg["serial"]["flow_control"]) == (False, "none"), (
            "refused mode applied nowhere"
        )

    def test_disconnected_read_shows_the_cfg_mode(self, cli, capsys):
        """Without an open port the cfg mode is the answer, nothing beside it."""
        cli._disconnect()
        capsys.readouterr()
        cli.repl.dispatch_full("/port.flow_control")
        assert capsys.readouterr().out.strip() == "none"


# ── /port.break ─────────────────────────────────────────────────────────────


class TestBreak:
    def test_default_duration_is_reported(self, cli):
        """/port.break with no argument sends the 250 ms default and says so."""
        result = cli.repl.dispatch_full("/port.break")
        assert result.value.startswith("Break sent ("), result.value

    def test_a_non_positive_duration_is_refused(self, cli, capsys):
        """A zero duration is refused: a break lasts longer than zero."""
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.break 0")
        assert "Invalid duration: 0s (a break lasts longer than zero)" in capsys.readouterr().out
        assert result.success is False, "no break was sent"

    def test_disconnected_reports_not_connected(self, cli, capsys):
        """A break without an open port fails with Disconnected."""
        cli._disconnect()
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.break")
        assert STATE_MESSAGES["serial_connected"] in capsys.readouterr().out
        assert result.success is False, "no break was sent"


# ── /port.info ──────────────────────────────────────────────────────────────


class TestInfo:
    def test_connected_report_has_all_three_sections(self, cli, capsys, monkeypatch):
        """/port.info on the open DEMO port prints the frame, the synthesized chip rows and the live lines."""
        # Arrange -- no fleet in the environment, so DEMO resolves to its
        # synthesized record and the chip section renders.
        monkeypatch.delenv("TERMAPY_DEMO_FLEET", raising=False)
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/port.info")

        # Assert
        out = capsys.readouterr().out
        assert "DEMO  (connected)" in out, "the port row carries the state"
        assert "Termapy simulated device" in out, (
            "the chip section came from the reserved-port record"
        )
        for line in ("DTR", "RTS", "CTS", "DSR", "RI", "CD"):
            assert line in out, f"the live {line} row"
        assert result.value == "DEMO", "the scriptable value is the port name"

    def test_the_record_holds_settings_chip_and_signals_as_values(self, cli):
        """The /port.info data is real values: the baud an int, the chip its fields, the six lines booleans."""
        # Act
        data = cli.repl.dispatch_full("/port.info").data

        # Assert
        assert (data["port"], data["connected"], data["baud_rate"]) == ("DEMO", True, 115200), (
            "settings as values"
        )
        assert data["chip"]["chip"] == "DEMO", "the chip record, keyed like /port.chip.<field>"
        actual = sorted(data["signals"])
        expected = ["cd", "cts", "dsr", "dtr", "ri", "rts"]
        assert actual == expected, "the six hardware lines"
        assert all(state in (0, 1) and type(state) is int for state in data["signals"].values()), (
            "each line is its level, 0 or 1, as /port.cts and $(PORT.CTS) answer it"
        )

    def test_an_argument_is_redirected_to_port_chip(self, cli):
        """/port.info takes no port name: it fails and points at /port.chip for another port."""
        result = cli.repl.dispatch_full("/port.info COM3")
        assert result.success is False
        assert "use /port.chip COM3" in result.error


# ── /port.connect ───────────────────────────────────────────────────────────


class TestConnect:
    def test_optional_settings_land_in_the_cfg_before_the_open(self, cli):
        """/port.connect DEMO 9600 E71 lf noecho applies every optional field to the session cfg and stays connected."""
        # Act
        result = cli.repl.dispatch_full("/port.connect DEMO 9600 E71 lf noecho")

        # Assert
        serial = cli.cfg["serial"]
        actual = (serial["baud_rate"], serial["parity"], serial["byte_size"], serial["stop_bits"])
        assert actual == (9600, "E", 7, 1), "the frame fields"
        assert (cli.cfg["eol"], cli.cfg["echo"]) == ("\n", False), (
            "lf is stored as the newline it names; echo off"
        )
        assert cli.engine.is_connected is True
        assert result.value == "DEMO"

    def test_a_parse_error_fails_before_touching_the_cfg(self, cli):
        """A duplicate baud rate is refused as a failure and the cfg keeps its values."""
        result = cli.repl.dispatch_full("/port.connect DEMO 9600 19200")
        assert result.success is False
        assert "Duplicate baud rate" in result.error
        assert cli.cfg["serial"]["baud_rate"] == 115200, "nothing applied on a refused line"

    @pytest.mark.rule("connect-switches-ports")
    @pytest.mark.sw_loopback
    def test_a_different_name_switches_ports(self, cli, capsys):
        """/port.connect loop:// beside an open DEMO closes DEMO and opens loop://, banner and all."""
        # Arrange
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/port.connect loop://")
        out = capsys.readouterr().out

        # Assert
        assert result.success, result.error
        assert cli.engine.is_connected is True, "the switch ends connected"
        assert cli.engine.open_device == "loop://", "to the port that was named"
        assert cli.cfg["serial"]["port"] == "loop://", "the session cfg follows"
        assert "Disconnected: DEMO" in out and "Connected: loop://" in out, out

    @pytest.mark.rule("connect-switches-ports")
    def test_the_open_ports_own_name_only_reapplies_settings(self, cli, capsys):
        """/port.connect DEMO 9600 on an open DEMO applies the baud and closes nothing."""
        # Arrange
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/port.connect demo 9600")
        out = capsys.readouterr().out

        # Assert
        assert result.success, result.error
        assert cli.cfg["serial"]["baud_rate"] == 9600, "the setting on the line is applied"
        assert "Disconnected" not in out, "the open port was not closed for its own name"
        assert cli.engine.is_connected is True

    @pytest.mark.rule("connect-switches-ports")
    def test_a_switch_to_a_port_that_will_not_open_fails_closed(self, cli):
        """/port.connect DEMO_FAIL beside an open DEMO fails naming DEMO_FAIL, no port open, DEMO still the config's port.

        The name that never opened used to stay as an unsaved setting, which
        the leave question then asked about (review 2026-11-26, F22).
        """
        result = cli.repl.dispatch_full("/port.connect DEMO_FAIL")
        assert result.success is False and result.error.startswith("Cannot open DEMO_FAIL"), (
            result.error
        )
        assert cli.engine.is_connected is False, "the old port closed before the open was tried"
        assert cli.cfg["serial"]["port"] == "DEMO", "the name that did not open is put back"

    @pytest.mark.rule("connect-switches-ports")
    def test_a_port_that_will_not_open_leaves_the_configs_port(self, cli):
        """With no port open, /port.connect DEMO_FAIL fails and the config's port is still DEMO, try after try."""
        # Arrange
        cli._disconnect()

        # Act
        first = cli.repl.dispatch_full("/port.connect DEMO_FAIL")
        second = cli.repl.dispatch_full("/port.connect DEMO_FAIL")

        # Assert
        assert (first.success, second.success) == (False, False), "neither try opened"
        assert second.error.startswith("Cannot open DEMO_FAIL"), "the failure names the port tried"
        assert cli.cfg["serial"]["port"] == "DEMO", "no failed try leaves its name behind"

    @pytest.mark.rule("connect-switches-ports")
    @pytest.mark.sw_loopback
    def test_a_switch_stops_the_running_capture(self, cli, tmp_path):
        """/port.connect loop:// during a binary capture on DEMO stops the capture and frees its claim before the switch.

        Left running, the one capture file took both ports' bytes with
        nothing between them (review 2026-11-26, F22).
        """
        # Arrange
        started = cli._start_capture(
            path=tmp_path / "demo.bin", file_mode="wb", mode="bin", target_bytes=1000
        )
        assert started is True, "the capture starts on DEMO"

        # Act
        result = cli.repl.dispatch_full("/port.connect loop://")

        # Assert
        assert result.success, result.error
        assert cli.capture.active is False, "the capture ended with its port"
        assert cli.engine.serial_claimed is False, "its claim does not carry to the new port"

    @pytest.mark.rule("noop-says-so")
    def test_the_open_port_says_already_connected_on_the_result(self, cli):
        """/port.connect on the open port answers 'Already connected.' as its result line, so a redirect of it holds that line."""
        # Arrange
        lines: list[str] = []

        # Act
        result = cli.repl.dispatch_to("/port.connect", lines.append)

        # Assert
        assert result.success, result.error
        assert lines == ["Already connected."], "the no-op says so where a redirect reads"

    @pytest.mark.rule("failure-reported-once")
    def test_a_port_that_does_not_open_fails_with_its_reason(self, cli, capsys):
        """An open that fails answers with why, in error and printed once.

        The reason used to reach only the host's status line while the
        command failed with an empty error, so --json and MCP said nothing.
        """
        # Arrange
        cli._disconnect()
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/port.connect DEMO_FAIL")
        out = capsys.readouterr().out

        # Assert
        assert result.success is False, "the port did not open"
        assert result.error.startswith("Cannot open DEMO_FAIL"), result.error
        assert out.count("Cannot open DEMO_FAIL") == 1, (
            "dispatch prints it; the status line stays quiet"
        )


class _OpensAfter:
    """``ctx.serial.connect`` that misses the first tries as an absent port does, then opens the real one."""

    def __init__(self, cli: CLITerminal, misses: int, on_miss=None) -> None:
        self._real = cli.repl.ctx.serial.connect
        self._misses = misses
        self._on_miss = on_miss
        self.calls = 0
        cli.repl.ctx.serial.connect = self

    def __call__(self, port: str | None = None) -> None:
        self.calls += 1
        if self.calls <= self._misses:
            if self._on_miss is not None:
                self._on_miss()
            raise OSError("Cannot open DEMO: Port not found")
        self._real(port)


class TestConnectTimeout:
    """/port.connect timeout=: tries until the port opens or the time runs out."""

    @pytest.mark.rule("wait-words-with-progress")
    def test_a_timed_connect_waits_until_the_port_opens_twice(self, cli, capsys):
        """A port that misses twice opens on the third try, and a second timed connect does the same."""
        for _ in range(2):
            # Arrange
            cli._disconnect()
            opener = _OpensAfter(cli, misses=2)
            capsys.readouterr()

            # Act
            result = cli.repl.dispatch_full("/port.connect timeout=5s")

            # Assert
            assert result.success, result.error
            assert cli.engine.is_connected is True
            assert opener.calls == 3, "two misses, then the open"
            out = capsys.readouterr().out
            assert out.count("Waiting for DEMO...") == 1, "the default message, said once"

    @pytest.mark.rule("wait-words-with-progress")
    def test_a_wait_too_short_for_a_bar_still_says_what_it_is_for(self, cli, capsys):
        """A 300 ms timed connect draws no bar but prints its msg= once: the words never depend on the bar."""
        # Arrange
        cli._disconnect()
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/port.connect DEMO_FAIL timeout=300ms msg=Blink")
        out = capsys.readouterr().out

        # Assert
        assert result.success is False, "DEMO_FAIL never opens"
        assert out.count("Blink") == 1, out
        assert "[" not in out, "no bar for a wait under a second"

    @pytest.mark.rule("wait-words-with-progress")
    def test_msg_replaces_the_waiting_line_and_takes_the_rest(self, cli, capsys):
        """msg= is the waiting line, verbatim to the end; a 9600 inside it is not a baud rate."""
        # Arrange
        cli._disconnect()
        _OpensAfter(cli, misses=1)
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full(
            "/port.connect timeout=5s msg=Waiting for reboot at 9600..."
        )

        # Assert
        assert result.success, result.error
        out = capsys.readouterr().out
        assert "Waiting for reboot at 9600..." in out
        assert "Waiting for DEMO" not in out, "the message replaces the default"
        assert cli.cfg["serial"]["baud_rate"] == 115200, "text in msg= sets nothing"

    def test_a_port_that_opens_at_once_shows_no_waiting_line(self, cli, capsys):
        """When the first try opens the port there is nothing to wait for and no message."""
        cli._disconnect()
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.connect DEMO 9600 timeout=5s msg=Waiting...")
        assert result.success, result.error
        assert "Waiting" not in capsys.readouterr().out
        assert cli.cfg["serial"]["baud_rate"] == 9600, "the settings before timeout= still apply"

    def test_without_a_timeout_it_tries_once(self, cli):
        """No timeout= is one try, as /port.connect always was: the miss is the failure."""
        cli._disconnect()
        opener = _OpensAfter(cli, misses=1)
        result = cli.repl.dispatch_full("/port.connect")
        assert (result.success, opener.calls) == (False, 1)
        assert result.error == "Cannot open DEMO: Port not found"

    def test_a_timeout_that_runs_out_fails_with_the_last_reason(self, cli):
        """A port that never opens fails once the time is up, with why and how long it waited."""
        cli._disconnect()
        result = cli.repl.dispatch_full("/port.connect DEMO_FAIL timeout=300ms")
        assert result.success is False
        assert result.error.startswith("Cannot open DEMO_FAIL"), result.error
        assert "(waited " in result.error, result.error

    def test_a_bad_timeout_is_refused(self, cli):
        """A timeout that is not a duration fails before any try."""
        cli._disconnect()
        result = cli.repl.dispatch_full("/port.connect timeout=soon")
        assert result.error == "Invalid timeout: soon"
        assert cli.engine.is_connected is False

    def test_a_stop_ends_the_wait(self, cli):
        """Escape or Ctrl+C during the wait cancels the connect: typed, it says so."""
        # Arrange -- the stop arrives while the second try misses
        cli._disconnect()
        stops = iter([None, cli.repl.ctx.internal.script_stop_event.set])
        opener = _OpensAfter(cli, misses=10, on_miss=lambda: (next(stops) or (lambda: None))())

        # Act
        result = cli.repl.dispatch_full("/port.connect timeout=5s")

        # Assert
        assert result.error == "Connect canceled."
        assert opener.calls < 10, "the wait ended at the stop, not after every try"


# ── the connection banners follow the command's output level ───────────────


_QUIET_SPELLINGS = ["{cmd}.quiet", "{cmd} --quiet", "{cmd}.silent", "{cmd} --silent"]


class TestBannersFollowTheLevel:
    """A connect or disconnect banner is the command's output: a quiet or silent call keeps it off the screen."""

    @pytest.mark.parametrize("spelling", _QUIET_SPELLINGS)
    def test_a_quiet_disconnect_prints_no_banner(self, cli, capsys, spelling):
        """The suffix and the flag hide the banner alike, and the port still closes."""
        # Arrange
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/" + spelling.format(cmd="port.disconnect"))
        out = capsys.readouterr().out

        # Assert
        assert result.success is True, result.error
        assert "Disconnected" not in out, f"{spelling} still printed the banner:\n{out}"
        assert cli.engine.is_connected is False, "the port closed all the same"

    @pytest.mark.parametrize("spelling", _QUIET_SPELLINGS)
    def test_a_quiet_connect_prints_no_banner(self, cli, capsys, spelling):
        """The connect banner hides alike, and the port opens."""
        # Arrange
        cli.repl.dispatch_full("/port.disconnect.silent")
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/" + spelling.format(cmd="port.connect"))
        out = capsys.readouterr().out

        # Assert
        assert result.success is True, result.error
        assert "Connected" not in out, f"{spelling} still printed the banner:\n{out}"
        assert cli.engine.is_connected is True, "the port opened all the same"

    def test_a_plain_call_still_prints_both_banners_after_a_quiet_one(self, cli, capsys):
        """The level is the call's own: after a quiet pair, plain calls print their banners again."""
        # Arrange
        cli.repl.dispatch_full("/port.disconnect.quiet")
        cli.repl.dispatch_full("/port.connect --quiet")
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("/port.disconnect")
        cli.repl.dispatch_full("/port.connect")
        out = capsys.readouterr().out

        # Assert
        assert "Disconnected: DEMO" in out, "a plain disconnect shows its banner"
        assert "Connected: DEMO" in out, "a plain connect shows its banner"

    @pytest.mark.parametrize(
        ("cmd", "banner"),
        [("/port.disconnect", "Disconnected: DEMO"), ("/port.connect", "Connected: DEMO")],
    )
    def test_a_json_call_carries_its_banner_in_the_envelope(self, cli, capsys, cmd, banner):
        """--json answers with one envelope: the banner is in its output_lines and nothing prints beside it."""
        # Arrange
        if cmd == "/port.connect":
            cli.repl.dispatch_full("/port.disconnect.silent")
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full(f"{cmd} --json")
        lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]

        # Assert
        assert len(lines) == 1, f"only the envelope prints: {lines}"
        output_lines = json.loads(lines[0])["output_lines"]
        assert [line.startswith(banner) for line in output_lines] == [True], output_lines

    def test_a_quiet_json_call_has_no_banner_anywhere(self, cli, capsys):
        """--json --quiet: the envelope's output is empty and nothing prints beside it."""
        # Arrange
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("/port.disconnect --json --quiet")
        lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]

        # Assert
        assert len(lines) == 1, f"only the envelope prints: {lines}"
        assert json.loads(lines[0])["output_lines"] == [], "quiet keeps it out of the envelope too"


# ── a failed command captured into a variable ───────────────────────────────


class TestCapture:
    @pytest.mark.rule("failure-reported-once")
    def test_a_failed_capture_answers_with_the_inner_error_once(self, cli, capsys):
        """$(B) <- a refused command fails with its error, printed once, B unset.

        The capture used to blank the error to dodge a double print, so an
        agent saw success false with error "" (review 2026-10-15, S4).
        """
        # Arrange
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("$(B) <- /port.baud_rate fast")
        out = capsys.readouterr().out

        # Assert
        assert (result.success, result.error) == (False, "Invalid baud rate: fast"), (
            "the inner failure is the answer"
        )
        assert out.count("Invalid baud rate: fast") == 1, "printed once, at the capture's exit"
        assert cli.repl.dispatch_full("/var B").success is False, "B was not assigned"

    def test_json_names_the_inner_error(self, cli, capsys):
        """The capture's own --json, before cmd=, carries the inner error in its envelope and prints no line outside it."""
        # Arrange
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("/var.capture --json B cmd=/port.baud_rate fast")
        lines = capsys.readouterr().out.strip().splitlines()

        # Assert
        envelope = json.loads(lines[-1])
        assert (envelope["success"], envelope["error"]) == (False, "Invalid baud rate: fast")
        assert len(lines) == 1, "the envelope is the whole answer"


# ── /port.chip family on the DEMO fleet ─────────────────────────────────────


class TestChip:
    def test_a_named_port_dumps_every_known_field(self, cli, capsys, monkeypatch):
        """/port.chip COM4 prints the device as a header and one labeled row per known field."""
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/port.chip COM4")

        # Assert
        out = capsys.readouterr().out
        assert "Silicon Labs CP2102" in out, "the model row"
        assert "10C4:EA60" in out, "the VID:PID row"
        assert result.value.startswith("COM4"), "the device heads the scriptable dump"

    def test_a_star_dumps_every_port_in_the_fleet(self, cli, capsys, monkeypatch):
        """/port.chip * dumps each port of the roster, blank-line separated."""
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        capsys.readouterr()
        cli.repl.dispatch_full("/port.chip *")
        out = capsys.readouterr().out
        assert all(device in out for device in ("COM3", "COM4", "COM7")), "every roster port"

    def test_a_star_returns_one_chip_record_per_port(self, cli, monkeypatch):
        """/port.chip * returns a list of chip records, and how many as the value."""
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        result = cli.repl.dispatch_full("/port.chip *")
        actual = [record["device"] for record in result.data]
        assert result.value == len(actual), (
            "the value counts the ports, as a list answers its count"
        )
        assert {"COM3", "COM4", "COM7"} <= set(actual), "one record per roster port"

    def test_the_fleet_is_authoritative_for_the_reserved_name(self, cli, capsys, monkeypatch):
        """With a fleet active, bare /port.chip on the DEMO cfg finds no match and fails: a substitute roster never synthesizes."""
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.chip")
        assert "No port matching 'DEMO'" in capsys.readouterr().out
        assert (result.success, result.error) == (False, "No port matching 'DEMO'"), (
            "a port that is not there is a failure, not a page"
        )

    def test_a_field_for_one_port_is_the_bare_value(self, cli, monkeypatch):
        """/port.chip.serial_number COM4 returns just the field, the shape a script captures."""
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        result = cli.repl.dispatch_full("/port.chip.serial_number COM4")
        assert result.value == "0001"

    def test_a_number_field_answers_the_number_and_prints_it_spelled(
        self, cli, capsys, monkeypatch
    ):
        """/port.chip.max_baud_rate COM3 answers 3000000, an int a script can use, and prints up to 3,000,000 baud."""
        # Arrange
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/port.chip.max_baud_rate COM3")

        # Assert
        assert result.value == 3_000_000, "the value is the number"
        assert "up to 3,000,000 baud" in capsys.readouterr().out, "the line is for a person"

    def test_a_field_for_every_port_is_device_prefixed(self, cli, monkeypatch):
        """/port.chip.chip * answers with a device-to-value mapping, '-' kept as the roster has it, and counts the ports."""
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        result = cli.repl.dispatch_full("/port.chip.chip *")
        assert result.data == {
            "COM3": "FTDI FT232R / FT245R",
            "COM4": "Silicon Labs CP2102",
            "COM7": "-",
        }, "a port is looked up, not searched for"
        assert result.value == 3, "the value counts the ports"

    def test_a_field_table_is_titled_by_the_fields_label(self, cli, capsys, monkeypatch):
        """/port.chip.<field> * heads its table with the label the /port.chip page uses, never the raw field name."""
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        capsys.readouterr()
        # Act
        cli.repl.dispatch_full("/port.chip.serial_number *")
        serial_out = capsys.readouterr().out
        cli.repl.dispatch_full("/port.chip.vid_pid *")
        vid_pid_out = capsys.readouterr().out
        # Assert
        assert "SERIAL #" in serial_out, "the serial column is headed SERIAL #"
        assert "Chip Serial #" in serial_out, "and the table titled by the same label"
        assert "VID:PID" in vid_pid_out, "vid_pid reads VID:PID, as on the /port.chip page"
        assert "VID_PID" not in vid_pid_out, "the raw field name never reaches the header"

    def test_the_chip_page_labels_the_serial_number_serial_hash(self, cli, capsys, monkeypatch):
        """/port.chip COM4 labels the serial row "Serial #", the label its field table uses."""
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        capsys.readouterr()
        cli.repl.dispatch_full("/port.chip COM4")
        out = capsys.readouterr().out
        assert "Serial #" in out, "the page row and the table header share one label"

    def test_the_port_list_heads_the_serial_column_like_the_chip_views(
        self, cli, capsys, monkeypatch
    ):
        """/port.list heads the serial-number column SERIAL #, the label of /port.chip and its field tables."""
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        capsys.readouterr()
        cli.repl.dispatch_full("/port.list")
        header = next(line for line in capsys.readouterr().out.splitlines() if "PORT" in line)
        assert "SERIAL #" in header, "the port table uses the shared label"
        assert " SN " not in f" {header} ", "the old abbreviation is gone"

    @pytest.mark.rule("labels-title-case")
    def test_display_labels_are_title_case(self, cli, capsys):
        """Every word of a /port.info label starts upper case (Baud Rate, USB Speed, In Use); symbols and acronyms stay."""
        capsys.readouterr()
        cli.repl.dispatch_full("/port.info")
        labels = [
            line.split(":", 1)[0].strip()
            for line in capsys.readouterr().out.splitlines()
            if ":" in line and line.startswith("  ")
        ]
        assert "Baud Rate" in labels and "In Use" in labels, (
            f"the page's own and chip rows: {labels}"
        )
        lower = [label for label in labels for word in label.split() if word[:1].islower()]
        assert lower == [], f"a display label word starts lower case: {lower}"

    def test_every_chip_field_has_a_label(self):
        """Every /port.chip field has a label, so no page row or field table falls back to the raw name."""
        from termapy.port_control import CHIP_FIELD_LABELS, CHIP_FIELDS

        actual = set(CHIP_FIELD_LABELS)
        expected = set(CHIP_FIELDS)
        assert actual == expected, "one label per field, no strays"

    def test_an_unknown_field_value_reads_n_a(self, cli, capsys, monkeypatch):
        """A field the roster leaves empty prints n/a for a person and answers None, JSON's null."""
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.chip.driver COM3")
        assert result.value is None, "unknown is null, not a word"
        assert "n/a" in capsys.readouterr().out, "the line says n/a"


# ── /port.list ──────────────────────────────────────────────────────────────


class TestPortList:
    """list-one-format, table-fits-the-frontend: /port.list is a table over the port records, fitted to the frontend."""

    @staticmethod
    def _header(cli, capsys, width: int) -> tuple[list[str], CmdResult]:
        """The header words /port.list prints at ``width``, and its result."""
        cli.repl.ctx.io.width = lambda: width
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.list")
        lines = capsys.readouterr().out.splitlines()
        return lines[1].split(), result

    def test_a_wide_frontend_gets_every_filled_column(self, cli, capsys, monkeypatch):
        """At 200 columns the table shows every column the fleet fills, and hides the ones no port has."""
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        header, result = self._header(cli, capsys, 200)
        assert result.value == 3 and len(result.data) == 3, "three ports, counted"
        assert {"PORT", "MFG", "DESCRIPTION", "CHIP", "SPEED", "VID:PID"} <= set(header)
        assert "SERIAL" in header, "the serial-number column, every port has one"
        assert not {"DRIVER", "LOCATION", "IF", "VENDOR"} & set(header), (
            "a column no port fills is hidden"
        )

    def test_a_narrow_frontend_loses_the_expendable_columns_first(self, cli, capsys, monkeypatch):
        """At 60 columns SPEED and CHIP go, in DROP_ORDER; the port, its maker and description stay."""
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        header, _ = self._header(cli, capsys, 60)
        assert header[:3] == ["PORT", "MFG", "DESCRIPTION"], "never dropped"
        assert not {"SPEED", "CHIP"} & set(header), "the most expendable went first"

    def test_the_title_counts_the_ports(self, cli, capsys, monkeypatch):
        """The table's title is Ports - N ports, the one list format."""
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        capsys.readouterr()
        cli.repl.dispatch_full("/port.list")
        assert capsys.readouterr().out.splitlines()[0].strip() == "Ports - 3 ports"

    @pytest.mark.rule("links-are-data")
    def test_the_port_cell_prefills_a_connect(self):
        """A click on a port name puts /port.connect <port> in the input line, never runs it."""
        from termapy.plugins.views import Link
        from termapy.port_format import PORT_TABLE_COLUMNS

        assert PORT_TABLE_COLUMNS[0].link({"device": "COM3"}) == Link(
            "port.connect COM3", run=False
        )

    def test_the_columns_mirror_the_schema(self):
        """One list of column facts: drop ranks follow DROP_ORDER, hide_empty is OPTIONAL_COLUMNS, headers COLUMN_HEADERS."""
        from termapy.port_format import (
            COLUMN_HEADERS,
            DROP_ORDER,
            OPTIONAL_COLUMNS,
            PORT_COLUMNS,
            PORT_TABLE_COLUMNS,
        )

        by_name = dict(zip(PORT_COLUMNS, PORT_TABLE_COLUMNS))
        assert [column.title for column in PORT_TABLE_COLUMNS] == [
            COLUMN_HEADERS[name] for name in PORT_COLUMNS
        ]
        expendable = sorted(
            (name for name in by_name if by_name[name].drop), key=lambda n: -by_name[n].drop
        )
        assert expendable == list(DROP_ORDER), "the highest drop rank is the first to go"
        assert {name for name in by_name if by_name[name].hide_empty} == set(OPTIONAL_COLUMNS)
        assert all(by_name[name].drop == 0 for name in ("port", "manufacturer", "description"))


# ── /port.usb ───────────────────────────────────────────────────────────────


def _ports_in(records: list[dict]) -> int:
    """How many nodes of a record tree carry a serial port."""
    return sum((1 if record["port"] else 0) + _ports_in(record["children"]) for record in records)


class TestUsbTree:
    def test_the_tree_renders_where_a_backend_exists(self, cli, capsys):
        """/port.usb draws the machine's tree on Windows and Linux, counting its serial ports, and fails by name elsewhere."""
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.usb")
        out = capsys.readouterr().out
        if sys.platform == "win32" or sys.platform.startswith("linux"):
            assert result.success is True, result.error
            assert out.strip(), "the drawing printed"
            assert result.value == _ports_in(result.data), (
                "the value counts the ports the tree carries"
            )
        else:
            assert result.success is False
            assert "requires the usb_tree capability" in result.error, "the gate refuses it"

    @pytest.mark.rule("usb-tree-capability")
    def test_without_a_reader_the_gate_refuses_the_tree(self, cli, capsys):
        """Where termapy reads no USB tree the gate refuses /port.usb with the capability's hint, and no tree comes back."""
        # Arrange
        cli.repl.ctx.capabilities = replace(cli.repl.ctx.capabilities, usb_tree=False)

        # Act
        result = cli.repl.dispatch_full("/port.usb")

        # Assert
        assert result.success is False
        expected = refusal_text("port.usb", ["usb_tree"], "/")
        assert result.error == expected, "the gate's one refusal, naming the ability"
        assert result.data is None, "no tree comes back"

    @pytest.mark.skipif(
        not (sys.platform == "win32" or sys.platform.startswith("linux")),
        reason="the USB tree has Windows and Linux backends only",
    )
    def test_a_data_consumer_gets_the_record_tree(self, cli, capsys):
        """/port.usb --json returns the nested records as data; the CLI prints that document, never the drawing."""
        capsys.readouterr()
        result = cli.repl.dispatch_full("/port.usb --json")
        assert isinstance(result.data, list), "the record tree, one entry per root"
        assert isinstance(result.value, int), "the port count, never the drawing"
        document = json.loads(capsys.readouterr().out.strip())
        assert document["data"] == result.data, "the one line printed is the JSON document"
        assert document["output_lines"] == [], "the drawing never rides beside the tree"


# ── /port.reset ─────────────────────────────────────────────────────────────

# The DEMO device's AT+RESET, what a soft reset on the rig prints.
_DEMO_BOOT = ["Resetting...", "[Boot] Bassomatic v77 v1.0", "[Boot] Hardware OK", "[Boot] Ready"]


def _set(cli: CLITerminal, key: str, value: str) -> None:
    """Set a config key for the session, as a person would."""
    result = cli.repl.dispatch_full(f"/cfg {key} {value}")
    assert result.success, result.error


class TestReset:
    def test_bare_reset_with_nothing_set_says_so(self, cli, capsys):
        """A bare /port.reset on a config with no reset keys and no profile says so, and its value is 0."""
        capsys.readouterr()

        result = cli.repl.dispatch_full("/port.reset")

        assert result.success, result.error
        expected = {"reset_soft": "", "reset_hard": "", "startup_banner": ""}
        assert (result.value, result.data) == (0, expected)
        out = capsys.readouterr().out
        assert "(not set)" in out, "each unset key says so"
        assert "(no profile)" in out, "no banner because no profile"

    def test_bare_reset_shows_the_commands_of_a_run_file(self, cli, capsys):
        """A key that runs a .run file shows the file's commands under it; comments and blank lines are left out."""
        # Arrange
        run_folder = cli.repl.ctx.fs.folder("run")
        run_folder.mkdir(parents=True, exist_ok=True)
        (run_folder / "hard-reset.run").write_text(
            "# Hard Reset\n\n/port.dtr off\n/port.rts on ~200ms off\n", encoding="utf-8"
        )
        _set(cli, "reset_hard", "/run hard-reset")
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/port.reset")

        # Assert
        assert result.data["reset_hard"] == "/run hard-reset"
        assert result.value == 1, "one reset is set"
        lines = [line.rstrip() for line in capsys.readouterr().out.splitlines()]
        start = lines.index("  Hard  : /run hard-reset")
        expected = ["            /port.dtr off", "            /port.rts on ~200ms off"]
        assert lines[start + 1 : start + 3] == expected, (
            "the file's commands follow under the value, without its title comment"
        )

    def test_a_reset_with_no_key_names_the_key(self, cli):
        """/port.reset.hard with reset_hard unset fails and names the key to set; nothing is sent."""
        result = cli.repl.dispatch_full("/port.reset.hard")

        assert not result.success, "no hard reset is configured"
        assert result.error == "No hard reset in this config: set reset_hard."

    def test_a_soft_reset_answers_with_the_boot_lines(self, cli):
        """reset_soft goes to the device; the answer is what it printed, the same on a second reset."""
        # Arrange
        _set(cli, "reset_soft", "AT+RESET")

        # Act
        results = [cli.repl.dispatch_full("/port.reset.soft quiet=200ms") for _ in range(2)]

        # Assert
        for result in results:
            assert result.success, result.error
            data = result.data
            actual = (result.value, data["lines"], data["ready"], data["port_dropped"])
            assert actual == (4, _DEMO_BOOT, False, False), "every boot line, no banner to match"
            assert (data["reset"], data["command"]) == ("soft", "AT+RESET")

    def test_the_profile_banner_ends_the_reset(self, cli, tmp_path):
        """With a profile's startup_banner, the reset ends at the matching line, kept as the last."""
        # Arrange
        profile = tmp_path / "boot.profile.json"
        profile.write_text(
            json.dumps(
                {
                    "profile_version": 2,
                    "profile_revision": "1.0.0",
                    "device": {"name": "Demo", "startup_banner": "Hardware OK"},
                    "commands": {},
                }
            ),
            encoding="utf-8",
        )
        loaded = cli.repl.dispatch_full(f"/profile.load {profile}")
        assert loaded.success, loaded.error
        _set(cli, "reset_soft", "AT+RESET")

        # Act
        result = cli.repl.dispatch_full("/port.reset.soft")

        # Assert
        assert result.success, result.error
        actual = (result.data["lines"], result.data["ready"])
        assert actual == (_DEMO_BOOT[:3], True), "the ready line ends the transcript"

    def test_the_shipped_demo_resets_hard_through_its_script(self, tmp_path):
        """The DEMO as shipped: reset_hard runs its script, the chip boots and the banner ends it, twice."""
        # Arrange
        path = setup_demo_config(tmp_path)
        host = CLITerminal(load_config(str(path)), str(path), no_color=True, term_width=120)
        host.repl.global_root = tmp_path  # keep the checkout's own plugins out
        host._fire_app_start()
        assert host._connect() is True, "the DEMO port opens"
        loaded = host.repl.dispatch_full("/profile.load demo.profile.json")
        assert loaded.success, loaded.error
        expected = ["[ROM] Chip reset (RTS)", *_DEMO_BOOT[1:]]
        try:
            for _ in range(2):
                # Act
                result = host.repl.dispatch_full("/port.reset.hard")

                # Assert
                assert result.success, result.error
                data = result.data
                assert data["command"] == "/run demo-hard-reset"
                assert (data["lines"], data["ready"], data["port_dropped"]) == (
                    expected,
                    True,
                    False,
                ), "a chip reset, ended by the profile's banner"
        finally:
            host._disconnect()

    def test_after_a_reset_the_on_connect_setup_is_back(self, cli):
        """A device that kept its port gets the config's on-connect commands again: the LED a reset turned off is on."""
        # Arrange
        _set(cli, "on_connect_cmd", "AT+LED on")
        _set(cli, "reset_soft", "AT+RESET")
        cli.repl.dispatch_full("AT+LED on")

        # Act
        result = cli.repl.dispatch_full("/port.reset.soft quiet=200ms")

        # Assert
        assert result.success, result.error
        assert _demo_port(cli)._led_state, (
            "AT+RESET turned the LED off; on_connect_cmd turned it on"
        )

    def test_a_reset_reruns_on_connect_cmd_alone(self, cli, capsys):
        """After a reset, only on_connect_cmd runs again: not the frontend's own key, not the profile load."""
        # Arrange
        import termapy

        shipped = Path(termapy.__file__).parent / "builtins" / "demo" / "demo.profile.json"
        shutil.copy(shipped, Path(cli.config_path).parent / "demo.profile.json")
        _set(cli, "profile_path", "demo.profile.json")
        loaded = cli.repl.dispatch_full("/profile.load demo.profile.json")
        assert loaded.success, loaded.error
        _set(cli, "on_connect_cmd", "AT+LED on")
        _set(cli, "cli_on_connect_cmd", "AT+LED off")
        _set(cli, "reset_soft", "AT+RESET")
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/port.reset.soft")

        # Assert
        assert result.success, result.error
        assert result.data["ready"], "the demo profile's banner ended the reset"
        assert _demo_port(cli)._led_state, (
            "on_connect_cmd turned the LED back on, and cli_on_connect_cmd (off) did not run"
        )
        assert "Loaded" not in capsys.readouterr().out, "the profile is not loaded again"

    def test_a_reconnect_inside_a_reset_runs_no_connect_commands(self, cli):
        """A port a reset reopens runs none of the connect commands; a connect outside a reset runs them."""
        # Arrange
        _set(cli, "on_connect_cmd", "AT+LED on")
        cli.repl.dispatch_full("/port.disconnect")
        assert cli._connect(), "a plain reconnect"
        assert _demo_port(cli)._led_state, "a connect outside a reset runs on_connect_cmd"
        cli.repl.dispatch_full("/port.disconnect")

        # Act
        with cli.repl.ctx.internal.reset_running("hard"):
            connected = cli._connect()

        # Assert
        assert connected, "the reset's reopen"
        assert not _demo_port(cli)._led_state, "the reset runs on_connect_cmd itself, once"

    def test_a_drop_inside_a_reset_is_part_of_it(self, cli, capsys):
        """The reader losing the port during a reset prints the reset's note on stdout, not a serial error."""
        # Arrange
        capsys.readouterr()

        # Act
        with cli.repl.ctx.internal.reset_running("hard"):
            cli._on_reader_error("ClearCommError failed")
            cli.engine.disconnect()
            cli._on_reader_disconnect()

        # Assert
        captured = capsys.readouterr()
        assert captured.err == "", "no Serial error, no Serial disconnected"
        assert "Reset hard: port dropped, reopening..." in captured.out

    def test_a_termapy_command_key_runs_as_a_command(self, cli):
        """A key with the prefix runs that command rather than sending text: /port.dtr off drops DTR."""
        # Arrange
        _set(cli, "reset_hard", "/port.dtr off")
        assert _demo_port(cli).dtr, "the rig opens with DTR on"

        # Act
        result = cli.repl.dispatch_full("/port.reset.hard timeout=200ms")

        # Assert
        assert result.success, result.error
        assert not _demo_port(cli).dtr, "the command ran"
        assert result.data["lines"] == [], "the line command prints nothing to the device's output"
