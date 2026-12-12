"""Modal dialog base: FileEditor -- the shape the .run and .pro editors share.

``ScriptEditor`` and ``ProtoEditor`` were one class written twice (review
2026-11-26, D6): a text area over a file, a name row, Save, Save As and
Cancel.  The shape, the save rules and their checks live here once; each
editor says its folder's file type, its template, its highlighter and the
words its tooltips use.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static, TextArea

from termapy.dialogs._common import _DISMISS_BINDINGS, _MODAL_BTN_CSS, EditorTextArea, box_css
from termapy.folders import (
    ensure_folder,
    inside,
    new_file_name,
    read_script_text,
    validate_portable_name,
)


def editor_css(screen: str, ids: str) -> str:
    """The CSS of the file editor class ``screen``, whose widget ids start with ``ids``."""
    return f"""
    {screen} {{ align: center middle; }}
    {screen} Button {{ {_MODAL_BTN_CSS} }}
    #{ids}-dialog {{
        width: 90%; height: 90%;
        border: solid $primary; background: $surface; padding: 1 2;
    }}
    #{ids}-title {{ height: 1; text-style: bold; }}
    #{ids}-editor {{ height: 1fr; }}
    {box_css(f"#{ids}-editor")}
    #{ids}-name-row {{ height: 1; }}
    /* The filename fields use Textual's own compact Input variant
       (``compact=True``), which IS ``height: 1; border: none`` plus the
       focus and invalid-state tints, so a one-row input is the same
       control wherever it appears.  Only the width is ours. */
    #{ids}-name {{ width: 1fr; }}
    #{ids}-save-as-row {{ height: 1; display: none; }}
    #{ids}-save-as-row.visible {{ display: block; }}
    #{ids}-save-as-input {{ width: 1fr; }}
    #{ids}-error {{ height: 1; color: $error; display: none; }}
    #{ids}-error.visible {{ display: block; }}
    #{ids}-buttons {{ height: 1; align: right middle; }}
    """


class FileEditor(ModalScreen[str | None]):
    """A modal editor for one file in a data folder; dismisses with the saved path, or None.

    A name is saved in the folder's type (``folders.new_file_name``), must
    be a name every OS can hold (``folders.validate_portable_name``) and
    must land directly in the folder (``folders.inside``): a typed
    ``../../x`` is refused, never written above it, which would also leave
    a confined web session's folder, and so is ``sub/x``, which the picker
    would never list.  A write that fails says why in the error row.
    """

    BINDINGS = _DISMISS_BINDINGS

    # What each editor says about itself.
    IDS: ClassVar[str] = ""  # the widget ids' prefix
    EXT: ClassVar[str] = ""  # the folder's file type, FOLDER_EXTS[<folder>]
    FOLDER: ClassVar[str] = ""  # the folder's name, for a refusal
    HIGHLIGHTER: ClassVar[str] = ""  # the TextArea's language
    NEW_TITLE: ClassVar[str] = ""  # the title of a new file
    NOUN: ClassVar[str] = "script"  # what the tooltips call the file
    BODY_TIP: ClassVar[str] = ""  # the text area's tooltip

    def __init__(self, folder: Path, path: str | None = None) -> None:
        """Edit ``path`` in ``folder``, or a new file from the template when ``path`` is None.

        Raises:
            OSError: ``path`` cannot be read.
            ValueError: It is not UTF-8 text.  Either way there is no editor:
                one over a text it could not read would save that in its place
                (registry ``script-text-one-reader``).
        """
        super().__init__()
        self.folder = folder
        self.edit_path = path
        self._opened_text = read_script_text(Path(path)) if path else None
        self._save_as_mode = False
        self._overwrite_ok = False

    def template(self) -> str:
        """The text a new file starts from."""
        raise NotImplementedError

    def _part_id(self, part: str) -> str:
        """The widget id of ``part`` (``save`` -> ``sed-save``)."""
        return f"{self.IDS}-{part}"

    def action_dismiss_modal(self) -> None:
        """Close the modal on Ctrl+Q or Escape."""
        self.dismiss(None)

    def on_mount(self) -> None:
        self.query_one(f"#{self._part_id('editor')}", TextArea).tooltip = self.BODY_TIP
        self.query_one(
            f"#{self._part_id('name')}", Input
        ).tooltip = (
            f"{self.NOUN.capitalize()} name (the {self.EXT} extension is added automatically)."
        )
        self.query_one(
            f"#{self._part_id('save-as-input')}", Input
        ).tooltip = f"New filename for Save As (without {self.EXT})."
        self.query_one(
            f"#{self._part_id('save')}", Button
        ).tooltip = f"Save the {self.NOUN} to disk and close."
        self.query_one(
            f"#{self._part_id('save-as')}", Button
        ).tooltip = f"Save the {self.NOUN} to a new filename."
        self.query_one(f"#{self._part_id('cancel')}", Button).tooltip = "Discard changes and close."

    def compose(self) -> ComposeResult:
        if self.edit_path:
            name = Path(self.edit_path).stem
            content = self._opened_text or ""
            title = f"Edit: {Path(self.edit_path).name}"
        else:
            name = ""
            content = self.template()
            title = self.NEW_TITLE

        with Vertical(id=self._part_id("dialog")):
            yield Static(title, id=self._part_id("title"), markup=False)
            yield EditorTextArea(
                content,
                highlighter=self.HIGHLIGHTER,
                show_line_numbers=True,
                id=self._part_id("editor"),
            )
            with Horizontal(id=self._part_id("name-row")):
                yield Input(
                    placeholder=f"script name (without {self.EXT})",
                    value=name,
                    id=self._part_id("name"),
                    compact=True,
                )
            with Horizontal(id=self._part_id("save-as-row")):
                yield Input(
                    placeholder=f"new filename (without {self.EXT})",
                    id=self._part_id("save-as-input"),
                    compact=True,
                )
            yield Static("", id=self._part_id("error"), markup=False)
            with Horizontal(id=self._part_id("buttons")):
                yield Button("Save", id=self._part_id("save"), variant="success")
                yield Button("Save As", id=self._part_id("save-as"), variant="primary")
                yield Button("Cancel", id=self._part_id("cancel"), variant="error")

    def _show_error(self, msg: str) -> None:
        """Display ``msg`` in the editor's error row."""
        error = self.query_one(f"#{self._part_id('error')}", Static)
        error.update(msg)
        error.add_class("visible")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Save, Save As and Cancel."""
        event.stop()
        if event.button.id == self._part_id("save"):
            self.save()
        elif event.button.id == self._part_id("save-as"):
            self.save_as()
        elif event.button.id == self._part_id("cancel"):
            self.dismiss(None)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        """Enter in the name row saves; in the Save As row, saves under the new name."""
        event.stop()
        if event.input.id == self._part_id("name"):
            self.save()
        elif event.input.id == self._part_id("save-as-input"):
            self._do_save_as()

    def save(self) -> None:
        """Save under the name row's name, or the Save As name once Save As is open."""
        if self._save_as_mode:
            self._do_save_as()
            return
        name = self.query_one(f"#{self._part_id('name')}", Input).value.strip()
        if not name:
            self._show_error("Enter a script name")
            return
        path = self._target(name)
        if path is not None:
            self._write(path)

    def save_as(self) -> None:
        """Open the Save As row."""
        self._save_as_mode = True
        self._overwrite_ok = False
        self.query_one(f"#{self._part_id('save-as-row')}").add_class("visible")
        self.query_one(f"#{self._part_id('save-as')}").display = False
        self.query_one(f"#{self._part_id('save-as-input')}", Input).focus()

    def _do_save_as(self) -> None:
        name = self.query_one(f"#{self._part_id('save-as-input')}", Input).value.strip()
        if not name:
            self._show_error("Enter a filename")
            return
        path = self._target(name)
        if path is None:
            return
        if path.exists() and not self._overwrite_ok:
            self._show_error(f"{path.name} exists - click Save again to overwrite")
            self._overwrite_ok = True
            return
        self._write(path)

    def _target(self, name: str) -> Path | None:
        """The file ``name`` saves to, or None once the error row says why it cannot."""
        name = new_file_name(name, self.EXT)
        reason = validate_portable_name(Path(name).name)
        if reason is not None:
            self._show_error(reason)
            return None
        landed = inside(self.folder, name)
        if landed is None or landed.parent != Path(self.folder).resolve():
            self._show_error(f"Invalid name: {name} (a file name in {self.FOLDER}/, no folder)")
            return None
        return self.folder / name

    def _write(self, path: Path) -> None:
        """Write the text to ``path`` and close with it, or say why the write failed."""
        content = self.query_one(f"#{self._part_id('editor')}", TextArea).text
        try:
            ensure_folder(self.folder)
            path.write_text(content, encoding="utf-8")
        except OSError as e:
            self._show_error(f"Write error: {e}")
            return
        self.dismiss(str(path))
