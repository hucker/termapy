"""Built-in plugin: user-defined variables with $(NAME) syntax.

The command surface only.  The namespace itself -- storage, resolution, and
``$(NAME)`` expansion -- lives in :mod:`termapy.variables`, because the REPL
engine and every frontend need it and core must not import from ``builtins/``.
This file owns ``/var`` and its subcommands, the ``$(NAME) = value`` directive,
and the transform registration; it holds no state.
"""

from __future__ import annotations

import re
import textwrap
from typing import TYPE_CHECKING

from termapy.defaults import cfg_value
from termapy.folders import FOLDER_NAMES
from termapy.help_dynamic import compose, green
from termapy.matching import closest, did_you_mean
from termapy.plugins import (
    CmdResult,
    Column,
    Command,
    Directive,
    DirectiveResult,
    TextLine,
    Transform,
    UsageError,
    escape_markup,
)
from termapy.plugins.capabilities import STATE_MESSAGES
from termapy.plugins.params import ParamSpec
from termapy.port_control import PORT_SETTINGS, SIGNAL_LINES, UNPROBED_CHIP_FIELDS
from termapy.variables import (
    clear_vars,
    context_vars,
    datetime_var_names,
    expand_vars,
    folder_var_name,
    launch_var,
    launch_vars,
    port_var_name,
    read_path,
    resolve_datetime_var,
    set_user_var,
    snapshot as variables_snapshot,
    unknown_names,
    user_vars,
    variable_names,
)

if TYPE_CHECKING:
    from termapy.plugins import PluginContext

# Match $(NAME) = value assignment (with or without spaces around =)
_VAR_ASSIGN_RE = re.compile(r"^\$\(([A-Za-z_][A-Za-z0-9_]*)\)\s*=\s*(.+)$")

# Match $(NAME) <- value capture (run value as command, store result)
_VAR_CAPTURE_RE = re.compile(r"^\$\(([A-Za-z_][A-Za-z0-9_]*)\)\s*<-\s*(.+)$")

# Match bare $NAME = value (old syntax) for helpful warning
_BARE_ASSIGN_RE = re.compile(r"^\$([A-Za-z_][A-Za-z0-9_]*)\s*=\s*.*$")

# Match $(NAME) = (with no value) for error
_EMPTY_ASSIGN_RE = re.compile(r"^\$\(([A-Za-z_][A-Za-z0-9_]*)\)\s*=\s*$")

# Match $(NAME) <- (with no value) for error
_EMPTY_CAPTURE_RE = re.compile(r"^\$\(([A-Za-z_][A-Za-z0-9_]*)\)\s*<-\s*$")

# Match optional $(NAME) or bare NAME wrapper for user input stripping
_STRIP_WRAPPER_RE = re.compile(r"^\$\((.+)\)$")


def rewrite_assignment(line: str) -> str | None:
    """Rewrite ``$(VAR) = value`` into ``var.set VAR value``.

    Called very early in dispatch, before the REPL/serial decision.
    Returns the rewritten REPL command string, or None if the line
    is not a variable assignment.

    Args:
        line: Raw input line.

    Returns:
        Rewritten command for REPL dispatch, or None.
    """
    m = _VAR_ASSIGN_RE.match(line)
    if m:
        return f"var.set {m.group(1)} {m.group(2)}"
    return None


def rewrite_capture(line: str) -> str | None:
    """Rewrite ``$(VAR) <- command`` into ``var.capture VAR cmd=command``.

    The command may be a REPL command (starts with ``/``) or a device
    command (sent to serial), and it keeps its own flags, as any ``cmd=``
    line does (registry ``command-arg-keeps-its-flags``).

    Args:
        line: Raw input line.

    Returns:
        Rewritten command for REPL dispatch, or None.
    """
    m = _VAR_CAPTURE_RE.match(line)
    if m:
        return f"var.capture {m.group(1)} cmd={m.group(2)}"
    return None


def check_bare_dollar(line: str) -> str | None:
    """Check for bare ``$NAME = value``, which is refused, and return why.

    Args:
        line: Raw input line.

    Returns:
        The error message if bare syntax is detected, or None.
    """
    m = _BARE_ASSIGN_RE.match(line)
    if m:
        name = m.group(1)
        return f"Invalid assignment: ${name} (variables use $(NAME) syntax: $({name}) = ...)"
    return None


# -- Handlers ----------------------------------------------------------------


def _var_line_markup(name: str, value: object) -> str:
    """One variable's line, ``$(NAME) = value``, escaped; a value of several lines goes below it."""
    text = str(value)
    if "\n" in text:
        body_markup = textwrap.indent(escape_markup(text), "    ")
        return f"  [cyan]$({escape_markup(name)})[/] =\n[green]{body_markup}[/]"
    return f"  [cyan]$({escape_markup(name)})[/] = [green]{escape_markup(text)}[/]"


# ── Handlers ─────────────────────────────────────────────────────────────────
# A handler's docstring is its developer help: /help.dev <command> prints it
# and developer /search indexes it, so keep it true (registry handler-docstring).


def _var_records(snap: dict[str, dict[str, str]]) -> list[dict[str, str]]:
    """The listing's rows from the namespace snapshot: each kind in turn, names sorted.

    The clock keeps its own order (``DATE``, ``TIME``, ``DATETIME``, then the
    frozen moments) and shows which kind of time each is (``dynamic``,
    ``launch``, ``session``); every other row's kind is its namespace.
    """
    tags = dict(datetime_var_names())
    records: list[dict[str, str]] = []
    for section, values in snap.items():
        items = values.items() if section == "datetime" else sorted(values.items())
        for key, value in items:
            kind = tags.get(key, section) if section == "datetime" else section
            records.append({"name": key, "kind": kind, "value": value})
    return records


_VAR_COLUMNS = (
    Column("NAME", lambda record: record["name"]),
    Column("KIND", lambda record: record["kind"]),
    Column("VALUE", lambda record: record["value"]),
)


def _lookup(ctx: PluginContext, name: str) -> tuple[str, str] | None:
    """``(kind, value)`` for one variable, the kind as the listing names it, or None when nothing defines it."""
    value = user_vars(ctx).get(name)
    if value is not None:
        return "user", value
    value = launch_var(name)
    if value is not None:
        return "launch", value
    value = resolve_datetime_var(name, None)
    if value is not None:
        return dict(datetime_var_names()).get(name, "datetime"), value
    ctx_fn = context_vars().get(name)
    if ctx_fn is not None:
        return "context", str(ctx_fn())
    return None


def _handler_list(ctx: PluginContext, args: str) -> CmdResult:
    """List all defined variables as a table, or show one by name.

    The listing is a table (registry ``list-one-format``) whose data is the
    namespace snapshot, one mapping per kind, so a consumer looks a name up.
    One name is a record page, the same ``name`` / ``kind`` / ``value`` shape
    as a row of the table; a name nothing defines is a failure that says
    which names come close.

    Args:
        ctx: Plugin context for output.
        args: Optional variable name to show.
    """
    raw = args.strip()
    m = _STRIP_WRAPPER_RE.match(raw)
    name = m.group(1) if m else raw
    if name:
        found = _lookup(ctx, name)
        if found is None:
            suggestions = closest(name, variable_names(ctx))
            return CmdResult.fail(msg=f"Unknown variable: $({name}){did_you_mean(suggestions)}")
        kind, value = found
        return CmdResult.record(
            {"name": name, "kind": kind, "value": value},
            [TextLine(f"$({name}) = {value}")],
            value=value,
        )
    snap = variables_snapshot(ctx)
    records = _var_records(snap)
    return CmdResult.table("Variables", "variable", _VAR_COLUMNS, records, data=snap)


def _handler_set(ctx: PluginContext, args: str) -> CmdResult:
    """Set a user variable.

    Args:
        ctx: Plugin context for output.
        args: ``"NAME value"`` string (both required).
    """
    parts = args.strip().split(None, 1)
    if len(parts) < 2:
        raise UsageError()
    m = _STRIP_WRAPPER_RE.match(parts[0])
    name = m.group(1) if m else parts[0]
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        return CmdResult.fail(msg="Variable names must be letters, digits, or underscore")
    value = parts[1]
    set_user_var(ctx, name, value)
    ctx.io.output_markup(_var_line_markup(name, value))
    return CmdResult.ok(value=value)


def _handler_capture(ctx: PluginContext, args: str) -> CmdResult:
    """``/var.capture <NAME> cmd=<command>``: store a command's answer as text in a variable.

    A termapy line runs through ``ctx.internal.capture``, whose rule says
    what the variable keeps (registry ``capture-reads-the-flag``): its value,
    or the page when it has none, or the envelope ``--json`` asks for.  Nothing it prints reaches the screen, and
    a failure is this capture's answer, printed once at its exit, the
    variable left as it was, unless ``--json`` kept the failure's envelope.
    A device line is sent and its reply kept.
    """
    m = _STRIP_WRAPPER_RE.match(ctx.arg("name"))
    name = m.group(1) if m else ctx.arg("name")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        return CmdResult.fail(msg="Variable names must be letters, digits, or underscore")
    cmd = ctx.arg("cmd")
    if cmd.startswith(ctx.prefix):
        if ctx.internal.capture is None:
            return CmdResult.fail(msg="No engine to run the command.")
        result, value = ctx.internal.capture(cmd)
        if not result.success:
            if value:  # --json keeps how it failed
                set_user_var(ctx, name, value)
                ctx.io.output_markup(_var_line_markup(name, value))
            return result
    else:
        # Device command: send to serial and capture response
        if not ctx.serial.is_connected():
            return CmdResult.fail(msg=STATE_MESSAGES["serial_connected"])
        encoding = cfg_value(ctx.cfg, "encoding")
        with ctx.serial.io():
            ctx.serial.drain()
            ctx.serial.send(cmd)
            response = ctx.serial.read_raw(timeout_ms=1000)
        if not response:
            return CmdResult.fail(msg=f"No response from device: {cmd}")
        value = response.decode(encoding, errors="replace").strip()
    set_user_var(ctx, name, value)
    ctx.io.output_markup(_var_line_markup(name, value))
    return CmdResult.ok(value=value)


def _handler_clear(ctx: PluginContext, args: str) -> CmdResult:
    """Clear all user variables.

    Args:
        ctx: Plugin context for output.
        args: Unused.
    """
    count = clear_vars(ctx)
    ctx.io.output(f"Cleared {count} variable(s).", "green")
    return CmdResult.ok(value=count)


# ── Dynamic long_help ─────────────────────────────────────────────────────────


def _var_state_line(ctx: PluginContext) -> str:
    """Green one-liner: current user + launch + context var counts."""
    user = len(user_vars(ctx))
    dt = len(datetime_var_names())
    ctxv = len(context_vars())
    launch = len(launch_vars())
    return green(f"Currently defined: {user} user, {dt} datetime, {ctxv} context, {launch} launch")


# One help line per data folder's variable, from the folder table.
_FOLDER_VAR_LINES = "\n".join(
    f"  {'$(' + folder_var_name(folder) + ')':<21}- {folder}/ folder" for folder in FOLDER_NAMES
)


def _port_line(ref: str, text: str) -> str:
    """One help entry, ``$(ref)`` then its text, wrapped under the text column."""
    return textwrap.fill(
        text, width=78, initial_indent=f"  {'$(' + ref + ')':<21}- ", subsequent_indent=" " * 25
    )


def _port_facts(facts: tuple[str, ...]) -> str:
    """The facts as their variables spell them after ``PORT.``: ``BAUD_RATE, PARITY``."""
    return ", ".join(port_var_name(fact).removeprefix("PORT.") for fact in facts)


# The port variables' help, built from the tables that name them, so it cannot drift.
_PORT_VAR_LINES = "\n".join(
    [
        _port_line("PORT.STATE", "connected or disconnected"),
        _port_line("PORT.NAME", "the open port (e.g. COM9)"),
        _port_line("PORT.<SETTING>", f"settings: {_port_facts(PORT_SETTINGS)}"),
        _port_line("PORT.<LINE>", f"1 or 0: {_port_facts(SIGNAL_LINES)}"),
        _port_line(
            "PORT.<CHIP>",
            f"the chip, as {{prefix}}port.chip.<field> answers it (max_baud_rate 3000000): "
            f"{_port_facts(UNPROBED_CHIP_FIELDS)}",
        ),
    ]
)

_VAR_PROSE = (
    """\
User-defined variables use $(NAME) syntax (case-sensitive).

Setting variables (no {prefix} prefix needed):
  $(PORT) = COM7                - store literal value
  $(BAUD) <- {prefix}port.baud_rate    - capture a command's answer
  $(TEMP) <- AT+TEMP            - capture device response
  ({prefix}help capture: --json stores the JSON envelope)

Using variables in commands:
  {prefix}print $(PORT)
  AT+PORT=$(PORT)
  {prefix}print $(R.data.baud_rate)  - a field of R's JSON ($(R) <- cmd --json)

Commands:
  {prefix}var                   - list all variables
  {prefix}var PORT              - show one variable (bare name or $(PORT))
  {prefix}var.list              - list all variables (alias of bare {prefix}var)
  {prefix}var.set PORT val      - set a variable (literal string)
  {prefix}var.capture X cmd=C   - store C's answer as X
  {prefix}var.clear             - clear all variables

Dynamic variables (current clock at point of use):
  $(DATE)              - current date (YYYY-MM-DD)
  $(TIME)              - current time (HH:MM:SS)
  $(DATETIME)          - current date and time

Custom format (any datetime variable, strftime after a colon):
  $(DATETIME:%Y%m%d_%H%M%S)  - filename-safe stamp (colon-free)
  $(TIME:%H%M)               - hour+minute only
  $(SESSION_DATE:%d-%b)      - works on frozen vars too

Launch variables (frozen when the app starts):
  $(LAUNCH_DATE)       - app start date
  $(LAUNCH_TIME)       - app start time
  $(LAUNCH_DATETIME)   - app start date and time

Session variables (set once per script launch, frozen):
  $(SESSION_DATE)      - script start date
  $(SESSION_TIME)      - script start time
  $(SESSION_DATETIME)  - script start date and time

Config variables (resolved paths from current config):
  $(CFG)               - config name (e.g. demo)
  $(CFG.DIR)           - config directory (resolved)
  $(CFG.FILE)          - config file path (resolved)
  $(CFG.LOG_FILE)      - log file path (resolved)
"""
    + _FOLDER_VAR_LINES
    + """
  $(CFG.PORT)          - serial port name
  $(CFG.BAUD_RATE)     - baud rate
  $(CFG.PORT_CFG)      - port config (e.g. 9600 8N1)
  $(CFG.PORT_FULL)     - full connection (e.g. COM4 9600 8N1)

Port variables (the open port, read when used; empty when not connected):
"""
    + _PORT_VAR_LINES
    + """

Escaping (when your data contains literal $):
  \\$(PORT)           - literal $(PORT) (not expanded)
  {prefix}term.raw $(GPS),NMEA,0 - send entire line verbatim (no expansion)

Scope: variables persist until a config loads, which starts clean.
A script is not a load: it sees them however it was launched, and what
it sets stays after it ends.
Use {prefix}var.clear to reset manually."""
)


def _var_long_help(ctx: PluginContext) -> str:
    return compose(_var_state_line(ctx), _VAR_PROSE)


def _expand_and_warn(ctx: PluginContext, text: str) -> str:
    """Expand ``$(NAME)`` in a line, warning about a name that names nothing.

    An unknown name stays in the line as typed, which a device may want
    (it can also be written ``\\$(NAME)``), so this warns rather than
    refuses, with the names it most likely meant: a typo would otherwise
    reach the device or a shell as ``$(CFG.FIRMWAR_DIR)`` in silence.  A
    dotted name always warns, since no variable a user sets has a dot; a
    plain one warns only as a near miss, since it may be set later in the
    line's own run (``/repeat var=I cmd=... $(I)`` sets it each pass).
    A dotted name that is no near miss but starts with a variable is a
    JSON path (``$(R.data.speed)``): the warning says where it stopped.
    """
    unknown = unknown_names(ctx, text)
    if unknown:
        names = variable_names(ctx)
        for name in unknown:
            suggestions = closest(name, names)
            if "." in name and not suggestions:
                try:
                    read_path(ctx, name)
                except LookupError as e:
                    ctx.io.result(f"$({name}): {e}", "yellow")
                    continue
            if "." in name or suggestions:
                # The result channel, so quiet and an MCP agent see it.
                ctx.io.result(f"Unknown variable: $({name}){did_you_mean(suggestions)}", "yellow")
    return expand_vars(ctx, text)


# ── COMMAND (must be at end of file) ──────────────────────────────────────────
COMMAND = Command(
    group="scripting",
    name="var",
    args="{name}",
    help="List user variables, or show one by name.",
    intro=(
        "Named values you set or capture from a command or a device reply, then use "
        "in any command as $(NAME)."
    ),
    long_help=_var_long_help,
    handler=_handler_list,
    shows=True,
    raw_args=True,
    sub_commands={
        "list": Command(
            args="{name}",
            help="List the variables; the same as bare {prefix}var.",
            long_help=_var_state_line,
            handler=_handler_list,
            shows=True,
            raw_args=True,
        ),
        "set": Command(
            args="<NAME> <value>",
            help="Set a user variable to a literal value.",
            long_help=_var_state_line,
            handler=_handler_set,
            raw_args=True,
        ),
        "capture": Command(
            help="Store a command's answer in a user variable.",
            params=[
                ParamSpec("name", required=True, positional=True, help="variable name"),
                ParamSpec("cmd", "command", required=True, rest=True, help="command to run"),
            ],
            long_help=_var_state_line,
            handler=_handler_capture,
            uses_port=True,  # a device line is sent; a command is dispatched
            cfg={"encoding": "decodes the device reply"},
            raw_args=True,
        ),
        "clear": Command(
            help="Clear all user variables.",
            long_help=_var_state_line,
            handler=_handler_clear,
            raw_args=True,
        ),
    },
)

TRANSFORM = Transform(
    name="var",
    help="Expand $(NAME) placeholders from user-defined variables.",
    repl=_expand_and_warn,
    serial=_expand_and_warn,
)


def _directive_var_assign(line: str) -> DirectiveResult | None:
    """Handle $(VAR) = value, $(VAR) <- command, and related syntax errors."""
    # Capture syntax: $(VAR) <- command
    captured = rewrite_capture(line)
    if captured is not None:
        return DirectiveResult("rewrite", captured)
    m = _EMPTY_CAPTURE_RE.match(line)
    if m:
        return DirectiveResult("error", f"$({m.group(1)}) <- requires a command.")
    # Literal assignment: $(VAR) = value
    rewritten = rewrite_assignment(line)
    if rewritten is not None:
        return DirectiveResult("rewrite", rewritten)
    m = _EMPTY_ASSIGN_RE.match(line)
    if m:
        return DirectiveResult("error", f"$({m.group(1)}) = requires a value.")
    refused = check_bare_dollar(line)
    if refused is not None:
        return DirectiveResult("error", refused)
    return None


DIRECTIVE = Directive(
    name="var_assign",
    help="Assign user variables with $(NAME) = value syntax.",
    pattern="$(NAME) = value",
    handler=_directive_var_assign,
)
