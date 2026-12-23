# Command-line flags

termapy is a TUI first. But a few things are easier from the shell: **listing
what's plugged in, watching for changes, and inspecting a chip without
launching the UI**. Every flag in the inventory sections below prints plain
text to stdout and exits. None of them loads the TUI. The session flags at the
end (`--cli`, `--run`, `-e`) start a session instead.

These flags skip the Textual import, so they start fast: no config loading, no
widget tree, no config directory scan. That is handy when you just want to
answer "what's plugged in?" from the shell.

```sh
termapy --ports                 # one-line-per-port table
termapy --watch                 # live log of plug/unplug/open/close
termapy --watch sessions        # live log of the running termapys and their commands
termapy --info                  # full per-port chip dump
termapy --info=COM4             # just COM4
termapy --usb                   # the whole USB tree, serial ports marked
```

## `--ports`: what's plugged in right now

A single-line-per-port table, with the same schema as the in-app port picker.

```text
$ termapy --ports
PORT  MFG   VENDOR     DESCRIPTION        PRODUCT            CHIP                             SPEED       VID:PID    SERIAL #            DRIVER   LOCATION  IF
----  ----  ---------  -----------------  -----------------  -------------------------------  ----------  ---------  ------------------  -------  --------  --
COM3  MSFT  Microchip  USB Serial Device  MPLAB PICkit 5     Microchip MPLAB PICkit 5 (VCOM)  High-Speed  04D8:9036  020026702RYN040952  usbser   1-8.4     1
COM4  FTDI  FTDI       USB Serial Port    FT230X Basic UART  FTDI FT230X / FT231X / FT234XD   Full-Speed  0403:6015  D20JSV68A           FTSER2K  1-8.2
COM7  FTDI  FTDI       USB Serial Port    FT232R USB UART    FTDI FT232R / FT245R             Full-Speed  0403:6001  BG03U7VTA           FTSER2K  1-8.3
```

On Linux and macOS, the PORT column shows the short name (`ttyUSB0`,
`usbserial-A50285BI`; see [Port names](ports.md#how-termapy-writes-a-ports-name)).
`--json` keeps the path.

Three columns name the device, each from a different source:

- DESCRIPTION is the name the driver gives the port (often just "USB Serial
  Device").
- PRODUCT is what the device calls itself (its USB product string).
- CHIP comes from termapy's own table of known chips.

termapy drops columns you do not need automatically. For example, on a machine
where no port has a serial number, the `SERIAL #` column disappears. On narrow
terminals, columns drop in this order until the row fits: speed, chip,
VID:PID, driver, vendor, PRODUCT, SERIAL #, IF, location. PORT, MFG and
DESCRIPTION always stay.

To show only the ports with any field that contains a pattern, give the
pattern. The fields include the maker, a serial number, the chip, VID:PID and
the port name. Case is ignored. A wildcard (`*`, `?`, `[`) makes a glob that must
match a whole field:

```sh
termapy --ports FTDI            # every FTDI adapter
termapy --ports Microchip
termapy --ports BG03U7VTA       # which COM is this adapter?
termapy --ports "COM[1]"        # COM1 alone; plain COM1 also finds COM10-COM19
```

`--ports` exits 0 whether or not anything matches. A pattern that matches
nothing prints `(no ports found)`: an empty answer, not a failure.

`--ports` lists physical ports only: the ones the OS reports through
pyserial's `comports()`. termapy also accepts pyserial URL handlers
(`loop://`, `socket://host:port`, `rfc2217://host:port`, `hwgrep://...`)
as the `port` config value. But those are connection methods, not inventory,
so they do not appear here. For the full list, see [Serial ports](ports.md).

## `--watch`: live log of port events

`--watch` polls five times a second, and prints a log line for every change:
plug, unplug, open, close, chip re-EEPROM. Baseline rows show what is present
at startup. To exit, press `Ctrl+C`.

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
  in (`+`). The line after the `+` shows the post-plug state.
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

The `state` column carries `open` / `closed` on its own, so no extra verb is
needed. When a port toggles from closed to open (another process grabbed it),
the marker stays blank, and the state column flips. Plug events "punch out"
of the stream visually, because the `+` / `-` line is sparse.

### Why you'd use it

`--watch` is the fastest way to answer "which port is this cable?" without
guessing:

1. Start `termapy --watch`.
2. Plug the cable in. The `+` line tells you exactly which COM number showed
   up.
3. Unplug it. The `-` line confirms.

No ambiguity, no poking at Device Manager.

It is also handy for diagnosing flaky connectors. If a cable repeatedly
appears and disappears on its own, you see a stream of `+` / `-` events
without touching anything.

Output width is ~140 columns, and does not reflow to fit your terminal. For
long sessions, pipe the output to a file. Then read it later with `less -S`:

```sh
termapy --watch > watch.log
less -S watch.log
```

## `--info`: chip details for one or every port

A full multi-line dump per port: the same data the in-app `/port.chip`
command produces, but with no TUI.

```sh
termapy --info          # every port
termapy --info=COM4     # just one
```

An example, with one known and one unknown chip:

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

The COM3 block shows what an unrecognized chip looks like. termapy always
prints the VID:PID, so you can identify the chip manually. It also nudges you
to open an issue, so the lookup table can grow.

`--info` exits 0 if it printed at least one port. It exits 1 if the named port
was not found, or no ports are connected.

## JSON output

`--json` emits JSON instead of the text:

- an array for `--ports` and `--usb`
- for `--info`, the port's record, or an array of them for every port

Filter it with the tool you script in:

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
  assignment. It does not depend on what the descriptor / INF reports.

These often agree. They can disagree when a device uses a generic driver. For
example, a Microchip USB-serial chip running on Microsoft's `usbser.sys`
reports `manufacturer_raw = "Microsoft"` (driver INF), but
`vendor = "Microchip"` (VID `0x04D8`). Engineers diagnosing devices benefit
from seeing all three.

In every port document (`--ports`, `--info`, `--usb`), numbers stay numbers,
and switches stay booleans. A missing value is `null`, not omitted.
`interface_number` is a number (`0`, `1`) for a composite device, and `null`
otherwise. `vid_pid` is the canonical uppercase-hex form (`10C4:EA60`), for
literal matching. `driver` is the kernel module name on Linux (`ftdi_sio`,
`cdc_acm`, `ch341`, `cp210x`, ...). On Windows, it is the service name
(`FTDIBUS`, `usbser`, `silabser`, ...). On macOS, `driver` is `null` for now.

`session` is the termapy session that holds the port, from the breadcrumb
every running termapy leaves. It is `"termapy mcp, PID 17140"`, or `null` when
no termapy holds the port. Only termapy sessions show there, on every OS. So
`null` does not mean free: PuTTY or another program may have it.

`holder` is that session as `termapy --alive --json` describes it: its mode,
PID, config, port settings, when it started and from what program. It is
`null` when `session` is.

`in_use` is `true` or `false` only when something checked: the in-use probe
`--info` runs, or a session's breadcrumb. It is `null` when nothing did:
`--ports` probes no port. At a terminal, `--ports` colors yellow a port that
another termapy session holds.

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

- `negotiated_mbps` is the link speed the OS negotiated (Linux).
- `latency_timer_ms` is the FTDI latency timer (Linux).
- `max_baud_rate` is the chip's datasheet limit, not the rate the port runs at.
- `permissions` is `"ok"` or `"denied"` (`null` on Windows).
- `in_use_by` is the program the probe found holding the port (Linux and
  macOS). It is `null` on Windows, where the probe can only tell that the port
  is held.

`/port.chip --json` and `/port.info --json`'s `chip` are the same record.

### Hardware-free CI: `--ports DEMO`

`DEMO` and `DEMO_FAIL` are virtual port names that the OS does not enumerate,
but termapy can connect to. If you name one explicitly, termapy returns a
synthesized record. So CI pipelines can exercise the CLI without real
hardware plugged in:

```sh
termapy --ports DEMO --json
termapy --info DEMO
```

Bare `--ports` (no filter) does NOT include `DEMO` in the listing. `DEMO`
appears only when you specifically ask for it. In the same way, pyserial's
`loop://` URL handler is reachable but not enumerated.

## `--serve`: share a port on the network

**Status: prototype.** It may change or be removed in any release.

`termapy --serve PORT ... --listen HOST` shares serial ports on the network
over RFC 2217, each on its own TCP port. Another computer opens one as
`rfc2217://HOST:2217`. `--detach` runs the server in the background.
[Network ports](network-ports.md#sharing-this-machines-ports) covers:

- its addresses and ports
- one client at a time
- the background
- the secure setups

## `--alive` and `--stop`: see and stop sessions

Every running termapy leaves a breadcrumb in the app state folder
(`%LOCALAPPDATA%\termapy\running\` on Windows). That includes a TUI, a CLI, an
MCP server an editor started, a `--web` server and a `--serve` port server.
The breadcrumb names the session's config and the port it has open. `--alive`
lists them:

```text
$ termapy --alive
running termapys - 2 sessions
PID    MODE  CONFIG  PORT  SETTINGS    VERSION  STARTED              STARTED BY
-----  ----  ------  ----  ----------  -------  -------------------  --------------------
21552  mcp   m3_bin  COM4  115200 8N1  0.80.0   2026-10-27 16:38:45  pwsh.exe 20112
28172  tui   demo    DEMO  115200 8N1  0.80.0   2026-10-31 08:56:24  powershell.exe 17604
```

SETTINGS is the open port's baud and frame. ADDRESS appears while a server
runs. It shows where a `--serve` port server or a `--web` server answers, and
for `--serve`, the client on each port. So with several things running, you
can see which port is shared where, and who holds it:

```text
PID    MODE   CONFIG  PORT        ADDRESS                                              STARTED
-----  -----  ------  ----------  ---------------------------------------------------  -------------------
64448  serve  -       COM7, COM4  192.168.1.57:2217 (192.168.1.20), 192.168.1.57:2218  2026-11-24 16:09:03
77808  web    -       -           localhost:8000                                       2026-11-24 12:27:11
```

STARTED BY is the program that started the session, past python, termapy and
uv. A one-shot (`-e`, `--run`) records no version or starter, because they
take a tenth of a second to read. A narrow terminal drops STARTED BY first.

In the TUI, `/app.alive` adds a STOP column: a `stop` link on every session
but your own. The link runs `/app.stop <pid>` for that row, and asks first.
The command line has nothing to click, so `--alive` leaves the column out.

`--stop` stops them, after a yes. Bare, it lists them as `--alive` does.
termapy asks each session to leave, and the session leaves as `/exit` does:
its terminal restored, its port closed, its session log ended. A TUI that holds
unsaved settings asks about them first, as its Exit does. So it may still be
running when the timeout is up. Answer it there.

termapy never ends a session itself. A session can still be running when
`timeout=` is up (3 s unless you give one). It may be hung, partway through a
firmware write, or started by an older termapy. That session keeps running,
and the reply names the command that ends it:

- `taskkill -PID 22056 -F` on Windows, which works in cmd, PowerShell and Git
  Bash alike
- `kill -9 22056` elsewhere

Examples of `--stop`:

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

Inside termapy, the same two are `/app.alive` and `/app.stop <target>`:

- `/app.stop others` stops every session but the one you type it in.
- `/app.stop all` stops that one too.
- `/app.stop me` stops that one alone, which is `/exit`.

When a target picks the session you type it in, that one goes last, through
`/exit`, once the others have been asked. `/app.alive.json` adds what does not
fit a row:

- the config, the Python executable, the folder the session started in and
  its session log, each an absolute path
- the open port's serial number

A fact a session does not have (no config, no port open) is `null`.

Outside the TUI, `-y` (yes) or `--no` (no) answers a question, and each shows
as the answer typed. Without them, termapy asks at a terminal. With no
terminal to answer on (a pipe, or output sent to a file), the answer is no,
said on stderr. A pipe never answers. So `termapy --cli < cmds.txt` runs every
line as a command, and a script run for no one says `-y` or `--no`.

A session you end with `taskkill` or `kill` writes no `Session End` to its
log. A TUI ended that way leaves its window as the TUI had it: close the
window. A session started before breadcrumbs existed is not listed. End that
one from Task Manager or `kill`, once.

### `--watch sessions`: what they do, live

`--watch sessions` is `--alive` kept running. It lists the sessions running
when it starts. Then it prints a line whenever a session:

- starts (`+`)
- loads a config, opens or closes its port, or gets a client on a served port
  (`~`)
- exits (`-`)
- dies without cleaning up (`x`: its breadcrumb was left behind)

Between those lines come the lines each session's log gains: what an MCP agent
asks (`$`), what a session sends (`>`) and its failures (`!`).

```text
$ termapy --watch sessions
[11:02:33] monitoring 2 termapy session(s); Ctrl+C to exit
[11:02:33]    66592  mcp  esp32s3-arduino  COM8  115200 8N1
[11:02:33]    50592  mcp  scratch-COM4     -
[11:02:39]    66592  mcp  esp32s3-arduino  $ temp  (normal)
[11:02:39]    66592  mcp  esp32s3-arduino  > {"cmd":"temp","id":19}
[11:02:41] +  71200  tui  demo             -
[11:02:42] ~  71200  tui  demo             DEMO  115200 8N1
[11:02:50] -  71200  tui  demo             exited
[11:03:02] x  50592  mcp  scratch-COM4     died
```

`--verbose` adds what the device answered (`<`) and termapy's own output
(`#`). `--quiet` shows only the starts, changes and exits. A log line keeps
the time the session wrote it.

The watch reads what the sessions write anyway: their breadcrumbs and session
logs. So watching costs them nothing, and the watch writes nothing. A TUI and
an MCP server keep a session log. The plain CLI keeps none, so a CLI session
shows only its start, changes and exit. The watch follows a log from where it
ends when the watch starts, so nothing is replayed. A session that starts
while you watch shows from its start. So you see the `/cfg.load` an agent
opens with.

## Every flag, by job

These are the same five groups `termapy --help` prints, in the same order. The
flags with a section above link to it. The common flags have a short form,
shown first. `-h` prints the same help. Inside termapy, `/help.cli` shows that
same help, rendered by the parser itself, so an agent over MCP can read it
too. A command with a flag twin (`/port.list`, `/app.alive`) names its flag on
its `/help` page.

A command line does one job. The flag that chooses the job names it
(`--ports`, `--serve`, `-e`, `--mcp`, ...). With no such flag, the job is a
session on the config. A command line takes only the options its job reads.
It names its config one way: a config or port, `--demo`, `--new` or
`--board`. Anything else is a usage error (exit 2) that says so, never a flag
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
| `PORT [SETTING ...]` | Not a flag: a port where the config goes opens the port with its own scratch config, kept beside your other configs (see [Scratch configs](getting-started.md#scratch-configs-just-a-port)). |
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
| `-e`, `--exec CMD...` | Run one command and exit (CLI mode).  The command is the rest of the line, quotes optional, so `-e` goes last.  Implies `--cli`, and `--no-color` when stdout is a pipe or a file.  See [One-shot exec](#one-shot-exec--e----exec) below. After a port, text without the prefix goes to the device raw (see [A port and text](#a-port-and-text-sent-raw)). |
| `--wait DURATION` | With `-e`: how long the device must be quiet to end its reply, `500ms` when not given. `0` sends and exits without reading. Goes before `-e` (see [`--wait`](#how-long-it-waits---wait)). |
| `-r`, `--run SCRIPT` | Run a `.run` script headlessly, then exit.                    |
| `--proto NAME`    | Run a `.pro` protocol test headlessly and write JSON results (see [Protocol testing](protocol-testing.md)). |
| `-y`, `--yes`     | Answer yes to the command line's questions: `--stop`, `--new`'s overwrite, a CLI session's. Without it or `--no` they are asked at a terminal, else answered no; a pipe never answers. Not the TUI's dialogs; never under `--mcp`. |
| `--no`            | Answer no to the same questions without asking, even at a terminal, shown as answered. Not with `-y`. Not the TUI's dialogs; never under `--mcp`. |

### Settings

These flags shape a CLI run's output. Each lasts this run.

| Flag              | What it does                                                  |
| ----------------- | ------------------------------------------------------------- |
| `--no-color`      | Plain output without ANSI color (implied by `-e`).            |
| `--silent`        | Output level: errors only (a script reads `CmdResult.value`). |
| `-q`, `--quiet`   | Output level: command results only.                           |
| `--verbose`       | Output level: results + data + progress chatter.              |
| `--term-width N`  | Override the terminal width for CLI output (default: detected). |

### Ask about the machine (no session)

Each of these prints and exits, and takes only what its row names:

- `--json` where the `--json` row lists it
- `--no-color` with `--ports` and `--usb`
- the output levels with `--watch sessions`
- `-y`/`--no` with `--stop`
- `--strict` with `--validate-profile`

Any other flag beside one is a usage error, not an option that is never read.

| Flag              | What it does                                                  |
| ----------------- | ------------------------------------------------------------- |
| `-v`, `-V`, `--version` | Print the installed version and its release month (`termapy 0.83.0 (Nov 2026)`) and exit; with `--json`, `{"version": ..., "released": "2026-11-29"}`. Same as `-e /app.ver`. |
| `--check`         | Validate a config, named or by path, print JSON status, exit. A port is not a config, so it makes no scratch config. |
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

Any REPL command also accepts `--json`, to render its result as a JSON
envelope. At a terminal the envelope is indented and colored, as
`json_fmt.indent` and `json_fmt.highlight` say. Into a pipe or a file it is
one line, so `termapy -e /port.list --json` pipes cleanly to `jq`. stdout carries
the envelope alone. Every other line goes to stderr: a note, a warning, a
connect message, a device's reply after a send. The flag means JSON wherever
it stands: `termapy --json -e /port.list` is the same command, with the flag
handed to it.

Whatever happens, the run prints exactly one envelope. These answer with an
envelope that carries the error:

- an unknown command
- a port that will not open
- a run that cannot start (an unknown config or port, a config that will not
  load, a usage error)

The stderr line and the exit code are the same as without `--json`. Only
`--silent` prints nothing. See
[Scripting](scripting.md#json-output-termrequest-on-or---json-per-call).

`termapy --help` has the full list.

## One-shot exec: `-e` / `--exec`

`-e` runs a single command, prints its output to stdout, and exits with status
0 (success) or 1 (failure):

```sh
termapy my_device -e AT+VER             # send a device command
termapy my_device -e /help port         # run a slash command
termapy my_device --exec /proto.crc.calc crc16-modbus 01 03 00 00 00 02
```

One command per invocation: termapy refuses a second `-e`, or a line break
inside one. Put several commands in a `.run` file, and run it with `--run`.

**Git Bash on Windows.** Before termapy starts, Git Bash turns an argument
that starts with `/` into a path under its install folder. So `/print`
arrives as `C:/Program Files/Git/print`. termapy puts the `/` back in the
words after `-e`, in a command and after a `=`. So `-e /print hi` works as
typed. Other shells pass the words unchanged.

A one-shot opens the config's port only when its command uses it: a device
line, or a command whose declaration says so (`/term.send`, `/term.raw`,
`/expect`). So `termapy my_device -e /port.list` lists the ports with the
board unplugged. And `termapy my_device -e AT+VER` fails with the port error.

Some commands need the port only for some of their arguments
(`/proto.crc.find`, `/proto.send`, `/cap.poll`, `$(X) <- ...`). termapy tries
such a command with the port, and runs it anyway when the port will not open.
`bin=` and `--dry-run` answer with the board unplugged. A call that needed the
port says so, with the reason the port would not open. A `--run` script always
connects first.

### Worked example

The general shape is `termapy <cfg> -e <command>`. For a device whose config
is `my_device`, a request for the firmware version might look like this:

```text
$ termapy my_device -e "AT+VER"
Firmware v1.4.2
$ echo $?
0
```

One line from the device, exit 0, no banner, no echo prefix, no ANSI: ready to
feed into `awk`, `grep` or `jq`.

If you do not have a config set up yet, use the bundled simulator. Put
`--demo` where the config name goes. It needs no hardware, and the rest of the
shape is identical:

```text
$ termapy --demo -e "AT+INFO"
Bassomatic v77 v1.0
Uptime: 0h 0m 0s
Free memory: 29135 bytes
```

### A port and text: sent raw

Name a port instead of a config, and give text that does not start with the
prefix. termapy then sends the text to the device and prints the reply:

```sh
termapy COM7 -e AT+VER             # with the port's saved settings
termapy COM7 9600 crlf -e AT+VER   # new settings, saved for next time
termapy COM7 --wait 0 -e reset     # send, and exit without reading
```

This path loads none of the command system, so it starts fast.

- The port opens with its scratch config, as `termapy COM7` does. termapy
  saves the settings after the port in that config.
- The text goes out as typed, with the config's line ending (`eol`), CR unless
  you saved another. termapy expands no `$(...)` in it.
- No on-connect command runs.
- Each line ending that the config's `eol_rx` finds prints as your system's
  newline. The bytes between the endings print as the device sent them, color
  codes included.
- A port that does not open prints `termapy: Cannot open COM7: <why>` on
  stderr, and the exit code is `1`. stdout holds only the reply.

Text that starts with the prefix runs as a command: `termapy COM7 -e
/port.info`. A config name or `--json` also takes the full path. There, the
config's transforms and variables apply.

### How long it waits: `--wait`

A one-shot that sends text to the device waits for the reply. The reply ends
when the device has been quiet for 500 ms, counted from the send. It never
waits longer than 60 seconds. To change the quiet, put `--wait` before `-e`:

```sh
termapy COM7 --wait 100ms -e AT+VER    # a fast device
termapy COM7 --wait 2s -e calibrate    # a device that thinks before it answers
termapy my_device --wait 0 -e reboot   # send, and exit without reading
```

`--wait` takes a duration, as `/delay` does (`500us`, `25ms`, `1.5s`). A bare
number other than `0` is refused, because it has no unit.

### Exit code contract

The exit code is `0` if termapy successfully dispatched the command, and `1`
if the dispatch itself failed. **Termapy's dispatch is what's checked, not
the device's response.** An unknown slash command exits 1, because termapy
can detect it locally:

```text
$ termapy --demo -e "/notacommand"
  Error: Unknown command: notacommand
$ echo $?
1
```

But a device-side error text (e.g. the simulator's
`"ERROR: Unknown command 'AT+NOPE'"`) still exits 0, because termapy sent the
command and got a reply. That holds with `--json` too, where the envelope says
`success: false`, with the reply as its `error`. To read device errors from
exit codes, you need a device profile that parses the response. Or you can
``grep -q`` the stdout yourself.

`--run` follows the same contract for the whole script:

- exit `0` when every line succeeded and the script ran to its end
- exit `1` when a line failed, the script was not found, or a stop, a script
  error or a Ctrl+C ended it early

A script runs past a failing line, so the exit code is how a CI step learns
that one did. A line of a nested script counts, and so does one a stop cut
short. `-e "/run <script>"` exits `1` in the same cases. `/run` ends with the
count (`Error: checks.run: 2 lines failed`). Or, when the script ended early
with no failed line, it ends with `Error: checks.run did not finish`. A Ctrl+C
before any command runs, while plugins, the config or the port load, exits
`130`, with `termapy: interrupted` on stderr.

A one-shot never does three things:

- It never starts a TUI. `-e` with no command is a usage error, exit `2`.
  `/app.tui` in a one-shot or a `--run` script answers
  `Not available in a one-shot.`
- It never waits on a reader that left. When the process reading stdout
  closes the pipe, as `| head` does, termapy stops quietly.
- It never prints a traceback for either.

**Quoting.** `-e` takes the rest of the command line, as `ssh host cmd args`
does. The words after it, joined with single spaces, are the command. So
quotes are optional, and `-e` goes last: every word after it belongs to the
command, a `--flag` included. Quote the command when its own spacing matters,
or when the shell would expand something in it:

```sh
termapy cfg -e start_system a=23 b=24     # the rest of the line is the command
termapy cfg -e "start_system a=23 b=24"   # the same command
termapy cfg -e "/print two  spaces"       # quoted: the shell would collapse the run
termapy cfg -e '/print $(X)'              # quoted: bash and PowerShell would expand $(X) first
```

**Suppressed chrome.** `--exec` suppresses these, so captured stdout holds
only the command's output:

- connect-time autorun (`on_connect_cmd`, the help banner)
- the "`Connected: ...`" banner
- the input-echo prefix (`> AT+VER`)
- the `termapy: Using <config>` line for a scratch or `--board` config that
  termapy reuses as it stands. A `Created` or `Updated` line still shows on
  stderr, because termapy wrote the file.

`--exec` runs without color when stdout is a pipe or a file, so ANSI escapes
never reach captured stdout. At a terminal it uses color, unless you pass
`--no-color` or set `NO_COLOR`. `-e` runs exactly one command. If your one-shot needs init steps,
write a `.run` file. Then use `--run`.

**Pair with `request_mode=true`** in the config to emit a JSON envelope
(`{cmd, success, error, value, data, output_lines, elapsed_s}`) instead of plain text.
Piped or captured, each envelope is one line, so a consumer can read stdout
line by line. At a terminal, termapy lays it out for a person, as
`json_fmt.indent` and `json_fmt.highlight` say (`/term.json_fmt`).

**Mutual exclusion.** `--exec` and `--run` cannot both be set. If you pass
both, termapy exits with an argparse error.

## Try without hardware: `TERMAPY_DEMO_FLEET`

To see what `--ports`, `--watch` or `--info` look like with no USB-serial
adapters plugged in, set `TERMAPY_DEMO_FLEET=1`. termapy then enumerates a
fixed three-port synthetic fleet instead of calling the OS:

- FTDI FT232R on COM3
- Silicon Labs CP2102 on COM4
- Microsoft USB Serial on COM7

It is a switch, not a boolean: any non-empty value turns it on.

```sh
TERMAPY_DEMO_FLEET=1 termapy --ports    # fake three-port table
TERMAPY_DEMO_FLEET=1 termapy --info=COM4  # fake CP2102 info dump
```

It is useful for docs, screenshots, trying the tool before you own hardware,
and cross-platform bug reports. It is a sibling to the `DEMO` port, which fakes
an *open* serial connection, and to `DEMO_FAIL`, which makes opens
deterministically fail.
