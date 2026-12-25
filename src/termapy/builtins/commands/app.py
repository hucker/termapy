"""Built-in plugin: inspect app-wide state and config.

Termapy has two scopes of configuration: per-project (lives in
``termapy_cfg/<name>/`` and is accessed via ``/cfg``) and **app-wide**
(lives in the OS's standard user data location and is accessed via
``/app``).

Command surface:

- ``/app.list``         list the app folder(s): files and the running sessions
- ``/app.explore``      open the app folder in the OS file manager
- ``/app.state``        print ``state.json``'s path
- ``/app.state.dump``   print ``state.json`` contents to the terminal
- ``/app.state.edit``   open ``state.json`` in the system editor
- ``/app.config``       print ``config.json``'s path
- ``/app.config.dump``  print the app-wide settings: ``config.json`` over the defaults
- ``/app.config.edit``  open ``config.json`` in the system editor
- ``/app.alive``        list the termapys running on this machine
- ``/app.stop``         stop the termapys a target picks, after a yes; bare, list them

There is no bare ``/app`` -- every action is a subcommand.  Both
``state.json`` and ``config.json`` expose ``.edit`` for symmetry,
but ``state.json`` is app-written (PyPI update timestamps, caches);
hand-editing it will usually be silently overwritten or confuse
the update checker.  ``config.json`` is the user's
(``app_dirs.APP_CONFIG_DEFAULTS`` names its settings).

Linux splits state and config into separate XDG directories; on
Windows and macOS they share one folder.  ``/app.explore`` and
``/app.list`` dedupe when the two resolve to the same path.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING

from termapy import breadcrumbs
from termapy.app_dirs import (
    APP_CONFIG_DEFAULTS,
    app_config_dir,
    app_config_file,
    app_state_dir,
    app_state_file,
    load_app_config,
    load_app_state,
    seed_app_config,
)
from termapy.defaults import cfg_value
from termapy.folder_ops import FILE_COLUMNS, file_record
from termapy.folders import CAP, list_entries
from termapy.plugins import CapabilitySet, CmdResult, Column, Command
from termapy.plugins.params import ParamSpec
from termapy.plugins.views import counted

if TYPE_CHECKING:
    from termapy.plugins import PluginContext


# ── Handlers ─────────────────────────────────────────────────────────────────
# A handler's docstring is its developer help: /help.dev <command> prints it
# and developer /search indexes it, so keep it true (registry handler-docstring).


# ── /app.explore ──────────────────────────────────────────────────────────────


def _handler_explore(ctx: PluginContext, args: str) -> CmdResult:
    """Open the app folder in the OS file manager.

    Dedupes when state and config resolve to the same path (Windows
    and macOS put both under one folder; Linux splits them via
    XDG_STATE_HOME vs XDG_CONFIG_HOME).
    """
    paths = {app_state_dir(), app_config_dir()}
    for path in paths:
        path.mkdir(parents=True, exist_ok=True)
        ctx.fs.open_file(path)
    # The folders opened (one on Windows/macOS, two on Linux) are data;
    # how many is the value (registry value-is-scalar).
    folders = sorted(str(path) for path in paths)
    return CmdResult.ok(value=len(folders), data={"folders": folders})


# ── /app.list ─────────────────────────────────────────────────────────────────


_FILE_CELLS = {column.title: column for column in FILE_COLUMNS}


def _entry_size(record: dict) -> str:
    """A file's size, or for the ``running/`` folder the sessions it holds."""
    if "sessions" in record:
        return counted(record["sessions"], "session")
    return _FILE_CELLS["SIZE"].cell(record)


# The /app.list columns: the shared file columns, with NAME running each
# entry's viewer and SIZE counting the sessions in running/.
_LIST_COLUMNS = (
    Column("NAME", lambda record: record["name"], run=lambda record: record["open"]),
    Column("SIZE", _entry_size, right=True),
    _FILE_CELLS["UPDATED"],
)


def _running_record() -> dict | None:
    """The ``running/`` row, its size the live sessions in it; None before any session made it."""
    folder = breadcrumbs.running_dir()
    if not folder.is_dir():
        return None
    return {
        **file_record(folder),
        "name": f"{folder.name}/",
        "bytes": None,
        "folder": str(folder.parent),
        "sessions": len(breadcrumbs.read_running()),
        "open": "app.alive",
    }


def _handler_list(ctx: PluginContext, args: str) -> CmdResult:
    """List the app folder, newest first: NAME, SIZE, UPDATED.

    The files, each record ``file_record`` plus ``folder`` (its folder's
    full path, so a structured consumer learns where the files are on
    every platform) and ``open`` (the command a click on its name runs:
    its ``.dump``, or the folder).  Ahead of them the ``running/`` folder of
    session breadcrumbs, sized by how many sessions run, opening
    ``/app.alive``.  Windows and macOS keep state and config in one
    folder, which is the table's title; Linux splits them (XDG_STATE_HOME
    vs XDG_CONFIG_HOME), and then a FOLDER column shows it.  A folder that
    does not exist yet lists as empty: listing creates nothing.
    """
    viewers = {app_state_file().name: "app.state.dump", app_config_file().name: "app.config.dump"}
    folders = sorted({app_state_dir(), app_config_dir()})
    files = [file for folder in folders for file in list_entries(folder, "*")]
    records = [
        {
            **file_record(file),
            "folder": str(file.parent),
            "open": viewers.get(file.name, "app.explore"),
        }
        for file in files
    ]
    running = _running_record()
    if running is not None:
        records.insert(0, running)
    if len(folders) == 1:
        return CmdResult.table(str(folders[0]), "item", _LIST_COLUMNS, records)
    columns = (*_LIST_COLUMNS, Column("FOLDER", lambda record: record["folder"]))
    return CmdResult.table("app folders", "item", columns, records)


# ── /app.state ────────────────────────────────────────────────────────────────


def _handler_state(ctx: PluginContext, args: str) -> CmdResult:
    """Print the path to ``state.json``."""
    path = str(app_state_file())
    ctx.io.result(path, "dim")
    return CmdResult.ok(value=path)


def _handler_state_dump(ctx: PluginContext, args: str) -> CmdResult:
    """Print ``state.json`` contents as pretty JSON.

    Missing or empty file renders as ``{}``.
    """
    state = load_app_state()
    payload = json.dumps(state, indent=4)
    ctx.io.result(payload, "dim")
    return CmdResult.ok(value=payload)


def _handler_state_edit(ctx: PluginContext, args: str) -> CmdResult:
    """Open ``state.json`` in the system editor.

    Termapy writes state.json itself (PyPI update timestamps,
    caches) so hand-editing is usually a bad idea -- whatever you
    change may get silently overwritten on the next update cycle.
    Exposed for symmetry with ``/app.config.edit`` and for debugging
    purposes only.  Creates the file with an empty object if it
    doesn't exist, so the editor always opens something editable.
    """
    path = app_state_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text("{}\n", encoding="utf-8")
    ctx.fs.open_file(path)
    return CmdResult.ok(value=path)


# ── /app.config ───────────────────────────────────────────────────────────────


def _handler_config(ctx: PluginContext, args: str) -> CmdResult:
    """Print the path to ``config.json``."""
    path = str(app_config_file())
    ctx.io.result(path, "dim")
    return CmdResult.ok(value=path)


def _handler_config_dump(ctx: PluginContext, args: str) -> CmdResult:
    """Print the app-wide settings as JSON: ``config.json``'s, and the default of each it leaves out.

    What is in force, so a machine with no file still shows every setting.
    A file that cannot be read fails with the reason rather than showing
    the defaults, which would be false.
    """
    try:
        settings = {**APP_CONFIG_DEFAULTS, **load_app_config()}
    except (OSError, ValueError) as e:
        return CmdResult.fail(msg=f"config.json error: {e}")
    payload = json.dumps(settings, indent=4)
    ctx.io.result(payload, "dim")
    return CmdResult.ok(value=payload)


def _handler_config_edit(ctx: PluginContext, args: str) -> CmdResult:
    """Open ``config.json`` in the system editor, every setting in it.

    A setting the file lacks is added at its default first, so the editor
    shows what there is to change (``app_dirs.seed_app_config``).
    """
    try:
        path = seed_app_config()
    except OSError as e:
        return CmdResult.fail(msg=f"config.json error: {e}")
    ctx.fs.open_file(path)
    return CmdResult.ok(value=path)


# ── /app.ver ──────────────────────────────────────────────────────────────────


def _dated(version: str, released: str | None) -> str:
    """``v0.85.0 (Dec 2026)``: a version and its release month, when there is one."""
    from termapy.release import release_month

    return f"v{version} ({release_month(released)})" if released else f"v{version}"


def _handler_ver(ctx: PluginContext, args: str) -> CmdResult:
    """Print the installed termapy version and its release month: the line is the value, the bare fields the data."""
    from termapy.release import RELEASE_DATE, VERSION

    ver_str = f"termapy {_dated(VERSION, RELEASE_DATE)}"
    ctx.io.result(ver_str)
    return CmdResult.ok(value=ver_str, data={"version": VERSION, "released": RELEASE_DATE})


def _handler_ver_latest(ctx: PluginContext, args: str) -> CmdResult:
    """Return just the latest termapy version on PyPI (bare data getter).

    Symmetric with ``/app.ver``: that reports the LOCAL installed
    version, this reports the REMOTE PyPI version.  Bypasses the 7-day
    throttle used by the background banner -- the user typed the
    command, they want a fresh answer.
    """
    from termapy.update_check import latest_release

    latest = latest_release()
    if latest is None:
        return CmdResult.fail(msg="Could not get the version from PyPI.")
    ctx.io.result(latest.version)
    return CmdResult.ok(value=latest.version)


def _handler_ver_info(ctx: PluginContext, args: str) -> CmdResult:
    """What ``/app.ver`` says, with the newest release beside it and whether termapy checks for one weekly.

    ``data`` starts with ``/app.ver``'s own fields, so the page is never
    less than the bare command.  PyPI not answering costs its rows alone:
    the rest is known here.  ``outdated`` is None when PyPI gives no
    version to compare.
    """
    from termapy.install_info import upgrade_command
    from termapy.release import RELEASE_DATE, VERSION
    from termapy.update_check import enabled, is_newer, latest_release

    latest = latest_release()
    outdated = is_newer(latest.version, VERSION) if latest is not None else None
    weekly = enabled()
    rows = [
        ("Installed", _dated(VERSION, RELEASE_DATE)),
        ("Latest", _dated(*latest) if latest else "No answer from PyPI"),
    ]
    if outdated is not None:
        rows.append(("Status", "Update available" if outdated else "Up to date"))
    if outdated:
        rows.append(("Upgrade", upgrade_command()))
    rows.append(("Weekly Check", "On" if weekly else "Off"))
    return CmdResult.record(
        {
            "version": VERSION,
            "released": RELEASE_DATE,
            "latest": latest.version if latest else None,
            "latest_released": latest.released if latest else None,
            "outdated": outdated,
            "update_check": weekly,
        },
        rows,
        value=VERSION,
    )


# ── /app.speedtest ────────────────────────────────────────────────────────────

# The /app.speedtest columns: a layer's rate where it times lines, its time
# or its frames per second where it times frames, and the lines the loopback
# lost.
_SPEED_COLUMNS = (
    Column("LAYER", lambda record: record["layer"]),
    Column(
        "LINES/S",
        lambda record: "-" if record["lines_per_s"] is None else f"{record['lines_per_s']:,}",
        right=True,
    ),
    Column(
        "TIME",
        lambda record: (
            f"{record['ms']:.0f} ms" if record["fps"] is None else f"{record['fps']:.0f} fps"
        ),
        right=True,
    ),
    Column(
        "LOST", lambda record: "-" if record["lost"] is None else f"{record['lost']:,}", right=True
    ),
)


def _handler_speedtest(ctx: PluginContext, args: str) -> CmdResult:
    """Time a load of lines through each layer received text passes on its way to the screen.

    ``cpu`` and, with a config loaded, ``log`` run here (``speed_test``);
    the frontend times the rest through ``ctx.ui.speed_layers``, the
    ``port`` loopback among them (``loop://`` unless ``port=`` names an
    adapter), which the TUI takes on through its own receive path.  The
    session's own port is refused: it is a device, and the load would go
    to it.  Under the rows go the machine's facts (``read_machine``), a
    host fact, so only where the frontend has ``host_info``.
    """
    from termapy.plugins.capabilities import refusal_text
    from termapy.port_control import same_port
    from termapy.speed_test import (
        LOOPBACK,
        ROW_ORDER,
        PortTest,
        SpeedTestError,
        cpu_layer,
        log_layer,
        read_machine,
    )

    count = ctx.arg("lines")
    port = ctx.arg("port") or LOOPBACK
    if port != LOOPBACK:
        if same_port(port, cfg_value(ctx.cfg, "serial.port")):
            return CmdResult.fail(
                msg=f"{port} is this config's port: port= names a loopback adapter, "
                "its TX joined to its RX"
            )
        if not ctx.capabilities.device_writes:
            return CmdResult.fail(
                msg=refusal_text("app.speedtest port=", ["device_writes"], ctx.prefix)
            )
    baud = ctx.arg("baud") or cfg_value(ctx.cfg, "serial.baud_rate")
    port_test = PortTest(port, int(baud), cap_folder=ctx.fs.folder(CAP))
    folder = Path(ctx.config_path).parent if ctx.config_path else None
    try:
        layers = [cpu_layer()]
        if folder is not None and folder.is_dir():
            layers.append(log_layer(folder, count))
        layers.extend(ctx.ui.speed_layers(count, port_test))
    except (SpeedTestError, OSError) as e:
        return CmdResult.fail(msg=f"Speed test error: {e}")
    layers.sort(key=lambda layer: ROW_ORDER.index(layer.name))
    records = [layer.record() for layer in layers]
    machine = None
    if ctx.capabilities.host_info:
        sizes = [layer.size for layer in layers if layer.size is not None]
        machine = read_machine(sizes[0] if sizes else None)
    return CmdResult.table(
        f"Speed Test on {port}",
        "layer",
        _SPEED_COLUMNS,
        records,
        data={"machine": None if machine is None else machine.record(), "layers": records},
        notes=() if machine is None else machine.notes(),
    )


_APP_LONG_HELP = """\
Sessions: {prefix}app.alive lists them; {prefix}app.stop others stops every
one but this, {prefix}app.stop all this one too (last, through {prefix}exit).

Files: {prefix}app.state and {prefix}app.config print a path; add .dump to print
the file, .edit to open it.  state.json is written by termapy (update-check
times), so a hand edit is usually overwritten; config.json is yours, and its
update_check turns the weekly check for a new termapy off.  {prefix}app.ver.latest
and {prefix}app.ver.info ask PyPI when you run them."""


# ── /app.alive, /app.stop ─────────────────────────────────────────────────────


def _handler_alive(ctx: PluginContext, args: str) -> CmdResult:
    """List the termapys running on this machine, from their breadcrumbs (``breadcrumbs``).

    The table and the records are ``breadcrumbs``', so ``termapy --alive``
    prints the same one.
    """
    records = [breadcrumbs.session_record(crumb) for crumb in breadcrumbs.read_running()]
    return CmdResult.table(
        breadcrumbs.SESSIONS_TITLE, "session", breadcrumbs.session_columns(), records
    )


def _handler_stop(ctx: PluginContext, args: str) -> CmdResult:
    """Stop the termapys a target picks, after a yes (``breadcrumbs.stop_sessions``).

    Each one is asked to leave the way ``/exit`` makes it leave; one still
    running after the grace period keeps running, and the failure names the
    command that ends it (registry ``stop-asks-first``).  ``others`` is every session but this one (tmux's
    ``kill-session -a``); ``me`` is this session alone, and is ``/exit``, which
    asks only about unsaved settings;
    ``all`` and any target that picks this session include it.  This
    session is never sent a request: it goes last, through ``exit``, so it
    ends its log like any exit.  If another session would
    not stop, this one stays open to show why.  Bare, it stops nothing and
    answers with ``/app.alive``'s list, as bare ``termapy --stop`` does.
    """
    target = ctx.arg("target") or ""
    if not target:
        return ctx.internal.dispatch("app.alive")
    if target.casefold() == "me":
        return ctx.internal.dispatch("exit")
    running = breadcrumbs.read_running()
    picked = breadcrumbs.select(running, target)
    if target.casefold() == "others":
        picked = [crumb for crumb in picked if crumb.pid != os.getpid()]
        if not picked:
            return CmdResult.fail(msg="No other termapy is running.")
    if not picked:
        return CmdResult.fail(
            msg=f"No running termapy matches {target}{breadcrumbs.suggest(running, target)}"
        )
    own = any(crumb.pid == os.getpid() for crumb in picked)
    others = [crumb for crumb in picked if crumb.pid != os.getpid()]
    noun = "session" if len(picked) == 1 else "sessions"
    listing = "; ".join(f"{crumb.pid} ({crumb.summary})" for crumb in others)
    if own:
        listing = f"{listing}; {os.getpid()} (this session)" if listing else "this session"
    if not ctx.ui.confirm(f"Stop {len(picked)} termapy {noun}: {listing}?"):
        return CmdResult.fail(msg="Nothing stopped.")
    breadcrumbs.prune_stale()
    if others:
        asked = "session" if len(others) == 1 else "sessions"
        ctx.io.output(f"Asking {len(others)} termapy {asked} to leave...")
    outcome = breadcrumbs.stop_sessions(others, grace_s=ctx.arg("timeout"))
    for line in outcome.stopped_lines():
        ctx.io.result(line)
    if outcome.refused:
        return CmdResult.fail(msg=" ".join(outcome.refused_lines()))
    if own:
        return ctx.internal.dispatch("exit")
    return CmdResult.ok(
        value=len(outcome.left),
        data=[breadcrumbs.session_record(crumb) for crumb in outcome.left],
    )


_STOP_LONG_HELP = (
    "Stops termapy sessions, after a yes.  Each is asked to leave the way\n"
    "{prefix}exit leaves, restoring its terminal and ending its log.  termapy\n"
    "never ends one itself: one still running when timeout= is up (default\n"
    f"{breadcrumbs.STOP_GRACE_S:g}s) is named with the command that ends it (taskkill, kill).\n"
    "<target> is one of:\n"
    "\n"
    "  others   every session but this one\n"
    "  all      every session, this one last\n"
    "  me       this session alone: the same as {prefix}exit\n"
    f"  serve    every session of that kind: {', '.join(breadcrumbs.SESSION_KINDS)}\n"
    "  22056    the session with that PID ({prefix}app.alive lists them)\n"
    "  COM3     the session holding that port\n"
    "  rig      the sessions on that config (rig* picks several)\n"
    "\n"
    "This session is never sent a request: when a target picks it, it goes last,\n"
    "through {prefix}exit, so it ends its log as any exit does.  Use it\n"
    "for a clean system, say before an update, when a forgotten MCP server\n"
    "still holds a port.  Not over MCP: an agent cannot end your sessions.\n"
    "Bare, it stops nothing and lists the sessions, as {prefix}app.alive does.\n"
    "From the command line: termapy --alive and termapy --stop <target>."
)


# ── COMMAND (must be at end of file) ──────────────────────────────────────────
def _handler_tui(ctx: PluginContext, args: str) -> CmdResult:
    """Switch to the TUI, the frontend's own act (``ctx.ui.switch_ui``); already there, it says so."""
    return ctx.ui.switch_ui("tui")


def _handler_cli(ctx: PluginContext, args: str) -> CmdResult:
    """Switch to the plain-text CLI on this terminal (``ctx.ui.switch_ui``); already there, it says so."""
    return ctx.ui.switch_ui("cli")


def _handler_vt100(ctx: PluginContext, args: str) -> CmdResult:
    """Hand the current device to the VT100 passthrough view (``ctx.ui.switch_ui``); Ctrl-] returns."""
    return ctx.ui.switch_ui("vt100")


COMMAND = Command(
    group="system",
    name="app",
    help="App-wide state, config and running sessions.",
    intro=(
        "What belongs to termapy as a whole rather than to one config: the app folder"
        " and its files, the version, the termapy sessions running on this machine, "
        "and switching this session between the TUI, the CLI and VT100."
    ),
    long_help=_APP_LONG_HELP,
    handler=None,
    sub_commands={
        "tui": Command(
            help="Switch to the TUI; already there, it says so.",
            long_help=(
                "The frontends are peers on one config: the TUI starts on it, loaded "
                "fresh from its file as {prefix}cfg.load loads one, after asking about a "
                "setting not saved, with the port opened again if the config connects at "
                "start.  In the TUI it says it is already there and succeeds, so a script "
                "written for the CLI runs unchanged."
            ),
            handler=_handler_tui,
            needs=CapabilitySet.INTERACTIVE,
        ),
        "cli": Command(
            help="Switch to the plain-text CLI on this terminal; already there, it says so.",
            long_help=(
                "The CLI takes over the terminal the TUI runs in, so a TUI served in a "
                "browser tab cannot offer it.  In the CLI it says it is already there and "
                "succeeds, so a script written for the TUI runs unchanged."
            ),
            handler=_handler_cli,
            # The CLI takes over this terminal; a browser tab has none.
            needs=CapabilitySet(interactive=True, console=True),
        ),
        "vt100": Command(
            help="Switch to VT100 passthrough on the current device (Ctrl-] returns).",
            long_help=(
                "A reversible toggle from the TUI: the current device goes to a passthrough "
                "terminal, and Ctrl-] returns here on the same config.  Only the TUI on a "
                "terminal offers it; {prefix}demo.vt100 opens the widget-tour demo device "
                "the same way."
            ),
            handler=_handler_vt100,
            # Only the TUI on a terminal: the round trip returns here on
            # Ctrl-], and a browser tab has no terminal to pass through.
            needs=CapabilitySet(tui_mode=True, console=True),
        ),
        "alive": Command(
            help="List the termapy sessions running on this machine.",
            long_help=(
                "Every running termapy -- a TUI, a CLI, an MCP server, a web or\n"
                "VT100 session, a --serve port server -- with its mode, config, the\n"
                "ports it has open and its settings, where a server answers and who\n"
                "is on each served port, its version and the program that started\n"
                "it (past python, termapy and uv).  A one-shot (-e,\n"
                "--run) records no "
                "version or starter.  --json adds the paths: config, Python, the\n"
                "folder it started in, its session log, and the port's serial\n"
                "number.  This session is marked (this).  {prefix}app.stop stops them,\n"
                "and in the TUI each other session's stop link runs it for that PID;\n"
                "termapy --alive prints the same list from the command line."
            ),
            handler=_handler_alive,
            shows=True,
            state=True,
            # Other programs on the machine, with their PIDs, configs and
            # ports: an MCP server answers it only under TERMAPY_MCP_HOST_INFO
            # (decision 2026-11-12).
            needs=CapabilitySet(host_info=True),
        ),
        "stop": Command(
            help="Stop termapy sessions: others, all, me, a kind, a PID, a port or a config; bare lists.",
            long_help=_STOP_LONG_HELP,
            handler=_handler_stop,
            params=[
                ParamSpec(
                    "target",
                    "str",
                    positional=True,
                    hint="<target>",
                    help="others, all, me, a kind such as serve, a PID, a port such as COM3, or a config name; none lists",
                ),
                ParamSpec(
                    "timeout",
                    "duration",
                    default=breadcrumbs.STOP_GRACE_S,
                    help="how long to wait for them to leave, e.g. 10s",
                ),
            ],
            needs=CapabilitySet(interactive=True, confirm_dialog=True),
            safety="destructive",
        ),
        "list": Command(
            help="List the app folder: its files and the running sessions, newest first.",
            handler=_handler_list,
            shows=True,
            state=True,
        ),
        "explore": Command(
            help="Open the app folder in the file manager.",
            handler=_handler_explore,
            shows=True,
            needs=CapabilitySet.GUI_APPS,
        ),
        "state": Command(
            help="Print state.json path.",
            intro=(
                "The app-wide state.json, which termapy writes itself, such as when it last "
                "checked PyPI for updates: print its path or contents, or open it in an "
                "editor."
            ),
            long_help=(
                "Bare: print the path.\n"
                "  {prefix}app.state.dump      print state.json contents\n"
                "  {prefix}app.state.edit      open state.json in the system editor"
            ),
            handler=_handler_state,
            sub_commands={
                "dump": Command(
                    help="Print state.json contents to the terminal.",
                    handler=_handler_state_dump,
                    shows=True,
                ),
                "edit": Command(
                    help="Open state.json in the system editor.",
                    handler=_handler_state_edit,
                    needs=CapabilitySet(gui_apps=True, edit_files=True),
                ),
            },
            state=True,
        ),
        "config": Command(
            help="Print config.json path.",
            intro=(
                "The app-wide config.json, shared by every config: print its path or "
                "settings, or open it in an editor."
            ),
            long_help=(
                "Bare: print the path.\n"
                "  {prefix}app.config.dump     print the settings in force\n"
                "  {prefix}app.config.edit     open config.json in the system editor\n"
                "\n"
                'The one setting is update_check: "update_check": false stops the TUI '
                "asking PyPI once a week whether a newer termapy is out.  It takes effect "
                "at the next start."
            ),
            handler=_handler_config,
            sub_commands={
                "dump": Command(
                    help="Print the app-wide settings: config.json's, and the default of any it leaves out.",
                    handler=_handler_config_dump,
                    shows=True,
                ),
                "edit": Command(
                    help="Open config.json in the system editor.",
                    handler=_handler_config_edit,
                    needs=CapabilitySet(gui_apps=True, edit_files=True),
                ),
            },
            state=True,
        ),
        "ver": Command(
            help="Print the installed termapy version and its release month.",
            intro="The termapy version: what is installed, and the newest release on PyPI.",
            handler=_handler_ver,
            sub_commands={
                "latest": Command(
                    help="Print the latest termapy version on PyPI (bare value).",
                    long_help=(
                        "Fetches the latest termapy version from PyPI and "
                        "prints just the version string -- the data-getter "
                        "symmetric to {prefix}app.ver (which reports installed).  "
                        "Set as CmdResult.value so scripts can capture it "
                        "with $(LATEST) <- {prefix}app.ver.latest.\n"
                        "\n"
                        "Asks PyPI each time it is run, also when update_check is off in "
                        "{prefix}app.config: that setting stops only the weekly check.  "
                        "Network failure returns an error.  Times out after 2 seconds.\n"
                        "\n"
                        "{prefix}app.ver.info shows it beside the installed version."
                    ),
                    handler=_handler_ver_latest,
                ),
                "info": Command(
                    help="Print the installed version, the newest one on PyPI, and whether to upgrade.",
                    long_help=(
                        "Everything {prefix}app.ver says, with the newest release on PyPI "
                        "beside it, the upgrade command when it is newer, and whether "
                        "termapy checks weekly (update_check in {prefix}app.config).\n"
                        "\n"
                        "Asks PyPI each time it is run, also when update_check is off: that "
                        "setting stops only the weekly check.  With no answer in 2 seconds "
                        "the rest of the page still prints.\n"
                        "\n"
                        "CmdResult.value is the installed version; {prefix}app.ver.latest "
                        "returns PyPI's."
                    ),
                    handler=_handler_ver_info,
                ),
            },
            state=True,
        ),
        "speedtest": Command(
            help="Time each layer received text passes through, to find where a slow session loses time.",
            long_help=(
                "Times a load of numbered 64-byte lines, 2,000 unless lines= says, "
                "through each part of the path received text takes to the screen, "
                "one row per layer:\n"
                "  cpu       Python arithmetic, the check {prefix}log.fingerprint records\n"
                "  port      the lines out of a loopback and back in through termapy's reader\n"
                "  log       session log appends in the config's folder, a flush per line\n"
                "  rx        the TUI's handling of received lines, one per message (TUI)\n"
                "  pane      the TUI's output pane rendering them, without drawing (TUI)\n"
                "  screen    the frames per second the TUI draws, for 2 seconds (TUI)\n"
                "  terminal  plain text written to the terminal, at most 2 seconds (CLI)\n"
                "\n"
                "The port row uses pyserial's loop:// unless port= names a loopback "
                "adapter, its TX joined to its RX, never this config's port.  The "
                "adapter opens 8N1 at the config's baud rate unless baud= gives one: at "
                "115200, 2,000 lines take 11 seconds on the wire, about 180 lines a "
                "second.  A rate near that means termapy keeps up.  LOST counts the "
                "lines that came back changed or not at all.  In the TUI the lines also "
                "go through its receive path, so the row times the whole system.\n"
                "\n"
                "The log row writes a scratch file and deletes it; with no config loaded "
                "it is left out.  In the TUI a test screen fills, then closes, leaving "
                "the session's pane and log as they were.  On a very slow machine, "
                "lines=200 keeps the test short.  The TUI stays on screen: the screen "
                "row first fills Textual's queue of 30 frames and does not time them, so the frames "
                "it times wait for the terminal.  Textual draws at most 60 a second.\n"
                "\n"
                "Under the rows, three lines name the machine: its OS, CPU, memory, "
                "power mode and GPUs, then termapy, Python, the terminal and the "
                "screen's columns and rows.  --json gives them as machine and the rows "
                "as layers.  Under MCP they show only with TERMAPY_MCP_HOST_INFO=1.  "
                "Run it on a slow machine and on a good one: the layer far behind is "
                "where the time goes."
            ),
            handler=_handler_speedtest,
            cfg={
                "serial.port": "refused as port=: it is a device, not a loopback",
                "serial.baud_rate": "the port row's baud rate unless baud= gives one",
            },
            params=[
                ParamSpec(
                    "port",
                    "str",
                    default="",
                    hint="<port>",
                    help="a loopback adapter (default loop://)",
                ),
                ParamSpec(
                    "baud", "int", default=0, min=0, hint="<rate>", help="the port row's baud rate"
                ),
                ParamSpec(
                    "lines",
                    "int",
                    default=2000,
                    min=1,
                    hint="<count>",
                    help="the lines in the load",
                ),
            ],
        ),
    },
)
