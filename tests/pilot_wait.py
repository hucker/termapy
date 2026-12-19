"""Waiting on the app in Pilot tests: poll a condition instead of trusting one pause.

A single ``pilot.pause()`` lets the event loop run once, which is enough on
an idle machine and not always under a loaded full suite: a RichLog, for
one, renders only after layout has given it a size.  Poll the state the
test is about, then assert it, so a slow run waits instead of failing.

A command is dispatched the same way it runs in the app, on a worker
(``dispatch_on_worker``): typed input, buttons and the palette never
dispatch on the main thread, which never waits for the dispatch guard
(registry dispatch-guard-main-never-parks).  A worker holds that guard
after every connect, disconnect and config load, while the setting buttons
read their values, so a test dispatching on main then was refused with
"Busy".
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from typing import Any


async def until(pilot: Any, predicate: Callable[[], object], seconds: float = 5.0) -> bool:
    """Poll ``predicate`` every 20 ms until it is truthy or ``seconds`` pass; return the last answer.

    The caller asserts afterward, so a condition that never holds still
    fails with the test's own message, not a timeout from here.
    """
    for _ in range(int(seconds * 50)):
        if predicate():
            return True
        await pilot.pause(0.02)
    return bool(predicate())


async def steady(pilot: Any, read: Callable[[], object], polls: int = 3, seconds: float = 5.0):
    """Return ``read()`` once it has held for ``polls`` checks in a row, 20 ms apart.

    For a value that settles rather than turns true: a pane still growing,
    a widget still being laid out.  After ``seconds`` it returns the last
    reading, and the caller's assert decides.
    """
    previous, held = object(), 0
    for _ in range(int(seconds * 50)):
        value = read()
        held = held + 1 if value == previous else 0
        if held >= polls:
            return value
        previous = value
        await pilot.pause(0.02)
    return read()


async def call_while_closing(screen: Any, call: Callable[[], object], seconds: float = 5.0) -> int:
    """Dismiss ``screen`` and run ``call`` at every event-loop turn until its widgets are gone, and once after.

    A worker's result can land at any step of a dialog's close (Escape, or
    the app shutting down) or after it.  Textual removes the widgets one
    at a time, and a screen's ``is_mounted`` stays True throughout and
    after (probe, 2026-12-18), so the loop watches the widgets instead.
    After ``seconds`` it stops, and the caller's assert that they are gone
    decides.

    Returns:
        How many times ``call`` ran.
    """
    screen.dismiss(None)
    landed = 0
    deadline = time.monotonic() + seconds
    while screen.query("*") and time.monotonic() < deadline:
        call()
        landed += 1
        await asyncio.sleep(0)
    call()  # a result that lands once the dialog has gone
    return landed + 1


def has_link(app: Any, command: str) -> bool:
    """True once the output pane has registered a link that runs ``command``.

    A page arrives in pieces, so its text can show before the link a test
    wants to read or click: wait on this, not on the text.
    """
    return any(link.command == command for link in app._links.values())


def start_on_worker(app: Any, line: str) -> tuple[threading.Thread, dict]:
    """Start dispatching ``line`` on a worker, as typed input runs; ``outcome`` fills when it ends."""
    outcome: dict = {}

    def run() -> None:
        t0 = time.monotonic()
        outcome["result"] = app._dispatch_single(line)
        outcome["seconds"] = time.monotonic() - t0

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    return worker, outcome


async def dispatch_on_worker(
    pilot: Any, app: Any, line: str, seconds: float = 5.0
) -> tuple[Any, float]:
    """Dispatch ``line`` on a worker, as typed input runs; return its result and the seconds it took.

    The loop keeps serving the main thread meanwhile, so a command that
    marshals to it (a dialog, a widget update) runs as it does for a user.
    """
    worker, outcome = start_on_worker(app, line)
    await until(pilot, lambda: not worker.is_alive(), seconds)
    assert not worker.is_alive(), f"{line} finished within {seconds} s"
    return outcome["result"], outcome["seconds"]
