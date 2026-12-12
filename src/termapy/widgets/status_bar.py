"""The status line beside the REPL input: progress text and the byte counts.

Split out of ``app.py`` as a self-contained widget: it owns its own
visibility and layout, and reaches into nothing outside itself, so it is
tested alone (see ``tests/test_status_bar.py``).
"""

from __future__ import annotations

from typing import Any

from rich.cells import cell_len
from textual.widgets import Label


class StatusBar(Label):
    """A one-line status label that shows what it is given until it is given nothing.

    ``set_progress(text)`` shows ``text``; an empty text hides the label.  The
    capture and wait overlays use one (``#status-bar``), and a second
    (``#traffic-bar``) shows ``/term.traffic``'s counts.

    Visibility is the ``visible`` CSS class, so the label occupies no space
    when empty.
    """

    DEFAULT_CSS = """
    StatusBar {
        width: auto;
        max-width: 50%;
        height: 1;
        display: none;
        color: $text-muted;
        content-align: right middle;
        padding: 0 1;
    }
    StatusBar.visible {
        display: block;
    }
    """

    def __init__(self, **kwargs: Any) -> None:
        # A command's words and a file's name: text, never markup
        # (registry widget-text-literal).
        super().__init__("", markup=False, **kwargs)
        self._text = ""
        # The widest text laid out since the label was last hidden.
        self._width = 0

    def set_progress(self, text: str) -> None:
        """Show ``text`` until the next call; empty hides the label.

        A layout pass repaints the bottom row and the output pane: a counter
        refreshed twice a second made the screen flicker.  So unchanged text
        repaints nothing, and text no wider than the label already is
        repaints the label alone (Textual's ``layout=False``): a shorter text
        keeps the label's width, right-aligned in it, until the label is
        hidden.
        """
        if text != self._text:
            self._text = text
            grows = cell_len(text) > self._width
            if grows:
                self._width = cell_len(text)
            self.update(text, layout=grows)
        if text:
            self.add_class("visible")
        else:
            self.remove_class("visible")
            self._width = 0
