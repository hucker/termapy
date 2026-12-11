"""Tests for built-in REPL commands dispatched through ReplEngine."""

import json
import os
import time
from dataclasses import replace
from pathlib import Path

import pytest
from person_capabilities import person_capabilities

from termapy.migration import CURRENT_CONFIG_VERSION, VERSION_KEY
from termapy.plugins import InternalHandle, PluginContext
from termapy.plugins.capabilities import STATE_MESSAGES
from termapy.repl import ReplEngine


@pytest.fixture
def repl_env(tmp_path, monkeypatch):
    """Create a ReplEngine with a temp config file and capture output.

    Resets the launch_var state so tests don't see FRONT_END=mcp left
    over from a sibling MCP test file in the same session.  The repl_env
    fixture targets non-MCP REPL behavior; bleed-through caused several
    intermittent failures while iterating on /term.request.
    """
    from termapy import variables as _var_mod

    monkeypatch.setattr(_var_mod, "_LAUNCH_VARS", dict(_var_mod._LAUNCH_VARS))
    _var_mod._LAUNCH_VARS.pop("FRONT_END", None)

    cfg = {
        # v22 nested-serial shape.
        "serial": {
            "port": "COM4",
            "baud_rate": 115200,
            "custom_baud": False,
            "byte_size": 8,
            "parity": "N",
            "stop_bits": 1,
            "flow_control": "none",
        },
        "echo": False,
        "eol": "\r",
    }
    config_path = tmp_path / "test_cfg.cfg"
    config_path.write_text(json.dumps(cfg, indent=4))

    output = []

    def write(text, color=None):
        output.append((text, color))

    engine = ReplEngine(cfg, str(config_path), write)
    internal_handle = InternalHandle(
        plugins=engine.commands,
        in_script=lambda: engine.in_script,
        script_stop=lambda: engine._script_stop.set(),
        apply_cfg=engine._apply_cfg,
        dispatch=engine.dispatch,
    )

    def write_markup(text):
        output.append((text, "markup"))

    from termapy.plugins import IOHandle

    ctx = PluginContext(
        cfg=cfg,
        config_path=str(config_path),
        internal=internal_handle,
        io=IOHandle(_write=write, _write_markup=write_markup),
        # A person at the CLI, plus what command-by-command tests need
        # beyond it, so they can exercise any handler.  Specific
        # capability-gate tests use their own restricted ctx (see
        # test_engine.TestDispatchCapabilities).
        capabilities=person_capabilities(
            block_until=True,
            screen_capture=True,
            serial_connected=True,
            gui_apps=True,
            session_log=True,
            os_shell=True,
        ),
        # Wire ctx.dispatch so a handler that runs another command reaches
        # its handler instead of hitting the default no-op lambda.
        dispatch=engine.dispatch,
    )
    engine.set_context(ctx)
    # Seed the engine-reserved `flags` namespace with the defaults that
    # _build_context would set in production.  Tests that construct
    # PluginContext directly bypass that path, so do it explicitly here.
    flags = ctx.ns("flags")
    flags["echo"] = True
    flags["output_level"] = "verbose"
    flags["hex"] = False
    return engine, cfg, config_path, output


# -- /term.echo -----------------------------------------------------------


class TestEcho:
    def test_echo_on(self, repl_env):
        """'on' sets the device-echo flag and prints a confirmation."""
        # Arrange
        engine, _, _, output = repl_env
        engine.ctx.ns("flags")["echo"] = False

        # Act
        engine.dispatch("term.echo on")

        # Assert
        assert engine.ctx.ns("flags")["echo"] is True, "echo enabled"
        assert any("on" in t for t, _ in output), "confirmation shown"

    def test_echo_off(self, repl_env):
        """'echo off' clears the device-echo flag from its default-on state and confirms."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("term.echo off")

        # Assert
        assert engine.ctx.ns("flags")["echo"] is False, "echo disabled"
        assert any("off" in t for t, _ in output), "confirmation shown"

    def test_echo_toggle(self, repl_env):
        """Bare /term.echo only queries; the explicit toggle verb is what flips the flag, both ways."""
        # Arrange
        engine, _, _, output = repl_env
        assert engine.ctx.ns("flags")["echo"] is True, "starts enabled"

        # Act / Assert - bare invocation QUERIES (never mutates)
        engine.dispatch("term.echo")
        assert engine.ctx.ns("flags")["echo"] is True, "bare query does not flip"

        # Act / Assert - explicit toggle verb flips off
        engine.dispatch("term.echo toggle")
        assert engine.ctx.ns("flags")["echo"] is False, "toggle flips off"

        # Act / Assert - toggle flips back on
        engine.dispatch("term.echo toggle")
        assert engine.ctx.ns("flags")["echo"] is True, "toggle flips back on"

    def test_echo_invalid_arg_errors(self, repl_env):
        """An unrecognized arg is an error that leaves echo alone -- never a silent flip."""
        # Arrange -- an unrecognized arg must ERROR, never silently flip
        engine, _, _, _ = repl_env
        engine.ctx.ns("flags")["echo"] = True

        # Act
        result = engine.dispatch("term.echo 2")

        # Assert
        assert result.success is False, "invalid arg fails"
        assert (
            result.error == "Invalid value: 2 (use on/off/true/false/yes/no/1/0/y/n/t/f or toggle)"
        ), "clear msg"
        assert engine.ctx.ns("flags")["echo"] is True, "state unchanged"

    def test_echo_on_off_set(self, repl_env):
        """Back-to-back off then on each set an absolute state rather than flipping."""
        # Arrange
        engine, _, _, _ = repl_env
        # Act / Assert
        engine.dispatch("term.echo off")
        assert engine.ctx.ns("flags")["echo"] is False, "'off' sets off"
        engine.dispatch("term.echo on")
        assert engine.ctx.ns("flags")["echo"] is True, "'on' sets on"


class TestTermSettingCycle:
    """Enum settings advance with the `cycle` verb (bare still queries)."""

    def test_output_cycle_advances_and_wraps(self, repl_env):
        """/term.output cycle walks silent -> quiet and wraps past the last level to silent."""
        # Arrange
        engine, _, _, _ = repl_env
        flags = engine.ctx.ns("flags")
        flags["output_level"] = "silent"

        # Act / Assert -- steps through the level list, wrapping
        engine.dispatch("term.output cycle")
        assert flags["output_level"] == "quiet", "silent -> quiet"
        for _ in range(3):
            engine.dispatch("term.output cycle")
        assert flags["output_level"] == "silent", "wraps back to silent"

    @pytest.mark.rule("setting-bare-queries")
    def test_output_bare_queries(self, repl_env):
        """Bare /term.output returns the current level as its value and leaves it unchanged."""
        # Arrange
        engine, _, _, _ = repl_env
        engine.ctx.ns("flags")["output_level"] = "normal"

        # Act -- bare reports the level, never changes it
        result = engine.dispatch("term.output")

        # Assert
        assert result.value == "normal", "bare queries the level"
        assert engine.ctx.ns("flags")["output_level"] == "normal", "unchanged"

    def test_eol_cycle_advances(self, repl_env):
        """/term.eol cycle moves cr to lf, following the order of the eol token table."""
        # Arrange
        engine, cfg, _, _ = repl_env
        cfg["eol"] = "\r"  # token "cr"

        # Act
        engine.dispatch("term.eol cycle")

        # Assert -- cr -> lf (next in _EOL_TOKENS order)
        assert cfg["eol"] == "\n", "cr cycled to lf"


# -- /term.echo_repl ------------------------------------------------------


class TestEchoRepl:
    """echo_repl gates REPL/slash-command echo, separately from `echo`."""

    def test_echo_repl_on(self, repl_env):
        """'on' enables slash-command echo and prints a confirmation."""
        # Arrange
        engine, _, _, output = repl_env
        engine.ctx.ns("flags")["echo_repl"] = False

        # Act
        engine.dispatch("term.echo_repl on")

        # Assert
        assert engine.ctx.ns("flags")["echo_repl"] is True, "echo_repl enabled"
        assert any("on" in t for t, _ in output), "confirmation shown"

    def test_echo_repl_off(self, repl_env):
        """'off' disables slash-command echo and prints a confirmation."""
        # Arrange
        engine, _, _, output = repl_env
        engine.ctx.ns("flags")["echo_repl"] = True

        # Act
        engine.dispatch("term.echo_repl off")

        # Assert
        assert engine.ctx.ns("flags")["echo_repl"] is False, "echo_repl disabled"
        assert any("off" in t for t, _ in output), "confirmation shown"

    def test_echo_repl_toggle_independent_of_echo(self, repl_env):
        """The toggle verb flips echo_repl without touching the device-echo flag beside it."""
        # Arrange - toggling echo_repl must not disturb the device-echo flag.
        engine, _, _, output = repl_env
        flags = engine.ctx.ns("flags")
        flags["echo"] = True
        flags["echo_repl"] = False

        # Act - explicit toggle verb flips
        engine.dispatch("term.echo_repl toggle")

        # Assert
        assert flags["echo_repl"] is True, "echo_repl toggled on"
        assert flags["echo"] is True, "device-echo flag untouched"


# -- /print ---------------------------------------------------------------


class TestPrint:
    def test_print_text(self, repl_env):
        """/print emits its argument text verbatim, punctuation and spaces included."""
        engine, _, _, output = repl_env
        engine.dispatch("print Hello, world!")
        # Post-cleanup /print routes through ctx.io.output which passes
        # color="dim" by default (the OUTPUT channel's design color).
        actual_texts = [text for text, _ in output]
        assert "Hello, world!" in actual_texts, "text printed verbatim"

    def test_print_empty(self, repl_env):
        """Bare /print emits an empty line rather than a usage error."""
        engine, _, _, output = repl_env
        engine.dispatch("print")
        actual_texts = [text for text, _ in output]
        assert "" in actual_texts, "empty string printed"


# -- /ver, /ver.latest, /ver.info ------------------------------------------


class TestRunDocstring:
    """``/run.list`` shows docstring summaries; ``/run.help <script>``
    prints the full block.  Convention is documented in
    ``termapy.run_docstring`` -- leading ``#`` comment block at the top
    of the .run file is the docstring (Python-module style).
    """

    @staticmethod
    def _run_folder(engine, tmp_path) -> Path:
        """Make the config's ``run/`` folder, ``ctx.fs.scripts_dir``, and return it.

        The ``repl_env`` fixture's context names its config in ``tmp_path``,
        and ``ctx.fs`` reads every folder from that path.
        """
        scripts_dir = engine.ctx.fs.scripts_dir
        assert scripts_dir == tmp_path / "run", "the fixture's config is in tmp_path"
        scripts_dir.mkdir(exist_ok=True)
        return scripts_dir

    def test_run_list_shows_title_alongside_filename(
        self,
        repl_env,
        tmp_path,
    ):
        """A header row labels the columns; undocumented scripts list with no trailing padding."""
        # Arrange -- two scripts, one with a docstring and one without.
        engine, _, _, output = repl_env
        scripts_dir = self._run_folder(engine, tmp_path)
        (scripts_dir / "documented.run").write_text(
            "# Short summary of what this does.\n/echo hello\n"
        )
        (scripts_dir / "undocumented.run").write_text("/echo plain command, no docstring\n")

        # Act
        result = engine.dispatch("run.list")

        # Assert
        assert result.success, "/run.list succeeds"
        texts = [text for text, _ in output]
        # A header labels the columns (the size/age pair reads as noise without one).
        assert any(
            text.strip().startswith("NAME") and text.rstrip().endswith("TITLE") for text in texts
        ), f"header row NAME ... TITLE above the listing, got: {texts}"
        # Documented script: its title appears after the filename.
        assert any("documented.run" in text and "Short summary" in text for text in texts), (
            f"the title should appear next to documented.run, got: {texts}"
        )
        # Undocumented script: still listed, its line ends at the age column.
        assert any(
            "undocumented.run" in text
            and text.rstrip().endswith("ago")
            or "undocumented.run" in text
            and text.rstrip().endswith("just now")
            for text in texts
        ), "undocumented script listed with no title and no trailing padding"

    def test_run_list_newest_first_with_size_and_age(self, repl_env, tmp_path):
        """Order is by mtime, not name, in both the listing and the scriptable value."""
        # Arrange -- two scripts; the one that sorts FIRST by name is an hour old.
        engine, _, _, output = repl_env
        scripts_dir = self._run_folder(engine, tmp_path)
        older = scripts_dir / "a_older.run"
        older.write_bytes(b"/echo old\n")
        newer = scripts_dir / "z_newer.run"
        newer.write_bytes(b"/echo new\n")
        hour_ago = time.time() - 3600
        os.utime(older, (hour_ago, hour_ago))

        # Act
        result = engine.dispatch("run.list")

        # Assert
        listed = [text.strip() for text, _ in output if ".run" in text]
        assert listed[0].startswith("z_newer.run"), (
            "newest file lists first even though it sorts last by name"
        )
        assert "10  B" in listed[1] and "60m ago" in listed[1], (
            "each line carries the file's size and age"
        )
        assert result.data[0]["name"] == "z_newer.run", (
            "the records follow the same newest-first order"
        )
        assert result.value == len(result.data), "the value is the row count"

    def test_run_rename_keeps_extension_and_never_overwrites(self, repl_env, tmp_path):
        """A bare name gains .run; clobbering, leaving run/ and a missing file are refused."""
        # Arrange
        engine, _, _, output = repl_env
        scripts_dir = self._run_folder(engine, tmp_path)
        (scripts_dir / "old.run").write_bytes(b"/echo hi\n")
        (scripts_dir / "taken.run").write_bytes(b"/echo no\n")

        # Act -- bare new name gets .run appended
        result = engine.dispatch("run.rename old.run fresh")

        # Assert
        assert result.success, result.error
        assert (scripts_dir / "fresh.run").is_file() and not (scripts_dir / "old.run").exists()
        assert Path(str(result.value)).name == "fresh.run", "value is the new path"
        assert any("Renamed old.run -> fresh.run" in text for text, _ in output)

        # Act / Assert -- refusals leave the tree untouched
        assert not engine.dispatch("run.rename fresh.run taken").success, "no overwrite"
        assert not engine.dispatch("run.rename fresh.run ../escape").success, (
            "a name that leaves run/ is refused"
        )
        assert not engine.dispatch("run.rename missing.run x").success, "missing file"
        assert (scripts_dir / "fresh.run").is_file(), "refused renames changed nothing"

    @pytest.mark.rule("file-name-default-ext")
    def test_rename_takes_a_bare_old_name(self, repl_env, tmp_path):
        """/run.rename old new finds run/old.run; the old name's .run is optional too."""
        # Arrange
        engine, _, _, output = repl_env
        scripts_dir = self._run_folder(engine, tmp_path)
        (scripts_dir / "old.run").write_bytes(b"/echo hi\n")

        # Act
        result = engine.dispatch("run.rename old new")

        # Assert
        assert result.success, result.error
        actual = sorted(path.name for path in scripts_dir.iterdir())
        assert actual == ["new.run"], "the bare old name renamed old.run"
        assert any("Renamed old.run -> new.run" in text for text, _ in output), (
            "the message names the file that was renamed, not the stem typed"
        )

    def test_rename_changes_the_name_never_the_extension(self, repl_env, tmp_path):
        """A dot in the new name is part of the name: v1.3 becomes v1.3.run, and x.pro becomes x.pro.run."""
        # Arrange
        engine, _, _, _ = repl_env
        scripts_dir = self._run_folder(engine, tmp_path)
        (scripts_dir / "v1.2.run").write_bytes(b"/echo hi\n")

        # Act
        dotted = engine.dispatch("run.rename v1.2 v1.3")
        typed_other = engine.dispatch("run.rename v1.3 x.pro")

        # Assert
        assert dotted.success, dotted.error
        assert typed_other.success, typed_other.error
        actual = sorted(path.name for path in scripts_dir.iterdir())
        assert actual == ["x.pro.run"], (
            ".3 was read as a different extension and refused; the extension is never renamed"
        )

    def test_run_rename_wrong_arity_is_a_usage_error(self, repl_env, tmp_path):
        """One arg to /run.rename yields the dispatcher's usage line from declared params."""
        engine, _, _, _ = repl_env
        self._run_folder(engine, tmp_path)
        result = engine.dispatch("run.rename only_one")
        assert not result.success and "Usage" in result.error, (
            "the dispatcher renders usage from the declared params"
        )

    def test_landscape_and_run_list_agree_on_the_title(self, repl_env, tmp_path):
        """One extractor for both: a docstring whose second line is a ``#``
        continuation (crc_tour.run's shape) showed a title in /run.list
        and nothing in /help.run.  A leading ``<name> -- `` is dropped in
        both, since the name already has its own column."""
        # Arrange
        engine, _, _, output = repl_env
        scripts_dir = self._run_folder(engine, tmp_path)
        (scripts_dir / "tour.run").write_bytes(
            b"# tour.run -- the whole API in one screen\n#\n# More detail.\n/echo hi\n"
        )

        # Act
        engine.dispatch("help.run")
        landscape = [text for text, _ in output if "tour" in text]
        output.clear()
        engine.dispatch("run.list")
        listing = [text for text, _ in output if "tour.run" in text]

        # Assert
        assert landscape and "the whole API in one screen" in landscape[0], (
            f"/help.run shows the title: {landscape}"
        )
        assert listing and listing[0].rstrip().endswith("  the whole API in one screen"), (
            f"/run.list shows the same title without the filename prefix: {listing}"
        )

    @pytest.mark.rule("data-structured-twin")
    def test_run_list_wants_data_returns_records_without_prose(self, repl_env, tmp_path):
        """With wants_data, /run.list returns raw records (byte count, mtime) and prints nothing."""
        # Arrange
        engine, _, _, output = repl_env
        scripts_dir = self._run_folder(engine, tmp_path)
        (scripts_dir / "documented.run").write_bytes(b"# Short summary.\n/echo hello\n")
        engine.ctx.wants_data = True

        # Act
        result = engine.dispatch("run.list")

        # Assert
        record = result.data[0]
        assert record["name"] == "documented.run"
        assert record["bytes"] == 29, "raw byte count, not a humanized string"
        assert record["title"] == "Short summary.", (
            "the docstring's first line, under the column's key"
        )
        assert record["mtime"] and record["age_s"] >= 0, "recency fields present"
        assert not any(".run" in text for text, _ in output), (
            "structured consumers get records only, never the listing prose"
        )

    def test_run_help_script_prints_full_docstring(
        self,
        repl_env,
        tmp_path,
    ):
        """/run.help takes a bare stem and returns the whole comment block, not just the summary."""
        # Arrange
        engine, _, _, output = repl_env
        scripts_dir = self._run_folder(engine, tmp_path)
        (scripts_dir / "doc.run").write_text(
            "# First line summary.\n# Second line of details.\n/echo body\n"
        )

        # Act -- accept bare stem too (no .run suffix).
        result = engine.dispatch("run.help doc")

        # Assert
        assert result.success, "/run.help <script> succeeds"
        assert result.value == ("First line summary.\nSecond line of details."), (
            "value contains the full block"
        )
        texts = [text for text, _ in output]
        assert any("First line summary" in text for text in texts), "summary printed to output"
        assert any("Second line of details" in text for text in texts), (
            "full block printed, not just summary"
        )

    def test_run_help_undocumented_script_fails(
        self,
        repl_env,
        tmp_path,
    ):
        """A script with no comment block fails loudly so the caller knows to read the file."""
        # Arrange
        engine, _, _, _ = repl_env
        scripts_dir = self._run_folder(engine, tmp_path)
        (scripts_dir / "plain.run").write_text("/echo no docstring\n")

        # Act
        result = engine.dispatch("run.help plain")

        # Assert -- silence would mask the missing docstring.  Force a
        # visible error so the LLM / human knows to look inside.
        assert not result.success, "undocumented script: explicit fail"
        assert "no docstring" in result.error.lower(), (
            f"error should name the actual problem, got: {result.error!r}"
        )

    def test_run_help_missing_script_fails(self, repl_env, tmp_path):
        """An unknown script name fails with 'not found' rather than an empty docstring."""
        # Arrange
        engine, _, _, _ = repl_env
        self._run_folder(engine, tmp_path)

        # Act
        result = engine.dispatch("run.help totally_made_up")

        # Assert
        assert not result.success, "missing script fails"
        assert "not found" in result.error.lower(), "error message mentions 'not found'"


class TestVer:
    """The version family under /app: ``/app.ver`` (installed),
    ``/app.ver.latest`` (bare PyPI value), ``/app.ver.info`` (verbose
    installed-vs-PyPI compare).  ``.info`` is the verbose-state verb
    used by /cfg.info, /port.info, /mcp.info, /profile.info; ``.latest``
    is a noun matching field-getter style.
    """

    def test_app_ver_returns_installed_version_string(self, repl_env):
        """The scriptable value is the human-readable 'termapy v...' line, not a bare number."""
        # Arrange / Act
        engine, _, _, _ = repl_env
        result = engine.dispatch("app.ver")

        # Assert
        assert result.success, "bare /app.ver succeeds"
        assert result.value.startswith("termapy v"), (
            f"value is the human-readable version line, got: {result.value!r}"
        )

    def test_app_ver_data_is_the_bare_version(self, repl_env):
        """An agent reads the version and release date from the data, not out of the 'termapy v...' line."""
        # Arrange
        from termapy.release_date import RELEASE_DATE, release_month

        engine, _, _, _ = repl_env

        # Act
        result = engine.dispatch("app.ver")

        # Assert
        assert result.data["released"] == RELEASE_DATE, "the data carries the ISO release date"
        expected = f"termapy v{result.data['version']} ({release_month()})"
        assert result.value == expected, "the line wraps the version and the release month"

    def test_ver_latest_returns_bare_pypi_version(
        self,
        repl_env,
        monkeypatch,
    ):
        """/app.ver.latest returns only the PyPI version string, with no prose around it."""
        # Arrange -- pin check_now() to a known value so the test
        # doesn't hit the network.
        from termapy import update_check

        monkeypatch.setattr(
            update_check,
            "check_now",
            lambda _v: ("0.99.0", True),
        )

        # Act
        engine, _, _, _ = repl_env
        result = engine.dispatch("app.ver.latest")

        # Assert -- value is the bare version string, no prose,
        # symmetric with /ver returning installed.
        assert result.success, "/ver.latest succeeds with PyPI reachable"
        assert result.value == "0.99.0", "/ver.latest returns just the version string, no extras"

    def test_ver_latest_fails_when_pypi_unreachable(
        self,
        repl_env,
        monkeypatch,
    ):
        """An unreachable PyPI is a loud failure on the interactive path, naming PyPI."""
        # Arrange
        from termapy import update_check

        monkeypatch.setattr(
            update_check,
            "check_now",
            lambda _v: (None, False),
        )

        # Act
        engine, _, _, _ = repl_env
        result = engine.dispatch("app.ver.latest")

        # Assert -- network failure is LOUD on the interactive
        # path (different contract from the background banner).
        assert not result.success, "PyPI unreachable returns CmdResult.fail"
        assert "PyPI" in result.error, "error message mentions PyPI"

    def test_ver_info_reports_up_to_date_when_versions_match(
        self,
        repl_env,
        monkeypatch,
    ):
        """Matching versions succeed with 'up to date' and the PyPI version as the value."""
        # Arrange -- pin check_now to return same version, not outdated.
        from termapy import update_check
        from termapy.builtins.commands import app as app_mod

        monkeypatch.setattr(
            app_mod,
            "_installed_version",
            lambda: "0.66.0",
        )
        monkeypatch.setattr(
            update_check,
            "check_now",
            lambda _v: ("0.66.0", False),
        )

        # Act
        engine, _, _, output = repl_env
        result = engine.dispatch("app.ver.info")

        # Assert
        assert result.success, "matching versions are not an error"
        assert result.value == "0.66.0", (
            "scripting value is the latest PyPI version (per .info convention)"
        )
        texts = [text for text, _ in output]
        assert any("up to date" in text for text in texts), "human-readable line says 'up to date'"

    def test_ver_info_reports_update_available_when_outdated(
        self,
        repl_env,
        monkeypatch,
    ):
        """Being outdated is not a failure: both versions print and the value is the newer one."""
        # Arrange
        from termapy import update_check
        from termapy.builtins.commands import app as app_mod

        monkeypatch.setattr(
            app_mod,
            "_installed_version",
            lambda: "0.66.0",
        )
        monkeypatch.setattr(
            update_check,
            "check_now",
            lambda _v: ("0.66.1", True),
        )

        # Act
        engine, _, _, output = repl_env
        result = engine.dispatch("app.ver.info")

        # Assert
        assert result.success, "outdated is still ok -- nothing failed"
        assert result.value == "0.66.1", "value is the latest PyPI version"
        texts = [text for text, _ in output]
        assert any("update available" in text for text in texts), (
            "human-readable line announces the upgrade"
        )
        assert any("0.66.0" in text and "0.66.1" in text for text in texts), (
            "both versions appear on the comparison line"
        )

    def test_ver_info_fails_when_pypi_unreachable(
        self,
        repl_env,
        monkeypatch,
    ):
        """With no PyPI answer, /app.ver.info fails and names PyPI instead of guessing."""
        # Arrange
        from termapy import update_check
        from termapy.builtins.commands import app as app_mod

        monkeypatch.setattr(
            app_mod,
            "_installed_version",
            lambda: "0.66.0",
        )
        monkeypatch.setattr(
            update_check,
            "check_now",
            lambda _v: (None, False),
        )

        # Act
        engine, _, _, _ = repl_env
        result = engine.dispatch("app.ver.info")

        # Assert
        assert not result.success, "network failure surfaces as error"
        assert "PyPI" in result.error, "error message mentions PyPI"

    def test_ver_info_fails_for_source_checkout(
        self,
        repl_env,
        monkeypatch,
    ):
        """A source checkout has no installed version to compare, so it fails and says why."""
        # Arrange -- 'unknown' is the installed-version sentinel for
        # source checkouts without `pip install`.
        from termapy.builtins.commands import app as app_mod

        monkeypatch.setattr(
            app_mod,
            "_installed_version",
            lambda: "unknown",
        )

        # Act
        engine, _, _, _ = repl_env
        result = engine.dispatch("app.ver.info")

        # Assert -- comparison is meaningless without an installed
        # version; surface a clear error instead of silently failing.
        assert not result.success, "source-checkout cannot compare"
        assert "source" in result.error.lower(), "error explains why (source checkout)"


# -- /seq -----------------------------------------------------------------


class TestSeq:
    def test_session_clock_starts_at_prestart(self, repl_env):
        """seq seeds {starttime} / {elapsed} at pre-start, before the config load, not at app start."""
        # Arrange
        engine, _, _, _ = repl_env
        seq = engine.ctx.ns("seq")

        # Act
        engine.fire_lifecycle("on_app_prestart")

        # Assert
        assert "_start_time" in seq, "the {starttime} stamp is set at pre-start"
        assert "_start_perf" in seq, "and the clock behind {elapsed}"

    def test_seq_show_empty(self, repl_env):
        """With no counters, /seq prints a notice and answers a count of zero."""
        engine, _, _, output = repl_env
        result = engine.dispatch("seq")
        assert any("No counters" in t for t, _ in output), "empty state message"
        assert result.value == 0, "no counters, so the count is zero"

    def test_seq_show_with_counters(self, repl_env):
        """The counters are a record of numbers, and the value how many there are."""
        # Arrange
        engine, _, _, _output = repl_env
        seq = engine.ctx.ns("seq")
        seq[2] = 7
        seq[1] = 3

        # Act
        result = engine.dispatch("seq")

        # Assert
        assert result.data == {"seq1": 3, "seq2": 7}, "the counters as numbers, in counter order"
        assert result.value == 2, "the value counts the counters, as a list answers its count"

    def test_seq_reset(self, repl_env):
        """/seq.reset drops every numeric counter and returns the stable token 'reset'."""
        # Arrange
        engine, _, _, output = repl_env
        seq = engine.ctx.ns("seq")
        seq[1] = 5

        # Act
        result = engine.dispatch("seq.reset")

        # Assert
        remaining_counters = {k: v for k, v in seq.items() if isinstance(k, int)}
        assert remaining_counters == {}, "counters cleared"
        assert any("reset" in t.lower() for t, _ in output), "confirmation shown"
        assert result.value == "reset", "scripting gets a stable token confirming the action"


# -- /var (scripting return values) -----------------------------------------


class TestVarHandlerValues:
    """``/var``-family handlers must set ``CmdResult.value`` so
    ``$(X) = /var.silent NAME`` and similar scripting captures work.
    A bare ``CmdResult.ok()`` makes the .quiet path return ``None``,
    which silently corrupts downstream scripts.
    """

    def test_var_lookup_returns_value_when_defined(self, repl_env):
        """Looking up a defined name returns its value for $(X) capture."""
        # Arrange
        engine, _, _, _ = repl_env
        from termapy.variables import user_vars

        users = user_vars(engine.ctx)

        users["MY_VAR"] = "hello"

        # Act
        result = engine.dispatch("var MY_VAR")

        # Assert
        assert result.value == "hello", "lookup returns the variable value"

    def test_var_lookup_of_an_undefined_name_fails(self, repl_env):
        """A name nothing defines is a failure naming it, so a script reading a variable it never set stops."""
        # Arrange
        engine, _, _, _ = repl_env

        # Act
        result = engine.dispatch("var NEVER_SET_VAR")

        # Assert
        assert (result.success, result.error) == (False, "Unknown variable: $(NEVER_SET_VAR)")

    def test_var_list_all_returns_joined_lines(self, repl_env):
        """Bare /var returns every NAME=value pair, one per line, as the value."""
        # Arrange
        engine, _, _, _ = repl_env
        from termapy.variables import user_vars

        users = user_vars(engine.ctx)

        users["A"] = "1"
        users["B"] = "2"

        # Act
        result = engine.dispatch("var")

        # Assert
        assert result.data["user"] == {"A": "1", "B": "2"}, "the user variables, in the snapshot"
        assert result.value >= 2, "the value counts the rows, these two among them"

    def test_var_set_returns_new_value(self, repl_env):
        """/var.set returns the value just assigned, like other setter commands."""
        # Arrange
        engine, _, _, _ = repl_env
        from termapy.variables import user_vars

        users = user_vars(engine.ctx)

        users.clear()

        # Act
        result = engine.dispatch("var.set NEW_VAR fresh_value")

        # Assert
        assert result.value == "fresh_value", (
            "setter returns the new value (mirrors echo/verbose convention)"
        )

    def test_var_clear_returns_count_cleared(self, repl_env):
        """/var.clear returns how many variables it removed, as a string."""
        # Arrange
        engine, _, _, _ = repl_env
        from termapy.variables import user_vars

        users = user_vars(engine.ctx)

        users["A"] = "1"
        users["B"] = "2"
        users["C"] = "3"

        # Act
        result = engine.dispatch("var.clear")

        # Assert
        assert result.value == 3, "clear returns the count of vars removed for scripting"


# -- /stop ----------------------------------------------------------------


class TestStop:
    def test_stop_no_script(self, repl_env):
        """/stop outside a script is a harmless no-op that says no script is running."""
        engine, _, _, output = repl_env
        engine.dispatch("stop")
        assert any("No script" in t for t, _ in output), "no-op message"

    def test_stop_with_script(self, repl_env):
        """Inside a script, /stop sets the engine's stop event and announces it."""
        # Arrange
        engine, _, _, output = repl_env
        engine._script_depth = 1

        # Act
        engine.dispatch("stop")

        # Assert
        assert engine._script_stop.is_set(), "stop event set"
        assert any("Stopping" in t for t, _ in output), "confirmation shown"


# -- /help ----------------------------------------------------------------


def _plain(text: str) -> str:
    """The text a line shows, every markup tag gone, so substring checks are markup-insensitive."""
    from termapy.markup import markup_to_plain

    return markup_to_plain(text)


class TestHelp:
    """Tests for the man-inspired /help command: landscape, exact detail,
    candidate list on miss, and hard-fail with /search hint when nothing
    matches name+help.
    """

    def test_help_lists_commands(self, repl_env):
        """Bare /help renders the landscape, which includes registered commands like cfg."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("help")

        # Assert
        texts = [text for text, _ in output]
        assert any("help" in text for text in texts), "help command listed"
        assert any("cfg" in text for text in texts), "cfg command listed"

    def test_help_landscape_has_footer_hint(self, repl_env):
        """Landscape view teaches the other two modes via a dim footer."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("help")

        # Assert
        texts = [text for text, _ in output]
        assert any("/help <term>" in text for text in texts), "footer mentions /help <term>"
        assert any("/search" in text for text in texts), "footer mentions /search"

    def test_help_specific_command(self, repl_env):
        """/help on an exact command name renders its man page, NAME section included."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("help echo")

        # Assert
        texts = [text for text, _ in output]
        assert any("echo" in text.lower() for text in texts), "echo help shown"
        assert any("NAME" in text for text in texts), "man-page NAME section present"

    def test_help_man_page_sections(self, repl_env):
        """Leaf with args + long_help renders NAME, SYNOPSIS, DESCRIPTION."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="full_cmd",
                args="<arg>",
                help="Short help.",
                long_help="Line one.\nLine two.",
                handler=lambda ctx, args: None,
            )
        )

        # Act
        engine.dispatch("help full_cmd")

        # Assert
        texts = [text for text, _ in output]
        assert any("NAME" in text for text in texts), "NAME section"
        assert any("SYNOPSIS" in text for text in texts), "SYNOPSIS section"
        assert any("DESCRIPTION" in text for text in texts), "DESCRIPTION section"
        assert any("Line one." in text for text in texts), "long_help line 1 present"
        assert any("Line two." in text for text in texts), "long_help line 2 present"

    def test_help_mcp_flag_drops_interactive_only_commands(self, repl_env):
        """``/help --mcp`` filters the landscape via ENVIRONMENTS["MCP"].

        Commands that need interactive/gui_apps drop because MCP
        advertises neither.
        """
        # Arrange
        engine, _, _, output = repl_env

        # Act
        result = engine.dispatch("help --mcp")

        # Assert
        assert result.success, "/help --mcp succeeds"
        texts = [_plain(t) for t, _ in output]
        joined = "\n".join(texts)
        # /grep needs interactive; must NOT appear under --mcp.
        assert "/grep " not in joined and "/grep[" not in joined, (
            "/grep needs interactive and should be filtered out"
        )
        # /help itself has no restrictive needs; must still appear.
        assert "/help" in joined, "/help has no needs and should remain"

    def test_help_mcp_flag_emits_filter_header(self, repl_env):
        """The header makes the filter mode unmistakable."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("help --mcp")

        # Assert
        texts = [_plain(text) for text, _ in output]
        assert any("MCP-visible only" in text for text in texts), (
            "filter banner identifies the mode"
        )

    def test_help_without_mcp_flag_keeps_invisible_commands(self, repl_env):
        """Without ``--mcp`` the landscape is unfiltered: /grep still shows."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("help")

        # Assert
        texts = [_plain(t) for t, _ in output]
        joined = "\n".join(texts)
        assert "/grep" in joined, "plain /help still includes /grep"

    def test_help_man_page_renders_available_matrix(self, repl_env):
        """``/help <cmd>`` shows AVAILABLE row with TUI/CLI/MCP cells."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("help help")

        # Assert
        texts = [_plain(text) for text, _ in output]
        assert any("AVAILABLE" in text for text in texts), "AVAILABLE section emitted"
        assert any("TUI:" in text for text in texts), "TUI cell present"
        assert any("CLI:" in text for text in texts), "CLI cell present"
        assert any("MCP:" in text for text in texts), "MCP cell present"

    def test_help_available_matrix_marks_interactive_commands(self, repl_env):
        """A command needing interactive shows MCP: no with reason."""
        # Arrange
        engine, _, _, output = repl_env

        # Act -- /grep needs interactive
        engine.dispatch("help grep")

        # Assert
        texts = [_plain(t) for t, _ in output]
        joined = "\n".join(texts)
        assert "MCP: no" in joined, "/grep needs interactive; MCP cell should be 'no'"
        assert "does not provide: interactive" in joined, (
            "the explanation should name the missing capability and "
            "phrase it from the environment's perspective"
        )

    def test_help_zero_matches_fails_with_search_hint(self, repl_env):
        """/help <term> with no name+help hits hard-fails and points at /search."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        result = engine.dispatch("help __does_not_exist__")

        # Assert
        assert result.success is False, "zero-hit miss hard-fails"
        assert "No command matches" in result.error, "error names the miss"
        assert "/search" in result.error, "hint points at /search"

    def test_help_accepts_a_name_typed_with_its_prefix(self, repl_env):
        """/help /cfg.loaded is /help cfg.loaded: the prefix is how a command is typed."""
        # Arrange
        engine, _, _, _ = repl_env

        # Act
        result = engine.dispatch("help /cfg.loaded")

        # Assert
        assert result.success, result.error
        assert result.value == "cfg.loaded", "the exact page, under the bare name"

    def test_help_strips_the_configured_prefix_not_a_slash(self, repl_env):
        """With cmd_prefix "!", /help strips "!" and leaves a typed "/" alone."""
        # Arrange
        engine, _, _, _ = repl_env
        engine.ctx.cfg["cmd_prefix"] = "!"

        # Act
        stripped = engine.dispatch("help !cfg.loaded")
        kept = engine.dispatch("help /cfg.loaded")

        # Assert
        assert stripped.value == "cfg.loaded", "the live prefix is stripped"
        assert kept.value != "cfg.loaded", "a slash is not this config's prefix"

    def test_help_keeps_a_device_command_that_starts_with_the_prefix(self, repl_env):
        """A device command spelled with the prefix's character is looked up as written."""
        # Arrange
        engine, _, _, _ = repl_env
        engine.ctx.cfg["cmd_prefix"] = "$"
        engine.ctx.ns("active_profile")["commands"] = {"$GPGGA": {"help": "fix data"}}

        # Act
        device = engine.dispatch("help $GPGGA")
        command = engine.dispatch("help $cfg.loaded")

        # Assert
        assert device.value == "$GPGGA", "the device's own name, not GPGGA"
        assert command.value == "cfg.loaded", "while a termapy command still loses the prefix"

    def test_bare_prefix_is_the_landscape(self, repl_env):
        """/help / names no command, so it shows the landscape like bare /help."""
        # Arrange
        engine, _, _, output = repl_env
        engine.dispatch("help")
        expected = list(output)
        output.clear()

        # Act
        result = engine.dispatch("help /")

        # Assert
        assert result.success, result.error
        assert output == expected, "the same page as bare /help"

    def test_help_term_shows_candidates_when_no_exact(self, repl_env):
        """/help <term> with no exact match renders a candidate list."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="one.shiny",
                args="",
                help="First shiny thing.",
                handler=lambda ctx, args: None,
            )
        )
        engine.register_plugin(
            PluginInfo(
                name="two.shiny",
                args="",
                help="Second shiny thing.",
                handler=lambda ctx, args: None,
            )
        )

        # Act
        result = engine.dispatch("help shiny")

        # Assert - both names surface as candidates, result is ok with names
        texts = [_plain(text) for text, _ in output]
        assert result.success, "candidate list succeeds"
        assert any("Candidates matching" in text for text in texts), "banner shown"
        assert any("one.shiny" in text for text in texts), "first candidate listed"
        assert any("two.shiny" in text for text in texts), "second candidate listed"
        assert "one.shiny" in result.data, "name in the data"
        assert "two.shiny" in result.data, "name in the data"

    def test_help_exact_prefers_over_candidates(self, repl_env):
        """Exact match wins even when the name is a substring of others."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="foo",
                args="",
                help="Exact.",
                handler=lambda ctx, args: None,
            )
        )
        engine.register_plugin(
            PluginInfo(
                name="foobar",
                args="",
                help="Not exact.",
                handler=lambda ctx, args: None,
            )
        )

        # Act
        engine.dispatch("help foo")

        # Assert - man-page detail for /foo, not a candidate list
        texts = [text for text, _ in output]
        assert any("NAME" in text for text in texts), "man-page rendered"
        assert not any("Candidates matching" in text for text in texts), (
            "no candidate list when exact match exists"
        )

    def test_help_term_matches_short_help(self, repl_env):
        """Candidate search hits when the term appears in a command's short help."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="widget_cmd",
                args="",
                help="Measures mumble_fritz devices.",
                handler=lambda ctx, args: None,
            )
        )

        # Act - term appears only in help, not in name
        result = engine.dispatch("help mumble_fritz")

        # Assert
        texts = [_plain(text) for text, _ in output]
        assert result.success, "help-text match succeeds"
        assert any("widget_cmd" in text for text in texts), "found via short help"

    def test_help_parent_shows_subcommand_section(self, repl_env):
        """/help <parent> renders SUBCOMMANDS with name+one-liner only."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="group",
                args="",
                help="Group of things.",
                handler=lambda ctx, args: None,
                children=["group.one", "group.two"],
            )
        )
        engine.register_plugin(
            PluginInfo(
                name="group.one",
                args="<really-long-arg-list>",
                help="First child.",
                handler=lambda ctx, args: None,
            )
        )
        engine.register_plugin(
            PluginInfo(
                name="group.two",
                args="",
                help="Second child.",
                handler=lambda ctx, args: None,
            )
        )

        # Act
        engine.dispatch("help group")

        # Assert - SUBCOMMANDS section present; child args are NOT rendered
        texts = [text for text, _ in output]
        assert any("SUBCOMMANDS" in text for text in texts), "SUBCOMMANDS section present"
        assert any("group.one" in text for text in texts), "first child listed"
        assert any("group.two" in text for text in texts), "second child listed"
        assert not any("really-long-arg-list" in text for text in texts), (
            "child args column is omitted in parent listing"
        )

    def test_help_see_also_contains_siblings_and_parent(self, repl_env):
        """SEE ALSO includes siblings of a leaf plus its parent."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="grp",
                args="",
                help="Parent.",
                handler=lambda ctx, args: None,
                children=["grp.a", "grp.b", "grp.c"],
            )
        )
        for leaf in ("grp.a", "grp.b", "grp.c"):
            engine.register_plugin(
                PluginInfo(
                    name=leaf,
                    args="",
                    help=f"Leaf {leaf}.",
                    handler=lambda ctx, args: None,
                )
            )

        # Act
        engine.dispatch("help grp.a")

        # Assert - SEE ALSO mentions siblings and parent
        texts = [text for text, _ in output]
        see_lines = [text for text in texts if "SEE ALSO" in text or "/grp" in text]
        combined = " ".join(see_lines)
        assert "SEE ALSO" in combined, "SEE ALSO header present"
        assert "/grp.b" in combined, "sibling /grp.b listed"
        assert "/grp.c" in combined, "sibling /grp.c listed"
        assert "/grp" in combined, "parent /grp listed"

    def test_help_see_also_skipped_for_rootless_leaf(self, repl_env):
        """Top-level root commands without a parent don't render SEE ALSO."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="lone_cmd",
                args="",
                help="Stands alone.",
                handler=lambda ctx, args: None,
            )
        )

        # Act
        engine.dispatch("help lone_cmd")

        # Assert
        texts = [text for text, _ in output]
        assert not any("SEE ALSO" in text for text in texts), (
            "no SEE ALSO section when command has no peers"
        )

    def test_help_no_long_help_omits_description(self, repl_env):
        """/help <cmd> with empty long_help skips the DESCRIPTION section."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="briefcmd",
                args="",
                help="Just brief.",
                handler=lambda ctx, args: None,
            )
        )

        # Act
        engine.dispatch("help briefcmd")

        # Assert - NAME section is present; DESCRIPTION is not (no long_help)
        texts = [text for text, _ in output]
        assert any("NAME" in text for text in texts), "NAME always shown"
        assert not any("DESCRIPTION" in text for text in texts), (
            "DESCRIPTION skipped when long_help is empty"
        )

    def test_help_callable_long_help_is_invoked(self, repl_env):
        """A callable long_help is called at render time and its result appears."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="dyn_cmd",
                args="",
                help="Dynamic test.",
                handler=lambda ctx, args: None,
                long_help=lambda ctx: "dynamic text here",
            )
        )

        # Act
        engine.dispatch("help dyn_cmd")

        # Assert
        texts = [text for text, _ in output]
        assert any("DESCRIPTION" in text for text in texts), "DESCRIPTION header emitted"
        assert any("dynamic text here" in text for text in texts), (
            "callable result appears in rendered output"
        )

    def test_help_callable_long_help_receives_ctx(self, repl_env):
        """The callable gets the live PluginContext and can read ns/cfg."""
        # Arrange - callable that reads a namespace populated in the fixture
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        def dyn(ctx):
            items = ctx.ns("my_test")
            return f"count={len(items)}"

        engine.register_plugin(
            PluginInfo(
                name="ctx_cmd",
                args="",
                help="Reads ctx.ns.",
                handler=lambda ctx, args: None,
                long_help=dyn,
            )
        )
        # Seed the ns after registration -- the callable reads live state.
        engine.ctx.ns("my_test").update({"a": 1, "b": 2})

        # Act
        engine.dispatch("help ctx_cmd")

        # Assert - the two items are reflected live.
        texts = [text for text, _ in output]
        assert any("count=2" in text for text in texts), (
            "callable receives live ctx and reads ns() correctly"
        )

    def test_help_callable_long_help_exception_is_caught(self, repl_env):
        """A raising callable yields a fallback string; /help does not crash."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        def boom(ctx):
            raise RuntimeError("boom")

        engine.register_plugin(
            PluginInfo(
                name="boom_cmd",
                args="",
                help="Broken help.",
                handler=lambda ctx, args: None,
                long_help=boom,
            )
        )

        # Act - must not propagate
        result = engine.dispatch("help boom_cmd")

        # Assert - fallback present, command reports success
        texts = [text for text, _ in output]
        assert result.success is True, "rendering survives exception"
        assert any("dynamic help failed" in text for text in texts), "fallback prefix appears"
        assert any("boom" in text for text in texts), "exception message included"

    def test_help_callable_empty_result_omits_description(self, repl_env):
        """Callable returning '' omits DESCRIPTION, matching static-empty behavior."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="silent_cmd",
                args="",
                help="No dynamic text.",
                handler=lambda ctx, args: None,
                long_help=lambda ctx: "",
            )
        )

        # Act
        engine.dispatch("help silent_cmd")

        # Assert
        texts = [text for text, _ in output]
        assert not any("DESCRIPTION" in text for text in texts), (
            "empty callable result hides the DESCRIPTION section"
        )

    def test_search_callable_long_help_is_indexed(self, repl_env):
        """/search invokes callable long_help so dynamic text is findable."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="unique_cmd",
                args="",
                help="Plain help.",
                handler=lambda ctx, args: None,
                long_help=lambda ctx: "__search_probe__ appears only in dynamic help",
            )
        )

        # Act
        result = engine.dispatch("search __search_probe__")

        # Assert - the command surfaces via its dynamic long_help text
        names = result.data
        assert "unique_cmd" in names, "callable long_help contributes to /search index"

    def test_help_cfg_shows_active_cfg_line(self, repl_env):
        """/help cfg prepends the Active cfg line (dynamic help wired via cfg_status)."""
        # Arrange -- repl_env gives us a config_path under tmp_path.
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("help cfg")

        # Assert -- the dynamic state line lands in DESCRIPTION, and the
        # existing prose still follows it. The cfg name is the parent
        # directory stem; with the test fixture that's the tmp_path's
        # pytest-generated name, so we just look for the prefix.
        texts = [text for text, _ in output]
        assert any("Active cfg =" in text for text in texts), (
            "Active cfg label appears in DESCRIPTION"
        )
        assert any("Three modes" in text for text in texts), (
            "existing cfg prose still renders after dynamic line"
        )

    def test_help_renders_flags_section(self, repl_env):
        """/help <cmd> shows a FLAGS section for commands that declare flags."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="flag_cmd",
                args="<name>",
                help="Has flags.",
                handler=lambda ctx, args: None,
                flags={"--table": "Use 256-entry lookup table."},
            )
        )

        # Act
        engine.dispatch("help flag_cmd")

        # Assert
        texts = [text for text, _ in output]
        assert any("FLAGS" in text for text in texts), "FLAGS header rendered"
        assert any("--table" in text for text in texts), "flag name rendered"
        assert any("lookup table" in text for text in texts), "description rendered"

    def test_help_collapses_alias_onto_canonical(self, repl_env):
        """Alias flags render on the same line as their canonical form."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="runner",
                args="<script>",
                help="Run a script.",
                handler=lambda ctx, args: None,
                flags={"--verbose": "Verbose mode.", "-v": "--verbose"},
            )
        )

        # Act
        engine.dispatch("help runner")

        # Assert - one FLAGS row containing both names, not two separate rows.
        texts = [text for text, _ in output]
        combo_lines = [text for text in texts if "--verbose" in text and "-v" in text]
        assert combo_lines, "alias listed alongside canonical on one line"
        desc_count = sum(1 for text in texts if "Verbose mode." in text)
        assert desc_count == 1, f"description printed once, got {desc_count}"

    # ── /help.dev (still uses forgiving lookup + man-page frame) ─────────────

    def test_help_dev_shows_docstring(self, repl_env):
        """/help.dev <cmd> shows the handler's Python docstring."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        def my_handler(ctx, args):
            """This is the dev docstring.

            Args:
                ctx: Plugin context.
                args: Command arguments.
            """

        engine.register_plugin(
            PluginInfo(
                name="devtest",
                args="",
                help="A test command.",
                handler=my_handler,
            )
        )

        # Act
        engine.dispatch("help.dev devtest")

        # Assert - docstring lines appear inside the man-page DESCRIPTION
        texts = [text for text, _ in output]
        assert any("dev docstring" in text for text in texts), "docstring content shown"
        assert any("DESCRIPTION" in text for text in texts), "rendered inside DESCRIPTION"

    @pytest.mark.rule("handler-docstring")
    def test_help_dev_shows_a_factory_built_handlers_docstring(self, repl_env):
        """A factory-built command (the ss folder's list) answers /help.dev with its stamped docstring."""
        # Arrange
        engine, _, _, output = repl_env
        # Act
        engine.dispatch("help.dev ss.list")
        # Assert
        texts = [text for text, _ in output]
        assert any("ss/ folder" in text for text in texts), (
            "the factory stamped a per-folder docstring and /help.dev printed it"
        )

    def test_help_dev_summary_bold(self, repl_env):
        """/help.dev renders summary line bold when followed by blank line."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        def handler_with_summary(ctx, args):
            """Summary line here.

            Body text follows.
            """

        engine.register_plugin(
            PluginInfo(
                name="boldsummary",
                args="",
                help="Test.",
                handler=handler_with_summary,
            )
        )

        # Act
        engine.dispatch("help.dev boldsummary")

        # Assert
        markup_lines = [markup_line for markup_line, c in output if c == "markup"]
        assert any("[bold]Summary line here.[/]" in markup_line for markup_line in markup_lines), (
            "bold summary"
        )

    def test_help_dev_section_headers_bold(self, repl_env):
        """/help.dev renders Google-style section headers (Args:, Returns:) bold."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        def handler_with_sections(ctx, args):
            """Do something.

            Args:
                ctx: Context.

            Returns:
                Nothing.
            """

        engine.register_plugin(
            PluginInfo(
                name="sections",
                args="",
                help="Test.",
                handler=handler_with_sections,
            )
        )

        # Act
        engine.dispatch("help.dev sections")

        # Assert
        markup_lines = [markup_line for markup_line, c in output if c == "markup"]
        assert any("[bold]Args:[/]" in markup_line for markup_line in markup_lines), (
            "Args header bold"
        )
        assert any("[bold]Returns:[/]" in markup_line for markup_line in markup_lines), (
            "Returns header bold"
        )

    def test_help_dev_param_labels_bold(self, repl_env):
        """/help.dev renders 'param: description' with param: bold."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        def handler_with_params(ctx, args):
            """Do a thing.

            Args:
                ctx: Plugin context for output.
                args: Command arguments string.
            """

        engine.register_plugin(
            PluginInfo(
                name="params",
                args="",
                help="Test.",
                handler=handler_with_params,
            )
        )

        # Act
        engine.dispatch("help.dev params")

        # Assert
        markup_lines = [markup_line for markup_line, c in output if c == "markup"]
        assert any("[bold]ctx:[/] Plugin context" in markup_line for markup_line in markup_lines), (
            "ctx: bold"
        )
        assert any(
            "[bold]args:[/] Command arguments" in markup_line for markup_line in markup_lines
        ), "args: bold"

    def test_help_dev_no_docstring(self, repl_env):
        """/help.dev <cmd> with no docstring shows a message."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="nodoc",
                args="",
                help="No doc.",
                handler=lambda ctx, args: None,
            )
        )

        # Act
        engine.dispatch("help.dev nodoc")

        # Assert
        texts = [text for text, _ in output]
        assert any("no docstring" in text for text in texts), "no-doc message shown"

    def test_help_dev_skips_long_help(self, repl_env):
        """/help.dev shows docstring instead of the command's long_help."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        def documented_handler(ctx, args):
            """Handler docstring here."""

        engine.register_plugin(
            PluginInfo(
                name="both",
                args="",
                help="Has both.",
                long_help="This is the long help.",
                handler=documented_handler,
            )
        )

        # Act
        engine.dispatch("help.dev both")

        # Assert - docstring shown, long_help not shown
        texts = [text for text, _ in output]
        assert any("Handler docstring" in text for text in texts), "docstring shown"
        assert not any("This is the long help" in text for text in texts), (
            "user-facing long_help suppressed in dev mode"
        )


# -- /search ----------------------------------------------------------------


class TestSearch:
    """Tests for the top-level /search command -- the Google-style deep
    search counterpart to /help's forgiving lookup.
    """

    def test_search_literal_match(self, repl_env):
        """/search <literal> finds commands whose help contains the substring."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="widget_timer",
                args="",
                help="Sets a widget timeout.",
                handler=lambda ctx, args: None,
            )
        )
        engine.register_plugin(
            PluginInfo(
                name="unrelated",
                args="",
                help="Does other stuff.",
                handler=lambda ctx, args: None,
            )
        )

        # Act
        result = engine.dispatch("search timeout")

        # Assert
        names = result.data
        assert "widget_timer" in names, "matching command present"
        assert "unrelated" not in names, "non-matching command absent"

    def test_search_regex_anchor(self, repl_env):
        """Patterns with regex metacharacters are compiled as regex."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="proto.foo",
                args="",
                help="Alpha.",
                handler=lambda ctx, args: None,
            )
        )
        engine.register_plugin(
            PluginInfo(
                name="other.proto",
                args="",
                help="Beta.",
                handler=lambda ctx, args: None,
            )
        )

        # Act - anchor to names starting with "proto."
        result = engine.dispatch(r"search ^proto\.")

        # Assert
        names = result.data
        assert "proto.foo" in names, "anchored match included"
        assert "other.proto" not in names, "non-anchored excluded"

    def test_search_invalid_regex(self, repl_env):
        """Malformed regex returns a failure result, not a crash."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        result = engine.dispatch("search (unclosed")

        # Assert
        assert result.success is False, "invalid regex should fail"
        assert "Invalid regex" in result.error, "failure message explains why"

    def test_search_no_args(self, repl_env):
        """Empty pattern returns usage-style failure."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        result = engine.dispatch("search")

        # Assert
        assert result.success is False, "empty pattern should fail"
        assert "Usage" in result.error, "shows usage line"

    def test_search_dev_flag_searches_docstring(self, repl_env):
        """--dev extends the search to include handler docstrings."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        def handler_with_secret(ctx, args):
            """This handler mentions zebras in its docstring."""
            return None

        engine.register_plugin(
            PluginInfo(
                name="zebra_cmd",
                args="",
                help="Unrelated short help.",
                handler=handler_with_secret,
            )
        )

        # Act - without --dev, docstring isn't searched
        result_plain = engine.dispatch("search zebras")
        plain_names = result_plain.data
        # Act - with --dev, docstring is searched
        result_dev = engine.dispatch("search --dev zebras")
        dev_names = result_dev.data

        # Assert
        assert "zebra_cmd" not in plain_names, "docstring not searched without --dev"
        assert "zebra_cmd" in dev_names, "docstring searched with --dev"

    def test_search_matches_long_help(self, repl_env):
        """/search finds substrings in long_help (deep field /help doesn't hit)."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="gadget",
                args="",
                help="A gadget.",
                handler=lambda ctx, args: None,
                long_help="Pass --special_flag to enable the special mode.",
            )
        )

        # Act
        result = engine.dispatch("search special_flag")

        # Assert
        names = result.data
        assert "gadget" in names, "long_help match surfaces in /search"

    def test_search_matches_args(self, repl_env):
        """/search finds substrings in the args string."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="widget",
                args="<unusual_param>",
                help="A widget.",
                handler=lambda ctx, args: None,
            )
        )

        # Act
        result = engine.dispatch("search unusual_param")

        # Assert
        names = result.data
        assert "widget" in names, "args match surfaces in /search"

    def test_search_multi_term_and(self, repl_env):
        """/search term1 term2 requires both terms (AND)."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="alpha_cmd",
                args="",
                help="table and crc stuff",
                handler=lambda ctx, args: None,
            )
        )
        engine.register_plugin(
            PluginInfo(
                name="table_only",
                args="",
                help="table only",
                handler=lambda ctx, args: None,
            )
        )
        engine.register_plugin(
            PluginInfo(
                name="crc_only",
                args="",
                help="crc only",
                handler=lambda ctx, args: None,
            )
        )

        # Act
        result = engine.dispatch("search table crc")

        # Assert
        names = result.data
        assert "alpha_cmd" in names, "command with both terms included"
        assert "table_only" not in names, "single-term match excluded"
        assert "crc_only" not in names, "single-term match excluded"

    def test_search_negative_term_excludes(self, repl_env):
        """/search foo -bar excludes commands matching 'bar'."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="keep",
                args="",
                help="banana stuff",
                handler=lambda ctx, args: None,
            )
        )
        engine.register_plugin(
            PluginInfo(
                name="drop",
                args="",
                help="banana and apricot",
                handler=lambda ctx, args: None,
            )
        )

        # Act
        result = engine.dispatch("search banana -apricot")

        # Assert
        names = result.data
        assert "keep" in names, "command matching positive-only kept"
        assert "drop" not in names, "command matching negative excluded"

    def test_search_finds_flag_name(self, repl_env):
        """/search finds declared flag names."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="boring_cmd",
                args="",
                help="Does nothing interesting.",
                handler=lambda ctx, args: None,
                flags={"--nitro": "Go faster."},
            )
        )

        # Act - needle only appears in a flag name
        result = engine.dispatch("search nitro")

        # Assert
        names = result.data
        assert "boring_cmd" in names, "command surfaced via flag name"

    def test_search_finds_flag_description(self, repl_env):
        """/search finds words inside a flag's description."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="rocket_cmd",
                args="",
                help="Launch something.",
                handler=lambda ctx, args: None,
                flags={"--fuel": "Use 256-entry combustion booster."},
            )
        )

        # Act
        result = engine.dispatch("search combustion")

        # Assert
        names = result.data
        assert "rocket_cmd" in names, "command surfaced via flag description"

    @pytest.mark.rule("value-scriptable")
    def test_search_returns_value_for_scripting(self, repl_env):
        """The value is how many commands matched, and the data their names, as a list answers."""
        # Arrange
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="alpha_cmd",
                args="",
                help="zzz unique-token-xyz zzz.",
                handler=lambda ctx, args: None,
            )
        )

        # Act
        result = engine.dispatch("search unique-token-xyz")

        # Assert
        actual = (result.value, result.data)
        expected = (1, ["alpha_cmd"])
        assert actual == expected, "the count is the value, the names the data"

    def test_search_no_meta_chars_uses_literal_grammar(self, repl_env):
        """Without regex metacharacters, `foo bar` AND-matches separately,
        not as a literal `"foo bar"` substring.
        """
        # Arrange - plugin has 'foo' in name and 'bar' in args but never
        # the adjacent string "foo bar" anywhere.
        engine, _, _, output = repl_env
        from termapy.plugins import PluginInfo

        engine.register_plugin(
            PluginInfo(
                name="foo_cmd",
                args="<bar>",
                help="Separate terms command.",
                handler=lambda ctx, args: None,
            )
        )

        # Act
        result = engine.dispatch("search foo bar")

        # Assert - literal AND grammar matches; a regex for "foo bar"
        # (literal with space) would not match across fields.
        names = result.data
        assert "foo_cmd" in names, "AND grammar matches across fields"

    @pytest.mark.parametrize(
        "query", ["search switches", "search switch(es)?", "search --dev switches"]
    )
    def test_search_reads_a_device_commands_long_help(self, cli, query):
        """A device command's long_help is searched as its profile's text, in every mode."""
        # Arrange -- "switches" is only in the pico json command's long_help;
        # a device command has no intro and no handler, which search read
        # off every result until 2026-11-06 and failed on.
        from importlib import resources

        profile = resources.files("termapy.boards") / "pico" / "profile.json"
        assert cli.repl.dispatch(f"profile.load {profile}").success, "the pico profile loads"

        # Act
        result = cli.repl.dispatch(query)

        # Assert
        assert result.success, result.error
        names = result.data
        assert "json" in names, "the device command is found by its long_help"


# -- /show ----------------------------------------------------------------


class TestShow:
    def test_show_cfg(self, repl_env):
        """/show.cfg prints the active config file, port value included, up to the end marker."""
        # Arrange
        engine, cfg, config_path, output = repl_env

        # Act
        engine.dispatch("show.cfg")

        # Assert
        texts = [text for text, _ in output]
        assert any("COM4" in text for text in texts), "config value shown"
        assert any("end" in text for text in texts), "end marker shown"

    def test_show_file(self, repl_env, tmp_path):
        """/show prints every line of an arbitrary file path given as its argument."""
        # Arrange
        engine, _, _, output = repl_env
        test_file = tmp_path / "test.txt"
        test_file.write_text("line one\nline two", encoding="utf-8")

        # Act
        engine.dispatch(f"show {test_file}")

        # Assert
        texts = [text for text, _ in output]
        assert any("line one" in text for text in texts), "first line shown"
        assert any("line two" in text for text in texts), "second line shown"

    def test_show_missing_file(self, repl_env):
        """A missing path prints 'not found' in red rather than raising."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("show /nonexistent/file.txt")

        # Assert
        assert any("not found" in t.lower() for t, _ in output), "error message"
        assert output[-1][1] == "red", "shown in red"

    def test_show_no_args(self, repl_env):
        """Bare /show is a usage error, not a guess at which file to show."""
        engine, _, _, output = repl_env
        engine.dispatch("show")
        assert any("Usage" in t for t, _ in output), "usage message"

    def test_show_nonexistent_name(self, repl_env):
        """A $-prefixed name has no special lookup; it is treated as a plain file path."""
        engine, _, _, output = repl_env
        engine.dispatch("show $bogus")
        assert any("not found" in t.lower() for t, _ in output), "treated as filename"


# -- /os ------------------------------------------------------------------


def _grant_shell(cli) -> None:
    """Give the CLI the os_shell capability TERMAPY_OS_CMD_ENABLED grants, whatever this machine sets."""
    ctx = cli.repl.ctx
    ctx.capabilities = replace(ctx.capabilities, os_shell=True)
    ctx.sync_capabilities()


class TestOs:
    def test_os_enabled(self, repl_env):
        """With os_shell granted (the fixture's), /os runs the shell command and captures its stdout."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("os echo hello_from_os")

        # Assert
        texts = [text for text, _ in output]
        assert any("hello_from_os" in text for text in texts), "shell output captured"

    def test_os_no_args(self, repl_env):
        """With os_shell granted, bare /os gets past the gate to the arg check and reports usage."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("os")

        # Assert
        assert any("Usage" in t for t, _ in output), "usage message"

    def test_a_nonzero_exit_fails_with_its_code(self, cli):
        """A shell command that exits nonzero fails the line, and the error names the exit code."""
        # Arrange
        _grant_shell(cli)

        # Act -- `exit 3` means the same to cmd.exe and to sh
        result = cli.repl.dispatch_full("/os exit 3")

        # Assert
        assert result.success is False, "a nonzero exit is a failure, not an ok beside red text"
        assert result.error == "Command failed (exit code 3)"

    def test_a_nonzero_exit_stops_the_script(self, cli, tmp_path, capsys):
        """The line after a failed /os in a script never runs: it usually depends on the command having worked."""
        # Arrange
        _grant_shell(cli)
        script = tmp_path / "check.run"
        script.write_text("/os exit 3\n/print reached-the-end\n", encoding="utf-8")

        # Act
        cli.repl.dispatch_full(f"/run {script}")
        out = capsys.readouterr().out

        # Assert
        assert "Command failed (exit code 3)" in out, "the failure is reported"
        assert "reached-the-end" not in out, "a failed shell command stops the script"

    def test_the_next_script_runs_after_a_stopped_one(self, cli, tmp_path, capsys):
        """A script stopped by a failed /os leaves the next one free to run to its end, a zero exit included."""
        # Arrange
        _grant_shell(cli)
        failing = tmp_path / "failing.run"
        failing.write_text("/os exit 3\n", encoding="utf-8")
        passing = tmp_path / "passing.run"
        passing.write_text("/os exit 0\n/print reached-the-end\n", encoding="utf-8")
        cli.repl.dispatch_full(f"/run {failing}")
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full(f"/run {passing}")
        out = capsys.readouterr().out

        # Assert
        assert "reached-the-end" in out, "the earlier stop does not carry into the next script"


# -- dispatch edge cases ---------------------------------------------------


class TestDispatch:
    def test_unknown_command(self, repl_env):
        """An unregistered command name is reported as Unknown, in red, as the last line."""
        engine, _, _, output = repl_env
        engine.dispatch("totally_unknown_cmd")
        assert any("Unknown" in t for t, _ in output), "error message"
        assert output[-1][1] == "red", "shown in red"

    def test_empty_dispatch_shows_help(self, repl_env):
        """An empty line dispatches to help rather than doing nothing."""
        engine, _, _, output = repl_env
        engine.dispatch("")
        texts = [text for text, _ in output]
        assert any("help" in text.lower() for text in texts), "empty triggers help"

    def test_command_case_insensitive(self, repl_env):
        """Command names match regardless of case: TERM.ECHO reaches the term.echo handler."""
        engine, _, _, output = repl_env
        engine.dispatch("TERM.ECHO off")
        assert engine.ctx.ns("flags")["echo"] is False, "uppercase command works"


# -- /grep ----------------------------------------------------------------

_SCREEN_TEXT = """\
Hello world
ERROR: something failed
All good here
warning: low battery
Another error line
normal line"""


class TestGrep:
    def _set_screen_text(self, engine, text):
        """Set the get_screen_text impl on the engine's UIHandle."""
        engine.ctx.ui._get_screen_text_impl = lambda: text

    def test_grep_no_args(self, repl_env):
        """Bare /grep ends with a red usage line."""
        engine, _, _, output = repl_env
        engine.dispatch("grep")
        assert output[-1][1] == "red", "usage shown in red"
        assert "Usage" in output[-1][0], "usage text present"

    def test_grep_matches(self, repl_env):
        """Hits report a match count and each matching line with its screen line number."""
        # Arrange
        engine, _, _, output = repl_env
        self._set_screen_text(engine, _SCREEN_TEXT)

        # Act
        engine.dispatch("grep error")

        # Assert
        texts = [text for text, _ in output]
        assert any("2 match(es)" in text for text in texts), "match count shown"
        assert any("2 |" in text and "ERROR" in text for text in texts), "line 2 matched"
        assert any("5 |" in text and "error" in text for text in texts), "line 5 matched"

    def test_grep_no_matches(self, repl_env):
        """A pattern that hits nothing says 'no matches' rather than printing nothing."""
        engine, _, _, output = repl_env
        self._set_screen_text(engine, _SCREEN_TEXT)
        engine.dispatch("grep zzzz_not_found")
        texts = [text for text, _ in output]
        assert any("no matches" in text for text in texts), "no matches message shown"

    def test_grep_case_insensitive(self, repl_env):
        """An uppercase pattern still finds lowercase hits; matching ignores case."""
        engine, _, _, output = repl_env
        self._set_screen_text(engine, _SCREEN_TEXT)
        engine.dispatch("grep ERROR")
        texts = [text for text, _ in output]
        assert any("2 match(es)" in text for text in texts), "both cases matched"

    def test_grep_regex(self, repl_env):
        """The pattern is a regex: alternation finds error and warning lines together."""
        engine, _, _, output = repl_env
        self._set_screen_text(engine, _SCREEN_TEXT)
        engine.dispatch("grep error|warning")
        texts = [text for text, _ in output]
        assert any("3 match(es)" in text for text in texts), "regex alternation works"

    def test_grep_skips_own_output(self, repl_env):
        """Earlier grep result lines and the echoed /grep command never match a new search."""
        # Arrange - scrollback contains prior grep output and echoed command
        engine, _, _, output = repl_env
        text = (
            "real error line\n"
            "  grep: 'error' - 1 match(es)\n"
            "  grep:     1 | real error line\n"
            "> /grep error"
        )
        self._set_screen_text(engine, text)

        # Act
        engine.dispatch("grep error")

        # Assert - only the real line matches, grep noise is skipped
        texts = [t for t, _ in output]
        assert any("1 match(es)" in t for t in texts), "only 1 match"
        grep_lines = [t for t in texts if "grep:" in t and "|" in t]
        assert len(grep_lines) == 1, "grep output and echoed cmd excluded"

    def test_grep_bad_regex(self, repl_env):
        """A malformed pattern ends with a red 'Invalid pattern' line, not a traceback."""
        engine, _, _, output = repl_env
        self._set_screen_text(engine, _SCREEN_TEXT)
        engine.dispatch("grep [invalid")
        assert output[-1][1] == "red", "error shown in red"
        assert "Invalid pattern" in output[-1][0], "error message shown"

    def test_grep_max_output_default(self, repl_env):
        """Without max_grep_lines, output stops at 100 hits and says how many were found."""
        # Arrange - create text with 150 matching lines, no max_grep_lines in cfg
        engine, _, _, output = repl_env
        lines = [f"match line {i}" for i in range(150)]
        self._set_screen_text(engine, "\n".join(lines))

        # Act
        engine.dispatch("grep match")

        # Assert - default cap is 100
        texts = [text for text, _ in output]
        assert any("first 100 of 150" in text for text in texts), "assert cap message"
        grep_lines = [text for text in texts if "grep:" in text and "|" in text]
        assert len(grep_lines) == 100, "assert only 100 lines output"

    def test_grep_max_output_from_config(self, repl_env):
        """The max_grep_lines cfg key overrides the 100-hit default cap."""
        # Arrange - set custom max_grep_lines
        engine, cfg, _, output = repl_env
        cfg["max_grep_lines"] = 5
        lines = [f"match line {i}" for i in range(20)]
        self._set_screen_text(engine, "\n".join(lines))

        # Act
        engine.dispatch("grep match")

        # Assert - cap uses config value
        texts = [text for text, _ in output]
        assert any("first 5 of 20" in text for text in texts), "assert config cap message"
        grep_lines = [text for text in texts if "grep:" in text and "|" in text]
        assert len(grep_lines) == 5, "assert only 5 lines output"


# -- /cls -----------------------------------------------------------------


class TestCls:
    def test_cls_calls_clear_screen(self, repl_env):
        """/cls goes through the io clear_screen hook exactly once; the frontend does the clear."""
        # Arrange
        engine, _, _, output = repl_env
        cleared = []
        engine.ctx.io.clear_screen = lambda: cleared.append(True)

        # Act
        engine.dispatch("cls")

        # Assert
        assert len(cleared) == 1, "clear_screen called"


# -- /term.eol.markers ----------------------------------------------------


class TestEol:
    def test_eol_toggle_on(self, repl_env):
        """/term.eol.markers toggle flips the eol_markers cfg key from off to on."""
        # Arrange
        engine, cfg, _, output = repl_env
        cfg["eol_markers"] = False

        # Act -- explicit toggle verb (bare now queries)
        engine.dispatch("term.eol.markers toggle")

        # Assert
        assert cfg["eol_markers"] is True, "toggle flips on"

    def test_eol_toggle_off(self, repl_env):
        """/term.eol.markers toggle flips the eol_markers cfg key from on to off."""
        # Arrange
        engine, cfg, _, output = repl_env
        cfg["eol_markers"] = True

        # Act -- explicit toggle verb (bare now queries)
        engine.dispatch("term.eol.markers toggle")

        # Assert
        assert cfg["eol_markers"] is False, "toggle flips off"

    def test_eol_explicit_on(self, repl_env):
        """An explicit 'on' sets eol_markers to true."""
        # Arrange
        engine, cfg, _, output = repl_env
        cfg["eol_markers"] = False

        # Act
        engine.dispatch("term.eol.markers on")

        # Assert
        assert cfg["eol_markers"] is True, "set to on"

    def test_eol_explicit_off(self, repl_env):
        """An explicit 'off' sets eol_markers to false."""
        # Arrange
        engine, cfg, _, output = repl_env
        cfg["eol_markers"] = True

        # Act
        engine.dispatch("term.eol.markers off")

        # Assert
        assert cfg["eol_markers"] is False, "set to off"


# -- /cap (arg parsing) ---------------------------------------------------


class TestCapArgParsing:
    """Test cap.py keyword extraction - pure function, no serial needed."""

    def test_extract_keywords_basic(self):
        """cmd= runs to end of line, spaces and all, once fmt= and records= are split off."""
        from termapy.builtins.commands.cap import _extract_keyword_sections

        # Act
        result = _extract_keyword_sections("data.csv fmt=Val:U1-2 records=50 cmd=AT+BINDUMP u16 50")

        # Assert
        assert result["_positional"].strip() == "data.csv"
        assert result["fmt"] == "Val:U1-2"
        assert result["records"] == "50"
        assert result["cmd"] == "AT+BINDUMP u16 50"

    def test_extract_keywords_mode(self):
        """Single-token keywords timeout=, mode= and echo= each come back as raw strings."""
        from termapy.builtins.commands.cap import _extract_keyword_sections

        # Act
        result = _extract_keyword_sections("out.txt timeout=5s mode=append echo=on")

        # Assert
        assert result["timeout"] == "5s"
        assert result["mode"] == "append"
        assert result["echo"] == "on"

    def test_extract_keywords_no_cmd(self):
        """Without cmd= the result has no cmd key at all, not an empty one."""
        from termapy.builtins.commands.cap import _extract_keyword_sections

        # Act
        result = _extract_keyword_sections("data.bin bytes=256")

        # Assert
        assert "cmd" not in result
        assert result["bytes"] == "256"

    def test_extract_keywords_fmt_multiword(self):
        """A space-separated fmt= spec keeps all its fields and stops at the next keyword."""
        from termapy.builtins.commands.cap import _extract_keyword_sections

        # Act
        result = _extract_keyword_sections("out.csv fmt=A:U1-2 B:F3-6 records=10")

        # Assert
        assert result["fmt"] == "A:U1-2 B:F3-6", "multi-word fmt preserved"
        assert result["records"] == "10"

    def test_cap_text_missing_timeout(self, repl_env):
        """/cap.text needs timeout=; a file name alone is a usage error."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("cap.text data.txt")

        # Assert
        assert any("Usage" in t for t, _ in output), "shows usage"

    def test_cap_bin_missing_bytes(self, repl_env):
        """/cap.bin needs bytes=; a file name alone is a usage error."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("cap.bin data.bin")

        # Assert
        assert any("Usage" in t for t, _ in output), "shows usage"

    def test_cap_struct_missing_fmt(self, repl_env):
        """/cap.struct needs fmt=; records= without it is a usage error."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("cap.struct data.csv records=50")

        # Assert
        assert any("Usage" in t for t, _ in output), "shows usage"

    def test_cap_stop_no_capture(self, repl_env):
        """/cap.stop with no capture running must return cleanly, not raise."""
        # Arrange
        engine, _, _, output = repl_env

        # Act - should not crash
        engine.dispatch("cap.stop")

    def test_parse_mode(self):
        """mode= accepts new/n and append/a, defaults to write, and returns None for junk."""
        from termapy.builtins.commands.cap import _parse_mode

        # Assert
        assert _parse_mode({"mode": "new"}) == "w"
        assert _parse_mode({"mode": "n"}) == "w"
        assert _parse_mode({"mode": "append"}) == "a"
        assert _parse_mode({"mode": "a"}) == "a"
        assert _parse_mode({}) == "w", "default is new"
        assert _parse_mode({"mode": "bad"}) is None


# ── /cap.wire ────────────────────────────────────────────────────────────────


class TestCapWire:
    """Verify the wrap-and-show-hex handler.

    The handler registers RX/TX observers via ``ctx.serial.rx_observer()`` /
    ``ctx.serial.tx_observer()``, dispatches the wrapped command, and emits
    a two-line hex+repr envelope.  Tests inject fake observer hooks
    so we control exactly which bytes "flow" during the dispatch.
    """

    def _wire_observers(self, ctx):
        """Replace ctx's private observer hooks with a recording pair.

        Returns the lists of registered RX/TX callbacks so the test
        can fire them to simulate bytes arriving / being sent.
        """
        rx_callbacks: list = []
        tx_callbacks: list = []
        ctx.serial._add_rx_observer = rx_callbacks.append
        ctx.serial._remove_rx_observer = lambda cb: (
            rx_callbacks.remove(cb) if cb in rx_callbacks else None
        )
        ctx.serial._add_tx_observer = tx_callbacks.append
        ctx.serial._remove_tx_observer = lambda cb: (
            tx_callbacks.remove(cb) if cb in tx_callbacks else None
        )
        return rx_callbacks, tx_callbacks

    def test_wire_no_args_fails_with_usage(self, repl_env):
        """/cap.wire needs a command to wrap; bare is a usage error."""
        # Arrange
        engine, _, _, _ = repl_env

        # Act
        result = engine.dispatch("cap.wire")

        # Assert
        assert result.success is False, "/cap.wire requires args"
        assert "Usage" in result.error, "error names usage"

    def test_wire_envelope_shape(self, repl_env):
        """The data envelope carries byte counts, hex and decoded text both ways; the value is the RX hex."""
        # Arrange
        engine, _, _, _ = repl_env
        ctx = engine.ctx
        rx_cbs, tx_cbs = self._wire_observers(ctx)
        # Replace ctx.dispatch so it fires observers to simulate bytes
        # flowing during the wrapped command.
        from termapy.plugins import CmdResult

        def fake_dispatch(cmd):
            for cb in tx_cbs:
                cb(b"AT+VER\r")
            for cb in rx_cbs:
                cb(b"VER=1.2.3\r\n")
            return CmdResult.ok(value="")

        ctx.dispatch = fake_dispatch

        # Act
        result = engine.dispatch("cap.wire cmd=AT+VER")

        # Assert -- 7-byte TX ("AT+VER\r"), 11-byte RX ("VER=1.2.3\r\n")
        assert result.value == "5645523D312E322E330D0A", "the scalar is the reply's bytes"
        envelope = result.data
        assert envelope["tx_bytes"] == 7, "TX byte count"
        assert envelope["rx_bytes"] == 11, "RX byte count"
        assert envelope["tx_hex"] == "41542B5645520D", "TX hex, uppercase"
        assert envelope["rx_hex"] == "5645523D312E322E330D0A", "RX hex, uppercase"
        assert envelope["tx_text"] == "AT+VER\r", "TX decoded"
        assert envelope["rx_text"] == "VER=1.2.3\r\n", "RX decoded"

    def test_wire_renders_hex_and_repr(self, repl_env):
        """Display shows hex plus repr() so CR and LF are visible for line-ending debugging."""
        # Arrange
        engine, _, _, output = repl_env
        ctx = engine.ctx
        rx_cbs, tx_cbs = self._wire_observers(ctx)
        from termapy.plugins import CmdResult

        def fake_dispatch(cmd):
            for cb in tx_cbs:
                cb(b"x\r")
            for cb in rx_cbs:
                cb(b"y\r\n")
            return CmdResult.ok(value="")

        ctx.dispatch = fake_dispatch

        # Act
        engine.dispatch("cap.wire cmd=x")

        # Assert -- TX line has hex AND a Python repr() that exposes
        # non-printing characters as escape sequences (the canonical
        # use case for /cap.wire is line-ending debugging).
        rendered = "\n".join(t for t, _ in output)
        assert "78 0D" in rendered, "TX bytes shown as uppercase hex"
        assert "79 0D 0A" in rendered, "RX bytes shown as uppercase hex"
        assert r"'x\r'" in rendered, "TX shown via repr() so \\r is visible"
        assert r"'y\r\n'" in rendered, "RX shown via repr() so \\r\\n is visible"

    def test_wire_no_traffic_renders_empty_envelope_with_warning(self, repl_env):
        """No bytes still yields a 0-byte TX/RX envelope plus a no-traffic warning."""
        # Arrange -- dispatch happens but no bytes flow (dispatched
        # something that doesn't touch serial, e.g. /help).  The output
        # should be a structured envelope (TX/RX lines with 0 bytes)
        # plus a yellow warning header -- the empty envelope is itself
        # the diagnostic.
        engine, _, _, output = repl_env
        ctx = engine.ctx
        self._wire_observers(ctx)
        from termapy.plugins import CmdResult

        ctx.dispatch = lambda cmd: CmdResult.ok(value="")

        # Act
        result = engine.dispatch("cap.wire cmd=help")

        # Assert
        rendered = "\n".join(t for t, _ in output)
        assert "no wire traffic" in rendered.lower(), "warning header present"
        assert "TX (  0)" in rendered, "TX line rendered with 0-byte count"
        assert "RX (  0)" in rendered, "RX line rendered with 0-byte count"
        envelope = result.data
        assert envelope["tx_bytes"] == 0, "zero TX"
        assert envelope["rx_bytes"] == 0, "zero RX"

    def test_wire_releases_observers_on_exception(self, repl_env):
        """Observers unregister even if the wrapped command raises; later traffic stays untapped."""
        # Arrange -- dispatch raises mid-block; observers must still be
        # unregistered so subsequent commands aren't tapped.
        engine, _, _, _ = repl_env
        ctx = engine.ctx
        rx_cbs, tx_cbs = self._wire_observers(ctx)

        def boom_dispatch(cmd):
            raise RuntimeError("simulated handler crash")

        ctx.dispatch = boom_dispatch

        # Act -- wrapping dispatch is the engine.dispatch that runs
        # /cap.wire; the handler's BoundaryException-protected layer
        # swallows the exception and returns a fail result.
        engine.dispatch("cap.wire cmd=AT+CRASH")

        # Assert -- whatever the result, observers must have been
        # released.  This is the whole point of the with-block.
        assert rx_cbs == [], "RX observer released even on exception"
        assert tx_cbs == [], "TX observer released even on exception"

    @pytest.mark.timing
    def test_wire_wait_gap_zero_skips_settle_loop(self, repl_env):
        """wait_gap=0ms skips the idle-settle loop, returning well under the 50 ms default."""
        # Arrange -- wait_gap=0 disables the settle loop so the handler
        # returns as soon as dispatch does.  Useful as a fast path when
        # the caller doesn't care about async response settling.
        import time as _time

        engine, _, _, _ = repl_env
        ctx = engine.ctx
        rx_cbs, tx_cbs = self._wire_observers(ctx)
        from termapy.plugins import CmdResult

        ctx.dispatch = lambda cmd: CmdResult.ok(value="")

        # Act -- with wait_gap=0, total wall time should be well under
        # the default 50ms idle gap (no settle loop runs).  Note the
        # canonical arg order: parameters first, cmd= last as the
        # rest-keyword that consumes everything to end of line.
        t0 = _time.monotonic()
        result = engine.dispatch("cap.wire wait_gap=0ms cmd=AT+VER")
        elapsed_ms = (_time.monotonic() - t0) * 1000

        # Assert -- handler exited immediately; no 50ms settle penalty.
        assert result.success is True, "wait_gap=0 dispatches successfully"
        assert elapsed_ms < 30, f"wait_gap=0 should skip the settle loop (took {elapsed_ms:.1f}ms)"

    def test_wire_invalid_wait_gap_fails(self, repl_env):
        """An unparseable wait_gap= fails and the error names the argument."""
        # Arrange
        engine, _, _, _ = repl_env

        # Act
        result = engine.dispatch("cap.wire wait_gap=garbage cmd=AT+VER")

        # Assert
        assert result.success is False, "invalid wait_gap rejected"
        assert "wait_gap" in result.error, "error names the bad arg"


# -- /cap.text with mock start_capture ------------------------------------


class TestCapTextHandler:
    def test_cap_text_starts_capture(self, repl_env):
        """/cap.text starts one text-mode capture with timeout= parsed to seconds."""
        # Arrange
        engine, _, _, output = repl_env
        captures = []
        engine.ctx.internal.start_capture = lambda **kw: captures.append(kw) or True

        # Act
        engine.dispatch("cap.text log.txt timeout=3s")

        # Assert
        assert len(captures) == 1
        assert captures[0]["mode"] == "text"
        assert captures[0]["duration"] == 3.0

    def test_cap_text_with_mode_append(self, repl_env):
        """mode=append reaches start_capture as file mode 'a'."""
        # Arrange
        engine, _, _, output = repl_env
        captures = []
        engine.ctx.internal.start_capture = lambda **kw: captures.append(kw) or True

        # Act
        engine.dispatch("cap.text log.txt timeout=5s mode=append")

        # Assert
        assert captures[0]["file_mode"] == "a"


# -- /cap.struct with mock start_capture -----------------------------------


class TestCapStructHandler:
    def test_cap_struct_starts_capture(self, repl_env):
        """/cap.struct starts a binary capture whose record size comes from the fmt spec."""
        # Arrange
        engine, _, _, output = repl_env
        captures = []
        engine.ctx.internal.start_capture = lambda **kw: captures.append(kw) or True

        # Act
        engine.dispatch("cap.struct data.csv fmt=Val:U1-2 records=50")

        # Assert
        assert len(captures) == 1
        assert captures[0]["mode"] == "bin"
        assert len(captures[0]["columns"]) == 1, "one column"
        assert captures[0]["record_size"] == 2, "U1-2 = 2 bytes"

    def test_cap_struct_with_cmd(self, repl_env):
        """The capture is armed before cmd= is sent, once each, with cmd='s spaces intact."""
        # Arrange -- one shared log so the order of the two calls is visible.
        engine, _, _, output = repl_env
        events = []
        engine.ctx.internal.start_capture = lambda **kw: events.append(("capture", None)) or True
        engine.ctx.dispatch = lambda cmd: events.append(("dispatch", cmd))
        engine.ctx.serial.drain = lambda: None

        # Act
        engine.dispatch("cap.struct data.csv fmt=Val:U1-2 records=50 cmd=AT+DUMP 50")

        # Assert
        expected = [("capture", None), ("dispatch", "AT+DUMP 50")]
        assert events == expected, (
            "capture armed first, so the response cannot arrive before it listens"
        )

    def test_cap_struct_invalid_fmt(self, repl_env):
        """A malformed fmt= spec produces an 'invalid' error message."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("cap.struct data.csv fmt=INVALID records=50")

        # Assert
        assert any("Invalid format" in t.lower() or "invalid" in t.lower() for t, _ in output)

    def test_cap_struct_refuses_a_wildcard_column(self, repl_env):
        """fmt=D:H2-* fails at the command: a record has no variable-length column (it used to become one byte)."""
        # Arrange
        engine, _, _, output = repl_env
        captures = []
        engine.ctx.internal.start_capture = lambda **kw: captures.append(kw) or True

        # Act
        engine.dispatch("cap.struct data.csv fmt=Hdr:H1 D:H2-* records=5")

        # Assert
        assert captures == [], "nothing started"
        assert any("D is variable-length" in text for text, _ in output), "the column is named"

    def test_cap_struct_counts_the_crc_in_the_record(self, repl_env):
        """fmt=Val:U1-2 CRC:crc16-modbus sizes the record at 4, so the CRC bytes are not read as the next record's Val."""
        # Arrange
        engine, _, _, output = repl_env
        captures = []
        engine.ctx.internal.start_capture = lambda **kw: captures.append(kw) or True

        # Act
        engine.dispatch("cap.struct data.csv fmt=Val:U1-2 CRC:crc16-modbus records=5")

        # Assert
        assert captures[0]["record_size"] == 4, "two data bytes plus a two-byte CRC"

    def test_cap_struct_refuses_a_spec_without_bytes(self, repl_env):
        """fmt=X:H names no byte, so there is no record size; the guard was unreachable before."""
        # Arrange
        engine, _, _, output = repl_env
        captures = []
        engine.ctx.internal.start_capture = lambda **kw: captures.append(kw) or True

        # Act
        engine.dispatch("cap.struct data.csv fmt=X:H records=5")

        # Assert
        assert captures == [], "nothing started"
        assert any("no byte references" in text for text, _ in output)

    def test_cap_struct_refuses_a_register_field(self, repl_env):
        """fmt=ON:B.15 fails at the command, before a capture whose decode would raise on the reader path."""
        # Arrange
        engine, _, _, output = repl_env
        captures = []
        engine.ctx.internal.start_capture = lambda **kw: captures.append(kw) or True

        # Act
        engine.dispatch("cap.struct data.csv fmt=ON:B.15 records=1")

        # Assert
        assert captures == [], "no capture is armed for a spec it cannot decode"
        assert any("no byte range" in text for text, _ in output), "the error names the problem"

    @pytest.mark.parametrize(
        "line",
        [
            "cap.text log.txt timeout=1s cmd=AT",
            "cap.bin data.bin bytes=4 cmd=AT",
            "cap.struct data.csv fmt=Val:U1-2 records=1 cmd=AT",
        ],
    )
    def test_capture_that_did_not_start_is_an_error(self, repl_env, line):
        """A refused start fails the command and never sends cmd= (it used to report success)."""
        # Arrange -- the frontend refuses (unopenable path, capture already active)
        engine, _, _, _ = repl_env
        engine.ctx.internal.start_capture = lambda **kw: False
        sent: list[str] = []
        engine.ctx.dispatch = lambda cmd: sent.append(cmd)
        engine.ctx.serial.drain = lambda: None

        # Act
        result = engine.dispatch(line)

        # Assert
        assert result.success is False, "a capture that did not start is not a success"
        assert result.error == "Capture not started.", result.error
        assert sent == [], "cmd= is not sent when nothing is listening for the reply"

    def test_cap_struct_must_specify_size(self, repl_env):
        """fmt= without records= or bytes= errors, naming both ways to size the capture."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("cap.struct data.csv fmt=Val:U1-2")

        # Assert
        assert any("records=N" in t or "bytes=N" in t for t, _ in output)


# -- /exit ----------------------------------------------------------------


class TestExit:
    def test_exit_calls_exit_app(self, repl_env):
        """/exit goes through the UI exit_app hook exactly once, so each frontend owns shutdown."""
        # Arrange
        engine, _, _, output = repl_env
        exited = []
        engine.ctx.ui.exit_app = lambda: exited.append(True)

        # Act
        engine.dispatch("exit")

        # Assert
        assert len(exited) == 1, "exit_app called"


# -- /confirm -------------------------------------------------------------


class TestConfirm:
    def test_confirm_yes_continues(self, repl_env):
        """A Yes answer prints no 'Canceled' line, so the script carries on."""
        # Arrange
        engine, _, _, output = repl_env
        engine.ctx.ui.confirm = lambda msg: True  # user clicks Yes

        # Act
        engine.dispatch("confirm Are you sure?")

        # Assert - no "Canceled" message, script_stop not called
        assert not any("Canceled" in t for t, _ in output)

    def test_confirm_cancel_stops_script(self, repl_env):
        """Cancel prints 'Canceled' and sets the script stop event."""
        # Arrange
        engine, _, _, output = repl_env
        engine.ctx.ui.confirm = lambda msg: False  # user clicks Cancel

        # Act
        engine.dispatch("confirm Are you sure?")

        # Assert
        assert any("Canceled" in t for t, _ in output), "shows canceled"
        assert engine._script_stop.is_set(), "script stop triggered"

    def test_confirm_default_message(self, repl_env):
        """Bare /confirm asks 'Continue?'."""
        # Arrange
        engine, _, _, output = repl_env
        messages = []
        engine.ctx.ui.confirm = lambda msg: messages.append(msg) or True

        # Act
        engine.dispatch("confirm")

        # Assert
        assert messages == ["Continue?"], "default message"

    def test_confirm_custom_message(self, repl_env):
        """The full argument text, spaces and all, becomes the dialog prompt."""
        # Arrange
        engine, _, _, output = repl_env
        messages = []
        engine.ctx.ui.confirm = lambda msg: messages.append(msg) or True

        # Act
        engine.dispatch("confirm Deploy to production?")

        # Assert
        assert messages == ["Deploy to production?"], "custom message"


# -- /cfg (read operations) -----------------------------------------------


class TestCfgRead:
    def test_cfg_file_root_file(self, repl_env):
        """A name in the cfg folder root prints its lines and returns the file text as value."""
        # Arrange -- a file in the cfg folder root
        engine, _, config_path, output = repl_env
        root_file = Path(config_path).parent / "dev.history"
        root_file.write_text("ping\nport.list", encoding="utf-8")

        # Act
        result = engine.dispatch("cfg.file dev.history")

        # Assert
        texts = [text for text, _ in output]
        assert any("port.list" in text for text in texts), "file lines printed"
        assert result.value == "ping\nport.list", "value carries file text"

    def test_cfg_file_subfolder_file(self, repl_env):
        """Names resolve relative to the cfg folder, so run/x.run reaches a subfolder file."""
        # Arrange -- names resolve relative to the root; subfolders allowed
        engine, _, config_path, output = repl_env
        sub = Path(config_path).parent / "run"
        sub.mkdir(exist_ok=True)
        (sub / "x.run").write_text("/ping", encoding="utf-8")

        # Act
        result = engine.dispatch("cfg.file run/x.run")

        # Assert
        assert result.value == "/ping", "subfolder file printed via root-relative name"

    def test_cfg_file_refuses_traversal(self, repl_env):
        """A '..' path is refused for every frontend; the cfg folder is a root jail."""
        # Arrange
        engine, _, _, output = repl_env

        # Act -- .. must be refused for EVERY frontend (root-jail)
        result = engine.dispatch("cfg.file ../secrets.txt")

        # Assert
        assert result.success is False, "traversal refused"
        assert "relative to the config folder" in result.error, "clear refusal"

    def test_cfg_file_refuses_absolute(self, repl_env):
        """A path absolute on the running platform is refused by the same root jail."""
        # Arrange -- "absolute" is platform-dependent: "C:/Windows/win.ini" is
        # absolute on Windows but an ordinary relative name on POSIX, where the
        # guard then falls through to "File not found".  Build a path that is
        # genuinely absolute wherever the suite runs (anchor is "C:\\" on
        # Windows, "/" on POSIX).
        engine, _, _, output = repl_env
        absolute = Path(Path.cwd().anchor) / "Windows" / "win.ini"

        # Act
        result = engine.dispatch(f"cfg.file {absolute}")

        # Assert
        assert result.success is False, "absolute path refused"
        assert "relative to the config folder" in result.error, "clear refusal"

    def test_cfg_file_missing_file(self, repl_env):
        """A missing name fails with the standard 'File not found: <name>' phrasing."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        result = engine.dispatch("cfg.file nope.txt")

        # Assert
        assert result.success is False, "missing file fails"
        assert result.error == "File not found: nope.txt", "standard phrasing"

    @pytest.mark.rule("state-answered-by-gate")
    def test_cfg_file_without_a_config_is_the_gates_answer(self, repl_env):
        """/cfg.file declares config_loaded, so with none the gate answers, not the handler."""
        # Arrange
        engine, _, _, _ = repl_env
        engine.ctx.config_path = ""

        # Act
        result = engine.dispatch("cfg.file dev.history")

        # Assert
        assert (result.success, result.error) == (False, STATE_MESSAGES["config_loaded"])

    def test_cfg_dump_with_a_name_points_at_cfg_file(self, repl_env):
        """/cfg.dump prints the config in memory only; a name is a usage error naming /cfg.file.

        Until 2026-10-16 a name printed a file from the config folder, the
        one form of /cfg.dump that needed a config.
        """
        # Arrange
        engine, _, _, _ = repl_env

        # Act
        result = engine.dispatch("cfg.dump dev.history")

        # Assert
        assert result.success is False, "a name is not /cfg.dump's grammar"
        assert "cfg.file <name>" in result.error, (
            f"the error names the command to use: {result.error}"
        )

    def test_cfg_dump_shows_all(self, repl_env):
        """Bare /cfg.dump prints every key, since bare /cfg now opens the picker instead."""
        # Arrange -- bare /cfg now opens the Cfg picker (TUI) or shows
        # /help cfg (CLI); /cfg.dump is the explicit "print every key"
        # path that this test guards.
        engine, cfg, _, output = repl_env

        # Act
        engine.dispatch("cfg.dump")

        # Assert - should list config keys
        texts = [text for text, _ in output]
        assert any("port" in text for text in texts), "shows port key"
        assert any("baud_rate" in text or "115200" in text for text in texts), "shows baud_rate"

    def test_cfg_specific_key(self, repl_env):
        """/cfg port finds the value even though port lives under the nested serial block."""
        # Arrange
        engine, cfg, _, output = repl_env

        # Act
        engine.dispatch("cfg port")

        # Assert
        texts = [text for text, _ in output]
        assert any("COM4" in text for text in texts), "shows port value"

    def test_cfg_unknown_key(self, repl_env):
        """An unknown key reports an error rather than printing nothing."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("cfg nonexistent_key")

        # Assert
        texts = [text for text, _ in output]
        assert any(
            "not found" in text.lower() or "unknown" in text.lower() for text in texts
        )  # error message

    def test_cfg_info(self, repl_env):
        """/cfg.info runs on the minimal fixture and prints something -- a smoke check only."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("cfg.info")

        # Assert - should output something about the config
        assert len(output) > 0, "produced some output"


class TestCfgHandlerValues:
    """Every ``/cfg`` write/read path must populate ``CmdResult.value``
    so ``$(X) = /cfg.silent KEY`` captures the value.  These tests
    would have failed before fix/cmdresult-value-gaps -- the handlers
    returned bare ``CmdResult.ok()``.
    """

    def test_cfg_get_returns_value(self, repl_env):
        """/cfg <key> returns the value as a string for $(X) capture."""
        # Arrange / Act
        engine, _, _, _ = repl_env
        result = engine.dispatch("cfg port")

        # Assert
        assert result.value == "COM4", "/cfg <key> returns the current value as a string"

    def test_cfg_set_returns_new_value(self, repl_env):
        """/cfg sets without confirmation and returns the new value as a string."""
        # Arrange
        engine, _, _, _ = repl_env

        # Act -- /cfg changes without confirmation
        result = engine.dispatch("cfg baud_rate 9600")

        # Assert
        assert result.value == 9600, "/cfg returns the new value (mirrors echo/verbose)"

    def test_cfg_set_unchanged_returns_existing_value(self, repl_env):
        """Setting a key to its current value still returns that value, not None."""
        # Arrange -- /cfg key value where value matches current returns
        # the existing value so scripting always gets a string back.
        engine, _, _, _ = repl_env

        # Act
        result = engine.dispatch("cfg baud_rate 115200")

        # Assert
        assert result.value == 115200, (
            "/cfg key value: same value still returns the value, not None"
        )

    def test_cfg_list_empty_returns_empty_string(self, tmp_path, monkeypatch):
        """An empty cfg folder lists as '' so captures never get None."""
        # Arrange -- point cfg_dir at an empty tmp tree
        from termapy.builtins.commands import cfg as cfg_mod

        empty = tmp_path / "empty_cfg_dir"
        empty.mkdir()
        monkeypatch.setattr(cfg_mod, "cfg_dir", lambda: empty)

        cfg = {"port": "COM4", "baud_rate": 115200, "echo": False, "eol": "\r"}
        config_path = tmp_path / "test.cfg"
        config_path.write_text(json.dumps(cfg))
        output = []
        engine = ReplEngine(cfg, str(config_path), lambda t, c=None: output.append((t, c)))

        # Act
        result = engine.dispatch("cfg.list")

        # Assert
        assert result.value == 0, "an empty config dir counts none"

    def test_cfg_list_populated_returns_joined_names(
        self,
        tmp_path,
        monkeypatch,
    ):
        """Each config appears by name, the word /cfg.load takes, as a record; the value counts them."""
        # Arrange
        from termapy.builtins.commands import cfg as cfg_mod

        cfgs = tmp_path / "cfgs"
        (cfgs / "alpha").mkdir(parents=True)
        (cfgs / "alpha" / "alpha.cfg").write_text("{}")
        (cfgs / "beta").mkdir()
        (cfgs / "beta" / "beta.cfg").write_text("{}")
        monkeypatch.setattr(cfg_mod, "cfg_dir", lambda: cfgs)

        cfg = {"port": "COM4", "baud_rate": 115200, "echo": False, "eol": "\r"}
        config_path = tmp_path / "test.cfg"
        config_path.write_text(json.dumps(cfg))
        output = []
        engine = ReplEngine(cfg, str(config_path), lambda t, c=None: output.append((t, c)))

        # Act
        result = engine.dispatch("cfg.list")

        # Assert
        names = sorted(record["name"] for record in result.data)
        assert names == ["alpha", "beta"], "both configs, by name, in the records"
        assert result.value == 2, "the value is the count"

    @pytest.mark.rule("port-display")
    def test_cfg_list_shows_the_device_a_serial_number_names(self, tmp_path, monkeypatch):
        """The PORT column is the device a serial number resolves to; the record keeps the spec and adds the device."""
        # Arrange -- one config named by serial number, the demo fleet attached
        cfgs = tmp_path / "cfgs"
        (cfgs / "bench").mkdir(parents=True)
        (cfgs / "bench" / "bench.cfg").write_text(
            json.dumps({VERSION_KEY: CURRENT_CONFIG_VERSION, "serial": {"port": "A1B2C3D4"}})
        )
        monkeypatch.setenv("TERMAPY_CFG_DIR", str(cfgs))
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        cfg = {"port": "COM4", "baud_rate": 115200, "echo": False, "eol": "\r"}
        config_path = tmp_path / "test.cfg"
        config_path.write_text(json.dumps(cfg))
        output: list[tuple[str, str | None]] = []
        engine = ReplEngine(cfg, str(config_path), lambda t, c=None: output.append((t, c)))

        # Act
        result = engine.dispatch("cfg.list")
        table = [text for text, _ in output]
        output.clear()
        engine.dispatch("cfg.list --json")
        envelope = json.loads(next(text for text, _ in output if text.lstrip().startswith("{")))

        # Assert
        (record,) = result.data
        assert record["port"] == "A1B2C3D4", "the record keeps the file's spelling as port"
        assert record["device"] == "COM3", "and carries the device it resolves to"
        assert any("COM3" in line and "A1B2C3D4" not in line for line in table), (
            "the PORT column shows the device, never the serial number"
        )
        assert envelope["data"][0]["device"] == "COM3", "the JSON answer carries the device"
        assert envelope["data"][0]["port"] == "A1B2C3D4", "and the spec, so an agent sees both"

    def test_cfg_list_json_keeps_a_title_the_table_hides(self, tmp_path, monkeypatch):
        """A config titled with its own name: --json carries the title, the TITLE column leaves it blank.

        The JSON said ``"title": ""``, the display rule applied to the data
        (review 2026-11-26, F22).
        """
        # Arrange
        cfgs = tmp_path / "cfgs"
        (cfgs / "lab").mkdir(parents=True)
        (cfgs / "lab" / "lab.cfg").write_text(
            json.dumps({VERSION_KEY: CURRENT_CONFIG_VERSION, "title": "Lab"})
        )
        monkeypatch.setenv("TERMAPY_CFG_DIR", str(cfgs))
        cfg = {"port": "COM4", "baud_rate": 115200, "echo": False, "eol": "\r"}
        config_path = tmp_path / "test.cfg"
        config_path.write_text(json.dumps(cfg))
        output: list[tuple[str, str | None]] = []
        engine = ReplEngine(cfg, str(config_path), lambda t, c=None: output.append((t, c)))

        # Act
        engine.dispatch("cfg.list")
        table = [text for text, _ in output]
        output.clear()
        engine.dispatch("cfg.list --json")
        envelope = json.loads(next(text for text, _ in output if text.lstrip().startswith("{")))

        # Assert
        assert envelope["data"][0]["title"] == "Lab", "the JSON holds the title as written"
        assert not any("Lab" in line for line in table), "the table never echoes the name"

    def test_cfg_list_json_says_null_for_an_absent_port_and_title(self, tmp_path, monkeypatch):
        """A config with no port and no title lists them as null, as the port records do, never ""."""
        # Arrange
        cfgs = tmp_path / "cfgs"
        (cfgs / "bare").mkdir(parents=True)
        (cfgs / "bare" / "bare.cfg").write_text(
            json.dumps({VERSION_KEY: CURRENT_CONFIG_VERSION, "serial": {"port": ""}})
        )
        monkeypatch.setenv("TERMAPY_CFG_DIR", str(cfgs))
        cfg = {"port": "COM4", "baud_rate": 115200, "echo": False, "eol": "\r"}
        config_path = tmp_path / "test.cfg"
        config_path.write_text(json.dumps(cfg))
        engine = ReplEngine(cfg, str(config_path), lambda t, c=None: None)

        # Act
        result = engine.dispatch("cfg.list")

        # Assert
        actual = [(record["port"], record["title"], record["device"]) for record in result.data]
        assert actual == [(None, None, None)], "nothing is null"


# -- /repeat ----------------------------------------------------------------


class TestRepeat:
    @pytest.mark.rule("plugin-never-clears-stop")
    def test_inside_a_paste_repeat_leaves_the_stop_to_the_paste(self, cli):
        """An Escape during a paste stops a pasted /repeat at once and stays set, so the paste ends too."""
        # Arrange -- a paste is sending lines, and Escape has asked for a stop
        stop = cli.repl._script_stop
        cli.repl.pasting = True
        stop.set()
        try:
            # Act
            result = cli.repl.dispatch_full("/repeat count=3 cmd=/print x")

            # Assert
            assert result.value == 0, "it cleared the stop and ran all three"
            assert stop.is_set(), "the paste still sees the stop and ends"
        finally:
            cli.repl.pasting = False
            stop.clear()

    def test_missing_count(self, repl_env):
        """count= is required; omitting it names the missing parameter."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("repeat cmd=AT")

        # Assert - error about missing count
        actual = [t for t, _ in output]
        assert any("missing required parameter 'count'" in t for t in actual), (
            f"expected missing-count error, got: {actual}"
        )

    def test_missing_cmd(self, repl_env):
        """cmd= is required; omitting it is a usage error."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("repeat count=3")

        # Assert - error about missing cmd
        actual = [t for t, _ in output]
        assert any("Usage:" in t for t in actual), f"expected 'Usage:' error, got: {actual}"

    def test_count_not_integer(self, repl_env):
        """A non-numeric count= is rejected as not an integer."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("repeat count=abc cmd=AT")

        # Assert - error about non-integer count
        actual = [t for t, _ in output]
        assert any("integer" in t for t in actual), f"expected 'integer' error, got: {actual}"

    def test_count_zero(self, repl_env):
        """count=0 is below the minimum of 1 and is rejected."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("repeat count=0 cmd=AT")

        # Assert - error about count below the minimum
        actual = [t for t, _ in output]
        assert any(">= 1" in t for t in actual), f"expected '>= 1' error, got: {actual}"

    def test_count_negative(self, repl_env):
        """A negative count= is rejected by the same >= 1 bound as zero."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("repeat count=-1 cmd=AT")

        # Assert - error about count below the minimum
        actual = [t for t, _ in output]
        assert any(">= 1" in t for t in actual), f"expected '>= 1' error, got: {actual}"

    def test_invalid_delay(self, repl_env):
        """An unparseable delay= is rejected as an invalid duration."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        engine.dispatch("repeat count=1 delay=bogus cmd=AT")

        # Assert - error about invalid delay
        actual = [t for t, _ in output]
        assert any("duration" in t.lower() or "invalid" in t.lower() for t in actual), (
            f"expected duration/invalid error, got: {actual}"
        )

    def test_dispatches_n_times(self, repl_env):
        """cmd= is dispatched exactly count times, verbatim each time."""
        # Arrange
        engine, _, _, output = repl_env
        dispatched = []
        engine.ctx.dispatch = lambda cmd: dispatched.append(cmd)

        # Act
        engine.dispatch("repeat count=3 cmd=AT+TEMP")

        # Assert - command dispatched 3 times
        assert dispatched == ["AT+TEMP", "AT+TEMP", "AT+TEMP"], (
            f"expected 3 dispatches, got: {dispatched}"
        )

    def test_sets_iteration_variable(self, repl_env):
        """REPEAT_N holds the 1-based iteration number while each command runs."""
        # Arrange
        from termapy.variables import user_vars

        engine, _, _, output = repl_env
        users = user_vars(engine.ctx)
        seen_values = []
        engine.ctx.dispatch = lambda cmd: seen_values.append(users.get("REPEAT_N"))

        # Act
        engine.dispatch("repeat count=3 cmd=AT")

        # Assert - variable was 1, 2, 3 during iterations
        assert seen_values == ["1", "2", "3"], (
            f"expected iteration values ['1','2','3'], got: {seen_values}"
        )

    def test_custom_variable_name(self, repl_env):
        """var= renames the iteration variable; it still counts from 1."""
        # Arrange
        from termapy.variables import user_vars

        engine, _, _, output = repl_env
        users = user_vars(engine.ctx)
        seen_values = []
        engine.ctx.dispatch = lambda cmd: seen_values.append(users.get("I"))

        # Act
        engine.dispatch("repeat count=2 var=I cmd=AT")

        # Assert - custom variable name used
        assert seen_values == ["1", "2"], f"expected var=I values ['1','2'], got: {seen_values}"

    def test_variable_cleaned_up(self, repl_env):
        """The iteration variable is removed once the loop finishes."""
        # Arrange
        from termapy.variables import user_vars

        engine, _, _, output = repl_env
        users = user_vars(engine.ctx)
        engine.ctx.dispatch = lambda cmd: None

        # Act
        engine.dispatch("repeat count=2 cmd=AT")

        # Assert - variable removed after repeat
        assert "REPEAT_N" not in users, (
            f"REPEAT_N should be cleaned up, but the variables contain: {users}"
        )

    def test_variable_cleaned_up_on_error(self, repl_env):
        """The iteration variable is removed even when a dispatched command raises."""
        # Arrange
        from termapy.variables import user_vars

        engine, _, _, output = repl_env
        users = user_vars(engine.ctx)

        def boom(cmd):
            raise RuntimeError("dispatch error")

        engine.ctx.dispatch = boom

        # Act - handler should not crash the engine
        engine.dispatch("repeat count=2 cmd=AT")

        # Assert - variable cleaned up even on error
        assert "REPEAT_N" not in users, (
            f"REPEAT_N should be cleaned up after error, but the variables contain: {users}"
        )

    def test_completes_silently(self, repl_env):
        """A finished loop prints no summary of its own; the commands speak for themselves."""
        # Arrange
        engine, _, _, output = repl_env
        engine.ctx.dispatch = lambda cmd: None

        # Act
        engine.dispatch("repeat count=5 cmd=AT")

        # Assert - no output from repeat itself (commands produce their own output)
        actual = [t for t, _ in output]
        assert not any("Repeated" in t for t in actual), (
            f"repeat should complete silently, got: {actual}"
        )

    def test_stoppable_via_event(self, repl_env):
        """Setting the script stop event ends the loop early and reports progress as 2/10."""
        # Arrange
        from threading import Event

        engine, _, _, output = repl_env
        stop_event = Event()
        engine.ctx.internal.script_stop_event = stop_event
        dispatched = []

        def dispatch_and_stop(cmd):
            dispatched.append(cmd)
            if len(dispatched) == 2:
                stop_event.set()  # stop after 2nd iteration

        engine.ctx.dispatch = dispatch_and_stop

        # Act
        engine.dispatch("repeat count=10 cmd=AT")

        # Assert - stopped after 2 iterations, not all 10
        assert len(dispatched) == 2, f"expected 2 dispatches before stop, got: {len(dispatched)}"
        actual = [t for t, _ in output]
        assert any("2/10" in t for t in actual), f"expected '2/10' in stop message, got: {actual}"

    def test_stoppable_during_delay(self, repl_env):
        """A stop during delay= wakes the loop at once instead of sleeping out the delay."""
        # Arrange
        from threading import Event

        engine, _, _, output = repl_env
        stop_event = Event()
        engine.ctx.internal.script_stop_event = stop_event
        dispatched = []

        def dispatch_and_stop(cmd):
            dispatched.append(cmd)
            stop_event.set()  # stop after 1st iteration, during delay

        engine.ctx.dispatch = dispatch_and_stop

        # Act
        engine.dispatch("repeat count=100 delay=10s cmd=AT")

        # Assert - stopped during delay, not blocked for 10s * 99
        assert len(dispatched) == 1, f"expected 1 dispatch before stop, got: {len(dispatched)}"
        actual = [t for t, _ in output]
        assert any("1/100" in t for t in actual), f"expected '1/100' in stop message, got: {actual}"


# -- /port.chip.list ---------------------------------------------------------


class TestPortChipList:
    """/port.chip.list dumps the USB-serial chip lookup table."""

    def test_records_carry_the_ids_as_ints(self, repl_env):
        """Each record has the six chip fields under the port facts' names, vid, pid and max_baud_rate as ints."""
        # Arrange
        engine, _, _, _ = repl_env

        # Act
        result = engine.dispatch("port.chip.list")

        # Assert
        record = result.data[0]
        assert set(record) == {"vid", "pid", "vid_pid", "chip", "speed", "max_baud_rate"}, (
            "every field, named as --ports and /port.chip name it"
        )
        assert all(isinstance(record[key], int) for key in ("vid", "pid", "max_baud_rate")), (
            "ints, not text"
        )
        assert record["speed"] == "Full-Speed", "the speed as a port's facts say it, never full"

    def test_a_part_that_is_no_uart_has_no_max_baud_rate(self, repl_env):
        """A bootloader's max_baud_rate is null and its cell a dash, as a port's facts have no limit for it."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        result = engine.dispatch("port.chip.list RP2040 bootloader")

        # Assert
        actual = [(record["chip"], record["max_baud_rate"]) for record in result.data]
        expected = [("Raspberry Pi RP2040 bootloader (RPI-RP2)", None)]
        assert actual == expected, "null, never the table's 0"
        assert any(text.rstrip().endswith("-") for text, _ in output), "the cell is a dash"

    def test_unfiltered_lists_many_chips(self, repl_env):
        """With no filter, a header and many rows print, and the value is the row count."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        result = engine.dispatch("port.chip.list")

        # Assert -- dumps a header, divider, at least a handful of rows.
        assert result.success, "list succeeds with no filter"
        texts = [text for text, _ in output]
        assert any("VID:PID" in text for text in texts), "header row printed"
        # Spot-check one well-known chip makes it into the dump.
        assert any("FT232R" in text for text in texts), "FTDI FT232R present"
        # Return value is the bare count for script capture, the records' length.
        assert result.value == len(result.data), "the value is the count, an int"
        assert result.value > 20, f"expected many chip rows, got {result.value}"

    def test_filter_narrows_output(self, repl_env):
        """A vendor filter keeps only matching rows, and the value is the match count."""
        # Arrange
        engine, _, _, output = repl_env

        # Act
        result = engine.dispatch("port.chip.list ftdi")

        # Assert -- only FTDI rows printed, the value is the match count.
        assert result.success, "filtered list succeeds"
        texts = [text for text, _ in output]
        chip_rows = [text for text in texts if ":" in text and "FTDI" in text]
        assert chip_rows, "at least one FTDI row rendered"
        # There are ~10 FTDI chips in the table.
        count = int(result.value)
        assert 5 <= count <= 25, f"expected roughly a dozen FTDI rows, got {count}"

    def test_filter_is_case_insensitive(self, repl_env):
        """An uppercase filter still matches mixed-case vendor names like SparkFun."""
        # Arrange
        engine, *_ = repl_env

        # Act -- uppercase filter should still match "SparkFun" in the table
        result = engine.dispatch("port.chip.list SPARK")

        # Assert
        assert result.success, "case-insensitive filter works"
        assert int(result.value) > 0, "entries found despite uppercase filter"

    @pytest.mark.rule("name-one-matcher")
    def test_no_matches_is_an_empty_table(self, repl_env):
        """No matches is still success, a 0 value and the table's empty line."""
        # Arrange
        engine, _, _, output = repl_env

        # Act -- a filter that matches nothing in the table
        result = engine.dispatch("port.chip.list __does_not_exist__")

        # Assert
        assert result.success, "no-match still returns ok"
        assert result.value == 0, f"0 on no matches, got: {result.value!r}"
        assert any("USB-serial chips - empty" in text for text, _ in output), (
            "the empty table says so, like every list"
        )

    def test_high_lists_the_high_speed_chips(self, repl_env):
        """The filter reads the speed column too, so /port.chip.list high finds what its help promises."""
        # Arrange
        engine, _, _, _ = repl_env

        # Act
        result = engine.dispatch("port.chip.list high")

        # Assert
        actual = int(result.value)
        assert actual > 0, "the high-speed chips are found by their speed"

    @pytest.mark.parametrize(
        ("pattern", "vid_pid"), [("0403", "0403:"), ("10c4:ea60", "10C4:EA60")]
    )
    def test_a_vid_pid_finds_its_chips(self, repl_env, pattern, vid_pid):
        """The filter reads the VID:PID column in either case, so /port.chip.list 0403 finds the FTDI chips."""
        # Arrange
        engine, _, _, _ = repl_env

        # Act
        result = engine.dispatch(f"port.chip.list {pattern}")

        # Assert
        records = result.data
        assert records, "the VID:PID column is searched"
        assert all(vid_pid in record["vid_pid"] for record in records), "and only those chips"


class TestPortHandlerValues:
    """The ``/port`` family used to drop ``CmdResult.value`` on every
    return, so scripts capturing port state ($(X) = /port.silent dtr)
    got ``None``.  These tests guard the value plumbing on the
    handlers fixed in fix/cmdresult-value-gaps.
    """

    def test_port_disconnect_returns_last_port_name(self, repl_env):
        """/port.disconnect returns the port that was in effect, so scripts can log it."""
        # Arrange
        engine, cfg, _, _ = repl_env
        cfg["serial"]["port"] = "COM4"

        # Act -- disconnect captures the name that was configured
        # before tearing the connection down so the script can record
        # which port just went away.
        result = engine.dispatch("port.disconnect")

        # Assert
        assert result.value == "COM4", "disconnect returns the port name in effect before the call"

    @pytest.mark.rule("table-value-is-count")
    def test_port_list_counts_the_ports(self, repl_env):
        """/port.list's value is the port count, one per record, whatever this machine has."""
        # Arrange
        engine, _, _, _ = repl_env

        # Act
        result = engine.dispatch("port.list")

        # Assert
        assert result.success, result.error
        assert result.value == len(result.data), "the count of the records, an int"


# -- /log.dump ------------------------------------------------------------


class TestLogDump:
    """Signed line-count scheme on /log.dump (shares scripting.select_lines)."""

    def _seed_log(self, engine, config_path, content: str) -> Path:
        """Write a session log and make it this frontend's (ctx.internal.session_log_path)."""
        log = Path(config_path).parent / "session.log"
        log.write_text(content, encoding="utf-8")
        engine.ctx.internal.session_log_path = lambda: log
        return log

    def test_full_dump_prints_all(self, repl_env):
        """Bare /log.dump covers the whole file and returns the line count as value."""
        # Arrange
        engine, cfg, config_path, output = repl_env
        self._seed_log(engine, config_path, "a\nb\nc\n")

        # Act
        output.clear()
        result = engine.dispatch("log.dump")

        # Assert
        assert result.success, "full dump succeeds"
        assert int(result.value) == 3, "value is the line count"

    def test_positive_n_prints_last_n(self, repl_env):
        """Positive N is a tail: the newest N lines print and older ones do not."""
        # Arrange
        engine, cfg, config_path, output = repl_env
        self._seed_log(engine, config_path, "a\nb\nc\nd\ne\n")

        # Act -- positive N is the most-recent N (tail)
        output.clear()
        result = engine.dispatch("log.dump 2")

        # Assert
        assert result.success, "tail-N succeeds"
        printed = [t for t, _ in output]
        actual = printed[-2:]
        expected = ["d", "e"]
        assert actual == expected, "+2 -> last 2 lines"
        assert "a" not in printed, "earlier lines suppressed"

    def test_negative_n_prints_first_n(self, repl_env):
        """Negative N is a head: the oldest N lines print and newer ones do not."""
        # Arrange
        engine, cfg, config_path, output = repl_env
        self._seed_log(engine, config_path, "a\nb\nc\nd\ne\n")

        # Act -- negative N is the oldest N (head)
        output.clear()
        result = engine.dispatch("log.dump -2")

        # Assert
        assert result.success, "head-N (negative) succeeds"
        printed = [t for t, _ in output]
        actual = printed[:2]
        expected = ["a", "b"]
        assert actual == expected, "-2 -> first 2 lines"
        assert "e" not in printed, "later lines suppressed"

    def test_zero_n_rejected(self, repl_env):
        """N=0 is ambiguous (-0 == 0), so it is rejected with the value named."""
        # Arrange
        engine, cfg, config_path, _output = repl_env
        self._seed_log(engine, config_path, "x\ny\n")

        # Act
        result = engine.dispatch("log.dump 0")

        # Assert
        assert not result.success, "0 is rejected (ambiguous, -0 == 0)"
        assert "0" in result.error, "error names the rejected value"

    def test_a_word_is_a_logs_name_and_an_unknown_one_fails(self, repl_env):
        """A word where N goes is a log's name: one the config has not is refused, never a silent full dump."""
        # Arrange
        engine, cfg, config_path, _output = repl_env
        self._seed_log(engine, config_path, "x\n")

        # Act
        result = engine.dispatch("log.dump notanumber")

        # Assert
        assert not result.success, "not dumped"
        assert result.error == "Unknown log: notanumber", "read as a name, and named back"


# -- /term.eol ------------------------------------------------------------


class TestTermEol:
    """/term.eol shows/sets the sent line ending via named tokens."""

    @pytest.mark.rule("setting-bare-queries")
    def test_bare_reports_default_cr(self, repl_env):
        """Bare /term.eol reports the CR default by token name, not the raw character."""
        # Arrange
        engine, _cfg, _path, _output = repl_env

        # Act
        result = engine.dispatch("term.eol")

        # Assert
        assert result.success, "bare /term.eol succeeds"
        assert result.value == "cr", "default line_ending \\r reports as cr"

    def test_set_crlf_persists_and_reports(self, repl_env):
        """Setting crlf writes CR LF to cfg eol, and a later bare query reads it back."""
        # Arrange
        engine, cfg, _path, _output = repl_env

        # Act -- set, then query
        set_result = engine.dispatch("term.eol crlf")
        show_result = engine.dispatch("term.eol")

        # Assert
        assert set_result.success, "set crlf succeeds"
        actual = cfg["eol"]
        assert actual == "\r\n", "crlf token sets line_ending to CRLF"
        assert show_result.value == "crlf", "subsequent query reports crlf"

    @pytest.mark.parametrize("token,expected", [("cr", "\r"), ("lf", "\n"), ("none", "")])
    def test_token_maps_to_line_ending(self, repl_env, token, expected):
        """Each named token (cr, lf, none) stores its exact byte sequence in cfg eol."""
        # Arrange
        engine, cfg, _path, _output = repl_env

        # Act
        engine.dispatch(f"term.eol {token}")

        # Assert
        actual = cfg["eol"]
        assert actual == expected, f"{token} -> {expected!r}"

    def test_unknown_token_rejected(self, repl_env):
        """An unknown token fails and the error names the bad token."""
        # Arrange
        engine, _cfg, _path, _output = repl_env

        # Act
        result = engine.dispatch("term.eol bogus")

        # Assert
        assert not result.success, "unknown token rejected"
        assert "bogus" in result.error, "error names the bad token"


# -- /term.eol.rx ---------------------------------------------------------


class TestTermInfo:
    """/term.info is a record answer: every toggle as data, on/off rows for a person."""

    def test_info_returns_each_toggle_as_a_boolean_that_follows_a_change(self, repl_env):
        """/term.info data reads a toggle as a boolean and the line ending as its token, and a second call sees a change."""
        # Arrange
        engine, _cfg, _path, _output = repl_env
        engine.dispatch("term.eol crlf")

        # Act
        before = engine.dispatch("term.info").data
        engine.dispatch("term.hex on")
        after = engine.dispatch("term.info").data

        # Assert
        assert (before["hex"], after["hex"]) == (False, True), (
            "hex is a boolean that follows /term.hex"
        )
        assert before["eol"] == "crlf", "the line ending is its token, not the raw characters"

    @pytest.mark.rule("value-is-scalar")
    def test_info_has_no_value(self, repl_env):
        """/term.info's settings are independent, so none is its value: a script reads one through its own command."""
        # Arrange
        engine, _cfg, _path, _output = repl_env

        # Act
        result = engine.dispatch("term.info")

        # Assert
        assert result.value is None, "no key=value summary of the data"


class TestTermEolRx:
    """/term.eol.rx shows/sets the receive-newline mode (auto/cr/lf/crlf)."""

    def test_bare_reports_default_auto(self, repl_env):
        """Bare /term.eol.rx reports auto when no receive mode is configured."""
        # Arrange
        engine, _cfg, _path, _output = repl_env

        # Act
        result = engine.dispatch("term.eol.rx")

        # Assert
        assert result.success, "bare /term.eol.rx succeeds"
        assert result.value == "auto", "default rx_newline reports as auto"

    def test_set_crlf_persists_and_reports(self, repl_env):
        """Setting crlf stores the token itself in cfg eol_rx; a bare query reads it back."""
        # Arrange
        engine, cfg, _path, _output = repl_env

        # Act
        set_result = engine.dispatch("term.eol.rx crlf")
        show_result = engine.dispatch("term.eol.rx")

        # Assert
        assert set_result.success, "set crlf succeeds"
        assert cfg["eol_rx"] == "crlf", "sets rx_newline cfg"
        assert show_result.value == "crlf", "subsequent query reports crlf"

    @pytest.mark.parametrize("mode", ["auto", "cr", "lf", "crlf"])
    def test_each_mode_accepted(self, repl_env, mode):
        """Every receive mode (auto, cr, lf, crlf) is accepted and stored as given."""
        # Arrange
        engine, cfg, _path, _output = repl_env

        # Act
        result = engine.dispatch(f"term.eol.rx {mode}")

        # Assert
        assert result.success, f"{mode} accepted"
        assert cfg["eol_rx"] == mode, f"rx_newline set to {mode}"

    def test_unknown_mode_rejected(self, repl_env):
        """An unknown receive mode fails and the error names it."""
        # Arrange
        engine, _cfg, _path, _output = repl_env

        # Act
        result = engine.dispatch("term.eol.rx bogus")

        # Assert
        assert not result.success, "unknown mode rejected"
        assert "bogus" in result.error, "error names the bad mode"

    def test_tx_eol_still_works(self, repl_env):
        """Adding the .rx subcommand leaves /term.eol <token> routed to the TX handler."""
        # Arrange -- adding the .rx subcommand must not break bare /term.eol.
        engine, cfg, _path, _output = repl_env

        # Act
        result = engine.dispatch("term.eol lf")

        # Assert
        assert result.success, "/term.eol lf still dispatches to the TX handler"
        assert cfg["eol"] == "\n", "TX line_ending set, unaffected by .rx"


class TestProtoHex:
    """/proto.hex toggles the shared flags["hex"] via scripting.parse_bool.

    (/term.hex toggles the same flag; the duplication of the on/off/toggle
    LOGIC was the R8 finding -- both now route through parse_bool.)
    """

    def test_proto_hex_toggle_verb(self, repl_env):
        """The toggle verb flips hex on and returns 'on' as the new state."""
        # Arrange
        engine, _, _, _ = repl_env
        engine.ctx.ns("flags")["hex"] = False

        # Act -- explicit toggle verb (bare now queries)
        result = engine.dispatch("proto.hex toggle")

        # Assert
        assert engine.ctx.ns("flags")["hex"] is True, "toggle verb flips the flag"
        assert result.value is True, "returns the new state"

    def test_proto_hex_sets_explicitly_with_shared_tokens(self, repl_env):
        """'y' is a parse_bool token that sets on; it was once rejected or treated as a toggle."""
        # Arrange -- 'y' was REJECTED before the parse_bool unification; it
        # also used to TOGGLE any non-on/off arg rather than set it.
        engine, _, _, _ = repl_env
        engine.ctx.ns("flags")["hex"] = False

        # Act
        result = engine.dispatch("proto.hex y")

        # Assert
        assert engine.ctx.ns("flags")["hex"] is True, "'y' sets on (shared token)"
        assert result.value is True, "explicit set, not a toggle"

    def test_proto_hex_off(self, repl_env):
        """'off' clears the hex flag and returns 'off' as the new state."""
        # Arrange
        engine, _, _, _ = repl_env
        engine.ctx.ns("flags")["hex"] = True

        # Act
        result = engine.dispatch("proto.hex off")

        # Assert
        assert engine.ctx.ns("flags")["hex"] is False, "'off' sets off"
        assert result.value is False, "returns the new state"
