"""The serial-port table: one row per port, the same in every list of ports.

``/port.list``, the CLI ``--ports`` flag, the zero-config welcome, the TUI
port picker and Quick Setup all show this one table, a ``TableView`` over
``facts_to_json_record`` records (review 2026-11-26, D1), so a cell, the
columns a narrow row drops and a port's color read the same in each.
Textual-free on purpose: importing this module must not pull in any GUI
stack.

Public API:

- ``PORT_COLUMNS`` / ``COLUMN_HEADERS`` / ``DROP_ORDER`` /
  ``OPTIONAL_COLUMNS`` -- data schema, one list of column facts.
- ``PORT_TABLE_COLUMNS`` -- those columns as ``TableView`` columns over
  ``facts_to_json_record`` records: ``/port.list``'s table, which
  dispatch fits to the frontend's width by the drop order.
- ``port_table_lines(facts_list, width)`` -- the same table below its
  title, for the lists that are not a command's answer.
- ``facts_to_json_record(facts)`` -- one port's record, the table's row
  and the JSON a program reads.
- ``find_chips(pattern)`` -- the known USB-serial chips a name pattern
  picks, for ``/port.chip.list``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from termapy.matching import matches
from termapy.plugins.views import Column, Piece, TableView
from termapy.port_control import CHIP_FIELD_LABELS, port_short_name, port_state_style
from termapy.usb import USB_SERIAL_CHIPS, ChipInfo, mfg as _mfg_alias
from termapy.usb_tree import ascii_fold

if TYPE_CHECKING:
    from collections.abc import Callable

    from termapy.port_control import ChipFacts


# Shown in a required column's cell whose fact is missing.  "?" (not "-")
# so it reads as "unknown" rather than being mistaken for a value like a
# root-of-tree location.  An optional column's missing fact is blank
# instead, so the table can hide a column no port fills (OPTIONAL_COLUMNS).
_EMPTY = "?"


# ─────────────────────────────────────────────────────────────────────────────
# Schema
# ─────────────────────────────────────────────────────────────────────────────


# Column order, left to right.  Optional columns (OPTIONAL_COLUMNS) are
# hidden when every row is blank (``Column.hide_empty``), so platforms
# that don't populate them (e.g. macOS for ``driver``, non-USB ports for
# ``vendor``) just don't show them.
PORT_COLUMNS: tuple[str, ...] = (
    "port",
    "manufacturer",
    "vendor",
    "description",
    "product",
    "chip",
    "speed",
    "vid_pid",
    "sn",
    "driver",
    "location",
    "interface_number",
)

# Header labels shown in the table header row.  MANUFACTURER is
# abbreviated to MFG so the column stays compact (most vendor strings
# are shorter than the full header label was -- FTDI, Microsoft,
# Silabs); full value is still available via /port.chip.manufacturer.
COLUMN_HEADERS: dict[str, str] = {
    "port": "PORT",
    "manufacturer": "MFG",
    "vendor": "VENDOR",
    "description": "DESCRIPTION",
    # What the device calls itself (its USB product string), beside the
    # name a driver gave the port in DESCRIPTION and termapy's table name
    # in CHIP.  Labelled as on the /port.chip page, like the serial number.
    "product": CHIP_FIELD_LABELS["product"].upper(),
    "chip": "CHIP",
    "speed": "SPEED",
    "vid_pid": "VID:PID",
    # The serial number reads the same in every view: the label the
    # /port.chip page and the /port.chip.<field> tables use.
    "sn": CHIP_FIELD_LABELS["serial"].upper(),
    "driver": "DRIVER",
    "location": "LOCATION",
    # Two chars wide: bInterfaceNumber, present for a composite device --
    # one with several functions, or a firmware USB stack (TinyUSB) that
    # declares even a lone serial port that way.  Its own column so
    # LOCATION holds nothing but the physical path on every row.
    "interface_number": "IF",
}

# Columns dropped first when the row won't fit the usable width, in
# priority order (most-expendable first).  port / description / mfg
# are never dropped: port is required to pick a row, description is
# the primary identifier, and mfg is already very short.
#
# vendor / sn / location all rank near the end:
#   - vendor (silicon vendor by VID) is high-information density
#     compared to chip (which is verbose) or vid_pid (raw hex).
#     "Microchip" tells the user more than "04D8:9036" in 9 chars.
#   - sn and location are the disambiguators for identical adapters,
#     which matters more than chip / speed / driver when the user
#     has duplicate hardware plugged in.
#   - interface_number drops just before location: it qualifies the
#     path, so the path is the more useful of the two to keep.
DROP_ORDER: tuple[str, ...] = (
    "speed",
    "chip",
    "vid_pid",
    "driver",
    "vendor",
    "product",
    "sn",
    "interface_number",
    "location",
)

# Columns hidden when every port leaves them blank: common on built-in
# COM1 / stock adapters, on macOS where ``driver`` isn't gathered yet, or
# for non-USB ports where ``vendor`` doesn't apply.  Other columns like
# chip / speed / vid_pid can also be unknown for non-USB ports but are
# informative enough to always show.
OPTIONAL_COLUMNS: tuple[str, ...] = (
    "sn",
    "driver",
    "vendor",
    "product",
    "location",
    "interface_number",
)


# ─────────────────────────────────────────────────────────────────────────────
# Row construction
# ─────────────────────────────────────────────────────────────────────────────


def display_description(description: str | None, device: str | None) -> str:
    """The description a table shows: the redundant trailing ``(COMx)`` stripped, ``Serial port`` for none."""
    port = device or _EMPTY
    text = (description or "").strip()
    if text.endswith(f"({port})"):
        text = text[: -(len(port) + 3)].rstrip()
    return text or "Serial port"


def split_vid_pid(vid_pid: str | None) -> tuple[int | None, int | None]:
    """Read a ``VID:PID`` string into its two integers, the one reader of USB ids.

    ``"0403:6015"`` gives ``(0x0403, 0x6015)``; absent or malformed text gives
    ``(None, None)``.  USB ids are hex by convention, so bare hex is right
    here where it is never guessed elsewhere (``symbols.parse_number``).

    Args:
        vid_pid: The ``ChipFacts.vid_pid`` text, or None.

    Returns:
        ``(vid, pid)``, each None when unknown.
    """
    if not vid_pid or ":" not in vid_pid:
        return None, None
    vid_text, pid_text = vid_pid.split(":", 1)
    try:
        return int(vid_text, 16), int(pid_text, 16)
    except ValueError:
        return None, None


def find_chips(pattern: str = "") -> list[tuple[int, int, ChipInfo]]:
    """The known USB-serial chips any column of which matches ``pattern``, by VID:PID.

    The one filter of ``/port.chip.list`` (registry
    ``name-one-matcher``), over every column the table shows: ``ftdi``
    finds the FTDI models, ``0403`` the chips with that vendor ID,
    ``high`` the high-speed chips, and an empty pattern every chip.
    """
    rows = [
        (vid, pid, info)
        for (vid, pid), info in USB_SERIAL_CHIPS.items()
        if any(matches(text, pattern) for text in (f"{vid:04X}:{pid:04X}", info.model, info.speed))
    ]
    return sorted(rows, key=lambda row: (row[0], row[1]))


def _checked_in_use(in_use: str | None) -> bool | None:
    """``ChipFacts.in_use`` as a record's ``in_use``: True or False when a probe checked, None when none did."""
    return None if in_use is None else in_use.startswith("yes")


def facts_to_json_record(facts: ChipFacts) -> dict:
    """Build a stable JSON record from a ChipFacts.

    Every port table's row (``PORT_TABLE_COLUMNS`` reads its cells from
    it) and the JSON a program reads: ``--ports --json`` and
    ``/port.list``'s ``data``, so the shell and the MCP agent see the
    identical record.

    Field names are snake_case (matching pyserial convention) and the
    schema is fixed: every record has every field, with ``null`` for
    unknown values, so consumers can rely on the shape.  Numeric
    ``vid``/``pid`` are kept alongside the formatted ``vid_pid`` so
    consumers can do numeric or literal-string filtering.
    """
    # vid_pid on ChipFacts is "0403:6001" (uppercase hex); split it
    # back to integers when present so consumers can do numeric ops.
    vid, pid = split_vid_pid(facts.vid_pid)
    # Vendor info comes from two independent sources:
    #   - manufacturer / manufacturer_raw: what the device descriptor
    #     or driver INF reports.  manufacturer is the column-friendly
    #     short form (via usb_mfg.mfg()); manufacturer_raw is the
    #     literal string.
    #   - vendor: the silicon-vendor name resolved from the VID per
    #     USB-IF assignment.  Populated even when the (VID, PID) pair
    #     isn't in our chip table; useful when manufacturer is generic
    #     (e.g. "Microsoft" because the device uses usbser.sys).
    # All three are exposed so engineers can see the full picture --
    # they often agree, and when they disagree the disagreement is
    # diagnostic information.
    raw_mfg = facts.manufacturer
    return {
        "device": facts.device,
        "manufacturer": _mfg_alias(raw_mfg) or None,
        "manufacturer_raw": raw_mfg,
        "vendor": facts.vendor,
        "description": facts.description,
        # The device's own product string, as reported: what it calls itself.
        "product": facts.product,
        "chip": facts.model if facts.model and facts.model != "unknown" else None,
        "speed": _normalize_speed(facts.usb_speed),
        "vid": vid,
        "pid": pid,
        "vid_pid": facts.vid_pid.upper() if facts.vid_pid and ":" in facts.vid_pid else None,
        "serial_number": facts.serial,
        # True or False only when something checked: a probe (--ports
        # --json, /port.info) or a termapy session's breadcrumb.  A listing
        # does not check every port, so None means not checked, never "free".
        "in_use": True if facts.session else _checked_in_use(facts.in_use),
        # The termapy session holding it, when a listing asked
        # (``port_control.fill_sessions``): "this session" or "termapy mcp,
        # PID 17140".  Other programs are not seen here.
        "session": facts.session,
        # That session as /app.alive answers it (``breadcrumbs.session_record``):
        # its mode, PID, config, settings and start.  None when no termapy
        # holds the port, or under MCP without the host view.
        "holder": holder_record(facts),
        "driver": facts.driver,
        # Physical bus location, "1-2.3" -- bus, then one hop per hub
        # tier.  Disambiguates two devices with the same VID/PID and
        # serial number, the cheap-clone scenario.  Falls back to the
        # Windows registry's "Hub_#0011.Port_#0003" when the topology
        # can't be read.
        "location": facts.location,
        # bInterfaceNumber, for a composite device (a debugger with a CDC
        # port alongside it, one channel of a multi-port FTDI chip, or a
        # TinyUSB board whose serial port is its only function).  null
        # for a non-composite device.  Kept separate from location so
        # that field is always just the path.
        "interface_number": facts.interface_number,
    }


def _normalize_speed(usb_speed: str | None) -> str | None:
    """Reduce the verbose usb_speed string to a short label or None."""
    if not usb_speed:
        return None
    if "Full-Speed" in usb_speed:
        return "Full-Speed"
    if "High-Speed" in usb_speed:
        return "High-Speed"
    if "Super-Speed" in usb_speed:
        return "Super-Speed"
    return None


# ─────────────────────────────────────────────────────────────────────────────
# The port table
# ─────────────────────────────────────────────────────────────────────────────


def _unknown(value: object) -> str:
    """A required column's cell: the value, or ``?`` when the fact is missing."""
    return str(value) if value else _EMPTY


# The cell of each PORT_COLUMNS column over a ``facts_to_json_record``
# record.  A required column shows ``?`` for a missing fact; an
# OPTIONAL_COLUMNS column shows ``""`` so the table can hide it when every
# port leaves it blank (``Column.hide_empty``).  The product is folded to
# ASCII for the console, as the USB tree folds its names ("MPLAB(R)
# PICkit 5" drops the sign); the record keeps it as given.  The vendor
# takes the manufacturer's alias table so the two read alike ("Silicon
# Labs" -> "SiLabs").
_RECORD_CELLS: dict[str, Callable[[dict], str]] = {
    "port": lambda record: _unknown(record["device"] and port_short_name(record["device"])),
    "manufacturer": lambda record: _unknown(record["manufacturer"]),
    "vendor": lambda record: _mfg_alias(record["vendor"]) or "",
    "description": lambda record: display_description(record["description"], record["device"]),
    "product": lambda record: ascii_fold(record["product"] or ""),
    "chip": lambda record: _unknown(record["chip"]),
    "speed": lambda record: _unknown(record["speed"]),
    "vid_pid": lambda record: _unknown(record["vid_pid"]),
    "sn": lambda record: record["serial_number"] or "",
    "driver": lambda record: record["driver"] or "",
    "location": lambda record: record["location"] or "",
    "interface_number": lambda record: record["interface_number"] or "",
}


def holder_record(facts: ChipFacts) -> dict | None:
    """The breadcrumb of the session holding the port, as ``/app.alive``'s record; None when ``holder`` is."""
    if facts.holder is None:
        return None
    from termapy.breadcrumbs import session_record

    return session_record(facts.holder)


def holder_tip(session: str | None, holder: dict | None) -> tuple[Piece, ...]:
    """Who holds a port and what that session is doing, for the port's tooltip in a list.

    ``/port.list``'s port cell and the port picker's row both show it: the
    first line in the port's session color, then the session's facts as
    ``/app.alive`` shows them (``breadcrumbs.holder_lines``).  Nothing when
    no session holds the port, or the host view hides it (``holder`` None).

    Args:
        session: The port's ``session``: ``this session`` or ``termapy mcp, PID 17140``.
        holder: That session's record (``holder_record``).
    """
    if holder is None or not session:
        return ()
    from termapy.breadcrumbs import holder_lines

    details = "".join(f"\n{line}" for line in holder_lines(holder))
    return (Piece(f"Held by {session}", style=port_state_style(session)), Piece(details))


def _port_column(name: str) -> Column:
    """One ``/port.list`` column from the schema's facts: header, cell, drop rank, optionality."""
    return Column(
        COLUMN_HEADERS[name],
        _RECORD_CELLS[name],
        # A click puts the connect in the input line rather than running it:
        # opening a port toggles DTR, which resets an auto-reset board.
        prefill=(
            (lambda record: f"port.connect {port_short_name(record['device'])}")
            if name == "port"
            else None
        ),
        # The port's name is colored by who holds it (port_state_style), and
        # hovering it shows that session (its breadcrumb).
        style=(lambda record: port_state_style(record["session"])) if name == "port" else None,
        tip=(
            (lambda record: holder_tip(record.get("session"), record.get("holder")))
            if name == "port"
            else None
        ),
        drop=(len(DROP_ORDER) - DROP_ORDER.index(name)) if name in DROP_ORDER else 0,
        hide_empty=name in OPTIONAL_COLUMNS,
    )


# The port table as ``/port.list`` answers it (registry list-one-format),
# built from the one schema above; every other list of ports shows the
# same table through ``port_table_lines``.
PORT_TABLE_COLUMNS: tuple[Column, ...] = tuple(_port_column(name) for name in PORT_COLUMNS)


def port_table_lines(
    facts_list: list[ChipFacts], width: int | None
) -> list[tuple[list[Piece], str]]:
    """The port table below its title: the header, the rule, then one line per port.

    ``/port.list``'s table (``PORT_TABLE_COLUMNS`` over each port's
    ``facts_to_json_record``) for the lists that are not a command's answer:
    ``--ports``, the zero-config welcome, the port picker and Quick Setup.
    It is fitted as dispatch fits a list (registry
    ``table-fits-the-frontend``): an optional column no port fills goes,
    then the most expendable column (``DROP_ORDER``) while a row is wider
    than ``width``; PORT, MFG and DESCRIPTION always stay, so a row can
    still be wider than ``width``.

    Args:
        facts_list: The ports, in the order shown.
        width: How many columns a row may take; None keeps every column.

    Returns:
        ``(pieces, color)`` lines as ``TableView.segment_lines`` gives them:
        the port name piece carries its holder's style and its link, the
        header and the rule are ``dim``.  No ports is no lines.
    """
    records = tuple(facts_to_json_record(facts) for facts in facts_list)
    if not records:
        return []
    # The title line is /port.list's; these lists show the table alone.
    return TableView("", "port", PORT_TABLE_COLUMNS, records).segment_lines(width)[1:]
