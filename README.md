# termapy

**Project Status:** [![CI](https://github.com/hucker/termapy/actions/workflows/tests.yml/badge.svg)](https://github.com/hucker/termapy/actions/workflows/tests.yml) [![coverage](https://img.shields.io/codecov/c/github/hucker/termapy?logo=codecov)](https://codecov.io/gh/hucker/termapy) [![ty](https://img.shields.io/badge/ty-0%20issues-brightgreen)](https://github.com/astral-sh/ty) ![license](https://img.shields.io/badge/license-MIT-green) [![docs](https://img.shields.io/badge/docs-GitHub%20Pages-blue)](https://hucker.github.io/termapy/)

**Powered by:** [![Textual](https://img.shields.io/badge/Textual-TUI-blue?logo=python)](https://textual.textualize.io/) [![pySerial](https://img.shields.io/badge/pySerial-serial%20I%2FO-orange?logo=python)](https://pyserial.readthedocs.io/) [![zensical](https://img.shields.io/badge/zensical-docs-green)](https://github.com/hucker/zensical)

**Built with:** ![python](https://img.shields.io/badge/python-3.11--3.15-blue) [![uv](https://img.shields.io/badge/uv-package%20manager-blueviolet?logo=astral)](https://docs.astral.sh/uv/) [![pytest](https://img.shields.io/badge/pytest-testing-yellow?logo=pytest)](https://pytest.org/) [![coverage](https://img.shields.io/badge/coverage-code%20coverage-green)](https://coverage.readthedocs.io/)

Pronounced "ter-map-ee"

termapy is a serial terminal like PuTTY or Tera Term, for Windows, macOS and Linux. It runs in your terminal, installs in seconds and keeps each device's setup in one folder you can commit. Scripting, protocol tests, data capture, plugins and an MCP server for AI agents are built in.

![termapy screenshot](https://raw.githubusercontent.com/hucker/termapy/main/src/termapy/help/img/doc_01_main_tui.svg)

## Install

1. Install [uv](https://docs.astral.sh/uv/), the Python package manager, if you do not have it. This takes less than a minute:

    ```sh
    # Windows (PowerShell)
    powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"

    # macOS / Linux
    curl -LsSf https://astral.sh/uv/install.sh | sh
    ```

2. Install termapy. This takes less than 10 seconds:

    ```sh
    uv tool install -q "termapy[all]"
    ```

    `[all]` adds the MCP server, web mode and PNG screenshots. termapy loads each one only when you use it. For a slim install, leave out `[all]`.

3. Start the simulated device. You need no hardware:

    ```sh
    termapy --demo
    ```

To remove termapy, run `uv tool uninstall termapy`.

## The basics, by example

**Find your device's port.**

```sh
termapy --ports       # one line for each port: maker, chip, USB serial number
termapy --watch       # plug the device in: the + line is your port (Ctrl+C stops)
```

**Open it.** termapy keeps the settings for next time.

```sh
termapy COM7                   # 115200 8N1
termapy COM7 9600 7E1 crlf     # other settings follow the port
termapy BG03U7VTA              # by USB serial number, whatever COM number it gets
```

On Linux and macOS, use the short name (`ttyUSB0`) or the full path.

**Send one line from a shell.** termapy prints the reply and exits.

```sh
termapy COM7 -e AT+VER
termapy COM7 -e AT+VER --json               # the reply as JSON
termapy COM7 -e AT+VER --json | jq .value   # the reply alone, for a script
```

With `--json`, the answer is one JSON envelope. At a terminal, termapy indents and colors it. Into a pipe or a file, it is one line, for [jq](https://jqlang.org/) or any program to read.

**Give a device its own config.** Its scripts, plugins and logs then go in its folder.

```sh
termapy --new my_device COM7 9600     # makes termapy_cfg/my_device/ and connects
termapy my_device                     # the next time
```

**Script a sequence.** Put these lines in `termapy_cfg/my_device/run/status_check.run`:

```text
# Status Check
AT+STATUS
/delay 300ms
AT+TEMP
```

Then type `/run status_check`, or click **Run**. A line that starts with `#` is a comment, and the first one is the script's title. A line that starts with `/` is a termapy command. Every other line goes to the device.

**Capture to a file.** The file goes in the config's `cap/` folder.

```text
/cap.text log.txt timeout=10s cmd=AT+INFO
```

**Send bytes with a CRC.**

```text
/proto.send crc16-modbus 01 03 00 00 00 01      # sends 01 03 00 00 00 01 84 0A
```

**Add a command.** Save this file as `termapy_cfg/my_device/plugin/hello.py`. Then type `/hello Ada`.

```python
from termapy.plugins import CmdResult, Command, PluginContext


def _handler(ctx: PluginContext, args: str) -> CmdResult:
    """Say hello to a name, or to the world."""
    name = args.strip() or "world"
    ctx.io.result(f"Hello, {name}!")
    return CmdResult.ok(value=name)


# ── COMMAND (must be at end of file) ──
COMMAND = Command(name="hello", args="{name}", help="Say hello.", handler=_handler)
```

termapy loads a saved plugin before your next line. You do not restart it.

**Use plain text instead of the TUI.**

```sh
termapy --cli my_device
```

**Let an AI agent use the device.** This command adds termapy to Claude Code as an MCP server:

```sh
claude mcp add --scope user termapy -- termapy --mcp
```

Until `TERMAPY_ALLOWED_PORTS` names a port, the server opens only the simulator and `loop://`. [MCP server](https://github.com/hucker/termapy/blob/main/src/termapy/help/mcp-server.md) covers the setup for other clients.

To list every command, type `/help`. To read about one, type `/help <command>`.

## Lives in VS Code

Run each device in its own VS Code terminal. termapy sets each terminal's title to its config, port and settings. With two ports open, VS Code's terminal list names each device, so you can see which terminal is which.

![Two termapy sessions in VS Code, each named in the terminal list by its config, port and settings](https://raw.githubusercontent.com/hucker/termapy/main/img/vscode_two_ports.png)

To show these titles, set this once in your VS Code settings. Otherwise VS Code shows the program name:

```json
"terminal.integrated.tabs.title": "${sequence}"
```

A click on a text file in termapy's output opens it in a VS Code tab: `.py`, `.md`, `.json`, `.txt`, `.log`, `.csv`, `.toml` and `.pro`. The config key `vscode_file_types` holds the list; set it to `[]` to keep the system apps.

VS Code keeps some keys for itself. [Environment](https://github.com/hucker/termapy/blob/main/src/termapy/help/environment.md#vs-code-integrated-terminal) lists them and the keys that termapy gives in their place.

## Why not just use PuTTY?

PuTTY works. So do minicom, screen and CoolTerm. If they do what you need, use them. termapy adds these:

- **One folder for each device.** The config, scripts, plugins, logs and screenshots are together. Commit the folder, and your team has the same setup.
- **Scripts and tests.** A script replays a command file with one click. `/assert` checks a result. A `.pro` file runs send and expect tests with pass and fail.
- **Paste to run.** termapy runs each line of a pasted block. From a pasted session, it runs only the commands, not the replies.
- **Line-based.** termapy edits the line and sends it on Enter. So the device needs only a line buffer. [Why termapy is line-based](https://github.com/hucker/termapy/blob/main/docs/why-line-based.md) tells more.
- **Built for agents.** The MCP server gives an AI agent the device, with limits on what it can do to the host.
- **Logs and screenshots.** termapy logs each TUI session. Ctrl+S saves the screen as an SVG for a report.

The [feature comparison](https://github.com/hucker/termapy/blob/main/docs/comparison.md) compares termapy with RealTerm, CoolTerm, Tera Term, Docklight and HTerm.

<details>

<summary><strong>Who this is not for</strong> - save yourself some time</summary>

- **You need only a simple serial terminal.** If you type `AT`, see `OK` and are done, keep PuTTY, or `screen /dev/ttyUSB0 115200` on Linux and macOS.
- **You do not want Python on your machine.** termapy is a Python app. uv keeps the install apart from your system Python. If Python is a deal-breaker, try CoolTerm or RealTerm.
- **You want a mouse-driven GUI.** termapy has buttons and dialogs, but it is keyboard-first and runs in your terminal. For a native look, try Tera Term or Docklight.

</details>

## Feature status

termapy is in beta: everything not listed here is stable and ready for public testing. The parts below work and are in daily use. But they are still in development, and they may change in any release.

| Feature | Commands | Status |
| --- | --- | --- |
| MCP server | `/mcp` | preview |
| Device files | `/dev` | preview |
| Symbols | `/sym` | preview |
| Memory access | `/mem` | preview |
| ZMODEM transfer | `/xfer.zmodem` | prototype |
| Dev board starters | `/board` | prototype |
| Device-side firmware | `/firmware` | prototype |
| Sharing serial ports on the network | `termapy --serve` | prototype |

**Preview** works but may change in any release. **Prototype** is new and incomplete, and may change or be removed. The level shows in these places:

- `/help` states it on the page of the command.
- In a listing, `/help` puts the name in italics, with the level in its tooltip.
- The MCP catalog carries it.
- A prototype says so once a session, when it first runs.

## Security

termapy runs with your privileges, and does what you, or a connected MCP client, tell it. So point it at devices, profiles and MCP clients you trust.

- **An MCP server refuses host access by default, on its main routes.** It refuses files outside the config folder, environment variables and details of the machine, until a `TERMAPY_MCP_*` variable opens each one.
- **It opens only the ports that `TERMAPY_ALLOWED_PORTS` names.** A network socket also needs `TERMAPY_MCP_NET_EGRESS=1`.
- **Some limits have no variable.** An MCP client never gets a shell and never renames or deletes a file. It never writes into `plugin/` or `viz/`, and never changes a file outside the config's folder. It never sets a command that your own sessions run at connect.
- **These limits apply to termapy's own commands.** A client that can write files some other way is outside them.
- **The MCP server is a preview, with known gaps.** So the MCP client's own permissions are the real boundary. [What an MCP client can and can't reach](https://github.com/hucker/termapy/blob/main/src/termapy/help/mcp-server.md#what-an-mcp-client-can-and-cant-reach) lists each limit and its variable.
- **`termapy --web` and `termapy --serve` have no login.** On a network address, anyone who can reach it can use the device. On `localhost`, only this machine can. See [Environment](https://github.com/hucker/termapy/blob/main/src/termapy/help/environment.md#taking-capabilities-away-termapy_withhold) and [Network ports](https://github.com/hucker/termapy/blob/main/src/termapy/help/network-ports.md#sharing-this-machines-ports).
- **termapy makes one web request on its own.** At most once a week, and never in the first week of a new install, the TUI asks pypi.org for the newest version. [The update check](https://github.com/hucker/termapy/blob/main/src/termapy/help/installation.md#the-update-check) says what it sends and how to turn it off.

## More, when you need it

Each of these is there when you need it, and otherwise out of the way:

- `/help` folds them under the terminal commands, and `/help.more` opens them all.
- The palette never lists them.
- The MCP catalog carries them all.

| Group | What it does | Page |
| --- | --- | --- |
| Protocol testing | `.pro` send/expect tests with pass/fail, the debug screen, packet visualizers, format specs that decode bytes into named columns | [Protocol testing](https://github.com/hucker/termapy/blob/main/src/termapy/help/protocol-testing.md) |
| Serial tools and CRC | `/proto.send` raw hex and text, hex display, every CRC in the reveng catalog (verified against its check value), code generation in eleven languages, identifying a CRC from a captured packet | [Serial tools](https://github.com/hucker/termapy/blob/main/src/termapy/help/serial-tools.md) |
| Symbols | `/sym.import` turns an ELF or a linker map into names, sizes and C types, so memory commands take a variable's name | [Symbols](https://github.com/hucker/termapy/blob/main/src/termapy/help/symbols.md) |
| Devices | A vendor's CMSIS-SVD becomes a device file: every register with its bit fields, placed per board | [Devices](https://github.com/hucker/termapy/blob/main/src/termapy/help/devices.md) |
| Memory | `/mem.*` reads and writes a target by name or address, typed, with the silicon's hazards respected | [Memory](https://github.com/hucker/termapy/blob/main/src/termapy/help/memory.md) |
| Firmware and JSON | The device-side kit: a command monitor, the MEM wire spec and JSON replies for C and MicroPython | [Firmware](https://github.com/hucker/termapy/blob/main/src/termapy/help/firmware.md), [JSON integration](https://github.com/hucker/termapy/blob/main/src/termapy/help/firmware-json.md) |
| Dev boards | A starter project for the Raspberry Pi Pico and the ESP32-S3: device code, a config and a profile on day one | [Dev boards](https://github.com/hucker/termapy/blob/main/src/termapy/help/boards.md) |
| File transfer | XMODEM, YMODEM and ZMODEM send and receive from the prompt | [File transfer](https://github.com/hucker/termapy/blob/main/src/termapy/help/file-transfer.md) |
| Network ports | Open a serial port on another machine over RFC 2217 or TCP, type and test it in the port dialog, or share this machine's ports with `termapy --serve` | [Network ports](https://github.com/hucker/termapy/blob/main/src/termapy/help/network-ports.md) |
| Plugins | Add a command by dropping a `.py` file in a folder; every built-in is one | [Writing plugins](https://github.com/hucker/termapy/blob/main/src/termapy/help/writing-plugins.md) |
| MCP server | Drive termapy from an LLM through a conservative, sandboxed tool surface | [MCP server](https://github.com/hucker/termapy/blob/main/src/termapy/help/mcp-server.md) |

## Found a bug?

Please [open a bug report](https://github.com/hucker/termapy/issues/new?template=bug_report.yml), even a short one. A failed install or first connection counts. The most useful facts are:

- the steps
- what `termapy --version` prints
- whether it also happens with `termapy --demo`

If termapy showed an error, `/log.diag.dump` prints its diagnostic log. The log holds the command line and any traceback, and no device traffic.

<details>
<summary><strong>Portability</strong></summary>

termapy is developed on Windows, and fully supported on Windows, macOS and Linux. [Environment and compatibility](https://github.com/hucker/termapy/blob/main/src/termapy/help/environment.md) lists the quirks of each. GitHub Actions runs the full test suite, which includes the CLI gold-standard test, on each push to `main` and each pull request:

- on Ubuntu, with Python 3.11 through 3.15 and the free-threaded 3.14t and 3.15t
- on macOS and Windows, with Python 3.11 and 3.15

The author has not tested interactive use on Linux by hand. For how termapy works inside, see [ARCHITECTURE.md](https://github.com/hucker/termapy/blob/main/ARCHITECTURE.md).

</details>

<details>
<summary><strong>Test coverage</strong> - 9864 tests</summary>

Run the full suite with `uv run pytest`. `release_prep` refreshes the count above at each release. The coverage badge at the top is live from Codecov, and CI measures it on each push to `main`.

The tests cover termapy's own work: dispatch, the serial engine, the CLI, plugins, capture and the protocol tools. Pilot tests drive the TUI and each dialog headless. CRC code generation is tested in the [crcglot](https://github.com/hucker/crcglot) suite. termapy tests only that its commands reach crcglot and get output.

The coverage figure leaves out two parts: the `builtins/` package's top level, which its commands test, and the third-party code in `vendor/`. `app.py` and `dialogs/` are counted.

</details>

<details>
<summary><strong>Continuous integration</strong> - GitHub Actions</summary>

All tests run automatically on push to `main` and on pull requests via GitHub Actions.

| Job          | What it does                                                                                      |
| ------------ | ------------------------------------------------------------------------------------------------- |
| **test**     | Runs `pytest` on Ubuntu across Python 3.11, 3.12, 3.13, 3.14 and 3.15 and the free-threaded 3.14t and 3.15t, and on macOS and Windows across 3.11 and 3.15; the timing tests then run alone, on Ubuntu |
| **coverage** | Runs `pytest --cov` on Python 3.14 (Ubuntu) and uploads to [Codecov](https://codecov.io/gh/hucker/termapy) |
| **audit**    | Audits `uv.lock` with `pip-audit` (every extra and group; `scripts/audit_lock.py`)               |

The CI badge at the top of this README reflects the current status of the test workflow. For the full configuration, see [`.github/workflows/tests.yml`](https://github.com/hucker/termapy/blob/main/.github/workflows/tests.yml).

</details>

---

Built with heavy use of Claude. For how that worked out, see [On AI assistance](https://github.com/hucker/termapy/blob/main/src/termapy/help/on-ai-assistance.md).
