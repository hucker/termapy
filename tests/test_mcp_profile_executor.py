"""Tests for the profile-aware MCP request/response executor.

The executor turns bare device commands (e.g. ``AT+TEMP``) into a
shaped JSON value when the active profile declares a response schema.
This is the bridge from "termapy sent some bytes" to "the LLM gets
{'celsius': 23.4}".

These tests build an MCPHost with no real serial port and stub the
plumbing:
  - ``host.engine`` is monkeypatched to report ``is_connected=True``.
  - ``host.ctx.serial.write`` (what ``ctx.serial.send`` writes through)
    records outbound bytes.
  - Inbound device replies are simulated by feeding lines into
    ``host.repl.feed_lines()`` from a helper thread (so the
    ``wait_for_lines`` blocking loop sees them as fresh arrivals).

Each format (none/literal/regex/lines/json), error_detection, the
fall-through (unmapped bare line, slash command, no profile loaded),
and the stale-line archival are covered.
"""

from __future__ import annotations

import asyncio
import json
import threading

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed; install with [mcp] extra")

from termapy.defaults import default_cfg
from termapy.mcp.server import MCPHost  # noqa: E402

# ── Fixtures ────────────────────────────────────────────────────────────────


@pytest.fixture
def host(tmp_path, monkeypatch):
    """Build an MCPHost with no port, with a fake-connected engine.

    ``engine.is_connected`` is a property; we override it on the
    instance's class for the duration of the test.  The context's
    ``serial.write`` -- what ``ctx.serial.send`` writes through -- is
    captured so tests can assert on outbound bytes.
    """
    cfg = default_cfg()
    cfg["port"] = ""
    cfg["echo"] = False
    # Wire-level settings live in cfg now (profile.transport retired).
    # Tests assert b"AT\r\n" wire bytes; cfg must agree.
    cfg["eol"] = "\r\n"
    cfg["encoding"] = "utf-8"
    cfg["default_response_timeout_ms"] = 500
    config_path = tmp_path / "cfg" / "test.cfg"
    config_path.parent.mkdir()
    config_path.write_text(json.dumps(cfg))
    for sub in ("plugin", "ss", "run", "cap"):
        (config_path.parent / sub).mkdir(exist_ok=True)
    h = MCPHost(cfg, str(config_path), verbose=False)

    # Force is_connected=True on the engine.  The property lives on
    # the class; patch at the class level for this test only.
    monkeypatch.setattr(type(h.engine), "is_connected", property(lambda _self: True))

    # Capture outbound bytes; suppress the real port write (there is no port).
    sent: list[bytes] = []
    # Both doors to the one write: the profile path sends through
    # ctx.serial.write, the fall-through hands dispatch_full the host's
    # _serial_write (the same function in production).
    h.ctx.serial.write = sent.append
    monkeypatch.setattr(h, "_serial_write", sent.append)
    h._sent = sent  # ty: ignore[unresolved-attribute] -- convenience handle for tests
    return h


def _load_profile(host: MCPHost, profile: dict) -> None:
    """Install a profile into the active_profile namespace directly.

    Bypasses /profile.load's schema validation.  Wire-level settings
    no longer live in the profile, so this matches what /profile.load
    does end-to-end.
    """
    ns = host.ctx.ns("active_profile")
    ns.clear()
    ns.update(profile)


def _reply_after_send(host: MCPHost, lines: list[str]) -> None:
    """Schedule ``lines`` to be fed to the engine AFTER the next serial_write.

    The race we need to avoid: if we push lines before _dispatch_via_profile
    drains the recent-lines buffer, those lines get archived as stale
    pre_send_drain events instead of being treated as the response.
    Hooking into the captured ctx.serial.write so the push happens after
    the executor has sent its bytes guarantees correct ordering.
    """
    pushed = threading.Event()
    original_write = host.ctx.serial.write

    def _wrapped(data: bytes) -> None:
        original_write(data)
        if pushed.is_set():
            return
        pushed.set()

        def _push() -> None:
            host.repl.feed_lines(lines)

        threading.Thread(target=_push, daemon=True).start()

    host.ctx.serial.write = _wrapped


# ── Profile fixtures ────────────────────────────────────────────────────────


def _profile_with(commands: dict, *, error_detection: dict | None = None) -> dict:
    """Compose a minimal v2 profile around the supplied commands dict.

    Wire-level settings (eol, encoding, timeouts) live in the host's
    cfg, not the profile -- see the host fixture above.
    """
    p = {
        "profile_version": 2,
        "profile_revision": "1.0.0",
        "commands": commands,
    }
    if error_detection is not None:
        p["error_detection"] = error_detection
    return p


# ── Format coverage ─────────────────────────────────────────────────────────


class TestLiteralFormat:
    @pytest.mark.timing
    def test_returns_matched_when_response_equals_pattern(self, host):
        """A literal match returns the text, and the wire bytes use the cfg line ending."""
        # Arrange
        _load_profile(
            host,
            _profile_with(
                {
                    "AT": {
                        "help": "Connectivity test.",
                        "response": {"format": "literal", "pattern": "OK", "timeout_ms": 200},
                    },
                }
            ),
        )
        _reply_after_send(host, ["OK"])
        # Act
        result = asyncio.run(host.run_command_async("AT", "normal", 5.0))
        # Assert
        actual_value = result["value"]
        expected_value = "OK"
        assert result["success"] is True, "literal hit succeeds"
        assert actual_value == expected_value, "literal returns the matched text"
        assert host._sent == [b"AT\r\n"], "wire bytes match cfg.line_ending"

    @pytest.mark.timing
    def test_returns_failure_when_response_differs(self, host):
        """A reply that differs from the literal pattern fails with a mismatch error."""
        # Arrange
        _load_profile(
            host,
            _profile_with(
                {
                    "AT": {
                        "help": "Connectivity test.",
                        "response": {"format": "literal", "pattern": "OK", "timeout_ms": 200},
                    },
                }
            ),
        )
        _reply_after_send(host, ["NOPE"])
        # Act
        result = asyncio.run(host.run_command_async("AT", "normal", 5.0))
        # Assert
        assert result["success"] is False, "non-matching literal fails"
        assert "did not match" in result["error"], "error names format mismatch"


class TestRegexFormat:
    @pytest.mark.timing
    def test_named_groups_with_type_coercion(self, host):
        """Named groups are coerced to their types in data; value keeps the raw reply."""
        # Arrange
        _load_profile(
            host,
            _profile_with(
                {
                    "AT+TEMP": {
                        "help": "Read temperature.",
                        "response": {
                            "format": "regex",
                            "pattern": r"(?P<celsius>-?\d+\.\d+)C",
                            "types": {"celsius": "float"},
                            "timeout_ms": 200,
                        },
                    },
                }
            ),
        )
        _reply_after_send(host, ["23.4C"])
        # Act
        result = asyncio.run(host.run_command_async("AT+TEMP", "normal", 5.0))
        # Assert -- structure in data; raw wire text in value
        actual = result["data"]
        expected = {"celsius": 23.4}
        assert result["success"] is True, "regex hit succeeds"
        assert actual == expected, "named group coerced to float, in data"
        assert result["value"] == "23.4C", "raw response text kept in value"

    @pytest.mark.timing
    def test_regex_no_match_fails_with_raw(self, host):
        """A regex miss fails but keeps the raw reply in value and leaves data None."""
        # Arrange
        _load_profile(
            host,
            _profile_with(
                {
                    "AT+TEMP": {
                        "help": "Read temperature.",
                        "response": {
                            "format": "regex",
                            "pattern": r"(?P<celsius>-?\d+\.\d+)C",
                            "types": {"celsius": "float"},
                            "timeout_ms": 200,
                        },
                    },
                }
            ),
        )
        _reply_after_send(host, ["bogus"])
        # Act
        result = asyncio.run(host.run_command_async("AT+TEMP", "normal", 5.0))
        # Assert
        assert result["success"] is False, "non-matching regex fails"
        assert result["value"] == "bogus", "raw text preserved on parse failure"
        assert result["data"] is None, "no structure faked from a failed parse"


class TestLinesFormat:
    @pytest.mark.timing
    def test_collects_until_terminator(self, host):
        """Lines collect up to the terminator; it and anything after are excluded."""
        # Arrange — multi-line reply ending with OK terminator
        _load_profile(
            host,
            _profile_with(
                {
                    "AT+INFO": {
                        "help": "Multi-line info.",
                        "response": {
                            "format": "lines",
                            "terminator": "^OK$",
                            "timeout_ms": 200,
                        },
                    },
                }
            ),
        )
        _reply_after_send(host, ["model=DEMO", "version=1.0", "OK", "stale_after_ok"])
        # Act
        result = asyncio.run(host.run_command_async("AT+INFO", "normal", 5.0))
        # Assert -- the line list is structure, so it lives in data
        actual = result["data"]
        expected = ["model=DEMO", "version=1.0"]
        assert result["success"] is True, "lines collection succeeds"
        assert actual == expected, "terminator excluded; later lines dropped"


class TestTextFormat:
    @pytest.mark.timing
    def test_returns_raw_joined_text(self, host):
        """format=text returns the reply lines newline-joined, with no parsing."""
        # Arrange -- format=text: unstructured human-oriented output,
        # no pattern needed.  Value is the newline-joined response.
        _load_profile(
            host,
            _profile_with(
                {
                    "HELP": {
                        "help": "Help screen.",
                        "response": {"format": "text", "timeout_ms": 200},
                    },
                }
            ),
        )
        _reply_after_send(host, ["Commands:", "  rev  Show revision"])
        # Act
        result = asyncio.run(host.run_command_async("HELP", "normal", 5.0))
        # Assert
        actual = result["value"]
        expected = "Commands:\n  rev  Show revision"
        assert result["success"] is True, "text format succeeds"
        assert actual == expected, "raw text handed back unchanged"

    @pytest.mark.timing
    def test_unknown_format_degrades_to_text(self, host):
        """A format name this host doesn't know degrades to text instead of failing."""
        # Arrange -- compatibility policy: a format name from a newer
        # spec revision degrades to text on this host instead of
        # failing, so the data stays usable.
        _load_profile(
            host,
            _profile_with(
                {
                    "STATUS": {
                        "help": "Status.",
                        "response": {"format": "tabular_v3", "timeout_ms": 200},
                    },
                }
            ),
        )
        _reply_after_send(host, ["all good"])
        # Act
        result = asyncio.run(host.run_command_async("STATUS", "normal", 5.0))
        # Assert
        assert result["success"] is True, "unknown format never fails the call"
        assert result["value"] == "all good", "degraded to raw text"


@pytest.mark.rule("destructive-declared")
class TestUnknownSafetyTier:
    def test_unknown_tier_refuses_without_confirm(self, host):
        """An unrecognized safety tier gates like destructive and sends nothing."""
        # Arrange -- fail-safe degrade: a tier this host doesn't know
        # (e.g. a future stronger-than-destructive level) must gate.
        _load_profile(
            host,
            _profile_with(
                {
                    "SPIN": {
                        "help": "Spin the motor.",
                        "safety": "hazardous",
                        "response": {"format": "none", "timeout_ms": 0},
                    },
                }
            ),
        )
        # Act
        result = asyncio.run(host.run_command_async("SPIN", "normal", 5.0))
        # Assert
        marker = result["data"]
        assert result["success"] is False, "unknown tier gates like destructive"
        assert marker["needs_confirmation"] is True, "confirmation marker set"
        assert marker["safety"] == "hazardous", "raw declared tier surfaced"
        assert "unrecognized" in result["error"], "error explains the tier was unrecognized"
        assert host._sent == [], "no bytes hit the wire"

    def test_unknown_tier_runs_with_confirm(self, host):
        """Once confirmed, an unknown-tier command goes out like a confirmed destructive."""
        # Arrange -- after the human approves, the command proceeds
        # exactly like a confirmed destructive one.
        _load_profile(
            host,
            _profile_with(
                {
                    "SPIN": {
                        "help": "Spin the motor.",
                        "safety": "hazardous",
                        "response": {"format": "none", "timeout_ms": 0},
                    },
                }
            ),
        )
        # Act
        result = asyncio.run(host.run_command_async("SPIN", "normal", 5.0, confirm=True))
        # Assert
        assert result["success"] is True, "confirm=true releases the gate"
        assert host._sent == [b"SPIN\r\n"], "bytes went out after approval"


class TestJsonFormat:
    @pytest.mark.timing
    def test_returns_parsed_object(self, host):
        """A JSON reply is parsed into data, while value keeps the raw wire text."""
        # Arrange
        _load_profile(
            host,
            _profile_with(
                {
                    "GET_VOLT": {
                        "help": "Voltage reading (JSON).",
                        "response": {"format": "json", "timeout_ms": 200},
                    },
                }
            ),
        )
        _reply_after_send(host, ['{"voltage": 1.2, "unit": "V"}'])
        # Act
        result = asyncio.run(host.run_command_async("GET_VOLT", "normal", 5.0))
        # Assert -- structure in data, raw wire text in value
        actual = result["data"]
        expected = {"voltage": 1.2, "unit": "V"}
        assert result["success"] is True, "json parse succeeds"
        assert actual == expected, "json parsed into data as a dict"
        assert result["value"] == '{"voltage": 1.2, "unit": "V"}', "raw response text kept in value"


class TestNoneFormat:
    def test_no_reply_succeeds_with_sent_marker(self, host):
        """format=none succeeds on silence with a sent marker in data."""
        # Arrange — no reply scheduled; format=none waits briefly to
        # verify silence and then succeeds when nothing arrives.
        _load_profile(
            host,
            _profile_with(
                {
                    "RESET": {
                        "help": "Reset; no reply.",
                        "response": {"format": "none"},
                    },
                }
            ),
        )
        # Act
        result = asyncio.run(host.run_command_async("RESET", "normal", 5.0))
        # Assert -- the sent marker is structure, so it lives in data; the
        # command name is the envelope's cmd, not duplicated in the marker
        assert result["success"] is True, "silence verified -> success"
        assert result["data"] == {"sent": True}, "sent-marker shape"
        assert result["cmd"] == "RESET", "command name on the envelope"
        assert host._sent == [b"RESET\r\n"], "bytes still went out"

    @pytest.mark.timing
    def test_unexpected_reply_fails_the_contract(self, host):
        """A reply to a no-reply command fails and surfaces the stray output."""
        # Arrange -- profile says no reply, but the device sends one.
        # This is the misconfiguration we want to surface.
        _load_profile(
            host,
            _profile_with(
                {
                    "RESET": {
                        "help": "Reset; no reply.",
                        "response": {"format": "none", "timeout_ms": 200},
                    },
                }
            ),
        )
        _reply_after_send(host, ["OOPS unexpected"])
        # Act
        result = asyncio.run(host.run_command_async("RESET", "normal", 5.0))
        # Assert
        assert result["success"] is False, "contract violation fails"
        assert "Expected no response" in result["error"], "error names the violated contract"
        assert "OOPS unexpected" in result["data"]["unexpected_output"], (
            "rejected output surfaced structurally for the LLM"
        )
        assert result["value"] == 1, "the scalar counts the unexpected lines"

    @pytest.mark.timing
    def test_timeout_zero_opts_out_of_silence_check(self, host):
        """timeout_ms=0 skips the silence check, so a later reply is ignored."""
        # Arrange -- explicit timeout_ms: 0 disables the wait, restoring
        # true fire-and-forget for authors who want it.
        _load_profile(
            host,
            _profile_with(
                {
                    "RESET": {
                        "help": "Hard fire-and-forget.",
                        "response": {"format": "none", "timeout_ms": 0},
                    },
                }
            ),
        )
        # Schedule a reply -- it should be IGNORED because we don't wait.
        _reply_after_send(host, ["this should not be checked"])
        # Act
        result = asyncio.run(host.run_command_async("RESET", "normal", 5.0))
        # Assert -- success even though the device emits something.
        assert result["success"] is True, "timeout_ms=0 opts out of the silence verification"
        assert result["data"] == {"sent": True}, "sent-marker still returned, in data"

    @pytest.mark.timing
    def test_whitespace_only_reply_does_not_fail(self, host):
        """Blank or whitespace-only lines don't count as a reply under format=none."""
        # Arrange -- some devices emit a bare newline as idle artifact.
        # That shouldn't break a format=none contract.
        _load_profile(
            host,
            _profile_with(
                {
                    "RESET": {
                        "help": "Reset; bare newline tolerated.",
                        "response": {"format": "none", "timeout_ms": 200},
                    },
                }
            ),
        )
        _reply_after_send(host, ["", "   ", ""])
        # Act
        result = asyncio.run(host.run_command_async("RESET", "normal", 5.0))
        # Assert
        assert result["success"] is True, "whitespace-only output is not a contract violation"


# ── Error detection ─────────────────────────────────────────────────────────


class TestErrorDetection:
    @pytest.mark.timing
    def test_error_pattern_dominates_response(self, host):
        """An error_detection match fails the call and its message group is the error."""
        # Arrange — even though regex would match, error_detection wins
        _load_profile(
            host,
            _profile_with(
                {
                    "AT+TEMP": {
                        "help": "Read temperature.",
                        "response": {
                            "format": "regex",
                            "pattern": r"(?P<celsius>-?\d+\.\d+)C",
                            "types": {"celsius": "float"},
                        },
                    },
                },
                error_detection={
                    "pattern": r"^ERROR(?::\s*(?P<message>.+))?$",
                },
            ),
        )
        _reply_after_send(host, ["ERROR: sensor unavailable"])
        # Act
        result = asyncio.run(host.run_command_async("AT+TEMP", "normal", 5.0))
        # Assert
        assert result["success"] is False, "error pattern fails the call"
        assert result["error"] == "sensor unavailable", "captured message group surfaces as error"


# ── Destructive-command confirmation gate ───────────────────────────────────


@pytest.mark.rule("destructive-declared")
class TestDestructiveGate:
    """Profile entries with ``safety: destructive`` need an explicit
    ``confirm=True`` on the MCP tool call.  Safe/readonly are unaffected."""

    def test_destructive_without_confirm_refuses(self, host):
        """Destructive without confirm sends nothing and returns a needs_confirmation marker."""
        # Arrange — RESET marked destructive
        _load_profile(
            host,
            _profile_with(
                {
                    "RESET": {
                        "help": "Soft reset; clears RAM.",
                        "safety": "destructive",
                        "response": {"format": "literal", "pattern": "OK", "timeout_ms": 200},
                    },
                }
            ),
        )
        # Act — call without confirm
        result = asyncio.run(host.run_command_async("RESET", "normal", 5.0))
        # Assert — fails BEFORE sending; surfaces an LLM-actionable shape as data
        actual_marker = result["data"]
        expected_marker = {
            "needs_confirmation": True,
            "command": "RESET",
            "safety": "destructive",
            "help": "Soft reset; clears RAM.",
        }
        assert result["success"] is False, "destructive blocks without confirm"
        assert "Confirmation required" in result["error"], (
            "error names the gate so the LLM client can elicit"
        )
        assert actual_marker == expected_marker, "value carries structured marker for client UIs"
        assert host._sent == [], "no bytes hit the wire when gate fires"

    @pytest.mark.timing
    def test_destructive_with_confirm_runs(self, host):
        """confirm=True lets a destructive command out and parses its reply normally."""
        # Arrange
        _load_profile(
            host,
            _profile_with(
                {
                    "RESET": {
                        "help": "Soft reset.",
                        "safety": "destructive",
                        "response": {"format": "literal", "pattern": "OK", "timeout_ms": 200},
                    },
                }
            ),
        )
        _reply_after_send(host, ["OK"])
        # Act — confirm=True
        result = asyncio.run(host.run_command_async("RESET", "normal", 5.0, confirm=True))
        # Assert
        assert result["success"] is True, "confirm=True bypasses the gate"
        assert result["value"] == "OK", "command ran and parsed normally"
        assert host._sent == [b"RESET\r\n"], "bytes went out after confirmation"

    @pytest.mark.timing
    def test_safe_command_ignores_confirm(self, host):
        """A readonly command runs without confirm; the gate is destructive-only."""
        # Arrange — safe (default) command; confirm should be a no-op
        _load_profile(
            host,
            _profile_with(
                {
                    "AT": {
                        "help": "Connectivity test.",
                        "safety": "readonly",
                        "response": {"format": "literal", "pattern": "OK", "timeout_ms": 200},
                    },
                }
            ),
        )
        _reply_after_send(host, ["OK"])
        # Act — call with confirm=False (the gate must not fire on readonly)
        result = asyncio.run(host.run_command_async("AT", "normal", 5.0))
        # Assert
        assert result["success"] is True, "readonly runs without confirm"
        assert host._sent == [b"AT\r\n"], "readonly hit the wire normally"

    @pytest.mark.timing
    def test_mutable_runs_without_confirm(self, host):
        """mutable state changes run without confirm; reversible is not destructive."""
        # Arrange — mutable: changes state but reversible (LED toggle).
        # The gate must NOT fire; only destructive does.
        _load_profile(
            host,
            _profile_with(
                {
                    "AT+LED": {
                        "help": "Set LED state.",
                        "safety": "mutable",
                        "response": {"format": "literal", "pattern": "OK", "timeout_ms": 200},
                    },
                }
            ),
        )
        _reply_after_send(host, ["OK"])
        # Act
        result = asyncio.run(host.run_command_async("AT+LED", "normal", 5.0))
        # Assert
        assert result["success"] is True, "mutable runs without confirm"
        assert host._sent == [b"AT+LED\r\n"], "mutable bytes hit the wire"


# ── Enabled gate (per-command audit toggle) ─────────────────────────────────


class TestEnabledGate:
    """Profile entries with ``enabled: false`` are hidden from the
    executor and fall through to /term.send.  Default-true preserves
    existing curated profiles unchanged.  This is the second line of
    defense after the catalog filter (which hides them from the LLM
    in the first place); the gate exists so even a hand-typed bare
    command can't run a draft entry."""

    def test_disabled_command_refuses(self, host):
        """A hand-typed disabled entry is refused with a disabled marker; nothing sent."""
        # Arrange — entry exists in profile but enabled=false.  The
        # executor MUST refuse (defense in depth: catalog filter
        # already hid it, but if the LLM somehow learned the name
        # we still won't let it run).
        _load_profile(
            host,
            _profile_with(
                {
                    "AT": {
                        "help": "Connection test.",
                        "enabled": False,
                        "safety": "readonly",
                        "response": {"format": "literal", "pattern": "OK", "timeout_ms": 200},
                    },
                }
            ),
        )
        # Act
        result = asyncio.run(host.run_command_async("AT", "normal", 5.0))
        # Assert -- refused; no bytes on the wire; structured marker as data
        actual_marker = result["data"]
        expected_marker = {
            "disabled": True,
            "command": "AT",
            "help": "Connection test.",
        }
        assert result["success"] is False, "disabled commands refuse to run"
        assert "disabled" in result["error"], "error names the gate reason"
        assert actual_marker == expected_marker, "structured marker for client UI"
        assert host._sent == [], "no bytes hit the wire when entry is disabled"

    @pytest.mark.timing
    def test_enabled_default_true_runs_normally(self, host):
        """An entry that omits enabled runs, so existing profiles behave unchanged."""
        # Arrange -- entry omits ``enabled`` entirely.  Default true.
        _load_profile(
            host,
            _profile_with(
                {
                    "AT": {
                        "help": "Connection test.",
                        "safety": "readonly",
                        "response": {"format": "literal", "pattern": "OK", "timeout_ms": 200},
                    },
                }
            ),
        )
        _reply_after_send(host, ["OK"])
        # Act
        result = asyncio.run(host.run_command_async("AT", "normal", 5.0))
        # Assert
        assert result["success"] is True, "enabled-by-default runs normally"
        assert result["value"] == "OK", "executor shaped the response"

    def test_disabled_takes_precedence_over_destructive(self, host):
        """Disabled beats destructive: even confirm=True refuses, with the disabled marker."""
        # Arrange -- destructive AND disabled.  The disabled gate
        # checks first; failure carries the disabled marker, NOT the
        # needs_confirmation marker.  Either way the user gets a
        # refusal -- but the message is "audit and enable" rather
        # than "approve once" because that's the right action.
        _load_profile(
            host,
            _profile_with(
                {
                    "RESET": {
                        "help": "Soft reset.",
                        "enabled": False,
                        "safety": "destructive",
                        "response": {"format": "literal", "pattern": "OK", "timeout_ms": 200},
                    },
                }
            ),
        )
        # Act -- even with confirm=True, disabled refuses
        result = asyncio.run(host.run_command_async("RESET", "normal", 5.0, confirm=True))
        # Assert
        assert result["success"] is False, "disabled refuses regardless of confirm"
        assert result["data"].get("disabled") is True, "disabled marker, not needs_confirmation"
        assert host._sent == [], "no bytes go out for a disabled entry"


# ── Fall-through (no profile / no match / slash) ────────────────────────────


class TestFallThrough:
    def test_slash_command_bypasses_profile(self, host):
        """Slash commands dispatch as termapy commands even with a profile loaded."""
        # Arrange — load a profile, but dispatch a slash command
        _load_profile(
            host,
            _profile_with(
                {
                    "AT": {
                        "help": "x",
                        "response": {"format": "literal", "pattern": "OK"},
                    },
                }
            ),
        )
        # Act
        result = asyncio.run(host.run_command_async("/help", "normal", 5.0))
        # Assert — /help dispatched normally, no serial write
        assert result["success"] is True, "/help still works"
        assert host._sent == [], "slash commands don't hit the wire"

    @pytest.mark.rule("tx-text-one-path")
    def test_unmapped_bare_line_falls_through(self, host):
        """A bare line the profile doesn't map still goes to the device via /term.send."""
        # Arrange — profile loaded but RANDOM not in it.  Bare line
        # should fall through to /term.send (writes bytes, value="").
        _load_profile(
            host,
            _profile_with(
                {
                    "AT": {
                        "help": "x",
                        "response": {"format": "literal", "pattern": "OK"},
                    },
                }
            ),
        )
        # Act
        result = asyncio.run(host.run_command_async("RANDOM", "normal", 5.0))
        # Assert — /term.send returned ok; cfg.line_ending governs the
        # wire for both profile-mapped and fall-through commands now.
        assert result["success"] is True, "fall-through send succeeds"
        assert host._sent and host._sent[0].startswith(b"RANDOM"), (
            "bytes for unmapped command still went out"
        )

    def test_no_profile_loaded_falls_through(self, host):
        """With no profile a bare line is just sent, returning an empty value."""
        # Arrange — never call _load_profile.  Bare AT goes to /term.send.
        # Act
        result = asyncio.run(host.run_command_async("AT", "normal", 5.0))
        # Assert
        assert result["success"] is True, "no-profile send succeeds"
        assert host._sent and host._sent[0].startswith(b"AT"), "AT bytes sent"
        # value should be empty -- /term.send doesn't return data
        assert result["value"] == "", "no profile means no shaped value"


# ── Stale-line archival ─────────────────────────────────────────────────────


class TestStaleArchival:
    @pytest.mark.timing
    def test_pre_send_drain_moves_buffer_to_async_events(self, host):
        """Lines received between calls go to async_events, not into the next response."""
        # Arrange — load a profile, push some "between calls" lines into
        # the recent-lines buffer, then dispatch a profile command.
        _load_profile(
            host,
            _profile_with(
                {
                    "AT": {
                        "help": "x",
                        "response": {"format": "literal", "pattern": "OK", "timeout_ms": 200},
                    },
                }
            ),
        )
        host.repl.feed_lines(["leftover_1", "leftover_2"])
        _reply_after_send(host, ["OK"])
        # Act
        result = asyncio.run(host.run_command_async("AT", "normal", 5.0))
        # Assert -- pre_send_drain archives stale recent-lines into the
        # async_events stream, which run_command_async delivers in the
        # response (and clears the host buffer for next-call delivery).
        assert result["success"] is True, "command itself succeeds"
        archived = [e for e in result["async_events"] if e.get("source") == "pre_send_drain"]
        actual_lines = [e["line"] for e in archived]
        expected_lines = ["leftover_1", "leftover_2"]
        assert actual_lines == expected_lines, (
            "stale recent-lines delivered as async_events with pre_send_drain source"
        )


_PING = {"PING": {"help": "x", "response": {"format": "none", "timeout_ms": 0}}}


def _reported(results: list[dict], line: str) -> list[str]:
    """The source of every async event that reported ``line``, across ``results``."""
    return [
        event["source"]
        for result in results
        for event in result["async_events"]
        if event["line"] == line
    ]


@pytest.mark.rule("mcp-line-reported-once")
class TestReportedOnce:
    """A line is reported once: between calls, or by a profile command's pre-send drain, never both."""

    def test_a_line_between_calls_is_reported_once(self, host):
        """Reported between calls by one call, the next profile command's drain does not report it again."""
        # Arrange -- the 10-27 shape: a line, a slash command, then a profile command
        _load_profile(host, _profile_with(_PING))
        host._on_lines(["boot banner"])

        # Act
        first = asyncio.run(host.run_command_async("/print hi", "normal", 5.0))
        second = asyncio.run(host.run_command_async("PING", "normal", 5.0))

        # Assert
        assert _reported([first, second], "boot banner") == ["between_calls"]

    def test_two_lines_in_one_batch_are_each_reported_once(self, host):
        """Both lines of one batch are reported once each, in one call's events."""
        # Arrange
        _load_profile(host, _profile_with(_PING))
        host._on_lines(["line a", "line b"])

        # Act
        result = asyncio.run(host.run_command_async("PING", "normal", 5.0))

        # Assert
        assert _reported([result], "line a") == ["between_calls"]
        assert _reported([result], "line b") == ["between_calls"]

    def test_twice_in_a_row_each_line_is_reported_once(self, host):
        """A second line between the next pair of calls is reported once, and the first is not reported again."""
        # Arrange
        _load_profile(host, _profile_with(_PING))
        host._on_lines(["first"])
        first = asyncio.run(host.run_command_async("PING", "normal", 5.0))
        host._on_lines(["second"])

        # Act
        second = asyncio.run(host.run_command_async("PING", "normal", 5.0))

        # Assert
        assert _reported([first, second], "first") == ["between_calls"]
        assert _reported([first, second], "second") == ["between_calls"]

    def test_a_long_run_between_calls_is_never_drained_again(self, host):
        """Hundreds of lines with no call: the buffer stays bounded and the drain reports none of them."""
        # Arrange
        _load_profile(host, _profile_with(_PING))
        for start in range(0, 300, 3):
            host._on_lines([f"line {number}" for number in range(start, start + 3)])
        held = len(host.repl._recent_lines)

        # Act
        result = asyncio.run(host.run_command_async("PING", "normal", 5.0))

        # Assert
        drained = [event for event in result["async_events"] if event["source"] == "pre_send_drain"]
        assert held <= 100, "the expect buffer keeps only the newest lines"
        assert drained == [], "every line was reported between calls already"

    def test_a_line_during_a_call_is_reported_by_the_next_drain(self, host):
        """A line that lands while a call runs is not a between-calls event; the next profile command reports it once."""
        # Arrange -- a reply that arrived during a call nothing read
        _load_profile(host, _profile_with(_PING))
        host._call_active.set()
        host._on_lines(["late reply"])
        host._call_active.clear()

        # Act
        result = asyncio.run(host.run_command_async("PING", "normal", 5.0))

        # Assert
        assert _reported([result], "late reply") == ["pre_send_drain"]


# ── Send-template binding ───────────────────────────────────────────────────


class TestSendTemplate:
    @pytest.mark.timing
    def test_send_template_command_matches_rendered_text(self, host):
        """A rendered line like AT+LED=on matches its send_template entry and goes out."""
        # Arrange — AT+LED={state} entry; LLM types the rendered form.
        _load_profile(
            host,
            _profile_with(
                {
                    "AT+LED": {
                        "help": "Toggle LED.",
                        "send_template": "AT+LED={state}",
                        "response": {"format": "literal", "pattern": "OK", "timeout_ms": 200},
                    },
                }
            ),
        )
        _reply_after_send(host, ["OK"])
        # Act
        result = asyncio.run(host.run_command_async("AT+LED=on", "normal", 5.0))
        # Assert
        assert result["success"] is True, "send_template entry matched"
        assert host._sent == [b"AT+LED=on\r\n"], "literal text sent through"


# ── Profile-local typed-arg validation ──────────────────────────────────────


class TestTypedArgValidation:
    """Bound args are validated against the profile's type registry
    before reaching the wire.  Bad values short-circuit to a structured
    failure; good values pass through unchanged."""

    def _profile_with_types(self, types: dict, command: dict) -> dict:
        # Helper -- attach a types block to the standard profile.
        p = _profile_with({"SET": command})
        p["types"] = types
        return p

    @pytest.mark.timing
    def test_valid_custom_enum_passes_through(self, host):
        """A value in a profile enum type passes and is sent unchanged."""
        # Arrange -- enum-kind type with two members.
        _load_profile(
            host,
            self._profile_with_types(
                {"on_off": {"kind": "enum", "values": ["on", "off"]}},
                {
                    "help": "Set state.",
                    "send_template": "SET {state}",
                    "typed_args": [{"name": "state", "type": "on_off", "required": True}],
                    "response": {
                        "format": "literal",
                        "pattern": "OK",
                        "timeout_ms": 200,
                    },
                },
            ),
        )
        _reply_after_send(host, ["OK"])
        # Act
        result = asyncio.run(host.run_command_async("SET on", "normal", 5.0))
        # Assert
        assert result["success"] is True, "valid enum value passes"
        assert host._sent == [b"SET on\r\n"], "wire bytes unchanged"

    def test_invalid_enum_blocks_before_wire(self, host):
        """A value outside the enum fails naming it, before any bytes are sent."""
        # Arrange
        _load_profile(
            host,
            self._profile_with_types(
                {"on_off": {"kind": "enum", "values": ["on", "off"]}},
                {
                    "help": "Set state.",
                    "send_template": "SET {state}",
                    "typed_args": [{"name": "state", "type": "on_off", "required": True}],
                    "response": {
                        "format": "literal",
                        "pattern": "OK",
                        "timeout_ms": 200,
                    },
                },
            ),
        )
        # Act -- 'banana' is not a member of {on,off}.
        result = asyncio.run(host.run_command_async("SET banana", "normal", 5.0))
        # Assert
        assert result["success"] is False, "invalid enum value fails"
        assert "banana" in result["error"], "error names rejected value"
        assert host._sent == [], "no bytes sent -- short-circuited"

    def test_invalid_int_range_blocks_before_wire(self, host):
        """An int above the int_range max fails naming the bound; nothing is sent."""
        # Arrange
        _load_profile(
            host,
            self._profile_with_types(
                {"percent": {"kind": "int_range", "min": 0, "max": 100}},
                {
                    "help": "Set duty cycle.",
                    "send_template": "DUTY {pct}",
                    "typed_args": [{"name": "pct", "type": "percent", "required": True}],
                    "response": {
                        "format": "literal",
                        "pattern": "OK",
                        "timeout_ms": 200,
                    },
                },
            ),
        )
        # Act -- 150 is out of [0,100].
        result = asyncio.run(host.run_command_async("DUTY 150", "normal", 5.0))
        # Assert
        assert result["success"] is False, "out-of-range value fails"
        assert "maximum" in result["error"], "error names the violated bound"
        assert host._sent == [], "no bytes sent -- short-circuited"

    def test_unknown_type_name_blocks_before_wire(self, host):
        """A typed_arg naming an undeclared type fails rather than skipping validation."""
        # Arrange -- typed_arg.type names a type that isn't declared.
        _load_profile(
            host,
            _profile_with(
                {
                    "SET": {
                        "help": "Set thing.",
                        "send_template": "SET {x}",
                        "typed_args": [{"name": "x", "type": "no_such_type", "required": True}],
                        "response": {
                            "format": "literal",
                            "pattern": "OK",
                            "timeout_ms": 200,
                        },
                    },
                }
            ),
        )
        # Act
        result = asyncio.run(host.run_command_async("SET hi", "normal", 5.0))
        # Assert
        assert result["success"] is False, "unknown type name fails"
        assert "unknown type" in result["error"].lower(), "error names the missing-type case"
        assert host._sent == [], "no bytes sent -- short-circuited"

    @pytest.mark.timing
    def test_builtin_type_still_works(self, host):
        """Builtin types like str work without a profile types block."""
        # Arrange -- typed_arg uses 'str' builtin; no types block needed.
        _load_profile(
            host,
            _profile_with(
                {
                    "ECHO": {
                        "help": "Echo a string.",
                        "send_template": "ECHO {msg}",
                        "typed_args": [{"name": "msg", "type": "str", "required": True}],
                        "response": {
                            "format": "literal",
                            "pattern": "OK",
                            "timeout_ms": 200,
                        },
                    },
                }
            ),
        )
        _reply_after_send(host, ["OK"])
        # Act
        result = asyncio.run(host.run_command_async("ECHO hi", "normal", 5.0))
        # Assert -- str builtin accepts anything.
        assert result["success"] is True, "builtin str passes"
        assert host._sent == [b"ECHO hi\r\n"], "wire bytes unchanged"

    def test_failure_carries_structured_value(self, host):
        """A rejected arg returns its name, type, value and command in a value dict."""
        # Arrange
        _load_profile(
            host,
            self._profile_with_types(
                {"on_off": {"kind": "enum", "values": ["on", "off"]}},
                {
                    "help": "Set state.",
                    "send_template": "SET {state}",
                    "typed_args": [{"name": "state", "type": "on_off", "required": True}],
                    "response": {
                        "format": "literal",
                        "pattern": "OK",
                        "timeout_ms": 200,
                    },
                },
            ),
        )
        # Act
        result = asyncio.run(host.run_command_async("SET banana", "normal", 5.0))
        # Assert -- the LLM gets the rejected value/type back in `data`.
        detail = result["data"]
        assert isinstance(detail, dict), "structured failure carries a data dict"
        assert detail["arg"] == "state", "arg name surfaced"
        assert detail["type"] == "on_off", "type name surfaced"
        assert detail["value"] == "banana", "rejected value surfaced"
        assert detail["command"] == "SET", "canonical command name surfaced"
        assert result["value"] == "", "the scalar is never the structure"
