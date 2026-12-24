"""The config schema, one table, and the file templates.

``CFG_KEYS`` holds every key once: its default, its kind and what bounds it,
and its help.  ``DEFAULT_CFG``, ``CFG_HELP``, ``CFG_CHOICES`` and
``MANAGED_CFG_KEYS`` are views of it, so a new key is one row (registry
``cfg-schema-one-table``); ``config.check_cfg_value`` reads the kinds.

Pure data - no logic, no I/O, no dependencies beyond migration version.
"""

import copy
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal, get_args

from termapy.folders import FOLDER_PATTERNS, PLUGIN, PROF, PROTO
from termapy.migration import CURRENT_CONFIG_VERSION, VERSION_KEY

# ── Validation constants ────────────────────────────────────────────────────────

STANDARD_BAUD_RATES = (
    110,
    300,
    600,
    1200,
    2400,
    4800,
    9600,
    14400,
    19200,
    28800,
    38400,
    57600,
    115200,
    230400,
    460800,
    921600,
)
# A serial setting's values.  The order is its /port.* command's cycle order
# (STANDARD_BAUD_RATES is /port.baud_rate's).
VALID_BYTE_SIZES = (5, 6, 7, 8)
VALID_PARITIES = ("N", "E", "O", "M", "S")
VALID_STOP_BITS = (1, 1.5, 2)
VALID_FLOW_CONTROLS = ("none", "rtscts", "xonxoff", "manual")
# The spaces per level JSON is indented by on screen; 0 is one line.  The
# order is /term.json_fmt.indent's cycle order.
JSON_INDENTS = (0, 2, 4)
# How loud commands are, quietest first.  The order is /term.output's cycle order.
OUTPUT_LEVELS = ("silent", "quiet", "normal", "verbose")
DEFAULT_OUTPUT_LEVEL = "normal"
# Where the custom buttons sit: in the bottom bar, or a column down the
# left or right edge of the output pane (room for many more).
CUSTOM_BUTTON_SIDES = ("bottom", "left", "right")
# The frontends ``default_ui`` can start in.
UI_MODES = ("tui", "cli", "vt100")
# How device output is split into lines (TeraTerm's Receive newline:
# AUTO/CR/LF/CR+LF).
RX_NEWLINE_MODES = ("auto", "cr", "lf", "crlf")
# The wire format the device speaks.
PROTOCOLS = ("text", "ndjson")

# Single source of truth for the REPL command prefix default.  Used
# in DEFAULT_CFG, the ``cmd_prefix(cfg)`` helper, and as the default
# for ``prefix`` parameters on ReplEngine / CommandSuggester /
# InternalHandle so a change here propagates
# everywhere without a textual search for literal "/".
DEFAULT_CMD_PREFIX = "/"

# ── What the schema's rows call ─────────────────────────────────────────────


def _list_ports() -> str:
    """Dynamic: list available serial ports."""
    # OSError covers OS-level enumeration failures (udev / IOKit / WMI);
    # ImportError covers a pyserial install without list_ports support
    # on this platform.
    try:
        from termapy.port_control import system_ports

        ports = sorted(port.device for port in system_ports())
        return "Available: " + (", ".join(ports) if ports else "(no ports found)")
    except (OSError, ImportError):
        return "(cannot list ports)"


def _preview_markup(raw_val: str) -> str:
    """Preview a Rich markup format string with sample data."""
    fmt = raw_val.strip().strip('"').strip()
    if not fmt:
        return ""
    return f"Preview: {fmt.replace('{cmd}', 'AT+INFO')}"


# ── The schema ──────────────────────────────────────────────────────────────

# When a change to a key, by /cfg or the config editor's Save, first changes
# what termapy does: at once, at the next connect (read when the port opens),
# at the next load (read while a config loads, as a start does) or at the
# next start (read once per process).  The earliest reader of a key decides.
CfgApplies = Literal["now", "connect", "load", "start"]
CFG_APPLIES: tuple[str, ...] = get_args(CfgApplies)


@dataclass(frozen=True)
class CfgKey:
    """One config key: everything termapy knows about it, in one place.

    Attributes:
        path: The key as a dotted path (``serial.baud_rate``); a section's
            row comes before its leaves.
        default: The value a config without the key has; ``None`` for a
            section, whose default is its leaves.
        kind: Which of ``config.check_cfg_value``'s checks it gets:
            ``bool``, ``int``, ``duration``, ``str``, ``enum``, ``path``,
            ``regex``, ``encoding``, ``command``, ``port``, ``baud``, ``eol``,
            ``color``, ``markup``, ``section``, ``list`` (of objects) or
            ``patterns`` (a list of name patterns).  A ``color`` is
            text to core; the TUI, which draws it, checks it
            (``title_bar.parse_color``).  A ``duration`` is a time: its name
            ends with its unit (``_ms``), and it holds a number in that unit
            or text with its own unit (``"2s"``); read it with
            :func:`cfg_seconds`.
        choices: An ``enum``'s values, spelled as the file holds them.
        min: The least an ``int`` may be, or a ``duration`` in its name's
            unit; ``None`` for no bound.
        help: One line on what it does, for the config editor and
            ``/help <key>``.  At most 70 characters, shown with ``{prefix}`` filled in.
        hint: Its valid values in one line, or a callable that lists them.
        preview: Shows a typed value in the config editor (a format).
        managed: termapy writes it, never the user: the editor heads its
            help line with a red DO NOT EDIT and ``/cfg`` refuses it.
        session_flag: The key starts the session flag of the same name
            (``ctx.ns("flags")``): every load seeds the flag from it, and
            ``/cfg`` sets both, so the key is what its setter reports.
        needs: The capabilities ``/cfg`` needs to set it, by field name of
            ``plugins.capabilities.CapabilitySet`` (names, not a set, so
            reading the schema loads no command system): what a command
            declares as ``needs=``, refused the same way (registry
            ``cfg-key-needs-declared``).  A command a person's session runs
            at connect needs ``on_connect_commands`` (registry
            ``mcp-no-auto-run``; ``mcp_on_connect_cmd``, which runs only
            under MCP, does not); a key only the TUI reads needs
            ``ui_settings``.
        applies: When a change takes effect, one of ``CFG_APPLIES``;
            ``None`` for a section, which ``/cfg`` sets one leaf at a time.
            Keyword-only with no default, so every row says it (registry
            ``cfg-applies-declared``).
    """

    path: str
    default: Any
    kind: str
    choices: Collection[object] = ()
    min: int | None = None
    help: str = ""
    hint: str | Callable[[], str] = ""
    preview: Callable[[str], str] | None = None
    managed: bool = False
    session_flag: bool = False
    needs: tuple[str, ...] = ()
    applies: CfgApplies | None = field(kw_only=True)


# The text files a VS Code tab shows well, in VS Code's terminal
# (``vscode_file_types``).  A data folder's glob comes from its table row
# (registry folder-globs-from-table): plugins, profiles and .pro files.
VSCODE_FILE_TYPES = [
    FOLDER_PATTERNS[PLUGIN],
    "*.md",
    "*.json",
    "*.txt",
    "*.log",
    FOLDER_PATTERNS[PROF],
    "*.toml",
    FOLDER_PATTERNS[PROTO],
]

# Every key, and the layout of every config file: termapy writes a config in
# this order (``config.ordered_cfg``), so a file reads group by group, the
# settings edited most first and the long button list last.  Related settings
# are grouped by order, not nested (decision 2026-10-30); only the pyserial
# arguments sit in a dict of their own.  A new key goes in its group here.
CFG_KEYS: tuple[CfgKey, ...] = (
    CfgKey(
        VERSION_KEY,
        CURRENT_CONFIG_VERSION,
        "int",
        help="Format version, marking the file as termapy's; termapy updates it.",
        hint="Current version: " + str(CURRENT_CONFIG_VERSION),
        managed=True,
        applies="load",
    ),
    # Identity
    CfgKey(
        "title",
        "",
        "str",
        help="Text in the center of the title bar.",
        hint="Empty = config filename. Supports $(env.NAME).",
        applies="now",
    ),
    CfgKey(
        "border_color",
        "",
        "color",
        help="Color of the title bar and the output border.",
        hint="CSS name (blue, red, green) or hex (#ff6600). Empty = blue.",
        needs=("ui_settings",),
        applies="now",
    ),
    # Port -- pyserial constructor arguments
    CfgKey(
        "serial",
        None,
        "section",
        help="pyserial connection settings; edit the nested keys below.",
        hint="Nested: port, baud_rate, byte_size, parity, stop_bits, flow_control.",
        applies=None,
    ),
    CfgKey(
        "serial.port",
        "",
        "port",
        help="Port name, USB serial number, SN|COM3 fallback, DEMO, or a URL.",
        hint=_list_ports,
        applies="connect",
    ),
    CfgKey(
        "serial.baud_rate",
        115200,
        "baud",
        help="Line speed in bits per second; must match the device.",
        hint="Standard: 110 to 921600, 115200 most common. Others: custom_baud.",
        applies="now",
    ),
    CfgKey(
        "serial.custom_baud",
        False,
        "bool",
        help="Allow a baud_rate off the standard list; without it one is refused.",
        hint="true, false",
        applies="now",
    ),
    CfgKey(
        "serial.byte_size",
        8,
        "enum",
        choices=VALID_BYTE_SIZES,
        help="Data bits per character; 8 for nearly every modern device.",
        hint="5, 6, 7, 8. Default: 8",
        applies="now",
    ),
    CfgKey(
        "serial.parity",
        "N",
        "enum",
        choices=VALID_PARITIES,
        help="Parity bit on each character; must match the device, usually N.",
        hint="N (None), E (Even), O (Odd), M (Mark), S (Space). Default: N",
        applies="now",
    ),
    CfgKey(
        "serial.stop_bits",
        1,
        "enum",
        choices=VALID_STOP_BITS,
        help="Stop bits ending each character; must match the device, usually 1.",
        hint="1, 1.5, 2. Default: 1",
        applies="now",
    ),
    CfgKey(
        "serial.flow_control",
        "none",
        "enum",
        choices=VALID_FLOW_CONTROLS,
        help="How the port paces data: RTS/CTS wires, XON/XOFF bytes, or neither.",
        hint="none, rtscts, xonxoff, manual (shows DTR/RTS/Break buttons)",
        applies="now",
    ),
    # Connecting
    CfgKey(
        "auto_connect",
        False,
        "bool",
        help="Open the port as soon as termapy starts.",
        hint="true, false",
        applies="load",
    ),
    CfgKey(
        "auto_reconnect",
        False,
        "bool",
        help="Retry every 2.5 s when the port drops or fails to open.",
        hint="true, false",
        applies="now",
    ),
    CfgKey(
        "on_connect_cmd",
        "",
        "command",
        needs=("on_connect_commands",),
        help="Command run after every connect and reset, in every frontend.",
        hint="One command; for several, a .run file. Example: {prefix}run welcome",
        applies="connect",
    ),
    CfgKey(
        "tui_on_connect_cmd",
        "",
        "command",
        needs=("on_connect_commands",),
        help="Extra command after connecting in the TUI, after on_connect_cmd.",
        hint="One command; for several, a .run file. For TUI-only setup.",
        applies="connect",
    ),
    CfgKey(
        "cli_on_connect_cmd",
        "",
        "command",
        needs=("on_connect_commands",),
        help="Extra command after connecting in the CLI, after on_connect_cmd.",
        hint="One command; for several, a .run file. For CLI-only setup.",
        applies="connect",
    ),
    CfgKey(
        "mcp_on_connect_cmd",
        "",
        "command",
        help="Extra command after connecting under MCP, after on_connect_cmd.",
        hint="One command; for several, a .run file. Common: device echo off.",
        applies="connect",
    ),
    # Resetting
    CfgKey(
        "reset_soft",
        "",
        "command",
        needs=("on_connect_commands",),
        help="Command {prefix}port.reset.soft runs to restart the device's program.",
        hint="One command; no prefix sends it to the device. Example: reset soft",
        applies="now",
    ),
    CfgKey(
        "reset_hard",
        "",
        "command",
        needs=("on_connect_commands",),
        help="Command {prefix}port.reset.hard runs to restart the device's chip.",
        hint="One command; for several, a .run file. Example: {prefix}run hard-reset",
        applies="now",
    ),
    # Line text: what goes out, how it comes back
    CfgKey(
        "encoding",
        "utf-8",
        "encoding",
        help="Turns device bytes into text and back (set: {prefix}term.encoding).",
        hint="Common: utf-8, latin-1, ascii, cp437. Default: utf-8",
        applies="now",
    ),
    CfgKey(
        "eol",
        "\r",
        "eol",
        help="Line ending added to each line sent to the device ({prefix}term.eol).",
        hint=r'"\r" CR (default), "\n" LF, "\r\n" CRLF; also \0 \x03 \x04.',
        applies="now",
    ),
    # Transmit delay (TeraTerm's msec/char and msec/line): a device line
    # goes out one character at a time, this many ms apart, and waits this
    # long after its line ending.  For a device that drops bytes arriving
    # back to back.  Binary (file transfers, /proto, /term.raw) is never paced.
    CfgKey(
        "tx_char_delay_ms",
        0,
        "duration",
        min=0,
        help="Pause after each character of a line sent to the device.",
        hint='ms, or a time ("500us"). 0 = off. For a device that drops bytes.',
        applies="now",
    ),
    CfgKey(
        "tx_line_delay_ms",
        0,
        "duration",
        min=0,
        help="Pause after each line sent to the device.",
        hint='ms, or a time ("1s"). 0 = off. Binary sends are never paced.',
        applies="now",
    ),
    # A write longer than serial_port.TX_CHUNK_BYTES (192) reaches the driver
    # in pieces that size.  Measured 2026-11-10 on an FT232R: 4 KB writes lost
    # lines at 750000 baud and up, 192-byte writes lost none.
    CfgKey(
        "tx_chunking",
        True,
        "bool",
        help="Hand a large send to the driver in 192-byte pieces.",
        hint="true (default) keeps large fast sends intact; false sends each whole.",
        applies="now",
    ),
    # Receive newline: how incoming device output is split into lines.
    # "auto" treats CR, LF, and CRLF all as line terminators (TeraTerm's
    # Receive=AUTO -- works for any device); cr/lf/crlf force a single
    # terminator for the rare device that sends a stray CR/LF as data.
    CfgKey(
        "eol_rx",
        "auto",
        "enum",
        choices=RX_NEWLINE_MODES,
        help="How device output is split into lines (set: {prefix}term.eol.rx).",
        hint="auto (CR, LF and CRLF all end a line), cr, lf, crlf. Default: auto",
        applies="now",
    ),
    CfgKey(
        "eol_markers",
        False,
        "bool",
        help=r"Show dim \r \n markers in serial output ({prefix}term.eol.markers).",
        hint="true, false. For tracking down line-ending problems.",
        applies="now",
    ),
    CfgKey(
        "send_bare_enter",
        False,
        "bool",
        help="Enter on an empty prompt sends a line ending ({prefix}term.send_bare_enter).",
        hint="true, false",
        applies="now",
    ),
    CfgKey(
        "cmd_delay_ms",
        0,
        "duration",
        min=0,
        help="Pause after each of the TUI's on-connect commands.",
        hint='ms, or a time ("1s"). 0 = no pause.',
        applies="connect",
    ),
    # A paste of several lines into the prompt sends them all, one after
    # another as if typed, this many ms apart (TeraTerm's paste, and its
    # PasteDelayPerLine default); off, only the first line lands.
    CfgKey(
        "multiline_paste",
        True,
        "bool",
        help="Pasting several lines into the prompt sends each one, as if typed.",
        hint="true, false. Off: only the first line lands. Escape stops a paste.",
        applies="now",
    ),
    CfgKey(
        "multiline_paste_delay_ms",
        10,
        "duration",
        min=0,
        help="Pause between the lines of a multi-line paste.",
        hint='ms, or a time ("50ms"). 0 = no pause. Default: 10 (TeraTerm\'s).',
        applies="now",
    ),
    # The TUI's Ctrl+C (nothing selected), Ctrl+D and Ctrl+Z (empty prompt)
    # and Escape (nothing running, empty prompt) go to the device, as in
    # any terminal.  false keeps them termapy's, for a device a stray
    # control byte would upset.
    CfgKey(
        "control_keys",
        True,
        "bool",
        help="Ctrl+C/D/Z and Esc go to the device when termapy has no use for them.",
        hint="true, false ({prefix}term.control_keys). Off: copy, delete, clear only.",
        applies="now",
    ),
    # Input echo of device commands sent to the wire (bare lines +
    # /term.send).  A separate session-only flag, echo_repl, governs echo
    # of REPL/slash commands (/cfg, /help, ...) -- it has no cfg key
    # because its default is per-host (see TerminalHost._init_flags).
    # (Device-side echo, where the device parrots your bytes, is a device
    # concern and not modeled here.)
    CfgKey(
        "echo",
        False,
        "bool",
        help="Show the lines you send to the device in the output ({prefix}term.echo).",
        hint="true, false",
        session_flag=True,
        applies="now",
    ),
    CfgKey(
        "echo_fmt",
        "[purple]$(CFG)> {cmd}[/]",
        "markup",
        help="Rich markup for a line shown by echo; {cmd} is the line sent.",
        hint="{cmd} is replaced. Example: [purple]> {cmd}[/]",
        preview=_preview_markup,
        applies="now",
    ),
    # Display
    CfgKey(
        "timestamps",
        False,
        "bool",
        help="Prefix each line with [HH:MM:SS.mmm] (toggle: {prefix}term.timestamps).",
        hint="true, false",
        applies="now",
    ),
    CfgKey(
        "line_no",
        False,
        "bool",
        help="Show line numbers in serial output (toggle: {prefix}term.line_no).",
        hint="true, false",
        session_flag=True,
        applies="now",
    ),
    CfgKey(
        "hex",
        False,
        "bool",
        help="Show received bytes as hex instead of text (toggle: {prefix}term.hex).",
        hint="true, false",
        session_flag=True,
        applies="now",
    ),
    CfgKey(
        "color",
        True,
        "bool",
        help="Color in the output, termapy's and the device's ({prefix}term.color).",
        hint="true, false",
        session_flag=True,
        applies="now",
    ),
    CfgKey(
        "output_level",
        DEFAULT_OUTPUT_LEVEL,
        "enum",
        choices=OUTPUT_LEVELS,
        help="How loud commands are ({prefix}term.output).",
        hint="silent, quiet, normal, verbose",
        session_flag=True,
        applies="now",
    ),
    CfgKey(
        "max_lines",
        10000,
        "int",
        min=1,
        help="Lines the output pane keeps; past this the oldest drop off.",
        hint="Positive integer. Default: 10000",
        needs=("ui_settings",),
        applies="start",
    ),
    CfgKey(
        "max_grep_lines",
        100,
        "int",
        min=1,
        help="Most lines {prefix}grep shows for one search.",
        hint="Positive integer. Default: 100",
        applies="now",
    ),
    # Device replies
    CfgKey(
        "protocol",
        "text",
        "enum",
        choices=PROTOCOLS,
        help="Wire format the device speaks; ndjson requests carry an id.",
        hint='"text" (default, lines as typed), "ndjson" (JSON lines, with ids).',
        applies="now",
    ),
    CfgKey(
        "ndjson_field_routing",
        None,
        "section",
        help="NDJSON field names; response_id is the request id's field.",
        hint="Keys response_id, error_field, event_field; change for other names.",
        applies=None,
    ),
    CfgKey(
        "ndjson_field_routing.response_id",
        "id",
        "str",
        help="NDJSON field of the id a request carries and its reply echoes.",
        hint="Default: id",
        applies="now",
    ),
    CfgKey(
        "ndjson_field_routing.error_field",
        "error",
        "str",
        help="NDJSON field name that marks a message as an error.",
        hint="Default: error",
        applies="now",
    ),
    CfgKey(
        "ndjson_field_routing.event_field",
        "event",
        "str",
        help="NDJSON field name that marks an unsolicited event.",
        hint="Default: event",
        applies="now",
    ),
    CfgKey(
        "request_mode",
        False,
        "bool",
        help="Every answer, from the device or termapy, comes as a JSON envelope.",
        hint="true, false. See {prefix}term.request.",
        applies="now",
    ),
    CfgKey(
        "request_err_pattern",
        r"(?i)^(ERROR|ERR|FAULT)\b",
        "regex",
        help="Regex that marks a request_mode reply as a device-side error.",
        hint="Match: success=false. Empty: off. {prefix}term.request on err=<re>",
        applies="now",
    ),
    # Half-duplex devices echo the command back before answering.  When on,
    # a request_mode response drops a leading line that matches the sent
    # command.  Off by default -- opt in per device, since a device that
    # doesn't echo could in theory emit a first line matching the command.
    CfgKey(
        "strip_device_echo",
        False,
        "bool",
        help="Drop a half-duplex device's echoed command from request_mode replies.",
        hint="true, false. On: a first reply line matching the command is dropped.",
        applies="now",
    ),
    CfgKey(
        "json_fmt",
        None,
        "section",
        help="How JSON shows on screen, termapy's and a device's.",
        hint="Keys highlight, indent. A pipe always gets one line per JSON value.",
        applies=None,
    ),
    CfgKey(
        "json_fmt.highlight",
        True,
        "bool",
        help="Highlight JSON on screen ({prefix}term.json_fmt.highlight).",
        hint="true, false. Shows only with color on ({prefix}term.color).",
        applies="now",
    ),
    CfgKey(
        "json_fmt.indent",
        2,
        "enum",
        choices=JSON_INDENTS,
        help="Spaces per level for JSON on screen ({prefix}term.json_fmt.indent).",
        hint="0 (one line), 2 or 4.",
        applies="now",
    ),
    # Device profile
    CfgKey(
        "profile_path",
        "",
        "path",
        help="Device profile loaded at every connect; empty = MCP's convention.",
        hint='Beside the config ("myrig.profile.json"), a full path, or empty.',
        applies="connect",
    ),
    CfgKey(
        "validate_typed_args",
        False,
        "bool",
        help="Check typed device commands against the profile before sending.",
        hint="true, false. Off: the device judges (raw access); on: as MCP does.",
        applies="now",
    ),
    CfgKey(
        "default_response_timeout_ms",
        1000,
        "duration",
        min=1,
        help="Reply wait for a profile command that sets no response.timeout_ms.",
        hint='ms, or a time ("2s"). Default: 1000. A command\'s own timeout wins.',
        applies="now",
    ),
    # Files
    CfgKey(
        "log_file",
        "",
        "path",
        help="The TUI's session log; empty = <config>.log in the config's folder.",
        hint="MCP logs to <config>.mcp.log beside it; the CLI keeps no log.",
        applies="load",
    ),
    CfgKey(
        "file_xfer_root",
        "",
        "path",
        help="Folder file transfers use; empty = the config's cap/ folder.",
        hint="Absolute path, or empty. Set: {prefix}xfer.root",
        applies="now",
    ),
    # Protocol tests
    CfgKey(
        "proto_frame_gap_ms",
        50,
        "duration",
        min=1,
        help="Silence that ends a binary frame in a protocol test.",
        hint='ms, or a time ("20ms"). At least 1ms. Default: 50',
        applies="now",
    ),
    CfgKey(
        "proto_results_template",
        "{name}_results.json",
        "str",
        help="File name for a protocol test's JSON results.",
        hint="Placeholders: {name}, {proto_name}, {datetime}, {date}, {time}",
        applies="now",
    ),
    # Startup and frontends
    CfgKey(
        "default_ui",
        "tui",
        "enum",
        choices=UI_MODES,
        help="Frontend to start in when no mode flag (--cli, --vt100) is given.",
        hint="tui, cli, vt100. Default: tui",
        applies="start",
    ),
    CfgKey(
        "quiet_start",
        True,
        "bool",
        help="Show only the connection and any problem at start; detail in the log.",
        hint="true, false. False also shows the load table and full connect line.",
        applies="connect",
    ),
    CfgKey(
        "vt100_hint",
        True,
        "bool",
        help="In --vt100 mode under VS Code, show a tip about captured keys.",
        hint="true, false. VS Code terminals capture some keys before the device.",
        applies="start",
    ),
    CfgKey(
        "vscode_file_types",
        VSCODE_FILE_TYPES,
        "patterns",
        help="In VS Code's terminal, open files with these names in VS Code.",
        hint='Name patterns, as ["*.py", "*.json"]. [] keeps the system apps.',
        needs=("gui_apps",),
        applies="now",
    ),
    CfgKey(
        "cmd_prefix",
        DEFAULT_CMD_PREFIX,
        "str",
        help="Starts a termapy command; any other line goes to the device.",
        hint="Default: /. Example: ! makes commands like !help",
        applies="now",
    ),
    CfgKey(
        "cli_prompt",
        "$(CFG)> ",
        "str",
        help="Prompt shown for input in CLI mode.",
        hint="Default: '$(CFG)> ', the config name. $(...) variables expand.",
        applies="now",
    ),
    CfgKey(
        "cli_completion",
        True,
        "bool",
        help="CLI tab completion, history auto-suggest and the help toolbar.",
        hint="true, false. Default: true",
        applies="now",
    ),
    # Buttons: the title bar's, Record next to the REPL prompt (toggles
    # /run.record), the pickers' Edit, then the custom buttons.
    CfgKey(
        "cfg_enabled",
        True,
        "bool",
        help="Show the Cfg button in the title bar.",
        hint="true, false",
        needs=("ui_settings",),
        applies="start",
    ),
    CfgKey(
        "run_enabled",
        True,
        "bool",
        help="Show the Run button in the title bar.",
        hint="true, false",
        needs=("ui_settings",),
        applies="start",
    ),
    CfgKey(
        "proto_enabled",
        True,
        "bool",
        help="Show the Proto button in the title bar.",
        hint="true, false",
        needs=("ui_settings",),
        applies="start",
    ),
    CfgKey(
        "record_enabled",
        True,
        "bool",
        help="Show the Record button by the prompt (toggles {prefix}run.record).",
        hint="true, false",
        needs=("ui_settings",),
        applies="start",
    ),
    CfgKey(
        "config_read_only",
        False,
        "bool",
        help="Grey out Edit, Rename and Delete in the cfg, run and proto pickers.",
        hint="true, false. {prefix}cfg still changes in-memory values.",
        needs=("ui_settings",),
        applies="now",
    ),
    CfgKey(
        "custom_buttons_side",
        "bottom",
        "enum",
        choices=CUSTOM_BUTTON_SIDES,
        help="Where custom buttons go: the bottom bar or a left or right column.",
        hint=f"{', '.join(CUSTOM_BUTTON_SIDES)}. A column scrolls when it holds more than fit.",
        needs=("ui_settings",),
        applies="now",
    ),
    CfgKey(
        "custom_buttons",
        [
            {
                "enabled": True,
                "name": "Info",
                "command": "{prefix}cfg.info",
                "tooltip": "Project info",
            },
            # The settings a newcomer changes most, each showing its value
            # (help: custom-buttons, "Showing a setting").  Off here; every
            # new config turns some on (config.STARTER_BUTTONS).
            {
                "enabled": False,
                "name": "Baud {value}",
                "command": "{prefix}port.baud_rate cycle",
                "tooltip": "Step to the next standard baud rate.",
            },
            {
                "enabled": False,
                "name": "EOL {value}",
                "command": "{prefix}term.eol cycle",
                "tooltip": "Step to the next line ending sent with each line.",
            },
            {
                "enabled": False,
                "name": "Echo {value}",
                "command": "{prefix}term.echo toggle",
                "tooltip": "Turn local echo of sent lines on or off.",
            },
            {
                "enabled": False,
                "name": "Color {value}",
                "command": "{prefix}term.color toggle",
                "tooltip": "Turn color in the output on or off.",
            },
        ],
        "list",
        help="Toolbar buttons of your own, each running a command.",
        hint="Each has: enabled, name, command, tooltip. See help: custom-buttons.",
        needs=("ui_settings",),
        applies="now",
    ),
)

# The fields of one custom button: help only, since they live inside a list
# and so have no path.
CUSTOM_BUTTON_FIELDS: tuple[CfgKey, ...] = (
    CfgKey(
        "enabled",
        False,
        "bool",
        help="Show this button on the toolbar.",
        hint="true, false",
        applies="now",
    ),
    CfgKey(
        "name",
        "",
        "str",
        help="Button label; {value} shows the setting its command changes.",
        hint="Short text.",
        applies="now",
    ),
    CfgKey(
        "command",
        "",
        "command",
        help="What a click runs: text for the device or a termapy command.",
        hint="One command; for several, a .run file the button runs.",
        applies="now",
    ),
    CfgKey(
        "tooltip",
        "",
        "str",
        help="Hover text for the button.",
        hint="Shown when the mouse rests on the button.",
        applies="now",
    ),
)


def _leaf(record: CfgKey) -> str:
    """A record's name without its section (``baud_rate`` for ``serial.baud_rate``)."""
    return record.path.rpartition(".")[2]


def _default_cfg_view() -> dict[str, Any]:
    """The defaults as a config holds them, nested by path: a new dict every call, the caller's to change."""
    cfg: dict[str, Any] = {}
    for record in CFG_KEYS:
        section, _, leaf = record.path.rpartition(".")
        if section:
            cfg[section][leaf] = copy.deepcopy(record.default)
        else:
            cfg[leaf] = {} if record.kind == "section" else copy.deepcopy(record.default)
    return cfg


def _read_only(value: Any) -> Any:
    """``value`` with every dict a read-only view and every list a tuple, all the way down."""
    if isinstance(value, dict):
        return MappingProxyType({key: _read_only(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_read_only(item) for item in value)
    return value


def _writable(value: Any) -> Any:
    """A changeable copy of a ``_read_only`` value: views become dicts and tuples lists, all the way down."""
    if isinstance(value, Mapping):
        return {key: _writable(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_writable(item) for item in value]
    return value


def _help_row(record: CfgKey) -> tuple:
    """A record as ``CFG_HELP`` holds it: help, hint, and a preview if it has one."""
    if record.preview is None:
        return (record.help, record.hint)
    return (record.help, record.hint, record.preview)


# The views.  Each key's name in the file is its leaf, so these are by leaf.
# DEFAULT_CFG is read-only at every depth (a section is a read-only view, the
# button list a tuple): every thread reads the one copy, so a write anywhere
# raises at once instead of changing the defaults for the whole process
# (registry defaults-untouched).  A config to change is default_cfg()'s copy.
DEFAULT_CFG: Mapping[str, Any] = _read_only(_default_cfg_view())
CFG_HELP: dict[str, tuple] = {
    _leaf(record): _help_row(record) for record in (*CFG_KEYS, *CUSTOM_BUTTON_FIELDS)
}
# Every key whose value is one of a fixed set: load warns on anything else,
# the config editor marks it red, and /cfg matches a typed value in any case
# (config.cfg_choice).
CFG_CHOICES: dict[str, Collection[object]] = {
    _leaf(record): record.choices for record in CFG_KEYS if record.kind == "enum"
}
# Keys termapy writes itself, never the user.
MANAGED_CFG_KEYS = frozenset(_leaf(record) for record in CFG_KEYS if record.managed)
# Keys that start a session flag of the same name.
SESSION_FLAG_KEYS = frozenset(_leaf(record) for record in CFG_KEYS if record.session_flag)

_RECORD_BY_PATH = {record.path: record for record in CFG_KEYS}
_BUTTON_FIELD_BY_NAME = {record.path: record for record in CUSTOM_BUTTON_FIELDS}


def default_cfg() -> dict:
    """The defaults as a new config to change: dicts and lists all the way down, none of them shared.

    ``DEFAULT_CFG`` is read-only at every depth, so this is the one way to a
    config built from the defaults (``{**default_cfg(), "echo": True}``).
    """
    return _default_cfg_view()


def cfg_key_paths() -> tuple[str, ...]:
    """Every config key as a dotted path, in ``CFG_KEYS`` order.

    A top-level key is its own path; a section adds a path per leaf after
    it (``serial``, then ``serial.port``, ``serial.baud_rate``, ...).  The
    custom buttons are a list, so their fields are not paths.  The one
    spelling of "a config key" for a declaration (``Command.cfg``), a
    reader (``cfg_value``) and the bool table (``config.BOOL_CFG_PATHS``).
    """
    return tuple(record.path for record in CFG_KEYS)


def cfg_key_path(name: str) -> str | None:
    """The path a typed name means, or ``None`` when it names no key.

    A known path is itself; a bare leaf of a nested key resolves when it
    is unique (``baud_rate`` -> ``serial.baud_rate``); anything else,
    including a leaf two dicts share, is ``None``.
    """
    paths = cfg_key_paths()
    if name in paths:
        return name
    matches = [path for path in paths if "." in path and path.rpartition(".")[2] == name]
    return matches[0] if len(matches) == 1 else None


def cfg_key(name: str) -> CfgKey | None:
    """The record a typed name means, or ``None`` when it names no key.

    A path or a unique leaf (``baud_rate``), as ``cfg_key_path`` reads
    them, or a custom button's field, which has no path.
    """
    path = cfg_key_path(name)
    return _RECORD_BY_PATH[path] if path is not None else _BUTTON_FIELD_BY_NAME.get(name)


def applies_text(applies: str) -> str:
    """A ``CFG_APPLIES`` moment as every page says it: ``now`` or ``at the next connect`` (``load``, ``start``)."""
    return "now" if applies == "now" else f"at the next {applies}"


def applies_line(name: str) -> str:
    """The one line on when a change to a key takes effect (``Takes effect: at the next connect``).

    ``/help <key>`` and the config editor's help panel both show it.
    ``""`` for a section, which has no moment of its own, and for a name
    that names no key.
    """
    record = cfg_key(name)
    if record is None or record.applies is None:
        return ""
    return f"Takes effect: {applies_text(record.applies)}"


def cfg_value(cfg: Mapping, path: str) -> Any:
    """``cfg``'s value at ``path``, or ``DEFAULT_CFG``'s when the config lacks it.

    The one reader of a config value with a default: the default is the
    table's, never a literal at the call site.  A path ``DEFAULT_CFG``
    has no entry for raises ``KeyError``: that is a typo in code, not a
    user's file, so it fails loud.
    """
    parts = path.split(".")
    default: Any = DEFAULT_CFG
    for part in parts:
        default = default[part]
    node: Any = cfg
    for part in parts:
        if not isinstance(node, Mapping) or part not in node:
            # A container default comes as a changeable copy, as default_cfg's
            # does: the caller gets a dict or list, never the table's view.
            return _writable(default)
        node = node[part]
    return node


def cfg_seconds(cfg: Mapping, path: str) -> float:
    """A ``duration`` key's value in seconds: the one reader of a time in a config.

    The key's name ends with its unit, so a number is in that unit
    (``"cmd_delay_ms": 50`` is 0.05) and text carries its own
    (``"cmd_delay_ms": "2s"`` is 2.0).  A value the load warned about (no
    unit in the text, below the row's ``min``) reads as the table's
    default, so a bad file neither crashes a reader nor waits for a time
    nobody wrote.

    Raises:
        KeyError: ``path`` is not a ``duration`` row: a typo in code.
    """
    from termapy.scripting import DURATION_UNITS, duration_seconds, name_unit

    record = cfg_key(path)
    unit = name_unit(path.rpartition(".")[2])
    if record is None or record.kind != "duration" or unit is None:
        raise KeyError(f"not a duration key: {path}")
    least = (record.min or 0) * DURATION_UNITS[unit]
    try:
        seconds = duration_seconds(cfg_value(cfg, path), unit)
    except ValueError:
        seconds = -1.0
    return seconds if seconds >= least else duration_seconds(record.default, unit)


def cfg_slot(cfg: Mapping, name: str) -> tuple[Mapping, str] | None:
    """Where a typed key sits in ``cfg``: the dict that holds it and its name there.

    A top-level key, the table's or one only the file has, is ``cfg``
    itself; a path or a unique leaf of a nested key is its section's dict
    (``baud_rate`` and ``serial.baud_rate`` both give ``cfg["serial"]``,
    ``indent`` and ``json_fmt.indent`` give ``cfg["json_fmt"]``).  The one answer for
    ``/cfg``, the session store and the TUI's confirm.

    Returns:
        ``(container, leaf)``, or None when ``cfg`` does not hold the key.
    """
    if name in cfg:
        return cfg, name
    path = cfg_key_path(name)
    if path is None or "." not in path:
        return None
    section, _, leaf = path.rpartition(".")
    container = cfg.get(section)
    if isinstance(container, Mapping) and leaf in container:
        return container, leaf
    return None


def cmd_prefix(cfg: Mapping) -> str:
    """Return ``cfg["cmd_prefix"]``, the table's default when the key is unset."""
    return cfg_value(cfg, "cmd_prefix")


def quiet_start(cfg: Mapping) -> bool:
    """True when the startup shows only the connection and any problem.

    ``cfg["quiet_start"]`` with the project default as fallback, read by
    everything the setting quiets (the load report, the connect line), so
    a cfg dict built without the key still behaves like a loaded one.
    """
    return bool(cfg_value(cfg, "quiet_start"))


SCRIPT_TEMPLATE = """\
# Untitled Script
# What this script does, in a line or two.  The first comment line is its
# title, shown beside the name by {prefix}run.list and the Run picker.
#
# Lines starting with # are comments
# Lines starting with {prefix} are REPL commands
# All other lines are sent to the serial device
#
# Example:
# {prefix}delay 500ms
# AT+INFO
"""

PROTO_TEMPLATE = """\
# Protocol Test Script
# Rename this file to something meaningful, e.g. read_registers.pro
#
# Settings (optional, at the top, before the first [[test]]):
#   timeout_ms = 1000      # default expect timeout
#   frame_gap_ms = 50      # silence gap to detect end of frame
#   strip_ansi = true      # strip ANSI escapes from responses
#   json_file = "{name}-{proto_name}-{datetime}.json"  # JSON result filename
# A time is a number of milliseconds, or text with its own unit ("2s").
#
# Each [[test]] section is one send/expect step:
#
# [[test]]
# name = "Read holding registers"
# send = "01 03 00 00 00 0A C5 CD"
# expect = "01 03 14 ** ** ** ** ** ** ** ** ** ** ** ** ** ** ** ** ** ** **"
#
# [[test]]
# name = "AT query"
# send = '"AT+VERSION?\\r"'
# expect = '"V1." ** ** "\\r"'
#
# Use ** for wildcard bytes (match anything).
# Use "quoted strings" for text with optional \\r \\n \\t escapes.
# Per-test settings: timeout_ms, setup, teardown, send_fmt, expect_fmt
#
timeout_ms = 1000
frame_gap_ms = 50

[[test]]
name = "Example step"
send = "01 02 03"
expect = "01 02 03"
# Inline format specs (optional, decode bytes into named columns):
# send_fmt = "Addr:H1 Cmd:H2 Data:H3"
# expect_fmt = "Addr:H1 Cmd:H2 Data:H3"
"""
