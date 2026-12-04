# Getting started

This guide covers connecting to your own serial device. If you haven't
tried the demo yet, start with [Installation](installation.md).

## Quick setup

![New Config dialog](img/doc_30_new_cfg.png)

On first run or when clicking **New** in the config picker, the Quick Setup
dialog lets you pick a port, baud rate, and config name in one step.
Click **Connect** to start immediately, or **Advanced** to open the full
JSON config editor with your choices pre-filled.

Tick **Add a desktop / menu launcher for this config** to also create a
double-clickable icon for this cfg.  See
[Desktop launcher](installation.md#desktop-launcher) for the full story
(including `/cfg.icon` from the REPL if you skipped the checkbox).

From the command line, `--new` does the same in one line and starts
connected:

```text
termapy --new my_device COM4 115200 8N1
```

It creates `termapy_cfg/my_device/my_device.cfg` in the current folder (or
your `--cfg-dir`), titled `my_device`. The settings are
[`/port.connect`](commands.md)'s: the port, which is required, then baud,
frame (`8N1` or `N81`), `cr|lf|crlf` and `echo|noecho`; anything left off
is 115200 8N1. A port that is plugged in is stored as the system names it,
so `com4` is saved as `COM4` and `ttyUSB0` as `/dev/ttyUSB0`. The baud rate must be a standard one, so a mistyped rate is
refused; add `custom=true` for one off the list, as the dialog's custom box
does (`termapy --new my_device COM4 250000 custom=true`). Naming a config that already exists, here or in the dialog,
asks before its `.cfg` is replaced; the scripts and data in its folder are
kept. Inside a session, `/cfg.new my_device COM4 115200 8N1` creates the
same config where `/cfg.list` looks, and `/cfg.load my_device` switches to
it. The dialog, the flag and the command make the same config: it connects
when it loads, and EOL, Echo and Color buttons sit beside the output, each
showing its setting. Only the place can differ: `--new` starts a
`termapy_cfg/` in the current folder when there is none, a project of its
own, while the dialog and `/cfg.new` write where `/cfg.list` looks.

## Quick open: just a port

Name a port instead of a config and termapy opens it, the way `screen` and
`miniterm` do:

```text
termapy COM3 9600 8N1            # a port, then /port.connect's settings
termapy COM3                     # the same port, with the settings it had last
termapy 58E6C5716A840000 115200  # a board by its USB serial number
termapy ttyUSB0                  # Linux and macOS: /dev/ttyUSB0 by its short name
termapy --vt100 COM5 115200      # a U-Boot or Linux console
```

The first open gives the port a config of its own, named for the port's
short name (`quick-COM3`, `quick-ttyUSB0`), beside your other configs: in
your project's `termapy_cfg/` when you launch inside one, else in your user
folder (`%APPDATA%\termapy` on Windows, `~/Library/Application
Support/termapy` on macOS, `~/.config/termapy` on Linux). So its log,
history and screenshots have a home, and the config picker lists it like any
other. The settings you type are saved there, so the next `termapy COM3`
opens with them, and a port you have opened before still opens while it is
unplugged, as any config whose port is missing does. Each port has its own
config, and the port is its name: pick another port in the title bar and
termapy opens that port's config, made on the spot if it is new, so
`termapy COM3` always opens COM3. A serial number follows the board whatever
COM number it gets. A bare `termapy` never opens a quick config; type the
port. When a port earns a name, rename its config (`/cfg.rename quick-COM3
pico`, or the picker's Rename): the log, history and settings come along, and
it is an ordinary config from then on. Like every new config it puts EOL, Echo and Color buttons beside the output, each
showing its setting; a click steps it
([Custom buttons](custom-buttons.md#showing-a-setting)). The one difference is the Proto button, which is
off: a session is a terminal, and the rest waits until asked for.

A device name is always the port: no config is named `COM3` (see
[Config](config.md)), so `termapy COM3` opens COM3. Settings follow a port
only, and flags may go anywhere on the line
(`termapy COM3 9600 --quiet 8N1`). A name that is neither a config nor a
port that is here fails, naming the closest of both. `--cfg-dir` or
`TERMAPY_CFG_DIR` puts quick configs in that folder instead; `--mcp` takes
a config only.

## Launching with a config

```text
termapy                          # auto-detect config
termapy my_device                # find termapy_cfg/my_device/my_device.cfg
termapy my_device.cfg            # load a specific config file
termapy termapy_cfg/my_device    # load config from a folder
termapy --cfg-dir /path/to/cfgs  # use a custom config directory
termapy --check my_device.cfg    # validate config (no UI)
termapy --cli my_device          # plain-text CLI mode
termapy --cli smoke_test.run     # run a .run script in CLI mode
termapy COM3 9600 8N1            # no config: a port (see Quick open)
```

**Config resolution.** Termapy finds your config automatically. Pass a bare
name like `my_device` and it looks in `termapy_cfg/my_device/my_device.cfg`.
Pass a folder and it looks for `<foldername>.cfg` inside. Pass a `.cfg` file
directly and it uses that.

**Script files.** Passing a `.run` or `.pro` file infers the config from
the file's location (walks up the directory tree to find a `.cfg` file).
In CLI mode, `.run` files are executed automatically. In TUI mode, the
config loads and you can run the script manually.

**--cfg-dir.** Override the config directory location. See
[Configuration](config.md) for the full config directory precedence chain.

**--check.** Validate a config file and print JSON results to stdout
without launching the UI. Checks baud rate, parity, data bits, stop bits,
flow control, encoding, and flags unknown keys. It reads the config as a
load would see it, so a config `--check` passes loads the same, but it never
modifies the file.

**No arguments.** Termapy looks for config files:

- If one config exists, it loads automatically.
- If multiple configs exist, a picker dialog appears.
- If no configs exist, the Quick Setup dialog appears.

## User interface modes

Termapy has three interface modes that you can switch between at any time:

**TUI mode** (default): a full-screen terminal UI built with Textual.
Includes a title bar, toolbar buttons, scrollable output, command input
with ghost-text suggestions, and modal dialogs for config, port selection,
scripts, and more.

**CLI mode:** a plain-text terminal with no UI framework. Reads from
stdin and writes to stdout. Useful for headless environments, SSH sessions,
piping output, or when you prefer a minimal interface. Start with
`termapy --cli` or set `"default_ui": "cli"` in your config.

**VT100 mode:** raw ANSI passthrough for devices that draw their own
screens (menus, cursor-addressed dashboards).  Start with `termapy --vt100`
or `/app.vt100` from a session; see [VT100 mode](vt100.md).

### CLI completion

CLI mode includes built-in completion powered by prompt\_toolkit:

- **Tab completion** -- press Tab to complete REPL commands, subcommands, and device commands
- **Auto-suggest** -- recent history appears as gray text as you type; press Right arrow to accept

![CLI completion](img/doc_31_cli_completion.png)

Toggle completion during a session with `/term.completion on|off`, or
disable it in your config:

```json
"cli_completion": false
```

When output is piped to a file, completion is automatically disabled
to keep the output clean.

### Switching modes

Use `/app.tui`, `/app.cli` and `/app.vt100` to switch modes during a session.
The other interface starts on the same config, loaded fresh from its file as
`/cfg.load` loads one: it asks first if a setting is unsaved, variables and
device state start empty, and the port closes, to open again if the config
connects at start, so a board that resets on DTR resets.

You can also set the default mode in your config:

```json
"default_ui": "tui"
```

Set to `"cli"` or `"vt100"` to always start in that mode without the flag.

## Folder layout

All data for each config (logs, screenshots, scripts, command history,
plugins) is stored alongside its JSON file in a subfolder:

```text
termapy_cfg/
├── iot_device/
│   ├── iot_device.cfg         # config file
│   ├── iot_device.log         # session log
│   ├── iot_device.history     # command history
│   ├── sym/                   # symbol tables (/sym.import)
│   ├── dev/                   # the board's parts (/dev.import, /dev.use)
│   ├── lib/                   # this config's part library (see Symbols)
│   ├── ss/                    # screenshots
│   ├── run/                   # script files
│   ├── proto/                 # protocol test scripts (.pro)
│   ├── cap/                   # data capture output files
│   ├── prof/                  # script profiling CSVs (/run.profile)
│   ├── viz/                   # per-config packet visualizers
│   └── plugin/                # per-config plugins
├── plugin/                    # global plugins (all configs)
├── dev/                       # parts loaded by every config
├── lib/                       # shared part library (all configs)
└── log/                       # diagnostic log, one file per run
```

The diagnostic log is termapy's record of itself, not of your session:
when each run started and in which mode (TUI, CLI, vt100, MCP), config
loads and the plugins they loaded, ports opening and closing, script
and test runs, and the full traceback of anything that went wrong. An
error message that ends `(traceback in <path>)` names the file. The
newest 100 files are kept. `/log.diag` opens this run's file,
`/log.diag.dump` prints it, and `/log.diag.list` lists them all.

Only the `.cfg`, log and history are there to begin with. Each data
folder appears the first time something is written into it, or when you
open it from termapy (`/ss.explore`, `/cap.explore`, ...) to drop a file
in, and a folder you empty is removed at the next load. `termapy --demo`
is the exception: it ships `run/`, `proto/`, `plugin/` and `sym/` with
content.

## Title bar

The title bar buttons (left to right):

- **Help** opens this help guide.
- **Cfg** opens the config picker (Load / Edit / Explorer / New / Rename / Delete / Cancel; the Explorer button reads Finder on macOS and Files on Linux), listed newest first with size, age, port, baud, and title.
- **Run** opens the script picker (Run / Edit / New / Rename / Delete / Cancel) with each script's title.
- **Proto** opens the protocol test picker (Run / Debug / Edit / New / Rename / Delete / Cancel) with each script's `name` as its title.
  In the Run and Proto pickers the highlighted file's full path shows at
  the top right; click it to show the file in Explorer (Finder on macOS,
  the folder on Linux). The Cfg picker's path there opens the config folder.
- **Update** appears only when a newer termapy is available on PyPI.
- **Title** shows the config name (or custom title). Click to edit the config.
- **Port** shows the port name and baud rate. Click to pick a different serial port.
- **Status** shows connection status: green **Connected** or red **Disconnected**. Click to toggle the connection.
- **X** closes the connection and quits — top-left on macOS/Linux, top-right on Windows.

Cfg, Run, and Proto can be hidden per config via `cfg_enabled`,
`run_enabled`, and `proto_enabled`.  Each title-bar button has a
function-key shortcut (**F1**–**F4**) and a `Ctrl+Shift+1`–**5**
alias that survives VS Code's terminal capture.  See
[Toolbar and shortcuts](toolbar.md) for the full list.

The title bar color can be set per config with `border_color` to visually distinguish multiple sessions. A title-bar button whose color would blend into it, such as the red Disconnected on a red bar, is drawn a shade darker or lighter, so the connection state still reads.

## Terminal output

The main area displays serial data with full ANSI color support. Incoming escape sequences are rendered as colored text, and clear-screen sequences are handled automatically.

The scrollback buffer holds up to `max_lines` lines (default 10,000).

**Clickable paths.** File paths shown in the output (config files, log files,
screenshots, captures) are clickable in terminals that support hyperlinks
(Windows Terminal, iTerm2, VS Code terminal, most modern terminals). Click a
path to open it in your default application.

**Clickable lists and help.** In the TUI, underlined names are links. In
`/cfg.list`, `/run.list` and `/proto.list`, click a config to load it or a
script or test to run it; a script's or test's `edit` cell opens it in the
editor. In help, click any command name -- in `/help`,
SUBCOMMANDS, SEE ALSO or a `/help <term>` list -- to open its help page, so
you can browse the commands without remembering them. On a command's own
page, click its name to put it in the input line (Enter runs it), or a
picker on the bare line (`/help run`'s "Run picker") to open it, as its
button does. `/help cfg`, `/help run`, `/help proto`, `/help ss`,
`/help cap` and `/help log` end with what is in their folder, ready to
click: a config loads, a script runs, a screenshot or log opens. A click runs exactly what you would type, so the command shows
in the output and lands in your history (Up repeats it). Rest the mouse on
a link to see what a click does first: the command it runs, or the one it
puts in the input line.

## Command input

![The command groups](img/doc_02_help.svg)

The bottom bar contains a text input for sending commands to the serial device.

- Type a command and press **Enter** to send it over serial.
- **Up/Down** arrows cycle through previous commands: the last 200 different lines you typed or pasted, kept per config and shared with the CLI. What termapy runs for you, such as the on-connect commands and scripts, is not recorded.
- **Escape** clears the input and exits history browsing.
- As you type, ghost-text suggestions appear from REPL commands and device history; press **Right** to accept.
  After a command that takes a file (`/run w`, `/proto.run m`, `/cap.dump t`), the suggestion is the newest matching file in that command's folder.
- Prefix a command with `/` to run a local REPL command instead of sending it to the device.

Type `/help` to see all available REPL commands. Several ways to find
things, man-inspired:

- `/help`                  -- the landscape: the terminal commands in full, every
  other group folded to one row you can click.  Nothing is disabled by
  folding; `/help.group <name>` expands one, `/help.group` lists them all.
- `/help <cmd>`            -- exact match -> what is about that command: NAME,
  CURRENT STATE, SYNOPSIS, DESCRIPTION, FLAGS, CONFIG, SUBCOMMANDS.  CURRENT STATE
  is what a status or setting command answers right now, read fresh for the page,
  so `/help term.eol` shows the line ending in use.  STATUS appears when a command
  is not yet stable, AVAILABLE when a frontend cannot run it, and REQUIRED
  CAPABILITIES when the session can't meet a requirement right now (e.g.
  `serial_connected` with no port open, marked `(missing)`).
- `/help <cmd> --verbose`  -- the whole page: every section above plus SEE ALSO, with
  the environment you are in marked `(current)`.  In the TUI, hovering the
  command's name shows its status and where it runs, and hovering a word in the
  synopsis or a config key shows what it means.
- `/help <term>`           -- no exact match? You get a candidate list (substring
  match on name + short help). Pick one and rerun `/help` on its full name.
- `/search <word>`         -- deep search across everything (name, help, args,
  flags, long help). Supports multi-term AND (`/search port baud`), negative
  exclusion (`/search baud -break`), and regex (`/search ^proto\.`).
- `/search --dev <word>`   -- also searches handler docstrings.
- `/help.dev <cmd>`        -- developer view: shows the handler's Python docstring.

For OS / terminal quirks -- VS Code integrated-terminal key capture
and text-selection behavior, macOS Option-as-Meta, KVM cross-platform
keyboard gotchas, Windows vs. Linux vs. macOS support notes -- see
[Environment and compatibility](environment.md).

---
