# Changelog

## 0.87.0 (2026-12-24)

`/app.speedtest` times each layer that received text passes through, so
a slow machine can be compared with a good one. The board starters
answer `build`, `profile` and `info`, and `build` names its revision and
date. In VS Code's terminal, a text file opens in a VS Code tab. A
`socket://` port no longer loses the start of a long reply.

### A slow session

- **`/app.speedtest` times a load of lines through each layer**: `cpu`,
  `port` (a loopback through termapy's own send and reader), `log` (the
  session log's writes), and in the TUI `rx`, `pane` and `screen`, or in
  the CLI `terminal`. The answer is a table of lines per second, time
  and lost lines. Compare each row with the same row on a good machine.
- **Three lines under the rows name the machine**: the OS, CPU, memory,
  Windows power mode and battery, the GPUs, termapy, Python, the
  terminal and the screen size. They never name the machine or its user.
  Under MCP they show only with `TERMAPY_MCP_HOST_INFO=1`.
- **`port=COM7` uses a loopback adapter** with its TX joined to its RX,
  at the config's baud rate or `baud=`. It refuses the config's own
  port. `lines=200` keeps the test short on a very slow machine.
- **`--json` gives `machine` and `layers`**, so
  `termapy --demo -e "/app.speedtest" --json > speed.json` on two
  machines gives two files to compare.
- The TUI stays on screen while the test runs, and its pane, line count
  and log are left as they were.

### Boards

- **The board monitors answer `build` and `profile`**: `build` is the
  firmware's id, a hash of the files it was built from, then its
  revision and date (`03155357 rev 1.9.0 2026-12-24`). `profile` is the
  board's termapy profile: `/profile.load cmd=profile` loads it.
- **The ready line names the revision**: `termapy monitor ready:
  Raspberry Pi Pico, rev 1.9.0 of 2026-12-24`.
- **`info` says what the board is and runs**: board, chip, ID, CPU
  speed, language, runtime and its version, the SDK on Arduino, and the
  firmware's revision, date and build. `info <key>` gives one value, and
  in JSON framing a number stays a number. The starters' ID button is
  now Info; the `id` command stays.
- **`/profile.load cmd=` takes a reply in JSON framing** (fix): a board
  in JSON framing had its `{"result": ...}` wrapper installed as the
  profile, and an error reply installed with success. It now takes the
  result, fails with the device's error, and passes over a reply that
  arrives first, such as the on-connect `json on`'s.
- **`/board.update` keeps a board's config on its board** (behavior
  change): in a config named for a board, such as `pico`, naming another
  board fails and changes nothing. Bare `/board.update` updates it.
- To get the new commands onto a board, run `/board.update` in its
  config, then the install line it prints. `/board.update` leaves your
  buttons as they are, so rename an ID button to Info by hand.

### Serial ports

- **A long reply on a `socket://` port arrives whole** (fix): termapy
  read a `socket://` port a byte at a time and kept at most 1 KB of
  unread reply. A longer reply, such as a board's profile or a
  `/mem.read`, lost its start when the command reading it fell behind.

### VS Code

- **A text file opens in a VS Code tab** when termapy runs in VS Code's
  terminal: a click on a `.py`, `.md`, `.json`, `.txt`, `.log`, `.csv`,
  `.toml` or `.pro` file, or a data folder's file. The new key
  `vscode_file_types` lists the patterns; `[]` keeps the system apps.
  What termapy prints into its own output is unchanged.
- **The VS Code banner names the files** that open in VS Code, and it
  now shows on macOS too. The demo's welcome names Alt+P for the
  palette in VS Code.

### Configs

- **The New Config dialog's button says Create Config and Connect**, and
  its tooltip names the folder and file a click makes.

## 0.86.0 (2026-12-23)

`/port.reset.soft` and `/port.reset.hard` reset a board and show what it
printed as it booted. `/assert` checks a variable or a field of its
JSON, and `/run` now fails when a line of its script failed, so a CI job
can read the exit code of `--run` and `-e`. A saved plugin reloads at
the next command. The weekly update check can be turned off. Some names
change: quick configs are scratch configs, the time keys of a `.pro`
file end in `_ms`, and four `/port.chip` fields have new names.

### Board resets

- **`/port.reset.soft` and `/port.reset.hard` reset the board**: each
  runs the config's new `reset_soft` or `reset_hard` key. The reply is
  what the board printed, until the profile's `startup_banner` or a
  timeout. A hard reset that drops the port opens it again and runs
  `on_connect_cmd` again. Bare `/port.reset` shows both keys. Under
  `--json` and MCP the answer is data. Both need `device_writes`.
- **Values with `~` waits pulse a line or a bit**: `/port.rts on ~200ms
  off`, and `/mem.write U1MODE.ON 0 ~10ms 1`. termapy checks every value
  and wait before it sets the first.
- **`/port.rts` reaches a USB CDC device on Windows' usbser.sys**:
  termapy writes DTR after RTS, as esptool does. An RTS pulse now resets
  an ESP32-S3 through its own USB.
- **The board monitors answer `reset soft|hard`**, and print `termapy
  monitor ready: <name>` when they start. The ESP32-S3 Arduino starter
  ships `run/esp32s3-hard-reset.run`.
- **The DEMO simulates an ESP32 auto-reset circuit**: RTS on with DTR
  off for 50 ms or more resets it, and a shorter pulse does nothing. Its
  buttons are on the right, with Soft Reset and Hard Reset.

### Scripts and checks

- **`/assert <name> <op> <value> {msg=<text>}` checks a variable** or a
  field of its JSON. A miss fails the line and stops the script.
  `/assert.soft` records a miss and goes on. `/assert.results` reports
  every check and fails when one failed. With `--json` it lists each
  check with the value it read. The demo ships `assert_demo.run`.
- **`$(R.data.x)` reads a field of a JSON variable**, for example after
  `$(R) <- /port.baud_rate --json`. `$(L.data.0.name)` reads the first
  item of a list.
- **`/run` fails when a line of its script failed** (behavior change).
  The error gives the count: `checks.run: 2 lines failed`. A run that
  stopped early also fails. So `-e "/run checks.run"` exits 1, as
  `--run` does. In the TUI, `/run` now waits for its script to end.
- **`/run --json` gives the result of each line**: the value is the
  script's path, and the data lists each line and every failure.
- **A recording replays as commands** (fix): `/run.record` wrote each
  command without its prefix, so a replay sent `print hi` to the device
  as text. It now writes the prefix, and records a typed device line as
  `/term.send <line>`. Add the prefix by hand to a recording made with
  0.85.0 or earlier.
- **A pasted transcript asks before it runs**: a paste with a line that
  starts with the prompt shows the commands it found, with Yes and
  Cancel. A plain paste runs at once, as before.
- **A `/run` line in a script takes `--json`, `--quiet` and `> file`**,
  as a typed `/run` does.

### Plugins

- **A saved plugin reloads at the next command**: termapy checks the
  plugin folders before each typed, clicked or CLI line, MCP call and
  paste. A change prints `Reloaded plugins: <file> (<layer>, <change>)`.
  A reload never happens inside a script or a running command.
- **`/plugin.reload` reloads the plugins on request**, and lists each
  one with a CHANGE column: new and changed rows are green, removed rows
  are dim. `TERMAPY_TRUSTED_PLUGINS_ONLY` stops both kinds of reload.
- **The demo's `/probe` runs one survey** (behavior change): it takes no
  argument, and answers the product ID, temperature and status as a
  record. To send one line and keep its reply, capture it: `$(T) <-
  AT+TEMP`.

### The CLI

- **`termapy COM4 -e AT` sends `AT` to the port as typed**, with no
  command system, and prints the reply until 500 ms of quiet (`--wait`).
  A config name, a prefixed command or `--json` works as before.
- **`-e <cmd> --json` indents and colors its envelope at a terminal**.
  Into a pipe or a file it is one line, as before.
- **`-e` works from Git Bash**: Git Bash changed `-e /print hi` into
  `-e "C:/Program Files/Git/print hi"`. termapy now undoes that change.
- The CLI runs its on-connect commands at every connect, not only at
  start.

### The TUI

- **A path shows from the config root**, for example
  `termapy_cfg\demo\dev\console.device.json`, so a screenshot does not
  show your home folder. The hover shows the full path. The CLI, MCP,
  JSON and the session log keep the full path.
- **A reply that names a file links it**: a click opens the file to
  look at it, and a `.run` file opens in the editor.
- **A button's tooltip says what a click does**: a setting button shows
  its value now and the value a click sets.
- **A custom button runs one command** (behavior change): a command with
  a line break does not run. A click shows a message, and the load names
  the button. Put several commands in a `.run` file that the button
  runs.
- With no desktop (SSH, or a `--web` tab on the network), a click on a
  file prints it, and the Log, SS and Cap buttons list their folders.
- The title bar's tooltips look up the port when the mouse enters them.
- The connect and disconnect messages stay on screen for 3 seconds.

### Configs and names

- **Quick configs are now scratch configs** (behavior change): `termapy
  COM3` opens `scratch-COM3`, titled "Scratch Config for COM3". termapy
  renames an old `quick-COM3` once, with its settings, log and history.
- **A time names its unit** (behavior change): the `.pro` keys
  `timeout`, `frame_gap`, `delay` and `flush` are now `timeout_ms`,
  `frame_gap_ms`, `delay_ms` and `flush_ms`. A config load renames them
  in its `proto/` folder. A time written as text needs its unit (`"2s"`,
  `"500ms"`), and durations also take `m`, `h`, `d` and `w`.
  `/port.break` takes a duration with its unit.
- **A config rename never stops halfway**: if one file cannot move,
  termapy undoes every move, and the error shows over the picker. A
  rename or delete refuses a config that another running termapy has
  open.
- A `/cfg` port setting (`baud_rate`, `byte_size`, `parity`,
  `stop_bits`, `flow_control`) changes the open port in place, in every
  frontend. A value the driver refuses changes nothing.
- termapy finds a config name in any case, and keeps the name as the
  disk spells it.
- With no config loaded, termapy counts and saves nothing in the
  working folder.

### JSON and agents

- **Port facts are typed** (behavior change for `--json` and MCP
  readers): `max_baud_rate` and `interface_number` are numbers, `in_use`
  is a boolean with the holder in `in_use_by`, and an unknown fact is
  null. Renamed: `/port.chip.serial` to `.serial_number`, `.negotiated`
  to `.negotiated_mbps`, `.latency_timer` to `.latency_timer_ms` and
  `.max_baud` to `.max_baud_rate`, with their `$(PORT.*)` variables.
  `$(CFG.BAUD)` is `$(CFG.BAUD_RATE)`, and `/port.baud_rate` and
  `/port.mode` data say `baud_rate`.
- More answers are numbers, and an unknown is null: `/sym.unload`,
  `/profile.unload`, `/grep`, `/mem.write` and `/dev.lib`.
- A float that is NaN or infinite is null in JSON. termapy wrote `NaN`,
  which is not JSON.
- **`/help.page` prints a help page as text**, for an MCP agent or a
  terminal with no desktop. Bare, it lists the pages. The wheel now
  ships the Markdown pages.
- A command that needs an open port answers `Disconnected.`, the title
  bar's word. It answered `Not connected.`.

### Diagnostics in 0.86.0

- **`/log.fingerprint` records what makes a machine slow**: how Python
  was built, the interpreter, the CPU count, a timed CPU check, the
  terminal size, and any PYTHON or TEXTUAL variable. On Windows it adds
  the CPU name, memory, GPUs and drivers, displays and scale, the
  terminals' GPU preference, and the power source and mode.
- **The fingerprint names no person or machine** (behavior change for
  `--json` readers): the hostname is gone, and a path under your home
  folder starts with `~`. The reply links the session log. With no
  config loaded, the fingerprint shows on screen.
- `/app.ver.info` shows everything `/app.ver` shows, and the newest
  release. Its value is the installed version; `/app.ver.latest` gives
  PyPI's.

### Privacy and network

- **The update check can be turned off**: set `"update_check": false`
  in the app-wide `config.json` (`/app.config.edit`). A new install asks
  nothing for a week, then once in 7 days at most. The request names
  only "termapy".
- **A browser showing termapy loads no font from another site**: the
  `--web` page uses textual-serve's Roboto Mono, and an SVG screenshot
  carries its own font.
- **A screenshot shows the characters the device sent**: it is drawn in
  Fira Code Plain, which does not join `->`, `!=` and `>=` into one
  symbol.
- `--web` works at an IPv6 address and on port 443. A port in use, or an
  address that is not this computer's, is a one-line error, not a stack
  trace.

### Documentation in 0.86.0

- The README is shorter, built on short examples of the basic jobs, and
  shows two termapy sessions in VS Code's terminal list.
- The help pages are rewritten in a plain-English house style.
- `SPEC.md` states what termapy promises its user, with an id for each
  requirement and the tests that check it.

### Fixes in 0.86.0

- A `.run` or `.pro` file that is not UTF-8 is refused with its line
  and byte. It closed the TUI.
- A capture ends at its `timeout=` in the CLI and MCP too. Only the
  TUI's timer ended it.
- `/run.profile.cmd` deletes its temporary script when the run ends.
- The Run picker runs `/run`, so a script picked while another runs says
  why it did not start.
- A file list's EDIT column shows only in the TUI, where it can be
  clicked.
- On Windows, a JSON file that another process replaces reads whole. It
  could read as missing for an instant.
- A dialog ignores a worker's result after it closes. A late Rename or
  Delete could close the TUI.
- The DEMO's 50 ms reset minimum holds on Python 3.11 and 3.12 on
  Windows, where a coarse clock could miss a reset.
- `/help <folder>` and the Cap tooltip count no hidden files.
- `$(CFG.NOPE)` warns that the variable is unknown, in every session.

### For plugin authors in 0.86.0

- `PluginContext` drops members that nothing used or that were said
  twice: `io.notify`, `io.status_bar`, `ui.screenshot`, `plugin_cfg`,
  the five folder properties (use `fs.folder(name)`), `script_stop()`
  (use `script_stop_event`), `remove_post_dispatch_observer` (the add
  returns the call that removes), `is_recording` and `capture_active`.
  Core's own members now start with `_`.
- `ctx.internal.run_script(name, ...)` finds a script and runs it.
- `ctx.internal.open_scratch_config` replaces the quick-config field.
- A folder plugin compiles from source at every load, so a save in the
  same second as the last one is not missed.
- `writing-plugins.md` covers `ctx.internal`.

## 0.85.0 (2026-12-11)

`/ss.png` saves the screen as a PNG that looks the same on every
machine. With no config loaded, `/port.connect COM4` opens that port's
quick config, and `/cfg.save <name>` names a quick config as it saves
it. `/port` no longer takes a port name: `/port.connect` is the one way
to open a port. termapy takes crcglot 0.34, and closing the TUI as a
connect finishes no longer raises.

### Screenshots

- **`/ss.png {name}` saves the screen as a PNG**: the SVG that `/ss.svg`
  saves, drawn by resvg in a Fira Code font shipped with termapy, so it
  looks the same on every machine. It saves into `ss/` beside the SVG
  and text screenshots, and the SS button's tooltip counts it. It needs
  the new `png` extra (part of `[all]`); without it `/ss.png` names the
  install command and writes nothing.

### Ports and quick configs

- **`/port` takes no port name** (behavior change): `/port COM4` set
  the session's port and opened it without `/port.connect`'s checks,
  and could answer success on a failed open. Use `/port.connect COM4`.
  Bare `/port` opens the Port picker in the TUI and lists ports
  elsewhere, and `/port connect COM4` is `/port.connect COM4`. A command
  family's answer to an unknown word says the family takes no argument.
- **With no config loaded, `/port.connect COM4` opens COM4's quick
  config**, as `termapy COM4` does: made at first use with the settings
  given, then opened. A title-bar port pick with no config does the
  same. Every frontend that may edit files does this, MCP included.
- **`/cfg.save <name>` names a quick config as it saves it**: it saves
  the session's settings, then renames the quick config. In a quick
  session the TUI's unsaved-settings question has a "Save as:" field
  filled in with the config's name. Naming needs `manage_files`, which
  MCP does not have. A rename carries a title that was the old name over
  to the new one, and a save answers with the full path and each key
  and value it wrote.
- **`/port.test` says a port opens**, not that it answers: it opens the
  port and closes it, sending nothing, so the reply is now `COM7
  opens.` Its data key `seconds` is now `open_s` (behavior change for
  `--json` and MCP readers).

### CRC

- **termapy needs crcglot 0.34.0 or newer.** `/proto.crc.<lang>`
  refuses a code variant the CRC's width cannot have (`/proto.crc.c
  crc5-usb --table`) with crcglot's reason, where it wrote bitwise code
  under the name asked for. A custom CRC's generated header states its
  parameters once, and a value wider than the width fails as `Custom CRC
  param:`. `/proto.crc.reverse` reads both byte orders.
- **`/proto.crc.info` names the engine computing CRCs**: `c`, crcglot's
  compiled extension, or `python`, its fallback where the extension did
  not load.

### Fixes in 0.85.0

- Closing the TUI as a connect finished could raise `cannot join thread
  before it is started`; the reader thread is now published only once it
  has started.
- An empty Run or Proto picker's folder link makes the folder before
  opening it, where it sent the file manager somewhere unrelated when
  the folder did not exist yet.
- Renaming the active config with unsaved settings no longer raises
  `KeyError` in the question dialog.

### For plugin authors in 0.85.0

- `ctx.ui.export_screenshot()` returns the screen as SVG text, gated by
  `screen_capture`.
- Removed: `ctx.serial.update_port`. A plugin opens a port by running
  `/port.connect`.

## 0.84.0 (2026-12-07)

What a session may do is now a set of named capabilities: each of MCP's
limits is one, and `TERMAPY_WITHHOLD` takes any of them away at launch.
The command line refuses an option it would not read, and `--watch
sessions` follows every running termapy. The HTML help runs in a
process of its own, every config key says when a change to it takes
effect, and the TUI and the CLI keep one command history. A TUI quick
open (`termapy COM4`) no longer crashes at startup.

### Capabilities and MCP

- **`TERMAPY_WITHHOLD` takes capabilities away** from a session at
  launch: `TERMAPY_WITHHOLD=edit_files,device_writes termapy --web
  192.168.1.50` lets a remote viewer drive the device without changing a
  config, a script or the device's memory. Two new capabilities, granted
  in every frontend: `edit_files` (writing a config, or a file in a
  folder of things a person writes: `run/`, `proto/`, `dev/`, `sym/`,
  `firmware/`, ...) and `device_writes` (`/mem` writes, `/xfer.*.send`,
  and device text the active profile marks destructive). The variable
  only narrows; an unknown name refuses to start, and a refusal names the
  variable. The TUI's editors, pickers and unsaved-settings question
  follow `edit_files`.
- **Each MCP limit is a capability of its own**: `manage_files`,
  `code_folder_writes`, `on_connect_commands`, `ui_settings`, `os_shell`
  and `env_access`, granted at a terminal and withheld under MCP. `/help`
  shows `/os` and `/env` as unavailable where they are, and a refusal
  names the real reason. `/cfg` refuses a key whose need the session
  lacks: the nine keys only the TUI reads need `ui_settings`, so an MCP
  client does not set them.
- **`/cfg.load` says whether its port opened**: its data carries the
  port, whether it connected and, when it did not, why. An MCP server's
  startup instructions say which ports it may open, or that it opens
  none until `TERMAPY_ALLOWED_PORTS` is set, and a connect whose
  `profile_path` names a missing file says so.
- **A device line reaches an MCP agent once**: a line reported between
  calls was reported again by the next profile command. In every
  frontend a disconnect or a config load now empties `/expect`'s
  look-back, so an `/expect` after `/cfg.load` cannot match a reply from
  before it.
- **`/help.cli`** shows the command line's own help, for an agent with
  no shell, and a command with a command-line twin names its flag
  (`/help port.list` names `termapy --ports`).

### The command line

- **An option a mode does not read is refused** where it was dropped
  without a word: `--version --serve DEMO` and `--mcp rig -e /app.ver`
  are usage errors that say what to do (`use --version or --serve, not
  both`). Behavior changed: refused where they were ignored are `--demo`
  beside a config; `--vt100`, `--mcp` or `--web` beside `-e`; `--check
  --demo`; `--mcp --demo`; `--run --json`; `--json` on a session;
  `--stop --json` (use `--alive --json`); `--new` or `--board` with
  `--check`; settings beside a flag that only prints; two print flags at
  once; an empty name; and `--term-width 0`.
- **`termapy --watch sessions`** is a live log of the running termapys:
  each start, change (a config load, a connect or disconnect, a served
  client), exit and death, and what each session's log gains: an agent's
  requests, what a session sends and its failures. `--verbose` adds
  replies and output, `--quiet` shows the events alone. Bare `--watch`
  is still the port watch.
- **`-v` shows the release month**: `termapy 0.84.0 (Dec 2026)`, as do
  `/app.ver` and the Help button's tooltip; `--version --json` and
  `/app.ver`'s data add `released`. The tooltip also says a click opens
  the help guide, as the other buttons' tooltips say what they do.

### Configs and history

- **Each config key says when a change takes effect**: now, at the next
  connect, at the next load or at the next start. `/help <key>`, the
  config editor's help panel and the config reference show it.
- **`/cfg` sets a list key from JSON**: `/cfg custom_buttons [...]`
  works, and malformed JSON changes nothing. A whole section (`serial`,
  `json_fmt`, `ndjson_field_routing`) is refused, naming its keys.
- **A config is a `.cfg` file carrying a version**, checked before
  anything is written: naming another JSON file by mistake (a
  `package.json`) is refused with the reason, where it was turned into a
  config. Config migration v44 renames the version key to
  `termapy_cfg_ver`.
- **The config editor's help names its commands**: each command a key's
  help mentions is bold, and resting the mouse on one shows its help in
  brief. A list or object value says what it holds (`JSON list, 4
  items`) instead of its first line.
- **The TUI and the CLI keep one command history** per config: 200 lines
  a person entered, a repeat kept once at its newest, and written as
  each line is entered, so another session's lines survive and a crash
  loses nothing. A paste is recorded like typed lines; on-connect
  commands, scripts and buttons are not.

### Help and the TUI

- **The HTML help is served by a process of its own** that outlives
  termapy: a help tab keeps working after termapy exits, and its links
  no longer stall in Chrome and Edge. `/app.alive` lists it, `/app.stop
  help` ends it, and it stops by itself after an hour with no request.
- **A bare picker command opens its picker** in the TUI and lists what
  the picker shows elsewhere: bare `/cfg.load` opens the Cfg picker, or
  lists the configs as links that load them, where it was a usage error.
  Bare `/proto.run` lists the `.pro` scripts in the CLI.
- **`/help`'s groups name a purpose**: terminal, scripting, files,
  system, devices and protocol. A plugin that declares no group shows
  with the terminal commands. Behavior removed: the `advanced` and
  `plugins` groups.

### Fixes in 0.84.0

- A TUI quick open (`termapy COM4`), or any config with `run_enabled` or
  `proto_enabled` off, no longer crashes at startup.
- Deleting or renaming a config on Windows no longer pauses about 2.5 s
  looking for a desktop launcher that points at it.
- A long typed or pasted line parses in linear time: 40,000 characters
  of pasted hex took 36 s.
- The demo loads its profile at connect, so its welcome lists the device
  commands instead of `No device commands available.`
- Bare `/term` lists its family, where it sent `help term` to the
  device.
- A pasted `/delay` no longer clears the Escape that should end the
  paste.
- `{seq}` counters hold when commands run on several threads, and a
  config load no longer races the TUI's completion and popups, which
  could fail with `dictionary changed size during iteration`.
- The wheel and sdist no longer carry two empty `.coverage` files.

### For plugin authors in 0.84.0

- `DEFAULT_CFG` is read-only at every depth: build a config to change
  from `default_cfg()`.
- `register_hook` takes a `Command`.
- `ctx.fs.folder(name)` gives any data folder; the five named fields
  stay as shorthands.
- The command registry is published whole on a config switch: plugin
  contexts see it through read-only views, and `PluginInfo` is frozen.
- Removed, with no callers: `ctx.ui.notify`, `ctx.ui.status_bar`,
  `ctx.ui.clear_screen`, `ctx.io.output_segments` and `command.GROUPS`.

## 0.83.0 (2026-11-29)

A release of fixes from a review of 0.82.1. One-shots and `--json` give
an agent one honest answer; a served port survives a client that stalls,
speaks wrongly or vanishes; configs and data files are read, written,
named and renamed one way; and every list of ports is one table. The Cfg
picker renames and deletes in place, the active config included,
`/app.kill` is `/app.stop`, and `-v` prints the version.

### One-shots and agents

- **A one-shot answers truthfully**: `--run` exits 1 when a line failed
  or the script was not found, and 130 on Ctrl+C; a blank `-e` is a
  usage error (exit 2) instead of opening the default UI; `/app.tui` in a
  one-shot or a `--run` script answers `Not available in a one-shot.`;
  a closed pipe (`termapy -e /help | head`) ends with exit 0 on every
  OS; a Ctrl+C before any command runs prints `termapy: interrupted` and
  exits 130 instead of a traceback.
- **`--json` is one envelope on stdout**: a `-e` one-shot asked for JSON
  (`--json` before `-e`, or as a word in the command) prints exactly one
  envelope, whether the command fails, the port will not open, the
  command is unknown or no config is found, and stdout holds nothing
  else: notes, load warnings, connect messages and a question's answer
  go to stderr. A `.run` line's `--json` answers with its own envelope.
- **One-shots open the port only for what needs it**: `/run`,
  `/run.last`, `/run.profile` and `/repeat` open it for the lines they
  run, and a command whose use of the port depends on its arguments runs
  when the port will not open (`/proto.crc.find bin=`,
  `/proto.send --dry-run`), failing `Not connected.` only when it needed
  the port.
- **Questions are answered at a terminal, or by `--yes` or `--no`**: a
  piped line never answers a question (`termapy --cli < cmds.txt` runs
  the line after a question as a command), and the new `--no` answers
  every question no, shown in the transcript as answered. The CLI asks
  about unsaved settings on every way out: `/exit`, `/quit`, Ctrl+D and
  Ctrl+C at the prompt. Behavior removed: a piped `y` as an answer; a
  script that means yes says `--yes`.
- **`-v` prints the version**, as `-V` and `--version` do. Behavior
  removed: `-v` as the verbose output level; it is `--verbose`.
- **A renamed command says what to type now**: `/raw` answers
  `Unknown command: raw -- did you mean /term.raw?`, and a retired flag
  names its replacement.
- **`--check`** finds a config by name as every launch does, and a `-e`
  or `--run` beside a flag that prints and exits (`--version`,
  `--ports`, `--info`, ...) is a usage error instead of being dropped.

### Port lists and sessions

- **One port table**: `--ports`, the zero-config welcome, the port
  picker and Quick Setup show `/port.list`'s table, so cells, the
  columns a narrow screen drops and each port's color are the same
  everywhere. Behavior changed: a missing serial number, driver,
  vendor, product or location reads blank, not `?`.
- **`--ports` is `/port.list`**: the same ports and the same filter
  (`/port.list FTDI` now filters too), `--ports --json` prints
  `/port.list --json`'s records, and it no longer opens idle ports to
  probe whether they are in use (`--info` and `/port.chip.in_use` do).
  An empty answer exits 0.
- **Who holds a port**: hovering a held port in `/port.list` or the
  port picker says which termapy session holds it and what it is doing,
  and the port's JSON carries that session. `/app.alive` has a STOP link
  for every other session in the TUI.
- **`/app.kill` and `--kill` are `/app.stop` and `--stop`**: config
  migration v43 renames the command in on-connect commands and custom
  buttons. Behavior removed: the old names, with no alias.
- **Switching ports**: `/port.connect OTHER` stops a running capture
  first, a connect that fails leaves the config's port as it was and
  names the port it tried, and `/port.connect` on the open port says
  `Already connected.`

### Sharing ports, hardened

- A served port opens with a write timeout, so a device that never
  drains under hardware flow control ends that client instead of
  hanging the server.
- A client that pauses reading keeps its connection and every byte; one
  that takes nothing for 5 s is dropped with one line saying why.
- A malformed option or a refused setting from a client ends that client
  only; a failed `accept()` loses that connection, never the server; a
  port lost while no client is connected is noticed.
- On Linux a vanished client is dropped within about a minute even while
  the device streams to it.
- `--listen` refuses the wildcard in every spelling (`::0`,
  `::ffff:0.0.0.0`), and every loopback spelling (`127.0.0.2`,
  `LOCALHOST`) counts as local.
- A `socket://` server's clean close reads as the connection closing,
  not `[Errno None] read failed`.

### Configs and their files

- **The Cfg picker renames and deletes in place**, as the Run and Proto
  pickers do, and the path above its list follows the highlighted
  config. Behavior changed: `/cfg.rename` and `/cfg.delete` act on the
  active config in every frontend: a rename loads it under its new name,
  and a delete leaves the session with no config loaded, as termapy
  starts when it finds none.
- **A config from a newer termapy is refused**, naming both versions and
  the upgrade command, where it loaded silently downgraded; a config
  file's own `_` keys survive a save; config and every JSON file termapy
  writes are written whole; a config with a byte-order mark reads the
  same in the editor, `--check` and a load.
- **Names**: a file made from a typed name is one every OS can hold, and
  a case-only rename (`boot` to `Boot`) goes ahead on Windows and macOS.
  The config editor's Save As takes a config name. Behavior removed:
  Save As to a typed path, and names like `what?.txt` or `aux` on Linux
  and macOS.
- **Captures and redirects**: the running capture's file is refused to
  every other writer, rename and delete; `$(N) <- /print hi > f.txt`
  writes the file and keeps its path in N; a relative `log_file` is
  under the config's folder (Behavior changed: it was the working
  folder).
- **Folders**: a folder's `.dump` reads any file, up to 256 KB, and
  prints at `.quiet` too; every `.list` takes a name pattern; `/dev.list`
  names the `dev/` files that did not load, and why; `/cfg.list --json`
  carries each config's title. Behavior removed: `/edit.<folder>.list`
  and `/edit.<folder>.explore` (use `/<folder>.list` and
  `/<folder>.explore`), and the `{clock}` and `{datetime}` rewrite in a
  `.run` line (use `$(TIME)` and `$(DATETIME:...)`).

### Bytes, dumps and replies

- **Quoted payloads round-trip**: `\a \b \v \f \"` and `\xNN` inside
  quotes are the bytes they name, so a dump's text pasted back sends the
  same bytes. Behavior changed: those were sent as typed.
- **One hex dump layout**, `hexdump -C`'s, for `/mem.dump` and the
  `/proto` dumps. Behavior changed: `/proto` dumps read
  `0x0000  01 03 ...  |....|`.
- A reply the timeout cuts is returned instead of dropped, and the
  protocol runner keeps the chunk that ends a frame.
- `/log.fingerprint --json` carries the fingerprint's facts.
- Ctrl+S and Ctrl+T run `/ss.svg` and `/ss.txt`, so the confirmation is
  the command's line in the output pane.

### Smaller fixes in 0.83.0

- `/help xfer.zmodem.recv` names the known receive issue; `/plugin`'s
  help lists rename and delete; `--new` and `--board` name the config
  directory; `/cfg.new` and `/port.connect` show their line-ending and
  echo settings.
- `.show` and `.dump` on an empty folder say so at `.quiet` too.
- `/ping` counts a reply that comes after its timeout as a timeout.

## 0.82.1 (2026-11-25)

`termapy --serve --detach` no longer flashes a window on Windows, and
network ports have a help page of their own.

- **`--detach` opens no window on Windows**: the background server
  started as a detached process, so the interpreter the venv's launcher
  starts opened a console window of its own, which flashed on screen.
  It now starts with no window. Closing the window it was started from
  still does not stop it, and its output still goes to its log file.
- **Network ports, a new help page** (`help/network-ports.md`): opening
  a port on another machine (the Network Port... field, `/port.test`, a
  config), what a network port's errors mean and what it cannot do,
  sharing this machine's ports with `termapy --serve`, and the SSH
  tunnel and WSL setups. The Serial ports and Command-line flags pages
  point to it, and the README's "More, when you need it" table lists it.

## 0.82.0 (2026-11-25)

Settings a session changes are marked, kept by `/cfg.save` and asked
about before they are lost, and the buttons that change them show their
value; `> file` and `>> file` write any command's output to the config's
`cap/` folder; `termapy --serve` shares serial ports on the network over
RFC 2217, and a network port can be typed and tested in the port dialogs
and refuses what it cannot carry; ZMODEM transfers, as a prototype;
short port names, and a busy port that names the termapy holding it;
one-shots that take the rest of the line and open the port only when
they need it; Arduino starters for the Pico and the ESP32-S3; and
editors with no compiled dependency.

### Settings you can see and keep

- **Setting buttons show their value**: a custom button's name takes
  `{value}`, filled with what its command answers, so `Baud {value}` on
  `/port.baud_rate cycle` reads `Baud 115200` and repaints when the
  setting moves. `/port.baud_rate`, `/port.byte_size`, `/port.parity`,
  `/port.stop_bits` and `/port.flow_control` take `cycle`; `/port.dtr`
  and `/port.rts` take `toggle`, and their buttons read `DTR 1`, or
  `DTR -` with no port. Behavior changed: every new config starts with
  EOL, Echo and Color buttons on in the right-hand column, and a Baud
  button ready but off (a config written before keeps its own).
  Behavior removed: the three disabled placeholder buttons (Btn2-Btn4)
  in a new config.
- **`/cfg.save` keeps what the session changed**: it writes only the
  keys this session moved over the file as written, in every frontend,
  and answers how many. A setter, a button and `/cfg <key> <value>` all
  change the session alone. Behavior removed: `/cfg.auto`, and the TUI's
  Yes/No dialog on `/cfg <key> <value>`; `/cfg` applies at once in every
  frontend, as `/cfg.auto` did.
- **Unsaved settings are marked and asked about**: a setting button
  whose value differs from the file ends in `*`, and in the TUI Exit, a
  config load, opening the config editor, `/app.cli`, `/app.vt100` and a
  stop request list the changed keys and ask (Save and Exit, Exit
  Without Saving, Cancel). An interactive CLI asks at `/exit`,
  `/app.tui` and a config load. A script, a one-shot and MCP never ask,
  and what a config's own on-connect commands set never counts as a
  change. Behavior changed: a TUI with unsaved settings may outlast
  `--kill`'s grace period to ask.
- **A setting command answers with its value and nothing else**, on
  query and on set: `/find.max_count 300` answers `300`,
  `/port.baud_rate 9600` answers `9600` (not `Baud rate -> 9600`),
  `/proto.hex` answers `on` or `off`, and stop bits stay whole (`1`, not
  `1.0`), so `$(X) <- /port.baud_rate 9600` is `9600`. Behavior removed:
  the `(session)`, `(disconnected)`, `(custom)` and `(default)` notes
  and `/cfg`'s "already" line; the facts stay in `data`.

### Redirects, captures and answers

- **`> file` and `>> file` write a command's output to `cap/`**:
  `/cfg.list > configs.txt` replaces, `/term.info --json >> info.jsonl`
  appends one envelope per run, at the prompt, in a `.run` file and
  under MCP; the reply names the file in full. The line becomes
  `/cap.out <file> mode=new|append cmd=<line>`, a new command, and runs
  at normal unless it names a level. A device line and a command that
  takes its text as written (`/term.send`, `/expect`) keep `>` as text;
  `/help redirect` explains it. Behavior changed: a termapy line ending
  in a blank-separated `> name` or `>> name` now writes a file; and for
  `/repeat`, `/ping`, `/cap.text`, `/cap.bin`, `/cap.poll` and
  `/cap.wire`, `--json` or a level flag after `cmd=` belongs to the
  inner line, so put it before `cmd=` for the command itself.
- **`$(X) <- line` keeps what a person reads**: the value, or the page
  the line prints at quiet when it has none, and with `--json` the
  envelope on one line; `/help capture` is the page. Behavior changed:
  `/var.capture NAME <command>` is `/var.capture NAME cmd=<command>` and
  the positional form fails with its usage; `$(X) <- /cmd --json` stores
  the line's envelope; `/repeat cmd=/print a = b` prints `a = b`, not
  `a=b`.
- **An answer is one typed value**: `/term.info`, `/term.json_fmt` and
  `/proto.info` answer None, so `--json` no longer carries their facts
  twice and a capture keeps the page; `/seq` answers its number of
  counters and `/port.chip *` its number of ports; `/search`,
  `/help.target`, `/firmware.copy`, `/board.firmware`,
  `/proto.crc.<lang> file=`, `/app.explore`, `/app.kill` and the YMODEM
  and ZMODEM sends answer their count, with the names in `data`.
  Behavior changed for a script or an agent: `$(N) <- /search kettle`
  is a count, `0` with no match, where it was the names or empty;
  `/profile.info`, `/sym.info` with nothing loaded and a `/port.chip`
  that finds no port answer None where they answered `""`.
- **An answer that is text prints at quiet**: `/print --quiet foo`
  prints `foo`, and so do `/print.r`, every folder `.dump`, `/log.dump`,
  `/cfg.dump`, `/cfg.file`, `/show`, `/credits`, `/mcp.catalog`, the
  `/app` dumps and `/run.help <script>`, keeping their dim color. The
  unknown-variable warning shows at quiet too. Behavior changed: a quiet
  script or an MCP reply now shows those lines, and a bare `$X = 5`,
  never run, fails as an error instead of warning beside success.
- **`/cap.stop` reports what the capture wrote**: its value is the
  bytes, its data the file, bytes, lines and seconds, and the completion
  line names them (`Capture complete: cap/log.txt (1.2 KB, 40 lines in
  3.0s)`), following the level and `--json`. A command with nothing to
  do now says so and still succeeds: `/app.tui` in the TUI (`Already in
  the TUI.`), `/app.cli` in the CLI, `/cap.stop` with no capture,
  `/find.clear` with no search, `/term.log` where there is no session
  log. Behavior changed: `/cap.stop`'s value and data, and those five
  lines, which were silent before.

### Port names, busy ports and switching

- **Port names are short, and any spelling reaches the port**: `COM3`,
  `ttyUSB0`, `usbserial-A50285BI` in `--ports`, `--watch`, `/port.list`,
  the pickers, the title bar and the connect line, while `/port.info`,
  the tooltip and JSON keep the system's name. A typed name is read in
  any case on Windows, with or without `\\.\`, and on Linux and macOS a
  name with no `/` is that `/dev` device. A new config stores a
  plugged-in port as the system lists it (`com4` becomes `COM4`). A
  config that names its port by USB serial number shows the device
  (`COM9`) in the title bar whether or not it is connected.
- **A busy port names the termapy holding it**: `Cannot open COM7: in
  use by termapy tui, PID 68312, config quick-COM7 -- stop it with
  /app.kill 68312, or termapy --kill 68312 from a shell`, on every OS,
  including a refused exclusive lock on macOS and Linux, which now reads
  as in use. Behavior changed: `termapy COM7` with COM7 busy opens the
  port's quick config instead of failing to load a config, and
  `/cfg.load COM7` answers "No config matching" instead of reading the
  device.
- **`/port.connect <name>` beside an open port switches to it**: the
  open port closes, then the named one opens, with its banners, title
  and on-connect commands; the open port's own name only re-applies the
  settings, and a name that will not open leaves the port closed with
  the reason. Behavior changed: it used to change nothing and print
  nothing. While `/port.connect timeout=` waits, its words show in the
  TUI prompt's ghost text instead of as a line in the pane.

### Sharing ports with `--serve` (prototype)

- **`termapy --serve PORT[=TCPPORT] ... --listen HOST`** puts each named
  port on its own TCP port, 2217 and up, for another computer to open as
  `rfc2217://host:port`, with its baud rate, frame, DTR, RTS and break
  carried across. It serves one client per port, reopens a port that is
  unplugged or resets, drops a client that vanished, and `--detach`
  starts it in the background. Ports open as a session opens them, so
  `TERMAPY_ALLOWED_PORTS` and serial-number names apply, and `--serve
  DEMO` needs no hardware. It loads none of the command system and
  listens in about 0.3 s.
- **`--listen` names the address, and termapy never guesses one**: a
  machine has several (Wi-Fi, Ethernet, a VPN, a WSL or Hyper-V
  adapter), and there is no login. Without `--listen`, `--serve` lists
  this machine's addresses, `localhost` (this machine only) first and
  the default route's marked, with an example built from the ports
  named; a bare `--serve` lists the serial ports to share. A host name
  listens on every address it names, so `rfc2217://localhost` opens at
  once on Windows.
- **`serve` is a session kind**: `/app.kill serve` and
  `termapy --kill serve` stop every port server, and `--alive` and
  `/app.alive` gain an ADDRESS column showing where a `--serve` or
  `--web` server answers and who is on each port. Behavior changed:
  `/app.kill` and `--kill` take a kind as a target, and pick a config
  named like a kind too; the JSON records gain `address` and `clients`.

### Network ports: typed, tested and honest

- **Network Port... in the port dialogs**: Select Serial Port and the
  New Config wizard swap the port list for a field that takes an
  `rfc2217://host:port` or `socket://host:port` URL. **Test** opens the
  port and closes it again to see that it answers, and **Use** takes it
  as a picked port. A port a `termapy --serve` on this machine shares is
  already a row, by its URL. Behavior changed: the picker opens even
  when the machine has one port, where it picked that port without
  asking.
- **`/port.test <port>`** opens a port with the session's settings and
  closes it again, in any frontend, answering with how long the open
  took; it refuses the port the session has open. An open sets DTR and
  RTS, which can reset a board at the far end.
- **A `socket://` port refuses what it cannot carry**: it carries bytes
  and nothing else, so `/port.baud_rate`, `byte_size`, `parity`,
  `stop_bits`, `flow_control`, `mode`, `dtr`, `rts`, `cts`, `dsr`, `ri`,
  `cd` and `break` refuse there with the reason, where they reported a
  change that never reached the device. With no port open a bare query
  still answers the config's value, and a button showing one reads `-`.
  On any network port, `/proto.send` refuses an inline `~Nms` delay, a
  timing no network keeps. `rfc2217://` carries the settings and lines.
  Behavior changed: those commands no longer succeed on a `socket://`
  port.
- **A network port's failures in plain words**: `Nothing answers at
  localhost:2217: no server listens there`, `The server at host:2217 did
  not take the connection: busy with another client, or not an RFC 2217
  server` and `The connection to host:2217 closed: the server stopped or
  the network dropped it`, where pyserial named its internals. A URL
  with no port (`socket://localhost`) is refused before it opens:
  `Invalid port: socket://localhost (a network port is
  scheme://host:port)`.

### One-shots and command-line flags

- **`-e` takes the rest of the line**: `termapy -e /help term.eol` and
  `-e "/help term.eol"` are the same command, and quotes are needed only
  when the command's own spacing matters or the shell would expand
  something. Every word after `-e` belongs to the command, so termapy's
  flags go before it. Still refused: a second `-e` and a line break;
  new: `-e` with nothing after it.
- **A one-shot opens the port only when its command needs it**:
  `termapy my_cfg -e /port.list` with the board unplugged now answers.
  A device line, a command that needs a connection, and the six that
  use the port by their arguments (`/proto.send`, `/proto.crc.find`,
  `/proto.crc.reverse`, `/profile.load cmd=`, `/cap.poll`,
  `/var.capture`) connect first and fail as before; `--run` still
  connects first.
- **`--json` before `-e` is the command's `--json`**, so both
  spellings print the same envelope, and a bare device line comes back
  as the envelope of the exchange. The envelope is the whole answer: a
  one-shot's device line no longer prints its `{"cmd": ...}` request
  echo before it, and in the TUI a `--json` or `--silent` command no
  longer prints its linked lines beside it. Behavior changed: no request
  echo in a `-e` one-shot.
- **`--help` groups the flags by job** (Start a Session, Run One Thing
  and Exit, Settings, Ask About the Machine, Running Termapys), and the
  common flags have short forms: `-p -w -i -u`, `-j`, `-V` for
  `--version`, `-q -v`, `-c -r -d`. A flag with an in-app twin says
  which (`--ports` is `/port.list` without a session). Behavior removed:
  `--chips` and `--chips=PATTERN`; `-e /port.chip.list {pattern}` gives
  the same table. Behavior changed: `/port.chip.list --json` records
  carry `vid` and `pid` as numbers, as the flag's did.

### Quick configs, new configs and names

- **A quick config is a config**: launched inside a project it lives in
  the project's `termapy_cfg/`, else in the user folder, and it is named
  for the port's short name, so every spelling reaches one config and
  the picker and `/cfg.list` list it. A port picked in the title bar of
  a quick session opens that port's own quick config, and a quick
  config ships with the Proto button off. Behavior changed: inside a
  project, `termapy COM7` now creates `termapy_cfg/quick-COM7/` there;
  on Linux and macOS the config is `quick-ttyUSB0`, not
  `quick-dev-ttyUSB0`; a bare start never auto-loads a quick config or
  shows one in its picker.
- **A new config is made one way, and `--demo` keeps the demo**: a
  config made with the New Config dialog's Connect writes what
  `/cfg.new` writes for the same port, and the dialog gains a Baud Rate
  heading and a Custom Rate... toggle. Behavior changed: dialog configs
  reconnect at the next start; `--demo` no longer rewrites the demo
  config and its files at each launch, so a setting saved there stays,
  and `/demo.force` is the one reset. A later `--demo` still adds files
  a newer termapy ships.
- **No config takes a name an OS refuses**, on every OS, case ignored:
  `CON`, `PRN`, `AUX`, `NUL`, `CONIN$`, `CONOUT$`, `COM0`-`COM9` and
  `LPT0`-`LPT9` with any extension, the characters `< > : " | ? *`, and
  a trailing dot, so a config made on Linux checks out on Windows.
  `/cfg.new`, `--new`, the wizard, Save As, `/cfg.rename` and the
  data-file renames refuse them; a config made before still opens.
  Behavior removed: a config named for a device, possible only on Linux
  or macOS before this release, is no longer listed or opened; rename
  its folder and file by hand.

### Data folders and `/cfg.info`

- **Every data folder has the same file commands**: `/sym`, `/dev`,
  `/dev.lib`, `/proto.viz` (new) and `/firmware` gain `.list`,
  `.explore`, `.show`, `.dump`, `.rename` and `.delete`, as `/run` has,
  plus `/edit.viz` and `/edit.firmware`. `/dev.list` stays the loaded
  devices, `/dev.delete <part>` removes a part and reloads them, and a
  click on a `/sym.list` row loads that table. Renamed, for the shipped
  firmware catalog: `/firmware.list` -> `/firmware.lib` (bare
  `/firmware` still lists it), `/firmware.show` -> `/firmware.lib.show`,
  `/firmware.dump` -> `/firmware.lib.dump`. Behavior changed:
  `/firmware.list`, `.show` and `.dump` now work on the config's own
  `firmware/` folder.
- **`/cfg.info` links its files and answers data**: in the TUI every
  file in its tree is a link, the root lists every file but dotfiles,
  and `/plugin.list` gains the EDIT link `/run.list` has. A click on a
  file no command shows prints it with `/cfg.file`, or over 10 KB opens
  it in the system viewer with the new `/cfg.file --display`, and
  Escape (Ctrl+C in the CLI) stops a long print. Behavior changed:
  `/cfg.info --json` answers the files by folder as data, with empty
  `output_lines`, where it carried the drawn tree, and the tree shows at
  quiet.

### Renamed commands

- **`/tui`, `/cli` and `/vt100` are `/app.tui`, `/app.cli` and
  `/app.vt100`**, one command each in every frontend, and
  `/cli.completion` is `/term.completion`; the TUI answers it with the
  gate instead of "Unknown command". `/term.completion off` keeps the
  CLI prompt working without suggestions, where it took no keys on
  Windows.
- **`/raw` is `/term.raw`**, beside `/term.send`. For these renames and
  the `/firmware` catalog's, a config's command lines (on-connect keys,
  custom buttons) are rewritten when it loads; an old spelling in your
  own `.run` file fails with a did-you-mean naming the new one.

### Terminal title and colors

- **The terminal's title follows the session**: the config's title,
  with the port and its settings while connected, in the TUI and the
  interactive CLI, so a terminal tab no longer reads "python". A
  one-shot and MCP leave it alone. `/term.title <text>` sets a session
  title, `auto` returns to the config's, bare shows it. VS Code shows it
  once `terminal.integrated.tabs.title` is `${sequence}`.
- **A configured color is drawn or reported**: `border_color` is read
  by the parser that draws it, so `darkorange` and `lightcoral` no
  longer crash the TUI at start and an unknown color warns and draws
  blue; title-bar buttons too close to the bar's color are shaded away
  from it, so a red bar keeps a visible Disconnected badge. `echo_fmt`
  is checked at load, in the editor, from `/cfg` and by `--check`, so a
  stray closing tag no longer crashes the first echo. A dialog's box
  brightens when it has focus. Behavior removed: Rich-style underscore
  names (`light_blue`, `dark_brown`) warn and draw blue, and `lightgray`
  draws CSS light gray.

### Help and pointers

- **`/help.more`** shows every folded command group on one page, named
  in the landing page's "-- More --" header. The README now covers the
  terminal and ends with a "More, when you need it" table linking each
  group's help page.
- **A `--flag` that names a subcommand points at it**: `/demo --force`
  answers `Unknown flag: --force -- did you mean /demo.force?` before
  the command runs. Behavior changed: it answered `Usage: /demo`.

### ZMODEM (prototype)

- **`/xfer.zmodem.send` and `/xfer.zmodem.recv`** transfer files over
  ZMODEM, tested against lrzsz's `sz` and `rz` in both directions; the
  demo device is a ZMODEM peer (`AT+ZMODEM=SEND`, `AT+ZMODEM=RECV`,
  `zmodem_demo.run`). Marked prototype, new and incomplete: the engine,
  the new `yesterwind-xyzmodem` dependency, is an alpha with no
  mid-transfer recovery. Known issue: a ZMODEM receive can stop with
  `Data subpacket CRC-32 error`, on any OS; nothing from a failed
  receive lands, and the cause is not yet found. XMODEM and YMODEM stay
  as they were, except that a ZMODEM or YMODEM receive lands its files
  only when the transfer succeeds, and a YMODEM sender's file name is
  reduced to its base name.

### Board starters and device code (prototype)

- **Arduino starters, `pico-arduino` and `esp32s3-arduino`**: the same
  boards, commands and buttons as the MicroPython starters, on a C
  monitor that answers the MicroPython one's wire byte for byte
  (`termapy_monitor.c`, also `/firmware.copy monitor` for any C
  device). `/mem.*` works on both, gated by the SDK's memory map, and
  the install line names the attached board's port.
- **`/board.update`** brings a board config made by an older termapy up
  to date: it lists the profile and device-code copies that differ from
  what ships, asks, replaces them, loads the profile and prints the
  `mpremote` line; an MCP agent cannot run it. Behavior changed: a
  config's `profile_path` now loads at connect in the TUI and the CLI
  too, not only under MCP, and MCP reads a bare `profile_path` beside
  the config instead of in the working folder.
- **JSON mode sends ids to a device that takes JSON lines**: with
  `protocol: "ndjson"` in the config, `/term.request on`, a `--json`
  device line and MCP's profile commands send `{"cmd", "args", "id"}`
  and take the reply carrying that id, so a late reply is never taken
  for the next answer; none in time is `No reply with id N`. Board
  configs set it, and `/board.update` adds it. REPL mode and text
  devices are unchanged.
- **The MicroPython monitor reaches `machine` by name**: `machine.freq`,
  `machine.Pin.value 2 1`, `machine.I2C.scan 0`, found by attribute and
  never evaluated as Python. The starters register their commands with
  `@commands.command(name, help)` (a plain dict works too), every
  MicroPython board answers `xmodem recv|send`, and the shipped firmware
  imports only what the runtime provides.

### A repeatable demo

- **The demo device answers the same on every run**: `AT+RND`,
  `AT+RND.CUSTOM` and `AT+RND.CUSTOM.REVEAL` are renamed `AT+PKT`,
  `AT+PKT.CUSTOM` and `AT+PKT.CUSTOM.REVEAL`, and cycle through fixed
  packets, so the CRC tour finds the algorithm and reverses the poly
  every time. Every shipped demo script runs clean, and the demo folder
  gets every file termapy ships. Behavior changed: the old names answer
  `ERROR: Unknown command`, and the temperature and GPS readings repeat
  a fixed sequence; a demo folder made before keeps its old
  `crc_tour.run` until `/demo.force`.

### Fences for agents and browsers

- **An MCP client never leaves a command your session runs unasked**:
  `/cfg` refuses it `on_connect_cmd`, `tui_on_connect_cmd` and
  `cli_on_connect_cmd`, naming `mcp_on_connect_cmd`, which stays the
  client's; no capture or `/profile.save` writes a `.cfg`; and an append
  outside the config's folder is refused as a replace is, whatever
  `TERMAPY_MCP_FS_UNCONFINED` says. Behavior removed: an MCP client
  setting those three keys, appending outside the config's folder, and
  writing a `.cfg`.
- **A `--web` session served to the network is confined to the config
  folder**, as an MCP server is; on a loopback address it keeps
  host-wide paths, and `TERMAPY_WEB_FS_UNCONFINED=1` in the server's
  shell lifts it. The banner lists the confinement, and the refusal
  names both opt-ins. Behavior removed: a network-served `--web` session
  reading or writing outside the config folder without the opt-in.

### Dependencies, startup and platforms

- **The editors highlight with Pygments, and tree-sitter is gone**: the
  config, proto and script editors share one theme that matches
  `/cfg.show`, a `.run` script is colored by termapy's own grammar, and
  `true` and `false` color apart. Core termapy has no compiled
  dependency left and runs on the free-threaded 3.14 and 3.15 builds
  with the GIL off (the MCP extra excepted on Windows).
- **Faster one-shots**: a library only one command needs (the
  file-transfer engines, the board tables) loads when that command
  runs, taking an idle `--cli --demo -e /print hi` from 676 to 505 ms.
- **pyserial at its unreleased upstream master**: `rfc2217://` ports no
  longer call Python's deprecated thread methods, custom baud rates use
  the right constants on more Linux architectures, macOS no longer waits
  forever draining a PTY, and `spy://` gains `rawlog=` and `log=`.
  Behavior changed: on Linux and macOS an open no longer clears the
  input buffer, so bytes a device sent before the port opened arrive.

### Smaller fixes

- **A paste runs past a failing line**, as a `.run` script does; only a
  stop (Escape, an `/expect` timeout, a `/confirm` cancel, `/stop`) ends
  the rest. Behavior removed: a paste of device lines into a closed port
  answered `Not connected.` once and stopped; it now refuses each line.
  `/run.last` still stops at its first failure.
- **`/proto.crc.find cmd=` and `/proto.crc.reverse cmd=` drain stale
  input first**: after any typed device command the captured frame led
  with that command's reply, and find answered "No matches found."
- **The title bar fits long port names**: the port button grows with
  its label instead of keeping its first width, which cut the baud rate
  off a long macOS name, and the config title gives way in a narrow
  window so the port and connection buttons stay on screen. On macOS and
  Linux, `/port.connect demo 9600` beside an open DEMO applies the baud
  instead of closing and reopening it.
- **`/confirm`, Stop bars, key pages and `/log.fingerprint`**: a stop
  pressed after a `/confirm` is asked but before its dialog shows now
  releases it; the script and capture Stop bars no longer turn on
  buttons a rule hides; a config key's help page with no config loaded
  no longer names a file to save to; `/log.fingerprint` keeps a space
  after a long key.

- **`/ping` times the round trip to the reply's first byte**: it stopped
  the clock only after the frame gap's silence, so every time it
  reported was about 50 ms high. Behavior changed: `/ping`'s times drop
  by the frame gap (`proto_frame_gap_ms`).
- **`/mem` and typed profile requests keep a reply's tail**: a chunk
  that arrived just after the frame gap was dropped, and the read
  waiting for the rest of the reply never saw it.

### Plugin API changes

- **`ctx.fs.guard_file_write`**, renamed from `guard_replace`, also
  refuses a write that would make a config file, and capture commands
  ask it for an append too. Behavior changed: `guard_replace` is gone; a
  demo folder made before keeps a `plugin/traffic.py` that calls it
  until `/demo.force`.
- **`Command(uses_port=True)`** declares a command whose use of the
  port depends on its arguments (`cmd=` sends, `bin=` does not): a
  one-shot opens the port first, and `/help` shows a hedged
  `serial_connected` row. It is the one license for a handler's own
  `Not connected.` refusal.
- **`ctx.serial.wait_for_data`** works in the CLI and under MCP: only
  the TUI had wired it, and elsewhere it always answered that no data
  had come.
- **Two session-state capabilities**, `port_settings` and
  `local_timing`, with the profiles `CapabilitySet.PORT_SETTINGS` and
  `SERIAL_LINES`, for a command that needs a port's settings and lines,
  or a port that keeps timing.
- **`serial_engine.classify_serial_error`**, published (it was private),
  words a port's open failure as a connect does, a network port's in
  plain words.

## 0.81.0 (2026-11-13)

A list of the ports termapy may open, meant for MCP registrations; a
port that shows which termapy session holds it; sessions you can list
and ask to leave; `--web` serving the TUI to other computers behind the
capability gate; help pages for capabilities and for scripts; and ages
and durations in a shorter spelling.

### Ports and sessions

- **`TERMAPY_ALLOWED_PORTS` limits the ports termapy opens and lists**:
  one regex, `|` between alternatives, matched whole against a port's
  name or its USB serial number, so a port allowed by name opens by its
  serial number and the reverse. Unset, a person's TUI or CLI opens any
  port and an MCP server opens and lists none, so an MCP registration
  needs it set. `DEMO` and `loop://` are always allowed; a network port
  opens only when an alternative spells its endpoint out exactly.
- **A port's name is colored by the termapy session holding it**: green
  when this session has it open, yellow when another does, in
  `/port.list`, the port picker, `/port.usb`, and `--usb` and `--ports`
  at a terminal. Only termapy sessions are seen, read from the
  breadcrumbs they leave, so no port is opened to find out. Behavior
  changed: a port record's `in_use` is null when nothing checked it,
  where a listing used to say false.
- **`/app.alive` and `termapy --alive`** list the running sessions with
  their config, open port and its settings, session log, version and the
  program that started them. `/app.running` is renamed.
- **`/app.kill` and `--kill` ask a session to leave** instead of ending
  its process: the TUI restores its terminal, the CLI ends its prompt or
  script, an MCP server tears down. A session still running after
  `timeout=` (default `3s`) is named with the command that ends it.
  Targets gain a PID and `me`; `-y` / `--yes` answers the command line's
  questions. Behavior removed: `--kill` no longer ends every picked
  session.
- **`--ports PATTERN` and `--chips PATTERN` filter with one pattern over
  every column**, as every list filter does; `--chips 0403` lists the
  FTDI chips. Behavior removed: `--vid`, `--pid`, `--mfg` and `--sn`;
  `--json | jq` covers anything finer.
- **`/port.usb` and `termapy --usb` pick out the serial-port rows**,
  cyan with their `-> COMx` in bold green at a terminal; piped output
  and the JSON are unchanged.

### The web TUI

- **`--web [[HOST:]PORT]` is the one web flag**: bare serves
  `localhost:8000`, digits alone are a port, and a network address
  (`--web 192.168.1.50`) serves the TUI to other computers; off
  localhost the banner says there is no login. Behavior removed:
  `--web-port`; `--web 9000` replaces it.
- **A browser tab has no console and no desktop**: `/cli`, `/vt100` and
  `/demo.vt100` fail at the gate instead of ending the page, and the
  five places that opened a file on the serving machine (`/cfg.info
  --display`, the Help button and palette entry, the newest-file palette
  entries, the proto-debug Log button) go through the gate too.
  `TERMAPY_GUI=1` grants the desktop when the browser is on it. Behavior
  changed: the config picker's Explore button is disabled with a tooltip
  rather than hidden.

### MCP

- **The machine beyond the allowed devices is opt-in**: an MCP server
  started without `TERMAPY_MCP_HOST_INFO=1` draws only the USB branches
  that lead to an allowed port, names a port's holder "another program",
  and refuses `/port.usb`, `/app.alive` and `/log.fingerprint`.
  Behavior removed: those three answered any agent before.

### Help

- **Capabilities explain themselves**: `/help capability` lists every
  restrictive capability, `/help <capability>` says who provides it,
  whether this session has it and which commands need it, and the
  gate's refusal names the one that is missing. A command page shows
  REQUIRED CAPABILITIES only when one is missing and ends with a link to
  its `--verbose` form.
- **The landscape lists scripts as `/run.list`'s table**, each row with
  an EDIT link and the script's title, the first comment line of the
  file; `/run.list` and the Run picker show the same TITLE column, and a
  new script's template opens with one. Every demo script and protocol
  file now starts with its title.

### Listings and times

- **Ages and durations are spelled compactly**, in every listing and
  message: `10m ago`, `34h ago`, `3d ago`, `6w ago`, `13mo ago`,
  `2y ago` in the UPDATED column of `/run.list`, `/cfg.list`,
  `/proto.list` and the pickers, and `1.5m`, `2h`, `3d` for an elapsed
  time or a timeout, where they read `10 min ago`, `1.5min`, `2hr`. A
  unit is used only once two of it have elapsed, so no age reads "1" of
  anything (`34h ago`, never `1 day ago`), and `just now` under 45 s
  stays. A zero duration reads `<1us`. The spelling is frist's compact
  style; frist 0.23 is the floor.

## 0.80.0 (2026-11-11)

Control keys, transmit pacing and an end to the byte loss in long sends
at high baud; `termapy PORT` to open a port with no setup; help pages
that show a command's live state and the config keys it uses; typed
JSON answers for agents; and an MCP server that finds its project's
config by itself and stays inside it.

### Talking to the device

- **Ctrl+C, Ctrl+D, Ctrl+Z and Escape reach the device** when the prompt
  has nothing to act on: Ctrl+C copies a selection or sends Ctrl-C,
  Ctrl+D deletes or, on an empty prompt, sends Ctrl-D, and Ctrl+Z on an
  empty prompt sends Ctrl-Z. `/term.ctrl <key>` sends any control
  character from a script, a button or an MCP agent, so any of them can
  interrupt a running MicroPython program.
- **Transmit pacing** for a device that drops bytes arriving back to
  back, as in TeraTerm: `tx_char_delay_ms` hands each character to the
  driver on its own, that many ms apart, and `tx_line_delay_ms` waits
  after each line. Both are 0 (off) by default.
- **A large send reaches the driver in 192-byte pieces** (`tx_chunking`,
  on by default). Measured on an FT232R, a 2 MB stream above 460800
  baud lost 20 to 120 lines a run when written 4 KB at a time, and none
  in 27 runs in 192-byte pieces; on a heavily loaded machine a few lines
  can still drop at 921600. Set it to false to send each write whole.
- **JSON from the device is laid out for a person**: a received JSON
  object or array is indented and, with color on, highlighted in the
  TUI and an interactive CLI, and passed through as one line to a pipe.
  The `json_fmt` section (`highlight`, `indent` 0, 2 or 4) replaces
  `json_style`, which existing configs migrate; `/term.json_fmt` shows
  and sets it for the session.
- **`/expect fail=<text>`** ends the wait as soon as an error reply
  arrives, instead of waiting out the timeout, and stops a script as a
  timeout does.
- **`/port.connect timeout=<dur>`** keeps retrying the open, so a script
  can wait for a board that is rebooting or being plugged in. `msg=`
  says what the wait is for, here and on `/delay`.
- **`--vt100` writes the session log**: passthrough now runs on the same
  serial engine as every other frontend.

### Opening ports and configs

- **Quick open**: `termapy PORT [SETTING ...]` opens a port by name, USB
  serial number or URL with a config of its own (`quick-<port>`, in the
  OS user folder, never the project), so its log, history and captures
  have a home and its settings are kept for the next open.
- **A config load ends where a fresh start on it would**, in every
  frontend. Behavior changed: user variables, `/env.set` values and
  other session state no longer carry over from the config you came
  from.
- **The Cfg picker and `/cfg.list` show the device** a config's port
  names, not the USB serial number written in the file.
- **Find in the config editor**: Ctrl+F (Alt+F in VS Code).
- **`/run.last`** lists the lines typed at the prompt and replays the
  last N.
- **Paste a transcript** copied from the output pane and only its
  commands run; the output between them is skipped.
- **`$(PORT.NAME)` and the other `PORT.*` variables** describe the open
  port, so a config that connects by serial number can name it; every
  data folder has its `CFG.<NAME>_DIR`, including the new `SYM`, `DEV`,
  `LIB` and `FIRMWARE`. A `$(NAME)` that names nothing warns.
- Files you write (`.run`, `.cfg`, `.pro`, profiles) may start with a
  UTF-8 byte-order mark; it no longer breaks the first line.

### 0.80.0 Help

- **`/help <cmd>` ends with a CONFIG section**: the config keys the
  command uses, their live values and how it uses each. `/help <key>`
  is a page of its own: the key's meaning, value, file and the commands
  that use it.
- **A CURRENT STATE section** shows what a setting command reports, run
  live when the page opens.
- **A family says what it is for** at the top of its page and of its
  subcommand list, which is now a table.
- **The shared words have pages**: `/help cycle`, `/help json` and the
  rest, all listed by `/help.idioms`, and every link's tooltip leads
  with the definition of what it names.
- A command list no longer prints each row's maturity level: a name not
  yet stable is italic, with its level in the tooltip.

### Output levels and JSON

- **`.json` is a per-call suffix**, as `.quiet` is: `/cmd.json` answers
  as `/cmd --json` does, and combines with a level in either order.
- **`--quiet` and `.quiet` show a command's table or status page**; they
  printed nothing before.
- **Connect and disconnect banners follow the command's output level**,
  and under `--json` they go into the envelope.
- **Values are typed for agents**: under `--json` and MCP a switch is
  `true`, a count is `42`, never the text `"on"` or `"42"`. A person sees
  the same text as before. Behavior changed for a `--json` or MCP
  caller that compared the text.
- **`/term.traffic`** shows live TX and RX byte counts on the TUI's
  bottom bar, and `/term.info` reports them in every frontend. It replaces the example traffic plugin.
- Bare `/var` is a table of every variable.

### 0.80.0 MCP

- **A server finds its project's config by rule**: the command line
  first (`--cfg-dir`, `TERMAPY_CFG_DIR`, a config named by its path),
  then `./termapy_cfg`, `./src/termapy_cfg` or `./source/termapy_cfg`
  under the project, never the OS config folder. help/mcp-server.md has
  the whole rule.
- **An agent may load any config in the project.** Behavior removed:
  `termapy --mcp left` no longer pins the server to `left`; it is where
  the server starts.
- **An agent never reaches a shell, never renames or deletes a file, and
  never writes into `plugin/` or `viz/` or outside the config's folder**,
  whatever flags are set.
- **The MCP session log is the same kind of file as the TUI's**:
  `<cfg>.mcp.log` beside `<cfg>.log`, with timestamps and the same line
  markers. `/log.list`, `/log.show` and `/log.dump` reach either log.
  Behavior removed: `/mcp.log`, `/mcp.log.dump`, `/mcp.log.path`.
- A `spy://` traffic log is written in the config's `cap/` folder.

### Dev boards (prototype)

- The MicroPython monitor never blocks, so a project can run its own
  loop, and the board samples run on asyncio.
- The Raspberry Pi Pico answers the MEM commands too.

### Diagnostics

- **A diagnostic log**, one file per process in the config root's `log/`
  folder, records termapy's own errors with their tracebacks; an error
  line names the file. `/log.diag` shows it.
- `scripts/throughput.py`, in the repository, measures what termapy
  receives intact, and help/ports.md says how fast that is.

### Other fixes

- `/term.color off` drops every color, termapy's own included, as
  `--no-color` does.
- `/os` fails on a nonzero exit code, and stops a script there.
  Behavior changed: a script that went on past a failing `/os` stops.
- A typed baud rate must be a standard one unless asked for as custom
  (`custom=true`, or `custom_baud` in a config); a typo such as `11520`
  used to be taken silently.
- `/search` no longer fails when a profile with device commands is
  loaded.
- The status bar and quick commands no longer flicker the screen, and
  the bottom bar can no longer stay greyed, answering Busy, after a
  fast command.
- A pasted line waits while on-connect commands, or a script the paste
  did not start, are running, so a pasted `/port.connect` no longer lets
  the next line reach the device ahead of the on-connect setup.
- Rename and Delete keep the Run and Proto pickers open.
- With `eol_markers` on, the echo shows its marker instead of raw codes,
  and `/expect.regex match=^OK$` matches.
- tree-sitter is held below 0.26.1, which crashed the config editor on
  Windows.

### Removed and renamed

- The thirteen old command names that forwarded to their new ones
  (`/echo`, `/color`, `/ver`, `/clr` and the rest) and `/run.legacy`
  are gone; an old name answers with the closest real one.
- `/ping` prints each round trip's time; the reply's text moved to
  `/ping.verbose`, and `/ping.quiet` prints the summary alone.
- The `/ss.svg.silent` command and its alias `/ss.svg.quiet` are gone.
  `/ss.svg.silent` now means `/ss.svg` at the silent level, which saves
  without a word. Behavior removed: the fixed-name screenshot that
  replaced the last one.

### For plugin authors

- A handler that returns no `CmdResult` fails, naming the command; it
  used to read as an empty success.
- A command declares the config keys it uses, `Command(cfg={...})`,
  that it reports state, `Command(state=True)`, and what a family is
  for, `Command(intro=...)`; `/help` renders each.

## 0.79.0 (2026-10-31)

Starter projects for dev boards, with the device-side firmware they run;
symbols, types and constants read from a build's ELF; output you can
click; a terminal that pastes, selects and logs the way a TeraTerm user
expects; and `termapy --kill` for the sessions an editor started and
forgot.

### Dev boards and device firmware

Both families are new and marked **prototype**: they may change in any
release.

- **`/board` and `termapy --board BOARD`** set up a starter project for an
  attached dev board: a config that finds the board by its USB serial
  number, a device profile holding every command it answers, and the
  firmware to load on it, so a new board answers the REPL and an MCP
  agent on day one. Two boards so far, the Raspberry Pi Pico and the
  ESP32-S3 DevKitC-1; `/board.list` names them. The S3 also answers the
  MEM wire spec, and its `led` sets each of red, green and blue.
- **`/firmware`** ships termapy's device-side reference sources in the
  wheel: `termapy_json`, which replies in a JSON-RPC 2.0 envelope
  (`{"result": ..., "id": N}`, or an error), and the MEM module, which now
  takes the platform's memory map (below). `/firmware.copy` writes a
  module's whole kit into the config's folder. The shipped sources are
  plain ASCII.

### Symbols and memory from the build

The `/sym`, `/mem` and `/dev` families are marked **preview**: they work,
and may change in any release.

- **`/sym.import` reads a build's ELF**: its symbols, with C types from the
  debug info. Constants come from the build too, and a pointer constant
  names the block it points at.
- **`/mem` honors each name's size and access**, `/mem.write` takes a value
  at a name, and every `/mem` command follows the output level
  (quiet, normal, verbose).
- **`/dev.regs`** lists a device's registers from its device file, with
  hazards flagged. `/dev.list` and `/dev.lib` answer with the same table
  as every other list.
- The demo ships a device file, so its `CONSOLE` alias works out of the
  box.

### A terminal for daily use

- **A paste of several lines sends every line**, each as if typed (a line
  starting with `/` runs as a command), 10 ms apart as TeraTerm does
  (`multiline_paste_delay_ms`). Escape stops a long paste, a failed line
  stops the rest, and `multiline_paste` set to false pastes only the first
  line, as before.
- **The output pane selects and copies**: drag with the mouse or extend
  with Shift and the arrow keys, Ctrl+C copies, Ctrl+A selects all.
  Ctrl+T saves the pane's whole text. Ctrl+A also selects all in the
  config, script and proto editors.
- **`/log.stop` and `/log.start`** pause and resume the session log, with
  a `Log Stopped` and a `Log Started` line at the ends of the gap.
  `/log.delete` leaves the log stopped until `/log.start` begins a new
  one, and a delete Windows refuses (another termapy has the file open)
  changes nothing. The log also follows a config switch now.
- **`custom_buttons_side`** puts the custom buttons in a column on the
  left or right of the output.
- `/run --echo` shows each line of a script as it runs, and `echo_fmt` now
  governs directive lines too.
- Fixes: the port picker is as wide as its table and its rows never wrap;
  the two prompt dialogs have an OK button; Quick Setup counts the port
  list, not the hardware; the proto debug screen's three lists behave
  alike and its number fields refuse what they cannot read.

### Help, maturity and did-you-mean

- **`/help` folds the commands by group**: the terminal commands in full,
  the others one line per group. `/help.group <name>` expands a group,
  and answers as a table.
- **Every command says how settled it is**: stable (covered by the
  compatibility promise), preview (works, may change) or prototype (new,
  may change or go). It shows on each help page, in every listing and in
  the MCP catalog, and the first use of a prototype family in a session
  says so. The README has a Feature status table.
- **A mistyped name gets a did-you-mean** wherever you type a name from
  memory, and in the TUI the suggestions are clickable.

### Ports: PRODUCT, names and chips

- **A PRODUCT column** in `--ports`, `/port.list` and the port picker shows
  the name each device reports for itself (`MPLAB PICkit 5`, `FT230X
  Basic UART`), now read on Windows too; `--json` carries it as `product`.
- **A port name matches the port the system would open**: `com3` is
  `COM3` on Windows, and a `/dev/serial/by-id` link is its device on Linux
  and macOS. A config's `com3` used to connect but read as unplugged
  everywhere else.
- A config that names its port by serial number loads like one that names
  a COM port, without the port picker, and the title's port tooltips show
  the device as the port and the serial number as the serial number.
- The USB chip table names each part from its vendor's own source, and
  04D8:9036 is the MPLAB PICkit 5's serial port.
- `--watch` widens its columns to fit long chip names instead of pushing
  the rest of the row out of line.
- Display labels on label/value pages are Title Case (`Baud Rate`,
  `USB Speed`), and the serial number reads `Serial #` everywhere.

### Stopping leftover sessions

- Every running termapy leaves a breadcrumb in the app folder (`running/`).
  **`termapy --kill`** lists them, and with a target stops them after a
  yes: `all`, `others`, a port (`COM4`) or a config name. Use it for a
  clean system before an update, when an editor's forgotten MCP server
  still holds a port and `termapy.exe`.
- Inside termapy, **`/app.running`** lists the sessions and
  **`/app.kill`** stops them: `others` is every session but yours, `all`
  includes yours, which goes last, through `/exit`. Not over MCP: an
  agent cannot end your sessions. `/app.list` shows the `running/` folder
  with its session count.

### Configs and the command line

- Every config file is written in one order, grouped by what its keys
  set; existing configs are migrated when they load.
- A custom `cmd_prefix` reaches every TUI button and link: nineteen of
  them sent their command to the device under a prefix such as `!`.
- A `-e` one-shot with no config prints only its command's output,
  without the welcome banner.

### Clickable lists in the TUI

- The names in `/cfg.list`, `/run.list` and `/proto.list` are underlined
  links in the TUI: click a config to load it, a script or a protocol test
  to run it. A click runs exactly what you would type, so the command shows
  in the output and goes into your history. The CLI, MCP and the session
  log print the same text as before.
- In help, every command name is a link to its help page: the `/help`
  list, a page's SUBCOMMANDS and SEE ALSO, the `/help <term>` matches and
  `/help.plugin`. Browsing the commands is clicking through them. The
  CLI, MCP and the log show help exactly as before, colors included.
- On a command's own help page, its name under NAME and SYNOPSIS puts the
  command in the input line followed by a space, with the cursor after it
  and nothing selected, so you type its arguments straight away; Enter
  runs it. The prompt no longer selects what you typed when focus comes
  back to it (after a click or a closed dialog), so a key never erases it. The
  bare line does what the button does: in `/help run`, click "Run picker"
  to open the Run picker, or `/run.list` to list the scripts. Nothing on a
  page runs by accident: a click there opens a page, a picker or a list,
  so `/help cap.delete` cannot delete your captures.
- `/help cfg`, `/help run` and `/help proto` end with your configs,
  scripts or protocol tests: the table `/cfg.list`, `/run.list` and
  `/proto.list` print, indented under the page's other sections, so a click
  on a config loads it and on a script runs it. `/help ss`, `/help cap`
  and `/help log` do the same for screenshots, captures and the session
  log, where a click opens the file in the system viewer. A page shows the
  newest ten and links the rest (`... 204 more: /ss.list`). `/cfg.help`,
  `/run.help` and `/proto.help` show the same page; they used to add a tree
  of file names that plain `/help` lacked. A plugin gets the same for its
  own list by declaring `help_list="list"` on its command.
- `.show` takes a file name: `/ss.show shot.svg` opens that screenshot,
  as `.dump` already took one for printing; bare `.show` still opens the
  newest.
  Every folder list (`/ss.list`, `/cap.list`, `/plugin.list`,
  `/run.profile.list`) links each name to it, so a click opens that file.
- New `/log.list`: the session log as a one-row list (name, size, age),
  what `/help log` ends with.
- File sizes in a column line up on their units: a byte count reads
  `354  B`, its `B` under the `B` of `2.3 KB`, in every file list, the
  pickers and `/cfg.info`. Prose such as capture progress keeps `354 B`.
- Rest the mouse on a link to see what a click does before you click:
  `Click to run: /cfg.load bench`, or `Click to fill the input: /run` for
  a name that waits for Enter. A link from long ago says it has expired.
- Behind it, any list can make a column clickable (`Column(run=...)` or
  `prefill=`, which puts the command in the input line instead of running
  it), and help builds its rows from styled pieces, so more lists and help
  sections can follow without new plumbing.

### One load report

- Loading a config now reports one table of what it loaded, in place of
  the separate plugin, symbol and device lines (in the session log, and on
  screen with `quiet_start` off; see below): a row per plugin file,
  symbol table and device file, with its layer (`global` or the config),
  its file, a count and what it registered. A plugin row names its file
  and lists its commands, transforms, directives, converters and hooks in
  words (the `~` `@` `=` sigils are gone); a symbol row names the build
  and how many symbols are typed, and says STALE when the map moved; a
  device row names the library part a reference file placed. A file that
  failed is a row with its error, and is still reported where it failed.
- **`/cfg.loaded`** shows the table again, and `--json` and MCP get the
  same rows as data, each with the file's full `path` beside the
  layer-relative `file`. Under MCP the profile auto-loaded on connect is a
  row too, until the disconnect.
- A config switch no longer prints `Unloaded N plugin(s): ...`; the new
  table is the new state. `--run` and `--exec` print no table, as they
  printed no load lines.
- **The TUI's session log now has the startup in it.** The log used to
  open after the config had loaded, so what startup printed never
  reached the log; a config switch did. A new lifecycle event,
  **`on_app_prestart`**, fires once before `on_app_start` in every
  frontend, after the frontend's own pre-start work, and the TUI opens
  its log there. The script placeholders `{starttime}` and `{elapsed}`
  now count from there too, the start of the session, not from after the
  config's plugins and symbols loaded. The event is for built-ins: a
  folder plugin loads after it fires, so a folder plugin's
  `on_app_prestart` is skipped with a warning instead of never running.

### A quiet startup

- **New config key `quiet_start`, on by default.** Startup shows
  `Connected: COM3`, the config's symbol table and device files by full
  path (`Symbols: C:\...\sym\board.symbols.json`, `Device:  ...`;
  clickable in the TUI), and anything that went wrong; the detail goes to
  the session log, one click away on the Log button: the load table, the full
  connect line (settings and DTR/RTS/CTS/DSR/RI/CD) and which device a
  port spec resolved to. A failed plugin, device file or symbol table, a
  stale symbol table and a config warning still print on screen. Set
  `quiet_start` to `false` for the full startup. The CLI keeps no log, so
  there the detail is `/cfg.loaded` and `/port.info`.
- The VS Code key tip still shows once per run, first on screen, whatever
  `quiet_start` says, and now all of it is in the session log. It used to
  be written before the log opened, so even its one-line note was lost.
- **Every `Session Start` now has a `Session End`**, in the TUI's log and
  in MCP's `mcp/session.log`, which had neither marker before: the end is
  written at exit, after the `Disconnected` line, and in the old config's
  log when a switch moves the session to another file, which then starts
  with its own `Session Start`. A start with no end is a session that did
  not end cleanly.

### `/help` takes a command as you type it

- `/help /cfg.load` now shows `/cfg.load`'s page instead of "No command
  matches". The prefix stripped is the config's own `cmd_prefix`, not a
  hard-coded `/`, and a device command whose name starts with the prefix
  (`$GPGGA` under a `$` prefix) is still found as written. `/help.dev`
  does the same, and `/help /` is the landscape.

### The reference MEM module takes the platform's memory map

- `examples/firmware/termapy_mem.c` no longer carries a hard-coded region
  table. The platform hands its memory map to `TermapyMem_Init` with the
  other ops: a table of `TermapyMem_Region` (`name`, `start`, `size`,
  `writable`). The module checks every `MEM.R` against it, and every
  `MEM.W` and `MEM.M` against its writable regions, before a byte op runs:
  a range outside the map, across two regions, or a write to a read-only
  region answers `ERR range` as the whole reply, and a refused `MEM.M`
  never takes the lock. `TermapyMem_DirectRead/Write` are now pure
  width-aware movers. An empty map refuses every address.
- `MEM.INFO` reports the map: a `regions` array after `modify`, each
  `{"name", "start", "size", "w"}`. It is optional for the host, which
  stores it with the rest of the record; the demo device reports its
  windows the same way.
- The configuration knobs moved to `termapy_mem.h`: `TERMAPY_MEM_MAX_BLOCK`,
  `TERMAPY_MEM_ADDRESS_BITS`, and the new `TERMAPY_MEM_ROW_BYTES` (bytes per
  `MEM.R` row, default 16), each refusing an impossible value with an
  `#error`. `TERMAPY_MEM_LINE_SIZE` is the line buffer a full `MEM.W` needs,
  `20 + 3 * TERMAPY_MEM_MAX_BLOCK`.

### `.clear` is now `.delete`, and deleting asks first

- `/cap.clear`, `/ss.clear` and `/run.profile.clear` are gone: they
  deleted files from disk, and "clear" in termapy empties what you see.
  Every folder command family has `.delete` now. `/cap.delete <name>`,
  `/ss.delete` and `/run.profile.delete` delete one file (the extension is
  optional where the folder has one), or every file a name pattern
  matches (`/cap.delete adc_*`; `*` is every file), asking first for a
  pattern in the TUI and CLI. `/run.delete`, `/proto.delete` and
  `/plugin.delete` delete one script or plugin you wrote, by name, after a
  yes; they take no pattern. Bare `.delete` is a usage error, and a
  pattern that matches nothing is an error (`*` in an empty folder too),
  so nothing empties a folder by accident. A `.run` script that used
  `/cap.clear` now needs `/cap.delete *`.
- The Run and Proto pickers' Delete runs `/run.delete` and
  `/proto.delete`, so the CLI and MCP can delete a script too, and the
  folder buttons' file counts update after any delete.
- `/run.legacy` takes a name pattern as well as `*`: `/run.legacy
  test_*` scans the matching scripts, and a pattern that matches none is
  an error.
- Over MCP every deleting command needs `confirm=true`, like `/cfg.delete`
  and `/mem.write`: the folder `.delete` commands, and `/log.delete` and
  `/demo.force`, which MCP cannot run anyway.

### One way to filter by name

- `/env`, `/dev.lib`, `/proto.crc.list`, `/port.chip.list` and
  `termapy --chips` read a name pattern the same way: plain text lists the
  names containing it, a wildcard (`*`, `?`, `[`) makes a glob that matches
  the whole name, and case never matters, on Windows or Linux. Before,
  each had its own rules: `/proto.crc.list modbus` found nothing without
  `*modbus*`, and on Windows `/env pa*` found PATH while `/env path` failed.
- A pattern that matches nothing is an empty list, not an error, in all of
  them. `/proto.crc.list` and `/env` used to fail.
- `/env NAME` lists every variable whose name contains NAME, so its value is
  `NAME=value` lines; a script reads one variable with `$(env.NAME)`.
- `/port.chip.list high` lists the high-speed chips, as its help always
  said: the pattern now reads the speed as well as the model.
- `/sym.search` still shows an exact name alone first, and otherwise reads
  the same patterns. Its regex mode is gone: `^Mon` is now `Mon*`, and
  `SERCOM[0-4]` matches only those five names (`SERCOM[0-4]*` for their
  registers).

## 0.78.0 (2026-10-17)

Configs can now be created, deleted and renamed by command, in every
frontend and straight from the shell; the command-line flags and CLI
one-shots start much faster; and a review of the REPL commands left each
one with a single implementation that behaves the same in the TUI, the
CLI and over MCP.

### Making and removing configs

- **`termapy --new NAME PORT [SETTING ...]`** goes from nothing to a
  connected session in one line: `termapy --new mydev COM4 115200 8N1`
  writes `termapy_cfg/mydev/mydev.cfg` with `auto_connect` on and starts
  it in whichever frontend the other flags pick (TUI, `--cli`, `--web`,
  `--mcp`, ...). The settings use `/port.connect`'s grammar and default to
  115200 8N1.
- **`/cfg.new NAME PORT [SETTING ...]`** is the same thing from the REPL,
  for scripts and MCP agents. It creates the config without switching to
  it (`/cfg.load NAME` does that). Bare, in the TUI, it opens the New
  Config wizard.
- **`/cfg.delete <name>`** removes a config's whole folder -- the `.cfg`,
  its scripts, profile, logs and captures -- after asking (over MCP it is
  destructive and needs `confirm=true`). It refuses the active config, and
  a config another program holds open is refused with nothing removed.
  The config picker's Delete button now runs this command; it used to
  remove only the `.cfg`.
- **`/cfg.rename <name> <new>`** renames the folder, the `.cfg` and its
  sidecar files together, and never overwrites.
- **Replacing a config asks first.** The New Config wizard and the
  editor's Save As used to overwrite a config of the same name without a
  word. Now every path asks, and a yes replaces only the `.cfg`, keeping
  the scripts and data beside it.

### Pickers

- The Run and Proto pickers show the highlighted file's full path in
  their title row, and widen to show it whole. Clicking it shows the file
  in your file manager with it selected.
- The Proto picker and `/proto.list` have a TITLE column: the name each
  `.pro` script declares.

### Faster startup

The print-and-exit flags and CLI one-shots no longer load libraries they
never use. Measured on Windows: `--ports` 274 -> 135 ms, `--usb` 455 ->
128 ms, `--check` 246 -> 77 ms, and a `--cli -e` one-shot loads a third
fewer modules. The TUI's own import is about 0.1 s quicker. crcglot's
code generators now load only for the language you generate.

### One command, one behavior

The 2026-10-15 command review found commands with separate copies in the
TUI, the CLI and the MCP server, and the copies had drifted apart. Each
now has one implementation. What you will notice:

- **A failure is reported as a failure.** A `/port.*` setting that
  refused a value printed a red line but reported success, so scripts and
  agents never saw it; it now fails. `/proto.run` fails with `<n> of
  <total> tests failed` when a test fails.
- **Missing state gets one answer.** A command that needs a config, an
  open port, a loaded profile, a symbol table, or no capture already
  running is refused by the dispatcher with the same message everywhere
  (`No config loaded.`, `Not connected.`, `Capture already active - use
  /cap.stop first.`), and `/help` lists these needs under REQUIRED
  CAPABILITIES.
- **MCP lists every command.** The catalog left out everything that needs
  an open port (`/mem.*`, `/ping`, the captures, `/proto.send`); those are
  listed now, and `/run.profile` is available over MCP.
- **`/delay` and `/expect` are the same everywhere.** Escape and Ctrl+C
  both cancel a delay, `/expect` defaults to 5 s, and a timeout inside a
  script stops the script on every path. `/confirm` works in CLI scripts.
- **`/edit foo.py` works in the TUI**, as it already did in the CLI.
- **In the CLI**, `/exit` and `/tui` work from a `.run` file and `-e`, not
  only when typed. The CLI keeps no session log, so `/help` now shows the
  `/log` commands as unavailable there instead of each one answering
  `No log file.`.
- **`/cfg <key> <value>` in the TUI** waits for its confirm dialog: Yes
  returns the value, Cancel fails with `Canceled.`.
- **`/xfer.xmodem.recv`** receives into `<name>.part` and replaces
  `<name>` only when the transfer completes.
- `/term.info` reports `line_no` correctly (it always said off), and
  `/clr` is an alias for `/cls`.

### Display fixes

- The find bar's previous, next and close buttons show their arrows and
  cross again; an edit in September had garbled them.
- `/help port.cts` and the other line and signal pages show the level as
  0 or 1, as the command returns it, instead of True or False.

### Packaging

- The wheel now includes the LICENSE file.
- The build backend is `uv_build` 0.13 (`>=0.13,<0.14`).
- crcglot 0.32.1 or newer is required.

## 0.77.1 (2026-10-15)

A README and release-tooling fix; termapy itself is unchanged from 0.77.0.

- **One coverage number.** The README showed two: Codecov's 82% and a
  static 84% from a release-day local run. The Project Status row now
  carries the one figure, `coverage NN%`, live from Codecov on every push;
  the Built with row names the tool like its neighbors, `coverage | code
  coverage`. The release script no longer measures or writes a coverage
  percentage.
- **The build backend is bounded.** `build-system` now requires
  `uv_build>=0.9,<0.10`. Unbounded, the 0.77.0 build pulled the newest
  `uv_build`, whose source distribution an older uv could not read, and the
  package had to be built and published by hand.

## 0.77.0 (2026-10-15)

The largest release since the MCP server: termapy can now read and write a
device's memory by symbol name, load a chip's registers from the vendor's
SVD file, and answer every status page and list as real JSON records. The
serial path was reviewed end to end, hex and booleans each have one reader,
and every rule the code relies on is now in a registry with a test behind
the ones that can be enforced.

### Device memory: `/mem.*`

A device that speaks the small MEM wire spec (or whose own peek/poke
commands are described in its profile) can be inspected and changed from
termapy:

```text
/mem.dump gTemp 16          hexdump at a symbol, or typed word columns
/mem.read U1MODE.ON         one typed value: scalar, char, register field, bit or slice
/mem.write gFlags 07000000  write bytes, or set a register field or bit
/mem.or gFlags 0x10         boolean ops (.and .clear .xor .not), atomic where the device can
/mem.str sBanner            a NUL-terminated string
/mem                        is memory access available, and how (dialect, block size, endianness)
```

Writes are audited and are destructive over MCP (`confirm=true`). Reads of
peripheral registers are a different bargain from reads of your variables,
so a dump that would cover two or more registers is refused, a string scan
that could reach one is refused, a write-only register refuses every read,
and an allowed register read is logged like a write. The DEMO device has
RAM to try it on, and `termapy_mem.c` is a reference firmware
implementation. `/mem` is optional: nothing in termapy assumes a device has
it.

### Symbols and device files

`/sym.import` converts a linker map (Microchip XC32 built in; a plugin file
can add a converter for another toolchain) into `sym/<cfg>.symbols.json`
and loads it, so `/mem.*` and `/sym` take names: `/sym main` gives an
address, `/sym 0x2010` gives `name+offset`, `/sym.search g*` finds names.
termapy tells you when
the table no longer matches the build, and a bare `/sym.import` re-runs
the same import.

A chip's registers come from the vendor: `/dev.import` converts a
CMSIS-SVD file into a device file in the config's own `lib/` and references
it from `dev/`, so the part loads into every session of that config and a
checked-in config folder carries its parts. `/dev.list` shows what is
loaded, `/dev.lib` what the libraries hold, and `/dev.use <part>
at=NAME@ADDR` places a relocatable part.

### Answers an agent can read

Every status page and every list now answers `--json`, `/term.request` and
MCP with structured data and nothing printed beside it:

- **Status pages** (`/mcp.info`, `/port.info`, `/term.info`, `/mem.info`,
  `/sym.info`, `/profile.info`, `/proto.crc.info`, `/seq`, ...) return one
  record of real values -- numbers, booleans, nulls -- where they used to
  return display strings in `output_lines`.
- **Lists** (`/port.chip.list`, `/proto.crc.list`, `/cfg.icon.list`, the
  folder listings, ...) return records. A list whose items are one value
  under a unique name returns a mapping instead, so you look the name up:
  `/env.list` is `{NAME: value}`, `/port.chip.model *` is `{device: model}`.
- `/mcp.info` reports the server's `pid`. Every termapy MCP server has the
  same command line, so this is how an agent matches the server it is
  talking to against `tasklist` / `ps`.
- `/term.json {compact|indent|color}` pretty-prints JSON answers.

On screen nothing is lost: every list prints in one format (title with
count, header, dashes, rows), and every status page as aligned label/value
rows. `/profile.info` no longer shows literal `[cyan]` tags in the CLI.
**Behavior change:** the scriptable value of `/port.info` and `/port.chip`
is now the port name rather than the whole page.

### Commands and files

- A file name can leave off its extension: `/run hex_view` runs
  `run/hex_view.run`. While you type a command that takes a file, the ghost
  suggestion is the newest matching file in that command's folder.
- A bare command does what its button does: bare `/cfg`, `/run`, `/proto`
  and `/port` open their pickers in the TUI and list their files in the CLI
  and over MCP; bare `/ss`, `/cap` and `/log` open what their buttons open.
- `/proto.edit`, `/plugin.edit` and `/cfg.edit` join `/run.edit`.
  **Behavior change:** `/run.edit` opens existing scripts only; a new script
  comes from the picker's New button or `/run.record`.
- In a TUI over SSH, the commands that open termapy's own editors
  (`/edit`, `/run.edit`, `/proto.edit`, `/cfg.edit`) work; they used to
  refuse for want of a desktop they never needed.
- `/proto.run` can be stopped, and honors `json_file` and `--json`.

### Config and folders

- Data folders (`ss/`, `cap/`, `prof/`, `sym/`, ...) appear when something
  is first written to them and are removed when empty, so a plain terminal
  session never sees a folder it has no use for.
- A read never writes: listing configs no longer rewrites them, and no
  lookup creates a folder.
- **Behavior change:** an on-connect field (`on_connect_cmd` and its
  `tui_`/`cli_`/`mcp_` variants) and `-e` each run exactly one command;
  several commands are a `.run` file. Config v30 moves any existing
  multi-command field into `run/<field>.run` and points the field at it, so
  an old config keeps doing what it did.
- The project report (`/cfg.info`) is rewritten at exit with the log and
  history tails, and says when and by what it was written. The config
  picker shows the config folder's path and opens it with Explore.

### Serial path

A review of the whole path from the wire to the screen:

- **Behavior change:** `/raw` sends its text and nothing after it -- no
  line ending.
- Every received line reaches the log, `/expect` and captures; only the
  on-screen render is capped. The receive queue is bounded.
- `/expect` consumes the buffer through its match, so a second `/expect`
  cannot re-match the first reply.
- A port lost mid-session stops any capture and resets the UI; a reader
  that dies of a bug says so; reconnect opens the port once.
- `/term.hex` shows the received bytes in every frontend.

### One reader per value

- **Hex** reads the same everywhere, in any spelling and case (`01 03`,
  `0x01 0x03`, `0103`); a `0x` prefix marks exactly one byte, so
  `0xDEADBEEF` is refused rather than guessed. Quoted text is accepted only
  where a payload can hold text (`/proto.send`, `/proto.crc.calc`, `.pro`
  files). Hex output is uppercase everywhere.
- **Booleans** have one vocabulary of twelve tokens (`on`/`off`,
  `true`/`false`, `yes`/`no`, `1`/`0`, `y`/`n`, `t`/`f`). A value outside it
  is an error, never a silent false; a bad `TERMAPY_*` gate refuses to
  start, naming the variable.
- Text never reaches a markup parser unescaped: a device reply like `[ok]`
  no longer vanishes from the screen.

### Platform and quality

- Python 3.15 is supported and part of the release gate.
- Every rule the code relies on is a row in `docs/rules.md`, with the test
  that enforces it; the decisions behind them are in `docs/decisions.md`.
- The type checker now covers the tests, and a pre-commit hook runs ruff
  and ty on every commit. The TUI and every dialog are driven in tests.
- A release requires the hardware loopback suite on a jumpered adapter and
  a clean vulnerability audit of `uv.lock`.
- The docs were checked against the code for this release.

## 0.76.0 (2026-08-28)

A picker release: the Run, Proto, and Config dialogs get a header row,
a Rename button, and the fixes that fell out of using them, followed by
a full accuracy pass over the help pages and a dependency registry so
the credits can never drift again.

### Pickers: headers, rename, and two fixes

The three file pickers now start with a header row -- `NAME  SIZE
UPDATED  SUMMARY` for scripts, `NAME  SIZE  UPDATED  PORT  BAUD  TITLE`
for configs -- with every header left-aligned at its column's edge.  The
config picker shows the port and baud as separate columns and the
config's title beside them; a title that only repeats the config's name
is left blank.

**Rename** joins Run / Edit / New / Delete.  For scripts and protocol
files it is a command first -- `/run.rename <old> <new>` and
`/proto.rename <old> <new>` (and the same `.rename` on every folder
command) -- with one rule set: the name stays inside the folder, the
extension is kept (a bare new name gets it appended, a different one is
refused), and nothing is overwritten.  The button prefills the current
name and dispatches that command, so the TUI, CLI, and MCP share the
rules.  Renaming a config moves the `termapy_cfg/<name>/` folder and the
`.cfg` inside it together (with the command history); renaming the
active config reloads it.

Two things the pickers exposed: the Run picker listed every file in
`run/`, not just `.run` scripts, and with no config loaded it listed the
current directory -- it filters now, and the Run / Proto buttons say
`No config loaded.` instead of opening.

### Help pages: an accuracy pass

Every `/command` reference in the docs was diffed against the registered
command set, every config key against the defaults, every link and image
against disk, and the prose audited against the code.  Dead commands are
gone (`/cfg.scripts`, `/cfg.configs`, `/ss.dir`, `/run.load`,
`/proto.load`, `/proto.status`, `/term.echo.silent`, the retired
`crc16m` aliases, ...), and the wrong facts are fixed: key bindings that
never existed (F5/F6/F7, Ctrl+L), VT100 as the third UI mode, `/expect`'s
default (5 s, not 250 ms), `$(CFG)` (it is fourteen `$(CFG.*)` names),
`serial.port` nesting in every config example, the `.pro` format (TOML;
the legacy flat form is now a footnote), the CRC find output and the
eleven code-generation languages, and plugin samples that would not have
run.  The README's hero and picker images are the current help SVGs.
The generated `.gitignore` now ignores `*.history` as the docs always
said it did.

### One dependency registry

`frist` shipped in 0.75.0 without appearing in the Help tooltip or the
acknowledgments page, because those were separate hand-kept lists.  They
are now generated from one table (`credits_data.CREDITS`): the tooltip
renders it, `/credits` and `help/acknowledgments.md` are regenerated from
it, and a test diffs it against `pyproject.toml` in both directions and
against the vendored tree -- a dependency added without a credit fails
the suite.

## 0.75.0 (2026-08-28)

A serial-reliability release wrapped around three visible features: silent
RX data loss on Windows is fixed (measured, not theorized), the session has
one JSON dial that covers device and termapy commands alike, and every file
listing and picker now says how big a file is and how long ago it changed.
Also a USB bus tree, comparable port locations for FTDI adapters, and a
threading audit that closed seventeen findings.

### Ages and sizes everywhere

Every file listing answers "which one did I just make?" without being
asked. `/run.list`, `/cap.list`, `/ss.list`, `/proto.list`, `/plugin.list`
and `/run.profile.list` are newest-first and each line carries the file's
size and age:

```text
run/
  status_check.run       72 B  just now    --  Quick status check
  gps_demo.run          622 B  10 min ago  --  GPS/NMEA Demo -- Query simulated GPS receiver
```

The Run, Proto and Config pickers show the same columns (metadata dimmed,
newest first) plus a detail: the docstring summary for a script, and
`port @ baud` and the config's title for a config -- a title that only
repeats the config's name is shown blank. The dialogs widen to fit a
macOS-length port name. Button tooltips say `7 available, newest 10 min
ago`, and the live capture label counts in KB/MB with the completion line
adding wall time (`2.0 KB in 3.2s`).

Three display formatters own this -- `format_size`, `format_age`,
`format_duration` -- with `frist` (new runtime dependency) picking the
unit and doing the calendar math. **Display change:** durations of a
second or more now render to three significant figures and roll over at
clock boundaries: `1.5s` instead of `1.50s`, `2hr` instead of `7200.00s`;
sub-second output is unchanged.

Under `--json` (and over MCP) the listings return `{name, bytes, mtime,
age_s}` records, and MCP capture artifacts carry `mtime` / `age_s`, so an
agent can order captures by recency.

### One JSON dial for the whole session

Any command now accepts `--json` and answers with one envelope line in
place of prose:

```text
/port.list --json
{"cmd": "/port.list", "success": true, "error": "", "value": "COM3,COM4",
 "data": [{"device": "COM3", ...}], "output_lines": [], "elapsed_s": 0.02}
```

`/term.request on` is the session-wide form: with it on, bare device
commands render request/response envelopes and termapy commands render
result envelopes -- the device/termapy demarcation is invisible, the
session is simply in JSON mode. A command with no structured form still
answers as an envelope, with its rendered text captured into
`output_lines` rather than printed beside it. Errors arrive in the
`error` field, never as a second red line, and the envelope composes with
`--quiet` / `--silent`.

`CmdResult.data` is the structured channel behind this: `/port.list`,
`/port.usb`, `/var` and the folder listings return real JSON records;
`value` stays the scriptable scalar. **Breaking (MCP wire):** every
`run_command` response is the same nine keys -- profile-shaped and
`/term.request` replies moved from `value` to `data`, and the
self-describing unwrapped shape is gone. **Breaking (display):**
request-mode scrollback lines now carry `value` / `data` /
`output_lines` instead of `result`.

Over MCP, device ANSI is stripped by default (`/term.color on` restores
passthrough), so escape codes no longer leak into the JSON an agent
receives or corrupt `request_err_pattern` matching. Piping CLI output no
longer hard-wraps long lines at terminal width -- `termapy --cli -e
"/port.list --json" | jq` works.

### Serial reliability

- **Silent RX data loss fixed (Windows).** pyserial opens every port
  with a 4 KB driver buffer; a main-thread stall longer than
  `4096 / (baud / 10)` ms overflowed it and the driver discarded the
  excess with no error. Measured on a hardware loopback: 20.9% lost at
  921600 with a 60 ms stall, 21.6% at 115200 with a 500 ms stall -- both
  now 0.0%. The buffer is widened on open (`SERIAL_RX_BUFFER_BYTES`),
  and RX reaches the UI through a non-blocking handoff so the reader
  never waits on the main thread.
- `drain()` now purges the driver buffer too, so stale bytes no longer
  land in the next request/response reply.
- A reader thread only tears down its own port: a stale reader can no
  longer close the connection the user just opened.
- `wait_for_idle` keys off when the device last spoke rather than a
  buffer the reader keeps empty, so it no longer reports idle
  mid-response.
- `/cap.bin` byte targets above 4096 are reachable again (they could
  never be met; the capture ran until stopped).
- Teardown is a real thread join; `/delay` of a second or more no longer
  crashes in the TUI; `/repeat` no longer erases a stop the user just
  requested; one outermost script at a time is enforced in the engine
  for every frontend; an MCP timeout no longer stalls the event loop
  for the length of the abandoned command.

A hardware loopback suite (`pytest -m hardware`, jumpered adapter found
by serial number, skips cleanly when absent) now covers the defects that
`FakeSerial` and `loop://` are structurally unable to show.

### Ports and the USB bus

`termapy --usb` / `/port.usb` draws the whole USB tree with serial ports
marked (`--usb --json` for records) -- which hub an adapter is on, whether
a COM port is one function of a composite device. On Windows, FTDI ports
now show the same `1-8.3` bus-port chain as everything else instead of a
registry hub/port pair, multi-channel FTDI chips keep their channels
apart, and the interface number is its own `IF` column rather than a
suffix that changed the shape of LOCATION. The DRIVER / LOCATION columns
had been empty for FTDI devices since July's non-invasive probe change
swept the registry lookup in with the port-opening probe; they are back,
and the lookup opens nothing. `--watch` sizes its
port column for POSIX device names.

### Also

- Help pages gained a set of scripted, regenerable screenshots (pickers,
  editors, palette, capture, protocol debug, VT100 demo).
- Port discovery takes an injectable `source=` (then
  `TERMAPY_DEMO_FLEET`, then hardware); the `$(NAME)` variable engine
  moved from a plugin into core; core-to-plugin imports and the io-channel
  rule are enforced by `pytest` (AST, not grep).
- Release scripts: the USB vendor refresh is idempotent and captured tool
  output decodes as UTF-8 on Windows.

## 0.74.0 (2026-08-18)

Two new argument primitives that any command can use, multi-frame CRC
identification built on them, the device-profile format published as a
versioned spec with a forward-compatibility policy, and the MCP server moved
to the 2.x SDK. Release gates are now reproducible, and Linux CI is green
again after a month.

### Passing a value that contains a space

Termapy has never had quoting: every argument parser splits on whitespace, so
a value containing a space could not reach a single parameter. `$(*NAME)` --
star inside the parens -- closes that. Where `$(NAME)` is expanded *before*
the line is split into arguments (so its value is text, and spaces in it
become extra arguments), `$(*NAME)` resolves *after* the split, so it is
always **exactly one argument** whatever it holds -- spaces, newlines, or an
empty string.

```text
$(FRAME) = 01 03 00 00 00 0a c5 cd

/proto.crc.detect $(FRAME)     # splice: 8 arguments, so 8 frames
/proto.crc.detect $(*FRAME)    # deref:  1 argument,  so 1 frame
```

The rule to remember: **`$(NAME)` is text, `$(*NAME)` is one argument.** It
works in any command that declares typed parameters, in every argument slot
except a whole-line `rest` value. An undefined name is an error rather than a
silent pass-through, and a reference embedded in a larger token is rejected
instead of being treated as a literal.

`ParamSpec` also gained `variadic=True`, so a positional can bind a *list*
with per-element coercion and range checks -- `list[int]`, `list[enum]` and
friends work with no change to the coercion layer.

### CRC identification across several frames

crcglot 0.31 taught `detect` to take a frame list, and `/proto.crc.detect`
now surfaces it: `<frames>...` binds one frame per argument, while `frame=`
takes a single frame that may contain spaces, so a line pasted from a log
needs no variable round-trip. crcglot owns and enforces the rule that the two
forms are mutually exclusive.

This matters because a single frame is often ambiguous: a narrow CRC matches
by coincidence roughly once in 2^width, so an 8-byte frame carrying a crc8
can also fit `crc6-darc`, and `match=first` would report whichever came up.
Several frames intersect and eliminate the phantom. It composes with the
existing `width=` and `algorithms=` filters rather than replacing them --
`width=` is the cheaper fix when you know the width, several frames narrow it
when you don't.

`/proto.crc.reverse` accepts `$(*NAME)` for its packets too. It keeps parsing
its own arguments, because its documented `cmd=<trigger> count=N` form puts
keywords after a to-end-of-line value, which the declarative parser cannot
express.

**Note:** whitespace now separates frames for `/proto.crc.detect`, so the old
`detect 01 03 00 00 00 0a c5 cd` spelling means eight frames. Use
`frame=01 03 00 ...`, comma/colon separators inside a frame, or `$(*NAME)`.

### Device profiles: a published spec that survives its own evolution

`docs/profile-spec.md` is now the normative reference for the profile format,
and the format has an explicit policy for what happens when it evolves: a
profile written for a newer revision **degrades on an older host instead of
failing**. `profile_version` is the only hard gate. Unknown response formats
fall back to `text`; an unknown safety tier is gated like `destructive`
(fail-safe); an unknown type kind loads with a warning and refuses at dispatch
(fail-closed); `$`-prefixed and `x_`/`x-` keys are a blessed extension
namespace that never warns.

<!-- cspell:ignore saftey -->
Leniency opens a real hole, so it ships with a typo defense: `saftey:
destructive` would have left a command **ungated**. Unknown-name warnings now
carry a did-you-mean suggestion, and `--validate-profile <path> --strict`
escalates warnings to exit 1 for CI and pre-commit hooks -- enforcement runs
where the author is, so deployed consumers never brick on a profile from a
newer producer.

Also: `response.format: "text"` returns the whole reply as one string, a
first-class replacement for the `(?s)(?P<text>.*)` catch-all that dominated
real profiles, plus descriptive unit metadata on typed args and responses.

### MCP server on the mcp 2.x SDK

mcp 2.0 removed `mcp.server.fastmcp` and replaced it with
`mcp.server.MCPServer`. The two majors share no server API, so the `[mcp]`
extra is now a floor (`mcp>=2,<3`) rather than a range: **an environment
pinned to mcp 1.x will no longer resolve.** The decorator surface termapy uses
is unchanged across the break, and the port was verified with a live
handshake against a real 2.x client over stdio.

### Terminal, ports, and scripts

The port picker offers pyserial's loopback (`loop://`) as a selectable entry,
and a config naming a URL or virtual port now connects directly on load
instead of only doing so for `DEMO`. The port table shows `?` rather than `-`
for genuinely unknown cells. REPL input focus and the bottom bar are restored
after a script finishes, and `echo_repl` defaults off inside scripts and is
restored on exit. The Help tooltip shows update status and credits crcglot.

### Reproducible release gates

`ruff` and `ty` are pinned exactly and the lint rule set is selected
explicitly, because both were floating: ruff 0.16 widened its implicit default
from 59 rules to 414, which would have redefined "zero" mid-release without
review. The gate also pins its *environment* (`uv sync --all-extras`) -- ty's
diagnostic count depends on what is installed, not just on the source, so the
two states contradicted each other.

Linux CI is green again after being red since 2026-07-15. The cause was a test
asserting `/cfg.dump` refuses an absolute path using `C:/Windows/win.ini` --
absolute on Windows, an ordinary relative name on POSIX, so the guard never
fired. CI runs ubuntu-latest exclusively, so it was invisible from a Windows
dev box.

Transitive advisories patched: aiohttp 3.14.3 and cryptography 50.0.0. Both
arrive via optional extras (`[web]` and `[mcp]`), so a plain install pulls
neither.

### Internal

`app.py`'s size ratchet is gone, replaced by guidance framed around
essential-versus-accidental complexity: a feature-rich TUI has irreducible UI
code, and relocating it to shrink a number scatters it without reducing it.
The honest extractions -- driven by testability rather than size -- landed:
`StatusBar` and a `widgets/` package, the command suggester, the help and
title tooltip formatters, and a testable `HistoryNavigator` for REPL history
browsing, each with tests.

Loop variables across the codebase follow `for singular in plural:` (1053
renames); `i`/`j`/`k`, `_`, tuple unpacking, and short whole words like `key`
are exempt, since the rule targets truncation rather than variety.

## 0.73.0 (2026-07-15)

A broad release focused on the terminal experience, a consistent
setting-command grammar, single-sourced command help, and hardening the
MCP host into a sandbox by default. Config schema advances to v29
(auto-migrated on load). It also folds in the 2026-07-14 code-quality
review.

### Terminal display and line endings

Receive-side line handling is now configurable: `/term.eol.rx`
(auto / cr / lf / crlf) mirrors TeraTerm's Receive-newline selector, with
`auto` treating CR, LF, and CRLF all as breaks so it works on any device.
Backspace and DEL in received output are interpreted rather than shown raw.
Device-command echo and REPL-command echo split into two independent flags
(`/term.echo` and `/term.echo_repl`), and a half-duplex device-echo
suppression mode strips a device's parroted command from its reply.
`/term.color` is a portable ANSI-color toggle that works in both the TUI and
CLI. The demo device gained `AT+EOL` to switch its own response line ending
so the receive-newline paths are exercised end-to-end.

### Setting commands: one predictable grammar

Every on/off or multi-value setting now behaves like `stty` and `git
config`: **a bare invocation queries (shows the value, never mutates)**;
`on`/`off` (or a value, for enums) sets; the explicit verb `toggle` (bool)
or `cycle` (enum) steps; and an unrecognized argument is a clear error
instead of a silent flip. This fixes commands like `/term.color 2` quietly
toggling. TUI buttons that flip a setting on click dispatch the explicit
`toggle`/`cycle` verb.

### Command help you can trust

Usage lines are now rendered from each command's registered declaration
(name + argument spec + active prefix), so a command's error message, its
`/help` synopsis, and a re-configured prefix can no longer disagree --
handlers `raise UsageError()` instead of hand-writing "Usage:" strings.
Argument synopses are validated at registration, so a malformed synopsis
fails at load instead of rendering wrong in `/help`. The curated REPL
command reference is guarded by a test that fails if it lists a command
that no longer exists.

### Config folder access

`/cfg.dump <name>` prints a file from the active config folder to the
terminal (JSON config when bare), resolved strictly relative to that
folder -- absolute paths and `..` are refused for every frontend. Config
keys that back `/term.*` settings were renamed to match their commands
(e.g. `line_endings` -> `eol_markers`), and the config reference table in
the docs is generated from the defaults so it can't drift.

### One history file per config

The command history is now a single plain-text file per config, shared by
the TUI, CLI, and MCP frontends, so history follows you across modes
instead of each frontend keeping its own incompatible file.

### MCP host: sandboxed by default

The MCP host is now confined by default -- host-wide filesystem access and
outbound network are off unless explicitly opted in via `TERMAPY_MCP_*`
environment flags. `/run`, the `.dump` readers, `/cfg.icon`, `$(env.*)`
expansion, and the CRC file oracle are all contained to the config
directory for a remote caller, while an operator at a local CLI/TUI keeps
full access. A short Security section and a flags table document the trust
model.

### Fixes

- The capture-complete status line printed twice in the CLI (and MCP);
  it now has a single owner and prints once.
- `/proto` boolean arguments accept the same tokens as every other command
  (`y`/`n`/`t`/`f`, not just a smaller set).
- Request-mode timeout reads from the cfg, and config identity is correct
  after `/cfg.load`.
- A `/port` config copy no longer fails on a proxied config.
- Assorted UI polish: banner label, fail-closed confirm on a thread-misuse
  path, docstring corrections.

### Under the hood

- Duplicated rendering/parsing collapsed into shared helpers (progress bar,
  log slicing, capture message, filename timestamp).
- Release tooling gates lint-suppression pragmas (each must carry a reason);
  line length raised to 100; `ty` clean on the latest release.
- Docs hygiene: exact counts live in one release-updated place with
  general-terms prose elsewhere, and spelling normalized to US.

## 0.72.0 (2026-07-07)

A large release: a new declarative command-parameter system, a `--vt100`
ANSI passthrough mode, a big CRC/crcglot expansion, a unified time layer,
and the remediation of the 2026-07-03 adversarial fitness review. Config
schema advances to v24 (auto-migrated on load).

### Declarative command parameters

Commands can now declare their arguments as typed parameter specs. The
dispatcher parses, coerces, and validates them, and synthesizes the usage
line, the help text, and the MCP tool schema from one source -- so a
command's terminal help, its error messages, and the schema an LLM sees
can no longer drift apart. Migrated: `/ping`, `/repeat`,
`/profile.validate`, `/cap.text`, `/cap.bin`, `/cap.wire`, `/cap.poll`,
`/cfg.auto`, `/grep`. Parameters compose with flags, subcommands,
level-suffixes, and a whole-line "positional rest" value. Commands with
genuinely irregular grammars (e.g. `/cap.struct`, `/profile.load`) stay
hand-rolled by design, each with a one-line note explaining why.

### --vt100 ANSI passthrough mode

A new `--vt100` mode passes raw ANSI/VT100 through to the terminal, for
devices that drive a full-screen UI. It ships with an interactive
`DEMO_VT100` demo device (a 3-screen widget tour) and a VS Code
key-capture hint; the TUI toggle is reversible.

### CRC / crcglot 0.11 -> 0.28

The CRC subsystem tracks crcglot from 0.11 to 0.28:

- The catalogue grew from ~62 to 100+ algorithms.
- Generated code now defaults to the fastest implementation per (language,
  width) instead of always bitwise; `--small` forces the compact bitwise
  form and `--fast` the table form.
- `/proto.crc.detect` -- name a known CRC from a single frame.
- `/proto.crc.reverse` -- recover an unknown/custom CRC's parameters from
  captured frames, listing every equivalent (init, xorout) labelling.
- `/proto.crc.verify` -- check a frame against a named algorithm.
- Live capture: `cmd=` on `/proto.crc.find` and `.reverse` sends a raw
  trigger to the device (line ending auto-appended, no quoting) and
  identifies the CRC in the response.
- `/proto.crc.<lang>` gained doc-comment styles (`style=`), multi-algorithm
  file bundling, and `naming=` control; the codegen roster covers eight
  languages (C, C#, Go, Python, Rust, TypeScript, Verilog, VHDL).
- Unknown-algorithm errors now suggest close matches ("did you mean ...").
- A demo `/proto.crc.*` tour (an AT+RND emitter) walks the whole flow.

The crcglot floor is now `>=0.28.0`.

### Time and variables

- One duration parser and one display formatter (`format_duration`) back
  every human-readable elapsed/delay/timeout value, so durations render
  consistently everywhere.
- `$()` datetime variables take an optional `strftime` format after a
  colon: `$(DATETIME:%Y%m%d_%H%M%S)` yields a filename-safe, colon-free
  stamp -- on the dynamic clock and the frozen `$(LAUNCH_*)` /
  `$(SESSION_*)` moments alike.
- The `{}` scripting-template system is now cleanly scoped to per-run
  stamps: sequence counters (`{seqN}`), `{starttime}`, and the new
  `{elapsed}`. The ambient `{datetime}` placeholder was retired in favour
  of `$(DATETIME:%Y%m%d_%H%M%S)`; existing scripts keep working (the `$()`
  expander rewrites it transparently on both REPL and device lines) and
  existing configs are migrated on load by config schema v24. The proto
  results filename template keeps its own `{datetime}` -- a separate Python
  `str.format` placeholder, unrelated to the `{}` system.
- **Sequence-counter reset direction corrected (behavior change).** `{seqN+}`
  now resets the *deeper* (higher-numbered) counters, so `seq1` is the top
  level and hierarchical numbering reads left-to-right: `{seq1+}.{seq2+}` ->
  `1.1`, and bumping `{seq1+}` restarts the step counter. This fixes a
  long-standing inversion (present since the first commit) where the code
  reset the *lower*-numbered counters, contradicting `/help seq` and standard
  outline numbering. Scripts that relied on the old direction must swap their
  counter digits.

### Reliability (2026-07-03 review remediation)

- Port resolution and enumeration are non-invasive -- listing or resolving
  a port no longer opens it.
- `/port.connect` reports a failure when the port can't open (previously it
  could report success); it accepts 8N1-style mode order and a `port=`
  identifier. `/port.chip` resolves serial-number and fallback specs.
- TUI command dispatch is serialized; capture aborts on write failure
  instead of silently truncating, and capture start/stop runs on the main
  thread.
- Config defaults are deep-copied on backfill (no aliasing of the shared
  default dict); `parse_hex` rejects malformed input instead of scavenging
  digits; auto-reconnect is guarded against double-spawn; an env-to-wire
  gate keeps `$(env.X)` values from reaching a device implicitly.
- CI runs the MCP test suite and the Linux platform tests; main is green.

### Docs

- New MCP Server and VT100 help pages.
- The params-vs-hand-rolled decision rule is documented, and the
  adversarial review series is tracked under `docs/review/`.

## 0.71.1 (2026-06-03)

Maintenance release: absorb the crcglot 0.11 upgrade.

### crcglot 0.11

`AlgorithmInfo` gained a required `source` field that records the
provenance of each algorithm's Rocksoft/Williams parameters
(`"reveng"` for catalogue entries, free-form citation otherwise).
termapy's `--custom` path in `/proto.crc.<lang>` builds
`AlgorithmInfo` by hand from user-supplied parameters; it now passes
`source="user"`, which is exactly what the user-supplied case
warrants.  The constraint floor moves to `crcglot>=0.11.0`.

No user-visible behavior change in either the catalogue or
`--custom` code paths.

0.11 also ships an optional `crcglot[mcp]` MCP server -- worth
mentioning here because it foreshadows the question of how
`termapy[mcp]` and `crcglot[mcp]` should compose for embedded
LLM-assisted workflows.  Not addressed in this release.

## 0.71.0 (2026-06-02)

This release continues 0.70's "thin shuttle into crcglot" arc: crcglot
bumps to 0.10, termapy adapts to its tightened API, and the
long-standing CRC byte-order wart finally gets fixed.  Along the way
the byte-dump display learned the standard hex-dump dot-sidebar style,
`/proto.send` gained `--dry-run` and `--ascii`, and `/proto.crc.find`
adopted a clean answer/context/hints output model.  Plus a quiet but
consequential serial-display fix for multi-byte UTF-8 characters split
across reads.

### CRC byte-order default fixed

The hardest-earned fix here.  Before 0.71 the protocol parser used a
fixed little-endian default for CRC fields with no `_le` / `_be`
suffix -- right for Modbus-family algorithms (`refout=True`) and
*silently wrong* for the XMODEM / CCITT-FALSE / IBM-3740 family
(`refout=False`).  A spec like `CRC:crc16-xmodem` produced
little-endian bytes when the wire expected big-endian.

Now the no-suffix default derives from the algorithm's `refout` --
the right answer for the ~95% of protocols that serialize CRC bytes
in the algorithm's natural direction.  `_le` and `_be` remain as
explicit absolute overrides for the rare protocol that wires a CRC
opposite to its natural order.

Migration: explicit `_le` / `_be` keep working unchanged; specs that
relied on the implicit LE default with a `refout=False` algorithm
will silently switch to BE -- add explicit `_le` to those to preserve
old behavior.  Demo `.pro` files all used explicit `_le` and remain
correct.

### crcglot 0.10

The underlying upgrade brought two breaking changes:

- **Codegen generators** dropped `table=bool` in favor of
  `variant=Literal["bitwise","table","slice8"]`.  All
  `/proto.crc.<lang>` paths updated.
- **Short aliases removed** from the catalogue: `crc16m`, `crc16x`,
  `crc16i`, etc.  The reveng canonical names (`crc16-modbus`,
  `crc16-xmodem`, ...) are the only ones now.  Update any `.pro`
  files or scripts that used the short forms.

### `/proto.send --dry-run` and `--ascii`

Two new flags on `/proto.send`:

- **`--dry-run`** parses, computes the CRC, assembles the frame,
  prints what would have been sent, and returns -- no serial I/O.
  Works without a connected device, useful for verifying CRC byte
  order or scripted sends.
- **`--ascii`** renders TX / RX (and dry-run output) as a quoted
  escape-string (`"AT\r\n"`) instead of hex, for protocols where the
  payload is ASCII text.

### `/proto.crc.find` rebuilt onto `crcglot.detect`

The custom matching logic (~100 lines) is replaced by a thin shuttle
into `crcglot.detect`.  Same `bin=` / `asc=` modes, same behavior,
less code in termapy.  An in-development `cmd=` mode was dropped
after evaluation: constructing a valid request to send a strict
device already requires knowing the CRC algorithm, so the live-send
workflow had a chicken/egg problem; `bin=<captured-hex>` is the
universally applicable path.

The output was also restructured on a deeper principle: a command has
an **answer** and **supporting text**, and the verbosity dial decides
which channel surfaces what.  For find:

- `result()` (quiet+) -- the match line(s), or "No matches found."
- `output()` (normal+) -- the explanation for the 0-case
- `status()` (verbose only) -- the "Generate source: ..." codegen
  pointer and the multi-match disambiguation advice

The old `1 match:` / `N matches:` header was dropped as noise -- the
count is apparent from how many match lines follow.

### Byte-dump display: hex + ASCII sidebar by default

Short binary payloads previously rendered as a confusing dual hex +
"smart text" view: bytes like `00 00 00 0A` appeared as both
`00 00 00 0A` and `"\0\0\0\n"` on the same line, where the right half
could be misread as additional data.  Now short payloads use the
standard hex-dump dot-sidebar that the long form already did:

```text
TX: 01 03 00 00 00 0A  |......|
RX: 01 41 42 43 00 0D  |.ABC..|
```

You see embedded ASCII at a glance without parsing escapes.  `--ascii`
on `/proto.send` opts into the quoted-escape view for genuinely-text
payloads.

### Serial UTF-8 split fix

`SerialReader` now uses a stateful incremental decoder, so a
multi-byte UTF-8 character split across two serial reads no longer
becomes two U+FFFD replacement chars on each side of the split.  The
issue mostly bit at low baud rates with emoji, box-drawing glyphs, or
accented characters.  Tests cover split-at-line-boundary, 4-byte
emoji split mid-line, no-replacement-char assertion, and
truncated-tail-on-idle.  Caught by an external review.

### `/cfg` and template-var v22 fix

`/cfg baud_rate 9600` (and other `cfg["serial"]` keys) no longer
crashes the TUI confirm modal with a KeyError.  The hook fell through
to a flat `self.cfg[key]` lookup that didn't account for v22's nested
layout; it now reads from the serial sub-dict.  Same fix applied to
`CFG.PORT` / `CFG.BAUD` template variables that were silently empty
post-v22.

### Internal: `ctx.engine` → `ctx.internal`

The privileged escape-hatch handle on `PluginContext` was renamed
from `EngineHandle` (`ctx.engine`) to `InternalHandle`
(`ctx.internal`).  The old name read like a peer of the four clean
capability domains (`ctx.io` / `ctx.serial` / `ctx.fs` / `ctx.ui`)
and named only half its job; the new name describes its actual
invariant -- everything on it is internal / unstable / not part of
the external plugin API.

External plugins shouldn't have been using this handle, but if you
did, the rename is mechanical.  The capability-domain handles are
unaffected.

While the rename was in flight, several members moved to better
homes:

- `ctx.internal.prefix` → `ctx.prefix` (live property derived from
  cfg, no manual resync needed).
- `ctx.internal.coerce_type` → `scripting.coerce_to_type`.
- `ctx.internal.connect` / `disconnect` / `update_port` /
  `apply_port_effects` / `rx_queue` → `ctx.serial.*`.

What remains on `ctx.internal` is now genuine escape-hatch territory
(TUI-only screens, engine forwarders) and documented as such.

### Command-tree organization

- **`/log` parent**: `/log.dump`, `/log.fingerprint`, `/log.show`
  share a `/log` parent and a single source file.
- **`/ver` → `/app.ver`**: the version command moved under `/app`; a
  legacy `/ver` forwarder remains for one release cycle.
- **`/term.eol <token>`**: set the sent line ending via named tokens
  (`cr`, `lf`, `crlf`, `none`).
- **Legacy command aliases centralized**: per-file forwarder plugins
  are gone; aliases live in one `legacy.py` table that `ReplEngine`
  registers at startup.

### Documentation

ARCHITECTURE.md gained a **Core Concepts** map, an explanation of
the five `ctx` layers, an MCP frontend section, and a worked
seq-plugin example showing state + lifecycle hooks together.  The
"SPI" jargon was dropped.  The protocol-testing help doc records the
new natural-wire-order CRC default.

### Improvements and security

- **Signed line-count selector** on `/ss.txt [N]` (and unified with
  `/log.dump` / `/mcp.log.dump`): positive `N` = last N lines (matches
  terminal/tail convention), negative `N` = first |N| lines, no arg =
  everything.  Same flag set across all three.
- **Ctrl+C clipboard copy** in the terminal pane is now documented in
  the toolbar tooltip text; the feature itself was already wired, just
  not surfaced.
- **`rich` bumped to 15.0.0** and `textual` to 8.2.7.  No
  user-visible behavior change in normal use.
- **`idna` bumped to 3.17** for CVE-2026-45409.

## 0.70.0 (2026-05-28)

The theme of this release is the CRC code generator growing up and
moving out.  What started as an in-tree helper for `/proto.crc` is now
**crcglot**, a standalone PyPI package with its own test matrix that
execution-verifies every algorithm in every target language on every
push.  termapy depends on it like any other library, the supported
languages and variants are now discovered dynamically (so a new crcglot
release adds targets to termapy with no code change), and along the way
the generator gained streaming APIs, custom-parameter support,
slice-by-8 tables, and three new target languages.  This release also
adds `/find` (interactive scrollback search) and rebuilds the command
palette on Textual's native widget.

### CRC code generation extracted to crcglot

The CRC subsystem is now its own package.  termapy declares a
`crcglot>=0.8.0` dependency and imports the catalogue, the generators,
and the calculation kernel from it; nothing CRC-specific is vendored in
the termapy tree anymore.

The win is verification.  crcglot ships its own CI that compiles and
runs generated code for every (algorithm x language x variant) cell and
checks it against the reveng catalogue's published check value -- over a
thousand exec tests per push.  termapy no longer re-implements that;
its CRC tests are now thin dispatch smokes ("the REPL routed to crcglot
and got non-empty output back").  Correctness lives where the code lives.

`/proto.crc.<lang>` is now generated dynamically from
`crcglot.LANGUAGES`, so every language crcglot ships -- and every future
one -- appears automatically.  This release surfaces eight targets:
**C/C++, C#, Go, Python, Rust, TypeScript, Verilog, and VHDL**.

### Richer CRC generators

Folded in from the work that preceded the extraction:

- **Streaming API** -- every target now emits an init / update /
  finalize trio alongside the one-shot function, so generated code can
  CRC a stream without buffering it.
- **Custom parameters** -- supply your own Rocksoft parameters
  (width / poly / init / refin / refout / xorout) for an algorithm that
  isn't in the catalogue, plus `symbol-from-file=` to name the emitted
  function after a source file.  Closes the ergonomic gap with `pycrc`.
- **Slice-by-8** -- `--slice8` emits eight-table slice-by-8 code for
  C and Rust (5-10x throughput on CRC-32/64).  Python's `--slice8`
  warns and falls back to `--table` -- measured slice-by-8 is *slower*
  in CPython, so termapy refuses to ship a misleading codepath.
- **CRC-64** -- the catalogue now covers every reveng CRC-64 variant.
- **`file=STEM`** output writes the generated source straight to disk
  with the right extension for the target language.
- Bitwise-only targets (Verilog, VHDL) now **reject** `--table` /
  `--slice8` with a clear error instead of silently emitting bitwise.

There's also a new note in the docs: on most platforms CRC-32 /
CRC-32C run on dedicated CPU instructions and are ~10x faster than
other widths, so prefer them when you get to choose the algorithm.

### `/find` -- interactive scrollback search

`/find <pattern>` searches the scrollback and lets you step through
matches with the matches highlighted in place -- a proper find loop
rather than a one-shot grep.  It's wired into the command palette too.

### Command palette rebuilt on Textual's native widget

The palette now uses Textual's built-in `CommandPalette` (top-center,
fuzzy filter, keyboard-first) instead of the hand-rolled bottom-docked
list.  New entries cover find, grep, help search, and load-and-run
script; the bottom bar gains a `≡` palette button paired with `/`.

### Config schema v22: serial keys nested

pyserial settings (`port`, `baud_rate`, etc.) now live under a
`cfg["serial"]` section instead of at the top level.  Older configs
migrate forward automatically with chatty per-step output, and a config
written by a *newer* termapy gets the correct upgrade hint rather than a
wall of "unknown key (typo?)" noise.

### Improvements

- **Live port pickers** -- the PortPicker and QuickSetup dialogs now
  poll for USB plug/unplug and update the list in real time.
- **Tooltips everywhere** -- every interactive dialog widget gained a
  tooltip; new `StrongCheckbox` for emphasis.
- **Faster test suite** -- pytest-xdist runs `-n auto` by default
  (~2.1x on an 8-core machine).
- **Windows test-env robustness** -- the suite auto-corrects the
  msys2 PATH ordering that breaks the Git-Bash gcc toolchain (emitting
  a `RuntimeWarning` so the fix is visible), and 27 stale CLI
  subprocess tests broken by the v22 nesting were repaired.
- Ghost-text command suggestions now include `--flags`.
- `CmdResult.ok` requires `value=` (type-checked) and auto-resolves
  `Path` values to absolute strings.
- User text is escaped before being wrapped in Rich color tags in
  search highlighting and CLI output.
- A bare prefix character no longer crashes dispatch.

## 0.68.0 (2026-05-20)

The theme of this release is making termapy approachable for the
non-CLI half of its audience.  A loaded config can be turned into
a double-clickable desktop icon with one command (or one checkbox
during setup), the New Config dialog now reflows on wide terminals,
and the "this config was made by a newer termapy" experience is no
longer a wall of "unknown key (typo?)" noise.

### Per-config desktop launchers

`/cfg.icon` turns the currently-loaded config into a real OS
launcher in one step, on all three platforms:

- **Windows** -- a `.lnk` on the Desktop pointing at
  `cmd /k "<python>" -m termapy "<cfg>"`.  The launcher is bound
  to the exact python install that created it, so the icon keeps
  using the same install even when PATH later changes.  Generated
  via the WScript.Shell COM API in PowerShell -- no `pywin32`
  dependency.
- **macOS** -- a small `.app` bundle in `~/Applications/`, with a
  `CFBundleIconFile`-aware launcher script that shells out via
  `osascript` to Terminal.app.
- **Linux** -- an XDG `.desktop` file in
  `~/.local/share/applications/` with `Terminal=true` so the
  desktop environment opens it in its preferred terminal.

All three platforms get the same custom termapy artwork (a DB9
serial connector with a cable receding into the distance,
"termapy" wordmark in phosphor green) rendered from a single SVG
source.  Sub-commands:

- `/cfg.icon` -- create the launcher for the current cfg
- `/cfg.icon --force` -- overwrite an existing one
- `/cfg.icon.remove` -- delete the launcher for the current cfg
- `/cfg.icon.list` -- enumerate every termapy launcher this OS
  can see (works without a cfg loaded, for auditing)

When you create a config via the **New Config** dialog there's a
new tick-box -- *"Add a desktop / menu launcher for this config"*
-- so non-CLI users don't have to discover `/cfg.icon` at all.

Deleting a config via **Cfg picker → Delete** also auto-removes
any matching launcher, so the desktop doesn't accumulate dead
icons.

### New Config dialog grows with the terminal

The QuickSetup dialog used to be capped at 130 cells wide, which
on big screens forced the port-list formatter to drop columns
even when room was available.  It now scales with the terminal
(90% of screen, capped at 200 cells), re-renders columns on
resize, and preserves your selected port across the re-layout.

### Helpful "this cfg is from a newer termapy" warning

Loading a cfg created by a newer termapy used to produce a wall
of misleading warnings:

```text
Config warning: config_version: 22 (current is 21)
Config warning: unknown key: 'record_enabled' (typo?)
Config warning: unknown key: 'protocol' (typo?)
...
```

The "(typo?)" was wrong -- those were new schema fields, not
typos.  The warning now branches on the version comparison:
older configs migrate forward silently as before; newer configs
get one explicit upgrade hint with the correct command for the
install layout it detects (uv tool / pipx / pip / dev tree), and
the per-key noise is suppressed when the cfg is genuinely from
the future.

### 0.68.0 Improvements

- **`/cfg.icon` source refactor** -- the per-platform handler
  module shed ~30% of its post-feature LOC during same-day trim;
  clearer shared helpers (`_render_template`, `_already_exists`,
  `_by_platform`) without changing behavior.

## 0.67.0 (2026-05-18)

The theme of this release is making `.run` scripts first-class.  An
exploratory REPL session can now be captured to a `.run` file with
one command (or one button click), and the resulting script is
self-describing: a `#` comment block at the top serves as a Python-
style docstring, surfaced by `/run.list` and `/run.help <script>`.
Plus on-demand PyPI version checking, and a behind-the-scenes
refactor that collapses `/run`'s three host-specific implementations
into a single built-in.

### Record a session to a .run script

The biggest workflow win.  Three commands no longer needed:
"remember what I typed", "open editor", "copy-paste from
scrollback".

- **`/run.record <filename>`** captures every successfully-
  dispatched REPL or device command to the named `.run` file in
  the per-config `run/` directory.  Bare `/run.record` stops.
  Failed dispatches, typos, and `/run.record` itself are skipped
  so the script plays back cleanly.
- **TUI Record button** sits at the right edge of the REPL
  prompt -- green when idle, red ("Stop") while recording.
  Clicking pops a filename dialog.  Hide the button with
  `record_enabled: false` in the config; the REPL command still
  works regardless.
- **Durability**: file opens with `mode="x"` (refuse-if-exists --
  no surprise clobbers) and flushes after every write, so a
  crash mid-session leaves a partial-but-usable file on disk.
- **Single recording invariant**: starting a second recording
  while one is active is a clear error, not silent corruption.

Workflow: record a session, add a `#` docstring at the top of
the recorded file (see next section), and you have a reusable,
discoverable script.

### .run script docstrings (auto-discovery)

A contiguous block of `#` comments at the very top of a `.run`
file is the script's docstring -- mirrors Python's module
docstring shape.  First line is the summary, full block is the
long help.  Block ends at the first blank or non-comment line.

- **`/run.list`** now shows `filename -- one-line summary` for
  each script that has a docstring.  Scripts without one still
  appear, just without a summary -- the listing is never
  silently filtered.
- **`/run.help <script>`** prints the full docstring block.
  Accepts either the bare stem (`welcome`) or the full filename
  (`welcome.run`).  Undocumented scripts fail loudly ("no
  docstring; add # comments at the top") rather than silently
  printing nothing.
- **MCP catalog** picks up summaries, so an LLM choosing from a
  script library has something to read instead of guessing from
  filenames.

All eight demo scripts already started with `#` comments, so the
feature lit up automatically without any demo-content changes.

### On-demand PyPI version check

Termapy already nudges you in the background when a newer release
is available, but the cadence is 7 days and the path is TUI-only.
Two new commands ask PyPI on demand:

- **`/ver.latest`** prints just the latest PyPI version (bare
  data, scriptable via `$(L) <- /ver.latest`).  Symmetric with
  bare `/ver`, which reports the installed version.
- **`/ver.info`** prints the installed-vs-latest comparison line
  ("installed v0.66.0  ->  latest v0.67.0  (update available)" or
  "installed v0.67.0  (up to date; latest v0.67.0)").  Sets
  `CmdResult.value` to the latest PyPI version for scripting.

Both bypass the 7-day throttle (the user typed the command -- they
want a fresh answer) and surface network failure as a clear error
rather than silently succeeding.

### Internal: /run promoted to a built-in

`/run` was registered as a hook in three places (TUI's
`app_hooks.py`, CLI's `_register_hooks`, MCP's `_register_hooks`),
each with its own implementation reaching into adapter internals
(TUI's `@work`-decorated runner, CLI's synchronous wrapper, MCP's
inline lambda).  Adding or changing a `/run` subcommand meant
editing three files in lockstep.

Now `/run` is one builtin (`builtins/commands/run.py`).  Folder
subcommands (`.list` / `.dump` / `.show` / `.explore`),
`/run.help`, and `/run.legacy` are real sub_commands declared in
one place.  Host-specific behaviour (TUI's threaded execution vs
CLI/MCP's synchronous) lives on `TerminalHost._run_script`, which
TUI overrides with the `@work(thread=True)` variant that posts
overlay messages.  Three call sites collapse to one; ~190 lines
of duplicated host wiring removed.

### Internal: post-dispatch observer hook

`ReplEngine` now exposes `add_post_dispatch_observer` /
`remove_post_dispatch_observer` -- a list of `(line, result)`
callbacks fired after every dispatch.  `/run.record` is the first
consumer.  The same hook is the right shape for several future
features (audit log, `/!!` repeat-last-successful, MCP event
streams) -- built once, useful many times.  Observer exceptions
are caught and reported; a buggy subscriber can't break dispatch.

### Help-text consistency sweep

Audit of all 220 commands surfaced a few inconsistencies that
landed in one cleanup branch.

- **`proto.status` -> `proto.info`** (hard cut, no forwarder).
  Brings the lone holdout into the `.info` convention used by 8
  other commands (`cfg.info`, `port.info`, `mcp.info`,
  `profile.info`, `term.info`, `proto.crc.info`, `edit.info`,
  `ver.info`).
- **"Show" -> "Print" in help text** for 12 commands whose help
  meant "print to terminal."  Disambiguates from the `.show`
  subcommand family, which uniformly means "open in external
  viewer."  The "Show or set X" pattern for read/set fields
  stays (it's a different idiom).
- **`/var.list` and `/env.list`** are now declared as explicit
  aliases for bare `/var` and `/env`.  The duplicated help text
  was confusing -- one is the canonical form, the other says so.
- **`/cfg` "Show or change"** -> "Show or **set**" to match
  every other read/set command.

### `record_enabled` cfg key

Per the existing `cfg_enabled` / `run_enabled` / `proto_enabled`
pattern, `record_enabled: true` controls whether the Record
button appears in the TUI.  Users who don't want the button (or
who use only CLI/MCP) can hide it without losing the
`/run.record` REPL command.  Config version bumped to 21 with a
benign `setdefault` migration.

## 0.66.0 (2026-05-15)

Two themes drive this release: **CLI/MCP feature parity** (an LLM
client over MCP now has a usable command surface, not a stripped
subset) and **scripting actually works** (`CmdResult.value` is
populated everywhere a script would want to capture it).  A
breaking rename folds `/xmodem` and `/ymodem` under `/xfer`, and
the release pipeline is fixed so the publish workflow stops
showing red on every release.

### CLI / MCP feature parity

- **`/log.dump`, `/log.fingerprint`, `/log.show` are now built-in
  plugins** instead of TUI/CLI hooks.  MCP picks up builtins but
  not hooks, so before this release an LLM had no way to read the
  session log it was meant to be debugging.  `/log.show` stays
  gated on `gui_apps` so it correctly hides on headless MCP.
- **`/run.profile.*` family available in CLI.**  The five
  subcommands (`.dump`, `.list`, `.show`, `.explore`, `.cmd`)
  used to only register on the TUI host; CLI users running
  `/run.profile <script>` had no way to read the resulting
  CSV without switching to the TUI.  Handlers moved into a
  shared `run_profile_hooks` module so both hosts register the
  same code path.
- **`/run` callable from MCP.**  Added to `MCPHost._register_hooks`
  alongside the existing `/delay`.  An LLM can now trigger
  pre-defined `.run` automation files via
  `run_command("/run myscript.run")`.  `/run.list`, `/run.dump`,
  and `/run.legacy` ride along; `/run.show` and `/run.explore`
  register but stay `gui_apps`-gated.
- **Automated CLI/MCP parity tests.**  19 new tests in
  `test_cli.py` and `test_mcp_server.py` pin which commands are
  callable from which host and which capability gates apply.
  Replaces the per-branch manual smoke that had been driving the
  audit work.

### Scripting return values (`CmdResult.value`)

28 handlers across `seq.py`, `env_var.py`, `var.py`, `cfg.py`,
and `port.py` used to return bare `CmdResult.ok()`, which meant
the value-capture idiom (`$(X) <- /cmd args` and MCP's
`run_command(..., output="silent")`) saw `None` instead of the
data the command had just computed.  Affected commands now
return the formatted value the user sees:

- `/seq` returns the counter line; `/seq.reset` returns `"reset"`.
- `/var <name>` returns the variable value (`""` when undefined);
  `/var` returns newline-joined `NAME=value` pairs; `/var.set`
  returns the new value; `/var.clear` returns the count cleared.
- `/env.set` returns the new value; `/env.list <pattern>`
  returns matches; `/env.reload` returns the post-reload count.
- `/cfg <key>` returns the value; `/cfg key value` returns the
  new (or existing) value; `/cfg.list` returns newline-joined
  config names; `/cfg.explore` / `/cfg.show` / `/cfg.info`
  return the path opened.
- `/port <name>` returns the new port; `/port.disconnect`
  returns the last configured port (snapshotted before the
  tear-down); `/port.list` / `/port.info` / `/port.mode` /
  `/port.flow` / `/port.break` / `/port.chip` return the same
  multi-line text the user sees, via a new `_joined_value()`
  helper.

A scripted end-to-end smoke
(`tests/fixtures/value_capture.run` +
`tests/test_value_capture_e2e.py`) exercises every value path
through a real CLI subprocess and asserts the captured value
appears in stdout.  Verified to catch regressions by stashing
the source fix and watching the test fail.

### Breaking: `/xfer` consolidates file-transfer commands

`/xmodem.send`, `/xmodem.recv`, `/ymodem.send`, and `/ymodem.recv`
are gone.  The file-transfer family lives under `/xfer`:

```text
/xfer.root [path]             (unchanged)
/xfer.xmodem.send <file>
/xfer.xmodem.recv <file>
/xfer.ymodem.send <file> ...
/xfer.ymodem.recv {dir}
```

`/help xfer` describes XMODEM / YMODEM inline.  No legacy
forwarders -- `/xmodem` and `/ymodem` return `Unknown command`.

### `/color` -> `/term.color`

Continues the v0.64 rename pattern.  `/color` survives as a
hidden legacy forwarder.  Auto-run cfg strings (`on_connect_cmd`,
default scripts) are migrated.

### Release pipeline fix

The publish workflow has been showing red on every release back
through v0.64.0 -- `uv publish --check-url` does not actually
skip a duplicate upload, even when the wheel has been on PyPI's
Simple index for 24h.  Two changes:

1. `release_publish.py` now uploads to PyPI **before**
   `gh release create`, so the `release.published` event fires
   only after the file is on PyPI.
2. The workflow uses a Warehouse JSON pre-check
   (`pypi.org/pypi/<pkg>/<v>/json`) instead of the broken flag.
   HTTP 200 -> skip publish (with a `::notice::`); HTTP 404 ->
   the safety-net upload runs.

### CLI smoke coverage

`--version` and `--help` are now guarded by tests
(`TestVersionFlag`, `TestHelpFlag`).  `--help` is asserted to
exit 0, produce a multi-line block, and document every major
flag -- catches argparse rewires that silently drop a flag.

### Internal refactors

These are no-op for users; they show up in `ls src/termapy/`
as named subsystems instead of one 4225-line `app.py`:

- `app.py` is now ~3050 lines (was ~4225).  Extracted into:
  `app_hooks.py` (TUI REPL hooks), `capture_view.py`
  (modal capture display), `title_bar.py` (title-bar rendering),
  `pickers.py` (modal-picker callbacks), `info_views.py`
  (info-report modals).
- `MCPHost.run_command_async` inlined into the class body.
- Profile `transport` block dropped; wire-level settings live
  in cfg directly.
- `pic_map` parser inlined into the example plugin that used it;
  no callers remained in core.

## 0.65.1 (2026-05-14)

Maintenance release.  Drives the lint baseline to zero and hardens
the release process so it can't drift back.

### Code-hygiene baseline

- **ty diagnostics: 23 -> 0** across `src/termapy/`.  Touch
  points: annotate the monkey-patched `MCPHost.run_command_async`
  and `_run_lock` attrs, declare `TerminalHost.prefix` and
  `_setup_context` on the base, type the `typedef_to_catalog`
  mixed-value dict as `dict[str, Any]`, widen `format_kv_lines`
  rows to `Sequence` (covariant), narrow `demo_ndjson` args via an
  explicit local, switch the `UIHandle` host-wiring sites (app,
  cli, mcp) from method-shadowing dot assignment to the existing
  `_*_impl` pattern, drop the now-dead `screen_capture` gate from
  `get_screen_text`, swap `proto_debug.serial_io()` for the
  current `ctx.serial.io()` API, and import `PluginContext` via
  `TYPE_CHECKING` in `plugins/command.py`.
- **ruff issues: 32 -> 0.**  Mostly `F401` unused imports cleaned
  by `ruff --fix`; a handful of unused locals and a stray lambda
  assignment in `test_handles` needed manual deletes.

### Release-process gates

- **release_prep now hard-fails** if ruff or ty has any issues.
  Operators fix the source on a chore branch first; the release
  can't bake regressions into a published version.
- **Coverage % auto-refreshes** every release.  `measure_coverage_percent()`
  parses the `TOTAL ... N%` line from `pytest --cov`; the result
  flows into the README's test-coverage summary, the discussion
  paragraph, AND the shields.io coverage badge URL.
- **Coverage badge** moved from a misleading static
  `coverage-testing-yellow` sticker to a real `coverage-N%`
  shield with green / yellow / red thresholds (80+, 65-79, <65).
- Reconciled the README's pre-existing 67%/70% coverage drift
  (the discussion paragraph said 70%; the summary line still
  showed the hard-coded 67%) -- the next release_prep
  substitution applies cleanly to both.

### Profile-type vocabulary

- Demo's `LED` argument type renamed `onoff` -> `on_off` for
  snake_case consistency with the rest of the type vocabulary.
  Authoring guide updated.  HTML help rebuilt by this release.

### Internals

- `plugins/__init__.py` now re-exports `OUTPUT_LEVELS`,
  `LEVEL_FLAGS`, `format_kv_lines`, and `parse_output_level`
  directly from `termapy.plugins.output_levels` (the previous
  pass-through via `plugins.context` was redundant after the
  package split).
- Fixed a stray "you you" typo in the `protocol/crc_codegen`
  module docstring caught during the lint pass.

### 0.65.1 Docs

- CLAUDE.md Precommit + Release sections now spell out the
  ruff=0 / ty=0 gate and enumerate every figure release_prep
  auto-refreshes (test count, coverage %, ty count + color,
  per-module line counts, rounded UI line counts).

No user-facing API or CLI changes from 0.65.0.

## 0.65.0 (2026-05-14)

### Headline: profile-local typed args

Device profiles can now declare a top-level `types` block that
`typed_args[i].type` references by name.  Six kinds in the first cut:
`enum`, `int_range`, `float_range`, `str_length`, `pattern`, and a
`format_spec` stub wired to the protocol-format-spec language for
future binary-arg validation.  Five builtins (`int`, `float`, `bool`,
`hex`, `str`) remain available without declaration; custom names
cannot shadow them.  The MCP dispatcher validates bound `typed_args`
against the active profile's type registry before bytes hit the wire
-- bad values short-circuit to a structured failure naming the arg,
type, value, and command.  The catalog inlines a `type_info` field
per typed_arg so an LLM reading `termapy://commands.json` sees the
full contract without cross-referencing the top-level block.

### V2-only profile path: `/profile.load` absorbs `/include`

`/include` and its companion family (`/include.reload`,
`/include.list`, `/include.dump`, `/include.clear`) are retired.
`/profile.load` grows three new shapes that replace them:

- `/profile.load <path>` -- load from file (existing).
- `/profile.load cmd=<command>` -- fetch a v2 profile JSON from the
  connected device, install as the active profile.  Replaces
  `/include cmd=...`.
- `/profile.load` (no args) -- reload current source (file or cmd,
  whichever was last used).
- New: `/profile.save [<path>]` -- write the active profile to disk
  (default `<cfg_dir>/<cfg_name>.profile.json` so the next connect
  auto-loads it).  Warns when every command has `enabled: false`.
- New: `/profile.unload` -- clear the active profile.

The active profile is now the single source of truth for device
commands; the catalog reads from `active_profile.commands`.  Schema
is `profile_version: const 2` (v1 retired).

**Auto-migration**: cfgs with `auto_include_on_connect: true` AND
`device_json_cmd: <cmd>` get rewritten on first load to set
`mcp_on_connect_cmd: "/profile.load cmd=<cmd>"` so existing
auto-fetch behavior is preserved with zero manual intervention.

### MCP server hardening

- `format: "none"` is now **verify-silence**: the executor waits a
  short window (default 100 ms) and fails the call with a structured
  `unexpected_output` payload if the device replies anyway.  Catches
  stale profiles and firmware regressions instead of silently
  dropping bytes.  Override with `response.timeout_ms`; opt out
  entirely with `timeout_ms: 0`.
- `async_events` field included in every `run_command` response
  (push delivery; no more polling for unsolicited device events).
- `/profile.info` shows per-field cfg-vs-profile transport drift
  so silent-override confusion is visible at a glance.

### CLI / TUI

- New cfg flag `validate_typed_args` (default false) opts into
  CLI-side typed-arg validation, mirroring MCP semantics.  Off keeps
  raw access (device errors are the source of truth); on catches
  bad values before the wire.
- Disconnect banner now names the port: `Disconnected: COM4`
  mirroring `Connected: COM4 ...`.
- `cfg_data_dir()` refuses to live-activate a cfg path inside the
  installed termapy package (no more accidental source-tree pollution
  from `termapy --cfg src/termapy/builtins/demo/demo.cfg`).

### Internals reorganized into library-shaped subpackages

Three top-level grab-bags became self-contained subpackages with
public-API re-exports.  No consumer code changes (existing imports
keep working via re-exports); the new layout positions each
subpackage as a viable standalone PyPI release when ready:

- `termapy.profile` -- schema, loader, type registry, matcher.
- `termapy.protocol` -- format-spec parser, CRC catalog (64
  algorithms) + codegen, .pro runner, visualizer loader.
- `termapy.usb` -- USB lookup tables (manufacturer alias, VID/PID
  -> chip info, VID -> vendor name + ~3,400-entry fallback).
- `termapy.dialogs` -- monolithic `dialogs.py` split per-class.

### Migration

- `config_version` bumped 16 -> 17.  Drops `auto_include_on_connect`
  and `device_json_cmd`, optionally rewriting them into
  `mcp_on_connect_cmd`.  Both retired keys land in `DEPRECATED_CFG`
  with helpful messages for hand-edited cfgs.
- `migrate_json_to_cfg` tightened to strict exact-name match
  (`<dir>/<dir>.json`) so profile files aren't renamed during
  migration.

### Other polish

- `FolderSpec` defaults flipped to the common case so FOLDERS lists
  declare only exceptions.
- Demo's `AT+HELP.JSON` publishes a `types` block, demonstrating
  the new contract end-to-end.
- Authoring guide gains a "Drafting a profile with an AI" section.
- ARCHITECTURE.md fully refreshed to reflect post-refactor tree;
  release scripts updated to handle subpackage line counts.

## 0.65.0 (2026-05-14), continued

### Added

- **``-e`` / ``--exec`` one-shot CLI mode** -- ``termapy --cli <cfg>
  -e "AT+INFO"`` connects, dispatches a single command, prints the
  response to stdout, and exits with status 0 (success) or 1
  (failure).  Implies ``--cli`` and ``--no-color``; suppresses the
  connect banner, input echo, and cfg-driven autorun so captured
  stdout contains only the command's output.  Pair with
  ``request_mode=true`` cfg for JSON-envelope output.  Mutually
  exclusive with ``--run``.  Fills the long-standing capability gap
  behind ``--cli``: previously the only way to run a single command
  non-interactively was to write a one-line ``.run`` file.

- **``ctx.is_oneshot``** -- ``PluginContext`` callable that returns
  ``True`` when the host is in ``--run`` or ``--exec`` mode (false
  for interactive TUI / CLI REPL).  Plugins authoring chatty
  on-connect logic can read this to suppress output that would
  corrupt captured stdout.

### Changed

- **``PluginContext`` namespaced capability handles (breaking for
  external plugins)** -- the old flat ``ctx`` surface (~50 fields like
  ``ctx.write``, ``ctx.serial_io``, ``ctx.cap_dir``, ``ctx.notify``) is
  replaced by five capability-domain handles: ``ctx.io``, ``ctx.serial``,
  ``ctx.fs``, ``ctx.ui``, and ``ctx.engine``.  Plugin authors now write
  ``ctx.io.write(...)``, ``ctx.serial.io()``, ``ctx.fs.cap_dir``,
  ``ctx.ui.confirm(...)``, etc.  Plugin author surface drops from ~50
  visible names to 12.  TUI-only methods on ``ctx.ui`` raise
  ``MissingCapability`` when called from CLI without declaring the
  matching capability on ``Command.needs``, replacing today's silent
  no-ops with hard failures.  See [Writing
  Plugins](src/termapy/help/writing-plugins.md) for the new shape.

- **``plugins.py`` split into ``plugins/`` package** -- the
  ~1700-line monolith becomes a 12-file package with clear domains:
  ``context.py`` (PluginContext), ``command.py`` (Command, CmdResult,
  Transform, Directive), ``capabilities.py`` (CapabilitySet,
  MissingCapability), ``loader.py`` (discovery), ``output_levels.py``
  (silent/quiet/normal/verbose), and ``handles/`` (the five capability
  handles).  All public re-exports preserved at ``termapy.plugins``.

- **``builtins/plugins/`` renamed to ``builtins/commands/``** -- removes
  the long-standing confusion between the framework package
  (``src/termapy/plugins/``) and the directory of built-in command
  modules.  37 command files moved.  No user-facing change.

- **CLI mode no longer loads Textual** -- ``_run_cli_mode`` moved from
  ``app.py`` to ``cli.py``, and ``_run_tui_mode`` is now lazy-imported
  from ``entry.py`` only when the user picks TUI.  ``termapy --cli -e
  "/help"`` previously pulled in 144 textual modules (~370ms of import
  time); now it loads zero.

- **``--cli`` argparse help text** -- now reads "Use plain-text mode
  instead of the TUI (interactive REPL by default; pair with --run
  or --exec for one-shot)" so the interactive-REPL semantics are
  obvious from ``termapy --help``.  No flag rename; the umbrella
  "CLI mode" label now covers both REPL (default) and one-shot
  (--run / --exec) forms.

- **Connect-time autorun gate** -- the cfg-driven autorun checks
  (``device_json_cmd`` auto-include, ``on_connect_cmd``, the help
  banner) previously skipped only ``--run``.  They now uniformly skip
  any one-shot mode via ``CLITerminal.is_oneshot``, so ``--exec``
  output is never polluted by autorun output.

## 0.64.0 (2026-05-01)

CLI and output-system overhaul.  The pre-0.64 boolean ``verbose`` toggle
and the all-or-nothing ``.quiet`` suffix are replaced by a single
monotonic dial -- ``silent`` < ``quiet`` < ``normal`` < ``verbose`` --
that works the same way at three scopes (session default, per-call
suffix, per-call flag).  ``termapy --ports`` gains a stable JSON shape
with multi-axis filters, and the new ``vendor`` / ``location`` /
``driver`` fields make port identification practical when you have
identical adapters or unrecognized chips.  ``--watch`` is much
lighter on CPU (3-4% during a session, was ~50% on multi-port hosts)
thanks to a fast-gather path that skips the per-port in-use probe;
user-observable reaction time is bounded by Windows USB-enumeration
latency, which polling can't move.  Old command
names continue to work as hidden forwarders, with ``/run.legacy``
extended to rewrite them.

### 0.64.0 New Features

- **Four-level output dial** -- ``/term.output {silent|quiet|normal|
  verbose}`` replaces the boolean ``/term.verbose`` toggle.  Each level
  adds a channel: ``silent`` shows nothing (script consumers read
  ``CmdResult.value``), ``quiet`` shows the answer, ``normal`` adds bulk
  data output, ``verbose`` adds progress chatter.  The same vocabulary
  works as a per-call flag (``cmd --quiet``) or suffix (``cmd.quiet``);
  the universal level dispatch means every command accepts them
  without per-handler setup.  CLI startup flags ``--silent`` /
  ``--quiet`` / ``--verbose`` set the default before the REPL boots,
  which matters most for ``--run`` script invocations.

- **``--ports --json`` with stable schema** -- one JSON object per port
  with snake_case keys, ``null`` for unknown values (not omitted),
  numeric ``vid`` / ``pid`` plus the formatted lowercase-hex ``vid_pid``
  string, and a boolean ``in_use``.  Schema is documented in
  ``help/cli.md`` and treated as API for scripts.  ``--chips --json``
  similarly emits the bundled chip lookup as structured records.

- **Multi-axis port filters** -- ``--vid`` / ``--pid`` / ``--mfg`` /
  ``--sn`` AND-compose with each other and with the existing
  ``--ports <name>`` filter.  Hex flags accept ``0x0403`` or ``0403``;
  ``--mfg`` is a case-insensitive substring; ``--sn`` is exact.
  Distinct exit codes for "bad input" (2) and "no match" (1) so CI
  pipelines can distinguish typo from missing-device.

- **Vendor / location / driver columns** -- three new fields on every
  port record, surfaced in ``--ports``, the JSON output, both port
  pickers (PortPicker and QuickSetup), and the title-bar port hover
  tooltip.

  - ``vendor`` is the silicon-vendor name resolved from the VID via a
    new curated ``usb_vendor`` table (~30 entries covering FTDI,
    Silicon Labs, WCH, Microchip, Microsoft, Espressif, ST, NXP, ...).
    Independent of the descriptor / driver-INF ``manufacturer`` string,
    so a Microchip USB-CDC chip running on Microsoft's ``usbser.sys``
    correctly reports ``Microchip`` as the silicon vendor while
    ``manufacturer_raw`` still preserves the literal ``Microsoft``.

  - ``location`` is the bus path (``1-2.3`` on Linux,
    ``Hub_#0009.Port_#0004`` on Windows after registry fallback for
    FTDI, hex location ID on macOS).  Disambiguates two physically
    distinct adapters that share VID/PID/SN, which cheap clones and
    duplicate-of-the-same-product scenarios both produce.

  - ``driver`` is the bound kernel module (Linux) or service name
    (Windows): ``ftdi_sio``, ``cdc_acm``, ``cp210x``, ``FTSER2K``,
    ``usbser``, etc.  Surfaces driver-binding problems at a glance.

- **DEMO synthesis for hardware-free CI** -- ``termapy --ports DEMO
  --json`` and ``termapy --info DEMO`` now return synthetic records
  for the reserved virtual port names so CI pipelines can exercise
  the CLI without plugging in real hardware.  Bare ``--ports`` (no
  filter) does NOT include DEMO -- it appears only when explicitly
  named, the same way pyserial's ``loop://`` URL handler is reachable
  but not enumerated.

- **``--watch`` lighter on CPU** -- the watch loop previously called a
  per-port ``_check_in_use`` probe that opens each port via
  ``serial.Serial()`` to detect contention.  On Windows this is
  ~250 ms / port (driver init on each ``CreateFile``), so gather
  scaled linearly with port count and consumed ~50% CPU during a
  watch session on a multi-port host.  A new fast-gather path skips
  the in-use probe for the watch loop only -- ``--ports`` and
  ``--info`` keep the full check -- so gather drops from 250+ ms to
  ~7 ms regardless of port count, and CPU during watch falls to
  ~3-4%.

  Note: this does **not** lower user-observable hot-plug reaction
  time meaningfully on Windows.  ``comports()`` itself returns stale
  data for 1-3 seconds after a USB event (longer for FTDI, whose
  driver does an EEPROM-read handshake on every connect), so the
  floor is OS USB-enumeration latency, not termapy's polling loop.
  Reaching that floor would require event-driven APIs (``WMI
  Win32_DeviceChangeEvent``, ``RegisterDeviceNotification``), and
  even those fire only after the driver finishes init -- so the
  practical improvement on Windows would be small.  Linux with
  ``udev`` events would benefit more; future work.

- **``/port.connect`` and ``/port.disconnect``** -- ``/port.open`` and
  ``/port.close`` are renamed to match the user-facing language already
  used in status messages (``Connected:`` / ``Disconnected.``).  Old
  names keep working as hidden forwarders.

- **Three-field manufacturer breadcrumbs** -- the ``--ports --json``
  record now exposes ``manufacturer_raw`` (literal descriptor / INF
  string), ``manufacturer`` (column-friendly aliased short form), and
  ``vendor`` (silicon vendor by VID).  These often agree; when they
  diverge -- typically because a device uses a generic class driver --
  all three are visible so engineers can spot the layering instead of
  having one source silently override the others.

### 0.64.0 Improvements

- **Faster CLI startup** -- the import-discipline guard for
  ``termapy.cli_flags`` is now mechanically enforced by a test that
  fails if Textual / Rich / prompt_toolkit ever sneak into the
  ``termapy --ports`` import path.  Cold-start under 50 ms is
  preserved.

- **Migration forwarders and ``/run.legacy`` updates** --
  ``/verbose on|off`` continues to work, translating to
  ``/term.output verbose|normal``.  ``/term.verbose`` similarly.
  The old "set silently" idiom (``echo.quiet on``, ``term.echo.quiet
  on``) is now recognized by ``/run.legacy --fix``, which rewrites it
  to the ``.silent`` form.  Existing ``.run`` scripts continue to
  work; migrate at your own pace with ``/run.legacy *``.

- **Port pickers widened to 130 columns** -- the QuickSetup ("New
  Config") and PortPicker dialogs gain horizontal space for the new
  vendor/location columns.  ``DROP_ORDER`` reprioritized so vendor
  outranks chip / vid_pid / driver when narrow -- ``Microchip`` in
  9 characters beats ``04D8:9036`` or a 32-character chip name when
  the row is squeezed.

- **FTDI Windows location recovery** -- pyserial returns ``None`` for
  ``location`` on FTDI ports because the FTDIBUS driver hides bus-
  location info from SetupAPI.  termapy now falls back to the registry:
  reads the FTDI device's ``ContainerID``, walks ``HKLM\\SYSTEM\\
  CurrentControlSet\\Enum\\USB`` for the matching USB partner node,
  and reads ``LocationInformation`` from there.  Strings are
  normalized so hub appears before port (``Hub_#0009.Port_#0004``,
  not ``Port_#0004.Hub_#0009``) to match natural reading order.

## 0.63.1 (2026-04-29)

Documentation-only patch release.  Sync of the bundled in-app help
with the v0.63.0 UI changes -- title-bar button labels (``Help``, no
longer ``?``, plus the relocated Exit ``X``), the new ``Ctrl+Shift+1..5``
hotkey aliases, the ``/term.*`` namespace, and one-line entries for
the new commands (``/run.legacy``, ``/credits``, ``/var.list``, plus
the chip-aware ``/port.list`` table).  No code changes.

## 0.63.0 (2026-04-29)

REPL UX overhaul.  Termapy's title-bar buttons, pickers, and command
popup are now reachable from typed commands, with parity between TUI
and CLI.  Display and session toggles consolidate under a new
``/term.*`` namespace, session logs gain a ``/log.*`` family for
inspection, and ``/proto.crc.find`` identifies an unknown CRC algorithm
from a captured packet.  Old command names keep working as hidden
forwarders, with a ``/run.legacy`` tool to find and rewrite them in
existing scripts.

### 0.63.0 New Features

- **``/term.*`` namespace** -- display and session toggles consolidate
  under one namespace, matching ``/port.*`` and ``/cfg.*``.  Nine
  subcommands cover the ground that used to be scattered across
  top-level commands: ``echo``, ``line_no``, ``line_endings``,
  ``verbose``, ``timestamps``, ``hex``, ``encoding``,
  ``send_bare_enter``, ``info``.  The old names (``/echo``,
  ``/line_no``, ``/show_line_endings``, ``/verbose``) keep working as
  hidden forwarders -- they redirect transparently to the ``/term.*``
  equivalents and emit a one-time dim note suggesting the new spelling.

- **``/run.legacy`` migration tool** -- scans a ``.run`` script for
  old command names and either reports or (with ``--fix``) rewrites
  in place.  ``/run.legacy *`` scans every script in the config's
  ``run/`` directory in one pass, so a project full of pre-0.63
  scripts can be migrated with a single command.

- **Bare command opens a picker** -- ``/cfg`` ``/run`` ``/proto``
  ``/port`` (no args) open the matching picker dialog in TUI mode and
  fall through to ``/help <name>`` in CLI mode, with parity across
  all four.  Each command gains a ``.help`` subcommand that prints
  the same long help plus an ``AVAILABLE FILES`` tree of what's
  actually in the relevant folder.  ``/cfg.show`` is new, opening the
  loaded config in the system viewer for symmetry with
  ``/run.show`` / ``/proto.show`` / ``/ss.show``.

- **``/log.*`` namespace for session-log inspection** -- alongside
  the existing ``/log.clear``:

  ```text
  /log.show         opens the session log in the system viewer
  /log.dump {N}     prints the entire log (or last N lines) to terminal
  /log.fingerprint  writes OS, terminal, Python, termapy, config,
                    and serial port state to the log so old logs
                    are unambiguous when read back later
  ```

  Plus ``/term.log <text>`` for annotating the log without echoing
  to screen -- useful for markers, timestamps, and notes that are
  only interesting on later review.

- **``/proto.crc.find``** -- identify an unknown CRC algorithm from
  a captured packet.  Accepts ``bin=<hex>`` (tries trailing 1/2/4
  bytes as CRC, both endians) or ``asc=<text>`` (trailing 2/4/8
  chars as hex-ASCII CRC).  Iterates all 64 catalogue algorithms,
  collapses catalogue aliases to one canonical line, and prints the
  source-code generation command when exactly one algorithm matches.

- **Title-bar Exit, config-gated buttons** -- the Exit button moves
  out of the bottom bar and into the title bar as a red ``X``,
  positioned by OS convention (top-left on mac/linux, top-right on
  Windows).  The ``?`` help button is renamed to ``Help`` and moves
  after the ``Cfg`` / ``Run`` / ``Proto`` trio.  New config booleans
  ``cfg_enabled`` / ``run_enabled`` / ``proto_enabled`` (default
  true) hide the corresponding title-bar buttons for projects that
  don't use them.

- **``/proto.crc.find`` attribution & ``/credits``** -- a new
  ``ACKNOWLEDGMENTS.md`` page (bundled into help) names the projects
  Termapy depends on: Greg Cook (reveng CRC catalogue), Will McGugan
  / Textualize (Textual + Rich), Jonathan Slenders (prompt_toolkit),
  Chris Liechti (pyserial).  ``/credits`` prints it in-terminal.
  The Help button tooltip is restructured into a colored Rich table
  with author attribution.

### 0.63.0 Improvements

- **Animated ``/delay`` progress bar in TUI** -- the CLI has had
  ``[####....] 3s/10s`` for a while; the TUI now shows the same bar.
  Interactive ``/delay`` renders into the status bar; script
  ``/delay`` appends to the script overlay so
  ``delay.run [1/4] [bar]`` stays in one line.

- **Escape dismisses every modal** -- ``ConfigEditor``,
  ``MarkdownViewer``, ``QuickSetup``, ``NamePicker``, and the proto
  debug screen now accept Escape as an alternate dismiss key
  alongside Ctrl+Q.

- **Filtered command popup** -- clicking the ``/`` button with
  ``po`` typed in the input now shows only commands containing ``po``
  (``/port``, ``/proto``, ``/stop``, ...) instead of the full list
  from the top.  ``/po`` and ``po`` behave identically; arguments
  past the first token are ignored.

- **Ctrl+Shift+1..5 hotkeys** replace the unreliable ``Alt+F*``
  aliases for Help/Cfg/Run/Proto/Edit-Config.  F-keys remain primary;
  the ``Ctrl+Shift+digit`` aliases survive VS Code's terminal capture
  via ``modifyOtherKeys`` / csi-u.  The VS Code detected banner now
  labels each shortcut so users know what ``Alt+P`` / ``Alt+S`` /
  ``Alt+T`` actually do.

- **Richer ``/port.list``** -- now uses the picker-style table
  (PORT / MFG / DESCRIPTION / CHIP / SPEED / VID:PID / SN, with
  terminal-width-aware column drop) -- same format as bare ``/port``
  and the ``--ports`` CLI flag.  The zero-config welcome screen
  picks up the richer output for free.

- **``cli_intellisense`` -> ``cli_completion`` rename** --
  IntelliSense is a Microsoft trademark, and "completion" is the
  accurate name anyway (tab completion + auto-suggest + help
  toolbar).  Migration v13 -> v14 handles the rename for existing
  configs.

- **``/proto.crc.help`` -> ``/proto.crc.info``** -- the command
  shows algorithm parameters, not command help, so the name was
  misleading.

- **Command and error-message consistency audit** -- ``{on|off}``
  spellings are uniform (no inner spaces, all toggles optional).
  Error messages adopt sentence case and a small set of standard
  phrasings (``Unknown X`` / ``Invalid X`` / ``X not found`` /
  ``No X loaded.`` / ``Usage: /cmd ...``).  ``/var.list`` added as
  an explicit alias for bare ``/var`` listing.

- **New ``Environment & compatibility`` help page** -- one place
  for OS support, terminal emulators, VS Code quirks, macOS
  Option-as-Meta, KVM cross-platform keyboards, and SSH/WSL/container
  notes.  Replaces the inline VS Code block that used to live in
  ``getting-started.md``.

- **``FileTree`` extracted to ``tree_render.py``** -- single source
  of truth for box-drawing connectors, dim/cyan/blue style triplet,
  and child-indent pattern that used to be duplicated between
  ``cfg._build_tree`` and ``help.append_files_section``.  Pure
  module, no Textual or serial deps; 14 new unit tests.

- **Loopback integration tests** -- 7 new tests using pyserial's
  ``loop://`` URL exercise the termapy <-> pyserial send path:
  line-ending config, ``/raw`` bypass, CRC append via
  ``/proto.send``, latin-1 encoding on the wire, plain round-trip.
  ``/cap.bin`` with exact byte-count targets so captures close on
  target-hit (reliable) rather than timeout.

## 0.62.0 (2026-04-19)

CLI-mode release.  Termapy's ``--cli`` frontend gained a lot of
polish: it now runs without a config file, knows how to switch
configs in a live session, keeps long device responses from
colliding with the next prompt, and got one bug fix that was
actively breaking ``help``-style commands on firmware.  The
``cfg["port"]`` field learned to take USB serial numbers with
pipe-separated fallback chains, and every folder-owning command now
exposes the same ``list / explore / show / dump / clear`` subcommand
family.

### 0.62.0 New Features

- **USB serial numbers in the port field** -- ``cfg["port"]`` now
  accepts a USB serial number (``"A1B2C3D4"``) in addition to a
  device name, with a ``|``-separated fallback chain:

  ```json
  "port": "A1B2C3D4|COM3"
  ```

  *"Prefer serial number A1B2C3D4; if it's not connected, fall back
  to COM3."*  Stable across replugs, stable across machines, stable
  across reboots.  Resolution happens at every connect, so
  unplug/replug events automatically find the device's new COM
  number when the SN survives.  Composes cleanly with environment
  expansion: ``"$(env.DEVICE_SN)|COM3"`` works.  Ambiguous serial
  numbers (two devices sharing ``"0001"`` from cheap CH340 clones)
  are a hard error naming both colliding devices, not a silent
  guess.

- **Zero-config ``--cli`` mode** -- ``termapy --cli`` with no config
  file used to print ``"no config found"`` and exit.  Now it shows
  a welcome banner listing available ports, names the built-in
  defaults (115200 N81 cr noecho), and hints at ``/port.open
  <name>``.  You can talk to a serial device without ever writing a
  ``.cfg`` file.

- **``/cfg.load <name>``** -- switch configs inside a live CLI
  session.  Pairs with zero-config mode: ``termapy --cli`` ->
  ``/cfg.load myproj`` -> you're in the project.  No more exiting
  and re-running to change configs.

- **``/port.open`` line-ending + echo tokens** --
  ``/port.open COM4 9600 N81 crlf echo`` sets baud + frame mode +
  line ending + echo in one command.  New tokens: ``cr`` / ``lf`` /
  ``crlf`` for line ending, ``echo`` / ``noecho`` for echo.  Port
  name must come first; everything else is order-independent.

- **Uniform folder subcommand family** -- every folder-owning
  command (``/ss``, ``/run``, ``/proto``, ``/cap``, ``/cfg``,
  ``/plugin``, ``/app``) now exposes the same shape:

  ```text
  /<folder>.list       list files
  /<folder>.explore    open folder in file manager
  /<folder>.show       open newest file in system viewer
  /<folder>.dump       print newest (or named) file to terminal
  /<folder>.clear      delete all files (only on ss, cap, prof)
  ```

  Which of show/dump/clear is exposed follows the folder's nature:
  user-authored folders (run/, proto/, plugin/) don't get a
  ``.clear``; machine-generated folders (ss/, cap/, prof/) do.  No
  more guessing whether it's ``.configs`` or ``.dir`` or ``.list``.

### 0.62.0 Improvements

- **Long device responses no longer chop the next prompt** -- a
  device streaming 40+ lines of ``help`` output in ``--cli`` mode
  used to race with prompt_toolkit's prompt redraw and leave the
  prompt overlaid mid-stream.  The interactive loop now runs under
  prompt_toolkit's ``patch_stdout`` so reader-thread output gets
  buffered and inserted above the active prompt instead of
  colliding with it.  The TUI was never affected (it has a
  separate input widget); only ``--cli`` had this bug.

- **``/port <SN>`` status line names the actual device** -- when
  you typed ``/port A1B2C3D4``, the status said ``Port changed to
  A1B2C3D4 (session)`` even though you were actually on COM4.
  Now says ``Port changed to COM4 (session)``, matching the
  already-correct connect banner.

- **``termapy>`` prompt in zero-config** -- previously the CLI
  prompt read ``none>`` when no config was loaded (the ``$(CFG)``
  variable fell back to the literal ``"none"``).  The zero-config
  fallback is now ``"termapy"``, so you see ``termapy>`` instead.

- **Bottom toolbar removed** -- prompt_toolkit was reserving a
  full-width row below the prompt for a help tooltip that never
  populated.  The completion dropdown (still there, via Tab) is
  scaled to terminal height: 8 rows of dropdown on a 40+-line
  terminal, 4 rows on smaller, 0 (no dropdown) below 10 rows.

- **Empty ``"port": ""`` in configs now warns** -- a valid port is
  any of: literal device name, USB serial number, reserved name
  (``"DEMO"``, ``"DEMO_FAIL"``), or pyserial URL.  Empty string is
  invalid and now produces a validation warning on config load.
  The zero-config CLI path is the only legitimate place ``port=""``
  appears; it synthesizes in memory and never persists.

- **CI publish workflow handles PyPI double-upload** --
  ``release_publish.py`` publishes to PyPI from the dev machine,
  then GitHub's ``release:published`` event triggers the Actions
  workflow which tries to upload again.  Previously the second
  upload failed with "file already exists" and the workflow showed
  red on every release.  Now uses ``uv publish --check-url`` which
  detects the already-published file and exits 0.

### Breaking changes

- ``/cfg.configs`` renamed to ``/cfg.list``.
- ``/ss.dir`` removed; use ``/ss.list`` (which actually lists files,
  not just the folder path).
- The ``/cfg.<folder>`` listing subtree is gone --
  ``/cfg.run``, ``/cfg.ss``, ``/cfg.proto``, ``/cfg.cap``,
  ``/cfg.prof``, ``/cfg.plugin``, ``/cfg.viz`` and their
  ``.dump/.show/.explore/.clear`` children.  Use top-level
  ``/run.list``, ``/ss.list``, ``/proto.list``, ``/cap.list``,
  ``/plugin.list``, etc. instead.

## 0.61.0 (2026-04-18)

Quality-of-life release.  Termapy now tells you when a new version is
available on PyPI, consolidates its own app-level state (update checks,
recent configs, window geometry) into a single `state.json` that you
can inspect with the new `/app` command, names the process holding a
locked port on Unix, and makes the command palette a little smarter on
non-Linux platforms.  Under the hood, the `cmd_prefix` override is now
fully plumbed so users with a non-`/` prefix see it everywhere in help
output.

### 0.61.0 New Features

- **PyPI update check + Update title-bar button** -- termapy quietly
  checks PyPI on startup (no network call blocks the UI) and, when a
  newer release is available, lights up an `Update` button in the
  title bar.  Clicking it jumps straight to the installation docs so
  you can see how to upgrade for your install method.  The check runs
  at most once a day and is fully opt-out via `update_check: false`.
- **`/app` command + `state.json`** -- app-wide state (last-seen
  version, recent configs, update-check timestamp, window geometry,
  custom buttons) now lives in a single `state.json` under the
  user-level app directory instead of scattered files.  The new
  `/app` REPL command lets you query or edit any field interactively:
  `/app`, `/app recent`, `/app.set custom_button_4 "/port.info"`, etc.
- **Friendlier "port in use" errors** -- when the OS refuses to open
  a port because another process has it, termapy now reports which
  process on Linux / macOS (via `lsof`).  Instead of a bare
  `PermissionError`, you get `Cannot open /dev/ttyUSB0: permission
  denied (held by arduino, PID 12847)`.
- **Smarter `/` palette** -- the command palette hides Linux-only
  commands (`/port.latency_timer`, `/port.permissions`) on macOS and
  Windows so they don't clutter the view with never-applicable rows.
  Help text is column-aligned at position 50 for a tidier two-column
  look at wider terminal widths.
- **Plugin-source labels in startup status** -- the green startup
  banner now annotates each plugin with its origin (`builtin`,
  `global`, `config`) so you can see at a glance where a custom
  command came from when a config pulls plugins from multiple
  sources.
- **`TERMAPY_DEMO_FLEET` environment variable** -- set this and
  `--ports`, `--watch`, `--info`, and `/port.list` enumerate a
  fixed three-port synthetic fleet (FTDI FT232R on COM3, Silicon
  Labs CP2102 on COM4, Microsoft USB Serial on COM7) instead of
  real hardware.  Handy for docs, screenshots, bug reports, or
  trying the tool before you own an adapter.  Sibling to the
  existing `port: DEMO` (fake open) config value.

### 0.61.0 Improvements

- **`cmd_prefix` override is now complete** -- users with a non-`/`
  prefix in their config (`cmd_prefix: "!"`) previously saw stray
  `/` literals in help output, search hits, subcommand listings,
  and CRC error messages.  Every help-rendering site now runs the
  live prefix through the same interpolation helper, and the plugin
  source strings use a `{prefix}` sentinel that's substituted at
  render time.  A new end-to-end test proves dispatch + output
  both honor the override.
- **Friendlier CRC error messages** -- `/proto.crc.c`,
  `/proto.crc.python`, `/proto.crc.rust`, `/proto.crc.calc`, and
  `/proto.crc.help` now fail gracefully and point you at
  `/proto.crc.list` when you pass an unknown algorithm name
  (previously some paths crashed or leaked the `{prefix}`
  placeholder to the screen).
- **`proto_frame_gap_ms` now has a default** -- previously a fresh
  config was missing this key and `/proto.send` would complain;
  it now defaults to 50 ms so the first thing you try works.
- **Better shutdown hygiene** -- race conditions between the reader
  thread firing a final callback and the Textual widget tree
  tearing down are now caught by a dedicated `SHUTDOWN_RACE` tuple
  instead of a broad `except Exception`; and `open` /
  `xdg-open` child processes are reaped by a daemon thread so they
  don't leak zombies when you close help or a capture file from
  the TUI.
- **Deprecated vs. mistyped config keys** -- the config validator
  now distinguishes keys that *used to be real* (deprecated --
  silently dropped with a yellow hint) from keys that are likely
  typos (flagged in red with a did-you-mean suggestion).
- **Release-tooling improvements** -- the release script now
  asserts HTML help freshness after rebuild so stale `*.html` can't
  slip into a tag, and a new `scripts/check_dep_updates.py` surfaces
  outdated dependencies for pre-release review.

## 0.60.0 (2026-04-17)

Command-line release.  Termapy now has a set of one-shot shell flags --
`--ports`, `--watch`, `--info`, `--chips`, `--check` -- that skip the TUI
entirely and print plain text to stdout, so you can answer "what's plugged
in?" from a shell or script without waiting on Textual.  The flags pay
only pyserial's import cost and start fast.

### 0.60.0 New Features

- **`termapy --ports`** -- one-line-per-port table matching the in-app
  port picker.  Filter to a single port with `--ports=COM4`.  Row width
  adapts to the terminal so narrow windows drop low-priority columns
  (speed / chip / vid_pid) before wrapping.  Physical ports only --
  pyserial URL handlers remain a config-side concern.
- **`termapy --watch`** -- live log of port events; start watching,
  plug the cable in, see which COM number it got.  One-character
  event markers (`+` plug, `-` unplug, `~` chip re-EEPROM, blank for
  baseline and open/close transitions) make plug events punch out
  of the stream visually.  `Ctrl+C` to exit.
- **`termapy --info`** -- full per-port chip dump (same data as
  `/port.chip`), identifies chip model, USB speed class, serial
  number, and VID:PID.  Unknown chips print the VID:PID so you can
  identify them manually and nudge you to file an issue so the
  lookup table can grow.
- **`termapy --chips`** -- dump the USB-serial chip lookup table;
  `--chips=ftdi` filters to substring matches.
- **`termapy --check`** -- validate your config and print a JSON
  status line without launching the TUI.
- **USB manufacturer / serial-number columns in the picker** --
  the port picker and `/port.chip.list` now show USB serial numbers
  and an aliased manufacturer column (FTDI / MSFT / SiLabs) for
  faster disambiguation between identical cables.

### 0.60.0 Improvements

- **Command-Line Flags help page** -- a new page in the docs
  walks through `--ports`, `--watch`, and `--info` with real
  captures and an annotated marker-column legend.
- **Faster CLI startup** -- the entry point and all print-and-exit
  flags have been split into Textual-free modules, so `termapy --ports`
  no longer pays the ~300 ms / 40 MB cost of importing Textual.
  `python -m termapy --help` now answers in stdlib+pyserial time.
- **Cleaner config-path resolution** -- `find_config`, `resolve_config`,
  and `infer_config_from_run_file` moved to their own Textual-free
  module, eliminating a previously-duplicated copy in the CLI.

## 0.59.0 (2026-04-16)

Help-system release.  Every built-in command's `/help` page now opens with a one-line live status, device commands brought in by `/include` become first-class citizens in both `/help` and `/search`, and the device JSON schema picks up an optional version field so firmware updates automatically refresh the cache.

### 0.59.0 New Features

- **Dynamic help** -- `Command.long_help` (and `PluginInfo.long_help`) now accepts a callable `(PluginContext) -> str` as well as a static string. Callables are invoked at render time so a command's DESCRIPTION section can reflect live runtime state (loaded files, current connection, cached counts). Existing static-string declarations are unchanged. See `writing-plugins.md` for the pattern.
- **Dynamic help on built-in commands** -- `/help` for `/cfg`, `/port` and each port subcommand, `/include`, `/cap.*`, `/ss`, `/run.edit`, `/proto` (+ subcommands), `/edit.run|proto|plugin`, `/var`, `/env`, and `/seq` now opens with a green single-line status reflecting the current state (active cfg name, connected port, counter count, file counts in the relevant folder, etc.). Single-value commands show only the state line; multi-option commands keep their existing prose.
- **Dynamic-help helpers** -- new `termapy.help_dynamic` module supplies small reusable building blocks (`state_line`, `folder_line`, `port_status`, `cfg_status`, `ns_count`, `compose`, `green`) so plugin authors can wire dynamic DESCRIPTION content in one or two lines. See `writing-plugins.md`.
- **Target-command parity** -- `/include`'d device commands now support optional `long_help` and `flags` fields in their JSON. `/help <target>` renders a full man page (NAME, SYNOPSIS, DESCRIPTION, FLAGS, source marker) when those fields are present. `/search` indexes target commands alongside REPL plugins, tagging device-command hits with `(target)` so they're visually distinct. The demo device's `AT+HELP.JSON` uses the new fields on `AT+INFO`, `AT+TEMP`, `AT+LED`, and `AT+BINDUMP` so the feature is live out of the box in `--demo`.
- **Device schema versioning** -- `/include` JSON may carry an optional top-level `version` string (device's own schema version, not termapy's). On fetch, if the device's version is strictly newer than the cached one (PEP 440 compare), the cache is overwritten; otherwise the cache is kept. First-time fetches with no cache always apply. `/include.reload` still bypasses the gate for manual refresh. The demo device advertises `"version": "1.0.0"` so the round-trip is exercised end-to-end.

### 0.59.0 Changes

- **`/help` is now case-sensitive on exact match** -- the argument is no longer lowercased before lookup. Plugin names (conventionally lowercase) and device AT commands (conventionally upper) both match exactly. Typing `/help INCLUDE` used to silently lowercase and hit `/include`; it now falls through to the forgiving candidate list (which is still case-insensitive internally), where `/include` surfaces as a candidate. This is the change that makes `/help AT+INFO` work for included device commands.

## 0.58.0 (2026-04-15)

### 0.58.0 New Features

- **Forgiving `/help`** -- `/help` now does substring matching across command names, flags, args, and help text when there is no exact match. `/help crc` surfaces every CRC-related command; `/help dev` finds `/help.dev` and `/help.search --dev`. Results group under headings (Command Name, Flags, Help String, Arguments, Long Help) so you can see *why* each command matched, and the matched terms are underlined throughout.
- **Multi-term `/help` search** -- combine terms to narrow down in a sea of commands:
  - `/help table crc` -- commands matching both words
  - `/help crc -table` -- CRC commands, excluding the `--table` codegen ones
  - `/help --table` -- literal flag lookup

  Long-help hits render the full long_help inline so you don't need a second command.
- **`/help.search <pattern>`** -- regex search across every command. Pass `--dev` to also search handler docstrings. Returns matching command names as `CmdResult.value` so scripts can capture the list with `$(VAR) <- /help.search ...`.
- **First-class flags** -- plugin commands now declare their flags on a `Command(flags={...})` dict. The dispatcher parses and strips declared flags before the handler runs; handlers read them via `ctx.flag("--name")`. Benefits you will notice:
  - Flags appear under their own **Flags:** section in `/help <cmd>` output
  - `/help table` finds `--table` directly
  - Typos like `--tablet` get a `did you mean --table?` suggestion instead of being silently ignored

  - Short aliases work uniformly: `/run foo.run -v` and `/run foo.run --verbose` both set the same flag
- **`/cap.poll`** -- new command for polling one or more device commands on a schedule, streaming the responses to a CSV or JSONL file. Supports `count=`, `delay=`, `file=`, `labels=`, `regex=` extraction, and `--overwrite` / `--notime` flags.
- **Network serial ports** -- pyserial URL-style ports (`loop://`, `socket://<host>:<port>`, `rfc2217://...`) are now accepted wherever a port name would go.
- **`CmdResult.value` for scripting** -- plugin handlers can now return a captured value that scripts read back with `$(VAR) <- /command`. Enables composing command output into variables without parsing terminal text.
- **`/cap.poll --table` CRC codegen** -- `/proto.crc.{c,python,rust}` now ship a worked bit-by-bit vs table-driven example in the help pages, so you can see what the generated code looks like for either form.

### 0.58.0 Improvements

- **Getting Started** page gains a concise "finding commands" section listing the `/help` search forms.
- **`/cfg.info --display`**, **`/cap.poll --overwrite / --notime`**, **`/help.search --dev`**, **`/run --verbose`** all converted to first-class flags. Behavior unchanged; discoverability improved.
- **`long_help`** text added for `/cap.text`, `/cap.bin`, `/ping`, `/ping.quiet`, `/repeat` so `/help <cmd>` actually explains what they do.
- **Config help examples validated** -- README and `config.md` examples are now checked at release time to make sure they match the real config schema.

### 0.58.0 Bug Fixes

- **`/cap.poll` JSONL output** -- fixed two type-checker errors that could surface when writing JSON Lines capture output with the `--notime` flag. No behavior change.

## 0.57.0 (2026-04-12)

### 0.57.0 New Features

- **Custom baud rates** -- new `custom_baud` config option unlocks non-standard baud rates (>= 300) for hardware that needs them. By default only standard rates are accepted to catch typos that silently break connections. QuickSetup dialog adds a toggle button to switch between standard list and custom entry. Config editor blocks save on non-standard rates unless `custom_baud` is enabled.
- **TUI-only command warnings** -- CLI now shows "Only available in /tui mode" for commands that require the TUI (screenshots, line numbers, proto debug) instead of silently doing nothing.

### 0.57.0 Improvements

- **Serial engine decoupling** -- DTR/RTS/break toggle, reconnect loop, and hardware signal queries moved from the TUI into SerialEngine. All serial operations now go through the engine rather than touching pyserial directly.
- **TerminalHost base class** -- connect/disconnect lifecycle, serial helpers, capture proto_active handling, port switching, and context callbacks consolidated in the shared base class, removing duplication between TUI and CLI.
- **New Config dialog** -- first serial port selected by default, Connect button disabled with "No Ports" label when no ports are available, title case labels.
- **PyPI publish** -- release_publish.py now builds and uploads to PyPI as part of the release flow.

## 0.56.0 (2026-04-12)

Architecture and CLI experience release. Extracts a shared TerminalHost base class from the TUI and CLI frontends, replaces pyreadline3 with prompt_toolkit for cross-platform CLI intellisense, and adds serial observer hooks, plugin config persistence, and status bar APIs for plugin authors.

### 0.56.0 New Features

- **CLI intellisense** -- tab completion, fish-style auto-suggest from history, and a help toolbar that shows command docs as you type. Toggle with `/cli.intellisense on|off` or the `cli_intellisense` config key.
- **Serial observers** -- plugins can register RX/TX observer callbacks to monitor serial traffic without disrupting the display pipeline.
- **Status bar API** -- `ctx.status_bar(text)` shows transient text in the TUI bottom bar (no-op in CLI).
- **PluginConfig API** -- persistent per-config key-value storage for plugins (`ctx.plugin_cfg("name")`), backed by JSON files in the plugin/ folder.
- **PIC map plugin** -- parse Microchip PIC memory map files and look up symbols by address.
- **Port mode command** -- `/port.open` accepts baud+mode args, `/port.mode` sets serial parameters inline.
- **Lifecycle hooks** -- new `on_app_start`, `on_app_stop` hooks for plugin initialization and cleanup.

### 0.56.0 Improvements

- **TerminalHost extraction** -- shared base class for TUI and CLI consolidates serial I/O, dispatch, capture, context wiring, and hook handlers. ~240 lines of duplicated code removed, 27 callbacks written once.
- **CLI scrolling fixed** -- terminal output now scrolls correctly at the bottom of the window on all Windows console hosts.
- **Shared history** -- TUI and CLI modes use the same history file per config.
- **Test coverage boost** -- 68 new tests covering terminal_host.py (92%), repl.py (89%), overall 66% to 70%.
- **Type checker clean** -- all `ty check` overrides resolved.
- **Port in-use detection** -- correctly identifies when termapy itself has a port open vs another process.

## 0.55.0 (2026-04-09)

Serial-port diagnostics release.  Termapy now identifies the USB chip behind any serial port -- model, USB speed class, driver, latency timer, max baud, in-use state, permissions, VID:PID -- and surfaces the data through the REPL, the title bar, the port picker, the new-config dialog, and a new shell flag.  No breaking changes.

### 0.55.0 New Features

- **`/port.chip` and `/port.chip.<field>` REPL commands** -- 16 single-field subcommands (model, usb_speed, driver, latency_timer, max_baud, permissions, in_use, vid_pid, serial, negotiated, ...) accepting an optional port name or `*` for every connected port.  Backed by a `USB_SERIAL_CHIPS` lookup table covering FTDI, Silicon Labs, WCH, Prolific, and MCU native USB.
- **`/port.info` rewritten as a unified full report** -- configured serial parameters, the complete chip field set, and live DTR/RTS/DSR/CTS signal lines for the currently-connected port.  Rejects a port argument with a pointer to `/port.chip`.
- **`termapy --info[=PORT]` shell flag** -- one-shot chip diagnostics without launching the TUI.  `termapy --info` lists every connected port; `termapy --info=COM4` targets one; exit 0 on success, 1 on error.  Pipe-friendly for shell scripts and CI.
- **Column-aligned port picker** -- PORT / MANUFACTURER / DESCRIPTION / CHIP / SPEED / VID:PID with header and separator rows, data-driven column widths, and shrink-on-overflow (description first, chip second).  The new-config QuickSetup dialog uses the same helpers so its port list is byte-for-byte identical.
- **Expanded QuickSetup baud rate list** -- 300 through 3,000,000, covering the full span from legacy serial devices to FTDI H-series at 12 Mbaud.
- **`help/ports.md` -- a new serial-ports help page** -- 10-second happy path (plug in, pick a port, 115200 8N1, connect) followed by scenario-based troubleshooting: multiple cables, Linux+FTDI latency tuning, Full-Speed vs High-Speed cable purchasing, unknown-chip lookups, "in use" diagnosis, and Linux permission-denied recovery.  Cross-linked from the toolbar page and index.

### 0.55.0 Improvements

- **Unified title-bar tooltips** -- the Cfg, Port, and Connection buttons all use the same three-section format (title / aligned `key = value` body / "Click to: action" line) via a shared `_format_title_tooltip` helper.  Consistent visuals, no more bracket-markup rendering glitches.
- **`In use` detection that actually works on Windows** -- `_check_in_use()` now tries to open the port (and close it immediately) rather than returning `unknown`.
- **Windows FTDI latency-timer hint** -- reports `Latency timer: n/a (Windows - check Device Manager)` for FTDI cables on Windows, nudging users toward where the setting lives instead of a bare `n/a`.
- **Port picker screenshot added** -- `help/img/com_port_select.png` in `help/ports.md` shows what the picker looks like with real chip data.
- **New-config screenshot added** -- `help/img/new_cfg.png` in `help/config.md` under a new "Creating a new config" section documents the QuickSetup first-run flow.
- **Windows FTDI latency-timer screenshot added** -- `help/img/latency_picker.png` in `help/ports.md` shows the Device Manager Advanced port-settings dialog for the tuning walkthrough.

## 0.54.1 (2026-04-08)

Type-check cleanup release.  Brings `uvx ty check src/termapy/` from 370 diagnostics down to 0 while fixing a handful of real correctness issues surfaced by the audit.  No user-visible behavior changes.

### 0.54.1 Improvements

- **Zero ty diagnostics in first-party code** -- a mix of ~8 genuine fixes (narrowing, widening function signatures to `Mapping`, a discriminated-union return type for `load_proto_script`, fixing `QueueByteReader.getc`'s `timeout` annotation from `int` to `float` to match what ymodem actually passes) and ~4 well-documented `# ty: ignore` comments for things the type checker can't see through (POSIX-only typeshed stubs for `readline`/`sys.stdout.reconfigure` on Windows, Textual's heavily-generic `push_screen` overloads, an optional `textual_serve` import, and a cross-variable runtime invariant in `proto_debug`).
- **`pyproject.toml` excludes vendored pyserial from ty** -- the vendored tree references Linux-only modules (`fcntl`, `termios`, `select.POLL*`) in its platform shims, producing ~340 false-positive diagnostics on Windows.  `[tool.ty.src]` now excludes it; `extra-paths` in `[tool.ty.environment]` still makes `import serial` resolve from first-party code.
- **`load_proto_script` has a discriminated-union return type** -- `tuple[Literal["toml"], ProtoScript] | tuple[Literal["flat"], tuple[dict, list[Step]]]` instead of the previous untagged union.  Callers that branch on `result[0]` now get `result[1]` narrowed automatically without `# type: ignore` workarounds.
- **ty badge in the README, auto-updated by `release_prep.py`** -- the release prep script now counts diagnostics from `uvx ty check src/termapy/` and bumps the badge alongside the existing test-count automation.  Thresholds: 0-9 green, 10-19 yellow, 20+ red.  Drift is visible on every release without manual inspection.

### 0.54.1 Fixes

- **`QueueByteReader.getc` `timeout` parameter widened from `int` to `float`** -- the body always did float arithmetic (`deadline = time.monotonic() + timeout`, `min(remaining, 0.05)`) and `ymodem_xfer._read` passes fractional-second timeouts through it, but the `int` annotation was wrong.  No runtime change; just the annotation catching up to reality.
- **`CliEngine._run_script_mode` takes the script path as a parameter** -- previously it read `self.run_script` (typed `str | None`) and passed it to `Path()`, which is correct at runtime because the only caller guards with `if self.run_script:` first.  Making the parameter explicit moves the guarantee into the method signature rather than an implicit runtime invariant.

## 0.54.0 (2026-04-08)

Plugin API release. Two new primitives let plugins own their own session state and lifecycle, and five built-ins (seq, target_commands, echo, hex_mode, verbose) migrate onto them as worked examples. `EngineAPI` is now a legible escape hatch containing only Textual/threading/serial handles - anything that could live in a plain dict has been moved out.

### 0.54.0 New Features

- **`ctx.ns(name)` namespace primitive** -- plugins get a sanctioned, session-scoped `dict` for their state instead of monkeypatching `ctx` or using module globals. Lazy creation on first access, same dict returned on every call with the same name, flat visibility (any plugin can read any namespace) so cooperating plugins can share state on purpose. See `ARCHITECTURE.md` for the full pattern.
- **Plugin lifecycle hooks** -- plugins can now declare `on_app_start`, `on_app_stop`, `on_script_start`, and `on_script_stop` as top-level functions in their module. The loader discovers them alongside `COMMAND`/`TRANSFORM`/`DIRECTIVE`. Exceptions are caught per-hook so one bad plugin cannot block others. Script hooks fire only at the outermost script boundary; nested `/run` does not re-fire. No base class, no decorators - a plugin is still a module that exports stuff.
- **`flags` namespace** -- engine-reserved namespace holding `echo`, `verbose`, and `hex_mode`. Defaults are seeded once in `_build_context` and read sites use bare key access, so a missing key is a construction bug not silent drift. Third-party plugins should use their own namespace name to avoid collision.

### 0.54.0 Improvements

- **`seq` plugin is now self-contained** -- sequence counters and the `{starttime}` timestamp live in `ctx.ns("seq")`, and the plugin wires its own `on_app_start`/`on_script_start` hooks to seed and reset state. `ReplEngine` no longer has `_seq_counters`, `_seq_start_time`, or `_reset_seq`. A reader can now open `seq.py` top-to-bottom and understand every aspect of sequence-counter behavior in one file.
- **Nested `/run` no longer resets counters** -- previously, a nested script would blow away its parent's sequence counters because `start_script` cleared them unconditionally. Now the reset happens in the seq plugin's `on_script_start` hook, which only fires at the outermost script boundary. Inner scripts inherit their parent's counters, which is the less surprising behavior.
- **`EngineAPI` class docstring rewritten** -- reframed as a privileged escape hatch for Textual/threading/pyserial handles rather than a general plugin surface. The field list is now the set of things that genuinely must remain frontend-coupled; anything that could live in a plain dict has been migrated off.
- **CLI install instructions restructured** -- README leads with uv as the preferred package manager, breaks install into numbered steps with time estimates (under a minute from scratch), and simplifies the CLI-mode quickstart to `termapy --cli --demo` so readers can try it without a config.

### 0.54.0 Fixes

- **`/echo on` now actually works in CLI mode** -- previously the CLI hardcoded `get_echo=lambda: False` and `set_echo=lambda val: None` in its `EngineAPI` wiring, so `/echo on` silently did nothing and the plugin reported `off` regardless. After the namespace migration the toggle honestly flips the flag and REPL commands echo when requested, matching TUI behavior. The CLI still defaults to echo off (readline shows input) but users can now turn it on for script debugging.

### 0.54.0 Notes

- **No user-facing config changes.** All three migrated flags (`echo`, `verbose`, `hex_mode`) still read their defaults from the same places they always did.
- **`EngineAPI` lost 11 fields** (`get_echo`/`set_echo`, `get_seq_counters`/`set_seq_counters`/`reset_seq`, `target_commands`/`set_target_commands`/`clear_target_commands`, `get_hex_mode`/`set_hex_mode`, plus `PluginContext.verbose`). External plugins that reached into these via `ctx.engine` will need to migrate to `ctx.ns()`. External plugins that were already using only the public `PluginContext` surface are unaffected.

## 0.53.3 (2026-04-07)

Bug fix and tooling release.

### 0.53.3 Fixes

- **`/cap.bin` help text** -- shortened so the rendered line stays under 120 columns. The previous text wrapped at slightly different points across Rich versions, causing the CLI gold test to fail intermittently under tox.

### 0.53.3 Improvements

- **Forensic dump on CLI gold failure** -- when `tests/test_cli_gold.py` fails it now writes raw output, normalized output, expected output, and a unified diff to `tests/cli_gold/_failures/` so intermittent failures leave evidence behind.
- **Numbered step progress in `release_prep.py`** -- `[1/10] ... [10/10]` headers so a failed prep tells you exactly which stage died.

## 0.53.2 (2026-04-07)

Documentation release.

### 0.53.2 Improvements

- **`scripts/README.md`** -- documents the release automation workflow (prep, manual CHANGELOG edit, publish), enforced conventions, and recovery steps for a failed prep run.

## 0.53.1 (2026-04-07)

Maintenance release. No user-facing changes to the terminal itself.

### 0.53.1 Improvements

- **Release automation** -- new `scripts/release_prep.py` and `scripts/release_publish.py` handle version bumps, doc count updates, CHANGELOG stub generation, test runs, HTML rebuild, tagging, and GitHub release creation. Stdlib only, two-stage with a manual review checkpoint, no force pushes, no auto-merge without `--yes`. This release is the first one cut with them.

## 0.53.0 (2026-04-07)

### 0.53.0 New Features

- **Universal `.quiet` modifier** -- any command can now be invoked as `<cmd>.quiet` to suppress its terminal output, handled by a single dispatcher in `repl.py` instead of per-plugin subcommands. `/echo.quiet`, `/verbose.quiet`, and so on are all routed through the same mechanism.
- **`/expect quiet=on` keyword** -- suppress per-step status from a single `/expect` line in scripts.
- **`parse_bool` shared helper** -- all plugins now accept the same boolean tokens (on/off/1/0/true/false/yes/no) via a single helper.
- **On AI assistance** -- new help page (`on-ai-assistance.md`) documenting how termapy was built with Claude and the role tests play in that workflow.
- **Quiet mode and output channels** -- new section in `scripting.md` documenting the result/output/status channels and how to silence each.

### 0.53.0 Improvements

- **Voice and style pass** -- removed em dashes from prose, normalized headings to sentence case across README, ARCHITECTURE.md, COMPARISON.md, reddit_post.md, and all 17 help pages. No content removed; rationale for the plugin system, CRC catalogue, demo, and CLI surfaced where readers will see it.
- **Plugin help strings** -- `/echo` and `/verbose` advertise their `.quiet` variant inline instead of as a subcommand listing.
- **README cross-platform pitch** -- "runs on Windows, macOS, Linux; under 10 seconds with uv" surfaced in the intro.

## 0.52.0 (2026-04-06)

### 0.52.0 New Features

- **`/repeat` command** -- `/repeat count=<N> {delay=<dur>} {var=<name>} cmd=<command>` repeats a command N times with optional delay. Sets iteration variable (default `REPEAT_N`). Stoppable via Escape key or `/stop`.
- **sum8/sum16 CRC tests** -- 18 tests for built-in checksum modules.

### 0.52.0 Improvements

- **Vendored dependencies** -- pyserial (3.5), xmodem (0.4.7), and ymodem (1.5.3) are now bundled. Eliminates 4 install-time packages (pyserial, xmodem, ymodem, ordered-set).
- **Trimmed tree-sitter** -- only json, toml, and bash grammars installed (was 16). Drops 13 unused grammar packages.
- **textual-serve optional** -- `--web` mode requires `pip install termapy[web]`. Clear error message if missing.
- **Runtime dependencies reduced** -- ~46 packages down to ~16.
- **Assert messages** -- ~1200 test asserts now include descriptive failure messages.
- **"Who This Is Not For"** -- README section for honest expectation-setting.
- **CHANGELOG headings** -- version-prefixed sub-headings fix MD024 duplicate warnings.

## 0.51.0 (2026-04-05)

- **Web mode (experimental)** -- `termapy --web` serves the TUI in a browser via textual-serve. Use `--web-port` to customize the port.

## 0.50.0 (2026-04-05)

- **Fix help page loading** -- Removed `navigation.instant` feature that caused blank pages on localhost server.

## 0.49.0 (2026-04-05)

- **Local help server** -- Help docs served via localhost HTTP server instead of file:// URLs. Zensical search and navigation work correctly.
- **Fully offline help** -- Disabled Google Fonts; all HTML/CSS/JS is bundled with no network requests.

## 0.48.0 (2026-04-05)

- **Published to PyPI** -- `pip install termapy` or `uv tool install termapy`.
- PyPI metadata: authors, classifiers, keywords, project URLs.
- GitHub Actions workflow for automated publishing on release.

## 0.47.0 (2026-04-05)

### 0.47.0 New Features

- **`/help.run`** -- List available .run scripts with descriptions extracted from header comments.
- **`/help.plugin`** -- List loaded plugins grouped by source (application, built-in, user).
- **Scripts section in `/help`** -- Bare `/help` now shows available scripts alongside commands and target device help.
- **Script description convention** -- First line `# comment` followed by blank line is extracted as help text.

## 0.46.0 (2026-04-05)

### 0.46.0 New Features

- **Demo virtual filesystem** -- `AT+FS.LIST`, `AT+FS.INFO`, `AT+FS.DELETE` commands with 3 pre-loaded files for testing file transfers without hardware.
- **Transfer root directory** -- `/xfer.root {path}` command to show or set `file_xfer_root` config key. Both XMODEM and YMODEM resolve relative paths against this directory.
- **Escape cancels transfers** -- press Esc during XMODEM or YMODEM transfer to abort immediately.

### 0.46.0 Improvements

- **Unified dispatch threading** -- all user commands (interactive, buttons, sequences, pickers) now run on background threads, preventing UI freezes from blocking handlers.
- **XMODEM progress** -- shows packet count and byte count, deduplicates repeated lines.
- **XMODEM recv padding** -- strips trailing 0x1A padding bytes so text files open cleanly.
- **Full paths in transfer output** -- completion messages show the full resolved file path.
- **Config migration v10->v11** -- adds `file_xfer_root` key automatically.
- **Transfer root in /port.info** -- shows the configured transfer directory.
- **17 new tests** -- VFS (15) and migration (2), total 1191 tests.

## 0.45.0 (2026-04-04)

### 0.45.0 New Features

- **XMODEM file transfer** -- `/xmodem.send` and `/xmodem.recv` for sending and receiving files over serial using the XMODEM protocol. Automatic CRC/checksum negotiation, 128-byte blocks, progress reporting.
- **YMODEM file transfer** -- `/ymodem.send` and `/ymodem.recv` with batch transfer, 1024-byte blocks, and automatic filename/size metadata. Send multiple files in one session.
- **Demo device XMODEM/YMODEM** -- `AT+XMODEM=SEND/RECV` and `AT+YMODEM=SEND/RECV` in demo mode for testing file transfer without hardware.

### 0.45.0 Improvements

- **File transfer help page** -- new documentation page covering both protocols with comparison table and workflow examples.
- **32 new tests** -- 23 XMODEM tests (QueueByteReader, protocol, library integration) and 9 YMODEM tests.

## 0.44.0 (2026-04-03)

### 0.44.0 New Features

- **Silent screenshots** -- `/ss.svg.quiet` for doc automation; `.quiet` echo suppression works with any command
- **Documentation screenshots** -- `doc_screenshots.run` script generates 10 documentation SVGs from demo mode

### 0.44.0 Improvements

- **Help restructured** -- Installation=onboarding, Getting Started=real device, Demo Mode=reference. Quick Setup dialog documented with screenshot
- **11 documentation images** added across 6 help pages
- **Config keys** -- `hex_mode` and `show_line_numbers` are now config keys (reset on config switch)
- **Target commands** cleared on config switch when no `device_json_cmd`
- **`/help` shows top-level only** with subcommand count
- **CLI echo permanently off** -- readline shows input, scripts can't override
- **`delay.quiet`** suppresses output in scripts
- **Lint fixes** -- walrus operator, unused vars, Any typing, return types, @staticmethod, unused imports
- **Removed mkdocs-material** dev dependency (using `uvx zensical build`)

## 0.43.0 (2026-04-02)

### 0.43.0 New Features

- **CRC code generation** -- `/proto.crc.c`, `/proto.crc.python`, `/proto.crc.rust` generate standalone CRC functions from any of the 62 catalogue algorithms. Use `--table` for table-driven implementation. Both bit-by-bit and table-driven Python output verified against all catalogue check values.

## 0.42.0 (2026-04-02)

### 0.42.0 New Features

- **Inline delays in `/proto.send`** -- `~duration` syntax inserts timing gaps between data segments (e.g. `/proto.send 00 ~25ms "AT\r"`). Supports `us`, `ms`, `s` units. Delays under 1ms use spin-wait for precision.
- **Microsecond durations** -- `parse_duration()` now supports `us` unit throughout the app.

### 0.42.0 Improvements

- **TX/RX display** -- `/proto.send` now shows both hex and smart text for all packets. Inline delays shown as cyan hex + dim text markers.
- **Help docs split** -- "Serial Tools" (interactive send, CRC, hex mode) and "Protocol Testing" (scripts, visualizers, format specs) are now separate help pages with cross-links.
- **`\n` command separator fix** -- literal `\n` in user input no longer splits commands. Only custom button commands support `\n` as a separator. Fixes `/proto.send "text\n"` being split into two commands.
- **Input clears before execution** -- command input box clears immediately and shows "running..." during long-running commands.
- **Help formatting** -- fixed 25/25 column widths, script-only commands section, deduplicated target device rendering, button dispatch fix.
- **AT+HELP.JSON** -- demo device now lists the help command in its own JSON descriptor.

## 0.41.0 (2026-04-01)

### 0.41.0 New Features

- **Quick setup dialog** -- new config creation uses a single dialog with port picker and baud rate selector instead of multi-step flow. Auto-connects after setup.
- **CFG.\* path variables** -- 15 new context variables (`$(CFG.DIR)`, `$(CFG.FILE)`, `$(CFG.PORT)`, `$(CFG.BAUD)`, `$(CFG.PORT_FULL)`, etc.) for use in scripts and commands
- **Config directory precedence** -- `--cfg-dir` flag > `TERMAPY_CFG_DIR` env var > `./termapy_cfg` (if present, never auto-created) > OS default (`%APPDATA%\termapy`, `~/.config/termapy`, `~/Library/Application Support/termapy`)
- **Dot syntax in variables** -- `$(NAME.SUB)` supported (e.g. `$(CFG.PORT_FULL)`)

### 0.41.0 Improvements

- **Resolved paths everywhere** -- all error messages and config info show fully resolved absolute paths
- **Config info verbose-only** -- config dir/file/log paths shown only with `/verbose on`
- **Clear screen on config switch** -- clean slate when loading a new config
- **Focus command input on startup** -- input field gets focus automatically
- **Dotfiles filtered from pickers** -- config/script/proto pickers hide files starting with `.`
- **Clickable paths** -- documented in getting-started help

### 0.41.0 Bug Fixes

- **Plugin module duplication** -- builtin plugins loaded via `importlib` now share module state with package imports, fixing `$(CFG)` not expanding and `FRONT_END` showing as `unknown`

## 0.40.0 (2026-03-31)

### 0.40.0 New Features

- **Reconnect spinner** -- auto-reconnect now shows an animated spinner with amber title bar; click to cancel
- **Connection tooltip** -- title bar shows auto-connect/auto-reconnect status on hover

### 0.40.0 Improvements

- **CLI unit tests** -- 45 tests for CLITerminal (0% -> 53% coverage)
- **defaults.py tests** -- 29 tests (26% -> 97% coverage)
- **Standardized error messages** -- "Not connected." consistent across app, CLI, REPL, port control, and plugins
- **Unified file counting** -- `_count_files()` helper with `FOLDER_PATTERNS` from `folders.py`
- **`on_mount()` refactored** -- broken into `_setup_vars()`, `_build_context()`, `_register_tui_hooks()`, `_load_plugins()`, `_run_startup()`
- **`on_button_pressed()` refactored** -- 89-line if-elif chain replaced with `_BUTTON_DISPATCH` dict routing to 17 named handlers
- **`_serial_op()` helper** -- centralizes serial try/except pattern for DTR, RTS, Break, and send
- **`_sync_all_buttons()`** -- single call replaces 5 scattered sync calls after config switch
- **Protocol module split** -- CRC engine extracted to `protocol_crc.py` (292 lines), visualizer loader to `protocol_viz.py` (132 lines); `protocol.py` reduced from 1,770 to 1,370 lines
- **CI documented** -- README now describes GitHub Actions pipeline (test matrix, coverage, audit)
- **Rename `/import` to `/include`** -- avoids Python keyword collision

### 0.40.0 Bug Fixes

- **`/include` (was `/import`)** -- renamed to avoid Python keyword collision causing import issues

## 0.39.3 (2026-03-31)

### 0.39.3 Bug Fixes

- **Circular import on Python 3.11-3.13** -- lazy import of `var` in `app.py`, add `from __future__ import annotations` to `plugins.py`
- **CI audit job** -- fix `pip-audit` flag syntax, remove `continue-on-error` so security vulnerabilities fail the build

### 0.39.3 Security

- **Pygments >= 2.20.0** -- pin to fix ReDoS vulnerability (CVE in GUID lexer regex)

## 0.39.0 (2026-03-31)

### 0.39.0 New Features

- **`/import` command** -- fetch device command help from JSON over serial; auto-import on connect when `device_json_cmd` is configured
- **`/help.target`** -- show only imported target device commands
- **`/import.reload`** -- force re-import from device, ignoring cache
- **`/import.dump`** -- pretty-print imported commands as JSON
- **`/import.list`** -- list imported commands with args
- **`/import.clear`** -- remove imported commands and delete cache
- **Device help integration** -- new help page documenting how to add a JSON help command to your firmware
- **Disk caching** -- imported commands saved to `.target_menu.json` for instant reload on restart

### 0.39.0 Improvements

- **Rewrite using-git.md** -- simplified help page focused on env vars and .gitignore
- **CLI: no bare print()** -- all output routed through `_raw()` / `_err()` methods for consistent handling
- **`/proto.send` verbose control** -- CRC info, TX bytes, and timing are now verbose-only; quiet mode shows only RX
- **Better error messages** -- friendly serial open errors, config editor live JSON validation, edit-distance command suggestions
- **`repl.cmd()` helper** -- avoids hardcoded command prefix in code
- **Demo device** -- `AT+HELP.JSON` replaces text `HELP` command; GPS commands included in JSON export

### 0.39.0 Config

- **`device_json_cmd`** -- new config key for the serial command that returns device help JSON

## 0.38.1 (2026-03-30)

### 0.38.1 Bug Fixes

- **Circular import on CI** -- CmdResult re-export from scripting.py caused import cycle on clean Python 3.11 installs
- **Toolbar buttons table** -- missing separator row broke table rendering in help docs

## 0.38.0 (2026-03-30)

### 0.38.0 New Features

- **`/log.clear`** -- delete the session log file (TUI + CLI)
- **Variables help page** -- new dedicated docs page for `$(NAME)` syntax, built-ins, env vars, sequences
- **`/edit.run`, `/edit.proto`, `/edit.plugin` without args** -- lists available files instead of showing usage error

### 0.38.0 Improvements

- **`CmdResult` moved to `plugins.py`** -- plugins import from a single module (`from termapy.plugins import CmdResult, Command`)
- **`CmdResult.err_prefix`** -- `ClassVar` for global error prefix customization
- **CLI context dirs fixed** -- `ctx.scripts_dir`, `ctx.proto_dir`, etc. were defaulting to cwd instead of config dir
- **CLI hint ordering** -- "Type commands..." appears before `on_connect_cmd` output
- **Docs coverage** -- custom button JSON example, UI modes, script profiling, `/demo` commands, missing config keys

## 0.37.0 (2026-03-29)

### 0.37.0 New Features

- **Mode switching** -- `/tui` and `/cli` commands switch between TUI and CLI modes
- **`$(CFG)` variable** -- context variable resolves to current config name, usable in prompts
- **`default_ui` config** -- choose default launch mode (`tui` or `cli`), `--cli` flag overrides
- **Unified echo** -- single `_echo_cmd` function for both REPL and serial command echo
- **CLI `on_connect_cmd`** -- CLI now runs startup commands after connecting (was TUI-only)

### 0.37.0 Improvements

- **`CmdResult.err_msg`** -- consistent "Error: " prefix on all error messages
- **run_script refactored** -- `ScriptCtx`, `BLOCKING_COMMANDS` dispatch table, context manager
- **`start_script` returns `(Path, CmdResult)`** -- no more double error messages
- **TUI title tooltip** -- full connection info, features, config path on hover
- **`echo_input_fmt` supports `$(CFG)`** -- prompt shows config name in both modes
- **Config migration v9->v10** -- adds `default_ui`
- **`/ss` and `/grep` CLI errors** -- proper `CmdResult.fail()` instead of yellow warnings
- **Sub-millisecond timing** -- 6-digit precision when `< 0.001s`

### 0.37.0 Bug Fixes

- **No more double error on missing script** -- `start_script` owns error display
- **`/tui` in TUI and `/cli` in CLI** -- no-op instead of unknown command error
- **Demo table in help** -- missing separator row and column alignment fixed
- **Unused `json` import** -- removed from repl.py

## 0.36.0 (2026-03-29)

### 0.36.0 New Features

- **Output channels** -- `ctx.result()`, `ctx.output()`, `ctx.status()` for structured output
- **`/verbose` toggle** -- suppress status messages with `/verbose off`
- **`CmdResult.value`** -- commands return programmatic values (e.g. `/ver` returns `"0.36.0"`)
- **`folders.py`** -- single source of truth for folder names, patterns, and capabilities
- **`connection_string()`** -- centralized formatting with hardware signals (DTR/RTS/CTS/DSR/RI/CD)
- **`/ping` built-in** -- serial response timing with `serial_io` for accuracy
- **`/clr`** -- alias for `/cls`
- **`/raw`**, **`/help.open`** -- now available in CLI mode
- **`/demo`**, **`/demo.force`** -- work in CLI mode
- **`$(FRONT_END)`** -- launch variable (`cli` or `textual`)
- **`cli_prompt`** -- configurable CLI prompt (default `"> "`)
- **`cli_echo_input`** -- control serial echo in CLI (default off)

### 0.36.0 Improvements

- **Folder renames** -- `scripts/` -> `run/`, `plugins/` -> `plugin/` with auto-migration
- **All handlers return `CmdResult`** -- structured success/failure with timing
- **`/var` output colorized** -- cyan names, green values
- **`/cfg <key>` returns clean value** -- `115200` not `baud_rate: 115200`
- **`/echo`, `/verbose`, `/show_line_endings` return on/off** -- clean programmatic values
- **`/env` root handler** -- lists variables (same as `/env.list`)
- **CLI echo off** -- readline shows input, no redundant echo
- **`wait_for_idle` only for serial commands** -- scripts with `/print` run instantly
- **Sub-millisecond timing** -- shows 6 digits when `< 0.001s`
- **CLI `wait_for_idle` 20ms** -- test suite 43s -> 21s
- **`--no-ff` merges** -- preserve branch history in git graph

### 0.36.0 Bug Fixes

- **CLI `serial_send`/`serial_claim` not wired** -- now available
- **CLI `/cls` was no-op** -- now clears terminal
- **`/port.info` RI/CD alignment** -- fixed column spacing
- **Null handler guard** -- parent commands with no root handler no longer crash

## 0.35.0 (2026-03-29)

### 0.35.0 New Features

- **`CmdResult` dataclass** -- all plugin/hook handlers return structured success/failure with error messages and elapsed time
- **`/ping` built-in command** -- measure serial response time with `serial_io` for accurate first-byte timing
- **`/ping.quiet`** -- suppresses device response output
- **`/run.profile` in CLI mode** -- script profiling now works in both TUI and CLI
- **`/expect` keyword syntax** -- `match=`, `timeout=`, `quiet=on` keywords; `parse_keywords()` shared utility
- **`/expect.regex`** -- regex pattern matching in scripts
- **`ctx.serial_send()`** -- send text with configured line ending and encoding
- **`ctx.serial_wait_for_data()`** -- wait for first byte from device
- **`parse_keywords()`** -- shared keyword argument parser in `scripting.py` with space normalization

### 0.35.0 Improvements

- **Centralized error display** -- `dispatch()` handles all error messages in red; handlers just return `CmdResult.fail()`
- **`dispatch()` returns `CmdResult`** -- callers can detect command success/failure and read elapsed time
- **Profiler uses `CmdResult.elapsed_s`** -- timing from dispatch when available, local fallback for TUI
- **`call_from_thread` returns results** -- TUI dispatch now propagates `CmdResult` back to script thread
- **`serial_claim`/`serial_release` wired in CLI** -- `serial_io()` works in CLI mode
- **REPL command echo in cyan** -- was red, now cyan; red reserved for errors
- **Script `wait_for_idle`** -- replaces fixed 100ms sleep between commands, adapts to device response time
- **CLI lambda param names** -- consistent with `PluginContext` signatures

### 0.35.0 Bug Fixes

- **CLI gold test flaky TEXTDUMP** -- `wait_for_idle` fixes race condition with multi-line responses

## 0.34.0 (2026-03-28)

### 0.34.0 New Features

- **`/expect` command** -- wait for serial output containing a pattern in scripts. `/expect {timeout} <pattern>` blocks until matched or aborts on timeout.
- **`/expect.quiet`** -- silent on success, red on timeout
- **`ctx.wait_for_match(predicate, timeout)`** -- engine primitive for plugins to build custom matching (regex, exact, numeric, etc.)
- **`ctx.serial_send(text)`** -- send text with configured line ending and encoding. Plugins no longer need to manually assemble line endings.

### 0.34.0 Improvements

- **DEMO port recognized** -- config editor shows green with "(simulated port)" hint, port picker skipped on load
- **Script abort message** -- scripts that fail on expect timeout show "Script aborted" instead of "Script finished"
- **Demo expect_test.run** -- test script exercising expect match and timeout

### 0.34.0 Bug Fixes

- **cmd.py hardcoded line ending** -- crcsend plugin now uses `ctx.serial_send()` instead of hardcoded `\n`

## 0.33.0 (2026-03-27)

### 0.33.0 Improvements

- **Port auto-detection** -- new configs auto-select the port when only one is available; prompts with a port picker when multiple ports exist
- **Port validation on load** -- loading a config whose port is missing prompts the port picker instead of silently failing
- **Default port changed** -- default port is now empty (`""`) instead of `COM4`, making configs portable across platforms
- **Modal key handling** -- up/down/escape keys no longer leak through to the REPL when a modal dialog is open

### 0.33.0 Documentation

- **README badge rows** -- Project Status, Powered by, and Built with badge sections
- **Docs badge** -- links to GitHub Pages site
- **GitHub Actions docs workflow** -- automatic docs deployment on push to main
- **Config help** -- fixed missing table separator, removed empty table, documented port auto-detection

## 0.32.0 (2026-03-26)

### 0.32.0 Improvements

- **CLI refactored to class** - `CLITerminal` replaces closure-based `run_cli()`
- **Progress bar** - real elapsed time, sub-character resolution (ASCII/Unicode), never shows 100% early
- **`/delay.quiet`** - silent delay subcommand for scripts
- **Config editor** - port validated against available ports, `$(env)` vars resolved and validated, cyan highlighting for variables, italic valid values, bold red "DO NOT EDIT" on config_version, baud rate yellow warning for non-standard values
- **Hook tree override** - registering a hook clears all children from plugins (clean ownership)
- **`/edit` plugin** - uniform edit tree for scripts, proto, plugins, cfg, log, info
- **Visualizer docs** - rewritten with byte-level examples, expected vs actual comparison
- **Smart config resolution** - bare names, directories, file extensions resolved automatically
- **`/ss` stubs** - "not supported in CLI mode" instead of unknown command
- **`/ver` command** and `--version` flag
- **ANSI regex consolidated** - shared `ANSI_RE` and `strip_ansi()` in `scripting.py`
- **Dead code removed** - `parse_script_lines` and 7 tests
- **Unicode cleanup** - 285 em dashes, right arrows, en dashes replaced with ASCII
- **`cfg_dir()` safety** - rejects paths with file extensions
- **`load_config()` safety** - raises `FileNotFoundError` instead of auto-creating configs

### 0.32.0 Documentation

- Installation page (uv-only, no pip)
- CLI Mode section in README
- Reordered help nav: Install -> Demo -> Getting Started -> Config
- Removed manual prev/next nav tables
- CRC catalog note (62 algorithms)
- CONTRIBUTING.md, CHANGELOG.md, LICENSE (MIT)

### 0.32.0 Testing

- 854 tests across 19 test files
- CLI gold-standard integration test (476 lines)
- 16 tests for config resolution chain

## 0.31.0 (2026-03-25)

Initial public release.

### 0.31.0 Features

- **TUI terminal** - full-featured Textual UI with serial I/O, modals, config editor, custom buttons
- **CLI mode** (`--cli`) - plain-text terminal for automation, scripting, SSH, and CI/CD
- **Plugin system** - drop a `.py` file in a folder to add commands. 23 built-in plugins.
- **Scripting** - `.run` scripts with delays, prompts, variables, sequence counters
- **Protocol testing** - binary send/expect tests with 62 CRC algorithms and packet visualizers
- **Data capture** - text, binary, struct, and hex capture modes with format spec decoding
- **Demo mode** (`--demo`) - simulated device for trying everything without hardware
- **Smart config resolution** - bare names, folders, and file extensions resolved automatically
- **Port control** - full serial port management as a plugin (`/port.*` with 17 subcommands)
- **Environment variables** - `$(env.PORT)` in configs and scripts with fallback defaults
- **Git-friendly** - config folders with .gitignore, scripts/plugins/tests versioned together
- **Version** - `--version` flag and `/ver` REPL command
- **Cross-platform** - Windows, macOS, Linux. Python 3.11-3.14.
- **MIT licensed**

### 0.31.0 Architecture

- `app.py` - Textual TUI frontend
- `cli.py` - plain-text CLI frontend
- `repl.py` - REPL engine with plugin dispatch, scripting, transforms, directives
- `plugins.py` - plugin system with `PluginContext` stable API and `EngineAPI` for builtins
- `serial_engine.py` / `serial_port.py` - serial I/O layer (no Textual dependency)
- `capture.py` - capture state machine
- `protocol.py` - binary protocol engine, CRC, format specs, visualizers
- `port_control.py` - pure functions for serial port control

### 0.31.0 Testing

- 861 tests across 18 test files
- CLI gold-standard integration test (476 lines of expected output)
- Passes on Python 3.11, 3.12, 3.13, 3.14
