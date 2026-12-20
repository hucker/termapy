"""Simulated serial port: the pyserial surface every reserved port's simulator shares.

``FakeSerial`` (``DEMO``, and ``DEMO_VT100`` under it) and
``FakeSerialNDJSON`` (``DEMO_JSON``) duck-type ``serial.Serial``.  The
surface was typed twice and the NDJSON copy lacked ``name``, which the
vendored miniterm reads, so ``--vt100`` on ``DEMO_JSON`` raised (review
2026-11-26, D3).  The settings, control lines, buffers, reads and writes
live here once, with every attribute the vendored miniterm reads; a
simulator says what it does with the bytes written (``_process_input``)
and, through two hooks, what it drops and what it queues before a read.
No Textual or pyserial dependencies, safe to import anywhere.
"""

from __future__ import annotations

import threading
import time
from typing import Any


class SimulatedPort:
    """The ``serial.Serial`` surface a simulated device needs; its settings are cosmetic.

    Args:
        baudrate: Baud rate (cosmetic, does not affect timing).
        port: Port name reported by the instance.
    """

    def __init__(self, baudrate: int = 115200, port: str = "DEMO") -> None:
        self._port: str = port
        self._baudrate: int = baudrate
        self._is_open: bool = True
        self._bytesize: int = 8
        self._parity: str = "N"
        self._stopbits: float = 1
        self._dtr: bool = True
        self._rts: bool = True
        self._rtscts: bool = False
        self._xonxoff: bool = False
        self._timeout: float | None = None

        self._lock = threading.Lock()
        self._input_buf = bytearray()
        self._output_buf = bytearray()
        self._break_condition = False

    # -- What a simulator says --------------------------------------------

    def _process_input(self) -> None:
        """Answer what ``_input_buf`` holds; called with the lock held after each write."""
        raise NotImplementedError

    def _drops(self, data: bytes) -> bool:
        """Whether a write is ignored, as a console drops a lone control key; called with the lock held."""
        return False

    def _before_read(self) -> None:
        """Queue output due before a read (the NDJSON device's banner); called with the lock held."""

    def _lines_changed(self) -> None:
        """React to a DTR or RTS change, as a board wired to them would; called with the lock held."""

    # -- serial.Serial properties ------------------------------------------

    @property
    def is_open(self) -> bool:
        """Whether the port is open."""
        return self._is_open

    @property
    def port(self) -> str:
        """Port name."""
        return self._port

    @port.setter
    def port(self, value: str) -> None:
        self._port = value

    @property
    def name(self) -> str:
        """Device name, mirroring ``serial.Serial.name`` (== ``port``); the vendored miniterm reads it."""
        return self._port

    @property
    def baudrate(self) -> int:
        """Baud rate (cosmetic)."""
        return self._baudrate

    @baudrate.setter
    def baudrate(self, value: int) -> None:
        self._baudrate = value

    @property
    def bytesize(self) -> int:
        """Data bits (cosmetic)."""
        return self._bytesize

    @bytesize.setter
    def bytesize(self, value: int) -> None:
        self._bytesize = value

    @property
    def parity(self) -> str:
        """Parity (cosmetic)."""
        return self._parity

    @parity.setter
    def parity(self, value: str) -> None:
        self._parity = value

    @property
    def stopbits(self) -> float:
        """Stop bits (cosmetic)."""
        return self._stopbits

    @stopbits.setter
    def stopbits(self, value: float) -> None:
        self._stopbits = value

    @property
    def dtr(self) -> bool:
        """The DTR line; a change reaches the device through ``_lines_changed``."""
        return self._dtr

    @dtr.setter
    def dtr(self, value: bool) -> None:
        self._set_line("_dtr", value)

    @property
    def rts(self) -> bool:
        """The RTS line; a change reaches the device through ``_lines_changed``."""
        return self._rts

    @rts.setter
    def rts(self, value: bool) -> None:
        self._set_line("_rts", value)

    def _set_line(self, attr: str, value: bool) -> None:
        """Set a control line, telling the device only when its level changes."""
        with self._lock:
            if getattr(self, attr) == value:
                return
            setattr(self, attr, value)
            self._lines_changed()

    @property
    def rtscts(self) -> bool:
        """Hardware flow control (cosmetic)."""
        return self._rtscts

    @rtscts.setter
    def rtscts(self, value: bool) -> None:
        self._rtscts = value

    @property
    def xonxoff(self) -> bool:
        """Software flow control (cosmetic)."""
        return self._xonxoff

    @xonxoff.setter
    def xonxoff(self, value: bool) -> None:
        self._xonxoff = value

    @property
    def timeout(self) -> float | None:
        """How long a read waits for a byte; None or 0 returns at once."""
        return self._timeout

    @timeout.setter
    def timeout(self, value: float | None) -> None:
        self._timeout = value

    @property
    def cts(self) -> bool:
        """CTS: always asserted."""
        return True

    @property
    def dsr(self) -> bool:
        """DSR: always asserted."""
        return True

    @property
    def ri(self) -> bool:
        """RI: never ringing."""
        return False

    @property
    def cd(self) -> bool:
        """CD: always asserted."""
        return True

    @property
    def in_waiting(self) -> int:
        """Bytes ready to read."""
        with self._lock:
            self._before_read()
            return len(self._output_buf)

    @property
    def break_condition(self) -> bool:
        """The break line (pyserial API parity), held but never sent to the simulated device."""
        return self._break_condition

    @break_condition.setter
    def break_condition(self, value: bool) -> None:
        self._break_condition = bool(value)

    # -- serial.Serial methods ---------------------------------------------

    def write(self, data: bytes) -> int:
        """Hand the bytes to the device, unless it drops them; return how many were taken."""
        with self._lock:
            if not self._drops(data):
                self._input_buf.extend(data)
                self._process_input()
        return len(data)

    def read(self, size: int = 1) -> bytes:
        """Up to ``size`` bytes, waiting up to ``timeout`` seconds for the first, as ``serial.Serial.read``."""
        deadline = time.time() + (self._timeout or 0)
        while True:
            with self._lock:
                self._before_read()
                if self._output_buf:
                    chunk = bytes(self._output_buf[:size])
                    del self._output_buf[:size]
                    return chunk
            if time.time() >= deadline:
                return b""
            time.sleep(0.001)

    def readline(self, size: int = -1) -> bytes:
        """One ``\\n``-terminated line, waiting up to ``timeout``, as ``serial.Serial.readline``.

        Returns the bytes including the newline, or what had arrived when the
        timeout fired, or ``size`` bytes when ``size`` is set.
        """
        deadline = time.time() + (self._timeout or 0)
        out = bytearray()
        while True:
            with self._lock:
                self._before_read()
                while self._output_buf:
                    byte = self._output_buf[0]
                    out.append(byte)
                    del self._output_buf[:1]
                    if byte == 0x0A or (size != -1 and len(out) >= size):
                        return bytes(out)
            if time.time() >= deadline:
                return bytes(out)
            time.sleep(0.001)

    def reset_input_buffer(self) -> None:
        """Discard replies not yet read (pyserial API parity).

        ``SerialPort.drain`` calls this so a drain really does clear
        everything pending; without it the device would keep handing back
        pre-drain output and behave unlike a real port.
        """
        with self._lock:
            self._output_buf.clear()

    def reset_output_buffer(self) -> None:
        """Discard bytes not yet sent (pyserial API parity): none wait, a write is answered at once.

        An RFC 2217 client purges both buffers as it opens, so ``--serve
        DEMO`` reaches this through pyserial's ``PortManager``.
        """

    def flush(self) -> None:
        """Wait for written bytes to go out (pyserial API parity): a write is answered at once."""

    def cancel_read(self) -> None:
        """Wake a blocked read (pyserial API parity): a read here waits at most ``timeout``."""

    def open(self) -> None:
        """Open the port again (pyserial API parity)."""
        self._is_open = True

    def close(self) -> None:
        """Close the simulated port."""
        self._is_open = False

    def send_break(self, duration: float = 0.25) -> None:
        """Send a break: a no-op for a simulated device."""

    def get_settings(self) -> dict[str, Any]:
        """The port's settings as ``serial.Serial.get_settings`` returns them (miniterm saves them)."""
        return {
            "baudrate": self._baudrate,
            "bytesize": self._bytesize,
            "parity": self._parity,
            "stopbits": self._stopbits,
            "xonxoff": self._xonxoff,
            "dsrdtr": False,
            "rtscts": self._rtscts,
            "timeout": self._timeout,
            "write_timeout": None,
            "inter_byte_timeout": None,
        }

    def apply_settings(self, settings: dict[str, Any]) -> None:
        """Take ``get_settings``'s dict back (pyserial API parity)."""
        for key in ("baudrate", "bytesize", "parity", "stopbits", "xonxoff", "rtscts", "timeout"):
            if key in settings:
                setattr(self, f"_{key}", settings[key])
