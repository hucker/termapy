"""The engine's registry is one value, replaced whole, with frozen entries and read-only views.

A config switch rebuilds the registry on a worker while other threads read
it, so nothing in it is edited in place: a change is a new registry,
published with one assignment, and an entry (``PluginInfo``) cannot be
changed at all (registry ``registry-published-whole``).  The cross-thread
behavior is pinned in ``test_plugin_resolve.py``; these pin the pieces.
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from termapy.plugins import CmdResult, Command, PluginInfo
from termapy.plugins.registry import LiveMapping, Registry
from termapy.repl import ReplEngine

pytestmark = pytest.mark.rule("registry-published-whole")


def _info(name: str = "probe", help: str = "h", **fields) -> PluginInfo:
    """A minimal command entry named ``name``."""
    return PluginInfo(
        name=name, args="", help=help, handler=lambda ctx, args: CmdResult.ok(value=None), **fields
    )


def _engine() -> ReplEngine:
    """An engine with the built-ins and no config."""
    return ReplEngine({}, "", lambda text, color=None: None)


def test_an_entry_refuses_every_write():
    """A PluginInfo refuses a field write, and the containers it holds refuse theirs."""
    # Arrange
    info = _info(children=["probe.x"], flags={"--table": "as a table"})

    # Act / Assert
    with pytest.raises(FrozenInstanceError):
        info.help = "changed"  # ty: ignore[invalid-assignment] -- the write under test
    with pytest.raises(TypeError):
        info.flags["--json"] = "as JSON"  # ty: ignore[invalid-assignment] -- the write under test
    with pytest.raises(AttributeError):
        info.children.append("probe.y")  # ty: ignore[unresolved-attribute] -- the write under test


def test_a_callers_containers_never_reach_the_entry():
    """Lists and dicts a caller handed in and changes later leave the entry as it was built."""
    # Arrange
    children = ["probe.x"]
    flags = {"--table": "as a table"}
    info = _info(children=children, flags=flags)

    # Act
    children.append("probe.y")
    flags["--json"] = "as JSON"

    # Assert
    assert info.children == ("probe.x",), "the entry kept its own children"
    assert dict(info.flags) == {"--table": "as a table"}, "the entry kept its own flags"


def test_a_draft_changed_after_freezing_changes_nothing_published():
    """freeze copies, so the draft that built a registry cannot reach it afterwards."""
    # Arrange
    draft = Registry().draft()
    draft.commands["first"] = _info("first")
    published = draft.freeze()

    # Act
    draft.commands["second"] = _info("second")

    # Assert
    assert list(published.commands) == ["first"], "the published registry is the frozen one"


def test_registering_twice_publishes_twice_and_each_registry_stands():
    """Each registration publishes a new registry; one a reader held keeps what it had."""
    # Arrange
    engine = _engine()
    before = engine.registry

    # Act
    engine.register_plugin(_info("probe"))
    first = engine.registry
    engine.register_plugin(_info("probe", help="second"))

    # Assert
    assert "probe" not in before.commands, "the registry from before the change is unchanged"
    assert first.commands["probe"].help == "h", "the first registry keeps the first entry"
    assert engine.commands["probe"].help == "second", "the live view reads the latest"


def test_a_dotted_hook_gives_its_parent_a_new_entry():
    """Registering a child replaces the parent's entry; the entry a reader held stays as it was."""
    # Arrange
    engine = _engine()
    engine.register_hook(
        Command(name="probe", help="Probe.", handler=lambda ctx, args: CmdResult.ok(value=None))
    )
    held = engine.commands["probe"]

    # Act
    engine.register_hook(
        Command(name="probe.sub", help="Sub.", handler=lambda ctx, args: CmdResult.ok(value=None))
    )

    # Assert
    assert held.children == (), "the parent entry a reader held is unchanged"
    assert engine.commands["probe"].children == ("probe.sub",), "the new parent lists the child"


def test_the_live_views_refuse_writes():
    """A context's views read the registry and can change none of it."""
    # Arrange
    engine = _engine()
    commands: LiveMapping = engine.commands

    # Act / Assert
    with pytest.raises(TypeError):
        commands["probe"] = _info()  # ty: ignore[invalid-assignment] -- the write under test
    assert "probe" not in engine.commands, "nothing was registered through the view"
