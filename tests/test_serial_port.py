"""Tests for SerialPort and SerialReader."""

import queue
import threading
import time

import pytest

from termapy.demo import FakeSerial
from termapy.serial_port import (
    HEX_ROW_BYTES,
    RX_LINE_MAX_CHARS,
    FrameCollector,
    SerialPort,
    SerialReader,
    apply_backspace,
    read_frame,
    split_rx_lines,
)


@pytest.fixture
def port_env():
    """Create a SerialPort wrapping FakeSerial with a log capture list."""
    fake = FakeSerial()
    rx_queue: queue.Queue[bytes] = queue.Queue()
    logged: list[tuple[str, str]] = []
    sp = SerialPort(
        port=fake,
        rx_queue=rx_queue,
        log=lambda d, t: logged.append((d, t)),
    )
    return sp, fake, rx_queue, logged


class _Claim:
    """A serial_claimed predicate the test flips, as a claim starting and ending does."""

    def __init__(self) -> None:
        self.held = False

    def __call__(self) -> bool:
        return self.held


class _LateQueue(queue.Queue[bytes]):
    """An RX queue whose scripted chunks each arrive after a delay, with no empty poll before it.

    It stands for a reply's next chunk landing after the frame gap but before
    ``read_raw`` polls the queue empty: the moment a chunk used to be dropped.
    Once the script is spent it is an ordinary, empty queue.
    """

    def __init__(self, script: list[tuple[float, bytes]]) -> None:
        super().__init__()
        self._script = list(script)

    def get(self, block: bool = True, timeout: float | None = None) -> bytes:
        """The next scripted chunk after its delay, else the real queue's answer."""
        if self._script:
            delay, chunk = self._script.pop(0)
            time.sleep(delay)
            return chunk
        return super().get(block, timeout)


# -- Properties ----------------------------------------------------------------


class TestProperties:
    def test_is_open(self, port_env):
        """The is_open flag passes through the wrapped port's state; FakeSerial starts open."""
        sp, fake, _, _ = port_env

        # Assert
        assert sp.is_open is True, "FakeSerial starts open"

    def test_is_open_after_close(self, port_env):
        """Closing the underlying port shows up live; is_open is not a cached flag."""
        sp, fake, _, _ = port_env

        # Act
        fake.close()

        # Assert
        assert sp.is_open is False, "reflects closed state"

    def test_port_property(self, port_env):
        """The port property hands back the wrapped object itself, not a copy or proxy."""
        sp, fake, _, _ = port_env

        # Assert
        assert sp.port is fake, "returns the underlying port"


# -- Write ---------------------------------------------------------------------


class TestWrite:
    def test_write_sends_data(self, port_env):
        """Written bytes reach the wrapped device: the demo answers AT with OK."""
        # Arrange
        sp, fake, _, _ = port_env

        # Act - FakeSerial enqueues the reply synchronously on write, and
        # fake.read blocks up to its own timeout for data, so no sleep needed.
        sp.write(b"AT\r")

        # Assert - read back from FakeSerial's response
        data = fake.read(1024)
        assert b"OK" in data, "FakeSerial responded to AT command"

    def test_write_logs_tx(self, port_env):
        """Every write is logged with the '>' TX direction and the command text."""
        # Arrange
        sp, _, _, logged = port_env

        # Act
        sp.write(b"ATZ\r")

        # Assert
        assert len(logged) >= 1, "at least one log entry"
        assert logged[0][0] == ">", "TX direction"
        assert "ATZ" in logged[0][1], "command logged"

    def test_write_logs_hex_for_binary(self, port_env):
        """Non-printable writes are logged as uppercase hex bytes (01 02 FF), not raw control chars."""
        # Arrange
        sp, _, _, logged = port_env

        # Act
        sp.write(b"\x01\x02\xff")

        # Assert
        assert logged[0][0] == ">", "TX direction"
        assert "01 02 FF" in logged[0][1], "uppercase hex representation"

    @pytest.mark.rule("tx-only-what-went-out")
    def test_failed_write_logs_no_tx(self):
        """A write the port refuses raises and leaves no '>' log line."""

        # Arrange -- a port that fails the way an unplugged adapter does
        class _UnpluggedPort:
            def write(self, data: bytes) -> None:
                raise OSError("simulated unplug")

        logged: list[tuple[str, str]] = []
        sp = SerialPort(
            port=_UnpluggedPort(),
            rx_queue=queue.Queue(),
            log=lambda d, t: logged.append((d, t)),
        )

        # Act / Assert
        with pytest.raises(OSError, match="simulated unplug"):
            sp.write(b"AT\r")
        assert logged == [], "a log line would claim bytes went out that never did"


# -- Drain ---------------------------------------------------------------------


class TestDrain:
    def test_drain_empty_queue(self, port_env):
        """Draining an empty receive queue reports zero bytes discarded."""
        # Arrange
        sp, _, _, _ = port_env

        # Act
        actual = sp.drain()

        # Assert
        assert actual == 0, "nothing to drain"

    def test_drain_returns_byte_count(self, port_env):
        """Drain empties every queued chunk and returns the total bytes discarded."""
        # Arrange
        sp, _, rx_queue, _ = port_env
        rx_queue.put(b"\x01\x02\x03")
        rx_queue.put(b"\x04\x05")

        # Act
        actual = sp.drain()

        # Assert
        assert actual == 5, "3 + 2 bytes drained"
        assert rx_queue.empty(), "queue is empty"

    def test_drain_purges_the_driver_buffer_too(self):
        """Emptying the queue alone leaves the driver's backlog to arrive later.

        The reader thread only moves bytes into the queue when it runs, so
        anything parked in the driver survives a queue-only drain and lands in
        the caller's next reply.  Measured at ~128 KB of stale bytes on real
        hardware before this purge existed
        (docs/review/2026-08-19-v0.74.0-opus-5.md).
        """

        # Arrange -- a port that records whether it was purged.
        class RecordingPort:
            is_open = True

            def __init__(self):
                self.purged = 0

            def write(self, data):
                pass

            def reset_input_buffer(self):
                self.purged += 1

        port = RecordingPort()
        rx_queue: queue.Queue[bytes] = queue.Queue()
        rx_queue.put(b"stale")
        sp = SerialPort(port=port, rx_queue=rx_queue)

        # Act
        actual = sp.drain()

        # Assert
        assert actual == 5, "queue bytes are still counted"
        assert port.purged == 1, (
            "drain must purge the driver buffer, or pre-drain bytes arrive "
            "afterwards and corrupt the next request/response reply"
        )

    def test_drain_tolerates_a_port_that_cannot_purge(self):
        """A duck-typed port without reset_input_buffer still drains the queue, no raise."""

        # Arrange -- duck-typed ports need not implement the full pyserial API.
        class MinimalPort:
            is_open = True

            def write(self, data):
                pass

        rx_queue: queue.Queue[bytes] = queue.Queue()
        rx_queue.put(b"ab")
        sp = SerialPort(port=MinimalPort(), rx_queue=rx_queue)

        # Act / Assert -- must not raise.
        actual = sp.drain()
        assert actual == 2, "queue still drains when the port cannot purge"

    def test_drain_clears_pending_demo_output(self):
        """The demo device honors the purge, so pre-drain replies never replay afterward."""
        # Arrange -- FakeSerial implements the purge, so the demo device
        # behaves like a real one rather than replaying pre-drain output.
        fake = FakeSerial()
        fake.write(b"AT\r")
        assert fake.in_waiting > 0, "demo device should have queued a reply"
        sp = SerialPort(port=fake, rx_queue=queue.Queue())

        # Act
        sp.drain()

        # Assert
        actual = fake.in_waiting
        assert actual == 0, "drain should discard the demo device's pending bytes"


# -- Read Raw ------------------------------------------------------------------


class TestReadRaw:
    def test_read_raw_returns_data(self, port_env):
        """A queued frame comes back intact from read_raw within the timeout."""
        # Arrange
        sp, _, rx_queue, _ = port_env
        rx_queue.put(b"\x01\x02\x03")

        # Act
        actual = sp.read_raw(timeout_ms=500, frame_gap_ms=50)

        # Assert
        assert actual == b"\x01\x02\x03", "data returned"

    def test_read_raw_timeout_returns_empty(self, port_env):
        """With nothing received, read_raw returns empty bytes at the timeout."""
        # Arrange
        sp, _, _, _ = port_env

        # Act
        actual = sp.read_raw(timeout_ms=100, frame_gap_ms=50)

        # Assert
        assert actual == b"", "timed out, no data"

    def test_read_raw_assembles_chunks(self, port_env):
        """Chunks arriving inside the frame gap assemble into one frame, not two reads."""
        # Arrange
        sp, _, rx_queue, _ = port_env
        # Put two chunks close together - should assemble into one frame
        rx_queue.put(b"\x01\x02")
        rx_queue.put(b"\x03\x04")

        # Act
        actual = sp.read_raw(timeout_ms=500, frame_gap_ms=200)

        # Assert
        assert b"\x01\x02" in actual, "contains first chunk"
        assert len(actual) >= 4, "both chunks assembled"

    @pytest.mark.rule("frame-carry-kept")
    def test_a_chunk_after_the_gap_is_the_next_reads_frame(self):
        """The chunk that ends a frame by arriving after its gap comes back from the next read, not lost."""
        # Arrange -- "second" lands 80 ms after "first", past the 50 ms gap,
        # with no empty poll between them.
        rx_queue = _LateQueue([(0.0, b"first"), (0.08, b"second")])
        sp = SerialPort(port=FakeSerial(), rx_queue=rx_queue)

        # Act
        actual_first = sp.read_raw(timeout_ms=1000, frame_gap_ms=50)
        actual_second = sp.read_raw(timeout_ms=1000, frame_gap_ms=50)

        # Assert
        assert actual_first == b"first", "the frame ends at the gap"
        assert actual_second == b"second", "the late chunk is the next read's frame, not dropped"

    @pytest.mark.rule("frame-carry-kept")
    def test_late_chunks_read_back_one_frame_per_call(self):
        """Frames that each arrive after the last one's gap read back one per call, in order."""
        # Arrange
        rx_queue = _LateQueue([(0.0, b"one"), (0.08, b"two"), (0.08, b"three")])
        sp = SerialPort(port=FakeSerial(), rx_queue=rx_queue)
        expected = [b"one", b"two", b"three"]

        # Act
        actual = [sp.read_raw(timeout_ms=1000, frame_gap_ms=50) for _ in expected]

        # Assert
        assert actual == expected, "each read returns its own frame and keeps the next"

    @pytest.mark.rule("frame-carry-kept")
    def test_a_drain_discards_the_carried_chunk(self):
        """A drain before the next exchange discards the carried chunk with the queue, and counts it."""
        # Arrange
        rx_queue = _LateQueue([(0.0, b"first"), (0.08, b"stale")])
        sp = SerialPort(port=FakeSerial(), rx_queue=rx_queue)
        sp.read_raw(timeout_ms=1000, frame_gap_ms=50)

        # Act
        actual_drained = sp.drain()
        actual_after = sp.read_raw(timeout_ms=100, frame_gap_ms=50)

        # Assert
        assert actual_drained == len(b"stale"), "the carried chunk counts as drained"
        assert actual_after == b"", "nothing is carried past a drain"


# -- Wait for Idle -------------------------------------------------------------


@pytest.mark.timing
class TestWaitForIdle:
    def test_wait_for_idle_returns_when_no_data(self, port_env):
        """A silent port reads idle after one gap, well before max_wait_s."""
        # Arrange
        sp, _, _, _ = port_env

        # Act - should return quickly since no data is arriving
        t0 = time.monotonic()
        sp.wait_for_idle(timeout_ms=100, max_wait_s=1.0)
        elapsed = time.monotonic() - t0

        # Assert
        assert elapsed < 0.5, "returned well before max_wait"

    def test_wait_for_idle_respects_max_wait(self, port_env):
        """A device that keeps talking cannot hold wait_for_idle past max_wait_s."""
        # Arrange
        sp, fake, _, _ = port_env
        # Send a command so data keeps coming
        fake.write(b"AT+INFO\r")

        # Act
        t0 = time.monotonic()
        sp.wait_for_idle(timeout_ms=100, max_wait_s=0.3)
        elapsed = time.monotonic() - t0

        # Assert
        assert elapsed < 1.0, "bounded by max_wait"

    def test_wait_for_idle_closed_port(self, port_env):
        """A closed port returns at once instead of waiting out a silence gap."""
        # Arrange
        sp, fake, _, _ = port_env
        fake.close()

        # Act - should return immediately
        t0 = time.monotonic()
        sp.wait_for_idle(timeout_ms=100, max_wait_s=1.0)
        elapsed = time.monotonic() - t0

        # Assert
        assert elapsed < 0.1, "returned immediately"


# -- SerialReader --------------------------------------------------------------


class TestSerialReaderLines:
    def test_complete_line(self):
        """A single CRLF-terminated chunk emits exactly one line of its text."""
        # Arrange
        reader = SerialReader()

        # Act
        result = reader.process(b"hello world\r\n")

        # Assert
        assert result.lines == ["hello world"], "complete line extracted"

    def test_multiple_lines(self):
        """One chunk holding several CRLF lines yields each line, in order."""
        # Arrange
        reader = SerialReader()

        # Act
        result = reader.process(b"line1\r\nline2\r\nline3\r\n")

        # Assert
        assert result.lines == ["line1", "line2", "line3"], "all lines"

    def test_partial_line_buffered(self):
        """Unterminated text is held and joined with the next chunk's rest of the line."""
        # Arrange
        reader = SerialReader()

        # Act
        result1 = reader.process(b"hello ")
        result2 = reader.process(b"world\r\n")

        # Assert
        assert result1.lines == [], "no newline yet"
        assert result2.lines == ["hello world"], "assembled"

    def test_blank_lines_preserved(self):
        """Empty lines are kept for display fidelity, with each CRLF counted as one break."""
        # Arrange -- blank lines are now kept (TeraTerm-style display
        # fidelity), not dropped; each CRLF is a single break.
        reader = SerialReader()

        # Act
        result = reader.process(b"\r\n\r\nhello\r\n\r\n")

        # Assert
        actual = result.lines
        expected = ["", "", "hello", ""]
        assert actual == expected, "blank lines preserved, CRLF is one break"

    def test_cr_stripped(self):
        """The CR half of CRLF is dropped, never left trailing on the line text."""
        # Arrange
        reader = SerialReader()

        # Act
        result = reader.process(b"hello\r\n")

        # Assert
        assert result.lines == ["hello"], "\\r stripped"


class TestSerialReaderIdleFlush:
    def test_flush_partial_after_silence(self):
        """An unterminated partial line flushes once the device has been quiet long enough."""
        # Arrange
        reader = SerialReader()
        reader.process(b"partial")

        # Simulate 200ms+ of silence
        reader._last_rx = time.monotonic() - 0.3

        # Act
        result = reader.process(b"")

        # Assert
        assert result.lines == ["partial"], "flushed"

    def test_no_flush_during_ansi_escape(self):
        """Idle flush holds a line that ends mid-ANSI-escape so the sequence is not cut."""
        # Arrange
        reader = SerialReader()
        reader.process(b"text\x1b[")  # incomplete ANSI escape

        # Simulate silence
        reader._last_rx = time.monotonic() - 0.3

        # Act
        result = reader.process(b"")

        # Assert
        assert result.lines == [], "not flushed - waiting for escape to complete"


class TestSerialReaderUtf8Split:
    """A multi-byte char split across reads decodes once, not as two U+FFFD."""

    def test_two_byte_char_split_across_reads(self):
        """A 2-byte char split between reads rejoins; nothing emits before the newline."""
        # Arrange -- 'é' is 0xC3 0xA9; split between the two reads.
        reader = SerialReader()

        # Act
        result1 = reader.process(b"caf\xc3")
        result2 = reader.process(b"\xa9\r\n")

        # Assert
        actual = result2.lines
        expected = ["café"]
        assert actual == expected, "split 2-byte char reassembled as 'café'"
        assert result1.lines == [], "no line until newline arrives"

    def test_four_byte_emoji_split_mid_stream(self):
        """A 4-byte emoji split mid-char, with text after it, rejoins in place on the line."""
        # Arrange -- U+1F600 is 0xF0 0x9F 0x98 0x80; split inside the char,
        # with more text after it on the same line.
        reader = SerialReader()

        # Act
        reader.process(b"hi \xf0\x9f")
        result = reader.process(b"\x98\x80 there\r\n")

        # Assert
        actual = result.lines
        expected = ["hi \U0001f600 there"]
        assert actual == expected, "split 4-byte emoji reassembled in place"

    def test_split_emits_no_replacement_char(self):
        """A 3-byte checkmark split 2+1 decodes whole, leaving no U+FFFD in the line."""
        # Arrange
        reader = SerialReader()

        # Act
        reader.process(b"\xe2\x9c")  # first 2 bytes of '✓' (U+2713)
        result = reader.process(b"\x93\r\n")  # final byte + EOL

        # Assert
        actual = result.lines
        assert actual == ["✓"], "checkmark decoded whole"
        assert "�" not in actual[0], "no replacement char from the split"

    def test_truncated_multibyte_surfaces_on_idle(self):
        """A lead byte that never completes flushes as U+FFFD on idle instead of lingering."""
        # Arrange -- a dangling lead byte that never completes, then silence.
        reader = SerialReader()
        reader.process(b"caf\xc3")  # 0xC3 is held pending (incomplete 'é')
        reader._last_rx = time.monotonic() - 0.3  # simulate 200ms+ silence

        # Act
        result = reader.process(b"")

        # Assert -- the dangling byte flushes as U+FFFD instead of lingering.
        actual = result.lines
        expected = ["caf�"]
        assert actual == expected, "truncated tail surfaces as replacement char on idle"


class TestSerialReaderClearScreen:
    def test_clear_screen_detected(self):
        """ESC[2J sets clear_screen, and text after it on the line is still emitted."""
        # Arrange
        reader = SerialReader()

        # Act
        result = reader.process(b"\x1b[2Jhello\r\n")

        # Assert
        assert result.clear_screen is True, "detected"
        assert result.lines == ["hello"], "text after clear"

    def test_clear_screen_with_cursor_home(self):
        """The common ESC[H ESC[2J pair is still recognized as a clear screen."""
        # Arrange
        reader = SerialReader()

        # Act
        result = reader.process(b"\x1b[H\x1b[2Jhello\r\n")

        # Assert
        assert result.clear_screen is True, "detected with home prefix"


class TestSerialReaderEOLMarkers:
    def test_eol_markers_inserted(self):
        """With show_line_endings on, a CRLF line stays one line and its CR shows as a marker."""
        # Arrange
        reader = SerialReader(show_line_endings=True)

        # Act
        result = reader.process(b"hello\r\n")

        # Assert
        assert len(result.lines) == 1, "single line returned"
        assert "\\r" in result.lines[0], "visible CR marker present"

    def test_no_markers_by_default(self):
        """Line-ending markers are opt-in; a default reader emits clean line text."""
        # Arrange
        reader = SerialReader()

        # Act
        result = reader.process(b"hello\r\n")

        # Assert
        assert "\\r" not in result.lines[0], "no markers"


class TestSerialReaderHexView:
    """The hex view is cut from the raw bytes; the decoded lines ride beside it."""

    @pytest.mark.rule("hex-view-wire-bytes")
    def test_hex_rows_are_the_wire_bytes(self):
        """A row shows backspace, an undecodable byte and CR LF as sent, while lines stay decoded."""
        # Arrange
        reader = SerialReader(hex_display=True)

        # Act
        result = reader.process(b"A\x08\xff\r\n")

        # Assert
        assert result.hex_rows == ["41 08 FF 0D 0A"], (
            "rows were the decoded text re-encoded: EF BF BD for FF, "
            "no CR LF, the backspace already applied"
        )
        assert result.lines == ["�"], "the consumers still get the decoded line"

    def test_a_row_ends_after_each_0a_and_at_16_bytes(self):
        """Two lines and a long run in one chunk give a row per line, a full row, and a held tail that flushes on idle."""
        # Arrange
        reader = SerialReader(hex_display=True)
        run = bytes(range(0x30, 0x30 + HEX_ROW_BYTES + 4))

        # Act
        actual_rows = reader.process(b"OK\r\nAT\r\n" + run).hex_rows
        reader._last_rx = time.monotonic() - 0.3  # simulate 200ms+ silence
        actual_tail = reader.process(b"").hex_rows

        # Assert
        expected_rows = [
            "4F 4B 0D 0A",
            "41 54 0D 0A",
            " ".join(f"{byte:02X}" for byte in run[:HEX_ROW_BYTES]),
        ]
        assert actual_rows == expected_rows, "one row per line, then one full row"
        assert actual_tail == ["40 41 42 43"], "the short tail waits for idle, like a partial line"

    def test_a_row_continues_across_reads(self):
        """A row split over two reads is shown once, whole, when its 0A arrives."""
        # Arrange
        reader = SerialReader(hex_display=True)

        # Act
        first = reader.process(b"he").hex_rows
        second = reader.process(b"llo\n").hex_rows

        # Assert
        assert first == [], "nothing until the row ends"
        assert second == ["68 65 6C 6C 6F 0A"], "the row joins both reads"

    def test_a_stream_with_no_0a_keeps_the_pending_row_bounded(self):
        """A sustained run with no 0A never holds a full row, and every byte reaches exactly one row."""
        # Arrange
        reader = SerialReader(hex_display=True)
        chunk = b"\x01\x02\x03\x04\x05\x06\x07"
        rows: list[str] = []
        held_max = 0

        # Act
        for _ in range(1000):
            rows.extend(reader.process(chunk).hex_rows or [])
            held_max = max(held_max, len(reader._hex_buf))

        # Assert
        actual_bytes = sum(len(row.split()) for row in rows) + len(reader._hex_buf)
        assert held_max < HEX_ROW_BYTES, "the pending row is cut at 16 bytes"
        assert actual_bytes == 7000, "no byte is lost or shown twice"

    def test_the_text_view_has_no_hex_rows(self):
        """With the hex view off, a result carries None so the frontend renders the lines."""
        # Arrange
        reader = SerialReader()

        # Act
        result = reader.process(b"OK\r\n")

        # Assert
        assert result.hex_rows is None, "None, not [], marks the text view"

    def test_leaving_the_hex_view_drops_the_partial_row(self):
        """Bytes pending when the hex view turns off never resurface in a later hex row."""
        # Arrange
        reader = SerialReader(hex_display=True)
        reader.process(b"ab")

        # Act
        reader.hex_display = False
        text_result = reader.process(b"c\n")
        reader.hex_display = True
        hex_result = reader.process(b"d\n")

        # Assert
        assert text_result.lines == ["abc"], "the text view shows the line those bytes were on"
        assert hex_result.hex_rows == ["64 0A"], "the stale 61 62 is gone"

    def test_the_hex_view_shows_a_clear_screen_instead_of_obeying_it(self):
        """In the hex view a clear-screen escape is bytes on a row, not a wipe of the pane."""
        # Arrange
        reader = SerialReader(hex_display=True)

        # Act
        result = reader.process(b"\x1b[2Jhi\n")

        # Assert
        assert result.clear_screen is False, "the pane is not cleared"
        assert result.hex_rows == ["1B 5B 32 4A 68 69 0A"], "the escape shows as its bytes"

    @pytest.mark.rule("hex-view-wire-bytes")
    def test_a_claim_flushes_the_pending_row_and_shows_none_of_its_own(self):
        """The row held when a claim starts is shown beside its line; the claimed bytes never reach a row."""
        # Arrange
        claim = _Claim()
        reader = SerialReader(hex_display=True, serial_claimed=claim)
        reader.process(b"ab")

        # Act
        claim.held = True
        at_start = reader.process(b"XYZ")
        during = reader.process(b"XYZ")
        claim.held = False
        after = reader.process(b"\n")

        # Assert
        actual_start = (at_start.hex_rows, at_start.lines)
        expected_start = (["61 62"], ["ab"])
        assert actual_start == expected_start, (
            "the bytes before the claim are the session's: they were dropped at the claim"
        )
        assert during.hex_rows == [], "a claimed chunk is not displayed in either view"
        assert after.hex_rows == ["0A"], "the claimant owns its bytes, not the display"


class TestRxNewline:
    """Receive-newline handling: split_rx_lines + SerialReader modes."""

    # -- pure split function --

    def test_auto_splits_lf(self):
        """Auto mode ends a line at a bare LF and tags it lf."""
        pairs, rem = split_rx_lines("a\nb\n", "auto")
        assert pairs == [("a", "lf"), ("b", "lf")], "LF terminates in auto"
        assert rem == "", "no remainder"

    def test_auto_crlf_is_one_break(self):
        """Auto mode treats CRLF as one break tagged crlf, not a CR line then an LF line."""
        pairs, rem = split_rx_lines("a\r\nb\r\n", "auto")
        assert pairs == [("a", "crlf"), ("b", "crlf")], "CRLF is a single break"
        assert rem == "", "no remainder"

    def test_auto_bare_cr_splits(self):
        """Auto mode ends a line at a bare CR and holds the unterminated tail as remainder."""
        pairs, rem = split_rx_lines("a\rb\rc", "auto")
        assert pairs == [("a", "cr"), ("b", "cr")], "bare CR terminates each line"
        assert rem == "c", "unterminated tail held"

    def test_auto_defers_trailing_cr(self):
        """A trailing CR is held, not emitted, since the next read may bring its LF."""
        pairs, rem = split_rx_lines("foo\r", "auto")
        assert pairs == [], "trailing CR not emitted yet (may be CRLF)"
        assert rem == "foo\r", "trailing CR deferred to next read"

    def test_lf_mode_ignores_cr(self):
        """Forced lf mode breaks only on LF; a lone CR stays in the line as data."""
        pairs, rem = split_rx_lines("a\rb\n", "lf")
        assert pairs == [("a\rb", "lf")], "only LF breaks; CR is data"
        assert rem == "", "no remainder"

    def test_cr_mode_ignores_lf(self):
        """Forced cr mode breaks only on CR; a lone LF stays in the line as data."""
        pairs, rem = split_rx_lines("a\nb\r", "cr")
        assert pairs == [("a\nb", "cr")], "only CR breaks; LF is data"
        assert rem == "", "no remainder"

    def test_crlf_mode_only_pairs(self):
        """Forced crlf mode breaks only on the CRLF pair; lone CR and LF are both data."""
        pairs, rem = split_rx_lines("a\rb\nc\r\n", "crlf")
        assert pairs == [("a\rb\nc", "crlf")], "only CRLF pair breaks; lone CR/LF are data"
        assert rem == "", "no remainder"

    # -- integration via SerialReader --

    def test_chunk_split_crlf_no_blank(self):
        """A CRLF split across two reads is one break, with no phantom blank line."""
        # Arrange - a CRLF split across two reads must not emit a blank line.
        reader = SerialReader()  # auto

        # Act
        first = reader.process(b"foo\r")
        second = reader.process(b"\nbar\r\n")

        # Assert
        assert first.lines == [], "trailing CR held, nothing emitted yet"
        assert second.lines == ["foo", "bar"], "CRLF across reads is one break, no blank"

    def test_bare_cr_progress_lines(self):
        """Bare-CR progress updates come out as separate lines, not one merged garbled line."""
        # Arrange - a bare-CR device yields one line per update instead of a
        # single merged garbled line (the pre-rx_newline bug).
        reader = SerialReader()  # auto

        # Act
        result = reader.process(b"25%\r50%\r")

        # Assert
        assert result.lines == ["25%"], "completed CR-terminated line emitted; last held"

    def test_lf_mode_strips_cr(self):
        """Forced lf mode still strips the CR just before an LF, as it always has."""
        # Arrange - forced LF mode strips a stray CR (historical behavior).
        reader = SerialReader(rx_newline="lf")

        # Act
        result = reader.process(b"hello\r\n")

        # Assert
        assert result.lines == ["hello"], "CR stripped in lf mode"

    def test_show_line_endings_crlf_single_line(self):
        """Visible markers do not break CRLF pairing: two lines, each showing CR and LF."""
        # Arrange - markers must not break CRLF detection (the wrinkle).
        reader = SerialReader(show_line_endings=True)  # auto

        # Act
        result = reader.process(b"foo\r\nbar\r\n")

        # Assert
        assert len(result.lines) == 2, "CRLF stays one break even with markers"
        first = result.lines[0]
        assert "\\r" in first and "\\n" in first, "both CR and LF markers on the line"

    def test_unknown_mode_falls_back_to_auto(self):
        """An unknown rx_newline mode becomes auto, both at construction and via the setter."""
        # Arrange / Act
        reader = SerialReader(rx_newline="bogus")

        # Assert
        assert reader.rx_newline == "auto", "unknown mode falls back to auto at init"
        reader.rx_newline = "xyz"
        assert reader.rx_newline == "auto", "setter validates too"

    def test_idle_flush_resolves_deferred_cr(self):
        """A deferred trailing CR is emitted as a complete line once the idle window opens."""
        # Arrange - a held trailing CR flushes as a CR-terminated line on idle.
        reader = SerialReader()
        reader.process(b"partial\r")  # trailing CR deferred
        reader._last_rx -= 1.0  # force the idle window open

        # Act
        result = reader.process(b"")

        # Assert
        assert result.lines == ["partial"], "deferred CR flushed as a complete line on idle"


def _drain_device(dev: FakeSerial, cmd: bytes) -> bytes:
    """Send an ASCII command to a FakeSerial and return the raw response."""
    dev.write(cmd + b"\r")
    time.sleep(0.01)
    out = b""
    while True:
        chunk = dev.read(4096)
        if not chunk:
            break
        out += chunk
    return out


class TestRxNewlineEndToEnd:
    """Real path: drive the demo device (AT+EOL) through SerialReader.

    Complements TestRxNewline (which unit-tests the streaming edge cases a
    real device can't produce -- chunk splits, deferred CR).  Here the demo
    device actually emits bare-CR / LF-only output and we assert the reader
    turns it into the right lines end to end.
    """

    def test_demo_bare_cr_splits_under_auto(self):
        """The demo's bare-CR AT+INFO reply splits into three clean lines under auto."""
        # Arrange - switch the demo device to bare-CR line endings.
        dev = FakeSerial()
        _drain_device(dev, b"AT+EOL=cr")
        info = _drain_device(dev, b"AT+INFO")
        assert b"\n" not in info and info.count(b"\r") == 3, (
            "demo emitted a 3-line response terminated by bare CR"
        )

        # Act - the default (auto) reader consumes the bare-CR stream.  The
        # response ends in a lone CR, which auto defers (it could be the CR
        # of a CRLF), so the final line surfaces on the idle flush -- mirror
        # what the read loop does when the device goes quiet.
        reader = SerialReader()
        result = reader.process(info)
        reader._last_rx -= 1.0  # open the idle window
        flushed = reader.process(b"")
        lines = result.lines + flushed.lines

        # Assert - split into 3 clean lines (the old LF-only reader merged
        # these into one garbled line).
        assert len(lines) == 3, "bare-CR multi-line splits correctly under auto"
        assert all("\r" not in line and "\n" not in line for line in lines), (
            "no stray terminators left in the split lines"
        )

    def test_demo_lf_only_splits_under_auto(self):
        """The demo's LF-only AT+INFO reply also splits into three lines under auto."""
        # Arrange - device emits LF-only.
        dev = FakeSerial()
        _drain_device(dev, b"AT+EOL=lf")
        info = _drain_device(dev, b"AT+INFO")
        assert b"\r" not in info, "demo emitted LF-only output"

        # Act
        reader = SerialReader()
        result = reader.process(info)

        # Assert
        assert len(result.lines) == 3, "LF-only multi-line splits under auto too"

    def test_demo_bare_cr_stalls_in_lf_mode(self):
        """Forced lf mode emits nothing for a bare-CR device -- the failure auto exists to fix."""
        # Arrange - device speaks bare CR, but the reader is forced to lf.
        dev = FakeSerial()
        _drain_device(dev, b"AT+EOL=cr")
        info = _drain_device(dev, b"AT+INFO")

        # Act - lf mode finds no LF, so nothing splits (held for the idle
        # flush).  This is exactly the failure AUTO fixes and why AUTO is
        # the default.
        reader = SerialReader(rx_newline="lf")
        result = reader.process(info)

        # Assert
        assert result.lines == [], "a bare-CR stream yields no lines in lf mode"


class TestBackspace:
    """apply_backspace resolves \\b / DEL; SerialReader interprets them."""

    def test_backspace_erases_previous_char(self):
        """One BS removes the character before it, and later text continues from there."""
        assert apply_backspace("abc\bX") == "abX", "\\b erases the char before it"

    def test_multiple_backspaces(self):
        """Consecutive BS characters each erase one more character back."""
        assert apply_backspace("abc\b\b") == "a", "two \\b erase two chars"

    def test_del_erases_like_backspace(self):
        """DEL (0x7f) erases exactly like BS, since devices send either one."""
        assert apply_backspace("ab\x7f") == "a", "DEL (0x7f) erases like backspace"

    def test_backspace_at_line_start_dropped(self):
        """A BS at line start is dropped; it never erases the preceding newline."""
        # A \b must not eat the preceding line terminator.
        assert apply_backspace("line1\n\bX") == "line1\nX", "\\b does not cross \\n"

    def test_no_control_is_identity(self):
        """Text without BS or DEL passes through unchanged."""
        assert apply_backspace("plain text") == "plain text", "no-op without \\b/DEL"

    def test_reader_resolves_backspace_in_line(self):
        """A progress readout rewritten in place with BS emits only its final value."""
        # Arrange - a device rewrites a progress readout in place.
        reader = SerialReader()  # auto

        # Act
        result = reader.process(b"25%\b\b\b100%\n")

        # Assert
        assert result.lines == ["100%"], "backspaces erase 25% before 100% is written"


class TestSerialReaderCapture:
    def test_binary_capture_consumes_data(self):
        """An active binary capture takes the raw bytes, and nothing reaches the display."""

        # Arrange - mock capture engine
        class MockCapture:
            active = True
            mode = "bin"
            fed = []

            def feed_bytes(self, data):
                self.fed.append(data)
                return False

        cap = MockCapture()
        reader = SerialReader(capture=cap)

        # Act
        result = reader.process(b"\x01\x02\x03")

        # Assert
        assert result.lines == [], "no display output"
        assert cap.fed == [b"\x01\x02\x03"], "data went to capture"

    def test_capture_target_reached(self):
        """A capture reporting its target met sets capture_target_reached on the result."""

        # Arrange
        class MockCapture:
            active = True
            mode = "bin"

            def feed_bytes(self, data):
                return True  # target reached

        reader = SerialReader(capture=MockCapture())

        # Act
        result = reader.process(b"\x01\x02")

        # Assert
        assert result.capture_target_reached is True, "capture target reached"

    def test_text_capture_not_consumed(self):
        """Text-mode capture does not intercept in the reader; lines still reach the display."""

        # Arrange - text mode capture doesn't intercept in reader
        class MockCapture:
            active = True
            mode = "text"

        reader = SerialReader(capture=MockCapture())

        # Act
        result = reader.process(b"hello\r\n")

        # Assert
        assert result.lines == ["hello"], "passed through to display"

    @pytest.mark.rule("rx-every-line-delivered")
    def test_a_binary_capture_flushes_the_partial_line_before_it(self):
        """A partial line held when a binary capture starts is flushed, not glued to the line after the capture."""

        # Arrange
        class MockCapture:
            active = False
            mode = "bin"

            def __init__(self) -> None:
                self.fed: list[bytes] = []

            def feed_bytes(self, data):
                self.fed.append(data)
                return False

        cap = MockCapture()
        reader = SerialReader(capture=cap)
        reader.process(b"temp=2")

        # Act -- the capture starts, takes its bytes, ends
        cap.active = True
        at_start = reader.process(b"\x01\x02").lines
        cap.active = False
        after = reader.process(b"next\r\n").lines

        # Assert
        assert at_start == ["temp=2"], "the line before the capture reached no consumer"
        assert cap.fed == [b"\x01\x02"], "the capture still gets exactly its bytes"
        assert after == ["next"], "the held partial was glued to the first line after the capture"


class TestSerialReaderClaimed:
    def test_display_suppressed_when_claimed(self):
        """While a command has claimed the serial port, received lines skip the display."""
        # Arrange
        reader = SerialReader(serial_claimed=lambda: True)

        # Act
        result = reader.process(b"hello\r\n")

        # Assert
        assert result.lines == [], "display suppressed while serial claimed"

    def test_display_not_suppressed_when_not_claimed(self):
        """With the serial port unclaimed, received lines reach the display as normal."""
        # Arrange
        reader = SerialReader(serial_claimed=lambda: False)

        # Act
        result = reader.process(b"hello\r\n")

        # Assert
        assert result.lines == ["hello"], "display normal when not claimed"

    @pytest.mark.rule("rx-every-line-delivered")
    def test_a_partial_line_held_when_a_claim_starts_is_flushed(self):
        """Text that arrived just before a claim reaches the consumers, and the claimed bytes do not."""
        # Arrange
        claim = _Claim()
        reader = SerialReader(serial_claimed=claim)
        reader.process(b"temp=21")

        # Act -- the claim starts well inside the 200 ms silence flush
        claim.held = True
        result = reader.process(b"\x01\x02reply")

        # Assert
        assert result.lines == ["temp=21"], (
            "the line that arrived before the claim was dropped with the claimed bytes"
        )

    @pytest.mark.rule("rx-every-line-delivered")
    def test_two_claims_in_a_row_each_flush_once_and_hold_nothing(self):
        """Each claim flushes its own partial once, a long claimed run accumulates nothing, and the line after is clean."""
        # Arrange
        claim = _Claim()
        reader = SerialReader(serial_claimed=claim)

        # Act -- two claims, the second held across a long unterminated run
        reader.process(b"first")
        claim.held = True
        first_flush = reader.process(b"XX").lines
        claim.held = False
        reader.process(b"second")
        claim.held = True
        second_flush = reader.process(b"YY").lines
        held_lines = [line for _ in range(200) for line in reader.process(b"ZZZZ").lines]
        claim.held = False
        after = reader.process(b"after\r\n").lines

        # Assert
        assert first_flush == ["first"], "the first claim flushes its partial"
        assert second_flush == ["second"], "the second claim flushes its own, not the first's again"
        assert held_lines == [], "claimed bytes reach no consumer"
        assert after == ["after"], "claimed bytes were held and glued to the next line"


class TestSerialReaderReset:
    def test_reset_clears_buffer(self):
        """A reset discards the buffered partial line so it cannot prefix the next one."""
        # Arrange
        reader = SerialReader()
        reader.process(b"partial")

        # Act
        reader.reset()
        result = reader.process(b"new\r\n")

        # Assert
        assert result.lines == ["new"], "no leftover from before reset"


@pytest.mark.timing
class TestWaitForIdleUsesTheReaderClock:
    """``in_waiting`` is not a silence signal while a reader is draining it.

    The background reader consumes the port continuously, so between two
    lines of a streaming response ``in_waiting`` reads 0 -- and the old
    implementation counted that as silence and returned mid-response.
    Callers sequencing commands on it then talked over the device
    (docs/review/2026-08-19-v0.74.0-opus-5.md, finding T10).
    """

    def test_does_not_report_idle_while_data_is_still_arriving(self):
        """The wait outlasts a 0.3s stream plus one gap while in_waiting reads 0 throughout."""

        # Arrange -- a port whose in_waiting is ALWAYS 0 (a reader just drained
        # it) while the device is in fact still streaming: the rx clock keeps
        # advancing.
        class DrainedPort:
            is_open = True
            in_waiting = 0

            def write(self, data):
                pass

        now = [time.monotonic()]
        sp = SerialPort(
            port=DrainedPort(),
            rx_queue=queue.Queue(),
            last_rx=lambda: now[0],
        )

        def keep_streaming():
            # Device still talking for ~0.3s, then goes quiet.
            for _ in range(30):
                now[0] = time.monotonic()
                time.sleep(0.01)

        streamer = threading.Thread(target=keep_streaming, daemon=True)
        streamer.start()

        # Act
        started = time.monotonic()
        sp.wait_for_idle(timeout_ms=100, max_wait_s=3.0)
        elapsed = time.monotonic() - started
        streamer.join(2)

        # Assert -- must outlast the stream plus the silence gap, not return
        # immediately on a drained buffer.
        assert elapsed >= 0.3, (
            f"returned after {elapsed:.3f}s while the device was still "
            f"streaming; wait_for_idle must key off the reader's last-RX "
            f"clock, not the drained in_waiting"
        )

    def test_waits_a_full_gap_even_when_the_reply_has_not_started(self):
        """A stale clock must not be mistaken for silence.

        The engine's last-RX stamp still holds the PREVIOUS response's time
        when a command has been sent but the device has not begun answering.
        Returning then makes the caller talk over the reply it is waiting
        for -- the CLI gold file caught exactly that interleaving.
        """

        # Arrange -- clock is 5s stale; no reply has begun.
        class DrainedPort:
            is_open = True
            in_waiting = 0

            def write(self, data):
                pass

        stale = time.monotonic() - 5.0
        sp = SerialPort(port=DrainedPort(), rx_queue=queue.Queue(), last_rx=lambda: stale)

        # Act
        started = time.monotonic()
        sp.wait_for_idle(timeout_ms=150, max_wait_s=3.0)
        elapsed = time.monotonic() - started

        # Assert -- one full quiet gap measured from the CALL, not from the
        # stale stamp.
        assert elapsed >= 0.15, (
            f"returned after {elapsed:.3f}s on a stale clock; wait_for_idle "
            f"must floor the idle window at the call time so a reply that has "
            f"not started yet is not read as silence"
        )

    def test_returns_once_the_device_goes_quiet(self):
        """A quiet reader clock ends the wait one gap after the call, not at max_wait_s."""

        # Arrange -- rx clock frozen in the past: already idle.
        class DrainedPort:
            is_open = True
            in_waiting = 0

            def write(self, data):
                pass

        stale = time.monotonic() - 1.0
        sp = SerialPort(port=DrainedPort(), rx_queue=queue.Queue(), last_rx=lambda: stale)

        # Act
        started = time.monotonic()
        sp.wait_for_idle(timeout_ms=100, max_wait_s=3.0)
        elapsed = time.monotonic() - started

        # Assert -- returns promptly rather than burning max_wait_s.
        assert 0.1 <= elapsed < 0.6, (
            f"should return one gap after the call once quiet, took {elapsed:.3f}s"
        )

    def test_without_a_reader_the_port_buffer_is_still_used(self):
        """Without a last_rx provider, in_waiting is still the idle signal and still works."""
        # Arrange -- no last_rx provider means nothing is draining the port,
        # so in_waiting is the honest signal and must still work.
        fake = FakeSerial()
        sp = SerialPort(port=fake, rx_queue=queue.Queue())

        # Act
        started = time.monotonic()
        sp.wait_for_idle(timeout_ms=50, max_wait_s=1.0)
        elapsed = time.monotonic() - started

        # Assert
        assert elapsed < 1.0, "an idle port should return before max_wait_s"


class TestUnterminatedStreamIsBounded:
    """E4: a stream that never terminates a line made every chunk cost more.

    ``apply_backspace``, the clear-screen search and ``split_rx_lines`` each
    walk the whole pending buffer, so an undelimited stream is quadratic in
    the bytes received -- on the reader thread, where a stall costs data.
    """

    def test_the_buffer_flushes_at_the_cap(self):
        """An undelimited stream flushes cap-length lines and keeps the buffer under the cap."""
        # Arrange
        reader = SerialReader()
        chunk = b"A" * 4096
        sent = 0

        # Act -- stream past the cap with no terminator anywhere
        emitted: list[str] = []
        while sent < RX_LINE_MAX_CHARS + 8192:
            emitted.extend(reader.process(chunk).lines)
            sent += len(chunk)

        # Assert
        assert emitted, (
            "an undelimited stream must surface as lines at the cap, not "
            "accumulate forever in the reader's buffer"
        )
        actual = len(emitted[0])
        assert actual == RX_LINE_MAX_CHARS, (
            f"the flushed line should be exactly the cap, got {actual}"
        )
        assert len(reader._buf) < RX_LINE_MAX_CHARS, (
            "what is left over after a flush is below the cap again, so the "
            "per-chunk scan stays bounded"
        )

    def test_terminated_lines_are_untouched(self):
        """Normal CRLF-terminated input is unaffected by the cap and leaves nothing pending."""
        # Arrange -- the ordinary case must not change
        reader = SerialReader()

        # Act
        result = reader.process(b"alpha\r\nbeta\r\n")

        # Assert
        assert result.lines == ["alpha", "beta"], "normal splitting is unaffected"
        assert reader._buf == "", "nothing pending after a clean terminator"


@pytest.mark.timing
@pytest.mark.rule("frame-carry-kept")
def test_a_reply_cut_by_the_timeout_is_returned_and_nothing_is_held():
    """A device that never pauses for the gap: the timeout returns every byte that came, and carries none."""
    # Arrange -- a chunk every 5 ms, well inside the 50 ms gap
    sent: list[bytes] = []

    def next_chunk() -> bytes:
        time.sleep(0.005)
        sent.append(b"x")
        return b"x"

    # Act
    frame, carry = read_frame(next_chunk, b"", timeout_ms=100, frame_gap_ms=50)

    # Assert
    assert frame == b"".join(sent), "what arrived before the timeout, not dropped"
    assert carry == b"", (
        "nothing held for the next read, so a stream that never pauses cannot grow it"
    )


# ── FrameCollector ─────────────────────────────────────────────────────────


class TestFrameCollector:
    def test_single_frame_via_flush(self):
        """Data fed, then flushed after timeout."""
        fc = FrameCollector(timeout_ms=50)
        # Assign
        result_feed = fc.feed(b"\x01\x02\x03", now=0.0)
        result_flush_early = fc.flush(now=0.030)
        result_flush_after = fc.flush(now=0.060)
        # Assert
        assert result_feed is None, "no frame yet on first feed"
        assert result_flush_early is None, "not enough silence"
        assert result_flush_after == b"\x01\x02\x03", "frame complete"

    def test_accumulated_frame(self):
        """Multiple feeds within timeout combine into one frame."""
        fc = FrameCollector(timeout_ms=50)
        fc.feed(b"\x01\x02", now=0.0)
        fc.feed(b"\x03\x04", now=0.020)  # within timeout
        result = fc.flush(now=0.080)
        assert result == b"\x01\x02\x03\x04", "feeds within timeout should combine"

    def test_two_frames(self):
        """Gap between feeds produces two separate frames."""
        fc = FrameCollector(timeout_ms=50)
        # Assign
        fc.feed(b"\x01\x02", now=0.0)
        # Second feed after timeout gap - triggers emit of first frame
        frame1 = fc.feed(b"\x03\x04", now=0.100)
        frame2 = fc.flush(now=0.200)
        # Assert
        assert frame1 == b"\x01\x02", "first frame emitted on gap detection"
        assert frame2 == b"\x03\x04", "second frame emitted on flush"

    def test_reset_clears_buffer(self):
        """reset() discards buffered bytes so a later flush emits no stale frame."""
        fc = FrameCollector(timeout_ms=50)
        fc.feed(b"\x01\x02", now=0.0)
        assert fc.pending == 2, "pending should reflect buffered bytes"
        fc.reset()
        assert fc.pending == 0, "reset should clear pending count"
        assert fc.flush(now=1.0) is None, "flush after reset should return None"

    def test_flush_no_data(self):
        """Flushing an idle collector returns None, not an empty frame."""
        fc = FrameCollector(timeout_ms=50)
        assert fc.flush(now=1.0) is None, "flush with no data should return None"

    def test_pending_property(self):
        """pending counts buffered bytes, starting from zero."""
        fc = FrameCollector(timeout_ms=50)
        assert fc.pending == 0, "initial pending should be 0"
        fc.feed(b"\x01\x02\x03", now=0.0)
        assert fc.pending == 3, "pending should be 3 after feeding 3 bytes"
