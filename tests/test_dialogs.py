"""Behavioral tests for the modal dialogs' result contracts.

The dialogs are already self-contained ModalScreens, so they need no
extraction to be testable: push one in a bare host app, drive it with
Pilot, and assert what it dismisses with.  The dismiss values are
load-bearing (app.py callbacks branch on them -- see the modal-result
conventions in CLAUDE.md) and had no tests pinning them.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import pytest
from cfg_on_disk import write_config
from textual.app import App
from textual.widgets import Button, Input, OptionList, Static

from termapy.config import file_manager_name
from termapy.defaults import default_cfg
from termapy.dialogs import ConfirmDialog, FilenameDialog, ScriptPicker
from termapy.dialogs._common import (
    _NO_DISPLAY_TIP,
    FileOptionList,
    PathLink,
    _fit_path,
    _title_row_width,
)
from termapy.dialogs.config_picker import ConfigPicker, _config_details


class _Host(App):
    """Bare host: no widgets of its own, just a stage for modals."""


def _run(scenario) -> None:
    asyncio.run(scenario())


class TestConfirmDialog:
    @pytest.mark.rule("widget-text-literal")
    def test_a_bracketed_message_renders_as_typed(self):
        """A /confirm message is text; "[ok]" and "[Rec]" survive into the dialog."""

        async def scenario():
            app = _Host()
            async with app.run_test() as pilot:
                app.push_screen(ConfirmDialog("Flash [ok] image to [Rec]?"))
                await pilot.pause()

                # Act
                actual = str(app.screen.query_one("#confirm-msg", Static).render())

                # Assert
                assert actual == "Flash [ok] image to [Rec]?"

        _run(scenario)

    def test_yes_dismisses_true(self):
        """Clicking Yes dismisses with True, the only answer that lets the action proceed."""

        async def scenario():
            app = _Host()
            async with app.run_test() as pilot:
                results: list[bool | None] = []
                app.push_screen(ConfirmDialog("Delete it?"), callback=results.append)
                await pilot.pause()
                await pilot.click("#confirm-yes")
                await pilot.pause()
                assert results == [True], "Yes dismisses with True"

        _run(scenario)

    def test_cancel_dismisses_false(self):
        """Clicking Cancel dismisses with False."""

        async def scenario():
            app = _Host()
            async with app.run_test() as pilot:
                results: list[bool | None] = []
                app.push_screen(ConfirmDialog("Delete it?"), callback=results.append)
                await pilot.pause()
                await pilot.click("#confirm-no")
                await pilot.pause()
                assert results == [False], "Cancel dismisses with False"

        _run(scenario)

    def test_escape_dismisses_false(self):
        """Escape is a safe no: it dismisses with False, never True."""

        async def scenario():
            app = _Host()
            async with app.run_test() as pilot:
                results: list[bool | None] = []
                app.push_screen(ConfirmDialog("Delete it?"), callback=results.append)
                await pilot.pause()
                await pilot.press("escape")
                await pilot.pause()
                assert results == [False], "Escape is a safe no (False)"

        _run(scenario)


class TestFilenameDialog:
    def test_submit_dismisses_with_stripped_name(self):
        """Enter dismisses with the typed name, surrounding whitespace stripped."""

        async def scenario():
            app = _Host()
            async with app.run_test() as pilot:
                results: list[str | None] = []
                app.push_screen(FilenameDialog(), callback=results.append)
                await pilot.pause()
                inp = app.screen.query_one("#filename-input", Input)
                inp.value = "  capture1  "
                inp.focus()
                await pilot.pause()
                await pilot.press("enter")
                await pilot.pause()
                assert results == ["capture1"], "submit returns the stripped name"

        _run(scenario)

    def test_the_ok_button_submits(self):
        """A visible OK button submits, so the way out is not Enter-only.

        The dialog used to show Cancel alone: the only button on screen
        threw the input away, and nothing said that Enter was how to
        keep it.  Every other dialog that asks for something has a
        confirming button (found 2026-10-28, auditing the dialogs).
        """

        async def scenario():
            app = _Host()
            async with app.run_test() as pilot:
                # Arrange
                results: list[str | None] = []
                app.push_screen(FilenameDialog(), callback=results.append)
                await pilot.pause()
                app.screen.query_one("#filename-input", Input).value = "  capture1  "
                await pilot.pause()

                # Act
                await pilot.click("#filename-ok")
                await pilot.pause()

                # Assert
                assert results == ["capture1"], "OK returns the stripped name, as Enter does"

        _run(scenario)

    def test_an_empty_name_is_refused_out_loud(self):
        """Submitting nothing says what is missing instead of appearing to do nothing."""

        async def scenario():
            app = _Host()
            async with app.run_test() as pilot:
                # Arrange
                results: list[str | None] = []
                app.push_screen(FilenameDialog(), callback=results.append)
                await pilot.pause()
                screen = app.screen

                # Act
                await pilot.click("#filename-ok")
                await pilot.pause()

                # Assert
                error = screen.query_one("#filename-error", Static)
                assert "Enter a filename" in str(error.render()), (
                    "the dialog says what it is waiting for"
                )
                assert results == [], "and it stays open rather than dismissing"

        _run(scenario)

    def test_cancel_dismisses_none(self):
        """Clicking Cancel dismisses with None rather than an empty string."""

        async def scenario():
            app = _Host()
            async with app.run_test() as pilot:
                results: list[str | None] = []
                app.push_screen(FilenameDialog(), callback=results.append)
                await pilot.pause()
                await pilot.click("#filename-cancel")
                await pilot.pause()
                assert results == [None], "Cancel dismisses with None"

        _run(scenario)

    def test_empty_submit_keeps_dialog_open(self):
        """Enter on an empty field neither dismisses nor closes the dialog."""

        async def scenario():
            app = _Host()
            async with app.run_test() as pilot:
                results: list[str | None] = []
                app.push_screen(FilenameDialog(), callback=results.append)
                await pilot.pause()
                inp = app.screen.query_one("#filename-input", Input)
                inp.focus()
                await pilot.pause()
                await pilot.press("enter")
                await pilot.pause()
                assert results == [], "empty submit must not dismiss"
                assert isinstance(app.screen, FilenameDialog), "dialog stays open"

        _run(scenario)

    def test_escape_dismisses_none(self):
        """Escape dismisses with None, the same result as Cancel."""

        async def scenario():
            app = _Host()
            async with app.run_test() as pilot:
                results: list[str | None] = []
                app.push_screen(FilenameDialog(), callback=results.append)
                await pilot.pause()
                await pilot.press("escape")
                await pilot.pause()
                assert results == [None], "Escape cancels with None"

        _run(scenario)


class TestScriptPicker:
    """The file pickers list newest first and show size, age, and a detail column."""

    def test_rows_show_newest_first_with_size_age_and_title(self, tmp_path):
        """Only .run files, newest first, under an aligned header; Enter runs the newest."""

        async def scenario():
            # Arrange -- the script that sorts FIRST by name is an hour old.
            run_dir = tmp_path / "run"
            run_dir.mkdir()
            older = run_dir / "a_older.run"
            older.write_bytes(b"# Old summary.\n/echo old\n")
            hour_ago = time.time() - 3600
            os.utime(older, (hour_ago, hour_ago))
            newer = run_dir / "z_newer.run"
            newer.write_bytes(b"/echo new\n")
            # Not a script: must not be offered, however new it is.
            (run_dir / "notes.txt").write_bytes(b"remember to\n")

            app = _Host()
            async with app.run_test() as pilot:
                results: list = []
                app.push_screen(ScriptPicker(run_dir), callback=results.append)
                await pilot.pause()
                ol = app.screen.query_one("#script-list", OptionList)
                options = [ol.get_option_at_index(i) for i in range(ol.option_count)]
                rows = [str(option.prompt) for option in options]

                # Assert -- header, order, columns, and the id the app will act on
                assert len(rows) == 3 and not any("notes.txt" in row for row in rows), (
                    f"only .run files are listed: {rows}"
                )
                header, *rows = rows
                assert header.startswith("NAME") and header.endswith("TITLE"), (
                    f"a header row names the columns: {header!r}"
                )
                assert options[0].disabled and options[0].id is None, (
                    "the header is a disabled option: skipped by the cursor, never selected"
                )
                assert header.index("SIZE") == rows[0].index("10  B"), (
                    "SIZE starts at the size column's left edge"
                )
                assert header.index("UPDATED") == rows[0].index("just now"), (
                    "UPDATED sits over the age column"
                )
                assert rows[0].startswith("z_newer.run"), (
                    f"newest file lists first even though it sorts last by name: {rows}"
                )
                assert "10  B" in rows[0] and "just now" in rows[0], "size and age columns"
                assert "60m ago" in rows[1] and rows[1].endswith("Old summary."), (
                    "age plus the docstring's title as the detail column"
                )
                assert options[1].id == str(newer), "option id is the path the app runs"
                assert ol.highlighted == 1, "initial highlight is the first FILE, not the header"

                # Act -- Enter runs the highlighted (newest) script
                await pilot.press("enter")
                await pilot.pause()
                assert results == [("run", str(newer))], "Enter dismisses with the newest"

        _run(scenario)

    @staticmethod
    def _two_scripts(tmp_path) -> tuple[Path, Path, Path]:
        """run/ with an older and a newer script; the newer one lists first."""
        run_dir = tmp_path / "run"
        run_dir.mkdir()
        older = run_dir / "older.run"
        older.write_bytes(b"/echo old\n")
        hour_ago = time.time() - 3600
        os.utime(older, (hour_ago, hour_ago))
        newer = run_dir / "newer.run"
        newer.write_bytes(b"/echo new\n")
        return run_dir, older, newer

    def test_the_title_path_follows_the_highlight_and_a_click_reveals_it(self, tmp_path):
        """The title row shows the highlighted script's path; moving the highlight moves it, and a click reveals that file."""

        async def scenario():
            # Arrange
            run_dir, older, newer = self._two_scripts(tmp_path)
            opened: list[str] = []
            app = _Host()
            async with app.run_test(size=(160, 40)) as pilot:
                app.push_screen(ScriptPicker(run_dir, opener=opened.append))
                await pilot.pause()
                link = app.screen.query_one("#script-path", PathLink)
                first_shown = link.path

                # Act -- down to the second script, then click the path
                app.screen.query_one("#script-list", OptionList).highlighted = 2
                await pilot.pause()
                await pilot.click("#script-path")
                await pilot.pause()

                # Assert
                assert first_shown == newer.resolve(), "it opens on the first (newest) script"
                assert link.path == older.resolve(), "the path follows the highlight"
                assert str(link.render()).endswith("older.run"), "and is what the row shows"
                assert opened == [str(older.resolve())], "a click reveals the highlighted file"

        _run(scenario)

    def test_an_empty_folders_link_explores_it(self, tmp_path):
        """With no scripts the link shows a folder that may not exist yet; a click explores it instead of revealing it."""

        async def scenario():
            # Arrange -- run/ not made yet, as on a new config
            run_dir = tmp_path / "run"
            opened: list[str] = []
            explored: list[bool] = []
            app = _Host()
            async with app.run_test(size=(160, 40)) as pilot:
                app.push_screen(
                    ScriptPicker(
                        run_dir, opener=opened.append, explore=lambda: explored.append(True)
                    )
                )
                await pilot.pause()
                link = app.screen.query_one("#script-path", PathLink)

                # Act
                await pilot.click("#script-path")
                await pilot.pause()

                # Assert
                assert link.path == run_dir.resolve(), "the link shows the folder"
                assert explored == [True] and opened == [], "a click explores, revealing nothing"
                expected = f"Open this folder in {file_manager_name()}, creating it if it does not exist yet."
                assert link.tooltip == expected, "the tooltip says the folder is made"

        _run(scenario)

    def test_deleting_the_last_script_turns_the_link_to_explore(self, tmp_path):
        """The link reveals the one script; once it is deleted the link shows the folder and a click explores it."""

        def delete(verb: str, path: str, done) -> None:
            """What the app's /run.delete does once its question is answered yes."""
            Path(path).unlink()
            done(None)

        async def scenario():
            # Arrange
            run_dir = tmp_path / "run"
            run_dir.mkdir()
            script = run_dir / "only.run"
            script.write_bytes(b"/print hi\n")
            opened: list[str] = []
            explored: list[bool] = []
            app = _Host()
            async with app.run_test(size=(160, 40)) as pilot:
                picker = ScriptPicker(
                    run_dir,
                    opener=opened.append,
                    explore=lambda: explored.append(True),
                    file_action=delete,
                )
                app.push_screen(picker)
                await pilot.pause()
                link = picker.query_one("#script-path", PathLink)

                # Act -- click with the script there, delete it, click again
                await pilot.click("#script-path")
                await pilot.pause()
                await pilot.click("#script-delete")
                await pilot.pause()
                await pilot.click("#script-path")
                await pilot.pause()

                # Assert
                assert opened == [str(script.resolve())], "the first click revealed the script"
                assert link.path == run_dir.resolve(), "after the delete the link shows the folder"
                assert explored == [True], "and the second click explored it"
                assert "creating it" in str(link.tooltip), "the tooltip changed with it"

        _run(scenario)

    def test_a_long_path_widens_the_dialog_instead_of_crowding_the_title(self, tmp_path):
        """A folder whose path is longer than the rows need sizes the dialog to show title, gap and path whole."""

        async def scenario():
            # Arrange -- short rows, a deep folder
            run_dir = tmp_path / ("deep_folder_name_" * 4) / "run"
            run_dir.mkdir(parents=True)
            script = run_dir / "a.run"
            script.write_bytes(b"/echo x\n")
            expected = _title_row_width("Select Run File", [script.resolve()])
            app = _Host()
            async with app.run_test(size=(300, 40)) as pilot:
                # Act
                app.push_screen(ScriptPicker(run_dir, opener=lambda path: None))
                await pilot.pause()

                # Assert
                actual = app.screen.query_one("#script-dialog").outer_size.width
                assert expected > 104, "the path, not the rows, decides this width"
                assert actual == expected, "title + gap + the whole path + border"
                shown = str(app.screen.query_one("#script-path", PathLink).render())
                assert shown == str(script.resolve()), "the path shows whole, unshortened"

        _run(scenario)

    def test_the_title_path_is_inert_without_a_display(self, tmp_path):
        """With no display the path still shows, but it is not a link and says why."""

        async def scenario():
            # Arrange
            run_dir, _, newer = self._two_scripts(tmp_path)
            opened: list[str] = []
            app = _Host()
            async with app.run_test(size=(160, 40)) as pilot:
                app.push_screen(ScriptPicker(run_dir, gui_apps=False, opener=opened.append))
                await pilot.pause()

                # Act
                await pilot.click("#script-path")
                await pilot.pause()

                # Assert
                link = app.screen.query_one("#script-path", PathLink)
                assert link.path == newer.resolve(), "the path is still shown"
                assert link.has_class("-inert") and opened == [], "but a click opens nothing"
                assert link.tooltip == _NO_DISPLAY_TIP, "the tooltip says why and how to override"

        _run(scenario)

    @staticmethod
    def _long_summaries(tmp_path) -> Path:
        """A run/ folder of three scripts whose summaries are far wider than any terminal row."""
        run_dir = tmp_path / "run"
        run_dir.mkdir()
        for name in ("alpha.run", "beta.run", "gamma.run"):
            (run_dir / name).write_bytes(b"# " + b"a very long summary line " * 6 + b"\n/echo x\n")
        return run_dir

    def test_rows_fit_a_narrow_terminal_without_wrapping(self, tmp_path):
        """In an 80-column terminal every row stays one line; a long summary ends in an ellipsis."""

        async def scenario():
            # Arrange
            run_dir = self._long_summaries(tmp_path)
            app = _Host()
            async with app.run_test(size=(80, 30)) as pilot:
                app.push_screen(ScriptPicker(run_dir))
                await pilot.pause()
                ol = app.screen.query_one("#script-list", OptionList)

                # Act
                rows = [str(ol.get_option_at_index(i).prompt) for i in range(ol.option_count)]

                # Assert
                assert ol.virtual_size.height == ol.option_count, (
                    f"one rendered line per row, none wrapped: {rows}"
                )
                assert all(row.endswith("...") for row in rows[1:]), (
                    "each summary is truncated to fit"
                )

        _run(scenario)

    def test_a_wide_terminal_grows_the_dialog_to_show_whole_summaries(self, tmp_path):
        """With room to spare the dialog widens past its 104 columns, so a long summary shows whole."""

        async def scenario():
            # Arrange -- a summary that needs more than the default width
            run_dir = tmp_path / "run"
            run_dir.mkdir()
            summary = "a summary that is longer than the dialog's default width allows " * 2
            (run_dir / "wide.run").write_bytes(f"# {summary.strip()}\n/echo x\n".encode())
            app = _Host()
            async with app.run_test(size=(200, 30)) as pilot:
                app.push_screen(ScriptPicker(run_dir))
                await pilot.pause()
                ol = app.screen.query_one("#script-list", OptionList)

                # Act
                row = str(ol.get_option_at_index(1).prompt)
                width = app.screen.query_one("#script-dialog").outer_size.width

                # Assert
                assert row.endswith(summary.strip()), f"the summary is shown whole: {row!r}"
                assert width > 104, f"the dialog grew to fit it ({width} columns)"
                assert ol.virtual_size.height == ol.option_count, "and nothing wraps"

        _run(scenario)

    def test_a_resize_refits_the_rows_and_keeps_the_highlight(self, tmp_path):
        """Narrowing the terminal shortens the rows to the new width and leaves the cursor where it was."""

        async def scenario():
            # Arrange -- a wide terminal, the cursor on the second script
            run_dir = self._long_summaries(tmp_path)
            app = _Host()
            async with app.run_test(size=(140, 30)) as pilot:
                app.push_screen(ScriptPicker(run_dir))
                await pilot.pause()
                ol = app.screen.query_one("#script-list", OptionList)
                ol.highlighted = 2
                wide = len(str(ol.get_option_at_index(2).prompt))

                # Act
                await pilot.resize_terminal(80, 30)
                await pilot.pause()

                # Assert
                narrow = len(str(ol.get_option_at_index(2).prompt))
                assert narrow < wide, (
                    f"rows refit to the narrower list ({wide} -> {narrow} columns)"
                )
                assert ol.virtual_size.height == ol.option_count, "and still none wraps"
                assert ol.highlighted == 2, "the highlighted script is kept"

        _run(scenario)

    def test_three_deletes_in_a_row_keep_the_picker_open(self, tmp_path):
        """Each Delete takes the highlighted script and lands on the next, so three files are three presses, the picker open throughout."""

        def delete(verb: str, path: str, done) -> None:
            """What the app's /run.delete does once its question is answered yes."""
            Path(path).unlink()
            done(None)

        async def scenario():
            # Arrange -- three scripts, newest first: c, b, a
            run_dir = tmp_path / "run"
            run_dir.mkdir()
            for age, name in enumerate(("c", "b", "a")):
                script = run_dir / f"{name}.run"
                script.write_bytes(b"/print hi\n")
                stamp = time.time() - 60 * age
                os.utime(script, (stamp, stamp))
            app = _Host()
            async with app.run_test(size=(120, 30)) as pilot:
                results: list = []
                picker = ScriptPicker(run_dir, file_action=delete)
                app.push_screen(picker, callback=results.append)
                await pilot.pause()

                # Act -- Delete three times, reading what is left after each.  Textual
                # drops a click on a button still showing its press effect, so
                # each press waits for the last one's to clear, as a hand does.
                left = []
                button = picker.query_one("#script-delete", Button)
                for _ in range(3):
                    while button.has_class("-active"):
                        await pilot.pause(0.05)
                    await pilot.click("#script-delete")
                    await pilot.pause()
                    ol = picker.query_one("#script-list", OptionList)
                    left.append(sorted(path.stem for path in run_dir.glob("*.run")))

                # Assert
                assert left == [["a", "b"], ["a"], []], "one file per press, the next one each time"
                assert results == [], "the picker never dismissed"
                assert app.screen is picker, "and is still in front"
                for name in ("run", "edit", "rename", "delete"):
                    button = picker.query_one(f"#script-{name}", Button)
                    assert button.disabled, f"{name} is off with the folder empty"
                assert ol.option_count == 0, "the list is empty, header and all"

        _run(scenario)

    def test_a_rename_highlights_the_new_name(self, tmp_path):
        """After a rename the list shows the new name and the highlight follows it, so the next press acts on it."""

        def rename(verb: str, path: str, done) -> None:
            """What the app's /run.rename does once a name is typed."""
            new = Path(path).with_name("renamed.run")
            Path(path).rename(new)
            done(str(new))

        async def scenario():
            # Arrange
            run_dir = tmp_path / "run"
            run_dir.mkdir()
            for name in ("a", "b"):
                (run_dir / f"{name}.run").write_bytes(b"/print hi\n")
            app = _Host()
            async with app.run_test(size=(120, 30)) as pilot:
                picker = ScriptPicker(run_dir, file_action=rename)
                app.push_screen(picker)
                await pilot.pause()

                # Act
                await pilot.click("#script-rename")
                await pilot.pause()

                # Assert
                ol = picker.query_one("#script-list", OptionList)
                highlighted = Path(str(ol.get_option_at_index(ol.highlighted or 0).id)).name
                assert highlighted == "renamed.run", "the highlight follows the renamed file"
                assert app.screen is picker, "the picker stays open"

        _run(scenario)


@pytest.mark.rule("authored-writes-need-edit-files")
class TestPickersWithoutEditing:
    """New makes a file a person writes, so a picker greys it out when the session may not write one."""

    @pytest.mark.parametrize("can_create", [True, False])
    def test_the_script_pickers_new_follows_the_session(self, tmp_path, can_create):
        """The Run picker's New is live exactly when the session may write a script."""

        async def scenario():
            # Arrange
            run_dir = tmp_path / "run"
            run_dir.mkdir()
            (run_dir / "a.run").write_bytes(b"/echo a\n")
            app = _Host()
            async with app.run_test() as pilot:
                # Act
                app.push_screen(ScriptPicker(run_dir, can_create=can_create))
                await pilot.pause()

                # Assert
                actual = app.screen.query_one("#script-new", Button).disabled
                assert actual is (not can_create), "New is off without edit_files"

        _run(scenario)

    @pytest.mark.parametrize("can_create", [True, False])
    def test_the_config_pickers_new_follows_the_session(self, tmp_path, monkeypatch, can_create):
        """The Cfg picker's New is live exactly when the session may write a config."""
        # Arrange -- an empty cfg dir: New needs no config to act on
        monkeypatch.setenv("TERMAPY_CFG_DIR", str(tmp_path))

        async def scenario():
            app = _Host()
            async with app.run_test() as pilot:
                # Act
                app.push_screen(ConfigPicker(can_create=can_create))
                await pilot.pause()

                # Assert
                actual = app.screen.query_one("#picker-new", Button).disabled
                assert actual is (not can_create), "New is off without edit_files"

        _run(scenario)


class TestPathLink:
    """A picker's title-row path (``PathLink``): front-elided, clickable, re-aimable, or inert."""

    def test_path_fits_untouched_when_short(self):
        """A path within the width budget is displayed whole, unelided."""
        # Act
        actual = _fit_path(Path("/tmp/cfg"), 40)

        # Assert
        assert actual == str(Path("/tmp/cfg")), "a path inside the budget is shown whole"

    def test_long_path_keeps_the_identifying_tail(self):
        """A long path is elided from the front so the folder name stays visible."""
        # Arrange -- CSS ellipsis would cut the tail, which is the useful half
        folder = Path("/one/two/three/four/five/termapy_cfg")

        # Act
        actual = _fit_path(folder, 24)

        # Assert
        assert actual.startswith("..."), "elided from the front"
        assert actual.endswith("termapy_cfg"), "the folder name survives the shortening"
        assert len(actual) <= 24, "the result fits the budget it was given"

    def test_single_segment_too_long_is_truncated_not_looped(self):
        """One oversize segment is hard-trimmed to the budget instead of spinning."""
        # Arrange -- nothing to drop; the loop must not spin
        # Act
        actual = _fit_path(Path("averyverylongsinglename"), 8)

        # Assert
        assert len(actual) == 8, "falls back to a hard trim rather than returning oversize"

    def test_the_link_refits_to_the_width_layout_gives_it(self):
        """Built for a wide header, the link front-elides its path to the narrower width it is laid out at."""
        # Arrange -- a deep path, a link told 200 columns, a layout that gives it 30
        folder = Path("/projects/clients/acme/firmware/bench/termapy_cfg")
        link = PathLink(folder, 200, link_id="link", opener=lambda path: None)

        class _NarrowHost(App):
            CSS = "PathLink { width: 30; }"

            def compose(self):
                yield link

        async def scenario():
            app = _NarrowHost()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                actual = str(link.render())

                # Assert
                assert len(actual) <= 30 and actual.startswith("..."), (
                    f"the path is front-elided to the laid-out width: {actual!r}"
                )
                assert actual.endswith("termapy_cfg"), "the identifying tail survives"

        _run(scenario)

    def test_a_click_reaches_the_handler(self, tmp_path):
        """A real left-click on the link calls the opener with the full folder path."""
        # Arrange -- mount the link alone so the click has one possible
        # target, and inject the opener so no file manager appears.
        opened: list[str] = []
        link = PathLink(tmp_path, 80, link_id="link", opener=opened.append)

        class _LinkHost(App):
            def compose(self):
                yield link

        async def scenario():
            app = _LinkHost()
            async with app.run_test() as pilot:
                # Act -- a real mouse click through Textual's event pipeline
                await pilot.click(PathLink)
                await pilot.pause()

                # Assert
                assert opened == [str(tmp_path)], (
                    "a plain left-click reaches on_click with the full folder"
                )

        _run(scenario)

    def test_set_path_changes_what_shows_and_what_opens(self, tmp_path):
        """After set_path the link displays the new path and a click opens it, not the first."""
        # Arrange
        opened: list[str] = []
        first, second = tmp_path / "a.run", tmp_path / "b.run"
        link = PathLink(first, 80, link_id="link", opener=opened.append)

        class _LinkHost(App):
            def compose(self):
                yield link

        async def scenario():
            app = _LinkHost()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                link.set_path(second)
                await pilot.pause()
                await pilot.click(PathLink)
                await pilot.pause()

                # Assert
                assert str(link.render()).endswith("b.run"), "the new path is shown"
                assert opened == [str(second)], "and the new path is what a click opens"

        _run(scenario)

    def test_an_inert_link_shows_the_path_and_opens_nothing(self, tmp_path):
        """With no opener the path still shows, but a click does nothing."""
        # Arrange
        link = PathLink(tmp_path, 80, link_id="link", opener=None)

        class _LinkHost(App):
            def compose(self):
                yield link

        async def scenario():
            app = _LinkHost()
            async with app.run_test() as pilot:
                # Act
                await pilot.click(PathLink)
                await pilot.pause()

                # Assert -- no opener to call, so no error and nothing opened
                assert str(link.render()).endswith(tmp_path.name), "the path is shown"
                assert link.has_class("-inert"), "styled as not clickable"

        _run(scenario)

    def test_link_targets_the_absolute_cfg_dir(self, tmp_path, monkeypatch):
        """The link opens the resolved cfg dir and its tooltip names the file manager."""
        # Arrange -- cfg_dir() is RELATIVE when the cwd holds termapy_cfg,
        # so the displayed path has to be resolved or it reads "termapy_cfg".
        monkeypatch.setenv("TERMAPY_CFG_DIR", str(tmp_path))

        async def scenario():
            app = _Host()
            async with app.run_test() as pilot:
                # Act
                app.push_screen(ConfigPicker())
                await pilot.pause()

                # Assert
                link = app.screen.query_one("#picker-cfgdir", PathLink)
                assert link.path == tmp_path.resolve(), (
                    "a click opens the absolute folder, not a relative name"
                )
                assert file_manager_name() in str(link.tooltip), (
                    "the tooltip names this platform's file manager"
                )
                assert str(tmp_path) not in str(link.tooltip), (
                    "and does not repeat the path the header already shows"
                )
                assert app.screen.query_one("#picker-list").tooltip == (
                    "Configs found under termapy_cfg/.  Press Enter to load."
                ), "the list tooltip is left as it was"

        _run(scenario)

    def test_cfg_dir_link_is_inert_without_a_display(self, tmp_path, monkeypatch):
        """With no display the folder link follows the Explore button: inert, naming the override."""
        # Arrange
        monkeypatch.setenv("TERMAPY_CFG_DIR", str(tmp_path))

        async def scenario():
            app = _Host()
            async with app.run_test() as pilot:
                # Act
                app.push_screen(ConfigPicker(gui_apps=False))
                await pilot.pause()

                # Assert
                link = app.screen.query_one("#picker-cfgdir", PathLink)
                assert link.has_class("-inert"), "nothing to open it with"
                assert link.tooltip == _NO_DISPLAY_TIP, "the tooltip says why and how to override"

        _run(scenario)


class TestConfigPickerExplore:
    """The Explore button: opens the SELECTED config's folder, gated like
    the ``/<folder>.explore`` commands on the session's ``gui_apps``."""

    @staticmethod
    def _seed(tmp_path, monkeypatch, name: str = "rig"):
        """One config under a cfg dir that cfg_dir() will pick up."""
        monkeypatch.setenv("TERMAPY_CFG_DIR", str(tmp_path))
        folder = tmp_path / name
        folder.mkdir()
        (folder / f"{name}.cfg").write_text(json.dumps(default_cfg()), encoding="utf-8")
        return folder

    def test_press_opens_the_selected_folder_and_keeps_the_dialog(self, tmp_path, monkeypatch):
        """Explore opens the selected config's folder and leaves the picker open."""
        # Arrange
        folder = self._seed(tmp_path, monkeypatch)
        opened: list[str] = []

        async def scenario():
            app = _Host()
            async with app.run_test() as pilot:
                picker = ConfigPicker(opener=opened.append)
                app.push_screen(picker)
                await pilot.pause()

                # Act
                await pilot.click("#picker-explore")
                await pilot.pause()

                # Assert
                assert opened == [str(folder)], "the selected config's own folder, not the root"
                assert app.screen is picker, "Explore does not dismiss the picker"

        _run(scenario)

    def test_the_title_row_follows_the_highlight(self, tmp_path, monkeypatch):
        """The path above the list is the highlighted config's folder, as the Run and Proto pickers show theirs."""
        # Arrange
        first = self._seed(tmp_path, monkeypatch, "rig")
        second = self._seed(tmp_path, monkeypatch, "bench")

        async def scenario():
            app = _Host()
            async with app.run_test(size=(120, 30)) as pilot:
                picker = ConfigPicker()
                app.push_screen(picker)
                await pilot.pause()
                options = picker.query_one("#picker-list", FileOptionList)
                link = picker.query_one("#picker-cfgdir", PathLink)
                shown = []

                # Act
                for index in range(options.first_file, options.option_count):
                    options.highlighted = index
                    await pilot.pause()
                    shown.append(link.path)

                # Assert
                assert sorted(shown) == sorted([first.resolve(), second.resolve()]), (
                    "each config's own folder, in turn"
                )

        _run(scenario)

    def test_disabled_without_a_display_and_says_why(self, tmp_path, monkeypatch):
        """With no GUI apps the button is disabled and its tooltip names TERMAPY_GUI."""
        # Arrange
        self._seed(tmp_path, monkeypatch)

        async def scenario():
            app = _Host()
            async with app.run_test() as pilot:
                # Act
                app.push_screen(ConfigPicker(gui_apps=False))
                await pilot.pause()

                # Assert
                button = app.screen.query_one("#picker-explore", Button)
                assert button.disabled, "no display this process can reach"
                assert str(button.label) == file_manager_name(), (
                    "labelled with the platform's file manager, not a Windows verb"
                )
                assert "TERMAPY_GUI" in str(button.tooltip), "the tooltip names the override"

        _run(scenario)

    def test_disabled_with_no_configs(self, tmp_path, monkeypatch):
        """An empty cfg dir leaves Explore disabled, since nothing is selected."""
        # Arrange -- an empty cfg dir
        monkeypatch.setenv("TERMAPY_CFG_DIR", str(tmp_path))

        async def scenario():
            app = _Host()
            async with app.run_test() as pilot:
                # Act
                app.push_screen(ConfigPicker())
                await pilot.pause()

                # Assert
                assert app.screen.query_one("#picker-explore", Button).disabled, (
                    "nothing selected, nothing to open"
                )

        _run(scenario)


class TestConfigPickerDetails:
    """The config picker's detail cell: ``PORT  BAUD  TITLE`` columns padded
    across the batch (a macOS port is ~30 characters, a Windows one 4) so
    every column lines up under its header."""

    @staticmethod
    def _write_cfg(tmp_path, name: str, port: str, title: str):
        """A config on ``port`` titled ``title``; its path."""
        return write_config(tmp_path, name, port=port, title=title)[1]

    def test_titles_align_after_the_widest_port(self, tmp_path):
        """Columns pad to the widest port; blank or self-named titles leave no trailing pad."""
        # Arrange
        mac = self._write_cfg(tmp_path, "mac", "/dev/cu.usbserial-A50285BI", "Bench board")
        win = self._write_cfg(tmp_path, "win", "COM4", "Logger")
        untitled = self._write_cfg(tmp_path, "bare", "COM7", "")
        # New configs are written with their own name as the title.
        self_named = self._write_cfg(tmp_path, "seven", "COM7", "Seven")

        # Act
        details, header = _config_details([mac, win, untitled, self_named])

        # Assert
        assert details[mac] == "/dev/cu.usbserial-A50285BI  115200  Bench board"
        assert details[win].index("Logger") == details[mac].index("Bench board"), (
            "the short port is padded so the title column lines up"
        )
        assert header.startswith("PORT") and header.endswith("TITLE")
        assert header.index("TITLE") == details[mac].index("Bench board"), (
            "the TITLE header sits over the title column"
        )
        assert header.index("BAUD") == details[mac].index("115200"), (
            "BAUD starts at the baud column's left edge (values right-align within it)"
        )
        assert details[untitled].split() == ["COM7", "115200"], "port and baud, no title"
        assert not details[untitled].endswith(" "), "an empty title leaves no trailing padding"
        assert details[self_named].split() == ["COM7", "115200"], (
            "a title that only repeats the config name is shown as blank"
        )

    def test_unloadable_cfg_gets_an_empty_cell(self, tmp_path):
        """A config that is not valid JSON gets an empty detail cell, not a crash."""
        # Arrange -- not JSON at all
        broken = tmp_path / "broken.cfg"
        broken.write_text("{not json", encoding="utf-8")

        # Act
        details, _ = _config_details([broken])

        # Assert -- a row, not a crash
        assert details == {broken: ""}

    @pytest.mark.rule("port-display")
    def test_the_port_cell_is_the_device_not_the_serial_number(self, tmp_path):
        """A port named by serial number shows as the device it resolves to; the active row shows the open device."""
        from termapy.port_control import _build_demo_fleet

        # Arrange -- one config by serial number, one active and open, one unplugged
        by_serial = self._write_cfg(tmp_path, "bench", "A1B2C3D4", "Bench board")
        live = self._write_cfg(tmp_path, "live", "0001", "Live rig")
        unplugged = self._write_cfg(tmp_path, "gone", "NOPE", "")

        # Act
        details, _ = _config_details(
            [by_serial, live, unplugged],
            active=live,
            open_device="COM9",
            port_source=_build_demo_fleet,
        )

        # Assert
        assert details[by_serial].split() == ["COM3", "115200", "Bench", "board"], (
            "the serial number shows as the device it names"
        )
        assert details[live].split() == ["COM9", "115200", "Live", "rig"], (
            "the active row shows the port this session has open"
        )
        assert details[unplugged].split() == ["NOPE", "115200"], (
            "a spec nothing attached answers shows as written"
        )
