"""Built-in plugin: abort a running script."""

from __future__ import annotations

from typing import TYPE_CHECKING

from termapy.plugins import CmdResult, Command

if TYPE_CHECKING:
    from termapy.plugins import PluginContext


# ── Handlers ─────────────────────────────────────────────────────────────────
# A handler's docstring is its developer help: /help.dev <command> prints it
# and developer /search indexes it, so keep it true (registry handler-docstring).


def _handler(ctx: PluginContext, args: str) -> CmdResult:
    """Abort a running script if one is executing.

    Signals the script runner's stop event, which is checked between
    each line of the script. The script will stop at the next line
    boundary. Has no effect if no script is running.

    Args:
        ctx: Plugin context for state and output.
        args: Ignored (no arguments accepted).
    """
    if ctx.internal.in_script():
        ctx.internal.script_stop_event.set()
        ctx.io.output("Stopping script...")
        return CmdResult.ok(value="stopping")
    ctx.io.output("No script running.")
    return CmdResult.ok(value="idle")


# ── COMMAND (must be at end of file) ──────────────────────────────────────────
COMMAND = Command(
    group="terminal",
    name="stop",
    help="Abort a running script.",
    handler=_handler,
)
