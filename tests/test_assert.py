"""Tests for /assert, /assert.soft, /assert.results and /assert.reset.

The comparison is pure (``scripting.check``, ``json_path``, ``check_value``)
and is pinned by tables; the commands run on the DEMO rig (``cli`` in
conftest), interactively and from .run files.
"""

from __future__ import annotations

import json

import pytest

from termapy.scripting import ASSERT_OPS, check, check_value, json_path, read_number
from termapy.variables import set_context_var, set_user_var

# A captured --json envelope, as $(R) <- /cmd --json keeps it.
_ENVELOPE = json.dumps(
    {
        "cmd": "/some_command",
        "success": True,
        "error": "",
        "value": 4.98,
        "data": {"voltage": 4.98, "mode": "run", "cells": [3.31, 3.29], "fault": None},
        "output_lines": [],
        "elapsed_s": 0.4,
    }
)


# ── scripting: numbers, paths, comparisons ──────────────────────────────────


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("115200", 115200),
        ("-5", -5),
        ("4.98", 4.98),
        (".5", 0.5),
        ("1e3", 1000.0),
        ("0x1C200", 115200),
        ("2580h", 9600),
        ("fast", None),
        ("", None),
        ("1.4.2", None),
    ],
)
def test_read_number(text, expected):
    """A check reads decimal, fractions, exponents and 0x/Nh hex, and nothing else, as a number."""
    actual = read_number(text)

    assert (actual, type(actual)) == (expected, type(expected))


@pytest.mark.parametrize(
    ("actual", "op", "expected", "reason"),
    [
        # A JSON number compares as a number, written in decimal or hex.
        (4.98, "<", "5", None),
        (5.2, "<", "5", "got 5.2"),
        (115200, "==", "115200", None),
        (115200, "==", "0x1C200", None),
        (115200, "!=", "9600", None),
        (115200, ">=", "115200", None),
        (9600, ">", "9600", "got 9600"),
        # A type the value cannot be read in fails == and != alike.
        (115200, "==", "true", "got 115200, not a boolean"),
        (115200, "!=", "fast", "got 115200, not text"),
        # A JSON boolean takes the boolean words.
        (True, "==", "true", None),
        (False, "==", "off", None),
        (True, "==", "false", "got true"),
        (True, "==", "5", "got true, not a number"),
        (True, "<", "5", "got true, not a number"),
        # null is null.
        (None, "==", "null", None),
        (None, "==", "0", "got null, not a number"),
        # A JSON string is text, quoted or not.
        ("run", "==", "run", None),
        ("run", "==", '"run"', None),
        ("run", "!=", "idle", None),
        ("run", "<", "5", 'got "run", not a number'),
        ("run", "matches", "^ru", None),
        ("idle", "matches", "^ru", 'got "idle"'),
        ("rock and roll", "matches", '"k and r"', None),
        # contains: a list's equal item, an object's key, a substring.
        ([10, 23, 47], "contains", "47", None),
        ([10, 23, 47], "contains", "5", "got [10, 23, 47]"),
        (["a b", "c"], "contains", '"a b"', None),
        ({"voltage": 4.98}, "contains", "voltage", None),
        ({"voltage": 4.98}, "contains", "current", 'got {"voltage": 4.98}'),
        (4.98, "contains", "4", "got 4.98, not text, a list or an object"),
        (4.98, "matches", "4", "got 4.98, not text"),
        # A list or object compares whole with the JSON written.
        ([1, 2], "==", "[1, 2]", None),
        ([1, 2], "==", "fast", "got [1, 2], not text"),
    ],
)
def test_a_json_value_compares_in_its_own_type(actual, op, expected, reason):
    """One table row per operator and JSON type: the reason a check gives, or None for a pass."""
    assert check(actual, op, expected, from_json=True) == reason


@pytest.mark.parametrize(
    ("actual", "op", "expected", "reason"),
    [
        ("115200", "==", "115200", None),
        ("0x2580", "==", "9600", None),
        ("on", "==", "true", None),
        ("off", "!=", "true", None),
        ("abc", "==", "abc", None),
        ("abc", "==", "abd", 'got "abc"'),
        ("run", "==", '"run"', None),
        ("v1.4.2", "contains", "1.4", None),
        ("v1.4.2", "matches", r"^v\d", None),
        ("9600", ">", "4800", None),
        ("fast", ">", "4800", 'got "fast", not a number'),
    ],
)
def test_a_variables_text_reads_as_the_value_is_written(actual, op, expected, reason):
    """Text compares as numbers when both sides are numbers, as booleans when both are boolean words, else exactly."""
    assert check(actual, op, expected, from_json=False) == reason


@pytest.mark.parametrize(
    ("op", "expected", "message"),
    [
        ("<", "fast", "Invalid number: fast"),
        ("matches", "([", "Invalid regex: "),
        ("is", "5", "Unknown operator: is"),
    ],
)
def test_a_value_the_operator_cannot_take_is_an_error(op, expected, message):
    """A value that is no number for an ordering, or no regex for matches, raises instead of failing the check."""
    with pytest.raises(ValueError, match="^" + message.replace("(", r"\(").replace("[", r"\[")):
        check(4.98, op, expected, from_json=True)


def test_a_path_reads_fields_and_zero_based_positions():
    """data.cells.1 is the field data, its field cells, that list's second item."""
    value = {"data": {"cells": [3.31, 3.29]}}

    actual = json_path(value, "R", ["data", "cells", "1"])

    assert actual == 3.29


@pytest.mark.parametrize(
    ("keys", "message"),
    [
        (["data", "volts"], "no field volts"),
        (["data", "cells", "3"], "no item 3 (the list has 2, 0 to 1)"),
        (["data", "one", "1"], "no item 1 (the list has 1, item 0)"),
        (["data", "none", "0"], "no item 0 (R.data.none is an empty list)"),
        (["data", "cells", "first"], "R.data.cells is a list: use a position, 0 to 1"),
        (["data", "voltage", "x"], "R.data.voltage is 4.98, not an object or a list"),
    ],
)
def test_a_path_that_leads_nowhere_says_where_it_stopped(keys, message):
    """Each way a path misses names the field, the position or the value it stopped at."""
    value = {"data": {"voltage": 4.98, "cells": [3.31, 3.29], "one": [1], "none": []}}

    with pytest.raises(LookupError) as raised:
        json_path(value, "R", keys)

    assert str(raised.value) == message


def test_text_that_is_json_is_read_as_json():
    """A captured envelope decodes, so a path goes into it; text that is no object or list stays text."""
    assert check_value(_ENVELOPE, "R", ["data", "mode"]) == ("run", True)
    assert check_value("115200", "B", []) == ("115200", False)


def test_a_path_on_a_value_says_it_is_not_json():
    """B.rate on a plain value fails: a path only decodes JSON."""
    with pytest.raises(LookupError, match="^B is a value, not JSON$"):
        check_value("115200", "B", ["rate"])


# ── One comparison per line ─────────────────────────────────────────────────


@pytest.mark.rule("assert-one-comparison")
class TestOneComparison:
    """A check is one comparison from a closed operator table; a second operator in the value is refused."""

    def test_the_operator_table_is_closed(self):
        """The operators are exactly these eight; a new one is a decision, not an edit."""
        expected = ("==", "!=", "<", "<=", ">", ">=", "matches", "contains")

        assert ASSERT_OPS == expected

    @pytest.mark.parametrize(
        ("line", "operator"),
        [
            ("/assert R.value == 1 and R.success == true", "=="),
            ("/assert R.value > 1 < 5", "<"),
            ("/assert R.data.mode == run or R.data.mode != idle", "!="),
            ("/assert R.data.mode == run or R.data.mode contains id", "contains"),
        ],
    )
    def test_a_second_operator_is_refused(self, cli, line, operator):
        """An operator in an unquoted value starts a second comparison: the line fails and no check is recorded."""
        # Arrange
        set_user_var(cli.repl.ctx, "R", _ENVELOPE)
        expected = f'One comparison per check: "{operator}" starts another (quote text that has it)'

        # Act
        result = cli.repl.dispatch_full(line)

        # Assert
        assert result.error == expected
        assert cli.repl.dispatch_full("/assert.results").value == 0, "nothing was recorded"

    @pytest.mark.parametrize(
        "line",
        [
            "/assert V == not ready",
            "/assert V contains not",
            "/assert.soft V matches ^not r",
        ],
    )
    def test_and_or_not_are_text(self, cli, line):
        """and, or and not join nothing: they are text in a value, as device replies hold them."""
        set_user_var(cli.repl.ctx, "V", "not ready")

        result = cli.repl.dispatch_full(line)

        assert result.value is True, result.error

    def test_arithmetic_is_text_too(self, cli):
        """4 + 1 is not computed: it is compared as the text it is, and the check misses."""
        set_user_var(cli.repl.ctx, "B", "5")

        result = cli.repl.dispatch_full("/assert B == 4 + 1")

        assert result.error == 'Assert failed: B == 4 + 1: got "5"'

    def test_quoted_text_may_hold_an_operator(self, cli):
        """Quoted, "a == b" is one value."""
        set_user_var(cli.repl.ctx, "V", "a == b")

        result = cli.repl.dispatch_full('/assert V == "a == b"')

        assert result.value is True, result.error

    def test_an_unknown_operator_offers_the_near_one(self, cli):
        """=! is no operator; the error offers != and ==."""
        set_user_var(cli.repl.ctx, "B", "115200")

        result = cli.repl.dispatch_full("/assert B =! 1")

        assert result.error == "Unknown operator: =! -- did you mean !=, ==?"


# ── The commands, typed ─────────────────────────────────────────────────────


class TestAssert:
    """/assert prints PASS on a pass and fails the line on a miss."""

    def test_a_captured_value_passes(self, cli, capsys):
        """$(B) <- /port.baud_rate keeps 115200; /assert B == 115200 passes and says so."""
        # Arrange
        cli.repl.dispatch_full("$(B) <- /port.baud_rate")

        # Act
        result = cli.repl.dispatch_full("/assert B == 115200")

        # Assert
        assert result.value is True, result.error
        assert "PASS  B == 115200" in capsys.readouterr().out

    def test_a_captured_envelope_reads_by_path(self, cli, capsys):
        """$(R) <- /port.baud_rate --json keeps the envelope; its fields read by name."""
        # Arrange
        cli.repl.dispatch_full("$(R) <- /port.baud_rate --json")

        # Act
        results = [
            cli.repl.dispatch_full("/assert R.success == true"),
            cli.repl.dispatch_full("/assert R.value >= 9600 msg=Baud at least 9600"),
            cli.repl.dispatch_full("/assert R.data.custom == false"),
        ]
        out = capsys.readouterr().out

        # Assert
        assert [result.value for result in results] == [True, True, True], out
        assert "PASS  Baud at least 9600" in out, "msg= names the check"

    def test_list_positions_count_from_zero(self, cli, capsys):
        """R.data.cells.1 is the second cell."""
        set_user_var(cli.repl.ctx, "R", _ENVELOPE)

        result = cli.repl.dispatch_full("/assert R.data.cells.1 > 3.2 msg=Cell 1 charged")

        assert result.value is True, result.error
        assert "PASS  Cell 1 charged" in capsys.readouterr().out

    def test_a_miss_fails_with_the_check_and_what_it_got(self, cli):
        """A miss is a failure naming the check, then what was found."""
        set_user_var(cli.repl.ctx, "R", _ENVELOPE)

        result = cli.repl.dispatch_full("/assert R.data.cells.0 > 3.4 msg=Cell 0 full")

        assert (result.success, result.error) == (False, "Assert failed: Cell 0 full: got 3.31")

    def test_a_missing_field_fails_the_check(self, cli):
        """R.data.volts names no field: the check fails and says so."""
        set_user_var(cli.repl.ctx, "R", _ENVELOPE)

        result = cli.repl.dispatch_full("/assert R.data.volts < 5")

        assert result.error == "Assert failed: R.data.volts < 5: no field volts"

    def test_a_value_in_the_value_is_expanded(self, cli, capsys):
        """$(LIMIT) on the right and in msg= is the variable's value."""
        # Arrange
        set_user_var(cli.repl.ctx, "R", _ENVELOPE)
        set_user_var(cli.repl.ctx, "LIMIT", "5")

        # Act
        result = cli.repl.dispatch_full("/assert R.data.voltage <= $(LIMIT) msg=Under $(LIMIT) V")

        # Assert
        assert result.value is True, result.error
        assert "PASS  Under 5 V" in capsys.readouterr().out

    def test_a_built_in_dotted_name_reads_whole(self, cli):
        """PORT.STATE is one variable, not PORT with a path, though CFG is a variable too."""
        # Arrange -- the session's variables, as startup registers them; the rig skips startup
        cli._register_vars()

        # Act
        results = [
            cli.repl.dispatch_full("/assert PORT.STATE == connected"),
            cli.repl.dispatch_full("/assert CFG.BAUD_RATE == 115200"),
        ]

        # Assert
        assert [result.value for result in results] == [True, True], [
            result.error for result in results
        ]

    def test_the_name_may_be_written_wrapped(self, cli):
        """$(R).data.mode reads as R.data.mode."""
        set_user_var(cli.repl.ctx, "R", _ENVELOPE)

        result = cli.repl.dispatch_full("/assert $(R).data.mode == run")

        assert result.value is True, result.error

    def test_a_dot_after_a_built_in_is_an_unknown_name(self, cli):
        """/assert CFG.NOPE fails as an unknown name, not a path into $(CFG); CFG alone still checks."""
        # Arrange -- $(CFG) as a session has it (TerminalHost registers it at start)
        set_context_var("CFG", lambda: "rig")

        # Act
        result = cli.repl.dispatch_full("/assert CFG.NOPE == 1")
        whole = cli.repl.dispatch_full("/assert CFG == rig")

        # Assert
        assert result.error == "Unknown variable: CFG.NOPE"
        assert whole.success is True, whole.error
        assert cli.repl.dispatch_full("/assert.results").value == 0, (
            "only the whole name was a check"
        )

    def test_an_unknown_variable_offers_the_near_one(self, cli):
        """A typo in the name fails as an unknown variable with its likely meaning; nothing is recorded."""
        # Arrange
        set_user_var(cli.repl.ctx, "RESULT", _ENVELOPE)

        # Act
        result = cli.repl.dispatch_full("/assert RESULTS.success == true")

        # Assert
        assert result.error == "Unknown variable: RESULTS -- did you mean RESULT?"
        assert cli.repl.dispatch_full("/assert.results").value == 0, "nothing was recorded"

    @pytest.mark.parametrize(
        ("line", "expected"),
        [
            (
                "/assert 1 == 1",
                "Invalid variable name: 1 (the left side names a variable: "
                "$(X) <- /cmd, then /assert X == 1)",
            ),
            (
                '/assert "run" == run',
                'Invalid variable name: "run" (the left side names a variable: '
                "$(X) <- /cmd, then /assert X == run)",
            ),
            (
                "/assert.soft 4.98 < 5",
                "Invalid variable name: 4.98 (the left side names a variable: "
                "$(X) <- /cmd, then /assert.soft X < 5)",
            ),
        ],
    )
    def test_a_value_on_the_left_is_no_variable_name(self, cli, line, expected):
        """A literal where the name goes fails as an invalid name, with how to check it, and is not recorded."""
        # Act
        result = cli.repl.dispatch_full(line)

        # Assert
        assert result.error == expected
        assert cli.repl.dispatch_full("/assert.results").value == 0, "nothing was recorded"

    def test_an_unknown_variable_in_the_value_is_refused(self, cli):
        """$(NOPE) in the value names nothing: the line fails instead of comparing the literal text."""
        set_user_var(cli.repl.ctx, "B", "115200")

        result = cli.repl.dispatch_full("/assert B == $(NOPE)")

        assert result.error == "Unknown variable: $(NOPE)"

    def test_too_few_words_is_a_usage_error(self, cli):
        """/assert B == has no value: the usage line answers."""
        set_user_var(cli.repl.ctx, "B", "115200")

        result = cli.repl.dispatch_full("/assert B ==")

        assert result.error == "Usage: /assert <name> <op> <value> {msg=<text>}"


class TestSoftAndResults:
    """/assert.soft fails the line on a miss and goes on; /assert.results reports every check."""

    def test_a_soft_miss_fails_the_line_with_false(self, cli):
        """A soft miss fails its line as a hard one does, answering false: anything that fails, fails."""
        set_user_var(cli.repl.ctx, "R", _ENVELOPE)

        result = cli.repl.dispatch_full("/assert.soft R.data.cells.0 > 3.4 msg=Cell 0 full")

        actual = (result.success, result.value, result.error)
        assert actual == (False, False, "Assert failed: Cell 0 full: got 3.31")

    def test_results_pass_when_every_check_passed(self, cli, capsys):
        """Two passes: PASS 2/2, value 0."""
        # Arrange
        set_user_var(cli.repl.ctx, "R", _ENVELOPE)
        cli.repl.dispatch_full("/assert R.success == true")
        cli.repl.dispatch_full("/assert.soft R.data.mode matches ^run")

        # Act
        result = cli.repl.dispatch_full("/assert.results")

        # Assert
        assert (result.success, result.value) == (True, 0)
        assert "PASS  2/2  All tests pass" in capsys.readouterr().out

    def test_results_fail_listing_each_failed_check(self, cli):
        """A soft miss and a hard one: FAIL 1/3, each failed check on its own line."""
        # Arrange
        set_user_var(cli.repl.ctx, "R", _ENVELOPE)
        cli.repl.dispatch_full("/assert R.success == true")
        cli.repl.dispatch_full("/assert.soft R.data.cells.0 > 3.4 msg=Cell 0 full")
        cli.repl.dispatch_full("/assert R.data.volts < 5")
        expected = "\n".join(
            [
                "FAIL  1/3  2 tests fail",
                "  FAIL  Cell 0 full: got 3.31",
                "  FAIL  R.data.volts < 5: no field volts",
            ]
        )

        # Act
        result = cli.repl.dispatch_full("/assert.results")

        # Assert
        assert (result.success, result.value, result.error) == (False, 2, expected)

    def test_results_json_carries_every_check(self, cli, capsys):
        """--json: value the failed count, data the counts and every check in order, null where a fact is absent."""
        # Arrange
        set_user_var(cli.repl.ctx, "R", _ENVELOPE)
        cli.repl.dispatch_full("/assert R.success == true")
        cli.repl.dispatch_full("/assert.soft R.data.cells.0 > 3.4 msg=Cell 0 full")
        capsys.readouterr()
        expected = {
            "passed": 1,
            "failed": 1,
            "total": 2,
            "checks": [
                {
                    "passed": True,
                    "msg": None,
                    "check": "R.success == true",
                    "actual": True,
                    "reason": None,
                },
                {
                    "passed": False,
                    "msg": "Cell 0 full",
                    "check": "R.data.cells.0 > 3.4",
                    "actual": 3.31,
                    "reason": "got 3.31",
                },
            ],
        }

        # Act
        cli.repl.dispatch_full("/assert.results --json")
        envelope = json.loads(capsys.readouterr().out.strip())

        # Assert
        assert (envelope["success"], envelope["value"], envelope["data"]) == (False, 1, expected)

    def test_results_json_lists_the_passes_when_all_pass(self, cli, capsys):
        """--json with every check passing: success, value 0, and both checks listed as passed."""
        # Arrange
        set_user_var(cli.repl.ctx, "B", "115200")
        cli.repl.dispatch_full("/assert B == 115200 msg=Baud")
        cli.repl.dispatch_full("/assert.soft B > 9600")
        capsys.readouterr()
        expected = [
            {
                "passed": True,
                "msg": "Baud",
                "check": "B == 115200",
                "actual": "115200",
                "reason": None,
            },
            {"passed": True, "msg": None, "check": "B > 9600", "actual": "115200", "reason": None},
        ]

        # Act
        cli.repl.dispatch_full("/assert.results --json")
        envelope = json.loads(capsys.readouterr().out.strip())

        # Assert
        assert (envelope["success"], envelope["value"]) == (True, 0)
        assert envelope["data"]["checks"] == expected

    def test_results_json_with_no_checks_lists_none(self, cli, capsys):
        """--json with no checks run: zero counts and an empty list."""
        # Act
        cli.repl.dispatch_full("/assert.results --json")
        envelope = json.loads(capsys.readouterr().out.strip())

        # Assert
        expected = {"passed": 0, "failed": 0, "total": 0, "checks": []}
        assert (envelope["success"], envelope["data"]) == (True, expected)

    @pytest.mark.parametrize(
        ("comparison", "actual", "reason"),
        [
            ("R.data.cells.0 > 3.4", 3.31, "got 3.31"),
            ("R.success == true", True, None),
            ("R.data.mode == run", "run", None),
            ("R.data.cells contains 3.31", [3.31, 3.29], None),
            ("B > 9600", "115200", None),
            ("R.data.speed == 1", None, "no field speed"),
        ],
        ids=["json-number", "json-bool", "json-text", "json-list", "variable-text", "nowhere"],
    )
    def test_results_json_records_what_each_check_read(
        self, cli, capsys, comparison, actual, reason
    ):
        """Each check's actual is what it read: JSON in its own type, a variable's text as text, null when the path led nowhere."""
        # Arrange
        set_user_var(cli.repl.ctx, "R", _ENVELOPE)
        set_user_var(cli.repl.ctx, "B", "115200")
        cli.repl.dispatch_full(f"/assert.soft {comparison}")
        capsys.readouterr()
        expected = {
            "passed": reason is None,
            "msg": None,
            "check": comparison,
            "actual": actual,
            "reason": reason,
        }

        # Act
        cli.repl.dispatch_full("/assert.results --json")
        envelope = json.loads(capsys.readouterr().out.strip())

        # Assert
        assert envelope["data"]["checks"] == [expected]

    def test_results_with_no_checks_says_so(self, cli, capsys):
        """No checks: one line, success, value 0."""
        result = cli.repl.dispatch_full("/assert.results")

        assert (result.success, result.value) == (True, 0)
        assert "No checks run." in capsys.readouterr().out

    def test_reset_clears_the_checks_twice_over(self, cli, capsys):
        """The first reset clears the two checks; the second has none and says so."""
        # Arrange
        set_user_var(cli.repl.ctx, "B", "115200")
        cli.repl.dispatch_full("/assert B == 115200")
        cli.repl.dispatch_full("/assert.soft B == 9600")

        # Act
        first = cli.repl.dispatch_full("/assert.reset")
        second = cli.repl.dispatch_full("/assert.reset")
        out = capsys.readouterr().out

        # Assert
        assert (first.value, second.value) == (2, 0)
        assert "Cleared 2 checks." in out
        assert "No checks to clear." in out

    @pytest.mark.rule("config-load-deterministic")
    def test_a_config_load_clears_the_checks(self, cli):
        """After /cfg.load no check from before it is reported."""
        # Arrange
        set_user_var(cli.repl.ctx, "B", "115200")
        cli.repl.dispatch_full("/assert.soft B == 9600")

        # Act
        cli.repl.dispatch_full(f"/cfg.load {cli.config_path}")
        result = cli.repl.dispatch_full("/assert.results")

        # Assert
        assert (result.success, result.value) == (True, 0)


# ── In a .run script ────────────────────────────────────────────────────────


def _script(tmp_path, name: str, *lines: str):
    """A .run file named ``name`` holding ``lines``."""
    path = tmp_path / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


class TestInAScript:
    """A hard miss stops the script; soft misses run on and fail the summary."""

    def test_a_hard_miss_stops_the_script(self, cli, tmp_path, capsys):
        """The line after a missed /assert never runs."""
        # Arrange
        script = _script(
            tmp_path,
            "check.run",
            "$(B) <- /port.baud_rate",
            "/assert B == 9600",
            "/print reached-the-end",
        )

        # Act
        cli.repl.dispatch_full(f"/run {script}")
        out = capsys.readouterr().out

        # Assert
        assert "Assert failed: B == 9600: got " in out
        assert "reached-the-end" not in out, "a missed /assert stops the script"

    def test_a_line_that_is_no_check_stops_the_script_too(self, cli, tmp_path, capsys):
        """A hard /assert with a usage error stops the script: the guard never ran."""
        # Arrange
        script = _script(tmp_path, "check.run", "/assert B ==", "/print reached-the-end")

        # Act
        cli.repl.dispatch_full(f"/run {script}")
        out = capsys.readouterr().out

        # Assert
        assert "Usage: /assert" in out
        assert "reached-the-end" not in out, "a malformed /assert stops the script"

    def test_soft_misses_run_on_and_fail_the_summary(self, cli, tmp_path, capsys):
        """Two soft misses: every line runs, and /assert.results fails with both."""
        # Arrange
        script = _script(
            tmp_path,
            "check.run",
            "$(B) <- /port.baud_rate",
            "/assert.soft B == 9600 msg=Slow baud",
            "/assert.soft B > 200000 msg=Fast baud",
            "/assert B == 115200",
            "/assert.results",
            "/print reached-the-end",
        )

        # Act
        cli.repl.dispatch_full(f"/run {script}")
        out = capsys.readouterr().out

        # Assert
        assert "FAIL  1/3  2 tests fail" in out
        assert "reached-the-end" in out, "soft misses never stop the script"

    def test_a_script_starts_with_no_checks(self, cli, tmp_path, capsys):
        """Checks typed before a script are not in its summary."""
        # Arrange
        set_user_var(cli.repl.ctx, "B", "115200")
        cli.repl.dispatch_full("/assert.soft B == 9600")
        script = _script(tmp_path, "check.run", "/assert B == 115200", "/assert.results")

        # Act
        cli.repl.dispatch_full(f"/run {script}")

        # Assert
        assert "PASS  1/1  All tests pass" in capsys.readouterr().out

    def test_a_nested_script_counts_toward_the_outer_summary(self, cli, tmp_path, capsys):
        """A /run inside a script does not start the count over: its miss is in the outer summary."""
        # Arrange
        set_user_var(cli.repl.ctx, "B", "115200")
        inner = _script(tmp_path, "inner.run", "/assert.soft B == 9600 msg=Inner check")
        outer = _script(
            tmp_path, "outer.run", "/assert B == 115200", f"/run {inner}", "/assert.results"
        )

        # Act
        cli.repl.dispatch_full(f"/run {outer}")
        out = capsys.readouterr().out

        # Assert
        assert "FAIL  1/2  1 test fails" in out
        assert "FAIL  Inner check: got " in out
