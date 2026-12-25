"""The speed test's layers: one load of numbered lines, timed through each part of the path received text takes.

``/app.speedtest`` runs them.  A layer that falls far behind the same layer
on a good machine is where a slow session loses its time: ``cpu`` is Python
on this machine, ``log`` is the session log's writer on the config's disk,
``port`` is a loopback through termapy's own send and reader (pyserial's
``loop://``, or an adapter with its TX joined to its RX), and
``terminal`` is the terminal drawing plain text.  The TUI adds ``rx``,
``pane`` and ``screen`` (``dialogs/speed_screen.py``), which need Textual,
and takes the ``port`` row's lines on through its own receive path.
``read_machine`` is what a report of a slow session names beside the rows:
the OS, CPU, memory, power, GPUs, Python, terminal and screen size.
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import TextIO

# The load: every layer that times lines times this many unless lines= gives
# a number, each line this long with its CR LF.
LINES = 2000
LINE_BYTES = 64
# The CPU check: the fastest of CHECK_RUNS loops of CHECK_ADDITIONS additions.
CHECK_ADDITIONS = 1_000_000
CHECK_RUNS = 3
# The terminal row stops writing after this long, so a slow terminal makes
# the row shorter instead of the test longer.
TERMINAL_BUDGET_S = 2.0
# Once the load is written, the port row ends this long after the last line
# came back, so a lost line ends the row instead of hanging it.
PORT_IDLE_S = 2.0
# The port row's loopback when no port is named: pyserial's, in this process.
LOOPBACK = "loop://"
# The rows in the order the table shows them, whoever timed them.
ROW_ORDER = ("cpu", "port", "log", "rx", "pane", "screen", "terminal")


class SpeedTestError(Exception):
    """A layer could not be timed: the port did not open, or nothing came back."""


@dataclass(frozen=True)
class Layer:
    """One timed layer: its name, how long its load took, and the lines or frames it timed."""

    name: str
    ms: float
    lines: int = 0
    frames: int = 0
    lost: int | None = None
    # The columns and rows of the screen or terminal the layer drew on;
    # the machine's facts show it, the row does not.
    size: tuple[int, int] | None = None

    @property
    def lines_per_s(self) -> int | None:
        """Lines through this layer per second, or None for a layer that times no lines."""
        if not self.lines or self.ms <= 0:
            return None
        return round(self.lines * 1000 / self.ms)

    @property
    def fps(self) -> float | None:
        """Frames per second, or None for a layer that times no frames."""
        if not self.frames or self.ms <= 0:
            return None
        return round(self.frames * 1000 / self.ms, 1)

    def record(self) -> dict[str, str | int | float | None]:
        """The layer's table row, and its JSON: a number it did not time is None.

        ``lines`` is what the row timed: fewer than the load where a budget
        stopped it, or a loopback lost some.
        """
        return {
            "layer": self.name,
            "lines": self.lines or None,
            "lines_per_s": self.lines_per_s,
            "ms": round(self.ms, 1),
            "fps": self.fps,
            "lost": self.lost,
        }


def load_lines(count: int = LINES) -> list[str]:
    """The load: ``count`` numbered lines of text, each LINE_BYTES long once its CR LF is added."""
    return [
        f"termapy speed test {number:05d} ".ljust(LINE_BYTES - 2, ".")
        for number in range(1, count + 1)
    ]


def cpu_check_ms() -> float:
    """The fastest of three timings, in milliseconds, of a loop of CHECK_ADDITIONS additions.

    Python's speed on this machine now: a laptop on battery or in a power
    saving mode runs it slower than the same laptop plugged in.  It takes
    about a third of a second.
    """
    best = float("inf")
    for _ in range(CHECK_RUNS):
        start = time.perf_counter()
        total = 0
        for number in range(CHECK_ADDITIONS):
            total += number
        best = min(best, time.perf_counter() - start)
    return best * 1000


def cpu_layer() -> Layer:
    """The ``cpu`` row: the CPU check, which the fingerprint also records."""
    return Layer("cpu", cpu_check_ms())


def log_layer(folder: Path, count: int = LINES) -> Layer:
    """The ``log`` row: the session log's writer appends ``count`` lines to a scratch file in ``folder``.

    One write and one flush per line, as the session log writes a slow
    port's reads, in the config's folder, where the session log is: a disk
    or a scanner that slows the log slows this row.  The file is deleted
    after.

    Raises:
        OSError: The scratch file cannot be made or written.
    """
    from termapy.session_log import SessionLog

    handle, name = tempfile.mkstemp(prefix="speed_test_", suffix=".log", dir=folder)
    os.close(handle)
    path = Path(name)
    log = SessionLog()
    try:
        start = time.perf_counter()
        log.open(path)
        for line in load_lines(count):
            log.write("<", [line])
        log.close()
        ms = (time.perf_counter() - start) * 1000
    finally:
        log.close()
        path.unlink(missing_ok=True)
    return Layer("log", ms, lines=count)


class PortSink:
    """The lines the port row gets back: checked against the load, counted, and timed."""

    def __init__(self, count: int) -> None:
        self.count = count
        self.intact = 0
        self.last = time.perf_counter()
        self.done = threading.Event()
        self._expected = frozenset(load_lines(count))
        self._lock = threading.Lock()

    def record(self, lines: list[str]) -> None:
        """Count the lines that came back as they were sent.  Any thread: the reader's, or a frontend's after it rendered them."""
        with self._lock:
            self.intact += sum(1 for line in lines if line in self._expected)
            self.last = time.perf_counter()
            if self.intact >= self.count:
                self.done.set()


@dataclass(frozen=True)
class PortTest:
    """The port row: a loopback (LOOPBACK, or an adapter with TX joined to RX), opened 8N1 at ``baud``, and where a spy:// log goes."""

    port: str
    baud: int
    cap_folder: Path | None = None

    def run(
        self, count: int = LINES, deliver: Callable[[list[str], PortSink], object] | None = None
    ) -> Layer:
        """Send the load to the port a line at a time and read it back, through termapy's own send and reader.

        Each line goes out through ``serial_port.send_line``, the one way a
        text line is sent, with a CR LF ending so it is LINE_BYTES on the
        wire.  The port opens with termapy's default settings, 8N1 with no
        flow control, at ``baud``.  ``deliver`` gets each batch the reader hands
        on, on the reader's thread, and must never block; it calls
        ``sink.record`` once the
        batch has gone where it goes.  Without one, the batch is recorded
        as it arrives.  The row ends when every line is back, or
        PORT_IDLE_S after the last one once the load is written, and
        counts the lines that came back changed or not at all as lost.

        Raises:
            SpeedTestError: The port did not open, or no line came back.
            OSError: A write failed.
        """
        from termapy.config import open_serial
        from termapy.defaults import default_cfg
        from termapy.serial_engine import SerialEngine
        from termapy.serial_port import send_line

        cfg = default_cfg()
        cfg["serial"] = {**cfg["serial"], "port": self.port, "baud_rate": self.baud}
        cfg["eol"] = "\r\n"
        engine = SerialEngine(
            cfg, capture=None, open_fn=lambda c: open_serial(c, cap_folder=self.cap_folder)
        )
        if not engine.connect():
            raise SpeedTestError(f"{self.port} did not open: {engine.last_error}")
        sink = PortSink(count)
        hand_on = deliver or (lambda lines, to: to.record(lines))
        try:
            engine.start_reader(on_lines=lambda lines: hand_on(lines, sink))
            serial_port = engine.serial_port
            if serial_port is None:
                raise SpeedTestError(f"{self.port} closed as it opened")
            start = time.perf_counter()
            for line in load_lines(count):
                send_line(serial_port, line, cfg)
            while not sink.done.wait(0.1):
                if time.perf_counter() - sink.last > PORT_IDLE_S:
                    break
        finally:
            engine.disconnect()
        if sink.intact == 0:
            raise SpeedTestError(
                f"no line came back on {self.port}: port= names a loopback adapter, "
                "its TX joined to its RX"
            )
        ms = (sink.last - start) * 1000
        return Layer("port", ms, lines=sink.intact, lost=count - sink.intact)


def terminal_stream() -> TextIO | None:
    """The stream a terminal draws: stdout, or stderr when stdout goes to a file or a pipe; None with no terminal."""
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and stream.isatty():
            return stream
    return None


def terminal_layer(
    stream: TextIO, count: int = LINES, budget_s: float = TERMINAL_BUDGET_S
) -> Layer:
    """The ``terminal`` row: write the load to ``stream`` a line at a time, as a terminal app does.

    Writing stops after ``budget_s``, so on a slow terminal the row times
    the lines written by then.
    """
    start = time.perf_counter()
    written = 0
    for line in load_lines(count):
        stream.write(f"{line}\n")
        stream.flush()
        written += 1
        if time.perf_counter() - start >= budget_s:
            break
    ms = (time.perf_counter() - start) * 1000
    try:
        size: tuple[int, int] | None = tuple(os.get_terminal_size(stream.fileno()))
    except (OSError, ValueError):
        size = None  # a stream with no terminal size of its own
    return Layer("terminal", ms, lines=written, size=size)


def terminal_name() -> str | None:
    """The terminal termapy runs in, as it names itself: ``vscode 1.150.0``; None where none says."""
    program = os.environ.get("TERM_PROGRAM")
    if program:
        version = os.environ.get("TERM_PROGRAM_VERSION")
        return f"{program} {version}" if version else program
    if os.environ.get("WT_SESSION"):
        return "Windows Terminal"  # it sets WT_SESSION, not TERM_PROGRAM
    return os.environ.get("TERM") or None


@dataclass(frozen=True)
class Machine:
    """What a speed test ran on, by its parts, never its name or its user's.

    A fact termapy did not read on this OS is None.

    Attributes:
        os: The OS in a few words (``Windows 11 (10.0.26300)``).
        cpu: The CPU's name, or its architecture where the name is not read.
        threads: The CPU threads the OS reports.
        memory_bytes: The machine's memory.
        power_mode: The Windows power mode (``Balanced``).
        on_battery: Whether it ran on battery.
        battery_saver: Whether battery saver was on.
        gpus: The display adapters' names.
        termapy: termapy's version.
        python: Python's version and build (``python_build``).
        terminal: The terminal (``terminal_name``).
        screen: The columns and rows the test drew on.
    """

    os: str
    cpu: str | None
    threads: int | None
    memory_bytes: int | None
    power_mode: str | None
    on_battery: bool | None
    battery_saver: bool | None
    gpus: tuple[str, ...] | None
    termapy: str
    python: str
    terminal: str | None
    screen: tuple[int, int] | None

    def record(self) -> dict[str, object]:
        """The facts as JSON: names as the attributes, the screen as columns and rows."""
        return {
            "os": self.os,
            "cpu": self.cpu,
            "threads": self.threads,
            "memory_bytes": self.memory_bytes,
            "power_mode": self.power_mode,
            "on_battery": self.on_battery,
            "battery_saver": self.battery_saver,
            "gpus": None if self.gpus is None else list(self.gpus),
            "termapy": self.termapy,
            "python": self.python,
            "terminal": self.terminal,
            "screen": None
            if self.screen is None
            else {"columns": self.screen[0], "rows": self.screen[1]},
        }

    def notes(self) -> list[str]:
        """The facts as the lines a report shows under the rows: Machine, Graphics, Software.

        A fact not read is left out, and so is the Graphics line with no
        GPU read.
        """
        from termapy.scripting import format_size

        cpu = self.cpu
        if cpu and self.threads:
            cpu = f"{cpu} ({self.threads} threads)"
        power = f"power mode {self.power_mode}" if self.power_mode else None
        machine = [
            self.os,
            cpu,
            format_size(self.memory_bytes) if self.memory_bytes else None,
            power,
            "on battery" if self.on_battery else None,
            "battery saver on" if self.battery_saver else None,
        ]
        screen = f"{self.screen[0]} x {self.screen[1]}" if self.screen else None
        software = [
            f"termapy {self.termapy}",
            f"Python {self.python}",
            self.terminal,
            screen,
        ]
        lines = [f"Machine:  {', '.join(part for part in machine if part)}"]
        if self.gpus:
            lines.append(f"Graphics: {', '.join(self.gpus)}")
        lines.append(f"Software: {', '.join(part for part in software if part)}")
        return lines


def read_machine(screen: tuple[int, int] | None = None) -> Machine:
    """Read the machine a speed test runs on (``host_facts``): a host fact, behind ``host_info``.

    Args:
        screen: The columns and rows the test drew on, where it drew.
    """
    from termapy.host_facts import read_cpu_name, read_gpus, read_memory, read_os, read_power
    from termapy.release import VERSION

    os_facts = read_os()
    memory = read_memory()
    power = read_power()
    gpus = read_gpus()
    return Machine(
        os=os_facts.summary,
        cpu=read_cpu_name() or os_facts.processor or os_facts.machine,
        threads=os.cpu_count(),
        memory_bytes=None if memory is None else memory[0],
        power_mode=None if power is None else power.mode,
        on_battery=None if power is None or power.plugged_in is None else not power.plugged_in,
        battery_saver=None if power is None else power.battery_saver,
        gpus=None if gpus is None else tuple(gpu.name for gpu in gpus),
        termapy=VERSION,
        python=python_build(),
        terminal=terminal_name(),
        screen=screen,
    )


def python_build() -> str:
    """Python's version and implementation, and how it was built: a GIL or free-threaded build, debug, dev mode.

    The build is what makes the same termapy fast on one machine and slow
    on another, so a report of a slow session names it.
    """
    import sysconfig

    build = [sys.implementation.name]
    if sysconfig.get_config_var("Py_GIL_DISABLED"):
        gil_on = getattr(sys, "_is_gil_enabled", lambda: True)()
        build.append("free-threaded, GIL on" if gil_on else "free-threaded, GIL off")
    else:
        build.append("GIL build")
    if hasattr(sys, "gettotalrefcount"):
        build.append("debug build")
    if sys.flags.dev_mode:
        build.append("dev mode")
    return f"{sys.version.split()[0]} ({', '.join(build)})"
