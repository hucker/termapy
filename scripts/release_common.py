"""Shared helpers for release_prep.py and release_publish.py.

Stdlib only. No third-party deps.
"""

from __future__ import annotations

import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import NoReturn

# Repo root is the parent of scripts/
REPO_ROOT = Path(__file__).resolve().parent.parent

# ── ANSI colors ────────────────────────────────────────────────────────────────
# Plain ASCII fallback if stdout is not a tty (CI logs, redirected output)
if sys.stdout.isatty():
    GREEN = "\033[32m"
    RED = "\033[31m"
    YELLOW = "\033[33m"
    BLUE = "\033[34m"
    BOLD = "\033[1m"
    RESET = "\033[0m"
else:
    GREEN = RED = YELLOW = BLUE = BOLD = RESET = ""


def info(msg: str) -> None:
    print(f"{BLUE}==>{RESET} {msg}")


def ok(msg: str) -> None:
    print(f"{GREEN}OK {RESET} {msg}")


def warn(msg: str) -> None:
    print(f"{YELLOW}!! {RESET} {msg}")


def die(msg: str, code: int = 1) -> NoReturn:
    print(f"{RED}FAIL{RESET} {msg}", file=sys.stderr)
    sys.exit(code)


# ── keep awake ────────────────────────────────────────────────────────────────

# The longest a release script holds the machine awake.  A full prep takes
# under an hour; past this, a hung run lets the machine sleep again.
KEEP_AWAKE_HOURS = 3

# SetThreadExecutionState flags, from WinBase.h.
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001
_ES_DISPLAY_REQUIRED = 0x00000002


def keep_awake() -> None:
    """Keep Windows and its display from sleeping while this script runs, for at most KEEP_AWAKE_HOURS.

    Idle sleep does not wait for a long command: on 2026-12-07 a Modern
    Standby laptop slept from 16:36 to 17:25 in the middle of the release's
    tox sweep.  ``SetThreadExecutionState`` asks Windows to keep the system
    and the display on, and the request lasts as long as the thread that made
    it, so a daemon thread makes it and then sleeps out the cap: the request
    ends when that thread does, or sooner, when the script exits.  Elsewhere
    this does nothing.
    """
    if sys.platform != "win32":
        return
    import ctypes

    def hold() -> None:
        ctypes.windll.kernel32.SetThreadExecutionState(
            _ES_CONTINUOUS | _ES_SYSTEM_REQUIRED | _ES_DISPLAY_REQUIRED
        )
        time.sleep(KEEP_AWAKE_HOURS * 3600)

    threading.Thread(target=hold, name="keep-awake", daemon=True).start()


# ── subprocess helpers ────────────────────────────────────────────────────────


def run(
    cmd: list[str],
    *,
    check: bool = True,
    capture: bool = False,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess:
    """Run a command. By default, fail loudly if it returns nonzero.

    capture=True returns stdout in .stdout; otherwise output is streamed to
    the parent terminal.
    """
    cwd = cwd or REPO_ROOT
    # Explicit UTF-8 for captured text: the Windows Python defaults to
    # cp1252, where one stray byte in tool output raises in the reader
    # thread and leaves ``.stdout`` as None instead of a string.
    return subprocess.run(
        cmd,
        check=check,
        cwd=cwd,
        text=True,
        capture_output=capture,
        encoding="utf-8",
        errors="replace",
    )


def run_out(
    cmd: list[str],
    *,
    cwd: Path | None = None,
    check: bool = True,
) -> str:
    """Run a command and return its stdout, stripped.

    Defaults to failing loudly on nonzero exit.  Pass ``check=False`` for
    tools whose convention is to exit nonzero when reporting findings
    (e.g. ``ty check`` exits 1 when it has diagnostics to report, which
    is the data we want to *count*, not crash on).
    """
    return run(cmd, capture=True, cwd=cwd, check=check).stdout.strip()


# ── version validation ───────────────────────────────────────────────────────


VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


def validate_version(version: str) -> None:
    """Reject anything that isn't N.N.N. No RCs, no suffixes, no leading 'v'."""
    if version.startswith("v"):
        die(f"version must not start with 'v' (got {version!r}). Use '0.53.0', not 'v0.53.0'.")
    if not VERSION_RE.match(version):
        die(f"version must be N.N.N (got {version!r}). No release candidates, no suffixes.")


# ── git state checks ──────────────────────────────────────────────────────────


def current_branch() -> str:
    return run_out(["git", "branch", "--show-current"])


def working_tree_clean() -> bool:
    return run_out(["git", "status", "--porcelain"]) == ""


def assert_clean_tree() -> None:
    if not working_tree_clean():
        die("working tree is dirty. Commit or stash before running this script.")


# The package folder ``uv build`` bundles whole: every file in it goes into the
# wheel and the sdist, tracked by git or not, bytecode caches aside.
PACKAGE_DIR = "src/termapy/"


def stray_package_files(cwd: Path | None = None) -> list[str]:
    """The files in ``PACKAGE_DIR`` that git does not track, ignored ones included.

    Bytecode caches are left out: uv_build drops them from the wheel and the
    sdist itself.

    Args:
        cwd: The repository to ask; None is this one.

    Returns:
        Each stray file's path as git spells it, in git's order.
    """
    status = run(
        [
            "git",
            "status",
            "--porcelain=v1",
            "-z",
            "--ignored=traditional",
            "--untracked-files=all",
            "--",
            PACKAGE_DIR,
        ],
        capture=True,
        cwd=cwd,
    ).stdout
    strays = []
    for entry in status.split("\0"):
        code, path = entry[:2], entry[3:]
        if code not in ("??", "!!"):
            continue
        if "__pycache__" in Path(path).parts or path.endswith(".pyc"):
            continue
        strays.append(path)
    return strays


def assert_package_holds_only_tracked_files() -> None:
    """Refuse while the package folder holds a file git does not track: the release would ship it.

    Found 2026-12-02: two empty ``.coverage`` databases, ignored by git in
    src/termapy/help and src/termapy/html since 2026-08-28, were in the
    0.83.0 wheel and sdist on PyPI (registry ``release-ships-tracked-files``).
    """
    strays = stray_package_files()
    if strays:
        die(
            f"{PACKAGE_DIR} holds {len(strays)} file(s) git does not track, which uv build "
            f"would ship: {', '.join(strays)}.  Delete them, or commit the ones that belong."
        )
    ok(f"{PACKAGE_DIR} holds only files git tracks")


def assert_on_main() -> None:
    branch = current_branch()
    if branch != "main":
        die(f"must run from 'main' branch, currently on {branch!r}.")


def assert_main_in_sync_with_origin() -> None:
    """Local main must be at the same commit as origin/main."""
    run(["git", "fetch", "origin", "main"])
    local = run_out(["git", "rev-parse", "main"])
    remote = run_out(["git", "rev-parse", "origin/main"])
    if local != remote:
        die(
            "local 'main' is not in sync with 'origin/main'. "
            "Pull, push, or rebase before releasing."
        )


def tag_exists(tag: str) -> bool:
    """True if a local or remote tag with this name already exists."""
    local = run_out(["git", "tag", "--list", tag])
    if local:
        return True
    # Check remote tags too
    remote = run_out(["git", "ls-remote", "--tags", "origin", tag])
    return bool(remote)


def assert_tag_does_not_exist(version: str) -> None:
    tag = f"v{version}"
    if tag_exists(tag):
        die(f"tag {tag!r} already exists locally or on origin.")


def last_tag() -> str:
    """Most recent v* tag, sorted by version."""
    return run_out(["git", "describe", "--tags", "--abbrev=0", "--match", "v*"])


# ── tooling checks ────────────────────────────────────────────────────────────


def assert_tool_available(name: str) -> None:
    """Fail if the named CLI tool is not on PATH."""
    try:
        subprocess.run(
            [name, "--version"],
            check=True,
            capture_output=True,
            text=True,
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        die(f"required tool not available: {name!r}. Install it before running this script.")


def assert_gh_authenticated() -> None:
    """Fail if `gh` is not logged in."""
    result = subprocess.run(
        ["gh", "auth", "status"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        die("`gh` is not authenticated. Run `gh auth login` first.")
