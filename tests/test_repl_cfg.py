"""Tests for the /cfg REPL command: show a key, or set it for the session."""

import json
from pathlib import Path

import pytest
from person_capabilities import person_capabilities

from termapy.config import check_cfg_value
from termapy.defaults import DEFAULT_CFG, cfg_key_paths, cfg_value
from termapy.plugins import InternalHandle, PluginContext
from termapy.repl import ReplEngine


@pytest.fixture
def repl_env(tmp_path):
    """Create a ReplEngine with a temp config file and capture output."""
    cfg = {
        "port": "COM4",
        "baud_rate": 115200,
        "echo": False,
        "eol": "\r",
        "stop_bits": 1.5,
        "parity": "N",
        "custom_buttons_side": "bottom",
    }
    config_path = tmp_path / "test_cfg.cfg"
    config_path.write_text(json.dumps(cfg, indent=4))

    output = []

    def write(text, color=None):
        output.append((text, color))

    engine = ReplEngine(cfg, str(config_path), write)
    internal_handle = InternalHandle(
        plugins=engine.commands,
        apply_cfg=engine._apply_cfg,
    )
    from termapy.plugins import IOHandle

    ctx = PluginContext(
        cfg=cfg,
        config_path=str(config_path),
        internal=internal_handle,
        io=IOHandle(_write=write, _write_markup=write),
        # A person's session: /cfg sets the TUI's own keys (custom_buttons_side).
        capabilities=person_capabilities(),
    )
    engine.set_context(ctx)
    return engine, cfg, config_path, output


class TestCfgShowAll:
    def test_show_all_keys(self, repl_env):
        """/cfg.dump prints every config key; bare /cfg no longer does."""
        # Arrange -- bare /cfg now opens the Cfg picker (TUI) or shows
        # /help cfg (CLI); /cfg.dump is the explicit "print every key"
        # path.
        engine, cfg, _, output = repl_env

        # Act
        engine.dispatch("cfg.dump")

        # Assert
        texts = [text for text, _ in output]
        for key in cfg:
            assert any(key in text for text in texts), "each config key shown"


class TestCfgShowKey:
    @pytest.mark.rule("setting-bare-queries")
    def test_show_existing_key(self, repl_env):
        """/cfg with a known key and no value is a query that prints the current value."""
        engine, _, _, output = repl_env
        engine.dispatch("cfg baud_rate")
        assert any("115200" in t for t, _ in output), "value displayed"

    @pytest.mark.rule("value-typed")
    def test_query_data_keeps_the_json_type(self, repl_env):
        """A query's data is the value with its JSON type; the value stays the scalar text."""
        # Arrange
        engine, _, _, _ = repl_env

        # Act
        rate = engine.dispatch("cfg baud_rate")
        echo = engine.dispatch("cfg echo")

        # Assert
        assert (rate.value, rate.data) == (115200, 115200), "a number is data as a number"
        assert (echo.value, echo.data) == (False, False), (
            "a boolean is data as a boolean, shown as off"
        )

    @pytest.mark.rule("value-typed")
    def test_container_key_is_json_never_repr(self, repl_env):
        """A dict or list key answers compact JSON, shown and as the value; its data is the structure."""
        # Arrange -- a container key, as serial and custom_buttons are in a real config
        engine, cfg, _, output = repl_env
        cfg["custom_buttons"] = [{"enabled": True, "name": "Go"}]

        # Act
        result = engine.dispatch("cfg custom_buttons")

        # Assert
        expected = '[{"enabled": true, "name": "Go"}]'
        assert result.value == expected, "JSON as the config file spells it, not Python's repr"
        assert result.data == [{"enabled": True, "name": "Go"}], "the structure itself is the data"
        assert any(text == expected for text, _ in output), "shown as JSON too"

    @pytest.mark.rule("value-typed")
    def test_set_answers_the_new_value_as_data(self, repl_env):
        """A set's data is the value it applied, with its JSON type."""
        # Arrange
        engine, _, _, _ = repl_env

        # Act
        result = engine.dispatch("cfg baud_rate 9600")

        # Assert
        assert (result.value, result.data) == (9600, 9600), "the applied value, typed"

    def test_show_unknown_key(self, repl_env):
        """A query for a key not in the config is an Unknown error rendered in red."""
        engine, _, _, output = repl_env
        engine.dispatch("cfg nonexistent")
        assert any("Unknown" in t for t, _ in output), "error message"
        assert output[-1][1] == "red", "shown in red"


class TestCfgChange:
    def test_same_value_no_change(self, repl_env):
        """Setting a key to the value it already holds answers the value, as any set does."""
        engine, _, _, output = repl_env
        engine.dispatch("cfg baud_rate 115200")
        assert any(t.strip() == "115200" for t, _ in output), "the answer is the value"

    def test_bad_type_rejected(self, repl_env):
        """A value that cannot coerce to the key's type is refused with a Type error."""
        engine, _, _, output = repl_env
        engine.dispatch("cfg baud_rate notanumber")
        assert any("Type error" in t for t, _ in output), "type error shown"

    @pytest.mark.rule("bool-one-vocabulary")
    def test_bad_bool_rejected(self, repl_env):
        """A bool key given a token outside the bool vocabulary is refused with a Type error."""
        engine, _, _, output = repl_env
        engine.dispatch("cfg echo maybe")
        assert any("Type error" in t for t, _ in output), "bool validation refused 'maybe'"
        assert output[-1][1] == "red", "error shown in red"

    def test_applies_for_the_session(self, repl_env):
        """/cfg <key> <value> applies the change for this session only, in every frontend alike."""
        # Arrange
        engine, cfg, config_path, output = repl_env

        # Act
        engine.dispatch("cfg baud_rate 9600")

        # Assert
        assert cfg["baud_rate"] == 9600, "in-memory config updated"
        assert any(t.strip() == "9600" for t, _ in output), "the answer is the value"

    @pytest.mark.rule("cfg-schema-one-table")
    def test_a_choice_in_another_case_is_stored_as_the_config_spells_it(self, repl_env):
        """/cfg reads a fixed-value key's value in any case and stores the file's spelling."""
        engine, cfg, _, _ = repl_env
        engine.dispatch("cfg custom_buttons_side LEFT")
        assert cfg["custom_buttons_side"] == "left", "stored as the file spells it"


class TestCfgAuto:
    def test_auto_int(self, repl_env):
        """/cfg applies an int value in memory without prompting to save."""
        # Arrange
        engine, cfg, config_path, output = repl_env

        # Act
        engine.dispatch("cfg baud_rate 9600")

        # Assert
        assert cfg["baud_rate"] == 9600, "in-memory config updated"
        assert any(t.strip() == "9600" for t, _ in output), "the answer is the value"

    def test_auto_bool(self, repl_env):
        """/cfg coerces the token "true" to a real bool for a bool key."""
        engine, cfg, _, output = repl_env
        engine.dispatch("cfg echo true")
        assert cfg["echo"] is True, "bool coerced and applied"

    def test_auto_string(self, repl_env):
        """/cfg stores a string key's value as given."""
        engine, cfg, _, output = repl_env
        engine.dispatch("cfg port COM5")
        assert cfg["port"] == "COM5", "string value applied"

    def test_auto_float(self, repl_env):
        """/cfg coerces to float when the key's current value is a float."""
        engine, cfg, _, output = repl_env
        engine.dispatch("cfg stop_bits 2.0")
        assert cfg["stop_bits"] == 2.0, "float coerced and applied"

    @pytest.mark.rule("cfg-schema-one-table")
    def test_auto_matches_a_choice_in_any_case(self, repl_env):
        """A fixed-value key takes its value in any case and stores the file's spelling."""
        # Arrange
        engine, cfg, _, _ = repl_env

        # Act
        engine.dispatch("cfg custom_buttons_side Right")
        engine.dispatch("cfg parity e")

        # Assert
        actual = (cfg["custom_buttons_side"], cfg["parity"])
        assert actual == ("right", "E"), "each stored as the file spells it"

    @pytest.mark.rule("cfg-schema-one-table")
    def test_auto_refuses_a_value_outside_the_choices(self, repl_env):
        """A fixed-value key refuses any other value, naming the choices, and keeps its own."""
        # Arrange
        engine, cfg, _, output = repl_env

        # Act
        engine.dispatch("cfg custom_buttons_side up")

        # Assert
        expected = "Invalid custom_buttons_side: up (use bottom/left/right)"
        assert any(expected in t for t, _ in output), f"the refusal names the choices: {output}"
        assert cfg["custom_buttons_side"] == "bottom", "the value is unchanged"

    def test_auto_unknown_key(self, repl_env):
        """/cfg refuses a key not in the config instead of adding it."""
        engine, _, _, output = repl_env
        engine.dispatch("cfg bogus 123")
        assert any("Unknown" in t for t, _ in output), "unknown key rejected"

    def test_auto_bad_type(self, repl_env):
        """/cfg rejects a value that does not fit the key's type."""
        engine, _, _, output = repl_env
        engine.dispatch("cfg baud_rate abc")
        assert any("Type error" in t for t, _ in output), "type mismatch error"


class TestCfgReadOnly:
    """config_read_only only blocks UI dialogs; /cfg commands still work."""

    def test_cfg_set_allowed(self, repl_env):
        """config_read_only does not block /cfg from changing a value."""
        # Arrange
        engine, cfg, _, output = repl_env
        cfg["config_read_only"] = True

        # Act
        engine.dispatch("cfg baud_rate 9600")

        # Assert
        assert cfg["baud_rate"] == 9600, "value changed despite config_read_only"
        assert any(t.strip() == "9600" for t, _ in output), "the answer is the value"

    def test_cfg_show_works(self, repl_env):
        """config_read_only leaves /cfg queries working."""
        # Arrange
        engine, cfg, _, output = repl_env
        cfg["config_read_only"] = True

        # Act
        engine.dispatch("cfg baud_rate")

        # Assert
        assert any("115200" in t for t, _ in output), "value displayed"


class TestCfgJsonValue:
    """A list key takes its value as JSON, the rest of the line; a section is set one key at a time."""

    BUTTONS = [{"enabled": True, "name": "Go", "command": "/print go", "tooltip": "Say go."}]

    @pytest.mark.rule("cfg-written-in-order")
    def test_a_list_key_is_set_from_json_and_saved_in_table_order(self, cli):
        """/cfg custom_buttons <json> sets the parsed list; /cfg.save writes it where CFG_KEYS puts it."""
        # Arrange -- the file as a hand edit left it: the button list first
        path = Path(cli.config_path)
        raw = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({"custom_buttons": raw.pop("custom_buttons"), **raw}))

        # Act
        result = cli.repl.dispatch_full(f"/cfg custom_buttons {json.dumps(self.BUTTONS)}")
        saved = cli.repl.dispatch_full("/cfg.save")

        # Assert
        on_disk = json.loads(path.read_text(encoding="utf-8"))
        assert result.success, result.error
        assert cfg_value(cli.cfg, "custom_buttons") == self.BUTTONS, "the session holds the list"
        assert saved.data == [{"key": "custom_buttons", "value": self.BUTTONS}], saved.error
        assert on_disk["custom_buttons"] == self.BUTTONS, "the file holds the list"
        actual = [key for key in on_disk if key in DEFAULT_CFG]
        expected = [key for key in DEFAULT_CFG if key in on_disk]
        assert actual == expected, "the save laid the file out in table order"

    def test_the_same_list_twice_is_one_change(self, cli):
        """Set twice in a row, the list is one session change holding the value."""
        line = f"/cfg custom_buttons {json.dumps(self.BUTTONS)}"
        results = [cli.repl.dispatch_full(line) for _ in range(2)]
        changes = [(change.path, change.session) for change in cli.session_changes()]
        assert [result.data for result in results] == [self.BUTTONS, self.BUTTONS]
        assert changes == [("custom_buttons", self.BUTTONS)], "the second set changed nothing more"

    @pytest.mark.rule("failure-reported-once")
    def test_text_that_is_not_json_fails_once_and_changes_nothing(self, cli, capsys):
        """Malformed JSON is one Invalid line naming where it broke, and the list stays as loaded."""
        # Arrange
        before = cfg_value(cli.cfg, "custom_buttons")
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full('/cfg custom_buttons [{"name": "Go"')

        # Assert
        expected = (
            'Invalid custom_buttons: [{"name": "Go" '
            "(not JSON: Expecting ',' delimiter at column 15)"
        )
        assert (result.success, result.error) == (False, expected)
        assert capsys.readouterr().out.count("Invalid custom_buttons") == 1, "printed once"
        assert cfg_value(cli.cfg, "custom_buttons") == before, "the list is unchanged"
        assert cli.session_changes() == [], "nothing to save"

    @pytest.mark.rule("cfg-schema-one-table")
    @pytest.mark.parametrize("text", ['{"name": "Go"}', "[1, 2]", '"Go"'])
    def test_json_of_the_wrong_shape_fails_with_the_check(self, cli, text):
        """Well-formed JSON that is not a list of objects is refused with the one validator's reason."""
        # Arrange
        before = cfg_value(cli.cfg, "custom_buttons")
        finding = check_cfg_value("custom_buttons", json.loads(text))
        assert finding is not None, "the check refuses it"

        # Act
        result = cli.repl.dispatch_full(f"/cfg custom_buttons {text}")

        # Assert
        assert result.error == f"Invalid custom_buttons: {text} ({finding.reason})"
        assert cfg_value(cli.cfg, "custom_buttons") == before, "the list is unchanged"

    @pytest.mark.rule("cfg-values-held-to-their-use")
    @pytest.mark.parametrize("key", ["serial", "json_fmt"])
    def test_a_section_is_refused_whole_naming_its_keys(self, cli, key):
        """A section set whole would skip its keys' guards, so /cfg names the keys to set instead."""
        # Arrange
        before = cfg_value(cli.cfg, key)
        leaves = [path for path in cfg_key_paths() if path.startswith(f"{key}.")]

        # Act
        result = cli.repl.dispatch_full(f'/cfg {key} {{"port": "COM99", "indent": 4}}')

        # Assert
        expected = f"Section: {key} (set its keys one at a time: {', '.join(leaves)})"
        assert (result.success, result.error) == (False, expected)
        assert cfg_value(cli.cfg, key) == before, "the section is unchanged"

    def test_a_text_key_keeps_json_looking_text_as_text(self, cli):
        """Only a list key reads JSON: a text key stores the brackets as typed."""
        result = cli.repl.dispatch_full("/cfg title [1, 2]")
        assert (result.value, cfg_value(cli.cfg, "title")) == ("[1, 2]", "[1, 2]")

    @pytest.mark.rule("value-is-scalar")
    def test_json_mode_answers_the_list_as_text_with_the_list_as_data(self, cli, capsys):
        """--json: the value is the compact JSON text a script captures, data the list, one output line."""
        # Arrange
        text = json.dumps(self.BUTTONS)
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full(f"/cfg custom_buttons {text} --json")
        envelope = json.loads(capsys.readouterr().out.strip().splitlines()[-1])

        # Assert
        actual = (
            envelope["success"],
            envelope["value"],
            envelope["data"],
            envelope["output_lines"],
        )
        assert actual == (True, text, self.BUTTONS, [text])

    def test_json_mode_carries_the_refusal(self, cli, capsys):
        """--json: malformed JSON answers success false with the reason in error."""
        capsys.readouterr()
        cli.repl.dispatch_full("/cfg custom_buttons [oops --json")
        envelope = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        expected = "Invalid custom_buttons: [oops (not JSON: Expecting value at column 2)"
        assert (envelope["success"], envelope["error"]) == (False, expected)
