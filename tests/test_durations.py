"""A time always says its unit: in the key's name beside a number, or in the text (decision 2026-12-20).

A key that holds a time names its unit (``cmd_delay_ms``, ``timeout_ms``),
so a number in it is in that unit, and text in it is a duration with its
own unit (``"2s"``), read by the one parser.  A command line is text, so a
time typed there always carries its unit (``/port.break 100ms``).  Before
this, ``.pro`` keys named no unit and read a bare number as milliseconds,
config keys refused ``"2s"``, and ``/port.break`` read its number as
milliseconds with no unit anywhere on the line.

The behavior tests here use names the code had before the change, so they
run against it; the new readers are tested in ``test_scripting.py``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from termapy.config import check_cfg_value, prepare_cfg_folder
from termapy.defaults import CFG_KEYS, cfg_seconds
from termapy.migration import PRO_TIME_KEYS_RENAMED
from termapy.profile import validate_profile
from termapy.profile.loader import SCHEMA_PATH
from termapy.protocol.core import parse_proto_script, parse_toml_script
from termapy.scripting import name_unit, parse_duration

pytestmark = pytest.mark.rule("time-names-its-unit")


# ── The parser: minutes to weeks ─────────────────────────────────────────────


class TestParserUnits:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [("2m", 120.0), ("1.5h", 5400.0), ("2d", 172800.0), ("1w", 604800.0)],
    )
    def test_minutes_to_weeks_parse(self, text: str, expected: float) -> None:
        """m, h, d and w are units, the ones format_duration prints and the week."""
        # Act
        actual = parse_duration(text)

        # Assert
        assert actual == expected, f"{text} in seconds"

    def test_a_month_is_no_unit(self) -> None:
        """A month varies in length, so the week is the largest unit: 1mo is refused."""
        with pytest.raises(ValueError, match="Use a unit: us, ms, s, m, h, d or w"):
            parse_duration("1mo")

    def test_a_number_alone_names_the_units(self) -> None:
        """A bare number is refused with the units it could have."""
        with pytest.raises(ValueError, match=r"Invalid duration: '250'\. Use a unit"):
            parse_duration("250")


# ── Config keys: a number of the name's unit, or text with its own ───────────


class TestConfigKeys:
    def test_text_with_a_unit_is_a_time(self) -> None:
        """default_response_timeout_ms: "2s" is a valid time, not a type error."""
        # Act
        finding = check_cfg_value("default_response_timeout_ms", "2s")

        # Assert
        assert finding is None, f"2s is a time: {finding}"

    def test_a_number_is_in_the_names_unit(self) -> None:
        """cmd_delay_ms: 50 stays valid: the name says ms."""
        assert check_cfg_value("cmd_delay_ms", 50) is None, "a number of ms"

    def test_text_without_a_unit_is_named(self) -> None:
        """cmd_delay_ms: "50" is refused: text says its unit, so the fix is 50 or "50ms"."""
        # Act
        finding = check_cfg_value("cmd_delay_ms", "50")

        # Assert
        assert finding is not None, "text with no unit is no time"
        assert finding.reason == 'text needs its own unit: write 50 or "50ms"', finding.reason

    def test_the_minimum_is_in_the_names_unit(self) -> None:
        """proto_frame_gap_ms must be at least 1 ms, written in any unit: 500us is under it."""
        # Act
        finding = check_cfg_value("proto_frame_gap_ms", "500us")

        # Assert
        assert finding is not None, "half a millisecond is under the minimum"
        assert finding.reason == "must be at least 1ms", finding.reason

    def test_cfg_keeps_a_time_as_typed(self, cli) -> None:
        """/cfg cmd_delay_ms 1.5m holds the text, and /cfg cmd_delay_ms 50 the number."""
        # Act
        with_unit = cli.repl.dispatch_full("/cfg cmd_delay_ms 1.5m")
        held_text = cli.cfg["cmd_delay_ms"]
        plain = cli.repl.dispatch_full("/cfg cmd_delay_ms 50")
        held_number = cli.cfg["cmd_delay_ms"]

        # Assert
        assert with_unit.success is True, with_unit.error
        assert plain.success is True, plain.error
        assert (held_text, held_number) == ("1.5m", 50), "each as typed: text, then a number"

    def test_cfg_refuses_text_with_no_unit_it_cannot_read(self, cli) -> None:
        """/cfg cmd_delay_ms 50x fails and names the key; the value does not change."""
        # Arrange
        before = cli.cfg["cmd_delay_ms"]

        # Act
        result = cli.repl.dispatch_full("/cfg cmd_delay_ms 50x")

        # Assert
        assert result.success is False, "50x is no time"
        assert "Invalid cmd_delay_ms: 50x" in result.error, result.error
        assert cli.cfg["cmd_delay_ms"] == before, "a refused value leaves the key"


# ── .pro files: the time keys name their unit ───────────────────────────────


class TestProKeys:
    def test_flat_time_keys_name_their_unit(self) -> None:
        """@timeout_ms, timeout_ms:, delay_ms: and flush_ms: take ms, or a time with its unit."""
        # Arrange
        text = (
            "@timeout_ms 2s\n@frame_gap_ms 20\n"
            'send: "AT\\r"\ntimeout_ms: 1.5s\nexpect: "OK"\ndelay_ms: 10\nflush_ms: 0.1s\n'
        )

        # Act
        settings, steps = parse_proto_script(text)

        # Assert
        actual = (
            settings["timeout_ms"],
            settings["frame_gap_ms"],
            [s.timeout_ms for s in steps[1:]],
        )
        assert actual == (2000, 20, [1500, 10, 100]), "each time in whole ms"

    @pytest.mark.parametrize(
        ("line", "new"),
        [
            ("@timeout 500", "timeout_ms"),
            ("@frame_gap 20ms", "frame_gap_ms"),
            ("delay: 10", "delay_ms"),
        ],
    )
    def test_a_flat_key_by_its_old_name_names_the_new_one(self, line: str, new: str) -> None:
        """A time key without its unit is refused, naming its new name, never read in ms."""
        with pytest.raises(ValueError, match=rf"Line 1: renamed key: \w+ \(now {new}\)"):
            parse_proto_script(line + "\n")

    def test_toml_time_keys_name_their_unit(self) -> None:
        """TOML timeout_ms and frame_gap_ms, top and per test, take ms or text with its unit."""
        # Arrange
        text = (
            'timeout_ms = "2s"\nframe_gap_ms = 20\n'
            '[[test]]\nsend = "01"\nexpect = "01"\n'
            '[[test]]\nsend = "02"\nexpect = "02"\ntimeout_ms = 300\n'
        )

        # Act
        script = parse_toml_script(text)

        # Assert
        actual = (script.timeout_ms, script.frame_gap_ms, [t.timeout_ms for t in script.tests])
        assert actual == (2000, 20, [2000, 300]), "each time in whole ms"

    def test_a_toml_key_by_its_old_name_names_the_new_one(self) -> None:
        """TOML frame_gap = "20ms" is refused with its new name."""
        text = 'frame_gap = "20ms"\n[[test]]\nsend = "01"\nexpect = "01"\n'
        with pytest.raises(ValueError, match=r"Renamed key: frame_gap \(now frame_gap_ms\)"):
            parse_toml_script(text)

    def test_text_with_no_unit_is_refused(self) -> None:
        """TOML timeout_ms = "500" is text, so it needs its unit."""
        text = 'timeout_ms = "500"\n[[test]]\nsend = "01"\nexpect = "01"\n'
        with pytest.raises(ValueError, match="timeout_ms: Invalid duration: '500'"):
            parse_toml_script(text)

    def test_a_load_renames_the_old_keys_in_a_configs_pro_files(self, tmp_path: Path) -> None:
        """Every .pro file in the config's proto/ gets the new key names, values as written, and a second load changes nothing."""
        # Arrange
        folder = tmp_path / "bench"
        proto = folder / "proto"
        proto.mkdir(parents=True)
        flat = proto / "flat.pro"
        flat.write_text(
            '# timeout: a comment stays\n@timeout 500\n@frame_gap 20ms\nsend: "AT"\n'
            'Timeout: 2s\nexpect: "OK"\ndelay: 10\nflush: 50ms\n',
            encoding="utf-8",
        )
        toml = proto / "toml.pro"
        toml.write_text(
            'name = "T"\ntimeout = "1s"\nframe_gap = 20\n[[test]]\nsend = "01"\nexpect = "01"\ntimeout = 300\n',
            encoding="utf-8",
        )
        config_path = str(folder / "bench.cfg")

        # Act
        prepare_cfg_folder(config_path)
        first = (flat.read_text(encoding="utf-8"), toml.read_text(encoding="utf-8"))
        prepare_cfg_folder(config_path)
        second = (flat.read_text(encoding="utf-8"), toml.read_text(encoding="utf-8"))

        # Assert
        expected = (
            '# timeout: a comment stays\n@timeout_ms 500\n@frame_gap_ms 20ms\nsend: "AT"\n'
            'timeout_ms: 2s\nexpect: "OK"\ndelay_ms: 10\nflush_ms: 50ms\n',
            'name = "T"\ntimeout_ms = "1s"\nframe_gap_ms = 20\n[[test]]\nsend = "01"\nexpect = "01"\ntimeout_ms = 300\n',
        )
        assert first == expected, "each old key renamed, its value and every other line as written"
        assert second == first, "a second load changes nothing"


# ── Profiles: the same two forms ─────────────────────────────────────────────


def _profile(timeout: object) -> dict:
    """A profile with one command whose reply window is ``timeout``."""
    return {
        "profile_version": 2,
        "commands": {
            "STATUS": {"help": "Status", "response": {"format": "text", "timeout_ms": timeout}}
        },
    }


class TestProfileTimes:
    def test_text_with_a_unit_validates(self) -> None:
        """response.timeout_ms: "2s" is a valid profile."""
        # Act
        result = validate_profile(_profile("2s"))

        # Assert
        assert result.ok is True, result.errors

    def test_text_with_no_unit_is_an_error_naming_the_field(self) -> None:
        """response.timeout_ms: "500" is an error that says where and why."""
        # Act
        result = validate_profile(_profile("500"))

        # Assert
        assert result.ok is False, "text with no unit is no time"
        actual = [error for error in result.errors if "STATUS" in error]
        assert any(
            error.startswith("commands/STATUS/response/timeout_ms: Invalid duration: '500'")
            for error in actual
        ), actual


# ── /port.break: the line says its unit ──────────────────────────────────────


class TestBreak:
    def test_a_break_takes_a_duration(self, cli) -> None:
        """/port.break 100ms holds the break 100 ms."""
        # Act
        result = cli.repl.dispatch_full("/port.break 100ms")

        # Assert
        assert result.success is True, result.error
        assert result.value == "Break sent (100ms)", result.value

    def test_a_number_alone_is_refused(self, cli) -> None:
        """/port.break 100 is refused: nothing on the line says ms."""
        # Act
        result = cli.repl.dispatch_full("/port.break 100")

        # Assert
        assert result.success is False, "a bare number is no time"
        assert "use a unit: us, ms, s, m, h, d or w" in result.error, result.error


# ── The guards: every time names its unit ────────────────────────────────────


def _unit_named_fields(node: object, location: str = "") -> list[tuple[str, object]]:
    """``(location, type)`` of every schema property whose name ends with a unit."""
    found: list[tuple[str, object]] = []
    if isinstance(node, dict):
        for name, spec in (node.get("properties") or {}).items():
            if name_unit(name) is not None and isinstance(spec, dict):
                found.append((f"{location}/{name}", spec.get("type")))
        for key, value in node.items():
            found.extend(_unit_named_fields(value, f"{location}/{key}"))
    elif isinstance(node, list):
        for value in node:
            found.extend(_unit_named_fields(value, location))
    return found


class TestEveryTimeNamesItsUnit:
    def test_every_config_time_key_names_its_unit(self) -> None:
        """A config key is a duration exactly when its name ends with a unit, so cfg_seconds reads every time."""
        # Act
        mismatched = [
            record.path
            for record in CFG_KEYS
            if (record.kind == "duration")
            != (name_unit(record.path.rpartition(".")[2]) is not None)
        ]

        # Assert
        assert mismatched == [], (
            "a key that holds a time is kind duration and its name ends with its unit (_ms): "
            + ", ".join(mismatched)
        )

    def test_every_profile_time_field_takes_both_forms(self) -> None:
        """Each schema field named with a unit takes a number of it or text with its own unit."""
        # Arrange
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

        # Act
        fields = _unit_named_fields(schema)
        wrong = [location for location, kind in fields if kind != ["integer", "string"]]

        # Assert
        assert len(fields) >= 3, f"the walk finds the time fields: {fields}"
        assert wrong == [], f'type ["integer", "string"], read by scripting.whole_ms: {wrong}'

    def test_every_pro_time_key_names_its_unit(self) -> None:
        """Each .pro time key's new name ends with its unit."""
        assert all(name_unit(new) for new in PRO_TIME_KEYS_RENAMED.values()), PRO_TIME_KEYS_RENAMED


class TestCfgSeconds:
    def test_a_number_and_text_read_alike(self) -> None:
        """cmd_delay_ms: 2000 and "2s" are both two seconds."""
        # Act
        actual = (
            cfg_seconds({"cmd_delay_ms": 2000}, "cmd_delay_ms"),
            cfg_seconds({"cmd_delay_ms": "2s"}, "cmd_delay_ms"),
        )

        # Assert
        assert actual == (2.0, 2.0), "the name's unit, or the text's"

    @pytest.mark.parametrize("value", ["50", "fast", -5, True, 0])
    def test_a_value_the_load_warned_about_reads_as_the_default(self, value: object) -> None:
        """A bad value (no unit, no time, negative, a bool, under the minimum) reads as the table's 1000 ms."""
        # Act
        actual = cfg_seconds({"default_response_timeout_ms": value}, "default_response_timeout_ms")

        # Assert
        assert actual == 1.0, f"{value!r} falls back to the default"

    def test_a_key_that_holds_no_time_is_a_code_error(self) -> None:
        """cfg_seconds on a key that is not a duration raises: a typo in code, never a user's file."""
        with pytest.raises(KeyError, match="not a duration key: serial.baud_rate"):
            cfg_seconds({}, "serial.baud_rate")
