"""Tests for /profile.load and /profile.info.

Phase 0 added /profile.validate; Phase 4 added /profile.load (sets
the active_profile namespace) and /profile.info (displays the
metadata).

Transport-apply on load is deferred to Phase 6 (needs SerialEngine
runtime baud changes + lifecycle hooks).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed; install with [mcp] extra")

from termapy.defaults import default_cfg
from termapy.mcp.server import MCPHost  # noqa: E402
from termapy.plugins.capabilities import STATE_MESSAGES  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "profiles"


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Build an MCPHost so ctx.internal is wired (catalog + plugins available).

    These tests exercise the profile load/save *feature* against fixture
    files outside the tmp sandbox, so the host runs unconfined (an
    operator/opted-in posture); the MCP filesystem sandbox itself is
    tested separately in test_fs_sandbox.py.
    """
    monkeypatch.setattr("termapy.env_flags.MCP_FS_UNCONFINED", True)
    cfg = default_cfg()
    cfg["port"] = ""
    config_path = tmp_path / "cfg" / "test.cfg"
    config_path.parent.mkdir()
    config_path.write_text(json.dumps(cfg))
    for sub in ("plugin", "ss", "run", "cap"):
        (config_path.parent / sub).mkdir(exist_ok=True)
    host = MCPHost(cfg, str(config_path), verbose=False)
    host.ctx.ns("flags")["output_level"] = "verbose"
    output: list = []
    orig_write = host.ctx.io._write

    def captured_write(text, color=""):
        output.append((text, color))
        orig_write(text, color)

    host.ctx.io._write = captured_write
    return host.repl, host.ctx, output


# ── /profile.load ───────────────────────────────────────────────────────────


class TestProfileLoad:
    def test_loads_reference_profile(self, env):
        """Loading the AT modem fixture installs its revision and commands as active."""
        # Arrange / Act
        eng, ctx, _output = env
        path = FIXTURES / "at_modem.profile.json"
        result = eng.dispatch(f"profile.load {path}")
        # Assert
        assert result.success is True, "load succeeds"
        active = ctx.ns("active_profile")
        assert active.get("profile_revision") == "1.0.0", "revision recorded"
        assert "AT" in active.get("commands", {}), "commands populated"

    def test_load_missing_file_fails(self, env):
        """A nonexistent path fails with a not-found error rather than an empty profile."""
        # Arrange / Act
        eng, _ctx, _output = env
        result = eng.dispatch("profile.load /no/such/path.json")
        # Assert
        assert result.success is False, "missing file fails"
        assert "not found" in result.error.lower(), "error names not found"

    def test_load_invalid_json_fails(self, env, tmp_path):
        """A truncated JSON file fails with a parse error, not a crash or partial load."""
        # Arrange — write a malformed profile
        bad = tmp_path / "bad.profile.json"
        bad.write_text("{ this is not valid", encoding="utf-8")
        eng, _ctx, _output = env
        # Act
        result = eng.dispatch(f"profile.load {bad}")
        # Assert
        assert result.success is False, "malformed parse fails"
        assert "parse" in result.error.lower(), "error names parse"

    def test_load_schema_invalid_refuses(self, env, tmp_path):
        """A structural violation (a command without help) refuses the load outright."""
        # Arrange — structural violation (command without help) is a
        # hard error under the compatibility policy.
        bad = tmp_path / "schema_bad.profile.json"
        bad.write_text(
            json.dumps(
                {
                    "profile_version": 2,
                    "commands": {"X": {"safety": "readonly"}},
                }
            ),
            encoding="utf-8",
        )
        eng, ctx, _output = env
        # Act
        result = eng.dispatch(f"profile.load {bad}")
        # Assert
        assert result.success is False, "schema error refuses load"
        assert ctx.ns("active_profile") == {}, "active profile not set on failure"

    def test_load_unknown_vocabulary_warns_but_loads(self, env, tmp_path):
        """An unknown safety tier degrades to a visible warning; the profile still installs."""
        # Arrange — unknown safety tier: degrades per the compatibility
        # policy (gates like destructive at dispatch), so the load
        # succeeds with a surfaced warning instead of refusing.
        newer = tmp_path / "newer.profile.json"
        newer.write_text(
            json.dumps(
                {
                    "profile_version": 2,
                    "commands": {"X": {"help": "h", "safety": "made-up"}},
                }
            ),
            encoding="utf-8",
        )
        eng, ctx, output = env
        # Act
        result = eng.dispatch(f"profile.load {newer}")
        # Assert
        assert result.success is True, "unknown vocabulary never blocks a load"
        assert ctx.ns("active_profile").get("commands", {}).get("X"), (
            "profile installed despite warning"
        )
        assert any("warning" in text.lower() for text, _color in output), (
            "compatibility warning surfaced to the user"
        )

    def test_load_replaces_previous_active_profile(self, env):
        """A second load replaces the active profile outright; the latest revision wins."""
        # Arrange — load one, then another
        eng, ctx, _output = env
        eng.dispatch(f"profile.load {FIXTURES / 'at_modem.profile.json'}")
        rev1 = ctx.ns("active_profile").get("profile_revision")
        # Act — load a second profile
        eng.dispatch(f"profile.load {FIXTURES / 'register_psu.profile.json'}")
        rev2 = ctx.ns("active_profile").get("profile_revision")
        # Assert
        assert rev1 != rev2, "active profile replaced"
        assert rev2 == "0.3.0", "second profile's revision in effect"


# ── /profile.info ──────────────────────────────────────────────────────────


class TestProfileInfo:
    def test_info_with_no_loaded_profile(self, env):
        """With nothing loaded, /profile.info succeeds and says so instead of erroring."""
        # Arrange / Act
        eng, _ctx, output = env
        result = eng.dispatch("profile.info")
        # Assert
        assert result.success is True, "info still succeeds with no profile"
        assert result.value is None, "nothing loaded: no command count"
        assert result.data == {"loaded": False}, "an agent reads the state, not the prose"
        full = " ".join(t for t, _ in output)
        assert "no profile" in full.lower(), "informs user no profile loaded"

    def test_info_after_load_shows_metadata(self, env):
        """/profile.info's record carries the revision and device block; baud stays in /cfg.dump."""
        # Arrange
        eng, _ctx, _output = env
        eng.dispatch(f"profile.load {FIXTURES / 'at_modem.profile.json'}")
        # Act
        data = eng.dispatch("profile.info").data
        # Assert -- profile-only metadata; wire-level settings like baud
        # live in cfg and are inspected via /cfg.dump, not /profile.info.
        assert data["loaded"] is True, "the loaded record says so, as the empty one says not"
        assert data["profile_revision"] == "1.0.0", "shows revision"
        assert data["device"]["name"] == "Generic AT Modem", "device block surfaced"
        assert "baud_rate" not in data, "baud is the cfg's, not the profile's"

    def test_info_rows_render_as_markup_for_a_person(self, env):
        """Where prose is wanted the rows go out as markup, cyan labels and not literal [cyan] tags."""
        # Arrange
        eng, ctx, _output = env
        eng.dispatch(f"profile.load {FIXTURES / 'at_modem.profile.json'}")
        ctx._wants_data = False
        markup: list[str] = []
        ctx.io._write_markup = markup.append
        # Act
        eng.dispatch("profile.info")
        # Assert
        actual = [line for line in markup if "profile_revision" in line]
        expected = ["  [cyan]profile_revision     [/]: 1.0.0"]
        assert actual == expected, "the row is rendered through the markup channel"

    def test_info_value_is_command_count(self, env):
        """The scriptable value of /profile.info is the loaded profile's command count."""
        # Arrange
        eng, _ctx, _output = env
        eng.dispatch(f"profile.load {FIXTURES / 'at_modem.profile.json'}")
        # Act
        result = eng.dispatch("profile.info")
        # Assert
        assert int(result.value) == 5, "value is the command count"


# ── /profile.load no-args reload ───────────────────────────────────────────


class TestProfileReload:
    def test_no_args_reloads_file_source(self, env, tmp_path):
        """Bare /profile.load re-reads the file from disk, picking up edits since load."""
        # Arrange -- write a profile, load it.
        eng, ctx, _output = env
        path = tmp_path / "p.profile.json"
        path.write_text(
            json.dumps(
                {
                    "profile_version": 2,
                    "profile_revision": "1.0.0",
                    "commands": {"X": {"help": "x"}},
                }
            ),
            encoding="utf-8",
        )
        eng.dispatch(f"profile.load {path}")
        # Mutate the file on disk; bare /profile.load should pick it up.
        path.write_text(
            json.dumps(
                {
                    "profile_version": 2,
                    "profile_revision": "1.1.0",
                    "commands": {"X": {"help": "x"}, "Y": {"help": "y"}},
                }
            ),
            encoding="utf-8",
        )
        # Act
        result = eng.dispatch("profile.load")
        # Assert
        assert result.success is True, "no-args reload from file succeeds"
        active = ctx.ns("active_profile")
        assert active.get("profile_revision") == "1.1.0", "fresh contents loaded"
        assert "Y" in active.get("commands", {}), "new command picked up"

    def test_no_args_with_no_source_fails(self, env):
        """Bare /profile.load before any load fails with nothing to reload, never a default profile."""
        # Arrange / Act -- nothing loaded yet.
        eng, _ctx, _output = env
        result = eng.dispatch("profile.load")
        # Assert
        assert result.success is False, "no source -> fail"
        assert result.error.startswith(STATE_MESSAGES["profile_loaded"]), (
            "the state first, in the gate's words"
        )
        assert "Nothing to reload" in result.error, "then why: no previous source to reload"


# ── /profile.save ──────────────────────────────────────────────────────────


class TestProfileSave:
    @pytest.mark.rule("state-answered-by-gate")
    def test_no_profile_is_the_gates_answer(self, env):
        """/profile.save with nothing loaded is refused by the gate, not the handler."""
        # Arrange / Act -- nothing loaded yet.
        eng, _ctx, _output = env
        result = eng.dispatch("profile.save")

        # Assert
        assert (result.success, result.error) == (False, STATE_MESSAGES["profile_loaded"])

    def test_save_to_explicit_path(self, env, tmp_path):
        """A saved profile round-trips its revision and drops internal __source_path."""
        # Arrange -- load a profile, save it elsewhere.
        eng, _ctx, _output = env
        eng.dispatch(f"profile.load {FIXTURES / 'at_modem.profile.json'}")
        out = tmp_path / "saved.profile.json"
        # Act
        result = eng.dispatch(f"profile.save {out}")
        # Assert
        assert result.success is True, "save succeeds"
        assert out.exists(), "file written"
        loaded = json.loads(out.read_text(encoding="utf-8"))
        assert loaded.get("profile_revision") == "1.0.0", "saved file round-trips"
        assert "__source_path" not in loaded, "internal fields stripped from saved profile"

    def test_save_no_args_uses_default_path(self, env):
        """Bare /profile.save writes <cfg stem>.profile.json beside the cfg file."""
        # Arrange -- the env fixture's cfg is at <tmp>/cfg/test.cfg, so
        # the default save path is <tmp>/cfg/test.profile.json.
        eng, ctx, _output = env
        eng.dispatch(f"profile.load {FIXTURES / 'at_modem.profile.json'}")
        # Act
        result = eng.dispatch("profile.save")
        # Assert
        assert result.success is True, "default-path save succeeds"
        expected = Path(ctx.config_path).parent / "test.profile.json"
        assert expected.exists(), f"saved at default path {expected}"

    def test_save_without_active_profile_fails(self, env):
        """/profile.save with nothing loaded fails with a no-profile error."""
        # Arrange / Act -- nothing loaded.
        eng, _ctx, _output = env
        result = eng.dispatch("profile.save")
        # Assert
        assert result.success is False, "no profile -> fail"
        assert "no profile" in result.error.lower(), "error message clear"

    def test_save_warns_when_all_commands_disabled(self, env, tmp_path):
        """A profile with every command enabled=false still saves, but with a warning."""
        # Arrange -- write a profile where every command has enabled=false.
        eng, _ctx, output = env
        draft = tmp_path / "draft.profile.json"
        draft.write_text(
            json.dumps(
                {
                    "profile_version": 2,
                    "commands": {
                        "A": {"help": "a", "enabled": False},
                        "B": {"help": "b", "enabled": False},
                    },
                }
            ),
            encoding="utf-8",
        )
        eng.dispatch(f"profile.load {draft}")
        out = tmp_path / "saved.profile.json"
        output.clear()
        # Act
        result = eng.dispatch(f"profile.save {out}")
        # Assert
        assert result.success is True, "save still succeeds"
        full = " ".join(t for t, _ in output)
        assert "enabled=false" in full.lower() or "nothing will dispatch" in full.lower(), (
            "warning surfaced about all-disabled state"
        )


# ── /profile.unload ────────────────────────────────────────────────────────


class TestProfileUnload:
    def test_unload_clears_active_profile(self, env):
        """/profile.unload empties the active_profile namespace after a load."""
        # Arrange
        eng, ctx, _output = env
        eng.dispatch(f"profile.load {FIXTURES / 'at_modem.profile.json'}")
        assert ctx.ns("active_profile"), "precondition: profile loaded"
        # Act
        result = eng.dispatch("profile.unload")
        # Assert
        assert result.success is True, "unload succeeds"
        assert ctx.ns("active_profile") == {}, "namespace cleared"

    def test_unload_with_no_profile_is_noop(self, env):
        """Unloading when nothing is loaded succeeds quietly instead of erroring."""
        # Arrange / Act -- nothing loaded.
        eng, _ctx, _output = env
        result = eng.dispatch("profile.unload")
        # Assert -- harmless, returns ok.
        assert result.success is True, "no-op succeeds"


# ── /profile.load cmd=<command> (device fetch) ─────────────────────────────


class _NullContext:
    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


def _mock_device_json(env, payload: dict) -> None:
    """Patch the device-fetch path so /profile.load cmd= returns ``payload``.

    Mirrors test_include's `_run_fetch` helper but for the new
    profile._read_profile_json hook and the connected-serial stubs.
    """
    from termapy.builtins.commands import profile

    eng, ctx, _output = env
    profile._read_profile_json = lambda c, t: payload  # ty: ignore[invalid-assignment]
    ctx.serial.is_connected = lambda: True
    ctx.serial.io = lambda: _NullContext()
    ctx.serial.drain = lambda: 0
    ctx.serial.send = lambda text: None


class TestProfileLoadFromDevice:
    def test_fetch_installs_full_profile(self, env):
        """A device fetch installs types, commands and revision, and records cmd for reload."""
        # Arrange -- simulate a device dumping a v2 profile.  The
        # profile carries types + commands + revision; wire-level
        # settings (baud, etc.) live in cfg now, not the profile.
        _mock_device_json(
            env,
            {
                "profile_version": 2,
                "profile_revision": "1.0.0",
                "types": {"on_off": {"kind": "enum", "values": ["on", "off"]}},
                "commands": {"AT": {"help": "Connection test."}},
            },
        )
        eng, ctx, _output = env
        # Act
        result = eng.dispatch("profile.load cmd=AT+HELP.JSON")
        # Assert -- full profile installed, not just commands.
        assert result.success is True, "device-fetch succeeds"
        active = ctx.ns("active_profile")
        assert active.get("profile_revision") == "1.0.0", "revision installed"
        assert "on_off" in active.get("types", {}), "top-level types block installed"
        assert "AT" in active.get("commands", {}), "commands installed"
        assert active.get("__source_cmd") == "AT+HELP.JSON", (
            "source command recorded for no-args reload"
        )

    def test_fetch_when_disconnected_fails(self, env):
        """A cmd= fetch without a serial connection fails with the gate's closed-port answer."""
        # Arrange -- explicitly NOT mocking is_connected; default False.
        eng, _ctx, _output = env
        # Act
        result = eng.dispatch("profile.load cmd=AT+HELP.JSON")
        # Assert
        assert result.success is False, "disconnected fetch fails"
        assert result.error == STATE_MESSAGES["serial_connected"], "error clear"

    def test_fetch_missing_cmd_value_fails(self, env):
        """An empty cmd= is rejected with an error about the missing command."""
        # Arrange / Act -- cmd= with no value.
        eng, _ctx, _output = env
        result = eng.dispatch("profile.load cmd=")
        # Assert
        assert result.success is False, "empty cmd fails"
        assert "command" in result.error.lower(), "error clear"

    def test_fetch_schema_invalid_payload_refuses(self, env):
        """A device payload failing the schema (version 99) leaves no profile active."""
        # Arrange -- device replies with something that fails the schema.
        _mock_device_json(
            env,
            {
                "profile_version": 99,
                "commands": {"X": {"help": "x"}},
            },
        )
        eng, ctx, _output = env
        # Act
        result = eng.dispatch("profile.load cmd=AT+HELP.JSON")
        # Assert
        assert result.success is False, "bad payload refused"
        assert ctx.ns("active_profile") == {}, "active profile untouched on failure"

    def test_fetch_then_no_args_reload_refetches(self, env):
        """After a cmd= load, bare /profile.load re-runs the device fetch, not a cache."""
        # Arrange -- first fetch, then mutate payload, then no-args reload.
        from termapy.builtins.commands import profile

        seq = iter(
            [
                {
                    "profile_version": 2,
                    "profile_revision": "1.0.0",
                    "commands": {"X": {"help": "x"}},
                },
                {
                    "profile_version": 2,
                    "profile_revision": "1.1.0",
                    "commands": {"X": {"help": "x"}, "Y": {"help": "y"}},
                },
            ]
        )
        _mock_device_json(env, next(seq))
        eng, ctx, _output = env
        eng.dispatch("profile.load cmd=AT+HELP.JSON")
        # Swap in the second payload; reload should re-run the cmd path.
        profile._read_profile_json = lambda c, t: next(seq)  # ty: ignore[invalid-assignment]
        # Act
        result = eng.dispatch("profile.load")
        # Assert
        assert result.success is True, "reload from cmd source succeeds"
        active = ctx.ns("active_profile")
        assert active.get("profile_revision") == "1.1.0", (
            "no-args reload re-ran the device fetch and picked up new payload"
        )


# ── /profile.load resolves a bare name beside the cfg ───────────────────────


class TestProfileLoadCfgRelative:
    """A relative path means "beside the cfg" first, the CWD form second.

    Under the MCP server the CWD is wherever the client started it, so a
    bare ``x.profile.json`` must find the file that lives with the config
    -- the same rule ``/sym.load`` applies.
    """

    def test_bare_name_loads_the_profile_beside_the_cfg(self, env):
        """A profile next to the cfg loads by bare name though the CWD is the repo root."""
        # Arrange
        eng, ctx, _ = env
        from pathlib import Path as _Path

        from termapy.profile import SCHEMA_PATH

        reference = _Path(SCHEMA_PATH).parent.parent / "builtins" / "demo" / "demo.profile.json"
        beside = _Path(ctx.config_path).with_name("local.profile.json")
        beside.write_bytes(reference.read_bytes())

        # Act -- the test process CWD is the repo root, not the cfg folder
        result = eng.dispatch("profile.load local.profile.json")

        # Assert
        assert result.success, result.error
        assert ctx.ns("active_profile").get("device", {}).get("model") == "DEMO", (
            "the demo profile is active"
        )

    def test_missing_bare_name_names_what_was_typed(self, env):
        """A bare name found nowhere reports the name as typed, not a resolved path."""
        eng, _, _ = env
        result = eng.dispatch("profile.load nosuch.profile.json")
        assert not result.success
        assert "Profile not found: nosuch.profile.json" in result.error, (
            "falls back to the typed path in the error"
        )

    @pytest.mark.rule("file-name-default-ext")
    def test_load_and_validate_take_a_bare_stem(self, env):
        """/profile.load local and /profile.validate local both find local.profile.json beside the cfg."""
        # Arrange
        eng, ctx, _ = env
        from pathlib import Path as _Path

        from termapy.profile import SCHEMA_PATH

        reference = _Path(SCHEMA_PATH).parent.parent / "builtins" / "demo" / "demo.profile.json"
        _Path(ctx.config_path).with_name("local.profile.json").write_bytes(reference.read_bytes())

        # Act
        validated = eng.dispatch("profile.validate local")
        loaded = eng.dispatch("profile.load local")

        # Assert
        assert validated.success, validated.error
        assert loaded.success, loaded.error
        assert ctx.ns("active_profile").get("device", {}).get("model") == "DEMO", (
            "the stem loaded the profile"
        )
