"""Declarative command parameters -- parse/coerce/validate before the handler.

The rules are the ``param-*`` rows of ``docs/rules.md``; the plan it was built
from is ``docs/history/param-spec-implementation.md``.  ``ParamSpec`` sits on
``Command.params`` the way flags sit on ``Command.flags``; the dispatcher parses
params *after* flags (reusing ``scripting.parse_keywords`` for the established
``key=value`` grammar) and binds the coerced results to ``ctx._bound_params``,
which handlers read via ``ctx.arg()``.

This module is intentionally free of any ``Command``/``PluginContext`` import so
it stays a pure, unit-testable leaf: it turns a list of ``ParamSpec`` plus a raw
argument string into either a bound ``dict`` or a single error reason.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from termapy.matching import closest, did_you_mean
from termapy.scripting import (
    BOOL_TOKENS_HELP,
    DURATION_UNITS_HELP,
    parse_bool,
    parse_duration,
    parse_keywords,
)

# Resolves the inner text of one $(*NAME) reference ("NAME" or "NAME:fmt") to
# its value, or None when the name is undefined.  Injected by the dispatcher so
# this module keeps no dependency on the variable store.
Deref = Callable[[str], str | None]

# One whole argument that is a $(*NAME) / $(*NAME:fmt) dereference.  Matched
# against a single token AFTER every split, which is what makes its arity
# exactly 1: the resolved value cannot fork, whatever it contains.  Contrast
# $(NAME), which is spliced into the line BEFORE the split and so has arity
# 0..N depending on its value.
_DEREF_RE = re.compile(r"\$\(\*([A-Za-z_][A-Za-z0-9_.]*(?::[^)]*)?)\)")


@dataclass(frozen=True)
class EnumValue:
    """One accepted value of an ``enum`` parameter.

    Attributes:
        canonical: The single spelling handlers compare against (coercion
            always returns this, regardless of which alias the user typed).
        aliases: Extra spellings accepted on input (shown only in long help).
    """

    canonical: str
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class ParamSpec:
    """Declarative spec for one command parameter.

    Declared on ``Command.params``; the dispatcher parses/coerces/validates
    before the handler runs.  The ``param-*`` rows of ``docs/rules.md`` state
    the contract.

    Attributes:
        name: Keyword name, lowercase (``parse_keywords`` lowercases keys).
        type: One of ``TYPES`` (str/int/float/duration/enum/path/command).
        required: Fail dispatch if absent.
        default: Post-coercion value applied when an optional param is absent
            (e.g. ``0.25`` for a ``"250ms"`` duration -- NOT the raw string;
            it is bound directly, never re-coerced).
        help: One-line description; feeds ``/help`` and the MCP catalog.
        hint: Override the synopsis type-hint (e.g. ``"<name>"``, ``"<file>"``)
            when the generic per-type hint (``<value>`` for ``str``) is less
            descriptive than the parameter warrants.  Empty = use the default.
        positional: Bound from positional tokens in declared order (no
            ``name=``).  Positional values cannot contain spaces -- pass
            ``$(*NAME)`` to bind a value that does.
        rest: Consumes to end of line; at most one per command; must not also
            be positional.  Required for ``type="command"``.
        variadic: Repeatable positional: binds every remaining token as a
            ``list``, one ``coerce_value`` per element (so ``list[int]`` /
            ``list[enum]`` work).  Must be the last positional and the only
            tail consumer (``rest`` joins the tail into one string, variadic
            keeps the elements apart).  Absent binds ``[]``, so it never
            declares a default.
        values: ``EnumValue`` entries (``enum`` only).
        min: Inclusive lower bound (``int``/``float`` only).
        max: Inclusive upper bound (``int``/``float`` only).
    """

    name: str
    type: str = "str"
    required: bool = False
    default: Any = None
    help: str = ""
    hint: str = ""
    positional: bool = False
    rest: bool = False
    variadic: bool = False
    values: tuple[EnumValue, ...] = ()
    min: float | None = None
    max: float | None = None


# -- Coercion -------------------------------------------------------------------

CoerceResult = tuple[bool, Any]


def _fmt_num(x: float) -> str:
    """Render a bound so ``1.0`` prints as ``1`` but ``1.5`` stays ``1.5``."""
    return str(int(x)) if float(x).is_integer() else str(x)


def _range_check(spec: ParamSpec, value: float) -> CoerceResult:
    lo, hi = spec.min, spec.max
    if lo is not None and hi is not None and not (lo <= value <= hi):
        return False, (
            f"{spec.name} must be between {_fmt_num(lo)} and {_fmt_num(hi)} (got {_fmt_num(value)})"
        )
    if lo is not None and value < lo:
        return False, f"{spec.name} must be >= {_fmt_num(lo)} (got {_fmt_num(value)})"
    if hi is not None and value > hi:
        return False, f"{spec.name} must be <= {_fmt_num(hi)} (got {_fmt_num(value)})"
    return True, value


# str / path / command are identity (no resolution, no case-fold -- resolution
# stays in handlers where cap-dir vs scripts-dir differ).
TYPES = frozenset({"str", "int", "float", "duration", "enum", "bool", "path", "command"})
_IDENTITY = frozenset({"str", "path", "command"})
_NUMERIC = {"int": (int, "an integer"), "float": (float, "a number")}


def coerce_value(spec: ParamSpec, text: str) -> CoerceResult:
    """Coerce a raw token per the spec's type -- ``(ok, value|reason)``.

    Reason phrasing is the fixed vocabulary from param-fail-message; do not
    improvise variants.
    """
    kind = spec.type
    if kind in _IDENTITY:
        return True, text
    if kind in _NUMERIC:
        convert, noun = _NUMERIC[kind]
        try:
            value = convert(text)
        except ValueError:
            return False, f"invalid {spec.name}: {text!r} (expected {noun})"
        return _range_check(spec, value)
    if kind == "bool":
        try:
            return True, parse_bool(text, what=spec.name)
        except ValueError:
            return False, (
                f"invalid {spec.name}: {text!r} (expected a boolean: {BOOL_TOKENS_HELP})"
            )
    if kind == "duration":
        try:
            return True, parse_duration(text)  # bare 0 accepted; a unit is required otherwise
        except ValueError:
            return False, (
                f"invalid {spec.name}: {text!r} (use a unit: {DURATION_UNITS_HELP}; e.g. 500ms, 1.5s)"
            )
    low = text.lower()  # enum
    for enum_value in spec.values:
        aliases = {alias.lower() for alias in enum_value.aliases}
        if low == enum_value.canonical.lower() or low in aliases:
            return True, enum_value.canonical
    allowed = ", ".join(enum_value.canonical for enum_value in spec.values)
    return False, f"invalid {spec.name}: {text!r} (expected one of: {allowed})"


def resolve_deref(text: str, deref: Deref | None) -> CoerceResult:
    """Resolve a whole-token ``$(*NAME)`` dereference -- ``(ok, value|reason)``.

    Runs on one already-split token, before coercion, so the resolved value
    becomes exactly ONE argument whatever it contains (spaces, newlines, the
    empty string).  The value is data: it is never re-split, re-scanned, or
    matched again.

    A token that merely *contains* a reference (``x$(*a)y``) is a mistake, not
    a literal, so it fails loudly rather than reaching a device or a filename.
    A token containing ``$(*`` that is not a well-formed reference (a regex
    like ``\\$\\(\\*``) passes through untouched.

    Reason phrasing is the fixed vocabulary from param-fail-message; do not
    improvise variants.

    Args:
        text: One already-split argument token.
        deref: Resolver, or None to disable dereference entirely.

    Returns:
        ``(True, resolved_or_original)`` or ``(False, reason)``.
    """
    if deref is None or "$(*" not in text:
        return True, text
    match = _DEREF_RE.fullmatch(text)
    if match is None:
        # A reference ends at a ")", so none starts after the last one: search
        # only up to it.  A "$(*" with no ")" after it then costs one pass, not
        # one per "$(*" (registry typed-line-parse-linear).
        if _DEREF_RE.search(text[: text.rfind(")") + 1]):
            return False, (f"invalid reference: {text!r} ($(*NAME) must be the whole argument)")
        return True, text
    value = deref(match.group(1))
    if value is None:
        return False, f"unknown variable: {match.group(1)!r}"
    return True, value


# -- Declaration validation (fires at load, via Command.__post_init__) ----------


def validate_param_specs(params: list[ParamSpec], command_name: str) -> None:
    """Validate a param declaration; raise ``ValueError`` on any problem.

    Called once at command construction so a broken plugin fails at load,
    loudly, rather than at first dispatch.  Command-level cross-checks that
    need other ``Command`` fields (``args`` vs ``params``, ``raw_args`` vs
    ``params``) live in ``Command.__post_init__``, not here.
    """
    if not params:
        return
    label = f"/{command_name}" if command_name else "<command>"
    seen: set[str] = set()
    rest_count = 0
    for spec in params:
        if spec.type not in TYPES:
            raise ValueError(
                f"{label}: parameter {spec.name!r} has unknown type {spec.type!r} "
                f"(expected one of: {', '.join(sorted(TYPES))})"
            )
        if spec.name != spec.name.lower():
            raise ValueError(f"{label}: parameter name {spec.name!r} must be lowercase")
        if spec.name in seen:
            raise ValueError(f"{label}: duplicate parameter {spec.name!r}")
        seen.add(spec.name)
        if spec.rest:
            rest_count += 1
        if spec.type == "command" and not spec.rest:
            raise ValueError(
                f"{label}: command-type parameter {spec.name!r} must set rest=True "
                f"(a command consumes to end of line)"
            )
        if spec.type == "enum" and not spec.values:
            raise ValueError(f"{label}: enum parameter {spec.name!r} has no values")
        if spec.required and spec.default is not None:
            raise ValueError(f"{label}: required parameter {spec.name!r} must not have a default")
        if spec.type == "bool" and not spec.required and spec.default is None:
            # bool-one-vocabulary: absence has a declared meaning, so an
            # optional boolean says what leaving it out means.
            raise ValueError(
                f"{label}: optional bool parameter {spec.name!r} must declare a default"
            )
        if spec.variadic and not spec.positional:
            raise ValueError(
                f"{label}: variadic parameter {spec.name!r} must be positional "
                f"(a keyword binds one value, last-wins)"
            )
        if spec.variadic and spec.rest:
            raise ValueError(f"{label}: parameter {spec.name!r} cannot set both rest and variadic")
        if spec.variadic and spec.default is not None:
            raise ValueError(
                f"{label}: variadic parameter {spec.name!r} must not have a default "
                f"(an absent variadic binds an empty list)"
            )
    if rest_count > 1:
        raise ValueError(f"{label}: at most one rest=True parameter (got {rest_count})")
    # A tail positional consumes everything left: rest joins it into one string,
    # variadic keeps the tokens apart.  Either way there can be only one, and it
    # must come last or the fixed positionals after it could never bind.
    positionals = [p for p in params if p.positional]
    tails = [p for p in positionals if p.rest or p.variadic]
    if len(tails) > 1:
        raise ValueError(
            f"{label}: at most one tail positional (rest or variadic), got {len(tails)}"
        )
    for spec in positionals[:-1]:
        if spec.rest or spec.variadic:
            raise ValueError(
                f"{label}: tail parameter {spec.name!r} (rest or variadic) must be "
                f"the last positional"
            )


# -- Parse (runs per dispatch, only when params is non-empty) --------------------


# ``word=value``: a token shaped like a keyword.
_KEYWORD_TOKEN = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(\S*)")


# cspell:ignore categroy -- the typo the docstring below shows on purpose
def _misspelled_keyword(text: str, keywords: set[str]) -> str | None:
    """The error for a ``word=value`` token whose word is a typo of a declared keyword, or None.

    Without this, ``categroy=mcu`` is not a keyword, so it silently joins
    the positional text -- the file path, say -- and the error names
    something else.  Only a word near a declared keyword counts (registry
    ``did-you-mean-one``), and only one of three letters or more, so a
    value that holds an ``=`` (``AT+BAUD=9600``, a path) still reads as the
    value it is.  The suggestion is the whole token, so a click fixes it.
    """
    for token in text.split():
        match = _KEYWORD_TOKEN.fullmatch(token)
        if match is None or len(match.group(1)) < 3:
            continue
        word, value = match.groups()
        near = closest(word.lower(), keywords, limit=1)
        if near:
            return f"unknown keyword {token!r}{did_you_mean([f'{near[0]}={value}'])}"
    return None


def parse_params(
    params: Sequence[ParamSpec], args: str, deref: Deref | None = None
) -> tuple[dict[str, Any], str | None]:
    """Parse ``args`` against ``params``.  Returns ``(bound, error)``.

    On success ``error`` is None and ``bound`` maps every declared param name
    to its coerced value (defaults filled in).  On the first failure ``bound``
    is empty and ``error`` is a single reason string (see param-fail-message);
    the caller prefixes ``Error: /cmd:`` and appends the synthesized ``Usage:``.

    Args:
        params: The command's declared parameters.
        args: The raw argument string (flags already stripped).
        deref: Resolver for ``$(*NAME)`` references, applied per token in
            every token-scoped slot (fixed positionals, variadic elements,
            non-rest keywords) before coercion.  ``rest`` values are excluded:
            a rest value is a whole line, not an argument, so it has no arity
            to guarantee -- use ``$(NAME)`` there.  None disables dereference
            entirely (the default, and what ``raw_args`` commands get).
    """
    positional_specs = [p for p in params if p.positional]
    keyword_specs = [p for p in params if not p.positional]
    kw_rest = next((p for p in keyword_specs if p.rest), None)
    tail = positional_specs[-1] if positional_specs else None
    pos_rest = tail if tail is not None and tail.rest else None
    pos_var = tail if tail is not None and tail.variadic else None

    keywords = {p.name for p in keyword_specs}
    rest_keyword = kw_rest.name if kw_rest else ""
    sections = parse_keywords(args, keywords, rest_keyword=rest_keyword)
    misspelled = _misspelled_keyword(sections.get("_positional", ""), keywords)
    if misspelled:
        return {}, misspelled

    bound: dict[str, Any] = {}

    # Positional params.  A trailing positional-rest consumes the whole
    # remainder as one value (so a path/command/regex may contain spaces);
    # a trailing variadic keeps the remainder's tokens apart as a list;
    # fixed positionals before either take one whitespace token each.
    positional_tokens = sections.get("_positional", "").split()
    n_fixed = len(positional_specs) - 1 if (pos_rest or pos_var) else len(positional_specs)
    for i in range(min(n_fixed, len(positional_tokens))):
        ok, text = resolve_deref(positional_tokens[i], deref)
        if not ok:
            return {}, text
        ok, value = coerce_value(positional_specs[i], text)
        if not ok:
            return {}, value
        bound[positional_specs[i].name] = value
    if pos_rest:
        remainder = " ".join(positional_tokens[n_fixed:])
        if remainder:
            ok, value = coerce_value(pos_rest, remainder)
            if not ok:
                return {}, value
            bound[pos_rest.name] = value
    elif pos_var:
        values: list[Any] = []
        for token in positional_tokens[n_fixed:]:
            ok, text = resolve_deref(token, deref)
            if not ok:
                return {}, text
            ok, value = coerce_value(pos_var, text)
            if not ok:
                return {}, value
            values.append(value)
        bound[pos_var.name] = values
    elif len(positional_tokens) > len(positional_specs):
        extra = positional_tokens[len(positional_specs)]
        return {}, f"unexpected argument: {extra!r}"

    # Keyword params (the rest param is one of these).
    for spec in keyword_specs:
        if spec.name in sections:
            text = sections[spec.name]
            if not spec.rest:
                ok, text = resolve_deref(text, deref)
                if not ok:
                    return {}, text
            ok, value = coerce_value(spec, text)
            if not ok:
                return {}, value
            bound[spec.name] = value

    # Required-present check, then defaults for the absent optionals.  A
    # variadic always binds, so "present" for it means "non-empty".
    for spec in params:
        if not spec.required:
            continue
        if spec.name not in bound or (spec.variadic and not bound[spec.name]):
            return {}, f"missing required parameter {spec.name!r}"
    for spec in params:
        bound.setdefault(spec.name, [] if spec.variadic else spec.default)

    return bound, None


# -- Help / synopsis synthesis --------------------------------------------------


def _type_hint(spec: ParamSpec) -> str:
    if spec.hint:
        return spec.hint
    if spec.type == "enum":
        return "|".join(enum_value.canonical for enum_value in spec.values)
    return {
        "duration": "<dur>",
        "int": "<N>",
        "float": "<N>",
        "bool": "on|off",
        "path": "<path>",
        "command": "<command>",
        "str": "<value>",
    }[spec.type]


def _token(spec: ParamSpec) -> str:
    """The ``<name>`` / ``name=<hint>`` core, without optional braces."""
    if not spec.positional:
        return f"{spec.name}={_type_hint(spec)}"
    return f"<{spec.name}>..." if spec.variadic else f"<{spec.name}>"


def _rest_last(params: Sequence[ParamSpec]) -> list[ParamSpec]:
    """Declared order, with the rest param (if any) moved to the end."""
    return [param for param in params if not param.rest] + [param for param in params if param.rest]


def synthesize_synopsis(params: Sequence[ParamSpec]) -> str:
    """Build the ``args``-style synopsis line from ``params`` (rest param last).

    A required positional is ``<name>`` and an optional one ``{name}``, as
    hand-written synopses spell them; a variadic adds ``...`` after either.
    A keyword is ``name=<hint>``, braced when optional.
    """
    parts = []
    for param in _rest_last(params):
        if param.required:
            parts.append(_token(param))
        elif param.positional:
            parts.append(f"{{{param.name}}}..." if param.variadic else f"{{{param.name}}}")
        else:
            parts.append(f"{{{_token(param)}}}")
    return " ".join(parts)


def _format_default(spec: ParamSpec) -> str:
    if spec.default is None:
        return ""
    if spec.type == "bool":
        return "on" if spec.default else "off"
    return f"{_fmt_num(spec.default)}s" if spec.type == "duration" else str(spec.default)


def render_parameters_block(params: Sequence[ParamSpec]) -> list[str]:
    """Render the ``PARAMETERS`` help lines: ``name=<hint>  help (default: X)``.

    Rest param last; the name column is padded to align the help text.
    """
    ordered = _rest_last(params)
    tokens = [_token(p) for p in ordered]
    width = max((len(t) for t in tokens), default=0)
    lines: list[str] = []
    for spec, token in zip(ordered, tokens):
        notes: list[str] = []
        if spec.required:
            notes.append("required")
        if spec.variadic:
            notes.append("repeatable")
        if spec.rest:
            notes.append("must be last")
        if not spec.required and spec.default is not None:
            notes.append(f"default: {_format_default(spec)}")
        suffix = f" ({', '.join(notes)})" if notes else ""
        help_text = f"{spec.help}{suffix}".strip()
        lines.append(f"  {token.ljust(width)}  {help_text}".rstrip())
    return lines
