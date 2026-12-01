"""termapy runs free-threaded: nothing it imports may turn the GIL back on.

A free-threaded build starts with the GIL off and turns it on, for the rest
of the process, when it imports a C extension that has not declared it can
run without one.  ``conftest`` arms ``gil_guard`` for the whole suite
(registry ``gil-stays-off``, decision 2026-12-01): the warning CPython gives
is an error, and a test after which the GIL is on fails.  These tests prove
the guard.  On every build it is armed; on a free-threaded build a real
GIL-enabling import is refused, the GIL is on anyway, and the watch reports
it once.  The probe is CPython's own ``_testmultiphase_null_slots``, a module
with no slots and so no declaration, loaded in a child process so the GIL it
turns on is not this worker's.
"""

from __future__ import annotations

import subprocess
import sys
import warnings
from pathlib import Path

import gil_guard
import pytest

pytestmark = pytest.mark.rule("gil-stays-off")

_TESTS_FOLDER = Path(__file__).resolve().parent

# Loads the probe from CPython's test extension under its own init name, with
# the guard armed, and prints what the guard saw, one word a line.
_PROBE_SCRIPT = """
import importlib.machinery, importlib.util
import gil_guard

gil_guard.arm()
watch = gil_guard.GilWatch()
extension = importlib.util.find_spec("_testmultiphase")
if extension is None or extension.origin is None:
    print("absent")
    raise SystemExit
name = "_testmultiphase_null_slots"
loader = importlib.machinery.ExtensionFileLoader(name, extension.origin)
spec = importlib.util.spec_from_file_location(name, extension.origin, loader=loader)
try:
    importlib.util.module_from_spec(spec)
    print("imported")
except RuntimeWarning:
    print("refused")
print("reported" if watch.failure(was_on=False) else "silent")
print("again" if watch.failure(was_on=False) else "once")
"""


def test_the_gil_warning_is_an_error_in_every_test():
    """The suite arms the guard on every build, so the warning CPython gives fails the test where it fires."""
    with pytest.raises(RuntimeWarning, match="GIL"):
        warnings.warn(f"{gil_guard.WARNING} to load module 'probe'", RuntimeWarning, stacklevel=1)


def test_every_test_runs_under_the_gil_check(request):
    """The per-test GIL check is autouse, so no test can turn the GIL on unseen."""
    assert "_gil_stays_off" in request.fixturenames, "conftest's GIL check must wrap every test"


@pytest.mark.skipif(
    not gil_guard.FREE_THREADED, reason="the GIL guard fires on a free-threaded build"
)
def test_a_gil_enabling_import_is_refused_and_reported_once():
    """A real import that turns the GIL on is refused, the GIL is on anyway, and the watch reports it once."""
    # Act
    completed = subprocess.run(
        [sys.executable, "-c", _PROBE_SCRIPT],
        cwd=_TESTS_FOLDER,
        capture_output=True,
        text=True,
        timeout=60,
    )
    actual = completed.stdout.split()
    if actual == ["absent"]:
        pytest.skip("this Python ships without CPython's _testmultiphase test extension")
    # Assert
    expected = ["refused", "reported", "once"]
    assert actual == expected, (
        "the armed import must fail, and the GIL it turned on anyway must be reported once; "
        f"stderr: {completed.stderr}"
    )
