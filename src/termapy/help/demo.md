# Demo mode

The demo device is a simulated serial device for exploring termapy
without hardware. See [Installation](installation.md) for how to start it.
It also gives the test suite a deterministic target. The suite drives it end
to end, through the same code paths a real device uses.

## Entering demo mode

```sh
termapy --demo                   # from the command line
```

Or from within termapy:

- `/demo`: switch to the demo config (creates it if needed)
- `/demo.force`: reset demo to defaults and switch to it

`--demo` and `/demo` keep the demo as you left it. A setting you saved, or a
script you edited, is still there next time. A file the demo ships and you
removed comes back. `/demo.force` puts every shipped file back as it was.

## VT100 demo (interactive ANSI UI)

```sh
termapy --vt100 --demo
```

With `--vt100`, `--demo` connects to a different simulated device, on the
reserved `DEMO_VT100` port. It is not the line-oriented AT device above. It
draws a colored, cursor-addressed **menu** (arrow keys / `j`/`k` to move, Enter
to open) and a live **status dashboard** (`q` returns). It exists to show what
VT100 passthrough renders that plain line output can't. Quit with Ctrl-]. See
[VT100 mode](vt100.md).

## What you get

![Demo session with temperature sparkline](img/doc_01_main_tui.svg)

The demo creates a complete project at `termapy_cfg/demo/` with:

- A simulated device called **[BASSOMATIC-77](https://en.wikipedia.org/wiki/Bass-O-Matic)** (the natural successor to Dan Aykroyd's '76) that responds to AT
  commands, GPS/NMEA queries, and binary Modbus RTU frames
- **Buttons** in a column on the right: Demo Help, AT Demo, Info, Probe, TempPlot,
  Timestamps (shows whether timestamps are on), Soft Reset and Hard Reset
- **Scripts**: welcome, at_demo, gps_demo, smoke_test, status_check, var_demo, expect_test, assert_demo, crc_tour, zmodem_demo, doc_screenshots, demo-hard-reset
- **Protocol test files**: at_test, bitfield_inline, modbus_inline
- **Plugins**: cmd (`/crcsend`, text with a CRC-16), probe (device query), temp_plot (sparkline), traffic (RX/TX byte tap)
- **Symbol table**: sym/demo.symbols.json, names for the `mem` addresses (try `/sym main`, `/sym 0x2010`, `/sym.search g*`), with two constants the build holds (`/sym kBaud`, `/sym CONSOLE`)
- **Device file**: dev/console.device.json, the UART block as a part. The `CONSOLE` pointer constant points at it, so the block's registers also answer to the firmware's name (try `/sym CONSOLE_MODE`, `/mem.read CONSOLE_MODE.ON`, `/sym.info`)
- **Profile**: demo.profile.json, the device's commands, which the config's `profile_path` loads at connect, so the welcome lists them (try `/help.target`, `/profile.info`)
- **Memory**: 16 KB of RAM behind the full `MEM.R` / `MEM.W` / `MEM.M` / `MEM.INFO` spec (try `/mem.dump gTemp 16`, `/mem.read U1MODE`, `/mem.write U1MODE.ON 0`, `/mem.str sBanner`, `/mem.or gFlags 0x10`). After `/profile.load demo_legacy.profile.json`, the legacy `mem <addr> [count]` / `mem <addr> =<hex>` grammar reaches the same bytes

## Device commands

> **Note:** The demo command sets (AT, NMEA, Modbus) are not validated protocol implementations. They simulate familiar interfaces so you can explore termapy's features without hardware.

The simulated device supports three protocols:

### AT commands (text)

| Command                    | Response                                |
| -------------------------- | --------------------------------------- |
| `AT`                       | `OK` (connection test)                  |
| `AT+INFO`                  | Device info, uptime, free memory        |
| `AT+TEMP`                  | Simulated temperature reading (22-25C)  |
| `AT+LED <on\|off> {--blink}` | Set the LED (optionally blinking)      |
| `AT+STATUS`                | LED state, uptime, connections          |
| `AT+NAME?` / `AT+NAME=val` | Query or set device name (max 32 chars) |
| `AT+BAUD?` / `AT+BAUD=val` | Query or set baud rate (9600, 19200, 38400, 57600, 115200) |
| `AT+EOL?` / `AT+EOL=cr\|lf\|crlf` | Switch the device's response line ending (test `/term.eol.rx`) |
| `AT+PROD-ID`               | Product ID (`BASSOMATIC-77`)            |
| `AT+RESET`                 | Simulated reboot sequence               |
| `AT+HELP`                  | Command help (human-readable list)      |
| `AT+HELP.JSON`             | Device command help (JSON)              |
| `AT+TEXTDUMP <n>`          | Emit text readings                      |
| `AT+BINDUMP {type} <n> {--crc}` | Emit binary records                |
| `AT+RAMP`                  | Deterministic saw-wave readings         |
| `AT+FS.LIST` / `AT+FS.INFO` / `AT+FS.DELETE <file>` | Simulated file system (see [File transfer](file-transfer.md)) |
| `AT+XMODEM=RECV\|SEND`, `AT+YMODEM=RECV\|SEND` | Start a transfer (see [File transfer](file-transfer.md)) |
| `AT+PKT`                   | Emit the next of four fixed packets under a catalog CRC, for `/proto.crc.find` to name (not listed in `AT+HELP`) |
| `AT+PKT.CUSTOM`            | Emit the next of 13 fixed packets under a secret poly, for `/proto.crc.reverse` (not listed in `AT+HELP`) |
| `AT+PKT.CUSTOM.REVEAL`     | Print the secret poly's Rocksoft params (not listed in `AT+HELP`) |
| `mem <addr> [len]`         | Hex memory dump (deterministic, max 256 bytes) |

### GPS / NMEA

The device responds to standard NMEA queries and PMTK configuration commands. The position is fixed at the 50-yard line of Lumen Field, Seattle.

| Command  | Response                                      |
| -------- | --------------------------------------------- |
| `$GPGGA` | Position fix (lat, lon, altitude, satellites) |
| `$GPRMC` | Recommended minimum nav (pos, speed, date)    |
| `$GPGSA` | DOP and active satellites                     |
| `$GPGSV` | Satellites in view                            |
| `$PMTK220,1000` | Set update rate (acknowledged, no effect) |
| `$PMTK314,...` | Configure sentence output (acknowledged) |

### Control lines and reset

DTR and RTS reach the demo device as they reach an ESP32 dev board through its
auto-reset circuit. RTS on with DTR off holds the chip in reset, where it reads
nothing. When the hold ends, the chip boots and prints `[ROM] Chip reset (RTS)`
before its boot lines. The port opens with both lines on, which does not reset
the chip.

The demo also simulates a real system's reset time. A real chip needs its reset
line held for a minimum time, which its datasheet gives. The demo's minimum is
50 ms. A shorter hold does not reset the chip, and it keeps reading. The reset
script holds RTS for 100 ms, twice the minimum.

The demo config sets both reset keys. `/port.reset.soft` sends `AT+RESET`, and
`/port.reset.hard` runs `run/demo-hard-reset.run`:

```text
/port.dtr off
/port.rts on ~100ms off
```

See [Resetting the device](ports.md#resetting-the-device).

### Modbus RTU (binary)

Use `/proto.send` with hex bytes (CRC included):

```text
/proto.send 01 03 00 00 00 01 84 0A       # read 1 register
/proto.send 01 06 00 05 04 D2 1B 56       # write register 5 = 1234
/proto.send 01 03 00 05 00 01 94 0B       # read back register 5
```

The device supports function codes 0x03 (read holding registers) and 0x06
(write single register), and enforces CRC16.

## Data capture commands

### Text capture

```text
/cap.text readings.txt timeout=3s cmd=AT+TEXTDUMP 50
```

### Binary capture: mixed record to CSV

```text
/cap.struct mixed.csv fmt=Label:S1-10 Counter:U11 Val16:U13-12 Val32:U17-14 Temp:F21-18 records=20 cmd=AT+BINDUMP 20
```

### Binary capture: single type

```text
/cap.struct u16_data.csv fmt=Value:U2-1 records=50 cmd=AT+BINDUMP u16 50
```

## Demo plugins

| Plugin       | Command       | What it does                                                                |
| ------------ | ------------- | --------------------------------------------------------------------------- |
| cmd.py       | `/crcsend`    | Send text with an XMODEM CRC-16 appended                                    |
| probe.py     | `/probe`      | Device survey: three queries answered as one record                         |
| temp_plot.py | `/temp_plot`  | Sample temperature N times, draw ASCII sparkline                            |
| traffic.py   | `/traffic.*`  | RX/TX byte tap: count, hex-dump, rate, snoop (passive observer pattern)     |

`probe.py` is the best starting template for plugins that send queries to the
device and report the replies. It answers with a record and fails when the
device is silent, so a copy starts with both habits. `traffic.py` is the
template for plugins that need to *watch* the byte stream without disrupting
normal operation. It demonstrates the
``ctx.serial.rx_observer()`` / ``ctx.serial.tx_observer()`` context managers.
See [Writing Plugins](writing-plugins.md) for the full pattern.

### `/traffic.*` subcommands

| Subcommand | Args | What it does |
| ---------- | ---- | ------------ |
| `/traffic.count` | `<cmd> {wait_gap=<dur>}` | Run a command and report the TX/RX bytes, its reply included: it waits until the device has been quiet for `wait_gap` (default 50ms) |
| `/traffic.hexdump` | `<file> [duration]` | Tee timestamped hex of all I/O to a file in `cap/` (default 5s) |
| `/traffic.rate` | `[duration]` | Bytes/sec rate over a window (default 5s) |
| `/traffic.snoop` | `<bytes> {timeout=<dur>}` | Block until a byte pattern (hex or "text") appears in RX |

Examples against the demo:

```text
demo> /traffic.count AT+RAMP
demo> AT+RAMP
0.0
  TX: 8  RX: 5  bytes
```

`AT+RAMP\r` is the 8 bytes sent, and `0.0\r\n` the 5 received. A device that
takes longer than 50ms to start answering needs a bigger gap:
`/traffic.count wait_gap=200ms AT+INFO`. With `wait_gap=0ms`, the reply arrives
after the count and lands in whatever is measuring next.

`/traffic.rate 3s` counts whatever moves during the window. So on the idle
demo it reports zero. Run it while something streams.
`/traffic.hexdump capture.log 10s` writes ten seconds of both directions to
`cap/capture.log`. `/traffic.snoop 4F 4B timeout=2s` waits for `OK` in the
received bytes. It blocks, so it runs only in a `.run` script.

---
