# MCP server

> **Status: preview.** This works and is used daily, but it is still being developed: its commands, files and behavior may change in any release.

termapy can run as an [MCP](https://modelcontextprotocol.io) (Model Context Protocol) server. An LLM client like Claude can then drive your serial device through a typed JSON tool surface.

With one config in your project's `termapy_cfg/`, the server needs no arguments:

```sh
termapy --mcp
```

Or name the config it starts on:

```sh
termapy --mcp mydevice
```

Either way, the server starts a stdio loop that drives one device at a time. It has no interactive UI. It speaks MCP frames on stdin/stdout, and exposes one tool, `run_command`, for the client to call.

The server needs the `[mcp]` install extra (or `[all]`). See [Installation](installation.md).

## Which setup do you have?

One config is the simple case. The rest of this section only matters once a project has more.

| Your project | What to do | What happens |
| --- | --- | --- |
| One config | Nothing | The server starts on it |
| Several configs, one you usually want | Name it `mcp_<anything>` | The server starts on it, and an agent can still load the others |
| Several configs, no usual one | Nothing | The server starts with none, and the agent is told what it can load |
| A server that starts on a config of your choice | `--mcp mydevice` | The server starts on it, and an agent can still load the others |
| Two devices at once | Two servers | See [Two devices at once](#two-devices-at-once) |

Starting with no config is not an error. When the agent connects, the server tells it:

- which config it has, or why it has none
- which ports it may open, or that none will open until `TERMAPY_ALLOWED_PORTS` is set
- what it can load

A `No config loaded.` reply lists the choices too.

## How it finds its config

The command line comes first, and everything else is convenience for when you don't say.

**The folder,** first match wins:

1. `--cfg-dir <folder>`
2. `TERMAPY_CFG_DIR`
3. The folder of a config named by its path (`--mcp C:/work/termapy_cfg/mydevice/mydevice.cfg`)
4. The first of these that exists, in the project's folder: `./termapy_cfg`, `./src/termapy_cfg`, `./source/termapy_cfg`

If a `--cfg-dir` or `TERMAPY_CFG_DIR` does not exist, the server stops with an error. If none of the rest is found, the project has no configs. The server does not fall back to the OS config folder. So a server enabled for an unrelated project sees nothing of your others.

**The config it starts on,** first match wins:

| Found | Starts on |
| --- | --- |
| A config named at launch (`--mcp left`) | That one.  If it does not exist the server exits with an error, and tries nothing else.  If its port fails it is not connected, and tries nothing else |
| Exactly one config | That one |
| Exactly one named `mcp_*` | That one |
| Several named `mcp_*` | The first in name order whose port opens; with none open, the first, not connected |
| Several, none named `mcp_*` | None |
| No configs | None |

A config is `<name>/<name>.cfg`. Another `.cfg` in that folder does not count.

**While running,** an agent can load any config in the folder by its bare name, `/cfg.load mydevice`, however the server started. It can also reload one you just edited. The server refuses a path or any other file. Those configs belong to the project. But a load runs the config's plugins and on-connect commands, and opens its port. And `/port` can move a session to another port. So an agent can pick the wrong device. When that matters, tell it which to use.

## When the server runs, and what it is called

- **The name is yours.** It is the name you gave `claude mcp add`, or the key in `.mcp.json`. The agent's tool is built from it: `mcp__termapy-a__run_command`. The name selects nothing. `termapy-a` starts on a config only if its arguments name one, or the rules above choose it. Two entries with the same command are two servers that follow the same rules.
- **It starts with the session.** Claude Code starts its own copy of each enabled server when a session starts, before any tool is used. It stops that copy when the session ends.
- **It opens only the ports you allow.** With `TERMAPY_ALLOWED_PORTS` unset, a server opens and lists no serial or network port, only the simulator and `loop://`. See [Which ports it may open](#which-ports-it-may-open).
- **A server holds its port while it runs,** even with the agent idle. Nothing else can open that port, on any OS. So the TUI gets "port busy" on that device. A second chat in the same project starts a second server, which cannot open it either. To get the port back, disable the server in `/mcp`.
- **The project is where the session started:** the workspace folder in VS Code, or the folder you ran `claude` in. From `src/`, the project is `src/`, so `./termapy_cfg` means `src/termapy_cfg`. Claude Code passes this as `CLAUDE_PROJECT_DIR`. With another client, it is the working folder that client gave the server. A client with no project, like Claude Desktop, should name a config by its full path.
- **Enable and Disable in `/mcp`** are remembered per project. Enabling also starts the server in the session you are in, with no restart. Later sessions start it by themselves. On Windows, VS Code and a terminal `claude` can count as different projects, because they spell the drive letter differently (`c:` and `C:`). So enabling in one may not carry to the other. A server that exits, as it does on a missing named config, is marked failed. **Reconnect** in `/mcp` starts it again.

## Two devices at once

A server drives one device at a time, so two at once take two servers.

**Two free servers,** for debugging two ports when which two keeps changing. Register two entries that name no config:

```sh
claude mcp add --scope user termapy-a -- termapy --mcp
claude mcp add --scope user termapy-b -- termapy --mcp
```

In a project with several configs and no `mcp_*`, each server starts with no config and holds no port. So your TUI keeps its devices until an agent needs one. Then tell the agent which goes where ("`demo` on termapy-a, `pico` on termapy-b"). Each server loads its own with `/cfg.load`.

If one is told to load a config whose port the other holds:

- the load succeeds
- the reply says `Cannot open ...`
- its `data` says `"connected": false`, with the reason in `connect_error`
- `/port.connect` works once the other lets go

If the config names a profile that is not there, the same reply has a `Profile not found` line. In a project with one config or one `mcp_*`, both servers start on it. The first gets the port, and the second is not connected until it loads another.

**Named servers,** when each server normally means one device. Name its config in a project `.mcp.json`, one entry per device, with no absolute paths:

```json
{
    "mcpServers": {
        "termapy-left": { "command": "termapy", "args": ["--mcp", "left"] },
        "termapy-right": { "command": "termapy", "args": ["--mcp", "right"] }
    }
}
```

Each server starts on its config. So `termapy-left` means the left device until an agent loads another config or moves its port.

**The chain,** a shortcut with no agent or entry to set up. Name the configs `mcp_left` and `mcp_right`. Then give both servers a bare `--mcp`. The first takes `mcp_left`. The second finds that port busy, and moves on to `mcp_right`. Be careful with it, because a port opening does not mean it is the device you wanted:

- Which server gets which device follows start order, so it can change between restarts.
- If `mcp_left`'s device is unplugged, a server lands on `mcp_right`'s.
- A second chat in the project starts more servers, which take whatever is free.

Each config the chain tries is loaded before its port is, plugins included. When an agent must know which server is which device, name the configs at launch.

## Which ports it may open

`TERMAPY_ALLOWED_PORTS` names the ports a server may open and list. It is one regular expression, with `|` between ports, matched against a port's name or its USB serial number ([the rules](ports.md#limiting-which-ports-termapy-may-open)). When it is unset, a server opens none but the simulator and `loop://`. So a registration that lost its environment fails closed. `.*` allows any device name. A network port must be named exactly, and needs `TERMAPY_MCP_NET_EGRESS=1` too. A refusal names the variable, so the agent stops rather than try the port another way.

A port that is not allowed is left out of `/port.list`. `/port.usb`, which draws the machine's whole bus, needs an [opt-in](#what-an-mcp-client-can-and-cant-reach). So the agent never learns another board's serial number. And a refusal reads `Port not allowed or not found`, whether the port is plugged in or not.

**Keep it where the agent can't change it.** The list is only as good as the file that holds it. An agent that is told "not allowed" may try to fix its own configuration. Two places work:

- **Your user environment.** Every termapy you start then has it: the TUI, each MCP server, and a termapy an agent starts from its shell. On Windows, run `[Environment]::SetEnvironmentVariable('TERMAPY_ALLOWED_PORTS', 'COM7|BG03U7VTA', 'User')` in PowerShell. Then restart VS Code or the terminal. On macOS and Linux, put an `export` in your shell profile.
- **A user-scope registration,** for one server: `claude mcp add --scope user -e "TERMAPY_ALLOWED_PORTS=COM7|BG03U7VTA" termapy -- termapy --mcp`. It is stored in `~/.claude.json`.

Never put it in a project `.mcp.json`. That file sits in the project an agent edits, and an `env` entry there overrides your environment. Then deny the edits in your user settings, `~/.claude/settings.json`:

```json
{
    "permissions": {
        "deny": ["Edit(~/.claude.json)", "Edit(~/.claude/settings.json)", "Edit(.mcp.json)"]
    }
}
```

An `Edit` rule also covers writes. A `Write(...)` rule matches nothing. A bare file name such as `.mcp.json` matches the file at any depth under the session's folder ([Claude Code permissions](https://code.claude.com/docs/en/permissions)).

**What it does not cover.** The list limits termapy, not the machine. An agent with a shell can open any port with `python -c "import serial; ..."`, and never ask termapy. Claude Code's `Edit` rules do not reach a script that writes a file itself. On macOS, Linux and WSL2, Claude Code can sandbox its shell. On native Windows, it runs shell commands with no sandbox ([Claude Code sandboxing](https://code.claude.com/docs/en/sandboxing)). So where it matters, restrict the agent's shell too. And a USB serial number is whatever the device's firmware reports. The list keeps an agent off the wrong board, but it does not authenticate one.

---

## Part 1: Setting up termapy for a device

A "device setup" is a [config folder](getting-started.md) that holds everything termapy needs to talk to one specific piece of hardware. For MCP use, two files matter:

| File                  | Purpose                                                                            | Required?   |
| --------------------- | ---------------------------------------------------------------------------------- | ----------- |
| `<name>.cfg`          | Port, baud rate, line ending, etc.                                                 | Yes         |
| `<name>.profile.json` | Command schema: how requests are sent and how responses are parsed into typed JSON | Recommended |

Both files are at the top of the config folder, beside `<name>.log` and `<name>.history`.

### The cfg file

This is a standard termapy [config](config.md). The slice that matters for MCP follows, as a partial example. For the rest, see the [field reference](config.md).

```json
{
    "serial": {
        "port": "COM4",
        "baud_rate": 115200
    },
    "eol": "\r\n",
    "auto_connect": true,
    "profile_path": "",
    "mcp_on_connect_cmd": ""
}
```

`profile_path` (default empty) lets you point at a profile in a non-conventional location. Empty means the convention: "look for `<cfg_dir>/<cfg_name>.profile.json`". `mcp_on_connect_cmd` runs a command automatically when the MCP server connects. It is the MCP counterpart of `tui_on_connect_cmd` / `cli_on_connect_cmd`.

### The profile file

A device profile declares what commands the device understands, and how to parse its responses. Every `run_command` reply uses one fixed envelope: `cmd`, `success`, `error`, `value`, `data`, `elapsed_s`, `output_lines`, `captured_artifacts`, `async_events`. The `--json` / `/term.request` envelope in a terminal carries the first seven. The MCP host collects the last two.

Without a profile, the raw response text arrives in `value`, and `data` is null (legacy fallthrough). With a profile, `data` carries the typed structure, like `{"celsius": 23}`, and the raw wire text is still in `value`.

The authoritative, machine-readable schema ships inside the package as [`profile/schema.json`](https://github.com/hucker/termapy/blob/main/src/termapy/profile/schema.json). To draft, audit or validate profiles automatically, point an LLM at it, or feed it into your MCP client's context.

A minimal example, with one parameter-less command and one with an enum-typed parameter:

```json
{
    "profile_version": 2,
    "profile_revision": "1.0.0",
    "profile_date": "2026-07-03",
    "device": {"name": "MyDevice", "vendor": "ACME"},
    "types": {
        "on_off": {
            "kind": "enum",
            "values": ["on", "off"],
            "help": "LED state: on or off."
        }
    },
    "commands": {
        "temp": {
            "help": "Read board temperature in Celsius.",
            "safety": "readonly",
            "response": {
                "format": "regex",
                "pattern": "Temperature:\\s+(?P<celsius>-?\\d+)\\s*C",
                "types": {"celsius": "int"},
                "timeout_ms": 300
            }
        },
        "set_led": {
            "help": "Turn the status LED on or off.",
            "safety": "mutable",
            "send_template": "led {state}",
            "typed_args": [
                {"name": "state", "type": "on_off", "required": true}
            ],
            "response": {
                "format": "literal",
                "pattern": "OK",
                "timeout_ms": 200
            }
        }
    }
}
```

`temp` is parameter-less. The LLM calls `run_command("temp")`. termapy sends `temp\r\n`, and waits for a reply like `Temperature: 23 C`. The regex skips the prefix and unit, and extracts the digits. The `types` map coerces them to `int`. The call's response carries `data={"celsius": 23}`, with the raw wire text in `value`.

`set_led` takes one argument. The LLM calls `run_command("set_led", state="on")`. termapy formats the wire bytes through `send_template` (`led on\r\n`). It waits for the literal `OK` reply, and returns success. The `types` block declares the reusable `on_off` enum. `typed_args` refers to it, so the LLM sees `state: "on" | "off"` in the tool definition. `safety: mutable` means the command changes device state, but does not trigger the destructive-confirmation gate.

[Authoring profiles](authoring-profiles.md) documents:

- the full schema
- the response formats (`none`, `literal`, `lines`, `regex`, `json`)
- the four-tier safety taxonomy (`safe` / `readonly` / `mutable` / `destructive`)
- the request/response executor

### Lifecycle on connect / disconnect

When the MCP server connects to its port, it auto-loads the profile from `profile_path` or the convention path. On disconnect, termapy wipes the device-specific state (active profile, catalog, event buffers). So a reconnect cleanly reloads the profile.

### Output hygiene: color and echo

An MCP client is an automated peer, not a terminal. So the session defaults to **color off**:

- termapy strips device ANSI escape codes (SGR color, cursor moves) from `async_events` and `request_mode` values
- command echo is off

This keeps escape codes out of the JSON the model parses. For the same reason, a `markup` entry in `output_lines` carries the text a terminal shows, without termapy's own Rich color tags: `$(TAG) = [ok]`, not `[cyan]$(TAG)[/] = [green]\[ok][/]`.

To pass ANSI through anyway, send `/term.color on`. Do this for a faithful capture, or for a client that renders it. To silence color (or a half-duplex device's echo) at the *source*, put the device's own command in `mcp_on_connect_cmd` (e.g. `color off`, `echo off`). It runs automatically on connect. MCP text cannot represent full-screen / VT100 output (cursor-addressed dashboards and menus). View that output in the TUI.

### Resources

Besides the `run_command` tool, the server publishes three resources:

- `termapy://commands.json` -- the command catalog (same content as `/mcp.catalog`).
- `termapy://device_state.json` -- port, profile, last command, and the capture files, each as `{name, bytes, mtime, age_s, uri}`, newest first.
- `termapy://capture/<name>` -- the body of one capture file.

An agent learns termapy the way a person does, through `run_command`:

- `/help` lists the commands, and `/help <cmd>` shows one.
- `/help.page` lists these help pages, and `/help.page <page> {section}` prints one page, or one section of it, as text.
- `/help.page <page> --json` names the page's sections, so an agent can read a long page a part at a time.

In every `run_command` reply, `captured_artifacts` lists the capture files a command created or changed, in the same `{uri, name, bytes, mtime, age_s}` shape. So an agent can order captures by recency without listing them again.

### What an MCP client can and can't reach

Under MCP, termapy is the agent's way to the device: ports, profiles with their safety tiers, captures, protocol tests and memory all work. The host is a job for the agent's own tools. A shell, or renaming and deleting files, goes through your MCP client, which asks you action by action. So termapy withholds them, rather than open a second route around that permission. termapy also withholds settings that act later in your own session (on-connect commands, the TUI's buttons), because no client permission reaches them.

The host access below is refused by default, on the main routes. A variable in the server's shell opens each one:

| Host access (refused by default on the main routes) | Opt in with |
| --- | --- |
| Files outside the config directory | `TERMAPY_MCP_FS_UNCONFINED=1` |
| Serial ports | `TERMAPY_ALLOWED_PORTS` naming them |
| Network sockets (`socket://`, `rfc2217://`) | `TERMAPY_MCP_NET_EGRESS=1`, and `TERMAPY_ALLOWED_PORTS` naming the host exactly |
| Environment variables (`/env`, `$(env.X)`) | `TERMAPY_MCP_ENV_ENABLED=1` |
| The machine beyond the allowed devices (whole USB bus, programs holding a port, `/log.fingerprint`, `/app.alive`) | `TERMAPY_MCP_HOST_INFO=1` |

What an MCP client may do is the MCP column of termapy's capability table. The server refuses a command or config key that needs a capability it lacks. `/help capability` lists every capability, with the frontends that have it. The limits below are capabilities the server never has, whatever its shell sets (`manage_files`, `code_folder_writes`, `on_connect_commands`, `ui_settings`, `os_shell`). The opt-ins are the ones a flag grants:

- **Shell escape (`/os`)** never runs under MCP: it needs the `os_shell` capability, which the server never has. `TERMAPY_OS_CMD_ENABLED` does not change that. It opens `/os` only at the TUI and CLI.
- **Renaming and deleting files** are off limits (`manage_files`). The server refuses every `.rename` and `.delete` command (`/plugin.delete`, `/cap.rename`, `/cfg.delete`, ...), whether sent directly or inside another command. Neither `confirm=true` nor any flag changes that. An agent cannot remove a capture, but it can write over a finished one by reusing its name. The file a running capture writes is refused to every writer until `/cap.stop`.
- **Code folders can't be written** (`code_folder_writes`). `plugin/` and `viz/` hold Python that runs at the next load. So nothing an agent runs can write there, or in a folder below them, whichever command names the folder. No flag changes that.
- **A write can change a file only inside the config's folder.** There, an agent works as a person does:

  - `/cap.text`, `/cap.bin`, `/cap.struct`, `/cap.hex`, `/cap.out` (a line ending in `> file` or `>> file`) and `/cap.poll --overwrite` start a file over or add to it.
  - `/proto.crc.<lang> file=`, `/profile.save` and `/proto.run`'s `json_file` write over their own.

  A file outside the folder is never replaced or added to, and no flag changes that. `/cfg.new` over an existing config still needs a person's yes. `/firmware.copy`, `/board.firmware` and `/run.record` never overwrite, for anyone.
- **Nothing an agent leaves behind runs by itself in your session** (`on_connect_commands`). `on_connect_cmd`, `tui_on_connect_cmd` and `cli_on_connect_cmd` run at every connect in the TUI or CLI, with your reach, not the agent's. So an agent cannot set them, and no file write makes a config file. `mcp_on_connect_cmd` runs only under MCP, and stays the agent's. So do `.run` scripts, which run when you name one. No flag changes that.
- **The TUI's look and buttons are yours** (`ui_settings`). These keys change only what the TUI shows, which an agent never sees, so `/cfg` refuses them to an agent:

  - `custom_buttons` and `custom_buttons_side`
  - the Cfg, Run, Proto and Record button keys
  - `border_color`, `max_lines` and `config_read_only`

  A custom button runs its command in your session when you click it, and an agent could give it any name. No flag changes that.
- **File viewers / editors / explorers** (`/show <path>`, `/edit`, `/cfg.explore`, the folder `.show`/`.explore` verbs) are unreachable. They need a local desktop.
- **File access is meant to stay inside the config directory, and mostly does.** These refuse an absolute path or `../`:

  - captures (`/cap.text|bin|struct|hex`, `/cap.out` and the `>` / `>>` redirect, `/cap.poll file=`)
  - reads (`termapy://capture/<name>`, the `.dump` commands)
  - `/profile.load|save`, `/cfg.load` and `/log.dump`
  - generated CRC source (`/proto.crc.<lang> file=`)

  `/cfg` cannot point a path-valued config key (`log_file`) outside it. `/proto.run` writes its results in the config's `proto/test/`, wherever the script came from. Known gaps remain while the server is a preview:

  - Some commands resolve a relative name from the folder termapy was started in.
  - Some Windows path forms (`\x`, `D:x`) pass the check.
  - A few file readers (`/profile.validate`, `/proto.run <path>`) are not checked.

  Load profiles by *name*. Do not rely on the confinement to contain an agent. To allow host-wide paths, set `TERMAPY_MCP_FS_UNCONFINED=1` in the server's shell.
- **Ports are the ones you allow.** `TERMAPY_ALLOWED_PORTS` decides which ports a server may open and list. When it is unset, the server opens none but the simulator and `loop://` ([Which ports it may open](#which-ports-it-may-open)). The check is where every port opens. So `/port.connect`, `/cfg port`, a config load and the server's first connect all meet it.
- **A network port needs two permissions.** pyserial "URL ports" (`socket://host:port`, `rfc2217://...`) open an outbound TCP connection. So one opens only when `TERMAPY_ALLOWED_PORTS` names its endpoint exactly, *and* you set `TERMAPY_MCP_NET_EGRESS=1`, whatever route sent it. termapy never looks up a refused host. `spy://` [logs traffic to a file](ports.md#logging-the-raw-traffic), which stays in `cap/`. It is judged by the port it wraps.
- **The machine beyond the allowed devices is opt-in.** A program that holds a port is named `another program`, and the port still reads in use. The server refuses these:

  - `/port.usb` (the whole USB bus)
  - `/log.fingerprint` (OS, hostname, terminal environment)
  - `/app.alive` (the other termapy sessions, their PIDs, configs and ports)

  `/port.list` still gives each allowed port's location and USB interface. `TERMAPY_MCP_HOST_INFO=1` in the server's shell shows the agent the whole USB bus, the holders, the fingerprint and the sessions. Use it when you want the agent to troubleshoot the machine, not just the board.
- **Environment commands are off under MCP by default** (`env_access`). The server refuses `/env` (which would dump every variable) and the `$(env.NAME)` expansion in a command. To opt in, set `TERMAPY_MCP_ENV_ENABLED=1` in the server's shell. They are off because env vars routinely hold secrets, and an MCP peer is remote/automated. A config's own `$(env.NAME)` values still expand when it loads.
- **Destructive device commands** refuse to run without an explicit `confirm=true`. These are `/mem.write` and the commands a profile marks `safety: destructive`. A well-behaved client elicits it from the user. The check covers the command you send. A destructive command run inside another (`/repeat`, `/run`, a capture's `cmd=`) is not checked. The catalog carries the `safety` tier of every command that declares one.
- **Peripheral read gates need a device file.** `/mem.dump` refuses a sweep over registers, and `/mem.read` refuses a write-only one. But they do so only for registers a loaded [device file](devices.md) describes (`/dev.use`). With none loaded, peripheral space is ungated memory. Before you point an agent at `/mem.*`, load the part (see [Memory](memory.md)).

Wire-level device control (send bytes, read responses, run profiled commands) is of course available: that is the point. The gates above are about *host* access, not device access.

The four `TERMAPY_MCP_*` opt-in flags live in the server's shell, not the config. So a shared or device-fetched config cannot turn them on (the same rationale as `/os`'s `TERMAPY_OS_CMD_ENABLED`). It can still reach the gaps above, so the MCP client's own permissions are the real boundary. Run termapy under a client that asks before it acts. Do not point an agent at configs you did not write.

Each flag takes any boolean token (`1`, `on`, `true`, `yes`, ...). With a value outside that vocabulary, termapy refuses to start and names the variable. The value never silently means off. `TERMAPY_ALLOWED_PORTS` lives in the server's shell too. With a value that is not a valid regular expression, termapy refuses to start the same way. So does `TERMAPY_WITHHOLD`, which takes more away. `TERMAPY_WITHHOLD=edit_files,device_writes` keeps an agent from changing a config, a script or the device's memory ([Environment](environment.md#taking-capabilities-away-termapy_withhold)).

---

## Part 2: Hooking termapy into an MCP client

The MCP client is the program the user talks to (Claude Code, Claude Desktop, VS Code, etc.). It launches `termapy --mcp` as a child process, and routes the LLM's tool calls to it.

### Claude Code

```sh
claude mcp add --scope user termapy -- termapy --mcp
```

With no config named, the server finds the one in whichever project you enable it for in `/mcp` ([How it finds its config](#how-it-finds-its-config)). Enabling records a per-project on or off. The project's folder comes from Claude Code. To tie an entry to one device, name its config: `-- termapy --mcp mydevice`. The server opens no port until [`TERMAPY_ALLOWED_PORTS`](#which-ports-it-may-open) names it, in your environment or with `-e` on this command.

Use `--scope user`, or `--scope project` for a team-shared `.mcp.json`. The default `local` scope registers the server for the current directory only, and it silently stops loading after some restarts. If the tool vanishes, add it again with an explicit scope.

### Claude Desktop

Edit `%APPDATA%\Claude\claude_desktop_config.json` (Windows) or `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS):

```json
{
    "mcpServers": {
        "termapy-mydevice": {
            "command": "termapy",
            "args": ["--mcp", "C:/path/to/termapy_cfg/mydevice/mydevice.cfg"]
        }
    }
}
```

Restart Claude Desktop. The tool `mcp__termapy-mydevice__run_command` shows up, and the LLM can now drive the device.

For multiple devices, add more entries, one per config. The key (`termapy-mydevice`) is the tool name prefix the LLM sees.

### VS Code

Native MCP support uses `.vscode/mcp.json` (workspace-scoped) or user settings (global):

```json
{
    "servers": {
        "termapy-mydevice": {
            "command": "termapy",
            "args": ["--mcp", "termapy_cfg/mydevice/mydevice.cfg"]
        }
    }
}
```

Workspace scope is nice for team projects. Commit `.vscode/mcp.json`, and everyone who clones gets the same MCP wiring.

### Running from a dev clone

If you develop termapy itself, or want to test changes without a release, point the client at `uv run`. Then set `cwd`:

```json
{
    "mcpServers": {
        "termapy-mydevice": {
            "command": "uv",
            "args": ["run", "termapy", "--mcp", "termapy_cfg/mydevice/mydevice.cfg"],
            "cwd": "/path/to/termapy/repo"
        }
    }
}
```

To test a change, edit the termapy source. Then restart the MCP client, and the new code runs.

---

## Troubleshooting

| Symptom                                        | Likely cause                                                                                                                                                             |
| ---------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Client shows no termapy tool                   | MCP client config not reloaded -- restart the client.  In Claude Code, also check the registration scope (see above)                                                     |
| `--mcp requires the 'mcp' optional dependency` | Missing extra: `uv tool install "termapy[all]"`                                                                                                                          |
| `run_command` responses have `data: null`, raw text in `value` only | No profile loaded; legacy fallthrough is sending bytes but not shaping the response.  Check `/mcp.info` for the profile revision; if blank, the profile didn't auto-load |
| Profile doesn't auto-load on connect           | Check the convention path (`<cfg_dir>/<cfg_name>.profile.json`) or set `profile_path` explicitly.  The session log will tell you                                         |
| Need to see what the server is doing           | Add `--mcp-verbose` to args; tees the session log to stderr                                                                                                              |
| Several servers running, or `uv sync` can't replace `termapy.exe` | Every server has the same command line (`termapy.exe --mcp`).  Ask each one `/mcp.info` for its `pid`, find it in `tasklist` / `ps`, and end a stale one by that PID (`taskkill -PID <pid> -F`, `kill <pid>`); its launchers exit with it and release `termapy.exe` |

The session log is `<name>.mcp.log`, beside the config and the TUI's `<name>.log`. It has the same format: every line is timestamped, and it marks every request (`$`), command (`>`), device line (`<`), output (`#`) and failure (`!`). `/log.list` lists both logs from any frontend, the CLI included. `/log.show <name>` or `/log.dump <name>` opens or prints either. Over MCP, bare `/log.dump` and `$(CFG.LOG_FILE)` mean the agent's own log, never the TUI's. An agent cannot run `/log.delete`.

## See also

- [Authoring profiles](authoring-profiles.md) -- response formats, safety tiers, the request/response executor
- [Installation](installation.md) -- the `[mcp]` and `[all]` extras
- [Configuration](config.md) -- `profile_path`, `mcp_on_connect_cmd`, and the rest of the config field reference
- [REPL commands](commands.md) -- `/mcp.*` and `/profile.*` work in the TUI/CLI too, useful for inspection and validation
