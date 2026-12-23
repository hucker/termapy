# Variables

![Variable listing](img/doc_08_variables.svg)

Termapy has a variable system that lets you define, expand, and reuse
values across commands, scripts, and config fields. Variables use
`$(NAME)` syntax.

## Setting variables

Assign variables directly at the command line (no `/` prefix needed):

```text
$(ADDR) = 01
$(PORT) = COM7
$(LABEL) = sensor_a
```

Or use the REPL command:

```text
/var.set ADDR 01
```

A name is case-sensitive: `$(PORT)` and `$(port)` are two variables. A name
starts with a letter or an underscore, and holds only letters, digits and
underscores.

## Capturing command output

Use `<-` to run a command and store its answer in a variable. A
termapy command (one that starts with `/`) runs without printing.
termapy sends a device command to the serial port and stores the reply.

```text
$(BAUD) <- /port.baud_rate    # its value: 115200
$(TEMP) <- AT+TEMP            # the device's reply
```

What a termapy command leaves in the variable:

| Line | The variable holds |
| --- | --- |
| `$(B) <- /port.baud_rate` | its value, `115200` |
| `$(T) <- /term.info` | no one value, so the page it shows at quiet |
| `$(E) <- /port.baud_rate --json` | its JSON envelope, one line |

The line is `/var.capture NAME cmd=<line>`. Like any `cmd=` line, the
command keeps its own flags and its text as written. A flag for the
capture itself goes before `cmd=`. A line that fails leaves the variable as
it was. The exception is
`--json`: the variable keeps the failure's envelope, and the line still
fails. The envelope holds `"success": false`, the error and the data.
`/help capture` shows this in the app. To check what a variable holds,
or a field of its JSON, see [Checking values](scripting.md#checking-values-assert).

## Using variables

Variables expand anywhere: serial commands, REPL commands, scripts:

```text
AT+ADDR=$(ADDR)
/print Reading from $(ADDR)
/cap.text $(LABEL)_log.txt timeout=5s
```

A name that names nothing stays in the line as typed. A warning says so and
gives the name it most likely meant:

```text
/print $(CFG.FIRMWAR_DIR)
  Unknown variable: $(CFG.FIRMWAR_DIR) -- did you mean CFG.FIRMWARE_DIR?
```

A dotted name always warns, because no variable you set has a dot in it. A
plain name warns only when it is a step from a name that exists (`$(DAT)` for
`$(DATE)`). Other plain names do not warn, because the same run may set them
later. For example, `/repeat var=I cmd=... $(I)` sets `$(I)` on each pass. To
send the text on purpose, write `\$(NAME)`.

### `$(R.data.baud_rate)` - a field of a JSON variable

A variable that holds JSON, such as a captured `--json` envelope, reads by
path. Each name after a dot is a field. A number is a list position, counted
from 0.

```text
$(R) <- /port.baud_rate --json
/print baud=$(R.data.baud_rate) custom=$(R.data.custom)
  baud=115200 custom=off
$(L) <- /run.list --json
/print newest=$(L.data.0.name)
```

A field is spelled the way a capture spells a value:

- a number as its digits
- a boolean as `on` or `off`
- null as nothing
- text without its quotes

An object or a list expands as compact JSON: `$(R.data)` is
`{"baud_rate": 115200, "custom": false}`. `$(*R.data.baud_rate)` reads the
same way. `/assert R.data.baud_rate >= 9600` checks the field in its own
type. A path that leads nowhere stays in the line as typed. The warning says
where the path stopped:

```text
/print $(R.data.speed)
  $(R.data.speed): no field speed
```

A path reads only into a variable you set. The built-in names hold text,
never JSON. So termapy reads a dot after a built-in name as a misspelled
built-in name, such as `$(CFG.NOPE)` for `$(CFG.DIR)`. The warning calls it
an unknown variable. Built-in names with a dot (`$(PORT.STATE)`) and
`$(env.NAME)` read as they always have.

### `$(*NAME)` - one argument, whatever it holds

termapy expands `$(NAME)` **before** it splits the line into arguments, so its
value is text. If the value contains spaces, it becomes several arguments.
termapy resolves `$(*NAME)` (a star inside the parens) **after** the split, so
it is always exactly **one** argument.

```text
$(FRAME) = 01 03 00 00 00 0a c5 cd

/proto.crc.detect $(FRAME)     # splice: 8 arguments, so 8 frames
/proto.crc.detect $(*FRAME)    # deref:  1 argument,  so 1 frame
```

Since termapy has no quoting, this is the way to put a space (or a newline) in
a single argument.

The rule to remember: **`$(NAME)` is text, `$(*NAME)` is one argument.**

A `$(*NAME)` reference is recognized only when it is an entire argument:

| Case | Behavior |
| ---- | -------- |
| `$(*NAME)` or `$(*NAME:fmt)` as a whole argument | resolved; becomes exactly one argument |
| value contains spaces or newlines | one argument, content preserved verbatim |
| value is the empty string | binds an empty argument (a splice would contribute none) |
| name is undefined | error: `unknown variable: 'NAME'` |
| `x$(*a)y`, `--out=$(*f)` | error: `invalid reference` - it must be the whole argument |
| a token that merely contains `$(*` | left literal (a regex like `\$\(\*` is safe) |
| resolved value contains `$(X)` or `{seq1+}` | used verbatim - resolved values are never re-scanned |

`$(*NAME)` works in any command that declares typed parameters, in every
argument slot except a `rest` value. A `rest` value is a whole line, not an
argument, so it has no arity to guarantee. In a `rest` value, use `$(NAME)`.
Some commands take their arguments literally: `/term.raw`, `/term.send`,
`/var.set` and `/search`. Neither form affects them.

Because `$(*NAME)` resolves after the argument split, a dereferenced value is
always data. A value that happens to read `--verbose`, `note=x` or `{seq1+}`
binds as a value. It cannot become a flag, a keyword or a counter bump.

## Built-in variables

| Variable             | Type    | Description                        |
| -------------------- | ------- | ---------------------------------- |
| `$(DATE)`            | Dynamic | Current date (YYYY-MM-DD)          |
| `$(TIME)`            | Dynamic | Current time (HH:MM:SS)            |
| `$(DATETIME)`        | Dynamic | Current date and time              |
| `$(CFG.DIR)`         | Context | Config folder (`termapy_cfg/<name>/`) |
| `$(CFG.FILE)`        | Context | Config file path                   |
| `$(CFG.RUN_DIR)`     | Context | The config's `run/` folder; every data folder has one, `CFG.<NAME>_DIR` (`CFG.CAP_DIR`, `CFG.FIRMWARE_DIR`, ...), and `/help var` lists them |
| `$(CFG.LOG_FILE)`    | Context | Session log path                   |
| `$(CFG.PORT)`        | Context | Configured port (`CFG.BAUD_RATE` the baud rate; `CFG.PORT_CFG` / `CFG.PORT_FULL` the short / full connection strings) |
| `$(PORT.STATE)`      | Context | `connected` or `disconnected`      |
| `$(PORT.NAME)`       | Context | The open port's name (`COM9`, even when the config connects by serial number) |
| `$(PORT.BAUD_RATE)`  | Context | The open port's settings: also `BYTE_SIZE`, `PARITY`, `STOP_BITS`, `FLOW_CONTROL` |
| `$(PORT.DTR)`        | Context | A modem line, `1` or `0`: also `RTS`, `CTS`, `DSR`, `RI`, `CD` |
| `$(PORT.VID_PID)`    | Context | The USB chip, one `/port.chip.<field>` each, as its plain value (`MAX_BAUD_RATE` is `3000000`, the chip's limit, not the rate the port runs at; that is `PORT.BAUD_RATE`): `SERIAL_NUMBER`, `MANUFACTURER`, `CHIP`, `DRIVER`, and the rest; `/help var` lists them |
| `$(LAUNCH_DATE)`     | Launch  | App start date (frozen)            |
| `$(LAUNCH_TIME)`     | Launch  | App start time (frozen)            |
| `$(LAUNCH_DATETIME)` | Launch  | App start date and time (frozen)   |
| `$(SESSION_DATE)`    | Session | Script start date (frozen)         |
| `$(SESSION_TIME)`    | Session | Script start time (frozen)         |
| `$(SESSION_DATETIME)`| Session | Script start date and time (frozen)|
| `$(FRONT_END)`       | Launch  | `tui`, `cli`, or `mcp`             |

**Dynamic** variables update each time they are expanded.
**Launch** variables are frozen when the app starts.
**Session** variables are set when an outermost script starts, however
it was launched.
**Context** variables are read each time they are expanded. The `PORT`
ones describe the port open at that moment and are empty while none is. So
none of them looks a port up or opens one. They leave out the
chip's `in_use` and `permissions`. Only a probe that can open a port finds
those.

### Custom time formats

Any datetime variable accepts a `strftime` format after a colon. The
format runs to the closing paren and may contain its own colons:

```text
$(DATETIME:%Y%m%d_%H%M%S)   # 20260707_143000 -- filename-safe (no colons)
$(TIME:%H%M)                # 1430
$(SESSION_DATE:%d-%b)       # 07-Jul -- works on frozen vars too
```

This is the way to get a colon-free timestamp for filenames, since the
default `$(DATETIME)` (`2026-07-07 14:30:00`) contains colons and spaces.

## Environment variables

Access OS environment variables with `$(env.NAME)` syntax. This is
especially useful in config files for values that differ per machine:

```json
"serial": {"port": "$(env.TERMAPY_PORT|COM4)"}
```

The `|` inside the `$(env.NAME|...)` provides a fallback **when the
env variable is unset**. Without a fallback, a reference to an unset
variable in a REPL command is an error. In a config value, the reference
stays as it is.

### Env expansion composes with port-resolution fallback

For the `port` field specifically, there is a second, independent `|`, at
the port-resolution layer. At open time, termapy splits the `port` value on
`|`. It then tries each candidate in order. A candidate is a device name or a
USB serial number. The two
layers compose cleanly. Env expansion runs first, then port resolution:

```json
"serial": {"port": "$(env.DEVICE_SN)|COM3"}
```

- `$(env.DEVICE_SN)` expands to the env value (or stays as the
  placeholder if unset).
- The resulting string goes to port resolution. It tries the SN
  first, and `COM3` if the SN does not match.

Both forms are valid and do slightly different things:

- `"port": "$(env.DEVICE_SN|COM4)"` -- env-layer fallback. If
  `DEVICE_SN` is unset, the value is literally `COM4`.
- `"port": "$(env.DEVICE_SN)|COM3"` -- port-resolution fallback. Port
  resolution tries the env value first, whatever it is, even a wrong SN.
  If resolution fails, it tries `COM3`. This is the idiomatic form for
  port specs.

### Env vars never reach the wire automatically

`$(env.NAME)` expands in config values, like `port` above. It also expands
in REPL commands, such as `/print $(env.HOME)` and `/var.set x $(env.TOKEN)`.
It does **not expand in bare device commands**. If you type
`AT+X=$(env.SECRET)`, termapy sends the literal text, never the value. So
environment secrets stay off the serial wire.

The `on_connect_cmd` family (`on_connect_cmd`, `tui_`/`cli_`/`mcp_on_connect_cmd`)
follows exactly this rule. termapy dispatches the command as if you had typed
it. So `/`-commands in it expand `$(env.X)`, and device commands do not.
termapy deliberately does **not** expand these fields when it loads the
config.

To use an env value in a device command at connect time:

1. In a `.run` file, copy the env value into a user variable:
   `/var.set TOKEN $(env.TOKEN)`.
2. In the same file, use the user variable in the device command:
   `AT+KEY=$(TOKEN)`.
3. Point the field at `/run <name>`.

This works because `$(NAME)` user variables *do* expand on the wire. The
`.run` file is needed because a field holds only one command.

See [ports.md](ports.md#when-your-com-number-keeps-changing) for the full port-spec
grammar, and [Using with Git](using-git.md) for team workflow
details.

| Command              | Description                              |
| -------------------- | ---------------------------------------- |
| `/env.list {pattern}`| List environment variables               |
| `/env.set <n> <v>`   | Set a session-scoped environment variable|
| `/env.reload`        | Re-snapshot variables from the OS        |

## Template placeholders

Curly-brace `{}` placeholders are **per-script-run stamps**: the
auto-incrementing sequence counters plus this run's start time and elapsed
time. They are the counterpart to `$(NAME)` variables, which substitute
**ambient values** (config, environment, wall-clock). The rule:

- `{}` = per-run: counters (`{seqN}`), run start (`{starttime}`), elapsed
  (`{elapsed}`). Refreshed at each outermost script boundary.
- `$()` = ambient: everything else, including the wall clock. For a
  current-time stamp use `$(DATETIME:...)`, not a `{}` placeholder.

```text
/ss.svg capture_{seq1+}          # capture_1.svg, capture_2.svg, ...
AT+READ {seq2+}                  # independent counter
/print done in {elapsed}
```

| Placeholder   | Description                                                 |
| ------------- | ----------------------------------------------------------- |
| `{seqN+}`     | Increment counter N (1--9) and substitute the new value     |
| `{seqN}`      | Substitute counter N without incrementing                   |
| `{starttime}` | This run's start stamp, frozen at script (or app) start     |
| `{elapsed}`   | Time since start (e.g. `1.5s`, `2h`), via the duration formatter |

`seq1` is the top level. Incrementing counter N resets all deeper
(higher-numbered) counters to 0. So incrementing an outer level restarts the
inner ones. Inside a run, `{starttime}` and `{elapsed}` measure from script
start. Typed interactively, they measure from app start.

| Command      | Description                       |
| ------------ | --------------------------------- |
| `/seq`       | Show all sequence counter values  |
| `/seq.reset` | Reset all counters to zero        |

## Variable commands

| Command                     | Description                                 |
| --------------------------- | ------------------------------------------- |
| `/var` (or `/var.list`)     | List every variable as a table: name, kind, value |
| `/var NAME`                 | Show one variable                           |
| `/var.set <NAME> <v>`       | Set a variable to a literal value           |
| `/var.capture <NAME> cmd=<cmd>` | Run cmd and store its answer as NAME |
| `/var.clear`                | Clear all user variables                    |

## Escaping

Use `\$` to prevent expansion:

```text
/print \$(ADDR) = $(ADDR)     # prints: $(ADDR) = 01
```

To send a line with no expansion at all, use `/term.send`. To send the text
with no line ending either, use `/term.raw`:

```text
/term.send $(GPS),NMEA,0      # sends literal $(GPS),NMEA,0 and the line ending
/term.raw $(GPS),NMEA,0            # sends literal $(GPS),NMEA,0 and nothing after it
```

## Scope

User variables persist until a config loads, which starts clean. A script
is not a load. However the script was launched, it sees the user variables.
What it sets stays after it ends. For a known start, make `/cfg.load` the
script's first line. To clear them manually, use `/var.clear`.

---
