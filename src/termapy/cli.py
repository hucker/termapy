"""CLI serial terminal - no Textual dependency.

Provides a plain-text interactive terminal using SerialEngine, ReplEngine,
and CaptureEngine. Reads from stdin, writes to stdout, serial I/O on a
background thread.  The interactive prompt (prompt_toolkit) is
``termapy.cli_prompt``, imported only when a prompt is built, so a
one-shot (``-e``, ``--run``) does not load it.

Usage:
    termapy --cli [config] [--no-color]
"""

from __future__ import annotations

import contextlib
import errno
import os
import sys
import textwrap
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from termapy.capture import CaptureEngine, format_capture_result
from termapy.cli_flags import (
    can_ask_at_terminal,
    fail_startup,
    oneshot_json,
    terminal_confirm,
)
from termapy.cli_modes import EXEC_MAX_WAIT_S, EXEC_WAIT_S, Switch
from termapy.config import (
    CONFIG_LOAD_ERRORS,
    cfg_dir,
    cfg_history_path,
    is_scratch_config,
    load_config,
    on_connect_commands,
)
from termapy.config_resolve import find_config, infer_config_from_run_file, resolve_config
from termapy.defaults import cfg_value, cmd_prefix
from termapy.markup import escape_markup, received_json_markup
from termapy.plugins import CapabilitySet, CmdResult, Command
from termapy.plugins.capabilities import DISCONNECTED, STATE_MESSAGES
from termapy.repl import ReplEngine, ScriptRun
from termapy.scripting import (
    render_progress_bar,
    strip_ansi,
)
from termapy.serial_engine import SerialEngine
from termapy.session_log import SessionLog
from termapy.terminal_host import TerminalHost, reset_drop_note

if TYPE_CHECKING:
    from prompt_toolkit import PromptSession

    from termapy.cli_modes import SessionArgs
    from termapy.speed_test import Layer, PortTest


class CLITerminal(TerminalHost):
    """Plain-text serial terminal - no Textual dependency.

    Owns the serial engine, REPL engine, capture engine, and Rich console.
    Registers CLI-specific hooks for /delay, /color, /run.

    Args:
        cfg: Loaded config dict.
        config_path: Path to the config file.
        no_color: Strip ANSI color codes from output.
        run_script: Optional .run script to execute then exit.
    """

    front_end = "cli"
    # Whether stdout's reader has gone (``_print``).  A class default as well
    # as the instance's, so a terminal built without ``__init__`` prints.
    _stdout_gone = False

    def __init__(
        self,
        cfg: dict,
        config_path: str,
        no_color: bool = False,
        run_script: str | None = None,
        exec_cmd: str | None = None,
        exec_json: bool = False,
        exec_wait: float = EXEC_WAIT_S,
        term_width: int | None = None,
        zero_config: bool = False,
        output_level: str | None = None,
        assume_yes: bool = False,
        assume_no: bool = False,
    ) -> None:
        """Create a CLI terminal frontend.

        Args:
            cfg: Config dict (owned by the engine).
            config_path: Path to the JSON config file, or ``""`` for
                zero-config mode (no config file, in-memory defaults).
            no_color: Strip Rich color markup.
            run_script: Optional .run path; if given, runs script and exits.
            exec_cmd: Optional single command string; if given, dispatches
                it once and exits with status 0/1.  Mutually exclusive
                with ``run_script`` (entry.py enforces).
            exec_json: Answer ``exec_cmd`` with its JSON envelope.
            exec_wait: ``--wait``: the quiet, in seconds, that ends the
                device's reply to ``exec_cmd``.
            term_width: Optional terminal width override.
            zero_config: True when the app started without a config file.
                Triggers the welcome banner + port list on ``run()`` and
                skips the automatic initial connect so the user can pick
                a port interactively.
            output_level: Initial output level (silent/quiet/normal/verbose)
                from CLI flags.  None means use the default.
            assume_yes: ``-y`` / ``--yes``: answer yes to every question
                the session asks (``_confirm``).
            assume_no: ``--no``: answer no to every one, without asking.
        """
        self.cfg = cfg
        self.config_path = config_path
        self.no_color = no_color
        self.run_script = run_script
        self.exec_cmd = exec_cmd
        self._exec_json = exec_json
        self._exec_wait_s = exec_wait
        self.term_width = term_width
        self.zero_config = zero_config
        self.output_level = output_level
        self.prefix = cmd_prefix(cfg)
        self._xfer_cancel = threading.Event()
        # A wait's words are printed once, at its first tick (_delay_progress).
        self._wait_label_shown = False
        self._exec_exit_code = 0
        self._run_exit_code = 0
        # Why the port would not open for a one-shot that ran anyway, or "".
        self._open_failure = ""
        # Set by /exit and /app.tui (_request_exit); the prompt loop ends on it.
        self._exit_requested = False
        # -y / --yes and --no: every question this session asks is answered
        # yes, or no, without asking.
        self._assume_yes = assume_yes
        self._assume_no = assume_no
        self.switch_to: str | None = None
        # Whether someone at a terminal can answer a question: every question
        # this session asks and a leave's unsaved-settings question read it.
        self.can_ask = can_ask_at_terminal()
        # The interactive prompt, once _run_interactive builds it; None in
        # the one-shot modes and on the plain input() path.
        self._session: PromptSession | None = None

        # In exec mode the output is meant for piping/scripting, so
        # suppress the input echo ("demo> AT+VER") that's helpful in
        # interactive use but noise in captured stdout.  The connect
        # banner is suppressed separately in terminal_host._connect().
        if self.exec_cmd:
            self.cfg["echo"] = False

        # Ensure stdout handles unicode on Windows.  sys.stdout is typed as
        # IO[str] (no reconfigure) but is actually TextIOWrapper at runtime.
        # Test harnesses sometimes replace it with StringIO, so we hasattr
        # instead of isinstance -- only real TextIOWrapper instances need
        # the recode.
        reconfigure = getattr(sys.stdout, "reconfigure", None)
        if (
            reconfigure
            and sys.stdout.encoding
            and sys.stdout.encoding.lower() not in ("utf-8", "utf8")
        ):
            reconfigure(encoding="utf-8", errors="replace")

        # Rich console for colored output
        from rich.console import Console

        class _PipeConsole(Console):
            """A Rich console that leaves a closed stdout to ``CLITerminal._print``.

            Rich turns ``BrokenPipeError`` (POSIX) into ``SystemExit(1)``,
            past ``_print``; Windows raises ``OSError(EINVAL)``, which Rich
            lets through.  Raising it again gives both one handler.
            """

            def on_broken_pipe(self) -> None:
                """Raise the closed pipe for ``_print`` rather than exit 1."""
                raise BrokenPipeError(errno.EPIPE, os.strerror(errno.EPIPE))

        # soft_wrap: never inject hard newlines into long lines.  On a live
        # terminal the emulator wraps visually (looks identical); piped
        # output keeps each logical line intact, which is what makes
        # ``-e "/port.list --json" | jq`` (and grep over long device
        # lines) work.  Tables are pre-fitted to term_width upstream, so
        # their rendering is unchanged.
        # A --json one-shot keeps stdout for its envelopes alone, so a pipe to
        # jq reads JSON and nothing else; every other line (a note, a load
        # warning, a connect message, a received line, an answered question)
        # goes to stderr (review 2026-11-26, E11 and F16).
        self.console: Console = _PipeConsole(
            file=sys.stderr if exec_json else None,
            no_color=no_color,
            highlight=False,
            width=term_width,
            soft_wrap=True,
        )

        # Engines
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
        # The CLI keeps no session log: session_log_path is None, so it never opens.
        self.session_log = SessionLog()
        self.repl = ReplEngine(cfg, config_path, write=self.status)
        if exec_json:
            self.repl.envelope_writer = self._write_envelope
        # A person reads a terminal; a program reads a pipe line by line.
        self.repl.screen_json = sys.stdout.isatty()

        self._setup_context()
        self._register_hooks()

    # -- Output ---------------------------------------------------------------

    def _sync_console_color(self) -> None:
        """The console follows /term.color: with the flag off every print is plain, as --no-color starts it.

        Read at each print rather than set by the command: the flag is
        a session value any frontend's command sets, and the console is
        this frontend's.
        """
        ctx = getattr(getattr(self, "repl", None), "ctx", None)
        if ctx is not None:
            self.console.no_color = not ctx.ns("flags").get("color", True)

    def write(self, text: str, color: str = "") -> None:
        """Write text to stdout via Rich console.

        ``text`` is plain content either way: escaped inside the color
        wrapper, printed with ``markup=False`` without one, so a literal
        ``[...]`` in it always shows.  Callers that want true Rich markup
        should use ``write_markup`` instead.
        """
        self._sync_console_color()
        if color:
            self._print(f"[{color}]{escape_markup(text)}[/]")
        else:
            self._print(text, markup=False)

    def write_markup(self, text: str) -> None:
        """Write Rich markup text to stdout."""
        self._sync_console_color()
        self._print(text)

    def status(self, text: str, color: str = "") -> None:
        """Write an indented status message.

        The two-space gutter marks termapy's own output apart from raw
        device bytes (which print flush-left).  It is applied to *every*
        line so a multi-line message -- an ``Error:`` with its ``Usage:``
        continuation, or a ``/cfg.dump`` block -- stays aligned instead
        of leaving continuation lines flush-left at column 0.

        ``text`` is plain content, escaped or printed without markup as
        in ``write``.  Avoids a cascade failure when an error message
        contains literal ``[/]`` (e.g. a Rich MarkupError repeated as
        ``err_msg``).
        """
        self._sync_console_color()
        indented = textwrap.indent(text, "  ")
        if color:
            self._print(f"[{color}]{escape_markup(indented)}[/]")
        else:
            self._print(indented, markup=False)

    def _raw(self, text: str, end: str = "\n") -> None:
        """Write raw text to stdout, bypassing Rich markup."""
        f = self.console.file
        f.write(text + end)
        f.flush()

    def _err(self, text: str) -> None:
        """Write text to stderr."""
        sys.stderr.write(text + "\n")
        sys.stderr.flush()

    def _log(self, direction: str, text: str) -> None:
        """Log callback - CLI doesn't write a log file."""
        pass

    # -- Context and hooks ----------------------------------------------------

    def _output_width(self) -> int | None:
        """How wide a table row may be here: the console's width less the two-space gutter.

        Known at a terminal, or whenever ``--term-width`` named one; a pipe
        has no width, so its tables show every column (registry
        ``table-fits-the-frontend``).
        """
        if self.term_width is None and not sys.stdout.isatty():
            return None
        return self.console.width - 2

    def _setup_context(self) -> None:
        """Build PluginContext and InternalHandle, wire to REPL."""
        internal_handle = self._build_internal_handle()
        internal_handle.delay_progress = self._delay_progress

        self.ctx = self._build_plugin_context(internal_handle)
        # CLI-specific callbacks
        self.ctx.io.width = self._output_width
        self.ctx.io.clear_screen = lambda: self._raw("\x1b[2J\x1b[H", end="")
        self.ctx.ui._exit_app_impl = self._exit_from_command
        self.ctx.ui._switch_ui_impl = self._switch_ui
        self.ctx.ui._get_screen_text_impl = lambda: ""
        self.ctx.ui._speed_layers_impl = self._speed_layers
        # The CLI's capabilities are its row of the one table (registry
        # web-is-an-environment).  block_until is added dynamically by the
        # script runner when running a .run file in CLI mode -- see
        # ReplEngine._effective_capabilities.
        from termapy.plugins import environment_capabilities

        self.ctx.environment = "CLI"  # ENVIRONMENTS column; /help marks it (current)
        self.ctx.capabilities = environment_capabilities("CLI")

        self.repl.set_context(self.ctx)
        # CLI: REPL echo off by default -- the OS terminal already shows the
        # typed line, so app-echo would duplicate it (scripts opt in with
        # /term.echo_repl).  Device echo follows cfg echo.  Color off
        # when --no-color so device ANSI is stripped from piped output.
        self._init_flags(
            echo_repl=False,
            color=False if self.no_color else None,
            output_level=self.output_level,
        )

    def _register_hooks(self) -> None:
        """Register the CLI's own commands."""

        self.repl.register_hook(
            Command(
                name="help.open",
                args="{topic}",
                help="Open help in the browser.",
                handler=self._hook_help_open,
                needs=CapabilitySet.GUI_APPS,
                shows=True,
            ),
            source="app",
        )
        # The /log.* family is the log builtin's (builtins/commands/log.py).
        # /app.tui and /app.cli are the app builtin's, their act here
        # ctx.ui.switch_ui (_switch_ui); /term.completion is the term
        # builtin's, gated by cli_repl, its effect here _apply_cfg.
        # Historically, CLI registered placeholder hooks for TUI-only
        # commands (/line_no and friends) so users got a clear "Only
        # available in /app.tui mode." error rather than "Unknown command".
        # That role is now played by the capability model: TUI-only
        # commands declare ``needs=CapabilitySet.TUI_MODE`` and
        # dispatch reports the missing capability uniformly.  No CLI-side
        # stubs needed.

    # -- Hook handlers --------------------------------------------------------

    def _print(self, text: str, *, markup: bool = True) -> None:
        """Every line the CLI prints to stdout goes through here, so a reader that left is noticed once.

        ``termapy -e /help | head -2``: when the reader closes the pipe the
        next write raises ``BrokenPipeError`` (POSIX) or ``OSError(EINVAL)``
        (Windows, from the console file).  That is the consumer gone, not a
        failure of the command that was printing: the first time it happens
        stdout is pointed at the null device, the session is asked to leave,
        and nothing more is said (a traceback and exit 120 blamed the plugin
        until 2026-11-26).
        """
        if self._stdout_gone:
            return
        try:
            self.console.print(text, markup=markup)
        except (BrokenPipeError, OSError) as e:
            self._reader_gone(e)

    def _write_envelope(self, text: str, markup: bool) -> None:
        """One JSON envelope, alone on stdout, in a ``--json`` one-shot (``ReplEngine.envelope_writer``).

        ``markup`` is the highlighted form a terminal gets
        (``json_fmt.highlight``), printed in color through a console on
        stdout; the console that prints everything else writes to stderr.
        Plain text goes out as it is.
        """
        if self._stdout_gone:
            return
        try:
            if markup:
                from rich.console import Console

                Console(file=sys.stdout, highlight=False, soft_wrap=True).print(text)
            else:
                sys.stdout.write(text + "\n")
                sys.stdout.flush()
        except (BrokenPipeError, OSError) as e:
            self._reader_gone(e)

    def _reader_gone(self, error: OSError) -> None:
        """The process reading stdout closed it: point stdout at the null device and leave, once.

        Raises:
            OSError: ``error`` is not a closed pipe.
        """
        if not isinstance(error, BrokenPipeError) and error.errno not in (
            errno.EPIPE,
            errno.EINVAL,
        ):
            raise error
        self._stdout_gone = True
        sink = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115 -- lives until exit
        if self.console.file is sys.stdout:
            self.console.file = sink
        sys.stdout = sink
        self._request_exit()

    def _request_exit(self, switch_to: str | None = None) -> None:
        """End the session once the current command returns (``ctx.ui.exit_app``).

        ``/exit`` asks for it, and ``/app.tui`` with ``switch_to="tui"``, which
        the mode loop opens next.  A running script stops before its next
        line, and the prompt loop ends after the dispatch that asked.  Until
        2026-10-16 both worked only typed at the prompt: from a ``.run``
        file or ``-e``, ``/exit`` did nothing and the script went on (review
        2026-10-15, D10).
        """
        self._exit_requested = True
        if switch_to is not None:
            self.switch_to = switch_to
        self.repl.script_stop_event.set()

    def _exit_from_command(self) -> None:
        """``/exit`` (``ctx.ui.exit_app``): leave, asking first when unsaved settings would go."""
        if self._may_leave("Exit"):
            self._request_exit(None)

    def _speed_layers(self, count: int, port_test: PortTest) -> list[Layer]:
        """``/app.speedtest``'s CLI rows (``ctx.ui.speed_layers``): the loopback, and plain text in the terminal when one is attached.

        It writes to stdout, or to stderr when stdout goes to a file, so
        ``-e "/app.speedtest" --json > speed.json`` still times the terminal.
        """
        from termapy.speed_test import terminal_layer, terminal_stream

        layers = [port_test.run(count)]
        stream = terminal_stream()
        if stream is not None:
            layers.append(terminal_layer(stream, count))
        return layers

    def _may_leave(self, verb: str) -> bool:
        """Ask at the prompt before ``verb`` drops unsaved settings; a yes goes on, ``/cfg.save`` keeps them.

        The question goes the way every question does (``_confirm``): ``-y``
        or ``--no`` answers it, shown as answered, else a person at the
        terminal does.  With neither, no one can keep the session, so it
        leaves without asking, as a script and a one-shot always do.  A stop
        request from ``--stop`` does not ask: it arrives while the prompt
        owns the terminal.
        """
        changes = self.changes_to_keep()
        if not changes or self.is_oneshot or self.repl.in_script:
            return True
        if not (self.can_ask or self._assume_yes or self._assume_no):
            return True
        names = ", ".join(change.path for change in changes)
        keeps = f"{self.prefix}cfg.save keeps them"
        if is_scratch_config(self.config_path):
            # A scratch config is named as it is saved (decision 2026-12-09).
            keeps += f", {self.prefix}cfg.save <name> names this config too"
        return self._confirm(f"{verb} without saving {names}? ({keeps})")

    def _leave_on_request(self, by: int) -> None:
        """Another termapy asked this session to leave: as ``/exit`` does, from the stop watch's thread.

        A script stops before its next line and ``-e`` stops waiting for the
        device.  A prompt waiting for a line ends as Ctrl+D ends it, through
        the loop's own teardown, and a prompt just starting ends itself
        (``_end_prompt_if_asked`` as its ``pre_run``).  The plain ``input()``
        prompt (no tty) cannot be woken: the
        session leaves after its next line, or is ended outright.
        """
        self._log_line("#", f"Stop requested by termapy PID {by}")
        self._request_exit(None)
        session = self._session
        loop = session.app.loop if session is not None else None
        if loop is not None:
            try:
                loop.call_soon_threadsafe(self._end_prompt_if_asked)
            except RuntimeError:
                pass  # that prompt's loop just closed; the next prompt ends itself

    def _end_prompt_if_asked(self) -> None:
        """End the waiting prompt as Ctrl+D does once this session has been asked to leave."""
        session = self._session
        if not self._exit_requested or session is None:
            return
        app = session.app
        if app.is_running and app.future is not None and not app.future.done():
            app.exit(exception=EOFError)

    def _switch_ui(self, mode: str) -> CmdResult:
        """``ctx.ui.switch_ui``: leave the CLI for the TUI on the current config; asked for the CLI, it says it is already here."""
        if mode == "cli":
            # Nothing to do, and the answer says so (registry noop-says-so).
            self.ctx.io.result("Already in the CLI.")
            return CmdResult.ok(value="cli")
        if self.exec_cmd or self.run_script:
            # A one-shot has no terminal to hand over: a --run script with
            # /app.tui started the TUI into a pipe and hung there.
            return CmdResult.fail(msg="Not available in a one-shot.")
        if mode == "tui":
            # The TUI loads the file, so unsaved settings would go.
            if not self._may_leave("Switch"):
                return CmdResult.fail(msg="Canceled.")
            self._request_exit("tui")
            # SPECIAL CASE: the session ends after this returns; no caller
            # reads the value.
            return CmdResult.ok(value="")
        return CmdResult.fail(msg=f"Not available in the CLI: {mode}")

    def _apply_cfg(self, key: str, new_val: object) -> None:
        """``ctx.internal.apply_cfg`` for the CLI: the host's change, then the prompt follows ``cli_completion``."""
        super()._apply_cfg(key, new_val)
        if key == "cli_completion":
            self._session = self._build_session()

    # -- Progress bar (CLI-specific: blocking sleep with bar) -----------------

    _DELAY_BAR_WIDTH = 30

    def _write_terminal_title(self, title: str) -> None:
        """The terminal's title through Rich, to a terminal only; a one-shot leaves the shell's title alone."""
        # -e and --run borrow the user's shell for one command: its tab is the shell's.
        if self.is_oneshot:
            return
        self.console.set_window_title(title)

    def _delay_progress(self, elapsed: float, total: float, done: bool, label: str = "") -> None:
        """Draw a wait's progress as a bar redrawn in place, and erase it when done.

        A ``label`` (what the wait is for) is printed once, as a line, in
        every mode.  The bar is only for a wait typed at the prompt: inside
        a script or a one-shot run (--run / --exec) the CLI draws none, so
        piped output carries no carriage-return redraws.
        """
        if done:
            self._wait_label_shown = False
        elif label and not self._wait_label_shown:
            self._wait_label_shown = True
            self.repl.ctx.io.output(label)
        from termapy.plugins.waiting import PROGRESS_MIN_S

        if self.repl.in_script or self.is_oneshot or total < PROGRESS_MIN_S:
            return
        if done:
            full = render_progress_bar(
                total, total, self._DELAY_BAR_WIDTH, ascii_only=self.no_color
            )
            self._raw("\r" + " " * (len(full) + 2) + "\r", end="")
            return
        bar = render_progress_bar(elapsed, total, self._DELAY_BAR_WIDTH, ascii_only=self.no_color)
        self._raw(f"\r  {bar}", end="")

    # -- Connection uses TerminalHost._connect / _disconnect -------------------
    # CLI has no additional UI to update on connect/disconnect, so the
    # base class implementation is used as-is.

    # -- Confirmation ---------------------------------------------------------

    def _confirm(self, message: str) -> bool:
        """Answer by ``cli_flags.terminal_confirm``: yes under ``--yes``, at a terminal, else no.

        Never from a piped stdin, which holds the next command
        (``termapy --cli < cmds.txt``), not an answer.
        """
        answer = terminal_confirm(self.can_ask, yes=self._assume_yes, no=self._assume_no)
        if not self._exec_json:
            return answer(message)
        with contextlib.redirect_stdout(sys.stderr):  # stdout is the envelope's
            return answer(message)

    # -- Prompt session (history + tab completion via prompt_toolkit) ----------

    def _history_path(self) -> str:
        """Delegate to the single owner in config.cfg_history_path."""
        return cfg_history_path(self.config_path)

    def _build_session(self) -> PromptSession | None:
        """Create a prompt_toolkit session with history, and tab completion when ``cli_completion`` is on.

        Returns None only when stdout is not a terminal.  With completion
        off the session stays (history, line editing), so a session can
        never drop to plain ``input()`` under ``patch_stdout`` mid-run.

        Deliberately does NOT use ``bottom_toolbar``: prompt_toolkit
        reserves a full-width row for the toolbar whenever the kwarg
        is set, and that row renders as a visible white band even when
        the callback returns an empty string.  Worse, it scrolls with
        the rest of the prompt-rendered region and leaves artifacts in
        the scrollback.  Tab-completion via the completer+dropdown is
        the feature users actually want; the toolbar was redundant
        visual chrome.
        """
        if not sys.stdout.isatty():
            return None
        # Imported here, not at the top: prompt_toolkit costs ~0.2 s, and a
        # one-shot (-e, --run) never builds a prompt.
        from termapy.cli_prompt import build_session

        return build_session(
            self.repl,
            self.prefix,
            self._history_path(),
            completion=bool(cfg_value(self.cfg, "cli_completion")),
        )

    # -- Reader thread --------------------------------------------------------

    def _show_rx(self, lines: list[str]) -> None:
        """Print received lines as they came, a JSON one laid out by ``json.*`` at a terminal.

        Display only, as in the TUI; a pipe gets every line as received.
        """
        color_on = self.repl.ctx.ns("flags").get("color", True)
        indent, highlight = self.repl.json_layout()
        for line in lines:
            plain = strip_ansi(line)
            shown_markup = received_json_markup(plain, indent, highlight)
            if shown_markup is not None:
                self.write_markup(shown_markup)
            else:
                self._raw(line if color_on else plain)

    def _on_rx_lines(self, lines: list[str]) -> None:
        """Received lines: shown, then fed to the expect watcher and text capture, as in every frontend."""
        self._show_rx(lines)
        self._feed_rx_consumers(lines)

    def _start_reader(self) -> None:
        """Start the background serial reader thread."""

        def on_hex(rows: list[str], lines: list[str]) -> None:
            for row in rows:
                self._raw(row)
            self._feed_rx_consumers(lines)

        # The engine owns the thread so disconnect() can join it; the CLI
        # used to start one here and drop the handle, leaving teardown
        # nothing to wait on.
        self.engine.start_reader(
            on_lines=self._on_rx_lines,
            on_clear=lambda: self._raw("\x1b[2J\x1b[H", end=""),
            on_capture_done=self._capture_done,
            on_error=self._on_reader_error,
            on_disconnect=self._on_reader_disconnect,
            on_hex=on_hex,
            hex_view=self._hex_view,
        )

    def _on_reader_error(self, detail: str) -> None:
        """The reader's read error, on stderr; none while a reset runs, whose drop note says it."""
        if not self._resetting:
            self._err(f"Serial error: {detail}")

    def _on_reader_disconnect(self) -> None:
        """The reader lost the port: say so, then the shared port-lost teardown.

        A drop during ``/port.reset.*`` is the reset's, not a failure: its
        note goes to stdout with the reset's other lines.
        """
        if self._resetting:
            self.write(reset_drop_note(self._resetting), "dim")
        else:
            self._err("Serial disconnected")
        self._port_lost()

    # -- Run modes ------------------------------------------------------------

    @property
    def is_oneshot(self) -> bool:
        """True for --run and --exec -- non-interactive, exits when done.

        Interactive modes (TUI, CLI REPL) run the cfg's connect-time
        autorun (``on_connect_cmd``, the help banner).  One-shot modes
        suppress those -- the user expects only the script or exec'd
        command to produce output.
        """
        return bool(self.run_script or self.exec_cmd)

    def _connects_first(self) -> bool:
        """Whether this run opens the config's port before anything runs.

        Every mode does, a ``--run`` script included (a script is a session,
        and nearly every script talks to the device), except a ``-e``
        one-shot whose command does not use the port: ``termapy my_device
        -e /port.list`` lists the ports with the board unplugged, where it
        used to fail on the connect and tell the user to run ``/port.list``
        (registry ``oneshot-connects-on-need``).  The engine answers from
        the command's declaration, ``ReplEngine.needs_port``.
        """
        return not self.exec_cmd or self.repl.needs_port(self.exec_cmd)

    def _open_for_the_run(self) -> bool:
        """Open the port before the run; False ends it.

        A one-shot whose command checks the port itself (``uses_port``) is
        tried quietly, and when the port will not open the command runs
        anyway and answers for itself: ``/proto.crc.find bin=`` needs no
        port, ``cmd=`` says it is not connected and the reason is shown after
        (``_open_failure``) (review 2026-11-26, E13).  Every other run that
        opens the port stops on a failed open, as before.
        """
        if self.exec_cmd and self.repl.answers_without_port(self.exec_cmd):
            if not self._connect(report=False):
                self._open_failure = self._open_error()
            return True
        if self._connect():
            return True
        if self.exec_cmd and self._exec_json:
            # The answer is an envelope even when the port would not open.
            self.repl._emit_json_envelope(self.exec_cmd, CmdResult.fail(msg=self._open_error()), [])
        return False

    def _run_script_mode(self, run_script: str) -> None:
        """Execute a .run script and exit."""
        from termapy.folders import RUN, data_folder

        script_path = Path(run_script)
        if not script_path.exists():
            scripts_dir = data_folder(self.config_path, RUN)
            alt = scripts_dir / script_path.name
            if alt.exists():
                script_path = alt
        path, started = self.repl.start_script(str(script_path))
        if path is None:
            # A script that never started is the run's failure, said once.
            self.write(f"Error: {started.error}", "red")
            self._run_exit_code = 1
        if self._exit_requested:
            # start_script clears the stop for a new script, so a request to
            # leave that came in while the session started would be lost.
            self.repl.script_stop_event.set()
        # A script runs past a failing line (registry run-ends-only-at-a-stop);
        # the runner counts it, and says whether a stop, a script error or a
        # Ctrl+C ended the run early, so the exit code says the run failed
        # and a CI step can tell (registry run-answers-for-its-lines).
        if path:
            try:
                run = self.repl.run_script(
                    path,
                    write=self.status,
                    dispatch=self.ctx.dispatch,
                    verbose=True,
                )
            except KeyboardInterrupt:  # one that lands outside the script session
                self._raw("\nScript interrupted")
                run = ScriptRun(0, finished=False)
            if (run.failed or not run.finished) and self._run_exit_code == 0:
                self._run_exit_code = 1
        actual = self.engine.open_device or self.cfg["serial"]["port"]
        self.engine.disconnect()
        msg = f"{DISCONNECTED}: {actual}" if actual else f"{DISCONNECTED}."
        self.write(msg, "red")

    def _run_exec_mode(self, command: str) -> None:
        """Dispatch one command and exit.  Sets self._exec_exit_code.

        Bare device text is dispatched asynchronously: ``ctx.dispatch``
        returns after writing TX bytes, but the device's response
        arrives later via the background reader thread.  We watch the
        reader directly via ``ctx.serial.rx_observer``: every chunk of
        received bytes resets a "last arrival" clock, and we exit
        once the rx stream has been quiet for ``--wait`` (``EXEC_WAIT_S``,
        500 ms, when not given).  Capped at ``EXEC_MAX_WAIT_S`` (60 s) so a
        runaway device can't hang the pipeline indefinitely.

        Why an observer instead of ``serial_port.wait_for_idle()``:
        NOT because ``wait_for_idle`` is broken any more -- it used to
        poll ``in_waiting``, which the reader keeps drained to zero, and
        so returned mid-response; it now keys off the same reader clock
        this observer does (finding T10).  The remaining difference is
        WHERE THE CLOCK STARTS.  This loop resets ``last_arrival`` at
        dispatch time, so it always waits at least one idle gap for the
        device to begin answering.  ``wait_for_idle`` reads the engine's
        last-RX stamp, which may pre-date the command entirely -- on a
        device that has not started replying yet it would return
        immediately and truncate the piped output.  Swapping to it needs
        a "not before now" floor first.  Same pattern ``/cap.wire`` uses.

        No "Disconnected." chrome banner -- exec mode is the piping
        mode, and chrome bytes corrupt captured stdout.  A request to
        leave that came in while the session started runs nothing.
        """
        import time as _time

        if self._exit_requested:
            self.engine.disconnect()
            return
        last_arrival = [_time.monotonic()]

        def _bump_last_rx(_data: bytes) -> None:
            last_arrival[0] = _time.monotonic()

        if self._exec_json:
            command = self.repl.with_json(command)
        try:
            with self.ctx.serial.rx_observer(_bump_last_rx):
                result = self.ctx.dispatch(command)
                # A one-shot that opened no port has no reply to wait for.
                deadline = _time.monotonic() + (
                    EXEC_MAX_WAIT_S if self.engine.is_connected else 0.0
                )
                while _time.monotonic() < deadline and not self._exit_requested:
                    if (_time.monotonic() - last_arrival[0]) >= self._exec_wait_s:
                        break
                    _time.sleep(0.01)
        except KeyboardInterrupt:
            self._raw("\nInterrupted")
            if self._exec_json:
                self.repl._emit_json_envelope(command, CmdResult.fail(msg="Interrupted"), [])
            self._exec_exit_code = 130  # SIGINT convention
            self.engine.disconnect()
            return
        # The reply ended at --wait: a line the reader still holds (one with
        # no ending yet, or a CR kept for its LF) prints now, since the
        # reader's own flush waits for 200 ms of quiet.
        held = self.engine.held_lines()
        if held:
            self._on_rx_lines(held)
        if (
            self._open_failure
            and not result.success
            and result.error == STATE_MESSAGES["serial_connected"]
            and not self._exec_json
        ):
            # The command needed the port the one-shot could not open: say why.
            self.status(self._open_failure, "red")
        # The exit code follows termapy's dispatch, not the device's answer: a
        # device line sent under --json exits 0 whatever the device replied, as
        # it does without --json; the envelope says what it replied (review
        # 2026-11-26, E11).
        sent = (
            self._exec_json
            and not command.lstrip().startswith(self.prefix)
            and self.repl.request_sent
        )
        self._exec_exit_code = 0 if result.success or sent else 1
        self.engine.disconnect()

    def _run_interactive(self) -> None:
        """Run the interactive input loop.

        Wraps the prompt loop in ``patch_stdout()`` so that output
        written by the background reader thread (via Rich's
        ``console.print`` -> stdout) is buffered by prompt_toolkit and
        inserted *above* the active prompt line instead of colliding
        with it.  Without this, a long device response (~40 lines of
        help text) races with prompt_toolkit's redraw and leaves the
        prompt overlaid mid-stream.

        ``raw=True`` passes ANSI escape codes through untouched so
        Rich's color markup renders correctly.  ``patch_stdout``
        replaces ``sys.stdout`` (and ``sys.stderr``) with a proxy that
        captures writes from any thread and schedules them into
        prompt_toolkit's layout.
        """
        # prompt_toolkit shows REPL commands - no need to echo those.
        # patch_stdout handles the main/reader-thread output ordering
        # structurally, so no wait_for_idle dance is needed between
        # prompts.
        self.ctx.ns("flags")["echo"] = False
        self.cfg["echo"] = False
        self._session = self._build_session()

        def _loop() -> None:
            while not self._exit_requested:
                try:
                    from termapy.variables import expand_vars

                    prompt = expand_vars(self.ctx, cfg_value(self.cfg, "cli_prompt"))
                    s = self._session
                    line = (
                        s.prompt(prompt, pre_run=self._end_prompt_if_asked) if s else input(prompt)
                    )
                except (EOFError, KeyboardInterrupt) as way_out:
                    # Ctrl+D at a terminal and Ctrl+C leave as /exit does, asking
                    # first about unsaved settings (review 2026-11-26, F11).  A
                    # stop request (it ends the prompt with EOFError) leaves
                    # without asking, and so does the end of piped input:
                    # nothing more can be typed, so a no could keep nothing.
                    input_ended = isinstance(way_out, EOFError) and not self.can_ask
                    if self._exit_requested or input_ended or self._may_leave("Exit"):
                        break
                    continue

                line = line.strip()
                if not line:
                    if cfg_value(self.cfg, "send_bare_enter"):
                        self._dispatch("")
                    continue

                # /quit is the prompt's own word for /exit, and leaves as it does.
                if line.lower() == self.prefix + "quit":
                    line = self.prefix + "exit"

                self._dispatch_typed(line)
                if self._exit_requested:
                    break

        # patch_stdout requires an actual TTY (it needs console
        # dimensions and cursor ops).  Only wrap the loop when a
        # prompt_toolkit session was built -- that condition already
        # mirrors "stdout is a TTY and cli_completion is on".  For
        # pipe / captured-stdout invocations (tests, --run piped
        # output, etc.) fall back to the plain loop.
        try:
            if self._session is not None:
                # raw=True passes ANSI escape codes through so Rich's
                # color markup renders correctly in reader-thread
                # output.  Without raw=True, prompt_toolkit line-buffers
                # and renders the ESC byte as literal "?".  The menu
                # reservation that used to leave a blank band below
                # the prompt is disabled via reserve_space_for_menu=0
                # in _build_session.
                from prompt_toolkit.patch_stdout import patch_stdout

                with patch_stdout(raw=True):
                    _loop()
            else:
                _loop()
        except KeyboardInterrupt:
            self._raw("\nInterrupted")
        finally:
            actual = self.engine.open_device or self.cfg["serial"]["port"]
            self.engine.disconnect()
            msg = f"{DISCONNECTED}: {actual}" if actual else f"{DISCONNECTED}."
            self.write(msg, "red")

    # -- Entry point ----------------------------------------------------------

    def run(self) -> str | None:
        """Connect, start reader, and run in script or interactive mode.

        Returns:
            Mode to switch to ("tui") or None for normal exit.
        """
        self._fire_app_start()

        # Zero-config mode: show a welcome banner with available ports,
        # skip the initial connect (no port selected yet), and let the
        # user type /port.connect <name> to pick one.  Every other path --
        # a real config file, --demo, --run with an inferred config --
        # has a non-empty cfg["serial"]["port"] by contract, so it
        # connects.  A one-shot (-e, --run) prints only what its command
        # or script prints: no welcome, no hint, and no on-connect
        # commands (_on_connected), so piped stdout holds only that.
        if self.zero_config and not self.is_oneshot:
            self._show_zero_config_welcome()
        if not self.is_oneshot:
            self._announce_config_notices(self.repl._cfg_data)
        # The hint comes before the connect, so it is above what the
        # on-connect commands print.
        if not self.is_oneshot:
            self.write(
                f"Type commands, {self.prefix}help for REPL commands, Ctrl+C to quit",
                "dim",
            )
        if not self.zero_config and self._connects_first() and not self._open_for_the_run():
            sys.exit(1)

        if self.run_script:
            self._run_script_mode(self.run_script)
        elif self.exec_cmd:
            self._run_exec_mode(self.exec_cmd)
        else:
            self._run_interactive()
        self._stop_watching()
        self.repl.fire_lifecycle("on_app_stop")
        return self.switch_to

    def _on_connected(self, message: str) -> None:
        """After every connect, the config's on-connect commands, as the TUI and MCP run them.

        ``on_connect_cmd``, then ``cli_on_connect_cmd``, each run to idle.
        Until 2026-12-12 the CLI ran them once, at start, whether the port
        opened or not, and never after a ``/port.connect`` or a
        ``/cfg.load``.  A one-shot runs none, so its stdout holds only its
        command's output.  A reset's reopen runs none either: the reset runs
        ``on_connect_cmd`` once the board is back (``_rerun_on_connect``).
        """
        if not self._resetting:
            self._run_connect_commands("cli_on_connect_cmd", profile=True)

    def _rerun_on_connect(self) -> None:
        """``on_connect_cmd`` again after a ``/port.reset.*``, run to idle; none in a one-shot."""
        self._run_connect_commands(None, profile=False)

    def _run_connect_commands(self, mode_key: str | None, *, profile: bool) -> None:
        """The config's connect commands (``config.on_connect_commands``), each run to idle; none in a one-shot."""
        if self.is_oneshot:
            return
        # What the config's own commands set is the config's (registry
        # on-connect-is-the-config).
        with self._config_owns_its_changes():
            for _, cmd in on_connect_commands(self.cfg, mode_key, profile=profile):
                self._dispatch(cmd)
                if self.engine.is_connected and self.engine.serial_port:
                    self.engine.serial_port.wait_for_idle()

    def _show_zero_config_welcome(self) -> None:
        """Print the zero-config welcome banner + port list + hint.

        Called from ``run()`` when ``zero_config`` is set.  Lists the
        currently-available serial ports (via ``port_control.list_ports``)
        and shows the user what ``/port.connect`` invocation would use them
        with the built-in defaults (115200 N81 cr noecho).  The user then
        types the actual ``/port.connect`` to connect.
        """
        from termapy import port_control

        self.write("Welcome to termapy.  No config found.", "cyan")
        self.write("")
        self.write("Available ports:", "bold")
        msgs, _ = port_control.list_ports()
        for text, color in msgs:
            self.write(text, color or "")
        self.write("")
        self.write("Defaults: 115200 N81 cr noecho", "dim")
        self.write("")
        first_port = self._first_available_port()
        if first_port:
            self.write(
                f"Try:  {self.prefix}port.connect {first_port}",
                "green",
            )
            self.write(
                f"Or:   {self.prefix}port.connect {first_port} 9600 N81 crlf echo",
                "dim",
            )
        else:
            self.write(
                f"Try:  {self.prefix}port.connect DEMO    "
                "-- no hardware ports; use the built-in simulator",
                "green",
            )
        self.write(
            f"      {self.prefix}port.list          -- re-list ports",
            "dim",
        )
        self.write(
            f"      {self.prefix}port.chip *        -- richer port info",
            "dim",
        )
        self.write(
            f"      {self.prefix}help               -- all commands",
            "dim",
        )
        self.write("")

    def _first_available_port(self) -> str:
        """Return the first device name from ``system_ports()``, or ``""``.

        Used only for the zero-config welcome banner's "Try:" hint.
        """
        try:
            from termapy.port_control import system_ports

            ports = sorted(system_ports(), key=lambda p: p.device)
            return ports[0].device if ports else ""
        except Exception:
            # A hint, not a feature: an enumeration failure leaves it out.
            from termapy import diag_log

            diag_log.exception("port enumeration for the welcome hint raised")
            return ""


def _run_cli_mode(session: SessionArgs) -> Switch | None:
    """Run in CLI mode - plain text terminal, no TUI.

    Lives in ``cli.py`` (not ``app.py``) so that selecting CLI mode does
    not transitively import Textual.  Run by ``entry._run_session`` with the
    session's options; a positional ``.run`` is settled before it runs
    (``entry._prepare_config``), so ``session.run`` is the script and
    ``session.config`` a config.

    Returns:
        Where the session goes next (``/app.tui``), on the config the CLI
        left on, or None for a normal exit.
    """
    run_script = session.run
    exec_cmd = session.exec_cmd
    exec_json = oneshot_json(exec_cmd, session.json)

    if session.demo:
        from termapy.config import setup_demo_config

        # The demo as the user left it, as /demo keeps it; /demo.force resets it.
        config_path = str(setup_demo_config(cfg_dir()))
    elif run_script and not session.config:
        # Infer config from the .run file's location
        config_path = infer_config_from_run_file(run_script)
        if not config_path:
            fail_startup(f"cannot infer config from {Path(run_script).resolve()}")
    elif session.config:
        config_path = resolve_config(session.config)
        if config_path is None:
            fail_startup(
                f"config not found: {Path(session.config).resolve()}",
                hint="  Use --demo to create a demo config, or specify a .cfg file.",
            )
    else:
        path, _ = find_config()
        if not path:
            # Zero-config CLI: no config file anywhere.  Start the REPL
            # with an in-memory DEFAULT_CFG and let the user pick a port
            # interactively via /port.connect.  --run without an
            # inferrable config still errors (handled above), since
            # scripting without a config is ambiguous.
            from termapy.defaults import default_cfg

            cli = CLITerminal(
                default_cfg(),
                config_path="",
                no_color=session.no_color,
                run_script=run_script,
                exec_cmd=exec_cmd,
                exec_json=exec_json,
                exec_wait=session.wait,
                term_width=session.term_width,
                zero_config=True,
                output_level=session.output_level,
                assume_yes=session.yes,
                assume_no=session.no,
            )
            result = cli.run()
            if exec_cmd:
                sys.exit(cli._exec_exit_code)
            return Switch(result, cli.config_path) if result else None
        config_path = path

    try:
        cfg = load_config(config_path)
    except CONFIG_LOAD_ERRORS as e:
        fail_startup(f"failed to load config: {e}")

    cli = CLITerminal(
        cfg,
        config_path,
        no_color=session.no_color,
        run_script=run_script,
        exec_cmd=exec_cmd,
        exec_json=exec_json,
        exec_wait=session.wait,
        term_width=session.term_width,
        output_level=session.output_level,
        assume_yes=session.yes,
        assume_no=session.no,
    )
    result = cli.run()
    if exec_cmd:
        sys.exit(cli._exec_exit_code)
    if run_script:
        sys.exit(cli._run_exit_code)
    return Switch(result, cli.config_path) if result else None
