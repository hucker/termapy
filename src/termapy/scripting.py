"""Template expansion, script parsing, and shared utilities for termapy.

Pure functions and dataclasses with no Textual or serial dependencies.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import TypeVar, overload

# Shared ANSI escape regex - matches all CSI sequences (color, cursor, clear, etc.).
# Use strip_ansi() to remove them from text.
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")


def find_matches(
    text: str,
    pattern: str,
    *,
    is_noise: Callable[[str], bool] | None = None,
) -> tuple[list[tuple[int, str]], str | None]:
    """Find regex matches in scrollback text.

    Case-insensitive.  Returns ``(matches, error_message)`` where
    matches is ``[(line_no_1_based, ANSI_stripped_line), ...]`` and
    error_message is ``None`` on success or a user-facing string on
    pattern compile failure / empty input.

    Shared by ``/grep`` (prints the list) and ``/find`` (navigates
    interactively) so both have identical match semantics.

    Args:
        text: Full scrollback text (from ``ctx.ui.get_screen_text()``).
        pattern: Regex pattern.  Empty -> error.
        is_noise: Optional per-line predicate to skip lines (used to
            exclude the command's own output from recursive matches).
    """
    if not pattern:
        return [], "Pattern required"
    try:
        rx = re.compile(pattern, re.IGNORECASE)
    except re.error as e:
        return [], f"Invalid pattern: {e}"
    if not text:
        return [], "No scrollback (CLI mode?)"

    noise = is_noise or (lambda _line: False)
    matches: list[tuple[int, str]] = []
    for i, line in enumerate(text.splitlines()):
        if noise(line):
            continue
        if rx.search(line):
            clean = ANSI_RE.sub("", line)
            matches.append((i + 1, clean))
    return matches, None


def strip_ansi(text: str) -> str:
    """Remove ANSI escape codes from text."""
    return ANSI_RE.sub("", text)


def strip_leading_echo(text: str, command: str) -> str:
    """Drop a leading line that is the device echoing the command back.

    Half-duplex devices parrot the command before answering, so the reply
    reads as ``<command>\\n<answer>``.  When enabled (cfg
    ``strip_device_echo``), remove that first line if it exactly matches the
    sent command (whitespace-insensitive), leaving just the device's answer.
    A no-op when the first line does not match, so a device that does not
    echo is unaffected.
    """
    lines = text.splitlines()
    if lines and lines[0].strip() == command.strip():
        return "\n".join(lines[1:]).strip()
    return text


# -- Boolean parsing ---------------------------------------------------------

# The one vocabulary for a boolean a user types, in any frontend or file
# (registry ``bool-one-vocabulary``).  Wide on purpose, so a user types the
# form that feels natural.  The two tuples are paired in order so the hint
# reads on/off, true/false, ...; every message that names the accepted
# tokens is built from ``BOOL_TOKENS_HELP``, nothing types the list by hand.
_BOOL_TRUE: tuple[str, ...] = ("on", "true", "yes", "1", "y", "t")
_BOOL_FALSE: tuple[str, ...] = ("off", "false", "no", "0", "n", "f")
BOOL_TOKENS_HELP: str = "/".join(
    token for pair in zip(_BOOL_TRUE, _BOOL_FALSE, strict=True) for token in pair
)


class _NoDefault:
    """The type of ``_NO_DEFAULT``: the caller declared no meaning for absence."""


_NO_DEFAULT = _NoDefault()


@overload
def parse_bool(text: str | None, *, what: str = ...) -> bool: ...


@overload
def parse_bool(text: str | None, *, default: bool, what: str = ...) -> bool: ...


@overload
def parse_bool(text: str | None, *, default: None, what: str = ...) -> bool | None: ...


def parse_bool(
    text: str | None,
    *,
    default: bool | None | _NoDefault = _NO_DEFAULT,
    what: str = "boolean",
) -> bool | None:
    """Read a boolean from user text: the one reader for the one vocabulary.

    Case-insensitive, whitespace stripped.  ``None`` or blank text is
    *absence*: it yields ``default`` when the caller declared one and
    raises when it did not, so every reader states what a missing value
    means.  A present token outside the vocabulary always raises; it
    never silently means False or the default.  ``what`` names the thing
    in the message (``Invalid echo: maybe (use on/off/...)``).

    Args:
        text: The user's text, or ``None`` when the source had nothing.
        default: What absence means.  Omit it to make absence an error.
        what: The noun for the error message.

    Returns:
        The boolean, or ``default`` on absence.

    Raises:
        ValueError: A token outside the vocabulary, or absence with no
            declared default.
    """
    token = (text or "").strip().lower()
    if not token:
        if isinstance(default, _NoDefault):
            raise ValueError(f"Missing {what} (use {BOOL_TOKENS_HELP})")
        return default
    if token in _BOOL_TRUE:
        return True
    if token in _BOOL_FALSE:
        return False
    raise ValueError(f"Invalid {what}: {(text or '').strip()} (use {BOOL_TOKENS_HELP})")


# Distinct sentinels for the setting-command grammar so a caller can never
# confuse "no arg -> query" with "unrecognized arg -> error" -- the conflation
# that let ``/term.color 2`` silently toggle.  A setting command NEVER mutates
# on a bare invocation; see the rule in CLAUDE.md / writing-plugins.md.
SETTING_QUERY = "query"  # empty args: show the current value, no change
SETTING_TOGGLE = "toggle"  # the literal ``toggle`` verb: flip a boolean
SETTING_CYCLE = "cycle"  # the literal ``cycle`` verb: advance an enum, wrapping
SETTING_TOKENS_HELP: str = f"{BOOL_TOKENS_HELP} or toggle"


def parse_bool_setting(args: str, *, what: str = "value") -> str | bool:
    """Classify a boolean setting-command argument.

    Args:
        args: The command's argument text.
        what: What the argument is, for the refusal (``DTR value``), as
            ``parse_bool`` takes it.

    Returns:
        ``SETTING_QUERY``  -- empty args: caller shows state, mutates nothing.
        ``SETTING_TOGGLE`` -- the literal ``toggle`` verb: caller flips.
        ``True`` / ``False`` -- a vocabulary token (see ``parse_bool``).

    Raises:
        ValueError: anything else, as ``Invalid value: X (use ... or
            toggle)``; the caller returns it as the command's failure,
            never a flip.

    Usage::

        try:
            action = parse_bool_setting(args)
        except ValueError as e:
            return CmdResult.fail(msg=str(e))
        if action is SETTING_QUERY:   pass
        elif action is SETTING_TOGGLE: flag = not flag
        else:                          flag = action
    """
    arg = args.strip().lower()
    if not arg:
        return SETTING_QUERY
    if arg == SETTING_TOGGLE:
        return SETTING_TOGGLE
    try:
        return parse_bool(arg)
    except ValueError:
        raise ValueError(f"Invalid {what}: {args.strip()} (use {SETTING_TOKENS_HELP})") from None


def value_text(value: object) -> str:
    """A command's value as a person reads it: the one speller at the REPL's boundary.

    A ``CmdResult.value`` carries its natural type (registry
    ``value-typed``): a count is an int, a switch a bool, and a JSON
    envelope passes it through as it is.  Where the REPL turns it into
    text, a captured variable (``$(X) <- cmd``), a ``/cap.poll`` cell or
    ``/help``'s CURRENT STATE line, it is spelled here: a bool as ``on`` /
    ``off``, the boolean vocabulary's answer, a number as its digits, None
    as nothing.

    Args:
        value: The value as the command returned it.

    Returns:
        The text.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "on" if value else "off"
    return str(value)


_CycleT = TypeVar("_CycleT")


def next_in_cycle(current: object, values: Sequence[_CycleT]) -> _CycleT:
    """Return the value after ``current`` in ``values``, wrapping at the end.

    The enum analogue of a boolean flip -- used by the ``cycle`` verb on
    multi-value settings (output level, line ending).  If ``current`` isn't
    in ``values``, returns the first value (a safe reset).
    """
    for i, v in enumerate(values):
        if v == current:
            return values[(i + 1) % len(values)]
    return values[0]  # current not found -> safe reset to the first value


def coerce_to_type(value_str: str, existing: object) -> object:
    """Coerce a string to match the type of an existing value.

    Used when a user supplies a config value as text and the target's
    current value tells us the expected type (bool/int/float/str).  A list
    or an object is read as JSON, whatever shape the JSON has: the caller's
    check judges the shape.

    Args:
        value_str: Raw string from user input.
        existing: Current value whose type determines the conversion.

    Returns:
        ``value_str`` converted to the type of ``existing``.

    Raises:
        json.JSONDecodeError: ``existing`` is a list or an object and
            ``value_str`` is not JSON (a ``ValueError``).
        ValueError: If conversion fails (e.g. a non-boolean string for a
            bool field, or a non-numeric string for an int/float field).
    """
    if isinstance(existing, bool):
        return parse_bool(value_str, what="value")
    if isinstance(existing, int):
        return int(value_str)
    if isinstance(existing, float):
        return float(value_str)
    if isinstance(existing, (list, dict)):
        return json.loads(value_str)
    return value_str


def expand_template(
    text: str,
    counters: dict[int, int],
    start_time: str = "",
    *,
    elapsed_s: float | None = None,
) -> tuple[str, dict[int, int]]:
    """Expand the per-run placeholders {seqN}, {seqN+}, {starttime}, {elapsed}.

    Counters start at 0. seq1 is the top (most significant) level, seq2 the
    next, and so on. {seqN+} pre-increments counter N and substitutes the new
    value, resetting every deeper (higher-numbered) level > N to 0 -- so
    bumping an outer level restarts the inner ones. {seqN} without + substitutes
    the current value.

    {starttime} is the frozen per-run start stamp; {elapsed} is the time
    since start, rendered via ``format_duration``.  Ambient wall-clock
    stamps are NOT handled here -- they live in the $() variable system
    ($(TIME), $(DATETIME:%Y%m%d_%H%M%S)), which runs before this expander.

    Args:
        text: Template string containing placeholders.
        counters: Current sequence counter values keyed by level.
        start_time: Timestamp string set once at script start.
        elapsed_s: Seconds since start for {elapsed}; 0 when not in a run.

    Returns:
        Tuple of (expanded_text, updated_counters). Input dict is not mutated.
    """
    new_counters = dict(counters)

    def replace_seq(m: re.Match) -> str:
        level = int(m.group(1))
        if m.group(2) == "+":
            new_counters[level] = new_counters.get(level, 0) + 1
            # seq1 is the top level: bumping level N restarts every deeper
            # (higher-numbered) counter.
            for k in list(new_counters):
                if k > level:
                    new_counters[k] = 0
        return str(new_counters.get(level, 0))

    result = re.sub(r"\{seq(\d+)(\+)?\}", replace_seq, text)
    result = result.replace("{starttime}", start_time)
    if "{elapsed}" in result:
        result = result.replace("{elapsed}", format_duration(elapsed_s or 0.0))
    return result, new_counters


_DURATION_UNITS = {"us": 1e-6, "ms": 1e-3, "s": 1.0}


def parse_duration(text: str, *, default_unit: str | None = None) -> float:
    """Parse a duration string to seconds.

    This is the single duration parser for the whole app.  A bare ``0`` is
    zero regardless of unit.  Any other unitless value is rejected in the
    user-facing grammar (``default_unit=None``); protocol and config callers
    pass ``default_unit="ms"`` so a bare number -- as it arrives from ``.pro``
    directives and JSON profile fields -- is read as milliseconds.
    ``parse_duration_ms`` wraps this for callers that want whole milliseconds.

    Args:
        text: Duration like '500us', '25ms', '1.5s', or (with ``default_unit``
            set) a bare number.
        default_unit: 'us'/'ms'/'s' to apply to a unitless number, or None to
            require an explicit unit.

    Returns:
        Duration in seconds as a float.

    Raises:
        ValueError: If the input doesn't match a valid duration format.
    """
    text = text.strip().lower()
    m = re.match(r"^(\d+(?:\.\d+)?)\s*(us|ms|s)?$", text)
    if not m:
        raise ValueError(f"Invalid duration: {text!r}. Use e.g. 500us, 25ms, 1.5s")
    value = float(m.group(1))
    unit = m.group(2)
    if unit is None:
        if value == 0.0:
            return 0.0
        if default_unit is None:
            raise ValueError(f"Invalid duration: {text!r}. Use e.g. 500us, 25ms, 1.5s")
        unit = default_unit
    return value * _DURATION_UNITS[unit]


def parse_duration_ms(text: str) -> int:
    """Parse a duration to whole milliseconds (protocol/config grammar).

    A bare number is read as milliseconds -- matching the values that come
    from ``.pro`` directives and JSON profile fields.  Rounds to the nearest
    millisecond.
    """
    return round(parse_duration(text, default_unit="ms") * 1000)


# ── Human-readable sizes, ages, and durations ────────────────────────────────
#
# Three display formatters, one owner each.  ``frist`` is the engine for the
# two time-based ones: its ``Age.PLURAL_UNITS`` (a unit is used only once two
# of it have elapsed, the ``docker ps`` rule, so "36h ago" is never hidden
# behind "1d ago") and ``Age.DURATION_UNITS`` (clock boundaries, so 46 s is
# "46s", never "0.77m") pick the unit, ``Age`` does the math, and its compact
# style spells the unit ("m", "h", "d"), so no ``/60`` / ``*1000`` conversion
# and no unit label lives in termapy.  Sizes are not a datetime concern, so
# ``format_size`` stays a plain function.
#
# Ages and durations deliberately share the unit VOCABULARY (frist's compact
# labels) but not the rounding: an age is coarse by nature ("10m ago"), a
# duration is a measurement ("1.5s") that gets compared across runs.

# frist is imported where it is used: this module loads on every termapy
# path (env_flags reads booleans through it, so even ``--ports`` does), and
# frist costs ~25 ms to import for the two formatters below.

# Under this many seconds an age reads "just now" -- a presentation choice
# (a file saved 30 s ago has no useful age), so it lives here, not in frist.
_AGE_JUST_NOW_S = 45


def format_size(byte_count: int, *, column: bool = False) -> str:
    """Render a byte count for humans: ``'512 B'``, ``'1.2 KB'``, ``'45.8 MB'``.

    Binary (1024) steps, one decimal above bytes.  The single display
    formatter for file sizes and capture progress; raw data fields
    (``CmdResult.data`` ``bytes`` records) stay numeric.

    Args:
        byte_count: The size in bytes.
        column: Pad the unit to two characters (``'512  B'``), so a
            right-aligned column of sizes lines up on its units.  Prose
            (capture progress) keeps the single space.
    """
    if byte_count < 1024:
        return f"{byte_count}  B" if column else f"{byte_count} B"
    value = float(byte_count)
    for unit in ("KB", "MB", "GB", "TB"):
        value /= 1024
        if value < 1024:
            return f"{value:.1f} {unit}"
    return f"{value / 1024:.1f} PB"


def format_age(timestamp: float, *, now: float | None = None) -> str:
    """Render how long ago ``timestamp`` was: ``'just now'``, ``'10m ago'``.

    frist's compact style -- one unit, whole numbers, no space -- and a unit
    only once two of it have elapsed: ``just now`` (under 45 s), ``90s ago``,
    ``10m ago``, ``36h ago``, ``3d ago``, ``5w ago``, ``13mo ago``, ``2y ago``.
    No age reads "1" of anything, so none hides most of the next unit.  The
    single display formatter for file modification times ("which script did
    I edit last?"); raw data fields (``mtime`` / ``age_s`` records) stay
    numeric.

    Args:
        timestamp: POSIX timestamp (e.g. ``path.stat().st_mtime``).
        now: Reference POSIX timestamp; defaults to the current time.
            Exists so tests can pin the output.
    """
    from frist import Age

    text = Age(timestamp, now).format(style="compact", now=_AGE_JUST_NOW_S, now_text="just now")
    return text if text == "just now" else f"{text} ago"


def _three_sig(value: float) -> str:
    """Three significant figures without exponent notation.

    ``{:.3g}`` is right for ``1.5`` / ``2.64`` / ``44`` but writes ``1e+03``
    for a value that rounds up to its tier boundary; fall back to a whole
    number there.
    """
    text = f"{value:.3g}"
    return f"{value:.0f}" if "e" in text else text


def format_duration(seconds: float) -> str:
    """Render a duration for humans: ``'480us'``, ``'25ms'``, ``'1.5s'``, ``'2h'``.

    One unit in frist's compact spelling, three significant figures,
    clock-boundary tiers (us < 1000, ms < 1000, s < 60, m < 60, h < 24, then
    d), and under a microsecond frist's floor, ``'<1us'``.  This is the
    single display formatter for elapsed times, delays, and timeouts; raw
    data fields (``CmdResult.elapsed_s``, the ``.prof`` CSV, a results dict's
    ``elapsed_ms``) stay numeric.

    Args:
        seconds: A duration in seconds.

    Returns:
        A compact human-readable string with a unit suffix.
    """
    from frist import Age

    text = Age.from_seconds(seconds).format(
        units=Age.DURATION_UNITS, style="compact", fmt="{value}|{unit}"
    )
    value_text, found, unit = text.partition("|")
    if not found:
        return text  # frist's floor text carries no value to round
    return f"{_three_sig(float(value_text))}{unit}"


def format_timestamp(dt: datetime | None = None) -> str:
    """Render a wall-clock timestamp as ``HH:MM:SS.mmm`` (millisecond precision).

    The single wall-clock formatter: used by the ``show_timestamps`` line
    prefix.  Defaults to the current local time when ``dt`` is omitted.

    Args:
        dt: The moment to render, or None for ``datetime.now()``.

    Returns:
        ``HH:MM:SS.mmm`` (microseconds truncated to milliseconds).
    """
    if dt is None:
        dt = datetime.now()
    return dt.strftime("%H:%M:%S.%f")[:-3]


def filename_timestamp() -> str:
    """Return a filename-safe timestamp: ``YYYYmmdd_HHMMSS`` (colon-free).

    One owner for the stamp embedded in screenshot / capture / recording
    filenames, so the format literal lives in exactly one place instead
    of being re-typed at every save site.
    """
    return datetime.now().strftime("%Y%m%d_%H%M%S")


# ── Line selection (shared count scheme) ──────────────────────────────────────


def split_cmd_lines(text: str) -> list[str]:
    """Split a multi-command cfg value into stripped, non-blank commands.

    The cfg-file convention: a literal backslash-n (``\\n`` as typed in
    JSON) separates commands, and so does a real newline.

    Args:
        text: The raw cfg value, e.g. ``"ATZ\\\\nAT+INFO"``.

    Returns:
        One entry per command, in order; empty for a blank value.
    """
    return [line.strip() for line in text.replace("\\n", "\n").split("\n") if line.strip()]


def transcript_commands(lines: list[str], prompt: str) -> list[str] | None:
    """The commands in a pasted transcript, or None when the paste is not one.

    A transcript is copied output: each command it ran follows the echo's
    prompt (``esp32s3> ``), and everything else is what came back.  A paste
    with at least one line starting with the prompt is a transcript; its
    commands are those lines with the prompt taken off, each kept as it was
    typed after it.  A paste with no such line, or no prompt to look for,
    is a paste of commands.

    Args:
        lines: The pasted lines.
        prompt: The plain text the echo puts before a command.

    Returns:
        The commands in order, or None for a paste that is not a transcript.
    """
    if not prompt.strip():
        return None
    commands = [line[len(prompt) :] for line in lines if line.startswith(prompt)]
    return commands or None


# A line-count token: an optional sign followed by digits.  Shared by every
# command that takes a "how many lines" argument so the parse stays uniform.
_COUNT_RE = re.compile(r"[+-]?\d+")


def select_lines(lines: list[str], n: int | None) -> list[str]:
    """Return the last n (n>0) or first n (n<0) lines; n is None -> all.

    The shared counting scheme behind ``/ss.txt``, ``/log.dump`` and
    ``/log.diag.dump``: a positive N is the most-recent N (tail), a
    negative N is the oldest N (head).  Slicing clamps, so an ``abs(n)``
    larger than ``len(lines)`` yields every line.  Callers must reject
    ``n == 0`` before calling (``parse_count_arg`` does so).

    Args:
        lines: The lines to select from.
        n: Positive for the last N, negative for the first N, None for all.

    Returns:
        The selected lines (a slice of ``lines``).
    """
    if n is None:
        return lines
    return lines[-n:] if n > 0 else lines[:-n]


def parse_count_arg(args: str, default_name: str) -> tuple[str, int | None]:
    """Split a ``name``/``count`` argument string into ``(name, count)``.

    Tokenizes on whitespace.  A single token matching an optional-sign
    integer is the line count; the remaining tokens form the name
    (joined with spaces).  Order-independent: ``"cap 50"`` and
    ``"50 cap"`` both yield ``("cap", 50)``.  With no integer token the
    count is ``None`` and the name falls back to ``default_name``.

    Args:
        args: The raw argument string (e.g. from ``/ss.txt``).
        default_name: Name to use when no name token is present.

    Returns:
        ``(name, count)`` where count is None when no integer was given.

    Raises:
        ValueError: If more than one integer token is present, or the
            count is 0 (``-0 == 0`` is ambiguous; "all" is the no-arg
            form).  The message is ready for ``CmdResult.fail``.
    """
    tokens = args.split()
    int_tokens = [token for token in tokens if _COUNT_RE.fullmatch(token)]
    name_tokens = [token for token in tokens if not _COUNT_RE.fullmatch(token)]
    if len(int_tokens) > 1:
        raise ValueError("Only one count allowed  (N>0 last N, N<0 first N)")
    n = int(int_tokens[0]) if int_tokens else None
    if n == 0:
        raise ValueError("Invalid line count: 0")
    name = " ".join(name_tokens) or default_name
    return name, n


# ── Progress bar rendering ────────────────────────────────────────────────────

_PROGRESS_SUB_UNICODE = " \u2591\u2592\u2593\u2588"  # ░▒▓█
_PROGRESS_SUB_ASCII = " .-=#"


def render_progress_bar(
    elapsed: float,
    total: float,
    width: int = 30,
    ascii_only: bool = False,
) -> str:
    """Render a progress bar string with sub-character resolution.

    Returns ``[bar] Ns/Ms`` -- e.g. ``[███░░░░░] 3s/10s``.  Sub-step
    characters mean 1s-of-elapsed maps to a partial cell so short
    delays look like they're moving.  A full bar is reported exactly at
    ``elapsed >= total`` (so a caller rendering a final static line gets
    100%); it never reaches 100% before then.

    The TUI and CLI ``delay_progress`` sinks both render /delay's bar
    with it, so the two frontends draw the same bar.
    """
    sub = _PROGRESS_SUB_ASCII if ascii_only else _PROGRESS_SUB_UNICODE
    sub_n = len(sub) - 1
    sub_steps = width * sub_n
    full_ch = sub[-1]
    if total <= 0:
        return f"[{full_ch * width}] 0s/0s"
    if elapsed >= total:
        # Finished state: a full bar.  Callers that render a final static
        # line (e.g. the CLI delay) get 100% here instead of re-deriving it.
        return f"[{full_ch * width}] {int(total)}s/{int(total)}s"
    frac = min(max(elapsed / total, 0.0), 1.0)
    pos = min(frac * sub_steps, sub_steps - 1)
    full = int(pos // sub_n)
    partial = int(pos % sub_n)
    bar = full_ch * full
    if full < width:
        bar += sub[partial] + " " * (width - full - 1)
    return f"[{bar}] {int(elapsed)}s/{int(total)}s"


# ── Keyword argument parsing ──────────────────────────────────────────────────

# ``key = value`` -> ``key=value``.  A match can only start where a word does:
# from inside one, ``\w+`` stops where the word stops, as it would from its
# start.  The lookbehind says so, so the engine tries each word once instead
# of again from every character of it, which made a long word with no ``=``
# (pasted hex) cost the square of its length: 36 s at 40,000 characters
# (registry typed-line-parse-linear).
_KW_NORMALIZE_RE = re.compile(r"(?<!\w)(\w+)\s*=\s*")


def split_rest(text: str, rest_keyword: str) -> tuple[str, str]:
    """``text`` split where its to-end-of-line keyword starts: ``(head, "cmd=...")``.

    The one answer to where a rest keyword begins, for ``parse_keywords`` and
    for dispatch, which reads a command's flags from the head alone so the
    command line after ``cmd=`` keeps its own.  ``key = value`` is normalized
    to ``key=value`` in the head, as ``parse_keywords`` reads it; the line
    after the keyword stays as written, its own ``a = b`` included.

    Args:
        text: An argument string.
        rest_keyword: The keyword that runs to the end of the line (``cmd``).

    Returns:
        The text before the keyword and the text from it on; ``(text, "")``
        when the keyword is absent.
    """
    match = re.search(rf"(?<!\w){re.escape(rest_keyword)}\s*=\s*", text, re.IGNORECASE)
    if match is None:
        return _KW_NORMALIZE_RE.sub(r"\1=", text), ""
    head = _KW_NORMALIZE_RE.sub(r"\1=", text[: match.start()])
    return head, f"{rest_keyword}={text[match.end() :]}"


# A line's trailing redirect: one blank-separated > or >>, then one name with
# no quote or > in it, at the end of the line.
_REDIRECT_RE = re.compile(r"^(?P<line>.*\S)\s+(?P<op>>>?)\s*(?P<file>[^\s\"'>]+)\s*$")


def split_redirect(line: str) -> tuple[str, bool, str] | None:
    """A line's trailing ``> file`` or ``>> file``: ``(line before it, append, file)``.

    The operator stands apart, outside quotes, with a line before it and one
    name after it: ``/cfg.list > configs.txt``.  A ``>`` inside a word
    (``a>b``), inside a quoted string (``"a > b"``), with nothing after it
    (a prompt ``>``) or tripled (``>>>``) is text, and the line is no redirect.

    Args:
        line: A command line as typed.

    Returns:
        The line without the redirect, whether it appends (``>>``), and the
        file name; ``None`` when the line has no redirect.
    """
    match = _REDIRECT_RE.match(line)
    if match is None or match["line"].count('"') % 2:
        return None
    return match["line"], match["op"] == ">>", match["file"]


def parse_keywords(
    text: str,
    keywords: set[str],
    rest_keyword: str = "",
) -> dict[str, str]:
    """Parse key=value pairs from a command argument string.

    Handles spaces around ``=`` by normalizing ``key = value`` to
    ``key=value`` before parsing.  Unrecognized tokens accumulate
    under the ``_positional`` key.

    Args:
        text: Raw argument string
            (e.g. ``"timeout=2s quiet=on match=hello world"``).
        keywords: Set of recognized keyword names
            (e.g. ``{"timeout", "quiet", "match"}``).
        rest_keyword: If set, this keyword consumes everything to end
            of line.  Must appear last in the input (e.g. ``"match"``
            or ``"cmd"``).

    Returns:
        Dict mapping keyword name to value string.  Unrecognized tokens
        go under ``"_positional"``.  Missing keywords are absent.
    """
    result: dict[str, str] = {}

    # Extract rest_keyword first - it consumes everything after it, as
    # written; "key = value" reads as "key=value" in the text before it.
    if rest_keyword:
        text, rest = split_rest(text, rest_keyword)
        if rest:
            result[rest_keyword.lower()] = rest[len(rest_keyword) + 1 :].strip()
    else:
        text = _KW_NORMALIZE_RE.sub(r"\1=", text)

    # Parse remaining tokens
    positional_parts: list[str] = []
    kw_lower = {k.lower() for k in keywords} - ({rest_keyword.lower()} if rest_keyword else set())
    for token in text.split():
        matched = False
        for kw in kw_lower:
            if token.lower().startswith(kw + "="):
                result[kw] = token.split("=", 1)[1]
                matched = True
                break
        if not matched:
            positional_parts.append(token)

    if positional_parts:
        result["_positional"] = " ".join(positional_parts)

    return result


# ── Sequence-numbered filenames ───────────────────────────────────────────────

_SEQ_RE = re.compile(r"\$\(n(0+)\)")
from termapy.folders import (  # noqa: E402 -- with the seq-filename code below
    SEQ_FILE as _SEQ_FILE,
    ensure_folder,
    write_atomic,
)

_MAX_SEQ_WIDTH = 3


def resolve_seq_filename(filename: str, directory: Path) -> str:
    """Expand ``$(n000)``-style sequence placeholders in a filename.

    The number of zeros sets the digit width (max 3).  A counter file
    (``.cap_seq``) in *directory* tracks the last-used number per pattern
    so the sequence persists across sessions.

    Args:
        filename: Filename that may contain a ``$(n0+)`` placeholder.
        directory: Directory where the counter file lives (usually cap/).

    Returns:
        Filename with the placeholder replaced by the next sequence number.

    Raises:
        ValueError: If the digit width exceeds the maximum.
    """
    m = _SEQ_RE.search(filename)
    if not m:
        return filename

    zeros = m.group(1)
    width = len(zeros)
    if width > _MAX_SEQ_WIDTH:
        raise ValueError(f"$(n{zeros}) too wide - max {_MAX_SEQ_WIDTH} digits.")

    max_num = 10**width - 1
    pattern_key = filename  # use the un-resolved pattern as the dict key

    # Read counter file
    seq_path = directory / _SEQ_FILE
    counters: dict[str, int] = {}
    try:
        counters = json.loads(seq_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        pass

    last = counters.get(pattern_key, -1)
    next_num = (last + 1) % (max_num + 1)

    # Write counter back
    counters[pattern_key] = next_num
    try:
        ensure_folder(directory)
        write_atomic(seq_path, json.dumps(counters, indent=2) + "\n")
    except OSError:
        pass

    return _SEQ_RE.sub(f"{next_num:0{width}d}", filename)
