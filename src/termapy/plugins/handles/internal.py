"""InternalHandle -- the engine and host services, reached as ``ctx.internal``.

Named for the one property every slot shares: it is *internal* to a
running termapy -- the live engine and the frontend hosting it -- not a
capability domain.  The sibling handles (``ctx.io`` / ``ctx.serial`` /
``ctx.fs`` / ``ctx.ui``) are clean domains; this one is deliberately the
home for everything privileged that doesn't fit one, so naming it after
a real domain (it used to be ``engine``) made it read like a peer when
it isn't.

Any plugin may use it.  The built-ins are the working examples a plugin
author copies, and they use nothing an external plugin cannot (registry
``plugins-import-published-only``).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from termapy.plugins.capabilities import CapabilitySet, MissingCapability

if TYPE_CHECKING:
    from termapy.plugins.command import CmdResult


def _no_script_runner(name: str, **_options: bool) -> CmdResult:
    """The default ``run_script``: a host that runs no scripts."""
    from termapy.plugins.command import CmdResult

    return CmdResult.fail(msg=f"Not available here: {name}")


@dataclass
class InternalHandle:
    """The engine and host services every plugin reaches as ``ctx.internal``.

    It serves two distinct jobs, grouped below:

    1. **Frontend escape hatch** -- slots that genuinely need Textual or
       threads (a confirm modal, capture, the proto-debug and picker
       screens, the @work script run).  The plugin layer must not import
       those, so the host injects them.  Several are ``None`` in CLI/MCP,
       so the same command adapts per frontend.  (Serial connect/disconnect
       used to live here too; they moved to ``ctx.serial`` -- a plugin
       looking for "connect the port" expects them in the serial domain.)

    2. **Engine forwarders** -- slots that just forward to the live
       ``ReplEngine``.  They're injected rather than imported because
       ``repl.py`` imports the plugins package, so a plugin importing
       ``repl`` would be circular.  Pure engine logic the plugin can't
       reach any other way -- not frontend-coupled.  (This job is why the
       handle was once called ``engine``; it names only half of what's
       here, which is why the handle is now ``internal``.)

    For plain session state (flags, counters, scratch) use ``ctx.ns()``
    instead; anything that could live in a dict was moved off this handle
    on purpose.

    What's left is the irreducible core, deliberately not the leftovers
    of a half-finished cleanup.  Members with a real home already moved:
    pure data (``prefix`` -> ``ctx.prefix``, type coercion ->
    ``scripting``) and serial lifecycle (``connect`` / ``disconnect`` /
    ... -> ``ctx.serial``).  The escape-hatch slots that remain are
    per-command TUI screens (one command each, no-ops outside the TUI):
    promoting them to ``ctx.ui`` would pollute that clean, general API
    with one-off methods, so they stay here, on the one handle that is
    not a domain.
    """

    # ═══ Engine forwarders ════════════════════════════════════════════
    # Forward to the live ReplEngine.  Injected (not imported) because
    # repl.py imports the plugins package -- a plugin importing repl would
    # be circular.  Nothing here is frontend-coupled.

    # Live read-only views of the engine's published registry
    # (``plugins.registry``): every read sees the registry of that moment,
    # so a config switch is visible through a context that outlives it.
    plugins: Mapping[str, Any] = field(default_factory=dict)
    directives: Sequence[Any] = field(default_factory=list)
    # Converters loaded from plugin folders (ConverterSpec, every KIND).
    # The BUILT-IN converters are not here: /sym.import and /dev.import
    # each filter this list to their kind and pass it to their registry's
    # find_converter, which searches the built-ins too.  A live view, like
    # plugins, so a config switch that drops folder converters is visible
    # through every live context.
    converters: Sequence[Any] = field(default_factory=list)
    # reload_devices() -> list[str]: re-scan the dev/ folders and reinstall;
    # returns the load errors, already reported.  /dev.import and /dev.use
    # call it after writing; only the engine knows the global root, so it
    # is forwarded rather than reimplemented in the handler.
    reload_devices: Callable | None = None
    # reload_plugins() -> list[dict] | None: load every folder plugin again
    # (ReplEngine.reload_plugins) and return the plugin rows, each with what
    # changed (load_report.reload_rows);
    # None under TERMAPY_TRUSTED_PLUGINS_ONLY, which reads no folder.
    # /plugin.reload calls it: only the engine holds the registry.
    reload_plugins: Callable | None = None
    # library_layers() -> [(folder, label)]: the device libraries, global
    # then per-config (devices.library_layers), for the same reason as
    # reload_devices -- only the engine knows the global root, and a
    # handler resolving it itself would read the real termapy_cfg/ from
    # under a test that deliberately overrode it.
    library_layers: Callable | None = None
    # load_report() -> list[dict]: the rows the last config load reported
    # (termapy.load_report), what /cfg.loaded shows.  The engine owns
    # them; a hand-built context has none.
    load_report: Callable = lambda: []

    # Bare REPL dispatch through the plugin pipeline (capability gates,
    # flag parsing) WITHOUT ctx.dispatch's serial-output sugar.  A handler
    # that runs another command uses this -- dispatch_full would misread
    # the un-prefixed target as a serial send.  A failure comes
    # back unprinted: return the result as your answer and dispatch's
    # exit prints it once (registry ``failure-reported-once``).
    dispatch: Callable = lambda _line: None

    # read_state(name) -> CmdResult: run a state command bare for its answer,
    # nothing printed, its view kept (Command.state).  /help reads it for
    # CURRENT STATE.  None on a bare test fake: the page leaves the section off.
    read_state: Callable | None = None

    # dispatch_to(line, write) -> CmdResult: run a command line as if typed,
    # each line it prints handed to write (/cap.out's door).  None on a bare
    # test fake.
    dispatch_to: Callable | None = None

    # capture(line) -> (CmdResult, str): run a termapy line for $(X) <- line,
    # and the text the variable keeps (registry capture-reads-the-flag).
    # None on a bare test fake.
    capture: Callable | None = None

    # apply_cfg(key, value): set a config key for the session, no dialog.  A
    # port setting goes to the open port too, so it raises ValueError or
    # OSError, changing nothing, when the port refuses the value.
    apply_cfg: Callable = lambda key, val: None
    in_script: Callable = lambda: False
    # in_sequence() -> bool: a script or a paste runs, so a command that
    # would clear the shared stop as the outermost operation must not.
    in_sequence: Callable = lambda: False
    # effective_capabilities() -> CapabilitySet: the engine's "what can a
    # command do RIGHT NOW" answer -- ctx.capabilities plus the dynamic
    # fields (config_loaded while a config is loaded, serial_connected
    # while a port is open, block_until inside a script).  The same set
    # the dispatch gate checks; /help reads it so
    # REQUIRED CAPABILITIES rows double as live status.  None on a bare
    # test fake -> callers fall back to the static ctx.capabilities.
    effective_capabilities: Callable | None = None
    # The engine's script stop: set() ends the running script or paste at its
    # next line.  A command that waits takes it from plugins.waiting.claim_stop.
    script_stop_event: threading.Event = field(default_factory=threading.Event)
    # add_post_dispatch_observer(cb) -> remove: cb(line, result) fires after
    # every outermost dispatch until remove() is called.
    add_post_dispatch_observer: Callable[..., Callable[[], None]] = lambda cb: lambda: None
    # typed_lines() -> list[TypedLine]: the active config's lines typed at
    # the prompt, oldest first (/run.last).  The host marks the read: a
    # typed line that read them is not kept, so a replay never replays
    # itself.  [] where nothing is typed (MCP).
    typed_lines: Callable = lambda: []
    # take_lines(until) -> (lines, matched): remove and return the device
    # lines received so far, through the first matching the regex ``until``
    # (ReplEngine.take_recent_lines), to collect a reply as it arrives.
    # ``None`` takes them all.
    take_lines: Callable = lambda until=None: ([], False)

    # Raw pyserial handle (serial.Serial | None), for what needs pyserial's
    # own API -- DTR/RTS/CTS/DSR, break, byte-size/parity/stop-bits,
    # in_waiting.  Kept off ctx.serial so that handle has no pyserial in it;
    # port_control is the seam that actually drives this one.
    port: Callable = lambda: None  # -> serial.Serial | None

    # ═══ Frontend escape hatch ════════════════════════════════════════
    # Genuinely need Textual or threads, which the plugin layer can't
    # import.  Wired by the host; several are None in CLI/MCP, so the
    # same command adapts per frontend.  These are per-command screens
    # (proto-debug, the pickers, the find bar) -- they stay here rather
    # than on ctx.ui because each is used by exactly one command and is a
    # no-op everywhere else; ctx.ui is the clean general TUI API and
    # shouldn't collect one-off methods.

    # save_session() -> list[SessionChange]: write the settings this session
    # changed into its config file (TerminalHost.save_session_changes), the
    # one save /cfg.save and the TUI's unsaved question share.
    save_session: Callable[[], list] = lambda: []

    # load_config(name): resolve name, disconnect + reconnect; -> CmdResult.
    # Stays here (not on ctx.serial): it's a config-switch orchestration
    # that happens to touch the port, not a serial primitive.
    load_config: Callable = lambda name: None
    # open_scratch_config(port, settings) -> CmdResult | None: with no config
    # loaded, the port's scratch config (TerminalHost.open_scratch_config), made
    # or updated with the settings and loaded with the port still closed;
    # None when the name is no port a scratch session opens.
    open_scratch_config: Callable = lambda port, settings: None
    # run_on_connect(): run on_connect_cmd again, as this frontend runs its
    # connect commands, for a board a /port.reset.* restarted.  Nothing in
    # a one-shot.
    run_on_connect: Callable[[], None] = lambda: None
    # reset_running(kind): a context manager held while /port.reset.<kind>
    # runs.  Its port drop is part of it, not a lost port, and its reopen
    # runs none of the connect commands (TerminalHost._reset_running).
    reset_running: Callable[[str], AbstractContextManager[None]] = lambda kind: nullcontext()
    # unload_config(ask) -> bool: back to the start with no config loaded,
    # nothing of the session held in a config's folder (port, capture,
    # session log, history), so /cfg.rename and /cfg.delete can move or
    # remove the active config.  ``ask`` is the leave question's verb
    # (Rename), "" for none; False when the user cancelled there.
    unload_config: Callable[[str], bool] = lambda ask: False

    # json_layout() -> (indent, highlight): how JSON shows in this frontend
    # (ReplEngine.json_layout), for a command printing a device's reply:
    # json_fmt on a screen, one plain line in a pipe, a file or MCP.
    json_layout: Callable[[], tuple[int, bool]] = lambda: (0, False)

    start_capture: Callable = lambda **kw: None
    # stop_capture() -> CaptureResult | None: the finished capture, None
    # when none was running.  It prints nothing: the caller answers
    # with the result (its ``summary`` is the completion line).
    stop_capture: Callable = lambda: None
    open_proto_debug: Callable = lambda path, script: None  # TUI: ProtoDebugScreen

    # run_script(name, profile=, verbose=, echo=, temporary=) -> CmdResult:
    # find the script ``name`` as /run does and run it.  The answer comes
    # when the script has ended, in every frontend, and fails with the count
    # when a line failed (registry ``run-answers-for-its-lines``).  A
    # ``temporary`` script is deleted when its run ends; one refused is the
    # caller's.
    run_script: Callable[..., CmdResult] = _no_script_runner

    # delay_progress(elapsed_s, total_s, done, label) -> None: how this
    # frontend draws a wait's progress (the TUI's bottom bar or script
    # overlay, the CLI's terminal bar) and where it puts the wait's words
    # (the TUI's ghost text, a CLI line); None where nothing is drawn
    # (MCP).  plugins.waiting owns the wait itself; this is the only
    # per-frontend part of it.
    delay_progress: Callable | None = None

    # set_terminal_title(text) / terminal_title() -> str: the title of the
    # terminal this frontend runs in (the tab in VS Code, Windows Terminal,
    # iTerm).  The host sets it on connect, disconnect and load, /term.title
    # for the session; an empty text asks for the host's own again.  Where
    # there is no terminal (MCP) the host records it and writes nowhere.
    set_terminal_title: Callable[[str], None] = lambda text: None
    terminal_title: Callable[[], str] = lambda: ""

    # session_log_path() -> Path | None: the file THIS frontend writes its
    # session log to (TUI <cfg>.log or log_file, MCP <cfg>.mcp.log), or
    # None where it keeps none (CLI).  The one answer to "which log": every
    # /log.* command, $(CFG.LOG_FILE) and /cfg.info read it (registry
    # session-log-one-owner).  session_log_paths() -> list[Path] is every
    # session log the config has, this frontend's first: what /log.list
    # lists and a /log.show or /log.dump name picks from.
    # stop_session_log() -> bool lets go of the file until
    # start_session_log() -> bool opens it again, each False when the log
    # already was in that state; /log.delete stops it first, since the
    # frontend holds it open.
    session_log_path: Callable = lambda: None
    session_log_paths: Callable = lambda: []
    start_session_log: Callable = lambda: False
    stop_session_log: Callable = lambda: False

    # _edit_file_impl(path) -> None: how THIS frontend opens a project file
    # for editing: the TUI's own editor for a config, .run or .pro file,
    # else the system editor through ctx.fs.open_file.  /edit decides WHICH
    # file, the frontend HOW (review 2026-10-15, D5).  Reached through
    # ``edit_file`` below, which gates it on file_editor.
    _edit_file_impl: Callable = lambda path: None

    # What the edit_file gate asks: the context's CapabilitySet of the moment.
    _capabilities: Callable[[], CapabilitySet] = CapabilitySet

    def edit_file(self, path: Path) -> None:
        """Open a project file for editing, this frontend's way.

        Raises:
            MissingCapability: if the environment doesn't provide
                ``file_editor``.  Declare ``needs=CapabilitySet.FILE_EDITOR``
                (or ``GUI_APPS``, for a file only the system editor opens) on
                your Command to gate dispatch instead.
        """
        if not self._capabilities().file_editor:
            raise MissingCapability(
                "ctx.internal.edit_file requires file_editor capability; "
                "declare needs=CapabilitySet.FILE_EDITOR on your Command"
            )
        self._edit_file_impl(path)

    # folder_changed(folder) -> None: a command just added files to a data
    # folder or removed them (/ss.png, a folder's /<name>.delete).  The TUI
    # refreshes the file counts its folder buttons show; nothing else has
    # any to refresh.
    folder_changed: Callable = lambda folder: None

    xfer_cancel: Any = None  # threading.Event - Escape cancels a transfer

    # _open_picker(name, one of command.PICKERS) -> CmdResult; opens the
    # dialog.  The dispatcher's own, for a bare Command(picker=...).
    _open_picker: Callable | None = None
    # update_find_bar(state dict | None) -> None; /find re-renders the FindBar.
    update_find_bar: Callable | None = None
