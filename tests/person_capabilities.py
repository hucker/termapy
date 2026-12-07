"""A person's capabilities, the one way a test models one: ``person_capabilities``.

A fixture standing for a person at the TUI or CLI used to list what it
needed (``interactive``, ``manage_files``, ...), so each capability the TUI
and CLI rows gained (decision 2026-12-05) broke the fixtures that had not
heard of it.  This reads the CLI row instead, so a fixture gains a new one
with the row.  The row's cells that come from this machine are pinned off, so
a test answers the same on a desktop, a headless runner and in any shell; a
fixture turns on the ones it needs.
"""

from __future__ import annotations

from dataclasses import replace

from termapy.plugins.capabilities import CapabilitySet, environment_capabilities

# The CLI row's cells this machine decides, not the frontend: the desktop
# (gui_apps, and file_editor, the CLI's being the desktop's editor), the shell
# (os_shell, from TERMAPY_OS_CMD_ENABLED) and the OS (usb_tree).
_MACHINE_CELLS = ("gui_apps", "file_editor", "os_shell", "usb_tree")


def person_capabilities(**cells: bool) -> CapabilitySet:
    """The CLI row with this machine's cells off, then ``cells`` laid over it.

    Args:
        cells: Capability fields to set, a machine cell turned on
            (``gui_apps=True``) or what a test's host has beyond a person at
            the CLI (``screen_capture=True``, ``serial_connected=True``).
    """
    return replace(
        environment_capabilities("CLI"), **{**dict.fromkeys(_MACHINE_CELLS, False), **cells}
    )
