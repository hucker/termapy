"""Print-and-exit handlers for termapy's CLI flags.

Every function here is the implementation of one ``termapy --<flag>``
command.  Each one writes plain text to stdout, never touches Textual
or the TUI infrastructure, and exits the process with status 0 on
success or 1 on a named failure.

Architectural constraint: **this module must not import Textual, Rich,
prompt-toolkit, or any other UI framework.**  The entry point
(``termapy.entry``) dispatches to these helpers *before* any TUI-or-
REPL imports fire, so ``termapy --ports`` stays fast and small even on
a machine where importing Textual costs ~300 ms.  The flags load no
``frist``; ``--info`` alone loads Rich, to flatten the ``/port.chip`` page to plain text.
**Enforced by ``tests/test_cli.py::TestPathsStayLight`` (registry
``flag-paths-light``)**, which runs each flag and checks what loaded.

Available flags:

    --info [PORT]      full multi-line chip dump (reuses /port.info)
    --ports [PORT]     one-line-per-port picker-style table
    --watch            poll 5 Hz, print events on presence/in-use/SN change
    --watch sessions   the same for running termapys, and their logs' lines
    --check            validate config, print JSON status
    --new NAME PORT .. create a config, then hand it back to main()
    PORT -e TEXT       send TEXT to the device and print its reply, raw

Signatures are intentionally uniform: ``run_*(opts) -> None`` where
``opts`` is the mode's record from ``cli_modes`` (``PortsArgs``), holding
exactly the options the mode takes, never the parsed namespace, which
only ``entry``, ``cli_modes`` and ``answer_startup_failure`` see.  Each
calls ``sys.exit(...)``
directly rather than returning a status code so callers never have to
remember to propagate the exit.  A run that cannot start, here or in
``entry`` and ``cli``, ends through ``fail_startup``: a ``StartupFailure``
that ``entry.main`` answers with a ``-e ... --json`` run's envelope.

The port-facing handlers additionally accept a keyword-only ``source``
that is forwarded to port discovery unchanged -- see
``port_control.resolve_port_source``.  Nothing on the command line sets
it; it exists so a caller can drive one of these handlers against a
known fleet without owning the machine's real ports.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable, Iterable, Sequence
    from pathlib import Path
    from typing import Any, NoReturn

    from rich.console import Console

    from termapy.breadcrumbs import Crumb
    from termapy.cli_modes import (
        AliveArgs,
        CheckArgs,
        InfoArgs,
        PortsArgs,
        ServeArgs,
        StopArgs,
        UsbArgs,
        VersionArgs,
        WatchPortsArgs,
        WatchSessionsArgs,
    )
    from termapy.plugins.views import Piece
    from termapy.port_control import ChipFacts, PortSource
    from termapy.usb_tree import UsbSource


# ─────────────────────────────────────────────────────────────────────────────
# --info: the existing verbose per-port dump
# ─────────────────────────────────────────────────────────────────────────────


def run_info(opts: InfoArgs, *, source: PortSource | None = None) -> None:
    """Print serial port chip info to stdout and exit.

    Calls ``port_control.chip_info()`` directly -- the underlying
    function uses pyserial's ``comports()`` and works without any
    config or open Serial object.

    The page is the one ``/port.chip`` shows, flattened to plain text
    because stdout output is intended for piping to grep/awk/jq, not for
    terminal rendering.  Run termapy interactively and use
    ``/port.chip`` if you want colored output.

    Exits with status 0 if at least one port matched and was printed,
    or 1 if the named port wasn't found or no ports are connected.  With
    ``--json`` the page is its record, the ``data`` of ``/port.chip --json``,
    and a problem goes to stderr so stdout stays JSON.
    """
    from termapy import port_control
    from termapy.markup import markup_to_plain
    from termapy.plugins import RecordView

    report = port_control.chip_info(opts.info, current_port="", source=source)
    if report.problem is not None:
        wants_json = opts.json
        print(report.problem[0], file=sys.stderr if wants_json else sys.stdout)
        sys.exit(1)
    if opts.json:
        print(json.dumps(report.data, indent=2))
        sys.exit(0)
    for line in RecordView(report.items).lines():
        print(markup_to_plain(line))
    sys.exit(0)


# ─────────────────────────────────────────────────────────────────────────────
# --ports: one-line-per-port table
# ─────────────────────────────────────────────────────────────────────────────


# Fallback row width when stdout isn't a TTY (piped to a file or
# through grep).  A table's drop-cascade shouldn't kick in for piped
# output -- scripts expect all columns -- so we give it enough budget
# that natural widths always win.
_PIPED_ROW_WIDTH = 200


def _table_row_width() -> int:
    """Return the row budget for a table a flag prints (--ports, --alive).

    Uses the real terminal width when stdout is a TTY so the
    drop-cascade can hide less-important columns (for --ports: speed,
    chip, vid_pid, in that priority order) when the user's terminal is
    narrower than the natural row width.  Falls back to a wide
    budget when output is piped -- scripts expect every column.

    ``COLUMNS`` first, then the terminal, as ``shutil.get_terminal_size``
    reads them, without importing ``shutil``, which loads bz2, lzma and
    zstd (review 2026-11-26, E9).
    """
    if not sys.stdout.isatty():
        return _PIPED_ROW_WIDTH
    columns = os.environ.get("COLUMNS", "")
    if columns.isdigit() and int(columns) > 0:
        return int(columns)
    try:
        return os.get_terminal_size(sys.stdout.fileno()).columns or 80
    except (OSError, ValueError):
        return 80


def run_ports(opts: PortsArgs, *, source: PortSource | None = None) -> None:
    """List serial ports one line per port and exit.

    ``/port.list``'s twin (review 2026-11-26, E12): the same ports
    (``port_control.list_port_facts``), so the same gather, which opens no
    port, and the same filter, a pattern matched against every field
    (``port_control.ports_matching``: ``--ports FTDI``, ``--ports
    Microchip``, a serial number); bare (``"*"``, the argparse ``const``)
    lists every port.  Output is ``/port.list``'s table below its title
    (``port_format.port_table_lines``: PORT / MFG / DESCRIPTION / CHIP /
    SPEED / VID:PID / SN / DRIVER ...), each port's name in its holder's
    color at a terminal, or with ``--json`` the records ``/port.list
    --json`` carries as its ``data``.  Row width adapts to the real
    terminal when run interactively so low-priority columns drop before
    the row wraps; piped, a wide budget keeps every column.

    Exits 0, as the command succeeds: a filter matching nothing is an empty
    answer, never a failure (registry ``name-one-matcher``).
    """
    from termapy import port_control
    from termapy.port_format import facts_to_json_record, port_table_lines

    pattern = "" if opts.ports in (None, "*") else opts.ports
    facts_list = port_control.list_port_facts(pattern, source=source)
    # On stderr, so --json stays one JSON document.
    note = port_control.ports_note()
    if note:
        print(f"termapy: ports {note}", file=sys.stderr)

    if opts.json:
        print(json.dumps([facts_to_json_record(fact) for fact in facts_list], indent=2))
        sys.exit(0)

    if not facts_list:
        print("(no ports found)")
        sys.exit(0)
    lines = port_table_lines(facts_list, _table_row_width())
    if sys.stdout.isatty() and not opts.no_color:
        # A piece with no style of its own takes its line's (the dim header).
        print_styled(
            [piece._replace(style=piece.style or color) for piece in pieces]
            for pieces, color in lines
        )
    else:
        for pieces, _color in lines:
            print("".join(piece.text for piece in pieces))
    sys.exit(0)


# ─────────────────────────────────────────────────────────────────────────────
# --watch: poll 5 Hz, print changes
# ─────────────────────────────────────────────────────────────────────────────


# 200 ms = 5 Hz polling.  Below the ~250 ms human perceptual threshold
# for plug events, so the response feels instant.  Watch uses the
# fast-gather path (skips _check_in_use, which costs ~250 ms per port
# on Windows) so the poll loop doesn't scale linearly with port count.
# CPU during a watch session is ~3% on a typical laptop; tightening
# below 100 ms doesn't help because comports() itself is ~5 ms and the
# perceived gain is zero for human consumers.
_WATCH_INTERVAL_S = 0.2

# Column widths for --watch log lines, so rows line up column-for-column
# across the whole run (a log shouldn't re-layout mid-stream).  The
# text columns -- port, mfg, description, chip -- are floors that each
# watch session grows to its fleet's longest cell (``_watch_widths``):
# until 2026-10-31 a chip name longer than its fixed width (the Pico and
# Espressif rows) pushed the rest of its row out of line.
#
# Column 1 is a single-char event marker: ``+`` added, ``-`` removed,
# ``~`` changed, blank for baseline and open/close transitions.  The
# state column (``open``/``closed``) carries the open/close signal on
# its own line -- no verb needed.
_WATCH_WIDTHS = {
    "marker": 1,  # '+' / '-' / '~' / ' '
    # "port" is NOT here: device-name length is the one platform-shaped
    # column (COMxxx on Windows vs /dev/cu.Bluetooth-Incoming-Port on
    # macOS), so its width is computed per watch session by
    # ``_watch_port_width`` -- a platform floor grown to the initial
    # fleet's longest name -- and threaded through the formatters.
    "state": 6,  # closed / open (matches pyserial's is_open)
    "mfg": 9,  # floor: Microchip, Espressif, Parallels, SparkFun, ...
    "description": 18,  # floor: "USB Serial Device" = 17
    "chip": 32,  # floor: "FTDI FT230X / FT231X / FT234XD" = 30
    "speed": 10,  # "Full-Speed" / "High-Speed"
    "vid_pid": 9,  # 0403:6001
    "sn": 20,  # "020026702RYN040952" = 18
}


def _watch_port_width(devices: Iterable[str], floor: int | None = None) -> int:
    """Port-column width for one watch session.

    A platform floor -- 6 on Windows (``COMxxx``) and 24 on POSIX (the
    short name of ``/dev/cu.Bluetooth-Incoming-Port`` is 23) -- grown to the
    longest name shown in the fleet.  ``run_watch`` re-evaluates this every
    poll and keeps the running max (grow-only), so a longer late
    arrival bumps the column once and every FUTURE row aligns; rows
    printed before the bump keep their old offsets -- watch is an
    append-only log, and a printed row can never be re-rendered.
    Never shrinks, so no flapping.

    Args:
        devices: Device names present at watch start.
        floor: Minimum width; defaults from the platform.

    Returns:
        Column width in characters.
    """
    if floor is None:
        floor = 6 if sys.platform == "win32" else 24
    return max([floor] + [len(device) for device in devices])


# The watch columns whose width follows the fleet, beside the port.
_WATCH_GROWN = ("mfg", "description", "chip")


def _watch_widths(
    fleet: Iterable[ChipFacts], start: dict[str, int] | None = None
) -> dict[str, int]:
    """Column widths for one watch session, grown to fit ``fleet``.

    The port column grows as ``_watch_port_width`` describes, and the
    mfg, description and chip columns the same way, from their
    ``_WATCH_WIDTHS`` floors: grow-only, so a longer late arrival bumps
    a column once and every later row aligns.

    Args:
        fleet: The ``ChipFacts`` present now.
        start: The session's widths so far; None at watch start.

    Returns:
        A width for every column, ``port`` included.
    """
    fleet = list(fleet)
    widths = dict(start) if start else dict(_WATCH_WIDTHS)
    from termapy.port_control import port_short_name

    widths["port"] = _watch_port_width(
        [port_short_name(facts.device or "-") for facts in fleet], floor=widths.get("port")
    )
    cells = [_watch_cells(facts) for facts in fleet]
    for column in _WATCH_GROWN:
        widths[column] = max([widths[column]] + [len(cell[column]) for cell in cells])
    return widths


def run_usb(opts: UsbArgs, *, source: UsbSource | None = None) -> None:
    """Print the whole USB tree to stdout and exit.

    Every hub, device and interface as physically connected, with the
    nodes that carry a serial port marked.  This is the counterpart to
    ``--ports``, which shows only serial ports and deliberately keeps it
    that way -- a listing that included keyboards would stop being a
    port listing.

    ``--json`` emits the same tree as nested records instead.  At a
    terminal the serial-port rows are colored as ``/port.usb`` colors
    them; piped, or with ``--no-color``, the text is plain.

    Exits 0 when at least one device was found, 1 when the bus is empty
    or the platform has no backend.

    Args:
        opts: ``--usb``'s options: ``json`` and ``no_color``.
        source: Callable returning UsbRecords, used instead of
            enumerating.  Nothing on the command line sets it.
    """
    from termapy.usb_tree import (
        UnsupportedPlatform,
        gather_usb_tree,
        render_tree,
        render_tree_pieces,
        to_json_records,
    )

    try:
        roots = gather_usb_tree(source=source)
    except UnsupportedPlatform as exc:
        print(f"termapy: {exc}", file=sys.stderr)
        sys.exit(1)

    if opts.json:
        print(json.dumps(to_json_records(roots), indent=2))
        sys.exit(0 if roots else 1)

    if sys.stdout.isatty() and not opts.no_color:
        print_styled(render_tree_pieces(roots))
    else:
        for line in render_tree(roots):
            print(line)
    sys.exit(0 if roots else 1)


def print_styled(lines: Iterable[list[Piece]], console: Console | None = None) -> None:
    """Print lines of pieces in their styles to a terminal.

    Rich is imported here, not at the top: a print-and-exit flag loads it
    only when its output is a terminal it colors, so piped output stays as
    light as before (registry ``flag-paths-light``).  Rich honors
    ``NO_COLOR`` (dropping color, keeping bold) and an older Windows
    console by itself.

    Args:
        lines: One list of pieces per line (``usb_tree.render_tree_pieces``).
        console: Where to print; a new stdout console when None.
    """
    from rich.console import Console

    from termapy.plugins.views import pieces_markup

    console = Console(soft_wrap=True) if console is None else console
    for pieces in lines:
        # No highlighter: only the pieces' own styles, never Rich's guesses
        # (it would bold every number in a hub path).
        console.print(pieces_markup(pieces), highlight=False)


def run_watch(opts: WatchPortsArgs, *, source: PortSource | None = None) -> None:
    """Monitor serial ports and print changes as log lines.  Ctrl+C to exit.

    Output is a uniform log: every line begins with ``[HH:MM:SS]`` and
    a one-char event marker, followed by the picker column schema
    (port, state, mfg, description, chip, speed, vid_pid, sn).

    Event markers::

        ' '  baseline snapshot or open/close transition (state column
             carries the change)
        '+'  port appeared (new plug-in); followed on the next line by
             a blank-marker state row showing the details
        '-'  port disappeared (unplug); sparse line -- no state row
             follows because the port's data is gone
        '~'  serial number or VID:PID changed on an existing port;
             full state row on the same line

    Returns via ``sys.exit(0)`` on KeyboardInterrupt so the process
    ends cleanly without a traceback.  Output width is ~140 cols and
    does not fit to the terminal; pipe to a file or use ``less -S``
    on narrow terminals.
    """
    from termapy import port_control

    # In-use monitoring is the point of --watch (seeing a port get claimed
    # by, e.g., an MCP server with no visible terminal).  On POSIX the probe
    # is non-invasive (lsof) and safe to run every tick, so populate in_use
    # and the state column works.  On Windows the only probe is an actual
    # open, which at 5 Hz would strobe DTR on every auto-reset board -- so
    # there we stay fast (presence + identity only; state column shows '-').
    watch_fast = sys.platform == "win32"

    banner_ts = datetime.now().strftime("%H:%M:%S")
    # ``device`` is Optional on ChipFacts (dataclass default), but every
    # gather path sets it -- pyserial's ListPortInfo.device, the loopback
    # record, the demo fleet.  Filtering keeps the snapshot keys ``str`` so
    # the sorts below can't hit None < str, and drops nothing real: a port
    # with no device name has nothing to key, display, or diff on.
    initial = {
        f.device: f
        for f in port_control._gather_all_chip_facts(fast=watch_fast, source=source)
        if f.device is not None
    }
    note = " (in-use not shown on Windows)" if watch_fast else ""
    print(f"[{banner_ts}] monitoring {len(initial)} port(s); Ctrl+C to exit{note}")
    widths = _watch_widths(initial.values())
    for device in sorted(initial):
        print(_format_state_line(" ", initial[device], widths))

    previous = initial
    try:
        while True:
            time.sleep(_WATCH_INTERVAL_S)
            current = {
                f.device: f
                for f in port_control._gather_all_chip_facts(fast=watch_fast, source=source)
                if f.device is not None
            }
            # Grow-only: a longer cell than anything seen so far bumps
            # its column so every FUTURE row aligns.  The one visible
            # seam at the growth moment beats the alternative -- that
            # port's rows overflowing forever.  Never shrinks, so no
            # flapping.
            widths = _watch_widths(current.values(), start=widths)
            _emit_diff(previous, current, widths)
            previous = current
    except KeyboardInterrupt:
        print()  # clean newline after ^C
        sys.exit(0)


def _watch_cells(facts: ChipFacts) -> dict[str, str]:
    """The text of each watch column for one port, before padding.

    The one place a cell's text is decided, so ``_watch_widths`` measures
    exactly what ``_format_state_line`` prints.
    """
    from termapy.port_control import port_short_name
    from termapy.usb import mfg as _mfg_alias

    description = (facts.description or "-").strip() or "-"
    # Strip trailing "(COMx)" clutter that pyserial sometimes appends.
    device = facts.device or "-"
    if description.endswith(f"({device})"):
        description = description[: -(len(device) + 3)].rstrip() or "-"
    return {
        "port": port_short_name(device),
        "state": _state_of(facts),
        "mfg": _mfg_alias(facts.manufacturer) or "-",
        "description": description,
        "chip": facts.chip or "-",
        "speed": facts.speed or "-",
        "vid_pid": facts.vid_pid or "-",
        "sn": facts.serial_number or "-",
    }


# The columns of a state line, left to right, after the marker.
_WATCH_COLUMNS = ("port", "state", "mfg", "description", "chip", "speed", "vid_pid", "sn")


def _format_state_line(marker: str, facts: ChipFacts, widths: dict[str, int]) -> str:
    """Format a full ``[time] <marker> <port> <state> <chip data...>`` line.

    Used for baseline rows, open/close transitions, post-``+`` detail
    rows, and ``~`` change rows.  ``marker`` should be a single char:
    ``' '`` (no event), ``'+'``, ``'-'``, or ``'~'``.  ``widths`` is the
    session's column widths from ``_watch_widths``.
    """
    ts = datetime.now().strftime("%H:%M:%S")
    cells = _watch_cells(facts)
    padded = "  ".join(f"{cells[column]:<{widths[column]}}" for column in _WATCH_COLUMNS)
    return f"[{ts}] {marker:<{widths['marker']}}  {padded}"


def _format_marker_line(marker: str, device: str, widths: dict[str, int]) -> str:
    """Format a sparse ``[time] <marker>  <port>`` line.

    Used for ``-`` removals and the first line of a two-line ``+``
    sequence.  Only the timestamp, marker, and port name are known.
    """
    ts = datetime.now().strftime("%H:%M:%S")
    from termapy.port_control import port_short_name

    return f"[{ts}] {marker:<{widths['marker']}}  {port_short_name(device):<{widths['port']}}"


def _state_of(facts: ChipFacts) -> str:
    """Return ``open`` / ``closed`` / ``-`` for the state column.

    Matches pyserial's ``serial.Serial.is_open`` terminology.  ``open``
    means some process (possibly termapy itself) has the port open;
    ``-`` means the in-use state wasn't gathered (fast-gather path used
    by ``--watch`` skips ``_check_in_use`` so the poll loop stays fast).
    """
    if facts.in_use is None:
        return "-"
    return "open" if facts.in_use else "closed"


def _emit_diff(
    previous: dict[str, ChipFacts],
    current: dict[str, ChipFacts],
    widths: dict[str, int],
) -> None:
    """Print log lines for changes between two snapshots.

    Emits four kinds of event:
      - Port added (present in current, not in previous): two lines --
        a sparse ``+`` marker line, then a blank-marker state row.
      - Port removed (present in previous, not in current): one sparse
        ``-`` marker line (no state row -- port data is gone).
      - Open/close transition (``is_open`` flipped): one blank-marker
        state row; the state column shows the new value.
      - Serial-number or VID:PID changed (rare; chip re-EEPROM'd while
        plugged in): one ``~`` state row with the new data.
    """
    for device, facts in sorted(current.items()):
        if device not in previous:
            print(_format_marker_line("+", device, widths))
            print(_format_state_line(" ", facts, widths))

    for device in sorted(previous):
        if device not in current:
            print(_format_marker_line("-", device, widths))

    for device in sorted(set(previous) & set(current)):
        old, new = previous[device], current[device]
        if _state_of(old) != _state_of(new):
            print(_format_state_line(" ", new, widths))
        if (old.serial_number or "") != (new.serial_number or "") or (
            (old.vid_pid or "") != (new.vid_pid or "")
        ):
            print(_format_state_line("~", new, widths))


# ─────────────────────────────────────────────────────────────────────────────
# --check: config JSON validation
# ─────────────────────────────────────────────────────────────────────────────


def run_check(opts: CheckArgs) -> None:
    """Validate config and print JSON result to stdout (no TUI).

    Read as a load reads it and upgraded in memory (``config.check_config``),
    so it answers for the config a load would see; nothing is written.
    """
    from termapy.config import check_config
    from termapy.config_resolve import find_config, resolve_config

    # Resolve config: a name, a folder or a path, as every launch reads one
    # (review 2026-11-26, E18: --check opened the name as a path).
    if opts.config:
        resolved = resolve_config(opts.config)
        if resolved is None:
            print(
                json.dumps(
                    {"status": "error", "message": f"Config not found: {opts.config}"}, indent=2
                )
            )
            sys.exit(1)
        config_path = resolved
    else:
        found, _ = find_config()
        if not found:
            print(
                "termapy: no config found. Use --cfg-dir or specify a config.",
                file=sys.stderr,
            )
            sys.exit(1)
        config_path = found

    # A templated boolean is read with the vocabulary here as at load, so
    # --check neither warns "got str" on one nor passes a value a load
    # would refuse.
    try:
        warnings = check_config(config_path)
    except (OSError, ValueError) as e:
        result = {"status": "error", "message": str(e)}
        print(json.dumps(result, indent=2))
        sys.exit(1)

    if warnings:
        result = {"status": "warn", "warnings": warnings}
    else:
        result = {"status": "ok"}
    print(json.dumps(result, indent=2))
    sys.exit(0)


# ─────────────────────────────────────────────────────────────────────────────
# --new: create a config from one line, then run it
# ─────────────────────────────────────────────────────────────────────────────


def _print_sessions(crumbs: Iterable[Crumb]) -> None:
    """Print running termapys as ``/app.alive`` shows them: one table, ``breadcrumbs``'."""
    from termapy import breadcrumbs
    from termapy.plugins.views import TableView

    records = tuple(breadcrumbs.session_record(crumb) for crumb in crumbs)
    view = TableView(breadcrumbs.SESSIONS_TITLE, "session", breadcrumbs.session_columns(), records)
    for text, _color in view.lines(_table_row_width()):
        print(text)


def run_version(opts: VersionArgs) -> NoReturn:
    """``--version``: print the installed version and its release month, exit 0; a record with ``--json``.

    The text is ``termapy 0.83.0 (Nov 2026)``; ``--json`` gives
    ``{"version": ..., "released": "2026-11-29"}``, the date in ISO form.
    Both come from ``termapy.release``, never the package's metadata
    (registry ``version-one-constant``).
    """
    from termapy.release import RELEASE_DATE, VERSION, release_month

    if opts.json:
        print(json.dumps({"version": VERSION, "released": RELEASE_DATE}))
    else:
        print(f"termapy {VERSION} ({release_month()})")
    sys.exit(0)


def run_alive(opts: AliveArgs) -> NoReturn:
    """``--alive``: list the termapys running on this machine, as ``/app.alive`` does, and exit 0.

    A running termapy is found by the breadcrumb it leaves, so one started
    before breadcrumbs existed is not seen.  With ``--json`` the answer is
    the session records, ``/app.alive --json``'s ``data``, an empty list
    when none runs.
    """
    from termapy import breadcrumbs

    running = breadcrumbs.read_running()
    if opts.json:
        print(json.dumps([breadcrumbs.session_record(crumb) for crumb in running], indent=2))
        sys.exit(0)
    if not running:
        print("No termapy is running.")
    else:
        _print_sessions(running)
    sys.exit(0)


def run_watch_sessions(opts: WatchSessionsArgs) -> None:
    """``--watch sessions``: print what the running termapys do as log lines.  Ctrl+C to exit.

    A row for each session at the start, then one for each start, change
    and exit, and the lines each session log gains (``SessionWatch``):
    ``--quiet`` the events alone, ``--verbose`` the replies and output too.
    Reads the breadcrumbs at the port watch's rate and writes nothing.
    """
    from termapy import breadcrumbs
    from termapy.session_watch import SessionWatch

    watch = SessionWatch(opts.output_level or "normal")
    try:
        for line in watch.baseline(breadcrumbs.read_running()):
            print(line, flush=True)
        while True:
            time.sleep(_WATCH_INTERVAL_S)
            for line in watch.poll(breadcrumbs.read_running()):
                print(line, flush=True)
    except KeyboardInterrupt:
        print()  # clean newline after ^C
        sys.exit(0)


def run_stop(opts: StopArgs, *, confirm: Callable[[str], bool]) -> None:
    """``--stop``: stop the termapys a target picks, or, bare, list them as ``--alive`` does.

    Bare ``--stop`` lists them and changes nothing.  ``--stop all``, a PID, a
    port (``COM3``) or a config name lists the ones it picks, asks, and stops
    them (``breadcrumbs.stop_sessions``: each is asked to leave, and one
    still running after the grace period is named with the command that
    ends it, and left running).  A running
    termapy is found by the
    breadcrumb it leaves, so one started before breadcrumbs existed is not
    seen.  Exits 0 when nothing picked is left running, including when
    nothing was running; 1 when the target picks nothing, the answer is no,
    or a process would not stop.

    ``timeout=DUR`` beside the target sets how long to wait for the
    sessions to leave, as on ``/app.stop`` (default ``STOP_GRACE_S``).

    Args:
        opts: ``--stop``'s options: ``stop``, the words after the flag,
            ``()`` when bare.
        confirm: Asks the yes/no question (``confirm_on_stdin`` at a terminal).
    """
    from termapy import breadcrumbs
    from termapy.scripting import parse_duration

    words = list(opts.stop)
    timeout = breadcrumbs.STOP_GRACE_S
    for word in [word for word in words if word.casefold().startswith("timeout=")]:
        words.remove(word)
        try:
            timeout = parse_duration(word.partition("=")[2])
        except ValueError:
            print(f"termapy: Invalid timeout: {word.partition('=')[2]}", file=sys.stderr)
            sys.exit(1)
    if len(words) > 1:
        print(f"termapy: --stop takes one target, got {' '.join(words)}", file=sys.stderr)
        sys.exit(1)
    target = words[0] if words else ""
    if not target:
        from termapy.cli_modes import AliveArgs

        run_alive(AliveArgs())
    if target.casefold() == "me":
        print(
            "termapy: --stop me means the session it is typed in, and a command line is "
            "not a session: type app.stop me in the session you mean",
            file=sys.stderr,
        )
        sys.exit(1)
    running = breadcrumbs.read_running()
    if not running:
        print("No termapy is running.")
        sys.exit(0)
    breadcrumbs.prune_stale()
    picked = breadcrumbs.select(running, target)
    if not picked:
        print(
            f"termapy: no running termapy matches {target}{breadcrumbs.suggest(running, target)}",
            file=sys.stderr,
        )
        sys.exit(1)
    _print_sessions(picked)
    noun = "process" if len(picked) == 1 else "processes"
    if not confirm(f"Stop {len(picked)} termapy {noun}?"):
        print("Nothing stopped.")
        sys.exit(1)
    print(f"Asking {len(picked)} termapy {noun} to leave...")
    outcome = breadcrumbs.stop_sessions(picked, grace_s=timeout)
    for line in outcome.stopped_lines():
        print(line)
    for line in outcome.refused_lines():
        print(f"termapy: {line}", file=sys.stderr)
    sys.exit(1 if outcome.refused else 0)


def _serve_needs_ports() -> str:
    """``--serve``'s usage error with no port named: the ports there are to pick from."""
    from termapy.port_control import port_short_name, system_ports

    names = [
        port_short_name(port.device) for port in sorted(system_ports(), key=lambda p: p.device)
    ]
    listed = ", ".join(names) if names else "none is plugged in"
    return (
        f"--serve needs a port to share: {listed} (termapy --ports says which is which), "
        "or DEMO, the simulator"
    )


def _serve_needs_listen(entries: Sequence[str]) -> str:
    """``--serve``'s usage error with no ``--listen``: this machine's addresses to pick from.

    termapy never guesses the address (``port_server.listen_choices``): the
    person serving names it, and this shows them the candidates.
    """
    from termapy.port_server import listen_choices

    choices = listen_choices()
    width = max(len(address) for address, _ in choices)
    rows = [f"  --listen {address:<{width}}  {note}".rstrip() for address, note in choices]
    example = choices[1][0] if len(choices) > 1 else choices[0][0]
    return "\n".join(
        [
            "--serve needs --listen, the address clients connect to:",
            *rows,
            f"e.g. termapy --serve {' '.join(entries)} --listen {example}",
            "There is no login: anyone who can reach the address can drive the port.",
        ]
    )


def run_serve(opts: ServeArgs, *, usage_error: Callable[[str], NoReturn]) -> NoReturn:
    """``--serve``: share serial ports on the network over RFC 2217 until stopped, then exit.

    With ``--detach`` it starts the same server as a process of its own
    instead, and exits once that one listens (``_serve_detached``).

    Every port opens first and every TCP port listens before the banner
    prints; a port that will not open ends the run with exit 1 and nothing
    served.  The process is the ``serve`` kind of session: its breadcrumb is
    written before it serves, without the version (a tenth of a second,
    read once the ports listen), so ``/app.stop serve``, ``--stop <pid>`` or
    ``--stop <port>`` can stop it at once; a stop request or Ctrl+C closes
    every client and port and exits 0.  Nothing here loads the command
    system (registry ``flag-paths-light``).

    Args:
        opts: ``--serve``'s options: ``serve`` (the entries), ``listen`` and ``detach``.
        usage_error: Reports a bad entry the way argparse reports a bad flag.
    """
    import threading

    from termapy import breadcrumbs, diag_log, port_server
    from termapy.defaults import DEFAULT_CMD_PREFIX
    from termapy.env_flags import is_loopback_host
    from termapy.port_control import same_port

    if not opts.serve:
        usage_error(_serve_needs_ports())
    try:
        entries = port_server.parse_entries(opts.serve)
    except ValueError as e:
        usage_error(f"--serve: {e}")
    if opts.listen is None:
        usage_error(_serve_needs_listen(opts.serve))
    host = opts.listen
    if opts.detach:
        _serve_detached(entries, host)
    diag_path = diag_log.start("serve", "")
    write_lock = threading.Lock()

    def report(line: str) -> None:
        # Every event is in the diagnostic log too, for a server no one watches.
        diag_log.info("serve: %s", line)
        # A server outlives its console (a closed pipe, a closed window):
        # a line it cannot print is dropped, never a reason to stop serving
        # or to miss a stop request.
        try:
            print(f"{datetime.now():%H:%M:%S}  {line}", flush=True)
        except (OSError, ValueError):
            pass

    def leave(*, detailed: bool) -> None:
        # Rewritten when a port is lost or reopened and a client comes or
        # goes, so --alive names the devices, the URLs and who is on each.
        with write_lock:
            breadcrumbs.leave(
                "serve",
                port=breadcrumbs.PORT_LIST_SEPARATOR.join(entry.port for entry in entries),
                open_port=breadcrumbs.PORT_LIST_SEPARATOR.join(bridge.devices),
                address=[server.url for server in bridge.servers],
                clients=[server.client_address for server in bridge.servers],
                log=str(diag_path or ""),
                detailed=detailed,
            )

    try:
        bridge = port_server.Bridge.open(
            entries, host, report=report, on_change=lambda: leave(detailed=True)
        )
    except port_server.ServeError as e:
        print(f"termapy: {e}", file=sys.stderr)
        sys.exit(1)
    stop = threading.Event()

    def stop_requested(by: int) -> None:
        stop.set()  # first: nothing after it may keep the server from leaving
        report(f"stop requested by termapy PID {by}")

    # Everything from here is inside the try, so a Ctrl+C at any moment after
    # the ports open, the banner included, still stops the bridge: closes its
    # clients, its listeners and its ports (review 2026-11-26, N14).
    try:
        leave(detailed=False)
        breadcrumbs.on_stop_request(stop_requested)
        bridge.start()
        print("termapy --serve (prototype): serial ports on the network over RFC 2217")
        width = max(
            len(_served_name(server.name, server.device, same_port)) for server in bridge.servers
        )
        for server in bridge.servers:
            print(
                f"  {_served_name(server.name, server.device, same_port):<{width}}  ->  {server.url}"
            )
        if is_loopback_host(host):
            print("  This machine only: --listen <this machine's address> opens it to the network.")
        else:
            print(f"  Open to the network at {host}. There is no login:")
            print("  anyone who can reach this address can drive these ports.")
        print(
            f"  Stop with Ctrl+C, or from any termapy: {DEFAULT_CMD_PREFIX}app.stop serve "
            "(termapy --stop serve)."
        )
        print(flush=True)
        # The program that started this one, for --alive: read now that every
        # port listens, never before.
        leave(detailed=True)
        while not stop.wait(0.5):
            pass
    except KeyboardInterrupt:
        report("stopping (Ctrl+C)")
    finally:
        bridge.stop()
        breadcrumbs.release_stop_request(stop_requested)
    report("stopped")
    sys.exit(0)


# How long ``--detach`` waits for the server it started to say it listens.
DETACH_WAIT_S = 15.0


def _serve_detached(entries: list, host: str) -> NoReturn:
    """``--serve ... --detach``: start the server as a process of its own, wait until it listens, say where, and exit.

    The server is this same command without ``--detach``, started by
    ``port_server.start_detached`` with its output in the diagnostic log
    folder, where the log's own pruning removes old files.  It is found by
    its breadcrumb: a new ``serve`` session naming exactly the addresses
    asked for, so an older server on other ports is never mistaken for it.
    A server that stops at start (a port that will not open, a TCP port in
    use) has its own output printed and its exit code returned; one that has
    not answered within ``DETACH_WAIT_S`` is reported as such and left
    running (registry ``serve-detaches``).

    Args:
        entries: The parsed ``--serve`` entries.
        host: The address it listens on.
    """
    from termapy import breadcrumbs, diag_log, port_server
    from termapy.env_flags import is_loopback_host
    from termapy.folders import ensure_folder
    from termapy.port_control import same_port
    from termapy.scripting import filename_timestamp

    folder = ensure_folder(diag_log.log_folder())
    output = folder / f"{filename_timestamp()}-serve{diag_log.LOG_SUFFIX}"
    expected = [breadcrumbs.listen_url("rfc2217", host, entry.tcp_port) for entry in entries]
    before = {crumb.pid for crumb in breadcrumbs.read_running()}
    process = port_server.start_detached(
        [word for word in sys.argv[1:] if word != "--detach"], output
    )
    deadline = time.monotonic() + DETACH_WAIT_S
    while time.monotonic() < deadline:
        code = process.poll()
        if code is not None:
            try:
                said = output.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                said = ""
            if said:
                print(said, file=sys.stderr)
            print(
                f"termapy: the server stopped as it started (exit {code}); its output: {output}",
                file=sys.stderr,
            )
            sys.exit(code or 1)
        crumb = next(
            (
                crumb
                for crumb in breadcrumbs.read_running()
                if crumb.frontend == "serve"
                and crumb.pid not in before
                and list(crumb.address) == expected
            ),
            None,
        )
        if crumb is not None:
            names = crumb.port.split(breadcrumbs.PORT_LIST_SEPARATOR)
            rows = [
                (_served_name(name, device, same_port), url)
                for name, device, url in zip(names, crumb.open_ports, crumb.address, strict=False)
            ]
            width = max(len(name) for name, _ in rows)
            print(f"termapy --serve is running in the background, PID {crumb.pid}:")
            for name, url in rows:
                print(f"  {name:<{width}}  ->  {url}")
            if not is_loopback_host(host):
                print(f"  Open to the network at {host}. There is no login.")
            # Named for the server's PID, so diag_log's prune keeps it while the
            # server runs (review 2026-11-26, E20); on Windows the server holds
            # it open, so it stays as it is, and the prune cannot delete it either.
            named = output.with_name(f"{output.stem}-{crumb.pid}{output.suffix}")
            try:
                output.rename(named)
                output = named
            except OSError:
                pass
            print(f"  Its output: {output}")
            print("  Stop it with: termapy --stop serve")
            sys.exit(0)
        time.sleep(0.1)
    print(
        f"termapy: the server has not said it listens after {DETACH_WAIT_S:g} s; it may still be "
        f"starting: its output is {output}, and termapy --alive lists it once it runs",
        file=sys.stderr,
    )
    sys.exit(1)


def _served_name(typed: str, device: str, same_port: Callable[[str, str], bool]) -> str:
    """``BG03U7VTA (COM7)`` when the name typed is not the device it opened, else the name."""
    return typed if same_port(typed, device) else f"{typed} ({device})"


def assume_yes(message: str) -> bool:
    """The answer under ``-y`` / ``--yes``: yes, shown as if typed, so a log says what was assumed."""
    print(f"  {message} [y/N] y (--yes)")
    return True


def assume_no(message: str) -> bool:
    """The answer under ``--no``: no, shown as if typed, so a log says what was assumed."""
    print(f"  {message} [y/N] n (--no)")
    return False


def can_ask_at_terminal() -> bool:
    """Whether someone at a terminal can read a question and type its answer.

    Both ends, since Windows calls the NUL device a terminal and a
    redirected stdout hides the question.  The one test outside the TUI:
    ``terminal_confirm`` asks it for ``--stop``, ``--new`` and every
    question a CLI session asks, and a CLI leave asks it before asking
    about unsaved settings.  A piped stdin is never read as an answer: it
    holds the next command (``termapy --cli < cmds.txt``).
    """
    return sys.stdin.isatty() and sys.stdout.isatty()


def no_terminal_to_confirm(question: str) -> bool:
    """The answer when no one at a terminal can give one: No, said on stderr."""
    print(f"termapy: {question} No terminal to answer on, so no.", file=sys.stderr)
    return False


def terminal_confirm(
    can_ask: bool, *, yes: bool = False, no: bool = False
) -> Callable[[str], bool]:
    """How a question is answered outside the TUI: by ``--yes`` or ``--no``, else at the terminal when it can, else no.

    Args:
        can_ask: ``can_ask_at_terminal()``, or a session's copy of it.
        yes: ``-y`` / ``--yes`` was given.
        no: ``--no`` was given; the parser refuses it beside ``--yes``.

    Returns:
        The function that answers a question.
    """
    if yes:
        return assume_yes
    if no:
        return assume_no
    return confirm_on_stdin if can_ask else no_terminal_to_confirm


def confirm_on_stdin(message: str) -> bool:
    """Ask ``message`` on stdin with a ``[y/N]`` default of No.

    The CLI's one yes/no prompt, reached through ``terminal_confirm`` only
    where ``can_ask_at_terminal`` says someone can answer.  A confirmation
    prompt tests for yes; it does not parse a boolean (the exemption named
    in bool-one-vocabulary).  Any vocabulary yes confirms; a bare Enter, an
    unrecognized word, end of input and Ctrl+C all keep the default of No.
    """
    from termapy.scripting import parse_bool

    try:
        answer = input(f"  {message} [y/N] ").strip()
    except (EOFError, KeyboardInterrupt):
        return False
    try:
        return parse_bool(answer, default=False)
    except ValueError:
        return False


# ─────────────────────────────────────────────────────────────────────────────
# A run that ends before its command runs
# ─────────────────────────────────────────────────────────────────────────────


class StartupFailure(SystemExit):
    """A run that ended before its command could run: the exit, and why.

    A ``SystemExit``, so it ends the process like ``sys.exit(code)``;
    ``entry.main`` reads ``reason`` to answer a ``-e ... --json`` run with
    its envelope (``answer_startup_failure``).
    """

    def __init__(self, code: int | str | None, reason: str) -> None:
        super().__init__(code)
        self.reason = reason


def fail_startup(reason: str, *, code: int = 1, hint: str = "") -> NoReturn:
    """End a run that cannot start: ``termapy: <reason>`` on stderr, ``hint`` after it, exit ``code``.

    Raises:
        StartupFailure: Always.
    """
    print(f"termapy: {reason}", file=sys.stderr)
    if hint:
        print(hint, file=sys.stderr)
    raise StartupFailure(code, reason)


def oneshot_json(exec_cmd: str | None, json_flag: bool) -> bool:
    """Whether the ``-e`` one-shot answers in JSON: ``--json`` before ``-e``, or its command asks itself.

    The command asks with a ``--json`` word or a ``.json`` name, as typed
    at the prompt (registry ``json-flag-reaches-the-command``); read here
    from the text, before any config or command loads, so a run that fails
    to start and a run that starts read the same answer.  A ``--json``
    inside a ``cmd=`` line counts too: the one-shot still prints one
    envelope, the outermost command's.
    """
    command = exec_cmd
    if command is None:
        return False
    words = command.split()
    return bool(json_flag or "--json" in words or (words and words[0].lower().endswith(".json")))


def answer_startup_failure(args: argparse.Namespace, reason: str) -> None:
    """A JSON one-shot that never ran its command still answers with its one envelope, on stdout.

    Its ``error`` is why the run could not start (an unknown config or
    port, a config that will not load, a usage error), beside the line
    stderr already has; the exit code is the failure's.  ``--silent``
    prints nothing, as it does for an envelope (registry
    ``json-oneshot-always-answers``).
    """
    if not oneshot_json(getattr(args, "exec_cmd", None), getattr(args, "json", False)) or (
        getattr(args, "output_level", None) == "silent"
    ):
        return
    from termapy.plugins import CmdResult

    envelope = CmdResult.fail(msg=reason).envelope(args.exec_cmd.strip(), [])
    try:
        print(json.dumps(envelope, default=str), flush=True)
    except OSError:
        pass  # the reader closed stdout; the exit code still says why


def run_new(
    tokens: list[str],
    *,
    confirm: Callable[[str], bool],
    usage_error: Callable[[str], NoReturn],
) -> Path:
    """Create the config ``--new NAME PORT [SETTING ...]`` describes; return its path.

    The one flag here that does not exit on success: ``main()`` goes on to
    load the new config in whichever frontend was asked for, so the CLI,
    TUI, VT100, web and MCP modes all start from it.  The arguments are read
    as ``/cfg.new`` reads them (``config.new_config_from_args``: the port is
    required and the config connects on load) and written by the same core
    as the TUI's New Config wizard (``config.create_config``).  Unlike
    ``/cfg.new``, which writes where ``/cfg.list`` looks, ``--new`` starts a
    project: a new ``./termapy_cfg`` when no config directory is set
    (``config.new_cfg_root``).  Status lines go to stderr, because stdout
    may be ``--check``'s JSON or ``--mcp``'s protocol.

    Args:
        tokens: ``NAME`` then the settings, as argparse collected them.
        confirm: Asks the overwrite question; True overwrites the ``.cfg``.
        usage_error: Reports a bad argument and exits 2 (``parser.error``).

    Returns:
        The new ``.cfg`` path.
    """
    from termapy.config import (
        ConfigExistsError,
        create_config,
        new_cfg_root,
        new_config_from_args,
    )

    name, *settings = tokens
    try:
        cfg = new_config_from_args(name, " ".join(settings))
    except ValueError as e:
        usage_error(f"--new: {e}")
    path = new_cfg_root() / name / f"{name}.cfg"
    try:
        try:
            create_config(path, cfg)
            verb = "Created"
        except ConfigExistsError as e:
            if not confirm(e.question):
                fail_startup(f"not changed: {e.path}")
            create_config(path, cfg, overwrite=True)
            verb = "Overwrote"
    except (ValueError, RuntimeError, OSError) as e:
        fail_startup(str(e))
    print(f"termapy: {verb} {path}", file=sys.stderr)
    return path


def run_scratch(
    target: str,
    settings: list[str],
    *,
    usage_error: Callable[[str], NoReturn],
    source: PortSource | None = None,
    say_reuse: bool = True,
) -> Path:
    """Open ``termapy PORT [SETTING ...]``: the port's scratch config, made or updated; return its path.

    ``main()`` calls this for a positional that names no config, so a
    config always wins the name.  The positional is a port when
    ``config.scratch_port`` says so: connecting would find it now (a device
    name, a USB serial number, a reserved port, a URL) or a scratch session
    opened it before, so an unplugged adapter's config still opens.  A
    device name is kept as the system spells it (``com3`` is ``COM3``),
    anything else as typed.  The config is ``config.scratch_config``'s; like ``--board``,
    this does not exit on success, and its status line goes to stderr.
    Anything else exits 1, naming the configs and ports it most likely
    meant.

    Args:
        target: The positional, as typed.
        settings: The words after it.
        usage_error: Reports a bad setting and exits 2 (``parser.error``).
        source: A substitute port list, as ``resolve_port`` takes it.
        say_reuse: Print the ``Using`` line for a config reused as it
            stands.  False for an ``-e`` run, which says only what it wrote
            (registry ``oneshot-status-names-writes``).

    Returns:
        The scratch config's ``.cfg`` path.
    """
    from termapy import port_control
    from termapy.config import config_names, scratch_config, scratch_port
    from termapy.matching import closest, did_you_mean

    port = scratch_port(target, source=source)
    if port is None:
        present = port_control.present_ports(source=source)
        suggestions = closest(target, config_names() + present)
        fail_startup(f"Unknown config or port: {target}{did_you_mean(suggestions)}")
    try:
        path, verb = scratch_config(port, " ".join(settings))
    except ValueError as e:
        usage_error(str(e))
    except (RuntimeError, OSError) as e:
        fail_startup(str(e))
    if say_reuse or verb != "Using":
        print(f"termapy: {verb} {path}", file=sys.stderr)
    return path


def run_port_send(config_path: str, text: str, wait: float) -> None:
    """``termapy PORT -e TEXT``: send text to the device and print its reply, with no command system.

    The fast path for a port and text without the prefix (registry
    ``port-text-sends-raw``).  The port's scratch config, which
    ``run_scratch`` settled, gives the port settings, the line ending
    (``eol``) and the receive-newline mode (``eol_rx``).  The text goes out
    as typed: no ``$(...)`` is expanded and no on-connect command runs.  The
    port opens through ``SerialEngine``, as every session's does, so the
    allow-list, the exclusive open and a failure's words are the same.

    Returns only when ``text`` begins with the config's prefix: a command,
    which the full path runs.  Otherwise it exits: 0 once the text went
    out, 1 when the port did not open or the write failed.

    Args:
        config_path: The port's scratch config.
        text: The ``-e`` text.
        wait: ``--wait``: the quiet, in seconds, that ends the reply; 0
            sends and exits without reading.
    """
    from termapy.config import CONFIG_LOAD_ERRORS, cap_folder_of, load_config, open_serial
    from termapy.defaults import cfg_value, cmd_prefix
    from termapy.serial_engine import SerialEngine, open_failure_text
    from termapy.serial_port import send_line

    try:
        # Unchecked: nothing here shows what the check finds.
        cfg = load_config(config_path, check=False)
    except CONFIG_LOAD_ERRORS as e:
        fail_startup(f"failed to load config: {e}")
    if text.lstrip().startswith(cmd_prefix(cfg)):
        return
    folder = cap_folder_of(config_path)
    engine = SerialEngine(cfg, capture=None, open_fn=lambda c: open_serial(c, cap_folder=folder))
    if not engine.connect():
        fail_startup(open_failure_text(cfg["serial"]["port"], engine.last_error))
    import serial

    try:
        port = engine.serial_port
        if port is None:
            fail_startup(open_failure_text(cfg["serial"]["port"], engine.last_error))
        device: Any = port.port
        try:
            send_line(port, text, cfg)
            # Out of the driver before the port closes, which can drop
            # what it still holds.
            device.flush()
        except (OSError, serial.SerialException) as e:
            fail_startup(f"Send error: {e}")
        if wait:
            try:
                _print_reply(device, wait, cfg_value(cfg, "eol_rx"))
            except (OSError, serial.SerialException) as e:
                print(f"termapy: Read error: {e}", file=sys.stderr)
    finally:
        engine.disconnect()
    sys.exit(0)


def _print_reply(port: Any, wait: float, rx_newline: str) -> None:
    """Print what ``port`` receives until it has been quiet for ``wait`` seconds, counted from now.

    Read on this thread, since no reader runs, and never past
    ``EXEC_MAX_WAIT_S``, so a device that never pauses cannot hold the run.
    The bytes are split into lines by ``rx_newline`` as Latin-1 text, which
    maps each byte to one character and back: what lies between the line
    endings prints as the device sent it, each ending prints as this
    platform's newline, and a reply that ends mid-line gets one.  A reader
    that closes stdout (``| head -1``) ends the reply.
    """
    from termapy.cli_modes import EXEC_MAX_WAIT_S
    from termapy.serial_engine import RX_READ_MAX_BYTES
    from termapy.serial_port import split_rx_lines

    out = sys.stdout.buffer
    newline = os.linesep.encode()
    held = ""
    started = last = time.monotonic()
    try:
        while (now := time.monotonic()) - last < wait and now - started < EXEC_MAX_WAIT_S:
            waiting = getattr(port, "in_waiting", 0) or 1
            data = port.read(min(waiting, RX_READ_MAX_BYTES))
            if not data:
                time.sleep(0.01)
                continue
            last = time.monotonic()
            lines, held = split_rx_lines(held + data.decode("latin-1"), rx_newline)
            out.write(b"".join(content.encode("latin-1") + newline for content, _ in lines))
            out.flush()
        if held:
            # A CR held in case its LF was still coming ends the line itself.
            out.write(held.removesuffix("\r").encode("latin-1") + newline)
            out.flush()
    except BrokenPipeError:
        # Pointed at the null device, so the exit's own flush is quiet too.
        os.dup2(os.open(os.devnull, os.O_WRONLY), out.fileno())


def run_board(name: str, *, usage_error: Callable[[str], NoReturn], say_reuse: bool = True) -> Path:
    """Find or create the starter config ``--board BOARD`` names; return its path.

    Like ``--new``, it does not exit on success: ``main()`` loads the config
    in whichever frontend was asked for.  The config lives where ``--new``
    puts one (``config.new_cfg_root``), named for the board.  The first run
    creates it through ``boards.create_board_config``, the core behind
    ``/board.new``, connecting by the attached board's serial number; every
    later run reuses it untouched, so the flag is also the everyday way to
    start the board.  A config under another name that already connects to
    the attached board is started instead of making a second one.  Status
    lines go to stderr.

    Args:
        name: The board, as ``boards.BOARDS`` names it.
        usage_error: Reports a bad argument and exits 2 (``parser.error``).
        say_reuse: Print the ``Using`` line for a config reused as it
            stands.  False for an ``-e`` run (registry
            ``oneshot-status-names-writes``).

    Returns:
        The ``.cfg`` path.
    """
    from termapy.boards import AlreadyConfigured, create_board_config, find_board
    from termapy.config import new_cfg_root

    try:
        board = find_board(name)
    except ValueError as e:
        usage_error(f"--board: {e}")
    root = new_cfg_root()
    path = root / board.name / f"{board.name}.cfg"
    if path.is_file():
        if say_reuse:
            print(f"termapy: Using {path}", file=sys.stderr)
        return path
    try:
        created = create_board_config(board, root)
    except AlreadyConfigured as e:
        if say_reuse:
            print(f"termapy: Using {e.path}: {e}", file=sys.stderr)
        return e.path
    except (LookupError, ValueError, RuntimeError, OSError) as e:
        fail_startup(str(e))
    print(
        f"termapy: Created {created.path}: {board.title} on {created.device}, "
        f"serial number {created.port}",
        file=sys.stderr,
    )
    return created.path
