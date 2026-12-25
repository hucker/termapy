"""The screen ``/app.speedtest`` draws on in the TUI: a full screen of scrolling text, timed (``speed_test``).

It times the rows the TUI alone has, and the ``port`` row the whole way:
each batch the loopback's reader hands on is posted here and rendered
through the TUI's own receive code before it counts.  ``rx`` posts the load from another
thread one line per message, as the reader posts a slow port's reads, and
renders each through the TUI's own receive code
(``SerialTerminal._write_batch``) into this screen's pane.  ``pane`` renders
the load the way a backlog is rendered, a batch per write, without drawing.
``screen`` scrolls a full screen of new lines per frame and counts the frames
per second the terminal takes.  The TUI stays on screen throughout.

Textual hands each frame to a writer thread through a queue of 30
(``WRITER_QUEUE_FRAMES``), so the first 30 frames cost only Textual's own
time, however slow the terminal.  The row draws those first and does not time them; once
the queue is full, each new frame waits for the terminal to take one, and
the frames timed after that run at the terminal's pace.  Textual draws at
most 60 frames a second (``TEXTUAL_FPS``), so a good terminal shows about 60.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from rich.text import Text
from textual import on
from textual.message import Message
from textual.screen import Screen
from textual.widgets import RichLog

from termapy.speed_test import Layer, load_lines

if TYPE_CHECKING:
    from collections.abc import Callable

    from textual.app import ComposeResult

    from termapy.speed_test import PortSink, PortTest

# Received lines reach the pane a batch at a time, in one write, as the
# TUI's reader hands them on (``SerialTerminal._write_batch``).
PANE_BATCH_LINES = 50
# Textual's writer queue (textual.drivers._writer_thread.MAX_QUEUED_WRITES):
# the screen row fills it without timing it, then times frames for SCREEN_BUDGET_S.
WRITER_QUEUE_FRAMES = 30
SCREEN_BUDGET_S = 2.0
# The rx row counts the lines rendered by then; the rest drain unrendered,
# so a slow machine makes the row shorter instead of the test longer.
RX_BUDGET_S = 5.0


class SpeedScreen(Screen[None]):
    """A full screen of scrolling text that ``/app.speedtest`` times, then closes."""

    DEFAULT_CSS = """
    SpeedScreen RichLog {
        height: 1fr;
    }
    """

    class RxLine(Message):
        """One received line, posted from another thread as the reader posts a read."""

        def __init__(self, line: str) -> None:
            super().__init__()
            self.line = line

    class PortLines(Message):
        """A batch the loopback's reader handed on, and the sink that counts it once rendered."""

        def __init__(self, lines: list[str], sink: PortSink) -> None:
            super().__init__()
            self.lines = lines
            self.sink = sink

    def __init__(
        self, max_lines: int | None, write_rx: Callable[[list[str], RichLog], None]
    ) -> None:
        """Make the screen.

        Args:
            max_lines: The lines the session's output pane keeps, so this
                pane renders as that one does.
            write_rx: The TUI's receive render, given the lines and the
                pane to render them into.
        """
        super().__init__()
        self._max_lines = max_lines
        self._write_rx = write_rx
        self._rx_expected = 0
        self._rx_rendered = 0
        self._rx_stopped = False
        self._rx_done = asyncio.Event()
        self._frame = 0

    def compose(self) -> ComposeResult:
        """One output pane, the whole screen."""
        yield RichLog(max_lines=self._max_lines, markup=False, wrap=False)

    @on(PortLines)
    def _on_port_lines(self, message: PortLines) -> None:
        """Render a batch from the loopback as the TUI renders a read, then count it."""
        self._write_rx(message.lines, self.query_one(RichLog))
        message.sink.record(message.lines)

    @on(RxLine)
    def _on_rx_line(self, message: RxLine) -> None:
        """Render one posted line as the TUI renders a read, and count it."""
        if self._rx_stopped:
            return  # past the budget: the rest drain unrendered
        self._write_rx([message.line], self.query_one(RichLog))
        self._rx_rendered += 1
        if self._rx_rendered == self._rx_expected:
            self._rx_done.set()

    def _post_lines(self, lines: list[str]) -> None:
        """Post each line as its own message.  Runs off the main thread, as the reader does."""
        for line in lines:
            self.post_message(self.RxLine(line))

    async def _rx(self, lines: list[str]) -> Layer:
        """The ``rx`` row: the lines posted one per message and rendered by the TUI's receive code."""
        self._rx_expected = len(lines)
        start = time.perf_counter()
        await asyncio.to_thread(self._post_lines, lines)
        try:
            await asyncio.wait_for(self._rx_done.wait(), RX_BUDGET_S)
        except TimeoutError:
            self._rx_stopped = True
        ms = (time.perf_counter() - start) * 1000
        return Layer("rx", ms, lines=self._rx_rendered)

    async def _refreshed(self) -> None:
        """Wait until the screen has been drawn once more."""
        drawn = asyncio.Event()
        self.call_after_refresh(drawn.set)
        await drawn.wait()

    async def _frames(
        self, lines: list[str], frames: int | None, budget_s: float
    ) -> tuple[int, float]:
        """Draw ``frames`` frames, or as many as fit in ``budget_s``: ``(frames drawn, ms)``.

        None draws until the budget runs out.

        Each frame scrolls a full screen of lines not shown yet, so the whole
        pane is drawn again, as a flood of received text draws it.
        """
        log = self.query_one(RichLog)
        rows = max(1, log.size.height)
        drawn = 0
        start = time.perf_counter()
        while (frames is None or drawn < frames) and time.perf_counter() - start < budget_s:
            first = (self._frame + drawn) * rows
            page = [Text(lines[(first + row) % len(lines)]) for row in range(rows)]
            log.write(Text("\n").join(page))
            await self._refreshed()
            drawn += 1
        self._frame += drawn
        return drawn, (time.perf_counter() - start) * 1000

    async def measure(self, count: int, port_test: PortTest) -> list[Layer]:
        """Time the loopback, the receive path, the pane and the frames with ``count`` lines.

        Raises:
            SpeedTestError: The loopback did not open, or nothing came back.
            OSError: A write to the loopback failed.
        """
        log = self.query_one(RichLog)
        await self._refreshed()  # laid out, so a write renders at the pane's width
        # The reader hands each batch on without blocking; it counts once rendered.
        port = await asyncio.to_thread(
            port_test.run, count, lambda lines, sink: self.post_message(self.PortLines(lines, sink))
        )
        lines = load_lines(count)
        rx = await self._rx(lines)

        start = time.perf_counter()
        for at in range(0, count, PANE_BATCH_LINES):
            batch = [Text.from_ansi(line) for line in lines[at : at + PANE_BATCH_LINES]]
            log.write(Text("\n").join(batch))
        pane_ms = (time.perf_counter() - start) * 1000
        pane = Layer("pane", pane_ms, lines=count)

        # Fill Textual's writer queue without timing it, then time the frames the
        # terminal takes; a budget caps each, so a slow screen ends the row.
        await self._frames(lines, WRITER_QUEUE_FRAMES, SCREEN_BUDGET_S)
        frames, screen_ms = await self._frames(lines, None, SCREEN_BUDGET_S)
        size = (self.app.size.width, self.app.size.height)
        screen = Layer("screen", screen_ms, frames=frames, size=size)
        return [port, rx, pane, screen]
