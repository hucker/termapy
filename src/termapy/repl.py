"""REPL engine for termapy - plugin-based command dispatch and scripting.

All commands (built-in and external) are plugins loaded as .py files.
Built-in plugins ship in termapy/builtins/. External plugins come from the
global and per-config ``plugin/`` folders, resolved by the engine itself
(``resolve_plugins``) on ``on_app_start`` / ``on_config_load`` so every
frontend sees the same set. The engine owns state (seq counters, echo,
etc.) and exposes it through PluginContext lambdas.
"""

import re
import textwrap
import threading
import time
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from io import TextIOWrapper
from pathlib import Path
from threading import Event
from types import MappingProxyType
from typing import NamedTuple

from termapy import diag_log, load_report
from termapy.converters import ConverterSpec
from termapy.defaults import (
    CFG_HELP,
    DEFAULT_CFG,
    SESSION_FLAG_KEYS,
    cfg_key_path,
    cfg_seconds,
    cfg_value,
    cmd_prefix,
    quiet_start,
)
from termapy.env_flags import TRUSTED_PLUGINS_ONLY
from termapy.folder_ops import path_pieces, stamped_path
from termapy.folders import (
    CAP,
    FOLDER_EXTS,
    FOLDER_NAMES,
    FOLDER_PATTERNS,
    PLUGIN,
    PROF,
    PROTO,
    RUN,
    SS,
    data_folder,
    default_file_name,
    discard_temporary,
    ensure_folder,
    file_suggestion,
    list_entries,
    prune_empty_folders,
    read_script_text,
    run_script_commands,
    run_script_path,
)
from termapy.help_dynamic import is_state_line
from termapy.idioms import idiom_for
from termapy.load_report import LoadReport, Record
from termapy.markup import escape_markup, json_markup, markup_to_plain
from termapy.matching import closest, did_you_mean
from termapy.plugins import (
    LEVEL_FLAGS,
    OUTPUT_LEVELS,
    BoundaryException,
    CapabilitySet,
    CmdResult,
    Command,
    DirectiveInfo,
    DirectiveResult,
    LifecycleHook,
    LoadResult,
    MissingCapability,
    PluginContext,
    PluginInfo,
    RecordView,
    TableView,
    TransformInfo,
    UsageError,
    builtins_dir,
    format_usage,
    load_plugins_from_dir,
)
from termapy.plugins.capabilities import (
    REQUIREMENT_HINTS,
    STATE_MESSAGES,
    refusal_text,
    requires_text,
    state_message,
    unavailable_text,
)
from termapy.plugins.command import (
    has_required_arg,
    interpolate_help,
    resolve_long_help,
    synopsis_pieces,
)
from termapy.plugins.loader import command_entries, plugin_files
from termapy.plugins.output_levels import RESULT_MIN_RANK
from termapy.plugins.params import parse_params
from termapy.plugins.registry import LiveMapping, LiveSequence, Registry, RegistryDraft
from termapy.plugins.views import ERROR_COLOR, Piece, counted, error_pieces
from termapy.port_allow import NETWORK_SCHEMES, url_scheme
from termapy.run_docstring import extract_docstring
from termapy.scripting import (
    SETTING_CYCLE,
    SETTING_TOGGLE,
    expand_template,
    format_duration,
    split_redirect,
    split_rest,
    strip_ansi,
    strip_leading_echo,
    value_text,
)
from termapy.symbols import session as symbols_session
from termapy.typed_lines import TypedLines

# Lifecycle events with CORE listeners (plugin resolution, then the symbol
# auto-load) that run before the plugin hooks: exactly the moments a config
# becomes current after the context is wired, which every frontend already
# fires.
_CORE_LIFECYCLE: frozenset[str] = frozenset({"on_app_start", "on_config_load"})

# A prefix-stripped line whose cursor is in the FIRST argument: the command
# token, whitespace, then the partial argument (possibly empty) running to
# the end.  ``complete_file_arg`` matches it from just past the prefix.
_FILE_ARG_RE = re.compile(r"(\S+)\s+(\S*)\Z")
# How often a wait for a device line checks for a script stop (Escape).
_EXPECT_STOP_POLL_S = 0.1

# Those plus app stop: the moments an empty data folder is dropped (the rule
# in ``folders``), so the folder is tidy when the user looks right after
# exiting.
_PRUNE_LIFECYCLE: frozenset[str] = _CORE_LIFECYCLE | {"on_app_stop"}

# Registry sources that resolution never drops: the bundled built-ins and
# the frontend's own hooks.  Everything else came from a folder and is
# rebuilt on every resolution.
_EXTERNAL_KEEP: frozenset[str] = frozenset({"built-in", "app"})


def _plugin_changes(
    before: dict[Path, tuple[str, int, int]], after: dict[Path, tuple[str, int, int]]
) -> list[tuple[Path, str, str]]:
    """Each plugin file that is new, changed or removed between two stamps: its path, layer and change."""
    changes: list[tuple[Path, str, str]] = []
    for path in sorted(before.keys() | after.keys(), key=lambda path: (path.name, str(path))):
        if path not in before:
            changes.append((path, after[path][0], "new"))
        elif path not in after:
            changes.append((path, before[path][0], "removed"))
        elif before[path] != after[path]:
            changes.append((path, after[path][0], "changed"))
    return changes


# A button label's placeholder for its setting's value (ReplEngine.setting_text),
# what it shows when the setting has none to give, and the mark after a label
# whose setting the session changed from the config file.
# The command whose typed text bypasses every transform (dispatch_full step 1).
RAW_COMMAND = "term.raw"
# The command a trailing ``> file`` or ``>> file`` on a typed line becomes
# (``ReplEngine._redirected``).
REDIRECT_COMMAND = "cap.out"

SETTING_VALUE = "{value}"
SETTING_NO_VALUE = "-"
SETTING_CHANGED = "*"


def shown_value(result: CmdResult | None) -> str:
    """What a setting button's ``{value}`` shows for its read (``ReplEngine.setting_read``).

    The value as a person reads it (``value_text``), or ``-`` when the
    button names no setting, the read fails (no port) or it gives no value.
    """
    if result is None or not result.success or result.value is None:
        return SETTING_NO_VALUE
    return value_text(result.value)


@dataclass(frozen=True)
class SettingTip:
    """What a setting button's tooltip says: its own text, the setting now, and what a click sets.

    The parts, not the words on screen: a frontend lays them out and
    styles them (the TUI's ``_setting_tooltip``).

    Attributes:
        tip: The button's own tooltip; ``""`` for none.
        now: The value as a person reads it, or the read's refusal
            (``Disconnected.``); ``""`` when the button shows no setting.
        refused: ``now`` is a refusal, not a value.
        unsaved: The session changed the setting from the config file.
        click: The value a click sets: a toggle's other value, or what a
            cycle's ``Command.peek`` answers; ``""`` when it is not known
            (a refusal, a value that is no switch).
    """

    tip: str
    now: str = ""
    refused: bool = False
    unsaved: bool = False
    click: str = ""


def setting_tip(
    tip: str,
    line: str,
    result: CmdResult | None,
    *,
    unsaved: bool = False,
    peeked: object = None,
) -> SettingTip:
    """A setting button's tooltip parts from its read: the value now and what a click sets.

    Args:
        tip: The button's own tooltip; ``""`` for none.
        line: The button's command, without its prefix.
        result: Its setting's read (``ReplEngine.setting_read``).
        unsaved: The session changed the setting from the config file.
        peeked: For a cycle, the value it sets (``ReplEngine.setting_peek``);
            None when not known.

    Returns:
        The parts; only ``tip`` when the button shows no setting.
    """
    if result is None:
        return SettingTip(tip)
    if not result.success:
        refusal = result.error.splitlines()[0] if result.error else SETTING_NO_VALUE
        return SettingTip(tip, now=refusal, refused=True)
    if line.split()[-1].lower() == SETTING_CYCLE:
        click = "" if peeked is None else value_text(peeked)
    else:
        flipped = _flipped(result.value)
        click = "" if flipped is None else value_text(flipped)
    return SettingTip(tip, now=shown_value(result), unsaved=unsaved, click=click)


# An action button's tooltip lists this many of a script's commands, so a
# long script takes a small part of the screen, then points at the file;
# and cuts a value at this many characters.
_TIP_SCRIPT_ROWS = 5
_TIP_VALUE_WIDTH = 60


@dataclass(frozen=True)
class TipRow:
    """One labeled line of an action button's tooltip, with the commands a ``/run`` value runs under it.

    Attributes:
        label: ``Click``, or a config key the command reads.
        value: The line a click runs, or the key's value; ``""`` for a key
            that is not set.
        script: The first commands of the ``.run`` file ``value`` runs.
        more: How many of its commands ``script`` leaves out.
        title: The script's title, its first comment line
            (``run_docstring.extract_docstring``); ``""`` for none.
        file: The script's file name, for a pointer to the rest.
    """

    label: str
    value: str
    script: tuple[str, ...] = ()
    more: int = 0
    title: str = ""
    file: str = ""


@dataclass(frozen=True)
class ActionTip:
    """What an action button's tooltip says: its own text, what a click runs, and the config that decides it.

    The parts, not the words on screen: a frontend lays them out
    (``ReplEngine.action_tip``, the TUI's ``_action_tooltip``).

    Attributes:
        tip: The button's own tooltip; ``""`` for none.
        rows: ``Click`` and the line, then each config key the command
            declares it reads (``Command.cfg``), with its value.
        safety: The command's safety tier when it is not ``safe``
            (``destructive``), else ``""``.
    """

    tip: str
    rows: tuple[TipRow, ...]
    safety: str = ""


def _tip_row(label: str, value: str, prefix: str, run_folder: Path) -> TipRow:
    """A tooltip row for ``value``, cut to fit, with the title and first commands of the script it runs."""
    shown = value if len(value) <= _TIP_VALUE_WIDTH else f"{value[: _TIP_VALUE_WIDTH - 3]}..."
    path = run_script_path(value, prefix, run_folder)
    commands = run_script_commands(value, prefix, run_folder)
    if path is None or not commands:
        return TipRow(label, shown)
    return TipRow(
        label,
        shown,
        script=tuple(commands[:_TIP_SCRIPT_ROWS]),
        more=max(0, len(commands) - _TIP_SCRIPT_ROWS),
        title=extract_docstring(path)[0],
        file=path.name,
    )


def _flipped(value: object) -> object | None:
    """The value a toggle sets from ``value``: the switch's other position, or None when it is no switch."""
    if isinstance(value, bool):
        return not value
    if isinstance(value, int) and value in (0, 1):
        return 1 - value
    return None


def _resolve_flag(raw: str, declared: Mapping[str, str]) -> str | None:
    """Resolve a raw flag token (``-t``, ``--table``) to its canonical name.

    Aliases in ``declared`` point at their canonical form as a string value;
    canonical entries have a description string as the value. Either way, the
    resolver follows one alias hop (no chaining) and returns the canonical
    flag name, or ``None`` if the raw token isn't a declared flag.
    """
    if raw not in declared:
        return None
    val = declared[raw]
    # Alias: value is another flag name (starts with '-' and exists in the dict).
    if val.startswith("-") and val in declared:
        return val
    return raw


def _parse_flags(
    args: str,
    declared: Mapping[str, str],
) -> tuple[str, set[str], str | None]:
    """Strip declared flags from ``args`` and return the normalized result.

    Tokenizes ``args`` on whitespace, extracts any token matching a declared
    flag (including aliases), and returns the remaining args joined with
    single spaces. Unknown ``-x`` / ``--xxx`` tokens produce an error.

    Tokens after a ``--`` separator are treated as literal and never parsed
    as flags. Equal-sign forms (``--foo=bar``) are not supported: every
    declared flag is boolean. This keeps the grammar trivial and matches
    every current use site.

    Args:
        args: Raw argument string after the command name.
        declared: ``Command.flags`` - maps flag names to descriptions
            (canonical) or to another flag name (alias).

    Returns:
        ``(remaining_args, active_flags, error)``. On success, ``error``
        is None and the set contains canonical flag names. On failure,
        ``error`` is a user-facing message and the other fields are empty.
    """
    if not declared:
        return args, set(), None

    tokens = args.split()
    remaining: list[str] = []
    active: set[str] = set()
    literal_rest = False
    for token in tokens:
        if literal_rest:
            remaining.append(token)
            continue
        if token == "--":
            literal_rest = True
            continue
        # Only tokens that *look* like flags participate in flag parsing.
        # Positional args like "file.txt" or "0x01" pass through unchanged.
        if token.startswith("-") and len(token) > 1 and not token[1].isdigit():
            canonical = _resolve_flag(token, declared)
            if canonical is None:
                # Typo path: suggest a near match from the declared set.
                candidates = sorted(declared.keys())
                hint = did_you_mean(closest(token, candidates, limit=1))
                return "", set(), f"Unknown flag: {token}{hint}"
            active.add(canonical)
            continue
        remaining.append(token)
    return " ".join(remaining), active, None


def _split_command_arg(plugin: PluginInfo | None, args: str) -> tuple[str, str]:
    """``args`` split where the command's command line begins: ``(its own text, the line)``.

    A command that takes a command line as its ``cmd=`` (a ``command`` param,
    rest) owns only the flags before it: ``--json`` or ``--quiet`` after
    ``cmd=`` belongs to the line it runs (registry
    ``command-arg-keeps-its-flags``).  Any other command keeps every flag.
    """
    if plugin is None:
        return args, ""
    for spec in plugin.params:
        if spec.rest and spec.type == "command" and not spec.positional:
            head, line = split_rest(args, spec.name)
            return (head, line) if line else (args, "")
    return args, ""


def _strip_level_flags(args: str) -> tuple[str, str | None]:
    """Strip universal level flags (``--silent`` etc.) from args.

    Level flags are accepted by every command, parsed by the dispatcher
    before per-command flag parsing.  Returns ``(remaining_args, level)``
    where ``level`` is the canonical name or None if no level flag was
    seen.  Conflicting level flags on the same call use the last-wins
    rule (matches argparse).  Without a level flag the text comes back
    as given: a device line's spacing is part of the line (indented code
    pasted into a device REPL), so only taking a flag out may re-space it.
    """
    if not args:
        return args, None
    tokens = args.split()
    if not any(token in LEVEL_FLAGS for token in tokens):
        return args, None
    remaining: list[str] = []
    level: str | None = None
    for token in tokens:
        if token in LEVEL_FLAGS:
            level = LEVEL_FLAGS[token]
        else:
            remaining.append(token)
    return " ".join(remaining), level


def _asks_for_dispatch(args: str, line: str) -> bool:
    """Whether a script's ``/run`` line asks for what only dispatch gives: ``--json``, a level flag or ``> file``.

    The runner runs a ``/run`` line itself, to hand the nested script its
    own writer, progress and verbose (``ReplEngine._BLOCKING_COMMANDS``),
    and that path knows none of these; a line that carries one goes through
    dispatch, as a capture's ``$(R) <- /run`` does, and the nested script
    still runs inline on the script's thread.
    """
    return (
        _strip_json_flag(args)[1]
        or _strip_level_flags(args)[1] is not None
        or split_redirect(line) is not None
    )


def _asks_silent(repl_cmd: str) -> bool:
    """Whether a REPL line asks to be silent, by the ``.silent`` suffix or the ``--silent`` flag.

    The two spellings mean the same everywhere, so the line's echo honors
    both, as dispatch does; a ``.json`` after the suffix (``.silent.json``)
    leaves it silent.  An empty line asks for nothing.
    """
    name, _, args = repl_cmd.strip().partition(" ")
    silent_name = name.lower().removesuffix(".json").endswith(".silent")
    return silent_name or _strip_level_flags(args)[1] == "silent"


def _strip_json_flag(args: str) -> tuple[str, bool]:
    """Strip the universal ``--json`` flag from args.

    Like the level flags, ``--json`` is accepted by every command and
    parsed by the dispatcher before per-command flag parsing.  It flips
    ``ctx._wants_data`` for the one call and renders the result as a JSON
    envelope instead of prose -- the terminal-side door to the same
    structured channel the MCP host reads.

    Returns:
        ``(remaining_args, wants_json)``.
    """
    if not args or "--json" not in args:
        return args, False
    # One token removed, the rest kept as typed: a re-join on single spaces
    # changed the spacing inside a device line.
    match = re.search(r"(^|\s)--json(?=\s|$)", args)
    if match is None:
        return args, False
    return (args[: match.start()] + args[match.end() :]).strip(), True


# Longest first paragraph a tooltip shows whole; past it the text is cut
# at a word with an ellipsis.  About four lines of an 80-column tooltip.
_EXCERPT_CHARS = 320


def _first_paragraph(text: str) -> str:
    """The first paragraph of a long help, for a tooltip; ``""`` for none.

    Green state lines go first (``help_dynamic``: about the session, not
    the command).  Prose written wrapped at 72 is joined into one line
    for the tooltip to wrap; a paragraph with an indented line (a list,
    an example) keeps its lines.  A paragraph past ``_EXCERPT_CHARS`` is
    cut at a word.
    """
    lines = [line for line in text.strip().splitlines() if not is_state_line(line)]
    paragraph = "\n".join(lines).strip().split("\n\n", 1)[0]
    if paragraph and not any(line[:1].isspace() for line in paragraph.splitlines()):
        paragraph = " ".join(line.strip() for line in paragraph.splitlines())
    if len(paragraph) > _EXCERPT_CHARS:
        paragraph = paragraph[:_EXCERPT_CHARS].rsplit(" ", 1)[0] + "..."
    return paragraph


class ScriptSetupError(Exception):
    """A script could not start its lines; the message is the reason a person reads."""


class ScriptRun(NamedTuple):
    """How a script run went: what ``ReplEngine.run_script`` answers (registry ``run-answers-for-its-lines``)."""

    # Its lines that failed, a nested script's included, a line a stop cut
    # short among them.
    failed: int
    # It ran to its last line: no stop, no script error, no Ctrl+C ended it.
    finished: bool
    # The commands it had to run, blank lines and comments not counted.
    total: int = 0
    # One record per line it reached, in order: line, cmd, success,
    # elapsed_s, error (ScriptCtx.record).
    lines: tuple[dict, ...] = ()
    # Every line that failed, a nested script's included, each with its
    # script's path: ``failed`` of them.
    failures: tuple[dict, ...] = ()
    # The profile's timing file; None when the run was not profiled.
    csv: Path | None = None

    def answer(self, path: Path, nested: bool = False) -> CmdResult:
        """What ``/run`` of ``path`` answers: the path as value, and how each line went as data.

        It fails with the count when a line failed, else with ``did not
        finish`` when it ended early.  A nested run's failed lines count
        toward the outer run already, so it fails only when it ended early
        with none: each failure counts once, however the nested ``/run``
        was reached (a line, or ``$(R) <- /run``).  The path is the full
        one in both, whatever the config's path was given as.  The data
        holds the count, whether it finished, the lines it ran and the
        failures (registry ``run-answers-for-its-lines``).  A profiled
        run's CSV is named in full too.
        """
        path = path.resolve()
        data = {
            "path": str(path),
            "failed": self.failed,
            "finished": self.finished,
            "total": self.total,
            "ran": len(self.lines),
            "csv": str(self.csv.resolve()) if self.csv else None,
            "lines": list(self.lines),
            "failures": list(self.failures),
        }
        if self.failed and not nested:
            noun = "line" if self.failed == 1 else "lines"
            return CmdResult.fail(
                msg=f"{path.name}: {self.failed} {noun} failed", value=path, data=data
            )
        if not self.failed and not self.finished:
            return CmdResult.fail(msg=f"{path.name} did not finish", value=path, data=data)
        return CmdResult.ok(value=path, data=data)


@dataclass
class ScriptCtx:
    """Shared state for script execution."""

    w: Callable
    dispatch_fn: Callable | None
    prefix: str
    profile: bool
    verbose: bool
    progress: Callable | None
    on_nest: Callable | None
    temporary: bool = False
    lines: list = field(default_factory=list)
    # Each of ``lines``' line number in the file, counted from 1.
    line_numbers: list = field(default_factory=list)
    step: int = 0
    total: int = 0
    # One record per line run, what the run's data lists (ScriptRun.lines).
    records: list = field(default_factory=list)
    prof_fh: TextIOWrapper | None = None
    script_t0: float = 0.0
    prof_name: str = ""
    prof_path: Path | None = None

    def record(self, line: int, cmd: str, result: CmdResult) -> None:
        """Keep how line ``line``, ``cmd`` as written, went; show its time verbose and write its CSV row profiled."""
        elapsed = round(result.elapsed_s, 6)
        self.records.append(
            {
                "line": line,
                "cmd": cmd,
                "success": result.success,
                "elapsed_s": elapsed,
                "error": None if result.success else result.error,
            }
        )
        label = cmd if len(cmd) <= 60 else cmd[:57] + "..."
        if self.verbose:
            self.w(f"[{self.step}/{self.total}] {label} ({format_duration(elapsed)})")
        if self.profile and self.prof_fh:
            # Raw seconds -- the .prof file is a data format, not display.
            self.prof_fh.write(f"{elapsed:.6f},{label}\n")

    def finish(self, script_name: str) -> None:
        """Display summary after successful script completion."""
        if self.verbose:
            elapsed = time.perf_counter() - self.script_t0
            self.w(f"Script {script_name} done ({format_duration(elapsed)})")
        if self.profile and self.records and self.prof_fh and self.prof_path:
            total_t = sum(record["elapsed_s"] for record in self.records)
            self.prof_fh.flush()
            for line in self.prof_path.read_text(encoding="utf-8").splitlines():
                self.w(line)
            self.w(
                f"── {format_duration(total_t)} total "
                f"({len(self.records)} commands) -> {self.prof_name} ──"
            )


class ReplEngine:
    """Plugin-based REPL command engine."""

    def __init__(
        self,
        cfg: dict,
        config_path: str,
        write: Callable,
        *,
        trusted_only: bool = TRUSTED_PLUGINS_ONLY,
        global_root: Path | None = None,
    ) -> None:
        """Initialize the REPL engine with config and plugin loading.

        Args:
            cfg: Config dict (owned by the engine, wrapped in MappingProxyType).
            config_path: Path to the JSON config file on disk.
            write: Callback for output - write(text, color="dim").
            trusted_only: Resolve built-in plugins only; the global and
                per-config folders are never read.  Defaults to the frozen
                ``TERMAPY_TRUSTED_PLUGINS_ONLY`` policy; a test passes it
                explicitly instead of touching the environment.
            global_root: Folder whose ``plugin/`` child is the global layer.
                None (production) resolves ``config.cfg_dir()`` at each
                resolution, so a ``--cfg-dir`` set after import is honored.
                A test passes a temp folder: ``cfg_dir()`` falls back to
                ``./termapy_cfg``, and the checkout has a real one.
        """
        self._cfg_data = cfg
        self.cfg = MappingProxyType(self._cfg_data)
        self.config_path = config_path
        self.write = write  # write(text, color="dim") callback
        # Whether JSON goes to a screen a person reads (the TUI, a CLI at a
        # terminal), where json_fmt.indent and json_fmt.highlight lay it out.  The
        # host says so; a pipe and MCP keep one line per JSON value.
        self.screen_json = False
        # Prototype families that have said so this session (_note_prototype).
        self._prototypes_noted: set[str] = set()
        # True while read_state runs: dispatch keeps the view, prints no
        # failure and says no prototype note; a nested read is refused.
        self._reading_state = False
        self.trusted_only = trusted_only
        self.global_root = global_root
        self._trusted_notice_shown = False
        # Each plugin file the last load executed: its layer, modification
        # time and size.  None until the first load (reload_changed_plugins).
        self._plugin_stamps: dict[Path, tuple[str, int, int]] | None = None
        # The stamps /plugin.reload compares with: the config load's, then
        # its own last call's (its CHANGE column).
        self._listed_stamps: dict[Path, tuple[str, int, int]] | None = None
        self._reload_lock = threading.Lock()
        # What a reload printed at the start of a line that answers with a
        # JSON envelope: the envelope carries it in output_lines.
        self._held_reload_lines: list[str] = []
        self._script_depth: int = 0
        # Set by a frontend while it sends a paste line by line (in_sequence).
        self.pasting = False
        # Plugin handlers currently on the stack.  >0 inside a nested
        # engine dispatch (bare_sub / space-form redirect, a handler's
        # ctx.internal.dispatch, a /run script's lines).
        self._handler_depth: int = 0
        # Handlers on the stack collecting a JSON envelope.  An envelope
        # belongs to the outermost command that asked for one, so a dispatch
        # inside an open one suppresses its own; inside a command that asked
        # for none (a /run script's line) its --json answers (review
        # 2026-11-26, F22).  dispatch_to zeroes it: its line answers as typed.
        self._open_envelopes: int = 0
        self._script_stack: list[str] = []  # stack of script names
        # Lines that failed since the outermost script started, a nested
        # script's included, one record each: what run_script answers
        # (registry run-answers-for-its-lines).
        self._failures: list[dict] = []
        # The last id a JSON-mode request carried (registry json-mode-ids).
        self._request_id = 0
        self._request_id_lock = threading.Lock()
        self._script_stop = Event()
        self._max_script_depth: int = 5
        # Thread id of the run in progress, or None when idle.  A script is
        # a single-threaded sequence over ONE device and ONE shared
        # PluginContext, so a second outermost run is refused rather than
        # interleaved -- see start_script.  Nesting is allowed because a
        # nested /run executes inline on this same thread.
        self._script_owner: int | None = None
        # echo_repl is forced off for the duration of the outermost
        # script (see start_script / _script_session) and the user's
        # interactive value restored on exit; this holds that value.
        self._echo_repl_before_script: bool = False
        # Expect watcher - predicate set by wait_for_match(), checked by feed_lines()
        self._expect_predicate: Callable[[str], bool] | None = None
        self._expect_event = Event()
        self._expect_matched_line: str = ""
        # Ring buffer of recent serial lines (ANSI-stripped), so a reply that
        # lands before /expect starts is still found.  feed_lines() appends
        # every line; a match CONSUMES the buffer through the matched line
        # (pexpect semantics), so the next expect waits for new output
        # instead of re-matching the old reply.
        from collections import deque

        self._recent_lines: deque[str] = deque(maxlen=100)
        # Lines fed since the engine started, so the newest buffered line is
        # number _received_count.  Every removal takes lines from the front or
        # all of them, so the buffer is always the newest lines, numbered
        # through _received_count: a caller that has reported lines up to a
        # number is answered by drain_recent_lines(after=) without them.
        self._received_count = 0
        # One lock over the buffer and the predicate.  feed_lines() runs on
        # the reader thread (CLI, MCP) or main (TUI) while the waiters run on
        # a worker; every scan-then-consume and read-then-clear is one step
        # under it, or a line arriving in between is lost or matched twice.
        self._expect_lock = threading.Lock()
        # The seq counters' read-modify-write, one step under this lock: every
        # command expands its line on the thread it runs on, so two {seq1+}
        # at once would otherwise lose an increment (registry
        # seq-expansion-atomic).
        self._seq_lock = threading.Lock()

        # Plugin context - set by app.py after mount via set_context()
        # Bootstrap with a minimal IOHandle wired to the constructor's
        # write callable; the host replaces this whole ctx via
        # ``set_context()`` once it builds the real one.
        from termapy.plugins.handles.io import IOHandle

        self.ctx = PluginContext(io=IOHandle(_write=write))

        # Everything registered -- commands, transforms, directives,
        # lifecycle hooks, folder-loaded converters -- as one value,
        # published whole (registry ``registry-published-whole``): a writer
        # builds a draft under the lock and assigns the result once, so a
        # reader on any thread sees one registry, never part of two, and
        # takes no lock.  ``commands``, ``directives`` and ``converters`` are
        # live read-only views for what outlives a config switch (a plugin
        # context); the built-in converters are not here but in their own
        # registries, which /sym.import and /dev.import consult too.
        self._registry = Registry()
        self._registry_lock = threading.RLock()
        self.commands = LiveMapping(lambda: self._registry.commands)
        self.directives = LiveSequence(lambda: self._registry.directives)
        self.converters = LiveSequence(lambda: self._registry.converters)

        # Config change callback (set by app.py)
        self._after_cfg = None  # callback: (key, new_val) -> None (post-apply refresh)

        # Post-dispatch observers - fired with (line, result) after every
        # dispatch() call, including failed dispatches.  Consumers:
        # /run.record (captures successful lines to a .run file) and
        # any future audit / repeat-last / event-stream feature.
        # Observer exceptions are caught so a buggy subscriber can't
        # break dispatch.
        self._post_dispatch_observers: list[Callable[[str, CmdResult], None]] = []

        # The lines typed at the prompt, per config, for /run.last.  Not an
        # observer: those see every outermost line, a script's included,
        # and only the frontend knows a line was typed
        # (TerminalHost._dispatch_typed feeds it).  Survives a config
        # switch, as the engine does.
        self.typed_lines = TypedLines()

        # What the last config load put in the session (fire_lifecycle).
        self.load_report = LoadReport()
        # Where an envelope goes when the host keeps stdout for envelopes alone
        # (a --json one-shot): one document, and whether it is Rich markup
        # (highlighted at a terminal); None prints it as any result is printed.
        self.envelope_writer: Callable[[str, bool], None] | None = None
        # Whether the last device request's bytes went out: a one-shot's exit
        # code follows that, whatever the device answered (review E11).
        self.request_sent = False

        # Load built-in plugins from termapy/builtins/
        self._load_builtins()

    def _load_builtins(self) -> None:
        """Load the built-in command plugins from the builtins/ package directory, published at once."""
        result = load_plugins_from_dir(builtins_dir(), "built-in")
        with self._editing_registry() as draft:
            for info in result.plugins:
                draft.commands[info.name] = info
            draft.transforms.extend(result.transforms)
            draft.directives.extend(result.directives)
            draft.lifecycle_hooks.extend(result.lifecycle_hooks)

    # -- Expect / pattern matching ---------------------------------------------

    def wait_for_match(
        self,
        predicate: Callable[[str], bool],
        timeout: float = 5.0,
    ) -> str | None:
        """Block until a serial line matches predicate or timeout expires.

        Must be called from a background thread. Serial data continues
        to display normally - feed_lines() checks the predicate as lines
        arrive.

        Lines that arrived before the call are scanned first, so a reply
        that beat ``/expect`` to the buffer still matches.  A match
        consumes the buffer through the matched line: a second expect for
        the same text waits for a NEW line rather than returning this one
        again, and lines that arrived after the match stay for it.  The
        scan and the predicate install happen under ``_expect_lock``, so
        a line cannot slip between them.

        Args:
            predicate: Callable that takes a stripped line and returns True
                on match.
            timeout: Seconds to wait before giving up.

        Returns:
            The matched line, or None on timeout.
        """
        with self._expect_lock:
            self._expect_event.clear()
            self._expect_matched_line = ""
            for index, line in enumerate(self._recent_lines):
                if predicate(line):
                    for _ in range(index + 1):
                        self._recent_lines.popleft()
                    return line
            self._expect_predicate = predicate
        try:
            # Inside a script, Escape must end the wait now, not when the
            # timeout runs out; outside one a stale stop is not this wait's.
            deadline = time.monotonic() + timeout
            while not self._expect_event.wait(
                timeout=min(_EXPECT_STOP_POLL_S, max(0.0, deadline - time.monotonic()))
            ):
                if time.monotonic() >= deadline:
                    break
                if self.in_script and self._script_stop.is_set():
                    break
        finally:
            with self._expect_lock:
                self._expect_predicate = None
        # Read after the predicate is gone: a match that landed between the
        # wait's timeout and the clear above still counts.
        if self._expect_event.is_set():
            return self._expect_matched_line
        return None

    def _take_recent_lines(
        self, stop: re.Pattern[str] | None = None, *, keep_stop: bool = False
    ) -> tuple[list[str], bool]:
        """Remove and return buffered lines, up to a line matching ``stop``.

        One step under ``_expect_lock``: a line the reader appends meanwhile
        is either taken or left in place, never lost between a snapshot and
        a clear.  The ``stop`` line itself is consumed, and returned last
        only with ``keep_stop``; the lines after it stay buffered for the
        next reader.

        Returns:
            ``(lines, stopped)`` -- ``stopped`` is True when a ``stop`` line
            was found.
        """
        taken: list[str] = []
        with self._expect_lock:
            while self._recent_lines:
                line = self._recent_lines.popleft()
                if stop is not None and stop.search(line):
                    if keep_stop:
                        taken.append(line)
                    return taken, True
                taken.append(line)
        return taken, False

    def take_recent_lines(self, until: re.Pattern[str] | None = None) -> tuple[list[str], bool]:
        """Remove and return the lines received so far, through the first that matches ``until``.

        For a caller that collects lines as they arrive and keeps the one
        that ends them (``/port.reset.*`` and its ready line).  The lines
        after the match stay buffered.

        Returns:
            ``(lines, matched)`` -- ``matched`` is True when a line matched
            ``until``; that line is the last of ``lines``.
        """
        return self._take_recent_lines(until, keep_stop=True)

    def next_request_id(self) -> int:
        """A new id for a JSON-mode request, one more than the session's last (registry ``json-mode-ids``)."""
        with self._request_id_lock:
            self._request_id += 1
            return self._request_id

    @property
    def received_count(self) -> int:
        """The number of the newest line fed, counting from 1 since the engine started; 0 before any."""
        return self._received_count

    def drain_recent_lines(self, after: int = 0) -> list[str]:
        """Empty the recent-lines buffer and return the lines numbered above ``after``.

        Callers (the MCP host's profile request/response) drain before
        sending so the next wait starts from a clean slate, and report
        what was waiting as async events instead of parsing it as the
        reply.

        Args:
            after: The ``received_count`` the caller has already reported
                through.  Those lines are emptied but not returned, so a line
                the MCP host reported between calls is not reported again by
                the drain (bring-up finding 4).
        """
        with self._expect_lock:
            first = self._received_count - len(self._recent_lines) + 1
            lines = list(self._recent_lines)
            self._recent_lines.clear()
        return lines[max(0, after - first + 1) :]

    def clear_recent_lines(self) -> None:
        """Forget every buffered line: what came before cannot answer an ``/expect`` after.

        A script's start, a disconnect and a config load each call it
        (registries ``script-start-one-way``, ``config-load-deterministic``).
        """
        with self._expect_lock:
            self._recent_lines.clear()

    def wait_for_lines(
        self,
        timeout: float,
        *,
        terminator: str = "",
        idle_gap: float = 0.1,
    ) -> list[str]:
        """Collect serial lines until terminator, idle gap, or timeout.

        For multi-line profile responses (``response.format == "lines"``).
        Lines that arrive after this call starts are accumulated; if
        ``terminator`` is a non-empty regex, collection stops on the
        first matching line (the terminator line is NOT included).
        Otherwise collection stops when no new line arrives for
        ``idle_gap`` seconds, or when ``timeout`` elapses overall.  Lines
        that arrived after the terminator stay buffered, so the caller's
        next drain archives them instead of losing them.

        Drains and returns whatever was already in the recent-lines
        buffer first -- callers that want a clean slate should call
        ``drain_recent_lines()`` before sending and archive those
        lines elsewhere (see MCPHost._archive_stale_lines).

        Must be called from a background thread (same constraint as
        ``wait_for_match``).

        Args:
            timeout: Hard deadline in seconds.
            terminator: Optional regex; first matching line ends collection.
            idle_gap: Seconds without new lines before stopping (when no
                terminator matches).  Smaller = snappier but riskier on
                slow devices.  Default 100ms.

        Returns:
            List of lines collected (excluding the terminator line, if any).
        """
        term_re = None
        if terminator:
            try:
                term_re = re.compile(terminator)
            except re.error:
                term_re = None

        # Pull anything already buffered; this is the "drain" half.
        collected, stopped = self._take_recent_lines(term_re)
        if stopped:
            return collected

        deadline = time.monotonic() + timeout
        last_arrival = time.monotonic()
        while time.monotonic() < deadline:
            new_lines, stopped = self._take_recent_lines(term_re)
            collected.extend(new_lines)
            if stopped:
                return collected
            if new_lines:
                last_arrival = time.monotonic()
            elif collected and (time.monotonic() - last_arrival) >= idle_gap:
                # Idle: nothing new for idle_gap seconds AND we have content.
                # No-content idle still waits the full timeout so slow
                # devices get a chance to start replying.
                return collected
            else:
                time.sleep(0.01)
        return collected

    def _render_view(self, result: CmdResult, call_level: str | None) -> CmdResult:
        """Print a result's view unless the caller wants data; strip it either way.

        The prose form of a typed answer (``CmdResult.view``: a
        ``views.TableView`` for a list, a ``views.RecordView`` for a
        status page) is printed here, once, on the result channel, so
        ``--quiet`` keeps the answer and only ``--silent`` hides it -- never
        by the handler (registries ``list-one-format``,
        ``record-one-format``, ``view-is-the-answer``).  A caller
        that wants data (an MCP session, or a dispatch nested inside a
        ``--json`` call, which sets ``ctx._wants_data``) gets the records
        alone.  Because the view is stripped, a forwarded command's table
        is printed by the inner dispatch and not again by the outer one.

        Args:
            result: The finished result.
            call_level: A per-call ``.silent`` / ``.quiet`` to re-apply;
                dispatch's finally has already restored the session level.

        Returns:
            ``result`` without its view.
        """
        view = result.view
        if view is None:
            return result
        if not self.ctx._wants_data:
            saved_level = self.ctx._call_level
            if call_level is not None:
                self.ctx._call_level = call_level
            try:
                if isinstance(view, RecordView):
                    # Cyan labels: markup, every value already escaped; a
                    # drawing's pieces keep their links (/cfg.info's tree).
                    for line in view.segment_lines():
                        if isinstance(line, str):
                            self.ctx.io.result_markup(line)
                        else:
                            self.ctx.io.result_markup_segments(line)
                else:
                    # Pieces with their links: the TUI makes them
                    # clickable, every other frontend prints the joined
                    # text (registry links-are-data), fitted to the
                    # frontend's width (registry table-fits-the-frontend).
                    for segments, color in view.segment_lines(
                        self.ctx.io.width(), clickable=self.ctx.io.can_click()
                    ):
                        self.ctx.io.result_segments(segments, color)
            finally:
                self.ctx._call_level = saved_level
        return replace(result, view=None)

    @contextmanager
    def _io_redirected(
        self, write: Callable[..., None], write_markup: Callable[[str], None]
    ) -> Generator[None]:
        """Route the IO primitives to ``write`` and ``write_markup`` for one handler run.

        The frontend's segments writer is withheld as well, so a line built
        from clickable pieces (a help row, a table row) falls back to the two
        primitives and lands where they do.  Found 2026-11-21: in the TUI,
        ``/help --json`` printed its rows beside the envelope and listed only
        the section headers in ``output_lines``, because the rows went through
        ``_write_segments``, which the swap left alone (registry
        ``envelope-is-the-whole-answer``).  The engine's own writer goes
        with them: what it prints while the handler runs (a failed line's
        red line, a script's own lines) is the handler's answer too.  Found
        2026-12-16: ``/run s --json`` printed a failed line's error beside
        the envelope.
        """
        io = self.ctx.io
        saved = (io._write, io._write_markup, io._write_segments, self.write)
        io._write, io._write_markup, io._write_segments, self.write = (
            write,
            write_markup,
            None,
            write,
        )
        try:
            yield
        finally:
            io._write, io._write_markup, io._write_segments, self.write = saved

    def _redirected(self, repl_cmd: str) -> str:
        """``repl_cmd`` with a trailing ``> file`` or ``>> file`` made its ``/cap.out``.

        ``/term.info --json > info.json`` becomes
        ``cap.out info.json mode=new cmd=/term.info --json``.  A command that
        takes its text as written keeps a ``>`` in it (``/term.send ls > out.txt``
        is a line for a device's shell), and a line with no redirect comes back
        as it was.
        """
        if self.command_has_raw_args(repl_cmd):
            return repl_cmd
        redirect = split_redirect(repl_cmd)
        if redirect is None:
            return repl_cmd
        line, append, file_name = redirect
        mode = "append" if append else "new"
        return f"{REDIRECT_COMMAND} {file_name} mode={mode} cmd={self.prefix}{line}"

    def dispatch_to(
        self, line: str, write: Callable[[str], None], level: str | None = None
    ) -> CmdResult:
        """Run a command line as if typed at the prompt, each line it prints handed to ``write``.

        ``/cap.out``'s door, and so the ``> file`` and ``>> file`` door.  The line
        answers as it would typed: its own ``--json`` prints its envelope though
        it runs inside another command, a person's view rather than an agent's
        data under MCP, and JSON is laid out as for a file, one line per value.
        It runs at its own level, else ``level``, else the session's, so the
        caller's ``--silent`` quiets only its own reply.  The lines arrive when
        it is done, as plain text, markup flattened, laid out as a terminal
        shows them less termapy's two-space gutter: a frontend gives a plain
        line the gutter and a markup line carries it in its text, so a page's
        rows come flush and a help page keeps its indents.  A failure is not
        printed: the caller answers with it (registry ``failure-reported-once``).

        Args:
            line: The command line, prefix included.
            write: Takes each line the command prints.
            level: The level the line runs at when it names none; None for
                the session's.

        Returns:
            The command's result.
        """

        printed: list[str] = []

        def _plain(text: str, color: str | None = None) -> None:
            printed.append(textwrap.indent(str(text), "  "))

        def _marked(text: str) -> None:
            printed.append(markup_to_plain(str(text)))

        ctx = self.ctx
        saved = (self._open_envelopes, self.screen_json, ctx._wants_data, ctx._call_level)
        self._open_envelopes = 0
        self.screen_json = False
        ctx._wants_data = False
        ctx._call_level = level
        try:
            with self._io_redirected(_plain, _marked):
                result = self.dispatch(line.removeprefix(self.prefix), report=False)
        finally:
            self._open_envelopes, self.screen_json, ctx._wants_data, ctx._call_level = saved
        if printed:
            for row in textwrap.dedent("\n".join(printed)).split("\n"):
                write(row)
        return result

    def _flag_names_subcommand(self, name: str, args: str, plugin: PluginInfo) -> str:
        """The error for a ``--word`` that names a subcommand, ``<name>.<word>``; ``""`` for none.

        termapy spells an operation as a subcommand, never a flag, so
        ``/demo --force`` is ``/demo.force`` typed the other way, and a
        retired flag points at what replaced it (registry
        ``flag-names-subcommand``).  Only a token the command did not declare
        reaches here; a command that takes its text as written keeps it.
        """
        if plugin.raw_args:
            return ""
        for token in args.split():
            if token.startswith("--") and len(token) > 2:
                subcommand = f"{name}.{token[2:]}"
                if subcommand in self.commands:
                    return f"Unknown flag: {token}{did_you_mean([subcommand], prefix=self.prefix)}"
        return ""

    def capture(self, line: str) -> tuple[CmdResult, str]:
        """Run a termapy line for ``$(X) <- line``: its result, and the text the variable keeps.

        Registry ``capture-reads-the-flag``: with ``--json`` the line keeps its
        envelope, one line; without, it runs at quiet, unless it names a level,
        and keeps its value as a person reads it (``value_text``), or, when it
        has none, what it printed: a status page whose facts have no one that
        leads.  The line runs through ``dispatch_to``, as a ``> file`` line does,
        and a trailing ``> file`` or ``>> file`` on it is read first, as at the
        prompt: the output goes to the file and the variable keeps the
        redirect's answer, the file's path (registry ``redirect-is-cap-out``).
        A failed line keeps nothing, except with ``--json``: its envelope says
        how it failed, which is what an agent or a check reads next.

        Args:
            line: The command line, prefix included, as written (``/var.capture``
                takes its text as written, so no transform has run on it).

        Returns:
            The command's result, and the text; on a failure, the envelope
            with ``--json``, else ``""``.
        """
        line = f"{self.prefix}{self._redirected(line.removeprefix(self.prefix).strip())}"
        wants_json = self._line_wants_json(line)
        lines: list[str] = []
        result = self.dispatch_to(line, lines.append, level=None if wants_json else "quiet")
        if wants_json or (result.success and result.value is None):
            return result, "\n".join(lines)
        if not result.success:
            return result, ""
        return result, value_text(result.value)

    def _emit_json_envelope(
        self,
        cmd_text: str,
        result: CmdResult,
        output_lines: list[str],
        *,
        call_level: str | None = None,
    ) -> None:
        """Render the one JSON envelope shape to the terminal.

        The single dialect, ``CmdResult.envelope``: ``cmd, success, error,
        value, data, output_lines, elapsed_s`` -- used by dispatch's finisher for
        termapy commands AND by request mode for bare device exchanges,
        so the session speaks one language regardless of which side of
        the device boundary answered.  (The MCP response adds the two
        host-collected keys on top; they have no collector here.)

        Emitted on the result channel (quiet+), so ``--silent`` still
        silences it.  ``call_level`` re-applies a per-call override that
        dispatch's finally may already have restored.

        Args:
            cmd_text: The command as the user issued it (prefix included
                for termapy commands, bare for device commands).
            result: The finished CmdResult.
            output_lines: Prose captured during the dispatch (empty for
                device exchanges and converted commands).
            call_level: Optional per-call output level to re-apply
                around the emission.
        """
        # A reload at the start of this line printed into the envelope.
        held, self._held_reload_lines = self._held_reload_lines, []
        envelope = result.envelope(cmd_text, [*held, *output_lines])
        saved_emit_level = self.ctx._call_level
        if call_level is not None:
            self.ctx._call_level = call_level
        try:
            if self.envelope_writer is None:
                self._write_json(envelope, result=True)
            elif self.ctx.io._shows(RESULT_MIN_RANK):
                # The host keeps stdout for envelopes alone, at the result
                # channel's level (review 2026-11-26, E11): one line each into
                # a pipe or a file, for a program reading it line by line;
                # laid out by json_fmt at a terminal, where a person reads it.
                indent, highlight = self.json_layout()
                spaces = indent or None
                if highlight:
                    self.envelope_writer(json_markup(envelope, indent=spaces), True)
                else:
                    import json as _json

                    self.envelope_writer(_json.dumps(envelope, default=str, indent=spaces), False)
        finally:
            self.ctx._call_level = saved_emit_level

    def json_layout(self) -> tuple[int, bool]:
        """How JSON shows here: ``(indent, highlight)``, one plain line where no person reads it.

        On a screen (``screen_json``) the indent is ``json_fmt.indent`` and the
        highlight ``json_fmt.highlight`` with color on; in a pipe, a file or MCP,
        and for a caller that wants data (``--json``, whose ``output_lines``
        keep a reply as it came), it is ``(0, False)``.  The one answer
        wherever JSON shows: termapy's envelopes, a device's JSON line in the
        TUI and the CLI, and a command printing a reply
        (``ctx.internal.json_layout``), so no handler asks who is reading.
        """
        if not self.screen_json or self.ctx._wants_data:
            return 0, False
        color_on = self.ctx.ns("flags").get("color", True)
        highlight = bool(color_on and cfg_value(self.cfg, "json_fmt.highlight"))
        return cfg_value(self.cfg, "json_fmt.indent"), highlight

    def _write_json(self, data: object, *, result: bool, indent: bool = True) -> None:
        """Print ``data`` as JSON, laid out by ``json_fmt.indent`` and ``json_fmt.highlight`` on a screen.

        On a screen a person reads (``screen_json``) it is indented by
        ``json_fmt.indent`` spaces per level (0 is one line) and highlighted
        when ``json_fmt.highlight`` is on.  Anywhere else -- a pipe, a file --
        it is one line per value, for a program reading stdout line by
        line.  ``indent=False`` keeps a one-key echo on one line.

        Args:
            data: The JSON-shaped value.
            result: The result channel (quiet+, the answer envelope);
                otherwise the output channel (normal+, the request echo).
            indent: Whether ``json_fmt.indent`` applies.
        """
        import json as _json

        layout_indent, highlight = self.json_layout()
        spaces = (layout_indent if indent else 0) or None
        if highlight:
            markup = json_markup(data, indent=spaces)
            if result:
                self.ctx.io.result_markup(markup)
            else:
                self.ctx.io.output_markup(markup)
            return
        text = _json.dumps(data, default=str, indent=spaces)
        if result:
            self.ctx.io.result(text)
        else:
            self.ctx.io.output_markup(escape_markup(text))

    def _exec_request_mode(self, command: str) -> CmdResult:
        """Send a bare device command and return its response.

        Used when ``cfg["request_mode"]`` is true -- ``/term.request on``.
        The rule is dead simple:

        - ``value`` is the device's response text (the scriptable
          scalar), empty on error.
        - JSON-native device responds with a JSON object or array →
          ``data`` is the parsed structure, raw text still in ``value``.
        - Text device responds with plain text → ``data`` is ``None``.

        No duplicated ``cmd/success/error/elapsed_s`` anywhere --
        those live on the ``CmdResult`` (and the outer MCP envelope
        when running ``--mcp``); TUI/CLI scrollback shows them via the
        rendered JSON display line.

        Input is symmetric: a JSON object with a string ``cmd`` field
        is unwrapped, so callers can send either plain text
        (``get_voltage``) or JSON ({"cmd":"get_voltage"}).  Malformed
        JSON or JSON without a ``cmd`` key falls back to plain-text
        send; only an explicit ``cmd`` field with a non-string/empty
        value hard-errors.

        In MCP mode the profile executor runs upstream of this hook
        (``mcp/server.py:_dispatch_via_profile``) and short-circuits
        for profile-mapped commands.  In TUI/CLI there's no executor
        on this path, so request_mode applies to every bare command.
        """
        import json as _json
        import time as _time

        # MCP envelope-duplication gate: in MCP the model already has
        # the full envelope in ``CmdResult.value`` (lifted into the
        # response's ``value`` field by run_command_async).  Rendering
        # the same envelope through the output channel would put it
        # into ``output_lines`` too -- the exact duplication we set out
        # to avoid.  Computed once and reused below.
        from termapy.variables import launch_var

        _is_mcp = launch_var("FRONT_END") == "mcp"

        # Symmetric input: unwrap {"cmd": "..."} into the cmd value.
        cmd_text = command.strip()
        if cmd_text.startswith("{") and cmd_text.endswith("}"):
            try:
                parsed = _json.loads(cmd_text)
            except (ValueError, _json.JSONDecodeError):
                parsed = None
            if isinstance(parsed, dict) and "cmd" in parsed:
                cmd_value = parsed["cmd"]
                if isinstance(cmd_value, str) and cmd_value:
                    command = cmd_value
                else:
                    err_msg = 'Invalid JSON input: "cmd" must be a non-empty string'
                    # Same envelope dialect as every other answer; MCP
                    # skips the render because its outer response
                    # envelope is built from the CmdResult.
                    result = CmdResult.fail(msg=err_msg)
                    if not _is_mcp:
                        self._emit_json_envelope(cmd_text, result, [])
                    return result

        from termapy.request_response import id_field, json_request, pick_reply

        # A device that takes JSON lines gets an id on every request, and
        # only the line carrying it is the answer (registry json-mode-ids);
        # a text device is sent the line as typed.
        field = id_field(self.cfg)
        request_id = self.next_request_id() if field else 0
        wire = json_request(command, request_id, field) if field else command

        # Symmetric request-side echo: render the canonical post-unwrap
        # form so scrollback shows what was sent.  It is the protocol
        # view, not the plain-text echo, so the echo flag does not govern
        # it.  A one-shot's single command (-e) has no scrollback: its
        # answer is the envelope alone (registry
        # envelope-is-the-whole-answer); a script's transcript (--run,
        # -e /run) keeps it.  Routed through output_markup so it gates at
        # normal+ (silent and quiet suppress it), and MCP's session
        # default of "quiet" keeps output_lines clean.
        if self.in_script or not self.ctx.is_oneshot():
            self._write_json(
                _json.loads(wire) if field else {"cmd": command}, result=False, indent=False
            )

        encoding = cfg_value(self.cfg, "encoding")
        timeout_ms = round(cfg_seconds(self.cfg, "default_response_timeout_ms") * 1000)

        t0 = _time.perf_counter()
        error = ""
        text = ""
        self.request_sent = False
        try:
            with self.ctx.serial.io():
                self.ctx.serial.drain()
                self.ctx.serial.send(wire)
                self.request_sent = True
                deadline = _time.monotonic() + timeout_ms / 1000
                response = self.ctx.serial.read_raw(timeout_ms=timeout_ms)
                # A stray line can end the first frame before the reply: read on for it.
                while field and response:
                    lines = response.decode(encoding, errors="replace").splitlines()
                    remaining_ms = int((deadline - _time.monotonic()) * 1000)
                    if pick_reply(lines, request_id, field)[0] or remaining_ms <= 0:
                        break
                    more = self.ctx.serial.read_raw(timeout_ms=remaining_ms)
                    if not more:
                        break
                    response += more
            text = response.decode(encoding, errors="replace").strip()
            # request_mode output is a structured data value, not terminal
            # display.  When color is off (the MCP default) strip device
            # ANSI so escape codes don't land in value or corrupt the
            # err-pattern / echo-strip matches below.
            if text and not self.ctx.ns("flags").get("color", True):
                text = strip_ansi(text)
            # Half-duplex devices echo the command back before answering.
            # When strip_device_echo is on, drop that leading echo line so
            # the response is just the answer (deterministic here -- the
            # whole reply is in hand, no reader/thread coupling).
            if cfg_value(self.cfg, "strip_device_echo") and text:
                text = strip_leading_echo(text, wire)
        # A failed exchange is the answer: a lost port (pyserial's
        # SerialException is an OSError) or a character outside the encoding
        # (a ValueError) is expected; anything else is a bug, traceback kept.
        except (OSError, ValueError) as exc:
            error = f"Send error: {exc}"
        except Exception as exc:  # serial boundary
            diag_log.exception("request %r raised", command)
            error = f"Send error: {type(exc).__name__}: {exc}{diag_log.traceback_note()}"
        elapsed = _time.perf_counter() - t0

        # With an id, the answer is the one line carrying it; the rest (a
        # late reply, an event, a print) go to the envelope's output_lines.
        others: list[str] = []
        if field and not error:
            reply, others = pick_reply(text.splitlines(), request_id, field)
            text = reply.strip()
            if not reply:
                error = f"No reply with id {request_id}"

        # Detect device-side errors via the configured regex.  ``error``
        # is already populated for send failures (caught above); only
        # check the pattern when the send succeeded and we got text.
        #
        # Resolution order:
        #   1. Session override from ctx.ns("flags") (set by
        #      ``/term.request err=...``).  Wins when present, including
        #      "" which explicitly disables detection.
        #   2. cfg.request_err_pattern (persistent default).
        #
        # ``/term.request on`` (no err=) clears the session override, so
        # the cycle off -> on always re-enables cfg-default detection.
        if not error and text:
            flags = self.ctx.ns("flags")
            if "request_err_pattern_override" in flags:
                pattern = flags["request_err_pattern_override"]
            else:
                pattern = cfg_value(self.cfg, "request_err_pattern")
            if pattern:
                import re as _re

                try:
                    if _re.search(pattern, text):
                        error = text
                except _re.error:
                    # Malformed regex: don't crash the dispatch.  Surface
                    # it through ``output`` so the user sees their cfg
                    # mistake at normal+; silent/quiet still suppress.
                    self.ctx.io.output(
                        f"request_err_pattern regex error: {pattern!r}",
                        "yellow",
                    )

        if error:
            result = CmdResult.fail(msg=error)
        else:
            # ``value`` is the scalar: the device's response text.
            # JSON-native devices (the reply parses as a JSON object or
            # array) additionally get the parsed structure in ``data`` --
            # the json-to-json path, with the raw text kept for fidelity.
            data = None
            if text.startswith(("{", "[")):
                try:
                    parsed = _json.loads(text)
                except (ValueError, _json.JSONDecodeError):
                    parsed = None
                if isinstance(parsed, (dict, list)):
                    data = parsed
            result = CmdResult.ok(value=text, data=data)
        result.elapsed_s = elapsed

        # ONE dialect: the device exchange renders through the same
        # envelope as every termapy command -- cmd/success/error/value/
        # data/output_lines/elapsed_s.  (The retired request-mode shape
        # carried a ``result`` key instead of value/data.)  Gated at
        # quiet+ by the emitter; MCP skips the render because its outer
        # response envelope is built from this CmdResult -- rendering
        # here too would duplicate it into ``output_lines``, which is
        # why _is_mcp (computed at the top of this function) gates it.
        if not _is_mcp:
            self._emit_json_envelope(command, result, others)
        return result

    def feed_lines(self, lines: list[str]) -> None:
        """Feed serial output lines to the expect watcher.

        Called from every frontend's RX path (the TUI on main, the CLI and
        MCP on the reader thread).  Every line is appended to the
        recent-lines ring buffer so wait_for_match() can scan lines that
        arrived before it started.  A line that satisfies the active
        predicate consumes the buffer through itself and wakes the waiter;
        the lines after it in the same batch are still appended, so a
        following expect can match them.
        """
        with self._expect_lock:
            for line in lines:
                clean = strip_ansi(line)
                self._recent_lines.append(clean)
                self._received_count += 1
                predicate = self._expect_predicate
                if predicate is not None and predicate(clean):
                    self._recent_lines.clear()
                    self._expect_predicate = None
                    self._expect_matched_line = clean
                    self._expect_event.set()

    # -- Plugin management ----------------------------------------------------

    def set_context(self, ctx: PluginContext) -> None:
        """Set the plugin context (called by app.py after mount)."""
        self.ctx = ctx

    @property
    def registry(self) -> Registry:
        """Everything registered now: one consistent value that no later change alters."""
        return self._registry

    @contextmanager
    def _editing_registry(self) -> Generator[RegistryDraft]:
        """Build the next registry from the current one, and publish it whole on a clean exit.

        Writers take the lock, so two changes never start from the same
        registry and lose one; readers never wait for it.  An exception
        inside publishes nothing, so a failed change leaves no half of it.
        """
        with self._registry_lock:
            draft = self._registry.draft()
            yield draft
            self._registry = draft.freeze()

    def register_plugin(self, info: PluginInfo) -> None:
        """Register a plugin. Replaces any existing plugin with the same name."""
        with self._editing_registry() as draft:
            draft.commands[info.name] = info

    def register_transform(self, info: TransformInfo) -> None:
        """Register an input transform. Appended in load order."""
        with self._editing_registry() as draft:
            draft.transforms.append(info)

    def register_directive(self, info: DirectiveInfo) -> None:
        """Register a pre-dispatch directive. Appended in load order."""
        with self._editing_registry() as draft:
            draft.directives.append(info)

    def register_lifecycle_hook(self, hook: LifecycleHook) -> None:
        """Register a plugin lifecycle hook. Appended in load order."""
        with self._editing_registry() as draft:
            draft.lifecycle_hooks.append(hook)

    def register_converter(self, spec: ConverterSpec) -> None:
        """Register a converter (any kind). Appended in load order.

        Later layers override earlier ones by ``(kind, format)``, so a
        per-config converter beats a global one with the same ``FORMAT``
        -- the same rule commands follow -- while a device converter and
        a symbol converter sharing a name never collide.  Each import's
        ``find_converter`` searches its kind of this list before the
        built-ins, so a config folder can also override a built-in.
        """
        with self._editing_registry() as draft:
            draft.add_converter(spec)

    @property
    def cfg_root(self) -> Path:
        """The config root: the folder that holds every config and the global layer.

        ``config.cfg_dir`` unless a test pointed :attr:`global_root` at a
        temp folder.  The TUI shows a path in it from its own name on
        (``folders.shown_path``).
        """
        from termapy.config import cfg_dir

        return self.global_root or cfg_dir()

    def reload_devices(self) -> list[str]:
        """Re-scan the ``dev/`` folders and reinstall the device registers.

        What ``/dev.import`` and ``/dev.use`` call after writing a file;
        forwarded through ``ctx.internal.reload_devices`` because only the
        engine knows the global root (a test engine points it at a temp
        folder).  Returns the load errors, already reported.
        """
        return symbols_session.reload_devices(self.ctx, self.config_path, self.global_root)

    def library_layers(self) -> list[tuple[Path, str]]:
        """The device libraries, global then per-config (closer wins).

        Forwarded for the same reason as :meth:`reload_devices`: the
        global root is the engine's, and a handler resolving it itself
        would read the real ``termapy_cfg/`` under a test that overrode it.
        """
        from termapy.devices import library_layers

        return library_layers(self.config_path, self.global_root)

    # -- External plugin resolution ------------------------------------------

    def resolve_plugins(self) -> list[Record]:
        """Drop every folder-loaded plugin and load the folders again, published as one change.

        The one resolution step for every frontend, fired from
        :meth:`fire_lifecycle` on ``on_app_start`` and ``on_config_load``:
        the global layer (``<cfg_dir>/plugin/``), then the per-config layer
        (``<cfg>/plugin/``), later overriding earlier by name.  Both layers
        are rebuilt on every call -- one code path, idempotent -- so a
        global module re-executes on a config switch; session state belongs
        in ``ctx.ns()``, not in module globals.

        Built-ins and the frontend's own hooks (source ``"app"``) are never
        dropped, and an external plugin whose name an app hook owns is
        skipped rather than installed, so the documented order (built-in,
        global, per-config, app) holds however early the frontend
        registered its hooks.  A cfg literally named ``app``, ``built-in``
        or ``global`` would collide with those labels; nothing guards it.

        ``trusted_only`` (the ``TERMAPY_TRUSTED_PLUGINS_ONLY`` policy)
        collapses the trust boundary to the Python environment: the folders
        are not read at all.  Each file's load-report row names its layer
        (``global``, ``<cfg>``) so a user opening an unfamiliar config
        folder can notice what ran and review it before trusting the
        session.

        The drop and every layer go into one draft, published at the end
        (registry ``registry-published-whole``): a reader on another thread
        sees the registry before the switch or after it, never the folder
        plugins half gone or half loaded.

        Returns:
            One load-report row per plugin file (``load_report``).
        """
        # Taken before the load, so a save made during it reloads next time.
        self._plugin_stamps = self._plugin_stamps_now()
        with self._editing_registry() as draft:
            draft.keep_sources(_EXTERNAL_KEEP)
            return self._load_folders(draft)

    def _plugin_layers(self) -> tuple[list[tuple[Path, str]], str]:
        """The plugin folders a load reads, global first, each with its label; and why the config has none.

        The reason is ``""`` when the config's own folder is in the list: a
        bundled (read-only) config has no data folder, and ``cfg_data_dir``
        refuses it with the remedy spelled out.
        """
        from termapy.config import cfg_plugins_dir, global_plugins_dir

        layers = [(global_plugins_dir(self.global_root), "global")]
        if not self.config_path:
            return layers, ""
        try:
            layers.append((cfg_plugins_dir(self.config_path), Path(self.config_path).stem))
        except RuntimeError as e:
            return layers, str(e)
        return layers, ""

    def _plugin_stamps_now(self) -> dict[Path, tuple[str, int, int]]:
        """Each plugin file a load would execute now: its layer, modification time and size."""
        if self.trusted_only:
            return {}
        stamps: dict[Path, tuple[str, int, int]] = {}
        for folder, layer in self._plugin_layers()[0]:
            for path in plugin_files(folder):
                try:
                    info = path.stat()
                except OSError:
                    continue  # removed between the listing and the stat
                stamps[path] = (layer, info.st_mtime_ns, info.st_size)
        return stamps

    def reload_changed_plugins(self, *, hold: bool = False) -> list[str]:
        """Load the folder plugins again when a file is new, changed or removed; at an entry point only.

        Each entry point calls this first: ``dispatch_full`` for a typed,
        clicked or CLI line, the MCP call before its gate, the TUI's paste
        before its first line.  Inside a script, a paste or a running
        command it does nothing, so everything one entry point runs uses
        one version of the code, and a save made meanwhile loads at the
        next entry point (registry ``plugin-reload-between-entries``).

        The reload line prints first, then what the load prints (a
        ``Plugin error:``), then the folder plugins' ``on_config_load``
        hooks run.  ``ctx.ns()`` keeps its contents: a reload is not a
        config load.  Nothing reloads before the first load, and nothing
        under ``trusted_only``, which reads no folder.  The comparison is a
        listing and a stat per file: 44 us on Linux and 116 us on Windows
        for five files (2026-12-22).

        Args:
            hold: Capture what the reload prints and return it instead: the
                line answers with a JSON envelope, which is the whole answer
                (registry ``envelope-is-the-whole-answer``).

        Returns:
            The lines the reload printed when ``hold``, else ``[]``.
        """
        if self._plugin_stamps is None or self.in_sequence or self._handler_depth:
            return []
        # Two threads at an entry point at once (an MCP call and a plugin
        # timer's dispatch): one reloads, the other goes on with what it has.
        if not self._reload_lock.acquire(blocking=False):
            return []
        try:
            stamps = self._plugin_stamps_now()
            if stamps == self._plugin_stamps:
                return []
            changes = ", ".join(
                f"{path.name} ({layer}, {change})"
                for path, layer, change in _plugin_changes(self._plugin_stamps, stamps)
            )
            diag_log.info("plugin reload: %s", changes)
            if not hold:
                self._reload_plugins(f"Reloaded plugins: {changes}")
                return []
            held: list[str] = []
            with self._io_redirected(
                lambda text, color=None: held.append(str(text)),
                lambda text: held.append(markup_to_plain(str(text))),
            ):
                self._reload_plugins(f"Reloaded plugins: {changes}")
            return held
        finally:
            self._reload_lock.release()

    def reload_plugins(self) -> list[Record] | None:
        """Load every folder plugin again, changed or not: ``/plugin.reload``, through ``ctx.internal``.

        What the automatic reload does, asked for: the folders load, then
        the folder plugins' ``on_config_load`` hooks run, and ``ctx.ns()``
        keeps its contents.  A script may ask for it; the automatic reload
        never runs inside one.  Each row says what changed since the
        config loaded or since the last call (``load_report.reload_rows``),
        whichever reload loaded the change.

        Returns:
            The plugin rows with their ``change``, and a row per file now
            gone; None under ``trusted_only``, which reads no folder.
        """
        if self.trusted_only:
            return None
        with self._reload_lock:
            before = self._listed_stamps or {}
            records = self._reload_plugins("")
            after = self._plugin_stamps or {}
            self._listed_stamps = after
        changes = {
            (layer, load_report.plugin_file(path.name)): change
            for path, layer, change in _plugin_changes(before, after)
        }
        return load_report.reload_rows(records, changes)

    def _reload_plugins(self, announce: str) -> list[Record]:
        """Load the folder plugins, after ``announce`` when there is one, then run their ``on_config_load``."""
        if announce:
            self.write(announce, "green")
        records = self.resolve_plugins()
        self.load_report.put(load_report.PLUGIN, records)
        self._run_hooks("on_config_load", folder_only=True)
        return records

    def _line_wants_json(self, line: str) -> bool:
        """Whether ``line`` answers with a JSON envelope: ``.json`` or ``--json`` on a command, ``--json`` or request mode on a device line."""
        if not line.startswith(self.prefix):
            return bool(cfg_value(self.cfg, "request_mode")) or _strip_json_flag(line)[1]
        word, _, args = line.removeprefix(self.prefix).strip().partition(" ")
        name, _, suffix_json = self.split_suffixes(word)
        head, _ = _split_command_arg(self.commands.get(name), args)
        return suffix_json or _strip_json_flag(head)[1]

    def _load_folders(self, draft: RegistryDraft) -> list[Record]:
        """Load the global and per-config plugin folders into ``draft``; a load-report row per file."""
        if self.trusted_only:
            if not self._trusted_notice_shown:
                self.write(
                    "TERMAPY_TRUSTED_PLUGINS_ONLY=1: skipping filesystem plugin discovery.",
                    "yellow",
                )
                self._trusted_notice_shown = True
            return []
        records: list[Record] = []
        layers, no_cfg_folder = self._plugin_layers()
        if no_cfg_folder:
            self.write(f"Plugin error: {no_cfg_folder}", ERROR_COLOR)
            records.append(
                load_report.load_record(
                    load_report.PLUGIN, layer=Path(self.config_path).stem, error=no_cfg_folder
                )
            )
        for folder, source in layers:
            records.extend(
                self._install_layer(draft, load_plugins_from_dir(folder, source), source, folder)
            )
        return records

    def _install_layer(
        self, draft: RegistryDraft, result: LoadResult, source: str, folder: Path
    ) -> list[Record]:
        """Register one folder's load result into ``draft``; return a load-report row per file.

        A plugin whose name the frontend already owns (source ``"app"``) is
        skipped with a warning: a config must not be able to replace the
        app's own command.  Its parent, if any, still registers with the
        child listed, and that child name resolves to the app hook -- which
        is the point.  A folder plugin's ``on_app_prestart`` is skipped with
        a warning too: folder plugins load during ``on_app_start``, after
        pre-start has fired, so it would never run.  A file that failed or
        exported nothing is reported here, at once, and is a row with its
        ``error`` too.
        """
        records: list[Record] = []
        for module in result.modules:
            commands: list[str] = []
            hooks: list[str] = []
            for info in module.plugins:
                owner = draft.commands.get(info.name)
                if owner is not None and owner.source == "app":
                    self.write(
                        f"Skipped {self.prefix}{info.name} from {source} - "
                        "an app command has that name",
                        "yellow",
                    )
                    continue
                draft.commands[info.name] = info
                commands.append(info.name)
            draft.transforms.extend(module.transforms)
            draft.directives.extend(module.directives)
            for hook in module.lifecycle_hooks:
                if hook.name == "on_app_prestart":
                    self.write(
                        f"Skipped on_app_prestart in {module.file} from {source} - "
                        "folder plugins load after pre-start (use on_app_start)",
                        "yellow",
                    )
                    continue
                draft.lifecycle_hooks.append(hook)
                hooks.append(hook.name)
            for spec in module.converters:
                draft.add_converter(spec)
            if module.error:
                self.write(
                    f"Plugin error: {module.file}: {module.error}{diag_log.traceback_note()}",
                    ERROR_COLOR,
                )
            elif not module.exported:
                self.write(
                    f"Skipped {module.file} - nothing exported (see plugin docs)",
                    "yellow",
                )
            records.append(load_report.plugin_record(module, source, folder, commands, hooks))
        return records

    def _show_load_report(self) -> None:
        """Print the load report once: interactively, never for --run / --exec.

        ``_render_view`` is the one place a table becomes lines, so this
        reads exactly as ``/cfg.loaded`` does, and a frontend that wants
        data (MCP) prints nothing -- it asks ``/cfg.loaded`` for the rows.
        Under ``quiet_start`` the same lines go to the session log only,
        and the screen names just the symbol table and device files, each
        a link (``load_report.startup_files``); the problems were printed as
        they happened (an error is never silent).  Nothing loaded prints
        nothing.
        """
        records = self.load_report.records
        if not records or self.ctx.is_oneshot():
            return
        result = load_report.result(records)
        if not quiet_start(self._cfg_data):
            self._render_view(result, None)
            return
        view = result.view
        assert isinstance(view, TableView), "load_report.result is a table"
        for text, _ in view.lines():
            self.ctx.io.log("#", text)
        for label, path in load_report.startup_files(records):
            self.ctx.io.output_segments(path_pieces(self.ctx, path, f"{label} "), "green")

    def _prune_data_folders(self) -> None:
        """Drop the active config's empty data folders and an empty global ``plugin/``.

        The removal half of the rule in ``folders``: a data folder exists
        while something is in it.  Runs from :meth:`fire_lifecycle`, never
        from a path lookup such as ``cfg_data_dir`` -- those run mid-session
        (``/cfg.info``, viz discovery), and a lookup writes nothing; a prune
        there would delete the folder ``.explore`` just opened for the user.
        """
        if self.config_path:
            prune_empty_folders(Path(self.config_path).parent, FOLDER_NAMES)
        prune_empty_folders(self.cfg_root, (PLUGIN,))

    def fire_lifecycle(self, name: str) -> None:
        """Fire every registered lifecycle hook matching *name* in load order.

        Exceptions are caught per-hook so one bad plugin cannot prevent
        later hooks from running.  Errors surface through ``ctx.io.status``
        so they are visible without crashing the app.

        Three core listeners run before the plugin hooks: the empty
        data-folder prune (:meth:`_prune_data_folders`, on ``on_app_start``
        / ``on_config_load`` / ``on_app_stop``), then for ``on_app_start`` /
        ``on_config_load`` :meth:`resolve_plugins` (so a folder plugin's
        own hook fires in this same pass) and the symbol auto-load (so a
        hook already sees ``ctx.ns("symbols")``), whose rows replace the
        load report, printed once as a table.  This is the one wiring
        for every frontend -- not a plugin hook (which drifts per frontend)
        and not a ``set_context`` / ``replace_cfg`` side effect (which
        double-loads on the CLI/MCP config switch that rebuilds the ctx).

        Args:
            name: Hook name (must be in ``LIFECYCLE_HOOK_NAMES``).
        """
        if name in _PRUNE_LIFECYCLE:
            self._prune_data_folders()
        if name in _CORE_LIFECYCLE:
            # The one header for a load's rows, the session's first one (no
            # config included) and every later one alike.
            diag_log.info("config load: %s", self.config_path or "(none)")
            self.load_report.replace(
                [
                    *self.resolve_plugins(),
                    *symbols_session.autoload(self.ctx, self.config_path, self.global_root),
                ]
            )
            self._listed_stamps = self._plugin_stamps
            # Every file the load brought in, the folder plugins first: what
            # code this session runs besides termapy's own.
            for record in self.load_report.records:
                if record["error"]:
                    diag_log.warning("  load failed: %s", load_report.diag_line(record))
                else:
                    diag_log.info("  loaded %s", load_report.diag_line(record))
            self._show_load_report()
        self._run_hooks(name)

    def _run_hooks(self, name: str, *, folder_only: bool = False) -> None:
        """Run the lifecycle hooks named *name* in load order; ``folder_only`` skips built-in and app hooks."""
        for hook in self._registry.lifecycle_hooks:
            if hook.name != name or (folder_only and hook.source in _EXTERNAL_KEEP):
                continue
            # Plugin hook handlers are third-party code and can raise
            # anything.  BoundaryException signals the reviewed broad
            # catch; the error goes to status so a broken plugin can't
            # take down the whole lifecycle pass.
            try:
                hook.handler(self.ctx)
            except BoundaryException as e:
                diag_log.exception("lifecycle hook %s:%s raised", hook.plugin, name)
                self.ctx.io.status(
                    f"Lifecycle hook {hook.plugin}:{name} failed: "
                    f"{type(e).__name__}: {e}{diag_log.traceback_note()}"
                )

    def run_directives(self, line: str) -> DirectiveResult:
        """Run all directives in load order against a raw input line.

        Returns the first non-None DirectiveResult, or a "none" result
        if no directive matched.
        """
        for directive in self._registry.directives:
            if directive.handler:
                result = directive.handler(line)
                if result is not None:
                    return result
        return DirectiveResult()

    @property
    def prefix(self) -> str:
        """Active REPL prefix, derived live from cfg.

        Same source as ``ctx.prefix`` (``cfg["cmd_prefix"]``), so a
        runtime prefix change is reflected in every dispatcher-rendered
        message (usage lines, capability errors, suggestions) instead of
        freezing the construction-time value.
        """
        return cmd_prefix(self._cfg_data)

    def register_hook(self, command: Command, source: str = "built-in") -> None:
        """Register a host's command, declared as a plugin's ``Command`` is.

        Bridge for commands that need the host itself (the VT100 demo, opening
        help). The handler receives (ctx, args) like any plugin, and the
        entries are built the loader's way (``loader.command_entries``), so
        every ``Command`` field reaches a hook.  A dotted name (``"demo.vt100"``)
        joins its parent's family: it takes the family's group and maturity,
        as a loaded subcommand does (registry ``help-group-declared``), and
        the parent lists it as a child.  A hook owns its whole subtree: a
        registered command under its name is removed.

        Args:
            command: The declaration; ``name`` is the full command name
                (``"connect"`` or ``"demo.vt100"``).
            source: Label for origin (default "built-in").

        Raises:
            ValueError: The declaration has no handler and no subcommands, or
                a field fails its check.
        """
        name = command.name.lower()
        parent_name = name.rpartition(".")[0]
        with self._editing_registry() as draft:
            commands = draft.commands
            parent = commands.get(parent_name) if parent_name else None
            entries = command_entries(command, source, parent)
            if not entries:
                raise ValueError(f"/{name}: a hook needs a handler or subcommands")
            # Tree override: when a hook takes ownership of a command, it owns
            # the full subtree.
            for child in [n for n in commands if n.startswith(name + ".")]:
                del commands[child]
            for info in entries:
                commands[info.name] = info
            # A dotted name joins its parent's children: a new parent entry,
            # since every entry is frozen.
            if parent is not None and name not in parent.children:
                commands[parent_name] = replace(parent, children=(*parent.children, name))

    def help_summary(self, name: str) -> str:
        """The line ``/help <name>`` opens with, in ``/help``'s lookup order, or ``""``.

        Every definition already exists, written once: a command's ``help=``, a
        device command's from its profile, a config key's ``CfgKey.help`` and
        ``hint``, a capability's ``_restricted`` hint, an idiom's ``summary``.
        A hint that is a function is left out: it may look at the ports, and
        this runs as the mouse moves.

        Args:
            name: What ``/help`` would be given (``output_level``, ``term.hex``).

        Returns:
            The definition with the prefix filled in; ``""`` when nothing has that name.
        """
        from termapy.profile import profile_command_view

        plugin = self.commands.get(name)
        device = profile_command_view(self.ctx.ns("active_profile")).get(name)
        path = cfg_key_path(name)
        idiom = idiom_for(name)
        if plugin is not None:
            text = plugin.help
        elif device is not None:
            text = device.help
        elif path is not None:
            text, hint = CFG_HELP[path.rpartition(".")[2]][:2]
            if hint and not callable(hint):
                text = f"{text}\nValid: {hint}"
        elif name in REQUIREMENT_HINTS:
            text = REQUIREMENT_HINTS[name]
        elif idiom is not None:
            text = idiom.summary
        else:
            text = plugin.help if plugin is not None else ""
        return interpolate_help(text, self.prefix)

    def link_summary(self, command: str) -> str:
        """What a link is about, for its tooltip: what it opens, or what it runs (registry ``link-explains-itself``).

        So a link explains itself with nothing declared where it is built: the
        definition comes from whatever the link names.

        Args:
            command: The link's command, without the prefix (``help hex``, ``cfg.load demo``).

        Returns:
            The definition, or ``""`` when the link names nothing known.
        """
        words = command.split()
        if len(words) > 1 and words[0] == "help":
            return self.help_summary(words[1])
        plugin = self.plugin_for(command)
        return interpolate_help(plugin.help, self.prefix) if plugin is not None else ""

    def help_excerpt(self, name: str) -> tuple[Piece, ...]:
        """Command ``name``'s help in brief, for a tooltip: its synopsis, its help line, its description's first paragraph.

        Read from what ``/help <name>`` reads, so it never says other than
        the page does, which stays the place for the rest.  A description
        that is a function runs here, so a hover asks once per name, not on
        every mouse move; its green state line is left out, since it is
        about the session, not the command.

        Args:
            name: A registered command's name, without the prefix.

        Returns:
            The pieces, styled as ``/help`` styles them; ``()`` when no
            command has that name.
        """
        plugin = self.commands.get(name)
        if plugin is None:
            return ()
        # The command's name in /help's cyan, its synopsis in /help's colors.
        pieces = [Piece(self.prefix + name, None, "cyan")]
        if plugin.args:
            pieces += [Piece(" "), *synopsis_pieces(plugin.args)]
        pieces.append(Piece("\n" + interpolate_help(plugin.help, self.prefix), None, "bold"))
        paragraph = _first_paragraph(resolve_long_help(plugin, self.ctx))
        if paragraph:
            pieces.append(Piece(f"\n\n{paragraph}"))
        return tuple(pieces)

    def link_verb(self, command: str) -> str:
        """What a click on a link does, in one word: ``load`` for ``cfg.load demo`` (registry ``link-explains-itself``).

        The command's own verb, declared or written once: ``open`` for a
        command whose bare form opens a picker, ``show`` for one whose bare
        form reports state, a bare form's own subcommand's verb, else the
        first word of the command's ``help=`` line, which opens with its
        verb ("Load a different config...").  ``run`` for a command that
        is not registered.

        Args:
            command: The link's command, without the prefix.
        """
        plugin = self.plugin_for(command)
        if plugin is None:
            return "run"
        bare = len(command.split()) == 1
        if bare and plugin.picker:
            return "open"
        if bare and plugin.state:
            return "show"
        bare_command = plugin.bare_command_here(self.ctx.capabilities.gui_apps)
        if bare and bare_command:
            return self.link_verb(bare_command)
        first = plugin.help.split()[0] if plugin.help else ""
        return first.rstrip(":,.").lower() or "run"

    def plugin_for(self, repl_cmd: str) -> PluginInfo | None:
        """The registered command a prefix-stripped line names, or None.

        Mirrors dispatch's own resolution -- first token, lowercased, the
        universal ``.<level>`` and ``.json`` suffixes read by
        :meth:`split_suffixes` -- so a caller that must know what WILL run
        (the MCP safety gate) cannot drift from what dispatch decides.

        Args:
            repl_cmd: The line without its REPL prefix.

        Returns:
            The PluginInfo, or None when nothing is registered by that name.
        """
        name = repl_cmd.split(None, 1)[0].lower() if repl_cmd.strip() else ""
        return self.commands.get(self.split_suffixes(name)[0])

    def with_json(self, line: str) -> str:
        """``line`` asking for a JSON answer: ``.json`` on its command name, or ``--json`` on a device line.

        How ``termapy --json -e <line>`` reaches the command: the flag is
        carried as the suffix every command takes (``split_suffixes``), so
        the arguments stay as typed.  Pasting ``--json`` onto the line put it
        inside a ``cmd=`` value and, on ``/term.raw``, on the wire.  A device
        line has no name to suffix, so it takes the flag the device-line
        path strips (registry ``json-flag-reaches-the-command``), and so does
        a name that is no command: it is answered as typed, so a suffix
        would be part of the unknown name and the answer prose.  A line
        that asks already is returned as it is, so a device line never
        carries a second ``--json`` to the wire.

        Args:
            line: The line as typed, prefix and all.
        """
        stripped = line.strip()
        _, flagged = _strip_json_flag(stripped)
        if not stripped.startswith(self.prefix):
            return stripped if flagged else f"{stripped} --json"
        head, _, rest = stripped.partition(" ")
        name, _, already = self.split_suffixes(head[len(self.prefix) :].lower())
        if already:
            return stripped
        if name not in self.commands:
            return stripped if flagged else f"{stripped} --json"
        return f"{head}.json {rest}".rstrip()

    def needs_port(self, line: str) -> bool:
        """Whether running ``line`` as typed would use the serial port.

        A device line (no REPL prefix) sends bytes, and so does a command
        whose declaration says ``serial_connected`` (``/term.send``,
        ``/term.raw``), suffixes included, or ``uses_port`` (``/proto.crc.find``,
        which sends for ``cmd=`` and not for ``bin=``; ``/cap.wire``), or
        ``runs_lines`` (``/run``, ``/repeat``: the lines they run are usually
        device lines, and the gate cannot see them).
        The declarations are the truth because missing session state is the
        gate's answer, never a handler's check (registry
        ``state-answered-by-gate``), and a handler that must check it anyway
        says so with ``uses_port`` (registry ``uses-port-declared``).  Anything
        else, an unknown command included, runs without the port.  The CLI's
        one-shot asks this before connecting (registry
        ``oneshot-connects-on-need``).

        Args:
            line: The line as typed, prefix and all.

        Returns:
            True when the line sends bytes or its command declares the port.
        """
        device, plugin = self._as_dispatched(line)
        return device or (
            plugin is not None
            and (plugin.needs.serial_connected or plugin.uses_port or plugin.runs_lines)
        )

    def answers_without_port(self, line: str) -> bool:
        """Whether ``line``'s command checks the port itself, so it may run with the port closed.

        A command declaring ``uses_port`` needs the port for some arguments
        only (``/proto.crc.find cmd=`` sends, ``bin=`` does not) and answers
        ``Disconnected.`` itself when it does (registry
        ``uses-port-declared``).  A one-shot tries the port before it and, when
        the port will not open, runs it anyway (review 2026-11-26, E13).
        """
        device, plugin = self._as_dispatched(line)
        return (
            not device
            and plugin is not None
            and plugin.uses_port
            and not plugin.needs.serial_connected
        )

    def _as_dispatched(self, line: str) -> tuple[bool, PluginInfo | None]:
        """What running ``line`` reaches: whether it goes to the device, and the command it names.

        A directive's line is judged as the command it becomes, so
        ``$(X) <- /app.ver`` is ``/var.capture X cmd=/app.ver``, never a
        device line; a directive that refuses the line reaches nothing.
        """
        stripped = line.strip()
        directed = self.run_directives(stripped)
        if directed.action == "error":
            return False, None
        if directed.action == "rewrite":
            return False, self.plugin_for(directed.payload.strip())  # no prefix
        if not stripped.startswith(self.prefix):
            return True, None
        return False, self.plugin_for(stripped[len(self.prefix) :])

    def split_suffixes(self, name: str) -> tuple[str, str | None, bool]:
        """A typed command name, the level it asks for, and whether it asks for JSON.

        Any command takes ``.<level>`` (``.quiet``, ...) and ``.json`` on
        its name for one call, as it takes ``--quiet`` and ``--json``: at
        most one of each, in either order (``/port.info.json.quiet``).  A
        name that is a command keeps its meaning, and so does a name whose
        suffixes leave no command; both come back as given.  No built-in
        command's name ends in one of these words (registry
        ``suffix-words-reserved``), so the suffix means the same on every
        command.

        Args:
            name: The command's first token, lowercased.

        Returns:
            ``(command name, level or None, json)``.
        """
        if name in self.commands:
            return name, None, False
        bare, level, wants_json = name, None, False
        for _ in range(2):
            head, dot, tail = bare.rpartition(".")
            if not dot:
                break
            if tail in OUTPUT_LEVELS and level is None:
                level = tail
            elif tail == "json" and not wants_json:
                wants_json = True
            else:
                break
            bare = head
            if bare in self.commands:
                return bare, level, wants_json
        return name, None, False

    def _bare_handler(self, plugin: PluginInfo, args: str) -> Callable | None:
        """The declared bare behavior that replaces the handler, or None.

        A bare call to a command declaring ``picker=`` opens that dialog
        where the host has pickers (the TUI wires ``_open_picker``);
        otherwise ``PluginInfo.bare_command`` runs: a declared
        ``bare_sub`` child (``/mem`` -> ``/mem.info`` everywhere), else
        the picker's list (``/cfg.load`` -> ``/cfg.list`` in the CLI and
        MCP); where the session has no desktop, a ``bare_without_desktop``
        twin runs in its place (``/cap`` -> ``/cap.list``).  The handler never sees a declared bare call, so no handler
        opens a picker or lists itself and ``/help`` states the bare form
        from the declaration (registry ``bare-declared``).  Runs after
        flag and param parsing, so ``args`` is what the handler would
        have received.
        """
        if args.strip():
            return None
        open_picker = self.ctx.internal._open_picker
        if plugin.picker and open_picker is not None:
            picker = plugin.picker

            def _open(ctx: PluginContext, args: str) -> CmdResult:
                return open_picker(picker)

            return _open
        target = plugin.bare_command_here(self.ctx.capabilities.gui_apps)
        if target and target.split()[0] in self.commands:

            def _run(ctx: PluginContext, args: str) -> CmdResult:
                return self.dispatch(target, report=False)

            return _run
        return None

    def _report_failure(self, text: str, line: str) -> None:
        """Print a failure's red line; where the frontend can click, its fixes are links.

        ``views.error_pieces`` finds them in the text (a did-you-mean, a
        command it names) against the line as typed.  A frontend that
        cannot click, and an error that offers nothing, get the plain line.
        """
        write_segments = self.ctx.io._write_segments
        if write_segments is not None:
            pieces = error_pieces(
                text,
                line,
                prefix=self.prefix,
                commands=self.commands,
                click_runs=self._click_runs,
            )
            if pieces is not None:
                write_segments(pieces, ERROR_COLOR)
                return
        self.write(text, ERROR_COLOR)

    def _click_runs(self, command_line: str) -> bool:
        """Whether a click on a link to ``command_line`` may run it at once.

        Its command declares ``shows`` (it only shows or opens something),
        and a bare line needs no argument: ``/search`` alone is a usage
        error, so a reference to it fills the input line instead.
        """
        name, _, rest = command_line.partition(" ")
        plugin = self.commands.get(name.lower())
        if plugin is None or not plugin.shows:
            return False
        return bool(rest) or not has_required_arg(plugin.args)

    def complete_file_arg(self, line: str) -> tuple[int, list[str]] | None:
        """File names that complete a line's first argument, newest first.

        The command declares its folder (``Command.files``), so every
        frontend completes from the same fact.  The folder is listed on
        every call, so a file saved a moment ago is offered at once.
        Matching ignores case; the names keep their own.

        Args:
            line: The input line as typed, prefix included.

        Returns:
            ``(start, names)``, where each name replaces ``line[start:]``.
            ``None`` when the line is not in a declared command's first
            argument, or no config is loaded (data folders are per-config).
        """
        prefix = self.prefix
        if not line.startswith(prefix) or not self.config_path:
            return None
        match = _FILE_ARG_RE.match(line, len(prefix))
        if match is None:
            return None
        plugin = self.plugin_for(match.group(1))
        if plugin is None or not plugin.files:
            return None
        partial = match.group(2).casefold()
        folder = data_folder(self.config_path, plugin.files)
        names = [
            file.name
            for file in list_entries(folder, FOLDER_PATTERNS[plugin.files])
            if file.name.casefold().startswith(partial)
        ]
        return match.start(2), names

    def command_has_raw_args(self, repl_cmd: str) -> bool:
        """Check if the first command token has ``raw_args`` set.

        Called before transforms to decide whether to skip expansion.

        Args:
            repl_cmd: REPL command string (prefix already stripped).

        Returns:
            True if the command exists and has ``raw_args=True``.
        """
        plugin = self.plugin_for(repl_cmd)
        return plugin.raw_args if plugin else False

    def _refuse_device_change(self, cmd: str) -> CmdResult | None:
        """Refuse a bare device command its profile marks destructive, without ``device_writes``.

        The profile is the only one that knows what a line does to the
        device: an entry it marks ``destructive``, or with a tier this build
        does not know (taken as destructive, as the MCP confirmation is), is a
        change to the device.  A line the profile does not know passes:
        termapy cannot tell (registry ``device-writes-declared``).

        Returns:
            None to send the line; the refusal otherwise, which writes
            nothing to the wire.
        """
        if self.ctx.capabilities.device_writes:
            return None
        profile = self.ctx.ns("active_profile")
        commands = profile.get("commands") if isinstance(profile, dict) else None
        if not isinstance(commands, dict) or not commands:
            return None

        from termapy.profile import SAFETY_TIERS, match_profile_command

        match = match_profile_command(cmd, commands)
        if match is None:
            return None
        name, spec, _bound = match
        safety = spec.get("safety", "safe")
        if safety in SAFETY_TIERS and safety != "destructive":
            return None
        return CmdResult.fail(
            msg=(
                f"{name} is destructive (its profile says so): it needs "
                f"{requires_text(['device_writes'], self.prefix)}; "
                f"{unavailable_text(['device_writes'])}"
            )
        )

    def _validate_bare_typed_args(self, cmd: str) -> CmdResult | None:
        """Validate bound typed_args for a bare device command.

        Returns None to pass through (no profile match, no typed_args,
        all values valid, or no profile loaded).  Returns a
        ``CmdResult.fail`` when a value fails validation; the caller
        shows it, short-circuits and does not write bytes to the wire.
        """
        profile = self.ctx.ns("active_profile")
        if not isinstance(profile, dict) or not profile:
            return None
        commands = profile.get("commands") or {}
        if not isinstance(commands, dict) or not commands:
            return None

        from termapy.profile import TypeRegistry, match_profile_command

        match = match_profile_command(cmd, commands)
        if match is None:
            return None
        name, spec, bound = match
        typed_args = spec.get("typed_args") or []
        if not typed_args or not bound:
            return None

        registry = TypeRegistry.from_profile(profile)
        for typed_arg in typed_args:
            if not isinstance(typed_arg, dict):
                continue
            arg_name = typed_arg.get("name")
            arg_type = typed_arg.get("type")
            if not arg_name or not arg_type or arg_name not in bound:
                continue
            outcome = registry.validate(arg_type, bound[arg_name])
            if not outcome.ok:
                return CmdResult.fail(msg=f"Arg {arg_name!r} invalid for {name!r}: {outcome.error}")
        return None

    # -- Full dispatch pipeline ------------------------------------------------

    def format_echo_markup(
        self,
        text: str,
        eol_label: Callable[[str], str] | None = None,
    ) -> str:
        """The echo line for a command or device line, as markup.

        ``echo_fmt`` with its ``$(VAR)`` expanded and ``{cmd}`` replaced by
        ``text``, escaped.  With ``eol_markers`` on and an ``eol_label``
        renderer (the engine does not import the serial layer, so the
        caller supplies it), the line ending is shown after the text.  One
        builder for every echo -- a slash command (``/term.raw`` included) and a
        bare device line -- so they all read the same.

        Args:
            text: The command or device line as typed.
            eol_label: Renders a line ending visibly as Rich markup
                (``serial_port.eol_label_markup``), or ``None`` for no
                markers (slash commands send no line ending).

        Returns:
            The echo line as Rich markup.
        """
        # The marker is markup already, so it joins after the text is escaped.
        marker_markup = ""
        if eol_label is not None and cfg_value(self.cfg, "eol_markers"):
            marker_markup = eol_label(cfg_value(self.cfg, "eol"))
        return self._echo_fmt().replace("{cmd}", escape_markup(text) + marker_markup)

    def echo_prompt(self) -> str:
        """The plain text the echo puts before a command (``esp32s3> ``); ``""`` when none.

        ``echo_fmt`` with its ``$(VAR)`` expanded and its markup dropped, up
        to ``{cmd}``: exactly what precedes each command this session echoes,
        so the command lines of a copied transcript can be told from its
        output (``scripting.transcript_commands``).
        """
        head, found, _ = markup_to_plain(self._echo_fmt()).partition("{cmd}")
        return head if found else ""

    def _echo_fmt(self) -> str:
        """``echo_fmt`` with its ``$(VAR)`` expanded, or the default's when the configured one fails its check.

        A format Rich cannot draw (a bad color, a stray closing tag) was
        reported when it was loaded or set (``config.check_cfg_value``);
        echoing with it would drop its styles or fail outright, so the
        default stands in, as the title bar draws blue for a bad
        ``border_color``.  Checked after expansion, so a variable holding
        markup is judged too.
        """
        from termapy.config import check_cfg_value
        from termapy.variables import expand_vars

        fmt = expand_vars(self.ctx, cfg_value(self.cfg, "echo_fmt"))
        if check_cfg_value("echo_fmt", fmt) is None:
            return fmt
        return expand_vars(self.ctx, DEFAULT_CFG["echo_fmt"])

    def dispatch_full(
        self,
        cmd: str,
        *,
        log: Callable[[str, str], None] | None = None,
        echo_markup: Callable[[str], None] | None = None,
        status: Callable[[str, str], None] | None = None,
        serial_write: Callable[[bytes], None] | None = None,
        is_connected: Callable[[], bool] | None = None,
        eol_label: Callable[[str], str] | None = None,
        report: bool = True,
    ) -> CmdResult:
        """Route a raw command through the full pipeline.

        Decides: /term.raw -> directives -> REPL command -> serial command.
        Applies transforms and sends via callbacks. This is the testable
        core that app.py's ``_dispatch_single`` delegates to.

        Args:
            cmd: Raw command string (may have REPL prefix).
            log: Log callback - log(direction, text).
            echo_markup: Display markup text on screen.
            status: Show status message - status(text, color).
            serial_write: Send encoded bytes to serial port.
            is_connected: Returns True if serial port is open.
            eol_label: Format a line ending string for display.
            report: Show a failure here; ``dispatch``'s, on every path.

        Returns:
            CmdResult with success/error status and elapsed time.
        """
        # The entry point's plugin check (registry plugin-reload-between-entries).
        # A line that answers with a JSON envelope carries what the reload
        # printed in its output_lines instead (envelope-is-the-whole-answer).
        held = self.reload_changed_plugins(hold=self._line_wants_json(cmd))
        if held:
            self._held_reload_lines = held
        try:
            return self._route_full(
                cmd,
                log=log,
                echo_markup=echo_markup,
                status=status,
                serial_write=serial_write,
                is_connected=is_connected,
                eol_label=eol_label,
                report=report,
            )
        finally:
            if held:
                # A line that answered without an envelope prints them after.
                for line in self._held_reload_lines:
                    self.write(line)
                self._held_reload_lines = []

    def _route_full(
        self,
        cmd: str,
        *,
        log: Callable[[str, str], None] | None,
        echo_markup: Callable[[str], None] | None,
        status: Callable[[str, str], None] | None,
        serial_write: Callable[[bytes], None] | None,
        is_connected: Callable[[], bool] | None,
        eol_label: Callable[[str], str] | None,
        report: bool,
    ) -> CmdResult:
        """``dispatch_full``'s routing, after the entry point's plugin check; the arguments are its own."""
        prefix = self.prefix
        _log = log or (lambda _d, _t: None)
        _echo = echo_markup or (lambda _t: None)
        _status = status or (lambda _t, _c: None)
        # A failure line, silent when the caller answers with the result.
        _fail_status = _status if report else (lambda _t, _c: None)

        def _announce(line: str, *, eol: Callable[[str], str] | None = None) -> None:
            """Record and show an input line this dispatch has accepted.

            Every route through here -- ``/term.raw``, a directive, a slash
            command, a device line -- announces the same way, through the
            one builder, so the user's ``echo_fmt`` governs all of them.

            The CALLER decides whether to announce at all: the slash
            paths ask ``echo_repl_on`` and the device path ``self.echo``,
            two deliberately separate flags, and collapsing that choice
            in here would merge them.

            Args:
                line: The line as the user typed it, prefix included.
                eol: Renders the line ending visibly, for a device line
                    under ``eol_markers``; ``None`` for a slash command,
                    which sends none.
            """
            _echo(self.format_echo_markup(line, eol))

        # REPL/slash-command echo (/cfg, /help, /term.raw, directives, warnings)
        # is governed by echo_repl -- distinct from device-command echo
        # (self.echo / cfg echo), which fires on the bare-line path.
        # .get: a context built without _init_flags (some tests) lacks it.
        # Note: a script starts with echo_repl forced off (saved/restored
        # around the outermost script -- see start_script /
        # _script_session), so a script's slash-commands are quiet by
        # default but a script can re-enable echo explicitly.
        echo_repl_on = self.ctx.ns("flags").get("echo_repl", False)

        # 1. /term.raw: the text exactly as typed goes to its handler, the
        #    one /term.raw in every frontend.  Not through dispatch(), which
        #    would strip leading spaces and --flags and expand {seq}
        #    templates in it; through the capability gate all the same.
        #    A bare "/term.raw " falls through, so dispatch renders the usage line.
        raw_opener = f"{prefix}{RAW_COMMAND} "
        raw_text = cmd[len(raw_opener) :] if cmd.startswith(raw_opener) else ""
        raw_plugin = self.commands.get(RAW_COMMAND)
        if raw_text and raw_plugin is not None:
            _log(">", cmd)
            if echo_repl_on:
                _announce(cmd)
            refusal = self._capability_refusal(raw_plugin, RAW_COMMAND)
            result = (
                CmdResult.fail(msg=refusal)
                if refusal is not None
                else raw_plugin.handler(self.ctx, raw_text)
            )
            if report and not result.success:
                self.write(result.err_msg, ERROR_COLOR)
            return result

        # 2. Pre-dispatch directives (e.g. $(VAR) = value -> /var.set)
        result = self.run_directives(cmd)
        if result.action == "rewrite":
            _log(">", cmd)
            if echo_repl_on:
                _announce(cmd)
            return self.dispatch(result.payload, report=report)
        if result.action == "warn":
            _log(">", cmd)
            if echo_repl_on:
                _announce(cmd)
            _status(f"Warning: {result.payload}", "yellow")
            # Internal: warnings come back without a value to capture.
            return CmdResult.ok(value="")
        if result.action == "error":
            _log(">", cmd)
            if echo_repl_on:
                _announce(cmd)
            _fail_status(f"Error: {result.payload}", ERROR_COLOR)
            return CmdResult.fail(msg=result.payload)

        # 3. REPL command (starts with prefix)
        if cmd.startswith(prefix):
            repl_cmd = cmd[len(prefix) :].strip()
            _log(">", f"{prefix}{repl_cmd}")
            if echo_repl_on and not _asks_silent(repl_cmd):
                _announce(f"{prefix}{repl_cmd}")
            # Read off the line as typed, before a transform can put a > in it.
            repl_cmd = self._redirected(repl_cmd)
            if self.has_repl_transforms:
                if not self.command_has_raw_args(repl_cmd):
                    try:
                        repl_cmd = self.transform_repl(repl_cmd)
                    except ValueError as e:
                        _fail_status(str(e), ERROR_COLOR)
                        return CmdResult.fail(msg=str(e))
            return self.dispatch(repl_cmd, report=report)

        # 4. Non-prefix line -> rewrite to /term.send <text> and dispatch.
        #    Goal: every dispatched action has a discoverable slash-command
        #    name (/help, /search, MCP catalog).  /term.send is the
        #    literal-bytes primitive; transforms + connect-check live in
        #    this fallthrough only -- /term.send (called directly) gets
        #    predictable literal-bytes semantics for LLMs and scripts.
        #
        # Strip universal level flags (--silent/--quiet/--normal/--verbose)
        # BEFORE transforms/serial-send so the flag never reaches the
        # device.  The prefix path strips inside dispatch(); the bare path
        # had no equivalent until this line, so flags leaked onto the
        # wire for bare device commands in request_mode.  Save/restore
        # _call_level so the override is scoped to this one dispatch.
        cmd, bare_level = _strip_level_flags(cmd)
        saved_bare_call_level = self.ctx._call_level
        if bare_level is not None:
            self.ctx._call_level = bare_level
        if self.has_serial_transforms:
            try:
                cmd = self.transform_serial(cmd)
            except ValueError as e:
                _fail_status(str(e), ERROR_COLOR)
                return CmdResult.fail(msg=str(e))

        # Skip the legacy plain-text echo when request_mode is on -- the
        # executor will render a JSON-form request envelope instead so
        # the session log stays all-JSON in that mode.  Same intent
        # ("show what was typed"), different rendering.
        #
        # Read the live echo flag (``self.echo``), not ``cfg["echo"]``
        # -- so ``/echo`` governs bare device commands the same way it
        # governs slash commands (which read the flag above).  The cfg key
        # seeds the flag at init; the flag is the session truth.  An empty
        # line is echoed too: it sends a bare line ending (send_bare_enter,
        # a blank line in a paste), and the echo is how the user sees it went.
        if self.echo and not cfg_value(self.cfg, "request_mode"):
            _announce(cmd, eol=eol_label)

        if is_connected and not is_connected():
            _fail_status(state_message("serial_connected", self.prefix), ERROR_COLOR)
            return CmdResult.fail(msg=state_message("serial_connected", self.prefix))

        # A change to the device the session may not make never reaches the
        # wire, whatever validate_typed_args says.
        refused = self._refuse_device_change(cmd)
        if refused is not None:
            _fail_status(refused.error, ERROR_COLOR)
            return refused

        # Opt-in typed-arg validation against the active profile.  Off by
        # default so a typist gets raw wire access -- device errors are
        # the source of truth.  Turn on (cfg key ``validate_typed_args``)
        # to short-circuit bad args locally with the same vocabulary the
        # MCP path uses.  Skips silently when no profile is loaded or
        # the command isn't a profile entry.
        if cfg_value(self.cfg, "validate_typed_args"):
            fail = self._validate_bare_typed_args(cmd)
            if fail is not None:
                # Shown as if the device had replied with the error.
                _fail_status(fail.error, ERROR_COLOR)
                return fail

        # Bridge dispatch_full's serial_write callback into ctx for the
        # handler.  Hosts (CLITerminal, MCPHost) wire both to the same
        # SerialPort so this is a no-op in production; tests that pass a
        # mock serial_write to dispatch_full now reach the handler too.
        saved_serial_write = self.ctx.serial.write
        if serial_write is not None:
            self.ctx.serial.write = serial_write
        try:
            # When request_mode is on, run the bare command through the
            # request/response executor and emit a JSON envelope.  In
            # MCP mode the profile executor (mcp/server.py) runs first
            # and short-circuits for profile-mapped commands, so this
            # hook only sees commands the profile didn't claim.  In
            # TUI/CLI there's no profile executor on this path, so
            # request_mode applies to every bare command.
            if cfg_value(self.cfg, "request_mode") and self.ctx.serial.write is not None:
                return self._exec_request_mode(cmd)
            # ``--json`` is the per-call form of that dial: a bare device
            # line carrying it is ONE request/response, not a fire-and-
            # forget send wrapped in /term.send's envelope (which answers
            # before the device does, so the reply would land in the
            # scrollback instead of in ``value``).
            bare, wants_json = _strip_json_flag(cmd)
            if wants_json and self.ctx.serial.write is not None:
                return self._exec_request_mode(bare)
            if not cmd:
                # Empty bare line from send_bare_enter: send just the
                # configured line ending.  /term.send rejects empty args, so
                # handle it here -- symmetric with the request_mode empty-line
                # path above.  (Reached only when a frontend forwards an empty
                # line, which it does only when send_bare_enter is set.)
                if self.ctx.serial.write is not None:
                    # No handler's guard out here: a failed write must
                    # come back as a result, not raise into the caller's
                    # worker thread.
                    try:
                        self.ctx.serial.send("")
                    except (OSError, UnicodeError, LookupError) as e:
                        _fail_status(f"Send error: {e}", ERROR_COLOR)
                        return CmdResult.fail(msg=f"Send error: {e}")
                return CmdResult.ok(value="")
            return self.dispatch(f"term.send {cmd}", report=report)
        finally:
            self.ctx.serial.write = saved_serial_write
            self.ctx._call_level = saved_bare_call_level

    # -- REPL dispatch ---------------------------------------------------------

    def add_post_dispatch_observer(
        self,
        cb: Callable[[str, CmdResult], None],
    ) -> Callable[[], None]:
        """Register ``cb(line, result)`` to fire after every outermost dispatch().

        Used by ``/run.record`` (and any future feature that wants the
        same stream -- audit log, repeat-last-successful, etc.).  A
        dispatch from inside a handler (``ctx.internal.dispatch``) is part
        of the outer command and never reaches an observer.

        Args:
            cb: Callable invoked with the dispatched line and its
                ``CmdResult``.  Fired even for failed dispatches; the
                subscriber decides what to do with the failure.

        Returns:
            The call that takes the observer out again; a second call does
            nothing.
        """
        self._post_dispatch_observers.append(cb)

        def remove() -> None:
            if cb in self._post_dispatch_observers:
                self._post_dispatch_observers.remove(cb)

        return remove

    def read_state(self, name: str) -> CmdResult:
        """Run a state command bare for its answer: nothing printed, its view kept (``Command.state``).

        The ordinary dispatch path, so the capability gate still answers
        (``Disconnected.`` is the state) and a handler that raises comes
        back as a failure, at the silent level so a handler's own prose
        goes nowhere.  ``_wants_data`` is forced off so the page reads the
        same in every frontend; the outer command's flags survive, since
        dispatch clears them on its way out.  A read inside a read is
        refused, so a tagged command whose bare form runs ``/help`` cannot
        recurse.

        Args:
            name: The command's name, without its prefix.

        Returns:
            The result, with its ``view`` when it has one.
        """
        if self._reading_state:
            return CmdResult.fail(msg="Already reading a command's state.")
        ctx = self.ctx
        saved = (ctx._call_level, ctx._wants_data, ctx._active_flags)
        ctx._call_level = "silent"
        ctx._wants_data = False
        self._reading_state = True
        self._handler_depth += 1
        try:
            return self._dispatch_inner(name)
        finally:
            self._handler_depth -= 1
            self._reading_state = False
            ctx._call_level, ctx._wants_data, ctx._active_flags = saved

    def setting_command(self, line: str) -> str | None:
        """The setting a button running ``line`` shows: ``port.dtr`` for ``port.dtr toggle``.

        A button reads its value from its own command, so the line must
        toggle or cycle one setting on a command whose bare form reports it
        (``Command.state``): what the button shows is what typing the bare
        command answers.

        Args:
            line: The button's command, without its prefix.

        Returns:
            The command's name, or None when the line is not ``<cmd> toggle``
            or ``<cmd> cycle`` on a state command.
        """
        words = line.split()
        if len(words) != 2 or words[1].lower() not in (SETTING_TOGGLE, SETTING_CYCLE):
            return None
        plugin = self.plugin_for(line)
        return plugin.name if plugin is not None and plugin.state else None

    def setting_keys(self, line: str) -> frozenset[str]:
        """The config keys the setting a button running ``line`` is kept in: its command's ``cfg=`` declaration.

        Args:
            line: The button's command, without its prefix.

        Returns:
            The key paths, empty when the line is no setting's toggle or cycle.
        """
        name = self.setting_command(line)
        plugin = self.commands.get(name) if name is not None else None
        return frozenset(plugin.cfg) if plugin is not None else frozenset()

    def setting_read(self, line: str) -> CmdResult | None:
        """The bare command's answer for the setting a button running ``line`` shows; None when it shows none.

        One read gives the button its ``{value}`` (``shown_value``) and its
        tooltip's state lines (``setting_tip``).  It runs a handler on the
        shared context, so the caller holds whatever serializes the
        frontend's dispatches.

        Args:
            line: The button's command, without its prefix.
        """
        name = self.setting_command(line)
        return None if name is None else self.read_state(name)

    def setting_peek(self, line: str) -> object:
        """The value a click on a button running ``line`` sets, when the line cycles a setting: its ``Command.peek``.

        A toggle's other value comes from its read, so this answers only a
        cycle.  The peek changes nothing; one that raises is logged once
        and answers None, so a tooltip never breaks the refresh.  The
        caller holds what serializes dispatches, as for ``setting_read``.

        Args:
            line: The button's command, without its prefix.

        Returns:
            The value, or None for a toggle, no setting, or a cycle that
            would be refused (no port).
        """
        name = self.setting_command(line)
        if name is None or line.split()[-1].lower() != SETTING_CYCLE:
            return None
        peek = self.commands[name].peek
        if peek is None:
            return None
        try:
            return peek(self.ctx)
        except Exception:  # a plugin's peek: the tooltip goes without its Click line
            diag_log.exception("peek for %s raised", name, once=("peek", name))
            return None

    def action_tip(self, tip: str, line: str) -> ActionTip:
        """An action button's tooltip parts: the line a click runs, and the config keys that command reads, with their values.

        Built from what the command declares (``cfg=``, ``safety``), so a
        button needs no description of its own: ``/port.reset.soft`` shows
        ``reset_soft`` and that it is destructive.  A value that runs a
        ``.run`` file shows its first commands; a list or a dict, which
        fits no line, shows its size (``custom_buttons  8 entries``).
        Reads the config and the script only, never the device, so it can
        run at every hover.

        Args:
            tip: The button's own tooltip; ``""`` for none.
            line: The button's command as a click runs it, its prefix
                included; a line without it is device text.
        """
        prefix = self.prefix
        plugin = self.plugin_for(line[len(prefix) :]) if line.startswith(prefix) else None
        run_folder = self.ctx.fs.folder(RUN)
        rows = [_tip_row("Click", line, prefix, run_folder)]
        for key in plugin.cfg if plugin is not None else ():
            raw = cfg_value(self._cfg_data, key)
            if isinstance(raw, (list, dict)):
                value = counted(len(raw), "entry", "entries")
            else:
                value = value_text(raw).strip()
            rows.append(_tip_row(key, value, prefix, run_folder))
        safety = plugin.safety if plugin is not None and plugin.safety != "safe" else ""
        return ActionTip(tip, tuple(rows), safety)

    def setting_text(self, line: str) -> str:
        """What a button running ``line`` shows for ``{value}``: its setting, as the bare command answers it.

        Read through ``read_state`` and spelled by ``value_text``, so the
        button reads what ``$(X) <- cmd`` captures.  ``-`` when the line is
        no setting's toggle or cycle, the read fails (``/port.dtr`` with the
        port closed is ``Disconnected.``) or it answers no value.

        Args:
            line: The button's command, without its prefix.
        """
        return shown_value(self.setting_read(line))

    def dispatch(self, line: str, *, report: bool = True) -> CmdResult:
        """Parse and dispatch a REPL command (prefix already stripped).

        Splits the line into command name and args, expands sequence
        templates in the args, then invokes the matching plugin handler.
        Fires registered post-dispatch observers with ``(line, result)``
        before returning -- for the outermost dispatch only, so observers
        see every line a user or script issues, including capability-gate
        failures and unknown-command errors, and never a dispatch from
        inside a handler.

        Args:
            line: Command string without the REPL prefix (e.g. "grep error").
            report: Print a failure here.  False when the caller answers
                with this result (a forwarder, a redirect, a capture): its
                own exit prints the failure, once (registry
                ``failure-reported-once``).

        Returns:
            CmdResult with success/error status and elapsed time.
        """
        result = self._dispatch_inner(line, report=report)
        # A dispatch from inside a handler (a bare parent forwarding to its
        # listing, a ``.help`` leaf running ``/help``) is part of the outer
        # command, not a second line: ``/run.record`` writes what was
        # typed, and a replay runs each command once.
        if self._handler_depth == 0:
            for post_dispatch_observer in self._post_dispatch_observers:
                # An observer is plugin code: a bug in one must not break dispatch.
                try:
                    post_dispatch_observer(line, result)
                except BoundaryException as e:
                    diag_log.exception("post-dispatch observer %r raised", post_dispatch_observer)
                    self.write(
                        f"Observer error: {type(e).__name__}: {e}{diag_log.traceback_note()}",
                        ERROR_COLOR,
                    )
        return result

    def _dispatch_inner(self, line: str, *, report: bool = True) -> CmdResult:
        """Original dispatch body -- pure dispatch logic, no observers.

        Extracted from ``dispatch()`` so the observer fire-site is one
        place at the wrapper level, not duplicated at every early return.
        ``report`` is ``dispatch``'s.
        """
        parts = line.split(None, 1)
        if not parts:
            plugin = self.commands.get("help")
            if plugin:
                plugin.handler(self.ctx, "")
            # Bare-empty dispatch: fell through to help; nothing
            # scriptable to capture here.
            return CmdResult.ok(value="")
        name = parts[0].lower()
        raw_args = parts[1] if len(parts) > 1 else ""
        if self.command_has_raw_args(name):
            # A raw_args command takes its text as written, past the one
            # blank after the name: /term.send carries a device line, and
            # split() would drop that line's indentation with the separator.
            rest = line.lstrip()[len(parts[0]) :]
            raw_args = rest[1:] if rest[:1].isspace() else rest
        args = self._expand_template(raw_args)

        # The suffix forms of the level and --json, read off the name when
        # no command claims the whole of it.
        name, call_level, suffix_json = self.split_suffixes(name)
        # A command line given as cmd= keeps its own flags: every flag below
        # is read from the text before it, and the line rejoins at the params.
        args, command_line = _split_command_arg(self.commands.get(name), args)
        # Universal --json flag: stripped before the plugin check (unlike
        # the level flags) so an unknown command still answers with a JSON
        # envelope rather than leaking the flag into the error message.
        args, wants_json = _strip_json_flag(args)
        wants_json = wants_json or suffix_json

        # Request mode is the SESSION's structured dial, and from the
        # user's seat the device/termapy demarcation is invisible: with
        # ``/term.request on`` the whole session answers in JSON -- bare
        # device commands as request/response envelopes (see
        # ``_exec_request_mode``) and termapy commands as result
        # envelopes here.  ``--json`` remains the per-call form of the
        # same thing for a normal-mode session.  MCP is carved out of
        # the RENDERING only: its host already delivers ``data`` on the
        # outer response envelope, so printing a second envelope into
        # ``output_lines`` would duplicate exactly what the unified
        # envelope removed.
        if not wants_json and cfg_value(self.cfg, "request_mode"):
            from termapy.variables import launch_var

            wants_json = launch_var("FRONT_END") != "mcp"
        # The envelope belongs to the OUTERMOST command that asked for one.
        # A dispatch inside an open envelope (bare_sub / space-form
        # redirect, a handler's ctx.internal.dispatch) must not emit its
        # own: that wrapped the whole /mem.info envelope -- escaped -- inside
        # /mem's output_lines under request mode.  Suppressed, the inner
        # command's prose is captured by the outer JSON collector and its
        # CmdResult propagates: one envelope, the right contents.
        if wants_json and self._open_envelopes:
            wants_json = False
        # Prose captured during a JSON-mode dispatch; ships in the
        # envelope's ``output_lines``.  Stays empty for converted
        # commands (they skip prose via ``_wants_data``) and on error paths
        # that never ran the handler.
        json_output_lines: list[str] = []

        # ``call_level`` came from a ``.<level>`` suffix (split_suffixes
        # above); a ``--<level>`` flag is read with the plugin below.
        plugin = self.commands.get(name)

        def _finish(result: CmdResult) -> CmdResult:
            """The single exit: envelope in JSON mode, red line otherwise.

            EVERY dispatch return funnels through here -- capability gate,
            flag/param errors, level conflicts, unknown commands, and the
            normal path -- so JSON mode can never leak a prose error.  An
            agent branches on the ``error`` field; a failure that answers
            outside the envelope is invisible to it.

            In JSON mode the envelope IS the command's answer -- the
            terminal twin of the MCP response, minus the two host-collected
            keys (captured_artifacts / async_events) that have no collector
            here.  It replaces the red error line: error is a field, not a
            second rendering.  Emitted on the result channel (quiet+), so
            ``--json --silent`` stays silent and scripts still read
            ``value``.  The per-call level may already have been restored
            by dispatch's finally, so it is re-applied around the emission.
            Reads ``wants_json`` / ``call_level`` / ``args`` /
            ``json_output_lines`` at call time.

            Outside JSON mode a result's view (``CmdResult.table``'s
            table) is printed here too -- see ``_render_view``.  Either
            way the view is stripped: it never leaves dispatch.

            The red line is printed only when this dispatch ``report``s:
            a caller that answers with the result prints it at its own
            exit, so a forwarded or captured failure shows once and keeps
            its ``error`` for the envelope.

            A state read (``read_state``) takes the result as it is: the
            help page renders it, so nothing prints here and the view stays.
            """
            if self._reading_state:
                return result
            if wants_json:
                self._emit_json_envelope(
                    f"{self.prefix}{name} {args}".rstrip(),
                    result,
                    json_output_lines,
                    call_level=call_level,
                )
                return replace(result, view=None) if result.view is not None else result
            if report and not result.success and result.error:
                self._report_failure(result.err_msg, f"{name} {args}".rstrip())
            return self._render_view(result, call_level)

        if plugin:
            refusal = self._capability_refusal(plugin, name)
            if refusal is not None:
                return _finish(CmdResult.fail(msg=refusal))
            if plugin.maturity == "prototype" and not self._reading_state:
                self._note_prototype(name)
            # Universal level-flag pre-pass: strip --silent/--quiet/--normal/
            # --verbose before per-command flag parsing so every command
            # accepts them without declaring them.  Suffix and flag must
            # not disagree (typo guard).
            args, flag_level = _strip_level_flags(args)
            if flag_level is not None:
                if call_level is not None and call_level != flag_level:
                    return _finish(
                        CmdResult.fail(
                            msg=f"Conflicting output level: .{call_level} and --{flag_level}"
                        )
                    )
                call_level = flag_level
            args, active_flags, flag_error = _parse_flags(args, plugin.flags)
            if flag_error:
                return _finish(CmdResult.fail(msg=flag_error))
            subcommand_error = self._flag_names_subcommand(name, args, plugin)
            if subcommand_error:
                return _finish(CmdResult.fail(msg=subcommand_error))
            if command_line:
                args = " ".join(part for part in (args.strip(), command_line) if part)
            # Declarative params: parse/coerce/validate before touching the
            # context, so a bad-argument failure returns without having
            # mutated ctx.  Commands with no declared params opt out entirely
            # (bound stays empty; args passes through unchanged).
            bound_params: dict = {}
            if plugin.params:
                # $(*NAME) resolves HERE -- after the level-flag strip and the
                # flag parse above, at the one point where a token list still
                # exists un-re-joined.  That ordering is what makes the arity-1
                # guarantee hold: a resolved value can neither fork into extra
                # arguments nor turn into a flag, keyword, or {seq} template.
                # raw_args commands opt out -- their contract is that values
                # arrive literal.  Lazy import: repl is core, var is a builtin.
                from termapy.variables import deref_ref

                bound_params, param_error = parse_params(
                    plugin.params,
                    args,
                    deref=None if plugin.raw_args else lambda ref: deref_ref(self.ctx, ref),
                )
                if param_error:
                    return _finish(
                        CmdResult.fail(
                            msg=format_usage(
                                self.prefix,
                                name,
                                plugin,
                                detail=f"{self.prefix}{name}: {param_error}",
                            )
                        )
                    )
            self.ctx._active_flags = active_flags
            # Save+restore the level (rather than reset to None) so a
            # nested dispatch inside the handler -- e.g. /run cascading
            # into the script's commands -- inherits this call's level.
            # _bound_params follows the same save/restore discipline (NOT the
            # _active_flags set-then-clear) so a nested ctx.dispatch() can't
            # strand the outer command's parsed params.
            saved_bound_params = self.ctx._bound_params
            self.ctx._bound_params = bound_params
            saved_call_level = self.ctx._call_level
            if call_level is not None:
                self.ctx._call_level = call_level
            # _wants_data follows the same save/restore discipline: nested
            # dispatch inside the handler inherits this call's preference,
            # and the outer value (True for the whole session under MCP)
            # is restored on the way out.
            saved_wants_data = self.ctx._wants_data
            if wants_json:
                self.ctx._wants_data = True
            handler = self._bare_handler(plugin, args) or plugin.handler
            self._handler_depth += 1
            self._open_envelopes += wants_json
            try:
                t0 = time.perf_counter()
                if self.ctx.output_level == "silent":
                    with self._io_redirected(lambda text, color=None: None, lambda text: None):
                        result = handler(self.ctx, args)
                elif wants_json:
                    # JSON mode's collector: the envelope must BE the whole
                    # answer, so a handler's prose is captured into
                    # ``output_lines`` instead of printing above the
                    # envelope (an unconverted command like /help otherwise
                    # answers half on screen, half in JSON -- with the half
                    # in JSON empty).  Same swap discipline as silent mode;
                    # markup is flattened to plain text, since Rich tags
                    # are display syntax, not data.
                    captured_lines: list[str] = []

                    def _capture_plain(text: str, color: str | None = None) -> None:
                        captured_lines.append(str(text))

                    def _capture_markup(text: str) -> None:
                        captured_lines.append(markup_to_plain(str(text)))

                    with self._io_redirected(_capture_plain, _capture_markup):
                        result = handler(self.ctx, args)
                    json_output_lines = captured_lines
                else:
                    result = handler(self.ctx, args)
                if not isinstance(result, CmdResult):
                    # A handler answers with a CmdResult (registry
                    # handler-returns-cmdresult).  A missing return is a
                    # failure, never an empty success that hides it.
                    result = CmdResult.fail(
                        msg=f"{self.prefix}{name} returned {type(result).__name__}, not a CmdResult"
                    )
                result.elapsed_s = time.perf_counter() - t0
            # UsageError: the handler rejected its arguments.  The usage
            # line is rendered HERE, from the registered synopsis and the
            # active prefix -- the single owner that keeps errors, /help,
            # and a re-configured prefix in agreement (handlers never
            # hand-write "Usage:" strings).  Must precede the broad
            # BoundaryException catch below.
            except UsageError as e:
                result = CmdResult.fail(msg=format_usage(self.prefix, name, plugin, e.detail))
            # MissingCapability is the structural backstop for
            # "handler called a capability-gated handle method but didn't
            # declare the capability in Command.needs".  Surface it with
            # the handle's own clear message rather than wrapping it as
            # a generic plugin error.
            except MissingCapability as e:
                result = CmdResult.fail(msg=str(e))
            # Plugin handlers are third-party code and can raise
            # anything else.  BoundaryException signals the reviewed
            # broad catch; the failure ships back in a CmdResult.
            except BoundaryException as e:
                diag_log.exception("command raised: %s %s", name, args)
                result = CmdResult.fail(
                    msg=f"Plugin error ({name}): {type(e).__name__}: {e}{diag_log.traceback_note()}"
                )
            finally:
                self._handler_depth -= 1
                self._open_envelopes -= wants_json
                self.ctx._active_flags = set()
                self.ctx._bound_params = saved_bound_params
                self.ctx._call_level = saved_call_level
                self.ctx._wants_data = saved_wants_data
        else:
            # A renamed command names its new name, else the nearest ones.
            from termapy.migration import renamed

            current = renamed(name)
            meant = [current] if current else closest(name, list(self.commands))
            hint = did_you_mean(meant, prefix=self.prefix)
            result = CmdResult.fail(msg=f"Unknown command: {name}{hint}")
        return _finish(result)

    # -- Engine helpers (exposed to plugins via PluginContext) -----------------

    def reset_session(self) -> None:
        """Forget what this session did: a config load's first step.

        The namespaces go, user variables among them, and the once-a-session
        prototype notes start over (registry ``config-load-deterministic``).
        A running script keeps the SESSION_* moment it froze, since the rest
        of its lines may still read it.
        """
        from termapy.variables import clear_start_time_vars

        self.ctx._reset_namespaces()
        self._prototypes_noted.clear()
        if not self.in_script:
            clear_start_time_vars()

    def replace_cfg(self, cfg: dict, path: str) -> None:
        """Replace config wholesale (called by app on load/edit)."""
        self._cfg_data.clear()
        self._cfg_data.update(cfg)
        self.config_path = path

    def store_cfg(self, key: str, new_val: object) -> None:
        """Put a session value in the config, and in the session flag it starts.

        ``key`` is a top-level key, a path (``json_fmt.indent``) or a nested
        key's unique leaf (``baud_rate``, which lives in cfg["serial"]).  It
        lands where ``defaults.cfg_slot`` finds it, the top level first, else
        in its section, so callers stay oblivious to nesting.
        """
        path = cfg_key_path(key) or key
        section, _, leaf = path.rpartition(".")
        if key in self._cfg_data or not section:
            container, leaf = self._cfg_data, key
        else:
            container = self._cfg_data.setdefault(section, {})
        container[leaf] = new_val
        if leaf in SESSION_FLAG_KEYS:
            self.ctx.ns("flags")[leaf] = new_val

    def _apply_cfg(self, key: str, new_val: object) -> None:
        """Apply a config change for this session (not saved to disk).

        ``/cfg.save`` and the config editor's Save write changes to disk,
        each over the file as written, which keeps $(env.NAME) templates in
        it intact.  Prints
        nothing: the command that applied the change answers with the value
        (registry ``setting-reply-is-value``).
        """
        self.store_cfg(key, new_val)
        if self._after_cfg:
            self._after_cfg(key, new_val)

    def _expand_template(self, text: str) -> str:
        """Expand ``{seqN}``, ``{starttime}``, ``{elapsed}``.

        Reads the seq counter state from ``ctx.ns("seq")``.  Integer keys are
        counters; the string keys ``_start_time`` / ``_start_perf`` hold the
        frozen stamp for ``{starttime}`` and the raw monotonic clock behind
        ``{elapsed}``.

        Every command expands its line on the thread it runs on, a worker
        reading a setting among them, so the namespace is read through one
        copy and only the counters the line changed are written back, in one
        update, the whole step under ``_seq_lock``: a line with no ``{seq}``
        writes nothing, and two ``{seq1+}`` at once never lose an increment
        (registry ``seq-expansion-atomic``).  Until 2026-12-03 every line
        deleted the counters and wrote them back, and the free-threaded
        builds caught a reader in between.
        """
        with self._seq_lock:
            seq_ns = self.ctx.ns("seq")
            snapshot = seq_ns.copy()
            start_perf = snapshot.get("_start_perf")
            elapsed_s = None if start_perf is None else time.monotonic() - start_perf
            counters = {k: v for k, v in snapshot.items() if isinstance(k, int)}
            result, new_counters = expand_template(
                text, counters, snapshot.get("_start_time", ""), elapsed_s=elapsed_s
            )
            changed = {k: v for k, v in new_counters.items() if counters.get(k) != v}
            if changed:
                seq_ns.update(changed)
        return result

    # -- Transform chains ------------------------------------------------------

    @property
    def has_repl_transforms(self) -> bool:
        """True if any plugin registered a REPL transform."""
        return bool(self._registry.repl_transforms())

    @property
    def has_serial_transforms(self) -> bool:
        """True if any plugin registered a serial transform."""
        return bool(self._registry.serial_transforms())

    def transform_repl(self, line: str) -> str:
        """Run all REPL transforms in load order."""
        for repl_transform in self._registry.repl_transforms():
            line = repl_transform(self.ctx, line)
        return line

    def transform_serial(self, line: str) -> str:
        """Run all serial transforms in load order."""
        for serial_transform in self._registry.serial_transforms():
            line = serial_transform(self.ctx, line)
        return line

    # -- Scripting ------------------------------------------------------------

    def start_script(self, args: str) -> tuple[Path | None, CmdResult]:
        """Validate and prepare for script execution.

        Resolves the filename (checking run/ dir as fallback), validates
        nesting depth, and resets sequence counters.

        Args:
            args: Filename string from the /run command.

        Returns:
            Tuple of (resolved Path, CmdResult). Path is None on failure.
        """
        filename = args.strip()
        if not filename:
            # Runs on the script thread (outside the dispatch try), so
            # format directly instead of raising UsageError.
            run_cmd = self.commands.get("run")
            msg = (
                format_usage(self.prefix, "run", run_cmd)
                if run_cmd
                else f"Usage: {self.prefix}run <filename>"
            )
            return None, CmdResult.fail(msg=msg)
        if not self.ctx.capabilities.filesystem_unconfined:
            # Provenance sandbox (same policy as ctx.fs.resolve): a confined
            # caller (MCP) resolves scripts ONLY inside the per-config run/
            # dir -- no cwd probe, no absolute paths, no ``..`` escape.  The
            # operator branch below keeps the historical cwd-first chain.
            # Adding the extension keeps the path in the folder resolve()
            # checked, so containment holds.
            try:
                path = default_file_name(self.ctx.fs.resolve(filename, RUN), FOLDER_EXTS[RUN])
            except MissingCapability as e:
                return None, CmdResult.fail(msg=str(e))
            if not path.is_file():
                hint = file_suggestion(self.scripts_dir, filename, FOLDER_EXTS[RUN])
                return None, CmdResult.fail(msg=f"File not found: {filename}{hint}")
        else:
            # The name as typed (cwd), then in run/; either may leave off
            # .run (registry ``file-name-default-ext``).
            path = default_file_name(filename, FOLDER_EXTS[RUN])
            if not path.is_file():
                path = default_file_name(self.scripts_dir / Path(filename).name, FOLDER_EXTS[RUN])
            if not path.is_file():
                hint = file_suggestion(self.scripts_dir, filename, FOLDER_EXTS[RUN])
                return None, CmdResult.fail(msg=f"File not found: {filename}{hint}")
        if self._script_depth >= self._max_script_depth:
            return None, CmdResult.fail(
                msg=f"Script nesting too deep ({self._max_script_depth} levels). Use {self.prefix}stop first."
            )
        # One outermost script at a time.  A nested /run reaches here on
        # the SAME thread as the run in progress (it executes inline via
        # _script_run), so thread identity separates legitimate nesting
        # from a second launch -- the picker, a button, another frontend --
        # which would interleave two command streams onto one device and
        # one shared PluginContext.
        if self._script_depth > 0 and threading.get_ident() != self._script_owner:
            running = self._script_stack[0] if self._script_stack else "a script"
            return None, CmdResult.fail(
                msg=f"A script is already running ({running}). Use {self.prefix}stop first."
            )
        # Read once here, so a file that is no script is refused before it
        # counts as running; ``run_script`` reads the lines it runs.
        try:
            read_script_text(path)
        except (OSError, ValueError) as e:
            return None, CmdResult.fail(msg=f"Script error: {e}")
        outermost = self._script_depth == 0
        if outermost:
            self._script_stop.clear()
            self._script_owner = threading.get_ident()
            self._failures = []
        self._script_depth += 1
        self._script_stack.append(path.name)
        if outermost:
            # Here and nowhere else, so every launch starts a script the same
            # way (registry ``script-start-one-way``).
            from termapy.variables import set_start_time_vars

            set_start_time_vars()
            # on_script_start fires for the outermost script only.  The seq
            # plugin clears counters and refreshes {starttime} from its hook.
            self.fire_lifecycle("on_script_start")
            # A script's expects answer to its own run.  A line left from
            # before it -- a reply nothing consumed, minutes old -- would
            # satisfy its first /expect and shift every match after it by
            # one (found 2026-10-31, when a stale OK passed a fail=ERROR).
            self.clear_recent_lines()
            # A script's slash-commands live in a file, so echoing each
            # back (echo_repl) is noise -- default it off for the run.  A
            # script that WANTS to show its commands re-enables it with
            # /term.echo_repl on; the user's interactive value is saved
            # here and restored when the outermost script ends.  Device
            # echo (self.echo) is untouched, so device commands still echo.
            self.hold_script_echo()
        self.ctx.io.status(f"Running script: {filename}")
        # Caller pairs this with the resolved Path; auto-resolve gives
        # absolute string at the value site.
        return path, CmdResult.ok(value=path)

    # -- Script blocking command handlers ----------------------------------------

    def _script_run(self, name: str, args: str, sctx: ScriptCtx) -> CmdResult:
        """Handle /run and /run.profile in scripts - nested execution.

        Flags on /run are declared on the registered hook (see
        app.py/cli.py), but scripts bypass dispatch() and call us
        directly, so we strip flags here using the same parser.  The
        flags themselves are inherited from sctx.verbose for nested runs.
        """
        nested_profile = name == "run.profile"
        plugin = self.commands.get(name)
        run_args = args.strip()
        if plugin:
            run_args, _active, flag_error = _parse_flags(run_args, plugin.flags)
            if flag_error:
                return CmdResult.fail(msg=flag_error)
        nested_path, result = self.start_script(run_args)
        if nested_path:
            if sctx.on_nest:
                sctx.on_nest()
            run = self.run_script(
                nested_path,
                write=sctx.w,
                dispatch=sctx.dispatch_fn,
                profile=nested_profile,
                progress=sctx.progress,
                on_nest=sctx.on_nest,
                verbose=sctx.verbose,
            )
            return run.answer(nested_path, nested=True)
        return result

    # Commands the script runner handles ITSELF instead of dispatching.
    #
    # NOT a threading mechanism, despite the historical name.  Nothing here is
    # about which thread runs what: every script line already runs on the
    # script's own worker thread, because ``app._dispatch_single`` calls
    # ``repl.dispatch_full`` INLINE on the caller (see CLAUDE.md "Threading").
    # These are intercepted because ``dispatch`` cannot give them what they
    # need, the ScriptCtx:
    #
    #   /run, /run.profile  execute the nested script INLINE, inheriting the
    #                       parent's writer / dispatch_fn / progress /
    #                       on_nest / verbose.  A line with --json, a level
    #                       flag or > file is dispatched instead
    #                       (``_asks_for_dispatch``): dispatch's /run runs the
    #                       nested script inline on this same thread too, as
    #                       a capture's ``$(R) <- /run`` always has (the TUI's
    #                       /run waits on the worker that dispatched it since
    #                       2026-12-16), without the parent's progress and
    #                       verbose.
    #
    # Stopping the run is not a reason: any command may set the stop through
    # ``ctx.internal.script_stop_event`` (/expect on a timeout, /confirm on
    # Cancel).  Until 2026-10-16 /delay, /expect and /confirm were here too,
    # second copies that behaved differently from the dispatched ones
    # (review 2026-10-15, D1 and D2).  So the test for adding an entry is
    # "does it need the ScriptCtx?", never "does it block?" or "does it stop
    # the script?".
    _BLOCKING_COMMANDS: dict[str, Callable] = {
        "run": _script_run,
        "run.profile": _script_run,
    }

    def _run_line(self, stripped: str, sctx: ScriptCtx) -> CmdResult:
        """Execute one script line - blocking command or normal dispatch."""
        if stripped.startswith(sctx.prefix):
            cmd = stripped[len(sctx.prefix) :].strip()
            name, _, args = cmd.partition(" ")
            handler = self._BLOCKING_COMMANDS.get(name.lower())
            if handler and not _asks_for_dispatch(args, stripped):
                self.ctx.io.log(">", stripped)
                t0 = time.perf_counter()
                result = handler(self, name.lower(), args, sctx)
                result.elapsed_s = time.perf_counter() - t0
                # Display errors here (same as dispatch does for normal commands)
                if not result.success and result.error:
                    sctx.w(result.err_msg, ERROR_COLOR)
                return result
        # Normal dispatch (REPL commands and serial)
        t0 = time.perf_counter()
        if sctx.dispatch_fn:
            cmd_result = sctx.dispatch_fn(stripped)
        else:
            if stripped.startswith(sctx.prefix):
                cmd_result = self.dispatch(stripped[len(sctx.prefix) :].strip())
            elif self.ctx.serial.is_connected():
                self.ctx.serial.send(stripped)
                cmd_result = None
            else:
                cmd_result = None
        if cmd_result and cmd_result.elapsed_s > 0:
            elapsed = cmd_result.elapsed_s
        else:
            elapsed = time.perf_counter() - t0
        # Bare-serial or no-result branches fall back to an empty
        # success so the per-line accounting (elapsed_s, post-dispatch
        # observers) still has a CmdResult to operate on.
        result = cmd_result or CmdResult.ok(value="")
        result.elapsed_s = elapsed
        # Wait for device response after serial commands
        if not stripped.startswith(sctx.prefix):
            # serial_wait_idle may be a no-op lambda in tests or raise
            # if the port disappeared mid-script.  Fall back to a small
            # sleep so script pacing still works.
            import serial as _serial

            try:
                self.ctx.serial.wait_idle()
            except (_serial.SerialException, OSError, AttributeError):
                time.sleep(0.1)
            # A device line's time runs until its reply goes quiet: the
            # reply, not the send, is where a script spends it.
            result.elapsed_s = time.perf_counter() - t0
        return result

    @contextmanager
    def _script_session(self, path: Path, sctx: ScriptCtx) -> Generator[None, None, None]:
        """What a script holds while it runs, given back however the ``with`` block ends.

        Nothing raised in the block leaves it: the TUI runs a script on a
        Textual worker, where an escaped exception ends the app.  So
        everything that can fail, reading the file included, belongs inside
        (registry ``script-ends-clean``).  A Ctrl+C is a stop, as it is in a
        wait: the run ends, and an outer script with it.
        """
        sctx.script_t0 = time.perf_counter()
        diag_log.info("script start: %s (depth %d)", path, self._script_depth)
        try:
            yield
        except ScriptSetupError as e:
            sctx.w(f"Script error: {e}", ERROR_COLOR)
        except KeyboardInterrupt:
            self._script_stop.set()
            sctx.w("Script interrupted", ERROR_COLOR)
        # Scripts execute arbitrary user commands; any command handler
        # or plugin invoked from the script can raise anything.
        # BoundaryException signals the reviewed broad catch so one
        # bad line reports an error and the script session ends
        # cleanly instead of crashing the REPL.
        except BoundaryException as e:
            diag_log.exception("script raised: %s", path)
            sctx.w(f"Script error: {type(e).__name__}: {e}{diag_log.traceback_note()}", ERROR_COLOR)
        finally:
            diag_log.info(
                "script end: %s (%.1f s)", path.name, time.perf_counter() - sctx.script_t0
            )
            # Before the depth drops, so once no script runs its file is gone.
            if sctx.temporary:
                discard_temporary(path)
            self._script_depth -= 1
            if self._script_stack:
                self._script_stack.pop()
            if self._script_depth == 0:
                self._script_owner = None
                self.fire_lifecycle("on_script_stop")
                # Outermost script done -- restore the user's interactive
                # echo_repl (forced off for the script in start_script).
                self.ctx.ns("flags")["echo_repl"] = self._echo_repl_before_script
            if sctx.on_nest:
                sctx.on_nest()
            if sctx.prof_fh:
                try:
                    sctx.prof_fh.close()
                except OSError as e:  # the last of it did not fit on the disk
                    sctx.w(f"Profile error: {e}", ERROR_COLOR)

    def _open_script(self, path: Path, sctx: ScriptCtx) -> None:
        """Read the lines to run into ``sctx``, and open the timing file of a profiled run.

        Raises:
            ScriptSetupError: The script cannot be read or the timing file
                cannot be written, so nothing of it runs.
        """
        try:
            numbered = [
                (number, text)
                for number, text in enumerate(read_script_text(path).splitlines(), 1)
                if text.strip() and not text.strip().startswith("#")
            ]
            sctx.lines = [text for _, text in numbered]
            sctx.line_numbers = [number for number, _ in numbered]
            sctx.total = len(sctx.lines)
            if sctx.profile:
                prof_dir = ensure_folder(data_folder(self.config_path, PROF))
                stem = Path(self.config_path).stem
                sctx.prof_path = stamped_path(prof_dir, stem, FOLDER_EXTS[PROF])
                sctx.prof_name = sctx.prof_path.name
                sctx.prof_fh = open(sctx.prof_path, "w", encoding="utf-8")
                sctx.prof_fh.write("Duration (sec),Command\n")
                sctx.w(f"── profile: {path.name} -> {sctx.prof_name} ──")
        except (OSError, ValueError) as e:
            raise ScriptSetupError(str(e)) from e

    def run_script(
        self,
        path: Path,
        write: Callable | None = None,
        dispatch: Callable | None = None,
        profile: bool = False,
        progress: Callable[[int, int], None] | None = None,
        on_nest: Callable[[], None] | None = None,
        verbose: bool = False,
        echo: bool = False,
        temporary: bool = False,
    ) -> ScriptRun:
        """Execute a script file line by line (call from a background thread).

        A line that fails is counted and the next one runs; only the stop
        ends a run (registry ``run-ends-only-at-a-stop``).

        Args:
            path: Path to the script file to execute.
            write: Optional write callback override for thread-safe output.
            dispatch: Optional dispatch callback for the full pipeline.
            profile: Enable per-command timing with CSV output.
            progress: Callback for progress updates (step, total).
            on_nest: Callback when a nested script starts.
            verbose: Show per-command timing output.
            echo: Echo each slash-command line as it runs, as if typed at
                the prompt (``/run --echo``).  Overrides the default of
                forcing ``echo_repl`` off for a script, for this run only;
                the user's interactive value is restored when it ends.
            temporary: Delete the file when the run ends, however it ends
                (``/run.profile.cmd``'s one-line script).

        Returns:
            Its failed lines, a nested script's included, and whether it
            ran to its last line (registry ``run-answers-for-its-lines``).
        """
        w = write or self.write
        failures_before = len(self._failures)
        finished = False
        # A frontend may hand the run to a different thread than the one
        # that called start_script (the TUI did until 2026-12-16).
        # Ownership follows the thread that actually executes, so a nested
        # /run is recognized as nesting and any other thread's launch is
        # refused.
        self._script_owner = threading.get_ident()
        # --echo overrides the force-off that start_script applied for the
        # outermost run, so the body echoes each command; the session's end
        # still puts the user's interactive value back.  Outermost only
        # (depth 1 after start_script's increment); a nested /run inherits
        # whatever is in effect.
        if echo and self._script_depth == 1:
            self.ctx.ns("flags")["echo_repl"] = True
        sctx = ScriptCtx(
            w=w,
            dispatch_fn=dispatch,
            prefix=self.prefix,
            profile=profile,
            verbose=verbose,
            progress=progress,
            on_nest=on_nest,
            temporary=temporary,
        )
        with self._script_session(path, sctx):
            self._open_script(path, sctx)
            for step, raw_line in enumerate(sctx.lines, 1):
                if self._script_stop.is_set():
                    w("Script stopped.")
                    break
                if sctx.progress:
                    sctx.progress(step, sctx.total)
                sctx.step = step
                stripped = raw_line.strip()

                result = self._run_line(stripped, sctx)
                line = sctx.line_numbers[step - 1]
                sctx.record(line, stripped, result)
                if not result.success:
                    self._failures.append(
                        {
                            "path": str(path.resolve()),
                            "line": line,
                            "cmd": stripped,
                            "error": result.error,
                        }
                    )
                    if self._script_stop.is_set():
                        break
            else:
                # Loop completed without break
                sctx.finish(path.name)
                finished = not self._script_stop.is_set()
                if not profile and self._script_depth <= 1:
                    if self._script_stop.is_set():
                        w("Script aborted.", ERROR_COLOR)
                    elif self.ctx.output_level == "verbose":
                        w("Script finished.")
        failures = tuple(self._failures[failures_before:])
        return ScriptRun(
            failed=len(failures),
            finished=finished,
            total=sctx.total,
            lines=tuple(sctx.records),
            failures=failures,
            csv=sctx.prof_path if sctx.prof_fh else None,
        )

    # -- Properties -----------------------------------------------------------

    @property
    def ss_dir(self) -> Path:
        """Screenshot directory, derived from config_path."""
        return data_folder(self.config_path, SS)

    @property
    def scripts_dir(self) -> Path:
        """Run scripts directory, derived from config_path."""
        return data_folder(self.config_path, RUN)

    @property
    def proto_dir(self) -> Path:
        """Protocol test scripts directory, derived from config_path."""
        return data_folder(self.config_path, PROTO)

    @property
    def cap_dir(self) -> Path:
        """Captures directory, derived from config_path."""
        return data_folder(self.config_path, CAP)

    @property
    def prof_dir(self) -> Path:
        """Profile directory, derived from config_path."""
        return data_folder(self.config_path, PROF)

    @property
    def echo(self) -> bool:
        """Live device-command echo (echo of what's sent to the wire)."""
        return self.ctx.ns("flags")["echo"]

    @property
    def echo_repl(self) -> bool:
        """Live REPL/slash-command echo (/cfg, /help, ...)."""
        return self.ctx.ns("flags").get("echo_repl", False)

    def hold_script_echo(self) -> None:
        """Turn REPL echo off for the run, keeping the current value for when it ends."""
        flags = self.ctx.ns("flags")
        self._echo_repl_before_script = flags.get("echo_repl", False)
        flags["echo_repl"] = False

    @property
    def in_script(self) -> bool:
        return self._script_depth > 0

    @property
    def script_stop_event(self) -> Event:
        """The one stop for a running script, a paste or a wait: Escape, Stop and a shutdown set it.

        Shared by every frontend, so a frontend sets or waits on this and
        never keeps a stop of its own.  Only the engine clears it, when an
        outermost run starts (registry ``plugin-never-clears-stop``).
        """
        return self._script_stop

    @property
    def script_stack(self) -> list[str]:
        """The names of the scripts running, outermost first; a copy, so a reader holds a snapshot."""
        return self._script_stack[:]

    @property
    def in_sequence(self) -> bool:
        """Whether a script or a paste runs: an operation outside the command that a stop ends.

        A command that clears the shared stop as the outermost cancellable
        operation (``/repeat``, ``/run.last``) asks this, not ``in_script``:
        inside a paste, clearing it erased the Escape that should end the
        paste (review 2026-11-26, E20; registry ``plugin-never-clears-stop``).
        """
        return self.in_script or self.pasting

    def _note_prototype(self, name: str) -> None:
        """Say once a session that a prototype family may change, the first time it runs.

        Node.js's ExperimentalWarning is the model: a note, not a refusal,
        once per family, so a script using it is warned and not flooded
        (registry ``maturity-declared-once``).
        """
        family = name.split(".", 1)[0]
        if family in self._prototypes_noted:
            return
        self._prototypes_noted.add(family)
        self.write(
            f"Note: {self.prefix}{family} is a prototype; it may change or be removed.",
            "yellow",
        )

    def _capability_refusal(self, plugin: PluginInfo, name: str) -> str | None:
        """Why ``plugin`` cannot run right now, or None when it can.

        The capability gate: every command declares what its handler relies
        on (``Command.needs``), and nothing runs until the current context
        provides it, rather than letting the handler hit a no-op lambda or
        crash.  No config or a closed port is session state the user can
        change, not an environment limit, so when that is all that is
        missing the answer is the state, config first (registry
        ``state-answered-by-gate``).

        Args:
            plugin: The command about to run.
            name: Its dotted name, for the message.
        """
        missing = plugin.needs.missing_from(self._effective_capabilities())
        if missing and set(missing) <= STATE_MESSAGES.keys():
            return state_message(
                next(need for need in STATE_MESSAGES if need in missing), self.prefix
            )
        if missing:
            # Names the kind of thing and, for one, what it stands for; the
            # sentence is capabilities.refusal_text.
            return refusal_text(name, missing, self.prefix)
        return None

    def _open_port_scheme(self) -> str | None:
        """The URL scheme of the open port (``socket``, ``rfc2217``), or None for a device or no port.

        Read from the port object, not the config: a spec can be a chain
        of fallbacks, and a ``spy://`` port reports the port it wraps.
        """
        port = getattr(getattr(self.ctx, "internal", None), "port", None)
        port_obj = port() if port is not None else None
        name = getattr(port_obj, "port", None)
        return url_scheme(name) if isinstance(name, str) else None

    def _effective_capabilities(self) -> CapabilitySet:
        """Return the context's capabilities augmented with dynamic ones.

        Some capabilities don't belong on the context because they change
        per-dispatch rather than per-environment:

          - ``block_until``: true only inside a script (script runner
            executes on a background thread where blocking is safe).
          - ``script_idle``: its inverse, true only outside a script.
          - ``serial_connected``: true only when a port is currently open.
          - ``port_settings``: false only while a ``socket://`` port is open.
          - ``local_timing``: false only while a network port is open.
          - ``config_loaded``: true only while a config is loaded.

        Kept here as a single point of truth for "what can this command
        do right now" so every dispatch sees a consistent effective set.
        """
        effective = self.ctx.capabilities
        dynamic_fields: dict[str, bool] = {}
        if self.in_script:
            dynamic_fields["block_until"] = True
        else:
            dynamic_fields["script_idle"] = True
        # ctx.serial.is_connected may be absent on a minimal test fake.
        # getattr with a default is forgiving without hiding bugs in
        # a real is_connected() implementation.
        serial = getattr(self.ctx, "serial", None)
        is_connected = getattr(serial, "is_connected", None) if serial is not None else None
        if is_connected is not None and is_connected():
            dynamic_fields["serial_connected"] = True
        # A network port cannot do what a device port does: a raw socket://
        # carries bytes and no settings or lines, and no network keeps
        # time.  Both hold while no port is open, so the gate answers
        # "Disconnected." first (registry socket-port-settings-refused).
        scheme = self._open_port_scheme()
        if scheme != "socket":
            dynamic_fields["port_settings"] = True
        if scheme not in NETWORK_SCHEMES:
            dynamic_fields["local_timing"] = True
        # ctx.config_path is what every handler reads; "" means none loaded.
        if self.ctx.config_path:
            dynamic_fields["config_loaded"] = True
        # The loaded profile, the loaded symbol table and a running capture
        # are session state like the port: a command needing one declares
        # it, and the gate answers when it is missing.
        if self.ctx.ns("active_profile"):
            dynamic_fields["profile_loaded"] = True
        table = symbols_session.get_table(self.ctx)
        if table is not None and len(table):
            dynamic_fields["symbols_loaded"] = True
        if self.ctx.fs._capture_file() is None:
            dynamic_fields["capture_idle"] = True
        # replace, not union: a fresh CapabilitySet has every baseline True,
        # so a union re-granted any baseline a sandbox had turned off the
        # moment a port opened or a script ran.
        return replace(effective, **dynamic_fields)
