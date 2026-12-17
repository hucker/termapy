"""Tests for the user-defined variables plugin (var.py)."""

import json
import re
from dataclasses import replace

import pytest

from termapy.builtins.commands.var import (
    check_bare_dollar,
    rewrite_assignment,
)
from termapy.folders import FOLDER_NAMES
from termapy.plugins import CmdResult, DirectiveInfo, DirectiveResult, PluginContext, PluginInfo
from termapy.port_control import (
    PORT_SETTINGS,
    PROBED_CHIP_FIELDS,
    SIGNAL_LINES,
    UNPROBED_CHIP_FIELDS,
)
from termapy.repl import ReplEngine
from termapy.variables import (
    _CONTEXT_VARS,
    _FROZEN_MOMENTS,
    _VAR_REF_RE,
    clear_vars,
    deref_ref,
    expand_vars,
    folder_var_name,
    port_var_name,
    register_cfg_vars,
    resolve_one,
    set_context_var,
    set_start_time_vars,
    snapshot,
    unknown_names,
    user_vars,
)

# One session's context, which every test here shares; ``_VARS`` is its live store.
_CTX = PluginContext()
_VARS = user_vars(_CTX)


@pytest.fixture(autouse=True)
def _clean_vars():
    """Start each test with no variables and no SESSION moment; conftest restores the stores afterward."""
    _VARS.clear()
    _FROZEN_MOMENTS.pop("SESSION", None)


# ── expand_vars ──────────────────────────────────────────────────────────────


class TestExpandVars:
    """Tests for variable expansion in strings."""

    def test_expand_known_var(self):
        """A defined $(NAME) is replaced by its value inside a device command."""
        # Arrange
        _VARS["PORT"] = "COM7"

        # Act
        actual = expand_vars(_CTX, "AT+PORT=$(PORT)")
        expected = "AT+PORT=COM7"

        # Assert
        assert actual == expected, "known variable is expanded"

    def test_expand_unknown_var_left_as_is(self):
        """An undefined $(NAME) stays literal so the mistake is visible, not blanked."""
        # Act
        actual = expand_vars(_CTX, "$(UNKNOWN) stays")
        expected = "$(UNKNOWN) stays"

        # Assert
        assert actual == expected, "unknown variable left as literal"

    def test_expand_multiple_vars(self):
        """Every reference on a line expands, not just the first."""
        # Arrange
        _VARS["A"] = "hello"
        _VARS["B"] = "world"

        # Act
        actual = expand_vars(_CTX, "$(A) $(B)")
        expected = "hello world"

        # Assert
        assert actual == expected, "both variables expanded"

    def test_expand_mixed_known_unknown(self):
        """Known and unknown references on one line resolve independently."""
        # Arrange
        _VARS["KNOWN"] = "yes"

        # Act
        actual = expand_vars(_CTX, "$(KNOWN) and $(MISSING)")
        expected = "yes and $(MISSING)"

        # Assert
        assert actual == expected, "known expanded, unknown left"

    def test_no_vars_in_string(self):
        """Text with no $(NAME) reference passes through unchanged."""
        # Act
        actual = expand_vars(_CTX, "no variables here")
        expected = "no variables here"

        # Assert
        assert actual == expected, "string unchanged"

    def test_lowercase_var(self):
        """Lowercase variable names are legal and expand like uppercase ones."""
        # Arrange
        _VARS["port"] = "COM7"

        # Act
        actual = expand_vars(_CTX, "$(port) is set")
        expected = "COM7 is set"

        # Assert
        assert actual == expected, "lowercase variable names work"

    def test_case_sensitive(self):
        """Names are case-sensitive: $(port) does not find a PORT variable."""
        # Arrange
        _VARS["PORT"] = "COM7"

        # Act
        actual = expand_vars(_CTX, "$(port) stays")
        expected = "$(port) stays"

        # Assert
        assert actual == expected, "$(port) != $(PORT) (case-sensitive)"

    def test_var_with_underscore(self):
        """Underscores are allowed inside a variable name."""
        # Arrange
        _VARS["MY_VAR"] = "value"

        # Act
        actual = expand_vars(_CTX, "$(MY_VAR)")
        expected = "value"

        # Assert
        assert actual == expected, "underscores in name work"

    def test_var_with_digits(self):
        """Digits are allowed after the first character of a variable name."""
        # Arrange
        _VARS["REG0"] = "100"

        # Act
        actual = expand_vars(_CTX, "$(REG0)")
        expected = "100"

        # Assert
        assert actual == expected, "digits in name work"

    def test_var_adjacent_to_text(self):
        """A reference embedded in text with no separators expands in place."""
        # Arrange
        _VARS["PORT"] = "COM7"

        # Act - var followed by text with no separator
        actual = expand_vars(_CTX, "port=$(PORT),baud=115200")
        expected = "port=COM7,baud=115200"

        # Assert
        assert actual == expected, "expanded correctly at boundary"

    def test_var_adjacent_to_text_no_ambiguity(self):
        """The closing paren ends the name, so trailing digits join the value."""
        # Arrange
        _VARS["PORT"] = "COM"

        # Act - $(PORT) followed by digits: unambiguous thanks to parens
        actual = expand_vars(_CTX, "$(PORT)7")
        expected = "COM7"

        # Assert
        assert actual == expected, "closing paren terminates the name cleanly"

    def test_bare_dollar_not_expanded(self):
        """Bare $NAME without parens never expands, even when NAME is defined."""
        # Arrange
        _VARS["PORT"] = "COM7"

        # Act - bare $PORT (no parens) is NOT expanded
        actual = expand_vars(_CTX, "$PORT")
        expected = "$PORT"

        # Assert
        assert actual == expected, "bare syntax ignored"


# ── expand_vars escape (\$) ─────────────────────────────────────────────────


class TestExpandVarsEscape:
    """Tests for \\$ escape preventing variable expansion."""

    def test_escaped_dollar_not_expanded(self):
        """An escaped reference to a defined var emits literal $(NAME), escape dropped."""
        # Arrange
        _VARS["PORT"] = "COM7"

        # Act
        actual = expand_vars(_CTX, "\\$(PORT)")
        expected = "$(PORT)"

        # Assert
        assert actual == expected, "escaped $ left as literal"

    def test_escaped_dollar_unknown_var(self):
        """An escaped unknown reference also drops the escape and leaves $(NAME)."""
        # Act
        actual = expand_vars(_CTX, "\\$(UNKNOWN)")
        expected = "$(UNKNOWN)"

        # Assert
        assert actual == expected, "escaped unknown var left as literal"

    def test_mixed_escaped_and_expanded(self):
        """Escaping one reference does not stop an unescaped neighbor from expanding."""
        # Arrange
        _VARS["A"] = "hello"
        _VARS["B"] = "world"

        # Act
        actual = expand_vars(_CTX, "$(A) and \\$(B)")
        expected = "hello and $(B)"

        # Assert
        assert actual == expected, "$(A) expanded, \\$(B) left as literal"

    def test_escaped_dollar_in_serial_context(self):
        """An escaped $ with no paren after it still unescapes, so a device gets a $."""
        # Act
        actual = expand_vars(_CTX, "AT+CMD=\\$50")
        expected = "AT+CMD=$50"

        # Assert
        assert actual == expected, "escaped $ in serial-like command"


# ── clear_vars ───────────────────────────────────────────────────────────────


class TestAVariableBelongsToASession:
    """User variables live in the session's context, not in the process."""

    def test_two_contexts_hold_their_own(self):
        """A variable set in one context is not visible in another, and expands where it was set."""
        # Arrange
        other = PluginContext()
        _VARS["PORT"] = "COM7"

        # Act / Assert
        assert expand_vars(_CTX, "$(PORT)") == "COM7", "the session that set it reads it"
        assert expand_vars(other, "$(PORT)") == "$(PORT)", "no other session sees it"


class TestClearVars:
    """Tests for clearing variables."""

    def test_clear_removes_all(self):
        """clear_vars empties every user variable at once."""
        # Arrange
        _VARS["A"] = "1"
        _VARS["B"] = "2"

        # Act
        clear_vars(_CTX)

        # Assert
        assert _VARS == {}, "all variables removed"

    def test_clear_empty_is_ok(self):
        """Clearing when no variables exist is a no-op, not an error."""
        # Act - no error on empty dict
        clear_vars(_CTX)

        # Assert
        assert _VARS == {}, "clear on empty dict is ok"


# ── Variable name regex ──────────────────────────────────────────────────────


class TestVarNameRegex:
    """Tests for the $(NAME) pattern matching."""

    @pytest.mark.parametrize(
        "text,expected_name",
        [
            ("$(PORT)", "PORT"),
            ("$(port)", "port"),
            ("$(A)", "A"),
            ("$(MY_VAR)", "MY_VAR"),
            ("$(my_var)", "my_var"),
            ("$(REG0)", "REG0"),
            ("$(_PRIVATE)", "_PRIVATE"),
        ],
    )
    def test_valid_var_names(self, text, expected_name):
        """Either case, digits, underscores, and a leading underscore form a name."""
        # Act
        m = _VAR_REF_RE.search(text)

        # Assert
        assert m is not None, f"regex should match {text}"
        assert m.group(1) == expected_name, f"captured name for {text}"

    @pytest.mark.parametrize(
        "text",
        [
            "$(123)",  # starts with digit
            "$PORT",  # bare $NAME (no parens)
        ],
    )
    def test_invalid_var_names(self, text):
        """A digit-first name, or bare $NAME without parens, is not a reference."""
        # Act
        m = _VAR_REF_RE.search(text)

        # Assert
        assert m is None, f"should not match {text}"


# ── rewrite_assignment ───────────────────────────────────────────────────────


class TestRewriteAssignment:
    """Tests for the $(VAR) = value line rewriting."""

    def test_basic_assignment(self):
        """$(NAME) = value becomes a var.set command the dispatcher can run."""
        # Act
        actual = rewrite_assignment("$(PORT) = COM7")
        expected = "var.set PORT COM7"

        # Assert
        assert actual == expected, "rewritten to var.set command"

    def test_no_spaces(self):
        """Spacing around = is optional; $(PORT)=COM7 rewrites the same way."""
        # Act
        actual = rewrite_assignment("$(PORT)=COM7")
        expected = "var.set PORT COM7"

        # Assert
        assert actual == expected, "rewritten without spaces"

    def test_extra_spaces(self):
        """Extra spaces around = are trimmed, not carried into the name or value."""
        # Act
        actual = rewrite_assignment("$(PORT)  =  COM7")
        expected = "var.set PORT COM7"

        # Assert
        assert actual == expected, "rewritten with extra spaces"

    def test_value_with_spaces(self):
        """The value is everything after =, interior spaces included."""
        # Act
        actual = rewrite_assignment("$(MSG) = hello world")
        expected = "var.set MSG hello world"

        # Assert
        assert actual == expected, "value includes everything after ="

    def test_lowercase_rewritten(self):
        """Lowercase names rewrite too; assignment does not require uppercase."""
        # Act
        actual = rewrite_assignment("$(port) = COM7")
        expected = "var.set port COM7"

        # Assert
        assert actual == expected, "lowercase works"

    def test_no_value_not_rewritten(self):
        """Nothing after = yields no rewrite, never an empty var.set."""
        # Act
        actual = rewrite_assignment("$(PORT) =")

        # Assert
        assert actual is None, "empty value rejected"

    def test_no_dollar_not_rewritten(self):
        """Without the $( ) wrapper, NAME = value is left alone as ordinary text."""
        # Act
        actual = rewrite_assignment("PORT = COM7")

        # Assert
        assert actual is None, "needs $() syntax"

    def test_bare_dollar_not_rewritten(self):
        """Bare $NAME = value is not an assignment; that form gets a warning instead."""
        # Act
        actual = rewrite_assignment("$PORT = COM7")

        # Assert
        assert actual is None, "bare $NAME not rewritten (needs parens)"

    def test_repl_command_not_rewritten(self):
        """An explicit /var.set line is already a command and is not matched again."""
        # Act
        actual = rewrite_assignment("/var.set PORT COM7")

        # Assert
        assert actual is None, "REPL command not matched"

    def test_serial_command_not_rewritten(self):
        """An AT command containing = is device traffic, not an assignment."""
        # Act
        actual = rewrite_assignment("AT+PORT=COM7")

        # Assert
        assert actual is None, "AT command not matched"


# ── check_bare_dollar ──────────────────────────────────────────────────────


class TestCheckBareDollar:
    """Tests for the bare $NAME = value refusal."""

    def test_bare_assignment_warns(self):
        """The warning for $NAME = value shows the $(NAME) form the user meant."""
        # Act
        actual = check_bare_dollar("$PORT = COM7")

        # Assert
        assert actual is not None, "returns warning message"
        assert "$(PORT)" in actual, "warning suggests correct syntax"

    def test_bare_no_spaces_warns(self):
        """$NAME=value with no spaces is caught too, not only the spaced form."""
        # Act
        actual = check_bare_dollar("$PORT=COM7")

        # Assert
        assert actual is not None, "warns even without spaces"
        assert "$(PORT)" in actual, "warning suggests correct syntax (no spaces)"

    def test_proper_syntax_no_warning(self):
        """The correct $(NAME) = value form never triggers the bare-dollar warning."""
        # Act
        actual = check_bare_dollar("$(PORT) = COM7")

        # Assert - proper syntax does not warn
        assert actual is None

    def test_serial_command_no_warning(self):
        """An AT command with = but no $ is device traffic and draws no warning."""
        # Act
        actual = check_bare_dollar("AT+PORT=COM7")

        # Assert - AT command does not warn
        assert actual is None

    def test_plain_text_no_warning(self):
        """Ordinary text with no $ or = draws no warning."""
        # Act
        actual = check_bare_dollar("hello world")

        # Assert - no warning
        assert actual is None


# ── set_start_time_vars ─────────────────────────────────────────────────────


class TestSessionTimeVars:
    """Tests for $(SESSION_DATE), $(SESSION_TIME), $(SESSION_DATETIME)."""

    def test_sets_session_date(self):
        """Once frozen, SESSION_DATE renders as a YYYY-MM-DD date."""
        # Act - freeze the SESSION moment, then read via expansion
        set_start_time_vars()
        actual = expand_vars(_CTX, "$(SESSION_DATE)")

        # Assert - SESSION_DATE renders YYYY-MM-DD
        assert len(actual) == 10, "YYYY-MM-DD"
        assert actual[4] == "-", "YYYY-MM-DD separator"

    def test_sets_session_time(self):
        """Once frozen, SESSION_TIME renders as an HH:MM:SS time."""
        # Act
        set_start_time_vars()
        actual = expand_vars(_CTX, "$(SESSION_TIME)")

        # Assert - SESSION_TIME renders HH:MM:SS
        assert len(actual) == 8, "HH:MM:SS"
        assert actual[2] == ":", "HH:MM:SS separator"

    def test_sets_session_datetime(self):
        """SESSION_DATETIME holds the same frozen date and time, not a fresh clock read."""
        # Act
        set_start_time_vars()
        date = expand_vars(_CTX, "$(SESSION_DATE)")
        time = expand_vars(_CTX, "$(SESSION_TIME)")
        datetime_str = expand_vars(_CTX, "$(SESSION_DATETIME)")

        # Assert - SESSION_DATETIME contains both the date and the time
        assert date in datetime_str, "datetime carries the frozen date"
        assert time in datetime_str, "datetime carries the frozen time"

    def test_not_frozen_until_set(self):
        """SESSION_* stays literal until the session start is frozen."""
        # Act - no set_start_time_vars() call
        actual = expand_vars(_CTX, "$(SESSION_DATETIME)")

        # Assert - unresolved, left literal
        assert actual == "$(SESSION_DATETIME)", "SESSION is unset until frozen"

    def test_survives_clear_vars(self):
        """SESSION is a frozen moment, not a user var -- clear_vars leaves it."""
        # Arrange
        set_start_time_vars()

        # Act
        clear_vars(_CTX)
        actual = expand_vars(_CTX, "$(SESSION_DATETIME)")

        # Assert - still resolves after clearing user variables
        assert actual != "$(SESSION_DATETIME)", "SESSION persists across clear_vars"

    def test_custom_format(self):
        """A :fmt override applies to the frozen SESSION moment."""
        # Act
        set_start_time_vars()
        actual = expand_vars(_CTX, "$(SESSION_DATE:%Y%m%d)")

        # Assert - colon-free filename-safe rendering, 8 digits
        assert len(actual) == 8 and actual.isdigit(), "YYYYmmdd"

    def test_expandable_in_strings(self):
        """Session vars expand inline and leave the surrounding text intact."""
        # Arrange
        set_start_time_vars()

        # Act
        actual = expand_vars(_CTX, "Started: $(SESSION_DATETIME)")

        # Assert - session var expanded inline
        assert "$(SESSION_DATETIME)" not in actual, "placeholder replaced"
        assert actual.startswith("Started: "), "surrounding text preserved"


class TestDynamicTimeVars:
    """Tests for $(DATE), $(TIME), $(DATETIME) - dynamic (current clock)."""

    def test_date_expands_without_being_set(self):
        """$(DATE) needs no setup and renders as a YYYY-MM-DD date."""
        # Act - no set_start_time_vars, $(DATE) still expands
        actual = expand_vars(_CTX, "today: $(DATE)")

        # Assert - expanded to current date
        assert "$(DATE)" not in actual
        assert "today: " in actual
        assert len(actual) == len("today: ") + 10, "YYYY-MM-DD"

    def test_time_expands_without_being_set(self):
        """$(TIME) needs no setup and renders in HH:MM:SS form."""
        # Act
        actual = expand_vars(_CTX, "now: $(TIME)")

        # Assert - expanded to current time
        assert "$(TIME)" not in actual
        assert actual[len("now: ") + 2] == ":", "HH:MM:SS format"

    def test_datetime_expands_without_being_set(self):
        """$(DATETIME) resolves from the live clock with no prior set call."""
        # Act
        actual = expand_vars(_CTX, "ts: $(DATETIME)")

        # Assert - expanded to current datetime
        assert "$(DATETIME)" not in actual

    def test_user_var_overrides_dynamic(self):
        """A user variable named DATE shadows the built-in clock value."""
        # Arrange - user sets $(DATE) explicitly
        _VARS["DATE"] = "custom-date"

        # Act
        actual = expand_vars(_CTX, "$(DATE)")

        # Assert - user-defined value takes precedence over dynamic
        assert actual == "custom-date"

    def test_dynamic_not_in_vars_dict(self):
        """Clock vars are computed on read, never stored in _VARS, yet still expand."""
        # Assert - dynamic vars are NOT stored in _VARS
        assert "DATE" not in _VARS
        assert "TIME" not in _VARS
        assert "DATETIME" not in _VARS

        # Act - but they still expand
        actual = expand_vars(_CTX, "$(DATE) $(TIME) $(DATETIME)")

        # Assert - all three expanded
        assert "$(DATE)" not in actual
        assert "$(TIME)" not in actual
        assert "$(DATETIME)" not in actual


class TestDatetimeFormatSpec:
    """Tests for the $(NAME:strftime) format-spec on datetime vars."""

    def test_filename_safe_datetime(self):
        """A strftime spec yields a colon-free YYYYmmdd_HHMMSS stamp for filenames."""
        # Act - the headline use: a colon-free stamp for filenames
        actual = expand_vars(_CTX, "$(DATETIME:%Y%m%d_%H%M%S)")

        # Assert - YYYYmmdd_HHMMSS, no colons
        assert re.fullmatch(r"\d{8}_\d{6}", actual), "filename-safe stamp"

    def test_format_may_contain_colons(self):
        """Only the first colon splits name from format, so formats may hold colons."""
        # Act - the format itself has colons; we split on the FIRST colon only
        actual = expand_vars(_CTX, "$(TIME:%H:%M:%S)")

        # Assert - HH:MM:SS reproduced from the format's own colons
        assert re.fullmatch(r"\d{2}:\d{2}:\d{2}", actual), "colon format survives"

    def test_partial_format(self):
        """A spec may select a subset of fields, such as hour and minute only."""
        # Act
        actual = expand_vars(_CTX, "$(TIME:%H%M)")

        # Assert - just hour+minute, four digits
        assert re.fullmatch(r"\d{4}", actual), "HHMM"

    def test_format_on_frozen_var(self):
        """Format specs apply to the frozen SESSION_* moment, not only the live clock."""
        # Act - :fmt works on frozen moments too
        set_start_time_vars()
        actual = expand_vars(_CTX, "$(SESSION_DATETIME:%Y%m%d)")

        # Assert
        assert re.fullmatch(r"\d{8}", actual), "frozen moment, custom format"

    def test_format_on_non_datetime_var_is_literal(self):
        """A format on a user var leaves the reference literal so the misuse shows."""
        # Arrange - a :fmt on a user var is meaningless
        _VARS["PORT"] = "COM7"

        # Act
        actual = expand_vars(_CTX, "$(PORT:%H)")

        # Assert - left literal so the misuse is visible (not "COM7", not a time)
        assert actual == "$(PORT:%H)", "fmt only applies to datetime vars"

    def test_bare_var_still_uses_default_format(self):
        """Without a format spec, $(DATE) keeps its default YYYY-MM-DD form."""
        # Act - no colon: default format still applies
        actual = expand_vars(_CTX, "$(DATE)")

        # Assert - default YYYY-MM-DD
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", actual), "default format intact"


class TestBracePlaceholders:
    """The $() transform leaves {} placeholders alone: they belong to the scripting templates."""

    def test_per_run_placeholders_untouched(self):
        """Per-run {seq1+}, {starttime}, {elapsed} are left for the template expander."""
        # Act - {seqN}/{starttime}/{elapsed} are not $() vars; pass through verbatim
        actual = expand_vars(_CTX, "cap_{seq1+}_{starttime}_{elapsed}")

        # Assert - left for the scripting-template expander downstream
        assert actual == "cap_{seq1+}_{starttime}_{elapsed}", (
            "per-run placeholders are not rewritten by the $() transform"
        )


# ── DirectiveResult (isolated) ───────────────────────────────────────────────


class TestDirectiveResult:
    """Tests for the DirectiveResult dataclass."""

    def test_default_is_none_action(self):
        """A bare DirectiveResult is a no-op: action none with an empty payload."""
        # Act
        actual = DirectiveResult()

        # Assert - defaults to no-op
        assert actual.action == "none"
        assert actual.payload == ""

    def test_rewrite_result(self):
        """Positional args map to action then payload; a rewrite carries the new line."""
        # Act
        actual = DirectiveResult("rewrite", "var.set PORT COM7")

        # Assert
        assert actual.action == "rewrite"
        assert actual.payload == "var.set PORT COM7"

    def test_warn_result(self):
        """A warn result carries its warning text as the payload."""
        # Act
        actual = DirectiveResult("warn", "Something wrong")

        # Assert
        assert actual.action == "warn"
        assert actual.payload == "Something wrong"

    def test_error_result(self):
        """An error result carries its error message as the payload."""
        # Act
        actual = DirectiveResult("error", "Bad input")

        # Assert
        assert actual.action == "error"
        assert actual.payload == "Bad input"


# ── run_directives (isolated with manual registration) ───────────────────────


class TestRunDirectivesIsolated:
    """Test run_directives with manually registered directives."""

    def test_no_directives_returns_none_action(self, tmp_path):
        """With no directives registered, returns 'none' action."""
        # Arrange
        engine, _ = _make_engine(tmp_path)
        engine._registry = replace(engine.registry, directives=())

        # Act
        actual = engine.run_directives("anything")

        # Assert
        assert actual.action == "none"

    def test_matching_directive_returns_its_result(self, tmp_path):
        """A directive that matches returns its DirectiveResult."""
        # Arrange
        engine, _ = _make_engine(tmp_path)
        engine._registry = replace(engine.registry, directives=())
        engine.register_directive(
            DirectiveInfo(
                name="test",
                help="Test directive.",
                handler=lambda line: (
                    DirectiveResult("rewrite", "replaced") if line == "match" else None
                ),
            )
        )

        # Act
        actual = engine.run_directives("match")

        # Assert
        assert actual.action == "rewrite"
        assert actual.payload == "replaced"

    def test_non_matching_directive_returns_none_action(self, tmp_path):
        """A directive that doesn't match falls through to 'none'."""
        # Arrange
        engine, _ = _make_engine(tmp_path)
        engine._registry = replace(engine.registry, directives=())
        engine.register_directive(
            DirectiveInfo(
                name="test",
                help="Test directive.",
                handler=lambda line: None,
            )
        )

        # Act
        actual = engine.run_directives("anything")

        # Assert
        assert actual.action == "none"

    def test_first_matching_directive_wins(self, tmp_path):
        """When multiple directives match, the first one wins."""
        # Arrange
        engine, _ = _make_engine(tmp_path)
        engine._registry = replace(engine.registry, directives=())
        engine.register_directive(
            DirectiveInfo(
                name="first",
                help="First.",
                handler=lambda line: DirectiveResult("rewrite", "first"),
            )
        )
        engine.register_directive(
            DirectiveInfo(
                name="second",
                help="Second.",
                handler=lambda line: DirectiveResult("rewrite", "second"),
            )
        )

        # Act
        actual = engine.run_directives("anything")

        # Assert - first directive wins
        assert actual.payload == "first"


# ── Directive integration (with builtins) ────────────────────────────────────


def _make_engine(tmp_path):
    """Create a ReplEngine with a temp config for directive testing."""
    cfg_dir = tmp_path / "test_cfg"
    cfg_dir.mkdir()
    cfg_path = cfg_dir / "test.cfg"
    cfg_path.write_text(json.dumps({"config_version": 8}))
    for sub in ("plugin", "ss", "run"):
        (cfg_dir / sub).mkdir()
    output = []
    engine = ReplEngine(
        {"config_version": 8},
        str(cfg_path),
        lambda t, c=None: output.append((t, c)),
    )
    return engine, output


class TestDirectiveIntegration:
    """Verify var_assign directive is loaded and wired through run_directives."""

    def test_var_assign_directive_loaded(self, tmp_path):
        """The var_assign directive should be registered by the builtin loader."""
        # Arrange
        engine, _ = _make_engine(tmp_path)

        # Assert - at least one directive registered
        assert len(engine.directives) >= 1, "directive registered"
        names = [directive.name for directive in engine.directives]
        assert "var_assign" in names, "var_assign specifically"

    def test_run_directives_rewrites_assignment(self, tmp_path):
        """run_directives should rewrite $(VAR) = value to var.set."""
        # Arrange
        engine, _ = _make_engine(tmp_path)

        # Act
        actual = engine.run_directives("$(PORT) = COM7")

        # Assert - rewritten to var.set command
        assert actual.action == "rewrite"
        assert actual.payload == "var.set PORT COM7"

    def test_run_directives_returns_none_for_normal_input(self, tmp_path):
        """run_directives should return 'none' action for non-directive lines."""
        # Arrange
        engine, _ = _make_engine(tmp_path)

        # Act
        actual = engine.run_directives("AT+INFO")

        # Assert - no directive matched
        assert actual.action == "none"

    @pytest.mark.rule("failure-is-failure")
    def test_run_directives_refuses_bare_dollar(self, tmp_path):
        """A bare $VAR = value is refused as an error naming the $(VAR) form, never a warning beside success."""
        # Arrange
        engine, _ = _make_engine(tmp_path)

        # Act
        actual = engine.run_directives("$PORT = COM7")

        # Assert
        assert actual.action == "error", "the line is not run, so it fails"
        assert "$(PORT)" in actual.payload, "suggests correct syntax"

    def test_run_directives_errors_on_empty_value(self, tmp_path):
        """run_directives should return error for $(VAR) = with no value."""
        # Arrange
        engine, _ = _make_engine(tmp_path)

        # Act
        actual = engine.run_directives("$(PORT) =")

        # Assert - error, not sent to device
        assert actual.action == "error"
        assert "requires a value" in actual.payload


class TestCfgContextVars:
    """CFG.PORT / CFG.BAUD_RATE read the v22-nested serial keys, not flat."""

    def test_cfg_port_and_baud_read_nested_serial(self):
        """Port and baud come from the serial section; the integer baud becomes text."""
        # Arrange -- v22 cfg: port/baud_rate live under cfg["serial"].
        cfg = {"serial": {"port": "COM4", "baud_rate": 115200}}
        register_cfg_vars(lambda: "", lambda: cfg, lambda: "")

        # Act
        actual_port = _CONTEXT_VARS["CFG.PORT"]()
        actual_baud = _CONTEXT_VARS["CFG.BAUD_RATE"]()

        # Assert -- not the empty string a flat get("port") would yield
        assert actual_port == "COM4", "CFG.PORT reads cfg['serial']['port']"
        assert actual_baud == "115200", "CFG.BAUD_RATE reads cfg['serial']['baud_rate']"

    def test_cfg_port_empty_when_no_serial_section(self):
        """A cfg with no serial section gives an empty CFG.PORT, not a KeyError."""
        # Arrange -- defensive: a cfg missing the serial section.
        register_cfg_vars(lambda: "", lambda: {}, lambda: "")

        # Act / Assert -- empty string, no KeyError
        actual = _CONTEXT_VARS["CFG.PORT"]()
        assert actual == "", "no serial section -> empty, not a crash"

    def test_every_data_folder_has_its_variable(self, tmp_path):
        """Each folder in folders.FOLDERS has a CFG.<NAME>_DIR naming that folder inside the config's."""
        # Arrange
        cfg_file = tmp_path / "demo" / "demo.cfg"
        register_cfg_vars(lambda: str(cfg_file), lambda: {}, lambda: "")

        # Act
        actual = {folder: _CONTEXT_VARS[folder_var_name(folder)]() for folder in FOLDER_NAMES}

        # Assert
        expected = {folder: str(cfg_file.resolve().parent / folder) for folder in FOLDER_NAMES}
        assert actual == expected, "a data folder without its variable, or one pointing elsewhere"

    def test_the_folder_variables_keep_their_names(self):
        """The names scripts already use still resolve, and firmware/ has one beside them."""
        # Arrange
        register_cfg_vars(lambda: "", lambda: {}, lambda: "")
        expected = {"CFG.RUN_DIR", "CFG.CAP_DIR", "CFG.VIZ_DIR", "CFG.FIRMWARE_DIR"}

        # Act
        actual = expected & set(_CONTEXT_VARS)

        # Assert
        assert actual == expected, "a folder variable a script may name went missing"


class TestUnknownNames:
    """A $(NAME) that names nothing is warned about, with what it likely meant, and the line still runs."""

    def test_only_a_name_that_names_nothing_is_unknown(self):
        """A clock, an escaped reference, an env name and a formatted name are not unknown; a typo is, once."""
        # Act
        actual = unknown_names(_CTX, "$(DATE) \\$(LITERAL) $(env.HOME) $(TIME:%H) $(NOPE) $(NOPE)")

        # Assert
        assert actual == ["NOPE"]

    def test_a_typo_warns_with_the_name_it_meant(self, cli, capsys):
        """/print $(CFG.FIRMWAR_DIR) warns and suggests CFG.FIRMWARE_DIR; the command still runs."""
        # Arrange
        cli._fire_app_start()
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/print $(CFG.FIRMWAR_DIR)")
        out = capsys.readouterr().out

        # Assert
        expected = "Unknown variable: $(CFG.FIRMWAR_DIR) -- did you mean CFG.FIRMWARE_DIR?"
        assert expected in out, out
        assert result.success is True, "a warning, not a refusal: the line runs as typed"

    def test_a_plain_name_set_later_warns_nothing(self, cli, capsys):
        """/repeat var=I sets $(I) each pass, so the outer line's $(I) is no typo: no warning, and it counts."""
        # Arrange
        cli._fire_app_start()
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("/repeat count=2 var=I cmd=/print pass $(I)")
        out = capsys.readouterr().out

        # Assert
        assert "Unknown variable" not in out, out
        assert "pass 1" in out and "pass 2" in out, "the name was set later, as meant"

    def test_a_plain_near_miss_still_warns(self, cli, capsys):
        """A plain name a step from one that exists ($(DAT) for $(DATE)) is a typo: it warns with the name."""
        # Arrange
        cli._fire_app_start()
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("/print $(DAT)")

        # Assert
        assert "Unknown variable: $(DAT) -- did you mean DATE" in capsys.readouterr().out

    def test_a_known_name_warns_nothing(self, cli, capsys):
        """A line whose names all expand prints no warning."""
        # Arrange
        cli._fire_app_start()
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("/print $(CFG.PORT)")

        # Assert
        assert "Unknown variable" not in capsys.readouterr().out


_ENVELOPE = (
    '{"cmd": "/port.baud_rate", "success": true, "error": "", "value": 115200,'
    ' "data": {"baud_rate": 115200, "custom": false, "note": null},'
    ' "output_lines": ["115200"]}'
)
_LISTING = '{"data": [{"name": "welcome.run"}, {"name": "at_demo.run"}]}'


class TestAPathReadsIntoJson:
    """$(R.data.x) reads into a variable that holds JSON, spelled as a captured value is."""

    def test_a_number_expands_as_its_digits(self):
        """$(R.data.baud_rate) in a captured --json envelope is 115200."""
        # Arrange
        _VARS["R"] = _ENVELOPE

        # Act
        actual = expand_vars(_CTX, "baud=$(R.data.baud_rate)")

        # Assert
        assert actual == "baud=115200"

    def test_a_string_in_a_list_expands_without_its_quotes(self):
        """$(L.data.1.name) is the second item's name, as bare text."""
        # Arrange
        _VARS["L"] = _LISTING

        # Act
        actual = expand_vars(_CTX, "$(L.data.1.name)")

        # Assert
        assert actual == "at_demo.run"

    @pytest.mark.rule("value-typed")
    @pytest.mark.parametrize(
        ("ref", "expected"),
        [("R.data.custom", "off"), ("R.success", "on"), ("R.data.note", "")],
        ids=["false", "true", "null"],
    )
    def test_a_boolean_or_null_is_spelled_as_a_capture_is(self, ref, expected):
        """A JSON boolean expands to on/off and null to nothing, the REPL's one spelling."""
        # Arrange
        _VARS["R"] = _ENVELOPE

        # Act
        actual = expand_vars(_CTX, f"[$({ref})]")

        # Assert
        assert actual == f"[{expected}]"

    def test_an_object_expands_as_compact_json(self):
        """$(R.data) is the object as JSON text, as the envelope itself spells it."""
        # Arrange
        _VARS["R"] = _ENVELOPE

        # Act
        actual = expand_vars(_CTX, "$(R.data)")

        # Assert
        assert json.loads(actual) == {"baud_rate": 115200, "custom": False, "note": None}
        assert actual == '{"baud_rate": 115200, "custom": false, "note": null}'

    def test_the_whole_variable_still_expands_whole(self):
        """$(R) is the envelope as it was captured."""
        # Arrange
        _VARS["R"] = _ENVELOPE

        # Act
        actual = expand_vars(_CTX, "$(R)")

        # Assert
        assert actual == _ENVELOPE

    def test_a_parameter_dereference_reads_the_path_too(self):
        """$(*R.data.baud_rate) as a parameter token resolves through the same reader."""
        # Arrange
        _VARS["R"] = _ENVELOPE

        # Act
        actual = deref_ref(_CTX, "R.data.baud_rate")

        # Assert
        assert actual == "115200"

    def test_a_path_that_reads_is_not_unknown(self):
        """unknown_names passes a path that reads and keeps one that leads nowhere."""
        # Arrange
        _VARS["R"] = _ENVELOPE

        # Act
        actual = unknown_names(_CTX, "$(R.data.baud_rate) $(R.data.speed)")

        # Assert
        assert actual == ["R.data.speed"]

    @pytest.mark.parametrize(
        ("variable", "text", "ref", "reason"),
        [
            ("R", _ENVELOPE, "R.data.speed", "no field speed"),
            ("L", _LISTING, "L.data.first", "L.data is a list: use a position, 0 to 1"),
            ("T", "+TEMP: 22.4C", "T.x", "T is a value, not JSON"),
        ],
        ids=["no-field", "list-position", "not-json"],
    )
    def test_a_path_that_leads_nowhere_warns_and_runs_as_typed(
        self, cli, capsys, variable, text, ref, reason
    ):
        """/print $(R.data.speed) warns where the path stopped, and prints the reference as typed."""
        # Arrange
        user_vars(cli.repl.ctx)[variable] = text
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full(f"/print $({ref})")
        out = capsys.readouterr().out

        # Assert
        assert f"$({ref}): {reason}" in out, out
        assert "Unknown variable" not in out, "the variable is known; its path is not"
        assert out.splitlines()[-1].strip() == f"$({ref})", "the line runs as typed"
        assert result.success is True, "a warning, not a refusal"

    def test_a_dot_after_a_built_in_is_a_misspelled_name(self, cli, capsys):
        """$(CFG.NOPE) is an unknown name, never a path into $(CFG): a built-in holds text, not JSON."""
        # Arrange -- $(CFG) as a session has it (TerminalHost registers it at start)
        set_context_var("CFG", lambda: "rig")
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("/print $(CFG.NOPE)")
        out = capsys.readouterr().out

        # Assert
        assert "Unknown variable: $(CFG.NOPE)" in out, out
        assert "not JSON" not in out, "a path reads only into a variable you set"

    def test_a_near_miss_of_a_dotted_name_still_says_what_it_meant(self, cli, capsys):
        """With a variable PORT set, $(PORT.STAT) is still a typo of PORT.STATE, and says so."""
        # Arrange
        cli._fire_app_start()
        user_vars(cli.repl.ctx)["PORT"] = "COM7"
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("/print $(PORT.STAT)")
        out = capsys.readouterr().out

        # Assert
        assert "Unknown variable: $(PORT.STAT) -- did you mean PORT.STATE" in out, out
        assert "not JSON" not in out, "a near miss is a typo, not a path"


class TestVarListing:
    """Bare /var is a table of every variable (registry list-one-format); its JSON is the snapshot, one mapping per kind."""

    def test_the_listing_is_a_table_of_every_kind(self, cli, capsys):
        """Each row is a name, its kind and its value; user variables come first, in the value too."""
        # Arrange
        cli._fire_app_start()
        cli.repl.dispatch_full("/var.set GOLD 42")
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/var")
        rows = [line.split(maxsplit=2) for line in capsys.readouterr().out.splitlines()]

        # Assert
        assert ["NAME", "KIND", "VALUE"] in rows, "the table's header"
        assert ["GOLD", "user", "42"] in rows, "a user variable"
        assert ["PORT.NAME", "context", "DEMO"] in rows, "a context variable, read when listed"
        assert any(row[:2] == ["DATE", "dynamic"] for row in rows), "the clock says which time"
        assert result.value == len(rows) - 3, (
            "the value counts the table's rows (title, header, dashes aside)"
        )

    def test_one_name_is_a_record_with_its_kind(self, cli, capsys):
        """/var NAME is a record page shaped like one row of the table: name, kind, value; the line is $(NAME) = value."""
        # Arrange
        cli._fire_app_start()
        cli.repl.dispatch_full("/var.set GOLD 42")
        capsys.readouterr()

        # Act
        user = cli.repl.dispatch_full("/var GOLD")
        context = cli.repl.dispatch_full("/var PORT.NAME")
        out = capsys.readouterr().out

        # Assert
        assert user.data == {"name": "GOLD", "kind": "user", "value": "42"}
        assert (user.value, context.data["kind"]) == ("42", "context")
        assert "$(GOLD) = 42" in out, "the one line a person reads"

    @pytest.mark.rule("view-is-the-answer")
    def test_one_name_shows_at_quiet(self, cli, capsys):
        """The variable's line is the answer, so .quiet prints it."""
        cli.repl.dispatch_full("/var.set GOLD 42")
        capsys.readouterr()
        cli.repl.dispatch_full("/var.quiet GOLD")
        assert "$(GOLD) = 42" in capsys.readouterr().out

    def test_one_names_json_is_the_record_alone(self, cli, capsys):
        """--json on one name carries the record as data and no printed line beside it."""
        cli.repl.dispatch_full("/var.set GOLD 42")
        capsys.readouterr()
        cli.repl.dispatch_full("/var GOLD --json")
        envelope = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert envelope["data"] == {"name": "GOLD", "kind": "user", "value": "42"}
        assert envelope["output_lines"] == [], "the facts ride once, as data"

    def test_an_undefined_name_fails_naming_the_closest(self, cli, capsys):
        """A name nothing defines fails with the standard phrasing and a did-you-mean over the names that exist."""
        # Arrange
        cli.repl.dispatch_full("/var.set GOLD 42")
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/var GOLF")

        # Assert
        assert result.success is False
        assert result.error == "Unknown variable: $(GOLF) -- did you mean GOLD?"
        assert capsys.readouterr().out.count("Unknown variable") == 1, "reported once, by dispatch"

    def test_the_json_answer_is_the_snapshot(self, cli, capsys):
        """--json answers with one name-to-value mapping per kind, so an agent looks a name up."""
        # Arrange
        cli._fire_app_start()
        cli.repl.dispatch_full("/var.set GOLD 42")
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("/var --json")
        envelope = json.loads(capsys.readouterr().out.strip().splitlines()[-1])

        # Assert
        data = envelope["data"]
        assert set(data) == {"user", "launch", "datetime", "context"}
        assert data["user"] == {"GOLD": "42"}
        assert data["context"]["PORT.NAME"] == "DEMO"


@pytest.mark.rule("value-typed")
class TestCaptureSpellsTypedValues:
    """A command's typed value is captured as text, spelled once at the REPL's boundary."""

    @pytest.mark.parametrize(
        ("value", "expected"),
        [(7, "7"), (True, "on"), (False, "off"), (2.5, "2.5")],
        ids=["int", "true", "false", "float"],
    )
    def test_a_typed_value_lands_in_the_variable_as_text(self, cli, capsys, value, expected):
        """$(X) <- cmd stores the spelled value, so $(X) expands to digits or on/off, never True/7 as repr."""
        # Arrange -- a command whose value is typed, as a count or a switch is
        cli.repl.register_plugin(
            PluginInfo(
                name="probe",
                args="",
                help="h",
                handler=lambda ctx, args: CmdResult.ok(value=value),
            )
        )
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/var.capture X cmd=/probe")
        cli.repl.dispatch_full("/print $(X)")

        # Assert
        assert result.success is True, result.error
        assert user_vars(cli.repl.ctx)["X"] == expected, "the variable holds text"
        assert capsys.readouterr().out.splitlines()[-1].strip() == expected


class TestTheTypoWarningShowsAtQuiet:
    @pytest.mark.rule("answer-text-on-result")
    def test_an_unknown_name_is_warned_at_quiet(self, cli, capsys):
        """At a quiet session a dotted name nothing defines is still warned about, as an MCP agent needs."""
        # Arrange -- $(CFG) as a session has it (TerminalHost registers it at start)
        set_context_var("CFG", lambda: "rig")
        cli.repl.dispatch_full("/term.output quiet")
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("/print x$(CFG.NOPE)y")

        # Assert
        assert "Unknown variable: $(CFG.NOPE)" in capsys.readouterr().out


@pytest.mark.rule("capture-reads-the-flag")
class TestCaptureKeeps:
    """$(X) <- line keeps what the line's own output flag asks for."""

    def test_bare_keeps_the_value(self, cli):
        """With no flag the variable holds the command's value, not the line it prints at normal."""
        # Act
        cli.repl.dispatch_full("$(N) <- /var.clear")

        # Assert
        assert user_vars(cli.repl.ctx)["N"] == "0", "the count, not the sentence"

    def test_a_level_flag_keeps_the_value(self, cli):
        """A level flag sets only how the line runs: the variable still holds the value, not that level's text."""
        # Act
        cli.repl.dispatch_full("$(N) <- /var.clear --normal")

        # Assert
        assert user_vars(cli.repl.ctx)["N"] == "0", "the count, not the sentence"

    def test_no_value_keeps_the_page(self, cli):
        """A status page with no value is kept as the page it prints at quiet."""
        # Act
        cli.repl.dispatch_full("$(J) <- /term.json_fmt")

        # Assert
        rows = user_vars(cli.repl.ctx)["J"].splitlines()
        actual = [row.split(":")[0] for row in rows]
        assert actual == ["highlight", "indent   "], "both rows of the page, flush"

    def test_a_page_shows_below_its_name(self, cli, capsys):
        """A value of several lines is shown under $(NAME) =, every row indented alike."""
        # Arrange
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("$(J) <- /term.json_fmt")

        # Assert
        actual = capsys.readouterr().out.splitlines()[-3:]
        expected = ["  $(J) =", "    highlight: on", "    indent   : 2"]
        assert actual == expected

    @pytest.mark.rule("command-arg-keeps-its-flags")
    def test_json_keeps_the_envelope(self, cli):
        """--json after the captured command keeps its envelope, one line, with the value typed."""
        # Act
        cli.repl.dispatch_full("$(E) <- /port.baud_rate --json")

        # Assert
        text = user_vars(cli.repl.ctx)["E"]
        envelope = json.loads(text)
        assert "\n" not in text, "one line"
        assert (envelope["cmd"], envelope["value"]) == ("/port.baud_rate", 115200)

    def test_a_failed_json_capture_keeps_its_envelope(self, cli):
        """--json keeps a failed line's envelope, success false, in place of the old value; the capture still fails."""
        # Arrange
        cli.repl.dispatch_full("$(E) <- /print old")

        # Act
        result = cli.repl.dispatch_full("$(E) <- /cfg nosuchkey --json")

        # Assert
        envelope = json.loads(user_vars(cli.repl.ctx)["E"])
        actual = (result.success, envelope["cmd"], envelope["success"], envelope["error"])
        expected = (False, "/cfg nosuchkey", False, result.error)
        assert actual == expected

    def test_a_failed_capture_leaves_the_variable_as_it_was(self, cli):
        """Without --json a failed line has no value, so the variable keeps what it held."""
        # Arrange
        cli.repl.dispatch_full("$(E) <- /print old")

        # Act
        result = cli.repl.dispatch_full("$(E) <- /cfg nosuchkey")

        # Assert
        assert (result.success, user_vars(cli.repl.ctx)["E"]) == (False, "old")

    @pytest.mark.rule("command-arg-keeps-its-flags")
    def test_the_line_is_kept_as_written(self, cli):
        """The captured line keeps its spacing around =, as typed."""
        # Act
        cli.repl.dispatch_full("$(P) <- /print a = b")

        # Assert
        assert user_vars(cli.repl.ctx)["P"] == "a = b"


class TestPortContextVars:
    """PORT.STATE and PORT.NAME read the port as it is when expanded, in every frontend's host."""

    def _port_vars(self, cli) -> list[str]:
        """The two values as a script would capture them."""
        return [
            cli.repl.dispatch_full("/var PORT.STATE").value,
            cli.repl.dispatch_full("/var PORT.NAME").value,
        ]

    def test_they_follow_a_disconnect_and_a_reconnect(self, cli):
        """Connected names the open port, a disconnect empties the name, and a reconnect brings it back."""
        # Arrange
        cli._fire_app_start()

        # Act
        connected = self._port_vars(cli)
        cli.repl.dispatch_full("/port.disconnect")
        closed = self._port_vars(cli)
        cli.repl.dispatch_full("/port.connect")
        reopened = self._port_vars(cli)

        # Assert
        assert connected == ["connected", "DEMO"]
        assert closed == ["disconnected", ""], "no name for a port that is not open"
        assert reopened == ["connected", "DEMO"], "a reconnect is seen, not the earlier state"

    def test_the_name_is_the_port_a_serial_number_opened(self, cli):
        """A config that connects by USB serial number still gets the OS port name, beside CFG.PORT's spec."""
        # Arrange
        cli._fire_app_start()
        cli.repl.dispatch_full("/port.disconnect")

        # Act
        cli.repl.dispatch_full("/port.connect TERMAPY-DEMO")
        actual = [
            cli.repl.dispatch_full("/var PORT.NAME").value,
            cli.repl.dispatch_full("/var CFG.PORT").value,
        ]

        # Assert
        assert actual == ["DEMO", "TERMAPY-DEMO"], (
            "the open port's name, while the config keeps the serial number"
        )

    def test_every_port_fact_has_its_variable_and_no_probe_does(self, cli):
        """Each setting, modem line and unprobed chip field is a PORT variable; in_use and permissions are not."""
        # Arrange
        cli._fire_app_start()
        facts = (*PORT_SETTINGS, *SIGNAL_LINES, *UNPROBED_CHIP_FIELDS)
        expected = {"PORT.STATE", "PORT.NAME", *(port_var_name(fact) for fact in facts)}

        # Act
        actual = {name for name in _CONTEXT_VARS if name.startswith("PORT.")}

        # Assert
        assert actual == expected, "a port fact without its variable, or one nobody named"
        assert not actual & {port_var_name(fact) for fact in PROBED_CHIP_FIELDS}, (
            "a probed field would make reading a variable open a port"
        )

    def test_the_demo_port_reads_as_port_info_shows_it(self, cli):
        """While connected the variables hold the open port's settings, lines and chip, as text."""
        # Arrange
        cli._fire_app_start()

        # Act
        context = snapshot(cli.repl.ctx)["context"]
        actual = {
            name: context[name]
            for name in (
                "PORT.BAUD_RATE",
                "PORT.PARITY",
                "PORT.DTR",
                "PORT.RI",
                "PORT.SERIAL_NUMBER",
            )
        }

        # Assert
        expected = {
            "PORT.BAUD_RATE": "115200",
            "PORT.PARITY": "N",
            "PORT.DTR": "1",
            "PORT.RI": "0",
            "PORT.SERIAL_NUMBER": "TERMAPY-DEMO",
        }
        assert actual == expected

    def test_all_but_the_state_are_empty_when_no_port_is_open(self, cli):
        """After a disconnect every PORT variable but PORT.STATE is empty: none looks a port up."""
        # Arrange
        cli._fire_app_start()
        cli.repl.dispatch_full("/port.disconnect")

        # Act
        context = snapshot(cli.repl.ctx)["context"]
        actual = {name: value for name, value in context.items() if name.startswith("PORT.")}

        # Assert
        assert actual.pop("PORT.STATE") == "disconnected"
        assert set(actual.values()) == {""}, f"a fact of a port that is not open: {actual}"


# ── resolve_one ──────────────────────────────────────────────────────────────


class TestResolveOne:
    """Tests for the resolve_one function (shared resolution logic)."""

    def test_resolve_user_var(self):
        """A user variable resolves to its stored value."""
        # Arrange
        _VARS["PORT"] = "COM7"

        # Act
        actual = resolve_one(_CTX, "PORT", None)

        # Assert
        assert actual == "COM7", "user variable resolved"

    def test_resolve_unknown_returns_none(self):
        """An unknown name returns None, letting callers leave the reference literal."""
        # Act
        actual = resolve_one(_CTX, "UNKNOWN", None)

        # Assert
        assert actual is None, "unknown variable returns None"

    def test_resolve_with_datetime_format(self):
        """A datetime var with a strftime spec resolves to the formatted clock value."""
        # Act -- format suffix on a datetime var
        actual = resolve_one(_CTX, "DATETIME", "%Y%m%d")

        # Assert
        assert actual is not None and len(actual) >= 8, (
            "datetime var with format suffix is resolved"
        )
        assert actual.isdigit(), "datetime with %Y%m%d format is all digits"

    def test_resolve_datetime_format_on_non_datetime_returns_none(self):
        """A format spec on a user var returns None, not the unformatted value."""
        # Arrange
        _VARS["PORT"] = "COM7"

        # Act -- format suffix is only meaningful on datetime vars
        actual = resolve_one(_CTX, "PORT", "%Y")

        # Assert
        assert actual is None, "format suffix on a non-datetime var returns None"

    def test_resolve_context_var(self):
        """A registered context var resolves by calling its callable."""
        # Arrange
        from termapy.variables import set_context_var

        set_context_var("TEST_CTX", lambda: "ctx_value")

        # Act
        actual = resolve_one(_CTX, "TEST_CTX", None)

        # Assert
        assert actual == "ctx_value", "context variable resolved"


# ── deref_ref: the $(*NAME) resolver ─────────────────────────────────────────


class TestDerefRef:
    """``deref_ref`` is the arity-1 counterpart to ``expand_vars``' splice.

    It resolves the INNER text of one ``$(*NAME)`` reference; the token
    grammar itself lives in ``plugins/params.py`` (argument grammar belongs
    to the param binder), so these tests cover resolution only.
    """

    def test_resolves_user_var(self):
        """A hex payload stored in a user var comes back as the stored string."""
        # Arrange
        _VARS["p1"] = "010300000002c40b"

        # Act
        actual = deref_ref(_CTX, "p1")

        # Assert
        assert actual == "010300000002c40b", "user variable resolves"

    def test_unknown_name_returns_none(self):
        """An undefined name is None, which the binder makes an error, never a literal."""
        # Act / Assert -- None is the signal params.resolve_deref turns into
        # "unknown variable: 'nope'"; it must not fall back to a literal
        assert deref_ref(_CTX, "nope") is None, "undefined name resolves to None"

    def test_value_with_spaces_returned_whole(self):
        """A spaced value returns intact, so the binder passes it as one argument."""
        # Arrange -- the case the whole feature exists for
        _VARS["spaced"] = "01 03 00 00 00 0a c5 cd"

        # Act
        actual = deref_ref(_CTX, "spaced")

        # Assert
        assert actual == "01 03 00 00 00 0a c5 cd", (
            "interior spacing is preserved verbatim -- the binder treats the "
            "result as one argument, so it cannot fork"
        )

    def test_value_with_newline_returned_whole(self):
        """Embedded newlines survive; this is the only way to put one in an argument."""
        # Arrange
        _VARS["multi"] = "line1\nline2"

        # Act / Assert
        assert deref_ref(_CTX, "multi") == "line1\nline2", (
            "a newline survives; $(*NAME) is the only way to put one in an argument"
        )

    def test_empty_value_is_not_none(self):
        """An empty value returns an empty string, distinct from undefined (None)."""
        # Arrange -- an empty value must stay distinguishable from "undefined",
        # since None means error and "" means a present, empty argument
        _VARS["empty"] = ""

        # Act
        actual = deref_ref(_CTX, "empty")

        # Assert
        assert actual == "", "empty value resolves to empty string, not None"

    def test_fmt_suffix_on_datetime_var(self):
        """A :fmt suffix splits at the first colon, as in $(NAME:fmt) expansion."""
        # Act -- ":fmt" splits on the FIRST colon, same rule as $(NAME:fmt)
        actual = deref_ref(_CTX, "DATETIME:%Y%m%d")

        # Assert
        assert actual is not None and actual.isdigit(), (
            "datetime var with a format suffix resolves through deref_ref"
        )

    def test_fmt_suffix_on_non_datetime_returns_none(self):
        """A :fmt suffix on a non-datetime var does not resolve, matching expand_vars."""
        # Arrange
        _VARS["plain"] = "value"

        # Act / Assert -- parity with expand_vars: :fmt is datetime-only
        assert deref_ref(_CTX, "plain:%Y") is None, (
            "a format suffix on a non-datetime var does not resolve"
        )

    def test_resolved_value_is_not_rescanned(self):
        """A value that looks like $(other) returns verbatim and is never re-expanded."""
        # Arrange -- a value that LOOKS like another reference
        _VARS["indirect"] = "$(p1)"
        _VARS["p1"] = "resolved"

        # Act
        actual = deref_ref(_CTX, "indirect")

        # Assert -- returned verbatim; the binder never re-scans it
        assert actual == "$(p1)", "a resolved value is data, never re-expanded"


# ── snapshot ─────────────────────────────────────────────────────────────────


class TestSnapshot:
    """The structured view of the whole namespace (serves /var's data)."""

    def test_namespaces_and_resolution(self):
        """Exactly four namespaces, with context callables resolved to their values."""
        # Arrange
        from termapy.variables import set_context_var, snapshot

        _VARS["PORT"] = "COM9"
        set_context_var("SNAP_TEST", lambda: "ctx_value")

        # Act
        actual = snapshot(_CTX)

        # Assert
        actual_namespaces = set(actual.keys())
        expected_namespaces = {"user", "launch", "datetime", "context"}
        assert actual_namespaces == expected_namespaces, "one sub-dict per namespace, no extras"
        assert actual["user"] == {"PORT": "COM9"}, "user vars pass through"
        assert actual["context"]["SNAP_TEST"] == "ctx_value", (
            "context callables are resolved, not returned as callables"
        )
        # Value not pinned: FRONT_END is module-global session state that
        # sibling frontend/MCP tests legitimately set on this worker.
        assert "FRONT_END" in actual["launch"], "launch namespace present in the snapshot"
        assert actual["datetime"]["DATE"], "datetime vars arrive formatted, not empty"

    def test_session_moment_appears_only_once_frozen(self):
        """SESSION_* is absent from the datetime namespace until the moment is frozen."""
        # Arrange -- no SESSION frozen (autouse fixture cleared it)
        from termapy.variables import set_start_time_vars, snapshot

        # Act / Assert
        before = snapshot(_CTX)
        assert "SESSION_DATE" not in before["datetime"], (
            "SESSION_* absent until a top-level script freezes the moment"
        )
        set_start_time_vars()
        after = snapshot(_CTX)
        assert "SESSION_DATE" in after["datetime"], (
            "freezing the moment surfaces SESSION_* in the snapshot"
        )
