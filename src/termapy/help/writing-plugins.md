# Writing plugins

Plugins are `.py` files that add REPL commands. When you drop a file into a
`plugin/` folder, it loads automatically. It needs no compilation, no
registration and no restart.

## Security model

Plugin auto-load runs arbitrary Python in-process. It has the same trust
shape as `conftest.py`, `direnv`, `Makefile`, `pip install setup.py`, or any
other tool that reads code from a directory. **Treat
`termapy_cfg/<name>/plugin/` and `termapy_cfg/plugin/` the same way
you treat those: don't point termapy at config folders you don't
trust.**

Every config load records what ran, in a table with one row per plugin file.
Each row gives the file's layer (`global` or the config's name) and what it
registered. The table sits beside the symbol and device files the config
loaded. It is in the session log, and on screen too when `quiet_start` is
off. `/cfg.loaded` shows it any time, and gives the same rows as JSON under
MCP. termapy always reports a plugin that fails to load on screen.

If you need a stronger guarantee, set the env var. For example, set it when
you run `--mcp` with an LLM driver, in CI, or against a freshly cloned
project repo:

```bash
# bash / zsh
export TERMAPY_TRUSTED_PLUGINS_ONLY=1

# PowerShell
$env:TERMAPY_TRUSTED_PLUGINS_ONLY = "1"
```

Any boolean token works in place of `1` (`on`, `true`, `yes`, ...). With a
value outside that vocabulary, termapy refuses to start and names the
variable.

With that flag set, termapy skips **both** filesystem plugin discovery
passes: global `termapy_cfg/plugin/` and per-config
`termapy_cfg/<name>/plugin/`. It skips them in every frontend: the TUI, the
CLI and the MCP server alike. A plugin file saved while termapy runs never
loads either. Only built-in commands load: the ones shipped
inside the wheel, in `site-packages`. The trust boundary collapses to "your
Python environment," which is the boundary every other Python tool already
uses.

This flag lives in the environment, **not** in the config file. A hostile
config cannot disable its own gate.

A second related gate is `TERMAPY_OS_CMD_ENABLED`. When it is truthy, `/os`
may spawn shell commands. It lives in the environment too, for the same
reason.

## Quick start: copy and modify

The fastest way to write a plugin is to copy an existing one:

1. Copy `probe.py` from the demo plugins folder
2. Rename it to `your_plugin.py`
3. Change the command name, help text, and handler logic
4. Drop it into `termapy_cfg/plugin/` (all configs) or `termapy_cfg/<config>/plugin/` (one config)

Or start from the smallest plugin there is. It needs no class to subclass
and no registration:

```python
# hello.py - drop into termapy_cfg/plugin/ or termapy_cfg/<config>/plugin/
from termapy.plugins import CmdResult, Command, PluginContext


def _handler(ctx: PluginContext, args: str) -> CmdResult:
    name = args.strip() or "world"
    ctx.io.result(f"Hello, {name}!")
    return CmdResult.ok(value=name)


# ── COMMAND (must be at end of file) ──────────────────────────────────────────
COMMAND = Command(
    name="hello",
    args="{name}",  # {braces} = optional, <angle> = required, "" = no args
    help="Say hello.",
    handler=_handler,
)
```

## How plugins work

A config becomes current at startup and on every `/cfg.load`, in the TUI,
the CLI and the MCP server alike. Each time, termapy scans the `plugin/`
folders for `.py` files. It scans the global folder first, then the config's
own. A plugin in the config's folder overrides a global one with the same
name. A switch drops the
previous config's plugins, transforms, hooks and converters before the new
ones load. A folder plugin can never take the name of one of the app's own
commands. termapy skips it with a warning instead. A load also empties every
`ctx.ns()` namespace, so a plugin's session state goes there and needs
nothing more. `on_config_load` is for what a cleared dict cannot do, such as
closing a file or telling a widget.

### Saving a plugin reloads it

You do not need to restart termapy after you edit a plugin. When you save,
add or delete a file in a `plugin/` folder, the next line you type, click,
paste or send over MCP loads the folders again before it runs. A line says
what changed:

```text
Reloaded plugins: probe.py (demo, changed)
```

A script, a paste or a command that is running finishes on the code it
started with. The reload waits for it, so one line or one script never
mixes two versions of a plugin. A file with an error prints its
`Plugin error:` line, and its command is gone until you save a fix.

A reload is not a config load. Each folder plugin's `on_config_load` hook
runs again, and `ctx.ns()` keeps its contents. Work that a plugin started in
the background, such as a timer, runs the old code until it ends. termapy's
own built-in commands never reload.

To load the plugins on request, run `/plugin.reload`. It loads every file
again, changed or not, and lists what each one registered. Its CHANGE
column says what changed since the config loaded or since you last ran
it: `new`, `changed` or `removed`. A new or changed file's row is green,
and a removed file's row is dim. It also works inside a script, so a
`.run` test can edit a plugin and then try it. A file that fails to load
fails the command.

A line that answers in JSON (`--json`) puts the `Reloaded plugins:` line in
its envelope's `output_lines`, so the envelope stays the whole answer.

termapy imports each file and checks it for a `COMMAND` object at module
level. If it finds one, it registers that command in the REPL. Users can then
run it by typing its name with the command prefix (e.g. `/hello`).

The `COMMAND` object tells `termapy`:

- **name:** what the user types to invoke it (`/name`)
- **args:** the argument syntax shown in `/help` (`{optional}` or `<required>`)
- **help:** one-line description shown in `/help`
- **handler:** the Python function to call when the command runs

## The handler function

The handler is where your plugin logic lives. termapy calls it whenever a
user types your command in the REPL input, or a `.run` script contains your
command. The handler receives two arguments:

- **ctx** (PluginContext): your interface to the terminal, serial port,
  config, and filesystem. This is the only API your plugin needs.
- **args** (str): everything the user typed after the command name.
  For `/hello world`, args is `"world"`. For `/hello`, args is `""`.

The handler can do anything: print output, send commands to the serial
device, read responses, write files, or chain other REPL commands.

## Plugin file structure

A minimal plugin:

```python
from termapy.plugins import CmdResult, Command, PluginContext


def _handler(ctx: PluginContext, args: str) -> CmdResult:
    """Called when the user types /hello."""
    name = args.strip() or "world"
    ctx.io.result(f"Hello, {name}!")
    return CmdResult.ok(value=f"Hello, {name}!")


# ── COMMAND (must be at end of file) ──────────────────────────────────────────
COMMAND = Command(
    name="hello",
    args="{name}",  # {braces} = optional, <angle> = required
    help="Say hello.",
    handler=_handler,
    group="terminal",  # where /help shows it; see below
)
```

Define the `COMMAND` object after all the functions it references.
`Termapy` looks for this specific name.

## Where `/help` shows it: `group=`

`/help` lays its landscape out from the commands themselves. It prints the
`terminal` group in full. Every other group folds to one clickable row that
names what it holds. So a first session reads a dozen rows instead of every
command termapy has.

```python
COMMAND = Command(
    name="spin",
    help="Spin the motor.",
    handler=_handler,
    group="motor",  # your own group: it gets a folded row of its own
)
```

The built-ins use `terminal`, `protocol`, `devices`, `advanced` and
`plugins`. Reach for those names first, so related commands land together.
They are **not** a permitted list. If you declare a group of your own, it
becomes its own row. If you declare `terminal`, your command sits among the
built-ins there. Nothing about where a command came from decides where it
appears, and no group name is reserved.

At load, termapy checks only the name's shape: one lowercase word of
letters, digits, `-` and `_`. So a typo shows up as a lonely one-command row,
rather than stopping the load. A command that declares no group sits in the
terminal list with the everyday commands. To fold it into a group's row,
declare that group.

Declare it on the ROOT command only. Subcommands inherit it, so `/tool.list`
cannot leave `/tool`'s group. Folding is display only: a folded command still
dispatches, still completes and still answers `/help <name>`. You reach a
group through `/help.group <name>`, never a bare `/help <name>`. So a group
can never shadow a command or a help page.

Name the handler `_handler`, and a subcommand's handler `_handler_<sub>`
(`_handler_list` for `/tool.list`, `_handler_crc_calc` for
`/proto.crc.calc`). Every built-in, demo and example plugin follows that
shape, and termapy's own test suite enforces it on them. So a new command is
a copy of any existing one.

A command is not the only thing a plugin file can export. Any of these
makes the file a plugin, and one file may export several:

| Export | What it adds |
|---|---|
| `COMMAND` | A REPL command (this page) |
| `TRANSFORM` | A rewriter for REPL or serial input, `(ctx, text) -> text` |
| `DIRECTIVE` | A pre-dispatch line rewriter |
| `on_app_start` / `on_config_load` / ... | Lifecycle hooks (`on_app_prestart` is for built-ins: a folder plugin loads after it fires, so its copy is skipped with a warning) |
| `FORMAT` + `DESCRIPTION` + `DETECT` + `convert` | A linker-map converter for `/sym.import` (see [symbols.md](symbols.md)) |

termapy skips a file that exports none of them, with a warning.

## The PluginContext shape

The `ctx` object is a thin shell over **five handles**: four capability
domains, plus `internal`, the engine and host services. Beside them are a few
plain fields (`cfg`, `config_path`, `prefix`) and universal methods
(`dispatch`, `ns`, `arg`, `flag`, `wait_for_match`):

```python
def _handler(ctx: PluginContext, args: str) -> CmdResult:
    if not ctx.cfg.get("encoding"):  # plain config (read-only)
        ...
    ctx.io.result("Hello", "green")  # final answer (quiet+)
    ctx.io.output("detail line")  # detail (normal+); a list is CmdResult.table
    ctx.io.status("loading...")  # progress chatter (verbose only)

    with ctx.serial.io():  # claim serial for sync read
        ctx.serial.write(b"AT\r")
        resp = ctx.serial.read_raw()

    # termapy.folders: a data folder appears on the first write
    folder = ensure_folder(ctx.fs.folder(CAP))
    ctx.fs.open_file(folder / "out.csv")  # open in system viewer

    ctx.ui.confirm("Sure?")  # TUI-only dialog (gated)

    ctx.dispatch(f"{ctx.prefix}var.set X 5")  # run a line as typed
    ns = ctx.ns("my_plugin")  # session-scoped storage (a dict)
    ns["counter"] = ns.get("counter", 0) + 1
    ctx.io.output(f"Usage: {ctx.prefix}foo")  # active REPL prefix (from cfg)

    return CmdResult.ok(value=...)
```

The five handles:

- `ctx.io` -- write to user (terminal, log, fallback notifications)
- `ctx.serial` -- connect/disconnect, read/write the serial port, observe bytes
- `ctx.fs` -- per-config directories and file opening
- `ctx.ui` -- TUI-only operations (dialogs, screenshots); raises in CLI
- `ctx.internal` -- the engine and host services (the command table, config apply, scripts, capture, the editor); the built-ins use it freely, and so may yours

### Capability gating

Some handle methods are gated on `CapabilitySet` flags. A call to a gated
method without the capability declared raises `MissingCapability`. The
dispatcher converts that to `CmdResult.fail`. To fix it, declare what your
command needs:

```python
COMMAND = Command(
    name="ask",
    help="Prompt user.",
    needs=CapabilitySet(confirm_dialog=True),  # refuse to dispatch in CLI
    handler=_handler,
)
```

The dispatcher refuses to run a handler whose `needs` aren't satisfied. So
most capability mismatches fail loudly *before* the handler runs.
`/help capability` lists the vocabulary, and `/help <capability>` names the
commands declaring one.

Gated methods today:

- `ctx.fs.open_file` and `ctx.fs.reveal_file` -- require `gui_apps`.
  Otherwise, the desktop's opener would succeed on a machine the user cannot
  see (SSH without X11, a TUI served in a browser).
- `ctx.internal.edit_file` -- requires `file_editor` (and the system
  editor it falls back to, `gui_apps`)
- `ctx.ui.confirm` -- requires `confirm_dialog` (implies `block_until`)
- `ctx.ui.export_screenshot` -- requires `screen_capture` (no fallback)
- `ctx.wait_for_match` -- requires `block_until`

## Returning scriptable values

Every handler returns a `CmdResult`, on every path. Dispatch fails a handler
that returns anything else (`None` included), and names the command:

- `CmdResult.ok(value="...")` -- success, `value` is available to scripts
- `CmdResult.ok(value="")` -- success, no scriptable data (pure side-effect)
- `CmdResult.fail(msg="...")` -- failure with error message

**`value=` is required on `CmdResult.ok()`.** Pass the data your command
produces (a path, a count, a parsed response, a toggle state). For pure
side-effect commands (`/cls`, `/exit`), pass `value=""` explicitly. That
makes the "no scriptable data" intent visible at the call site.

**Paths auto-resolve to absolute strings.** If `value` is a `pathlib.Path`,
the constructor calls `str(path.resolve())` for you. So a handler can write
`CmdResult.ok(value=path)` directly, with no manual `str()` / `.resolve()`
boilerplate.

Scripts run in quiet mode (or via `$(VAR) <- /cmd`) read the `value` field.
The type checker catches missing-`value=` calls, so a "I forgot" gap can't
ship silently.

**`data=` is the optional structured twin of `value`.** Agent consumers
(the MCP server, `--json`) read it as real JSON: a dict, list, or number,
never a prose string. Most commands don't need it; listings and info
commands benefit most. `value` stays one scalar a script captures. So an
answer with several facts puts them in `data`, and picks one for `value`.
For example, the demo's `/traffic.count` answers the reply's byte count as
`value`, and `{"tx_bytes": 8, "rx_bytes": 5}` as `data`. Sometimes no fact
leads, as on a page of independent settings (`/term.info`). Then `value` is
`None`, and a capture (`$(X) <- /cmd`) keeps the page instead. `value` is
never a `key=value` summary of the data.

**A list returns `CmdResult.table`.** Build records of raw values, and
declare the columns. The records become `data`, and their count the `value`.
termapy prints the table (title with count, header, dash row, rows), unless
the caller wants data (`--json`, `/term.request`, MCP). The handler renders
nothing, and never asks which of the two is reading:

```python
from termapy.plugins import CmdResult, Column

_COLUMNS = (
    Column("NAME", lambda record: record["name"]),
    Column("TEMP", lambda record: f"{record['temp_c']:.1f}", right=True),
)


def _handler(ctx: PluginContext, args: str) -> CmdResult:
    records = [{"name": name, "temp_c": read_temp(name)} for name in sensors()]
    return CmdResult.table("Sensors", "sensor", _COLUMNS, records)
```

A column may say how expendable it is when the table is wider than the
window: `Column(..., drop=1)`. The highest `drop` goes first, and 0 never
goes. A column may also hide itself when every cell is blank
(`hide_empty=True`).

When each row is one value under a unique name, pass `data=` the mapping:
`data={record["name"]: record["temp_c"] for record in records}`. A consumer
then looks a name up instead of searching, and the table still shows the
rows.

**A status page returns `CmdResult.record`.** It is the same idea for one
record. The facts with real JSON types become `data`. The `(label, text)`
rows are what a person reads, aligned with cyan labels. termapy prints the
rows unless the caller wants data, so a JSON answer carries each fact once.
To shape the rows:

- A row's optional third element colors its text.
- To omit a row, leave it out.
- For a blank line, put `None` between rows.
- For a plain line, put a `TextLine("heading", "green")` among them.
- For a line whose parts differ in style, put a
  `PieceLine((Piece("text"), Piece("part", style="bold")))`. Each piece's
  text is escaped, as a row's is.

```python
def _handler(ctx: PluginContext, args: str) -> CmdResult:
    temp_c = read_temp()
    data = {"temp_c": temp_c, "alarm": temp_c > 80}
    rows = [
        ("temp", f"{temp_c:.1f} C"),
        ("alarm", "yes" if data["alarm"] else "no", "red" if data["alarm"] else ""),
    ]
    return CmdResult.record(data, rows, value=round(temp_c, 1))
```

A handler never asks who is reading: it returns the table or the record
and termapy decides.  A plain `ctx.io.output` line (progress, a note)
reaches a structured consumer via the response's `output_lines`, at the
levels it shows for a person.

```python
def _handler(ctx: PluginContext, args: str) -> CmdResult:
    temp = read_temperature()
    ctx.io.result(f"Temperature: {temp}C")
    return CmdResult.ok(value=temp)
```

Examples that should set `value=`:

- Query commands (`/port.baud_rate` returns `115200`, a number)
- State toggles (`/term.echo on` returns `True`; a person sees `on`)
- Computed values (`/proto.crc.calc` returns the CRC)
- Ping timings, version strings, variable values

Examples that should not:

- Pure side-effect commands (`/cls`, `/edit`, `/exit`)
- Commands that print a page of prose (`/help`)

A command that finds nothing to do says so in one line,
`ctx.io.result("No capture running.")`, and still succeeds. So a script
written for another frontend runs unchanged. The command never answers with
a blank success.

## Usage errors: raise UsageError, never hand-write "Usage:" strings

When the arguments don't match your synopsis, raise `UsageError` instead of
returning a hand-written usage message:

```python
from termapy.plugins import CmdResult, Command, PluginContext, UsageError


def _handler(ctx: PluginContext, args: str) -> CmdResult:
    if not args.strip():
        raise UsageError()  # bare: just the usage line
    try:
        n = int(args)
    except ValueError:
        raise UsageError(f"Invalid count: {args.strip()!r}") from None
    ...
```

The dispatcher catches it, and renders the canonical line from your
*registered* declaration. The line uses the command's dotted name, its
`args=` string (or the synthesized params synopsis), and the active REPL
prefix:

```text
Invalid count: 'xyz'
Usage: /mycmd {N}
```

One owner renders every usage line. So the error message, `/help`, and a
re-configured prefix can never disagree. And your `args=` declaration is the
single source of truth for the synopsis.

termapy validates the synopsis grammar when your plugin loads:

- `""` = no args
- `{braces}` = optional
- `<angle>` = required
- tight alternation (`{on|off}`)
- nesting allowed

Square brackets, doubled `{{`, spaced ` | `, or unbalanced groups reject the
plugin with a clear error, instead of rendering wrong in `/help`.

## Typed parameters: `params=`

Instead of parsing `args` by hand, a command can declare its parameters.
The dispatcher then parses, coerces and validates them. termapy synthesizes
the synopsis, the `/help` PARAMETERS block, usage errors and the MCP tool
schema from the same declaration:

```python
from termapy.plugins import CmdResult, Command, PluginContext
from termapy.plugins.params import ParamSpec


def _handler(ctx: PluginContext, args: str) -> CmdResult:
    count = ctx.arg("count")  # already an int, range-checked
    delay = ctx.arg("delay")  # a duration in seconds
    ...
    return CmdResult.ok(value=count)


COMMAND = Command(
    name="blink",
    help="Blink the LED.",
    handler=_handler,
    params=[
        ParamSpec(
            "count", "int", positional=True, required=True, min=1, max=100, help="how many blinks"
        ),
        ParamSpec("delay", "duration", default=0.5, help="gap between blinks"),
    ],
)
```

Positionals match by order, and keywords as `name=value`. `rest=True` takes
the remainder of the line (values with spaces). `variadic=True` binds a
repeatable positional to a list. `ctx.arg(name)` returns the coerced value,
and `ctx.flag(name)` a declared `--flag`. A `$(*NAME)` reference resolves to
exactly one argument, whatever it holds.

## File arguments: `files=`

When the first argument names a file in one of the config's data folders,
declare the folder. Then the TUI and CLI complete the name as it is typed:

```python
COMMAND = Command(
    name="replay",
    args="<filename>",
    help="Replay a capture.",
    handler=_handler,
    files="cap",  # a folders.FOLDERS name: run, proto, cap, ...
)
```

An unknown folder name fails when the plugin loads.

## Config keys: `cfg=`

A handler may read a config value (`ctx.cfg["serial"]["port"]`,
`ctx.cfg.get("encoding")`) or set one for the session
(`ctx.internal.apply_cfg`). If it does, declare the key and how the command
uses it:

```python
COMMAND = Command(
    name="replay",
    args="<filename>",
    help="Replay a capture.",
    handler=_handler,
    cfg={"encoding": "decodes the captured bytes"},
)
```

`/help replay` then ends its page with a CONFIG section. It shows the key,
its current value and your phrase. It also shows where a change lasts:
`/cfg <key> <value>` for the session, the config editor's Save for the file.
The declaration also reaches these places:

- `/help encoding` lists your command among the key's users.
- `/search encoding` finds it.
- The config editor names it on the key's help line.
- The MCP catalog carries the declaration.

A nested key is its dotted path (`serial.baud_rate`). A bare leaf resolves
when only one key has it. An unknown key or an empty phrase fails when the
plugin loads. Keep the long help for behavior: the declaration is the one
place that says what a key does to your command.

## Commands that only show: `shows=`

A link in termapy's output that names your command (a did-you-mean in an
error, say) fills the input line for Enter. So a click never runs something
that acts. Some commands only show or open something: a page, a listing, a
lookup, a file in a viewer or editor. If yours is one, and changes nothing in
the session, the files or the device, declare it. A click then runs it at
once:

```python
COMMAND = Command(
    name="peek",
    args="<name>",
    help="Show a register's description.",
    handler=_handler,
    shows=True,
)
```

`shows=True` with a `safety` other than `safe` fails when the plugin loads.

## Links: what a click does

Most of this needs nothing from you:

- Your `help=` line is the tooltip on every link to your command.
- `{on|off|toggle}` or `{a|b|cycle}` in `args=` makes those words links to their
  pages, and `/help toggle` lists your command.
- A key in `cfg=` is a link on your help page, with the key's definition as its
  tooltip.

You declare a link in two places: on a table's column, and in a line you build
from pieces.

```python
from termapy.plugins import CmdResult, Column, Command, Link, Piece, PluginContext, UsageError

_SENSORS = {"temp": "TEMP?", "volt": "VOLT?"}
_COLUMNS = (
    Column(
        "NAME", lambda record: record["name"], run=lambda record: f"sensors.read {record['name']}"
    ),
    Column("QUERY", lambda record: record["query"]),
)


def _handler_list(ctx: PluginContext, args: str) -> CmdResult:
    """List the sensors, each name a click away from being read."""
    records = [{"name": name, "query": query} for name, query in _SENSORS.items()]
    return CmdResult.table("sensors", "sensor", _COLUMNS, records)


def _handler_read(ctx: PluginContext, args: str) -> CmdResult:
    """Read one sensor, and point at the list and the line ending."""
    name = args.strip()
    if name not in _SENSORS:
        raise UsageError(f"Unknown sensor: {name}")
    ctx.io.output_markup_segments(
        [
            Piece(f"{name}: see "),
            Piece(f"{ctx.prefix}sensors", Link("sensors")),
            Piece(" or "),
            Piece("eol", Link("help eol")),
        ]
    )
    return CmdResult.ok(value=name)


# ── COMMAND (must be at end of file) ──────────────────────────────────────────
COMMAND = Command(
    name="sensors",
    help="Read the board's sensors.",
    intro="Read the board's sensors, one at a time or from a list.",
    bare_sub="list",
    sub_commands={
        "list": Command(help="List the sensors; click one to read it.", handler=_handler_list),
        "read": Command(args="<name>", help="Read one sensor.", handler=_handler_read),
    },
)
```

Hovering `temp` in that table shows "Read one sensor." above what a click
does. A link looks up the definition of whatever it names, so you never write
its text.

- **No prefix in a link.** `Link("sensors")`, and the frontend adds the prefix.
  Use `ctx.prefix` only in the text you display.
- **Run or fill.** `run=` and `Link(command)` run at a click, for something safe
  like reading. `prefill=` and `Link(command, run=False)` put it in the input line
  for Enter, for a command that changes something or needs more typed.
- **Help pages.** `Link("help <name>")` opens the page of any command, config key
  or idiom.
- **Other frontends.** The CLI prints the same text with no links, and `--json`
  and MCP get a table's records as data.
- **`Link(command, tip="...")`** adds to the looked-up definition, for the rare
  link with more to say. A tuple of pieces styles parts of it:
  `tip=(Piece("beta", style="yellow"), Piece(" - may change"))`.

## Setting commands: bare queries, never mutates

A command that reads/writes an on/off flag or a multi-value option follows
the `stty`/`git config` rule. **A bare invocation shows the current value and
changes nothing.** Never flip on bare. Never treat an unrecognized argument
as a flip.

```python
from termapy.scripting import SETTING_QUERY, SETTING_TOGGLE, parse_bool_setting, value_text


def _handler(ctx: PluginContext, args: str) -> CmdResult:
    try:
        action = parse_bool_setting(args)
    except ValueError as e:  # unrecognized -> error, not a flip
        return CmdResult.fail(msg=str(e))  # "Invalid value: X (use on/off/... or toggle)"
    flags = ctx.ns("flags")
    if action is SETTING_QUERY:  # bare: show, don't mutate
        pass
    elif action is SETTING_TOGGLE:  # the explicit `toggle` verb
        flags["myflag"] = not flags.get("myflag", False)
    else:  # a bool token: set
        flags["myflag"] = action
    state = bool(flags.get("myflag"))
    ctx.io.result(value_text(state))  # the person reads on/off
    return CmdResult.ok(value=state)  # a script and --json get the bool
```

The synopsis is `{on|off|toggle}` for a boolean, and `{val1|val2|...|cycle}`
for an enum. To advance an enum, use `scripting.next_in_cycle`. That synopsis
also declares that the bare form reports the setting. So its help page shows
the value (see below), with no `state=True` to write. A TUI button that flips
on click dispatches the explicit `toggle`/`cycle` verb, not the bare command.
Your `help=` line is also the tooltip on every link to your command, with
nothing more to write. `/help` reads those words from the synopsis: each is a
link to its page. The page lists your command, with nothing to declare.

## Dynamic help for runtime state

Running your command bare may report its state: a setting's value, a status
page, a list. If it does, declare it, and its help page shows the answer:

```python
"encoding": Command(
    args="{name}",
    help="Show or set the encoding.",
    handler=_handler_encoding,
    state=True,  # bare reports it, so /help can show it
),
```

`/help tool.encoding` then has a CURRENT STATE section near the top of the
page. `/help` runs the bare form silently and shows what it answers:

- a short value, in full
- a `CmdResult.record` or `CmdResult.table`, as its rows
- past twenty rows, the start and a link to the rest

It shows a failure too, since `Disconnected.` is the state.

The declaration is a promise. Bare, the command:

- changes nothing
- sends no bytes
- opens no port
- writes no file
- is fast
- answers with a `value` or a view, rather than printing prose

Every reader of its page runs it. At load, termapy refuses `state=True` on a
command with a `safety` above `safe`, a `picker` or a required argument.

Some summaries no single command answers: a loaded file, an open connection,
a count of cached items on a family's page. For one of these, set `long_help`
to a function instead of a string. The function takes the `PluginContext`
and returns a string. termapy calls it at render time, so whatever it reads
from `ctx.ns(...)` or `ctx.cfg` is live.

```python
from termapy.plugins.capabilities import STATE_MESSAGES


def _dynamic_long_help(ctx):
    profile = ctx.ns("active_profile") or {}
    commands = profile.get("commands") or {}
    if commands:
        rev = profile.get("profile_revision") or "(none)"
        state = f"Active profile: {len(commands)} device command(s) (rev {rev})."
    else:
        state = STATE_MESSAGES["profile_loaded"]  # the gate's own words
    return f"""{state}

Load a device profile with /profile.load <path>, or fetch one from
the connected device with /profile.load cmd=<command>."""


COMMAND = Command(
    name="profile",
    help="Device profile commands.",
    long_help=_dynamic_long_help,  # a function, not a string
    handler=_handler,
)
```

When the user runs `/help profile`, the DESCRIPTION section calls this
function, and the first line reflects the current state. It needs no change
to the rendering path and no extra registration: the `long_help` field just
accepts either form.

Two caveats:

1. **Read ctx defensively.** Use `ctx.ns("x").get("k", default)`
   rather than indexing blindly. Help may run at any moment, including
   before your plugin's state is populated.
2. **Never raise.** The renderer catches exceptions and substitutes
   `(dynamic help failed: <error>)`, so `/help` never crashes. But a noisy
   fallback is worse than a thoughtful default like `"(not loaded)"`.

### Reusable helpers (`termapy.help_dynamic`)

Most dynamic help lines fall into a handful of shapes, so the built-ins
share a small helper module. Prefer these over hand-rolling: the output is
green-on-default and uniform across every command.

```python
from termapy.help_dynamic import (
    state_line,  # "Current <label> = <value>" in green
    folder_line,  # "<N> files in <folder>/" in green
    port_status,  # "Connected: COM3 @ 115200 8N1" or "Disconnected."
    cfg_status,  # "Active cfg = demo (2 configs available)"
    ns_count,  # len(ctx.ns(name)), guards a missing ns
    compose,  # join non-empty parts with a blank line between
    green,  # any text as a green state line, escaped
)


def _long_help(ctx):
    return compose(
        folder_line(ctx, "run", noun="script"),
        "Run a .run script from the run/ folder.",
    )
```

`compose` drops empty parts, so a callable that returns `""` for
"no state yet" collapses gracefully. A single value the command itself
answers needs none of this. Declare `state=True`, and the page and the
command cannot disagree.

## A command that uses the port only sometimes

The gate answers `Disconnected.` for a command whose `needs` say
`serial_connected`. So a handler never checks the port itself, except when
the need depends on its arguments. For example, `/proto.crc.find cmd=AT+PKT`
sends, and `/proto.crc.find bin=...` does not. Such a command does three
things:

- It declares `uses_port=True`.
- It checks `ctx.serial.is_connected()` in the handler.
- When the arguments need the port, it returns
  `STATE_MESSAGES["serial_connected"]`.

The declaration is the one license for that check. A one-shot
(`termapy cfg -e ...`) opens the port before it runs the command, as it does
for a declared need. Some commands run lines they are given, and never look
at the port themselves (`/run`, `/repeat cmd=...`). Such a command declares
`runs_lines=True` instead. The lines it runs are usually device lines, so a
one-shot opens the port for them too.

## Serial I/O pattern

Most plugins follow this pattern: send a command, read the response, do something with it.

```python
def _handler(ctx: PluginContext, args: str) -> CmdResult:
    encoding = ctx.cfg.get("encoding", "utf-8")
    eol = ctx.cfg.get("eol", "\r")

    with ctx.serial.io():  # suppress terminal, claim serial
        ctx.serial.drain()  # discard stale bytes
        ctx.serial.write(f"YOUR_COMMAND{eol}".encode(encoding))
        raw = ctx.serial.read_raw()  # read response with timeout
        text = raw.decode(encoding, errors="replace").strip()

    ctx.io.result(text)
    return CmdResult.ok(value=text)
```

Key points:

- `ctx.serial.io()` suppresses the normal terminal display during I/O
- `ctx.serial.drain()` clears any leftover bytes before your command
- `ctx.serial.write()` sends raw bytes; you add the line ending
- `ctx.serial.read_raw()` waits for a complete response (timeout-based framing)

The handler never checks for an open port. The command declares that it
needs one. When the port is down, the dispatcher answers `Disconnected.`
before the handler runs:

```python
COMMAND = Command(
    name="hello",
    help="Say hello to the device.",
    needs=CapabilitySet.SERIAL_CONNECTED,
    handler=_handler,
)
```

The recurring needs have **named profiles**: `CapabilitySet.SERIAL_CONNECTED`,
`.CONFIG_LOADED`, `.INTERACTIVE`, `.GUI_APPS`, `.FILE_EDITOR`, `.SESSION_LOG`,
`.SCREEN_CAPTURE`, `.TUI_MODE`, `.BLOCK_UNTIL`, `.SERIAL_INTERACTIVE`,
`.CONFIG_GUI_APPS` and `.CAPTURE_START`. To see exactly what one gates, hover
it in your editor. Spell out an unusual combination inline, as the
`confirm_dialog` example above does.

A command that works in the config's folder declares
`CapabilitySet.CONFIG_LOADED` the same way, and the dispatcher answers
`No config loaded.` when there is none.

**What an MCP server keeps back.** The TUI and CLI are the operator on
their own machine. An MCP server answers an agent, so it holds some
capabilities only when the operator opts in from the server's environment.
A command that reaches past the device declares the one it needs:

- `host_info`, for a command that describes the machine beyond the allowed
  devices: its USB bus, other programs, the OS or the hostname
  (`TERMAPY_MCP_HOST_INFO`). `/app.alive` and `/log.fingerprint` declare
  `needs=CapabilitySet(host_info=True)`. `/port.usb` adds `usb_tree=True`, an
  OS whose USB tree termapy reads.
- `filesystem_unconfined`, for a path outside the config's folder
  (`TERMAPY_MCP_FS_UNCONFINED`). You rarely declare it: `ctx.fs.resolve`
  and its guards apply it for you.

Which ports a command may open is not a capability: every open goes
through the one opener, which applies `TERMAPY_ALLOWED_PORTS` (see
[Serial ports](ports.md#limiting-which-ports-termapy-may-open)).

## Bytes and hex

When the payload may hold text, read bytes the user typed with
`termapy.protocol.parse_data`. It takes hex in any spelling or case (`01 03`,
`0x01 0x03`, `0103`) and quoted text (`"AT\r"`), freely mixed. That is
exactly what `/proto.send` accepts. When the payload is a packet, hex only,
use `parse_hex`. In both, a `0x` prefix marks one byte. So both refuse
`0xDEADBEEF`, with the fix in the message. Print and return hex in
uppercase: `format_hex(data)` for display (`01 0A FF`), and
`data.hex().upper()` for a scriptable value.

```python
from termapy.protocol import format_hex, parse_data


def _handler(ctx: PluginContext, args: str) -> CmdResult:
    try:
        data = parse_data(args)
    except ValueError as e:
        return CmdResult.fail(msg=f"Parse error: {e}")
    ctx.io.output(f"  {format_hex(data)}")
    return CmdResult.ok(value=data.hex().upper())
```

## Useful library imports

Beyond `termapy.plugins`, three pyserial-adjacent subpackages are available
for plugins that need typed device contracts, binary protocol parsing, or
USB chip lookup. Each is self-contained (no Textual / no engine deps), and
re-exported via its package's `__init__`:

```python
# Device profile schema, loader, type registry (validate typed args,
# resolve profile-local types, walk a v2 profile dict).
from termapy.profile import (
    TypeRegistry,
    load_profile,
    validate_profile,
    profile_command_view,
)

# Binary protocol toolkit (format-spec parser, CRC catalog, .pro runner,
# visualizer loader).  See protocol-testing.md for the format-spec
# language and serial-tools.md for the CRC catalog.
from termapy.protocol import (
    parse_format_spec,
    apply_format,
    get_crc_registry,
)

# USB lookup tables (VID -> vendor, VID:PID -> chip + max baud,
# manufacturer-string -> short alias).  Pure data + lookup helpers;
# pyserial gives you the VID/PID/manufacturer, these add value on top.
from termapy.usb import chip, vendor_for, mfg
```

Each subpackage's `__init__.py` carries a library-usage docstring
with a worked example.  Treat them as importable libraries: a plugin
that crunches binary frames doesn't need to vendor a CRC catalog
itself.

Every published core function is importable the same way. The built-ins
under `builtins/` are the working examples. They import `scripting`,
`folders`, `folder_ops`, `matching`, `help_dynamic` and `config` directly. A
name with a leading underscore is private, in core and in another plugin
alike. A plugin never imports another plugin. To use another command,
dispatch it (`ctx.internal.dispatch("help run")`) rather than import its
module.

## PluginContext API reference

### Output (`ctx.io`)

All handler output flows through three semantic channels gated by the
session's output level (`silent`/`quiet`/`normal`/`verbose`). Use the plain
methods for unstructured text (with optional color). When the text contains
Rich markup tags like `[bold red]Warning![/]`, use the `_markup` variants.

| Method | Shown at | Use for |
| --- | --- | --- |
| `ctx.io.result(text, color)` | quiet+ | The command's answer. A table or status page returned as `CmdResult.table` or `CmdResult.record` is printed here by dispatch, so quiet shows it. |
| `ctx.io.output(text, color)` | normal+ | Detail beside the answer: context lines, file contents. |
| `ctx.io.result_markup_segments(pieces)` | quiet+ | Like `result_markup()`, built from pieces that may be links, each in its own style. |
| `ctx.io.output_markup_segments(pieces)` | normal+ | Like `output_markup()`, built from pieces that may be links, each in its own style. |
| `ctx.io.status(text)` | verbose only | Progress chatter, debug-y notes. |
| `ctx.io.result_markup(text)` | quiet+ | Like `result()` but text is Rich markup. |
| `ctx.io.output_markup(text)` | normal+ | Like `output()` but text is Rich markup. |
| `ctx.io.status_markup(text)` | verbose only | Like `status()` but text is Rich markup. |
| `ctx.io.clear_screen()` | always | Screen clear (auto-no-op outside TUI). |
| `ctx.io.log(prefix, text)` | always | Session log (`">"` TX, `"<"` RX, `"#"` status). |

**Text inside markup is escaped.** Rich reads `[word]` as a style tag, and
drops one it doesn't know without an error. So a device reply like `[ok]`
disappears from the line. Pass every value you put into a `_markup` string
through `escape_markup`. Text with no markup of its own belongs on the plain
channels, which never parse it:

```python
from termapy.plugins import escape_markup

ctx.io.output_markup(f"  [cyan]{escape_markup(name)}[/] = {escape_markup(value)}")
ctx.io.output(f"  {name} = {value}")  # no markup, nothing to escape
```

`CmdResult.record` and `CmdResult.table` escape their rows for you.

**Errors** flow through `return CmdResult.fail(msg=...)`, and the dispatcher
paints the red error line. Do not write red error text via the output
channels. Never return a failure with an empty message: scripts and agents
read the reason from it. A handler that answers with another command's
result dispatches it with `ctx.dispatch(cmd, report=False)`. It then returns
that result, so a failure prints once, at your command's exit.

**Forbidden in handler code**: `ctx.io._write` and `ctx.io._write_markup`
are engine-internal. They are the underscore-prefixed primitives that bypass
level gating. A test guard fails the suite if a built-in calls either
directly.

### Config

| Member | Description |
| --- | --- |
| `ctx.cfg` | Read-only config mapping |
| `ctx.config_path` | Path to the `.cfg` file |
| `ctx.cfg.get("key", default)` | Read a config value |

### Serial port (`ctx.serial`)

| Member | Description |
| --- | --- |
| `ctx.serial.is_connected()` | Returns `True` if the serial port is open |
| `ctx.serial.connect(port)` / `ctx.serial.disconnect()` | Open the config's port, or the one named (an `OSError` says why it did not open); close it |
| `ctx.serial.io()` | Context manager for exclusive serial access |
| `ctx.serial.drain()` | Discard stale bytes in the receive buffer |
| `ctx.serial.send(text)` | Send one text line: the config's line ending, encoding and transmit delays applied |
| `ctx.serial.write(data)` | Send raw bytes (no line ending added); a failed write raises `OSError` (`SerialException` is one), with `Disconnected.` when no port is open |
| `ctx.serial.read_raw(timeout_ms)` | Read response bytes with timeout framing |
| `ctx.serial.wait_idle(timeout_ms, max_wait_s)` | Wait until the device has been quiet for `timeout_ms` after the call, `max_wait_s` at most: how a command waits out a reply it cannot frame |
| `ctx.serial.wait_for_data(timeout_ms)` | Block until at least one byte arrives |
| `ctx.serial.byte_counts()` | `(tx, rx)`: bytes sent and received since the port last opened |
| `ctx.serial.rx_observer(cb)` | Context manager: passive RX byte tap |
| `ctx.serial.tx_observer(cb)` | Context manager: passive TX byte tap |

### Filesystem (`ctx.fs`)

| Member | Description |
| --- | --- |
| `ctx.fs.folder(name)` | The active config's data folder `name` (Path), for any `folders.FOLDERS` key such as `folders.SYM`; asking creates nothing, so a write calls `ensure_folder` first |
| `ctx.fs.resolve(file, folder)` | A typed file name inside the data folder `folder` (Path), refusing one that escapes it where the session is confined |
| `ctx.fs.open_file(path)` | Open in system viewer/editor (gated on `gui_apps`) |
| `ctx.fs.reveal_file(path)` | Show in the file manager, selected (gated on `gui_apps`) |
| `ctx.fs.guard_file_write(path)` | Call before writing a file the user named: refuses a name some OS cannot hold, the running capture's file, and what an MCP client may not write (a code folder, a config, a file outside the config's folder) |
| `ctx.fs.guard_external_path(arg)` | Call on an argument that is a whole path: refuses one outside the config's folder where the session is confined |

A guard raises `MissingCapability`, which dispatch reports as the command's
failure, so a handler calls it and goes on:

```python
path = ctx.fs.resolve(ctx.arg("file"), CAP)
ctx.fs.guard_file_write(path)
```

### TUI-only (`ctx.ui`)

These raise `MissingCapability` when called from CLI without declaring
the matching capability on `Command.needs`.

| Member | Capability gate |
| --- | --- |
| `ctx.ui.confirm(message)` | `confirm_dialog` (implies `block_until`) |
| `ctx.ui.export_screenshot()` (the SVG text) | `screen_capture` |
| `ctx.ui.get_screen_text()` | none: `""` where there is no screen |
| `ctx.ui.exit_app()` | none: ends the TUI or CLI session, does nothing over MCP |

### Top-level

| Member | Description |
| --- | --- |
| `ctx.arg(name)` / `ctx.flag(name)` | A declared parameter's coerced value / a declared flag's presence |
| `ctx.dispatch(cmd, report=True)` | Run a REPL or serial command through the full pipeline; `report=False` when you return its result |
| `ctx.wait_for_match(predicate, timeout)` | Block until serial matches (gated on `block_until`) |
| `ctx.ns(name)` | Get/create a session-scoped state dict |
| `ctx.is_oneshot()` | True when running under `--exec` (one-shot CLI mode) |
| `ctx.prefix` | The REPL prefix in force (`/`), for a command named in a message |
| `ctx.capabilities` | What this session can do, a `CapabilitySet`: read a field for an option that needs more than the command does (`if ctx.capabilities.gui_apps:`) |
| `ctx.environment` | Which frontend this is: `TUI`, `WEB`, `CLI` or `MCP` |
| `ctx.output_level` | The output level in force; the `ctx.io` channels apply it for you |

`ctx.ns()` lasts for the session, and a config load empties it. A setting
that outlives the session is a JSON file of your own in the config's folder.
Read it from `Path(ctx.config_path).parent / "my_plugin.json"`. Write it with
`folders.write_atomic`.

### Engine and host services (`ctx.internal`)

The built-ins use these freely, and so may yours.  The common ones:

| Member | Description |
| --- | --- |
| `ctx.internal.dispatch(line)` | Run another command and return its result |
| `ctx.internal.apply_cfg(key, value)` | Set a config key for the session; a port setting goes to the open port too |
| `ctx.internal.plugins` | The command table, `{name: PluginInfo}` |
| `ctx.internal.in_script()` | True while a script runs |
| `ctx.internal.script_stop_event` | The script stop: `.set()` ends the running script. A command that waits takes it from `plugins.waiting.claim_stop(ctx)`, so Escape ends the wait |
| `ctx.internal.edit_file(path)` | Open a project file in the editor (gated on `file_editor`) |
| `ctx.internal.add_post_dispatch_observer(cb)` | Call `cb(line, result)` after every command until the call it returns |
| `ctx.internal.port()` | The raw pyserial object, or `None` |

The rest serve one command each; `plugins/handles/internal.py` explains
every one where it is declared.

A line without the prefix means a different thing at each door:

| Call | A line without the prefix is | Use it to |
| --- | --- | --- |
| `ctx.dispatch(line)` | Device text, as if typed | Run a line someone wrote (`/repeat cmd=`); a command goes in as `f"{ctx.prefix}help term"` |
| `ctx.internal.dispatch(line)` | A command | Run another command from your handler: `ctx.internal.dispatch("help term")` |
| `ctx.serial.send(text)` | Device text, always | Send a device line, even one that shares a command's name |

## Subcommands

Use `sub_commands` for related operations (e.g. `/tool.run`, `/tool.status`).
Give the family an `intro`, a sentence or two on what it is for. It shows
above the subcommand list when `/tool` is typed bare, and first on the
`/help tool` page:

```python
COMMAND = Command(
    name="tool",
    help="A tool with subcommands.",
    sub_commands={
        "run": Command(args="<file>", help="Run.", handler=_run),
        "status": Command(help="Show status.", handler=_status),
    },
)
```

An interior node with no `handler` lists its children when invoked bare.
`/tool run x` redirects to `/tool.run x` (the space form). To make the bare
form dispatch a child instead, declare `bare_sub="status"`. termapy's own
`/mem` runs `/mem.info` this way (bare shows state). A `bare_sub` naming no
subcommand fails at load.

`picker="run"` (or `cfg`, `port`, `proto`) opens that built-in picker on a
bare call in the TUI. Other hosts run your `bare_sub` if you declare one.
Otherwise, they run the picker's own list (`/run.list`). So a command that
takes a script name, as `/tool.run` does, declares `picker="run"` and needs no
bare branch.

A `bare_sub` that opens a desktop app (a viewer, the file manager) declares
`bare_without_desktop`. That is the subcommand and arguments that run in its
place where there is no desktop (SSH). For example, `/cap` lists the folder
it would open (`bare_without_desktop="list"`), and `/log` prints the log's
newest lines. The loader refuses a twin that itself needs a desktop. `/help`
prints the declarations as the command's bare form.

To end `/help tool` with a subcommand's table, declare `help_list="list"`, as
`/help log` ends with the logs. That subcommand must take no arguments, since
`/help` runs it bare, and the loader refuses one that does. Some families
already run a list declaring `state=True` as their bare form
(`bare_sub="list"`, or a picker's list). Such a family ends its page with
that list, with nothing more to declare, as `/help cfg` ends with the
configs.

## Example plugins

`examples/plugins/` in the repository holds four small working examples:

- **hello.py**: the minimal greeting above
- **at_test.py**: send AT commands over serial
- **timestamp.py**: print the current date and time
- **ping.py**: send a command and measure the response time

The demo config ships with four plugins of increasing complexity:

- **cmd.py:** minimal. Wraps a single AT command in a custom name.
- **probe.py:** intermediate. A send/receive cycle per query, answered as one record, and a failure when the device is silent. A good starting template.
- **temp_plot.py:** advanced. Repeated sampling, response parsing, ASCII sparkline visualization.
- **traffic.py:** advanced. RX/TX byte tap (`/traffic.count`, `/traffic.hexdump`, `/traffic.rate`, `/traffic.snoop`). It demonstrates `ctx.serial.rx_observer()` / `ctx.serial.tx_observer()` context managers, for passive monitoring without disrupting the normal pipeline.

`temp_plot.py` is the best example for plugins that *send and parse* a single
device response.  It shows:

- Declaring `needs=CapabilitySet.SERIAL_CONNECTED` for connection gating
- Reading config for encoding and line ending
- Using `ctx.serial.io()` for a multi-read loop
- Parsing numeric values from device responses
- Handling edge cases (no data, invalid count)
- Rendering results with Rich markup

`traffic.py` is the best example for plugins that *watch* the byte stream
without disrupting normal operation.  It shows:

- Using `ctx.serial.rx_observer(cb)` and `ctx.serial.tx_observer(cb)` as
  the canonical passive-tap pattern. termapy releases observers on every
  exit path, exceptions included, so no try/finally is needed.
- Coordinating an observer with a `threading.Event` for "wait for X"
  semantics (the snoop subcommand)
- Keeping the observers registered through `ctx.serial.wait_idle`, so a
  reply that arrives after the command returns still counts (the count
  subcommand)
- Letting normal device output continue flowing through the pipeline
  while traffic is also being measured / logged in the background

Run `/temp_plot` and `/traffic.count AT+INFO` in demo mode to see them
in action, then read the source.

## Using AI coding tools

Claude Code generated `temp_plot.py` in one shot, with full project
context. You may use an AI coding assistant with access to the termapy
source. If so, describing what you want often produces a working plugin on
the first try. The key is that the AI can see `probe.py`,
the device protocol, and the PluginContext API all at once.

Without full project context, expect to iterate. The serial I/O timing
and response parsing are device-specific and hard to get right from an
API reference alone.

For more on how termapy itself was built with LLM tooling, see
[On AI assistance](on-ai-assistance.md).
