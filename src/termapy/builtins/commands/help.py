"""Built-in plugin: forgiving /help with man-page detail view."""

from __future__ import annotations

import inspect
import json
import re
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from termapy.defaults import (
    CFG_HELP,
    CFG_KEYS,
    applies_line,
    cfg_key_path,
    cfg_key_paths,
    cfg_value,
)
from termapy.help_dynamic import green, is_state_line
from termapy.help_pages import page_names, read_page
from termapy.idioms import (
    ANY_COMMAND_FLAGS,
    IDIOM_TOKENS,
    IDIOM_WORDS,
    IDIOMS,
    Idiom,
    idiom_for,
)
from termapy.markup import markup_to_plain, match_parts, underline_markup
from termapy.matching import closest, did_you_mean, is_glob, matches
from termapy.plugins import (
    ENVIRONMENTS,
    GROUP_TERMINAL,
    MATURITY_COLORS,
    MATURITY_MEANINGS,
    REQUIREMENT_HINTS,
    CapabilitySet,
    CmdResult,
    Command,
    UsageError,
    canonical_flags,
    cfg_users,
    escape_markup,
    interpolate_help,
    resolve_long_help,
    synopsis_markup,
    synopsis_pieces,
)
from termapy.plugins.capabilities import ATTAINABLE, STATE_MESSAGES, provided_by, state_message
from termapy.plugins.command import SYNOPSIS_OPTIONAL_STYLE, SYNOPSIS_REQUIRED_STYLE
from termapy.plugins.params import render_parameters_block
from termapy.plugins.views import Column, Link, Piece, RecordView, TableView, pieces_markup
from termapy.scripting import value_text

if TYPE_CHECKING:
    import argparse
    from collections.abc import Mapping, Sequence
    from types import SimpleNamespace

    from termapy.plugins import PluginContext, PluginInfo

# ── Constants ────────────────────────────────────────────────────────────────

_LABEL_RE = re.compile(r"^(\s*)(\w+:)(.*)")

# An idiom's word as one alternative of a synopsis group: toggle in {on|off|toggle}.
_IDIOM_TOKEN_RE = re.compile(r"(?<=[{|])(" + "|".join(IDIOM_TOKENS) + r")(?=[|}])")

# An option's line in argparse's help: two spaces, then its invocation
# (``-r SCRIPT, --run SCRIPT``), whose words are one space apart, then its
# help two or more spaces on.  A wrapped help line sits deeper, so a flag
# that starts one is never read as an option.
_INVOCATION_RE = re.compile(r"^  (\S(?:\S| (?! ))*)(.*)$")

# Colors for help output.  The synopsis colors are the declaration's own
# (``plugins.command``), reused here for the flag and capability rows.
_CMD = "cyan"  # command names
_OPT = SYNOPSIS_OPTIONAL_STYLE  # {optional} args, flag names, a met capability
_REQ = SYNOPSIS_REQUIRED_STYLE  # <required> args, a missing capability
_SEP = "dim"  # section separators and hints
_SRC = "dim"  # source labels

# Cap the command column in listings so a pathologically long plugin name
# can't shove the help column off the right edge.
_MAX_CMD_COL = 28

# The rows a help page's list shows, newest first; the rest are a click away.
_HELP_LIST_ROWS = 10

# What CURRENT STATE shows of an answer before a link to the whole of it: a
# status command's answer may be large, and the page is about the command.
_HELP_STATE_ROWS = 20
_HELP_STATE_WIDTH = 200

# How much of a folded group's name list fits before it is cut.
_FOLD_NAMES_W = 46

# Sentinel for the "everything-baseline" environment. ``needs.missing_from``
# against this returns exactly the restrictive capabilities the command
# opted into.
_BASELINE_CAPS = CapabilitySet()


# ── Markup helpers ───────────────────────────────────────────────────────────
#
# Help text is prose, never markup: every name, one-liner, synopsis, flag
# description and long_help line is escaped on its way into the page, so
# "[[test]] sections" and "/xfer.root [path]" read as written (registry
# markup-escape).  The page's own colors are the only tags, plus the one
# markup a long_help may carry, a whole-line ``help_dynamic.green`` state
# line.


def _section_markup(title: str) -> str:
    """A man-page section header: all-caps bold, flush-left."""
    return f"[bold]{escape_markup(title)}[/]"


def _long_help_line_markup(line: str) -> str:
    """A ``long_help`` line: a ``green()`` state line passes through, prose is escaped."""
    return line if is_state_line(line) else escape_markup(line)


def _pad_markup(markup: str, width: int) -> str:
    """Pad a markup string to a visible width."""
    return markup + " " * max(0, width - len(markup_to_plain(markup)))


def _help_link(name: str) -> Link:
    """A click on a command's name opens its help page: reading help changes nothing."""
    return Link(f"help {name}")


def _try_link(name: str) -> Link:
    """A click on a command's name on its own page fills the input line, never runs it.

    Trying the command is then one Enter away, and nothing runs by
    accident: the safety tier gates only MCP, and in the TUI
    ``/cap.delete <name>`` deletes a capture without asking.  The
    frontend adds the space after it.
    """
    return Link(name, run=False)


def _status_pieces(maturity: str) -> tuple[Piece, ...]:
    """A level in its color and what it means (registry ``maturity-declared-once``)."""
    return (
        Piece(maturity, None, MATURITY_COLORS[maturity]),
        Piece(f" - {MATURITY_MEANINGS[maturity]}"),
    )


def _name_tip(plugin: PluginInfo) -> tuple[Piece, ...]:
    """What hovering a command's name on its page adds: what every page shares, one hover away."""
    maturity = getattr(plugin, "maturity", "stable")
    where = " ".join(
        env_name
        for env_name, env_caps in ENVIRONMENTS.items()
        if not plugin.needs.missing_from(env_caps)
    )
    pieces = [
        Piece("Status: "),
        Piece(maturity, None, MATURITY_COLORS[maturity]),
        Piece(f"   Runs in: {where}\n\nAny command also takes:"),
    ]
    for idiom in IDIOMS:
        if idiom.flags:
            pieces += [
                Piece("\n"),
                Piece(" ".join(idiom.flags), None, _OPT),
                Piece(f" - {idiom.summary}"),
            ]
    return tuple(pieces)


def _synopsis_with_idioms(args: str) -> list[Piece]:
    """A synopsis as pieces, each idiom word in a group a link to its page (registry ``idioms-one-table``).

    Read from the synopsis itself, so no command declares anything: a new
    ``{on|off|toggle}`` has its links on the day it is written.
    """
    pieces: list[Piece] = []
    for piece in synopsis_pieces(args):
        for part in _IDIOM_TOKEN_RE.split(piece.text):
            if part:
                idiom = IDIOM_TOKENS.get(part)
                link = _help_link(idiom.name) if idiom else piece.link
                pieces.append(Piece(part, link, piece.style))
    return pieces


def _write_refs(
    ctx: PluginContext, title: str, names: Sequence[str], *, commands: bool = True
) -> None:
    """A section of commands (or, with ``commands=False``, config keys) on one line, each a link to its help page."""
    ctx.io.output_markup("")
    ctx.io.output_markup(_section_markup(title))
    refs = [Piece("  ")]
    for index, ref in enumerate(names):
        if index:
            refs.append(Piece(", "))
        refs.append(Piece(ctx.prefix + ref if commands else ref, _help_link(ref), _CMD))
    ctx.io.output_markup_segments(refs)


# ── Config keys ──────────────────────────────────────────────────────────────
#
# A command declares the keys it depends on and how it uses each
# (Command.cfg).  The CONFIG section of its page renders them with their
# live values, /help <key> turns the index around, and one generated line
# says where a change lasts, so no long_help repeats that (registry
# cfg-declared).


def _cfg_text(value: object) -> str:
    """A config value as the file spells it; a container by its size."""
    if isinstance(value, dict):
        return f"{{{len(value)} keys}}"
    if isinstance(value, list):
        return f"[{len(value)} items]"
    return json.dumps(value)


def _cfg_file_name(ctx: PluginContext) -> str:
    """The active config file's name (``demo.cfg``), as ``/help cfg`` names the config; ``""`` with none loaded."""
    return Path(ctx.config_path).name if ctx.config_path else ""


def _cfg_json_fragment(path: str, value: object) -> str:
    """How a key is spelled in the config file: ``"serial": {"baud_rate": 115200}``."""
    parts = path.split(".")
    fragment = f'"{parts[-1]}": {_cfg_text(value)}'
    for outer in reversed(parts[:-1]):
        fragment = f'"{outer}": {{{fragment}}}'
    return fragment


def _cfg_scope_text(prefix: str, key: str, file_name: str) -> str:
    """The one line on where a change lasts: the session by command, the named file by ``/cfg.save``.

    With no config loaded there is no file and the editor would refuse, so
    the line says that instead of naming a file that does not exist.
    ``/cfg.save`` is named because every frontend has it; the editor needs
    ``file_editor``, which an MCP client lacks (review 2026-11-26, F8).
    """
    lasts = f"A change by {prefix}cfg {key} <value> lasts the session; "
    if not file_name:
        return lasts + "no config is loaded, so there is no file to save it to."
    return lasts + f"{prefix}cfg.save keeps it in {file_name}."


def _cfg_scope_markup(prefix: str, key: str, file_name: str) -> str:
    """``_cfg_scope_text`` as a dim line of a page."""
    return f"  [{_SEP}]{escape_markup(_cfg_scope_text(prefix, key, file_name))}[/]"


def _cfg_rows(ctx: PluginContext, uses: Mapping[str, str]) -> list[list[Piece]]:
    """A row per declared key: ``path = value``, the path a link to the key's page, then how the command uses it."""
    pairs = [(path, f"{path} = {_cfg_text(cfg_value(ctx.cfg, path))}") for path in uses]
    width = max(len(pair) for _, pair in pairs)
    file_name = _cfg_file_name(ctx)
    return [
        [
            Piece("  "),
            Piece(
                path,
                replace(_help_link(path), tip=_cfg_scope_text(ctx.prefix, path, file_name)),
                _OPT,
            ),
            Piece(pair[len(path) :].ljust(width - len(path))),
            Piece("  " + interpolate_help(uses[path], ctx.prefix)),
        ]
        for path, pair in pairs
    ]


def _used_by_rows(prefix: str, users: Sequence[tuple[str, str]]) -> list[list[Piece]]:
    """A row per command that declared the key: its name, a link to its page, then how it uses the key.

    The column padding is its own piece, as in ``_cfg_rows``: a link
    covers exactly the name (registry ``links-are-data``).
    """
    width = max(len(prefix + name) for name, _ in users)
    return [
        [
            Piece("  "),
            Piece(prefix + name, _help_link(name), _CMD),
            Piece(" " * (width - len(prefix + name)) + "  " + interpolate_help(use, prefix)),
        ]
        for name, use in users
    ]


def _render_cfg_key_page(ctx: PluginContext, path: str) -> None:
    """The page of a config key: what it means, its value and when a change to it takes effect, the commands that use it and how, where a change lasts."""
    prefix = ctx.prefix
    entry = CFG_HELP[path.rpartition(".")[2]]
    desc = interpolate_help(entry[0], prefix)
    valid = entry[1]() if callable(entry[1]) else interpolate_help(entry[1], prefix)
    ctx.io.output_markup(_section_markup("NAME"))
    ctx.io.output_markup(f"  [{_OPT}]{escape_markup(path)}[/] - {escape_markup(desc)}")
    ctx.io.output_markup("")
    ctx.io.output_markup(_section_markup("VALUE"))
    value, default = cfg_value(ctx.cfg, path), cfg_value({}, path)
    line = f"{path} = {_cfg_text(value)}"
    if value != default:
        line += f"  (default {_cfg_text(default)})"
    ctx.io.output_markup(f"  {escape_markup(line)}")
    if valid:
        ctx.io.output_markup(f"  [{_SEP}]Valid: {escape_markup(valid)}[/]")
    applies = applies_line(path)
    if applies:
        ctx.io.output_markup(f"  [{_SEP}]{escape_markup(applies)}[/]")
    # FILE: the mechanism behind the value -- the active config, a JSON
    # file in its own folder, and the key's spelling in it.
    file_name = _cfg_file_name(ctx)
    if file_name:
        ctx.io.output_markup("")
        ctx.io.output_markup(_section_markup("FILE"))
        ctx.io.output_markup(
            f"  [{_OPT}]{escape_markup(file_name)}[/]  "
            f"{escape_markup(_cfg_json_fragment(path, value))}"
        )
        ctx.io.output_markup(
            f"  [{_SEP}]The active config, JSON, in its own folder.  "
            f"{escape_markup(prefix + 'cfg.edit')} opens it in the editor (Ctrl+F finds a key); "
            f"{escape_markup(prefix + 'help.open config')} explains the file.[/]"
        )
    users = cfg_users(ctx.internal.plugins).get(path, [])
    if users:
        ctx.io.output_markup("")
        ctx.io.output_markup(_section_markup("USED BY"))
        for segments in _used_by_rows(prefix, users):
            ctx.io.output_markup_segments(segments)
    ctx.io.output_markup("")
    ctx.io.output_markup(_cfg_scope_markup(prefix, path.rpartition(".")[2], file_name))


def _write_docstring(ctx: PluginContext, docstring: str) -> None:
    """Format and write a Google-style docstring with markup.

    Detects a summary line (first non-blank line followed by a blank line)
    and renders it bold. Lines matching the Google-style ``word:`` pattern
    (e.g. ``Args:``, ``ctx: Plugin context``) have the label portion
    rendered bold while the rest of the line stays normal.

    Args:
        ctx: Plugin context for output.
        docstring: Raw docstring string from the handler function.
    """
    lines = inspect.cleandoc(docstring).splitlines()
    has_summary = len(lines) >= 2 and lines[1].strip() == ""
    for i, line in enumerate(lines):
        text = line.rstrip()
        if i == 0 and has_summary:
            ctx.io.output_markup(f"  [bold]{escape_markup(text)}[/]")
        elif m := _LABEL_RE.match(text):
            indent, label, rest = m.groups()
            ctx.io.output_markup(
                f"  {escape_markup(indent)}[bold]{escape_markup(label)}[/]{escape_markup(rest)}"
            )
        else:
            ctx.io.output(f"  {text}")


# ── Capability rendering ─────────────────────────────────────────────────────


def _required_capability_rows(needs: CapabilitySet) -> list[tuple[str, str]]:
    """Return ``(name, hint)`` pairs for restrictive capabilities a command
    declares. Baseline capabilities are skipped -- a command that uses
    terminal output doesn't need a line saying so.

    Hints are declared on the fields they describe (``_restricted`` in
    ``termapy.plugins.capabilities``); ``REQUIREMENT_HINTS`` is computed
    from them.  Indexing is deliberately direct
    (no membership filter): a missing entry is a test failure, not a
    silently dropped row -- the old silent skip hid every interactive /
    gui_apps declaration from /help.
    """
    return [(name, REQUIREMENT_HINTS[name]) for name in needs.missing_from(_BASELINE_CAPS)]


# ── Capability pages ─────────────────────────────────────────────────────────
# Every fact is the field's (registry capability-declared-once): the hint,
# whether it is session state, which frontends provide it.  The commands
# needing one are read from the registry, as an idiom's TAKEN BY list is.


def _capability_link(name: str) -> Link:
    """A click on a capability's name opens its page; the hover adds who provides it."""
    return Link(f"help {name}", tip=f"Provided by: {' '.join(provided_by(name)) or 'none'}")


def _commands_needing(plugins: Mapping, name: str) -> list[str]:
    """The commands declaring capability ``name``, from the registry, never a claim."""
    return sorted(cmd for cmd, plugin in plugins.items() if getattr(plugin.needs, name))


def _keys_needing(name: str) -> list[str]:
    """The config keys declaring capability ``name`` (``CfgKey.needs``), in schema order."""
    return [record.path for record in CFG_KEYS if name in record.needs]


def _session_state_text(ctx: PluginContext, name: str) -> str | None:
    """``session state: No config loaded.`` for a capability any frontend can reach, else None."""
    if name not in ATTAINABLE:
        return None
    state = STATE_MESSAGES.get(name)
    return f"session state: {state_message(name, ctx.prefix)}" if state else "session state"


def _render_capability_list(ctx: PluginContext) -> None:
    """The CAPABILITIES section of ``/help capability``: every one, its hint and who provides it, each a link."""
    ctx.io.output_markup("")
    ctx.io.output_markup(_section_markup("CAPABILITIES"))
    width = max(len(name) for name in REQUIREMENT_HINTS)
    for name, hint in REQUIREMENT_HINTS.items():
        # No frontend at all: a machine setting is off (os_shell).
        where = _session_state_text(ctx, name) or " ".join(provided_by(name)) or "none"
        ctx.io.output_markup_segments(
            [
                Piece("  "),
                Piece(name, _capability_link(name), _OPT),
                Piece(" " * (width - len(name)) + " - "),
                Piece(interpolate_help(hint, ctx.prefix)),
                Piece(f"  [{where}]", None, _SEP),
            ]
        )


def _render_capability_page(ctx: PluginContext, name: str) -> None:
    """``/help gui_apps``: the hint, who provides it, whether this session has it, and the commands needing it."""
    prefix = ctx.prefix
    hint = interpolate_help(REQUIREMENT_HINTS[name], prefix)
    ctx.io.output_markup(_section_markup("NAME"))
    ctx.io.output_markup_segments([Piece("  "), Piece(name, None, _CMD), Piece(f" - {hint}")])
    ctx.io.output_markup("")
    ctx.io.output_markup(_section_markup("DESCRIPTION"))
    ctx.io.output_markup_segments(
        [
            Piece("  A capability: what a command needs from where it runs ("),
            Piece(f"{prefix}help capability", _help_link("capability"), _CMD),
            Piece(")."),
        ]
    )
    if name in ATTAINABLE:
        ctx.io.output_markup("  Provided by: any frontend, as session state")
        if name in STATE_MESSAGES:
            ctx.io.output_markup(f"  Until then: {escape_markup(state_message(name, prefix))}")
    else:
        provided = "  ".join(
            f"{env} (current)" if env == ctx.environment else env for env in provided_by(name)
        )
        provided = provided or "none"
        ctx.io.output_markup(f"  Provided by: {escape_markup(provided)}")
    answer = "yes" if getattr(_effective_capabilities(ctx), name) else "no"
    ctx.io.output_markup_segments([Piece("  This session: "), Piece(answer)])
    needing = _commands_needing(ctx.internal.plugins, name)
    if needing:
        _write_refs(ctx, "NEEDED BY", needing)
    keys = _keys_needing(name)
    if keys:
        _write_refs(ctx, "CONFIG KEYS NEEDING IT", keys, commands=False)
    ctx.io.output_markup("")
    ctx.io.output_markup(_section_markup("SEE ALSO"))
    ctx.io.output_markup_segments(
        [Piece("  "), Piece(f"{prefix}help capability", _help_link("capability"), _CMD)]
    )


# ── Forgiving /help search ───────────────────────────────────────────────────


def _find_candidates(term: str, plugins: Mapping, prefix: str) -> list[str]:
    """Return command names whose name or short help contains every word of ``term``.

    Substring match, case-insensitive. Multi-word queries AND-match across
    name+help. This is the ``/help`` lookup's forgiving layer -- narrower than
    ``/search`` (which hits args/long_help/flags too). Returns command names
    sorted alphabetically.

    ``prefix`` is the live REPL prefix, used to interpolate each plugin's
    short help before matching so a search for ``!cfg`` finds entries whose
    help says ``{prefix}cfg``.
    """
    words = [word.lower() for word in term.split() if word]
    if not words:
        return []
    hits: list[str] = []
    for name, plugin in plugins.items():
        help_text = interpolate_help(plugin.help, prefix)
        haystack = f"{name} {help_text}".lower()
        if all(word in haystack for word in words):
            hits.append(name)
    return sorted(hits)


def _siblings_for_see_also(name: str, plugins: Mapping) -> list[str]:
    """Return SEE ALSO entries for a command: siblings, plus parent if dotted.

    Siblings = other children of the same parent. For a leaf ``cap.poll``
    that's ``cap.bin``, ``cap.hex``, ``cap.stop``, ``cap.struct``, ``cap.text``,
    and the parent ``cap`` appended at the end. For a pure root with no
    peers the list is empty and the section is skipped.
    """
    parent, sep, _ = name.rpartition(".")
    if not sep:
        # Root command; no parent, no siblings under a shared parent.
        return []
    siblings = sorted(n for n in plugins if n.rpartition(".")[0] == parent and n != name)
    siblings.append(parent)
    return siblings


# ── Row rendering (shared by landscape + candidates + /help.plugin) ──────────


def _landscape_row(
    prefix: str, name: str, plugin: PluginInfo, cmd_w: int, needles: list[str] | None = None
) -> list[Piece]:
    """One row of the clean name + one-liner layout, as pieces.

    The command's name links to its help page (registry
    ``links-are-data``); where nothing can click, the pieces are the
    markup this row always was.  A name not yet stable is italic, with its
    level in the tooltip: the exception a reader notices, not a column of
    ``stable`` (registry ``maturity-declared-once``).  Pass ``needles`` only in
    search-result contexts; underlining is the "here's why this matched"
    affordance and does not belong on the no-args landscape or
    exact-match man page.
    """
    help_text = interpolate_help(plugin.help, prefix)
    maturity = getattr(plugin, "maturity", "stable")
    link = _help_link(name)
    style = _CMD
    if maturity != "stable":
        link = replace(link, tip=_status_pieces(maturity))
        style = f"{_CMD} italic"
    pieces = [Piece("  "), Piece(prefix, link, style)]
    pieces += [
        Piece(part, link, f"{style} underline" if matched else style)
        for part, matched in match_parts(name, needles)
    ]
    pad = max(0, cmd_w + 2 - (2 + len(prefix) + len(name)))
    pieces.append(Piece(" " * pad + "  "))
    pieces += [
        Piece(part, None, "underline" if matched else "")
        for part, matched in match_parts(help_text, needles)
    ]
    return pieces


def _group_note(plugins: list, ctx: PluginContext) -> str:
    """Why a whole group cannot run right now, or ``""`` when any of it can.

    Derived, never typed: the session state EVERY command in the group
    lacks is the group's note, read through ``capabilities.STATE_MESSAGES``
    (registry ``state-messages-one-owner``).  A group with one runnable
    command has no note -- the fold row is about the group, and a
    per-command gate is the command's own answer at dispatch.
    """
    effective = _effective_capabilities(ctx)
    shared: set[str] | None = None
    for plugin in plugins:
        missing = {need for need in plugin.needs.missing_from(effective) if need in STATE_MESSAGES}
        if not missing:
            return ""
        shared = missing if shared is None else (shared & missing)
        if not shared:
            return ""
    if not shared:
        return ""
    # Deterministic when a group lacks several: the field order declares
    # the precedence (a config before the port it opens).
    need = next(name for name in STATE_MESSAGES if name in shared)
    return state_message(need, ctx.prefix).rstrip(".")


def _fold_row(group: str, plugins: list, ctx: PluginContext, cmd_w: int, note: str) -> list[Piece]:
    """One folded group: the command that expands it, the count, the names.

    The row is entirely derived from the registry -- no table of blurbs
    to go stale, so a plugin joining a group shows up here by declaring
    it (registry ``help-group-declared``).  The whole row links to the
    expansion, so clicking anywhere on it opens the group.
    """
    link = Link(f"help.group {group}")
    opener = f"{ctx.prefix}help.group {group}"
    pieces = [Piece("  "), Piece(opener, link, _CMD)]
    pieces.append(Piece(" " * max(2, cmd_w - len(opener) + 2)))
    count = f"{len(plugins):d} command{'' if len(plugins) == 1 else 's'}"
    pieces.append(Piece(f"{count:<12}", link, _SEP))
    names = ", ".join(sorted(name for name, _ in plugins))
    pieces.append(Piece(_truncate(names, _FOLD_NAMES_W), link, ""))
    if note:
        pieces.append(Piece(f"   {note}", link, _SEP))
    return pieces


def _fold_opener_w(group_names: list[str], prefix: str) -> int:
    """The column the folded rows' counts start in: the longest opener."""
    if not group_names:
        return 0
    return max(len(f"{prefix}help.group {group}") for group in group_names)


def _truncate(text: str, width: int) -> str:
    """``text`` cut to ``width`` on a name boundary, ending in ``...`` when cut."""
    if len(text) <= width:
        return text
    cut = text[: width - 3].rsplit(", ", 1)[0]
    return f"{cut}, ..."


def _compute_cmd_w(names: list[str], prefix: str) -> int:
    """Derive the command column width from the longest name.

    Capped at ``_MAX_CMD_COL`` so a single very long plugin name can't
    shove the help column off the right edge of the terminal.
    """
    if not names:
        return _MAX_CMD_COL
    longest = max(len(f"{prefix}{n}") for n in names)
    return min(longest + 2, _MAX_CMD_COL)


# ── Man-page detail view ─────────────────────────────────────────────────────


def _bare_pieces(plugin: PluginInfo, name: str, prefix: str, plugins: Mapping) -> list[Piece]:
    """What a bare invocation does, from ``picker=`` and ``bare_sub=``; ``[]`` when undeclared.

    The one wording for every command (registry ``bare-declared``), in
    the dispatcher's order -- the picker where the host has one, then
    ``PluginInfo.bare_command``, the ``bare_sub`` or the picker's list:
    ``bare: opens the Cfg picker in the TUI; elsewhere runs /cfg.list``,
    ``bare: runs /mem.info``, ``bare: runs /cap.explore; with no desktop,
    /cap.list`` (a ``bare_without_desktop`` twin).  A click does what the line says: the
    picker's name runs the bare command, which opens it, as its button
    does, and the command it runs elsewhere runs itself when it declares
    ``shows``.  One that does not fills the input line instead:
    ``/mem.info`` talks to the device, and reading a help page must not
    (registry ``shows-declared``).
    """
    sub: list[Piece] = []
    target = plugin.bare_command
    if target in plugins:
        sub = [Piece(prefix + target, Link(target, run=plugins[target].shows))]
    twin = plugin.bare_command_here(gui_apps=False)
    if sub and twin != target:
        # The twin that runs where there is no desktop: the same page in every session.
        runs = plugins[twin.split()[0]].shows
        sub += [Piece("; with no desktop, "), Piece(prefix + twin, Link(twin, run=runs))]
    if plugin.picker:
        picker = [
            Piece("bare: opens the "),
            Piece(f"{plugin.picker.capitalize()} picker", Link(name)),
            Piece(" in the TUI"),
        ]
        return [*picker, Piece("; elsewhere runs "), *sub] if sub else picker
    return [Piece("bare: runs "), *sub] if sub else []


def _shell_twin(name: str) -> str:
    """``termapy --ports``: the flag that runs command ``name``'s job from the shell, or "" when none does.

    Read from ``entry.FLAG_TWINS``, the one table of twins, the other way
    round: the flag's ``--help`` names the command, and the command's page
    names the flag (registry ``flag-twins-declared``).
    """
    from termapy.entry import FLAG_TWINS

    flags = [flag for flag, command in FLAG_TWINS.items() if command == name]
    return f"termapy {flags[0]}" if flags else ""


def _render_man_page(
    ctx: PluginContext, name: str, plugin: PluginInfo, dev_mode: bool = False
) -> None:
    """Render a command's full detail view in man-page format.

    Sections: NAME, STATUS, CURRENT STATE (if declared), SYNOPSIS (if args),
    DESCRIPTION, FLAGS (if any),
    REQUIRED CAPABILITIES (if restrictive caps), SUBCOMMANDS (if children), SEE ALSO
    (if siblings/parent exist), then the ``help_list`` table (if declared).
    Empty sections are skipped so the page stays dense.

    No underlining on this path -- it's an exact-match detail view,
    nothing is a "search hit" to highlight.
    """
    prefix = ctx.prefix
    plugins = ctx.internal.plugins
    # What every page shares waits behind --verbose or a hover, and what is
    # left is about this command (registry help-page-specific).
    full = dev_mode or ctx.output_level == "verbose"

    # The command's name, on each line that starts with it: a click
    # fills the input line with it (registry links-are-data).
    command = Piece(prefix + name, replace(_try_link(name), tip=_name_tip(plugin)), _CMD)

    # NAME ────────────────────────────────────────────────────────────────────
    ctx.io.output_markup(_section_markup("NAME"))
    help_line = interpolate_help(plugin.help, prefix)
    ctx.io.output_markup_segments([Piece("  "), command, Piece(f" - {help_line}")])

    # STATUS ──────────────────────────────────────────────────────────────────
    # How settled the command is, in its color (registry maturity-declared-once).
    maturity = getattr(plugin, "maturity", "stable")
    if full or maturity != "stable":
        ctx.io.output_markup("")
        ctx.io.output_markup(_section_markup("STATUS"))
        ctx.io.output_markup("  " + pieces_markup(_status_pieces(maturity)))

    # CURRENT STATE ───────────────────────────────────────────────────────────
    # Run for the answer, right here at the top: what the session holds now,
    # beside what the command is.  The developer page is about the code.
    if plugin.state and not dev_mode:
        _render_current_state(ctx, name)

    # SYNOPSIS ────────────────────────────────────────────────────────────────
    # A declared bare form gets its own line, built from the declaration,
    # so every command's bare behavior reads the same way; a command with a
    # flag twin shows how the shell runs the same job.
    bare = _bare_pieces(plugin, name, prefix, plugins)
    shell = _shell_twin(name)
    if plugin.args or bare or shell:
        ctx.io.output_markup("")
        ctx.io.output_markup(_section_markup("SYNOPSIS"))
        if plugin.args:
            ctx.io.output_markup_segments(
                [Piece("  "), command, Piece(" "), *_synopsis_with_idioms(plugin.args)]
            )
        if bare:
            ctx.io.output_markup_segments([Piece("  "), command, Piece(" -- "), *bare])
        if shell:
            ctx.io.output_markup(
                f"  {escape_markup(shell)} [dim]-- from the shell, without a session[/]"
            )

    # DESCRIPTION ─────────────────────────────────────────────────────────────
    # Developer mode shows the handler's Python docstring instead.
    if dev_mode:
        ctx.io.output_markup("")
        ctx.io.output_markup(_section_markup("DESCRIPTION (developer)"))
        docstring = getattr(plugin.handler, "__doc__", None)
        if docstring:
            _write_docstring(ctx, docstring)
        else:
            ctx.io.output("  (no docstring)")
    else:
        # long_help may be a str or a callable(ctx) -> str. resolve_long_help
        # normalizes, catching any exception from a dynamic callable so that
        # /help rendering never itself fails.
        lh = resolve_long_help(plugin, ctx)
        if lh:
            ctx.io.output_markup("")
            ctx.io.output_markup(_section_markup("DESCRIPTION"))
            # The markup channel, not output(), so a dynamic state line
            # keeps its color; every other line is escaped prose.
            for line in lh.strip().splitlines():
                ctx.io.output_markup(f"  {_long_help_line_markup(line)}")

    # PARAMETERS ──────────────────────────────────────────────────────────────
    # Synthesized from Command.params -- the single source of truth for a
    # declared command's arguments (synopsis above comes from the same list).
    if plugin.params:
        ctx.io.output_markup("")
        ctx.io.output_markup(_section_markup("PARAMETERS"))
        for line in render_parameters_block(plugin.params):
            ctx.io.output_markup(escape_markup(interpolate_help(line, ctx.prefix)))

    # FLAGS ───────────────────────────────────────────────────────────────────
    rows = canonical_flags(plugin.flags)
    if rows:
        ctx.io.output_markup("")
        ctx.io.output_markup(_section_markup("FLAGS"))
        for canonical, aliases, desc in rows:
            names = ", ".join([canonical, *aliases])
            ctx.io.output_markup(f"  [{_OPT}]{escape_markup(names)}[/] - {escape_markup(desc)}")

    # CONFIG ──────────────────────────────────────────────────────────────────
    # The keys the command declared it depends on, each with its live value
    # and how this command uses it, then where a change lasts.
    if plugin.cfg:
        ctx.io.output_markup("")
        ctx.io.output_markup(_section_markup("CONFIG"))
        for segments in _cfg_rows(ctx, plugin.cfg):
            ctx.io.output_markup_segments(segments)
        if full:
            ctx.io.output_markup(_cfg_scope_markup(prefix, "<key>", _cfg_file_name(ctx)))

    # REQUIRED CAPABILITIES ───────────────────────────────────────────────────
    # Named to round-trip with the code: the rows are CapabilitySet fields,
    # declared as needs=CapabilitySet.<PROFILE> on the Command, so
    # grep -i capabilit finds the feature from the help page.
    # The rows double as LIVE STATUS: each is checked against the engine's
    # effective set -- the same answer the dispatch gate uses, including
    # the dynamic fields (serial_connected, block_until) -- so a
    # requirement the session can't meet right now renders yellow with a
    # "(missing)" marker.  The marker is text, not just color, so MCP and
    # no-color output carry the status too.
    # A met row is for the plugin writer, not the person at the device, so
    # it waits behind --verbose; a missing one explains a refusal and stays
    # (registry help-page-specific).
    effective = _effective_capabilities(ctx)
    required = [
        row
        for row in _required_capability_rows(plugin.needs)
        if full or not getattr(effective, row[0])
    ]
    # A command that uses the port by argument has no row of its own in
    # needs; its declaration (uses_port) is shown as a hedged row, always
    # when the port is closed, else behind --verbose like a met row.
    by_argument = plugin.uses_port and (full or not effective.serial_connected)
    if required or by_argument:
        ctx.io.output_markup("")
        # The title is a link to the idea (/help capability); each name a
        # link to that capability's page: who provides it, the other
        # commands needing it.
        ctx.io.output_markup_segments(
            [Piece("REQUIRED CAPABILITIES", _help_link("capability"), "bold")]
        )
        for cap_name, hint in required:
            met = getattr(effective, cap_name)
            pieces = [
                Piece("  "),
                Piece(cap_name, _capability_link(cap_name), _OPT if met else _REQ),
                Piece(" - "),
                Piece(interpolate_help(hint, ctx.prefix), None, _SEP),
            ]
            if not met:
                pieces += [Piece(" "), Piece("(missing)", None, _REQ)]
            ctx.io.output_markup_segments(pieces)
        if by_argument:
            ctx.io.output_markup_segments(
                [
                    Piece("  "),
                    Piece("serial_connected", _capability_link("serial_connected"), _OPT),
                    Piece(" - "),
                    Piece(
                        "for the arguments that send to the device; a one-shot opens the port first",
                        None,
                        _SEP,
                    ),
                ]
            )

    # AVAILABLE ───────────────────────────────────────────────────────────────
    # Symmetric "where does this run" matrix across all known environments.
    # Derived from comparing plugin.needs against ENVIRONMENTS -- single
    # source of truth, no per-host special casing.  Future hosts get a
    # column for free by adding an entry to ENVIRONMENTS in plugins.py.
    # Right only while every frontend that meets a command's needs
    # registers it: test_architecture pins that (registry
    # available-matches-registration).
    # ENVIRONMENTS treats dynamic capabilities as attainable (see its
    # comment), so this matrix means "could ever run there"; right-now
    # status lives in the REQUIRED CAPABILITIES rows above.  The column
    # matching ctx.environment is marked "(current)" so the reader knows
    # which one they are in.
    cells: list[str] = []
    missing_by_env: dict[str, list[str]] = {}
    for env_name, env_caps in ENVIRONMENTS.items():
        missing = plugin.needs.missing_from(env_caps)
        if missing:
            cell = f"[{_REQ}]{escape_markup(env_name)}: no[/]"
            missing_by_env[env_name] = missing
        else:
            cell = f"[{_OPT}]{escape_markup(env_name)}: yes[/]"
        if env_name == ctx.environment:
            cell += f" [{_SEP}](current)[/]"
        cells.append(cell)
    if full or missing_by_env:
        ctx.io.output_markup("")
        ctx.io.output_markup(_section_markup("AVAILABLE"))
        ctx.io.output_markup("  " + "   ".join(cells))
    if missing_by_env:
        # Group identical missing-capability sets so the explanation stays compact.
        # ``frozenset`` keys de-duplicate envs with the same gate.
        groups: dict[frozenset[str], list[str]] = {}
        for env_name, missing in missing_by_env.items():
            groups.setdefault(frozenset(missing), []).append(env_name)
        # Phrasing: the COMMAND requires the capability; the environment
        # doesn't supply it.  "MCP does not provide: gui_apps" reads
        # correctly either way.  Each capability's name is a link to its
        # page: this note is where a person at the device meets the word.
        note = [Piece("  (", None, _SEP)]
        for index, (missing_set, env_names) in enumerate(groups.items()):
            if index:
                note.append(Piece("; ", None, _SEP))
            note.append(Piece(f"{'/'.join(env_names)} does not provide: ", None, _SEP))
            for cap_index, cap_name in enumerate(sorted(missing_set)):
                if cap_index:
                    note.append(Piece(", ", None, _SEP))
                note.append(Piece(cap_name, _capability_link(cap_name), _SEP))
        note.append(Piece(")", None, _SEP))
        ctx.io.output_markup_segments(note)

    # SUBCOMMANDS ─────────────────────────────────────────────────────────────
    # Clean name + one-liner, no args column. This is the fix for the
    # pre-redesign "wall of text" complaint on /help cap.
    if plugin.children:
        children = [(n, plugins[n]) for n in sorted(plugin.children) if n in plugins]
        if children:
            ctx.io.output_markup("")
            ctx.io.output_markup(_section_markup("SUBCOMMANDS"))
            cmd_w = _compute_cmd_w([n for n, _ in children], prefix)
            for child_name, child in children:
                ctx.io.output_markup_segments(_landscape_row(prefix, child_name, child, cmd_w))

    # SEE ALSO ────────────────────────────────────────────────────────────────
    see = _siblings_for_see_also(name, plugins)
    if see and full:
        _write_refs(ctx, "SEE ALSO", see)

    # Source annotation for non-built-in plugins (preserved from old renderer).
    if plugin.source not in ("built-in", "app"):
        ctx.io.output_markup("")
        ctx.io.output_markup(f"  [{_SRC}](source: {escape_markup(plugin.source)})[/]")

    # What the default page left out is one click away: the verbose form
    # (registry help-page-specific).  Before the help_list table, which
    # ends the page.
    if not full:
        ctx.io.output_markup("")
        ctx.io.output_markup_segments(
            [
                Piece("  "),
                Piece(f"{prefix}help {name} --verbose", Link(f"help {name} --verbose"), _CMD),
                Piece(" shows the rest: status, where it runs, see also.", None, _SEP),
            ]
        )

    _render_help_list(ctx, name, plugin)


def _effective_capabilities(ctx: PluginContext) -> CapabilitySet:
    """What a command can do right now: the set the dispatch gate checks."""
    if ctx.internal.effective_capabilities is not None:
        return ctx.internal.effective_capabilities()
    return ctx.capabilities


def _write_more_link(ctx: PluginContext, more: int, name: str) -> None:
    """The line under a shortened answer: how much is left, and a click that runs the whole."""
    if more > 0:
        ctx.io.output_markup_segments(
            [
                Piece("  "),
                Piece(f"... {more} more: ", None, _SEP),
                Piece(ctx.prefix + name, Link(name), _CMD),
            ]
        )


def _write_table(ctx: PluginContext, view: TableView, name: str, limit: int) -> None:
    """``view``'s first ``limit`` rows as page lines, the title still counting them all, then the link.

    Its lines are page lines, each piece in the table line's color, so
    they sit in the page's column in every frontend, and what a click on a
    row does is the list's (registry ``links-are-data``).
    """
    shown = replace(view, records=view.records[:limit], total=len(view.records))
    for segments, color in shown.segment_lines(clickable=ctx.io.can_click()):
        pieces = [piece._replace(style=piece.style or color) for piece in segments]
        ctx.io.output_markup_segments([Piece("  "), *pieces])
    _write_more_link(ctx, len(view.records) - len(shown.records), name)


def _render_current_state(ctx: PluginContext, name: str) -> None:
    """The CURRENT STATE section: run the state command and show its answer (``Command.state``).

    A short answer shows whole and a long one shows its start and a link
    to the rest.  A failure is shown too, dim, because ``Disconnected.``
    is the state.  Every value is escaped (registry ``markup-escape``).
    """
    read_state = ctx.internal.read_state
    if read_state is None:
        return
    result = read_state(name)
    view = result.view
    ctx.io.output_markup("")
    ctx.io.output_markup(_section_markup("CURRENT STATE"))
    if not result.success:
        for line in result.error.splitlines():
            ctx.io.output_markup(f"  [{_SEP}]{escape_markup(line)}[/]")
    elif isinstance(view, TableView):
        # An empty table is its own "<title> - empty" line.
        _write_table(ctx, view, name, _HELP_STATE_ROWS)
    elif isinstance(view, RecordView) and view.items:
        for line in replace(view, items=view.items[:_HELP_STATE_ROWS]).lines():
            ctx.io.output_markup(line)
        _write_more_link(ctx, len(view.items) - _HELP_STATE_ROWS, name)
    else:
        lines = value_text(result.value).splitlines() or ["(none)"]
        for line in lines[:_HELP_STATE_ROWS]:
            cut = f"{line[:_HELP_STATE_WIDTH]}..." if len(line) > _HELP_STATE_WIDTH else line
            line_markup = green(cut)
            ctx.io.output_markup(f"  {line_markup}")
        _write_more_link(ctx, len(lines) - _HELP_STATE_ROWS, name)


def _render_help_list(ctx: PluginContext, name: str, plugin: PluginInfo) -> None:
    """End the page with the table of the list ``help_list`` names, indented like a section.

    ``/help cfg`` shows the configs and ``/help run`` the scripts: the
    command's own list, run bare through dispatch as CURRENT STATE runs a
    command (``read_state``), so its rows, and what a click on a name does
    (registry ``links-are-data``), are that list's.  A folder of hundreds
    of screenshots shows its newest ``_HELP_LIST_ROWS``, the title still
    counting them all, then a link to the whole list.  Left off when the
    list cannot run now (``/help run`` with no config loaded) or holds
    nothing.
    """
    read_state = ctx.internal.read_state
    if not plugin.help_list or read_state is None:
        return
    list_name = f"{name}.{plugin.help_list}"
    view = read_state(list_name).view
    if not isinstance(view, TableView) or not view.records:
        return
    ctx.io.output_markup("")
    # The heading is the list's noun, plural: CONFIGS, SCRIPTS, SCREENSHOTS,
    # LOGS, and FILES for a folder whose FolderSpec keeps the default noun (cap/).
    ctx.io.output_markup(_section_markup(f"{view.noun}s".upper()))
    _write_table(ctx, view, list_name, _HELP_LIST_ROWS)


def _render_target_man_page(ctx: PluginContext, tc: SimpleNamespace) -> None:
    """Render a device-supplied command in the same man-page shape as plugins.

    Sections: NAME, SYNOPSIS (if args), DESCRIPTION (if long_help),
    FLAGS (if any).  The source line always reads "target device" so
    users can see at a glance that a command came from the active
    profile rather than a plugin.

    There is intentionally no REQUIRED CAPABILITIES, SUBCOMMANDS, or SEE ALSO --
    device commands have no capability declarations, no subcommand
    tree, and no sibling relationships in termapy's registry.

    Every field comes from the device's profile, so all of it is escaped,
    long_help included: a profile has no state lines to pass through.
    """
    name_markup = escape_markup(tc.name)

    # NAME ────────────────────────────────────────────────────────────────────
    ctx.io.output_markup(_section_markup("NAME"))
    ctx.io.output_markup(f"  [{_CMD}]{name_markup}[/] - {escape_markup(tc.help)}")

    # SYNOPSIS ────────────────────────────────────────────────────────────────
    if tc.args:
        ctx.io.output_markup("")
        ctx.io.output_markup(_section_markup("SYNOPSIS"))
        ctx.io.output_markup(f"  [{_CMD}]{name_markup}[/] {synopsis_markup(tc.args)}")

    # DESCRIPTION ─────────────────────────────────────────────────────────────
    if tc.long_help:
        ctx.io.output_markup("")
        ctx.io.output_markup(_section_markup("DESCRIPTION"))
        for line in tc.long_help.strip().splitlines():
            ctx.io.output_markup(f"  {escape_markup(line)}")

    # FLAGS ───────────────────────────────────────────────────────────────────
    # The profile-command view carries a ``flags`` mapping of the same
    # shape as a Command's, so the rows render the same way.
    rows = canonical_flags(tc.flags)
    if rows:
        ctx.io.output_markup("")
        ctx.io.output_markup(_section_markup("FLAGS"))
        for canonical, aliases, desc in rows:
            names = ", ".join([canonical, *aliases])
            ctx.io.output_markup(f"  [{_OPT}]{escape_markup(names)}[/] - {escape_markup(desc)}")

    ctx.io.output_markup("")
    ctx.io.output_markup(f"  [{_SRC}](source: target device)[/]")


# ── Idiom pages ──


def _commands_taking(plugins: Mapping, idiom: Idiom) -> list[str]:
    """The visible commands whose synopsis offers one of ``idiom``'s words, from the registry.

    Never a claim typed on the page: ``cycle`` is on some enumerated settings
    and not others, and this list is what is true today.
    """
    return sorted(
        name
        for name, plugin in plugins.items()
        if plugin.args
        and any(token in idiom.tokens for token in _IDIOM_TOKEN_RE.findall(plugin.args))
    )


def _render_idiom_page(ctx: PluginContext, idiom: Idiom) -> None:
    """``/help cycle``: what the idiom means and, for a synopsis word, the commands that take it."""
    prefix = ctx.prefix
    summary = interpolate_help(idiom.summary, prefix)
    ctx.io.output_markup(_section_markup("NAME"))
    ctx.io.output_markup_segments(
        [Piece("  "), Piece(idiom.name, None, _CMD), Piece(f" - {summary}")]
    )
    ctx.io.output_markup("")
    ctx.io.output_markup(_section_markup("DESCRIPTION"))
    for line in interpolate_help(idiom.page, prefix).strip().splitlines():
        ctx.io.output_markup(f"  {escape_markup(line)}")
    # The one idiom whose page ends in a table: the capabilities, read from
    # the fields, each a link to its own page.
    if idiom.name == "capability":
        _render_capability_list(ctx)
    takers = _commands_taking(ctx.internal.plugins, idiom)
    if takers:
        _write_refs(ctx, "TAKEN BY", takers)
    _write_refs(ctx, "SEE ALSO", ["help.idioms"])


# ── Candidate list rendering ─────────────────────────────────────────────────


def _render_candidates(ctx: PluginContext, term: str, names: list[str]) -> None:
    """Render a candidate list produced by `_find_candidates`.

    Underlines the search term (it's a search-result context). Uses the
    same columnar layout as the landscape view so users see one visual
    idiom across both modes.
    """
    prefix = ctx.prefix
    plugins = ctx.internal.plugins
    words = [word for word in term.split() if word]
    ctx.io.output_markup(f"Candidates matching [{_CMD}]{underline_markup(term, words)}[/]:")
    cmd_w = _compute_cmd_w(names, prefix)
    for name in names:
        plugin = plugins[name]
        ctx.io.output_markup_segments(_landscape_row(prefix, name, plugin, cmd_w, needles=words))


# ── Extension hook: extra man-page section ───────────────────────────────────


# ── Main /help lookup ────────────────────────────────────────────────────────


def _command_name(ctx: PluginContext, text: str) -> str:
    """The command ``text`` names, without the REPL prefix it may be typed with.

    The prefix is how a command is typed, not part of its name, so
    ``/help /cfg.loaded`` reads as ``/help cfg.loaded``.  It is the live
    ``cmd_prefix`` (``ctx.prefix``), never assumed to be ``/``.  A device
    command is kept as written: its own name may begin with the same text
    (``$GPGGA`` under a ``$`` prefix).
    """
    from termapy.profile import profile_command_view

    prefix = ctx.prefix
    if not prefix or not text.startswith(prefix):
        return text
    if text in profile_command_view(ctx.ns("active_profile")):
        return text
    return text[len(prefix) :]


def _show_command_help(ctx: PluginContext, name: str, dev_mode: bool = False) -> CmdResult:
    """Resolve ``name`` with forgiving lookup:

      1. Exact registry match  -> render man-page detail view.
      2. Target-device command -> render its brief one-line form.
      3. A config key          -> its page: meaning, value, the commands
                                  that use it (`value` = the key path).
      4. A capability          -> its page: hint, who provides it, the
                                  commands needing it (`value` = its name).
      5. A global idiom        -> its page (`value` = the idiom's name).
      6. A help page's name    -> a link to /help.page, before any candidates
                                  (`value` = the page's name when none).
      7. Candidate list        -> name+help substring match, CmdResult.ok
                                  with `value` = the count, `data` = the names.
      8. Zero matches          -> fail with hint to try /search.

    ``dev_mode`` routes exact matches to the developer docstring view
    instead of the normal DESCRIPTION.
    """
    plugins = ctx.internal.plugins

    # 1. An exact match wins.
    plugin = plugins.get(name)
    if plugin is not None:
        _render_man_page(ctx, name, plugin, dev_mode=dev_mode)
        # Resolved name so scripts can confirm what /help matched.
        return CmdResult.ok(value=name)

    # 2. Device command from the active profile.
    from termapy.profile import profile_command_view

    tc = profile_command_view(ctx.ns("active_profile")).get(name)
    if tc is not None:
        _render_target_man_page(ctx, tc)
        return CmdResult.ok(value=name)

    # 3. A config key, after the commands so /help port is the command and
    #    /help serial.port the key; a bare leaf resolves (baud_rate).
    path = cfg_key_path(name)
    if path is not None:
        _render_cfg_key_page(ctx, path)
        return CmdResult.ok(value=path)

    # 4. A capability, after the keys so a key keeps its name: /help gui_apps.
    if name in REQUIREMENT_HINTS:
        _render_capability_page(ctx, name)
        return CmdResult.ok(value=name)

    # 5. A global idiom, after the commands and keys so it can shadow neither.
    idiom = idiom_for(name)
    if idiom is not None:
        _render_idiom_page(ctx, idiom)
        return CmdResult.ok(value=idiom.name)

    # 6. A help page of that name, after the commands so a command keeps its
    #    name: a link to the page, so an agent finds it as a person would.
    page = read_page(name)
    candidates = _find_candidates(name, plugins, ctx.prefix)
    if page is not None:
        lead = "Help page: " if candidates else f"No command matches '{name}'. Help page: "
        ctx.io.output_markup_segments(
            [
                Piece(lead),
                Piece(f"{ctx.prefix}help.page {page.name}", Link(f"help.page {page.name}"), _CMD),
            ]
        )
        if not candidates:
            return CmdResult.ok(value=page.name)

    # 7. Forgiving candidate list (name + short help only -- args, long_help,
    #    and flags live in /search's territory).
    if candidates:
        _render_candidates(ctx, name, candidates)
        return CmdResult.ok(value=len(candidates), data=candidates)

    # 8. No hits anywhere -- hint at the deeper tool.
    p = ctx.prefix
    # Bare names: what /help takes, so a click fills in /help <name>.
    hint = did_you_mean(
        closest(name, [*plugins, *cfg_key_paths(), *REQUIREMENT_HINTS, *IDIOM_WORDS])
    )
    if hint:
        return CmdResult.fail(msg=f"No command matches '{name}'{hint}")
    return CmdResult.fail(
        msg=f"No command matches '{name}'. Try {p}search {name} for a deeper search."
    )


# ── Handlers ─────────────────────────────────────────────────────────────────
# A handler's docstring is its developer help: /help.dev <command> prints it
# and developer /search indexes it, so keep it true (registry handler-docstring).


# ── /help handler (landscape or per-command) ─────────────────────────────────


def _handler(ctx: PluginContext, args: str) -> CmdResult:
    """List REPL commands or show detail for one.

    With no args: clean landscape view grouped by source (names + one-liner
    help only -- no args column, no subcommand counts). With args: forgiving
    lookup that renders an exact match as a man page, otherwise a candidate
    list (substring match on name + short help), or fails with a `/search`
    hint when nothing matches.

    Args:
        ctx: Plugin context for the plugin registry and output.
        args: Optional command name (or search term) to look up.
    """
    # Preserve case: plugin names are conventionally lowercase, but device
    # commands published in v2 profiles (AT+INFO, $GPGGA) are usually upper.
    # Matching exactly lets both kinds round-trip; users who mistype the
    # casing fall through to the forgiving candidate list, which does its
    # own case-insensitive matching internally.
    name = _command_name(ctx, args.strip() if isinstance(args, str) else "")
    prefix = ctx.prefix
    if name:
        return _show_command_help(ctx, name)

    # ── No args: landscape ───────────────────────────────────────────────────
    all_plugins = ctx.internal.plugins

    # ``--mcp`` narrows the landscape to commands an MCP client would see.
    # The MCP host advertises ``ENVIRONMENTS["MCP"]`` so we just check
    # each plugin's needs against that capability set -- same gate the
    # catalog filter applies, no duplication.
    mcp_only = ctx.flag("--mcp")
    mcp_caps = ENVIRONMENTS["MCP"] if mcp_only else None

    # Collect top-level commands by GROUP -- what a command is for, which
    # the command itself declares.  A command that runs only in a script
    # sits in its group (scripting) like any other; its own page says
    # where it runs.  Where a command CAME FROM does not appear in the
    # landscape: a user plugin declaring ``terminal`` sits among the
    # built-ins that did (registry ``help-group-declared``).
    groups: dict[str, list] = {}
    for cmd_name, plugin in all_plugins.items():
        if "." in cmd_name:
            continue
        if mcp_caps is not None and plugin.needs.missing_from(mcp_caps):
            continue
        groups.setdefault(plugin.group, []).append((cmd_name, plugin))

    # Unified column width across every section of the landscape so all
    # rows line up regardless of which section they're in.
    directives = ctx.internal.directives or []
    all_names = [n for names in groups.values() for n, _ in names] + [
        directive.name for directive in directives
    ]
    cmd_w = _compute_cmd_w(all_names, prefix)

    if mcp_only:
        # Make the filter mode unmistakable.  Counts read against
        # everything that would otherwise have been listed top-level
        # (matching the post-filter denominator users care about).
        shown = sum(len(value) for value in groups.values())
        total = sum(1 for n, p in all_plugins.items() if "." not in n)
        ctx.io.output_markup(
            f"[{_SEP}]-- MCP-visible only ({shown:d} of {total:d} top-level) --[/]"
        )
        ctx.io.output_markup("")

    # The terminal group in full, every other group folded to one row, so
    # a first session reads a dozen commands instead of forty.  Nothing is
    # disabled: a folded command dispatches, completes and answers
    # ``/help <name>`` exactly as before.
    # The terminal group is a group like the others, so its heading names
    # the command that opens it, as each folded row does.
    terminal = groups.pop(GROUP_TERMINAL, [])
    if terminal:
        ctx.io.output_markup_segments(
            [
                Piece("-- Terminal (", None, _SEP),
                Piece(
                    f"{prefix}help.group {GROUP_TERMINAL}",
                    Link(f"help.group {GROUP_TERMINAL}"),
                    _CMD,
                ),
                Piece(") --", None, _SEP),
            ]
        )
        for cmd_name, plugin in sorted(terminal, key=lambda x: x[0]):
            ctx.io.output_markup_segments(_landscape_row(prefix, cmd_name, plugin, cmd_w))

    if groups:
        if terminal:
            ctx.io.output_markup("")
        ctx.io.output_markup_segments(
            [
                Piece("-- More (", None, _SEP),
                Piece(f"{prefix}help.more", Link("help.more"), _CMD),
                Piece(" opens them all) --", None, _SEP),
            ]
        )
        fold_w = _fold_opener_w(sorted(groups), prefix)
        for group in sorted(groups):
            members = groups[group]
            note = _group_note([plugin for _, plugin in members], ctx)
            ctx.io.output_markup_segments(_fold_row(group, members, ctx, fold_w, note))

    if directives:
        ctx.io.output_markup("")
        ctx.io.output_markup(f"[{_SEP}]-- Directives --[/]")
        for directive in directives:
            cmd_markup = _pad_markup(f"  [{_CMD}]{escape_markup(directive.name)}[/]", cmd_w + 2)
            ctx.io.output_markup(f"{cmd_markup}  {escape_markup(directive.help)}")

    # The scripts, as /help run ends: /run.list's own table, each name a
    # link that runs it (registry list-one-format, links-are-data).
    run_plugin = all_plugins.get("run")
    if run_plugin is not None:
        _render_help_list(ctx, "run", run_plugin)

    from termapy.profile import profile_command_view

    if profile_command_view(ctx.ns("active_profile")):
        ctx.io.output_markup("")
        _render_target(ctx, cmd_w)

    # Footer: teach the two other modes. Single dim line, always emitted.
    ctx.io.output_markup("")
    prefix_markup = escape_markup(prefix)
    ctx.io.output_markup(
        f"[{_SEP}]Use {prefix_markup}help <term> to find a command (--verbose for its whole "
        f"page), {prefix_markup}search <word> for a deep search.[/]"
    )
    ctx.io.output_markup_segments(
        [
            Piece(f"{prefix}help.idioms", Link("help.idioms"), _CMD),
            Piece(
                " explains the words commands share: --json, --quiet, toggle, cycle.", None, _SEP
            ),
        ]
    )
    # The landscape view's natural scriptable summary is the total
    # command count -- scripts can compare it across cfgs to detect
    # plugin drift, e.g., ``$(N) <- /help.quiet`` then arithmetic.
    return CmdResult.ok(value=len(all_plugins))


# ── /help.target, /help.run, /help.plugin, /help.dev ─────────────────────────


def _handler_target(ctx: PluginContext, args: str) -> CmdResult:
    """Show only device commands from the active profile."""
    from termapy.profile import profile_command_view

    target_cmds = profile_command_view(ctx.ns("active_profile"))
    if not target_cmds:
        ctx.io.result(
            f"No device commands available.  {ctx.prefix}profile.load <path> "
            f"or {ctx.prefix}profile.load cmd=<command> to load one."
        )
        return CmdResult.ok(value=0, data=[])
    _render_target(ctx)
    ctx.io.result(f"{len(target_cmds)} device commands.")
    return CmdResult.ok(value=len(target_cmds), data=sorted(target_cmds))


def _render_target(ctx: PluginContext, cmd_w: int | None = None) -> None:
    """Render the device command table from the active profile.

    Device commands are help-only listings of a connected device's own
    commands.  Unlike REPL plugins, the user needs to see the args
    syntax inline here because there's no separate ``/help <name>``
    drill-down for device commands.
    """
    from termapy.profile import profile_command_view

    target_cmds = profile_command_view(ctx.ns("active_profile"))
    names = list(target_cmds)
    if cmd_w is None:
        cmd_w = _compute_cmd_w(names, "")
    ctx.io.output_markup(f"[{_SEP}]-- Target Device --[/]")
    for cmd_name in sorted(names):
        tc = target_cmds[cmd_name]
        cmd_markup = _pad_markup(f"  [{_CMD}]{escape_markup(tc.name)}[/]", cmd_w + 2)
        args_markup = f" {synopsis_markup(tc.args)}" if tc.args else ""
        ctx.io.output_markup(f"{cmd_markup}{args_markup}  {escape_markup(tc.help)}")


def _handler_run(ctx: PluginContext, args: str) -> CmdResult:
    """``/help.run`` is ``/run.list``: one listing of the scripts, its names links that run them."""
    return ctx.internal.dispatch("run.list")


def _handler_plugin(ctx: PluginContext, args: str) -> CmdResult:
    """List loaded plugins grouped by source.

    Slim row layout that matches ``/help`` landscape (name + one-liner
    only) so users see one visual idiom across every listing context.
    """
    all_plugins = ctx.internal.plugins
    if not all_plugins:
        ctx.io.result("No plugins loaded.")
        return CmdResult.ok(value="")
    _SOURCE_ORDER = {"app": 0, "built-in": 1, "global": 2}
    _SOURCE_LABELS = {
        "app": "Application",
        "built-in": "Application Plugins",
        "global": "User Plugins",
    }
    groups: dict[str, list] = {}
    for cmd_name, plugin in all_plugins.items():
        if "." in cmd_name:
            continue
        if plugin.needs.block_until:
            continue
        groups.setdefault(plugin.source, []).append((cmd_name, plugin))
    script_only = [
        (cmd_name, plugin)
        for cmd_name, plugin in all_plugins.items()
        if "." not in cmd_name and plugin.needs.block_until
    ]
    all_names = [n for names in groups.values() for n, _ in names] + [n for n, _ in script_only]
    prefix = ctx.prefix
    cmd_w = _compute_cmd_w(all_names, prefix)
    sorted_sources = sorted(groups, key=lambda s: _SOURCE_ORDER.get(s, 3))
    first = True
    total = 0
    for source in sorted_sources:
        label = _SOURCE_LABELS.get(source, f"{source} Plugins")
        if not first:
            ctx.io.output_markup("")
        first = False
        ctx.io.output_markup(f"[{_SEP}]-- {escape_markup(label)} --[/]")
        for cmd_name, plugin in sorted(groups[source], key=lambda x: x[0]):
            ctx.io.output_markup_segments(_landscape_row(prefix, cmd_name, plugin, cmd_w))
            total += 1

    if script_only:
        ctx.io.output_markup("")
        ctx.io.output_markup(f"[{_SEP}]-- Script Commands (.run files only) --[/]")
        for cmd_name, plugin in sorted(script_only, key=lambda x: x[0]):
            ctx.io.output_markup_segments(_landscape_row(prefix, cmd_name, plugin, cmd_w))
            total += 1

    ctx.io.result(f"{total} commands.")
    return CmdResult.ok(value=total)


def _handler_dev(ctx: PluginContext, args: str) -> CmdResult:
    """Show a command handler's Python docstring (developer info)."""
    name = _command_name(ctx, args.strip() if isinstance(args, str) else "")
    if not name:
        raise UsageError()
    return _show_command_help(ctx, name, dev_mode=True)


def _cli_help_markup(text: str, parser: argparse.ArgumentParser) -> list[str]:
    """The parser's help as markup lines: its headings bold, each option and positional in the flag color.

    argparse lays the text out first, so the columns line up whatever the
    styling; the styling is the help pages' own (section headings, ``_OPT``
    for a flag), the same on every Python version and in every frontend,
    where argparse's own color is ANSI, at a terminal, from 3.14.  Every
    piece is escaped (registry ``markup-escape``).
    """
    headings = {"usage"} | {group.title for group in parser._action_groups if group.title}
    positionals = {
        str(action.metavar or action.dest)
        for action in parser._actions
        if not action.option_strings
    }
    lines = []
    for line in text.splitlines():
        head, colon, rest = line.partition(":")
        if colon and head in headings:
            lines.append(_section_markup(head + colon) + escape_markup(rest))
            continue
        match = _INVOCATION_RE.match(line)
        if match and (match[1].startswith("-") or match[1] in positionals):
            lines.append(f"  [{_OPT}]{escape_markup(match[1])}[/]{escape_markup(match[2])}")
        else:
            lines.append(escape_markup(line))
    return lines


def _handler_cli(ctx: PluginContext, args: str) -> CmdResult:
    """Show termapy's command-line flags: the help ``termapy --help`` prints, rendered by the parser.

    The parser renders its own help when asked, so the page is always the
    command line as it is and never a copy that can go stale, wrapped at
    the frontend's width (``ctx.io.width``; a pipe or MCP takes argparse's
    own) and styled as the help pages are (``_cli_help_markup``).  The
    result channel, so an MCP client at its quiet default gets the page
    too, as plain text.
    """
    import argparse

    from termapy.entry import build_parser

    parser = build_parser()
    width = ctx.io.width()
    parser.formatter_class = lambda prog: argparse.RawDescriptionHelpFormatter(prog, width=width)
    # argparse's own color (3.14+) is ANSI for a terminal; the styling here
    # is markup.  setattr, as the attribute is unknown before 3.14.
    setattr(parser, "color", False)
    for line in _cli_help_markup(parser.format_help().rstrip(), parser):
        ctx.io.result_markup(line)
    return CmdResult.ok(value=None)


def _group_members(ctx: PluginContext, group: str) -> list:
    """The visible top-level commands declaring ``group``, sorted by name."""
    return sorted(
        (
            (name, plugin)
            for name, plugin in ctx.internal.plugins.items()
            if "." not in name and plugin.group == group
        ),
        key=lambda pair: pair[0],
    )


def _handler_more(ctx: PluginContext, args: str) -> CmdResult:
    """Expand every group the landscape folds, on one page: everything but the terminal group.

    The in-app twin of the README's "More, when you need it": the landing
    page shows the terminal group and folds the rest, and this is the one
    command that opens the rest at once.  A table, like ``/help.group``.
    """
    present = sorted(
        {plugin.group for name, plugin in ctx.internal.plugins.items() if "." not in name}
    )
    folded = [group for group in present if group != GROUP_TERMINAL]
    if not folded:
        ctx.io.output("Every command is in the terminal group.")
        return CmdResult.ok(value=0)
    return _members_table(ctx, folded, "beyond the terminal")


def _handler_group(ctx: PluginContext, args: str) -> CmdResult:
    """List the groups when bare, or expand the groups ``args`` picks, as a table.

    Groups live in their own namespace, reached only here: a bare
    ``/help <name>`` keeps meaning a command or a help page, so a group
    can never shadow either, whatever a plugin calls it.  A name is one
    exact group; a pattern with a wildcard (``*``, ``dev*``) expands every
    group it matches (``matching``, registry ``name-one-matcher``).  Both
    answers are tables (registry ``list-one-format``), so ``--json`` and
    MCP get the records.
    """
    wanted = args.strip().lower()
    present = sorted(
        {plugin.group for name, plugin in ctx.internal.plugins.items() if "." not in name}
    )
    if not wanted:
        return _groups_table(ctx, present)
    picked = [group for group in present if matches(group, wanted)] if is_glob(wanted) else [wanted]
    if not picked or (not is_glob(wanted) and wanted not in present):
        return CmdResult.fail(msg=f"Unknown group: {wanted} (use {', '.join(present)})")
    return _members_table(ctx, picked, wanted)


def _groups_table(ctx: PluginContext, present: list[str]) -> CmdResult:
    """Bare ``/help.group``: one row per group, its commands, and why it cannot run now if so."""
    records = []
    for group in present:
        members = _group_members(ctx, group)
        records.append(
            {
                "group": group,
                "commands": [name for name, _ in members],
                "note": _group_note([plugin for _, plugin in members], ctx) or None,
            }
        )
    columns = (
        Column(
            "GROUP",
            lambda record: record["group"],
            run=lambda record: f"help.group {record['group']}",
        ),
        Column("COMMANDS", lambda record: str(len(record["commands"])), right=True),
        Column("NAMES", lambda record: _truncate(", ".join(record["commands"]), _FOLD_NAMES_W)),
        Column("NOTE", lambda record: record["note"] or ""),
    )
    return CmdResult.table("groups", "group", columns, records)


def _members_table(ctx: PluginContext, groups: list[str], wanted: str) -> CmdResult:
    """The commands of ``groups``, each with its level: one group, or every group a pattern picked."""
    prefix = ctx.prefix
    records = [
        {
            "group": group,
            "command": name,
            "maturity": getattr(plugin, "maturity", "stable"),
            "help": interpolate_help(plugin.help, prefix),
        }
        for group in groups
        for name, plugin in _group_members(ctx, group)
    ]
    columns = [
        Column(
            "COMMAND",
            lambda record: prefix + record["command"],
            run=lambda record: f"help {record['command']}",
        ),
        Column(
            "LEVEL",
            lambda record: record["maturity"],
            style=lambda record: MATURITY_COLORS[record["maturity"]],
        ),
        Column("DESCRIPTION", lambda record: record["help"]),
    ]
    if len(groups) > 1:
        columns.insert(0, Column("GROUP", lambda record: record["group"]))
        title = f"groups {wanted}"
    else:
        members = _group_members(ctx, groups[0])
        note = _group_note([plugin for _, plugin in members], ctx)
        title = f"{groups[0]} ({note})" if note else groups[0]
    return CmdResult.table(title, "command", columns, records)


def _handler_idioms(ctx: PluginContext, args: str) -> CmdResult:
    """``/help.idioms`` lists the words commands share, as a table, each row opening its page.

    One row per ``idioms.IDIOMS`` (registry ``idioms-one-table``), so ``--json``
    and MCP get the same records.
    """
    records = [
        {
            "name": idiom.name,
            "summary": interpolate_help(idiom.summary, ctx.prefix),
            "aliases": list(idiom.aliases),
            "tokens": list(idiom.tokens),
        }
        for idiom in IDIOMS
    ]
    columns = (
        Column(
            "NAME",
            lambda record: record["name"],
            run=lambda record: f"help {record['name']}",
        ),
        Column("MEANING", lambda record: record["summary"]),
    )
    return CmdResult.table("idioms", "idiom", columns, records)


def _handler_page(ctx: PluginContext, args: str) -> CmdResult:
    """``/help.page`` lists the help pages; ``/help.page <page> {section}`` prints one, or one section.

    The pages are the Markdown under ``help/`` (``help_pages``), what
    ``/help.open`` sends to a browser, so an agent over MCP or a terminal
    with no desktop reads them too.  Bare, like ``/help.group``, it lists
    them as a table.  A page prints as written; its value is that text and
    its data names the page's sections, so an agent can read the outline
    first and fetch one part.
    """
    name, _, word = args.strip().partition(" ")
    if not name:
        pages = [read_page(stem) for stem in page_names()]
        records = [{"page": page.name, "title": page.title} for page in pages if page is not None]
        columns = (
            Column(
                "PAGE",
                lambda record: record["page"],
                run=lambda record: f"help.page {record['page']}",
            ),
            Column("TITLE", lambda record: record["title"]),
        )
        return CmdResult.table("help pages", "page", columns, records)
    page = read_page(name)
    if page is None:
        hint = did_you_mean(closest(name, page_names()))
        return CmdResult.fail(msg=f"Help page not found: {name}{hint}")
    heading = None
    text = page.text
    word = word.strip()
    if word:
        found = page.section(word)
        if found is None:
            return CmdResult.fail(
                msg=f"Section not found in {page.name}: {word}"
                f" (use one of: {', '.join(page.sections)})"
            )
        heading, text = found
    for line in text.splitlines():
        ctx.io.result(line, "dim")
    return CmdResult.ok(
        value=text,
        data={
            "page": page.name,
            "title": page.title,
            "section": heading,
            "sections": page.sections,
        },
    )


# Built from the table, so /search finds an idiom by any word on its row.
_IDIOMS_LONG_HELP = (
    "The words that read the same on every command, so no command's own page\n"
    "explains them.  {prefix}help <name> opens a page.\n\n"
    + "\n".join(f"  {idiom.name} - {idiom.summary}" for idiom in IDIOMS)
    + "\n\nAny command takes: "
    + " ".join(ANY_COMMAND_FLAGS)
)


# ── COMMAND (must be at end of file) ──────────────────────────────────────────
COMMAND = Command(
    group="terminal",
    name="help",
    args="{term}",
    flags={
        "--mcp": "Show only commands visible to the MCP catalog.",
    },
    help="Show the command landscape, or one command's page.",
    intro=(
        "Find your way around termapy: every command by group, the connected device's"
        " commands, scripts, plugins, and the full help pages."
    ),
    long_help="""\
Ways to find things:

  {prefix}help              landscape of all commands (name + one-liner).
  {prefix}help <term>       exact match -> detail; otherwise a candidate list
                     by substring match on name + short help.
  {prefix}help <cmd> --verbose   the whole page: status, where it runs, related
                     commands. Hovering the name in the TUI shows the same.
  {prefix}help --mcp        landscape filtered to MCP-visible commands only
                     (same set the LLM sees via {prefix}mcp.catalog).
  {prefix}search <word>     deep search across names, args, flags, long help.
  {prefix}help.page <page>  a full help page as text ({prefix}help.open: in a
                     browser); bare lists the pages.

{prefix}help is forgiving: if you can't remember the full name, it lists
candidates, and a name typed with its prefix ({prefix}help {prefix}cfg)
reads as the name alone. Typing {prefix}help with zero matches points you at
{prefix}search.""",
    handler=_handler,
    shows=True,
    sub_commands={
        "target": Command(
            help="Print only imported target device commands.",
            handler=_handler_target,
            shows=True,
        ),
        "run": Command(
            help="List available .run scripts with descriptions.",
            handler=_handler_run,
            shows=True,
        ),
        "plugin": Command(
            help="List loaded plugins grouped by source.",
            handler=_handler_plugin,
            shows=True,
        ),
        "dev": Command(
            args="<cmd>",
            help="Print a command handler's Python docstring.",
            handler=_handler_dev,
            shows=True,
        ),
        "cli": Command(
            help="Show termapy's command-line flags: the help termapy --help prints, without a shell.",
            handler=_handler_cli,
            shows=True,
        ),
        "page": Command(
            args="{page} {section}",
            help="Print a help page, or one section of it, as text; bare lists the pages.",
            long_help="""\
The help pages, as {prefix}help.open shows them in a browser, printed here,
so an agent over MCP or a terminal with no desktop can read them.

  {prefix}help.page                      the pages, each a link
  {prefix}help.page scripting            one page, as written
  {prefix}help.page scripting assert     the first section whose heading
                                  holds the word, its subsections too
  {prefix}help.page scripting --json     the text as value; data names the
                                  page, its title and its sections

A page is long: read its sections from --json first, then fetch one.""",
            handler=_handler_page,
            shows=True,
        ),
        "idioms": Command(
            help="List the words commands share: --json, --quiet, toggle, cycle and more.",
            long_help=_IDIOMS_LONG_HELP,
            handler=_handler_idioms,
            shows=True,
        ),
        "more": Command(
            help="Expand every group the landscape folds: everything but the terminal commands.",
            handler=_handler_more,
            shows=True,
        ),
        "group": Command(
            args="{name|*}",
            help="Expand one group of commands, or every group a pattern matches; bare lists the groups.",
            long_help="""\
Each command declares what it is FOR, and the landscape is laid out from
those declarations: the terminal group in full, every other group folded
to one row you can click.

  {prefix}help.group            the groups, each with its commands
  {prefix}help.group devices    expand one
  {prefix}help.group *          expand every group
  {prefix}help.group dev*       expand every group the pattern matches

Each answer is a table, so --json and MCP get the records: the commands
with their group, level (stable, preview, prototype) and one-liner.

A group is reached only here, never as a bare {prefix}help <name>, so a
group can never shadow a command or a help page. Nothing is hidden by
folding: every command still runs, completes and answers {prefix}help.

A plugin joins a group by declaring it -- including the terminal group,
where it then sits among the built-ins. Nothing about where a command
came from decides where it appears.""",
            handler=_handler_group,
            shows=True,
        ),
    },
)
