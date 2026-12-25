"""UIHandle -- TUI-strict operations that require the right environment.

Reachable as ``ctx.ui.*``.  Every gated method here checks a
capability and raises :class:`MissingCapability` if the host can't
actually deliver it.

Self-contained dataclass: every operation is a callable field that
the host wires at construction time.  Capability gating reads the
context's own ``CapabilitySet`` (``_capabilities``, wired by
``PluginContext.__post_init__``).

Method-to-capability map:

  - ``confirm``           -> ``confirm_dialog`` (also implies ``block_until``)
  - ``export_screenshot`` -> ``screen_capture``
  - ``get_screen_text``   -> (not gated; ``""`` where there is no screen)
  - ``exit_app``          -> (not gated; ends the session in the TUI
                              and the CLI and does nothing over MCP,
                              so always safe to call.  ``/exit`` keeps
                              itself out of MCP with
                              ``Command.needs=CapabilitySet.INTERACTIVE``)
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from termapy.plugins.capabilities import CapabilitySet, MissingCapability

if TYPE_CHECKING:
    from termapy.plugins.command import CmdResult
    from termapy.speed_test import Layer, PortTest


def _no_switch_ui(mode: str) -> CmdResult:
    """The default ``switch_ui``: a host that hands its terminal to no other mode."""
    from termapy.plugins.command import CmdResult

    return CmdResult.fail(msg=f"Not available here: {mode}")


@dataclass
class UIHandle:
    """TUI-strict operations: confirm dialog, screenshots, exit, switching the UI."""

    # Backing callables.  Defaults are no-ops; hosts wire concrete
    # implementations.
    _confirm_impl: Callable = lambda message: False
    _export_screenshot_impl: Callable = lambda: ""
    _get_screen_text_impl: Callable = lambda: ""
    _exit_app_impl: Callable = lambda: None
    _switch_ui_impl: Callable = _no_switch_ui
    # A frontend with no rows of its own (MCP) still runs the loopback.
    _speed_layers_impl: Callable[[int, PortTest], list[Layer]] = lambda count, port_test: [
        port_test.run(count)
    ]

    # What the gates ask: the context's CapabilitySet of the moment.
    _capabilities: Callable[[], CapabilitySet] = CapabilitySet

    def _require(self, flag: str, method: str) -> None:
        """Raise MissingCapability if the host doesn't provide ``flag``."""
        if not getattr(self._capabilities(), flag, False):
            raise MissingCapability(
                f"ctx.ui.{method} requires {flag} capability; "
                f"declare needs=CapabilitySet({flag}=True) on your Command"
            )

    # ── Modal dialog ─────────────────────────────────────────────────

    def confirm(self, message: str) -> bool:
        """Show a Yes/Cancel dialog.  Blocks until the user answers.

        Must be called from a background worker thread (the script
        runner provides this; the REPL/CLI event loop does not).

        Raises:
            MissingCapability: if the environment doesn't provide
                ``confirm_dialog``.
        """
        self._require("confirm_dialog", "confirm")
        return self._confirm_impl(message)

    # ── Screen capture ───────────────────────────────────────────────

    def export_screenshot(self) -> str:
        """Return the current TUI render surface as SVG text, what ``/ss.svg`` writes.

        Raises:
            MissingCapability: if the environment doesn't provide
                ``screen_capture``.
        """
        self._require("screen_capture", "export_screenshot")
        return self._export_screenshot_impl()

    def get_screen_text(self) -> str:
        """Return all visible TUI output as plain text.

        In environments without screen capture (CLI, MCP) hosts wire
        the impl to return ``""``; ``/grep`` and similar handle that
        as "no scrollback here."  Not gated, because callers expect
        ``""`` as the no-op sentinel rather than ``MissingCapability``.
        """
        return self._get_screen_text_impl()

    # ── Speed test ───────────────────────────────────────────────────

    def speed_layers(self, count: int, port_test: PortTest) -> list[Layer]:
        """The speed test's rows this frontend times, for ``/app.speedtest``: the loopback's, and its own.

        Every frontend runs ``port_test``; the TUI takes
        its lines on through its own receive path.  The TUI also times its
        receive path, its output pane, the frames its terminal draws and
        plain text in that terminal; the CLI times its terminal; a frontend
        with no terminal (MCP) times nothing more.  Not capability-gated:
        the command checks ``device_writes`` before it names an adapter.

        Args:
            count: The lines of the load.
            port_test: The loopback to run.

        Raises:
            SpeedTestError: The loopback did not open, or nothing came back.
            OSError: A write to the loopback failed.
        """
        return self._speed_layers_impl(count, port_test)

    # ── App lifecycle ────────────────────────────────────────────────

    def exit_app(self) -> None:
        """End the session: the TUI shuts down, the CLI ends after this command.

        In the CLI a running script stops before its next line and the
        prompt loop ends.  Not capability-gated at the handle level: the
        underlying impl is a no-op over MCP, so it's always safe to
        call.  ``/exit`` declares ``needs=CapabilitySet.INTERACTIVE`` to
        keep itself out of MCP and other non-interactive environments.
        """
        self._exit_app_impl()

    def switch_ui(self, mode: str) -> CmdResult:
        """Leave this frontend for ``mode`` (``tui``, ``cli``, ``vt100``), the host's own act.

        One command per mode, ``/app.tui``, ``/app.cli`` and ``/app.vt100``,
        each with one handler in every frontend (registry
        ``one-handler-per-command``); what the switch does is the host's,
        wired here.  A host already in ``mode`` says so and succeeds, so a
        script written for one frontend runs in the other.  Not gated
        at the handle level: the commands declare the capabilities a switch
        needs (``console`` for a mode that takes over the terminal).

        Returns:
            The host's ``CmdResult``.
        """
        return self._switch_ui_impl(mode)
