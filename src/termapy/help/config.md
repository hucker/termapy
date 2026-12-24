# Configuration

![Config info display](img/doc_10_config_info.svg)

## Config directory

Termapy looks for configs in the first directory that matches:

| Priority | Source | Behavior |
| --- | --- | --- |
| 1 | `--cfg-dir <path>` | CLI flag -- must exist |
| 2 | `TERMAPY_CFG_DIR` env var | Must exist |
| 3 | `./termapy_cfg` in current directory | Used if present, never auto-created |
| 4 | OS default | Created when the first config is saved there |

The OS default location is `%APPDATA%\termapy` on Windows,
`~/Library/Application Support/termapy` on macOS, and
`~/.config/termapy` on Linux (respects `XDG_CONFIG_HOME`).

## Creating a new config

When you create a new config (first run, or **Cfg → New**), termapy shows
a quick-setup dialog. In it, you pick a name, a serial port and a baud rate.
To save the config and connect, click **Create Config and Connect**. For
fine-grained control, click **Advanced** to open the full JSON editor.

A config's name is also the name of its folder and its file, and a config
travels in git. So, on every OS, termapy refuses a name that any OS it
supports cannot hold:

- Windows' device names, in any case and with any extension:

  - `CON`, `NUL`, `AUX`, `PRN`, `CONIN$` and `CONOUT$`
  - `COM0` to `COM9` and `LPT0` to `LPT9`
  - `COM¹` to `COM³` and `LPT¹` to `LPT³`, with superscript digits

- the characters `< > : " | ? *`
- a name ending in a dot

termapy also refuses such a name for a rename, and for a file renamed in a
data folder. It refuses one too for every file it makes from a name you
type:

- a capture or a `>` redirect
- `/cap.poll`
- `/profile.save`
- the session log
- `/run.record`
- the script and protocol editors' Save

On Windows, such a file would be the device: `> nul` would answer with a
path and keep nothing. A device name is no config on any OS. termapy neither
lists nor opens one, so `termapy COM7` is always the port. A config made
before with one of the characters still opens.

On every OS, termapy reads a name you type to open a config in any case.
`/cfg.load demo` and `termapy DEMO` both open `demo/DEMO.cfg`. The session
keeps the name as the disk spells it, so `/cfg.list` marks it.

![New config quick-setup dialog](img/doc_30_new_cfg.png)

## JSON config file

termapy stores each configuration as a JSON file at
`<config_dir>/<name>/<name>.cfg`. On first run, `termapy` creates a default
config for you. To edit it in the app, click the center title bar button or
use `/cfg`.

termapy keeps the keys in one order, grouped by what they set:

- identity
- port
- connecting
- line text
- display
- device replies
- device profile
- files
- protocol tests
- startup and frontends
- buttons

termapy writes every config in that order, the editor's Save included. So a
key you add anywhere moves to its group.

**Finding a key.** To open a find bar under the text, click the editor's
**Find** button or press **Ctrl+F**. In VS Code, press **Alt+F**, because
VS Code's terminal keeps Ctrl+F for its own find. The bar matches any text,
keys or values, as typed. The match is literal and case-insensitive, so
`$(CFG)` finds the prompt template. Enter or Down selects the next match, and
Up the previous one. The selection wraps at either end. The help panel
follows the selection, so finding a key shows its help. Escape closes the
bar and leaves the cursor on the match.

**Who uses a key.** Three places show it:

- `/help <key>` (`/help baud_rate`, `/help serial.port`) shows what a key
  means and its current value. It also shows the config file the key lives
  in, how it is spelled there, and the commands that use it, each with how.
- A command's own `/help` page lists the keys it depends on, in a CONFIG
  section.
- The editor's help line names the commands that use the key under the
  cursor.

Every command the help line names is bold. Rest the mouse on one to see its
help in brief and how it uses the key. `/help <command>` shows the rest. A
key whose value is a list or an object (`custom_buttons`, `serial`) shows
its kind and size on the Value line: `JSON list, 4 items`. This is because
the line under the cursor holds only the opening bracket.

A change by `/cfg <key> <value>` or a `/term.*` setter lasts for the
session. `/cfg.save` writes it to the file, in every frontend, as the
editor's Save does in the TUI.

**Lists and sections from the REPL.** For a list key, `/cfg` reads the rest
of the line as JSON, and sets the whole list for the session:
`/cfg custom_buttons [{"enabled": true, "name": "Info", "command": "/cfg.info", "tooltip": "Project info"}]`.
It answers with the list as one line of JSON. `$(X) <- /cfg custom_buttons`
captures that text, and `/cfg custom_buttons $(X)` takes it back. termapy
refuses text that is not JSON, or JSON that is not a list of objects, and the
list stays as it was. `/cfg` sets a section (`serial`, `json_fmt`,
`ndjson_field_routing`) one key at a time (`/cfg json_fmt.indent 4`), so each
key keeps its own check.

**When a change takes effect.** Each key says when a change to it first
shows. Its `/help <key>` page says so, and so do the editor's help panel and
the Takes effect column of the field reference below. There are four values:

- **now**
- **at the next connect**, for a key read when the port opens (the port
  settings, the on-connect commands)
- **at the next load**, for a key read while a config loads, as a start does
  (`auto_connect`)
- **at the next start**, for a key read once, when termapy starts
  (`default_ui`, `max_lines`)

In the TUI, when `/cfg` changes a port setting, it reconnects a connected
port at once. The editor's Save is a load that keeps a connected port. So
after a Save, only a start key still waits.

**Unsaved session settings.** A setting button ends in `*` (`Echo on*`) when
the session changed its value from the file's. Exiting, loading a config and
the editor's Save (a load) each end the session's changes. So in the TUI,
when the session holds any, termapy lists them before each of these actions:

- Exit (the button, Ctrl+Q, `/exit`)
- a config load (the picker, `/cfg.load`, the New Config wizard)
- opening the editor

The list shows the file's value beside the session's. termapy then asks:

- **Save and Exit** (or Load, or Edit) writes just those keys into the file.
  A `$(env.NAME)` template in any other key stays as written.
- **Exit Without Saving** goes on and drops them.
- **Cancel** keeps the session.

The CLI asks the same at its prompt, as a yes or no. It asks for `/exit`,
`/quit`, Ctrl+D, Ctrl+C, `/app.tui` and a config load. `-y` or `--no`
answers it. Without a flag, someone at its terminal answers. With neither a
flag nor a person, and at the end of piped input, the CLI leaves without
asking. termapy never asks a script, nor MCP. So a script that changes a
setting and loads a config runs unattended. What you asked for at launch
(`--no-color`, `--quiet`) never counts as a change.

**One check.** termapy judges a value the same way wherever it comes from:

- A load warns about a bad value.
- The editor shows it red, and its Save refuses it.
- `/cfg` refuses it (`Invalid max_lines: 0 (must be a positive integer)`).

`termapy_cfg_ver` is termapy's to write, so `/cfg` refuses that too. termapy
flags a non-standard baud rate everywhere, but allows it, since some hardware
needs one.

**Notes and versions.** A key that starts with `_` is yours, a note such as
`"_comment": "bench rig, slow baud"`. termapy never warns about it, and every
save keeps it. termapy refuses to load a config that a newer termapy wrote.
The refusal names the command that upgrades this termapy. The file stays as
written, so an older termapy never drops what it does not know.

**What makes a file a config.** A config is a `.cfg` file holding a JSON
object with an integer `termapy_cfg_ver`. When you name anything else as a
config, termapy refuses it before it changes anything. The refusal gives the
reason (`Not a termapy config: package.json (a config is a .cfg file)`). So
termapy never rewrites a JSON file named by mistake. A load renames a
`config_version` key to `termapy_cfg_ver`.

Here is an example config for a device called `iot_device`:

<!-- validate-config-keys -->
```json
{
    "termapy_cfg_ver": 44,
    "title": "IoT Device",
    "border_color": "blue",
    "serial": {
        "port": "COM4",
        "baud_rate": 115200,
        "custom_baud": false,
        "byte_size": 8,
        "parity": "N",
        "stop_bits": 1,
        "flow_control": "none"
    },
    "auto_connect": true,
    "auto_reconnect": true,
    "on_connect_cmd": "/run startup",
    "tui_on_connect_cmd": "",
    "cli_on_connect_cmd": "",
    "mcp_on_connect_cmd": "",
    "reset_soft": "",
    "reset_hard": "",
    "encoding": "utf-8",
    "eol": "\r",
    "tx_char_delay_ms": 0,
    "tx_line_delay_ms": 0,
    "tx_chunking": true,
    "eol_rx": "auto",
    "eol_markers": false,
    "send_bare_enter": false,
    "cmd_delay_ms": 0,
    "multiline_paste": true,
    "multiline_paste_delay_ms": 10,
    "control_keys": true,
    "echo": false,
    "echo_fmt": "[purple]$(CFG)> {cmd}[/]",
    "timestamps": false,
    "line_no": false,
    "hex": false,
    "color": true,
    "output_level": "normal",
    "max_lines": 10000,
    "max_grep_lines": 100,
    "protocol": "text",
    "ndjson_field_routing": {
        "response_id": "id",
        "error_field": "error",
        "event_field": "event"
    },
    "request_mode": false,
    "request_err_pattern": "(?i)^(ERROR|ERR|FAULT)\\b",
    "strip_device_echo": false,
    "json_fmt": {
        "highlight": true,
        "indent": 2
    },
    "profile_path": "",
    "validate_typed_args": false,
    "default_response_timeout_ms": 1000,
    "log_file": "",
    "file_xfer_root": "",
    "proto_frame_gap_ms": 50,
    "proto_results_template": "{name}_results.json",
    "default_ui": "tui",
    "quiet_start": true,
    "vt100_hint": true,
    "vscode_file_types": [
        "*.py",
        "*.md",
        "*.json",
        "*.txt",
        "*.log",
        "*.csv",
        "*.toml",
        "*.pro"
    ],
    "cmd_prefix": "/",
    "cli_prompt": "$(CFG)> ",
    "cli_completion": true,
    "cfg_enabled": true,
    "run_enabled": true,
    "proto_enabled": true,
    "record_enabled": true,
    "config_read_only": false,
    "custom_buttons_side": "bottom",
    "custom_buttons": [
        {
            "enabled": true,
            "name": "Reset",
            "command": "ATZ",
            "tooltip": "Reset device"
        },
        {
            "enabled": true,
            "name": "Init",
            "command": "/run init",
            "tooltip": "Reset and set baud (run/init.run)"
        }
    ]
}
```

This file would be saved at `termapy_cfg/iot_device/iot_device.cfg`.

A boolean key can hold a `$(env.NAME)` template too, as in
`"echo": "$(env.ECHO|false)"`. termapy reads the expanded text with the
boolean vocabulary (`on/off/true/false/yes/no/1/0/y/n/t/f`). With a value
outside it, termapy refuses the load and names the key. When a variable does
not resolve and has no fallback, the key falls back to the default with a
warning. termapy never reads a bare JSON string in a boolean key as a token.
It reports one as a type warning.

A key that holds a time ends with its unit, as `cmd_delay_ms` does. It holds a
number in that unit (`"cmd_delay_ms": 50`), or text with its own unit
(`"default_response_timeout_ms": "2s"`). The units are `us`, `ms`, `s`, `m`,
`h`, `d` and `w`. Text with no unit, such as `"50"`, gets a load warning, and
the key then works at its default. `/cfg cmd_delay_ms 1.5m` keeps the text as
typed, and `/cfg cmd_delay_ms 50` keeps the number.

## Config field reference

<!-- config-reference:start (Field, Default and Takes effect columns and alignment are synced from CFG_KEYS by scripts/update_doc_configs.py; edit only the Description column) -->
| Field                         | Default                       | Takes effect        | Description |
| ----------------------------- | ----------------------------- | ------------------- | --- |
| `title`                       | `""`                          | now                 | Title bar text (defaults to config filename) |
| `border_color`                | `""`                          | now                 | Title bar and output border color (CSS name or hex like `#ff6600`; empty is blue). A title-bar button that would blend into it is drawn a shade apart, and a name the TUI cannot draw is a config warning |
| `serial.port`                 | `""`                          | at the next connect | Port spec. Accepts a literal device (`"COM4"`, `"/dev/ttyUSB0"` or its short name `"ttyUSB0"`), a USB serial number (`"A1B2C3D4"`), a `\|`-separated fallback chain (`"A1B2C3D4\|COM3"`), a reserved name (`"DEMO"`), or a pyserial URL (`"rfc2217://host:2217"`). See [ports.md](ports.md) for the grammar. Auto-detected when only one port is connected. |
| `serial.baud_rate`            | `115200`                      | now                 | Serial baud rate, one of the standard rates so a mistyped one is refused: 110, 300, 600, 1200, 2400, 4800, 9600, 14400, 19200, 28800, 38400, 57600, 115200, 230400, 460800, 921600. Any other rate from 300 up needs `custom_baud` |
| `serial.custom_baud`          | `false`                       | now                 | Allow a baud rate off the standard list (>= 300); modern drivers take arbitrary rates. A command that sets a rate asks for one with `custom=true`, which sets this for the session |
| `serial.byte_size`            | `8`                           | now                 | Data bits per byte (5, 6, 7, or 8) |
| `serial.parity`               | `N`                           | now                 | Parity: None, Even, Odd, Mark, or Space |
| `serial.stop_bits`            | `1`                           | now                 | Stop bits (1, 1.5, or 2) |
| `serial.flow_control`         | `none`                        | now                 | `none`, `rtscts`, `xonxoff`, or `manual` (shows DTR/RTS/Break buttons) |
| `auto_connect`                | `false`                       | at the next load    | Connect automatically when the app starts |
| `auto_reconnect`              | `false`                       | now                 | Retry connection every 2.5s if the port drops or fails to open |
| `on_connect_cmd`              | `""`                          | at the next connect | One command to run after connecting and after `/port.reset.*` (all frontends); for several, `/run <name>` and a `.run` file |
| `tui_on_connect_cmd`          | `""`                          | at the next connect | Extra command to run after connecting in TUI mode (after `on_connect_cmd`) |
| `cli_on_connect_cmd`          | `""`                          | at the next connect | Extra command to run after connecting in CLI mode (after `on_connect_cmd`) |
| `mcp_on_connect_cmd`          | `""`                          | at the next connect | Extra command to run after connecting in MCP mode. Common: `echo off` / `color off` to silence device at the source (MCP already strips ANSI; `/term.color on` re-enables) |
| `reset_soft`                  | `""`                          | now                 | One command that restarts the device's program, run by `/port.reset.soft`. Without the `/` prefix it is sent to the device, such as `reset soft`. See [Ports](ports.md#resetting-the-device) |
| `reset_hard`                  | `""`                          | now                 | One command that restarts the device's chip, run by `/port.reset.hard`: a device command, a line command such as `/port.rts on ~200ms off`, or `/run <name>` for several |
| `encoding`                    | `utf-8`                       | now                 | Character encoding (utf-8, latin-1, ascii, cp437) |
| `eol`                         | `"\r"`                        | now                 | Appended to each sent command: `\r`, `\r\n`, or `\n` |
| `tx_char_delay_ms`            | `0`                           | now                 | Delay after each character of a line sent to the device (TeraTerm's transmit delay, msec/char), for a device that drops bytes sent back to back; `0` = off. File transfers, `/proto` and `/term.raw` are never paced |
| `tx_line_delay_ms`            | `0`                           | now                 | Delay after each line sent to the device (TeraTerm's msec/line); `0` = off |
| `tx_chunking`                 | `true`                        | now                 | Hand a large send to the driver in 192-byte pieces, so large, high-speed transfers arrive intact (measured on an FT232R: 4 KB writes lost lines at 750000 baud and up, 192-byte writes lost none; see [Serial ports](ports.md#large-sends-go-out-in-pieces)). `false` sends each write whole |
| `eol_rx`                      | `auto`                        | now                 | Receive newline: split output into lines. `auto`/`cr`/`lf`/`crlf` (set: /term.eol.rx) |
| `eol_markers`                 | `false`                       | now                 | Show dim `\r` `\n` markers in serial output for debugging; a sent command shows its line ending too. The markers are escape sequences, so turn this off when the device sends its own color |
| `send_bare_enter`             | `false`                       | now                 | Send line ending on empty Enter (for "press enter to continue" prompts) |
| `cmd_delay_ms`                | `0`                           | at the next connect | Pause after each of the TUI's on-connect commands |
| `multiline_paste`             | `true`                        | now                 | A paste of several lines into the prompt sends every line, as if typed (TeraTerm's paste); `false` pastes only the first line (see [Toolbar](toolbar.md)) |
| `multiline_paste_delay_ms`    | `10`                          | now                 | Delay between the lines of a multi-line paste (TeraTerm's default); `0` = none |
| `control_keys`                | `true`                        | now                 | In the TUI, Ctrl+C with nothing selected, Ctrl+D and Ctrl+Z on an empty prompt, and Escape with nothing running on an empty prompt go to the device; `false` keeps them termapy's (copy, delete, clear) in every session (set for one session: /term.control_keys) |
| `echo`                        | `false`                       | now                 | Echo device commands sent to the wire (bare + `/term.send`). Runtime: `/term.echo {on\|off\|toggle}` |
| `echo_fmt`                    | `[purple]$(CFG)> {cmd}[/]`    | now                 | Rich markup format for echoed commands. A style Rich cannot draw, or markup that does not parse, is a config warning, and the echo uses the default |
| `timestamps`                  | `false`                       | now                 | Prefix lines with `[HH:MM:SS.mmm]` |
| `line_no`                     | `false`                       | now                 | Show line numbers in serial output |
| `hex`                         | `false`                       | now                 | Display received bytes as hex instead of text |
| `color`                       | `true`                        | now                 | Color in the output, termapy's own and the device's ANSI |
| `output_level`                | `normal`                      | now                 | How loud commands are: `silent`, `quiet`, `normal` or `verbose` |
| `max_lines`                   | `10000`                       | at the next start   | Scrollback buffer size |
| `max_grep_lines`              | `100`                         | now                 | Maximum lines shown by `/grep` |
| `protocol`                    | `text`                        | now                 | Wire format the device speaks: `"text"` (lines as typed) or `"ndjson"` (one JSON per line). With `"ndjson"`, each device command in JSON mode (`/term.request on`, `--json`, MCP) is sent as `{"cmd":...,"args":...,"id":N}` and answered by the line carrying that id |
| `ndjson_field_routing`        | `{...}`                       | now                 | NDJSON field names. `response_id` (default `id`) is the field a JSON-mode request's id goes in and its reply echoes; `error_field` and `event_field` are not read |
| `request_mode`                | `false`                       | now                 | Turn bare device commands into synchronous request/response (see `/term.request`) |
| `request_err_pattern`         | `(?i)^(ERROR\|ERR\|FAULT)\\b` | now                 | Regex detecting device-side errors in `request_mode` responses. Empty disables. Override per-session via `/term.request on err=<regex>` |
| `strip_device_echo`           | `false`                       | now                 | Drop a half-duplex device's echoed command from `request_mode` responses (opt in per device) |
| `json_fmt.highlight`          | `true`                        | now                 | Highlight JSON on screen: `request_mode` and `--json` answers, and each JSON line a device sends. Shows only with color on (`/term.color`). A pipe or a file gets plain JSON. Set: `/term.json_fmt.highlight` |
| `json_fmt.indent`             | `2`                           | now                 | Spaces per level for JSON on screen: `0` (one line), `2` or `4`. A pipe or a file always gets one line per JSON value, for a program reading stdout line by line. Set: `/term.json_fmt.indent` |
| `profile_path`                | `""`                          | at the next connect | Device profile loaded at every connect, in the TUI, the CLI and MCP; a bare name is beside the config.  Empty = only MCP loads one, `<name>.profile.json` by convention |
| `validate_typed_args`         | `false`                       | now                 | Opt-in: validate bare-command `typed_args` against the active profile's type registry. Off = raw access; on = mirrors MCP (bad values fail before the wire). |
| `default_response_timeout_ms` | `1000`                        | now                 | Fallback wait for a profile command lacking its own `response.timeout_ms` |
| `log_file`                    | `""`                          | at the next load    | The TUI's session log path (defaults to `<name>.log` in config subfolder; a relative path is under the config's folder); MCP logs to `<name>.mcp.log` beside it, the CLI keeps none |
| `file_xfer_root`              | `""`                          | now                 | Root directory for file transfer (empty = `cap/`). See [File Transfer](file-transfer.md). |
| `proto_frame_gap_ms`          | `50`                          | now                 | Silence gap that ends a binary frame; at least 1 ms |
| `proto_results_template`      | `{name}_results.json`         | now                 | Filename template for protocol test JSON results |
| `default_ui`                  | `tui`                         | at the next start   | Default UI mode: `tui`, `cli`, or `vt100` |
| `quiet_start`                 | `true`                        | at the next connect | Start quietly: the symbol table and device files, each a link (the TUI shows the path from the config root), `Connected: <port>` and any problem on screen; the load table, the full connect line and the resolved port go to the log (`/cfg.loaded` shows the table again). `false` shows them too |
| `vt100_hint`                  | `true`                        | at the next start   | Show a VS Code key-capture tip in `--vt100` mode (set `false` to hide) |
| `vscode_file_types`           | `[8 entries]`                 | now                 | In VS Code's terminal, a file whose name matches one of these patterns opens in a VS Code tab instead of the system app. The default lists `*.py`, `*.md`, `*.json`, `*.txt`, `*.log`, `*.csv`, `*.toml` and `*.pro`; `[]` keeps the system apps. termapy's own editors and folder links are unchanged |
| `cmd_prefix`                  | `/`                           | now                 | Prefix for local REPL commands |
| `cli_prompt`                  | `"$(CFG)> "`                  | now                 | Prompt string in CLI mode (supports variables) |
| `cli_completion`              | `true`                        | now                 | Enable CLI tab completion, auto-suggest, and help toolbar |
| `cfg_enabled`                 | `true`                        | at the next start   | Show the Cfg button in the title bar |
| `run_enabled`                 | `true`                        | at the next start   | Show the Run button in the title bar |
| `proto_enabled`               | `true`                        | at the next start   | Show the Proto button in the title bar |
| `record_enabled`              | `true`                        | at the next start   | Show the Record button next to the REPL prompt (toggles `/run.record`) |
| `config_read_only`            | `false`                       | now                 | Disable Edit button in pickers (`/cfg` still changes in-memory values) |
| `custom_buttons_side`         | `bottom`                      | now                 | Where custom buttons sit: `bottom` in the bottom bar, or `left` / `right` for a column on that edge of the output, which holds many more (see [Custom Buttons](custom-buttons.md)) |
| `custom_buttons`              | `[5 entries]`                 | now                 | Custom button objects (see [Custom Buttons](custom-buttons.md)) |
<!-- config-reference:end -->

## Connection behavior

`auto_connect` and `auto_reconnect` are independent settings.
`auto_connect` opens the port when a config loads (app startup or config
switch). `auto_reconnect` retries the connection when the port drops or
a manual connect attempt fails. It does not control startup behavior.
While termapy reconnects, the title bar turns amber and shows a spinner.

## What a load resets

Loading a config puts the session where a fresh start on that config would.
So the configs you used before cannot change how this one behaves.

- **Back to the config:** `echo`, `hex`, `line_no`, `color`, `output_level` and
  every other key take the file's value, and `/term.echo_repl` its default.
- **Gone:** user variables, `/env.set` values, `{seq}` counters and the device
  profile. The `{starttime}` clock starts again and the find bar closes.
- **Stopped:** a capture and a recording.
- **The port:** it opens only if the config says `auto_connect`.

Saving in the config editor counts as a load, except that a connected port
stays connected. Changing the port from the title bar or the port picker is
not a load: nothing resets.

Some inputs live outside the config, so they are the same whichever config came
first:

- the global `termapy_cfg/plugin/`, `lib/` and `dev/` folders
- `$(env.NAME)` values from the environment
- `TERMAPY_*` switches
- what you asked for at launch, such as `--no-color` or `--quiet`

## On-connect commands

`on_connect_cmd` runs after every connect. Then the frontend's own
`tui_`, `cli_` or `mcp_on_connect_cmd` runs. Each field holds one command,
run as if typed. For several commands, put them in a `.run` file. Then set
the field to `/run <name>`, as the demo does with `/run welcome`.

Before config version 30, a field could hold several commands separated by
`\n`. When such a config loads, termapy does three things:

- It moves the commands into a script named for the field:
  `run/mcp_on_connect.run` for `mcp_on_connect_cmd`.
- It sets the field to `/run mcp_on_connect`.
- It says so in a config warning.

termapy never overwrites a script of that name with other content. The new
one gets `_2`, `_3`, and so on.

## Config management

To open the config picker, do one of these:

- Click the **Cfg** button in the title bar.
- Click the config name.
- Use the command palette.

The picker lists configs newest first, with size, last-updated age, port, baud
and title.

![Config picker](img/doc_37_config_picker.svg)

The picker's actions:

- **Load:** switch to the highlighted config. It is `/cfg.load <name>`. When the config's port is not attached, a port picker asks which port to use. A typed `/cfg.load` asks too, but never in a script.
- **Edit:** open the highlighted config in the JSON editor
- **New:** create a new config from defaults. If termapy detects one serial port, it uses that port automatically. If it finds several, it shows a picker before it opens the editor. If the name already exists, termapy asks before it replaces the `.cfg`, and keeps the rest of the folder. `/cfg.new <name> <port>` does the same from the command line.
- **Rename:** rename the highlighted config. The picker stays open. The `termapy_cfg/<name>/` folder and the `<name>.cfg` inside it move together, with the command history. A title that was the old name becomes the new one. When you rename the active config, termapy first asks about unsaved settings, as Load does. Then it loads the config under the new name. It is `/cfg.rename <name> <new>`. termapy refuses to rename a config that another termapy has loaded, and names that session. If a file cannot move, termapy moves every file back. A failure shows over the picker.
- **Delete:** after asking, delete the highlighted config and its whole folder: run scripts, profile, logs and captures. The picker stays open. When you delete the active config, the session has no config loaded, as when termapy starts and finds none. You can then Load another from the same picker. It is `/cfg.delete <name>`. termapy refuses to delete a config that another program holds open, and removes nothing. It also refuses a config that another termapy has loaded, and names that session.
- **Cancel:** close the picker

The JSON editor provides:

- **Save:** write changes to the current config file
- **Save As:** save as a new config. Type its name, and termapy writes it to
  `termapy_cfg/<name>/<name>.cfg`, as `/cfg.new` writes one. termapy refuses a
  path.
- **Cancel:** discard changes

![Config JSON editor](img/doc_23_config_editor.svg)

The editor catches invalid JSON before it saves, and shows the error inline.

---
