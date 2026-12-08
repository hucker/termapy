"""The date of this termapy release, and its short spelling for people.

``scripts/release_prep.py`` writes ``RELEASE_DATE`` in the step that bumps
the version, from the same day as the CHANGELOG entry, so the version and
the date always move together (``tests/test_release_date.py`` holds them
to it).  A checkout between releases carries the last release's date
beside the last release's version.
"""

from __future__ import annotations

from datetime import date

# Written by scripts/release_prep.py (bump_release_date); ISO 8601.
RELEASE_DATE = "2026-12-07"

# English month names, so the spelling does not follow the machine's locale.
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def release_month(iso_date: str = RELEASE_DATE) -> str:
    """Spell an ISO date as its month and year: ``"2026-11-29"`` is ``"Nov 2026"``.

    Args:
        iso_date: A ``YYYY-MM-DD`` date; this release's by default.
    """
    day = date.fromisoformat(iso_date)
    return f"{_MONTHS[day.month - 1]} {day.year}"
