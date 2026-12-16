# Command-line flags

Termapy is a TUI first, but a few things are easier from the shell: **listing
what's plugged in, watching for changes, and inspecting a chip without
launching the UI**. Every flag in the inventory sections below prints
plain text to stdout and exits; none of them load the TUI.  (The
session flags at the end -- `--cli`, `--run`, `-e` -- start a session
instead.)

Because these flags skip the Textual import, they start fast — no
config loading, no widget tree, no config directory scan.  Handy when
you just want to answer "what's plugged in?" from the shell.

```sh
termapy --ports                 # one-line-per-port table
termapy --watch                 # live log of plug/unplug/open/close
termapy --watch sessions        # live log of the running termapys and their commands
termapy --info                  # full per-port chip dump
termapy --info=COM4             # just COM4
termapy --usb                   # the whole USB tree, serial ports marked
```

## `--ports`: what's plugged in right now

A single-line-per-port table, same schema as the in-app port picker.

```text
$ termapy --ports
PORT  MFG   VENDOR     DESCRIPTION        PRODUCT            CHIP                             SPEED       VID:PID    SERIAL #            DRIVER   LOCATION  IF
----  ----  ---------  -----------------  -----------------  -------------------------------  ----------  ---------  ------------------  -------  --------  --
COM3  MSFT  Microchip  USB Serial Device  MPLAB PICkit 5     Microchip MPLAB PICkit 5 (VCOM)  High-Speed  04D8:9036  020026702RYN040952  usbser   1-8.4     1
COM4  FTDI  FTDI       USB Serial Port    FT230X Basic UART  FTDI FT230X / FT231X / FT234XD   Full-Speed  0403:6015  D20JSV68A           FTSER2K  1-8.2
COM7  FTDI  FTDI       USB Serial Port    FT232R USB UART    FTDI FT232R / FT245R             Full-Speed  0403:6001  BG03U7VTA           FTSER2K  1-8.3
```

On Linux and macOS the PORT column shows the short name (`ttyUSB0`,
`usbserial-A50285BI`; see [Port names](ports.md#how-termapy-writes-a-ports-name)),
and `--json` keeps the path.

Three columns name the device, each from a different source:
DESCRIPTION is the name the driver gives the port (often just "USB Serial
Device"), PRODUCT is what the device calls itself (its USB product
string), and CHIP is termapy's own table of known chips.

Columns you don't need are dropped automatically: on a machine where no
port has a serial number, the `SERIAL #` column disappears.  On narrow
terminals, columns drop in this order until the row fits: speed, chip,
VID:PID, driver, vendor, PRODUCT, SERIAL #, IF, location.  PORT, MFG and
DESCRIPTION always stay.

Give a pattern to show only the ports with any field that contains it:
the maker, a serial number, the chip, VID:PID or the port name.  Case is
ignored, and a wildcard (`*`, `?`, `[`) makes a glob that must match a
whole field:

```sh
termapy --ports FTDI            # every FTDI adapter
termapy --ports Microchip
termapy --ports BG03U7VTA       # which COM is this adapter?
termapy --ports "COM[1]"        # COM1 alone; plain COM1 also finds COM10-COM19
```

Exits 0 whether or not anything matches: a pattern that matches nothing
prints `(no ports found)`, an empty answer rather than a failure.

`--ports` lists physical ports only — the ones the OS reports via
pyserial's `comports()`.  Termapy also accepts pyserial URL handlers
(`loop://`, `socket://host:port`, `rfc2217://host:port`, `hwgrep://...`)
as the `port` config value, but those are connection methods rather
than inventory, so they don't appear here.  See
[Serial ports](ports.md) for the full list.

## `--watch`: live log of port events

Polls five times a second and prints a log line for every change — plug,
unplug, open, close, chip re-EEPROM. Baseline rows show what's
present at startup; `Ctrl+C` to exit.

```text
$ termapy --watch
[15:57:57] monitoring 3 port(s); Ctrl+C to exit
[15:57:57]    COM3    closed  MSFT       USB Serial Device   Microchip MPLAB PICkit 5 (VCOM)   High-Speed  04D8:9036  020026702RYN040952
[15:57:57]    COM4    closed  FTDI       USB Serial Port     FTDI FT230X / FT231X / FT234XD    Full-Speed  0403:6015  D20JSV68A
[15:57:57]    COM7    closed  FTDI       USB Serial Port     FTDI FT232R / FT245R              Full-Speed  0403:6001  BG03U7VTA
[15:58:01]    COM7    open    FTDI       USB Serial Port     FTDI FT232R / FT245R              Full-Speed  0403:6001  BG03U7VTA
[15:58:02] -  COM7
[15:58:06] +  COM7
[15:58:06]    COM7    closed  FTDI       USB Serial Port     FTDI FT232R / FT245R              Full-Speed  0403:6001  BG03U7VTA
[15:58:13]    COM4    open    FTDI       USB Serial Port     FTDI FT230X / FT231X / FT234XD    Full-Speed  0403:6015  D20JSV68A
```

In that capture:

- Baseline at `15:57:57` shows the three ports that were plugged in when
  `--watch` started, all closed.
- `15:58:01` — something opened COM7 (blank marker, state column
  flipped to `open`).
- `15:58:02` / `15:58:06` — COM7 was unplugged (`-`), then plugged back
  in (`+`); the line after the `+` shows the post-plug state.
- `15:58:13` — a process opened COM4 (another blank-marker state
  transition).

### Reading the event column

The first column after the timestamp is a single-character event marker:

| Marker  | Meaning                                                          |
| ------- | ---------------------------------------------------------------- |
| *blank* | Baseline snapshot, or open/close transition (see state column)   |
| `+`     | Port appeared (new plug-in). Followed by a full state line.      |
| `-`     | Port disappeared (unplug). Only port name is known.              |
| `~`     | Serial number or VID:PID changed on an existing port (re-EEPROM) |

The `state` column carries `open` / `closed` on its own — no extra verb
needed. When a port toggles from closed to open (another process grabbed
it), the marker stays blank and the state column flips.  Plug events
"punch out" of the stream visually because the `+` / `-` line is
sparse.

### Why you'd use it

`--watch` is the fastest way to answer "which port is this cable?"
without guessing.  Start `termapy --watch`, then plug the cable in:
the `+` line tells you exactly which COM number showed up.  Unplug it
and the `-` line confirms.  No ambiguity, no poking at Device Manager.

It's also handy for diagnosing flaky connectors — if a cable
repeatedly appears and disappears on its own, you'll see a stream of
`+` / `-` events without touching anything.

Output width is ~140 columns and doesn't reflow to fit your terminal.
For long sessions, pipe to a file and `less -S` later:

```sh
termapy --watch > watch.log
less -S watch.log
```

## `--info`: chip details for one or every port

Full multi-line per-port dump — same data the in-app `/port.chip`
command produces, but no TUI.

```sh
termapy --info          # every port
termapy --info=COM4     # just one
```

Example, one known and one unknown chip:

```text
$ termapy --info
  COM3
  Description : USB Serial Device (COM3)
  Manufacturer: Microsoft
  Serial #    : 020026702RYN040952
  Location    : 1-8.3
  Interface # : 1
  VID:PID     : 04D8:000A
  Chip        : unknown
  USB Speed   : unknown (chip not in lookup table)
  In Use      : no
  (chip 04D8:000A not in termapy's lookup table -- please report at https://github.com/hucker/termapy/issues so we can add it)

  COM4
  Description  : USB Serial Port (COM4)
  Manufacturer : FTDI
  Serial #     : D20JSV68A
  VID:PID      : 0403:6015
  Chip         : FTDI FT230X / FT231X / FT234XD
  USB Speed    : USB Full-Speed (1 ms min latency)
  Latency Timer: n/a (Windows - check Device Manager)
  Max Baud Rate: up to 3,000,000 baud
  In Use       : no
```

The COM3 block shows what an unrecognized chip looks like: the VID:PID
is always printed so you can identify it manually, and termapy nudges
you to open an issue so the lookup table can grow.

Exits 0 if at least one port was printed, 1 if the named port wasn't
found or no ports are connected.

## JSON output

`--json` emits JSON instead of the text: an array for `--ports` and
`--usb`, and for `--info` the port's record (an array of them for every
port).  Filter it with the tool you script in:

```sh
termapy --ports --json | jq -r '.[] | select(.vid_pid == "0403:6001") | .device'
```

Each `--ports --json` record has a stable schema:

```json
{
  "device": "COM4",
  "manufacturer": "FTDI",
  "manufacturer_raw": "Future Technology Devices, Inc.",
  "vendor": "FTDI",
  "description": "USB Serial Converter",
  "product": "FT232R USB UART",
  "chip": "FTDI FT232R",
  "speed": "Full-Speed",
  "vid": 1027,
  "pid": 24577,
  "vid_pid": "0403:6001",
  "serial_number": "AL01ABCD",
  "in_use": false,
  "session": null,
  "holder": null,
  "driver": "ftdi_sio",
  "location": "Hub_#0009.Port_#0004",
  "interface_number": null
}
```

Three vendor-related fields, intentionally separate:

- `manufacturer_raw` — the literal string the device descriptor or driver
  INF reports.
- `manufacturer` — the same string folded to a column-friendly short
  form (e.g. `"Future Technology Devices..."` → `"FTDI"`,
  `"Silicon Labs"` → `"SiLabs"`).
- `vendor` — the silicon vendor resolved from the VID per USB-IF
  assignment.  Independent of what the descriptor / INF reports.

These often agree.  They can disagree when a device uses a generic
driver — a Microchip USB-serial chip running on Microsoft's
`usbser.sys` reports `manufacturer_raw = "Microsoft"` (driver INF) but
`vendor = "Microchip"` (VID `0x04D8`).  Engineers diagnosing devices
benefit from seeing all three.

Numbers stay numbers and switches booleans, in every port document
(`--ports`, `--info`, `--usb`); missing values are `null` (not omitted).
`interface_number` is a number (`0`, `1`) for a composite device and
`null` otherwise.  `vid_pid` is the canonical uppercase-hex form
(`10C4:EA60`) for literal matching.  `driver` is the kernel module name on Linux (`ftdi_sio`,
`cdc_acm`, `ch341`, `cp210x`, ...) and the Windows service name
(`FTDIBUS`, `usbser`, `silabser`, ...).  On macOS `driver` is `null` for
now.

`session` is the termapy session holding the port, from the breadcrumb
every running termapy leaves: `"termapy mcp, PID 17140"`, or `null` when
no termapy holds it.  Only termapy sessions are seen there, on every OS,
so `null` does not mean free: PuTTY or another program may have it.
`holder` is that session as `termapy --alive --json` describes it: its
mode, PID, config, port settings, when it started and from what program;
`null` when `session` is.
`in_use` is `true` or `false` only when something checked (the in-use
probe `--info` runs, or a session's breadcrumb), and `null` when nothing
did: `--ports` probes no port.  At a terminal `--ports` colors a port
another termapy session holds yellow.

`--info --json` is the same record, under the same names, followed by
the facts only the chip page has:

```json
{
  "...": "every --ports field, as above",
  "interface": null,
  "negotiated_mbps": 480,
  "latency_timer_ms": 16,
  "max_baud_rate": 3000000,
  "permissions": "ok",
  "in_use_by": "python (PID 8842)"
}
```

`negotiated_mbps` is the link speed the OS negotiated (Linux),
`latency_timer_ms` the FTDI latency timer (Linux), `max_baud_rate` the chip's
datasheet limit (not the rate the port runs at), `permissions` `"ok"` or `"denied"` (`null` on Windows),
and `in_use_by` the program the probe found holding the port (Linux and
macOS; `null` on Windows, where the probe can only tell that it is held).
`/port.chip --json` and `/port.info --json`'s `chip` are the same record.

### Hardware-free CI: `--ports DEMO`

`DEMO` and `DEMO_FAIL` are virtual port names that the OS doesn't
enumerate but termapy can connect to.  Naming one explicitly returns
a synthesized record so CI pipelines can exercise the CLI without
plugging in real hardware:

```sh
termapy --ports DEMO --json
termapy --info DEMO
```

Bare `--ports` (no filter) does NOT include `DEMO` in the listing --
it only appears when you specifically ask for it, the same way
pyserial's `loop://` URL handler is reachable but not enumerated.

## `--serve`: share a port on the network

**Status: prototype.** It may change or be removed in any release.

`termapy --serve PORT ... --listen HOST` shares serial ports on the
network over RFC 2217, each on its own TCP port, for another computer to
open as `rfc2217://HOST:2217`; `--detach` runs it in the background. Its
addresses, ports, one client at a time, the background and the secure
setups are on [Network ports](network-ports.md#sharing-this-machines-ports).

## `--alive` and `--stop`: see and stop sessions

Every running termapy -- a TUI, a CLI, an MCP server an editor started, a
`--web` server, a `--serve` port server -- leaves a breadcrumb in the app state folder
(`%LOCALAPPDATA%\termapy\running\` on Windows) naming its config and the
port it has open.  `--alive` lists them:

```text
$ termapy --alive
running termapys - 2 sessions
PID    MODE  CONFIG  PORT  SETTINGS    VERSION  STARTED              STARTED BY
-----  ----  ------  ----  ----------  -------  -------------------  --------------------
21552  mcp   m3_bin  COM4  115200 8N1  0.80.0   2026-10-27 16:38:45  pwsh.exe 20112
28172  tui   demo    DEMO  115200 8N1  0.80.0   2026-10-31 08:56:24  powershell.exe 17604
```

SETTINGS is the open port's baud and frame.  ADDRESS appears while a
server runs: where a `--serve` port server or a `--web` server answers,
and for `--serve` the client on each port, so with several things running
you can see which port is shared where and who holds it:

```text
PID    MODE   CONFIG  PORT        ADDRESS                                              STARTED
-----  -----  ------  ----------  ---------------------------------------------------  -------------------
64448  serve  -       COM7, COM4  192.168.1.57:2217 (192.168.1.20), 192.168.1.57:2218  2026-11-24 16:09:03
77808  web    -       -           localhost:8000                                       2026-11-24 12:27:11
```

STARTED BY is the program that started the session, past python, termapy
and uv.  A one-shot (`-e`,
`--run`) records no version or starter, which take a tenth of a second to
read.  A narrow terminal drops STARTED BY first.

In the TUI, `/app.alive` adds a STOP column: a `stop` link on every
session but your own, which runs `/app.stop <pid>` for that row and asks
first.  The command line has nothing to click, so `--alive` leaves it out.

`--stop` stops them, after a yes; bare, it lists them as `--alive` does.
Each session is asked to leave and leaves as `/exit` does: its terminal
restored, its port closed, its session log ended.
A TUI holding unsaved settings asks about them first, as its Exit does,
so it may still be running when the timeout is up; answer it there.
termapy never ends a session itself.  One still running when `timeout=`
is up (3 s unless you give one), hung, partway through a firmware write,
or started by an older termapy, keeps running, and the reply names the
command that ends it (`taskkill -PID 22056 -F` on Windows, which works in
cmd, PowerShell and Git Bash alike, `kill -9 22056` elsewhere):

```sh
termapy --stop all      # every termapy, say before an update
termapy --stop serve    # every session of that kind: tui, cli, mcp, web, vt100, serve
termapy --stop 21552    # the session with that PID, as --alive lists it
termapy --stop COM4     # whichever session holds COM4
termapy --stop m3_bin   # the sessions on that config (m3* picks several)
termapy --stop all timeout=10s   # give them longer to leave
termapy --stop all -y            # no question: yes (-y / --yes)
termapy --stop all --no          # no question: no, so it only lists them
```

Inside termapy the same two are `/app.alive` and `/app.stop <target>`:
`/app.stop others` stops every session but the one you type it in,
`/app.stop all` that one too, and `/app.stop me` that one alone, which is
`/exit`.  When a target picks the session you type it in, that one goes
last, through `/exit`, once the others have been asked.
`/app.alive.json` adds what does not fit a row: the config, the Python
executable, the folder the session started in and its session log, each
an absolute path, and the open port's serial number.  A fact a session
does not have (no config, no port open) is `null`.

A question outside the TUI is answered by `-y` (yes) or `--no` (no),
each shown as the answer typed, else at a terminal; with no terminal to
answer on (a pipe, or output sent to a file), the answer is no, said on
stderr.  A pipe never answers, so `termapy --cli < cmds.txt` runs every
line as a command, and a script run for no one says `-y` or `--no`.  A
session you
end with `taskkill` or `kill` writes no `Session End` to its log, and a TUI
ended that way leaves its window as the TUI had it: close the window.  A
session started before breadcrumbs existed is not listed: end that one
from Task Manager or `kill`, once.

### `--watch sessions`: what they do, live

`--watch sessions` is `--alive` kept running. It lists the sessions running
when it starts, then prints a line whenever one starts (`+`), loads a
config, opens or closes its port or gets a client on a served port (`~`),
exits (`-`), or dies without cleaning up (`x`: its breadcrumb was left
behind). Between those lines come the lines each session's log gains: what
an MCP agent asks (`$`), what a session sends (`>`) and its failures (`!`).

```text
$ termapy --watch sessions
[11:02:33] monitoring 2 termapy session(s); Ctrl+C to exit
[11:02:33]    66592  mcp  esp32s3-arduino  COM8  115200 8N1
[11:02:33]    50592  mcp  quick-COM4       -
[11:02:39]    66592  mcp  esp32s3-arduino  $ temp  (normal)
[11:02:39]    66592  mcp  esp32s3-arduino  > {"cmd":"temp","id":19}
[11:02:41] +  71200  tui  demo             -
[11:02:42] ~  71200  tui  demo             DEMO  115200 8N1
[11:02:50] -  71200  tui  demo             exited
[11:03:02] x  50592  mcp  quick-COM4       died
```

`--verbose` adds what the device answered (`<`) and termapy's own output
(`#`); `--quiet` shows only the starts, changes and exits. A log line keeps
the time the session wrote it.

The watch reads what the sessions write anyway, their breadcrumbs and
session logs, so watching costs them nothing, and it writes nothing. A TUI
and an MCP server keep a session log; the plain CLI keeps none, so a CLI
session shows only its start, changes and exit. A log is followed from
where it ends when the watch starts, so nothing is replayed; a session that
starts while you watch is shown from its start, so you see the `/cfg.load`
an agent opens with.

## Every flag, by job

The same five groups `termapy --help` prints, in the same order.  The
flags with a section above link to it.  The common flags have a short
form, shown first; `-h` prints the same help.  Inside termapy,
`/help.cli` shows that same help, rendered by the parser itself, so an
agent over MCP can read it too; and a command with a flag twin
(`/port.list`, `/app.alive`) names its flag on its `/help` page.

A command line does one job: the one the flag that chooses it names
(`--ports`, `--serve`, `-e`, `--mcp`, ...), or, with none, a session on
the config. It takes only the options that job reads, and names its
config one way: a config or port, `--demo`, `--new` or `--board`.
Anything else is a usage error (exit 2) that says so, never a flag
ignored. A usage error is one line, then where the flags are:

```text
$ termapy --listen localhost
termapy: error: --listen needs --serve
(termapy --help lists every flag)
$ termapy --version --serve DEMO
termapy: error: use --version or --serve, not both
(termapy --help lists every flag)
$ termapy --demo rig
termapy: error: use rig or --demo to name the config, not both
(termapy --help lists every flag)
```

### Start a session

| Flag              | What it does                                                  |
| ----------------- | ------------------------------------------------------------- |
| `CONFIG` | Open that config (see [Getting started](getting-started.md)). |
| `PORT [SETTING ...]` | Not a flag: a port where the config goes opens the port with its own config, kept beside your other configs (see [Quick open](getting-started.md#quick-open-just-a-port)). |
| `-d`, `--demo`    | Set up (if needed) and start the demo device config.          |
| `--new NAME PORT [SETTING ...]` | Create config NAME for PORT and start it connected (see [Quick setup](getting-started.md#quick-setup)). |
| `--board BOARD`   | Start a dev board's starter config, creating it on first use from the attached board (see [Dev boards](boards.md)). |
| `--cfg-dir PATH`  | Override the default config directory for this run.           |
| `-c`, `--cli`     | Plain-text mode instead of the TUI, an interactive REPL; `--run` and `-e` imply it.  With no config, shows a welcome banner listing available ports -- use `/port.connect <name>` to pick one. |
| `--vt100`         | Start in VT100 passthrough mode (see [VT100 mode](vt100.md)). |
| `--web [[HOST:]PORT]` | Serve the TUI in a browser: `http://localhost:8000`, this machine only, unless `9000`, `192.168.1.50` or `192.168.1.50:9000` says otherwise; an IPv6 address takes its port after brackets, `[::1]:9000`. A network address opens it to other computers, with no login, so files stay inside the config folder as under MCP ([Browser](environment.md#browser-termapy---web)). A browser tab is a WEB session: the TUI without the console. |
| `--serve [PORT[=TCPPORT] ...]` | Share serial ports on the network over RFC 2217, with no TUI (see [`--serve`](#--serve-share-a-port-on-the-network)). Each port gets its own TCP port, 2217 and up; with no ports it lists them. |
| `--listen HOST` | The address `--serve` listens on, required: without it `--serve` lists this machine's addresses and exits. `localhost` keeps it to this machine; a network address has no login. |
| `--detach` | With `--serve`, run the server in the background with no window; it prints its PID, addresses and output file, and returns. |
| `--mcp`           | Run as a stdio MCP server for an AI agent (see [MCP server](mcp-server.md)); `--mcp-verbose` tees its log to stderr. |

### Run one thing and exit

| Flag              | What it does                                                  |
| ----------------- | ------------------------------------------------------------- |
| `-e`, `--exec CMD...` | Run one command and exit (CLI mode).  The command is the rest of the line, quotes optional, so `-e` goes last.  Implies `--cli` and `--no-color`.  See [One-shot exec](#one-shot-exec--e----exec) below. |
| `-r`, `--run SCRIPT` | Run a `.run` script headlessly, then exit.                    |
| `--proto NAME`    | Run a `.pro` protocol test headlessly and write JSON results (see [Protocol testing](protocol-testing.md)). |
| `-y`, `--yes`     | Answer yes to the command line's questions: `--stop`, `--new`'s overwrite, a CLI session's. Without it or `--no` they are asked at a terminal, else answered no; a pipe never answers. Not the TUI's dialogs; never under `--mcp`. |
| `--no`            | Answer no to the same questions without asking, even at a terminal, shown as answered. Not with `-y`. Not the TUI's dialogs; never under `--mcp`. |

### Settings

Shape a CLI run's output; each lasts this run.

| Flag              | What it does                                                  |
| ----------------- | ------------------------------------------------------------- |
| `--no-color`      | Plain output without ANSI color (implied by `-e`).            |
| `--silent`        | Output level: errors only (a script reads `CmdResult.value`). |
| `-q`, `--quiet`   | Output level: command results only.                           |
| `--verbose`       | Output level: results + data + progress chatter.              |
| `--term-width N`  | Override the terminal width for CLI output (default: detected). |

### Ask about the machine (no session)

Each of these prints and exits, and takes only what its row names:
`--json` where the `--json` row lists it, `--no-color` with `--ports` and
`--usb`, the output levels with `--watch sessions`, `-y`/`--no` with
`--stop`, `--strict` with `--validate-profile`. Any other flag beside one
is a usage error rather than an option that is never read.

| Flag              | What it does                                                  |
| ----------------- | ------------------------------------------------------------- |
| `-v`, `-V`, `--version` | Print the installed version and its release month (`termapy 0.83.0 (Nov 2026)`) and exit; with `--json`, `{"version": ..., "released": "2026-11-29"}`. Same as `-e /app.ver`. |
| `--check`         | Validate a config, named or by path, print JSON status, exit. A port is not a config, so it makes no quick config. |
| `-p`, `--ports [PATTERN]` | List the serial ports (see [`--ports`](#--ports-whats-plugged-in-right-now) above). Same as `-e /port.list`. |
| `-w`, `--watch [ports\|sessions]` | Print port events as they happen (see [`--watch`](#--watch-live-log-of-port-events) above); `sessions` prints what the running termapys do (see [`--watch sessions`](#--watch-sessions-what-they-do-live) above). |
| `-i`, `--info [PORT]` | Chip details for one or every port (see [`--info`](#--info-chip-details-for-one-or-every-port) above). Same as `-e /port.chip`. |
| `-u`, `--usb`     | Whole USB tree with serial ports marked, in color at a terminal (Windows and Linux); pairs with `--json`. Same as `-e /port.usb`. |
| `-j`, `--json`    | JSON instead of a table for `--ports`, `--usb`, `--info`, `--alive` and `--version`; with `-e`, the command's own `--json` (see [JSON output](#json-output) above). The chip lookup table is `-e /port.chip.list --json`. |
| `--validate-profile PATH` | Validate a device profile (.json or .toml) against the schema; exit 0 if valid, 1 with errors. `--strict` treats compatibility warnings as errors, for CI. Same as `-e /profile.validate`. |

### Running termapys

| Flag              | What it does                                                  |
| ----------------- | ------------------------------------------------------------- |
| `--alive`         | List the termapys running on this machine (see [`--alive` and `--stop`](#--alive-and---stop-see-and-stop-sessions) above). Same as `-e /app.alive`. |
| `--stop TARGET`   | Ask the termapys a TARGET picks to exit; bare, list them (same section). Same as `-e /app.stop`. |

Any REPL command also accepts `--json` to render its result as a JSON
envelope -- `termapy -e /port.list --json` pipes cleanly to `jq`: stdout
carries the envelope alone, and every other line (a note, a warning, a
connect message, a device's reply after a send) goes to stderr.
The flag means JSON wherever it stands: `termapy --json -e /port.list`
is the same command, the flag handed to it. Whatever happens, the run
prints exactly one envelope: an unknown command, a port that will not
open and a run that cannot start (an unknown config or port, a config
that will not load, a usage error) answer with one carrying the error,
the stderr line and the exit code as without `--json`. Only `--silent`
prints nothing.
See [Scripting](scripting.md#json-output-termrequest-on-or---json-per-call).

`termapy --help` has the full list.

## One-shot exec: `-e` / `--exec`

Run a single command, print its output to stdout, exit with status 0
(success) or 1 (failure):

```sh
termapy my_device -e AT+VER             # send a device command
termapy my_device -e /help port         # run a slash command
termapy my_device --exec /proto.crc.calc crc16-modbus 01 03 00 00 00 02
```

One command per invocation: a second `-e`, or a line break inside one,
is refused.  Several commands go in a `.run` file, run with `--run`.

A one-shot opens the config's port only when its command uses it: a
device line, or a command whose declaration says so (`/term.send`,
`/term.raw`, `/expect`).  So `termapy my_device -e /port.list` lists the
ports with the board unplugged, and `termapy my_device -e AT+VER` fails
with the port error.  A command that needs the port only for some of its
arguments (`/proto.crc.find`, `/proto.send`, `/cap.poll`, `$(X) <- ...`)
is tried with the port, and runs anyway when it will not open: `bin=` and
`--dry-run` answer with the board unplugged, and one that needed the port
says so with the reason it would not open.  A `--run` script always
connects first.

### Worked example

The general shape is `termapy <cfg> -e <command>`.  For a
device whose cfg is `my_device`, asking for the firmware version
might look like:

```text
$ termapy my_device -e "AT+VER"
Firmware v1.4.2
$ echo $?
0
```

One line from the device, exit 0, no banner, no echo prefix, no
ANSI -- ready to feed into `awk`, `grep`, or `jq`.

If you don't have a cfg set up yet, swap the cfg name for `--demo`
to use the bundled simulator (no hardware needed); the rest of the
shape is identical:

```text
$ termapy --demo -e "AT+INFO"
Bassomatic v77 v1.0
Uptime: 0h 0m 0s
Free memory: 29135 bytes
```

### Exit code contract

Exit `0` if termapy successfully dispatched the command, `1` if the
dispatch itself failed.  **Termapy's dispatch is what's checked, not
the device's response.**  An unknown slash command exits 1 because
termapy can detect it locally:

```text
$ termapy --demo -e "/notacommand"
  Error: Unknown command: notacommand
$ echo $?
1
```

But a device-side error text (e.g. the simulator's
`"ERROR: Unknown command 'AT+NOPE'"`) still exits 0 -- termapy sent
the command and got a reply -- with `--json` too, where the envelope
says `success: false` with the reply as its `error`.  Reading device errors from exit codes
requires a device profile that parses the response, or you can
``grep -q`` the stdout yourself.

`--run` follows the same contract for the whole script: exit `0` when
every line succeeded and the script ran to its end, `1` when a line
failed, the script was not found, or a stop, a script error or a Ctrl+C
ended it early.  A script runs past a failing line, so the exit code is
how a CI step learns that one did; a line of a nested script counts, and
so does one a stop cut short.  `-e "/run <script>"` exits `1` in the same
cases, and `/run` ends with the count (`Error: checks.run: 2 lines
failed`), or `Error: checks.run did not finish` when it ended early with
no failed line.  A Ctrl+C before any command runs, while plugins, the
config or the port load, exits `130`, with `termapy: interrupted` on
stderr.

Three things a one-shot never does: start a TUI (`-e` with no command
is a usage error, exit `2`, and `/app.tui` in a one-shot or a `--run`
script answers `Not available in a one-shot.`), wait on a
reader that left (when the process reading stdout closes the pipe, as
`| head` does, termapy stops quietly), or print a traceback for either.

**Quoting.** `-e` takes the rest of the command line, as `ssh host cmd
args` does: the words after it, joined with single spaces, are the
command, so quotes are optional and `-e` goes last -- every word after
it belongs to the command, a `--flag` included.  Quote when the command's
own spacing matters, or when the shell would expand something in it:

```sh
termapy cfg -e start_system a=23 b=24     # the rest of the line is the command
termapy cfg -e "start_system a=23 b=24"   # the same command
termapy cfg -e "/print two  spaces"       # quoted: the shell would collapse the run
termapy cfg -e '/print $(X)'              # quoted: bash and PowerShell would expand $(X) first
```

**Suppressed chrome.** Connect-time autorun (`on_connect_cmd`,
the help banner), the "`Connected: ...`" banner, and the
input-echo prefix (`> AT+VER`)
are all suppressed in `--exec` -- captured stdout contains only the
command's output.  `--exec` also implies `--no-color` so ANSI
escapes never reach captured stdout.  `-e` runs exactly one command;
if your one-shot needs init steps, write a `.run` file and use
`--run`.

**Pair with `request_mode=true`** in cfg to emit a JSON envelope
(`{cmd, success, error, value, data, output_lines, elapsed_s}`) instead of plain text.
Piped or captured, each envelope is one line, so a consumer can read
stdout line by line. At a terminal termapy lays it out for a person, as
`json_fmt.indent` and `json_fmt.highlight` say (`/term.json_fmt`).

**Mutual exclusion.** `--exec` and `--run` can't both be set; passing
both exits with an argparse error.

## Try without hardware: `TERMAPY_DEMO_FLEET`

Want to see what `--ports`, `--watch`, or `--info` look like without any
USB-serial adapters plugged in?  Set `TERMAPY_DEMO_FLEET=1` and termapy
will enumerate a fixed three-port synthetic fleet (FTDI FT232R on COM3,
Silicon Labs CP2102 on COM4, Microsoft USB Serial on COM7) instead of
calling the OS.  It is a switch, not a boolean: any non-empty value
turns it on.

```sh
TERMAPY_DEMO_FLEET=1 termapy --ports    # fake three-port table
TERMAPY_DEMO_FLEET=1 termapy --info=COM4  # fake CP2102 info dump
```

Useful for docs, screenshots, trying the tool before you own hardware,
and cross-platform bug reports.  This is a sibling to the `DEMO` port
(which fakes an *open* serial connection) and `DEMO_FAIL` (which makes
opens deterministically fail).
