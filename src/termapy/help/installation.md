# Installation

Install, upgrade, and uninstall for each package manager.
We strongly recommend [uv](https://docs.astral.sh/uv/); pip works but
installs into whichever Python interpreter you run it with.

⚠️ **Exit any running termapy before upgrading.**  The running program
holds its own binary open, so the package manager can't replace the
files cleanly.  On Windows the upgrade will fail outright with a
file-in-use error.  On macOS and Linux the upgrade command will
usually succeed, but you'll keep running the old code in the live
process until you exit and relaunch -- confusing if you're expecting
a fix or feature from the new release.  Close every termapy window,
run the upgrade command, then relaunch.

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

The full-screen terminal asks pypi.org whether a newer termapy is out,
and shows the **Update** button when there is one.  It is the only web
request termapy makes on its own:

- at most once in 7 days, a failed attempt included, and never in the
  first 7 days after you install;
- one request for termapy's public page, with `User-Agent: termapy`:
  no version, no identifier, nothing about your devices.  PyPI sees your
  network address, as it does when you install;
- only the version number and its date are read from the answer.  Nothing
  is downloaded or installed;
- if PyPI cannot be reached, or answers with something else, nothing
  shows on screen.  The diagnostic log gets one line that says why, and
  the next try is a week later.

To turn it off, run `/app.config.edit` and set `update_check` to `false`
in the file it opens:

```json
{
    "update_check": false
}
```

It takes effect the next time termapy starts, in every project on this
machine.  To set it on many machines, write that file before termapy
first runs; `/app.config` prints its path.  A file termapy cannot read
counts as off.  `/app.ver.info` says whether the check is on.

`/app.ver.latest` and `/app.ver.info` ask PyPI when you run them,
whatever the setting says.

## What `[all]` includes

`[all]` is a catch-all that bundles every optional extra so you don't
have to think about it.  Lazy imports inside termapy mean unused deps
cost nothing at runtime: TUI/CLI users never load pydantic, and `--mcp`
users never load Textual.  The only tradeoff is disk footprint --
`[all]` adds ~16 MB (almost all of it the `[mcp]` extra) on top of the base install -- which is rounding
error on any modern dev machine.

## Slim installs

If you specifically need a smaller footprint (embedded targets, slim
containers, paranoid security review), pick individual extras:

| Want                         | Install                       |
|------------------------------|-------------------------------|
| TUI + CLI only               | `pip install termapy`         |
| TUI + CLI + MCP server       | `pip install "termapy[mcp]"`  |
| TUI + CLI + web mode         | `pip install "termapy[web]"`  |
| TUI + CLI + PNG screenshots  | `pip install "termapy[png]"`  |
| Everything                   | `pip install "termapy[all]"`  |

`--mcp` requires the `[mcp]` extra (or `[all]`) and exits with an
install hint if it's missing.  Same for `--web` and `[web]`.  Without
`[png]`, `/ss.png` answers with the same kind of hint and the SVG and
text screenshots work as before.

## Desktop launcher

Termapy can create a per-config desktop / menu icon so non-CLI users
can double-click into a terminal with the cfg preloaded.

### Two ways to add one

**Easiest -- tick the checkbox in the New Config dialog.**
When you create a config via Quick Setup, check **Add a desktop /
menu launcher for this config** before clicking **Connect**.  The
launcher is created right after the cfg is saved.

**From the REPL -- type `/cfg.icon`.** Works for any cfg already on
disk; load the cfg first, then run the command.  Same outcome as the
checkbox.

### Where the launcher lands

| Platform | Result |
| --- | --- |
| Windows | `.lnk` on the Desktop (target: `cmd /k <python> -m termapy "<cfg>"`) |
| macOS | `~/Applications/<title>.app` (opens Terminal.app) |
| Linux | `~/.local/share/applications/termapy-<name>.desktop` |

### Sub-commands

- `/cfg.icon --force` -- overwrite an existing launcher
- `/cfg.icon.remove` -- delete the launcher for the current cfg
- `/cfg.icon.list` -- enumerate every termapy launcher this OS sees
  (no cfg needs to be loaded)

The launcher embeds the absolute path to the cfg file, so rerun
`/cfg.icon` if you move the project.  Deleting a cfg (**Cfg picker →
Delete** or `/cfg.delete`) or renaming one also removes any matching
launcher, so no orphan icons are left behind.

### Quick demo (no hardware needed)

```sh
termapy --demo                # launches the demo cfg
```

Then in the REPL:

```text
/cfg.icon          # creates the launcher
/cfg.icon.list     # lists every termapy launcher on this OS
/cfg.icon.remove   # deletes it
```

The launcher appears on your Desktop (Windows), in `~/Applications`
(macOS), or in your application menu (Linux).  Double-click it to
relaunch termapy with the demo cfg preloaded.

## Uninstall

```sh
uv tool uninstall termapy
```

Or, if installed with pip:

```sh
pip uninstall termapy
```
