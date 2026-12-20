"""Capability model: what a command needs and what a frontend provides, checked before dispatch.

Every command declares *what the environment must provide* for its handler
to run.  That declaration is a ``CapabilitySet`` on the ``Command`` (and
carried through to the registered ``PluginInfo``).  Every execution
environment (REPL prompt, script runner, CLI, TUI) publishes the
capabilities it provides on ``PluginContext.capabilities``.

Dispatch is a simple check: if the command's ``needs`` aren't satisfied
by the context's ``capabilities``, the command fails with a clear message
naming what's missing.  No special cases; commands that can run anywhere
declare an empty ``needs`` (the default).

**This is a fundamental aspect of every command.**  Handlers may not
silently no-op when a capability is missing -- they must either declare
the need (so dispatch gates them) or not use the capability at all.

Why a closed dataclass of booleans rather than a free-form set of strings?

  - Typos fail at import time (``needs=CapabilitySet(bloc_until=True)``
    is an immediate error), not silently at runtime.
  - The fields below are the single source of truth for the vocabulary.
    Grep-friendly: every consumer reads ``caps.block_until`` by name.
  - Extending is cheap: add a field with a default of ``False``, and
    every environment and command stays source-compatible.

Add a capability by:

  1. Add a new field here declared with ``_restricted("<hint>")`` -- the
     hint is what /help prints after "requires" -- and a comment
     explaining *what* it means and *where* it's provided.  Session
     state the user can change adds ``state=`` (the gate's answer) and
     ``attainable=True``.
  2. The environments that provide it set the field to True in their row
     of ``_build_environments`` below, the one table every host reads
     (a per-dispatch one is the script runner's, in ``repl.py``).
  3. Commands that require it set the field in their ``Command.needs``.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field, fields, replace
from typing import ClassVar


class MissingCapability(Exception):
    """Raised when a handle method is invoked without the required capability.

    Handle methods on capability-gated namespaces (e.g. ``ctx.ui.confirm``,
    ``ctx.fs.open_file``) check the host's ``CapabilitySet`` and raise this
    exception if the required flag is not provided.

    The dispatcher's existing capability gate at ``ReplEngine.dispatch_full()``
    catches the common case (a command declared ``needs=CapabilitySet(...)``
    that the environment can't satisfy) before the handler runs.  This
    exception is the backstop: a command that didn't declare the right
    needs but called a gated method anyway.

    Caught at the dispatcher's boundary-exception handler and converted to
    ``CmdResult.fail``, so a misbehaving plugin can't crash the host.
    """


# The one word for a closed port: the dispatch gate's answer (``Disconnected.``),
# the title bar's label beside Connected, the toast and the disconnect line all
# read it here (registry state-messages-one-owner).
DISCONNECTED = "Disconnected"


def _restricted(hint: str, *, state: str | None = None, attainable: bool = False) -> bool:
    """A restrictive capability: off by default, with what /help says it requires.

    Everything termapy says about a capability lives on its field; the
    module tables below (``REQUIREMENT_HINTS``, ``STATE_MESSAGES``,
    ``ATTAINABLE``) are computed from it (registry ``capability-declared-once``).

    Args:
        hint: /help's REQUIRED CAPABILITIES row: a noun phrase completing
            "requires ...", never a sentence, a "when" clause or a bare
            location, and no period.
        state: The dispatch gate's answer when this session state is all a
            command lacks (``No config loaded.``), instead of "not available
            in this environment".
        attainable: Any frontend can reach it during a session (load a
            config, open a port, run a script), so "can this command ever
            run here" (/help AVAILABLE, the MCP catalog) counts it as yes; a
            fixed property of the frontend (a desktop, the TUI itself) is not.
    """
    return field(default=False, metadata={"hint": hint, "state": state, "attainable": attainable})


@dataclass(frozen=True)
class CapabilitySet:
    """Declarative set of environment capabilities.

    Serves two roles with the same shape:

      - ``Command.needs`` -- what a handler requires to run.
      - ``PluginContext.capabilities`` -- what the environment provides.

    A command is allowed to run when::

        command.needs.satisfied_by(ctx.capabilities)

    Fields come in two groups with **different defaults**:

      - **Baseline** (default ``True``): things every execution environment
        that termapy ships is guaranteed to provide (terminal output,
        serial I/O, nested dispatch, config access).  A command declares
        these by leaving them alone; they show up in ``CapabilitySet()``
        automatically.  A hypothetical restricted environment (sand-boxed
        runner, web preview) can flip one ``False`` and dispatch will
        gate every command that depends on it, without any command
        author needing to change declarations.

      - **Restrictive** (default ``False``): things only some environments
        provide (blocking, UI dialogs, screen capture).  A command
        declares a need by setting the field ``True``; an environment
        advertises availability the same way.

    **Adding a capability** is adding a field below with a ``# What:`` /
    ``# Where:`` comment block, declared with ``_restricted`` unless every
    environment provides it.  Choose the default based on whether
    every termapy environment can provide it or not.
    """

    # ── Baseline (default True) ──────────────────────────────────────────
    # Every termapy environment provides these.  Listed explicitly so that
    # (a) readers can see the full contract, and (b) a restricted
    # environment can selectively opt out.

    # What:  ``ctx.write`` / ``ctx.write_markup`` write to a visible sink
    #        (terminal, log, or captured buffer).
    # Where: CLI, TUI, script runner, test harness.
    terminal_output: bool = True

    # What:  ``ctx.serial_write`` / ``ctx.serial_send`` / ``ctx.serial_*``
    #        can talk to the serial engine.  Note: being *connected* to a
    #        port is the ``serial_connected`` capability below -- this one
    #        only says the API is wired up.
    # Where: CLI, TUI, script runner.
    serial_io: bool = True

    # What:  ``ctx.dispatch(cmd)`` routes a command through the full
    #        dispatch pipeline (directives, transforms, REPL/serial).
    # Where: Every environment; scripts nest dispatch heavily.
    dispatch: bool = True

    # What:  ``ctx.cfg``, ``ctx.config_path``, and the data folders
    #        (``ctx.fs.folder``) are populated and readable.
    # Where: Every environment.  Tests sometimes use a synthetic config.
    #        Note: having a config *loaded* is the ``config_loaded``
    #        capability below -- this one only says the fields are
    #        wired up (``config_path`` is ``""`` when none is loaded).
    config_read: bool = True

    # ── Restrictive (default False) ──────────────────────────────────────
    # Only some environments provide these.  Commands opt in by setting
    # ``needs=CapabilitySet(<name>=True)``; environments opt in by
    # setting the same field in their ``ctx.capabilities``.  Each is
    # declared with ``_restricted``, which carries its /help hint.

    # What:  Handler can block the calling thread waiting for serial input
    #        or a user response (e.g. /expect, /confirm).
    # Where: Script runner only.  Blocking at the REPL would freeze the
    #        TUI's event loop; blocking in the CLI event path would hang
    #        stdin echo.  The script runner already executes on a
    #        background worker thread that it's safe to block.
    block_until: bool = _restricted("a thread that may block (.run scripts only)", attainable=True)

    # What:  ``ctx.ui.confirm(message)`` asks Yes/Cancel and returns the
    #        user's answer synchronously.
    # Where: TUI (a dialog) and CLI (a y/n prompt on stdin; a piped run
    #        reads No).  Not MCP.  Implies block_until (the handler stops
    #        until the user answers).
    confirm_dialog: bool = _restricted("a Yes/Cancel prompt (the TUI's dialog, the CLI's y/n)")

    # What:  Can capture the rendered screen (``export_screenshot``,
    #        ``get_screen_text``).  Requires a graphical render surface.
    # Where: TUI only.  CLI renders to a plain terminal; there is no
    #        serialized screen state to capture.
    screen_capture: bool = _restricted("the TUI's render surface (screenshots, screen text)")

    # What:  Running inside the TUI (Textual) rather than the CLI.
    #        Commands that tweak TUI-specific display settings (line
    #        numbers, scrollback rendering, modal dialogs) declare this.
    # Where: TUI only.  Distinct from ``screen_capture`` -- that's about
    #        *reading* the render surface; this is about *using* TUI-only
    #        features at runtime.
    tui_mode: bool = _restricted("the TUI (switch with {prefix}app.tui)")

    # What:  The process runs in a terminal it can hand to another mode:
    #        ``/app.cli`` turns the session into the CLI REPL and ``/app.vt100``
    #        into passthrough, both on that terminal.
    # Where: The TUI on a terminal and the CLI.  NOT a TUI served in a
    #        browser (``--web``): its screen is a web page, with no
    #        terminal to switch to (Textual's ``App.is_web``).  Not MCP.
    console: bool = _restricted("the terminal this process runs in; a browser tab has none")

    # What:  The CLI's own prompt (prompt_toolkit): its Tab completion,
    #        history auto-suggest and help toolbar, which /term.completion
    #        switches.
    # Where: The CLI only.  The TUI's input line completes on its own and
    #        has nothing to switch; MCP has no prompt.
    cli_repl: bool = _restricted("the CLI's prompt (switch with {prefix}app.cli)")

    # What:  A config is loaded: ``ctx.config_path`` names its file, so
    #        the config's folder and the data folders under it are
    #        there to read and write.
    # Where: Dynamic -- evaluated per dispatch from ``ctx.config_path``.
    #        Any environment once a config is loaded; the zero-config
    #        CLI and the TUI's startup picker begin without one.
    #        Commands that work in the config's folder (/run.list,
    #        /cfg.info, /sym.import, ...) declare this need so dispatch
    #        answers "No config loaded." instead of each handler
    #        re-implementing the check.
    config_loaded: bool = _restricted(
        "a loaded config",
        state="No config loaded.",
        attainable=True,
    )

    # What:  A serial port is currently open and transmitting.
    # Where: Dynamic -- evaluated per dispatch by checking
    #        ``ctx.is_connected()``.  Any environment can publish this,
    #        but only when a port is actually open.  Commands that send
    #        bytes (/proto.send, /xfer.xmodem.send, ...) declare this need
    #        so dispatch gives a clear "Disconnected." error instead of
    #        each handler re-implementing the check.
    serial_connected: bool = _restricted(
        "an open serial port",
        state=f"{DISCONNECTED}.",
        attainable=True,
    )

    # What:  The port's settings and control lines reach the device: any
    #        port but a raw ``socket://`` one, which pyserial gives only
    #        bytes (baud, frame, flow control, DTR, RTS and break go
    #        nowhere; CTS, DSR and CD read 1).  ``rfc2217://`` carries them.
    # Where: Dynamic -- evaluated per dispatch from the open port's
    #        scheme, and true while no port is open, so a setting's bare
    #        query still answers the config's value and the gate says "Not
    #        connected." first.  The /port setting and line commands
    #        declare it, so they refuse instead of claiming success
    #        (registry ``socket-port-settings-refused``).
    port_settings: bool = _restricted(
        "a port whose settings and control lines reach the device",
        state="Not available on a socket:// port: it carries bytes, not port settings or lines.",
        attainable=True,
    )

    # What:  The port keeps the timing termapy sends: a port on this
    #        machine, not one across a network (``socket://``,
    #        ``rfc2217://``), where a delay can stretch or vanish on the way.
    # Where: Dynamic -- evaluated per dispatch from the open port's
    #        scheme, and true while no port is open.  A command whose
    #        arguments ask for a timing (``/proto.send``'s inline
    #        ``~Nms`` delays) reads it.
    local_timing: bool = _restricted(
        "a port on this machine, whose timing no network changes",
        state="Not available on a network port: the network changes the timing.",
        attainable=True,
    )

    # What:  A device profile is loaded (``ctx.ns("active_profile")``).
    # Where: Dynamic -- evaluated per dispatch.  Commands that act on the
    #        loaded profile (/profile.save) declare it; the ones that report
    #        on it (/profile.info, /profile.unload) answer either way.
    profile_loaded: bool = _restricted(
        "a loaded device profile",
        state="No profile loaded.",
        attainable=True,
    )

    # What:  A symbol table with entries is loaded (``symbols.get_table``).
    # Where: Dynamic -- evaluated per dispatch.  Commands that look symbols up
    #        (/sym.search) declare it; an address may be a number and need
    #        none, so address parsing checks only for a name.
    symbols_loaded: bool = _restricted(
        "a loaded symbol table",
        state="No symbols loaded.",
        attainable=True,
    )

    # What:  No capture is running, so a new one may start.
    # Where: Dynamic -- evaluated per dispatch.  The commands that start a
    #        capture (/cap.text, .bin, .struct, .hex) declare it, so starting
    #        a second fails with the reason instead of a status line beside a
    #        generic "Capture not started.".
    capture_idle: bool = _restricted(
        "no capture already running",
        state="Capture already active - use {prefix}cap.stop first.",
        attainable=True,
    )

    # What:  No script is running: the command was typed at the prompt (or
    #        clicked), not read from a .run file.  The inverse of block_until.
    # Where: Dynamic -- evaluated per dispatch.  /run.last declares it: it
    #        replays what the user typed, a convenience for the prompt that
    #        no script should depend on.
    script_idle: bool = _restricted(
        "no script running",
        state="Not available in a script.",
        attainable=True,
    )

    # What:  A person at the screen: scrollback to search, a screen to
    #        clear, a session to end or switch, a prompt to replay.  One
    #        reason only; each MCP limit is a capability of its own below
    #        (decision 2026-12-05).
    # Where: TUI, CLI (whether running locally or over SSH).  Not MCP --
    #        an LLM client has no screen.
    interactive: bool = _restricted("a person at the screen (the TUI or the CLI; never MCP)")

    # The MCP limits (decision 2026-12-05).  Each names one thing a person's
    # session may do and an MCP client may not; the TUI and CLI rows grant
    # it, the MCP row withholds it, and no flag widens MCP's row for any but
    # ``env_access`` (registry ``mcp-row-is-the-policy``).

    # What:  Rename or delete a file, or replace one outside the config's
    #        folder (``ctx.fs.guard_file_write``).
    # Where: TUI, CLI.  Not MCP: an agent's mistake there is a person's
    #        lost work (registry mcp-no-file-management).
    manage_files: bool = _restricted("renaming, deleting and replacing files (never under MCP)")

    # What:  Write into ``plugin/`` or ``viz/``, whose Python runs at the
    #        next load (``ctx.fs.guard_code_folder``).
    # Where: TUI, CLI.  Not MCP: code written there would run outside
    #        every other fence (registry mcp-no-code-writes).
    code_folder_writes: bool = _restricted(
        "writes into plugin/ and viz/, whose Python runs at the next load (never under MCP)",
    )

    # What:  Leave a command a person's session runs at connect with no
    #        one asking, or on a reset the person asks for: a config key that
    #        declares it (``on_connect_cmd``, ``reset_hard``) or a config file
    #        written whole (``ctx.fs.guard_file_write``).
    # Where: TUI, CLI.  Not MCP, which has ``mcp_on_connect_cmd`` for its
    #        own sessions (registry mcp-no-auto-run).
    on_connect_commands: bool = _restricted(
        "setting a command a person's session runs at connect or on a reset "
        "(never under MCP, which has mcp_on_connect_cmd)",
    )

    # What:  Change what a person's TUI shows and what its buttons run:
    #        the config keys only the TUI reads (``custom_buttons``, the
    #        title-bar buttons, ``max_lines``), which declare it.
    # Where: TUI, CLI.  Not MCP: it never sees the TUI it would change
    #        (registry cfg-key-needs-declared).
    ui_settings: bool = _restricted(
        "changing the TUI's buttons, title bar and output pane (never under MCP)",
    )

    # What:  Run a shell command (``/os``).
    # Where: TUI, CLI, when ``TERMAPY_OS_CMD_ENABLED`` is set in the shell
    #        termapy starts from; a config cannot grant it, because a hostile
    #        config would grant itself.  Never MCP, whatever the shell says
    #        (registry os-never-under-mcp).
    os_shell: bool = _restricted(
        "a shell for {prefix}os (TERMAPY_OS_CMD_ENABLED=1 at a terminal; never under MCP)",
    )

    # What:  Read the process environment: ``/env`` and ``$(env.NAME)``,
    #        where secrets often live.
    # Where: TUI, CLI.  MCP only when ``TERMAPY_MCP_ENV_ENABLED`` is set.
    env_access: bool = _restricted(
        "the process environment (TERMAPY_MCP_ENV_ENABLED=1 under MCP)",
    )

    # Changing what a session works with, as against using it (decision
    # 2026-12-07).  Every row grants both; the operator takes them away by
    # listing them in TERMAPY_WITHHOLD, so a session can drive the device
    # and run what is there without changing it (registry
    # ``withhold-only-narrows``).

    # What:  Write a file a person authors: a config or its sidecars, or a
    #        file in a data folder ``folders.FOLDERS`` does not mark
    #        ``generated`` (run/, proto/, dev/, sym/, firmware/ ...), and
    #        termapy's own settings.  The output a session makes (captures,
    #        screenshots, logs, received files) needs nothing.
    # Where: every frontend, unless withheld (registry
    #        ``authored-writes-need-edit-files``).
    edit_files: bool = _restricted(
        "writing configs, scripts, protocols and device files",
    )

    # What:  Change the device rather than talk to it: write its memory
    #        (``/mem.write`` and its kin), send it a file (``/xfer.*.send``),
    #        or send a command its profile marks ``destructive``.  Device
    #        text the profile does not know is not gated: termapy cannot
    #        tell what it does.
    # Where: every frontend, unless withheld (registry
    #        ``device-writes-declared``).
    device_writes: bool = _restricted(
        "changing the device: its memory, its files, its destructive commands",
    )

    # What:  Host can launch external desktop apps the user must visually
    #        see -- system editor, file viewer, browser, file explorer.
    #        Distinct from ``interactive`` because an SSH user IS
    #        interactive but has no local display, so calls like
    #        ``webbrowser.open()`` succeed silently while opening on
    #        the remote machine the user can't see.
    # Where: TUI / CLI when running locally on a graphical desktop.
    #        Detected at host startup via env vars; users can override
    #        with ``TERMAPY_GUI=1`` / ``TERMAPY_GUI=0``.  Not MCP.
    gui_apps: bool = _restricted("a local desktop that can open apps the user sees")

    # What:  Can open a project file for editing (``ctx.internal.edit_file``).
    #        The TUI opens its own editors for a config, a .run or a .pro
    #        file, and hands anything else to the system editor; the CLI
    #        has only the system editor.  One /edit command for both
    #        (review 2026-10-15, D5): the frontend decides how to open.
    # Where: TUI always (its editors work over SSH); CLI when ``gui_apps``.
    #        Not MCP.
    file_editor: bool = _restricted("an editor for project files (the TUI's own, or a desktop's)")

    # What:  The frontend keeps a session log of its own
    #        (``ctx.internal.session_log_path``): the TUI's ``<cfg>.log``
    #        (or ``log_file``), the MCP server's ``<cfg>.mcp.log``.  It is
    #        per config, so commands pair it with ``config_loaded``
    #        (``CapabilitySet.SESSION_LOG``).  Replaced five handler checks
    #        that answered "No log file." in the CLI, where /help said the
    #        /log commands were available (2026-10-16).
    # Where: TUI, MCP.  Not the CLI, which keeps none (review 2026-10-15, D3).
    session_log: bool = _restricted(
        "a session log (the TUI's or the MCP server's; the CLI keeps none)",
    )

    # What:  Handler may resolve a caller-supplied path OUTSIDE the
    #        per-config sandbox -- an absolute path or ``..`` traversal
    #        (e.g. ``/cap.text file=<abs>``, ``/profile.save <abs>``,
    #        ``/log.dump`` of a ``log_file`` outside the cfg dir).  When
    #        absent, ``ctx.fs.resolve`` contains names to the folder and
    #        refuses escapes.  Confines an automated peer to the config
    #        sandbox without touching device control.
    # Where: CLI, TUI (the operator IS the caller, on their own machine),
    #        and the TUI served in a browser on this machine (a loopback
    #        address).  Served to the network only when
    #        ``TERMAPY_WEB_FS_UNCONFINED`` is set, MCP only when
    #        ``TERMAPY_MCP_FS_UNCONFINED`` is (registry web-network-confined).
    filesystem_unconfined: bool = _restricted(
        "host-wide file access (TERMAPY_MCP_FS_UNCONFINED=1 under MCP, "
        "TERMAPY_WEB_FS_UNCONFINED=1 for --web on the network)",
    )

    # What:  Handler may describe the host machine beyond the allowed
    #        devices: the whole USB bus (``/port.usb``), the host fingerprint
    #        (OS, hostname, terminal environment) and the other termapy
    #        sessions (``/app.alive``).  The programs holding a port follow
    #        the same flag, through env_flags.port_policy.
    # Where: CLI, TUI.  MCP only when ``TERMAPY_MCP_HOST_INFO`` is set
    #        (decision 2026-11-12).
    host_info: bool = _restricted(
        "a view of the host machine (TERMAPY_MCP_HOST_INFO=1 under MCP)",
    )

    # What:  termapy reads this OS's USB tree: every hub, device and
    #        interface as connected (``/port.usb``).  A fact of the OS, not
    #        of the frontend: Windows has a reader (the registry and
    #        cfgmgr32), Linux has one (sysfs), macOS has none.  Named for
    #        the ability, never for an OS (decision 2026-11-25).
    # Where: every frontend on Windows or Linux, by :func:`detect_usb_tree`;
    #        none on macOS.  Under MCP the tree also needs ``host_info``.
    usb_tree: bool = _restricted("an OS whose USB tree termapy reads (Windows or Linux)")

    # ── Named profiles ──────────────────────────────────────────────────
    # The recurring ``needs=`` declarations, one frozen shared instance
    # each (assigned right after the class; safe because the dataclass is
    # frozen).  Use these for the common cases; spell out an unusual
    # combination inline.  Editors show each docstring on hover.

    SERIAL_CONNECTED: ClassVar[CapabilitySet]
    """Needs an OPEN serial port (``serial_connected=True``).

    The command sends or reads bytes; dispatch answers ``Disconnected.``
    before the handler runs instead of every handler re-checking."""

    PORT_SETTINGS: ClassVar[CapabilitySet]
    """Changes or shows a port setting the device must see (``port_settings=True``).

    Baud, frame and flow control: a bare query answers the config's value
    with no port open, and they refuse only on an open ``socket://`` port,
    which carries none of them."""

    SERIAL_LINES: ClassVar[CapabilitySet]
    """Drives or reads a control line: an open port that carries them.

    ``serial_connected=True, port_settings=True`` -- DTR, RTS, CTS, DSR, RI,
    CD and break.  The gate answers "Disconnected." first, then the
    socket:// refusal."""

    CONFIG_LOADED: ClassVar[CapabilitySet]
    """Needs a LOADED config (``config_loaded=True``).

    The command works in the config's folder (its data folders, sidecars,
    report); dispatch answers ``No config loaded.`` before the handler
    runs instead of every handler re-checking."""

    INTERACTIVE: ClassVar[CapabilitySet]
    """Needs a person at the screen (``interactive=True``).

    Scrollback to search, a screen to clear, a session to end or switch.
    TUI and CLI (local or over SSH) provide it; MCP does not -- an LLM
    client has no screen.  Not an MCP limit: those have capabilities of
    their own (``MANAGE_FILES``, ``os_shell``, ...)."""

    GUI_APPS: ClassVar[CapabilitySet]
    """Can launch desktop apps the user can SEE (``gui_apps=True``).

    System editor, file viewer, browser.  Distinct from INTERACTIVE: an
    SSH user is interactive but has no local display, so a
    ``webbrowser.open()`` would "succeed" invisibly on the remote box.
    Detected at startup; ``TERMAPY_GUI=1/0`` overrides."""

    FILE_EDITOR: ClassVar[CapabilitySet]
    """Can open a project file for editing (``file_editor=True``).

    The TUI's own config and script editors, or a desktop's system
    editor.  The TUI has it over SSH too; the CLI only with a desktop."""

    SESSION_LOG: ClassVar[CapabilitySet]
    """This frontend's session log, which needs a config (``session_log`` + ``config_loaded``).

    The TUI and the MCP server keep one per config; the CLI keeps none,
    so the /log commands are unavailable there."""

    SCREEN_CAPTURE: ClassVar[CapabilitySet]
    """Saves the rendered screen into the loaded config's ``ss/``.

    ``config_loaded=True, screen_capture=True`` -- ``/ss.svg``, ``/ss.png``,
    ``/ss.txt``.  A screenshot needs a graphical render surface (TUI only;
    the CLI has no serialized screen state) and a config whose ``ss/`` it
    is written to: with none, ``ss/`` would be the working folder
    (registry ``writes-in-cfg-folder``), so dispatch answers "No config
    loaded." instead."""

    TUI_MODE: ClassVar[CapabilitySet]
    """Uses TUI-only runtime features (``tui_mode=True``).

    Line numbers, scrollback rendering, modal screens.  Distinct from
    SCREEN_CAPTURE: that reads the render surface, this drives it."""

    BLOCK_UNTIL: ClassVar[CapabilitySet]
    """May block its thread waiting on the device (``block_until=True``).

    Script runner only: it already executes on a background worker that
    is safe to block; blocking at the REPL would freeze the TUI's event
    loop."""

    SERIAL_INTERACTIVE: ClassVar[CapabilitySet]
    """Needs an open port AND a human present (file transfers).

    ``serial_connected=True, interactive=True`` -- a file transfer holds
    the port and needs someone watching the progress."""

    CONFIG_GUI_APPS: ClassVar[CapabilitySet]
    """Opens the loaded config's files in a desktop app the user SEES.

    ``config_loaded=True, gui_apps=True`` -- the ``.explore`` and
    ``.show`` commands: a folder or file of the config, opened in the
    file explorer or the system viewer."""

    CAPTURE_START: ClassVar[CapabilitySet]
    """Starts a capture: needs an open port and no capture already running.

    ``serial_connected=True, capture_idle=True`` -- /cap.text, .bin, .struct
    and .hex.  The gate answers "Disconnected." first, then "Capture already
    active - use /cap.stop first."."""

    MANAGE_FILES: ClassVar[CapabilitySet]
    """Renames or deletes a file of the loaded config: a person's job.

    ``config_loaded=True, manage_files=True`` -- every folder's ``.rename``
    and ``.delete``.  MCP never holds it, so ``confirm=true`` cannot unlock one
    and no nesting form reaches one (registry ``mcp-no-file-management``)."""

    ENV_ACCESS: ClassVar[CapabilitySet]
    """Reads or changes the session's environment snapshot (``env_access=True``).

    The ``/env`` family.  MCP has it only with ``TERMAPY_MCP_ENV_ENABLED``;
    ``$(env.NAME)`` checks the same field."""

    EDIT_FILES: ClassVar[CapabilitySet]
    """Writes a file the loaded config's person authors.

    ``config_loaded=True, edit_files=True`` -- ``/cfg.save``, ``/dev.import``,
    ``/run.record`` and their kin.  A command that makes a config, or edits
    one with none loaded, declares ``edit_files`` alone."""

    DEVICE_WRITES: ClassVar[CapabilitySet]
    """Changes the connected device: its memory, or its state by a reset.

    ``serial_connected=True, device_writes=True`` -- ``/mem.write`` and the
    other ``/mem`` commands that write, and ``/port.reset.soft`` and
    ``/port.reset.hard``."""

    def satisfied_by(self, provided: CapabilitySet) -> bool:
        """True iff every capability set in ``self`` is also set in ``provided``."""
        return all(not getattr(self, f.name) or getattr(provided, f.name) for f in fields(self))

    def missing_from(self, provided: CapabilitySet) -> list[str]:
        """Return field names required by ``self`` that ``provided`` lacks.

        Order matches declaration order above, which is a stable, reviewable
        vocabulary (not alphabetical).
        """
        return [
            f.name for f in fields(self) if getattr(self, f.name) and not getattr(provided, f.name)
        ]

    def union(self, other: CapabilitySet) -> CapabilitySet:
        """Return a new set that has every capability provided by either side.

        Useful when deriving one environment from another, e.g. the script
        runner's capabilities are the REPL's plus ``block_until``.
        """
        return CapabilitySet(
            **{f.name: getattr(self, f.name) or getattr(other, f.name) for f in fields(self)}
        )


# The named profiles declared as ClassVars above.  Assigned here because a
# class body cannot reference the class it is defining.
CapabilitySet.SERIAL_CONNECTED = CapabilitySet(serial_connected=True)
CapabilitySet.PORT_SETTINGS = CapabilitySet(port_settings=True)
CapabilitySet.SERIAL_LINES = CapabilitySet(serial_connected=True, port_settings=True)
CapabilitySet.CONFIG_LOADED = CapabilitySet(config_loaded=True)
CapabilitySet.INTERACTIVE = CapabilitySet(interactive=True)
CapabilitySet.GUI_APPS = CapabilitySet(gui_apps=True)
CapabilitySet.FILE_EDITOR = CapabilitySet(file_editor=True)
CapabilitySet.SESSION_LOG = CapabilitySet(session_log=True, config_loaded=True)
CapabilitySet.SCREEN_CAPTURE = CapabilitySet(config_loaded=True, screen_capture=True)
CapabilitySet.TUI_MODE = CapabilitySet(tui_mode=True)
CapabilitySet.BLOCK_UNTIL = CapabilitySet(block_until=True)
CapabilitySet.SERIAL_INTERACTIVE = CapabilitySet(serial_connected=True, interactive=True)
CapabilitySet.CONFIG_GUI_APPS = CapabilitySet(config_loaded=True, gui_apps=True)
CapabilitySet.CAPTURE_START = CapabilitySet(serial_connected=True, capture_idle=True)
CapabilitySet.MANAGE_FILES = CapabilitySet(config_loaded=True, manage_files=True)
CapabilitySet.ENV_ACCESS = CapabilitySet(env_access=True)
CapabilitySet.EDIT_FILES = CapabilitySet(config_loaded=True, edit_files=True)
CapabilitySet.DEVICE_WRITES = CapabilitySet(serial_connected=True, device_writes=True)


# ── Views of the fields ──────────────────────────────────────────────────────
# Computed from the ``_restricted`` declarations above, the one place each
# fact is written (registry ``capability-declared-once``).  Baseline fields
# carry none of them: every environment provides those, so they would be
# noise in a requirements listing.

# /help's REQUIRED CAPABILITIES rows: one noun phrase per restrictive field,
# completing "requires ...".
REQUIREMENT_HINTS: dict[str, str] = {
    spec.name: spec.metadata["hint"] for spec in fields(CapabilitySet) if "hint" in spec.metadata
}

# The dynamic fields that are session STATE the user can change, not limits
# of the environment.  When they are all a command lacks, dispatch answers
# with the state rather than "requires the ... capability; not available in
# this environment".  Declaration order is the gate's order: with neither, load a
# config first (it may open the port too), so ``config_loaded`` is declared
# before ``serial_connected``.  Registries ``state-answered-by-gate`` and
# ``state-messages-one-owner``.
STATE_MESSAGES: dict[str, str] = {
    spec.name: spec.metadata["state"]
    for spec in fields(CapabilitySet)
    if spec.metadata.get("state")
}

# The fields any frontend can reach during a session: a config (/cfg.load),
# a port (/port.connect), a blocking-safe thread (.run scripts under TUI/CLI;
# the MCP host grants it outright).  The dispatch gate reads them live
# (``ReplEngine._effective_capabilities``); whatever answers "can this
# command EVER run here" -- /help's AVAILABLE row, ``/help --mcp``, the MCP
# catalog -- grants them through ``attainable``.


def requires_text(missing: list[str], prefix: str) -> str:
    """What a refusal says a command needs: ``the gui_apps capability, <hint>`` or ``the a, b capabilities``.

    The one phrasing for the dispatch gate and for an option that checks a
    capability itself (``/cfg.info --display``), so a reader learns what kind
    of thing the name is and, for one capability, what it stands for: the
    field's ``_restricted`` hint with the REPL prefix filled in.

    Args:
        missing: The capability field names, in declaration order.
        prefix: The REPL prefix a hint's ``{prefix}`` becomes.
    """
    if len(missing) == 1:
        name = missing[0]
        hint = REQUIREMENT_HINTS.get(name, "").replace("{prefix}", prefix)
        return f"the {name} capability" + (f", {hint}" if hint else "")
    return f"the {', '.join(missing)} capabilities"


def refusal_text(command: str, missing: list[str], prefix: str) -> str:
    """The gate's whole refusal of ``command``, in one place.

    ``/cfg.show requires the gui_apps capability, a local desktop that can
    open apps the user sees; not available in this environment``.

    Args:
        command: The dotted command name, without its prefix.
        missing: The capability field names it lacks, in declaration order.
        prefix: The REPL prefix, put before the name and into a hint.
    """
    return (
        f"{prefix}{command} requires {requires_text(missing, prefix)}; {unavailable_text(missing)}"
    )


def unavailable_text(missing: list[str]) -> str:
    """Why a session lacks ``missing``: the operator withheld it, or the frontend never has it.

    ``withheld by TERMAPY_WITHHOLD`` when the operator's list names every
    one of them, so the refusal points at the variable rather than at the
    frontend; otherwise ``not available in this environment``.

    Args:
        missing: The capability field names a refusal names.
    """
    from termapy.env_flags import WITHHELD, WITHHOLD_VARIABLE

    if missing and all(name in WITHHELD for name in missing):
        return f"withheld by {WITHHOLD_VARIABLE}"
    return "not available in this environment"


def confined_text() -> str:
    """What a refusal says when a path leaves the config folder and the session may not follow it.

    One sentence for every confinement refusal (``ctx.fs.resolve``,
    ``ctx.fs.guard_external_path``, ``/log.dump``), built from the
    ``filesystem_unconfined`` field's hint so it names the opt-in of every
    confined host (MCP, ``--web`` on the network) and never one host alone
    (registries ``capability-declared-once``, ``web-network-confined``).
    """
    return (
        "This session is confined to the config folder; it lacks "
        f"{REQUIREMENT_HINTS['filesystem_unconfined']}."
    )


def state_message(need: str, prefix: str) -> str:
    """``STATE_MESSAGES[need]`` with the REPL prefix filled in.

    The one reader of a state message that names a command (``capture_idle``
    says "use {prefix}cap.stop first"), so the text follows ``cmd_prefix``
    in every frontend (registry ``state-messages-one-owner``,
    ``prefix-never-hardcoded``).
    """
    return STATE_MESSAGES[need].replace("{prefix}", prefix)


ATTAINABLE: tuple[str, ...] = tuple(
    spec.name for spec in fields(CapabilitySet) if spec.metadata.get("attainable")
)

# The capabilities a frontend's row decides, which TERMAPY_WITHHOLD may name:
# every restrictive field but the session state the gate tracks and what a
# session attains (registry ``withhold-only-narrows``).
ROW_CAPABILITIES: tuple[str, ...] = tuple(
    name for name in REQUIREMENT_HINTS if name not in STATE_MESSAGES and name not in ATTAINABLE
)


def attainable(caps: CapabilitySet) -> CapabilitySet:
    """``caps`` with every dynamic capability granted: what it could EVER do.

    ``replace``, not ``union``: a fresh ``CapabilitySet`` has every baseline
    True, so a union would also re-grant a baseline ``caps`` turned off.
    """
    return replace(caps, **dict.fromkeys(ATTAINABLE, True))


# ─────────────────────────────────────────────────────────────────────────────
# GUI-apps detection + environment capability sets
# ─────────────────────────────────────────────────────────────────────────────


def detect_gui_apps() -> bool:
    """Heuristic: can this process launch external desktop apps the user sees?

    SSH users have an *interactive* session but typically no local desktop --
    ``webbrowser.open()`` and ``os.startfile()`` succeed silently while
    opening on the remote machine.  This detector lets hosts advertise
    ``gui_apps`` correctly so commands like ``/help.open`` and ``/edit``
    are gated when they wouldn't actually be useful.

    Detection order:

      1. ``TERMAPY_GUI`` env override, any boolean token (read once at
         startup by ``env_flags``; a bad value refuses to start).  Escape
         hatch for users whose environment fools the heuristic (mosh,
         tmux-in-SSH, WSLg, X2Go, ...).
      2. SSH session (``SSH_CONNECTION`` or ``SSH_TTY`` set): True only if
         X11 forwarding is also configured (``DISPLAY`` set).
      3. Linux / macOS: True iff ``DISPLAY`` or ``WAYLAND_DISPLAY`` is set.
      4. Windows: True (assume native graphical session).
      5. Unknown platform: False (fail safe).

    The heuristic is best-effort, not authoritative.  Real-world environments
    that fool it are handled by the override.

    Returns:
        True if external desktop apps will likely be visible to the user.
    """
    from termapy import env_flags

    if env_flags.GUI_OVERRIDE is not None:
        return env_flags.GUI_OVERRIDE
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        return bool(os.environ.get("DISPLAY"))
    if sys.platform.startswith("linux") or sys.platform == "darwin":
        return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    if sys.platform == "win32":
        return True
    return False


def detect_usb_tree(platform: str | None = None) -> bool:
    """Whether termapy reads this OS's USB tree: the one answer the ``usb_tree`` capability and the reader share.

    Windows (the registry and cfgmgr32) and Linux (sysfs) have a reader in
    ``termapy.usb_tree``; macOS and the rest have none, so the gate refuses
    ``/port.usb`` there and ``gather_usb_tree`` raises rather than return an
    empty tree, which would read as "no devices".

    Args:
        platform: A ``sys.platform`` value; the running one, read at the
            call, when ``None``.
    """
    system = sys.platform if platform is None else platform
    return system == "win32" or system.startswith("linux")


def _build_environments() -> dict[str, CapabilitySet]:
    """Build each frontend's capability set: what it publishes on ``ctx.capabilities``.

    The one table of "what a frontend provides" (registry
    ``web-is-an-environment``).  A host reads its row through
    :func:`environment_capabilities` when it builds its context; ``/help``'s
    AVAILABLE matrix and ``/help --mcp`` read the same rows through
    ``ENVIRONMENTS``.  Adding a new host (a CI runner, ...) is adding a row
    here and nowhere else.

    ``gui_apps`` is computed once at import time via :func:`detect_gui_apps`.
    Long-running servers don't change desktop state mid-process; users who
    SSH in and out and reload termapy get fresh detection.
    """
    gui = detect_gui_apps()
    usb = detect_usb_tree()
    # MCP host confinement is per-class opt-in from the server's shell;
    # mirror it here so /help AVAILABLE reflects the running policy.
    from termapy.env_flags import (
        GUI_OVERRIDE,
        MCP_ENV_ENABLED,
        MCP_FS_UNCONFINED,
        MCP_HOST_INFO,
        OS_CMD_ENABLED,
        WEB_FS_UNCONFINED,
        WITHHELD,
        web_served_locally,
    )

    # TUI (Textual app) on a terminal: everything an interactive desktop
    # terminal has.  block_until is not here: the script runner provides it
    # per dispatch (ReplEngine._effective_capabilities).
    tui = CapabilitySet(
        interactive=True,
        manage_files=True,
        code_folder_writes=True,
        on_connect_commands=True,
        ui_settings=True,
        os_shell=OS_CMD_ENABLED,
        env_access=True,
        edit_files=True,
        device_writes=True,
        console=True,
        gui_apps=gui,
        file_editor=True,
        session_log=True,
        tui_mode=True,
        screen_capture=True,
        confirm_dialog=True,
        filesystem_unconfined=True,
        host_info=True,
        usb_tree=usb,
    )
    # Whether a --web session's browser is on this machine: served on a
    # loopback address it is, so the viewer is the operator at this desktop;
    # served to the network (or not served at all, as /help's column in any
    # other frontend) it is not.
    local = web_served_locally() is True
    rows = {
        "TUI": tui,
        # The same TUI served in a browser (--web; Textual's App.is_web):
        # the screen is a web page, so there is no terminal to hand to
        # /app.cli or /app.vt100.  Served on this machine the desktop the TUI
        # runs on is the viewer's, so the GUI detection applies and a path
        # may leave the config folder, as at a terminal; served to the
        # network the viewer is a remote browser with no login, so the
        # session is confined to the config folder as MCP is (registry
        # web-network-confined), and only an explicit TERMAPY_GUI=1 or
        # TERMAPY_WEB_FS_UNCONFINED=1 in the server's shell says otherwise.
        "WEB": replace(
            tui,
            console=False,
            gui_apps=gui if local else GUI_OVERRIDE is True,
            filesystem_unconfined=local or WEB_FS_UNCONFINED,
        ),
        # CLI (interactive REPL or --run script): interactive but no Textual UI.
        # Its confirmation is the y/n prompt on stdin; its only file editor
        # is the system's, so it needs the desktop.
        "CLI": CapabilitySet(
            interactive=True,
            manage_files=True,
            code_folder_writes=True,
            on_connect_commands=True,
            ui_settings=True,
            os_shell=OS_CMD_ENABLED,
            env_access=True,
            edit_files=True,
            device_writes=True,
            console=True,
            cli_repl=True,
            gui_apps=gui,
            file_editor=gui,
            confirm_dialog=True,
            filesystem_unconfined=True,
            host_info=True,
            usb_tree=usb,
        ),
        # MCP (stdio server): no human, no display.  Each call runs on a
        # worker the asyncio lock serializes, so /expect may block.  Host
        # access beyond the device is sandboxed unless the operator opts in
        # per-class from the server's shell.  What this row leaves out is the
        # MCP policy (decision 2026-12-05): no person at the screen, and none
        # of the MCP limits but env_access, which its flag grants.  It may
        # change files and the device as a person may, the operator's
        # TERMAPY_WITHHOLD aside.
        "MCP": CapabilitySet(
            block_until=True,
            session_log=True,
            filesystem_unconfined=MCP_FS_UNCONFINED,
            env_access=MCP_ENV_ENABLED,
            edit_files=True,
            device_writes=True,
            host_info=MCP_HOST_INFO,
            usb_tree=usb,
        ),
    }
    # The operator's TERMAPY_WITHHOLD comes off every row, so /help's
    # columns show this process's policy, as the opt-ins above do.
    return {name: withhold(row, WITHHELD) for name, row in rows.items()}


def withhold(caps: CapabilitySet, names: Iterable[str]) -> CapabilitySet:
    """``caps`` without ``names``: TERMAPY_WITHHOLD applied to a row.

    Only ever takes away, so no list can grant what a row withholds
    (registry ``withhold-only-narrows``).  A name ``ROW_CAPABILITIES`` does not
    hold is skipped: the entry point has already refused to start on it
    (``env_flags.startup_error``).

    Args:
        caps: A frontend's row.
        names: Capability field names to turn off.
    """
    return replace(caps, **{name: False for name in names if name in ROW_CAPABILITIES})


# What each frontend publishes: the rows as a host reads them.
BASE_ENVIRONMENTS: dict[str, CapabilitySet] = _build_environments()

# The rows as "can the command EVER run there" readers (/help's AVAILABLE
# row, /help --mcp, the MCP catalog) read them; "is it available RIGHT NOW"
# is the REQUIRED CAPABILITIES section's job (its "(missing)" marker).
# Without the dynamic capabilities every serial command rendered
# "TUI: no  CLI: no  MCP: no" -- statically wrong.
ENVIRONMENTS: dict[str, CapabilitySet] = {
    name: attainable(caps) for name, caps in BASE_ENVIRONMENTS.items()
}


def environment_capabilities(name: str) -> CapabilitySet:
    """The capabilities frontend ``name`` publishes: its row of the one table.

    Every host assigns this to ``ctx.capabilities``, so the set the dispatch
    gate reads, the one the handles' gates ask and the one ``/help``
    describes are the same row (registry ``web-is-an-environment``).  Built when asked, so the row reads the
    environment as it stands when the host is constructed: the same as at
    import in a running termapy (the flags are import-time constants), and
    what a test that sets a flag before building a host relies on.

    Args:
        name: A key of ``BASE_ENVIRONMENTS``: ``"TUI"``, ``"WEB"``, ``"CLI"``
            or ``"MCP"``.
    """
    return _build_environments()[name]


def provided_by(name: str) -> list[str]:
    """The frontends that can ever provide capability ``name``, in ``ENVIRONMENTS`` order.

    A dynamic capability (session state) is every frontend's, since
    ``ENVIRONMENTS`` grants the attainable ones.
    """
    return [env for env, caps in ENVIRONMENTS.items() if getattr(caps, name)]


def hints_lacking(environment: str, versus: str) -> list[str]:
    """The ``/help`` hints of what ``versus`` provides and ``environment`` does not.

    In declaration order, from rows built when asked (as a host's are), so
    the web banner reads the rows as its address makes them: what a browser
    tab lacks that the same TUI on this machine's terminal has.

    Args:
        environment: The row with less, a key of ``BASE_ENVIRONMENTS``.
        versus: The row compared against.
    """
    rows = _build_environments()
    have, lack = rows[versus], rows[environment]
    return [
        hint
        for name, hint in REQUIREMENT_HINTS.items()
        if getattr(have, name) and not getattr(lack, name)
    ]
