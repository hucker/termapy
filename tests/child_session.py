"""A second termapy session for a test: a child process that leaves a breadcrumb and waits.

Some behavior depends on another termapy running: ``--stop`` asking it to
leave, a config rename refused while another session has the config open.
The child writes a real breadcrumb (``breadcrumbs.Breadcrumb``) into the
state folder it is given, so the code under test finds it the way it finds
a real session, with nothing stubbed.
"""

from __future__ import annotations

import os
import subprocess
import sys
from contextlib import contextmanager

from termapy import breadcrumbs
from termapy.breadcrumbs import Crumb


def end_child(crumb: Crumb) -> None:
    """End a test's own child session, if its process is still the one the breadcrumb names."""
    import signal

    if breadcrumbs._is_live(crumb):
        try:
            os.kill(crumb.pid, signal.SIGTERM)
        except OSError:
            pass


# A child that also answers a request to leave: it watches, and once asked it
# returns, so the interpreter exits normally (exit code 0, breadcrumb removed).
ANSWERS = (
    "import threading\n"
    "from termapy.breadcrumbs import StopWatch\n"
    "asked = threading.Event()\n"
    "watch = StopWatch(crumb.pid, crumb.token, poll_s=0.05)\n"
    "watch.set_handler(lambda by: asked.set())\n"
    "watch.start()\n"
)


@contextmanager
def child_session(
    state_dir, *, config: str = "rig.cfg", open_port: str = "COM9", answers: bool = False
):
    """A child process that leaves a breadcrumb and waits; yields it and its breadcrumb.

    With ``answers`` it also watches for a request to leave and exits
    normally when asked; without, only a signal ends it, as an older
    termapy that never answers one.

    The breadcrumb is found by what it holds: on Windows a venv's python.exe
    is a launcher whose own child runs the code, so the breadcrumb's PID is
    not ``child.pid``.  Ending the interpreter ends its launcher too, which is
    why the cleanup stops the breadcrumb's process rather than ``child``.
    """
    child = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import time\n"
            "from termapy.breadcrumbs import Breadcrumb\n"
            "crumb = Breadcrumb()\n"
            f"crumb.write('cli', config={config!r}, open_port={open_port!r})\n"
            + (ANSWERS if answers else "")
            + "print('ready', flush=True)\n"
            + ("asked.wait(60)\n" if answers else "time.sleep(60)\n"),
        ],
        stdout=subprocess.PIPE,
        text=True,
        env={**os.environ, "TERMAPY_STATE_DIR": str(state_dir)},
    )
    crumb = None
    try:
        assert child.stdout is not None
        assert child.stdout.readline().strip() == "ready", "the child wrote its breadcrumb"
        crumb = next(crumb for crumb in breadcrumbs.read_running() if crumb.open_port == open_port)
        yield child, crumb
    finally:
        if crumb is not None:
            end_child(crumb)
        if child.poll() is None:
            child.kill()
        if child.stdout is not None:
            child.stdout.close()
