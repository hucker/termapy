"""A setting that cycles declares the value its cycle sets, and the two agree (registry ``cycle-peek-declared``).

``Command.peek`` answers what ``cycle`` would set without setting it; the
handler's ``cycle`` branch calls the same function, and a button's tooltip
names the answer on its Click line.  The declaration is checked at
construction; the agreement is checked here on the connected DEMO rig for
every registered command whose synopsis offers ``cycle``.
"""

from __future__ import annotations

import pytest

from termapy.plugins import Command, PluginInfo
from termapy.plugins.command import offers_cycle

pytestmark = pytest.mark.rule("cycle-peek-declared")


def _unused(ctx, args):
    """A handler for a declaration test."""
    return None


def _first(ctx):
    """A peek for a declaration test."""
    return "a"


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ("{cr|lf|crlf|none|cycle}", True),
        ("{value|cycle} {custom=<bool>}", True),
        ("{cycle}", True),
        ("{on|off|toggle}", False),
        ("{bicycle|tricycle}", False),
        ("<name>", False),
        ("", False),
    ],
)
def test_a_synopsis_offers_cycle_only_as_a_word_in_an_optional_group(args, expected):
    """cycle counts as one of a group's choices, wherever the group sits; a word containing it does not."""
    assert offers_cycle(args) is expected, args


def test_a_cycle_without_a_peek_is_refused():
    """A synopsis offering cycle with no peek= fails at construction, for a Command and a PluginInfo alike."""
    with pytest.raises(ValueError, match="needs peek="):
        Command(name="mode", args="{a|b|cycle}", help="A mode.", handler=_unused)
    with pytest.raises(ValueError, match="needs peek="):
        PluginInfo(name="mode", args="{a|b|cycle}", help="A mode.", handler=_unused)


def test_a_peek_without_a_cycle_is_refused():
    """peek= on a synopsis with no cycle says nothing a click sets, so it fails at construction."""
    with pytest.raises(ValueError, match="offers no cycle"):
        Command(name="flag", args="{on|off|toggle}", help="A flag.", handler=_unused, peek=_first)


def test_every_cycle_command_peeks_what_its_cycle_then_sets(cli):
    """For each cycling command, twice: the peek leaves the bare answer as it was, and cycle then sets the peeked value."""
    # Arrange
    names = sorted(name for name, info in cli.repl.commands.items() if offers_cycle(info.args))
    assert {"term.eol", "port.baud_rate", "port.flow_control"} <= set(names), (
        f"the table holds the known cycling commands: {names}"
    )
    disagreeing = []

    # Act
    for name in names:
        for _ in range(2):
            before = cli.repl.read_state(name)
            peeked = cli.repl.setting_peek(f"{name} cycle")
            after_peek = cli.repl.read_state(name)
            cycled = cli.repl.dispatch_full(f"/{name} cycle")
            if after_peek.value != before.value or not cycled.success or cycled.value != peeked:
                disagreeing.append((name, before.value, after_peek.value, peeked, cycled.value))

    # Assert
    assert disagreeing == [], (
        "a peek changes nothing and names what cycle sets "
        f"(name, before, after peek, peeked, cycled): {disagreeing}"
    )


def test_with_no_port_a_port_setting_peeks_nothing(cli):
    """A cycle with the port closed is refused, so its peek answers None rather than a value it would not set."""
    # Arrange
    cli._disconnect()

    # Act
    actual = cli.repl.setting_peek("port.baud_rate cycle")

    # Assert
    assert actual is None, "no port, no value a click would set"


def test_a_peek_that_raises_answers_none(cli):
    """A plugin's peek that raises leaves the tooltip without its Click value instead of breaking the refresh."""

    # Arrange
    def _raises(ctx):
        """A peek that fails."""
        raise RuntimeError("peek failed")

    cli.repl.register_hook(
        Command(name="mode", args="{a|b|cycle}", help="A mode.", handler=_unused, peek=_raises)
    )

    # Act
    actual = cli.repl.setting_peek("mode cycle")

    # Assert
    assert actual is None, "the failure is logged, and no value is named"
