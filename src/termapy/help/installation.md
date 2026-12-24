# Installation

This page shows how to install, upgrade and uninstall termapy. We recommend
[uv](https://docs.astral.sh/uv/). pip also works, but it installs termapy into
the Python interpreter that runs pip.

⚠️ **Close every termapy before you upgrade.** A running termapy holds its own
program files open, so the package manager cannot replace them cleanly:

- On Windows, the upgrade fails with a file-in-use error.
- On macOS and Linux, the upgrade usually succeeds. But a running termapy keeps
  the old code until you start it again. Until then, a fix or feature from the
  new release is not there.

To upgrade:

1. Close every termapy window.
2. Run the upgrade command for your package manager, below.
3. Start termapy again.

## uv (recommended)

Install:

```sh
uv tool install "termapy[all]"
```

Upgrade:

```sh
uv tool upgrade termapy
```

## pip

Install:

```sh
pip install "termapy[all]"
```

Upgrade:

```sh
pip install --upgrade "termapy[all]"
```

## The update check

The full-screen terminal asks pypi.org if a newer termapy is available. When
there is one, it shows the **Update** button. This check is the only web
request termapy makes on its own:

- It runs at most once in 7 days, a failed attempt included, and never in the
  first 7 days after you install.
- It sends one request for termapy's public page, with `User-Agent: termapy`.
  The request holds no version, no identifier and nothing about your devices.
  PyPI sees your network address, as it does when you install.
- termapy reads only the version number and its date from the answer. It
  downloads and installs nothing.
- If termapy cannot reach PyPI, or PyPI answers with something else, nothing
  shows on screen. termapy writes one line to the diagnostic log that says why,
  and tries again a week later.

To turn the check off, run `/app.config.edit`. In the file it opens, set
`update_check` to `false`:

```json
{
    "update_check": false
}
```

The change takes effect the next time termapy starts, in every project on this
machine. To turn the check off on many machines, write that file before
termapy first runs. `/app.config` prints its path. A file termapy cannot read
counts as off. `/app.ver.info` says whether the check is on.

`/app.ver.latest` and `/app.ver.info` ask PyPI when you run them, whatever the
setting says.

## What `[all]` includes

`[all]` installs every optional extra. An extra you do not use costs nothing at
run time. termapy loads a library only when it needs it: the TUI and CLI never
load pydantic, and `--mcp` never loads Textual. The cost is disk space. `[all]`
adds about 16 MB to the base install, almost all of it the `[mcp]` extra. On a
modern development machine, that is very little.

## Slim installs

If you need a smaller install, pick the extras one by one. This suits an
embedded target, a slim container or a strict security review:

| Want                         | Install                       |
|------------------------------|-------------------------------|
| TUI + CLI only               | `pip install termapy`         |
| TUI + CLI + MCP server       | `pip install "termapy[mcp]"`  |
| TUI + CLI + web mode         | `pip install "termapy[web]"`  |
| TUI + CLI + PNG screenshots  | `pip install "termapy[png]"`  |
| Everything                   | `pip install "termapy[all]"`  |

`--mcp` needs the `[mcp]` extra, or `[all]`. Without it, `--mcp` exits with a
hint that says what to install. `--web` and `[web]` work the same way. Without
`[png]`, `/ss.png` gives the same kind of hint, and the SVG and text
screenshots still work.

## Desktop launcher

termapy can make a desktop or menu icon for a config. Double-click the icon to
open termapy in a terminal with that config loaded, with no command line
needed.

### Two ways to add one

**Easiest: tick the checkbox in the New Config dialog.** When you make a config
with Quick Setup, check **Add a desktop / menu launcher for this config**
before you click **Create Config and Connect**. termapy makes the launcher
right after it saves the config.

**From the REPL: type `/cfg.icon`.** This works for any config already on disk.
First load the config. Then run `/cfg.icon`. The result is the same as the
checkbox.

### Where the launcher lands

| Platform | Result |
| --- | --- |
| Windows | `.lnk` on the Desktop (target: `cmd /k <python> -m termapy "<cfg>"`) |
| macOS | `~/Applications/<title>.app` (opens Terminal.app) |
| Linux | `~/.local/share/applications/termapy-<name>.desktop` |

### Sub-commands

- `/cfg.icon --force`: replace a launcher that already exists.
- `/cfg.icon.remove`: delete the launcher for the current config.
- `/cfg.icon.list`: list every termapy launcher on this computer. No config
  needs to be loaded.

The launcher holds the full path to the config file. If you move the project,
run `/cfg.icon` again. When you delete a config (**Cfg picker → Delete** or
`/cfg.delete`) or rename one, termapy also removes its launcher. So no orphan
icons stay behind.

### Quick demo (no hardware needed)

```sh
termapy --demo                # launches the demo cfg
```

Then type these in the REPL:

```text
/cfg.icon          # creates the launcher
/cfg.icon.list     # lists every termapy launcher on this OS
/cfg.icon.remove   # deletes it
```

The launcher appears on your Desktop (Windows), in `~/Applications` (macOS), or
in your application menu (Linux). Double-click it to start termapy with the
demo config loaded.

## Uninstall

```sh
uv tool uninstall termapy
```

If you installed with pip:

```sh
pip uninstall termapy
```
