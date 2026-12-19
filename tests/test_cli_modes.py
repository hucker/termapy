"""cli_modes: the table of command-line modes, each taking only its options, and how a command line is read against it."""

from __future__ import annotations

import argparse
import ast
import contextlib
import io
import itertools
from pathlib import Path

import pytest

from termapy import entry
from termapy.cli_flags import StartupFailure
from termapy.cli_modes import (
    CONFIG_ONLY,
    CONFIG_OR_PORT,
    MODES,
    NO_POSITIONAL,
    TRIGGERS,
    Mode,
    choose_mode,
    given,
    mode_named,
    record_fields,
)

pytestmark = pytest.mark.rule("cli-modes-one-table")

ENTRY_SOURCE = Path(entry.__file__).read_text(encoding="utf-8")

# How a test spells each mode's trigger.  -e reads the rest of the line, so it goes last.
TRIGGER_ARGV: dict[str, list[str]] = {
    "version": ["--version"],
    "info": ["--info"],
    "ports": ["--ports"],
    "watch ports": ["--watch"],
    "watch sessions": ["--watch", "sessions"],
    "usb": ["--usb"],
    "alive": ["--alive"],
    "stop": ["--stop"],
    "validate-profile": ["--validate-profile", "p.json"],
    "serve": ["--serve", "DEMO"],
    "check": ["--check"],
    "proto": ["--proto", "t.pro"],
    "web": ["--web"],
    "mcp": ["--mcp"],
    "exec": ["-e", "/app.ver"],
    "run": ["--run", "s.run"],
    "cli": ["--cli"],
    "vt100": ["--vt100"],
    "session": [],
}

# How a test spells every option that is not a trigger.
OPTION_ARGV: dict[str, list[str]] = {
    "config": ["rig"],
    "settings": ["rig", "9600"],
    "cfg_dir": ["--cfg-dir", "termapy_cfg"],
    "demo": ["--demo"],
    "new": ["--new", "fresh", "COM3"],
    "board": ["--board", "pico"],
    "detach": ["--detach"],
    "listen": ["--listen", "localhost"],
    "yes": ["--yes"],
    "no": ["--no"],
    "no_color": ["--no-color"],
    "output_level": ["--quiet"],
    "term_width": ["--term-width", "40"],
    "wait": ["--wait", "100ms"],
    "json": ["--json"],
    "strict": ["--strict"],
    "mcp_verbose": ["--mcp-verbose"],
}

# How a refusal names each option.
OPTION_NAME: dict[str, str] = {
    "config": "CONFIG|PORT (rig)",
    "settings": "SETTING (9600)",
    "cfg_dir": "--cfg-dir",
    "demo": "--demo",
    "new": "--new",
    "board": "--board",
    "detach": "--detach",
    "listen": "--listen",
    "yes": "--yes",
    "no": "--no",
    "no_color": "--no-color",
    "output_level": "--quiet",
    "term_width": "--term-width",
    "wait": "--wait",
    "json": "--json",
    "strict": "--strict",
    "mcp_verbose": "--mcp-verbose",
}


def _choose(argv: list[str]) -> Mode:
    """Parse ``argv`` and choose its mode, nothing run; a refusal raises StartupFailure."""
    parser = entry.build_parser()
    args = argparse.Namespace()
    with contextlib.redirect_stderr(io.StringIO()):
        parser.parse_intermixed_args(argv, namespace=args)
        return choose_mode(args, parser)


def _refusal(argv: list[str]) -> StartupFailure:
    """The usage error ``argv`` ends in."""
    with pytest.raises(StartupFailure) as failure:
        _choose(argv)
    assert failure.value.code == 2, f"a usage error, exit 2: {failure.value.reason}"
    return failure.value


def _with(option: str, mode: Mode) -> list[str]:
    """``option`` given beside ``mode``'s trigger, the trigger last so -e reads only its command."""
    return [*OPTION_ARGV[option], *TRIGGER_ARGV[mode.name]]


def _takes(mode: Mode) -> set[str]:
    """Every option ``mode`` accepts beside its trigger, positionals included."""
    taken = set(mode.takes) - TRIGGERS
    if mode.positional != NO_POSITIONAL:
        taken.add("config")
    if mode.positional == CONFIG_OR_PORT:
        taken.add("settings")
    return taken


class TestTable:
    """The table names real options, every option has a mode, and every mode a runner."""

    def test_every_option_is_a_trigger_a_positional_or_taken_by_a_mode(self):
        """No option of the parser is outside the table, so none can be accepted and ignored."""
        # Arrange
        parser = entry.build_parser()
        dests = {action.dest for action in parser._actions} - {"help"}
        placed = TRIGGERS | {"config", "settings"} | {dest for mode in MODES for dest in mode.takes}

        # Act
        actual = sorted(dests - placed)

        # Assert
        assert actual == [], "an option no mode takes"

    def test_every_name_in_the_table_is_an_option(self):
        """A row names only dests the parser has."""
        # Arrange
        parser = entry.build_parser()
        dests = {action.dest for action in parser._actions}
        named = {dest for mode in MODES for dest in (*mode.takes, *mode.implies)} | TRIGGERS

        # Act
        actual = sorted(named - dests)

        # Assert
        assert actual == [], "a row names an option the parser does not have"

    def test_every_record_has_a_runner_and_every_runner_a_record(self):
        """entry._run_mode has one branch per record class, and no branch the table lacks."""
        # Arrange
        tree = ast.parse(ENTRY_SOURCE)
        runner = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "_run_mode"
        )
        cases = {
            node.cls.id
            for node in ast.walk(runner)
            if isinstance(node, ast.MatchClass) and isinstance(node.cls, ast.Name)
        }

        # Act / Assert
        assert cases == {mode.record.__name__ for mode in MODES}

    def test_every_record_field_is_an_option(self):
        """A record holds options by their dest names, so its fields are what its mode takes."""
        # Arrange
        parser = entry.build_parser()
        dests = {action.dest for action in parser._actions}

        # Act
        actual = sorted(
            f"{mode.record.__name__}.{field}"
            for mode in MODES
            for field in record_fields(mode.record)
            if field not in dests
        )

        # Assert
        assert actual == [], "a record field that is no option"

    def test_mode_names_are_unique_and_found(self):
        """Each row has its own name, the one mode_named finds it by."""
        # Act
        actual = [mode_named(mode.name) for mode in MODES]

        # Assert
        assert actual == list(MODES), "mode_named returns each row by its name"
        assert len({mode.name for mode in MODES}) == len(MODES), "names are unique"

    def test_every_mode_has_a_test_spelling(self):
        """This file spells every mode, so the exhaustive tests below cover the whole table."""
        # Act / Assert
        assert set(TRIGGER_ARGV) == {mode.name for mode in MODES}


class TestGiven:
    """What the command line gave, by presence, never by truthiness."""

    @pytest.mark.parametrize(
        ("argv", "expected"),
        [
            ([], []),
            (["--stop"], ["stop"]),
            (["--serve"], ["serve"]),
            (["--ports"], ["ports"]),
            (["--watch"], ["watch"]),
            (["-q"], ["output_level"]),
            (["rig"], ["config"]),
            (["rig", "9600"], ["config", "settings"]),
        ],
    )
    def test_given_counts_what_was_typed(self, argv, expected):
        """An option counts when typed, a bare --stop and --serve too, and absent positionals never."""
        # Arrange
        parser = entry.build_parser()
        args = parser.parse_intermixed_args(argv)

        # Act
        actual = given(args, parser)

        # Assert
        assert actual == expected


class TestEachModeTakesOnlyItsOptions:
    """Every option a mode does not take is refused beside it; every one it takes is accepted."""

    @pytest.mark.parametrize(
        ("mode", "option"),
        [
            (mode, option)
            for mode in MODES
            for option in OPTION_ARGV
            if option not in _takes(mode)
            and not (option == "settings" and "config" in _takes(mode))
        ],
        ids=lambda value: value.name if isinstance(value, Mode) else value,
    )
    def test_an_option_the_mode_does_not_take_is_refused(self, mode, option):
        """Beside a mode that never reads it, an option is a usage error that names it."""
        # Act
        failure = _refusal(_with(option, mode))

        # Assert
        assert OPTION_NAME[option] in failure.reason, failure.reason

    @pytest.mark.parametrize(
        "mode",
        [mode for mode in MODES if mode.positional == CONFIG_ONLY],
        ids=lambda mode: mode.name,
    )
    def test_a_mode_that_reads_a_config_takes_no_port_settings(self, mode):
        """A mode whose positional is a config only refuses settings after it."""
        # Act
        failure = _refusal(_with("settings", mode))

        # Assert
        assert "SETTING (9600)" in failure.reason, failure.reason

    @pytest.mark.parametrize(
        ("mode", "option"),
        [(mode, option) for mode in MODES for option in sorted(_takes(mode))],
        ids=lambda value: value.name if isinstance(value, Mode) else value,
    )
    def test_an_option_the_mode_takes_is_accepted(self, mode, option):
        """Beside its mode, a taken option chooses that mode and nothing is refused."""
        # Act
        actual = _choose(_with(option, mode))

        # Assert
        assert actual == mode

    def test_an_option_one_mode_takes_says_which(self):
        """An option only one mode reads names that mode: --listen needs --serve."""
        # Act
        failure = _refusal(["--listen", "localhost"])

        # Assert
        assert failure.reason == "--listen needs --serve"

    def test_a_refusal_names_the_mode_and_the_option(self):
        """Any other refusal says what the mode takes no: --stop takes no --json."""
        # Act
        failure = _refusal(["--json", "--stop"])

        # Assert
        assert failure.reason == "--stop takes no --json"

    def test_new_brings_its_answer(self):
        """--new asks before it overwrites a config, so --yes comes with it, in --mcp too."""
        # Act
        with_new = _choose(["--new", "fresh", "COM3", "--yes", "--mcp"])
        failure = _refusal(["--yes", "--mcp"])

        # Assert
        assert with_new == mode_named("mcp"), "--yes with --new"
        assert failure.reason == "--mcp takes no --yes", "--yes without --new"


class TestOneMode:
    """A command line runs one mode; a second is refused, never dropped."""

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            (first, second)
            for first, second in itertools.combinations(MODES, 2)
            if first.trigger
            and second.trigger
            and first.trigger != second.trigger
            # An implied trigger (--cli beside -e or --run) is no second mode.
            and first.trigger not in second.implies
            and second.trigger not in first.implies
        ],
        ids=lambda mode: mode.name,
    )
    def test_two_modes_are_refused(self, first, second):
        """Any two triggers are a usage error naming both."""
        # Arrange -- -e reads the rest of the line, so it goes last.
        ordered = sorted((first, second), key=lambda mode: mode.name == "exec")
        argv = [*TRIGGER_ARGV[ordered[0].name], *TRIGGER_ARGV[ordered[1].name]]

        # Act
        failure = _refusal(argv)

        # Assert
        assert failure.reason.startswith("use "), failure.reason
        assert failure.reason.endswith(", not both"), failure.reason

    @pytest.mark.parametrize("mode", ["exec", "run"])
    def test_cli_beside_a_mode_that_implies_it_is_that_mode(self, mode):
        """--cli beside -e or --run says what is already true, so it is no second mode."""
        # Act
        actual = _choose(["--cli", *TRIGGER_ARGV[mode]])

        # Assert
        assert actual == mode_named(mode)


class TestOneConfig:
    """A command line names its config one way."""

    @pytest.mark.parametrize(
        ("first", "second"),
        list(itertools.combinations(["config", "demo", "new", "board"], 2)),
    )
    def test_two_config_sources_are_refused(self, first, second):
        """A positional, --demo, --new and --board each name the config; two are a usage error."""
        # Act
        failure = _refusal([*OPTION_ARGV[first], *OPTION_ARGV[second]])

        # Assert
        assert "to name the config, not both" in failure.reason, failure.reason


class TestPositionalSuffix:
    """A positional .pro or .run is read by its suffix."""

    @pytest.mark.parametrize(
        ("argv", "expected"),
        [
            (["x.pro"], "proto"),
            (["s.run"], "session"),
            (["--cli", "s.run"], "run"),
            (["--demo", "--cli", "s.run"], "run"),
            (["s.run", "-e", "/app.ver"], "exec"),
        ],
    )
    def test_the_suffix_chooses(self, argv, expected):
        """A .pro is the protocol script; a .run is the script beside --cli alone, else it finds the config."""
        # Act
        actual = _choose(argv)

        # Assert
        assert actual == mode_named(expected)

    @pytest.mark.parametrize(
        ("argv", "expected"),
        [
            (["x.pro", "--proto", "y.pro"], "use x.pro or --proto, not both"),
            (["s.run", "--run", "t.run"], "use s.run or --run, not both"),
            (["x.pro", "-e", "/app.ver"], "use -e or x.pro, not both"),
            (["--demo", "s.run"], "use s.run or --demo to name the config, not both"),
        ],
    )
    def test_a_suffix_beside_its_own_flag_is_refused(self, argv, expected):
        """Two scripts, or a script beside another mode or config, is a usage error."""
        # Act
        failure = _refusal(argv)

        # Assert
        assert expected in failure.reason, failure.reason


class TestValues:
    """An option that names something takes no empty value, and a width is a positive count."""

    @pytest.mark.parametrize(
        "argv",
        [
            ["rig", "--run", ""],
            ["--cfg-dir", "", "rig"],
            ["--stop", ""],
            ["--board", ""],
            ["--new", "", "COM3"],
            ["--proto", ""],
            ["--validate-profile", ""],
            [""],
            ["DEMO", ""],
            ["--term-width", "0", "rig"],
            ["--term-width", "-1", "rig"],
        ],
    )
    def test_an_empty_name_or_a_bad_width_is_a_usage_error(self, argv):
        """An empty value names nothing: refused where it was once read as no value at all."""
        # Act / Assert
        _refusal(argv)


def _error_callers(source: str) -> set[str]:
    """The functions in ``source`` that call ``<something>.error(...)``."""
    callers = set()
    for function in ast.walk(ast.parse(source)):
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for node in ast.walk(function):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "error"
            ):
                callers.add(function.name)
    return callers


# The only refusals entry.py words itself: a value's (-e's command, a port's
# settings) and argparse's own.  A combination is the table's to refuse.
ALLOWED_ERROR_CALLERS = {"__call__", "error", "_resolve_port_positional"}


def test_entry_refuses_no_combination_itself():
    """entry.py calls parser.error only to judge a value, never a combination, which cli_modes words."""
    # Act
    actual = _error_callers(ENTRY_SOURCE)

    # Assert
    assert actual <= ALLOWED_ERROR_CALLERS, (
        f"{sorted(actual - ALLOWED_ERROR_CALLERS)} refuse a combination by hand; "
        "declare it in cli_modes.MODES"
    )


def test_the_guard_sees_a_refusal_written_by_hand():
    """Probe: a parser.error added to _main is found, so the guard is not vacuous."""
    # Arrange
    probe = (
        ENTRY_SOURCE + "\n\ndef _main(args):\n    parser.error('--a cannot be combined with --b')\n"
    )

    # Act
    actual = _error_callers(probe) - ALLOWED_ERROR_CALLERS

    # Assert
    assert actual == {"_main"}


def _namespace_takers(source: str) -> set[str]:
    """The functions in ``source`` with a parameter annotated as an argparse namespace."""
    takers = set()
    for function in ast.walk(ast.parse(source)):
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        params = [*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs]
        for param in params:
            if param.annotation is not None and "argparse.Namespace" in ast.unparse(
                param.annotation
            ):
                takers.add(function.name)
    return takers


# The command line's edge: argparse's own action (-e's), the parser and the
# table read the parsed namespace, and so does the one answer given before any
# mode exists.
NAMESPACE_EDGE = {
    "entry.py": {
        "__call__",
        "_main",
        "_flag_confirm",
        "_resolve_port_positional",
        "_prepare_config",
        "_run_mode",
    },
    "cli_modes.py": {"given", "_flag_name", "_names", "choose_mode", "values_for"},
    "cli_flags.py": {"answer_startup_failure"},
}


def test_only_the_edge_sees_the_parsed_namespace():
    """A runner is given its mode's record; only the parser's edge takes an argparse namespace."""
    # Arrange
    package = Path(entry.__file__).parent
    found = {}
    for path in sorted(package.rglob("*.py")):
        if "vendor" in path.parts:
            continue
        takers = _namespace_takers(path.read_text(encoding="utf-8"))
        if takers:
            found[path.relative_to(package).as_posix()] = takers

    # Act
    actual = {
        name: sorted(takers - NAMESPACE_EDGE.get(name, set()))
        for name, takers in found.items()
        if takers - NAMESPACE_EDGE.get(name, set())
    }

    # Assert
    assert actual == {}, "these take the parsed namespace; give them their mode's record"


def test_the_namespace_guard_sees_a_runner_that_takes_it():
    """Probe: a runner annotated with the namespace is found, so the guard is not vacuous."""
    # Arrange
    probe = "import argparse\n\ndef run_ports(args: argparse.Namespace) -> None:\n    pass\n"

    # Act
    actual = _namespace_takers(probe)

    # Assert
    assert actual == {"run_ports"}
