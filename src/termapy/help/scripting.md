# Scripting

Click the **Run** button in the title bar or use `/run <filename>` to work
with scripts (bare `/run` in the CLI lists them).  The picker lists
scripts newest first with size, last-updated age, and each script's
title, and has six actions:

- **Run:** execute the highlighted script
- **Edit:** open the highlighted script in the editor
- **New:** create a new script (opens the editor with a template)
- **Rename:** rename the highlighted script (`.run` is kept; never overwrites)
- **Delete:** delete the highlighted script, after a yes: it runs `/run.delete <name>`
- **Cancel:** close the picker

Rename and Delete leave the picker open: the list refreshes in place, the
highlight on the renamed script or on the next one after a delete, so
several scripts can be tidied in one visit.  The Proto picker works the
same way.

![Script picker](img/doc_21_script_picker.svg)

The script editor provides syntax highlighting (bash-style) for comments
and a name field. Scripts are saved with a `.run` extension in the per-config
`run/` folder.

![Script editor with template](img/doc_22_script_editor.svg)

## Script file format

- Serial commands (sent to the device)
- `/` prefixed REPL commands (delays, screenshots, print, etc.)
- Comments (lines starting with `#`)
- Blank lines (ignored)
- Sequence counters with `{seqN+}` for auto-incrementing values

A leading `#` comment block (lines 1..N, ending at the first blank or
non-comment line) is the script's docstring: the first line is its title
(`# Status Check`), shown beside the name by `/run.list` and the Run picker;
the lines after it describe the script, and the whole block is what
`/run.help <script>` prints. A `.pro` file opens the same way, and declares
its title again as `name = "..."` for `/proto.run`.

Scripts are UTF-8 text. termapy neither runs nor edits a `.run` or `.pro`
file saved another way, and names the line to look at:
`bad.run is not UTF-8 text (line 2, byte 0xB0); save it as UTF-8`.

## Watching a run: `/run --echo`

A script runs quiet: its command lines are not echoed, only their output,
so a script does not flood the prompt with its own text. To follow along,
add `--echo` and each line prints as it runs, as if typed:

```text
/run --echo smoke_test
demo> /print one
  one
demo> /mem.dump gTemp 16
  1B 00 ...
```

`--echo` turns command echo on for that run only, regardless of the
session's `echo_repl` setting, and restores it when the script ends. It
pairs with `/run.verbose`, which adds a per-line `[step/total] (time)`
progress line, and with the output level, so `/run.verbose --echo` shows
the command, its full verbose output, and the timing. Useful when a script
misbehaves and you need to see which line did what.

## While a script runs

`/run` ends when its script does, and fails with the count when a line
failed (`Error: checks.run: 2 lines failed`), in the TUI as at the CLI.
A run that a stop, a script error or a Ctrl+C ended early fails too:
`Error: checks.run did not finish`. With `--json` the run is data: the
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
for 100 ms; a device's error reply fails its line only in JSON mode
(`/term.request on`) or with the line's own `--json`. `failures` holds a
nested script's failed lines too, each with its own `path`, so a script can
capture a run and judge it: `$(R) <- /run inner --json`, then
`/assert R.data.failed == 0`, or read `R.data.failures.0.error`. A nested
run's failed lines count once, in the run that holds it.
In the TUI a command you start meanwhile, from a clicked link, waits for
the script and then runs, so it never lands between the script's lines:
`/port.info runs when checks.run finishes.` One waits at a time. Escape
stops the script and drops the waiting command, which stays in the
history. A line entered just after a connect waits the same way for the
config's on-connect commands, and a connect inside a script sends them
before the script's next line.

## Recording a session

The fastest way to make a `.run` script is to record what you typed.

- **TUI:** click the **Record** button next to the REPL prompt, enter
  a filename, run the commands, click **Stop**.  Hide the button with
  `record_enabled: false` in your config.
- **CLI / MCP:** `/run.record <filename>` starts, bare `/run.record`
  stops.  Same lifecycle, no button.

Only successful dispatches land in the file -- failed commands,
typos, and `/run.record` itself are skipped.  The target file is
refused if it already exists (delete or pick a new name).  Add a `#`
docstring at the top of the recorded file and it becomes self-describing
in `/run.list` and `/run.help`.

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

`/run.last 2` runs lines 2 and 1 again, in the order you typed them. Each
command is echoed as it runs, as `/run --echo` does; a device line echoes
as your `echo` setting says, as it did when you typed it. Escape stops the
replay, and so does the first line that fails. In the TUI, clicking a
number puts `/run.last N` in the prompt for you to run.

The list is what you typed, line for line. A typed `/run my_script` is one
line: replaying it runs the script again, and the script runs its own
steps. The lines inside a script are never listed, nor a paste, nor
`/run.last` itself.

`/run.last` is a convenience for the prompt, not a script command: a
script that runs it is refused (`Not available in a script.`), and so is
a replay inside a replay.

Only a line that succeeded gets a number. A failed one is listed with its
error and never replays: fix it from the Up-arrow history instead. Each
config keeps its own list while termapy runs; a restart starts every list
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

Keywords use `key=value` syntax (spaces around `=` are OK). `match=` must be
last -- everything after it is the pattern.

`/expect` also searches lines that arrived before it ran, so a fast reply is
not missed, back to the start of the script: output from before the script
never answers it. A match consumes the output up to and including the
matched line: two `AT` / `/expect match=OK` pairs in a row each wait for
their own `OK`.

`fail=` ends the wait on an error reply instead of waiting out the timeout:
`/expect timeout=5s fail=ERROR match=OK` fails the moment the device answers
`ERROR`, and the message names the line. A line that contains both fails, so
`ERROR: not OK` is an error. The `fail=` text cannot hold a space (keywords
split on spaces); in `/expect.regex` write `\s` for one, as in
`fail=\+CME\sERROR`. Regex covers the other shapes: `^OK$` is the whole
line, `OK$` its end, `ERROR|FAIL` either. Each line is compared as the
device sent it, without its line ending.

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
  in its own type (`true`, `null`, a number, a string). A plain variable
  is read as a number or a boolean when the value is written as one, so
  a captured `on` equals `true` and `0x2580` equals `9600`.
- **`msg=`:** names the check, to the end of the line.

A check is one comparison: quote a value that holds an operator such as
`==`. Other words are text, so `/assert V == not ready` needs no quotes.
A miss fails the line and stops the script. A miss of `/assert.soft`
fails the line too, but the script goes on, and `/assert.results`
reports every check, failing when one failed:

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
and `termapy -e "/run <script>"` exit 1 when a check failed, hard or soft,
any other line did, or the run ended early, so a pytest test or a CI step
can run a script and read the exit status.

For an agent or a station record, `/assert.results --json` lists every
check in the order it ran, passed or not, beside the counts. `actual` is
what the check read: a JSON field in its own type, a variable's text as
text. A pass has a `null` reason, a check without `msg=` a `null` message,
and a path that led nowhere a `null` actual:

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

This saves a CSV, named for the config, to the `prof/` folder with the time
of each line. With `--json` the run's data is `/run`'s, with the file as
`csv`, and `> file` keeps it:

```text
/run.profile smoke_test --json > smoke_test.json
```

writes the envelope to `cap/smoke_test.json`. `/run.profile.cmd` answers
the command's time as its value.

| Command                      | Description                              |
| ---------------------------- | ---------------------------------------- |
| `/run.profile <script>`      | Run script with per-line timing          |
| `/run.profile.cmd <command>` | Profile a single command                 |

The CSVs are listed, printed and opened with the per-folder file commands
(`/run.profile.list`, `.dump`, `.show`); see the command reference.

## Output levels

A single dial controls how loud commands are. Four monotonic levels:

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

The flag and the suffix mean the same. A silent call is not echoed either
way, and a connect or disconnect banner (`Connected: COM9`) is the command's
output, so `/port.disconnect --quiet` closes the port without one. The
session log keeps the banner.

Set the level at startup with `--silent`, `--quiet`, or `--verbose` on the
`termapy` command line.

## JSON output: `/term.request on`, or `--json` per call

`/term.request on` is the session's structured dial: **everything** answers
in JSON -- bare device commands as request/response envelopes, termapy
commands as result envelopes.  The device/termapy demarcation is deliberately
invisible; the session is either in JSON mode or in prose mode.

For a single call in a prose-mode session, every command also accepts
`--json`, or a `.json` suffix on its name (`/port.list.json`, as `.quiet` is
for `--quiet`), which renders that one result as an envelope:

```text
/port.list --json
{"cmd": "/port.list", "success": true, "error": "", "value": 2,
 "data": [{"device": "COM3", ...}], "output_lines": [], "elapsed_s": 0.02}
```

`value` is one scalar in its own type: a list's row count as a number, a
switch as a boolean, text as a string.  `data` carries the structured form,
with no rows of text beside it:

- **Every list** (`/port.list`, `/port.chip.list`, `/proto.crc.list`, the
  folder listings `/run.list` / `/cap.list` / `/ss.list` / `/proto.list` /
  `/plugin.list` as `{name, bytes, mtime, age_s}` records, `mtime` ISO-8601
  and `age_s` seconds, ...) is a list of records -- except where each item
  is one value under a unique name: `/env.list` is `{NAME: value}` and
  `/port.chip.<field> *` is `{device: value}`, so you look a name up.
- **Every status page** (`/mcp.info` with the server's `pid`, `/term.info`,
  `/port.info`, `/mem.info`, `/sym.info`, `/profile.info`, `/seq`, ...) is
  one record of real values; `/port.chip *` is a list of them.
- **A query or measurement with more than one fact** is one record:
  `/port.mode` and `/port.baud_rate` (`{"baud_rate": 115200, "custom": false, ...}`),
  `/ping` (every round trip, `null` for a timeout, and the stats over the
  replies), `/cap.wire` (both directions as counts, hex and text),
  `/expect.regex` (the line and its `groups` and `named` captures),
  `/proto.crc.detect` (crcglot's own result), and `/run` (the script's
  full `path`, its `failed` lines and whether it `finished`).
- `/cfg <key>` answers the key's value with its JSON type, a container as
  the structure itself.
- `/var`, `/port.usb` and profile-mapped device commands have their own shapes.

In every shape a fact termapy does not have is `null`, and so is a float
that is not a number: `/mem.read 0x1000 f32` on erased flash prints `nan`,
and its JSON says `null` with the bytes in `bytes_hex`.

For everything else it
is `null` and the command's rendered answer arrives in `output_lines` (markup
flattened to plain text) -- `/help --json` is one envelope containing the
help text, nothing printed outside it.  Errors arrive in the `error` field
rather than as a separate red line.  The level flags decide how much, the
flag only the shape: `--json --quiet` prints the envelope with only the
answer's lines in `output_lines`, and `--json --silent` prints nothing
(scripts still read `value`).
From a shell, `termapy -e "/port.list --json"` pipes cleanly to `jq`.

On a bare device line, `--json` is the one-call form of the request/response
dial: `MEM.R 0x1000 2 --json` sends the line, waits for the reply, and returns
it in `value` -- exactly what `/term.request on` does for every line.  Without
the flag a bare line is a plain send, and the reply arrives in the scrollback.
In the TUI and a script's transcript the request shows above the envelope as
`{"cmd": ...}`; a `termapy -e` one-shot prints the envelope alone.

For plugin authors: `ctx.result()` is the answer, `ctx.output()` is bulk
data, `ctx.status()` is progress chatter. Each gates on the active level.
Handlers that produce scriptable data must call `CmdResult.ok(value=...)`
so silent mode is useful.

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
