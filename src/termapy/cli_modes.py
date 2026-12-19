"""Command-line modes: the one job a command line runs, and the only options that job takes.

``termapy --ports``, ``termapy --serve COM3 --listen localhost``, ``termapy rig
-e /app.ver`` and a bare ``termapy rig`` each choose one mode, a row of
:data:`MODES`: the option that chooses it, the options it reads, the ones it
makes true anyway, and what a positional may name there.  :func:`choose_mode`
reads a parsed command line against the table, and anything the chosen mode
does not take is a usage error the table words (registry
``cli-modes-one-table``): two jobs at once, two configs at once, or an option
the job never reads.  Before the table the parser accepted every option beside
every other and the first job in dispatch order won, so an option termapy
would not use was dropped without a word (the CLI fuzz of 2026-11-30).

What a mode reads is its record, a typed ``NamedTuple`` per row
(``PortsArgs``): the row takes the record's fields, and the runner is given
the record in place of the parsed namespace, so ty checks it reads nothing
else.  The namespace stays at the command line's edge, here and in
``entry``.

Stdlib only, and it loads nothing: ``entry`` reads it on every path, the
print-and-exit flags included (registry ``flag-paths-light``).
"""

from __future__ import annotations

from pathlib import PurePath
from typing import TYPE_CHECKING, Any, Final, NamedTuple

if TYPE_CHECKING:
    import argparse
    from collections.abc import Iterable

# What the positional CONFIG|PORT may name in a mode.
NO_POSITIONAL: Final = "none"
# A config by name or path, passed through as typed: never a port, so a mode
# that only reads never makes a port's scratch config.
CONFIG_ONLY: Final = "config"
# A config, or a port, which opens with its own scratch config (made at first use).
CONFIG_OR_PORT: Final = "config_or_port"

# How long -e waits for the device's reply, counted from the send: until the
# device has been quiet this long (--wait), and never past the cap, so a
# device that never pauses cannot hold the run.
EXEC_WAIT_S: Final = 0.5
EXEC_MAX_WAIT_S: Final = 60.0


# ── What each mode's runner is given ─────────────────────────────────────────
# One record per mode, holding exactly what its runner reads, under the
# option's dest name; the runner takes it in place of the parsed namespace,
# so it cannot read an option its mode does not take (registry
# cli-modes-one-table).  A list the parser gives is a tuple here.


class VersionArgs(NamedTuple):
    """``--version``: answer in JSON or not."""

    json: bool = False


class InfoArgs(NamedTuple):
    """``--info [PORT]``: the port to report (``*``, every one), in JSON or not."""

    info: str = "*"
    json: bool = False


class PortsArgs(NamedTuple):
    """``--ports [PATTERN]``: the filter (``*``, every port), JSON, and no color at a terminal."""

    ports: str = "*"
    json: bool = False
    no_color: bool = False


class WatchPortsArgs(NamedTuple):
    """``--watch``: the port watch reads nothing else."""


class WatchSessionsArgs(NamedTuple):
    """``--watch sessions``: the output level, which picks the log lines shown."""

    output_level: str | None = None


class UsbArgs(NamedTuple):
    """``--usb``: JSON, and no color at a terminal."""

    json: bool = False
    no_color: bool = False


class AliveArgs(NamedTuple):
    """``--alive``: answer in JSON or not."""

    json: bool = False


class StopArgs(NamedTuple):
    """``--stop [TARGET ...]``: the words after it, ``timeout=`` among them; none lists the sessions."""

    stop: tuple[str, ...] = ()


class ValidateProfileArgs(NamedTuple):
    """``--validate-profile PATH``: the profile, and whether a warning fails it."""

    validate_profile: str
    strict: bool = False


class ServeArgs(NamedTuple):
    """``--serve [PORT[=TCPPORT] ...]``: the ports, the address to listen on, and whether to detach."""

    serve: tuple[str, ...] = ()
    listen: str | None = None
    detach: bool = False


class CheckArgs(NamedTuple):
    """``--check [CONFIG]``: the config to validate; none finds it as a session would."""

    config: str | None = None


class ProtoArgs(NamedTuple):
    """``--proto NAME``: the .pro script, and the config it runs against (or the demo's)."""

    proto: str
    config: str | None = None
    demo: bool = False


class WebArgs(NamedTuple):
    """``--web [[HOST:]PORT]``: where to serve, and what the served TUI starts on."""

    web: tuple[str, int]
    config: str | None = None
    demo: bool = False
    cfg_dir: str | None = None


class McpArgs(NamedTuple):
    """``--mcp``: the config it starts on, by name, and whether to tee its log to stderr."""

    config: str | None = None
    mcp_verbose: bool = False


class ExecArgs(NamedTuple):
    """``-e COMMAND``: the one command, the config it runs on, how long it waits, and how the CLI talks.

    ``wait`` is ``--wait``, the quiet that ends the device's reply, in
    seconds; None when not given, which is ``EXEC_WAIT_S``.
    """

    exec_cmd: str
    wait: float | None = None
    config: str | None = None
    demo: bool = False
    output_level: str | None = None
    no_color: bool = False
    term_width: int | None = None
    yes: bool = False
    no: bool = False
    json: bool = False


class RunArgs(NamedTuple):
    """``--run SCRIPT``: the script, the config it runs on, and how the CLI talks."""

    run: str
    config: str | None = None
    demo: bool = False
    output_level: str | None = None
    no_color: bool = False
    term_width: int | None = None
    yes: bool = False
    no: bool = False


class CliArgs(NamedTuple):
    """``--cli``, and a session no flag chooses: the config, and how the CLI talks if it runs."""

    config: str | None = None
    demo: bool = False
    output_level: str | None = None
    no_color: bool = False
    term_width: int | None = None
    yes: bool = False
    no: bool = False


class Vt100Args(NamedTuple):
    """``--vt100``, and the passthrough a session switches to: the config, or the demo device."""

    config: str | None = None
    demo: bool = False


# ── What a session's frontends are given ─────────────────────────────────────
# The CLI, the TUI and the VT100 passthrough take turns in one session
# (``/app.cli``, ``/app.tui``, ``/app.vt100``).  A session mode's record
# widens to SessionArgs, which the CLI reads whole; the TUI and the
# passthrough are given their narrower views; and a frontend that hands the
# session on returns a Switch saying where to, on what config.


class SessionArgs(NamedTuple):
    """What a session carries between its frontends: the config, and how the CLI talks."""

    config: str | None = None
    demo: bool = False
    output_level: str | None = None
    no_color: bool = False
    term_width: int | None = None
    yes: bool = False
    no: bool = False
    exec_cmd: str | None = None
    wait: float = EXEC_WAIT_S
    run: str | None = None
    json: bool = False


class TuiArgs(NamedTuple):
    """What the TUI reads: the config it starts on, or the demo's, and the output level."""

    config: str | None = None
    demo: bool = False
    output_level: str | None = None


class Switch(NamedTuple):
    """A frontend handing the session to another.

    Attributes:
        to: The frontend that runs next: ``cli``, ``tui`` or ``vt100``.
        config: The config it starts on, the one this frontend left on.
        vt100_demo: ``/demo.vt100`` asked for the VT100 demo device.
    """

    to: str
    config: str | None
    vt100_demo: bool = False


class Mode(NamedTuple):
    """One job a command line can run.

    Attributes:
        name: The job (``ports``, ``watch sessions``).
        title: How a message names the mode: its flag (``--ports``, ``-e``),
            or ``a session`` for the one no flag chooses.
        trigger: The dest whose presence chooses the mode; None for
            ``session``, which a command line with no trigger runs.
        record: What its runner is given: the options the mode reads.
        prepared: Options ``entry`` reads for the mode before its runner
            runs: ``--cfg-dir``, ``--new`` and ``--board`` settle the config,
            and ``--stop``'s ``-y``/``--no`` answer its question.
        implies: Dests the mode makes true anyway, so giving one beside it
            is no conflict (``-e`` implies ``--cli``).
        positional: What CONFIG|PORT may name: nothing, a config, or a config
            or a port.
        value: For a trigger with closed choices (``--watch``), the value
            that chooses this mode; None for any value.
    """

    name: str
    title: str
    trigger: str | None
    record: type
    prepared: frozenset[str] = frozenset()
    implies: frozenset[str] = frozenset()
    positional: str = NO_POSITIONAL
    value: str | None = None

    @property
    def takes(self) -> frozenset[str]:
        """Every option the mode takes: its record's fields and what ``entry`` prepares."""
        return frozenset(record_fields(self.record)) | self.prepared


def record_fields(record: type) -> tuple[str, ...]:
    """A record's field names: the dests it holds."""
    return getattr(record, "_fields")


def values_for(record: type, args: argparse.Namespace) -> dict[str, Any]:
    """The values of ``record``'s fields on the parsed command line, a list as a tuple."""
    values = {}
    for field in record_fields(record):
        value = getattr(args, field)
        values[field] = tuple(value) if isinstance(value, list) else value
    return values


# What entry settles the config from, for a mode that takes one.
_SETTLES_CONFIG: Final = frozenset({"cfg_dir", "new", "board"})
# The answer to the command line's questions.
ANSWERS: Final = frozenset({"yes", "no"})

# The ways to name the config, at most one per command line.
CONFIG_SOURCES: Final = ("config", "demo", "new", "board")

# What a config source brings along wherever the mode takes it: --new asks
# before it overwrites a config, so its answer comes with it.
_BROUGHT: Final = {"new": ANSWERS}

MODES: Final[tuple[Mode, ...]] = (
    Mode("version", "--version", "version", VersionArgs),
    Mode("info", "--info", "info", InfoArgs),
    Mode("ports", "--ports", "ports", PortsArgs),
    Mode("watch ports", "--watch", "watch", WatchPortsArgs, value="ports"),
    Mode("watch sessions", "--watch sessions", "watch", WatchSessionsArgs, value="sessions"),
    Mode("usb", "--usb", "usb", UsbArgs),
    Mode("alive", "--alive", "alive", AliveArgs),
    Mode("stop", "--stop", "stop", StopArgs, ANSWERS),
    Mode("validate-profile", "--validate-profile", "validate_profile", ValidateProfileArgs),
    Mode("serve", "--serve", "serve", ServeArgs),
    Mode("check", "--check", "check", CheckArgs, frozenset({"cfg_dir"}), positional=CONFIG_ONLY),
    Mode("proto", "--proto", "proto", ProtoArgs, _SETTLES_CONFIG, positional=CONFIG_OR_PORT),
    Mode("web", "--web", "web", WebArgs, _SETTLES_CONFIG, positional=CONFIG_OR_PORT),
    Mode("mcp", "--mcp", "mcp", McpArgs, _SETTLES_CONFIG, positional=CONFIG_ONLY),
    Mode(
        "exec",
        "-e",
        "exec_cmd",
        ExecArgs,
        _SETTLES_CONFIG,
        frozenset({"cli", "no_color"}),
        CONFIG_OR_PORT,
    ),
    Mode("run", "--run", "run", RunArgs, _SETTLES_CONFIG, frozenset({"cli"}), CONFIG_OR_PORT),
    Mode("cli", "--cli", "cli", CliArgs, _SETTLES_CONFIG, positional=CONFIG_OR_PORT),
    Mode("vt100", "--vt100", "vt100", Vt100Args, _SETTLES_CONFIG, positional=CONFIG_OR_PORT),
    # No flag: the TUI, or the CLI or VT100 a config's default_ui names, and
    # /app.cli switches the TUI to the CLI with the same options, so a session
    # takes the CLI's.
    Mode("session", "a session", None, CliArgs, _SETTLES_CONFIG, positional=CONFIG_OR_PORT),
)

# Every dest that chooses a mode.
TRIGGERS: Final = frozenset(mode.trigger for mode in MODES if mode.trigger is not None)


def mode_named(name: str) -> Mode:
    """The row called ``name``.

    Raises:
        KeyError: No mode has that name.
    """
    for mode in MODES:
        if mode.name == name:
            return mode
    raise KeyError(name)


def _mode_for(trigger: str | None, value: object) -> Mode:
    """The row ``trigger`` chooses, at ``value`` for a trigger with closed choices."""
    for mode in MODES:
        if mode.trigger == trigger and mode.value in (None, value):
            return mode
    raise KeyError(trigger)


def given(args: argparse.Namespace, parser: argparse.ArgumentParser) -> list[str]:
    """The dests the command line gave, in the parser's order.

    A dest is given when its value differs from what an empty command line
    parses to, so presence counts, never truthiness: ``--run ""`` is given,
    bare ``--stop`` (``[]``) and ``--ports`` (``"*"``) are, and the
    positionals' empty values (``settings`` parses to ``[]`` beside a default
    of None) are not.
    """
    baseline = vars(parser.parse_intermixed_args([]))
    dests = dict.fromkeys(action.dest for action in parser._actions if action.dest != "help")
    return [dest for dest in dests if getattr(args, dest, None) != baseline.get(dest)]


def _flag_name(dest: str, args: argparse.Namespace, parser: argparse.ArgumentParser) -> str:
    """How a message names an option: its long spelling, or the positional as typed.

    The output levels share one dest, so the level given names its own
    flag (``--quiet``).
    """
    if dest == "config":
        return f"CONFIG|PORT ({args.config})"
    if dest == "settings":
        return f"SETTING ({' '.join(args.settings)})"
    for action in parser._actions:
        if action.dest == dest and (dest != "output_level" or action.const == args.output_level):
            return max(action.option_strings, key=len)
    return dest


def _names(dests: Iterable[str], args: argparse.Namespace, parser: argparse.ArgumentParser) -> str:
    """``--json, --strict``: the options a message names, in the parser's order."""
    return ", ".join(_flag_name(dest, args, parser) for dest in dests)


def choose_mode(args: argparse.Namespace, parser: argparse.ArgumentParser) -> Mode:
    """The one mode the parsed command line runs.

    Checked in order, each refusal through ``parser.error`` (a usage error,
    exit 2, and ``-e ... --json``'s envelope with it): one mode, at most one
    config source, and no option the mode does not take.  A positional
    ``.pro`` chooses ``--proto``; a positional ``.run`` beside ``--cli`` alone
    is the script ``--run`` names, and anywhere else locates the config.

    Raises:
        StartupFailure: Through ``parser.error``, with the table's words.
    """
    present = given(args, parser)
    positional = args.config if "config" in present else None
    # A trigger a positional stands for, and how a message names it.
    implied: dict[str, str] = {}
    sources = [dest for dest in CONFIG_SOURCES if dest in present]
    if positional:
        # Only with a positional, so a flag that only prints loads no folder table.
        from termapy.folders import FOLDER_EXTS, PROTO, RUN

        suffix = PurePath(positional).suffix.lower()
        if suffix == FOLDER_EXTS[PROTO]:
            if "proto" in present:
                parser.error(f"use {positional} or --proto, not both")
            implied["proto"] = positional
        elif suffix == FOLDER_EXTS[RUN]:
            if "run" in present:
                parser.error(f"use {positional} or --run, not both")
            others = [dest for dest in present if dest in TRIGGERS and dest != "cli"]
            if "cli" in present and not others:
                # The script, as --run names one: its config is found from its folder.
                implied["run"] = positional
                sources.remove("config")

    triggers = [dest for dest in present if dest in TRIGGERS] + list(implied)
    implied_by_others = {
        dest
        for trigger in triggers
        for dest in _mode_for(trigger, getattr(args, trigger, None)).implies
    }
    triggers = [trigger for trigger in triggers if trigger not in implied_by_others]
    if len(triggers) > 1:
        first, second = (
            implied.get(trigger) or _mode_for(trigger, getattr(args, trigger, None)).title
            for trigger in triggers[:2]
        )
        parser.error(f"use {first} or {second}, not both")
    mode = _mode_for(triggers[0], getattr(args, triggers[0], None)) if triggers else MODES[-1]

    if len(sources) > 1:
        first, second = (
            str(args.config) if dest == "config" else _flag_name(dest, args, parser)
            for dest in sources[:2]
        )
        parser.error(f"use {first} or {second} to name the config, not both")

    allowed = {*mode.takes, *mode.implies, *implied}
    if mode.trigger is not None:
        allowed.add(mode.trigger)
    if mode.positional != NO_POSITIONAL or implied:
        allowed.add("config")
    if mode.positional == CONFIG_OR_PORT:
        allowed.add("settings")
    for source in sources:
        if source in mode.takes:
            allowed |= _BROUGHT.get(source, frozenset())
    extra = [dest for dest in present if dest not in allowed]
    if extra:
        homes = [other for other in MODES if extra[0] in other.takes]
        if len(extra) == 1 and len(homes) == 1:
            parser.error(f"{_flag_name(extra[0], args, parser)} needs {homes[0].title}")
        title = mode.title[0].upper() + mode.title[1:]
        parser.error(f"{title} takes no {_names(extra, args, parser)}")
    return mode
