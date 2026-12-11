"""Enumerate the whole USB tree, not just the ports that carry a UART.

``port_control`` answers "what serial ports are there?".  This module
answers "what does the bus look like?" -- every hub, every device, and
every interface, arranged the way they are physically connected.  The two
views are deliberately separate: a serial listing that included cameras
and keyboards would stop being a serial listing, which is the whole point
of it.

They meet in one place.  Nodes that carry a serial port are tagged with
its name, so the tree shows *where* a COM port lives -- which hub, and
which function of which device.

Notation matches ``port_control``: ``1-8.4`` is bus 1, root-hub port 8,
then port 4 of the hub plugged in there.  An interface hangs below its
device rather than being spelled inline, because ``.`` already means "one
tier deeper in the hub tree" and reusing it for interfaces would make
``1-8.4.1`` ambiguous -- a device on a hub at ``1-8.4``, or function 1 of
the device at ``1-8.4``?  The tree draws the distinction instead of
encoding it.

Pure of Textual and pyserial.  Two backends (Windows via cfgmgr32 and the
registry, Linux via sysfs) feed one pure tree builder, so the shape of
the output is testable on any platform regardless of what is plugged in.
"""

from __future__ import annotations

import os
import re
import sys
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from termapy.plugins.capabilities import detect_usb_tree
from termapy.plugins.views import Piece

if TYPE_CHECKING:
    from types import ModuleType

    from termapy.port_allow import PortPolicy

# ── Records ───────────────────────────────────────────────────────────────


@dataclass
class UsbRecord:
    """One flat entry from a platform backend, before the tree is built.

    A record is either a device (``interface_number`` is None) or one
    interface of a device (it isn't).  ``path`` is the bus-port chain and
    is shared by a device and all of its interfaces.
    """

    path: str
    interface_number: int | None = None
    description: str | None = None
    vid_pid: str | None = None
    serial: str | None = None
    driver: str | None = None


@dataclass
class UsbNode:
    """One node of the assembled tree."""

    path: str
    interface_number: int | None = None
    description: str | None = None
    vid_pid: str | None = None
    serial: str | None = None
    driver: str | None = None
    # Serial port carried by this node, filled in by ``tag_serial_ports``.
    port_name: str | None = None
    # The termapy session holding that port, when a listing asked.
    port_session: str | None = None
    children: list[UsbNode] = field(default_factory=list)

    @property
    def label(self) -> str:
        """How this node names itself in the tree.

        Devices show their path; an interface shows only ``:N``, since
        the path is on the parent line directly above it.  No ``x``
        placeholder here -- pyserial writes one inline because it has
        nowhere else to put the configuration value it cannot read, and
        a tree does not have that problem.
        """
        if self.interface_number is None:
            return self.path
        return f":{self.interface_number}"

    def walk(self) -> Iterator[UsbNode]:
        """Yield this node and every descendant, depth first."""
        yield self
        for child in self.children:
            yield from child.walk()


# A backend returns the flat record list; ``gather`` assembles it.
UsbSource = Callable[[], "list[UsbRecord]"]


# ── Tree assembly (pure) ──────────────────────────────────────────────────


def _parent_path(path: str) -> str | None:
    """The path one tier up, or None for a root.

    ``1-8.4`` -> ``1-8``, ``1-8`` -> ``1``, ``1`` -> None.
    """
    if "." in path:
        return path.rsplit(".", 1)[0]
    if "-" in path:
        return path.split("-", 1)[0]
    return None


def _sort_key(path: str) -> tuple:
    """Order paths the way the bus is laid out, numerically per tier.

    Plain string ordering puts ``1-10`` before ``1-2``; ports are
    numbers, so compare them as numbers.
    """
    parts = re.split(r"[-.]", path)
    return tuple(int(part) if part.isdigit() else 0 for part in parts)


def build_tree(records: list[UsbRecord]) -> list[UsbNode]:
    """Assemble flat backend records into a forest, ordered by position.

    Devices nest under the hub they are plugged into, inferred from the
    path (``1-8.4`` sits under ``1-8``).  Interfaces nest under their own
    device, which is what keeps them distinguishable from a deeper hub
    tier.

    A device whose parent hub was not reported becomes a root rather than
    being dropped -- a partial tree is still useful, and silently losing
    a device would be worse than showing it unattached.

    Args:
        records: Flat entries from a backend, in any order.

    Returns:
        Root nodes, each with children attached, sorted by bus position.
    """
    devices: dict[str, UsbNode] = {}
    interfaces: list[UsbRecord] = []
    for record in records:
        if record.interface_number is None:
            # A duplicate path means the backend reported the same device
            # twice; first wins rather than growing a second subtree.
            devices.setdefault(
                record.path,
                UsbNode(
                    path=record.path,
                    description=record.description,
                    vid_pid=record.vid_pid,
                    serial=record.serial,
                    driver=record.driver,
                ),
            )
        else:
            interfaces.append(record)

    for record in interfaces:
        parent = devices.get(record.path)
        if parent is None:
            # An interface whose device wasn't reported: synthesize the
            # device so the interface still appears somewhere sensible.
            parent = UsbNode(path=record.path)
            devices[record.path] = parent
        parent.children.append(
            UsbNode(
                path=record.path,
                interface_number=record.interface_number,
                description=record.description,
                vid_pid=record.vid_pid,
                serial=record.serial,
                driver=record.driver,
            )
        )

    roots: list[UsbNode] = []
    for path in sorted(devices, key=_sort_key):
        node = devices[path]
        parent_path = _parent_path(path)
        parent = devices.get(parent_path) if parent_path else None
        if parent is None:
            roots.append(node)
        else:
            parent.children.append(node)

    for node in devices.values():
        node.children.sort(
            key=lambda child: (
                # Interfaces first: they belong to this device, while the
                # other children are separate devices below it.
                child.interface_number is None,
                child.interface_number or 0,
                _sort_key(child.path),
            )
        )
    return roots


def tag_serial_ports(roots: list[UsbNode], facts_list: list) -> None:
    """Mark the nodes that carry a serial port, in place.

    Matching is exact rather than fuzzy: ``ChipFacts`` already splits a
    location into path and interface number (see
    ``port_control.split_location_interface``), which is precisely the
    pair identifying a node here.

    Args:
        roots: Tree to annotate.
        facts_list: ChipFacts for the ports currently enumerated.
    """
    by_key = {
        (facts.location, facts.interface_number): facts for facts in facts_list if facts.location
    }
    for root in roots:
        for node in root.walk():
            facts = by_key.get((node.path, node.interface_number))
            if facts is None and node.interface_number is None:
                # A single-function device carries its port on the device
                # node itself, so an unqualified match belongs here.
                facts = by_key.get((node.path, None))
            if facts is not None and facts.device:
                node.port_name = facts.device
                node.port_session = facts.session


# ── Rendering (pure) ──────────────────────────────────────────────────────

# ASCII connectors, not the box-drawing FileTree uses.  This text goes
# to stdout through plain print(), and a Windows console on a legacy
# codepage raises UnicodeEncodeError on the box characters -- verified,
# not theorized.  The same strings are also what /port.usb renders.
_LAST, _MID, _GAP, _BAR = "`-- ", "+-- ", "    ", "|   "


def _describe(node: UsbNode) -> str:
    """The right-hand side of a tree line: what this thing is."""
    bits = [node.description or "(unknown device)"]
    if node.vid_pid:
        bits.append(node.vid_pid)
    if node.driver:
        bits.append(node.driver)
    if node.serial:
        from termapy.port_control import CHIP_FIELD_LABELS

        # The label every port view uses for the serial number.
        bits.append(f"{CHIP_FIELD_LABELS['serial_number']} {node.serial}")
    return "  ".join(bits)


#: How ``/port.usb`` marks a node that carries a serial port, and its port name.
#: The name also takes the port's state color (``port_control.port_state_style``):
#: green held by this session, yellow by another termapy session.
PORT_ROW_STYLE = "cyan"
PORT_NAME_STYLE = "bold"


def _port_name_style(session: str | None) -> str:
    """A port name's style in the tree: bold, in its state color when it has one."""
    from termapy.port_control import port_state_style

    color = port_state_style(session)
    return f"{PORT_NAME_STYLE} {color}" if color else PORT_NAME_STYLE


def render_tree(roots: list[UsbNode], label_width: int = 0) -> list[str]:
    """Render the forest as aligned text lines: ``render_tree_pieces`` without its styles.

    Args:
        roots: Tree to draw.
        label_width: Column budget for the connector+label side.  Zero
            measures the tree and fits it.

    Returns:
        Lines without trailing newlines.
    """
    return [
        "".join(piece.text for piece in line) for line in render_tree_pieces(roots, label_width)
    ]


def render_tree_pieces(roots: list[UsbNode], label_width: int = 0) -> list[list[Piece]]:
    """Render the forest as aligned lines of pieces, the serial ports picked out.

    A node that carries a serial port is drawn in ``PORT_ROW_STYLE`` and its
    ``-> COM7`` in ``PORT_NAME_STYLE``; every other node is unstyled.  The
    pieces' text joined is exactly ``render_tree``'s line.

    Args:
        roots: Tree to draw.
        label_width: Column budget for the connector+label side.  Zero
            measures the tree and fits it.

    Returns:
        One list of pieces per line.
    """
    if not roots:
        return [[Piece("(no USB devices found)")]]
    if not label_width:
        label_width = max(len(prefix) + len(node.label) for prefix, node in _flatten(roots))
    lines = []
    for prefix, node in _flatten(roots):
        left = f"{prefix}{node.label}".ljust(label_width)
        body = f"{left}  {_describe(node)}"
        if node.port_name:
            lines.append(
                [
                    Piece(body, style=PORT_ROW_STYLE),
                    Piece("  "),
                    Piece(f"-> {node.port_name}", style=_port_name_style(node.port_session)),
                ]
            )
        else:
            lines.append([Piece(body.rstrip())])
    return lines


def _flatten(roots: list[UsbNode], prefix: str = "") -> list[tuple[str, UsbNode]]:
    """Pair every node with the connector prefix that draws it."""
    out: list[tuple[str, UsbNode]] = []
    for i, node in enumerate(roots):
        last = i == len(roots) - 1
        if prefix == "" and not node.path.count("-"):
            # Root hubs sit flush left; everything else hangs off one.
            out.append(("", node))
            out.extend(_flatten(node.children, ""))
            continue
        out.append((prefix + (_LAST if last else _MID), node))
        out.extend(_flatten(node.children, prefix + (_GAP if last else _BAR)))
    return out


def count_ports(roots: list[UsbNode]) -> int:
    """How many serial ports the tree carries: the nodes ``tag_serial_ports`` gave a port name."""
    return sum(1 for root in roots for node in root.walk() if node.port_name)


def to_json_records(roots: list[UsbNode]) -> list[dict]:
    """Convert the tree to nested dicts for ``--json``.

    Shape is fixed -- every node carries every key, ``null`` where a
    value is unknown -- so consumers can rely on it.
    """
    return [
        {
            "path": node.path,
            "interface_number": node.interface_number,
            "description": node.description,
            "vid_pid": node.vid_pid,
            "serial_number": node.serial,
            "driver": node.driver,
            "port": node.port_name,
            "children": to_json_records(node.children),
        }
        for node in roots
    ]


# ── Backends ──────────────────────────────────────────────────────────────


def _clean_desc(raw: str | None) -> str | None:
    """Strip Windows' INF indirection from a DeviceDesc value.

    ``@usbser.inf,%usbserial.devicedesc%;USB Serial Device`` is stored
    with its localizable key in front of the resolved text; only the text
    after the last ``;`` is meant for a human.

    The result is folded to ASCII.  Device names carry trademark and
    accented characters (``MPLAB(R) PICkit(TM)5``), this text is printed
    with a plain ``print()``, and a Windows console on a legacy codepage
    raises UnicodeEncodeError on them -- a port listing must not die
    because a webcam has a trademark sign in its name.
    """
    if not raw:
        return None
    return ascii_fold(raw.rsplit(";", 1)[-1].strip()) or None


def ascii_fold(text: str) -> str:
    """Best-effort ASCII rendering of an OS-supplied string.

    Decomposes accents and drops what will not encode, so a name stays
    readable rather than becoming mojibake or an exception.
    """
    # Symbols go first.  NFKD *expands* them -- it turns a trademark
    # sign into the letters "TM", so "PICkit(TM)5" would come out
    # "PICkitTM5".  Dropping them outright reads the way the name is
    # meant to be said.
    without_symbols = "".join(char for char in text if unicodedata.category(char) != "So")
    decomposed = unicodedata.normalize("NFKD", without_symbols)
    plain = decomposed.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"\s{2,}", " ", plain).strip()


def _windows_records() -> list[UsbRecord]:
    """Enumerate the USB tree from the Windows registry + cfgmgr32.

    Topology comes from each devnode's LOCATION_PATHS, the same property
    ``port_control.parse_location_paths`` reads, so the paths here and the
    ones in the LOCATION column are the same strings.
    """
    if sys.platform != "win32":
        # Only ever called on Windows; the check tells the type checker so on
        # another platform it does not read winreg's members.
        return []
    import winreg

    from termapy.port_control import (
        _DEVICE_ID_SEP,
        _cfgmgr32,
        _windows_location_paths,
        parse_location_paths,
    )

    if _cfgmgr32() is None:
        return []
    records: list[UsbRecord] = []
    seen: set[tuple[str, int | None]] = set()
    try:
        root = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            _DEVICE_ID_SEP.join(["SYSTEM", "CurrentControlSet", "Enum", "USB"]),
        )
    except OSError:
        return []
    with root:
        for hwid in _subkeys(winreg, root):
            try:
                hwid_key = winreg.OpenKey(root, hwid)
            except OSError:
                continue
            with hwid_key:
                for inst in _subkeys(winreg, hwid_key):
                    device_id = _DEVICE_ID_SEP.join(["USB", hwid, inst])
                    paths = _windows_location_paths(device_id, walk=False)
                    if not paths:
                        continue
                    path = parse_location_paths(paths)
                    if not path:
                        continue
                    interface = re.search(r"#USBMI\((\w+)\)", paths)
                    number = _interface_number(interface.group(1)) if interface else None
                    # parse_location_paths appends the interface tail; the
                    # tree keeps the two apart, so take the path alone.
                    path = path.split(":", 1)[0]
                    if (path, number) in seen:
                        continue
                    seen.add((path, number))
                    try:
                        node = winreg.OpenKey(hwid_key, inst)
                    except OSError:
                        continue
                    with node:
                        records.append(
                            UsbRecord(
                                path=path,
                                interface_number=number,
                                description=_clean_desc(_reg_value(winreg, node, "DeviceDesc")),
                                vid_pid=_vid_pid_from_hwid(hwid),
                                serial=inst if _looks_like_serial(inst) else None,
                                driver=_reg_value(winreg, node, "Service"),
                            )
                        )
    return records


def _subkeys(winreg_mod: ModuleType, key: object) -> list[str]:
    """Every immediate subkey name of ``key``."""
    names: list[str] = []
    i = 0
    while True:
        try:
            names.append(winreg_mod.EnumKey(key, i))
        except OSError:
            return names
        i += 1


def _reg_value(winreg_mod: ModuleType, key: object, name: str) -> str | None:
    """One registry value, or None if it isn't there."""
    try:
        value, _ = winreg_mod.QueryValueEx(key, name)
    except OSError:
        return None
    return str(value) if value else None


def _vid_pid_from_hwid(hwid: str) -> str | None:
    """``VID_0403&PID_6001&MI_00`` -> ``0403:6001``."""
    match = re.search(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", hwid, re.I)
    return f"{match.group(1).upper()}:{match.group(2).upper()}" if match else None


def _looks_like_serial(inst: str) -> bool:
    """True for a real serial number, False for a Windows ephemeral ID.

    Windows synthesizes an instance id like ``6&1c949859&0&0001`` for a
    device with no serial number; the ``&`` is what gives it away.
    """
    return "&" not in inst


SYSFS_USB_ROOT = "/sys/bus/usb/devices"


def _linux_records(root: str = SYSFS_USB_ROOT) -> list[UsbRecord]:
    """Enumerate the USB tree from sysfs.

    Linux does most of the work already: the directory names under
    ``/sys/bus/usb/devices`` *are* the topology.  ``1-8.4`` is a device,
    ``1-8.4:1.1`` is one of its interfaces, and ``usb1`` is a root hub.

    Args:
        root: Directory to read.  Overridable so the parse can be tested
            against a synthesized tree -- otherwise this function is only
            ever exercised on a Linux box with the right hardware
            attached, which is to say almost never.

    Returns:
        Flat records, or an empty list when the directory is absent (a
        kernel built without USB, or WSL without a device attached).
    """
    if not os.path.isdir(root):
        return []
    records: list[UsbRecord] = []
    for name in os.listdir(root):
        node = os.path.join(root, name)
        if name.startswith("usb"):
            # Root hub: sysfs calls it usb1, the topology calls it 1.
            path, number = name[3:], None
        elif ":" in name:
            device, _, tail = name.partition(":")
            path, number = device, _interface_number(tail.split(".", 1)[-1])
        else:
            path, number = name, None
        if not path or not re.match(r"^\d+(-[\d.]+)?$", path):
            continue
        if number is None:
            records.append(
                UsbRecord(
                    path=path,
                    description=_read(node, "product") or _read(node, "manufacturer"),
                    vid_pid=_linux_vid_pid(node),
                    serial=_read(node, "serial"),
                    driver=_link_name(os.path.join(node, "driver")),
                )
            )
        else:
            records.append(
                UsbRecord(
                    path=path,
                    interface_number=number,
                    description=_read(node, "interface"),
                    driver=_link_name(os.path.join(node, "driver")),
                )
            )
    return records


def _interface_number(text: str) -> int | None:
    """A bInterfaceNumber as the OS writes it (``"1"``), as the number; None when it is not one."""
    try:
        return int(text)
    except ValueError:
        return None


def _read(node: str, name: str) -> str | None:
    """One sysfs attribute, stripped, or None."""
    try:
        with open(os.path.join(node, name), encoding="utf-8") as handle:
            return handle.read().strip() or None
    except OSError:
        return None


def _link_name(path: str) -> str | None:
    """Basename of a sysfs symlink target (how a driver names itself)."""
    try:
        return os.path.basename(os.readlink(path)) or None
    except OSError:
        return None


def _linux_vid_pid(node: str) -> str | None:
    """``idVendor``/``idProduct`` as ``0403:6001``."""
    vid, pid = _read(node, "idVendor"), _read(node, "idProduct")
    return f"{vid.upper()}:{pid.upper()}" if vid and pid else None


class UnsupportedPlatform(Exception):
    """Raised when no backend exists for the current platform."""


def gather_usb_tree(
    source: UsbSource | None = None,
    facts_list: list | None = None,
    *,
    policy: PortPolicy | None = None,
) -> list[UsbNode]:
    """Return the USB tree for this machine, ports tagged.

    Under ``TERMAPY_ALLOWED_PORTS`` only allowed ports are tagged, and a
    node with no allowed port in it or below it loses its serial number,
    so the tree names no device the port listings hide.  The bus is the
    machine's, so an MCP server shows it only under ``TERMAPY_MCP_HOST_INFO``
    (``/port.usb`` needs ``host_info``).

    Args:
        source: Callable returning ``UsbRecord``s, used instead of
            enumerating.  Same injection contract as
            ``port_control.resolve_port_source`` -- it exists so callers
            can drive the tree against a known bus.
        facts_list: ChipFacts used to tag nodes that carry a serial port.
            None gathers them.
        policy: The port policy; None is this process's.

    Returns:
        Root nodes.

    Raises:
        UnsupportedPlatform: No backend for this platform.
    """
    if source is not None:
        records = list(source())
    elif not detect_usb_tree():
        raise UnsupportedPlatform(
            f"USB tree is not available on {sys.platform} (Windows and Linux only)"
        )
    elif sys.platform == "win32":
        records = _windows_records()
    else:
        records = _linux_records()
    roots = build_tree(records)
    from termapy.env_flags import port_policy

    policy = port_policy() if policy is None else policy
    if facts_list is None:
        from termapy.port_control import list_port_facts

        facts_list = list_port_facts(policy=policy)
    tag_serial_ports(roots, facts_list)
    if policy.in_force:
        for root in roots:
            _hide_serial_numbers_without_ports(root)
    return roots


def _hide_serial_numbers_without_ports(node: UsbNode) -> bool:
    """Blank the serial number of every node with no tagged port in it or below it.

    Returns:
        Whether ``node`` or a descendant carries a tagged port.
    """
    carries = node.port_name is not None
    for child in node.children:
        carries = _hide_serial_numbers_without_ports(child) or carries
    if not carries:
        node.serial = None
    return carries
