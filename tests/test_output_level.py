"""Tests for the output-level dial: levels, channel gating, suffix/flag dispatch."""

from __future__ import annotations

import json

import pytest

from termapy.plugins import (
    DEFAULT_OUTPUT_LEVEL,
    LEVEL_FLAGS,
    OUTPUT_LEVELS,
    CmdResult,
    Command,
    PluginContext,
    PluginInfo,
    parse_output_level,
)
from termapy.repl import ReplEngine, _strip_level_flags

# ── parse_output_level / constants ────────────────────────────────────────────


class TestParseOutputLevel:
    def test_canonical_names(self):
        """Every name in OUTPUT_LEVELS parses back to itself."""
        for name in OUTPUT_LEVELS:
            actual = parse_output_level(name)
            assert actual == name, "canonical name passes through"

    def test_case_insensitive(self):
        """Level names are matched case-insensitively and returned lowercase."""
        actual = parse_output_level("VERBOSE")
        expected = "verbose"
        assert actual == expected, "uppercase normalized"

    def test_unknown_returns_none(self):
        """An unknown level name yields None so callers can report it, not a default."""
        actual = parse_output_level("loud")
        assert actual is None, "unknown level returns None"

    def test_default_is_normal(self):
        """The out-of-the-box output level is normal."""
        actual = DEFAULT_OUTPUT_LEVEL
        expected = "normal"
        assert actual == expected, "default level is normal"

    def test_levels_are_ordered(self):
        """OUTPUT_LEVELS runs quietest to loudest; the tuple order is the gating rank."""
        # The tuple order encodes rank: silent < quiet < normal < verbose.
        actual = OUTPUT_LEVELS
        expected = ("silent", "quiet", "normal", "verbose")
        assert actual == expected, "levels listed quietest-to-loudest"


# ── ctx channel gating ────────────────────────────────────────────────────────


@pytest.fixture
def ctx_with_writes():
    """PluginContext that captures writes."""
    from termapy.plugins import IOHandle

    writes: list[tuple[str, str | None]] = []
    ctx = PluginContext(io=IOHandle(_write=lambda text, color=None: writes.append((text, color))))
    return ctx, writes


@pytest.fixture
def ctx_with_markup_writes():
    """PluginContext that captures both _write and _write_markup, tagged."""
    from termapy.plugins import IOHandle

    writes: list[tuple[str, str, str | None]] = []
    ctx = PluginContext(
        io=IOHandle(
            _write=lambda text, color=None: writes.append(("text", text, color)),
            _write_markup=lambda text: writes.append(("markup", text, None)),
        )
    )
    return ctx, writes


class TestChannelGating:
    """Each level shows the right channels."""

    @pytest.mark.parametrize(
        "level,result_shown,output_shown,status_shown",
        [
            ("silent", False, False, False),
            ("quiet", True, False, False),
            ("normal", True, True, False),
            ("verbose", True, True, True),
        ],
    )
    def test_channels_for_level(
        self, ctx_with_writes, level, result_shown, output_shown, status_shown
    ):
        """result, output and status each appear from their own level up, and not below."""
        # Arrange
        ctx, writes = ctx_with_writes
        ctx.ns("flags")["output_level"] = level

        # Act
        ctx.io.result("ANSWER")
        ctx.io.output("DATA")
        ctx.io.status("CHATTER")

        # Assert
        texts = [t for t, _ in writes]
        actual_result = "ANSWER" in texts
        actual_output = "DATA" in texts
        actual_status = "CHATTER" in texts
        assert actual_result == result_shown, f"result at {level}"
        assert actual_output == output_shown, f"output at {level}"
        assert actual_status == status_shown, f"status at {level}"

    def test_call_level_overrides_global(self, ctx_with_writes):
        """A per-call level beats the global one, so verbose shows status under normal."""
        # Arrange
        ctx, writes = ctx_with_writes
        ctx.ns("flags")["output_level"] = "normal"
        ctx._call_level = "verbose"

        # Act
        ctx.io.status("CHATTER")

        # Assert -- per-call override wins.
        texts = [t for t, _ in writes]
        assert "CHATTER" in texts, "verbose override shows status"

    def test_default_when_unset(self, ctx_with_writes):
        """With no flag or override, ctx.output_level falls back to the default."""
        # Arrange -- no flag, no override; falls back to DEFAULT_OUTPUT_LEVEL.
        ctx, writes = ctx_with_writes

        # Act
        actual = ctx.output_level

        # Assert
        expected = DEFAULT_OUTPUT_LEVEL
        assert actual == expected, "ctx.output_level falls back to default"


class TestMarkupChannelGating:
    """The markup-rendering variants gate at the same ranks as the plain ones."""

    @pytest.mark.parametrize(
        "level,result_shown,output_shown,status_shown",
        [
            ("silent", False, False, False),
            ("quiet", True, False, False),
            ("normal", True, True, False),
            ("verbose", True, True, True),
        ],
    )
    def test_markup_channels_for_level(
        self,
        ctx_with_markup_writes,
        level,
        result_shown,
        output_shown,
        status_shown,
    ):
        """The _markup channels gate at the same levels as their plain twins."""
        # Arrange
        ctx, writes = ctx_with_markup_writes
        ctx.ns("flags")["output_level"] = level

        # Act
        ctx.io.result_markup("[green]ANSWER[/]")
        ctx.io.output_markup("[dim]DATA[/]")
        ctx.io.status_markup("[yellow]CHATTER[/]")

        # Assert -- markup variant entries are tagged "markup"; assert by text.
        texts = [t for kind, t, _ in writes if kind == "markup"]
        actual_result = "[green]ANSWER[/]" in texts
        actual_output = "[dim]DATA[/]" in texts
        actual_status = "[yellow]CHATTER[/]" in texts
        assert actual_result == result_shown, (
            f"result_markup at {level}: expected {result_shown}, got {actual_result}"
        )
        assert actual_output == output_shown, (
            f"output_markup at {level}: expected {output_shown}, got {actual_output}"
        )
        assert actual_status == status_shown, (
            f"status_markup at {level}: expected {status_shown}, got {actual_status}"
        )

    def test_markup_channels_route_through_write_markup(self, ctx_with_markup_writes):
        """output_markup reaches _write_markup and never the plain _write."""
        # Arrange -- normal level so output_markup fires.
        ctx, writes = ctx_with_markup_writes
        ctx.ns("flags")["output_level"] = "normal"

        # Act
        ctx.io.output_markup("[red]X[/]")

        # Assert -- the markup callback should have fired, not the plain one.
        kinds = [k for k, _, _ in writes]
        assert "markup" in kinds, "output_markup routes through _write_markup"
        assert "text" not in kinds, "output_markup does NOT use _write"


# ── _strip_level_flags ────────────────────────────────────────────────────────


class TestStripLevelFlags:
    def test_text_without_a_level_flag_comes_back_unchanged(self):
        """Spacing survives when there is no flag to take out: a device line's indent is its content."""
        actual = _strip_level_flags("  print('a  b')")
        assert actual == ("  print('a  b')", None), "no flag, no re-spacing"

    def test_strips_known_flag(self):
        """A --level flag mid-args is removed and the remaining args rejoined."""
        actual_args, actual_level = _strip_level_flags("foo --silent bar")
        expected_args = "foo bar"
        expected_level = "silent"
        assert actual_args == expected_args, "flag removed from args"
        assert actual_level == expected_level, "level captured"

    def test_no_flag_returns_none(self):
        """Args with no level flag report no level, leaving the global in force."""
        _, actual_level = _strip_level_flags("foo bar")
        assert actual_level is None, "no level flag means no level"

    def test_empty_args(self):
        """Empty args round-trip as empty with no level."""
        actual_args, actual_level = _strip_level_flags("")
        assert actual_args == "", "empty args round-trip"
        assert actual_level is None, "no level for empty args"

    def test_all_levels_recognized(self):
        """Every LEVEL_FLAGS entry is recognized and maps to its level."""
        for flag, level in LEVEL_FLAGS.items():
            _, actual = _strip_level_flags(f"cmd {flag}")
            assert actual == level, f"{flag} maps to {level}"

    def test_last_wins_on_duplicate(self):
        """When two level flags appear, the later one wins."""
        _, actual = _strip_level_flags("cmd --quiet --verbose")
        expected = "verbose"
        assert actual == expected, "later flag wins on duplicate"


# ── ReplEngine: suffix and flag dispatch ──────────────────────────────────────


@pytest.fixture
def eng_with_test_command(tmp_path):
    """Engine with a test command that calls all three channels."""
    cfg = {"port": "COM4", "baud_rate": 115200, "eol": "\r"}
    config_path = tmp_path / "sub" / "test.cfg"
    config_path.parent.mkdir()
    config_path.write_text(json.dumps(cfg))
    for sub in ("plugin", "ss", "run"):
        (config_path.parent / sub).mkdir(exist_ok=True)
    writes: list[tuple[str, str | None]] = []
    eng = ReplEngine(cfg, str(config_path), lambda t, c=None: writes.append((t, c)))
    eng.ctx.ns("flags")["output_level"] = "normal"  # default

    def _handler(ctx: PluginContext, args: str) -> CmdResult:
        ctx.io.result("R")
        ctx.io.output("O")
        ctx.io.status("S")
        return CmdResult.ok(value="VALUE")

    cmd = Command(name="probe", help="test", handler=_handler)
    eng._plugins["probe"] = PluginInfo(
        name="probe",
        args="",
        help="test",
        handler=_handler,
        flags={},
        needs=cmd.needs,
    )
    return eng, writes


class TestLevelSuffixDispatch:
    """`/cmd.<level>` overrides the level for that one call."""

    def test_quiet_suffix_shows_only_result(self, eng_with_test_command):
        """The .quiet suffix keeps the result and drops output and status."""
        # Arrange
        eng, writes = eng_with_test_command

        # Act
        eng.dispatch("probe.quiet")

        # Assert
        texts = [t for t, _ in writes]
        assert "R" in texts, "result shown at quiet"
        assert "O" not in texts, "output suppressed at quiet"
        assert "S" not in texts, "status suppressed at quiet"

    def test_silent_suffix_shows_nothing(self, eng_with_test_command):
        """The .silent suffix writes nothing but still returns CmdResult.value for scripts."""
        # Arrange
        eng, writes = eng_with_test_command

        # Act
        result = eng.dispatch("probe.silent")

        # Assert
        actual_count = len(writes)
        assert actual_count == 0, "silent suppresses every channel"
        # Value still flows through CmdResult for scripting.
        assert result.value == "VALUE", "silent preserves CmdResult.value"

    def test_verbose_suffix_shows_status(self, eng_with_test_command):
        """The .verbose suffix lets status chatter through."""
        # Arrange
        eng, writes = eng_with_test_command

        # Act
        eng.dispatch("probe.verbose")

        # Assert
        texts = [t for t, _ in writes]
        assert "S" in texts, "status shown at verbose"

    def test_global_unaffected_by_suffix(self, eng_with_test_command):
        """A suffix lasts one call; the next bare call is back at the global level."""
        # Arrange
        eng, writes = eng_with_test_command
        eng.dispatch("probe.silent")

        # Act -- a follow-up call without suffix uses global (normal).
        writes.clear()
        eng.dispatch("probe")

        # Assert
        texts = [t for t, _ in writes]
        assert "R" in texts, "follow-up call back to normal"
        assert "O" in texts, "follow-up call back to normal"


class TestLevelFlagDispatch:
    """`/cmd --<level>` overrides the level for that one call."""

    def test_quiet_flag(self, eng_with_test_command):
        """The --quiet flag gates like the .quiet suffix: result only."""
        # Arrange
        eng, writes = eng_with_test_command

        # Act
        eng.dispatch("probe --quiet")

        # Assert
        texts = [t for t, _ in writes]
        assert "R" in texts, "result shown at quiet flag"
        assert "O" not in texts, "output suppressed at quiet flag"

    def test_silent_flag(self, eng_with_test_command):
        """The --silent flag suppresses every channel like the .silent suffix."""
        # Arrange
        eng, writes = eng_with_test_command

        # Act
        eng.dispatch("probe --silent")

        # Assert
        actual = len(writes)
        expected = 0
        assert actual == expected, "silent flag suppresses every channel"

    def test_conflicting_suffix_and_flag_errors(self, eng_with_test_command):
        """A suffix and flag naming different levels is a Conflicting error, not a pick."""
        # Arrange
        eng, writes = eng_with_test_command

        # Act -- .quiet suffix + --silent flag disagree.
        result = eng.dispatch("probe.quiet --silent")

        # Assert
        assert not result.success, "conflicting suffix+flag fails"
        actual = result.error or ""
        assert "Conflicting" in actual, "error message names the conflict"


def _envelopes(writes: list[tuple[str, str | None]]) -> list[dict]:
    """The JSON envelopes among the written lines, each without its timing."""
    found = []
    for text, _ in writes:
        if text.lstrip().startswith("{"):
            envelope = json.loads(text)
            envelope.pop("elapsed_s", None)
            found.append(envelope)
    return found


class TestJsonSuffixDispatch:
    """`/cmd.json` is `/cmd --json`, as `/cmd.quiet` is `/cmd --quiet`."""

    def test_the_suffix_answers_as_the_flag_does(self, eng_with_test_command):
        """probe.json prints the same one envelope probe --json prints, and nothing beside it."""
        # Arrange
        eng, writes = eng_with_test_command
        eng.dispatch("probe --json")
        expected = _envelopes(writes)
        flag_lines = len(writes)
        writes.clear()

        # Act
        eng.dispatch("probe.json")

        # Assert
        assert _envelopes(writes) == expected, "the same envelope, cmd named without the suffix"
        assert len(writes) == flag_lines == 1, "only the envelope prints"

    @pytest.mark.parametrize("name", ["probe.json.quiet", "probe.quiet.json"])
    def test_a_level_suffix_combines_in_either_order(self, eng_with_test_command, name):
        """A level and .json on one name, in either order, mean --json --quiet."""
        # Arrange
        eng, writes = eng_with_test_command
        eng.dispatch("probe --json --quiet")
        expected = _envelopes(writes)
        writes.clear()

        # Act
        eng.dispatch(name)

        # Assert
        assert _envelopes(writes) == expected

    def test_a_command_named_with_json_keeps_its_name(self, eng_with_test_command):
        """A registered probe.json runs as itself: the suffix is read only when no command claims the name."""
        # Arrange
        eng, writes = eng_with_test_command

        def _real(ctx: PluginContext, args: str) -> CmdResult:
            """The command that owns the name probe.json."""
            return CmdResult.ok(value="REAL")

        eng._plugins["probe.json"] = PluginInfo(
            name="probe.json", args="", help="test", handler=_real, flags={}
        )

        # Act
        result = eng.dispatch("probe.json")

        # Assert
        assert result.value == "REAL", "the command of that name ran"
        assert _envelopes(writes) == [], "and answered as itself, not as JSON"

    def test_an_unknown_name_is_not_stripped(self, eng_with_test_command):
        """nosuch.json is an unknown command, named as typed, not nosuch asked for as JSON."""
        # Arrange
        eng, _ = eng_with_test_command

        # Act
        result = eng.dispatch("nosuch.json")

        # Assert
        assert result.success is False
        assert "nosuch.json" in (result.error or ""), "the error names what was typed"

    @pytest.mark.rule("json-oneshot-always-answers")
    @pytest.mark.parametrize(
        ("line", "expected"),
        [
            ("/probe x", "/probe.json x"),
            ("/probe.json x", "/probe.json x"),
            ("/nosuch x", "/nosuch x --json"),
            ("/nosuch --json", "/nosuch --json"),
            ("AT", "AT --json"),
            ("AT --json", "AT --json"),
        ],
        ids=["command", "command asking", "unknown", "unknown asking", "device", "device asking"],
    )
    def test_with_json_asks_once_in_the_form_the_line_answers_to(
        self, eng_with_test_command, line, expected
    ):
        """A command takes the suffix; an unknown name and a device line take the flag, and a line that asks already is kept."""
        # Arrange
        eng, _ = eng_with_test_command

        # Act
        actual = eng.with_json(line)

        # Assert
        assert actual == expected, (
            "an unknown name answers as typed and a device line keeps one --json"
        )


# ── Builtin handlers respect output levels end-to-end ─────────────────────────


@pytest.fixture
def real_engine(tmp_path):
    """ReplEngine -- builtins are loaded automatically by its __init__."""
    cfg = {
        "port": "DEMO",
        "baud_rate": 115200,
        "eol": "\r",
        "echo": False,
    }
    config_path = tmp_path / "test.cfg"
    config_path.write_text(json.dumps(cfg))
    for sub in ("plugin", "ss", "run", "cap"):
        (config_path.parent / sub).mkdir(exist_ok=True)
    writes: list[tuple[str, str | None]] = []
    markup_writes: list[str] = []
    eng = ReplEngine(cfg, str(config_path), lambda t, c=None: writes.append((t, c)))
    # Wire markup writer too so output_markup calls land somewhere we can see.
    eng.ctx.io._write_markup = lambda text: markup_writes.append(text)
    return eng, writes, markup_writes


class TestBuiltinsRespectLevels:
    """End-to-end: real builtins gated correctly across the four levels."""

    def test_help_silent_emits_nothing(self, real_engine):
        """Real /help at silent writes nothing to either the text or markup channel."""
        # Arrange
        eng, writes, markup = real_engine

        # Act
        eng.dispatch("help.silent")

        # Assert
        assert writes == [] and markup == [], (
            f"/help.silent must produce no scrollback (got {len(writes)} text + "
            f"{len(markup)} markup writes)"
        )

    def test_help_normal_emits_markup(self, real_engine):
        """Real /help at normal renders its text through the markup channel."""
        # Arrange
        eng, writes, markup = real_engine

        # Act
        eng.dispatch("help")

        # Assert -- help routes through output_markup; should land here.
        assert len(markup) > 0, "/help at normal emits help text via output_markup"

    def test_help_verbose_emits_more_than_normal(self, real_engine):
        """/help.verbose never emits less than plain /help."""
        # Arrange / Act / Assert
        eng, writes, markup = real_engine
        eng.dispatch("help")
        normal_count = len(markup)
        markup.clear()
        eng.dispatch("help.verbose")
        verbose_count = len(markup)
        assert verbose_count >= normal_count, (
            f"verbose emits at least as much as normal (verbose={verbose_count}, "
            f"normal={normal_count})"
        )

    def test_print_silent_emits_nothing(self, real_engine):
        """/print with --silent suppresses its payload."""
        # Arrange
        eng, writes, markup = real_engine

        # Act
        eng.dispatch("print Hello --silent")

        # Assert
        texts_with_payload = [t for t, _ in writes if t == "Hello"]
        assert texts_with_payload == [], "/print.silent emits no payload"

    def test_print_normal_emits_text(self, real_engine):
        """/print at normal writes its payload as plain text."""
        # Arrange
        eng, writes, markup = real_engine

        # Act
        eng.dispatch("print Hello")

        # Assert
        texts = [t for t, _ in writes]
        assert "Hello" in texts, "/print at normal emits the payload"


# ── A table or status page is the answer ──────────────────────────────────────


class TestSegmentChannelGating:
    """The pieces channels gate as their plain twins do: result_segments at quiet+, output_segments at normal+."""

    @pytest.mark.parametrize(
        "level,result_shown,output_shown",
        [
            ("silent", False, False),
            ("quiet", True, False),
            ("normal", True, True),
            ("verbose", True, True),
        ],
    )
    def test_segment_channels_for_level(self, ctx_with_writes, level, result_shown, output_shown):
        """Each pieces channel appears from its own level up, its pieces joined where nothing can click."""
        # Arrange
        from termapy.plugins.views import Piece

        ctx, writes = ctx_with_writes
        ctx.ns("flags")["output_level"] = level

        # Act
        ctx.io.result_segments([Piece("ANS"), Piece("WER")])
        ctx.io.output_segments([Piece("DA"), Piece("TA")])

        # Assert
        texts = [text for text, _ in writes]
        assert ("ANSWER" in texts) == result_shown, f"result_segments at {level}"
        assert ("DATA" in texts) == output_shown, f"output_segments at {level}"

    def test_a_frontend_that_can_click_gets_the_pieces(self):
        """With _write_segments wired, as the TUI wires it, result_segments hands the pieces over unjoined."""
        # Arrange
        from termapy.plugins import IOHandle
        from termapy.plugins.views import Piece

        handed: list[tuple[list, str | None]] = []
        ctx = PluginContext(
            io=IOHandle(_write_segments=lambda pieces, color: handed.append((list(pieces), color)))
        )
        ctx.ns("flags")["output_level"] = "quiet"
        pieces = [Piece("COM3"), Piece(" FTDI")]

        # Act
        ctx.io.result_segments(pieces, "dim")

        # Assert
        assert handed == [(pieces, "dim")], "the clickable frontend renders each piece itself"


@pytest.mark.rule("view-is-the-answer")
class TestTheAnswerShowsAtQuiet:
    """Dispatch prints a command's table or status page on the result channel."""

    @pytest.mark.rule("view-is-the-answer")
    @pytest.mark.parametrize(
        ("command", "expected"),
        [("/term.json_fmt", "indent"), ("/var", "LAUNCH_DATE")],
        ids=["status-page", "table"],
    )
    def test_quiet_keeps_the_answer(self, cli, capsys, command, expected):
        """At quiet a status page and a table both print; the level drops chatter, not the answer."""
        # Arrange
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full(f"{command}.quiet")

        # Assert
        assert result.success is True, result.error
        assert expected in capsys.readouterr().out, f"{command}.quiet shows what was asked for"

    @pytest.mark.rule("answer-text-on-result")
    @pytest.mark.parametrize(
        ("line", "expected"),
        [("/print --quiet foo", "foo"), ("/cfg.dump --quiet", "baud_rate")],
        ids=["print", "dump"],
    )
    def test_a_printed_answer_shows_at_quiet(self, cli, capsys, line, expected):
        """/print's text and a dump's contents are their answers, so quiet shows them."""
        # Arrange
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full(line)

        # Assert
        assert expected in capsys.readouterr().out, f"{line} shows its answer"

    @pytest.mark.rule("answer-text-on-result")
    def test_silent_hides_a_printed_answer(self, cli, capsys):
        """Silent prints only errors, so /print --silent prints nothing and still answers its text."""
        # Arrange
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/print --silent foo")

        # Assert
        assert capsys.readouterr().out.strip() == "", "nothing printed"
        assert result.value == "foo", "the value is still the answer"

    @pytest.mark.parametrize("command", ["/port.info", "/var"], ids=["status-page", "table"])
    def test_silent_prints_nothing(self, cli, capsys, command):
        """At silent neither prints, and the value (the port's name, the row count) is still the answer a script reads."""
        # Arrange
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full(f"{command}.silent")

        # Assert
        assert capsys.readouterr().out.strip() == "", f"{command}.silent prints nothing"
        assert result.value, "the value still carries the answer"

    def test_a_json_answer_carries_the_data_alone(self, cli, capsys):
        """/term.json_fmt.quiet.json: the envelope holds the facts as data and no printed copy of the page."""
        # Arrange
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("/term.json_fmt.quiet.json")
        envelope = json.loads(capsys.readouterr().out)

        # Assert
        assert envelope["data"], "the facts are the data"
        assert envelope["output_lines"] == [], "the page is never printed beside its data"
