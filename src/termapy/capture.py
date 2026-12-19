"""Capture engine - file capture state machine (no UI dependency).

Handles text and binary capture sessions: buffering, format-spec decoding,
CSV writing, and progress tracking. The caller feeds data in via `feed_bytes()`
or `feed_text()`, and the engine writes to the output file.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from termapy.folders import ensure_folder
from termapy.scripting import format_duration, format_size

# Hex mode buffers text up to a newline; a stream that never sends one is
# not hex text, and an unbounded buffer would grow for as long as it ran.
_HEX_LINE_LIMIT = 4096


@dataclass
class CaptureProgress:
    """Snapshot of capture progress for UI display."""

    path_name: str
    mode: str  # "text" or "bin"
    pct: int  # 0-100
    bytes_captured: int
    target_bytes: int  # 0 for text mode
    remaining_s: float  # seconds remaining (text mode), 0 for bin


@dataclass
class CaptureResult:
    """Final result when a capture completes."""

    path: Path
    byte_count: int
    raw: bool
    error: str = ""  # non-empty if the capture aborted on a write failure
    elapsed_s: float = 0.0  # wall time from start() to stop()
    # Lines written to the file: text lines, or a struct capture's CSV
    # rows with its header; None for raw bytes, which have no lines.
    lines: int | None = None

    @property
    def size_label(self) -> str:
        """Humanized byte count (``'12.5 KB'``) via the shared size formatter."""
        return format_size(self.byte_count)

    @property
    def summary(self) -> str:
        """The line a capture ends with: ``Capture complete: ...`` or ``Capture aborted: ...``."""
        if self.error:
            return f"Capture aborted: {self.error} ({self.path})"
        count = self.lines
        lines = "" if count is None else f", {count} line{'' if count == 1 else 's'}"
        return (
            f"Capture complete: {self.path} "
            f"({self.size_label}{lines} in {format_duration(self.elapsed_s)})"
        )

    @property
    def summary_parts(self) -> tuple[str, str, str]:
        """``summary`` split around the file's path: the text before it, the path, the text after.

        So a frontend that can click links the path alone, and the three
        joined are ``summary`` exactly.
        """
        return self.summary.partition(str(self.path))

    def to_record(self) -> dict[str, Any]:
        """The capture as JSON: its file, the bytes and lines written, and how long it ran."""
        return {
            "path": str(self.path),
            "bytes": self.byte_count,
            "lines": self.lines,
            "elapsed_s": round(self.elapsed_s, 3),
        }


def format_capture_result(result: CaptureResult) -> tuple[str, str]:
    """Return the ``(status text, color)`` for a finished capture.

    The text is ``CaptureResult.summary``, so a host's status line and
    ``/cap.stop``'s answer read the same.  Callers whose output sink takes
    no color use ``[0]``.
    """
    return result.summary, "red" if result.error else "green"


class CaptureEngine:
    """Stateful capture session - text or binary.

    Lifecycle:
        1. Call ``start()`` to begin a capture.
        2. Feed data via ``feed_bytes()`` (binary) or ``feed_text()`` (text).
        3. Engine writes to file, calls ``on_progress`` and ``on_echo``.
        4. When target reached or ``stop()`` called, calls ``on_complete``.

    The engine starts no thread and no timer.  Who feeds it asks
    ``time_is_up()`` as it reads, and stops a capture that has ``finished``.

    Callbacks:
        on_progress(CaptureProgress) - periodic progress update.
        on_echo(line: str) - echo formatted line to terminal (if enabled).
        on_complete(CaptureResult) - capture finished.
        on_flush() - binary buffer flushed (caller may need to dispatch stop).
    """

    def __init__(
        self,
        on_progress: Callable[[CaptureProgress], None] | None = None,
        on_echo: Callable[[str], None] | None = None,
        on_complete: Callable[[CaptureResult], None] | None = None,
    ) -> None:
        self._on_progress = on_progress
        self._on_echo = on_echo
        self._on_complete = on_complete

        # State
        self._fh: IO[Any] | None = None
        self._path: Path | None = None
        self._mode: str = ""
        self._raw: bool = False
        self._bytes: int = 0
        self._lines: int = 0  # lines written: text lines or CSV rows
        self._target: int = 0
        # Latches when the byte target is hit or the time is up.  The host
        # stops the capture asynchronously (the reader posts "capdone" rather
        # than blocking on the main thread), so without this the reader would
        # keep appending past the end in the gap before ``stop()`` actually
        # runs.
        self._finished: bool = False
        self._end: float = 0.0  # monotonic clock at which the time is up; 0.0: no limit
        self._total: float = 0.0
        self._started: float = 0.0  # monotonic clock at start(); feeds CaptureResult.elapsed_s
        self._columns: list = []
        self._record_size: int = 0
        self._sep: str = ","
        self._echo: bool = False
        self._header_written: bool = False
        self._buf: bytearray = bytearray()
        self._hex_mode: bool = False
        self._hex_line_buf: str = ""
        # Set to the OSError text if a write fails mid-capture, or to the
        # reason hex mode refused the stream; surfaced on CaptureResult so
        # the host can report "aborted" and (binary mode) release the
        # serial claim instead of silently truncating.
        self._write_error: str = ""
        # ``stop()`` runs on the caller's thread while the reader is still
        # feeding: both flush, and without a lock each could write the
        # same block (both snapshot the buffer before either clears it).
        # Re-entrant because stop() flushes while holding it.
        self._lock = threading.RLock()

    @property
    def active(self) -> bool:
        """True if a capture session is in progress."""
        return self._fh is not None

    @property
    def finished(self) -> bool:
        """True once the running capture has ended by itself and waits for its ``stop()``.

        It reached its byte target, ran out of time or could not write.
        """
        return self._finished or bool(self._write_error)

    def time_is_up(self) -> bool:
        """Whether the running capture's time just ran out: True once per capture.

        The serial reader asks on every pass, so a limit holds on a quiet
        device and in every frontend (registry ``capture-ends-on-time``).
        From here on ``feed_bytes`` takes no more.  ``feed_text`` still does:
        the TUI feeds it from a queue, and the lines ahead of the end there
        arrived in time.
        """
        if not self._fh:
            return False
        with self._lock:
            if self._finished or not self._end or time.monotonic() < self._end:
                return False
            self._finished = True
            return True

    @property
    def mode(self) -> str:
        """Current capture mode ('text', 'bin', or '' if inactive)."""
        return self._mode

    @property
    def path(self) -> Path | None:
        """Output file path, or None if inactive."""
        return self._path

    @property
    def bytes_captured(self) -> int:
        return self._bytes

    @property
    def target_bytes(self) -> int:
        return self._target

    def start(
        self,
        *,
        path: Path,
        file_mode: str,
        mode: str,
        duration: float = 0.0,
        target_bytes: int = 0,
        columns: list | None = None,
        record_size: int = 0,
        sep: str = ",",
        echo: bool = False,
        hex_mode: bool = False,
        timeout: float = 0.0,
    ) -> bool:
        """Begin a capture session.

        Args:
            path: Output file path (resolved).
            file_mode: File open mode ('a', 'w', 'ab', 'wb').
            mode: 'text' or 'bin'.
            duration: Capture duration in seconds (text mode).
            target_bytes: Target byte count (bin mode).
            columns: Parsed format spec columns (bin mode, None = raw).
            record_size: Bytes per record (bin mode with format spec).
            sep: Column separator for formatted output.
            echo: Print formatted values to terminal (bin mode).
            hex_mode: Parse hex text lines instead of raw bytes.
            timeout: Safety timeout in seconds (bin mode); 0.0 for none.

        Returns:
            True if capture started, False on error.
        """
        if self._fh:
            return False

        try:
            ensure_folder(path.parent)
            fh = open(path, file_mode, encoding=None if "b" in file_mode else "utf-8")
        except (OSError, ValueError):
            return False

        with self._lock:
            self._path = path
            self._mode = mode
            self._raw = not columns
            self._bytes = 0
            self._lines = 0
            self._write_error = ""
            self._columns = columns or []
            self._record_size = record_size
            self._sep = sep
            self._echo = echo
            self._header_written = False
            self._buf = bytearray()
            self._hex_mode = hex_mode
            self._hex_line_buf = ""
            self._started = time.monotonic()

            if mode == "text":
                self._end = self._started + duration
                self._total = duration
                self._target = 0
            else:
                self._target = target_bytes
                self._total = float(target_bytes)
                self._end = self._started + timeout if timeout > 0 else 0.0

            # Last: the reader takes an open file as a capture to feed.
            self._fh = fh

        return True

    def stop(self, announce: bool = True) -> CaptureResult | None:
        """End the capture: flush, close file, return result.

        Args:
            announce: Fire ``on_complete``, the host's completion line.
                False when the caller answers with the result itself, as
                ``/cap.stop`` does, so the line is its answer and obeys
                its level and ``--json``.

        Returns:
            CaptureResult if a capture was active, None otherwise.
        """
        with self._lock:
            # Asked under the lock: the reader ending a finished capture and a
            # /cap.stop can come at once, and the second finds nothing to stop.
            if not self._fh:
                return None
            if self._hex_mode and self._hex_line_buf.strip() and not self._write_error:
                # A last line the device never terminated is still a line
                # (unless the stream was refused: then what follows the
                # bad line stays out).
                self._feed_hex_line(self._hex_line_buf)
                self._hex_line_buf = ""
            if self._mode == "bin" and self._buf:
                self._flush_bin()

            path = self._path or Path("unknown")
            byte_count = self._bytes
            # Raw bytes have no lines; text and a struct's rows do.
            lines = None if self._mode == "bin" and self._raw else self._lines
            raw = self._raw
            error = self._write_error
            elapsed_s = time.monotonic() - self._started

            try:
                self._fh.close()
            except OSError:
                pass

            self._reset()

        result = CaptureResult(
            path=path,
            byte_count=byte_count,
            raw=raw,
            error=error,
            elapsed_s=elapsed_s,
            lines=lines,
        )
        if announce and self._on_complete:
            self._on_complete(result)
        return result

    def feed_bytes(self, data: bytes) -> bool:
        """Feed raw bytes from the serial reader (binary capture).

        Returns:
            True if the capture target was reached and stop is needed.
        """
        if not self._fh or self._mode != "bin":
            return False
        if self._finished:
            # Target met or time up; the pending stop simply has not run yet.
            # Discarding here is what keeps "capture N bytes" exact now that
            # the stop is asynchronous.
            return True

        if self._hex_mode:
            self._hex_line_buf += data.decode("utf-8", errors="replace")
            while "\n" in self._hex_line_buf:
                line, self._hex_line_buf = self._hex_line_buf.split("\n", 1)
                if not self._feed_hex_line(line):
                    return True  # refused: the caller stops the capture
            if len(self._hex_line_buf) > _HEX_LINE_LIMIT:
                self._write_error = f"Hex line exceeds {_HEX_LINE_LIMIT} chars without a newline"
                return True
        else:
            self._buf.extend(data)

        # Compare against the RUNNING TOTAL, not the since-last-flush buffer:
        # ``_flush_bin`` clears ``_buf`` every 4096 bytes, so a plain
        # ``len(self._buf) >= self._target`` could never be true for any
        # target above 4096 and the capture ran forever.
        if self._target:
            captured = self._bytes + len(self._buf)
            if captured >= self._target:
                # Trim to land on the target exactly; ``_bytes`` is already
                # written and cannot be taken back, so only the pending
                # buffer is trimmable.
                keep = max(0, self._target - self._bytes)
                self._buf = self._buf[:keep]
                self._flush_bin()
                self._finished = True
                return True  # caller should call stop()

        if len(self._buf) >= 4096:
            self._flush_bin()

        # A write failure during either flush above means the capture can't
        # continue -- signal the caller to stop so the serial claim is
        # released (binary mode) instead of silently swallowing every byte.
        return bool(self._write_error)

    def feed_text(self, lines: list[str]) -> bool:
        """Feed decoded text lines (text capture).

        Returns:
            True if a write failed and the caller should stop the capture.
        """
        fh = self._fh
        if fh is None or self._mode != "text":
            return False
        try:
            for text in lines:
                written = text + "\n"
                fh.write(written)
                # The bytes on disk, not characters: UTF-8, and the text-mode
                # file writes each "\n" as os.linesep (CRLF on Windows).
                self._bytes += len(written.encode("utf-8")) + written.count("\n") * (
                    len(os.linesep) - 1
                )
                self._lines += 1
            fh.flush()
        except (OSError, ValueError) as e:
            self._record_write_error(fh, e)
            return True
        return False

    def get_progress(self) -> CaptureProgress | None:
        """Build a progress snapshot for UI display."""
        if not self._fh:
            return None
        path_name = self._path.name if self._path else "?"
        if self._mode == "text":
            remaining = max(0.0, self._end - time.monotonic())
            elapsed = self._total - remaining
            pct = min(100, int(elapsed / self._total * 100)) if self._total > 0 else 100
        else:
            pct = min(100, int(self._bytes / self._total * 100)) if self._total > 0 else 0
            remaining = 0.0
        return CaptureProgress(
            path_name=path_name,
            mode=self._mode,
            pct=pct,
            bytes_captured=self._bytes,
            target_bytes=self._target,
            remaining_s=remaining,
        )

    def _feed_hex_line(self, line: str) -> bool:
        """Decode one hex text line into the byte buffer.

        A line that is not hex (an odd nibble count, a prompt, a status
        message) used to be dropped silently, which in a struct capture
        shifted every record after it.  Now it aborts the capture with
        the line named, the same way a failed write does.

        Returns:
            False when the line was refused and the capture must stop.
        """
        # Imported here, as apply_format is below: a session that never
        # captures hex or records loads no protocol package for it.
        from termapy.protocol import parse_hex

        line = line.strip()
        if not line:
            return True
        try:
            self._buf.extend(parse_hex(line))
        except ValueError:
            self._write_error = f"Invalid hex line: {line!r}"
            return False
        return True

    def _flush_bin(self) -> None:
        """Write accumulated binary buffer to file (complete records only).

        THREADING: runs on the reader thread while ``stop()`` runs on the
        caller's, under the engine lock so the two flushes serialize.  The
        handle is bound once, so a close mid-flush surfaces as
        ``ValueError`` on a real file object rather than ``AttributeError``
        on a reset ``None``.
        """
        from termapy.protocol import apply_format

        with self._lock:
            fh = self._fh
            if fh is None or not self._buf:
                return

            data = bytes(self._buf)
            if self._raw:
                try:
                    fh.write(data)
                    self._bytes += len(data)
                except (OSError, ValueError) as e:
                    self._record_write_error(fh, e)
            elif self._record_size > 0:
                usable = len(data) - (len(data) % self._record_size)
                if usable > 0:
                    lines: list[str] = []
                    sep = self._sep
                    if not self._header_written:
                        headers, _ = apply_format(data[: self._record_size], self._columns)
                        # ``headers`` has no padding entries, so pair it with
                        # the visible columns only (zipping against every
                        # column misaligned the pairs and lost the header
                        # whenever the first column was padding).
                        visible = [col for col in self._columns if col.type_code != "_"]
                        has_names = any(h != col.type_code for h, col in zip(headers, visible))
                        if has_names:
                            lines.append(sep.join(headers))
                        self._header_written = True

                    for offset in range(0, usable, self._record_size):
                        record = data[offset : offset + self._record_size]
                        _, values = apply_format(record, self._columns)
                        lines.append(sep.join(values))

                    text = "\n".join(lines) + "\n"
                    try:
                        fh.write(text)
                        self._bytes += usable
                        self._lines += len(lines)
                    except (OSError, ValueError) as e:
                        self._record_write_error(fh, e)
                    if self._echo and self._on_echo:
                        for line in lines:
                            self._on_echo(line)
                # Keep the partial record at the tail for the next flush.  The
                # reader's chunks are not record-aligned, so clearing the whole
                # buffer here dropped 1..record_size-1 bytes per flush: every
                # later row was shifted and ``_bytes`` fell short of the target
                # (docs/review/2026-10-10-v0.76.0-fable-5.1.md, C1).
                del self._buf[:usable]
                return
            self._buf.clear()

    def _record_write_error(self, fh: IO[Any], exc: Exception) -> None:
        """Record a failed write, but only against the capture that made it.

        A reader-thread write can fail because ``stop()`` closed the file
        under it.  By then the engine may already be reset -- or restarted
        on a new file -- and stamping ``_write_error`` there would report a
        stale failure against a healthy capture.  The identity check makes
        ownership explicit instead of timing-dependent, the same way the
        reader's port-ownership check does in ``serial_engine.read_loop``.

        Args:
            fh: The handle the failed write was issued against.
            exc: The exception it raised.
        """
        if self._fh is fh:
            self._write_error = str(exc)

    def _reset(self) -> None:
        """Clear all state back to idle."""
        self._fh = None
        self._path = None
        self._mode = ""
        self._raw = False
        self._bytes = 0
        self._target = 0
        self._finished = False
        self._end = 0.0
        self._total = 0.0
        self._columns = []
        self._record_size = 0
        self._sep = ","
        self._echo = False
        self._header_written = False
        self._buf = bytearray()
        self._hex_mode = False
        self._hex_line_buf = ""
        self._write_error = ""
