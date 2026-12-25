# REPL commands

Commands prefixed with `/` (configurable via `cmd_prefix`) run locally instead of being sent to the serial device.

Click the **/** button (or just type `/`) to browse every command with its
synopsis, filtering as you type:

![The / command picker](img/doc_24_cmd_picker.svg)

> **NOTE:** If your device's own commands start with `/` and conflict with termapy's, the `cmd_prefix` config key changes the prefix (e.g. `cmd_prefix: "!"`). With `!` as the prefix, `!help` runs the local help command, and termapy sends `/foo` verbatim to the device.

A selection of the most-used commands. `/help` prints the landscape. It shows
the terminal commands in full and folds every other group to one clickable
row that names what the group holds. So a first session reads a dozen rows
rather than forty. `/help.group <name>` expands one group, and
`/help.group *` expands them all. `/help.group` lists the groups.
`/help <cmd>` is the man-page detail for one command.

![One group, expanded](img/doc_02b_help_group.svg)

Folding is display only: a folded command still runs, still completes and
still answers `/help`. Each command declares its own group. So a plugin you
write joins whichever group fits, the terminal group included. There it sits
among the built-ins. Nothing about where a command came from decides where it
appears.

## Boolean values

Every boolean termapy reads from text uses one vocabulary, case-insensitive.
It is the same for text:

- typed at the prompt
- in a `.run` script
- as a `key=value` keyword
- in a `$(env.X)`-templated config key
- in an environment variable

The vocabulary:

| True                                | False                                |
| ----------------------------------- | ------------------------------------ |
| `on`, `true`, `yes`, `1`, `y`, `t`  | `off`, `false`, `no`, `0`, `n`, `f`  |

A setting command (`/term.echo`, `/term.hex`, `/term.completion`, ...) also
takes the verb `toggle`. A bare invocation shows the current value without
changing it. Leaving an optional boolean out means its documented default.
Any other word is an error that names the accepted tokens, never a silent
off: `Invalid echo: maybe (use on/off/true/false/yes/no/1/0/y/n/t/f)`.

A setting with several values takes `cycle` the same way. `cycle` moves to the
next value, in the order the synopsis lists them, and wraps at the end.

Any command takes `--json` for a JSON answer to that one call. It also takes
`--silent`, `--quiet`, `--normal` or `--verbose` for how much that call
prints. Each of these also works as a suffix on the name (`/port.list.json`,
`/port.list.quiet`). `/help.idioms` lists these words. `/help cycle` opens the
page on one of them, with the commands that take it.

`/help capability` lists what a command may need from where it runs, such as
a desktop, a terminal or an open port. `/help gui_apps` opens the page on one
capability, with the commands that need it.

A command that opens a file of a known type takes the name with or without
its extension: `/run hex_view` runs `run/hex_view.run`. The same holds for
`/proto.run`, `/profile.load`, `/sym.load` and a folder's `.dump` and
`.rename`. The extension is added only when that file exists, so `v1.2`
finds `v1.2.run`. `.rename` changes the name and never the extension:
`/run.rename v1.2 v1.3` gives `v1.3.run`. `/edit` needs the extension,
because its folders hold different types of file.

## Name patterns

A command that filters a list by name reads its pattern one way. Plain
text lists the names that contain it. A wildcard makes a glob that has
to match the whole name. Case never matters. With
`/proto.crc.list`:

| Pattern       | Lists                                                  |
| ------------- | ------------------------------------------------------ |
| `modbus`      | names containing `modbus`: `crc16-modbus`              |
| `crc16*`      | names starting with `crc16`                            |
| `crc?-*`      | `?` is any one character: `crc8-...`, not `crc16-...`  |
| `crc32-[bc]*` | `[bc]` is one of the listed characters                 |

A pattern that matches nothing gives an empty list, not an error. The
filters are:

- `/env`
- `/dev.lib`
- `/proto.crc.list`
- `/port.chip.list`
- `termapy --ports`, which reads every field of each row
- `/sym.search`, which shows an exact name alone before it reads the text
  as a pattern

A command that deletes or rewrites files takes a pattern the same way, as
in `/cap.delete adc_*`. There, plain text is one file's name, and a pattern
that matches nothing is an error. Only the folders termapy writes (`ss/`,
`cap/`, `prof/`) delete by pattern. termapy deletes a script or plugin you
wrote one name at a time, after a yes.

A name that names nothing suggests the names you most likely meant, with
case ignored. Suggestions cover:

- a command
- a config key or config
- a symbol or register
- a device or library part
- any file a command looks for, where the suggestion keeps the rest of the
  path you typed

In the TUI, each suggestion is a link:

- A link that only shows or opens something (a help page, a listing, an
  editor) runs when you click it.
- A link that acts (runs a script, writes a file, sends to the device)
  waits in the input line for Enter.

```text
/dev.use pic32cm51641e00100
  Error: Unknown library part: pic32cm51641e00100 -- did you mean pic32cm5164le00100?
```

| Command                   | Description                                                                 |
| ------------------------- | --------------------------------------------------------------------------- |
| `/app.speedtest {port=<port>} {baud=<rate>} {lines=<count>}` | Time each layer received text passes through, to find where a session is slow |
| `/board`                  | List the dev boards termapy ships starters for, and which is plugged in     |
| `/board.firmware <board> {folder=<path>}` | Copy the code that runs on the board into the config's `firmware/` folder (a relative `folder=` is under the config's folder) and print the command that puts it on the board; never overwrites |
| `/board.list`             | Same as bare `/board`                                                       |
| `/board.new <board> {cfg=<name>}` | Create the board's config and profile, connecting by the attached board's USB serial number; never replaces a config |
| `/cap`                    | Open the cap/ folder, or list it with no desktop (the Cap button)           |
| `/cap.bin <f> ...`        | Capture raw binary bytes to a file                                          |
| `/cap.hex <f> ...`        | Capture hex text lines, decode with format spec to CSV                      |
| `/cap.out <f> {mode=new\|append} cmd=<command>` | Write what a termapy command prints to a file in cap/; a line ending in `> f` or `>> f` says the same |
| `/cap.poll {count=N} {delay=<dur>} {file=<f>} cmd=<cmds>` | Poll commands on a schedule; print rows, optionally save CSV/JSONL |
| `/cap.stop`               | Stop the capture; report its bytes and lines                                |
| `/cap.struct <f> ...`     | Capture binary data, decode with format spec to CSV                         |
| `/cap.text <f> ...`       | Capture serial text to file for a timed duration                            |
| `/cap.wire {wait_gap=<dur>} cmd=<command>` | Run a command and show TX/RX bytes inline as hex + repr (debug line endings) |
| `/cfg {key {value}}`      | TUI bare: open the Cfg picker. CLI bare: list configs. With args: get/set.  |
| `/cfg.save`               | Write the settings this session changed into the config file                |
| `/cfg.delete <name>`      | Delete a config and its whole folder after asking; the active one leaves no config loaded; refused while another termapy has it loaded; never under MCP |
| `/cfg.dump`               | Print the config in memory as JSON                                          |
| `/cfg.edit`               | Edit the current config file (same as `/edit.cfg`)                          |
| `/cfg.file <name>`        | Print a file from the config folder (subfolders allowed); `--display` opens it |
| `/cfg.list`               | List all config files                                                       |
| `/cfg.help`               | Show `/cfg` help (alias for `/help cfg`)                                    |
| `/cfg.info {--display}`   | Write the project report (tree, config, buttons, log and history tails) and show the config's folder tree, each file a link; `--json` gives the files by folder; also written at exit; `--display` opens it |
| `/cfg.load <name>`        | Switch to a different config by name                                        |
| `/cfg.loaded`             | Show the load report: one row per plugin file, symbol table and device file the config load read, failures included (MCP: the auto-loaded profile too) |
| `/cfg.new <name> <port> {baud} {mode} {cr\|lf\|crlf} {echo\|noecho} {custom=<bool>}` | Create a config for a port (settings as `/port.connect`); asks before replacing one; TUI bare: the New Config wizard. `/cfg.load <name>` switches to it |
| `/cfg.rename <name> <new>` | Rename a config, folder and file together; the active one loads under its new name; refused while another termapy has it loaded |
| `/cfg.show`               | Open the current config file in the system viewer                           |
| `/cls`                    | Clear the terminal                                                          |
| `/confirm {message}`      | Ask Yes/Cancel (TUI dialog, CLI y/n); Cancel stops a script                 |
| `/credits`                | Print acknowledgments (libraries and authors termapy depends on)            |
| `/delay <duration> {msg=<text>}` | Wait for a duration (e.g. `500ms`, `1.5s`), `msg=` saying what for; Escape/Ctrl+C cancel |
| `/edit <file>`            | Edit a project file (`run/`, `proto/` or `plugin/`)                         |
| `/edit.cfg`               | Edit the current config file                                                |
| `/edit.info`              | Open the info report in the system viewer                                   |
| `/edit.plugin {file}`     | Edit a plugin, or list available plugins if no name given (also `/plugin.edit`) |
| `/edit.proto {file}`      | Edit a .pro file. Bare: TUI opens the Proto picker, CLI lists (also `/proto.edit`) |
| `/edit.run {file}`        | Edit a .run script. Bare: TUI opens the Run picker, CLI lists (also `/run.edit`) |
| `/env.list {pattern}`     | List environment variables (all, or a [name pattern](#name-patterns))       |
| `/env.reload`             | Re-snapshot variables from the OS environment                               |
| `/env.set <name> <value>` | Set a session-scoped environment variable                                   |
| `/exit`                   | Exit termapy                                                                |
| `/expect {timeout=<dur>} match=<text>` | Wait for a serial line containing text (default 5s; a timeout stops a script) |
| `/expect.regex {timeout=<dur>} match=<pat>` | Wait for serial-output line matching regex                         |
| `/find {pattern}`         | Navigate scrollback matches with an interactive find bar (not over MCP; use `/grep` there) |
| `/find.next` / `/find.prev` | Step to next / previous find match                                        |
| `/find.clear`             | Close the find bar (or run `/find` with no args)                            |
| `/firmware`               | The device-side sources termapy ships and this config's `firmware/` folder (bare: `/firmware.lib`) |
| `/firmware.copy {name} {lang=<l>} {folder=<path>}` | Write the shipped sources into the config's `firmware/` folder (a relative `folder=` is under the config's folder): every module of a language, or one by name; never overwrites |
| `/firmware.lib`           | List the shipped modules: name, language, files, size (same as bare `/firmware`) |
| `/firmware.lib.dump <name> {file} {lang=<l>}` | Print one shipped source file (over MCP, the value an agent reads) |
| `/firmware.lib.show <name> {lang=<l>}` | Open a shipped module's main source in the system viewer         |
| `/firmware.list`          | List this config's `firmware/` folder, the copies ([per-folder family](#per-folder-file-commands)) |
| `/grep <pattern>`         | Search scrollback for regex matches (case-insensitive, prints the list)     |
| `/help`                   | The landscape: terminal commands in full, other groups folded               |
| `/help.idioms`            | List the words commands share: `--json`, `--quiet`, `toggle`, `cycle`, ...  |
| `/help.page`              | List the help pages, each a link                                            |
| `/help.page <page> {section}` | Print a help page, or one section of it, as text (`--json` names its sections) |
| `/help.group`             | List the groups, each with its commands                                     |
| `/help.group <name>`      | Expand one group                                                            |
| `/help.group *`           | Expand every group, or every group a pattern matches (`dev*`)               |
| `/help <term>`            | Exact match -> man-page detail; otherwise a candidate list                  |
| `/help.dev <cmd>`         | Show a command handler's Python docstring (developer view)                  |
| `/help.plugin`            | List loaded plugins grouped by source                                       |
| `/help.run`               | List available .run scripts with descriptions                               |
| `/help.target`            | Show only imported target device commands                                   |
| `/log`                    | Open the session log, or print its end with no desktop (the Log button)     |
| `/log.delete`             | Delete the session log file; it stays stopped until `/log.start` (TUI only) |
| `/log.diag`               | Open this run's diagnostic log: termapy's own record, with tracebacks       |
| `/log.diag.dump {N}`      | Print this run's diagnostic log (all, or an N-line slice)                   |
| `/log.diag.list`          | List the diagnostic logs, newest first                                      |
| `/log.diag.show {name}`   | Open this run's diagnostic log, or a listed one, in the system viewer       |
| `/log.dump {name} {N}`    | Print a session log, this frontend's or a listed one (all, or N lines)      |
| `/log.fingerprint`        | Write a full session fingerprint (OS, terminal, port params) to the log     |
| `/log.list`               | List the config's session logs, the TUI's and the MCP server's               |
| `/log.show {name}`        | Open a session log in the system viewer, this frontend's or a listed one    |
| `/log.start`              | Write the session log again after a stop or a delete (TUI only)             |
| `/log.stop`               | Stop writing the session log until `/log.start`; the file stays (TUI only)  |
| `/mcp.catalog`            | Print the JSON command catalog (same content as termapy://commands.json MCP resource) |
| `/mcp.info`               | Show MCP-mode status (pid, catalog size, port, profile, captures)           |
| `/mem.and <target> <mask>` | AND a mask into one word (atomic via MEM.M when available)                 |
| `/mem.dump <target> {len} {type}` | Hexdump or typed word columns; `addr=`/`ascii=` toggle columns      |
| `/mem.clear <target> <mask>` | Clear mask bits in one word: `word &= ~mask` (atomic via MEM.M)          |
| `/mem.info`               | Memory access config: dialect, block limit, width, endian, atomic modify    |
| `/mem.not <target>`       | Invert one word (always read + write-back)                                  |
| `/mem.or <target> <mask>` | OR a mask into one word (atomic via MEM.M when available)                   |
| `/mem.read <target> {type}` | One typed value: scalar, char, register field, bit or slice               |
| `/mem.str <target> {max}` | Read a NUL-terminated string                                                |
| `/mem.write <target> <value>` | Write a value to a named symbol, register or field, or hex bytes at an address (audited); `0 ~10ms 1` writes values in order |
| `/mem.xor <target> <mask>` | XOR a mask into one word (always read + write-back)                        |
| `/os <cmd>`               | Run a shell command (requires `TERMAPY_OS_CMD_ENABLED=1` in env); a nonzero exit or the 10s timeout is an error and stops a script |
| `/port`                   | TUI: open Port picker. CLI: list ports. `/port.connect <name>` opens one.   |
| `/port.baud_rate {value\|cycle} {custom=<bool>}` | Show or set baud rate (hardware only): a standard one, or any from 300 with `custom=true`; `cycle` steps to the next standard rate |
| `/port.break {duration}`  | Send break signal (default 250ms)                                           |
| `/port.byte_size {5\|6\|7\|8\|cycle}` | Show or set data bits (hardware only)                             |
| `/port.cd`                | Show CD state (read-only)                                                   |
| `/port.connect {name} {baud} {mode} {cr\|lf\|crlf} {echo\|noecho} {custom=<bool>} {timeout=<dur>} {msg=<text>}` | Connect with optional baud and mode (e.g. /port.connect COM3 9600 N81); a non-standard rate needs `custom=true`; `timeout=` keeps trying until the port opens (a board plugged in or rebooting), `msg=` says what for; naming another port while one is open switches to it |
| `/port.cts`               | Show CTS state (read-only)                                                  |
| `/port.disconnect`        | Disconnect from the serial port                                             |
| `/port.dsr`               | Show DSR state (read-only)                                                  |
| `/port.dtr {on\|off\|toggle\|~delay}...` | Show or set DTR line; `on ~200ms off` sets values in order |
| `/port.flow_control {none\|rtscts\|xonxoff\|manual\|cycle}` | Show or set flow control                     |
| `/port.help`              | Show `/port` help (alias for `/help port`)                                  |
| `/port.info`              | Show port status, serial parameters, hardware lines, and xfer root          |
| `/port.list`              | Chip-aware port table (MFG, CHIP, SPEED, VID:PID, SERIAL #, ...)            |
| `/port.mode {baud} {mode} {custom=<bool>}` | Show or set serial mode (e.g. /port.mode 9600 N81); a non-standard rate needs `custom=true` |
| `/port.parity {N\|E\|O\|M\|S\|cycle}` | Show or set parity (hardware only)                                |
| `/port.ri`                | Show RI state (read-only)                                                   |
| `/port.rts {on\|off\|toggle\|~delay}...` | Show or set RTS line; `on ~200ms off` sets values in order |
| `/port.stop_bits {1\|1.5\|2\|cycle}` | Show or set stop bits (hardware only)                               |
| `/port.test <port>`       | Open a port and close it again, to see that it opens (a typed network URL above all) |
| `/print <text>`           | Print a message to the terminal                                             |
| `/print.r <text>`         | Print Rich markup text (e.g. `[bold red]Warning![/]`)                       |
| `/profile.info`           | Show metadata of the active profile                                         |
| `/profile.load <path>`    | Load a device profile and set the active_profile namespace                  |
| `/profile.load cmd=<command>` | Fetch a profile from the connected device (replaces the retired `/include`) |
| `/profile.load`           | Reload the current source (file or device cmd, whichever was last used)     |
| `/profile.save {path}`    | Write the active profile to disk (default: `<cfg_dir>/<cfg_name>.profile.json`) |
| `/profile.unload`         | Clear the active profile                                                    |
| `/profile.validate <path>`| Validate an MCP device profile against the schema                           |
| `/proto`                  | TUI bare: open the Proto picker. CLI bare: list proto/.                     |
| `/proto.crc.calc <n> {d}` | Compute CRC over hex bytes, quoted text, or a file                          |
| `/proto.crc.detect {frames}...` | Name the catalog CRC on a batch of frames' trailing bytes            |
| `/proto.crc.find bin=<hex>\|asc=<text>\|cmd=<trigger>` | Identify the CRC algorithm from a captured packet, or from a trigger's response |
| `/proto.crc.info <name>`  | Show CRC algorithm parameters, description and engine                       |
| `/proto.crc.list {pat}`   | List CRC algorithms (optional [name pattern](#name-patterns))               |
| `/proto.crc.reverse {cmd=<trigger> count=<N>} {packet-hex}...` | Recover the Rocksoft parameters of an unknown CRC |
| `/proto.crc.verify <name> {endian=be\|le} <hex>...` | Verify a packet's trailing CRC against a named algorithm |
| `/proto.debug <file>`     | Open interactive protocol debug screen for a .pro script (bare: Proto picker) |
| `/proto.edit {file}`      | Edit a .pro file (same as `/edit.proto`)                                    |
| `/proto.help`             | Show `/proto` help (alias for `/help proto`)                                |
| `/proto.hex {on\|off\|toggle}`    | Same flag as `/term.hex`                                                    |
| `/proto.viz`              | Packet visualizers in `viz/`: `.list` (bare), `.explore`, `.show`, `.dump`, `.edit`, `.rename`, `.delete` |
| `/proto.list`             | List .pro files in proto/, newest first, with size, age and each one's `name`; in the TUI a name runs, its edit cell opens the editor |
| `/proto.run <file>`       | Run a binary protocol test script (.pro); TUI bare: the Proto picker        |
| `/proto.send <hex>`       | Send raw hex bytes and display response                                     |
| `/proto.info`             | Print current protocol mode state                                           |
| `/term.raw <text>`             | Send text exactly as typed: no line ending, expansion or transforms         |
| `/repeat ...`             | Repeat a command N times: `count=<N> {delay=<dur>} {var=<name>} cmd=<cmd>`  |
| `/run {file}`             | TUI bare: open Run picker. CLI bare: list scripts. With file: run it.       |
| `/run.edit {file}`        | Edit a .run script (same as `/edit.run`)                                    |
| `/run.help`               | Show `/run` help (alias for `/help run`)                                    |
| `/run.list`               | List .run files in run/, newest first, with size, age and title; in the TUI a name runs, its edit cell opens the editor |
| `/search <term>`          | Deep search: name, help, args, flags, long help (multi-term, `-exclude`, regex) |
| `/seq`                    | Show sequence counters                                                      |
| `/seq.reset`              | Reset all sequence counters to zero                                         |
| `/show <name>`            | Show a file                                                                 |
| `/show.cfg`               | Show the current config file                                                |
| `/ss`                     | Open the screenshot folder, or list it with no desktop (the SS button)      |
| `/ss.svg {name}`          | Save an SVG screenshot                                                      |
| `/ss.png {name}`          | Save a PNG screenshot (the `png` extra)                                     |
| `/ss.txt {name} {N}`      | Save a text screenshot (all, or an N-line slice)                            |
| `/stop`                   | Abort a running script                                                      |
| `/sym <addr\|name>`       | Symbol table: name to address, or address to `name+offset`                  |
| `/sym.import {file} {format=<value>}` | Convert an ELF or a linker map to `sym/<cfg>.symbols.json` and load it (bare: re-import the same file) |
| `/sym.info`               | Show the loaded symbol table: file, source, counts by section, range        |
| `/sym.load {path}`        | Load a symbol table (default: the cfg sidecar `/sym.import` writes)         |
| `/sym.search <pattern>`   | Search symbols by name: the exact name, else a [name pattern](#name-patterns) |
| `/sym.unload`             | Clear the loaded symbol table                                               |
| `/sym.list`               | List the tables in `sym/`; in the TUI a click on one loads it ([per-folder family](#per-folder-file-commands)) |
| `/dev.import <file> {format=<value>}` | Convert a vendor register description (CMSIS-SVD) into this config's `lib/` and reference it from `dev/` (`to=global` shares it) |
| `/dev.lib {pattern}`      | List the parts the libraries hold (available, not loaded), with their layer; `.explore`, `.show`, `.dump`, `.rename`, `.delete` work on this config's `lib/` |
| `/dev.delete <part>`      | Remove a part from this config: its `dev/` file goes, after a yes, and the devices reload |
| `/dev.list`               | List the devices this config has loaded, with layer and placement, and each `dev/` file that did not load, with why |
| `/dev.regs <device> {pattern}` | List a loaded device's registers from its file (never the chip), hazards flagged |
| `/dev.use <part> {at=<value>}` | Add a library part to this config; `at=NAME@ADDR ...` places a relocatable one |
| `/term`                   | Terminal display / session toggles (echo, line_no, timestamps, ...)         |
| `/term.color {on\|off\|toggle}`   | Toggle color in the output, termapy's own and the device's ANSI (TUI and CLI) |
| `/term.ctrl <key>`        | Send a control character to the device: `c` is Ctrl-C (03), `d` Ctrl-D, `esc` Esc |
| `/term.echo {on\|off\|toggle}`    | Toggle local echo of device commands (see also `/term.echo_repl`)           |
| `/term.encoding {name}`   | Show or set byte-decoding encoding (utf-8, latin-1, ...)                    |
| `/term.eol {cr\|lf\|crlf\|none\|cycle}` | Show or set the line ending sent with commands (session override)    |
| `/term.eol.rx {auto\|cr\|lf\|crlf\|cycle}` | Show or set how received output is split into lines (receive newline) |
| `/term.hex {on\|off\|toggle}`     | Toggle hex display of incoming bytes                                        |
| `/term.info`              | Snapshot every `/term.*` toggle, and the bytes sent and received            |
| `/term.json_fmt`          | Show how JSON prints on screen: its highlighting and its indent             |
| `/term.json_fmt.highlight {on\|off\|toggle}` | Highlight JSON on screen (shows only when color is on)       |
| `/term.json_fmt.indent {0\|2\|4\|cycle}` | Spaces per level for JSON on screen; 0 is one line               |
| `/term.title {text\|auto}` | Show or set the terminal's title (the tab in Windows Terminal, iTerm, and VS Code once `vscode://settings/terminal.integrated.tabs.title` is `${sequence}`); bare shows it, `auto` is the config's own; a one-shot (`-e`, `--run`) leaves the shell's title alone |
| `/term.eol.markers {on\|off\|toggle}` | Toggle visible `\r` `\n` markers in serial output                       |
| `/term.line_no {on\|off\|toggle}` | Toggle line numbers in serial output (TUI only)                             |
| `/term.log <text>`        | Append a line to the session log without echoing to screen                  |
| `/term.output {level\|cycle}` | Show, set, or cycle output level (silent/quiet/normal/verbose)                      |
| `/term.request {on\|off\|toggle}` | Session JSON dial: every answer (device or termapy command) becomes a JSON envelope; `<cmd> --json` is the per-call form |
| `/term.send <text>`       | Send literal text to the serial port (with line ending; canonical name for the bare-line send) |
| `/term.send_bare_enter {on\|off\|toggle}` | Send line ending on empty Enter                                     |
| `/term.timestamps {on\|off\|toggle}` | Toggle `[HH:MM:SS.mmm]` timestamp prefix                                 |
| `/term.traffic {on\|off\|toggle}` | Show live TX/RX byte counts in the bottom bar (TUI only)                    |
| `/term.usb_db`            | Report bundled USB vendor-database freshness (local read)                   |
| `/var {name}`             | List user variables, or show one by name                                    |
| `/var.clear`              | Clear all user variables                                                    |
| `/var.list`               | List every variable as a table: name, kind, value (alias for bare `/var`)   |
| `/var.set <NAME> <value>` | Set a user variable                                                         |
| `/xfer.root {path}`            | Show or set the file transfer root directory                           |
| `/xfer.xmodem.recv <file>`     | Receive a file from the device via XMODEM                              |
| `/xfer.xmodem.send <file>`     | Send a file to the device via XMODEM                                   |
| `/xfer.ymodem.recv {dir}`      | Receive file(s) from the device via YMODEM                             |
| `/xfer.ymodem.send <file> ...` | Send file(s) to the device via YMODEM (batch)                          |
| `/xfer.zmodem.recv {dir}`      | Receive file(s) from the device via ZMODEM (the device runs `sz`)       |
| `/xfer.zmodem.send <file> ...` | Send file(s) to the device via ZMODEM (the device runs `rz`)           |

**Line counts:** `/ss.txt`, `/log.dump`, and `/log.diag.dump` take an
optional `N`. `N>0` saves or prints the **last N** lines (most recent).
`N<0` saves or prints the **first N** (oldest). For everything, omit `N`.

## Script profiling

| Command                     | Description                                                  |
| --------------------------- | ------------------------------------------------------------ |
| `/run.profile <script>`     | Run a script with per-line timing (saves CSV to `prof/`)     |
| `/run.profile.cmd <command>`| Profile a single command                                     |

The CSVs in `prof/` have the per-folder file commands below
(`/run.profile.list`, `.dump`, `.show`, ...).

## A slow session: `/app.speedtest`

If received text appears slowly, run `/app.speedtest` on that machine. It
times a load of numbered 64-byte lines through each layer that received
text passes. The TUI shows `cpu`, `port`, `log`, `rx`, `pane` and `screen`,
and stays on screen. The CLI shows `cpu`, `port`, `log` and `terminal`.
Three lines under the rows name the machine.

```text
demo> /app.speedtest
Speed Test on loop:// - 6 layers
LAYER   LINES/S  TIME    LOST
------  -------  ------  ----
cpu           -   29 ms     -
port      5,956  336 ms     0
log     104,775   19 ms     -
rx        2,105  950 ms     -
pane     41,513   48 ms     -
screen        -  49 fps     -
Machine:  Windows 11 (10.0.26300), AMD Ryzen 9 7940HS (16 threads), 32.0 GB, power mode Balanced
Graphics: NVIDIA GeForce RTX 4080 Laptop GPU, AMD Radeon 780M
Software: termapy 0.86.0, Python 3.15.0 (cpython, GIL build), vscode 1.150.0, 120 x 40
```

- `cpu`: Python arithmetic, the check `/log.fingerprint` records.
- `port`: the lines out through a loopback and back through termapy's
  reader. In the TUI they then go through its receive path into the pane.
- `log`: the lines appended to a scratch file in the config's folder, one
  flush per line. The file is deleted after.
- `rx`: the TUI's handling of received lines, one line per message.
- `pane`: the TUI's output pane, 50 lines per write, without drawing.
- `screen`: the frames per second the TUI draws for 2 seconds. Textual
  queues up to 30 frames, so the row fills that queue first and does not
  time it. The frames it times then wait for the terminal. Textual draws
  at most 60 frames each second.
- `terminal`: plain text written to the terminal, in the CLI only.

The Machine line names the OS, the CPU, the memory and the Windows power
mode. It also says when the machine runs on battery or battery saver. The
Graphics line names the GPUs. The Software line names termapy, Python, the
terminal and the screen's columns and rows. A fact that termapy does not
read on this OS is left out. Under MCP the three lines show only with
`TERMAPY_MCP_HOST_INFO=1`.

The `port` row uses pyserial's `loop://` unless you name a loopback
adapter, its TX joined to its RX:

```text
demo> /app.speedtest port=COM7 lines=200
Speed Test on COM7 - 6 layers
LAYER   LINES/S  TIME     LOST
------  -------  -------  ----
cpu           -    27 ms     -
port        178  1123 ms     0
...
```

The adapter opens 8N1 at the config's baud rate. To use a different rate,
give `baud=`. At 115200 a port carries about 180 of these lines each
second. A `port` rate near that means termapy keeps up. LOST counts lines
that came back changed or not at all. The command refuses the config's own
port, because that port is a device.

On a very slow machine, give `lines=200` to keep the test short.

To compare two machines:

1. On each machine, run `termapy --demo -e "/app.speedtest" --json > speed.json`.
2. Compare the two files layer by layer.

Each file holds the machine's facts as `machine` and the rows as `layers`.
To record more of the machine, run `/log.fingerprint`.

To find the slow layer, compare each row with the same row on a good
machine:

- If every row is slow, `cpu` included, the machine is slow. A power mode
  that saves battery is one cause: the Machine line names it.
- If `log` is slow, the disk is slow, or software scans each file write.
- If `rx` is slow, the TUI's own handling of received lines is slow. An
  `rx` rate near the port's rate shows text arriving in pieces.
- If `screen` or `terminal` is slow, the terminal program is slow. Run the
  test in a different terminal program and compare.

## Per-folder file commands

Every per-config data folder has an owning command:

- `/run` for `run/`
- `/proto` for `proto/`
- `/cap` for `cap/`
- `/ss` for `ss/`
- `/plugin` for `plugin/`
- `/run.profile` for `prof/`
- `/sym` for `sym/`
- `/dev` for `dev/`
- `/dev.lib` for `lib/`
- `/proto.viz` for `viz/`
- `/firmware` for `firmware/`

Each owning command has one consistent family of file subcommands. termapy's
folder table declares the family once per folder:

| Subcommand            | Action                                                  | Folders                        |
| --------------------- | ------------------------------------------------------- | ------------------------------ |
| `.list {pattern}`     | List files, newest first, with size and age; a [pattern](#name-patterns) picks the names | all (`/dev.list` lists the loaded devices and the files that failed, and `/dev.lib` the library's parts: what the files mean) |
| `.explore`            | Open the folder in the system file explorer             | all                            |
| `.show {name}`        | Open the newest (or named) file in the system viewer    | all                            |
| `.dump {name}`        | Print the newest (or named) file to the terminal        | all but ss                     |
| `.rename <old> <new>` | Rename a file (extension kept; never overwrites)        | all                            |
| `.edit {name}`        | Edit a file (TUI bare: the folder's picker); also `/edit.<folder>` | run, proto, plugin, viz, firmware |
| `.delete <name>`      | Delete a file someone wrote, after a yes                | run, proto, plugin, viz, sym, dev, lib, firmware |
| `.delete <name\|pattern>` | Delete a file, or after a yes every file a [pattern](#name-patterns) matches (`*` for all) | ss, cap, prof (generated output only) |

What a plugin ships beside a folder is a noun of its own. So the plain verbs
always mean the config's folder. `/firmware.lib` is the device code termapy
ships, and `/firmware.copy` puts it in `firmware/`. `/dev.lib` is the parts a
config picks from, and `/dev.use` adds one to `dev/`.

Examples:

- `/run.list`: list scripts with size, age and title; in the TUI a name runs the script and its edit cell opens it in the editor
- `/run.list demo`: list the scripts whose names contain `demo` (`/run.list at_*` a glob)
- `/run.dump`: print the newest script to the terminal
- `/proto.show`: open the newest .pro file in the system viewer
- `/run.show welcome`: open `run/welcome.run` (the extension is optional where the folder has one; `ss/` and `cap/` take the full name)
- `/ss.list`: list screenshots; in the TUI a click on a name opens that file
- `/run.rename old.run new`: rename a script (`.run` is kept)
- `/cap.delete adc_*`: delete the captures whose names start `adc_` (asks first; `*` is every capture)
- `/run.profile.dump`: print the newest profile CSV to the terminal
- `/sym.list`: list the symbol tables in `sym/`; in the TUI a click on one loads it
- `/dev.delete acme-adc16`: remove a part from this config (its `dev/` file), after a yes
- `/firmware.list`: list the device code copied into `firmware/`; `/firmware.lib` is what ships
