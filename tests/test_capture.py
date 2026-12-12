"""Tests for CaptureEngine - file capture state machine."""

import struct
import threading
import time
from pathlib import Path

import pytest

from termapy.capture import (
    CaptureEngine,
    CaptureProgress,
    CaptureResult,
    format_capture_result,
)
from termapy.protocol.core import parse_format_spec

# -- Lifecycle -----------------------------------------------------------------


class TestLifecycle:
    def test_inactive_by_default(self):
        """A fresh engine is idle with an empty mode until start() is called."""
        # Arrange
        engine = CaptureEngine()

        # Assert
        assert engine.active is False, "no capture running"
        assert engine.mode == "", "no mode"

    def test_start_text_capture(self, tmp_path):
        """A text start with a duration opens the file and switches the engine to text mode."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.txt"

        # Act
        result = engine.start(path=path, file_mode="w", mode="text", duration=5.0)

        # Assert
        assert result is True, "started successfully"
        assert engine.active is True, "capture running"
        assert engine.mode == "text", "text mode"

    def test_start_bin_capture(self, tmp_path):
        """A binary start with a byte target opens the file in bin mode."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.bin"

        # Act
        result = engine.start(
            path=path,
            file_mode="wb",
            mode="bin",
            target_bytes=100,
        )

        # Assert
        assert result is True, "started successfully"
        assert engine.mode == "bin", "binary mode"

    def test_start_fails_when_active(self, tmp_path):
        """A second start while a capture runs is refused rather than replacing it."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.txt"
        engine.start(path=path, file_mode="w", mode="text", duration=5.0)

        # Act
        result = engine.start(path=path, file_mode="w", mode="text", duration=5.0)

        # Assert
        assert result is False, "cannot start while active"

    def test_start_fails_bad_path(self, tmp_path):
        """An unopenable path makes start() return False instead of raising."""
        # Arrange
        engine = CaptureEngine()
        bad_path = tmp_path / "nonexistent" / "deeply" / "nested" / "\0invalid"

        # Act
        result = engine.start(path=bad_path, file_mode="w", mode="text", duration=5.0)

        # Assert
        assert result is False, "cannot open file"

    def test_stop_returns_none_when_inactive(self):
        """Stopping an idle engine is a no-op that returns None, not an empty result."""
        # Arrange
        engine = CaptureEngine()

        # Act
        result = engine.stop()

        # Assert
        assert result is None, "nothing to stop"

    def test_stop_returns_result(self, tmp_path):
        """stop() returns a CaptureResult for the open file and leaves the engine idle."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.txt"
        engine.start(path=path, file_mode="w", mode="text", duration=5.0)

        # Act
        result = engine.stop()

        # Assert
        assert isinstance(result, CaptureResult), "returns result"
        assert result.path == path, "correct path"
        assert result.byte_count == 0, "no data fed"
        assert engine.active is False, "now inactive"

    def test_stop_calls_on_complete(self, tmp_path):
        """stop() hands its result to on_complete exactly once."""
        # Arrange
        results = []
        engine = CaptureEngine(on_complete=results.append)
        path = tmp_path / "out.txt"
        engine.start(path=path, file_mode="w", mode="text", duration=5.0)

        # Act
        engine.stop()

        # Assert
        assert len(results) == 1, "callback fired"
        assert results[0].path == path, "correct result"


# -- Text capture --------------------------------------------------------------


class TestTextCapture:
    def test_feed_text_writes_lines(self, tmp_path):
        """Each fed line lands newline-terminated and the byte count is the file's size."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.txt"
        engine.start(path=path, file_mode="w", mode="text", duration=5.0)

        # Act
        engine.feed_text(["hello", "world"])
        result = engine.stop()

        # Assert
        actual = path.read_text()
        assert actual == "hello\nworld\n", "lines written with newlines"
        assert isinstance(result, CaptureResult), "stop returns a result"
        assert result.byte_count == path.stat().st_size, "the count is the bytes on disk"

    def test_the_byte_count_is_bytes_on_disk_capture_after_capture(self, tmp_path):
        """A text capture counts encoded bytes and the platform line ending, not characters, in every capture."""
        # Arrange -- multi-byte UTF-8, two lines in one batch, an embedded LF
        engine = CaptureEngine()
        batches = [["temp=21°C", "Ω ok"], ["a\nb"]]
        counts: list[tuple[int, int]] = []

        # Act -- two captures in a row, the second appending to the first's file
        path = tmp_path / "out.txt"
        for file_mode, lines in zip(("w", "a"), batches):
            before = path.stat().st_size if path.exists() else 0
            engine.start(path=path, file_mode=file_mode, mode="text", duration=5.0)
            engine.feed_text(lines)
            result = engine.stop()
            assert result is not None, "stop returns a result"
            counts.append((result.byte_count, path.stat().st_size - before))

        # Assert
        for actual, expected in counts:
            assert actual == expected, (
                "the count was characters, or missed the CR the text-mode file adds on Windows"
            )

    def test_feed_text_ignored_when_inactive(self, tmp_path):
        """Text fed with no capture running is dropped without raising."""
        # Arrange
        engine = CaptureEngine()

        # Act - should not raise
        engine.feed_text(["hello"])

    def test_feed_text_ignored_in_bin_mode(self, tmp_path):
        """A binary capture ignores text lines, so they never count toward its bytes."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.bin"
        engine.start(path=path, file_mode="wb", mode="bin", target_bytes=100)

        # Act
        engine.feed_text(["hello"])
        result = engine.stop()

        # Assert
        assert isinstance(result, CaptureResult), "stop returns a result"
        assert result.byte_count == 0, "text not fed to bin capture"

    def test_append_mode(self, tmp_path):
        """File mode "a" keeps the existing content and appends after it."""
        # Arrange
        path = tmp_path / "out.txt"
        path.write_text("existing\n")
        engine = CaptureEngine()
        engine.start(path=path, file_mode="a", mode="text", duration=5.0)

        # Act
        engine.feed_text(["new line"])
        engine.stop()

        # Assert
        actual = path.read_text()
        assert actual == "existing\nnew line\n", "appended"


# -- Binary capture (raw) -----------------------------------------------------


class TestBinaryRawCapture:
    def test_feed_bytes_raw(self, tmp_path):
        """Raw bytes from several feeds are written verbatim and counted in full."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.bin"
        engine.start(path=path, file_mode="wb", mode="bin", target_bytes=10)

        # Act
        engine.feed_bytes(b"\x01\x02\x03\x04\x05")
        engine.feed_bytes(b"\x06\x07\x08\x09\x0a")

        # Assert - target reached, but caller must call stop
        result = engine.stop()
        actual = path.read_bytes()
        assert actual == b"\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a", "all bytes written"
        assert isinstance(result, CaptureResult), "stop returns a result"
        assert result.byte_count == 10, "byte count matches"

    def test_feed_bytes_returns_true_at_target(self, tmp_path):
        """feed_bytes returns True only on the feed that reaches the byte target."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.bin"
        engine.start(path=path, file_mode="wb", mode="bin", target_bytes=5)

        # Act
        result1 = engine.feed_bytes(b"\x01\x02\x03")
        result2 = engine.feed_bytes(b"\x04\x05\x06\x07")

        # Assert
        assert result1 is False, "not yet at target"
        assert result2 is True, "target reached"

    def test_feed_bytes_trims_to_target(self, tmp_path):
        """Bytes past the target are discarded, so the file never over-captures."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.bin"
        engine.start(path=path, file_mode="wb", mode="bin", target_bytes=3)

        # Act
        engine.feed_bytes(b"\x01\x02\x03\x04\x05")
        engine.stop()

        # Assert
        actual = path.read_bytes()
        assert actual == b"\x01\x02\x03", "trimmed to target"

    def test_feed_bytes_ignored_when_inactive(self):
        """Bytes fed with no capture running are dropped and never signal a stop."""
        # Arrange
        engine = CaptureEngine()

        # Act - should not raise
        result = engine.feed_bytes(b"\x01\x02")

        # Assert
        assert result is False, "feed_bytes returns False when inactive"


# -- Binary capture (format spec) ---------------------------------------------


class TestBinaryFormatCapture:
    def _make_columns(self):
        """Create a simple format spec: two unsigned 16-bit big-endian columns."""
        from termapy.protocol import parse_format_spec

        return parse_format_spec("A:U1-2 B:U3-4")

    def test_format_spec_csv(self, tmp_path):
        """A format spec decodes each record into a CSV row under a column-name header."""
        # Arrange
        columns = self._make_columns()
        engine = CaptureEngine()
        path = tmp_path / "out.csv"
        engine.start(
            path=path,
            file_mode="w",
            mode="bin",
            target_bytes=8,
            columns=columns,
            record_size=4,
            sep=",",
        )

        # Act - two 4-byte records
        record1 = struct.pack(">HH", 100, 200)
        record2 = struct.pack(">HH", 300, 400)
        engine.feed_bytes(record1 + record2)
        engine.stop()

        # Assert
        actual_lines = path.read_text().strip().split("\n")
        assert actual_lines[0] == "A,B", "header row"
        assert actual_lines[1] == "100,200", "first record"
        assert actual_lines[2] == "300,400", "second record"

    def test_format_spec_tab_separated(self, tmp_path):
        """sep sets the delimiter for both the header and the decoded rows."""
        # Arrange
        columns = self._make_columns()
        engine = CaptureEngine()
        path = tmp_path / "out.tsv"
        engine.start(
            path=path,
            file_mode="w",
            mode="bin",
            target_bytes=4,
            columns=columns,
            record_size=4,
            sep="\t",
        )

        # Act
        record = struct.pack(">HH", 42, 99)
        engine.feed_bytes(record)
        engine.stop()

        # Assert
        actual_lines = path.read_text().strip().split("\n")
        assert actual_lines[0] == "A\tB", "tab-separated header"
        assert actual_lines[1] == "42\t99", "tab-separated values"

    def test_echo_callback(self, tmp_path):
        """With echo on, each decoded row is also sent to on_echo for display."""
        # Arrange
        columns = self._make_columns()
        echoed = []
        engine = CaptureEngine(on_echo=echoed.append)
        path = tmp_path / "out.csv"
        engine.start(
            path=path,
            file_mode="w",
            mode="bin",
            target_bytes=4,
            columns=columns,
            record_size=4,
            echo=True,
        )

        # Act
        record = struct.pack(">HH", 1, 2)
        engine.feed_bytes(record)
        engine.stop()

        # Assert
        assert len(echoed) >= 1, "echo callback fired"
        assert "1" in echoed[-1], "contains value"


# -- Hex mode ------------------------------------------------------------------


class TestHexCapture:
    def test_hex_text_to_bytes(self, tmp_path):
        """In hex mode, ASCII hex text from the device is decoded to the raw bytes."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.bin"
        engine.start(
            path=path,
            file_mode="wb",
            mode="bin",
            target_bytes=3,
            hex_mode=True,
        )

        # Act - feed hex-encoded text lines
        engine.feed_bytes(b"01 02 03\n")
        engine.stop()

        # Assert
        actual = path.read_bytes()
        assert actual == b"\x01\x02\x03", "hex decoded"

    def test_hex_partial_lines(self, tmp_path):
        """Hex text split across reads is buffered until the line completes."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.bin"
        engine.start(
            path=path,
            file_mode="wb",
            mode="bin",
            target_bytes=3,
            hex_mode=True,
        )

        # Act - partial line, then rest
        engine.feed_bytes(b"01 02")
        engine.feed_bytes(b" 03\n")
        engine.stop()

        # Assert
        actual = path.read_bytes()
        assert actual == b"\x01\x02\x03", "reassembled from partial lines"

    def test_last_line_without_newline_is_kept(self, tmp_path):
        """A final hex line the device never terminated is decoded at stop, not dropped."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.bin"
        engine.start(path=path, file_mode="wb", mode="bin", target_bytes=0, hex_mode=True)

        # Act
        engine.feed_bytes(b"01 02\n03 04")
        engine.stop()

        # Assert
        assert path.read_bytes() == b"\x01\x02\x03\x04", "the unterminated 03 04 is still a line"

    @pytest.mark.rule("hex-capture-refuses-non-hex")
    def test_a_non_hex_line_aborts_the_capture(self, tmp_path):
        """A line that is not hex stops the capture with the line named; dropping it silently misframed every record after it."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.bin"
        engine.start(path=path, file_mode="wb", mode="bin", target_bytes=0, hex_mode=True)

        # Act
        actual_stop = engine.feed_bytes(b"01 02\nREADY\n03 04\n")
        result = engine.stop()

        # Assert
        assert actual_stop is True, "the caller is told to stop"
        assert result is not None and result.error == "Invalid hex line: 'READY'"
        assert path.read_bytes() == b"\x01\x02", "what came before the bad line is kept"

    def test_a_multi_byte_0x_word_aborts_the_capture(self, tmp_path):
        """A device line like 0xDEADBEEF is refused like any non-hex line: a 0x prefix marks one byte, and a word's byte order is unstated."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.bin"
        engine.start(path=path, file_mode="wb", mode="bin", target_bytes=0, hex_mode=True)

        # Act
        actual_stop = engine.feed_bytes(b"0x01 0x02\n0xDEADBEEF\n")
        result = engine.stop()

        # Assert
        assert actual_stop is True, "the caller is told to stop"
        assert result is not None and result.error == "Invalid hex line: '0xDEADBEEF'"
        assert path.read_bytes() == b"\x01\x02", "single 0x bytes are fine; the word is the refusal"

    def test_a_stream_without_newlines_aborts(self, tmp_path):
        """Hex mode refuses a stream that never sends a newline instead of buffering it without bound."""
        # Arrange
        engine = CaptureEngine()
        engine.start(
            path=tmp_path / "out.bin", file_mode="wb", mode="bin", target_bytes=0, hex_mode=True
        )

        # Act
        actual_stop = engine.feed_bytes(b"0" * 5000)
        result = engine.stop()

        # Assert
        assert actual_stop is True, "the caller is told to stop"
        assert result is not None and result.error.startswith("Hex line exceeds")


class TestFormattedHeaderAfterPadding:
    def test_header_written_when_the_first_column_is_padding(self, tmp_path):
        """Pad:_1 Temp:U2 writes the Temp header; pairing the padding-free headers with every column used to drop it."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.csv"
        engine.start(
            path=path,
            file_mode="w",
            mode="bin",
            target_bytes=4,
            columns=parse_format_spec("Pad:_1 Temp:U2"),
            record_size=2,
        )

        # Act
        engine.feed_bytes(b"\x00\x05\x00\x06")
        engine.stop()

        # Assert
        assert path.read_text(encoding="utf-8").splitlines() == ["Temp", "5", "6"]


# -- Progress ------------------------------------------------------------------


class TestProgress:
    def test_progress_inactive(self):
        """An idle engine reports no progress at all, not a zeroed snapshot."""
        # Arrange
        engine = CaptureEngine()

        # Act
        prog = engine.get_progress()

        # Assert
        assert prog is None, "no progress when inactive"

    def test_progress_bin_mode(self, tmp_path):
        """Binary progress reports the mode, byte target and file name."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.bin"
        engine.start(path=path, file_mode="wb", mode="bin", target_bytes=100)
        engine.feed_bytes(b"\x00" * 50)

        # Act
        prog = engine.get_progress()

        # Assert
        assert isinstance(prog, CaptureProgress), "returns CaptureProgress"
        assert prog.mode == "bin", "mode is bin"
        assert prog.target_bytes == 100, "target_bytes matches"
        assert prog.path_name == "out.bin", "path_name matches"

    def test_progress_text_mode(self, tmp_path):
        """Text progress reports a positive countdown while the duration runs."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.txt"
        engine.start(path=path, file_mode="w", mode="text", duration=10.0)

        # Act
        prog = engine.get_progress()

        # Assert
        assert isinstance(prog, CaptureProgress), "returns CaptureProgress"
        assert prog.mode == "text", "mode is text"
        assert prog.remaining_s > 0, "still counting down"


# -- CaptureResult ------------------------------------------------------------


class TestCaptureResult:
    def test_size_label_bytes(self):
        """A size under 1 KB is labeled in plain bytes."""
        # Arrange
        result = CaptureResult(path=Path("test.bin"), byte_count=500, raw=True)

        # Assert
        assert result.size_label == "500 B", "size_label uses the shared format_size"

    def test_size_label_kb(self):
        """A size of 1 KB or more is labeled in KB with one decimal."""
        # Arrange
        result = CaptureResult(path=Path("test.bin"), byte_count=2048, raw=True)

        # Assert
        assert result.size_label == "2.0 KB", "size_label shows KB"


class TestFormatCaptureResult:
    """The single owner of the 'Capture complete/aborted' status line
    (shared by the TUI, capture_view, CLI, and MCP frontends)."""

    def test_complete_is_green(self):
        """A clean result reads as complete with size and elapsed time, in green."""
        # Arrange
        result = CaptureResult(path=Path("out.csv"), byte_count=2048, raw=False, elapsed_s=3.2)

        # Act
        text, color = format_capture_result(result)

        # Assert
        assert text == "Capture complete: out.csv (2.0 KB in 3.2s)", "size and wall time"
        assert color == "green", "complete is green"

    def test_complete_names_the_lines(self):
        """A capture with lines names them between the size and the time, singular for one."""
        # Arrange
        many = CaptureResult(
            path=Path("out.txt"), byte_count=2048, raw=True, elapsed_s=3.2, lines=3
        )
        one = CaptureResult(path=Path("out.txt"), byte_count=2048, raw=True, elapsed_s=3.2, lines=1)

        # Act
        actual = [format_capture_result(result)[0] for result in (many, one)]

        # Assert
        expected = [
            "Capture complete: out.txt (2.0 KB, 3 lines in 3.2s)",
            "Capture complete: out.txt (2.0 KB, 1 line in 3.2s)",
        ]
        assert actual == expected

    def test_aborted_is_red(self):
        """A result with an error reads as aborted, shows the error not the size, in red."""
        # Arrange -- a non-empty error marks an aborted capture
        result = CaptureResult(path=Path("out.csv"), byte_count=10, raw=False, error="disk full")

        # Act
        text, color = format_capture_result(result)

        # Assert -- abort surfaces the error, not the size
        assert text == "Capture aborted: disk full (out.csv)", "aborted text"
        assert color == "red", "aborted is red"


# -- Write-failure handling (bug 5) --------------------------------------------


class _RaisingFile:
    """Fake file handle whose write() raises OSError, e.g. the capture target
    disk fills up or removable media is yanked mid-capture."""

    def __init__(self) -> None:
        self.closed = False

    def write(self, *_args) -> int:
        raise OSError("simulated write failure")

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


class TestWriteFailure:
    def test_text_write_failure_signals_stop_and_records_error(self, tmp_path):
        """A text write OSError tells the caller to stop and is kept on the result."""
        # Arrange
        engine = CaptureEngine()
        engine.start(path=tmp_path / "out.txt", file_mode="w", mode="text", duration=5.0)
        engine._fh = _RaisingFile()  # ty: ignore[invalid-assignment] -- media vanishes mid-capture

        # Act
        actual_stop = engine.feed_text(["hello"])
        result = engine.stop()

        # Assert
        assert actual_stop is True, "feed_text signals the caller to stop on write error"
        assert result is not None, "stop returns a result"
        assert "simulated write failure" in result.error, "write error surfaced on result"

    def test_bin_write_failure_signals_stop_and_records_error(self, tmp_path):
        """A failed binary flush signals stop even with no byte target to reach."""
        # Arrange -- no byte target, so only a write error can signal stop
        engine = CaptureEngine()
        engine.start(path=tmp_path / "out.bin", file_mode="wb", mode="bin", target_bytes=0)
        engine._fh = _RaisingFile()  # ty: ignore[invalid-assignment] -- a file that fails on write

        # Act -- 4096 bytes triggers the periodic flush, which fails
        actual_stop = engine.feed_bytes(b"\x00" * 4096)
        result = engine.stop()

        # Assert
        assert actual_stop is True, "feed_bytes signals stop so the host releases the claim"
        assert result is not None, "stop returns the finished capture"
        assert "simulated write failure" in result.error, "write error surfaced on result"

    def test_successful_capture_has_no_error(self, tmp_path):
        """A clean write neither signals stop nor leaves an error on the result."""
        # Arrange
        engine = CaptureEngine()
        engine.start(path=tmp_path / "ok.txt", file_mode="w", mode="text", duration=5.0)

        # Act
        actual_stop = engine.feed_text(["hello"])
        result = engine.stop()

        # Assert
        assert actual_stop is False, "no stop signal on a clean write"
        assert result is not None, "stop returns the finished capture"
        assert result.error == "", "no error on a successful capture"


class TestFormattedFlushKeepsPartialRecord:
    """A structured capture keeps the partial record at the tail of each 4 KB flush.

    ``_flush_bin`` wrote the whole-record prefix and then cleared the WHOLE
    buffer, so the 1..record_size-1 bytes of a record straddling the flush
    were dropped: every later row was shifted and the running byte count
    fell short of ``target_bytes`` for good -- ``records=N`` never stopped
    (docs/review/2026-10-10-v0.76.0-fable-5.1.md, C1).  Only a chunk length
    that is a multiple of the record size was safe, which is why the
    4-byte-record tests above never saw it.
    """

    RECORD = 3  # divides neither 4096 nor the 100-byte chunks below

    @staticmethod
    def _records(count: int) -> bytes:
        """Record k is the byte k repeated, so a shifted row is visible as mixed values."""
        return b"".join(bytes([k & 0xFF] * 3) for k in range(count))

    def test_rows_stay_aligned_across_flushes(self, tmp_path):
        """2000 three-byte records fed in 100-byte chunks decode to 2000 rows of x,x,x."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.csv"
        columns = parse_format_spec("A:U1 B:U2 C:U3")
        engine.start(path=path, file_mode="w", mode="bin", columns=columns, record_size=self.RECORD)
        data = self._records(2000)

        # Act
        for offset in range(0, len(data), 100):
            engine.feed_bytes(data[offset : offset + 100])
        engine.stop()

        # Assert
        rows = path.read_text().splitlines()[1:]  # after the A,B,C header
        misframed = [row for row in rows if len(set(row.split(","))) != 1]
        assert len(rows) == 2000, f"every record written, got {len(rows)}"
        assert misframed == [], f"rows shifted after a flush: {misframed[:3]}"

    def test_record_target_is_reached_and_counted(self, tmp_path):
        """records=N stops at exactly N records and byte_count is N * record_size."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.csv"
        columns = parse_format_spec("A:U1 B:U2 C:U3")
        target = 2000 * self.RECORD
        engine.start(
            path=path,
            file_mode="w",
            mode="bin",
            columns=columns,
            record_size=self.RECORD,
            target_bytes=target,
        )
        data = self._records(2100)

        # Act
        reached = False
        for offset in range(0, len(data), 100):
            if engine.feed_bytes(data[offset : offset + 100]):
                reached = True
                break
        result = engine.stop()

        # Assert
        assert reached is True, "the target is reported -- partial tails no longer undercount"
        assert result is not None and result.byte_count == target, "byte_count is the whole target"
        assert len(path.read_text().splitlines()) == 2001, "2000 rows plus the header"


class TestBinaryTargetAboveFlushSize:
    """A byte target larger than the 4 KB flush threshold must still stop.

    ``feed_bytes`` compared the target against ``len(self._buf)`` -- the
    buffer SINCE THE LAST FLUSH -- while ``_flush_bin`` clears that buffer
    every 4096 bytes.  Any target above 4096 was therefore unreachable and
    ``/cap.bin <file> bytes=N`` ran until a duration or a manual /cap.stop
    (docs/review/2026-08-19-v0.74.0-opus-5.md, finding T17).
    """

    def test_target_above_flush_threshold_is_reached(self, tmp_path):
        """A 10000-byte target is reached, counted on the running total, not the buffer."""
        # Arrange -- 10000 > the 4096 internal flush point.
        engine = CaptureEngine()
        path = tmp_path / "out.bin"
        target = 10000
        engine.start(path=path, file_mode="wb", mode="bin", target_bytes=target)

        # Act -- feed in 1 KB chunks, as the reader does.
        reached_after = None
        for i in range(1, 21):
            if engine.feed_bytes(b"X" * 1024):
                reached_after = i * 1024
                break

        # Assert
        assert reached_after is not None, (
            f"capture never reported reaching its {target}-byte target after "
            f"20 KB -- the target is compared against the post-flush buffer "
            f"instead of the running total, so any target above 4096 is "
            f"unreachable"
        )
        engine.stop()

    def test_captured_file_is_exactly_the_target_size(self, tmp_path):
        """Past several flushes the file and byte_count stop exactly at the target."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.bin"
        target = 10000
        engine.start(path=path, file_mode="wb", mode="bin", target_bytes=target)

        # Act -- keep feeding past the target; the engine must not over-capture.
        for _ in range(20):
            if engine.feed_bytes(b"Y" * 1024):
                break
        result = engine.stop()

        # Assert
        actual = path.stat().st_size
        assert actual == target, f"file should hold exactly {target} bytes, got {actual}"
        assert result is not None and result.byte_count == target, (
            f"reported byte_count should match the target, got "
            f"{result.byte_count if result else None}"
        )

    def test_target_below_flush_threshold_still_works(self, tmp_path):
        """A target under the flush size is still reached and trimmed exactly."""
        # Arrange -- the case that always worked; guard against regressing it.
        engine = CaptureEngine()
        path = tmp_path / "out.bin"
        engine.start(path=path, file_mode="wb", mode="bin", target_bytes=500)

        # Act
        reached = engine.feed_bytes(b"Z" * 1024)
        engine.stop()

        # Assert
        assert reached is True, "a sub-flush-size target should still be reached"
        actual = path.stat().st_size
        assert actual == 500, f"file should hold exactly 500 bytes, got {actual}"


class TestStopRacesTheReader:
    """``stop()`` closes the file on one thread while the reader still writes.

    ``stop()`` runs ``_fh.close()`` and then ``_reset()``; a reader-thread
    write landing between those raises ``ValueError`` (closed file), and one
    landing after raises ``AttributeError`` (``None``).  Only ``OSError`` was
    caught, so both escaped onto the reader thread.
    """

    def test_text_write_to_a_closed_handle_is_caught(self, tmp_path):
        """A text write after the file closes signals stop and records an error."""
        # Arrange -- the close half of stop(), with the field still set
        engine = CaptureEngine()
        engine.start(path=tmp_path / "out.txt", file_mode="w", mode="text", duration=5.0)
        assert engine._fh is not None, "start opened the file"
        engine._fh.close()

        # Act -- the reader was already inside feed_text when the close landed
        actual_stop = engine.feed_text(["late line"])
        result = engine.stop()

        # Assert
        assert actual_stop is True, "a write onto a closed file must signal stop"
        assert result is not None and result.error != "", (
            "the failure is reported on the result, not raised at the reader"
        )

    def test_binary_flush_to_a_closed_handle_is_caught(self, tmp_path):
        """A binary flush onto a closed file signals stop instead of raising ValueError."""
        # Arrange -- no byte target, so only the periodic flush writes
        engine = CaptureEngine()
        engine.start(path=tmp_path / "out.bin", file_mode="wb", mode="bin", target_bytes=0)
        assert engine._fh is not None, "start opened the file"
        engine._fh.close()

        # Act -- 4096 bytes triggers the flush that now hits a closed file
        actual_stop = engine.feed_bytes(b"\x00" * 4096)
        result = engine.stop()

        # Assert
        assert actual_stop is True, "a failed flush must signal stop"
        assert result is not None and result.error != "", (
            "the failure is reported on the result, not raised at the reader"
        )

    def test_a_late_failure_is_not_charged_to_the_next_capture(self, tmp_path):
        """Ownership by identity, not by timing.

        A straggler write from the *previous* capture can fail after a new
        one has started.  Recording that on the live engine would report a
        failure against a capture that is writing perfectly well.
        """
        # Arrange -- capture A fails and is stopped, capture B starts clean
        engine = CaptureEngine()
        engine.start(path=tmp_path / "a.txt", file_mode="w", mode="text", duration=5.0)
        stale_fh = engine._fh
        assert stale_fh is not None, "start opened the file"
        stale_fh.close()
        engine.feed_text(["doomed"])
        engine.stop()
        engine.start(path=tmp_path / "b.txt", file_mode="w", mode="text", duration=5.0)

        # Act -- A's straggler reports its failure after B is live
        engine._record_write_error(stale_fh, ValueError("I/O operation on closed file"))
        engine.feed_text(["healthy"])
        result = engine.stop()

        # Assert
        assert result is not None, "stop returns the finished capture"
        assert result.error == "", (
            "a failure from the previous capture's handle must not be "
            f"charged to the current one, got {result.error!r}"
        )
        actual = (tmp_path / "b.txt").read_text(encoding="utf-8")
        assert actual == "healthy\n", f"capture B wrote normally, got {actual!r}"


class TestStopSerializesWithTheReaderFlush:
    """``stop()`` and the reader's flush both write; the engine lock makes them take turns."""

    @pytest.mark.slow
    def test_the_block_is_written_once(self, tmp_path):
        """stop() called while the reader's flush is mid-write waits for it, so the block is written and counted once."""
        # Arrange -- a file whose write parks until released, so the reader
        # is provably inside its flush when stop() arrives
        engine = CaptureEngine()
        path = tmp_path / "out.bin"
        engine.start(path=path, file_mode="wb", mode="bin", target_bytes=0)
        real_fh = engine._fh
        assert real_fh is not None, "start opened the file"
        entered = threading.Event()
        release = threading.Event()

        class ParkedFile:
            def write(self, data: bytes) -> int:
                entered.set()
                release.wait(5)
                return real_fh.write(data)

            def flush(self) -> None:
                real_fh.flush()

            def close(self) -> None:
                real_fh.close()

        engine._fh = ParkedFile()  # ty: ignore[invalid-assignment] -- a test double for the handle
        reader = threading.Thread(target=engine.feed_bytes, args=(b"\x01" * 4096,))
        reader.start()
        assert entered.wait(5), "the reader reached the write"

        # Act -- stop() from another thread while that write is parked
        stopper = threading.Thread(target=engine.stop)
        stopper.start()
        time.sleep(0.1)  # let stop() reach the lock before the write resumes
        release.set()
        reader.join(5)
        stopper.join(5)

        # Assert
        assert path.read_bytes() == b"\x01" * 4096, (
            "one block, written once (two flushes wrote it twice)"
        )


class TestLineCount:
    """A capture counts the lines it wrote: text lines, a struct's CSV rows, none for raw bytes."""

    def _stop(self, engine: CaptureEngine) -> CaptureResult:
        """Stop the running capture and return its result."""
        result = engine.stop()
        assert result is not None, "a capture was running"
        return result

    def test_text_lines_are_counted_capture_after_capture(self, tmp_path):
        """Each capture counts its own lines from zero, across batches, so the second does not carry the first's."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.txt"

        # Act -- two batches in the first capture, one line in the second
        engine.start(path=path, file_mode="w", mode="text", duration=5.0)
        engine.feed_text(["one", "two"])
        engine.feed_text(["three"])
        first = self._stop(engine)
        engine.start(path=path, file_mode="a", mode="text", duration=5.0)
        engine.feed_text(["four"])
        second = self._stop(engine)

        # Assert
        assert (first.lines, second.lines) == (3, 1), "the count starts over at each capture"

    def test_a_struct_capture_counts_its_csv_rows(self, tmp_path):
        """A struct capture's lines are the rows in its file, the header among them."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "out.csv"
        engine.start(
            path=path,
            file_mode="w",
            mode="bin",
            target_bytes=8,
            columns=parse_format_spec("A:U1-2 B:U3-4"),
            record_size=4,
        )

        # Act
        engine.feed_bytes(struct.pack(">HHHH", 100, 200, 300, 400))
        result = self._stop(engine)

        # Assert
        actual = result.lines
        expected = len(path.read_text().splitlines())
        assert (actual, expected) == (3, 3), "the header and two rows, as the file holds them"

    def test_raw_bytes_have_no_lines(self, tmp_path):
        """A raw binary capture reports bytes alone: no line count, and its completion line names none."""
        # Arrange
        engine = CaptureEngine()
        engine.start(path=tmp_path / "out.bin", file_mode="wb", mode="bin", target_bytes=4)

        # Act
        engine.feed_bytes(b"\x0a\x02\x0a\x04")
        result = self._stop(engine)

        # Assert
        assert result.lines is None, "raw bytes have no lines, even with newline bytes among them"
        detail = format_capture_result(result)[0].rpartition(" (")[2]
        assert detail.startswith("4 B in "), f"the line names the size alone: {detail}"

    def test_the_record_is_the_file_bytes_lines_and_seconds(self):
        """to_record is what /cap.stop hands a script or an agent as data."""
        # Arrange
        result = CaptureResult(
            path=Path("out.txt"), byte_count=12, raw=True, elapsed_s=1.23456, lines=2
        )

        # Act
        actual = result.to_record()

        # Assert
        expected = {"path": "out.txt", "bytes": 12, "lines": 2, "elapsed_s": 1.235}
        assert actual == expected


# -- The end of a capture ------------------------------------------------------


class TestTimeIsUp:
    """The reader asks ``time_is_up`` on every pass; a zero-length limit is up at once."""

    @pytest.mark.rule("capture-ends-on-time")
    def test_says_so_once_per_capture(self, tmp_path):
        """One True per timed capture, the second capture included, and none when idle."""
        # Arrange
        engine = CaptureEngine()
        idle = engine.time_is_up()

        # Act
        answers = []
        for name in ("a.txt", "b.txt"):
            engine.start(path=tmp_path / name, file_mode="w", mode="text", duration=0.0)
            before = engine.finished
            answers.append((before, engine.time_is_up(), engine.time_is_up(), engine.finished))
            engine.stop()

        # Assert
        assert idle is False, "nothing runs, so no time is up"
        assert answers == [(False, True, False, True)] * 2, "said once, and finished from then on"
        assert engine.finished is False, "an idle engine has no finished capture"

    @pytest.mark.rule("capture-ends-on-time")
    def test_no_limit_never_ends(self, tmp_path):
        """A binary capture without timeout= runs until its bytes, a stop or the port's end."""
        # Arrange
        engine = CaptureEngine()
        engine.start(path=tmp_path / "a.bin", file_mode="wb", mode="bin", target_bytes=10)

        # Act
        actual = (engine.time_is_up(), engine.finished)

        # Assert
        assert actual == (False, False)
        engine.stop()

    @pytest.mark.rule("capture-ends-on-time")
    def test_bytes_after_the_end_stay_out(self, tmp_path):
        """Between the end and the stop, which the TUI runs from a queue, no byte is added."""
        # Arrange
        engine = CaptureEngine()
        path = tmp_path / "a.bin"
        engine.start(path=path, file_mode="wb", mode="bin", target_bytes=10, timeout=60.0)
        engine.feed_bytes(b"abc")
        engine._end = time.monotonic()  # the minute is over

        # Act
        up = engine.time_is_up()
        stop_needed = engine.feed_bytes(b"late")
        engine.stop()

        # Assert
        assert (up, stop_needed) == (True, True), "the caller is told to stop the capture"
        assert path.read_bytes() == b"abc"

    def test_two_stops_at_once_end_it_once(self, tmp_path):
        """The reader and a /cap.stop can end one capture together: one gets the result, neither raises."""
        # Arrange
        done: list[CaptureResult] = []
        engine = CaptureEngine(on_complete=done.append)
        results: list[object] = []

        def stop_it(gate: threading.Barrier) -> None:
            gate.wait()
            try:
                results.append(engine.stop())
            except Exception as exc:  # noqa: BLE001 -- what the thread would have died of
                results.append(exc)

        # Act
        rounds = 200
        for number in range(rounds):
            engine.start(path=tmp_path / f"{number}.txt", file_mode="w", mode="text", duration=60.0)
            gate = threading.Barrier(2)
            threads = [threading.Thread(target=stop_it, args=(gate,)) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

        # Assert
        raised = [result for result in results if isinstance(result, Exception)]
        assert raised == [], "the second stop finds nothing to stop"
        ended = [result for result in results if result is not None]
        assert (len(ended), len(done)) == (rounds, rounds), "each capture ended, and said so, once"
