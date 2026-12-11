"""Release prep commits everything it writes, and a mirror switch leaves the vendor table alone.

v0.85.0's prep refreshed ``src/termapy/usb/_vendors_full.py`` and then
committed a fixed list of files that left it out, so ``release_publish``
met a dirty tree.  The refresh rewrote the file only because the other
usb.ids mirror answered: the 3427 entries were unchanged.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT / "scripts"))

import refresh_usb_ids  # noqa: E402 -- scripts/ prepended to sys.path above
import update_doc_configs  # noqa: E402 -- scripts/ prepended to sys.path above
from release_prep import RELEASE_COMMIT_PATHS  # noqa: E402 -- scripts/ prepended to sys.path above

_FTDI = 0x0403


def _committed(path: Path) -> bool:
    """Whether the release commit stages ``path``: named, or under a named folder."""
    rel = path.resolve().relative_to(_REPO_ROOT).as_posix()
    return any(
        rel == entry or (entry.endswith("/") and rel.startswith(entry))
        for entry in RELEASE_COMMIT_PATHS
    )


def _restamped(text: str) -> str:
    """``text`` with every ISO date in it moved to another day."""
    return re.sub(r"\d{4}-\d{2}-\d{2}", "2026-11-29", text)


def test_the_release_commit_stages_the_vendor_table():
    """The vendor table step 8 refreshes is one of the paths the release commit stages."""
    assert _committed(refresh_usb_ids.OUTPUT_PATH), (
        f"{refresh_usb_ids.OUTPUT_PATH} is outside RELEASE_COMMIT_PATHS"
    )


def test_the_release_commit_stages_every_config_example_file():
    """Each file step 7's config examples may rewrite (help/*.md, README.md) is staged."""
    # Arrange
    targets = [
        *update_doc_configs.HELP_DIR.glob("*.md"),
        *update_doc_configs.REF_FILES,
        _REPO_ROOT / "README.md",
    ]

    # Act
    actual = sorted({target.name for target in targets if not _committed(target)})

    # Assert
    assert actual == [], "step 7 can write files the release commit leaves behind"


def test_a_table_from_the_other_mirror_on_another_day_is_current():
    """Only the date and source stamps differ, so the refresh has nothing to write."""
    # Arrange
    vendors = {_FTDI: "Future Technology Devices International, Ltd"}
    old_text = _restamped(
        refresh_usb_ids.emit_python_module(vendors, refresh_usb_ids.FALLBACK_SOURCE)
    )
    new_text = refresh_usb_ids.emit_python_module(vendors, refresh_usb_ids.DEFAULT_SOURCE)

    # Act
    actual = refresh_usb_ids._same_vendor_data(old_text, new_text)

    # Assert
    assert old_text != new_text, "the two texts differ in their stamps"
    assert actual is True, "a stamp alone is no change to the table"


def test_a_table_with_a_renamed_vendor_is_not_current():
    """A vendor name upstream changed is a change, whatever the stamps say."""
    # Arrange
    source = refresh_usb_ids.DEFAULT_SOURCE
    old_text = refresh_usb_ids.emit_python_module({_FTDI: "FTDI"}, source)
    new_text = refresh_usb_ids.emit_python_module(
        {_FTDI: "Future Technology Devices International, Ltd"}, source
    )

    # Act
    actual = refresh_usb_ids._same_vendor_data(old_text, new_text)

    # Assert
    assert actual is False, "a renamed vendor must be written"
