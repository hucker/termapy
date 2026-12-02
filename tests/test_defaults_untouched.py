"""``DEFAULT_CFG`` refuses a write at every depth, and ``default_cfg`` is the copy to change.

The defaults are one copy that every thread reads.  They were a nested dict,
so a rig built as ``{**DEFAULT_CFG, ...}`` shared its sections, a test's
setting became every later test's default, and an autouse fixture caught
that only after the test ended.  Read-only at every depth, a write now fails
where it is made, in a test or in termapy (registry ``defaults-untouched``).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from termapy.defaults import DEFAULT_CFG, cfg_value, default_cfg

pytestmark = pytest.mark.rule("defaults-untouched")


def _set_top_level(cfg: Any) -> None:
    """A top-level key."""
    cfg["echo"] = True


def _set_in_a_section(cfg: Any) -> None:
    """A key inside a section, the write a shallow-copied rig made."""
    cfg["serial"]["port"] = "COM3"


def _append_a_button(cfg: Any) -> None:
    """The button list."""
    cfg["custom_buttons"].append({})


def _set_a_button_field(cfg: Any) -> None:
    """A field of one button."""
    cfg["custom_buttons"][0]["name"] = "Changed"


@pytest.mark.parametrize(
    "write",
    [_set_top_level, _set_in_a_section, _append_a_button, _set_a_button_field],
    ids=["top-level", "section", "button-list", "button-field"],
)
def test_a_write_at_any_depth_raises(write: Callable[[Any], None]):
    """Every level of DEFAULT_CFG refuses a write, so no code can change the defaults for the process."""
    # Act / Assert
    with pytest.raises((TypeError, AttributeError)):
        write(DEFAULT_CFG)


def test_default_cfg_is_the_defaults_as_a_config_to_change():
    """default_cfg holds what DEFAULT_CFG holds, as dicts and lists a caller may change."""
    # Act
    actual = default_cfg()

    # Assert
    assert json.dumps(actual) == json.dumps(DEFAULT_CFG, default=dict), "the same defaults"
    assert isinstance(actual["serial"], dict), "a section is a dict"
    assert isinstance(actual["custom_buttons"], list), "the buttons are a list"
    assert isinstance(actual["custom_buttons"][0], dict), "a button is a dict"


def test_default_cfg_shares_nothing_between_calls():
    """A change at any depth to one copy reaches neither the next copy nor DEFAULT_CFG."""
    # Arrange
    first = default_cfg()
    for write in (_set_top_level, _set_in_a_section, _append_a_button, _set_a_button_field):
        write(first)

    # Act
    second = default_cfg()

    # Assert
    assert json.dumps(second) == json.dumps(DEFAULT_CFG, default=dict), "a fresh copy"


def test_a_missing_container_is_read_as_a_copy_to_change():
    """cfg_value's default for a missing list or section is the caller's own, never the table's view."""
    # Act
    buttons = cfg_value({}, "custom_buttons")
    serial = cfg_value({}, "serial")
    buttons.append({})
    serial["port"] = "COM3"

    # Assert
    assert len(buttons) == len(DEFAULT_CFG["custom_buttons"]) + 1, "the copy took the append"
    assert DEFAULT_CFG["serial"]["port"] == "", "the default port is still empty"
