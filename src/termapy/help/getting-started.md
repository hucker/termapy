# Getting started

This guide shows how to connect termapy to your own serial device. If you have
not tried the demo yet, start with [Installation](installation.md).

## Quick setup

![New Config dialog](img/doc_30_new_cfg.png)

The Quick Setup dialog opens on the first run, and when you click **New** in the
config picker. In it, pick a port, a baud rate and a config name in one step.

- To start immediately, click **Create Config and Connect**. termapy makes a
  folder for the config, saves the config file in it, and opens the port.
- To open the full JSON config editor with your choices filled in, click
  **Advanced**.

To also make a launcher for this config, tick **Add a desktop / menu launcher
for this config**. A double-click on its icon opens the config. For the full story, see
[Desktop launcher](installation.md#desktop-launcher). It also covers
`/cfg.icon`, which makes the launcher from the REPL if you skipped the checkbox.

On the command line, `--new` does the same in one line, and the session starts
connected:

```text
termapy --new my_device COM4 115200 8N1
```

- It writes `termapy_cfg/my_device/my_device.cfg` in the current folder, or in
  your `--cfg-dir`. If that folder has no `termapy_cfg/`, it makes one.
- The port is required. After it come the settings of
  [`/port.connect`](commands.md): baud, frame (`8N1` or `N81`), `cr|lf|crlf`
  and `echo|noecho`. Anything you leave off is 115200 8N1.
- termapy refuses a baud rate that is not on the standard list, unless you add
  `custom=true`: `termapy --new my_device COM4 250000 custom=true`. The custom
  box in the dialog does the same.
- If the config already exists, termapy replaces it only after you say yes. It
  replaces only the `.cfg`: the scripts and data in its folder stay.

In a session, `/cfg.new my_device COM4 115200 8N1` makes the same config, in the
folder where `/cfg.list` looks. `/cfg.load my_device` switches to it. The
dialog, `--new` and `/cfg.new` all make a config that connects when it loads.

## Scratch configs: just a port

If you name a port instead of a config, termapy opens the port, as `screen` and
`miniterm` do:

```text
termapy COM3 9600 8N1            # a port, then /port.connect's settings
termapy COM3                     # the same port, with the settings it had last
termapy 58E6C5716A840000 115200  # a board by its USB serial number
termapy ttyUSB0                  # Linux and macOS: /dev/ttyUSB0 by its short name
termapy --vt100 COM5 115200      # a U-Boot or Linux console
termapy COM3 -e AT+VER           # send one line, print the reply, exit
```

- The first open makes a scratch config for the port, named for its short
  name (`scratch-COM3`, `scratch-ttyUSB0`). The config goes in the folder where
  your other configs are ([Config directory](config.md#config-directory)). So
  its log, history and screenshots have a home, and the config picker lists it.
  Its title is `Scratch Config for COM3`.
- A scratch config is a working copy. When you no longer need it, delete it
  with `/cfg.delete scratch-COM3`.
- termapy saves the settings you type in that config, so the next
  `termapy COM3` opens with them. The config also opens when the board is
  unplugged, as any config with a missing port does.
- Each port has its own config. If you pick another port in the title bar,
  termapy opens the config of that port. If the port is new, termapy makes its
  config then. A serial number follows the board, whatever COM number the board
  gets.
- With no config loaded, the same thing happens when you pick a port in the
  title bar, or name it in `/port.connect COM3 9600`. termapy opens the config
  of the port and saves the settings you typed in it. A name that no port
  answers to makes no config.
- When a port earns a name, rename its config with
  `/cfg.rename scratch-COM3 pico` or the Rename button of the picker. The log,
  history and settings move with it, and the title takes the new name.
- To name the config when you save it, run `/cfg.save pico`. Or type the name
  in the name field when termapy asks about unsaved settings.
- Its Proto button is off: a scratch session is a terminal.
- With `-e` and text, termapy sends the text to the device, prints the reply
  and exits. It loads none of the command system, so it starts fast (see
  [A port and text](cli.md#a-port-and-text-sent-raw)).
- Before 2026-12-17, termapy named these configs `quick-COM3`. termapy renames
  such a config `scratch-COM3` once, with its settings, log and history. If
  the rename fails, termapy says so and tries again at the next start.

A device name always means the port, because no config is named `COM3`
([Config](config.md#creating-a-new-config)). A bare `termapy` never opens a
scratch config. On the command line, the settings come after the port, and flags
can go anywhere (`termapy COM3 9600 --quiet 8N1`). If a name is not a config
and not a port that is here, termapy fails. It names the closest matches from
the configs and the ports together. `--mcp` takes only a config.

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
termapy COM3 9600 8N1            # no config: a port (see Scratch configs)
```

**Config resolution.** termapy finds your config automatically:

- For a bare name like `my_device`, it looks in
  `termapy_cfg/my_device/my_device.cfg`.
- For a folder, it looks for `<foldername>.cfg` in that folder.
- For a `.cfg` file, it uses that file.

**Script files.** If you pass a `.run` or `.pro` file, termapy finds the config
from the location of the file. It walks up the folder tree to find a `.cfg`
file. In CLI mode, termapy runs a `.run` file automatically. In TUI mode, the
config loads, and you can run the script yourself.

**--cfg-dir.** This flag overrides where the config directory is. For the full
order of precedence, see [Configuration](config.md).

**--check.** This flag validates a config file and prints JSON results to
stdout. It does not start the UI. It checks the baud rate, parity, data bits,
stop bits, flow control and encoding, and it flags unknown keys. It reads the
config as a load would, so a config that passes `--check` loads the same way.
It never changes the file.

**No arguments.** termapy looks for config files:

- If one config exists, it loads automatically.
- If multiple configs exist, a picker dialog appears.
- If no configs exist, the Quick Setup dialog appears.

## User interface modes

termapy has three interface modes. You can switch between them at any time:

**TUI mode** (default): a full-screen terminal UI built with Textual. It has:

- a title bar and toolbar buttons
- scrollable output
- command input with ghost-text suggestions
- modal dialogs for config, port selection, scripts and more

**CLI mode:** a plain-text terminal with no UI framework. It reads from stdin
and writes to stdout. Use it for a headless environment, an SSH session or
piped output, or if you prefer a minimal interface. To start it, run
`termapy --cli`, or set `"default_ui": "cli"` in your config. To leave it,
type `/exit` or `/quit`, press Ctrl+C, or end the input. These work only in the
TUI:

- screenshots (`/ss.svg`, `/ss.png`, `/ss.txt`): in the CLI they fail with a
  clear error, because they need the TUI's screen (`screen_capture`)
- scrollback search (`/grep`, `/find`): the CLI keeps no scrollback
- the built-in config editor: in the CLI, `/edit.cfg` opens your system editor
- the mouse, modal dialogs and custom buttons

**VT100 mode:** raw ANSI passthrough for devices that draw their own screens,
such as menus and cursor-addressed dashboards. To start it, run
`termapy --vt100`, or run `/app.vt100` in a session. See
[VT100 mode](vt100.md).

### CLI completion

CLI mode includes built-in completion powered by prompt\_toolkit:

- **Tab completion**: press Tab to complete REPL commands, subcommands and
  device commands.
- **Auto-suggest**: recent history shows as gray text while you type. To accept
  it, press the Right arrow.

![CLI completion](img/doc_31_cli_completion.png)

To turn completion on or off during a session, run `/term.completion on|off`.
To turn it off in your config, set:

```json
"cli_completion": false
```

When you pipe the output to a file, termapy turns completion off automatically,
so the output stays clean.

### Switching modes

To switch modes during a session, run `/app.tui`, `/app.cli` or `/app.vt100`.
The other interface starts on the same config. It loads the config fresh from
its file, as `/cfg.load` does:

- If a setting is unsaved, it asks first.
- Variables and device state start empty.
- The port closes. It opens again if the config connects at start, so a board
  that resets on DTR resets.

Or set the default mode in your config:

```json
"default_ui": "tui"
```

To always start in that mode without the flag, set it to `"cli"` or `"vt100"`.

## Folder layout

Each config has a subfolder. The subfolder holds the JSON file of the config
and all its data: logs, screenshots, scripts, command history and plugins.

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
│   ├── firmware/              # device code for this board (/firmware.copy)
│   └── plugin/                # per-config plugins
├── plugin/                    # global plugins (all configs)
├── dev/                       # parts loaded by every config
├── lib/                       # shared part library (all configs)
└── log/                       # diagnostic log, one file per run
```

The diagnostic log is termapy's record of itself, not of your session. It
records:

- when each run started, and in which mode (TUI, CLI, vt100, MCP)
- config loads, and the plugins they loaded
- ports that open and close
- script and test runs
- the full traceback of anything that went wrong

An error message that ends `(traceback in <path>)` names the file. termapy
keeps the newest 100 files. `/log.diag` opens the file of this run,
`/log.diag.dump` prints it, and `/log.diag.list` lists them all.

At first, the folder holds only the `.cfg`, the log and the history. A data
folder appears the first time something is written into it. It also appears when you
open it from termapy to drop a file in (`/ss.explore`, `/cap.explore`, ...).
termapy removes a folder you empty at the next load. `termapy --demo` is the
exception: it ships `run/`, `proto/`, `plugin/`, `sym/` and `dev/` with
content.

## Title bar

The title bar holds:

- the Help, Cfg, Run and Proto pickers
- the config name
- the port
- the connection status

[Toolbar and shortcuts](toolbar.md#title-bar-buttons) describes each button and
its shortcut. `border_color` sets the color of the title bar
([Configuration](config.md)).

## Terminal output

The main area shows serial data with full ANSI color support. termapy shows
incoming escape sequences as colored text, and handles clear-screen sequences
automatically.

The scrollback buffer holds up to `max_lines` lines (default 10,000).

**Clickable paths.** In the TUI, a reply that names a file links it. Examples
are the startup `Symbols:` and `Device:` lines, a saved screenshot, a capture,
a recorded script and the session log. A click shows the file: it opens in the
folder's editor or viewer, or prints where there is no desktop. A click on a
path never runs a script or loads a table; the lists below do that. A path in
the config root starts at the root's name, as in
`termapy_cfg\demo\dev\console.device.json`. Its tooltip shows the full path,
and the CLI and the session log print it in full.

**Clickable lists and help.** In the TUI, underlined names are links:

- In `/cfg.list`, `/run.list` and `/proto.list`, click a config to load it.
  Click a script or test to run it. The `edit` cell of a script or test opens
  it in the editor.
- In help, click any command name to open its help page. This works in
  `/help`, in SUBCOMMANDS and SEE ALSO, and in a `/help <term>` list. So you
  can browse the commands without remembering them.
- On the page of a command, click its name to put it in the input line. Enter
  runs it.
- On that page, click a picker on the bare line to open it, as its button does.
  An example is the "Run picker" on `/help run`.
- `/help cfg`, `/help run`, `/help proto`, `/help ss`, `/help cap` and
  `/help log` end with what is in their folder, ready to click. A config loads,
  a script runs, and a screenshot or log opens.

A click runs exactly what you would type. So the command shows in the output
and goes into your history, where Up repeats it. To see what a click does
first, rest the mouse on the link. termapy shows the command it runs, or the
one it puts in the input line.

## Command input

![The command groups](img/doc_02_help.svg)

The bottom bar holds a text input that sends commands to the serial device.

- Type a command. Then press **Enter** to send it over serial.
- The **Up/Down** arrows cycle through previous commands. The history holds the
  last 200 different lines you typed or pasted. termapy keeps it per config and
  shares it with the CLI. termapy does not record what it runs for you, such as
  the on-connect commands and scripts.
- **Escape** clears the input and exits history browsing.
- As you type, ghost-text suggestions appear from REPL commands and device
  history. To accept one, press **Right**. After a command that takes a file,
  the suggestion is the newest matching file in the folder of that command
  (`/run w`, `/proto.run m`, `/cap.dump t`).
- To run a local REPL command instead of sending it to the device, start it
  with `/`.

To see all available REPL commands, type `/help`. There are several ways to
find things, inspired by man pages:

- `/help`: the landscape. It shows the terminal commands in full, and folds
  every other group to one row you can click. Folding disables nothing.
  `/help.group <name>` expands one group, and `/help.group` lists them all.
- `/help <cmd>`: on an exact match, the sections about that command: NAME,
  CURRENT STATE, SYNOPSIS, DESCRIPTION, FLAGS, CONFIG and SUBCOMMANDS. CURRENT
  STATE is what a status or setting command answers now. termapy reads it fresh
  for the page, so `/help term.eol` shows the line ending in use. Three more
  sections appear only when they apply:
  - STATUS, when a command is not yet stable.
  - AVAILABLE, when a frontend cannot run the command.
  - REQUIRED CAPABILITIES, when the session cannot meet a requirement now. An
    example is `serial_connected` with no port open, marked `(missing)`.
- `/help <cmd> --verbose`: the whole page. It has every section above, plus SEE
  ALSO, and it marks the environment you are in `(current)`. In the TUI, hover
  over the name of the command to see its status and where it runs. Hover over
  a word in the synopsis, or over a config key, to see what it means.
- `/help <term>`: with no exact match, a list of candidates. A candidate
  matches as a substring of its name and short help. Pick one. Then run `/help`
  again with its full name.
- `/search <word>`: a deep search across everything: name, help, args, flags
  and long help. It supports:
  - several terms that must all match (`/search port baud`)
  - exclusion with a minus sign (`/search baud -break`)
  - regular expressions (`/search ^proto\.`)
- `/search --dev <word>`: also searches the handler docstrings.
- `/help.dev <cmd>`: the developer view. It shows the Python docstring of the
  handler.

For OS and terminal quirks, see
[Environment and compatibility](environment.md). It covers:

- VS Code integrated-terminal key capture and text-selection behavior
- macOS Option-as-Meta
- KVM cross-platform keyboard gotchas
- Windows vs. Linux vs. macOS support notes

---
