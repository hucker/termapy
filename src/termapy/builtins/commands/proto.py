"""Built-in plugin: binary protocol send/expect testing."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from crcglot import DetectMatch, DetectResult, LanguageInfo, backend as crcglot_backend, detect

from termapy import diag_log
from termapy.builtins.commands._crc_verbs import build_crc_verb_command
from termapy.defaults import cfg_value
from termapy.folder_ops import (
    LIST_PATTERN,
    build_folder_subcommands,
    edit_command,
    file_table,
    folder_links,
    listed_files,
    write_destination,
)
from termapy.folders import (
    FIRMWARE,
    FOLDER_EXTS,
    FOLDER_PATTERNS,
    PROTO,
    PROTO_RESULTS,
    default_file_name,
    file_suggestion,
)
from termapy.help_dynamic import compose, folder_line
from termapy.matching import did_you_mean, matches
from termapy.plugins import (
    CapabilitySet,
    CmdResult,
    Column,
    Command,
    UsageError,
    escape_markup,
    state_message,
)
from termapy.plugins.capabilities import STATE_MESSAGES
from termapy.plugins.waiting import claim_stop
from termapy.protocol import (
    CRC_CATALOGUE,
    ProtoScript,
    build_results,
    build_test_result,
    format_hex,
    format_hex_dump,
    format_smart,
    format_spaced,
    get_crc_registry,
    load_proto_script,
    match_response,
    parse_data,
    parse_data_segments,
    parse_hex,
    parse_toml_script,
    quoted_text,
    result_path,
    script_name,
    strip_ansi,
    write_results,
)
from termapy.scripting import (
    SETTING_QUERY,
    SETTING_TOGGLE,
    format_duration,
    parse_bool,
    parse_bool_setting,
    value_text,
)
from termapy.symbols import parse_number

if TYPE_CHECKING:
    from collections.abc import Callable

    from termapy.plugins import PluginContext


# ---- Shared helpers --------------------------------------------------------


def _is_one_quoted_string(text: str) -> bool:
    """True when ``text`` is a single quoted string, so it displays as text rather than hex."""
    stripped = text.strip()
    return len(stripped) >= 2 and stripped[0] == stripped[-1] == '"' and stripped.count('"') == 2


def _display_bytes(
    ctx: PluginContext,
    direction: str,
    data: bytes,
    *,
    as_text: bool = False,
) -> None:
    """Display TX or RX data.

    Default: hex bytes followed by an ASCII sidebar (``|HELLO...|``)
    showing printable chars literally and ``.`` for non-printable --
    the standard hex-dump row, just on one line for short payloads
    (<=16 bytes).  Longer payloads use the multi-line
    :func:`format_hex_dump`.

    ``as_text=True``: render the payload as a single quoted
    escape-string (``TX: "AT\\r\\n"``).  Useful when you sent ASCII
    text and want to verify the textual content; commands that wire a
    ``--ascii`` flag pass it through here.

    Args:
        ctx: Plugin context for output.
        direction: Label prefix -- ``"TX"`` (cyan) or ``"RX"`` (yellow).
            Variants like ``"TX (dry-run)"`` also get TX coloring.
        data: Raw bytes to display.
        as_text: Switch to escape-rendered text view.
    """
    color = "cyan" if direction.startswith("TX") else "yellow"
    if as_text:
        ctx.io.output(f"  {direction}: {quoted_text(data)}", color)
        return
    if len(data) <= 16:
        hex_str = format_hex(data)
        sidebar = "".join(chr(byte) if 0x20 <= byte < 0x7F else "." for byte in data)
        ctx.io.output(f"  {direction}: {hex_str}  |{sidebar}|", color)
    else:
        ctx.io.output(f"  {direction} {len(data)} bytes:", color)
        for line in format_hex_dump(data):
            ctx.io.output(f"    {line}")


def _resolve_proto_file(ctx: PluginContext, filename: str) -> Path:
    """Resolve a proto script filename to a full path.

    Tries the name as given, then that name inside the config's proto
    folder; either may leave off ``.pro``.

    Args:
        ctx: Plugin context with proto_dir.
        filename: Filename or path to resolve.

    Returns:
        The first existing path.

    Raises:
        FileNotFoundError: with the message the caller reports -- the
            file, and the proto folder that was also searched when it
            is not the working directory.
    """
    for path in (Path(filename), ctx.fs.proto_dir / Path(filename).name):
        found = default_file_name(path, FOLDER_EXTS[PROTO])
        if found.is_file():
            return found
    message = f"File not found: {filename}"
    if ctx.fs.proto_dir != Path("."):
        message += f" (also checked {ctx.fs.proto_dir})"
    message += file_suggestion(ctx.fs.proto_dir, filename, FOLDER_EXTS[PROTO])
    raise FileNotFoundError(message)


def _run_cmd(ctx: PluginContext, cmd_text: str, frame_gap: int, quiet: bool) -> None:
    """Send a setup/teardown command and drain the response.

    Args:
        ctx: Plugin context for serial I/O.
        cmd_text: Command text to send.
        frame_gap: Frame gap for response collection.
        quiet: Suppress output if True.
    """
    line_ending = cfg_value(ctx.cfg, "eol")
    enc = cfg_value(ctx.cfg, "encoding")
    if not quiet:
        ctx.io.output(f"  CMD: {cmd_text}")
    ctx.serial.write((cmd_text + line_ending).encode(enc))
    response = ctx.serial.read_raw(1000, frame_gap)
    if not quiet:
        ctx.io.output(f"  CMD: flushed {len(response)} bytes")


def _stopped(event: threading.Event | None) -> bool:
    """True once a stop has been requested."""
    return event is not None and event.is_set()


def _run_toml_script(
    ctx: PluginContext,
    path: Path,
    script: ProtoScript,
    source: str,
) -> dict:
    """Execute a TOML-format proto script.

    The run's narration is progress on the output channel, so the level
    decides who sees it (quiet, MCP's default, hides it) and the returned
    document is the structured answer whoever asked.  A stop request
    (Escape) ends the run after the current test and skips the
    script-level teardown: a stop means stop.

    Args:
        ctx: Plugin context for serial I/O and output.
        path: Path to the script file (for display and the results).
        script: Parsed ProtoScript.
        source: The script text, recorded in the results.

    Returns:
        The results document (:func:`termapy.protocol.build_results`)
        for the tests that ran.
    """
    stop_event = claim_stop(ctx)
    quiet_cmds = script.quiet

    def say(text: str, color: str = "dim") -> None:
        ctx.io.output(text, color)

    test_results: list[dict] = []
    pass_count = 0
    fail_count = 0
    interrupted = False
    with ctx.serial.io():
        ctx.serial.drain()

        heading = script.name or path.name
        say(f"{'─' * 40}")
        say(f"  {heading}", "bold underline bright_white")
        say(f"  {path.name} - {len(script.tests)} tests")
        say(f"{'─' * 40}")

        frame_gap = script.frame_gap_ms

        # Run setup commands
        for cmd_text in script.setup:
            _run_cmd(ctx, cmd_text, frame_gap, quiet_cmds)

        t_start = time.monotonic()

        for test in script.tests:
            if _stopped(stop_event):
                interrupted = True
                break

            # Run per-test setup commands
            for cmd_text in test.setup:
                _run_cmd(ctx, cmd_text, frame_gap, quiet_cmds)

            say(f"[PROTO] {test.name}")
            say(f"  TX:       {format_spaced(test.send_data, test.binary)}", "cyan")
            ctx.serial.drain()
            ctx.serial.write(test.send_data)

            t0 = time.monotonic()
            response = ctx.serial.read_raw(test.timeout_ms, frame_gap)
            elapsed_s = time.monotonic() - t0
            if script.strip_ansi:
                response = strip_ansi(response)

            say(f"  Expected: {format_spaced(test.expect_data, test.binary)}")
            if response:
                say(f"  Actual:   {format_spaced(response, test.binary)}", "yellow")
                passed = match_response(test.expect_data, response, test.expect_mask)
                if passed:
                    say(
                        f"  PASS ({len(response)} bytes, {format_duration(elapsed_s)})",
                        "bright_green",
                    )
                    pass_count += 1
                else:
                    say("  FAIL", "red")
                    fail_count += 1
                test_results.append(build_test_result(test, response, elapsed_s * 1000, passed))
            else:
                say(
                    f"  Actual:   (timeout after {format_duration(test.timeout_ms / 1000)})",
                    "red",
                )
                say("  FAIL", "red")
                fail_count += 1
                test_results.append(build_test_result(test, None, elapsed_s * 1000, False))

            # Run per-test teardown commands
            for cmd_text in test.teardown:
                _run_cmd(ctx, cmd_text, frame_gap, quiet_cmds)

        # Run teardown commands (not after a stop: a stop means stop)
        if not interrupted:
            for cmd_text in script.teardown:
                _run_cmd(ctx, cmd_text, frame_gap, quiet_cmds)

    # Summary (after the with-block; serial port is released)
    elapsed_s = time.monotonic() - t_start
    total = pass_count + fail_count
    if interrupted:
        say(
            f"  Run interrupted after {total}/{len(script.tests)} tests (teardown skipped)",
            "yellow",
        )
    if total > 0:
        color = "bold bright_green" if fail_count == 0 else "bold red"
        say(f"{'─' * 40}")
        say(f"  Results: {pass_count}/{total} PASS ({elapsed_s:.3f}s)", color)
        say(f"{'─' * 40}")

    config_name = Path(ctx.config_path).stem if ctx.config_path else ""
    return build_results(
        script,
        path,
        source,
        ctx.cfg,
        config_name,
        test_results,
        pass_count,
        fail_count,
        elapsed_s * 1000,
    )


def _run_flat_script(
    ctx: PluginContext, path: Path, settings: dict, steps: list
) -> tuple[int, int]:
    """Execute a flat-format proto script.

    Args:
        ctx: Plugin context for serial I/O and output.
        path: Path to the script file (for display).
        settings: Parsed script settings.
        steps: Parsed step list.

    Returns:
        ``(failed, total)``: the expects that failed and the expects that ran.
    """
    do_strip_ansi = settings.get("strip_ansi", False)
    quiet = False
    frame_gap = settings.get("frame_gap_ms", 0)
    stop_event = claim_stop(ctx)
    interrupted = False

    with ctx.serial.io():
        ctx.serial.drain()

        heading = settings.get("name") or path.name
        ctx.io.output(f"{'─' * 40}")
        ctx.io.output(f"  {heading}", "bold underline bright_white")
        ctx.io.output(f"  {path.name} - {len(steps)} steps")
        ctx.io.output(f"{'─' * 40}")

        pass_count = 0
        fail_count = 0
        step_num = 0
        t_start = time.monotonic()

        for step in steps:
            if _stopped(stop_event):
                interrupted = True
                break

            if step.action == "quiet":
                quiet = True
                continue

            if step.action == "loud":
                quiet = False
                continue

            if step.action == "delay":
                # A stop request wakes the wait; the check above then ends the run.
                if stop_event is not None:
                    stop_event.wait(step.timeout_ms / 1000.0)
                else:
                    time.sleep(step.timeout_ms / 1000.0)
                continue

            if step.action == "flush":
                ctx.serial.drain()
                continue

            if step.action == "cmd":
                _run_cmd(ctx, step.data.decode("utf-8"), frame_gap, quiet)
                continue

            if step.action == "send":
                ctx.serial.drain()
                step_num += 1
                label = step.label or f"Step {step_num}"
                ctx.io.output(f"[PROTO] {label}")
                ctx.io.output(f"  TX:       {format_spaced(step.data, step.binary)}", "cyan")
                ctx.serial.write(step.data)

            elif step.action == "expect":
                if not step.label:
                    pass
                else:
                    step_num += 1
                    ctx.io.output(f"[PROTO] {step.label}")

                t0 = time.monotonic()
                response = ctx.serial.read_raw(step.timeout_ms, frame_gap)
                elapsed_s = time.monotonic() - t0
                if do_strip_ansi:
                    response = strip_ansi(response)

                ctx.io.output(f"  Expected: {format_spaced(step.data, step.binary)}")
                if response:
                    ctx.io.output(f"  Actual:   {format_spaced(response, step.binary)}", "yellow")
                    if match_response(step.data, response, step.mask):
                        ctx.io.output(
                            f"  PASS ({len(response)} bytes, {format_duration(elapsed_s)})",
                            "bright_green",
                        )
                        pass_count += 1
                    else:
                        ctx.io.output("  FAIL", "red")
                        fail_count += 1
                else:
                    ctx.io.output(
                        f"  Actual:   (timeout after {format_duration(step.timeout_ms / 1000)})",
                        "red",
                    )
                    ctx.io.output("  FAIL", "red")
                    fail_count += 1

    # Summary (after the with-block; serial port is released)
    elapsed_s = time.monotonic() - t_start
    total = pass_count + fail_count
    if interrupted:
        ctx.io.output("  Run interrupted.", "yellow")
    if total > 0:
        color = "bold bright_green" if fail_count == 0 else "bold red"
        ctx.io.output(f"{'─' * 40}")
        ctx.io.output(f"  Results: {pass_count}/{total} PASS ({elapsed_s:.3f}s)", color)
        ctx.io.output(f"{'─' * 40}")
    return fail_count, total


# ---- Leaf handlers ---------------------------------------------------------


def _parse_send_algo(
    name: str,
    registry: dict,
) -> tuple[str | None, bool, bool]:
    """Extract algorithm name and suffixes from a /proto.send first word.

    Strips ``_le``/``_be`` (byte order) and ``_ascii`` (output format)
    suffixes from the name and looks up the base algorithm in the registry.

    Without an explicit ``_le`` / ``_be`` suffix the result's
    ``big_endian`` flag is derived from the algorithm's natural wire
    order (``refout=True`` -> ``False``, i.e. low byte first;
    ``refout=False`` -> ``True``, i.e. high byte first).  Explicit
    suffixes still win when present.

    Args:
        name: First word from the command (e.g. ``"crc16-modbus_be_ascii"``).
        registry: CRC algorithm registry to match against.

    Returns:
        Tuple of (algo_name, big_endian, ascii_crc). algo_name is None
        if the name doesn't match any algorithm.
    """
    low = name.lower()
    # Exact match first (some algo names contain underscores).  No
    # suffix -> use the algorithm's natural wire order: refout=True
    # means low byte first (LE wire), refout=False means high first (BE).
    if low in registry:
        return low, not registry[low].refout, False

    ascii_crc = False

    # Strip _ascii suffix
    if low.endswith("_ascii"):
        ascii_crc = True
        low = low[:-6]

    # Strip _le or _be suffix.  ``None`` here means the user gave no
    # explicit byte-order suffix; we derive from the algorithm below.
    explicit_be: bool | None = None
    if low.endswith("_be"):
        explicit_be = True
        low = low[:-3]
    elif low.endswith("_le"):
        explicit_be = False
        low = low[:-3]

    if low in registry:
        big_endian = explicit_be if explicit_be is not None else not registry[low].refout
        return low, big_endian, ascii_crc
    return None, False, False


def _keeps_timing(ctx: PluginContext) -> bool:
    """True unless the open port is across a network, where an inline delay cannot hold (``local_timing``)."""
    effective = ctx.internal.effective_capabilities
    return effective is None or effective().local_timing


def _delay_at_least(seconds: float) -> None:
    """Delay for at least *seconds*. Spin-waits under 1ms for precision."""
    if seconds >= 0.001:
        time.sleep(seconds)
    else:
        deadline = time.perf_counter() + seconds
        while time.perf_counter() < deadline:
            pass


# ── Handlers ─────────────────────────────────────────────────────────────────
# A handler's docstring is its developer help: /help.dev <command> prints it
# and developer /search indexes it, so keep it true (registry handler-docstring).


def _handler_send(ctx: PluginContext, args: str) -> CmdResult:
    """Send raw bytes to the serial port and display the response.

    Parses hex, quoted text, and inline delays (``~25ms``) into segments.
    Transmits data segments with delays between them (no line ending
    appended), then waits up to 1 second for a response frame.

    If the first word matches a known CRC algorithm (with optional
    ``_le``/``_be`` and ``_ascii`` suffixes), computes and appends the
    CRC to the data before sending.  Default byte order follows the
    algorithm's natural wire order (``refout=True`` -> LE, ``False``
    -> BE); explicit ``_le`` / ``_be`` override it.

    With ``--dry-run`` the handler does all the parsing and CRC
    assembly, prints the bytes that would have been sent, and returns
    without touching the serial port -- so it works without a connected
    device and is the way to verify CRC byte order against a real
    frame layout from the REPL.

    Args:
        ctx: Plugin context for serial I/O and output.
        args: Hex bytes, quoted strings, and/or delays,
              e.g. ``'01 ~25ms 03 "OK\\r"'``.
    """
    if not args.strip():
        raise UsageError()

    # Check if the first word is a CRC algorithm name (with optional suffixes)
    first, _, rest = args.strip().partition(" ")
    registry = get_crc_registry()
    algo_name, big_endian, ascii_crc = _parse_send_algo(first, registry)
    algo = registry.get(algo_name) if algo_name else None

    try:
        if algo is None:
            segments = parse_data_segments(args)
        else:
            if not rest.strip():
                return CmdResult.fail(msg=f"No data after CRC algorithm '{first}'")
            segments = parse_data_segments(rest.strip())

            # CRC is computed on all data bytes concatenated (delays excluded)
            all_data = b"".join(s for s in segments if isinstance(s, bytes))
            crc_value = algo.compute(all_data)
            if ascii_crc:
                hex_str = f"{crc_value:0{algo.width * 2}X}"
                if not big_endian:
                    pairs = [hex_str[i : i + 2] for i in range(0, len(hex_str), 2)]
                    hex_str = "".join(reversed(pairs))
                crc_data = hex_str.encode()
            else:
                crc_bytes = crc_value.to_bytes(algo.width, "big")
                if not big_endian:
                    crc_bytes = crc_bytes[::-1]
                crc_data = crc_bytes
            # Append CRC to the last data segment
            for i in range(len(segments) - 1, -1, -1):
                seg = segments[i]
                if isinstance(seg, bytes):
                    segments[i] = seg + crc_data
                    break
            else:
                segments.append(crc_data)
    except ValueError as e:
        return CmdResult.fail(msg=f"Parse error: {e}")

    dry_run = ctx.flag("--dry-run")
    ascii_view = ctx.flag("--ascii")

    if algo is not None and (dry_run or ctx.output_level == "verbose"):
        endian_label = "BE" if big_endian else "LE"
        mode_label = "ascii" if ascii_crc else "bin"
        ctx.io.output(
            f"  CRC: {algo.name} = 0x{crc_value:0{algo.width * 2}X} ({endian_label}, {mode_label})"
        )

    # Build display string with delay markers
    all_data = b"".join(s for s in segments if isinstance(s, bytes))
    has_delays = any(isinstance(s, float) for s in segments)

    if dry_run:
        # Skip the actual write -- show the bytes that would have been
        # sent and return.  Useful for verifying CRC byte order, frame
        # layout, or scripted sends without a connected device.
        if has_delays:
            parts: list[str] = []
            for s in segments:
                if isinstance(s, bytes):
                    parts.append(quoted_text(s) if ascii_view else format_hex(s))
                else:
                    parts.append(f"[~{format_duration(s)}]")
            ctx.io.output(f"  TX (dry-run): {' '.join(parts)}")
        else:
            _display_bytes(ctx, "TX (dry-run)", all_data, as_text=ascii_view)
        return CmdResult.ok(value=all_data.hex().upper())

    if not ctx.serial.is_connected():
        return CmdResult.fail(msg=STATE_MESSAGES["serial_connected"])
    # An inline delay is a timing the device must see; across a network
    # it stretches or vanishes, so refuse it there (local_timing).
    if has_delays and not _keeps_timing(ctx):
        return CmdResult.fail(msg=state_message("local_timing", ctx.prefix))

    with ctx.serial.io():
        ctx.serial.drain()
        if ctx.output_level == "verbose":
            if has_delays:
                parts = []
                for s in segments:
                    if isinstance(s, bytes):
                        hex_str = format_hex(s)
                        smart_str = format_smart(s)
                        if hex_str == smart_str:
                            parts.append(f"[cyan]{escape_markup(hex_str)}[/]")
                        else:
                            parts.append(
                                f"[cyan]{escape_markup(hex_str)}[/]  [dim]{escape_markup(smart_str)}[/]"
                            )
                    else:
                        parts.append(f"[dim][~{escape_markup(format_duration(s))}][/]")
                segments_markup = " ".join(parts)
                ctx.io.output_markup(f"  [cyan]TX:[/] {segments_markup}")
            else:
                _display_bytes(ctx, "TX", all_data, as_text=ascii_view)

        t0 = time.monotonic()
        for segment in segments:
            if isinstance(segment, float):
                _delay_at_least(segment)
            else:
                ctx.serial.write(segment)
        response = ctx.serial.read_raw(1000)
        elapsed_s = time.monotonic() - t0

    if response:
        _display_bytes(ctx, "RX", response, as_text=ascii_view)
        if ctx.output_level == "verbose":
            ctx.io.output(f"  ({len(response)} bytes, {format_duration(elapsed_s)})")
    else:
        ctx.io.output("  RX: (no response)", "red")
    # Return the response bytes as a hex string so scripts can
    # capture and parse them (empty string when no response).
    return CmdResult.ok(value=response.hex().upper() if response else "")


def _handler_run(ctx: PluginContext, args: str) -> CmdResult:
    """Execute a ``.pro`` test script (TOML or flat format).

    Auto-detects the format: TOML (structured with ``[[test]]`` sections)
    or flat (line-based with ``send:``/``expect:`` directives).

    Args:
        ctx: Plugin context for serial I/O, filesystem, and output.
        args: Filename of the ``.pro`` script to run.  A bare call never
            arrives: the dispatcher opens the Proto picker in the TUI
            (``picker="proto"``) and runs ``/proto.list`` elsewhere
            (``PICKERS``).
    """
    filename = args.strip()
    if not filename:
        raise UsageError()

    try:
        path = _resolve_proto_file(ctx, filename)
    except FileNotFoundError as e:
        return CmdResult.fail(msg=str(e))

    try:
        text = path.read_text(encoding="utf-8-sig")
        result = load_proto_script(text)
    except (ValueError, OSError) as e:
        return CmdResult.fail(msg=f"Script error: {e}")

    if result[0] == "toml":
        script = result[1]
        if not script.tests:
            return CmdResult.fail(msg="Script has no tests.")
        out_path = None
        if script.json_file:
            try:
                out_path = _results_path(ctx, path, script.json_file)
            except ValueError as e:
                return CmdResult.fail(msg=str(e))
        diag_log.info("proto start: %s", path)
        results = _run_toml_script(ctx, path, script, text)
        diag_log.info(
            "proto end: %s, %d passed, %d failed",
            path.name,
            results["summary"]["passed"],
            results["summary"]["failed"],
        )
        if out_path is not None:
            try:
                write_results(results, out_path)
            except OSError as e:
                return CmdResult.fail(msg=f"Write error: {e}")
            ctx.io.output(f"  JSON: {out_path}")
        # The path is the scriptable value; the results document is the
        # structured twin, on a failing run too.
        data = results
        summary = results["summary"]
        if summary["failed"]:
            return CmdResult.fail(
                msg=_failed_tests_msg(summary["failed"], summary["total"]),
                value=str(path.resolve()),
                data=data,
            )
        return CmdResult.ok(value=path, data=data)
    settings, steps = result[1]
    if not steps:
        return CmdResult.fail(msg="Script has no steps.")
    diag_log.info("proto start: %s", path)
    failed, total = _run_flat_script(ctx, path, settings, steps)
    diag_log.info("proto end: %s, %d passed, %d failed", path.name, total - failed, failed)
    if failed:
        return CmdResult.fail(msg=_failed_tests_msg(failed, total), value=str(path.resolve()))
    # Return the script path so scripts can confirm what was run.
    return CmdResult.ok(value=path)


def _results_path(ctx: PluginContext, script_path: Path, template: str) -> Path:
    """Where ``/proto.run`` writes a script's ``json_file``, asked before anything is sent.

    In ``test/`` beside the script, where ``termapy --proto`` puts it.  A host
    confined to the config's folder keeps them in its ``proto/test/`` wherever
    the script came from, and an MCP client neither lands in a code folder nor
    replaces a file outside that folder (registry ``mcp-no-code-writes``).

    Args:
        ctx: Plugin context, for the config's folders and the guards.
        script_path: The ``.pro`` file being run.
        template: Its ``json_file`` value.

    Returns:
        The path to write.

    Raises:
        ValueError: The template is not a plain file name.
        MissingCapability: An MCP client may not write there.
    """
    confined = not ctx.capabilities.filesystem_unconfined
    folder = Path(ctx.fs.proto_dir) if confined else script_path.parent
    config_name = Path(ctx.config_path).stem if ctx.config_path else ""
    out_path = result_path(folder / PROTO_RESULTS, template, script_path.stem, config_name)
    ctx.fs.guard_code_folder(out_path.parent)
    ctx.fs.guard_file_write(out_path)
    return out_path


def _failed_tests_msg(failed: int, total: int) -> str:
    """The failure ``/proto.run`` answers with when a test failed, as ``termapy --proto`` exits 1."""
    return f"{failed} of {total} tests failed"


def _handler_debug(ctx: PluginContext, args: str) -> CmdResult:
    """Open the interactive protocol debug screen for a TOML .pro script.

    Args:
        ctx: Plugin context.
        args: Filename of the ``.pro`` script.  A bare call never
            arrives: the dispatcher opens the Proto picker in the TUI
            (``picker="proto"``) and runs ``/proto.list`` elsewhere
            (``PICKERS``).
    """
    filename = args.strip()
    if not filename:
        raise UsageError()

    try:
        path = _resolve_proto_file(ctx, filename)
    except FileNotFoundError as e:
        return CmdResult.fail(msg=str(e))

    try:
        text = path.read_text(encoding="utf-8-sig")
        script = parse_toml_script(text)
    except (ValueError, OSError) as e:
        return CmdResult.fail(msg=f"Script error: {e}")

    if not script.tests:
        return CmdResult.fail(msg="Script has no tests.")

    ctx.internal.open_proto_debug(path, script)
    return CmdResult.ok(value=path)


def _handler_hex(ctx: PluginContext, args: str) -> CmdResult:
    """Query, set, or toggle hex display of received bytes.

    When enabled, received serial data is shown as hex rows built from
    the bytes as received (see /term.hex's long help); sent text is not
    shown in hex.  Bare invocation QUERIES (shows state, mutates nothing);
    ``on``/``off`` sets; the explicit verb ``toggle`` flips; anything else
    errors.  Same setting grammar as /term.hex (which toggles this same
    ``flags["hex"]``); the "should /proto.hex just alias /term.hex"
    question is a separate UX call.

    Args:
        ctx: Plugin context for internal-handle access.
        args: bare (query), on/off (set), or ``toggle`` (flip).
    """
    try:
        action = parse_bool_setting(args)
    except ValueError as e:
        return CmdResult.fail(msg=str(e))
    flags = ctx.ns("flags")
    if action is SETTING_QUERY:
        pass
    elif action is SETTING_TOGGLE:
        flags["hex"] = not flags["hex"]
    else:
        flags["hex"] = action
    # The answer is the switch, a bool (registry value-typed), spelled
    # on/off as every setting command answers (registry setting-reply-is-value).
    state = bool(flags.get("hex", False))
    ctx.io.result(value_text(state))
    return CmdResult.ok(value=state)


def _handler_list(ctx: PluginContext, args: str) -> CmdResult:
    """``/proto.list`` -- list .pro scripts with the name each declares.

    The generic folder listing plus a TITLE column (and a ``title`` key in
    each data record), what the Proto picker shows: ``protocol.script_name``
    for both.  A script without a name, or one that does not parse, still
    appears with an empty title.
    """
    files = listed_files(ctx, ctx.fs.proto_dir, FOLDER_PATTERNS[PROTO])
    title = Column("TITLE", lambda record: record["title"])
    return file_table(
        "proto/",
        "script",
        files,
        extra=((title, script_name, "title"),),
        **folder_links(PROTO),
    )


def _handler_info(ctx: PluginContext, args: str) -> CmdResult:
    """Show current protocol mode state.

    Displays hex display mode and connection status, a record answer
    (registry ``record-one-format``) with both as booleans in ``data``.
    The value is None: the two are independent, and ``/proto.hex``
    answers the mode (registry ``value-is-scalar``).

    Args:
        ctx: Plugin context for state and output.
        args: Ignored.
    """
    hex_mode = bool(ctx.ns("flags")["hex"])
    connected = ctx.serial.is_connected()
    return CmdResult.record(
        {"hex": hex_mode, "connected": connected},
        [("Hex Mode", "on" if hex_mode else "off"), ("Connected", "yes" if connected else "no")],
        value=None,
    )


# ---- CRC subcommand handlers ----------------------------------------------


def _handler_crc_list(ctx: PluginContext, args: str) -> CmdResult:
    """List available CRC algorithms, optionally filtered by a name pattern.

    Args:
        ctx: Plugin context for output.
        args: Optional name pattern (registry ``name-one-matcher``):
            ``modbus`` contains, ``crc16*`` a glob.  None matching is an
            empty table.
    """
    registry = get_crc_registry()
    pattern = args.strip()

    # Skip backward-compat aliases (crc16m, crc16x)
    aliases = {"crc16m", "crc16x"}
    names = sorted(name for name in registry if name not in aliases and matches(name, pattern))

    # A list answer (registry list-one-format), narrowest CRCs first.
    records = []
    for name in names:
        entry = CRC_CATALOGUE.get(name)
        records.append(
            {
                "name": name,
                "width": entry["width"] if entry else registry[name].width * 8,
                "description": entry.get("desc", "") if entry else "(plugin)",
            }
        )
    records.sort(key=lambda record: (record["width"], record["name"]))
    return CmdResult.table("CRC algorithms", "algorithm", _CRC_COLUMNS, records)


_CRC_COLUMNS = (
    Column("NAME", lambda record: record["name"]),
    Column("WIDTH", lambda record: str(record["width"]), right=True),
    Column("DESCRIPTION", lambda record: record["description"]),
)


def _handler_crc_info(ctx: PluginContext, args: str) -> CmdResult:
    """Show detailed parameters for a named CRC algorithm, and the engine that computes it.

    A record answer (registry ``record-one-format``): the parameters are
    ``data`` as integers and booleans, and read as uppercase hex in the
    prose.  The engine is crcglot's own word for it (``backend()``):
    ``c``, its compiled extension, or ``python``, the fallback where the
    extension did not load, which gives the same answers far more slowly.

    Args:
        ctx: Plugin context for output.
        args: Algorithm name (e.g. ``"crc16-modbus"``).
    """
    p = ctx.prefix
    name = args.strip().lower()
    if not name:
        raise UsageError()

    entry = CRC_CATALOGUE.get(name)
    if entry is None:
        # Check if it's a plugin-only algorithm
        registry = get_crc_registry()
        if name in registry:
            alg = registry[name]
            ctx.io.output(f"  {name} (plugin, {alg.width * 8}-bit)")
            ctx.io.output("  No catalog parameters - loaded from plugin file.")
            return CmdResult.ok(value=name)
        ctx.io.output(f"Use '{p}proto.crc.list' to see available algorithms.")
        return CmdResult.fail(msg=f"Unknown algorithm: {name}{_did_you_mean(name)}")

    w = entry["width"]
    hex_w = w // 4
    desc = entry.get("desc", "")
    specs = [f"CRC:{name}"] if w == 8 else [f"CRC:{name}_le", f"CRC:{name}_be"]
    engine = crcglot_backend()
    engine_text = (
        f"{engine} (crcglot's C extension is not loaded; slower)" if engine == "python" else engine
    )
    data = {
        "name": name,
        "description": desc,
        "width": w,
        "poly": entry["poly"],
        "init": entry["init"],
        "refin": entry["refin"],
        "refout": entry["refout"],
        "xorout": entry["xorout"],
        "check": entry["check"],
        "spec": specs,
        "engine": engine,
    }
    rows = [
        ("Width", f"{w} bits ({w // 8} bytes)"),
        ("Poly", f"0x{entry['poly']:0{hex_w}X}"),
        ("Init", f"0x{entry['init']:0{hex_w}X}"),
        ("RefIn", str(entry["refin"])),
        ("RefOut", str(entry["refout"])),
        ("XorOut", f"0x{entry['xorout']:0{hex_w}X}"),
        ("Check", f"0x{entry['check']:0{hex_w}X}  (CRC of '123456789')"),
        ("Spec", "  or  ".join(specs)),
        ("Engine", engine_text),
    ]
    title = ((name, "bold"), (desc, "")) if desc else ((name, "bold"),)
    # The value is the algorithm name so scripts can confirm the lookup.
    return CmdResult.record(data, rows, value=name, title=title)


def _handler_crc_calc(ctx: PluginContext, args: str) -> CmdResult:
    """Compute a CRC over the provided data.

    The data is read exactly as ``/proto.send`` reads it
    (``protocol.parse_data``): bare tokens are hex bytes in any spelling,
    text goes in quotes, and the two mix.  The calc command once guessed
    instead -- anything that was not all two-character pairs became text,
    so ``0x01 0x03`` and ``0103`` silently got the CRC of their
    characters.  An existing file path reads that file's bytes.

    Args:
        ctx: Plugin context for output.
        args: Algorithm name followed by data (hex bytes, quoted text, or a file).
    """
    parts = args.strip().split(None, 1)
    if not parts:
        raise UsageError()

    name = parts[0].lower()

    registry = get_crc_registry()
    alg = registry.get(name)
    if alg is None:
        p = ctx.prefix
        ctx.io.output(f"Use '{p}proto.crc.list' to see available algorithms.")
        return CmdResult.fail(msg=f"Unknown algorithm: {name}{_did_you_mean(name)}")

    # No data provided - use the standard check string "123456789"
    check_mode = len(parts) < 2
    file_path: Path | None = None
    if check_mode:
        data = b"123456789"
        data_str = '"123456789"'
    else:
        data_str = parts[1]
        # A file argument reads host bytes (an existence/size/CRC oracle);
        # contain it to the sandbox under MCP.  Literal hex/text data is
        # not a path, so this is a no-op for the normal case.
        ctx.fs.guard_external_path(data_str, "CRC data path")
        # Check if the data argument is a file path
        candidate = Path(data_str)
        if candidate.is_file():
            file_path = candidate
            try:
                data = file_path.read_bytes()
            except OSError as e:
                return CmdResult.fail(msg=f"Cannot read file: {e}")
        else:
            try:
                data = parse_data(data_str)
            except ValueError as e:
                # Unquoted text is the one way to land here by habit.
                # The reader names its own fix for a 0x token; text typed
                # bare by habit is the other way to land here.
                quoted = '"' in data_str or "0x prefix" in str(e)
                hint = "" if quoted else f' (text goes in quotes: "{data_str}")'
                return CmdResult.fail(msg=f"Parse error: {e}{hint}")

    if not data:
        return CmdResult.fail(msg="No data to compute CRC over.")

    crc_val = alg.compute(data)
    hex_w = alg.width * 2
    crc_hex = f"0x{crc_val:0{hex_w}X}"

    # Show LE/BE byte representations
    crc_bytes = crc_val.to_bytes(alg.width, "big")
    crc_le = " ".join(f"{b:02X}" for b in reversed(crc_bytes))
    crc_be = " ".join(f"{b:02X}" for b in crc_bytes)

    ctx.io.output(f"  Algorithm: {name}")
    if file_path is not None:
        ctx.io.output(f"  Source:    file '{file_path}'")
        ctx.io.output(f"  Size:      {len(data)} bytes")
    elif _is_one_quoted_string(data_str):
        ctx.io.output(f"  Data:      {data_str.strip()}  ({len(data)} bytes)")
    else:
        ctx.io.output(f"  Data:      {format_hex(data)}  ({len(data)} bytes)")
    ctx.io.output(f"  CRC:       {crc_hex}")
    if alg.width > 1:
        ctx.io.output(f"  Bytes LE:  {crc_le}")
        ctx.io.output(f"  Bytes BE:  {crc_be}")
    else:
        ctx.io.output(f"  Byte:      {crc_be}")

    # crcglot 0.23 advisory: a handful of algorithms (the IEEE crc32
    # family today) have a stdlib / canonical-package fast path that
    # beats any generated code by ~30x on CPU CRC instructions.  Flag
    # it as a status hint so high-volume users see the recommendation.
    from crcglot import ALGORITHMS, has_faster_alternative

    entry_info = ALGORITHMS.get(name)
    if entry_info is not None and has_faster_alternative(entry_info):
        ctx.io.status(
            f"  Note: a stdlib fast path exists for {name} (e.g. Python "
            f"zlib.crc32, ~30x faster than generated code)."
        )

    # In check mode, verify against the catalog's expected value
    if check_mode:
        entry = CRC_CATALOGUE.get(name)
        if entry and "check" in entry:
            expected = entry["check"]
            if crc_val == expected:
                ctx.io.output(
                    f"  Check:     PASS - matches expected 0x{expected:0{hex_w}X}",
                    "green",
                )
            else:
                ctx.io.output(
                    f"  Check:     FAIL - expected 0x{expected:0{hex_w}X}",
                    "red",
                )
    return CmdResult.ok(value=crc_hex)


def _write_crc_codegen_files(
    result: str | tuple[str, str],
    lang: str,
    file_stem: str,
    folder: Path,
    guard_file_write: Callable[[Path], None],
) -> list:
    """Write codegen output to disk; return the list of written ``Path``s.

    The C generator returns a ``(header, source)`` tuple; everything
    else returns a single source string.  This helper handles both
    shapes and picks the per-language extension from
    ``crcglot.LANGUAGES[lang].extensions``.  Extracted out of ``_crc_codegen`` so
    the file-writing logic is testable without spinning up a full
    PluginContext.

    Args:
        result: Generator output (string for python/rust/vhdl;
            ``(header, source)`` tuple for c).
        lang: Target language code (``c``, ``python``, ``rust``,
            ``vhdl``).
        file_stem: User-supplied stem; the per-language extension is
            appended.
        folder: The folder the file(s) are written in, the config's
            ``firmware/`` unless ``file=`` names another.
        guard_file_write: ``ctx.fs.guard_file_write``, asked about every file
            before any is written, so a refusal leaves no half of a C pair.

    Returns:
        List of ``Path`` objects, one per file written.  Length 2 for
        C (.h + .c), length 1 for the other languages.
    """
    from crcglot import LANGUAGES

    extensions = LANGUAGES[lang].extensions if lang in LANGUAGES else (".txt",)
    contents = result if isinstance(result, tuple) else (result,)
    paths = [folder / f"{file_stem}{ext}" for ext in extensions[: len(contents)]]
    for path in paths:
        guard_file_write(path)
    # ``str(content)`` casts -- ``result`` comes from a crcglot generator
    # Callable, so ty widens its elements to ``object``; runtime always
    # returns strings.
    for path, content in zip(paths, contents):
        path.write_text(str(content), encoding="utf-8")
    return paths


_CRC_CODEGEN_KV_KEYS = {
    "file",
    "width",
    "poly",
    "init",
    "refin",
    "refout",
    "xorout",
    "name",
    "desc",
    "symbol",
    "style",
    "naming",
}


def _parse_int_value(value: str, key: str) -> int:
    """Read a codegen integer with the shared number reader (``0x``, ``Nh`` or decimal).

    Raises:
        ValueError: ``Invalid <key>: <value>`` when it is not a number.
    """
    number = parse_number(value)
    if number is None:
        raise ValueError(f"Invalid {key}: {value.strip()}")
    return number


def _did_you_mean(name: str) -> str:
    """The `` -- did you mean X, Y?`` suffix for an unknown algorithm, ``""`` when crcglot has none."""
    from crcglot import suggest_algorithms

    # crcglot owns its names and how to rank them; termapy owns the phrasing.
    return did_you_mean(suggest_algorithms(name, limit=4))


def _symbol_from_stem(file_stem: str) -> str:
    """Derive a valid C/Rust/Python identifier from a file path / stem.

    Strips the directory part and replaces ``-`` and ``.`` with ``_``
    so a stem like ``out/my-crc.v1`` becomes ``my_crc_v1``.
    """
    from pathlib import Path

    base = Path(file_stem).name
    return base.replace("-", "_").replace(".", "_")


def _crc_codegen(ctx: PluginContext, args: str, lang: str) -> CmdResult:
    """Generate CRC source code in the specified language.

    Two invocation shapes:

    * **Catalog lookup** (existing): ``<algorithm-name> [file=stem]
      [symbol=name]``.  Looks ``algorithm-name`` up in
      ``CRC_CATALOGUE``; ``symbol=`` overrides the default function
      name; ``file=`` writes to disk and (if no ``symbol=`` given)
      also sets the function name from the file basename.
    * **Custom CRC** (new): ``width=N poly=X [init=...] [refin=...]
      [refout=...] [xorout=...] [name=...] [desc=...] [file=stem]
      [symbol=name]``.  Builds a synthetic catalog entry from raw
      Rocksoft/Williams parameters and computes the check value via
      the same generic engine that drives the bundled catalog.

    Args:
        ctx: Plugin context for output.
        args: See above.
        lang: Target language (c, python, rust, vhdl).
    """
    from pathlib import Path

    from crcglot import LANGUAGES, AlgorithmInfo, Crc, generic_crc

    # Variant resolution: crcglot 0.10 introduced one ``variant=``
    # literal ("bitwise" / "table" / "slice8") in place of separate
    # boolean kwargs; 0.23 added ``"auto"`` and made it the upstream
    # default (picks the fastest implementation per (language,
    # width) -- slice8 at width 32/64, table at width >= 8, bitwise
    # for sub-byte).  termapy mirrors the upstream default so bare
    # /proto.crc.<lang> matches ``crcglot <lang>`` and ``--fast``.
    #
    # Two flag tiers map to the same variant axis:
    #
    #   --fast / --small         -- crcglot 0.23's user-facing vocabulary.
    #                              --fast forces ``auto`` (fastest the
    #                              language+width supports); --small forces
    #                              ``bitwise`` (smallest code).  Mutually
    #                              exclusive with each other AND with the
    #                              explicit --table / --slice8 below.
    #   --table / --slice8       -- explicit variant overrides for users
    #                              who know exactly which implementation
    #                              shape they want.  Mutually exclusive
    #                              with each other.
    #
    # No flag at all => ``auto`` (the upstream default).
    explicit = [f for f in ("--small", "--fast", "--table", "--slice8") if ctx.flag(f)]
    if len(explicit) > 1:
        return CmdResult.fail(
            msg=f"Variant flags are mutually exclusive; got {', '.join(explicit)}"
        )
    if ctx.flag("--small"):
        variant = "bitwise"
    elif ctx.flag("--fast"):
        variant = "auto"
    elif ctx.flag("--slice8"):
        variant = "slice8"
    elif ctx.flag("--table"):
        variant = "table"
    else:
        variant = "auto"

    # --slice8 fallback, data-driven from crcglot's per-language variant
    # set.  A language gets --slice8 registered (see _build_one_crc_lang_
    # command) whenever it has a table-driven variant -- so if the user
    # passes --slice8 but the language doesn't emit slice-by-8 natively,
    # fall back to --table with a one-line note rather than erroring.
    # Python is the one current case (table but no slice8): its note
    # calls out the measured 0.79x CPython regression specifically.
    if variant == "slice8":
        from crcglot import LANGUAGES

        variants = LANGUAGES[lang].variants if lang in LANGUAGES else frozenset()
        if "slice8" not in variants:
            if lang == "python":
                note = (
                    "Note: --slice8 is slower than --table in CPython "
                    "(measured 0.79x); using --table instead."
                )
            else:
                note = f"Note: --slice8 not available for {lang}; using --table instead."
            ctx.io.output(note, "yellow")
            variant = "table"

    # Parse all ``key=value`` tokens manually -- termapy's
    # registered-flag system is bool-only.  Anything that isn't a
    # recognized key=value pair drops into ``name_tokens`` and
    # (for catalog mode) is treated as the algorithm name.
    kv: dict[str, str] = {}
    name_tokens: list[str] = []
    for token in args.strip().split():
        if "=" in token:
            k, v = token.split("=", 1)
            if k in _CRC_CODEGEN_KV_KEYS:
                kv[k] = v
                continue
        name_tokens.append(token)

    # Reject flags the language doesn't support.  Languages that DO
    # register a flag (--table on c/python/rust/..., --slice8 on
    # c/rust/...) have it stripped by the dispatcher before we get here.
    # But bitwise-only languages (vhdl, verilog) register NO variant
    # flags, so the dispatcher passes --table / --slice8 through as bare
    # tokens -- which would otherwise be silently ignored.  Anything
    # left in name_tokens that starts with "--" is an unsupported flag;
    # tell the user instead of dropping it.  (Algorithm names like
    # "crc16-modbus" have internal dashes but never start with "--".)
    stray = next((name_token for name_token in name_tokens if name_token.startswith("--")), None)
    if stray is not None:
        from crcglot import LANGUAGES

        supported = sorted(LANGUAGES[lang].variants) if lang in LANGUAGES else []
        disp = LANGUAGES[lang].display_name if lang in LANGUAGES else lang
        return CmdResult.fail(
            msg=f"{ctx.prefix}proto.crc.{lang} doesn't accept {stray} "
            f"({disp} emits {', '.join(supported) or 'bitwise'} only)"
        )

    file_stem = kv.get("file")
    if file_stem == "":
        return CmdResult.fail(msg="file= requires a value (e.g. file=crc_my)")
    symbol_override = kv.get("symbol")
    if symbol_override == "":
        return CmdResult.fail(msg="symbol= requires a value")

    # crcglot applies its default style when style= is omitted, so forward only one typed.
    style = kv.get("style")
    if style == "":
        return CmdResult.fail(msg="style= requires a value")
    if style is not None:
        from crcglot.comments.registry import (
            comment_style_for,
            styles_for_language,
        )

        try:
            comment_style_for(lang, style)
        except ValueError:
            allowed = styles_for_language(lang)
            return CmdResult.fail(
                msg=f"Unknown style: {style} (allowed for {lang}: {', '.join(allowed)})"
            )

    # Naming convention: crcglot 0.13+ exposes a per-language curated
    # set via ``LanguageInfo.naming`` (snake / camel / pascal subset)
    # with ``default_naming`` picking the idiomatic one (snake for
    # C/Rust/Python/Verilog/VHDL, pascal for Go/C#, camel for
    # Java/TypeScript).  Only forward when the user explicitly passes
    # ``naming=`` so crcglot's per-language default applies otherwise.
    naming = kv.get("naming")
    if naming == "":
        return CmdResult.fail(msg="naming= requires a value")
    if naming is not None:
        from crcglot import LANGUAGES

        allowed_naming = LANGUAGES[lang].naming if lang in LANGUAGES else frozenset()
        if naming not in allowed_naming:
            return CmdResult.fail(
                msg=f"Unknown naming: {naming} "
                f"(allowed for {lang}: {', '.join(sorted(allowed_naming))})"
            )

    is_custom = "width" in kv

    if is_custom:
        # ----- Custom CRC: build synthetic entry from raw params -----
        if "poly" not in kv:
            return CmdResult.fail(msg="Custom CRC requires poly=...")
        try:
            width = _parse_int_value(kv["width"], "width")
            poly = _parse_int_value(kv["poly"], "poly")
            init = _parse_int_value(kv.get("init", "0"), "init")
            xorout = _parse_int_value(kv.get("xorout", "0"), "xorout")
            refin = parse_bool(kv.get("refin"), default=False, what="refin")
            refout = parse_bool(kv.get("refout"), default=False, what="refout")
        except ValueError as e:
            return CmdResult.fail(msg=f"Custom CRC param: {e}")
        if width not in (8, 16, 32, 64):
            return CmdResult.fail(msg="Custom CRC width must be 8, 16, 32, or 64")
        if variant == "slice8":
            # Defer the slice8/width-32-or-64 rule to crcglot via
            # ``LanguageInfo.variants_for_width`` -- the rule lives
            # next to the generators that enforce it.
            from crcglot import LANGUAGES

            if "slice8" not in LANGUAGES[lang].variants_for_width(width):
                return CmdResult.fail(msg=f"--slice8 requires width=32 or 64 (got width={width})")

        # Compute the check value (CRC of "123456789") via the same
        # engine that powers the bundled catalog.  Embedded in the
        # generated _self_test so downstream users can verify too.
        # crcglot 0.23 narrowed generic_crc to take one Crc value
        # object instead of seven positional ints.
        check = generic_crc(
            b"123456789",
            Crc(
                width=width,
                poly=poly,
                init=init,
                refin=refin,
                refout=refout,
                xorout=xorout,
            ),
        )

        custom_name = kv.get("name") or "crc_custom"
        # Unify with the catalog-lookup branch's ``name`` so the
        # downstream stdout banner (which references ``name``) works for
        # custom params too -- previously custom + C + stdout crashed
        # with an unbound ``name``.
        name = custom_name
        desc = kv.get("desc") or (
            f"Custom CRC-{width} (poly=0x{poly:X}, init=0x{init:X}, "
            f"refin={refin}, refout={refout}, xorout=0x{xorout:X})"
        )
        # crcglot's *_from_entry generators take a typed AlgorithmInfo,
        # not a dict.  0.10 dropped the ``name`` field (the name is
        # always the dict key in the catalog); we still pass it
        # separately to ``gen_entry(custom_name, entry, ...)`` below.
        # 0.11 added a required ``source`` provenance string -- "reveng"
        # for catalog entries, free-form citation otherwise.  --custom
        # params are exactly that: the user.
        entry = AlgorithmInfo(
            width=width,
            poly=poly,
            init=init,
            refin=refin,
            refout=refout,
            xorout=xorout,
            check=check,
            desc=desc,
            source="user",
        )
        # Symbol resolution: explicit > file basename > name=.
        symbol = (
            symbol_override
            or (_symbol_from_stem(file_stem) if file_stem else None)
            or _symbol_from_stem(custom_name)
        )

        # Looked up here, not in a module-level dict: a language's generator
        # loads its crcglot.lang module, and only this one is needed.
        language = LANGUAGES.get(lang)
        if language is None:
            return CmdResult.fail(msg=f"Unknown language: {lang}")
        gen_entry = language.generator_from_entry
        gen_kwargs: dict[str, object] = {"symbol": symbol, "variant": variant}
        if style is not None:
            gen_kwargs["comment_style"] = style
        if naming is not None:
            gen_kwargs["naming"] = naming
        result = gen_entry(custom_name, entry, **gen_kwargs)
    else:
        # ----- Catalog lookup (existing path) -----
        names = [name_token.lower() for name_token in name_tokens]
        if not names:
            # Two-form synopsis (catalog XOR custom width=/poly=) -- documented
            # hand-rolled boundary (CLAUDE.md "params vs hand-rolled"); raise
            # UsageError would show only the single-form args= declaration.
            p = ctx.prefix
            return CmdResult.fail(
                msg=(
                    f"Usage: {p}proto.crc.{lang} <algorithm> {{name ...}} "
                    "{--table} {file=stem} {symbol=name} {style=STYLE}\n"
                    f"   or: {p}proto.crc.{lang} width=N poly=X "
                    "{init=...} {refin=...} {refout=...} {xorout=...} "
                    "{name=...} {file=...} {symbol=...} {style=STYLE}"
                )
            )

        language = LANGUAGES.get(lang)
        if language is None:
            return CmdResult.fail(msg=f"Unknown language: {lang}")
        gen = language.generator

        # Multi-algorithm bundle: call the generator once per algorithm,
        # then merge via the language's combiner.  Mirrors crcglot's
        # library-level "loop + combine" pattern (combine_<lang> in
        # crcglot.lang.<lang>).  symbol= is rejected because there's no
        # single symbol to override -- each bundled algorithm gets its
        # own default symbol from its catalog name.
        if len(names) > 1:
            if symbol_override is not None:
                return CmdResult.fail(
                    msg="symbol= not allowed when bundling multiple "
                    "algorithms (each algorithm keeps its own symbol)"
                )
            from crcglot import LANGUAGES

            if variant == "slice8":
                # ``variants_for_widths`` returns the intersection across
                # every member's allowed-variant set, so the slice8 +
                # width-32/64 rule applies bundle-wide for free.
                from termapy.protocol.crc import CRC_CATALOGUE

                widths = [CRC_CATALOGUE[n]["width"] for n in names if n in CRC_CATALOGUE]
                if widths and "slice8" not in LANGUAGES[lang].variants_for_widths(widths):
                    bad = [w for w in sorted(set(widths)) if w not in (32, 64)]
                    return CmdResult.fail(
                        msg=f"--slice8 requires every bundled CRC to be "
                        f"width=32 or 64; got widths {bad}"
                    )
            combiner = LANGUAGES[lang].combiner
            gen_kwargs_each: dict[str, object] = {"variant": variant}
            if style is not None:
                gen_kwargs_each["comment_style"] = style
            if naming is not None:
                gen_kwargs_each["naming"] = naming
            parts = []
            for n in names:
                part = gen(n, **gen_kwargs_each)
                if part is None:
                    ctx.io.output(f"Use '{ctx.prefix}proto.crc.list' to see available algorithms.")
                    return CmdResult.fail(msg=f"Unknown algorithm: {n}{_did_you_mean(n)}")
                parts.append(part)
            # Combined file stem: file= wins; otherwise let crcglot
            # derive a canonical one from the algorithm names.
            from crcglot import default_stem

            bundle_stem = file_stem or default_stem(names)
            result = combiner(parts, bundle_stem)
            name = bundle_stem
        else:
            name = names[0]

            # Symbol resolution: explicit > file basename > generator default.
            symbol = symbol_override or (_symbol_from_stem(file_stem) if file_stem else None)

            if variant == "slice8":
                # Defer the slice8/width rule to crcglot via
                # ``LanguageInfo.variants_for_width`` so the rule lives
                # with the generators that enforce it.
                from crcglot import LANGUAGES

                from termapy.protocol.crc import CRC_CATALOGUE

                entry = CRC_CATALOGUE.get(name)
                if entry is not None and (
                    "slice8" not in LANGUAGES[lang].variants_for_width(entry["width"])
                ):
                    return CmdResult.fail(
                        msg=f"--slice8 requires width=32 or 64; {name} is width={entry['width']}"
                    )
            gen_kwargs_single: dict[str, object] = {
                "symbol": symbol,
                "variant": variant,
            }
            if style is not None:
                gen_kwargs_single["comment_style"] = style
            if naming is not None:
                gen_kwargs_single["naming"] = naming
            result = gen(name, **gen_kwargs_single)
            if result is None:
                ctx.io.output(f"Use '{ctx.prefix}proto.crc.list' to see available algorithms.")
                return CmdResult.fail(msg=f"Unknown algorithm: {name}{_did_you_mean(name)}")

    # ----- File output mode (file=STEM) -----
    if file_stem is not None:
        # Generated source is device code for this config: it goes in the
        # config's firmware/ folder, never the working directory (registry
        # writes-in-cfg-folder).  A folder in the stem is under the
        # config's folder; one outside it passes the sandbox guard.  Only
        # this mode needs a config, so the handler says so, not the gate.
        if not ctx.config_path:
            return CmdResult.fail(msg=STATE_MESSAGES["config_loaded"])
        stem = Path(file_stem)
        given = "" if stem.parent == Path(".") else str(stem.parent)
        folder = write_destination(ctx, given, FIRMWARE)
        try:
            written = _write_crc_codegen_files(
                result, lang, stem.name, folder, ctx.fs.guard_file_write
            )
        except OSError as e:
            return CmdResult.fail(msg=f"Write error: {e}")
        # The reply naming the files is a write's answer, as /firmware.copy's is.
        ctx.io.result(f"Wrote {', '.join(str(p) for p in written)}")
        files = [str(path) for path in written]
        return CmdResult.ok(value=len(files), data={"files": files})

    # ----- Stdout mode (default) -----
    # generate_c returns a (header, source) tuple so the same algorithm
    # gives a complete C and C++-friendly pair.  generate_python /
    # generate_rust still return a single source string.  Render both
    # shapes with file-name banners so the user can split them easily.
    if isinstance(result, tuple):
        fname = name.replace("-", "_").replace(".", "_")
        header, source = result
        banner_h = f"/* ====== {fname}.h ====== */"
        banner_c = f"/* ====== {fname}.c ====== */"
        combined = "\n".join([banner_h, header, "", banner_c, source])
        # The generated source is the answer, so quiet shows it
        # (registry answer-text-on-result).
        for line in combined.split("\n"):
            ctx.io.result_markup(f"  [green]{escape_markup(line)}[/]")
        return CmdResult.ok(value=combined)

    code = result
    for line in code.split("\n"):
        ctx.io.output_markup(f"  [green]{escape_markup(line)}[/]")
    # Return the generated source so scripts can write it to disk.
    return CmdResult.ok(value=code)


def _parse_find_args(text: str) -> dict[str, str]:
    """Parse /proto.crc.find arguments.

    ``bin=`` and ``asc=`` each consume everything after them to end
    of line (a captured packet may contain spaces and can't be split
    by whitespace).  ``width=`` and ``endian=`` are single-token
    filters and must come before the bin/asc argument.

    Returns a dict with keys ``mode`` ("bin" or "asc"), ``payload``
    (the captured packet string), and optionally ``width`` /
    ``endian``.  Returns empty dict if neither bin= nor asc= is
    present.
    """
    result: dict[str, str] = {}
    stripped = text.strip()
    for key in ("bin", "asc", "cmd"):
        marker = key + "="
        idx = stripped.find(marker)
        if idx != -1 and (idx == 0 or stripped[idx - 1].isspace()):
            result["mode"] = key
            result["payload"] = stripped[idx + len(marker) :].strip()
            stripped = stripped[:idx].strip()
            break
    for token in stripped.split():
        if token.startswith("width="):
            result["width"] = token[len("width=") :]
        elif token.startswith("endian="):
            result["endian"] = token[len("endian=") :]
        elif token.startswith("form="):
            result["form"] = token[len("form=") :]
    return result


def _handler_crc_find(ctx: PluginContext, args: str) -> CmdResult:
    """Identify the CRC algorithm used in a captured packet.

    Two input modes:

      - ``bin=<hex>``  -- a captured frame as hex bytes.
      - ``asc=<text>`` -- a packet whose trailing chars are the
        hex-encoded CRC.

      - ``cmd=<trigger>`` -- send a plain trigger and detect on the
        response (devices that answer without a valid-CRC query).

    The actual identification work is ``crcglot.detect``; termapy
    just shuttles bytes in and formats the result.
    """
    # Hand-rolled (CLAUDE.md, Declarative Command Parameters): mode
    # dispatch over three mutually exclusive to-end-of-line keywords
    # (bin= / asc= / cmd=), which a single rest param cannot express.
    kw = _parse_find_args(args)
    if "mode" not in kw:
        raise UsageError()

    try:
        width_filter = int(kw["width"]) if "width" in kw else None
    except ValueError:
        return CmdResult.fail(msg="Invalid width: must be 8, 16, 32, or 64")
    if width_filter is not None and width_filter not in (8, 16, 32, 64):
        return CmdResult.fail(msg="Invalid width: must be 8, 16, 32, or 64")

    endian_filter = kw.get("endian", "").lower()
    if endian_filter and endian_filter not in ("be", "le"):
        return CmdResult.fail(msg="Invalid endian: must be be or le")
    # crcglot's detect uses "big" / "little" / "both" -- map from the
    # shorter "be" / "le" that termapy exposes to users.
    endian_arg: Literal["big", "little", "both"]
    if endian_filter == "be":
        endian_arg = "big"
    elif endian_filter == "le":
        endian_arg = "little"
    else:
        endian_arg = "both"

    # Payload form: crcglot 0.23+ recognizes named wrappers (e.g.
    # ``crclink`` JSON frames).  Pass ``form=`` straight through; on
    # an unknown form, validate up-front with a clear list of what
    # crcglot ships so the user can pick.
    form = kw.get("form")
    if form == "":
        return CmdResult.fail(msg="form= requires a value")
    if form is not None:
        from crcglot import FORMATS

        if form not in FORMATS:
            return CmdResult.fail(
                msg=f"Unknown form: {form} (known: {', '.join(sorted(FORMATS)) or '(none)'})"
            )

    mode = kw["mode"]
    if mode == "bin":
        try:
            # A packet is hex only; text has its own keyword, asc=.
            packet: bytes = parse_hex(kw["payload"])
        except ValueError as e:
            return CmdResult.fail(msg=f"Parse error: {e}")
        if form is not None:
            # Form matching runs a text regex over the packet, so we
            # decode the bytes first and let detect's auto-mode pick
            # text.  Defaulting to UTF-8 matches crclink (and every
            # form that ships today); a future non-UTF-8 form would
            # need its own encoding plumbed through here.
            try:
                packet_text = packet.decode("utf-8")
            except UnicodeDecodeError:
                return CmdResult.fail(msg=f"form={form} requires UTF-8 decodable bytes")
            result = detect(
                packet_text,
                match="all",
                endian=endian_arg,
                form=form,
            )
        else:
            result = detect(
                packet,
                mode="binary",
                match="all",
                endian=endian_arg,
            )
        return _render_detect_result(
            ctx,
            result,
            len(packet),
            width_filter,
            is_text=False,
        )

    if mode == "cmd":
        # Send a trigger, capture the response, detect on it.  Useful
        # when the device responds to a plain trigger (the demo's
        # AT+PKT, NMEA talkers, debug consoles, test equipment).  NOT
        # useful against a strict CRC-validating slave where the
        # trigger itself needs a valid CRC -- you'd already know the
        # algorithm in that case.  Revived from commit c06476a.
        if form is not None:
            return CmdResult.fail(
                msg="form= is not compatible with cmd= "
                "(form= matches a wrapped frame; cmd= captures raw bytes -- "
                "decode the captured response with form= via bin= afterwards)"
            )
        if not ctx.serial.is_connected():
            return CmdResult.fail(msg=STATE_MESSAGES["serial_connected"])
        send = kw["payload"]
        if not send:
            return CmdResult.fail(msg="Empty cmd= payload")
        captured = _send_and_capture(ctx, [_encode_device_cmd(ctx, send)])
        if captured is None:
            return CmdResult.fail(msg="No response within timeout")
        # One frame cannot tell a line ending from a CRC ending in 0x0A:
        # detect without the ending first, then on the frame whole.
        frame = _strip_common_terminator([captured])[0]
        result = detect(frame, mode="binary", match="all", endian=endian_arg)
        if frame != captured and not _width_matches(result.candidates, width_filter):
            whole = detect(captured, mode="binary", match="all", endian=endian_arg)
            if _width_matches(whole.candidates, width_filter):
                frame, result = captured, whole
        return _render_detect_result(
            ctx,
            result,
            len(frame),
            width_filter,
            is_text=False,
        )

    # mode == "asc"
    if form is not None:
        return CmdResult.fail(
            msg="form= is not compatible with asc= "
            "(asc= splits trailing hex; form= matches a full wrapper -- "
            "pass the wrapped frame via bin= instead)"
        )
    text = kw["payload"]
    if not text:
        return CmdResult.fail(msg="Empty asc= payload")
    result = _detect_ascii(text, endian_arg, width_filter)
    return _render_detect_result(
        ctx,
        result,
        len(text),
        width_filter,
        is_text=True,
    )


def _encode_device_cmd(ctx: PluginContext, text: str) -> bytes:
    """Encode a ``cmd=`` trigger for find/reverse, sent verbatim as a command.

    The trigger goes out exactly as if typed at the prompt: the configured line
    ending is appended when it isn't already present.  That is why ``cmd=`` takes
    a bare command (``cmd=AT+PKT.CUSTOM``) with no quoting and no explicit ``\\r``.
    """
    line_ending = cfg_value(ctx.cfg, "eol")
    if not text.endswith(line_ending):
        text += line_ending
    return text.encode(cfg_value(ctx.cfg, "encoding"))


def _send_and_capture(
    ctx: PluginContext,
    segments: list,
    timeout_ms: int = 1000,
) -> bytes | None:
    """Issue a send-spec on the port and read back one framed response.

    Shared helper for the cmd= modes of /proto.crc.find and
    /proto.crc.reverse.  ``segments`` is the parse_data_segments
    output -- a mix of ``bytes`` (data) and ``float`` (inline delay
    in seconds), same shape /proto.send consumes.  Returns the
    captured bytes as received, line ending included, or None when
    nothing arrives within ``timeout_ms``; the caller decides what is
    a terminator (``_strip_common_terminator``).
    """
    import time

    with ctx.serial.io():
        # Stale input first, as every request/response path does (registry
        # request-drains-first): a reply a typed command left in the queue
        # would otherwise lead the frame, and no CRC fits it.
        ctx.serial.drain()
        for segment in segments:
            if isinstance(segment, float):
                time.sleep(segment)
            else:
                ctx.serial.write(segment)
        captured = ctx.serial.read_raw(timeout_ms)
    return captured or None


def _strip_common_terminator(frames: list[bytes]) -> list[bytes]:
    """Strip the line ending every frame ends with, CRLF or LF, and only then.

    A text device (AT, NMEA, the demo's AT+PKT) ends each reply with a
    line ending that is not part of the CRC'd data.  One frame cannot
    tell that terminator from a CRC whose last byte is 0x0A, which a
    strip of every trailing LF ate one frame in 256 -- a failed
    ``/proto.crc.reverse`` about one run in twenty at ``count=13``.
    Every frame of a batch ending the same way by chance is vanishingly
    unlikely.  A frame that would be left empty keeps its bytes.
    """
    for ending in (b"\r\n", b"\n"):
        if all(frame.endswith(ending) for frame in frames):
            if any(len(frame) == len(ending) for frame in frames):
                return frames
            return [frame[: -len(ending)] for frame in frames]
    return frames


def _handler_crc_verify(ctx: PluginContext, args: str) -> CmdResult:
    """Verify that a packet's trailing CRC matches the named algorithm.

    Use when the algorithm is known and you just want a yes/no check on
    a captured frame.  Use ``/proto.crc.find`` when the algorithm is
    unknown.  Endianness defaults to big-endian (the convention crcglot
    ``encode`` and ``verify`` use); pass ``endian=le`` for low-byte-first
    trailers like Modbus.
    """
    # Hand-rolled: a variadic positional hex list after an optional
    # keyword -- the not-yet-migrated holdout (CLAUDE.md, Declarative
    # Command Parameters); migrate with its tests when the parser is
    # next changed.
    p = ctx.prefix
    parts = args.strip().split(None, 1)
    if len(parts) < 2:
        raise UsageError()
    name = parts[0].lower()
    rest = parts[1]

    # Optional endian= prefix; default big to match crcglot's verify().
    endianness: Literal["big", "little"] = "big"
    endian_tokens: tuple[tuple[str, Literal["big", "little"]], ...] = (
        ("endian=be", "big"),
        ("endian=le", "little"),
    )
    for token, value in endian_tokens:
        if rest.startswith(token + " "):
            endianness = value
            rest = rest[len(token) :].strip()
            break

    try:
        packet = parse_hex(rest)  # a packet is hex only
    except ValueError as e:
        return CmdResult.fail(msg=f"Parse error: {e}")
    if not packet:
        return CmdResult.fail(msg="No data")

    from crcglot import ALGORITHMS, verify

    algo = ALGORITHMS.get(name)
    if algo is None:
        ctx.io.output(f"Use '{p}proto.crc.list' to see available algorithms.")
        return CmdResult.fail(msg=f"Unknown algorithm: {name}{_did_you_mean(name)}")

    width_bytes = (algo.width + 7) // 8
    if len(packet) <= width_bytes:
        return CmdResult.fail(
            msg=f"Packet too short: {len(packet)} bytes <= {width_bytes}-byte {name} CRC field"
        )

    result = verify(packet, algo, endianness=endianness)
    hex_w = width_bytes * 2
    if result.valid:
        ctx.io.result_markup(
            f"  [green]OK[/]  {escape_markup(f'{name}  endian={endianness}')}  "
            f"crc=0x{result.actual:0{hex_w}X}  ({len(packet) - width_bytes:d} "
            f"data bytes)"
        )
        return CmdResult.ok(value="ok")
    ctx.io.result_markup(
        f"  [red]MISMATCH[/]  {escape_markup(f'{name}  endian={endianness}')}  "
        f"expected=0x{result.expected:0{hex_w}X}  "
        f"actual=0x{result.actual:0{hex_w}X}"
    )
    ctx.io.output(
        f"  Try other endian (endian={'le' if endianness == 'big' else 'be'}) "
        f"or {p}proto.crc.find to identify the actual algorithm."
    )
    return CmdResult.fail(msg="CRC mismatch")


def _handler_crc_reverse(ctx: PluginContext, args: str) -> CmdResult:
    """Recover the Rocksoft parameters of an unknown CRC algorithm.

    Wraps ``crcglot.reverse_packets`` with ``std_algo_only=False`` so
    algebraic recovery actually runs (the default catalog-only
    behavior is what /proto.crc.find does; reverse's whole point is
    handling the non-catalog case).

    Two invocation modes:

    * Explicit packets -- 2+ captured packets as hex bytes:
        /proto.crc.reverse [crc_bytes=N] [width=N] <p1-hex> <p2-hex> ...
    * Capture mode -- issue a trigger N times against a connected
      device and reverse on the responses:
        /proto.crc.reverse cmd=<trigger> count=<N> [crc_bytes=N] [width=N]

    On success, prints the recovered Rocksoft params AND returns them
    as a copy-pasteable ``width=N poly=0xP init=... refin=... refout=...
    xorout=... name=recovered`` kv string via ``CmdResult.ok(value=...)``
    so the ``$(rev) <- /proto.crc.reverse ...`` capture syntax pipes
    straight into ``/proto.crc.<lang> $(rev)`` codegen.
    """

    # Parse the args.  kv tokens (crc_bytes, width, count) are whitespace-
    # separated and can appear anywhere.  cmd= eats to end-of-line like
    # /proto.crc.find's cmd= -- it must therefore be the LAST token, but
    # any preceding kv tokens are parsed first so users can write either
    # ``cmd=...`` at the end OR ``count=N cmd=...`` etc.  Remaining
    # non-kv tokens are explicit packet hex.
    kv: dict[str, str] = {}
    rest_text = args.strip()
    cmd_payload: str | None = None
    cmd_idx = rest_text.find("cmd=")
    if cmd_idx != -1 and (cmd_idx == 0 or rest_text[cmd_idx - 1].isspace()):
        cmd_payload = rest_text[cmd_idx + len("cmd=") :].strip()
        rest_text = rest_text[:cmd_idx].strip()
    rest_tokens: list[str] = []
    for tok in rest_text.split():
        if "=" in tok:
            k, v = tok.split("=", 1)
            if k in ("crc_bytes", "width", "count"):
                kv[k] = v
                continue
        rest_tokens.append(tok)
    # In cmd= mode, count= might also have appeared INSIDE the cmd payload
    # because cmd= ate the rest of the line.  Pull it back out if so:
    # the trigger usually doesn't contain "count=" as legitimate data.
    if cmd_payload is not None and " count=" in (" " + cmd_payload):
        # Split off the trailing "count=N [crc_bytes=N] [width=N]" tail.
        words = cmd_payload.split()
        body_words: list[str] = []
        for word in words:
            if "=" in word and word.split("=", 1)[0] in (
                "count",
                "crc_bytes",
                "width",
            ):
                k, v = word.split("=", 1)
                kv[k] = v
            else:
                body_words.append(word)
        cmd_payload = " ".join(body_words)

    # Validate the kv ints.
    try:
        crc_bytes = int(kv["crc_bytes"]) if "crc_bytes" in kv else None
        width = int(kv["width"]) if "width" in kv else None
        count = int(kv["count"]) if "count" in kv else None
    except ValueError:
        return CmdResult.fail(msg="Invalid integer in crc_bytes / width / count")

    # Build the packet list -- one path per mode.
    packets: list[bytes] = []
    if cmd_payload is not None:
        if not cmd_payload:
            return CmdResult.fail(msg="Empty cmd= payload")
        if count is None or count < 2:
            return CmdResult.fail(
                msg=(
                    "cmd= mode requires count=N (>=2). "
                    f"Try: {ctx.prefix}proto.crc.reverse cmd=<trigger> "
                    "count=13 crc_bytes=<width-in-bytes>"
                )
            )
        if not ctx.serial.is_connected():
            return CmdResult.fail(msg=STATE_MESSAGES["serial_connected"])
        segments = [_encode_device_cmd(ctx, cmd_payload)]
        for _ in range(count):
            captured = _send_and_capture(ctx, segments)
            if captured is None:
                return CmdResult.fail(msg=f"No response on capture #{len(packets) + 1} of {count}")
            packets.append(captured)
        packets = _strip_common_terminator(packets)
    else:
        if len(rest_tokens) < 2:
            raise UsageError()
        # $(*NAME) per token.  This command stays hand-rolled (its cmd= value
        # may contain spaces and is followed by more keywords -- the documented
        # params boundary), but the dereference primitive is public precisely
        # so a holdout can opt in: resolve each frame token here, exactly as
        # the param binder would, so a captured frame containing whitespace
        # still counts as ONE packet.
        from termapy.plugins.params import resolve_deref
        from termapy.variables import deref_ref

        for token in rest_tokens:
            ok, resolved = resolve_deref(token, lambda ref: deref_ref(ctx, ref))
            if not ok:
                return CmdResult.fail(msg=resolved)
            try:
                packets.append(parse_hex(resolved))  # one hex-only packet per token
            except ValueError as e:
                return CmdResult.fail(msg=f"Parse error: {e}")
        if len(packets) < 2:
            return CmdResult.fail(msg="Need at least 2 packets to reverse")

    # Dispatch to crcglot.reverse_packets.  Explicit branches instead of
    # ``**kwargs`` so ty narrows the kwarg types correctly.
    from crcglot import reverse_packets

    try:
        result = reverse_packets(
            packets,
            crc_bytes=crc_bytes,
            width=width,
            std_algo_only=False,
        )
    except ValueError as e:
        return CmdResult.fail(msg=f"Reverse error: {e}")

    if result.status in ("none", "underdetermined") or not result.candidates:
        ctx.io.result(
            f"  No model recovered (status={result.status})",
            "red",
        )
        if result.note:
            ctx.io.output(f"  {result.note}")
        return CmdResult.fail(msg=f"Reverse {result.status}")

    # Canonical (first) candidate -- feeds the $(rev) pipeline value below.
    c = result.candidates[0]
    catalog_str = f"  catalog: {result.catalogue_name}" if result.catalogue_name else ""
    # Display EVERY candidate.  For an ``equivalent`` result these are the
    # (init, xorout) labelings that reproduce the captured codewords
    # identically (same poly/refin/refout); the note below explains the class.
    for cand in result.candidates:
        word = (cand.width + 3) // 4
        reflect_markup = escape_markup(f"refin={cand.refin}  refout={cand.refout}")
        ctx.io.result_markup(
            f"  [green]{escape_markup(result.status)}[/]  "
            f"width={cand.width:d}  poly=0x{cand.poly:0{word}X}  "
            f"init=0x{cand.init:0{word}X}  {reflect_markup}  "
            f"xorout=0x{cand.xorout:0{word}X}{escape_markup(catalog_str)}"
        )
    if result.note:
        ctx.io.output(f"  {result.note}")

    # Return a copy-pasteable kv string for the $(rev) <- ... pipeline.
    kv_value = (
        f"width={c.width} poly=0x{c.poly:X} init=0x{c.init:X} "
        f"refin={str(c.refin).lower()} refout={str(c.refout).lower()} "
        f"xorout=0x{c.xorout:X} name=recovered"
    )
    return CmdResult.ok(value=kv_value)


def _detect_ascii(
    text: str,
    endian_arg: Literal["big", "little", "both"],
    width_filter: int | None,
) -> DetectResult:
    """Identify the CRC in an ``asc=``-style ASCII payload.

    Termapy's asc= convention: the last ``2N`` chars are a hex-encoded
    N-byte CRC, the rest is data.  crcglot.detect's text mode wants an
    explicit ``data <sep> hex`` separator, which the convention skips,
    so this helper slices the trailing hex off for each plausible
    width, encodes the head as UTF-8, and shuttles the binary
    equivalent through ``detect``.  Pure data prep; detection itself
    still goes upstream.
    """
    widths_bytes = (width_filter // 8,) if width_filter else (1, 2, 4, 8)
    seen: set[str] = set()
    candidates: list = []
    for width_bytes in widths_bytes:
        hex_len = width_bytes * 2
        if len(text) <= hex_len:
            continue
        try:
            crc_int = int(text[-hex_len:], 16)
        except ValueError:
            continue
        packet = text[:-hex_len].encode("utf-8") + crc_int.to_bytes(width_bytes, "big")
        result = detect(packet, mode="binary", match="all", endian=endian_arg)
        for candidate in result.candidates:
            if candidate.algorithm not in seen:
                seen.add(candidate.algorithm)
                candidates.append(candidate)
    return DetectResult(matched=bool(candidates), candidates=tuple(candidates))


def _width_matches(
    candidates: tuple[DetectMatch, ...],
    width_filter: int | None,
) -> tuple[DetectMatch, ...]:
    """The detect candidates of the filtered width, or all of them when no width is given."""
    if width_filter is None:
        return candidates
    return tuple(candidate for candidate in candidates if candidate.info.width == width_filter)


def _sole_algorithm(result: dict[str, Any]) -> str:
    """``/proto.crc.detect``'s value: the algorithm when exactly one fits, else ``""``.

    The same rule as ``/proto.crc.find``'s value, read from crcglot's detect
    wire dict (``candidates[].algorithm``), which is the command's data.
    """
    candidates = result.get("candidates") or []
    return str(candidates[0]["algorithm"]) if len(candidates) == 1 else ""


def _render_detect_result(
    ctx: PluginContext,
    result: DetectResult,
    packet_len: int,
    width_filter: int | None,
    is_text: bool,
) -> CmdResult:
    """Render a ``crcglot.detect`` result to the terminal.

    ``width_filter`` (None or 8/16/32/64) post-filters the candidate
    list -- crcglot's ``algorithms`` glob would work, but a tiny
    explicit filter sidesteps fnmatch corner cases.  ``is_text`` is
    True for ``asc=`` input (the trailing field is hex-encoded, so the
    "data" size is ``packet_len - 2 * width_bytes`` characters); False
    for binary input (``packet_len - width_bytes`` bytes).
    """
    candidates = _width_matches(result.candidates, width_filter)

    # Output-level model for /proto.crc.find:
    #   result()  -- the *answer*: the match line(s), or "No matches found."
    #   output()  -- supporting context (the explanation for the 0-case).
    #   status()  -- educational hints (codegen tip, multi-match advice),
    #                shown only under --verbose.
    # The old "1 match:" / "N matches:" header was noise; the count is
    # apparent from how many match lines follow.

    if not candidates:
        # crcglot 0.23 exposes ``DetectResult.trailer_hint`` -- a
        # TrailerResult that fires when no CRC matched but the trailing
        # bytes look like a non-CRC trailer (Adler-32, Fletcher, the
        # Internet checksum, MD5/SHA/BLAKE2 full or truncated).  Surface
        # it as an answer rather than the generic "no match" so the user
        # has a concrete next step.  Identification only -- crcglot does
        # not generate code for these.  ``trailer_hint`` is None when
        # the asc= helper synthesizes a DetectResult directly.
        trailer_hint = getattr(result, "trailer_hint", None)
        if trailer_hint is not None and trailer_hint.matched:
            top = trailer_hint.candidates[0]
            trunc = f"{top.truncated_to}-byte prefix of " if top.truncated_to else ""
            ctx.io.result_markup(
                f"  [yellow]No CRC match. Looks like {escape_markup(trunc + top.info.label)}[/]"
                f"  ({escape_markup(f'{top.info.kind}, width={top.info.width}')})"
            )
            ctx.io.output(f"  {top.info.description}")
            if len(trailer_hint.candidates) > 1:
                others = ", ".join(m.info.label for m in trailer_hint.candidates[1:])
                ctx.io.output(f"  Also consistent: {others}")
            ctx.io.status("  Note: crcglot does not generate code for non-CRC trailers.")
            return CmdResult.ok(value="")

        ctx.io.result("  No matches found.", "red")
        ctx.io.output("  Packet may use a non-standard algorithm, a CRC field that")
        ctx.io.output("  isn't trailing, or be too short to identify.")
        return CmdResult.ok(value="")

    p = ctx.prefix
    for m in candidates:
        width_bits = m.info.width
        width_bytes = (width_bits + 7) // 8
        endian_str = f"  endian={m.endianness}" if m.endianness is not None else ""
        data_len = packet_len - (width_bytes * 2 if is_text else width_bytes)
        unit = "chars" if is_text else "bytes"
        # crcglot 0.23+ tags the match's ``padding`` with the surface
        # formatting that wrapped the bytes -- ``FormatMatch`` for a
        # named form (e.g. a crclink JSON frame), ``TextFormat`` /
        # ``HexFormat`` for surface text/hex packets, ``None`` for a
        # plain binary packet.  Surface a ``form=`` tag when one of the
        # named forms matched so the user sees the wrapper without
        # parsing FormatMatch themselves.
        padding = getattr(m, "padding", None)
        form_str = (
            f"  form={padding.info.name}"
            if padding is not None and hasattr(padding, "info") and hasattr(padding.info, "name")
            else ""
        )
        fields = f"width={width_bits}  field=last{width_bytes}{endian_str}{form_str}  data={data_len} {unit}"
        ctx.io.result_markup(f"  [cyan]{escape_markup(m.algorithm)}[/]  {escape_markup(fields)}")
        if form_str and padding is not None:
            ctx.io.output(f"  Wrapper: {padding.info.label}; message={padding.message!r}")
    if len(candidates) == 1:
        name = candidates[0].algorithm
        ctx.io.status("")
        ctx.io.status(f"  Generate source: {p}proto.crc.c {name}  (or .python / .rust)")
    else:
        ctx.io.status("")
        ctx.io.status("  Multiple matches usually means the packet is too short to")
        ctx.io.status("  disambiguate.  Capture a second packet with a different CRC")
        ctx.io.status("  and intersect the match sets to narrow down.")
    return CmdResult.ok(value=candidates[0].algorithm if len(candidates) == 1 else "")


# ── Dynamic long_help ─────────────────────────────────────────────────────────

_PROTO_PROSE = """\
Send examples:
  {prefix}proto.send 01 02 03         - send three hex bytes
  {prefix}proto.send "AT\\r"           - send text with carriage return
  {prefix}proto.send 0x01 "hello" 0D  - mix hex and text
  {prefix}proto.send 00 ~25ms "AT\\r"  - wake byte, 25ms pause, then command
  {prefix}proto.send ~500us 01 02     - 500us delay before data

Inline delays use ~duration syntax (us, ms, s). Delays under
1ms use spin-wait for precision. Delays >= 1ms use OS sleep.

Send with CRC (algorithm name with optional _le/_be/_ascii suffixes):
  {prefix}proto.send crc16-modbus 01 03 00 00 00 0A            - append LE CRC (default)
  {prefix}proto.send crc16-modbus_be 01 03 00 00 00 0A         - append BE CRC
  {prefix}proto.send crc16-modbus_ascii "READ 0000"             - append CRC as hex text
  {prefix}proto.send crc16-modbus_be_ascii 01 03 00 00 00 0A   - BE CRC as hex text

CRC tools:
  {prefix}proto.crc.list              - list all 100+ algorithms
  {prefix}proto.crc.list *modbus*     - filter by glob pattern
  {prefix}proto.crc.info crc16-modbus - show parameters for Modbus CRC
  {prefix}proto.crc.calc crc16-modbus 01 03 00 00 00 01  - compute CRC

Script files (.pro) support TOML format with [[test]] sections
or flat format with send:{prefix}expect: directives. Scripts are found
in the proto/ subfolder of your config directory."""


def _proto_folder_line(ctx: PluginContext) -> str:
    """Green one-liner showing the count of .pro scripts."""
    return folder_line(ctx, "proto", noun="script")


def _proto_run_long_help(ctx: PluginContext) -> str:
    """``/proto.run``: the script count, then what a name does (SYNOPSIS states the bare form)."""
    return compose(
        _proto_folder_line(ctx),
        "Runs the named script from proto/; the .pro is optional.  In the "
        "Proto picker, Run runs the highlighted script.  Without a picker "
        "(CLI, MCP), a bare call is a usage error.",
    )


def _proto_debug_long_help(ctx: PluginContext) -> str:
    """``/proto.debug``: the script count, then what a name does (SYNOPSIS states the bare form)."""
    return compose(
        _proto_folder_line(ctx),
        "Opens the debug screen on the named TOML script from proto/; the "
        ".pro is optional.  In the Proto picker, Debug opens this screen on "
        "the highlighted script.",
    )


def _proto_long_help(ctx: PluginContext) -> str:
    # The catalog size belongs to crcglot; the help text says "100+"
    # rather than an exact count so it never drifts from the upstream
    # catalog.  The exact, filter-aware tally lives in /proto.crc.list.
    return compose(_proto_folder_line(ctx), _PROTO_PROSE)


def _handler(ctx: PluginContext, args: str) -> CmdResult:
    """/proto with arguments that name no subcommand.

    A bare call never arrives: the dispatcher opens the Proto picker in
    the TUI (``picker="proto"``) and runs its list, ``/proto.list``,
    elsewhere (``PICKERS``).  With args, /proto is a namespace -- the
    dispatcher routes to a subcommand, so this runs only when none
    matched.
    """
    prefix = ctx.prefix
    return CmdResult.fail(msg=f"Usage: {prefix}proto.<sub>  (try {prefix}proto.help)")


def _handler_help(ctx: PluginContext, args: str) -> CmdResult:
    """Same as /help proto: the page, ending with the scripts ``/proto.list`` shows."""
    return ctx.internal.dispatch("help proto")


def _crc_lang_long_help(code: str, info: LanguageInfo) -> str:
    """``/proto.crc.<lang>``'s help text, from crcglot's facts about the language.

    Built when the page is read, not when the plugin loads: its doc-comment
    styles come from ``crcglot.comments``, whose import every start paid for
    while each language's text was built at load (18-26 ms; review
    2026-11-26, E20).
    """
    variants = info.variants
    has_table = "table" in variants
    has_slice8 = "slice8" in variants
    ext_desc = " + ".join(f"STEM{e}" for e in info.extensions)

    from crcglot.comments.registry import styles_for_language

    styles = tuple(styles_for_language(code))
    styles_line = (
        f"Doc-comment styles: {', '.join(styles)} (default: plain). Pass via style=NAME.\n"
        if len(styles) > 1
        else ""
    )

    # Advertised, like the styles, only when the language offers a choice.
    naming_options = tuple(sorted(info.naming))
    naming_line = (
        f"Naming conventions: {', '.join(naming_options)} "
        f"(default: {info.default_naming}). Pass via naming=NAME.\n"
        if len(naming_options) > 1
        else ""
    )

    example_lines = [
        f"  {{prefix}}proto.crc.{code} crc16-modbus",
        f"  {{prefix}}proto.crc.{code} crc32 --small",
    ]
    if has_table:
        example_lines.append(f"  {{prefix}}proto.crc.{code} crc32 --table")
    if has_slice8:
        example_lines.append(f"  {{prefix}}proto.crc.{code} crc32 --slice8")
    example_lines.append(f"  {{prefix}}proto.crc.{code} crc16-modbus file=my_crc")
    # Doc-style + bundling examples only when the language supports
    # multiple styles (avoids noise on verilog/vhdl which are plain-only).
    if len(styles) > 1:
        non_plain = next((style for style in styles if style != "plain"), None)
        if non_plain is not None:
            example_lines.append(f"  {{prefix}}proto.crc.{code} crc32 style={non_plain}")
    if len(naming_options) > 1:
        non_default = next(
            (n for n in naming_options if n != info.default_naming),
            None,
        )
        if non_default is not None:
            example_lines.append(f"  {{prefix}}proto.crc.{code} crc32 naming={non_default}")
    example_lines.append(f"  {{prefix}}proto.crc.{code} crc16-modbus crc32 crc8 file=my_crcs")

    long_help = (
        f"Prints a self-contained {info.display_name} implementation for the\n"
        f"named CRC. Use {{prefix}}proto.crc.list to see every available\n"
        f"algorithm name, or {{prefix}}proto.crc.info <name> for its parameters.\n"
        f"\n"
        f"With ``file=STEM``, writes {ext_desc} to the config's firmware/\n"
        f"folder instead of the screen. A folder in STEM is under the\n"
        f"config's folder.\n"
        f"\n"
        f"Pass two or more algorithm names to bundle them into a single\n"
        f"output (each algorithm keeps its own symbol; ``symbol=`` is not\n"
        f"allowed in bundle mode).\n"
        f"\n" + styles_line + naming_line + "Example:\n" + "\n".join(example_lines)
    )
    return long_help


def _build_one_crc_lang_command(code: str, info: LanguageInfo) -> Command:
    """Build one ``/proto.crc.<lang>`` Command from a crcglot LanguageInfo.

    Flags are derived from the language's ``variants`` set:
      * ``--table`` registered when table-driven output is available.
      * ``--slice8`` registered when *either* slice-by-8 is native OR a
        table variant exists to fall back to (so the flag is accepted
        and _crc_codegen's data-driven fallback handles the rest).
      * Bitwise-only languages (verilog, vhdl) get no variant flags.

    Help text, file extension, and display name all come from the
    LanguageInfo -- no per-language hardcoding here, so a new crcglot
    language surfaces as a working REPL command on the next bump.
    """
    variants = info.variants
    has_table = "table" in variants
    has_slice8 = "slice8" in variants
    exts = info.extensions
    ext_desc = " + ".join(f"STEM{e}" for e in exts)

    flags: dict[str, str] = {}
    # --fast / --small are crcglot 0.23's user-facing vocabulary:
    # always available because they map straight onto the auto / bitwise
    # variants every language supports, regardless of whether table or
    # slice8 are emitted.  --fast is the explicit form of the default.
    flags["--fast"] = (
        "Emit the fastest variant this language+width supports (default; same as no flag)."
    )
    flags["--small"] = "Emit the smallest implementation (bit-by-bit)."
    if has_table:
        flags["--table"] = "Pin to 256-entry lookup table (4-8x faster than bitwise)."
    if has_slice8:
        flags["--slice8"] = (
            "Pin to slice-by-8 (8 tables, 5-10x faster than --table for "
            "CRC-32/64 on large buffers). Width 32 or 64 only."
        )
    elif has_table:
        # Table exists but no native slice-by-8: accept --slice8 and
        # fall back to --table (the fallback note is emitted at dispatch).
        flags["--slice8"] = (
            f"Accepted but falls back to --table (no native slice-by-8 for {info.display_name})."
        )

    def _long_help(ctx: PluginContext) -> str:
        """The page's description, built when it is read (``_crc_lang_long_help``)."""
        return _crc_lang_long_help(code, info)

    def _handler(ctx: PluginContext, args: str) -> CmdResult:
        return _crc_codegen(ctx, args, code)

    # The /help.dev text of each command built here (registry handler-docstring).
    _handler.__doc__ = (
        f"Generate CRC code for {code} with crcglot: STEM names the output "
        f"files ({ext_desc}); the flags choose the variant."
    )

    return Command(
        args=("<name> {name ...} {file=stem} {symbol=name} {style=name} {naming=name}"),
        flags=flags,
        help=f"Generate {info.display_name} source code for a CRC algorithm.",
        long_help=_long_help,
        # _code=code freezes the loop variable into the closure so each
        # handler dispatches to its own language (Python late-binding gotcha).
        handler=_handler,
    )


def _build_crc_lang_commands() -> dict[str, Command]:
    """Build all ``/proto.crc.<lang>`` commands from ``crcglot.LANGUAGES``.

    One command per language crcglot exposes (c, csharp, go, python,
    rust, typescript, verilog, vhdl in crcglot 0.8.0).  Adding a target
    in a future crcglot release surfaces it here automatically on the
    next dependency bump -- no termapy code change.
    """
    from crcglot import LANGUAGES

    return {
        code: _build_one_crc_lang_command(code, info) for code, info in sorted(LANGUAGES.items())
    }


# ── COMMAND (must be at end of file) ──────────────────────────────────────────
_FOLDER_SUBS = build_folder_subcommands("proto")
# Override .list with the title-aware version, as /run.list adds the
# docstring's title; the other folder subs keep the generic behavior.
_FOLDER_SUBS["list"] = Command(
    help="List .pro scripts, newest first, with size, age, and the name each declares.",
    params=[LIST_PATTERN],
    handler=_handler_list,
    shows=True,
    needs=CapabilitySet.CONFIG_LOADED,
    state=True,
)
COMMAND = Command(
    group="protocol",
    name="proto",
    help="Binary protocol tools: send, run, debug, hex, crc, info.",
    intro=(
        "Talk to a device that speaks bytes rather than lines: send raw bytes, run "
        "protocol test scripts, debug a test step by step, and work out CRCs."
    ),
    long_help=_proto_long_help,
    handler=_handler,
    picker="proto",
    sub_commands={
        "help": Command(
            help="Show {prefix}proto help.",
            handler=_handler_help,
            shows=True,
        ),
        "send": Command(
            args=('{algo{_le|_be}{_ascii}} <hex|"text"|~delay>... {--dry-run} {--ascii}'),
            help="Send raw bytes (with optional CRC), show response.",
            handler=_handler_send,
            uses_port=True,  # --dry-run needs no port
            flags={
                "--dry-run": (
                    "Print the bytes that would be sent without writing "
                    "to the port (works without a connected device)."
                ),
                "--ascii": (
                    "Render TX/RX as a quoted escape-string (e.g. "
                    '"AT\\r\\n") instead of the default hex + ASCII '
                    "sidebar.  Use when you're sending text."
                ),
            },
        ),
        "run": Command(
            args="<file.pro>",
            help="Run a protocol test script.",
            long_help=_proto_run_long_help,
            handler=_handler_run,
            cfg={
                "eol": "appended to setup and teardown commands",
                "encoding": "encodes setup commands",
                "serial.port": "recorded in the results",
                "serial.baud_rate": "recorded in the results",
            },
            needs=CapabilitySet.SERIAL_CONNECTED,
            files="proto",
            picker="proto",
        ),
        "debug": Command(
            args="<file.pro>",
            help="Interactive protocol debug screen.",
            long_help=_proto_debug_long_help,
            handler=_handler_debug,
            needs=CapabilitySet(tui_mode=True, serial_connected=True),
            files="proto",
            picker="proto",
        ),
        "hex": Command(
            args="{on|off|toggle}",
            help="Toggle hex display of incoming bytes (same flag as {prefix}term.hex).",
            handler=_handler_hex,
        ),
        "crc": Command(
            help="Browse and compute CRC algorithms.",
            intro=(
                "Compute, verify, identify and reverse-engineer CRCs, and generate code for "
                "them in several languages, using crcglot and its more than 100 named "
                "algorithms."
            ),
            long_help=(
                "The algorithm definitions and their check values, the test cases,\n"
                "come from the reveng CRC catalogue, maintained by Greg Cook since\n"
                "1999:\n"
                "  https://reveng.sourceforge.io/crc-catalogue/all.htm\n"
                "\n"
                "The code that computes CRCs and generates source is crcglot, a\n"
                "separate Python package written independently of reveng:\n"
                "  https://github.com/hucker/crcglot\n"
                "\n"
                "Every algorithm is verified against its catalog check\n"
                "value (the CRC of the ASCII string '123456789') on every\n"
                "test run.  See {prefix}credits for full attribution."
            ),
            sub_commands={
                "list": Command(
                    args="{pattern}",
                    help="List algorithms; a pattern filters (modbus, crc16*).",
                    handler=_handler_crc_list,
                    shows=True,
                ),
                "info": Command(
                    args="<name>",
                    help="Print algorithm parameters and description.",
                    long_help=(
                        "Shows the polynomial, init, reflection, xor-out, and check\n"
                        "value for one CRC algorithm. Use {prefix}proto.crc.list to see\n"
                        "every available name.\n"
                        "\n"
                        "Engine is what computes CRCs here: c, crcglot's compiled\n"
                        "extension, or python, its pure-Python fallback where no\n"
                        "compiled build exists for this machine. Both give the same\n"
                        "answers; python is far slower."
                    ),
                    handler=_handler_crc_info,
                    shows=True,
                ),
                "find": Command(
                    args=(
                        "{width=8|16|32|64} {endian=be|le} {form=NAME} "
                        "bin=<hex>|asc=<text>|cmd=<trigger>"
                    ),
                    help="Identify the CRC algorithm used in a captured packet.",
                    long_help=(
                        "Identifies which catalog algorithm produced the\n"
                        "trailing CRC bytes of a packet, via crcglot.detect.\n"
                        "Feed in a real captured frame (sniffer, scope, etc.):\n"
                        "constructing a valid query already requires knowing\n"
                        "the CRC algorithm, so the capture-from-the-wire path\n"
                        "is the universally applicable workflow.\n"
                        "\n"
                        "bin=<hex>     - hex bytes, last 1/2/4 bytes = CRC field\n"
                        "asc=<text>    - ASCII, last 2/4/8 chars = hex-encoded CRC\n"
                        "cmd=<trigger> - send a trigger to the device, capture the\n"
                        "                response, detect on it.  Useful with\n"
                        "                devices that respond to a plain trigger\n"
                        "                (the demo's AT+PKT, NMEA talkers, debug\n"
                        "                consoles); NOT useful for strict CRC-\n"
                        "                validating slaves where the trigger\n"
                        "                itself needs a valid CRC.\n"
                        "\n"
                        "Optional filters:\n"
                        "  width=8|16|32|64  restrict CRC width\n"
                        "  endian=be|le      restrict byte order\n"
                        "  form=NAME         the packet is wrapped in a named\n"
                        "                    form (e.g. form=crclink for a\n"
                        "                    crclink JSON frame); bin= only.\n"
                        "\n"
                        "Examples:\n"
                        "  {prefix}proto.crc.find bin=01 03 00 00 00 0A C5 CD\n"
                        "  {prefix}proto.crc.find asc=123456789 width=16\n"
                        "  {prefix}proto.crc.find form=crclink bin=7B 22 74 22 3A 31 32 33 34 ...\n"
                        "  {prefix}proto.crc.find cmd=AT+PKT\n"
                    ),
                    handler=_handler_crc_find,
                    uses_port=True,  # cmd= sends; bin= does not
                    cfg={
                        "eol": "appended to the cmd= trigger",
                        "encoding": "encodes the cmd= trigger",
                    },
                ),
                # Generated entirely from crcglot.VERBS['detect'] -- params, help,
                # and execution (via crcglot.call_verb) all come from crcglot's
                # manifest, so there is nothing to keep in sync by hand.  See
                # _crc_verbs.build_crc_verb_command.
                "detect": build_crc_verb_command("detect", pick_value=_sole_algorithm),
                "calc": Command(
                    args="<name> {data}",
                    help="Compute CRC over hex bytes, quoted text, or a file.",
                    long_help=(
                        "Computes a CRC over the supplied data, read exactly as\n"
                        "{prefix}proto.send reads it: hex bytes in any spelling (01 03,\n"
                        "0x01 0x03, 0103), text in quotes, or both mixed.  A file path\n"
                        "reads the file's bytes; no data checks the catalog string.\n"
                        "Use {prefix}proto.crc.list to see every algorithm name.\n"
                        "\n"
                        "Examples:\n"
                        "  {prefix}proto.crc.calc crc16-modbus 01 03 00 00 00 01\n"
                        '  {prefix}proto.crc.calc crc32 "123456789"'
                    ),
                    handler=_handler_crc_calc,
                ),
                "verify": Command(
                    args="<name> {endian=be|le} <hex>...",
                    help="Verify a packet's trailing CRC against a known algorithm.",
                    long_help=(
                        "Peels the trailing CRC field off a captured packet,\n"
                        "recomputes the CRC over the message, and reports OK or\n"
                        "MISMATCH.  Use when the algorithm is known and you just\n"
                        "want a yes/no check; use {prefix}proto.crc.find when the\n"
                        "algorithm is unknown.  Endianness defaults to big-endian;\n"
                        "pass endian=le for low-byte-first trailers like Modbus.\n"
                        "\n"
                        "Examples:\n"
                        "  {prefix}proto.crc.verify crc32 31 32 33 34 35 36 37 38 39 CB F4 39 26\n"
                        "  {prefix}proto.crc.verify crc16-modbus endian=le 01 03 00 00 00 0A C5 CD"
                    ),
                    handler=_handler_crc_verify,
                ),
                "reverse": Command(
                    # Two modes, explicit packets XOR cmd= capture: both
                    # groups are optional in the grammar and the long help
                    # states the either/or.
                    args=("{crc_bytes=N} {width=N} {cmd=<trigger> count=<N>} {packet-hex}..."),
                    help="Recover the Rocksoft parameters of an unknown CRC.",
                    long_help=(
                        "Algebraic recovery via crcglot.reverse_packets.  Two\n"
                        "modes:\n"
                        "\n"
                        "  Explicit packets -- 2+ captured packets as hex bytes,\n"
                        "  pasted from a sniffer or scope log.  Needs at least\n"
                        "  two frames of the same length plus one of a different\n"
                        "  length so crcglot can pin the polynomial AND separate\n"
                        "  init from xorout.\n"
                        "\n"
                        "  Capture mode -- send a trigger N times against a\n"
                        "  connected device and reverse on the responses.  The\n"
                        "  demo's AT+PKT.CUSTOM is designed for this: it cycles\n"
                        "  through 13 fixed packets, so count=13 recovers the\n"
                        "  secret polynomial every time.\n"
                        "\n"
                        "On success, returns the recovered params as a kv string\n"
                        "via CmdResult.value, so it pipes straight into codegen:\n"
                        "\n"
                        "  $(rev) <- {prefix}proto.crc.reverse cmd=AT+PKT.CUSTOM count=13 crc_bytes=2\n"
                        "  {prefix}proto.crc.c $(rev)\n"
                        "\n"
                        "Example (explicit):\n"
                        "  {prefix}proto.crc.reverse crc_bytes=2 010203AA55 040506BB66 0708CCAA\n"
                        "\n"
                        "A frame held in a variable is passed with $(*NAME), which\n"
                        "binds it as exactly ONE packet whatever it contains -- use\n"
                        "it when a captured frame has spaces or line breaks:\n"
                        "  {prefix}proto.crc.reverse crc_bytes=2 $(*p1) $(*p2) $(*p3)\n"
                        "\n"
                        "Keywords may appear in any order, including after cmd=\n"
                        "(count= and crc_bytes= are recovered from the trigger\n"
                        "text), which is why this command parses its own args."
                    ),
                    handler=_handler_crc_reverse,
                    uses_port=True,  # cmd= sends; bin= does not
                    cfg={
                        "eol": "appended to the cmd= trigger",
                        "encoding": "encodes the cmd= trigger",
                    },
                ),
                # /proto.crc.<lang> commands are built dynamically from
                # crcglot.LANGUAGES so every language crcglot ships gets a
                # REPL command automatically -- no hardcoded per-language
                # blocks to keep in sync.  See _build_crc_lang_commands.
                **_build_crc_lang_commands(),
            },
        ),
        "info": Command(
            help="Print current protocol state.",
            handler=_handler_info,
            shows=True,
            state=True,
        ),
        "edit": edit_command("proto"),
        # The viz/ folder's family: a visualizer is the debug screen's, so it
        # hangs here (FolderSpec("viz").family, registry folder-family-from-table).
        "viz": Command(
            help="Packet visualizers in viz/: list, explore, show, dump, edit, rename, delete.",
            intro=(
                "A visualizer is a Python file that decodes a packet's bytes into named "
                "columns on the protocol debug screen. Hex, Text and Modbus ship with "
                "termapy; this config's viz/ folder adds your own."
            ),
            bare_sub="list",
            sub_commands={
                "edit": edit_command("viz"),
                **build_folder_subcommands("viz"),
            },
        ),
        **_FOLDER_SUBS,
    },
)
