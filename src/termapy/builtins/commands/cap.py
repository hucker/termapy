"""Built-in plugin: unified data capture - text, binary, struct, hex."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from termapy.defaults import cfg_value
from termapy.folder_ops import build_folder_subcommands, written_file_click
from termapy.folders import ensure_folder, new_file_name
from termapy.help_dynamic import compose, folder_line
from termapy.plugins import CapabilitySet, CmdResult, Command, UsageError, escape_markup
from termapy.plugins.params import EnumValue, ParamSpec
from termapy.plugins.views import Link, Piece, counted
from termapy.protocol import get_crc_registry, parse_format_spec
from termapy.scripting import parse_bool, parse_duration, resolve_seq_filename, value_text

if TYPE_CHECKING:
    from collections.abc import Callable

    from termapy.plugins import PluginContext

# Shared enum vocabularies for the declarative-param capture subcommands.
# ``mode`` maps to a file-open mode in the handler; ``on/off`` is a toggle.
# text/bin/wire/poll all use declarative params.  ONLY struct/hex stay
# hand-rolled, for a genuine reason (the fmt= grammar -- see the comment on
# ``_handler_structured``).  ``_extract_keyword_sections`` / ``_parse_mode``
# below exist solely for those two.
_MODE_VALUES = (EnumValue("new", ("n",)), EnumValue("append", ("a",)))

_KEYWORDS = {
    "mode=",
    "bytes=",
    "records=",
    "sep=",
    "echo=",
    "cmd=",
    "fmt=",
    "timeout=",
}

# The frontend's ``start_capture`` says WHY on its status line (file would
# not open, a capture is already active); the command still has to FAIL,
# or a script logs the step as success, ``$(X) = /cap.bin ...`` binds a
# path to a file that does not exist, and ``cmd=`` goes out with nothing
# listening (docs/review/2026-10-10-v0.76.0-fable-5.1.md, C4).
_NOT_STARTED = "Capture not started."


def _extract_keyword_sections(args: str) -> dict[str, str]:
    """Split args into keyword sections.

    Returns dict with keys like 'cmd', 'fmt', 'bytes', etc.
    Positional tokens before any keyword go under '_positional'.
    """
    result: dict[str, str] = {}
    # Extract cmd= first (everything after it is the command - must be last)
    cmd = ""
    if "cmd=" in args:
        before, cmd = args.split("cmd=", 1)
        args = before.strip()
        cmd = cmd.strip()
    if cmd:
        result["cmd"] = cmd

    # Extract fmt= (everything between fmt= and next keyword)
    if "fmt=" in args:
        idx = args.index("fmt=")
        before_fmt = args[:idx]
        after_fmt = args[idx + 4 :]
        # Find next keyword in after_fmt
        fmt_end = len(after_fmt)
        for kw in _KEYWORDS:
            if kw == "fmt=":
                continue
            pos = after_fmt.find(kw)
            if pos != -1 and pos < fmt_end:
                fmt_end = pos
        result["fmt"] = after_fmt[:fmt_end].strip()
        args = before_fmt + after_fmt[fmt_end:]

    # Parse remaining tokens
    for token in args.split():
        lower = token.lower()
        matched = False
        for kw in ("mode=", "bytes=", "records=", "sep=", "timeout=", "echo="):
            if lower.startswith(kw):
                key = kw.rstrip("=")
                result[key] = token.split("=", 1)[1]
                matched = True
                break
        if not matched:
            result.setdefault("_positional", "")
            result["_positional"] += " " + token
    return result


def _parse_mode(sections: dict[str, str]) -> str | None:
    """Parse mode from sections. Returns 'w' or 'a', or None if invalid.

    Defaults to 'w' (new) if mode not specified.
    """
    mode_str = sections.get("mode", "new").lower()
    if mode_str in ("new", "n"):
        return "w"
    if mode_str in ("append", "a"):
        return "a"
    return None


def _resolve_path(ctx: PluginContext, filename: str) -> Path:
    """Resolve a capture filename to a contained path under ``cap/``.

    Routes through ``ctx.fs.resolve`` so an absolute path or ``..`` is
    refused under the MCP sandbox (raises ``MissingCapability``, which the
    dispatcher converts to a clean failure); the operator at a CLI/TUI
    (``filesystem_unconfined``) keeps host-wide capture paths as before.
    An MCP client also never writes a code folder or a config file, and
    replaces or appends to a file only inside the config's folder.

    Args:
        ctx: The plugin context, for the sandbox and its guards.
        filename: The capture file as the user named it.
    """
    path = ctx.fs.resolve(filename, "cap")
    ctx.fs.guard_code_folder(path.parent)
    ctx.fs.guard_file_write(path)
    return path


# ── Handlers ─────────────────────────────────────────────────────────────────
# A handler's docstring is its developer help: /help.dev <command> prints it
# and developer /search indexes it, so keep it true (registry handler-docstring).


# ── /cap.text handler ────────────────────────────────────────────────────────


def _handler_text(ctx: PluginContext, args: str) -> CmdResult:
    """Capture decoded serial text to a file for a timed duration.

    Parameters are declared on the command (see ``params`` in COMMAND) and
    read via ``ctx.arg``; the dispatcher validates them before we run.
    """
    filename = ctx.arg("file")
    seconds = ctx.arg("timeout")  # required duration -> float seconds
    file_mode = "w" if ctx.arg("mode") == "new" else "a"
    echo = bool(ctx.arg("echo"))
    cmd = ctx.arg("cmd")

    try:
        filename = resolve_seq_filename(filename, ctx.fs.cap_dir)
    except ValueError as e:
        return CmdResult.fail(msg=str(e))

    path = _resolve_path(ctx, filename)

    started = ctx.internal.start_capture(
        path=path,
        file_mode=file_mode,
        mode="text",
        duration=seconds,
        echo=echo,
    )
    if not started:
        return CmdResult.fail(msg=_NOT_STARTED)

    if cmd:
        ctx.dispatch(cmd)
    return CmdResult.ok(value=path)


# ── /cap.bin handler ─────────────────────────────────────────────────────────


def _handler_bin(ctx: PluginContext, args: str) -> CmdResult:
    """Capture raw binary bytes to a file.

    Parameters are declared on the command and read via ``ctx.arg``.
    """
    filename = ctx.arg("file")
    cap_bytes = ctx.arg("bytes")
    file_mode = "w" if ctx.arg("mode") == "new" else "a"
    timeout_s = ctx.arg("timeout")  # optional duration -> float seconds (0.0 = none)
    cmd = ctx.arg("cmd")

    try:
        filename = resolve_seq_filename(filename, ctx.fs.cap_dir)
    except ValueError as e:
        return CmdResult.fail(msg=str(e))

    path = _resolve_path(ctx, filename)

    started = ctx.internal.start_capture(
        path=path,
        file_mode=file_mode + "b",
        mode="bin",
        target_bytes=cap_bytes,
        timeout=timeout_s,
    )
    if not started:
        return CmdResult.fail(msg=_NOT_STARTED)

    if cmd:
        ctx.serial.drain()
        ctx.dispatch(cmd)
    return CmdResult.ok(value=path)


# ── /cap.struct and /cap.hex shared handler ──────────────────────────────────


def _handler_structured(ctx: PluginContext, args: str, hex_mode: bool = False) -> CmdResult:
    """Capture binary data with format spec decoding to CSV.

    Used by both /cap.struct (raw bytes) and /cap.hex (hex text lines).

    Args:
        ctx: Plugin context.
        args: Command arguments.
        hex_mode: If True, parse hex text lines instead of raw bytes.
    """
    # Hand-rolled (not declarative params) for ONE genuine reason: fmt= takes a
    # format spec whose value CONTAINS SPACES and is FOLLOWED BY MORE KEYWORDS
    # (fmt=Temp:U1-2 Pressure:F3-6 records=5).  That "keyword value with spaces,
    # mid-line" shape is outside the param spec's grammar (a keyword value is one
    # token; only the single rest param consumes spaces, and it must be last).
    # The spec syntax is space-separated by definition (protocol.parse_format_spec,
    # shared with profile format_spec types), so we can't tokenize it without
    # changing a syntax used elsewhere.  Everything else here (file/mode/records/
    # bytes/sep/echo/timeout/cmd) would fit params fine -- fmt= is the whole wall.
    sections = _extract_keyword_sections(args)
    positional = sections.get("_positional", "").split()

    if len(positional) < 1 or "fmt" not in sections:
        raise UsageError()

    filename = positional[0]
    raw_file_mode = _parse_mode(sections)
    if raw_file_mode is None:
        return CmdResult.fail(msg=f"Invalid mode: {sections['mode']!r}. Use new/n or append/a.")

    fmt_spec = sections["fmt"]
    cmd = sections.get("cmd", "")
    try:
        echo = parse_bool(sections.get("echo"), default=False, what="echo")
    except ValueError as e:
        return CmdResult.fail(msg=str(e))
    sep_name = sections.get("sep", "comma").lower()

    sep_map = {"comma": ",", "tab": "\t", "space": " "}
    sep = sep_map.get(sep_name)
    if sep is None:
        return CmdResult.fail(msg=f"Invalid sep: {sep_name!r}. Use comma, tab, or space.")

    try:
        records = int(sections["records"]) if "records" in sections else 0
    except ValueError:
        return CmdResult.fail(msg=f"Invalid records: {sections['records']!r}")

    try:
        cap_bytes = int(sections["bytes"]) if "bytes" in sections else 0
    except ValueError:
        return CmdResult.fail(msg=f"Invalid bytes: {sections['bytes']!r}")

    if not records and not cap_bytes:
        return CmdResult.fail(msg="Must specify records=N or bytes=N")

    timeout_s = 0.0
    if "timeout" in sections:
        try:
            timeout_s = parse_duration(sections["timeout"])
        except ValueError as e:
            return CmdResult.fail(msg=str(e))

    # Parse format spec.  parse_format_spec raises ValueError on
    # malformed user input (missing parens, unknown column type,
    # unterminated string, etc.) -- that's the expected user error.
    try:
        columns = parse_format_spec(fmt_spec)
    except ValueError as e:
        return CmdResult.fail(msg=f"Invalid format spec: {e}")

    # Record size: the last fixed byte any column names, plus the CRC
    # columns, which the decoder places at the record's end.  A wildcard
    # column has no fixed size, so a record cannot hold one (it used to
    # become a one-byte column, silently).
    registry = get_crc_registry()
    max_idx = -1
    crc_bytes = 0
    for column in columns:
        if column.wildcard:
            return CmdResult.fail(
                msg=f"Invalid format spec: {column.name} is variable-length (no -* in a record)"
            )
        if column.crc_algo:
            algo = registry.get(column.crc_algo)
            if algo is None:
                return CmdResult.fail(msg=f"Unknown CRC algorithm: {column.crc_algo}")
            crc_bytes += algo.width
        elif column.byte_indices:
            max_idx = max(max_idx, max(column.byte_indices))
    record_size = max_idx + 1 + crc_bytes
    if record_size == 0:
        return CmdResult.fail(msg="Format spec has no byte references.")

    # Calculate target bytes
    if records:
        target_bytes = records * record_size
    else:
        target_bytes = cap_bytes
        if target_bytes % record_size != 0:
            return CmdResult.fail(
                msg=f"bytes={cap_bytes} is not a multiple of record size ({record_size} bytes)."
            )

    try:
        filename = resolve_seq_filename(filename, ctx.fs.cap_dir)
    except ValueError as e:
        return CmdResult.fail(msg=str(e))

    path = _resolve_path(ctx, filename)

    started = ctx.internal.start_capture(
        path=path,
        file_mode=raw_file_mode,
        mode="bin",
        target_bytes=target_bytes,
        columns=columns,
        record_size=record_size,
        sep=sep,
        echo=echo,
        hex_mode=hex_mode,
        timeout=timeout_s,
    )
    if not started:
        return CmdResult.fail(msg=_NOT_STARTED)

    if cmd:
        ctx.serial.drain()
        ctx.dispatch(cmd)
    return CmdResult.ok(value=path)


def _handler_struct(ctx: PluginContext, args: str) -> CmdResult:
    """Capture raw bytes, decode with format spec to CSV."""
    return _handler_structured(ctx, args, hex_mode=False)


def _handler_hex(ctx: PluginContext, args: str) -> CmdResult:
    """Capture hex text lines, decode with format spec to CSV."""
    return _handler_structured(ctx, args, hex_mode=True)


# ── /cap.poll handler ────────────────────────────────────────────────────────


def _safe_filename(text: str) -> str:
    """Derive a safe filename stem from a command string."""
    import re as _re

    # Take first token, lowercase, replace non-alphanumeric with _
    first = text.strip().split()[0] if text.strip().split() else "poll"
    safe = _re.sub(r"[^A-Za-z0-9]+", "_", first).strip("_").lower()
    return safe or "poll"


def _handler_poll(ctx: PluginContext, args: str) -> CmdResult:
    """Poll one or more commands on a schedule, display (and optionally save) results.

    Syntax: /cap.poll {count=N} {delay=<dur>} {file=<name>}
            {labels=<names>} {regex=<pattern>} {fmt=csv|json}
            {timeout=<dur>} {--overwrite} {--notime}
            cmd=<commands> (must be last)

    Commands in cmd= are newline-separated.  Each tick sends all commands
    and records one row per tick.  Without file=, results go to the terminal
    only.  With file=, results also append to the named CSV or JSONL file.
    """
    import csv as _csv
    import json as _json
    import re as _re
    import time as _time
    from datetime import datetime

    # Type parsing/validation (count int+min, delay/timeout duration, fmt enum)
    # is done by the dispatcher from ``params``; read the coerced values here.
    cmds = [cmd.strip() for cmd in ctx.arg("cmd").replace("\\n", "\n").split("\n") if cmd.strip()]
    if not cmds:
        return CmdResult.fail(msg="cmd= must have at least one command")

    count = ctx.arg("count")  # int, default 60, min 1
    delay_s = ctx.arg("delay")  # duration seconds (0 = as fast as possible)
    timeout_ms = int(ctx.arg("timeout") * 1000)  # duration seconds -> ms
    fmt = ctx.arg("fmt")  # enum -> "csv" | "json"

    # Labels (default: command strings) -- domain checks stay here.
    # Comma-separated: a keyword value is one token to the dispatcher and
    # quotes are not honored, so the space-separated form this once
    # documented could not be typed at all (2026-10-12).
    labels_raw = ctx.arg("labels")
    if labels_raw:
        labels = [label for label in _re.split(r"[,\s]+", labels_raw) if label]
        if len(labels) != len(cmds):
            return CmdResult.fail(
                msg=f"labels count ({len(labels)}) must match cmd count ({len(cmds)})"
            )
        for label in labels:
            if not _re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", label):
                return CmdResult.fail(msg=f"Invalid label: {label!r} (must be identifier chars)")
    else:
        labels = cmds[:]

    # Regex for value extraction from command response
    parse_re: _re.Pattern[str] | None = None
    regex = ctx.arg("regex")
    if regex:
        try:
            parse_re = _re.compile(regex)
        except _re.error as e:
            return CmdResult.fail(msg=f"Invalid regex: {e}")

    # Output file (optional)
    path: Path | None = None
    overwrite = ctx.flag("--overwrite")
    notime = ctx.flag("--notime")
    file_name = ctx.arg("file")
    if file_name:
        name = file_name
        # Contain to cap/ (raises under the MCP sandbox for an absolute
        # path or ``..``; unconfined operator hosts keep host-wide paths).
        p = ctx.fs.resolve(name, "cap")
        ext = ".csv" if fmt == "csv" else ".jsonl"
        if p.suffix.lower() not in (".csv", ".json", ".jsonl"):
            # Appended, never replaced: a name's own dots are the user's
            # (registry file-name-default-ext).
            p = p.with_name(new_file_name(p.name, ext))
        # Auto-number on collision unless overwrite
        if p.exists() and not overwrite:
            stem = p.stem
            suffix = p.suffix
            parent = p.parent
            for i in range(1, 1000):
                candidate = parent / f"{stem}_{i:03d}{suffix}"
                if not candidate.exists():
                    p = candidate
                    break
            else:
                return CmdResult.fail(msg=f"Cannot find free filename near {p}")
        ctx.fs.guard_code_folder(p.parent)
        ctx.fs.guard_file_write(p)  # only --overwrite can still name a file that exists
        path = p
        ensure_folder(path.parent)

    encoding = cfg_value(ctx.cfg, "encoding")
    cmd_prefix = ctx.prefix

    def extract(raw: str) -> str:
        if parse_re is None:
            return raw.strip()
        m = parse_re.search(raw)
        return m.group(0) if m else ""

    def run_one(cmd: str) -> str:
        if cmd.startswith(cmd_prefix):
            silent = cmd if cmd.endswith(".silent") else None
            if silent is None:
                parts = cmd.split(None, 1)
                silent = parts[0] + ".silent"
                if len(parts) > 1:
                    silent += " " + parts[1]
            result = ctx.dispatch(silent)
            # A CSV cell is text: a typed value is spelled at this boundary
            # (registry value-typed).
            raw = value_text(result.value) if result.success else ""
        else:
            if not ctx.serial.is_connected():
                return ""
            with ctx.serial.io():
                ctx.serial.drain()
                ctx.serial.send(cmd)
                response = ctx.serial.read_raw(timeout_ms=timeout_ms)
            raw = response.decode(encoding, errors="replace") if response else ""
        return extract(raw)

    # Build header columns (timestamp optional)
    header_cols = []
    if not notime:
        header_cols.append(("timestamp", 23, "ljust"))
    header_cols.append(("counter", 7, "rjust"))
    for label in labels:
        header_cols.append((label, 10, "rjust"))

    # Open file if requested
    fh = None
    writer = None
    if path is not None:
        try:
            fh = open(path, "w", encoding="utf-8", newline="")
        except OSError as e:
            return CmdResult.fail(msg=f"Cannot open {path}: {e}")
        if fmt == "csv":
            writer = _csv.writer(fh)
            writer.writerow([name for name, _, _ in header_cols])
            fh.flush()

    # Header line to the terminal
    ctx.io.output("  " + "  ".join(getattr(name, align)(w) for name, w, align in header_cols))

    stop_event = ctx.internal.script_stop_event
    samples_written = 0
    aborted_msg: str | None = None

    try:
        for i in range(count):
            if stop_event is not None and stop_event.is_set():
                aborted_msg = "Poll interrupted."
                break

            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
            values = [run_one(cmd) for cmd in cmds]
            counter = i + 1

            # First-sample numeric check (skipped if regex= given)
            if i == 0 and parse_re is None:
                try:
                    float(values[0])
                except (ValueError, TypeError):
                    aborted_msg = (
                        f"Non-numeric output: {values[0]!r}.  "
                        f"Use regex=<pattern> to extract a number, or check the command output."
                    )
                    break

            # Build the row (timestamp optional)
            if notime:
                csv_row = [counter] + values
                line_parts = [str(counter).rjust(7)] + [value.rjust(10) for value in values]
            else:
                csv_row = [ts, counter] + values
                line_parts = [ts.ljust(23), str(counter).rjust(7)] + [
                    value.rjust(10) for value in values
                ]

            # Write to file
            if writer is not None and fh is not None:
                writer.writerow(csv_row)
                fh.flush()
            elif fh is not None:  # JSONL
                row: dict[str, object] = {} if notime else {"timestamp": ts}
                row["counter"] = counter
                for k, value in zip(labels, values):
                    row[k] = value
                fh.write(_json.dumps(row) + "\n")
                fh.flush()

            # Echo to terminal (matching header alignment)
            ctx.io.output("  " + "  ".join(line_parts))

            samples_written += 1

            # Sleep, but stay responsive to stop
            if i + 1 < count and delay_s > 0:
                tick_end = _time.monotonic() + delay_s
                while _time.monotonic() < tick_end:
                    if stop_event is not None and stop_event.is_set():
                        break
                    _time.sleep(min(0.05, tick_end - _time.monotonic()))
    finally:
        if fh is not None:
            fh.close()

    if aborted_msg:
        if path is not None and samples_written == 0:
            try:
                path.unlink()
            except OSError:
                pass
        return CmdResult.fail(msg=aborted_msg)

    if path is not None:
        ctx.io.output(f"Poll complete: {path} ({samples_written} samples)", "green")
        return CmdResult.ok(value=path)
    ctx.io.output(f"Poll complete ({samples_written} samples)", "green")
    return CmdResult.ok(value=samples_written)


# ── /cap.stop handler ────────────────────────────────────────────────────────


def _handler_stop(ctx: PluginContext, args: str) -> CmdResult:
    """Stop the capture; the value is the bytes it wrote, ``data`` its file, bytes, lines and seconds.

    The completion line (``Capture complete: ...``) is this command's
    answer, so it obeys the level and ``--json`` like any other; a capture
    that ends on its own (a timeout, its target) prints the same line on
    the host's status.  With no capture running it says so (registry
    ``noop-says-so``).
    """
    result = ctx.internal.stop_capture()
    if result is None:
        ctx.io.result("No capture running.")
        return CmdResult.ok(value=0)
    if result.error:
        return CmdResult.fail(msg=result.summary)
    # The path is a link where the frontend can click: to what a click on
    # the file in /cap.list does (registry links-print-without-desktop).
    click = written_file_click(ctx.config_path, result.path, gui_apps=ctx.capabilities.gui_apps)
    before, path, after = result.summary_parts
    ctx.io.result_markup_segments(
        [
            Piece(before, None, "green"),
            Piece(path, Link(click) if click else None, "green"),
            Piece(after, None, "green"),
        ]
    )
    return CmdResult.ok(value=result.byte_count, data=result.to_record())


# ── /cap.out handler ─────────────────────────────────────────────────────────


def _handler_out(ctx: PluginContext, args: str) -> CmdResult:
    """Write what a termapy command prints to a file in ``cap/``; ``> file`` and ``>> file`` are this.

    The command runs as typed at the prompt (``ctx.internal.dispatch_to``),
    so its own ``--json`` writes its envelope, one line per run, and a
    ``mode=append`` file of them is JSON Lines.  The file is resolved and
    guarded before the command runs, so a refused name runs nothing.  A
    failure writes what the command printed, a JSON envelope's error among
    it, and answers with the failure; one that printed nothing leaves the
    file as it was, so a mistyped command never empties it.
    """
    line = ctx.arg("cmd")
    if not line.startswith(ctx.prefix):
        return CmdResult.fail(
            msg=f"Not a termapy command: {line} ({ctx.prefix}cap.text cmd= captures a device's reply)"
        )
    if ctx.internal.dispatch_to is None:
        return CmdResult.fail(msg="No engine to run the command.")
    try:
        filename = resolve_seq_filename(ctx.arg("file"), ctx.fs.cap_dir)
    except ValueError as e:
        return CmdResult.fail(msg=str(e))
    path = _resolve_path(ctx, filename)
    lines: list[str] = []
    # At normal unless the line names a level: the session's level is the
    # screen's, and the file is what the line says (registry redirect-is-cap-out).
    result = ctx.internal.dispatch_to(line, lines.append, level="normal")
    if not result.success and not lines:
        return result
    try:
        ensure_folder(path.parent)
        with path.open("a" if ctx.arg("mode") == "append" else "w", encoding="utf-8") as file:
            file.writelines(f"{text}\n" for text in lines)
    except OSError as e:
        return CmdResult.fail(msg=f"Write error: {e}")
    if not result.success:
        return result
    ctx.io.result(f"{counted(len(lines), 'line')} to {path}")
    return CmdResult.ok(
        value=str(path),
        data={"path": str(path), "lines": len(lines), "mode": ctx.arg("mode")},
    )


# ── /cap.wire handler ────────────────────────────────────────────────────────


def _handler_wire(ctx: PluginContext, args: str) -> CmdResult:
    """Run a command and show TX/RX bytes as inline hex + repr.

    Wraps the command in ``ctx.serial.rx_observer()`` / ``ctx.serial.tx_observer()``
    so the bytes that flow during the dispatch are captured both ways.
    Emits two lines: one for TX, one for RX.  Each line shows the byte
    count, the hex-spaced bytes, and a Python ``repr()`` of the
    decoded text so non-printing characters appear as escape sequences
    (``\\r``, ``\\n``, ``\\x00``) instead of being rendered or eaten.

    Async response handling: ``ctx.dispatch()`` returns immediately
    after writing TX bytes; the RX response arrives later via the
    on_lines pipeline and the rx_observer.  After dispatch returns,
    we stay inside the with-block in ``ctx.serial.wait_idle`` until the
    device's RX has been quiet for ``wait_gap`` (default 50ms) after the
    command -- the published idle-gap wait the demo's ``/traffic.count``
    shares.  Capped at 5 seconds so a chatty device cannot hold it.

    Args (parameters first, ``cmd=`` last as the rest-keyword that
    consumes the rest of the line so the wrapped command can contain
    spaces, equals signs, or quotes without escaping):

        /cap.wire cmd=AT+VER                       default 50ms wait_gap
        /cap.wire wait_gap=200ms cmd=AT+VER        slow device

    The canonical use case is line-ending and non-printing-character
    debugging: when a device "doesn't respond," it almost always
    actually does, but the response gets eaten by a terminator
    mismatch.  ``/cap.wire`` makes the mismatch immediately visible.
    """
    cmd = ctx.arg("cmd")
    wait_gap_s = ctx.arg("wait_gap")  # float seconds

    tx = bytearray()
    rx = bytearray()

    with ctx.serial.rx_observer(rx.extend), ctx.serial.tx_observer(tx.extend):
        ctx.dispatch(cmd)
        # Settle on idle-gap: one quiet wait_gap after the command, 5 s at most.
        ctx.serial.wait_idle(round(wait_gap_s * 1000), 5.0)

    encoding = cfg_value(ctx.cfg, "encoding")
    tx_decoded = bytes(tx).decode(encoding, errors="replace")
    rx_decoded = bytes(rx).decode(encoding, errors="replace")

    # Render the standard TX/RX envelope.  When zero bytes flowed (the
    # cmd was a slash command that ran locally, or the device just
    # didn't respond), we still render the lines with byte count 0 --
    # that empty envelope is itself the diagnostic, and a "Warning: no
    # wire traffic" header explains what to look at.
    if not tx and not rx:
        ctx.io.output("  Warning: no wire traffic", "yellow")
    # Hex-spaced bytes paired with a Python repr() of the decoded
    # text on the same line so escape sequences for non-printing
    # bytes (\\r, \\n, \\x00, \\x1b) are visible.
    ctx.io.output_markup(
        f"  [yellow]TX ({len(tx):3d}):[/] "
        f"{escape_markup(bytes(tx).hex(' ').upper())}  [dim]{escape_markup(repr(tx_decoded))}[/]",
    )
    ctx.io.output_markup(
        f"  [cyan]RX ({len(rx):3d}):[/] "
        f"{escape_markup(bytes(rx).hex(' ').upper())}  [dim]{escape_markup(repr(rx_decoded))}[/]",
    )

    # The scalar is the reply's bytes, terminators and all: what a line-ending
    # check compares.  Both directions in full are the data.
    rx_hex = bytes(rx).hex().upper()
    return CmdResult.ok(
        value=rx_hex,
        data={
            "tx_bytes": len(tx),
            "rx_bytes": len(rx),
            "tx_hex": bytes(tx).hex().upper(),
            "rx_hex": rx_hex,
            "tx_text": tx_decoded,
            "rx_text": rx_decoded,
        },
    )


# ── Dynamic long_help ─────────────────────────────────────────────────────────


def _cap_folder_line(ctx: PluginContext) -> str:
    """Green one-liner showing the count of files in cap/."""
    return folder_line(ctx, "cap")


def _cap_long_help_with_prose(prose: str) -> Callable[[PluginContext], str]:
    """Build a callable that prepends the cap/ file count to a fixed prose body."""

    def _long(ctx: PluginContext) -> str:
        return compose(_cap_folder_line(ctx), prose)

    return _long


# Prose only -- the parameter table is synthesized from Command.params
# (param-help-noduplicate).
_CAP_TEXT_PROSE = (
    "Passively captures all text arriving from the device for a\n"
    "fixed duration.  Use {prefix}cap.stop to end early."
)

_CAP_OUT_PROSE = (
    "Runs a termapy command as if typed and writes what it prints to a\n"
    "file, instead of the screen.  A trailing > file or >> file on a\n"
    "line says the same: >> appends.\n"
    "\n"
    "  {prefix}cfg.list > configs.txt\n"
    "  {prefix}term.info --json >> info.jsonl\n"
    "\n"
    "The command keeps its own flags: --json writes its JSON envelope,\n"
    "one line per run, so a file of appended runs is JSON Lines.  A\n"
    "device's reply is {prefix}cap.text cmd=.  {prefix}help redirect explains the > form."
)

_CAP_BIN_PROSE = (
    "Captures a fixed number of raw bytes to a binary file.  Ends\n"
    "when the byte count is reached or the optional timeout expires."
)

_CAP_STRUCT_PROSE = (
    "Decodes binary data using C struct field mapping into CSV rows.\n"
    "\n"
    "Parameters:\n"
    "  <file>            REQUIRED file name in cap/, or an absolute path\n"
    "                    where the session is not confined\n"
    "  fmt=<spec>        REQUIRED format spec, e.g.\n"
    "                    fmt=Temp:U1-2 Pressure:F3-6 Status:H7\n"
    "  records=<N>       REQUIRED record count (or bytes=N for total bytes)\n"
    "  mode=new|append   file mode (default: new)\n"
    "  sep=comma|tab|space  column separator (default: comma)\n"
    "  echo=on|off       print formatted values to terminal (default off)\n"
    "  timeout=<dur>     safety timeout, e.g. 10s (default: no timeout)\n"
    "  cmd=...           command to send after capture starts (must be last)\n"
    "\n"
    "See {prefix}help protocol-testing for the format spec language."
)

_CAP_HEX_PROSE = (
    "Like {prefix}cap.struct but reads hex-encoded text lines (e.g. '01 02 FF AB')\n"
    "instead of raw binary bytes.  Hex is converted to binary, then decoded\n"
    "with the same format spec pipeline.\n"
    "\n"
    "Parameters:\n"
    "  <file>            REQUIRED file name in cap/, or an absolute path\n"
    "                    where the session is not confined\n"
    "  fmt=<spec>        REQUIRED format spec (same as {prefix}cap.struct)\n"
    "  records=<N>       REQUIRED record count\n"
    "  mode=new|append   file mode (default: new)\n"
    "  sep=comma|tab|space  column separator (default: comma)\n"
    "  echo=on|off       print formatted values to terminal (default off)\n"
    "  timeout=<dur>     safety timeout (default: no timeout)\n"
    "  cmd=...           command to send after capture starts (must be last)"
)

_CAP_POLL_PROSE = (
    "Runs one or more commands every `delay=` seconds, printing each\n"
    "response as a row.  With `file=`, also writes to CSV or JSONL.\n"
    "\n"
    "cmd= is newline-separated for multiple columns:\n"
    "  {prefix}cap.poll cmd=AT+TEMP\\nAT+RAMP\n"
    "\n"
    "Without regex=, the first sample must be numeric or the command\n"
    "aborts.  With regex=, non-matching responses become empty values."
)


_CAP_WIRE_PROSE = (
    "Run a single command, then display the TX and RX bytes that flowed\n"
    "during it as hex + Python repr() of the decoded text.  The repr()\n"
    "shows non-printing characters (\\r, \\n, \\x00, \\x1b) as visible\n"
    "escape sequences instead of letting them get eaten by line-splitting\n"
    "or rendered as control characters.\n"
    "\n"
    "Canonical use case: line-ending and non-printing-character debugging.\n"
    "When a device 'doesn't respond,' it almost always does -- but the\n"
    "response gets eaten by a terminator mismatch (\\r vs \\n vs \\r\\n).\n"
    "Running the same command through {prefix}cap.wire makes the bytes\n"
    "on the wire immediately visible.\n"
    "\n"
    "Parameters:\n"
    "  cmd=<command>     REQUIRED command to run (slash or bare).\n"
    "                    Must be last; consumes the rest of the line\n"
    "                    so the command can contain spaces, '=', or\n"
    "                    quotes without escaping.\n"
    "  wait_gap=<dur>    Idle gap that signals the device's response\n"
    "                    is complete (default: 50ms).  Capped at 5s.\n"
    "                    Increase for slow devices; lower for snappy\n"
    "                    ones where 50ms feels laggy.\n"
    "\n"
    "Examples:\n"
    "  {prefix}cap.wire cmd=AT+VER                - default 50ms wait_gap\n"
    "  {prefix}cap.wire wait_gap=200ms cmd=AT+VER - slow device\n"
    "\n"
    "Note: cmd= must be something that produces serial traffic.  Slash\n"
    "commands like {prefix}help are handled inside termapy and never\n"
    "reach the wire, so {prefix}cap.wire renders an empty envelope\n"
    "(TX/RX both showing 0 bytes) with a 'no wire traffic' warning\n"
    "header.\n"
    "\n"
    "Output format::\n"
    "\n"
    "  TX (  7): 41 54 2b 56 45 52 0d                       'AT+VER\\r'\n"
    "  RX ( 11): 56 45 52 3d 31 2e 32 2e 33 0d 0a           'VER=1.2.3\\r\\n'\n"
    "\n"
    "Output is inline only -- this is for interactive debugging, not\n"
    "logging.  For long-running wire captures to a file, use the\n"
    "{prefix}cap.text or {prefix}cap.bin commands."
)


# ── COMMAND (must be at end of file) ──────────────────────────────────────────
COMMAND = Command(
    group="terminal",
    name="cap",
    help="Data capture tools.",
    intro=(
        "Save device output to a file in the config's cap/ folder, as text, as raw "
        "binary or as decoded values, or what a termapy command prints, and manage "
        "the captures kept there."
    ),
    long_help=_cap_folder_line,
    handler=None,
    # Bare /cap is the Cap button: open cap/, or list it where there is no
    # desktop to open it on.
    bare_sub="explore",
    bare_without_desktop="list",
    # /help cap ends with /cap.list's table.  explore and list both come
    # from build_folder_subcommands("cap") at the end of sub_commands.
    help_list="list",
    sub_commands={
        "text": Command(
            help="Capture serial text to a file for a timed duration.",
            long_help=_cap_long_help_with_prose(_CAP_TEXT_PROSE),
            handler=_handler_text,
            needs=CapabilitySet.CAPTURE_START,
            params=[
                ParamSpec(
                    "file",
                    "path",
                    positional=True,
                    required=True,
                    help="file name in cap/, or an absolute path where the session is not confined",
                ),
                ParamSpec(
                    "timeout", "duration", required=True, help="how long to capture, e.g. 3s, 500ms"
                ),
                ParamSpec("mode", "enum", default="new", values=_MODE_VALUES, help="file mode"),
                ParamSpec(
                    "echo", "bool", default=False, help="also print captured text to the terminal"
                ),
                ParamSpec(
                    "cmd",
                    "command",
                    rest=True,
                    default="",
                    help="command to send after capture starts",
                ),
            ],
        ),
        "bin": Command(
            help="Capture raw binary bytes.",
            long_help=_cap_long_help_with_prose(_CAP_BIN_PROSE),
            handler=_handler_bin,
            needs=CapabilitySet.CAPTURE_START,
            params=[
                ParamSpec(
                    "file",
                    "path",
                    positional=True,
                    required=True,
                    help="file name in cap/, or an absolute path where the session is not confined",
                ),
                ParamSpec("bytes", "int", required=True, help="target byte count"),
                ParamSpec("mode", "enum", default="new", values=_MODE_VALUES, help="file mode"),
                ParamSpec(
                    "timeout",
                    "duration",
                    default=0.0,
                    help="safety timeout, e.g. 10s (default: none)",
                ),
                ParamSpec(
                    "cmd",
                    "command",
                    rest=True,
                    default="",
                    help="command to send after capture starts",
                ),
            ],
        ),
        "struct": Command(
            args="<file> fmt=<spec> records=<N> {mode=new|append} {sep=comma|tab|space} {echo=on|off} {timeout=<dur>} {cmd=<command>}",
            help="Capture raw bytes, decode with format spec to CSV.",
            long_help=_cap_long_help_with_prose(_CAP_STRUCT_PROSE),
            handler=_handler_struct,
            needs=CapabilitySet.CAPTURE_START,
        ),
        "hex": Command(
            args="<file> fmt=<spec> records=<N> {mode=new|append} {sep=comma|tab|space} {echo=on|off} {timeout=<dur>} {cmd=<command>}",
            help="Capture hex text lines, decode with format spec to CSV.",
            long_help=_cap_long_help_with_prose(_CAP_HEX_PROSE),
            handler=_handler_hex,
            needs=CapabilitySet.CAPTURE_START,
        ),
        "poll": Command(
            flags={
                "--overwrite": "Overwrite existing file instead of auto-numbering.",
                "--notime": "Omit the timestamp column (useful for tests).",
            },
            help="Poll commands on a schedule, display (and optionally save) results.",
            long_help=_cap_long_help_with_prose(_CAP_POLL_PROSE),
            handler=_handler_poll,
            uses_port=True,  # a device line polls the port; a command does not
            cfg={"encoding": "decodes each polled reply"},
            # raw_args keeps cmd= literal (device commands, no $(VAR) expansion);
            # params still parse the keywords + rest (raw_args skips only transforms).
            raw_args=True,
            params=[
                ParamSpec("count", "int", default=60, min=1, help="number of ticks"),
                ParamSpec(
                    "delay",
                    "duration",
                    default=1.0,
                    help="delay between ticks (0 = as fast as possible)",
                ),
                ParamSpec(
                    "file",
                    "path",
                    default="",
                    help="output CSV/JSONL file (terminal-only if omitted)",
                ),
                ParamSpec(
                    "labels",
                    "str",
                    default="",
                    help="comma-separated column labels (default: the commands)",
                ),
                ParamSpec(
                    "regex", "str", default="", help="regex to extract a value from each response"
                ),
                ParamSpec(
                    "fmt",
                    "enum",
                    default="csv",
                    values=(EnumValue("csv"), EnumValue("json")),
                    help="output format",
                ),
                ParamSpec("timeout", "duration", default=1.0, help="per-command response timeout"),
                ParamSpec(
                    "cmd",
                    "command",
                    rest=True,
                    required=True,
                    help="newline-separated commands to poll",
                ),
            ],
        ),
        "out": Command(
            help="Write what a termapy command prints to a file.",
            long_help=_cap_long_help_with_prose(_CAP_OUT_PROSE),
            handler=_handler_out,
            needs=CapabilitySet.CONFIG_LOADED,
            params=[
                ParamSpec(
                    "file",
                    "path",
                    positional=True,
                    required=True,
                    help="file name in cap/, or an absolute path where the session is not confined",
                ),
                ParamSpec("mode", "enum", default="new", values=_MODE_VALUES, help="file mode"),
                ParamSpec(
                    "cmd",
                    "command",
                    rest=True,
                    required=True,
                    help="termapy command whose output is written",
                ),
            ],
        ),
        "stop": Command(
            help="Stop the capture and report the bytes and lines it wrote.",
            handler=_handler_stop,
        ),
        "wire": Command(
            uses_port=True,  # cmd= goes to the device; a one-shot opens the port first
            help="Run a command and show TX/RX bytes as inline hex + repr.",
            # Plain string -- /cap.wire is inline-only, no file output, so
            # the "N files in cap/" prefix that other cap.* commands use
            # would be misleading.
            long_help=_CAP_WIRE_PROSE,
            handler=_handler_wire,
            cfg={"encoding": "decodes the captured bytes"},
            # raw_args keeps cmd= literal (no $(VAR) expansion); params still
            # parse it (raw_args skips only transforms, not param parsing).
            raw_args=True,
            params=[
                ParamSpec(
                    "wait_gap",
                    "duration",
                    default=0.05,
                    help="idle-gap that signals the device is done (e.g. 200ms)",
                ),
                ParamSpec(
                    "cmd",
                    "command",
                    rest=True,
                    required=True,
                    help="command to run and watch on the wire",
                ),
            ],
        ),
        **build_folder_subcommands("cap"),
    },
)
