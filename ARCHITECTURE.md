# Termapy architecture

This document explains how termapy is put together, for anyone changing it: the engines every frontend shares, the plugin system, the session lifecycle, threading, the config folder and the tests. Writing a plugin is covered by the [plugin guide](src/termapy/help/writing-plugins.md), and using termapy by the [help pages](src/termapy/help/index.md).

## Core idea

Termapy is built on its own plugin system. Built-in commands (`/help`, `/cfg`, `/grep`, `/proto`, etc.) are regular plugins loaded from `builtins/commands/`. The same `Command` + `PluginContext` API that implements the core REPL is available to user plugins. Drop a `.py` file in a folder to add commands, override builtins, or build device-specific tools. No compilation or registration required.

## Core concepts

The whole system fits in your head once these pieces click. Each is detailed in its own section below; this list is the map.

- **Engines under thin frontends** — the logic lives in engines every frontend shares through `TerminalHost`: `SerialEngine` (the port, its reader thread and capture) and `ReplEngine` (dispatch and scripts). The TUI, the CLI and the MCP server each subclass `TerminalHost` and are wiring around the engines. Textual is confined to an exact list of UI modules, and a test fails when a core module imports it.
- **The port is a pyserial object** — everything above `SerialPort` sees a duck-typed pyserial `Serial` and cannot tell real hardware from a pyserial URL (`loop://`, `socket://`, `rfc2217://`) or a `FakeSerial` demo device. Port discovery is layered (an injected fleet, then `TERMAPY_DEMO_FLEET`, then the hardware), which is how the port stack is tested without hardware.
- **One RX path, one TX path** — bytes become lines once, in `SerialReader`, and the display, the session log, `/expect` and capture get the same lines in the same order. Every byte sent leaves through `TerminalHost._serial_write`, so a failed write is reported and the log records only what went out.
- **Threading** — `SerialEngine` owns the reader thread, and its hand-off to the frontend never blocks. In the TUI every command runs on a worker thread, never Textual's main thread, and the output helpers move themselves to the main thread.
- **Plugin system** — almost every command is a plugin (a `.py` file exporting a `COMMAND`). The same API builds the built-ins and any user/device plugin, so command functionality is added by dropping a file, not editing the core.
- **Hooks** — the small set of commands that need live frontend internals (Textual widgets, the screenshot surface, modals) are registered by the host instead of shipped as plugins. Everything else is a plugin.
- **PluginContext** — the stable API every handler receives: five handles — four capability domains (`io`, `serial`, `fs`, `ui`) plus `internal`, the engine and host services — covering config, serial, filesystem, output/input, and global session state.
- **Capabilities & frontend projections** — each frontend (TUI, the TUI served in a browser, CLI, MCP) is one row of `capabilities.BASE_ENVIRONMENTS`, the `CapabilitySet` its host publishes; commands declare what they `need`. The dispatcher gates calls, so the frontends are *projections* of one engine through different capability sets and an unavailable command fails cleanly instead of mysteriously. A command missing only session state (no config, no open port, no profile or symbol table, a capture already running) gets the state as its answer, not "not available in this environment".
- **Dispatch pipeline** — every input line follows one ordered path: *directive* → *transform* → REPL-vs-serial routing → *capability gate* → *handler* → **CmdResult**. New behavior attaches to a stage rather than becoming a special case.
- **CmdResult & output levels** — every handler returns one uniform `CmdResult` (success / value / error / timing). The active output level (silent / quiet / normal / verbose) decides which channels actually render, so a single handler is correct from a quiet script to a verbose TUI to an MCP caller that wants only `value`. An answer is data plus a view (`CmdResult.table` / `.record`): dispatch prints the view unless the caller wants the data. A view's column can declare what a click on its cell runs, which only the TUI renders as a link; it is data on the view, never text, so every other frontend prints the same bytes (registry `links-are-data`).
- **Three kinds of text, kept apart** — device text (which may carry ANSI), Rich markup and plain text each cross into the others one way. Device ANSI renders as color in the TUI and is stripped from what the session log, `/expect` and capture see; a value going into markup is escaped (`escape_markup`); a Textual widget takes literal text; agents and the log get `markup_to_plain`.
- **Variables** — `$(NAME)` placeholders, expanded during the transform stage from three sources: user-assigned (`/var`, `$(NAME) = ...`), the loaded config, and the environment (`$(env.NAME)`).
- **Lifecycle** — every frontend announces the same eight session moments (pre-start, app start and stop, a config load, a connect and a disconnect, a script's start and stop) to the engine. At a config load the engine runs its own loaders first (plugins, symbols, device files, reported as one load table), then the plugins' hooks, so setup and teardown happen the same way in every frontend without the engine knowing what a plugin keeps.
- **The config folder is the unit of state** — each project folder has its own `termapy_cfg/`. A config is a folder whose data folders appear at the first write and are pruned when empty; a read never writes; a global layer at the root supplies shared plugins and device files.
- **Config migration** — every config carries a schema version and is auto-upgraded on load through a chain of small migrators, so schema and command changes ship without breaking existing user configs.

## Module structure

<!-- module-tree:start (generated by scripts/sync_architecture.py from the module docstrings -- do not edit by hand) -->

```text
src/termapy/
├── boards/                 #              Starter projects for real dev boards, one command away: the `/board` registry
├── builtins/               #              The plugins termapy ships: commands, CRC algorithms, the demo config, packet visualizers
│   ├── commands/           #   The command plugins, one module per command family (private _* helpers omitted)
│   │   ├── app.py          #     inspect app-wide state and config
│   │   ├── assert_cmd.py   #     /assert, one check of a variable's value or a field of its JSON
│   │   ├── board.py        #     /board -- starter projects for real dev boards
│   │   ├── cap.py          #     unified data capture - text, binary, struct, hex
│   │   ├── cfg.py          #     show or change config values, project info, file listings
│   │   ├── cls.py          #     clear the terminal screen
│   │   ├── confirm.py      #     show a Yes/Cancel confirmation dialog
│   │   ├── credits.py      #     /credits -- print the acknowledgments page
│   │   ├── delay.py        #     wait for a duration, the one /delay in every frontend
│   │   ├── demo.py         #     `/demo` -- switch to the built-in demo device
│   │   ├── dev.py          #     /dev.* -- device files: import a vendor register description
│   │   ├── edit.py         #     open project files for editing
│   │   ├── env.py          #     expand $(env.NAME) placeholders in CLI commands
│   │   ├── exit.py         #     exit the application
│   │   ├── expect.py       #     wait for a device line, the one /expect in every frontend
│   │   ├── find.py         #     navigate matches in the scrollback
│   │   ├── firmware.py     #     /firmware -- the device-side sources termapy ships, one command away
│   │   ├── grep.py         #     search the scrollback for matching lines
│   │   ├── help.py         #     forgiving /help with man-page detail view
│   │   ├── log.py          #     `/log.*` -- session-log commands, and `/log.diag.*` for the diagnostic log
│   │   ├── mcp.py          #     /mcp.* commands -- MCP catalog and status
│   │   ├── mem.py          #     /mem.* -- device memory over the MEM spec or a template
│   │   ├── os_cmd.py       #     run a shell command
│   │   ├── ping.py         #     measure serial response time
│   │   ├── plugin.py       #     /plugin folder operations
│   │   ├── port.py         #     serial port control - list, connect, configure, signals
│   │   ├── print.py        #     print plain or Rich markup text to the terminal
│   │   ├── profile.py      #     /profile.* commands
│   │   ├── proto.py        #     binary protocol send/expect testing
│   │   ├── repeat.py       #     repeat a command multiple times
│   │   ├── run.py          #     `/run` -- execute .run scripts from any host
│   │   ├── search.py       #     /search -- Google-style deep command search
│   │   ├── seq.py          #     show or reset sequence counters
│   │   ├── show.py         #     show file contents
│   │   ├── ss.py           #     screenshot commands (ss.svg, ss.png, ss.txt + folder ops)
│   │   ├── stop.py         #     abort a running script
│   │   ├── sym.py          #     /sym.* -- symbol table lookup, import, search
│   │   ├── term.py         #     /term.* -- terminal display / session toggles
│   │   ├── var.py          #     user-defined variables with $(NAME) syntax
│   │   └── xfer.py         #     file-transfer commands (settings + XMODEM + YMODEM + ZMODEM)
│   ├── crc/                #   Built-in CRC plugins: simple byte-sum checksums beside the crcglot catalog
│   ├── demo/               #   The demo config the --demo flag installs: its cfg, scripts, proto files, plugins and profiles
│   └── viz/                #   Built-in packet visualizers for the proto debug screen (hex, text)
├── devices/                #              Device files -- the registers of a memory-mapped part, as data termapy owns
│   └── converters/         #   Device converters -- a vendor's register description in, a device document out
│       └── svd.py          #     CMSIS-SVD converter -- ARM's System View Description into a device document
├── dialogs/                # (3896 lines) Modal dialog screens for termapy
│   ├── _common.py          #   Shared constants and helpers for the dialog submodules
│   ├── config_editor.py    #   ConfigEditor -- edit a config's JSON, validated before it is saved
│   ├── config_picker.py    #   ConfigPicker -- pick a config to load or edit, or create a new one
│   ├── confirm_dialog.py   #   ConfirmDialog -- the generic Yes/Cancel prompt (/confirm, delete confirmations)
│   ├── file_editor.py      #   Modal dialog base: FileEditor -- the shape the .run and .pro editors share
│   ├── file_picker.py      #   Modal dialog base: FilePicker -- the shape the Run and Proto pickers share
│   ├── filename_dialog.py  #   FilenameDialog -- one-line filename prompt
│   ├── port_picker.py      #   PortPicker -- pick a serial port from a list that follows USB plug and unplug, or type a network port
│   ├── proto_editor.py     #   ProtoEditor -- the .pro protocol-script editor, with TOML highlighting
│   ├── proto_picker.py     #   ProtoPicker -- pick a .pro script to run or edit, or create one
│   ├── quick_setup.py      #   QuickSetup -- the first-run / new-config wizard: name, port and baud rate on one screen
│   ├── script_editor.py    #   ScriptEditor -- the .run script editor
│   ├── script_picker.py    #   ScriptPicker -- pick a .run script to run or edit, or create one
│   ├── session_changes.py  #   SessionChanges -- the settings a session changed, asked about before they would be lost
│   ├── set_var_dialog.py   #   SetVarDialog -- two-field name/value prompt for /var.set
│   ├── speed_screen.py     #   The screen `/app.speedtest` draws on in the TUI: a full screen of scrolling text, timed (`speed_test`)
│   └── update_available.py #   UpdateAvailableDialog -- reports a newer termapy on PyPI (Info / OK)
├── firmware/               #              The device-side sources termapy ships, one command away: the `/firmware` registry
├── fonts/                  #              Fira Code Plain, the font of /ss.png and /ss.svg, with its license (OFL.txt)
├── help/                   #              Markdown help pages, the source of the HTML help
├── html/                   #              Generated HTML help, what the wheel ships (rebuilt at release)
├── mcp/                    # (2349 lines) Termapy MCP (Model Context Protocol) server package
│   ├── catalog.py          #   Build JSON catalog/state snapshots from a running PluginContext
│   ├── prompts.py          #   MCP prompts: user-invocable conversation recipes
│   └── server.py           #   MCP stdio server: MCPHost + run_command tool + resources
├── plugins/                # (6082 lines) Plugin system for termapy - discovery, loading, and context API
│   ├── handles/            #   The handles a PluginContext carries: io, serial, fs, ui and internal
│   ├── capabilities.py     #   Capability model: what a command needs and what a frontend provides, checked before dispatch
│   ├── command.py          #   Command, transform, directive, and lifecycle dataclasses
│   ├── context.py          #   PluginContext: the one object every plugin handler receives
│   ├── loader.py           #   Plugin discovery and loading
│   ├── output_levels.py    #   Output-level vocabulary shared between `PluginContext` and `IOHandle`
│   ├── params.py           #   Declarative command parameters -- parse/coerce/validate before the handler
│   ├── registry.py         #   The engine's registrations as one value, replaced whole and never edited (registry `registry-published-whole`)
│   ├── views.py            #   Views: how a typed answer looks in prose, kept apart from the answer itself
│   └── waiting.py          #   A wait a person can watch and stop: the one loop behind `/delay` and `/port.connect timeout=`
├── profile/                # (1373 lines) Device-profile schema, loader, validator, and type registry
│   ├── loader.py           #   Device profile: declarative description of a serial device
│   ├── matcher.py          #   Match a typed command line against a profile's command catalog
│   ├── schema.json         #   The JSON Schema a device profile is validated against (Draft 2020-12)
│   └── types.py            #   Profile-local user-defined types for the v2 device profile schema
├── protocol/               # (2819 lines) Binary-protocol toolkit: format-spec parser, CRC catalog, .pro runner
│   ├── core.py             #   Binary protocol utilities - hex parsing, framing, pattern matching, script parsing
│   ├── crc.py              #   CRC plugin loading and registry (termapy-side)
│   ├── runner.py           #   Headless protocol test runner with JSON result output
│   ├── type_codes.py       #   The format-spec type codes -- one table, every consumer iterates it
│   └── viz.py              #   Visualizer plugin discovery and loading
├── symbols/                # (3120 lines) Symbol tables -- named addresses for a firmware build
│   ├── converters/         #   Symbol converters -- a build's ELF or linker map in, termapy symbols out
│   │   ├── elf.py          #     ELF converter -- a build's symbols, with their C types from its debug info
│   │   └── xc32.py         #     Microchip XC32 (GNU ld) linker-map converter -- the only home of XC32 knowledge
│   ├── address.py          #   The address grammar -- what consumes a symbol table
│   ├── format.py           #   Prose renderers and their structured `data=` twins, side by side
│   ├── provenance.py       #   Is the loaded symbol table still the one the map would produce?
│   ├── session.py          #   Session state for the loaded symbol table, and the auto-load rule
│   └── table.py            #   The symbol model and termapy's one symbol-file format
├── templates/              #              Desktop-shortcut templates and icons for /cfg.icon (Windows, macOS, Linux)
├── usb/                    # (3980 lines) USB lookup tables for serial-port debugging tools
│   ├── _vendors_full.py    #   USB Vendor ID -> canonical vendor name (generated)
│   ├── aliases.py          #   USB manufacturer descriptor -> short display alias
│   ├── chips.py            #   USB-serial chip identification by (vendor_id, product_id)
│   └── vendors.py          #   USB Vendor ID -> silicon-vendor name lookup
├── vendor/                 #              Vendored dependencies: pyserial, xmodem, ymodem (licenses in LICENSES.md)
├── widgets/                #              Custom Textual widgets for termapy's TUI
│   ├── checkbox.py         #   StrongCheckbox -- a Checkbox with a clearer on/off glyph
│   ├── link_log.py         #   LinkLog -- the output pane, whose links say on hover what a click does
│   ├── prompt_input.py     #   The REPL prompt: an Input that hands a paste of several lines to the app
│   ├── selectable_log.py   #   SelectableRichLog -- a RichLog whose rendered lines select and copy
│   ├── selection_list.py   #   StrongSelectionList -- a SelectionList with a clearer on/off glyph
│   ├── status_bar.py       #   The status line beside the REPL input: progress text and the byte counts
│   └── suggester.py        #   CommandSuggester -- input type-ahead from REPL commands + history
├── app.py                  # (4958 lines) Textual TUI frontend: the app, its panes and buttons, and the wiring around the engines
├── app_dirs.py             #              User-level application directories and files for termapy
├── app_hooks.py            #              TUI-specific REPL hooks registered against the app's ReplEngine
├── breadcrumbs.py          #              Breadcrumbs: every running termapy leaves a file saying what it holds, so `--alive`, `--stop` and `--watch sessions` can find it
├── capture.py              # (557 lines)  Capture engine - file capture state machine (no UI dependency)
├── capture_view.py         #              TUI capture-progress view: start/stop, status bar, and progress widget
├── cli.py                  # (1158 lines) CLI serial terminal - no Textual dependency
├── cli_flags.py            #              Print-and-exit handlers for termapy's CLI flags
├── cli_modes.py            #              Command-line modes: the one job a command line runs, and the only options that job takes
├── cli_prompt.py           #              The CLI's interactive prompt: prompt_toolkit history, completion and session
├── config.py               # (2601 lines) Config file management - paths, defaults, loading, and serial port setup
├── config_resolve.py       #              Config-path resolution helpers
├── converters.py           #              Converter registries -- vendor files in, termapy data out, one record type
├── credits_data.py         #              The dependency and attribution registry -- one table, every consumer iterates it
├── defaults.py             # (1159 lines) The config schema, one table, and the file templates
├── demo.py                 # (2100 lines) Simulated serial device for demo mode
├── demo_ndjson.py          #              Simulated NDJSON serial device for `DEMO_JSON` port name
├── demo_port.py            #              Simulated serial port: the pyserial surface every reserved port's simulator shares
├── demo_vt100.py           #              Simulated VT100/ANSI serial device for the `DEMO_VT100` port name
├── demo_zmodem.py          #              The demo device's ZMODEM peer: the real engine, stepped synchronously
├── diag_log.py             #              Diagnostic log: termapy's record of itself, one file per process, for when something goes wrong
├── entry.py                #              Termapy CLI entry point
├── env_flags.py            #              Security-policy env-var gates, read once at process start
├── folder_ops.py           #              Shared folder-operation handlers for per-config data folders
├── folders.py              #              Folder and file constants -- single source of truth
├── help_dynamic.py         #              Helpers for building dynamic `long_help` callables
├── help_pages.py           #              The help pages, the Markdown under `help/`, read as text for a reader with no browser
├── help_server.py          #              The HTML help's server: a process of its own that serves the help to a browser and outlives the termapy that started it
├── help_tooltip.py         #              The Help-button tooltip: version status + open-source attributions
├── highlighting.py         #              Syntax highlighting for the editors through Pygments: text and a lexer name become Textual's per-line highlight map, in UTF-8 byte offsets
├── history_nav.py          #              Command history: the one reader and writer of a config's history file, and the Up/Down cursor
├── host_facts.py           #              What termapy reads of the machine it runs on: its OS, CPU, GPUs, displays, power and memory
├── idioms.py               #              The global idioms: what reads the same on every command, one row each
├── info_views.py           #              Read-only info views for the TUI
├── install_info.py         #              Detect how termapy was installed, for upgrade-command hints
├── load_report.py          #              The load report: what the last config load put in the session, one row per file
├── local_fonts.py          #              The fonts in what a browser shows, an SVG screenshot's and the `--web` page's, fetched from no other site
├── markup.py               #              Rich markup: the one home for turning text into markup and back
├── matching.py             #              The one reader for a typed name: every name filter and every did-you-mean shares its rules
├── memory.py               # (907 lines)  Device memory access -- bytes in, bytes out, over an injected exchange
├── memory_views.py         # (395 lines)  Typed views over device bytes -- layer 3 of the memory design
├── migration.py            # (1070 lines) Config schema versioning and migration chain
├── palette_provider.py     #              Textual command-provider that surfaces termapy's PALETTE_CMDS
├── pickers.py              #              Modal-picker callbacks for the TUI
├── port_allow.py           #              Which ports this process may open and list: `TERMAPY_ALLOWED_PORTS`, read once
├── port_control.py         # (3283 lines) Pure functions for serial port control - no Textual, no pyserial imports
├── port_format.py          #              The serial-port table: one row per port, the same in every list of ports
├── port_server.py          #              Share serial ports on the network over RFC 2217: the core of `termapy --serve`
├── proto_debug.py          # (1432 lines) Interactive protocol debug screen
├── release.py              #              This termapy release: its version, its date, and the date's short spelling for people
├── repl.py                 # (4013 lines) REPL engine for termapy - plugin-based command dispatch and scripting
├── request_response.py     #              Request/response I/O pipeline for synchronous device exchanges
├── response_parsers.py     #              Pure response parsers for the profile response formats
├── run_docstring.py        #              Parse a `.run` script file's leading docstring block
├── scripting.py            # (1207 lines) Template expansion, script parsing, and shared utilities for termapy
├── serial_engine.py        # (998 lines)  SerialEngine - orchestrates serial port, reader, and capture
├── serial_port.py          # (890 lines)  Serial port I/O wrapper and reader data processor
├── session_log.py          #              Session log: a frontend's transcript of a config's sessions, written by one class in every frontend
├── session_watch.py        #              Session watch: what the running termapys do, as a log line for each start, change and exit, and each line their session logs gain
├── speed_test.py           #              The speed test's layers: one load of numbered lines, timed through each part of the path received text takes
├── terminal_host.py        #              Base class for the TUI, CLI and MCP frontends: builds the PluginContext, owns the one TX path
├── title_bar.py            #              Title-bar rendering for the TUI App
├── tree_render.py          #              Render a 2-level file tree with box-drawing connectors
├── typed_lines.py          #              The lines typed at the prompt, in order, per config: what `/run.last` replays
├── update_check.py         #              The weekly update check: one request to PyPI, and whether the user allows it
├── usb_tree.py             #              Enumerate the whole USB tree, not just the ports that carry a UART
├── variables.py            #              Variable engine: the `$(NAME)` namespace, storage, and expansion
├── vt100.py                #              --vt100 passthrough mode: a raw, Textual-free serial terminal on the engine
├── web_server.py           #              The `--web` server: textual-serve's, whose page loads everything from the server itself
└── zmodem_transport.py     #              The ZMODEM engine bound to termapy's byte transports, and the transfer cores
```

<!-- module-tree:end -->

**Engine in core, command surface in `builtins/`.** This split recurs, and the test for it
is "who calls the engine". `port_control.py`, `port_format.py`, and `usb_tree.py` are
engines; `builtins/commands/port.py` is the command surface built on them, and
`cli_flags.py` calls the same engines directly for `--ports` / `--usb`, so they stay in
core rather than moving into the plugin. `variables.py` is the same shape: it owns the
`$(NAME)` namespace that every frontend registers into at startup and that `repl.py`
expands on the dispatch path, while `builtins/commands/var.py` is just `/var` and the
`$(NAME) = value` directive. `symbols/` <- `builtins/commands/sym.py` is the third example:
the symbol table, its file format, the address grammar and the auto-load rule are core
(`ReplEngine.fire_lifecycle` loads the sidecar), and `/sym.*` is the thin command surface.
`memory.py` <- `builtins/commands/mem.py` is the fourth: the wire dialect, chunking and
continuity are core, `/mem.*` wires them to `ctx.serial` and renders.
Infrastructure core needs does not live under `builtins/`, however natural the matching
command feels.

`usb/` is a different kind of thing: a dependency-free table package kept separable for a
possible standalone release, which is why live platform probing (winreg, cfgmgr32, sysfs)
lives in `usb_tree.py` and not in it.

## The plugin system

The plugin system is the central abstraction. Everything flows through it.

### Command

A `Command` declares a REPL command: its name, args, help text, handler function, and optional subcommands:

```python
COMMAND = Command(
    name="cfg",
    args="{key {value}}",
    help="Show or change config values.",
    handler=_handler,
    sub_commands={
        "save": Command(help="Write the session's changed settings.", handler=_handler_save),
        "list": Command(help="List all config files.", handler=_handler_list),
        "icon": Command(
            help="Create a desktop launcher.",
            handler=_handler_icon,
            sub_commands={
                "remove": Command(help="Delete the launcher.", handler=...),
                "list": Command(help="List every launcher.", handler=...),
            },
        ),
    },
)
```

The subcommand tree is flattened at registration into dotted names (`cfg.save`, `cfg.icon.remove`) that the dispatch system looks up directly. The `/help` command walks the tree to show hierarchical output.

### Hooks

A **hook** is a command a host registers directly via `repl.register_hook(...)` instead of shipping as a plugin file: the TUI in `app_hooks.py`, the CLI in `cli.py`; the MCP server registers none. Hooks exist for the small set of commands that need *live frontend internals* a plugin can't reach through `PluginContext` — mounting a Textual overlay, driving a modal dialog. Examples: `demo.vt100`, `help.open`. A frontend never registers a second handler for a command another frontend has: it changes how a command works through a host method or a handle field (`_switch_to_cfg_path`, `ctx.internal.edit_file`), so `/cfg.load` and the `/edit` family are one builtin each (registry `one-handler-per-command`).

Hooks and plugins share one registry and one dispatch path; a hook is just a late, host-supplied entry that can override a plugin of the same name (see [Loading order](#loading-order-later-overrides-earlier)). A host declares a hook as a plugin declares its `COMMAND`, a `Command` with its full name (`register_hook(Command(name="demo.vt100", ...), source="app")`), and the engine builds its entries through the loader's own path (`loader.command_entries`), so every `Command` field reaches a hook; a dotted name joins its family and takes the family's group, as a loaded subcommand does. The rule of thumb: if a command can be expressed through `PluginContext`, it's a plugin (large, portable set); if it genuinely needs Textual/host state, it's a hook (small, frontend-bound set).

### PluginContext

Every handler receives a `PluginContext`, the stable API boundary between plugins and the app. The context is a thin shell over five **handles** — four capability domains, plus `internal`, the engine and host services, which deliberately isn't a domain:

- **`ctx.io`** — text in/out: the level-gated `result` / `output` / `status` channels (and their Rich-markup variants, where any text interpolated into the markup goes through `escape_markup`) plus `log` and `clear_screen`, which work in every frontend.
- **`ctx.serial`** — the serial connection: state (`is_connected`), lifecycle (`connect`, `disconnect`, `apply_port_effects`), I/O primitives (`write`, `read_raw`, `drain`, `wait_idle`, `rx_queue`), and passive byte observers (`rx_observer`, `tx_observer`).
- **`ctx.fs`** — the filesystem layer: the config's data folders (`folder(name)` for any `FOLDERS` key), `resolve()` for a typed file name in one, `open_file()` and `reveal_file()`, and the guards a write passes (`guard_file_write`, `guard_code_folder`, `guard_external_path`). Every folder is read from `ctx.config_path` when asked, so a config switch sets that one value and the folders follow.
- **`ctx.ui`** — actions that need a frontend's own surface (`confirm`, `export_screenshot`, `exit_app`, `switch_ui`); a gated one raises `MissingCapability` where the frontend lacks its capability: the TUI has them all, the CLI's `confirm` is a y/n prompt, and MCP has none.
- **`ctx.internal`** — the engine and host services (`InternalHandle`): the command table, config apply, the script engine, capture, the editor, and the frontend's own screens, which a plugin cannot import (the engine imports the plugin package; the screens are Textual) and so are injected here.

The remaining members (`ctx.cfg`, `ctx.config_path`, `ctx.capabilities`, `ctx.prefix`, `ctx.dispatch`, `ctx.ns`, `ctx.arg`, `ctx.flag`, `ctx.wait_for_match`, ...) sit directly on the context. The member-by-member reference is the [PluginContext API reference](src/termapy/help/writing-plugins.md#plugincontext-api-reference) in the plugin-writing guide, which ships in the app and is the one home for it; this document stops at the shape.

A public member earns its place: some plugin calls it, or the guide explains it. What only the engine and the frontends use starts with an underscore (`ctx._wants_data`, `ctx.io._write`, `ctx.internal._open_picker`), and no plugin reads one (registry `context-surface-used`). What a handle needs from the context — the output level, the config, the capabilities its gates ask — is a callable `PluginContext.__post_init__` wires, never a copy, so a host that assigns `ctx.capabilities` or `ctx.config_path` later has told every handle.

**Capability gating.** Some handle methods are gated on `CapabilitySet` flags: `ctx.ui.confirm()` requires `confirm_dialog`; `ctx.fs.open_file()` and `ctx.fs.reveal_file()` require `gui_apps`; `ctx.internal.edit_file()` requires `file_editor`; `ctx.wait_for_match()` requires `block_until`. Calling one in an environment that did not grant the capability raises `MissingCapability`, which the dispatcher turns into `CmdResult.fail`. These are the only doors to the desktop, the shell and the host's facts: the raw primitives behind them (`open_with_system`, `webbrowser`, `subprocess`, `input()`) live in the homes `tests/test_architecture.py` lists, and a handler that calls a door declares the capability (registries `raw-primitive-one-home`, `gated-call-declares-need`).

Commands declare what they need with `Command(needs=CapabilitySet(...))`, and the dispatcher refuses a handler whose `needs` are not met, so most mismatches fail *before* the handler runs. A capability explains itself: `/help capability` lists them from the fields, `/help <name>` explains one with the commands needing it, and a REQUIRED CAPABILITIES row links there (registry `capability-declared-once`).

Nine capabilities are dynamic, set per dispatch by the engine (`ReplEngine._effective_capabilities`) rather than by the environment:

- `config_loaded` while a config is loaded, `serial_connected` while a port is open;
- `port_settings` unless the open port is `socket://` (which carries no settings or lines), `local_timing` unless it is a network port;
- `profile_loaded` while a device profile is loaded, `symbols_loaded` while a symbol table has entries, `capture_idle` while no capture runs;
- `block_until` inside a script, `script_idle` outside one.

A command missing only session state gets the state as its answer (`No config loaded.`, `Disconnected.`, `No profile loaded.`, ..., from `capabilities.STATE_MESSAGES`, the one place each is spelled) rather than an environment refusal, on every route to a handler, typed `/term.raw` included. Whatever asks whether a command can ever run somewhere (`/help`'s AVAILABLE row, the MCP catalog) treats the dynamic ones as attainable (`capabilities.attainable`).

Every plugin has first-class access to the whole context, `ctx.internal` included: the built-ins are the working examples a plugin author copies, and they use nothing an external plugin cannot. `ctx.internal` serves **two jobs**:

1. **Frontend escape hatch** — slots that genuinely need Textual or threads. `delay_progress`, for instance, draws a wait in the TUI's ghost text and bar, prints a bar in the CLI and does nothing under MCP, so one `/delay` handler serves all three. Capture, proto-debug, the picker screens, and threaded script runs are here too.
2. **Engine forwarders** — slots like `dispatch` / `apply_cfg` / `in_script` that just reach the live `ReplEngine`. They're *injected rather than imported* because `repl.py` imports the plugins package, so a plugin importing `repl` would be circular — there's no other way for a Textual-free, repl-free plugin to reach the running engine.

**What a plugin may import.** Core's published names are a plugin's library — `scripting`, `folders`, `folder_ops`, `defaults`, `matching`, `protocol`, `symbols`, `help_dynamic`, `idioms`, `config`, `usb` and the rest — and a plugin imports them the way the built-ins do. A leading-underscore name is never imported, and a plugin never imports another plugin: two commands talk through `ctx.internal.dispatch` (`/run.help` runs `help run`), so the load-order override reaches every command, and a helper two plugins share is core (`edit_command` in `folder_ops`, `find_matches` in `scripting`). Registry `plugins-import-published-only`, the mirror of `core-imports-published-only`; both are `ast` walks in `tests/test_architecture.py`.

What sits on `ctx.internal` is what has no other home. Pure work stays in pure modules (the JSON config write behind `save_session` is `config.py`'s), pure data elsewhere (`ctx.prefix`, config-value coercion in `scripting`), and the serial lifecycle (`connect`, `disconnect`, `apply_port_effects`, `rx_queue`) is `ctx.serial`'s. The escape-hatch slots are TUI screens with one narrow user each: `open_proto_debug` (`/proto.debug`), `update_find_bar` (`/find`) and the dispatcher's own `_open_picker`, for a bare command that declares a `picker`; outside the TUI they do nothing, or are None and the command's `bare_sub` runs. On `ctx.ui` they would clutter a general API with one-off methods, so they live on `internal`, the one handle that is not a domain. The engine forwarders cannot move without an import cycle between `plugins` and `repl`; the most they could become is one typed engine reference.

#### Namespaces (`ctx.ns()`)

`ctx.ns(name)` returns a session-scoped dict, created lazily on first access, shared across every call with the same name for the lifetime of the `PluginContext`. It is the supported way for both built-in and third-party plugins to keep per-session state - a sanctioned alternative to monkeypatching `ctx` or using module-level globals.

Namespaces are plain mutable `dict`s. They are not persisted (use `ctx.cfg` for that) and not isolated - any caller can read any namespace. The name is a collision-avoidance convention, not access control, which lets cooperating plugins share state on purpose (a "stats" plugin can walk every namespace and surface counters without the producers knowing it exists).

Built-ins use namespaces as worked examples of the pattern:

```text
ctx.ns("seq")              - sequence counters, mutated by {seqN+} template expansion
ctx.ns("active_profile")   - the loaded device profile (set by /profile.load)
ctx.ns("symbols")          - the symbol session: build, device files, merged table (written only by symbols/session.py)
ctx.ns("flags")            - engine-owned toggles: echo, echo_repl, color, output_level, hex, line_no, traffic
```

The `flags` namespace is engine-reserved. Third-party plugins should use their own namespace name (conventionally the plugin name, e.g. `ctx.ns("myplugin")`). `TerminalHost._init_flags` seeds the flags from the config at startup and again at every load (`_reset_session`), with what the user asked for at launch and the host's own rules laid over; read sites access them with bare key lookups, so a missing key is a construction bug, not silent drift.

Contrast with `ctx.internal`: `InternalHandle` holds Textual, threading, and pyserial handles that genuinely cannot be generified. Anything that's just a dict or a flag lives in a namespace instead. Looking at the field list of each is the fastest way to see the distinction - `ctx.internal` is the escape hatch for privileged frontend state, `ns()` is the uniform state primitive for everything else.

Session moments (app start, a config load, a connect, a script) reach plugins as lifecycle hooks; see [Lifecycle](#lifecycle), which is the one home for them.

### Loading order (later overrides earlier)

```text
1. builtins/commands/        - built-in command plugins (one module per command family)
2. termapy_cfg/plugin/       - user plugins (all configs on this machine)
3. termapy_cfg/<name>/plugin/ - per-config plugins (one config only)
4. App hooks (app_hooks.py, cli.py) - commands needing frontend access (demo.vt100, help.open)
```

A user plugin with the same name as a built-in replaces it. App hooks override everything, since they need what only a frontend has (Textual widgets and the screen in the TUI, a browser for `help.open`).

Layers 2 and 3 are resolved by the engine (`ReplEngine.resolve_plugins`) inside `fire_lifecycle` on `on_app_start` and `on_config_load`, identically in the TUI, CLI and MCP server, and rebuilt from scratch on every config switch, so a per-config transform, directive or hook goes away with its config. The rebuild is one draft, published whole (registry `registry-published-whole`, see Threading model), so a reader on another thread never sees it half done. The order is enforced by the engine rather than by call sequence: a folder plugin whose name an app hook owns is skipped with a warning, however early the frontend registered the hook. `TERMAPY_TRUSTED_PLUGINS_ONLY=1` drops layers 2 and 3 in every frontend; the engine takes the policy as a constructor argument (`trusted_only`) with the frozen env flag as its default, and `global_root` names the folder whose `plugin/` child is layer 2 (None = `config.cfg_dir()`), so a test can drive the whole path against a temp folder.

Layers 2 and 3 also reload while termapy runs (`ReplEngine.reload_changed_plugins`, registry `plugin-reload-between-entries`). Each entry point compares the folders' files, by modification time and size, with what the last load saw: `dispatch_full` for a typed, clicked or CLI line, the MCP call before its safety gate, the TUI's paste before its first line. When a file is new, changed or removed, it runs `resolve_plugins`, then the folder plugins' `on_config_load` hooks. It never reloads inside a script, a paste or a running command (`in_sequence`, `_handler_depth`), and it keeps `ctx.ns()`. On a line that answers with a JSON envelope (`_line_wants_json`), what the reload printed is held and the envelope carries it in `output_lines`. `/plugin.reload` asks for the same load explicitly (`ReplEngine.reload_plugins`, through `ctx.internal.reload_plugins`), a script included; its CHANGE column compares with `_listed_stamps`, the config load's or its own last call's. A folder plugin compiles its source at every load (`loader._SourceOnlyLoader`): the bytecode cache matches by whole second and size, so it would miss a quick same-size save. A file watcher was weighed and dropped (decision 2026-12-22): under WSL, a watcher on a Windows folder saw no events, and the comparison costs microseconds.

### Transforms

A `Transform` rewrites command text after the REPL/serial routing decision. Separate chains for REPL commands and serial commands, each a `(ctx, text) -> text`. Used by the `var` plugin to expand `$(NAME)` placeholders and by `env` to expand `$(env.NAME)`:

```python
TRANSFORM = Transform(
    name="var",
    help="Expand $(NAME) placeholders from user-defined variables.",
    repl=expand_vars,
    serial=expand_vars,
)
```

### Directives

A `Directive` intercepts raw input lines **before** REPL/serial routing, before transforms, before prefix checking. Used for syntax that doesn't fit the `/command` pattern. Returns a `DirectiveResult` with an action (`rewrite`, `warn`, `error`, or `none`):

```python
DIRECTIVE = Directive(
    name="var_assign",
    help="Assign user variables with $(NAME) = value syntax.",
    pattern="$(NAME) = value",
    handler=_directive_var_assign,  # returns DirectiveResult
)
```

The one directive is `var_assign` (in `var.py`): it rewrites `$(PORT) = COM7` into `var.set PORT COM7` and `$(X) <- /cmd` into `var.capture X cmd=/cmd`. The directive system exists so this logic lives in the plugin rather than as a hardcoded special case in app.py.

### Dispatch pipeline

Every line — typed at the prompt or run from a `.run` script — flows through one ordered pipeline, so new behavior attaches to a stage instead of becoming a special case:

```text
raw line
  → Directive       intercept non-/command syntax (may rewrite / warn / error)
  → Transform       rewrite the command text; expand $(NAME) variables
  → Route           starts with the prefix? -> REPL command : serial send
  → Capability gate  command's `needs` vs the frontend's CapabilitySet
  → Handler         the plugin or hook function
  → CmdResult       success / value / error / elapsed
```

**`CmdResult` is the uniform contract.** Every handler returns one, and the active **output level** (`silent` / `quiet` / `normal` / `verbose`) decides which of its channels render. So the *same* handler is correct in a chatty TUI, a normal CLI, a quiet script that only consumes `value`, or an MCP call that treats `value` as structured data — handlers emit through `ctx.io` and never branch on "which frontend am I."

**Variables** resolve in the transform stage from three sources: user-assigned (`/var.set`, or the `$(NAME) = value` directive), the loaded **config**, and the **environment** (`$(env.NAME)`). Because expansion happens before routing, the same `$(NAME)` works in a REPL command and in a bare serial line. The runtime trace of this pipeline is in [Key data flows](#key-data-flows) → *Command dispatch* below.

### Plugin file convention

A plugin file may export any of: a `COMMAND`, a `TRANSFORM`, a `DIRECTIVE`, a symbol converter (the four top-level names `FORMAT` / `DESCRIPTION` / `DETECT` / `convert`, plus an optional `layout` for the file's regions, address width and byte order, and an optional `MAGIC` signature that makes it a binary format reading bytes, the same shape the built-in converters use), and/or top-level lifecycle functions, one per event in [Lifecycle](#lifecycle) (`on_app_start`, `on_config_load`, `on_connect`, ...). All are optional; the loader picks up whatever's there.

```python
def _handler(ctx: PluginContext, args: str) -> CmdResult:
    ctx.io.result("Hello!")
    return CmdResult.ok(value="Hello!")


def on_app_start(ctx: PluginContext) -> None:
    ctx.ns("hello")["greeting"] = "Hello!"


# ── COMMAND (must be at end of file) ──────────────────────────────────────────
COMMAND = Command(name="hello", args="{name}", help="Say hello.", handler=_handler)
```

"Must be at end of file" means after all handler functions it references.

There is deliberately no `Plugin` base class. A plugin is a module that exports stuff; the loader finds what's there. This keeps the mental model one sentence long and avoids the inheritance, decorator, and metaclass traps that creep into most plugin systems. If a plugin needs internal organization, it can use a class *inside* the module - the module boundary is the plugin boundary.

A converter is four names rather than a dataclass because it is one function plus two strings — `Command` earns its dataclass through validation and its many fields, and a wrapper here would exist only to be unpacked. Plugin converters live on the `ReplEngine` with a `source` label (not in the static `CONVERTERS` tuple), so a config switch drops them exactly like commands; `/sym.import` passes them to `find_converter`, which searches the built-in registry too. An empty `DETECT` means explicit-`format=` only — a board's own pipeline should not join format sniffing.

A binary format (`MAGIC`) is recognized by its signature before any text marker is tried, because a binary file can carry another format's marker: an XC32 ELF holds the map converter's `/xc32/` in its debug strings. The ELF converter is the one built-in binary format and the preferred source: one module reads every toolchain's ELF, the symbol table for names and the DWARF debug info for C types, where a linker map is a per-toolchain text report with no types at all. It also reads the initializer of every `const` scalar (`value`) and what a pointer constant points at (`pointee`), the two facts the alias rule in "Device files" consumes (registry `elf-values-const-only`).

### Worked example: the `seq` plugin

`builtins/commands/seq.py` is a small real plugin that exercises both **session-global state** (a namespace) and **lifecycle events** in one file. It owns the `seq` namespace — the counters behind the `{seqN+}` script-template placeholders — and resets that state at the right session boundaries:

```python
from datetime import datetime
from termapy.plugins import CmdResult, Command, TextLine


def _now() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


# --- lifecycle: set up / reset the shared state at session boundaries ---


def on_app_prestart(ctx):  # fires once, before the config load
    ctx.ns("seq")["_start_time"] = _now()


def on_script_start(ctx):  # fires at each OUTERMOST /run (not nested)
    seq = ctx.ns("seq")  # the shared session dict
    seq.clear()  # fresh counters per top-level script run
    seq["_start_time"] = _now()


# --- command: read the shared state ---


def _handler(ctx, args) -> CmdResult:
    numbered = sorted((key, value) for key, value in ctx.ns("seq").items() if isinstance(key, int))
    counters = {f"seq{key}": value for key, value in numbered}
    if not counters:
        return CmdResult.record({}, [TextLine("No counters set.")], value="")
    rows = [(name, str(count)) for name, count in counters.items()]
    line = ", ".join(f"{name}={count}" for name, count in counters.items())
    return CmdResult.record(counters, rows, value=line)


COMMAND = Command(name="seq", help="Print sequence counters.", handler=_handler)
```

What it demonstrates:

- **Global/session state** lives in `ctx.ns("seq")` — a plain dict shared across every call for the life of the `PluginContext`. The `{seqN+}` transform writes counters here; `_handler` and the template engine read them. No module-level globals, no monkeypatching `ctx`.
- **Lifecycle** keeps that state honest: `on_app_prestart` seeds it once, before the config load, so `{starttime}` and `{elapsed}` count from the start of the session; `on_script_start` clears it at the top of each outermost script so runs don't bleed into each other — and since nested `/run` doesn't re-fire, inner scripts inherit the outer run's counters. The engine knows nothing about sequence counters; the plugin owns the policy.

- **A record answer**: the handler prints nothing.  `CmdResult.record` carries the counters as `data` (`{"seq1": 3}`) and the rows a person reads; dispatch prints the rows, or hands the record alone to `--json` or MCP (registry `record-one-format`).

Copy this shape for any plugin that needs per-session state with setup/reset semantics. (The full file adds `_start_perf`, the clock behind `{elapsed}`, an `on_config_load` hook that restarts the clock, a `seq.reset` subcommand, and a dynamic `long_help` that reads the live state.)

### Device files: the board's registers, not the build's

A linker map holds what the firmware defines, never the registers the silicon fixes, so those live in **device files** (`devices/`): `<cfg>/dev/*.device.json`, plus a global `termapy_cfg/dev/` that loads into every config, a per-config file overriding a global one with the same `device`. How to use them is [help/devices.md](src/termapy/help/devices.md); this is how they fit into the symbol table and `/mem.*`.

**Two inputs, one table.** The symbol session (`symbols/session.py`) keeps the build (the sidecar) and the devices apart and rebuilds one merged `table` from them through a single installer, so `/sym.import` replaces the build half and cannot drop the board half, and the sidecar never receives a device row (registries `device-files-not-build`, `symbols-one-owner`). The merge also derives **aliases** from the build: a pointer constant to a struct whose value is exactly one block's base names that block's registers under its own name (`SPI_PORT_DIR` for `PORTC_DIR`), copies of the registers with the safety fields unchanged, so a system name comes from the firmware's own `volatile PortGroup *const SPI_PORT = ...` line rather than from a hand-copied address (`devices.alias_blocks`, registry `alias-from-pointer-constant`). A pointer to one word, an address at no base, a shared base or a taken name yields none, and the load says which it skipped.

**A register is a probe.** `Symbol` carries the three safety fields the memory commands act on (`rmw`, `access`, `read_effect`); an unstated `access` takes its section's (`text` and `rodata` are read-only), so an `ro` variable, constant or register refuses every writing command. Everything a viewer shows (peripheral, description, reset, structured fields) stays on `devices.Register`. A device file also changes what `/mem.*` will *read*, because reading a register can change live silicon where reading a variable cannot. `devices.registers_in_range` answers the one question the gates ask, whether a byte range touches a register, and `devices.distinct_spans` collapses the mode aliases an SVD emits (several definitions at one address), so:

- `/mem.dump` refuses a span covering two or more distinct registers, and `/mem.str` a scan that could reach any;
- a `wo` register refuses every reading path, the read half of `/mem.or` and `/mem.not` included;
- an allowed peripheral read is logged like a write.

Naming one register stays allowed; the *sweep* is what is refused. The gate is address containment rather than per-register knowledge because vendor files rarely say which registers are destructive to read (`readAction`); where one does, on a register or on any of its fields, the import sets `read_effect`.

**Folder presence is the declaration.** There is no shipped catalog and no cfg key: `dev/` is the board's bill of materials, and a catalog would be a copy-from folder, never a load layer. The user's own **library** is that copy-from pool, and nothing in it loads. It has the same two layers as `plugin/` and `dev/`, the config's `<cfg>/lib/` over the shared `termapy_cfg/lib/` (`devices.library_layers`), so a checked-in config folder carries its parts; `devices.scan_library` reads each part's header only and refuses a file whose `device` field disagrees with its filename.

**A reference places a library part.** `/dev.import` writes the converted part to a library and a reference into `dev/`, `{"ref": "<part>", "instances": [...]}`. The library part keeps the registers and stays pristine; the reference supplies only this board's placement, so one part serves every config that uses the chip, and re-importing a newer conversion cannot lose a board's bases. A reference may override `instances` and nothing else, since one that could redefine registers would be a fork. A reference to a **relocatable** part must state its own placement rather than inherit the library part's: those are an example, and inheriting them would load every register at a plausible but wrong address, the hazard that makes a bare relocatable file an error.

**Converters normalize the vendor's format.** As `xc32.py` normalizes a linker map, `/dev.import` runs a device converter (`devices/converters/`, CMSIS-SVD built in) and writes the document it returns as a `.device.json`, so a converted part and a hand-written one pass the same validation and the file on disk is the source of truth. Symbol and device converters share one record type and lookup (`converters.py`); a plugin file picks its kind with `KIND`, and the engine keys them by `(kind, format)` so the two never collide or cross over.

## Lifecycle

The frontends decide **when** a session moment happens; the engine decides **what** happens at it. Every frontend announces the same eight moments with `ReplEngine.fire_lifecycle(name)`, and whatever must happen the same way in the TUI, the CLI and the MCP server hangs off those calls instead of off frontend code. That is why a config's plugins, symbols and device files load identically everywhere, and why a new load-time step is one edit in the engine rather than three in the frontends.

| Event | When | Fired by | Core listeners, before the plugin hooks |
| --- | --- | --- | --- |
| `on_app_prestart` | once, first: after the session variables are registered and the frontend's own pre-start work (the TUI's session log opens) | `TerminalHost._fire_app_start` | none |
| `on_app_start` | once, after pre-start, before the first dispatch and the startup auto-connect | `TerminalHost._fire_app_start` | prune, plugin resolution, symbol and device auto-load, the load report |
| `on_config_load` | a config switch (`/cfg.load`, the picker) | `app.py`, `TerminalHost._switch_to_cfg_path` | the same as `on_app_start` |
| `on_app_stop` | graceful shutdown (not a crash) | `app.py`, `cli.py`, `mcp/server.py` | prune |
| `on_connect` | a port opened, before the reader starts | `TerminalHost._connect` | none |
| `on_disconnect` | before a port closes, a switch's included | `TerminalHost` | none |
| `on_script_start` | the outermost script begins | `ReplEngine` | none |
| `on_script_stop` | the outermost script ends, on `/stop` or an error too | `ReplEngine` | none |

### Pre-start

Some things must be running before the session starts, and depend on nothing the config load brings: the session variables, which every hook and command after them may expand, and the session log, since the startup load report should be in it. `TerminalHost._fire_app_start` is the one place the app start is announced, in every frontend, and a test fails if any other code fires either event (registry `prestart-before-start`). It runs the shared pre-start work (`_register_vars`: `$(FRONT_END)` from the host's `front_end` name, `$(CFG)` and `$(CFG.*)`), then the frontend's own (`_on_app_prestart`, where the TUI opens its log and then shows the VS Code tip, so the tip is first on screen, once per run, and logged; the MCP log needs no opening and the CLI keeps none), then the `on_app_prestart` hooks, then `on_app_start`.

A host that was built but never started has no variables, no folder plugins and no symbols, so a test that drives one starts it the same way. Only built-ins and the frontend can use pre-start (`seq` starts the session clock there): folder plugins load during `on_app_start`, so a folder plugin's `on_app_prestart` would never run, and the engine skips it with a warning rather than drop it silently.

### One config-load pass

A load first calls `TerminalHost._reset_session`, which forgets the session and
seeds the flags from the new config (registry `config-load-deterministic`), then
fires this pass. A start has nothing to forget and goes straight to the pass.

```text
fire_lifecycle("on_app_start" | "on_config_load")
  → prune empty data folders       folders.prune_empty_folders
  → resolve_plugins()              drop every folder registration, then load
                                   termapy_cfg/plugin/ and <cfg>/plugin/,
                                   as one draft published whole
                                   → a row per plugin file
  → symbols_session.autoload()     sidecar + dev/ files → ctx.ns("symbols")
                                   → the sidecar's row, a row per device file
  → load_report.replace(rows)      the session's load report (below)
  → print it once                  not for --run / --exec, not to MCP
  → plugin hooks, in load order    each in its own try; a failure to status
```

The order is the contract. Resolution runs before the hooks, so a folder plugin's own `on_app_start` / `on_config_load` fires in the pass that loaded it; the symbol auto-load runs before them, so a hook already sees `ctx.ns("symbols")`; and `on_app_start` runs before the startup auto-connect in every frontend, so an `on_connect` hook or `on_connect_cmd` already has the table. A switch rebuilds both plugin layers from scratch: a per-config transform, directive or hook goes away with its config, and a global module runs again, which is why session state belongs in `ctx.ns()` and not in module globals.

The core listeners are deliberately not plugin hooks, which would drift per frontend, and not a `set_context` / `replace_cfg` side effect, which double-loads on the CLI/MCP switch that rebuilds the context. Work tied to one frontend's moment stays in that frontend: MCP's profile auto-load runs from `_on_connected`, after the reader starts, because `/profile.load cmd=` needs the device's reply and `on_connect` fires before the reader pumps.

### The load report

Each loader in the pass returns rows instead of printing a load line, all of one shape (`load_report.load_record`): kind, name, layer (`global` or the config), file (relative to its layer's folder), count, the kind's own detail, and an error. `fire_lifecycle` replaces the engine's `LoadReport` with them and prints it through `_render_view`, the one place a table becomes lines, so startup reads exactly as `/cfg.loaded` does and `--json` and MCP get the same rows as data (registry `load-report-one-table`).

Under `quiet_start` (the default) the table goes to the session log only. The screen shows the symbol table and device files (`load_report.startup_files`), each path a link that the TUI shows from the config root and the log keeps whole, `Connected: <port>` and whatever went wrong, printed where it happened, while the log keeps the table and the full connect line. A file that fails is reported where it fails and is also a row with its error, so an agent that never saw startup still learns it. MCP adds the profile it auto-loads on connect and drops it at the disconnect. A later `/sym.import`, `/dev.import` or `/profile.load` is that command's own answer and leaves the report alone.

### Plugin hooks

A plugin reacts to any of the eight moments (pre-start only from a built-in) by exporting a top-level function named for the event, taking `ctx`. There is no `Plugin` base class and no decorators: a plugin is a module that exports things, and lifecycle functions are more things it can export. Hooks live in one flat tuple in load order (`ReplEngine.registry.lifecycle_hooks`); `fire_lifecycle(name)` calls the matching ones in registration order, catching exceptions per hook so one bad plugin cannot stop the rest, and reports a failure through `ctx.io.status`.

Script hooks fire only at the top level: a nested `/run` does not fire `on_script_start` again, so a plugin that clears state there keeps it through inner scripts. A plugin that needs per-file nesting tracks depth itself through `ctx.internal.in_script()`. The `seq` plugin ([worked example](#worked-example-the-seq-plugin)) is the pattern: it owns its counters in `ctx.ns("seq")` and clears them in `on_script_start`, so each run starts clean without `ReplEngine` knowing anything about sequence counters.

Adding an event is two edits: append its name to `LIFECYCLE_HOOK_NAMES` (`plugins/command.py`), and call `fire_lifecycle(name)` once from the moment it names, in the shared code (`TerminalHost` or `ReplEngine`) wherever that moment is shared.

## Rules

The rules the layers rely on are listed in [docs/rules.md](docs/rules.md), the rule registry, one row each: a stable id, whether a test enforces it (a guarantee) or review does (an assumption), and the test. Each test that pins a rule carries its id as a `@pytest.mark.rule` marker, and a guard in `tests/test_architecture.py` keeps the table and the markers agreeing both ways (registry `rules-registry`). The decisions behind the rules, and the choices that are not rules at all, are in [docs/decisions.md](docs/decisions.md), dated and append-only.

## Layer diagram

```text
┌──────────────────────────────────────────────────┐
│  app.py - SerialTerminal, the Textual TUI        │
│  ┌─────────────┐ ┌──────────┐ ┌──────────────┐   │
│  │ Title Bar   │ │ RichLog  │ │ Bottom Bar   │   │
│  │ (X,Help,Cfg,│ │ (serial  │ │ (/, Input,   │   │
│  │  Run,Proto, │ │  output) │ │  <Rec>, find,│   │
│  │  Port,Status│ │          │ │  DTR/RTS,Cap)│   │
│  └─────────────┘ └──────────┘ └──────────────┘   │
│  ┌──────────────────────────────────────────┐    │
│  │ dialogs/ - Modal Screens (per-file pkg)  │    │
│  │ ConfigPicker, ConfigEditor, PortPicker,  │    │
│  │ ScriptPicker, ConfirmDialog, QuickSetup  │    │
│  └──────────────────────────────────────────┘    │
│  ┌──────────────────────────────────────────┐    │
│  │ proto_debug.py - Proto Debug Screen      │    │
│  │ Interactive send/expect with visualizers │    │
│  └──────────────────────────────────────────┘    │
│  ┌──────────────────────────────────────────┐    │
│  │ App Hooks - commands needing Textual     │    │
│  │ help.open, demo.vt100                    │    │
│  └──────────────────────────────────────────┘    │
│  cli.py - CLITerminal, the plain-text peer       │
│  mcp/server.py - MCPHost, the MCP peer           │
├──────────────────────────────────────────────────┤
│  terminal_host.py - TerminalHost                 │
│  • Base class of all three frontends             │
│  • Builds PluginContext; owns the one TX path    │
│  • App start, config switch, session reset       │
├──────────────────────────────────────────────────┤
│  serial_engine.py - SerialEngine                 │
│  • Owns SerialPort, SerialReader, and a          │
│    CaptureEngine unless a run never captures     │
│  • connect() / disconnect() / read_loop()        │
│  • Callback-driven - no Textual dependency       │
├──────────────────────────────────────────────────┤
│  serial_port.py - SerialPort + SerialReader      │
│  • SerialPort: write, read_raw, drain, idle wait │
│  • read_frame: one reply, by its silence gap     │
│  • send_line: line ending, encoding, pacing      │
│  • SerialReader: bytes → lines, EOL, ANSI, clear │
│  • Works with real serial.Serial or FakeSerial   │
├──────────────────────────────────────────────────┤
│  capture.py - CaptureEngine                      │
│  • start/stop/feed_bytes/feed_text/get_progress  │
│  • Format spec decoding, CSV writing, echo       │
│  • No Textual dependency - fully testable        │
├──────────────────────────────────────────────────┤
│  repl.py - ReplEngine                            │
│  • dispatch_full() - full command routing        │
│  • dispatch() - REPL command → plugin handler    │
│  • Script runner with nested /run support        │
│  • fire_lifecycle() - core loaders, then hooks   │
├──────────────────────────────────────────────────┤
│  plugins/ - Plugin System (package)              │
│  • command.py: Command, CmdResult, Transform,    │
│      Directive, DirectiveResult, LifecycleHook   │
│  • context.py: PluginContext + ns/arg/flag/      │
│      dispatch/wait_for_match                     │
│  • capabilities.py: CapabilitySet,               │
│      MissingCapability                           │
│  • handles/{io,serial,fs,ui,internal}.py:        │
│      capability-domain handles attached to ctx   │
│  • loader.py: load_plugins_from_dir, validation  │
│  • output_levels.py: silent/quiet/normal/verbose │
│  • views.py: Column, TableView (CmdResult.table) │
│    RecordView (CmdResult.record)                 │
├──────────────────────────────────────────────────┤
│  protocol/ - Protocol Engine (package)           │
│  • core.py: format-spec language (H, U, I, S,    │
│    F, B, CRC), apply_format                      │
│  • crc.py: crcglot catalog + plugin loading      │
│  • runner.py: .pro test-script execution         │
│  • viz.py: visualizer plugin loader              │
├──────────────────────────────────────────────────┤
│  config.py         - dirs, loading, validation   │
│  defaults.py       - CFG_KEYS schema, templates  │
│  migration.py      - schema migration chain      │
│  scripting.py      - pure functions, no state    │
│  demo.py           - simulated device for --demo │
│  mcp/              - MCP catalog and prompts     │
│  profile/          - v2 profile schema + loader  │
│  usb/              - USB lookup tables           │
└──────────────────────────────────────────────────┘
```

## Import cost: each path loads only what it shows

termapy is one package with several front doors: the TUI, the plain-text
CLI, the MCP server, VT100 passthrough, and the print-and-exit flags
(`--ports`, `--usb`, `--check`, `--version`). A process pays for
every module it imports before it does any work, and imports are
transitive: one top-level `import` in a widely shared module is paid by
every door that reaches it. So each path loads only what it shows (registry
`flag-paths-light`, decision 2026-10-17).

Five techniques, in order of preference:

1. **Import where used.** A library a module needs in one function is
   imported inside that function. `markup.py` imports Rich inside
   `escape_markup`, `markup_to_plain` and `json_markup`; `update_check`
   imports `urllib` inside the background fetch.
2. **Build on first use.** A module-level object built from a library is
   built by a `functools.cache` function on its first call instead, so
   importing the module does not load the library: `port_control._cfgmgr32`
   binds the Windows DLL calls on the first devnode walk, not when `--ports`
   imports the module.
3. **Split the module.** When the library is needed to define classes
   (subclasses of prompt_toolkit's `History` and `Completer`), they move to
   their own module, imported only on the path that uses them.
   `cli_prompt.py` is the CLI's interactive prompt; `cli.py` imports it only
   when it builds a prompt, so `-e` and `--run` one-shots never load
   prompt_toolkit.
4. **Don't touch a lazy attribute eagerly.** crcglot loads a language's
   generator module only when `LANGUAGES[code].generator` is read, so
   termapy reads it in the codegen command, for that one language, never
   in a module-level dict over every language.
5. **Read a constant, not a library.** termapy's version is
   `release.VERSION`, which `release_prep` writes with pyproject's version.
   `importlib.metadata` loads dozens of modules to give the same answer
   (registry `version-one-constant`).

A server mode is a path too. `termapy --serve` (`port_server`, `cli_flags.run_serve`)
needs the opener, pyserial's RFC 2217 server and a socket, and nothing of the
command system, so it reaches listening without `termapy.plugins`,
`termapy.repl`, Textual, Rich or `importlib.metadata`, and reads who started it
for the breadcrumb only once its ports listen. That is why `port_control` imports `STATE_MESSAGES`
and `TextLine` (the whole plugin framework) and `config` imports `shutil`
(three compression libraries) inside the functions that use them.

A port and text is a path too. `termapy COM7 -e AT+VER`
(`cli_flags.run_port_send`, registry `port-text-sends-raw`) needs the
config, the opener and the serial layer, and none of the command system.
It loads no `termapy.plugins`, `termapy.repl`, `termapy.capture`,
`termapy.protocol`, Rich or crcglot. That is why the serial layer imports
no feature package (registry `serial-layer-imports-no-feature`):

- Reading a reply by its silence gap (`read_frame`) and sending a line
  (`send_line`) live in `serial_port`, not in `protocol`.
- `serial_engine` names `CaptureEngine` only for type checking, and the raw
  path gives it no capture.
- The raw path reads its config with `load_config(check=False)`. The check
  parses `echo_fmt` with Rich, and nothing on this path shows what it finds.

The usual trap is a package `__init__`. Importing
`termapy.plugins.capabilities` runs `termapy/plugins/__init__.py` first,
which imports the whole plugin API, so a top-level import of it in
`port_control` would bring Rich to `--ports` (`port_control` → `plugins` →
`markup` → Rich) though no flag code names Rich.

The other trap is a plugin's module body. The loader runs every
built-in's body at every start of every frontend, so a library a handler
needs is imported in the handler, not at the top of the plugin: the
ZMODEM engine (yesterwind-xyzmodem, which brings asyncio with it), the
vendored XMODEM and YMODEM, the host's facts for `/log.fingerprint`, the
port list for `/board`. Otherwise a one-shot that prints one line pays for
asyncio and a transfer engine it never runs. What each rule saves, path by
path, is measured in its decision entry.

**Enforced by `tests/test_cli.py::TestPathsStayLight`**: each path runs in
a subprocess and the test reads `sys.modules` afterwards, so a transitive
import is caught as surely as a direct one. The static complement is
`ui-layer-textual`, which pins the modules allowed to import Textual. Two
known exceptions: `--info` loads Rich, because it flattens the shared
`/port.chip` page to plain text with Rich's parser; and `--check` loads
Rich, because `echo_fmt` is Rich markup and only Rich's parser can say
whether it draws. To find a new cost, run
`python -X importtime -c "import termapy.app" 2> importtime.txt` and sort
by the cumulative column; the indentation shows which module pulled each
one in.

## CLI mode (`cli.py`)

`termapy --cli` runs a plain-text terminal without Textual. It shares the same `ReplEngine`, `SerialEngine`, `PluginContext`, and all built-in plugins. The difference is how the frontend wires `PluginContext` callbacks:

| Callback             | TUI (app.py)                 | CLI (cli.py)                  |
| -------------------- | ---------------------------- | ----------------------------- |
| `ctx.io._write()`    | `RichLog.write(Text(...))`   | `Rich Console.print()`        |
| `ctx.ui.confirm()`   | Modal dialog + `event.wait()`| `input()` prompt              |
| `ctx.fs.open_file()` | `open_with_system()`         | `open_with_system()`          |
| `delay_progress`     | bottom bar / script overlay  | bar at the prompt only        |

CLI-specific features: prompt_toolkit Tab completion, auto-suggest and a help toolbar (`/term.completion` turns them on and off), and the command history the TUI shares (`cli_prompt.py`, imported only when an interactive prompt is built, so `-e` and `--run` one-shots never load prompt_toolkit). CLI limitations: no `/grep` (no scrollback buffer); `/edit.cfg` opens the system editor instead of the built-in modal editor.

## MCP mode (`mcp/server.py`)

`termapy --mcp` runs a third frontend (`MCPHost`): an MCP stdio server that exposes the same `ReplEngine`, `PluginContext`, and built-in plugins to an LLM client rather than to a human. Like CLI mode it has no Textual, so the `ctx.ui.*` handle raises `MissingCapability`; everything else (serial I/O, plugins, scripting) is the same engine the TUI uses. This is why MCP is a first-class audience for the project, not a bolt-on: an LLM drives the device through the identical command pipeline a support engineer types into.

A client discovers what a device can do from a JSON **catalog** (`mcp/catalog.py`) — the command list plus device-state resources — and invokes commands through a single `run_command` tool that dispatches them down the normal pipeline. When a v2 device **profile** is loaded (`profile/`), requests and responses are *shaped* by the profile (typed arguments in, structured fields out) instead of returned as raw text.

A server serves one project's config folder. It starts on the config named at launch, else the only config, else the first `mcp_*` config whose port opens (`config_resolve.choose_mcp_configs`), and an agent loads any other config in that folder by bare name with `/cfg.load` (registry `mcp-finds-its-config`). Each frontend's session log is its own (`session_log_path()`): the server's is `<cfg>.mcp.log`, beside the TUI's `<cfg>.log`, and the CLI keeps none. `/log.dump` over MCP prints the server's, and `/log.list` lists both from any frontend. For the catalog schema, profile shaping, and the destructive-action approval gate (`run_command`'s `confirm`), see `mcp/catalog.py`, `mcp/server.py`, and `help/authoring-profiles.md`.

## VT100 mode (`vt100.py`)

`termapy --vt100` is the one mode that does **not** go through `ReplEngine` / `PluginContext`. It is a raw passthrough for devices that emit terminal control beyond plain lines (cursor addressing, full-screen menus, `vi`/`top`, bootloader UIs): the surface is *already* a terminal, so termapy hands it the byte stream and lets it emulate rather than running an emulator of its own. It is Textual-free by design: dropping the TUI avoids stacking a third key-interception layer (VS Code → Textual → widget), which is why interactive VT100 is *not* built inside the TUI.

The port is still the engine's, as in every frontend (registry `vt100-on-engine`). `run_vt100_mode` resolves the config (mirroring the CLI resolver) and opens the port through a `PassthroughSession` on `SerialEngine`: the engine's reader hands each raw chunk to the console through an RX observer, and its line path writes the session log, the TUI's `<cfg>.log` (received lines only, ANSI stripped; a key is not a line, so nothing typed is logged). The vendored pyserial `Miniterm` (`vendor/serial/tools/miniterm.py`) supplies the console and the key pump: raw single-key input, VT processing on Windows 10+, and the writer thread that sends each key through `SerialPort.write`; its own reader never starts.

miniterm stays a hidden implementation detail. `run_vt100_mode` replaces its banner with a termapy line and disables its Ctrl-T settings menu (the menu key is set to an inert value, so Ctrl-T passes through to the device), so the passthrough reads as a termapy view rather than "you dropped into pyserial." It also saves and restores `sys.stdout`/`sys.stderr` around the session, because miniterm's Windows console swaps them and never restores them, and the next mode needs them back.

`vt100` is a peer mode of `cli` and `tui`, selected by the `--vt100` flag or `"default_ui": "vt100"` and run by `entry.py`'s mode loop. From the TUI it is a reversible toggle, `/app.vt100` for the current device and `/demo.vt100` for the demo, the way `/app.cli` and `/app.tui` switch: `app._switch_to_vt100()` sets `switch_to="vt100"` and exits, and the mode loop tells `run_vt100_mode` the mode it came from, so Ctrl-] returns to the TUI when it was entered from there and quits when it was launched by the flag. Driving such a device from an LLM is a separate concern (a headless emulator over MCP), deliberately not this passthrough.

To show the mode doing something a terminal-aware frontend uniquely can, `--vt100 --demo` resolves (in-memory, no disk write) to the reserved `DEMO_VT100` port, backed by `demo_vt100.py`'s `FakeSerialVT100`. It subclasses `FakeSerial` for the serial duck-type surface and overrides only the I/O: `write` decodes keystrokes (arrows/`jk`/Enter/`q`) into navigation, and `in_waiting` ticks a live redraw. Frames are absolutely positioned (`ESC[row;colH`) so they carry no `\r`/`\n` and survive the RX EOL transform.

## Key data flows

### Serial read (background thread)

```text
SerialEngine.read_loop() [background thread]
  → serial.read() → rx_queue (bounded; oldest chunk dropped when full)
  → CaptureEngine.time_is_up()? → on_capture_done (asked on every pass, data or not)
  → SerialReader.process(data) → ReaderResult
    → binary capture active? → CaptureEngine.feed_bytes() → skip display
    → serial_claimed? → suppress display (the claimant reads rx_queue)
    → hex view on? → cut the raw chunk into hex rows (before decoding)
    → incremental decode → split per eol_rx → batch lines
  → callbacks (NONE may block on another thread):
               on_lines        → _rx_enqueue("lines")   ┐
               on_hex          → _rx_enqueue("hex")     │ (hex view: rows + lines)
               on_clear        → _rx_enqueue("clear")   │ ordered buffer +
               on_capture_done → _rx_enqueue("capdone") │ ONE post_message
               on_error        → _rx_enqueue("error")   │
               on_disconnect   → _rx_enqueue("disconnect")┘
                 → SerialRx → _on_serial_rx [main] → _write_batch
                   → RichLog (renders the newest max_lines) + session log
                   → _feed_rx_consumers → expect watcher + text capture
```

Every received line reaches the session log, the expect watcher and text
capture, in order, in every frontend (registry `rx-every-line-delivered`).
Only the TUI's render is capped, at what the pane keeps. The CLI and MCP
`on_lines` run on the reader thread and call the same
`TerminalHost._feed_rx_consumers` beside their own display and log.

The hex view (`/term.hex`) is display only. The reader asks the host's
`hex_view` once per chunk and, while it is on, calls `on_hex(rows, lines)`
instead of `on_lines`: every frontend shows the rows, built from the raw
bytes, and hands the decoded lines to the same consumers (registry
`hex-view-wire-bytes`). Deciding per chunk in the reader means a toggle can
neither show a chunk twice nor skip one.

### Command dispatch (user input or script)

```text
on_input_submitted() → _dispatch_on_thread_interactive()   (worker thread)
  → _dispatch_single() → repl.dispatch_full()
    → /term.raw <text>? → the /term.raw handler, text exactly as typed (no line ending)
    → run_directives() → rewrite/warn/error
    → starts with prefix? → apply transforms → repl.dispatch()
      → lookup dotted name → call handler(ctx, args)
    → else → apply serial transforms → repl.dispatch("term.send <text>")
```

Every byte a command sends leaves through `TerminalHost._serial_write`, the
one TX path in every frontend: a failed write raises to the command, which
reports it, and the TX observers and the session log hear only bytes that
went out (registry `tx-only-what-went-out`).

### Binary capture flow

```text
/cap.struct → CaptureEngine.start(path, mode, target, columns, ...)
  → SerialReader feeds bytes via CaptureEngine.feed_bytes()
  → on each record: apply format spec → write CSV row
  → target reached, or the timeout ran out: on_capture_done
    → TerminalHost._capture_done() → CaptureEngine.stop() → CaptureResult
  cmd= sends device trigger after capture starts + drain
```

A capture's time limit, `/cap.text`'s included, is the reader's to watch, so it
holds on a quiet device and in every frontend (registry `capture-ends-on-time`).
Closing the port ends a running capture (registry `capture-ends-with-the-port`).

### Script execution

```text
/run script.run → _run_started_script [the worker /run was dispatched on]
  → post ScriptStarted → mount overlay
  → repl.run_script() processes lines:
    → /run nested.run → inline recursive call (up to 5 deep)
    → every other line, /delay /expect /confirm included
      → on-connect commands a connect in the script handed over
      → dispatch callback → _dispatch_single
  → post ScriptProgress → update overlay label
  → post ScriptFinished → teardown overlay
  → /run answers with the count of failed lines
  Input disabled during execution, Escape or Stop button aborts;
  a clicked link waits its turn (_wait_turn)
```

## Config and filesystem

```text
termapy_cfg/
├── plugin/               # user plugins (all configs)
├── dev/                  # device files loaded by every config
├── lib/                  # shared device library: vendor/type/family tree, NOTHING loads
├── log/                  # diagnostic log, <stamp>-<pid>.log per process (diag_log)
└── <name>/
    ├── <name>.cfg        # JSON config file
    ├── <name>.log        # session log (the TUI's)
    ├── <name>.mcp.log    # session log (the MCP server's), the same format (session_log)
    ├── <name>.md         # info report (from /cfg.info)
    ├── <name>.history    # command history
    ├── <name>.profile.json # device profile (/profile.load)
    ├── plugin/           # per-config plugins
    ├── ss/               # screenshots (SVG + TXT)
    ├── run/              # .run script files
    ├── proto/            # .pro protocol test scripts
    ├── viz/              # per-config packet visualizers (/proto.viz)
    ├── cap/              # data capture output files
    ├── prof/             # /run.profile timing CSVs
    ├── sym/              # symbol tables (/sym.import; /sym.list and the folder family)
    ├── dev/              # device files: the board's registers (*.device.json, or a ref)
    ├── lib/              # this config's part library (/dev.lib); checked in, the folder travels
    └── firmware/         # device code for this config's board (/firmware.copy, /board.firmware; /firmware.list)
```

That tree is the maximum, not the default. `prepare_cfg_folder()`, run when a config is loaded (`load_config`) or created, makes the config folder and its `.gitignore`, renames old folder names (`captures/` → `cap/`, `scripts/` → `run/`, `plugins/` → `plugin/`) and moves stem-named sidecars into their folder (`folders.SIDECARS`): the layout migrations. `cfg_data_dir()` is its read half: it returns the folder and writes nothing, as do `cfg_dir()` and `app_dirs`, so a listing, a viewer or an MCP query may ask about any config without changing it (registry `reads-never-write`).

The data folders follow one rule: **a data folder exists while something is in it.** `folders.ensure_folder` creates one at the write (or when a `.explore` command opens it for the user to drop a file in) and never at a read, where a missing folder lists as empty; `folders.prune_empty_folders` removes empty ones from `ReplEngine.fire_lifecycle` at every config load and at app stop; nothing else creates or removes one (`tests/test_architecture.py` fails a raw `mkdir` on a data folder). The global `termapy_cfg/plugin/` follows the same rule, and `--demo` ships only the five folders it populates (`run/ proto/ plugin/ sym/ dev/`). So a plain config is its `.cfg`, log, history, report and `.gitignore`, and `/cfg.info` lists only the folders that exist. The `.cfg` itself is written only by `config.write_config_file`, in `CFG_KEYS`' order, so every file reads group by group whichever path wrote it (registry `cfg-written-in-order`).

## Config migration

Every config carries its schema version as `termapy_cfg_ver` (`migration.VERSION_KEY`). On load, `migrate_config()` (`migration.py`) runs the chain in `MIGRATIONS` from the file's version up to `CURRENT_CONFIG_VERSION` — one small function per step:

```text
termapy_cfg_ver: N  ──migrators──▶  CURRENT_CONFIG_VERSION
   vN→vN+1, vN+1→vN+2, ...     (each step is one function in MIGRATIONS)
```

A migrator does whatever a schema change needs: rename a key, nest keys under a sub-dict (`port` → `serial.port`), rewrite a renamed command verb in the `*_on_connect_cmd` fields (`/color` → `/term.color`, `/ver` → `/app.ver`), move what a field held into a file (v30: a multi-command on-connect field becomes `run/<field>.run` and the field `/run <field>`), or retire a key. One supporting table backs it: `DEPRECATED_CFG` (the reason each removed key went away, surfaced as a warning).

The payoff — and the reason this is a core concept, not plumbing — is that schema and command changes ship freely: an old config opens, upgrades itself with a chatty per-step summary, and the user never hand-edits JSON. A config written by a *newer* termapy is detected and gets one clear upgrade hint instead of a wall of "unknown key" warnings.

## Threading model

```text
┌─────────────────────┐
│ Main thread         │  Textual event loop - all UI updates,
│ (async)             │  modals, button handlers, Message handlers
│                     │  (ScriptStarted, etc.).  Dispatches NOTHING:
│                     │  a typed line, a button or a palette entry
│                     │  only launches a worker.
├─────────────────────┤
│ reader thread       │  Long-lived; OWNED BY SerialEngine
│ engine.start_reader │  (start_reader / stop_reader), so teardown
│                     │  can Thread.join() it.  Callbacks hand off
│                     │  via _rx_enqueue and NEVER block on main.
├─────────────────────┤
│ termapy-stop-watch  │  Long-lived, one per process, OWNED BY
│ breadcrumbs         │  breadcrumbs.  Looks every 100 ms for a
│                     │  request to leave; the TUI's answer reaches
│                     │  main through _on_main (stop-asks-first).
├─────────────────────┤
│ _dispatch_on_thread │  One short-lived worker per typed line,
│ (+ _interactive),   │  button or palette entry; runs
│ _dispatch_sequence_ │  repl.dispatch_full INLINE on that thread,
│   on_thread         │  serialized by _acquire_dispatch_guard.
│ @work(thread=True)  │
├─────────────────────┤
│ (a script)          │  Runs on the worker that dispatched /run,
│                     │  which holds the dispatch guard to the end;
│                     │  every line is dispatched on it.  Nested
│                     │  /run and /run.profile are run inline by
│                     │  the script runner -- they need the
│                     │  ScriptCtx, not a particular thread.
├─────────────────────┤
│ _run_reconnect()    │  Short-lived, retries the connection
│ _run_on_connect()   │  Short-lived, the on-connect commands
│ _paste_on_thread()  │  Short-lived, a multi-line paste, line by line
│ _check_for_updates  │  Short-lived, version check
│ proto_debug:        │
│  _run_tests()       │  Short-lived, the debug screen's Run
│  _run_cmds()        │  Short-lived, setup/teardown commands
└─────────────────────┘
```

`termapy --serve` is a process of its own, not a frontend, and has no main
loop of its own: its main thread waits for Ctrl+C or a stop request, each
served port has an accept thread (`termapy-serve-<port>`), and each client two
pumps (`termapy-serve-in-<port>`, network to port; `termapy-serve-out-<port>`,
port to network). They are `port_server`'s, not `SerialEngine`'s, and
`Bridge.stop` joins every one; a pump that leaves by any path closes its
client (registry `serve-pumps-joined`).

Only the reader and the stop watch are long-lived. Dispatch and scripts are each serialized: one
`dispatch_full` at a time (nested dispatch on the same thread is allowed) and
one outermost script; the reconnect and update-check workers run independently
of both.

That is enforced in two places, not assumed. `ReplEngine.start_script` holds
the thread id of the run in progress (`_script_owner`), so a nested `/run`
(same thread, inline via `_script_run`) is allowed while a second launch from
any other thread -- the picker, a button, another frontend -- is refused; the
rule lives in the engine because the CLI and MCP need it as much as the TUI
does, and `run_script` re-stamps the owner because the TUI launches on a
dispatch worker and then runs on a `@work` thread. `app._acquire_dispatch_guard`
serializes individual dispatches: non-blocking on the main thread, where
waiting for a guard a worker holds would deadlock against that worker's own
`call_from_thread`, and a bounded wait (`_DISPATCH_WAIT_S`) off it, so a
colliding line is delayed rather than dropped -- on a serial tool a refused
dispatch is a command that never reached the device, not a delayed one. After
the wait expires it still fails with "Busy" rather than queueing. The guard is
an `RLock`, so nested `ctx.dispatch` on the same thread is allowed.

Two different hand-off mechanisms, and the difference is load-bearing. Output
helpers called from a worker (`_status`,
`_write_output_markup`, `_on_main`, and the connection hooks `_on_connected`,
`_on_connect_failed`, `_on_disconnected` that `/port.connect` reaches) compare
`self._main_thread_id` and marshal via `call_from_thread`, which **blocks** the
caller until the event loop services it. The serial reader may not use it: blocking there deadlocks teardown
(`disconnect()` joins the reader from the very thread it would wait for) and
stalls the reader long enough for the driver to drop bytes
(`config.SERIAL_RX_BUFFER_BYTES` is how little room there is). RX and script
lifecycle therefore use `post_message`, which is fire-and-forget:
`app._rx_enqueue` appends to an ordered buffer and posts at most one wake-up.
Disconnect joins the reader for real; `READER_JOIN_TIMEOUT_S` is a safety net,
not a contract.

What every thread reads is never edited in place. The engine's registrations
(commands, transforms, directives, lifecycle hooks, folder-loaded converters)
are one frozen `plugins.registry.Registry`: a change is built as a draft by
the one thread making it, under the engine's lock, and published with a
single assignment, and its entries (`PluginInfo`) are frozen. A `/cfg.load`
rebuilds it on a worker while the main thread reads it for completion, the
commands popup and link hovers, and readers take no lock: each sees the registry
before the switch or after it. A plugin context outlives a switch, so it holds
live read-only views (`ctx.internal.plugins`, `.directives`, `.converters`)
that read the registry of the moment (registry `registry-published-whole`).

Cancellation is per run, never shared. The reader stops on the engine's
`stop_event`; each auto-reconnect run gets a fresh token from
`_auto_reconnect`, because every connect attempt stops the reader first: on
a shared event it would end the reconnect loop too, and a connect that then
failed would leave nothing retrying (registry
`reconnect-survives-connect-attempts`). A run opens the port once, through
the same path as `SerialEngine.connect`, and the TUI finishes the connection
it hands back, so a reconnect opens the port once, with no separate probe
open to put an extra DTR edge on the line (registry `reconnect-opens-once`).

## Diagnostic log and exceptions

When something goes wrong, the user sees one line and the diagnostic log keeps the rest
(`diag_log`, decision 2026-11-05). The session log is the transcript, what was typed and
what the device sent; the diagnostic log is termapy's record of itself: the process
starting (pid, Python, platform, command line), each frontend and every switch between
them, config loads and each file a load brings in (the load report's rows: folder plugins
with their commands, symbol tables, device files, MCP's profile), each on-connect command
with its config key (`config.on_connect_commands`, which every frontend calls before
running them), ports opening and closing, the reader stopping, script and proto runs, and
every exception a broad catch stops, with its traceback.

```text
handler raises KeyError('port')
  -> dispatch's catch: diag_log.exception("command raised: thing ...")  -> traceback in log/
  -> CmdResult.fail("Plugin error (thing): KeyError: 'port' (traceback in <path>)")
```

- **Where:** `log/<stamp>-<pid>.log` in the config root when it exists, else in the app
  state folder; `TERMAPY_DIAG_DIR` overrides. A log never creates a config root
  (registry `diag-log-folder`).
- **One file per process** (registry `diag-log-per-process`): a TUI and MCP servers on one
  project would otherwise share a file, which Windows' seek-then-write append and its
  refusal to rename an open file make unsafe. `start` prunes to the newest 100
  (`KEEP_FILES`; every one-shot and MCP start is a run), never a running process's file.
  A file stops at 1 MB (`MAX_BYTES`), so the folder's worst case is 100 MB; a normal run's
  file is a few KB.
- **Opened once**, by `TerminalHost._fire_app_start` in every frontend and by the
  headless proto run; never by a print-and-exit flag. `logging` itself loads at the first
  record, so those flags never import it.
- **Read with `/log.diag`** (`.show`, `.dump`, `.list`), in every frontend, the CLI
  included: unlike the session log, every run has one.
- **The rule** (registry `broad-catch-logged`): a broad `except` records its exception or
  re-raises, and its user-facing line ends with `diag_log.traceback_note()`. A failure
  that can repeat per chunk (an RX observer) records once.
- **Not on the root logger:** the handler sits on `termapy` and the vendored libraries'
  loggers (`pySerial`, `xmodem`, `ModemSocket`, their warnings only), so a host's logging
  setup, the MCP SDK's `basicConfig`, is untouched.

## Built-in plugins

Every built-in command is one file in `builtins/commands/`, listed with its
`/command` and purpose in the [Module structure](#module-structure) tree
above — that tree is the single source of truth, so there's no second list
to drift out of sync. They are ordinary plugins: the same `Command` +
`PluginContext` API a user plugin uses (see [Hooks](#hooks) for the
host-registered exceptions).

## Suppressions

14 lint/type/coverage pragmas in `src/termapy` (excluding vendor). Every one carries a specific rule code and a reason; `release_prep` hard-fails any newly-added suppression that lacks either. Run `python scripts/suppression_audit.py` for the current list, or `--since <tag>` to gate a diff.

## Test coverage

Extensively tested (run `uv run pytest`; the README's Test coverage section
carries the current count).  Every test module and what it covers, from its docstring:

<!-- test-table:start (generated by scripts/sync_architecture.py from the test module docstrings -- do not edit by hand) -->

| File                                | Covers                                                                                                                                                     |
| ----------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| test_action_tooltips.py             | An action button's tooltip says what a click runs, from its command's declarations (registry `button-tooltip-from-declarations`)                           |
| test_alias_chip_coverage.py         | Cross-module contract: every chip family has a matching mfg alias                                                                                          |
| test_app_config.py                  | Tests for app.py config utilities, custom buttons, and script editor                                                                                       |
| test_app_dirs.py                    | Tests for app_dirs.app_state_dir and app_config_dir                                                                                                        |
| test_app_pilot.py                   | Pilot-driven tests for the real SerialTerminal app                                                                                                         |
| test_app_pilot_prefix.py            | The TUI's own buttons, menus and palette actions under a non-default REPL prefix                                                                           |
| test_app_pilot_targets.py           | app.py state transitions the August Pilot pass listed as next                                                                                              |
| test_app_pilot_views.py             | The capture overlay, the delay bar, and the read-only info views, driven in the real app                                                                   |
| test_app_plugin.py                  | Tests for the /app builtin plugin                                                                                                                          |
| test_architecture.py                | Structural rules checked against the source tree itself                                                                                                    |
| test_architecture_sync.py           | Guard ARCHITECTURE.md's generated module tree, test table and marker table against hand edits and drift                                                    |
| test_assert.py                      | Tests for /assert, /assert.soft, /assert.results and /assert.reset                                                                                         |
| test_bare_forms.py                  | A bare call's behavior is a declaration the dispatcher honors                                                                                              |
| test_board_profile_load.py          | A board's own profile, loaded with `/profile.load cmd=profile` from termapy's board monitor over a real port                                               |
| test_boards.py                      | Dev-board starter projects: the `/board` table, finding a board, its config, its firmware                                                                  |
| test_bom_files.py                   | A file a person writes, saved with a UTF-8 byte-order mark, reads as if it had none                                                                        |
| test_breadcrumbs.py                 | breadcrumbs: the file each running termapy leaves, how --alive lists them, and how --stop picks and stops them                                             |
| test_builtins.py                    | Tests for built-in REPL commands dispatched through ReplEngine                                                                                             |
| test_cap_out.py                     | /cap.out and the > / >> redirect: a termapy command's output to a file in cap/, and who owns its flags                                                     |
| test_cap_poll.py                    | `/cap.poll`: the scheduled polling loop, its files, its validation, and its stop                                                                           |
| test_capture.py                     | Tests for CaptureEngine - file capture state machine                                                                                                       |
| test_capture_claim.py               | A capture owns its serial claim from start to stop, inside a script or not                                                                                 |
| test_cfg_declared.py                | A command declares the config keys it uses, with how, and every surface derives from it (registry cfg-declared)                                            |
| test_cfg_icon.py                    | Tests for /cfg.icon -- per-cfg desktop launcher creation                                                                                                   |
| test_cfg_identity.py                | A file is read as a config only if it is one, and anything else is left as it was                                                                          |
| test_cfg_info_report.py             | The /cfg.info project report: its tails, and the exit hook that rewrites it                                                                                |
| test_cfg_load.py                    | End-to-end tests for /cfg.load                                                                                                                             |
| test_cfg_load_answer.py             | /cfg.load's answer says whether the config's port opened and why not, and an MCP client hears of a missing profile                                         |
| test_cfg_schema.py                  | The config schema is one table, and one validator answers for the file, the editor and /cfg (registry cfg-schema-one-table)                                |
| test_checkbox.py                    | Behavioral tests for StrongCheckbox -- the glyph flips with the value                                                                                      |
| test_cli.py                         | Unit tests for CLITerminal - hooks, helpers, output, and dispatch                                                                                          |
| test_cli_exec.py                    | End-to-end tests for `--exec` / `-e` one-shot CLI mode                                                                                                     |
| test_cli_gold.py                    | CLI gold-standard tests - run .run scripts and compare stdout to expected output                                                                           |
| test_cli_improvements.py            | The print-and-exit port flags: --ports JSON, the VID/PID/mfg/SN filters, and the driver column                                                             |
| test_cli_modes.py                   | cli_modes: the table of command-line modes, each taking only its options, and how a command line is read against it                                        |
| test_cli_prefix.py                  | End-to-end test: the REPL command prefix is actually configurable                                                                                          |
| test_cli_zero_config.py             | End-to-end tests for zero-config CLI mode                                                                                                                  |
| test_commands_doc_sync.py           | Freshness guard: every command listed in help/commands.md must exist                                                                                       |
| test_config_create.py               | Tests for creating a config: `config.new_config`, `config.create_config` and `--new`                                                                       |
| test_config_load_state.py           | A config load ends with what a fresh start on that config has, whatever ran before                                                                         |
| test_config_reference_sync.py       | Guard the config field-reference table against drift                                                                                                       |
| test_config_rename.py               | Tests for `config.rename_config`, `folder_ops.rename_file`, `config.delete_config`, `config.write_config_file` and `folders.validate_file_stem`            |
| test_crc_builtins.py                | Tests for built-in CRC checksum modules (sum8, sum16)                                                                                                      |
| test_crcglot_abi.py                 | Does crcglot's compiled extension run on THIS interpreter?                                                                                                 |
| test_credits_data.py                | The dependency registry must agree with pyproject.toml, the vendored tree, and the surfaces that render it                                                 |
| test_credits_sync.py                | Guard the markdown -> credits.py sync                                                                                                                      |
| test_ctrl_keys.py                   | Tests for control characters reaching the device: /term.ctrl, and the TUI's Ctrl+C and Ctrl+D                                                              |
| test_cycle_peek.py                  | A setting that cycles declares the value its cycle sets, and the two agree (registry `cycle-peek-declared`)                                                |
| test_defaults.py                    | Tests for defaults.py - validation constants, preview helpers                                                                                              |
| test_defaults_untouched.py          | `DEFAULT_CFG` refuses a write at every depth, and `default_cfg` is the copy to change                                                                      |
| test_demo.py                        | Tests for FakeSerial demo device - ASCII, GPS/NMEA, Modbus RTU, and config setup                                                                           |
| test_demo_memory.py                 | The demo device's native memory: `MEM.R` / `MEM.W` / `MEM.INFO`                                                                                            |
| test_demo_ndjson.py                 | Tests for the DEMO_JSON NDJSON simulator                                                                                                                   |
| test_demo_packet.py                 | Tests for the demo's AT+PKT sample packets and the readings that change                                                                                    |
| test_demo_probe.py                  | The demo probe plugin's /probe: one survey of the device, answered as a record, on the per-config plugin path --demo uses                                  |
| test_demo_profiles.py               | Tests for the bundled DEMO profiles                                                                                                                        |
| test_demo_scripts.py                | Every shipped demo script runs clean on the CLI against the demo device (registry `demo-scripts-run-clean`)                                                |
| test_demo_symbols.py                | Tests for the bundled demo symbol table (mirrors `test_demo_profiles.py`)                                                                                  |
| test_demo_traffic.py                | The demo traffic plugin's /traffic.count, .hexdump and .snoop, on the per-config plugin path --demo uses                                                   |
| test_demo_vt100.py                  | Tests for the DEMO_VT100 interactive demo device                                                                                                           |
| test_detect_gui_apps.py             | Tests for `termapy.plugins.detect_gui_apps`                                                                                                                |
| test_devices.py                     | Unit tests for device files: the format, instances, layering and merge                                                                                     |
| test_devices_svd.py                 | The CMSIS-SVD converter, against a trimmed fixture that has every shape                                                                                    |
| test_diag_log.py                    | Tests for termapy.diag_log: where the diagnostic log goes, what a session writes there, and what a broad catch records                                     |
| test_dialogs.py                     | Behavioral tests for the modal dialogs' result contracts                                                                                                   |
| test_dialogs_config_editor.py       | The ConfigEditor dialog: what it shows, how it validates, what it dismisses with                                                                           |
| test_dialogs_quick_setup.py         | The QuickSetup dialog: name, baud entry, and the tuple it dismisses with                                                                                   |
| test_dialogs_small.py               | The seven small dialogs: what each shows and what it dismisses with                                                                                        |
| test_did_you_mean.py                | Every name typed from memory answers a typo with the names it most likely meant                                                                            |
| test_doc_shots.py                   | The documentation screenshots show the app that ships, not an older one                                                                                    |
| test_durations.py                   | A time always says its unit: in the key's name beside a number, or in the text (decision 2026-12-20)                                                       |
| test_engine.py                      | Tests for ReplEngine internals: start_script, run_script, properties                                                                                       |
| test_env_var.py                     | Tests for the env_var built-in transform and commands                                                                                                      |
| test_env_var_gates.py               | Tests for the env-var security gates                                                                                                                       |
| test_environments.py                | The capability table's rows: what each frontend publishes, and WEB as the TUI served in a browser                                                          |
| test_examples_load.py               | Guard: every plugin under examples/plugins/ must load cleanly                                                                                              |
| test_expect.py                      | Tests for the /expect and /expect.regex commands                                                                                                           |
| test_family_intro.py                | A family of commands says what it is for (registry family-has-intro)                                                                                       |
| test_file_completion.py             | File-argument completion: the `Command.files` declaration and the engine's reader                                                                          |
| test_find.py                        | Tests for /find -- interactive scrollback match navigation                                                                                                 |
| test_firmware.py                    | The `/firmware` command and the tables behind it: every shipped target is listed, copyable and printable                                                   |
| test_firmware_json.py               | The drop-in JSON wrapper, `termapy/firmware/c/termapy_json.c`, on the host                                                                                 |
| test_firmware_mem.py                | The drop-in MEM handler, `termapy/firmware/c/termapy_mem.c`, run on the host                                                                               |
| test_firmware_monitor.py            | The C command monitor, `termapy/firmware/c/termapy_monitor.c`, on the host                                                                                 |
| test_folder_families.py             | Every data folder has the one command family, from its FolderSpec row: sym, dev, dev.lib, proto.viz and firmware join the rest                             |
| test_folder_links.py                | What a click on a file does, declared once per folder, and read alike by every .list table and /cfg.info's tree                                            |
| test_folder_listing.py              | Which files a folder holds has one answer, `folders.list_entries`, and every surface that lists, counts or picks the newest agrees with it                 |
| test_folder_ops_delete.py           | The shared `.delete` folder handler (`/cap.delete`, `/run.delete`, ...)                                                                                    |
| test_folder_ops_dump.py             | Containment tests for the shared `.dump` folder handler                                                                                                    |
| test_folder_ops_listing.py          | Tests for the shared listing producers in `folder_ops`                                                                                                     |
| test_folder_ops_stamped.py          | folder_ops.stamped_path: a timestamped file name never lands on one that exists                                                                            |
| test_folders.py                     | Tests for termapy.folders -- folder/file constants                                                                                                         |
| test_format_tables_sync.py          | Guard the format-spec type tables against hand edits and decoder drift                                                                                     |
| test_free_threading.py              | termapy runs free-threaded: nothing it imports may turn the GIL back on                                                                                    |
| test_frontends_agree.py             | What every frontend does alike, where until 2026-12-12 only the TUI did it                                                                                 |
| test_fs_sandbox.py                  | MCP filesystem/network sandbox: the fs chokepoint and its command gates                                                                                    |
| test_handler_returns.py             | A handler that returns anything but a CmdResult fails the dispatch                                                                                         |
| test_handles.py                     | Tests for the namespaced PluginContext handles                                                                                                             |
| test_help_capabilities.py           | A capability explains itself: /help capability lists them, /help <name> opens one, a REQUIRED CAPABILITIES row links there                                 |
| test_help_cli.py                    | /help.cli: the command line's own help, rendered by the parser in a session, and a twin command's page naming its flag                                     |
| test_help_dynamic.py                | Tests for `help_dynamic` helpers                                                                                                                           |
| test_help_groups.py                 | The grouped /help landscape: what a first session sees, and how a group is reached                                                                         |
| test_help_idioms.py                 | The words commands share explain themselves (registry idioms-one-table)                                                                                    |
| test_help_images.py                 | Verify help content: image references exist and tagged config examples stay current                                                                        |
| test_help_links.py                  | links-are-data for /help: names link to pages, a page tries its command, and nothing else changes                                                          |
| test_help_page.py                   | A help page shows what is about this command (registry help-page-specific)                                                                                 |
| test_help_pages.py                  | The help pages read as text, for an agent or a terminal with no browser (registry help-pages-readable)                                                     |
| test_help_server.py                 | The help server is a process of its own: it serves the HTML help, outlives the termapy that started it, and stops when asked or idle                       |
| test_help_state.py                  | A command declares that its bare form reports state, and /help shows the answer (registry state-read-immutable)                                            |
| test_help_tooltip.py                | Tests for the Help-button tooltip renderable                                                                                                               |
| test_hex_vocabulary.py              | Hex has one vocabulary: one reader for input, in any case; one case for output                                                                             |
| test_highlighting.py                | The editors' highlight map comes from Pygments (`termapy.highlighting`), not a tree-sitter query                                                           |
| test_history_nav.py                 | Unit tests for history_nav: the Up/Down cursor and the one reader and writer of a history file                                                             |
| test_hw_board.py                    | Real transfers and commands against an attached MicroPython board, after making sure it runs the shipped device code (registry `hw-board-never-on-github`) |
| test_hw_board_arduino.py            | The Arduino boards' own commands against the attached boards, after making sure they run the shipped firmware                                              |
| test_hw_loopback.py                 | hw_loopback: tests that run only on the hardware loopback, the TX-RX-jumpered adapter                                                                      |
| test_hw_loopback_gate.py            | The hw_loopback gate: a demanded run fails loud, and nothing runs on GitHub Actions                                                                        |
| test_hygiene.py                     | The three tool gates as tests: ruff finds nothing, ruff format would change nothing, ty finds nothing                                                      |
| test_install_info.py                | Tests for `termapy.install_info.upgrade_command`                                                                                                           |
| test_json_answers.py                | A JSON answer is JSON, and says null for what it does not know                                                                                             |
| test_lazy_folders.py                | The data-folder rule, driven end to end from a config with NO data folders                                                                                 |
| test_load_report.py                 | Tests for termapy.load_report: the record shape, the table and the session report                                                                          |
| test_local_fonts.py                 | What termapy hands a browser brings its own fonts, and a screenshot shows what the terminal showed                                                         |
| test_log_fingerprint.py             | `/log.fingerprint`: the session provenance report and each of its sections                                                                                 |
| test_markup_escape.py               | Text reaches the terminal as typed, through every markup path                                                                                              |
| test_matching.py                    | `termapy.matching`: the one name-pattern reader every name filter shares                                                                                   |
| test_maturity.py                    | Each command says how settled it is, and every surface reads that one value                                                                                |
| test_mcp_boundary.py                | What an MCP client can never do to the host: no shell, no rename or delete, no code written                                                                |
| test_mcp_cfg_load.py                | Tests for /cfg.load via MCP frontend                                                                                                                       |
| test_mcp_config_discovery.py        | How an MCP server finds its project's config folder and its config at launch                                                                               |
| test_mcp_entry.py                   | Tests for the --mcp / --mcp-verbose entry-point wiring                                                                                                     |
| test_mcp_lifecycle.py               | Tests for MCP lifecycle: profile-load rejection, on-connect fetch, banner watcher                                                                          |
| test_mcp_plugin.py                  | Tests for the /mcp.* REPL plugin                                                                                                                           |
| test_mcp_profile_executor.py        | Tests for the profile-aware MCP request/response executor                                                                                                  |
| test_mcp_prompts.py                 | Tests for the MCP prompts surface                                                                                                                          |
| test_mcp_safety.py                  | `Command.safety`: termapy commands carry the profile's safety tiers                                                                                        |
| test_mcp_server.py                  | Tests for the MCP server core: MCPHost + run_command + resources                                                                                           |
| test_mcp_stdio.py                   | End-to-end MCP over real stdio: the wire an actual client speaks                                                                                           |
| test_mcp_symbols.py                 | The symbol sidecar through the MCP frontend: auto-load and the data record                                                                                 |
| test_mem_commands.py                | Behavior tests for the built-in `/mem.*` commands against the demo device                                                                                  |
| test_memory_engine.py               | Unit tests for `termapy.memory` -- the bytes-only engine over the MEM spec                                                                                 |
| test_memory_views.py                | Unit tests for `termapy.memory_views` -- scalars, chars, bit targets                                                                                       |
| test_migration.py                   | Tests for config schema versioning and migration chain                                                                                                     |
| test_network_port_settings.py       | A network port refuses what it cannot carry: socket:// the port settings and lines, any network port an inline delay                                       |
| test_no_desktop.py                  | Where there is no desktop the user sees (SSH, a --web tab on the network), what would open a desktop app prints or lists in the pane instead               |
| test_observer_safety.py             | Exception-safety + behavior tests for `ctx.serial.rx_observer()` and `ctx.serial.tx_observer()` context managers                                           |
| test_output_level.py                | Tests for the output-level dial: levels, channel gating, suffix/flag dispatch                                                                              |
| test_palette.py                     | Tests for the command-palette additions that surface /find, /grep, /search                                                                                 |
| test_params.py                      | Tests for declarative command parameters (plugins/params.py + dispatch)                                                                                    |
| test_pickers.py                     | Tests for picker callbacks in `src/termapy/pickers.py`                                                                                                     |
| test_ping.py                        | /ping on the CLI DEMO rig: the value is the mean reply time, the data every round trip, the level what prints                                              |
| test_plugin_reload.py               | Folder plugins reload when a file changes, at an entry point and never inside one                                                                          |
| test_plugin_resolve.py              | Tests for ReplEngine.resolve_plugins -- the one plugin-resolution step                                                                                     |
| test_plugins.py                     | Tests for plugin loading, COMMAND dataclass, and PluginContext                                                                                             |
| test_port_allow.py                  | TERMAPY_ALLOWED_PORTS: which ports termapy may open and list, however a port is named                                                                      |
| test_port_commands.py               | The /port command family driven through the dispatcher on the CLI DEMO rig                                                                                 |
| test_port_connect_cli.py            | End-to-end tests for the extended /port.connect command                                                                                                    |
| test_port_control.py                | Tests for port_control.py - pure serial port control functions                                                                                             |
| test_port_noninvasive.py            | K1 regression: resolution and plain enumeration must never open a port                                                                                     |
| test_port_raw_send.py               | A port with plain text sends it raw (registry `port-text-sends-raw`)                                                                                       |
| test_port_serial_resolution.py      | End-to-end tests for USB serial-number resolution in port specs                                                                                            |
| test_port_server.py                 | termapy --serve's core: its entries, a bridge over RFC 2217, one client at a time, a lost port reopened, every thread joined                               |
| test_port_state.py                  | A port's state color: green held by this termapy session, yellow by another termapy session                                                                |
| test_port_url_entry.py              | A network port can be typed and tested: /port.test, the port dialogs' Network Port... field, and local --serve rows                                        |
| test_post_dispatch_observer.py      | Tests for `ReplEngine.add_post_dispatch_observer`                                                                                                          |
| test_print_lines.py                 | A file's text printed a person can stop (waiting.print_lines), and the stop rule it shares (waiting.claim_stop)                                            |
| test_profile_cmd.py                 | /run.profile.cmd takes its temporary script away again, however the run ends                                                                               |
| test_profile_memory_block.py        | The profile `memory` block: schema-known, lint-warned, never load-blocking                                                                                 |
| test_profile_plugin.py              | Tests for /profile.load and /profile.info                                                                                                                  |
| test_profile_schema.py              | Tests for termapy.profile and termapy.response_parsers                                                                                                     |
| test_profile_types.py               | Tests for profile-local user-defined types (TypeRegistry + validators)                                                                                     |
| test_proto_commands.py              | The non-CRC half of the /proto family driven through the dispatcher on the CLI DEMO rig                                                                    |
| test_proto_crc_custom.py            | Tests for termapy's CLI handler around the CRC codegen surface                                                                                             |
| test_proto_crc_detect.py            | Tests for /proto.crc.detect -- generated from crcglot.VERBS                                                                                                |
| test_proto_crc_dispatch.py          | Smoke tests for the `/proto.crc.<lang>` REPL handlers                                                                                                      |
| test_proto_crc_errors.py            | Regression test: /proto.crc.{c,python,rust} with an unknown algorithm                                                                                      |
| test_proto_crc_find.py              | Tests for /proto.crc.find -- CRC algorithm identification                                                                                                  |
| test_proto_crc_form.py              | Tests for /proto.crc.find `form=NAME` (crcglot 0.23+ payload forms)                                                                                        |
| test_proto_crc_info.py              | `/proto.crc.info <name>`: one algorithm's parameters, and the crcglot engine that computes it                                                              |
| test_proto_crc_list.py              | `/proto.crc.list {pattern}`: the CRC catalogue filtered by a name pattern                                                                                  |
| test_proto_crc_reverse.py           | End-to-end tests for /proto.crc.reverse and /proto.crc.find cmd=                                                                                           |
| test_proto_crc_styles_and_bundle.py | Tests for the `style=` kv arg and multi-algorithm bundling on `/proto.crc.<lang>`                                                                          |
| test_proto_crc_suggest.py           | Tests for the "did you mean" suggestion suffix on unknown algorithm names                                                                                  |
| test_proto_crc_terminator.py        | The line ending on a cmd= capture is stripped only when it is one (/proto.crc.find and .reverse)                                                           |
| test_proto_debug_pilot.py           | The proto debug screen's Run and Stop buttons, driven headless with Pilot                                                                                  |
| test_proto_run_command.py           | `/proto.run` writes `json_file`, returns the results as data, runs a test's own teardown, and stops on the engine's script-stop event                      |
| test_proto_runner.py                | Tests for headless protocol test runner and JSON result output                                                                                             |
| test_proto_send_crc.py              | Tests for proto.send CRC-append feature                                                                                                                    |
| test_protocol.py                    | Tests for termapy.protocol - hex utilities, framing, matching, script parsing                                                                              |
| test_protocol_word_fields.py        | Word-relative bit fields: `NAME:B.<bits>` binds to a register word, not to packet bytes                                                                    |
| test_python_versions.py             | The supported-Python list must agree everywhere it is written down                                                                                         |
| test_registry.py                    | The engine's registry is one value, replaced whole, with frozen entries and read-only views                                                                |
| test_release.py                     | The version and release date `-v`, `/app.ver` and the Help tooltip show                                                                                    |
| test_release_common.py              | A release ships only what git tracks: the release scripts refuse a stray file in the package folder                                                        |
| test_release_prep.py                | Release prep commits everything it writes, and a mirror switch leaves the vendor table alone                                                               |
| test_repl_cfg.py                    | Tests for the /cfg REPL command: show a key, or set it for the session                                                                                     |
| test_repl_coverage.py               | repl.py corners the engine tests miss -- covering suggest_command, edit_distance, ScriptCtx, directive dispatch paths, and script special commands         |
| test_request_response.py            | Tests for `termapy.request_response.request_response`                                                                                                      |
| test_resolve_config.py              | Tests for resolve_config - command-line config resolution chain                                                                                            |
| test_review_status_sync.py          | Guard each review's status ledger against hand edits and drift from the marks in its Addenda                                                               |
| test_run_docstring.py               | Tests for the .run-file docstring parser (termapy.run_docstring)                                                                                           |
| test_run_last.py                    | Tests for /run.last -- list the lines typed at the prompt, and replay the newest of them                                                                   |
| test_run_record.py                  | Tests for /run.record -- session capture to a .run file                                                                                                    |
| test_scratch_open.py                | Scratch configs: `termapy PORT [SETTING ...]` opens the port's own config, made at first use and kept                                                      |
| test_script_text.py                 | A script that cannot be read is refused in words in every frontend, and the session goes on                                                                |
| test_scripting.py                   | Tests for termapy.scripting - pure functions, no serial or Textual needed                                                                                  |
| test_search_markup.py               | Regression tests for /search and cli output rendering markup-safety                                                                                        |
| test_selectable_log.py              | SelectableRichLog: the output pane selects by mouse or keyboard, and Ctrl+C copies the text shown                                                          |
| test_selection_list.py              | Behavioral tests for StrongSelectionList -- the glyph flips per row                                                                                        |
| test_serial_engine.py               | Tests for SerialEngine - connection lifecycle and reader loop                                                                                              |
| test_serial_io_safety.py            | Exception-safety tests for the `ctx.serial.io()` context manager                                                                                           |
| test_serial_port.py                 | Tests for SerialPort and SerialReader                                                                                                                      |
| test_session_changes.py             | What a session changed from its config file, and saving it (registry `session-changes-one-diff`)                                                           |
| test_session_log.py                 | Tests for termapy.session_log: the one session-log writer, its line format and markers, and the old MCP log's move                                         |
| test_session_watch.py               | session_watch: the lines --watch sessions prints for each session's start, change and exit, and for what its session log gains                             |
| test_setting_buttons.py             | A setting button shows its setting as the bare command answers it (registry `setting-button-reads-its-command`)                                            |
| test_setting_replies.py             | A setting command answers with its value and nothing else (registry `setting-reply-is-value`)                                                              |
| test_shutdown_race.py               | Contract tests for the SHUTDOWN_RACE exception tuple                                                                                                       |
| test_spec_traceability.py           | SPEC.md and the tests agree: each requirement is tested or says why not, and the matrix is current                                                         |
| test_speed_test.py                  | /app.speedtest: the rows each frontend times, the loopback row, its JSON rows, and the TUI's test screen                                                   |
| test_status_bar.py                  | Behavioral tests for the StatusBar widget                                                                                                                  |
| test_suggester.py                   | Behavioral tests for CommandSuggester -- prefix type-ahead logic                                                                                           |
| test_suppression_audit.py           | Tests for scripts/suppression_audit.py -- the release-prep suppression gate                                                                                |
| test_sw_loopback.py                 | sw_loopback: the software loopback (pyserial's loop://) as a selectable virtual port                                                                       |
| test_sw_loopback_crc_find.py        | sw_loopback: /proto.crc.find cmd= keeps a CRC byte of 0x0A, on pyserial's loop:// port                                                                     |
| test_sw_loopback_io.py              | sw_loopback: end-to-end I/O tests using pyserial's `loop://` backend                                                                                       |
| test_sym_commands.py                | Behavior tests for the built-in `/sym.*` commands and the symbol auto-load                                                                                 |
| test_symbols_address.py             | Tests for `termapy.symbols.address` -- the address grammar                                                                                                 |
| test_symbols_elf.py                 | The ELF converter against three builds of one C file, and its place in the registry                                                                        |
| test_symbols_format.py              | Tests for `termapy.symbols.format` -- prose renderers and their `data=` twins                                                                              |
| test_symbols_provenance.py          | Unit tests for the symbol-table staleness verdict                                                                                                          |
| test_symbols_table.py               | Tests for `termapy.symbols.table` -- the model and the file format                                                                                         |
| test_symbols_xc32.py                | Tests for the xc32 converter and the converter registry                                                                                                    |
| test_synopsis_validation.py         | Synopsis grammar validation: load-time chokepoint + registry conformance                                                                                   |
| test_term_request.py                | Tests for /term.request toggle and the request_mode dispatcher fallthrough                                                                                 |
| test_term_send.py                   | Tests for /term.send <text> and dispatch_full's rewrite of a bare device line to it                                                                        |
| test_term_title.py                  | The terminal's title follows the session, and /term.title names it (registry `terminal-title-follows-the-session`)                                         |
| test_term_traffic.py                | /term.traffic: the engine's TX/RX byte counts, the TUI-only toggle that shows them, and /term.info's copy                                                  |
| test_terminal_host.py               | Unit tests for TerminalHost - context builders, serial I/O, hooks                                                                                          |
| test_title_bar.py                   | Regression tests for title_bar.update_port with a read-only cfg                                                                                            |
| test_title_colors.py                | The title bar's colors: the one reader of a configured color, and the shade that keeps a button apart from border_color                                    |
| test_title_tooltip.py               | Tests for the title-bar tooltip formatters (pure string logic)                                                                                             |
| test_traceability.py                | The rule marker's checks: an unknown id is refused at collection, `--rule` selects by id, and the index reads every marker shape                           |
| test_tree_render.py                 | Unit tests for `termapy.tree_render` (the `FileTree` renderer)                                                                                             |
| test_tx_chunk.py                    | Tests for chunked writes: with tx_chunking on, SerialPort.write hands a long write to the driver in 192-byte pieces                                        |
| test_tx_pacing.py                   | Tests for transmit pacing -- tx_char_delay_ms and tx_line_delay_ms on every device line, never on binary                                                   |
| test_typed_lines.py                 | Tests for typed_lines -- the lines typed at the prompt, per config, that /run.last replays                                                                 |
| test_update_check.py                | The weekly update check: when it may ask PyPI, what it sends, what it takes from the reply, and that every failure is silent                               |
| test_usage_error.py                 | Dispatch-level tests for the UsageError mechanism                                                                                                          |
| test_usb_mfg.py                     | Tests for termapy.usb.aliases -- USB manufacturer alias folding                                                                                            |
| test_usb_serial_chips.py            | Tests for termapy.usb.chips -- VID:PID -> ChipInfo lookup                                                                                                  |
| test_usb_tree.py                    | The USB tree: assembly, rendering, and the serial-port cross-reference                                                                                     |
| test_usb_vendor.py                  | Tests for usb_vendor lookup + scripts/refresh_usb_ids.py transformer                                                                                       |
| test_value_capture_e2e.py           | End-to-end check that handlers populate `CmdResult.value`                                                                                                  |
| test_var.py                         | Tests for the user-defined variables plugin (var.py)                                                                                                       |
| test_variable_isolation.py          | A test cannot see the `$(NAME)` state an earlier test left behind                                                                                          |
| test_vfs.py                         | Tests for FakeSerial virtual filesystem - AT+FS commands and VFS state                                                                                     |
| test_views.py                       | A list answer is records plus a view, and dispatch renders the view once                                                                                   |
| test_vscode_open.py                 | In VS Code's terminal, files named in vscode_file_types open in a VS Code tab (spec CFG-VSCODE)                                                            |
| test_vt100.py                       | Tests for vt100.py - the passthrough session on the engine, settings, config resolution, streams                                                           |
| test_web_address.py                 | `termapy --web` at any address it accepts serves a terminal that works, and one it cannot use is one line                                                  |
| test_withhold.py                    | TERMAPY_WITHHOLD: the operator takes capabilities from a frontend at launch (decision 2026-12-07)                                                          |
| test_xmodem.py                      | Tests for XMODEM file transfer - QueueByteReader, FakeSerial responder, and protocol integration                                                           |
| test_ymodem.py                      | Tests for YMODEM file transfer - FakeSerial responder, ymodem library integration, and the staged receive                                                  |
| test_zmodem.py                      | Tests for ZMODEM file transfer - the queue transport bridge, both ends of a transfer over a socket port, and lrzsz interop                                 |

<!-- test-table:end -->

`app.py` is driven headless with Textual's Pilot by `tests/test_app_pilot*.py`, the dialogs by `tests/test_dialogs*.py`, and the proto debug screen's Run and Stop by `tests/test_proto_debug_pilot.py`; the rest of that screen is tested by hand. The serial engine, capture, reader, and dispatch layers are fully testable using `FakeSerial`.

### Test markers

pytest refuses a marker that `pyproject.toml` does not register (`--strict-markers`), so this table, generated from that registration, is every project marker there is. Wherever the suite is a gate (`release_prep`, tox, CI) it runs in two passes, `pytest -m "not timing"` on every worker and then `pytest -m timing -n 0` alone (registry `timing-tests-run-alone`). pytest's own `parametrize`, `skip` and `skipif` are in use too, and pytest-xdist's `xdist_group`, which keeps a group on one worker: `c_toolchain` (the C firmware tests share one compiler) and `hw_loopback` (one process may hold the adapter).

<!-- marker-table:start (generated by scripts/sync_architecture.py from pyproject.toml's pytest markers -- do not edit by hand) -->

| Marker        | Meaning                                                                                                                                                                                                                                                                                                                                                                                               |
| ------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `rule(id)`    | the rule or requirement this test pins, a docs/rules.md row or a SPEC.md id (tests/traceability.py SOURCES).  One marker per rule, pytestmark for a module; collection refuses an id no source holds.  --rule <id> runs the tests of one rule (docs/traceability.md).                                                                                                                                 |
| `slow`        | subprocess-spawning, hw_loopback, or sleep-based test.  Skip during fast iteration with -m 'not slow'.                                                                                                                                                                                                                                                                                                |
| `sw_loopback` | software loopback, pyserial's virtual loop:// port.  No hardware; runs anywhere, CI included.                                                                                                                                                                                                                                                                                                         |
| `hw_loopback` | hardware loopback, a TX-RX-jumpered USB-serial adapter attached; found by serial number (TERMAPY_HW_LOOPBACK_SN, default BG03U7VTA).  Gated: deselected unless --run-hw-loopback, FAILS when absent under --require-hw-loopback (release_prep), refused on GitHub Actions.  Run with --run-hw-loopback -m hw_loopback -n 0 --no-cov.                                                                  |
| `hw_board`    | real XMODEM transfers and commands against an attached MicroPython board, found by the VID:PID in its termapy.boards BOARDS row and running the current termapy firmware; parametrized over the boards (pico, esp32s3).  Gated: deselected unless --run-hw-board, FAILS when absent or stale under --require-hw-board, refused on GitHub Actions.  Run with --run-hw-board -m hw_board -n 0 --no-cov. |
| `timing`      | the result depends on wall-clock time (an elapsed bound, a real-time window, pacing or a timer), so a loaded machine can fail it.  Runs alone, after the parallel pass: pytest -m 'not timing', then pytest -m timing -n 0.                                                                                                                                                                           |

<!-- marker-table:end -->
