"""Tests for the MCP server core: MCPHost + run_command + resources.

We test the host's async run_command method and the catalog helpers
directly rather than spinning up a stdio subprocess.  Direct tests are
fast and reliable; the SDK wiring is thin (one tool decorator,
two resource decorators) and exercised end-to-end by manual smoke /
real Claude Desktop sessions.

Tests skip cleanly when the ``mcp`` SDK isn't installed.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import time
from pathlib import Path

import pytest

from termapy.folders import CAP
from termapy.plugins.capabilities import STATE_MESSAGES

# Skip the entire module when the optional mcp extra isn't installed.
pytest.importorskip("mcp", reason="mcp SDK not installed; install with [mcp] extra")

from termapy.defaults import default_cfg
from termapy.mcp.catalog import build_catalog, catalog_json  # noqa: E402
from termapy.mcp.server import MCPHost  # noqa: E402

# ── Fixture ─────────────────────────────────────────────────────────────────


@pytest.fixture
def host(tmp_path):
    """Build an MCPHost with no port, no auto-connect."""
    cfg = default_cfg()
    cfg["port"] = ""
    cfg["echo"] = False
    config_path = tmp_path / "cfg" / "test.cfg"
    config_path.parent.mkdir()
    config_path.write_text(json.dumps(cfg))
    for sub in ("plugin", "ss", "run", "cap"):
        (config_path.parent / sub).mkdir(exist_ok=True)
    h = MCPHost(cfg, str(config_path), verbose=False)
    # Started as the server starts it, so the session variables are
    # registered; a temp global root keeps the checkout's plugins out.
    h.repl.global_root = tmp_path
    h._fire_app_start()
    return h


# ── Catalog tests ───────────────────────────────────────────────────────────


class TestCatalog:
    def test_catalog_has_expected_top_level_keys(self, host):
        """The catalog carries every top-level section an agent reads, even with no profile."""
        # Arrange / Act
        cat = build_catalog(host.ctx)
        # Assert
        for key in (
            "schema",
            "version",
            "prefix",
            "commands",
            "device_commands",
            "device",
            "error_detection",
        ):
            assert key in cat, f"catalog missing top-level key: {key!r}"

    def test_catalog_schema_version_is_one(self, host):
        """The catalog declares schema 1 so agents can detect a future format change."""
        # Arrange / Act
        cat = build_catalog(host.ctx)
        # Assert
        assert cat["schema"] == 1, "v1 schema"

    def test_catalog_prefix_matches_config(self, host):
        """The catalog reports the session's command prefix, the default / here."""
        # Arrange / Act
        cat = build_catalog(host.ctx)
        # Assert
        assert cat["prefix"] == "/", "default prefix"

    def test_catalog_includes_help_command(self, host):
        """Catalog command names carry the prefix, and /help is always listed."""
        # Arrange / Act
        cat = build_catalog(host.ctx)
        names = {command["name"] for command in cat["commands"]}
        # Assert
        assert "/help" in names, "/help present (catalog names include prefix)"

    def test_catalog_includes_term_send(self, host):
        """/term.send, the agent's raw path to the device, is advertised in the catalog."""
        # Arrange / Act — /term.send was added in Phase 2.5
        cat = build_catalog(host.ctx)
        names = {command["name"] for command in cat["commands"]}
        # Assert
        assert "/term.send" in names, "/term.send present (Phase 2.5)"

    @pytest.mark.rule("state-answered-by-gate")
    def test_the_catalog_lists_commands_a_config_or_port_unlocks(self, host):
        """A command that needs an open port or a config is listed while the port is closed.

        The catalog read the host's static capabilities until 2026-10-16, so
        every command needing a port (/mem.read, /ping) was missing from it.
        """
        # Arrange -- the fixture host has no port open
        assert not host.engine.is_connected, "precondition: the port is closed"

        # Act
        names = {command["name"] for command in build_catalog(host.ctx)["commands"]}

        # Assert
        assert {"/ping", "/mem.read", "/run.list"} <= names, "attainable needs are not filters"
        assert "/cls" not in names, "a need MCP can never meet still filters (interactive)"

    def test_catalog_emits_types_block_when_profile_declares_types(self, host):
        """Profile-declared types reach the catalog with kind, values and range intact."""
        # Arrange -- seed an active profile with a types block.
        ns = host.ctx.ns("active_profile")
        ns.clear()
        ns.update(
            {
                "profile_version": 2,
                "types": {
                    "on_off": {"kind": "enum", "values": ["on", "off"]},
                    "percent": {"kind": "int_range", "min": 0, "max": 100},
                },
                "commands": {},
            }
        )
        # Act
        cat = build_catalog(host.ctx)
        # Assert
        types_out = cat.get("types") or {}
        assert "on_off" in types_out, "on_off type surfaced in catalog"
        assert types_out["on_off"]["kind"] == "enum", "kind preserved"
        assert types_out["on_off"]["values"] == ["on", "off"], "values preserved"
        assert types_out["percent"]["min"] == 0, "int_range min preserved"
        assert types_out["percent"]["max"] == 100, "int_range max preserved"

    def test_catalog_types_block_empty_when_no_profile_types(self, host):
        """With no profile types the catalog holds an empty dict, never a missing key."""
        # Arrange / Act -- no profile loaded.
        cat = build_catalog(host.ctx)
        # Assert
        assert cat.get("types") == {}, "no types block -> empty dict in catalog"

    def test_device_typed_args_get_inlined_type_info(self, host):
        """A device arg naming a profile type carries that type's contract inline."""
        # Arrange -- profile declares a type AND a command using it.
        # Commit B: device commands now source from active_profile.commands.
        ns = host.ctx.ns("active_profile")
        ns.clear()
        ns.update(
            {
                "profile_version": 2,
                "types": {"on_off": {"kind": "enum", "values": ["on", "off"]}},
                "commands": {
                    "SET": {
                        "help": "Set state.",
                        "typed_args": [
                            {"name": "state", "type": "on_off", "required": True},
                        ],
                    },
                },
            }
        )
        # Act
        cat = build_catalog(host.ctx)
        # Assert
        set_entry = next(
            device_command
            for device_command in cat["device_commands"]
            if device_command["name"] == "SET"
        )
        ta = set_entry["typed_args"][0]
        assert ta["name"] == "state", "original typed_arg fields preserved"
        assert ta["type"] == "on_off", "type name preserved"
        info = ta.get("type_info") or {}
        assert info.get("kind") == "enum", "type_info carries kind"
        assert info.get("values") == ["on", "off"], "type_info carries the contract inline"

    def test_device_typed_args_builtin_resolves_to_builtin(self, host):
        """A device arg typed with a builtin like str resolves to kind=builtin."""
        # Arrange -- typed_arg using a builtin gets a builtin-shaped type_info.
        ns = host.ctx.ns("active_profile")
        ns.clear()
        ns.update(
            {
                "profile_version": 2,
                "commands": {
                    "ECHO": {
                        "help": "Echo.",
                        "typed_args": [
                            {"name": "msg", "type": "str", "required": True},
                        ],
                    },
                },
            }
        )
        # Act
        cat = build_catalog(host.ctx)
        # Assert
        echo = next(
            device_command
            for device_command in cat["device_commands"]
            if device_command["name"] == "ECHO"
        )
        ta = echo["typed_args"][0]
        info = ta.get("type_info") or {}
        assert info.get("kind") == "builtin", "builtin types resolve to kind=builtin in catalog"

    def test_catalog_filters_disabled_device_commands(self, host):
        """Device commands with enabled=false stay hidden from the agent until reviewed."""
        # Arrange -- two commands, one disabled.  Commit B: catalog
        # reads from active_profile.commands, not target_commands ns.
        ns = host.ctx.ns("active_profile")
        ns.clear()
        ns.update(
            {
                "profile_version": 2,
                "commands": {
                    "AT_OK": {"help": "enabled command", "enabled": True},
                    "AT_DRAFT": {
                        "help": "draft command pending review",
                        "enabled": False,
                    },
                },
            }
        )
        # Act
        cat = build_catalog(host.ctx)
        names = {entry["name"] for entry in cat["device_commands"]}
        # Assert -- LLM sees the enabled one only; disabled hidden
        assert "AT_OK" in names, "enabled device command appears in catalog"
        assert "AT_DRAFT" not in names, "disabled device command hidden from MCP catalog"

    def test_catalog_command_has_required_fields(self, host):
        """Each command entry carries the full field set an agent relies on."""
        # Arrange / Act
        cat = build_catalog(host.ctx)
        sample = next(command for command in cat["commands"] if command["name"] == "/help")
        # Assert
        for key in ("name", "args", "help", "long_help", "flags", "needs", "source"):
            assert key in sample, f"command entry missing {key!r}"

    def test_catalog_json_parses_back(self, host):
        """catalog_json output is valid JSON that round-trips to the same schema."""
        # Arrange
        text = catalog_json(host.ctx)
        # Act
        parsed = json.loads(text)
        # Assert
        assert parsed["schema"] == 1, "round-trips through JSON"

    def test_catalog_profile_blocks_empty_when_no_profile(self, host):
        """Without a loaded profile the device block and revision are empty, not absent."""
        # Arrange / Act — no /profile.load yet (Phase 4)
        cat = build_catalog(host.ctx)
        # Assert
        assert cat["device"] == {}, "no profile = empty device block"
        assert cat["profile_revision"] == "", "no profile = empty revision"

    def test_catalog_filters_interactive_only_commands(self, host):
        """Plugins requiring ``interactive`` are filtered from MCP catalog."""
        # Arrange / Act
        cat = build_catalog(host.ctx)
        names = {command["name"] for command in cat["commands"]}
        # Assert -- sample of plugins that declare needs.interactive=True
        for cmd in (
            "/cls",
            "/grep",
            "/exit",
            "/os",
            "/seq",
            "/credits",
            "/xfer.xmodem",
            "/xfer.ymodem",
            "/xfer.zmodem",
        ):
            assert cmd not in names, (
                f"{cmd} should be filtered (needs.interactive=True; "
                f"MCP doesn't advertise interactive)"
            )

    def test_catalog_filters_gui_apps_commands(self, host):
        """Plugins requiring ``gui_apps`` are filtered from MCP catalog."""
        # Arrange / Act
        cat = build_catalog(host.ctx)
        names = {command["name"] for command in cat["commands"]}
        # Assert -- sample of plugins that declare needs.gui_apps=True
        for cmd in (
            "/edit",
            "/edit.cfg",
            "/cfg.show",
            "/cfg.explore",
            "/app.explore",
            "/run.edit",
        ):
            assert cmd not in names, (
                f"{cmd} should be filtered (needs.gui_apps=True; MCP doesn't advertise gui_apps)"
            )

    def test_catalog_has_show_cfg_but_not_show(self, host):
        """/show.cfg prints the config, as /cfg.file does, so MCP has it; /show reads any path, so a confined MCP does not."""
        # Arrange / Act
        cat = build_catalog(host.ctx)
        names = {command["name"] for command in cat["commands"]}

        # Assert
        actual = ("/show.cfg" in names, "/show" in names)
        assert actual == (True, False), "a desktop is not what /show needs; host-wide reads are"

    def test_catalog_filters_tui_only_commands(self, host):
        """A registered tui_mode command such as /proto.debug is left out for MCP."""
        # Arrange — /proto.debug needs tui_mode; MCP doesn't have it
        plugins = host.repl.commands
        assert "proto.debug" in plugins, "/proto.debug registered (precondition)"
        # Act
        cat = build_catalog(host.ctx)
        cat_names = {command["name"] for command in cat["commands"]}
        # Assert
        assert "/proto.debug" not in cat_names, (
            "tui_mode-only commands filtered when ctx lacks tui_mode"
        )

    def test_catalog_filter_is_meaningful(self, host):
        """The capability filter drops at least ten commands, so it is not a no-op."""
        # Arrange / Act
        cat = build_catalog(host.ctx)
        n_filtered = len(cat["commands"])
        n_total = len(host.repl.commands)
        # Assert -- at least 10 commands filtered (sanity: filter is doing
        # real work, not a no-op)
        assert n_total - n_filtered >= 10, (
            f"expected at least 10 commands filtered for MCP context; "
            f"total={n_total} catalog={n_filtered}"
        )


# ── the session log is the agent's own ─────────────────────────────────────


class TestSessionLog:
    """D3: over MCP the session log is <cfg>.mcp.log, the agent's own, never the TUI's."""

    @pytest.mark.rule("session-log-one-owner")
    def test_log_commands_read_the_frontends_own_log(self, host):
        """/log.dump over MCP prints <cfg>.mcp.log, and $(CFG.LOG_FILE) names it.

        Until 2026-10-16 every frontend's /log.dump read the TUI's <cfg>.log,
        so an agent saw another session's log (review 2026-10-15, D3).
        """
        # Arrange -- a TUI log beside the cfg that MCP must not read
        tui_log = Path(host.config_path).with_suffix(".log")
        tui_log.write_text("TUI-ONLY-LINE\n", encoding="utf-8")
        asyncio.run(host.run_command_async("/print agent-was-here", "normal", 5.0))

        # Act -- verbose: over MCP a per-call "normal" leaves the session's quiet in force
        dumped = asyncio.run(host.run_command_async("/log.dump", "verbose", 5.0))
        named = asyncio.run(host.run_command_async("/print $(CFG.LOG_FILE)", "normal", 5.0))

        # Assert
        text = "\n".join(line["text"] for line in dumped["output_lines"])
        assert "agent-was-here" in text, "the agent's own log"
        assert "TUI-ONLY-LINE" not in text, "never the TUI's log"
        log_path = host.session_log_path()
        assert log_path is not None and log_path.name == "test.mcp.log", "beside the cfg, its stem"
        assert Path(named["value"]) == log_path.resolve(), "$(CFG.LOG_FILE) is the same file"

    @pytest.mark.parametrize(
        ("command", "need"),
        [("log.delete", "manage_files"), ("log.stop", "interactive"), ("log.start", "interactive")],
    )
    def test_an_agent_cannot_delete_or_pause_its_log(self, host, command, need):
        """/log.delete needs manage_files, /log.stop and /log.start a person: an agent cannot erase or pause the log of what it did."""
        result = asyncio.run(host.run_command_async(f"/{command}", "normal", 5.0))
        assert result["success"] is False
        assert need in result["error"]


# ── run_command happy paths ─────────────────────────────────────────────────


class TestRunCommandHappy:
    def test_help_succeeds(self, host):
        """A clean run reports success, an empty error, the echoed cmd and elapsed time."""
        # Arrange / Act
        result = asyncio.run(host.run_command_async("/help", "normal", 5.0))
        # Assert
        assert result["success"] is True, "/help succeeds"
        assert result["error"] == "", "no error"
        assert result["cmd"] == "/help", "echo of input"
        assert isinstance(result["elapsed_s"], float), "elapsed timing recorded"

    def test_help_produces_output_lines(self, host):
        """At verbose, handler output is captured into output_lines."""
        # Arrange / Act -- use "verbose" so output() is unambiguously
        # above the gate.  MCP's session default is "quiet" and /help
        # routes through output_markup (rank >= normal), so at "quiet"
        # /help is intentionally silent.  "verbose" exercises the
        # capture path.
        result = asyncio.run(host.run_command_async("/help", "verbose", 5.0))
        # Assert
        assert len(result["output_lines"]) > 0, "/help emits output captured by buffer"

    def test_silent_produces_no_output_lines(self, host):
        """The silent level suppresses every output line from the response."""
        # Arrange / Act
        result = asyncio.run(host.run_command_async("/help", "silent", 5.0))
        # Assert
        assert result["output_lines"] == [], "silent mode: ctx.write is no-op, buffer stays empty"

    def test_verbose_produces_more_than_normal(self, host):
        """Raising the level never loses lines: verbose yields at least normal's output."""
        # Arrange — /port.list emits a banner (status, verbose-only)
        # Use /help for a stable comparison: it shouldn't change line
        # count by level (it always builds the full table).  Instead
        # use an entry-level check: verbose >= normal.
        normal = asyncio.run(host.run_command_async("/help", "normal", 5.0))
        verbose = asyncio.run(host.run_command_async("/help", "verbose", 5.0))
        # Assert
        assert len(verbose["output_lines"]) >= len(normal["output_lines"]), (
            "verbose produces at least as many lines as normal"
        )


# ── run_command error paths ─────────────────────────────────────────────────


class TestRunCommandErrors:
    def test_unknown_command_returns_failure(self, host):
        """An unknown slash command fails in the envelope rather than raising."""
        # Arrange / Act
        result = asyncio.run(host.run_command_async("/notarealcmd", "normal", 5.0))
        # Assert
        assert result["success"] is False, "unknown command fails"
        assert "Unknown command" in result["error"], "error names the failure mode"

    def test_serial_send_when_disconnected_fails(self, host):
        """A bare device line with no port falls through to send and fails as not connected."""
        # Arrange — host has no port; /term.send should fail gracefully
        # Act — bare line goes through fallthrough -> /term.send
        result = asyncio.run(host.run_command_async("AT+VER", "normal", 5.0))
        # Assert
        assert result["success"] is False, "no port = no send"
        assert STATE_MESSAGES["serial_connected"] in result["error"], "error says disconnected"

    @pytest.mark.timing
    def test_timeout_returns_failure(self, host):
        """No longer slow: the timeout used to be followed by a join.

        This carried ``@pytest.mark.slow  # ~5s`` for a ``timeout_s=0.3``
        call -- the executor's ``__exit__`` joined the worker on the event
        loop, so the call returned only when the /delay finished.  The
        symptom was annotated rather than diagnosed (T11).
        """
        # Arrange / Act -- /delay 5s with timeout_s=0.2: the join would hold
        # the call for the whole 5 s, far past the 3 s bound, which a
        # returning call stays under however loaded the machine.
        started = time.monotonic()
        result = asyncio.run(host.run_command_async("/delay 5s", "normal", 0.2))
        elapsed = time.monotonic() - started
        # The abandoned /delay sleeps on in the worker; stop it as Escape would.
        host.ctx.internal.script_stop_event.set()

        # Assert
        assert result["success"] is False, "timeout fails"
        assert "timeout" in result["error"].lower(), "error names timeout"
        assert elapsed < 3.0, (
            "the call must return on its timeout, not when the abandoned "
            f"dispatch finishes; took {elapsed:.2f}s for a 0.2s timeout"
        )

    @pytest.mark.timing
    def test_the_event_loop_keeps_running_during_a_timeout(self, host):
        """The join starved everything else on the loop, not just the caller.

        async_events, other tool calls, and the MCP transport itself all
        share this event loop, so it must stay live for the whole call.
        The join froze it from the timeout until the abandoned /delay
        ended: here one silence of about 4.5 s.  A live loop's longest
        silence is bounded by the call, which ends at its 0.5 s timeout, so
        even a machine loaded enough to stall the process for a second (as
        eight xdist workers on Python 3.11 did) stays well under 3 s.  A
        tick count or density is no test: the first is met by ticks earned
        before a freeze, the second fails a live loop on a loaded machine.
        """

        async def scenario():
            beats: list[float] = []

            async def ticker() -> None:
                while True:
                    await asyncio.sleep(0.05)
                    beats.append(time.monotonic())

            beat = asyncio.create_task(ticker())
            started = time.monotonic()
            result = await host.run_command_async("/delay 5s", "normal", 0.5)
            ended = time.monotonic()
            beat.cancel()
            return result, started, beats, ended

        # Act
        result, started, beats, ended = asyncio.run(scenario())
        # The abandoned /delay sleeps on in the worker; stop it as Escape would.
        host.ctx.internal.script_stop_event.set()

        # Assert
        marks = [started, *[beat for beat in beats if beat <= ended], ended]
        longest = max(later - earlier for earlier, later in zip(marks, marks[1:]))
        assert result["success"] is False, "the call still times out"
        assert longest < 3.0, (
            f"the loop must stay live for the WHOLE call; it went {longest:.2f}s "
            f"without a tick in a {ended - started:.2f}s call"
        )


# ── Unified envelope + data channel ─────────────────────────────────────────


# The one response shape every run_command reply must have.  Set equality
# (not subset) so an accidentally re-added special case -- the old
# "self-describing value skips the outer wrap" duality -- fails loudly.
ENVELOPE_KEYS = {
    "cmd",
    "success",
    "error",
    "value",
    "data",
    "elapsed_s",
    "output_lines",
    "captured_artifacts",
    "async_events",
}


class TestUnifiedEnvelope:
    def test_plain_command_envelope_has_exactly_the_fixed_keys(self, host):
        """A plain command reply has exactly the fixed envelope keys, no more, no fewer."""
        # Arrange / Act
        result = asyncio.run(host.run_command_async("/help", "normal", 5.0))
        # Assert
        actual_keys = set(result.keys())
        assert actual_keys == ENVELOPE_KEYS, (
            "an agent codes against ONE fixed envelope; shape drift breaks it"
        )

    def test_converted_command_keeps_the_outer_envelope(self, host):
        """A data-carrying command keeps the full envelope instead of a special shape."""
        # Arrange / Act -- /var attaches data; under the old duality a
        # structured value dropped cmd/success/error from the wire.
        result = asyncio.run(host.run_command_async("/var", "normal", 5.0))
        # Assert
        actual_keys = set(result.keys())
        assert actual_keys == ENVELOPE_KEYS, (
            "data-carrying commands get the SAME envelope, not a special case"
        )
        assert result["cmd"] == "/var", "outer cmd present even with data"

    def test_mcp_context_wants_data(self, host):
        """The MCP host sets wants_data so handlers build records instead of prose."""
        # Assert -- the MCP consumer is an agent; the host must declare it.
        assert host.ctx._wants_data is True, (
            "MCP host sets wants_data so handlers build data, not prose"
        )

    def test_unconverted_command_has_data_none(self, host):
        """A command with no structured form returns data as null."""
        # Arrange / Act
        result = asyncio.run(host.run_command_async("/help", "normal", 5.0))
        # Assert
        assert result["data"] is None, (
            "no structured form -> data is null, information stays in value/output_lines"
        )

    def test_var_returns_namespace_snapshot_in_data(self, host):
        """/var data is one dict per namespace, holding user and launch values."""
        # Arrange
        asyncio.run(host.run_command_async("/var.set PORT COM9", "normal", 5.0))
        # Act
        result = asyncio.run(host.run_command_async("/var", "normal", 5.0))
        # Assert
        data = result["data"]
        assert isinstance(data, dict), "structured listing, not prose"
        actual_namespaces = set(data.keys())
        expected_namespaces = {"user", "launch", "datetime", "context"}
        assert actual_namespaces == expected_namespaces, "one sub-dict per variable namespace"
        assert data["user"] == {"PORT": "COM9"}, "set variable visible in data"
        assert data["launch"]["FRONT_END"] == "mcp", "launch namespace resolved into data"

    @pytest.mark.rule("value-typed")
    @pytest.mark.parametrize("value", [0, False, 7, True], ids=["zero", "false", "int", "true"])
    def test_a_typed_value_reaches_the_agent_as_itself(self, host, value):
        """An envelope carries a value in its own type; 0 and False are values, never emptied."""
        # Arrange
        from termapy.plugins import CmdResult, PluginInfo

        host.repl.register_plugin(
            PluginInfo(
                name="__probe",
                args="",
                help="synthetic test plugin",
                handler=lambda ctx, args: CmdResult.ok(value=value),
            )
        )

        # Act
        result = asyncio.run(host.run_command_async("/__probe", "normal", 5.0))

        # Assert
        assert result["value"] == value and type(result["value"]) is type(value), (
            "the agent gets the value typed, not spelled"
        )

    @pytest.mark.rule("json-answer-is-json")
    def test_a_reading_that_is_no_number_reaches_the_agent_as_null(self, host):
        """The reply's value and data say null for a NaN, so its text is JSON, and an absent value is null too."""
        # Arrange
        from termapy.plugins import CmdResult, PluginInfo

        answers = iter(
            [CmdResult.ok(value=math.nan, data={"rows": [math.inf, 1.5]}), CmdResult.ok(value=None)]
        )
        host.repl.register_plugin(
            PluginInfo(
                name="__probe",
                args="",
                help="synthetic test plugin",
                handler=lambda ctx, args: next(answers),
            )
        )

        # Act
        reading = asyncio.run(host.run_command_async("/__probe", "normal", 5.0))
        absent = asyncio.run(host.run_command_async("/__probe", "normal", 5.0))

        # Assert
        assert (reading["value"], reading["data"]) == (None, {"rows": [None, 1.5]})
        assert json.dumps(reading, allow_nan=False), "the standard's JSON, no bare NaN"
        assert absent["value"] is None, "no value is null here as it is for --json"

    def test_mcp_info_returns_its_record_as_data_at_normal_level(self, host):
        """/mcp.info reaches an MCP client as one record of real values, pid first, and no rows of display text beside it."""
        # Act
        result = asyncio.run(host.run_command_async("/mcp.info", "normal", 5.0))

        # Assert
        data = result["data"]
        actual_pid = data["pid"]
        expected_pid = os.getpid()
        assert actual_pid == expected_pid, (
            "the pid is this server's own process, to find in tasklist / ps"
        )
        assert next(iter(data)) == "pid", "pid leads the record"
        assert (data["connected"], data["commands"] > 0) == (False, True), (
            "real types, not display strings"
        )
        assert result["value"] == data["commands"], "value stays the command count"
        assert result["output_lines"] == [], "the facts ride once, as data"

    def test_var_data_mode_emits_no_prose_even_at_verbose(self, host):
        """Even at verbose, /var sends data alone so the listing is never doubled."""
        # Arrange / Act -- verbose is the loudest level; under wants_data
        # the handler must still skip the markup listing, or a big
        # namespace would ride the wire twice (once in data, once as
        # prose in output_lines).
        result = asyncio.run(host.run_command_async("/var", "verbose", 5.0))
        # Assert
        assert result["data"] is not None, "structured view present"
        assert result["output_lines"] == [], (
            "payload must not be doubled: data OR prose, never both"
        )

    def test_port_list_returns_records_in_data(self, host, monkeypatch):
        """/port.list returns per-port records in data and their count in value."""
        # Arrange -- layer-2 fleet: the handler calls list_port_records()
        # with no source arg, so injection can't reach it; the env layer
        # exists exactly for a party outside the call (here, the test).
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        # Act
        result = asyncio.run(host.run_command_async("/port.list", "normal", 5.0))
        # Assert
        data = result["data"]
        assert isinstance(data, list), "one record per port"
        actual_devices = [record["device"] for record in data]
        assert "COM3" in actual_devices, "demo fleet port surfaced as a record"
        assert result["output_lines"] == [], "table prose skipped for the structured consumer"
        first = data[0]
        assert "vid" in first and "serial_number" in first, (
            "records carry the fixed facts_to_json_record schema"
        )
        assert result["value"] == len(actual_devices), (
            "value is the port count, an integer; the names are the records"
        )


# ── Capture artifact tracking ───────────────────────────────────────────────


class TestCaptureArtifacts:
    def test_no_artifacts_when_no_capture(self, host):
        """A command that writes no capture file reports no artifacts."""
        # Arrange / Act
        result = asyncio.run(host.run_command_async("/help", "normal", 5.0))
        # Assert
        assert result["captured_artifacts"] == [], "/help doesn't write to cap_dir"

    def test_artifact_appears_after_capture_command(self, host):
        """A file new to cap_dir is reported with name, URI, size and recency fields."""
        # Arrange — manually write a file into cap_dir to simulate a
        # capture without needing a serial port (capture commands
        # require a connected device).
        cap_dir = host.ctx.fs.folder(CAP)
        cap_dir.mkdir(parents=True, exist_ok=True)

        # Act — run a help-like command, then create a file post-snapshot.
        # This proves the diff logic.  We use a controlled side-effect:
        # /print writes to terminal but doesn't touch cap_dir.  We use
        # the test fixture to simulate by calling _snapshot directly.
        from termapy.mcp.server import _new_artifacts, _snapshot_cap_dir

        before = _snapshot_cap_dir(cap_dir)
        (cap_dir / "smoke.txt").write_text("hello", encoding="utf-8")
        after = _snapshot_cap_dir(cap_dir)
        diff = _new_artifacts(before, after, cap_dir)
        # Assert
        assert len(diff) == 1, "one new artifact"
        assert diff[0]["name"] == "smoke.txt", "name preserved"
        assert diff[0]["uri"] == "termapy://capture/smoke.txt", "uri formed"
        assert diff[0]["bytes"] == 5, "size reported"
        assert diff[0]["mtime"] and diff[0]["age_s"] >= 0, (
            "recency fields present so an agent can order artifacts without re-listing"
        )


# ── Output buffer level tagging ─────────────────────────────────────────────


class TestOutputBufferLevels:
    def test_text_and_markup_entries_distinguished(self, host):
        """Markup output is tagged with level markup, separate from plain text."""
        # Arrange / Act -- /help uses ctx.io.output_markup; run at
        # "verbose" so the OUTPUT_MIN_RANK gate passes (MCP session
        # default is "quiet").
        result = asyncio.run(host.run_command_async("/help", "verbose", 5.0))
        # Assert
        levels = {entry["level"] for entry in result["output_lines"]}
        assert "markup" in levels, "/help emits markup"

    @pytest.mark.rule("markup-escape")
    def test_markup_entries_carry_the_text_a_terminal_shows(self, host):
        """A markup entry is flattened for the agent: no Rich tags, no escapes, a bracketed value intact."""
        # Arrange / Act -- /var.set echoes its row as markup even under MCP's wants_data
        result = asyncio.run(
            host.run_command_async("/var.set MARKUP_TAG [ok] boot", "verbose", 5.0)
        )

        # Assert
        actual = [entry["text"] for entry in result["output_lines"] if entry["level"] == "markup"]
        assert actual == ["  $(MARKUP_TAG) = [ok] boot"], "the agent reads what the terminal shows"

    def test_each_buffer_entry_has_required_fields(self, host):
        """Every output_lines entry carries level, color and a string text field."""
        # Arrange / Act -- "verbose" ensures output_lines is non-empty.
        result = asyncio.run(host.run_command_async("/help", "verbose", 5.0))
        # Assert
        for entry in result["output_lines"]:
            assert "level" in entry, "level field"
            assert "text" in entry, "text field"
            assert "color" in entry, "color field"
            assert isinstance(entry["text"], str), "text is str"


# ── Async events delivery (push model) ──────────────────────────────────────


class TestAsyncEventsDelivery:
    """``async_events`` is included in every run_command response and
    delivered exactly once -- after attaching, the host's buffer is
    cleared so the next response starts empty.  ``device_state.json``
    keeps the cumulative view for callers who need history."""

    def test_async_events_field_always_present(self, host):
        """async_events is present as an empty list when nothing arrived between calls."""
        # Arrange / Act -- no async events recorded.
        result = asyncio.run(host.run_command_async("/help", "quiet", 5.0))
        # Assert
        assert "async_events" in result, "async_events field present"
        assert result["async_events"] == [], "empty list when no async events"

    def test_async_events_field_present_in_self_describing_response(self, host):
        """async_events survives in the reply when an event is pending at call time."""
        # Arrange -- record an async event; dispatch a /term.request-style
        # command that returns a self-describing envelope (the run_command
        # outer wrap collapses to {value, output_lines, captured_artifacts,
        # async_events}).
        host._record_async_event("orphan_line", source="between_calls")
        # Act -- the catalog command doesn't matter; we just need ANY
        # call to trigger delivery.  /help is the safest no-side-effects.
        result = asyncio.run(host.run_command_async("/help", "quiet", 5.0))
        # Assert
        assert "async_events" in result, "async_events present in any run_command shape"

    def test_pending_event_delivered_on_next_call(self, host):
        """Lines recorded between calls arrive, in order, on the next response."""
        # Arrange -- record an async event between calls.
        host._record_async_event("<START-UP>", source="between_calls")
        host._record_async_event("  banner line", source="between_calls")
        # Act
        result = asyncio.run(host.run_command_async("/help", "quiet", 5.0))
        # Assert -- async events are dicts with ``line``/``source``/``at``.
        actual_lines = [async_event["line"] for async_event in result["async_events"]]
        expected_lines = ["<START-UP>", "  banner line"]
        assert actual_lines == expected_lines, "pending async events delivered in next response"

    def test_async_events_cleared_after_delivery(self, host):
        """An async event is delivered exactly once; the following call sees none."""
        # Arrange -- record an event, dispatch once to consume it.
        host._record_async_event("first_event", source="between_calls")
        first = asyncio.run(host.run_command_async("/help", "quiet", 5.0))
        # Act -- second call WITHOUT recording anything new.
        second = asyncio.run(host.run_command_async("/help", "quiet", 5.0))
        # Assert -- deliver-exactly-once: first call carried the event,
        # second call sees an empty list.
        first_lines = [async_event["line"] for async_event in first["async_events"]]
        assert first_lines == ["first_event"], "first call carries the recorded event"
        assert second["async_events"] == [], (
            "second call's async_events is empty (deliver-exactly-once)"
        )


# ── Color / ANSI stripping ──────────────────────────────────────────────────


class TestColorStripping:
    """MCP defaults color off so device ANSI never leaks into the JSON the
    agent receives; ``/term.color on`` re-enables passthrough."""

    def test_color_defaults_off_for_mcp(self, host):
        """An MCP session starts with color off regardless of the cfg setting."""
        # Assert -- MCP setup forces color off regardless of cfg.
        actual = host.ctx.ns("flags").get("color")
        assert actual is False, "MCP session defaults color off"

    def test_rx_text_strips_ansi_when_color_off(self, host):
        """With color off, ANSI escapes are removed from a received line."""
        # Arrange -- default MCP state (color off).
        line = "\x1b[32mOK\x1b[0m"

        # Act
        actual = host._rx_text(line)

        # Assert
        assert actual == "OK", "device ANSI stripped from rx line when color off"

    def test_rx_text_keeps_ansi_when_color_on(self, host):
        """With color on, a received line keeps its ANSI escapes untouched."""
        # Arrange -- /term.color on flips the flag; passthrough preserved.
        host.ctx.ns("flags")["color"] = True
        line = "\x1b[32mOK\x1b[0m"

        # Act
        actual = host._rx_text(line)

        # Assert
        assert actual == line, "ANSI passed through when color on"

    # -- Integration: the real _on_lines sink -> async_events / log --
    # These drive the actual reader callback (not the _rx_text helper in
    # isolation) with ANSI-bearing device lines and assert what lands in
    # the fields the agent receives.  The reader never writes a call's
    # output_lines: a reply read during a call is the call's own read.

    def test_a_reader_in_a_calls_context_still_records_async_events(self, host):
        """Between calls, lines become async events even if the reader inherited a call's buffer."""
        # Arrange -- the context a free-threaded build hands a reader that
        # /port.connect started inside a call: that call's _buffer is set.
        from termapy.mcp.server import _buffer

        host._async_events = []
        token = _buffer.set([])
        try:
            # Act -- colored device lines arrive on the reader callback.
            host._on_lines(["\x1b[32mgreen\x1b[0m", "plain line"])
            stale = _buffer.get()
        finally:
            _buffer.reset(token)

        # Assert
        event_lines = [event["line"] for event in host._async_events]
        assert event_lines == ["green", "plain line"], (
            "between-call lines are the agent's async events, ANSI stripped"
        )
        assert stale == [], "nothing is fed into a call's buffer that no one will read"

    def test_on_lines_keeps_ansi_in_async_events_when_color_on(self, host):
        """With color on, device lines between calls keep their escapes in async_events."""
        # Arrange -- /term.color on flips the flag to passthrough.
        host.ctx.ns("flags")["color"] = True
        host._async_events = []

        # Act
        host._on_lines(["\x1b[32mgreen\x1b[0m", "plain line"])

        # Assert
        event_lines = [event["line"] for event in host._async_events]
        assert event_lines == ["\x1b[32mgreen\x1b[0m", "plain line"], (
            "device ANSI preserved in async_events when color on"
        )

    def test_a_reply_during_a_call_is_not_recorded_twice(self, host):
        """A line read while a call runs reaches the watcher and the log, never async_events."""
        # Arrange -- a call in flight, whose own read consumes the reply
        host._async_events = []
        host._call_active.set()

        # Act -- two batches, so the log keeps order across them
        host._on_lines(["first", "second"])
        host._on_lines(["third"])
        host._call_active.clear()

        # Assert
        assert host._async_events == [], "the call's own read reports the reply"
        assert list(host.repl._recent_lines)[-3:] == ["first", "second", "third"], (
            "the expect watcher sees every line"
        )
        log_path = host.session_log_path()
        assert log_path is not None, "the fixture's cfg gives the host a log"
        entries = [
            line.partition("] ")[2] for line in log_path.read_text(encoding="utf-8").splitlines()
        ]
        logged = [entry for entry in entries if entry.startswith("< ")]
        assert logged == ["< first", "< second", "< third"], "every line logged, in order"

    def test_on_lines_strips_ansi_into_async_events_when_color_off(self, host):
        """A colored line arriving between calls becomes an escape-free async event."""
        # Arrange -- no _buffer, no active call: a colored line between calls
        # becomes an async_event, which must also be escape-free.
        host._async_events = []

        # Act
        host._on_lines(["\x1b[31mERR: bad\x1b[0m"])

        # Assert
        event_lines = [event["line"] for event in host._async_events]
        assert event_lines == ["ERR: bad"], "device ANSI stripped from async_events when color off"

    @pytest.mark.rule("rx-every-line-delivered")
    def test_on_lines_feeds_an_active_text_capture(self, host, tmp_path):
        """Lines read while a text capture runs over MCP reach its file, plain."""
        # Arrange
        cap_path = tmp_path / "mcp_capture.txt"
        started = host.capture.start(path=cap_path, file_mode="w", mode="text", duration=60.0)
        assert started is True, "the text capture starts"

        # Act
        host._on_lines(["\x1b[32mgreen\x1b[0m", "plain line"])
        host.capture.stop()

        # Assert
        actual = cap_path.read_text(encoding="utf-8").splitlines()
        expected = ["green", "plain line"]
        assert actual == expected, (
            "this host fed only the expect watcher, so /cap.text over MCP recorded nothing"
        )

    @pytest.mark.rule("hex-view-wire-bytes")
    def test_on_hex_records_rows_and_feeds_the_lines(self, host):
        """In the hex view the agent's async events carry the rows; the watcher gets the decoded line."""
        # Arrange
        host._async_events = []

        # Act -- the reader's hex-view callback
        host._on_hex(["4F 4B 0D 0A"], ["OK"])

        # Assert
        event_lines = [event["line"] for event in host._async_events]
        assert event_lines == ["4F 4B 0D 0A"], "MCP ignored /term.hex: the agent saw text"
        assert list(host.repl._recent_lines)[-1] == "OK", "the expect watcher gets the decoded line"

    @pytest.mark.rule("port-lost-tears-down")
    def test_a_lost_port_stops_a_running_capture(self, host, tmp_path):
        """When the reader loses the port, an MCP capture stops and frees its claim."""
        # Arrange -- a binary capture, which claims the port
        started = host._start_capture(
            path=tmp_path / "lost.bin", file_mode="wb", mode="bin", target_bytes=1000
        )
        assert started is True, "the binary capture starts"
        assert host.engine.serial_claimed is True, "a binary capture claims the port"

        # Act -- the reader's on_disconnect
        host._on_reader_disconnect()

        # Assert
        assert host.capture.active is False, "the capture stops with the port"
        assert host.engine.serial_claimed is False, "its claim is released"

    def test_a_drop_inside_a_reset_logs_its_note(self, host):
        """A port lost during /port.reset.* is logged as the reset's note, not as a serial error."""
        # Act
        with host.ctx.internal.reset_running("hard"):
            host._on_reader_error("ClearCommError failed")
            host._on_reader_disconnect()

        # Assert
        log_path = host.session_log_path()
        assert log_path is not None, "the fixture's cfg gives the host a log"
        entries = [
            line.partition("] ")[2] for line in log_path.read_text(encoding="utf-8").splitlines()
        ]
        assert "# Reset hard: port dropped, reopening..." in entries
        assert not [entry for entry in entries if entry.startswith("! ")], (
            "nothing logged as an error"
        )


# ── Catalog parity (resource vs /mcp.catalog REPL) ──────────────────────────


class TestCatalogParity:
    """The MCP resource and the /mcp.catalog REPL command (Phase 4) must
    serve byte-identical JSON.  Phase 3 establishes the foundation: the
    catalog JSON is reproducible from the same call.  Phase 4 adds the
    REPL command and a true byte-equivalence test."""

    def test_catalog_is_reproducible(self, host):
        """Two catalog builds from the same context produce identical JSON."""
        # Arrange / Act
        a = catalog_json(host.ctx)
        b = catalog_json(host.ctx)
        # Assert
        assert a == b, "catalog generation is deterministic"


# ── CLI/MCP feature-parity regression suite ────────────────────────────────


class TestLogCommandsAvailableInMCP:
    """``/log.dump`` and ``/log.fingerprint`` were promoted from
    TUI/CLI hooks to built-in plugins in
    ``chore/log-commands-as-builtins`` so MCP -- which only registers
    builtins -- could read the session log.  ``/log.show`` stays
    gated on ``gui_apps``.  These tests pin the matrix so a future
    refactor cannot silently regress MCP's session-log access.
    """

    def test_log_dump_registered_and_mcp_callable(self, host):
        """/log.dump is a builtin whose needs MCP satisfies, so agents can read the log."""
        # Arrange / Act
        from termapy.plugins.capabilities import attainable

        plugin = host.repl.commands.get("log.dump")

        # Assert
        assert plugin is not None, "log.dump registered as a builtin in MCP host"
        missing = list(plugin.needs.missing_from(attainable(host.ctx.capabilities)))
        assert missing == [], f"log.dump satisfied by MCP capabilities (missing={missing})"

    @pytest.mark.rule("mcp-host-info-opt-in")
    def test_log_fingerprint_registered_but_gated_on_host_info(self, host):
        """/log.fingerprint describes the host, so MCP reaches it only with host_info (TERMAPY_MCP_HOST_INFO, decision 2026-11-12)."""
        # Arrange / Act
        from dataclasses import replace

        from termapy.plugins.capabilities import attainable

        plugin = host.repl.commands.get("log.fingerprint")

        # Assert
        assert plugin is not None, "log.fingerprint registered as a builtin in MCP host"
        missing = list(plugin.needs.missing_from(attainable(host.ctx.capabilities)))
        assert missing == ["host_info"], "gated on the host view by default"
        opted_in = attainable(replace(host.ctx.capabilities, host_info=True))
        assert list(plugin.needs.missing_from(opted_in)) == [], "and satisfied once it is granted"

    def test_log_show_registered_but_gated_on_gui_apps(self, host):
        """/log.show is registered but stays unavailable to MCP for lack of gui_apps."""
        # Arrange / Act
        plugin = host.repl.commands.get("log.show")

        # Assert
        assert plugin is not None, "log.show registered as a builtin in MCP host"
        missing = list(plugin.needs.missing_from(host.ctx.capabilities))
        assert "gui_apps" in missing, (
            "log.show stays gated on gui_apps so MCP doesn't try to spawn a "
            "desktop viewer in a headless context"
        )


class TestRunCommandsAvailableInMCP:
    """``/run`` and the standard ``run.*`` folder subcommands are
    owned by the ``run.py`` built-in, so an LLM client can trigger
    pre-defined ``.run`` automation files.  ``.show`` and ``.explore``
    stay gated on ``gui_apps`` for the same reason ``/log.show`` does.
    """

    def test_run_registered_and_callable(self, host):
        """/run is registered with needs MCP satisfies, so agents can run .run files."""
        # Arrange / Act
        plugin = host.repl.commands.get("run")

        # Assert
        assert plugin is not None, "/run registered in MCP host"
        missing = list(plugin.needs.missing_from(host.ctx.capabilities))
        assert missing == [], f"/run is callable from MCP (missing={missing})"

    @pytest.mark.rule("bare-declared")
    def test_run_bare_lists_the_scripts(self, host):
        """Bare /run with no picker in MCP runs /run.list, so an agent gets the scripts, not a usage error."""
        # Act
        bare = host.repl.dispatch("run")
        listed = host.repl.dispatch("run.list")

        # Assert
        assert bare.success, f"bare /run succeeds with no picker: {bare.error}"
        assert bare.value == listed.value, "bare /run is /run.list"

    def test_run_list_dump_callable_from_mcp(self, host):
        """run.list and run.dump are callable under MCP capabilities, with its config loaded."""
        # Arrange / Act -- the gate's own set: the static one plus the live config
        for name in ("run.list", "run.dump"):
            plugin = host.repl.commands.get(name)
            missing = list(plugin.needs.missing_from(host.repl._effective_capabilities()))

            # Assert
            assert plugin is not None, f"{name} registered in MCP host"
            assert missing == [], f"{name} callable from MCP (missing={missing})"

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_script_with_a_failed_line_answers_failure(self, host):
        """/run of a script whose line failed answers success false with the count, so an agent need not read the output."""
        # Arrange
        run_folder = Path(host.ctx.config_path).parent / "run"
        run_folder.mkdir(exist_ok=True)  # the start pruned it empty
        (run_folder / "bad.run").write_text("# Bad\n/nosuchcmd\n/print after\n", encoding="utf-8")

        # Act
        envelope = asyncio.run(host.run_command_async("/run bad", "normal", 8.0))

        # Assert
        assert (envelope["success"], envelope["error"]) == (False, "bad.run: 1 line failed")

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_script_run_envelope_carries_the_count(self, host):
        """An agent's /run envelope holds the count, whether the run finished and the failed line as data, not only in the error text."""
        # Arrange
        run_folder = Path(host.ctx.config_path).parent / "run"
        run_folder.mkdir(exist_ok=True)  # the start pruned it empty
        script = run_folder / "bad.run"
        script.write_text("# Bad\n/nosuchcmd\n/print after\n", encoding="utf-8")

        # Act
        envelope = asyncio.run(host.run_command_async("/run bad", "normal", 8.0))

        # Assert
        data = envelope["data"]
        actual = (
            {key: data[key] for key in ("path", "failed", "finished")},
            [(row["line"], row["cmd"]) for row in data["failures"]],
        )
        expected = (
            {"path": str(script.resolve()), "failed": 1, "finished": True},
            [(2, "/nosuchcmd")],
        )
        assert actual == expected, envelope

    def test_run_show_and_explore_gated_on_gui_apps(self, host):
        """run.show and run.explore stay gated on gui_apps in the headless MCP host."""
        # Arrange / Act
        for name in ("run.show", "run.explore"):
            plugin = host.repl.commands.get(name)
            missing = list(plugin.needs.missing_from(host.ctx.capabilities))

            # Assert
            assert plugin is not None, f"{name} registered in MCP host"
            assert "gui_apps" in missing, f"{name} stays gated on gui_apps -- MCP is headless"


# ── device_state resource ───────────────────────────────────────────────────


class TestDeviceStateResource:
    def test_top_level_keys_present(self, host):
        """device_state carries every top-level section, even on an idle host."""
        # Arrange
        from termapy.mcp.catalog import build_device_state

        # Act
        state = build_device_state(host.ctx)
        # Assert
        for key in (
            "schema",
            "port",
            "profile",
            "device",
            "last_command",
            "captures",
            "expect_history",
            "async_events",
            "async_errors",
        ):
            assert key in state, f"device_state missing {key!r}"

    def test_port_state_reflects_disconnected_host(self, host):
        """With no port configured, device_state reports the port as closed."""
        # Arrange / Act
        from termapy.mcp.catalog import build_device_state

        state = build_device_state(host.ctx)
        # Assert
        assert state["port"]["open"] is False, "no port = closed"

    def test_last_command_populated_after_run(self, host):
        """After a run, device_state records that command and its success flag."""
        # Arrange / Act
        import asyncio

        from termapy.mcp.catalog import build_device_state

        asyncio.run(host.run_command_async("/help", "normal", 5.0))
        state = build_device_state(
            host.ctx,
            last_command=host._last_command,
        )
        # Assert
        assert state["last_command"]["cmd"] == "/help", "last cmd recorded"
        assert state["last_command"]["success"] is True, "success flag recorded"

    def test_expect_history_grows_after_expect_call(self, host):
        """A timed-out /expect adds one unmatched entry to expect_history."""
        # Arrange / Act
        import asyncio

        from termapy.mcp.catalog import build_device_state

        # /expect with no port and no match data; will time out fast.
        asyncio.run(host.run_command_async("/expect timeout=50ms match=NEVER", "normal", 5.0))
        state = build_device_state(
            host.ctx,
            expect_history=host._expect_history,
        )
        # Assert
        assert len(state["expect_history"]) == 1, "history grew by one"
        assert state["expect_history"][0]["matched"] is False, "timeout = no match"

    def test_captures_list_reflects_cap_dir(self, host, tmp_path):
        """Files in cap_dir appear in device_state captures with termapy:// URIs."""
        # Arrange — write a file to cap_dir

        from termapy.mcp.catalog import build_device_state

        cap_dir = host.ctx.fs.folder(CAP)
        cap_dir.mkdir(parents=True, exist_ok=True)
        (cap_dir / "smoke.txt").write_text("hi", encoding="utf-8")
        # Act
        state = build_device_state(host.ctx)
        # Assert
        names = {capture["name"] for capture in state["captures"]}
        assert "smoke.txt" in names, "captures list reflects cap_dir contents"
        smoke = next(capture for capture in state["captures"] if capture["name"] == "smoke.txt")
        assert smoke["uri"] == "termapy://capture/smoke.txt", "uri formatted"


# ── Capture resource path-traversal guard ───────────────────────────────────


class TestCaptureResourceSecurity:
    """``MCPHost.read_capture`` refuses any name resolving outside cap_dir.

    The SDK's URI-template match rejects ``..`` and slashes before the
    resource runs, so these call the host method directly -- through the
    server the guard is unreachable and a test would pass on the SDK's
    behavior, not termapy's.
    """

    def test_path_traversal_rejected(self, host):
        """A ../ filename resolving outside cap_dir is refused as path traversal."""
        # Act / Assert
        with pytest.raises(ValueError, match="traversal"):
            host.read_capture("../../../../etc/passwd")

    def test_resource_serves_through_read_capture(self, host):
        """The real server's capture resource returns a cap_dir file's text."""
        # Arrange -- the only test that builds the server: proves the
        # resource is wired to read_capture, one call.
        from termapy.mcp.server import _build_server

        cap_dir = host.ctx.fs.folder(CAP)
        cap_dir.mkdir(parents=True, exist_ok=True)
        (cap_dir / "smoke.txt").write_text("hello", encoding="utf-8")
        server = _build_server(host)
        # Act
        contents = asyncio.run(server.read_resource("termapy://capture/smoke.txt"))
        # Assert
        assert [item.content for item in contents] == ["hello"], (
            "resource returns the capture file's text"
        )


# ── Bare-slot capture exposure ──────────────────────────────────────────────


class TestBareSlotCaptureExposure:
    """A zero-config slot (no cfg loaded) must expose NO capture surface.

    Regression guard for the CWD-exposure bug: without a cfg,
    ``ctx.fs.folder(CAP)`` falls back to the process working directory, so
    the device_state resource once listed -- and the capture resource
    once served -- every file in the server's launch directory
    (``.pypirc``, ``.secrets``, keys).  ``MCPHost._active_cap_dir``
    returns None until a cfg is loaded; the three capture surfaces gate
    on it.
    """

    @pytest.fixture
    def bare_host(self, tmp_path, monkeypatch):
        # Arrange -- a bare host (config_path="") whose CWD contains a
        # secret, mimicking a server launched from a source tree.
        secret_dir = tmp_path / "launch_dir"
        secret_dir.mkdir()
        (secret_dir / ".secrets").write_text("API_KEY=hunter2", encoding="utf-8")
        (secret_dir / ".pypirc").write_text("[pypi]", encoding="utf-8")
        monkeypatch.chdir(secret_dir)
        cfg = default_cfg()
        cfg["port"] = ""
        return MCPHost(cfg, "", verbose=False)

    def test_active_cap_dir_is_none_without_cfg(self, bare_host):
        """A host with no cfg has no captures directory, not a fallback to CWD."""
        # Act / Assert
        assert bare_host._active_cap_dir() is None, "bare slot has no captures directory"

    def test_active_cap_dir_is_set_with_cfg(self, host):
        """A loaded cfg yields a captures directory equal to ctx.fs.folder(CAP)."""
        # Arrange / Act -- the standard fixture has a tmp cfg loaded.
        actual = host._active_cap_dir()
        # Assert
        assert actual is not None, "loaded cfg yields a real captures dir"
        assert actual == host.ctx.fs.folder(CAP), "matches ctx.fs.folder(CAP)"

    def test_device_state_lists_no_captures_on_bare_slot(self, bare_host):
        """On a bare slot device_state lists no captures, so CWD secrets never leak."""
        # Arrange -- exactly the call the device_state resource makes.
        from termapy.mcp.catalog import build_device_state

        # Act
        state = build_device_state(bare_host.ctx, captures_dir=bare_host._active_cap_dir())
        # Assert -- the CWD secrets must NOT appear.
        assert state["captures"] == [], (
            "bare slot lists no capture artifacts (would leak CWD otherwise)"
        )

    def test_explicit_none_lists_nothing_even_with_cwd_files(self, bare_host):
        """captures_dir=None makes the builder itself skip CWD, independent of the host."""
        # Arrange -- prove the None path ignores ctx.fs.folder(CAP) (=CWD),
        # independent of the host method, so the builder itself is safe.
        from termapy.mcp.catalog import build_device_state

        # Act
        state = build_device_state(bare_host.ctx, captures_dir=None)
        # Assert
        names = {capture["name"] for capture in state["captures"]}
        assert ".secrets" not in names and ".pypirc" not in names, (
            "captures_dir=None never lists the working directory"
        )

    def test_capture_read_refuses_on_bare_slot(self, bare_host):
        """Reading a capture with no cfg loaded refuses even a file present in CWD."""
        # Act / Assert -- even a plain filename that exists in CWD refuses.
        with pytest.raises(FileNotFoundError, match="load a cfg"):
            bare_host.read_capture(".secrets")

    def test_loaded_cfg_still_lists_captures(self, host):
        """With a cfg loaded, the bare-slot fix still lists that config's captures."""
        # Arrange -- regression: the fix must not break the normal path.
        from termapy.mcp.catalog import build_device_state

        cap_dir = host.ctx.fs.folder(CAP)
        cap_dir.mkdir(parents=True, exist_ok=True)
        (cap_dir / "adc_000.csv").write_text("1,2,3", encoding="utf-8")
        # Act -- same call shape as the resource, with a loaded cfg.
        state = build_device_state(host.ctx, captures_dir=host._active_cap_dir())
        # Assert
        names = {capture["name"] for capture in state["captures"]}
        assert "adc_000.csv" in names, "loaded cfg still lists its captures"
