"""A bare call's behavior is a declaration the dispatcher honors.

``Command(picker=...)`` opens a picker on a bare call in a host that has
pickers; everywhere else the picker's list runs (``PICKERS``), or the
handler's own bare path for a picker with nothing to list.  A plain
``ReplEngine`` stands in for the host: ``ctx.internal._open_picker`` is the
seam a TUI host wires (``app_hooks.register_tui_hooks``), so a recording
function there is the host, not a mock of the engine.
"""

from __future__ import annotations

import pytest

from termapy.plugins import CmdResult, PluginInfo
from termapy.plugins.command import PICKERS, has_required_arg
from termapy.repl import ReplEngine

pytestmark = pytest.mark.rule("bare-declared")


class _PickerHost:
    """Records which picker the dispatcher asked the host to open."""

    def __init__(self) -> None:
        self.opened: list[str] = []

    def open_picker(self, name: str) -> CmdResult:
        """Record ``name`` and report success, as the TUI's picker does."""
        self.opened.append(name)
        return CmdResult.ok(value=name)


@pytest.fixture
def engine_with_pickers():
    """A bare engine whose host offers pickers."""
    eng = ReplEngine({}, "", lambda text, color=None: None)
    host = _PickerHost()
    eng.ctx.internal._open_picker = host.open_picker
    return eng, host


@pytest.mark.rule("bare-declared")
def test_a_bare_declared_command_opens_its_picker(engine_with_pickers):
    """Bare /cfg and /port open their pickers instead of running the handler."""
    # Arrange
    eng, host = engine_with_pickers

    # Act
    results = [eng.dispatch("cfg"), eng.dispatch("port")]

    # Assert
    assert all(result.success for result in results), "both bare calls succeed"
    assert host.opened == ["cfg", "port"], "each opened its declared picker"


def test_an_argument_reaches_the_handler_not_the_picker(engine_with_pickers):
    """/cfg baud_rate is a query, never the picker: only a bare call is intercepted."""
    # Arrange
    eng, host = engine_with_pickers

    # Act
    eng.dispatch("cfg baud_rate")

    # Assert
    assert host.opened == [], "an argument goes to the handler"


def _probe(calls: list[str], picker: str = "run") -> PluginInfo:
    """A picker= command whose handler records each call it receives."""

    def _handler(ctx, args: str) -> CmdResult:
        calls.append(args)
        return CmdResult.ok(value="handler")

    return PluginInfo(name="probe", args="{x}", help="h", handler=_handler, picker=picker)


def _recording(name: str, calls: list[str]) -> PluginInfo:
    """A command named ``name`` that records each run, registered over the built-in of that name."""

    def _handler(ctx, args: str) -> CmdResult:
        calls.append(name)
        return CmdResult.ok(value="listed")

    return PluginInfo(name=name, args="", help="h", handler=_handler)


def test_without_pickers_a_picker_with_nothing_to_list_leaves_the_handler():
    """The setup wizard lists nothing, so without pickers a bare call reaches the handler's own path."""
    # Arrange -- open_picker stays None, as in the CLI
    eng = ReplEngine({}, "", lambda text, color=None: None)
    calls: list[str] = []
    eng.register_plugin(_probe(calls, picker="setup"))

    # Act
    result = eng.dispatch("probe")

    # Assert
    assert result.value == "handler", "the handler answered the bare call"
    assert calls == [""], "it saw the bare call"


def test_with_pickers_the_handler_never_sees_a_bare_call(engine_with_pickers):
    """In a host with pickers the bare call is the picker's; an argument still reaches the handler."""
    # Arrange
    eng, host = engine_with_pickers
    calls: list[str] = []
    eng.register_plugin(_probe(calls))

    # Act
    eng.dispatch("probe")
    eng.dispatch("probe x")

    # Assert
    assert host.opened == ["run"], "the bare call opened the declared picker"
    assert calls == ["x"], "only the call with an argument reached the handler"


def _probe_with_list(calls: list[str]) -> list[PluginInfo]:
    """/probe (picker="run", bare_sub="list") and its /probe.list, which records each run."""

    def _handler_list(ctx, args: str) -> CmdResult:
        calls.append("list")
        return CmdResult.ok(value="listed")

    return [
        PluginInfo(
            name="probe",
            args="{x}",
            help="h",
            handler=lambda ctx, args: CmdResult.ok(value=""),
            picker="run",
            bare_sub="list",
        ),
        PluginInfo(name="probe.list", args="", help="h", handler=_handler_list),
    ]


@pytest.mark.rule("bare-declared")
def test_bare_sub_is_the_fallback_where_there_is_no_picker():
    """With no picker in the host, bare /probe runs its bare_sub, /probe.list."""
    # Arrange
    eng = ReplEngine({}, "", lambda text, color=None: None)
    calls: list[str] = []
    for info in _probe_with_list(calls):
        eng.register_plugin(info)

    # Act
    result = eng.dispatch("probe")

    # Assert
    assert result.value == "listed", "the bare call answered with the list"
    assert calls == ["list"], "/probe.list ran once"


def test_the_picker_wins_over_bare_sub_where_there_is_one(engine_with_pickers):
    """In a host with pickers the picker opens and the bare_sub fallback stays unused."""
    # Arrange
    eng, host = engine_with_pickers
    calls: list[str] = []
    for info in _probe_with_list(calls):
        eng.register_plugin(info)

    # Act
    eng.dispatch("probe")

    # Assert
    assert host.opened == ["run"], "the picker opened"
    assert calls == [], "the list did not run"


@pytest.mark.parametrize(
    ("command", "listing"),
    [
        ("cfg.load", "cfg.list"),
        ("probe", "run.list"),
    ],
)
def test_without_pickers_a_bare_call_runs_the_pickers_list(command, listing):
    """In the CLI and MCP a bare /cfg.load lists the configs, as its picker shows them, and the handler never runs.

    The commands here need nothing; a gated one (/proto.run on a closed
    port) answers with its gate first, as it would with an argument.
    """
    # Arrange -- open_picker stays None, as in the CLI
    eng = ReplEngine({}, "", lambda text, color=None: None)
    calls: list[str] = []
    eng.register_plugin(_probe(calls))
    eng.register_plugin(_recording(listing, calls))

    # Act
    result = eng.dispatch(command)

    # Assert
    assert result.value == "listed", f"bare /{command} answered with /{listing}: {result.error}"
    assert calls == [listing], "the list ran once, and the handler not at all"


def test_without_pickers_an_argument_still_reaches_the_handler():
    """Only a bare call is the list's: /probe x runs the handler, list or no list."""
    # Arrange
    eng = ReplEngine({}, "", lambda text, color=None: None)
    calls: list[str] = []
    eng.register_plugin(_probe(calls))
    eng.register_plugin(_recording("run.list", calls))

    # Act
    eng.dispatch("probe x")

    # Assert
    assert calls == ["x"], "the argument went to the handler"


def test_every_pickers_list_runs_bare():
    """Each picker's list is a registered command that needs no argument, so a bare call can always run it."""
    # Arrange
    eng = ReplEngine({}, "", lambda text, color=None: None)

    # Act
    actual = {
        listing: listing in eng.commands and not has_required_arg(eng.commands[listing].args)
        for listing in PICKERS.values()
        if listing
    }

    # Assert
    expected = dict.fromkeys(actual, True)
    assert actual == expected, "every picker's list is registered and runs bare"


def test_an_unknown_picker_fails_at_construction():
    """A typo in picker= fails loud at load, naming the picker, instead of opening nothing."""
    with pytest.raises(ValueError, match="unknown picker 'runs'"):
        PluginInfo(name="x", args="", help="h", handler=lambda ctx, args: None, picker="runs")


def test_bare_term_lists_its_family_and_sends_nothing(cli):
    """Bare /term on a connected port answers with its subcommand table, never a line to the device."""
    # Act
    actual = cli.repl.dispatch_full("/term")

    # Assert
    names = [record["command"] for record in actual.data or []]
    assert actual.success, actual.error
    assert "term.echo" in names, "the family table, not a line sent to the device"


def test_term_space_form_runs_the_subcommand(cli):
    """/term echo on runs /term.echo on, as every family's space form does."""
    # Act
    actual = cli.repl.dispatch_full("/term echo on")

    # Assert
    assert (actual.success, actual.value) == (True, True)
