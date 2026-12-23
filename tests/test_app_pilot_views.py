"""The capture overlay, the delay bar, and the read-only info views, driven in the real app.

``capture_view.py`` and ``info_views.py`` are free functions over app
state; the only honest test is the app running them.  Boots the real
``SerialTerminal`` on a throwaway DEMO config, the
``tests/test_app_pilot.py`` pattern.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from cfg_on_disk import write_config
from pilot_wait import dispatch_on_worker, has_link, until
from textual.widgets import Input, OptionList, Static

from termapy import info_views
from termapy.dialogs import PortPicker
from termapy.folder_ops import reply_file_click
from termapy.plugins.capabilities import state_message
from termapy.plugins.views import Link, Piece

# Wide enough that a temp-folder path renders on one line; at the 80x24
# headless default the info view wraps them and the text is unmatchable.
_SIZE = (220, 40)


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

    def _make(**overrides):
        from termapy.app import SerialTerminal

        cfg, path = _write_cfg(tmp_path, **overrides)
        app = SerialTerminal(cfg, path)
        # The checkout has a real termapy_cfg/plugin/; keep it out of the boot.
        app.repl.global_root = tmp_path
        return app, cfg, path

    return _make


async def _submit(pilot, text: str) -> None:
    """Type ``text`` into the prompt and press Enter."""
    inp = pilot.app.query_one("#cmd", Input)
    inp.value = text
    inp.focus()
    await pilot.pause()
    await pilot.press("enter")
    await pilot.pause()


def _log_text(app) -> str:
    """The session log as written so far."""
    return Path(app.session_log_path()).read_text(encoding="utf-8")


def _squash(text: str) -> str:
    """``text`` with every run of whitespace removed: the output widget wraps a long path."""
    return "".join(text.split())


# ── capture overlay ──────────────────────────────────────────────────────────


class TestCaptureOverlay:
    @pytest.mark.timing  # the overlay's label is read before the capture's 1 s is up
    @pytest.mark.rule("capture-ends-on-time")
    def test_a_text_capture_shows_progress_and_ends_on_time(self, app_factory):
        """A timed text capture mounts the overlay with a live label, disables the prompt, and tears down when its time is up."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test(size=_SIZE) as pilot:
                await pilot.pause()
                assert app._connect() is True, "DEMO port should connect"
                bar = app.query_one("#overlay-bar")
                bottom = app.query_one("#bottom-bar")
                inp = app.query_one("#cmd", Input)
                shown_before = [child.display for child in bottom.children]

                # Act
                await _submit(pilot, "/cap.text t.txt timeout=1s")
                assert await until(pilot, lambda: bool(bar.query("#cap-stop"))), "overlay mounted"
                prompt_disabled_during = inp.disabled
                labelled = await until(
                    pilot,
                    lambda: (
                        "Capturing -> t.txt" in str(bar.query_one("#cap-label", Static).render())
                    ),
                )
                gone = await until(pilot, lambda: not bar.query("#cap-stop"), seconds=4.0)

                # Assert
                assert (prompt_disabled_during, labelled, gone) == (True, True, True)
                assert inp.disabled is False, "prompt back after the capture"
                assert [child.display for child in bottom.children] == shown_before, (
                    "each button is back as its rule left it, the hidden DTR/RTS/Break included"
                )
                log = _log_text(app)
                assert "capture start:" in log and "mode=text" in log, log
                assert "capture end:" in log, log

        _run(scenario)

    def test_the_stop_button_ends_a_binary_capture(self, app_factory):
        """A byte-target capture shows bytes against the target; Stop ends it and releases the port claim."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test(size=_SIZE) as pilot:
                await pilot.pause()
                assert app._connect() is True, "DEMO port should connect"
                bar = app.query_one("#overlay-bar")

                # Act
                await _submit(pilot, "/cap.bin t.bin bytes=100000")
                assert await until(pilot, lambda: bool(bar.query("#cap-stop"))), "overlay mounted"
                claimed_during = app._engine.serial_claimed
                labelled = await until(
                    pilot,
                    lambda: "/ 97.7 KB" in str(bar.query_one("#cap-label", Static).render()),
                )
                await pilot.click("#cap-stop")
                gone = await until(pilot, lambda: not bar.query("#cap-stop"), seconds=2.0)

                # Assert
                assert (claimed_during, labelled, gone) == (True, True, True)
                assert app._engine.serial_claimed is False, "the claim ends with the capture"
                assert "capture end:" in _log_text(app)

        _run(scenario)

    @pytest.mark.rule("state-answered-by-gate")
    def test_a_second_capture_is_refused_while_one_runs(self, app_factory):
        """A second capture is refused with the reason, and allowed once the first stops."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test(size=_SIZE) as pilot:
                await pilot.pause()
                assert app._connect() is True, "DEMO port should connect"
                first, _ = await dispatch_on_worker(pilot, app, "/cap.text a.txt timeout=5s")
                await pilot.pause()

                # Act
                second, _ = await dispatch_on_worker(pilot, app, "/cap.text b.txt timeout=5s")
                await pilot.pause()

                # Assert
                assert first.success is True, first.error
                assert (second.success, second.error) == (
                    False,
                    state_message("capture_idle", app.repl.prefix),
                ), "the gate's reason is the one failure, not 'Capture not started.'"
                await dispatch_on_worker(pilot, app, "/cap.stop")
                await pilot.pause()
                third, _ = await dispatch_on_worker(pilot, app, "/cap.text c.txt timeout=5s")
                await pilot.pause()
                assert third.success is True, (
                    f"a stopped capture frees the next start: {third.error}"
                )
                await dispatch_on_worker(pilot, app, "/cap.stop")
                await pilot.pause()

        _run(scenario)

    @pytest.mark.rule("script-overlay-owns-bar")
    def test_a_scripted_capture_leaves_the_bar_to_the_script(self, app_factory):
        """Inside a script the capture mounts no overlay of its own; the bar is usable again when the script ends."""

        async def scenario():
            app, _, path = app_factory()
            folder = Path(path).parent / "run"
            folder.mkdir()
            # The delay keeps the script alive long enough to be watched, on a
            # loaded CI runner too, where a 300 ms window was missed whole.
            (folder / "cap.run").write_text(
                "/cap.bin t.bin bytes=100000\n/delay 1500ms\n/cap.stop\n",
                encoding="utf-8",
            )
            async with app.run_test(size=_SIZE) as pilot:
                await pilot.pause()
                assert app._connect() is True, "DEMO port should connect"
                bar = app.query_one("#overlay-bar")
                cap_overlay_seen = False

                # Act
                await _submit(pilot, "/run cap")
                assert await until(pilot, lambda: bool(bar.query("#script-stop"))), (
                    "script overlay mounted"
                )
                for _ in range(250):
                    if not bar.query("#script-stop"):
                        break
                    cap_overlay_seen = cap_overlay_seen or bool(bar.query("#cap-label"))
                    await pilot.pause(0.02)

                # Assert
                assert cap_overlay_seen is False, "the script overlay owns the bar"
                assert not bar.query("#cap-label"), "nothing left behind"
                assert app.query_one("#cmd", Input).disabled is False
                log = _log_text(app)
                assert "capture start:" in log and "capture end:" in log, log

        _run(scenario)


# ── the delay bar ────────────────────────────────────────────────────────────


class TestDelayBar:
    """Two delay paths: a scripted /delay animates in the script overlay's label through the
    engine's blocking handler; one typed at the prompt runs the capture-view progress bar."""

    def test_stop_ends_a_scripted_delay_as_a_stopped_script(self, app_factory):
        """Stop during a scripted /delay of seconds ends it at the next tick; the script reports itself stopped."""

        async def scenario():
            app, _, path = app_factory()
            folder = Path(path).parent / "run"
            folder.mkdir()
            (folder / "slow.run").write_text("/delay 3s\n", encoding="utf-8")
            async with app.run_test(size=_SIZE) as pilot:
                await pilot.pause()
                bar = app.query_one("#overlay-bar")

                # Act
                await _submit(pilot, "/run slow")
                assert await until(pilot, lambda: bool(bar.query("#script-stop"))), (
                    "overlay mounted"
                )
                barred = await until(
                    pilot,
                    lambda: "0s/3s" in str(bar.query_one("#script-label", Static).render()),
                )
                await pilot.click("#script-stop")
                gone = await until(pilot, lambda: not bar.query("#script-stop"), seconds=2.0)

                # Assert
                assert barred is True, "the delay bar rides the script label"
                assert gone is True, "stopped well inside the 3 s"
                assert "Script stopped." in app._get_screen_text()

        _run(scenario)

    def test_escape_cancels_a_delay_typed_at_the_prompt(self, app_factory):
        """A /delay typed at the prompt runs the progress bar; Escape cancels it at the next tick and says so."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test(size=_SIZE) as pilot:
                await pilot.pause()

                # Act
                await _submit(pilot, "/delay 3s")
                await pilot.pause(0.3)  # one tick of the bar
                await pilot.press("escape")
                reported = await until(
                    pilot,
                    lambda: "Delay 3s canceled." in app._get_screen_text(),
                    seconds=2.0,
                )

                # Assert
                assert reported is True, "cancelled well inside the 3 s"

        _run(scenario)


# ── info views ───────────────────────────────────────────────────────────────


class TestConfigInfo:
    def test_verbose_shows_the_config_paths(self, app_factory):
        """At verbose output the config info lists the folder, file, transfer root (cap/ by default), and log."""

        async def scenario():
            app, _, path = app_factory()
            async with app.run_test(size=_SIZE) as pilot:
                await pilot.pause()
                await dispatch_on_worker(pilot, app, "/term.output verbose")
                await pilot.pause()

                # Act
                app._show_config_info(path)
                await pilot.pause()

                # Assert
                text = _squash(app._get_screen_text())
                resolved = Path(path).resolve()
                assert _squash(f"Config dir: {resolved.parent}") in text, text
                assert _squash(f"Config file: {resolved}") in text
                assert _squash(f"Xfer root: {resolved.parent / 'cap'}") in text, (
                    "cap/ when no root is configured"
                )
                assert "Logfile:" in text

        _run(scenario)

    def test_a_configured_transfer_root_is_shown(self, app_factory, tmp_path):
        """A file_xfer_root in the config replaces the cap/ default in the listing."""

        async def scenario():
            root = tmp_path / "xfer"
            app, _, path = app_factory(file_xfer_root=str(root))
            async with app.run_test(size=_SIZE) as pilot:
                await pilot.pause()
                await dispatch_on_worker(pilot, app, "/term.output verbose")
                await pilot.pause()
                app._show_config_info(path)
                await pilot.pause()
                assert _squash(f"Xfer root: {root.resolve()}") in _squash(app._get_screen_text())

        _run(scenario)

    def test_silent_below_verbose(self, app_factory):
        """At the default output level the config info prints nothing."""

        async def scenario():
            app, _, path = app_factory()
            async with app.run_test(size=_SIZE) as pilot:
                await pilot.pause()
                app._show_config_info(path)
                await pilot.pause()
                assert "Config dir:" not in app._get_screen_text()

        _run(scenario)


# ── paths shown from the config root ─────────────────────────────────────────


class TestPathsFromTheConfigRoot:
    @pytest.mark.rule("tui-paths-from-cfg-root")
    def test_the_startup_device_line_links_its_file_from_the_config_root(
        self, app_factory, tmp_path
    ):
        """quiet_start's Device line shows its file from the config root's name on, links to a look at it, and logs the full path."""

        async def scenario():
            # Arrange
            folder = tmp_path / "proj" / "dev"
            folder.mkdir(parents=True)
            device = folder / "part.device.json"
            registers = [{"name": "REG_A", "addr": "0x50000000", "size": 4}]
            doc = {"device_version": 1, "device": "part", "registers": registers}
            device.write_text(json.dumps(doc), encoding="utf-8")
            app, _, path = app_factory(quiet_start=True)
            click = reply_file_click(path, device, gui_apps=app.repl.ctx.capabilities.gui_apps)

            # Act
            async with app.run_test(size=_SIZE) as pilot:
                await until(pilot, lambda: has_link(app, click), seconds=10.0)
                text = _squash(app._get_screen_text())

            # Assert
            shown = Path(tmp_path.name, "proj", "dev", "part.device.json")
            full = str(device.resolve())
            assert _squash(f"Device: {shown}") in text, text
            assert _squash(full) not in text, "the home folder stays off the screen"
            assert full in _log_text(app), "the session log keeps the full path"

        _run(scenario)

    @pytest.mark.rule("tui-paths-from-cfg-root")
    def test_a_shown_path_hovers_in_full_and_one_outside_the_root_is_shown_in_full(
        self, app_factory, tmp_path
    ):
        """A path shortened to the config root names itself in full in its hover; a path outside the root is shown whole."""

        async def scenario():
            # Arrange
            app, _, _ = app_factory()
            inside = tmp_path / "proj" / "cap" / "boot.txt"
            outside = tmp_path.parent / "elsewhere.txt"
            async with app.run_test(size=_SIZE) as pilot:
                await pilot.pause()

                # Act
                app._write_link_segments(
                    [Piece("Saved: "), Piece(str(inside), Link("cap.show boot.txt"), path=True)],
                    "green",
                )
                app._write_link_segments(
                    [Piece("Saved: "), Piece(str(outside), None, path=True)], "green"
                )
                await pilot.pause()
                text = _squash(app._get_screen_text())
                link_id = next(
                    link_id
                    for link_id, link in app._links.items()
                    if link.command == "cap.show boot.txt"
                )
                tip = app._describe_link(link_id).plain

            # Assert
            shown = Path(tmp_path.name, "proj", "cap", "boot.txt")
            assert _squash(f"Saved: {shown}") in text, text
            assert _squash(f"Saved: {outside}") in text, "outside the root: the whole path"
            assert str(inside) in tip, "the hover names the full path"

        _run(scenario)


class TestPortPicker:
    def test_the_picker_opens_whatever_the_port_count(self, app_factory):
        """The picker opens even with one port, its network field's Test wired to the app: a URL can always be typed."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test(size=_SIZE) as pilot:
                await pilot.pause()
                info_views.show_port_picker(app)
                await pilot.pause()
                assert isinstance(app.screen, PortPicker), "the dialog, never a silent pick"
                assert app.screen.query("#net-test"), "the app answers Test"

        _run(scenario)


class TestCommandPopup:
    def test_the_filter_narrows_to_matching_commands(self, app_factory):
        """Typed text filters the popup to commands containing it; a command with a required arg gets only the fill-in row."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test(size=_SIZE) as pilot:
                await pilot.pause()
                app.query_one("#cmd", Input).value = "/proto.run"

                # Act
                app._show_commands()
                await pilot.pause()

                # Assert
                popup = app.query_one("#history-popup", OptionList)
                ids = {
                    option.id
                    for option in (popup.get_option_at_index(i) for i in range(popup.option_count))
                    if option.id
                }
                assert ids == {"repl:proto.run"}, (
                    "one command, fill-in row only (its arg is required)"
                )

        _run(scenario)

    @pytest.mark.rule("help-text-not-behavior")
    def test_a_help_line_hides_no_command(self, app_factory):
        """The popup lists the chip fields only Linux reports on every OS; elsewhere they answer n/a."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test(size=_SIZE) as pilot:
                await pilot.pause()
                app.query_one("#cmd", Input).value = "/port.chip."

                # Act
                app._show_commands()
                await pilot.pause()

                # Assert
                popup = app.query_one("#history-popup", OptionList)
                ids = [
                    option.id
                    for option in (popup.get_option_at_index(i) for i in range(popup.option_count))
                    if option.id
                ]
                fields = ("port.chip.negotiated", "port.chip.latency_timer")
                listed = [name for name in fields if any(name in option_id for option_id in ids)]
                assert listed == list(fields), "a help line saying Linux only hides nothing"

        _run(scenario)

    def test_no_match_shows_a_placeholder(self, app_factory):
        """A filter nothing matches shows a disabled placeholder naming it."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test(size=_SIZE) as pilot:
                await pilot.pause()
                app.query_one("#cmd", Input).value = "zzzq"
                app._show_commands()
                await pilot.pause()
                popup = app.query_one("#history-popup", OptionList)
                first = popup.get_option_at_index(0)
                assert first.disabled and "(no commands match 'zzzq')" in str(first.prompt)

        _run(scenario)

    def test_selecting_a_fill_in_row_puts_the_command_in_the_prompt(self, app_factory):
        """Choosing a command with arguments fills the prompt with it and a trailing space, ready for the args."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test(size=_SIZE) as pilot:
                await pilot.pause()
                inp = app.query_one("#cmd", Input)
                inp.value = "/proto.run"
                app._show_commands()
                await pilot.pause()

                # Act
                await pilot.press("enter")
                await pilot.pause()

                # Assert
                assert inp.value == "/proto.run ", "filled, with a space for the args"
                assert app.query_one("#history-popup", OptionList).has_class("visible") is False

        _run(scenario)
