"""Shared constants and helpers for the dialog submodules.

Underscore prefix marks this as package-private; consumers go through
``termapy.dialogs`` (the package public API).
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rich.default_styles import DEFAULT_STYLES
from rich.style import Style
from rich.text import Text
from textual import events, on, work
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.dom import NoScreen
from textual.widgets import Button, Input, Label, OptionList, Static, TextArea
from textual.widgets.option_list import Option
from textual.widgets.text_area import Selection, TextAreaTheme

from termapy.folder_ops import file_columns, format_file_header
from termapy.highlighting import highlights

if TYPE_CHECKING:
    from textual.app import ComposeResult
    from textual.widget import Widget

    from termapy.plugins import CmdResult
    from termapy.plugins.views import Piece
    from termapy.port_control import ChipFacts


def still_open(node: Widget) -> bool:
    """Whether ``node``'s dialog is still up, so a result a worker sends may change it.

    A dialog closes in steps.  Its screen leaves the app's screen stack
    first, or the app stops running as it shuts down; only then are its
    widgets removed, one at a time.  A screen's ``is_mounted`` stays True
    through all of it and after (probe, 2026-12-18), so a result checked
    by that alone found widgets gone and raised (the py312 sweep).
    """
    if not node.is_mounted:
        return False
    try:
        screen = node.screen
    except NoScreen:
        return False
    return node.app.is_running and screen in node.app.screen_stack


# The editors' theme, one palette with the output pane: a config reads the same
# in the editor as ``/cfg.show`` prints it.  Every JSON name takes the style
# Rich's console gives that token (``rich.json``), and the rest take Rich's
# repr styles, which the pane prints Python values with.  Read from Rich's
# table, never retyped, so the two cannot drift (registry
# ``editor-highlight-pygments``).  The theme sets only syntax styles, so the
# background, cursor and gutter follow the app theme as Textual's ``css``
# theme does.
EDITOR_THEME = TextAreaTheme(
    name="termapy",
    syntax_styles={
        "json.label": DEFAULT_STYLES["json.key"],
        "toml.type": DEFAULT_STYLES["json.key"],
        "string": DEFAULT_STYLES["json.str"],
        "number": DEFAULT_STYLES["json.number"],
        "float": DEFAULT_STYLES["json.number"],
        "toml.datetime": DEFAULT_STYLES["json.number"],
        "boolean.true": DEFAULT_STYLES["json.bool_true"],
        "boolean.false": DEFAULT_STYLES["json.bool_false"],
        "json.null": DEFAULT_STYLES["json.null"],
        "punctuation.bracket": DEFAULT_STYLES["json.brace"],
        "keyword": DEFAULT_STYLES["json.brace"],
        "function": DEFAULT_STYLES["repr.call"],
        "variable": DEFAULT_STYLES["repr.attrib_name"],
        "comment": Style(dim=True),
    },
)


class EditorTextArea(TextArea):
    """A ``TextArea`` with Ctrl+A as select-all, for termapy's modal editors.

    Textual's ``TextArea`` binds Ctrl+A to ``cursor_line_start`` (an Emacs
    convention) and leaves ``action_select_all`` with no key.  The config,
    script and proto editors are full-screen replace-the-whole-file
    editors, where the familiar "select all, then paste over it" is what a
    user reaches for -- and Textual's ``paste`` already replaces the
    selection, so Ctrl+A then Ctrl+V overwrites the file.  Line-start stays
    on Home (its other default key), so nothing is lost.  Copy / cut /
    paste (Ctrl+C / X / V) are already bound by the base class; this adds
    only the missing select-all.

    Its colors come from Pygments: ``highlighter`` names one of
    ``termapy.highlighting``'s lexers (``json``, ``toml``, ``run``) and the
    per-line highlight map Textual renders from is filled from it, in place
    of the tree-sitter query a ``language`` would need (decision
    2026-11-21).  ``language=`` is never passed (registry
    ``editor-highlight-pygments``).  The theme is ``EDITOR_THEME``, Rich's
    console palette, so the editor and the output pane agree.
    """

    BINDINGS = [Binding("ctrl+a", "select_all", "Select all", show=False)]

    def __init__(self, text: str = "", *, highlighter: str | None = None, **kwargs: Any) -> None:
        # Set before Textual builds the document: that build rebuilds the map.
        self._highlighter = highlighter
        super().__init__(text, **kwargs)
        self.register_theme(EDITOR_THEME)
        self.theme = EDITOR_THEME.name

    def _build_highlight_map(self) -> None:
        """Fill Textual's per-line highlight map from Pygments; Textual calls this on every edit.

        Textual rebuilds the map through this method when the document is set
        and after each edit; without a ``language`` its own would only clear
        it.  The map is ``row -> [(byte start, byte end or None, name)]``.
        """
        self._line_cache.clear()
        self._highlights.clear()
        if self._highlighter is None:
            return
        text = "\n".join(self.document.lines)
        for row, spans in highlights(text, self._highlighter).items():
            self._highlights[row].extend(spans)


# Shared CSS for modal dialog buttons.
_MODAL_BTN_CSS = """
    min-width: 0; width: auto; height: 1; min-height: 1;
    border: none; margin: 0 0 0 1;
"""


def box_css(selector: str, edge: str = "thick") -> str:
    """CSS for a bordered box a dialog holds (a list, an input, an editor): dim at rest, bright with focus.

    A box whose border is the theme color outright outranks Textual's own
    ``:focus`` border, so every box looks focused and none can be told
    apart; this rule keeps the two looks (registry ``dialog-focus-visible``).

    Args:
        selector: The box's CSS selector, ``#picker-list``.
        edge: The border style, ``thick`` or ``tall``.
    """
    return (
        f"{selector} {{ border: {edge} $primary 40%; }} "
        f"{selector}:focus {{ border: {edge} $primary; }}"
    )


# Narrowest width of the three file pickers (script / proto / config).
# Wide enough for ``name  size  age`` plus a trailing detail column that,
# for configs, holds a macOS-length port (``/dev/cu.usbserial-A50285BI @
# 115200``) AND the config's title.  A picker grows past it to show its
# widest row whole (FileOptionList.dialog_width); ``max-width`` in the
# picker CSS keeps it inside the terminal, where the rows truncate instead.
_FILE_PICKER_WIDTH = 104
# Columns the dialog spends around a row: its border 2 + padding 4 + the
# list's thick border 2 + OptionList's own ``padding: 0 1`` 2 + a scrollbar 2.
# (Until 2026-10-13 this was 10, without the list padding, so a row built to
# fill the dialog wrapped even in a wide terminal.)
_FILE_PICKER_CHROME = 12
# What a row may use before layout has measured the list.
_FILE_PICKER_ROW_WIDTH = _FILE_PICKER_WIDTH - _FILE_PICKER_CHROME
_ELLIPSIS = "..."
# Columns the dialog spends around its title row: border 2 + padding 4.
_TITLE_ROW_CHROME = 6
# Room kept between a picker's title and its path when the dialog sizes
# itself to show both (``_title_row_width``).  PathLink's left margin is
# the floor when the terminal caps the width instead.
_TITLE_PATH_GAP = 4


#: How a picker renames or deletes a file and stays open: ``(verb, path, done)``,
#: where ``verb`` is ``"rename"`` or ``"delete"`` and ``done(select)`` runs on the
#: main thread once the command has finished, with the file to highlight.
FileAction = Callable[[str, str, Callable[[str | None], None]], None]


class FileOptionList(OptionList):
    """A file picker's list: a header and one ``name  size  age  detail`` row per file.

    Shared by the script, proto, and config pickers so a file looks the
    same wherever it is picked.  ``files`` should already be in display
    order (the pickers pass ``folders.list_entries``, newest first).
    The name is plain; size, age, and the optional detail are ``dim`` so
    the eye lands on the name and reads the rest on demand.

    Fitting is two steps.  A picker sizes its dialog to ``dialog_width()``,
    wide enough to show every row whole, so a long summary widens the
    dialog rather than being cut.  The CSS caps the dialog at the terminal
    (``max-width: 100%``), so in a narrower terminal the room a row has is
    known only after layout: every resize rebuilds the rows to the measured
    width, truncating the detail with an ellipsis (dropping it when not
    even that fits), and keeps the highlighted row.

    OptionList has no header concept, so the header is a DISABLED first
    option (the port picker does the same): it renders, the cursor skips
    it, and it can never be selected.  Its cells use the same widths as
    the rows.  No header when there are no files.
    """

    def __init__(
        self,
        files: list[Path],
        *,
        detail: Callable[[Path], str] | None = None,
        detail_header: str = "",
        label: Callable[[Path, str], str] | None = None,
        id: str | None = None,
    ) -> None:
        """Build the list and fill it at the pre-layout width.

        Args:
            files: Files in display order.
            detail: Optional per-file trailing text (a script's title,
                a config's port).  Called once per file, here, not on
                every resize.
            detail_header: Header text for the detail column.
            label: Optional ``(path, padded_name) -> str`` override for the
                name column (the config picker shows the stem).
            id: Widget id.
        """
        super().__init__(id=id)
        self._detail = detail
        self._detail_header = detail_header
        self._label = label
        self._row_width = _FILE_PICKER_ROW_WIDTH
        self._load(files)
        self._fill()

    def _load(self, files: list[Path]) -> None:
        """Compute the header and the rows for ``files``."""
        rows = file_columns(files)
        self._header = format_file_header(rows, self._detail_header) if rows else ""
        # (path, name and size/age cells, detail), computed once: a resize
        # only re-truncates the detail.
        self._rows = [
            (
                path,
                Text.assemble(
                    self._label(path, row.name) if self._label else row.name,
                    (f"  {row.size}  {row.age}", "dim"),
                ),
                self._detail(path) if self._detail else "",
            )
            for path, row in zip(files, rows, strict=True)
        ]
        #: Index of the first FILE option (past the header) -- what a picker
        #: highlights, offset by any index it computed over ``files``.
        self.first_file = 1 if files else 0

    def refill(
        self,
        files: list[Path],
        select: str | None = None,
        *,
        detail: Callable[[Path], str] | None = None,
        detail_header: str | None = None,
    ) -> None:
        """Show ``files`` instead, keeping the place: ``select`` if it is listed, else the row the cursor was on.

        A picker that renamed or deleted a file calls this and stays open.
        After a delete the row under the cursor is the next file, so deleting
        several is one press each; after a rename ``select`` is the new name.
        ``detail`` and ``detail_header`` replace the detail column's when a
        picker computes it for the whole list (the config picker's PORT,
        BAUD and TITLE); otherwise the column keeps its own.
        """
        if detail is not None:
            self._detail = detail
        if detail_header is not None:
            self._detail_header = detail_header
        index = self.highlighted
        self._load(files)
        self.clear_options()
        self._fill()
        if not files:
            return
        names = [str(path) for path in files]
        if select in names:
            self.highlighted = self.first_file + names.index(select)
            return
        last = self.first_file + len(files) - 1
        self.highlighted = max(self.first_file, min(index if index is not None else 0, last))

    def dialog_width(self) -> int:
        """The picker width that shows every row whole, never below ``_FILE_PICKER_WIDTH``.

        The picker's CSS ``max-width`` caps it at the terminal; past that
        point the rows truncate on resize.
        """
        widest = max(
            [len(self._header)]
            + [base.cell_len + (len(extra) + 2 if extra else 0) for _, base, extra in self._rows]
        )
        return max(_FILE_PICKER_WIDTH, widest + _FILE_PICKER_CHROME)

    def _fill(self) -> None:
        """Add the header and the file rows at ``self._row_width``."""
        if not self._rows:
            return
        self.add_option(Option(Text(self._header, style="bold"), disabled=True))
        for path, base, extra in self._rows:
            text = base.copy()
            room = self._row_width - text.cell_len - 2
            if extra and room > len(_ELLIPSIS):
                if len(extra) > room:
                    extra = extra[: room - len(_ELLIPSIS)] + _ELLIPSIS
                text.append(f"  {extra}", style="dim")
            self.add_option(Option(text, id=str(path)))

    def on_resize(self, _event: events.Resize) -> None:
        """Rebuild the rows to the width layout gave the list."""
        # content_size includes the vertical scrollbar's gutter; reserve it
        # whether or not the scrollbar shows, so the row count growing past
        # the height never tips a row into wrapping.
        width = self.content_size.width - self.styles.scrollbar_size_vertical
        if width <= 0 or width == self._row_width:
            return
        self._row_width = width
        highlighted = self.highlighted
        self.clear_options()
        self._fill()
        self.highlighted = highlighted


def _highlighted_file(ol: OptionList) -> str | None:
    """The path id of the highlighted option, or ``None``.

    ``None`` covers "list is empty", "nothing highlighted", and the
    disabled header row (which has no id) -- callers treat all three as
    "no-op, don't dismiss".
    """
    if ol.highlighted is None:
        return None
    option_id = ol.get_option_at_index(ol.highlighted).id
    return str(option_id) if option_id is not None else None


# Dismiss bindings shared by all modal dialogs.  Typed as Textual's own
# element type: list is invariant, so an inferred list[tuple[str, str, str]]
# is not a list[BindingType] and every ``BINDINGS =`` site would mismatch.
_DISMISS_BINDINGS: list[BindingType] = [
    ("ctrl+q", "dismiss_modal", "Close"),
    ("escape", "dismiss_modal", "Close"),
]

# Find bindings for an editor dialog that composes a ``FindRow``.  Alt+F is
# the VS Code fallback: its integrated terminal keeps Ctrl+F for its own
# find (help: environment).
_FIND_BINDINGS: list[BindingType] = [
    ("ctrl+f", "find", "Find"),
    ("alt+f", "find", "Find"),
]


def find_occurrences(lines: Sequence[str], needle: str) -> list[tuple[int, int, int]]:
    """``(row, col, length)`` of every occurrence of ``needle`` in ``lines``, in document order.

    Literal and case-insensitive: a config holds ``\\r``, ``$(`` and
    ``[purple]``, which a regex would read as syntax.  Every occurrence on a
    line is listed, non-overlapping (``aa`` in ``aaa`` is one).  An empty
    needle matches nothing.  A line is lowered only when that keeps its
    length, so a column always maps back to the line as shown.
    """
    if not needle:
        return []
    found: list[tuple[int, int, int]] = []
    key = needle.lower()
    for row, line in enumerate(lines):
        haystack = line.lower()
        if len(haystack) != len(line):
            haystack, key_here = line, needle
        else:
            key_here = key
        col = haystack.find(key_here)
        while col != -1:
            found.append((row, col, len(needle)))
            col = haystack.find(key_here, col + len(needle))
    return found


def pick_occurrence(
    matches: Sequence[tuple[int, int, int]],
    anchor: tuple[int, int],
    direction: int,
    *,
    inclusive: bool,
) -> int | None:
    """The index in ``matches`` to show next from ``anchor``, wrapping; ``None`` when there are none.

    Forward (``direction`` 1): the first match starting at or after the
    anchor when ``inclusive`` (typing keeps the match under the cursor as
    the needle grows), strictly after it otherwise (Enter moves on).
    Backward (-1): the last match starting before the anchor.  Past either
    end the search wraps.
    """
    if not matches:
        return None
    starts = [(row, col) for row, col, _ in matches]
    if direction > 0:
        for index, start in enumerate(starts):
            if start >= anchor if inclusive else start > anchor:
                return index
        return 0
    for index in range(len(starts) - 1, -1, -1):
        if starts[index] < anchor:
            return index
    return len(starts) - 1


class FindRow(Horizontal):
    """A find bar for a modal editor: any text, literal, case-insensitive.

    Hidden until ``open()``; the dialog binds ``_FIND_BINDINGS`` and a Find
    button to it.  While its field has focus the row's own bindings are in
    the key chain ahead of the screen's, so Escape closes the bar rather
    than the dialog, and Up / Down step through the matches; Enter steps
    forward through the field's own Submitted.  The current match is the
    editor's selection, centered, so the dialog's selection handler (the
    config editor's help panel) follows it for free.  Textual's TextArea
    has no search of its own (8.2.8), hence the helpers above.
    """

    DEFAULT_CSS = """
    FindRow { height: 1; display: none; }
    FindRow.visible { display: block; }
    FindRow Input { width: 1fr; }
    FindRow Label {
        width: auto; height: 1; content-align: right middle;
        color: $accent; padding: 0 1;
    }
    FindRow Button {
        min-width: 3; width: auto; height: 1; min-height: 1;
        border: none; margin: 0 0 0 1; background: $boost;
    }
    """

    BINDINGS = [
        Binding("escape", "find_close", "Close find", show=False),
        Binding("up", "find_prev", "Previous match", show=False),
        Binding("down", "find_next", "Next match", show=False),
    ]

    def __init__(self, editor: TextArea, *, id: str) -> None:
        """Build the row for ``editor``; ``id`` also prefixes the field's and count's ids."""
        super().__init__(id=id)
        self._editor = editor

    def compose(self) -> ComposeResult:
        """The field, the ``n/m`` count, and the same ▲ ▼ × the output pane's find bar has."""
        yield Input(placeholder="Find", id=f"{self.id}-input", compact=True)
        yield Label("", id=f"{self.id}-count", markup=False)
        yield Button("▲", classes="find-prev", variant="default")
        yield Button("▼", classes="find-next", variant="default")
        yield Button("×", classes="find-close", variant="default")

    def on_mount(self) -> None:
        """Tooltips."""
        self.query_one(Input).tooltip = "Any text, as typed; case does not matter."
        self.query_one(".find-prev", Button).tooltip = "Previous match (Up)"
        self.query_one(".find-next", Button).tooltip = "Next match (Down, Enter)"
        self.query_one(".find-close", Button).tooltip = "Close find (Escape)"

    def open(self) -> None:
        """Show the bar and focus its field; a needle left from last time is searched afresh."""
        self.add_class("visible")
        field = self.query_one(Input)
        field.focus()
        if field.value:
            self._jump(1, inclusive=True)

    def action_find_close(self) -> None:
        """Hide the bar, keep the cursor at the match, and give the editor the focus back."""
        self.remove_class("visible")
        end = self._editor.selection.end
        self._editor.selection = Selection(end, end)
        self._editor.focus()

    def action_find_next(self) -> None:
        """Select the next match, wrapping."""
        self._jump(1, inclusive=False)

    def action_find_prev(self) -> None:
        """Select the previous match, wrapping."""
        self._jump(-1, inclusive=False)

    @on(Input.Changed)
    def _needle_changed(self, event: Input.Changed) -> None:
        """Each keystroke searches again from the match under the cursor."""
        event.stop()
        self._jump(1, inclusive=True)

    @on(Input.Submitted)
    def _needle_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.action_find_next()

    @on(Button.Pressed, ".find-prev")
    def _prev_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_find_prev()

    @on(Button.Pressed, ".find-next")
    def _next_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_find_next()

    @on(Button.Pressed, ".find-close")
    def _close_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_find_close()

    def _jump(self, direction: int, *, inclusive: bool) -> None:
        """Select the match ``pick_occurrence`` chooses and show the count."""
        needle = self.query_one(Input).value
        count = self.query_one(Label)
        editor = self._editor
        if not needle:
            count.update("")
            return
        matches = find_occurrences(editor.document.lines, needle)
        # The selection's two ends in document order: a drag upward puts
        # the cursor first.
        anchor = min(editor.selection.start, editor.selection.end)
        index = pick_occurrence(matches, anchor, direction, inclusive=inclusive)
        if index is None:
            count.update("0/0")
            return
        row, col, length = matches[index]
        editor.selection = Selection((row, col), (row, col + length))
        editor.scroll_cursor_visible(center=True)
        count.update(f"{index + 1}/{len(matches)}")


NETWORK_PORT_FORM = "A network port is rfc2217://host:port or socket://host:port"


def network_url_problem(text: str) -> str | None:
    """Why ``text`` is not a network port to open, or None when it is ``rfc2217://host:port`` or ``socket://host:port``."""
    from termapy.port_allow import NETWORK_SCHEMES, url_endpoint, url_scheme

    if url_scheme(text) in NETWORK_SCHEMES and url_endpoint(text) is not None:
        return None
    return NETWORK_PORT_FORM


class NetworkPortBox(Vertical):
    """A network port typed by hand, ``rfc2217://`` or ``socket://``, with a Test that asks ``/port.test``.

    Nothing finds a port on another machine, so its URL is typed.  Test runs
    ``test_port`` on a worker (an RFC 2217 open can take seconds) and shows
    the answer under the field; the host's ``test_port`` dispatches
    ``/port.test <url>``, so the port policy and the gate answer as in every
    frontend.  Without ``test_port`` there is no Test button.
    """

    DEFAULT_CSS = """
    NetworkPortBox { height: auto; }
    NetworkPortBox Horizontal { height: auto; align: left middle; }
    NetworkPortBox Input { width: 1fr; }
    NetworkPortBox #net-note { height: 1; padding-left: 1; }
    """

    def __init__(self, test_port: Callable[[str], CmdResult] | None = None, *, id: str) -> None:
        """Build the box; ``test_port`` answers a Test, given the typed URL."""
        super().__init__(id=id)
        self._test_port = test_port

    def compose(self) -> ComposeResult:
        with Horizontal():
            field = Input(placeholder="rfc2217://host:2217  or  socket://host:port", id="net-url")
            field.tooltip = (
                "A port on another machine: rfc2217:// carries the baud rate and "
                "lines, socket:// carries bytes only."
            )
            yield field
            if self._test_port is not None:
                test = Button("Test", id="net-test")
                test.tooltip = (
                    "Open the port and close it again, to see that it opens; nothing is sent. "
                    "An open sets DTR and RTS, which can reset a board at the far end."
                )
                yield test
        yield Static("", id="net-note", markup=False)

    @property
    def url(self) -> str:
        """The URL as typed, trimmed."""
        return self.query_one("#net-url", Input).value.strip()

    def focus_field(self) -> None:
        """Put the cursor in the URL field."""
        self.query_one("#net-url", Input).focus()

    def say(self, text: str, color: str) -> None:
        """Show ``text`` under the field in ``color``; nothing once the box has gone or is going."""
        if still_open(self):
            self.query_one("#net-note", Static).update(Text(text, style=color))

    def checked_url(self) -> str | None:
        """The typed URL when it is a network port, else None after saying what one looks like."""
        problem = network_url_problem(self.url)
        if problem is not None:
            self.say(problem, "red")
            return None
        return self.url

    @on(Button.Pressed, "#net-test")
    def _test(self, event: Button.Pressed) -> None:
        event.stop()
        url = self.checked_url()
        if url is None:
            return
        self.say(f"Testing {url} ...", "yellow")
        self._run_test(url)

    @work(thread=True, exclusive=True, group="net-test")
    def _run_test(self, url: str) -> None:
        """Ask ``test_port`` off the main thread, then show its answer on it."""
        if self._test_port is None:
            return
        result = self._test_port(url)
        if result.success:
            data = result.data if isinstance(result.data, dict) else {}
            open_s = data.get("open_s")
            took = f" ({open_s:.1f} s)" if isinstance(open_s, (int, float)) else ""
            text, color = f"{url} opens{took}.", "green"
        else:
            text, color = result.error, "red"
        try:
            self.app.call_from_thread(self.say, text, color)
        except RuntimeError:
            pass  # the app is shutting down


def _port_facts() -> list[ChipFacts]:
    """The port table's facts: the ports ``/port.list`` lists, each port a local ``--serve`` shares, then the loopback.

    The listed ports come through ``port_control.list_port_facts``, the one
    door every list of ports takes, so a picker row holds the facts a
    ``/port.list`` row does.  Its gather opens no port, which matters here:
    this runs on the Textual main thread, and a probe would freeze the UI
    and, on Windows, pulse DTR on every listed auto-reset board.
    """
    from termapy import port_control

    facts_list = port_control.list_port_facts()
    # A port a termapy --serve on this machine shares, by the URL a client
    # opens (its breadcrumb; nothing is opened to find it).
    facts_list.extend(port_control.served_port_facts())
    # Always offer the pyserial loopback as a selectable virtual port,
    # appended below real hardware.  It echoes writes back -- handy for
    # testing without a device.  Honest facts (no invented VID/PID/SN).
    facts_list.append(port_control.loopback_port_facts())
    return facts_list


def _fill_port_rows(ol: OptionList, facts: list[ChipFacts], row_width: int) -> None:
    """Add the port table's header, its rule and one option per port, fit to ``row_width``.

    The table is ``/port.list``'s (``port_format.port_table_lines``), so a
    row reads as its ``/port.list`` row does, its port name in its holder's
    color.  The header and the rule are disabled; each port's option id is
    its device, so a pick returns the device string.  A row still wider
    than ``row_width`` once every expendable column is gone ends in an
    ellipsis rather than wrapping: by then DESCRIPTION is its last column.
    """
    from termapy.port_format import port_table_lines

    def prompt(pieces: list[Piece]) -> Text:
        text = Text.assemble(*((piece.text, piece.style) for piece in pieces))
        text.truncate(row_width, overflow="ellipsis")
        return text

    lines = port_table_lines(facts, row_width)
    for pieces, _color in lines[:2]:
        ol.add_option(Option(prompt(pieces), disabled=True))
    for fact, (pieces, _color) in zip(facts, lines[2:], strict=True):
        ol.add_option(Option(prompt(pieces), id=fact.device))


def _populate_port_option_list(
    ol: OptionList,
    row_width: int,
) -> None:
    """Fill QuickSetup's port list: the same rows the port picker shows.

    ``row_width`` is the usable column budget for the list; QuickSetup
    re-renders against its measured width.
    """
    _fill_port_rows(ol, _port_facts(), row_width)


class PortOptionList(OptionList):
    """The port picker's list: a header, a separator, and one row per port, fit to its width.

    Sized the way the file pickers are (``FileOptionList``): the picker
    makes its dialog ``dialog_width()`` wide, enough for every column
    whole, so the dialog is as wide as its table rather than a share of
    the terminal, and the CSS caps it at the terminal.  Every resize
    rebuilds the rows to the width layout measured, where the port table
    drops the least useful columns before a row would wrap
    (``_fill_port_rows``).  A rebuild keeps the highlighted port by its id.
    """

    def __init__(self, facts: list[ChipFacts], *, id: str | None = None, tip: str = "") -> None:
        """Build the list from the ports' facts (``_port_facts``).

        Args:
            facts: The ports, in the order shown.
            id: The widget id.
            tip: The list's own tooltip, what a click does; a held port's row
                shows who holds it above it.
        """
        super().__init__(id=id)
        self._facts: list[ChipFacts] = []
        # Who holds each held port, by device (port_format.holder_tip).
        self._holders: dict[str, Text] = {}
        self._list_tip = tip
        # The device whose holder the tooltip shows; None for the list's own.
        self._showing: str | None = None
        self.tooltip = Text(tip) if tip else None
        # 0 until layout measures the list: fill at the table's full width.
        self._row_width = 0
        self.set_facts(facts)

    def set_facts(self, facts: list[ChipFacts]) -> None:
        """Show these ports instead, as a plug or unplug changes them."""
        from termapy.port_format import holder_record, holder_tip

        self._facts = list(facts)
        tips = {fact.device: holder_tip(fact.session, holder_record(fact)) for fact in facts}
        self._holders = {
            device: Text.assemble(*((piece.text, piece.style) for piece in pieces))
            for device, pieces in tips.items()
            if device and pieces
        }
        self._fill()

    def on_mouse_move(self, event: events.MouseMove) -> None:
        """Say who holds the port under the pointer, as ``/port.list``'s tooltip does; elsewhere the list's own."""
        from termapy.widgets.selection_list import hovered_option

        index = hovered_option(self, event)
        port_id = None if index is None else self.get_option_at_index(index).id
        showing = port_id if port_id in self._holders else None
        if showing == self._showing:
            return  # unchanged: re-setting would restart the tooltip's delay
        self._showing = showing
        own = Text(self._list_tip) if self._list_tip else None
        if showing is None:
            self.tooltip = own
            return
        holder = self._holders[showing]
        self.tooltip = Text("\n\n").join([holder, own]) if own else holder

    def on_leave(self, _event: events.Leave) -> None:
        """Back to the list's own tooltip when the pointer leaves, so it never names the wrong port."""
        self._showing = None
        self.tooltip = Text(self._list_tip) if self._list_tip else None

    def table_width(self) -> int:
        """The columns the table takes with every column whole: its widest line."""
        from termapy.port_format import port_table_lines

        lines = port_table_lines(self._facts, None)
        return max((sum(len(piece.text) for piece in pieces) for pieces, _ in lines), default=0)

    def dialog_width(self) -> int:
        """The picker width that shows every column whole: the table plus the chrome around it."""
        return self.table_width() + _FILE_PICKER_CHROME

    def _fill(self) -> None:
        """Rebuild the options at the list's width, keeping the highlighted port."""
        kept = _highlighted_file(self)
        self.clear_options()
        _fill_port_rows(self, self._facts, self._row_width or self.table_width())
        for i in range(self.option_count):
            if kept is not None and self.get_option_at_index(i).id == kept:
                self.highlighted = i
                return
        if self.option_count > 2:
            # The first port, past the header and the separator.
            self.highlighted = 2

    def on_resize(self, _event: events.Resize) -> None:
        """Rebuild the rows to the width layout gave the list."""
        # Reserve the scrollbar's gutter whether or not it shows, as
        # FileOptionList does, so a growing port list never tips a row
        # into wrapping.
        width = self.content_size.width - self.styles.scrollbar_size_vertical
        if width <= 0 or width == self._row_width:
            return
        self._row_width = width
        self._fill()


# Why a link to the file manager does nothing: this session has no desktop
# the user sees (the detection found no display, or the TUI is served in a
# browser).  The override is named because the guess can be wrong (mosh,
# tmux inside SSH, WSLg) and because it is how a viewer at the serving
# machine turns the links on.
_NO_DISPLAY_TIP = (
    "Not available in this environment: no desktop you can see from here "
    "(no display, or a browser tab).  Set TERMAPY_GUI=1 to override."
)


def _fit_path(path: Path, width: int) -> str:
    """``path`` as text, shortened from the FRONT when it exceeds ``width``.

    CSS ellipsis truncates at the end, which would drop the tail that
    actually identifies the path.  Leading segments are replaced with
    ``...`` instead, so ``.../termapy_cfg/demo/run/crc_tour.run`` survives.
    Only the DISPLAY is shortened; a click still opens the full path.

    Args:
        path: The path to render.
        width: Columns available to the path.

    Returns:
        The full path, or a front-elided form that fits.
    """
    text = str(path)
    if len(text) <= width:
        return text
    parts = list(path.parts)
    while len(parts) > 1:
        parts.pop(0)
        candidate = "..." + os.sep + os.sep.join(parts)
        if len(candidate) <= width:
            return candidate
    return text[-width:]


def _option_path(option_id: str | None, folder: Path) -> Path:
    """The absolute file a highlighted option names, or ``folder`` for none.

    The header row has no id, and an empty list highlights nothing; both
    show the folder the picker lists.
    """
    return Path(option_id).resolve() if option_id else folder.resolve()


class PathLink(Static):
    """A path in a picker's title row; clicking hands it to the opener.

    Shared by the config, run and proto pickers, so a path in a title row
    looks and behaves the same in each: right-aligned in the space the
    title leaves, front-shortened to fit (``_fit_path``), underlined while
    a click does something.  A widget rather than a markup ``@click``
    action so the behaviour does not depend on Textual's action-resolution
    path, and a subclass rather than a handler on the screen so the click
    target is unambiguous.  Built ``markup=False``, so ``set_path`` updates
    stay plain text.

    With no opener the link is inert: the path still shows, without the
    underline, and a click does nothing.  The pickers make it inert where
    the session has no desktop the user sees (``gui_apps``).
    """

    DEFAULT_CSS = """
    PathLink {
        width: 1fr; margin-left: 2; text-align: right; color: $text-muted;
        text-style: underline; text-overflow: ellipsis;
    }
    PathLink:hover { color: $accent; }
    PathLink.-inert { text-style: none; }
    PathLink.-inert:hover { color: $text-muted; }
    """

    def __init__(
        self,
        path: Path,
        width: int,
        *,
        link_id: str,
        opener: Callable[[str], None] | None,
    ) -> None:
        """Build the link.

        Args:
            path: The path to display and to open on click.
            width: Columns for the path before layout has measured the link.
            link_id: The widget id.
            opener: What a click calls with the path, or ``None`` for an
                inert link.  Injected so a test can prove the click reaches
                it without a file manager appearing -- the ``source=`` seam
                used elsewhere in the codebase, not a patched global.
        """
        super().__init__(_fit_path(path, width), id=link_id, markup=False)
        self.path = path
        self._width = width
        self._opener = opener
        if opener is None:
            self.add_class("-inert")

    def set_path(self, path: Path) -> None:
        """Show and open ``path`` from now on."""
        self.path = path
        self.update(_fit_path(path, self._width))

    def on_resize(self, _event: events.Resize) -> None:
        """Refit the path to the width layout gave the link (``width: 1fr``)."""
        if self.content_size.width > 0:
            self._width = self.content_size.width
            self.update(_fit_path(self.path, self._width))

    def on_click(self) -> None:
        """Open the path with the opener, if there is one."""
        if self._opener is not None:
            self._opener(str(self.path))


def _path_link_tooltip(*, gui_apps: bool, action: str) -> str:
    """What a picker's ``PathLink`` says on hover.

    A live link says what a click does (``action``); an inert one says why
    and names the override (``_NO_DISPLAY_TIP``).
    """
    return action if gui_apps else _NO_DISPLAY_TIP


def _title_row_width(title: str, paths: Iterable[Path]) -> int:
    """The picker width that shows ``title`` and the longest of ``paths`` whole.

    A picker takes the larger of this and ``FileOptionList.dialog_width``,
    so a long path widens the dialog instead of crowding the title, as a
    long summary widens it for the rows.  The CSS ``max-width`` still caps
    it at the terminal, where ``PathLink`` front-shortens the path.
    """
    longest = max((len(str(path)) for path in paths), default=0)
    return len(title) + _TITLE_PATH_GAP + longest + _TITLE_ROW_CHROME
