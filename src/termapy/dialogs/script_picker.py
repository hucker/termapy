"""Modal dialog: ScriptPicker -- pick a .run script to run or edit, or create one.

A ``FilePicker`` (``dialogs.file_picker``) over ``run/``, its title column
each script's docstring title.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from termapy.dialogs.file_picker import FilePicker, picker_css
from termapy.folders import RUN
from termapy.run_docstring import extract_docstring

if TYPE_CHECKING:
    from pathlib import Path


class ScriptPicker(FilePicker):
    """Modal dialog to pick a script file to run, edit, or create new."""

    CSS = picker_css("ScriptPicker", "script")
    IDS = "script"
    FOLDER = RUN
    HEADING = "Select Run File"
    LIST_TIP = "Run scripts (.run) in this config's run/ folder.  Press Enter to run."
    NEW_TIP = "Create a new .run script."

    def detail(self, path: Path) -> str:
        """The script's docstring title, what ``/run.list`` shows."""
        return extract_docstring(path)[0]
