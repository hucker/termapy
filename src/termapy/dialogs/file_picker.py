"""Modal dialog base: FilePicker -- the shape the Run and Proto pickers share.

``ScriptPicker`` and ``ProtoPicker`` were one class written twice (review
2026-11-26, D2): a title row whose path follows the highlight, a list of a
data folder's files newest first with a title column, Run, Edit, New,
Rename, Delete and Cancel.  The shape and the actions live here once; each
picker says its folder, the title column it reads, its words, and any
button of its own (the Proto picker's Debug).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, OptionList, Static

from termapy.config import file_manager_name
from termapy.dialogs._common import (
    _DISMISS_BINDINGS,
    _FILE_PICKER_WIDTH,
    _MODAL_BTN_CSS,
    FileAction,
    FileOptionList,
    PathLink,
    _highlighted_file,
    _option_path,
    _path_link_tooltip,
    _title_row_width,
    box_css,
)
from termapy.folder_ops import list_entries
from termapy.folders import FOLDER_PATTERNS

if TYPE_CHECKING:
    from textual.widgets.button import ButtonVariant


def picker_css(screen: str, ids: str) -> str:
    """The CSS of the file picker class ``screen``, whose widget ids start with ``ids``."""
    return f"""
    {screen} {{ align: center middle; }}
    {screen} Button {{ {_MODAL_BTN_CSS} }}
    #{ids}-dialog {{
        width: {_FILE_PICKER_WIDTH}; max-width: 100%; height: 18;
        border: solid $primary; background: $surface; padding: 1 2;
    }}
    #{ids}-header {{ height: 1; }}
    #{ids}-title {{ width: auto; text-style: bold; }}
    #{ids}-list {{ height: 1fr; }}
    {box_css(f"#{ids}-list")}
    #{ids}-buttons {{ height: 1; align: right middle; }}
    """


class FilePicker(ModalScreen[tuple | None]):
    """A modal picker over one data folder's files; dismisses with an action tuple, or None.

    Run and Enter dismiss with ``("run", path)``, Edit with ``("edit",
    path)``, New with ``("new",)``, an extra button with its own verb;
    Rename and Delete act in place through ``file_action`` and re-list.
    Run, Edit, Rename, Delete and the extras are disabled on an empty
    folder, Edit, Rename and Delete in read-only mode too.

    The title-row path reveals the highlighted file.  With no file it shows
    the folder, which may not exist yet (folders are made on demand and
    pruned empty), so a click hands it to ``explore`` instead: the folder's
    ``.explore`` command, which makes it first.
    """

    BINDINGS = _DISMISS_BINDINGS

    # What each picker says about itself.
    IDS: ClassVar[str] = ""  # the widget ids' prefix
    FOLDER: ClassVar[str] = ""  # the data folder, a FOLDER_PATTERNS key
    HEADING: ClassVar[str] = ""  # the title row's text (Screen.TITLE is the app's)
    NOUN: ClassVar[str] = "script"  # what the tooltips call a file
    LIST_TIP: ClassVar[str] = ""  # the list's tooltip
    NEW_TIP: ClassVar[str] = ""  # the New button's tooltip
    # Buttons of the picker's own after Run: (id part, label, variant, tooltip);
    # each dismisses with (id part, path), and is live when the folder has files.
    EXTRA: ClassVar[tuple[tuple[str, str, ButtonVariant, str], ...]] = ()

    def __init__(
        self,
        folder: Path,
        read_only: bool = False,
        *,
        gui_apps: bool = True,
        opener: Callable[[str], None] | None = None,
        explore: Callable[[], object] | None = None,
        file_action: FileAction | None = None,
        can_create: bool = True,
    ) -> None:
        """Build the picker for the files in ``folder``.

        Args:
            folder: The folder to enumerate (usually the config's data folder).
            read_only: Disable Edit, Rename and Delete.
            gui_apps: Whether this session can show a desktop app the user
                will see (``ctx.capabilities.gui_apps``: SSH- and
                browser-aware).  False leaves the title-row path inert, its
                tooltip naming the override.
            opener: What a click on the path calls: the host's gated
                ``ctx.fs.reveal_file``; ``None`` leaves the path inert.
                Injected so a test can prove the click reaches it without a
                file manager appearing.
            explore: What a click on the path calls while it shows the
                folder (the list is empty): the app dispatching the
                folder's ``.explore``.  ``None`` hands the folder to
                ``opener`` instead.
            file_action: Renames or deletes a file while the picker stays
                open (``FileAction``); ``None`` disables Rename and Delete.
            can_create: Whether New is live: the session may write a file
                a person authors (``ctx.capabilities.edit_files``).
        """
        super().__init__()
        self.folder = folder
        self.read_only = read_only
        self.can_create = can_create
        self.gui_apps = gui_apps
        self._opener = opener
        self._explore = explore
        self._file_action = file_action
        self._can_change = not read_only and file_action is not None

    def detail(self, path: Path) -> str:
        """The title column's text for ``path``."""
        raise NotImplementedError

    def _part_id(self, part: str) -> str:
        """The widget id of ``part`` (``run`` -> ``script-run``)."""
        return f"{self.IDS}-{part}"

    def _files(self) -> list[Path]:
        """The folder's files of its type, newest first; editor backups and notes are not listed."""
        return list_entries(self.folder, FOLDER_PATTERNS[self.FOLDER])

    def _live(self) -> list[tuple[str, bool]]:
        """Each file button and whether it may act on a file at all."""
        return [
            ("run", True),
            *((part, True) for part, _, _, _ in self.EXTRA),
            ("edit", not self.read_only),
            ("rename", self._can_change),
            ("delete", self._can_change),
        ]

    def action_dismiss_modal(self) -> None:
        """Close the modal on Ctrl+Q or Escape."""
        self.dismiss(None)

    def on_mount(self) -> None:
        tips = {
            "list": self.LIST_TIP,
            "run": f"Run the selected {self.NOUN}.",
            **{part: tip for part, _, _, tip in self.EXTRA},
            "edit": f"Open the selected {self.NOUN} in the editor.",
            "new": self.NEW_TIP,
            "rename": f"Rename the selected {self.NOUN}.",
            "delete": "Delete the selected script (asks for confirmation).",
            "cancel": "Close without running or editing.",
        }
        for part, tip in tips.items():
            self.query_one(f"#{self._part_id(part)}").tooltip = tip
        self._show_path(self.query_one(f"#{self._part_id('path')}", PathLink).path)

    def _show_path(self, path: Path) -> None:
        """Point the title-row link at ``path``, its tooltip saying what a click on it does."""
        link = self.query_one(f"#{self._part_id('path')}", PathLink)
        link.set_path(path)
        action = (
            f"Open this folder in {file_manager_name()}, creating it if it does not exist yet."
            if self._explores(path)
            else f"Show this file in {file_manager_name()}."
        )
        link.tooltip = _path_link_tooltip(gui_apps=self.gui_apps, action=action)

    def _explores(self, path: Path) -> bool:
        """Whether a click on ``path`` goes to ``explore``: the link shows the folder, not a file."""
        return self._explore is not None and path == self.folder.resolve()

    def _open_path(self, path: str) -> None:
        """A click on the title-row link: reveal the file, or explore the folder it shows."""
        if self._explore is not None and self._explores(Path(path)):
            self._explore()
        elif self._opener is not None:
            self._opener(path)

    def compose(self) -> ComposeResult:
        files = self._files()
        # Every path the title row can show; the first is shown on open.
        paths = [_option_path(str(file), self.folder) for file in files] or [self.folder.resolve()]
        with Vertical(id=self._part_id("dialog")) as dialog:
            with Horizontal(id=self._part_id("header")):
                yield Static(self.HEADING, id=self._part_id("title"), markup=False)
                # The highlighted file's path; it follows the highlight.
                yield PathLink(
                    paths[0],
                    max(len(str(path)) for path in paths),
                    link_id=self._part_id("path"),
                    opener=(
                        self._open_path
                        if self.gui_apps and (self._opener or self._explore)
                        else None
                    ),
                )
            options = FileOptionList(
                files,
                detail=self.detail,
                detail_header="TITLE",
                id=self._part_id("list"),
            )
            if files:
                options.highlighted = options.first_file
            dialog.styles.width = max(options.dialog_width(), _title_row_width(self.HEADING, paths))
            yield options
            live = dict(self._live())
            empty = not files
            with Horizontal(id=self._part_id("buttons")):
                yield Button("Run", id=self._part_id("run"), variant="success", disabled=empty)
                for part, label, variant, _ in self.EXTRA:
                    yield Button(
                        Text(label), id=self._part_id(part), variant=variant, disabled=empty
                    )
                yield Button(
                    "Edit",
                    id=self._part_id("edit"),
                    variant="primary",
                    disabled=empty or not live["edit"],
                )
                new_button = Button("New", id=self._part_id("new"), disabled=not self.can_create)
                new_button.styles.background = "darkorchid"
                yield new_button
                rename_button = Button(
                    "Rename", id=self._part_id("rename"), disabled=empty or not live["rename"]
                )
                rename_button.styles.background = "darkcyan"
                yield rename_button
                yield Button(
                    "Delete",
                    id=self._part_id("delete"),
                    variant="warning",
                    disabled=empty or not live["delete"],
                )
                yield Button("Cancel", id=self._part_id("cancel"), variant="error")

    def _selected_path(self) -> str | None:
        """The highlighted file's absolute path, or None when the list is empty or nothing is highlighted."""
        return _highlighted_file(self.query_one(f"#{self._part_id('list')}", OptionList))

    def on_option_list_option_highlighted(self, event: OptionList.OptionHighlighted) -> None:
        """Point the title-row path at the highlighted file."""
        if event.option_list.id == self._part_id("list"):
            self._show_path(_option_path(event.option.id, self.folder))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Run, an extra button, Edit and New dismiss with their action; Rename and Delete act in place."""
        event.stop()
        part = (event.button.id or "").removeprefix(f"{self.IDS}-")
        if part == "cancel":
            self.dismiss(None)
        elif part == "new":
            self.dismiss(("new",))
        elif part in ("rename", "delete"):
            self._act(part)
        elif part in ("run", "edit", *(extra for extra, _, _, _ in self.EXTRA)):
            path = self._selected_path()
            if path:
                self.dismiss((part, path))

    def _act(self, verb: str) -> None:
        """Hand the highlighted file to ``file_action``; it calls back to refresh the list."""
        path = self._selected_path()
        if path and self._file_action is not None:
            self._file_action(verb, path, self._refresh)

    def _refresh(self, select: str | None) -> None:
        """Re-list the folder after a rename or delete, keeping the place in the list."""
        # The command ran on a worker; the picker may have closed meanwhile.
        if not self.is_mounted:
            return
        options = self.query_one(f"#{self._part_id('list')}", FileOptionList)
        files = self._files()
        options.refill(files, select)
        for part, live in self._live():
            self.query_one(f"#{self._part_id(part)}", Button).disabled = not files or not live
        self._show_path(_option_path(_highlighted_file(options), self.folder))

    def on_key(self, event: events.Key) -> None:
        """Run the highlighted file when Enter is pressed in the list."""
        if event.key != "enter" or not isinstance(self.focused, OptionList):
            return
        event.prevent_default()
        event.stop()
        path = self._selected_path()
        if path:
            self.dismiss(("run", path))
