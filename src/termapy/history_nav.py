"""Command history: the one reader and writer of a config's history file, and the Up/Down cursor.

Pure, no Textual.  :func:`read_history` and :func:`record_history` are the
only way any frontend reads or writes a history file -- the TUI directly,
the CLI through ``cli_prompt.PlainFileHistory`` -- so the file has one shape
whichever wrote it last: plain lines, oldest first, each distinct, the
newest :data:`HISTORY_LIMIT` of them (registry ``history-one-mechanism``).
What a person enters goes in, typed, clicked or pasted; what termapy runs
for them (the on-connect commands, a script, a button) stays out.  Each
entry is written as it is entered, the file read first, so two sessions on
one config add to it rather than the last exit winning, and a session that
dies loses nothing.

:class:`HistoryNavigator` is the TUI's browsing cursor: given the history
list and the current draft, ``up`` / ``down`` return the text to place in
the input, and it remembers where in history the user is (and the draft
they were typing before they started browsing, so walking back off the
newest entry restores it).  Kept Textual-free so the transition logic --
floor/ceiling wrapping, empty-history guard, draft save/restore -- is
unit-testable without a running UI.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from termapy.folders import ensure_folder, read_atomic, write_atomic

HISTORY_LIMIT = 200
"""How many distinct lines a config's history keeps.

Measured from session logs (decision 2026-12-04): with repeats moved to the
newest place, 30 had already lost one repeat in six on a bench device, 200
lost one in a hundred, and a deeper history recovered none.
"""


def _newest_distinct(lines: list[str]) -> list[str]:
    """``lines`` with each repeat kept only at its newest place, the newest ``HISTORY_LIMIT``, oldest first."""
    newest_first = list(dict.fromkeys(reversed(lines)))
    return newest_first[:HISTORY_LIMIT][::-1]


def read_history(path: str | Path) -> list[str]:
    """A history file's lines, oldest first; ``[]`` when unreadable.

    Never raises: a missing, unreadable or undecodable history file means
    "no history", which must not stop the app from starting.  A file
    written by hand (a test plan appended to arrow through) reads the same
    as one this module wrote: blanks dropped, repeats kept at their newest.
    """
    try:
        text = read_atomic(path).decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    return _newest_distinct([line.strip() for line in text.splitlines() if line.strip()])


def record_history(path: str | Path, lines: Iterable[str]) -> list[str]:
    """Add what a person entered to the history file; return the history as it now stands.

    The file is read first, so lines another session wrote since are kept.
    Each entered line goes in newest, a repeat moving rather than doubling;
    a blank line is skipped, and one holding line breaks becomes one line.
    The file is written whole (``folders.write_atomic``), so a reader never
    sees half of it.  One that cannot be written is not an error: history is
    a convenience, and the list returned is still the one to show.

    Args:
        path: The config's history file (``config.cfg_history_path``).
        lines: The entered lines, oldest first.

    Returns:
        The history, oldest first.
    """
    entered = [" ".join(line.splitlines()).strip() for line in lines]
    entered = [line for line in entered if line]
    history = _newest_distinct(read_history(path) + entered)
    if not entered:
        return history
    target = Path(path)
    try:
        # With no config loaded the file sits in the cfg root, which the
        # first write creates.
        ensure_folder(target.parent)
        write_atomic(target, "".join(f"{line}\n" for line in history))
    except OSError:
        pass  # non-critical file I/O: history loss is not an error
    return history


class HistoryNavigator:
    """Tracks the Up/Down browsing position through command history.

    ``_idx == -1`` means "not browsing" -- the input holds the user's live
    draft, not a recalled entry.  The first Up stashes that draft in
    ``_saved`` and jumps to the newest history entry; walking Down back off
    the newest entry restores the stashed draft and returns to not-browsing.
    """

    def __init__(self) -> None:
        self._idx: int = -1  # -1 = not browsing history
        self._saved: str = ""  # draft stashed when browsing began

    @property
    def browsing(self) -> bool:
        """True while the input shows a recalled entry, not the live draft."""
        return self._idx != -1

    def reset(self) -> None:
        """Stop browsing (e.g. after a submit, config switch, or Escape)."""
        self._idx = -1

    def up(self, history: list[str], draft: str) -> str | None:
        """Step toward older entries; return the text to show, or None.

        Returns None (caller leaves the input untouched) only when there is
        no history to browse.  The first Up stashes ``draft`` so Down can
        restore it.  At the oldest entry, further Up stays put.
        """
        if not history:
            return None
        if self._idx == -1:
            self._saved = draft
            self._idx = len(history) - 1
        elif self._idx > 0:
            self._idx -= 1
        return history[self._idx]

    def down(self, history: list[str]) -> str | None:
        """Step toward newer entries; return the text to show, or None.

        Returns None (caller leaves the input untouched) when not browsing.
        Walking down past the newest entry restores the stashed draft and
        returns to not-browsing.
        """
        if self._idx == -1:
            return None
        self._idx += 1
        if self._idx >= len(history):
            self._idx = -1
            return self._saved
        return history[self._idx]
