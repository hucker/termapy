# Serial ports

**Most of the time, connecting to a serial device takes about 10 seconds
of thinking:**

1. Plug in the cable.
2. Click the port name in the title bar (top-right).
3. Pick your port from the list. It is usually obvious which one is yours:
   your FTDI cable says `FTDI`, and your Arduino says `Arduino`.
4. If your device needs something other than **115200 8N1 no-flow-control**,
   click **Cfg**. Change the setting there. Most modern devices do not need
   this.
5. Click **Connect**.

That is all: you are talking to your device. The rest of this page is for the
times something weird happens:

- a cable that does not work
- a latency problem
- a chip you do not recognize
- a "permission denied" error

Skim the rest so you know it is here. Then come back when you are stuck.

![Port picker with chip info](img/doc_32_port_picker.png)

## When you hit a wall

The port picker, `/port.info`, `/port.chip` and `termapy --info` all show the
same underlying data:

- which USB chip is in the cable
- which USB speed class it runs at
- who made it
- its raw USB identifier

Use whichever entry point is convenient:

| Where           | Command                    | What you get                                  |
| --------------- | -------------------------- | --------------------------------------------- |
| Title bar click | (no command)               | Port picker dialog with a table of every port |
| Inside termapy  | `/port` or `/port.list`    | Same chip-aware table, printed to terminal    |
| Inside termapy  | `/port.info`               | Full details for the currently-connected port |
| Inside termapy  | `/port.chip <name>` or `*` | Chip details for any named port, or all ports |
| Inside termapy  | `/port.chip.<field>`       | One field (e.g. `/port.chip.driver COM4`)     |
| Shell           | `termapy --ports`          | Same chip-aware table, no TUI                 |
| Shell           | `termapy --info`           | Same as `/port.chip *`, no TUI, pipe-friendly |
| Shell           | `termapy --info=COM4`      | Same as `/port.chip COM4`, no TUI             |

![Port table from /port.list](img/doc_14_port_list.svg)

## When you have multiple cables and don't know which is which

Open the port picker (click the port name in the title bar), or run
`/port.chip *`. For every connected port, the list shows the manufacturer,
description, chip model, USB speed class and VID:PID. The manufacturer column
is usually enough to tell them apart. For example, it shows `FTDI` for FTDI
cables, `Microsoft` for a generic Microsoft CDC device and `Teensy` for a
Teensy.

While it is open, the picker also **auto-refreshes about once a second**. So
you can find which COM port belongs to which physical device:

- Plug the device in, and watch its new row appear.
- Or unplug it, and watch its row disappear.

You do not need to close and reopen the picker. The Quick Setup dialog, used
when you create a new config, refreshes the same way.

### Reading the LOCATION and IF columns

Location is *where the device is plugged in*, not what it is. So it is the one
field that survives a firmware reflash, a serial-number change or a COM
renumber. It reads `bus-port`, with a dot per hub tier:

```text
LOCATION  IF
1-8.2         bus 1, root-hub port 8, then port 2 of the hub plugged in there
1-8.3         same hub, next port along
1-8.4      1  same hub again -- and this port is function 1 of that device
```

Ports that share a `1-8.` prefix are on the same physical hub. If you move a
cable to a different socket, the number changes.

**IF** is the USB interface, and it is empty for most devices. It fills in only
when one physical device exposes more than one function, and the location
alone would be ambiguous. Examples are a debugger with a serial port beside
it, or a multi-channel chip like an FT4232, whose four ports all share one
location. If no connected device is like that, termapy does not show the
column at all.

This is the same notation pyserial reports on Linux and macOS, with one
wrinkle. FTDI's Windows driver hides the topology from the port itself, so
termapy reads it from the parent USB device instead. Without that, every FTDI
port on Windows shows a blank location.

## Seeing the whole bus: `/port.usb`

`/port.list` shows serial ports and nothing else, on purpose. A listing that
included keyboards and webcams would stop being a port listing. When you need
the other view, `/port.usb` (or `termapy --usb`) draws the entire USB tree. It
marks the nodes that carry a serial port, `-> COM7`. In the TUI, and from
`--usb` at a terminal, those rows are cyan, and their port name is bold. The
name is green when this session holds the port, and yellow when another
termapy session does (see below). Piped or with `--no-color`, `--usb` prints
plain text:

```text
1                       USB Root Hub (USB 3.0)  USBHUB3
+-- 1-8                 Generic USB Hub  2109:2817  USBHUB3
|   +-- 1-8.2           USB Serial Converter  0403:6001  FTDIBUS  -> COM7
|   +-- 1-8.3           USB Serial Converter  0403:6015  FTDIBUS  -> COM4
|   `-- 1-8.4           USB Composite Device  04D8:9036  usbccgp
|       +-- :0          MPLAB PICkit5 In-Circuit Debugger  WINUSB
|       `-- :1          USB Serial Device  usbser  -> COM3
`-- 1-10                Intel(R) Wireless Bluetooth(R)  8087:0026
```

That answers questions the port table cannot. All three adapters are on one
hub. COM3 is not a serial adapter at all. It is the CDC function of a PICkit
debugger, and shares a device with the debug interface. And if a port
vanishes, the tree shows whether the hub is still there.

A `:N` child is **interface N of the device above it**, not another hub tier.
That is why the tree draws it as a child, and does not spell it into the path.
A `.` already means "one tier deeper": `1-8.4.1` is a device plugged into a
hub at `1-8.4`. An interface written that way would claim a hub where there
is none.

`termapy --usb --json` emits the same tree as nested records, for scripting.
The tree works on Windows and Linux only. `/port.usb` needs the `usb_tree`
capability: an OS whose USB tree termapy reads. On macOS, termapy refuses it
with that reason, and `termapy --usb` says so too. An empty tree would read as
"no devices", so termapy does not print one.

## The bundled USB vendor database

termapy ships the **full canonical USB vendor table**: more than 3,400 vendor
IDs from the [usb.ids](https://github.com/usbids/usbids) upstream. So the
manufacturer column on the port picker recognizes every assigned vendor, not
just the popular ones.

A separate hand-curated table covers the common USB-serial bridge chips: FTDI,
Silicon Labs, WCH / CH340-CH341, Microchip, Prolific, CP210x and more. For each
chip, it gives these values from the datasheet:

- the model name
- the USB speed class (full or high)
- the maximum baud rate the chip silicon supports

That data fills the `Chip` column of the picker and the max-baud value in
`/port.info`.

The bundled snapshot ships with each termapy release. For a fresher one,
upgrade termapy through the normal channel (`uv tool upgrade termapy` or
`pip install -U termapy`). When a newer release is available, termapy's
built-in update check shows the prompt.

## When your serial link feels laggy (Linux + FTDI)

FTDI chips buffer incoming bytes for up to **16 ms** before they push them
upstream. A chip-level policy called the *latency timer* causes this. The
default value is 16 ms, and the effective range is 1-255 ms. For interactive
terminal use, this is usually fine. For anything that measures reaction time,
round-trip latency or real-time control, it is the single biggest thing you
can fix.

On Linux, read and set it via sysfs:

```sh
cat /sys/bus/usb-serial/devices/ttyUSB0/latency_timer      # read
echo 1 | sudo tee /sys/bus/usb-serial/devices/ttyUSB0/latency_timer  # set to 1 ms
```

To make it permanent across plug-unplug cycles, add a udev rule:

```text
# /etc/udev/rules.d/99-ftdi-latency.rules
ACTION=="add", SUBSYSTEM=="usb-serial", DRIVERS=="ftdi_sio", ATTR{latency_timer}="1"
```

On Windows:

1. In Device Manager, go to Ports (COM & LPT).
2. Right-click the FTDI device.
3. Click Properties.
4. Go to Port Settings → Advanced.
5. Set "Latency Timer (msec)" to 1.

The change is persistent across reboots.

![Windows FTDI latency timer setting](img/doc_34_latency_timer.png)

On Linux, `/port.chip.latency_timer_ms` shows the current value, in
milliseconds. Windows does not expose it through the same path.

## When the device drops characters you send

Some devices lose bytes that arrive back to back. The cause is a small receive
buffer, or a UART that cannot keep up at full speed. The symptom is a reply to
a command you did not type, such as `Unknown command: AT+VE`. Pace what
termapy sends, as TeraTerm's transmit delay does:

```text
/cfg tx_char_delay_ms 1
```

`tx_char_delay_ms` hands each character of a line to the driver on its own,
that many milliseconds apart. `tx_line_delay_ms` waits after each line. Both
are 0 (off) by default. To keep them, set them in the config.

The spacing is what termapy gives the driver. A USB adapter's driver can still
group bytes. To tune that, use the driver's own settings, such as an FTDI
adapter's Advanced port settings.

termapy paces every line it sends to the device: typed, from a script, pasted,
or sent by an MCP agent. It does not pace binary: file transfers, `/proto` and
`/term.raw` go out exactly as given.

## When you're evaluating whether to buy a faster cable

USB-serial chips come in two speed classes:

- **USB Full-Speed** (12 Mbit/s) has a 1 ms minimum USB transaction floor.
  Most cheap cables are in this class: FTDI FT232R, FT230X, Silicon Labs
  CP2102, WCH CH340, Prolific PL2303. It is fine for terminal use, with a max
  practical baud rate around 3 Mbaud.
- **USB High-Speed** (480 Mbit/s) has a 125 µs minimum USB transaction floor,
  8x faster. Specifically, the FTDI "H" series: FT232H, FT2232H, FT4232H,
  FT4232HP. It is fine for high-speed debug output, with a max baud rate up to
  12 Mbaud.

The speed difference matters only if you push more than ~1 Mbit/s of serial
data, or need sub-millisecond round-trip latency for real-time control. For a
shell or debug console, both classes feel identical.

## When you need to know how fast termapy keeps up

- **Commands and replies work at any baud the adapter supports.** A reply
  arrives in its time on the wire plus about 16 ms, most likely the FTDI
  latency timer above. The TUI adds 5-15 ms to put it on screen.
- **Large dumps arrive intact up to 460800 on an FT232R.** At a faster rate,
  the adapter can drop a few lines in tens of thousands before termapy sees the
  bytes. If every byte of a fast link matters, use hardware flow control. Or
  use a block protocol that retransmits, `/xfer.xmodem` or `/xfer.ymodem`.
- **The TUI keeps every line, but its pane can trail a long dump by
  seconds.** In the TUI, the session log, `/cap.text` and `/expect` trail with
  it. `/cap.bin`, `/cap.struct` and the MCP server keep pace. So does the CLI,
  unless its terminal window is slower than the stream.

The measurements behind these numbers, and how to repeat them, are in the
repository's [serial throughput
notes](https://github.com/hucker/termapy/blob/main/docs/measurements/serial-throughput.md).

### Large sends go out in pieces

termapy hands anything longer than 192 bytes to the driver in 192-byte pieces,
back to back (`tx_chunking`, on by default). So large, high-speed transfers
arrive intact. On an FT232R, 4 KB writes lose lines at 750000 baud and up, and
192-byte writes lose none. `/cfg tx_chunking off` sends each write whole for
the session, and `/cfg.save` keeps it.

## When a chip shows "unknown"

termapy has a curated lookup table of known USB-serial chips by VID:PID. If
your chip is not in it, `/port.chip` reports `Chip: unknown` and
`USB Speed: unknown (chip not in lookup table)`. Its JSON has `chip` and
`speed` `null`. The port still works, but you do not get the model name, speed
class or max-baud. termapy prints the VID:PID, so you can identify the chip
manually against the USB-IF database (`https://github.com/usbids/usbids`, or
the web lookup at `https://the-sz.com/products/usbid/`).

**Why termapy carries this.** pyserial does not report a chip's USB speed
class or datasheet max-baud: it surfaces the *port*, not the silicon behind
it. The public USB-IF vendor registry does not have them either. They come
from datasheets. Ideally this would live in pyserial itself. termapy keeps its
own small curated table rather than fork pyserial.

**Adding a chip.** The table is a plain Python dict in
`src/termapy/usb/chips.py` (`USB_SERIAL_CHIPS`), keyed by `(VID, PID)`. Each
entry is one line: the model name, the USB speed class (`"full"` or `"high"`)
and the datasheet max baud:

```python
(0x0403, 0x6015): ChipInfo("FTDI FT230X / FT231X / FT234XD", "full", 3_000_000),
```

Add the line, and termapy identifies that chip from then on. A pull request is
welcome. Or open an issue with the VID:PID and chip model. A `max_baud_rate` of
`0` marks a non-UART device (bootloader, HID, etc.).

## When you hit "In use" and can't connect

The port lists show termapy's own sessions at a glance. This works in
`/port.list`, the port picker, `/port.usb` and `termapy --ports`. A port's
name is:

- **green** when this session has it open
- **yellow** when another termapy session does: a TUI in another window, or an
  MCP server running in the background

termapy knows this from the breadcrumb every running termapy leaves. So it
opens no port to find out, and it works the same on every OS. Only termapy
sessions show this way. A port that PuTTY, Arduino IDE or any other program
holds stays uncolored. So an uncolored port is not necessarily free.

In the TUI, hover over a colored name in `/port.list` or the port picker.
termapy says which session holds the port and what it is doing: its config,
baud and frame, when it started and from what program. `/app.alive` lists them
all. An MCP client gets the same facts as data: `session` on each port record,
and `holder`, the `/app.alive` record of that session. Without
`TERMAPY_MCP_HOST_INFO=1` on the server, `session` names another session only
as `another termapy session`, and `holder` is null.

When a connect fails because another termapy session holds the port, the
error names that session, from the same breadcrumbs. It also says how to free
the port:

```text
Cannot open COM7: in use by termapy tui, PID 21552, config scratch-COM7 -- stop it with /app.stop 21552, or termapy --stop 21552 from a shell
```

If a config names its port by USB serial number, termapy treats it as the
port that the number names. Under MCP, the holder is `another termapy session`, and the
error suggests nothing, unless the server has `TERMAPY_MCP_HOST_INFO=1`.

`/port.info` and `/port.chip.in_use` report whether another process has the
port open. termapy's own connection counts as "in use". So if you see `yes`
while termapy is connected, that is expected. This helps when something with
no visible window holds a port, for example an MCP server (`termapy --mcp`)
running in the background.

**How in-use is detected, and why it's on-demand.** Detecting in-use means
asking "can this port be opened?". But *opening* a serial port asserts
DTR/RTS, which resets Arduino/ESP32 boards wired for auto-reset. So termapy
never opens a port you did not ask about:

- **Listing and connecting never open bystander ports.** These open nothing at
  all: `/port.list`, plain `termapy --ports`, the port picker, and resolving a
  config's port, the auto-reconnect loop included. The three listing surfaces
  still read the driver and the location. Those come from sysfs on Linux and
  the registry on Windows, which costs a few milliseconds per port and opens no
  device. Resolution and the reconnect loop skip even that. They match on
  device name and serial number, so there is nothing else to look up.
- **Linux / macOS:** termapy reads in-use from `lsof`. It inspects the kernel's
  open-file table without opening the port. So it is always safe, *and* it
  names the holder (e.g. `yes (python (PID 8842))`, i.e. that MCP server). It
  appears in `/port.info`, `/port.chip.in_use` and `termapy --info`, and live
  in `termapy --watch`. As data, it is `in_use` `true`, with the holder in
  `in_use_by`. An MCP client is told `another program`, unless the server has
  `TERMAPY_MCP_HOST_INFO=1`.
- **Windows:** there is no non-invasive equivalent. So termapy shows in-use
  only on explicit request (`/port.info`, `/port.chip.in_use`, `--info`). The
  probe opens the port briefly, with DTR/RTS held de-asserted to minimize
  disturbance. So on Windows, `--watch` shows presence and identity, but not
  in-use: it does not strobe DTR several times a second.

If you see `yes` when termapy is *not* connected, something else has the
handle:

- On Linux, `lsof /dev/ttyUSB0` tells you which process. This is exactly what
  `/port.info` uses.
- On Windows, in Task Manager → Details tab, enable the "Handles" column. Or
  use Process Explorer from Sysinternals.

Common culprits:

- a previous termapy session that did not clean up
- an MCP server still running
- another terminal app (PuTTY, Tera Term, Arduino IDE, the Arduino Serial
  Monitor)
- a vendor-supplied serial monitor or flashing tool
- occasionally, a Windows service that claims COM ports silently

## When you hit "Permission denied" on Linux

Your user must be in the `dialout` group (Debian/Ubuntu) or the `uucp` group
(Arch/Fedora). Add yourself with the command below. Then log out and back in.

```sh
sudo usermod -aG dialout $USER
```

`/port.chip.permissions` reports `ok` or `denied` for each port. So you can
tell ahead of time whether you can open it.

## How termapy writes a port's name

Type a port's name any way the system opens it. termapy writes it one way. On
Windows, that is `COM3`: `com3`, `Com3` and `\\.\COM3` all open it. Every
list, the title bar and a new config say `COM3`.

On Linux and macOS, termapy shows a port by its short name. That is a device
directly in `/dev` without the folder, and on macOS without `cu.`. So
`/dev/ttyUSB0` is `ttyUSB0`, and `/dev/cu.usbserial-A50285BI` is
`usbserial-A50285BI`. The lists (`--ports`, `--watch`, `/port.list`, the
pickers) and the title bar show the short name. `/port.info`, a port's tooltip
and `--json` keep the full path. A new config (`termapy PORT`, `--new`,
`/cfg.new`) stores a port that is plugged in as the system lists it.

Type either. A name with no `/` is a device in `/dev` (on macOS, its `cu.`
node). So `termapy ttyUSB0`, `/port.connect usbserial-A50285BI` and a config's
`"port": "ttyACM0"` work as their paths do. termapy uses a name with a `/` as
typed. A `/dev/serial/by-id/...` link and a `/dev/pts/3` terminal work, and
show in full. So does any port whose short name would read back as another. On
macOS, the short name means the `cu.` node, the one a terminal opens. For the
dial-in node, type `tty.usbserial-...` or its path.

## When your COM number keeps changing

Windows usually remembers each USB-serial cable by its serial number, and puts
it on the same COM port every time. But this falls apart for cheap CH340 /
PL-2303 / generic CP2102 clones that have no real serial number burned in.
Windows keys those by hub port path instead. So the COM number moves every
time you plug into a different port, unplug another cable or reboot.

On macOS and Linux, the story is worse: `/dev/cu.usbserial-*` and
`/dev/ttyUSB*` paths change routinely.

**The fix: identify the cable by its USB serial number, not by its
device name.** termapy supports this in the `port` config field:

```json
"port": "A1B2C3D4"
```

To find the serial number, use `termapy --ports` (it is the rightmost column)
or `/port.chip`. At connect time, termapy scans every connected serial port
and opens the one whose SN matches. This is stable across replugs, machines
and reboots. A config like this connects straight to the board when it loads,
the same as a COM name. termapy asks for a port only when nothing attached
matches.

**Try it with no hardware.** Each simulated port answers to a serial number of
its own: `TERMAPY-DEMO` for `DEMO`, and likewise `TERMAPY-DEMO_JSON` and
`TERMAPY-DEMO_VT100`. `/port.connect TERMAPY-DEMO` connects to the simulator
by serial number. `/port.info` then shows `(resolved from TERMAPY-DEMO)`.

### Fallback chain

A `|`-separated spec tries each candidate in order. The first to resolve wins:

```json
"port": "A1B2C3D4|COM3"
```

This means *"prefer serial number A1B2C3D4; if it's not plugged in, fall
back to literal COM3."* It helps when you have a preferred cable at your desk,
but want the config to still find **something** when you travel with a
different one.

This works for chips without serial numbers too. Just make sure the candidate
that *will* match your primary setup comes first:

```json
"port": "COM3|COM4|/dev/ttyUSB0"
```

### Composes with environment variables

The env-expansion syntax (`$(env.NAME|fallback)`) and the
port-resolution fallback (`|`) layer cleanly:

```json
"port": "$(env.DEVICE_SN)|COM3"
```

termapy expands `DEVICE_SN` first (for example, to `A1B2C3D4`). Then it passes
the result to port resolution, which handles the pipe. Each developer on the
team can export their cable's SN in their shell profile. The committed config
file has a sane literal fallback, so a fresh clone Just Works on *someone's*
machine.

### Ambiguity is a hard error

If you ask for serial number `0001` (common on cheap clones), and two
connected devices both claim that SN, termapy refuses to open. It tells you
which devices collided. When a config with that port loads, termapy asks you
to pick one. Disambiguate with a COM name or a fallback chain. termapy never
silently picks a guess.

### When resolution happens, termapy tells you

After a successful connect using a non-literal spec, termapy prints
one extra line to the screen:

```text
Resolved A1B2C3D4|COM3 -> COM4 (serial number matched A1B2C3D4)
Connected: COM4 115200 8N1  DTR=1 RTS=1 CTS=1 DSR=1 RI=0 CD=1
```

No surprise: you see the spec you wrote and the device you got. For the same
reason, `/port.info` adds a `[resolved from <spec>]` annotation on the `Port:`
line. The title bar shows the actual device name, never the SN, because users
think in COM numbers. Its tooltips follow suit: `port` is the device, and
`serial #` its serial number, however the config names the port. The port
button's tooltip labels its rows as `/port.chip` does (`Serial #`).

### Literal names and `/port.connect`

- `"port": "COM3"` names the port directly.
- A port name matches the port the system would open. On Windows, case does
  not matter, and the `\\.\` prefix is optional (`com3` and `\\.\COM3` are
  `COM3`). On Linux and macOS, a name matches through symlinks (a
  `/dev/serial/by-id/...` link is the device it points to). termapy then shows
  and opens the name the system reports.
- `/port.connect COM7` from the REPL takes a serial number too.
- `/port.connect <X>` changes the port for the session only. It never writes
  to disk. To keep a new SN, run `/cfg.save`. Or edit the config file, through
  the `/cfg` dialog or directly, as for any other config value.

## When a board resets on DTR or RTS

`/port.dtr` and `/port.rts` set one line. Give several values with `~` waits
between them, and termapy sets them in order:

```text
/port.rts on ~200ms off    ->   0
```

That holds RTS on for 200 ms, then releases it. The answer is the level the
line ends at. The wait is a duration with a unit, the same form `/proto.send`
uses (`~25ms`, `~1s`).

- termapy checks every value and wait before it sets the first, so a bad one
  changes nothing.
- A stop during a wait (Escape, Ctrl+C or a script's Stop) still sets the last
  value. So a reset pulse never leaves a board held in reset.
- A network port refuses a wait, because the network changes the timing. A
  single value still works on an `rfc2217://` port.

Adapter lines are active low: `on` drives the pin to 0 V, the level a reset
pin needs. A board with RTS wired to its reset pin resets with
`/port.rts on ~200ms off`.

An ESP32-S3 on its own USB port acts like the two-line auto-reset circuit of
Espressif's dev boards. It is held in reset while RTS is on and DTR is off.
termapy opens a port with both lines on, so the reset takes two commands. Put
them in a `.run` file:

```text
# ESP32-S3 Hard Reset
/port.dtr off
/port.rts on ~200ms off
```

The chip restarts when RTS goes off with DTR off, so it boots its program. If
DTR is on at that moment, the chip starts its download mode instead.

## Resetting the device

A config can say how to restart its device in two config keys. Each holds one
command. A value without the `/` prefix goes to the device as a line.

```json
"reset_soft": "reset soft",
"reset_hard": "/run esp32s3-hard-reset"
```

`/port.reset.soft` runs `reset_soft`, which restarts the device's program.
`/port.reset.hard` runs `reset_hard`, which restarts its chip. Use a hard reset
that works through a control line, such as `/port.rts on ~200ms off`, when the
program may not answer. A bare `/port.reset` shows both commands, the lines
of a `.run` file under its name, and the banner a reset waits for. The demo
config sets both keys, so you can try a reset with no hardware.

The answer is what the device printed while it started. The lines show as they
arrive, then one summary line follows:

```text
/port.reset.hard
Reset hard: waiting for the board...
ESP-ROM:esp32s3-20210327
...
termapy monitor ready: ESP32-S3 DevKitC-1, rev 1.4.0 of 2026-12-24
Reset hard: ready after 235ms, 11 lines
```

The reset ends at the first of these:

- A line matches the profile's `startup_banner`. That line is kept.
- `timeout=` runs out, 5 s by default.
- The device is silent for `quiet=`, 0.5 s by default. Silence ends the reset
  only when the profile has no banner, or after the port dropped. It counts
  only after the first line, or after a dropped port is back.

A board on its own USB, such as a Raspberry Pi Pico, drops its port when its
chip restarts. termapy says `Reset hard: port dropped, reopening...` and opens
the port again by the config's port name. What the board prints while its port
is gone is lost, its banner too, so silence ends that reset. If the port does
not come back before `timeout=`, the reset fails.

After the reset, `on_connect_cmd` runs again, so a JSON framing the board lost
comes back. The profile stays loaded. The frontend's own on-connect key, such
as `tui_on_connect_cmd`, does not run again.

A reset with no key set fails and names the key:
`No hard reset in this config: set reset_hard.` Under `--json` and MCP the
answer is data: the lines, whether the banner matched (`ready`), whether the
port dropped, and the time it took. An MCP client confirms a reset first, as
it does any destructive command. It cannot change the two keys, because a
person's session runs them.

## Advanced: URL-style ports

termapy supports every port format pyserial accepts, including:

- `loop://` -- in-process loopback (what you write comes back, useful for testing)
- `socket://host:port` -- raw TCP
- `rfc2217://host:port` -- network serial over RFC 2217 (ser2net, etc.)
- `hwgrep://regex` -- find by device description
- `spy://port?file=name` -- log every byte in both directions (see [Logging the raw traffic](#logging-the-raw-traffic))

Put the URL in the `port` config field. A port on another machine,
`socket://` or `rfc2217://`, has a page of its own,
[Network ports](network-ports.md). It covers:

- typing one in the port dialog and testing it
- what it cannot do
- sharing this machine's ports with `termapy --serve`

For the full list, see [pyserial's URL handler
docs](https://pyserial.readthedocs.io/en/latest/url_handlers.html).

### Loopback

`loop://` is worth calling out. It echoes whatever you write straight back, so
it exercises the *real* serial read/write path with no hardware. That makes it
handy both interactively (to sanity-check the app) and in CI.

- **In the port picker**, it always appears as a selectable **Pyserial
  Loopback** row, below any real ports. Pick it like any device. It has no
  chip, VID:PID or serial number, because a loopback is not a USB device. CHIP
  and VID:PID show `?`. Its SERIAL # cell is blank, as every optional column's
  is for a port that has no value.
- **In CI**, set `"port": "loop://"` in a config, and drive it headlessly. A
  test that writes a line and expects the same bytes back needs no device.

It differs from `--demo`. The demo simulates a device that *responds*
(request in, reply out). The loopback is a raw round-trip (bytes in, same
bytes out). Use the loopback to test the I/O plumbing, and the demo to test
device conversations.

### Logging the raw traffic

The session log (`/log`) covers everyday use, but it shows decoded text. When you need the exact bytes in both directions, `spy://` is pyserial's own traffic logger. Wrap the port name in the config:

```json
"port": "spy://COM3?file=traffic.txt"
```

Or turn it on from the REPL. To end it, name the port again:

```text
/port.connect spy://COM3?file=traffic.txt
/port.connect COM3
```

Each of those reopens the port, which resets a board that restarts on DTR.

The log goes in the config's `cap/` folder, here `cap/traffic.txt`. So `/cap.list` shows it, and `/cap.dump` prints it. `file=` takes only a path relative to that folder, such as `traffic.txt` or `wire/traffic.txt`. termapy refuses a full path or a `..`, and the port does not open.

The file holds one row per read or write: seconds since the port opened, direction, offset, hex, text.

```text
000000.323 TX   0000  41 54 2B 56 45 52 0D                              AT+VER.
000000.340 RX   0000  41                                                A
000000.340 RX   0000  54 2B 56 45 52 0D                                 T+VER.
```

A reply can span rows, as this one does. That is how the reads fell, not how the device sent it. Rows labeled `CTS`, `DSR`, `RI`, `CD`, `Q-RX` and `Q-TX` are control-line state and pyserial's own calls, not traffic.

The logging itself is pyserial's, and it behaves as pyserial does:

- **Every connect starts the file over,** even one that fails, so a reconnect erases the earlier log.
- **Keep the file name plain.** A `+` becomes a space, and `&` and `#` mean something in a URL.
- **Name the port itself.** A USB serial number is not looked up inside the URL, and `DEMO` cannot be wrapped: both answer `Port not found`.
- **Always give `file=`.** Without it, the log goes to stderr, into your terminal.
- **Leave out pyserial's `raw` option.** With it, every send fails with `write() argument must be str, not bytes`.

## Limiting which ports termapy may open

`TERMAPY_ALLOWED_PORTS` names the ports termapy may open and list on this machine. Set it in the environment termapy starts from, as one regular expression with `|` between the ports:

```text
TERMAPY_ALLOWED_PORTS=COM7|BG03U7VTA|/dev/ttyACM[0-9]
```

- **A port matches whole, ignoring case.** `COM1` allows `COM1` and never `COM10`.
- **Name or serial number, either way round.** An entry matches a port's name as the system lists it, or its USB serial number. With `COM7` allowed, the serial number that belongs to COM7 opens it too. With a serial number allowed, its COM name opens it.
- **Copy the serial number from `/port.list` or `termapy --ports`.** `/port.usb` reads the USB device, whose serial number can differ. On Windows, an FTDI adapter's port adds a channel letter (`BG03U7VTA`) to its device's (`BG03U7VT`).
- **The spelling you type is not what is judged.** On Windows, `com7` and `\\.\COM7` are COM7, and termapy refuses a spelling with a path, a drive or a colon (`COM5:`, `COM2\..\COM5`). On Linux and macOS, a link is judged as the device it points to.
- **A port allowed only by its serial number must be plugged in.** When it is unplugged, its name has no serial number to check. So termapy answers `Port not found` until it is back.
- **What isn't allowed isn't shown.** `/port.list`, `termapy --ports`, the port picker, `--info`, `--watch` and `/port.chip` leave it out. `/port.list` and `--ports` say the list is limited. `/port.usb` draws the bus with no serial number for a device it leaves out. It answers an MCP client only when the server has `TERMAPY_MCP_HOST_INFO=1`.
- **A refusal says why, and names the variable.** In the TUI and CLI, it says which it is: a refused port that is plugged in, or a port that is not found. An MCP client gets one answer for both, `Port not allowed or not found`, so a hidden port and an absent one look the same.
- **The simulator and `loop://` are always allowed.** They reach no device and no network.
- **`hwgrep://` is refused** while the variable is set: pyserial picks its port after termapy has checked it. Name the port instead.
- **A network port must be named exactly.** `socket://` and `rfc2217://` open only when an entry spells the endpoint out, `scheme://host:port`, with no wildcard. `.*` allows any device name and no network host:

  ```text
  TERMAPY_ALLOWED_PORTS=.*|rfc2217://10.0.0.5:2217
  ```

  An entry matches the host as written. termapy trusts a host name to resolve where you expect. To pin it, name the IP address.
- **Read once, at start.** A change takes effect the next time termapy starts. If the value is not a valid regular expression, or holds a space (`COM7 | COM5`), termapy stops at startup. Its message names the variable. A comma is not a separator: `COM7,COM5` is one name, and matches nothing.

When the variable is unset or blank, termapy in the TUI or CLI may open any port. Under `--mcp`, it allows no serial or network port, only the simulator and `loop://`. To set it where an agent cannot change it, see [MCP server](mcp-server.md).

The list limits termapy's own commands, not the machine. Another program, a script or an agent's shell can still open any port the operating system lets it. A USB serial number is whatever the device's firmware reports. So the list keeps termapy off the wrong board, but it does not authenticate one.
