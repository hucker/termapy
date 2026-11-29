"""Built-in plugin: /plugin folder operations.

Exposes the uniform folder subcommand family -- list, explore,
show, dump, rename, delete -- for the ``plugin/`` directory, so ``/plugin.list``
is the canonical way to see installed plugin files.  The root
``/plugin`` command itself has no handler (invoking bare ``/plugin``
lists its subcommands like any other parent command).

``plugin/`` is not ``generated`` in ``FolderSpec`` -- plugin files
are user-authored and shouldn't be mass-deletable -- so ``.delete``
takes one name and asks first.

The richer "list plugins by source" command is ``/help.plugin``;
this one just lists files on disk.
"""

from __future__ import annotations

from termapy.folder_ops import build_folder_subcommands, edit_command
from termapy.plugins import Command

# ── COMMAND (must be at end of file) ──────────────────────────────────────────
COMMAND = Command(
    group="advanced",
    name="plugin",
    help="Plugin-folder tools: list, explore, show, dump, edit, rename, delete.",
    intro=(
        "Plugins are Python files that add your own commands to termapy. These "
        "commands manage the ones in this config's plugin/ folder."
    ),
    sub_commands={
        "edit": edit_command("plugin"),
        **build_folder_subcommands("plugin"),
    },
)
