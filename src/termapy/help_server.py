"""The HTML help's server: a process of its own that serves the help to a browser and outlives the termapy that started it.

``/help.open`` and the Help button call ``ensure``: it reuses a help server
already serving this install's help, or starts one as a process of its own
(``port_server.start_detached``), and answers the address the browser opens.
The server is this module run as ``python -m termapy.help_server``, started
in the help folder it serves, so its breadcrumb's ``cwd`` says which help it
is.  It leaves a ``help`` breadcrumb, so ``/app.alive`` lists it and
``/app.stop help`` ends it, and it stops by itself after ``IDLE_S`` with no
request (registry ``help-server-outlives-session``).

Until 2026-12-02 the help was served by a thread inside termapy: a help tab
died when termapy exited, and its links stalled behind connections the
browser opened ahead, since that server answered one connection at a time.
This one answers each connection on its own thread.  It loads nothing of the
command system, so it starts fast.
"""

from __future__ import annotations

import socketserver
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from termapy import breadcrumbs

# How long a help server waits with no request before it stops by itself: a
# tab left open overnight costs nothing, and Help starts a new one on demand.
IDLE_S = 3600.0

# How long ensure waits for a help server it started to say it listens.
START_WAIT_S = 15.0

# How long a running help server has to answer before ensure starts another.
PROBE_S = 2.0


class HelpServerError(Exception):
    """A help server that could not be started or did not answer."""


def _answers(url: str) -> bool:
    """True when ``url`` answers a GET with success within ``PROBE_S``."""
    try:
        with urllib.request.urlopen(url, timeout=PROBE_S) as reply:
            return 200 <= reply.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _serving(html_dir: Path, *, exclude: frozenset[int] = frozenset()) -> breadcrumbs.Crumb | None:
    """The live help server serving ``html_dir``, by its breadcrumb; None when there is none."""
    folder = str(html_dir.resolve())
    for crumb in breadcrumbs.read_running():
        if (
            crumb.frontend == "help"
            and crumb.pid not in exclude
            and crumb.address
            and crumb.cwd
            and Path(crumb.cwd).resolve() == Path(folder)
        ):
            return crumb
    return None


def ensure(html_dir: Path, *, idle_s: float = IDLE_S) -> str:
    """The address of a help server serving ``html_dir``: a running one, else one started now.

    Args:
        html_dir: The built HTML help, the folder the server serves.
        idle_s: How long a server started now waits with no request
            before it stops by itself.

    Returns:
        The server's address, ``http://127.0.0.1:<port>``, as its breadcrumb
        and a ``--web`` server's write it; a page is ``<address>/<page>``.

    Raises:
        HelpServerError: The server stopped as it started, or did not say
            it listens within ``START_WAIT_S``.
    """
    running = _serving(html_dir)
    if running is not None and _answers(running.address[0]):
        return running.address[0]
    from termapy import diag_log, port_server
    from termapy.folders import ensure_folder
    from termapy.scripting import filename_timestamp

    output = ensure_folder(diag_log.log_folder()) / (
        f"{filename_timestamp()}-help{diag_log.LOG_SUFFIX}"
    )
    before = frozenset(crumb.pid for crumb in breadcrumbs.read_running())
    process = port_server.start_detached(
        [str(idle_s)], output, module="termapy.help_server", cwd=html_dir.resolve()
    )
    deadline = time.monotonic() + START_WAIT_S
    while time.monotonic() < deadline:
        code = process.poll()
        if code is not None:
            raise HelpServerError(
                f"The help server stopped as it started (exit {code}); its output: {output}"
            )
        started = _serving(html_dir, exclude=before)
        if started is not None:
            return started.address[0]
        time.sleep(0.05)
    raise HelpServerError(
        f"The help server did not answer within {START_WAIT_S:.0f}s; its output: {output}"
    )


class _Server(ThreadingHTTPServer):
    """A ``ThreadingHTTPServer`` that binds without asking DNS for its own name.

    ``HTTPServer.server_bind`` looks up 127.0.0.1's full host name for
    ``server_name``, which nothing here reads.  On a macOS CI runner that
    lookup took 35 s, longer than ``ensure`` waits (found 2026-12-02).
    """

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = port


class _Activity:
    """When the server last answered a request, for its idle stop."""

    def __init__(self) -> None:
        self.last = time.monotonic()

    def touch(self) -> None:
        """A request was answered now."""
        self.last = time.monotonic()

    def idle_for(self) -> float:
        """Seconds since the last request, or since the server started."""
        return time.monotonic() - self.last


def serve(html_dir: Path, idle_s: float) -> int:
    """Serve ``html_dir`` on 127.0.0.1 until asked to stop or idle for ``idle_s``; the server process's body.

    Leaves a ``help`` breadcrumb naming its address once it listens, answers
    ``/app.stop help`` through it, and removes it as it exits.

    Returns:
        The process exit code, 0.
    """
    activity = _Activity()
    folder = str(html_dir)

    class _Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, directory=folder, **kwargs)

        def do_GET(self) -> None:
            activity.touch()
            super().do_GET()

        def do_HEAD(self) -> None:
            activity.touch()
            super().do_HEAD()

        def log_message(self, format: str, *args: object) -> None:
            pass  # a request is not news; nothing reads this process's output

    # A thread per connection: a browser opens spare connections that send
    # nothing until a link is clicked, and must never hold up the next page.
    server = _Server(("127.0.0.1", 0), _Handler)
    url = breadcrumbs.listen_url("http", "127.0.0.1", server.server_address[1])
    stop = threading.Event()

    def stop_requested(by: int) -> None:
        stop.set()

    thread = threading.Thread(target=server.serve_forever, name="termapy-help", daemon=True)
    thread.start()
    try:
        breadcrumbs.leave("help", address=[url])
        breadcrumbs.on_stop_request(stop_requested)
        # The version and who started it, for /app.alive, once it listens.
        breadcrumbs.leave("help", address=[url], detailed=True)
        while not stop.wait(1.0):
            if activity.idle_for() >= idle_s:
                break
    except KeyboardInterrupt:
        pass
    finally:
        breadcrumbs.release_stop_request(stop_requested)
        server.shutdown()
        server.server_close()
    return 0


def main(argv: list[str]) -> int:
    """``python -m termapy.help_server [IDLE_S]``: serve the folder it was started in."""
    idle_s = float(argv[0]) if argv else IDLE_S
    return serve(Path.cwd(), idle_s)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
