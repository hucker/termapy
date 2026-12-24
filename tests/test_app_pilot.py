"""Pilot-driven tests for the real SerialTerminal app.

Every other Pilot test in the suite drives a minimal ``_Host`` stage holding
one widget.  These boot the FULL app headless via ``app.run_test()`` and
assert on its state, which is the only way to reach ``app.py``'s glue: those
methods coordinate ``self`` -- disconnect, swap the repl's cfg, reset history
navigation -- so there is no pure function to extract and unit-test.  Driving
the app is the test.

Known limits (see the TUI focus work): ``run_test()`` does not model a real
terminal's focus/blur, and ``@work`` thread timing does not reproduce
faithfully.  So these cover STATE TRANSITIONS, not input-focus behavior.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import threading
import time
from pathlib import Path

import pytest
import serial
from cfg_on_disk import write_config
from pilot_wait import dispatch_on_worker, start_on_worker, steady, until
from rich.text import Text
from textual.widgets import Button

from termapy.defaults import DEFAULT_CFG, default_cfg
from termapy.folders import FOLDERS, PLUGIN, RUN, SYMBOLS_SUFFIX, ensure_folder
from termapy.plugins.capabilities import STATE_MESSAGES
from termapy.plugins.command import CmdResult, LifecycleHook

DEMO_SYMBOLS = (
    Path(__file__).parent.parent / "src" / "termapy" / "builtins" / "demo" / f"demo{SYMBOLS_SUFFIX}"
)
DEMO_COUNT = 17


def _run(scenario) -> None:
    """Run one async Pilot scenario (the suite is otherwise sync)."""
    asyncio.run(scenario())


def _write_cfg(tmp_path, name: str = "proj", **overrides) -> tuple[dict, str]:
    """A DEMO-port config on disk that does not connect at load: these tests are about app state."""
    overrides.setdefault("auto_connect", False)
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


class TestAppBoots:
    """Booting the real app is itself coverage: __init__ and compose run."""

    @pytest.mark.rule("stop-asks-first")
    def test_a_request_to_leave_exits_as_exit_does(self, app_factory, tmp_path, monkeypatch):
        """Another termapy's request ends the TUI through its own teardown: history, Session End."""
        # Arrange
        import os

        from termapy import breadcrumbs

        monkeypatch.setenv("TERMAPY_STATE_DIR", str(tmp_path / "state"))
        app, _, _ = app_factory()

        async def scenario():
            async with app.run_test() as pilot:
                await pilot.pause()
                own = breadcrumbs.Crumb(
                    pid=os.getpid(),
                    token=breadcrumbs.process_token(os.getpid()) or "",
                    started="",
                    frontend="tui",
                )

                # Act
                breadcrumbs.request_stop(own, by=99)
                await until(pilot, lambda: app._shutting_down, seconds=10)

        _run(scenario)

        # Assert
        log_path = app.session_log_path()
        assert log_path is not None, "the TUI keeps a session log"
        log = log_path.read_text(encoding="utf-8")
        assert app._shutting_down is True, "the app went through on_unmount"
        assert "Stop requested by termapy PID 99" in log, "the log says why it ended"
        assert "Session End" in log, "the session log was ended, as /exit ends it"

    def test_a_tui_on_a_terminal_has_its_console(self, app_factory):
        """Not served in a browser, the TUI has a terminal that /app.cli and /app.vt100 can take over."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                assert app.is_web is False, "run_test is a terminal, not a browser"
                assert app.repl.ctx.capabilities.console is True

        _run(scenario)

    @pytest.mark.rule("web-is-an-environment")
    def test_a_tui_on_a_terminal_publishes_the_tui_row(self, app_factory):
        """Not served in a browser, the TUI's ctx.capabilities is the TUI row of the one table and /help marks TUI current."""

        async def scenario():
            from termapy.plugins import environment_capabilities

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                assert app.repl.ctx.environment == "TUI", "run_test is a terminal, not a browser"
                assert app.repl.ctx.capabilities == environment_capabilities("TUI"), "one owner"

        _run(scenario)

    @pytest.mark.parametrize("command", ["/app.cli", "/app.vt100", "/demo.vt100"])
    def test_without_a_console_the_mode_switches_are_refused(self, app_factory, command):
        """In a browser tab (no console) the switches fail at the gate and the TUI stays."""

        async def scenario():
            import dataclasses

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                ctx = app.repl.ctx
                ctx.capabilities = dataclasses.replace(ctx.capabilities, console=False)

                result = app.repl.dispatch_full(command)

                assert result.success is False, f"{command} needs a terminal"
                assert "console" in result.error, result.error
                assert app.switch_to is None, "no mode switch was started"

        _run(scenario)

    def test_mounts_its_widget_tree(self, app_factory):
        """The full app composes a real widget tree and keeps the config path it was given."""

        async def scenario():
            app, _, path = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange / Act done by run_test(); Assert on the result
                widgets = list(pilot.app.query("*"))
                assert len(widgets) > 20, (
                    f"the full app composes a real widget tree, got {len(widgets)}"
                )
                assert app.config_path == path, "app holds the config it was given"

        _run(scenario)

    @pytest.mark.parametrize(
        ("key", "button_id"), [("run_enabled", "btn-scripts"), ("proto_enabled", "btn-proto")]
    )
    def test_boots_without_a_button_its_config_turns_off(self, app_factory, key, button_id):
        """A config with run_enabled or proto_enabled false (a scratch config turns Proto off) boots and syncs the rest."""
        app, _, _ = app_factory(**{key: False})

        async def scenario():
            async with app.run_test() as pilot:
                # Act -- boot synced the buttons once; a folder change syncs them again
                await until(
                    pilot, lambda: "(" in str(app.query_one("#btn-cap-dir", Button).tooltip)
                )
                app._sync_all_buttons()

                # Assert
                assert not app.query(f"#{button_id}"), f"{key} false builds no {button_id}"
                assert "(" in str(app.query_one("#btn-cap-dir", Button).tooltip), (
                    "the Cap button, synced after Proto, still is"
                )

        _run(scenario)

    def test_starts_disconnected_when_auto_connect_is_off(self, app_factory):
        """With auto_connect off, boot leaves the port closed instead of chasing the device."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                assert app.is_connected is False, "auto_connect=False leaves the port closed"

        _run(scenario)

    def test_repl_engine_is_wired_to_the_config(self, app_factory):
        """After boot the REPL engine points at the same config file as the app."""

        async def scenario():
            app, _, path = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                assert app.repl.config_path == path, (
                    "the REPL engine points at the same config as the app"
                )

        _run(scenario)


def _button_regions(app) -> list[str | None]:
    """The id of the region holding each mounted custom button, in order."""
    return [button.parent.id if button.parent else None for button in app.query(".custom-btn")]


_TWO_BUTTONS = [
    {"enabled": True, "name": "A", "command": "/print a"},
    {"enabled": True, "name": "B", "command": "/print b"},
]


_TIMESTAMPS_BUTTON = {
    "enabled": True,
    "name": "Timestamps {value}",
    "command": "{prefix}term.timestamps toggle",
}


async def _press(app, pilot, button) -> None:
    """Press ``button`` as a click does and wait for the command it runs to finish."""
    button.press()
    await pilot.pause()
    await app.workers.wait_for_complete()
    await pilot.pause()


class _PassingRecorder:
    """The open port, every write kept on its way through; reads and the rest reach the port."""

    def __init__(self, real) -> None:
        self.real = real
        self.written: list[bytes] = []

    def write(self, data: bytes):
        self.written.append(bytes(data))
        return self.real.write(data)

    def __getattr__(self, name: str):
        return getattr(self.real, name)


class TestCustomButtons:
    """Which configured custom buttons mount, where custom_buttons_side puts them, and what {value} shows."""

    def test_a_button_runs_its_command_whole(self, app_factory):
        """A button's command is one command: a payload's \\n is part of it, never a second command."""
        button_cfg = {
            "enabled": True,
            "name": "Send",
            "command": '/proto.send "AT\\r\\n"',
            "tooltip": "",
        }
        app, _, _ = app_factory(custom_buttons=[button_cfg])

        async def scenario():
            async with app.run_test() as pilot:
                # Arrange
                await pilot.pause()
                assert app._connect() is True, "DEMO port should connect"
                port = _PassingRecorder(app._engine._serial_port)
                app._engine._serial_port = port

                # Act
                await _press(app, pilot, app.query_one(".custom-btn", Button))

                # Assert
                assert port.written == [b"AT\r\n"], "the payload went whole, once"
                app._disconnect()

        _run(scenario)

    @pytest.mark.rule("setting-button-reads-its-command")
    def test_value_follows_clicks_and_a_typed_command(self, app_factory):
        """Timestamps {value} reads off, flips on* and back with two clicks, and follows a typed /term.timestamps on.

        on is not what the config file says, so it is marked ``*``; off is.
        """
        app, _, _ = app_factory(custom_buttons=[_TIMESTAMPS_BUTTON])

        async def scenario():
            async with app.run_test() as pilot:
                # Arrange
                button = app.query_one(".custom-btn", Button)
                await until(pilot, lambda: str(button.label) == "Timestamps off")
                shown = [str(button.label)]

                # Act
                for _ in range(2):
                    await _press(app, pilot, button)
                    shown.append(str(button.label))
                app._dispatch_on_thread_interactive(app._repl_line("term.timestamps on"))
                await app.workers.wait_for_complete()
                await pilot.pause()
                shown.append(str(button.label))

                # Assert
                assert shown == [
                    "Timestamps off",
                    "Timestamps on*",
                    "Timestamps off",
                    "Timestamps on*",
                ], "the label is what bare /term.timestamps answers, marked when the file differs"

        _run(scenario)

    @pytest.mark.rule("setting-button-reads-its-command")
    def test_the_tooltip_says_the_value_now_and_what_a_click_sets(self, app_factory):
        """A value button's tooltip keeps its own text and follows each click: Now: the value, Click: what the next click sets."""
        button_cfg = {**_TIMESTAMPS_BUTTON, "tooltip": "Timestamps on received lines"}
        app, _, _ = app_factory(custom_buttons=[button_cfg])

        async def scenario():
            async with app.run_test() as pilot:
                # Arrange
                button = app.query_one(".custom-btn", Button)

                def tooltip() -> Text:
                    """The button's tooltip, which a setting button paints as Text."""
                    assert isinstance(button.tooltip, Text), "a setting tooltip is styled Text"
                    return button.tooltip

                await until(pilot, lambda: "Now" in str(button.tooltip))
                shown = [tooltip()]

                # Act
                await _press(app, pilot, button)
                shown.append(tooltip())

                # Assert
                rule = "\u2500" * len("Timestamps on received lines")
                actual = [text.plain for text in shown]
                expected = [
                    f"Timestamps on received lines\n{rule}\n  Now  off\nClick  on",
                    f"Timestamps on received lines\n{rule}\n  Now  on  (not saved)\nClick  off",
                ]
                assert actual == expected, (
                    "the tooltip says the value now and what a click sets, as the label changes"
                )
                styled = [
                    (shown[1].plain[span.start : span.end], str(span.style))
                    for span in shown[1].spans
                ]
                assert ("on", "bold green") in styled, f"the value now stands out: {styled!r}"
                assert ("off", "bold cyan") in styled, (
                    f"the value a click sets has its own color: {styled!r}"
                )

        _run(scenario)

    @pytest.mark.rule("cycle-peek-declared")
    def test_the_tooltip_names_the_value_a_cycle_sets(self, app_factory):
        """A cycling button's Click line names the next value, from its command's peek, and moves on with each click."""
        button_cfg = {
            "enabled": True,
            "name": "EOL {value}",
            "command": "{prefix}term.eol cycle",
            "tooltip": "Line ending sent after each command",
        }
        app, _, _ = app_factory(custom_buttons=[button_cfg], eol="\r")

        async def scenario():
            async with app.run_test() as pilot:
                # Arrange
                button = app.query_one(".custom-btn", Button)
                await until(pilot, lambda: "Click" in str(button.tooltip))
                shown = [str(button.tooltip)]

                # Act
                await _press(app, pilot, button)
                await until(pilot, lambda: "crlf" in str(button.tooltip))
                shown.append(str(button.tooltip))

                # Assert
                actual = [text.splitlines()[2:] for text in shown]
                expected = [
                    ["  Now  cr", "Click  lf"],
                    ["  Now  lf  (not saved)", "Click  crlf"],
                ]
                assert actual == expected, "the Click line names what the next click sets"

        _run(scenario)

    @pytest.mark.rule("button-tooltip-from-declarations")
    def test_the_tooltip_says_what_a_click_runs(self, app_factory):
        """Hovering an action button paints its own text, a rule, the line a click runs marked destructive, and the reset_soft it reads."""
        button_cfg = {
            "enabled": True,
            "name": "Soft Reset",
            "command": "{prefix}port.reset.soft",
            "tooltip": "Restart the device's program",
        }
        app, _, _ = app_factory(custom_buttons=[button_cfg], reset_soft="AT+RESET")

        async def scenario():
            async with app.run_test() as pilot:
                # Arrange
                button = app.query_one(".custom-btn", Button)
                settled = await steady(pilot, lambda: button.region)
                assert settled.width > 0, "the button is laid out before the mouse moves"

                # Act
                entered = await pilot.hover(button)
                await until(pilot, lambda: "Click" in str(button.tooltip))

                # Assert
                assert entered, "the hover landed on the button"
                tooltip = button.tooltip
                assert isinstance(tooltip, Text), "an action tooltip is styled Text"
                rule = "\u2500" * len("Restart the device's program")
                expected = (
                    f"Restart the device's program\n{rule}\n"
                    "     Click  /port.reset.soft  (destructive)\n"
                    "reset_soft  AT+RESET"
                )
                assert tooltip.plain == expected, (
                    "the tooltip says what a click runs and what decides it"
                )
                styled = [
                    (tooltip.plain[span.start : span.end], str(span.style))
                    for span in tooltip.spans
                ]
                assert ("/port.reset.soft", "bold cyan") in styled, (
                    f"the line has the click color: {styled!r}"
                )
                assert ("AT+RESET", "bold green") in styled, (
                    f"the key's value has the value color: {styled!r}"
                )

        _run(scenario)

    @pytest.mark.rule("button-tooltip-from-declarations")
    def test_a_long_scripts_tooltip_points_at_the_file(self, app_factory):
        """A button that runs a long script shows its title and count, its first five commands, then where to open the rest."""
        button_cfg = {
            "enabled": True,
            "name": "Steps",
            "command": "{prefix}run seven",
            "tooltip": "Run the steps",
        }
        app, _, _ = app_factory(custom_buttons=[button_cfg])

        async def scenario():
            async with app.run_test() as pilot:
                # Arrange
                folder = ensure_folder(app.repl.ctx.fs.folder(RUN))
                steps = "\n".join(f"/print step {i}" for i in range(1, 8))
                (folder / "seven.run").write_text(f"# Seven Steps\n{steps}\n", encoding="utf-8")
                button = app.query_one(".custom-btn", Button)
                settled = await steady(pilot, lambda: button.region)
                assert settled.width > 0, "the button is laid out before the mouse moves"

                # Act
                entered = await pilot.hover(button)
                await until(pilot, lambda: "Click" in str(button.tooltip))

                # Assert
                assert entered, "the hover landed on the button"
                tooltip = button.tooltip
                assert isinstance(tooltip, Text), "an action tooltip is styled Text"
                under = " " * 9
                expected = "\n".join(
                    [
                        "Run the steps",
                        "\u2500" * len("Run the steps"),
                        "Click  /run seven",
                        f"{under}Seven Steps: 7 commands",
                        *(f"{under}/print step {i}" for i in range(1, 6)),
                        f"{under}2 more: open seven.run from Run (F3)",
                    ]
                )
                assert tooltip.plain == expected, (
                    "five commands, then the file the rest are in and where to open it"
                )

        _run(scenario)

    @pytest.mark.rule("setting-button-reads-its-command")
    def test_a_config_load_shows_the_configs_value(self, app_factory):
        """A load resets timestamps to the config's off, and the remounted button shows it, not the session's on."""
        app, _, path = app_factory(custom_buttons=[_TIMESTAMPS_BUTTON])

        async def scenario():
            from termapy.config import load_config

            async with app.run_test() as pilot:
                # Arrange
                button = app.query_one(".custom-btn", Button)
                await until(pilot, lambda: str(button.label) == "Timestamps off")
                await _press(app, pilot, button)
                assert str(button.label) == "Timestamps on*", "the session turned timestamps on"

                # Act
                app._switch_config(load_config(path), path)

                # Assert
                def label() -> str:
                    """The button's label, or "" while the load has it unmounted."""
                    buttons = list(app.query(".custom-btn").results(Button))
                    return str(buttons[0].label) if buttons else ""

                await until(pilot, lambda: label() == "Timestamps off")
                assert label() == "Timestamps off", "a load ends where a fresh start would"

        _run(scenario)

    @pytest.mark.rule("setting-button-reads-its-command")
    def test_a_longer_value_widens_the_button(self, app_factory):
        """Rate 9600 becoming Rate 115200 lays the button out again, so the column does not clip it."""
        buttons = [
            {"enabled": True, "name": "Rate {value}", "command": "{prefix}port.baud_rate cycle"}
        ]
        serial = default_cfg()["serial"]
        assert isinstance(serial, dict), "DEFAULT_CFG['serial'] is a dict"
        serial_cfg = {**serial, "port": "DEMO", "baud_rate": 9600}
        app, _, _ = app_factory(
            custom_buttons=buttons, custom_buttons_side="right", serial=serial_cfg
        )

        async def scenario():
            async with app.run_test(size=(120, 30)) as pilot:
                # Arrange
                assert app._connect() is True, "DEMO port should connect"
                button = app.query_one(".custom-btn", Button)
                await until(pilot, lambda: str(button.label) == "Rate 9600")

                # Act
                app._dispatch_on_thread_interactive(app._repl_line("port.baud_rate 115200"))
                await until(pilot, lambda: button.size.width >= len("Rate 115200*") + 2)

                # Assert
                assert str(button.label) == "Rate 115200*", "the label follows the rate"
                assert button.size.width >= len("Rate 115200*") + 2, (
                    "the button grew with its label; Textual's label alone only repaints"
                )

        _run(scenario)

    @pytest.mark.rule("setting-button-reads-its-command")
    def test_value_on_a_command_that_is_no_setting_warns_and_shows_a_dash(self, app_factory):
        """{value} on a command that toggles no setting is a config warning, and the button shows -."""
        buttons = [{"enabled": True, "name": "Info {value}", "command": "{prefix}cfg.info"}]
        app, _, _ = app_factory(custom_buttons=buttons)

        async def scenario():
            async with app.run_test() as pilot:
                # Arrange / Act
                expected = "".join(
                    "Config warning: custom button Info {value}: {value} needs a command"
                    " that toggles or cycles a setting, not /cfg.info".split()
                )

                def screen() -> str:
                    return "".join(app._get_screen_text().split())

                await until(pilot, lambda: expected in screen())

                # Assert
                assert expected in screen(), "the load names the button and its command"
                label = str(app.query_one(".custom-btn", Button).label)
                assert label == "Info -", "a value nothing can read shows -"

        _run(scenario)

    def test_only_enabled_buttons_mount(self, app_factory):
        """Disabled buttons and ones with no enabled key stay off the bar, order kept."""

        async def scenario():
            # Arrange
            buttons = [
                {"enabled": True, "name": "A", "command": "/print a"},
                {"enabled": False, "name": "B", "command": "/print b"},
                {"name": "X", "command": "/print x"},
                {"enabled": True, "name": "C", "command": "/print c"},
            ]
            app, _, _ = app_factory(custom_buttons=buttons)
            async with app.run_test() as pilot:
                await pilot.pause()
                # Act
                actual = [str(button.label) for button in app.query(".custom-btn")]
                # Assert
                assert actual == ["A", "C"], (
                    "only enabled buttons mount; a missing enabled key means hidden"
                )

        _run(scenario)

    @pytest.mark.rule("widget-text-literal")
    def test_a_bracketed_name_and_tooltip_render_as_typed(self, app_factory):
        """A button named [Rec] shows [Rec]; as markup it was an empty box (2026-05-22)."""

        async def scenario():
            from textual.widgets import Button

            # Arrange
            buttons = [
                {"enabled": True, "name": "[Rec]", "tooltip": "[ok] go", "command": "/print a"}
            ]
            app, _, _ = app_factory(custom_buttons=buttons)
            async with app.run_test() as pilot:
                await pilot.pause()
                button = app.query_one(".custom-btn", Button)

                # Act
                label = str(button.label)
                tooltip = str(button.tooltip)

                # Assert
                assert (label, tooltip) == ("[Rec]", "[ok] go"), (
                    "cfg text reaches the button as written"
                )

        _run(scenario)

    @pytest.mark.parametrize(
        "overrides",
        [{}, {"custom_buttons_side": "top"}],
        ids=["default", "unknown-side"],
    )
    def test_bottom_bar_holds_them_by_default(self, app_factory, overrides):
        """custom_buttons_side defaults to bottom, and a value it does not know falls back there."""

        async def scenario():
            # Arrange
            app, _, _ = app_factory(custom_buttons=_TWO_BUTTONS, **overrides)
            async with app.run_test() as pilot:
                # Act
                await until(pilot, lambda: len(_button_regions(app)) == 2)

                # Assert
                actual = (_button_regions(app), app.query_one("#custom-side").display)
                assert actual == (["custom-bar", "custom-bar"], False), (
                    "the bottom bar holds the buttons and the side column stays hidden"
                )

        _run(scenario)

    @pytest.mark.parametrize("side", ["left", "right"])
    def test_a_side_stacks_them_beside_the_output(self, app_factory, side):
        """left/right stack the buttons in a column on that edge of the output, between the two bars."""

        async def scenario():
            # Arrange
            app, _, _ = app_factory(custom_buttons=_TWO_BUTTONS, custom_buttons_side=side)
            async with app.run_test() as pilot:
                column = app.query_one("#custom-side")

                # Act
                await until(
                    pilot,
                    lambda: (
                        _button_regions(app) == ["custom-side", "custom-side"]
                        and column.region.width > 0
                    ),
                )
                box = column.region
                output = app.query_one("#output").region
                title = app.query_one("#title-bar").region
                bottom = app.query_one("#bottom-section").region

                # Assert
                assert _button_regions(app) == ["custom-side", "custom-side"], (
                    "the column holds both buttons"
                )
                assert app.query_one("#custom-bar").display is False, (
                    "the bottom bar keeps none of them"
                )
                beside = box.x >= output.right if side == "right" else box.right <= output.x
                assert beside, (
                    f"the column sits {side} of the output: column {box}, output {output}"
                )
                assert box.y >= title.bottom and box.bottom <= bottom.y, (
                    f"the column runs between the title bar and the bottom bar, not over them: {box}"
                )

        _run(scenario)

    def test_each_change_of_side_moves_the_same_buttons(self, app_factory):
        """Changed live three times, the buttons move each time: none doubled, none left behind."""

        async def scenario():
            # Arrange
            app, _, _ = app_factory(custom_buttons=_TWO_BUTTONS, custom_buttons_side="right")
            async with app.run_test() as pilot:
                column = app.query_one("#custom-side")
                await until(pilot, lambda: _button_regions(app) == ["custom-side", "custom-side"])

                async def move_to(side: str) -> tuple[list[str | None], bool]:
                    """Set the side as /cfg does, then report where the buttons landed."""
                    await dispatch_on_worker(pilot, app, f"/cfg custom_buttons_side {side}")
                    region = "custom-bar" if side == "bottom" else "custom-side"
                    await until(
                        pilot,
                        lambda: (
                            _button_regions(app) == [region, region]
                            and column.has_class("left") == (side == "left")
                        ),
                    )
                    return _button_regions(app), column.has_class("left")

                # Act
                actual = [await move_to(side) for side in ("left", "bottom", "right")]

                # Assert
                expected = [
                    (["custom-side", "custom-side"], True),
                    (["custom-bar", "custom-bar"], False),
                    (["custom-side", "custom-side"], False),
                ]
                assert actual == expected, "each change moves both buttons to its region, once"

        _run(scenario)


class TestSwitchConfig:
    """``_switch_config`` is pure orchestration -- 36 lines of self.* wiring.

    It cannot be unit-tested because it IS the wiring; driving the app is
    the only way to observe that every collaborator got updated.
    """

    def test_swaps_every_piece_of_config_state(self, app_factory, tmp_path):
        """App, repl, ctx, flags, display and every ctx.fs folder follow the new config."""

        async def scenario():
            app, _, first_path = app_factory(name="first")
            async with app.run_test() as pilot:
                await pilot.pause()
                second_cfg, second_path = _write_cfg(
                    tmp_path,
                    name="second",
                    hex=True,
                    line_no=True,
                )

                # Act
                app._switch_config(second_cfg, second_path)
                await pilot.pause()

                # Assert -- every collaborator the method touches
                actual = (
                    app.config_path,
                    app.repl.config_path,
                    app.repl.ctx.config_path,
                    app.repl.ctx.ns("flags")["hex"],
                    app.repl.ctx.ns("flags")["line_no"],
                )
                expected = (second_path, second_path, second_path, True, True)
                assert actual == expected, (
                    "app, repl, ctx, flags and display state all follow the swap"
                )
                assert app.config_path != first_path, "the old config is gone"

                # Every data folder, read from FOLDERS rather than a list
                # repeated here, so a row added to the table is checked too.
                new_dir = Path(second_path).parent
                stale = {
                    spec.name: app.repl.ctx.fs.folder(spec.name)
                    for spec in FOLDERS
                    if app.repl.ctx.fs.folder(spec.name) != new_dir / spec.name
                }
                assert stale == {}, f"every ctx.fs folder follows the swap; stale: {stale}"

        _run(scenario)

    def test_a_load_hook_sees_the_config_now_loaded(self, app_factory, tmp_path):
        """A global plugin's ``on_config_load`` reads the new config's folder, where it keeps its own file.

        One context serves every config in a TUI session, so a plugin that
        read the last config's folder here would load that config's settings
        under every config after it.
        """

        async def scenario():
            app, _, _ = app_factory(name="first")
            # Arrange -- registered before the boot, as a global plugin's hook
            # is.  source="app": the lifecycle pass drops folder-sourced hooks
            # before firing.
            seen: list[str] = []
            for hook in ("on_app_start", "on_config_load"):
                app.repl.register_lifecycle_hook(
                    LifecycleHook(
                        name=hook,
                        handler=lambda ctx: seen.append(ctx.fs.folder(PLUGIN).parent.name),
                        source="app",
                        plugin="mapper",
                    ),
                )
            async with app.run_test() as pilot:
                await pilot.pause()
                second_cfg, second_path = _write_cfg(tmp_path, name="second")

                # Act
                app._switch_config(second_cfg, second_path)
                await pilot.pause()

                # Assert
                assert seen == ["first", "second"], "each hook read the config loaded then"

        _run(scenario)

    def test_surfaces_config_warnings(self, app_factory, tmp_path):
        """Config warnings are popped once shown, so they cannot resurface on a later read."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                warned_cfg, warned_path = _write_cfg(tmp_path, name="warned")
                warned_cfg["_config_warnings"] = ["stale key: 'widgets'"]

                # Act
                app._switch_config(warned_cfg, warned_path)
                await pilot.pause()

                # Assert -- the warning is consumed, not left on the cfg to
                # resurface on every later read
                assert "_config_warnings" not in warned_cfg, "warnings are popped once surfaced"

        _run(scenario)

    def test_reports_a_migration_and_clears_its_steps(self, app_factory, tmp_path):
        """Both migration keys are consumed, so a later save cannot write them into the file."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                migrated, migrated_path = _write_cfg(tmp_path, name="migrated")
                migrated["_migrated_from"] = 27
                migrated["_migration_steps"] = ["v27 -> v28: renamed foo"]

                # Act
                app._switch_config(migrated, migrated_path)
                await pilot.pause()

                # Assert -- both migration keys are consumed so a later
                # save cannot write them back into the user's file
                assert "_migrated_from" not in migrated, "migration marker popped"
                assert "_migration_steps" not in migrated, "step list popped"

        _run(scenario)

    def test_drops_stale_migration_steps_without_a_migration(self, app_factory, tmp_path):
        """Steps with no _migrated_from marker (a hand-edited cfg) are dropped, not reported."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- a hand-edited cfg carrying steps but no marker
                stale, stale_path = _write_cfg(tmp_path, name="stale")
                stale["_migration_steps"] = ["bogus"]

                # Act
                app._switch_config(stale, stale_path)
                await pilot.pause()

                # Assert
                assert "_migration_steps" not in stale, (
                    "a stale step list is dropped silently, not reported"
                )

        _run(scenario)


class TestInputLine:
    """Driving the REPL input reaches on_input_submitted and on_key.

    These are the app's primary interaction path and cannot be reached any
    other way -- they are Textual event handlers by definition.
    """

    def test_submitting_a_repl_command_dispatches_it(self, app_factory):
        """Enter on a typed /command takes the submit path; the input clears after dispatch."""

        async def scenario():
            from textual.widgets import Input

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                cmd_input = app.query_one("#cmd", Input)

                # Act -- type a REPL command and press enter
                cmd_input.value = "/print pilot-was-here"
                cmd_input.focus()
                await pilot.pause()
                await pilot.press("enter")
                await pilot.pause()

                # Assert -- the input clears, which only happens on the
                # submit path after dispatch
                assert cmd_input.value == "", "the input clears after submit"

        _run(scenario)

    def test_submitted_command_enters_history(self, app_factory):
        """A line submitted through the real input widget is recorded in app.history."""

        async def scenario():
            from textual.widgets import Input

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                cmd_input = app.query_one("#cmd", Input)

                # Act
                cmd_input.value = "/print remembered"
                cmd_input.focus()
                await pilot.pause()
                await pilot.press("enter")
                await pilot.pause()

                # Assert
                assert "/print remembered" in app.history, (
                    "a submitted command is recorded in history"
                )

        _run(scenario)

    def test_empty_submit_is_ignored_by_default(self, app_factory):
        """With send_bare_enter off, a bare Enter adds nothing to history."""

        async def scenario():
            from textual.widgets import Input

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                before = list(app.history)
                cmd_input = app.query_one("#cmd", Input)

                # Act -- bare enter, with send_bare_enter defaulted off
                cmd_input.value = ""
                cmd_input.focus()
                await pilot.pause()
                await pilot.press("enter")
                await pilot.pause()

                # Assert
                assert list(app.history) == before, (
                    "a bare enter adds nothing to history when send_bare_enter is off"
                )

        _run(scenario)

    def test_duplicate_command_is_not_double_recorded(self, app_factory):
        """A repeated command keeps one history entry; the earlier copy is removed."""

        async def scenario():
            from textual.widgets import Input

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                cmd_input = app.query_one("#cmd", Input)

                # Act -- submit the same command twice
                for _ in range(2):
                    cmd_input.value = "/print twice"
                    cmd_input.focus()
                    await pilot.pause()
                    await pilot.press("enter")
                    await pilot.pause()

                # Assert -- history keeps the most recent, not both
                assert app.history.count("/print twice") == 1, (
                    "an earlier duplicate is removed rather than stacked"
                )

        _run(scenario)

    @pytest.mark.rule("file-arg-declared")
    def test_right_accepts_a_suggested_file_name(self, app_factory):
        """A started /run argument ghost-completes to the run/ file; Right takes it."""

        async def scenario():
            from textual.widgets import Input

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- saved after boot, so no startup cache can know it
                app.repl.scripts_dir.mkdir(parents=True, exist_ok=True)
                (app.repl.scripts_dir / "Welcome.run").write_text("/print hi\n")
                cmd_input = app.query_one("#cmd", Input)
                cmd_input.focus()
                cmd_input.value = "/run w"
                cmd_input.action_end()
                await pilot.pause()

                # Act
                await pilot.press("right")
                await pilot.pause()

                # Assert
                assert cmd_input.value == "/run Welcome.run", (
                    "Right accepts the matching file, spelled as on disk"
                )

        _run(scenario)

    @pytest.mark.rule("file-arg-declared")
    def test_tui_hooks_keep_their_file_declarations(self, app_factory):
        """The commands the TUI re-registers still declare their folders."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                expected = {
                    "edit.run": "run",
                    "edit.proto": "proto",
                    "edit.plugin": "plugin",
                    "run.profile": "run",
                    "run.profile.dump": "prof",
                }
                for name, folder in expected.items():
                    plugin = app.repl.plugin_for(name)
                    assert plugin is not None, f"/{name} is registered"
                    assert plugin.files == folder, f"/{name} completes from {folder}/"

        _run(scenario)


class TestOutputBatching:
    """``_write_batch`` is the serial reader's path onto the screen."""

    def test_writes_lines_to_the_output_log(self, app_factory):
        """A batched write runs against the real #output widget without raising."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act -- the batched write the reader thread uses
                app._write_batch(["alpha", "beta", "gamma"])
                await pilot.pause()

                # Assert -- reaching here without raising means the batch
                # path ran against real widgets; a torn-down or missing
                # #output would have raised
                assert app.is_running, "the app survives a batched write"

        _run(scenario)

    def test_empty_batch_is_harmless(self, app_factory):
        """An empty batch from the reader is a no-op, not an error."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                app._write_batch([])
                await pilot.pause()

                # Assert
                assert app.is_running, "an empty batch is a no-op, not an error"

        _run(scenario)


class TestFindBar:
    """``_update_find_bar`` swaps the live output for a frozen, highlighted copy.

    It is driven by ``/find`` through ``ctx.internal.update_find_bar``, so the
    state dict is the plugin's contract -- these build it directly rather than
    routing through the plugin, keeping the test about the UI half.
    """

    @staticmethod
    def _state(**overrides) -> dict:
        """A find-state snapshot shaped like find.current_state().

        Kept honest by test_fixture_matches_the_real_contract below: a
        hand-rolled dict that drifts from the plugin would let these tests
        pass while the real UI broke on a missing key.
        """
        state = {
            "pattern": "beta",
            "total": 1,
            "matches": [(2, "beta line")],
            "scrollback_text": "alpha line\nbeta line\ngamma line",
            "index": 0,
            "line_no": 2,
            "snippet": "beta line",
        }
        state.update(overrides)
        return state

    def test_fixture_matches_the_real_contract(self):
        """The local _state() snapshot has exactly find.current_state()'s keys, catching drift."""
        # Arrange -- drive the real plugin so current_state() builds a
        # genuine snapshot to compare shapes against
        from termapy.builtins.commands import find
        from termapy.plugins import PluginContext

        ctx = PluginContext()
        ctx.ns("find")["active"] = find._Active(
            pattern="beta",
            matches=[(2, "beta line")],
            current=0,
            scrollback_text="alpha line\nbeta line\ngamma line",
        )
        real = find.current_state(ctx)

        # Assert -- same keys, so a contract change fails HERE rather than
        # silently diverging from what the UI actually receives
        assert real is not None, "an active search has a state"
        actual, expected = set(self._state()), set(real)
        assert actual == expected, (
            f"fixture drifted from find.current_state(): "
            f"missing {expected - actual}, extra {actual - expected}"
        )

    def test_activating_shows_the_bar_and_freezes_output(self, app_factory):
        """A find state hides the live #output and shows the frozen #output-find copy."""

        async def scenario():
            from textual.widgets import RichLog

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                app._update_find_bar(self._state())
                await pilot.pause()

                # Assert -- the frozen view takes over from the live log
                live = app.query_one("#output", RichLog)
                frozen = app.query_one("#output-find", RichLog)
                actual = (live.display, frozen.display)
                assert actual == (False, True), (
                    "find hides live #output and reveals the frozen #output-find"
                )

        _run(scenario)

    def test_activating_reveals_every_find_bar_widget(self, app_factory):
        """Every selector in _FIND_BAR_WIDGETS is displayed once find activates."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                app._update_find_bar(self._state())
                await pilot.pause()

                # Assert
                hidden = [sel for sel in app._FIND_BAR_WIDGETS if not app.query_one(sel).display]
                assert hidden == [], f"every find widget is shown, hidden: {hidden}"

        _run(scenario)

    def test_record_button_steps_aside_for_the_bar(self, app_factory):
        """The Record button hides while the find bar owns the button row."""

        async def scenario():
            from textual.widgets import Button

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                app._update_find_bar(self._state())
                await pilot.pause()

                # Assert -- find takes the row, Record yields it
                assert app.query_one("#btn-record", Button).display is False, (
                    "the Record button hides while the find bar owns the row"
                )

        _run(scenario)

    def test_deactivating_restores_the_live_view(self, app_factory):
        """A None state (close find) shows live #output again and hides the frozen copy."""

        async def scenario():
            from textual.widgets import RichLog

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                app._update_find_bar(self._state())
                await pilot.pause()

                # Act -- state=None is the "close find" signal
                app._update_find_bar(None)
                await pilot.pause()

                # Assert
                live = app.query_one("#output", RichLog)
                frozen = app.query_one("#output-find", RichLog)
                actual = (live.display, frozen.display)
                assert actual == (True, False), (
                    "closing find restores live #output and hides the frozen copy"
                )

        _run(scenario)

    def test_zero_matches_leaves_the_live_view_alone(self, app_factory):
        """A pattern with no matches does not freeze the output; there is nothing to show."""

        async def scenario():
            from textual.widgets import RichLog

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act -- a pattern that matched nothing: there is no frozen
                # view worth building, so the live output must stay put
                app._update_find_bar(self._state(total=0, matches=[], index=-1))
                await pilot.pause()

                # Assert
                assert app.query_one("#output", RichLog).display is True, (
                    "a zero-match find does not freeze the live output"
                )

        _run(scenario)

    def test_status_label_reports_position(self, app_factory):
        """The #find-status label shows a 1-based current/total, e.g. 2 of 3 matches."""

        async def scenario():
            from textual.widgets import Label

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act -- second of three matches
                app._update_find_bar(
                    self._state(
                        total=3,
                        matches=[(1, "a"), (2, "b"), (3, "c")],
                        index=1,
                    )
                )
                await pilot.pause()

                # Assert -- the slim label is "n/m", 1-based for humans.
                # Textual 8.x exposes the text as `.content`, not the older
                # `.renderable`.
                text = str(app.query_one("#find-status", Label).content)
                assert "2" in text and "3" in text, f"status shows current/total, got {text!r}"

        _run(scenario)

    @pytest.mark.rule("widget-text-literal")
    def test_a_character_class_pattern_shows_as_typed(self, app_factory):
        """The status shows the regex [a-z]+x; as markup the class was a tag and vanished."""

        async def scenario():
            from textual.widgets import Label

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act -- a zero-match find echoes its pattern
                app._update_find_bar(self._state(pattern="[a-z]+x", total=0, matches=[], index=-1))
                await pilot.pause()

                # Assert
                actual = str(app.query_one("#find-status", Label).render())
                assert "'[a-z]+x'" in actual, f"the pattern is shown as typed, got {actual!r}"

        _run(scenario)

    @pytest.mark.rule("markup-escape")
    def test_the_frozen_view_keeps_bracketed_text_on_unmatched_lines(self, app_factory):
        """An unmatched scrollback line reaches the frozen view as Text, so [ok] survives."""

        async def scenario():
            from textual.widgets import RichLog

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act -- line 1 holds the brackets and is not the match
                app._update_find_bar(
                    self._state(
                        scrollback_text="[ok] boot done\nbeta line",
                        matches=[(2, "beta line")],
                        line_no=2,
                    )
                )
                # A RichLog renders only once layout has sized it, which one
                # pause does not always cover under a loaded full suite.
                find_log = app.query_one("#output-find", RichLog)
                await until(pilot, lambda: find_log.lines)

                # Assert
                shown = [strip.text.rstrip() for strip in find_log.lines]
                assert "[ok] boot done" in shown, (
                    f"the unmatched line is shown as written, got {shown!r}"
                )

        _run(scenario)


class TestSerialRxHandoff:
    """The reader hands RX to the main thread WITHOUT blocking on it.

    Blocking was the root of three defects: the reader stalled long enough for
    the driver to silently drop bytes, and ``disconnect()`` waited on the
    reader from the very thread the reader was waiting for, so teardown was
    guaranteed to time out (docs/review/2026-08-19-v0.74.0-opus-5.md, T2/T15).
    """

    @pytest.mark.rule("rx-never-blocks")
    def test_enqueue_never_blocks_and_posts_one_wakeup(self, app_factory):
        """Back-to-back RX events share one pending wake-up, then all drain and render."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- simulate the reader thread queueing three chunks
                # back to back with no drain in between.
                for i in range(3):
                    pilot.app._rx_enqueue(("lines", [f"line {i}"]))

                # Assert -- all three are buffered, but only ONE wake-up is
                # in flight; that conflation is what bounds the message queue.
                assert len(pilot.app._rx_events) == 3, "every event is retained"
                assert pilot.app._rx_posted is True, "a wake-up is pending"

                # Act -- let the handler run.
                await pilot.pause()

                # Assert
                assert pilot.app._rx_events == [], "handler drained the buffer"
                assert pilot.app._rx_posted is False, "re-armed for the next event"
                text = pilot.app._get_screen_text()
                for i in range(3):
                    assert f"line {i}" in text, f"line {i} should have rendered"

        _run(scenario)

    @pytest.mark.rule("rx-never-blocks")
    def test_capture_echo_rides_the_rx_queue(self, app_factory):
        """A capture echo line is queued like RX, never a blocking call into main from the reader.

        ``on_echo`` was wired to ``_status``, whose off-main path is a
        blocking ``call_from_thread`` -- one round trip per record from
        ``_flush_bin`` on the reader, and a reader that teardown could not
        join (docs/review/2026-10-10-v0.76.0-fable-5.1.md, C2).
        """

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                on_echo = pilot.app._capture._on_echo
                assert on_echo is not None, "the TUI wires a capture echo"

                # Act -- what _flush_bin does on the reader thread, per record
                on_echo("echo line")

                # Assert -- queued, not written: the caller never waits on main
                assert ("echo", "echo line") in pilot.app._rx_events, "echo is an RX event"
                await pilot.pause()
                assert "echo line" in pilot.app._get_screen_text(), "drained and rendered on main"

        _run(scenario)

    def test_clear_does_not_overtake_the_lines_before_it(self, app_factory):
        """A queued clear wipes only the lines before it; all event kinds share one ordered list."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- ordering across event KINDS is the reason they
                # share one list: a clear-screen escape must wipe the lines
                # queued before it and keep the ones after.
                pilot.app._rx_enqueue(("lines", ["BEFORE-CLEAR"]))
                pilot.app._rx_enqueue(("clear",))
                pilot.app._rx_enqueue(("lines", ["AFTER-CLEAR"]))

                # Act
                await pilot.pause()

                # Assert
                text = pilot.app._get_screen_text()
                assert "AFTER-CLEAR" in text, "post-clear output must survive"
                assert "BEFORE-CLEAR" not in text, (
                    "the clear must be applied AFTER the lines queued before "
                    "it, not reordered ahead of them"
                )

        _run(scenario)

    @pytest.mark.rule("hex-view-wire-bytes")
    def test_a_hex_batch_renders_rows_and_feeds_lines(self, app_factory):
        """A toggle mid-drain keeps each batch in its view; hex-view lines are logged and fed, not shown."""

        async def scenario():
            from textual.widgets import RichLog

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- text, then a hex-view chunk, then text again,
                # all queued before main drains any of them
                app._rx_enqueue(("lines", ["TEXT-1"]))
                app._rx_enqueue(("hex", ["48 31"], ["HEX-1"]))
                app._rx_enqueue(("lines", ["TEXT-2"]))

                # Act
                await pilot.pause()

                # Assert
                shown = [strip.text.rstrip() for strip in app.query_one("#output", RichLog).lines]
                actual_tail = shown[-3:]
                expected_tail = ["TEXT-1", "48 31", "TEXT-2"]
                assert actual_tail == expected_tail, "each batch renders in its own view, in order"
                assert "HEX-1" not in shown, "a hex-view line is not also rendered as text"
                assert list(app.repl._recent_lines)[-3:] == ["TEXT-1", "HEX-1", "TEXT-2"], (
                    "the expect watcher gets every decoded line, whichever view showed it"
                )
                assert app.session_log.fh is not None, "a config on disk opens a log"
                log_text = Path(app.session_log.fh.name).read_text(encoding="utf-8")
                assert "< HEX-1" in log_text, "the session log keeps the decoded line"

        _run(scenario)

    def test_the_hex_view_shows_a_demo_reply_as_its_bytes(self, app_factory):
        """With /term.hex on, the real reader shows the DEMO reply as its wire bytes and the decoded line still reaches expect."""

        async def scenario():
            from textual.widgets import RichLog

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                assert app._connect() is True, "DEMO port should connect"
                log = app.query_one("#output", RichLog)
                app.repl.ctx.ns("flags")["hex"] = True

                # Act -- DEMO answers AT with OK CR LF
                app.ctx.serial.send("AT")
                for _ in range(250):
                    if "4F 4B 0D 0A" in app._get_screen_text():
                        break
                    await pilot.pause(0.02)

                # Assert
                shown = [strip.text.rstrip() for strip in log.lines]
                assert "4F 4B 0D 0A" in shown, f"the reply renders as its bytes, got {shown[-5:]!r}"
                assert "OK" not in shown, "the decoded line is not rendered as well"
                assert "OK" in list(app.repl._recent_lines), (
                    "the expect watcher still gets the line"
                )

        _run(scenario)

    @pytest.mark.rule("rx-every-line-delivered")
    def test_a_flood_reaches_every_consumer_and_renders_only_max_lines(self, app_factory, tmp_path):
        """A flood is logged and captured whole; the pane renders only what it keeps.

        2100 events is past the 2000 the old cap held: it dropped the oldest
        before ``_write_batch``, so they missed the session log and the
        capture too, while the message said only the display fell behind.
        """

        async def scenario():
            from textual.widgets import RichLog

            app, _, _ = app_factory(max_lines=50)
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- a text capture running, and the whole flood
                # queued before main drains any of it
                cap_path = tmp_path / "flood.txt"
                started = app._capture.start(
                    path=cap_path, file_mode="w", mode="text", duration=60.0
                )
                assert started is True, "the text capture starts"
                total = 2100
                for i in range(total):
                    app._rx_enqueue(("lines", [f"flood {i}"]))

                # Act -- read the pane before stopping: the capture's
                # completion status is itself a line, and would evict one
                await pilot.pause()
                shown = [
                    strip.text.rstrip()
                    for strip in app.query_one("#output", RichLog).lines
                    if strip.text.startswith("flood")
                ]
                app._capture.stop()

                # Assert
                expected = [f"flood {i}" for i in range(total)]
                actual_captured = cap_path.read_text(encoding="utf-8").splitlines()
                assert actual_captured == expected, "text capture gets every line, in order"
                assert app.session_log.fh is not None, "a config on disk opens a log"
                log_lines = Path(app.session_log.fh.name).read_text(encoding="utf-8").splitlines()
                actual_logged = [line.split("] < ", 1)[1] for line in log_lines if "] < " in line]
                assert actual_logged == expected, "the session log gets every line, in order"
                assert app.repl._recent_lines[-1] == "flood 2099", "the expect watcher was fed"
                assert app._line_counter == total, "line numbers count the lines not rendered"
                assert shown == expected[-50:], "the pane holds the newest max_lines"

        _run(scenario)

    @pytest.mark.rule("port-lost-tears-down")
    def test_a_lost_port_stops_the_capture_and_resets_the_ui(self, app_factory, tmp_path):
        """A disconnect from the reader stops a running capture, frees its claim and shows DTR/RTS with no level."""

        def labels(app) -> tuple[str, ...]:
            return tuple(
                str(app.query_one(f"#btn-{line}", Button).label) for line in ("dtr", "rts")
            )

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- a binary capture holding the claim, DTR/RTS asserted
                assert app._connect() is True, "DEMO port should connect"
                started = app._cap_start(
                    path=tmp_path / "lost.bin", file_mode="wb", mode="bin", target_bytes=1000
                )
                assert started is True, "the binary capture starts"
                assert app._engine.serial_claimed is True, "a binary capture claims the port"
                await until(pilot, lambda: labels(app) == ("DTR 1", "RTS 1"))
                assert labels(app) == ("DTR 1", "RTS 1"), "the open port's lines are up"

                # Act -- what the reader leaves when port.read raises: its
                # port closed and disowned, then the loss reported
                app._engine.disconnect()
                app._rx_enqueue(("disconnect",))
                await until(pilot, lambda: labels(app) == ("DTR -", "RTS -"))

                # Assert
                assert app._capture.active is False, "the capture stops with the port"
                assert app._engine.serial_claimed is False, (
                    "a claim left behind keeps the display suppressed after an auto-reconnect"
                )
                assert labels(app) == ("DTR -", "RTS -"), "no port, no level on DTR/RTS"

        _run(scenario)

    def test_a_drop_inside_a_reset_is_its_note_and_starts_no_reconnect(self, app_factory):
        """A port lost during /port.reset.* shows the reset's note, no read error, and no auto-reconnect."""

        async def scenario():
            app, _, _ = app_factory(auto_reconnect=True)
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                assert app._connect() is True, "DEMO port should connect"

                # Act -- what the reader leaves when a reset drops the port
                app._engine.disconnect()
                app._rx_enqueue(("error", "ClearCommError failed", "hard"))
                app._rx_enqueue(("disconnect", "hard"))
                await until(pilot, lambda: "port dropped" in app._get_screen_text())

                # Assert
                text = app._get_screen_text()
                assert "Reset hard: port dropped, reopening..." in text
                assert "Serial read error" not in text, "the drop is the reset's, not an error"
                assert not app._reconnecting, "the reset reopens the port itself"

        _run(scenario)

    def test_device_output_reaches_the_screen_through_the_real_reader(self, app_factory):
        """End-to-end: read_loop -> on_lines -> _rx_enqueue -> handler -> RichLog.

        The other tests in this class drive ``_rx_enqueue`` directly, so they
        would still pass if the reader were wired to the wrong callback. This
        one connects the real DEMO device and waits for its reply to render.
        """

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- real connect, real reader thread.
                connected = pilot.app._connect()
                assert connected is True, "DEMO port should connect"
                await pilot.pause()

                # Act -- ask the simulated device something it answers.
                pilot.app._serial_write(b"AT\r")

                # Assert -- poll rather than sleep a fixed time: passes the
                # instant the line lands, and only fails on a real stall.
                deadline = asyncio.get_running_loop().time() + 5.0
                text = ""
                while asyncio.get_running_loop().time() < deadline:
                    await pilot.pause()
                    text = pilot.app._get_screen_text()
                    if "OK" in text:
                        break
                    await asyncio.sleep(0.02)
                assert "OK" in text, (
                    "device reply never reached the screen -- the reader's "
                    f"non-blocking handoff is broken. Screen was: {text!r}"
                )
                pilot.app._disconnect()

        _run(scenario)

    @pytest.mark.rule("reader-owned-by-engine")
    def test_disconnect_leaves_no_reader_thread_behind(self, app_factory):
        """Teardown joins the reader instead of hoping it stopped.

        The old handshake set an Event, waited ``READER_STOP_WAIT_S``, and
        proceeded regardless -- which with RX in flight meant proceeding while
        the reader was still alive (T1/T2).
        """

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- real connect, real engine-owned reader thread.
                assert pilot.app._connect() is True, "DEMO port should connect"
                await pilot.pause()
                thread = pilot.app._engine._reader_thread
                assert thread is not None, "the engine should own a reader thread"
                assert thread.is_alive() is True, "reader should be running"

                # Act
                pilot.app._disconnect()
                await pilot.pause()

                # Assert
                assert thread.is_alive() is False, (
                    "reader thread outlived _disconnect(); teardown must join "
                    "it, not wait on an Event and proceed"
                )
                assert pilot.app._engine.is_connected is False, "engine disconnected"

        _run(scenario)


class _RecordingPort:
    """A SerialPort that keeps every write, for the one member ``_serial_write`` touches."""

    def __init__(self) -> None:
        self.written: list[bytes] = []

    def write(self, data: bytes) -> None:
        self.written.append(bytes(data))


def _paste(app, text: str) -> None:
    """Deliver ``text`` to the prompt as the terminal driver delivers a paste."""
    from textual import events

    app.query_one("#cmd").post_message(events.Paste(text))


def _write_run_script(path: str, name: str, text: str) -> None:
    """A run script in the config's run/ folder."""
    folder = Path(path).parent / "run"
    folder.mkdir(exist_ok=True)
    (folder / f"{name}.run").write_text(text, encoding="utf-8")


class TestMultilinePaste:
    """A paste of several lines sends every line, as TeraTerm does (multiline_paste)."""

    def test_every_line_is_sent_as_written(self, app_factory):
        """Each pasted line reaches the port as pasted: indentation kept, a blank line a bare ending."""

        async def scenario():
            # Arrange
            app, _, _ = app_factory(multiline_paste_delay_ms=0)
            async with app.run_test() as pilot:
                await pilot.pause()
                assert app._connect() is True, "DEMO port should connect"
                port = _RecordingPort()
                app._engine._serial_port = port

                # Act
                _paste(app, "def f():\n    return  1\n\nf()\n")
                await until(pilot, lambda: len(port.written) == 4)

                # Assert
                expected = [b"def f():\r", b"    return  1\r", b"\r", b"f()\r"]
                assert port.written == expected, "every line, as pasted, in order"
                app._disconnect()

        _run(scenario)

    def test_a_slash_line_runs_as_a_command(self, app_factory):
        """A pasted line starting with the prefix runs as a command and never reaches the port."""

        async def scenario():
            # Arrange
            app, _, _ = app_factory(multiline_paste_delay_ms=0)
            async with app.run_test() as pilot:
                await pilot.pause()
                assert app._connect() is True, "DEMO port should connect"
                port = _RecordingPort()
                app._engine._serial_port = port

                # Act
                _paste(app, "/print pasted-marker\nAT\n")
                await until(pilot, lambda: len(port.written) == 1)
                await until(pilot, lambda: "pasted-marker" in app._get_screen_text())

                # Assert
                assert port.written == [b"AT\r"], "only the device line was written"
                assert "pasted-marker" in app._get_screen_text(), "the command ran"
                app._disconnect()

        _run(scenario)

    def test_a_pasted_transcript_runs_only_its_commands(self, app_factory):
        """A copied transcript asks first, then runs the prompted lines without the prompt; its output never reaches the port."""

        async def scenario():
            from termapy.dialogs.confirm_dialog import ConfirmDialog

            # Arrange -- the config is "proj", so the echo's prompt is "proj> "
            app, _, _ = app_factory(multiline_paste_delay_ms=0)
            async with app.run_test() as pilot:
                await pilot.pause()
                assert app._connect() is True, "DEMO port should connect"
                port = _RecordingPort()
                app._engine._serial_port = port

                # Act -- paste, then answer Yes (it has the focus)
                _paste(app, "proj> /print transcript-marker\ntranscript-marker\nproj> AT\nOK\n")
                asked = await until(pilot, lambda: isinstance(app.screen, ConfirmDialog))
                assert port.written == [], "nothing runs before the answer"
                assert asked, "a transcript asks before it runs"
                await pilot.press("enter")
                await until(pilot, lambda: len(port.written) == 1)
                await until(pilot, lambda: "transcript-marker" in app._get_screen_text())

                # Assert
                assert port.written == [b"AT\r"], "only the prompted device line, not the output"
                text = app._get_screen_text()
                assert "running its 2 commands, skipping 2 lines of output" in text, text
                app._disconnect()

        _run(scenario)

    def test_a_cancelled_transcript_runs_nothing(self, app_factory):
        """Escape at the transcript's question runs none of it, says so, and keeps it out of the history."""

        async def scenario():
            from termapy.dialogs.confirm_dialog import ConfirmDialog

            # Arrange
            app, _, _ = app_factory(multiline_paste_delay_ms=0)
            async with app.run_test() as pilot:
                await pilot.pause()
                assert app._connect() is True, "DEMO port should connect"
                port = _RecordingPort()
                app._engine._serial_port = port
                expected = (
                    "This paste looks like a transcript.\n"
                    "Run its 1 command and skip 1 line of output?\n\n"
                    "  AT+CANCELLED"
                )

                # Act
                _paste(app, "proj> AT+CANCELLED\nOK\n")
                asked = await until(pilot, lambda: isinstance(app.screen, ConfirmDialog))
                assert port.written == [], "nothing runs before the answer"
                assert asked, "a transcript asks before it runs"
                question = app.screen.message
                await pilot.press("escape")
                await until(pilot, lambda: not isinstance(app.screen, ConfirmDialog))
                await pilot.pause(0.2)

                # Assert
                assert question == expected
                assert port.written == [], "a cancelled transcript sends nothing"
                assert "Transcript not run." in app._get_screen_text()
                assert "AT+CANCELLED" not in app.history, "nothing ran, so nothing is history"
                app._disconnect()

        _run(scenario)

    def test_the_question_lists_the_commands_it_will_run(self, app_factory):
        """A long transcript's question lists six commands, a long one cut to fit, then how many more."""

        async def scenario():
            from termapy.dialogs.confirm_dialog import ConfirmDialog

            # Arrange
            app, _, _ = app_factory(multiline_paste_delay_ms=0)
            long_command = "AT+" + "X" * 70
            commands = [long_command] + [f"AT+C{i}" for i in range(1, 10)]
            pasted = "\n".join(f"proj> {command}\nOK" for command in commands)
            expected = "\n".join(
                [
                    "This paste looks like a transcript.",
                    "Run its 10 commands and skip 10 lines of output?",
                    "",
                    "  " + long_command[:51] + "...",
                    "  AT+C1",
                    "  AT+C2",
                    "  AT+C3",
                    "  AT+C4",
                    "  AT+C5",
                    "  ... 4 more",
                ]
            )
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                _paste(app, pasted)
                asked = await until(pilot, lambda: isinstance(app.screen, ConfirmDialog))
                question = app.screen.message if asked else None
                await pilot.press("escape")

                # Assert
                assert question == expected

        _run(scenario)

    def test_escape_stops_the_rest_and_the_next_paste_sends_all(self, app_factory):
        """Escape ends a paste part way; a paste after it is not stopped by the old Escape."""

        async def scenario():
            # Arrange
            app, _, _ = app_factory(multiline_paste_delay_ms=200)
            async with app.run_test() as pilot:
                await pilot.pause()
                assert app._connect() is True, "DEMO port should connect"
                port = _RecordingPort()
                app._engine._serial_port = port
                # Act -- a long paste, stopped after its first line
                _paste(app, "\n".join(f"L{i}" for i in range(20)))
                await until(pilot, lambda: len(port.written) >= 1)
                app.action_stop_script()
                await until(pilot, lambda: not app._busy)
                stopped_at = len(port.written)
                # Act -- the next paste
                _paste(app, "A\nB")
                await until(pilot, lambda: len(port.written) == stopped_at + 2)

                # Assert
                assert stopped_at < 20, "Escape kept the rest of the first paste back"
                assert "Paste stopped after" in app._get_screen_text(), "the stop is reported"
                actual = port.written[stopped_at:]
                assert actual == [b"A\r", b"B\r"], "the second paste sends every line"
                app._disconnect()

        _run(scenario)

    def test_two_pastes_in_a_row_both_send_every_line(self, app_factory):
        """The second paste of two in a row sends all its lines after the first's."""

        async def scenario():
            # Arrange
            app, _, _ = app_factory(multiline_paste_delay_ms=0)
            async with app.run_test() as pilot:
                await pilot.pause()
                assert app._connect() is True, "DEMO port should connect"
                port = _RecordingPort()
                app._engine._serial_port = port
                # Act
                _paste(app, "A\nB")
                await until(pilot, lambda: len(port.written) == 2 and not app._busy)
                _paste(app, "C\nD")
                await until(pilot, lambda: len(port.written) == 4)

                # Assert
                expected = [b"A\r", b"B\r", b"C\r", b"D\r"]
                assert port.written == expected, "both pastes, whole and in order"
                app._disconnect()

        _run(scenario)

    @pytest.mark.rule("run-ends-only-at-a-stop")
    def test_a_failing_line_does_not_stop_the_paste(self, app_factory):
        """A failing line prints its error and the lines after it run, as in a script, so a pasted test can check error replies."""

        async def scenario():
            # Arrange
            app, _, _ = app_factory(multiline_paste_delay_ms=0)
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                _paste(app, "/print first\n/nope\n/print last-line-ran")
                await until(
                    pilot, lambda: "last-line-ran" in app._get_screen_text() and not app._busy
                )

                # Assert
                text = app._get_screen_text()
                assert "Unknown command: nope" in text, "the failing line reported its error"
                assert "Paste stopped after" not in text, "a failure is not a stop"

        _run(scenario)

    def test_a_closed_port_refuses_each_device_line(self, app_factory):
        """Device lines pasted into a closed port are refused one by one and the paste runs to its end."""

        async def scenario():
            # Arrange
            app, _, _ = app_factory(multiline_paste_delay_ms=0)
            async with app.run_test() as pilot:
                await pilot.pause()
                refusal = STATE_MESSAGES["serial_connected"]

                # Act
                _paste(app, "A\nB\nC")
                await until(
                    pilot, lambda: app._get_screen_text().count(refusal) == 3 and not app._busy
                )

                # Assert
                assert "Paste stopped after" not in app._get_screen_text(), (
                    "a refusal is not a stop"
                )

        _run(scenario)

    @pytest.mark.rule("table-fits-the-frontend")
    def test_the_output_panes_width_reaches_dispatch(self, app_factory):
        """After layout, IOHandle.width() is the output pane's row width, the scrollbar reserved."""

        async def scenario():
            # Arrange
            app, _, _ = app_factory()
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                output = app.query_one("#output")

                def row_width() -> int:
                    return output.content_size.width - output.styles.scrollbar_size_vertical

                # Act -- the button column settles after its values are read,
                # resizing the pane once more
                await until(pilot, lambda: app.repl.ctx.io.width() == row_width())
                actual = app.repl.ctx.io.width()

                # Assert
                assert actual == row_width() and actual > 0, "the pane told the app its width"

        _run(scenario)

    @pytest.mark.rule("paste-waits-for-on-connect")
    def test_a_pasted_connect_finishes_its_on_connect_script_before_the_next_line(
        self, app_factory
    ):
        """The script runs whole, then the next pasted line, with its echo."""

        async def scenario():
            # Arrange
            app, _, path = app_factory(tui_on_connect_cmd="/run setup")
            _write_run_script(path, "setup", "/print step1\n/delay 300ms\n/print step2\n")
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()

                # Act
                _paste(app, "/port.connect\n/print after\n")
                await until(pilot, lambda: "after" in app._get_screen_text(), seconds=10.0)
                text = app._get_screen_text()
                # The paste worker finishes its tail after the last line shows;
                # leave only once it has, or it runs against a torn-down screen.
                await until(pilot, lambda: not app._busy)
                app._disconnect()

                # Assert
                assert text.index("step2") < text.index("after"), f"interleaved:\n{text}"
                assert "> /print after" in text, f"the pasted line lost its echo:\n{text}"

        _run(scenario)

    @pytest.mark.rule("profile-path-loads-everywhere")
    def test_a_named_profile_loads_at_connect(self, app_factory):
        """A config naming a profile has its commands loaded when the TUI connects, with nothing typed."""

        async def scenario():
            # Arrange
            app, _, path = app_factory(profile_path="bench.profile.json")
            profile = {
                "profile_version": 2,
                "profile_revision": "1.0.0",
                "profile_date": "2026-11-15",
                "device": {"name": "Bench"},
                "commands": {"PING": {"help": "ping the device", "safety": "readonly"}},
            }
            (Path(path).parent / "bench.profile.json").write_text(json.dumps(profile))
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()

                # Act
                _paste(app, "/port.connect\n")
                await until(
                    pilot, lambda: "PING" in app.repl.ctx.ns("active_profile").get("commands", {})
                )
                await until(pilot, lambda: not app._busy)
                app._disconnect()

        _run(scenario)

    @pytest.mark.rule("paste-waits-for-on-connect")
    def test_plain_on_connect_commands_come_first_too(self, app_factory):
        """A command that is not a script is waited for as well, across the settling pause."""

        async def scenario():
            # Arrange
            app, _, _ = app_factory(tui_on_connect_cmd="/print hook")
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()

                # Act
                _paste(app, "/port.connect\n/print after\n")
                await until(pilot, lambda: "after" in app._get_screen_text(), seconds=10.0)
                text = app._get_screen_text()
                # The paste worker finishes its tail after the last line shows;
                # leave only once it has, or it runs against a torn-down screen.
                await until(pilot, lambda: not app._busy)
                app._disconnect()

                # Assert
                assert text.index("hook") < text.index("after"), f"interleaved:\n{text}"

        _run(scenario)

    @pytest.mark.rule("paste-waits-for-on-connect")
    def test_two_connects_in_one_paste_each_wait(self, app_factory):
        """The wait holds for each connect, and the count returns to none."""

        async def scenario():
            # Arrange
            app, _, _ = app_factory(tui_on_connect_cmd="/print hook")
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                lines = "/port.connect\n/print one\n/port.disconnect\n/port.connect\n/print two\n"

                # Act
                _paste(app, lines)
                await until(pilot, lambda: "two" in app._get_screen_text(), seconds=15.0)
                await until(pilot, lambda: not app._busy, seconds=5.0)
                text = app._get_screen_text()
                runs = app._on_connect_runs
                app._disconnect()

                # Assert
                first, second = text.index("hook"), text.rindex("hook")
                assert first < text.index("one") < second < text.index("two"), text
                assert runs == 0, "every run is counted out"

        _run(scenario)

    @pytest.mark.rule("paste-waits-for-on-connect")
    def test_escape_during_the_wait_stops_the_script_and_the_paste(self, app_factory):
        """Escape ends the wait as it ends the script, so the rest of the paste never goes."""

        async def scenario():
            # Arrange
            app, _, path = app_factory(tui_on_connect_cmd="/run setup")
            _write_run_script(path, "setup", "/delay 30s\n")
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                _paste(app, "/port.connect\n/print after\n")
                await until(pilot, lambda: app.repl.in_script, seconds=10.0)

                # Act
                app.action_stop_script()
                await until(pilot, lambda: not app._busy, seconds=10.0)
                text = app._get_screen_text()
                app._disconnect()

                # Assert
                assert "Paste stopped after 1 of 2 lines" in text, text
                assert "> /print after" not in text, "the rest of the paste did not go"

        _run(scenario)

    def test_off_pastes_only_the_first_line_and_says_so(self, app_factory):
        """With multiline_paste off, the first line lands in the prompt and a status names the rest."""

        async def scenario():
            from textual.widgets import Input

            # Arrange
            app, _, _ = app_factory(multiline_paste=False)
            async with app.run_test() as pilot:
                await pilot.pause()
                inp = app.query_one("#cmd", Input)

                # Act
                _paste(app, "AT+ONE\nAT+TWO\nAT+THREE")
                await until(pilot, lambda: inp.value == "AT+ONE")

                # Assert
                assert inp.value == "AT+ONE", "the first line, for editing"
                assert "Pasted 1 of 3 lines" in app._get_screen_text(), "the rest are not silent"

        _run(scenario)

    def test_off_puts_a_transcripts_first_command_in_the_prompt(self, app_factory):
        """With multiline_paste off, a transcript's first command lands in the prompt, prompt taken off, unasked."""

        async def scenario():
            from textual.widgets import Input

            from termapy.dialogs.confirm_dialog import ConfirmDialog

            # Arrange
            app, _, _ = app_factory(multiline_paste=False)
            async with app.run_test() as pilot:
                await pilot.pause()
                inp = app.query_one("#cmd", Input)

                # Act
                _paste(app, "proj> AT+ONE\nOK\nproj> AT+TWO\nOK")
                await until(pilot, lambda: inp.value == "AT+ONE")

                # Assert
                assert inp.value == "AT+ONE", "the first command, for editing"
                assert not isinstance(app.screen, ConfirmDialog), "nothing runs, so nothing to ask"

        _run(scenario)

    def test_a_one_line_paste_lands_in_the_prompt(self, app_factory):
        """A one-line paste is Textual's: the text sits in the prompt, unsent."""

        async def scenario():
            from textual.widgets import Input

            # Arrange
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                inp = app.query_one("#cmd", Input)

                # Act
                _paste(app, "AT+INFO")
                await until(pilot, lambda: inp.value == "AT+INFO")

                # Assert
                assert inp.value == "AT+INFO", "in the prompt, for editing"

        _run(scenario)


_SHOW_PLUGIN = '''\
from termapy.plugins import CmdResult, Command

VERSION = "{version}"


def _handler(ctx, args):
    """Print this file's version."""
    ctx.io.output(f"show {{VERSION}}")
    return CmdResult.ok(value="")


COMMAND = Command("Print the version.", name="show", handler=_handler)
'''


class TestPluginReload:
    """A plugin saved while the TUI runs loads at the next typed line or paste (registry plugin-reload-between-entries)."""

    @pytest.mark.rule("plugin-reload-between-entries")
    def test_a_typed_line_and_a_paste_each_load_the_saved_plugin_first(self, app_factory):
        """A typed line loads a new plugin before it runs; a paste after a save reloads once, before its first line."""

        async def scenario():
            from textual.widgets import Input

            from termapy.config import cfg_plugins_dir

            # Arrange
            app, _, path = app_factory(multiline_paste_delay_ms=0)
            async with app.run_test() as pilot:
                await pilot.pause()
                folder = cfg_plugins_dir(path)
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "show.py").write_text(_SHOW_PLUGIN.format(version="v1"))
                cmd_input = app.query_one("#cmd", Input)

                # Act -- a typed line, then a save and a paste of two lines
                cmd_input.value = "/show"
                cmd_input.focus()
                await pilot.press("enter")
                await until(pilot, lambda: "show v1" in app._get_screen_text())
                (folder / "show.py").write_text(_SHOW_PLUGIN.format(version="v22"))
                _paste(app, "/show\n/show\n")
                pasted = await until(
                    pilot,
                    lambda: app._get_screen_text().count("show v22") == 2 and not app._busy,
                    seconds=20,
                )

                # Assert
                assert pasted, f"both pasted lines ran:\n{app._get_screen_text()}"
                lines = [line.strip() for line in app._get_screen_text().splitlines()]
                reloads = [line for line in lines if line.startswith("Reloaded plugins:")]
                expected = [
                    "Reloaded plugins: show.py (proj, new)",
                    "Reloaded plugins: show.py (proj, changed)",
                ]
                assert reloads == expected, "one reload for the typed line, one for the paste"
                first_v22 = lines.index("show v22")
                assert lines.index(expected[1]) < first_v22, "the reload line comes first"

        _run(scenario)


class TestALineWaitsItsTurn:
    """A line entered while a script or on-connect commands run waits for them, then runs."""

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_tui_run_answers_after_its_lines(self, app_factory):
        """The TUI's /run returns once its script has run, failing with the count of failed lines."""

        async def scenario():
            # Arrange
            app, _, path = app_factory()
            _write_run_script(path, "bad", "/nope\n/print after\n")
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()

                # Act
                result, _ = await dispatch_on_worker(pilot, app, "/run bad", seconds=10.0)
                shown = await until(
                    pilot, lambda: "bad.run: 1 line failed" in app._get_screen_text()
                )

                # Assert
                actual = (result.success, result.error)
                expected = (False, "bad.run: 1 line failed")
                assert actual == expected, (
                    "the answer waits for the lines and counts the failed one"
                )
                assert shown, f"the count closes the run:\n{app._get_screen_text()}"

        _run(scenario)

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_tui_run_json_envelope_reports_the_failed_lines(self, app_factory):
        """``/run bad --json`` in the TUI writes success false and the count, after the script."""

        async def scenario():
            # Arrange
            app, _, path = app_factory()
            _write_run_script(path, "bad", "/nope\n")
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()

                # Act
                await dispatch_on_worker(pilot, app, "/run bad --json", seconds=10.0)
                shown = await until(pilot, lambda: '"success": false' in app._get_screen_text())
                text = app._get_screen_text()

                # Assert
                assert shown, f"the envelope says the run failed:\n{text}"
                assert '"error": "bad.run: 1 line failed"' in text, text

        _run(scenario)

    @pytest.mark.rule("typed-line-waits-its-turn")
    def test_a_line_entered_during_a_script_runs_after_it(self, app_factory):
        """The line says what it waits for, then runs after the script's last line, never between."""

        async def scenario():
            # Arrange
            app, _, path = app_factory()
            _write_run_script(path, "slow", "/print first\n/delay 500ms\n/print last\n")
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                start_on_worker(app, "/run slow")
                await until(pilot, lambda: app.repl.in_script)

                # Act
                app._submit_line("/print typed")
                await until(pilot, lambda: "> /print typed" in app._get_screen_text(), seconds=10.0)
                await until(pilot, lambda: not app._busy)
                text = app._get_screen_text()

                # Assert
                assert "/print typed runs when slow.run finishes." in text, text
                assert text.index("last") < text.index("> /print typed"), f"interleaved:\n{text}"

        _run(scenario)

    @pytest.mark.rule("typed-line-waits-its-turn")
    def test_a_stop_drops_the_waiting_line(self, app_factory):
        """Escape stops the script and drops the line waiting for it; the line stays in the history."""

        async def scenario():
            # Arrange
            app, _, path = app_factory()
            _write_run_script(path, "slow", "/delay 30s\n")
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                start_on_worker(app, "/run slow")
                await until(pilot, lambda: app.repl.in_script)
                app._submit_line("/print typed")
                await until(pilot, lambda: "runs when slow.run finishes" in app._get_screen_text())

                # Act
                app.action_stop_script()
                await until(pilot, lambda: "Not run:" in app._get_screen_text(), seconds=10.0)
                await until(pilot, lambda: not app._busy)
                text = app._get_screen_text()

                # Assert
                assert "Not run: /print typed (the script was stopped)." in text, text
                assert "> /print typed" not in text, "the waiting line never ran"
                assert app.history[-1] == "/print typed", "the line is in the history to run again"

        _run(scenario)

    @pytest.mark.rule("typed-line-waits-its-turn")
    def test_a_second_enter_while_a_line_waits_is_busy(self, app_factory):
        """Only one line waits: Enter on another answers Busy and leaves it in the prompt."""

        async def scenario():
            # Arrange
            from textual.widgets import Input

            app, _, path = app_factory()
            _write_run_script(path, "slow", "/delay 30s\n")
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                start_on_worker(app, "/run slow")
                await until(pilot, lambda: app.repl.in_script)
                app._submit_line("/print one")
                await until(pilot, lambda: "runs when slow.run finishes" in app._get_screen_text())
                inp = app.query_one("#cmd", Input)
                inp.value = "/print two"

                # Act
                await inp.action_submit()
                await pilot.pause()
                busy = await until(pilot, lambda: app._BUSY_MSG in app._get_screen_text())
                kept = inp.value
                app.action_stop_script()
                await until(pilot, lambda: not app._busy and not app.repl.in_script, seconds=10.0)

                # Assert
                assert (busy, kept) == (True, "/print two"), (
                    "Busy, and the line stays in the prompt"
                )

        _run(scenario)

    @pytest.mark.rule("paste-waits-for-on-connect")
    def test_a_connect_inside_a_script_finishes_its_setup_first(self, app_factory):
        """The on-connect commands run before the script's next line, and the count returns to none."""

        async def scenario():
            # Arrange
            app, _, path = app_factory(tui_on_connect_cmd="/print hook")
            _write_run_script(path, "setup", "/port.connect\n/print after\n")
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()

                # Act
                await dispatch_on_worker(pilot, app, "/run setup", seconds=10.0)
                await until(pilot, lambda: "hook" in app._get_screen_text(), seconds=5.0)
                await until(pilot, lambda: app._on_connect_runs == 0)
                text = app._get_screen_text()
                runs = app._on_connect_runs
                app._disconnect()

                # Assert
                assert text.index("hook") < text.index("after"), f"interleaved:\n{text}"
                assert runs == 0, "the run is counted out"

        _run(scenario)

    @pytest.mark.rule("typed-line-waits-its-turn")
    def test_a_line_entered_after_a_connect_waits_for_its_setup(self, app_factory):
        """A line entered while the on-connect script runs goes after it, as a pasted line does."""

        async def scenario():
            # Arrange
            app, _, path = app_factory(tui_on_connect_cmd="/run setup")
            _write_run_script(path, "setup", "/delay 500ms\n/print hook\n")
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                app._submit_line("/port.connect")
                await until(pilot, lambda: app.repl.in_script, seconds=5.0)

                # Act
                app._submit_line("/print after")
                await until(pilot, lambda: "> /print after" in app._get_screen_text(), seconds=10.0)
                await until(pilot, lambda: not app._busy)
                text = app._get_screen_text()
                app._disconnect()

                # Assert
                assert "/print after runs when setup.run finishes." in text, text
                assert text.index("hook") < text.index("> /print after"), f"interleaved:\n{text}"

        _run(scenario)

    @pytest.mark.rule("typed-line-waits-its-turn")
    def test_a_line_entered_during_the_settling_pause_waits_too(self, app_factory):
        """On-connect commands that are not a script hold the line as well, and say so."""

        async def scenario():
            # Arrange
            app, _, _ = app_factory(tui_on_connect_cmd="/delay 500ms")
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                app._submit_line("/port.connect")
                await until(pilot, lambda: app._on_connect_runs > 0 and not app._busy)

                # Act
                app._submit_line("/print after")
                await until(pilot, lambda: "> /print after" in app._get_screen_text(), seconds=10.0)
                await until(pilot, lambda: not app._busy)
                text = app._get_screen_text()
                app._disconnect()

                # Assert
                assert "/print after runs when the on-connect commands finish." in text, text

        _run(scenario)


class TestBusyLook:
    """A typed command greys the bar only if it is still running after _BUSY_LOOK_DELAY_S."""

    @staticmethod
    async def _enter(pilot, app, line: str) -> list[bool]:
        """Type ``line``, press Enter, wait for it to finish; return every value the bar's disabled took."""
        from textual.widgets import Input

        seen: list[bool] = []

        def record(value: bool) -> None:
            seen.append(value)

        app.watch(app.query_one("#bottom-bar"), "disabled", record, init=False)
        inp = app.query_one("#cmd", Input)
        inp.value = line
        inp.focus()
        await pilot.pause()
        await pilot.press("enter")
        await until(pilot, lambda: not app._busy, seconds=5.0)
        await pilot.pause(0.3)
        return seen

    def test_a_quick_command_never_greys_the_bar(self, app_factory):
        """A command that finishes at once leaves the buttons alone: greying them made them flash."""

        async def scenario():
            app, _, _ = app_factory()
            # The delay is wall-clock time, and under tox's parallel load even
            # /print can outlast the real 150 ms.  What is pinned is that a
            # command finishing inside the delay never greys the bar, not how
            # fast /print runs, so this app waits 3 s.
            app._BUSY_LOOK_DELAY_S = 3.0
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                seen = await self._enter(pilot, app, "/print quick")

                # Assert
                assert seen == [], "a quick command greyed the bar: the buttons flash"
                assert app.query_one("#cmd").placeholder != "Running... escape to cancel", (
                    "a quick command showed the busy placeholder"
                )

        _run(scenario)

    @pytest.mark.timing
    def test_a_slow_command_greys_the_bar_and_restores_it(self, app_factory):
        """A command still running after the delay greys the bar, and it comes back when it ends."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                seen = await self._enter(pilot, app, "/delay 600ms")

                # Assert
                assert seen == [True, False], "greyed while it ran, then back"
                assert not app.query_one("#bottom-bar").disabled

        _run(scenario)

    @pytest.mark.rule("ui-timer-stale-fire")
    def test_a_busy_look_timer_firing_after_its_command_ended_changes_nothing(self, app_factory):
        """A stopped timer can still fire once (Textual's Windows sleep): after _end_busy, its fire leaves the bar usable.

        Found 2026-11-01: a help page that rendered in about
        _BUSY_LOOK_DELAY_S greyed the bar after it ended, and every click
        answered Busy until the app was restarted.
        """
        from textual.widgets import Input

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                bar = app.query_one("#bottom-bar")
                inp = app.query_one("#cmd", Input)
                placeholder = inp.placeholder

                # Arrange -- a command begins and ends before its busy look is due
                app._begin_busy("Running... escape to cancel")
                stale = app._busy_generation
                app._end_busy()

                # Act -- the timer set for that command fires anyway
                app._show_busy_look(stale, "Running... escape to cancel")
                await pilot.pause()

                # Assert
                actual = (app._busy, bar.disabled, app._busy_look_shown, inp.placeholder)
                expected = (False, False, False, placeholder)
                assert actual == expected, (
                    "a late busy look greyed the bar: every click answers Busy"
                )

        _run(scenario)


class TestRunLast:
    """What the prompt keeps for /run.last: a line typed and Entered, never a pasted one."""

    def test_enter_keeps_the_line_and_run_last_replays_it(self, app_factory):
        """A line Entered at the prompt is kept, and /run.last 1 runs it again on screen."""

        async def scenario():
            from textual.widgets import Input

            # Arrange
            app, _, path = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                inp = app.query_one("#cmd", Input)

                def kept() -> list[str]:
                    return [line.text for line in app.repl.typed_lines.lines(path)]

                # Act
                inp.value = "/print typed-once"
                inp.focus()
                await pilot.pause()
                await pilot.press("enter")
                await until(pilot, lambda: kept() and not app._busy)
                inp.value = "/run.last 1"
                await pilot.pause()
                await pilot.press("enter")
                await until(pilot, lambda: app._get_screen_text().count("typed-once") == 4)

                # Assert
                actual = app._get_screen_text().count("typed-once")
                assert actual == 4, "the echo and output of the typed line, then of its replay"
                assert kept() == ["/print typed-once"], "the typed line is kept, /run.last is not"

        _run(scenario)

    @pytest.mark.rule("typed-lines-one-feed")
    def test_a_paste_is_not_kept(self, app_factory):
        """The lines a paste runs are never kept, so /run.last never replays a paste."""

        async def scenario():
            # Arrange
            app, _, path = app_factory(multiline_paste_delay_ms=0)
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                _paste(app, "/print pasted-one\n/print pasted-two\n")
                await until(pilot, lambda: "pasted-two" in app._get_screen_text())

                # Assert
                assert "pasted-two" in app._get_screen_text(), "the paste ran"
                assert app.repl.typed_lines.lines(path) == [], "a paste feeds nothing"

        _run(scenario)


class _RaisingPort:
    """A SerialPort whose write() fails, e.g. the adapter is unplugged mid-send.

    Shaped like ``SerialPort`` for the one member ``_serial_write`` touches.
    """

    def __init__(self) -> None:
        self.writes = 0

    def write(self, data: bytes) -> None:
        self.writes += 1
        raise serial.SerialException("simulated unplug")


class TestSharedStateRaces:
    """Fields the reader thread nulls under the main thread's feet.

    Each of these methods used to read a shared field, pass a truth check,
    and then use the field -- so a teardown landing in that gap produced an
    exception the handler did not catch.  The fixes bind the field to a
    local and widen the caught set; these tests drive the *observable* half
    (a handle that is closed, a widget that is gone, a port that fails),
    which is what the uncaught exception rode in on.
    """

    @pytest.mark.rule("tx-only-what-went-out")
    def test_write_failure_is_reported_not_raised(self, app_factory):
        """A send the port refuses is a failed command on screen, not an exception in the worker."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- connected, then the adapter fails the way an
                # unplugged one does
                assert app._connect() is True, "DEMO port should connect"
                port = _RaisingPort()
                app._engine._serial_port = port

                # Act -- the command every typed line is rewritten to
                result, _ = await dispatch_on_worker(pilot, app, "/term.send AT")
                await pilot.pause()

                # Assert
                assert port.writes == 1, "the write was attempted on the bound port"
                assert result.success is False, "a failed write is a failed command"
                text = app._get_screen_text()
                assert "Send error: simulated unplug" in text, (
                    f"a failed send must be reported. Screen was: {text!r}"
                )
                assert app.is_running, "a failed write must not kill the app"
                app._disconnect()

        _run(scenario)

    @pytest.mark.rule("tx-only-what-went-out")
    def test_missing_port_fails_the_send_and_logs_no_tx(self, app_factory):
        """With the port nulled by teardown a send fails visibly and logs no TX line."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- the port object still open, the write wrapper
                # gone: exactly what the reader's finally leaves behind
                assert app._connect() is True, "DEMO port should connect"
                app._engine._serial_port = None
                app._open_log()

                # Act
                result, _ = await dispatch_on_worker(pilot, app, "/term.send AT")
                await pilot.pause()

                # Assert
                assert result.error == f"Send error: {STATE_MESSAGES['serial_connected']}", (
                    "a send with no port is a failed command, not a silent drop"
                )
                logged = Path(app.session_log_path()).read_text(encoding="utf-8")
                tx_lines = [line for line in logged.splitlines() if line.endswith("> AT")]
                assert tx_lines == [], f"no TX line may claim bytes went out. Log was: {logged!r}"
                app._disconnect()

        _run(scenario)

    def test_log_line_survives_a_handle_closed_under_it(self, app_factory):
        """``/log.delete`` closes the session log from a dispatch worker.

        The reader thread can already be inside ``_log_line`` when that
        happens: the write then lands on a closed file, which raises
        ``ValueError`` -- not the ``OSError`` the handler used to catch.
        """

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                app._open_log()
                assert app.session_log.fh is not None, "a config on disk opens a log"
                app.session_log.fh.close()  # the close half of /log.delete

                # Act / Assert -- reaching the next line is the assertion
                app._log_line("<", "arrives after the close")
                await pilot.pause()
                assert app.is_running, (
                    "a log handle closed under the writer must be swallowed, "
                    "not raised onto the reader thread"
                )

        _run(scenario)

    def test_markup_write_survives_a_missing_output_widget(self, app_factory):
        """``_write_output_markup`` was the one output helper with no guard.

        Its sibling ``_status`` already caught the
        shutdown race; this one queried ``#output`` bare, so a plugin writing
        markup during teardown raised ``NoMatches``.
        """

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- the widget is gone, as during teardown
                from textual.widgets import RichLog

                await app.query_one("#output", RichLog).remove()
                await pilot.pause()

                # Act / Assert -- reaching the next line is the assertion
                app._write_output_markup("[green]late markup[/green]")
                assert app.is_running, (
                    "markup written after #output is gone must be dropped, not raised"
                )

        _run(scenario)


@pytest.mark.timing
class TestDispatchContention:
    """D3: a refused dispatch is not a delayed command, it is a lost one.

    The guard must stay non-blocking on the MAIN thread -- a worker holding
    it can be parked in ``call_from_thread``, so a main thread that waits
    closes the cycle.  Off main there is no cycle, so a worker waits rather
    than dropping the line on the floor.
    """

    @pytest.mark.rule("dispatch-guard-main-never-parks")
    def test_a_worker_waits_for_the_guard_instead_of_dropping_the_line(self, app_factory):
        """An off-main dispatch blocks while the guard is held, then runs once it frees."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- another thread holds the guard, the way a
                # command still running holds it.
                held = threading.Event()
                release = threading.Event()

                def holder() -> None:
                    app._dispatch_guard.acquire()
                    held.set()
                    release.wait(5)
                    app._dispatch_guard.release()

                keeper = threading.Thread(target=holder)
                keeper.start()
                assert held.wait(5), "precondition: the guard is held"

                # Act -- a dispatch worker asks for it mid-hold
                box: list = []
                worker = threading.Thread(
                    target=lambda: box.append(app._dispatch_single("/print waited"))
                )
                worker.start()
                await asyncio.sleep(0.2)

                # Assert -- waiting, not refused.  The main thread stayed
                # responsive throughout (this await proves it).
                assert box == [], (
                    f"an off-main dispatch must wait for the guard, not skip the line, got {box}"
                )

                # Act -- the holder finishes
                release.set()
                deadline = asyncio.get_running_loop().time() + 5.0
                while not box and asyncio.get_running_loop().time() < deadline:
                    await asyncio.sleep(0.02)
                worker.join(5)
                keeper.join(5)

                # Assert
                assert box and box[0].success is True, (
                    "the line must run once the guard frees; on a serial tool "
                    f"a skipped line never reaches the device. Got {box}"
                )

        _run(scenario)

    @pytest.mark.rule("dispatch-guard-main-never-parks")
    def test_the_main_thread_is_refused_immediately(self, app_factory):
        """Deadlock-freedom, pinned.

        If main ever waits for the guard it can park behind a worker that is
        itself parked in ``call_from_thread`` waiting for main.
        """

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                held = threading.Event()
                release = threading.Event()

                def holder() -> None:
                    app._dispatch_guard.acquire()
                    held.set()
                    release.wait(5)
                    app._dispatch_guard.release()

                keeper = threading.Thread(target=holder)
                keeper.start()
                assert held.wait(5), "precondition: the guard is held"

                # Act -- main asks for a guard it cannot afford to wait on
                t0 = time.monotonic()
                result = app._dispatch_single("/print main")
                elapsed = time.monotonic() - t0
                release.set()
                keeper.join(5)

                # Assert
                assert result.success is False, "main is refused, never queued"
                assert elapsed < app._DISPATCH_WAIT_S / 2, (
                    "the main thread must be refused immediately, not after "
                    f"the off-main wait; took {elapsed:.2f}s"
                )

        _run(scenario)


class TestMarshalling:
    """Every worker-thread path onto a widget must go through the main thread."""

    def test_the_app_owns_its_main_thread_id(self, app_factory):
        """D4: the marshalling decision no longer reads Textual private API.

        ``App._thread_id`` is private, set by ``_thread_init`` and zeroed
        after shutdown; four output helpers branch on it.
        """

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Assert -- on_mount stamped the loop thread, which is the
                # thread this scenario runs on.
                actual = app._main_thread_id
                expected = threading.get_ident()
                assert actual == expected, (
                    "on_mount runs on the event-loop thread, so that is the "
                    f"id to compare against; got {actual} vs {expected}"
                )

        _run(scenario)

    @pytest.mark.rule("output-helpers-marshal")
    def test_status_from_a_worker_reaches_the_screen(self, app_factory):
        """The id is only useful if it still routes a worker's output."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act -- exactly what a dispatch worker does
                done = threading.Event()

                def worker() -> None:
                    app._status("from a worker", "green")
                    done.set()

                threading.Thread(target=worker, daemon=True).start()
                deadline = asyncio.get_running_loop().time() + 5.0
                while not done.is_set() and asyncio.get_running_loop().time() < deadline:
                    await asyncio.sleep(0.02)
                await pilot.pause()

                # Assert
                assert done.is_set(), "the worker's status call must not park"
                text = app._get_screen_text()
                assert "from a worker" in text, (
                    f"off-main status must marshal onto #output, got {text!r}"
                )

        _run(scenario)

    @pytest.mark.rule("output-helpers-marshal")
    def test_find_bar_updates_are_marshalled(self, app_factory):
        """T12: the one internal-handle slot wired without marshalling.

        ``/find`` runs on a dispatch worker and mutates widgets, while
        ``_write_batch`` auto-dismisses the overlay from the main thread.
        """

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                internal = app.repl.ctx.internal

                # Assert -- the slot is a marshalling wrapper, not the bare
                # method.  This is the defect itself: every sibling slot
                # forwards through _on_main or call_later.
                assert internal.update_find_bar != app._update_find_bar, (
                    "update_find_bar must be wired through the main-thread "
                    "forwarder, not bound straight to the widget mutator"
                )

                # Act -- drive it from a worker, as /find does
                done = threading.Event()
                threading.Thread(
                    target=lambda: (internal.update_find_bar(None), done.set()),
                    daemon=True,
                ).start()
                deadline = asyncio.get_running_loop().time() + 5.0
                while not done.is_set() and asyncio.get_running_loop().time() < deadline:
                    await asyncio.sleep(0.02)
                await pilot.pause()

                # Assert
                assert done.is_set(), "the worker's find-bar update must not park"
                from textual.widgets import RichLog

                assert app.query_one("#output", RichLog).display is True, (
                    "a None state hides the frozen view and restores #output"
                )

        _run(scenario)

    @pytest.mark.rule("output-helpers-marshal")
    def test_connection_hooks_from_a_worker_run_on_main(self, tmp_path):
        """/port.connect and /port.disconnect run on a worker; their UI hooks run on main."""

        async def scenario():
            from termapy.app import SerialTerminal

            ran_on: dict[str, int] = {}

            class _Recording(SerialTerminal):
                """Records the thread each connection-hook body runs on, then runs it."""

                def _show_connected(self, message: str) -> None:
                    ran_on["connected"] = threading.get_ident()
                    super()._show_connected(message)

                def _show_disconnected(self) -> None:
                    ran_on["disconnected"] = threading.get_ident()
                    super()._show_disconnected()

            cfg, path = _write_cfg(tmp_path)
            app = _Recording(cfg, path)
            app.repl.global_root = tmp_path
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act -- connect then disconnect from a worker, as the commands do
                worker = threading.Thread(
                    target=lambda: (app._connect(), app._disconnect()), daemon=True
                )
                worker.start()
                deadline = asyncio.get_running_loop().time() + 5.0
                while worker.is_alive() and asyncio.get_running_loop().time() < deadline:
                    await asyncio.sleep(0.02)
                await pilot.pause()

                # Assert
                assert worker.is_alive() is False, "the worker's hooks must not park"
                expected = {
                    "connected": app._main_thread_id,
                    "disconnected": app._main_thread_id,
                }
                assert ran_on == expected, (
                    "the hooks touched widgets from the worker thread instead of forwarding to main"
                )

        _run(scenario)


@pytest.mark.rule("reconnect-survives-connect-attempts")
class TestAutoReconnect:
    """Each reconnect run owns its cancel token."""

    @pytest.mark.timing
    def test_a_failed_connect_while_retrying_leaves_it_retrying(self, app_factory):
        """A connect attempt that fails during auto-reconnect neither ends nor replaces the run."""

        async def scenario():
            app, _, _ = app_factory(auto_reconnect=True)
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- auto-reconnect retrying a port that never opens
                app.repl._cfg_data["serial"]["port"] = "DEMO_FAIL"
                app._auto_reconnect()
                run = app._reconnect_stop
                assert app._reconnecting is True, "auto-reconnect is retrying"

                # Act -- a connect attempt on a worker, as /port.connect makes
                worker = threading.Thread(target=app._connect, daemon=True)
                worker.start()
                deadline = asyncio.get_running_loop().time() + 5.0
                while worker.is_alive() and asyncio.get_running_loop().time() < deadline:
                    await asyncio.sleep(0.02)
                await asyncio.sleep(0.5)  # longer than the loop's 0.25 s tick
                await pilot.pause()

                # Assert
                try:
                    assert app._reconnecting is True, (
                        "the failed connect ended the retrying: the reader's stop "
                        "event was the loop's too, and the restart was swallowed"
                    )
                    assert app._reconnect_stop is run, "the same run is still the live one"
                finally:
                    app._reconnect_stop.set()

        _run(scenario)

    @pytest.mark.timing
    def test_a_successful_connect_ends_the_retrying(self, app_factory):
        """A connect that succeeds while retrying ends the run, and no spinner frame paints over Connected."""

        async def scenario():
            from textual.widgets import Button

            app, _, _ = app_factory(auto_reconnect=True)
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- retrying long enough for spinner frames to be in flight
                app.repl._cfg_data["serial"]["port"] = "DEMO_FAIL"
                app._auto_reconnect()
                await asyncio.sleep(0.3)

                # Act
                connected = app._connect("DEMO")
                await asyncio.sleep(0.6)
                await pilot.pause()

                # Assert
                assert connected is True, "the DEMO port opens"
                assert app._reconnecting is False, "a connect that succeeded ends the retrying"
                label = str(app.query_one("#title-right", Button).label).strip()
                assert label == "Connected", "no stale spinner frame paints over Connected"
                app._disconnect()

        _run(scenario)

    @pytest.mark.rule("reconnect-opens-once")
    def test_a_live_run_finishes_the_connection_it_opened(self, app_factory):
        """The TUI finishes the port a run opened -- reader started, Connected shown -- without reopening it."""

        async def scenario():
            from textual.widgets import Button

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- what reconnect_loop leaves: the port open, no reader
                assert app._engine.connect() is True, "the DEMO port opens"
                port = app._engine.port_obj

                # Act
                app._finish_reconnect(threading.Event(), port)
                await pilot.pause()

                # Assert
                try:
                    assert app._engine.port_obj is port, "the run's port is kept, not reopened"
                    assert app._engine._reader_thread is not None, "the reader was started"
                    label = str(app.query_one("#title-right", Button).label).strip()
                    assert label == "Connected", "the TUI shows the reconnect"
                finally:
                    app._disconnect()

        _run(scenario)

    @pytest.mark.rule("reconnect-opens-once")
    def test_a_cancelled_run_closes_only_the_port_it_opened(self, app_factory):
        """A run cancelled while its open was in flight closes its own port and never another."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- a cancelled run (the title-bar button, a config switch)
                cancelled = threading.Event()
                cancelled.set()
                assert app._engine.connect() is True, "the DEMO port opens"

                # Act -- first a port some other connect opened since, then the run's own
                app._finish_reconnect(cancelled, object())
                kept = app.is_connected
                app._finish_reconnect(cancelled, app._engine.port_obj)

                # Assert
                assert kept is True, "a cancelled run closed a port it did not open"
                assert app.is_connected is False, (
                    "a cancelled run left its port open with no reader behind a Disconnected UI"
                )

        _run(scenario)


class TestSessionLog:
    """The session log is the transcript: every channel a command writes lands in it once."""

    def test_markup_output_is_logged_as_text_and_its_echo_is_not(self, app_factory):
        """A command's markup output reaches the log as rendered text under #; its echo stays out (the > line has it)."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                app.repl.ctx.ns("flags")["echo_repl"] = True
                command = "/var.set MARKUP_TAG [ok] boot"

                # Act -- off the main thread, as every typed command runs
                done = threading.Event()
                threading.Thread(
                    target=lambda: (app._dispatch_single(command), done.set()),
                    daemon=True,
                ).start()
                deadline = asyncio.get_running_loop().time() + 5.0
                while not done.is_set() and asyncio.get_running_loop().time() < deadline:
                    await asyncio.sleep(0.02)
                await pilot.pause()

                # Assert
                log = Path(app.session_log_path()).read_text(encoding="utf-8")
                assert "#   $(MARKUP_TAG) = [ok] boot" in log, (
                    f"markup output logged as its text:\n{log}"
                )
                assert log.count(command) == 1, f"the command is logged once, as its > line:\n{log}"

        _run(scenario)

    def test_log_commands_work_on_the_tuis_own_log(self, app_factory):
        """/log.dump reads the TUI's own log, and /log.delete closes the open file before removing it."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                app._open_log()
                app._status("tui-was-here")
                log_path = app.session_log_path()
                assert log_path is not None and log_path.exists(), "the TUI keeps a log"

                # Act -- off the main thread, as every typed command runs
                results: dict = {}

                def run() -> None:
                    results["dump"] = app._dispatch_single("/log.dump")
                    results["delete"] = app._dispatch_single("/log.delete")

                worker = threading.Thread(target=run, daemon=True)
                worker.start()
                deadline = asyncio.get_running_loop().time() + 5.0
                while worker.is_alive() and asyncio.get_running_loop().time() < deadline:
                    await asyncio.sleep(0.02)
                await pilot.pause()

                # Assert
                assert results["dump"].success, results["dump"].error
                assert results["delete"].value == str(log_path), "the TUI's own log was deleted"
                assert not log_path.exists(), "the file is gone"
                assert app.session_log.fh is None, "the TUI let go of the file before the delete"

        _run(scenario)

    def test_multi_line_output_logs_every_line_with_its_prefix(self, app_factory):
        """A multi-line message, plain or markup, is one # entry per line; a blank line stays one empty entry."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act -- on the main thread, where both helpers log
                app._status("plain one\nplain two")
                app._write_output_markup("[cyan]tree[/]\n├── leaf", log=True)
                app._write_output_markup("", log=True)
                await pilot.pause()

                # Assert
                lines = Path(app.session_log_path()).read_text(encoding="utf-8").splitlines()
                logged = [line.split("] ", 1)[1] for line in lines[-5:]]
                assert logged == ["# plain one", "# plain two", "# tree", "# ├── leaf", "# "], (
                    f"every line carries the prefix, markup flattened:\n{lines[-5:]}"
                )

        _run(scenario)


class TestRawEcho:
    """/term.raw echoes through the engine's one echo builder."""

    def test_raw_echo_expands_the_echo_format(self, app_factory):
        """The /term.raw echo reads echo_fmt like every other echo: $(CFG) expands, [ok] stays text."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test(size=(120, 30)) as pilot:
                await pilot.pause()
                app.repl.ctx.ns("flags")["echo_repl"] = True

                # Act -- not connected, so the line is echoed and refused, never sent
                await dispatch_on_worker(pilot, app, "/term.raw AT[ok]")
                await pilot.pause()

                # Assert
                text = app._get_screen_text()
                assert "proj> /term.raw AT[ok]" in text, (
                    f"the echo expands $(CFG) and keeps the brackets:\n{text}"
                )
                assert "$(CFG)" not in text, "the variable never shows unexpanded"

        _run(scenario)


class TestConfirmIsStopAware:
    """T14: ``_confirm`` parked on an unbounded ``event.wait()``.

    The dialog's own bindings cover the normal path, but a stop or a
    shutdown with the modal up left the worker waiting forever -- and
    teardown joins the threads workers run on.
    """

    @pytest.mark.rule("confirm-off-main")
    def test_a_script_stop_releases_a_waiting_confirm(self, app_factory):
        """A script stop with the modal up releases the waiting worker, failing closed (False)."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- a worker parked on the dialog, as /confirm is
                box: list = []
                worker = threading.Thread(
                    target=lambda: box.append(app._confirm("Proceed?")),
                    daemon=True,
                )
                worker.start()
                await asyncio.sleep(0.3)
                assert box == [], "precondition: the confirm is still waiting"

                # Act -- the user stops the script while the modal is up
                app.repl.script_stop_event.set()
                deadline = asyncio.get_running_loop().time() + 5.0
                while not box and asyncio.get_running_loop().time() < deadline:
                    await asyncio.sleep(0.05)
                worker.join(2)

                # Assert
                assert box, (
                    "a stopped run must release the confirm; an unbounded "
                    "wait here is a worker teardown can never join"
                )
                assert box[0] is False, "an abandoned confirm fails closed"
                app.repl.script_stop_event.clear()

        _run(scenario)

    @pytest.mark.timing
    @pytest.mark.rule("confirm-off-main")
    def test_a_stop_before_the_dialog_shows_releases_the_confirm(self, app_factory):
        """A stop that lands after the question is asked but before its dialog shows still releases it.

        The main thread is held with a blocking sleep, standing in for a loaded
        machine, so the worker is parked in ``call_from_thread`` when the stop
        is set.  Until 2026-11-22 ``_ask`` judged staleness after that call,
        read this stop as one left from before, and never returned.  Marked
        ``timing``: it assumes the worker reaches ``_ask`` within the sleep.
        """

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- the worker asks while main cannot show the dialog yet
                box: list = []
                asked = threading.Event()

                def ask() -> None:
                    asked.set()
                    box.append(app._confirm("Proceed?"))

                worker = threading.Thread(target=ask, daemon=True)
                worker.start()
                assert asked.wait(5), "the worker started"
                time.sleep(0.2)  # main held: the worker waits in call_from_thread

                # Act -- the stop lands before the dialog does
                app.repl.script_stop_event.set()
                await _await_until(lambda: bool(box), "the confirm returned")
                worker.join(2)

                # Assert
                assert box == [False], "a stop after the question is asked releases it, closed"
                app.repl.script_stop_event.clear()

        _run(scenario)


class TestBatchedOutputIsEquivalent:
    """E1-E3 traded per-line work for per-batch work.

    The speed is measured out of band (a per-line RichLog.write ran
    605-669 us; one combined write for a 50-line batch ran ~9 ms).  What
    these pin is the part a benchmark cannot: that the batch renders,
    logs and captures exactly what the per-line version did.
    """

    def test_every_line_of_a_batch_reaches_the_screen_in_order(self, app_factory):
        """All 50 lines of one combined write render, with the first ahead of the last."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                app._write_batch([f"line {i}" for i in range(50)])
                await pilot.pause()

                # Assert
                text = app._get_screen_text()
                first = text.find("line 0")
                last = text.find("line 49")
                assert first != -1 and last != -1, "every line of the batch renders"
                assert first < last, "one combined write must preserve line order"

        _run(scenario)

    def test_escapes_are_stripped_when_color_is_off(self, app_factory):
        """With color off, device SGR escapes in a batch are stripped, not shown as literals."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                app.repl.ctx.ns("flags")["color"] = False

                # Act -- device SGR color arriving with color rendering off
                app._write_batch(["\x1b[31mRED-TEXT\x1b[0m"])
                await pilot.pause()

                # Assert
                text = app._get_screen_text()
                assert "RED-TEXT" in text, "the text still shows"
                assert "[31m" not in text, (
                    "with color off the escapes are stripped, not leaked as "
                    f"literal characters. Screen was: {text!r}"
                )

        _run(scenario)

    @pytest.mark.rule("color-off-is-all-color")
    def test_color_off_writes_termapy_lines_plain_with_their_links(self, app_factory):
        """With color off a status line, a markup line and a linked row render with no color, and the link still carries its click action."""
        from rich.style import Style
        from textual.widgets import RichLog

        from termapy.plugins.views import Link, Piece
        from termapy.widgets import LINK_META

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                log = app.query_one("#output", RichLog)
                app.repl.ctx.ns("flags")["color"] = False

                # Act
                app._status("a status line", "green")
                app._write_output_markup("[bold red]a markup line[/]")
                app._write_link_segments([Piece("/help", Link("help"), "cyan")], color=None)
                await pilot.pause()

                # Assert
                written = log.lines[-3:]
                colored = [
                    segment.text
                    for strip in written
                    for segment in strip
                    if segment.style is not None and (segment.style.color or segment.style.bgcolor)
                ]
                assert colored == [], f"color off, yet these segments carry a color: {colored}"
                link = next(segment for segment in written[-1] if segment.text == "/help")
                assert isinstance(link.style, Style) and LINK_META in link.style.meta, (
                    "the link lost its click action"
                )
                assert link.style.underline, "the link lost its underline"
                assert "".join(segment.text for segment in written[0]).startswith("a status line")

        _run(scenario)

    def test_the_batch_logs_one_entry_per_line(self, app_factory):
        """One batched log write still yields one RX-prefixed log line per received line."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                app._open_log()

                # Act
                app._write_batch(["alpha", "beta", "gamma"])
                await pilot.pause()

                # Assert -- one write and one flush, but still one line each
                logged = Path(app.session_log_path()).read_text(encoding="utf-8")
                rx = [ln for ln in logged.splitlines() if ln.endswith(("alpha", "beta", "gamma"))]
                actual = len(rx)
                assert actual == 3, f"one log line per received line, got {actual}"
                assert all(" < " in ln for ln in rx), "each keeps the RX prefix"

        _run(scenario)

    def test_a_text_capture_receives_the_stripped_lines(self, app_factory):
        """The capture tap now reuses the strip the render already did."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                target = Path(app.config_path).parent / "cap" / "out.txt"
                target.parent.mkdir(parents=True, exist_ok=True)
                started = app._capture.start(path=target, file_mode="w", mode="text", duration=30.0)
                assert started is True, "precondition: capture running"

                # Act
                app._write_batch(["\x1b[32mplain\x1b[0m", "second"])
                await pilot.pause()
                app._capture.stop()

                # Assert
                actual = target.read_text(encoding="utf-8")
                assert actual == "plain\nsecond\n", (
                    f"captured text is ANSI-stripped and complete, got {actual!r}"
                )

        _run(scenario)


class TestTheCapturesFile:
    """The file a running capture writes is the capture's in the TUI too."""

    @pytest.mark.rule("capture-file-held")
    def test_a_redirect_onto_the_captures_file_is_refused(self, app_factory):
        """The TUI's capture holds its file as every frontend's does: > onto it fails and its lines stay."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                target = Path(app.config_path).parent / "cap" / "out.txt"
                started = app._capture.start(path=target, file_mode="w", mode="text", duration=30.0)
                assert started is True, "precondition: capture running"
                app._capture.feed_text(["first reply"])

                # Act
                result, _ = await dispatch_on_worker(pilot, app, "/print planted > out.txt")
                app._capture.feed_text(["second reply"])
                app._capture.stop()

                # Assert
                assert result.success is False, "the redirect is refused"
                actual = target.read_text(encoding="utf-8")
                assert actual == "first reply\nsecond reply\n", (
                    f"the capture keeps both replies, got {actual!r}"
                )

        _run(scenario)


class TestScreenshots:
    """/ss.svg, /ss.png and /ss.txt save a new file every time, and their .silent forms say nothing."""

    def test_two_screenshots_in_one_second_are_two_files(self, app_factory):
        """/ss.svg x then /ss.svg.silent x, back to back, leave two files: the second does not replace the first."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                folder = Path(app.repl.ss_dir)

                # Act
                first, _ = await dispatch_on_worker(pilot, app, "/ss.svg twice")
                second, _ = await dispatch_on_worker(pilot, app, "/ss.svg.silent twice")
                await until(pilot, lambda: "2 svg" in str(app.query_one("#btn-ss-dir").tooltip))

                # Assert
                assert first.success and second.success, (first.error, second.error)
                actual = sorted(path.name for path in folder.glob("twice_*.svg"))
                assert len(actual) == 2, f"one file per screenshot: {actual}"
                assert first.value != second.value, "each command answers with its own file"

        _run(scenario)

    def test_a_text_screenshot_saves_the_lines_it_names_and_is_counted(self, app_factory):
        """/ss.txt x -1 saves the screen's first line, /ss.txt.silent x 2 its last two, and the SS button counts both."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                expected_first = app._get_screen_text().splitlines()[0]

                # Act
                first, _ = await dispatch_on_worker(pilot, app, "/ss.txt slice -1")
                last, _ = await dispatch_on_worker(pilot, app, "/ss.txt.silent slice 2")
                await until(pilot, lambda: "2 txt" in str(app.query_one("#btn-ss-dir").tooltip))

                # Assert
                assert first.success and last.success, (first.error, last.error)
                actual = Path(first.value).read_text(encoding="utf-8")
                assert actual == expected_first, "N<0 saves the first N lines"
                actual = len(Path(last.value).read_text(encoding="utf-8").splitlines())
                assert actual == 2, "N>0 saves the last N lines"

        _run(scenario)

    def test_png_screenshots_are_the_screen_and_counted(self, app_factory):
        """/ss.png x then /ss.png.silent x leave two PNGs the screen's size, and the SS button counts them."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                folder = Path(app.repl.ss_dir)
                view_box = app.export_screenshot().split('viewBox="', 1)[1].split('"', 1)[0]
                expected_size = tuple(round(float(n)) for n in view_box.split()[2:])

                # Act
                first, _ = await dispatch_on_worker(pilot, app, "/ss.png twice", 30.0)
                second, _ = await dispatch_on_worker(pilot, app, "/ss.png.silent twice", 30.0)
                await until(pilot, lambda: "2 png" in str(app.query_one("#btn-ss-dir").tooltip))

                # Assert
                assert first.success and second.success, (first.error, second.error)
                files = sorted(folder.glob("twice_*.png"))
                answered = sorted(Path(value).name for value in (first.value, second.value))
                assert [path.name for path in files] == answered, (
                    "each command answers with its own file"
                )
                for path in files:
                    header = path.read_bytes()[:24]
                    assert header[:8] == b"\x89PNG\r\n\x1a\n", f"{path.name} is a PNG"
                    actual = (
                        int.from_bytes(header[16:20], "big"),
                        int.from_bytes(header[20:24], "big"),
                    )
                    assert actual == expected_size, f"{path.name} is the SVG's size"

        _run(scenario)


class TestWaitWords:
    """What a wait is for shows in the prompt's ghost text, not as a line in the pane."""

    @pytest.mark.rule("wait-words-with-progress")
    def test_the_waits_words_are_the_prompts_ghost_text_not_a_pane_line(self, app_factory):
        """/port.connect DEMO_FAIL timeout=3s msg=Hold on: the prompt says Hold on while it waits, the pane never does."""

        async def scenario():
            from textual.widgets import Input

            app, _, _ = app_factory()
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                inp = app.query_one("#cmd", Input)
                resting = inp.placeholder

                # Act -- typed and entered, the path a person uses
                inp.value = "/port.connect DEMO_FAIL timeout=3s msg=Hold on"
                inp.focus()
                await pilot.pause()
                await pilot.press("enter")
                await until(pilot, lambda: "Hold on" in inp.placeholder, seconds=5)
                during = inp.placeholder
                await until(pilot, lambda: not app._busy, seconds=15)

                # Assert
                assert during == "Hold on  escape to cancel", during
                assert inp.placeholder == resting, "the prompt's own words come back"
                text = app._get_screen_text()
                own_lines = [line for line in text.splitlines() if line.strip() == "Hold on"]
                assert own_lines == [], f"the wait's words reached the pane as a line:\n{text}"
                assert "Cannot open DEMO_FAIL" in text, "the outcome is still reported"

        _run(scenario)


class TestTerminalTitle:
    """The TUI titles its terminal from the session, and /term.title overrides it."""

    @pytest.mark.rule("terminal-title-follows-the-session")
    def test_the_tui_titles_its_terminal(self, app_factory):
        """At start the title is the config's name; connected, the name with the port; /term.title bench replaces it for the session."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                fresh = app.terminal_title
                assert app._connect() is True, "DEMO port should connect"
                await pilot.pause()
                connected = app.terminal_title

                # Act
                result, _ = await dispatch_on_worker(pilot, app, "/term.title bench")
                await pilot.pause()

                # Assert
                assert fresh and connected == f"{fresh} DEMO 115200 8N1", (fresh, connected)
                assert result.value == "bench" and app.terminal_title == "bench"

        _run(scenario)


class TestPortBanners:
    """A quiet command's connection banner stays off the pane and in the session log."""

    @pytest.mark.rule("connect-switches-ports")
    @pytest.mark.sw_loopback
    def test_a_named_port_switches_in_the_tui(self, app_factory):
        """/port.connect loop:// beside an open DEMO closes DEMO, opens loop:// and shows both banners."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                assert app._connect() is True, "DEMO port should connect"
                await pilot.pause()

                # Act
                result, _ = await dispatch_on_worker(pilot, app, "/port.connect loop://")
                await until(pilot, lambda: app.engine.open_device == "loop://")

                # Assert
                assert result.success is True, result.error
                assert app.cfg["serial"]["port"] == "loop://", "the session cfg follows the switch"
                text = app._get_screen_text()
                assert "Disconnected: DEMO" in text and "Connected: loop://" in text, text

        _run(scenario)

    def test_a_quiet_disconnect_is_logged_not_shown(self, app_factory):
        """/port.disconnect --quiet puts no banner in the pane; the session log still records it."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                app._open_log()
                assert app._connect() is True, "DEMO port should connect"
                await pilot.pause()

                # Act
                result, _ = await dispatch_on_worker(pilot, app, "/port.disconnect --quiet")
                await pilot.pause()

                # Assert
                assert result.success is True, result.error
                text = app._get_screen_text()
                assert "Disconnected" not in text, f"the banner reached the pane:\n{text}"
                logged = Path(app.session_log_path()).read_text(encoding="utf-8")
                assert "# Disconnected: DEMO" in logged, "the log keeps what happened"

        _run(scenario)


class TestReceivedJson:
    """A device's JSON line is laid out on screen by json.* and stays as it arrived everywhere else."""

    LINE = '{"result":{"temp":21.4,"id":"E665"}}'

    def test_the_default_lays_the_line_out_and_the_log_keeps_it(self, app_factory):
        """By default (indent 2) the pane shows the JSON over several lines; the session log has the line as it arrived."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                app._open_log()

                # Act
                app._write_batch([self.LINE, "plain text"])
                await pilot.pause()

                # Assert
                text = app._get_screen_text()
                assert '    "temp": 21.4,' in text.splitlines(), f"laid out:\n{text}"
                assert "plain text" in text, "a line that is not JSON shows as it came"
                logged = Path(app.session_log_path()).read_text(encoding="utf-8")
                assert self.LINE in logged, "the log keeps the line as received"

        _run(scenario)

    def test_indent_zero_without_highlight_shows_the_line_as_it_arrived(self, app_factory):
        """With json_fmt.indent 0 and json_fmt.highlight off the JSON line shows on one line as received."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                app.repl.store_cfg("json_fmt.indent", 0)
                app.repl.store_cfg("json_fmt.highlight", False)

                # Act
                app._write_batch([self.LINE])
                await pilot.pause()

                # Assert
                text = app._get_screen_text()
                assert self.LINE in text.replace("\n", ""), f"one line, as received:\n{text}"

        _run(scenario)

    def test_line_numbers_count_received_lines(self, app_factory):
        """With line numbers on, a laid-out JSON line is one received line: the next line is numbered after it."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                app.repl.ctx.ns("flags")["line_no"] = True
                start = app._line_counter

                # Act
                app._write_batch([self.LINE, "after"])
                await pilot.pause()

                # Assert
                text = app._get_screen_text()
                assert f"{start + 1:>5} | {{" in text, "the JSON line keeps its number"
                assert f"{start + 2:>5} | after" in text, "the next line counts one more"

        _run(scenario)


class TestPickersNeedAConfig:
    """With no config loaded, run/ and proto/ resolve to the current
    directory, so the Run and Proto buttons (and bare ``/run`` / ``/proto``,
    which route through the same methods) must refuse rather than list
    whatever folder the shell is in."""

    def test_run_and_proto_buttons_refuse_without_a_config(self, app_factory):
        """With config_path empty, the Run and Proto buttons open no picker on the cwd."""

        async def scenario():
            from textual.screen import ModalScreen

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- the state after deleting the active config
                app.config_path = ""

                # Act
                app._btn_scripts()
                await pilot.pause()
                app._btn_proto()
                await pilot.pause()

                # Assert
                assert not isinstance(app.screen, ModalScreen), (
                    "no picker opens when there is no config to list for"
                )

        _run(scenario)


class TestPickerFolderLink:
    """The Run and Proto pickers' title-row link on an empty folder.

    Data folders are made on demand and pruned empty, so with no files the
    link shows a folder that may not exist; revealing it sent the file
    manager somewhere unrelated.  The link runs the folder's ``.explore``.
    """

    @pytest.mark.parametrize(
        ("button", "folder_attr", "ids"),
        [("_btn_scripts", "scripts_dir", "script"), ("_btn_proto", "proto_dir", "proto")],
    )
    def test_a_click_makes_the_folder_and_opens_it(self, app_factory, button, folder_attr, ids):
        """A click on an empty picker's link makes its folder and opens it in the file manager."""

        async def scenario():
            from dataclasses import replace

            app, _, _ = app_factory()
            async with app.run_test(size=(160, 40)) as pilot:
                await pilot.pause()
                # Arrange -- a desktop whose openers are lists, and no folder yet
                app.repl.ctx.capabilities = replace(app.repl.ctx.capabilities, gui_apps=True)
                opened: list[str] = []
                revealed: list[str] = []
                app.repl.ctx.fs._open_file_impl = lambda target: opened.append(str(target))
                app.repl.ctx.fs._reveal_file_impl = lambda target: revealed.append(str(target))
                folder = Path(getattr(app.repl, folder_attr))
                assert not folder.exists(), "precondition: the folder is not made yet"
                getattr(app, button)()
                await until(pilot, lambda: app.screen.query(f"#{ids}-path"))

                # Act
                await pilot.click(f"#{ids}-path")
                await until(pilot, lambda: opened)

                # Assert
                assert folder.is_dir(), "the folder was made"
                assert opened == [str(folder.resolve())], "and opened in the file manager"
                assert revealed == [], "nothing was revealed in its parent"

        _run(scenario)


class TestFailureReportedOnce:
    """failure-reported-once in the TUI, whose ``ctx.dispatch`` is ``_dispatch_single``.

    The TUI replaces the host's ``ctx.dispatch`` with its guarded
    ``_dispatch_single``.  When the capture began passing ``report=False``
    that override took no such argument, so every ``$(X) <- /cmd`` in the
    TUI failed with a TypeError (found by the stage A manual test,
    2026-10-16); the CLI-rig tests could not see it.
    """

    @pytest.mark.rule("failure-reported-once")
    def test_a_failed_capture_answers_with_the_inner_error_once(self, app_factory):
        """$(B) <- a refused command fails with the inner error, shown once on screen."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                assert app._connect() is True, "DEMO port should connect"

                # Act
                result, _ = await dispatch_on_worker(pilot, app, "$(B) <- /port.baud_rate fast")
                await pilot.pause()

                # Assert
                assert (result.success, result.error) == (False, "Invalid baud rate: fast"), (
                    "the inner failure is the capture's answer"
                )
                text = app._get_screen_text()
                assert text.count("Invalid baud rate: fast") == 1, (
                    f"shown once. Screen was: {text!r}"
                )
                app._disconnect()

        _run(scenario)


async def _await_until(condition, what: str) -> None:
    """Keep the event loop serving ``_on_main`` until ``condition()`` holds; fail after 5 s."""
    deadline = time.monotonic() + 5.0
    while not condition() and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    assert condition(), f"{what} within the deadline"


class TestLineNumbers:
    """``/term.line_no`` sets the one flag the pane renders from and ``/term.info`` reports.

    Until 2026-10-16 the setting lived in three places: the cfg key, an app
    attribute the TUI's own hook changed, and ``flags["line_no"]``, which
    ``/term.info`` read and nothing wrote, so it always said off (review
    2026-10-15, D4).
    """

    def test_on_numbers_the_pane_and_term_info_reports_it(self, app_factory):
        """/term.line_no on numbers the next received line, and /term.info's data says on."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                result, _ = await dispatch_on_worker(pilot, app, "/term.line_no on")
                info, _ = await dispatch_on_worker(pilot, app, "/term.info")
                app._write_batch(["numbered line"])
                await pilot.pause()

                # Assert
                assert result.value is True, result.error
                assert info.data["line_no"] is True, "/term.info reads the flag the setter wrote"
                assert "| numbered line" in app._get_screen_text(), "the pane numbers the line"

        _run(scenario)


class TestTrafficCounts:
    """``/term.traffic`` shows the engine's TX/RX counts in a bar of their own beside the status line."""

    def test_the_setting_reads_like_every_toggle(self, app_factory):
        """Bare queries, on/off set, toggle flips, and anything else is refused; /term.info follows the flag."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                bare = app.repl.dispatch("term.traffic")
                on = app.repl.dispatch("term.traffic on")
                info = app.repl.dispatch("term.info")
                flipped = app.repl.dispatch("term.traffic toggle")
                flipped_back = app.repl.dispatch("term.traffic toggle")
                refused = app.repl.dispatch("term.traffic 2")

                # Assert
                assert bare.value is False, "a load starts with the counts hidden"
                assert on.value is True, on.error
                assert info.data["traffic"] is True, "/term.info reads the flag the setter wrote"
                assert (flipped.value, flipped_back.value) == (False, True), (
                    "toggle flips each time"
                )
                assert refused.success is False, "an unknown token never flips the setting"
                assert refused.error.startswith("Invalid value: 2"), refused.error

        _run(scenario)

    def test_on_shows_the_counts_and_off_hides_them(self, app_factory):
        """With /term.traffic on, a DEMO exchange shows the engine's counts in #traffic-bar; off hides the bar."""

        async def scenario():
            from termapy.scripting import format_size
            from termapy.widgets import StatusBar

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                assert app._connect("DEMO") is True, "the DEMO port opens"
                bar = app.query_one("#traffic-bar", StatusBar)

                def engine_text() -> str:
                    tx, rx = app._engine.byte_counts()
                    return f"TX {format_size(tx)}  RX {format_size(rx)}"

                # Act
                on, _ = await dispatch_on_worker(pilot, app, "/term.traffic on")
                await dispatch_on_worker(pilot, app, "AT")
                await _await_until(
                    lambda: (
                        app._engine.byte_counts()[1] > 0
                        and str(bar.render()).strip() == engine_text()
                    ),
                    "the bar shows the engine's counts after the reply",
                )
                tx, rx = app._engine.byte_counts()
                off, _ = await dispatch_on_worker(pilot, app, "/term.traffic off")
                await _await_until(lambda: not bar.has_class("visible"), "the bar hid")
                app._disconnect()

                # Assert
                assert on.value is True, on.error
                assert tx > 0 and rx > 0, "the command went out and the reply came back"
                assert off.value is False, off.error

        _run(scenario)

    @pytest.mark.rule("config-load-deterministic")
    def test_a_config_load_hides_the_counts(self, app_factory, tmp_path):
        """/cfg.load turns /term.traffic off, and the bar hides with no hook."""

        async def scenario():
            from termapy.widgets import StatusBar

            app, _, _ = app_factory()
            _, second_path = _write_cfg(tmp_path, name="second")
            async with app.run_test() as pilot:
                await pilot.pause()
                bar = app.query_one("#traffic-bar", StatusBar)
                # Arrange
                app.repl.dispatch("term.traffic on")
                await _await_until(lambda: bar.has_class("visible"), "the bar showed")

                # Act
                loaded = app.repl.dispatch(f"cfg.load {second_path}")
                await _await_until(
                    lambda: not bar.has_class("visible"), "the bar hid after the load"
                )
                state = app.repl.dispatch("term.traffic")

                # Assert
                assert loaded.success, loaded.error
                assert state.value is False, (
                    "the load started the new config with the counts hidden"
                )

        _run(scenario)


class TestDemoCommand:
    """``/demo`` is one builtin: it returns after the TUI has switched, not before.

    Until 2026-10-16 the TUI's own ``/demo`` started a worker and answered
    at once, so a script line after it ran against the old config (review
    2026-10-15, D6).
    """

    def test_demo_returns_after_the_switch(self, app_factory, tmp_path, monkeypatch):
        """The command's value is the demo config, and the app is already on it when the command returns."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- the demo is written under a config root of our own
                cfg_root = tmp_path / "cfg_root"
                cfg_root.mkdir()
                monkeypatch.setenv("TERMAPY_CFG_DIR", str(cfg_root))

                # Act
                result, _ = await dispatch_on_worker(pilot, app, "/demo")
                switched_to = app.config_path
                app._disconnect()

                # Assert
                assert result.success, result.error
                assert Path(switched_to).name == "demo.cfg", (
                    "the app is on the demo when /demo returns"
                )
                assert result.value == switched_to, "the value is the config switched to"

        _run(scenario)

    def test_an_argument_is_refused_not_ignored(self, app_factory):
        """/demo --force fails pointing at /demo.force instead of switching without the reset it used to mean."""

        async def scenario():
            app, _, path = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                result, _ = await dispatch_on_worker(pilot, app, "/demo --force")

                # Assert
                assert result.error == "Unknown flag: --force -- did you mean /demo.force?"
                assert app.config_path == path, "no switch happened"

        _run(scenario)


class TestCfgAppliesAtOnce:
    """``/cfg <key> <value>`` in the TUI applies for the session at once, as in every frontend: no dialog."""

    @pytest.mark.rule("leave-asks-unsaved")
    def test_cfg_applies_with_no_dialog_and_counts_as_unsaved(self, app_factory):
        """The value is the answer and the setting is a session change, which the leave question guards."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                result, _ = await dispatch_on_worker(pilot, app, "/cfg eol_rx lf")

                # Assert
                assert (result.success, result.value) == (True, "lf"), result.error
                assert app.cfg["eol_rx"] == "lf", "applied when the command returned"
                assert "eol_rx" in {change.path for change in app.session_changes()}, (
                    "a session change: the * and the leave question see it"
                )

        _run(scenario)


class TestNoOpSaysSo:
    """A TUI command with nothing to do says so and still succeeds (registry noop-says-so)."""

    @pytest.mark.rule("noop-says-so")
    def test_app_tui_in_the_tui_says_it_is_already_there(self, app_factory):
        """/app.tui answers with the mode and a line saying so, rather than a blank success."""

        async def scenario():
            from textual.widgets import RichLog

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                result, _ = await dispatch_on_worker(pilot, app, "/app.tui")
                await pilot.pause()

                # Assert
                assert (result.success, result.value) == (True, "tui"), result.error
                shown = [strip.text.rstrip() for strip in app.query_one("#output", RichLog).lines]
                assert any("Already in the TUI." in line for line in shown), shown

        _run(scenario)

    @pytest.mark.rule("noop-says-so")
    def test_cap_stop_answers_with_what_the_capture_wrote(self, app_factory, tmp_path):
        """/cap.stop on a worker gets back the capture the main thread stopped; stopped again, it finds none."""

        async def scenario():
            from textual.widgets import RichLog

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                cap_path = tmp_path / "cap.txt"
                started = app._cap_start(path=cap_path, file_mode="w", mode="text", duration=30.0)
                assert started, "a text capture started"
                app._capture.feed_text(["one", "two"])

                # Act
                first, _ = await dispatch_on_worker(pilot, app, "/cap.stop")
                second, _ = await dispatch_on_worker(pilot, app, "/cap.stop")

                # Assert
                assert first.value == cap_path.stat().st_size, "the value is the bytes on disk"
                assert first.data["lines"] == 2, "the two lines written"
                shown = [strip.text for strip in app.query_one("#output", RichLog).lines]
                actual = sum("Capture complete" in line for line in shown)
                assert actual == 1, f"the answer once, no status line beside it: {shown}"
                assert (second.success, second.value) == (True, 0), (
                    "a second stop finds none running"
                )

        _run(scenario)


class TestDelayHook:
    """``/delay`` in the TUI is the builtin, drawn on the bottom bar.

    Until 2026-10-16 the TUI registered its own ``/delay`` and
    ``/delay.silent`` hooks.  The progress path once crashed on every
    ``/delay 1s`` with nothing driving it, and ``/delay.silent`` scheduled a
    no-op timer and returned at once, so a script line after it did not
    wait (review 2026-10-15, D2).  Both now run the one builtin.
    """

    @pytest.mark.slow  # real 1 s wait: the progress path is the point
    def test_one_second_delay_runs_the_progress_bar_to_done(self, app_factory):
        """A typed /delay 1s draws its bar, finishes, says so, and reports 1.0 as its value."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                result, _ = await dispatch_on_worker(pilot, app, "/delay 1s")
                await pilot.pause()

                # Assert
                assert result.success, result.error
                assert result.value == 1.0, "value is the seconds waited, a number"
                assert "Delay 1s done." in app._get_screen_text()

        _run(scenario)

    @pytest.mark.timing
    def test_silent_delay_waits(self, app_factory):
        """/delay.silent waits its full duration in the TUI and prints nothing."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                result, seconds = await dispatch_on_worker(pilot, app, "/delay.silent 300ms")
                await pilot.pause()

                # Assert
                assert result.success, result.error
                assert seconds >= 0.3, f"the silent delay must wait; it took {seconds:.3f}s"
                assert "Delay" not in app._get_screen_text(), "silent prints nothing"

        _run(scenario)


class TestEditHooks:
    """The TUI's ``/edit`` family opens Textual editors through ``app_hooks``.

    ``18fac03`` moved ``_hook_edit_folder`` into ``app_hooks`` but left the
    registration calling it as an app method, so every TUI ``/edit.run
    <name>`` raised AttributeError -- the ``TestDelayHook`` defect again.
    """

    @pytest.mark.rule("file-name-default-ext")
    def test_edit_run_opens_the_script_editor_from_a_stem(self, app_factory):
        """/edit.run foo opens run/foo.run in the script editor."""

        async def scenario():
            from termapy.dialogs import ScriptEditor

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                app.repl.scripts_dir.mkdir(parents=True, exist_ok=True)
                (app.repl.scripts_dir / "foo.run").write_text("/print hi\n")

                # Act
                result = app.repl.dispatch("edit.run foo")
                await pilot.pause()

                # Assert
                assert result.success, result.error
                assert Path(str(result.value)).name == "foo.run", "the stem named run/foo.run"
                assert isinstance(app.screen, ScriptEditor), "the script editor is open"

        _run(scenario)

    def test_the_textual_editors_need_no_desktop(self, app_factory):
        """With no desktop, as over SSH, /edit.run still opens termapy's own editor: it needs the TUI, not GUI apps."""

        async def scenario():
            from dataclasses import replace

            from termapy.dialogs import ScriptEditor

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- a session with no desktop to hand a file to
                app.repl.ctx.capabilities = replace(app.repl.ctx.capabilities, gui_apps=False)
                app.repl.scripts_dir.mkdir(parents=True, exist_ok=True)
                (app.repl.scripts_dir / "foo.run").write_text("/print hi\n")

                # Act
                result = app.repl.dispatch("edit.run foo")
                await pilot.pause()

                # Assert
                assert result.success, result.error
                assert isinstance(app.screen, ScriptEditor), (
                    "termapy's editor opened without a desktop"
                )

        _run(scenario)

    @pytest.mark.rule("bare-declared")
    def test_bare_picker_commands_open_their_picker(self, app_factory):
        """Every picker= command opens its button's picker when bare, and the TUI opens every PICKERS name."""

        async def scenario():
            from termapy.dialogs import ConfigPicker, ProtoPicker, QuickSetup, ScriptPicker
            from termapy.plugins.command import PICKERS

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- /proto.run and /proto.debug are gated on a port.
                # The port picker skips its dialog when exactly one port
                # exists, so /port is checked by the picker it asked for.
                assert app._connect() is True, "DEMO port should connect"
                expected = {
                    "run": ScriptPicker,
                    "proto": ProtoPicker,
                    "cfg": ConfigPicker,
                    "cfg.load": ConfigPicker,
                    "port": None,
                    "run.edit": ScriptPicker,
                    "edit.run": ScriptPicker,
                    "proto.edit": ProtoPicker,
                    "edit.proto": ProtoPicker,
                    "proto.run": ProtoPicker,
                    "proto.debug": ProtoPicker,
                    "cfg.new": QuickSetup,
                }
                declared = {name for name, plugin in app.repl.commands.items() if plugin.picker}
                assert declared == expected.keys(), "every picker= command is checked here"
                asked: set[str] = set()
                for command, picker in expected.items():
                    # Act
                    result = app.repl.dispatch(command)
                    await pilot.pause()

                    # Assert
                    assert result.success, f"/{command}: {result.error}"
                    asked.add(str(result.value))
                    if picker is not None:
                        assert isinstance(app.screen, picker), (
                            f"bare /{command} opens {picker.__name__}"
                        )
                    while len(app.screen_stack) > 1:
                        app.pop_screen()
                    await pilot.pause()
                assert asked == set(PICKERS), "the TUI opens every picker a command may declare"

        _run(scenario)

    def test_noun_first_twins_open_the_textual_editors(self, app_factory):
        """/proto.edit <name> and /cfg.edit reach the same Textual editors as /edit.proto and /edit.cfg."""

        async def scenario():
            from termapy.dialogs import ConfigEditor, ProtoEditor

            app, _, _ = app_factory()
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                # Arrange
                app.repl.proto_dir.mkdir(parents=True, exist_ok=True)
                (app.repl.proto_dir / "probe.pro").write_text("send: 01\n")

                # Act / Assert
                result = app.repl.dispatch("proto.edit probe")
                await pilot.pause()
                assert result.success, result.error
                assert isinstance(app.screen, ProtoEditor), "/proto.edit opens the proto editor"
                app.pop_screen()
                await pilot.pause()

                for command in ("cfg.edit", "edit.cfg"):
                    result = app.repl.dispatch(command)
                    await pilot.pause()
                    assert result.success, result.error
                    assert isinstance(app.screen, ConfigEditor), (
                        f"/{command} opens the config editor"
                    )
                    app.pop_screen()
                    await pilot.pause()

        _run(scenario)

    def test_edit_info_without_a_report_fails_once(self, app_factory):
        """/edit.info reaches its hook (it raised AttributeError) and reports a missing report once."""

        async def scenario():
            from dataclasses import replace

            app, _, _ = app_factory()
            async with app.run_test(size=(120, 30)) as pilot:
                await pilot.pause()
                # Arrange -- /edit.info hands the report to the system viewer,
                # so it needs a desktop; declare one rather than depend on the
                # host (a headless CI runner has none).
                app.repl.ctx.capabilities = replace(app.repl.ctx.capabilities, gui_apps=True)

                # Act
                result = app.repl.dispatch("edit.info")
                await pilot.pause()

                # Assert
                expected = "No info report yet. Run /cfg.info first."
                assert result.error == expected, "the hook ran and found no report"
                actual = app._get_screen_text().count("No info report yet")
                assert actual == 1, "the failure is reported once, by the dispatcher"

        _run(scenario)

    def test_edit_without_the_extension_bails_once(self, app_factory):
        """/edit welcome fails with one "File not found" line; the hook and the dispatcher both printed it."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test(size=(120, 30)) as pilot:
                await pilot.pause()
                # Arrange -- the file exists, but /edit cannot know its folder
                app.repl.scripts_dir.mkdir(parents=True, exist_ok=True)
                (app.repl.scripts_dir / "welcome.run").write_text("/print hi\n")

                # Act
                result = app.repl.dispatch("edit welcome")
                await pilot.pause()

                # Assert
                assert result.error == "File not found: welcome"
                actual = app._get_screen_text().count("File not found: welcome")
                assert actual == 1, "the failure is reported once, by the dispatcher"

        _run(scenario)

    def test_cfg_load_resolves_a_config_folder(self, app_factory, tmp_path):
        """The TUI /cfg.load uses resolve_config: a config's folder loads <dir>/<dir>.cfg, as in the CLI and MCP."""

        async def scenario():
            app, _, _ = app_factory()
            _, second_path = _write_cfg(tmp_path, name="second")
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act -- the folder, not the .cfg inside it
                result = app.repl.dispatch(f"cfg.load {Path(second_path).parent}")
                await pilot.pause()

                # Assert
                assert result.success, result.error
                assert app.config_path == second_path, (
                    "the TUI's own chain read the folder as the cfg file and failed"
                )

        _run(scenario)

    @pytest.mark.parametrize(
        ("command", "screen_name"),
        [("/edit.run probe", "ScriptEditor"), ("/cfg.edit", "ConfigEditor")],
    )
    def test_a_typed_edit_opens_its_editor(self, app_factory, command, screen_name):
        """A typed /edit command, run on its dispatch worker, opens termapy's editor.

        Every typed /edit failed with "call_from_thread() got multiple
        values for argument 'callback'": push_screen's callback= was passed
        through _on_main.  The tests dispatched on main, where _on_main calls
        straight through, so none of them saw it (found by the B3 manual
        test, 2026-10-16).
        """

        async def scenario():
            from termapy import dialogs

            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                app.repl.scripts_dir.mkdir(parents=True, exist_ok=True)
                (app.repl.scripts_dir / "probe.run").write_text("/print hi\n")
                results: list = []

                # Act -- on a worker, as typed input runs
                worker = threading.Thread(
                    target=lambda: results.append(app._dispatch_single(command)),
                    daemon=True,
                )
                worker.start()
                deadline = asyncio.get_running_loop().time() + 5.0
                while worker.is_alive() and asyncio.get_running_loop().time() < deadline:
                    await asyncio.sleep(0.02)
                await pilot.pause()

                # Assert
                assert results and results[0].success, results[0].error if results else "no result"
                assert isinstance(app.screen, getattr(dialogs, screen_name)), (
                    f"{screen_name} opened"
                )

        _run(scenario)

    @pytest.mark.rule("one-handler-per-command")
    def test_cfg_load_switches_before_it_returns(self, app_factory, tmp_path):
        """/cfg.load from a worker returns after the TUI's switch, not before it.

        The TUI's own /cfg.load scheduled the switch on main and returned at
        once, so a script line after it ran against the old config.
        """

        async def scenario():
            app, _, _ = app_factory()
            _, second_path = _write_cfg(tmp_path, name="second")
            async with app.run_test() as pilot:
                await pilot.pause()
                seen: dict = {}

                def run() -> None:
                    seen["result"] = app._dispatch_single(f"/cfg.load {second_path}")
                    seen["config_path"] = app.config_path  # read the moment it returns

                # Act -- on a worker, as a typed command or a script line runs
                worker = threading.Thread(target=run, daemon=True)
                worker.start()
                deadline = asyncio.get_running_loop().time() + 5.0
                while worker.is_alive() and asyncio.get_running_loop().time() < deadline:
                    await asyncio.sleep(0.02)

                # Assert
                assert seen["result"].success, seen["result"].error
                assert seen["config_path"] == second_path, (
                    "the switch was done when the command returned"
                )

        _run(scenario)

    def test_cfg_load_of_an_unknown_name_answers_like_every_frontend(self, app_factory):
        """An unknown name gets the shared message (TerminalHost._load_config), the CLI's and MCP's too."""

        async def scenario():
            app, _, _ = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()

                # Act
                result = app.repl.dispatch("cfg.load no_such_config")

                # Assert
                assert result.success is False
                assert result.error.startswith("No config matching 'no_such_config'."), result.error

        _run(scenario)

    def test_edit_opens_a_plugin_file_in_the_system_editor(self, app_factory):
        """/edit foo.py finds plugin/foo.py in the TUI and hands it to the system editor, as in the CLI.

        The TUI's own /edit resolver knew only .run and .pro, so this
        failed in the TUI while it worked in the CLI (review 2026-10-15, D5).
        """

        async def scenario():
            from dataclasses import replace

            app, _, path = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- a desktop whose opener is a list, and a plugin file
                caps = replace(app.repl.ctx.capabilities, gui_apps=True)
                app.repl.ctx.capabilities = caps
                opened: list[str] = []
                app.repl.ctx.fs._open_file_impl = lambda target: opened.append(str(target))
                plugin = Path(path).parent / "plugin" / "probe.py"
                plugin.parent.mkdir(exist_ok=True)
                plugin.write_text("# probe\n", encoding="utf-8")

                # Act
                result = app.repl.dispatch("edit probe.py")
                await pilot.pause()

                # Assert
                assert result.success, result.error
                assert opened == [str(plugin)], "the system editor got the plugin file"

        _run(scenario)

    @pytest.mark.rule("gated-call-declares-need")
    def test_edit_refuses_a_plugin_file_without_a_desktop(self, app_factory):
        """Without gui_apps (a browser tab, SSH with no display) /edit foo.py is refused naming the capability; a .run still opens in the TUI's own editor."""

        async def scenario():
            from dataclasses import replace

            app, _, path = app_factory()
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange -- no desktop the user sees, and an opener that records
                app.repl.ctx.capabilities = replace(app.repl.ctx.capabilities, gui_apps=False)
                opened: list[str] = []
                app.repl.ctx.fs._open_file_impl = lambda target: opened.append(str(target))
                plugin = Path(path).parent / "plugin" / "probe.py"
                plugin.parent.mkdir(exist_ok=True)
                plugin.write_text("# probe\n", encoding="utf-8")
                script = Path(path).parent / "run" / "probe.run"
                script.parent.mkdir(exist_ok=True)
                script.write_text("/print hi\n", encoding="utf-8")

                # Act
                refused = app.repl.dispatch("edit probe.py")
                allowed = app.repl.dispatch("edit probe.run")
                await pilot.pause()

                # Assert
                assert refused.success is False, "the system editor needs a desktop"
                assert "requires the gui_apps capability" in refused.error, refused.error
                assert opened == [], "nothing was launched on the serving machine"
                assert allowed.success, allowed.error
                assert app.screen.__class__.__name__ == "ScriptEditor", "the TUI's own editor"

        _run(scenario)


class TestSymbolsAutoload:
    """The symbol sidecar loads on mount, before the startup auto-connect.

    test_sym_commands.py proves the engine's auto-load; the CLI gold proves
    the CLI reaches it.  This is the TUI's wiring: ``on_mount`` fires
    ``on_app_start`` BEFORE ``_run_startup``, so an ``auto_connect`` config's
    ``on_connect`` hooks already see ``ctx.ns("symbols")``.
    """

    def test_sidecar_loads_on_mount_and_sym_resolves(self, app_factory):
        """A sym/ sidecar is fully installed by mount, and a typed /sym main renders its address."""

        async def scenario():
            from textual.widgets import Input, RichLog

            from termapy.symbols import get_table

            # Arrange -- the demo table in sym/, as /sym.import writes it
            app, _, path = app_factory()
            (Path(path).parent / "sym").mkdir(exist_ok=True)
            shutil.copyfile(DEMO_SYMBOLS, Path(path).parent / "sym" / f"proj{SYMBOLS_SUFFIX}")
            async with app.run_test() as pilot:
                await pilot.pause()

                # Assert -- mounted == loaded
                table = get_table(app.repl.ctx)
                assert table is not None, "the sidecar auto-loads on mount"
                assert len(table) == DEMO_COUNT, "the whole demo table is installed"

                # Act -- the user's path: type /sym and press enter
                cmd_input = app.query_one("#cmd", Input)
                cmd_input.value = "/sym main"
                cmd_input.focus()
                await pilot.pause()
                await pilot.press("enter")
                await app.workers.wait_for_complete()  # the dispatch worker
                await pilot.pause()  # the marshalled write onto the RichLog

                # Assert -- the lookup rendered in the output pane
                lines = [strip.text for strip in app.query_one("#output", RichLog).lines]
                assert any("0x00002000  main" in line for line in lines), (
                    f"/sym main renders the address in the TUI, got {lines[-5:]}"
                )

        _run(scenario)

    def test_on_connect_hook_sees_the_table_under_auto_connect(self, app_factory):
        """With auto_connect on, an on_connect hook already sees every demo symbol loaded."""

        async def scenario():
            from termapy.symbols import get_table

            # Arrange -- auto_connect on the DEMO port connects synchronously
            # inside _run_startup, so the hook fires during on_mount
            app, _, path = app_factory(auto_connect=True)
            (Path(path).parent / "sym").mkdir(exist_ok=True)
            shutil.copyfile(DEMO_SYMBOLS, Path(path).parent / "sym" / f"proj{SYMBOLS_SUFFIX}")
            seen: list[int] = []

            def hook(ctx):
                table = get_table(ctx)
                seen.append(len(table) if table is not None else -1)

            # source="app": a hook the host registers itself.  on_app_start
            # drops every folder-sourced hook before it fires, so a made-up
            # label would be swept away with them.
            app.repl.register_lifecycle_hook(
                LifecycleHook(name="on_connect", handler=hook, source="app", plugin="probe"),
            )

            # Act
            async with app.run_test() as pilot:
                await pilot.pause()

                # Assert
                assert app.is_connected is True, "auto_connect opened the DEMO port"
                assert seen == [DEMO_COUNT], (
                    "on_app_start (symbol load) precedes the startup auto-connect, "
                    "so on_connect already sees the table"
                )

        _run(scenario)


class TestHistoryFileSync:
    """The history file is shared state: external appends and other sessions.

    The reason this is Pilot-tested rather than unit-tested: the value is
    "press Up and see the line", which needs the real key handler, the real
    navigator and the real input widget together.
    """

    def test_a_line_appended_after_startup_is_recallable(self, app_factory, tmp_path):
        """The workflow this exists for: drop commands in, arrow to them."""

        async def scenario():
            from textual.widgets import Input

            # Seeded BEFORE the app: SerialTerminal.__init__ loads the file.
            history = tmp_path / "proj" / "proj.history"
            history.parent.mkdir(parents=True, exist_ok=True)
            history.write_text("/old\n", encoding="utf-8")
            app, _, _ = app_factory()

            async with app.run_test() as pilot:
                await pilot.pause()
                assert app.history == ["/old"], "started with what the file held"

                # Arrange: something appends while the app runs
                history.write_text("/old\n/appended\n", encoding="utf-8")

                # Act
                app.query_one("#cmd", Input).focus()
                await pilot.pause()
                await pilot.press("up")
                await pilot.pause()

                # Assert
                assert app.query_one("#cmd", Input).value == "/appended", (
                    "the first Up shows the line added after startup"
                )

        _run(scenario)

    def test_unchanged_file_recalls_what_it_held(self, app_factory, tmp_path):
        """Up reads the file again; an untouched one gives the same list, newest first."""

        async def scenario():
            from textual.widgets import Input

            # Seeded BEFORE the app: SerialTerminal.__init__ loads the
            # file, so a later write would test the sync path instead.
            history = tmp_path / "proj" / "proj.history"
            history.parent.mkdir(parents=True, exist_ok=True)
            history.write_text("/one\n/two\n", encoding="utf-8")
            app, _, _ = app_factory()

            async with app.run_test() as pilot:
                await pilot.pause()
                before = list(app.history)
                assert before == ["/one", "/two"], "loaded at startup"

                # Act
                app.query_one("#cmd", Input).focus()
                await pilot.pause()
                await pilot.press("up")
                await pilot.pause()

                # Assert
                assert app.history == before, "no change on disk, no change in memory"
                assert app.query_one("#cmd", Input).value == "/two", "newest first"

        _run(scenario)

    def test_a_typed_command_and_an_append_are_both_reachable(self, app_factory, tmp_path):
        """An append lands newest; the typed command, already in the file, is one Up further."""

        async def scenario():
            from textual.widgets import Input

            history = tmp_path / "proj" / "proj.history"
            history.parent.mkdir(parents=True, exist_ok=True)
            history.write_text("/old\n", encoding="utf-8")
            app, _, _ = app_factory()

            async with app.run_test() as pilot:
                await pilot.pause()
                cmd_input = app.query_one("#cmd", Input)
                cmd_input.focus()
                cmd_input.value = "/print typed"
                await pilot.press("enter")
                await pilot.pause()

                with history.open("a", encoding="utf-8") as appended:
                    appended.write("/appended\n")

                # Act
                await pilot.press("up")
                await pilot.pause()
                first = app.query_one("#cmd", Input).value
                await pilot.press("up")
                await pilot.pause()
                second = app.query_one("#cmd", Input).value

                # Assert
                assert first == "/appended", "the newly appended line is the first Up"
                assert second == "/print typed", "the typed command is one Up further"

        _run(scenario)

    @pytest.mark.rule("history-one-mechanism")
    def test_a_typed_line_joins_the_file_at_once(self, app_factory):
        """Enter writes the line then, not at exit, beside what another session wrote."""

        async def scenario():
            from textual.widgets import Input

            app, _, path = app_factory()
            history = Path(path).parent / "proj.history"

            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange: another session entered a line while this one runs
                history.write_text("/theirs\n", encoding="utf-8")
                cmd_input = app.query_one("#cmd", Input)
                cmd_input.focus()
                cmd_input.value = "/print mine"

                # Act
                await pilot.press("enter")
                await pilot.pause()

                # Assert -- read while the app still runs
                lines = history.read_text(encoding="utf-8").splitlines()
                assert lines == ["/theirs", "/print mine"], (
                    "the typed line is on disk at once, the other session's kept"
                )

        _run(scenario)

    @pytest.mark.rule("history-one-mechanism")
    def test_a_paste_is_recorded_and_the_on_connect_command_is_not(self, app_factory):
        """What the person enters goes in, typed or pasted; what termapy runs for them stays out."""

        async def scenario():
            # Arrange
            app, _, path = app_factory(tui_on_connect_cmd="/print hook")
            history = Path(path).parent / "proj.history"
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()

                # Act -- the pasted connect runs the on-connect command
                _paste(app, "/port.connect\n/print after\n")
                await until(pilot, lambda: "after" in app._get_screen_text(), seconds=10.0)
                await until(pilot, lambda: not app._busy)
                app._disconnect()

                # Assert
                assert app.history[-2:] == ["/port.connect", "/print after"], (
                    "every pasted line, newest last"
                )
                assert "/print hook" not in app.history, "the on-connect command ran unasked"
                lines = history.read_text(encoding="utf-8").splitlines()
                assert lines == app.history, "the file and the list are one history"

        _run(scenario)


def _showing(app, screen_type: type, selector: str) -> bool:
    """True once ``screen_type`` is on top with ``selector`` laid out: pushed is not yet clickable.

    A click on a widget composed but not yet given a region misses it.
    """
    if not isinstance(app.screen, screen_type):
        return False
    widgets = app.screen.query(selector)
    return bool(widgets) and widgets.first().region.width > 0


@pytest.mark.rule("authored-writes-need-edit-files")
class TestEditingWithheld:
    """Without edit_files the TUI opens no editor, whatever asks, and says why."""

    def test_the_config_editor_stays_shut_and_says_why(self, app_factory):
        """The config editor's one opener refuses: no editor, and the screen names edit_files."""
        app, _, _ = app_factory()

        async def scenario():
            from termapy.dialogs import ConfigEditor
            from termapy.plugins.capabilities import withhold

            async with app.run_test(size=(120, 40)) as pilot:
                # Arrange -- the row TERMAPY_WITHHOLD=edit_files makes
                await pilot.pause()
                app.repl.ctx.capabilities = withhold(app.repl.ctx.capabilities, ["edit_files"])

                # Act
                app._palette_edit_config()
                said = await until(pilot, lambda: "edit_files" in app._get_screen_text())

                # Assert
                assert said, "the status line says what editing needs"
                assert not isinstance(app.screen, ConfigEditor), "no editor opened"

        _run(scenario)


class TestUnsavedSettings:
    """A setting the session changed is marked on its button and asked about before the config editor opens."""

    @pytest.mark.rule("session-changes-one-diff")
    def test_the_mark_goes_when_the_settings_are_saved(self, app_factory):
        """Timestamps on* loses its * once saved, and the file holds the session's value."""
        app, _, path = app_factory(custom_buttons=[_TIMESTAMPS_BUTTON])

        async def scenario():
            async with app.run_test(size=(120, 40)) as pilot:
                # Arrange
                button = app.query_one(".custom-btn", Button)
                await until(pilot, lambda: str(button.label) == "Timestamps off")
                await _press(app, pilot, button)
                assert str(button.label) == "Timestamps on*", "the file says off"

                # Act
                saved = app._save_session_settings()
                await until(pilot, lambda: str(button.label) == "Timestamps on")

                # Assert
                assert saved is True, "the save went through"
                assert str(button.label) == "Timestamps on", "the file now agrees"
                on_disk = json.loads(Path(path).read_text(encoding="utf-8"))
                assert on_disk["timestamps"] is True, "the session's value is in the file"

        _run(scenario)

    @pytest.mark.rule("session-changes-one-diff")
    def test_with_nothing_changed_the_editor_opens_at_once(self, app_factory):
        """No unsaved settings, no question: the config editor opens."""
        app, _, _ = app_factory()

        async def scenario():
            from termapy.dialogs import ConfigEditor

            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                app._palette_edit_config()
                await until(pilot, lambda: _showing(app, ConfigEditor, "#config-editor"))
                assert isinstance(app.screen, ConfigEditor), "straight to the editor"

        _run(scenario)

    @pytest.mark.rule("session-changes-one-diff")
    @pytest.mark.parametrize(
        ("button", "editor", "file_value", "still_changed"),
        [
            ("#changes-save", True, True, False),
            ("#changes-proceed", True, False, True),
            ("#changes-cancel", False, False, True),
        ],
        ids=["save", "edit", "cancel"],
    )
    def test_the_editor_asks_about_unsaved_settings(
        self, app_factory, button, editor, file_value, still_changed
    ):
        """Save and Edit writes them and opens the editor; Edit Without Saving opens it as the file is; Cancel does neither."""
        app, _, path = app_factory()

        async def scenario():
            from termapy.dialogs import ConfigEditor, SessionChanges

            async with app.run_test(size=(120, 40)) as pilot:
                # Arrange
                await pilot.pause()
                app._dispatch_on_thread_interactive(app._repl_line("term.timestamps on"))
                await app.workers.wait_for_complete()
                app._palette_edit_config()
                await until(pilot, lambda: _showing(app, SessionChanges, button))
                assert isinstance(app.screen, SessionChanges), "an unsaved setting is asked about"

                # Act
                await pilot.click(button)
                await until(
                    pilot,
                    lambda: (
                        _showing(app, ConfigEditor, "#config-editor")
                        if editor
                        else not isinstance(app.screen, SessionChanges)
                    ),
                )

                # Assert
                on_disk = json.loads(Path(path).read_text(encoding="utf-8"))
                actual = (
                    isinstance(app.screen, ConfigEditor),
                    on_disk["timestamps"],
                    bool(app.session_changes()),
                )
                assert actual == (editor, file_value, still_changed), (
                    "(editor open, file's timestamps, session still differs)"
                )

        _run(scenario)

    @staticmethod
    async def _change_a_setting(app, pilot) -> None:
        """Turn timestamps on, as a typed command does, so the session differs from the file."""
        await pilot.pause()
        app._dispatch_on_thread_interactive(app._repl_line("term.timestamps on"))
        await app.workers.wait_for_complete()

    @pytest.mark.rule("session-changes-one-diff")
    @pytest.mark.parametrize(
        ("button", "leaving"), [("#changes-cancel", False), ("#changes-proceed", True)]
    )
    def test_exit_asks_about_unsaved_settings(self, app_factory, button, leaving):
        """The Exit button asks first: Cancel stays, Exit Without Saving leaves and the file keeps its value."""
        app, _, path = app_factory()

        async def scenario():
            from termapy.dialogs import SessionChanges

            async with app.run_test(size=(120, 40)) as pilot:
                # Arrange
                await self._change_a_setting(app, pilot)

                # Act
                app._btn_exit()
                await until(pilot, lambda: _showing(app, SessionChanges, button))
                asked = isinstance(app.screen, SessionChanges)
                await pilot.click(button)
                await pilot.pause()

                # Assert
                on_disk = json.loads(Path(path).read_text(encoding="utf-8"))
                actual = (asked, app._shutting_down, on_disk["timestamps"])
                assert actual == (True, leaving, False), "(asked, leaving, file's timestamps)"

        _run(scenario)

    @pytest.mark.rule("leave-asks-unsaved")
    def test_a_mode_switch_asks_and_cancel_stays(self, app_factory):
        """/app.cli with a setting unsaved asks first; Cancel fails the switch and the TUI stays."""
        app, _, _ = app_factory()

        async def scenario():
            from termapy.dialogs import SessionChanges

            async with app.run_test(size=(120, 40)) as pilot:
                # Arrange
                await self._change_a_setting(app, pilot)
                results: list[CmdResult] = []
                app.repl.add_post_dispatch_observer(lambda _text, result: results.append(result))

                # Act
                app._dispatch_on_thread_interactive(app._repl_line("app.cli"))
                await until(pilot, lambda: _showing(app, SessionChanges, "#changes-cancel"))
                await pilot.click("#changes-cancel")
                await app.workers.wait_for_complete()

                # Assert
                actual = ([(result.success, result.error) for result in results], app.switch_to)
                assert actual == ([(False, "Canceled.")], None), "refused, and no next mode"

        _run(scenario)

    @pytest.mark.rule("cfg-save-one-way")
    def test_a_scratch_sessions_exit_names_the_config_as_it_saves(self, app_factory, tmp_path):
        """In scratch-DEMO the question offers its name; Save under bench saves, renames, then leaves."""
        app, _, path = app_factory(name="scratch-DEMO")

        async def scenario():
            from textual.widgets import Input

            from termapy.dialogs import SessionChanges

            async with app.run_test(size=(120, 40)) as pilot:
                # Arrange
                await self._change_a_setting(app, pilot)
                app._btn_exit()
                await until(pilot, lambda: _showing(app, SessionChanges, "#changes-name"))
                field = app.screen.query_one("#changes-name", Input)
                offered = field.value

                # Act
                field.value = "bench"
                await pilot.click("#changes-save")
                await until(pilot, lambda: app._shutting_down)

                # Assert
                bench = tmp_path / "bench" / "bench.cfg"
                on_disk = json.loads(bench.read_text(encoding="utf-8"))
                assert offered == "scratch-DEMO", "the field offers the config's name"
                assert on_disk["timestamps"] is True, "the setting was saved under the name"
                assert not Path(path).exists(), "the scratch config moved"
                assert app._shutting_down, "and the exit went on"

        _run(scenario)

    @pytest.mark.rule("cfg-save-one-way")
    def test_a_project_configs_question_offers_no_name(self, app_factory):
        """Only a scratch config is named at save: a project config's question has no name field."""
        app, _, _ = app_factory()

        async def scenario():
            from termapy.dialogs import SessionChanges

            async with app.run_test(size=(120, 40)) as pilot:
                # Arrange
                await self._change_a_setting(app, pilot)

                # Act
                app._btn_exit()
                await until(pilot, lambda: _showing(app, SessionChanges, "#changes-cancel"))

                # Assert
                assert not app.screen.query("#changes-name"), "no name field"
                await pilot.click("#changes-cancel")

        _run(scenario)

    @pytest.mark.rule("leave-asks-unsaved")
    def test_renaming_the_active_config_asks_and_cancel_keeps_it(self, app_factory):
        """/cfg.rename of the active config with a setting unsaved asks first; Cancel keeps its name.

        The question had no words for a rename, so asking raised KeyError
        and the rename never ran (found 2026-12-09).
        """
        app, _, path = app_factory()

        async def scenario():
            from termapy.dialogs import SessionChanges

            async with app.run_test(size=(120, 40)) as pilot:
                # Arrange
                await self._change_a_setting(app, pilot)

                # Act
                worker, outcome = start_on_worker(app, f"/cfg.rename {path} other")
                await until(pilot, lambda: _showing(app, SessionChanges, "#changes-cancel"))
                offered = bool(app.screen.query("#changes-name"))
                await pilot.click("#changes-cancel")
                await _await_until(lambda: not worker.is_alive(), "the rename finished")

                # Assert
                result = outcome["result"]
                assert (result.success, result.error) == (False, "Canceled."), "asked, and refused"
                assert not offered, "a rename's own question offers no second name"
                assert Path(path).exists(), "the config kept its name"

        _run(scenario)

    @pytest.mark.rule("confirm-off-main")
    def test_an_escape_pressed_at_idle_does_not_cancel_a_later_question(self, app_factory):
        """A stop set outside a script stays set until a script starts; the unsaved question still waits for its answer."""
        app, _, path = app_factory()

        async def scenario():
            from termapy.dialogs import SessionChanges

            async with app.run_test(size=(120, 40)) as pilot:
                # Arrange -- a setting unsaved, then Escape at idle sets the script stop event
                await self._change_a_setting(app, pilot)
                app.action_stop_script()

                # Act
                worker, outcome = start_on_worker(app, f"/cfg.load {path}")
                await until(pilot, lambda: _showing(app, SessionChanges, "#changes-cancel"))
                assert worker.is_alive(), "the load waits while the question is up"
                await pilot.click("#changes-cancel")
                await _await_until(lambda: not worker.is_alive(), "the load finished")

                # Assert
                result = outcome["result"]
                assert (result.success, result.error) == (False, "Canceled."), (
                    "the answer came from the question, not the stale stop"
                )

        _run(scenario)

    @pytest.mark.rule("leave-asks-unsaved")
    def test_a_stop_request_asks_before_leaving(self, app_factory):
        """Another termapy's stop request meets the Exit question when a setting is unsaved; the TUI stays until it is answered."""
        app, _, _ = app_factory()

        async def scenario():
            from termapy.dialogs import SessionChanges

            async with app.run_test(size=(120, 40)) as pilot:
                # Arrange
                await self._change_a_setting(app, pilot)

                # Act
                app._leave_on_request(4242)
                await until(pilot, lambda: _showing(app, SessionChanges, "#changes-cancel"))

                # Assert
                assert isinstance(app.screen, SessionChanges), "asked before leaving"
                assert app._shutting_down is False, "still running until answered"

        _run(scenario)

    @pytest.mark.rule("on-connect-is-the-config")
    def test_on_connect_setters_leave_nothing_unsaved(self, app_factory):
        """A config whose on-connect turns timestamps on connects with nothing unsaved, so no * and no question."""
        app, _, _ = app_factory(on_connect_cmd="/term.timestamps on")

        async def scenario():
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()

                # Act
                assert app._connect() is True, "DEMO port should connect"
                await until(
                    pilot,
                    lambda: app._on_connect_runs == 0 and app.cfg["timestamps"] is True,
                )

                # Assert
                assert app.cfg["timestamps"] is True, "the on-connect command ran"
                assert app.session_changes() == [], "what the config set is the config's"

        _run(scenario)

    @pytest.mark.rule("session-changes-one-diff")
    def test_ctrl_q_asks_too(self, app_factory):
        """Ctrl+Q is the Exit button's question, not a silent quit."""
        app, _, _ = app_factory()

        async def scenario():
            from termapy.dialogs import SessionChanges

            async with app.run_test(size=(120, 40)) as pilot:
                await self._change_a_setting(app, pilot)
                await pilot.press("ctrl+q")
                await until(pilot, lambda: _showing(app, SessionChanges, "#changes-cancel"))
                assert isinstance(app.screen, SessionChanges), "asked before quitting"
                assert app._shutting_down is False, "still running"

        _run(scenario)

    @pytest.mark.rule("session-changes-one-diff")
    def test_with_nothing_changed_exit_leaves_at_once(self, app_factory):
        """No unsaved settings, no question: Exit leaves."""
        app, _, _ = app_factory()

        async def scenario():
            async with app.run_test(size=(120, 40)) as pilot:
                await pilot.pause()
                app._btn_exit()
                await pilot.pause()
                assert app._shutting_down is True, "left without a dialog"

        _run(scenario)

    @pytest.mark.rule("session-changes-one-diff")
    def test_a_typed_load_asks_and_cancel_keeps_the_session(self, app_factory):
        """/cfg.load typed at the prompt asks; Cancel fails the load with Canceled. and keeps the change."""
        app, _, path = app_factory()

        async def scenario():
            from termapy.dialogs import SessionChanges

            async with app.run_test(size=(120, 40)) as pilot:
                # Arrange
                await self._change_a_setting(app, pilot)
                results: list[CmdResult] = []
                app.repl.add_post_dispatch_observer(lambda _text, result: results.append(result))

                # Act
                app._dispatch_on_thread_interactive(app._repl_line(f"cfg.load {path}"))
                await until(pilot, lambda: _showing(app, SessionChanges, "#changes-cancel"))
                await pilot.click("#changes-cancel")
                await app.workers.wait_for_complete()

                # Assert
                actual = [(result.success, result.error) for result in results]
                assert actual == [(False, "Canceled.")], "the load is refused, once"
                assert app.session_changes(), "the session keeps its change"

        _run(scenario)

    @pytest.mark.rule("session-changes-one-diff")
    def test_a_script_load_never_asks(self, app_factory):
        """A script changes a setting and loads a config unattended: no question, and the load resets it."""
        app, _, path = app_factory()

        async def scenario():
            from termapy.dialogs import SessionChanges

            async with app.run_test(size=(120, 40)) as pilot:
                # Arrange
                await pilot.pause()
                folder = Path(path).parent / "run"
                folder.mkdir(exist_ok=True)
                (folder / "flip.run").write_text(
                    f"/term.timestamps on\n/cfg.load {path}\n", encoding="utf-8"
                )
                lines: list[str] = []
                app.repl.add_post_dispatch_observer(lambda text, _result: lines.append(text))

                # Act -- until the script's load has run, or a question appears.
                # /run returns as soon as the script's worker starts; each
                # script line passes the observer as it ends.
                app._dispatch_on_thread_interactive(app._repl_line("run flip"))
                await until(
                    pilot,
                    lambda: (
                        any(line.startswith("cfg.load") for line in lines)
                        or _showing(app, SessionChanges, "#changes-proceed")
                    ),
                )
                asked = isinstance(app.screen, SessionChanges)
                if asked:
                    await pilot.click("#changes-proceed")  # free the script's worker
                await app.workers.wait_for_complete()

                # Assert
                assert asked is False, "a script is never asked"
                assert app.session_changes() == [], "the script's load reset the session"

        _run(scenario)


class TestTitleBarColors:
    """border_color paints the title bar, and the buttons on it are drawn apart from it."""

    @pytest.mark.rule("title-bar-stands-apart")
    def test_a_state_color_the_bar_would_hide_is_shaded(self, app_factory):
        """On a red bar Disconnected is shaded clear of it; once connected its green needs no shade."""
        from termapy.title_bar import BLEND_DISTANCE, color_distance

        app, _, _ = app_factory(border_color="red")

        async def scenario():
            async with app.run_test() as pilot:
                # Arrange
                await pilot.pause()
                bar = app.query_one("#title-bar").styles.background
                port, status = (
                    app.query_one(f"#{name}", Button) for name in ("title-left", "title-right")
                )

                # Act
                disconnected = (port.styles.background, status.styles.background)
                app._set_conn_status("Connected")
                connected = status.styles.background

                # Assert
                assert bar.hex == "#FF0000", "the bar wears border_color"
                assert disconnected[0] == disconnected[1], "the port and status buttons match"
                assert color_distance(disconnected[1], bar) >= BLEND_DISTANCE, (
                    "red Disconnected on a red bar is shaded apart"
                )
                assert connected.hex == "#008000", "green on red is far enough apart to stay green"

        _run(scenario)

    @pytest.mark.rule("cfg-colors-drawable")
    def test_an_unknown_border_color_warns_and_draws_blue(self, app_factory):
        """A border_color the TUI cannot draw is a config warning and the default, never a failed start."""
        app, _, _ = app_factory(border_color="steel")

        async def scenario():
            async with app.run_test() as pilot:
                # Arrange / Act
                # The pane wraps a long line, so compare without whitespace.
                expected = "".join(
                    "Config warning: invalid border_color: steel (drawing blue)".split()
                )
                await until(pilot, lambda: expected in "".join(app._get_screen_text().split()))

                # Assert
                bar = app.query_one("#title-bar").styles.background
                assert bar.hex == "#0000FF", "the default color is drawn"

        _run(scenario)

    @pytest.mark.rule("cfg-colors-drawable")
    def test_a_css_name_draws_as_itself(self, app_factory):
        """darkorange draws as CSS spells it, not as a Rich name Textual cannot read."""
        app, _, _ = app_factory(border_color="darkorange")

        async def scenario():
            async with app.run_test() as pilot:
                # Act
                await pilot.pause()

                # Assert
                bar = app.query_one("#title-bar").styles.background
                assert bar.hex == "#FF8C00", "CSS darkorange"

        _run(scenario)


@pytest.mark.rule("scratch-config-port-is-name")
class TestScratchSessionPortPick:
    """A title-bar port pick opens that port's own scratch config in a scratch session; in a project it is a session change."""

    def test_a_port_pick_in_a_scratch_session_opens_that_ports_config(
        self, app_factory, tmp_path, monkeypatch
    ):
        """Picking DEMO_JSON in scratch-DEMO loads scratch-DEMO_JSON, made on the spot, so the title bar agrees with itself."""
        import termapy.config as config_module

        monkeypatch.setattr(config_module, "CFG_DIR", str(tmp_path))
        app, _, path = app_factory(name="scratch-DEMO")

        async def scenario():
            async with app.run_test() as pilot:
                # Arrange
                await pilot.pause()

                # Act
                app._update_port("DEMO_JSON")
                await until(pilot, lambda: app.config_path != path)

                # Assert
                expected = tmp_path / "scratch-DEMO_JSON" / "scratch-DEMO_JSON.cfg"
                assert Path(app.config_path) == expected, "that port's own config"
                assert expected.is_file(), "made now, where every config goes"
                assert app.cfg["serial"]["port"] == "DEMO_JSON"

        _run(scenario)

    def test_a_port_pick_with_no_config_opens_that_ports_config(
        self, app_factory, tmp_path, monkeypatch
    ):
        """With no config loaded, picking DEMO runs /port.connect DEMO, which loads scratch-DEMO and opens the port."""
        cfg_root = tmp_path / "cfgs"
        cfg_root.mkdir()
        monkeypatch.setenv("TERMAPY_CFG_DIR", str(cfg_root))
        app, _, _ = app_factory()

        async def scenario():
            async with app.run_test() as pilot:
                # Arrange -- the state after an unload
                await pilot.pause()
                app._unload()
                await until(pilot, lambda: app.config_path == "")

                # Act
                app._update_port("DEMO")
                await until(pilot, lambda: app.config_path and app.is_connected)

                # Assert
                expected = cfg_root / "scratch-DEMO" / "scratch-DEMO.cfg"
                assert Path(app.config_path) == expected, "the port's own config"
                assert expected.is_file(), "made now, where every config goes"
                assert app.is_connected, "and the port is open"

        _run(scenario)

    def test_a_port_pick_in_a_project_session_is_a_session_change(self, app_factory):
        """Picking DEMO_JSON in a project config keeps the config and changes its port for the session only."""
        app, _, path = app_factory()

        async def scenario():
            async with app.run_test() as pilot:
                # Arrange
                await pilot.pause()

                # Act
                app._update_port("DEMO_JSON")
                await until(pilot, lambda: app.cfg["serial"]["port"] == "DEMO_JSON")

                # Assert
                assert app.config_path == path, "the project config stays"
                changed = [change.path for change in app.session_changes()]
                assert changed == ["serial.port"], "offered for saving, like any setting"

        _run(scenario)


def _manual_flow_serial() -> dict:
    """The DEMO port's serial settings with manual flow control, which shows the DTR/RTS/Break buttons."""
    serial_cfg = default_cfg()["serial"]
    assert isinstance(serial_cfg, dict), "DEFAULT_CFG['serial'] is a dict"
    return {**serial_cfg, "port": "DEMO", "flow_control": "manual"}


class TestHardwareButtons:
    """The DTR, RTS and Break buttons run their /port commands, and DTR/RTS show the level the bare command answers."""

    @pytest.mark.rule("setting-button-reads-its-command")
    @pytest.mark.parametrize("line", ["dtr", "rts"])
    def test_two_clicks_flip_the_line_and_back(self, app_factory, line):
        """Two clicks run /port.<line> toggle twice: the line flips and flips back, and the label shows each level."""
        app, _, _ = app_factory(serial=_manual_flow_serial())

        async def scenario():
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                assert app._connect() is True, "DEMO port should connect"
                port = app._engine.port_obj
                setattr(port, line, True)
                button = app.query_one(f"#btn-{line}", Button)
                seen: list[str] = []
                app.repl.add_post_dispatch_observer(lambda text, _result: seen.append(text))

                # Act
                after_each: list[tuple[bool, str]] = []
                for _ in range(2):
                    await _press(app, pilot, button)
                    after_each.append((bool(getattr(port, line)), str(button.label)))

                # Assert
                name = line.upper()
                assert after_each == [(False, f"{name} 0"), (True, f"{name} 1")], (
                    "the second click starts from the first's level, and the label follows the line"
                )
                assert len(seen) == 2, "each click is one dispatched command"
                assert all(text.endswith(f"port.{line} toggle") for text in seen), (
                    f"a click is /port.{line} toggle, so a recording keeps it; got {seen!r}"
                )

        _run(scenario)

    @pytest.mark.rule("setting-button-reads-its-command")
    def test_a_typed_command_moves_the_label(self, app_factory):
        """A /port.dtr typed at the prompt, not clicked, repaints the button: every command's end reads it."""
        app, _, _ = app_factory(serial=_manual_flow_serial())

        async def scenario():
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                assert app._connect() is True, "DEMO port should connect"
                button = app.query_one("#btn-dtr", Button)
                await until(pilot, lambda: str(button.label) == "DTR 1")

                # Act
                app._dispatch_on_thread_interactive(app._repl_line("port.dtr 0"))
                await app.workers.wait_for_complete()
                await pilot.pause()

                # Assert
                assert str(button.label) == "DTR 0", "the typed set shows on the button"

        _run(scenario)

    def test_a_click_with_the_port_closed_is_answered_by_the_gate(self, app_factory):
        """A DTR click while disconnected runs the command, the gate's Disconnected answers it, and the label shows no level."""
        app, _, _ = app_factory(serial=_manual_flow_serial())

        async def scenario():
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                button = app.query_one("#btn-dtr", Button)
                results: list[CmdResult] = []
                app.repl.add_post_dispatch_observer(lambda _text, result: results.append(result))

                # Act
                await _press(app, pilot, button)

                # Assert
                actual = [(result.success, result.error) for result in results]
                assert actual == [(False, STATE_MESSAGES["serial_connected"])], (
                    "the click was refused by the gate, not skipped in silence"
                )
                assert str(button.label) == "DTR -", "no port, no level"

        _run(scenario)

    def test_break_runs_port_break(self, app_factory):
        """The Break button runs /port.break, which succeeds on the open port, and its label stays Break."""
        app, _, _ = app_factory(serial=_manual_flow_serial())

        async def scenario():
            async with app.run_test() as pilot:
                await pilot.pause()
                # Arrange
                assert app._connect() is True, "DEMO port should connect"
                button = app.query_one("#btn-break", Button)
                seen: list[tuple[str, bool]] = []
                app.repl.add_post_dispatch_observer(
                    lambda text, result: seen.append((text, result.success))
                )

                # Act
                await _press(app, pilot, button)

                # Assert
                assert len(seen) == 1 and seen[0][0].endswith("port.break"), (
                    f"the click is /port.break; got {seen!r}"
                )
                assert seen[0][1] is True, "the break was sent"
                assert str(button.label) == "Break", "an action shows no value"

        _run(scenario)


class TestTitleBarFits:
    """A long port name keeps its button whole: the config title gives way.

    Found 2026-11-23 on macOS: ``usbserial-D20jsv68`` is 14 columns wider
    than ``COM4``, the title bar ran past the window, and the port button
    read ``usbserial-D2`` with the connection button off the edge.
    """

    LONG_PORT = "/dev/cu.usbserial-D20jsv68"

    def _make(self, app_factory):
        serial = {**DEFAULT_CFG["serial"], "port": self.LONG_PORT}  # type: ignore[dict-item]
        app, _, _ = app_factory(serial=serial)
        return app

    @staticmethod
    def _right_edges(app) -> tuple[int, int, int]:
        """The port and connection buttons' right edges, and the screen width."""
        port_btn = app.query_one("#title-left", Button)
        conn_btn = app.query_one("#title-right", Button)
        return port_btn.region.right, conn_btn.region.right, app.screen.size.width

    def test_a_long_port_name_fits_a_narrow_window(self, app_factory):
        """At 105 columns the title shrinks and both right-hand buttons are whole."""
        # Arrange
        app = self._make(app_factory)

        async def scenario():
            async with app.run_test(size=(105, 30)) as pilot:
                await pilot.pause()
                await pilot.pause()

                # Act
                port_right, conn_right, width = self._right_edges(app)
                center = app.query_one("#title-center", Button)

                # Assert
                assert port_right <= width, "the port button ends inside the window"
                assert conn_right <= width, "the connection button ends inside the window"
                assert center.region.width < 24, "the config title is what gave way"

        _run(scenario)

    def test_the_title_refits_when_the_window_narrows(self, app_factory):
        """Shrinking a wide window shrinks the title; widening it gives the title back."""
        # Arrange
        from termapy.title_bar import TITLE_CENTER_MAX

        app = self._make(app_factory)

        async def scenario():
            async with app.run_test(size=(160, 30)) as pilot:
                await pilot.pause()
                center = app.query_one("#title-center", Button)
                assert center.region.width == TITLE_CENTER_MAX, "full width when there is room"

                # Act
                await pilot.resize_terminal(105, 30)
                await pilot.pause()
                await pilot.pause()
                port_right, conn_right, width = self._right_edges(app)
                narrow = center.region.width
                await pilot.resize_terminal(160, 30)
                await pilot.pause()
                await pilot.pause()

                # Assert
                assert port_right <= width and conn_right <= width, "both whole after the resize"
                assert narrow < TITLE_CENTER_MAX, "the title shrank"
                assert center.region.width == TITLE_CENTER_MAX, "and came back"

        _run(scenario)

    def test_the_port_button_grows_when_its_label_does(self, app_factory, monkeypatch):
        """A port that resolves to a longer name widens its button, not clips its label."""
        # Arrange -- opened as DEMO (15 columns of label), then the displayed
        # device becomes a macOS-length name, as a connect makes it.
        from termapy import title_bar

        app, _, _ = app_factory()

        async def scenario():
            async with app.run_test(size=(160, 30)) as pilot:
                await pilot.pause()
                port_btn = app.query_one("#title-left", Button)
                monkeypatch.setattr(
                    title_bar, "displayed_port", lambda _app: (self.LONG_PORT, None)
                )

                # Act
                app._update_title()
                await pilot.pause()
                await pilot.pause()

                # Assert
                label = str(port_btn.label)
                assert port_btn.region.width >= len(label) + 2, (
                    f"button {port_btn.region.width} wide for {label!r}"
                )

        _run(scenario)


class TestSaveBeforeLoad:
    """A Save answered at a load's unsaved question is what the load reads."""

    @pytest.mark.rule("config-load-deterministic")
    def test_save_at_the_load_question_keeps_the_saved_setting(self, app_factory):
        """Change a setting, load the same config, answer Save: the session shows the saved value and nothing unsaved."""
        app, _, path = app_factory(title="Before")

        async def scenario():
            from termapy.dialogs import SessionChanges

            async with app.run_test(size=(120, 40)) as pilot:
                # Arrange -- a setting changed for the session only
                result, _ = await dispatch_on_worker(pilot, app, "/cfg title After")
                assert result.success, result.error

                # Act -- reload the same config and answer Save
                worker, outcome = start_on_worker(app, f"/cfg.load {path}")
                await until(pilot, lambda: _showing(app, SessionChanges, "#changes-save"))
                await pilot.click("#changes-save")
                await _await_until(lambda: not worker.is_alive(), "the load finished")

                # Assert
                disk = json.loads(Path(path).read_text(encoding="utf-8"))
                actual = (
                    outcome["result"].success,
                    disk["title"],
                    app.cfg["title"],
                    list(app.session_changes()),
                )
                assert actual == (True, "After", "After", []), (
                    "the load read the file the Save wrote, so the session is a fresh start on it"
                )

        _run(scenario)
