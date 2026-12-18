# Devices

> **Status: preview.** This works and is used daily, but it is still being developed: its commands, files and behavior may change in any release.

A linker map has every symbol the firmware defines and none of the
registers the silicon fixes. No linker ever sees `PORTA_OUT`. A
**device file** supplies that half. It is one flat JSON list of a part's
registers, with names, addresses, bit fields and the safety flags that
`/mem.*` acts on. The word is "device", not "CPU". An MCU's peripherals,
an ADC on the external bus and an FPGA register block are the same kind of
fact. A board usually has several devices.

## Get a part

Any part with a CMSIS-SVD file -- every ARM Cortex-M vendor, most RISC-V --
is one command:

```text
/dev.import C:\...\PIC32CM-LE_DFP\1.3.280\svd\PIC32CM5164LE00100.svd category=mcu/pic32cm
  Imported 2517 registers for pic32cm5164le00100 from PIC32CM5164LE00100.svd (svd)
    -> m3_bin/lib/microchip-technology/mcu/pic32cm/pic32cm5164le00100.device.json
  50 peripherals; referenced by dev/pic32cm5164le00100.device.json
```

That writes two files. The **part** holds the registers (~2 MB) and is
stored once in the config's library. The **reference** in `dev/` is three
lines saying this board uses it. From then on, the part loads every time
the config loads: TUI, CLI and MCP server alike. Then
`/mem.read PORT_GROUP0_DIR` works. Nothing goes in the `.cfg` file: a file
being in `dev/` *is* the declaration.

`category=` nests the part under its vendor, which the file supplies.
`to=global` stores it in the shared `termapy_cfg/lib/` for every config
instead. `use=off` imports without touching this config. termapy reads the
SVD once, at import. To re-convert it every session, put the command in
`on_connect_cmd`. A missing SVD then reports an error, and the existing
part stays in force.

SVDs come from the vendor's CMSIS pack (MPLAB X's pack manager keeps
Microchip's under `.mchp_packs`) or the
[cmsis-svd-data](https://github.com/cmsis-svd/cmsis-svd-data) repository.
A format termapy doesn't know is read by a plugin converter with
`KIND = "device"`. It has the same four names as a symbol converter.

## Installed vs available

Two questions, two commands:

```text
/dev.list              # what THIS config loaded: layer and placement
/dev.lib {pattern}     # what the libraries hold; LOADED marks what this config has
/dev.delete <part>     # remove a part from this config: its dev/ file goes, after a yes
```

`dev/` and `lib/` are data folders, so each has the [file commands every
data folder has](commands.md#per-folder-file-commands):

- `/dev.explore`, `.show`, `.dump`, `.rename` and `.delete` work on `dev/`.
- `/dev.lib.explore`, `.show`, `.dump`, `.rename` and `.delete` work on
  this config's `lib/`. Name a part by its path in the tree,
  `acme/adc/adc16`.

Their `.list` is the two commands above. A `dev/` file is a loaded device,
and a library's root-level files say nothing. So each command lists what
its files mean. Deleting a `dev/` file reloads the devices, as `/dev.use`
does after writing one.

The **library** is a tree of parts, nested however suits you
(`microchip/mcu/pic32cm/`, `lattice/fpga/`). There are two libraries,
layered the way `plugin/` and `dev/` are. The config's own `<cfg>/lib/`
sits over the shared `termapy_cfg/lib/`, and the per-config one wins a name
clash. If you keep a board's parts in its own `lib/`, the config folder is
self-contained. Check it in, and its references resolve on any machine.
Nothing in a library loads by itself. A library is a pool to pick from with
`/dev.use`.

## See a part's registers

```text
/dev.regs pic32cm5164le00100            # every register: address, size, access, flags
/dev.regs pic32cm5164le00100 SERCOM0    # one peripheral (contains, or a glob)
```

`/dev.regs` reads the device file, never the chip, so it is safe on a live
board. FLAGS marks the registers to handle with care:

- `read_effect`: reading the register changes state. A FIFO pops, a flag
  clears.
- `rmw: false`: a masked write would write back, and so clear, flags you
  did not name.

An SVD import sets them from `readAction` and `modifiedWriteValues`, on
the register or on any of its fields. The PIC32CM SVDs carry neither tag.
So on those parts FLAGS is empty, and the datasheet is the only source.
Where it matters, add the flags to the library part by hand.

## Placing a part: two ADCs of the same type

A bus ADC has no SVD, so you write its part once by hand. It has offsets
and `relocatable: true`, and no base address anywhere in it:

`m3_bin/lib/acme/adc/acme-adc16.device.json`

```json
{
  "device_version": 1,
  "device": "acme-adc16",
  "relocatable": true,
  "registers": [
    {"name": "STATUS", "addr": "0x00", "size": 4, "access": "ro",
     "fields": [{"name": "BUSY", "bit": 0}, {"name": "READY", "bit": 1}]},
    {"name": "CTRL",   "addr": "0x04", "size": 4,
     "fields": [{"name": "START", "bit": 0}, {"name": "CHAN", "bit": 4, "width": 3}]},
    {"name": "DATA",   "addr": "0x08", "size": 4, "access": "ro", "read_effect": true}
  ]
}
```

Then the board says where its two chips sit:

```text
/dev.use acme-adc16 at=ADC1@0x60000000 ADC2@0x60001000
  Using acme-adc16: 6 registers at ADC1@0x60000000 ADC2@0x60001000 -> dev/acme-adc16.device.json
```

which writes the reference

```json
{"device_version": 1, "ref": "acme-adc16",
 "instances": [{"name": "ADC1", "base": "0x60000000"},
               {"name": "ADC2", "base": "0x60001000"}]}
```

and yields `ADC1_STATUS` at `0x60000000`, `ADC2_STATUS` at `0x60001000`,
and so on: `/mem.read ADC1_STATUS.READY`, `/mem.write ADC2_CTRL.START 1`.
Two files, however many chips. To move one to a new chip select, edit its
base or re-run `/dev.use`. To add a third, use `ADC3@...`.

A relocatable part **must** be placed. `/dev.use` refuses rather than
guessing, because any addresses in the library part are an example, not
this board's. A fixed-address part (an MCU) needs no `at=`. Its reference
is one line.

A reference may override `instances` and nothing else. To change a part's
registers, edit the library part. A whole `.device.json` copied into `dev/`
still loads, and is right for a one-off.

## What a device file may say

| Key | Meaning |
|---|---|
| `device` | Identity; must match the filename (`vendor-partnumber` keeps it unique) |
| `name`, `addr`, `size` | Required per register. `addr` is absolute, or an offset when `relocatable` |
| `fields` | Bit fields (`bit`, `width`, optional `values` labels); `type` is derived from them, so never give both |
| `access`, `read_effect`, `rmw` | `rw`/`ro`/`wo`; reading changes state (a FIFO pops, a flag clears); mask-writes forbidden |
| `peripheral`, `group`, `description`, `reset` | Context shown by `/dev.regs` |
| `relocatable` + `instances` | Offsets from a base; each placed copy prefixes its registers with its name |

Register names must be identifiers (no dots -- `.` is field access).
Registers merge over the build's symbols at load and **survive
`/sym.import`**. A build symbol with the same name wins, with a warning.
`termapy_cfg/dev/` loads into every config. A per-config file replaces a
global one with the same `device`.

## Registers are not variables

Loading a device file changes what `/mem.*` allows at those addresses. A
register is live silicon, read through a driver that assumes it is the only
reader. So these rules apply:

- termapy refuses a bulk read over registers.
- A write-only register refuses every read. A whole-word write to it skips
  its audit pre-read instead.
- A masked write refuses a target whose read half would pop or garble it.
- termapy logs single reads.

See [two bargains](memory.md#two-bargains-your-variables-and-the-silicon).

See also: [Symbols](symbols.md) for the build's own symbols and the address
grammar, [Memory](memory.md) for `/mem.*` and the wire spec a device
implements.
