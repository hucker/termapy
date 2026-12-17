# Environment and compatibility

Termapy runs on Windows, macOS, and Linux.  The core features (serial
I/O, REPL, scripting, capture, screenshots) behave the same on every
platform -- but some terminal hosts add their own quirks that are
worth knowing about.

This page collects the environment-specific tips in one place.

## Operating systems

### Windows

Fully supported.  Standard install via `uv tool install termapy`.
Serial ports appear as `COM3`, `COM10`, etc.  Detected ports are
listed with `termapy --ports`.

Known quirks:

- Some USB-serial drivers (especially generic CH340 clones) don't
  emit a stable USB serial number, so the device's COM number can
  change after replug.  Mitigate by putting the SN in your config's
  `serial.port`: `"<SN>|COM3"` — see [Serial ports](ports.md) for the full
  grammar.
- `termapy --web` opens a browser-based TUI; in some configurations
  the Windows firewall prompts for permission the first time.

### macOS

Fully supported.  Standard install via `uv tool install termapy`.
Serial ports appear as `/dev/cu.usbserial-*` or similar.

Known quirks:

- The OS exposes both `/dev/tty.*` and `/dev/cu.*` per device; termapy
  defaults to `cu.*` (non-blocking open), which is what you want for
  interactive use.
- Alt-key bindings depend on terminal's Option-key handling (see the
  [Alt bindings](#alt-key-fallbacks) section below).

### Linux

Fully supported.  Serial ports appear as `/dev/ttyUSB*`, `/dev/ttyACM*`,
or `/dev/ttyS*`.

Known quirks:

- Access to `/dev/tty*` typically requires membership in the `dialout`
  group (or `uucp` on some distros).  `sudo usermod -aG dialout $USER`
  then log out and back in.  This is a general serial-on-Linux gotcha,
  not termapy-specific.
- Some terminals (especially older ones) don't emit mouse events or
  don't support 24-bit color — cosmetic degradation only.

## Terminal emulators

Termapy is built on Textual, so it inherits Textual's terminal
compatibility.  Most modern terminals work out of the box; a few have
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
- **Powershell ISE** — limited; use PowerShell 7+ in Windows Terminal
  instead
- **cmd.exe** — works but ANSI color support is minimal; prefer
  Windows Terminal

### Known not to work well

- **serial-to-another-system SSH sessions through Windows Telnet** —
  use PuTTY, Windows Terminal SSH, or WSL instead
- **Very old GNOME VTE (pre-0.62)** — missing true-color support

## VS Code integrated terminal

The VS Code integrated terminal is the single most common source of
"why doesn't my TUI act like it does in other terminals" questions.
Two distinct issues:

### Text selection

The TUI captures mouse events, so the terminal's own click-and-drag
selection does not work while termapy has focus.  It does not need
to: drag across the output window to select, and **Ctrl+C** copies the
selection through the terminal's OSC 52 channel (see **Copying text**
on the Toolbar page).  With nothing selected, **Ctrl+C** goes to the
device instead.  If the copy does nothing, the terminal does not
relay OSC 52; then bypass the TUI's mouse capture and use the
terminal's own selection:

1. Hold **Alt+Shift** and drag to select.
2. While still holding the left mouse button, **right-click** to copy
   the selection.

Native terminals (Windows Terminal, iTerm2, most Linux terminals)
usually accept plain **Shift+click** for the same bypass.  If your
terminal keeps **Shift+PageUp** and **Shift+PageDown** for its own
scrollback, keyboard selection still works with **Shift** and the
arrow keys.  For the
whole session, the config's log file holds everything; `Ctrl+S`
saves an SVG image of the screen and `Ctrl+T` the output pane's
whole text.

### Ctrl-key capture (Windows + Linux)

VS Code's integrated terminal on Windows and Linux captures
`Ctrl+P` (Quick Open), `Ctrl+S` (Save), `Ctrl+T` (Go to Symbol in
Workspace) and `Ctrl+F` (the terminal's own find) before they reach the
shell.  Inside termapy that means those shortcuts never fire unless you
rebind them in VS Code.

**macOS VS Code** uses `Cmd+*` for those shortcuts, so `Ctrl+*`
passes through normally there -- no fallback needed.

#### Alt-key fallbacks

Termapy binds **Alt+\*** alternates for each captured key on every
platform:

| Action          | Primary | Alt fallback |
| --------------- | ------- | ------------ |
| Quit            | Ctrl+Q  | Alt+Q        |
| Save SVG        | Ctrl+S  | Alt+S        |
| Save text       | Ctrl+T  | Alt+T        |
| Command palette | Ctrl+P  | Alt+P        |
| Find (config editor) | Ctrl+F | Alt+F   |

VS Code rarely captures Alt-key combos, so the fallbacks survive.
When termapy starts inside VS Code's terminal on Windows or Linux,
a green banner appears at the top of the output reminding you.

#### Releasing the Ctrl keys (optional)

If you'd rather keep your `Ctrl+*` muscle memory, edit your VS Code
`keybindings.json` to release the keys when the terminal has focus:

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

On macOS, the **Option** key (physically where Alt would be on a
Windows keyboard) behaves one of two ways, depending on your
terminal's settings:

- **"Option as Meta"**: Option sends `ESC+<key>`, which Textual
  interprets as an `alt+<key>` binding.  Termapy's Alt fallbacks
  work.
- **"Option as Option"** (default in some terminals): Option
  produces special characters (π, ß, ¬, etc.).  Alt bindings don't
  fire.

Configuration path per terminal:

- **iTerm2**: Profiles → Keys → "Left Option key: **Esc+**"
- **Terminal.app**: Profiles → Keyboard → "Use Option as Meta key"
- **Alacritty / Kitty / WezTerm**: check the terminal's docs; most
  default to Meta behavior that works.

On Mac with the default Ctrl+\* bindings all passing through anyway,
you rarely *need* the Alt fallbacks.  Flip this only if you're
regularly pairing with Windows/Linux muscle memory.

## KVM and cross-platform keyboards

If you use a KVM switch with a single keyboard across Mac + Windows,
the physical keys don't map where macOS expects them.  The classic
example: a Windows keyboard on a Mac places "Alt" where macOS expects
"Command" and vice versa.

Your keyboard says:    `| Ctrl | Win | Alt | Space | ... |`

macOS sees:            `| Ctrl | Alt | Cmd | Space | ... |`

So pressing what your keyboard labels "Alt" + P actually sends Cmd+P
to macOS — which VS Code captures, exactly the thing we're trying to
avoid.

The clean fix is per-keyboard modifier remapping:

1. System Settings → Keyboard → Keyboard Shortcuts → **Modifier Keys**
2. Pick the external keyboard (not "MacBook internal") from the
   dropdown
3. Swap `Option (⌥)` and `Command (⌘)`

Your MacBook's internal keyboard keeps the Mac layout; the Windows
keyboard behaves like a Windows keyboard.  Termapy's Alt fallbacks
then fire where you expect.

For more surgical control (e.g. per-app remaps), use
[Karabiner-Elements](https://karabiner-elements.pqrs.org/).

## Remote and non-interactive environments

### SSH

Termapy runs fine over SSH.  Make sure the remote terminal type is
set (`TERM=xterm-256color` is a good default).  All mouse / color
features work as long as the local terminal supports them and SSH is
forwarding escape codes verbatim.

Over SSH without X11 forwarding there is no desktop to open a file or
folder on, so the commands that would (`/edit`, `/help.open`, the
picker's folder button) are disabled.  What can show in the terminal
does: a click on a file prints it in the log window (a capture, a file
in `/cfg.info`'s tree, a log in `/log.list`), the **Log** button and
bare `/log` print the log's newest lines, **SS** and **Cap** (bare
`/ss`, `/cap`) list their folders, and `/help.page` prints a help page
as text.
termapy guesses this from
`SSH_CONNECTION` / `SSH_TTY` and `DISPLAY` / `WAYLAND_DISPLAY`; when the
guess is wrong (mosh, tmux inside SSH, WSLg), set `TERMAPY_GUI` to any
boolean token (`1`, `0`, `on`, `off`, ...) to override it.

### Browser (`termapy --web`)

Served in a browser tab, the TUI is the same app without the terminal it
runs in, so `/app.cli` and `/app.vt100` have nothing to switch to.  Served on this
machine (`termapy --web`, which listens on `localhost`), the browser is on
the desktop the TUI runs on, so `/help.open`, the `.show` and `.explore`
commands and the pickers' folder links open things here as on a terminal.
Served on a network address (`--web 192.168.1.50`), a remote viewer cannot
see this desktop, so those are disabled as over SSH; `TERMAPY_GUI=1` in the
server's shell says the viewer is sitting at it after all.  A remote viewer
also reaches the port with no login, so the session keeps its files inside
the config folder as an MCP server does: an absolute path or `..` in a
capture, a redirect or a load is refused, and `TERMAPY_WEB_FS_UNCONFINED=1`
in the server's shell lifts that.  The banner `--web` prints lists what the
session lacks, and `/help <command>` says so under AVAILABLE, in a WEB
column, for a command that needs any of it.

### Taking capabilities away (`TERMAPY_WITHHOLD`)

`TERMAPY_WITHHOLD`, set in the shell termapy starts from, names
capabilities the session does not get, separated by commas or spaces.  It
is how a `--web` session lets a remote viewer use the bench without
changing it:

```sh
TERMAPY_WITHHOLD=edit_files,device_writes termapy --web 192.168.1.50
```

- `edit_files` is writing what a person authors: configs, scripts,
  protocols, device files, device code in `firmware/`, termapy's own
  settings.  Without it the editors stay shut, the pickers grey out Edit
  and New, and `/cfg.save`, `/firmware.copy`, `/board.update` and their
  kin are refused.  Captures, screenshots and logs are still written:
  they are what using a session makes.
- `device_writes` is changing the device: `/mem.write` and the other
  `/mem` writes, `/xfer.*.send`, and a command the device's profile marks
  `safety: destructive`.  Device text the profile does not know still goes
  through, since termapy cannot tell what it does.

Any capability `/help capability` lists as a frontend's can be named
(`manage_files`, `os_shell`, `env_access`, ...).  The list only takes
away: no name gives a session something its frontend lacks.  A name
termapy does not know refuses to start, so a typo never leaves a
capability on.  A refusal says `withheld by TERMAPY_WITHHOLD`, and the
`--web` banner lists what is withheld.  The browser's own TUI processes
inherit the variable from the server's shell, and it applies the same
way to the TUI, the CLI and an MCP server.

### WSL (Windows Subsystem for Linux)

Full support.  Serial ports aren't exposed from Windows to WSL 2 by
default -- use `usbipd` or run termapy from native Windows for serial
access.

### Containers

Termapy runs in a container.  Mount the serial device via
`--device /dev/ttyUSB0`.  The Docker volume mount handles the /dev
node; group membership isn't needed if the container runs as root
(which it does by default).

### CI / headless

`--check`, `--run`, and `-e`/`--exec` work without an attached TTY (`--run` and `--exec` imply `--cli`).  Don't use
the TUI headlessly — it needs a real terminal to render into.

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
- The run's diagnostic log (`/log.diag` opens it, `/log.diag.list`
  shows them all), `termapy_cfg/log/<date>_<time>-<pid>.log`
  (the app state folder's `log/` when there is no `termapy_cfg/`): it
  holds the command line and any traceback, with termapy's version
  before the first one, and no device traffic

Most environment issues reduce to "terminal doesn't forward the key"
or "terminal doesn't support this escape sequence."  The diagnostic
bundle usually points straight at the culprit.
