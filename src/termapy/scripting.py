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


# Seconds per unit: the units a duration is written in, the ones
# ``format_duration`` prints plus the week.  A month and a year vary in
# length, so the week is the largest: a duration always means the same time.
DURATION_UNITS = {
    "us": 1e-6,
    "ms": 1e-3,
    "s": 1.0,
    "m": 60.0,
    "h": 3600.0,
    "d": 86400.0,
    "w": 604800.0,
}

# The units as a refusal names them: "us, ms, s, m, h, d or w".
DURATION_UNITS_HELP = f"{', '.join(list(DURATION_UNITS)[:-1])} or {list(DURATION_UNITS)[-1]}"

_DURATION_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*(us|ms|s|m|h|d|w)?$")
_NUMBER_RE = re.compile(r"^-?\d+(?:\.\d+)?$")


def parse_duration(text: str) -> float:
    """Parse a duration to seconds: a number and its unit, ``500us`` to ``2w``.

    The one duration parser.  A time always states its unit, so a number
    without one is refused, never read in a unit someone assumed.  A bare
    ``0`` is the one exception: zero is zero in every unit, so ``timeout=0``
    and ``/delay 0`` need none.  A key whose name states the unit
    (``cmd_delay_ms``) also takes a plain number: :func:`duration_seconds`.

    Args:
        text: A number and one of ``DURATION_UNITS``: ``500us``, ``25ms``,
            ``1.5s``, ``2m``, ``1h``, ``3d``, ``1w``.

    Returns:
        The duration in seconds.

    Raises:
        ValueError: The text is not a number with a unit, or the unit is
            not one of ``DURATION_UNITS``.
    """
    text = text.strip().lower()
    match = _DURATION_RE.match(text)
    if match is not None and (match.group(2) is not None or float(match.group(1)) == 0.0):
        return float(match.group(1)) * DURATION_UNITS[match.group(2) or "s"]
    raise ValueError(
        f"Invalid duration: {text!r}. Use a unit: {DURATION_UNITS_HELP} (e.g. 25ms, 1.5s, 2h)"
    )


def name_unit(name: str) -> str | None:
    """The unit a key's name ends with (``cmd_delay_ms`` gives ``ms``), or None when it names none."""
    suffix = name.rpartition("_")[2]
    return suffix if "_" in name and suffix in DURATION_UNITS else None


def duration_seconds(value: object, unit: str) -> float:
    """A time held by a key that names its unit, in seconds.

    A number is in the unit the key's name gives (``"cmd_delay_ms": 50``
    is 50 ms); text is a duration with its own unit, through
    :func:`parse_duration` (``"cmd_delay_ms": "2s"`` is 2 s).  So the unit
    is always written: in the name beside a number, or in the text.

    Args:
        value: The key's value, as the file or :func:`duration_value` holds it.
        unit: The unit the key's name ends with, one of ``DURATION_UNITS``.

    Raises:
        ValueError: A negative number, text that is no duration with a unit,
            or any other type.
    """
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value < 0:
            raise ValueError(f"Invalid duration: {value} (must not be negative)")
        return value * DURATION_UNITS[unit]
    if isinstance(value, str):
        return parse_duration(value)
    raise ValueError(f"Invalid duration: {value!r} (a number or a duration with its unit)")


def whole_ms(value: object) -> int:
    """A time held by a key named ``_ms``, in whole milliseconds: a number of ms, or text with its own unit.

    For a reader that waits in whole milliseconds (a protocol test, a
    profile's reply window).  A time above zero and under 1 ms is refused,
    never rounded to no wait at all.

    Raises:
        ValueError: As :func:`duration_seconds`, or the time is under 1 ms.
    """
    ms = duration_seconds(value, "ms") * 1000
    if 0 < ms < 1:
        raise ValueError(f"Invalid duration: {value} (under 1ms; this waits in whole milliseconds)")
    return round(ms)


def duration_value(text: str) -> int | float | str:
    """Typed text for a key that names its unit, as the key holds it: a plain number as a number, other text as written.

    What ``/cfg cmd_delay_ms 50`` and a ``.pro`` line ``timeout_ms: 500`` hold:
    their text has no types, so a plain number is the number, read in the
    key's unit by :func:`duration_seconds`, and ``2s`` stays text.
    """
    text = text.strip()
    if _NUMBER_RE.match(text):
        return float(text) if "." in text else int(text)
    return text


def split_waits(text: str) -> list[str | float]:
    """Split a line of values at its ``~`` waits: each value as written, each wait in seconds.

    The wait is ``/proto.send``'s inline delay (``~25ms``, read by
    :func:`parse_duration`, so it needs a unit).  Waits separate values:
    ``on ~200ms off`` is ``["on", 0.2, "off"]``, and ``DE AD ~10ms BE EF``
    is ``["DE AD", 0.01, "BE EF"]``, two hex values.  Only a token that
    starts with ``~`` is a wait.

    Args:
        text: The values and waits, as typed.

    Returns:
        The steps in order; empty for a blank line.

    Raises:
        ValueError: A wait is not a duration.
    """
    steps: list[str | float] = []
    words: list[str] = []
    for token in text.split():
        if not token.startswith("~"):
            words.append(token)
            continue
        if words:
            steps.append(" ".join(words))
            words = []
        steps.append(parse_duration(token[1:]))
    if words:
        steps.append(" ".join(words))
    return steps


_StepT = TypeVar("_StepT")


def _never_failed(answer: object) -> bool:
    """The default ``failed`` of :func:`run_with_waits`: no answer ends the run."""
    return False


def run_with_waits(
    steps: Sequence[Callable[[], _StepT] | float],
    pause: Callable[[float], bool],
    failed: Callable[[_StepT], bool] = _never_failed,
) -> tuple[_StepT, bool]:
    """Run each call in order with the waits between; the last answer, and whether a stop ended the run.

    The one loop behind a line of values with ``~`` waits
    (:func:`split_waits`), as ``/port.rts on ~200ms off`` and
    ``/mem.write U1MODE.ON 0 ~10ms 1`` give.  A stopped wait runs the
    last call before returning, so the target ends where the whole line
    leaves it: a reset pulse is never left held.  Checking the values is
    the caller's, before it builds the calls, so a bad one runs nothing.

    Args:
        steps: Calls and waits in seconds, in order; at least one call.
        pause: Waits the seconds given; False when a stop cut it short.
        failed: True for an answer that ends the run where it stands.

    Returns:
        The answer of the last call run, and True when a stop ended the run.

    Raises:
        ValueError: ``steps`` holds no call.
    """
    calls = [step for step in steps if not isinstance(step, (int, float))]
    if not calls:
        raise ValueError("run_with_waits needs a call")
    answers: list[_StepT] = []
    for step in steps:
        if isinstance(step, (int, float)):
            if not pause(step):
                return calls[-1](), True
            continue
        answer = step()
        if failed(answer):
            return answer, False
        answers.append(answer)
    return answers[-1], False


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


# ── Checks (/assert) ──────────────────────────────────────────────────────────

# The one operator table: a check is one comparison, with no and, or, not,
# arithmetic or parentheses (registry assert-one-comparison).
ASSERT_OPS: tuple[str, ...] = ("==", "!=", "<", "<=", ">", ">=", "matches", "contains")

_ORDER_OPS: dict[str, Callable[[float, float], bool]] = {
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
}

_INTEGER_RE = re.compile(r"[+-]?\d+")
_DECIMAL_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")

# How long a value a check's reason shows before it is cut.
_SHOW_CHARS = 60


def read_number(text: str) -> int | float | None:
    """``text`` as a number: decimal, with a fraction or exponent, or ``0x``/``Nh`` hex.

    The number a check compares: an int when the text has no fraction,
    so ``115200`` equals a JSON ``115200`` and a ``0x1C200`` alike.  Hex
    reads through ``symbols.parse_number``, the address reader, so bare
    hex is never guessed.

    Args:
        text: The text as written.

    Returns:
        The number, or ``None`` when the text is not one.
    """
    token = text.strip()
    if _INTEGER_RE.fullmatch(token):
        return int(token)
    if _DECIMAL_RE.fullmatch(token):
        return float(token)
    # Function-local: the symbols package imports plugins, which imports this module.
    from termapy.symbols.address import parse_number

    return parse_number(token)


def _show(value: object) -> str:
    """``value`` as JSON spells it, cut to a line: what a check's reason says it found."""
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= _SHOW_CHARS else f"{text[: _SHOW_CHARS - 3]}..."


def _unquoted(text: str) -> str:
    """``text`` without one pair of surrounding double quotes."""
    return text[1:-1] if len(text) >= 2 and text[0] == text[-1] == '"' else text


def _kind(expected: str) -> str:
    """What ``expected`` reads as, for the reason a JSON value of another type fails."""
    if expected.startswith('"'):
        return "text"
    if read_number(expected) is not None:
        return "a number"
    if expected.lower() == "null":
        return "null"
    try:
        parse_bool(expected)
    except ValueError:
        pass
    else:
        return "a boolean"
    try:
        decoded = json.loads(expected)
    except ValueError:
        return "text"
    return {list: "a list", dict: "an object"}.get(type(decoded), "text")


def json_path(value: object, name: str, keys: Sequence[str]) -> object:
    """The JSON value at ``keys`` under ``value``: a field name or a zero-based list position each.

    ``R.data.cells.1`` is ``json_path(R, "R", ["data", "cells", "1"])``:
    the field ``data``, its field ``cells``, that list's second item.

    Args:
        value: A decoded JSON object or list.
        name: The variable's name, for the messages.
        keys: The path, one field or position each.

    Returns:
        The value at the path.

    Raises:
        LookupError: The path leads nowhere; the message says where it stopped.
    """
    path = name
    for key in keys:
        if isinstance(value, dict):
            if key not in value:
                raise LookupError(f"no field {key}")
            value = value[key]
        elif isinstance(value, list):
            if not value:
                raise LookupError(f"no item {key} ({path} is an empty list)")
            positions = f"0 to {len(value) - 1}" if len(value) > 1 else "item 0"
            if not key.isdigit():
                raise LookupError(f"{path} is a list: use a position, {positions}")
            if int(key) >= len(value):
                raise LookupError(f"no item {key} (the list has {len(value)}, {positions})")
            value = value[int(key)]
        else:
            raise LookupError(f"{path} is {_show(value)}, not an object or a list")
        path = f"{path}.{key}"
    return value


def check_value(text: str, name: str, keys: Sequence[str]) -> tuple[object, bool]:
    """What a check reads from a variable's text: the JSON at ``keys``, or the text itself.

    Text that decodes to a JSON object or list is JSON, a captured
    ``--json`` envelope among them; anything else is a value, which a path
    cannot go into.

    Args:
        text: The variable's text.
        name: The variable's name, for the messages.
        keys: The path after the name; empty for the whole value.

    Returns:
        The value, and whether it came from JSON.

    Raises:
        LookupError: A path on a value, or a path that leads nowhere.
    """
    try:
        decoded = json.loads(text)
    except ValueError:
        decoded = None
    if isinstance(decoded, dict | list):
        return json_path(decoded, name, keys), True
    if keys:
        raise LookupError(f"{name} is a value, not JSON")
    return text, False


def _json_equal(actual: object, expected: str) -> bool | None:
    """Whether a JSON value equals ``expected``, read in the value's own type.

    Returns:
        ``True`` or ``False``; ``None`` when ``expected`` cannot be read
        in that type (``true`` against a number), which no comparison passes.
    """
    if isinstance(actual, bool):
        try:
            return actual == parse_bool(expected)
        except ValueError:
            return None
    if isinstance(actual, int | float):
        number = read_number(expected)
        return None if number is None else actual == number
    if actual is None:
        return True if expected.lower() == "null" else None
    if isinstance(actual, str):
        return actual == _unquoted(expected)
    try:
        return actual == json.loads(expected)
    except ValueError:
        return None


def _text_equal(actual: str, expected: str) -> bool:
    """Whether a variable's text equals ``expected``, read in the type ``expected`` is written in.

    Two numbers compare as numbers (``9600`` equals ``0x2580``), two
    boolean words as booleans (a captured ``on`` equals ``true``); quoted
    text, and anything else, compares exactly.
    """
    if expected.startswith('"'):
        return actual == _unquoted(expected)
    number, expected_number = read_number(actual), read_number(expected)
    if number is not None and expected_number is not None:
        return number == expected_number
    try:
        return parse_bool(actual) == parse_bool(expected)
    except ValueError:
        return actual == expected


def check(actual: object, op: str, expected: str, *, from_json: bool) -> str | None:
    """One comparison of a check: ``None`` when it passes, else why not.

    A JSON value compares in its own type, a variable's text in the type
    ``expected`` is written in (``_text_equal``).  A JSON value whose type
    ``expected`` cannot be read in fails ``==`` and ``!=`` alike: nothing
    is coerced.  The ordering operators take numbers; ``matches`` searches
    text for a regex; ``contains`` finds a substring of text, an equal
    item of a list or a key of an object.

    Args:
        actual: The value: decoded JSON, or the variable's text.
        op: One of ``ASSERT_OPS``.
        expected: The right side as written, variables expanded.
        from_json: ``actual`` came from JSON, so its type is its own.

    Returns:
        ``None`` on a pass; the reason on a miss, starting ``got``.

    Raises:
        ValueError: ``op`` is not one of ``ASSERT_OPS``, ``expected`` is
            not a number for an ordering operator, or not a regex for
            ``matches``.
    """
    found = f"got {_show(actual)}"
    if op in _ORDER_OPS:
        limit = read_number(expected)
        if limit is None:
            raise ValueError(f"Invalid number: {expected}")
        number = _as_number(actual, from_json=from_json)
        if number is None:
            return f"{found}, not a number"
        return None if _ORDER_OPS[op](number, limit) else found
    if op == "matches":
        try:
            pattern = re.compile(_unquoted(expected))
        except re.error as e:
            raise ValueError(f"Invalid regex: {e}") from e
        if not isinstance(actual, str):
            return f"{found}, not text"
        return None if pattern.search(actual) else found
    if op == "contains":
        if isinstance(actual, str | dict):
            return None if _unquoted(expected) in actual else found
        if isinstance(actual, list):
            return None if any(_json_equal(item, expected) for item in actual) else found
        return f"{found}, not text, a list or an object"
    if op not in ("==", "!="):
        raise ValueError(f"Unknown operator: {op}")
    equal = _json_equal(actual, expected) if from_json else _text_equal(str(actual), expected)
    if equal is None:
        return f"{found}, not {_kind(expected)}"
    return None if equal == (op == "==") else found


def _as_number(actual: object, *, from_json: bool) -> int | float | None:
    """``actual`` as the number an ordering compares: a JSON number, or text that reads as one."""
    if isinstance(actual, bool):
        return None
    if isinstance(actual, int | float):
        return actual
    if isinstance(actual, str) and not from_json:
        return read_number(actual)
    return None


# ── Sequence-numbered filenames ───────────────────────────────────────────────

_SEQ_RE = re.compile(r"\$\(n(0+)\)")
from termapy.folders import (  # noqa: E402 -- with the seq-filename code below
    SEQ_FILE as _SEQ_FILE,
    ensure_folder,
    read_atomic,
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
        counters = json.loads(read_atomic(seq_path))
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
