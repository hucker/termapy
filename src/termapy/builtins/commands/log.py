"""Built-in plugin: ``/log.*`` -- session-log commands, and ``/log.diag.*`` for the diagnostic log.

* ``/log.delete``      -- delete the session log file
* ``/log.diag``        -- open this run's diagnostic log (``/log.diag.show``)
* ``/log.diag.dump``   -- print this run's diagnostic log (all or an N-line slice)
* ``/log.diag.list``   -- the diagnostic logs in ``log/``, newest first
* ``/log.dump``        -- print the log to the terminal (all or an N-line slice)
* ``/log.fingerprint`` -- write a provenance fingerprint to the log
* ``/log.list``        -- the log as a one-row file list (``/help log`` ends with it)
* ``/log.show``        -- open the log in the system viewer
* ``/log.start``       -- write the log again after ``/log.stop``
* ``/log.stop``        -- stop writing the log; the file stays

The diagnostic log is termapy's record of itself (``diag_log``): one file
per run, in every frontend, the CLI included, so ``/log.diag.*`` needs no
session log.

"The session log" is the frontend's own: the TUI's ``<cfg>.log`` (or
``log_file``), the MCP server's ``<cfg>.mcp.log``, and none in the CLI.
``/log.list``, ``/log.show`` and ``/log.dump`` reach either by name, from
any frontend with a config (``ctx.internal.session_log_paths()``).
Every command here asks ``ctx.internal.session_log_path()`` which file
that is (registry ``session-log-one-owner``).  Until 2026-10-16 six
places worked it out for themselves, so over MCP ``/log.dump`` read the
TUI's log rather than the agent's own (review 2026-10-15, D3).
"""

from __future__ import annotations

import os
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from termapy import diag_log
from termapy.defaults import cfg_value
from termapy.folder_ops import dump_text_slice, file_table, path_pieces
from termapy.folders import LOG_SUFFIX, LOG_TAIL_LINES, default_file_name, inside, is_inside
from termapy.matching import closest, did_you_mean
from termapy.plugins import CapabilitySet, CmdResult, Command, TextLine, confined_text
from termapy.release import VERSION
from termapy.scripting import format_size, parse_count_arg

if TYPE_CHECKING:
    from collections.abc import Callable

    from termapy.plugins import PluginContext


# ── Handlers ─────────────────────────────────────────────────────────────────
# A handler's docstring is its developer help: /help.dev <command> prints it
# and developer /search indexes it, so keep it true (registry handler-docstring).


# ── /log.diag ─────────────────────────────────────────────────────────────────

_NO_DIAG_LOG = "No diagnostic log for this run."


def _handler_diag_dump(ctx: PluginContext, args: str) -> CmdResult:
    """Print this run's diagnostic log: all, last N (N>0), or first N (N<0) lines."""
    path = diag_log.log_path()
    if path is None:
        return CmdResult.fail(msg=_NO_DIAG_LOG)
    return dump_text_slice(ctx, path, args)


def _handler_diag_list(ctx: PluginContext, args: str) -> CmdResult:
    """The diagnostic logs in log/, newest first; a click on a name opens it, where there is a desktop to open it on.

    Without one (``gui_apps``) the names are plain: ``/log.diag.dump``
    prints only this run's (registry ``links-print-without-desktop``).
    """
    opens = ctx.capabilities.gui_apps
    return file_table(
        str(diag_log.log_folder()),
        "log",
        diag_log.log_files(),
        run=lambda record: f"log.diag.show {record['name']}" if opens else "",
    )


def _handler_diag_show(ctx: PluginContext, args: str) -> CmdResult:
    """Open this run's diagnostic log, or one /log.diag.list names, in the system viewer."""
    name = args.strip()
    if name:
        folder = diag_log.log_folder()
        under = inside(folder, name)
        if under is None:
            return CmdResult.fail(msg=f"Invalid log name: {name}")
        path = default_file_name(under, diag_log.LOG_SUFFIX)
    else:
        path = diag_log.log_path()
        if path is None:
            return CmdResult.fail(msg=_NO_DIAG_LOG)
    if not path.is_file():
        return CmdResult.fail(msg=f"Log file not found: {path}")
    ctx.fs.open_file(path)
    ctx.io.result(f"  Opening {path.name}")
    return CmdResult.ok(value=path)


_DIAG_INTRO = (
    "termapy's own record of each run: its mode, config loads and the plugins they "
    "loaded, ports, scripts and tests, and the traceback of anything that went wrong."
)
_DIAG_LONG_HELP = (
    "One file per run, <date>_<time>-<pid>.log, in log/ beside the configs\n"
    "(the app state folder's log/ when there is no termapy_cfg/); the newest\n"
    f"{diag_log.KEEP_FILES} are kept.  An error that ends '(traceback in <path>)' names the file.\n"
    "It holds no device traffic: that is the session log, {prefix}log."
)
_DIAG_DUMP_HELP = "Print this run's diagnostic log; N for the last N lines, -N for the first N."
_DIAG_LIST_HELP = "List the diagnostic logs, newest first."
_DIAG_SHOW_HELP = "Open this run's diagnostic log, or a listed one, in the system viewer."


# ── /log.dump ─────────────────────────────────────────────────────────────────


def _session_log(ctx: PluginContext, name: str) -> Path | CmdResult:
    """The session log ``name`` picks from ``/log.list``, or this frontend's own for ``""``.

    A name matches a log of this config only, with or without ``.log``
    (``demo.mcp`` is ``demo.mcp.log``), so it never reaches an arbitrary
    file.  The answer is the path, or the failure to return.
    """
    if not name:
        own = ctx.internal.session_log_path()
        if own is None:
            return CmdResult.fail(
                msg=f"This frontend keeps no session log; {ctx.prefix}log.list names the config's"
            )
        return own
    logs = ctx.internal.session_log_paths()
    for path in logs:
        if name in (path.name, path.name.removesuffix(LOG_SUFFIX)):
            return path
    return CmdResult.fail(
        msg=f"Unknown log: {name}{did_you_mean(closest(name, [path.name for path in logs]))}"
    )


def _handler_dump(ctx: PluginContext, args: str) -> CmdResult:
    """Print a session log, this frontend's own or one /log.list names: all, last N (N>0), or first N (N<0).

    Hand-rolled (CLAUDE.md "Declarative Command Parameters"): two optional
    positionals told apart by what they are, as ``/ss.txt``'s are
    (``scripting.parse_count_arg``): a whole number is the count, anything
    else a log's name.
    """
    try:
        name, count = parse_count_arg(args, "")
    except ValueError as e:
        return CmdResult.fail(msg=str(e))
    picked = _session_log(ctx, name)
    if isinstance(picked, CmdResult):
        return picked
    # Sandbox: cfg["log_file"] can be pointed at any file (via /cfg),
    # turning /log.dump into an arbitrary-file read.  In a confined session
    # (MCP, --web on the network), refuse a log path outside the config
    # directory.  Reading the cfg's own in-sandbox logs stays fine.
    if not ctx.capabilities.filesystem_unconfined and ctx.config_path:
        if not is_inside(picked, Path(ctx.config_path).parent):
            return CmdResult.fail(msg=f"Log file is outside the config sandbox. {confined_text()}")
    if not picked.exists():
        return CmdResult.fail(msg=f"Log file not found: {picked}")

    return dump_text_slice(ctx, picked, "" if count is None else str(count))


_DUMP_HELP = "Print a session log; N for the last N lines, -N for the first N."
_DUMP_LONG_HELP = (
    "With no argument, prints this frontend's session log.  A name from\n"
    "{prefix}log.list prints that one instead: the MCP server's from the TUI or\n"
    "the CLI, say.  A signed integer N prints a slice: N>0 the last N lines\n"
    "(most recent), N<0 the first N (oldest)."
)


# ── /log.fingerprint ──────────────────────────────────────────────────────────


# One fact of the fingerprint: its label on the page, its key in the data,
# its value, and the text the page shows for it.
Fact = tuple[str, str, object, str]


def _fact(label: str, key: str, value: object, missing: str = "(unavailable)") -> Fact:
    """A fact whose text is its value, or ``missing`` when there is none."""
    return label, key, value, missing if value is None else str(value)


def _python_info() -> str:
    """Python's version and implementation, and how it was built: a GIL or free-threaded build, debug, dev mode.

    The build is what makes the same termapy fast on one machine and slow
    on another, so a report of a slow session names it.
    """
    import platform as _platform
    import sys
    import sysconfig

    build = [_platform.python_implementation().lower()]
    if sysconfig.get_config_var("Py_GIL_DISABLED"):
        gil_on = getattr(sys, "_is_gil_enabled", lambda: True)()
        build.append("free-threaded, GIL on" if gil_on else "free-threaded, GIL off")
    else:
        build.append("GIL build")
    if hasattr(sys, "gettotalrefcount"):
        build.append("debug build")
    if sys.flags.dev_mode:
        build.append("dev mode")
    return f"{_platform.python_version()} ({', '.join(build)})"


def _not_read() -> str:
    """The text for a machine fact termapy did not read: one it reads only on Windows, or one Windows did not give."""
    import sys

    return "(unavailable)" if sys.platform == "win32" else "(not read on this OS)"


def _identity_facts() -> list[Fact]:
    """termapy, the Python that runs it, and the machine it runs on, by its parts, never its name."""
    # The host's facts are read here, behind host_info, not when the plugin
    # loads at every start (registry flag-paths-light).
    import platform as _platform
    import sys

    from termapy.builtins.commands._host_facts import (
        CHECK_ADDITIONS,
        CHECK_RUNS,
        cpu_check_ms,
        read_cpu_name,
        read_memory,
    )

    check_ms = cpu_check_ms()
    check = {"additions": CHECK_ADDITIONS, "best_ms": round(check_ms, 1)}
    memory = read_memory()
    if memory is None:
        memory_fact = _fact("Memory", "memory", None, _not_read())
    else:
        total, free = memory
        shown = f"{format_size(total)}, {format_size(free)} free"
        memory_fact = ("Memory", "memory", {"total_bytes": total, "free_bytes": free}, shown)
    return [
        _fact("Termapy Version", "termapy_version", VERSION),
        _fact("Python", "python", _python_info()),
        _fact("Executable", "executable", sys.executable or None),
        _fact("Platform", "platform", _platform.platform()),
        _fact("OS Name", "os_name", _platform.system()),
        _fact("OS Release", "os_release", _platform.release()),
        _fact("Machine", "machine", _platform.machine()),
        _fact("Processor", "processor", _platform.processor() or None, "(unknown)"),
        _fact("CPU Name", "cpu_name", read_cpu_name(), _not_read()),
        _fact("CPUs", "cpu_count", os.cpu_count()),
        (
            "CPU Check",
            "cpu_check",
            check,
            f"{CHECK_ADDITIONS:,} additions in {check_ms:.0f} ms (best of {CHECK_RUNS})",
        ),
        memory_fact,
    ]


def _graphics_facts() -> tuple[list[Fact], dict[str, object] | None]:
    """The GPUs with their drivers, the displays, the scale, and the terminals' GPU preferences; Windows only.

    Termapy itself never uses the GPU: it writes text, and the terminal
    draws it, so these say what the terminal can draw with.  The data is
    None off Windows.
    """
    from termapy.builtins.commands._host_facts import (
        read_displays,
        read_gpu_preferences,
        read_gpus,
        read_scale_percent,
    )

    gpus = read_gpus()
    if gpus is None:
        return [], None
    displays = read_displays() or []
    scale = read_scale_percent()
    preferences = read_gpu_preferences() or {}
    facts: list[Fact] = []
    for number, gpu in enumerate(gpus, start=1):
        driver = gpu.driver_version or "(version unknown)"
        dated = f" ({gpu.driver_date})" if gpu.driver_date else ""
        facts.append(
            (f"GPU {number}", f"gpu_{number}", gpu.name, f"{gpu.name}, driver {driver}{dated}")
        )
    if not gpus:
        facts.append(("GPU", "gpu", None, "(none found)"))
    for number, display in enumerate(displays, start=1):
        main = " (main)" if display.main else ""
        shown = f"{display.width} x {display.height} at {display.refresh_hz} Hz{main}"
        facts.append((f"Display {number}", f"display_{number}", shown, shown))
    facts.append(_fact("Scale", "scale", f"{scale}% on the main display" if scale else None))
    for program, setting in preferences.items():
        facts.append(("GPU Preference", program, setting, f"{program}: {setting}"))
    if not preferences:
        facts.append(("GPU Preference", "gpu_preference", None, "(none set for a terminal)"))
    data: dict[str, object] = {
        "gpus": [
            {"name": gpu.name, "driver_version": gpu.driver_version, "driver_date": gpu.driver_date}
            for gpu in gpus
        ],
        "displays": [
            {
                "width": display.width,
                "height": display.height,
                "refresh_hz": display.refresh_hz,
                "main": display.main,
            }
            for display in displays
        ],
        "scale_percent": scale,
        "gpu_preferences": preferences,
    }
    return facts, data


def _power_facts() -> tuple[list[Fact], dict[str, object] | None]:
    """Plugged in or on battery, the power mode, and battery saver; Windows only, the data None elsewhere."""
    from termapy.builtins.commands._host_facts import read_power

    power = read_power()
    if power is None:
        return [], None
    if power.plugged_in is None:
        source = "(unknown)"
    else:
        source = "plugged in" if power.plugged_in else "on battery"
    if power.battery_percent is not None:
        source += f", battery {power.battery_percent}%"
    facts = [
        ("Power Source", "plugged_in", power.plugged_in, source),
        _fact("Power Mode", "mode", power.mode),
        (
            "Battery Saver",
            "battery_saver",
            power.battery_saver,
            "on" if power.battery_saver else "off",
        ),
    ]
    data: dict[str, object] = {
        "plugged_in": power.plugged_in,
        "battery_percent": power.battery_percent,
        "battery_saver": power.battery_saver,
        "mode": power.mode,
    }
    return facts, data


def _home_hidden() -> Callable[[object], object]:
    """A function that shows the home folder as ``~`` in a value, its strings at any depth.

    A path under the home folder names the user; ``~`` keeps the rest of
    it, which is what a report needs.  Either separator matches, and the
    case is ignored where the file system ignores it.
    """
    import re
    import sys

    home = str(Path.home())
    parts = re.split(r"[\\/]", home)
    if len([part for part in parts if part]) < 2:
        return lambda value: value  # a home at a root names no one
    flags = re.IGNORECASE if sys.platform in ("win32", "darwin") else 0
    pattern = re.compile(r"[\\/]".join(re.escape(part) for part in parts) + r"(?![\w.-])", flags)

    def hide(value: object) -> object:
        if isinstance(value, str):
            return pattern.sub("~", value)
        if isinstance(value, dict):
            return {key: hide(item) for key, item in value.items()}
        if isinstance(value, list):
            return [hide(item) for item in value]
        return value

    return hide


# The terminal-identification variables the fingerprint reports when set.
_TERMINAL_VARS = (
    "TERM",
    "TERM_PROGRAM",
    "TERM_PROGRAM_VERSION",
    "COLORTERM",
    "LANG",
    "LC_ALL",
    "SHELL",
    "COMSPEC",
    "WT_SESSION",  # Windows Terminal
    "WT_PROFILE_ID",
    "ConEmuPID",  # ConEmu / Cmder
    "VSCODE_PID",
    "VSCODE_INJECTION",
    "VSCODE_IPC_HOOK_CLI",
    "SSH_TTY",  # not SSH_CONNECTION: its addresses identify the machines
    "TMUX",
    "STY",  # screen
    "WSL_DISTRO_NAME",
)


def _terminal_size() -> Fact:
    """The size of the terminal termapy draws on, columns and rows; none under MCP or a pipe.

    Drawing costs grow with the number of character cells, so a large
    window explains part of a slow one.
    """
    import sys

    stream = sys.__stdout__
    try:
        size = os.get_terminal_size(stream.fileno()) if stream is not None else None
    except (OSError, ValueError):
        size = None
    if size is None:
        return "Terminal Size", "size", None, "(no terminal)"
    shape = {"columns": size.columns, "rows": size.lines}
    return "Terminal Size", "size", shape, f"{size.columns} x {size.lines}"


def _terminal_facts() -> list[Fact]:
    """The terminal's size, then the terminal-identification variables that are set, each by its own name."""
    variables = [
        _fact(name, name, os.environ[name]) for name in _TERMINAL_VARS if os.environ.get(name)
    ]
    return [_terminal_size(), *variables]


# The environment variables the fingerprint lists, by prefix: settings
# that change how Python or Textual runs (PYTHONDEVMODE, PYTHONTRACEMALLOC
# and TEXTUAL slow a session down; PYTHONPATH changes what loads).
# What /log.fingerprint says when there is no session log to write into.
_NO_LOG = "No session log until a config is loaded, so the fingerprint is shown here."

_RUNTIME_VAR_PREFIXES = ("PYTHON", "TEXTUAL")


def _variable_facts() -> list[Fact]:
    """The Python and Textual environment variables that are set, each by its own name."""
    names = sorted(name for name in os.environ if name.upper().startswith(_RUNTIME_VAR_PREFIXES))
    return [_fact(name, name, os.environ[name]) for name in names]


def _config_facts(ctx: PluginContext) -> list[Fact]:
    """Config-derived identifiers (name, path, log path)."""
    cfg_path = ctx.config_path or ""
    log_file = ctx.internal.session_log_path()
    eol = cfg_value(ctx.cfg, "eol")
    return [
        _fact("Config Name", "name", Path(cfg_path).stem if cfg_path else None, "(none)"),
        _fact("Config Path", "path", cfg_path or None, "(none)"),
        _fact("Log File", "log_file", str(log_file) if log_file else None, "(none)"),
        _fact("Encoding", "encoding", cfg_value(ctx.cfg, "encoding")),
        ("Line Ending", "line_ending", eol, repr(eol)),
        _fact("Flow Control", "flow_control", ctx.cfg["serial"]["flow_control"]),
    ]


# The port settings the fingerprint reads off the open port, label and attribute.
_PORT_SETTINGS = (
    ("Port Name", "port"),
    ("Baud Rate", "baudrate"),
    ("Byte Size", "bytesize"),
    ("Parity", "parity"),
    ("Stop Bits", "stopbits"),
    ("Timeout", "timeout"),
    ("Write Timeout", "write_timeout"),
    ("Inter-Byte Timeout", "inter_byte_timeout"),
    ("XON/XOFF", "xonxoff"),
    ("RTS/CTS", "rtscts"),
    ("DSR/DTR", "dsrdtr"),
)
_CONTROL_LINES = ("DTR", "RTS", "CTS", "DSR", "RI", "CD")


def _serial_facts(ctx: PluginContext) -> tuple[list[Fact], bool]:
    """The live port's settings and control lines, and whether a port handle was there to read.

    A setting the port lacks (a pyserial URL handler, the DEMO port) is
    None, and so is a control line that raises: a closed or lost port
    (pyserial's SerialException is an OSError), a handler without modem
    lines (NotImplementedError).
    """
    ser = ctx.internal.port()
    facts = [_fact("Connected", "connected", bool(ctx.serial.is_connected()))]
    if ser is None:
        return facts, False
    for label, attr in _PORT_SETTINGS:
        facts.append(_fact(label, attr, getattr(ser, attr, None)))
    for line in _CONTROL_LINES:
        try:
            state: int | None = int(bool(getattr(ser, line.lower())))
        except (OSError, ValueError, NotImplementedError, AttributeError):
            state = None
        facts.append(_fact(line, line.lower(), state))
    return facts, True


def _flag_facts(ctx: PluginContext) -> list[Fact]:
    """The session's flags (echo, verbose, hex, ...), each by its own name."""
    flags = ctx.ns("flags")
    return [_fact(name, name, flags[name]) for name in sorted(flags)]


def _handler_fingerprint(ctx: PluginContext, args: str) -> CmdResult:
    """Write a full session fingerprint to the session log; with --show, print it too.

    One page for both, a ``CmdResult.record`` (registry ``record-one-format``):
    its rows are the log's lines, and its facts are ``data``, so ``--json``
    and MCP get the fingerprint itself (review 2026-11-26, D12).  The value
    is the number of lines written.
    """
    from termapy.markup import markup_to_plain

    hide = _home_hidden()

    def private(facts: list[Fact]) -> list[Fact]:
        return [(label, key, hide(value), str(hide(text))) for label, key, value, text in facts]

    identity = private(_identity_facts())
    graphics, graphics_data = _graphics_facts()
    power, power_data = _power_facts()
    terminal = private(_terminal_facts())
    variables = private(_variable_facts())
    config = private(_config_facts(ctx))
    serial, has_port = _serial_facts(ctx)
    flags = _flag_facts(ctx)

    def rows_of(facts: list[Fact], empty: str = "") -> list:
        rows: list = [(label, text) for label, _, _, text in facts]
        return rows or ([TextLine(empty)] if empty else [])

    def data_of(facts: list[Fact]) -> dict[str, object]:
        return {key: value for _, key, value, _ in facts}

    rows = [
        *rows_of(identity),
        None,
        TextLine("Graphics:"),
        *rows_of(graphics, _not_read()),
        None,
        TextLine("Power:"),
        *rows_of(power, _not_read()),
        None,
        TextLine("Terminal:"),
        *rows_of(terminal),
        None,
        TextLine("Python and Textual variables:"),
        *rows_of(variables, "(none set)"),
        None,
        TextLine("Config:"),
        *rows_of(config),
        None,
        TextLine("Serial port:"),
        *rows_of(serial),
        *([] if has_port else [TextLine("(port handle not available)")]),
        None,
        TextLine("Runtime flags:"),
        *rows_of(flags, "(no flags captured)"),
    ]
    facts = {
        **data_of(identity),
        "graphics": graphics_data,
        "power": power_data,
        "terminal": data_of(terminal),
        "variables": data_of(variables),
        "config": data_of(config),
        "serial": data_of(serial),
        "flags": data_of(flags),
    }
    answer = CmdResult.record(
        facts,
        rows,
        value=0,
        title=[("=== Termapy session fingerprint ===", "")],
        notes=[("=== end fingerprint ===", "")],
    )
    page = answer.view.lines() if answer.view is not None else []
    lines = [markup_to_plain(line).rstrip() for line in page]
    log_path = ctx.internal.session_log_path()
    if log_path is None:
        # Nothing to write into: show the fingerprint here and say why.
        ctx.io.result(_NO_LOG, "yellow")
        return replace(answer, value=len(lines))
    for line in lines:
        ctx.io.log("#", line)

    # Brief confirmation on screen; full content is in the log, and its
    # path is a link that opens it (registry tui-paths-from-cfg-root).
    count = f" ({len(lines)} lines)."
    ctx.io.result_segments(path_pieces(ctx, log_path, "Fingerprint written to ", count), "green")
    if ctx.flag("--show"):
        return replace(answer, value=len(lines))
    return CmdResult.ok(value=len(lines), data=facts)


_FINGERPRINT_HELP = (
    "Write a full session fingerprint (OS, terminal, port params) to the session log."
)
_FINGERPRINT_LONG_HELP = (
    "Captures the provenance data that makes a log file reviewable "
    "weeks later: termapy version, Python / OS / platform, terminal "
    "environment variables (TERM, TERM_PROGRAM, VS Code hints), "
    "config name + path, live serial-port parameters including "
    "control-line state, and runtime flags.\n"
    "\n"
    "To compare a slow session with a fast one, it also names how "
    "Python was built (GIL or free-threaded, debug), the interpreter, "
    "the CPU count, a timed CPU check, the terminal's size, and each "
    "PYTHON* or TEXTUAL* variable that is set.  On Windows it adds the "
    "CPU's name, the memory, the GPUs with their driver versions and "
    "dates, the displays and scale, the terminals' GPU preference, "
    "and the power source and mode.\n"
    "\n"
    "It names no person or machine: no host name, no network address, "
    "and a path under your home folder starts with ~.\n"
    "\n"
    "Output goes to the session log, and the reply links the log.  "
    "Use --show to echo the fingerprint to the terminal as well.\n"
    "\n"
    "With no config loaded there is no session log, so the fingerprint "
    "is shown on screen, with a line that says why."
)
_FINGERPRINT_FLAGS = {"--show": "Also echo the fingerprint to the terminal output."}


# ── /log.list ─────────────────────────────────────────────────────────────────


def _handler_list(ctx: PluginContext, args: str) -> CmdResult:
    """The config's session logs, this frontend's first; a click on a name opens it.

    Where the session has no desktop to open it on (``gui_apps``), a click
    prints the log's newest lines instead (registry
    ``links-print-without-desktop``).
    """
    logs = ctx.internal.session_log_paths()
    files = [path for path in logs if path.is_file()]
    folder = Path(ctx.config_path).parent.name
    desktop = ctx.capabilities.gui_apps

    def opens(record: dict[str, Any]) -> str:
        name = record["name"]
        return f"log.show {name}" if desktop else f"log.dump {name} {LOG_TAIL_LINES}"

    return file_table(f"{folder}/", "log", files, run=opens)


_LIST_HELP = "List the config's session logs, the TUI's and the MCP server's."
_LIST_LONG_HELP = (
    "This frontend's first, then the other's: <cfg>.log (or log_file) is the\n"
    "TUI's, <cfg>.mcp.log the MCP server's.  {prefix}log.show and {prefix}log.dump\n"
    "take a listed name; in the TUI a click on one opens it, or with no\n"
    "desktop prints its newest lines.  Only logs\n"
    "that exist are listed."
)


# ── /log.show ─────────────────────────────────────────────────────────────────


def _handler_show(ctx: PluginContext, args: str) -> CmdResult:
    """Open a session log in the system viewer: this frontend's own, or one /log.list names."""
    picked = _session_log(ctx, args.strip())
    if isinstance(picked, CmdResult):
        return picked
    if not picked.exists():
        return CmdResult.fail(msg=f"Log file not found: {picked}")
    ctx.fs.open_file(picked)
    ctx.io.result(f"  Opening {picked.name}")
    return CmdResult.ok(value=picked)


_SHOW_HELP = "Open a session log in the system viewer, this frontend's or a listed one."
_SHOW_LONG_HELP = (
    "Launches the platform's default handler for the log file\n"
    "(Notepad / TextEdit / xdg-open) in a separate process: this frontend's\n"
    "own, or a name from {prefix}log.list.  Use {prefix}log.dump to print it\n"
    "to this terminal instead."
)


# ── /log.start, /log.stop ─────────────────────────────────────────────────────


def _handler_start(ctx: PluginContext, args: str) -> CmdResult:
    """Write the session log again after /log.stop or /log.delete; the frontend opens it."""
    path = ctx.internal.session_log_path()
    assert path is not None, "log.start declares session_log"
    try:
        started = ctx.internal.start_session_log()
    except OSError as e:
        return CmdResult.fail(msg=f"Log error: {e}")
    said = "Log started: " if started else "Log already running: "
    ctx.io.result_segments(path_pieces(ctx, path, said), "green")
    return CmdResult.ok(value=path)


_START_HELP = "Write the session log again after {prefix}log.stop or {prefix}log.delete."
_START_LONG_HELP = (
    "Opens the session log again, appending to it from a 'Log Started'\n"
    "line, or begins a new file after {prefix}log.delete.  Running it while\n"
    "the log is being written changes nothing and says so."
)


def _handler_stop(ctx: PluginContext, args: str) -> CmdResult:
    """Stop writing the session log until /log.start; the frontend closes it, the file stays."""
    path = ctx.internal.session_log_path()
    assert path is not None, "log.stop declares session_log"
    stopped = ctx.internal.stop_session_log()
    if stopped:
        ctx.io.result_segments(path_pieces(ctx, path, "Log stopped: "), "green")
    else:
        ctx.io.result("Log already stopped.")
    return CmdResult.ok(value=path)


_STOP_HELP = "Stop writing the session log until {prefix}log.start."
_STOP_LONG_HELP = (
    "Writes a 'Log Stopped' line, closes the session log and writes\n"
    "nothing to it until {prefix}log.start, a config switch included.  The\n"
    "file stays.  It lasts for this session: the next start of termapy\n"
    "logs as usual.  Not over MCP: an agent cannot pause the log of\n"
    "what it did."
)


# ── /log.delete ───────────────────────────────────────────────────────────────


def _handler_delete(ctx: PluginContext, args: str) -> CmdResult:
    """Delete the session log file; the frontend stops the log first, and it stays stopped."""
    path = ctx.internal.session_log_path()
    assert path is not None, "log.delete declares session_log"
    if not path.exists():
        return CmdResult.fail(msg=f"Log file not found: {path}")
    stopped = ctx.internal.stop_session_log()
    try:
        path.unlink()
    except OSError as e:
        # A failed delete changes nothing: a log it stopped is started again.
        if stopped:
            ctx.internal.start_session_log()
        return CmdResult.fail(msg=f"Delete failed: {e}")
    ctx.io.result(f"Deleted {path.name}; {ctx.prefix}log.start begins a new one")
    # The deleted path, so a script can log or confirm it.
    return CmdResult.ok(value=path)


_DELETE_HELP = "Delete the session log file."
_DELETE_LONG_HELP = (
    "Removes the session log from disk.  The TUI stops the log first,\n"
    "and it stays stopped until {prefix}log.start begins a new file.  Not\n"
    "over MCP: an agent cannot erase the log of what it did.  The CLI\n"
    "keeps no session log, so of the {prefix}log commands it has only\n"
    "{prefix}log.diag."
)


# ── COMMAND (must be at end of file) ──────────────────────────────────────────
COMMAND = Command(
    group="terminal",
    name="log",
    help="Session log: start, stop, print, fingerprint, or open it.",
    intro=(
        "A transcript of this session: the commands, the device's replies and what "
        "termapy said.  {prefix}log.diag is termapy's own record of each run, with tracebacks."
    ),
    # Bare /log is the Log button: open the session log, or print its newest
    # lines where there is no desktop to open it on.
    bare_sub="show",
    bare_without_desktop=f"dump {LOG_TAIL_LINES}",
    help_list="list",
    long_help=(
        "Each frontend keeps its own session log beside the config: the\n"
        "TUI's <cfg>.log (or the log_file key), the MCP server's <cfg>.mcp.log,\n"
        "none in the CLI.  {prefix}log.list shows both, and {prefix}log.show and\n"
        "{prefix}log.dump open or print either by name."
    ),
    sub_commands={
        "delete": Command(
            args="",
            help=_DELETE_HELP,
            long_help=_DELETE_LONG_HELP,
            handler=_handler_delete,
            needs=CapabilitySet.SESSION_LOG.union(CapabilitySet.MANAGE_FILES),
            safety="destructive",
        ),
        "diag": Command(
            help="The diagnostic log: termapy's record of each run, with tracebacks.",
            intro=_DIAG_INTRO,
            long_help=_DIAG_LONG_HELP,
            # Bare opens it, or prints its newest lines, as bare /log does.
            bare_sub="show",
            bare_without_desktop=f"dump {LOG_TAIL_LINES}",
            help_list="list",
            sub_commands={
                "dump": Command(
                    args="{N}",
                    help=_DIAG_DUMP_HELP,
                    handler=_handler_diag_dump,
                    shows=True,
                ),
                "list": Command(
                    help=_DIAG_LIST_HELP,
                    handler=_handler_diag_list,
                    shows=True,
                    state=True,
                ),
                "show": Command(
                    args="{name}",
                    help=_DIAG_SHOW_HELP,
                    handler=_handler_diag_show,
                    shows=True,
                    needs=CapabilitySet.GUI_APPS,
                ),
            },
        ),
        "dump": Command(
            args="{name} {N}",
            help=_DUMP_HELP,
            long_help=_DUMP_LONG_HELP,
            handler=_handler_dump,
            shows=True,
            # Any frontend with a config: a name reads the TUI's or MCP's log
            # from the CLI too; with none, this frontend's (the handler says
            # when it keeps none).
            needs=CapabilitySet.CONFIG_LOADED,
        ),
        "fingerprint": Command(
            args="{--show}",
            help=_FINGERPRINT_HELP,
            long_help=_FINGERPRINT_LONG_HELP,
            handler=_handler_fingerprint,
            cfg={
                "encoding": "in the fingerprint",
                "eol": "in the fingerprint",
                "serial.flow_control": "in the fingerprint",
            },
            flags=_FINGERPRINT_FLAGS,
            # It writes to the session log: in the CLI, which keeps none, it
            # said "written to log" and wrote nowhere.  It describes the host
            # (OS, hostname, terminal environment), so an MCP server answers it
            # only under TERMAPY_MCP_HOST_INFO (decision 2026-11-12).
            needs=CapabilitySet(session_log=True, host_info=True),
        ),
        "list": Command(
            help=_LIST_HELP,
            long_help=_LIST_LONG_HELP,
            handler=_handler_list,
            shows=True,
            needs=CapabilitySet.CONFIG_LOADED,
            state=True,
        ),
        "show": Command(
            args="{name}",
            help=_SHOW_HELP,
            long_help=_SHOW_LONG_HELP,
            handler=_handler_show,
            shows=True,
            needs=CapabilitySet.CONFIG_GUI_APPS,
        ),
        "start": Command(
            args="",
            help=_START_HELP,
            long_help=_START_LONG_HELP,
            handler=_handler_start,
            # Interactive like /log.stop, the command it undoes: over MCP the
            # log is never stopped.
            needs=CapabilitySet.SESSION_LOG.union(CapabilitySet.INTERACTIVE),
            safety="mutable",
        ),
        "stop": Command(
            args="",
            help=_STOP_HELP,
            long_help=_STOP_LONG_HELP,
            handler=_handler_stop,
            needs=CapabilitySet.SESSION_LOG.union(CapabilitySet.INTERACTIVE),
            safety="mutable",
        ),
    },
)
