# Protocol testing

Automated send/expect test scripts for binary serial protocols.
Each step sends data, waits for a response, and reports PASS/FAIL.

For interactive sending and CRC commands, see [Serial Tools](serial-tools.md).

## Protocol test scripts

Create `.pro` files in the per-config `proto/` folder. A script is TOML: a
header of defaults, then one `[[test]]` table per send/expect step. The Proto
picker lists them newest first, with size and age. `/proto.rename` renames
one.

```toml
# example.pro
name = "Modbus smoke test"
timeout_ms = 1000           # default expect timeout
frame_gap_ms = 50           # silence that ends a frame
setup = ["/term.hex on"]    # commands run before the first test
teardown = ["/term.hex off"]

[[test]]
name = "Read registers"
send = "01 03 00 00 00 0A C5 CD"
expect = "01 03 14 ** ** ** ** ** ** ** ** ** ** ** ** ** ** ** ** ** ** ** **"

[[test]]
name = "Write register"
send = "01 06 00 01 00 03 98 0B"
expect = "01 06 00 01 00 03 98 0B"
timeout_ms = "0.5s"         # per-test override, as a time with its unit

# Text protocols work too: quote the text; \r \n \t \0 \" \\ and \xNN escapes are honored
[[test]]
name = "AT query"
send = '"AT+VERSION?\r"'
expect = '"V1." ** ** "\r"'
send_fmt = "Title:AT_Command Command:S1-*"      # optional inline format specs
expect_fmt = "Title:AT_Response Response:S1-*"  # (see the format spec language below)
```

Run with `/proto.run example.pro`. Each test reports PASS/FAIL. The command
fails when any test fails (`2 of 5 tests failed`). So a `.run` script or an
agent can branch on it, as `termapy --proto` does on its exit code. Escape
stops a run after the current test. termapy then skips the script-level
teardown. `/proto.run example.pro --json` returns the results document
described under [Headless runs](#headless-runs) instead of the prose. An MCP
client receives that document too.

![Protocol test results](img/doc_11_proto_run.svg)

## Script keys

A key that holds a time ends with its unit (`_ms`). It holds a number of
milliseconds (`timeout_ms = 500`) or text with its own unit
(`timeout_ms = "2s"`). Text with no unit (`"500"`) is refused. A file from
before 2026-12-20 used `timeout` and `frame_gap`. When a config loads, termapy
renames those keys in the `.pro` files of its `proto/` folder and keeps their
values. A file elsewhere that uses an old name is refused, and the error names
the new key.

Header (defaults for every test):

- `name`: script display name
- `timeout_ms`: default expect timeout (default 1000)
- `frame_gap_ms`: silence gap that ends a frame (default 50)
- `strip_ansi`: strip ANSI escape sequences from responses before matching
  (a TOML boolean, `true`/`false`; a quoted string is refused at load)
- `quiet`: hide setup/teardown output (a TOML boolean too)
- `setup` / `teardown`: lists of commands run before the first test / after the last
- `viz`: visualizer names allowed in the debug screen's dropdown (empty = all)
- `send_fmt` / `expect_fmt`: default inline format specs for TX / RX data
- `json_file`: after `/proto.run`, write the results document to this
  file in `test/` beside the script. It is a filename template: `{name}`
  (the config), `{proto_name}` (the script's stem), `{datetime}`, `{date}`,
  `{time}`. It may name a subfolder (`nightly/{name}.json`). termapy refuses
  a name that leaves `test/` (`../x.json`, a full path). The debug screen
  and `termapy --proto` write a results file whether or not the key is set.
  There, the key overrides the `proto_results_template` config value, which
  names a file the same way. Under MCP, the results go in the config's
  `proto/test/`, wherever the script came from

Per `[[test]]`:

- `name`: test name
- `send`: hex bytes (`01 03 ...`) or quoted text (`'"AT\r"'`); nothing is appended
- `expect`: pattern to match (`**` = any byte); hex or quoted text
- `timeout_ms`: per-test override
- `setup` / `teardown`: commands around this one test
- `viz`: force one visualizer for this test in the debug screen
- `send_fmt` / `expect_fmt`: inline format specs for this test

### Inline format specs

`send_fmt` and `expect_fmt` on a test decode its bytes into named columns.
The debug screen shows the decoded values side by side, with pass/fail
highlighting, so opaque hex reads as fields:

```toml
[[test]]
name = "Read 5 registers from addr 100"
send = "01 03 00 64 00 05 C4 16"
send_fmt = "Title:Modbus_TX Slave:H1 Func:H2 Addr:U3-4 Count:U5-6 CRC:crc16-modbus_le"
expect = "01 03 0A 05 1B 05 28 05 35 05 42 05 4F 8C 46"
expect_fmt = "Title:Modbus_Response Slave:H1 Func:H2 Bytes:U3 R0:U4-5 R1:U6-7 R2:U8-9 R3:U10-11 R4:U12-13 CRC:crc16-modbus_le"
```

![Inline format spec: decoded Modbus columns in the proto debug screen](img/proto_inline_fmt.png)

The demo config ships two scripts that exercise this: `modbus_inline.pro`
(register reads and writes with Modbus decoding) and `bitfield_inline.pro`
(bit-field extraction and binary display). The language is under
[Format spec language](#format-spec-language).

### Legacy flat format

Older scripts use a colon-keyed flat format:

- header directives `@name <text>`, `@timeout_ms <time>`,
  `@frame_gap_ms <time>`, `@strip_ansi {on|off}` (bare is on), `@quiet`,
  `@loud`
- then `label:`, `send:`, `expect:`, `timeout_ms:`, `delay_ms:`, `flush_ms:`,
  `cmd:` steps

A time there is a number of milliseconds (`delay_ms: 10`) or a time with its
unit (`delay_ms: 0.5s`).

termapy still parses it when a file is not valid TOML. But JSON result output
(`json_file`, `--json`, `--proto`) needs the TOML form.

### Headless runs

```sh
termapy --proto smoke.pro my_device    # no TUI; exit 0 when every test passed
termapy --proto smoke.pro --demo       # against the demo device
```

`--proto` runs one TOML script against the config's port, and exits:

- 0 when every test passed
- 1 when any failed
- 2 on a config, script or port error

One summary line goes to stdout. The results document goes to `proto/test/`
in the config's data folder. The `proto_results_template` config value names
it, unless the script sets `json_file`. The document has four keys:

- `meta`: script, config, port, baud rate, encoding, timestamp
- `summary`: `total`, `passed`, `failed`, `elapsed_ms`
- `tests`: one record per test that ran. A record holds `index`, `name`,
  `passed`, `elapsed_ms`, `timeout_ms`, `timed_out`, `send_hex`,
  `expect_hex`, `actual_hex`, the text forms, any `send_fmt`/`expect_fmt`,
  and `error` on a timeout.
- `source`: the script text

`/proto.run --json` returns the same document, and the debug screen's JSON
checkbox writes it.

## The debug screen

`/proto.debug <script>` opens the screen the Proto button opens: the
script's tests on the left, and the controls for one run across the top.

![Interactive proto debug screen](img/doc_17_proto_debug.svg)

The screen has three lists. Work each the same way: click a row, or arrow to
it and press Space. A row marked `X` is on, and a blank row is off. Hovering
a row says what it is: an option's effect, a visualizer's description, or a
test's name and the bytes it sends.

| List | What it holds |
| --- | --- |
| Tests | The `[[test]]` sections of the script. Run works on the checked ones, and refuses if none are. |
| Visualizations | How each packet is decoded into columns. At least one stays checked; a test with its own `viz` adds that one whatever is checked here. |
| Options | Independent switches for the run (below). All four may be off, which is how the screen opens. |

The options:

- **Stop on Error** -- end the run at the first failing test instead of
  working through the rest.
- **Show viz string** -- print the raw format spec above each decoded
  table, so you can see how a visualizer read the bytes.
- **Compact** -- fewer blank lines per test, for a long run.
- **JSON** -- also write the results to the file named beside it.

**Run settings** sit under the lists:

- `Repeat` runs the whole set that many times.
- `Delay (ms)` waits between tests.
- `JSON file` names the results file in the config's `proto/test/`.

In that name, `{name}` stands for the config and `{proto_name}` for the
script. So the default `{name}_results.json` writes `demo_results.json` under
the demo config. termapy checks the name as you type. A name that leaves
`proto/test/` or names an unknown placeholder turns the field red, and the
status line says why. termapy writes the file only when the JSON option is
on. You can select the results pane with the mouse, and copy it with Ctrl+C.

The buttons:

- **Setup** and **Teardown** run the script's own setup and teardown blocks
  on their own. They are disabled when the script has none.
- **Run** runs the checked tests.
- **Stop** ends the run after the test in flight.
- **Log** opens the debug log in your system viewer.
- **Help** opens this page.

### In the session log

termapy logs a run like any other traffic, one block per test. So a log tells
what was sent and what came back:

```text
================================================================================
[2026-03-12 22:28:14] Script: Demo AT Command Test | Tests: 4 | Repeat: 1
================================================================================
  [PASS]  AT basic
         TX:  41 54 0D
         EXP: 4F 4B 0D 0A
         RX:  4F 4B 0D 0A
         Time: 77ms
         [Hex] TX spec: Hex:h1-*
         [Hex] TX: Hex=41 54 0D
         [Hex] RX spec: Hex:h1-*
         [Hex] RX: Hex=4F 4B 0D 0A
Summary: 4/4 PASS (4 tests)
```

## Packet visualizers

The proto debug screen uses pluggable visualizers to decode packet bytes into
named columns. Built-in visualizers (Hex, Text, Modbus) ship with termapy. To
add your own, drop a `.py` file into `termapy_cfg/<config>/viz/`. These
commands work on that folder:

- `/proto.viz` lists it.
- `/proto.viz.edit <name>` (also `/edit.viz`) opens one visualizer.
- `.explore` opens the folder.
- `.show`, `.dump`, `.rename` and `.delete` are the
  [file commands every data folder has](commands.md#per-folder-file-commands).

Several can be active at once. Check them in the Visualizations list, and
each draws its own table under every test.

**Selecting visualizers in .pro files:**

Use `viz` in the script header to limit which visualizers appear in the dropdown.
Use `viz` in a `[[test]]` section to force that visualizer for the test:

```toml
viz = ["Modbus"]          # header: only offer Modbus in the dropdown

[[test]]
name = "Read registers"
viz = "Modbus"            # force Modbus view for this test
send = "01 03 00 00 00 01 84 0A"
expect = "01 03 02 00 07 F9 86"
```

## Format spec language

Format specs decode raw bytes into named, typed fields. One line defines your
entire packet layout. termapy uses them in protocol testing (`.pro` files),
data capture (`/cap.struct`, `/cap.hex`) and the proto debug screen.

### Syntax

Each field is `Name:TypeByteRange`. Spaces separate the fields.

```text
"ID:H1 Temp:U2-3 Signed:I4-5 Status:H6"
```

Given the bytes `01 00 C8 FF FE 0A`, this decodes to:

```text
  ID     = 01      (byte 1 as hex)
  Temp   = 200     (bytes 2-3 as unsigned int, big-endian)
  Signed = -2      (bytes 4-5 as signed int, big-endian)
  Status = 0A      (byte 6 as hex)
```

In protocol tests, termapy decodes both expected and actual bytes, then
shows per-column pass/fail:

```text
Expected: 01 00 C8 FF FE 0A  ->  ID:01  Temp:200   Signed:-2   Status:0A
Actual:   01 00 C9 FF FE 0A  ->  ID:01  Temp:201   Signed:-2   Status:0A
                                  match  MISMATCH   match       match
```

### Type reference

<!-- format-types:start (generated by scripts/sync_format_tables.py from protocol/type_codes.py -- do not edit by hand) -->

| Code   | Meaning          | Example            | Output       |
| ------ | ---------------- | ------------------ | ------------ |
| `H`    | Hex bytes        | `H1`, `H3-4`       | `0A`, `01FF` |
| `h`    | Hex, per byte    | `h3-4`             | `01 FF`      |
| `U`    | Unsigned integer | `U1`, `U3-4`       | `10`, `256`  |
| `I`    | Signed integer   | `I1`, `I3-4`       | `-1`, `+127` |
| `S`    | ASCII string     | `S1-5`             | `Hello`      |
| `F`    | IEEE 754 float   | `F1-4`             | `3.14`       |
| `B`    | Bit field        | `B1.3`, `B1-2.7-9` | `1`, `5`     |
| `b`    | Bit field, bits  | `b1.0-7`           | `00000110`   |
| `_`    | Padding (hidden) | `_3-4`             | *(skipped)*  |
| `crc*` | CRC verify       | `crc16-modbus`     | pass/fail    |

<!-- format-types:end -->

Lowercase shows the pieces. `h` spaces each byte. In an `h` column, a
protocol diff marks each mismatched byte. `b` prints the bits as a binary
string.
Only `h` and `b` have lowercase forms.

Integers support 1, 2, 3, 4, and 8 byte widths. Floats are 4-byte (F32) or
8-byte (F64). Byte indexing is 1-based: `U0` is an error, not the first
byte. `H7-*` = wildcard to end of packet. A column that reaches past the
data shows `?` rather than a value.

### Endianness

Byte order in the spec IS the endianness, so no separate flags are needed:

- `U2-3` = bytes 2 then 3 = big-endian: `00 C8` = 200
- `U3-2` = bytes 3 then 2 = little-endian: `C8 00` = 51200
- `I4-5` = big-endian signed: `FF FE` = -2
- `I5-4` = little-endian signed: `FE FF` = -257

You read the spec the same way you read the protocol datasheet. Modbus
devices are big-endian (`U2-3`), and x86-based devices are little-endian
(`U3-2`).

CRC fields don't take byte indices. By default, they use the algorithm's
natural wire order:

- low byte first for `refout=True` algorithms like Modbus, USB, CRC-32
- high byte first for `refout=False` algorithms like XMODEM, CCITT-FALSE

Add `_le` or `_be` only when your protocol wires the CRC opposite to that
natural order. `CRC:crc16-modbus_be` would mean "Modbus CRC, but the bytes go
high-first on this particular wire."

The CRC covers every byte before it. When a protocol leaves bytes out (a sync
byte, say), give the range. `CRC:crc16-modbus(2-7)` computes over bytes 2-7,
1-based and inclusive. In a protocol diff, the CRC column is `match` when
both of these hold:

- The CRC the packet carries verifies over that range.
- Where the expect pattern spells the CRC bytes out instead of wildcarding
  them, the CRC agrees with it.

Otherwise, the column is `mismatch`.

### Bit fields

Extract individual bits or bit ranges from bytes:

- `B4.0` - bit 0 of byte 4 (LSB)
- `B4.7` - bit 7 of byte 4 (MSB)
- `B4.5-7` - bits 5-7 of byte 4 (3-bit value)
- `B4-5.0-15` - 16-bit range across bytes 4-5
- `B.15` - no byte range: bit 15 of a register word. Only a reader that
  knows the word binds it: the [memory](memory.md#typed-reads-and-bits)
  commands. In a packet spec it is an error

`b` takes the same references, but prints the bits. An ascending range reads
like a datasheet, bit 7 leftmost (`b4.0-7` on `06` gives `00000110`). A
descending range reverses it, bit 0 leftmost (`b4.7-0` gives `01100000`).

Example: a status byte where each bit means something:

```text
"Temp:U1-2 Humid:U3 MotorOn:B4.0 AlarmHi:B4.1 AlarmLo:B4.2 Mode:B4.5-7"
```

### Real-world examples

**Modbus RTU response** (read 2 holding registers):

```text
"Slave:H1 Func:H2 Len:U3 Reg0:U4-5 Reg1:U6-7 CRC:crc16-modbus"
```

Decodes `01 03 04 00 C8 01 F4 XX XX` to Slave:01 Func:03 Len:4
Reg0:200 Reg1:500 CRC:pass

**GPS binary packet** (mixed types):

```text
"Sync:H1-2 MsgID:U3 Lat:F4-7 Lon:F8-11 Alt:F12-15 Sats:U16 _:_17 CRC:crc8-maxim"
```

**Sensor with string ID and padding**:

```text
"Serial:S1-8 _:_9-10 Temp:U11-12 Humid:U13-14 CRC:crc16-xmodem"
```
