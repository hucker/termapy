"""A board's own profile, loaded with ``/profile.load cmd=profile`` from termapy's board monitor over a real port.

The shipped MicroPython monitor (``boards/micropython/firmware/termapy_json.py``)
runs on the host behind a local TCP port, and a CLI session opens it as
``socket://``: the bytes a board writes reach termapy's own reader and the
command that reads them.  The C monitor answers ``profile`` byte for byte
alike (``test_firmware_monitor.py``), so this covers both.
"""

from __future__ import annotations

import importlib.util
import json
import socket
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from termapy.boards import find_board, firmware_paths, profile_source
from termapy.cli import CLITerminal
from termapy.defaults import default_cfg

LOCAL = "127.0.0.1"
PICO = find_board("pico")


def _monitor_module():
    """The MicroPython boards' monitor, imported from the package as a board imports it."""
    path = next(path for path in firmware_paths(PICO) if path.name == "termapy_json.py")
    spec = importlib.util.spec_from_file_location("board_termapy_json", path)
    assert spec is not None and spec.loader is not None, "the board's module loads"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _BoardOnTcp:
    """The shipped monitor behind a local TCP port: a board termapy opens as ``socket://``.

    Args:
        profile: What the board's ``profile`` answers; None for a board
            given none.
        json_framing: Start in JSON framing, as a board config's
            on-connect ``json on`` leaves it.
        in_flight: A line the board writes once, just before its first
            answer: the reply to an on-connect ``json on`` still on its way.
    """

    def __init__(self, profile: str | None, *, json_framing: bool, in_flight: str = "") -> None:
        self._module = _monitor_module()
        self._profile = profile
        self._json = json_framing
        self._in_flight = in_flight
        self._server = socket.create_server((LOCAL, 0))
        self.port = self._server.getsockname()[1]
        self._client: socket.socket | None = None
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        """Take one client and answer each line it sends, as the board would."""
        try:
            self._client, _ = self._server.accept()
        except OSError:
            return
        client = self._client
        monitor = self._module.Monitor(
            {}, lambda text: client.sendall(text.encode("ascii")), profile=self._profile
        )
        monitor.json = self._json
        while True:
            try:
                data = client.recv(4096)
            except OSError:
                return
            if not data:
                return
            if self._in_flight:
                client.sendall(self._in_flight.encode("ascii"))
                self._in_flight = ""
            for char in data.decode("ascii", errors="replace"):
                monitor.feed(char)

    def close(self) -> None:
        """Close the client and the listener, and wait for the thread."""
        for sock in (self._client, self._server):
            if sock is not None:
                sock.close()
        self._thread.join(5)


@pytest.fixture
def board_session(tmp_path) -> Iterator[Callable[..., CLITerminal]]:
    """A CLI session connected to a board on TCP, its config at ``tmp_path/board/board.cfg``."""
    boards: list[_BoardOnTcp] = []
    terminals: list[CLITerminal] = []

    def make(profile: str | None, *, json_framing: bool, in_flight: str = "") -> CLITerminal:
        board = _BoardOnTcp(profile, json_framing=json_framing, in_flight=in_flight)
        boards.append(board)
        cfg = default_cfg()
        cfg["serial"]["port"] = f"socket://{LOCAL}:{board.port}"
        config_path = tmp_path / "board" / "board.cfg"
        config_path.parent.mkdir(exist_ok=True)
        config_path.write_text(json.dumps(cfg), encoding="utf-8")
        terminal = CLITerminal(cfg, str(config_path), no_color=True, term_width=120)
        terminal.repl.global_root = tmp_path
        terminals.append(terminal)
        assert terminal._connect() is True, "the board's port opens"
        return terminal

    yield make
    for terminal in terminals:
        terminal._disconnect()
    for board in boards:
        board.close()


def _shipped(path: Path) -> tuple[str, dict]:
    """A shipped profile as the board holds it, compact JSON, and parsed."""
    profile = json.loads(path.read_text(encoding="utf-8"))
    return json.dumps(profile, separators=(",", ":")), profile


@pytest.mark.rule("BOARD-PROFILE")
@pytest.mark.parametrize("json_framing", [False, True], ids=["text", "json"])
def test_profile_load_takes_the_board_s_profile_in_either_framing(board_session, json_framing):
    """/profile.load cmd=profile installs the profile the board answers, bare in text or as a JSON-RPC result."""
    # Arrange
    text, expected = _shipped(profile_source(PICO))
    terminal = board_session(text, json_framing=json_framing)

    # Act
    result = terminal.repl.dispatch_full("/profile.load cmd=profile")

    # Assert
    assert result.success, result.error
    active = terminal.repl.ctx.ns("active_profile")
    assert active.get("profile_revision") == expected["profile_revision"]
    assert set(active.get("commands", {})) == set(expected["commands"]), "the board's commands"
    assert active.get("__source_cmd") == "profile", "a bare /profile.load fetches it again"


@pytest.mark.rule("BOARD-PROFILE")
def test_a_reply_still_in_flight_before_the_profile_is_passed_over(board_session):
    """An on-connect json on's reply that arrives just before the profile is passed over, not taken for it."""
    # Arrange
    text, expected = _shipped(profile_source(PICO))
    terminal = board_session(text, json_framing=True, in_flight='{"result":"on"}\n')

    # Act
    result = terminal.repl.dispatch_full("/profile.load cmd=profile")

    # Assert
    assert result.success, result.error
    actual = terminal.repl.ctx.ns("active_profile").get("profile_revision")
    assert actual == expected["profile_revision"], "the profile, not the reply before it"


@pytest.mark.rule("BOARD-PROFILE")
def test_a_board_with_no_profile_says_so_through_profile_load(board_session):
    """A board given no profile answers an error in JSON framing, and /profile.load fails with its reason."""
    # Arrange
    terminal = board_session(None, json_framing=True)

    # Act
    result = terminal.repl.dispatch_full("/profile.load cmd=profile")

    # Assert
    assert (result.success, result.error) == (False, "Device error: no profile on this board")
    assert terminal.repl.ctx.ns("active_profile") == {}, "nothing is installed"
