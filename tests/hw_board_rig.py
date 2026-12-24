"""The bench rig both board suites share: find a board, and put the shipped device code on it when its build is older.

A board is found by the VID:PID in its ``BOARDS`` row.  It runs termapy's
device code when its ``id`` begins its USB serial number, colons left out: the
whole serial on the Pico and the Arduino ESP32-S3, a prefix on the MicroPython
ESP32-S3.  Only such a board is ever installed to, so the rig never changes
what runtime a board runs.  When its ``build`` differs from what the
firmware termapy ships answers (``shipped_build``: the id termapy computes from
the files, then the profile's revision and date), the rig copies them to a
folder and runs the board's own install line: ``arduino-cli`` builds and
uploads a sketch, ``mpremote`` copies a MicroPython board's files and resets
it.  The board must then answer the shipped build.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from typing import TYPE_CHECKING, NoReturn

import pytest

from termapy.boards import build_id, copy_firmware, profile_source
from termapy.port_control import _gather_all_chip_facts

if TYPE_CHECKING:
    from pathlib import Path

    import serial

    from termapy.boards import Board

BAUD = 115200
# How long a board may stay quiet once a reply has ended its line.
QUIET_S = 0.25
# A board takes a few seconds to come back on USB after an install resets it.
BACK_AFTER_INSTALL_S = 30.0
# The timeout guards a hung install; a cold ESP32 build takes minutes.
INSTALL_TIMEOUT_S = 900

# The keys every starter gives info, in this order; a runtime with no SDK
# underneath it (MicroPython) leaves out the two sdk keys.
INFO_KEYS = (
    "board",
    "chip",
    "id",
    "cpu_mhz",
    "language",
    "runtime",
    "runtime_version",
    "sdk",
    "sdk_version",
    "firmware",
)
# The keys the monitor adds after the starter's, from the build file.
BUILD_FACT_KEYS = ("firmware_version", "firmware_date", "build")


def rig_unusable(config: pytest.Config, reason: str) -> NoReturn:
    """Skip, or fail when the run demanded a board with ``--require-hw-board``."""
    if config.getoption("--require-hw-board"):
        pytest.fail(f"{reason} -- --require-hw-board demands the attached board", pytrace=False)
    pytest.skip(reason)


def attached(board: Board) -> tuple[str, str] | None:
    """The ``(device, serial)`` of ``board`` among the enumerated ports, or None."""
    for facts in _gather_all_chip_facts(fast=True):
        if facts.device and facts.vid_pid in board.usb:
            return facts.device, facts.serial_number or ""
    return None


def open_port(device: str) -> serial.Serial:
    """The board's port, opened as termapy opens it, in text framing."""
    import serial

    import termapy  # noqa: F401 -- registers the vendored pyserial

    port = serial.Serial(device, BAUD, timeout=QUIET_S)
    exchange(port, "json off")
    return port


def exchange(port: serial.Serial, line: str, deadline_s: float = 5.0) -> str:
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


def value(port: serial.Serial, line: str) -> str:
    """A one-line text reply, without its line ending."""
    return exchange(port, line).strip()


def _install_argv(board: Board, tool: str, device: str, files: list[Path]) -> list[str]:
    """The board's install line as words, its placeholders filled; no shell parses a path."""
    argv = [tool]
    for word in board.install.split()[1:]:
        if word == "{port}":
            argv.append(device)
        elif word == "{folder}":
            argv.append(str(files[0].parent))
        elif word == "{files}":
            argv.extend(str(path) for path in files)
        else:
            argv.append(word)
    return argv


def _back(board: Board, board_id: str) -> str:
    """The board's device once it answers its id again after an install."""
    import serial

    end = time.monotonic() + BACK_AFTER_INSTALL_S
    while time.monotonic() < end:
        found = attached(board)
        if found is not None:
            try:
                port = open_port(found[0])
            except (OSError, serial.SerialException):
                port = None
            if port is not None:
                with port:
                    if value(port, "id") == board_id:
                        return found[0]
        time.sleep(1.0)
    pytest.fail(
        f"{board.name} did not answer its id within {BACK_AFTER_INSTALL_S:.0f} s of the install"
    )


def shipped_facts(board: Board) -> dict[str, str]:
    """What the firmware termapy ships for ``board`` answers to ``build`` in JSON: its id, rev and date."""
    profile = json.loads(profile_source(board).read_text(encoding="utf-8"))
    return {
        "id": build_id(board),
        "rev": profile["profile_revision"],
        "date": profile["profile_date"],
    }


def info_keys(board: Board) -> list[str]:
    """The keys ``board`` answers to ``info``, in order: its starter's, then the monitor's three."""
    own = [key for key in INFO_KEYS if board.runtime.name == "Arduino" or "sdk" not in key]
    return [*own, *BUILD_FACT_KEYS]


def info_build(facts: dict) -> dict[str, str]:
    """The build facts of an ``info`` answer, named as ``build`` answers them."""
    return {
        "id": facts["build"],
        "rev": facts["firmware_version"],
        "date": facts["firmware_date"],
    }


def shipped_build(board: Board) -> str:
    """What the firmware termapy ships for ``board`` answers to ``build`` in text: ``<id> rev <rev> <date>``."""
    facts = shipped_facts(board)
    return f"{facts['id']} rev {facts['rev']} {facts['date']}"


def fresh(board: Board, config: pytest.Config, folder: Path) -> tuple[str, str]:
    """The ``(device, serial)`` of ``board`` once it runs the shipped build, installed first when older.

    Skips, or fails under ``--require-hw-board``, when the board is not
    attached, does not open, does not run termapy's device code, or needs an
    install whose tool is not on PATH.  Fails when the board still answers
    another build after the install.

    Args:
        board: The ``BOARDS`` row.
        config: The run's config, for ``--require-hw-board``.
        folder: An empty folder for the shipped files an install copies.
    """
    import serial

    found = attached(board)
    if found is None:
        rig_unusable(config, f"no {board.name} board attached (VID:PID {board.usb})")
    device, port_serial = found
    try:
        port = open_port(device)
    except (OSError, serial.SerialException) as e:
        rig_unusable(config, f"{device} ({board.name}) would not open: {e}")
    with port:
        board_id = value(port, "id")
        running = value(port, "build")
    if not (board_id and port_serial.replace(":", "").startswith(board_id)):
        rig_unusable(
            config,
            f"{device} ({board.name}) answered 'id' with {board_id!r}, which does not begin its "
            f"USB serial {port_serial!r} -- not termapy's device code, so nothing is installed",
        )
    shipped = shipped_build(board)
    if running == shipped:
        return device, port_serial
    tool_name = board.install.split()[0]
    tool = shutil.which(tool_name)
    if tool is None:
        rig_unusable(
            config,
            f"{board.name} runs build {running!r}, termapy ships {shipped}, "
            f"and {tool_name} is not on PATH to install it",
        )
    files = copy_firmware(board, folder)
    result = subprocess.run(
        _install_argv(board, tool, device, files),
        capture_output=True,
        text=True,
        check=False,
        timeout=INSTALL_TIMEOUT_S,
    )
    assert result.returncode == 0, (
        f"{board.name}: the install failed:\n{result.stdout + result.stderr}"
    )
    device = _back(board, board_id)
    with open_port(device) as port:
        running = value(port, "build")
    assert running == shipped, (
        f"after the install {board.name} answers build {running!r}, termapy ships {shipped}"
    )
    return device, port_serial
