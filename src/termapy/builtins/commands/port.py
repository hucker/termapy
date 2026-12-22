"""Built-in plugin: serial port control - list, connect, configure, signals."""

from __future__ import annotations

import re
import textwrap
import time
from typing import TYPE_CHECKING

from termapy import port_control
from termapy.defaults import (
    STANDARD_BAUD_RATES,
    VALID_BYTE_SIZES,
    VALID_FLOW_CONTROLS,
    VALID_PARITIES,
    VALID_STOP_BITS,
    cfg_value,
)
from termapy.folders import RUN, run_script_commands
from termapy.help_dynamic import compose, port_status
from termapy.plugins import (
    CapabilitySet,
    CmdResult,
    Column,
    Command,
    PieceLine,
    TextLine,
    UsageError,
    state_message,
)
from termapy.plugins.params import ParamSpec
from termapy.plugins.waiting import keeps_timing, stopped, wait
from termapy.port_format import PORT_TABLE_COLUMNS, find_chips
from termapy.scripting import SETTING_CYCLE, format_duration, parse_duration
from termapy.usb import SPEED_NAMES

if TYPE_CHECKING:
    from collections.abc import Callable

    from termapy.plugins import PluginContext


# The standard rates as /help port.baud_rate lists them, from the one table.
def _choices_args(values: tuple[object, ...]) -> str:
    """An enum setting's synopsis, its values then ``cycle``: ``{N|E|O|M|S|cycle}``."""
    return "{" + "|".join([*(str(value) for value in values), SETTING_CYCLE]) + "}"


_STANDARD_RATES_HELP = textwrap.fill(
    ", ".join(str(rate) for rate in STANDARD_BAUD_RATES),
    width=62,
    initial_indent="  ",
    subsequent_indent="  ",
)


def _apply(ctx: PluginContext, result: port_control.Result) -> None:
    """Output messages and apply side effects from a port_control function.

    Every line is text on the ``(text, color)`` ``ctx.io.output`` path,
    whatever brackets it holds; the label/value pages are record answers
    instead (``_page``).
    """
    msgs, effects = result
    for text, color in msgs:
        if color:
            ctx.io.output(text, color)
        else:
            ctx.io.output(text)
    if effects:
        ctx.serial.apply_port_effects(effects)


def _answer(ctx: PluginContext, result: port_control.Result, value: object) -> CmdResult:
    """A setter's answer: its refusal as the failure, else its lines and ``value``.

    A refusal (``port_control.problem``) applies nothing and prints nothing
    here; dispatch prints the failure once.
    """
    refusal = port_control.problem(result)
    if refusal is not None:
        return CmdResult.fail(msg=refusal)
    _apply(ctx, result)
    return CmdResult.ok(value=value)


def _page(ctx: PluginContext, report: port_control.Report) -> CmdResult:
    """A port page as a record answer, or its problem as the failure it is.

    ``data`` is the record and ``value`` the port name (registry
    ``record-one-format``): the page itself rides once, as data or as the
    rows dispatch prints.
    """
    if report.problem is not None:
        # Dispatch prints it once and `error` keeps it for scripts and
        # agents (registry failure-is-failure); a page that printed its
        # problem and answered success told --json and MCP the port existed.
        return CmdResult.fail(msg=report.problem[0])
    return CmdResult.record(report.data, report.items, value=report.value)


# ── Handlers ─────────────────────────────────────────────────────────────────
# A handler's docstring is its developer help: /help.dev <command> prints it
# and developer /search indexes it, so keep it true (registry handler-docstring).


def _handler_help(ctx: PluginContext, args: str) -> CmdResult:
    """Same as /help port."""
    return ctx.internal.dispatch("help port")


def _handler_list(ctx: PluginContext, args: str) -> CmdResult:
    """List the serial ports: a table fitted to the frontend's width, the records as data, their count the value.

    A list answer (registry ``list-one-format``) over
    ``port_control.list_port_records``, the same records ``--ports --json``
    prints; the columns are ``port_format.PORT_TABLE_COLUMNS``, whose drop
    ranks let a narrow screen lose SPEED and CHIP before the port names.
    Under ``TERMAPY_ALLOWED_PORTS`` the title says the list is limited.
    """
    records = port_control.list_port_records(str(ctx.arg("pattern") or ""))
    return CmdResult.table(port_control.ports_title(), "port", PORT_TABLE_COLUMNS, records)


def _handler_usb(ctx: PluginContext, args: str) -> CmdResult:
    """The USB device tree as a page, its nested records as data and its serial-port count as the value.

    Where the OS has no reader the gate refuses it first (``usb_tree``).
    """
    from termapy.usb_tree import count_ports, gather_usb_tree, render_tree_pieces, to_json_records

    roots = gather_usb_tree()
    # The tree is the data (the shape ``--usb --json`` prints), its drawing
    # the page dispatch prints for a person (registry record-one-format).
    return CmdResult.record(
        to_json_records(roots),
        [PieceLine(tuple(line)) for line in render_tree_pieces(roots)],
        value=count_ports(roots),
    )


class _Opener:
    """One try at opening the port per call, keeping why the last try failed."""

    def __init__(self, ctx: PluginContext, port: str | None) -> None:
        self._ctx = ctx
        self._port = port
        self.error = ""

    def __call__(self) -> bool:
        """Try once: True when the port is open (or already was)."""
        try:
            self._ctx.serial.connect(self._port)
        except OSError as e:
            self.error = str(e)
            return False
        return True


# How often a timed connect tries the port again.
_RETRY_S = 0.1
# /port.connect's own options, taken off the line before the rest is read
# as the port's settings: msg= runs to the end of the line, so it is last.
_MSG_RE = re.compile(r"(?:^|\s)msg=(.*)$")
_TIMEOUT_RE = re.compile(r"(?:^|\s)timeout=(\S*)")


def _settings_words(args: str, port: str) -> str:
    """``/port.connect``'s words without the port: the settings a scratch config keeps."""
    words = args.split()
    for index, word in enumerate(words):
        if word == port or (word[:5].lower() == "port=" and word[5:] == port):
            del words[index]
            break
    return " ".join(words)


def _wait_options(args: str) -> tuple[str, float, str]:
    """``timeout=`` and ``msg=`` taken off ``/port.connect``'s line.

    Returns:
        The rest of the line, the timeout in seconds (0 for one try) and
        the message (empty for the default one).

    Raises:
        ValueError: The timeout is not a duration.
    """
    msg = ""
    match = _MSG_RE.search(args)
    if match:
        msg = match.group(1).strip()
        args = args[: match.start()]
    timeout = 0.0
    match = _TIMEOUT_RE.search(args)
    if match:
        try:
            timeout = parse_duration(match.group(1))
        except ValueError:
            raise ValueError(f"Invalid timeout: {match.group(1)}") from None
        args = args[: match.start()] + args[match.end() :]
    return args, timeout, msg


def _handler_connect(ctx: PluginContext, args: str) -> CmdResult:
    """Open the named port (or the config's), applying any baud, frame, line-ending and echo settings first; TERMAPY_ALLOWED_PORTS decides which ports may open.

    With ``timeout=`` a port that does not open is tried again until it
    does or the time runs out: one plugged in, enumerating, or let go by
    another program.  The wait shows progress and Escape, Ctrl+C or a
    script's Stop ends it.
    """
    try:
        args, timeout, msg = _wait_options(args)
    except ValueError as e:
        return CmdResult.fail(msg=str(e))
    port, baud, mode, line_ending, echo, custom, err = port_control.parse_open_args(args)
    if err:
        return CmdResult.fail(msg=err)
    # With no config loaded a named port is a scratch session (decision
    # 2026-12-09): its own config, made or updated with these settings and
    # loaded; the opener below opens the port, as the config spells it.
    # Making a config writes termapy's settings, so it needs edit_files;
    # without it, or for a name no port answers to, the port opens with no
    # config, as before.
    if port and not ctx.config_path and ctx.capabilities.edit_files:
        loaded = ctx.internal.open_scratch_config(port, _settings_words(args, port))
        if loaded is not None:
            if not loaded.success:
                return loaded
            port = cfg_value(ctx.cfg, "serial.port")
    # Which ports may open, network ports under MCP included, is decided where
    # every route opens one, config.open_serial (registry port-policy-at-opener);
    # a refusal comes back as the connect's failure.
    # Apply all optional settings to config before connecting so the
    # port opens with the requested settings.  Each branch is a no-op
    # when the user didn't supply that field.  custom=true asked for a rate
    # off the standard list, so the session's config says so too.
    if custom:
        ctx.serial.apply_port_effects({"cfg_update": {"custom_baud": True}})
    if baud is not None:
        ctx.serial.apply_port_effects({"cfg_update": {"baud_rate": baud}})
    if mode is not None:
        parity, byte_size, stop_bits = mode
        ctx.serial.apply_port_effects(
            {
                "cfg_update": {
                    "parity": parity,
                    "byte_size": byte_size,
                    "stop_bits": stop_bits,
                }
            }
        )
    if line_ending is not None:
        ctx.serial.apply_port_effects({"cfg_update": {"eol": line_ending}})
    if echo is not None:
        ctx.serial.apply_port_effects({"cfg_update": {"echo": echo}})
    # The port not opening (bad name, in use, ...) raises its reason, which
    # is this command's failure.  A /port.connect issued while already
    # connected only re-applies the cfg settings above; that is not a failure.
    opener = _Opener(ctx, port)
    if opener():
        return CmdResult.ok(value=port or "")
    if timeout <= 0:
        return CmdResult.fail(msg=opener.error)
    # The words go with the progress, and the frontend places them: the
    # TUI's ghost text, a CLI line (registry wait-words-with-progress).
    label = msg or f"Waiting for {port or cfg_value(ctx.cfg, 'serial.port')}..."
    outcome = wait(ctx, timeout, opener, interval=_RETRY_S, label=label)
    if outcome == "met":
        return CmdResult.ok(value=port or "")
    if outcome == "stopped":
        return stopped(ctx, "Connect")
    return CmdResult.fail(msg=f"{opener.error} (waited {format_duration(timeout)})")


def _handler_disconnect(ctx: PluginContext, args: str) -> CmdResult:
    """Close the port; the value is the name of the port that was open."""
    # Snapshot the configured port name BEFORE disconnect so scripts
    # capturing the value know which port just went down.  ctx.cfg
    # still holds the name after disconnect, but capturing first
    # protects against any future cfg-mutation on disconnect.
    last_port = ctx.cfg["serial"]["port"] or ""
    ctx.serial.disconnect()
    return CmdResult.ok(value=last_port)


def _handler_test(ctx: PluginContext, args: str) -> CmdResult:
    """Open a port with the session's settings and close it again, to see that it opens; a network URL above all.

    Nothing is sent or read: success says the port exists and is free, and
    for a URL that a server accepted the connection.

    The same opener as a connect (``config.open_serial``), so the port policy,
    the exclusive lock and serial-number names apply, and a failure reads as
    a connect's does (``serial_engine.classify_serial_error``).  The value is
    True; ``data`` names the port and ``open_s``, how long the open alone
    took (the close is not timed: on Windows it can take longer).
    """
    import contextlib
    import copy
    import time

    from termapy.config import cap_folder_of, open_serial
    from termapy.port_allow import PortNotAllowedError
    from termapy.serial_engine import classify_serial_error

    target = args.strip()
    if not target:
        raise UsageError()
    open_name = getattr(ctx.internal.port(), "port", None)
    if (
        ctx.serial.is_connected()
        and isinstance(open_name, str)
        and port_control.same_port(open_name, target)
    ):
        return CmdResult.fail(msg="Open in this session.")
    cfg = copy.deepcopy(dict(ctx.cfg))
    cfg["serial"]["port"] = target
    started = time.monotonic()
    try:
        port = open_serial(cfg, cap_folder=cap_folder_of(ctx.config_path))
    except PortNotAllowedError as e:
        return CmdResult.fail(msg=str(e))
    except (OSError, ValueError) as e:
        return CmdResult.fail(msg=classify_serial_error(e, target, prefix=ctx.prefix))
    open_s = time.monotonic() - started
    with contextlib.suppress(OSError):
        port.close()
    ctx.io.result(f"{target} opens.")
    return CmdResult.ok(value=True, data={"port": target, "open_s": round(open_s, 3)})


def _handler_info(ctx: PluginContext, args: str) -> CmdResult:
    """Show port info for the currently-connected port.

    Dumps configured serial parameters, USB chip identification, and
    live hardware signal lines (DTR/RTS/CTS/DSR/RI/CD).  This is the
    richest port report termapy can produce, but it only works on the
    port termapy is actually connected to because the live signals
    come from an open Serial object.

    For chip info on any other port (or all ports at once), use
    /port.chip which has a compatible argument shape.
    """
    arg = args.strip()
    if arg:
        return CmdResult.fail(
            msg=(
                f"{ctx.prefix}port.info only reports on the connected port. "
                f"For chip info on {arg!r}, use {ctx.prefix}port.chip {arg}"
            )
        )
    return _page(ctx, port_control.port_info(ctx.cfg, ctx.internal.port()))


def _handler_mode(ctx: PluginContext, args: str) -> CmdResult:
    """Query (bare) or set the frame as one token such as 8N1, with an optional baud rate.

    Bare answers the frame as one token on the result line (``115200 8N1``),
    the value a script captures, with ``data`` its fields
    (``port_control.mode_facts``).
    """
    result = port_control.set_mode(ctx.internal.port(), ctx.cfg, args)
    if args.strip():
        return _answer(ctx, result, _joined_value(result))
    refusal = port_control.problem(result)
    if refusal is not None:
        return CmdResult.fail(msg=refusal)
    mode = _read_value(result)
    ctx.io.result(mode)
    return CmdResult.ok(value=mode, data=port_control.mode_facts(ctx.cfg))


def _handler_flow(ctx: PluginContext, args: str) -> CmdResult:
    """Query (bare) or set flow control: none, rtscts, xonxoff or manual."""
    result = port_control.get_set_flow(ctx.internal.port(), ctx.cfg, args)
    return _answer(ctx, result, _joined_value(result))


def _handler_break(ctx: PluginContext, args: str) -> CmdResult:
    """Send a break condition on the open port; the value is the confirmation line."""
    result = port_control.send_break(ctx.internal.port(), ctx.arg("duration"))
    # Break is a pure side-effect.  Return the "Break sent" line so silent
    # scripts get something deterministic instead of None.
    return _answer(ctx, result, _joined_value(result))


def _handler_chip(ctx: PluginContext, args: str) -> CmdResult:
    """Identify the USB-serial chip of the current port, a named port, or every port."""
    current = ctx.cfg["serial"]["port"] or ""
    connected = current if ctx.serial.is_connected() else ""
    return _page(ctx, port_control.chip_info(args, current, connected))


def _handler_chip_list(ctx: PluginContext, args: str) -> CmdResult:
    """Dump the USB-serial chip lookup table.

    Prints one row per known (VID:PID, chip, speed, max_baud_rate), under
    the names and types a port's facts use (``--ports``, ``/port.chip``):
    ``chip``, ``speed`` ``Full-Speed``, and ``max_baud_rate`` null for a
    part that is not a UART.
    An optional name pattern narrows it to the chips any column of which
    matches (``port_format.find_chips``).  Typical use:
    ``/port.chip.list ftdi``, ``/port.chip.list 0403``, ``/port.chip.list high``.

    ``CmdResult.value`` is the number of chips matching the filter (or
    the total when unfiltered), so a script can capture the match count
    with ``$(COUNT) <- /port.chip.list ftdi``.  None matching is an empty
    table and ``0``.
    """
    rows = find_chips(args.strip())

    records = [
        {
            "vid": vid,
            "pid": pid,
            "vid_pid": f"{vid:04X}:{pid:04X}",
            "chip": info.model,
            "speed": SPEED_NAMES[info.speed],
            "max_baud_rate": info.max_baud_rate or None,
        }
        for vid, pid, info in rows
    ]
    return CmdResult.table("USB-serial chips", "chip", _CHIP_COLUMNS, records)


# /port.chip.list columns: the records keep max_baud_rate an int for a data consumer.
_CHIP_COLUMNS = (
    Column("VID:PID", lambda record: record["vid_pid"]),
    Column("CHIP", lambda record: record["chip"]),
    Column("SPEED", lambda record: record["speed"]),
    Column(
        "MAX BAUD RATE",
        lambda record: "-" if record["max_baud_rate"] is None else f"{record['max_baud_rate']:,}",
        right=True,
    ),
)


def _make_chip_field_handler(field: str) -> Callable[[PluginContext, str], CmdResult]:
    """Build a handler for /port.chip.<field>.

    The handler takes an optional port name, or ``*`` for every port as
    a table (registry ``list-one-format``).  With no argument it queries
    the current port from cfg["serial"]["port"].
    """
    label = port_control.CHIP_FIELD_LABELS[field]

    def _cell(record: dict) -> str:
        """The field as the page spells it (``chip_fact_text``), ``n/a`` when unknown."""
        spelled = port_control.chip_fact_text(field, record)
        return spelled[0] if spelled is not None else "n/a"

    columns = (
        Column("DEVICE", lambda record: record["device"] or "?"),
        Column(label.upper(), _cell),
    )

    def _handler(ctx: PluginContext, args: str) -> CmdResult:
        current = ctx.cfg["serial"]["port"] or ""
        connected = current if ctx.serial.is_connected() else ""
        if args.strip() == "*":
            records = port_control.chip_field_records(connected)
            # The data maps each device to its value, so a consumer looks a port up.
            by_device = {str(record["device"]): record[field] for record in records}
            return CmdResult.table(f"Chip {label}", "port", columns, records, data=by_device)
        report = port_control.chip_field(field, args, current, connected)
        if report.problem is not None:
            # No such port, no current port: the failure, not a value to hand on.
            return CmdResult.fail(msg=report.problem[0])
        for item in report.items:
            if not isinstance(item, TextLine):
                continue
            if item.color:
                ctx.io.output(item.text, item.color)
            else:
                ctx.io.output(item.text)
        # The fact in its own type, so a script and an agent get the number,
        # not the line (registry value-typed).
        return CmdResult.ok(value=report.value)

    # The /help.dev text of each command built here (registry handler-docstring).
    _handler.__doc__ = f"Report the {field} of the current port's USB-serial chip, of a named port, or of every port (*) as a table."
    return _handler


def _read_value(result: port_control.Result) -> str:
    """The value a single-message non-error result answers with, else ``""``."""
    msgs, _ = result
    if len(msgs) == 1 and msgs[0][1] not in ("red", "yellow"):
        return msgs[0][0]
    return ""


def _joined_value(result: port_control.Result) -> str:
    """Join non-error messages with newlines for multi-line scripting values.

    ``_read_value`` only handles the single-line case; this helper
    covers multi-row outputs where the scripting value is the same text
    the user sees, minus error/warning lines.
    """
    msgs, _ = result
    return "\n".join(text for text, color in msgs if color not in ("red", "yellow"))


def _level(result: port_control.Result) -> int | str:
    """A modem line's level as a number, ``0`` or ``1`` (the vocabulary ``$(PORT.CTS)`` uses), else the line as read."""
    text = _read_value(result)
    return int(text) if text in ("0", "1") else text


def _make_prop_handler(key: str) -> Callable[[PluginContext, str], CmdResult]:
    def _handler(ctx: PluginContext, args: str) -> CmdResult:
        result = port_control.get_set_prop(ctx.internal.port(), ctx.cfg, key, args)
        # The answer is the setting in its own type, the config's (registry
        # value-typed): on a bare query as it stands, on a set as it was set.
        _, effects = result
        if args.strip():
            value = effects.get("cfg_update", {}).get(key)
        else:
            value = cfg_value(ctx.cfg, f"serial.{key}")
        return _answer(ctx, result, value)

    # The /help.dev text of each command built here (registry handler-docstring).
    _handler.__doc__ = f"Query (bare) or set the port's {key}, on the open port and in the config."
    return _handler


def _make_prop_peek(key: str) -> Callable[[PluginContext], object | None]:
    """A port setting's ``Command.peek``: the value its ``cycle`` sets, from ``port_control.next_prop``."""

    def _peek(ctx: PluginContext) -> object | None:
        return port_control.next_prop(ctx.internal.port(), key)

    _peek.__doc__ = f"The {key} a cycle sets on the open port, or None with no port."
    return _peek


def _peek_flow(ctx: PluginContext) -> str | None:
    """The flow control ``/port.flow_control cycle`` sets, or None with no port (``Command.peek``)."""
    return port_control.next_flow(ctx.internal.port(), ctx.cfg)


def _handler_baud_rate(ctx: PluginContext, args: str) -> CmdResult:
    """Query (bare) or set the port's baud rate; a set takes ``custom=true`` for a rate off the standard list.

    Bare answers the rate on the result line, as every setting does
    (registry ``setting-reply-is-value``), with ``data`` carrying the rate
    and whether it is custom.
    """
    result = port_control.get_set_prop(ctx.internal.port(), ctx.cfg, "baud_rate", args)
    if args.strip():
        _, effects = result
        return _answer(ctx, result, effects.get("cfg_update", {}).get("baud_rate"))
    refusal = port_control.problem(result)
    if refusal is not None:
        return CmdResult.fail(msg=refusal)
    rate = _read_value(result)
    data = port_control.baud_facts(ctx.cfg, rate)
    ctx.io.result(rate)
    return CmdResult.ok(value=data["baud_rate"], data=data)


def _make_hw_handler(line: str) -> Callable[[PluginContext, str], CmdResult]:
    def _handler(ctx: PluginContext, args: str) -> CmdResult:
        # A wait is a timing the device must see; across a network it
        # stretches or vanishes, so refuse it there, as /proto.send does.
        if any(token.startswith("~") for token in args.split()) and not keeps_timing(ctx):
            return CmdResult.fail(msg=state_message("local_timing", ctx.prefix))
        result = port_control.get_set_hw_line(
            ctx.internal.port(), line, args, pause=lambda seconds: wait(ctx, seconds) != "stopped"
        )
        _, effects = result
        if effects.get("stopped"):
            # The line is at the last value already: a stop never leaves it held.
            return stopped(ctx, f"{line.upper()} {' '.join(args.split())}")
        return _answer(ctx, result, _level(result))

    # The /help.dev text of each command built here (registry handler-docstring).
    _handler.__doc__ = (
        f"Query (bare) or set the {line.upper()} output line of the open port; "
        "values with ~waits between them are set in order."
    )
    return _handler


def _handler_reset(ctx: PluginContext, args: str) -> CmdResult:
    """Show the commands /port.reset.soft and /port.reset.hard run, and the banner that ends a reset.

    A key that runs a .run file shows the file's commands under it, so
    what a reset does is on one page.  Reads the config only: no port is
    needed.
    """
    if args.strip():
        raise UsageError()
    soft = str(cfg_value(ctx.cfg, "reset_soft") or "").strip()
    hard = str(cfg_value(ctx.cfg, "reset_hard") or "").strip()
    banner = _reset_banner(ctx)
    rows: list = []
    for label, command in (("Soft", soft), ("Hard", hard)):
        rows.append((label, command or "(not set)"))
        rows.extend(
            ("", f"  {line}")
            for line in run_script_commands(command, ctx.prefix, ctx.fs.folder(RUN))
        )
    if banner:
        rows.append(("Banner", f"{banner}  (profile)"))
    else:
        rows.append(("Banner", "(not set)" if ctx.ns("active_profile") else "(no profile)"))
    data = {"reset_soft": soft, "reset_hard": hard, "startup_banner": banner}
    return CmdResult.record(data, rows, value=sum(1 for command in (soft, hard) if command))


def _reset_banner(ctx: PluginContext) -> str:
    """The active profile's ``device.startup_banner``, ``""`` when it has none."""
    active = ctx.ns("active_profile")
    device = active.get("device") if isinstance(active, dict) else None
    banner = device.get("startup_banner") if isinstance(device, dict) else None
    return banner if isinstance(banner, str) else ""


def _make_reset_handler(kind: str) -> Callable[[PluginContext, str], CmdResult]:
    key = f"reset_{kind}"

    def _handler(ctx: PluginContext, args: str) -> CmdResult:
        command = str(cfg_value(ctx.cfg, key) or "").strip()
        if not command:
            return CmdResult.fail(msg=f"No {kind} reset in this config: set {key}.")
        pattern = _reset_banner(ctx)
        try:
            banner = re.compile(pattern) if pattern else None
        except re.error:
            # The profile's own check names a bad pattern; the reset still runs.
            banner = None
        timeout = ctx.arg("timeout")
        # Said before the reset goes out, so it comes before what the board
        # prints: an RTS script's board boots while the script still runs.
        ctx.io.output(f"Reset {kind}: waiting for the board...")
        with ctx.internal.reset_running(kind):
            # What came before the reset is not its transcript.
            ctx.internal.take_lines()
            started = time.monotonic()
            refused = _send_reset(ctx, command)
            if refused is not None:
                return refused
            capture = port_control.ResetCapture(
                ctx.internal.take_lines,
                ctx.serial.is_connected,
                _Opener(ctx, None),
                started=started,
                banner=banner,
                quiet=ctx.arg("quiet"),
            )
            outcome = wait(ctx, timeout, capture.step, interval=0.01)
        if outcome == "stopped":
            return stopped(ctx, f"Reset {kind}")
        transcript = capture.transcript()
        if not transcript.back:
            port = cfg_value(ctx.cfg, "serial.port")
            return CmdResult.fail(
                msg=f"Port not back after the reset: {port} (waited {format_duration(timeout)})"
            )
        # The board lost what on_connect_cmd set up, its framing above all;
        # a reopened port ran none of the connect commands.
        ctx.internal.run_on_connect()
        count = len(transcript.lines)
        if transcript.ready:
            how = "ready"
        else:
            how = "no ready line" if banner else "no banner to wait for; quiet"
        back = "port came back, " if transcript.port_dropped else ""
        summary = (
            f"Reset {kind}: {back}{how} after {format_duration(transcript.elapsed_s)}, "
            f"{count} line{'' if count == 1 else 's'}"
        )
        data = {
            "reset": kind,
            "command": command,
            "ready": transcript.ready,
            "port_dropped": transcript.port_dropped,
            "elapsed_ms": round(transcript.elapsed_s * 1000),
            "lines": list(transcript.lines),
        }
        return CmdResult.record(data, [TextLine(summary)], value=count)

    # The /help.dev text of each command built here (registry handler-docstring).
    _handler.__doc__ = (
        f"Restart the device with the config's {key} command and answer with what it printed "
        "until its profile's startup banner or the timeout, a quiet gap ending it with no "
        "banner or after a drop; a port that drops is opened again, then on_connect_cmd runs."
    )
    return _handler


def _send_reset(ctx: PluginContext, command: str) -> CmdResult | None:
    """Run a reset key's command: a termapy command, or a line to the device; the failure, or None.

    A device line goes out as typed, not as a JSON-mode request: a request's
    reader would keep a boot line that came with the reply, and the
    transcript would lose it.
    """
    if command.startswith(ctx.prefix):
        # Its own replies (a line's new level) are not the reset's answer, the
        # transcript is; a failure comes back to be the reset's.
        run = ctx.internal.dispatch_to
        result = (
            run(command, lambda _line: None, level="quiet")
            if run is not None
            else ctx.internal.dispatch(command[len(ctx.prefix) :])
        )
        return None if result.success else result
    try:
        ctx.serial.send(command)
    except (OSError, ValueError, LookupError) as e:
        return CmdResult.fail(msg=f"Send error: {e}")
    return None


def _make_signal_handler(signal: str) -> Callable[[PluginContext, str], CmdResult]:
    def _handler(ctx: PluginContext, args: str) -> CmdResult:
        # Signals are always read-only; extract value from the single msg
        result = port_control.read_signal(ctx.internal.port(), signal, args)
        return _answer(ctx, result, _level(result))

    # The /help.dev text of each command built here (registry handler-docstring).
    _handler.__doc__ = f"Read the {signal.upper()} input line of the open port."
    return _handler


# ── Dynamic long_help helpers ────────────────────────────────────────────────

# A family's page gets a summary no single command gives.  A setting or a
# signal line declares Command.state instead, and /help shows what it answers.


def _port_info_long_help(ctx: PluginContext) -> str:
    return compose(
        port_status(ctx),
        "Dumps configured serial parameters, USB chip identification,\n"
        "and live hardware signal lines (DTR/RTS/CTS/DSR/RI/CD). Works\n"
        "only on the currently-connected port because the live signals\n"
        "come from an open Serial object. For chip info on another\n"
        "port, use {prefix}port.chip which has a compatible argument shape.",
    )


# The /port.chip.<field> commands, one per chip fact: the help line each
# shows.  The handler and the config declaration are the same for all, so
# a new fact is a row here (and its ChipFacts field), never a new entry.
_CHIP_FIELD_HELP = {
    "device": "Show port device name.",
    "description": "Show OS-reported port description.",
    "manufacturer": "Show USB manufacturer, in its short form.",
    "product": "Show USB product string.",
    "serial_number": "Show USB serial number of the cable.",
    "location": "Show USB topology location.",
    "interface": "Show interface label (multi-channel chips).",
    "vid_pid": "Show USB VID:PID hex string.",
    "chip": "Show identified chip model from the lookup table.",
    "speed": "Show theoretical USB speed class for the chip.",
    "negotiated_mbps": "Show OS-reported negotiated USB link speed in Mbit/s (Linux only).",
    "driver": "Show the OS driver name (Linux + Windows).",
    "latency_timer_ms": "Show FTDI latency timer in ms (Linux + FTDI only).",
    "max_baud_rate": "Show maximum baud rate the chip supports.",
    "permissions": "Show read/write permission status for the device.",
    "in_use": "Show whether another process has the port open.",
}

# How a reset's transcript ends: a quiet gap after the last line, or the time limit.
_RESET_PARAMS = [
    ParamSpec(
        "quiet",
        "duration",
        default=0.5,
        help="how long the device is silent before the reset is over, e.g. 1s (default 0.5s)",
    ),
    ParamSpec(
        "timeout",
        "duration",
        default=5.0,
        help="the longest a reset waits for the device, e.g. 10s (default 5s)",
    ),
]

# ── COMMAND (must be at end of file) ──────────────────────────────────────────

COMMAND = Command(
    group="terminal",
    name="port",
    help="Serial port tools: connect, disconnect, list, configure.",
    intro=(
        "Connect to, disconnect from, list, or configure the serial port. Subcommands"
        " cover live signals (DTR/RTS/CTS/DSR/RI/CD), USB chip identification, and "
        "the mode settings."
    ),
    long_help=port_status,
    # No handler: bare /port opens the picker (TUI) or runs /port.list
    # (picker="port", PICKERS); a word after it is a subcommand, so
    # /port connect COM4 is /port.connect COM4.  A port is opened by name
    # one way, /port.connect, which closes a capture, puts the old port back
    # when the new one does not open, and fails with the reason.
    handler=None,
    picker="port",
    sub_commands={
        "list": Command(
            help="List available serial ports.",
            params=[
                ParamSpec(
                    "pattern",
                    "str",
                    positional=True,
                    help="filter by any field: FTDI contains, COM* a glob",
                ),
            ],
            handler=_handler_list,
            shows=True,
        ),
        "usb": Command(
            help="Show the whole USB tree, with serial ports marked.",
            long_help=(
                "Draw every USB hub, device and interface as it is\n"
                "physically connected, and mark the nodes that carry a\n"
                "serial port.\n"
                "\n"
                "Use it to answer questions {prefix}port.list cannot: which hub\n"
                "is this adapter on, is that COM port one function of a\n"
                "larger device, did the cable move.  Non-serial devices\n"
                "are shown here and deliberately never in {prefix}port.list.\n"
                "\n"
                "A path reads bus-port, one dot per hub tier: 1-8.4 is\n"
                "bus 1, root-hub port 8, then port 4 of the hub there.\n"
                "A ':N' child is interface N of the device above it, not\n"
                "another tier.\n"
            ),
            handler=_handler_usb,
            # The machine's whole bus: an MCP server answers it only under
            # TERMAPY_MCP_HOST_INFO (decision 2026-11-12), and only an OS
            # termapy reads the tree of answers it at all (decision 2026-11-25).
            needs=CapabilitySet(host_info=True, usb_tree=True),
        ),
        "help": Command(
            help="Show {prefix}port help.",
            handler=_handler_help,
            shows=True,
        ),
        "connect": Command(
            args=(
                "{name} {baud} {mode} {cr|lf|crlf} {echo|noecho} {custom=<bool>} "
                "{timeout=<dur>} {msg=<text>}"
            ),
            help="Connect to the serial port (e.g. {prefix}port.connect COM3 9600 N81).",
            long_help=(
                "Connect to the serial port, optionally setting baud rate, "
                "frame mode, line ending, or echo in one stroke.\n"
                "\n"
                "Syntax: {prefix}port.connect [name|port=name] [baud] [mode] [cr|lf|crlf] [echo|noecho] [custom=true] [timeout=dur] [msg=text]\n"
                "\n"
                "  name         Port device or USB serial number. A bare name\n"
                '               MUST come first. Falls back to cfg["port"].\n'
                "               Naming another port while one is open switches\n"
                "               to it: the open port closes first.\n"
                "  port=name    Explicit port; may go anywhere. Use it for a\n"
                "               purely-numeric serial number (e.g. port=0001),\n"
                "               which a bare token would read as a baud rate.\n"
                "  baud         Baud rate (e.g. 9600, 115200), a standard one\n"
                "               unless custom=true ({prefix}help port.baud_rate\n"
                "               lists them).\n"
                "  mode         Frame; either field order -- 8N1 or N81, 7E2\n"
                "               or E72. Parity: N/E/O/M/S.\n"
                '  cr|lf|crlf   Line ending. Stored as cfg["eol"].\n'
                '  echo|noecho  Toggle cfg["echo"].\n'
                "  custom=true  Allow a rate off the standard list (300 or\n"
                "               more), so a mistyped one is refused instead.\n"
                "  timeout=dur  Keep trying until the port opens, for up to\n"
                "               dur (e.g. 10s): a board being plugged in or\n"
                "               rebooting, or a port another program is\n"
                "               letting go of.  Without it, one try.\n"
                "  msg=text     What the wait is for, shown while it waits in\n"
                "               the TUI's prompt, as a line on the CLI\n"
                "               (default: Waiting for <port>...).  The rest\n"
                "               of the line, so it comes last; no quotes.\n"
                "\n"
                "Tokens after name are order-independent. Mutations are\n"
                "session-only; {prefix}cfg.save keeps them.  A timed\n"
                "wait shows progress; Escape or Ctrl+C ends it.\n"
                "\n"
                "Example: {prefix}port.connect COM3 9600 N81 crlf echo\n"
                "         {prefix}port.connect COM3 250000 custom=true\n"
                "         {prefix}port.connect timeout=10s msg=Waiting for reboot..."
            ),
            handler=_handler_connect,
            cfg={
                "serial.port": "opened when no name is given; named while waiting",
                "serial.custom_baud": "set true for the session by custom=true",
                "serial.baud_rate": "set for the session before opening",
                "serial.parity": "set for the session before opening",
                "serial.byte_size": "set for the session before opening",
                "serial.stop_bits": "set for the session before opening",
                "eol": "set for the session before opening",
                "echo": "set for the session before opening",
            },
        ),
        "mode": Command(
            args="{baud} {mode} {custom=<bool>}",
            help="Show or set serial mode (e.g. {prefix}port.mode 9600 N81).",
            long_help=(
                "Combined form for baud + mode triple. Accepts '{prefix}port.mode\n"
                "115200 N81' or a subset. Individual subcommands\n"
                "({prefix}port.baud_rate, {prefix}port.byte_size, {prefix}port.parity,\n"
                "{prefix}port.stop_bits) exist too.\n"
                "\n"
                "The baud rate must be a standard one ({prefix}help\n"
                "port.baud_rate lists them); add custom=true for a rate off\n"
                "the list (300 or more), so a mistyped one is refused:\n"
                "{prefix}port.mode 250000 8N1 custom=true"
            ),
            handler=_handler_mode,
            cfg={
                "serial.custom_baud": "set true for the session by custom=true",
                "serial.baud_rate": "set for the session; bare shows it",
                "serial.byte_size": "set for the session; bare shows it",
                "serial.parity": "set for the session; bare shows it",
                "serial.stop_bits": "set for the session; bare shows it",
            },
            needs=CapabilitySet.PORT_SETTINGS,
            state=True,
        ),
        "test": Command(
            args="<port>",
            help="Open a port and close it again, to see that it opens.",
            long_help=(
                "Opens the port named with the session's settings, then closes it:\n"
                "a check that a network port is reachable before a config uses it.\n"
                "Nothing is sent or read: success says the port exists and is\n"
                "free, and for a URL that a server accepted the connection.\n"
                "\n"
                "  {prefix}port.test rfc2217://192.168.1.57:2217\n"
                "  {prefix}port.test socket://localhost:7000\n"
                "\n"
                "It opens the port the way a connect does, so the port policy\n"
                "applies, and an open sets DTR and RTS: a board that resets on\n"
                "them resets, here or across an RFC 2217 link.  The port this\n"
                "session has open is refused: it is open already."
            ),
            handler=_handler_test,
            cfg={
                "serial.baud_rate": "the rate the test open uses",
                "serial.port": "not changed: the port named is opened instead",
            },
        ),
        "disconnect": Command(
            help="Disconnect from the serial port.",
            long_help=port_status,
            handler=_handler_disconnect,
            cfg={"serial.port": "the port it closes"},
        ),
        "info": Command(
            help="Print status, params, chip, and live signals for the connected port.",
            long_help=_port_info_long_help,
            handler=_handler_info,
            cfg={
                "serial.port": "the port it reports",
                "serial.baud_rate": "on the page",
                "serial.byte_size": "on the page",
                "serial.parity": "on the page",
                "serial.stop_bits": "on the page",
                "serial.flow_control": "on the page",
                "encoding": "on the page",
                "file_xfer_root": "on the page when set",
            },
        ),
        "baud_rate": Command(
            args=f"{{value|{SETTING_CYCLE}}} {{custom=<bool>}}",
            help="Show or set baud rate: a standard one, or any from 300 with custom=true.",
            long_help=(
                "Sets the open port's baud rate for the session.  It must be\n"
                "one of the standard rates:\n"
                "\n"
                f"{_STANDARD_RATES_HELP}\n"
                "\n"
                "A rate off the list needs custom=true (300 or more), so a\n"
                "mistyped one is refused instead of opened:\n"
                "\n"
                "  {prefix}port.baud_rate 9600\n"
                "  {prefix}port.baud_rate 9460 custom=true\n"
                "\n"
                "cycle moves to the next standard rate, wrapping at the end."
            ),
            handler=_handler_baud_rate,
            peek=_make_prop_peek("baud_rate"),
            cfg={
                "serial.baud_rate": "set for the session; bare shows it",
                "serial.custom_baud": "set true for the session by custom=true; bare carries it in data",
            },
            needs=CapabilitySet.PORT_SETTINGS,
            state=True,
        ),
        "byte_size": Command(
            args=_choices_args(VALID_BYTE_SIZES),
            help="Show or set data bits.",
            handler=_make_prop_handler("byte_size"),
            peek=_make_prop_peek("byte_size"),
            cfg={"serial.byte_size": "set for the session; bare shows it"},
            needs=CapabilitySet.PORT_SETTINGS,
        ),
        "parity": Command(
            args=_choices_args(VALID_PARITIES),
            help="Show or set parity.",
            long_help=(
                "Parity bit mode. Values:\n"
                "  N - none (default for most modern devices)\n"
                "  E - even\n"
                "  O - odd\n"
                "  M - mark (always 1)\n"
                "  S - space (always 0)"
            ),
            handler=_make_prop_handler("parity"),
            peek=_make_prop_peek("parity"),
            cfg={"serial.parity": "set for the session; bare shows it"},
            needs=CapabilitySet.PORT_SETTINGS,
        ),
        "stop_bits": Command(
            args=_choices_args(VALID_STOP_BITS),
            help="Show or set stop bits.",
            handler=_make_prop_handler("stop_bits"),
            peek=_make_prop_peek("stop_bits"),
            cfg={"serial.stop_bits": "set for the session; bare shows it"},
            needs=CapabilitySet.PORT_SETTINGS,
        ),
        "flow_control": Command(
            args=_choices_args(VALID_FLOW_CONTROLS),
            help="Show or set flow control (none/rtscts/xonxoff/manual).",
            long_help=(
                "Serial flow-control mode. Values:\n"
                "  none    - no flow control (default; most modern devices)\n"
                "  rtscts  - hardware handshake using the RTS/CTS lines\n"
                "  xonxoff - software handshake using the 0x11/0x13 bytes\n"
                "  manual  - leave DTR/RTS under plugin control\n"
                "Use rtscts only when both ends agree -- a mismatch will\n"
                "hang transmission silently."
            ),
            handler=_handler_flow,
            peek=_peek_flow,
            cfg={"serial.flow_control": "set for the session; bare shows it"},
            needs=CapabilitySet.PORT_SETTINGS,
        ),
        "dtr": Command(
            args="{on|off|toggle|~delay}...",
            help="Show or set DTR line (hardware only); on ~200ms off sets values in order.",
            handler=_make_hw_handler("dtr"),
            # Bare reads the level; the synopsis no longer ends toggle} (registry state-declared).
            state=True,
            needs=CapabilitySet.SERIAL_LINES,
        ),
        "rts": Command(
            args="{on|off|toggle|~delay}...",
            help="Show or set RTS line (hardware only); on ~200ms off sets values in order.",
            handler=_make_hw_handler("rts"),
            # Bare reads the level; the synopsis no longer ends toggle} (registry state-declared).
            state=True,
            needs=CapabilitySet.SERIAL_LINES,
        ),
        "cts": Command(
            help="Show CTS state (read-only).",
            handler=_make_signal_handler("cts"),
            needs=CapabilitySet.SERIAL_LINES,
            state=True,
        ),
        "dsr": Command(
            help="Show DSR state (read-only).",
            handler=_make_signal_handler("dsr"),
            needs=CapabilitySet.SERIAL_LINES,
            state=True,
        ),
        "ri": Command(
            help="Show Ring Indicator state (read-only).",
            handler=_make_signal_handler("ri"),
            needs=CapabilitySet.SERIAL_LINES,
            state=True,
        ),
        "cd": Command(
            help="Show Carrier Detect state (read-only).",
            handler=_make_signal_handler("cd"),
            needs=CapabilitySet.SERIAL_LINES,
            state=True,
        ),
        "break": Command(
            help="Send a break signal (default 250ms).",
            handler=_handler_break,
            params=[
                ParamSpec(
                    "duration",
                    "duration",
                    positional=True,
                    default=0.25,
                    help="how long to hold the break, e.g. 100ms, 1s",
                ),
            ],
            needs=CapabilitySet.SERIAL_LINES,
        ),
        "reset": Command(
            help="Show the commands that reset the device, and the line that says it is ready.",
            intro=(
                "Restart the device with the command the config gives for it, and see what "
                "it prints while it starts: reset_soft restarts its program, reset_hard its chip."
            ),
            handler=_handler_reset,
            state=True,
            cfg={
                "reset_soft": "the command a soft reset runs",
                "reset_hard": "the command a hard reset runs",
            },
            sub_commands={
                "soft": Command(
                    help="Restart the device's program with reset_soft; answer with what it printed.",
                    handler=_make_reset_handler("soft"),
                    params=_RESET_PARAMS,
                    needs=CapabilitySet.DEVICE_WRITES,
                    safety="destructive",
                    cfg={"reset_soft": "the command it runs"},
                ),
                "hard": Command(
                    help="Restart the device's chip with reset_hard; answer with what it printed.",
                    handler=_make_reset_handler("hard"),
                    params=_RESET_PARAMS,
                    needs=CapabilitySet.DEVICE_WRITES,
                    safety="destructive",
                    cfg={"reset_hard": "the command it runs"},
                ),
            },
        ),
        "chip": Command(
            args="{name|*}",
            help="Identify USB-serial chip(s) and report USB speed class.",
            intro=(
                "Identify the USB-serial chip behind a port: its maker, model, USB speed and "
                "driver, as a report or one field at a time."
            ),
            handler=_handler_chip,
            cfg={"serial.port": "the port it identifies by default"},
            sub_commands={
                "list": Command(
                    args="{pattern}",
                    help="Dump the USB-serial chip lookup table.",
                    long_help=(
                        "Show every chip termapy recognizes.  With a pattern,\n"
                        "only chips whose VID:PID, model or speed matches it:\n"
                        "plain text is contained, a wildcard (* ? [) makes a\n"
                        "glob, and case is ignored.\n"
                        "\n"
                        "Examples:\n"
                        "  {prefix}port.chip.list           -- every chip\n"
                        "  {prefix}port.chip.list ftdi      -- FTDI chips only\n"
                        "  {prefix}port.chip.list 0403      -- vendor ID 0403\n"
                        "  {prefix}port.chip.list arduino   -- Arduino boards only\n"
                        "  {prefix}port.chip.list high      -- high-speed chips"
                    ),
                    handler=_handler_chip_list,
                    shows=True,
                ),
                **{
                    field: Command(
                        args="{name|*}",
                        help=help_text,
                        handler=_make_chip_field_handler(field),
                        cfg={"serial.port": "the port it reports by default"},
                    )
                    for field, help_text in _CHIP_FIELD_HELP.items()
                },
            },
        ),
    },
)
