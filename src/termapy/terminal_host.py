"""Base class for the TUI, CLI and MCP frontends: builds the PluginContext, owns the one TX path.

Owns the shared serial-I/O, dispatch, capture, help-server, and
hook-handler logic that both the Textual TUI (``app.py``) and the
headless CLI (``cli.py``) need.  Subclasses provide output, threading,
and UI-specific hooks.

No Textual or Rich imports - those stay in the subclasses.
"""

from __future__ import annotations

import copy
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, ClassVar

from termapy import load_report
from termapy.config import (
    CURRENT_CONFIG_VERSION,
    SessionChange,
    cap_folder_of,
    is_scratch_config,
    load_config,
    mcp_log_path,
    open_serial,
    open_with_system,
    reveal_in_file_manager,
    save_settings,
    session_changes,
    session_log_file,
)
from termapy.config_resolve import resolve_config
from termapy.defaults import SESSION_FLAG_KEYS, cfg_key_path, cfg_seconds, cfg_value, quiet_start
from termapy.folders import DEV
from termapy.plugins import CmdResult, InternalHandle, PluginContext
from termapy.plugins.capabilities import DISCONNECTED, STATE_MESSAGES, state_message
from termapy.plugins.output_levels import OUTPUT_LEVEL_RANK, OUTPUT_MIN_RANK
from termapy.scripting import strip_ansi
from termapy.serial_engine import open_failure_text
from termapy.serial_port import eol_label_markup, strip_eol_markers
from termapy.session_log import (
    LOG_STARTED,
    LOG_STOPPED,
    SESSION_START,
    STATUS_MARKER,
    SessionLog,
)
from termapy.typed_lines import TypedLine

if TYPE_CHECKING:
    from termapy.capture import CaptureEngine, CaptureResult
    from termapy.repl import ReplEngine, ScriptRun
    from termapy.serial_engine import SerialEngine

# What a connect to the port already open says: on the status line for a
# button, on the command's result for /port.connect.
_ALREADY_CONNECTED = "Already connected."


def reset_drop_note(kind: str) -> str:
    """What a frontend shows when ``/port.reset.<kind>`` drops the port, in place of the lost-port error."""
    return f"Reset {kind}: port dropped, reopening..."


def _format_resolved_line(spec: str, actual: str) -> str:
    """Build the 'Resolved X -> Y' status line shown on connect.

    Called only when the config's port spec opened another port than it
    names (``same_port``: ``ttyUSB0`` is ``/dev/ttyUSB0``, not a resolve).  Consults
    ``resolve_port_trace`` to say which candidate in a fallback chain
    won, so "Resolved A1B2C3D4|COM3 -> COM4" tells the user exactly
    which lookup path got them here.
    """
    from termapy.port_control import (
        MATCH_AMBIGUOUS,
        MATCH_LITERAL,
        MATCH_RESERVED,
        MATCH_SERIAL,
        MATCH_URL,
        resolve_port_trace,
    )

    reasons = {
        MATCH_LITERAL: "literal",
        MATCH_SERIAL: "serial number",
        MATCH_RESERVED: "reserved",
        MATCH_URL: "URL",
    }
    # Find which candidate in the chain was the first to resolve.  If
    # none reports a match reason, we still show the spec -> actual
    # translation but without a reason (edge case: would only happen
    # if an unusual pyserial URL resolved implicitly).
    trace = resolve_port_trace(spec)
    winning_candidate = None
    winning_reason = None
    for candidate, reason in trace:
        if reason is not None and reason != MATCH_AMBIGUOUS:
            winning_candidate = candidate
            winning_reason = reason
            break

    if winning_reason is not None and winning_reason in reasons:
        reason_label = reasons[winning_reason]
    elif winning_reason is not None:
        reason_label = winning_reason
    else:
        reason_label = "match"

    if "|" in spec and winning_candidate is not None:
        return f"Resolved {spec} -> {actual} ({reason_label} matched {winning_candidate})"
    if winning_reason is not None:
        return f"Resolved {spec} -> {actual} ({reason_label} match)"
    return f"Resolved {spec} -> {actual}"


class TerminalHost:
    """Base class shared by TUI and CLI terminal frontends.

    Not an ABC (Textual's ``App`` metaclass conflicts with ``ABCMeta``).
    Subclasses must override the methods marked *override required* below
    and set the following attributes before calling any base methods:

    * ``cfg``          - config dict
    * ``config_path``  - path to the config file
    * ``engine``       - ``SerialEngine`` instance
    * ``repl``         - ``ReplEngine`` instance
    * ``capture``      - ``CaptureEngine`` instance
    * ``ctx``          - ``PluginContext`` (set by subclass ``_setup_context``)
    * ``session_log``  - ``SessionLog``, which stays closed in a frontend that keeps none
    """

    # /log.stop's state: the log stays closed, through a config switch, until /log.start.
    _log_stopped: bool = False
    # Set when ctx.internal.typed_lines is read; see _dispatch_typed.
    _typed_lines_read: bool = False
    # The frontend's name, ``$(FRONT_END)``; each frontend sets its own.
    front_end: ClassVar[str] = "unknown"
    # What session_changes compares against: the config as its load left it
    # and the session-flag keys' flags as the load seeded them (_note_loaded).
    _loaded_cfg: Any = MappingProxyType({})
    _seeded_flags: Any = MappingProxyType({})

    # -- Attributes set by subclass __init__ ----------------------------------

    cfg: dict
    config_path: str
    repl: ReplEngine
    ctx: PluginContext
    prefix: str
    # Set as ``_engine`` / ``_capture``; read through the properties below,
    # the same in every frontend.
    _engine: SerialEngine
    _capture: CaptureEngine
    session_log: SessionLog
    # The /port.reset.* running now ("soft" or "hard"), "" for none: set on
    # the command's thread, read on the reader's and on main.
    _resetting: str = ""

    @property
    def engine(self) -> SerialEngine:
        """This frontend's ``SerialEngine``."""
        return self._engine

    @property
    def capture(self) -> CaptureEngine:
        """This frontend's ``CaptureEngine``."""
        return self._capture

    # -- Override required (subclass must implement) --------------------------

    def _setup_context(self) -> None:
        """Build and assign ``self.ctx`` for this frontend.  Subclass must override."""
        raise NotImplementedError

    def write(self, text: str, color: str = "") -> None:
        """Write text to the frontend output."""
        raise NotImplementedError

    def write_markup(self, text: str) -> None:
        """Write Rich markup text to the frontend output."""
        raise NotImplementedError

    def status(self, text: str, color: str = "") -> None:
        """Write an indented status message."""
        raise NotImplementedError

    def _log(self, direction: str, text: str) -> None:
        """Log callback for serial engine."""
        raise NotImplementedError

    def _start_reader(self) -> None:
        """Start the background serial reader thread."""
        raise NotImplementedError

    def _confirm(self, message: str) -> bool:
        """Prompt for user confirmation."""
        raise NotImplementedError

    def _run_script(
        self,
        name: str,
        profile: bool = False,
        verbose: bool = False,
        echo: bool = False,
        temporary: bool = False,
    ) -> CmdResult:
        """Find the script ``name`` as ``/run`` does and run it: what ``ctx.internal.run_script`` is.

        Returns:
            ``ScriptRun.answer``: the path, with the count and whether the
            run finished as data, failing when a line failed or the run
            ended early (registry ``run-answers-for-its-lines``); a run
            nested in a running script answers as a nested ``/run`` line
            does.  ``ReplEngine.start_script``'s refusal when it did not
            start: a ``temporary`` script is then still the caller's to
            delete.
        """
        path, result = self.repl.start_script(name)
        if path is None:
            return result
        nested = len(self.repl.script_stack) > 1
        run = self._run_started_script(
            path, profile=profile, verbose=verbose, echo=echo, temporary=temporary
        )
        return run.answer(path, nested=nested) if run is not None else result

    def _run_started_script(
        self,
        path: Path,
        profile: bool = False,
        verbose: bool = False,
        echo: bool = False,
        temporary: bool = False,
    ) -> ScriptRun | None:
        """Run the lines of a script ``start_script`` let in; the per-frontend half of ``_run_script``.

        The CLI and MCP run them here, on the caller's thread.  The TUI
        overrides it with a worker that also posts the ``ScriptStarted`` /
        ``ScriptProgress`` / ``ScriptFinished`` messages its overlay
        listens for.

        The script session takes a Ctrl+C as a stop; one that lands
        outside it is caught here, so it never ends the CLI prompt either.

        Returns:
            How the run went, as ``ReplEngine.run_script`` answers it;
            ``None`` only when the TUI is shutting down.
        """
        try:
            # The engine's own writer, which a --json or > file capture
            # takes over, so the run's lines land in what it captures.
            return self.repl.run_script(
                path,
                dispatch=self.ctx.dispatch,
                profile=profile,
                verbose=verbose,
                echo=echo,
                temporary=temporary,
            )
        except KeyboardInterrupt:
            from termapy.repl import ScriptRun

            self.status("Script interrupted", "red")
            return ScriptRun(0, finished=False)

    def _fire_app_start(self) -> None:
        """Start the session's lifecycle: pre-start, then start, in every frontend.

        The one place the app start is announced (registry
        ``prestart-before-start``).  Pre-start first: the shared work every
        frontend needs (:meth:`_register_vars`), the frontend's own
        (:meth:`_on_app_prestart`), then the ``on_app_prestart`` hooks.
        Then ``on_app_start``, whose config load prints the load report --
        so what pre-start sets up, the variables and the session log, is
        in place before anything else happens.  The diagnostic log opens
        first of all, so a failure anywhere after it has a file to go to.
        """
        from termapy import diag_log

        # No config here: on_app_start's load, below, records it as its header.
        diag_log.start(self.front_end)
        self._register_vars()
        self._leave_breadcrumb()
        if self._watch_stop_at_start:
            self._watch_for_stop()
        self._on_app_prestart()
        self.repl.fire_lifecycle("on_app_prestart")
        self.repl.fire_lifecycle("on_app_start")

    def _leave_breadcrumb(self) -> None:
        """Tell ``/app.alive`` and ``termapy --alive`` what this session holds.

        Called when the session starts, connects, disconnects, loses its
        port, switches config and changes the open port's settings, so the
        breadcrumb always names the port this process has open and how
        (``breadcrumbs``).  A one-shot (``--run``, ``-e``) skips what costs
        time to read: who started it and the port's serial number.
        """
        from termapy import breadcrumbs
        from termapy.config import port_settings

        detailed = not getattr(self, "is_oneshot", False)
        serial_cfg = self.cfg.get("serial") or {}
        open_port = (self.engine.open_device or "") if self.engine.is_connected else ""
        port_serial = ""
        if open_port and detailed:
            from termapy.port_control import serial_number

            port_serial = serial_number(open_port)
        breadcrumbs.leave(
            self.front_end,
            config=self.config_path or "",
            port=str(serial_cfg.get("port") or ""),
            open_port=open_port,
            settings=port_settings(self.cfg) if open_port else "",
            port_serial=port_serial,
            log=str(self.session_log_path() or ""),
            detailed=detailed,
        )

    # Whether the start answers another termapy's request to leave.  MCP
    # starts answering later, once its signal handler can turn one into its
    # normal shutdown (``run_mcp_stdio``).
    _watch_stop_at_start: ClassVar[bool] = True

    def _watch_for_stop(self) -> None:
        """Answer a request to leave (``/app.stop``, ``--stop``) with :meth:`_leave_on_request`.

        The request is ``breadcrumbs.request_stop``'s; this process's watch
        finds it within ``STOP_POLL_S`` and calls the method on its own thread
        (registry ``stop-asks-first``).
        """
        from termapy import breadcrumbs

        breadcrumbs.on_stop_request(self._leave_on_request)

    def _stop_watching(self) -> None:
        """The session is ending: hold a request to leave for the next frontend of this process."""
        from termapy import breadcrumbs

        breadcrumbs.release_stop_request(self._leave_on_request)

    def _leave_on_request(self, by: int) -> None:
        """Leave because termapy ``by`` asked, the way ``/exit`` leaves, without asking anything.

        Called on the stop watch's thread.  Each frontend leaves its own
        way; the base has no session to leave.
        """

    def _register_vars(self) -> None:
        """Register the session's variables: ``$(FRONT_END)``, ``$(CFG)``, ``$(CFG.*)``, ``$(PORT.*)``.

        The same set in every frontend, named by its :attr:`front_end`.
        The ``CFG`` and ``PORT`` values are read when expanded, so a config
        switch or a reconnect needs no second registration.  ``PORT.*`` is the
        port open now (``PORT.NAME`` is ``COM9`` for a config that connects by
        serial number), empty while none is open: it never looks a port up.
        """
        from termapy.variables import (
            register_cfg_vars,
            register_port_vars,
            set_context_var,
            set_launch_var,
        )

        set_launch_var("FRONT_END", self.front_end)
        set_context_var(
            "CFG",
            lambda: Path(self.config_path).stem if self.config_path else "termapy",
        )
        register_port_vars(
            get_cfg=lambda: self.cfg,
            get_port=lambda: self.engine.port_obj if self.engine.is_connected else None,
        )
        register_cfg_vars(
            get_config_path=lambda: self.config_path,
            get_cfg=lambda: self.cfg,
            get_log_path=lambda: str(self.session_log_path() or ""),
        )

    def _on_app_prestart(self) -> None:
        """The frontend's own pre-start work, after the shared variables.

        Override for something independent of the config's plugins that
        everything after it relies on (the TUI opens its session log here).
        The base has none: the MCP log needs no opening and the CLI keeps
        none.
        """

    def _connect(self, port: str | None = None, *, report: bool = True) -> bool:
        """Connect to a serial port.

        Handles the shared logic: set port, call engine.connect(), build
        connection string, fire lifecycle, start reader.  Returns True on
        success.  Subclasses override ``_on_connected()`` and
        ``_on_connect_failed()`` for UI updates.

        A name that is not the open port's switches to it: the open port
        closes first, so the banner, the title bar and the on-connect
        commands follow the new one (registry ``connect-switches-ports``).
        Found 2026-11-21: ``/port.connect COM4`` beside an open port did
        nothing and said so only at verbose.  A switch ends a running
        capture first, as a load and a lost port do, since a capture file
        holds one port's bytes.  A name that does not open is put back to
        the one it replaced, so the leave question never asks about a port
        that never opened (review 2026-11-26, F22).

        Args:
            port: Port to set before opening; None keeps the cfg's.
            report: Show on the status line why nothing opened (a failure,
                or the port already open).  False when a command answers
                for itself (``ctx.serial.connect``), so it is shown once.
        """
        serial_cfg = self.repl._cfg_data["serial"]
        if self.engine.is_connected:
            if not port or self._names_open_port(port):
                if report:
                    self.status(_ALREADY_CONNECTED, "yellow")
                return False
            self._disconnect()
        previous = serial_cfg["port"]
        if port:
            serial_cfg["port"] = port
        if not self.engine.connect():
            if report:
                self.status(self._open_error(), "red")
            serial_cfg["port"] = previous
            self._on_connect_failed()
            return False
        self._finish_connect()
        return True

    def _names_open_port(self, port: str) -> bool:
        """Whether ``port`` names the open port: the config's spec or the device it resolved to."""
        from termapy.port_control import same_port

        spec = self.cfg["serial"]["port"] or ""
        actual = self.engine.open_device or ""
        return same_port(port, spec) or same_port(port, actual)

    # -- Terminal title -------------------------------------------------------
    # The title of the terminal this process runs in: the tab in VS Code,
    # Windows Terminal or iTerm.  Set by the host at start (``_init_flags``),
    # on connect, disconnect and load, in every frontend that has a terminal
    # (registry terminal-title-follows-the-session).

    terminal_title: str = ""

    def set_terminal_title(self, text: str) -> None:
        """Set the terminal's title to ``text``, or back to the session's own when empty."""
        if not text:
            self._refresh_terminal_title()
            return
        self.terminal_title = text
        self._write_terminal_title(text)

    def _refresh_terminal_title(self) -> None:
        """The session's title: a /term.title override while one stands, else the config's own."""
        override = self.repl.ctx.ns("flags").get("terminal_title")
        self.terminal_title = str(override) if override else self.default_terminal_title()
        self._write_terminal_title(self.terminal_title)

    def default_terminal_title(self) -> str:
        """The config's title (its name without one), then the port and settings while connected."""
        from termapy.config import connection_string

        title = cfg_value(self.cfg, "title") or (
            Path(self.config_path).stem if self.config_path else "termapy"
        )
        if not self.engine.is_connected:
            return str(title)
        return f"{title} {connection_string(self.cfg, 'short', self.engine.open_device)}"

    def _write_terminal_title(self, title: str) -> None:
        """Hand ``title`` to the terminal; the base has none (MCP) and writes nowhere."""

    def _open_error(self, port: str | None = None) -> str:
        """Why the last open failed, as the user reads it.

        Args:
            port: The name that was tried; None for the cfg's port.
        """
        return open_failure_text(port or self.cfg["serial"]["port"] or "?", self.engine.last_error)

    def _connect_for_command(self, port: str | None = None) -> None:
        """``ctx.serial.connect``: open the port or raise why it did not open.

        The command returns the reason as its failure, so the status line
        stays quiet (``report=False``).  An already-open port is not a
        failure; it is said on the command's result channel, so a redirect
        of it gets the line (registry ``noop-says-so``).

        Raises:
            SerialException: The port did not open; the message is the reason.
        """
        if self._connect(port, report=False):
            return
        if self.engine.is_connected:
            self.repl.ctx.io.result(_ALREADY_CONNECTED)
            return
        from serial import SerialException

        raise SerialException(self._open_error(port))

    def _finish_connect(self) -> None:
        """The half of a connect after the port is open: banner, lifecycle, reader, hook.

        Split from ``_connect`` for the auto-reconnect run, which opens the
        port itself (``SerialEngine.reconnect_loop``) and must not open it
        again (registry ``reconnect-opens-once``).
        """
        from termapy.config import connection_string, hardware_signals

        # If the config spec resolved to a different device (e.g. a USB
        # serial number lookup or a pipe fallback chain), tell the user
        # which candidate won so "why am I on COM4 when my config says
        # A1B2C3D4" never becomes a support question.
        spec = self.cfg["serial"]["port"]
        actual = self.engine.open_device or spec
        from termapy.port_control import same_port

        resolved = "" if same_port(spec, actual) else _format_resolved_line(spec, actual)

        conn = connection_string(self.cfg, actual_port=actual)
        hw = hardware_signals(self.engine.port_obj)
        full = f"Connected: {conn}  {hw}" if hw else f"Connected: {conn}"
        # In --exec mode the output is for piping; the connect banner
        # would corrupt captured stdout.  Run mode keeps it -- the
        # gold test asserts on it, and human script output benefits
        # from the confirmation.
        banner = not getattr(self, "exec_cmd", None)
        if quiet_start(self.cfg):
            # The screen says where; the session log keeps how: the
            # device the spec resolved to, the settings, the signal lines.
            if resolved:
                self._log("#", resolved)
            if banner:
                self._port_banner(f"Connected: {actual}", "green")
            self._log("#", f"  {conn}  {hw}".rstrip())
        else:
            if resolved:
                self._port_banner(resolved, "green")
            if banner:
                self._port_banner(full, "green")
        self.repl.fire_lifecycle("on_connect")
        self._start_reader()
        self._on_connected(full)
        self._refresh_terminal_title()
        self._leave_breadcrumb()

    def _on_connected(self, message: str) -> None:
        """Called after a successful connection.  Override for UI updates."""

    def _rerun_on_connect(self) -> None:
        """Run ``on_connect_cmd`` again after a ``/port.reset.*`` (``internal.run_on_connect``).

        A board that restarted has lost what it set up, such as its JSON
        framing.  Only ``on_connect_cmd`` runs: the profile is still loaded
        and a frontend's own key greets a person, so neither runs again.
        Each frontend runs it as it runs its connect commands; the base
        runs none.
        """

    @contextmanager
    def _reset_running(self, kind: str) -> Generator[None, None, None]:
        """While ``/port.reset.<kind>`` runs (``internal.reset_running``).

        The port drop a hard reset causes is part of the reset, so the
        frontends say so (``reset_drop_note``) instead of reporting a lost
        port, and start no auto-reconnect: the reset reopens the port
        itself.  That reopen runs none of the connect commands; the reset
        runs ``on_connect_cmd`` once the board is back.
        """
        self._resetting = kind
        try:
            yield
        finally:
            self._resetting = ""

    def _on_connect_failed(self) -> None:
        """Called after a failed connection.  Override for UI updates."""

    def _disconnect(self) -> None:
        """Disconnect from the serial port.

        Handles the shared logic: end a running capture (registry
        ``capture-ends-with-the-port``), fire lifecycle,
        engine.disconnect(), clear device-specific state.  Subclasses
        override ``_on_disconnected()`` for UI updates.
        """
        if not self.engine.is_connected:
            self.status(STATE_MESSAGES["serial_connected"], "yellow")
            return
        # Capture the resolved port name BEFORE disconnect so the
        # banner mirrors "Connected: COM4 ...".  After disconnect()
        # the port_obj is gone, so reading it here is the only
        # place this works.
        actual = self.engine.open_device or self.cfg["serial"]["port"]
        if self.capture.active:
            self._stop_capture()
        self.repl.fire_lifecycle("on_disconnect")
        self.engine.disconnect()
        self._clear_device_state()
        msg = f"{DISCONNECTED}: {actual}" if actual else f"{DISCONNECTED}."
        self._port_banner(msg, "red")
        self._refresh_terminal_title()
        self._on_disconnected()
        self._leave_breadcrumb()

    def _port_banner(self, text: str, color: str) -> None:
        """Show a connect or disconnect banner at the level of the command that caused it.

        The banner is the command's output, so ``.quiet`` / ``--quiet`` and
        ``.silent`` / ``--silent`` keep it off the screen as they keep a
        handler's own output off (``OUTPUT_MIN_RANK``); outside a command (a
        button, the auto-reconnect) the session's level decides.  The session
        log keeps a line it hides.  A call that answers in JSON (``--json``,
        MCP) gets the banner through the command's own output channel, so it
        is in the envelope's ``output_lines`` and nothing prints outside it.
        """
        ctx = self.repl.ctx
        if OUTPUT_LEVEL_RANK[ctx.output_level] < OUTPUT_MIN_RANK:
            self._log("#", text)
        elif ctx._wants_data:
            ctx.io.output(text, color)
        else:
            self.write(text, color)

    def _port_lost(self) -> None:
        """Tear down after the port vanished mid-session (an unplug, a driver reset).

        The reader has already reported the loss and closed its port; this is
        the host's half.  An active capture stops, which releases its serial
        claim: left running, a binary capture kept suppressing the display
        across an auto-reconnect.  Then the frontend shows itself
        disconnected (registry ``port-lost-tears-down``).

        Deliberately NOT ``_disconnect``: the ``on_disconnect`` lifecycle
        fires for user-initiated disconnects only (``LifecycleHook`` docs).
        Device state is kept as well -- in MCP it holds the async events
        that explain the loss, such as a panic line printed just before a
        USB reset.
        """
        if self.capture.active:
            self._stop_capture()
        self._on_disconnected()
        self._leave_breadcrumb()

    def _clear_device_state(self) -> None:
        """Wipe namespaces tied to the device that just disconnected.

        ``active_profile`` is per-device: it describes the box on the
        wire, not the termapy session.  Carrying it across a disconnect
        produces a real bug -- the next ``/port.connect <other>`` lands
        you on a new device with the previous device's profile silently
        driving the MCP executor and stale ``/help`` entries cluttering
        completion.

        Subclasses with frontend-specific device state (e.g. MCPHost's
        banner-watch attrs) should extend this rather than override it.
        The load report's profile row goes with the profile.  So do the
        lines buffered for ``/expect``: a reply from before a disconnect or
        a load must not answer an ``/expect`` typed after it (bring-up
        finding 4: an ``OK`` 16 minutes old survived a ``/cfg.load``).
        """
        self.ctx.ns("active_profile").clear()
        self.repl.load_report.put(load_report.PROFILE, [])
        self.repl.clear_recent_lines()

    def _on_disconnected(self) -> None:
        """Called after disconnection.  Override for UI updates."""

    # -- Context builders (subclass extends, not replaces) --------------------

    def _build_internal_handle(self) -> InternalHandle:
        """Build an InternalHandle with the callbacks shared by all frontends.

        Subclasses should call ``super()._build_internal_handle()`` then set
        any frontend-specific fields on the returned object before passing
        it to ``_build_plugin_context()``.
        """
        return InternalHandle(
            plugins=self.repl.commands,
            # Aliases the engine's list (never a copy): resolve_plugins
            # rebuilds it in place on every config switch, and /sym.import
            # must see the converters the CURRENT config loaded.
            converters=self.repl.converters,
            reload_devices=self.repl.reload_devices,
            reload_plugins=self.repl.reload_plugins,
            library_layers=self.repl.library_layers,
            load_report=lambda: self.repl.load_report.records,
            json_layout=self.repl.json_layout,
            port=lambda: self.engine.port_obj if self.engine.is_connected else None,
            in_script=lambda: self.repl.in_script,
            in_sequence=lambda: self.repl.in_sequence,
            # The dispatch gate's own "right now" answer (static env set
            # + dynamic serial_connected / block_until), forwarded so
            # /help's REQUIRED CAPABILITIES rows can render live status
            # without duplicating the single-point-of-truth logic.
            effective_capabilities=lambda: self.repl._effective_capabilities(),
            apply_cfg=self._apply_cfg,
            # Every caller answers with the result (a forwarder, a
            # redirect), so the failure is printed once, at its exit.
            dispatch=lambda line: self.repl.dispatch(line, report=False),
            read_state=self.repl.read_state,
            dispatch_to=self.repl.dispatch_to,
            capture=self.repl.capture,
            # set_proto_active intentionally not exposed -- the bare flag
            # setter is private; ``ctx.serial.io()`` is the public path.
            # TUI override installs a real modal launcher.  In non-TUI
            # environments the capability gate (tui_mode) fails /proto.debug
            # dispatch before this is called, so the no-op default is fine.
            open_proto_debug=lambda path, script: None,
            start_capture=lambda **kw: self._start_capture(**kw),
            # /cap.stop is the one caller, and it answers with the line.
            stop_capture=lambda: self._stop_capture(announce=False),
            load_config=lambda name: self._load_config(name),
            open_scratch_config=self.open_scratch_config,
            run_on_connect=self._rerun_on_connect,
            reset_running=self._reset_running,
            take_lines=self.repl.take_recent_lines,
            unload_config=self.unload_config,
            xfer_cancel=getattr(self, "_xfer_cancel", None),
            script_stop_event=self.repl.script_stop_event,
            set_terminal_title=self.set_terminal_title,
            save_session=self.save_session_changes,
            terminal_title=lambda: self.terminal_title,
            run_script=self._run_script,
            # Which file this frontend's session log is: one owner, the
            # host's session_log_path (registry session-log-one-owner).
            session_log_path=lambda: self.session_log_path(),
            session_log_paths=lambda: self.session_log_paths(),
            start_session_log=lambda: self._start_session_log(),
            stop_session_log=lambda: self._stop_session_log(),
            # How this frontend opens a file for editing (/edit decides which);
            # the handle's edit_file gates it on file_editor.
            _edit_file_impl=lambda path: self._edit_file(path),
            # What a deleted file changes for every frontend, then this one's refresh.
            folder_changed=self._data_folder_changed,
            add_post_dispatch_observer=self.repl.add_post_dispatch_observer,
            typed_lines=self._read_typed_lines,
            # ``update_find_bar`` is None on the base host; the TUI
            # subclass sets it to its own _update_find_bar method
            # after super().__init__() runs.  CLI/MCP hosts inherit
            # None, which the /find builtin treats as "no UI; no-op".
            update_find_bar=None,
        )

    def _build_plugin_context(self, internal_handle: InternalHandle) -> PluginContext:
        """Build a PluginContext with the callbacks shared by all frontends.

        Subclasses should call ``super()._build_plugin_context(api)`` then
        replace any frontend-specific fields on the appropriate handle
        (``ctx.io._write = self._status``, etc.) before calling
        ``repl.set_context()``.
        """
        from termapy.plugins.handles.fs import FilesystemHandle
        from termapy.plugins.handles.io import IOHandle
        from termapy.plugins.handles.serial import SerialHandle
        from termapy.plugins.handles.ui import UIHandle

        io = IOHandle(
            _write=self.status,
            _write_markup=self.write_markup,
            log=self._log,
        )

        serial = SerialHandle(
            is_connected=lambda: self.engine.is_connected,
            connect=self._connect_for_command,
            disconnect=lambda: self._disconnect(),
            apply_port_effects=lambda effects: self._apply_port_effects(effects),
            write=self._serial_write,
            read_raw=self._serial_read_raw,
            drain=self._drain_rx_queue,
            wait_for_data=self._serial_wait_for_data,
            wait_idle=lambda timeout_ms=100, max_wait_s=3.0: self._wait_for_idle(
                timeout_ms, max_wait_s
            ),
            byte_counts=self.engine.byte_counts,
            rx_queue=self.engine.rx_queue,
            # Underscore-prefixed: the context managers (``io()``,
            # ``rx_observer(cb)``, ``tx_observer(cb)``) are the public path,
            # so plugin code can't leak a claim or an observer on exception.
            _claim=lambda: setattr(self.engine, "serial_claimed", True),
            _release=lambda: setattr(self.engine, "serial_claimed", False),
            _add_rx_observer=self.engine.add_rx_observer,
            _remove_rx_observer=self.engine.remove_rx_observer,
            _add_tx_observer=self.engine.add_tx_observer,
            _remove_tx_observer=self.engine.remove_tx_observer,
        )

        # The data folders follow ctx.config_path (PluginContext wires it).
        fs = FilesystemHandle(
            # The desktop's opener, behind the handle's gui_apps gates: the
            # one place either raw launcher is wired (registry
            # raw-primitive-one-home).  vscode_file_types is read at each
            # open, so a change applies now.
            _open_file_impl=lambda path: open_with_system(
                str(path), cfg_value(self.cfg, "vscode_file_types")
            ),
            _reveal_file_impl=lambda path: reveal_in_file_manager(str(path)),
            _capture_file=lambda: self.capture.path if self.capture.active else None,
        )

        ui = UIHandle(
            _confirm_impl=lambda msg: self._confirm(msg),
            # The frontends wire the rest they provide (screenshot, screen text, exit, switch_ui).
        )

        ctx = PluginContext(
            cfg=self.cfg,
            config_path=self.config_path,
            internal=internal_handle,
            io=io,
            serial=serial,
            fs=fs,
            ui=ui,
            dispatch=lambda cmd, report=True: self._dispatch(cmd, report=report),
            # /expect's wait, in every host: until 2026-10-16 only the TUI and
            # MCP wired it, and the CLI's scripts reached the engine's wait
            # through the script runner's own /expect instead.
            wait_for_match=self.repl.wait_for_match,
            # is_oneshot: True when --run / --exec is in effect.  Plugins
            # use this to suppress chatter that would corrupt captured
            # stdout.  Defaults to False; CLITerminal overrides via a
            # property that consults run_script / exec_cmd.
            is_oneshot=lambda: getattr(self, "is_oneshot", False),
        )
        return ctx

    def _init_flags(
        self,
        echo_repl: bool = True,
        device_echo_allowed: bool = True,
        color: bool | None = None,
        output_level: str | None = None,
    ) -> None:
        """Initialize the ``flags`` namespace from the config, and the host's own rules over it.

        Runs at startup and again at every load (``_reset_session``), with
        the arguments it was first given: what the user asked for at launch
        (``--no-color``, ``--quiet``) and what a host requires (MCP's JSON
        stays uncolored) outlast any config, and everything else is the
        config's.  It ends by titling the terminal from them, so the title
        is one more thing a fresh start and a load agree on.

        There are two independent local echoes, gated by two flags:

          - ``flags["echo"]`` -- echo of *device* commands (what's sent to
            the wire: bare commands + /term.send).  Seeded from
            ``cfg["echo"]`` -- the "cfg seeds the flag" pattern that
            ``hex`` uses below -- so it persists per config.  Toggled
            by ``/term.echo`` (alias ``/echo``).
          - ``flags["echo_repl"]`` -- echo of *slash / REPL* commands
            (``/cfg``, ``/help``, ...).  A session-only flag with a
            per-host default (below); not cfg-backed.  Toggled by
            ``/term.echo_repl``.

        Kept separate on purpose: at a device prompt you usually want to
        see the commands you send (device echo) but not the REPL meta
        commands.  Device echo (#1, the device parroting your bytes) is a
        device-side concern, not modeled here.

        REPL echo is session-only (no cfg key) because its right default is
        per-host, which a single cfg key can't express: the TUI clears its
        input on Enter, so echoing keeps a scrollback record; the CLI's OS
        terminal already shows the typed line, so app-echo would duplicate
        it.  Hence TUI passes ``echo_repl=True``, CLI/MCP ``False``.

        Args:
            echo_repl: Per-host default for REPL/slash-command echo (True
                for the TUI, False for the CLI and MCP).
            device_echo_allowed: Whether this host may echo device commands
                at all.  True (TUI/CLI) seeds ``flags["echo"]`` from
                ``cfg["echo"]``; False (MCP, headless) forces it off
                regardless of cfg.
            color: Color whatever the config says; ``None`` takes ``cfg["color"]``.
            output_level: Level whatever the config says; ``None`` takes
                ``cfg["output_level"]``.
        """
        self._flag_seeds: dict[str, Any] = {
            "echo_repl": echo_repl,
            "device_echo_allowed": device_echo_allowed,
            "color": color,
            "output_level": output_level,
        }
        flags = self.ctx.ns("flags")
        flags.setdefault(
            "echo",
            cfg_value(self.cfg, "echo") if device_echo_allowed else False,
        )
        flags.setdefault("echo_repl", echo_repl)
        flags.setdefault(
            "output_level",
            cfg_value(self.cfg, "output_level") if output_level is None else output_level,
        )
        flags.setdefault("hex", cfg_value(self.cfg, "hex"))
        # Line numbers: the same pattern.  Only the TUI renders them, but
        # the flag is what /term.line_no sets and /term.info reports.
        flags.setdefault("line_no", cfg_value(self.cfg, "line_no"))
        # The TUI's live TX/RX counts (/term.traffic): session-only, no cfg
        # key, so every load starts with them hidden.
        flags.setdefault("traffic", False)
        # Render device ANSI color (SGR).  Session flag toggled by
        # /term.color; the single source of truth for device color across
        # the TUI (strip before render when off) and CLI (strip in on_lines).
        flags.setdefault("color", cfg_value(self.cfg, "color") if color is None else color)
        self._note_loaded()
        # The title reads the flags and the config just seeded, so a fresh start
        # and a load title the terminal alike (registry config-load-deterministic).
        self._refresh_terminal_title()

    def _note_loaded(self) -> None:
        """Hold the config and the session-flag seeds as they stand: where ``session_changes`` starts.

        Run at every load's flag seeding and after a save, so a change is
        what the session did since the file last agreed with it.
        """
        flags = self.ctx.ns("flags")
        # A ``_`` key is session state (warnings, migration steps), never saved.
        self._loaded_cfg = {
            key: copy.deepcopy(value)
            for key, value in self.repl.cfg.items()
            if not key.startswith("_")
        }
        self._seeded_flags = {key: flags[key] for key in SESSION_FLAG_KEYS if key in flags}

    def session_changes(self) -> list[SessionChange]:
        """The settings this session holds apart from its config file (``config.session_changes``).

        A scratch session's port is its config's name, so another port picked
        in it is this session's alone, never a change to keep (registry
        ``scratch-config-port-is-name``).
        """
        changes = session_changes(
            self._loaded_cfg, self.repl.cfg, self.ctx.ns("flags"), self._seeded_flags
        )
        if is_scratch_config(self.config_path):
            changes = [change for change in changes if change.path != "serial.port"]
        return changes

    def changes_to_keep(self) -> list[SessionChange]:
        """The changed settings a leave or a load asks about: none without ``edit_files``.

        Keeping them writes the config, which the session may not do when
        the operator withholds ``edit_files``, so there is nothing to ask
        (registry ``authored-writes-need-edit-files``).
        """
        return self.session_changes() if self.ctx.capabilities.edit_files else []

    def save_session_changes(self) -> list[SessionChange]:
        """Write the session's changed settings into its config file and start counting from there.

        Only the changed keys are written, over the file as written.  A
        session-flag key's config value is brought up to its flag first, so
        the session and the file agree on it.  The caller serializes it with
        the frontend's dispatches: it writes the config the commands read.

        Returns:
            What was written; empty when nothing differed.

        Raises:
            OSError: The file cannot be read or written.
            ValueError: It is not JSON.
        """
        changes = self.session_changes()
        if not changes:
            return changes
        save_settings(self.config_path, changes)
        for change in changes:
            if change.path in SESSION_FLAG_KEYS:
                self.repl.store_cfg(change.path, change.session)
        self._note_loaded()
        return changes

    @contextmanager
    def _config_owns_its_changes(self) -> Generator[None, None, None]:
        """While the config's own on-connect commands run, what they set is the config's.

        A setter an on-connect command runs (``/term.timestamps on``) is the
        config speaking, not the user, so each setting the run moved is
        folded into the baseline ``session_changes`` counts from: the
        buttons show no ``*`` and leaving does not ask (registry
        ``on-connect-is-the-config``).  Only what the run moved is folded,
        so a change the user made before or makes after still counts.
        """
        flags = self.ctx.ns("flags")
        before = {
            key: copy.deepcopy(value)
            for key, value in self.repl.cfg.items()
            if not key.startswith("_")
        }
        flags_before = {key: flags[key] for key in SESSION_FLAG_KEYS if key in flags}
        try:
            yield
        finally:
            moved = session_changes(before, self.repl.cfg, flags, flags_before)
            seeded = dict(self._seeded_flags)
            for change in moved:
                leaf = change.path.rpartition(".")[2]
                if leaf in SESSION_FLAG_KEYS:
                    seeded[leaf] = change.session
                    continue
                # A key path is a top-level key or one section deep (serial.baud_rate).
                section, _, key = change.path.rpartition(".")
                target = self._loaded_cfg.setdefault(section, {}) if section else self._loaded_cfg
                target[key] = copy.deepcopy(change.session)
            self._seeded_flags = seeded

    def _may_leave(self, verb: str) -> bool:
        """Whether to go on with ``verb`` (``Exit``, ``Load``, ``Switch``) when it would drop unsaved settings.

        Each frontend answers in its own way: the TUI asks in a dialog, the
        CLI at its prompt; the base, MCP, has no one to ask and goes on.
        """
        return True

    def _reset_session(self) -> None:
        """Back to what a fresh start on the loaded config has.

        A load's one reset, in every frontend (registry
        ``config-load-deterministic``): whatever the session did goes, then
        the flags are seeded from the config just loaded, so what came before
        cannot change how this config behaves.  A plugin's session state is
        in ``ctx.ns()``, so this covers it; ``on_config_load`` fires after this
        for what a cleared dict cannot do.
        """
        self._clear_device_state()
        self.repl.reset_session()
        self._init_flags(**self._flag_seeds)
        if self.repl.in_script:
            # A script calling /cfg.load: its lines stay without echo, and its end
            # restores the new config's value rather than the old one's.
            self.repl.hold_script_echo()

    # -- Serial I/O -----------------------------------------------------------

    def _serial_read_raw(self, timeout_ms: int = 1000, frame_gap_ms: int = 0) -> bytes:
        """Collect raw bytes using timeout-based framing (delegates to SerialPort)."""
        frame_gap = frame_gap_ms or round(cfg_seconds(self.cfg, "proto_frame_gap_ms") * 1000)
        if self.engine.serial_port:
            return self.engine.serial_port.read_raw(timeout_ms, frame_gap)
        return b""

    def _serial_wait_for_data(self, timeout_ms: int = 250) -> bool:
        """Block until RX arrives or *timeout_ms* elapses (delegates to SerialPort).

        The port is read once: it can be disowned between a check and the call.
        """
        port = self.engine.serial_port
        return port.wait_for_data(timeout_ms) if port is not None else False

    def _feed_rx_consumers(self, lines: list[str]) -> None:
        """Hand received lines to the consumers every frontend shares.

        The expect watcher and text capture.  Each frontend calls this for
        EVERY line it receives, beside its own display and session log
        (registry ``rx-every-line-delivered``).  MCP once skipped the capture
        half, so ``/cap.text`` over MCP recorded nothing, which is why the
        list lives here and not in three copies.

        Both get the line as the device sent it: the ``eol_markers`` display
        marker comes off first, so ``/expect.regex match=^OK$`` matches and a
        captured file holds no ``\\r\\n`` text, and the capture gets it with
        ANSI stripped.

        Args:
            lines: Received lines as the reader produced them.
        """
        received = [strip_eol_markers(line) for line in lines]
        self.repl.feed_lines(received)
        if self.capture.active and self.capture.mode == "text":
            plain = [strip_ansi(line) for line in received]
            if self.capture.feed_text(plain):
                # Write failed mid-capture -- stop so the abort is visible
                # instead of silently dropping the rest.
                self._stop_capture()

    def _hex_view(self) -> bool:
        """Whether ``/term.hex`` is on; every frontend hands this to ``read_loop``.

        Called on the reader thread once per chunk, so the reader, not the
        renderer, decides which view a chunk is shown in.
        """
        return bool(self.ctx.ns("flags").get("hex", False))

    def _drain_rx_queue(self) -> int:
        """Discard all pending bytes in the RX queue (delegates to SerialPort)."""
        if self.engine.serial_port:
            return self.engine.serial_port.drain()
        return 0

    def _wait_for_idle(self, timeout_ms: int = 100, max_wait_s: float = 3.0) -> None:
        """Wait until no serial data arrives for timeout_ms (delegates to SerialPort)."""
        if self.engine.serial_port:
            self.engine.serial_port.wait_for_idle(timeout_ms, max_wait_s)

    def _serial_write(self, data: bytes) -> None:
        """Write bytes to the port; the one TX path in every frontend.

        A failed write raises to the caller, which reports it
        (``/term.send`` answers ``Send error: ...``), so a send never fails
        silently; with no open port that is ``SerialException("Not
        connected.")``.  TX observers hear only bytes that went out
        (registry ``tx-only-what-went-out``).

        THREADING: the reader thread's ``finally`` disowns
        ``engine.serial_port`` when it exits, so a check-then-use on the
        shared field can pass the check and then write to ``None``.  Bind
        it to a local.

        Raises:
            OSError: The write failed; pyserial's ``SerialException`` is one.
        """
        port = self.engine.serial_port
        if port is None:
            from serial import SerialException

            raise SerialException(STATE_MESSAGES["serial_connected"])
        port.write(data)
        self.engine.notify_tx(data)

    # -- Dispatch -------------------------------------------------------------

    def _dispatch(self, cmd: str, *, report: bool = True) -> CmdResult:
        """Route a command through the full dispatch pipeline (``ctx.dispatch``)."""
        return self.repl.dispatch_full(
            cmd,
            log=self._log,
            echo_markup=self.write_markup,
            status=self.status,
            serial_write=self._serial_write,
            is_connected=lambda: self.engine.is_connected,
            eol_label=eol_label_markup,
            report=report,
        )

    def _dispatch_typed(self, line: str) -> CmdResult:
        """Run a line the user typed at the prompt, and keep it for ``/run.last``.

        The one feed of ``repl.typed_lines``: the TUI's Enter (a clicked
        link too, which runs as typed) and the CLI prompt come here; a
        script line, a paste and a replayed line never do.  The line is
        kept under the config active when it was typed, so a ``/cfg.load``
        lands in the list it was typed in.  A line that read the typed
        lines is not kept: ``/run.last``, or ``/repeat`` around it, would
        replay its own replay.
        """
        config = self.repl.config_path
        self._typed_lines_read = False
        result = self.ctx.dispatch(line)
        if not self._typed_lines_read:
            self.repl.typed_lines.add(config, TypedLine(line, result.success, result.error))
        return result

    def _read_typed_lines(self) -> list[TypedLine]:
        """The active config's typed lines (``ctx.internal.typed_lines``); marks the read."""
        self._typed_lines_read = True
        return self.repl.typed_lines.lines(self.repl.config_path)

    # -- Port effects ---------------------------------------------------------

    def _apply_cfg(self, key: str, new_val: object) -> None:
        """``ctx.internal.apply_cfg``: a session config change, the same in every frontend.

        An open port runs what the config now says: a port setting
        (``baud_rate``, ``flow_control``, ...) changes it in place, as
        ``/port.*`` does, and a new ``port`` reopens it.  Until 2026-12-12
        the TUI reopened it for every setting, which reran the on-connect
        commands, and the CLI and MCP left the port at the old one.  A
        frontend adds what it shows by overriding and calling this first.

        Raises:
            ValueError: The open port does not take the value.
            OSError: Its driver refused the value.  The config is unchanged
                either way.
        """
        from termapy.port_control import SERIAL_KEYS, set_on_port

        setting = (cfg_key_path(key) or key).removeprefix("serial.")
        port = self.engine.port_obj if self.engine.is_connected else None
        if port is None or setting not in SERIAL_KEYS:
            self.repl._apply_cfg(key, new_val)
        elif setting == "port":
            self._disconnect()
            self.repl._apply_cfg(key, new_val)
            self._connect()
        else:
            set_on_port(port, setting, new_val)
            self.repl._apply_cfg(key, new_val)
            self._leave_breadcrumb()

    def _apply_port_effects(self, effects: dict) -> None:
        """Apply port_control side effects (cfg_update).

        Subclasses may override to add UI updates (title, hw buttons).

        cfg_update keys arrive flat (e.g. ``"baud_rate"``) because the
        port_control producers don't need to know the cfg shape;
        ``ReplEngine.store_cfg`` routes each one.
        """
        from termapy.port_control import SERIAL_KEYS

        changed = effects.get("cfg_update", {})
        for key, val in changed.items():
            self.repl.store_cfg(key, val)
        if self.engine.is_connected and SERIAL_KEYS.intersection(changed):
            self._leave_breadcrumb()

    # -- Config switching -----------------------------------------------------

    def _load_config(self, name: str) -> CmdResult:
        """Resolve a config name and switch to it.

        Default implementation: resolve the user-supplied name (bare,
        relative, or absolute) via the same chain as the ``[config]``
        positional CLI arg, then call ``_switch_to_cfg_path``.  Works in
        any headless frontend (CLI, MCP) that has the standard engine /
        repl / capture trio.  Subclasses with dialog-based pickers
        (the TUI) override this to surface a frontend-appropriate
        message.
        """
        path = self._resolve_config_name(name)
        if path is None:
            from termapy.config import config_names
            from termapy.matching import closest, did_you_mean

            hint = did_you_mean(closest(name, config_names()))
            if hint:
                return CmdResult.fail(msg=f"No config matching {name!r}{hint}")
            return CmdResult.fail(
                msg=f"No config matching {name!r}. "
                f"Try {self.repl.prefix}cfg.list to list available."
            )
        result = self._switch_to_cfg_path(path)
        if not result.success:
            return result
        self.status(f"Loaded config: {Path(path).stem}", "green")
        return self._load_answer(path)

    def _load_answer(self, path: str) -> CmdResult:
        """``/cfg.load``'s answer: the config it loaded, and whether its port opened and why not.

        The load succeeded, so the command did; a port that would not open is
        in the answer's ``data`` (``connected``, ``connect_error``), never a
        bare success an agent reads as connected (bring-up 2026-11-29,
        finding 1; registry ``cfg-load-says-connected``).  Read after the
        switch, which every frontend finishes, its connect included, before
        it returns.
        """
        cfg = self.repl.cfg
        wants_port = bool(cfg_value(cfg, "auto_connect"))
        connected = self.engine.is_connected
        refused = wants_port and not connected
        return CmdResult.ok(
            value=path,
            data={
                "config": Path(path).stem,
                "path": path,
                "port": str(cfg_value(cfg, "serial.port") or ""),
                "auto_connect": wants_port,
                "connected": connected,
                "connect_error": (self.engine.last_error or "the port did not open")
                if refused
                else None,
            },
        )

    def _resolve_config_name(self, name: str) -> str | None:
        """The file ``/cfg.load`` takes ``name`` to mean, or None; a host may narrow it."""
        return resolve_config(name)

    def _open_serial(self, cfg: dict) -> Any:
        """The engine's ``open_fn``: ``open_serial``, with the active config's ``cap/`` for a ``spy://`` log."""
        return open_serial(cfg, cap_folder=cap_folder_of(self.config_path))

    def _switch_to_cfg_path(self, config_path: str, *, connect: bool = True) -> CmdResult:
        """Disconnect, replace the in-memory cfg, and reconnect.

        Shared machinery used by ``_load_config`` and ``--demo`` setup.
        Caller is responsible for resolving a user-facing name into a
        concrete path (and any cfg-creation side effects).

        Returns ``CmdResult.ok(value=path)`` on success.  OSError or JSON
        decode error becomes ``CmdResult.fail(msg=...)`` so the caller
        can surface the failure through its frontend without unwinding
        the exception.

        Args:
            config_path: The ``.cfg`` to load.
            connect: Open the port when the config's ``auto_connect`` says
                to.  False when the caller opens it next itself
                (``open_scratch_config``), so it is opened, and a failure
                said, once.
        """
        # The question first: a Save answered there writes the file, and
        # the load that follows reads what was saved.  Loaded first, the
        # session switched to the copy read before the save (registry
        # config-load-deterministic; review 2026-11-26, F1).
        if not self._may_leave("Load"):
            return CmdResult.fail(msg="Canceled.")
        try:
            cfg = load_config(config_path)
        except (OSError, ValueError) as e:
            return CmdResult.fail(msg=f"Cannot load config: {e}")
        return self._apply_config(cfg, config_path, connect=connect)

    def open_scratch_config(self, port: str, settings: str) -> CmdResult | None:
        """``/port.connect PORT`` with no config loaded: the port's scratch config, loaded, the port not yet open.

        A port named with no config is a scratch session, as ``termapy PORT``
        starts one (decision 2026-12-09): one config per port
        (``config.scratch_config``), made at first use, ``settings`` written
        into it so the port opens with them next time too.  The load leaves
        the port closed; ``/port.connect`` opens it next, its wait and its
        one failure line included.

        Args:
            port: The port as typed.
            settings: ``/port.connect``'s words after the port.

        Returns:
            The load's result, or None when ``port`` is no port a scratch
            session opens (``config.scratch_port``): the connect goes on with
            no config, and a mistyped name makes none.
        """
        from termapy.config import scratch_config, scratch_port

        listed = scratch_port(port)
        if listed is None:
            return None
        try:
            path, verb = scratch_config(listed, settings)
        except ValueError as e:
            return CmdResult.fail(msg=str(e))
        except (OSError, RuntimeError) as e:
            return CmdResult.fail(msg=f"Config error: {e}")
        result = self._switch_to_cfg_path(str(path), connect=False)
        if result.success:
            self.status(f"{verb} config {path}", "green")
        return result

    def unload_config(self, ask: str = "") -> bool:
        """Back to the start with no config loaded: default settings, nothing held in a config's folder.

        Where ``termapy`` starts when it finds no config, and where deleting
        the active config leaves the session; renaming it passes through
        here so its folder holds nothing open while it moves (on Windows an
        open file pins its folder).  The port closes, a capture stops, the
        session log and history are left, and ``on_config_load`` fires for
        the empty config as a load does.

        Args:
            ask: The leave question's verb (``Rename``), asked first when
                unsaved settings would go; ``""`` asks nothing.

        Returns:
            False when the user cancelled at the question, else True.
        """
        if ask and not self._may_leave(ask):
            return False
        self._unload()
        return True

    def _unload(self) -> None:
        """Apply the no-config start; the TUI overrides it to rebuild its screen."""
        from termapy.defaults import default_cfg

        self._apply_config(default_cfg(), "")

    def _apply_config(self, cfg: dict, config_path: str, *, connect: bool = True) -> CmdResult:
        """Make ``cfg`` the session's, from ``config_path`` (``""``: no config), ending where a fresh start would.

        ``connect`` False leaves the port closed whatever ``auto_connect``
        says, for a caller that opens it next (``_switch_to_cfg_path``).
        """
        if self.capture.active:
            self._stop_capture()
        if self.engine.is_connected:
            self.repl.fire_lifecycle("on_disconnect")
            self.engine.disconnect()
        self._announce_config_notices(cfg)
        self.repl.replace_cfg(cfg, config_path)
        self.config_path = config_path
        # One cfg object, three views: replace_cfg refreshed the engine's
        # dict in place, so rebind to THAT dict -- not the transient
        # ``cfg`` loaded from disk.  Binding ``cfg`` here forks identity:
        # session writes (``_apply_cfg``: /cfg, /term.request, port
        # changes) land in the engine's dict while ctx.cfg reads a stale
        # snapshot forever after.
        self.cfg = self.repl._cfg_data
        self._leave_breadcrumb()
        self._setup_context()
        self._reset_session()
        self.repl.fire_lifecycle("on_config_load")
        # auto_connect lives in the newly-loaded cfg -- if the user's
        # saved config wants the port opened on start, honor it here.
        # Use self._connect() (not engine.connect() inline) so the full
        # connect lifecycle fires: on_connect lifecycle hook, reader
        # thread start, AND ``_on_connected()``.  The latter is where
        # MCPHost runs auto-load-profile, auto-include, on_connect_cmd,
        # mcp_on_connect_cmd, and the banner watcher.  Inlining
        # ``engine.connect()`` here used to silently skip all of those.
        if connect and cfg_value(cfg, "auto_connect"):
            self._connect()
        return CmdResult.ok(value=config_path)

    def _announce_config_notices(self, cfg: dict) -> None:
        """Say what reading ``cfg`` found: a migration with its steps, and each config warning.

        ``config.load_config`` leaves them on the cfg; this pops them, so
        each is said once, in every frontend, at a load and at start-up.
        Until 2026-12-12 only the TUI said them, and only at a load.
        """
        migrated_from = cfg.pop("_migrated_from", None)
        steps = cfg.pop("_migration_steps", [])
        if migrated_from is not None:
            self.status(f"Config migrated: v{migrated_from} -> v{CURRENT_CONFIG_VERSION}", "yellow")
            for step in steps:
                self.status(f"  {step}", "yellow")
        for warning in cfg.pop("_config_warnings", []):
            self.status(f"Config warning: {warning}", "yellow")

    # -- Capture helpers ------------------------------------------------------

    def _start_capture(self, **kwargs: Any) -> bool:
        """Start a capture session; the TUI overrides it to show the progress."""
        if self.capture.active:
            self.status(state_message("capture_idle", self.prefix))
            return False
        started = self.capture.start(**kwargs)
        if not started:
            self.status("Cannot open capture file")
            return False
        mode = kwargs.get("mode", "?")
        path = kwargs.get("path", "?")
        self.status(f"Capture started: {path} ({mode})")
        return True

    def _stop_capture(self, announce: bool = True) -> CaptureResult | None:
        """Stop a capture session; the finished capture, or None when none was running.

        The completion message is reported by the CaptureEngine's
        ``on_complete`` callback (fired inside ``stop()``) unless
        ``announce`` is False, when the caller (``/cap.stop``) answers with
        it.  The TUI overrides it to take the progress down.

        Args:
            announce: Whether the host prints the completion line.
        """
        return self.capture.stop(announce=announce)

    def _capture_done(self) -> None:
        """The reader found the capture done: stop it, unless the one running now is another.

        Every frontend's ``on_capture_done``.  The TUI hears it through a
        queue, so a capture stopped and started again meanwhile is the next
        one and has not finished (registry ``capture-ends-on-time``).
        """
        if self.capture.finished:
            self._stop_capture()

    # -- Help ------------------------------------------------------------------

    def _hook_help_open(self, ctx: PluginContext | None, args: str) -> CmdResult:
        """Open a help topic in the browser, served by the help server (the one /help.open, TUI and CLI).

        The help server is a process of its own (``help_server.ensure``), so a
        help tab keeps working after termapy exits.  An unknown topic lists
        the pages that exist, read from the built help itself rather than a
        list kept beside it.
        """
        from importlib.resources import files as pkg_files

        html_dir = Path(str(pkg_files("termapy").joinpath("html")))
        topic = args.strip()
        if not topic:
            page = "index.html"
        else:
            topic = topic.replace(".md", "").replace(".html", "")
            page = f"{topic}.html"
        if not (html_dir / page).exists():
            topics = sorted(
                path.stem for path in html_dir.glob("*.html") if path.stem not in ("index", "404")
            )
            return CmdResult.fail(
                msg=f"Unknown help topic: {topic} (use one of: {', '.join(topics)})"
            )
        import webbrowser

        from termapy.help_server import HelpServerError, ensure

        try:
            url = f"{ensure(html_dir)}/{page}"
        except HelpServerError as e:
            return CmdResult.fail(msg=str(e))
        webbrowser.open(url)
        return CmdResult.ok(value=url)

    # -- Editing ----------------------------------------------------------------

    def _edit_file(self, path: Path) -> None:
        """``ctx.internal.edit_file``: open ``path`` in the system editor.

        The CLI's only editor, through ``ctx.fs.open_file`` (the one gated
        opener); ``file_editor`` (a desktop) gates the command.  The TUI
        overrides this with its own editors.
        """
        self.repl.ctx.fs.open_file(path)

    def _data_folder_changed(self, folder: str) -> None:
        """``ctx.internal.folder_changed``: what a changed folder means in every frontend, then this one's refresh.

        ``dev/`` is the bill of materials (ARCHITECTURE.md "Device files"):
        a file there is a loaded device, so ``/dev.delete`` ends with the
        devices rescanned, as ``/dev.use`` and ``/dev.import`` do after
        writing one.  The other folders hold nothing a session loaded.
        """
        if folder == DEV:
            self.repl.reload_devices()
        self._folder_changed(folder)

    def _folder_changed(self, folder: str) -> None:
        """The frontend's half of ``folder_changed``: the CLI and MCP show no file counts to refresh.

        The TUI overrides this to refresh its folder buttons' tooltips.
        """

    # -- Session log ------------------------------------------------------------

    def session_log_path(self) -> Path | None:
        """The file this frontend writes its session log to, or None when it keeps none.

        The one answer every ``/log.*`` command, ``$(CFG.LOG_FILE)`` and
        ``/cfg.info`` read (review 2026-10-15, D3).  The default is the
        CLI's: no session log.  The TUI and the MCP host override it.
        """
        return None

    def session_log_paths(self) -> list[Path]:
        """Every session log this config has, the frontend's own first: what ``/log.list`` lists.

        The TUI's and the MCP server's, whichever frontend asks, so either
        can see and open the other's transcript.  Paths, existing or not.
        """
        own = self.session_log_path()
        paths = [own] if own is not None else []
        if self.config_path:
            for path in (
                session_log_file(self.cfg, self.config_path),
                mcp_log_path(self.config_path),
            ):
                if path is not None and path not in paths:
                    paths.append(path)
        return paths

    def _log_line(self, prefix: str, text: str) -> None:
        """Write one line to the session log under ``prefix`` (see ``session_log`` for the markers)."""
        self.session_log.write(prefix, [text])

    def _log_lines(self, prefix: str, texts: list[str]) -> None:
        """Write a batch of lines under one timestamp, one write and one flush."""
        self.session_log.write(prefix, texts)

    def _open_log(self, marker: str = SESSION_START) -> None:
        """Open the session log from ``marker`` when a config is loaded and the log is neither open nor stopped."""
        if self.session_log.fh is not None or self._log_stopped or not self.config_path:
            return
        path = self.session_log_path()
        if path is not None:
            self.session_log.open(path, marker)

    def _end_session_log(self) -> None:
        """Write ``Session End`` into the open log, then close it.

        A session leaves a log two ways while it is still open: the
        frontend exits, or a switch moves it to another config's file
        (``_follow_session_log``).  So every ``Session Start`` has its
        ``Session End``, unless ``/log.stop`` closed the log first, and its
        last line says ``Log Stopped``, or the session did not end cleanly,
        which a start without an end then says.
        """
        self.session_log.end()

    def _follow_session_log(self, previous: Path | None) -> None:
        """Move the session log to the config just switched to.

        A config's log is that config's history, so the old file gets where
        the session went and its ``Session End``, and the new one its
        ``Session Start``.  Two configs naming one ``log_file`` share it, so a
        switch between them keeps the open file.
        """
        if self.session_log.fh is not None and self.session_log_path() != previous:
            where = Path(self.config_path).stem if self.config_path else "(none)"
            self._log_line(STATUS_MARKER, f"Switched to config: {where}")
            self._end_session_log()
        self._open_log()

    def _start_session_log(self) -> bool:
        """``/log.start``: open the log again, appending, from a ``Log Started`` line.

        False when it was not stopped.  A file that cannot be opened raises
        ``OSError`` with the log still stopped, for the command to report.
        """
        if not self._log_stopped:
            return False
        self._log_stopped = False
        try:
            self._open_log(LOG_STARTED)
        except OSError:
            self._log_stopped = True
            raise
        return True

    def _stop_session_log(self) -> bool:
        """``/log.stop`` and ``/log.delete``: mark the gap, close the log, keep it closed until ``/log.start``.

        False when it was already stopped.  A delete stops it first, so it
        stays stopped after one too.
        """
        if self._log_stopped:
            return False
        self._log_stopped = True
        self.session_log.end(LOG_STOPPED)
        return True
