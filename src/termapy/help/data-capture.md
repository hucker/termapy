# Data capture

Capture serial output to files without interrupting normal display or logging.

`/cap.stop` ends a capture early. Every capture ends with one line naming the
file, its size and, for text and structured captures, its lines:
`Capture complete: cap/log.txt (1.2 KB, 40 lines in 3.0s)`. `/cap.stop`'s
value is the bytes written, and its data the file, bytes, lines and seconds.
The line is its answer, so `/cap.stop --json` holds it in `output_lines` and
`--silent` prints nothing. With no capture running it says so.

While a capture runs, its file is the capture's. These fail if they name
that file:

- a `>` or `>>`
- `/cap.out`
- `/cap.poll --overwrite`
- `/cap.rename`
- `/cap.delete`

Each fails with `File in use: log.txt (the running capture writes it)` and
changes nothing. `/cap.stop` frees the file. Closing the port ends the
capture too.

## Text capture (timed)

```text
/cap.text <file> timeout=<dur> {mode=new|append} {echo=on|off} {cmd=... (must be last)}
/cap.stop
```

File is always the first argument. All keywords can appear in any order,
except `cmd=`. `cmd=` must be last, because it consumes everything after it.
Mode defaults to `new`. Duration: e.g. `2s`, `500ms`.
The capture ends when that time is up, even if the device sends nothing.
termapy writes the data as ANSI-stripped text, one line at a time.

```text
/cap.text log.txt timeout=3s cmd=AT+INFO
/cap.text session.txt timeout=10s mode=append
```

## Binary capture (raw bytes)

```text
/cap.bin <file> bytes=<N> {mode=new|append} {timeout=<dur>} {cmd=... (must be last)}
/cap.stop
```

Captures raw binary bytes straight to a file. It ends at `bytes=`, or when
`timeout=` runs out, with the bytes that came by then.

```text
/cap.bin raw.bin bytes=256 cmd=read_all
```

This records what the device sends for one capture. To log every byte in both directions for a whole session, see [Logging the raw traffic](ports.md#logging-the-raw-traffic).

## Structured capture (format spec to CSV)

```text
/cap.struct <file> fmt=<spec> records=<N> {mode=new|append} {sep=comma|tab|space} {echo=on|off} {timeout=<dur>} {cmd=... (must be last)}
/cap.hex   <file> fmt=<spec> records=<N> {mode=new|append} {sep=comma|tab|space} {echo=on|off} {timeout=<dur>} {cmd=... (must be last)}
/cap.stop
```

Use `fmt=` with the format spec language to define the record structure.
`/cap.struct` reads raw bytes; `/cap.hex` reads hex-encoded text lines.
Byte ranges are 1-based. Omit names for unnamed columns.

![Structured capture with echo](img/doc_12_cap_struct.svg)

- `records=N`: number of records (record size derived from format spec)
- `bytes=N`: alternative; total bytes (must be a multiple of record size)
- `sep=comma|tab|space`: column separator (default comma, produces CSV)
- `echo=on|off`: print formatted values to terminal (default off)
- `mode=new|append`: file mode (default new)
- Header row written when columns have names (e.g. `Temp:U1-2`)

## Format spec examples

```text
# Single unsigned 16-bit column (big-endian)
/cap.struct data.csv fmt=Val:U1-2 records=50 cmd=AT+BINDUMP u16 50

# Mixed-type record: string + integers + float (little-endian)
/cap.struct mixed.csv fmt=Label:S1-10 Counter:U11 Val16:U13-12 Val32:U17-14 Temp:F21-18 records=20 cmd=AT+BINDUMP 20

# Raw-byte records rendered as hex columns (still /cap.struct)
/cap.struct packets.csv fmt=Header:H1-4 Payload:H5-20 records=100 cmd=stream

# Tab-separated with echo
/cap.struct log.tsv fmt=A:U1-2 B:F3-6 records=100 sep=tab echo=on cmd=read

# Raw binary (no format spec)
/cap.bin raw.bin bytes=256 cmd=read_all
```

## Timed polling: `/cap.poll`

```text
/cap.poll {count=N} {delay=<dur>} {file=<name>} {labels=<names>} {regex=<pattern>} {fmt=csv|json} {timeout=<dur>} {--overwrite} {--notime} cmd=<commands>
```

Runs commands on a schedule and collects their responses. Unlike the
other `/cap.*` variants, `/cap.poll` actively issues commands and records
each response as a row. The others passively capture device output.

Without `file=`, results go only to the terminal. With `file=`, results
also stream to a CSV or JSONL file.

Simplest form -- 60 samples at 1s intervals, terminal only:

```text
/cap.poll cmd=AT+TEMP
```

Multi-column, saved to file:

```text
/cap.poll count=30 file=readings cmd=AT+TEMP\nAT+RAMP
```

Extract a number from a prose response with a regex:

```text
/cap.poll count=10 regex=[-\d.]+ cmd=AT+TEMP
```

Defaults: `count=60`, `delay=1s`, `fmt=csv`, `timeout=1s`. To go as fast
as possible, use `delay=0`. Without `regex=`, the first sample must be a
numeric value, or the command aborts.

## A command's output to a file: `/cap.out`, `>` and `>>`

```text
/cfg.list > configs.txt
/term.info --json >> info.jsonl
/cap.out <file> {mode=new|append} cmd=<command>
```

End a termapy line with `> file` to write what the command prints to that
file in `cap/` instead of the screen. To add to the file's end instead, end
the line with `>> file`. The line is `/cap.out file mode=new cmd=<line>` (`mode=append`
for `>>`). The reply names the file in full.

An absolute path, or one with `..`, writes where it says. A confined
session (MCP, a `--web` session served to the network) refuses it.
`$(X) <- line > file` writes the file too, and the variable keeps its path.
termapy refuses a file name some OS cannot hold, such as `nul`, `aux.txt`
or `a:b`. It refuses such a name on every OS, here and for every capture;
see [Creating a new config](config.md#creating-a-new-config).

The command runs as typed and keeps its own flags. `--json` writes its JSON
envelope, one line per run, so a file of appended runs is JSON Lines. A
flag before `cmd=` is `/cap.out`'s own: `/cap.out --silent ...` prints no
reply.

A `>` inside quotes or inside a word is text. So is any `>` in a line for
the device, or in a command that takes its text as written. For example,
`/term.send ls > out.txt` goes to the device's shell. The line runs at
normal unless it names a level, whatever the session's level is. A command
that fails before printing leaves the file as it was. A device's reply is
`/cap.text cmd=`'s, not `/cap.out`'s.

## Format spec quick reference

| Format spec | C type     | Meaning                          |
| ----------- | ---------- | -------------------------------- |
| `U1`        | `uint8_t`  | 1 unsigned byte                  |
| `U1-2`      | `uint16_t` | 2-byte unsigned, big-endian      |
| `U2-1`      | `uint16_t` | 2-byte unsigned, little-endian   |
| `U1-4`      | `uint32_t` | 4-byte unsigned, big-endian      |
| `U1-8`      | `uint64_t` | 8-byte unsigned, big-endian      |
| `I1`        | `int8_t`   | 1 signed byte                    |
| `I1-2`      | `int16_t`  | 2-byte signed, big-endian        |
| `I1-4`      | `int32_t`  | 4-byte signed, big-endian        |
| `I1-8`      | `int64_t`  | 8-byte signed, big-endian        |
| `F1-4`      | `float`    | 4-byte IEEE 754 float            |
| `F1-8`      | `double`   | 8-byte IEEE 754 double           |
| `S1-10`     | `char[10]` | 10-byte ASCII string             |
| `H1-4`      |            | 4 bytes as hex (e.g. `0A1BFF03`) |

See [Protocol Testing](protocol-testing.md) for the full format spec language.

## Auto-numbered filenames

Use `$(n000)` in filenames for auto-incrementing sequence numbers.
The number of zeros sets the digit width (max 3). A counter file in `cap/`
tracks the last-used number across sessions, with rollover.

| Pattern     | Range   |
|-------------|---------|
| `$(n0)`     | 0-9     |
| `$(n00)`    | 00-99   |
| `$(n000)`   | 000-999 |

```text
/cap.text log_$(n000).txt timeout=3s cmd=AT+INFO
# → log_000.txt, log_001.txt, log_002.txt, ...
```

termapy saves bare filenames to the per-config `cap/` directory.
A progress bar and Stop button overlay the toolbar during capture:

![Capture in progress](img/doc_13_cap_progress.svg)

When a capture ends, the completion line reports the file, its size, and
the wall time it ran, e.g. `Capture complete: cap/log.txt (2.0 KB in 3.2s)`.
In the TUI, the file's name is a link. A click opens the file in your
viewer. With no desktop to open it on (over SSH), a click prints it in the
log window.

`/cap.list` lists the folder newest first with size and age (records under
`--json`). `/cap.rename <old> <new>` renames a file. The **Cap** button
opens the cap/ folder, or lists it where there is no desktop.
