"""Built-in plugin: /mem.* -- device memory over the MEM spec or a template.

The command surface only.  The engine (:mod:`termapy.memory`) speaks the
wire, chunks to the device's block limit and checks continuity; the typed
layer (:mod:`termapy.memory_views`) turns bytes into scalars, characters
and named register bits; this file wires both to ``ctx.serial``, resolves
addresses through the symbol table, renders, and writes the audit line
for everything that mutates.

Subcommands:

- ``/mem.dump <target> {len} {type}`` -- hexdump (u8) or word/decimal/float
  columns; ``addr=``/``ascii=`` toggle the columns (both off = bare values).
- ``/mem.read <target> {type}`` -- ONE typed value: a scalar, a char, a
  named register field (``U1MODE.ON``), a bit (``.15``) or slice (``.4-6``).
- ``/mem.write <target> <value>`` -- a named scalar (a typed symbol, or
  one the size of a scalar): a number at its width; an address, an offset
  or an array: hex bytes; a bit/field suffix: an atomic masked write
  (``MEM.M``) or RMW fallback.

A NAMED target stays inside its symbol: a read's type and a write's bytes
may not run past its end, and an ``access: ro`` symbol (code, constants,
read-only registers) refuses every write.  A literal address is not
bounded -- it names nothing.
- ``/mem.or|and|xor|clear <target> <mask>``, ``/mem.not <target>`` -- the
  boolean set on one word (``clear`` = ``word &= ~mask``).
- ``/mem.str <target> {max}`` -- a NUL-terminated string, first class.
- ``/mem.info`` -- how termapy talks to this device's memory, and why.
  Bare ``/mem`` is an alias: the status page doubles as the check.

The device's facts (dialect, block limit, address width, byte order,
atomic modify) come from the profile's ``memory`` block, else -- for the
native dialect -- from the device's ``MEM.INFO`` answer, else from the
defaults; the answer is cached in ``ctx.ns("memory")`` for the connection
and dropped on connect / config load.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Final, Literal

from termapy.defaults import cfg_value
from termapy.devices import distinct_spans, registers_in_range, span_groups
from termapy.memory import (
    DeviceMemoryError,
    Dialect,
    Memory,
    MemoryInfo,
    TemplateDialect,
    dump_rows,
    make_dialect,
    resolve_info,
    row_record,
)
from termapy.memory_views import (
    SCALARS,
    TYPE_TOKENS,
    BitTarget,
    decode_scalar,
    decode_words,
    encode_scalar,
    escape_text,
    extract_bits,
    is_word_spec,
    mask_pair,
    parse_scalar_value,
    render_char,
    render_value,
    resolve_bit_target,
    scalar_size,
    symbol_columns,
)
from termapy.plugins import CapabilitySet, CmdResult, Command, TextLine, state_message
from termapy.plugins.params import ParamSpec
from termapy.plugins.waiting import keeps_timing, stopped, wait
from termapy.protocol.core import apply_format, column_value, parse_hex
from termapy.scripting import run_with_waits, split_waits, strip_ansi
from termapy.symbols import Address, get_table, parse_address, parse_number, symbolic_name
from termapy.symbols.format import hex_addr
from termapy.symbols.session import get_devices
from termapy.symbols.table import SCALAR_BY_SIZE
from termapy.variables import launch_var

if TYPE_CHECKING:
    from termapy.devices import Register
    from termapy.plugins import KvRow, PluginContext
    from termapy.symbols import SymbolTable

MEMORY_NS: Final[str] = "memory"
_DEFAULT_DUMP_LEN: Final[int] = 64
_DEFAULT_STR_MAX: Final[int] = 256
# Registers named in a bulk-read refusal before it says "+N more".
_BULK_NAMES_SHOWN: Final[int] = 4
# Wall-clock cap for one block exchange.  A 64-byte row block is ~250
# bytes on the wire: ~22 ms at 115200, ~260 ms at 9600.
_EXCHANGE_TIMEOUT_MS: Final[int] = 1000

# The frontends an audit line names, as the FRONT_END launch var spells them.
_ORIGINS: Final[frozenset[str]] = frozenset({"tui", "cli", "mcp"})


# ── lifecycle: the device-info cache lives for one connection ───────────────


def on_connect(ctx: PluginContext) -> None:
    """A new connection may be a different device: forget its MEM.INFO."""
    ctx.ns(MEMORY_NS).clear()


# ── helpers ────────────────────────────────────────────────────────────────


def _exchange_factory(ctx: PluginContext, dialect: Dialect) -> Callable[[str], str]:
    """The engine's ``exchange``: claim, drain, send, read until the reply ends.

    ``read_raw`` returns at the first silence gap (the dialect's
    ``settle_ms``, else the transport's default), so a reply that arrives
    in bursts is read again until the dialect says it is complete or the
    exchange timeout expires; the engine reports what it got.  ANSI color
    is stripped so a monitor with color on still parses.
    """
    encoding = cfg_value(ctx.cfg, "encoding")

    def exchange(command: str) -> str:
        buffer = bytearray()
        with ctx.serial.io():
            ctx.serial.drain()
            ctx.serial.send(command)
            deadline = time.monotonic() + _EXCHANGE_TIMEOUT_MS / 1000
            while True:
                remaining_ms = int((deadline - time.monotonic()) * 1000)
                if remaining_ms <= 0:
                    break
                chunk = ctx.serial.read_raw(
                    timeout_ms=remaining_ms,
                    frame_gap_ms=dialect.settle_ms,
                )
                if not chunk:
                    break
                buffer.extend(chunk)
                if dialect.complete(strip_ansi(buffer.decode(encoding, errors="replace"))):
                    break
        return strip_ansi(buffer.decode(encoding, errors="replace"))

    return exchange


def _profile_block(ctx: PluginContext) -> dict[str, Any] | None:
    profile = ctx.ns("active_profile")
    block = profile.get("memory") if isinstance(profile, dict) else None
    return block if isinstance(block, dict) else None


def _memory_info(ctx: PluginContext, *, refresh: bool = False) -> MemoryInfo:
    """Resolve the device facts, asking ``MEM.INFO`` once per connection.

    The device is only asked when the profile names the native dialect
    (or none) and does not already fix the block limit -- a device with
    its own grammar would answer the query with noise, and its profile
    block is exactly what says so.
    """
    block = _profile_block(ctx)
    cache = ctx.ns(MEMORY_NS)
    if refresh:
        cache.pop("queried", None)
    native = block is None or block.get("dialect") in (None, "termapy")
    if native and not cache.get("queried") and (block is None or "max_block" not in block):
        cache["queried"] = True
        try:
            probe = Memory(_exchange_factory(ctx, Memory(lambda _: "").dialect))
            cache["device_info"] = probe.query_info()
        except DeviceMemoryError as e:
            cache["device_info"] = None
            cache["device_error"] = str(e)
    return resolve_info(block, cache.get("device_info") if native else None)


def _engine(ctx: PluginContext) -> Memory | CmdResult:
    """A :class:`Memory` for this connection, or the failure to return.

    A device that never answered ``MEM.INFO`` (no profile block to vouch
    for it either) is remembered as having no memory interface: every
    command refuses instantly with the cached verdict instead of paying
    a fresh exchange timeout, until ``/mem.info`` re-probes or the
    connection changes.  A profile block is the author vouching for the
    device, so its presence always proceeds.
    """
    info = _memory_info(ctx)
    cache = ctx.ns(MEMORY_NS)
    if _profile_block(ctx) is None and cache.get("queried") and cache.get("device_info") is None:
        return CmdResult.fail(
            msg=(
                f"No memory interface on this device "
                f"({cache.get('device_error', 'no MEM.INFO answer')}). "
                f"Load a profile memory block or retry with {ctx.prefix}mem.info."
            )
        )
    try:
        dialect = make_dialect(info, _profile_block(ctx))
    except ValueError as e:
        return CmdResult.fail(msg=str(e))
    return Memory(_exchange_factory(ctx, dialect), info, dialect)


def _resolve(
    ctx: PluginContext,
    target: str,
    *,
    suffix_ok: bool = False,
    reads: bool = False,
    writes: bool = False,
) -> Address | CmdResult:
    """The address a token names, or the failure to return.

    Args:
        ctx: Plugin context.
        target: The address token as typed.
        suffix_ok: Allow a trailing ``.bit`` / ``.field`` (read and write).
        reads: True when the command will READ the target -- including the
            read half of a read-modify-write, which is why ``/mem.or`` and
            ``/mem.not`` pass it.  Gates ``access: "wo"``, where a read
            returns whatever the silicon leaves on the bus.
        writes: True when the command will WRITE the target.  Gates
            ``access: "ro"``: code, constants and read-only registers.
    """
    try:
        parsed = parse_address(target, get_table(ctx))
    except ValueError as e:
        return CmdResult.fail(msg=str(e))
    if parsed.suffix and not suffix_ok:
        return CmdResult.fail(
            msg=f"Unsupported address suffix here: .{parsed.suffix} (use {ctx.prefix}mem.read or {ctx.prefix}mem.write)"
        )
    symbol = parsed.symbol
    if reads and symbol is not None and symbol.access == "wo":
        return CmdResult.fail(
            msg=(
                f"Read refused: {symbol.name} is access: wo (write-only); "
                f"the value read back is not the value written"
            )
        )
    if writes and symbol is not None and symbol.access == "ro":
        return CmdResult.fail(msg=f"Write refused: {symbol.name} is access: ro (read-only)")
    return parsed


def _scalar_type(parsed: Address) -> str:
    """The scalar a NAMED whole symbol holds, or ``""``.

    Its declared type when that is a scalar and the symbol is one of it
    (an ELF types an array by its element, so a ``u32`` symbol of 44 bytes
    is eleven values, not one); a register word, typed by bit fields or
    not at all, as the unsigned integer of its size
    (:data:`SCALAR_BY_SIZE`).  ``""`` for an address, an offset or field
    into a symbol, an array, and a struct (a layout of byte columns):
    those are bytes.
    """
    symbol = parsed.symbol
    if symbol is None or parsed.offset or parsed.suffix:
        return ""
    if symbol.type in SCALARS:
        return symbol.type if symbol.size in (0, SCALARS[symbol.type][1]) else ""
    if symbol.type and not is_word_spec(symbol.type):
        return ""
    return SCALAR_BY_SIZE.get(symbol.size, "")


def _room(parsed: Address) -> int | None:
    """Bytes from a named target to its symbol's end, or None when unbounded.

    Only a target INSIDE a sized symbol is bounded.  A literal address
    names nothing, a linker global (size 0) has no end, and an offset
    outside the symbol is the user exploring around it, not naming it.
    """
    symbol = parsed.symbol
    if symbol is None or symbol.size <= 0 or not 0 <= parsed.offset < symbol.size:
        return None
    return symbol.size - parsed.offset


def _labeler(table: SymbolTable | None) -> Callable[[int], str] | None:
    if table is None:
        return None

    def label(addr: int) -> str:
        symbol = table.lookup(addr)
        return symbolic_name(symbol, addr) if symbol is not None else ""

    return label


def _origin() -> str:
    front_end = launch_var("FRONT_END")
    return front_end if front_end in _ORIGINS else "unknown"


def _verbose(ctx: PluginContext) -> bool:
    """True at the ``verbose`` output level.

    The memory commands add a locator or before/after clause only when
    verbose: the answer itself is on the result channel (quiet+), so a
    read, write or mask still prints its value at any level, while the
    ``(word 0x.. at 0x..)`` / ``(was ..)`` detail appears only when asked
    for it.  Consistent with the ``/mem.dump`` address column, which is
    verbose too (see the handler).
    """
    return ctx.output_level == "verbose"


def _normal_or_louder(ctx: PluginContext) -> bool:
    """True at ``normal`` or ``verbose`` -- the level floor for the ASCII column and row labels."""
    return ctx.output_level in ("normal", "verbose")


def _where(parsed: Address, bits: int) -> str:
    """``0x00001000  gTemp`` when the user named a symbol, else the address."""
    addr_hex = hex_addr(parsed.addr, bits)
    if parsed.symbol is not None and parsed.offset == 0:
        return f"{addr_hex}  {parsed.symbol.name}"
    return addr_hex


def _register_names(hit: list[Register], first: str) -> str:
    """Every register name in ``hit``, the one the user typed leading.

    The one producer of the ``regs=`` field, shared by the read log and
    the write audit so a grep for a register finds both.  Every mode
    alias is listed, so a grep for any of them finds the line; the typed
    name leads, so the line reads as the act the user performed rather
    than as its alphabetical twin.
    """
    ordered = sorted(hit, key=lambda register: register.symbol.name != first)
    return " ".join(register.symbol.name for register in ordered)


def _audit(
    ctx: PluginContext,
    verb: str,
    parsed: Address,
    addr: int,
    before: bytes | None,
    after: bytes,
    bits: int,
) -> None:
    """The one line that makes "let the agent poke" defensible.

    ``regs=`` names every device register the written span touches (a RAM
    line carries none) -- the same field the read log writes, so a grep
    for ``INTFLAG`` finds its writes as well as its reads.  ``before=?``
    marks a pre-read the read gates skipped (:func:`_pre_read_skip`).
    """
    hit = registers_in_range(get_devices(ctx), addr, len(after))
    regs = f" regs={_register_names(hit, _named(parsed))}" if hit else ""
    was = before.hex().upper() if before is not None else "?"
    ctx.io.log(
        "#",
        f"{verb} {hex_addr(addr, bits)} before={was} after={after.hex().upper()}"
        f"{regs} origin={_origin()}",
    )


def _pre_read_skip(ctx: PluginContext, parsed: Address, length: int) -> str:
    """Why the write path must not read its target first, or ``""``.

    The plain ``/mem.write`` reads its target before writing so the audit
    line can say ``before=``.  The register cannot tell which verb the
    user typed -- it sees a read -- so that read answers to the read
    gates like any other: a write-only register hands back bus noise, and
    a ``read_effect`` register pops or clears on the way past.  The read
    commands allow a NAMED read_effect read as a deliberate, logged act;
    here the user asked for a write and nothing else, so the read is
    skipped and the audit line says ``before=?``.

    Skipped, never fatal: the write is the deliberate act (once you name
    it, it is your call).  A span over several registers is no reason to
    skip either -- the write touches every one of those bytes anyway --
    and reads of plain memory are never skipped.
    """
    for register in registers_in_range(get_devices(ctx), parsed.addr, length):
        if register.symbol.access == "wo":
            return f"{register.symbol.name} is access: wo"
        if register.symbol.read_effect:
            return f"{register.symbol.name} is read_effect"
    return ""


def _masked_write_gate(parsed: Address) -> CmdResult | None:
    """Refuse a masked write whose READ half is the hazard, or None.

    A bit, field or mask write is a read-modify-write -- atomic on the
    device (``MEM.M``) or host-side -- and the read half is where a
    register bites: on ``rmw: false`` (W1C / self-clearing) writing the
    word back clears flags the user never named; on ``access: wo`` the
    word read back is bus noise, so every other bit of the result is
    undefined; on ``read_effect`` the read pops or clears device state.
    A whole-word ``/mem.write`` stays allowed on all three -- it reads
    nothing first (:func:`_pre_read_skip`) -- which is what the message
    says to do.  A literal address names no symbol and passes.
    """
    symbol = parsed.symbol
    if symbol is None:
        return None
    if not symbol.rmw:
        reason = "rmw: false (W1C/self-clearing)"
    elif symbol.access == "wo":
        reason = "access: wo (write-only: the word read back is bus noise)"
    elif symbol.read_effect:
        reason = "read_effect (reading it changes device state)"
    else:
        return None
    return CmdResult.fail(msg=f"RMW refused: {symbol.name} is {reason}; write the whole word")


def _default_dump_len(parsed: Address) -> int:
    """How many bytes a ``/mem.dump`` with no length reads.

    A named symbol dumps ITSELF: ``/mem.dump UMODE`` is 4 bytes because
    that is how big UMODE is, the same sizing ``/mem.read`` already does.
    The flat 64 stays for what has no size to consult -- a bare address,
    a linker global (size 0), or a symbol read at an offset, where the
    user is exploring rather than naming a thing.

    Without this a named register dumps 64 bytes from its address and
    sweeps its neighbors, which the bulk-read gate then refuses -- turning
    the most natural spelling into an error.  It was wrong for RAM too:
    ``/mem.dump gTemp`` meant a 2-byte variable plus 62 bytes of whatever
    the linker happened to put after it.
    """
    symbol = parsed.symbol
    if symbol is not None and symbol.size > 0 and parsed.offset == 0:
        return symbol.size
    return _DEFAULT_DUMP_LEN


def _guard_bulk_read(
    ctx: PluginContext,
    parsed: Address,
    length: int,
) -> CmdResult | None:
    """Refuse a multi-register read that reaches into peripheral space.

    A dump is a SWEEP: it reads every address in a span because it does not
    know what is there, which is exactly the wrong move over registers a
    driver is also using.  Reading a FIFO port pops a byte the driver never
    sees; reading a status register can clear the flags it was waiting on.
    The damage then surfaces as a flaky DEVICE, days later, with nothing
    pointing back at the terminal that caused it.

    So the gate is the sweep, not the register: naming one register stays
    allowed (that is a deliberate act, and it is logged), while a range
    that covers two or more refuses and says which.  A single register the
    span happens to land on is a typed read spelled as a dump -- allowed,
    and logged like any other.

    The count is CONNECTED SPANS, not register entries: a SERCOM's CTRLA is
    six SVD definitions (I2CM / I2CS / SPIM / SPIS / USART_INT / USART_EXT)
    at one address, an RTC's COUNT is a 32-bit MODE0 definition over a
    16-bit MODE1 one, and reading any of them touches the same bytes.
    Counting entries, then counting ``(addr, size)`` pairs, each refused a
    single-register read on every aliased peripheral -- the gate firing
    on the act it exists to permit (``devices.span_groups``).

    Returns:
        The refusal, or None when the read may proceed.
    """
    hit = registers_in_range(get_devices(ctx), parsed.addr, length)
    groups = span_groups(hit)
    spans = len(groups)
    if spans < 2:
        return None
    # One name per span, so the list counts the same way the verdict does.
    shown = [group[0].symbol.name for group in groups]
    names = ", ".join(shown[:_BULK_NAMES_SHOWN])
    if spans > _BULK_NAMES_SHOWN:
        names += f", ... (+{spans - _BULK_NAMES_SHOWN} more)"
    # Runs BEFORE _engine on purpose, so a sweep is refused without first
    # paying a MEM.INFO exchange on a device that may not answer one.  The
    # cost is hex_addr's default padding instead of the device's address
    # width -- zero-padding only, never a truncated address.
    return CmdResult.fail(
        msg=(
            f"Bulk read refused: {length} bytes at "
            f"{hex_addr(parsed.addr)} covers {spans} device registers "
            f"({names}); read one by name instead"
        )
    )


def _named(parsed: Address) -> str:
    """The symbol name the user typed, or ``""`` for a literal address."""
    return parsed.symbol.name if parsed.symbol is not None else ""


def _log_peripheral_read(
    ctx: PluginContext,
    parsed: Address,
    length: int,
    bits: int,
) -> None:
    """Record a read that touched device registers, so it is never invisible.

    Not a gate -- the read has already been allowed.  This is what turns
    "the board went strange last Tuesday" from an undetectable bug into a
    grep of the session log, which is the whole reason reading peripheral
    space is offered at all.  Reads of plain memory are not logged: they
    have no side effect, and logging every one would bury these.

    Every name is listed, mode aliases included, so a grep for any of them
    finds the read; the name the USER typed leads the list, so the line
    reads as the act they performed rather than as its alphabetical twin.
    """
    hit = registers_in_range(get_devices(ctx), parsed.addr, length)
    if not hit:
        return
    names = _register_names(hit, _named(parsed))
    effects = [register.symbol.name for register in hit if register.symbol.read_effect]
    note = f" read_effect={','.join(effects)}" if effects else ""
    ctx.io.log(
        "#",
        f"MEM.R {hex_addr(parsed.addr, bits)} len={length} regs={names}{note} origin={_origin()}",
    )


def _do_modify(
    ctx: PluginContext,
    memory: Memory,
    parsed: Address,
    target: BitTarget,
    and_mask: int,
    or_mask: int,
) -> tuple[bytes, bytes] | CmdResult:
    """One masked word write with the masked-write gate and the audit line."""
    refusal = _masked_write_gate(parsed)
    if refusal is not None:
        return refusal
    word_addr = parsed.addr + target.offset
    try:
        old, new = memory.modify(word_addr, target.width, and_mask, or_mask)
    except (ValueError, DeviceMemoryError) as e:
        return CmdResult.fail(msg=str(e))
    _audit(ctx, "MEM.M", parsed, word_addr, old, new, memory.info.address_bits)
    return old, new


def _modify_record(
    memory: Memory,
    word_addr: int,
    target: BitTarget,
    old: bytes,
    new: bytes,
) -> dict[str, Any]:
    info = memory.info
    return {
        "addr": word_addr,
        "addr_hex": hex_addr(word_addr, info.address_bits),
        "width": target.width,
        "field": target.field or None,
        "low": target.low,
        "bits": target.bit_width,
        "before_word": int.from_bytes(old, info.byte_order),
        "after_word": int.from_bytes(new, info.byte_order),
        "before_hex": old.hex().upper(),
        "after_hex": new.hex().upper(),
        "atomic": memory.dialect.name == "termapy" and info.atomic_modify,
        "origin": _origin(),
    }


def _word_change(old: bytes, new: bytes, width: int, byte_order: Literal["little", "big"]) -> str:
    digits = width * 2
    old_word = int.from_bytes(old, byte_order)
    new_word = int.from_bytes(new, byte_order)
    return f"0x{old_word:0{digits}X} -> 0x{new_word:0{digits}X}"


# ── Handlers ─────────────────────────────────────────────────────────────────
# A handler's docstring is its developer help: /help.dev <command> prints it
# and developer /search indexes it, so keep it true (registry handler-docstring).


def _handler_dump(ctx: PluginContext, args: str) -> CmdResult:
    """Hexdump or word columns, rows annotated with the containing symbol."""
    parsed = _resolve(ctx, str(ctx.arg("target")), reads=True)
    if isinstance(parsed, CmdResult):
        return parsed
    # Positional juggling: "/mem.dump gTemp u16" gives len the type token.
    raw_len = str(ctx.arg("len"))
    type_name = str(ctx.arg("type") or "")
    if not type_name and raw_len in TYPE_TOKENS:
        raw_len, type_name = "", raw_len
    if not raw_len:
        length = _default_dump_len(parsed)
    else:
        # The address grammar's number rule (decimal, 0x hex, Nh), not a bare
        # int: on a memory tool "0x10" is how people say sixteen.
        parsed_len = parse_number(raw_len)
        if parsed_len is None:
            return CmdResult.fail(msg=f"Invalid length: {raw_len}")
        length = parsed_len
    if type_name and type_name not in TYPE_TOKENS:
        return CmdResult.fail(
            msg=f"Unknown type: {type_name} (types: {', '.join(sorted(TYPE_TOKENS))})"
        )
    # shown = the flag OR the level says so.  Flags default off; the level
    # raises the floor: the address column at verbose, the ASCII column at
    # normal+.  So bare /mem.dump is bytes + ASCII + labels, .quiet is bytes
    # only, .verbose adds addresses, and addr=on forces the column at any
    # level.  Symbol labels follow the ASCII floor.
    show_addr = bool(ctx.arg("addr")) or _verbose(ctx)
    show_ascii = bool(ctx.arg("ascii")) or _normal_or_louder(ctx)
    show_labels = _normal_or_louder(ctx)
    refusal = _guard_bulk_read(ctx, parsed, length)
    if refusal is not None:
        return refusal
    memory = _engine(ctx)
    if isinstance(memory, CmdResult):
        return memory
    try:
        data = memory.read(parsed.addr, length)
    except (ValueError, DeviceMemoryError) as e:
        return CmdResult.fail(msg=str(e))
    _log_peripheral_read(ctx, parsed, length, memory.info.address_bits)
    info = memory.info
    bits = info.address_bits
    value = data.hex().upper()
    rows = dump_rows(parsed.addr, data, label=_labeler(get_table(ctx)))
    size = scalar_size(type_name) if type_name else 1
    if type_name and len(data) % size:
        return CmdResult.fail(
            msg=f"Invalid length: {len(data)} (not a multiple of {size} for {type_name})"
        )
    records = []
    for row in rows:
        record = row_record(row, address_bits=bits)
        if type_name:
            record["values"] = decode_words(row.data, type_name, info.endian)
        records.append(record)
    facts = {
        "addr": parsed.addr,
        "addr_hex": hex_addr(parsed.addr, bits),
        "len": len(data),
        "type": type_name or "u8",
        "bytes_hex": value,
        "rows": records,
    }
    # Cell width keeps columns aligned across rows (a short last row too).
    grid: list[TextLine] = []
    for row in rows:
        parts: list[str] = []
        if show_addr:
            parts.append(hex_addr(row.addr, bits))
        if type_name:
            cells = [
                render_value(word, type_name)
                for word in decode_words(row.data, type_name, info.endian)
            ]
            per_row = 16 // size
            cell_width = max((len(cell) for cell in cells), default=1)
            body = " ".join(f"{cell:>{cell_width}}" for cell in cells)
            pad = (cell_width + 1) * per_row - 1
            labelled = show_labels and row.label
            parts.append(f"{body:<{pad}}" if show_ascii or labelled else body)
        else:
            labelled = show_labels and row.label
            columns = row.columns()  # memory.format_row's hex column
            parts.append(columns if show_ascii or labelled else columns.rstrip())
        if show_ascii:
            parts.append(f"|{row.ascii}|")
        if show_labels and row.label and (show_addr or show_ascii):
            parts.append(row.label)
        # The dump grid is the command's answer: a record page dispatch
        # prints at quiet and up, so .quiet still prints the bytes, and never
        # beside the data (registry record-one-format).  Which COLUMNS appear
        # is the level's job above (show_addr / show_ascii / show_labels).
        grid.append(TextLine("  ".join(parts).rstrip(), "green"))
    return CmdResult.record(facts, grid, value=value)


def _handler_read(ctx: PluginContext, args: str) -> CmdResult:
    """One typed value: scalar, char, named field, bit or slice."""
    raw_target = str(ctx.arg("target"))
    type_name = str(ctx.arg("type") or "")
    parsed = _resolve(ctx, raw_target, suffix_ok=True, reads=True)
    if isinstance(parsed, CmdResult):
        return parsed
    if type_name and type_name not in TYPE_TOKENS:
        return CmdResult.fail(
            msg=f"Unknown type: {type_name} (types: {', '.join(sorted(TYPE_TOKENS))})"
        )
    memory = _engine(ctx)
    if isinstance(memory, CmdResult):
        return memory
    info = memory.info
    bits = info.address_bits
    symbol = parsed.symbol

    if parsed.suffix:
        # A bit, slice or named field of the word at the target.
        try:
            target = resolve_bit_target(symbol, parsed.suffix, endian=info.endian)
            word_addr = parsed.addr + target.offset
            data = memory.read(word_addr, target.width)
        except (ValueError, DeviceMemoryError) as e:
            return CmdResult.fail(msg=str(e))
        _log_peripheral_read(ctx, parsed, target.width, bits)
        word = int.from_bytes(data, info.byte_order)
        field_value = extract_bits(word, target)
        label = target.field or parsed.suffix
        digits = target.width * 2
        locator = (
            f"  (word 0x{word:0{digits}X} at {hex_addr(word_addr, bits)})" if _verbose(ctx) else ""
        )
        ctx.io.result(f"{raw_target} = {field_value}{locator}")
        return CmdResult.ok(
            value=field_value,
            data={
                "target": raw_target,
                "addr": word_addr,
                "addr_hex": hex_addr(word_addr, bits),
                "field": label,
                "low": target.low,
                "bits": target.bit_width,
                "value": field_value,
                "word": word,
            },
        )

    if not type_name and symbol is not None and parsed.offset == 0:
        columns = [] if symbol.type in SCALARS else symbol_columns(symbol, info.endian)
        if columns:
            # A register's bit fields or a struct's members: show them all.
            span = max(max(column.byte_indices) for column in columns) + 1
            length = symbol.size if symbol.size >= span else span
            try:
                data = memory.read(symbol.addr, length)
            except (ValueError, DeviceMemoryError) as e:
                return CmdResult.fail(msg=str(e))
            _log_peripheral_read(ctx, parsed, length, bits)
            headers, values = apply_format(data, columns)
            for header, rendered in zip(headers, values):
                # The field rows are the answer -- result channel (quiet+).
                ctx.io.result(f"  {header:<8} = {rendered}")
            fields = {
                column.name: column_value(data, column)
                for column in columns
                if column.type_code != "_"
            }
            return CmdResult.ok(
                value=data.hex().upper(),
                data={
                    "target": raw_target,
                    "addr": symbol.addr,
                    "addr_hex": hex_addr(symbol.addr, bits),
                    "bytes_hex": data.hex().upper(),
                    "fields": fields,
                },
            )
        # A scalar, an array, or a word: the type and size say which.
        type_name = _scalar_type(parsed)
    if not type_name:
        element = symbol.type if symbol is not None and symbol.type in SCALARS else ""
        if symbol is not None and parsed.offset == 0 and element:
            width = SCALARS[element][1]
            return CmdResult.fail(
                msg=(
                    f"Type required: {symbol.name} is {symbol.size // width} {element} "
                    f"values, not one ({ctx.prefix}mem.dump {symbol.name} {element}, "
                    f"or one with {symbol.name}+{width} {element})"
                )
            )
        if symbol is not None and parsed.offset == 0 and symbol.size:
            return CmdResult.fail(
                msg=(
                    f"Type required: {symbol.name} is {symbol.size} bytes, not one value "
                    f"(give a type, or {ctx.prefix}mem.dump it)"
                )
            )
        return CmdResult.fail(
            msg=f"Type required: {ctx.prefix}mem.read <target> <type> "
            "(u8..u64, i8..i64, f32, f64, char) -- or target a typed symbol"
        )
    size = scalar_size(type_name)
    room = _room(parsed)
    if room is not None and symbol is not None and size > room:
        return CmdResult.fail(
            msg=(
                f"Invalid type: {type_name} ({size} bytes) runs past the end of "
                f"{symbol.name} ({symbol.size} bytes)"
            )
        )
    try:
        data = memory.read(parsed.addr, size)
    except (ValueError, DeviceMemoryError) as e:
        return CmdResult.fail(msg=str(e))
    _log_peripheral_read(ctx, parsed, size, bits)
    if type_name == "char":
        byte = data[0]
        ctx.io.result(f"{raw_target} = {render_char(byte)}")
        return CmdResult.ok(
            value=byte,
            data={
                "target": raw_target,
                "addr": parsed.addr,
                "addr_hex": hex_addr(parsed.addr, bits),
                "type": "char",
                "value": byte,
                "char": chr(byte) if 0x20 <= byte < 0x7F else "",
            },
        )
    scalar = decode_scalar(data, type_name, info.endian)
    shown = _shown(scalar)
    twin = _hex_twin(scalar, len(data)) if _verbose(ctx) else ""
    ctx.io.result(f"{raw_target} = {shown}  ({twin})" if twin else f"{raw_target} = {shown}")
    return CmdResult.ok(
        value=scalar,
        data={
            "target": raw_target,
            "addr": parsed.addr,
            "addr_hex": hex_addr(parsed.addr, bits),
            "type": type_name,
            "value": scalar,
            "bytes_hex": data.hex().upper(),
        },
    )


def _put(
    ctx: PluginContext, memory: Memory, parsed: Address, data: bytes
) -> tuple[bytes | None, str, int] | CmdResult:
    """Write ``data`` at the target: the audit pre-read, the write, the audit line.

    The one write sequence both whole-target forms of ``/mem.write`` share.

    Returns:
        ``(before, skipped, count)`` -- the bytes replaced (None when the
        pre-read was skipped), why it was skipped, and the byte count
        written -- or the failure to return.
    """
    bits = memory.info.address_bits
    # The audit pre-read is a wire read like any other: gated, and logged.
    skipped = _pre_read_skip(ctx, parsed, len(data))
    before: bytes | None = None
    if not skipped:
        try:
            before = memory.read(parsed.addr, len(data))
        except (ValueError, DeviceMemoryError) as e:
            return CmdResult.fail(msg=str(e))
        _log_peripheral_read(ctx, parsed, len(data), bits)
    try:
        count = memory.write(parsed.addr, data)
    except (ValueError, DeviceMemoryError) as e:
        return CmdResult.fail(msg=str(e))
    _audit(ctx, "MEM.W", parsed, parsed.addr, before, data, bits)
    return before, skipped, count


def _shown(value: int | float) -> str:
    """A scalar as ``/mem.read`` and ``/mem.write`` print it."""
    return f"{value:.6g}" if isinstance(value, float) else str(value)


def _hex_twin(value: int | float, width: int) -> str:
    """``0x000B``: an integer's value in hex at its width; ``""`` for a float.

    The DECODED value, not the raw bytes: on a little-endian device those
    differ, and a byte-order-reversed hex is exactly the wrong thing to
    show for a register.  A signed value is masked to the width, so an
    i32 -2 is 0xFFFFFFFE, never -0x2.
    """
    if isinstance(value, float):
        return ""
    return f"0x{value & ((1 << (8 * width)) - 1):0{2 * width}X}"


def _handler_write(ctx: PluginContext, args: str) -> CmdResult:
    """A value at a named scalar, hex bytes elsewhere, a masked write at a field; ``~`` waits between values.

    A named scalar (:func:`_scalar_type`) takes a number, encoded at its
    width in the device's byte order: the symbol already says how big it
    is, so the user never spells its bytes.  Everything else -- a literal
    address, an offset into a symbol, an array -- takes hex bytes in
    memory order, bounded by the symbol a name points into.

    Several values with waits between them (``LATB.RB5 0 ~10ms 1``, the
    ``scripting.split_waits`` form) are written in order by
    ``scripting.run_with_waits``, as ``/port.rts on ~200ms off`` sets a line.  Every value is checked
    before the first is written, and a stop in a wait still writes the
    last value, so the target ends where the whole line leaves it.  The
    answer is the last write's.
    """
    raw_target = str(ctx.arg("target"))
    payload = str(ctx.arg("value"))
    try:
        steps = split_waits(payload)
    except ValueError as e:
        return CmdResult.fail(msg=str(e))
    parsed = _resolve(ctx, raw_target, suffix_ok=True, writes=True)
    if isinstance(parsed, CmdResult):
        return parsed
    memory = _engine(ctx)
    if isinstance(memory, CmdResult):
        return memory
    plan: list[Callable[[], CmdResult] | float] = []
    for step in steps:
        if not isinstance(step, str):
            plan.append(step)
            continue
        write = _prepare_write(ctx, memory, parsed, raw_target, step)
        if isinstance(write, CmdResult):
            return write
        plan.append(write)
    if all(isinstance(step, (int, float)) for step in plan):
        return CmdResult.fail(msg=f"Invalid value: {payload}")
    if len(plan) > 1 and not keeps_timing(ctx):
        # A wait is a timing the device must see; across a network it
        # stretches or vanishes, as /proto.send's and /port.rts's do.
        return CmdResult.fail(msg=state_message("local_timing", ctx.prefix))
    result, was_stopped = run_with_waits(
        plan,
        lambda seconds: wait(ctx, seconds) != "stopped",
        failed=lambda answer: not answer.success,
    )
    # A stop ran the last write; if that write failed, its error says more.
    if was_stopped and result.success:
        return stopped(ctx, f"Write {raw_target} {' '.join(payload.split())}")
    return result


def _prepare_write(
    ctx: PluginContext,
    memory: Memory,
    parsed: Address,
    raw_target: str,
    payload: str,
) -> Callable[[], CmdResult] | CmdResult:
    """Check and encode one value for ``/mem.write``; the write itself, or why it cannot be.

    Nothing reaches the device here: the returned call writes, prints the
    line and answers, so a line of values is refused whole before any of
    it is written.
    """
    info = memory.info
    bits = info.address_bits

    if parsed.suffix:
        # /mem.write U1MODE.ON 1 -- the value is a number for the field.
        value = parse_number(payload)
        if value is None:
            return CmdResult.fail(msg=f"Invalid value: {payload}")
        try:
            target = resolve_bit_target(parsed.symbol, parsed.suffix, endian=info.endian)
            and_mask, or_mask = mask_pair(target, value)
        except ValueError as e:
            return CmdResult.fail(msg=str(e))

        def _write_field() -> CmdResult:
            outcome = _do_modify(ctx, memory, parsed, target, and_mask, or_mask)
            if isinstance(outcome, CmdResult):
                return outcome
            old, new = outcome
            word_addr = parsed.addr + target.offset
            change = (
                f"  ({_word_change(old, new, target.width, info.byte_order)})"
                if _verbose(ctx)
                else ""
            )
            ctx.io.result(f"Set {raw_target} = {value}{change}")
            record = _modify_record(memory, word_addr, target, old, new)
            record["value"] = value
            record["target"] = raw_target
            return CmdResult.ok(value=value, data=record)

        return _write_field

    type_name = _scalar_type(parsed)
    if type_name:
        # /mem.write gTemp 300 -- a named scalar takes a number at its width.
        try:
            data = encode_scalar(parse_scalar_value(payload, type_name), type_name, info.endian)
        except ValueError as e:
            return CmdResult.fail(msg=str(e))
    else:
        try:
            data = parse_hex(payload)
        except ValueError:
            return CmdResult.fail(msg=f"Invalid hex: {payload}")
        if not data:
            return CmdResult.fail(msg=f"Invalid hex: {payload}")
        room = _room(parsed)
        if room is not None and parsed.symbol is not None and len(data) > room:
            return CmdResult.fail(
                msg=(
                    f"Write refused: {len(data)} bytes run past the end of "
                    f"{parsed.symbol.name} ({parsed.symbol.size} bytes)"
                )
            )

    def _write_bytes() -> CmdResult:
        outcome = _put(ctx, memory, parsed, data)
        if isinstance(outcome, CmdResult):
            return outcome
        before, skipped, count = outcome
        record: dict[str, Any] = {
            "addr": parsed.addr,
            "addr_hex": hex_addr(parsed.addr, bits),
            "count": count,
            "before_hex": before.hex().upper() if before is not None else None,
            "before_skipped": skipped or None,
            "after_hex": data.hex().upper(),
            "origin": _origin(),
        }
        if not type_name:
            if _verbose(ctx):
                was = (
                    f"was {before.hex().upper()}"
                    if before is not None
                    else f"not read first: {skipped}"
                )
                ctx.io.result(f"Wrote {count} bytes at {_where(parsed, bits)}  ({was})")
            else:
                ctx.io.result(f"Wrote {count} bytes at {_where(parsed, bits)}")
            return CmdResult.ok(value=count, data=record)
        # Shown as the type decodes what was stored -- the actual, so -1 into
        # a u16 reads back 65535 here exactly as /mem.read will show it.
        value = decode_scalar(data, type_name, info.endian)
        previous = decode_scalar(before, type_name, info.endian) if before is not None else None
        if _verbose(ctx):
            was = (
                f"was {_shown(previous)}" if previous is not None else f"not read first: {skipped}"
            )
            notes = ", ".join(note for note in (_hex_twin(value, len(data)), was) if note)
            ctx.io.result(f"Set {raw_target} = {_shown(value)}  ({notes})")
        else:
            ctx.io.result(f"Set {raw_target} = {_shown(value)}")
        record |= {"target": raw_target, "type": type_name, "value": value, "before": previous}
        return CmdResult.ok(value=value, data=record)

    return _write_bytes


def _mask_width(parsed: Address, mask_text: str, default: int = 4) -> int:
    """Word width for a mask op: symbol type > mask digit count > 32-bit."""
    symbol = parsed.symbol
    if symbol is not None and symbol.type in SCALARS:
        return SCALARS[symbol.type][1]
    if symbol is not None and symbol.size in (1, 2, 4):
        return symbol.size
    text = (
        mask_text[2:]
        if mask_text[:2].lower() == "0x"
        else (mask_text[:-1] if mask_text[-1:].lower() == "h" else "")
    )
    if text:
        digits = len(text)
        return 1 if digits <= 2 else 2 if digits <= 4 else 4 if digits <= 8 else default
    return default


def _handler_mask(ctx: PluginContext, args: str, *, op: str) -> CmdResult:
    """Shared /mem.or, /mem.and, /mem.xor implementation."""
    raw_target = str(ctx.arg("target"))
    mask_text = str(ctx.arg("mask"))
    mask = parse_number(mask_text)
    if mask is None:
        return CmdResult.fail(msg=f"Invalid mask: {mask_text}")
    parsed = _resolve(ctx, raw_target, reads=True, writes=True)
    if isinstance(parsed, CmdResult):
        return parsed
    memory = _engine(ctx)
    if isinstance(memory, CmdResult):
        return memory
    info = memory.info
    width = _mask_width(parsed, mask_text)
    word_mask = (1 << (8 * width)) - 1
    if mask > word_mask:
        return CmdResult.fail(msg=f"Invalid mask: {mask_text} ({width * 8} bits)")
    target = BitTarget(offset=0, width=width, low=0, bit_width=width * 8)
    if op == "xor":
        # XOR is not expressible as (word & and) | or, so it is always a
        # host-side read + write-back -- racy against ISRs even when the
        # device has MEM.M.  Documented in help/memory.md.
        refusal = _masked_write_gate(parsed)
        if refusal is not None:
            return refusal
        try:
            old = memory.read(parsed.addr, width)
            new_word = int.from_bytes(old, info.byte_order) ^ mask
            new = new_word.to_bytes(width, info.byte_order)
            memory.write(parsed.addr, new)
        except (ValueError, DeviceMemoryError) as e:
            return CmdResult.fail(msg=str(e))
        _audit(ctx, "MEM.W", parsed, parsed.addr, old, new, info.address_bits)
    else:
        if op == "or":
            and_mask, or_mask = word_mask, mask
        elif op == "and":
            and_mask, or_mask = mask, 0
        else:  # clear: keep every bit EXCEPT the mask's
            and_mask, or_mask = word_mask & ~mask, 0
        outcome = _do_modify(ctx, memory, parsed, target, and_mask, or_mask)
        if isinstance(outcome, CmdResult):
            return outcome
        old, new = outcome
    digits = width * 2
    change = f"  ({_word_change(old, new, width, info.byte_order)})" if _verbose(ctx) else ""
    ctx.io.result(
        f"{op.upper()} 0x{mask:0{digits}X} at {_where(parsed, info.address_bits)}{change}"
    )
    record = _modify_record(memory, parsed.addr, target, old, new)
    record["op"] = op
    record["mask"] = mask
    if op == "xor":
        record["atomic"] = False
    new_word = int.from_bytes(new, info.byte_order)
    return CmdResult.ok(value=f"{new_word:0{digits}X}", data=record)


def _handler_or(ctx: PluginContext, args: str) -> CmdResult:
    """OR a mask into one word (``_handler_mask``)."""
    return _handler_mask(ctx, args, op="or")


def _handler_and(ctx: PluginContext, args: str) -> CmdResult:
    """AND a mask into one word (``_handler_mask``)."""
    return _handler_mask(ctx, args, op="and")


def _handler_xor(ctx: PluginContext, args: str) -> CmdResult:
    """XOR a mask into one word (``_handler_mask``)."""
    return _handler_mask(ctx, args, op="xor")


def _handler_clear(ctx: PluginContext, args: str) -> CmdResult:
    """Clear the mask's bits in one word (``_handler_mask``)."""
    return _handler_mask(ctx, args, op="clear")


def _handler_not(ctx: PluginContext, args: str) -> CmdResult:
    """Invert one word.  NOT depends on the old value, so like xor it is
    always a read + write-back, never MEM.M."""
    raw_target = str(ctx.arg("target"))
    parsed = _resolve(ctx, raw_target, reads=True, writes=True)
    if isinstance(parsed, CmdResult):
        return parsed
    memory = _engine(ctx)
    if isinstance(memory, CmdResult):
        return memory
    info = memory.info
    width = _mask_width(parsed, "")
    word_mask = (1 << (8 * width)) - 1
    refusal = _masked_write_gate(parsed)
    if refusal is not None:
        return refusal
    try:
        old = memory.read(parsed.addr, width)
        new_word = int.from_bytes(old, info.byte_order) ^ word_mask
        new = new_word.to_bytes(width, info.byte_order)
        memory.write(parsed.addr, new)
    except (ValueError, DeviceMemoryError) as e:
        return CmdResult.fail(msg=str(e))
    _audit(ctx, "MEM.W", parsed, parsed.addr, old, new, info.address_bits)
    digits = width * 2
    ctx.io.result(
        f"NOT at {_where(parsed, info.address_bits)}  "
        f"({_word_change(old, new, width, info.byte_order)})"
    )
    record = _modify_record(
        memory,
        parsed.addr,
        BitTarget(offset=0, width=width, low=0, bit_width=width * 8),
        old,
        new,
    )
    record["op"] = "not"
    record["atomic"] = False
    return CmdResult.ok(value=f"{new_word:0{digits}X}", data=record)


def _handler_str(ctx: PluginContext, args: str) -> CmdResult:
    """A NUL-terminated string as a first-class value."""
    raw_target = str(ctx.arg("target"))
    raw_max = str(ctx.arg("max"))
    cap = parse_number(raw_max)
    if cap is None or cap < 1:
        return CmdResult.fail(msg=f"Invalid length: {raw_max}")
    parsed = _resolve(ctx, raw_target, reads=True)
    if isinstance(parsed, CmdResult):
        return parsed
    # Stricter than the dump gate, and on the SPAN the scan may reach
    # rather than what it will actually touch: a string walks forward
    # until it finds a NUL, so where it stops is decided by bytes it has
    # not read yet.  Nothing in peripheral space is a C string, so one
    # register on that path is already a mistake -- no 2-register floor.
    hit = registers_in_range(get_devices(ctx), parsed.addr, cap)
    if hit:
        # Distinct spans, as in _guard_bulk_read: the verdict does not
        # change (any hit refuses), but the COUNT must not report a
        # mode-aliased register six times.
        return CmdResult.fail(
            msg=(
                f"String read refused: the scan from {hex_addr(parsed.addr)} "
                f"can reach {distinct_spans(hit)} device register(s) "
                f"(first {hit[0].symbol.name}); registers are not strings"
            )
        )
    memory = _engine(ctx)
    if isinstance(memory, CmdResult):
        return memory
    collected = bytearray()
    truncated = False
    try:
        while len(collected) < cap:
            chunk = memory.read(
                parsed.addr + len(collected),
                min(memory.info.max_block, cap - len(collected)),
            )
            nul = chunk.find(0)
            if nul >= 0:
                collected.extend(chunk[:nul])
                break
            collected.extend(chunk)
        else:
            truncated = True
    except (ValueError, DeviceMemoryError) as e:
        return CmdResult.fail(msg=str(e))
    text = collected.decode(cfg_value(ctx.cfg, "encoding"), errors="replace")
    bits = memory.info.address_bits
    suffix = "  ... (truncated)" if truncated else ""
    # The address prefix is a locator (verbose); the string is the answer.
    where = f"{_where(parsed, bits)}  " if _verbose(ctx) else ""
    ctx.io.result(f'{where}"{escape_text(text)}"{suffix}')
    return CmdResult.ok(
        value=text,
        data={
            "addr": parsed.addr,
            "addr_hex": hex_addr(parsed.addr, bits),
            "length": len(collected),
            "text": text,
            "truncated": truncated,
        },
    )


def _handler_info(ctx: PluginContext, args: str) -> CmdResult:
    """Show the resolved facts and where each came from.

    A record answer (registry ``record-one-format``): the facts are
    ``data``, including the device's error and a dialect problem, which
    otherwise only the prose would carry.
    """
    info = _memory_info(ctx, refresh=True)
    block = _profile_block(ctx)
    cache = ctx.ns(MEMORY_NS)
    device_info = cache.get("device_info")
    # The re-probe above IS the retry path: a fresh success here clears
    # the cached no-interface verdict that makes /mem.* refuse.
    unavailable = block is None and cache.get("queried") and device_info is None
    status = (
        f"unavailable ({cache.get('device_error', 'no MEM.INFO answer')}; "
        f"{ctx.prefix}mem.* refuse until a retry succeeds)"
        if unavailable
        else "ok"
    )
    rows: list[KvRow | None] = [
        ("status", status),
        ("dialect", f"{info.dialect}  ({info.sources['dialect']})"),
        ("max_block", f"{info.max_block}  ({info.sources['max_block']})"),
        ("address_bits", f"{info.address_bits}  ({info.sources['address_bits']})"),
        ("endian", f"{info.endian}  ({info.sources['endian']})"),
        ("atomic modify", f"{'yes' if info.atomic_modify else 'no'}  ({info.sources['modify']})"),
    ]
    template: dict[str, Any] | None = None
    problem: str | None = None
    try:
        dialect = make_dialect(info, block)
    except ValueError as e:
        problem = str(e)
        rows.append(("problem", problem))
    else:
        if isinstance(dialect, TemplateDialect):
            spec = dialect.spec
            template = {
                "read": spec.read,
                "write": spec.write,
                "ack": spec.ack.pattern if spec.ack else None,
                "error": spec.error.pattern,
                "terminator": spec.terminator.pattern if spec.terminator else None,
                "row_bytes": spec.row_bytes,
                "settle_ms": spec.settle_ms,
            }
            rows.append(("read", spec.read))
            rows.append(("write", spec.write or "(none: read-only)"))
            rows.append(("ack", spec.ack.pattern if spec.ack else "(none)"))
            rows.append(("settle_ms", str(spec.settle_ms)))
    if info.dialect == "termapy":
        if device_info is not None:
            rows.append(("device", "answered MEM.INFO"))
        else:
            rows.append(("device", f"no MEM.INFO ({cache.get('device_error', 'not asked')})"))
    data = {
        "available": not unavailable,
        "dialect": info.dialect,
        "max_block": info.max_block,
        "address_bits": info.address_bits,
        "endian": info.endian,
        "atomic_modify": info.atomic_modify,
        "sources": dict(info.sources),
        "device_info": device_info if info.dialect == "termapy" else None,
        "device_error": cache.get("device_error"),
        "problem": problem,
        "template": template,
    }
    return CmdResult.record(data, rows, value=info.dialect)


_LONG_HELP: Final[str] = (
    "Native firmware implements the\n"
    "termapy MEM spec (see {prefix}help memory):\n"
    "\n"
    '  MEM.R <addr> <len>      -> rows "<ADDR>: <XX XX ...>" then OK\n'
    "  MEM.W <addr> <hex>      -> OK\n"
    "  MEM.M <addr> <and> <or> -> the old word, then OK   (atomic masked write)\n"
    "  MEM.INFO                -> one JSON line then OK\n"
    "  any failure             -> ERR <reason>\n"
    "\n"
    "A device with its own peek/poke grammar is described by the profile's\n"
    '"memory" block (dialect template).  Targets take every {prefix}sym form plus\n'
    "bits: gTemp, main+0x10, U1MODE.ON, gFlags.4-6, 0x1000.15.  Bit and\n"
    "mask writes use the device's atomic MEM.M when advertised, else a\n"
    "read + write-back that can race an ISR (xor always does).\n"
    "\n"
    "A named target stays inside its symbol: a read's type and a write's\n"
    "bytes may not run past its end, and an access: ro symbol (code,\n"
    "constants, read-only registers) refuses every write.  A symbol with\n"
    "no type reads and writes as the unsigned integer of its size.\n"
    "\n"
    "Every mutation is audited in the session log (address, word before\n"
    "and after, registers touched, origin).  Over MCP they are\n"
    "destructive: confirm=true.\n"
    "\n"
    "Commands:\n"
    "  {prefix}mem.dump <target> {len} {type}  - hexdump; u16/u32 word columns,\n"
    "                                     i*/f* decimal/float; addr= ascii=\n"
    "                                     toggle columns (both off = bare)\n"
    "  {prefix}mem.read <target> {type}        - one typed value, field, bit or slice\n"
    "  {prefix}mem.write <target> <value>      - a number at a named symbol or field;\n"
    "                                     hex bytes at an address or array\n"
    "  {prefix}mem.or|and|xor|clear <target> <mask> - mask ops (clear: word &= ~mask)\n"
    "  {prefix}mem.not <target>                - invert one word\n"
    "  {prefix}mem.str <target> {max}          - NUL-terminated string (default cap 256)\n"
    "  {prefix}mem.info                        - dialect, limits, endian, atomic modify\n"
    "\n"
    "Bare {prefix}mem is {prefix}mem.info: it probes the device (MEM.INFO) and shows\n"
    "the availability verdict, so it doubles as the check after connect."
)

# ── COMMAND (must be at end of file) ──────────────────────────────────────────
COMMAND = Command(
    group="devices",
    name="mem",
    maturity="preview",
    help="Device memory: dump, typed reads, writes and bit ops via {prefix}sym names.",
    intro=(
        "Read and write memory on the device: dumps, typed reads, writes and bit "
        "operations, by address or by symbol name. The device's firmware has to "
        "support it."
    ),
    long_help=_LONG_HELP,
    # Bare /mem = /mem.info: the availability check/status page, so the
    # natural first thing to type both probes the device and shows the
    # verdict (the bare-queries convention, like bare /port).
    bare_sub="info",
    sub_commands={
        "dump": Command(
            params=[
                ParamSpec(
                    "target", "str", positional=True, required=True, help="address or symbol"
                ),
                ParamSpec(
                    "len",
                    "str",
                    positional=True,
                    default="",
                    help="bytes to read: decimal, 0x hex, or Nh (default: the symbol's size, else 64)",
                ),
                ParamSpec(
                    "type",
                    "str",
                    positional=True,
                    default="",
                    help="u8 (default) | u16/u32/u64 hex words | i8..i64 | f32/f64",
                ),
                ParamSpec(
                    "addr", "bool", default=False, help="force the address column (on at .verbose)"
                ),
                ParamSpec(
                    "ascii", "bool", default=False, help="force the ASCII column (on at normal+)"
                ),
            ],
            help="Hexdump or word columns at an address or symbol (default: the symbol's size, else 64).",
            handler=_handler_dump,
            cfg={"encoding": "decodes the device's replies"},
            needs=CapabilitySet.SERIAL_CONNECTED,
            safety="readonly",
        ),
        "read": Command(
            params=[
                ParamSpec(
                    "target",
                    "str",
                    positional=True,
                    required=True,
                    help="address, symbol, field (U1MODE.ON), bit (.15) or slice (.4-6)",
                ),
                ParamSpec(
                    "type",
                    "str",
                    positional=True,
                    default="",
                    help="u8..u64, i8..i64, f32, f64, char (default: the symbol's type)",
                ),
            ],
            help="Read one typed value: scalar, char, register field, bit or slice.",
            handler=_handler_read,
            cfg={"encoding": "decodes the device's replies"},
            needs=CapabilitySet.SERIAL_CONNECTED,
            safety="readonly",
        ),
        "write": Command(
            params=[
                ParamSpec(
                    "target",
                    "str",
                    positional=True,
                    required=True,
                    help="address or symbol; with .field/.bit the value is masked in",
                ),
                ParamSpec(
                    "value",
                    "str",
                    positional=True,
                    required=True,
                    rest=True,
                    help="a number for a named scalar, register or .field; "
                    "hex bytes for an address, an offset or an array; "
                    "several values with ~waits between them are written in order",
                ),
            ],
            help="Write a value to a named symbol, register or field, or hex bytes at an address (audited).",
            handler=_handler_write,
            cfg={"encoding": "decodes the device's replies"},
            needs=CapabilitySet.DEVICE_WRITES,
            safety="destructive",
        ),
        "or": Command(
            params=[
                ParamSpec(
                    "target", "str", positional=True, required=True, help="address or symbol"
                ),
                ParamSpec("mask", "str", positional=True, required=True, help="bits to set"),
            ],
            help="OR a mask into one word (atomic via MEM.M when available).",
            handler=_handler_or,
            cfg={"encoding": "decodes the device's replies"},
            needs=CapabilitySet.DEVICE_WRITES,
            safety="destructive",
        ),
        "and": Command(
            params=[
                ParamSpec(
                    "target", "str", positional=True, required=True, help="address or symbol"
                ),
                ParamSpec("mask", "str", positional=True, required=True, help="bits to keep"),
            ],
            help="AND a mask into one word (atomic via MEM.M when available).",
            handler=_handler_and,
            cfg={"encoding": "decodes the device's replies"},
            needs=CapabilitySet.DEVICE_WRITES,
            safety="destructive",
        ),
        "xor": Command(
            params=[
                ParamSpec(
                    "target", "str", positional=True, required=True, help="address or symbol"
                ),
                ParamSpec("mask", "str", positional=True, required=True, help="bits to flip"),
            ],
            help="XOR a mask into one word (always read + write-back).",
            handler=_handler_xor,
            cfg={"encoding": "decodes the device's replies"},
            needs=CapabilitySet.DEVICE_WRITES,
            safety="destructive",
        ),
        "clear": Command(
            params=[
                ParamSpec(
                    "target", "str", positional=True, required=True, help="address or symbol"
                ),
                ParamSpec("mask", "str", positional=True, required=True, help="bits to clear"),
            ],
            help="Clear mask bits in one word: word &= ~mask (atomic via MEM.M when available).",
            handler=_handler_clear,
            cfg={"encoding": "decodes the device's replies"},
            needs=CapabilitySet.DEVICE_WRITES,
            safety="destructive",
        ),
        "not": Command(
            params=[
                ParamSpec(
                    "target", "str", positional=True, required=True, help="address or symbol"
                ),
            ],
            help="Invert one word (always read + write-back).",
            handler=_handler_not,
            cfg={"encoding": "decodes the device's replies"},
            needs=CapabilitySet.DEVICE_WRITES,
            safety="destructive",
        ),
        "str": Command(
            params=[
                ParamSpec(
                    "target", "str", positional=True, required=True, help="address or symbol"
                ),
                ParamSpec(
                    "max",
                    "str",
                    positional=True,
                    default=str(_DEFAULT_STR_MAX),
                    help="byte cap when no NUL is found",
                ),
            ],
            help="Read a NUL-terminated string at an address or symbol.",
            handler=_handler_str,
            cfg={"encoding": "decodes the string read"},
            needs=CapabilitySet.SERIAL_CONNECTED,
            safety="readonly",
        ),
        "info": Command(
            help="Show how memory access is configured: dialect, block limit, address width, endian, atomic modify.",
            handler=_handler_info,
            cfg={"encoding": "decodes the MEM.INFO reply"},
            needs=CapabilitySet.SERIAL_CONNECTED,
            safety="readonly",
        ),
    },
)
