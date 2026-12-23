"""A setting button shows its setting as the bare command answers it (registry ``setting-button-reads-its-command``).

The engine half on the connected DEMO rig: which setting a button's command
names (``ReplEngine.setting_command``) and the text its ``{value}`` shows
(``setting_text``).  The TUI half, the labels after a click, a typed command
and a disconnect, is ``TestHardwareButtons`` in ``test_app_pilot.py``.
"""

from __future__ import annotations

import pytest

from termapy.defaults import DEFAULT_CFG
from termapy.repl import SETTING_NO_VALUE, SettingTip, setting_tip
from termapy.scripting import value_text

pytestmark = pytest.mark.rule("setting-button-reads-its-command")


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("port.dtr toggle", "port.dtr"),
        ("term.timestamps TOGGLE", "term.timestamps"),
        ("term.eol cycle", "term.eol"),
        ("port.baud_rate cycle", "port.baud_rate"),
        ("port.break", None),
        ("port.dtr on", None),
        ("port.dtr", None),
        ("port.list toggle", None),
        ("teapot toggle", None),
    ],
)
def test_only_a_toggle_or_cycle_on_a_state_command_names_a_setting(cli, line, expected):
    """A button shows a value only when its click flips or advances a setting the bare command reports."""
    assert cli.repl.setting_command(line) == expected, (
        "an action, a set, a query, a listing or an unknown name shows no value"
    )


@pytest.mark.parametrize(
    ("change", "command"),
    [
        ("/port.dtr 0", "port.dtr toggle"),
        ("/port.dtr 1", "port.dtr toggle"),
        ("/term.timestamps on", "term.timestamps toggle"),
        ("/term.timestamps off", "term.timestamps toggle"),
        ("/term.eol crlf", "term.eol cycle"),
        ("/port.baud_rate cycle", "port.baud_rate cycle"),
    ],
)
def test_the_value_is_what_the_bare_command_answers(cli, change, command):
    """After a change the button's text is value_text of the bare command's value, the line a person reads."""
    # Arrange
    assert cli.repl.dispatch_full(change).success, change
    bare = cli.repl.dispatch_full(f"/{command.split()[0]}")

    # Act
    actual = cli.repl.setting_text(command)

    # Assert
    assert actual == value_text(bare.value), f"{command} shows what bare answers after {change}"


def test_reading_twice_prints_nothing_and_leaves_the_line(cli, capsys):
    """Two reads in a row answer the same, print nothing and leave DTR where the last command put it."""
    # Arrange
    assert cli.repl.dispatch_full("/port.dtr 0").success, "DTR drops"
    port = cli.engine.port_obj
    capsys.readouterr()

    # Act
    actual = [cli.repl.setting_text("port.dtr toggle") for _ in range(2)]

    # Assert
    assert actual == ["0", "0"], "a read is a query, never the click it reads for"
    assert port.dtr is False, "the line stays low"
    assert capsys.readouterr().out == "", "a button's read prints nothing"


def test_every_default_value_button_names_a_setting(cli):
    """Each shipped button whose name shows {value} toggles or cycles a setting, so none ships showing -."""
    # Arrange
    commands = [
        button["command"].replace("{prefix}", "")
        for button in DEFAULT_CFG["custom_buttons"]
        if "{value}" in button["name"]
    ]

    # Act
    actual = {command: cli.repl.setting_command(command) for command in commands}

    # Assert
    assert commands, "the defaults ship value buttons"
    assert all(actual.values()), f"a default button reads no setting: {actual!r}"


def test_no_port_shows_a_dash(cli):
    """With the port closed the gate refuses the read, and the button shows - rather than a stale level."""
    cli._disconnect()
    assert cli.repl.setting_text("port.dtr toggle") == SETTING_NO_VALUE, "no port, no level"


@pytest.mark.parametrize(
    ("change", "command", "tip", "expected"),
    [
        (
            "/term.timestamps off",
            "term.timestamps toggle",
            "Timestamps on received lines",
            SettingTip("Timestamps on received lines", now="off", click="on"),
        ),
        ("/port.dtr 1", "port.dtr toggle", "", SettingTip("", now="1", click="0")),
        ("/term.eol cr", "term.eol cycle", "", SettingTip("", now="cr", click="lf")),
        (
            "/port.baud_rate 115200",
            "port.baud_rate cycle",
            "",
            SettingTip("", now="115200", click="230400"),
        ),
    ],
)
def test_the_tooltip_says_the_value_now_and_what_a_click_sets(cli, change, command, tip, expected):
    """A setting button's tooltip holds its own text, the value now, and the value a toggle or a cycle sets."""
    # Arrange
    assert cli.repl.dispatch_full(change).success, change

    # Act
    read = cli.repl.setting_read(command)
    actual = setting_tip(tip, command, read, peeked=cli.repl.setting_peek(command))

    # Assert
    assert actual == expected, f"the tooltip after {change}"


def test_the_tooltip_says_when_the_session_changed_the_setting(cli):
    """A value the session set away from the config file is named as not saved, beside the label's *."""
    # Arrange
    assert cli.repl.dispatch_full("/term.timestamps on").success, "timestamps on"

    # Act
    actual = setting_tip(
        "", "term.timestamps toggle", cli.repl.setting_read("term.timestamps toggle"), unsaved=True
    )

    # Assert
    assert actual == SettingTip("", now="on", unsaved=True, click="off")


def test_with_no_port_the_tooltip_says_why_and_offers_no_click(cli):
    """With the port closed the tooltip names the refusal, and has no Click line, since a click would be refused too."""
    cli._disconnect()

    actual = setting_tip("Toggle DTR.", "port.dtr toggle", cli.repl.setting_read("port.dtr toggle"))

    assert actual == SettingTip("Toggle DTR.", now="Disconnected.", refused=True)
