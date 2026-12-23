"""Built-in plugin: /plugin folder operations.

Exposes the uniform folder subcommand family -- list, explore,
show, dump, rename, delete -- for the ``plugin/`` directory, so ``/plugin.list``
is the canonical way to see installed plugin files, and ``reload``, which
loads the plugin files again on request.  The root
``/plugin`` command itself has no handler (invoking bare ``/plugin``
lists its subcommands like any other parent command).

``plugin/`` is not ``generated`` in ``FolderSpec`` -- plugin files
are user-authored and shouldn't be mass-deletable -- so ``.delete``
takes one name and asks first.

The richer "list plugins by source" command is ``/help.plugin``;
this one just lists files on disk.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from termapy import load_report
from termapy.folder_ops import build_folder_subcommands, edit_command
from termapy.plugins import CmdResult, Command, UsageError

if TYPE_CHECKING:
    from termapy.plugins import PluginContext


def _handler_reload(ctx: PluginContext, args: str) -> CmdResult:
    """Load every folder plugin again, changed or not, and answer a row per file with what changed.

    The automatic reload loads only after a save and never inside a
    script; this one loads when asked, a script included, so a ``.run``
    test can edit a plugin and try it.  A file that fails to load fails
    the command: the load has printed its ``Plugin error:`` line.

    Args:
        ctx: Plugin context; the engine reloads through ``ctx.internal``.
        args: Must be empty.
    """
    if args.strip():
        raise UsageError()
    reload = ctx.internal.reload_plugins
    if reload is None:
        return CmdResult.fail("Plugin reload needs a session.")
    rows = reload()
    if rows is None:
        ctx.io.result("TERMAPY_TRUSTED_PLUGINS_ONLY is set: no plugin folder is read.")
        return CmdResult.ok(value="")
    failed = [row["file"] for row in rows if row["error"]]
    if failed:
        noun = "Plugin" if len(failed) == 1 else "Plugins"
        return CmdResult.fail(f"{noun} failed to load: {', '.join(failed)}", data=rows)
    return load_report.reload_result(rows)


_RELOAD_HELP = """\
Load every plugin file in the global and this config's plugin/ folders
again, changed or not, and list what each file registered.

termapy already loads a saved plugin before your next line, but never
inside a script, a paste or a running command.  This command loads on
request, a script included, so a .run test can edit a plugin and try it.
Each folder plugin's on_config_load hook runs again, and ctx.ns() keeps
its contents.

CHANGE says what changed since the config loaded or since the last
{prefix}plugin.reload: new, changed or removed.  A new or changed file's
row is green; a removed file is a dim row of its own.  A file that fails
to load fails the command, after its Plugin error line.

  {prefix}plugin.reload          - load the plugins and list them
  {prefix}plugin.reload --json   - the rows as data
"""

# ── COMMAND (must be at end of file) ──────────────────────────────────────────
COMMAND = Command(
    group="files",
    name="plugin",
    help="Plugin-folder tools: list, explore, show, dump, edit, rename, delete, reload.",
    intro=(
        "Plugins are Python files that add your own commands to termapy. These "
        "commands manage the ones in this config's plugin/ folder."
    ),
    sub_commands={
        "edit": edit_command("plugin"),
        **build_folder_subcommands("plugin"),
        "reload": Command(
            help="Load the plugin files again and list each one, with what changed.",
            long_help=_RELOAD_HELP,
            handler=_handler_reload,
        ),
    },
)
