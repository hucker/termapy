"""Session watch: what the running termapys do, as a log line for each start, change and exit, and each line their session logs gain.

``termapy --watch sessions`` (``cli_flags.run_watch_sessions``) hands a
:class:`SessionWatch` the running sessions (``breadcrumbs.read_running``)
at every look and prints the lines it returns.  Everything it reports the
sessions have already written: a session rewrites its breadcrumb when it
starts, connects, disconnects or switches config and removes it when it
exits, and its session log (``session_log``) records what it is asked,
sends and receives.  So watching costs the sessions nothing, and the watch
writes nothing: a dead session's breadcrumb stays for ``prune_stale``.

Event markers, as ``--watch`` uses them for ports::

    ' '  a session running when the watch began, or a line from a log
    '+'  a session started
    '~'  a session's row changed: a config loaded, a port opened or
         closed, a served port's client arrived or left
    '-'  a session exited: it removed its breadcrumb
    'x'  a session died: its process is gone, its breadcrumb left behind

The CLI keeps no session log, so a CLI session shows only its events.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final

from termapy import breadcrumbs
from termapy.session_log import STATUS_MARKER, split_entry

if TYPE_CHECKING:
    from collections.abc import Iterable

    from termapy.breadcrumbs import Crumb

# The log lines shown only at --verbose: what a device answered, and
# termapy's own output, which runs to pages.  Every other marker in
# session_log's list (a line sent, an MCP request, a failure) is what a
# session does, shown at normal output.
_VERBOSE_ONLY: Final = frozenset({"<", STATUS_MARKER})

# How far back a log is read for the first lines of a session the watch
# sees start: its first commands, never a day's log.
_LOOK_BACK_BYTES: Final = 64 * 1024

# A session's row, in order.  Each column grows to its widest cell and never
# shrinks, so the rows line up for the whole watch.
_COLUMNS: Final = ("pid", "mode", "config", "port", "settings", "address")


def _cells(crumb: Crumb) -> tuple[str, ...]:
    """A session's row: PID, mode, config, open port, its settings, and where a server answers."""
    return (
        str(crumb.pid),
        crumb.frontend,
        crumb.config_name or "-",
        crumb.open_port or "-",
        crumb.settings,
        breadcrumbs.address_cell(breadcrumbs.session_record(crumb)),
    )


def _key(crumb: Crumb) -> tuple[int, str]:
    """One process: its PID and start token, since the OS reuses a PID."""
    return crumb.pid, crumb.token


def _start_offset(path: Path, since: str | None) -> int:
    """Where to start reading ``path``: its first line stamped at or after ``since``, else its end.

    Looks back at most ``_LOOK_BACK_BYTES``.  A line still being written is
    not a line yet, so the end is the end of the last whole one.  A file
    not there yet starts at 0: everything it will hold is new.

    Args:
        path: The session log.
        since: ``YYYY-mm-dd HH:MM:SS``; None for the end.
    """
    try:
        with path.open("rb") as fh:
            size = fh.seek(0, os.SEEK_END)
            start = max(0, size - _LOOK_BACK_BYTES)
            fh.seek(start)
            data = fh.read()
    except OSError:
        return 0
    if start > 0:
        cut = data.find(b"\n") + 1  # past the line the look back cut into
        if cut == 0:
            return size
        data, start = data[cut:], start + cut
    position = start
    for piece in data.split(b"\n")[:-1]:
        entry = split_entry(piece.decode("utf-8", errors="replace"))
        if since is not None and entry is not None and entry[0] >= since:
            return position
        position += len(piece) + 1
    return position


def _read_lines(path: Path, offset: int) -> tuple[list[str], int]:
    """The whole lines ``path`` holds past ``offset``, and the offset past them.

    A line still being written waits for the next look.  A file shorter than
    ``offset`` was replaced, so it is read from its start.
    """
    try:
        with path.open("rb") as fh:
            if fh.seek(0, os.SEEK_END) < offset:
                offset = 0
            fh.seek(offset)
            data = fh.read()
    except OSError:
        return [], offset
    end = data.rfind(b"\n") + 1
    return data[:end].decode("utf-8", errors="replace").splitlines(), offset + end


class SessionWatch:
    """What changed among the running termapys since the last look, as log lines.

    Holds what one watch has seen: the sessions at the last look, how far
    each session log has been read, and each column's width.
    """

    def __init__(self, level: str = "normal") -> None:
        """Start with nothing seen.

        Args:
            level: The output level.  ``quiet`` and ``silent`` show the
                sessions' events alone; ``normal`` adds the lines their logs
                gain, all but the replies and output; ``verbose`` adds those.
        """
        self._logs = level not in ("quiet", "silent")
        self._everything = level == "verbose"
        self._sessions: dict[tuple[int, str], Crumb] = {}
        self._offsets: dict[str, int] = {}
        self._widths = dict.fromkeys(_COLUMNS, 0)
        self._since = ""

    def baseline(self, crumbs: Iterable[Crumb]) -> list[str]:
        """The banner and a row for each session running now, whose logs are read from their end."""
        now = datetime.now()
        self._since = now.strftime("%Y-%m-%d %H:%M:%S")
        clock = now.strftime("%H:%M:%S")
        self._sessions = {_key(crumb): crumb for crumb in crumbs}
        self._grow(self._sessions.values())
        lines = [f"[{clock}] monitoring {len(self._sessions)} termapy session(s); Ctrl+C to exit"]
        for crumb in self._sessions.values():
            if crumb.log and crumb.log not in self._offsets:
                self._offsets[crumb.log] = _start_offset(Path(crumb.log), None)
            lines.append(self._line(clock, " ", _cells(crumb)))
        return lines

    def poll(self, crumbs: Iterable[Crumb]) -> list[str]:
        """The lines for what changed since the last look: the events, and what the logs gained."""
        clock = datetime.now().strftime("%H:%M:%S")
        current = {_key(crumb): crumb for crumb in crumbs}
        self._grow(current.values())
        lines: list[str] = []
        for key, crumb in current.items():
            before = self._sessions.get(key)
            if before is None:
                lines.append(self._line(clock, "+", _cells(crumb)))
            elif _cells(before) != _cells(crumb):
                lines.append(self._line(clock, "~", _cells(crumb)))
            lines.extend(self._log_lines(clock, crumb))
        for key, crumb in self._sessions.items():
            if key not in current:
                # Its last lines first: what it did before it went.
                lines.extend(self._log_lines(clock, crumb))
                died = breadcrumbs.left_behind(crumb)
                ended = "died" if died else "exited"
                lines.append(self._line(clock, "x" if died else "-", (*_cells(crumb)[:3], ended)))
        self._sessions = current
        return lines

    def _log_lines(self, clock: str, crumb: Crumb) -> list[str]:
        """The lines ``crumb``'s session log gained since the last look, as the level shows them.

        A log first named after the watch began (a session that started, or
        switched config) is read from the first line stamped since both the
        session and the watch began, so its first commands are not lost to
        the time between looks.
        """
        if not self._logs or not crumb.log:
            return []
        if crumb.log not in self._offsets:
            since = max(crumb.started.replace("T", " "), self._since)
            self._offsets[crumb.log] = _start_offset(Path(crumb.log), since)
        texts, self._offsets[crumb.log] = _read_lines(Path(crumb.log), self._offsets[crumb.log])
        who = _cells(crumb)[:3]
        lines = []
        for text in texts:
            entry = split_entry(text)
            if entry is None:
                # The rest of an entry whose text held a newline: verbose only.
                if self._everything:
                    lines.append(self._line(clock, " ", (*who, text)))
                continue
            stamp, marker, said = entry
            if self._everything or marker not in _VERBOSE_ONLY:
                lines.append(self._line(stamp[11:19] or clock, " ", (*who, f"{marker} {said}")))
        return lines

    def _grow(self, crumbs: Iterable[Crumb]) -> None:
        """Widen each column to the widest of ``crumbs``' cells."""
        for crumb in crumbs:
            for name, cell in zip(_COLUMNS, _cells(crumb), strict=True):
                self._widths[name] = max(self._widths[name], len(cell))

    def _line(self, clock: str, event: str, cells: tuple[str, ...]) -> str:
        """One line: the time, the event marker, then the cells, each padded to its column.

        What a log said, or how a session ended, is the fourth cell, in the
        port column's place.
        """
        padded = [cells[0].rjust(self._widths["pid"])]
        for name, cell in zip(_COLUMNS[1:], cells[1:], strict=False):
            padded.append(cell.ljust(self._widths[name]))
        return f"[{clock}] {event}  {'  '.join(padded)}".rstrip()
