# Scripting

To work with scripts, click the **Run** button in the title bar or use
`/run <filename>`. In the CLI, bare `/run` lists them. The picker lists
scripts newest first, with size, last-updated age and each script's title.
It has six actions:

- **Run:** execute the highlighted script
- **Edit:** open the highlighted script in the editor
- **New:** create a new script (opens the editor with a template)
- **Rename:** rename the highlighted script (`.run` is kept; never overwrites)
- **Delete:** delete the highlighted script, after a yes: it runs `/run.delete <name>`
- **Cancel:** close the picker

Rename and Delete leave the picker open. The list refreshes in place. The
highlight sits on the renamed script, or on the next one after a delete. So
you can tidy several scripts in one visit. The Proto picker works the same
way.

![Script picker](img/doc_21_script_picker.svg)

The script editor provides syntax highlighting (bash-style) for comments
and a name field. termapy saves scripts with a `.run` extension in the
per-config `run/` folder.

![Script editor with template](img/doc_22_script_editor.svg)

## Script file format

- Serial commands (sent to the device)
- `/` prefixed REPL commands (delays, screenshots, print, etc.)
- Comments (lines starting with `#`)
- Blank lines (ignored)
- Sequence counters with `{seqN+}` for auto-incrementing values

A leading `#` comment block is the script's docstring. The block is lines
1..N, and ends at the first blank or non-comment line:

- The first line is the script's title (`# Status Check`). `/run.list` and
  the Run picker show it beside the name.
- The lines after it describe the script.
- `/run.help <script>` prints the whole block.

A `.pro` file opens the same way, and declares its title again as
`name = "..."` for `/proto.run`.

Scripts are UTF-8 text. termapy neither runs nor edits a `.run` or `.pro`
file saved another way, and names the line to look at:
`bad.run is not UTF-8 text (line 2, byte 0xB0); save it as UTF-8`.

## Watching a run: `/run --echo`

A script runs quiet: termapy shows the output of its command lines, but does
not echo the lines. So a script does not flood the prompt with its own text.
To follow along, add `--echo`. Each line then prints as it runs, as if typed:

```text
/run --echo smoke_test
demo> /print one
  one
demo> /mem.dump gTemp 16
  1B 00 ...
```

`--echo` turns command echo on for that run only, regardless of the
session's `echo_repl` setting. It restores the setting when the script ends.
It pairs with `/run.verbose`, which adds a per-line `[step/total] (time)`
progress line, and with the output level. So `/run.verbose --echo` shows the
command, its full verbose output and the timing. This helps when a script
misbehaves and you need to see which line did what.

## While a script runs

`/run` ends when its script does. When a line failed, `/run` fails with the
count (`Error: checks.run: 2 lines failed`), in the TUI as at the CLI. A run
that a stop, a script error or a Ctrl+C ended early fails too:
`Error: checks.run did not finish`. With `--json`, the run is data: the
count, whether it finished, each line it ran and every failure:

```text
{"path": "...checks.run", "failed": 1, "finished": true, "total": 2, "ran": 2,
 "csv": null,
 "lines": [{"line": 2, "cmd": "AT+INFO", "success": true,
            "elapsed_s": 0.116, "error": null},
           {"line": 4, "cmd": "/assert V contains v78 msg=Version",
            "success": false, "elapsed_s": 0.0002,
            "error": "Assert failed: Version: got \"Bassomatic v77\""}],
 "failures": [{"path": "...checks.run", "line": 4,
               "cmd": "/assert V contains v78 msg=Version",
               "error": "Assert failed: Version: got \"Bassomatic v77\""}]}
```

`line` is the line in the file, and `cmd` the line as written, before
`$(...)` expands. A device line's time runs until its reply has been quiet
for 100 ms. A device's error reply fails its line only in JSON mode
(`/term.request on`), or with the line's own `--json`. `failures` holds a
nested script's failed lines too, each with its own `path`. So a script can
capture a run and judge it: `$(R) <- /run inner --json`, then
`/assert R.data.failed == 0`, or read `R.data.failures.0.error`. A nested
run's failed lines count once, in the run that holds it.

In the TUI, a command you start meanwhile, from a clicked link, waits for the
script and then runs. So it never lands between the script's lines:
`/port.info runs when checks.run finishes.` One waits at a time. Escape stops
the script and drops the waiting command, which stays in the history. A line
entered just after a connect waits the same way for the config's on-connect
commands. A connect inside a script sends them before the script's next line.

## Recording a session

The fastest way to make a `.run` script is to record what you typed.

- **TUI:**

  1. Click the **Record** button next to the REPL prompt.
  2. Enter a filename.
  3. Run the commands.
  4. Click **Stop**.

  To hide the button, set `record_enabled: false` in your config.
- **CLI / MCP:** `/run.record <filename>` starts, and bare `/run.record`
  stops. The lifecycle is the same, with no button.

Only successful dispatches land in the file. termapy skips failed commands,
typos and `/run.record` itself. It refuses a target file that already
exists: delete it, or pick a new name. When you add a `#` docstring at the
top of the recorded file, the file becomes self-describing in `/run.list`
and `/run.help`.

Each command goes in the file with its `/`, as a script spells it. A
device line you type goes in as `/term.send <line>`, so the replay sends
the same line.

## Replaying what you typed: `/run.last`

To run the last few commands again without retyping them or writing a
script, list them with bare `/run.last`:

```text
demo> /run.last
  typed in demo - 4 lines
  #  COMMAND     RESULT
  -  ----------  -----------------------
  3  /port.info  ok
  2  AT+VER      ok
     /nosuch     Unknown command: nosuch
  1  AT+STATUS   ok
```

`/run.last 2` runs lines 2 and 1 again, in the order you typed them. termapy
echoes each command as it runs, as `/run --echo` does. A device line echoes
as your `echo` setting says, as it did when you typed it. Escape stops the
replay, and so does the first line that fails. In the TUI, clicking a number
puts `/run.last N` in the prompt for you to run.

The list is what you typed, line for line. A typed `/run my_script` is one
line: replaying it runs the script again, and the script runs its own
steps. The list never holds the lines inside a script, a paste, or
`/run.last` itself.

`/run.last` is a convenience for the prompt, not a script command. termapy
refuses it in a script (`Not available in a script.`), and refuses a replay
inside a replay.

Only a line that succeeded gets a number. A failed one is listed with its
error, and never replays: fix it from the Up-arrow history instead. Each
config keeps its own list while termapy runs. A restart starts every list
empty.

## Script commands

| Command | Description |
|---------|-------------|
| `/delay <duration> {msg=<text>}` | Pause execution (e.g. `500ms`, `2s`, `1.5s`). `msg=` prints what the wait is for when it starts, the rest of the line with no quotes: `/delay 2s msg=Waiting for reboot...`. Escape or Ctrl+C cancels it and the script. |
| `/expect {timeout=<dur>} {fail=<text>} match=<text>` | Wait for a serial line containing `<text>` (default 5s). A timeout fails the line and stops the script; so does a line containing the `fail=` text, as soon as it arrives. |
| `/expect.regex {timeout=<dur>} {fail=<pattern>} match=<pattern>` | Same, but both patterns are regexes. |
| `/assert <name> <op> <value> {msg=<text>}` | Check a variable or a field of its JSON. A miss fails the line and stops the script; see [Checking values](#checking-values-assert). |
| `/assert.soft <name> <op> <value> {msg=<text>}` | The same check; a miss fails the line too, but the script goes on. |
| `/assert.results` | Report the checks since the script started; fails when one failed. |
| `/confirm {message}` | Ask Yes/Cancel: a dialog in the TUI, a y/n prompt at a CLI terminal, yes under `-y`, no under `--no`, else no. Canceling stops the script. |
| `/run <script>` | Run a nested script (max 5 levels deep) |
| `/run.profile <script>` | Run nested script with per-line timing |
| `/run.rename <old> <new>` | Rename a script (`.run` is kept; never overwrites) |

Keywords use `key=value` syntax (spaces around `=` are OK). Put `match=`
last: everything after it is the pattern.

`/expect` also searches lines that arrived before it ran, back to the start
of the script, so it does not miss a fast reply. Output from before the
script never answers it. A match consumes the output up to and including the
matched line. So two `AT` / `/expect match=OK` pairs in a row each wait for
their own `OK`.

`fail=` ends the wait on an error reply, instead of waiting out the timeout.
`/expect timeout=5s fail=ERROR match=OK` fails the moment the device answers
`ERROR`, and the message names the line. A line that contains both fails, so
`ERROR: not OK` is an error. The `fail=` text cannot hold a space, because
keywords split on spaces. In `/expect.regex`, write `\s` for one, as in
`fail=\+CME\sERROR`. Regex covers the other shapes: `^OK$` is the whole line,
`OK$` its end, `ERROR|FAIL` either. termapy compares each line as the device
sent it, without its line ending.

## Checking values: `/assert`

`/assert` checks a captured value, or a field of a captured JSON answer,
and prints `PASS` when it holds:

```text
$(B) <- /port.baud_rate
/assert B == 115200
$(R) <- /port.baud_rate --json
/assert R.success == true
/assert R.data.baud_rate >= 9600 msg=Baud rate set
```

- **Name:** a variable, written without `$( )`. A dotted path reads a
  field of its JSON, and a number is a list position counted from 0:
  `R.data.cells.1` is the second cell.
- **Operator:** `==` `!=` `<` `<=` `>` `>=` `matches` `contains`. The
  ordering operators take numbers, `matches` searches text for a regex,
  and `contains` finds a substring, a list item or an object's key.
- **Value:** runs to `msg=` and expands `$(NAME)`. A JSON value compares
  in its own type (`true`, `null`, a number, a string). When you write the
  value as a number or a boolean, termapy reads a plain variable as that
  type. So a captured `on` equals `true`, and `0x2580` equals `9600`.
- **`msg=`:** names the check, to the end of the line.

A check is one comparison, so quote a value that holds an operator such as
`==`. Other words are text, so `/assert V == not ready` needs no quotes.
A miss fails the line and stops the script. A miss of `/assert.soft` fails
the line too, but the script goes on. `/assert.results` reports every check,
and fails when one failed:

```text
# Device Check
$(V) <- AT+INFO
/assert.soft V contains Bassomatic msg=Device answers
$(T) <- AT+TEMP
/assert.soft T matches TEMP: \d+\.\dC msg=Temperature reads
$(R) <- /port.baud_rate --json
/assert.soft R.data.baud_rate == 115200 msg=Baud rate
/assert.results
```

The record starts empty with each script (a nested `/run` adds to its
caller's), each config load and `/assert.reset`. `termapy --run <script>`
and `termapy -e "/run <script>"` exit 1 in these cases:

- a check failed, hard or soft
- any other line failed
- the run ended early

So a pytest test or a CI step can run a script and read the exit status.

For an agent or a station record, `/assert.results --json` lists every check
in the order it ran, passed or not, beside the counts. `actual` is what the
check read: a JSON field in its own type, a variable's text as text. These
are `null`:

- the reason, for a pass
- the message, for a check without `msg=`
- the actual, for a path that led nowhere

```text
{"passed": 1, "failed": 1, "total": 2, "checks": [
  {"passed": true, "msg": "Device answers", "check": "V contains Bassomatic",
   "actual": "Bassomatic v77", "reason": null},
  {"passed": false, "msg": "Baud rate", "check": "R.data.baud_rate == 9600",
   "actual": 115200, "reason": "got 115200"}]}
```

## Profiling

Run a script with per-line timing to find slow spots:

```text
/run.profile smoke_test
```

This saves a CSV, named for the config, to the `prof/` folder, with the time
of each line. With `--json`, the run's data is `/run`'s, with the file as
`csv`. `> file` keeps it:

```text
/run.profile smoke_test --json > smoke_test.json
```

writes the envelope to `cap/smoke_test.json`. `/run.profile.cmd` answers
the command's time as its value.

| Command                      | Description                              |
| ---------------------------- | ---------------------------------------- |
| `/run.profile <script>`      | Run script with per-line timing          |
| `/run.profile.cmd <command>` | Profile a single command                 |

The per-folder file commands (`/run.profile.list`, `.dump`, `.show`) list,
print and open the CSVs. See the command reference.

## Output levels

A single dial controls how loud commands are. It has four monotonic levels:

| Level     | Result | Output | Status | Use                                       |
| --------- | :----: | :----: | :----: | ----------------------------------------- |
| `silent`  |   —    |   —    |   —    | scripts reading only `CmdResult.value`    |
| `quiet`   |   ✓    |   —    |   —    | show the answer, drop the rest            |
| `normal`  |   ✓    |   ✓    |   —    | default                                   |
| `verbose` |   ✓    |   ✓    |   ✓    | show progress chatter and timing          |

A table or status page is a command's answer, so `quiet` shows it:
`/var.quiet` is the variable table and `/port.mode.quiet` is `115200 8N1`.

Set the session default with `/term.output <level>`. Override for a single
call with `cmd --<level>` or `cmd.<level>`:

```text
/term.output quiet              # session default
/cfg baud_rate                  # shows 115200
/help port --verbose            # one call back to verbose
/cap.dump capture.bin --silent  # run, drop output, only value returns
```

The flag and the suffix mean the same. Either way, termapy does not echo a
silent call. A connect or disconnect banner (`Connected: COM9`) is the
command's output, so `/port.disconnect --quiet` closes the port without one.
The session log keeps the banner.

Set the level at startup with `--silent`, `--quiet`, or `--verbose` on the
`termapy` command line.

## JSON output: `/term.request on`, or `--json` per call

`/term.request on` is the session's structured dial: **everything** answers
in JSON. Bare device commands answer as request/response envelopes, and
termapy commands as result envelopes. The device/termapy demarcation is
deliberately invisible: the session is either in JSON mode or in prose mode.

For a single call in a prose-mode session, every command also accepts
`--json`. It also accepts a `.json` suffix on its name (`/port.list.json`, as
`.quiet` is for `--quiet`). Either one renders that one result as an
envelope:

```text
/port.list --json
{"cmd": "/port.list", "success": true, "error": "", "value": 2,
 "data": [{"device": "COM3", ...}], "output_lines": [], "elapsed_s": 0.02}
```

`value` is one scalar in its own type: a list's row count as a number, a
switch as a boolean, text as a string.  `data` carries the structured form,
with no rows of text beside it:

- **Every list** is a list of records: `/port.list`, `/port.chip.list`,
  `/proto.crc.list`, and so on. The folder listings (`/run.list` /
  `/cap.list` / `/ss.list` / `/proto.list` / `/plugin.list`) are
  `{name, bytes, mtime, age_s}` records, with `mtime` ISO-8601 and `age_s` in
  seconds. The exception is a list where each item is one value under a
  unique name. `/env.list` is `{NAME: value}` and `/port.chip.<field> *` is
  `{device: value}`, so you look a name up.
- **Every status page** (`/mcp.info` with the server's `pid`, `/term.info`,
  `/port.info`, `/mem.info`, `/sym.info`, `/profile.info`, `/seq`, ...) is
  one record of real values. `/port.chip *` is a list of them.
- **A query or measurement with more than one fact** is one record:

  - `/port.mode` and `/port.baud_rate` (`{"baud_rate": 115200, "custom": false, ...}`)
  - `/ping`: every round trip, `null` for a timeout, and the stats over the
    replies
  - `/cap.wire`: both directions as counts, hex and text
  - `/expect.regex`: the line and its `groups` and `named` captures
  - `/proto.crc.detect`: crcglot's own result
  - `/run`: the script's full `path`, its `failed` lines and whether it
    `finished`

- `/cfg <key>` answers the key's value with its JSON type, a container as
  the structure itself.
- `/var`, `/port.usb` and profile-mapped device commands have their own shapes.

In every shape, a fact termapy does not have is `null`, and so is a float
that is not a number. `/mem.read 0x1000 f32` on erased flash prints `nan`,
and its JSON says `null` with the bytes in `bytes_hex`.

For everything else, `data` is `null`, and the command's rendered answer
arrives in `output_lines` (markup flattened to plain text). For example,
`/help --json` is one envelope containing the help text, with nothing printed
outside it. Errors arrive in the `error` field, rather than as a separate red
line. The level flags decide how much, and the flag only the shape:

- `--json --quiet` prints the envelope with only the answer's lines in
  `output_lines`.
- `--json --silent` prints nothing (scripts still read `value`).

From a shell, `termapy -e "/port.list --json"` pipes cleanly to `jq`.

On a bare device line, `--json` is the one-call form of the request/response
dial. `MEM.R 0x1000 2 --json` sends the line, waits for the reply, and returns
it in `value`. That is exactly what `/term.request on` does for every line.
Without the flag, a bare line is a plain send, and the reply arrives in the
scrollback. In the TUI and a script's transcript, the request shows above the
envelope as `{"cmd": ...}`. A `termapy -e` one-shot prints the envelope
alone.

For plugin authors: `ctx.result()` is the answer, `ctx.output()` is bulk
data, `ctx.status()` is progress chatter. Each gates on the active level. A
handler that produces scriptable data must call `CmdResult.ok(value=...)`,
so that silent mode is useful.

## Example script

```text
# smoke_test.run -- quick device check
AT
/expect match=OK
AT+INFO
/expect timeout=2s match=Bassomatic
AT+TEMP
/expect.regex timeout=2s match=\d+\.\d+C
AT+STATUS
/ss.svg smoke_{seq1+}
```
