"""Built-in plugin: /dev.* -- device files: import a vendor register description.

The command surface only.  The format, the loader, instances and the
layered ``dev/`` folders live in :mod:`termapy.devices`; the converters in
:mod:`termapy.devices.converters`; the session merge in
:mod:`termapy.symbols.session`.  Core needs all of that at config load, so
none of it lives here (CLAUDE.md: infrastructure never lives under
``builtins/``).

- ``/dev.import <file> {format=...} {category=...} {to=cfg|global}
  {use=on|off}`` -- convert a vendor register description (CMSIS-SVD) into
  a LIBRARY and reference it from this config.  A converted part is a fact
  about silicon, so it is stored once; the config gets three lines saying
  it uses it.  The config's own ``lib/`` is the default so a checked-in
  config folder travels; ``to=global`` shares the part with every config.
- ``/dev.use <part> {at=NAME@ADDR ...}`` -- add a library part to this
  config, with where it sits on THIS board.
- ``/dev.list`` -- the devices THIS config loaded, with layer and placement.
  It stands in for the dev/ folder family's ``.list`` (a dev/ file IS a
  loaded device); ``.explore``, ``.show``, ``.dump``, ``.rename`` and
  ``.delete`` are the family's own, so ``/dev.delete <part>`` removes a
  part from this config and the devices reload.
- ``/dev.regs <device> {pattern}`` -- one loaded device's registers, from
  its file and never from the chip, with the flags that make a read or a
  masked write risky.
- ``/dev.lib {pattern}`` -- the parts the library holds.  A different
  question from ``/dev.list``: available, not installed.  The lib/
  folder's family hangs under it (``/dev.lib.explore``, ``.show``, ...),
  its ``.list`` the parts.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Final

from termapy import diag_log
from termapy.config import cfg_relative_path, not_found_message
from termapy.converters import DEVICE, read_source
from termapy.devices import (
    SUFFIX,
    device_dir,
    library_layers,
    library_path,
    load_devices_from_dir,
    parse_device,
    scan_libraries,
    scan_library,
    write_library_part,
)
from termapy.devices.converters import FORMATS, find_converter
from termapy.folder_ops import build_folder_subcommands
from termapy.folders import ensure_folder, write_atomic
from termapy.help_dynamic import compose, state_line
from termapy.matching import closest, did_you_mean, matches
from termapy.plugins import BoundaryException, CapabilitySet, CmdResult, Command, UsageError
from termapy.plugins.params import ParamSpec
from termapy.symbols import (
    get_device_errors,
    get_devices,
    get_table,
    install_devices,
    parse_number,
)
from termapy.symbols.format import (
    device_columns,
    device_error_records,
    device_records,
    hex_addr,
    library_columns,
    library_records,
    register_columns,
    register_records,
)

if TYPE_CHECKING:
    from termapy.plugins import PluginContext


def _plugin_converters(ctx: PluginContext) -> tuple:
    """Device converters the active config's plugin folders loaded.

    Filtered to ``KIND = "device"``: the engine holds every kind in one
    list, and a symbol converter must never be offered as a device format.
    """
    internal = getattr(ctx, "internal", None)
    specs = getattr(internal, "converters", ()) or ()
    return tuple(spec for spec in specs if spec.kind == DEVICE)


def _known_formats(ctx: PluginContext) -> list[str]:
    extra = [spec.format for spec in _plugin_converters(ctx)]
    return list(FORMATS) + [name for name in extra if name not in FORMATS]


# ── Handlers ─────────────────────────────────────────────────────────────────
# A handler's docstring is its developer help: /help.dev <command> prints it
# and developer /search indexes it, so keep it true (registry handler-docstring).


def _handler_import(ctx: PluginContext, args: str) -> CmdResult:
    """Convert a vendor file into a library and reference it from this config."""
    raw = str(ctx.arg("file") or "")
    fmt = ctx.arg("format") or ""
    if not raw:
        raise UsageError()
    # Reading an arbitrary path is a parse/existence oracle under MCP;
    # contain to the sandbox unless the operator opted out.
    ctx.fs.guard_external_path(raw, "Source path")
    path = cfg_relative_path(ctx.config_path, raw)
    if not path.is_file():
        message = not_found_message("Source file", raw, ctx.config_path)
        # A part name where a file belongs: the part is already converted,
        # and the command that adds it is /dev.use.
        parts = scan_libraries(_library_layers(ctx))[0]
        named = next(
            (part.device for part in parts if part.device.casefold() == raw.strip().casefold()),
            None,
        )
        if named:
            message += did_you_mean([f"{ctx.prefix}dev.use {named}"])
        return CmdResult.fail(msg=message)
    try:
        data, text = read_source(path)
    except OSError as e:
        return CmdResult.fail(msg=f"Read error: {e}")
    spec = find_converter(fmt, text, extra=_plugin_converters(ctx), data=data)
    if spec is None:
        subject = fmt if fmt else path.name
        return CmdResult.fail(
            msg=f"Unknown device format: {subject} (formats: {', '.join(_known_formats(ctx))})"
        )
    try:
        doc = spec.convert(spec.source_of(data, text))
    # A plugin converter is third-party code on the dispatch path.
    except BoundaryException as e:
        diag_log.exception("device converter %s raised on %s", spec.format, path)
        return CmdResult.fail(
            msg=f"Converter error: {spec.format}: {type(e).__name__}: {e}{diag_log.traceback_note()}"
        )
    if not isinstance(doc, dict) or not doc.get("registers"):
        return CmdResult.fail(msg=f"No registers found in {path.name} ({spec.format})")
    doc = dict(doc)
    doc["source"] = f"{path.name}: {doc.get('source', '')}".rstrip(": ")
    # The converter's output goes through the same validation as a
    # hand-written file: a converter that emits a bad document is a
    # converter bug, and it is named as one.
    try:
        device = parse_device(doc)
    except ValueError as e:
        return CmdResult.fail(msg=f"Converter error: {spec.format}: {e}")
    # The part goes in a LIBRARY, once; the config gets a reference.  A
    # converted part is a fact about silicon, not about this board, and a
    # 2517-register MCU copied per config is megabytes duplicated to
    # customize nothing.  The default library is the CONFIG's own lib/, so
    # a checked-in config folder carries its parts and its references
    # resolve on any machine; `to=global` shares the part with every
    # config here instead.  `use=off` stops after the library write
    # (import as a librarian, without touching the board in front of you).
    # There is deliberately no "write a full copy into dev/" option: the
    # loader still accepts a self-contained file there for a hand-written
    # part, but an IMPORTED part is never this board's alone.
    target = _target_layer(ctx, str(ctx.arg("to") or "cfg"))
    if isinstance(target, CmdResult):
        return target
    library, label = target
    dest = library_path(library, doc, str(ctx.arg("category") or ""))
    existing = _already_defined(library, device.name, dest)
    if existing is not None:
        return CmdResult.fail(
            msg=f"Device {device.name} is already defined by {existing}; remove it first"
        )
    try:
        write_library_part(library, dest, doc)
    except OSError as e:
        return CmdResult.fail(msg=f"Write error: {e}")
    relative = dest.relative_to(library).as_posix()
    shown = f"lib/{relative}" if label == "global" else f"{label}/lib/{relative}"
    peripherals = len({register.peripheral for register in device.registers()})
    ctx.io.result(
        f"Imported {len(device)} registers for {device.name} from {path.name} "
        f"({spec.format}) -> {shown}",
        "green",
    )
    ref_path = ""
    if bool(ctx.arg("use")):
        written = _write_reference(ctx, device.name, ())
        if isinstance(written, CmdResult):
            return written
        ref_path = str(written)
        _reload(ctx)
        ctx.io.output(f"  {peripherals} peripherals; referenced by dev/{written.name}")
    else:
        ctx.io.output(
            f"  {peripherals} peripherals; {ctx.prefix}dev.use {device.name} "
            f"to add it to this config"
        )
    data = device_records([device])[0] | {
        "format": spec.format,
        "path": str(dest),
        "layer": label,
        "relative": relative,
        "reference": ref_path,
    }
    return CmdResult.ok(value=len(device), data=data)


def _already_defined(library: Path, name: str, dest: Path) -> str | None:
    """The library path already holding ``name``, when it is not ``dest``."""
    for part in scan_library(library)[0]:
        if part.device == name and part.path != dest:
            return part.path.relative_to(library).as_posix()
    return None


def _write_reference(
    ctx: PluginContext,
    part: str,
    instances: tuple[dict[str, object], ...],
) -> Path | CmdResult:
    """Write ``dev/<part>.device.json`` as a reference to a library part."""
    folder = device_dir(ctx.config_path)
    dest = folder / f"{part}{SUFFIX}"
    for existing in load_devices_from_dir(folder, library=_library_layers(ctx)).devices:
        if existing.name == part and existing.path != dest:
            return CmdResult.fail(
                msg=f"Device {part} is already defined by "
                f"{existing.path.name if existing.path else '?'}; remove it first"
            )
    doc: dict[str, object] = {"device_version": 1, "ref": part}
    if instances:
        doc["instances"] = list(instances)
    try:
        ensure_folder(folder)
        write_atomic(dest, json.dumps(doc, indent=2) + "\n")
    except OSError as e:
        return CmdResult.fail(msg=f"Write error: {e}")
    return dest


def _handler_list(ctx: PluginContext, args: str) -> CmdResult:
    """What THIS config loaded: one row per device, with its layer, and one per file that did not load.

    A ``dev/`` file that failed (bad JSON, a duplicate part, a register two
    parts claim) is a row too, its PROBLEM column saying why, so the list
    never answers empty while ``/dev.dump`` prints the file (review
    2026-11-26, F18).
    """
    records = device_records(get_devices(ctx)) + device_error_records(get_device_errors(ctx))
    return CmdResult.table("devices", "device", device_columns(), records)


def _handler_regs(ctx: PluginContext, args: str) -> CmdResult:
    """One loaded device's registers, from its file: address, access and hazard flags.

    Reads the registers as loaded, never the chip, so it is safe on a live
    board: some registers change state when read (``read_effect``) and
    some must not be mask-written (``rmw: false``), and FLAGS shows both
    before anyone runs a ``/mem.*`` command on them.
    """
    name = str(ctx.arg("device") or "")
    pattern = str(ctx.arg("pattern") or "").strip()
    device = next((device for device in get_devices(ctx) if device.name == name), None)
    if device is None:
        hint = did_you_mean(closest(name, (loaded.name for loaded in get_devices(ctx))))
        return CmdResult.fail(
            msg=f"Unknown device: {name}"
            + (hint or f" (try {ctx.prefix}dev.list to see what is loaded)")
        )
    # A name pattern (registry name-one-matcher) over the register AND its
    # peripheral, so "SERCOM0" finds a block and "*_CTRLA" a register.
    matched = [
        register
        for register in device.registers()
        if matches(register.symbol.name, pattern) or matches(register.peripheral, pattern)
    ]
    table = get_table(ctx)
    return CmdResult.table(
        f"{device.name} '{pattern}'" if pattern else device.name,
        "register",
        register_columns(),
        register_records(matched, address_bits=table.address_bits if table else 32),
    )


def _handler_use(ctx: PluginContext, args: str) -> CmdResult:
    """Add a library part to THIS config, with where it sits on this board."""
    part = str(ctx.arg("part") or "").strip()
    if not part:
        raise UsageError()
    parts = scan_libraries(_library_layers(ctx))[0]
    match = next((p for p in parts if p.device == part), None)
    if match is None:
        hint = did_you_mean(closest(part, (library_part.device for library_part in parts)))
        return CmdResult.fail(
            msg=f"Unknown library part: {part}"
            + (hint or f" (try {ctx.prefix}dev.lib to see what there is)")
        )
    placements = str(ctx.arg("at") or "").split()
    instances = _parse_placements(placements)
    if isinstance(instances, CmdResult):
        return instances
    if match.relocatable and not instances:
        # Known from the library header, so refused before anything is
        # written: a relocatable part never inherits the library's example
        # placement, and a reference without one cannot load.
        return CmdResult.fail(
            msg=f"{part} needs placement: it is relocatable, so give at least "
            f"one NAME@ADDRESS ({ctx.prefix}dev.use {part} at=ADC1@0x60000000)"
        )
    written = _write_reference(ctx, part, instances)
    if isinstance(written, CmdResult):
        return written
    errors = _reload(ctx)
    loaded = next((d for d in get_devices(ctx) if d.name == part), None)
    if loaded is None:
        # The reference wrote but would not load.  Leaving the file behind
        # would make every later load report the same error, so it goes;
        # and the loader's own verdict -- a bad register row, an instance
        # name that is not an identifier, a register-name clash with a
        # device already loaded -- is the message, not a guess at the cause.
        written.unlink(missing_ok=True)
        _reload(ctx)
        prefix = f"{written.name}: "
        problem = next(
            (error[len(prefix) :] for error in errors if error.startswith(prefix)),
            "it did not load",
        )
        return CmdResult.fail(msg=f"{part} not added: {problem}")
    where = " ".join(
        f"{instance.name}@{hex_addr(instance.base)}"
        for instance in loaded.instances
        if instance.name
    )
    ctx.io.result(
        f"Using {part}: {len(loaded)} registers"
        f"{' at ' + where if where else ''} -> dev/{written.name}",
        "green",
    )
    return CmdResult.ok(
        value=len(loaded),
        data=device_records([loaded])[0] | {"reference": str(written)},
    )


def _parse_placements(
    tokens: list[str],
) -> tuple[dict[str, object], ...] | CmdResult:
    """``NAME@ADDR`` tokens -> instance objects, or the failure to return."""
    instances: list[dict[str, object]] = []
    for token in tokens:
        name, _, addr = token.partition("@")
        if not name or not addr:
            return CmdResult.fail(msg=f"Invalid placement: {token} (expected NAME@ADDRESS)")
        base = parse_number(addr)
        if base is None:
            return CmdResult.fail(msg=f"Invalid address: {addr}")
        # Hex in the file: a human reads the reference, and 0x60001000
        # says something that 1610616832 does not.
        instances.append({"name": name, "base": f"0x{base:08X}"})
    return tuple(instances)


def _handler_lib(ctx: PluginContext, args: str) -> CmdResult:
    """What the LIBRARY holds -- parts available to use, none of them loaded."""
    pattern = str(ctx.arg("pattern") or "").strip()
    parts, errors = scan_libraries(_library_layers(ctx))
    for error in errors:
        ctx.io.output(f"Library: {error}", "yellow")
    # A name pattern (registry name-one-matcher) over name AND category, so
    # "microchip" finds a vendor folder and "pic32cm*" finds a family.
    matched = [
        part for part in parts if matches(part.device, pattern) or matches(part.category, pattern)
    ]
    loaded = frozenset(device.name for device in get_devices(ctx))
    return CmdResult.table(
        f"library '{pattern}'" if pattern else "library",
        "part",
        library_columns(),
        library_records(matched, loaded),
    )


def _library_layers(ctx: PluginContext) -> list[tuple[Path, str]]:
    """The library layers, via the engine (it owns the global root).

    A hand-built test context may have no forwarder; then resolve with
    the real global root, which is what the engine would do unconfigured.
    """
    forward = getattr(getattr(ctx, "internal", None), "library_layers", None)
    return forward() if callable(forward) else library_layers(ctx.config_path)


def _target_layer(ctx: PluginContext, to: str) -> tuple[Path, str] | CmdResult:
    """The ``(folder, label)`` an import writes to: ``cfg`` (default) or ``global``."""
    layers = _library_layers(ctx)
    if to == "global":
        return layers[0]
    if to == "cfg":
        # /dev.import declares config_loaded, so the config's layer is last.
        return layers[-1]
    return CmdResult.fail(msg=f"Invalid to: {to} (use cfg or global)")


def _reload(ctx: PluginContext) -> list[str]:
    """Re-scan the dev/ folders through the engine (it knows the global root).

    Returns the load errors (``"<file>: <problem>"``), each already
    reported on the output channel, so a command that just wrote a file
    can say why ITS file did not load.  A hand-built test context may have
    no forwarder; then re-resolve with the real global root, which is what
    the engine would do unconfigured.
    """
    reload = getattr(getattr(ctx, "internal", None), "reload_devices", None)
    if callable(reload):
        return list(reload())
    from termapy.devices import resolve_devices

    devices, errors = resolve_devices(ctx.config_path)
    for error in errors:
        ctx.io.output(f"Device: {error}", "yellow")
    install_devices(ctx, devices, errors)
    return errors


# ── Dynamic long_help ─────────────────────────────────────────────────────────


_GRAMMAR_HELP: Final[str] = (
    "A device file is a part's registers as data, merged over the build's symbols\n"
    "at load and untouched by {prefix}sym.import.  Parts live ONCE in a library -- the\n"
    "config's own lib/ (default; check the folder in and it still works) or the\n"
    "shared termapy_cfg/lib/ -- and a config says which it uses with a three-line\n"
    "dev/ file:\n"
    "\n"
    "  {prefix}dev.import ATSAME54P20A.svd          - convert into <cfg>/lib/, use it here\n"
    "  {prefix}dev.import p.svd to=global           - into termapy_cfg/lib/, for every config\n"
    "  {prefix}dev.import p.svd category=mcu/pic32  - file it under <lib>/<vendor>/mcu/pic32\n"
    "  {prefix}dev.import p.svd use=off             - library only, do not add it here\n"
    "  {prefix}dev.use <part>                       - add a library part to this config\n"
    "  {prefix}dev.use <part> at=ADC1@0x60000000    - ... and say where it sits\n"
    "  {prefix}dev.list                             - what this config has loaded\n"
    "  {prefix}dev.regs <device> {pattern}          - its registers, hazards flagged\n"
    "  {prefix}dev.lib {pattern}                    - what the library offers\n"
    "  {prefix}dev.delete <part>                    - remove a part from this config, after a yes\n"
    "\n"
    "Storing a part once is the point: a 2500-register MCU is a fact about the\n"
    "silicon, not about one board, and the reference keeps this board's addresses\n"
    "so re-importing a newer conversion cannot lose them.  A self-contained\n"
    "dev/*.device.json still works for a one-off part.  {prefix}sym.info lists loaded\n"
    "devices, {prefix}sym.search finds registers, {prefix}mem.* reads them by name.  Vendor SVDs\n"
    "come from the chip vendor's CMSIS pack or the cmsis-svd-data repository.\n"
    "See {prefix}help devices."
)


def _long_help(ctx: PluginContext) -> str:
    devices = get_devices(ctx)
    state = ", ".join(f"{device.name} ({len(device)})" for device in devices) or "none"
    return compose(state_line("devices", state), _GRAMMAR_HELP)


# ── COMMAND (must be at end of file) ──────────────────────────────────────────
# The dev/ folder's family, its .list the loaded devices rather than the
# files: a dev/ file IS a loaded device (or a reference to a library part), so
# the devices with their layer and placement are the listing a person wants
# (registry folder-family-from-table lets a family replace .list alone).
_FOLDER_SUBS = build_folder_subcommands("dev")
_FOLDER_SUBS["list"] = Command(
    help="List the devices this config has loaded, with their layer and placement, and the files that did not load.",
    handler=_handler_list,
    shows=True,
    state=True,
)
# The lib/ folder's family, its .list the parts: the library is a nested
# vendor/type/family tree, so its root-level files say nothing.
_LIB_PATTERN = ParamSpec(
    "pattern",
    "str",
    positional=True,
    rest=True,
    help="filter by part or category: pic32 contains, pic32cm* a glob",
)
_LIB_SUBS = build_folder_subcommands("lib")
_LIB_SUBS["list"] = Command(
    params=[_LIB_PATTERN],
    help="List the parts the device library holds (available, not loaded).",
    handler=_handler_lib,
    shows=True,
    state=True,
)
COMMAND = Command(
    group="devices",
    name="dev",
    maturity="preview",
    help="Device files: a part's registers as data (see {prefix}help devices).",
    intro=(
        "A part's registers as data, from a vendor's register file, so {prefix}mem "
        "can read and write them by name. Import a part into a library, then add it "
        "to this config."
    ),
    long_help=_long_help,
    sub_commands={
        "import": Command(
            params=[
                ParamSpec(
                    "file",
                    "path",
                    positional=True,
                    required=True,
                    rest=True,
                    help="vendor register description to convert (CMSIS-SVD)",
                ),
                # A str, not an enum: plugin folders add converters at
                # runtime, so the valid set is not knowable at import.
                ParamSpec(
                    "format",
                    "str",
                    help=f"file format ({', '.join(FORMATS)}, or a plugin "
                    "converter); omitted = sniff the file",
                ),
                ParamSpec(
                    "category",
                    "str",
                    help="sub-path under the vendor in lib/ (mcu/pic32cm)",
                ),
                ParamSpec(
                    "to",
                    "str",
                    default="cfg",
                    help="which library: cfg (this config's lib/, default) or global",
                ),
                ParamSpec(
                    "use",
                    "bool",
                    default=True,
                    help="also add it to this config (off = library only)",
                ),
            ],
            help="Convert a vendor register description (CMSIS-SVD) into this config's library and use it here.",
            handler=_handler_import,
            needs=CapabilitySet.CONFIG_LOADED,
        ),
        "regs": Command(
            params=[
                ParamSpec(
                    "device",
                    "str",
                    positional=True,
                    required=True,
                    help="loaded device name (see {prefix}dev.list)",
                ),
                ParamSpec(
                    "pattern",
                    "str",
                    positional=True,
                    help="filter by register or peripheral: SERCOM0 contains, *_CTRLA a glob",
                ),
            ],
            help="List a loaded device's registers from its file (never the chip), flagging risky reads and writes.",
            handler=_handler_regs,
            shows=True,
        ),
        "use": Command(
            params=[
                ParamSpec(
                    "part",
                    "str",
                    positional=True,
                    required=True,
                    help="library part name (see {prefix}dev.lib)",
                ),
                ParamSpec(
                    "at",
                    "str",
                    rest=True,
                    help="placement for a relocatable part: NAME@ADDR ...",
                ),
            ],
            help="Add a library part to this config, with where it sits on this board.",
            handler=_handler_use,
            needs=CapabilitySet.CONFIG_LOADED,
        ),
        "lib": Command(
            params=[_LIB_PATTERN],
            help="The device library: list its parts, or manage this config's lib/ folder.",
            intro=(
                "The library holds the parts a config picks from with {prefix}dev.use; "
                "nothing in it loads. This config's lib/ sits over the shared "
                "termapy_cfg/lib/, and these commands work on this config's."
            ),
            handler=_handler_lib,
            shows=True,
            state=True,
            sub_commands=_LIB_SUBS,
        ),
        **_FOLDER_SUBS,
    },
)
