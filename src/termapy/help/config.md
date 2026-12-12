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
a quick-setup dialog where you pick a name, a serial port, and a baud
rate.  Hit **Connect** to save and connect, or **Advanced** to drop into
the full JSON editor for fine-grained control.

A config's name is its folder's and its file's, and a config travels in
git, so termapy refuses a name any OS it supports cannot hold, on every
OS: Windows' device names in any case and with any extension (`CON`,
`NUL`, `AUX`, `PRN`, `CONIN$`, `CONOUT$`, `COM0` to `COM9` and `LPT0` to
`LPT9`, and `COM¹` to `COM³` and `LPT¹` to `LPT³` with superscript
digits), the characters `< > : " | ? *`, and a name ending in a dot.
This holds for a rename too, for a file renamed in a data folder, and for
every file termapy makes from a name you type: a capture or a `>`
redirect, `/cap.poll`, `/profile.save`, the session log, `/run.record`
and the script and protocol editors' Save.  On Windows such a file would
be the device: `> nul` would answer with a path and keep nothing.  A
device name is no config on any OS: termapy neither lists nor opens one,
so `termapy COM7` is always the port.  A config made before with one of
the characters still opens.

A name you type to open a config is read in any case, on every OS:
`/cfg.load demo` and `termapy DEMO` both open `demo/DEMO.cfg`, and the
session keeps the name as the disk spells it, so `/cfg.list` marks it.

![New config quick-setup dialog](img/doc_30_new_cfg.png)

## JSON config file

Each configuration is stored as a JSON file at `<config_dir>/<name>/<name>.cfg`.
On first run, `termapy` creates a default config for you. You can edit it
from within the app by clicking the center title bar button or using `/cfg`.

The keys are kept in one order, grouped by what they set: identity, port,
connecting, line text, display, device replies, device profile, files,
protocol tests, startup and frontends, buttons. termapy writes every
config that way, the editor's Save included, so a key you add anywhere
moves to its group.

**Finding a key.** The editor's **Find** button, or **Ctrl+F** (**Alt+F**
in VS Code, whose terminal keeps Ctrl+F for its own find), opens a find
bar under the text. It matches any text, keys or values, as typed:
literal and case-insensitive, so `$(CFG)` finds the prompt template.
Enter or Down selects the next match and Up the previous, wrapping at
either end; the help panel follows the selection, so finding a key shows
its help. Escape closes the bar and leaves the cursor on the match.

**Who uses a key.** `/help <key>` (`/help baud_rate`, `/help serial.port`)
shows what a key means, its current value, the config file it lives in
and how it is spelled there, and the commands that use it, each with how;
a command's own `/help` page lists the keys it depends on in a CONFIG
section; and the editor's help line names the commands that use the key
under the cursor. Every command named there is bold: rest the mouse on one
for its help in brief and how it uses the key, with `/help <command>` for
the rest. A key whose value is a list or an object (`custom_buttons`,
`serial`) shows its kind and size on the Value line, `JSON list, 4 items`,
since the line under the cursor holds only its opening bracket.
A change by `/cfg <key> <value>` or a `/term.*` setter
lasts the session; `/cfg.save` writes it to the file, in every frontend, as
the editor's Save does in the TUI.

**Lists and sections from the REPL.** `/cfg` reads a list key's value as
JSON, the rest of the line, and sets the whole list for the session:
`/cfg custom_buttons [{"enabled": true, "name": "Info", "command": "/cfg.info", "tooltip": "Project info"}]`.
It answers with the list as one line of JSON, the text
`$(X) <- /cfg custom_buttons` captures and `/cfg custom_buttons $(X)` takes
back. Text that is not JSON, or JSON that is not a list of objects, is
refused and the list stays as it was. A section (`serial`, `json_fmt`,
`ndjson_field_routing`) is set one key at a time (`/cfg json_fmt.indent 4`),
so each key keeps its own check.

**When a change takes effect.** Each key says when a change to it first
shows, on its `/help <key>` page, in the editor's help panel and in the
Takes effect column of the field reference below: **now**; **at the next
connect**, for a key read when the port opens (the port settings, the
on-connect commands); **at the next load**, for a key read while a config
loads, as a start does (`auto_connect`); or **at the next start**, for a
key read once, when termapy starts (`default_ui`, `max_lines`). In the TUI,
`/cfg` reconnects a connected port at once when it changes a port setting,
and the editor's Save is a load that keeps a connected port, so after a
Save only a start key still waits.

**Unsaved session settings.** A setting button whose value the session changed
from the file ends in `*` (`Echo on*`). Exiting, loading a config and the editor's
Save (a load) each end the session's changes, so in the TUI, when the session holds
any, Exit (the button, Ctrl+Q, `/exit`), a config load (the picker, `/cfg.load`,
the New Config wizard) and opening the editor first list them, the file's value
beside the session's, and ask: **Save and Exit** (or Load, or Edit) writes just
those keys into the file, a `$(env.NAME)` template in any other key staying as
written; **Exit Without Saving** goes on and drops them; **Cancel** keeps the
session. The CLI asks the same at its prompt, as a yes or no, for `/exit`,
`/quit`, Ctrl+D, Ctrl+C, `/app.tui` and a config load: `-y` or `--no` answers
it, else someone at its terminal does; with neither, and at the end of piped
input, it leaves without asking. A script is never asked, nor MCP, so a
script that changes a setting and loads a config runs unattended. What you asked for at launch
(`--no-color`, `--quiet`) is never counted as a change.

**One check.** A value is judged the same way wherever it comes from: a load
warns about a bad one, the editor shows it red and its Save refuses, and `/cfg`
refuses it (`Invalid max_lines: 0 (must be a positive integer)`).
`termapy_cfg_ver` is termapy's to write, so `/cfg` refuses that too. A non-standard
baud rate is flagged everywhere and allowed, since some hardware needs one.

**Notes and versions.** A key that starts with `_` is yours, a note such as
`"_comment": "bench rig, slow baud"`: termapy never warns about it, and every
save keeps it. A config a newer termapy wrote is refused at load with the command
that upgrades this one, and its file is left as written, so an older termapy
never drops what it does not know.

**What makes a file a config.** A `.cfg` file holding a JSON object with an
integer `termapy_cfg_ver`. Anything else named as a config is refused before
termapy changes anything, with the reason (`Not a termapy config: package.json
(a config is a .cfg file)`), so a JSON file named by mistake is never rewritten.
A load renames a `config_version` key to `termapy_cfg_ver`.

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
            "command": "ATZ\\nAT+BAUD=115200",
            "tooltip": "Reset and set baud"
        }
    ]
}
```

This file would be saved at `termapy_cfg/iot_device/iot_device.cfg`.

A `$(env.NAME)` template may sit on a boolean key too, as in
`"echo": "$(env.ECHO|false)"`: the expanded text is read with the
boolean vocabulary (`on/off/true/false/yes/no/1/0/y/n/t/f`), a value
outside it refuses the load naming the key, and a variable that does not
resolve and has no fallback falls back to the default with a warning. A
bare JSON string in a boolean key is never read as a token; it is
reported as a type warning.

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
| `on_connect_cmd`              | `""`                          | at the next connect | One command to run after connecting (all frontends); for several, `/run <name>` and a `.run` file |
| `tui_on_connect_cmd`          | `""`                          | at the next connect | Extra command to run after connecting in TUI mode (after `on_connect_cmd`) |
| `cli_on_connect_cmd`          | `""`                          | at the next connect | Extra command to run after connecting in CLI mode (after `on_connect_cmd`) |
| `mcp_on_connect_cmd`          | `""`                          | at the next connect | Extra command to run after connecting in MCP mode. Common: `echo off` / `color off` to silence device at the source (MCP already strips ANSI; `/term.color on` re-enables) |
| `encoding`                    | `utf-8`                       | now                 | Character encoding (utf-8, latin-1, ascii, cp437) |
| `eol`                         | `"\r"`                        | now                 | Appended to each sent command: `\r`, `\r\n`, or `\n` |
| `tx_char_delay_ms`            | `0`                           | now                 | Delay in ms after each character of a line sent to the device (TeraTerm's transmit delay, msec/char), for a device that drops bytes sent back to back; `0` = off. File transfers, `/proto` and `/term.raw` are never paced |
| `tx_line_delay_ms`            | `0`                           | now                 | Delay in ms after each line sent to the device (TeraTerm's msec/line); `0` = off |
| `tx_chunking`                 | `true`                        | now                 | Hand a large send to the driver in 192-byte pieces, so large, high-speed transfers arrive intact (measured on an FT232R: 4 KB writes lost lines at 750000 baud and up, 192-byte writes lost none; see [Serial ports](ports.md#large-sends-go-out-in-pieces)). `false` sends each write whole |
| `eol_rx`                      | `auto`                        | now                 | Receive newline: split output into lines. `auto`/`cr`/`lf`/`crlf` (set: /term.eol.rx) |
| `eol_markers`                 | `false`                       | now                 | Show dim `\r` `\n` markers in serial output for debugging |
| `send_bare_enter`             | `false`                       | now                 | Send line ending on empty Enter (for "press enter to continue" prompts) |
| `cmd_delay_ms`                | `0`                           | at the next connect | Milliseconds after each of the TUI's on-connect commands |
| `multiline_paste`             | `true`                        | now                 | A paste of several lines into the prompt sends every line, as if typed (TeraTerm's paste); `false` pastes only the first line (see [Toolbar](toolbar.md)) |
| `multiline_paste_delay_ms`    | `10`                          | now                 | Delay in ms between the lines of a multi-line paste (TeraTerm's default); `0` = none |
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
| `default_response_timeout_ms` | `1000`                        | now                 | Fallback wait (ms) for a profile command lacking its own `response.timeout_ms` |
| `log_file`                    | `""`                          | at the next load    | The TUI's session log path (defaults to `<name>.log` in config subfolder; a relative path is under the config's folder); MCP logs to `<name>.mcp.log` beside it, the CLI keeps none |
| `file_xfer_root`              | `""`                          | now                 | Root directory for file transfer (empty = `cap/`). See [File Transfer](file-transfer.md). |
| `proto_frame_gap_ms`          | `50`                          | now                 | Silence gap (ms) to detect end of a binary frame |
| `proto_results_template`      | `{name}_results.json`         | now                 | Filename template for protocol test JSON results |
| `default_ui`                  | `tui`                         | at the next start   | Default UI mode: `tui`, `cli`, or `vt100` |
| `quiet_start`                 | `true`                        | at the next connect | Start quietly: the symbol table and device files by full path, `Connected: <port>` and any problem on screen; the load table, the full connect line and the resolved port go to the log (`/cfg.loaded` shows the table again). `false` shows them too |
| `vt100_hint`                  | `true`                        | at the next start   | Show a VS Code key-capture tip in `--vt100` mode (set `false` to hide) |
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
a manual connect attempt fails -- it does not control startup behavior.
While reconnecting, the title bar turns amber and shows a spinner.

## What a load resets

Loading a config puts the session where a fresh start on that config would, so
the configs you used before cannot change how this one behaves.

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
first: the global `termapy_cfg/plugin/`, `lib/` and `dev/` folders, `$(env.NAME)`
values from the environment, `TERMAPY_*` switches, and what you asked for at
launch, such as `--no-color` or `--quiet`.

## On-connect commands

`on_connect_cmd` runs after every connect, then the frontend's own
`tui_`, `cli_` or `mcp_on_connect_cmd`. Each field holds one command, run
as if typed. For several, put them in a `.run` file and set the field to
`/run <name>`, as the demo does with `/run welcome`.

Before config version 30 a field could hold several commands separated by
`\n`. Loading such a config moves them into a script named for the field,
`run/mcp_on_connect.run` for `mcp_on_connect_cmd`, sets the field to
`/run mcp_on_connect`, and says so in a config warning. A script of that
name with other content is never overwritten; the new one gets `_2`, `_3`,
and so on.

## Config management

Click the **Cfg** button in the title bar, click the config name, or use the
command palette to open the config picker. Configs are listed newest
first with size, last-updated age, port, baud, and title.

![Config picker](img/doc_37_config_picker.svg)

The picker's actions:

- **Load:** switch to the highlighted config; it is `/cfg.load <name>`. When the config's port is not attached, a port picker asks which to use, for a typed `/cfg.load` too (never in a script).
- **Edit:** open the highlighted config in the JSON editor
- **New:** create a new config from defaults. If one serial port is detected it is used automatically; if multiple ports are found a picker is shown before opening the editor. A name that already exists asks before its `.cfg` is replaced; the rest of its folder is kept. `/cfg.new <name> <port>` does the same from the command line.
- **Rename:** rename the highlighted config, the picker staying open. The `termapy_cfg/<name>/` folder and the `<name>.cfg` inside it move together (with the command history), and a title that was the old name becomes the new one. Renaming the active config asks about unsaved settings first, as Load does, then loads it under the new name. It is `/cfg.rename <name> <new>`.
- **Delete:** delete the highlighted config and its whole folder -- run scripts, profile, logs and captures -- after asking, the picker staying open. Deleting the active config leaves the session with no config loaded, as termapy starts when it finds none, so you can Load another from the same picker. It is `/cfg.delete <name>`; a config another program holds open is refused with nothing removed.
- **Cancel:** close the picker

The JSON editor provides:

- **Save:** write changes to the current config file
- **Save As:** save as a new config: type its name, and it is written to
  `termapy_cfg/<name>/<name>.cfg`, as `/cfg.new` writes one; a path is refused
- **Cancel:** discard changes

![Config JSON editor](img/doc_23_config_editor.svg)

Invalid JSON is caught before saving, with the error shown inline.

---
