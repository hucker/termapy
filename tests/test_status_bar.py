"""Behavioral tests for the StatusBar widget.

The widget is mounted alone in a throwaway host app -- no serial engine, no
plugins, no real terminal -- so its showing, hiding and layout are tested
without the whole application running.
"""

from __future__ import annotations

import asyncio

import pytest
from pilot_wait import steady
from textual.app import App, ComposeResult

from termapy.widgets import StatusBar


class _Host(App):
    """Minimal host: mounts one StatusBar and nothing else."""

    def compose(self) -> ComposeResult:
        yield StatusBar()


def _run(scenario) -> None:
    """Run an async Pilot scenario (matches the asyncio.run pattern in
    test_palette.py -- no pytest-asyncio needed)."""
    asyncio.run(scenario())


async def _settled_width(pilot, bar: StatusBar) -> int:
    """The bar's width once it has stopped changing.

    One pause is not always enough under a loaded run: a layout pass from
    mounting, or the one that follows a resize, can land a frame later and
    would be read as the bar's own.  A layout the bar asks for still shows
    within the wait, so this hides nothing the tests are about.
    """
    return await steady(pilot, lambda: bar.size.width)


@pytest.mark.rule("widget-text-literal")
def test_status_text_renders_as_typed():
    """Text on the status bar is shown as written, brackets and all."""

    async def scenario():
        async with _Host().run_test() as pilot:
            bar = pilot.app.query_one(StatusBar)

            # Act
            bar.set_progress("[ok] saved to [Rec]")

            # Assert
            assert str(bar.render()) == "[ok] saved to [Rec]"

    _run(scenario)


def test_progress_is_persistent_and_hides_on_empty():
    """Text shows until the next one replaces it, and only an empty text hides the bar."""

    async def scenario():
        async with _Host().run_test() as pilot:
            bar = pilot.app.query_one(StatusBar)
            bar.set_progress("50%")
            assert bar.has_class("visible"), "progress text shows"
            assert "50%" in str(bar.content), "progress text is correct"
            bar.set_progress("60%")
            assert "60%" in str(bar.content), "the newer text replaces it"
            bar.set_progress("")
            assert not bar.has_class("visible"), "empty progress hides the bar"

    _run(scenario)


def test_a_counter_never_narrows_the_bar_while_it_shows():
    """A shorter text keeps the bar's width (no layout pass), a wider one grows it; text always updates.

    A layout pass repaints the bottom row and the output pane, so
    refreshing a counter twice a second made the screen flicker.  The width
    holding is the visible sign that no layout ran.
    """

    async def scenario():
        async with _Host().run_test() as pilot:
            bar = pilot.app.query_one(StatusBar)
            bar.set_progress("TX:1,000  RX:2,000")
            wide = await _settled_width(pilot, bar)

            # Act
            bar.set_progress("TX:9  RX:9")
            after_shorter = await _settled_width(pilot, bar)
            shown = str(bar.render()).strip()
            bar.set_progress("TX:10,000  RX:20,000")
            after_wider = await _settled_width(pilot, bar)

            # Assert
            assert shown == "TX:9  RX:9", "the shorter text is what shows"
            assert after_shorter == wide, "a shorter text keeps the width: no layout"
            assert after_wider > wide, "a wider text grows the bar"

    _run(scenario)


def test_hiding_the_bar_lets_the_next_text_size_it_afresh():
    """After the bar hides, a short text gets a short bar again, not the old widest."""

    async def scenario():
        async with _Host().run_test() as pilot:
            bar = pilot.app.query_one(StatusBar)
            bar.set_progress("a long status message for a moment")
            wide = await _settled_width(pilot, bar)

            # Act
            bar.set_progress("")
            await pilot.pause()
            bar.set_progress("ok")
            actual = await _settled_width(pilot, bar)

            # Assert
            assert actual < wide, "sized for the new text"

    _run(scenario)
