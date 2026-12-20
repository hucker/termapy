"""CLI gold-standard tests - run .run scripts and compare stdout to expected output."""

from __future__ import annotations

import difflib
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.slow  # full CLI subprocess + ~100-command gold compare

GOLD_DIR = Path(__file__).parent / "cli_gold"


def _run_cli_script(script_name: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    """Run a .run script via CLI mode and return the completed process.

    Returns the whole ``CompletedProcess`` (not just stdout) so the caller
    can assert on the exit code and stderr as well: a run that produces the
    right stdout but crashes late (nonzero exit) or leaks a traceback would
    otherwise slip past a stdout-only comparison.

    Args:
        script_name: Name of the .run file in tests/cli_gold/.
        tmp_path: Temp directory for isolated demo config.

    Returns:
        The completed subprocess (stdout/stderr captured as text).
    """
    script_path = GOLD_DIR / script_name
    # A config root with a fixed name, as an install has: a listing's title
    # (/help cfg's "termapy_cfg/ - 2 configs") must not carry pytest's
    # temp folder name.
    cfg_root = tmp_path / "termapy_cfg"
    cfg_root.mkdir()
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; "
            f"sys.argv = ['termapy', '--cli', '--demo', "
            f"'--run', {str(script_path)!r}, "
            f"'--no-color', '--term-width', '120', "
            f"'--cfg-dir', {str(cfg_root)!r}]; "
            "from termapy.entry import main; main()",
        ],
        capture_output=True,
        # gui_apps as on the desktop the gold was recorded on, so a headless
        # runner answers /log.diag.show with its name check, not the gate;
        # /os off whatever this machine's shell sets, so /help capability
        # lists os_shell the same everywhere.
        env={**os.environ, "TERMAPY_GUI": "1", "TERMAPY_OS_CMD_ENABLED": "0"},
        text=True,
        # About 15 s idle; past 30 s under tox's parallel load on Python 3.11.
        timeout=120,
    )


_VERBOSE_RE = re.compile(r"^\s*\[\d+/\d+\]")

# JSON envelopes carry wall-clock timing; mask it so the json-mode gold
# section stays deterministic.  Everything else in an envelope is exact.
_ELAPSED_RE = re.compile(r'"elapsed_s": \d+(?:\.\d+)?')

# File listings (/run.list, /proto.list) show each file's size.  The demo
# files are copied from the checkout, and a checkout is CRLF on Windows
# (core.autocrlf) but LF on Linux CI, so the byte counts differ per
# platform.  Mask the size column INCLUDING the padding in front of it (the
# column is right-aligned, so "1.0 KB" and "990  B" pad differently); the
# age column stays literal because --demo writes the files seconds before
# the listing runs ("just now").
_SIZE_RE = re.compile(r"\s+\d+(?:\.\d)? +(?:B|KB|MB)\b")

# /term.info's rx_bytes counts what the reader has drained when the line
# runs, and the DEMO's last reply may still be in flight; mask the number.
# tx_bytes stays exact: every write finishes before the next script line.
_RX_BYTES_RE = re.compile(r"^(\s*rx_bytes\s*: )\d+$")

# A capture's completion line ends with how long it ran; mask that alone.
_CAPTURE_TIME_RE = re.compile(r"^(\s*Capture complete: .* in )[^()]+\)$")

# A reset's summary says how long the board took; mask that alone.
_RESET_TIME_RE = re.compile(r"^(\s*Reset (?:soft|hard): .* after )\S+(, \d+ lines?)$")

# /help capability's usb_tree row names the frontends that have the USB tree,
# and that is every one on Windows and Linux and none on macOS (registry
# usb-tree-capability); mask the list so the gold reads the same on each.
_USB_TREE_ROW_RE = re.compile(r"^(\s*usb_tree\s+- .*  )\[[^\]]*\]$")

# A path under the run's config root, once the root reads <CFG_DIR>: its
# separators are the platform's, so they are read as /.
_CFG_PATH_RE = re.compile(r"<CFG_DIR>\S*")


def _mask_cfg_root(text: str, cfg_root: Path) -> str:
    """``text`` with the run's config root as ``<CFG_DIR>``, its paths in ``/`` form.

    A reply that names the file it wrote names it in full (registry
    ``writes-in-cfg-folder``), and the root is a pytest temp folder.
    """
    for spelling in {str(cfg_root.resolve()), str(cfg_root)}:
        text = text.replace(spelling, "<CFG_DIR>")
    return _CFG_PATH_RE.sub(lambda match: match[0].replace("\\", "/"), text)


def _normalize(text: str) -> list[str]:
    """Normalize output for comparison.

    Strips:
    - 'Running script:' lines (path varies by platform/location)
    - Verbose timing lines like '[1/3] AT (0.015s)' (nondeterministic)
    - ``"elapsed_s": <n>`` inside JSON envelopes -> ``"elapsed_s": 0``
    - A capture's running time in its completion line -> ``<TIME>``
    - ``/term.info``'s ``rx_bytes`` count -> ``<N>`` (the last reply may still be arriving)
    - ``/help capability``'s ``usb_tree`` frontends -> ``[<OS>]`` (they follow the OS)
    - File sizes in listings (``1.2 KB``) -> ``<SIZE>`` (CRLF/LF checkouts differ),
      and a listing's header padding and dash row, whose widths follow them
    - A cut-short listing's rows -> ``<N rows>`` (which files it keeps is timing noise)
    - The run's config root replaced with <CFG_DIR>, before this runs
      (``_mask_cfg_root``), so a path reads <CFG_DIR>/demo/cap/x.txt
    - Trailing whitespace
    """
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        # Skip platform-dependent and nondeterministic lines
        if stripped.startswith("Running script:"):
            continue
        if stripped.startswith("Script") and "done (" in stripped:
            continue
        if _VERBOSE_RE.match(line):
            continue
        line = _ELAPSED_RE.sub('"elapsed_s": 0', line)
        line = _RX_BYTES_RE.sub(r"\1<N>", line)
        line = _CAPTURE_TIME_RE.sub(r"\1<TIME>)", line)
        line = _RESET_TIME_RE.sub(r"\1<TIME>\2", line)
        line = _USB_TREE_ROW_RE.sub(r"\1[<OS>]", line)
        line = _SIZE_RE.sub("  <SIZE>", line)
        line = _collapse_listing_header(line)
        line = _collapse_listing_separator(line)
        lines.append(line.rstrip())
    lines = _sort_listing_runs(lines)
    # Remove trailing empty lines
    while lines and not lines[-1]:
        lines.pop()
    return lines


def _collapse_listing_header(line: str) -> str:
    """Collapse the padding inside a listing header (``NAME  SIZE  UPDATED``).

    The header's column widths follow the widest size string in the
    batch, and sizes are masked because they differ per platform (see
    ``_SIZE_RE``); collapsing the header's internal runs of spaces keeps
    it platform-proof the same way.  The indent is preserved.
    """
    stripped = line.lstrip()
    if stripped.startswith("NAME") and "SIZE" in stripped and "UPDATED" in stripped:
        indent = line[: len(line) - len(stripped)]
        return indent + " ".join(stripped.split())
    return line


_SEPARATOR_RE = re.compile(r"^(\s*)(-+(?:\s+-+)*)$")


def _collapse_listing_separator(line: str) -> str:
    """Collapse a listing's dash row to one ``--`` per column.

    Each dash run is as wide as its column, and the SIZE column's width
    follows the masked sizes (see ``_SIZE_RE``), so the row is reduced to
    its column count -- the shape the gold can hold.  The indent is kept.
    """
    match = _SEPARATOR_RE.match(line.rstrip())
    if match is None:
        return line
    return match.group(1) + " ".join("--" for _ in match.group(2).split())


_MORE_RE = re.compile(r"^\s*\.\.\. \d+ more: ")


def _sort_listing_runs(lines: list[str]) -> list[str]:
    """Sort each run of consecutive masked listing lines by name.

    Listings are newest-first, but --demo writes every demo file in one
    burst, so their relative mtimes are filesystem timing noise (the order
    changed between two consecutive runs on NTFS).  On the information the
    listing actually shows -- every age is "just now" -- they tie, so the
    gold asserts the SET of lines in each listing, not their order.

    A listing cut short (its rows followed by ``... N more: ...``) shows
    the newest few, so which files it keeps is the same noise: its rows
    become ``<N rows>``, and the gold asserts how many it shows.
    """
    out: list[str] = []
    run: list[str] = []
    for line in lines:
        if "<SIZE>" in line:
            run.append(line)
            continue
        if run and _MORE_RE.match(line):
            indent = run[0][: len(run[0]) - len(run[0].lstrip())]
            out.append(f"{indent}<{len(run)} rows>")
        else:
            out.extend(sorted(run))
        run = []
        out.append(line)
    out.extend(sorted(run))
    return out


def _assert_gold(script_name: str, expected_name: str, tmp_path: Path) -> None:
    """Run a script and compare output to a gold file.

    Args:
        script_name: .run file in tests/cli_gold/.
        expected_name: .expected file in tests/cli_gold/.
        tmp_path: Temp directory for isolated demo config.
    """
    # Act
    result = _run_cli_script(script_name, tmp_path)

    # The gold script exercises error paths on purpose, so --run exits 1
    # (a line failed); stderr stays empty, and that is the crash detector:
    # check both before the stdout diff so a late crash or a leaked traceback
    # is reported as itself instead of hiding behind a confusing output diff.
    assert result.returncode == 1, (
        f"CLI exited {result.returncode} (expected 1: the script has failing lines); "
        f"stderr:\n{result.stderr}"
    )
    assert "Traceback (most recent call last)" not in result.stderr, (
        f"CLI leaked a traceback to stderr:\n{result.stderr}"
    )

    actual_text = _mask_cfg_root(result.stdout, tmp_path / "termapy_cfg")
    actual = _normalize(actual_text)

    # Expected
    expected_path = GOLD_DIR / expected_name
    expected = _normalize(expected_path.read_text(encoding="utf-8"))

    # Assert
    if actual != expected:
        diff = difflib.unified_diff(
            expected,
            actual,
            fromfile=f"expected ({expected_name})",
            tofile="actual",
            lineterm="",
        )
        diff_text = "\n".join(diff)

        # Forensic dump: save raw + normalized + diff so an intermittent
        # failure leaves evidence behind. Path is stable across runs so the
        # most recent failure always overwrites.
        failures_dir = GOLD_DIR / "_failures"
        failures_dir.mkdir(exist_ok=True)
        (failures_dir / f"{script_name}.actual_raw.txt").write_text(actual_text, encoding="utf-8")
        (failures_dir / f"{script_name}.actual.txt").write_text("\n".join(actual), encoding="utf-8")
        (failures_dir / f"{script_name}.expected.txt").write_text(
            "\n".join(expected), encoding="utf-8"
        )
        (failures_dir / f"{script_name}.diff.txt").write_text(diff_text, encoding="utf-8")

        raise AssertionError(
            f"CLI output does not match gold file.\n"
            f"Forensic artifacts written to {failures_dir}\n\n{diff_text}"
        )


class TestCliGold:
    @pytest.mark.rule("param-gold-tests")
    @pytest.mark.rule("no-crash-to-trace")
    def test_cli_basic(self, tmp_path):
        """Run cli_test.run and compare to cli_test.expected."""
        _assert_gold("cli_test.run", "cli_test.expected", tmp_path)
