# Environment and compatibility

termapy runs on Windows, macOS, and Linux. The core features behave the
same on every platform: serial I/O, the REPL, scripting, capture and
screenshots. But some terminal hosts add their own quirks, which are worth
knowing about.

This page collects the environment-specific tips in one place.

## Operating systems

### Windows

Fully supported. The standard install is `uv tool install termapy`.
Serial ports appear as `COM3`, `COM10` and so on. `termapy --ports` lists
the detected ports.

Known quirks:

- Some USB-serial drivers don't emit a stable USB serial number,
  especially generic CH340 clones. So the device's COM number can change
  after replug. To reduce the problem, put the SN in your config's
  `serial.port`: `"<SN>|COM3"`. See [Serial ports](ports.md) for the full
  grammar.
- `termapy --web` opens a browser-based TUI. In some configurations, the
  Windows firewall prompts for permission the first time.

### macOS

Fully supported. The standard install is `uv tool install termapy`.
Serial ports appear as `/dev/cu.usbserial-*` or similar.

Known quirks:

- The OS exposes both `/dev/tty.*` and `/dev/cu.*` per device. termapy
  defaults to `cu.*`, which opens without blocking. That is what you want
  for interactive use.
- Alt-key bindings depend on the terminal's Option-key handling. See the
  [Alt bindings](#alt-key-fallbacks) section below.

### Linux

Fully supported.  Serial ports appear as `/dev/ttyUSB*`, `/dev/ttyACM*`,
or `/dev/ttyS*`.

Known quirks:

- Access to `/dev/tty*` typically requires membership in the `dialout`
  group, or `uucp` on some distros. To join `dialout`, run
  `sudo usermod -aG dialout $USER`. Then log out and back in. This is a
  general serial-on-Linux gotcha, not one specific to termapy.
- Some terminals, especially older ones, don't emit mouse events or don't
  support 24-bit color. The loss is cosmetic only.

## Terminal emulators

termapy is built on Textual, so it inherits Textual's terminal
compatibility. Most modern terminals work out of the box. A few have
specific quirks.

### Fully tested

- Windows Terminal (recommended on Windows)
- iTerm2 (macOS)
- Terminal.app (macOS)
- GNOME Terminal (Linux)
- Konsole (Linux)
- Alacritty
- WezTerm
- Kitty

### Works with minor caveats

- **VS Code integrated terminal** — see the dedicated section below
- **tmux / screen** — works; some clear-screen edge cases in older
  versions
- **PowerShell ISE** — limited; use PowerShell 7+ in Windows Terminal
  instead
- **cmd.exe** — works but ANSI color support is minimal; prefer
  Windows Terminal

### Known not to work well

- **serial-to-another-system SSH sessions through Windows Telnet** —
  use PuTTY, Windows Terminal SSH, or WSL instead
- **Very old GNOME VTE (pre-0.62)** — missing true-color support

## VS Code integrated terminal

The VS Code integrated terminal is the single most common source of
"why doesn't my TUI act like it does in other terminals" questions. It
has two distinct issues:

### Text selection

The TUI captures mouse events, so the terminal's own click-and-drag
selection does not work while termapy has focus. It does not need to. To
select, drag across the output window. **Ctrl+C** then copies the
selection through the terminal's OSC 52 channel. See **Copying text** on
the Toolbar page. With nothing selected, **Ctrl+C** goes to the device
instead.

If the copy does nothing, the terminal does not relay OSC 52. In that
case, bypass the TUI's mouse capture with the terminal's own selection:

1. Hold **Alt+Shift** and drag to select.
2. While still holding the left mouse button, **right-click** to copy
   the selection.

Native terminals (Windows Terminal, iTerm2, most Linux terminals)
usually accept plain **Shift+click** for the same bypass.  If your
terminal keeps **Shift+PageUp** and **Shift+PageDown** for its own
scrollback, keyboard selection still works with **Shift** and the
arrow keys. For the whole session, the config's log file holds
everything. `Ctrl+S` saves an SVG image of the screen, and `Ctrl+T` saves
the output pane's whole text.

### Ctrl-key capture (Windows + Linux)

On Windows and Linux, VS Code's integrated terminal captures these keys
before they reach the shell:

- `Ctrl+P` (Quick Open)
- `Ctrl+S` (Save)
- `Ctrl+T` (Go to Symbol in Workspace)
- `Ctrl+F` (the terminal's own find)

So inside termapy, those shortcuts never fire unless you rebind them in
VS Code.

**macOS VS Code** uses `Cmd+*` for those shortcuts, so `Ctrl+*`
passes through normally there. No fallback is needed.

#### Alt-key fallbacks

termapy binds an **Alt+\*** alternate for each captured key, on every
platform:

| Action          | Primary | Alt fallback |
| --------------- | ------- | ------------ |
| Quit            | Ctrl+Q  | Alt+Q        |
| Save SVG        | Ctrl+S  | Alt+S        |
| Save text       | Ctrl+T  | Alt+T        |
| Command palette | Ctrl+P  | Alt+P        |
| Find (config editor) | Ctrl+F | Alt+F   |

VS Code rarely captures Alt-key combos, so the fallbacks survive.
When termapy starts inside VS Code's terminal, a green banner at the top
of the output names these keys on Windows and Linux. On every OS it also
names the tab title setting and the files that a click opens in VS Code
(`vscode_file_types` in [Configuration](config.md)).

#### Releasing the Ctrl keys (optional)

If you'd rather keep your `Ctrl+*` muscle memory, release the keys when
the terminal has focus. To do so, edit your VS Code `keybindings.json`:

```json
[
  {
    "key": "ctrl+p",
    "command": "-workbench.action.quickOpen",
    "when": "terminalFocus"
  },
  {
    "key": "ctrl+s",
    "command": "-workbench.action.files.save",
    "when": "terminalFocus"
  },
  {
    "key": "ctrl+t",
    "command": "-workbench.action.showAllSymbols",
    "when": "terminalFocus"
  },
  {
    "key": "ctrl+f",
    "command": "-workbench.action.terminal.focusFind",
    "when": "terminalFocus"
  }
]
```

The `-` prefix unbinds the command *only* when the terminal has focus.
Clicking into an editor tab restores VS Code's default behavior.

## macOS Alt-key behavior

On macOS, the **Option** key sits where Alt would be on a Windows
keyboard. It behaves one of two ways, depending on your terminal's
settings:

- **"Option as Meta"**: Option sends `ESC+<key>`, which Textual
  interprets as an `alt+<key>` binding.  Termapy's Alt fallbacks
  work.
- **"Option as Option"** (default in some terminals): Option
  produces special characters (π, ß, ¬, etc.).  Alt bindings don't
  fire.

Configuration path per terminal:

- **iTerm2**: Profiles → Keys → "Left Option key: **Esc+**"
- **Terminal.app**: Profiles → Keyboard → "Use Option as Meta key"
- **Alacritty / Kitty / WezTerm**: check the terminal's docs. Most
  default to a Meta behavior that works.

On a Mac, the default Ctrl+\* bindings all pass through anyway, so you
rarely *need* the Alt fallbacks. Change this setting only if you're
regularly pairing with Windows/Linux muscle memory.

## KVM and cross-platform keyboards

If you use a KVM switch with a single keyboard across Mac + Windows,
the physical keys don't map where macOS expects them.  The classic
example: a Windows keyboard on a Mac places "Alt" where macOS expects
"Command" and vice versa.

Your keyboard says:    `| Ctrl | Win | Alt | Space | ... |`

macOS sees:            `| Ctrl | Alt | Cmd | Space | ... |`

So when you press what your keyboard labels "Alt" + P, macOS actually
gets Cmd+P. VS Code captures Cmd+P, which is exactly the thing we're
trying to avoid.

The clean fix is per-keyboard modifier remapping:

1. System Settings → Keyboard → Keyboard Shortcuts → **Modifier Keys**
2. Pick the external keyboard (not "MacBook internal") from the
   dropdown
3. Swap `Option (⌥)` and `Command (⌘)`

Your MacBook's internal keyboard keeps the Mac layout. The Windows
keyboard behaves like a Windows keyboard. termapy's Alt fallbacks then
fire where you expect.

For more surgical control (e.g. per-app remaps), use
[Karabiner-Elements](https://karabiner-elements.pqrs.org/).

## Remote and non-interactive environments

### SSH

termapy runs fine over SSH. Make sure the remote terminal type is set.
`TERM=xterm-256color` is a good default. All mouse and color features
work if the local terminal supports them and SSH forwards escape codes
verbatim.

Over SSH without X11 forwarding, there is no desktop to open a file or
folder on. So termapy disables the commands that would: `/edit`,
`/help.open` and the picker's folder button. What can show in the
terminal does:

- A click on a file prints it in the log window. This works for a
  capture, a file in `/cfg.info`'s tree and a log in `/log.list`.
- The **Log** button and bare `/log` print the log's newest lines.
- **SS** and **Cap** (bare `/ss`, `/cap`) list their folders.
- `/help.page` prints a help page as text.

termapy guesses this from `SSH_CONNECTION` / `SSH_TTY` and `DISPLAY` /
`WAYLAND_DISPLAY`. The guess can be wrong, for example under mosh, tmux
inside SSH or WSLg. To override it, set `TERMAPY_GUI` to any boolean
token (`1`, `0`, `on`, `off`, ...).

### Browser (`termapy --web`)

In a browser tab, the TUI is the same app without the terminal it runs
in. So `/app.cli` and `/app.vt100` have nothing to switch to.

`termapy --web` serves on this machine, on `localhost`. There, the browser
is on the desktop the TUI runs on. So `/help.open`, the `.show` and
`.explore` commands and the pickers' folder links open things here, as on
a terminal.

On a network address (`--web 192.168.1.50`), a remote viewer cannot see
this desktop. So termapy disables those, as over SSH. If the viewer is
sitting at this desktop after all, set `TERMAPY_GUI=1` in the server's
shell.

A remote viewer also reaches the port with no login. So the session keeps
its files inside the config folder, as an MCP server does. It refuses an
absolute path or `..` in a capture, a redirect or a load. To lift that
limit, set `TERMAPY_WEB_FS_UNCONFINED=1` in the server's shell.

The banner that `--web` prints lists what the session lacks. For a command
that needs any of it, `/help <command>` says so under AVAILABLE, in a WEB
column.

### Taking capabilities away (`TERMAPY_WITHHOLD`)

`TERMAPY_WITHHOLD` names capabilities the session does not get, separated
by commas or spaces. Set it in the shell termapy starts from. It is how a
`--web` session lets a remote viewer use the bench without changing it:

```sh
TERMAPY_WITHHOLD=edit_files,device_writes termapy --web 192.168.1.50
```

- `edit_files` is writing what a person authors: configs, scripts,
  protocols, device files, device code in `firmware/` and termapy's own
  settings. Without it, the editors stay shut and the pickers grey out
  Edit and New. termapy also refuses `/cfg.save`, `/firmware.copy`,
  `/board.update` and their kin. Captures, screenshots and logs are still
  written. They are what using a session makes.
- `device_writes` is changing the device: `/mem.write` and the other
  `/mem` writes, `/xfer.*.send`, and a command the device's profile marks
  `safety: destructive`. Device text that the profile does not know still
  goes through, because termapy cannot tell what it does.

You can name any capability that `/help capability` lists as a
frontend's, such as `manage_files`, `os_shell` and `env_access`. The list
only takes away: no name gives a session something its frontend lacks.
termapy refuses to start on a name it does not know, so a typo never
leaves a capability on. A refusal says `withheld by TERMAPY_WITHHOLD`, and
the `--web` banner lists what is withheld. The browser's own TUI processes
inherit the variable from the server's shell. The variable applies the
same way to the TUI, the CLI and an MCP server.

### WSL (Windows Subsystem for Linux)

Full support. By default, Windows does not expose serial ports to WSL 2.
For serial access, use `usbipd` or run termapy from native Windows.

### Containers

termapy runs in a container. Mount the serial device with
`--device /dev/ttyUSB0`. The Docker volume mount handles the /dev node.
If the container runs as root, as it does by default, group membership
isn't needed.

### CI / headless

`--check`, `--run`, and `-e`/`--exec` work without an attached TTY.
`--run` and `--exec` imply `--cli`. Don't use the TUI headlessly. It needs
a real terminal to render into.

## Reporting environment issues

If you hit something not documented here, the useful diagnostic
bundle is:

- OS + version
- Terminal emulator + version
- `termapy --version`
- `echo $TERM`
- `echo $TERM_PROGRAM` (empty on most terminals; `"vscode"` under
  VS Code; `"Apple_Terminal"` under Terminal.app; etc.)
- Screenshot of the misbehavior (`Ctrl+S` inside termapy saves an
  SVG that captures the exact render)
- The run's diagnostic log, `termapy_cfg/log/<date>_<time>-<pid>.log`.
  When there is no `termapy_cfg/`, it is in the app state folder's
  `log/`. `/log.diag` opens it, and `/log.diag.list` shows every
  diagnostic log. The run's log holds the command line and any traceback,
  with termapy's version before the first one. It holds no device traffic.

Most environment issues reduce to "terminal doesn't forward the key"
or "terminal doesn't support this escape sequence."  The diagnostic
bundle usually points straight at the culprit.
