"""The Arduino boards' own commands against the attached boards, after making sure they run the shipped firmware.

Each test is parametrized over the Arduino boards termapy ships.  Before any
test, the shared rig (``hw_board_rig.py``) finds the board, checks it runs
termapy's Arduino firmware, and compares its ``build`` with the id termapy
computes from the files it ships.  When they differ, the rig builds and
uploads the shipped firmware with the board's own install line
(``arduino-cli``); the board must then answer the shipped id, or every test of
it fails.

Uploading replaces the firmware on a bench board: that is the suite's job.  A
board not attached, or running anything but termapy's Arduino firmware, skips;
``--require-hw-board`` turns a skip into a failure.  Gated: needs
``--run-hw-board``, never runs on GitHub, holds each port on one xdist worker.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from hw_board_rig import (
    exchange,
    fresh,
    info_build,
    info_keys,
    open_port,
    shipped_build,
    shipped_facts,
    value,
)

from termapy.boards import BOARDS, profile_source
from termapy.cli import CLITerminal
from termapy.defaults import default_cfg

if TYPE_CHECKING:
    from collections.abc import Iterator

    import serial

    from termapy.boards import Board

# One process may hold a given port (see test_hw_loopback.py for why).
pytestmark = [
    pytest.mark.slow,
    pytest.mark.hw_board,
    pytest.mark.xdist_group("hw_board"),
]

_ARDUINO_BOARDS = [board for board in BOARDS if board.runtime.name == "Arduino"]


@dataclass(frozen=True)
class FreshBoard:
    """An attached Arduino board known to run the shipped firmware."""

    board: Board
    device: str
    board_id: str


@pytest.fixture(
    scope="module", params=_ARDUINO_BOARDS, ids=[board.name for board in _ARDUINO_BOARDS]
)
def fresh_board(request, pytestconfig: pytest.Config, tmp_path_factory) -> FreshBoard:
    """The parametrized board, its firmware uploaded first when its build is not the shipped one."""
    board: Board = request.param
    folder = tmp_path_factory.mktemp(board.name) / "firmware"
    device, port_serial = fresh(board, pytestconfig, folder)
    return FreshBoard(board, device, port_serial.replace(":", ""))


@pytest.fixture
def link(fresh_board: FreshBoard) -> Iterator[tuple[FreshBoard, serial.Serial]]:
    """The fresh board's port in text framing, left in text framing afterwards."""
    port = open_port(fresh_board.device)
    with port:
        yield fresh_board, port
        exchange(port, "json off")


def _shipped_profile(board: Board) -> dict:
    """The profile termapy ships for ``board``."""
    return json.loads(profile_source(board).read_text(encoding="utf-8"))


class TestBuild:
    """The board runs the firmware termapy ships, and says so in either framing."""

    @pytest.mark.rule("BOARD-FRESH")
    @pytest.mark.rule("hw-board-never-on-github")
    def test_the_board_runs_the_build_termapy_ships(self, link) -> None:
        """build answers, on one text line, the id termapy computes from the files it ships, then the profile's rev and date."""
        fresh, port = link
        assert value(port, "build") == shipped_build(fresh.board)

    @pytest.mark.rule("BOARD-BUILD")
    def test_a_json_request_for_build_gets_the_id_rev_and_date_and_the_request_s_id(
        self, link
    ) -> None:
        """A JSON-RPC request for build answers an object of id, rev and date, jsonrpc and id mirrored."""
        fresh, port = link
        reply = exchange(port, '{"jsonrpc":"2.0","method":"build","id":4}')
        assert json.loads(reply) == {
            "jsonrpc": "2.0",
            "result": shipped_facts(fresh.board),
            "id": 4,
        }


class TestCommands:
    """The sketch's own commands, over the real link."""

    def test_id_is_the_usb_serial_without_its_colons(self, link) -> None:
        """id answers the board's unique id, which USB also gives as its serial number."""
        fresh, port = link
        assert value(port, "id") == fresh.board_id

    def test_led_echoes_the_state_it_set(self, link) -> None:
        """led on then led off each answer the state now in force."""
        _fresh, port = link
        actual = (value(port, "led on"), value(port, "led off"))
        assert actual == ("on", "off"), "led answers its new state"

    def test_led_rgb_reads_back_and_a_bad_level_changes_nothing(self, link) -> None:
        """led_rgb sets the three levels, bare led_rgb reads them, and an out-of-range level is refused."""
        fresh, port = link
        if "led_rgb" not in _shipped_profile(fresh.board)["commands"]:
            pytest.skip(f"the {fresh.board.name} has no RGB LED")

        # Act
        set_reply = json.loads(exchange(port, '{"cmd":"led_rgb","args":"1 2 3","id":1}'))
        refused = json.loads(exchange(port, '{"cmd":"led_rgb","args":"1 2 300","id":2}'))
        after = json.loads(exchange(port, '{"cmd":"led_rgb","id":3}'))
        exchange(port, "led off")

        # Assert
        assert set_reply == {"result": [1, 2, 3], "id": 1}, "the levels it set"
        assert "error" in refused, "300 is past 255"
        assert after == {"result": [1, 2, 3], "id": 3}, "a refused level changes nothing"

    def test_temp_is_a_plausible_reading(self, link) -> None:
        """temp answers a number inside the chip's rated range.

        The on-chip sensor reads a few degrees above the room.  0 to 85 C is
        both chips' rated range above freezing, so a broken sensor, which reads
        far outside it, fails.
        """
        _fresh, port = link
        celsius = float(value(port, "temp"))
        assert 0.0 < celsius < 85.0, f"temp {celsius} C is outside the chip's rated range"

    def test_mem_info_reports_the_memory_facts(self, link) -> None:
        """MEM.INFO answers its JSON line of memory facts, then OK."""
        _fresh, port = link

        lines = exchange(port, "MEM.INFO").splitlines()

        facts = json.loads(lines[0])
        assert lines[1:] == ["OK"], "the native reply ends with OK"
        assert (facts["address_bits"], facts["endian"]) == (32, "le"), "a 32-bit little-endian core"
        assert facts["max_block"] >= 16, "a block of 16 bytes can be read"
        assert facts["regions"], "the memory MEM may touch is listed"

    def test_mem_r_reads_a_row_of_data_ram(self, link) -> None:
        """MEM.R of 16 bytes at the start of writable RAM answers one row at that address, then OK."""
        # Arrange
        _fresh, port = link
        info = json.loads(exchange(port, "MEM.INFO").splitlines()[0])
        start = int(next(region["start"] for region in info["regions"] if region["w"]), 16)

        # Act
        lines = exchange(port, f"MEM.R {start:08X} 16").splitlines()

        # Assert
        address, _colon, data = lines[0].partition(":")
        assert int(address, 16) == start, "the row starts at the address asked for"
        assert len(data.split()) == 16, "sixteen bytes in one row"
        assert lines[1:] == ["OK"], "then OK"

    @pytest.mark.rule("BOARD-BUILD")
    def test_reset_soft_answers_and_brings_the_ready_line(self, link) -> None:
        """reset soft restarts the monitor, whose ready line names the board, then the shipped rev and date."""
        fresh, port = link
        facts = shipped_facts(fresh.board)

        lines = exchange(port, "reset soft").splitlines()

        expected = (
            f"termapy monitor ready: {fresh.board.title}, rev {facts['rev']} of {facts['date']}"
        )
        assert lines[-1] == expected


class TestInfo:
    """info says what the board is and runs, and its build facts are the ones build answers."""

    @pytest.mark.rule("BOARD-INFO")
    def test_info_answers_the_starter_s_keys_then_the_build_it_runs(self, link) -> None:
        """In JSON, info is one object: the starter's keys in order, its own id and row, then the shipped build."""
        # Arrange
        fresh, port = link

        # Act
        reply = json.loads(exchange(port, '{"jsonrpc":"2.0","method":"info","id":5}'))
        facts = reply["result"]

        # Assert
        assert list(facts) == info_keys(fresh.board)
        assert (facts["id"], facts["firmware"]) == (fresh.board_id, fresh.board.name)
        assert info_build(facts) == shipped_facts(fresh.board), "info's build is build's"
        assert isinstance(facts["cpu_mhz"], int), "cpu_mhz is a JSON number"

    def test_info_with_a_key_answers_that_value_alone(self, link) -> None:
        """info firmware answers the starter's row name on one text line."""
        fresh, port = link
        assert value(port, "info firmware") == fresh.board.name


class TestJson:
    """The JSON framing on the real link: a request switches to it, json off leaves it."""

    def test_a_request_switches_to_json_and_json_off_returns_to_text(self, link) -> None:
        """A JSON-RPC request is answered in JSON with its id; later lines stay JSON until json off."""
        fresh, port = link

        request = json.loads(exchange(port, '{"jsonrpc":"2.0","method":"id","id":7}'))
        plain = json.loads(exchange(port, "led off"))
        off = value(port, "json off")
        text = value(port, "led off")

        assert request == {"jsonrpc": "2.0", "result": fresh.board_id, "id": 7}
        assert plain == {"result": "off"}, "a plain line after it is answered in JSON, no id"
        assert (off, text) == ("off", "off"), "json off answers in text, and text stays"


class TestProfile:
    """The board's own profile is the one termapy ships, and termapy loads it."""

    @pytest.mark.rule("BOARD-PROFILE")
    def test_profile_is_the_shipped_profile_and_help_lists_its_commands(self, link) -> None:
        """profile answers the shipped profile, and help lists exactly the commands it describes."""
        fresh, port = link
        expected = _shipped_profile(fresh.board)

        profile = json.loads(exchange(port, "profile"))
        names = {line.split()[0] for line in exchange(port, "help").splitlines()}

        assert profile == expected, "the profile termapy ships"
        assert names == set(expected["commands"]), "help and the profile name the same commands"

    @pytest.mark.rule("BOARD-PROFILE")
    def test_profile_load_takes_it_from_the_board(self, fresh_board: FreshBoard, tmp_path) -> None:
        """/profile.load cmd=profile in a CLI session installs the board's profile."""
        # Arrange
        expected = _shipped_profile(fresh_board.board)
        cfg = default_cfg()
        cfg["serial"]["port"] = fresh_board.device
        config_path = tmp_path / "board" / "board.cfg"
        config_path.parent.mkdir()
        config_path.write_text(json.dumps(cfg), encoding="utf-8")
        terminal = CLITerminal(cfg, str(config_path), no_color=True, term_width=120)
        terminal.repl.global_root = tmp_path
        assert terminal._connect() is True, "the board's port opens"

        # Act -- read before disconnecting, which clears the session's profile
        try:
            result = terminal.repl.dispatch_full("/profile.load cmd=profile")
            active = terminal.repl.ctx.ns("active_profile")
            revision = active.get("profile_revision")
            commands = set(active.get("commands", {}))
        finally:
            terminal._disconnect()

        # Assert
        assert result.success, result.error
        assert revision == expected["profile_revision"]
        assert commands == set(expected["commands"]), "the board's commands"
