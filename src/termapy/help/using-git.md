# Using with git

Termapy configs are self-contained folders. Add one to your project
repo, and the whole team shares the same serial setup. That setup
includes the scripts, the protocol files, the plugins and everything else.
termapy auto-generates a `.gitignore` in each config folder, so transient
data stays out of version control.

From your project root, launch termapy with the path to the config:

```text
termapy termapy_cfg/main_board/main_board.cfg
```

This takes you straight to the right config. A shell alias keeps it
short:

```text
alias mb="termapy termapy_cfg/main_board/main_board.cfg"
```

See [Getting Started](getting-started.md) for more launch options and
the folder layout.

## What gets committed

Termapy auto-generates a `.gitignore` in each config folder.
Items marked *ignored* stay local to each developer:

```text
termapy_cfg/
├── main_board/
│   ├── .gitignore              # auto-generated
│   ├── main_board.cfg
│   ├── main_board.log          # ignored
│   ├── main_board.history      # ignored
│   ├── ss/                     # ignored
│   ├── cap/                    # ignored
│   ├── prof/                   # ignored
│   ├── run/
│   ├── proto/
│   ├── viz/
│   ├── sym/                    # symbol table (/sym.import)
│   ├── dev/                    # the board's parts (/dev.import, /dev.use)
│   ├── lib/                    # this config's part library
│   └── plugin/
└── aux_board/
    ├── .gitignore              # auto-generated
    ├── aux_board.cfg
    ├── aux_board.log           # ignored
    ├── aux_board.history       # ignored
    ├── ss/                     # ignored
    ├── cap/                    # ignored
    ├── prof/                   # ignored
    ├── run/
    ├── proto/
    ├── viz/
    └── plugin/
```

Data folders appear on first use, so a fresh config has none of them
yet. The `.gitignore` names `ss/`, `cap/` and `prof/` up front, so they
stay local from the moment they appear. `lib/` is committed on
purpose: a config folder that carries its own parts resolves its `dev/`
references on any machine (see [Devices](devices.md)).

## Environment variables

COM port names differ between machines (`COM4` on one, `COM7` on
another, `/dev/ttyUSB0` on Linux). Use an environment variable with
a fallback default so the same config works on every checkout:

```json
{
    "serial": {"port": "$(env.MAIN_PORT|COM4)", "baud_rate": 115200},
    "default_ui": "$(env.TERMAPY_UI|tui)"
}
```

Each developer sets `MAIN_PORT` on their machine. When the variable is
not set, termapy uses the `|COM4` fallback. The checked-in config keeps
the raw template. Expansion happens in memory at load time, so the file
in your repo always has `$(env.MAIN_PORT|COM4)`. The fallback is
optional, and really only useful on machines that might have a default
port. If you don't need a fallback, use `$(env.MAIN_PORT)`.

Use any variable name that fits your project. If you have multiple
boards, use descriptive names like `MAIN_PORT`, `DEBUG_PORT`, `AUX_PORT`,
etc.

The example above also sets the default UI mode from an environment
variable, with `tui` as the fallback. This technique works for any config
value, such as paths or flags. Document the expected variables for your
team. Consider providing a `.env` file or setup script to make it easy to
get started.

### Setting the variable

**Windows (permanent):**

```text
setx MAIN_PORT COM7
```

After `setx`, restart your terminal. `setx` does not affect the current
session.

**Windows (current session only):**

```text
set MAIN_PORT=COM7
```

**macOS / Linux (add to `~/.bashrc` or `~/.zshrc` to make permanent):**

```text
export MAIN_PORT=/dev/ttyUSB0
```

See [Variables](variables.md) for the full `$(env.NAME)` syntax and
related commands.

---
