"""The help server is a process of its own: it serves the HTML help, outlives the termapy that started it, and stops when asked or idle.

Until 2026-12-02 the help was served by a thread inside termapy, so a help
tab died when termapy exited, and its links stalled behind connections the
browser opened ahead (registry ``help-server-outlives-session``).  Every test
here starts real processes in a private app state folder and stops them as
it ends; each is started with a short idle stop as well, so one a failed
test leaves behind ends by itself.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from termapy import breadcrumbs, help_server

pytestmark = [pytest.mark.rule("help-server-outlives-session"), pytest.mark.slow]

_HTML = Path(__file__).resolve().parent.parent / "src" / "termapy" / "html"

# Long enough for every test here, short enough that a server a failed test
# leaves behind is gone within the minute.
_TEST_IDLE_S = 60.0


def _help_crumbs() -> list[breadcrumbs.Crumb]:
    """The help servers running in this test's app state folder."""
    return [crumb for crumb in breadcrumbs.read_running() if crumb.frontend == "help"]


def _status(url: str) -> int | None:
    """The HTTP status ``url`` answers with, or None when nothing answers."""
    try:
        with urllib.request.urlopen(url, timeout=10) as reply:
            return reply.status
    except (urllib.error.URLError, OSError):
        return None


def _wait_for(condition, timeout: float = 15.0) -> bool:
    """True once ``condition()`` holds, False when ``timeout`` passes first."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def state_dir(tmp_path, monkeypatch):
    """A private app state folder, every help server in it stopped when the test ends."""
    folder = tmp_path / "state"
    monkeypatch.setenv("TERMAPY_STATE_DIR", str(folder))
    yield folder
    breadcrumbs.stop_sessions(_help_crumbs(), grace_s=5.0)


def test_help_answers_with_a_page_the_browser_can_load(state_dir):
    """ensure starts a server and answers its address; a help page loads from it."""
    # Act
    url = help_server.ensure(_HTML, idle_s=_TEST_IDLE_S)

    # Assert
    assert url.startswith("http://127.0.0.1:"), "this machine only"
    assert _status(f"{url}/config.html") == 200, "a page a link names is served"


def test_a_second_call_reuses_the_running_server(state_dir):
    """Help twice is one server: the second call answers the first one's address."""
    # Arrange
    first = help_server.ensure(_HTML, idle_s=_TEST_IDLE_S)

    # Act
    second = help_server.ensure(_HTML, idle_s=_TEST_IDLE_S)

    # Assert
    assert second == first, "the running server, not another"
    assert len(_help_crumbs()) == 1, "one help server"


def test_the_server_outlives_the_termapy_that_started_it(state_dir):
    """A process starts the help server and exits; the help still loads (the 2026-12-02 report)."""
    # Arrange -- a separate Python process starts it, prints the address, and exits
    code = (
        "from pathlib import Path; from termapy import help_server; "
        f"print(help_server.ensure(Path({str(_HTML)!r}), idle_s={_TEST_IDLE_S}))"
    )
    starter = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
        env={**os.environ, "TERMAPY_STATE_DIR": str(state_dir)},
        check=False,
    )
    assert starter.returncode == 0, f"the starter failed: {starter.stderr}"
    url = starter.stdout.strip()

    # Act
    status = _status(f"{url}/cli.html")

    # Assert
    assert status == 200, "the page loads with the process that started the server gone"


def test_an_idle_connection_does_not_stall_the_next_page(state_dir):
    """A connection that sends nothing, as a browser opens ahead of a click, leaves the next page served."""
    # Arrange
    url = help_server.ensure(_HTML, idle_s=_TEST_IDLE_S)
    port = int(url.rsplit(":", 1)[1])
    idle = socket.create_connection(("127.0.0.1", port))

    # Act
    try:
        status = _status(f"{url}/commands.html")
    finally:
        idle.close()

    # Assert
    assert status == 200, "a server answering one connection at a time stalled here"


def test_app_stop_help_ends_it(state_dir):
    """/app.stop help picks the help server by its kind and it leaves: no breadcrumb, no answer."""
    # Arrange
    url = help_server.ensure(_HTML, idle_s=_TEST_IDLE_S)

    # Act
    picked = breadcrumbs.select(breadcrumbs.read_running(), "help")
    outcome = breadcrumbs.stop_sessions(picked, grace_s=10.0)

    # Assert
    assert len(outcome.left) == 1, "the help server left when asked"
    assert _help_crumbs() == [], "its breadcrumb is gone"
    assert _status(url) is None, "and nothing answers there"


def test_a_server_for_another_help_folder_is_not_reused(state_dir, tmp_path):
    """A help server is reused only for the help folder it serves: another install's help gets its own."""
    # Arrange -- another install's help, one page
    other = tmp_path / "other_html"
    other.mkdir()
    (other / "index.html").write_text("<html><body>other</body></html>", encoding="utf-8")
    other_url = help_server.ensure(other, idle_s=_TEST_IDLE_S)

    # Act
    url = help_server.ensure(_HTML, idle_s=_TEST_IDLE_S)

    # Assert
    assert url != other_url, "a server of its own"
    assert len(_help_crumbs()) == 2, "one server per help folder"


def test_the_server_loads_none_of_the_command_system():
    """The help server's module loads no UI, no command system and no serial stack, so it starts fast."""
    # Arrange
    code = (
        "import sys, termapy.help_server; "
        "heavy = ('textual', 'rich', 'prompt_toolkit', 'serial', 'termapy.repl', 'termapy.plugins'); "
        "print(','.join(name for name in heavy if name in sys.modules))"
    )

    # Act
    probe = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=60, check=False
    )

    # Assert
    assert probe.returncode == 0, probe.stderr
    assert probe.stdout.strip() == "", "nothing heavy, so Help answers in a fraction of a second"


@pytest.mark.timing
def test_it_stops_by_itself_when_idle(state_dir):
    """A help server with no request for its idle time stops and removes its breadcrumb."""
    # Arrange
    url = help_server.ensure(_HTML, idle_s=1.0)

    # Act
    gone = _wait_for(lambda: _help_crumbs() == [], timeout=20.0)

    # Assert
    assert gone, "it stopped once idle"
    assert _status(url) is None, "and nothing answers there"
