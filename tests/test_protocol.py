"""Tests for termapy.protocol - hex utilities, framing, matching, script parsing."""

import struct

import pytest
from crcglot import Crc

from termapy.protocol import (
    CRC_CATALOGUE,
    CrcAlgorithm,
    FrameCollector,
    apply_format,
    builtins_crc_dir,
    builtins_viz_dir,
    diff_bytes,
    diff_columns,
    extract_fmt_title,
    format_diff_markup,
    format_hex,
    format_hex_dump,
    get_crc_registry,
    load_crc_plugins,
    load_proto_script,
    load_visualizers_from_dir,
    match_response,
    overflow_count,
    parse_data,
    parse_data_segments,
    parse_format_spec,
    parse_hex,
    parse_pattern,
    parse_proto_script,
    parse_toml_script,
    quoted_text,
    reset_crc_registry,
    script_name,
)
from termapy.protocol.core import (
    _format_column_value,
    extract_column_value,
    inject_column_value,
)
from termapy.protocol.crc import _generic_crc  # private; explicit submodule

# ── parse_hex ──────────────────────────────────────────────────────────────


class TestParseHex:
    def test_simple_hex(self):
        """Space-separated byte pairs parse to the bytes they name."""
        actual = parse_hex("01 03 00 0A")
        expected = b"\x01\x03\x00\x0a"
        assert actual == expected, "space-separated hex should parse correctly"

    def test_0x_prefix(self):
        """A 0x prefix on each byte is accepted and stripped."""
        actual = parse_hex("0x01 0x03 0xFF")
        expected = b"\x01\x03\xff"
        assert actual == expected, "0x-prefixed hex should parse correctly"

    def test_comma_separated(self):
        """Commas between 0x-prefixed bytes are separators, not data."""
        actual = parse_hex("0x01, 0x03, 0x0A")
        expected = b"\x01\x03\x0a"
        assert actual == expected, "comma-separated hex should parse correctly"

    def test_no_spaces(self):
        """A contiguous hex string splits into byte pairs."""
        actual = parse_hex("0103000A")
        expected = b"\x01\x03\x00\x0a"
        assert actual == expected, "contiguous hex string should parse correctly"

    def test_empty_raises(self):
        """An empty string is an error, never an empty payload."""
        with pytest.raises(ValueError, match="No valid hex"):
            parse_hex("")

    def test_whitespace_only_raises(self):
        """Whitespace alone is treated as empty and refused."""
        with pytest.raises(ValueError, match="No valid hex"):
            parse_hex("   ")

    def test_no_valid_hex_raises(self):
        """Text with no hex digits is refused as invalid hex."""
        with pytest.raises(ValueError, match="Invalid hex"):
            parse_hex("xyz")

    def test_odd_nibble_raises(self):
        """A dangling nibble is an error, not silently dropped from the payload."""
        # Regression: used to silently return b"\xab", dropping the "C".
        with pytest.raises(ValueError, match="Invalid hex"):
            parse_hex("ABC")

    def test_misplaced_space_raises(self):
        """A space splitting a byte pair is refused rather than re-paired."""
        # Regression: "010 203" used to scavenge to b"\x01 " (0x01, 0x20).
        with pytest.raises(ValueError, match="Invalid hex"):
            parse_hex("010 203")

    def test_embedded_garbage_raises(self):
        """Hex buried in junk is refused, not scavenged out of the text."""
        # Regression: used to scrape 0x41 out of the junk and return b"A".
        with pytest.raises(ValueError, match="Invalid hex"):
            parse_hex("zz41zz")


# ── parse_data ─────────────────────────────────────────────────────────────


class TestParseData:
    def test_hex_only(self):
        """Plain hex with no quotes parses exactly as parse_hex would."""
        actual = parse_data("01 02 03")
        expected = b"\x01\x02\x03"
        assert actual == expected, "hex-only input should parse to bytes"

    def test_quoted_string(self):
        """A quoted string becomes its ASCII bytes with the quotes removed."""
        actual = parse_data('"HELLO"')
        expected = b"HELLO"
        assert actual == expected, "quoted string should parse to ASCII bytes"

    def test_mixed_hex_and_text(self):
        """Hex and quoted text concatenate in order into one payload."""
        actual = parse_data('02 "HELLO" 03')
        expected = b"\x02HELLO\x03"
        assert actual == expected, "mixed hex and text should concatenate"

    def test_escape_sequences(self):
        """CR and LF escapes inside quotes expand to their control bytes."""
        actual = parse_data('"OK\\r\\n"')
        expected = b"OK\r\n"
        assert actual == expected, "escape sequences should expand"

    def test_backslash_escape(self):
        """A doubled backslash inside quotes yields one literal backslash byte."""
        actual = parse_data('"a\\\\b"')
        expected = b"a\\b"
        assert actual == expected, "double backslash should produce literal backslash"

    def test_null_escape(self):
        """The zero escape inside quotes yields a 0x00 byte."""
        actual = parse_data('"\\0"')
        expected = b"\x00"
        assert actual == expected, "null escape should produce zero byte"

    @pytest.mark.rule("quoted-text-round-trips")
    def test_every_byte_written_as_text_reads_back_the_same(self):
        """quoted_text writes all 256 byte values so that parse_data reads back exactly those bytes."""
        # Arrange
        every = bytes(range(256))

        # Act
        actual = parse_data(quoted_text(every))

        # Assert
        assert actual == every, "the writer and the reader share one escape table"

    @pytest.mark.rule("quoted-text-round-trips")
    @pytest.mark.parametrize(
        ("typed", "expected"),
        [
            ('"a\\\\nb"', bytes.fromhex("61 5C 6E 62")),
            ('"a\\"b"', b'a"b'),
            ('"\\x01\\a\\v"', b"\x01\x07\x0b"),
            ('"\\xFF"', b"\xff"),
            ('"\\q"', b"\\q"),
        ],
        ids=["backslash then n", "escaped quote", "hex and control", "a high byte", "unknown kept"],
    )
    def test_an_escape_reads_as_the_byte_it_names(self, typed, expected):
        """One pass reads each escape once: \\\\n is a backslash and an n, \\xFF the byte FF, an unknown escape stays."""
        assert parse_data(typed) == expected, f"{typed} read as written"

    def test_unterminated_string_raises(self):
        """A missing closing quote is an error, not text to end of line."""
        with pytest.raises(ValueError, match="Unterminated"):
            parse_data('"hello')

    def test_empty_raises(self):
        """Empty input is refused rather than sending nothing."""
        with pytest.raises(ValueError, match="No valid data"):
            parse_data("")

    def test_unexpected_char_raises(self):
        """A non-hex, unquoted token is refused as an unexpected character."""
        with pytest.raises(ValueError, match="Unexpected character"):
            parse_data("ZZ")


# ── parse_data_segments ────────────────────────────────────────────────────


class TestParseDataSegments:
    def test_no_delays(self):
        """Input without a ~delay comes back as one bytes segment."""
        # Act
        actual = parse_data_segments("01 02 03")

        # Assert - single bytes segment, no delays
        assert actual == [b"\x01\x02\x03"], "no-delay input should be single segment"

    def test_delay_between_data(self):
        """A ~ms token splits data into bytes, seconds-as-float, bytes segments."""
        # Act
        actual = parse_data_segments('00 ~25ms "foo"')

        # Assert - three segments: data, delay, data
        assert len(actual) == 3, "should produce 3 segments"
        assert actual[0] == b"\x00", "first segment should be data"
        assert actual[1] == pytest.approx(0.025), "delay should be 25ms"
        assert actual[2] == b"foo", "third segment should be text data"

    def test_leading_delay(self):
        """A delay may come first, pausing before any data is sent."""
        # Act
        actual = parse_data_segments("~100ms 01")

        # Assert - delay first, then data
        assert len(actual) == 2, "should produce 2 segments"
        assert actual[0] == pytest.approx(0.1), "leading delay should be 100ms"
        assert actual[1] == b"\x01", "second segment should be data"

    def test_trailing_delay(self):
        """A delay may come last, pausing after the data is sent."""
        # Act
        actual = parse_data_segments("01 ~50ms")

        # Assert - data then delay
        assert len(actual) == 2, "should produce 2 segments"
        assert actual[0] == b"\x01", "first segment should be data"
        assert actual[1] == pytest.approx(0.05), "trailing delay should be 50ms"

    def test_microsecond_delay(self):
        """The us unit is honored, converting to fractional seconds."""
        # Act
        actual = parse_data_segments("~1us 01")

        # Assert - microsecond delay
        assert len(actual) == 2, "should produce 2 segments"
        assert actual[0] == pytest.approx(0.000001), "microsecond delay value"
        assert actual[1] == b"\x01", "second segment should be data"

    def test_multiple_delays(self):
        """Several delays interleave with data, preserving segment order."""
        # Act
        actual = parse_data_segments("01 ~10ms 02 ~20ms 03")

        # Assert - five segments alternating data and delays
        assert len(actual) == 5, "should produce 5 segments"
        assert actual[0] == b"\x01", "segment 0 should be data"
        assert actual[1] == pytest.approx(0.01), "first delay should be 10ms"
        assert actual[2] == b"\x02", "segment 2 should be data"
        assert actual[3] == pytest.approx(0.02), "second delay should be 20ms"
        assert actual[4] == b"\x03", "segment 4 should be data"

    def test_invalid_delay(self):
        """A ~ token that is not a duration raises instead of being skipped."""
        with pytest.raises(ValueError):  # bad duration format
            parse_data_segments("01 ~xyz 02")


# ── format_hex ─────────────────────────────────────────────────────────────


class TestFormatHex:
    def test_basic(self):
        """Bytes render as uppercase two-digit hex separated by single spaces."""
        actual = format_hex(b"\x01\x03\x00\x0a")
        expected = "01 03 00 0A"
        assert actual == expected, "basic hex formatting"

    def test_empty(self):
        """No bytes renders as an empty string with no stray separator."""
        assert format_hex(b"") == "", "empty input should produce empty string"

    def test_single_byte(self):
        """A single byte renders uppercase with no trailing space."""
        assert format_hex(b"\xff") == "FF", "single byte should format as uppercase hex"

    def test_roundtrip(self):
        """parse_hex(format_hex(data)) should return the original data."""
        original = b"\x01\x02\x03\xff\x00"
        assert parse_hex(format_hex(original)) == original, "roundtrip should preserve data"


# ── format_hex_dump ────────────────────────────────────────────────────────


class TestFormatHexDump:
    def test_short_data(self):
        """Under one row of data yields a single line led by the 0x0000 offset."""
        lines = format_hex_dump(b"\x01\x02\x03")
        assert len(lines) == 1, "short data should produce one line"
        assert lines[0].startswith("0x0000  "), "first line should start with offset 0x0000"
        assert "01 02 03" in lines[0], "hex bytes should appear in output"

    def test_includes_ascii(self):
        """The ASCII column shows printable bytes and a dot for unprintable ones."""
        lines = format_hex_dump(b"Hello\x00")
        assert "Hello." in lines[0], "\\x00 shown as '.'"

    def test_multiple_lines(self):
        """Rows wrap at the width and each row's offset advances by it."""
        data = bytes(range(32))
        lines = format_hex_dump(data, width=16)
        assert len(lines) == 2, "32 bytes at width 16 should produce 2 lines"
        assert lines[0].startswith("0x0000"), "first line offset should be 0x0000"
        assert lines[1].startswith("0x0010"), "second line offset should be 0x0010"

    def test_empty(self):
        """No data yields no lines, not a blank offset row."""
        assert format_hex_dump(b"") == [], "empty input should produce empty list"

    @pytest.mark.rule("hex-dump-one-layout")
    def test_a_protocol_dump_is_the_memory_dump_layout(self):
        """A /proto dump row is memory.format_row's, hexdump -C's: a gap after the eighth byte, two spaces, |ascii|."""
        # Arrange
        from termapy.memory import DumpRow, format_row

        data = bytes.fromhex("01 03 00 0A 48 45 4C 4C 4F 00 00 00 00 00 00 00")

        # Act
        actual = format_hex_dump(data)

        # Assert
        expected = "0x0000  01 03 00 0A 48 45 4C 4C  4F 00 00 00 00 00 00 00  |....HELLO.......|"
        assert actual == [expected], "the layout of the dump the user picked (decision 2026-11-28)"
        assert actual[0] == format_row(DumpRow(0, data), address_bits=16), "one layout, one writer"


# ── parse_pattern + match_response ─────────────────────────────────────────


class TestPatternMatching:
    def test_exact_match(self):
        """A wildcard-free pattern matches the identical response."""
        data, mask = parse_pattern("01 03 05")
        actual = b"\x01\x03\x05"
        assert match_response(data, actual, mask) is True, "exact bytes should match"

    def test_exact_mismatch(self):
        """One differing concrete byte fails the match."""
        data, mask = parse_pattern("01 03 05")
        actual = b"\x01\x03\x06"
        assert match_response(data, actual, mask) is False, "different byte should not match"

    def test_wildcard_match(self):
        """Trailing ** wildcards accept whatever bytes arrive in those slots."""
        data, mask = parse_pattern("01 03 ** **")
        actual = b"\x01\x03\xff\x00"
        assert match_response(data, actual, mask) is True, "wildcard should match any byte"

    def test_wildcard_any_value(self):
        """Wildcard bytes should accept any value."""
        data, mask = parse_pattern("01 **")
        # Assign
        actual_zero = b"\x01\x00"
        actual_ff = b"\x01\xff"
        actual_mid = b"\x01\x7f"
        # Assert
        assert match_response(data, actual_zero, mask) is True, "wildcard should match 0x00"
        assert match_response(data, actual_ff, mask) is True, "wildcard should match 0xFF"
        assert match_response(data, actual_mid, mask) is True, "wildcard should match 0x7F"

    def test_length_mismatch_too_short(self):
        """A truncated response fails even when every received byte agrees."""
        data, mask = parse_pattern("01 03 05")
        actual = b"\x01\x03"
        assert match_response(data, actual, mask) is False, "shorter response should not match"

    def test_overflow_is_fail(self):
        """Extra bytes after a full match fail it; the pattern is not a prefix."""
        data, mask = parse_pattern("01 03")
        actual = b"\x01\x03\x05"
        assert match_response(data, actual, mask) is False, "extra bytes should fail"

    def test_quoted_text_pattern(self):
        """Quoted text with escapes works as an expect pattern."""
        data, mask = parse_pattern('"OK\\r"')
        actual = b"OK\r"
        assert match_response(data, actual, mask) is True, "quoted text pattern should match"

    def test_mixed_hex_text_wildcard(self):
        """Pattern with hex, text, and wildcards."""
        data, mask = parse_pattern('02 "OK" ** 03')
        # Assign
        actual_match = b"\x02OK\x99\x03"
        actual_fail = b"\x02NO\x99\x03"
        # Assert
        assert match_response(data, actual_match, mask) is True, "mixed pattern should match"
        assert match_response(data, actual_fail, mask) is False, "wrong text should not match"

    def test_all_wildcards(self):
        """A pattern of only wildcards matches any response of the same length."""
        data, mask = parse_pattern("** ** **")
        actual = b"\xaa\xbb\xcc"
        assert match_response(data, actual, mask) is True, "all-wildcard should match any bytes"

    def test_mask_values(self):
        """Verify wildcard produces 0x00 mask, concrete produces 0xFF."""
        data, mask = parse_pattern("01 ** 03")
        assert mask == b"\xff\x00\xff", "wildcard byte should have 0x00 mask"
        assert data == b"\x01\x00\x03", "wildcard byte should have 0x00 data"


# ── FrameCollector ─────────────────────────────────────────────────────────


class TestFrameCollector:
    def test_single_frame_via_flush(self):
        """Data fed, then flushed after timeout."""
        fc = FrameCollector(timeout_ms=50)
        # Assign
        result_feed = fc.feed(b"\x01\x02\x03", now=0.0)
        result_flush_early = fc.flush(now=0.030)
        result_flush_after = fc.flush(now=0.060)
        # Assert
        assert result_feed is None, "no frame yet on first feed"
        assert result_flush_early is None, "not enough silence"
        assert result_flush_after == b"\x01\x02\x03", "frame complete"

    def test_accumulated_frame(self):
        """Multiple feeds within timeout combine into one frame."""
        fc = FrameCollector(timeout_ms=50)
        fc.feed(b"\x01\x02", now=0.0)
        fc.feed(b"\x03\x04", now=0.020)  # within timeout
        result = fc.flush(now=0.080)
        assert result == b"\x01\x02\x03\x04", "feeds within timeout should combine"

    def test_two_frames(self):
        """Gap between feeds produces two separate frames."""
        fc = FrameCollector(timeout_ms=50)
        # Assign
        fc.feed(b"\x01\x02", now=0.0)
        # Second feed after timeout gap - triggers emit of first frame
        frame1 = fc.feed(b"\x03\x04", now=0.100)
        frame2 = fc.flush(now=0.200)
        # Assert
        assert frame1 == b"\x01\x02", "first frame emitted on gap detection"
        assert frame2 == b"\x03\x04", "second frame emitted on flush"

    def test_reset_clears_buffer(self):
        """reset() discards buffered bytes so a later flush emits no stale frame."""
        fc = FrameCollector(timeout_ms=50)
        fc.feed(b"\x01\x02", now=0.0)
        assert fc.pending == 2, "pending should reflect buffered bytes"
        fc.reset()
        assert fc.pending == 0, "reset should clear pending count"
        assert fc.flush(now=1.0) is None, "flush after reset should return None"

    def test_flush_no_data(self):
        """Flushing an idle collector returns None, not an empty frame."""
        fc = FrameCollector(timeout_ms=50)
        assert fc.flush(now=1.0) is None, "flush with no data should return None"

    def test_pending_property(self):
        """pending counts buffered bytes, starting from zero."""
        fc = FrameCollector(timeout_ms=50)
        assert fc.pending == 0, "initial pending should be 0"
        fc.feed(b"\x01\x02\x03", now=0.0)
        assert fc.pending == 3, "pending should be 3 after feeding 3 bytes"


# ── parse_proto_script ─────────────────────────────────────────────────────


class TestParseProtoScript:
    def test_basic_send_expect(self):
        """send and expect lines become steps; expect wildcards get a zero mask."""
        script = """
send: 01 03 00 00 00 0A
expect: 01 03 ** **
"""
        settings, steps = parse_proto_script(script)
        assert len(steps) == 2, "should have send and expect steps"
        # Assert send step
        assert steps[0].action == "send", "first step should be send"
        assert steps[0].data == b"\x01\x03\x00\x00\x00\x0a", "send data should match"
        # Assert expect step
        assert steps[1].action == "expect", "second step should be expect"
        assert steps[1].mask[2:] == b"\x00\x00", "wildcards should produce zero mask"

    def test_strip_ansi_directive_takes_a_boolean(self):
        """@strip_ansi alone is on; @strip_ansi off is off; a word outside the vocabulary fails on its line."""
        assert parse_proto_script("@strip_ansi\nsend: 01")[0]["strip_ansi"] is True, "bare is on"
        assert parse_proto_script("@strip_ansi off\nsend: 01")[0]["strip_ansi"] is False, (
            "off used to read as on"
        )
        with pytest.raises(ValueError, match=r"^Line 1: Invalid @strip_ansi: maybe \(use on/off/"):
            parse_proto_script("@strip_ansi maybe\nsend: 01")

    def test_labels(self):
        """A label: line names the step that follows it."""
        script = """
label: My test step
send: AA BB
"""
        _, steps = parse_proto_script(script)
        assert steps[0].label == "My test step", "label should be set on step"

    def test_label_resets_after_use(self):
        """A label applies to one step only and does not leak to the next."""
        script = """
label: Step 1
send: 01 02
send: 03 04
"""
        _, steps = parse_proto_script(script)
        assert steps[0].label == "Step 1", "first send should get the label"
        assert steps[1].label == "", "label consumed by first send"

    def test_delay(self):
        """A delay: line becomes a delay step with its duration in ms."""
        script = "delay: 500ms"
        _, steps = parse_proto_script(script)
        assert steps[0].action == "delay"
        assert steps[0].timeout_ms == 500

    def test_delay_seconds(self):
        """Delay durations in seconds, fractional included, convert to ms."""
        script = "delay: 1.5s"
        _, steps = parse_proto_script(script)
        assert steps[0].timeout_ms == 1500

    def test_comments_and_blanks_skipped(self):
        """Comment and blank lines produce no steps."""
        script = """
# This is a comment

send: 01 02

# Another comment
expect: 01 02
"""
        _, steps = parse_proto_script(script)
        assert len(steps) == 2

    def test_at_timeout_directive(self):
        """@timeout sets the script default that later expects inherit."""
        script = """
@timeout 2000ms
send: 01
expect: 02
"""
        settings, steps = parse_proto_script(script)
        assert settings["timeout_ms"] == 2000
        assert steps[1].timeout_ms == 2000, "inherits default"

    def test_at_frame_gap_directive(self):
        """@frame_gap lands in settings as frame_gap_ms."""
        script = "@frame_gap 100ms"
        settings, _ = parse_proto_script(script)
        assert settings["frame_gap_ms"] == 100

    def test_per_step_timeout_override(self):
        """A timeout: line overrides the @timeout default for the next expect."""
        script = """
@timeout 1000ms
timeout: 500ms
expect: 01 02
"""
        _, steps = parse_proto_script(script)
        assert steps[0].timeout_ms == 500, "override, not default"

    def test_timeout_resets_after_expect(self):
        """Per-step timeout only applies to the next expect."""
        script = """
@timeout 1000ms
timeout: 500ms
expect: 01
expect: 02
"""
        _, steps = parse_proto_script(script)
        assert steps[0].timeout_ms == 500, "overridden"
        assert steps[1].timeout_ms == 1000, "back to default"

    def test_text_in_send(self):
        """send: accepts quoted text with escapes, not only hex."""
        script = 'send: "HELLO\\r"'
        _, steps = parse_proto_script(script)
        assert steps[0].data == b"HELLO\r"

    def test_text_in_expect(self):
        """Quoted text in expect: is all concrete bytes, fully masked."""
        script = 'expect: "OK\\r"'
        _, steps = parse_proto_script(script)
        assert steps[0].data == b"OK\r"
        assert steps[0].mask == b"\xff\xff\xff"

    def test_mixed_hex_text_in_send(self):
        """send: accepts hex and quoted text mixed on one line."""
        script = 'send: 02 "HELLO" 03'
        _, steps = parse_proto_script(script)
        assert steps[0].data == b"\x02HELLO\x03"

    def test_unknown_directive_raises(self):
        """An unrecognized @directive is an error rather than ignored."""
        with pytest.raises(ValueError, match="unknown directive"):
            parse_proto_script("@bogus value")

    def test_unknown_key_raises(self):
        """An unrecognized key: line is an error rather than ignored."""
        with pytest.raises(ValueError, match="unknown key"):
            parse_proto_script("bogus: value")

    def test_invalid_directive_raises(self):
        """A bare @ with no name is refused as an invalid directive."""
        with pytest.raises(ValueError, match="invalid directive"):
            parse_proto_script("@")

    def test_missing_colon_raises(self):
        """A line that is neither key: value nor @directive is refused."""
        with pytest.raises(ValueError, match="expected"):
            parse_proto_script("no colon here")

    def test_full_script(self):
        """Parse a realistic multi-step script."""
        script = """
# Modbus RTU test
@timeout 1000ms
@frame_gap 50ms

label: Read registers
send: 01 03 00 00 00 0A C5 CD
expect: 01 03 14 ** ** ** ** ** ** ** ** ** ** ** ** ** ** ** ** ** ** ** **

delay: 100ms

label: Write register
send: 01 06 00 01 00 03 98 0B
timeout: 500ms
expect: 01 06 00 01 00 03 98 0B
"""
        settings, steps = parse_proto_script(script)
        # Assert settings
        assert settings["timeout_ms"] == 1000
        assert settings["frame_gap_ms"] == 50
        # Assert step count
        assert len(steps) == 5, "send, expect, delay, send, expect"
        # Assert step types
        actual_actions = [step.action for step in steps]
        expected_actions = ["send", "expect", "delay", "send", "expect"]
        assert actual_actions == expected_actions
        # Assert labels
        assert steps[0].label == "Read registers"
        assert steps[3].label == "Write register"
        # Assert per-step timeout
        assert steps[4].timeout_ms == 500

    def test_receive_then_respond(self):
        """Script can start with expect (responder pattern)."""
        script = """
label: Wait for handshake
expect: AA 55
send: 55 AA
"""
        _, steps = parse_proto_script(script)
        assert steps[0].action == "expect"
        assert steps[1].action == "send"

    def test_cmd_directive(self):
        """cmd: parses as a cmd step with UTF-8 encoded text."""
        script = "cmd: color off"
        _, steps = parse_proto_script(script)
        assert len(steps) == 1
        assert steps[0].action == "cmd"
        assert steps[0].data == b"color off"

    def test_cmd_with_label(self):
        """A label: line attaches to a cmd step just as it does to send."""
        script = """
label: Disable color
cmd: color off
"""
        _, steps = parse_proto_script(script)
        assert steps[0].action == "cmd"
        assert steps[0].label == "Disable color"
        assert steps[0].data == b"color off"

    def test_cmd_in_full_script(self):
        """cmd: works alongside send/expect/delay/flush."""
        script = """
cmd: color off
flush: 200ms
label: Test
send: "fw\\r"
expect: "FB8d\\r"
"""
        _, steps = parse_proto_script(script)
        actual_actions = [step.action for step in steps]
        expected_actions = ["cmd", "flush", "send", "expect"]
        assert actual_actions == expected_actions

    def test_flush_directive(self):
        """flush: parses as a flush step with timeout."""
        script = "flush: 100ms"
        _, steps = parse_proto_script(script)
        assert steps[0].action == "flush"
        assert steps[0].timeout_ms == 100


# ── TOML script parsing ─────────────────────────────────────────────────


class TestParseTomlScript:
    def test_basic_two_tests(self):
        """TOML script with two simple tests parses correctly."""
        toml = """\
[[test]]
name = "Test A"
send = "01 02"
expect = "03 04"

[[test]]
name = "Test B"
send = '"hello\\r"'
expect = '"world\\r"'
"""
        script = parse_toml_script(toml)

        assert len(script.tests) == 2
        # Test A
        assert script.tests[0].name == "Test A"
        assert script.tests[0].send_data == b"\x01\x02"
        assert script.tests[0].binary is True
        # Test B
        assert script.tests[1].name == "Test B"
        assert script.tests[1].send_data == b"hello\r"
        assert script.tests[1].binary is False

    def test_bad_fmt_spec_fails_at_load(self):
        """A *_fmt spec that does not parse is refused at load, named by test and key, not on the debug screen's render path."""
        toml = """\
[[test]]
send = "01"
expect = "02"
expect_fmt = "Title:Reply X:U0"
"""
        with pytest.raises(ValueError, match="Test 1: expect_fmt: Invalid byte index: 0"):
            parse_toml_script(toml)

    def test_bad_script_level_fmt_spec_fails_at_load(self):
        """The script-level send_fmt is checked too, before any test inherits it."""
        toml = """\
send_fmt = "X:"

[[test]]
send = "01"
expect = "02"
"""
        with pytest.raises(ValueError, match="send_fmt: Invalid column: X:"):
            parse_toml_script(toml)

    def test_settings(self):
        """TOML settings are parsed correctly."""
        toml = """\
name = "My Test"
frame_gap = "100ms"
timeout = "2s"
strip_ansi = true
quiet = true

[[test]]
name = "T1"
send = "01"
expect = "02"
"""
        script = parse_toml_script(toml)

        assert script.name == "My Test"
        assert script.frame_gap_ms == 100
        assert script.timeout_ms == 2000
        assert script.strip_ansi is True
        assert script.quiet is True

    def test_a_string_in_a_boolean_key_is_refused_at_load(self):
        """strip_ansi = "false" is a TOML string, not a boolean: it is refused by name instead of reading as on."""
        toml = """\
strip_ansi = "false"

[[test]]
send = "01"
expect = "02"
"""
        with pytest.raises(ValueError, match=r"^strip_ansi: expected true or false, got 'false'$"):
            parse_toml_script(toml)

    def test_setup_teardown(self):
        """Setup and teardown arrays are parsed."""
        toml = """\
setup = ["color off", "echo on"]
teardown = ["color on"]

[[test]]
name = "T1"
send = "01"
expect = "02"
"""
        script = parse_toml_script(toml)

        assert script.setup == ["color off", "echo on"]
        assert script.teardown == ["color on"]

    def test_per_test_setup_teardown(self):
        """Per-test setup/teardown lists are parsed."""
        toml = """\
[[test]]
name = "With setup"
setup = ["echo off", "color off"]
teardown = ["echo on"]
send = '"fw\\r"'
expect = '"FB8d\\r\\n"'
"""
        script = parse_toml_script(toml)

        assert script.tests[0].setup == ["echo off", "color off"]
        assert script.tests[0].teardown == ["echo on"]

    def test_undocumented_aliases_are_not_read(self):
        """A per-test cmd string and recv_fmt are plain unknown keys now; only the documented setup and expect_fmt bind."""
        toml = """\
recv_fmt = "X:H1"

[[test]]
name = "With cmd"
cmd = "echo off"
send = '"fw\\r"'
expect = '"FB8d\\r\\n"'
"""
        script = parse_toml_script(toml)

        assert script.tests[0].setup == [], "cmd is not a setup alias"
        assert script.tests[0].expect_fmt == "", "recv_fmt is not an expect_fmt alias"

    def test_per_test_timeout(self):
        """Per-test timeout overrides default."""
        toml = """\
timeout = "1s"

[[test]]
name = "Fast"
send = "01"
expect = "02"
timeout = "200ms"

[[test]]
name = "Default"
send = "03"
expect = "04"
"""
        script = parse_toml_script(toml)

        assert script.tests[0].timeout_ms == 200
        assert script.tests[1].timeout_ms == 1000, "default"

    def test_binary_detection(self):
        """binary flag is True for hex, False for quoted text."""
        toml = """\
[[test]]
name = "hex"
send = "01 02 03"
expect = "04 05"

[[test]]
name = "text"
send = '"hello"'
expect = '"world"'
"""
        script = parse_toml_script(toml)

        assert script.tests[0].binary is True
        assert script.tests[1].binary is False

    def test_missing_test_key_raises(self):
        """TOML without [[test]] raises ValueError."""
        toml = 'name = "No tests"'
        with pytest.raises(ValueError, match="must contain"):
            parse_toml_script(toml)

    def test_missing_send_raises(self):
        """Test without send field raises ValueError."""
        toml = """\
[[test]]
name = "No send"
expect = "01"
"""
        with pytest.raises(ValueError, match="missing 'send'"):
            parse_toml_script(toml)

    def test_missing_expect_raises(self):
        """Test without expect field raises ValueError."""
        toml = """\
[[test]]
name = "No expect"
send = "01"
"""
        with pytest.raises(ValueError, match="missing 'expect'"):
            parse_toml_script(toml)

    def test_wildcard_expect(self):
        """Expect with ** wildcards sets mask correctly."""
        toml = """\
[[test]]
name = "Wild"
send = "01"
expect = "01 ** 03"
"""
        script = parse_toml_script(toml)

        assert script.tests[0].expect_data == b"\x01\x00\x03"
        assert script.tests[0].expect_mask == b"\xff\x00\xff"

    def test_default_name(self):
        """Test without name gets auto-generated name."""
        toml = """\
[[test]]
send = "01"
expect = "02"
"""
        script = parse_toml_script(toml)

        assert script.tests[0].name == "Test 1"

    def test_raw_strings_preserved(self):
        """send_raw and expect_raw store original strings."""
        toml = """\
[[test]]
name = "T"
send = '"fw\\r"'
expect = '"FB8d\\r\\n"'
"""
        script = parse_toml_script(toml)

        assert script.tests[0].send_raw == '"fw\\r"'
        assert script.tests[0].expect_raw == '"FB8d\\r\\n"'


# ── inline format spec fields ───────────────────────────────────────────


class TestInlineFmtFields:
    def test_script_level_fmt(self):
        """Script-level send_fmt/expect_fmt are parsed and inherited by tests."""
        # Arrange
        toml = """\
send_fmt = "Slave:H1 Func:H2"
expect_fmt = "Slave:H1 Data:H2-*"

[[test]]
name = "T1"
send = "01 03"
expect = "01 AA BB"
"""
        # Act
        script = parse_toml_script(toml)

        # Assert
        assert script.send_fmt == "Slave:H1 Func:H2", "script-level parsed"
        assert script.expect_fmt == "Slave:H1 Data:H2-*", "script-level parsed"
        assert script.tests[0].send_fmt == "Slave:H1 Func:H2", "inherited"
        assert script.tests[0].expect_fmt == "Slave:H1 Data:H2-*", "inherited"

    def test_per_test_override(self):
        """Per-test send_fmt/expect_fmt override script-level defaults."""
        # Arrange
        toml = """\
send_fmt = "Default:H1-*"
expect_fmt = "Default:H1-*"

[[test]]
name = "T1"
send = "01 03"
expect = "01 AA"
send_fmt = "Custom:H1 Func:H2"
expect_fmt = "Custom:H1 Data:H2"
"""
        # Act
        script = parse_toml_script(toml)

        # Assert
        assert script.tests[0].send_fmt == "Custom:H1 Func:H2", "overridden"
        assert script.tests[0].expect_fmt == "Custom:H1 Data:H2", "overridden"

    def test_default_empty(self):
        """Missing send_fmt/expect_fmt default to empty string."""
        # Arrange
        toml = """\
[[test]]
name = "T1"
send = "01"
expect = "02"
"""
        # Act
        script = parse_toml_script(toml)

        # Assert
        assert script.send_fmt == "", "no script-level fmt"
        assert script.expect_fmt == "", "no script-level fmt"
        assert script.tests[0].send_fmt == "", "no per-test fmt"
        assert script.tests[0].expect_fmt == "", "no per-test fmt"

    def test_send_fmt_only(self):
        """Only send_fmt set, expect_fmt defaults to empty."""
        # Arrange
        toml = """\
send_fmt = "Addr:H1 Cmd:H2"

[[test]]
name = "T1"
send = "01 03"
expect = "01 AA"
"""
        # Act
        script = parse_toml_script(toml)

        # Assert
        assert script.tests[0].send_fmt == "Addr:H1 Cmd:H2", "inherited"
        assert script.tests[0].expect_fmt == "", "not set"


# ── viz field parsing ────────────────────────────────────────────────────


class TestVizFields:
    def test_script_viz_list(self):
        """Script-level viz list is parsed from header."""
        toml = """\
name = "Test"
viz = ["Modbus", "Custom"]

[[test]]
send = "01"
expect = "02"
"""
        script = parse_toml_script(toml)

        assert script.viz == ["Modbus", "Custom"]

    def test_script_viz_default_empty(self):
        """Script-level viz defaults to empty list when omitted."""
        toml = """\
[[test]]
send = "01"
expect = "02"
"""
        script = parse_toml_script(toml)

        assert script.viz == []

    def test_test_viz_string(self):
        """Per-test viz field is parsed as a string."""
        toml = """\
[[test]]
name = "Read regs"
viz = "Modbus"
send = "01 03 00 00 00 01 84 0A"
expect = "01 03 02 00 07 F9 86"
"""
        script = parse_toml_script(toml)

        assert script.tests[0].viz == "Modbus"

    def test_test_viz_default_empty(self):
        """Per-test viz defaults to empty string when omitted."""
        toml = """\
[[test]]
send = "01"
expect = "02"
"""
        script = parse_toml_script(toml)

        assert script.tests[0].viz == ""

    def test_mixed_viz_and_no_viz(self):
        """Some tests have viz, others don't."""
        toml = """\
viz = ["Modbus"]

[[test]]
name = "With viz"
viz = "Modbus"
send = "01"
expect = "02"

[[test]]
name = "Without viz"
send = "03"
expect = "04"
"""
        script = parse_toml_script(toml)

        assert script.viz == ["Modbus"]
        assert script.tests[0].viz == "Modbus"
        assert script.tests[1].viz == ""


# ── load_proto_script (format detection) ─────────────────────────────────


class TestScriptName:
    """``script_name``: the name a .pro file declares, as the picker and /proto.list show it."""

    def test_toml_name(self, tmp_path):
        """A TOML script's top-level name is its title."""
        # Arrange
        path = tmp_path / "a.pro"
        path.write_text(
            'name = "Modbus read"\n[[test]]\nsend = "01"\nexpect = "02"\n', encoding="utf-8"
        )

        # Act / Assert
        assert script_name(path) == "Modbus read"

    def test_flat_name(self, tmp_path):
        """A flat script's @name directive is its title."""
        # Arrange
        path = tmp_path / "a.pro"
        path.write_text("@name AT smoke\nsend: 01\n", encoding="utf-8")

        # Act / Assert
        assert script_name(path) == "AT smoke"

    def test_no_name_and_no_parse_are_both_empty(self, tmp_path):
        """A script without a name, and one that does not parse, list with an empty title."""
        # Arrange
        unnamed = tmp_path / "unnamed.pro"
        unnamed.write_text('[[test]]\nsend = "01"\nexpect = "02"\n', encoding="utf-8")
        broken = tmp_path / "broken.pro"
        broken.write_text('name = "x"\n', encoding="utf-8")  # no [[test]]: does not load

        # Act / Assert
        assert script_name(unnamed) == "", "no name declared"
        assert script_name(broken) == "", "a listing still shows a script that does not load"
        assert script_name(tmp_path / "gone.pro") == "", "nor does a missing file raise"


class TestLoadProtoScript:
    def test_toml_detected(self):
        """TOML format is detected when [[test]] present."""
        toml = """\
[[test]]
name = "T1"
send = "01"
expect = "02"
"""
        fmt, parsed = load_proto_script(toml)

        assert fmt == "toml"
        assert hasattr(parsed, "tests"), "assert ProtoScript"

    def test_flat_fallback(self):
        """Flat format used when TOML parse fails."""
        flat = """\
label: Test
send: "fw\\r"
expect: "FB8d\\r"
"""
        fmt, parsed = load_proto_script(flat)

        assert fmt == "flat"
        # assert (settings, steps)
        assert isinstance(parsed, tuple), "load_proto_script returns tuple for flat format"

    def test_a_toml_scripts_own_error_is_reported_as_toml(self):
        """Text that parses as TOML is a TOML script: its validation error surfaces instead of a flat-format error on line 1."""
        toml = '[[test]]\nname = "no send"\nexpect = "01"\n'
        with pytest.raises(ValueError, match="Test 1: missing 'send' field"):
            load_proto_script(toml)

    def test_toml_without_a_test_section_is_still_toml(self):
        """Non-empty TOML with no [[test]] reports the missing section, not a flat parse of its first line."""
        with pytest.raises(ValueError, match=r"at least one \[\[test\]\] section"):
            load_proto_script('name = "settings only"\n')

    def test_comments_only_text_is_flat(self):
        """Comments and blank lines are valid but empty TOML, so they parse as a flat script with no steps."""
        fmt, parsed = load_proto_script("# nothing yet\n\n")
        assert fmt == "flat"
        assert isinstance(parsed, tuple), "flat parses to (settings, steps)"
        _settings, steps = parsed
        assert steps == [], "no directives, no steps"


# ── diff_bytes ───────────────────────────────────────────────────────────


class TestDiffBytes:
    def test_exact_match(self):
        """All bytes match → all 'match'."""
        expected = b"\x01\x02\x03"
        actual = b"\x01\x02\x03"
        mask = b"\xff\xff\xff"
        result = diff_bytes(expected, actual, mask)

        assert result == ["match", "match", "match"]

    def test_mismatch(self):
        """Differing byte → 'mismatch'."""
        expected = b"\x01\x02\x03"
        actual = b"\x01\xff\x03"
        mask = b"\xff\xff\xff"
        result = diff_bytes(expected, actual, mask)

        assert result == ["match", "mismatch", "match"]

    def test_wildcard(self):
        """Wildcard mask byte → 'wildcard'."""
        expected = b"\x01\x00\x03"
        actual = b"\x01\xff\x03"
        mask = b"\xff\x00\xff"
        result = diff_bytes(expected, actual, mask)

        assert result == ["match", "wildcard", "match"]

    def test_actual_shorter(self):
        """Missing bytes in actual → 'missing'."""
        expected = b"\x01\x02\x03"
        actual = b"\x01"
        mask = b"\xff\xff\xff"
        result = diff_bytes(expected, actual, mask)

        assert result == ["match", "missing", "missing"]

    def test_actual_longer(self):
        """Extra bytes in actual → only expected bytes diffed, overflow ignored."""
        expected = b"\x01"
        actual = b"\x01\x02\x03"
        mask = b"\xff"
        result = diff_bytes(expected, actual, mask)

        assert result == ["match"], "extra bytes not in diff list"

    def test_empty_both(self):
        """Empty expected and actual → empty result."""
        result = diff_bytes(b"", b"", b"")

        assert result == []

    def test_mixed(self):
        """Mix of match, mismatch, wildcard with overflow."""
        expected = b"\x01\x00\x03"
        actual = b"\x01\xff\x04\x05"
        mask = b"\xff\x00\xff"
        result = diff_bytes(expected, actual, mask)

        assert result == ["match", "wildcard", "mismatch"], "extra byte not in diff"


# ── overflow_count ────────────────────────────────────────────────────


class TestOverflowCount:
    def test_no_overflow(self):
        """Equal-length actual and expected report zero overflow."""
        actual = overflow_count(b"\x01\x02\x03", b"\x01\x02\x03")
        assert actual == 0, "same length, no overflow"

    def test_actual_shorter(self):
        """A short response is a shortfall, not negative overflow -- it reports 0."""
        actual = overflow_count(b"\x01\x02\x03", b"\x01")
        assert actual == 0, "shorter is not overflow"

    def test_overflow(self):
        """Overflow is the count of bytes received beyond the expected length."""
        actual = overflow_count(b"\x01", b"\x01\x02\x03")
        assert actual == 2, "2 extra bytes"

    def test_empty_expected(self):
        """With nothing expected, every received byte counts as overflow."""
        actual = overflow_count(b"", b"\x01\x02")
        assert actual == 2, "all bytes are overflow"


class TestFormatDiffMarkupOverflow:
    def test_no_overflow_no_ovr_tag(self):
        """A response of exactly the expected length carries no OVR marker."""
        result = format_diff_markup(
            actual=b"\x01\x02",
            expected=b"\x01\x02",
            mask=b"\xff\xff",
            token_fn=lambda b: f"{b:02X} ",
            missing_token="?? ",
        )
        assert "OVR" not in result, "no overflow indicator"

    def test_overflow_appends_ovr_tag(self):
        """Extra bytes are flagged with an OVR+N tag giving how many arrived."""
        result = format_diff_markup(
            actual=b"\x01\x02\x03\x04",
            expected=b"\x01\x02",
            mask=b"\xff\xff",
            token_fn=lambda b: f"{b:02X} ",
            missing_token="?? ",
        )
        assert "OVR+2" in result, "overflow indicator present"


# ── Packet Visualizer Tests ──────────────────────────────────────────


# ── CRC Plugins ──────────────────────────────────────────────────────────


class TestCrcPlugins:
    """Tests for CRC plugin loading, catalog, and computation."""

    def test_plugins_load_sum_only(self):
        """Built-in CRC plugin directory loads only sum8 and sum16."""
        algos = load_crc_plugins(builtins_crc_dir())

        expected_names = {"sum8", "sum16"}
        assert set(algos.keys()) == expected_names

    def test_sum8_compute(self):
        """Sum8 checksum computes correctly."""
        algos = load_crc_plugins(builtins_crc_dir())
        actual = algos["sum8"].compute(b"\x01\x02\x03")
        expected = 6
        assert actual == expected

    def test_registry_has_catalogue_and_plugins(self):
        """Registry includes catalog entries + plugin entries."""
        reset_crc_registry()
        registry = get_crc_registry()

        # Catalog entries
        assert "crc16-modbus" in registry
        assert "crc16-xmodem" in registry
        assert "crc32" in registry
        assert "crc8" in registry
        # Plugin entries
        assert "sum8" in registry
        assert "sum16" in registry
        assert isinstance(registry["crc16-modbus"], CrcAlgorithm)

    def test_crc16_modbus_width(self):
        """CRC-16/Modbus catalog entry has width=2 bytes."""
        reset_crc_registry()
        registry = get_crc_registry()
        assert registry["crc16-modbus"].width == 2

    def test_crc16_modbus_compute(self):
        """CRC-16/Modbus via catalog matches known Modbus frame CRC."""
        reset_crc_registry()
        registry = get_crc_registry()
        # Modbus read request: slave=1, func=3, addr=0, count=10
        data = bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x0A])
        actual = registry["crc16-modbus"].compute(data)
        expected = 0xCDC5  # known CRC for this frame
        assert actual == expected

    def test_empty_dir(self, tmp_path):
        """Empty directory returns no plugin algorithms."""
        algos = load_crc_plugins(tmp_path)
        assert algos == {}


# ── Generic CRC engine - reveng catalog check values ─────────────────


# crcglot 0.10 dropped the short termapy-side aliases; the catalog is
# canonical reveng names only now.
_CANONICAL_NAMES = list(CRC_CATALOGUE)
_CHECK_DATA = b"123456789"


class TestGenericCrcEngine:
    """Verify generic CRC engine against every reveng catalog check value."""

    @pytest.mark.parametrize("name", _CANONICAL_NAMES)
    def test_catalogue_check_value(self, name):
        """Generic engine matches reveng catalog check value."""
        # crcglot 0.23 narrowed generic_crc to (data, Crc) -- wrap the
        # entry dict into a Crc value object before dispatching.
        entry = CRC_CATALOGUE[name]
        actual = _generic_crc(
            _CHECK_DATA,
            Crc(
                width=entry["width"],
                poly=entry["poly"],
                init=entry["init"],
                refin=entry["refin"],
                refout=entry["refout"],
                xorout=entry["xorout"],
            ),
        )
        expected = entry["check"]
        assert actual == expected, "{name}: {actual:#x} != {expected:#x}"


class TestCrcCatalogue:
    """Verify CRC catalog metadata."""

    @pytest.mark.parametrize("name", _CANONICAL_NAMES)
    def test_every_entry_has_desc(self, name):
        """Every catalog entry has a non-empty desc string."""
        entry = CRC_CATALOGUE[name]
        assert "desc" in entry, "missing desc field"
        assert isinstance(entry["desc"], str), "desc must be a string"
        assert len(entry["desc"]) > 0, "desc must not be empty"

    def test_catalogue_matches_crcglot(self):
        """The shim's CRC_CATALOGUE mirrors crcglot.ALGORITHMS one-for-one."""
        from crcglot import ALGORITHMS

        actual = len(CRC_CATALOGUE)
        expected = len(ALGORITHMS)
        assert actual == expected, (
            f"shim catalog size diverged from crcglot: {actual} vs {expected}"
        )

    def test_desc_is_short(self):
        """Description strings should be concise one-liners."""
        for name in _CANONICAL_NAMES:
            desc = CRC_CATALOGUE[name]["desc"]
            assert len(desc) <= 80, "desc too long: {name}"


# ── extract_fmt_title ────────────────────────────────────────────────────


class TestExtractFmtTitle:
    def test_title_extracted(self):
        """A leading Title: token is split off and its underscores become spaces."""
        # Act
        actual_title, actual_spec = extract_fmt_title("Title:Modbus_RTU Slave:H1 Func:H2")

        # Assert
        assert actual_title == "Modbus RTU", "underscores replaced with spaces"
        assert actual_spec == "Slave:H1 Func:H2", "title stripped from spec"

    def test_no_title(self):
        """A spec with no Title: token returns an empty title and the spec intact."""
        # Act
        actual_title, actual_spec = extract_fmt_title("Slave:H1 Func:H2")

        # Assert
        assert actual_title == "", "no title found"
        assert actual_spec == "Slave:H1 Func:H2", "spec unchanged"

    def test_title_only(self):
        """A spec that is only a title leaves an empty remaining spec."""
        # Act
        actual_title, actual_spec = extract_fmt_title("Title:My_Custom_View")

        # Assert
        assert actual_title == "My Custom View", "title extracted"
        assert actual_spec == "", "no remaining spec"

    def test_single_word_title(self):
        """The title ends at the first space; later tokens stay in the spec."""
        # Act
        actual_title, actual_spec = extract_fmt_title("Title:Modbus Slave:H1")

        # Assert
        assert actual_title == "Modbus", "no underscores to replace"
        assert actual_spec == "Slave:H1", "remaining spec"


# ── Format Spec Parsing ──────────────────────────────────────────────────


class TestParseFormatSpec:
    """Tests for format spec language parsing."""

    def test_single_hex_byte(self):
        """Single hex byte: H1."""
        cols = parse_format_spec("Slave:H1")
        assert len(cols) == 1
        assert cols[0].name == "Slave"
        assert cols[0].type_code == "H"
        assert cols[0].byte_indices == [0], "1-based \u2192 0-based"

    def test_hex_range(self):
        """Hex range: H3-4 (ascending = big-endian)."""
        cols = parse_format_spec("Addr:H3-4")
        assert cols[0].byte_indices == [2, 3]

    def test_hex_descending_range(self):
        """Hex descending range: H4-1 (little-endian)."""
        cols = parse_format_spec("Val:H4-1")
        assert cols[0].byte_indices == [3, 2, 1, 0]

    def test_unsigned_decimal(self):
        """Unsigned decimal type: U3-4."""
        cols = parse_format_spec("Count:U3-4")
        assert cols[0].type_code == "U"
        assert cols[0].byte_indices == [2, 3]

    def test_signed_decimal(self):
        """Signed decimal: I1-4."""
        cols = parse_format_spec("Temp:I1-4")
        assert cols[0].type_code == "I"
        assert cols[0].byte_indices == [0, 1, 2, 3]

    def test_string_type(self):
        """String type: S5-12."""
        cols = parse_format_spec("Name:S5-12")
        assert cols[0].type_code == "S"
        assert cols[0].byte_indices == list(range(4, 12))

    def test_float_type(self):
        """Float type: F1-4."""
        cols = parse_format_spec("Temp:F1-4")
        assert cols[0].type_code == "F"
        assert cols[0].byte_indices == [0, 1, 2, 3]

    def test_bit_field(self):
        """Bit field: B1.3."""
        cols = parse_format_spec("Enable:B1.3")
        assert cols[0].type_code == "B"
        assert cols[0].byte_indices == [0]
        assert cols[0].bit == 3

    def test_bit_field_multi_byte(self):
        """Multi-byte bit field: B1-2.7-9."""
        cols = parse_format_spec("Mode:B1-2.7-9")
        assert cols[0].type_code == "B"
        assert cols[0].byte_indices == [0, 1]
        assert cols[0].bit == (7, 9), "bit range tuple"

    def test_bit_field_multi_byte_descending(self):
        """Multi-byte bit field descending bytes: B2-1.4-6."""
        cols = parse_format_spec("Flags:B2-1.4-6")
        assert cols[0].byte_indices == [1, 0], "descending = LE"
        assert cols[0].bit == (4, 6)

    def test_padding_type(self):
        """Padding type: _3-4."""
        cols = parse_format_spec("A:H1 _:_2-3 B:H4")
        assert cols[1].type_code == "_"
        assert cols[1].byte_indices == [1, 2]

    def test_wildcard(self):
        """Wildcard: H7-*."""
        cols = parse_format_spec("Data:H7-*")
        assert cols[0].wildcard is True
        assert cols[0].byte_indices == [6], "start index"

    def test_crc_le(self):
        """CRC with little-endian: crc16-modbus_le."""
        cols = parse_format_spec("CRC:crc16-modbus_le")
        assert cols[0].type_code == "crc"
        assert cols[0].crc_algo == "crc16-modbus"
        assert cols[0].crc_little_endian is True

    def test_crc_be(self):
        """CRC with big-endian: crc16x_be."""
        cols = parse_format_spec("CRC:crc16x_be")
        assert cols[0].crc_algo == "crc16x"
        assert cols[0].crc_little_endian is False

    def test_crc_with_range(self):
        """CRC with explicit data range: crc16-modbus_le(1-6)."""
        cols = parse_format_spec("CRC:crc16-modbus_le(1-6)")
        assert cols[0].crc_algo == "crc16-modbus"
        assert cols[0].crc_data_range == (0, 5), "1-based \u2192 0-based"

    def test_crc_hyphenated_name_le(self):
        """CRC with hyphenated catalog name: crc16-modbus_le."""
        cols = parse_format_spec("CRC:crc16-modbus_le")
        assert cols[0].type_code == "crc"
        assert cols[0].crc_algo == "crc16-modbus"
        assert cols[0].crc_little_endian is True

    def test_crc_hyphenated_multi_dash_be(self):
        """CRC with multi-hyphen name: crc16-ccitt-false_be."""
        cols = parse_format_spec("CRC:crc16-ccitt-false_be")
        assert cols[0].crc_algo == "crc16-ccitt-false"
        assert cols[0].crc_little_endian is False

    def test_crc_hyphenated_with_range(self):
        """CRC with hyphenated name and data range."""
        cols = parse_format_spec("CRC:crc16-modbus_le(1-6)")
        assert cols[0].crc_algo == "crc16-modbus"
        assert cols[0].crc_data_range == (0, 5)

    def test_multi_column(self):
        """Full Modbus spec parses multiple columns."""
        spec = "Slave:H1 Func:H2 Addr:U3-4 Count:U5-6 CRC:crc16-modbus_le"
        cols = parse_format_spec(spec)
        assert len(cols) == 5
        actual_names = [c.name for c in cols]
        expected_names = ["Slave", "Func", "Addr", "Count", "CRC"]
        assert actual_names == expected_names

    @pytest.mark.rule("byte-refs-one-based")
    @pytest.mark.parametrize(
        "spec",
        ["X:U0", "X:H0-2", "X:H3-0", "X:H0-*", "X:B0.3", "X:0"],
    )
    def test_byte_index_zero_is_refused(self, spec):
        """A byte reference of 0 fails at parse: it used to be Python's -1, the LAST byte, on every reader and on inject."""
        with pytest.raises(
            ValueError, match=r"Invalid byte index: 0 \(bytes are numbered from 1\)"
        ):
            parse_format_spec(spec)

    def test_zero_inside_a_longer_number_is_that_number(self):
        """U10 and U100 are bytes 10 and 100; only a reference equal to 0 is refused."""
        cols = parse_format_spec("A:U10 B:U100")
        assert [col.byte_indices for col in cols] == [[9], [99]], "1-based -> 0-based"

    def test_three_digits_are_one_byte(self):
        """U111 is byte 111 and U123 byte 123; the digit-run heuristic that read them as bytes 1,1,1 is gone."""
        cols = parse_format_spec("A:U111 B:U123")
        assert [col.byte_indices for col in cols] == [[110], [122]], "a number is a byte"

    @pytest.mark.parametrize("spec", ["X:", "u16", ":U1"])
    def test_token_without_name_and_type_is_refused(self, spec):
        """A token that is not Name:Type is a ValueError naming it, never an IndexError from the decoder."""
        with pytest.raises(ValueError, match="Invalid column: "):
            parse_format_spec(spec)


# ── apply_format ─────────────────────────────────────────────────────────


def _modbus_crc(data: bytes) -> int:
    """Helper: compute Modbus CRC-16 for test frame construction."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
    return crc


def _modbus_frame(payload: bytes) -> bytes:
    """Helper: build a complete Modbus frame with CRC."""
    crc = _modbus_crc(payload)
    return payload + struct.pack("<H", crc)


class TestApplyFormat:
    """Tests for applying format specs to raw data."""

    def test_hex_single_byte(self):
        """Single byte formats as 2-char hex."""
        cols = parse_format_spec("Slave:H1")
        headers, values = apply_format(b"\x01", cols)
        assert headers == ["Slave"]
        assert values == ["01"]

    def test_unsigned_two_bytes(self):
        """Two-byte unsigned decimal big-endian."""
        cols = parse_format_spec("Addr:U1-2")
        headers, values = apply_format(b"\x00\x0a", cols)
        assert values == ["10"], "0x000A = 10"

    def test_signed_negative(self):
        """Signed decimal shows sign."""
        cols = parse_format_spec("Temp:I1-2")
        headers, values = apply_format(b"\xff\xfe", cols)
        assert values == ["-2"]

    def test_signed_positive(self):
        """Signed decimal shows + for positive."""
        cols = parse_format_spec("Temp:I1")
        headers, values = apply_format(b"\x7f", cols)
        assert values == ["+127"]

    def test_string_printable(self):
        """String type shows printable chars, dots for unprintable."""
        cols = parse_format_spec("Name:S1-5")
        headers, values = apply_format(b"Hi\x00AB", cols)
        assert values == ["Hi.AB"]

    def test_float_value(self):
        """Float type decodes IEEE 754."""
        val_bytes = struct.pack(">f", 3.14)
        cols = parse_format_spec("Temp:F1-4")
        _, values = apply_format(val_bytes, cols)
        assert float(values[0]) == pytest.approx(3.14, abs=0.01)

    def test_bit_field(self):
        """Bit field extracts single bit."""
        cols = parse_format_spec("Enable:B1.0 Error:B1.7")
        # byte 0 = 0x81 = 10000001
        _, values = apply_format(b"\x81", cols)
        assert values == ["1", "1"], "bit 0 = 1, bit 7 = 1"

    def test_bit_field_multi_byte_value(self):
        """Multi-byte bit field extracts value from bit range."""
        # Arrange - bytes 1-2 = 0x0180 (big-endian), bits 7-9
        # 0x0180 = 0000_0001_1000_0000, bits 7-9 = 011 = 3
        cols = parse_format_spec("Mode:B1-2.7-9")
        data = b"\x01\x80"

        # Act
        _, values = apply_format(data, cols)

        # Assert
        actual = int(values[0])
        expected = 3
        assert actual == expected, "bits 7-9 of 0x0180 = 3"

    def test_bit_field_multi_byte_all_ones(self):
        """Multi-byte bit field with all bits set in range."""
        # Arrange - 0xFFFF, bits 4-7 = 1111 = 15
        cols = parse_format_spec("Nibble:B1-2.4-7")
        data = b"\xff\xff"

        # Act
        _, values = apply_format(data, cols)

        # Assert
        actual = int(values[0])
        expected = 15
        assert actual == expected, "bits 4-7 all set = 15"

    def test_binary_bit_field_ascending_reads_msb_first(self):
        """Lowercase b prints the bits as a binary string; an ascending range reads bit 7 leftmost."""
        # Arrange - 0x06 = 0000_0110
        cols = parse_format_spec("Flags:b1.0-7 Value:B1.0-7")

        # Act
        _, values = apply_format(b"\x06", cols)

        # Assert
        expected = ["00000110", "6"]
        assert values == expected, "b shows the bits, B shows the same bits as a number"

    def test_binary_bit_field_descending_reverses(self):
        """A descending b range reverses the string, so bit 0 is leftmost."""
        # Arrange - 0x06 = 0000_0110, read bit 7 down to bit 0
        cols = parse_format_spec("Flags:b1.7-0")

        # Act
        _, values = apply_format(b"\x06", cols)

        # Assert
        expected = ["01100000"]
        assert values == expected, "7-0 lists bit 0 first"

    def test_padding_skipped_in_output(self):
        """Padding columns are not included in headers or values."""
        # Arrange
        cols = parse_format_spec("A:H1 Pad:_2-3 B:H4")
        data = b"\x01\x02\x03\x04"

        # Act
        headers, values = apply_format(data, cols)

        # Assert
        assert headers == ["A", "B"], "padding skipped"
        assert values == ["01", "04"], "only non-padding values"

    def test_wildcard_expands(self):
        """Wildcard h1-* expands to cover all bytes (spaced per-byte hex)."""
        cols = parse_format_spec("Data:h1-*")
        _, values = apply_format(b"\x01\x02\x03", cols)
        assert values == ["01 02 03"]

    def test_hex_combined_multi_byte(self):
        """H with multi-byte range produces combined hex (no spaces)."""
        cols = parse_format_spec("Val:H1-3")
        _, values = apply_format(b"\x01\x02\x03", cols)
        assert values == ["010203"]

    def test_modbus_read_request(self):
        """Full Modbus read request decodes correctly."""
        # Slave=1, Func=3, Addr=0, Count=10
        payload = bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x0A])
        frame = _modbus_frame(payload)
        spec = "Slave:H1 Func:H2 Addr:U3-4 Count:U5-6 CRC:crc16-modbus_le"
        cols = parse_format_spec(spec)
        reset_crc_registry()
        headers, values = apply_format(frame, cols)
        assert headers == ["Slave", "Func", "Addr", "Count", "CRC"]
        assert values[0] == "01", "Slave"
        assert values[1] == "03", "Func"
        assert values[2] == "0", "Addr"
        assert values[3] == "10", "Count"
        # CRC should be a 4-char hex string
        assert len(values[4]) == 4

    def test_wildcard_with_crc(self):
        """Wildcard excludes CRC bytes at end."""
        # 6 data bytes + 2 CRC bytes = 8 total
        payload = b"\x01\x02ABCD"
        frame = _modbus_frame(payload)
        spec = "Data:h1-* CRC:crc16-modbus_le"
        cols = parse_format_spec(spec)
        reset_crc_registry()
        headers, values = apply_format(frame, cols)
        # Data should be first 6 bytes, not including CRC (h = spaced)
        assert "01 02 41 42 43 44" == values[0]


# ── diff_columns ──────────────────────────────────────────────────────────


class TestDiffColumns:
    """Tests for column-based diff comparison."""

    def test_all_match(self):
        """All bytes match → all column statuses are 'match'."""
        data = b"\x01\x03\x00\x0a"
        mask = b"\xff\xff\xff\xff"
        cols = parse_format_spec("Slave:H1 Func:H2 Addr:U3-4")
        headers, exp_vals, act_vals, statuses = diff_columns(data, data, mask, cols)
        assert all(status == "match" for status in statuses)

    def test_mismatch_column(self):
        """Byte mismatch in a column → that column is 'mismatch'."""
        expected = b"\x01\x03\x00\x0a"
        actual = b"\x01\x04\x00\x0a"
        mask = b"\xff\xff\xff\xff"
        cols = parse_format_spec("Slave:H1 Func:H2 Addr:U3-4")
        _, _, _, statuses = diff_columns(actual, expected, mask, cols)
        assert statuses[0] == "match", "Slave matches"
        assert statuses[1] == "mismatch", "Func differs"
        assert statuses[2] == "match", "Addr matches"

    def test_wildcard_column(self):
        """Wildcard mask bytes → column status is 'wildcard' (dimmed)."""
        expected = b"\x01\x00\x03"
        actual = b"\x01\xff\x03"
        mask = b"\xff\x00\xff"
        cols = parse_format_spec("A:H1 B:H2 C:H3")
        _, _, _, statuses = diff_columns(actual, expected, mask, cols)
        assert statuses[1] == "wildcard", "wildcard byte, dimmed display"

    def test_crc_verify_pass(self):
        """CRC column shows 'match' when CRC is valid."""
        payload = bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x0A])
        frame = _modbus_frame(payload)
        mask = b"\xff" * len(frame)
        spec = "Slave:H1 Func:H2 Addr:U3-4 Count:U5-6 CRC:crc16-modbus_le"
        cols = parse_format_spec(spec)
        reset_crc_registry()
        _, _, _, statuses = diff_columns(frame, frame, mask, cols)
        assert statuses[-1] == "match", "CRC valid"

    def test_crc_verify_fail(self):
        """CRC column shows 'mismatch' when CRC is corrupt."""
        payload = bytes([0x01, 0x03, 0x00, 0x00, 0x00, 0x0A])
        frame = _modbus_frame(payload)
        # Corrupt the CRC
        corrupted = bytearray(frame)
        corrupted[-1] ^= 0xFF
        corrupted = bytes(corrupted)
        mask = b"\xff" * len(frame)
        spec = "Slave:H1 Func:H2 Addr:U3-4 Count:U5-6 CRC:crc16-modbus_le"
        cols = parse_format_spec(spec)
        reset_crc_registry()
        _, _, _, statuses = diff_columns(corrupted, frame, mask, cols)
        assert statuses[-1] == "mismatch", "CRC invalid"

    def test_padding_skipped_in_diff(self):
        """Padding columns are excluded from diff output."""
        # Arrange
        data = b"\x01\x02\x03\x04"
        mask = b"\xff\xff\xff\xff"
        cols = parse_format_spec("A:H1 Pad:_2-3 B:H4")

        # Act
        headers, _, _, statuses = diff_columns(data, data, mask, cols)

        # Assert
        assert headers == ["A", "B"], "padding not in output"
        assert len(statuses) == 2, "only 2 columns"


class TestShortData:
    """Data shorter than the spec renders ``?``, never a zero-padded number."""

    def test_columns_past_the_data_show_a_marker(self):
        """Every column that reaches past three bytes is ?; U3-4 used to read 512 and F3-6 a denormal float."""
        cols = parse_format_spec("Slave:H1 Func:H2 Addr:U3-4 Temp:I3-4 Flt:F3-6 Bit:B3-4.1")
        _, values = apply_format(b"\x01\x03\x02", cols)
        assert values == ["01", "03", "?", "?", "?", "?"], "present columns decode, the rest are ?"

    @pytest.mark.rule("crc-column-verifies")
    def test_crc_on_data_shorter_than_its_width(self):
        """A 2-byte CRC column on a 1-byte packet is ?; it used to wrap to index -1 and show 0101."""
        reset_crc_registry()
        _, values = apply_format(b"\x01", parse_format_spec("D:H1 CRC:crc16-modbus"))
        assert values == ["01", "?"]

    def test_diff_reports_missing_with_the_marker(self):
        """In a diff a short actual gives status missing and value ? for each column past it, the CRC included."""
        # Arrange
        payload = bytes([0x01, 0x03, 0x02, 0x00, 0x0A])
        frame = _modbus_frame(payload)
        cols = parse_format_spec("Slave:H1 Func:H2 Len:U3 Reg:U4-5 CRC:crc16-modbus")
        reset_crc_registry()

        # Act
        _, _, act_values, statuses = diff_columns(
            b"\x01\x03\x02", frame, b"\xff" * len(frame), cols
        )

        # Assert
        assert statuses == ["match", "match", "match", "missing", "missing"]
        assert act_values[3:] == ["?", "?"], "a missing column shows no invented value"


class TestCrcColumnStatus:
    """The CRC column verifies the CRC the packet carries; it does not compare raw bytes."""

    _SPEC = "Slave:H1 Func:H2 Len:U3 Reg:U4-5 CRC:crc16-modbus"

    @pytest.mark.rule("crc-column-verifies")
    def test_valid_crc_against_a_wildcarded_expect_matches(self):
        """A valid CRC is match when the expect pattern wildcards the CRC bytes (the raw compare said mismatch)."""
        # Arrange
        payload = bytes([0x01, 0x03, 0x02, 0x00, 0x0A])
        frame = _modbus_frame(payload)
        expected, mask = parse_pattern("01 03 02 00 0A ** **")
        reset_crc_registry()

        # Act
        _, _, _, statuses = diff_columns(frame, expected, mask, parse_format_spec(self._SPEC))

        # Assert
        assert statuses[-1] == "match", "the CRC verifies over the payload"

    @pytest.mark.rule("crc-column-verifies")
    def test_invalid_crc_against_its_own_literal_mismatches(self):
        """An invalid CRC is mismatch even when the expect pattern spells out those same bytes."""
        # Arrange
        frame = bytes([0x01, 0x03, 0x02, 0x00, 0x0A, 0xDE, 0xAD])
        expected, mask = parse_pattern("01 03 02 00 0A DE AD")
        reset_crc_registry()

        # Act
        _, _, _, statuses = diff_columns(frame, expected, mask, parse_format_spec(self._SPEC))

        # Assert
        assert statuses[-1] == "mismatch", "DE AD is not the Modbus CRC of the payload"

    def test_valid_crc_against_a_different_literal_mismatches(self):
        """A valid CRC still mismatches an expect pattern that spells out other CRC bytes."""
        # Arrange
        payload = bytes([0x01, 0x03, 0x02, 0x00, 0x0A])
        frame = _modbus_frame(payload)
        expected, mask = parse_pattern("01 03 02 00 0A DE AD")
        reset_crc_registry()

        # Act
        _, _, _, statuses = diff_columns(frame, expected, mask, parse_format_spec(self._SPEC))

        # Assert
        assert statuses[-1] == "mismatch", "the pattern asked for DE AD"

    def test_explicit_data_range_is_honored(self):
        """crc16-modbus(2-3) computes over bytes 2-3 only, so a CRC that skips a sync byte verifies with the range and not without."""
        # Arrange - the CRC covers bytes 2-3, not the AA sync byte
        body = b"\xaa\x01\x02"
        frame = body + struct.pack("<H", _modbus_crc(body[1:]))
        mask = b"\xff" * len(frame)
        reset_crc_registry()

        # Act
        _, _, _, with_range = diff_columns(
            frame, frame, mask, parse_format_spec("Sync:H1 Data:H2-3 CRC:crc16-modbus(2-3)")
        )
        _, _, _, without_range = diff_columns(
            frame, frame, mask, parse_format_spec("Sync:H1 Data:H2-3 CRC:crc16-modbus")
        )

        # Assert
        assert with_range[-1] == "match", "computed over the range the spec gave"
        assert without_range[-1] == "mismatch", "the default range includes the sync byte"

    def test_data_range_past_the_actual_is_missing(self):
        """A data range the actual does not reach reports missing, not a CRC over a truncated slice."""
        frame = _modbus_frame(b"\xaa\x01\x02")
        reset_crc_registry()
        _, _, _, statuses = diff_columns(
            frame, frame, b"\xff" * len(frame), parse_format_spec("Sync:H1 CRC:crc16-modbus(1-9)")
        )
        assert statuses[-1] == "missing"


class TestPartialMask:
    """A multi-byte column honors the wildcard mask per byte, not only when every byte is masked."""

    def test_masked_byte_may_differ(self):
        """Addr:U3-4 against ** 10 is match when only the masked byte differs, mismatch when the spelled-out byte does."""
        # Arrange
        expected, mask = parse_pattern("01 03 ** 10")
        cols = parse_format_spec("Slave:H1 Func:H2 Addr:U3-4")

        # Act
        _, _, _, masked_differs = diff_columns(b"\x01\x03\xff\x10", expected, mask, cols)
        _, _, _, literal_differs = diff_columns(b"\x01\x03\xff\x11", expected, mask, cols)

        # Assert
        assert masked_differs[2] == "match", "byte 3 is wildcarded"
        assert literal_differs[2] == "mismatch", "byte 4 is spelled out and differs"


# ── Hex View Column API ──────────────────────────────────────────────────


class TestHexViewColumns:
    """Tests for hex_view column-based API."""

    def test_empty(self):
        """Empty bytes produce empty value."""
        from termapy.builtins.viz.hex_view import format_columns

        headers, values = format_columns(b"")
        assert headers == ["Hex"]
        assert values == [""]

    def test_multiple_bytes(self):
        """Multiple bytes as spaced hex."""
        from termapy.builtins.viz.hex_view import format_columns

        reset_crc_registry()
        headers, values = format_columns(b"\x01\x02\x0a")
        assert headers == ["Hex"]
        assert values == ["01 02 0A"]

    def test_diff_match(self):
        """All matching bytes → match status."""
        from termapy.builtins.viz.hex_view import diff_columns

        reset_crc_registry()
        _, _, _, statuses = diff_columns(b"\x01\x02", b"\x01\x02", b"\xff\xff")
        assert statuses == ["match"]

    def test_diff_mismatch(self):
        """Mismatched bytes → mixed status (per-byte coloring)."""
        from termapy.builtins.viz.hex_view import diff_columns

        reset_crc_registry()
        _, _, act_values, statuses = diff_columns(b"\x01\xff", b"\x01\x02", b"\xff\xff")
        assert statuses == ["mixed"], "per-byte markup"
        assert "01" in act_values[0], "matching byte present"
        assert "FF" in act_values[0], "mismatched byte present"


# ── Text View Column API ─────────────────────────────────────────────────


class TestTextViewColumns:
    """Tests for text_view column-based API."""

    def test_empty(self):
        """Empty bytes produce empty value."""
        from termapy.builtins.viz.text_view import format_columns

        headers, values = format_columns(b"")
        assert headers == ["Text"]
        assert values == [""]

    def test_printable(self):
        """Printable ASCII shows as characters."""
        from termapy.builtins.viz.text_view import format_columns

        reset_crc_registry()
        headers, values = format_columns(b"Hi")
        assert values == ["Hi"]

    def test_unprintable(self):
        """Unprintable bytes show as dots."""
        from termapy.builtins.viz.text_view import format_columns

        reset_crc_registry()
        _, values = format_columns(b"\x80\x81")
        assert values == [".."]


# ── Modbus View Column API ───────────────────────────────────────────────


# ── Visualizer Loader ────────────────────────────────────────────────────


class TestLoadVisualizersFromDir:
    """Tests for visualizer discovery and loading."""

    def test_builtins_load(self):
        """Built-in viz directory loads Hex and Text."""
        vizs = load_visualizers_from_dir(builtins_viz_dir(), "built-in")

        names = [v.name for v in vizs]
        assert "Hex" in names
        assert "Text" in names

    def test_builtin_sort_order(self):
        """Hex sorts before Text."""
        vizs = load_visualizers_from_dir(builtins_viz_dir(), "built-in")

        by_name = {v.name: v for v in vizs}
        assert by_name["Hex"].sort_order < by_name["Text"].sort_order

    def test_builtin_description(self):
        """Built-ins have descriptions."""
        vizs = load_visualizers_from_dir(builtins_viz_dir(), "built-in")

        by_name = {v.name: v for v in vizs}
        assert by_name["Hex"].description != ""
        assert by_name["Text"].description != ""

    def test_empty_dir(self, tmp_path):
        """Empty directory returns no visualizers."""
        vizs = load_visualizers_from_dir(tmp_path, "test")

        assert vizs == []

    def test_nonexistent_dir(self, tmp_path):
        """Non-existent directory returns no visualizers."""
        vizs = load_visualizers_from_dir(tmp_path / "nope", "test")

        assert vizs == []

    def test_skip_underscore(self, tmp_path):
        """Files starting with _ are skipped."""
        (tmp_path / "_hidden.py").write_text(
            'NAME = "Hidden"\n'
            'def format_columns(d): return ["Col"], ["val"]\n'
            'def diff_columns(a, e, m): return ["Col"], ["e"], ["a"], ["match"]\n'
        )
        vizs = load_visualizers_from_dir(tmp_path, "test")

        assert vizs == []

    def test_custom_visualizer(self, tmp_path):
        """Custom .py file with valid column exports loads correctly."""
        (tmp_path / "custom.py").write_text(
            'NAME = "Custom"\n'
            'DESCRIPTION = "A test visualizer"\n'
            "SORT_ORDER = 99\n"
            'def format_columns(d): return ["Col"], ["custom"]\n'
            'def diff_columns(a, e, m): return ["Col"], ["e"], ["a"], ["match"]\n'
        )
        vizs = load_visualizers_from_dir(tmp_path, "test")

        assert len(vizs) == 1
        assert vizs[0].name == "Custom"
        assert vizs[0].description == "A test visualizer"
        assert vizs[0].sort_order == 99
        assert vizs[0].source == "test"
        actual_headers, actual_values = vizs[0].format_columns(b"")
        assert actual_values == ["custom"]

    def test_missing_name_skipped(self, tmp_path):
        """File without NAME is skipped."""
        (tmp_path / "bad.py").write_text(
            "def format_columns(d): return [], []\n"
            "def diff_columns(a, e, m): return [], [], [], []\n"
        )
        vizs = load_visualizers_from_dir(tmp_path, "test")

        assert vizs == []

    def test_missing_format_columns_skipped(self, tmp_path):
        """File without format_columns is skipped."""
        (tmp_path / "bad.py").write_text(
            'NAME = "Bad"\ndef diff_columns(a, e, m): return [], [], [], []\n'
        )
        vizs = load_visualizers_from_dir(tmp_path, "test")

        assert vizs == []

    def test_defaults(self, tmp_path):
        """SORT_ORDER defaults to 50, DESCRIPTION to empty."""
        (tmp_path / "minimal.py").write_text(
            'NAME = "Min"\n'
            "def format_columns(d): return [], []\n"
            "def diff_columns(a, e, m): return [], [], [], []\n"
        )
        vizs = load_visualizers_from_dir(tmp_path, "test")

        assert vizs[0].sort_order == 50
        assert vizs[0].description == ""

    def test_broken_file_skipped(self, tmp_path):
        """File with syntax error is skipped without crashing."""
        (tmp_path / "broken.py").write_text("def bad(:\n")
        vizs = load_visualizers_from_dir(tmp_path, "test")

        assert vizs == []


# -- Demo AT visualizer -------------------------------------------------------


# ── Bit-field extract / inject: the decode + encode twins ───────────────────


class TestColumnValueTwins:
    """``extract_column_value`` / ``inject_column_value`` share the language's
    semantics: bytes combined in SPEC index order, bit indices LSB0."""

    def test_extract_single_bit(self):
        """A single-bit field reads that bit as 0 or 1, not the masked value."""
        col = parse_format_spec("F:B1.3")[0]
        assert extract_column_value(b"\x08", col) == 1, "bit 3 of 0x08"
        assert extract_column_value(b"\x00", col) == 0

    def test_extract_multibyte_descending_refs(self):
        """B4-1 reads an LE-stored word MSB-first, so bit 15 is the high byte's top bit."""
        # B4-1 = bytes MSB-first over LE-stored data (the register idiom)
        col = parse_format_spec("ON:B4-1.15")[0]
        assert extract_column_value((0x8008).to_bytes(4, "little"), col) == 1, "bit 15 of LE 0x8008"

    def test_extract_slice(self):
        """A bit range is shifted down to its LSB, yielding the field's value."""
        col = parse_format_spec("M:B2-1.4-6")[0]
        assert extract_column_value((0x50).to_bytes(2, "little"), col) == 5, "bits 4-6 of 0x50"

    def test_inject_round_trip(self):
        """Injecting a value then extracting returns it and leaves other bits alone."""
        col = parse_format_spec("UEN:B4-1.8-9")[0]
        data = (0x8008).to_bytes(4, "little")
        out = inject_column_value(data, col, 2)
        assert extract_column_value(out, col) == 2, "inject then extract is identity"
        assert extract_column_value(out, parse_format_spec("ON:B4-1.15")[0]) == 1, (
            "neighboring bits untouched"
        )

    def test_inject_clears(self):
        """Injecting 0 clears just the field's bit and preserves the rest."""
        col = parse_format_spec("ON:B4-1.15")[0]
        out = inject_column_value((0x8008).to_bytes(4, "little"), col, 0)
        assert out == (0x0008).to_bytes(4, "little"), "only bit 15 changed"

    def test_inject_value_too_big(self):
        """A value wider than the field is refused, not truncated into it."""
        col = parse_format_spec("ON:B4-1.15")[0]
        with pytest.raises(ValueError, match=r"Invalid value: 2 \(ON is 1 bit\)"):
            inject_column_value(bytes(4), col, 2)

    def test_not_a_bit_field(self):
        """Extracting from a non-bit column is an error naming the column."""
        col = parse_format_spec("T:U1-2")[0]
        with pytest.raises(ValueError, match="Not a bit field: T"):
            extract_column_value(bytes(2), col)

    def test_refs_past_the_data(self):
        """Byte refs beyond the data length raise instead of reading as zero."""
        col = parse_format_spec("ON:B4-1.15")[0]
        with pytest.raises(ValueError, match="runs past 2 bytes"):
            extract_column_value(bytes(2), col)


class TestSingleBitMultiByte:
    """A single bit over a multi-byte ref combines the bytes like a range.

    The old branch read only the FIRST referenced byte, so ON:B4-1.15
    (bit 15 of an LE-stored register word) rendered 0 while the word was
    0x8008 -- caught by the CLI gold on /mem.read U1MODE.
    """

    def test_display_matches_the_extract_twin(self):
        """The rendered bit and extract_column_value agree on a multi-byte word."""
        col = parse_format_spec("ON:B4-1.15")[0]
        data = (0x8008).to_bytes(4, "little")
        assert _format_column_value(data, col) == "1", "the display branch"
        assert extract_column_value(data, col) == 1, "and the value twin agree"

    def test_single_byte_unchanged(self):
        """A single-bit field over one byte still renders as before the fix."""
        col = parse_format_spec("F:B1.3")[0]
        assert _format_column_value(bytes([0x08]), col) == "1", "B1.3 as before"
