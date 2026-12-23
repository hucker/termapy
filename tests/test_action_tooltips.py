"""An action button's tooltip says what a click runs, from its command's declarations (registry ``button-tooltip-from-declarations``).

The engine half on the connected DEMO rig: the parts ``ReplEngine.action_tip``
gives.  The TUI half, the tooltip a hover paints, is
``TestCustomButtons.test_the_tooltip_says_what_a_click_runs`` in
``test_app_pilot.py``.
"""

from __future__ import annotations

import pytest

from termapy.defaults import default_cfg
from termapy.folders import RUN, ensure_folder
from termapy.repl import ActionTip, TipRow

pytestmark = pytest.mark.rule("button-tooltip-from-declarations")


def test_a_click_shows_the_line_and_the_config_it_reads(cli):
    """A reset button shows its line, that it is destructive, and the reset_soft its command declares it reads."""
    # Arrange
    assert cli.repl.dispatch_full("/cfg reset_soft AT+RESET").success, "reset_soft set"

    # Act
    actual = cli.repl.action_tip("Restart the device's program", "/port.reset.soft")

    # Assert
    expected = ActionTip(
        "Restart the device's program",
        (TipRow("Click", "/port.reset.soft"), TipRow("reset_soft", "AT+RESET")),
        "destructive",
    )
    assert actual == expected


def test_a_key_not_set_has_no_value(cli):
    """A declared key with nothing in it shows an empty value, which a frontend spells (not set)."""
    actual = cli.repl.action_tip("", "/port.reset.hard")

    assert actual.rows[1] == TipRow("reset_hard", ""), "reset_hard is empty in a fresh config"


def test_a_list_value_shows_its_size(cli):
    """A declared key holding a list fits no line, so it shows how many entries it has, never its text."""
    # Arrange
    buttons = default_cfg()["custom_buttons"]
    assert isinstance(buttons, list) and len(buttons) > 1, "the default config has buttons"

    # Act
    actual = cli.repl.action_tip("Project info", "/cfg.info")

    # Assert
    expected = TipRow("custom_buttons", f"{len(buttons)} entries")
    assert actual.rows[1] == expected


def test_a_value_that_runs_a_script_shows_its_first_commands(cli):
    """A key whose value runs a .run file gives its title, its first five commands, comments and blanks left out, and counts the rest."""
    # Arrange
    folder = ensure_folder(cli.repl.ctx.fs.folder(RUN))
    lines = [
        "# Seven Steps",
        "/print one",
        "",
        "/print two",
        "# a note",
        "/print three",
        "AT",
        "AT+INFO",
        "AT+STATUS",
        "AT+TEMP",
    ]
    (folder / "seven.run").write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert cli.repl.dispatch_full("/cfg reset_hard /run seven").success, (
        "reset_hard runs the script"
    )

    # Act
    actual = cli.repl.action_tip("", "/port.reset.hard")

    # Assert
    expected = TipRow(
        "reset_hard",
        "/run seven",
        ("/print one", "/print two", "/print three", "AT", "AT+INFO"),
        more=2,
        title="Seven Steps",
        file="seven.run",
    )
    assert actual.rows[1] == expected


def test_device_text_shows_the_line_alone(cli):
    """A button that sends device text names no command, so its tooltip is the line and nothing more."""
    actual = cli.repl.action_tip("", "AT+LED on")

    assert actual == ActionTip("", (TipRow("Click", "AT+LED on"),))
