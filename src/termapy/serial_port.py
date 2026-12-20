"""Serial port I/O wrapper and reader data processor.

``SerialPort`` wraps a serial port with logging, frame reading, idle
detection, and queue draining; ``read_frame`` reads one reply by its
silence gap, the loop ``SerialPort.read_raw`` and the protocol runner
share; ``send_line`` sends one text line, ending, encoding and pacing it.
``SerialReader`` processes raw bytes into
display lines, handling encoding, line splitting, EOL markers, ANSI
partial-escape buffering, and clear-screen detection, plus the hex view's
rows of the bytes as received.

No Textual dependency - fully testable.
"""

from __future__ import annotations

import codecs
import queue
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from termapy.defaults import RX_NEWLINE_MODES, cfg_seconds, cfg_value
from termapy.markup import escape_markup

# How a write longer than this reaches the driver when the config's
# ``tx_chunking`` is on: in pieces this size, back to back.  Measured
# 2026-11-10 on an FT232R (docs/measurements/serial-throughput.md):
# 2 MB streams at 750000 to 2 Mbaud sent as 4 KB writes lost 20 to 120 lines
# a run, in every layer and in bare pyserial; sent as 192-byte writes they
# lost none in 27 runs, at 97 to 99.5% of the line rate.  192 is half the
# FT232R's 384-byte FIFO.  A pause between the pieces changed nothing, so
# there is none.
TX_CHUNK_BYTES = 192


# Reading a device: its bytes as hex for the hex view, and a reply ended by
# its silence gap.  They live here, not in the protocol package, so the
# serial layer loads none of it (registry serial-layer-imports-no-feature).


def format_hex(data: bytes) -> str:
    """Format bytes as a single-line hex string.

    Example: ``b'\\x01\\x03\\x00\\x0a'`` -> ``'01 03 00 0A'``.
    """
    return " ".join(f"{byte:02X}" for byte in data)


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


class _Writer(Protocol):
    """What ``send_line`` writes to: an open port, or a plugin's serial handle."""

    def write(self, data: bytes, /) -> object:
        """Write ``data`` as given."""


def send_line(port: _Writer, text: str, cfg: Mapping[str, Any]) -> None:
    """Send ``text`` as one device line: the line ending added, encoded, paced.

    The one way a text line goes out (registry ``tx-text-one-path``): a
    plugin reaches it as ``ctx.serial.send``, and the raw port send
    (``termapy PORT -e TEXT``) calls it with the open port.  Binary -- a
    transfer, the protocol subsystem's packets and setup lines,
    ``/term.raw`` -- goes straight to ``write`` and is never paced.

    Pacing is TeraTerm's transmit delay, both off by default: with
    ``tx_char_delay_ms`` each character is written on its own and
    followed by that wait, and ``tx_line_delay_ms`` waits after the line
    ending.  For a device that drops bytes arriving back to back.  The
    wait blocks the calling thread, a worker wherever a command runs.

    The whole line is encoded first, so a character the encoding cannot
    take fails the send before any of it goes out.

    Args:
        port: What the bytes are written to.
        text: The line without its ending (``""`` sends the ending alone).
        cfg: The config whose ``eol``, ``encoding``, ``tx_char_delay_ms``
            and ``tx_line_delay_ms`` apply.

    Raises:
        OSError: What ``port.write`` raises; pyserial's ``SerialException``
            is one.
        UnicodeError: The configured encoding cannot take the text.
        LookupError: The configured encoding does not exist.
    """
    line = text + cfg_value(cfg, "eol")
    encoding = cfg_value(cfg, "encoding")
    data = line.encode(encoding)
    char_delay_s = cfg_seconds(cfg, "tx_char_delay_ms")
    line_delay_s = cfg_seconds(cfg, "tx_line_delay_ms")
    if char_delay_s <= 0:
        port.write(data)
    else:
        # Incremental, so a multi-byte character goes out whole and a
        # stateful encoding writes its preamble once, not per character.
        encoder = codecs.getincrementalencoder(encoding)()
        for char in line:
            chunk = encoder.encode(char)
            if chunk:
                port.write(chunk)
                time.sleep(char_delay_s)
        tail = encoder.encode("", final=True)
        if tail:
            port.write(tail)
    if line_delay_s > 0:
        time.sleep(line_delay_s)


class SerialPort:
    """Serial port I/O wrapper.

    Owns a port object (real or fake) and a raw RX queue fed by the
    reader thread. Provides write, read, drain, and idle-wait operations
    with logging.

    Args:
        port: A ``serial.Serial`` or duck-typed equivalent (e.g. ``FakeSerial``).
        rx_queue: Queue fed by the background serial reader thread.  Bounded
            (``serial_engine.RX_QUEUE_MAX_CHUNKS``, oldest dropped when full),
            which is why every reader drains it first.
        log: Logging callback - log(direction, text). Direction is ">" for TX.
        encoding: Character encoding for decoding TX bytes for logging.
        tx_chunking: Asked at each write whether a long write goes to the
            driver in ``TX_CHUNK_BYTES`` pieces (the ``tx_chunking`` config
            key, read live so ``/cfg`` takes effect at once).  Omitted,
            every write goes whole.
    """

    def __init__(
        self,
        port: Any,
        rx_queue: queue.Queue[bytes],
        log: Callable[[str, str], None] | None = None,
        encoding: str = "utf-8",
        last_rx: Callable[[], float] | None = None,
        tx_chunking: Callable[[], bool] | None = None,
    ) -> None:
        self._port = port
        self._rx_queue = rx_queue
        self._log = log or (lambda _d, _t: None)
        self._encoding = encoding
        self._last_rx = last_rx
        self._tx_chunking = tx_chunking or (lambda: False)
        # The chunk that ended the last frame by arriving after its gap: the
        # next read_raw's first bytes (read_raw), gone at a drain.
        self._carry = b""

    @property
    def port(self) -> object:
        """The underlying serial port object."""
        return self._port

    @property
    def is_open(self) -> bool:
        """True if the port is open."""
        return getattr(self._port, "is_open", False)

    def write(self, data: bytes) -> None:
        """Write bytes to the serial port, then log them as TX.

        With ``tx_chunking`` on, a write longer than ``TX_CHUNK_BYTES``
        reaches the driver in pieces that size, one ``>`` line for the whole
        write (registry ``tx-chunked-writes``).  The line is written only
        once the write returns, so a failed write leaves no log line claiming
        bytes went out, and a piece that fails logs the pieces before it
        (registry ``tx-only-what-went-out``).

        Args:
            data: Bytes to send.
        """
        sent = 0
        try:
            if self._port:
                for piece in self._pieces(data):
                    self._port.write(piece)
                    sent += len(piece)
        except BaseException:
            if sent:
                self._log(">", self._tx_text(data[:sent]))
            raise
        self._log(">", self._tx_text(data))

    def _pieces(self, data: bytes) -> list[bytes]:
        """``data`` as the writes the driver gets: whole, or ``TX_CHUNK_BYTES`` at a time."""
        if not self._tx_chunking() or len(data) <= TX_CHUNK_BYTES:
            return [data]
        return [
            data[offset : offset + TX_CHUNK_BYTES] for offset in range(0, len(data), TX_CHUNK_BYTES)
        ]

    def _tx_text(self, data: bytes) -> str:
        """The ``>`` line for ``data``: its text, or its hex when the encoding cannot read it."""
        try:
            return data.decode(self._encoding).rstrip("\r\n")
        except (UnicodeDecodeError, LookupError):
            return data.hex(" ").upper()

    def read_raw(self, timeout_ms: int = 1000, frame_gap_ms: int = 50) -> bytes:
        """Collect raw bytes using timeout-based framing.

        Drains the raw RX queue, accumulating bytes until a silence gap
        indicates a complete frame, or the overall timeout expires.  A chunk
        that arrives after the gap ends the frame and is kept as the next
        read's first bytes, so a caller that reads until a reply is complete
        (``/mem``, typed profile requests) loses none of it.

        Args:
            timeout_ms: Maximum time to wait for a response in milliseconds.
            frame_gap_ms: Silence gap to detect frame end (milliseconds).

        Returns:
            Complete frame bytes; at the timeout, what arrived, empty bytes
            when nothing did.
        """
        frame, self._carry = read_frame(self._next_chunk, self._carry, timeout_ms, frame_gap_ms)
        return frame

    def _next_chunk(self) -> bytes:
        """The next chunk the reader queued, waiting 10 ms at most; ``b""`` when none came."""
        try:
            return self._rx_queue.get(timeout=0.01)
        except queue.Empty:
            return b""

    def drain(self) -> int:
        """Discard all pending input, in the RX queue AND in the driver.

        Emptying the queue alone is not enough: the reader thread only moves
        bytes into it when it runs, so anything still parked in the driver's
        RX buffer survives the drain and arrives afterwards -- landing in
        whatever reply the caller goes on to read.  Every request/response
        path (``/ping``, ``/proto.*``, profiles) drains first precisely to
        get a clean slate, so the driver buffer has to go too.

        Measured on a hardware loopback with the reader stalled: draining the
        queue alone let ~5 KB of stale bytes hit the next reply at pyserial's
        4 KB default, and ~128 KB at the buffer size termapy now requests.
        Purging drops both to zero.  Bytes still in flight on the wire at
        purge time cannot be caught by any buffer policy and still arrive.

        Returns:
            Number of bytes discarded from the queue and ``read_raw``'s carry.
            Driver-side bytes are purged without being counted -- they were
            never handed to us.
        """
        count = len(self._carry)
        self._carry = b""
        while not self._rx_queue.empty():
            try:
                count += len(self._rx_queue.get_nowait())
            except queue.Empty:
                break
        # Duck-typed ports (FakeSerial and friends) may not implement it;
        # a port that cannot purge is not a reason to fail the drain.
        reset = getattr(self._port, "reset_input_buffer", None)
        if reset is not None:
            import serial as _serial

            try:
                reset()
            except (OSError, _serial.SerialException):
                pass
        return count

    def wait_for_data(self, timeout_ms: int = 250) -> bool:
        """Wait until at least one byte arrives, or timeout expires.

        Checks the rx_queue (not the raw port) because the background
        reader thread drains in_waiting continuously - by the time we
        check, the bytes are already in the queue.

        Args:
            timeout_ms: Maximum time to wait (milliseconds).

        Returns:
            True if data arrived, False on timeout.
        """
        deadline = time.monotonic() + timeout_ms / 1000.0
        while time.monotonic() < deadline:
            if not self.is_open:
                return False
            if not self._rx_queue.empty():
                return True
            time.sleep(0.005)
        return False

    def wait_for_idle(self, timeout_ms: int = 100, max_wait_s: float = 3.0) -> None:
        """Wait until the device has been quiet for *timeout_ms*.

        Keys off the reader's "device last spoke" clock when one was supplied
        (``last_rx``), NOT off the port's ``in_waiting``.  With a background
        reader running, ``in_waiting`` is drained to zero continuously, so a
        sample taken between two lines of a streaming response sees 0 bytes
        and reports idle while the response is still arriving -- callers using
        this to sequence commands then send the next one too early.  ``cli.py``
        hit exactly this and hand-rolled an rx-observer clock to avoid it
        (docs/review/2026-08-19-v0.74.0-opus-5.md, finding T10).

        Without a ``last_rx`` provider there is no reader draining the port, so
        ``in_waiting`` *is* authoritative and is used instead.

        Args:
            timeout_ms: Silence period to consider idle (milliseconds).
            max_wait_s: Maximum total wait time (seconds).
        """
        gap = timeout_ms / 1000.0
        started = time.monotonic()
        deadline = started + max_wait_s
        if self._last_rx is not None:
            while time.monotonic() < deadline:
                if not self.is_open:
                    return
                # ``max(..., started)`` is load-bearing in BOTH directions.
                # The reader clock alone reports idle while a reply is merely
                # not-yet-started -- it still holds the stamp from the PREVIOUS
                # response -- so callers fire the next command over the top of
                # the answer they are waiting for.  Flooring at the call time
                # guarantees one full quiet gap after we were asked, while the
                # reader clock extends that for as long as bytes keep arriving.
                last = max(self._last_rx(), started)
                if (time.monotonic() - last) >= gap:
                    return
                time.sleep(0.01)
            return
        # No reader in the picture: nothing else is consuming the port, so its
        # own buffer is the honest signal.
        last_data = time.monotonic()
        while time.monotonic() < deadline:
            if not self.is_open:
                return
            try:
                waiting = self._port.in_waiting
            except (OSError, AttributeError):
                return
            if waiting > 0:
                last_data = time.monotonic()
            elif (time.monotonic() - last_data) >= gap:
                return
            time.sleep(0.01)


# Regexes for serial data processing (shared with app.py)
CLEAR_SCREEN_RE = re.compile(r"(\x1b\[H)?\x1b\[2J")
PARTIAL_ANSI_RE = re.compile(r"\x1b(\[[0-9;]*)?$")

# Visible EOL markers on received lines (dim ANSI text: received lines
# render from ANSI)
_EOL_CR = "\x1b[2m\\r\x1b[0m"
_EOL_LF = "\x1b[2m\\n\x1b[0m"

# The same markers for an echo line, which is Rich markup
# (``ReplEngine.format_echo_markup``): ANSI there shows as raw codes.
_EOL_MARKUP = {"\r": "[dim]\\r[/dim]", "\n": "[dim]\\n[/dim]"}


def eol_label_markup(line_ending: str) -> str:
    """A line ending as Rich markup for an echo line: CR and LF as dim ``\\r`` / ``\\n``.

    Until 2026-11-01 the echo used the received lines' ANSI markers, and
    the TUI, which renders the echo from markup, showed ``AT[2m\\r[0m``.
    Any other character of the line ending is escaped as it is.
    """
    return "".join(_EOL_MARKUP.get(char, escape_markup(char)) for char in line_ending)


# Longest run of undelimited characters ``SerialReader`` accumulates before
# flushing it as one line.
#
# Every chunk re-scans the whole pending buffer: ``apply_backspace`` walks it,
# the clear-screen regex searches it, and ``split_rx_lines`` splits it.  That
# is fine while lines terminate, and quadratic when they never do -- a device
# streaming without any terminator makes each chunk cost more than the last,
# on the reader thread, forever.  Flushing at a cap bounds both the per-chunk
# scan and the memory.  64 K characters is far past any real line, so a device
# that terminates its output never reaches it.
RX_LINE_MAX_CHARS = 65536

# Most bytes on one hex-view row.  A row also ends after each 0A, so a
# line-oriented device reads as one row per line.
HEX_ROW_BYTES = 16

_EOL_MARKERS = {"cr": _EOL_CR, "lf": _EOL_LF, "crlf": _EOL_CR + _EOL_LF}


def strip_eol_markers(line: str) -> str:
    """``line`` without the end-of-line marker ``eol_markers`` appends for display.

    The marker is display, not data: the expect watcher and a text
    capture take the line as the device sent it, so ``^OK$`` matches and
    a captured file holds no ``\\r\\n`` text.  Markers are only ever
    appended, so only the end of the line is looked at.
    """
    for marker in (_EOL_MARKERS["crlf"], _EOL_CR, _EOL_LF):
        if line.endswith(marker):
            return line[: -len(marker)]
    return line


def split_rx_lines(buf: str, mode: str) -> tuple[list[tuple[str, str]], str]:
    """Split a receive buffer into complete ``(content, terminator)`` lines.

    Universal-newline handling for serial RX: which byte(s) end a line
    depends on ``mode`` (mirrors TeraTerm's Receive-newline selector):

    - ``auto`` -- ``\\r``, ``\\n``, and ``\\r\\n`` all terminate a line;
      ``\\r\\n`` counts as one break.  Works for any device.
    - ``lf`` -- only ``\\n`` breaks (``\\r`` is data).
    - ``cr`` -- only ``\\r`` breaks (``\\n`` is data).
    - ``crlf`` -- only the ``\\r\\n`` pair breaks; a lone ``\\r`` or ``\\n``
      is data.

    A lone ``\\r`` at the very end of the buffer (in ``auto``/``crlf``) is
    *not* emitted -- it might be the CR of a CRLF whose LF has not arrived
    yet.  It stays in the returned remainder to be resolved on the next
    call (or flushed on idle).  This is what prevents a CRLF split across
    two reads from producing a spurious blank line.

    Args:
        buf: The accumulated (decoded) receive buffer.
        mode: One of :data:`RX_NEWLINE_MODES`.

    Returns:
        ``(pairs, remainder)`` -- complete ``(content, terminator)`` lines
        (terminator is ``"cr"``/``"lf"``/``"crlf"``) and the leftover,
        possibly ending in a deferred ``\\r``.
    """
    pairs: list[tuple[str, str]] = []
    start = i = 0
    n = len(buf)
    while i < n:
        c = buf[i]
        if c == "\n" and mode in ("auto", "lf"):
            pairs.append((buf[start:i], "lf"))
            i += 1
            start = i
        elif c == "\r" and mode in ("auto", "cr", "crlf"):
            nxt = buf[i + 1] if i + 1 < n else ""
            if nxt == "\n" and mode in ("auto", "crlf"):
                pairs.append((buf[start:i], "crlf"))
                i += 2
                start = i
            elif nxt == "" and mode in ("auto", "crlf"):
                break  # trailing CR: may still become CRLF -> defer
            elif mode in ("auto", "cr"):
                pairs.append((buf[start:i], "cr"))
                i += 1
                start = i
            else:  # crlf mode, lone CR not part of a pair -> data
                i += 1
        else:
            i += 1
    return pairs, buf[start:]


def apply_backspace(text: str) -> str:
    """Resolve backspace (``\\b``) and DEL (``\\x7f``) in received text.

    A device that overwrites in place -- progress readouts, prompt line
    editing -- sends ``\\b``/``\\x7f`` to erase the previous character.
    Interpret them (like TeraTerm/CoolTerm) instead of showing the raw
    control byte: each erases the char before it, but never crosses a line
    terminator (a ``\\b`` at the start of a line is dropped rather than
    eating the preceding ``\\r``/``\\n``).  A no-op for text without either
    byte, so it is safe to re-run over the accumulating buffer.
    """
    if "\b" not in text and "\x7f" not in text:
        return text
    out: list[str] = []
    for ch in text:
        if ch in ("\b", "\x7f"):
            if out and out[-1] not in ("\r", "\n"):
                out.pop()
        else:
            out.append(ch)
    return "".join(out)


@dataclass
class ReaderResult:
    """Result of processing a chunk of serial data.

    Attributes:
        lines: Complete text lines ready for display.
        clear_screen: True if a clear-screen escape was detected.
        capture_target_reached: True if binary capture hit its target.
        hex_rows: In the hex view, the received bytes as rows to display
            in place of ``lines``; None in the text view.  Display only:
            ``lines`` still carries the decoded text for the session log,
            the expect watcher and text capture.
    """

    lines: list[str] = field(default_factory=list)
    clear_screen: bool = False
    capture_target_reached: bool = False
    hex_rows: list[str] | None = None


class SerialReader:
    """Processes raw serial bytes into display lines.

    Handles encoding, line splitting, EOL markers, partial ANSI escape
    buffering, and clear-screen detection. Feeds binary data to the
    CaptureEngine when active.

    The hex view (``hex_display``) is built from the bytes as received,
    never from the decoded text, so CR, LF, backspace and bytes the
    encoding cannot decode all show as themselves.  It adds rows beside
    the lines rather than replacing them: the decoded lines are what the
    session log, the expect watcher and text capture consume, in either
    view.

    This class holds the text buffer state between ``process()`` calls
    but has no threading or I/O - the caller drives it.

    Args:
        encoding: Character encoding for decoding bytes.
        show_line_endings: Insert visible EOL markers.
        capture: Optional CaptureEngine for binary capture tap.
        serial_claimed: Callable returning True while the serial port is
            claimed by a synchronous reader.  Display is suppressed and
            bytes are queued for ``serial_read_raw()`` instead of feeding
            ``on_lines``.  ``PluginContext.serial_io()`` is the canonical
            way to enter this state.
        hex_display: Start in the hex view.
    """

    def __init__(
        self,
        encoding: str = "utf-8",
        show_line_endings: bool = False,
        capture: Any | None = None,
        serial_claimed: Callable[[], bool] | None = None,
        rx_newline: str = "auto",
        hex_display: bool = False,
    ) -> None:
        self._encoding = encoding
        self._show_line_endings = show_line_endings
        self._rx_newline = rx_newline if rx_newline in RX_NEWLINE_MODES else "auto"
        self._capture = capture
        self._serial_claimed = serial_claimed or (lambda: False)
        self._buf: str = ""
        self._hex_display = hex_display
        # Bytes of the hex row not yet ended by an 0A or HEX_ROW_BYTES.
        self._hex_buf = bytearray()
        # Stateful decoder: holds the trailing bytes of a multi-byte
        # character that gets split across two serial reads, so the char
        # is decoded once whole instead of becoming two U+FFFD on each
        # side of the split.  (Byte-level analog of the partial-ANSI
        # buffering below.)
        self._decoder = codecs.getincrementaldecoder(encoding)(errors="replace")
        self._last_rx: float = time.monotonic()

    @property
    def encoding(self) -> str:
        return self._encoding

    @encoding.setter
    def encoding(self, value: str) -> None:
        self._encoding = value
        # Rebuild the incremental decoder for the new codec; any bytes
        # buffered for the old encoding are dropped (they were for a
        # codec we're no longer using).
        self._decoder = codecs.getincrementaldecoder(value)(errors="replace")

    @property
    def show_line_endings(self) -> bool:
        return self._show_line_endings

    @show_line_endings.setter
    def show_line_endings(self, value: bool) -> None:
        self._show_line_endings = value

    @property
    def rx_newline(self) -> str:
        return self._rx_newline

    @rx_newline.setter
    def rx_newline(self, value: str) -> None:
        # Fall back to the robust default on an unknown mode rather than
        # raising on the read thread.
        self._rx_newline = value if value in RX_NEWLINE_MODES else "auto"

    @property
    def hex_display(self) -> bool:
        return self._hex_display

    @hex_display.setter
    def hex_display(self, value: bool) -> None:
        # Leaving the hex view drops its partial row: those bytes are still
        # in the text buffer, so the text view shows them on their line.
        if not value:
            self._hex_buf.clear()
        self._hex_display = value

    def process(self, data: bytes) -> ReaderResult:
        """Process a chunk of raw serial bytes.

        Call this each time bytes arrive from the serial port. Returns
        a ``ReaderResult`` with any complete lines and status flags.

        Args:
            data: Raw bytes from the serial port (may be empty for idle check).

        Returns:
            ReaderResult with lines, clear_screen flag, and capture status.
        """
        result = ReaderResult()

        if data:
            # Feed binary capture if active - consume data, skip display
            cap = self._capture
            if cap and getattr(cap, "active", False) and getattr(cap, "mode", "") == "bin":
                # A binary capture holds the claim too: what came before it
                # is flushed, not glued to the first line after it.
                self._flush_pending(result)
                target_reached = cap.feed_bytes(data)
                if target_reached:
                    result.capture_target_reached = True
                return result

            # Suppress display while the port is claimed for synchronous read.
            if self._serial_claimed():
                # What arrived before the claim is the session's, not the
                # claimant's: flush it to every consumer first.  Clearing it
                # dropped a prompt that came in under 200 ms before a claim
                # (registry rx-every-line-delivered).
                self._flush_pending(result)
                self._buf = ""  # a partial ANSI escape the flush held back
                self._hex_buf.clear()
                self._last_rx = time.monotonic()
                return result

            self._last_rx = time.monotonic()
            if self._hex_display:
                # From the raw chunk, before decoding touches it.
                self._hex_buf += data
                result.hex_rows = self._take_hex_rows()
            # Incremental decode: a multi-byte char split across two reads
            # is held until its continuation bytes arrive, instead of
            # decoding each chunk independently and emitting U+FFFD twice.
            text = self._decoder.decode(data)
            self._buf += text
            # Resolve backspace/DEL against the whole buffer so an erase can
            # reach back into bytes carried over from a previous read.
            self._buf = apply_backspace(self._buf)

            # Check for clear screen escape
            m = CLEAR_SCREEN_RE.search(self._buf)
            if m:
                self._buf = self._buf[m.end() :]
                # The hex view shows the escape's bytes instead of obeying it.
                result.clear_screen = not self._hex_display

            # Collect complete lines per the receive-newline mode.  Markers
            # are applied per detected terminator (see _render_line) rather
            # than pre-inserted into the text -- pre-insertion would wedge an
            # ANSI marker between the CR and LF of a CRLF and defeat the
            # "one break" detection.  Blank lines are preserved.
            pairs, self._buf = split_rx_lines(self._buf, self._rx_newline)
            for content, term in pairs:
                result.lines.append(self._render_line(content, term))

            # Nothing terminated it and the buffer has grown past the cap:
            # flush it as one line rather than re-scanning an ever-longer
            # buffer on every chunk (see RX_LINE_MAX_CHARS above).
            if len(self._buf) >= RX_LINE_MAX_CHARS:
                result.lines.append(self._render_line(self._buf, ""))
                self._buf = ""

        else:
            # No data - flush partial line after 200ms of silence
            if (time.monotonic() - self._last_rx) >= 0.2:
                self._flush_pending(result)

        return result

    def held_lines(self) -> list[str]:
        """Take what is held mid-line now, as the lines ``process`` flushes after 200 ms of quiet.

        For a reply known to have ended: a one-shot whose ``--wait`` is
        shorter than that quiet ends first, and asks here instead.
        """
        result = ReaderResult()
        self._flush_pending(result)
        return result.lines

    def _flush_pending(self, result: ReaderResult) -> None:
        """Move what is held mid-line into *result*: no more bytes belong to it.

        Run after 200 ms of silence and when a claim starts.  The decoder's
        held bytes surface (a truncated multi-byte tail as U+FFFD) instead
        of lingering until the next read, the hex view's partial row
        becomes a row, and the partial line becomes one final line, unless
        it ends mid-ANSI-escape, which stays held.
        """
        tail = self._decoder.decode(b"", final=True)
        self._decoder.reset()
        if tail:
            self._buf += tail
        if self._hex_display:
            result.hex_rows = [format_hex(bytes(self._hex_buf))] if self._hex_buf else []
            self._hex_buf.clear()
        if self._buf and not PARTIAL_ANSI_RE.search(self._buf):
            # A deferred trailing CR (held by split_rx_lines in case a CRLF
            # was mid-arrival) is now known to be a lone CR terminator, so
            # surface it as such.
            content, term = self._buf, ""
            if content.endswith("\r"):
                content, term = content[:-1], "cr"
            result.lines.append(self._render_line(content, term))
            self._buf = ""

    def _render_line(self, content: str, term: str) -> str:
        """Clean and (optionally) annotate one extracted line for display.

        In the single-terminator modes the "other" terminator can ride
        along as a stray byte (e.g. a CRLF device in ``lf`` mode leaves a
        ``\\r``); strip it so lines read cleanly, matching the historical
        LF-split-then-strip behavior.  ``auto``/``crlf`` consume their
        terminators exactly, so nothing is stripped there.  When
        ``show_line_endings`` is on, append a dim marker for the terminator
        that ended this line.
        """
        if self._rx_newline == "lf":
            content = content.strip("\r")
        elif self._rx_newline == "cr":
            content = content.strip("\n")
        if self._show_line_endings and term:
            content += _EOL_MARKERS[term]
        return content

    def _take_hex_rows(self) -> list[str]:
        """Cut the complete hex rows off the front of the hex buffer.

        A row ends after an ``0A`` or at ``HEX_ROW_BYTES``, whichever comes
        first.  The remainder waits for more bytes or the idle flush, so the
        buffer never holds a full row.
        """
        buf = self._hex_buf
        rows: list[str] = []
        start = 0
        while True:
            newline = buf.find(b"\n", start, start + HEX_ROW_BYTES)
            if newline != -1:
                end = newline + 1
            elif len(buf) - start >= HEX_ROW_BYTES:
                end = start + HEX_ROW_BYTES
            else:
                break
            rows.append(format_hex(bytes(buf[start:end])))
            start = end
        del buf[:start]
        return rows

    def reset(self) -> None:
        """Clear the internal buffer."""
        self._buf = ""
        self._decoder.reset()
        self._hex_buf.clear()
        self._last_rx = time.monotonic()
