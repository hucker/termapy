"""The revision and build id each board's shipped firmware has: the record the revision guard reads.

A board's ``build`` answers its build id, a hash of its files, and its
revision and date, which are its profile's ``profile_revision`` and
``profile_date``: the revision is what a person remembers.  So a change to
a board's firmware raises its revision.  ``board_builds.json`` records each
board's revision and build id; ``test_boards.py``'s revision guard fails
when a build id moved and its revision did not.

After raising a board's ``profile_revision`` (and ``profile_date``), record
the new builds with ``uv run python tests/board_builds.py``.  It refuses a
board whose build id changed while its revision stayed.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from termapy.boards import BOARDS, build_id, profile_revision_in, profile_source

RECORD = Path(__file__).with_name("board_builds.json")


def current() -> dict[str, dict[str, str]]:
    """Each board's revision and build id, as the files in the checkout give them."""
    return {
        board.name: {
            "rev": profile_revision_in(profile_source(board).read_bytes()),
            "build": build_id(board),
        }
        for board in BOARDS
    }


def read_record() -> dict[str, dict[str, str]]:
    """The revisions and build ids last recorded, from ``board_builds.json``."""
    return json.loads(RECORD.read_text(encoding="utf-8"))


def moved_alone(record: dict[str, dict[str, str]], now: dict[str, dict[str, str]]) -> list[str]:
    """The boards in both whose build id changed while their revision stayed, in ``now``'s order."""
    return [
        name
        for name, facts in now.items()
        if name in record
        and facts["build"] != record[name]["build"]
        and facts["rev"] == record[name]["rev"]
    ]


def main() -> int:
    """Record every board's revision and build id, unless one changed its build without its revision."""
    now = current()
    stale = moved_alone(read_record(), now)
    if stale:
        for name in stale:
            print(
                f"{name}: its firmware changed; raise profile_revision in src/termapy/boards/{name}/profile.json"
            )
        return 1
    RECORD.write_text(json.dumps(now, indent=2) + "\n", encoding="utf-8")
    print(f"Recorded {len(now)} boards in {RECORD.name}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
