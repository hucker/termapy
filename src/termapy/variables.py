"""Variable engine: the ``$(NAME)`` namespace, storage, and expansion.

This is core infrastructure, not a plugin.  Every frontend (``app.py``,
``cli.py``, ``mcp/server.py``) registers context variables here at startup,
and ``repl.py`` expands ``$(NAME)`` on the dispatch path, so the engine has
to sit on the core side of the plugin boundary -- core depending on a file
under ``builtins/`` would invert the direction the plugin system is built on.

``builtins/commands/var.py`` is the *command surface* on top of this module:
it owns ``/var``, the ``$(NAME) = value`` directive, and the ``$()`` transform
registration, and it holds no state of its own.  Same split as
``port_control.py`` (engine) and ``builtins/commands/port.py`` (command).

Four namespaces resolve here, in this order:

  - **user vars** -- set by ``/var.set`` or ``$(NAME) = value``, in
    ``ctx.ns("vars")``, so a config load empties them.
  - **launch vars** -- plain strings frozen at startup (e.g. ``FRONT_END``).
  - **datetime vars** -- the dynamic clock (``DATE`` / ``TIME`` / ``DATETIME``)
    plus frozen moments (``LAUNCH_*``, ``SESSION_*``), each accepting an
    optional ``:strftime`` suffix.
  - **context vars** -- resolved through a callable at expansion time, which
    is how ``CFG.*`` tracks a config that can change mid-session.

User variables are session state, so every function that touches them takes
the ``ctx``.  The other three are the process's and stay module level: a
frontend sets launch and context vars once at startup, and ``SESSION_*``
belongs to the running script, of which a process has one and which outlasts
a ``/cfg.load`` inside it.  Nothing here imports Textual, pyserial, or anything
under ``builtins/``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any

from termapy.defaults import cfg_value

if TYPE_CHECKING:
    from collections.abc import Mapping

    from termapy.plugins import PluginContext

# Match $(NAME) or $(NAME.SUB), with an optional :strftime format on
# datetime-valued vars -- e.g. $(DATETIME:%Y%m%d_%H%M%S).  The format runs
# to the closing paren and may itself contain colons (%H:%M:%S), so we split
# on the FIRST colon only; group(2) is None when no format is given.
_VAR_REF_RE = re.compile(r"\$\(([A-Za-z_][A-Za-z0-9_.]*)(?::([^)]*))?\)")

# The namespace holding user variables, name -> value.
_VARS_NS = "vars"

# Frozen datetime moments, keyed by concept.  LAUNCH is frozen when this
# module loads (app start); SESSION is frozen by ``set_start_time_vars`` at
# the top-level script boundary.  Each exposes $(<CONCEPT>_DATE/TIME/DATETIME)
# and honors an optional :fmt override -- format is applied on read.
_FROZEN_MOMENTS: dict[str, datetime] = {"LAUNCH": datetime.now()}

# Non-datetime launch vars (plain strings, no :fmt).
_LAUNCH_VARS: dict[str, str] = {
    "FRONT_END": "unknown",
}

# Context variables - resolved via callable at expansion time.
_CONTEXT_VARS: dict[str, Callable[[], str]] = {}

# Default strftime formats for the datetime vars.  A base name (DATE/TIME/
# DATETIME) resolves to the current clock; a CONCEPT_ prefix (LAUNCH_/SESSION_)
# resolves to that frozen moment.  All accept an optional :fmt override.
_DT_DEFAULTS: dict[str, str] = {
    "DATE": "%Y-%m-%d",
    "TIME": "%H:%M:%S",
    "DATETIME": "%Y-%m-%d %H:%M:%S",
}

_ESCAPE_SENTINEL = "\x00"

# What a user variable may be named: a letter or underscore, then letters,
# digits and underscores.
_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


# ── User variables ────────────────────────────────────────────────────────────


def is_variable_name(name: str) -> bool:
    """Whether ``name`` can name a variable: a letter or underscore, then letters, digits and underscores.

    A built-in name with a dot (``PORT.STATE``) passes part by part.
    """
    return bool(_NAME_RE.fullmatch(name))


def set_user_var(ctx: PluginContext, name: str, value: str) -> None:
    """Set a user variable to a literal value.

    Args:
        ctx: Plugin context holding the session's variables.
        name: Variable name (no ``$()`` delimiters).
        value: Value to store.
    """
    ctx.ns(_VARS_NS)[name] = value


def unset_user_var(ctx: PluginContext, name: str) -> None:
    """Remove one user variable, ignoring a name that is not set.

    Args:
        ctx: Plugin context holding the session's variables.
        name: Variable name to drop.
    """
    ctx.ns(_VARS_NS).pop(name, None)


def user_vars(ctx: PluginContext) -> dict[str, str]:
    """Return the live user-variable store.

    The dict is the real one, not a copy -- callers that only need to read
    should treat it as read-only and go through :func:`set_user_var` /
    :func:`unset_user_var` to mutate.

    Args:
        ctx: Plugin context holding the session's variables.

    Returns:
        Name -> value for every user variable currently set.
    """
    return ctx.ns(_VARS_NS)


def clear_vars(ctx: PluginContext) -> int:
    """Clear all user variables.

    Args:
        ctx: Plugin context holding the session's variables.

    Returns:
        How many variables were cleared.
    """
    store = ctx.ns(_VARS_NS)
    count = len(store)
    store.clear()
    return count


# ── Launch variables ──────────────────────────────────────────────────────────


def set_launch_var(name: str, value: str) -> None:
    """Set a launch-time variable (called by each frontend at startup)."""
    _LAUNCH_VARS[name] = value


def launch_var(name: str) -> str | None:
    """Return one launch variable, or None when it is not set.

    Args:
        name: Launch variable name (e.g. ``FRONT_END``).

    Returns:
        The stored string, or None.
    """
    return _LAUNCH_VARS.get(name)


def launch_vars() -> dict[str, str]:
    """Return the live launch-variable store (read-only by convention)."""
    return _LAUNCH_VARS


# ── Datetime variables ────────────────────────────────────────────────────────


def set_start_time_vars() -> None:
    """Freeze the SESSION_* datetime moment.

    Called when an outermost script starts, however it was launched; a nested
    ``/run`` does not refresh it.  The moment is stored raw; format is applied
    on read (default or ``:fmt``).
    """
    _FROZEN_MOMENTS["SESSION"] = datetime.now()


def clear_start_time_vars() -> None:
    """Forget the SESSION_* moment: a fresh start has none until a script freezes it."""
    _FROZEN_MOMENTS.pop("SESSION", None)


def resolve_datetime_var(name: str, fmt: str | None) -> str | None:
    """Resolve a datetime var to a formatted string, or None if not one.

    Handles the dynamic clock (``DATE``/``TIME``/``DATETIME`` -> now) and the
    frozen moments (``LAUNCH_*`` / ``SESSION_*``).  ``fmt`` overrides the
    per-base default when given.

    Args:
        name: The variable name (e.g. ``DATETIME``, ``SESSION_DATE``).
        fmt: Optional strftime override; None uses the base default.

    Returns:
        The formatted timestamp, or None if ``name`` is not a datetime var.
    """
    base = _DT_DEFAULTS.get(name)
    if base is not None:
        return datetime.now().strftime(fmt or base)
    concept, _, tail = name.partition("_")
    default = _DT_DEFAULTS.get(tail)
    moment = _FROZEN_MOMENTS.get(concept)
    if default is not None and moment is not None:
        return moment.strftime(fmt or default)
    return None


def datetime_var_names() -> list[tuple[str, str]]:
    """(name, tag) for every datetime var: dynamic clock + frozen moments.

    Used by the ``/var`` listing.  Frozen concepts appear only once frozen
    (SESSION shows up after a top-level script starts).
    """
    names = [(base, "dynamic") for base in _DT_DEFAULTS]
    for concept in sorted(_FROZEN_MOMENTS):
        names.extend((f"{concept}_{base}", concept.lower()) for base in _DT_DEFAULTS)
    return names


# ── Context variables ─────────────────────────────────────────────────────────


def set_context_var(name: str, fn: Callable[[], str]) -> None:
    """Register a context variable resolved by callable at expansion time."""
    _CONTEXT_VARS[name] = fn


def context_vars() -> dict[str, Callable[[], str]]:
    """Return the live context-variable store (read-only by convention)."""
    return _CONTEXT_VARS


def folder_var_name(folder: str) -> str:
    """The context variable holding a data folder's path: ``run`` -> ``CFG.RUN_DIR``."""
    return f"CFG.{folder.upper()}_DIR"


def port_var_name(fact: str) -> str:
    """The context variable holding one fact of the open port: ``vid_pid`` -> ``PORT.VID_PID``."""
    return f"PORT.{fact.upper()}"


def register_cfg_vars(
    get_config_path: Callable[[], str],
    get_cfg: Callable[[], dict],
    get_log_path: Callable[[], str],
) -> None:
    """Register all CFG.* context variables.

    Called by each frontend after config is loaded.

    Args:
        get_config_path: Returns the current config file path.
        get_cfg: Returns the current config dict.
        get_log_path: Returns the current log file path.
    """
    from pathlib import Path

    from termapy.config import connection_string
    from termapy.folders import FOLDER_NAMES, data_folder

    def _resolve_cfg() -> Path:
        return Path(get_config_path()).resolve() if get_config_path() else Path(".")

    def _folder(name: str) -> str:
        """``$(CFG.<NAME>_DIR)``: ``folders.data_folder``, absolute; ``.`` with no config, as ``ctx.fs.folder``."""
        return str(data_folder(_resolve_cfg() if get_config_path() else "", name))

    set_context_var("CFG.DIR", lambda: str(_resolve_cfg().parent))
    set_context_var("CFG.FILE", lambda: str(_resolve_cfg()))
    # One per data folder, read from the folder table, so a new folder has one too.
    for folder in FOLDER_NAMES:
        set_context_var(folder_var_name(folder), lambda folder=folder: _folder(folder))
    set_context_var(
        "CFG.LOG_FILE", lambda: str(Path(get_log_path()).resolve()) if get_log_path() else ""
    )
    # port / baud_rate live under cfg["serial"] post-v22.
    set_context_var("CFG.PORT", lambda: cfg_value(get_cfg(), "serial.port"))
    set_context_var("CFG.BAUD_RATE", lambda: str(cfg_value(get_cfg(), "serial.baud_rate")))
    set_context_var("CFG.PORT_CFG", lambda: connection_string(get_cfg(), "short"))
    set_context_var("CFG.PORT_FULL", lambda: connection_string(get_cfg(), "medium"))


def register_port_vars(
    get_cfg: Callable[[], Mapping[str, Any]],
    get_port: Callable[[], Any | None],
) -> None:
    """Register the PORT.* context variables: the open port as it is when expanded.

    ``PORT.STATE`` is ``connected`` or ``disconnected``; every other one is
    empty while no port is open, so none of them looks a port up or opens
    one.  The rest are named from ``port_control``'s tables, as
    ``/port.info`` reports them: the serial settings (from the session
    config), the six modem lines (``1`` / ``0``, read from the open port)
    and the chip fields a lookup fills without opening anything, which
    leaves out the probed ``in_use`` and ``permissions``.

    Args:
        get_cfg: Returns the session config.
        get_port: Returns the open serial object, or None.
    """
    from termapy.port_control import (
        PORT_SETTINGS,
        SIGNAL_LINES,
        UNPROBED_CHIP_FIELDS,
        chip_record,
        gather_chip_facts,
    )
    from termapy.scripting import value_text

    def _name() -> str:
        port = get_port()
        return (getattr(port, "port", "") or "") if port is not None else ""

    def _setting(key: str) -> str:
        return str(cfg_value(get_cfg(), f"serial.{key}")) if get_port() is not None else ""

    def _line(name: str) -> str:
        port = get_port()
        if port is None:
            return ""
        try:
            return str(int(bool(getattr(port, name))))
        except OSError:
            return ""  # a port lost under us has no lines to read

    def _chip(field_name: str) -> str:
        """The fact as ``chip_record`` has it, as text a script passes on: ``3000000``, not ``up to 3,000,000 baud``."""
        name = _name()
        facts = gather_chip_facts(name, name, fast=True, enrich=True) if name else None
        return value_text(chip_record(facts)[field_name]) if facts is not None else ""

    set_context_var("PORT.STATE", lambda: "connected" if get_port() is not None else "disconnected")
    set_context_var("PORT.NAME", _name)
    for key in PORT_SETTINGS:
        set_context_var(port_var_name(key), lambda key=key: _setting(key))
    for line in SIGNAL_LINES:
        set_context_var(port_var_name(line), lambda line=line: _line(line))
    for field_name in UNPROBED_CHIP_FIELDS:
        set_context_var(port_var_name(field_name), lambda field_name=field_name: _chip(field_name))


def snapshot(ctx: PluginContext) -> dict[str, dict[str, str]]:
    """Return every variable in every namespace, resolved, as plain data.

    The structured view of the whole ``$(NAME)`` namespace -- what
    ``/var`` renders as its listing, in machine shape: one sub-dict per
    namespace, every value resolved at call time (context callables are
    invoked, datetime vars formatted with their defaults).

    Args:
        ctx: Plugin context holding the session's variables.

    Returns:
        ``{"user": {...}, "launch": {...}, "datetime": {...},
        "context": {...}}`` -- all values strings, sub-dicts empty when
        the namespace is.
    """
    return {
        "user": dict(user_vars(ctx)),
        "launch": dict(_LAUNCH_VARS),
        "datetime": {
            name: resolve_datetime_var(name, None) or "" for name, _tag in datetime_var_names()
        },
        "context": {name: fn() for name, fn in _CONTEXT_VARS.items()},
    }


# ── Resolution and expansion ──────────────────────────────────────────────────


def variable_refs(text: str) -> list[str]:
    """The names ``text`` references as ``$(NAME)`` or ``$(NAME:fmt)``, in order, each once.

    A ``$(env.NAME)`` counts too (its name starts with ``env.``), so a
    caller that expands the environment first (``config.expand_env_str``)
    can tell an unset environment variable from a session variable.
    """
    return list(dict.fromkeys(match.group(1) for match in _VAR_REF_RE.finditer(text)))


def resolve_one(ctx: PluginContext, name: str, fmt: str | None = None) -> str | None:
    """Resolve a single variable name to its value, or return None if unknown.

    Resolution order (no :fmt): user vars -> launch strings -> datetime vars
    (dynamic clock + frozen LAUNCH_/SESSION_ moments) -> context vars -> a
    JSON path into a variable (``R.data.baud_rate``, :func:`read_path`) ->
    None.  A ``:fmt`` suffix (e.g. ``DATETIME:%Y%m%d_%H%M%S``) applies only
    to datetime vars; on any other name it returns None.

    Shared by both the blanket $(NAME) transform and per-token $(*NAME)
    dereference handlers that explicitly opt in.

    Args:
        ctx: Plugin context holding the session's variables.
        name: Variable name (no $() delimiters, no :fmt suffix).
        fmt: Optional strftime format suffix (for datetime vars only).

    Returns:
        Resolved value as a string, or None if unknown.
    """
    val = _resolve_name(ctx, name, fmt)
    if val is not None or fmt is not None or "." not in name:
        return val
    try:
        return read_path(ctx, name)
    except LookupError:
        return None


def split_path(ctx: PluginContext, ref: str) -> tuple[str | None, list[str]]:
    """``ref`` as a variable's name and the JSON path after it.

    A name that is a variable reads whole, a built-in with a dot
    (``PORT.STATE``) among them.  A path reads only into a variable you
    set, the one kind that holds JSON (a captured ``--json``), so
    ``R.data.baud_rate`` is ``R`` and ``["data", "baud_rate"]`` while
    ``CFG.NOPE`` is no path: a built-in holds text, and a dot after one is
    a misspelled built-in name.

    Returns:
        The name and the path; ``None`` for the name when ``ref`` is
        neither a variable nor a path into one you set.
    """
    if _resolve_name(ctx, ref, None) is not None:
        return ref, []
    head, *keys = ref.split(".")
    if keys and head in user_vars(ctx):
        return head, keys
    return None, []


def read_path(ctx: PluginContext, ref: str) -> str | None:
    """The text at ``ref``, a variable's name and a JSON path into it (``R.data.baud_rate``).

    The one reader ``$(...)``, ``$(*...)`` and ``/assert`` share
    (:func:`split_path`, then ``scripting.json_path``).  The value found is
    spelled as a captured value is (``scripting.value_text``: digits,
    ``on``/``off``, nothing for null, a string bare), and an object or a
    list as compact JSON, the way the envelope spells it.

    Args:
        ctx: Plugin context holding the session's variables.
        ref: The name and path, without ``$( )``.

    Returns:
        The text, or None when no dotted prefix of ``ref`` names a variable.

    Raises:
        LookupError: The path leads nowhere; the message says where it stopped.
    """
    import json

    from termapy.scripting import check_value, value_text

    name, keys = split_path(ctx, ref)
    if name is None or not keys:
        return None
    value, _ = check_value(_resolve_name(ctx, name, None) or "", name, keys)
    if isinstance(value, dict | list):
        return json.dumps(value)
    return value_text(value)


def _resolve_name(ctx: PluginContext, name: str, fmt: str | None) -> str | None:
    """``name`` as one variable, no path: user, launch, clock, then context variables."""
    if fmt is not None:
        # A :fmt suffix is only meaningful on datetime vars.
        return resolve_datetime_var(name, fmt)
    val = user_vars(ctx).get(name)
    if val is not None:
        return val
    val = _LAUNCH_VARS.get(name)
    if val is not None:
        return val
    dt = resolve_datetime_var(name, None)
    if dt is not None:
        return dt
    ctx_fn = _CONTEXT_VARS.get(name)
    if ctx_fn is not None:
        return ctx_fn()
    return None


def deref_ref(ctx: PluginContext, ref: str) -> str | None:
    """Resolve the inner text of one ``$(*NAME)`` / ``$(*NAME:fmt)`` reference.

    The arity-1 counterpart to ``expand_vars``' 0..N splice: same namespace and
    the same ``:fmt`` rule, but resolved per argument token by the param binder
    (``plugins/params.resolve_deref``) instead of spliced into the line.  The
    value it returns is data -- the binder never re-splits or re-scans it.

    Args:
        ctx: Plugin context holding the session's variables.
        ref: The text between ``$(*`` and ``)`` -- ``NAME`` or ``NAME:fmt``.

    Returns:
        The resolved value, or None when the name is undefined.
    """
    name, sep, fmt = ref.partition(":")
    return resolve_one(ctx, name, fmt if sep else None)


def variable_names(ctx: PluginContext) -> list[str]:
    """Every name ``$(NAME)`` can expand right now: user, launch, clock and context variables."""
    return [
        *user_vars(ctx),
        *_LAUNCH_VARS,
        *(name for name, _tag in datetime_var_names()),
        *_CONTEXT_VARS,
    ]


def unknown_names(ctx: PluginContext, text: str) -> list[str]:
    """The ``$(NAME)`` references in ``text`` that name nothing, in order, each once.

    What :func:`expand_vars` leaves as typed and would otherwise pass on
    in silence.  An escaped ``\\$(NAME)`` is meant literally and is not
    one; nor is a name with a ``:fmt`` (only a clock takes one, and
    ``expand_vars`` leaves the rest literal by design), nor ``env.NAME``,
    which the ``env`` transform expands.

    Args:
        ctx: Plugin context holding the session's variables.
        text: A line before expansion.

    Returns:
        The unknown names, without ``$( )``.
    """
    found: list[str] = []
    for match in _VAR_REF_RE.finditer(text.replace("\\$", _ESCAPE_SENTINEL)):
        name, fmt = match.group(1), match.group(2)
        if fmt is not None or name.startswith("env.") or name in found:
            continue
        if resolve_one(ctx, name) is None:
            found.append(name)
    return found


def expand_vars(ctx: PluginContext, text: str) -> str:
    """Expand $(NAME) references in a string.

    Resolution order (no :fmt): user vars -> launch strings -> datetime vars
    (dynamic clock + frozen LAUNCH_/SESSION_ moments) -> context vars -> left
    literal.  A ``:fmt`` suffix (e.g. ``$(DATETIME:%Y%m%d_%H%M%S)``) applies
    only to datetime vars; on any other name it is left literal.

    Use ``\\$`` to escape a literal ``$`` (e.g. ``\\$(PORT)`` -> ``$(PORT)``).

    Args:
        ctx: Plugin context holding the session's variables.
        text: String potentially containing $(NAME) references.

    Returns:
        String with known variables expanded.
    """
    # Swap \$ -> sentinel so the regex doesn't see it as a var reference
    text = text.replace("\\$", _ESCAPE_SENTINEL)

    def _replace(m: re.Match) -> str:
        name = m.group(1)
        fmt = m.group(2)
        val = resolve_one(ctx, name, fmt)
        return val if val is not None else m.group(0)

    text = _VAR_REF_RE.sub(_replace, text)
    # Restore sentinel -> literal $
    return text.replace(_ESCAPE_SENTINEL, "$")
