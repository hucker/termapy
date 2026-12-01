"""The free-threading guard: whether this build runs without a GIL, and whether it still does.

termapy runs free-threaded (decision 2026-12-01).  A free-threaded build
starts with the GIL off and turns it on for the rest of the process when it
imports a C extension that has not declared it can run without one; the only
sign is a single ``RuntimeWarning``.  ``conftest`` arms the guard for the
whole suite (registry ``gil-stays-off``): the warning is an error, so the
import fails where it happens and names the module, and a test after which
the GIL is on fails.  The second check is the one that holds: a refused
import has already turned the GIL on, so a refusal swallowed on a thread is
still caught.  On a build with a GIL neither can fire.
"""

from __future__ import annotations

import re
import sys
import sysconfig
import warnings

#: Whether this interpreter is a free-threaded (``t``) build.
FREE_THREADED = bool(sysconfig.get_config_var("Py_GIL_DISABLED"))

#: The start of the warning CPython gives when an import turns the GIL on.
WARNING = "The global interpreter lock (GIL) has been enabled"


#: The same filter as pytest's ``filterwarnings`` line, which pytest applies in
#: every context it opens: config, collection and each test.  A filter set
#: from ``conftest`` directly is undone when pytest's own context closes.
PYTEST_FILTER = f"error:{re.escape(WARNING)}:RuntimeWarning"


def arm() -> None:
    """Make the GIL warning an error in a process pytest does not run, so the import behind it fails."""
    warnings.filterwarnings("error", message=re.escape(WARNING), category=RuntimeWarning)


def gil_enabled() -> bool:
    """Whether the GIL is on now; a build with a GIL always has it on."""
    check = getattr(sys, "_is_gil_enabled", None)
    return True if check is None else bool(check())


def header() -> str:
    """The pytest header line: whether the guard can fire in this run."""
    if not FREE_THREADED:
        return "GIL guard: inert, this Python has a GIL (it fires on a free-threaded build)"
    return f"GIL guard: armed, free-threaded build, GIL {'ON' if gil_enabled() else 'off'}"


class GilWatch:
    """Finds the GIL on after a test and says so once per process.

    The GIL never turns off again, so every later test would fail with it;
    one failure names the test and the run is red.
    """

    def __init__(self) -> None:
        self.reported = False

    def failure(self, was_on: bool) -> str | None:
        """The failure text when the GIL is on now and nothing has said so yet, else None.

        Args:
            was_on: Whether the GIL was already on when the test started.
        """
        if self.reported or not FREE_THREADED or not gil_enabled():
            return None
        self.reported = True
        if was_on:
            cause = "it was already on when this test started, turned on by an import at startup or collection"
        else:
            cause = "this test imported a C extension that turned it on"
        return (
            f"The GIL is on: {cause}.  termapy runs free-threaded (registry "
            "gil-stays-off), so every C extension it imports must declare it can "
            "run without the GIL; CPython's RuntimeWarning, unless silenced, names the module."
        )
