"""Guard each review's status ledger against hand edits and drift from the marks in its Addenda.

``scripts/sync_review_status.py`` writes ``docs/review/<review>.status.md``:
one row per graded finding, its resolution read from the ``F21 FIXED``,
``F20 PARTLY FIXED`` and ``F13 AS-IS`` marks of the dated Addenda entries.
If the sync test fails, write or fix the addendum (not the ledger) and run::

    uv run python scripts/sync_review_status.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(_SCRIPTS_DIR))

from sync_review_status import findings, main  # noqa: E402 -- path set above

pytestmark = pytest.mark.rule("review-ledger-generated")

# A review with three graded findings and Addenda that close one, half-close
# one in a later branch, and keep one as it is.
_PROBE_REVIEW = """# Probe pass

| Id | Sev | Grade | Finding | Where | Fix direction |
|---|---|---|---|---|---|
| A1 | High | Verified | The port drops a byte | `a.py` | Keep it |
| A2 | Medium | Reported | The help says two things \\| one of them false | `b.md` | Pick one |
| A3 | Low | Assessment | A name is long | `c.py` | Shorter |
| A4 | Low | Verified | Nobody has touched this | `d.py` | Later |

## Addenda

- **2026-11-27, branch `fix/a1-byte`:** A1 FIXED, and A2 PARTLY
  FIXED (one page).
- **2026-11-28, branch `fix/a2-help`:** A2 FIXED.
- **2026-11-29:** A3 AS-IS, by decision.

## Not covered
"""


def test_every_ledger_is_in_sync():
    """Each ledger matches what its review's Addenda mark."""
    assert main(["--check"]) == 0, (
        "a ledger was hand-edited or an addendum changed; run: uv run python scripts/sync_review_status.py"
    )


def test_marks_on_a_probe(tmp_path):
    """FIXED closes a finding in its branch, PARTLY FIXED stays named beside a later FIXED, AS-IS keeps the date, and no mark is open."""
    # Arrange
    review = tmp_path / "probe.md"
    review.write_text(_PROBE_REVIEW, encoding="utf-8")
    expected = {
        "A1": "closed in `fix/a1-byte`",
        "A2": "closed in `fix/a2-help` (partly in `fix/a1-byte`)",
        "A3": "as-is (2026-11-29)",
        "A4": "open",
    }

    # Act
    _, rows = findings(review)

    # Assert
    actual = {row.id: row.resolution() for row in rows}
    assert actual == expected
    assert rows[1].text == "The help says two things \\| one of them false", (
        "an escaped pipe stays inside its cell"
    )


def test_a_mark_that_names_no_finding_fails(tmp_path):
    """An addendum that marks an id the review never graded is a typo, refused rather than dropped."""
    # Arrange
    review = tmp_path / "probe.md"
    review.write_text(_PROBE_REVIEW.replace("A3 AS-IS", "A9 AS-IS"), encoding="utf-8")

    # Act / Assert
    with pytest.raises(ValueError, match="marks A9, which is no finding"):
        findings(review)
