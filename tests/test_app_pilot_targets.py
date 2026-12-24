"""app.py state transitions the August Pilot pass listed as next.

Escape and Down in ``on_key``, the script overlay's mount and teardown,
the config picker's result dispatch, the session log across a config
switch, and the headless ``--proto`` entry (a plain call with an
its ``ProtoArgs`` record, no Pilot).  Boots the
real ``SerialTerminal`` on a throwaway DEMO config, the
``tests/test_app_pilot.py`` pattern.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest
from cfg_on_disk import write_config
from pilot_wait import call_while_closing, dispatch_on_worker, has_link, steady, until
from textual.widgets import Button, Input, OptionList, RichLog, Static

from termapy.cli_modes import ProtoArgs
from termapy.defaults import default_cfg
from termapy.dialogs import ConfirmDialog, FilenameDialog, PortPicker, ProtoPicker, ScriptPicker
from termapy.dialogs.config_editor import ConfigEditor
from termapy.dialogs.quick_setup import QuickSetup
from termapy.port_control import ChipFacts, reserved_serial


def _run(scenario) -> None:
    """Run one async Pilot scenario (the suite is otherwise sync)."""
    asyncio.run(scenario())


def _write_cfg(tmp_path, name: str = "proj", **overrides) -> tuple[dict, str]:
    """A DEMO-port config on disk, made as termapy makes one."""
    overrides.setdefault("title", name)
    cfg, path = write_config(tmp_path, name, **overrides)
    cfg["_config_path"] = str(path)
    return cfg, str(path)


@pytest.fixture
def app_factory(tmp_path):
    """Build a SerialTerminal against a throwaway DEMO config."""

    def _make(port_source=None, **overrides):
        from termapy.app import SerialTerminal

        cfg, path = _write_cfg(tmp_path, **overrides)
        app = SerialTerminal(cfg, path, port_source=port_source)
        # The checkout has a real termapy_cfg/plugin/; keep it out of the boot.
        app.repl.global_root = tmp_path
        return app, cfg, path

    return _make


async def _submit(pilot, text: str) -> None:
    """Type ``text`` into the prompt and press Enter, once the prompt is there and the app idle.

    Under load the prompt mounts a beat after ``run_test`` yields, and a line
    typed while the previous command is still busy can be lost.
    """
    app = pilot.app
    await until(
        pilot, lambda: bool(app.query("#cmd")) and not getattr(app, "_busy", False), seconds=15
    )
    inp = app.query_one("#cmd", Input)
    inp.value = text
    inp.focus()
    await pilot.pause()
    await pilot.press("enter")
    await pilot.pause()


# ── on_key ──────────────────────────────────────────────────────────────────


class TestOnKey:
    def test_escape_ends_a_history_browse_and_clears_the_prompt(self, app_factory):
        """Up recalls the last command; Escape then leaves the browse and empties the prompt."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                await _submit(pilot, "/print one")
                inp = app.query_one("#cmd", Input)
                inp.focus()
                await pilot.pause()

                # Act
                await pilot.press("up")
                recalled = (inp.value, app._history_nav.browsing)
                await pilot.press("escape")
                await pilot.pause()

                # Assert
                assert recalled == ("/print one", True), "Up started a browse on the last command"
                assert (inp.value, app._history_nav.browsing) == ("", False), "Escape ended it"

        _run(scenario)

    def test_down_walks_forward_through_the_browse(self, app_factory):
        """Two Ups reach the older command; one Down comes back to the newer one."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                await _submit(pilot, "/print one")
                await _submit(pilot, "/print two")
                inp = app.query_one("#cmd", Input)
                inp.focus()
                await pilot.pause()

                # Act
                await pilot.press("up")
                await pilot.press("up")
                older = inp.value
                await pilot.press("down")
                await pilot.pause()

                # Assert
                assert older == "/print one", "two Ups reach the older entry"
                assert inp.value == "/print two", "Down steps forward again"

        _run(scenario)

    def test_down_moves_focus_into_the_command_popup(self, app_factory):
        """With the / popup open, Down hands focus to it instead of walking history."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                app._show_commands()
                await pilot.pause()
                popup = app.query_one("#history-popup", OptionList)
                assert popup.has_class("visible"), "the popup opened"
                app.query_one("#cmd", Input).focus()
                await pilot.pause()

                # Act
                await pilot.press("down")
                await pilot.pause()

                # Assert
                assert app.focused is popup, "Down focuses the popup"

        _run(scenario)

    def test_escape_closes_the_command_popup(self, app_factory):
        """Escape on an open / popup hides it and returns focus to the prompt."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                app._show_commands()
                await pilot.pause()
                popup = app.query_one("#history-popup", OptionList)

                # Act
                await pilot.press("escape")
                await pilot.pause()

                # Assert
                assert popup.has_class("visible") is False, "hidden"
                assert app.focused is app.query_one("#cmd", Input), "prompt focused again"

        _run(scenario)

    def test_escape_cancels_a_transfer_while_the_port_is_claimed(self, app_factory):
        """While a capture holds the port, Escape sets the transfer-cancel event rather than touching history."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                assert app._connect() is True, "DEMO port should connect"
                await pilot.pause()
                result, _ = await dispatch_on_worker(pilot, app, "/cap.bin t.bin bytes=100000")
                assert result.success is True, result.error
                await pilot.pause()
                assert app._engine.serial_claimed is True, "the capture claims the port"

                # Act
                await pilot.press("escape")
                await pilot.pause()

                # Assert
                assert app._xfer_cancel.is_set(), "Escape asks the transfer to stop"
                await dispatch_on_worker(pilot, app, "/cap.stop")
                await pilot.pause()

        _run(scenario)

    def test_keys_are_left_to_a_modal_on_top(self, app_factory):
        """With a dialog open, Up does not touch the prompt underneath."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                await _submit(pilot, "/print one")
                inp = app.query_one("#cmd", Input)
                inp.value = "typed"
                app.push_screen(ConfirmDialog("Sure?"))
                await pilot.pause()

                # Act
                await pilot.press("up")
                await pilot.pause()

                # Assert
                assert inp.value == "typed", "history recall is suppressed under a modal"

        _run(scenario)


# ── script overlay ───────────────────────────────────────────────────────────


def _write_scripts(cfg_path: str, **scripts: str) -> None:
    """Write ``name.run`` files into the config's run/ folder."""
    folder = Path(cfg_path).parent / "run"
    folder.mkdir(exist_ok=True)
    for name, text in scripts.items():
        (folder / f"{name}.run").write_text(text, encoding="utf-8")


class TestScriptOverlay:
    @pytest.mark.rule("script-overlay-owns-bar")
    def test_a_typed_run_mounts_the_overlay_and_restores_the_bar(self, app_factory):
        """A typed /run disables the prompt under a Stop overlay that names the script chain, then hands the bar and focus back.

        Each script waits on a /confirm the test answers, so the overlay is
        read while it shows that step.  Sampling a 300 ms /delay instead
        missed the inner script under tox's parallel load (2026-10-17 and
        2026-10-31, both on Python 3.13).  The label arrives as a message
        while the dialog comes through call_from_thread, so the dialog can
        be up a beat before the label names its step: each wait is for both.
        """

        def asking(app, message: str) -> bool:
            screen = app.screen
            return (
                _confirm_ready(app)
                and isinstance(screen, ConfirmDialog)
                and screen.message == message
            )

        async def scenario():
            app, _, path = app_factory()
            _write_scripts(path, outer="/run inner\n/confirm second\n", inner="/confirm first\n")
            async with app.run_test() as pilot:
                await pilot.pause()
                bottom = app.query_one("#bottom-bar")
                bar = app.query_one("#overlay-bar")
                inp = app.query_one("#cmd", Input)
                shown_before = [child.display for child in bottom.children]

                def label() -> str:
                    return str(bar.query_one("#script-label", Static).render())

                # Act -- answer each script's question once the overlay shows that step
                await _submit(pilot, "/run outer")
                assert await until(
                    pilot, lambda: asking(app, "first") and "inner.run" in label()
                ), f"the inner script asks, its overlay naming the chain: {label()}"
                during_inner, prompt_disabled_during = label(), inp.disabled
                await pilot.click("#confirm-yes")
                assert await until(
                    pilot, lambda: asking(app, "second") and "inner.run" not in label()
                ), f"then the outer script, its overlay naming it alone: {label()}"
                during_outer = label()
                await pilot.click("#confirm-yes")
                assert await until(pilot, lambda: not bar.query("#script-stop")), "the overlay goes"
                assert await until(pilot, lambda: app.focused is inp), "focus returns to the prompt"

                # Assert
                assert "outer.run → inner.run" in during_inner, during_inner
                assert "outer.run" in during_outer and "inner.run" not in during_outer, (
                    f"the outer script alone, with its step counter: {during_outer}"
                )
                assert prompt_disabled_during is True, "the prompt is off while the script runs"
                assert (inp.disabled, bottom.disabled) == (False, False), (
                    "prompt and bar usable again"
                )
                assert bottom.display is True, "the bottom bar is back"
                assert [child.display for child in bottom.children] == shown_before, (
                    "each button is back as its rule left it: DTR/RTS/Break stay hidden without "
                    "manual flow control, which every button shown again broke until 2026-11-18"
                )

        _run(scenario)

    @pytest.mark.rule("script-overlay-owns-bar")
    def test_the_stop_button_ends_a_script(self, app_factory):
        """Clicking the overlay's Stop after a TYPED /run ends the script at the next line.

        The typed path had disabled the bottom bar before the overlay
        mounted into it, so the Stop button was inert and only Escape
        stopped a script; Stop now sits in a bar of its own, which nothing
        disables.
        """

        async def scenario():
            app, _, path = app_factory()
            # Fifty 100 ms lines: five seconds if left alone, and the stop
            # is checked between lines, so it lands within one of them.
            _write_scripts(path, slow="/delay 100ms\n" * 50)
            async with app.run_test() as pilot:
                await pilot.pause()
                bar = app.query_one("#overlay-bar")

                # Act
                await _submit(pilot, "/run slow")
                assert await until(pilot, lambda: bool(bar.query("#script-stop"))), (
                    "overlay mounted"
                )
                await pilot.click("#script-stop")
                gone = await until(pilot, lambda: not bar.query("#script-stop"), seconds=2.0)

                # Assert
                assert gone is True, "the script ended on Stop, not after five seconds"
                assert app.query_one("#cmd", Input).disabled is False

        _run(scenario)


# ── config picker results ────────────────────────────────────────────────────


def _confirm_ready(app) -> bool:
    """A ConfirmDialog is up with both buttons laid out, so a click lands.

    The dialog is pushed from the command's worker; its buttons mount a
    beat later and get a place on screen later still, and a click before
    layout misses (seen under suite load).
    """
    if not isinstance(app.screen, ConfirmDialog):
        return False
    buttons = app.screen.query("#confirm-yes, #confirm-no")
    return len(buttons) == 2 and all(button.region.width > 0 for button in buttons)


class TestConfigPicked:
    def test_none_is_a_no_op(self, app_factory):
        """Cancelling the picker changes nothing."""

        async def scenario():
            app, _, path = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                app._on_config_picked(None)
                await pilot.pause()
                assert (app.config_path, len(app.screen_stack)) == (path, 1)

        _run(scenario)

    def test_load_switches_to_the_picked_config(self, app_factory, tmp_path):
        """A load result swaps the app onto that config (DEMO needs no port check)."""

        async def scenario():
            app, _, _ = app_factory()
            _, other = _write_cfg(tmp_path, name="other")
            async with app.run_test() as pilot:
                await pilot.pause()
                app._on_config_picked(("load", other))
                await until(pilot, lambda: "Loaded config: other" in app._get_screen_text())
                assert app.config_path == other, "switched"
                assert app.cfg["title"] == "other", "the new config's values are live"

        _run(scenario)

    @pytest.mark.rule("port-present-one-decider")
    def test_load_by_serial_number_connects_without_asking_for_a_port(self, app_factory, tmp_path):
        """A config naming its port by serial number loads like a COM name, no picker."""

        async def scenario():
            # Arrange: DEMO answers to its own serial number, so no hardware is needed
            app, _, _ = app_factory()
            serial = default_cfg()["serial"]
            assert isinstance(serial, dict), "DEFAULT_CFG['serial'] is a dict"
            port = reserved_serial("DEMO")
            _, other = _write_cfg(
                tmp_path, name="board", serial={**serial, "port": port}, auto_connect=True
            )
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act: what the config picker hands back when the user picks it
                app._on_config_picked(("load", other))
                connected = await until(
                    pilot, lambda: app.is_connected or isinstance(app.screen, PortPicker)
                )

                # Assert
                assert not isinstance(app.screen, PortPicker), "its port is here: no picker"
                assert app.config_path == other, "switched"
                assert connected, "auto_connect found the port by its serial number"
                await until(pilot, lambda: "Loaded config: board" in app._get_screen_text())
                assert "Connected: DEMO" in app._get_screen_text(), "the screen names the device"
                log = Path(app.session_log_path()).read_text(encoding="utf-8")
                assert f"Resolved {port} -> DEMO" in log, "the log keeps how the number resolved"

        _run(scenario)

    @pytest.mark.rule("port-display")
    def test_tooltips_show_the_device_as_port_and_the_number_as_serial(self, app_factory):
        """A serial-number config's tooltips say port = the device, serial # = the number."""

        async def scenario():
            # Arrange: DEMO answers to its own serial number, so no hardware is needed
            serial = default_cfg()["serial"]
            assert isinstance(serial, dict), "DEFAULT_CFG['serial'] is a dict"
            number = reserved_serial("DEMO")
            app, _, _ = app_factory(serial={**serial, "port": number}, auto_connect=True)
            async with app.run_test() as pilot:
                connected = await until(pilot, lambda: app.is_connected)
                assert connected, "auto_connect found DEMO by its serial number"

                # Act
                app._update_title()
                await pilot.pause()

                # Assert: each title-bar tooltip, as the user hovers it
                tooltips = {
                    button: str(app.query_one(f"#title-{button}", Button).tooltip)
                    for button in ("left", "center", "right")
                }
                assert tooltips["left"].startswith("DEMO\n"), (
                    "the port tooltip is titled by the device"
                )
                for button, text in tooltips.items():
                    assert f"= {number}" in text, f"{button}: the serial number is shown"
                for button in ("center", "right"):
                    rows = dict(
                        line.split("=", 1) for line in tooltips[button].splitlines() if "=" in line
                    )
                    rows = {key.strip(): value.strip() for key, value in rows.items()}
                    assert rows["port"] == "DEMO", f"{button}: port is the device, not {number}"
                    assert rows["serial #"] == number, f"{button}: the number is the serial"
                left_rows = dict(
                    line.split("=", 1) for line in tooltips["left"].splitlines() if "=" in line
                )
                left_rows = {key.strip(): value.strip() for key, value in left_rows.items()}
                assert left_rows["Serial #"] == number, (
                    "the port tooltip labels its rows as /port.chip does"
                )

        _run(scenario)

    @pytest.mark.rule("port-display")
    def test_the_label_shows_the_device_while_disconnected(self, app_factory):
        """A serial-number config not yet connected names the device in the title label and the startup line."""

        async def scenario():
            # Arrange: DEMO answers to its own serial number, so no hardware is needed
            serial = default_cfg()["serial"]
            assert isinstance(serial, dict), "DEFAULT_CFG['serial'] is a dict"
            number = reserved_serial("DEMO")
            app, _, _ = app_factory(serial={**serial, "port": number}, auto_connect=False)

            # Act
            async with app.run_test() as pilot:
                await pilot.pause()

                # Assert
                assert not app.is_connected, "nothing connected it"
                label = str(app.query_one("#title-left", Button).label)
                assert label.startswith("DEMO "), f"the label names the device: {label}"
                assert number not in label, "the number belongs in the tooltip, not the label"
                screen = app._get_screen_text()
                assert "press Connect to start" in screen, "the startup line is shown"
                assert number not in screen, "the startup line names the device, not the number"

        _run(scenario)

    def test_load_of_a_port_not_here_asks_for_one(self, app_factory, tmp_path):
        """A config whose port matches nothing attached opens the port picker before switching, from /cfg.load's worker."""
        from serial.tools.list_ports import comports

        if not list(comports()):
            pytest.skip("no ports attached: the load switches with '(no ports found)' instead")

        async def scenario():
            # Arrange
            app, _, path = app_factory()
            serial = default_cfg()["serial"]
            assert isinstance(serial, dict), "DEFAULT_CFG['serial'] is a dict"
            _, other = _write_cfg(tmp_path, name="gone", serial={**serial, "port": "NO-SUCH-SN"})
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                app._on_config_picked(("load", other))
                # The picker sets its tooltips once it is built; closing the
                # app before that fails in its on_mount.
                await until(
                    pilot,
                    lambda: any(
                        button.tooltip
                        for button in app.screen.query("#port-cancel").results(Button)
                    ),
                )

                # Assert
                assert isinstance(app.screen, PortPicker), "nothing matches: the user picks a port"
                assert app.config_path == path, "no switch until a port is picked"

        _run(scenario)

    def test_load_of_a_broken_file_reports_and_stays(self, app_factory, tmp_path):
        """A load result naming an unreadable file answers as /cfg.load does and keeps the current config."""

        async def scenario():
            app, _, path = app_factory()
            broken = tmp_path / "broken.cfg"
            broken.write_text("{not json", encoding="utf-8")
            async with app.run_test() as pilot:
                await pilot.pause()
                app._on_config_picked(("load", str(broken)))
                await until(pilot, lambda: "Cannot load config" in app._get_screen_text())
                assert "Cannot load config" in app._get_screen_text(), "the command's answer"
                assert app.config_path == path, "unchanged"

        _run(scenario)

    def test_new_opens_quick_setup(self, app_factory):
        """A new result opens the quick-setup dialog."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                app._on_config_picked(("new",))
                await pilot.pause()
                assert isinstance(app.screen, QuickSetup)

        _run(scenario)

    def test_edit_opens_the_editor_on_that_file(self, app_factory, tmp_path):
        """An edit result opens the config editor on the named file; an unreadable one reports instead."""

        async def scenario():
            app, _, path = app_factory()
            broken = tmp_path / "broken.cfg"
            broken.write_text("{not json", encoding="utf-8")
            async with app.run_test() as pilot:
                await pilot.pause()
                app._on_config_picked(("edit", path))
                await pilot.pause()
                editor = app.screen
                assert isinstance(editor, ConfigEditor) and editor.config_path == path
                await pilot.press("escape")
                await pilot.pause()
                app._on_config_picked(("edit", str(broken)))
                await pilot.pause()
                assert "Failed to load config" in app._get_screen_text()
                assert len(app.screen_stack) == 1, "no editor for a file that will not load"

        _run(scenario)


def _filename_ready(app) -> bool:
    """A FilenameDialog is up with its OK button laid out, so a click lands (as ``_confirm_ready``)."""
    if not isinstance(app.screen, FilenameDialog):
        return False
    buttons = app.screen.query("#filename-ok")
    return len(buttons) == 1 and buttons.first().region.width > 0


def _error_notes(app) -> list[str]:
    """The error notices on screen now, oldest first: what a dialog's failure shows over it."""
    return [str(note.message) for note in app._notifications if note.severity == "error"]


def _picker_on(app, name: str):
    """The Cfg picker the Cfg button opens, with the config ``name`` highlighted."""

    picker = app._config_picker(app.config_path)
    app.push_screen(picker)
    return picker, name


async def _highlight(pilot, picker, cfg_path: str) -> None:
    """Put the picker's cursor on ``cfg_path``'s row, once its list is mounted."""
    await until(pilot, lambda: bool(picker.query("#picker-list")))
    options = picker.query_one("#picker-list", OptionList)
    ids = [options.get_option_at_index(i).id for i in range(options.option_count)]
    options.highlighted = ids.index(cfg_path)
    await pilot.pause()


def _listed(picker) -> list[str]:
    """The config names the picker lists, in order."""
    options = picker.query_one("#picker-list", OptionList)
    ids = [options.get_option_at_index(i).id for i in range(options.option_count)]
    return [Path(option_id).stem for option_id in ids if option_id]


class TestTitleTooltipsOnHover:
    """The title bar's tooltips are rebuilt when the mouse enters one, so a port that came or went shows as it is now."""

    @pytest.mark.rule("port-display")
    def test_a_board_that_comes_and_goes_shows_at_the_next_hover(self, app_factory):
        """A board that arrives, then leaves, while disconnected shows in the port tooltip at each hover."""

        async def scenario():
            # Arrange: the config names COM8, which is not attached at start
            attached: list[ChipFacts] = []
            board = ChipFacts(
                device="COM8", chip="Espressif USB-Serial/JTAG", serial_number="58E6C5716A84"
            )
            serial = default_cfg()["serial"]
            assert isinstance(serial, dict), "DEFAULT_CFG['serial'] is a dict"
            app, _, _ = app_factory(
                serial={**serial, "port": "COM8"},
                auto_connect=False,
                port_source=lambda: list(attached),
            )
            async with app.run_test() as pilot:
                port_button = app.query_one("#title-left", Button)
                conn_button = app.query_one("#title-right", Button)
                started = await until(
                    pilot, lambda: "no USB chip info available" in str(port_button.tooltip)
                )
                assert started, f"nothing attached at start: {port_button.tooltip}"
                # A hover aims at the button's region as it stands.  The first
                # layout is not the last: fit_title_center then shrinks the title
                # and the port button moves left (x 62 -> 43 at 80 columns), so
                # an early hover lands on the connection button (py311 sweeps,
                # 2026-12-18 and 2026-12-19).
                title_buttons = (port_button, app.query_one("#title-center", Button), conn_button)
                settled = await steady(
                    pilot, lambda: tuple(button.region for button in title_buttons)
                )
                assert all(region.width > 0 for region in settled), (
                    f"the title bar is laid out before the mouse moves: {settled}"
                )

                # Act: the board arrives, then the mouse enters the port button
                attached.append(board)
                entered = await pilot.hover("#title-left")
                arrived = await until(pilot, lambda: "Espressif" in str(port_button.tooltip))

                # Assert
                assert entered, "the hover landed on the port button"
                assert arrived, f"the hover shows the board's chip: {port_button.tooltip}"
                assert "58E6C5716A84" in str(conn_button.tooltip), (
                    "the connection tooltip follows the port too"
                )

                # Act: the board leaves, and the mouse leaves and enters again
                attached.clear()
                left = await pilot.hover("#title-center")
                entered_again = await pilot.hover("#title-left")
                gone = await until(
                    pilot, lambda: "no USB chip info available" in str(port_button.tooltip)
                )

                # Assert
                assert left and entered_again, "the mouse left the port button and entered it again"
                assert gone, f"the next hover shows the board gone: {port_button.tooltip}"

        _run(scenario)


def _seen(app) -> str:
    """The screen on top and the output's last lines: what a failed wait's message shows."""
    tail = app._get_screen_text().splitlines()[-3:]
    return f"{type(app.screen).__name__}, output ends {tail}"


@pytest.mark.rule("config-deleted-once")
class TestConfigPickerActsInPlace:
    """The Cfg picker's Rename and Delete are /cfg.rename and /cfg.delete with
    the picker still open, as the Run and Proto pickers do theirs; the active
    config included."""

    @pytest.fixture(autouse=True)
    def _cfg_root(self, tmp_path, monkeypatch):
        """Config names resolve in the folder the test writes its configs to."""
        monkeypatch.setenv("TERMAPY_CFG_DIR", str(tmp_path))

    def test_rename_keeps_the_picker_open_on_the_new_name(self, app_factory, tmp_path):
        """Rename asks for the name over the picker, then the picker lists and highlights the renamed config."""

        async def scenario():
            from termapy.dialogs import ConfigPicker

            app, _, _ = app_factory()
            _, other = _write_cfg(tmp_path, name="other")
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                picker, _ = _picker_on(app, "other")
                await _highlight(pilot, picker, other)

                # Act
                await pilot.click("#picker-rename")
                asked = await until(pilot, lambda: _filename_ready(app))
                app.screen.query_one("#filename-input", Input).value = "bench"
                await pilot.click("#filename-ok")
                renamed = str(tmp_path / "bench" / "bench.cfg")
                listed = await until(pilot, lambda: "bench" in _listed(picker), seconds=15)

                # Assert
                assert asked, "the new name is asked for"
                assert listed, "the picker lists the renamed config"
                assert isinstance(app.screen, ConfigPicker), "and is still open"
                options = picker.query_one("#picker-list", OptionList)
                assert options.get_option_at_index(options.highlighted).id == renamed, (
                    "with the cursor on it"
                )
                assert not Path(other).parent.exists(), "the old folder moved"

        _run(scenario)

    def test_renaming_the_active_config_loads_it_under_the_new_name(self, app_factory, tmp_path):
        """The session's own config renames from the picker, and the session follows it."""

        async def scenario():
            from termapy.dialogs import ConfigPicker

            app, _, path = app_factory()
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                picker, _ = _picker_on(app, "proj")
                await _highlight(pilot, picker, path)

                # Act
                await pilot.click("#picker-rename")
                await until(pilot, lambda: _filename_ready(app))
                app.screen.query_one("#filename-input", Input).value = "bench"
                await pilot.click("#filename-ok")
                renamed = str(tmp_path / "bench" / "bench.cfg")
                # Two config switches and a reconnect: give a loaded machine time.
                moved = await until(
                    pilot,
                    lambda: app.config_path == renamed and "bench" in _listed(picker),
                    seconds=15,
                )

                # Assert
                assert moved, "the session is on the renamed config, and the picker lists it"
                assert not Path(path).parent.exists(), "nothing of the session stayed in proj/"
                assert isinstance(app.screen, ConfigPicker), "the picker is still open"

        _run(scenario)

    def test_a_rename_that_fails_says_so_over_the_picker(self, app_factory, tmp_path):
        """A rename that fails shows its error over the picker, which keeps the config under its old name (2026-12-22)."""

        async def scenario():
            from termapy.dialogs import ConfigPicker

            app, _, _ = app_factory()
            _, other = _write_cfg(tmp_path, name="other")
            folder = Path(other).parent
            (folder / "other.log").write_text("> hi", encoding="utf-8")
            (folder / "bench.log").mkdir()  # other.log cannot become bench.log
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                picker, _ = _picker_on(app, "other")
                await _highlight(pilot, picker, other)

                # Act
                await pilot.click("#picker-rename")
                await until(pilot, lambda: _filename_ready(app))
                app.screen.query_one("#filename-input", Input).value = "bench"
                await pilot.click("#filename-ok")
                noticed = await until(pilot, lambda: bool(_error_notes(app)), seconds=15)

                # Assert
                notes = _error_notes(app)
                assert noticed, "the failure is shown over the picker, not only behind it"
                assert notes[0].startswith("Rename failed: Nothing renamed: other.log"), notes
                assert isinstance(app.screen, ConfigPicker), "the picker is still open"
                assert "other" in _listed(picker), "and lists the config under its old name"
                assert Path(other).is_file(), "which kept every file"

        _run(scenario)

    def test_a_refused_name_says_why_over_the_picker(self, app_factory, tmp_path):
        """A name no OS allows is refused before any command, with the reason over the picker."""

        async def scenario():
            from termapy.dialogs import ConfigPicker

            app, _, _ = app_factory()
            _, other = _write_cfg(tmp_path, name="other")
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                picker, _ = _picker_on(app, "other")
                await _highlight(pilot, picker, other)

                # Act
                await pilot.click("#picker-rename")
                await until(pilot, lambda: _filename_ready(app))
                app.screen.query_one("#filename-input", Input).value = "con"
                await pilot.click("#filename-ok")
                noticed = await until(pilot, lambda: bool(_error_notes(app)))

                # Assert
                assert noticed, "the reason is shown over the picker"
                assert isinstance(app.screen, ConfigPicker), "the picker is still open"
                assert Path(other).is_file(), "and the config kept its name"

        _run(scenario)

    def test_delete_asks_and_keeps_the_picker_open(self, app_factory, tmp_path):
        """Delete is /cfg.delete: No keeps the config, Yes removes its folder, and the picker stays open."""

        async def scenario():
            from termapy.dialogs import ConfigPicker

            app, _, _ = app_factory()
            _, other = _write_cfg(tmp_path, name="other")
            (Path(other).parent / "run").mkdir()
            (Path(other).parent / "run" / "x.run").write_text("/print hi\n", encoding="utf-8")
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                picker, _ = _picker_on(app, "other")
                await _highlight(pilot, picker, other)

                # Act / Assert -- No first
                await pilot.click("#picker-delete")
                assert await until(pilot, lambda: _confirm_ready(app)), (
                    f"the delete question ({_seen(app)})"
                )
                await pilot.click("#confirm-no")
                declined = await until(
                    pilot,
                    lambda: (
                        isinstance(app.screen, ConfigPicker)
                        and "Config not deleted: other" in app._get_screen_text()
                    ),
                )
                assert declined, f"No is reported and the picker is back ({_seen(app)})"
                assert Path(other).exists(), "No keeps the config"

                # Act / Assert -- then Yes
                await _highlight(pilot, picker, other)
                await pilot.click("#picker-delete")
                assert await until(pilot, lambda: _confirm_ready(app)), (
                    f"the delete question again ({_seen(app)})"
                )
                await pilot.click("#confirm-yes")
                gone = await until(pilot, lambda: "other" not in _listed(picker))
                assert gone, f"the picker no longer lists it ({_seen(app)})"
                assert not Path(other).parent.exists(), "Yes deletes the whole folder"
                assert isinstance(app.screen, ConfigPicker), "and the picker is still open"

        _run(scenario)

    def test_deleting_the_active_config_leaves_no_config_loaded(self, app_factory):
        """The session's own config goes after the yes, and the session is where a start finding none is."""

        async def scenario():
            from termapy.dialogs import ConfigPicker

            app, _, path = app_factory()
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                picker, _ = _picker_on(app, "proj")
                await _highlight(pilot, picker, path)

                # Act
                await pilot.click("#picker-delete")
                assert await until(pilot, lambda: _confirm_ready(app)), (
                    f"the delete question ({_seen(app)})"
                )
                await pilot.click("#confirm-yes")
                # A config switch and a delete: give a loaded machine time.
                unloaded = await until(pilot, lambda: not Path(path).parent.exists(), seconds=15)

                # Assert
                assert unloaded, f"the folder is gone ({_seen(app)})"
                assert app.config_path == "", "no config is loaded"
                assert isinstance(app.screen, ConfigPicker), "the picker stays open to load another"

        _run(scenario)


class TestARefreshAfterThePickerCloses:
    """A rename's or delete's refresh runs when its worker finishes, which can be as
    the picker closes (Escape, or the app shutting down): it then does nothing."""

    @pytest.mark.rule("dialog-result-checks-still-open")
    def test_the_config_pickers_refresh_while_it_closes_does_nothing(self, app_factory):
        """Each step of the Cfg picker's close takes a late refresh, and none raises (py312 sweep, 2026-12-18)."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                picker, _ = _picker_on(app, "proj")
                await until(pilot, lambda: bool(picker.query("#picker-list")))

                # Act
                landed = await call_while_closing(picker, lambda: picker._refresh(None))

                # Assert
                assert landed > 1, "refreshes landed while the picker closed, not only after"
                assert not picker.query("*"), "the picker closed"

        _run(scenario)

    @pytest.mark.rule("dialog-result-checks-still-open")
    def test_the_run_pickers_refresh_while_it_closes_does_nothing(self, app_factory):
        """Each step of the Run picker's close takes a late refresh, and none raises: the Proto picker's is the same."""

        async def scenario():
            app, _, path = app_factory()
            _write_scripts(path, x="/print hi\n")
            async with app.run_test(size=(140, 40)) as pilot:
                await pilot.pause()
                app._btn_scripts()
                await until(pilot, lambda: isinstance(app.screen, ScriptPicker))
                picker = app.screen
                await until(pilot, lambda: bool(picker.query("#script-list")))

                # Act
                landed = await call_while_closing(picker, lambda: picker._refresh(None))

                # Assert
                assert landed > 1, "refreshes landed while the picker closed, not only after"
                assert not picker.query("*"), "the picker closed"

        _run(scenario)


# ── script picker results ────────────────────────────────────────────────────


class TestScriptPickedDelete:
    @pytest.mark.rule("one-handler-per-command")
    def test_the_pickers_delete_is_run_delete(self, app_factory):
        """The Run picker's Delete is /run.delete, which asks, deletes and recounts the Scripts; the picker stays open."""

        async def scenario():
            app, _, path = app_factory()
            _write_scripts(path, x="/print hi\n", y="/print hi\n")
            run = Path(path).parent / "run"

            def _scripts_tooltip() -> str:
                return str(app.query_one("#btn-scripts").tooltip)

            async with app.run_test(size=(140, 40)) as pilot:
                await pilot.pause()
                assert "2 available" in _scripts_tooltip(), "precondition: two scripts counted"
                app._btn_scripts()
                await pilot.pause()
                picker = app.screen
                assert isinstance(picker, ScriptPicker), "the Run button's picker is open"

                # Act -- delete one, answering the command's question yes
                await pilot.click("#script-delete")
                asked = await until(pilot, lambda: _confirm_ready(app))
                await pilot.click("#confirm-yes")
                one_left = await until(pilot, lambda: len(list(run.glob("*.run"))) == 1)
                refreshed = await until(
                    pilot,
                    lambda: (
                        app.screen is picker
                        and picker.query_one("#script-list", OptionList).option_count == 2
                    ),
                )
                recounted = await until(pilot, lambda: "1 available" in _scripts_tooltip())

                # Assert
                assert asked, "the command asks before deleting a script someone wrote"
                assert one_left, "Yes deletes one script"
                assert refreshed, (
                    "the picker is back in front, listing the one left under its header"
                )
                assert recounted, "folder_changed refreshes the Scripts tooltip"

        _run(scenario)

    @pytest.mark.rule("one-handler-per-command")
    def test_the_proto_pickers_rename_stays_open_on_the_new_name(self, app_factory):
        """The Proto picker's Rename is /proto.rename; the picker stays open with the new name highlighted."""

        async def scenario():
            app, _, path = app_factory()
            proto = Path(path).parent / "proto"
            proto.mkdir()
            (proto / "old.pro").write_text("# x\n", encoding="utf-8")

            async with app.run_test(size=(140, 40)) as pilot:
                await pilot.pause()
                app._btn_proto()
                await pilot.pause()
                picker = app.screen
                assert isinstance(picker, ProtoPicker), "the Proto button's picker is open"

                # Act
                await pilot.click("#proto-rename")
                prompted = await until(pilot, lambda: isinstance(app.screen, FilenameDialog))
                assert prompted, "Rename asks for the new name"
                dialog = app.screen
                assert isinstance(dialog, FilenameDialog), "the name dialog is in front"
                dialog.query_one("#filename-input", Input).value = "new"
                # OK and Enter both run submit(), as test_dialogs.py pins; calling it
                # keeps a click that lands before the dialog's layout under load
                # from deciding a test about the picker.
                dialog.submit()
                renamed = await until(pilot, lambda: (proto / "new.pro").exists(), seconds=15)
                back = await until(pilot, lambda: app.screen is picker, seconds=15)
                # The picker re-lists its folder once /proto.rename has finished,
                # a beat after it is in front again.
                ol = picker.query_one("#proto-list", OptionList)
                await until(pilot, lambda: _highlighted_name(ol) == "new.pro", seconds=15)

                # Assert
                assert renamed, "and /proto.rename keeps the .pro"
                assert back, "the picker is in front again"
                assert _highlighted_name(ol) == "new.pro", "on the renamed script"

        _run(scenario)

    @pytest.mark.rule("one-handler-per-command")
    @pytest.mark.rule("config-deleted-once")
    def test_the_proto_pickers_failed_rename_says_so(self, app_factory):
        """A /proto.rename that fails shows its error over the Proto picker, which stays open."""

        async def scenario():
            app, _, path = app_factory()
            proto = Path(path).parent / "proto"
            proto.mkdir()
            (proto / "old.pro").write_text("# x\n", encoding="utf-8")
            (proto / "new.pro").write_text("# y\n", encoding="utf-8")

            async with app.run_test(size=(140, 40)) as pilot:
                await pilot.pause()
                app._btn_proto()
                await pilot.pause()
                picker = app.screen
                assert isinstance(picker, ProtoPicker), "the Proto button's picker is open"
                ol = picker.query_one("#proto-list", OptionList)
                listed = await until(pilot, lambda: ol.option_count >= 2)
                assert listed, "both files are listed"
                names = [_option_name(ol, i) for i in range(ol.option_count)]
                ol.highlighted = names.index("old.pro")

                # Act -- rename old.pro onto new.pro, which is taken
                await pilot.click("#proto-rename")
                prompted = await until(pilot, lambda: isinstance(app.screen, FilenameDialog))
                assert prompted, "Rename asks for the new name"
                dialog = app.screen
                assert isinstance(dialog, FilenameDialog), "the name dialog is in front"
                dialog.query_one("#filename-input", Input).value = "new"
                dialog.submit()
                noticed = await until(pilot, lambda: bool(_error_notes(app)), seconds=15)

                # Assert
                assert noticed, "the failure is shown over the picker"
                assert "File already exists: new.pro" in _error_notes(app)[0], _error_notes(app)
                assert app.screen is picker, "the picker is in front again"
                assert (proto / "old.pro").is_file(), "and the file kept its name"

        _run(scenario)

    def test_the_command_alone_still_deletes(self, app_factory):
        """With no picker, /run.delete is the same command the button runs: it asks, deletes and recounts the Scripts button."""

        async def scenario():
            app, _, path = app_factory()
            _write_scripts(path, x="/print hi\n")
            script = Path(path).parent / "run" / "x.run"

            def _scripts_tooltip() -> str:
                return str(app.query_one("#btn-scripts").tooltip)

            async with app.run_test() as pilot:
                await pilot.pause()
                assert "1 available" in _scripts_tooltip(), "precondition: one script counted"

                # Act
                app._dispatch_on_thread(f"/run.delete {script.name}")
                asked = await until(pilot, lambda: _confirm_ready(app))
                await pilot.click("#confirm-yes")
                gone = await until(pilot, lambda: not script.exists())
                recounted = await until(pilot, lambda: "empty" in _scripts_tooltip())

                # Assert
                assert asked, "the command asks before deleting a script someone wrote"
                assert gone, "Yes deletes the script"
                assert recounted, "folder_changed refreshes the Scripts tooltip"

        _run(scenario)


# ── headless --proto ─────────────────────────────────────────────────────────


_AT_PASS = (
    'frame_gap_ms = "50ms"\n\n[[test]]\nname = "AT"\nsend = \'"AT\\r"\'\nexpect = \'"OK\\r\\n"\'\n'
)
_AT_FAIL = (
    'frame_gap_ms = "50ms"\n\n[[test]]\nname = "AT"\nsend = \'"AT\\r"\'\nexpect = \'"NO\\r\\n"\'\n'
)


def _write_pro(cfg_path: str, name: str, text: str) -> None:
    folder = Path(cfg_path).parent / "proto"
    folder.mkdir(exist_ok=True)
    (folder / f"{name}.pro").write_text(text, encoding="utf-8")


class TestHeadlessProto:
    """``termapy --proto`` is a function call away: its ``ProtoArgs`` record in, an exit code out."""

    def test_a_passing_script_exits_zero_with_a_summary(self, tmp_path, capsys):
        """Every test passing prints one summary line and exits 0."""
        from termapy.app import _run_proto_headless

        _, path = _write_cfg(tmp_path)
        _write_pro(path, "smoke", _AT_PASS)
        with pytest.raises(SystemExit) as exit_info:
            _run_proto_headless(ProtoArgs(proto="smoke", config=path))
        assert exit_info.value.code == 0
        assert "1/1 PASS" in capsys.readouterr().out

    def test_a_failing_script_exits_one(self, tmp_path, capsys):
        """A failed test turns the summary to FAIL and the exit code to 1."""
        from termapy.app import _run_proto_headless

        _, path = _write_cfg(tmp_path)
        _write_pro(path, "smoke", _AT_FAIL)
        with pytest.raises(SystemExit) as exit_info:
            _run_proto_headless(ProtoArgs(proto="smoke", config=path))
        assert exit_info.value.code == 1
        assert "0/1 FAIL" in capsys.readouterr().out

    def test_a_missing_script_exits_two(self, tmp_path, capsys):
        """A script that is not in proto/ is a usage error: message on stderr, exit 2."""
        from termapy.app import _run_proto_headless

        _, path = _write_cfg(tmp_path)
        with pytest.raises(SystemExit) as exit_info:
            _run_proto_headless(ProtoArgs(proto="nope", config=path))
        assert exit_info.value.code == 2
        assert "proto file not found" in capsys.readouterr().err

    def test_an_unreadable_config_exits_two(self, tmp_path, capsys):
        """A config that will not load is reported on stderr with exit 2."""
        from termapy.app import _run_proto_headless

        broken = tmp_path / "broken.cfg"
        broken.write_text("{not json", encoding="utf-8")
        with pytest.raises(SystemExit) as exit_info:
            _run_proto_headless(ProtoArgs(proto="smoke", config=str(broken)))
        assert exit_info.value.code == 2
        assert "failed to load config" in capsys.readouterr().err


class TestSessionLogFollowsConfig:
    """The session log is the active config's history, so a switch moves it.

    Until 2026-10-18 a switch kept writing to the FIRST config's log for
    the whole session, while ``/log.*`` and the Log button named the new
    config's, so the log a user opened stayed empty.
    """

    @staticmethod
    def _text(path) -> str:
        log = Path(path)
        return log.read_text(encoding="utf-8") if log.exists() else ""

    def test_a_switch_moves_the_log_to_the_new_config(self, app_factory, tmp_path):
        """After A -> B a typed line lands in B's log, not A's, and A says where it went."""

        async def scenario():
            app, _, _ = app_factory(name="first")
            async with app.run_test() as pilot:
                await pilot.pause()
                first_log = app.session_log_path()
                second_cfg, second_path = _write_cfg(tmp_path, name="second")

                # Act
                app._switch_config(second_cfg, second_path)
                await pilot.pause()
                await _submit(pilot, "/print after-the-switch")
                second_log = app.session_log_path()
                await until(pilot, lambda: "after-the-switch" in self._text(second_log))

                # Assert
                assert second_log != first_log, "each config has its own log"
                assert "after-the-switch" in self._text(second_log), "the session writes B's log"
                assert "after-the-switch" not in self._text(first_log), "and no longer A's"
                assert "Switched to config: second" in self._text(first_log), (
                    "A's log says where the session went"
                )
                assert "Session Start" in self._text(second_log), "B's log opens with its marker"

        asyncio.run(scenario())

    def test_switching_back_reopens_the_first_log(self, app_factory, tmp_path):
        """A -> B -> A: the line after returning is in A's log again, and B says so."""

        async def scenario():
            app, _, _ = app_factory(name="first")
            async with app.run_test() as pilot:
                await pilot.pause()
                first_log = app.session_log_path()
                second_cfg, second_path = _write_cfg(tmp_path, name="second")
                app._switch_config(second_cfg, second_path)
                await pilot.pause()
                second_log = app.session_log_path()
                # A fresh dict, as a real switch loads one from disk: the
                # app owns the dict it booted with.
                first_again, first_path = _write_cfg(tmp_path, name="first")

                # Act
                app._switch_config(first_again, first_path)
                await pilot.pause()
                await _submit(pilot, "/print back-in-first")
                await until(pilot, lambda: "back-in-first" in self._text(first_log))

                # Assert
                assert app.session_log_path() == first_log, "the log is A's again"
                assert "back-in-first" in self._text(first_log), (
                    "the line after returning is in A's"
                )
                assert "back-in-first" not in self._text(second_log), "not in B's"
                assert "Switched to config: first" in self._text(second_log), (
                    "B's log says where the session went"
                )

        asyncio.run(scenario())

    def test_every_session_start_has_its_end(self, app_factory, tmp_path):
        """A switch ends A's log after its Switched line, and the exit ends B's, one end per start."""

        async def scenario():
            app, _, _ = app_factory(name="first")
            async with app.run_test() as pilot:
                await pilot.pause()
                first_log = app.session_log_path()
                second_cfg, second_path = _write_cfg(tmp_path, name="second")

                # Act -- switch, then leave the context: the app exits
                app._switch_config(second_cfg, second_path)
                await pilot.pause()
                second_log = app.session_log_path()

            # Assert
            first = self._text(first_log).splitlines()
            second = self._text(second_log).splitlines()
            assert "Switched to config: second" in first[-2], "A says where the session went"
            assert "Session End" in first[-1], "and then that it ended there"
            assert "Session End" in second[-1], "the exit ends the log the session is in"
            for lines in (first, second):
                starts = sum("Session Start" in line for line in lines)
                ends = sum("Session End" in line for line in lines)
                assert starts == ends == 1, "each log: one start, one end"

        asyncio.run(scenario())

    @pytest.mark.rule("prestart-before-start")
    def test_startup_load_report_is_in_the_session_log(self, app_factory):
        """The log opens at pre-start, so the startup load table is in it."""

        async def scenario():
            app, _, path = app_factory(name="first")
            plugin = Path(path).parent / "plugin"
            plugin.mkdir()
            (plugin / "hello.py").write_text(
                "from termapy.plugins import CmdResult, Command\n\n\n"
                "def _handler(ctx, args):\n"
                '    return CmdResult.ok(value="")\n\n\n'
                'COMMAND = Command(name="hello", help="test", handler=_handler)\n',
                encoding="utf-8",
            )
            async with app.run_test() as pilot:
                await pilot.pause()
                log = app.session_log_path()

                # Act
                await until(pilot, lambda: "Loaded - 1 file" in self._text(log))

                # Assert
                logged = self._text(log)
                assert logged.index("Session Start") < logged.index("Loaded - 1 file"), (
                    "the log was open before the config load printed its table"
                )
                assert "plugin/hello.py" in logged, "the table's rows are logged too"

        asyncio.run(scenario())

    @pytest.mark.skipif(sys.platform == "darwin", reason="macOS VS Code passes Ctrl keys through")
    def test_vscode_tip_shows_once_and_is_logged(self, app_factory, tmp_path, monkeypatch):
        """The VS Code tip is first on screen once per run, not again on a switch, and all of it is logged."""
        monkeypatch.setenv("TERM_PROGRAM", "vscode")

        def screen(app) -> list[str]:
            return [strip.text.strip() for strip in app.query_one("#output", RichLog).lines]

        async def scenario():
            app, _, _ = app_factory(name="first")
            async with app.run_test() as pilot:
                await pilot.pause()
                first_log = app.session_log_path()
                at_start = screen(app)
                second_cfg, second_path = _write_cfg(tmp_path, name="second")

                # Act -- a switch clears the pane; the tip must not come back
                app._switch_config(second_cfg, second_path)
                await pilot.pause()
                after_switch = screen(app)

                # Assert
                tips = [line for line in at_start if line.startswith("VS Code detected")]
                assert len(tips) == 1, "shown once at start"
                assert at_start[1].startswith("VS Code detected"), "first on screen, under its rule"
                assert not any(line.startswith("VS Code detected") for line in after_switch), (
                    "once per run, not once per config load"
                )
                logged = self._text(first_log)
                assert "VS Code detected: F-keys" in logged, "the tip is in the log"
                assert "Other:       Alt+P=palette" in logged, "every line of it, not a summary"
                assert "Files:       a click opens *.py" in logged, (
                    "it names the files a click opens in VS Code (spec CFG-VSCODE)"
                )

        asyncio.run(scenario())

    def test_configs_sharing_one_log_file_keep_it_open(self, app_factory, tmp_path):
        """Two configs naming one log_file: the switch keeps the file, with no second marker."""

        async def scenario():
            shared = tmp_path / "shared.log"
            app, _, _ = app_factory(name="first", log_file=str(shared))
            async with app.run_test() as pilot:
                await pilot.pause()
                second_cfg, second_path = _write_cfg(tmp_path, name="second", log_file=str(shared))

                # Act
                app._switch_config(second_cfg, second_path)
                await pilot.pause()
                await _submit(pilot, "/print still-shared")
                await until(pilot, lambda: "still-shared" in self._text(shared))

                # Assert
                logged = self._text(shared)
                assert "still-shared" in logged, "the session still writes the shared file"
                assert logged.count("Session Start") == 1, "one file, one session marker"
                assert "Switched to config" not in logged, "no switch trace when the log stays"

        asyncio.run(scenario())


class TestJsonEnvelopeInThePane:
    """A --json command answers in the TUI with its envelope alone (registry envelope-is-the-whole-answer)."""

    @pytest.mark.rule("envelope-is-the-whole-answer")
    def test_help_json_prints_no_row_beside_the_envelope(self, app_factory):
        """/help --json: the command rows reach output_lines, and no row is printed as a pane line of its own."""

        async def scenario():
            app, _, _ = app_factory(quiet_start=True)
            async with app.run_test(size=(140, 60)) as pilot:
                await pilot.pause()

                # Act
                await _submit(pilot, "/help --json")
                await until(pilot, lambda: any('"output_lines"' in line for line in _screen(app)))
                lines = _screen(app)

                # Assert -- a row printed as prose starts the line; inside the envelope it is a quoted string
                prose_rows = [line for line in lines if line.startswith("  /help ")]
                assert prose_rows == [], f"help rows printed beside the envelope: {prose_rows}"
                assert any('"' in line and "/help " in line for line in lines), (
                    "the rows are inside the envelope"
                )

        asyncio.run(scenario())


class TestLogStartStop:
    """/log.stop closes the session log until /log.start, and a delete leaves it stopped.

    Until 2026-10-30 there was no stop, and a /log.delete silently ended
    the log until the next config switch.
    """

    @staticmethod
    def _text(path) -> str:
        log = Path(path)
        return log.read_text(encoding="utf-8") if log.exists() else ""

    @staticmethod
    async def _type(pilot, text: str, shows: str) -> bool:
        """Submit ``text`` and wait for a screen line starting ``shows``, so the next command runs after it."""
        await _submit(pilot, text)
        return await until(
            pilot, lambda: any(line.strip().startswith(shows) for line in _screen(pilot.app))
        )

    def test_stop_then_start_leaves_a_marked_gap(self, app_factory):
        """What runs between /log.stop and /log.start never reaches the log; a marker stands at each end."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                log = app.session_log_path()

                # Act
                await self._type(pilot, "/print before-stop", "before-stop")
                await self._type(pilot, "/log.stop", "Log stopped")
                await self._type(pilot, "/print while-stopped", "while-stopped")
                await self._type(pilot, "/log.start", "Log started")
                await self._type(pilot, "/print after-start", "after-start")
                await until(pilot, lambda: "after-start" in self._text(log))

                # Assert
                logged = self._text(log)
                actual = [
                    logged.find(mark)
                    for mark in ("before-stop", "Log Stopped", "Log Started", "after-start")
                ]
                assert -1 not in actual and actual == sorted(actual), (
                    f"the gap's markers stand between the lines around it: {actual}"
                )
                assert "while-stopped" not in logged, "nothing is written while stopped"

        asyncio.run(scenario())

    def test_a_second_stop_or_start_changes_nothing_and_says_so(self, app_factory):
        """Twice in a row: the second /log.stop and /log.start each say the state and add no marker."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                log = app.session_log_path()
                steps = [
                    ("/log.stop", "Log stopped"),
                    ("/log.stop", "Log already stopped."),
                    ("/log.start", "Log started"),
                    ("/log.start", "Log already running"),
                ]

                # Act
                shown = [await self._type(pilot, text, shows) for text, shows in steps]
                await self._type(pilot, "/print all-done", "all-done")
                await until(pilot, lambda: "all-done" in self._text(log))

                # Assert
                assert shown == [True] * len(steps), f"each answer reaches the screen: {shown}"
                logged = self._text(log)
                actual = (logged.count("Log Stopped"), logged.count("Log Started"))
                assert actual == (1, 1), "one marker at each end of the one gap"

        asyncio.run(scenario())

    @pytest.mark.rule("LOG-FINGERPRINT")
    def test_the_fingerprint_reply_links_the_log(self, app_factory):
        """/log.fingerprint's reply names the session log, and a click on it opens the log."""

        def log_links(app) -> int:
            # On a desktop the click edits the log; with none (CI's runners) it prints it.
            name = app.session_log_path().name
            return sum(
                link.command == "edit.log" or link.command.endswith(name)
                for link in app._links.values()
            )

        async def scenario():
            app, _, _ = app_factory(quiet_start=True)
            # Wide enough that the reply is one line, its path in full.
            async with app.run_test(size=(200, 40)) as pilot:
                await pilot.pause()
                log = app.session_log_path()
                before = log_links(app)

                # Act -- the command times a CPU check, so under a loaded suite
                # it can take seconds; wait for it to end, so the app closes idle.
                await self._type(pilot, "/log.fingerprint", "Fingerprint written to")
                await until(pilot, lambda: log_links(app) > before and not app._busy, seconds=20)

                # Assert
                line = next(
                    line.strip()
                    for line in _screen(app)
                    if line.strip().startswith("Fingerprint written to")
                )
                assert log.name in line and line.endswith("lines)."), line
                assert log_links(app) == before + 1, "the log's path is a link to the log"
                assert "=== Termapy session fingerprint ===" in self._text(log)
                pane = "\n".join(_screen(app))
                assert "=== Termapy session fingerprint ===" not in pane, "the page went to the log"

        asyncio.run(scenario())

    @pytest.mark.rule("LOG-FINGERPRINT")
    def test_with_no_config_the_fingerprint_shows_on_screen(self, app_factory):
        """With no config loaded, /log.fingerprint shows the page and says there is no session log."""

        async def scenario():
            app, _, _ = app_factory(quiet_start=True)
            async with app.run_test(size=(200, 40)) as pilot:
                # Arrange -- the state after an unload
                await pilot.pause()
                app._unload()
                await until(pilot, lambda: app.config_path == "")
                assert app.session_log_path() is None, "no config, no session log"

                # Act -- the CPU check can take seconds under a loaded suite
                await self._type(pilot, "/log.fingerprint", "No session log until")
                await until(
                    pilot,
                    lambda: "=== end fingerprint ===" in "\n".join(_screen(app)) and not app._busy,
                    seconds=20,
                )

                # Assert
                pane = "\n".join(_screen(app))
                assert "No session log until a config is loaded" in pane, pane
                assert "Fingerprint written to" not in pane, "nothing was written"
                assert "=== Termapy session fingerprint ===" in pane, "the page is on screen"

        asyncio.run(scenario())

    def test_a_switch_while_stopped_opens_no_log(self, app_factory, tmp_path):
        """Stopped lasts through a config switch; /log.start then opens the new config's log."""

        async def scenario():
            app, _, _ = app_factory(name="first")
            async with app.run_test() as pilot:
                await pilot.pause()
                first_log = app.session_log_path()
                await self._type(pilot, "/log.stop", "Log stopped")
                second_cfg, second_path = _write_cfg(tmp_path, name="second")

                # Act
                app._switch_config(second_cfg, second_path)
                await pilot.pause()
                second_log = app.session_log_path()
                await self._type(pilot, "/print in-second", "in-second")
                await self._type(pilot, "/log.start", "Log started")
                await self._type(pilot, "/print second-logged", "second-logged")
                await until(pilot, lambda: "second-logged" in self._text(second_log))

                # Assert
                second = self._text(second_log)
                assert "in-second" not in second, "the switch opened no log while stopped"
                assert "in-second" not in self._text(first_log), "nor kept writing the first"
                assert "Log Started" in second, "/log.start opened the second config's log"
                assert "second-logged" in second, "and the session writes it"

        asyncio.run(scenario())

    def test_a_delete_leaves_the_log_stopped_until_start(self, app_factory):
        """After /log.delete nothing recreates the file; /log.start begins a new one at its marker."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                log = app.session_log_path()
                assert log is not None and log.exists(), "the TUI keeps a log"

                # Act
                await self._type(pilot, "/log.delete", "Deleted")
                await self._type(pilot, "/print after-delete", "after-delete")
                recreated = log.exists()
                await self._type(pilot, "/log.start", "Log started")
                await self._type(pilot, "/print new-log", "new-log")
                await until(pilot, lambda: "new-log" in self._text(log))

                # Assert
                assert recreated is False, "nothing recreated the file while stopped"
                lines = self._text(log).splitlines()
                assert "Log Started" in lines[0], "the new file begins at /log.start"
                assert "after-delete" not in "\n".join(lines), "the stopped stretch is not in it"

        asyncio.run(scenario())

    @pytest.mark.skipif(
        sys.platform != "win32", reason="only Windows refuses to delete an open file"
    )
    def test_a_delete_refused_by_another_holder_keeps_logging(self, app_factory):
        """A second termapy on the same config holds the log open: the delete fails and the log runs on.

        Found 2026-10-30 by hand: the delete stopped the log first, so the
        failure left it silently stopped.
        """

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                log = app.session_log_path()
                assert log is not None and log.exists(), "the TUI keeps a log"
                other_window = open(log, encoding="utf-8")

                # Act
                try:
                    await self._type(pilot, "/log.delete", "Error: Delete failed")
                    await self._type(pilot, "/print still-logged", "still-logged")
                    await until(pilot, lambda: "still-logged" in self._text(log))
                finally:
                    other_window.close()

                # Assert
                assert log.exists(), "the delete was refused"
                assert "still-logged" in self._text(log), "and the log is still written"

        asyncio.run(scenario())


# ── Clickable output ────────────────────────────────────────────────────────


def _screen(app) -> list[str]:
    """The output pane's lines as text."""
    return [strip.text for strip in app.query_one("#output", RichLog).lines]


def _text_offset(app, text: str) -> tuple[int, int]:
    """The output pane offset of the first visible occurrence of ``text``."""
    log = app.query_one("#output", RichLog)
    lines = _screen(app)
    index = next(i for i, line in enumerate(lines) if text in line)
    x = log.content_region.x - log.region.x + lines[index].index(text) + 1
    y = log.content_region.y - log.region.y + index - round(log.scroll_offset.y)
    return x, y


def _option_name(option_list: OptionList, index: int) -> str:
    """The file name of a picker list's row ``index``; empty for a header row."""
    option_id = option_list.get_option_at_index(index).id
    return Path(str(option_id)).name if option_id else ""


def _highlighted_name(option_list: OptionList) -> str:
    """The file name of a picker list's highlighted row; empty while the list is being refilled."""
    if option_list.option_count == 0:
        return ""
    return Path(str(option_list.get_option_at_index(option_list.highlighted or 0).id)).name


async def _settled(pilot, app, polls: int = 3) -> None:
    """Wait until the output pane stops growing, so an offset computed from it still holds.

    A help page arrives in pieces; clicking while it still scrolls hits the
    wrong line.  Found 2026-10-31 under tox's parallel load, where a click
    on a help link landed between links and ran nothing.
    """
    await steady(pilot, lambda: len(_screen(app)), polls)


async def _click_text(pilot, app, text: str) -> None:
    """Click the first visible occurrence of ``text`` in the output pane, once it has settled."""
    await _settled(pilot, app)
    await pilot.click("#output", offset=_text_offset(app, text))
    await pilot.pause()


async def _click_until(pilot, app, text: str, done, tries: int = 3) -> None:
    """Click ``text`` until ``done()`` holds, at most ``tries`` times.

    Under load a click can land between links and run nothing; another click
    is then harmless, while a click on the wrong link still fails the
    caller's check.  Each try waits ``until``'s whole window first, so a slow
    click that did land is never repeated.  It returns once the command the
    click ran has finished: a test that leaves ``run_test`` while it is still
    busy tears the screen down under its busy-look timer, which then fails
    looking for the prompt.
    """
    for _ in range(tries):
        await _click_text(pilot, app, text)
        if await until(pilot, done):
            break
    await until(pilot, lambda: not getattr(app, "_busy", False), seconds=15)


async def _hover_text(pilot, app, text: str) -> None:
    """Rest the mouse on the first visible occurrence of ``text`` in the output pane."""
    await pilot.hover("#output", offset=_text_offset(app, text))
    await pilot.pause()


@pytest.mark.rule("links-are-data")
class TestClickableOutput:
    """A clicked list entry runs as if typed; links live in a bounded table."""

    def test_clicking_a_listed_script_runs_it_twice_like_typing(self, app_factory):
        """A click on /run.list's NAME runs the script, echoed and into history, and again on a second click."""

        async def scenario():
            app, _, path = app_factory(quiet_start=True)
            _write_scripts(path, hello="/print clicked-ok\n")
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                await _submit(pilot, "/run.list")
                await until(pilot, lambda: any("hello.run" in line for line in _screen(app)))

                # Act
                await _click_until(
                    pilot,
                    app,
                    "hello.run",
                    lambda: sum("clicked-ok" in line for line in _screen(app)) == 1,
                )
                await until(pilot, lambda: not app._busy)
                await _click_until(
                    pilot,
                    app,
                    "hello.run",
                    lambda: sum("clicked-ok" in line for line in _screen(app)) == 2,
                )

                # Assert
                runs = sum("clicked-ok" in line for line in _screen(app))
                assert runs == 2, "each click runs the script, the second as well as the first"
                assert app.history[-1] == "/run hello.run", "the click went into history as typed"

        asyncio.run(scenario())

    def test_the_link_under_a_shortened_state_answer_runs_the_command(self, app_factory):
        """CURRENT STATE stops at twenty lines; the link under it runs the command, as typed, for the whole answer."""

        async def scenario():
            from termapy.plugins import CmdResult, Command

            def long_answer(ctx, args):
                """Answer more lines than the page shows."""
                return CmdResult.ok(value="\n".join(f"row{i}" for i in range(25)))

            app, _, _ = app_factory()
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                app.repl.register_hook(
                    Command(name="longstate", help="h", handler=long_answer, state=True)
                )
                app._submit_line("/help longstate")
                await until(pilot, lambda: not app._busy, seconds=5.0)
                link_id = next(
                    link_id
                    for link_id, link in app._links.items()
                    if link.run and link.command == "longstate"
                )

                # Act
                app.action_click_link(link_id)
                await until(pilot, lambda: not app._busy and app.history[-1] == "/longstate")

                # Assert
                assert app.history[-1] == "/longstate", "the click ran it, into history as typed"

        asyncio.run(scenario())

    def test_a_prefill_link_fills_the_input_and_runs_nothing(self, app_factory):
        """A prefill link puts its command, with the prefix, in the input line for Enter."""

        async def scenario():
            from termapy.plugins.views import Link

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                link_id = app._register_link(Link("dev.use part", run=False))

                # Act
                app.action_click_link(link_id)
                await pilot.pause()

                # Assert
                actual = app.query_one("#cmd", Input).value
                assert actual == "/dev.use part ", (
                    "the command waits in the input line, a space after it"
                )
                assert "/dev.use part" not in app.history, "nothing ran"

        asyncio.run(scenario())

    def test_a_typo_errors_fix_runs_when_it_only_shows(self, app_factory):
        """A did-you-mean for a command that only shows (/help) runs on a click, as typed."""

        async def scenario():
            app, _, _ = app_factory(quiet_start=True)
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                await _submit(pilot, "/held")
                await until(
                    pilot, lambda: any("did you mean /help?" in line for line in _screen(app))
                )

                # Act
                await _click_until(
                    pilot,
                    app,
                    "/help?",
                    lambda: any("-- Terminal (" in line for line in _screen(app)),
                )

                # Assert
                assert app.history[-1] == "/help", "the click ran the fixed command, into history"

        asyncio.run(scenario())

    def test_a_typo_errors_fix_waits_when_it_acts(self, app_factory):
        """A did-you-mean for a command that acts (/run) fills the input with the fixed line and runs nothing."""

        async def scenario():
            app, _, _ = app_factory(quiet_start=True)
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                await _submit(pilot, "/rnu welcome")
                await until(
                    pilot, lambda: any("did you mean /run?" in line for line in _screen(app))
                )

                # Act
                await _click_text(pilot, app, "/run?")
                await pilot.pause()

                # Assert
                actual = app.query_one("#cmd", Input).value
                assert actual == "/run welcome ", "the fixed command waits in the input line"
                assert "/run welcome" not in app.history, "nothing ran"

        asyncio.run(scenario())

    def test_an_expired_link_says_so(self, app_factory):
        """A click on a link no longer in the table runs nothing and tells the user why."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                app.action_click_link(10**9)
                await pilot.pause()

                # Assert
                assert any("That link has expired" in line for line in _screen(app)), (
                    "an old link is never a silent no-op"
                )

        asyncio.run(scenario())

    def test_the_link_table_stays_bounded(self, app_factory):
        """Registering far more links than the limit keeps only the newest, the oldest gone."""

        async def scenario():
            from termapy.plugins.views import Link

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                ids = [app._register_link(Link(f"x {n}")) for n in range(app._LINK_LIMIT + 50)]

                # Assert
                assert len(app._links) == app._LINK_LIMIT, "a long session holds a bounded table"
                assert ids[0] not in app._links and ids[-1] in app._links, "the oldest go first"

        asyncio.run(scenario())

    def test_text_that_looks_like_a_link_stays_text(self, app_factory):
        """Output carrying click markup prints it literally: only a view's column makes a link."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                bait = "[@click=app.click_link(0)]bait[/]"

                # Act
                app.repl.ctx.io.output(bait)
                await pilot.pause()

                # Assert
                log = app.query_one("#output", RichLog)
                line = next(strip for strip in log.lines if "bait" in strip.text)
                assert bait in line.text, "the markup is shown as characters"
                metas = [segment.style.meta for segment in line if segment.style]
                assert not any("@click" in meta for meta in metas), "and carries no action"

        asyncio.run(scenario())

    def test_a_help_link_follows_the_configured_prefix(self, app_factory):
        """With cmd_prefix "!", a SUBCOMMANDS name opens !help <name>, and the log holds plain text."""

        async def scenario():
            app, _, _ = app_factory(cmd_prefix="!")
            async with app.run_test(size=(120, 80)) as pilot:
                await pilot.pause()
                await _submit(pilot, "!help cfg")
                await until(pilot, lambda: any("!cfg.loaded " in line for line in _screen(app)))

                # Act
                await _click_until(
                    pilot, app, "!cfg.loaded ", lambda: app.history[-1] == "!help cfg.loaded"
                )

                # Assert
                assert app.history[-1] == "!help cfg.loaded", (
                    "the live prefix, never a hard-coded /"
                )
                logged = Path(app.session_log_path()).read_text(encoding="utf-8")
                assert "  !cfg.loaded" in logged, "the help rows are in the log"
                assert "[cyan]" not in logged, "as the text they show, never their markup"

        asyncio.run(scenario())

    def test_the_help_page_opens_the_picker_its_button_opens(self, app_factory):
        """In /help run a click on the name fills the input, and on "Run picker" opens the Run picker."""

        async def scenario():
            from termapy.dialogs import ScriptPicker

            app, _, _ = app_factory(quiet_start=True)
            async with app.run_test(size=(120, 60)) as pilot:
                await pilot.pause()
                await _submit(pilot, "/help run")
                await until(pilot, lambda: any("Run picker" in line for line in _screen(app)))

                # Act
                await _click_text(pilot, app, "/run - ")
                filled = app.query_one("#cmd", Input).value
                await _click_until(
                    pilot, app, "Run picker", lambda: isinstance(app.screen, ScriptPicker)
                )

                # Assert
                assert filled == "/run ", "the name waits in the input line, ready for a file"
                assert isinstance(app.screen, ScriptPicker), "the words do what the Run button does"
                assert app.history[-1] == "/run", "the click went into history as typed"

        asyncio.run(scenario())

    def test_help_run_ends_with_the_scripts_indented_and_clickable(self, app_factory):
        """/help run lists the scripts 2 spaces in, as the page's rows are, and a click on one runs it."""

        async def scenario():
            app, _, path = app_factory(quiet_start=True)
            _write_scripts(path, hello="/print clicked-ok\n")
            async with app.run_test(size=(120, 60)) as pilot:
                await pilot.pause()
                await _submit(pilot, "/help run")
                await until(pilot, lambda: any("hello.run" in line for line in _screen(app)))
                row = next(line for line in _screen(app) if "hello.run" in line)

                # Act
                await _click_until(
                    pilot,
                    app,
                    "hello.run",
                    lambda: any("clicked-ok" in line for line in _screen(app)),
                )

                # Assert
                assert row.startswith("  hello.run"), "in the page's column, not flush left"
                assert app.history[-1] == "/run hello.run", "the click runs it, as in /run.list"

        asyncio.run(scenario())

    def test_hovering_a_link_says_what_a_click_runs(self, app_factory):
        """Over a /run.list name Textual shows the command a click runs; over plain text it clears."""

        async def scenario():
            from rich.text import Text
            from textual.widgets import Tooltip

            app, _, path = app_factory(quiet_start=True)
            _write_scripts(path, hello="/print hi\n")
            async with app.run_test(size=(120, 40), tooltips=True) as pilot:
                await pilot.pause()
                await _submit(pilot, "/run.list")
                await until(pilot, lambda: any("hello.run" in line for line in _screen(app)))
                log = app.query_one("#output", RichLog)
                tooltip = app.screen.get_child_by_type(Tooltip)

                # Act
                await _hover_text(pilot, app, "hello.run")
                over = log.tooltip
                shown = await until(pilot, lambda: tooltip.display, seconds=2)
                await _hover_text(pilot, app, "run/ - ")
                off = log.tooltip

                # Assert
                assert isinstance(over, Text), "a Text: a command's [brackets] stay literal"
                assert over.plain.endswith("Click to run: /run hello.run"), "the command, as typed"
                assert over.plain != "Click to run: /run hello.run", "and what /run is, above it"
                assert shown, "Textual displays it once the mouse rests, not just holds it"
                assert off is None, "plain text has no tooltip"

        asyncio.run(scenario())

    def test_a_fill_link_and_an_expired_link_say_so(self, app_factory):
        """A command's name on its own page says it fills the input; a link no longer held says it expired."""

        async def scenario():
            app, _, _ = app_factory(quiet_start=True)
            async with app.run_test(size=(120, 60), tooltips=True) as pilot:
                await pilot.pause()
                await _submit(pilot, "/help run")
                await until(pilot, lambda: any("Run picker" in line for line in _screen(app)))
                log = app.query_one("#output", RichLog)

                # Act
                await _hover_text(pilot, app, "/run - ")
                fill = log.tooltip

                # Assert
                assert fill is not None, "the name has a tooltip"
                assert fill.plain.endswith("Click to fill the input: /run"), (
                    "nothing runs: Enter does"
                )
                assert "--json" in fill.plain, "and it says what any command also takes"
                assert app._describe_link(10**9).plain == app._EXPIRED_LINK_MSG, (
                    "an old link says so before the click, not after"
                )

        asyncio.run(scenario())

    def test_a_tooltip_shows_its_parts_in_their_styles(self, app_factory):
        """Rendered in the tooltip itself: the definition bold, the level and flags colored, the click line dim."""

        def styled(tooltip, text: str):
            """The style the tooltip draws the start of ``text`` in, from the cells on screen."""
            for strip in tooltip.render_lines(tooltip.outer_size.region):
                for segment in strip:
                    if segment.text.lstrip().startswith(text):
                        return segment.style
            raise AssertionError(f"{text!r} is not in the tooltip")

        async def scenario():
            from textual.widgets import Tooltip

            app, _, _ = app_factory(quiet_start=True)
            async with app.run_test(size=(120, 60), tooltips=True) as pilot:
                await pilot.pause()
                await _submit(pilot, "/help run")
                await until(pilot, lambda: any("Run picker" in line for line in _screen(app)))
                tooltip = app.screen.get_child_by_type(Tooltip)

                # Act
                await _hover_text(pilot, app, "/run - ")
                await until(pilot, lambda: tooltip.display, seconds=2)
                await pilot.pause()

                # Assert
                assert styled(tooltip, "Run a script").bold, "the definition leads"
                body = styled(tooltip, "Status:").color
                # Textual draws dim as a blended color, not as the dim attribute.
                assert styled(tooltip, "Click to fill").color != body, "the click line recedes"
                assert styled(tooltip, "stable").color != body, "the level has its color"
                assert styled(tooltip, "--json").color != body, "and so do the flags"

        asyncio.run(scenario())

    def test_a_tooltip_follows_term_color(self, app_factory):
        """With /term.color off a tooltip loses its colors, as the pane does, and keeps its weights."""

        async def scenario():
            from rich.style import Style

            app, _, _ = app_factory(quiet_start=True)
            async with app.run_test(size=(120, 60)) as pilot:
                await pilot.pause()
                await _submit(pilot, "/help run")
                # Wait for the link itself, and for /help run to finish, so the
                # next line never waits behind it for the dispatch guard.
                assert await until(pilot, lambda: has_link(app, "run"), seconds=15), (
                    "the /help run page registered its links"
                )
                assert await until(pilot, lambda: not app._busy, seconds=15), "/help run finished"
                link_id = next(key for key, link in app._links.items() if link.command == "run")

                # Act
                colored = app._describe_link(link_id)
                await _submit(pilot, "/term.color off")
                assert await until(pilot, lambda: not app._color_on(), seconds=15), (
                    "/term.color off took effect"
                )
                plain = app._describe_link(link_id)
                # Leave only once the worker is done, or its tail runs against a
                # torn-down screen.
                await until(pilot, lambda: not app._busy)

                # Assert
                assert plain.plain == colored.plain, "the same words"
                as_style = [Style.parse(str(span.style)) for span in colored.spans]
                assert any(style.color for style in as_style), "color on: the level is colored"
                as_style = [Style.parse(str(span.style)) for span in plain.spans]
                assert not any(style.color for style in as_style), "color off: nothing is"
                assert any(style.bold for style in as_style), "the bold stays"

        asyncio.run(scenario())

    def test_a_tips_text_stays_literal(self, app_factory):
        """A tip reaches no markup parser, as a string or as pieces, so [brackets] read as written."""

        async def scenario():
            from termapy.plugins.views import Link, Piece

            app, _, _ = app_factory(quiet_start=True)
            async with app.run_test(size=(120, 60)):
                # Act
                as_string = app._describe_link(app._register_link(Link("x", tip="a [red]b[/]")))
                as_pieces = app._describe_link(
                    app._register_link(Link("x", tip=(Piece("a [red]b[/]", None, "yellow"),)))
                )

                # Assert
                assert "a [red]b[/]" in as_string.plain, "a string, as written"
                assert "a [red]b[/]" in as_pieces.plain, "pieces, as written"

        asyncio.run(scenario())

    def test_a_filled_command_takes_what_you_type_next(self, app_factory):
        """A clicked name fills the input with a trailing space, nothing selected, so typing adds to it."""

        async def scenario():
            app, _, _ = app_factory(quiet_start=True)
            async with app.run_test(size=(120, 60)) as pilot:
                await pilot.pause()
                await _submit(pilot, "/help cfg.loaded")
                await until(pilot, lambda: any("/cfg.loaded - " in line for line in _screen(app)))
                inp = app.query_one("#cmd", Input)

                # Act
                await _click_until(pilot, app, "/cfg.loaded - ", lambda: inp.has_focus)
                filled = inp.value
                await pilot.press("x")

                # Assert
                assert filled == "/cfg.loaded ", "ends with a space, ready for what follows"
                assert inp.value == "/cfg.loaded x", (
                    "the first key adds to the command, not over it"
                )

        asyncio.run(scenario())


@pytest.mark.rule("folder-links-declared")
class TestFolderLinks:
    def test_cfg_info_links_each_file(self, app_factory):
        """/cfg.info's tree makes a .run file run and edit, as /run.list does, its folder list, a table in sym/ load, and a root file nothing declares print."""

        async def scenario():
            app, _, path = app_factory(quiet_start=True)
            root = Path(path).parent
            run = root / "run"
            run.mkdir(exist_ok=True)
            (run / "boot.run").write_text("# Boot\n", encoding="utf-8")
            sym = root / "sym"
            sym.mkdir(exist_ok=True)
            (sym / "table.json").write_text("{}", encoding="utf-8")
            (root / "notes.json").write_text("{}", encoding="utf-8")
            (root / "big.json").write_text(" " * 20_000, encoding="utf-8")
            async with app.run_test(size=(120, 60)) as pilot:
                await pilot.pause()

                # Act
                await _submit(pilot, "/cfg.info")

                # Assert -- the tree arrives in pieces, so wait for every link before
                # reading one: under load the sym/ line came after the run/ ones.
                expected = {
                    "run.edit boot.run": "the dim edit beside the name",
                    "run boot.run": "the name runs it",
                    "run.list": "the folder lists its files",
                    "sym.load table.json": "a table in sym/ loads",
                    "cfg.file notes.json": "a file nothing declares prints",
                }
                # A big file opens on a desktop; with none (CI's runners) it gets no click.
                desktop = app.repl.ctx.capabilities.gui_apps
                if desktop:
                    expected["cfg.file --display big.json"] = "a big one opens instead"
                await until(
                    pilot, lambda: all(has_link(app, command) for command in expected), seconds=15
                )
                for command, intent in expected.items():
                    assert has_link(app, command), intent
                if not desktop:
                    big = [link for link in app._links.values() if "big.json" in link.command]
                    assert big == [], "with no desktop a big file is neither opened nor printed"

        asyncio.run(scenario())
