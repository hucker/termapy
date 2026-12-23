"""MCP stdio server: MCPHost + run_command tool + resources.

Phase 3 deliverable.  When ``termapy --mcp [config]`` runs:

1. The ``mcp`` SDK is lazy-imported.  Default termapy installs don't
   pay the pydantic load cost.
2. An MCPHost is constructed (parallel to CLITerminal): config + REPL
   engine + plugin context + serial layer.
3. An ``MCPServer`` registers ONE tool (``run_command``) and TWO
   resource patterns (``termapy://commands.json``,
   ``termapy://capture/<filename>``).
4. The stdio loop runs.

**Architecture:**

- Stdout is reserved for MCP protocol frames.  Never ``print()`` to
  stdout.  The session log is ``<cfg_dir>/<cfg>.mcp.log`` (``session_log``).
- ``--mcp-verbose`` mirrors log events to stderr in real time for
  dev observability.  Stderr is safe; only stdout is wire-sacred.
- A per-call output buffer (contextvars.ContextVar) collects every
  ``ctx.io._write`` / ``ctx.io._write_markup`` invocation so ``run_command``
  can ship them back as ``output_lines`` in the response.
- An asyncio lock serializes all ``run_command`` invocations.  The
  REPL engine is single-threaded by design; SerialEngine has one
  reader thread.  Don't try to be clever.
"""

from __future__ import annotations

import asyncio
import contextvars
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC
from pathlib import Path
from typing import TYPE_CHECKING, Any

from termapy import diag_log, load_report
from termapy.capture import CaptureEngine, format_capture_result
from termapy.config import (
    cfg_dir,
    cfg_relative_path,
    config_files,
    config_names,
    mcp_log_path,
    on_connect_commands,
)
from termapy.defaults import cfg_seconds, cfg_value
from termapy.folder_ops import file_record
from termapy.folders import (
    CAP,
    FOLDER_PATTERNS,
    PROFILE_SUFFIX,
    inside,
    is_inside,
    list_entries,
    sidecar_path,
)
from termapy.markup import markup_to_plain
from termapy.mcp.catalog import (
    catalog_json,
    device_state_json,
)
from termapy.plugins import (
    CmdResult,
    PluginContext,
)
from termapy.plugins.capabilities import STATE_MESSAGES, attainable
from termapy.plugins.command import interpolate_help
from termapy.repl import ReplEngine
from termapy.scripting import format_duration, strip_ansi, whole_ms
from termapy.serial_engine import SerialEngine
from termapy.session_log import STATUS_MARKER, SessionLog
from termapy.terminal_host import TerminalHost, reset_drop_note

if TYPE_CHECKING:
    from termapy.cli_modes import McpArgs
    from termapy.port_allow import PortPolicy


_INSTALL_HINT = (
    "termapy: --mcp requires the 'mcp' optional dependency (mcp 2.x).\n"
    "Install with:  pip install termapy[mcp]\n"
    "             (or with uv:  uv pip install termapy[mcp])\n"
    "An environment pinned to mcp 1.x lands here too: 1.x has no\n"
    "mcp.server.MCPServer, so reinstall the extra to upgrade."
)

# Claude Code sets this to the project root in a server's environment, so a
# server need not depend on its working folder.
PROJECT_DIR_ENV = "CLAUDE_PROJECT_DIR"


# ── Per-call output buffer (contextvars; safe under asyncio) ────────────────


# A list-of-dicts collected during one run_command invocation.  Each
# entry: {"level": "text"|"markup", "text": str, "color": str}; a markup
# entry's text is flattened to what a terminal shows (see write_markup).
_buffer: contextvars.ContextVar[list[dict[str, Any]] | None] = contextvars.ContextVar(
    "termapy_mcp_buffer", default=None
)


# ── MCPHost ─────────────────────────────────────────────────────────────────


class MCPHost(TerminalHost):
    """Headless terminal host driven by MCP protocol over stdio.

    Parallel to CLITerminal: same engine + repl + ctx, different
    output sinks.  Output goes to a per-call buffer (the run_command
    response) and to the session log, ``<cfg>.mcp.log``.  Optionally tees
    log events to stderr when ``--mcp-verbose`` is set.
    """

    front_end = "mcp"
    # A request to leave is answered once ``run_mcp_stdio`` is serving,
    # not at the start.
    _watch_stop_at_start = False

    def shut_down(self) -> None:
        """The server's teardown, at every end: ``on_app_stop``, close the port, end the session log."""
        self.repl.fire_lifecycle("on_app_stop")
        if self.engine.is_connected:
            self._disconnect()
        self._end_session_log()

    def _leave_on_request(self, by: int) -> None:
        """Another termapy asked this server to stop: tear down as at any shutdown, then end.

        On the stop watch's thread.  A running script is stopped and the
        teardown queued behind the command in flight, on the one command
        worker, so it never runs beside a dispatch.  The process then ends
        with ``os._exit``: the SDK's stdio loop waits on a thread blocked
        reading stdin, which neither an interrupt nor closing the handle
        wakes on Windows (tried 2026-11-12), so a normal unwind would hang
        until the client wrote again.  What ``os._exit`` skips is done
        here or by the asker: the port and log are closed above, and
        ``stop_sessions`` deletes the breadcrumb of a session that is gone.
        """
        self._log_line("!", f"stop requested by termapy PID {by}; shutting down")
        self.repl.script_stop_event.set()
        _command_executor(self).submit(self.shut_down).result()
        diag_log.info("process exit: stopped by termapy PID %s", by)
        os._exit(0)

    # Lazily attached by ``_serialize_lock`` (created on first
    # ``run_command_async`` call so the lock binds to whichever event
    # loop is alive at that moment, not to import time).  Declared
    # here so type checkers can see the attribute.
    _run_lock: asyncio.Lock | None = None
    # Lazily attached by ``_command_executor``: ONE dispatch worker for the
    # life of the host.  See that function for why it is not per-call.
    _cmd_executor: ThreadPoolExecutor | None = None
    # What the launch decided and the agent should hear, set by run_mcp_stdio.
    start_note: str = ""

    def __init__(
        self,
        cfg: dict,
        config_path: str,
        *,
        verbose: bool = False,
    ) -> None:
        self.cfg = cfg
        self.config_path = config_path
        self.verbose = verbose
        self.prefix = cfg_value(cfg, "cmd_prefix")
        self._xfer_cancel = threading.Event()

        # The session log, <cfg>.mcp.log, follows the cfg.  With no cfg
        # loaded (a zero-config slot waiting for /cfg.load) it stays closed,
        # and the --mcp-verbose copy to stderr still works.
        self.session_log = SessionLog()
        if verbose:
            self.session_log.tee = self._tee_to_stderr
        # Set at pre-start: from then on a /cfg.load that moves the log
        # ends the old file and starts the new one.
        self._session_started = False

        # device_state tracking (served by termapy://device_state.json).
        # Updated by run_command_async after each dispatch.  expect_history
        # filled when an /expect call resolves.  async_events/errors stay
        # empty until Phase 5+ NDJSON pipeline.
        self._last_command: dict[str, Any] | None = None
        self._expect_history: list[dict[str, Any]] = []
        self._async_events: list[dict[str, Any]] = []
        self._async_errors: list[dict[str, Any]] = []
        # Banner-watch state, populated by _on_connect_banner_watch.
        self._banner_seen: bool = False
        self._banner_text: str = ""
        # Thread-safe gate: set while a run_command call is in flight.
        # The reader thread checks this in on_lines to suppress async-
        # event recording for bytes that are about to be consumed by
        # the synchronous request_response read inside the call.
        # Without this flag, profile-mapped responses get duplicated
        # (once as value.<group>, once as an async_event line).  The
        # _buffer contextvar isn't sufficient because the reader
        # thread runs in a different context that pre-dates the call.
        self._call_active: threading.Event = threading.Event()
        # The repl's received_count through which lines have been recorded as
        # between_calls events, so a profile command's pre-send drain skips
        # them (repl.drain_recent_lines(after=)): each line is reported once
        # (bring-up finding 4).  _report_lock makes the reader's "is a call
        # active? then record and mark" one step against a call's start, or
        # a line recorded just as a call began would be drained by it too.
        self._reported_through = 0
        self._report_lock = threading.Lock()

        # Engines (mirroring CLITerminal construction).
        self._capture = CaptureEngine(
            on_echo=lambda line: self.write(f"  {line}"),
            on_complete=lambda result: self.status(format_capture_result(result)[0]),
        )
        self._engine = SerialEngine(
            cfg=cfg,
            capture=self.capture,
            open_fn=self._open_serial,
            log=self._log,
        )
        # ReplEngine.write goes through self.write so the engine's own
        # error/status writes (e.g. dispatch's err_msg display) feed
        # the same buffer the handler-level writes feed.
        self.repl = ReplEngine(cfg, config_path, write=self.write)

        self._setup_context()

    # -- Session log ------------------------------------------------------------

    def _refresh_log_paths(self) -> None:
        """Move the session log to the config just loaded, once the session has started.

        Run by ``_setup_context``, which ``_switch_to_cfg_path`` calls BEFORE
        the auto-connect, so the on-connect lines land in the new config's
        log.  The old file gets where the session went and its ``Session
        End`` (``TerminalHost._follow_session_log``).
        """
        if self._session_started:
            self._follow_session_log(self.session_log.path)

    def _on_app_prestart(self) -> None:
        """Open the session log from its ``Session Start``."""
        self._session_started = True
        self._open_log()

    @staticmethod
    def _tee_to_stderr(line: str) -> None:
        """``--mcp-verbose``: every session-log line to stderr too.  Never stdout, the MCP wire."""
        print(line, file=sys.stderr, flush=True)

    def _resolve_config_name(self, name: str) -> str | None:
        """Any config in the project's folder, by bare name: an agent names a config, never a path.

        The working folder is the project's, so a path or a stray file in it
        (``plain.json``, ``elsewhere/x.cfg``) must not read as a config.  The
        name is looked up among the real configs, so ``LEFT`` means ``left``
        on every OS and the session holds the name as it is on disk.
        """
        wanted = name.removesuffix(".cfg").casefold()
        for path in config_files(cfg_dir()):
            if path.stem.casefold() == wanted:
                return str(path)
        return None

    def available_configs_text(self) -> str:
        """The configs an agent may load, as a sentence; ``""`` when it may load none."""
        names = config_names()
        if not names:
            return ""
        return f"Configs in this project: {', '.join(names)}. Load one with {self.prefix}cfg.load <name>."

    def session_log_path(self) -> Path | None:
        """The MCP server's session log, ``<cfg>.mcp.log``: /log.* over MCP reads the agent's own."""
        return mcp_log_path(self.config_path) if self.config_path else None

    def _active_cap_dir(self) -> Path | None:
        """Return the captures directory, or None when no cfg is loaded.

        Captures are per-config (``<cfg_dir>/cap``).  With no cfg,
        ``ctx.fs.folder(CAP)`` is the process CWD, which for a server
        launched from a source tree is the repo root -- listing or serving
        it as MCP capture resources would expose arbitrary files (``.env``,
        ``.pypirc``, keys) from the launch directory.  A bare slot
        therefore has NO captures surface until a cfg is loaded, exactly
        as its session log stays closed until then.  Gate on
        ``config_path`` (set reliably by ``_switch_to_cfg_path``), not on
        whether the folder exists -- CWD always does.
        """
        if not self.config_path:
            return None
        return self.ctx.fs.folder(CAP)

    def read_capture(self, filename: str) -> str:
        """Read a capture artifact for the ``termapy://capture/`` resource.

        Refuses outright when no cfg is loaded (see ``_active_cap_dir``),
        and refuses any name that resolves outside the captures
        directory.  The MCP SDK's URI-template match already rejects
        ``..`` and slashes before this runs, so the traversal check is
        defense in depth, not the only gate.

        Args:
            filename: Name of a file in the active captures directory.

        Returns:
            The file's text, or its bytes as hex for ``.bin``/``.dat``.

        Raises:
            FileNotFoundError: No cfg loaded, or no such capture.
            ValueError: ``filename`` resolves outside the captures dir.
        """
        active = self._active_cap_dir()
        if active is None:
            raise FileNotFoundError(
                f"No captures available: load a cfg first ({self.prefix}cfg.load <name>)."
            )
        target = inside(active, filename)
        if target is None:
            raise ValueError(f"Path traversal blocked: {filename!r}")
        if not target.exists():
            raise FileNotFoundError(f"Capture not found: {filename!r}")
        if target.suffix.lower() in (".bin", ".dat"):
            return target.read_bytes().hex().upper()
        return target.read_text(encoding="utf-8", errors="replace")

    # -- TerminalHost overrides -----------------------------------------------

    # Note: ``_setup_context`` runs ``_refresh_log_paths`` (see below).
    # ``_setup_context`` is invoked by ``_switch_to_cfg_path`` BEFORE the
    # auto-connect, so on-connect log entries (echo off, mcp_on_connect_cmd)
    # land in the new cfg's log rather than the old one's.

    def write(self, text: str, color: str = "") -> None:
        """Capture into the active per-call buffer; log; tee to stderr if verbose."""
        buf = _buffer.get()
        if buf is not None:
            buf.append({"level": "text", "text": text, "color": color or ""})
        # Always log so post-mortem review has the full picture.
        self._log_line(STATUS_MARKER, text)

    def write_markup(self, text: str) -> None:
        """Capture markup output as a separate entry kind, flattened to its text.

        Rich tags are terminal display syntax: the agent gets the text a
        terminal shows (``PORT = [ok]``), never ``[cyan]PORT[/]`` or the
        escapes that keep ``[ok]`` literal -- the same flattening as the
        ``--json`` envelope's ``output_lines``.
        """
        plain = markup_to_plain(text)
        buf = _buffer.get()
        if buf is not None:
            buf.append({"level": "markup", "text": plain, "color": ""})
        self._log_line(STATUS_MARKER, plain)

    def status(self, text: str, color: str = "") -> None:
        """Status message: same buffer sink as write, indented in the log."""
        buf = _buffer.get()
        if buf is not None:
            buf.append({"level": "text", "text": text, "color": color or "dim"})
        self._log_line(STATUS_MARKER, text)

    def _log(self, direction: str, text: str) -> None:
        """SerialEngine log callback.  ``direction`` is ``>`` (TX) or ``<`` (RX)."""
        self._log_line(direction, text)

    def _record_async_event(self, line: str, *, source: str) -> None:
        """Append an async serial event with a UTC timestamp and source tag.

        ``source`` distinguishes lines that arrived between MCP calls
        (``"between_calls"``) from lines that were sitting in the
        recent-lines buffer when a profile-mapped command was sent
        (``"pre_send_drain"``) and lines that arrived during a request
        without its id (``"not_the_reply"``, registry ``json-mode-ids``).
        The ring is capped to keep the device_state resource bounded.
        """
        from datetime import datetime

        self._async_events.append(
            {
                "line": line,
                "source": source,
                "at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
        )
        if len(self._async_events) > 50:
            self._async_events = self._async_events[-50:]

    def _rx_text(self, line: str) -> str:
        """Device line as it should appear in the MCP payload.

        MCP defaults color off (``flags["color"]``); strip device ANSI so
        escape codes don't leak into the JSON the agent receives (they
        also corrupt downstream parsing).  ``/term.color on`` (or the
        autostart) flips the flag to pass ANSI through -- for a faithful
        capture or a client that renders it.
        """
        if self.ctx.ns("flags").get("color", True):
            return line
        return strip_ansi(line)

    def _start_reader(self) -> None:
        """Start the background serial reader thread."""
        # The engine owns the thread now (so disconnect() can join it); this
        # host no longer tracks its own handle.
        self.engine.start_reader(
            on_lines=self._on_lines,
            on_clear=lambda: None,
            on_capture_done=self._capture_done,
            on_error=self._on_reader_error,
            on_disconnect=self._on_reader_disconnect,
            on_hex=self._on_hex,
            hex_view=self._hex_view,
        )

    def _on_reader_error(self, detail: str) -> None:
        """The reader's read error, logged; none while a reset runs, whose drop note says it."""
        if not self._resetting:
            self._log_line("!", f"Serial error: {detail}")

    def _on_reader_disconnect(self) -> None:
        """The reader lost the port: log it, then the shared port-lost teardown.

        A drop during ``/port.reset.*`` is the reset's, logged as its note.
        """
        if self._resetting:
            self._log_line(STATUS_MARKER, reset_drop_note(self._resetting))
        else:
            self._log_line("!", "Serial disconnected")
        self._port_lost()

    def _on_lines(self, lines: list[str]) -> None:
        """The reader's text-view callback: the agent sees the lines themselves."""
        self._on_rx(lines, None)

    def _on_hex(self, rows: list[str], lines: list[str]) -> None:
        """The reader's hex-view callback: the agent sees the hex rows instead."""
        self._on_rx(lines, rows)

    def _on_rx(self, lines: list[str], rows: list[str] | None) -> None:
        """Deliver one received batch, on the reader thread.

        The expect watcher and text capture get the lines first, as in
        every frontend (registry ``rx-every-line-delivered``), then the
        session log.  What the agent sees -- the lines, or the hex view's
        ``rows`` -- is recorded as async events between calls only: while
        a call is in flight its own read (``/expect``, a profile command's
        request/response) consumes the reply, and recording it too would
        report it twice.

        Never consults ``_buffer``: that contextvar belongs to the call's
        executor thread, and a reader thread that inherited a call's
        context (a free-threaded build starting it from ``/port.connect``)
        would otherwise feed every later line into that call's stale list.

        Args:
            lines: The decoded lines.
            rows: The hex view's rows, or ``None`` in the text view.
        """
        self._feed_rx_consumers(lines)
        texts = [self._rx_text(line) for line in lines]
        self._log_lines("<", texts)
        with self._report_lock:
            if self._call_active.is_set():
                return
            for text in texts if rows is None else rows:
                self._record_async_event(text, source="between_calls")
            self._reported_through = self.repl.received_count

    def _confirm(self, message: str) -> bool:
        """No interactive UI in MCP mode -- destructive commands fail-fast."""
        return False

    # -- Context setup ---------------------------------------------------------

    def _setup_context(self) -> None:
        """Build PluginContext with MCP-specific overrides.

        Also refreshes log paths -- ``_setup_context`` runs whenever
        the active cfg changes (construction, /cfg.load), and our log
        files live with the cfg.  Refreshing here means on-connect
        commands that fire AFTER context setup but BEFORE
        ``_switch_to_cfg_path`` returns get logged into the *new*
        cfg's log, not the old one's.
        """
        self._refresh_log_paths()
        internal_handle = self._build_internal_handle()
        self.ctx = self._build_plugin_context(internal_handle)
        # MCP-specific UI no-ops (no screen, no clear).
        self.ctx.io.clear_screen = lambda: None
        self.ctx.ui._exit_app_impl = lambda: None
        self.ctx.ui._get_screen_text_impl = lambda: ""
        # /expect blocks in ctx.wait_for_match (wired by TerminalHost).  Each
        # run_command runs in a worker thread (asyncio executor); the
        # asyncio lock serializes them, so the engine's single-active-
        # predicate model is honored.
        # Capabilities: the MCP row of the one table (registry
        # web-is-an-environment): block_until for /expect, its own session
        # log (<cfg>.mcp.log, config.mcp_log_path), no screen or dialog so
        # commands that need one fail fast, and host access beyond the
        # device only where the operator opted in per-class from the
        # server's shell (env_flags; the same shape as the /env and /os
        # gates).
        from termapy.plugins import environment_capabilities

        self.ctx.capabilities = environment_capabilities("MCP")
        self.ctx.environment = "MCP"  # ENVIRONMENTS column; /help marks it (current)
        # The MCP consumer is an agent: it reads ``CmdResult.data``
        # structure, not rendered prose.  Handlers that branch on this
        # skip building their big prose tables entirely -- the response
        # carries ``data`` and ``output_lines`` stays empty rather than
        # doubling the payload.
        self.ctx._wants_data = True
        self.repl.set_context(self.ctx)
        # MCP runs without echoing typed input (there's no human typing):
        # REPL echo off, and device echo forced off regardless of cfg.
        # Color defaults off so device ANSI is stripped from the JSON the
        # agent receives (/term.color on, or the autostart, re-enables it).
        # Default output_level "quiet" so Claude gets results, not
        # progress chatter.  Per-call override via run_command(output=...).
        self._init_flags(
            echo_repl=False,
            device_echo_allowed=False,
            color=False,
            output_level="quiet",
        )

    # Profile-load (file) + banner-watch + user on_connect_cmd fire
    # from _on_connected (the TerminalHost override below).  We
    # don't use the on_connect lifecycle hook for these because
    # TerminalHost._connect fires the lifecycle BEFORE
    # _start_reader() -- the reader thread isn't pumping yet, so
    # any user-configured /profile.load cmd=... can't read the
    # device's reply.  _on_connected runs AFTER _start_reader.
    def _on_connected(self, message: str) -> None:
        """Override: run post-reader-start hooks (profile load, banner watch).

        TerminalHost._connect fires the on_connect lifecycle BEFORE
        starting the reader thread, then calls _on_connected after.
        User on_connect_cmd entries (which may include
        ``/profile.load cmd=...`` for device-fetched profiles) need
        the reader pumping to read the device's reply, so they live
        here.  Banner watcher uses ctx.wait_for_match which also
        needs the reader's feed_lines calls.  A reset's reopen runs none
        of them: the profile is still loaded, the reset reads the banner
        itself and runs ``on_connect_cmd`` once the board is back.
        """
        super()._on_connected(message)
        if self._resetting:
            return
        self._on_connect_auto_load_profile(self.ctx)
        # What the config's own commands set is the config's (registry
        # on-connect-is-the-config).
        with self._config_owns_its_changes():
            self._on_connect_run_commands(self.ctx)
        self._on_connect_banner_watch(self.ctx)

    def _rerun_on_connect(self) -> None:
        """After a ``/port.reset.*``: ``on_connect_cmd`` again, without ``mcp_on_connect_cmd``."""
        with self._config_owns_its_changes():
            self._on_connect_run_commands(self.ctx, None)

    def _clear_device_state(self) -> None:
        """Extend base clear with MCP-specific per-device attributes.

        Banner state, the last-command record, the expect history, and
        the async event/error queues all describe the box that just
        disconnected.  Carrying them across a port switch would mix
        the previous device's traces into the next session's
        device_state.json -- a confusing reading for an LLM.
        """
        super()._clear_device_state()
        self._banner_seen = False
        self._banner_text = ""
        self._last_command = None
        self._expect_history.clear()
        self._async_events.clear()
        self._async_errors.clear()

    def _on_connect_auto_load_profile(self, ctx: PluginContext) -> None:
        """Load a v2 profile on connect: explicit cfg.profile_path, then convention.

        The convention is MCP's alone: the TUI and CLI load only a profile
        the config names, through their on-connect commands
        (``config.on_connect_commands(..., profile=True)``).  Lookup order:

        1. ``cfg.profile_path`` -- explicit, wins; a relative one is
           beside the config first, as ``/profile.load`` reads it.
        2. ``<cfg_dir>/<cfg_name>.profile.json`` -- convention,
           "one profile per device folder, named after the cfg".
        3. Nothing found -> no profile loaded.  ``_dispatch_via_profile``
           returns None for every call, falling through to the legacy
           literal-write path.  Lets a user spin up an MCP session
           against an unprofiled device for exploratory work.

        Errors are non-fatal: a malformed or unreadable profile logs
        a warning but doesn't block the connect.  A profile that loads is
        the load report's profile row (``/cfg.loaded``) until the
        disconnect clears it.
        """
        explicit = cfg_value(ctx.cfg, "profile_path")
        candidate: Path | None = None
        if explicit and isinstance(explicit, str):
            candidate = cfg_relative_path(self.config_path or "", explicit, PROFILE_SUFFIX)
        elif self.config_path:
            convention = sidecar_path(self.config_path, PROFILE_SUFFIX)
            if convention.exists():
                candidate = convention
        if candidate is None:
            return
        if not candidate.exists():
            self._log_line("!", f"auto-load profile: not found: {candidate}")
            # Only a profile the config names can be missing here (the
            # convention's is taken only when it exists), so its absence is
            # news to the agent: a status line reaches the answer of whatever
            # command connected (bring-up 2026-11-29, finding 3).
            self.status(
                f"Profile not found: {candidate} (the config's profile_path); no profile loaded.",
                "yellow",
            )
            return
        # The config's own profile goes by its name in the config's folder:
        # the command takes that, and refuses an absolute path as an escape.
        layer = ""
        file = str(candidate)
        if self.config_path:
            cfg_path = Path(self.config_path)
            layer = cfg_path.stem
            folder = cfg_path.parent.resolve()
            if is_inside(candidate, folder):
                file = candidate.resolve().relative_to(folder).as_posix()
        self._log_line("$", f"{self.prefix}profile.load {file}  (auto-load on connect)")
        try:
            result = self.repl.dispatch(f"profile.load {file}")
        except Exception as exc:  # boundary: an auto-load must not stop the connect
            diag_log.exception("auto-load profile failed: %s", file)
            self._log_line("!", f"auto-load profile failed: {exc}{diag_log.traceback_note()}")
            return
        if not result.success:
            diag_log.warning("auto-load profile failed: %s: %s", file, result.error)
            self._log_line("!", f"auto-load profile: {result.error}")
            return
        record = load_report.profile_record(
            ctx.ns("active_profile"), file=file, path=str(candidate.resolve()), layer=layer
        )
        diag_log.info("loaded %s", load_report.diag_line(record))
        self.repl.load_report.put(load_report.PROFILE, [record])

    def _on_connect_run_commands(
        self, ctx: PluginContext, mode_key: str | None = "mcp_on_connect_cmd"
    ) -> None:
        """Fire ``on_connect_cmd`` then ``mcp_on_connect_cmd`` after connect.

        Closes a latent bug: pre-v15 MCP never ran ``on_connect_cmd``
        at all (TUI/CLI did, but MCP's ``_on_connected`` override
        silently skipped the universal key).  Now MCP fires both the
        universal key (for cfgs that genuinely want a command run on
        every frontend) and ``mcp_on_connect_cmd`` (for MCP-only
        device setup like ``echo off``).

        The v14->v15 migration moves any pre-existing ``on_connect_cmd``
        value into the per-mode interactive keys, so an upgrade does
        NOT silently start firing TUI/CLI-authored commands in MCP.
        Net effect for upgraded cfgs: same as before (nothing fires
        in MCP) until the user opts in by setting ``mcp_on_connect_cmd``
        or moving content back to the universal key.

        Errors are non-fatal: a misbehaving device-setup command logs
        a warning but doesn't block the connect.
        """
        for label, cmd in on_connect_commands(ctx.cfg, mode_key):
            self._log_line("$", f"{cmd}  ({label})")
            try:
                result = self.repl.dispatch_full(
                    cmd,
                    log=self._log,
                    echo_markup=self.write_markup,
                    status=self.status,
                    serial_write=self._serial_write,
                    is_connected=lambda: self.engine.is_connected,
                )
            except Exception as exc:  # boundary: one bad on-connect command must not stop the rest
                diag_log.exception("%s %r raised", label, cmd)
                self._log_line("!", f"{label} ({cmd!r}) failed: {exc}{diag_log.traceback_note()}")
                continue
            if not result.success:
                self._log_line("!", f"{label} ({cmd!r}): {result.error}")

    def _on_connect_banner_watch(self, ctx: PluginContext) -> None:
        """Spawn a 2-second watcher for the active profile's startup banner.

        If the active profile declares ``device.startup_banner``, scan
        the first 4KB of post-connect input for that pattern.  Match
        records ``self._banner_seen`` / ``self._banner_text``; non-match
        logs a warning.  Never blocks the lifecycle.

        The watcher uses ``ctx.wait_for_match`` with a substring or
        regex predicate -- same machinery /expect uses, so it
        cooperates with the engine's recent-lines buffer and the
        reader thread's ``feed_lines`` calls.
        """
        active = ctx.ns("active_profile")
        device = active.get("device") if isinstance(active, dict) else None
        if not isinstance(device, dict):
            return
        pattern = device.get("startup_banner", "")
        if not pattern or not isinstance(pattern, str):
            return

        import re as _re

        def watch() -> None:
            try:
                compiled: _re.Pattern[str] = _re.compile(pattern)

                def predicate(line: str) -> bool:
                    return bool(compiled.search(line))

                match = ctx.wait_for_match(predicate, timeout=2.0)
            except Exception as exc:  # boundary: the watcher's thread must end quietly
                diag_log.exception("banner watcher raised")
                self._log_line("!", f"banner watcher error: {exc}{diag_log.traceback_note()}")
                return
            if match:
                self._banner_seen = True
                self._banner_text = match
                self._log_line(STATUS_MARKER, f"banner: {match}")
            else:
                self._log_line("!", f"banner not seen within 2s (pattern: {pattern!r})")

        threading.Thread(target=watch, daemon=True, name="mcp-banner-watch").start()

    async def run_command_async(
        self,
        command: str,
        output: str,
        timeout_s: float,
        *,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Run one REPL command on behalf of an MCP client.

        Serialized via an asyncio lock so dispatches run one at a
        time.  Output is collected via the per-call buffer
        contextvar; capture-folder mtimes are snapshotted before
        and after so newly-written files surface in the response
        as ``captured_artifacts``.
        """
        # Validate output level early; default to "normal" on bad input.
        valid_levels = {"silent", "quiet", "normal", "verbose"}
        level = output if output in valid_levels else "normal"

        async with _serialize_lock(self):
            # Per-call buffer in a contextvar so the sync write/log path
            # picks it up without parameter threading.
            token = _buffer.set([])
            # Cross-thread call-active flag: the reader thread checks this
            # to suppress async-event recording for bytes that are about to
            # be consumed by the synchronous request_response read.  Without
            # it, profile-mapped responses would duplicate: once as
            # ``value.<group>``, once as an entry in ``async_events``.
            with self._report_lock:
                self._call_active.set()
            # Artifact diffing only when a cfg is loaded; a bare slot's
            # cap dir is CWD and must not be snapshotted (see
            # _active_cap_dir).  None => no before/after, no artifacts.
            art_cap_dir = self._active_cap_dir()
            cap_before = _snapshot_cap_dir(art_cap_dir) if art_cap_dir else {}
            line = command.strip()
            # Output-level routing: set ctx._call_level directly for the
            # duration of this dispatch.  Earlier this path appended a
            # ``--<level>`` flag to ``line`` -- but for bare device commands
            # the engine's level pre-pass only fires in ``dispatch()`` (the
            # prefix path), so the flag leaked through ``_term_send_or_request``
            # to the serial wire.  Keep level metadata-only: set it on the
            # PluginContext slot, never touches command_text.

            try:
                # Run the (synchronous) dispatch in a thread so we can apply
                # an outer wall-clock timeout without blocking the asyncio
                # loop.  Termapy's REPL engine is single-threaded; this
                # offload is safe because the asyncio lock above serializes
                # MCP-driven dispatches.  Critical: run via copy_context()
                # so the per-call buffer (a contextvar set just above) is
                # visible inside the worker thread.
                loop = asyncio.get_running_loop()

                def _run_sync() -> CmdResult:
                    self._log_line("$", f"{command}  ({level})")
                    # The per-call output level, saved and restored as
                    # ReplEngine.dispatch does.
                    saved_call_level = self.ctx._call_level
                    if level != "normal":
                        self.ctx._call_level = level
                    try:
                        # A saved plugin loads first, so the gate below
                        # reads the declaration the call will run
                        # (registry plugin-reload-between-entries).
                        self.repl.reload_changed_plugins()
                        # Profile-aware path: bare device commands that
                        # match a loaded profile entry get sent + parsed
                        # per the response schema, returning a typed value.
                        # Returns None for slash commands, unmapped bare
                        # lines, or no active profile -- fall through to
                        # dispatch_full's literal-write behavior.
                        # termapy's own commands carry the same tiers as
                        # profile entries (Command.safety): a destructive
                        # one (/mem.write) is refused here, before any
                        # dispatch, unless the caller passed confirm=True.
                        gated = _gate_slash_command(self, line, confirm=confirm)
                        if gated is not None:
                            return gated
                        profiled = _dispatch_via_profile(self, line, confirm=confirm)
                        if profiled is not None:
                            return profiled
                        # Use dispatch_full so /term.raw bypass + directive layer
                        # + the /term.send fallthrough all behave normally.
                        return self.repl.dispatch_full(
                            line,
                            log=self._log,
                            echo_markup=self.write_markup,
                            status=self.status,
                            serial_write=self._serial_write,
                            is_connected=lambda: self.engine.is_connected,
                        )
                    finally:
                        self.ctx._call_level = saved_call_level

                ctx_snapshot = contextvars.copy_context()
                fut = loop.run_in_executor(_command_executor(self), ctx_snapshot.run, _run_sync)
                try:
                    result = await asyncio.wait_for(fut, timeout=timeout_s)
                # asyncio's and concurrent.futures' TimeoutError are this one class since 3.11.
                except TimeoutError:
                    # The worker keeps running -- a blocking dispatch cannot
                    # be cancelled.  timeout_s bounds the CALLER's wait, not
                    # the device operation; the shared worker keeps the next
                    # dispatch from overlapping this one.
                    result = CmdResult.fail(msg=f"timeout after {format_duration(timeout_s)}")
            finally:
                output_lines = _buffer.get() or []
                _buffer.reset(token)
                # Clear the cross-thread call-active flag.  Any bytes that
                # arrive AFTER this point go back into the async_events
                # pipeline -- they're genuinely unsolicited.
                self._call_active.clear()

            if art_cap_dir:
                cap_after = _snapshot_cap_dir(art_cap_dir)
                artifacts = _new_artifacts(cap_before, cap_after, art_cap_dir)
            else:
                artifacts = []

            # Track for device_state resource.  ISO 8601 timestamp matches
            # the spec's "<at>" field; UTC with explicit Z avoids TZ surprises.
            from datetime import datetime

            at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            self._last_command = {
                "cmd": command,
                "success": bool(result.success),
                "elapsed_s": float(result.elapsed_s or 0.0),
                "at": at,
            }
            # /expect calls go into expect_history with match status.
            cmd_name = (command.strip().lstrip(self.prefix).split() or [""])[0]
            if cmd_name in ("expect", "expect.regex"):
                self._expect_history.append(
                    {
                        "command": command,
                        "matched": bool(result.success),
                        "value": result.value or "",
                        "elapsed_s": float(result.elapsed_s or 0.0),
                        "at": at,
                    }
                )
                # Cap history at last 50 entries to keep the resource small.
                if len(self._expect_history) > 50:
                    self._expect_history = self._expect_history[-50:]

            # "No config loaded." is where an agent with no config first learns
            # it has one to choose, so the reply says what the choices are.
            error = result.error or ""
            if error == STATE_MESSAGES["config_loaded"]:
                error = f"{error} {self.available_configs_text()}".rstrip()

            # Deliver async events exactly once.  Lines that arrived between
            # MCP calls (or were drained by _dispatch_via_profile pre-send)
            # accumulated on self._async_events.  Snapshot + clear here so
            # the LLM sees them in this response and the next response
            # starts with an empty buffer.  device_state.json keeps the
            # cumulative view for callers who want the full history.
            pending_async = list(self._async_events)
            self._async_events.clear()

            # The terminal's one envelope (``CmdResult.envelope``), so an agent
            # codes against one shape here and at ``--json``, plus the two
            # keys only this host collects.  ``data`` is None for a command
            # with no structured form -- its information is in ``value`` and
            # ``output_lines``.
            return {
                **result.envelope(command, output_lines),
                "error": error,
                "captured_artifacts": artifacts,
                "async_events": pending_async,
            }


# ── MCP server wiring (lazy, only when --mcp runs) ──────────────────────────


def _start_instructions(host: MCPHost, policy: PortPolicy | None = None) -> str:
    """What an agent is told on connecting: the config it has, what launch decided, the ports it may open, the choices.

    Args:
        host: The server's host.
        policy: The port policy to describe; None is this process's
            (``env_flags.port_policy``), as every port function takes one.
    """
    from termapy.env_flags import port_policy

    name = Path(host.config_path).stem if host.config_path else ""
    state = f"Active config: {name}." if name else "No config is loaded."
    ports = (policy or port_policy()).startup_note()
    parts = (state, host.start_note, ports, host.available_configs_text())
    return " ".join(part for part in parts if part)


def _build_server(host: MCPHost) -> Any:
    """Return a configured MCP server with one tool + two resources.

    Lazy-imports the SDK so importing termapy.mcp.server stays cheap.

    ``MCPServer`` is the mcp 2.x server class.  It replaced ``FastMCP``,
    which 2.0 removed from the SDK (it lives in the separate ``fastmcp``
    package now).  The decorator surface below -- ``.tool()``,
    ``.resource(uri)``, ``.prompt(...)`` -- is unchanged across that
    break, as is the generated tool schema: parameter names, types,
    defaults and required-ness all come from the signature, and the
    description from the docstring, exactly as before.
    """
    from mcp.server import MCPServer

    server: Any = MCPServer("termapy", instructions=_start_instructions(host))

    # ── run_command tool ────────────────────────────────────────────────────
    @server.tool()
    async def run_command(
        command: str,
        output: str = "normal",
        timeout_s: float = 30.0,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Run a single termapy REPL command and return its result.

        To learn termapy: ``/help`` lists the commands and ``/help <cmd>``
        shows one; ``/help.page`` lists the full help pages and
        ``/help.page <page> {section}`` reads one as text (``--json``
        names its sections, so a long page can be read a part at a time).

        Args:
            command: The literal REPL command line, with prefix.  Examples:
                ``/help``, ``/port.connect COM3``, ``AT+VER`` (sends to
                serial via /term.send), ``/cap.text out.txt timeout=2s``.
            output: Output level for this call.  One of ``silent``,
                ``quiet``, ``normal`` (default), ``verbose``.  Translated
                into the universal ``--<level>`` flag the engine already
                supports.
            timeout_s: Outer wall-clock cap for the call (default 30s).
            confirm: Pass ``True`` only after the human has explicitly
                approved a destructive command.  Commands flagged
                ``safety: destructive`` in the active profile (e.g.
                resets, factory wipes, flash erases) refuse to run
                without it -- the server returns an error asking for
                confirmation.  termapy's own commands carry the same
                tier (``/mem.write`` is destructive) and are gated
                identically.  Safe and readonly commands ignore this
                parameter.

        Returns:
            JSON-able dict with ``cmd``, ``success``, ``error``, ``value``
            (one scalar in its own type: a count is a number, a switch a
            boolean), ``data`` (the structured answer, or null),
            ``elapsed_s``, ``output_lines``, ``captured_artifacts`` and
            ``async_events``.
        """
        return await host.run_command_async(command, output, timeout_s, confirm=confirm)

    # ── catalog resource ────────────────────────────────────────────────────
    @server.resource("termapy://commands.json")
    def commands_resource() -> str:
        """Termapy's command catalog as JSON.  Same content as /mcp.catalog."""
        return catalog_json(host.ctx)

    # ── device_state resource ──────────────────────────────────────────────-
    @server.resource("termapy://device_state.json")
    def device_state_resource() -> str:
        """Live snapshot of port/profile/last_command/captures.

        The LLM-as-debugger "where am I" view.  Refreshed on every
        read.  Tracks state that lives on MCPHost (last_command,
        expect_history, async_events/errors) plus things derived
        from ctx (port, profile, captures).
        """
        return device_state_json(
            host.ctx,
            last_command=host._last_command,
            expect_history=host._expect_history,
            async_events=host._async_events,
            async_errors=host._async_errors,
            banner_seen=host._banner_seen,
            banner_text=host._banner_text,
            captures_dir=host._active_cap_dir(),
        )

    # ── capture resources ──────────────────────────────────────────────────-
    @server.resource("termapy://capture/{filename}")
    def capture_resource(filename: str) -> str:
        """Read a capture artifact.  Guarded in ``MCPHost.read_capture``."""
        return host.read_capture(filename)

    # Prompts: user-invocable conversation recipes (e.g. draft_profile).
    # Lives in mcp/prompts.py to keep this file focused on host wiring.
    from termapy.mcp.prompts import register_prompts

    register_prompts(server, host)

    return server


# ── Lock + capture-diff helpers ─────────────────────────────────────────────


# Bolt the async helper onto MCPHost via monkey-patch so the class body
# stays focused on lifecycle / sinks.  The async lock + dispatch + buffer
# pattern is MCP-specific glue; keeping it adjacent to the server wiring
# above makes the data flow easier to follow.


def _command_executor(host: MCPHost) -> ThreadPoolExecutor:
    """Lazily attach (and reuse) the host's single dispatch worker.

    Deliberately NOT a per-call ``with ThreadPoolExecutor(...)``, which is
    what this was:

    1. ``__exit__`` calls ``shutdown(wait=True)``, which **joins the worker
       on the event-loop thread** -- after ``asyncio.wait_for`` has already
       given up on it.  The worker is running a blocking dispatch that
       nothing can cancel, so the join lasts as long as the command does:
       ``timeout_s`` returned the right shape arbitrarily late, and every
       other MCP call plus the async_events pipeline starved behind it.
       (``tests/test_mcp_server.py`` carried ``@pytest.mark.slow  # ~5s``
       on a ``timeout_s=0.3`` call -- the symptom, annotated as expected.)
    2. Abandoning a per-call executor instead would leave the timed-out
       dispatch running while the NEXT call started its own worker --
       concurrent dispatch against a single-threaded ReplEngine.  One
       shared worker queues them instead, which is the same serialization
       the join provided, without blocking the loop to get it.

    The worker is not shut down explicitly: it lives as long as the host,
    and a dispatch still in flight at exit is joined by the interpreter's
    own atexit hook -- the same wait the old ``__exit__`` did, but at
    process end rather than in the middle of a live session.
    """
    ex = getattr(host, "_cmd_executor", None)
    if ex is None:
        ex = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mcp-cmd")
        host._cmd_executor = ex
    return ex


def _serialize_lock(host: MCPHost) -> asyncio.Lock:
    """Lazily attach (and reuse) the per-host asyncio lock."""
    lock = getattr(host, "_run_lock", None)
    if lock is None:
        lock = asyncio.Lock()
        host._run_lock = lock
    return lock


def _snapshot_cap_dir(cap_dir: Path) -> dict[str, float]:
    """``{filename: mtime}`` for the files ``/cap.list`` lists in cap_dir; empty when missing.

    The listing is ``folders.list_entries``, so the capture counter
    ``.cap_seq`` that a ``$(n000)`` name bumps is never reported as an
    artifact, as the catalog's captures never list it.
    """
    return {path.name: path.stat().st_mtime for path in list_entries(cap_dir, FOLDER_PATTERNS[CAP])}


def _new_artifacts(
    before: dict[str, float], after: dict[str, float], cap_dir: Path
) -> list[dict[str, Any]]:
    """Identify capture files added or modified during a dispatch.

    Each record is a ``folder_ops.file_record`` (name / bytes / mtime /
    age_s -- the same shape ``/cap.list`` and ``device_state.captures``
    return) plus the resource ``uri``.
    """
    out: list[dict[str, Any]] = []
    for name, mtime in sorted(after.items()):
        if before.get(name) == mtime:
            continue
        out.append({"uri": f"termapy://capture/{name}", **file_record(cap_dir / name)})
    return out


# ── Profile-aware request/response dispatch ────────────────────────────────


def _confirmation_required(
    name: str,
    safety: str,
    help_text: str,
    *,
    confirm: bool,
) -> CmdResult | None:
    """The structured refusal for a destructive call made without confirm.

    One rule for device commands (a profile entry's ``safety``) and for
    termapy's own (``Command.safety``): ``destructive`` needs
    ``confirm=True``, and so does any tier this build does not recognize
    -- a future stronger-than-destructive tier must gate here, not run
    silently (the fail-safe degrade).

    Args:
        name: The command as the caller would type it.
        safety: Its declared tier.
        help_text: One-line help, echoed in the marker for the client.
        confirm: The caller's ``confirm=`` argument.

    Returns:
        The failure to hand back, or None when the call may proceed.
    """
    from termapy.profile import SAFETY_TIERS

    unrecognized_tier = safety not in SAFETY_TIERS
    if confirm or not (safety == "destructive" or unrecognized_tier):
        return None
    if unrecognized_tier:
        msg = (
            f"Confirmation required: {name!r} declares unrecognized "
            f"safety tier {safety!r} (treated as destructive). "
            "Re-call with confirm=true after the user has approved."
        )
    else:
        msg = (
            f"Confirmation required: {name!r} is destructive. "
            "Re-call with confirm=true after the user has approved."
        )
    return CmdResult.fail(
        msg=msg,
        data={
            "needs_confirmation": True,
            "command": name,
            "safety": safety,
            "help": help_text,
        },
    )


def _gate_slash_command(host: MCPHost, line: str, *, confirm: bool) -> CmdResult | None:
    """Apply ``Command.safety`` to a slash command before it is dispatched.

    Resolves the command the way dispatch will (``ReplEngine.plugin_for``),
    so a ``.silent`` suffix or a subcommand cannot slip past the tier its
    declaration carries.  Bare device lines are the profile gate's job.
    A command this host can never run (``/log.delete`` needs an
    interactive session) is left to dispatch's capability refusal, as the
    catalog leaves it out: asking for confirm would only invite a retry
    that fails for another reason.
    """
    if not line.startswith(host.prefix):
        return None
    plugin = host.repl.plugin_for(line[len(host.prefix) :])
    if plugin is None or plugin.needs.missing_from(attainable(host.ctx.capabilities)):
        return None
    return _confirmation_required(
        host.prefix + plugin.name,
        plugin.safety,
        interpolate_help(plugin.help or "", host.prefix),
        confirm=confirm,
    )


def _dispatch_via_profile(
    host: MCPHost,
    command_text: str,
    *,
    confirm: bool = False,
) -> CmdResult | None:
    """Send a profile-mapped command and shape the response.

    Returns ``None`` when the command isn't a profile entry -- callers
    fall through to ``dispatch_full`` (today's literal-write path).
    Returns a ``CmdResult`` (success or failure) when the profile
    governs the call.

    Lifecycle:
      1. Drain stale recent-lines into async_events (source pre_send_drain)
         so the next wait cycle starts clean.
      2. Send command_text + cfg["eol"].
      3. Per response.format: collect lines (lines/multi-line) or wait
         for a single line (literal/regex/json) or skip wait (none).
      4. Run error_detection.pattern over the collected text first;
         a hit short-circuits to fail.
      5. Run response_parsers.parse_response and return value.

    The function is sync; it's called from inside the worker thread
    that already runs dispatch_full.
    """
    # Slash commands always go through the dispatcher -- profile only
    # rewrites bare device commands.
    if command_text.startswith(host.prefix):
        return None
    if not host.engine.is_connected:
        return None
    profile = host.ctx.ns("active_profile")
    if not profile or not isinstance(profile, dict):
        return None
    commands = profile.get("commands") or {}
    if not isinstance(commands, dict):
        return None
    from termapy.profile import match_profile_command

    match = match_profile_command(command_text, commands)
    if match is None:
        return None

    from termapy.request_response import request_response
    from termapy.response_parsers import parse_response

    name, spec, bound = match

    # Disabled-by-author gate.  ``enabled: false`` means "the engineer
    # has not audited this entry; do NOT run it."  We REFUSE rather
    # than fall through to /term.send because the user's intent is
    # that every command be confirmed before exposure -- a fall-
    # through would let a clever LLM bypass the audit by typing a
    # command name it shouldn't even know exists.  The catalog
    # filter hides disabled entries from the LLM's view; this gate
    # is defense in depth for cases where the LLM gets the name
    # anyway (from help text, prior chat context, etc.).
    # Default true preserves existing curated profiles unchanged.
    if not spec.get("enabled", True):
        result = CmdResult.fail(
            msg=(
                f"Command {name!r} is disabled in the active profile. "
                "Edit the profile and set enabled=true after auditing."
            ),
            data={
                "disabled": True,
                "command": name,
                "help": spec.get("help", ""),
            },
        )
        return result

    # Best-effort confirmation courtesy -- NOT a security boundary.  A
    # profile-declared destructive command returns a structured failure so
    # a cooperating client can confirm with the human, then retry with
    # confirm=True.  This is honor-system on purpose: the LLM sets
    # confirm= itself, and raw /term.send / unclassified commands bypass
    # it entirely.  termapy is a bridge -- it surfaces the safety metadata
    # a profile declares; real device safety belongs to the device.  The
    # marker fields let well-behaved clients render a prompt.  (Future,
    # when a real hazardous device justifies it: a proper MCP elicitation
    # handshake + a richer safety/hazard vocabulary in the profile schema
    # -- both device-agnostic mechanisms, not device policy in the bridge.)
    safety = spec.get("safety", "safe")
    gate = _confirmation_required(name, safety, spec.get("help", ""), confirm=confirm)
    if gate is not None:
        return gate

    # Typed-arg validation via the profile-local type registry.  Runs
    # after the disabled and destructive gates so those refusals win
    # over a "bad argument" message for a command the caller has no
    # business invoking.  Bound args that fail validation short-circuit
    # to a structured failure before any bytes hit the wire.
    typed_args = spec.get("typed_args") or []
    if typed_args and bound:
        from termapy.profile import TypeRegistry as _TypeRegistry

        reg = _TypeRegistry.from_profile(profile)
        for typed_arg in typed_args:
            if not isinstance(typed_arg, dict):
                continue
            arg_name = typed_arg.get("name")
            arg_type = typed_arg.get("type")
            if not arg_name or not arg_type or arg_name not in bound:
                continue
            outcome = reg.validate(arg_type, bound[arg_name])
            if not outcome.ok:
                return CmdResult.fail(
                    msg=(f"Arg {arg_name!r} invalid for {name!r}: {outcome.error}"),
                    data={
                        "arg": arg_name,
                        "type": arg_type,
                        "value": bound[arg_name],
                        "command": name,
                    },
                )
            # Stash the normalized form for future send-template
            # re-rendering.  Today the wire still uses the raw match
            # text inside command_text; this just preserves the
            # coerced value for downstream tooling.
            bound[arg_name] = outcome.value

    # Wire-level settings come from cfg, not the profile.  The cfg is
    # the user's session ("how I'm wired up"); the profile is the
    # device contract ("what commands you accept").  ctx.serial.send
    # reads the line ending, encoding and transmit delays itself.
    default_response_timeout_s = cfg_seconds(host.cfg, "default_response_timeout_ms")
    raw_response = spec.get("response") or {}
    response = raw_response if isinstance(raw_response, dict) else {}
    fmt = response.get("format", "none")
    if fmt == "none":
        # Verify-silence window: format=none doesn't mean "don't wait", it
        # means "the contract says no reply -- wait briefly so unexpected
        # output fails the contract instead of leaking into the next call's
        # async_events.  100 ms is short enough that screen-clear / kick
        # commands feel responsive, long enough to catch a stray echo or
        # a regressed firmware.  Authors who genuinely want true fire-and-
        # forget (no wait at all) opt out with response.timeout_ms: 0.
        timeout_s = whole_ms(response.get("timeout_ms", 100)) / 1000.0
    else:
        timeout_s = (
            whole_ms(response["timeout_ms"]) / 1000.0
            if "timeout_ms" in response
            else default_response_timeout_s
        )

    # Drain -> send -> wait pipeline lives in request_response.py so the
    # generic json_mode fallthrough (repl.py) shares identical timing
    # semantics.  fmt branch maps to:
    #   none   -> idle_gap=0.05; wait disabled only when timeout_ms=0
    #             (fail on any unexpected reply within the wait window)
    #   lines  -> idle_gap=0.1, terminator from response.terminator
    #   else   -> idle_gap=0.05 (one-line responses settle fast)
    if fmt == "none":
        wait = timeout_s > 0
        terminator = ""
        idle_gap_s = 0.05
    elif fmt == "lines":
        wait = True
        terminator = response.get("terminator", "")
        idle_gap_s = 0.1
    else:
        wait = True
        terminator = ""
        idle_gap_s = 0.05

    # A device that takes JSON lines gets an id on every request, and only
    # the line carrying it is the answer (registry json-mode-ids).  A
    # "none" reply is checked for silence, so it carries no id to wait for.
    from termapy.request_response import id_field, json_request, pick_reply

    field = id_field(host.cfg) if fmt != "none" else ""
    request_id = host.repl.next_request_id() if field else 0
    rr = request_response(
        send=host.ctx.serial.send,
        # Lines already reported between calls are emptied, not reported again.
        drain_recent_lines=lambda: host.repl.drain_recent_lines(after=host._reported_through),
        wait_for_lines=host.repl.wait_for_lines,
        command=json_request(command_text, request_id, field) if field else command_text,
        timeout_s=timeout_s,
        terminator=terminator,
        idle_gap_s=idle_gap_s,
        on_drained_line=lambda line: host._record_async_event(line, source="pre_send_drain"),
        wait=wait,
        reply_id=request_id if field else None,
        field=field,
    )
    if rr["error"]:
        result = CmdResult.fail(msg=rr["error"])
        result.elapsed_s = rr["elapsed_s"]
        return result
    text: str = rr["text"]
    collected: list[str] = rr["lines"]
    elapsed = rr["elapsed_s"]
    if field:
        reply, others = pick_reply(collected, request_id, field)
        # Not the answer: a late reply, an event, a print from the device's code.
        for line in others:
            host._record_async_event(line, source="not_the_reply")
        if not reply:
            result = CmdResult.fail(msg=f"No reply with id {request_id}")
            result.elapsed_s = elapsed
            return result
        text, collected = reply, [reply]

    # Error detection wins over response parsing.
    err_block = profile.get("error_detection") or {}
    err_pat: str = err_block.get("pattern", "") if isinstance(err_block, dict) else ""
    if err_pat and text:
        import re as _re

        try:
            err_re = _re.compile(err_pat, _re.MULTILINE)
        except _re.error:
            err_re = None
        if err_re is not None:
            for line in collected:
                m = err_re.search(line)
                if m:
                    msg = m.groupdict().get("message") or line
                    result = CmdResult.fail(msg=str(msg))
                    result.elapsed_s = elapsed
                    return result

    if fmt == "none":
        # Verify silence: the contract says "no reply"; if we got one,
        # surface it as a contract violation so a stale profile or
        # firmware regression gets caught instead of silently dropped.
        # Whitespace-only lines don't count (some devices emit a bare
        # newline as an idle artifact).
        meaningful = [ln for ln in collected if ln.strip()]
        if meaningful:
            preview = meaningful[0]
            extra = f" (+{len(meaningful) - 1} more line(s))" if len(meaningful) > 1 else ""
            result = CmdResult.fail(
                msg=(f"Expected no response from {name!r}, got: {preview!r}{extra}"),
                value=len(meaningful),
                data={"unexpected_output": meaningful},
            )
            result.elapsed_s = elapsed
            return result
        result = CmdResult.ok(value="", data={"sent": True})
        result.elapsed_s = elapsed
        return result

    if not text:
        result = CmdResult.fail(msg=f"No response within {format_duration(timeout_s)}")
        result.elapsed_s = elapsed
        return result

    parsed = parse_response(
        text,
        fmt,
        pattern=response.get("pattern", ""),
        types=response.get("types"),
        line_pattern=response.get("line_pattern", ""),
        line_types=response.get("line_types"),
        terminator=response.get("terminator", ""),
    )
    if parsed is None:
        # Parser refused the text (regex didn't match, JSON didn't parse).
        # The raw text rides in ``value`` so the LLM still sees what came
        # back; there is no structure to put in ``data``.
        result = CmdResult.fail(
            msg=f"Response did not match {fmt} format",
            value=text,
        )
        result.elapsed_s = elapsed
        return result
    # ``value`` is the scalar view, ``data`` the structured one.  A string
    # parse (fmt "text") IS the scalar -- putting prose in ``data`` is the
    # anti-goal.  Shaped parses (dict/list/number per the profile's
    # response schema) go to ``data`` with the raw wire text as the scalar.
    if isinstance(parsed, str):
        result = CmdResult.ok(value=parsed)
    else:
        result = CmdResult.ok(value=text, data=parsed)
    result.elapsed_s = elapsed
    return result


# ── Entry point ────────────────────────────────────────────────────────────


def _enter_project_folder() -> Path:
    """Stand in the project's folder, so nothing depends on where the client started us.

    Claude Code names the project in ``CLAUDE_PROJECT_DIR``, and its docs
    leave the working folder unstated.  Another client sets no such variable
    and the working folder it gave stands.

    Returns:
        The project's folder, now the working folder.
    """
    project = os.environ.get(PROJECT_DIR_ENV)
    if project and Path(project).is_dir():
        os.chdir(project)
    return Path.cwd()


def _use_project_cfg_root(project: Path, named: str | None) -> None:
    """Point ``cfg_dir()`` at the config folder, unless the user named one.

    The command line comes first and the rest is convenience: ``--cfg-dir``,
    then ``TERMAPY_CFG_DIR``, then the folder of a config named by its path,
    so its siblings are the ones an agent may load, and only then the search.
    With no folder in the project it names where one would be, because the
    fallback ``cfg_dir()`` otherwise takes is the OS folder, whose configs
    and global plugins are not this project's.

    Args:
        project: The project's folder.
        named: The config the launch named, if any.
    """
    import termapy.config as config_module
    from termapy.config_resolve import find_mcp_root

    if config_module.CFG_DIR is not None or os.environ.get("TERMAPY_CFG_DIR"):
        return
    path = Path(named).resolve() if named else None
    if path is not None and path.is_file() and config_module.is_config_file(path):
        config_module.CFG_DIR = str(path.parent.parent)
        return
    root = find_mcp_root(project)
    config_module.CFG_DIR = str((root or project / config_module._LOCAL_DIR_NAME).resolve())
    config_module.CFG_DIR_MAY_BE_ABSENT = root is None


def _choose_start_configs(named: str | None) -> tuple[list[str], str]:
    """The configs to try at launch, in order, and what to tell the agent if there are none.

    Args:
        named: The config the launch named, or None to choose by the rules
            of ``config_resolve.choose_mcp_configs``.

    Returns:
        ``(paths, note)``.  More than one path is a chain to walk.

    Raises:
        SystemExit: The named config does not exist.  A name given at launch
            is the first choice and the only one, so a typo is reported
            instead of landing on another device's config, as ``--cfg-dir``
            naming a missing folder is.
    """
    from termapy.config_resolve import choose_mcp_configs, resolve_config
    from termapy.matching import closest, did_you_mean

    if named:
        resolved = resolve_config(named)
        if resolved is None:
            hint = did_you_mean(closest(named, config_names()))
            raise SystemExit(f"termapy --mcp: No config matching {named!r} in {cfg_dir()}{hint}")
        return [resolved], ""
    paths, reason = choose_mcp_configs(cfg_dir())
    return [str(path) for path in paths], reason


def _start_on_first_open(host: MCPHost, paths: list[str]) -> str:
    """Walk the configs and stay on the first whose port opens.

    So ``mcp_cfg1`` and ``mcp_cfg2`` serve two servers: the second finds the
    first's port busy and moves on.  Each config is loaded before its port
    is tried, rather than trial-opening them all first, because an open and
    close can reset a board through DTR.  With none open it stays on the
    first, not connected, so ``/port.connect`` works when the device returns.

    Args:
        host: A host with no config yet.
        paths: The configs to try, in order.

    Returns:
        What to tell the agent: what was skipped and why; ``""`` for the first.
    """
    skipped: list[str] = []
    for path in paths:
        loaded = host._switch_to_cfg_path(path)
        if not loaded.success:
            skipped.append(f"{Path(path).stem}: {loaded.error}")
        elif host.engine.is_connected or host._connect(report=False):
            return f"Skipped {'; '.join(skipped)}." if skipped else ""
        else:
            skipped.append(f"{Path(path).stem}: {host._open_error()}")
    host._switch_to_cfg_path(paths[0])
    return f"No port opened: {'; '.join(skipped)}."


def run_mcp_stdio(opts: McpArgs) -> None:
    """Run the MCP stdio server.  Called by ``termapy --mcp``.

    Verifies the SDK is installed, builds an MCPHost, registers the
    tool + resources, then enters the SDK's stdio loop.  Stdout is
    reserved for protocol frames; never ``print()`` to stdout.
    """
    # Check the *actual* symbol the server needs.  A bare ``import mcp``
    # succeeds against any namespace package on sys.path (e.g. a stray
    # ``mcp/`` folder in cwd from a prior session log), which would let
    # the install hint be bypassed and crash later inside
    # ``_build_server``.  Importing ``MCPServer`` is what we'll actually
    # do there, so this shuts that door -- and it doubles as the version
    # check: mcp 1.x has no ``MCPServer``, so an environment pinned to
    # the old major lands on the install hint instead of an AttributeError
    # deep in the wiring.
    try:
        from mcp.server import MCPServer  # noqa: F401 -- existence check; see comment above
    except ImportError:
        print(_INSTALL_HINT, file=sys.stderr)
        sys.exit(1)

    # Latch the process into MCP mode before any command can run so the
    # port policy, which has no context, holds MCP's ports to the allow
    # list.  Done here (the sole --mcp entry) rather than in
    # MCPHost.__init__ so unit tests that construct a host don't flip the
    # global.
    from termapy.env_flags import mark_under_mcp

    mark_under_mcp()

    # Lazy-import config helpers so termapy.mcp.server stays cheap.
    from termapy.config import load_config

    named = opts.config
    _use_project_cfg_root(_enter_project_folder(), named)
    paths, start_note = _choose_start_configs(named)

    if len(paths) == 1:
        cfg_path = paths[0]
        cfg = load_config(cfg_path)
    else:
        # No config yet, or a chain to walk: in-memory defaults until one loads.
        from termapy.defaults import default_cfg

        cfg = default_cfg()
        cfg_path = ""

    verbose = opts.mcp_verbose
    host = MCPHost(cfg, cfg_path, verbose=verbose)

    if verbose:
        print(
            f"termapy --mcp: host built; cfg={cfg_path or '(none)'}, log={host.session_log_path()}",
            file=sys.stderr,
        )

    # Start the lifecycle (pre-start, then on_app_start) so plugins that
    # registered hooks at plugin-load time get a chance to initialize.
    # Before the auto-connect, matching the CLI and TUI: the symbol
    # auto-load runs here, so on_connect hooks already see the table.
    host._fire_app_start()

    # Auto-connect if a port is configured.  Failure to open a port
    # doesn't abort the server -- Claude can /port.connect later.
    if len(paths) > 1:
        start_note = _start_on_first_open(host, paths)
    elif cfg["serial"]["port"]:
        try:
            host._connect()
        except Exception as exc:  # boundary: the server runs on without a port
            diag_log.exception("MCP auto-connect raised")
            host._log_line("!", f"Auto-connect failed: {exc}{diag_log.traceback_note()}")
    host.start_note = start_note
    if start_note:
        print(f"termapy --mcp: {start_note}", file=sys.stderr)

    server = _build_server(host)

    # SIGINT/SIGTERM handlers translate to KeyboardInterrupt so the SDK's
    # stdio loop unwinds cleanly through the finally block.  On Windows
    # only SIGINT is supported by signal.signal; SIGTERM is best-effort
    # and silently no-ops there.  KeyboardInterrupt is the cleanest
    # signal for asyncio to unwind.
    import signal as _signal

    def _term_handler(signum: int, _frame: Any) -> None:
        host._log_line("!", f"signal {signum} received; shutting down")
        raise KeyboardInterrupt

    _orig_handlers: dict[int, Any] = {}
    for sig in (_signal.SIGINT, getattr(_signal, "SIGTERM", None)):
        if sig is None:
            continue
        try:
            _orig_handlers[sig] = _signal.signal(sig, _term_handler)
        except (ValueError, OSError):  # noqa: PERF203 -- small set
            # Not in main thread on Windows, etc.  Skip.
            pass
    # Now a request to leave can unwind through the handler above.
    host._watch_for_stop()

    try:
        # MCPServer.run() blocks until the stdio peer disconnects.  No
        # other transports -- if you want HTTP, that's deferred to v2
        # (see plan: "TUI + MCP simultaneously via HTTP transport").
        server.run(transport="stdio")
    except KeyboardInterrupt:
        # Clean shutdown: fall through to finally.
        pass
    finally:
        host._stop_watching()
        # Restore signal handlers so we don't leave the process in
        # an unexpected state if termapy is invoked from a parent
        # that owns SIGINT.
        for sig, old in _orig_handlers.items():
            try:
                _signal.signal(sig, old)
            except (ValueError, OSError):
                pass
        host.shut_down()
