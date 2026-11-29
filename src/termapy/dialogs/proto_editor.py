"""Modal dialog: ProtoEditor -- the .pro protocol-script editor, with TOML highlighting.

A ``FileEditor`` (``dialogs.file_editor``) over ``proto/``, whose new file
is ``PROTO_TEMPLATE``.
"""

from __future__ import annotations

from termapy.defaults import PROTO_TEMPLATE
from termapy.dialogs.file_editor import FileEditor, editor_css
from termapy.folders import FOLDER_EXTS, PROTO


class ProtoEditor(FileEditor):
    """Modal editor for .pro protocol script files with TOML highlighting."""

    CSS = editor_css("ProtoEditor", "ped")
    IDS = "ped"
    EXT = FOLDER_EXTS[PROTO]
    FOLDER = PROTO
    HIGHLIGHTER = "toml"
    NEW_TITLE = "New Protocol Script"
    NOUN = "protocol script"
    BODY_TIP = "Edit the .pro protocol script (TOML format)."

    def template(self) -> str:
        """``PROTO_TEMPLATE``, as written."""
        return PROTO_TEMPLATE
