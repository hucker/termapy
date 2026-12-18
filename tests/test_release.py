"""The version and release date ``-v``, ``/app.ver`` and the Help tooltip show.

``scripts/release_prep.py`` writes ``VERSION`` with pyproject's version,
and ``RELEASE_DATE`` and the CHANGELOG heading from one day; these tests
hold them together and pin the short spelling people read.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from termapy.release import RELEASE_DATE, VERSION, release_month

_REPO_ROOT = Path(__file__).resolve().parent.parent


def _pyproject_version() -> str:
    """The version ``pyproject.toml`` declares."""
    pyproject = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return pyproject["project"]["version"]


@pytest.mark.rule("version-one-constant")
def test_version_is_the_pyproject_version():
    """VERSION is pyproject.toml's version: release_prep writes both in one step."""
    # Act
    actual = VERSION

    # Assert
    expected = _pyproject_version()
    assert actual == expected, "release_prep writes VERSION and pyproject's version together"


@pytest.mark.parametrize(
    ("iso_date", "expected"),
    [("2026-11-29", "Nov 2026"), ("2027-01-05", "Jan 2027"), ("2026-12-31", "Dec 2026")],
)
def test_release_month_is_the_month_and_year(iso_date, expected):
    """An ISO date reads as its English month and year, whatever the machine's locale."""
    actual = release_month(iso_date)

    assert actual == expected


def test_the_changelog_entry_for_this_version_has_the_release_date():
    """The CHANGELOG heading for pyproject's version carries RELEASE_DATE, as release_prep writes both."""
    # Arrange
    version = _pyproject_version()
    changelog = (_REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")

    # Act
    heading = re.search(rf"^## {re.escape(version)} \((\d{{4}}-\d{{2}}-\d{{2}})\)", changelog, re.M)

    # Assert
    assert heading, f"CHANGELOG.md has a '## {version} (YYYY-MM-DD)' heading"
    actual = heading.group(1)
    expected = RELEASE_DATE
    assert actual == expected, (
        "release_prep writes the CHANGELOG heading and RELEASE_DATE from one day"
    )
