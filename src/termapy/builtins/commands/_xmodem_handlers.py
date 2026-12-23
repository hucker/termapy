"""XMODEM file-transfer handlers (private; mounted under /xfer).

Filename is underscore-prefixed so the plugin loader skips it --
the actual command tree (``/xfer.xmodem.send`` / ``recv``) is wired up
in ``xfer.py``.  This module exists only as a home for the handlers and
the ``QueueByteReader`` shared with ymodem.  The vendored engine is imported
in the handlers, so loading the plugin costs nothing for it (registry
``flag-paths-light``).
"""

from __future__ import annotations

import queue
import time
from pathlib import Path
from typing import TYPE_CHECKING

from termapy.defaults import cfg_value
from termapy.folder_ops import path_pieces
from termapy.folders import CAP, ensure_folder, file_suggestion
from termapy.plugins import CmdResult, UsageError
from termapy.scripting import resolve_seq_filename

if TYPE_CHECKING:
    import threading

    from termapy.plugins import PluginContext


class QueueByteReader:
    """Adapt termapy's chunk-based rx_queue to xmodem's byte-level getc.

    The serial reader thread continuously feeds chunks into rx_queue.
    XMODEM calls getc(size) expecting exactly *size* bytes or None on
    timeout. This class bridges the two with an internal buffer.

    Args:
        rx_queue: The raw RX byte queue from SerialEngine.
        cancel: Optional threading.Event - when set, getc returns None
            immediately to abort the transfer.
    """

    def __init__(self, rx_queue: queue.Queue[bytes], cancel: threading.Event | None = None) -> None:
        self._queue = rx_queue
        # The unread bytes are ``_buf[_pos:]``: a read advances the index and
        # the buffer is rebuilt only when a chunk is appended, so a consumer
        # that reads one byte at a time (ZMODEM) does not copy the rest of
        # the chunk on every byte.
        self._buf = b""
        self._pos = 0
        self._cancel = cancel

    def getc(self, size: int, timeout: float = 1) -> bytes | None:
        """Read exactly *size* bytes, or None on timeout/cancel.

        Args:
            size: Number of bytes to read.
            timeout: Timeout in seconds.  Fractional values are supported
                -- ymodem passes sub-second timeouts through this path.

        Returns:
            Exactly *size* bytes, or None if timeout expires or canceled.
        """
        deadline = time.monotonic() + timeout
        while len(self._buf) - self._pos < size:
            if self._cancel and self._cancel.is_set():
                return None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            try:
                chunk = self._queue.get(timeout=min(remaining, 0.05))
            except queue.Empty:
                continue
            self._buf = self._buf[self._pos :] + chunk
            self._pos = 0
        end = self._pos + size
        result = self._buf[self._pos : end]
        self._pos = end
        return result


def _get_xfer_root(ctx: PluginContext) -> Path:
    """Return the file transfer root directory from config, or the config's cap/ folder.

    Args:
        ctx: Plugin context.

    Returns:
        Resolved directory path for file transfer operations.
    """
    root = cfg_value(ctx.cfg, "file_xfer_root")
    if root:
        return Path(root).resolve()
    return ctx.fs.folder(CAP)


def _resolve_path(filename: str, root_dir: Path) -> Path:
    """Resolve a filename against a root directory.

    Args:
        filename: Filename or absolute path.
        root_dir: Default directory for relative paths.

    Returns:
        Resolved absolute path.
    """
    path = Path(filename)
    if not path.is_absolute():
        path = root_dir / filename
    return path.resolve()


# ── Handlers ─────────────────────────────────────────────────────────────────
# A handler's docstring is its developer help: /help.dev <command> prints it
# and developer /search indexes it, so keep it true (registry handler-docstring).


def _handler_send(ctx: PluginContext, args: str) -> CmdResult:
    """Send a file to the device via XMODEM.

    Args:
        ctx: Plugin context.
        args: Filename to send.
    """
    from termapy.vendor.xmodem import XMODEM

    filename = args.strip()
    if not filename:
        raise UsageError()

    path = _resolve_path(filename, _get_xfer_root(ctx))
    if not path.is_file():
        return CmdResult.fail(msg=f"File not found: {path}{file_suggestion(path.parent, filename)}")

    file_size = path.stat().st_size
    ctx.io.output(f"  XMODEM send: {path.name} ({file_size} bytes) -- Esc to cancel")

    cancel = ctx.internal.xfer_cancel
    if cancel:
        cancel.clear()
    with ctx.serial.io():
        ctx.serial.drain()
        reader = QueueByteReader(ctx.serial.rx_queue, cancel=cancel)
        modem = XMODEM(reader.getc, lambda data, timeout=1: ctx.serial.write(data) or len(data))

        _last = [0]

        def _progress(total: int, success: int, error: int, pkt_size: int = 128) -> None:
            if success != _last[0]:
                _last[0] = success
                ctx.io.status(
                    f"  XMODEM: {success} packets ({success * pkt_size} bytes) sent, {error} errors"
                )

        with open(path, "rb") as f:
            ok = modem.send(f, callback=_progress)

        if cancel and cancel.is_set():
            return CmdResult.fail(msg="XMODEM send canceled.")
        if ok:
            ctx.io.result_segments(
                path_pieces(ctx, path, "XMODEM send complete: ", f" ({file_size} bytes)"),
                "green",
            )
            return CmdResult.ok(value=path)
        return CmdResult.fail(msg="XMODEM send failed.")


def _handler_recv(ctx: PluginContext, args: str) -> CmdResult:
    """Receive a file from the device via XMODEM.

    Args:
        ctx: Plugin context.
        args: Filename to save to.
    """
    from termapy.vendor.xmodem import XMODEM

    filename = args.strip()
    if not filename:
        raise UsageError()

    try:
        filename = resolve_seq_filename(filename, _get_xfer_root(ctx))
    except ValueError as e:
        return CmdResult.fail(msg=str(e))

    path = _resolve_path(filename, _get_xfer_root(ctx))
    ctx.io.output_segments(
        path_pieces(ctx, path, "  XMODEM recv: waiting for data -> ", " -- Esc to cancel")
    )

    cancel = ctx.internal.xfer_cancel
    if cancel:
        cancel.clear()
    with ctx.serial.io():
        ctx.serial.drain()
        reader = QueueByteReader(ctx.serial.rx_queue, cancel=cancel)
        modem = XMODEM(reader.getc, lambda data, timeout=1: ctx.serial.write(data) or len(data))

        _last = [0]

        def _progress(total: int, success: int, error: int, pkt_size: int = 128) -> None:
            if success != _last[0]:
                _last[0] = success
                ctx.io.status(
                    f"  XMODEM: {success} packets ({success * pkt_size} bytes) received, {error} errors"
                )

        # Receive beside the target and move into place only on success: a
        # canceled or failed receive must leave a file already at that name
        # as it was (review 2026-10-15, X1).
        ensure_folder(path.parent)
        partial = path.with_name(f"{path.name}.part")
        with open(partial, "wb") as f:
            ok = modem.recv(f, callback=_progress)

        if (cancel and cancel.is_set()) or not ok:
            partial.unlink(missing_ok=True)
            if cancel and cancel.is_set():
                return CmdResult.fail(msg="XMODEM recv canceled.")
            return CmdResult.fail(msg="XMODEM recv failed.")
        # Strip trailing 0x1A padding (standard XMODEM EOF fill)
        data = partial.read_bytes().rstrip(b"\x1a")
        partial.write_bytes(data)
        partial.replace(path)
        ctx.io.result_segments(
            path_pieces(ctx, path, "XMODEM recv complete: ", f" ({len(data)} bytes)"), "green"
        )
        return CmdResult.ok(value=path)


# Public surface re-exported for xfer.py (the new home of the /xfer.xmodem
# command tree).  No ``COMMAND`` -- this file is underscore-prefixed so the
# plugin loader skips it.
__all__ = [
    "QueueByteReader",
    "_get_xfer_root",
    "_resolve_path",
    "_handler_send",
    "_handler_recv",
]
