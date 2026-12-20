"""A wait a person can watch and stop: the one loop behind ``/delay`` and ``/port.connect timeout=``.

Beside it, ``print_lines``: a file's text printed a person can stop, behind
``/cfg.file`` and the ``.dump`` family, since a big file prints for seconds.
``stopped`` is the one answer for a stopped wait, and ``keeps_timing`` the
one check that a wait between writes reaches the device as written.

It ticks the frontend's progress display (``ctx.internal.delay_progress``:
the TUI's bar or script overlay, the CLI's bar, nothing over MCP) and ends
early when the script-stop event is set, which Escape (TUI), Ctrl+C (CLI)
and a script's Stop button do.  Given ``until``, it ends as soon as that
returns True, which is how a command waits for something rather than for
a time.

A wait typed at the prompt is the outermost cancellable operation, so it
clears a stop an earlier Escape left set; inside a script or a paste the
stop belongs to that run and is honored.  ``claim_stop`` is that rule, the
one place a command clears the stop (registry ``plugin-never-clears-stop``).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Literal

from termapy.plugins.command import CmdResult

if TYPE_CHECKING:
    import threading

    from termapy.plugins.context import PluginContext

# Progress redraw and stop-check interval.
TICK_S = 0.25
# Shorter waits draw no progress bar: it would flash and vanish.  Their
# words still show; the frontends read this to leave the bar out.
PROGRESS_MIN_S = 1.0

Outcome = Literal["met", "elapsed", "stopped"]


def claim_stop(ctx: PluginContext) -> threading.Event:
    """The script-stop event, cleared when this command is the outermost cancellable operation.

    Typed at the prompt, a stop an earlier Escape left set would end the
    command before it starts, so it is cleared.  Inside a script or a
    paste (``in_sequence``) the stop belongs to that run and stays:
    clearing it erased the Escape that should end the run (review
    2026-11-26, E20).  Every command that waits on the stop takes it here,
    so no plugin clears it itself (registry ``plugin-never-clears-stop``).

    Args:
        ctx: The command's context.

    Returns:
        The event to wait on.
    """
    stop = ctx.internal.script_stop_event
    if not ctx.internal.in_sequence():
        stop.clear()
    return stop


def wait(
    ctx: PluginContext,
    seconds: float,
    until: Callable[[], bool] | None = None,
    *,
    interval: float = TICK_S,
    label: str = "",
) -> Outcome:
    """Wait up to ``seconds``, or until ``until()`` is True, showing progress and honoring a stop.

    Args:
        ctx: The command's context: its stop event, progress display and
            output level.
        seconds: The longest wait.
        until: Checked first and then every ``interval``; the wait ends
            when it returns True.  None waits the whole time.
        interval: How often ``until`` is checked and progress redrawn.
        label: What the wait is for, in words.  The frontend places it
            beside its progress: the TUI in the prompt's ghost text, the
            CLI as a line before its bar, MCP nowhere.  Empty for a wait
            that needs no words (``/delay``, which says its own).

    Returns:
        ``"met"`` when ``until`` returned True, ``"elapsed"`` when the time
        ran out, ``"stopped"`` when a stop or Ctrl+C ended it.
    """
    stop = claim_stop(ctx)
    shows = ctx.output_level in ("normal", "verbose") and (seconds >= PROGRESS_MIN_S or label)
    progress = ctx.internal.delay_progress if shows else None
    t0 = time.monotonic()
    try:
        while True:
            # The tick comes first, so a wait met at its first check has
            # still said what it was for.
            elapsed = time.monotonic() - t0
            if progress is not None:
                progress(min(elapsed, seconds), seconds, False, label)
            if until is not None and until():
                return "met"
            if elapsed >= seconds:
                return "elapsed"
            if stop.wait(min(interval, seconds - elapsed)):
                return "stopped"
    except KeyboardInterrupt:
        # The CLI's Ctrl+C is the TUI's Escape: it ends the wait and any
        # script the wait is in, instead of leaving the CLI's loop.
        stop.set()
        return "stopped"
    finally:
        if progress is not None:
            progress(seconds, seconds, True, label)


def stopped(ctx: PluginContext, what: str) -> CmdResult:
    """The failure for a command a stop ended: the script's words inside one, ``<what> canceled.`` at the prompt.

    Args:
        ctx: The command's context.
        what: What was canceled, in sentence case (``Delay 3s``).
    """
    if ctx.internal.in_script():
        return CmdResult.fail(msg="Script stopped.")
    return CmdResult.fail(msg=f"{what} canceled.")


def keeps_timing(ctx: PluginContext) -> bool:
    """True unless the open port is across a network, where a wait between writes cannot hold (``local_timing``).

    The network stretches or drops a gap, so a command that times its
    writes (``/proto.send 01 ~10ms 02``, ``/port.rts on ~200ms off``)
    refuses there with ``state_message("local_timing", ...)``.
    """
    effective = ctx.internal.effective_capabilities
    return effective is None or effective().local_timing


def print_lines(ctx: PluginContext, lines: Sequence[str], color: str = "dim") -> int:
    """Print ``lines`` on the result channel, ending early when a stop is asked; how many printed.

    The one loop behind a command whose answer is a file's text
    (``/cfg.file``, ``/show``, the ``/log`` dumps): a big file prints for
    seconds in the TUI, and Escape, the "escape to cancel" the prompt
    shows, or the CLI's Ctrl+C ends it with a line saying how far it got.
    The command's value is the whole text still; only the screen stops.
    It takes the stop through ``claim_stop``, as ``wait`` does.

    Args:
        ctx: The command's context: its stop event and output.
        lines: The lines to print.
        color: Their color.

    Returns:
        How many lines were printed.
    """
    stop = claim_stop(ctx)
    printed = 0
    try:
        for line in lines:
            if stop.is_set():
                break
            ctx.io.result(line, color)
            printed += 1
    except KeyboardInterrupt:
        # The CLI's Ctrl+C is the TUI's Escape, as in wait.
        stop.set()
    if printed < len(lines):
        ctx.io.result(f"Stopped after {printed} of {len(lines)} lines.", "yellow")
    return printed
