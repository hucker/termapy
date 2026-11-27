"""Tests for config schema versioning and migration chain."""

import pytest

from termapy.migration import (
    CURRENT_CONFIG_VERSION,
    MIGRATIONS,
    migrate_config,
)


def test_legacy_config_gets_version():
    """Config with no config_version gets stamped to current."""
    cfg = {"port": "COM4", "baud_rate": 115200}
    result = migrate_config(cfg)
    assert result["config_version"] == CURRENT_CONFIG_VERSION, (
        "legacy config stamped to current version"
    )


def test_current_version_unchanged():
    """Config already at current version passes through unchanged."""
    cfg = {"config_version": CURRENT_CONFIG_VERSION, "port": "COM4"}
    result = migrate_config(cfg)
    assert result == cfg, "current-version config passes through unchanged"


def test_migration_chain_runs_in_order():
    """Migrations run sequentially from old version to current."""
    call_log = []

    def fake_v1_to_v2(cfg):
        call_log.append(1)
        cfg["added_by_v1"] = True
        return cfg

    def fake_v2_to_v3(cfg):
        call_log.append(2)
        cfg["added_by_v2"] = True
        return cfg

    # Temporarily patch MIGRATIONS and CURRENT_CONFIG_VERSION
    import termapy.migration as app_mod

    orig_version = app_mod.CURRENT_CONFIG_VERSION
    orig_migrations = app_mod.MIGRATIONS.copy()
    try:
        app_mod.CURRENT_CONFIG_VERSION = 3  # ty: ignore[invalid-assignment]
        app_mod.MIGRATIONS = {1: fake_v1_to_v2, 2: fake_v2_to_v3}

        cfg = {"config_version": 1, "port": "COM4"}
        result = app_mod.migrate_config(cfg)

        assert call_log == [1, 2], "migrations ran in order"
        assert result["added_by_v1"] is True, "v1 migration applied"
        assert result["added_by_v2"] is True, "v2 migration applied"
        assert result["config_version"] == 3, "version advanced to current"
    finally:
        app_mod.CURRENT_CONFIG_VERSION = orig_version
        app_mod.MIGRATIONS = orig_migrations


def test_migration_skips_when_no_function():
    """Version gaps without migration functions still advance the version."""
    cfg = {"config_version": 0}
    result = migrate_config(cfg)
    assert result["config_version"] == CURRENT_CONFIG_VERSION, (
        "version advanced despite missing migration functions"
    )


def test_v1_to_v2_renames_add_date_to_cmd():
    """Migration v1→v2 renames add_date_to_cmd to show_timestamps."""
    cfg = {"config_version": 1, "add_date_to_cmd": True, "port": "COM4"}
    result = migrate_config(cfg)

    assert result["timestamps"] is True, (
        "renamed key has old value (v28: show_timestamps -> timestamps)"
    )
    assert "add_date_to_cmd" not in result, "old key removed"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v1_to_v2_without_old_key():
    """Migration v1→v2 handles configs that never had add_date_to_cmd."""
    cfg = {"config_version": 1, "port": "COM4"}
    result = migrate_config(cfg)

    assert "add_date_to_cmd" not in result, "old key not introduced"
    assert "show_timestamps" not in result, "new key not added by migration"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v2_to_v3_adds_then_v4_removes_command_history_items():
    """Migration v2→v3 adds command_history_items, v3→v4 removes it."""
    cfg = {"config_version": 2, "port": "COM4"}
    result = migrate_config(cfg)

    assert "command_history_items" not in result, "removed by v4"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v3_to_v4_removes_command_history_items():
    """Migration v3→v4 removes command_history_items from config."""
    cfg = {"config_version": 3, "port": "COM4", "command_history_items": 50}
    result = migrate_config(cfg)

    assert "command_history_items" not in result, "key removed"
    assert result["config_read_only"] is False, "config_read_only added (via v4+v6)"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v3_to_v4_handles_missing_key():
    """Migration v3→v4 handles configs without command_history_items."""
    cfg = {"config_version": 3, "port": "COM4"}
    result = migrate_config(cfg)

    assert "command_history_items" not in result, "no error on missing key"
    assert result["config_read_only"] is False, "config_read_only added (via v4+v6)"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v3_to_v4_preserves_existing_read_only():
    """Migration v3→v4 does not overwrite existing read_only value."""
    cfg = {"config_version": 3, "port": "COM4", "read_only": True}
    result = migrate_config(cfg)

    assert result["config_read_only"] is True, "existing value preserved (via v6 rename)"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v3_to_v4_changes_repl_prefix_bang_to_slash():
    """Migration v3→v4 changes repl_prefix from ! to /."""
    cfg = {"config_version": 3, "port": "COM4", "repl_prefix": "!"}
    result = migrate_config(cfg)

    assert result["cmd_prefix"] == "/", "prefix migrated (via v6 rename)"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v3_to_v4_preserves_custom_repl_prefix():
    """Migration v3→v4 does not change non-! prefix values."""
    cfg = {"config_version": 3, "port": "COM4", "repl_prefix": ">>"}
    result = migrate_config(cfg)

    assert result["cmd_prefix"] == ">>", "custom prefix unchanged (via v6 rename)"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v3_to_v4_renames_config_keys():
    """Migration v3→v4 renames compound config keys to use underscores."""
    cfg = {
        "config_version": 3,
        "baudrate": 9600,
        "bytesize": 7,
        "stopbits": 2,
        "autoconnect": True,
        "autoreconnect": True,
        "autoconnect_cmd": "ATZ",
    }
    result = migrate_config(cfg)

    # v3->v4 renames to baud_rate/byte_size/stop_bits at top level;
    # v21->v22 then nests them under cfg["serial"].  This test
    # asserts on the post-full-chain shape (CURRENT_CONFIG_VERSION).
    assert result["serial"]["baud_rate"] == 9600, "baudrate renamed and nested"
    assert result["serial"]["byte_size"] == 7, "bytesize renamed and nested"
    assert result["serial"]["stop_bits"] == 2, "stopbits renamed and nested"
    assert result["auto_connect"] is True, "autoconnect renamed"
    assert result["auto_reconnect"] is True, "autoreconnect renamed"
    # autoconnect_cmd was renamed to on_connect_cmd in v4+v6, then v14->v15
    # split that universal value into per-mode TUI/CLI keys (clearing the
    # universal so MCP doesn't silently fire interactive-only commands).
    assert result["tui_on_connect_cmd"] == "ATZ", (
        "autoconnect_cmd renamed and migrated to tui_on_connect_cmd in v15"
    )
    assert result["cli_on_connect_cmd"] == "ATZ", (
        "autoconnect_cmd renamed and migrated to cli_on_connect_cmd in v15"
    )
    assert result["on_connect_cmd"] == "", "universal on_connect_cmd cleared in v15"
    assert "baudrate" not in result, "old key baudrate removed"
    assert "bytesize" not in result, "old key bytesize removed"
    assert "stopbits" not in result, "old key stopbits removed"
    assert "autoconnect" not in result, "old key autoconnect removed"
    assert "autoreconnect" not in result, "old key autoreconnect removed"
    assert "autoconnect_cmd" not in result, "old key autoconnect_cmd removed"


def test_v5_to_v6_renames_config_keys():
    """Migration v5→v6 renames config keys for clarity and consistency."""
    # Arrange
    cfg = {
        "config_version": 5,
        "echo_cmd": True,
        "echo_cmd_fmt": "[purple]> {cmd}[/]",
        "auto_connect_cmd": "ATZ",
        "inter_cmd_delay_ms": 100,
        "show_eol": True,
        "exception_traceback": True,
        "app_border_color": "green",
        "repl_prefix": "/",
        "read_only": True,
    }

    # Act
    result = migrate_config(cfg)

    # Assert - new keys present with old values
    assert result["echo"] is True, "echo_cmd renamed (v28: echo_input -> echo)"
    assert result["echo_fmt"] == "[purple]> {cmd}[/]", "echo_cmd_fmt renamed (v28: -> echo_fmt)"
    # v6 renamed auto_connect_cmd -> on_connect_cmd; v15 then split its
    # value into per-mode interactive keys.
    assert result["tui_on_connect_cmd"] == "ATZ", (
        "auto_connect_cmd renamed; v15 migrated value to tui_on_connect_cmd"
    )
    assert result["cli_on_connect_cmd"] == "ATZ", (
        "auto_connect_cmd renamed; v15 migrated value to cli_on_connect_cmd"
    )
    assert result["on_connect_cmd"] == "", "universal cleared in v15"
    assert result["cmd_delay_ms"] == 100, "inter_cmd_delay_ms renamed"
    assert result["eol_markers"] is True, (
        "show_eol -> show_line_endings -> line_endings -> eol_markers"
    )
    assert "show_traceback" not in result, "exception_traceback: renamed in v6, removed in v37"
    assert "exception_traceback" not in result, "and its old name is gone with it"
    assert result["border_color"] == "green", "app_border_color renamed"
    assert result["cmd_prefix"] == "/", "repl_prefix renamed"
    assert result["config_read_only"] is True, "read_only renamed"

    # Assert - old keys removed
    for old_key in (
        "echo_cmd",
        "echo_cmd_fmt",
        "auto_connect_cmd",
        "inter_cmd_delay_ms",
        "show_eol",
        "exception_traceback",
        "app_border_color",
        "repl_prefix",
        "read_only",
    ):
        assert old_key not in result, f"old key {old_key} removed"

    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v5_to_v6_handles_missing_keys():
    """Migration v5→v6 handles configs that lack the old keys."""
    cfg = {"config_version": 5, "port": "COM4"}
    result = migrate_config(cfg)

    # Assert - no old or new keys introduced
    assert "echo_cmd" not in result, "old key not introduced"
    assert "echo_input" not in result, "new key not added by migration"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v6_to_v7_adds_send_bare_enter():
    """Migration v6→v7 adds send_bare_enter defaulting to False."""
    # Arrange
    cfg = {"config_version": 6, "port": "COM4"}

    # Act
    result = migrate_config(cfg)

    # Assert
    assert result["send_bare_enter"] is False, "default added"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v6_to_v7_preserves_existing_send_bare_enter():
    """Migration v6→v7 does not overwrite existing send_bare_enter value."""
    # Arrange
    cfg = {"config_version": 6, "port": "COM4", "send_bare_enter": True}

    # Act
    result = migrate_config(cfg)

    # Assert
    assert result["send_bare_enter"] is True, "existing value preserved"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v7_to_v8_removes_cap_endian():
    """Migration v7→v8 removes cap_endian from config."""
    # Arrange
    cfg = {"config_version": 7, "port": "COM4", "cap_endian": "le"}

    # Act
    result = migrate_config(cfg)

    # Assert
    assert "cap_endian" not in result, "key removed"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v7_to_v8_handles_missing_cap_endian():
    """Migration v7→v8 handles configs without cap_endian."""
    # Arrange
    cfg = {"config_version": 7, "port": "COM4"}

    # Act
    result = migrate_config(cfg)

    # Assert
    assert "cap_endian" not in result, "no error on missing key"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v10_to_v11_adds_file_xfer_root():
    """Migration v10→v11 adds file_xfer_root."""
    # Arrange
    cfg = {"config_version": 10, "port": "COM4"}

    # Act
    result = migrate_config(cfg)

    # Assert
    assert result["file_xfer_root"] == "", "file_xfer_root defaults to empty string"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v10_to_v11_preserves_existing_file_xfer_root():
    """Migration v10→v11 preserves existing file_xfer_root."""
    # Arrange
    cfg = {"config_version": 10, "port": "COM4", "file_xfer_root": "C:\\builds"}

    # Act
    result = migrate_config(cfg)

    # Assert
    assert result["file_xfer_root"] == "C:\\builds", "existing file_xfer_root preserved"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v11_to_v12_adds_custom_baud():
    """Migration v11->v12 adds custom_baud (lands under serial.* after v22)."""
    # Arrange
    cfg = {"config_version": 11, "port": "COM4"}

    # Act
    result = migrate_config(cfg)

    # Assert -- post-v22, custom_baud lives under cfg["serial"].
    assert result["serial"]["custom_baud"] is False, (
        "custom_baud defaults to False (nested under serial after v22)"
    )
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v11_to_v12_preserves_existing_custom_baud():
    """Migration v11->v12 preserves existing custom_baud (lands under serial.* after v22)."""
    # Arrange
    cfg = {"config_version": 11, "port": "COM4", "custom_baud": True}

    # Act
    result = migrate_config(cfg)

    # Assert -- post-v22, the preserved value lives under cfg["serial"].
    assert result["serial"]["custom_baud"] is True, (
        "existing custom_baud preserved (nested under serial after v22)"
    )
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v14_to_v15_moves_on_connect_cmd_to_per_mode_keys():
    """Migration v14->v15 preserves TUI/CLI behavior by moving the
    existing on_connect_cmd into per-mode interactive keys, leaving
    MCP a clean slate."""
    # Arrange
    cfg = {"config_version": 14, "port": "COM4", "on_connect_cmd": "AT+VER"}

    # Act
    result = migrate_config(cfg)

    # Assert
    assert result["on_connect_cmd"] == "", "universal cleared"
    assert result["tui_on_connect_cmd"] == "AT+VER", "TUI keeps the old behavior"
    assert result["cli_on_connect_cmd"] == "AT+VER", "CLI keeps the old behavior"
    assert result["mcp_on_connect_cmd"] == "", "MCP gets a clean slate"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v14_to_v15_empty_on_connect_cmd():
    """Cfg with no on_connect_cmd content gets all four keys empty."""
    # Arrange
    cfg = {"config_version": 14, "port": "COM4"}

    # Act
    result = migrate_config(cfg)

    # Assert
    assert result["on_connect_cmd"] == "", "universal stays empty"
    assert result["tui_on_connect_cmd"] == "", "TUI empty"
    assert result["cli_on_connect_cmd"] == "", "CLI empty"
    assert result["mcp_on_connect_cmd"] == "", "MCP empty"


def test_v14_to_v15_preserves_explicit_per_mode_keys():
    """If a hand-edited cfg already has per-mode keys, don't clobber them."""
    # Arrange
    cfg = {
        "config_version": 14,
        "port": "COM4",
        "on_connect_cmd": "AT+VER",
        "mcp_on_connect_cmd": "echo off",  # user pre-set this
    }

    # Act
    result = migrate_config(cfg)

    # Assert
    assert result["mcp_on_connect_cmd"] == "echo off", (
        "user-set mcp_on_connect_cmd preserved (setdefault skipped overwrite)"
    )
    assert result["tui_on_connect_cmd"] == "AT+VER", "TUI gets migrated value"
    assert result["cli_on_connect_cmd"] == "AT+VER", "CLI gets migrated value"
    assert result["on_connect_cmd"] == "", "universal cleared regardless"


def test_v15_to_v16_adds_request_err_pattern():
    """Migration v15->v16 adds request_err_pattern with sensible default."""
    # Arrange
    cfg = {"config_version": 15, "port": "COM4"}

    # Act
    result = migrate_config(cfg)

    # Assert
    actual = result["request_err_pattern"]
    expected = r"(?i)^(ERROR|ERR|FAULT)\b"
    assert actual == expected, "default matches ERROR/ERR/FAULT, case-insensitive"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v15_to_v16_preserves_explicit_request_err_pattern():
    """User-set request_err_pattern is not overwritten by the migration."""
    # Arrange
    cfg = {
        "config_version": 15,
        "port": "COM4",
        "request_err_pattern": r"^FAIL",
    }

    # Act
    result = migrate_config(cfg)

    # Assert
    assert result["request_err_pattern"] == r"^FAIL", "explicit user value preserved"


def test_v15_to_v16_empty_request_err_pattern_preserved():
    """Empty string (user disabled error detection) survives migration."""
    # Arrange
    cfg = {
        "config_version": 15,
        "port": "COM4",
        "request_err_pattern": "",  # explicit disable
    }

    # Act
    result = migrate_config(cfg)

    # Assert
    assert result["request_err_pattern"] == "", "empty disable preserved"


# ── v19 -> v20: /color renamed to /term.color in on-connect chains ─────────


def test_v19_to_v20_rewrites_color_in_on_connect_cmd():
    """/color at a command boundary becomes /term.color."""
    # Arrange
    cfg = {
        "config_version": 19,
        "cli_on_connect_cmd": "/color off",
    }
    # Act
    result = migrate_config(cfg)
    # Assert
    assert result["cli_on_connect_cmd"] == "/term.color off", "verb rewritten"


def test_v19_to_v20_rewrites_color_in_multi_line_chain():
    """Each command in a \\n-separated chain is checked independently."""
    # Arrange
    cfg = {
        "config_version": 19,
        "tui_on_connect_cmd": "echo on\n/color off\n/help",
    }
    # Act -- this step alone: from v30 a chain is a run file
    result = MIGRATIONS[19](cfg)
    # Assert
    actual = result["tui_on_connect_cmd"]
    expected = "echo on\n/term.color off\n/help"
    assert actual == expected, f"/color rewritten only at line boundary; got {actual!r}"


def test_v19_to_v20_does_not_rewrite_color_in_argument_text():
    """``/print "/color was teal"`` keeps the literal /color in the args."""
    # Arrange -- /color appears mid-string (after a quote, after a space
    # that isn't a command boundary), so the conservative regex must
    # leave it alone.
    cfg = {
        "config_version": 19,
        "on_connect_cmd": '/print "the /color was teal"',
    }
    # Act
    result = migrate_config(cfg)
    # Assert -- literal /color survives inside the argument text.
    assert result["on_connect_cmd"] == '/print "the /color was teal"', (
        "argument-text /color must not be rewritten"
    )


def test_v19_to_v20_idempotent_on_already_renamed():
    """Running twice doesn't double-rewrite /term.color."""
    # Arrange
    cfg = {"config_version": 19, "mcp_on_connect_cmd": "/term.color on"}
    # Act
    result = migrate_config(cfg)
    # Assert
    assert result["mcp_on_connect_cmd"] == "/term.color on", "no double prefix"


def test_v19_to_v20_covers_all_four_on_connect_fields():
    """Every per-frontend on-connect field gets the rewrite."""
    # Arrange
    cfg = {
        "config_version": 19,
        "on_connect_cmd": "/color on",
        "tui_on_connect_cmd": "/color on",
        "cli_on_connect_cmd": "/color on",
        "mcp_on_connect_cmd": "/color on",
    }
    # Act
    result = migrate_config(cfg)
    # Assert
    for key in (
        "on_connect_cmd",
        "tui_on_connect_cmd",
        "cli_on_connect_cmd",
        "mcp_on_connect_cmd",
    ):
        assert result[key] == "/term.color on", f"{key} rewritten"


def test_v22_to_v23_rewrites_ver_in_all_on_connect_fields():
    """v22->v23 rewrites /ver -> /app.ver in every on-connect chain."""
    # Arrange
    cfg = {
        "config_version": 22,
        "on_connect_cmd": "/ver",
        "tui_on_connect_cmd": "/ver",
        "cli_on_connect_cmd": "/ver",
        "mcp_on_connect_cmd": "/ver",
    }
    # Act
    result = migrate_config(cfg)
    # Assert
    for key in (
        "on_connect_cmd",
        "tui_on_connect_cmd",
        "cli_on_connect_cmd",
        "mcp_on_connect_cmd",
    ):
        assert result[key] == "/app.ver", f"{key} rewritten to /app.ver"


def test_v22_to_v23_rewrites_ver_subcommands_and_chains():
    """/ver.latest / /ver.info rewrite too; only the verb, at line boundaries."""
    # Arrange -- a chain with a subcommand and a following command.
    cfg = {
        "config_version": 22,
        "tui_on_connect_cmd": "/ver.info\n/cls",
    }
    # Act -- this step alone: from v30 a chain is a run file
    result = MIGRATIONS[22](cfg)
    # Assert
    actual = result["tui_on_connect_cmd"]
    expected = "/app.ver.info\n/cls"
    assert actual == expected, f"/ver.info rewritten at the line boundary; got {actual!r}"


def test_v22_to_v23_does_not_rewrite_verbose_or_argument_text():
    """The verb guard leaves /verbose, /version, and literal /ver in args alone."""
    # Arrange
    cfg = {
        "config_version": 22,
        "on_connect_cmd": "/verbose on",
        "cli_on_connect_cmd": '/print "the /ver string"',
    }
    # Act
    result = migrate_config(cfg)
    # Assert -- /verbose is not /ver (no word boundary); arg-text /ver survives.
    assert result["on_connect_cmd"] == "/verbose on", (
        "/verbose must not be rewritten to /app.verbose"
    )
    assert result["cli_on_connect_cmd"] == '/print "the /ver string"', (
        "argument-text /ver must not be rewritten"
    )


def test_v23_to_v24_rewrites_placeholders_in_all_on_connect_fields():
    """v23->v24 rewrites {clock}/{datetime} -> $() in every on-connect chain."""
    # Arrange
    cfg = {
        "config_version": 23,
        "on_connect_cmd": "/log.start run_{datetime}.log",
        "tui_on_connect_cmd": "/print {clock}",
        "cli_on_connect_cmd": "/print {clock} {datetime}",
        "mcp_on_connect_cmd": "AT+SET {datetime}",
    }
    # Act
    result = migrate_config(cfg)
    # Assert
    assert result["on_connect_cmd"] == "/log.start run_$(DATETIME:%Y%m%d_%H%M%S).log", (
        "{datetime} -> $(DATETIME:%Y%m%d_%H%M%S)"
    )
    assert result["tui_on_connect_cmd"] == "/print $(TIME)", "{clock} -> $(TIME)"
    assert result["cli_on_connect_cmd"] == "/print $(TIME) $(DATETIME:%Y%m%d_%H%M%S)", (
        "both placeholders rewritten in one chain"
    )
    assert result["mcp_on_connect_cmd"] == "AT+SET $(DATETIME:%Y%m%d_%H%M%S)", (
        "{datetime} rewritten in a device command too"
    )


def test_v23_to_v24_leaves_proto_results_template_alone():
    """proto_results_template's {datetime} is a str.format placeholder -- untouched."""
    # Arrange -- the proto template is a different mechanism, not the {} scripting system
    cfg = {
        "config_version": 23,
        "proto_results_template": "{name}-{proto_name}-{datetime}.json",
    }
    # Act
    result = migrate_config(cfg)
    # Assert -- verbatim, its {datetime} kept
    assert result["proto_results_template"] == "{name}-{proto_name}-{datetime}.json", (
        "proto_results_template must not be rewritten"
    )


def test_v23_to_v24_preserves_per_run_placeholders():
    """{seqN}/{starttime}/{elapsed} in a chain are per-run stamps -- not rewritten."""
    # Arrange
    cfg = {
        "config_version": 23,
        "on_connect_cmd": "/ss.svg cap_{seq1+}_{starttime}",
    }
    # Act
    result = migrate_config(cfg)
    # Assert -- untouched; only the ambient wall-clock placeholders moved
    assert result["on_connect_cmd"] == "/ss.svg cap_{seq1+}_{starttime}", (
        "per-run placeholders stay in the {} scripting system"
    )


def test_v24_to_v25_drops_cli_echo_input():
    """Migration v24->v25 removes the dead cli_echo_input key.

    REPL-command echo moved to a session-only flag (echo_repl) with no cfg
    key, so the migration only prunes the retired cli_echo_input.
    """
    # Arrange
    cfg = {"config_version": 24, "port": "COM4", "cli_echo_input": True}

    # Act
    result = migrate_config(cfg)

    # Assert
    assert "cli_echo_input" not in result, "dead cli_echo_input removed"
    assert "echo_repl" not in result, "echo_repl is a session flag, not a cfg key"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v25_to_v26_adds_rx_newline():
    """Migration v25->v26 adds rx_newline defaulting to auto."""
    # Arrange
    cfg = {"config_version": 25, "port": "COM4"}

    # Act
    result = migrate_config(cfg)

    # Assert -- v26 adds rx_newline; v28 then renames it to eol_rx.
    assert result["eol_rx"] == "auto", "rx_newline default added (v28: -> eol_rx)"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v25_to_v26_preserves_existing_rx_newline():
    """Migration v25->v26 does not overwrite an existing rx_newline value."""
    # Arrange
    cfg = {"config_version": 25, "port": "COM4", "rx_newline": "crlf"}

    # Act
    result = migrate_config(cfg)

    # Assert -- value carried through the v28 rename to eol_rx.
    assert result["eol_rx"] == "crlf", "existing rx_newline preserved (v28: -> eol_rx)"


def test_v26_to_v27_adds_strip_device_echo():
    """Migration v26->v27 adds strip_device_echo defaulting to False."""
    # Arrange
    cfg = {"config_version": 26, "port": "COM4"}

    # Act
    result = migrate_config(cfg)

    # Assert
    assert result["strip_device_echo"] is False, "strip_device_echo default added"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v26_to_v27_preserves_existing_strip_device_echo():
    """Migration v26->v27 does not overwrite an existing value."""
    # Arrange
    cfg = {"config_version": 26, "port": "COM4", "strip_device_echo": True}

    # Act
    result = migrate_config(cfg)

    # Assert
    assert result["strip_device_echo"] is True, "existing value preserved"


def test_v27_to_v28_renames_keys_to_command_names():
    """Migration v27->v28 renames display keys to match /term.* command names."""
    # Arrange -- a v27 config with all the old key names + values.
    cfg = {
        "config_version": 27,
        "echo_input": True,
        "echo_input_fmt": "> {cmd}",
        "line_ending": "\r\n",
        "rx_newline": "crlf",
        "show_line_endings": True,
        "show_line_numbers": True,
        "hex_mode": True,
        "show_timestamps": True,
    }

    # Act
    result = migrate_config(cfg)

    # Assert -- new names carry the old values; old names gone.
    assert result["echo"] is True, "echo_input -> echo"
    assert result["echo_fmt"] == "> {cmd}", "echo_input_fmt -> echo_fmt"
    assert result["eol"] == "\r\n", "line_ending -> eol"
    assert result["eol_rx"] == "crlf", "rx_newline -> eol_rx"
    assert result["eol_markers"] is True, "show_line_endings -> line_endings -> eol_markers"
    assert result["line_no"] is True, "show_line_numbers -> line_no"
    assert result["hex"] is True, "hex_mode -> hex"
    assert result["timestamps"] is True, "show_timestamps -> timestamps"
    for old in (
        "echo_input",
        "echo_input_fmt",
        "line_ending",
        "rx_newline",
        "show_line_endings",
        "show_line_numbers",
        "hex_mode",
        "show_timestamps",
    ):
        assert old not in result, f"old key {old} removed"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v27_to_v28_new_name_wins_when_both_present():
    """If both old and new keys exist, the new-name value is kept."""
    # Arrange
    cfg = {"config_version": 27, "echo_input": True, "echo": False}

    # Act
    result = migrate_config(cfg)

    # Assert
    assert result["echo"] is False, "pre-existing new key wins over old"
    assert "echo_input" not in result, "old key dropped"


def test_v28_to_v29_renames_line_endings_to_eol_markers():
    """Migration v28->v29 renames line_endings -> eol_markers, carrying value."""
    # Arrange
    cfg = {"config_version": 28, "port": "COM4", "line_endings": True}

    # Act
    result = migrate_config(cfg)

    # Assert
    assert result["eol_markers"] is True, "value carried across the rename"
    assert "line_endings" not in result, "old key dropped"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v29_to_v30_moves_a_chain_into_a_run_file():
    """A multi-command on-connect field becomes /run <field>, its lines the pending script."""
    # Arrange -- the chain m3_bin carried: a device command, then a REPL one
    cfg = {"config_version": 29, "mcp_on_connect_cmd": "echo off\n/term.request on"}
    expected_files = {"mcp_on_connect_cmd": ("mcp_on_connect", "echo off\n/term.request on\n")}

    # Act
    result = MIGRATIONS[29](cfg)

    # Assert
    assert result["mcp_on_connect_cmd"] == "/run mcp_on_connect", "the field runs the script"
    assert result["_migration_run_files"] == expected_files, (
        "the script text waits for load_config, which writes it: the step itself writes nothing"
    )


def test_v29_to_v30_splits_exactly_as_the_retired_rule_did():
    """A typed backslash-n separated commands too, so the script runs what the chain ran."""
    # Arrange -- set at the prompt, where \n arrives as two characters
    cfg = {"config_version": 29, "cli_on_connect_cmd": "/print a\\n /print b"}

    # Act
    result = MIGRATIONS[29](cfg)

    # Assert
    actual = result["_migration_run_files"]["cli_on_connect_cmd"]
    assert actual == ("cli_on_connect", "/print a\n/print b\n"), "two commands, each stripped"


def test_v29_to_v30_leaves_one_command_in_place():
    """A one-command field keeps its command, minus separators, and needs no file."""
    # Arrange -- every field, one command each (one with a stray separator)
    cfg = {
        "config_version": 29,
        "on_connect_cmd": "",
        "tui_on_connect_cmd": "/run welcome\n",
        "cli_on_connect_cmd": "/run welcome",
        "mcp_on_connect_cmd": '/proto.send "AT"',
    }
    expected = ["", "/run welcome", "/run welcome", '/proto.send "AT"']

    # Act
    result = MIGRATIONS[29](cfg)

    # Assert
    actual = [
        result[key]
        for key in (
            "on_connect_cmd",
            "tui_on_connect_cmd",
            "cli_on_connect_cmd",
            "mcp_on_connect_cmd",
        )
    ]
    assert actual == expected, "one command stays one command"
    assert "_migration_run_files" not in result, "nothing to write"


def test_v29_to_v30_uses_the_configs_prefix():
    """The field calls /run with the config's own command prefix."""
    # Arrange
    cfg = {"config_version": 29, "cmd_prefix": "!", "on_connect_cmd": "!print a\n!print b"}

    # Act
    result = MIGRATIONS[29](cfg)

    # Assert
    assert result["on_connect_cmd"] == "!run on_connect", "the run command in this config's prefix"


def test_v30_to_v31_adds_custom_buttons_side():
    """Migration v30->v31 writes custom_buttons_side as bottom, the layout older configs had."""
    # Arrange
    cfg = {"config_version": 30, "port": "COM4"}

    # Act
    result = migrate_config(cfg)

    # Assert
    assert result["custom_buttons_side"] == "bottom", "default added"
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v30_to_v31_preserves_existing_custom_buttons_side():
    """Migration v30->v31 does not overwrite a custom_buttons_side already set."""
    # Arrange
    cfg = {"config_version": 30, "port": "COM4", "custom_buttons_side": "right"}

    # Act
    result = migrate_config(cfg)

    # Assert
    assert result["custom_buttons_side"] == "right", "existing value preserved"


def test_v32_to_v33_adds_the_paste_keys():
    """Migration v32->v33 turns multi-line paste on, 10 ms a line (TeraTerm's default)."""
    # Arrange
    cfg = {"config_version": 32, "port": "COM4"}

    # Act
    result = migrate_config(cfg)

    # Assert
    actual = (result["multiline_paste"], result["multiline_paste_delay_ms"])
    assert actual == (True, 10), "defaults added"


def test_v32_to_v33_preserves_set_paste_keys():
    """Migration v32->v33 keeps paste values already set."""
    # Arrange
    cfg = {"multiline_paste": False, "multiline_paste_delay_ms": 50, "config_version": 32}

    # Act
    result = migrate_config(cfg)

    # Assert
    actual = (result["multiline_paste"], result["multiline_paste_delay_ms"])
    assert actual == (False, 50), "existing values preserved"


def test_v33_to_v34_adds_the_transmit_delays_off():
    """Migration v33->v34 adds both transmit delays at 0, so nothing a config sends changes."""
    # Arrange
    cfg = {"config_version": 33, "port": "COM4"}

    # Act
    result = migrate_config(cfg)

    # Assert
    actual = (result["tx_char_delay_ms"], result["tx_line_delay_ms"])
    assert actual == (0, 0), "both delays added, off"


def test_v33_to_v34_preserves_set_transmit_delays():
    """Migration v33->v34 keeps transmit delays already set."""
    # Arrange
    cfg = {"tx_char_delay_ms": 1, "tx_line_delay_ms": 20, "config_version": 33}

    # Act
    result = migrate_config(cfg)

    # Assert
    actual = (result["tx_char_delay_ms"], result["tx_line_delay_ms"])
    assert actual == (1, 20), "existing values preserved"


def test_v34_to_v35_turns_control_keys_on():
    """Migration v34->v35 adds control_keys, on: Ctrl+C, Ctrl+D and Escape reach the device."""
    # Arrange
    cfg = {"config_version": 34, "port": "COM4"}

    # Act
    result = migrate_config(cfg)

    # Assert
    assert result["control_keys"] is True


def test_v34_to_v35_keeps_control_keys_off():
    """Migration v34->v35 keeps a control_keys already set off."""
    # Arrange
    cfg = {"control_keys": False, "config_version": 34}

    # Act
    result = migrate_config(cfg)

    # Assert
    assert result["control_keys"] is False


def test_v35_to_v36_adds_color_and_output_level():
    """Migration v35->v36 adds color and output_level at the values every session started with."""
    # Arrange
    cfg = {"config_version": 35, "port": "COM4"}

    # Act
    result = migrate_config(cfg)

    # Assert
    actual = (result["color"], result["output_level"])
    expected = (True, "normal")
    assert actual == expected, "a migrated config behaves as it did before the keys existed"


def test_v35_to_v36_keeps_values_already_set():
    """Migration v35->v36 keeps a color and output_level already in the file."""
    # Arrange
    cfg = {"color": False, "output_level": "quiet", "config_version": 35}

    # Act
    result = migrate_config(cfg)

    # Assert
    actual = (result["color"], result["output_level"])
    expected = (False, "quiet")
    assert actual == expected


def test_v37_to_v38_splits_json_style_into_the_json_section():
    """Migration v37->v38: indent keeps the indent unhighlighted, color keeps both, compact takes the new defaults."""
    actual = {
        style: migrate_config({"config_version": 37, "json_style": style})["json_fmt"]
        for style in ("compact", "indent", "color")
    }
    expected = {
        "compact": {"highlight": True, "indent": 2},
        "indent": {"highlight": False, "indent": 2},
        "color": {"highlight": True, "indent": 2},
    }
    assert actual == expected


def test_v37_to_v38_removes_json_style_and_keeps_a_json_section():
    """Migration v37->v38 drops json_style, and a json section already in the file wins."""
    # Arrange
    cfg = {"config_version": 37, "json_style": "color", "json_fmt": {"indent": 4}}

    # Act
    result = migrate_config(cfg)

    # Assert
    assert "json_style" not in result, "the old key is gone"
    assert result["json_fmt"] == {"indent": 4, "highlight": True}, "what was there stays"


def test_v38_to_v39_adds_tx_chunking_on():
    """Migration v38->v39 adds tx_chunking as true, and a config that already set it keeps its value."""
    # Act
    added = migrate_config({"config_version": 38})
    kept = migrate_config({"config_version": 38, "tx_chunking": False})

    # Assert
    assert added["tx_chunking"] is True, "the new key arrives on"
    assert kept["tx_chunking"] is False, "a value already in the file wins"


def test_v39_to_v40_renames_the_ui_switches_in_every_command_line():
    """Migration v39->v40 renames /cli, /tui, /vt100 and /cli.completion (now /term.completion) in the on-connect keys and the buttons, as the file spells them."""
    # Arrange -- a config with its own prefix, a placeholder, and names that must not change
    cfg = {
        "config_version": 39,
        "cmd_prefix": "!",
        "on_connect_cmd": "!vt100",
        "tui_on_connect_cmd": "{prefix}tui",
        "cli_on_connect_cmd": "!cli.completion off",
        "mcp_on_connect_cmd": "!demo.vt100",
        "custom_buttons": [
            {"enabled": True, "name": "CLI", "command": "{prefix}cli"},
            {"enabled": True, "name": "Clip", "command": "!clip tui"},
        ],
    }

    # Act
    migrated = migrate_config(cfg)

    # Assert
    actual = (
        migrated["on_connect_cmd"],
        migrated["tui_on_connect_cmd"],
        migrated["cli_on_connect_cmd"],
        migrated["mcp_on_connect_cmd"],
        [button["command"] for button in migrated["custom_buttons"]],
    )
    expected = (
        "!app.vt100",
        "{prefix}app.tui",
        "!term.completion off",
        "!demo.vt100",
        ["{prefix}app.cli", "!clip tui"],
    )
    assert actual == expected, (
        "the switches and the completion setting move; demo.vt100 and a word stay"
    )


def test_v40_to_v41_renames_raw_to_term_raw():
    """Migration v40->v41 renames /raw in a button and an on-connect key, as the file spells its prefix."""
    # Arrange
    cfg = {
        "config_version": 40,
        "on_connect_cmd": "/raw AT",
        "custom_buttons": [{"enabled": True, "name": "Sync", "command": "{prefix}raw \\x01"}],
    }

    # Act
    migrated = migrate_config(cfg)

    # Assert
    actual = (migrated["on_connect_cmd"], migrated["custom_buttons"][0]["command"])
    assert actual == ("/term.raw AT", "{prefix}term.raw \\x01"), (
        "both spellings move; the text stays"
    )


@pytest.mark.parametrize(
    ("version", "line", "expected"),
    [
        (40, "/raw.quiet AT", "/term.raw.quiet AT"),
        (40, "/repeat count=2 cmd=/raw AT", "/repeat count=2 cmd=/term.raw AT"),
        (42, "{prefix}app.kill.silent others", "{prefix}app.stop.silent others"),
        (39, "/tui.silent", "/app.tui.silent"),
        (39, "/cli.completion off", "/term.completion off"),
        (40, "/rawhide AT", "/rawhide AT"),
        (39, "/demo.vt100", "/demo.vt100"),
    ],
)
def test_a_rename_reaches_a_suffixed_or_nested_spelling(version, line, expected):
    """A renamed command after a keyword's = or with a level after its dot moves; a longer word or another family's child stays."""
    # Act
    actual = migrate_config({"config_version": version, "on_connect_cmd": line})["on_connect_cmd"]

    # Assert
    assert actual == expected


def test_v42_to_v43_renames_app_kill_to_app_stop():
    """Migration v42->v43 renames /app.kill in a button and an on-connect key; its target and /app.alive stay."""
    # Arrange
    cfg = {
        "config_version": 42,
        "on_connect_cmd": "/app.kill serve",
        "custom_buttons": [
            {"enabled": True, "name": "Stop", "command": "{prefix}app.kill others"},
            {"enabled": True, "name": "Alive", "command": "{prefix}app.alive"},
        ],
    }

    # Act
    migrated = migrate_config(cfg)

    # Assert
    actual = (
        migrated["on_connect_cmd"],
        [button["command"] for button in migrated["custom_buttons"]],
    )
    expected = ("/app.stop serve", ["{prefix}app.stop others", "{prefix}app.alive"])
    assert actual == expected, "the command moves; its target and the other /app commands stay"


def test_migration_steps_recorded_per_version():
    """Each step with a migrator appends a labeled line to _migration_steps."""
    # Arrange -- a config from v17 runs every migrator since.
    cfg = {"config_version": 17}

    # Act
    result = migrate_config(cfg)

    # Assert -- one step entry per migrator that ran, labeled
    # "v<from> -> v<to>: <description>".
    steps = result.get("_migration_steps", [])
    expected_prefixes = tuple(f"v{n} -> v{n + 1}" for n in range(17, CURRENT_CONFIG_VERSION))
    assert len(steps) == len(expected_prefixes), (
        f"one step per migrator from v17 to v{CURRENT_CONFIG_VERSION}; got {len(steps)}: {steps!r}"
    )
    for step, prefix in zip(steps, expected_prefixes, strict=True):
        assert step.startswith(prefix), f"step {step!r} should start with {prefix!r}"


def test_migration_steps_include_docstring_summary():
    """The label after the version range is the migrator's docstring summary."""
    # Arrange -- v20 -> v21 has a docstring starting
    # "Add ``record_enabled`` toggle for the Record button ...".
    # v21->v22 (nest pyserial keys) and v22->v23 (/ver rewrite) also run.
    cfg = {"config_version": 20}

    # Act
    result = migrate_config(cfg)

    # Assert -- v20->v21 step shape (the one this test is about).
    steps = result.get("_migration_steps", [])
    assert len(steps) == CURRENT_CONFIG_VERSION - 20, (
        f"one step per version since v20; got {steps!r}"
    )
    assert "record_enabled" in steps[0], (
        f"v20->v21 step line carries the migrator's docstring summary; got {steps[0]!r}"
    )


def test_no_steps_recorded_when_already_current():
    """A cfg already at CURRENT_CONFIG_VERSION runs zero migrators."""
    # Arrange / Act
    cfg = {"config_version": CURRENT_CONFIG_VERSION}
    result = migrate_config(cfg)

    # Assert -- no _migration_steps key (or empty); the absence
    # signals "nothing migrated" to the display path.
    assert "_migration_steps" not in result or result["_migration_steps"] == [], (
        "no steps when nothing to migrate"
    )


def test_a_saved_step_list_is_not_shown_again():
    """Steps an older run saved into the file are dropped: only this run's steps show, twice over."""
    # Arrange -- what load_config used to save: a past run's list, v27 -> v28 twice
    stale = [
        "v27 -> v28: Rename display/session cfg keys",
        "v27 -> v28: Rename display/session cfg keys",
    ]
    cfg = {"config_version": 28, "_migration_steps": list(stale)}

    # Act
    first = migrate_config(cfg)
    first_steps = list(first.get("_migration_steps", []))
    second = migrate_config({**first, "_migration_steps": list(stale)})

    # Assert
    actual = [step.split(":")[0] for step in first_steps]
    expected = [f"v{n} -> v{n + 1}" for n in range(28, CURRENT_CONFIG_VERSION)]
    assert actual == expected, "this run's steps, none of the saved ones"
    assert "_migration_steps" not in second, "a current config shows no steps, saved list or not"


def test_step_labels_show_no_docstring_markup():
    """A step label is plain text: the docstring's ``literal`` backticks are dropped."""
    # Arrange -- v17 runs every step whose docstring quotes a key in backticks
    cfg = {"config_version": 17}

    # Act
    steps = migrate_config(cfg)["_migration_steps"]

    # Assert
    actual = [step for step in steps if "``" in step]
    assert actual == [], "no raw RST markup in a status line"
    assert any("line_endings -> eol_markers" in step for step in steps), "the quoted names stay"


def test_v21_to_v22_nests_pyserial_keys():
    """Pyserial constructor args move from top level into cfg['serial']."""
    # Arrange -- v21 cfg with all 7 pyserial keys flat plus some
    # non-serial keys that should stay flat after migration.
    cfg = {
        "config_version": 21,
        "port": "COM4",
        "baud_rate": 9600,
        "custom_baud": True,
        "byte_size": 8,
        "parity": "E",
        "stop_bits": 2,
        "flow_control": "rtscts",
        # Non-serial keys that should NOT move.
        "encoding": "utf-8",
        "line_ending": "\n",
        "cmd_delay_ms": 100,
    }

    # Act
    result = migrate_config(cfg)

    # Assert -- all 7 pyserial keys nested under cfg["serial"].
    expected_serial = {
        "port": "COM4",
        "baud_rate": 9600,
        "custom_baud": True,
        "byte_size": 8,
        "parity": "E",
        "stop_bits": 2,
        "flow_control": "rtscts",
    }
    actual_serial = result.get("serial", {})
    assert actual_serial == expected_serial, (
        f"all 7 pyserial keys nested under cfg['serial']; got {actual_serial!r}"
    )

    # Assert -- the 7 flat keys are gone from the top level.
    for key in expected_serial:
        assert key not in result, f"flat top-level {key!r} removed after nesting; still present"

    # Assert -- non-serial keys stay where they were.
    assert result["encoding"] == "utf-8", "encoding stays flat top-level"
    assert result["eol"] == "\n", "TX newline stays flat top-level (v28: line_ending -> eol)"
    assert result["cmd_delay_ms"] == 100, "cmd_delay_ms stays flat top-level"

    # Assert -- version advanced.
    assert result["config_version"] == CURRENT_CONFIG_VERSION, "version advanced to current"


def test_v21_to_v22_idempotent_for_partial_v22_shape():
    """A cfg that's somehow already partially nested doesn't lose data.

    Normal flow never produces a partially-nested cfg, but the
    migration step uses ``setdefault`` defensively so a flat key
    can't clobber an already-nested value (e.g. if a user hand-edits
    a cfg between versions or restores from a stale backup).
    """
    # Arrange -- port is flat, baud_rate is already nested.
    cfg = {
        "config_version": 21,
        "port": "COM4",
        "serial": {"baud_rate": 9600},
    }

    # Act
    result = migrate_config(cfg)

    # Assert -- nested value wins, flat value moves in alongside.
    assert result["serial"]["baud_rate"] == 9600, "pre-existing nested baud_rate preserved"
    assert result["serial"]["port"] == "COM4", "flat port moved into serial sub-dict"
    assert "port" not in result, "flat port removed from top level"


def test_v21_to_v22_empty_cfg_creates_empty_serial():
    """A v21 cfg with no pyserial keys gets an empty serial sub-dict.

    The defaults-backfill in ``load_config`` fills serial.* from
    DEFAULT_CFG once one-level recursive backfill runs; this test
    just verifies the migration step itself doesn't drop the key.
    """
    # Arrange
    cfg = {"config_version": 21, "title": "no-serial cfg"}

    # Act
    result = migrate_config(cfg)

    # Assert -- empty serial sub-dict, ready for backfill.
    assert result["serial"] == {}, "serial sub-dict created (empty) so defaults-backfill fills it"
