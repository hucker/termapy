"""Binary protocol utilities - hex parsing, framing, pattern matching, script parsing.

Pure functions and classes with no Textual or pyserial dependencies.
Used by the ``/proto`` builtin plugin for binary serial protocol testing.
"""

from __future__ import annotations

import re
import struct
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from termapy.markup import escape_markup
from termapy.protocol.crc import get_crc_registry
from termapy.protocol.type_codes import BIT_CODES, BYTE_CODES
from termapy.scripting import parse_bool, parse_duration, parse_duration_ms

# ---------------------------------------------------------------------------
# Hex utilities
# ---------------------------------------------------------------------------

_ANSI_ESCAPE = re.compile(rb"\x1b\[[0-9;]*[A-Za-z]")
# Hex input is case-insensitive, the prefix included, and a ``0x`` prefix
# marks exactly one byte: ``0x01`` is a byte, ``0xDEADBEEF`` is refused,
# because it reads as a number whose byte order nobody stated (registry
# hex-one-reader).  Bare run-together hex (``DEADBEEF``) is bytes in the
# order written.
_HEX_DIGITS = "0123456789abcdefABCDEF"
_HEX_PAIR = re.compile(r"[0-9a-fA-F]{2}")
_HEX_PREFIXED = re.compile(r"0[xX]([0-9a-fA-F]*)")
# A quoted string runs to the first quote no backslash escapes.
_QUOTED_STR = re.compile(r'"((?:[^"\\]|\\.)*)"', re.DOTALL)

# The escapes a quoted string takes, byte to spelling: the one table the
# reader (``quoted_bytes``) and the writer (``quoted_text``) share, so bytes
# written as text read back as the same bytes (decision 2026-11-28).  Any
# other byte outside printable ASCII is ``\xNN``.
TEXT_ESCAPES: dict[int, str] = {
    0x00: r"\0",
    0x07: r"\a",
    0x08: r"\b",
    0x09: r"\t",
    0x0A: r"\n",
    0x0B: r"\v",
    0x0C: r"\f",
    0x0D: r"\r",
    0x22: r"\"",
    0x5C: "\\\\",
}
_UNESCAPES = {spelling[1]: byte for byte, spelling in TEXT_ESCAPES.items()}
_ESCAPE = re.compile(r"\\(x[0-9A-Fa-f]{2}|.)", re.DOTALL)


def strip_ansi(data: bytes) -> bytes:
    """Remove ANSI escape sequences from raw bytes.

    Strips CSI sequences (ESC [ ... letter) commonly used for terminal
    colors and cursor control.

    Args:
        data: Raw bytes potentially containing ANSI escapes.

    Returns:
        Bytes with all ANSI escape sequences removed.
    """
    return _ANSI_ESCAPE.sub(b"", data)


def quoted_bytes(body: str) -> bytes:
    """A quoted string's body as bytes: its text UTF-8, each escape the byte it names.

    One pass, left to right, so ``\\\\n`` is a backslash and an ``n``, never
    a newline; ``\\xNN`` is the byte NN itself, and an escape not in
    ``TEXT_ESCAPES`` stays as written.  The reader of everything
    ``quoted_text`` writes.

    Args:
        body: The text between the quotes, as typed.
    """
    data = bytearray()
    pos = 0
    for match in _ESCAPE.finditer(body):
        data += body[pos : match.start()].encode("utf-8")
        token = match.group(1)
        if len(token) == 3:
            data.append(int(token[1:], 16))
        elif token in _UNESCAPES:
            data.append(_UNESCAPES[token])
        else:
            data += match.group(0).encode("utf-8")
        pos = match.end()
    data += body[pos:].encode("utf-8")
    return bytes(data)


def quoted_text(data: bytes) -> str:
    """Bytes as a quoted string that ``quoted_bytes`` reads back to the same bytes.

    Printable ASCII is itself, a byte in ``TEXT_ESCAPES`` its escape
    (``\\n``, ``\\"``, ``\\\\``), any other ``\\xNN``: the ``--ascii`` view of
    a byte dump, and a payload a person can paste back as it reads.
    """
    pieces: list[str] = []
    for byte in data:
        if byte in TEXT_ESCAPES:
            pieces.append(TEXT_ESCAPES[byte])
        elif 0x20 <= byte < 0x7F:
            pieces.append(chr(byte))
        else:
            pieces.append(f"\\x{byte:02X}")
    return '"' + "".join(pieces) + '"'


def _one_byte_error(token: str, *, text_allowed: bool) -> ValueError:
    """The refusal for a ``0x`` token that is not exactly one byte, naming the fix when there is one."""
    digits = token[2:]
    if len(digits) > 2 and len(digits) % 2 == 0 and all(char in _HEX_DIGITS for char in digits):
        spaced = " ".join(digits[i : i + 2].upper() for i in range(0, len(digits), 2))
        fix = f"write {spaced}" + (f', or "{token}" for text' if text_allowed else "")
        return ValueError(f"Invalid hex byte: {token!r} (a 0x prefix marks one byte; {fix})")
    return ValueError(f"Invalid hex byte: {token!r}")


def _match_hex_byte(text: str, pos: int, *, text_allowed: bool) -> tuple[int, int] | None:
    """The hex byte at ``pos`` as ``(value, end)``, or None when none starts there.

    The one place a hex byte is tokenized for :func:`parse_data`,
    :func:`parse_data_segments` and :func:`parse_pattern`.

    Raises:
        ValueError: A ``0x`` prefix on anything but exactly two hex digits.
    """
    prefixed = _HEX_PREFIXED.match(text, pos)
    if prefixed:
        if len(prefixed.group(1)) != 2:
            end = prefixed.end()
            while end < len(text) and text[end] not in ' ,\t"':
                end += 1
            raise _one_byte_error(text[pos:end], text_allowed=text_allowed)
        return int(prefixed.group(1), 16), prefixed.end()
    pair = _HEX_PAIR.match(text, pos)
    if pair:
        return int(pair.group(0), 16), pair.end()
    return None


def parse_hex(text: str) -> bytes:
    """Parse a hex-only payload into bytes, the reader for packets.

    Accepts whitespace- or comma-separated hex pairs, run-together hex, and
    ``0x``-prefixed single bytes, in either case.  Examples:
    ``'01 03 00 0A'``, ``'0x01, 0x03, 0x00, 0x0A'``, ``'0103000A'``.

    Every bare token must be an even-length run of hex digits, read in the
    order written; a ``0x`` token must be exactly one byte, since
    ``0xDEADBEEF`` reads as a number of unstated byte order.  Malformed
    input raises rather than silently dropping the bad part --
    ``parse_hex('ABC')`` is a typo, not ``b'\\xab'``.  Quoted text is not
    hex; use :func:`parse_data` where a payload may hold text.

    Args:
        text: Hex string to parse.

    Returns:
        Parsed bytes.

    Raises:
        ValueError: If the string is empty/whitespace, or any token is not
            valid hex.
    """
    tokens = text.replace(",", " ").split()
    if not tokens:
        raise ValueError(f"No valid hex bytes in: {text!r}")
    out = bytearray()
    for token in tokens:
        if token[:2].lower() == "0x":
            body = token[2:]
            if len(body) != 2 or any(char not in _HEX_DIGITS for char in body):
                raise _one_byte_error(token, text_allowed=False)
            out.append(int(body, 16))
            continue
        if token.startswith('"'):
            raise ValueError(f"Invalid hex byte: {token!r} (this payload is hex only)")
        if len(token) % 2 != 0 or any(char not in _HEX_DIGITS for char in token):
            raise ValueError(f"Invalid hex byte: {token!r}")
        out.extend(int(token[i : i + 2], 16) for i in range(0, len(token), 2))
    return bytes(out)


def parse_data(text: str) -> bytes:
    """Parse mixed hex and quoted text into bytes.

    Quoted strings are UTF-8 text with the escapes of ``TEXT_ESCAPES``
    and ``\\xNN`` (``quoted_bytes``).
    Hex bytes and quoted strings can be freely mixed.

    Example: ``'02 "HELLO\\r" 03'`` -> ``b'\\x02HELLO\\r\\x03'``.

    Args:
        text: Mixed hex/text string.

    Returns:
        Combined bytes.

    Raises:
        ValueError: If no valid hex bytes or quoted strings found.
    """
    result = bytearray()
    pos = 0
    remaining = text.strip()

    while pos < len(remaining):
        # Skip whitespace and commas
        if remaining[pos] in " ,\t":
            pos += 1
            continue

        # Quoted string
        if remaining[pos] == '"':
            m = _QUOTED_STR.match(remaining, pos)
            if not m:
                raise ValueError(f"Unterminated string at position {pos}")
            result.extend(quoted_bytes(m.group(1)))
            pos = m.end()
            continue

        # Hex byte (a 0x prefix marks exactly one)
        byte = _match_hex_byte(remaining, pos, text_allowed=True)
        if byte is not None:
            result.append(byte[0])
            pos = byte[1]
            continue

        raise ValueError(f"Unexpected character at position {pos}: {remaining[pos]!r}")

    if not result:
        raise ValueError(f"No valid data in: {text!r}")
    return bytes(result)


_DELAY_TOKEN = re.compile(r"~(\S+)")


def parse_data_segments(text: str) -> list[bytes | float]:
    """Parse mixed hex, quoted text, and delay tokens into segments.

    Delay tokens use ``~`` prefix: ``~25ms``, ``~1s``, ``~500us``.
    Returns a list of ``bytes`` (data) and ``float`` (delay in seconds).

    Example: ``'00 ~25ms "foo"'`` -> ``[b'\\x00', 0.025, b'foo']``.

    Args:
        text: Mixed hex/text/delay string.

    Returns:
        List of bytes and float segments.

    Raises:
        ValueError: If no valid tokens found or invalid delay format.
    """
    segments: list[bytes | float] = []
    buf: list[str] = []  # accumulates data token substrings
    remaining = text.strip()
    pos = 0

    def _flush_buf() -> None:
        if buf:
            data_str = " ".join(buf)
            segments.append(parse_data(data_str))
            buf.clear()

    while pos < len(remaining):
        # Skip whitespace and commas
        if remaining[pos] in " ,\t":
            pos += 1
            continue

        # Delay token
        m = _DELAY_TOKEN.match(remaining, pos)
        if m and remaining[pos] == "~":
            _flush_buf()
            segments.append(parse_duration(m.group(1)))
            pos = m.end()
            continue

        # Quoted string - capture the whole token for the buffer
        if remaining[pos] == '"':
            m = _QUOTED_STR.match(remaining, pos)
            if not m:
                raise ValueError(f"Unterminated string at position {pos}")
            buf.append(remaining[pos : m.end()])
            pos = m.end()
            continue

        # Hex byte - capture the token for the buffer
        byte = _match_hex_byte(remaining, pos, text_allowed=True)
        if byte is not None:
            buf.append(remaining[pos : byte[1]])
            pos = byte[1]
            continue

        raise ValueError(f"Unexpected character at position {pos}: {remaining[pos]!r}")

    _flush_buf()

    if not segments:
        raise ValueError(f"No valid data in: {text!r}")
    return segments


def format_hex(data: bytes) -> str:
    """Format bytes as a single-line hex string.

    Example: ``b'\\x01\\x03\\x00\\x0a'`` -> ``'01 03 00 0A'``.
    """
    return " ".join(f"{byte:02X}" for byte in data)


_DISPLAY_ESCAPES = {ord("\r"): "\\r", ord("\n"): "\\n", ord("\t"): "\\t", 0: "\\0"}


def format_smart(data: bytes) -> str:
    """Format bytes as a mix of quoted text and hex for readable display.

    Runs of printable ASCII (plus common escapes) are shown as quoted
    strings. Non-printable bytes are shown as hex. Examples::

        b"fw\\r"           -> ``"fw\\r"``
        b"\\x02HELLO\\x03" -> ``02 "HELLO" 03``
        b"\\x01\\x02\\x03" -> ``01 02 03``

    Args:
        data: Raw bytes to format.

    Returns:
        Human-readable mixed hex/text representation.
    """
    if not data:
        return ""
    parts: list[str] = []
    text_buf: list[str] = []

    def _flush_text() -> None:
        if text_buf:
            parts.append('"' + "".join(text_buf) + '"')
            text_buf.clear()

    for byte in data:
        if byte in _DISPLAY_ESCAPES:
            text_buf.append(_DISPLAY_ESCAPES[byte])
        elif 32 <= byte < 127:
            text_buf.append(chr(byte))
        else:
            _flush_text()
            parts.append(f"{byte:02X}")

    _flush_text()
    return " ".join(parts)


def format_spaced(data: bytes, binary: bool = False) -> str:
    """Format bytes with fixed width per byte for column alignment.

    Two modes with consistent per-byte width:

    - **Hex mode** (``binary=True``): ``XX `` - 3 chars per byte.
    - **Text mode** (``binary=False``): ``c `` - 2 chars per byte.
      Escapes render as ``\\r``, ``\\n``, ``\\t``, ``\\0`` (2 chars).
      Other unprintable bytes render as ``.`` + space (2 chars).

    Args:
        data: Raw bytes to format.
        binary: If True, use hex format (3 chars/byte).
            If False, use text format (2 chars/byte).

    Returns:
        Fixed-width spaced representation for visual comparison.
    """
    tokens: list[str] = []
    for byte in data:
        if binary:
            tokens.append(f"{byte:02X} ")
        elif byte in _DISPLAY_ESCAPES:
            tokens.append(f"{_DISPLAY_ESCAPES[byte]}")
        elif 32 <= byte < 127:
            tokens.append(f"{chr(byte)} ")
        else:
            tokens.append(". ")
    return "".join(tokens).rstrip()


def format_hex_dump(data: bytes, width: int = 16) -> list[str]:
    """Format bytes as a multi-line hex dump with offset and ASCII sidebar.

    Args:
        data: Bytes to format.
        width: Number of bytes per line (default 16).

    Returns:
        List of formatted lines like:
        ``'0000 | 01 03 00 0A 48 45 4C 4C  4F 00 00 00 00 00 00 00 | ....HELL O.......'``
    """
    lines = []
    for offset in range(0, len(data), width):
        chunk = data[offset : offset + width]
        # Hex part with gap in middle
        hex_parts = []
        for i, b in enumerate(chunk):
            if i == width // 2:
                hex_parts.append(" ")
            hex_parts.append(f"{b:02X}")
        hex_str = " ".join(hex_parts)
        # Pad to fixed width
        full_hex_len = width * 3 + 1  # extra space in middle
        hex_str = hex_str.ljust(full_hex_len)
        # ASCII part
        ascii_str = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        lines.append(f"{offset:04X} | {hex_str}| {ascii_str}")
    return lines


# ---------------------------------------------------------------------------
# Pattern matching
# ---------------------------------------------------------------------------


def parse_pattern(text: str) -> tuple[bytes, bytes]:
    """Parse a pattern with wildcards into (data, mask).

    ``**`` in the pattern becomes a wildcard (mask byte ``0x00``).
    All other bytes have mask ``0xFF`` (must match exactly).
    Quoted text is converted to bytes with mask ``0xFF`` per byte.

    Args:
        text: Pattern string, e.g. ``'01 03 ** ** "OK\\r"'``.

    Returns:
        Tuple of (expected_data, mask). Wildcard positions have
        data=0x00 and mask=0x00.
    """
    data = bytearray()
    mask = bytearray()
    pos = 0
    text = text.strip()

    while pos < len(text):
        # Skip whitespace and commas
        if text[pos] in " ,\t":
            pos += 1
            continue

        # Wildcard
        if text[pos : pos + 2] == "**":
            data.append(0x00)
            mask.append(0x00)
            pos += 2
            continue

        # Quoted string - every byte must match
        if text[pos] == '"':
            m = _QUOTED_STR.match(text, pos)
            if not m:
                raise ValueError(f"Unterminated string at position {pos}")
            for byte in quoted_bytes(m.group(1)):
                data.append(byte)
                mask.append(0xFF)
            pos = m.end()
            continue

        # Hex byte - must match (a 0x prefix marks exactly one)
        byte = _match_hex_byte(text, pos, text_allowed=True)
        if byte is not None:
            data.append(byte[0])
            mask.append(0xFF)
            pos = byte[1]
            continue

        raise ValueError(f"Unexpected character at position {pos}: {text[pos]!r}")

    return bytes(data), bytes(mask)


def match_response(expected: bytes, actual: bytes, mask: bytes) -> bool:
    """Compare actual response against expected, respecting wildcard mask.

    Mask byte ``0xFF`` = must match, ``0x00`` = any value accepted.
    Length must match exactly - overflow (extra bytes) is a failure.

    Args:
        expected: Expected byte pattern.
        actual: Actual received bytes.
        mask: Bitmask (same length as expected).

    Returns:
        True if actual matches expected at all non-wildcard positions.
    """
    if len(actual) != len(expected):
        return False
    return all((a & m) == (e & m) for a, e, m in zip(actual, expected, mask))


# ---------------------------------------------------------------------------
# Frame collector
# ---------------------------------------------------------------------------


class FrameCollector:
    """Accumulate raw bytes and emit complete frames based on timeout gap.

    A silence gap (default 50ms) after receiving data marks the end of a
    frame. This is the framing method used by Modbus RTU and many simple
    embedded protocols.

    Args:
        timeout_ms: Silence gap in milliseconds to consider a frame complete.
    """

    def __init__(self, timeout_ms: int = 50) -> None:
        self._timeout_s = timeout_ms / 1000.0
        self._buf = bytearray()
        self._last_feed: float | None = None

    def feed(self, data: bytes, now: float | None = None) -> bytes | None:
        """Feed received bytes into the collector.

        Args:
            data: Raw bytes received from the serial port.
            now: Current timestamp (seconds). Defaults to ``time.monotonic()``.

        Returns:
            Complete frame bytes if a timeout gap was detected before this
            new data (meaning the previous data was a complete frame),
            or None if still accumulating.
        """
        if now is None:
            now = time.monotonic()

        completed = None
        # If we had data buffered and enough silence elapsed, emit it
        if self._buf and self._last_feed is not None:
            gap = now - self._last_feed
            if gap >= self._timeout_s:
                completed = bytes(self._buf)
                self._buf.clear()

        self._buf.extend(data)
        self._last_feed = now
        return completed

    def flush(self, now: float | None = None) -> bytes | None:
        """Flush any buffered data as a complete frame if timeout has elapsed.

        Call this periodically (or after waiting) to emit frames that ended
        with silence.

        Args:
            now: Current timestamp (seconds). Defaults to ``time.monotonic()``.

        Returns:
            Complete frame bytes, or None if no data or timeout not yet reached.
        """
        if now is None:
            now = time.monotonic()

        if self._buf and self._last_feed is not None:
            gap = now - self._last_feed
            if gap >= self._timeout_s:
                completed = bytes(self._buf)
                self._buf.clear()
                self._last_feed = None
                return completed
        return None

    def reset(self) -> None:
        """Discard any buffered data and reset state."""
        self._buf.clear()
        self._last_feed = None

    @property
    def pending(self) -> int:
        """Number of bytes currently buffered."""
        return len(self._buf)

    def take(self) -> bytes:
        """The bytes buffered so far, removed, whether or not a gap has ended them."""
        data = bytes(self._buf)
        self.reset()
        return data


def read_frame(
    next_chunk: Callable[[], bytes], carry: bytes, timeout_ms: int, frame_gap_ms: int
) -> tuple[bytes, bytes]:
    """One frame by its silence gap, and the bytes that begin the next.

    The one framing loop: ``SerialPort.read_raw`` feeds it from the RX
    queue and the protocol runner from a port it reads itself.  A chunk
    that arrives after the gap ends the frame and comes back as the
    carry, the next read's first bytes, so a reply that comes in two
    frames loses neither (review 2026-11-26, D8: the runner's own copy
    dropped that chunk).

    Args:
        next_chunk: The next bytes received, waiting about 10 ms at most;
            ``b""`` when none came.
        carry: The previous read's carry, the start of this frame.
        timeout_ms: How long to wait for a frame.
        frame_gap_ms: The silence that ends one.

    Returns:
        ``(frame, carry)``: the frame, and the bytes the next read begins
        with.  When the timeout comes before a gap, the frame is what
        arrived, ``b""`` if nothing did: a reply cut by the timeout is
        returned, never dropped, and never held as a carry, which a device
        that never pauses would grow without end (review 2026-11-26, N8).
    """
    collector = FrameCollector(timeout_ms=frame_gap_ms)
    deadline = time.monotonic() + timeout_ms / 1000.0
    if carry:
        collector.feed(carry, time.monotonic())
    while time.monotonic() < deadline:
        chunk = next_chunk()
        now = time.monotonic()
        # Silence or not, a frame whose gap has passed is complete; a
        # chunk that came after it starts the next one.
        frame = collector.flush(now)
        if frame is not None:
            return frame, chunk
        if chunk:
            collector.feed(chunk, now)
    return collector.take(), b""


# ---------------------------------------------------------------------------
# Proto script parsing
# ---------------------------------------------------------------------------


@dataclass
class Step:
    """A single step in a protocol test script.

    Attributes:
        action: Step type - ``"send"``, ``"expect"``, ``"delay"``.
        data: Byte payload for send/expect steps.
        mask: Wildcard mask for expect steps (0xFF=match, 0x00=any).
        timeout_ms: Timeout for expect steps.
        label: Human-readable step label for display.
    """

    action: str
    data: bytes = b""
    mask: bytes = b""
    timeout_ms: int = 1000
    label: str = ""
    binary: bool = False


def parse_proto_script(text: str) -> tuple[dict, list[Step]]:
    """Parse a ``.pro`` script into settings and steps.

    Script format supports:
    - ``# comments``
    - ``@timeout 1000ms`` / ``@frame_gap 50ms`` / ``@strip_ansi`` directives
    - ``label: <text>`` - name for the next step
    - ``send: <hex or "text">`` - bytes to transmit
    - ``expect: <pattern>`` - expected response (with ``**`` wildcards)
    - ``timeout: <duration>`` - per-step timeout override
    - ``delay: <duration>`` - pause between steps

    Args:
        text: Full script file content.

    Returns:
        Tuple of (settings_dict, step_list). Settings include ``timeout_ms``
        and ``frame_gap_ms`` from ``@`` directives.

    Raises:
        ValueError: If the script contains syntax errors.
    """
    settings: dict = {
        "timeout_ms": 1000,
        "frame_gap_ms": 50,
        "strip_ansi": False,
        "name": "",
    }
    steps: list[Step] = []
    current_label = ""
    current_timeout: int | None = None

    for lineno, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.strip()

        # Skip blank lines and comments
        if not line or line.startswith("#"):
            continue

        # @ directives
        if line.startswith("@"):
            parts = line[1:].split(None, 1)
            if not parts:
                raise ValueError(f"Line {lineno}: invalid directive: {line}")
            key = parts[0]
            val = parts[1] if len(parts) > 1 else ""
            if key == "timeout":
                if not val:
                    raise ValueError(f"Line {lineno}: invalid directive: {line}")
                settings["timeout_ms"] = parse_duration_ms(val)
            elif key == "frame_gap":
                if not val:
                    raise ValueError(f"Line {lineno}: invalid directive: {line}")
                settings["frame_gap_ms"] = parse_duration_ms(val)
            elif key == "strip_ansi":
                # bool-one-vocabulary: a value is read with the vocabulary;
                # bare keeps its historical meaning, on.
                try:
                    settings["strip_ansi"] = parse_bool(val, default=True, what="@strip_ansi")
                except ValueError as e:
                    raise ValueError(f"Line {lineno}: {e}") from None
            elif key == "quiet":
                steps.append(Step(action="quiet"))
            elif key == "loud":
                steps.append(Step(action="loud"))
            elif key == "name":
                if not val:
                    raise ValueError(f"Line {lineno}: @name requires a value")
                settings["name"] = val
            else:
                raise ValueError(f"Line {lineno}: unknown directive: @{key}")
            continue

        # Colon-separated directives
        colon = line.find(":")
        if colon < 0:
            raise ValueError(f"Line {lineno}: expected 'key: value', got: {line}")

        key = line[:colon].strip().lower()
        val = line[colon + 1 :].strip()

        if key == "label":
            current_label = val
        elif key == "timeout":
            current_timeout = parse_duration_ms(val)
        elif key == "send":
            data = parse_data(val)
            is_binary = not val.strip().startswith('"')
            steps.append(
                Step(
                    action="send",
                    data=data,
                    label=current_label,
                    binary=is_binary,
                )
            )
            current_label = ""
        elif key == "expect":
            exp_data, exp_mask = parse_pattern(val)
            is_binary = not val.strip().startswith('"')
            timeout = current_timeout if current_timeout is not None else settings["timeout_ms"]
            steps.append(
                Step(
                    action="expect",
                    data=exp_data,
                    mask=exp_mask,
                    timeout_ms=timeout,
                    label=current_label,
                    binary=is_binary,
                )
            )
            current_label = ""
            current_timeout = None
        elif key == "delay":
            steps.append(
                Step(
                    action="delay",
                    timeout_ms=parse_duration_ms(val),
                    label=current_label,
                )
            )
            current_label = ""
        elif key == "cmd":
            steps.append(
                Step(
                    action="cmd",
                    data=val.encode("utf-8"),
                    label=current_label,
                )
            )
            current_label = ""
        elif key == "flush":
            steps.append(
                Step(
                    action="flush",
                    timeout_ms=parse_duration_ms(val),
                    label=current_label,
                )
            )
            current_label = ""
        else:
            raise ValueError(f"Line {lineno}: unknown key: {key}")

    return settings, steps


# ---------------------------------------------------------------------------
# Structured TOML-based proto scripts
# ---------------------------------------------------------------------------


@dataclass
class TestCase:
    """A single send/expect test from a structured proto script.

    Attributes:
        index: 1-based test number.
        name: Human-readable test name.
        setup: Commands to run before send (e.g. ``["echo off"]``).
        teardown: Commands to run after send/expect.
        send_data: Parsed bytes to transmit.
        send_raw: Original send string from script (for display).
        expect_data: Expected response bytes.
        expect_mask: Wildcard mask (0xFF=match, 0x00=any).
        expect_raw: Original expect string from script (for display).
        binary: True if send value is hex (not quoted text).
        timeout_ms: Per-test timeout override.
        viz: Visualizer name that must be displayed for this test.
        send_fmt: Inline format spec for TX data (e.g. ``"Slave:H1 Func:H2"``).
        expect_fmt: Inline format spec for RX data.
    """

    index: int
    name: str
    setup: list[str] = field(default_factory=list)
    teardown: list[str] = field(default_factory=list)
    send_data: bytes = b""
    send_raw: str = ""
    expect_data: bytes = b""
    expect_mask: bytes = b""
    expect_raw: str = ""
    binary: bool = False
    timeout_ms: int = 1000
    viz: str = ""
    send_fmt: str = ""
    expect_fmt: str = ""


@dataclass
class ProtoScript:
    """Parsed structured proto script.

    Attributes:
        name: Script display name.
        frame_gap_ms: Silence gap for frame detection.
        timeout_ms: Default expect timeout.
        strip_ansi: Strip ANSI escapes from responses.
        quiet: Suppress setup/teardown output.
        setup: List of command strings to run before tests.
        teardown: List of command strings to run after tests.
        tests: Ordered list of test cases.
        viz: Allowed visualizer names (empty = all available).
        send_fmt: Default inline format spec for TX data.
        expect_fmt: Default inline format spec for RX data.
    """

    name: str = ""
    frame_gap_ms: int = 50
    timeout_ms: int = 1000
    strip_ansi: bool = False
    quiet: bool = False
    setup: list[str] = field(default_factory=list)
    teardown: list[str] = field(default_factory=list)
    tests: list[TestCase] = field(default_factory=list)
    viz: list[str] = field(default_factory=list)
    send_fmt: str = ""
    expect_fmt: str = ""
    json_file: str = ""


def _toml_bool(doc: dict, key: str) -> bool:
    """A top-level TOML boolean: absent is False; anything else is refused by name.

    The file format's own boolean is type-checked, never parsed from text
    (bool-one-vocabulary): ``strip_ansi = "false"`` is a mistake, not off.
    """
    value = doc.get(key, False)
    if not isinstance(value, bool):
        raise ValueError(f"{key}: expected true or false, got {value!r}")
    return value


def parse_toml_script(text: str) -> ProtoScript:
    """Parse a TOML-format ``.pro`` script into a ``ProtoScript``.

    Args:
        text: TOML file content.

    Returns:
        Parsed ProtoScript with settings and test cases.

    Raises:
        ValueError: If the script is missing required fields or has
            invalid data.
    """
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"TOML parse error: {e}") from e

    if "test" not in doc:
        raise ValueError("TOML script must contain at least one [[test]] section")

    # Parse settings
    default_timeout = 1000
    frame_gap_ms = 50
    if "timeout" in doc:
        default_timeout = parse_duration_ms(str(doc["timeout"]))
    if "frame_gap" in doc:
        frame_gap_ms = parse_duration_ms(str(doc["frame_gap"]))

    script = ProtoScript(
        name=doc.get("name", ""),
        frame_gap_ms=frame_gap_ms,
        timeout_ms=default_timeout,
        strip_ansi=_toml_bool(doc, "strip_ansi"),
        quiet=_toml_bool(doc, "quiet"),
        setup=doc.get("setup", []),
        teardown=doc.get("teardown", []),
        viz=doc.get("viz", []),
        send_fmt=doc.get("send_fmt", ""),
        expect_fmt=doc.get("expect_fmt", ""),
        json_file=doc.get("json_file", ""),
    )
    _check_fmt(script.send_fmt, "send_fmt")
    _check_fmt(script.expect_fmt, "expect_fmt")

    # Parse test cases
    for i, entry in enumerate(doc["test"], 1):
        if "send" not in entry:
            raise ValueError(f"Test {i}: missing 'send' field")
        if "expect" not in entry:
            raise ValueError(f"Test {i}: missing 'expect' field")

        send_raw = entry["send"]
        expect_raw = entry["expect"]
        send_data = parse_data(send_raw)
        expect_data, expect_mask = parse_pattern(expect_raw)
        is_binary = not send_raw.strip().startswith('"')

        timeout = default_timeout
        if "timeout" in entry:
            timeout = parse_duration_ms(str(entry["timeout"]))

        test_setup: list[str] = entry.get("setup", [])
        test_teardown: list[str] = entry.get("teardown", [])

        send_fmt = entry.get("send_fmt", script.send_fmt)
        expect_fmt = entry.get("expect_fmt", script.expect_fmt)
        _check_fmt(send_fmt, f"Test {i}: send_fmt")
        _check_fmt(expect_fmt, f"Test {i}: expect_fmt")

        script.tests.append(
            TestCase(
                index=i,
                name=entry.get("name", f"Test {i}"),
                setup=test_setup,
                teardown=test_teardown,
                send_data=send_data,
                send_raw=send_raw,
                expect_data=expect_data,
                expect_mask=expect_mask,
                expect_raw=expect_raw,
                binary=is_binary,
                timeout_ms=timeout,
                viz=entry.get("viz", ""),
                send_fmt=send_fmt,
                expect_fmt=expect_fmt,
            )
        )

    return script


def _check_fmt(spec: str, where: str) -> None:
    """Refuse a bad ``*_fmt`` spec at load, where the file is named.

    The only other place a ``.pro`` spec is parsed is the debug screen's
    render path, which has no guard; a refusal there is a crash.

    Raises:
        ValueError: The spec does not parse, prefixed with ``where``.
    """
    if not spec:
        return
    try:
        parse_format_spec(extract_fmt_title(spec)[1])
    except ValueError as e:
        raise ValueError(f"{where}: {e}") from None


def load_proto_script(
    text: str,
) -> tuple[Literal["toml"], ProtoScript] | tuple[Literal["flat"], tuple[dict, list[Step]]]:
    """Auto-detect script format and parse accordingly.

    Text that parses as non-empty TOML is a TOML script, and its own
    parser's errors (a missing ``[[test]]``, a test without ``send``)
    are the ones reported.  Anything else -- a TOML decode error, which
    every flat directive line is, or a file of comments and blank lines
    -- is parsed as the flat ``.pro`` format.  (The fallback once
    swallowed every ``ValueError`` from the TOML parser too, so a TOML
    script with a validation error was reported as a flat-format syntax
    error on line 1.)  The returned tuple is a discriminated union on
    the first element, so callers can narrow the second element by
    branching on ``fmt``::

        fmt, parsed = load_proto_script(text)
        if fmt == "toml":
            ...  # parsed is ProtoScript here
        else:
            settings, steps = parsed  # tuple[dict, list[Step]]

    Args:
        text: File content.

    Returns:
        ``("toml", ProtoScript)`` or ``("flat", (settings, steps))``.

    Raises:
        ValueError: From whichever parser the text belongs to.
    """
    try:
        doc = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return ("flat", parse_proto_script(text))
    if doc:
        return ("toml", parse_toml_script(text))
    return ("flat", parse_proto_script(text))


def script_name(path: Path) -> str:
    """The ``name`` a ``.pro`` file declares, in either format; ``""`` if none.

    What the Proto picker and ``/proto.list`` show beside the file name,
    as the Run picker and ``/run.list`` show a ``.run`` docstring.  Read
    through ``load_proto_script``, so it is the name ``/proto.run``
    prints.  The one reader of a file in this otherwise pure module: a
    listing hands it paths.  A file that does not read or parse has no
    name rather than an error, since a listing must still show it.
    """
    try:
        _, parsed = load_proto_script(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        return ""
    name = parsed.name if isinstance(parsed, ProtoScript) else parsed[0].get("name", "")
    return str(name)


def diff_bytes(expected: bytes, actual: bytes, mask: bytes) -> list[str]:
    """Compare expected and actual bytes with mask, returning per-byte status.

    Only compares up to ``len(expected)`` bytes. Extra bytes in actual
    are not included in the diff list - use ``overflow_count()`` to
    detect overflow.

    Args:
        expected: Expected byte pattern.
        actual: Actual received bytes.
        mask: Wildcard mask (0xFF=must match, 0x00=any).

    Returns:
        List of status strings, one per byte position up to
        ``len(expected)``: ``"match"``, ``"wildcard"``, ``"mismatch"``,
        ``"missing"`` (actual shorter than expected).
    """
    result: list[str] = []
    for i in range(len(expected)):
        if i >= len(actual):
            result.append("missing")
        elif i < len(mask) and mask[i] == 0x00:
            result.append("wildcard")
        elif expected[i] == actual[i]:
            result.append("match")
        else:
            result.append("mismatch")
    return result


def overflow_count(expected: bytes, actual: bytes) -> int:
    """Return the number of extra bytes in actual beyond expected length.

    Args:
        expected: Expected byte pattern.
        actual: Actual received bytes.

    Returns:
        Number of overflow bytes (0 if actual <= expected length).
    """
    return max(0, len(actual) - len(expected))


# Rich markup styles for diff coloring in visualizers
DIFF_STYLES: dict[str, str] = {
    "match": "bold bright_green",
    "wildcard": "dim",
    "mismatch": "bold red",
    "extra": "bold red",
    "missing": "bold red",
    "mixed": "",  # per-byte markup embedded in value string
}


def format_diff_markup(
    actual: bytes,
    expected: bytes,
    mask: bytes,
    token_fn: Callable[[int], str],
    missing_token: str,
) -> str:
    """Build Rich-markup diff string for a visualizer.

    Shared helper used by built-in hex and text visualizers.
    Each byte is styled according to its diff status. If actual
    has more bytes than expected, appends ``OVR+N`` in yellow.

    Args:
        actual: Actual received bytes.
        expected: Expected bytes for comparison.
        mask: Wildcard mask (0x00 = wildcard position).
        token_fn: Callable that formats a single byte value to a display token.
        missing_token: Token string to show for missing bytes.

    Returns:
        Rich-markup string with per-byte diff colors.
    """
    statuses = diff_bytes(expected, actual, mask)
    parts: list[str] = []
    for i, status in enumerate(statuses):
        style = DIFF_STYLES.get(status, "")
        token = missing_token if status == "missing" else token_fn(actual[i])
        parts.append(f"[{style}]{escape_markup(token)}[/]")
    result = "".join(parts)
    # Strip trailing space inside the last markup tag
    if result.endswith(" [/]"):
        result = result[:-4] + "[/]"
    # Append overflow indicator if actual has extra bytes
    ovr = overflow_count(expected, actual)
    if ovr > 0:
        result += f" [bold yellow]OVR+{ovr:d}[/]"
    return result


# ---------------------------------------------------------------------------
# Format spec language - column-based packet visualization
# ---------------------------------------------------------------------------


@dataclass
class ColumnSpec:
    """Parsed column specification from a format spec string.

    Attributes:
        name: Column header label.
        type_code: Type code (``"H"``, ``"U"``, ``"I"``, ``"S"``, ``"F"``,
            ``"B"``, ``"_"``, or a CRC algorithm name like ``"crc16m"``).
        byte_indices: 0-based byte indices in the specified order.
            For ascending ranges the first index is MSB (big-endian).
            Empty for a word-relative ``B.<bits>`` column until
            :func:`resolve_word_columns` binds it to a register word.
        bit: Bit index or range for ``B`` type, or None.
            Single bit: ``int``. Multi-byte range: ``(start, end)`` tuple.
        wildcard: True if the spec ends with ``-*`` (variable length).
        crc_algo: CRC algorithm name (without ``_le``/``_be`` suffix), or None.
        crc_little_endian: User's explicit byte-order intent.  ``True``
            for an ``_le`` suffix, ``False`` for ``_be``, ``None`` when
            no suffix was given (the writer then derives the natural
            wire order from the algorithm's ``refout``).
        crc_data_range: Explicit ``(start, end)`` 0-based inclusive range
            for CRC computation, or None for auto-range.
    """

    name: str
    type_code: str
    byte_indices: list[int] = field(default_factory=list)
    bit: int | tuple[int, int] | None = None
    wildcard: bool = False
    crc_algo: str | None = None
    crc_little_endian: bool | None = None
    crc_data_range: tuple[int, int] | None = None


# Regex for parsing a single byte reference like "1", "12"
_BYTE_NUM = re.compile(r"\d+")

# Regex for CRC spec: algorithm_endian(data_range) or algorithm_endian
# Algo names may contain hyphens (e.g. "crc16-modbus", "crc16-ccitt-false").
# The _le/_be suffix uses underscore, so hyphens are unambiguous.
_CRC_SPEC = re.compile(
    r"(?P<algo>[\w-]+?)(?:_(?P<endian>le|be))?" r"(?:\((?P<range>\d+-\d+)\))?" r"$"
)


def _byte_index(text: str) -> int:
    """A 1-based byte reference as a 0-based index.

    Refuses ``0``: the language is 1-based, and the C habit ``U0`` used
    to parse as Python's ``-1`` -- the LAST byte -- for every consumer,
    including :func:`inject_column_value`, which writes.

    Raises:
        ValueError: Not a number, or ``0``.
    """
    if not text.isdigit():
        raise ValueError(f"Invalid byte index: {text!r}")
    if int(text) == 0:
        raise ValueError("Invalid byte index: 0 (bytes are numbered from 1)")
    return int(text) - 1


def _parse_byte_refs(text: str) -> tuple[list[int], bool]:
    """Parse byte index references from a type spec body.

    Handles single bytes (``"1"``, ``"12"``, ``"123"``), ascending
    ranges (``"3-4"``), descending ranges (``"4-1"``), and wildcards
    (``"7-*"``).

    All indices are converted from 1-based (user-facing) to 0-based.

    Args:
        text: The byte reference portion of a column spec.

    Returns:
        Tuple of (0-based byte indices, is_wildcard).

    Raises:
        ValueError: A byte reference of ``0``, or a range end that is
            not a number.
    """
    # Wildcard: "7-*" or "1-*"
    if text.endswith("-*"):
        return [_byte_index(text[:-2])], True

    # Range: "3-4" or "4-1"
    if "-" in text:
        start_text, end_text = text.split("-", 1)
        start = _byte_index(start_text)
        end = _byte_index(end_text)
        if start <= end:
            indices = list(range(start, end + 1))
        else:
            indices = list(range(start, end - 1, -1))
        return indices, False

    # A number is a byte: "12" is byte 12 and "123" is byte 123.  (An
    # undocumented heuristic once read three or more digits without a 0
    # as one byte each -- "123" as bytes 1, 2, 3 but "100" as byte 100 --
    # so a frame past 99 bytes could not address bytes 111-199.)
    if text.isdigit():
        return [_byte_index(text)], False

    return [], False


def _parse_crc_spec(type_body: str) -> ColumnSpec:
    """Parse a CRC type specification.

    Formats:
    - ``crc16-modbus`` - algorithm only; uses the algorithm's natural
      wire order (low byte first for ``refout=True`` algorithms like
      Modbus / USB / CRC-32, high byte first for ``refout=False`` like
      XMODEM / CCITT-FALSE).
    - ``crc16-modbus_le`` - explicit little-endian (low byte first).
      Redundant on Modbus-style algorithms but accepted for clarity;
      overrides the default on ``refout=False`` algorithms.
    - ``crc16-modbus_be`` - explicit big-endian (high byte first).
      Use when a protocol wires the CRC opposite to the algorithm's
      natural order.
    - ``crc16-modbus(1-6)`` - with explicit data range.
    - ``crc8`` - no endianness needed for 1-byte CRC.

    Args:
        type_body: Everything after ``Name:`` in the column spec.

    Returns:
        ColumnSpec configured for CRC verification.
    """
    m = _CRC_SPEC.match(type_body)
    if not m:
        return ColumnSpec(name="", type_code="crc", crc_algo=type_body)

    algo = m.group("algo")
    endian = m.group("endian")
    data_range_str = m.group("range")

    # Explicit ``_le`` / ``_be`` sets the bool; no suffix leaves it None
    # so the writer can derive the natural wire order from the algorithm's
    # ``refout`` (the right answer for ~95% of protocols).
    if endian == "le":
        little_endian: bool | None = True
    elif endian == "be":
        little_endian = False
    else:
        little_endian = None

    data_range: tuple[int, int] | None = None
    if data_range_str:
        parts = data_range_str.split("-")
        data_range = (int(parts[0]) - 1, int(parts[1]) - 1)

    return ColumnSpec(
        name="",
        type_code="crc",
        crc_algo=algo,
        crc_little_endian=little_endian,
        crc_data_range=data_range,
    )


def extract_fmt_title(spec: str) -> tuple[str, str]:
    """Extract a ``Title:Name`` prefix from a format spec string.

    If the first token is ``Title:SomeName``, returns the title (with
    underscores replaced by spaces) and the remaining spec. Otherwise
    returns an empty title and the original spec.

    Args:
        spec: Format spec string, possibly starting with ``Title:Name``.

    Returns:
        Tuple of (title, remaining_spec).
    """
    tokens = spec.split()
    if tokens and tokens[0].startswith("Title:"):
        title = tokens[0][6:].replace("_", " ")
        return title, " ".join(tokens[1:])
    return "", spec


def parse_format_spec(spec: str, *, word: bool = False) -> list[ColumnSpec]:
    """Parse a format spec string into column definitions.

    Format: space-separated ``Name:TypeBytesRefs`` tokens.
    See plan for full syntax documentation.

    Args:
        spec: Format spec string, e.g.
            ``"Slave:H1 Func:H2 Addr:U3-4 CRC:crc16-modbus_le"``.
        word: True when the spec describes a register word, so a
            ``B.<bits>`` field is allowed (bind it with
            :func:`resolve_word_columns`).  A packet spec (the default)
            refuses one here, where the user typed it, rather than in
            the decode -- which for a capture runs on the reader path.

    Returns:
        List of ColumnSpec, one per column.

    Raises:
        ValueError: A malformed token, or a ``B.<bits>`` field in a
            packet spec.
    """
    columns: list[ColumnSpec] = []
    for token in spec.split():
        colon = token.find(":")
        if colon < 1 or colon == len(token) - 1:
            raise ValueError(f"Invalid column: {token} (expected Name:Type)")
        name = token[:colon]
        type_body = token[colon + 1 :]

        # Bit field: B/b prefix with dot separator
        #   B1.3 - single bit, display as integer
        #   B1-2.7-9 - multi-byte bit range, display as integer
        #   b1-2.0-7 - same but display as binary string (0-7 = MSB first)
        #   b1-2.7-0 - binary string (7-0 = LSB first)
        #   B.15 - no byte range: a bit of the enclosing REGISTER WORD.
        #          The reader binds it with resolve_word_columns (the
        #          symbol's size, the device's byte order); a packet has
        #          no word, so only word=True accepts it (and the
        #          primitives refuse one nobody bound).
        if type_body[0] in BIT_CODES and "." in type_body:
            type_code = type_body[0]
            byte_part, bit_part = type_body[1:].split(".", 1)
            byte_indices = [] if byte_part == "" else _parse_byte_refs(byte_part)[0]
            if "-" in bit_part:
                bit_parts = bit_part.split("-", 1)
                bit = (int(bit_parts[0]), int(bit_parts[1]))
            else:
                bit = int(bit_part)
            column = ColumnSpec(
                name=name,
                type_code=type_code,
                byte_indices=byte_indices,
                bit=bit,
            )
            if not word:
                _require_bytes(column)
            columns.append(column)
            continue

        # Byte types: H, h, U, I, S, F, _ (padding) -- see type_codes.TYPE_CODES
        if type_body[0] in BYTE_CODES:
            type_code = type_body[0]
            refs_str = type_body[1:]
            byte_indices, wildcard = _parse_byte_refs(refs_str)
            columns.append(
                ColumnSpec(
                    name=name,
                    type_code=type_code,
                    byte_indices=byte_indices,
                    wildcard=wildcard,
                )
            )
            continue

        # CRC: starts with known CRC prefix or contains _le/_be
        if (
            "_le" in type_body
            or "_be" in type_body
            or (not type_body[0].isupper() and type_body[0].isalpha())
        ):
            col = _parse_crc_spec(type_body)
            col.name = name
            columns.append(col)
            continue

        # Unknown - treat as hex
        byte_indices, wildcard = _parse_byte_refs(type_body)
        columns.append(
            ColumnSpec(
                name=name,
                type_code="H",
                byte_indices=byte_indices,
                wildcard=wildcard,
            )
        )

    return columns


def resolve_word_columns(
    columns: list[ColumnSpec],
    size: int,
    endian: str,
) -> list[ColumnSpec]:
    """Bind word-relative bit columns (``NAME:B.<bits>``) to a register word.

    A ``B`` column written without a byte range names bits of the word
    the spec describes, not bytes of a packet, so the word's width and
    byte order come from the reader -- the symbol's size and the device's
    endian -- instead of being spelled per field.  A column that carries
    its own byte range is returned as it is: the explicit packet form
    stays valid and wins.

    Args:
        columns: Parsed columns (from :func:`parse_format_spec`).
        size: The register's width in bytes.
        endian: ``"le"`` or ``"be"``, the device's byte order.

    Returns:
        A new list; a word-relative column becomes a copy whose
        ``byte_indices`` combine to the word the core sees.

    Raises:
        ValueError: A word-relative field names a bit outside the word.
    """
    word = list(range(size - 1, -1, -1)) if endian == "le" else list(range(size))
    resolved: list[ColumnSpec] = []
    for column in columns:
        if column.type_code not in ("B", "b") or column.byte_indices:
            resolved.append(column)
            continue
        low, width = _bit_slice(column)
        if low + width > size * 8:
            raise ValueError(f"Invalid bit: {column.name} (the word is {size * 8} bits)")
        resolved.append(
            ColumnSpec(
                name=column.name, type_code=column.type_code, byte_indices=word, bit=column.bit
            )
        )
    return resolved


def _resolve_wildcards(
    columns: list[ColumnSpec],
    data_len: int,
) -> list[ColumnSpec]:
    """Resolve wildcard columns and CRC byte positions for a given data length.

    Wildcards expand to cover all remaining bytes (minus any trailing CRC).
    CRC columns get their byte_indices set based on the plugin WIDTH.

    Args:
        columns: Parsed column specs (may contain wildcards and CRCs).
        data_len: Length of the actual data bytes.

    Returns:
        New list of ColumnSpec with wildcards and CRCs resolved.
    """
    registry = get_crc_registry()

    # Calculate total CRC bytes at end of packet
    crc_width = 0
    for column in columns:
        if column.crc_algo and column.crc_algo in registry:
            crc_width = registry[column.crc_algo].width
            break

    resolved: list[ColumnSpec] = []
    for column in columns:
        if column.wildcard:
            # Expand wildcard: start_index to (data_len - crc_width - 1)
            start = column.byte_indices[0] if column.byte_indices else 0
            end = data_len - crc_width
            new_col = ColumnSpec(
                name=column.name,
                type_code=column.type_code,
                byte_indices=list(range(start, end)),
                wildcard=False,
            )
            resolved.append(new_col)
        elif column.crc_algo:
            # CRC: bytes are at the end of the packet
            algo = registry.get(column.crc_algo)
            if algo:
                width = algo.width
                crc_start = data_len - width
                if crc_start < 0:
                    # No room for the CRC: point past the data so the
                    # column renders as missing instead of wrapping
                    # around to the packet's first bytes.
                    crc_start = data_len
                indices = list(range(crc_start, crc_start + width))
                # Resolve byte order: an explicit ``_le`` / ``_be`` wins;
                # otherwise use the algorithm's natural wire order
                # (refout=True -> low byte first on the wire).
                le = (
                    column.crc_little_endian
                    if column.crc_little_endian is not None
                    else algo.refout
                )
                if le:
                    indices = list(reversed(indices))
                new_col = ColumnSpec(
                    name=column.name,
                    type_code="crc",
                    byte_indices=indices,
                    crc_algo=column.crc_algo,
                    crc_little_endian=column.crc_little_endian,
                    crc_data_range=column.crc_data_range,
                )
                resolved.append(new_col)
            else:
                resolved.append(column)
        else:
            resolved.append(column)
    return resolved


def _format_column_value(
    data: bytes,
    col: ColumnSpec,
) -> str:
    """Format a single column's value from raw data bytes.

    Args:
        data: Full packet bytes.
        col: Resolved column specification.

    Returns:
        Formatted string value for this column, or ``"?"`` when the
        column reaches past the data.
    """
    indices = col.byte_indices
    is_bit_field = col.type_code in ("B", "b") and col.bit is not None
    if is_bit_field:
        _require_bytes(col)

    # Data shorter than the spec: a column that reaches past it is
    # missing.  Zero-padding it rendered plausible numbers (``U3-4`` on
    # three bytes read ``512``) that nothing marked as invented.
    if any(not 0 <= index < len(data) for index in indices):
        return "?"

    # Bit field - B (integer) or b (binary string)
    if is_bit_field:
        if isinstance(col.bit, tuple):
            # Multi-byte bit range: assemble value from byte indices,
            # extract bit range. Byte order follows index order.
            combined = int.from_bytes(bytes(data[index] for index in indices), "big")
            start_bit, end_bit = col.bit
            if start_bit <= end_bit:
                low = start_bit
                width = end_bit - start_bit + 1
            else:
                low = end_bit
                width = start_bit - end_bit + 1
            value = (combined >> low) & ((1 << width) - 1)
            if col.type_code == "b":
                bits = format(value, f"0{width}b")
                # Ascending range (0-7) = MSB first (conventional),
                # descending range (7-0) = reversed
                if start_bit > end_bit:
                    bits = bits[::-1]
                return bits
            return str(value)
        # Single bit: combine ALL referenced bytes (index order = byte
        # order), exactly like the range branch above -- reading only the
        # first byte rendered every multi-byte single-bit field (B4-1.15,
        # the register idiom) as its top byte's bit instead.
        combined = int.from_bytes(bytes(data[index] for index in indices), "big")
        bit_val = (combined >> col.bit) & 1
        return str(bit_val)

    # Gather bytes in specified order
    raw = bytearray(data[index] for index in indices)

    if not raw:
        return ""

    # CRC - show hex value
    if col.type_code == "crc":
        registry = get_crc_registry()
        algo = registry.get(col.crc_algo or "")
        if algo:
            # Format the CRC value from packet bytes
            val = int.from_bytes(raw, "big")
            width = algo.width
            return f"{val:0{width * 2}X}"
        return raw.hex().upper()

    # Hex: H = combined (0A2B), h = spaced per-byte (0A 2B)
    if col.type_code == "H":
        return (
            "".join(f"{byte:02X}" for byte in raw)
            if len(raw) > 1
            else (f"{raw[0]:02X}" if raw else "")
        )
    if col.type_code == "h":
        return " ".join(f"{byte:02X}" for byte in raw)

    # Unsigned decimal
    if col.type_code == "U":
        val = int.from_bytes(raw, "big")
        return str(val)

    # Signed decimal (always show +/- sign)
    if col.type_code == "I":
        val = int.from_bytes(raw, "big", signed=True)
        return f"{val:+d}"

    # ASCII string
    if col.type_code == "S":
        return "".join(chr(byte) if 32 <= byte < 127 else "." for byte in raw)

    # Float
    if col.type_code == "F":
        if len(raw) == 4:
            val = struct.unpack(">f", bytes(raw))[0]
            return f"{val:.4g}"
        elif len(raw) == 8:
            val = struct.unpack(">d", bytes(raw))[0]
            return f"{val:.6g}"
        return raw.hex().upper()

    return raw.hex().upper()


def _require_bytes(col: ColumnSpec) -> None:
    """Refuse a word-relative column (``B.<bits>``) nobody bound to a word."""
    if not col.byte_indices:
        raise ValueError(f"Field {col.name} has no byte range (B.<bits> needs a register word)")


def _bit_slice(col: ColumnSpec) -> tuple[int, int]:
    """``(low bit, width)`` of a ``B``/``b`` column, LSB0 over the combined value."""
    if isinstance(col.bit, tuple):
        start_bit, end_bit = col.bit
        low = min(start_bit, end_bit)
        return low, abs(start_bit - end_bit) + 1
    return int(col.bit or 0), 1


def extract_column_value(data: bytes, col: ColumnSpec) -> int:
    """The integer value of a ``B`` bit-field column.

    The decode twin of :func:`inject_column_value`, sharing
    ``_format_column_value``'s semantics: bytes are combined in the
    SPEC's index order (byte order in the spec IS the byte order in the
    data), and the bit indices are LSB0 over that combined value.

    Args:
        data: The bytes the spec's 1-based byte refs index into.
        col: A parsed ``B``/``b`` column.

    Returns:
        The field value.

    Raises:
        ValueError: Not a bit-field column, or the refs run past ``data``.
    """
    if col.type_code not in ("B", "b") or col.bit is None:
        raise ValueError(f"Not a bit field: {col.name} ({col.type_code})")
    _require_bytes(col)
    if any(index >= len(data) for index in col.byte_indices):
        raise ValueError(f"Field {col.name} runs past {len(data)} bytes")
    combined = int.from_bytes(bytes(data[index] for index in col.byte_indices), "big")
    low, width = _bit_slice(col)
    return (combined >> low) & ((1 << width) - 1)


def column_value(data: bytes, col: ColumnSpec) -> int | float | str | None:
    """A column's value with its JSON type -- the ``data=`` twin of its cell.

    ``U``/``I`` give an int, ``F`` a float, ``S`` its text (rendered as the
    cell is), ``B``/``b`` the field's int, anything else its bytes as
    uppercase hex.  Bytes combine in the spec's index order, as everywhere.

    Args:
        data: The bytes the spec's byte refs index into.
        col: A parsed column with a byte range.

    Returns:
        The value, or None when the column reaches past ``data`` (where
        the rendered cell is ``?``).
    """
    indices = col.byte_indices
    if not indices or any(not 0 <= index < len(data) for index in indices):
        return None
    if col.type_code in ("B", "b") and col.bit is not None:
        return extract_column_value(data, col)
    raw = bytes(data[index] for index in indices)
    if col.type_code in ("U", "I"):
        return int.from_bytes(raw, "big", signed=col.type_code == "I")
    if col.type_code == "F" and len(raw) in (4, 8):
        return struct.unpack(">f" if len(raw) == 4 else ">d", raw)[0]
    if col.type_code == "S":
        return "".join(chr(byte) if 32 <= byte < 127 else "." for byte in raw)
    return raw.hex().upper()


def inject_column_value(data: bytes, col: ColumnSpec, value: int) -> bytes:
    """Set a ``B`` bit-field column's value, returning the new bytes.

    The encode twin of :func:`extract_column_value` -- the one primitive
    the format-spec language lacked (every existing consumer decodes).
    Used by the memory typed-view layer to write a named register field;
    a future ``.pro`` send side inherits it.

    Args:
        data: The current bytes.
        col: A parsed ``B``/``b`` column.
        value: The field value to inject.

    Returns:
        A new bytes object with only the field's bits changed.

    Raises:
        ValueError: Not a bit-field column, refs out of range, or
            ``value`` does not fit the field.
    """
    if col.type_code not in ("B", "b") or col.bit is None:
        raise ValueError(f"Not a bit field: {col.name} ({col.type_code})")
    _require_bytes(col)
    if any(index >= len(data) for index in col.byte_indices):
        raise ValueError(f"Field {col.name} runs past {len(data)} bytes")
    low, width = _bit_slice(col)
    if not 0 <= value < (1 << width):
        raise ValueError(
            f"Invalid value: {value} ({col.name} is {width} bit{'s' if width != 1 else ''})"
        )
    combined = int.from_bytes(bytes(data[index] for index in col.byte_indices), "big")
    combined &= ~(((1 << width) - 1) << low)
    combined |= value << low
    field_bytes = combined.to_bytes(len(col.byte_indices), "big")
    out = bytearray(data)
    for position, index in enumerate(col.byte_indices):
        out[index] = field_bytes[position]
    return bytes(out)


def apply_format(
    data: bytes,
    columns: list[ColumnSpec],
) -> tuple[list[str], list[str]]:
    """Apply column specs to data bytes, returning headers and values.

    Resolves wildcards and CRC positions based on actual data length.

    Args:
        data: Raw packet bytes.
        columns: Parsed column specs (from ``parse_format_spec``).

    Returns:
        Tuple of (headers, values) - parallel lists of strings.
    """
    resolved = _resolve_wildcards(columns, len(data))
    headers: list[str] = []
    values: list[str] = []
    for col in resolved:
        if col.type_code == "_":
            continue  # padding - accounted for but not displayed
        headers.append(col.name)
        values.append(_format_column_value(data, col))
    return headers, values


def _crc_status(actual: bytes, expected: bytes, mask: bytes, col: ColumnSpec) -> str:
    """Verify a resolved CRC column of ``actual``.

    ``match`` when the CRC computed over the data range equals the one
    the packet carries -- and, where the expect pattern spells the CRC
    bytes out rather than wildcarding them, equals those too.  The data
    range is every byte before the CRC unless the spec gave one
    (``crc16-modbus(2-7)``, 1-based inclusive).  Comparing the raw bytes
    instead (the old rule) called a valid CRC against ``** **`` a
    mismatch and an invalid one against its own literal a match.

    Args:
        actual: Actual received bytes.
        expected: Expected bytes for comparison.
        mask: Wildcard mask (0xFF=must match, 0x00=any).
        col: A CRC column resolved by ``_resolve_wildcards``.

    Returns:
        ``"match"``, ``"mismatch"``, or ``"missing"`` (``actual`` is too
        short for the CRC or its data range).
    """
    algo = get_crc_registry().get(col.crc_algo or "")
    if algo is None or not col.byte_indices:
        return "mismatch"
    if any(index >= len(actual) for index in col.byte_indices):
        return "missing"
    if col.crc_data_range is not None:
        start, end = col.crc_data_range
        if end >= len(actual):
            return "missing"
        payload = actual[start : end + 1]
    else:
        payload = actual[: min(col.byte_indices)]
    carried = int.from_bytes(bytes(actual[index] for index in col.byte_indices), "big")
    if algo.compute(payload) != carried:
        return "mismatch"
    spelled_out = all(index < len(mask) and mask[index] == 0xFF for index in col.byte_indices)
    if spelled_out and any(
        index >= len(expected) or expected[index] != actual[index] for index in col.byte_indices
    ):
        return "mismatch"
    return "match"


def diff_columns(
    actual: bytes,
    expected: bytes,
    mask: bytes,
    columns: list[ColumnSpec],
) -> tuple[list[str], list[str], list[str], list[str]]:
    """Compare actual vs expected using column specs.

    A column's status comes from its decoded value: ``"mismatch"`` when
    the value differs once every wildcarded byte is taken from
    ``expected`` (so a mask covers part of a multi-byte column, not just
    all of it), ``"wildcard"`` when every byte is masked, ``"missing"``
    when ``actual`` is too short for it (its value then reads ``?``),
    ``"extra"`` when ``expected`` is.

    A CRC column is verified, not compared: see :func:`_crc_status`.

    Args:
        actual: Actual received bytes.
        expected: Expected bytes for comparison.
        mask: Wildcard mask (0xFF=must match, 0x00=any).
        columns: Parsed column specs (from ``parse_format_spec``).

    Returns:
        Tuple of (headers, expected_values, actual_values, statuses).
        Status per column: ``"match"``, ``"mismatch"``, ``"wildcard"``,
        ``"missing"``, ``"extra"``, or ``"mixed"`` (per-byte ``h``
        markup).
    """
    # Resolve wildcards using expected length (for consistent column count)
    resolved = _resolve_wildcards(columns, len(expected))

    headers: list[str] = []
    exp_values: list[str] = []
    act_values: list[str] = []
    statuses: list[str] = []

    for col in resolved:
        if col.type_code == "_":
            continue  # padding - accounted for but not displayed
        headers.append(col.name)
        exp_values.append(_format_column_value(expected, col))
        act_values.append(_format_column_value(actual, col))

        # Determine per-column status
        if col.type_code == "crc" and col.crc_algo:
            statuses.append(_crc_status(actual, expected, mask, col))
        elif col.type_code == "h" and len(col.byte_indices) > 1:
            # Per-byte hex: build Rich markup with per-byte coloring
            parts: list[str] = []
            has_mismatch = False
            for byte_index in col.byte_indices:
                if byte_index >= len(actual):
                    parts.append(f"[{DIFF_STYLES['missing']}]--[/]")
                    has_mismatch = True
                elif byte_index >= len(expected):
                    parts.append(f"[{DIFF_STYLES['extra']}]{actual[byte_index]:02X}[/]")
                    has_mismatch = True
                elif byte_index < len(mask) and mask[byte_index] == 0x00:
                    parts.append(f"[{DIFF_STYLES['wildcard']}]{actual[byte_index]:02X}[/]")
                elif actual[byte_index] != expected[byte_index]:
                    parts.append(f"[{DIFF_STYLES['mismatch']}]{actual[byte_index]:02X}[/]")
                    has_mismatch = True
                else:
                    parts.append(f"[{DIFF_STYLES['match']}]{actual[byte_index]:02X}[/]")
            if has_mismatch:
                act_values[-1] = " ".join(parts)
                statuses.append("mixed")
            else:
                statuses.append("match")
        else:
            # Compare decoded values so that multi-byte columns
            # (H, U, bit fields sharing bytes) only show mismatch
            # when their formatted output actually differs.
            max_idx = max(col.byte_indices) if col.byte_indices else -1
            if max_idx >= len(actual):
                col_status = "missing"
            elif max_idx >= len(expected):
                col_status = "extra"
            elif all(
                byte_index >= len(mask) or mask[byte_index] == 0x00
                for byte_index in col.byte_indices
            ):
                col_status = "wildcard"
            else:
                # Honor the mask per byte: a wildcarded byte takes the
                # expected value, so only the bytes the pattern spells
                # out can make the decoded values differ.
                merged = bytearray(actual)
                for byte_index in col.byte_indices:
                    if byte_index < len(mask) and mask[byte_index] == 0x00:
                        merged[byte_index] = expected[byte_index]
                if _format_column_value(bytes(merged), col) != exp_values[-1]:
                    col_status = "mismatch"
                else:
                    col_status = "match"
            statuses.append(col_status)

    return headers, exp_values, act_values, statuses
