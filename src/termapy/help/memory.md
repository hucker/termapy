# Memory

> **Status: preview.** This works and is used daily, but it is still being developed: its commands, files and behavior may change in any release.

`/mem.dump` and `/mem.write` peek and poke a device's memory by address
or by name, on any architecture. They work through two monitor commands
that the device implements. The device only ever moves bytes. Names come
from the [symbol table](symbols.md). Widths, byte order and bit fields are
termapy's job.

```text
/mem.dump gTemp 16
1B 00 40 06 7D 44 05 00  00 00 0C 00 00 00 00 00  |..@.}D..........|  gTemp
/mem.write gFlags 7
Set gFlags = 7
```

Addresses take every `/sym` form: `0x1000`, `1000h`, `1000` (decimal),
`gTemp`, `main+0x10`, `tick@adc.c`. When a table is loaded, termapy
annotates each dump row with the symbol that contains it.

## How much each command shows

The `/mem.*` commands follow termapy's output level, so they read the same
way as the rest of the prompt. The level is the session default
(`/term.output quiet|normal|verbose`) or a per-call suffix (`/mem.dump.quiet`,
`/mem.read.verbose`):

| Level     | `/mem.dump` row                | A read / write / mask line             |
|-----------|--------------------------------|----------------------------------------|
| `quiet`   | hex bytes only                 | just the value (`gTemp = 27`)          |
| `normal`  | + ASCII column + symbol label  | the value                              |
| `verbose` | + the address column           | + the locator or before/after word (`(word 0x8008 at 0xBF806000)`, `(was 27)`) |

The headline cases:

- `/mem.dump.quiet gTemp 16` is a clean byte grid to copy or script.
- `/mem.dump.verbose` is the full annotated hexdump.

The address column, the `(word .. at ..)` locator and the `(was ..)`
before-value are verbose detail. The value itself prints at every level above
silent, so a script in quiet mode still gets it. `addr=on` / `ascii=on` force
a dump column on, even at a level that would hide it. The flag raises what
the level set, and never lowers it.

## Commands

| Command                     | Example                      | Does                                                        |
|-----------------------------|------------------------------|-------------------------------------------------------------|
| `/mem.dump <target> {len} {type}` | `/mem.dump gTemp 0x10`  | Hexdump; `u16`/`u32` hex-word columns, `i*` decimal, `f*` floats. Columns follow the level (address at verbose, ASCII + label at normal, bytes only at quiet); `addr=on` / `ascii=on` force a column on. No `len` dumps the symbol's own size, else 64 bytes |
| `/mem.read <target> {type}` | `/mem.read U1MODE.ON`        | One typed value: scalar, `char`, register field, bit (`.15`) or slice (`.4-6`) |
| `/mem.write <target> <value>` | `/mem.write gFlags 7`      | A number at a named symbol or register, at its width; hex bytes at an address, an offset or an array; with a `.field`/`.bit` target the value is masked in (audited) |
| `/mem.or <target> <mask>`   | `/mem.or gFlags 0x10`        | The boolean set on one word: `.or` set, `.and` keep, `.clear` = `word &= ~mask`, `.xor` toggle, `.not` invert; atomic via `MEM.M` where expressible |
| `/mem.str <target> {max}`   | `/mem.str sBanner`           | A NUL-terminated string as a first-class value (default cap 256) |
| `/mem.info` (bare `/mem`)   | `/mem`                       | Availability status + dialect, block limit, address width, byte order, atomic modify -- and their sources; re-probes `MEM.INFO`, so it doubles as the check after connect |

`/mem.dump` returns the bytes as one hex string: `$(B) <- /mem.dump gTemp 2`
captures `1B00`. At a named target, `/mem.write` returns the value it stored.
At any other target, it returns the byte count. In JSON mode:

- The dump carries `rows` (`addr`, `addr_hex`, `hex`, `ascii`, `symbolic`).
- The write carries `before_hex` / `after_hex`, plus `type`, `value` and
  `before` at a named target.

**Every write is audited.** The session log is the TUI's `<name>.log` or the
MCP server's log; the one-shot CLI keeps none. It gets one line per write:

```text
# MEM.W 0x00001008 before=05000000 after=07000000 origin=cli
```

A write into peripheral space adds `regs=`, which names every register the
span touches. The read log carries the same field, so a grep for a register
finds its writes as well as its reads. `before=?` means termapy skipped the
pre-read: the register is write-only, or reading it has a side effect.

```text
# MEM.W 0xBF806000 before=08800000 after=09800000 regs=UMODE origin=cli
# MEM.W 0xBF806018 before=? after=41000000 regs=UTXREG origin=cli
```

Over the [MCP server](mcp-server.md), `/mem.write` is a destructive command.
It refuses to run until the client passes `confirm=true`, the same gate a
destructive profile entry gets.

## Typed reads and bits

The symbol table's `type` gives bytes meaning. `/mem.read gTemp` decodes the
seeded `u16` to `27`, and `/mem.read gPressure` decodes the `f32` to
`1013.25`. A register typed with a format spec shows its named fields. You
can read and write each field by name:

```text
/mem.read U1MODE            ->   ON = 1   UEN = 0   BRGH = 1
/mem.read U1MODE.ON         ->   U1MODE.ON = 1   (the word and its address at .verbose)
/mem.write U1MODE.ON 0      ->   Set U1MODE.ON = 0  (0x00008008 -> 0x00000008)
/mem.write gFlags.4-6 5     ->   a three-bit slice, LSB0
/mem.or gFlags 0x10         ->   OR 0x00000010 at 0x00001008  gFlags  (0x00000005 -> 0x00000015)
```

To pulse a bit, give `/mem.write` several values with `~` waits between
them. It writes them in order, as `/port.rts on ~200ms off` sets a line:

```text
/mem.write U1MODE.ON 0 ~10ms 1   ->   Set U1MODE.ON = 0
                                      Set U1MODE.ON = 1
```

A wait is a duration with a unit, the same form `/proto.send` uses. termapy
checks every value and wait before the first write, so a bad one writes
nothing. A stop during a wait still writes the last value. The target then
ends where the whole line leaves it. Each write is audited, and the answer is
the last write's. A network port refuses a wait, because the network changes
the timing.

Register field specs use the format-spec language from protocol testing, in
its register form. A `B` column with no byte range names bits of the
**register word**. So `"ON:B.15 UEN:B.8-9 BRGH:B.3"` is bit 15, bits 8-9 and
bit 3 of U1MODE. The word's width is the symbol's size. Its byte order is the
device's (`/mem.info`), the same fact the scalar types use. So a spec never
spells an endianness, and reads right on either kind of core. Bit numbers are
LSB0 over the logical word, the hardware convention. termapy still accepts
the packet form with explicit bytes (`"ON:B4-1.15"`). But that form pins a
byte order, so device files never use it.

A bit or mask write is one masked word operation:

- When the device advertises `MEM.M`, the operation is atomic on the device.
- Otherwise, it is a host-side read + write-back. That can race an ISR that
  touches the same register.

`/mem.xor` always takes the read + write-back path, because XOR is not
expressible as AND/OR masks. A symbol marked `"rmw": false` (write-1-to-clear
and self-clearing registers) refuses every masked form. For such a symbol,
write the whole word instead. termapy audits every mutation in the session
log, with the word before and after.

## Named targets stay inside their symbol

A symbol knows how big it is, so termapy honors a name at its size and its
access:

| Target                                       | `/mem.read`                           | `/mem.write`                     |
|----------------------------------------------|---------------------------------------|----------------------------------|
| A typed symbol (`gTemp`, `u16`)              | its type                              | a number at its width            |
| An untyped symbol of 1, 2, 4 or 8 bytes      | the unsigned integer of its size      | a number at its size             |
| A register                                   | its fields                            | a number: the whole word         |
| A typed array (`sCmdTable`, 16 `u32`)         | one element with a type (`sCmdTable+4 u32`); `/mem.dump sCmdTable u32` for all | hex bytes, inside the array |
| A struct (`sCfg`, a layout of members)       | every member, decoded                 | hex bytes, inside the struct     |
| An untyped array or offset (`gTemp+1`)       | needs a type, inside the symbol       | hex bytes, inside the symbol     |
| A literal address (`0x1000`)                 | needs a type                          | hex bytes, not bounded           |

An untyped symbol of a scalar's size is the linker-map case: a map gives
every name its size and nothing else. An ELF import types arrays by their
element and structs by a layout of their members (see
[Symbols](symbols.md#types-from-the-debug-info)). `/mem.read` of a struct
shows each member, with its value in the JSON record's `fields`. termapy
refuses a type wider than the symbol: `/mem.read gTemp u32` would read the
next variable. It also refuses bytes that run past the symbol's end. A
literal address names nothing, so it is not bounded.

A number takes the address grammar's vocabulary: `300`, `0x12C` or `12Ch`.
Bare digits are always decimal, so `0100` is one hundred. On a named scalar,
termapy refuses hex bytes (`2C01`) rather than read them as some number.
termapy stores a negative value as two's complement (`-1` into a `u16` is
`FF FF`). It refuses a value out of range, and names the range.

A symbol in `text` or `rodata`, code or a constant, is `access: ro` unless
its table says otherwise. Every writing command refuses it. A register gets
the same refusal when its device file marks it read-only.

## Strings

`/mem.str <target> {max}` reads a NUL-terminated string. The C string at
`sBanner` is a value, not sixteen hex pairs. `$(V) <- /mem.str sBanner`
captures the text. The display escapes non-printables. Without a NUL inside
the cap (default 256), termapy marks the result truncated.
`/mem.read <target> char` renders one byte as `'A' (0x41)`.

## Two bargains: your variables, and the silicon

`/mem.*` reads two different kinds of address, and they do not come with
the same guarantee.

**Your build's symbols** are the RAM and flash a [symbol table](symbols.md)
names. They are the low-cost bargain termapy is built around. Reading
`gTemp` observes a variable your firmware already keeps. It has no side
effect, nothing else is watching that byte, and reading it twice gives
the same answer twice.

**A [device file](devices.md)'s registers** are not that. They are an intrusive probe
on live silicon, usually through a driver that assumes it is the only
thing on the bus. Reading a FIFO data port pops a byte the driver never
receives. Reading some status registers clears the flags an interrupt was
waiting on. The syntax is identical, and that is exactly the problem. The
damage does not look like a terminal error. It looks like a flaky *device*,
days later.

So termapy treats reads into peripheral space differently:

| Situation | What happens |
|-----------|--------------|
| A read covering two or more device registers | Refused -- read one by name |
| `/mem.str` whose scan could reach any register | Refused -- registers are not strings |
| A register with `"access": "wo"` | Refused on every reading path, including the read half of a masked write (`/mem.or`, `/mem.write X.bit`); a whole-word `/mem.write` proceeds without reading first (`before=?`) |
| A register with `"read_effect": true` | A named read is allowed and logged with `read_effect=`; a masked write is refused (its read half would fire the effect); a whole-word `/mem.write` skips its pre-read |
| One register, named | Allowed, and logged |

`/mem.dump UMODE` reads UMODE and stops. A dump with no length takes the
symbol's own size, so naming a register does not sweep its neighbors.

The count is **distinct registers, not names.** SVD describes a peripheral
once per operating mode. So a SERCOM's `CTRLA` arrives as six definitions at
one address: `I2CM_CTRLA`, `I2CS_CTRLA`, `SPIM_CTRLA`, `SPIS_CTRLA`,
`USART_INT_CTRLA` and `USART_EXT_CTRLA`. They are six names for the same four
bytes, so reading any one of them counts as one register, not six. The same
holds across widths. An RTC's `MODE0_COUNT` (32-bit) and `MODE1_COUNT`
(16-bit) share an address. So registers that share any byte count once.
Neighbors that share none, such as `DIR` and `DIRCLR`, count separately, and
that is the sweep.

Naming a register is a deliberate act and stays allowed, on the same
principle as writing: **once you name it, it is your call.** What termapy
refuses is the *sweep*. A `/mem.dump` over a peripheral range reads every
address in it, precisely because it does not know what is there. That is the
one move guaranteed to hit something that minds.

termapy logs every allowed peripheral read, beside the write audit:

```text
# MEM.R 0xBF806000 len=4 regs=UMODE origin=cli
# MEM.R 0xBF806014 len=4 regs=UDATA read_effect=UDATA origin=cli
```

termapy does not log reads of ordinary memory. They have no side effect, and
logging them would bury the lines that matter. The `read_effect=` note marks
a register whose file says reading it changes device state. That note is
what makes a later "what happened on Tuesday?" answerable.

"Every read" includes the one a whole-word `/mem.write` makes to fill in
`before=`. termapy logs it like any other. When the target is write-only or
`read_effect`, termapy skips that read instead, and the audit line says
`before=?`. A masked write's own audit line records its read half, in
`before=`.

These gates need no per-register knowledge beyond what a device file already
carries. This is deliberate. The eight PIC32CM-LE SVDs checked populate
`access`, but carry no `readAction` and no `modifiedWriteValues`.
`readAction` is the tag that would say *which* registers are destructive to
read. Where a vendor's file has these tags, on a register or on a field, the import
sets `read_effect` and `rmw: false`. Where it does not, that knowledge lives
only in datasheet prose. So termapy refuses the sweep, rather than pretend to
a safety list it cannot have.

They do need a device file. The gates know only the registers a loaded file
describes. With none loaded, `/mem.dump 0x40000000 0x1000` is an ungated
sweep of whatever sits there. Before you hand `/mem.*` to an agent, load the
part (`/dev.use`).

## The wire spec

A device supports `/mem.*` by answering three line-oriented commands. This
is the whole contract. A drop-in reference implementation ships with
termapy: `/firmware.copy mem` writes `termapy_mem.c` and its header into
your tree (see [Firmware](firmware.md)).

The module owns only the wire grammar. Once, with `TermapyMem_Init`, you
hand it:

- a `TermapyMem_Ops` with two byte operations: `read(addr, dst, count)` and
  `write(addr, src, count)`
- an optional IRQ-mask `lock`/`unlock` pair (that is all `MEM.M` needs)
- a putchar-compatible output
- the part's memory map: a table of `{name, start, size, writable}` regions

Then each received line goes to `TermapyMem_Cmd`. Before a byte op runs, the
module checks every read against the map, and every write against its
writable regions. It reports the map in `MEM.INFO`. Flat-MCU implementations
of the two ops ship as `TermapyMem_DirectRead/Write`, pure width-aware
movers. Banked parts, external memories and host tests supply their own. The
repo's own test drives the module on the host that way. The block size,
address width and row width are `-D` knobs in `termapy_mem.h`. That header
also gives the line-buffer size a full `MEM.W` needs
(`TERMAPY_MEM_LINE_SIZE`). The module uses no allocation and no printf.

A MicroPython board gets the same verbs from `termapy_mem.py`, which the
ESP32-S3 [starter](boards.md) ships. It reads and writes whatever address it
is given, through `machine.mem8/16/32` with the same width-aware access. It
carries no memory map: checking the address is termapy's side. A board that
needs its own rules passes in a guard, `guard(addr, count, write)`. The guard
sees every access first and refuses it with `ERR range`.

```text
MEM.R <addr> <len>      ->  <ADDR>: <XX XX XX ...>     one or more rows
                            OK
MEM.W <addr> <hex>      ->  OK
MEM.M <addr> <and> <or> ->  <ADDR>: <old word bytes>    the PRE-modify word
                            OK
MEM.INFO                ->  {"max_block": 64, "address_bits": 32,
                             "endian": "le", "modify": true,
                             "regions": [{"name": "flash", "start": "0x00000000",
                                          "size": 524288, "w": false},
                                         {"name": "sram", "start": "0x20000000",
                                          "size": 65536, "w": true}]}
                            OK
any failure             ->  ERR <reason>
```

- termapy sends `<addr>` as `0x`-prefixed hex. `<len>` is decimal. `<hex>` is
  contiguous hex pairs (`1B00`). Parse the address with `strtoul(s, 0, 16)`,
  which accepts either form.
- A row is the address of its first byte in upper-case hex (8 digits on a
  32-bit part). Then come a colon and hex pairs separated by spaces. A row
  may be any length; 16 bytes is conventional. termapy checks that
  consecutive rows are contiguous and that they add up to `<len>`.
- Every successful command ends with a line reading exactly `OK`. Any
  failure is a single line `ERR <reason>`. The demo device and the reference
  module use these reasons:

  - `usage`
  - `length` (more than `max_block` bytes)
  - `range` (outside the memory map, or a write to a read-only region)

- termapy ignores lines that are none of row / `OK` / `ERR`. So a monitor
  that echoes the command or prints a prompt is fine.
- `MEM.M` is optional. It is an atomic masked write,
  `word = (word & and) | or`, with interrupts masked. The width comes from
  the masks' digit count: 2/4/8 hex digits = u8/u16/u32, with the address
  aligned to the width. Its reply is one row carrying the PRE-modify word. So
  the host's audit line gets a true "before" without a separate racy read.
  Without `MEM.M`, termapy's bit and mask writes fall back to read +
  write-back, which can race an ISR.
- `MEM.INFO` is optional. When the device answers it, termapy learns the
  block limit, address width, byte order and whether `MEM.M` exists
  (`"modify": true`). It learns them from the device itself, and needs no
  profile block. Without `MEM.INFO`, the defaults are 64 / 32 / `le` / no.
- `regions` in `MEM.INFO` is optional too. It is the device's memory map,
  one object per region in the device's order:

  - `start` is `0x` plus the address width's hex digits.
  - `size` is in decimal bytes.
  - `w` says whether `MEM.W` and `MEM.M` may write there.

  termapy stores the map with the rest of the `MEM.INFO` record
  (`/mem.info`'s `device_info`), and does not act on it. A device without it
  loses nothing.

- When the length is 2 or 4 and the address is aligned, make the copy loop
  store at the natural width. A byte store to a peripheral register is a bus
  fault on PIC32 and Cortex-M.

The demo device (`termapy --demo`) is the reference implementation. It
serves 16 KB of memory from `0x0000`, and the UART SFR window at
`0xBF806000`. The demo seeds both, so that the demo symbol table's names
read as real values: `gTemp` is 27, and `U1MODE` has `ON` and `BRGH` set. Its
older `mem <addr> [count]` / `mem <addr> =<hex>` command serves the same
bytes through a typical monitor's own grammar. It is the worked example for
the template dialect below.

## The profile block

When the device has no `MEM.INFO`, or you want to pin the facts, add a
`memory` block to the [profile](authoring-profiles.md):

```json
"memory": {
  "dialect": "termapy",
  "max_block": 64,
  "address_bits": 32,
  "endian": "le"
}
```

Explicit profile values win over `MEM.INFO`, which wins over the defaults.
`/mem.info` shows which source each fact came from. `dialect` names the wire
grammar: `termapy` is the spec above. An unrecognized dialect loads, but
`/mem.*` refuse to guess.

With no profile block at all, a connected device may never answer
`MEM.INFO`. If so, termapy remembers it as having **no memory interface** for
the rest of the connection. Every `/mem.*` refuses immediately with the
recorded reason, with no per-command timeouts. This lasts until `/mem.info`
retries the probe, or you reconnect. A profile block is the author vouching for the
device, so when one is present, `/mem.*` always proceeds. A template block
without `write` is **read-only**. Writes and bit operations refuse before
they touch the device.

## A device with its own grammar: the template dialect

Most monitors already have a peek/poke command. When you describe it,
`/mem.*` speak it. Names, chunking, the audit line and the MCP gate all stay:

```json
"memory": {
  "dialect": "template",
  "read": "mem {addr:X} {len}",
  "write": "mem {addr:X} ={byte:02X}",
  "ack": "^ok\\b",
  "error": "(?i)^\\s*err\\b",
  "max_block": 256,
  "address_bits": 32,
  "endian": "le"
}
```

| Field        | Default                           | Meaning                                                                 |
|--------------|-----------------------------------|-------------------------------------------------------------------------|
| `read`       | required                          | `str.format` template with `{addr}` and `{len}`; format specs work (`{addr:08X}`) |
| `row`        | `ADDR: XX XX ...` (hex, `0x` optional) | Regex with `addr` and `hex` groups matching one data row; stops at the first non-pair token, so an ASCII column is ignored |
| `row_bytes`  | 16                                | Most bytes one row carries                                              |
| `write`      | none (read-only)                  | Template with `{addr}` and `{byte}` (one byte per command) or `{hex}` (a block of pairs) |
| `ack`        | none                              | Regex a successful write reply must contain (`^ok\b`)                 |
| `error`      | `(?i)^\s*(err\|error\|fault)\b`   | Regex flagging a failed command anywhere in the reply                   |
| `terminator` | none                              | Regex that ends a reply early (a prompt); otherwise the reply ends at the idle gap |
| `settle_ms`  | 100                               | Idle gap that ends a reply: ms, or a time with its unit (`"50ms"`)      |

termapy chunks reads to `max_block` (the device's count limit). A `{byte}`
write template sends one command per byte, so a 4-byte write is four
exchanges. termapy reports the device's own error line as
`Device error: err: address range ... not mapped`. The demo ships
`demo_legacy.profile.json` with exactly this block. After
`/profile.load demo_legacy.profile.json`, `/mem.dump gTemp 16` reads the same
bytes through the legacy `mem` grammar. `/profile.unload` returns to the
spec.

See also: [Symbols](symbols.md) for the address grammar and the symbol
table, [MCP server](mcp-server.md) for the confirm gate.
