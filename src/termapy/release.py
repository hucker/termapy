"""This termapy release: its version, its date, and the date's short spelling for people.

``scripts/release_prep.py`` writes ``VERSION`` and ``RELEASE_DATE`` in the
step that bumps ``pyproject.toml``, so the three always move together
(``tests/test_release.py`` holds them to it).  termapy reads its version
here, never from the installed package's metadata: ``importlib.metadata``
loads dozens of modules, and a checkout that was never installed has
none.  A checkout between releases carries the last release's version and
date.
"""

from __future__ import annotations

from datetime import date

# Written by scripts/release_prep.py (bump_release), with pyproject.toml's version.
VERSION = "0.87.0"

# Written by scripts/release_prep.py (bump_release); ISO 8601.
RELEASE_DATE = "2026-12-24"

# English month names, so the spelling does not follow the machine's locale.
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def release_month(iso_date: str = RELEASE_DATE) -> str:
    """Spell an ISO date as its month and year: ``"2026-11-29"`` is ``"Nov 2026"``.

    Args:
        iso_date: A ``YYYY-MM-DD`` date; this release's by default.
    """
    day = date.fromisoformat(iso_date)
    return f"{_MONTHS[day.month - 1]} {day.year}"
