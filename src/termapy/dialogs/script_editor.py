"""Modal dialog: ScriptEditor -- the .run script editor.

A ``FileEditor`` (``dialogs.file_editor``) over ``run/``, whose new file is
``SCRIPT_TEMPLATE`` under the config's REPL prefix.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from termapy.defaults import SCRIPT_TEMPLATE
from termapy.dialogs.file_editor import FileEditor, editor_css
from termapy.folders import FOLDER_EXTS, RUN

if TYPE_CHECKING:
    from pathlib import Path


class ScriptEditor(FileEditor):
    """Modal editor for ``.run`` script files (termapy's scripting language).

    The TextArea colors the file with ``termapy.highlighting``'s ``run``
    lexer: comment lines, ``/cmd`` words, ``$(NAME)`` variables, the ``<-``
    capture, quoted text and numbers; a device line stays plain.  Cosmetic
    only: the files are interpreted by termapy's REPL engine.
    """

    CSS = editor_css("ScriptEditor", "sed")
    IDS = "sed"
    EXT = FOLDER_EXTS[RUN]
    FOLDER = RUN
    HIGHLIGHTER = "run"
    NEW_TITLE = "New Script"
    BODY_TIP = "Edit the .run script body."

    def __init__(self, scripts_dir: Path, path: str | None = None, *, prefix: str) -> None:
        """Edit ``path`` in ``scripts_dir``; a new script's template uses ``prefix``, the config's.

        ``prefix`` has no default, so no caller can give a new script the
        ``/`` template under a config whose prefix is ``!`` (review
        2026-11-26, D6: the Run picker did).
        """
        super().__init__(scripts_dir, path)
        self.prefix = prefix

    def template(self) -> str:
        """``SCRIPT_TEMPLATE`` spelled with the config's prefix."""
        return SCRIPT_TEMPLATE.format(prefix=self.prefix)
