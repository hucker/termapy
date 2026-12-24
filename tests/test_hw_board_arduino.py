"""The Arduino boards' own commands against the attached boards, after making sure they run the shipped firmware.

Each test is parametrized over the Arduino boards termapy ships.  The board is
found by the VID:PID in its ``BOARDS`` row, and its ``id`` must be its USB
serial number without the colons: that is termapy's Arduino firmware for that
board, and nothing else is ever uploaded to.  Before any test, the board's
``build`` is compared with the id termapy computes from the files it ships.
When they differ, the shipped firmware is copied to a temporary folder and
built and uploaded with the board's own install line (``arduino-cli``); the
board must then answer the shipped id, or every test of it fails.

Uploading replaces the firmware on a bench board: that is the suite's job.  A
board not attached, or running anything but termapy's Arduino firmware, skips;
``--require-hw-board`` turns a skip into a failure.  Gated: needs
``--run-hw-board``, never runs on GitHub, holds each port on one xdist worker.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, NoReturn

import pytest

from termapy.boards import BOARDS, build_id, copy_firmware, profile_source
from termapy.cli import CLITerminal
from termapy.defaults import default_cfg
from termapy.port_control import _gather_all_chip_facts

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    import serial

    from termapy.boards import Board

# One process may hold a given port (see test_hw_loopback.py for why).
pytestmark = [
    pytest.mark.slow,
    pytest.mark.hw_board,
    pytest.mark.xdist_group("hw_board"),
]

BAUD = 115200
# How long the board may stay quiet once a reply has ended its line.
QUIET_S = 0.25
# A board takes a few seconds to come back on USB after an upload.
BACK_AFTER_UPLOAD_S = 30.0
# The timeout guards a hung arduino-cli; a cold ESP32 build takes minutes.
UPLOAD_TIMEOUT_S = 900

_ARDUINO_BOARDS = [board for board in BOARDS if board.runtime.name == "Arduino"]


def _rig_unusable(config: pytest.Config, reason: str) -> NoReturn:
    """Skip, or fail when the run demanded a board with ``--require-hw-board``."""
    if config.getoption("--require-hw-board"):
        pytest.fail(f"{reason} -- --require-hw-board demands the attached board", pytrace=False)
    pytest.skip(reason)


def _attached(board: Board) -> tuple[str, str] | None:
    """The ``(device, serial)`` of ``board`` among the enumerated ports, or None."""
    for facts in _gather_all_chip_facts(fast=True):
        if facts.device and facts.vid_pid in board.usb:
            return facts.device, facts.serial_number or ""
    return None


def _open(device: str) -> serial.Serial:
    """The board's port, opened as termapy opens it, in text framing."""
    import serial

    import termapy  # noqa: F401 -- registers the vendored pyserial

    port = serial.Serial(device, BAUD, timeout=QUIET_S)
    _exchange(port, "json off")
    return port


def _exchange(port: serial.Serial, line: str, deadline_s: float = 5.0) -> str:
    """Send one line; return all the board answers, up to a quiet pause after a whole line."""
    port.reset_input_buffer()
    port.write(line.encode("ascii") + b"\r")
    data = b""
    end = time.monotonic() + deadline_s
    while time.monotonic() < end:
        chunk = port.read(port.in_waiting or 1)
        if chunk:
            data += chunk
        elif data.endswith(b"\n"):
            break
    return data.decode("ascii", errors="replace")


def _value(port: serial.Serial, line: str) -> str:
    """A one-line text reply, without its line ending."""
    return _exchange(port, line).strip()


def _upload(board: Board, device: str, folder: Path, cli: str) -> str:
    """Build and upload the shipped firmware with the board's install line; its output."""
    copy_firmware(board, folder)
    words = board.install.split()
    assert words[0] == "arduino-cli", f"{board.name}: the install line runs arduino-cli"
    argv = [cli] + [
        device if word == "{port}" else str(folder) if word == "{folder}" else word
        for word in words[1:]
    ]
    result = subprocess.run(
        argv, capture_output=True, text=True, check=False, timeout=UPLOAD_TIMEOUT_S
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, f"{board.name}: the upload failed:\n{output}"
    return output


def _back(board: Board, expected_id: str) -> str:
    """The board's device once it answers its id again after an upload."""
    import serial

    end = time.monotonic() + BACK_AFTER_UPLOAD_S
    while time.monotonic() < end:
        found = _attached(board)
        if found is not None:
            try:
                port = _open(found[0])
            except (OSError, serial.SerialException):
                port = None
            if port is not None:
                with port:
                    if _value(port, "id") == expected_id:
                        return found[0]
        time.sleep(1.0)
    pytest.fail(
        f"{board.name} did not answer its id within {BACK_AFTER_UPLOAD_S:.0f} s of the upload"
    )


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
    import serial

    board: Board = request.param
    found = _attached(board)
    if found is None:
        _rig_unusable(pytestconfig, f"no {board.name} board attached (VID:PID {board.usb})")
    device, port_serial = found
    expected_id = port_serial.replace(":", "")
    try:
        port = _open(device)
    except (OSError, serial.SerialException) as e:
        _rig_unusable(pytestconfig, f"{device} ({board.name}) would not open: {e}")
    with port:
        board_id = _value(port, "id")
        running = _value(port, "build")
    if not expected_id or board_id != expected_id:
        _rig_unusable(
            pytestconfig,
            f"{device} ({board.name}) answered 'id' with {board_id!r}, not its USB serial "
            f"{port_serial!r} -- not termapy's Arduino firmware, so nothing is uploaded",
        )
    shipped = build_id(board)
    if running != shipped:
        cli = shutil.which("arduino-cli")
        if cli is None:
            _rig_unusable(
                pytestconfig,
                f"{board.name} runs build {running!r}, termapy ships {shipped}, "
                "and arduino-cli is not on PATH to upload it",
            )
        _upload(board, device, tmp_path_factory.mktemp(board.name) / "firmware", cli)
        device = _back(board, expected_id)
        with _open(device) as port:
            running = _value(port, "build")
        assert running == shipped, (
            f"after the upload {board.name} answers build {running!r}, termapy ships {shipped}"
        )
    return FreshBoard(board, device, expected_id)


@pytest.fixture
def link(fresh_board: FreshBoard) -> Iterator[tuple[FreshBoard, serial.Serial]]:
    """The fresh board's port in text framing, left in text framing afterwards."""
    port = _open(fresh_board.device)
    with port:
        yield fresh_board, port
        _exchange(port, "json off")


def _shipped_profile(board: Board) -> dict:
    """The profile termapy ships for ``board``."""
    return json.loads(profile_source(board).read_text(encoding="utf-8"))


class TestBuild:
    """The board runs the firmware termapy ships, and says so in either framing."""

    @pytest.mark.rule("BOARD-FRESH")
    @pytest.mark.rule("hw-board-never-on-github")
    def test_the_board_runs_the_build_termapy_ships(self, link) -> None:
        """build answers the id termapy computes from the files it ships."""
        fresh, port = link
        assert _value(port, "build") == build_id(fresh.board)

    @pytest.mark.rule("BOARD-BUILD")
    def test_a_json_request_for_build_gets_the_id_and_the_request_s_id(self, link) -> None:
        """A JSON-RPC request for build answers the id as its result, jsonrpc and id mirrored."""
        fresh, port = link
        reply = _exchange(port, '{"jsonrpc":"2.0","method":"build","id":4}')
        assert json.loads(reply) == {"jsonrpc": "2.0", "result": build_id(fresh.board), "id": 4}


class TestCommands:
    """The sketch's own commands, over the real link."""

    def test_id_is_the_usb_serial_without_its_colons(self, link) -> None:
        """id answers the board's unique id, which USB also gives as its serial number."""
        fresh, port = link
        assert _value(port, "id") == fresh.board_id

    def test_led_echoes_the_state_it_set(self, link) -> None:
        """led on then led off each answer the state now in force."""
        _fresh, port = link
        actual = (_value(port, "led on"), _value(port, "led off"))
        assert actual == ("on", "off"), "led answers its new state"

    def test_led_rgb_reads_back_and_a_bad_level_changes_nothing(self, link) -> None:
        """led_rgb sets the three levels, bare led_rgb reads them, and an out-of-range level is refused."""
        fresh, port = link
        if "led_rgb" not in _shipped_profile(fresh.board)["commands"]:
            pytest.skip(f"the {fresh.board.name} has no RGB LED")

        # Act
        set_reply = json.loads(_exchange(port, '{"cmd":"led_rgb","args":"1 2 3","id":1}'))
        refused = json.loads(_exchange(port, '{"cmd":"led_rgb","args":"1 2 300","id":2}'))
        after = json.loads(_exchange(port, '{"cmd":"led_rgb","id":3}'))
        _exchange(port, "led off")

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
        celsius = float(_value(port, "temp"))
        assert 0.0 < celsius < 85.0, f"temp {celsius} C is outside the chip's rated range"

    def test_mem_info_reports_the_memory_facts(self, link) -> None:
        """MEM.INFO answers its JSON line of memory facts, then OK."""
        _fresh, port = link

        lines = _exchange(port, "MEM.INFO").splitlines()

        facts = json.loads(lines[0])
        assert lines[1:] == ["OK"], "the native reply ends with OK"
        assert (facts["address_bits"], facts["endian"]) == (32, "le"), "a 32-bit little-endian core"
        assert facts["max_block"] >= 16, "a block of 16 bytes can be read"
        assert facts["regions"], "the memory MEM may touch is listed"

    def test_mem_r_reads_a_row_of_data_ram(self, link) -> None:
        """MEM.R of 16 bytes at the start of writable RAM answers one row at that address, then OK."""
        # Arrange
        _fresh, port = link
        info = json.loads(_exchange(port, "MEM.INFO").splitlines()[0])
        start = int(next(region["start"] for region in info["regions"] if region["w"]), 16)

        # Act
        lines = _exchange(port, f"MEM.R {start:08X} 16").splitlines()

        # Assert
        address, _colon, data = lines[0].partition(":")
        assert int(address, 16) == start, "the row starts at the address asked for"
        assert len(data.split()) == 16, "sixteen bytes in one row"
        assert lines[1:] == ["OK"], "then OK"

    def test_reset_soft_answers_and_brings_the_ready_line(self, link) -> None:
        """reset soft restarts the monitor, which prints its ready line with the board's name."""
        fresh, port = link

        lines = _exchange(port, "reset soft").splitlines()

        assert lines[-1] == f"termapy monitor ready: {fresh.board.title}"


class TestJson:
    """The JSON framing on the real link: a request switches to it, json off leaves it."""

    def test_a_request_switches_to_json_and_json_off_returns_to_text(self, link) -> None:
        """A JSON-RPC request is answered in JSON with its id; later lines stay JSON until json off."""
        fresh, port = link

        request = json.loads(_exchange(port, '{"jsonrpc":"2.0","method":"id","id":7}'))
        plain = json.loads(_exchange(port, "led off"))
        off = _value(port, "json off")
        text = _value(port, "led off")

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

        profile = json.loads(_exchange(port, "profile"))
        names = {line.split()[0] for line in _exchange(port, "help").splitlines()}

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
