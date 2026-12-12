"""TUI-specific REPL hooks registered against the app's ReplEngine.

What is left here needs the app itself: the picker door, the VT100
widget-tour demo, and ``/help.open`` (``TerminalHost``'s handler, which the
CLI registers too).  A command a plugin can express through
``PluginContext`` is a builtin; the screenshots are (``ss.py``), reaching
the screen through ``ctx.ui``.  The ``CapabilitySet`` declaration on each
hook's ``Command`` keeps it to the environments that can run it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from termapy.plugins import CapabilitySet, CmdResult, Command

if TYPE_CHECKING:
    from termapy.app import SerialTerminal
    from termapy.plugins import PluginContext


def register_tui_hooks(app: SerialTerminal) -> None:
    """Register TUI-specific commands as plugin hooks."""

    # Make a bare /cfg, /run, /proto, /port (and every other command that
    # declares picker=) behave like clicking the matching title-bar
    # button: the dispatcher calls this for them.  CLI and MCP leave it
    # None, so their handlers' own bare fallbacks run.
    app.repl.ctx.internal._open_picker = app._open_picker

    # Named, documented handlers: /help.dev prints these docstrings
    # (registry handler-docstring); a lambda would have none.
    def _switch_to_vt100_demo(ctx: PluginContext, args: str) -> CmdResult:
        """Open the VT100 widget-tour demo device; Ctrl-] returns."""
        return app._switch_to_vt100(demo=True)

    # /run and its sub_commands (.help, .list, .dump, .show, .explore,
    # .profile) are owned by the run.py builtin -- its
    # picker="run" opens the Run picker through ctx.internal._open_picker,
    # wired at the top of this function.
    # /app.tui, /app.cli and /app.vt100 are the app builtin's; the TUI's
    # act behind them is ctx.ui.switch_ui (SerialTerminal._switch_ui).
    app.repl.register_hook(
        Command(
            name="demo.vt100",
            help="Switch to the VT100 widget-tour demo device (Ctrl-] returns).",
            handler=_switch_to_vt100_demo,
            needs=CapabilitySet(tui_mode=True, console=True),
        ),
        source="app",
    )
    app.repl.register_hook(
        Command(
            name="help.open",
            args="{topic}",
            help="Open help in the browser.",
            handler=app._hook_help_open,  # TerminalHost's: the CLI's handler too
            needs=CapabilitySet.GUI_APPS,
            shows=True,
        ),
        source="app",
    )
