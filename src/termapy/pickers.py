"""Modal-picker callbacks for the TUI.

When a Textual modal (config picker, port picker, script picker,
proto picker, quick-setup wizard) dismisses, the result lands in one
of these functions.  Plus ``open_picker`` -- the dispatcher that
opens the matching picker by name (used by ``/cfg``, ``/run``,
``/proto`` with no args, and by external engine callers).

Previously lived as six ``_on_*_picked`` / ``_open_picker`` methods
on ``SerialTerminal``.  Extracted here so ``ls src/termapy/`` shows
"pickers" as a named subsystem.

Each function takes the app as first argument.  ``SerialTerminal``
keeps thin stubs (``self._on_script_picked``, ``self._open_picker``,
...) so existing call sites -- including ``callback=self._on_X``
bound-method references and string-based ``"btn-X": "_show_X"`` dict
lookups -- keep working unchanged.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from termapy.config import (
    ConfigExistsError,
    cfg_path_for_name,
    create_config,
    expand_env_cfg,
    new_config,
    validate_config,
)
from termapy.defaults import cmd_prefix
from termapy.dialogs import (
    ConfirmDialog,
    FilenameDialog,
    ProtoEditor,
    ScriptEditor,
)
from termapy.folders import validate_file_stem
from termapy.plugins import CmdResult

if TYPE_CHECKING:
    from termapy.app import SerialTerminal

# How long a picker's notice stays: long enough to read an OS error.
_NOTICE_S = 15


def on_config_result(app: SerialTerminal, result: tuple | None) -> None:
    """Apply the result of a config-editor dismissal.

    Validates the new cfg, swaps it into the live session via
    ``app._switch_config``, surfaces any warnings as a toast, then
    re-renders the config-info dialog.

    Args:
        app: The SerialTerminal instance.
        result: ``(new_cfg_dict, new_config_path)`` on save, or
            ``None`` if the user canceled.
    """
    if result is None:
        return
    new_cfg, new_path = result
    expand_warnings: list[str] = []
    try:
        expand_env_cfg(new_cfg, expand_warnings)
    except ValueError as e:
        # A templated boolean that reads as garbage: the saved file
        # stands, but the session is not switched onto a cfg that a load
        # would refuse.
        app.notify(f"Config not applied: {e}", severity="error", timeout=_NOTICE_S)
        return
    config_warnings = expand_warnings + validate_config(new_cfg)
    if config_warnings:
        new_cfg["_config_warnings"] = config_warnings
    app._switch_config(new_cfg, new_path, keep_connection=True)
    if config_warnings:
        detail = "\n".join(config_warnings)
        app.notify(detail, severity="warning", timeout=_NOTICE_S)
    app._show_config_info(new_path)


def on_port_picked(app: SerialTerminal, port: str | None) -> None:
    """Update the title-bar port display when the port picker dismisses.

    Args:
        app: The SerialTerminal instance.
        port: The selected port name, or ``None`` if the user canceled.
    """
    if port is None:
        return
    app._update_port(port)


def on_quick_setup(app: SerialTerminal, result: tuple | None) -> None:
    """Apply the QuickSetup wizard result.

    On ``"advanced"`` action, opens the full config editor with the
    wizard's pre-filled values.  Otherwise writes the config to disk,
    switches to it, and optionally auto-connects if a port was set.
    If ``add_icon`` is true, dispatches ``/cfg.icon`` after the cfg
    is loaded.

    Args:
        app: The SerialTerminal instance.
        result: ``(action, name, port, baud, custom_baud, add_icon)``
            tuple where ``action`` is ``"connect"`` or ``"advanced"``.
            ``None`` if the user canceled.
    """
    if result is None or not app.may_edit():
        return
    action, name, port, baud, custom_baud, add_icon = result
    config_path = str(cfg_path_for_name(name))
    cfg = new_config(name, port=port or "", baud=baud, custom_baud=custom_baud)
    if action == "advanced":
        # Advanced users skip the icon checkbox -- they can /cfg.icon after
        # editing.  The editor's Save creates the folder; Cancel leaves nothing.
        app._open_config_editor(config_path, cfg, is_new=True)
        return

    def _write_and_activate(overwrite: bool) -> None:
        # The same writer as termapy --new: folder, .gitignore, the .cfg.
        try:
            create_config(config_path, cfg, overwrite=overwrite)
        except ConfigExistsError as e:
            # Ask before replacing an existing config's .cfg; its other
            # files stay.
            app.push_screen(
                ConfirmDialog(e.question),
                callback=lambda confirmed: (
                    _write_and_activate(overwrite=True) if confirmed else None
                ),
            )
            return
        except (ValueError, RuntimeError, OSError) as e:
            app._status(f"New config failed: {e}", "red")
            return
        app._on_config_result((cfg, config_path))
        if add_icon:
            # Cfg is loaded; ctx.config_path now points at the new file
            # so /cfg.icon picks it up automatically.
            app.ctx.dispatch(f"{app.ctx.prefix}cfg.icon")
        if port:
            app._connect()

    # Loading the new config ends the session's changes: ask first.
    app._ask_unsaved_then("Load", lambda: _write_and_activate(overwrite=False))


def prompt_rename(
    app: SerialTerminal,
    path_str: str,
    command: str,
    then: Callable[[str | None], None] | None = None,
) -> None:
    """Ask for a new name, then dispatch ``/<command>.rename <old> <new>``.

    The rename itself is the command's job (``/run.rename``,
    ``/proto.rename`` -- the shared ``folder_ops`` handler, so CLI and
    MCP callers get the same rules); the dialog only supplies the name.
    The name is checked here too so a bad one is refused before it
    reaches the dispatcher, which splits arguments on whitespace.

    Args:
        app: The SerialTerminal instance.
        path_str: The file to rename.
        command: The owning top-level command (``"run"`` / ``"proto"``).
        then: Called on the main thread once the command has finished, with
            the renamed file's path (the extension is kept); not called when
            the prompt is cancelled or the name is refused.
    """
    old = Path(path_str)

    def _on_name(new_name: str | None) -> None:
        if not new_name or new_name == old.stem:
            return
        reason = validate_file_stem(new_name)
        if reason:
            _refuse(app, reason)
            return
        prefix = cmd_prefix(app.cfg)
        renamed = str(old.with_name(new_name + old.suffix))
        app._dispatch_on_thread(
            f"{prefix}{command}.rename {old.name} {new_name}",
            then=_finish(app, then, renamed, path_str) if then is not None else None,
        )

    app.push_screen(
        FilenameDialog(title=f"Rename {old.name} to:", value=old.stem),
        callback=_on_name,
    )


def _refuse(app: SerialTerminal, reason: str) -> None:
    """Say why a picker's action did not run: in the output, and over the picker, where it is seen."""
    app._status(reason, "red")
    app.notify(reason, severity="error", timeout=_NOTICE_S, markup=False)


def _finish(
    app: SerialTerminal,
    done: Callable[[str | None], None],
    on_success: str | None,
    on_failure: str | None,
) -> Callable[[CmdResult], None]:
    """What a picker runs once its command has finished: a failure shown over it, then its refresh.

    Dispatch prints a failure in the output, which the picker covers; the
    notice repeats it over the picker (2026-12-22, a rename that failed
    unseen).  The refresh highlights the file as it now stands.

    Args:
        app: The SerialTerminal instance.
        done: The picker's refresh, given the file to highlight.
        on_success: The file to highlight when the command succeeded.
        on_failure: The file to highlight when it failed.
    """

    def _then(result: CmdResult) -> None:
        if not result.success:
            app.notify(result.error, severity="error", timeout=_NOTICE_S, markup=False)
        done(on_success if result.success else on_failure)

    return _then


def file_action(
    app: SerialTerminal, command: str, verb: str, path_str: str, done: Callable[[str | None], None]
) -> None:
    """Rename or delete a picker's file with its own command, the picker staying open.

    The button is the command, as everywhere (``/run.rename``,
    ``/proto.delete``, which asks first); ``done`` runs once it has
    finished, so the picker re-lists its folder in place.  The Run and
    Proto pickers call this as their ``FileAction``.

    Args:
        app: The SerialTerminal instance.
        command: The owning top-level command (``"run"`` / ``"proto"``).
        verb: ``"rename"`` or ``"delete"``.
        path_str: The highlighted file.
        done: The picker's refresh, given the file to highlight.
    """
    if verb == "rename":
        prompt_rename(app, path_str, command, then=done)
    elif verb == "delete":
        app._dispatch_on_thread(
            f"{cmd_prefix(app.cfg)}{command}.delete {Path(path_str).name}",
            then=_finish(app, done, None, path_str),
        )


def config_action(
    app: SerialTerminal, verb: str, path_str: str, done: Callable[[str | None], None]
) -> None:
    """Rename or delete a config with ``/cfg.rename`` or ``/cfg.delete``, the Cfg picker staying open.

    ``file_action`` for configs, whose name is the folder's and the file's
    stem: the new name is asked here and checked before it reaches the
    dispatcher, which splits arguments on whitespace; the command does the
    rest, the active config included.

    Args:
        app: The SerialTerminal instance.
        verb: ``"rename"`` or ``"delete"``.
        path_str: The highlighted config's ``.cfg``.
        done: The picker's refresh, given the config to highlight.
    """
    old = Path(path_str)
    prefix = cmd_prefix(app.cfg)
    if verb == "delete":
        app._dispatch_on_thread(
            f"{prefix}cfg.delete {old.stem}", then=_finish(app, done, None, path_str)
        )
        return

    def _on_name(new_name: str | None) -> None:
        if not new_name or new_name == old.stem:
            return
        reason = validate_file_stem(new_name)
        if reason:
            _refuse(app, reason)
            return
        renamed = str(old.parent.parent / new_name / f"{new_name}{old.suffix}")
        app._dispatch_on_thread(
            f"{prefix}cfg.rename {old.stem} {new_name}",
            then=_finish(app, done, renamed, path_str),
        )

    app.push_screen(
        FilenameDialog(title=f"Rename config '{old.stem}' to:", value=old.stem),
        callback=_on_name,
    )


def on_script_picked(app: SerialTerminal, result: tuple | None) -> None:
    """Apply the script-picker result.

    One of: run (``/run`` with the file's path, since a bare name is
    looked for in the working folder first), edit (``/run.edit``), or new
    (opens ScriptEditor).  Rename and Delete do not dismiss the picker:
    they go through ``file_action``.

    Args:
        app: The SerialTerminal instance.
        result: ``(action, ...path)`` where ``action`` is one of
            ``"run"``, ``"new"``, ``"edit"``.  ``None`` if the user canceled.
    """
    if result is None:
        return
    action = result[0]
    if action == "run":
        app._dispatch_quiet(f"{cmd_prefix(app.cfg)}run {result[1]}")
    elif action == "edit":
        app._dispatch_quiet(f"{cmd_prefix(app.cfg)}run.edit {Path(result[1]).name}")
    elif action == "new" and app.may_edit():
        app.push_screen(
            ScriptEditor(app.repl.scripts_dir, prefix=cmd_prefix(app.cfg)),
            callback=app._on_script_saved,
        )


def on_proto_picked(app: SerialTerminal, result: tuple | None) -> None:
    """Handle result from the ProtoPicker dialog: run, debug, new or edit.

    Rename and Delete do not dismiss the picker: they go through
    ``file_action``.

    Args:
        result: Tuple action from picker, or None if canceled.
    """
    if result is None:
        return
    action = result[0]
    if action == "run":
        filename = Path(result[1]).name
        prefix = cmd_prefix(app.cfg)
        app._dispatch_on_thread(f"{prefix}proto.run {filename}")
    elif action == "debug":
        filename = Path(result[1]).name
        prefix = cmd_prefix(app.cfg)
        app._dispatch_on_thread(f"{prefix}proto.debug {filename}")
    elif action == "edit":
        app._dispatch_quiet(f"{cmd_prefix(app.cfg)}proto.edit {Path(result[1]).name}")
    elif action == "new" and app.may_edit():
        app.push_screen(
            ProtoEditor(app.repl.proto_dir),
            callback=app._on_proto_saved,
        )


def open_picker(app: SerialTerminal, name: str) -> CmdResult:
    """Open the picker/dialog for a top-level command name.

    Wired into ``InternalHandle._open_picker`` from ``_register_tui_hooks``;
    the dispatcher calls it for a bare invocation of any command that
    declares ``picker=`` (``/cfg``, ``/run``, ``/proto``, ``/port``, the
    edit/run twins, ``/cfg.load``, and ``/cfg.new`` for the New Config
    wizard), so it behaves like clicking the matching button.  The CLI
    never installs this callback; there the picker's list runs instead
    (``plugins.command.PICKERS``, of which ``name`` is one).
    """
    dispatch = {
        "cfg": app._btn_cfg,
        "run": app._btn_scripts,
        "proto": app._btn_proto,
        "port": app._show_port_picker,
        "setup": app._new_config,
    }
    fn = dispatch.get(name)
    if fn is None:
        return CmdResult.fail(msg=f"Unknown picker: {name}")
    app._on_main(fn)
    # Return which picker was opened so scripts can log.
    return CmdResult.ok(value=name)
