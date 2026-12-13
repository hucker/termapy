"""``termapy --web`` at any address it accepts serves a terminal that works, and one it cannot use is one line.

The classes follow the six examples approved on 2026-12-12, before the
code was written.  Found that day: at ``[::1]`` and on port 443 the page
opened and its terminal never appeared, because textual-serve writes
those addresses wrongly; and a port already taken was a stack trace.
"""

from __future__ import annotations

import asyncio
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from typing import TYPE_CHECKING

import aiohttp
import pytest

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from _typeshed import StrPath


def _free_port(host: str = "127.0.0.1") -> int:
    """A TCP port nothing on this machine listens on."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.create_server((host, 0), family=family) as probe:
        return probe.getsockname()[1]


def _usable(host: str, port: int) -> bool:
    """Whether this machine lets a program listen there: it has IPv6, or its low ports are free to use."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        socket.create_server((host, port), family=family).close()
    except OSError:
        return False
    return True


def _command(tmp_path: Path, address: str) -> tuple[list[StrPath], dict[str, str]]:
    """``termapy --web <address>`` on the demo device, with this test's own folders."""
    command = [sys.executable, "-m", "termapy", "--web", address, "--demo", "--cfg-dir", tmp_path]
    env = {
        **os.environ,
        "TERMAPY_STATE_DIR": str(tmp_path / "state"),
        "TERMAPY_DIAG_DIR": str(tmp_path / "diag"),
        "TERMAPY_GUI": "0",
    }
    return command, env


@contextmanager
def _serving(tmp_path: Path, address: str, url: str) -> Generator[str]:
    """Run ``termapy --web <address>``; yield the page at ``url`` once it answers."""
    command, env = _command(tmp_path, address)
    said = tmp_path / "server.txt"
    with said.open("w", encoding="utf-8") as output:
        server = subprocess.Popen(command, env=env, stdout=output, stderr=output)
        try:
            deadline = time.monotonic() + 60
            while True:
                try:
                    with urllib.request.urlopen(url, timeout=10) as reply:
                        page = reply.read().decode("utf-8")
                    break
                except urllib.error.URLError:
                    assert server.poll() is None and time.monotonic() < deadline, (
                        f"the server answers: {said.read_text(encoding='utf-8', errors='replace')}"
                    )
                    time.sleep(0.1)
            yield page
        finally:
            server.kill()
            server.wait(10)


async def _first_bytes(page: str) -> bytes:
    """What the page's terminal shows first, got as the browser gets it: at the address the page names."""
    named = re.search(r'data-session-websocket-url="([^"]+)"', page)
    assert named, "the page names its terminal"
    async with (
        aiohttp.ClientSession() as session,
        session.ws_connect(f"{named[1]}?width=80&height=24") as terminal,
    ):
        return await terminal.receive_bytes(timeout=60)


@pytest.mark.slow  # each starts a web server and the TUI it serves
@pytest.mark.rule("web-address-works")
class TestTheTerminalAppears:
    """Examples 1, 2 and 3: at every address, the page finds its files and its terminal."""

    @pytest.mark.parametrize(
        ("address", "host", "port"),
        [
            ("[::1]:{port}", "::1", 0),
            ("443", "127.0.0.1", 443),
            ("80", "127.0.0.1", 80),
            ("{port}", "127.0.0.1", 0),
            ("127.0.0.1:{port}", "127.0.0.1", 0),
        ],
        ids=["IPv6", "port 443", "port 80", "a port alone", "IPv4"],
    )
    def test_the_page_reaches_its_files_and_its_terminal(self, tmp_path, address, host, port):
        """The page's links and its terminal's address are ones a browser accepts, and the TUI answers there."""
        # Arrange
        if not _usable(host, port):
            pytest.skip(f"this machine lets nothing listen on {host} port {port}")
        port = port or _free_port(host)
        shown = "[::1]" if host == "::1" else "127.0.0.1"

        # Act
        with _serving(tmp_path, address.format(port=port), f"http://{shown}:{port}/") as page:
            links = re.findall(r'(?:href|src)="(http[^"]+)"', page)
            for link in links:
                with urllib.request.urlopen(link, timeout=10) as reply:
                    assert reply.status == 200, link
            first = asyncio.run(_first_bytes(page))

        # Assert
        assert len(links) == 2, f"the style sheet and the script: {links}"
        assert first, "the terminal shows something"


@pytest.mark.slow  # each starts termapy
@pytest.mark.rule("web-address-works")
class TestAnAddressItCannotServeOn:
    """Examples 4 and 5: one line that says why, before termapy says it is serving."""

    def _refused(self, tmp_path: Path, address: str) -> str:
        """The one line ``--web <address>`` answers with; it exits 1 and prints nothing else."""
        command, env = _command(tmp_path, address)
        answer = subprocess.run(command, env=env, capture_output=True, text=True, timeout=60)
        assert answer.returncode == 1, answer.stderr
        assert answer.stdout == "", "it never says it is serving"
        return answer.stderr.strip()

    def test_a_port_already_taken(self, tmp_path):
        """A port another program listens on: the line names the address and says so."""
        with socket.create_server(("127.0.0.1", 0)) as other:
            port = other.getsockname()[1]
            actual = self._refused(tmp_path, str(port))
        expected = (
            f"termapy: Cannot serve on http://localhost:{port}: another program is using that port"
        )
        assert actual == expected

    @pytest.mark.parametrize(
        ("address", "expected"),
        [
            (
                "2001:db8::1",
                "termapy: Cannot serve on http://[2001:db8::1]:8000: this computer has no such address",
            ),
            (
                "192.0.2.7",
                "termapy: Cannot serve on http://192.0.2.7:8000: this computer has no such address",
            ),
            (
                "nosuchhost.invalid",
                "termapy: Cannot serve on http://nosuchhost.invalid:8000: "
                "no address was found for that name",
            ),
            (
                "no..such",
                "termapy: Cannot serve on http://no..such:8000: no address was found for that name",
            ),
        ],
        ids=["IPv6", "IPv4", "a name", "a name that cannot be one"],
    )
    def test_an_address_that_is_not_this_computers(self, tmp_path, address, expected):
        """An address from a block kept for examples, and a name that has none."""
        assert self._refused(tmp_path, address) == expected


@pytest.mark.rule("web-address-works")
class TestAnAddressNoBrowserOpens:
    """Example 6: an address as ipconfig shows it, with the network card after a %."""

    @pytest.mark.parametrize("address", ["fe80::1%12", "[fe80::1%12]:9000"])
    def test_it_is_refused_with_the_reason(self, address, capsys):
        """The reason names the part a browser cannot open, and what to give instead."""
        # Arrange
        from termapy.entry import build_parser

        # Act
        with pytest.raises(SystemExit) as exit_info:
            build_parser().parse_args(["--web", address])

        # Assert
        assert exit_info.value.code == 2, "a usage error"
        assert (
            f"{address} names a network card of this computer (the part after %), "
            "which a browser cannot open; give another of this computer's addresses"
        ) in capsys.readouterr().err
