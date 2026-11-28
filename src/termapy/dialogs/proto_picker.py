"""Modal dialog: ProtoPicker -- pick a .pro script to run or edit, or create one.

A ``FilePicker`` (``dialogs.file_picker``) over ``proto/``, its title column
the name each script declares, with a Debug button of its own.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from termapy.dialogs.file_picker import FilePicker, picker_css
from termapy.folders import PROTO
from termapy.protocol import script_name

if TYPE_CHECKING:
    from pathlib import Path


class ProtoPicker(FilePicker):
    """Modal dialog to pick a .pro protocol script to run, edit, or create new."""

    CSS = picker_css("ProtoPicker", "proto")
    IDS = "proto"
    FOLDER = PROTO
    HEADING = "Select Protocol Script"
    NOUN = "protocol script"
    LIST_TIP = "Protocol scripts (.pro) in this config's proto/ folder.  Press Enter to run."
    NEW_TIP = "Create a new protocol script."
    EXTRA = (
        (
            "debug",
            "Debug",
            "warning",
            "Run the selected script with debug tracing (TX/RX bytes shown).",
        ),
    )

    def detail(self, path: Path) -> str:
        """The name the script declares, what the Proto picker has always shown."""
        return script_name(path)
