"""Tests for ``help_dynamic`` helpers.

These are the building blocks for every dynamic ``long_help`` callable.
They cover:
    - green/state_line/compose string shapes
    - folder_dir resolution via ctx attributes and config_path fallback
    - file_count with the canonical pattern per folder
    - port_setting / port_status defensive behavior
    - cfg_name / cfg_count / cfg_status
    - ns_count guarding a bad ctx
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from termapy.folders import FOLDER_PATTERNS
from termapy.help_dynamic import (
    cfg_count,
    cfg_name,
    cfg_status,
    compose,
    file_count,
    folder_dir,
    folder_line,
    green,
    ns_count,
    port_setting,
    port_status,
    state_line,
)
from termapy.plugins.capabilities import STATE_MESSAGES

# ─── Fixtures / tiny fakes ───────────────────────────────────────────────────


def _fake_ctx(
    tmp_path: Path,
    *,
    cfg_name: str = "demo",
    port=None,
    connected: bool = False,
):
    """Build a SimpleNamespace that looks enough like a PluginContext.

    Creates ``termapy_cfg/<cfg_name>/`` with all subfolders and a cfg file
    so the helpers have real paths to scan.
    """
    cfg_root = tmp_path / "termapy_cfg"
    cfg_dir_ = cfg_root / cfg_name
    cfg_dir_.mkdir(parents=True)
    (cfg_dir_ / f"{cfg_name}.cfg").write_text("{}", encoding="utf-8")
    for sub in ("run", "proto", "plugin", "ss", "viz", "cap", "prof"):
        (cfg_dir_ / sub).mkdir()
    ctx = SimpleNamespace(
        config_path=str(cfg_dir_ / f"{cfg_name}.cfg"),
        scripts_dir=cfg_dir_ / "run",
        proto_dir=cfg_dir_ / "proto",
        ss_dir=cfg_dir_ / "ss",
        cap_dir=cfg_dir_ / "cap",
        prof_dir=cfg_dir_ / "prof",
        port=lambda: port,
        is_connected=lambda: connected,
        ns=lambda name: {},
    )
    return ctx, cfg_dir_


@pytest.mark.rule("markup-escape")
class TestMarkup:
    """Trivial string-shape helpers."""

    def test_green_wraps_text(self):
        """State text gets the Rich [green] tag that every dynamic help line shares."""
        # Act
        actual = green("hello")

        # Assert
        assert actual == "[green]hello[/]", "green uses Rich markup tag"

    def test_state_line_formats_label_and_value(self):
        """A state line reads 'Current <label> = <value>' in green, one shape for every page."""
        # Act
        actual = state_line("baud", 115200)

        # Assert
        expected = "[green]Current baud = 115200[/]"
        assert actual == expected, "state_line composes canonical shape"

    def test_compose_drops_empty_parts(self):
        """Empty strings and None vanish; the remaining parts join with a blank line between."""
        # Act
        actual = compose("one", "", None, "two")

        # Assert
        assert actual == "one\n\ntwo", "compose joins non-empty with blank line"

    def test_compose_all_empty_returns_empty(self):
        """With nothing to show, compose returns an empty string, not stray blank lines."""
        # Act
        actual = compose("", "", None)

        # Assert
        assert actual == "", "compose of nothing is empty"


class TestFolderHelpers:
    """``folder_dir`` / ``file_count`` / ``folder_line``."""

    @pytest.mark.rule("data-folder-one-path")
    def test_folder_dir_sits_beside_the_config(self, tmp_path):
        """Every folder, run/ and viz/ alike, resolves beside the active config file (folders.data_folder)."""
        # Arrange
        ctx, cfg_dir_ = _fake_ctx(tmp_path)

        # Act
        actual = (folder_dir(ctx, "run"), folder_dir(ctx, "viz"))

        # Assert
        assert actual == (cfg_dir_ / "run", cfg_dir_ / "viz"), "beside the cfg"

    @pytest.mark.rule("data-folder-one-path")
    def test_folder_dir_with_no_config_is_the_working_folder(self):
        """No config means ``.``, the folder ctx.fs.folder names, so a count agrees with the listing."""
        # Arrange
        ctx = SimpleNamespace(config_path="")

        # Act
        actual = folder_dir(ctx, "viz")

        # Assert
        assert actual == Path("."), "the working folder, as ctx.fs.folder answers"

    @pytest.mark.rule("folder-globs-from-table")
    def test_file_count_uses_folder_pattern(self, tmp_path):
        """Only files matching the folder's FOLDER_PATTERNS glob count; strays are ignored."""
        # Arrange - create 3 .run files + 1 non-matching file
        ctx, cfg_dir_ = _fake_ctx(tmp_path)
        for i in range(3):
            (cfg_dir_ / "run" / f"s{i}.run").write_text("x", encoding="utf-8")
        (cfg_dir_ / "run" / "ignored.txt").write_text("x", encoding="utf-8")

        # Act
        actual = file_count(ctx, "run")

        # Assert - FOLDER_PATTERNS["run"] is "*.run"
        expected = 3
        assert actual == expected, "file_count respects *.run glob"
        assert FOLDER_PATTERNS["run"] == "*.run", "run pattern sanity check"

    @pytest.mark.rule("folder-listing-one-owner")
    def test_no_config_counts_nothing_and_says_nothing(self):
        """With no config the folder is ``.``, the working folder: its files are not the config's, so none count and no line shows."""
        # Arrange
        ctx = SimpleNamespace(config_path="")

        # Act
        actual = (file_count(ctx, "cap"), folder_line(ctx, "cap"))

        # Assert
        assert actual == (0, ""), "no count, and compose drops the empty line"

    def test_file_count_zero_when_folder_missing(self, tmp_path):
        """A data folder not created yet counts as zero; folders are lazy, so missing is normal."""
        # Arrange - no folder at all
        ctx = SimpleNamespace(config_path=str(tmp_path / "missing" / "x.cfg"))

        # Act
        actual = file_count(ctx, "viz")

        # Assert
        assert actual == 0, "missing folder yields zero, not error"

    def test_folder_line_pluralizes(self, tmp_path):
        """The folder line says '1 script' but '0 scripts' and '2 scripts': the noun is the folder's row's."""
        # Arrange - 0, 1, 2 files -> "scripts", "script", "scripts"
        ctx, cfg_dir_ = _fake_ctx(tmp_path)

        # Act / Assert - zero
        actual_zero = folder_line(ctx, "run")
        assert actual_zero == "[green]0 scripts in run/[/]", "zero plural"

        # Act / Assert - one
        (cfg_dir_ / "run" / "a.run").write_text("x", encoding="utf-8")
        actual_one = folder_line(ctx, "run")
        assert actual_one == "[green]1 script in run/[/]", "singular"

        # Act / Assert - two
        (cfg_dir_ / "run" / "b.run").write_text("x", encoding="utf-8")
        actual_two = folder_line(ctx, "run")
        assert actual_two == "[green]2 scripts in run/[/]", "plural"

    def test_folder_line_custom_noun(self, tmp_path):
        """A caller-supplied noun replaces 'file', as in '1 screenshot in ss/'."""
        # Arrange
        ctx, cfg_dir_ = _fake_ctx(tmp_path)
        (cfg_dir_ / "ss" / "cap.txt").write_text("x", encoding="utf-8")

        # Act
        actual = folder_line(ctx, "ss", noun="screenshot")

        # Assert
        assert actual == "[green]1 screenshot in ss/[/]", "custom noun respected"


class TestPortHelpers:
    """``port_setting`` / ``port_status`` against a fake pyserial."""

    def test_port_setting_returns_none_when_port_missing(self, tmp_path):
        """With no port object a setting reads as None instead of raising."""
        # Arrange
        ctx, _ = _fake_ctx(tmp_path, port=None)

        # Act
        actual = port_setting(ctx, "baudrate")

        # Assert
        assert actual is None, "no port => None, no exception"

    def test_port_setting_reads_live_attr(self, tmp_path):
        """A setting is read from the live port object, so help shows the actual value."""
        # Arrange - fake port object with baudrate
        fake = SimpleNamespace(baudrate=9600, bytesize=8)
        ctx, _ = _fake_ctx(tmp_path, port=fake)

        # Act
        actual = port_setting(ctx, "baudrate")

        # Assert
        assert actual == 9600, "reads live pyserial attribute"

    @pytest.mark.rule("state-messages-one-owner")
    def test_port_status_not_connected_when_closed(self, tmp_path):
        """A disconnected session reports the gate's closed-port answer in the shared green style."""
        # Arrange
        ctx, _ = _fake_ctx(tmp_path, connected=False)

        # Act
        actual = port_status(ctx)

        # Assert
        assert actual == f"[green]{STATE_MESSAGES['serial_connected']}[/]", (
            "closed port -> the gate's answer"
        )

    def test_port_status_summary_when_open(self, tmp_path):
        """An open port reads 'Connected: <port> @ <baud> 8N1', built from its live attributes."""
        # Arrange
        fake = SimpleNamespace(
            port="COM3",
            baudrate=115200,
            bytesize=8,
            parity="N",
            stopbits=1,
        )
        ctx, _ = _fake_ctx(tmp_path, port=fake, connected=True)

        # Act
        actual = port_status(ctx)

        # Assert
        expected = "[green]Connected: COM3 @ 115200 8N1[/]"
        assert actual == expected, "open port summary shape"

    def test_port_status_propagates_is_connected_errors(self, tmp_path):
        """A raising is_connected surfaces instead of being masked as 'Not connected'."""
        # Arrange - a buggy is_connected that raises should surface,
        # not be swallowed into a misleading "Not connected" string.
        # Hiding bugs is the anti-pattern we're trying to avoid.
        ctx, _ = _fake_ctx(tmp_path)
        ctx.is_connected = lambda: (_ for _ in ()).throw(RuntimeError("bad"))

        # Act / Assert
        with pytest.raises(RuntimeError, match="bad"):
            port_status(ctx)


class TestCfgHelpers:
    """``cfg_name`` / ``cfg_count`` / ``cfg_status``."""

    def test_cfg_name_from_config_path(self, tmp_path):
        """The config name is the name of the folder holding config_path."""
        # Arrange
        ctx, _ = _fake_ctx(tmp_path, cfg_name="acme")

        # Act
        actual = cfg_name(ctx)

        # Assert
        assert actual == "acme", "name is the parent directory's stem"

    def test_cfg_name_empty_when_no_path(self):
        """No loaded config yields an empty name rather than an error."""
        # Arrange
        ctx = SimpleNamespace(config_path="")

        # Act
        actual = cfg_name(ctx)

        # Assert
        assert actual == "", "empty path -> empty name"

    @pytest.mark.rule("config-files-one-reader")
    def test_cfg_count_only_counts_dirs_with_matching_cfg(self, tmp_path):
        """A sibling folder without its own <name>.cfg is not counted as a config."""
        # Arrange - one valid config + one stray directory without cfg
        ctx, cfg_dir_ = _fake_ctx(tmp_path, cfg_name="demo")
        stray = cfg_dir_.parent / "stray"
        stray.mkdir()
        # empty subdir, no .cfg inside

        # Act
        actual = cfg_count(ctx)

        # Assert
        assert actual == 1, "only dirs containing <name>.cfg count"

    def test_cfg_count_multiple(self, tmp_path):
        """Every sibling folder holding a matching <name>.cfg counts, not just the active one."""
        # Arrange - two configs side by side
        ctx, cfg_dir_ = _fake_ctx(tmp_path, cfg_name="demo")
        other = cfg_dir_.parent / "other"
        other.mkdir()
        (other / "other.cfg").write_text("{}", encoding="utf-8")

        # Act
        actual = cfg_count(ctx)

        # Assert
        assert actual == 2, "multiple siblings counted"

    def test_cfg_status_singular(self, tmp_path):
        """A lone config reads '(1 config available)', singular."""
        # Arrange
        ctx, _ = _fake_ctx(tmp_path, cfg_name="demo")

        # Act
        actual = cfg_status(ctx)

        # Assert
        expected = "[green]Active cfg = demo (1 config available)[/]"
        assert actual == expected, "singular form for one"

    def test_cfg_status_plural(self, tmp_path):
        """Two configs read '(2 configs available)', plural."""
        # Arrange - a second config beside the active one
        ctx, cfg_dir_ = _fake_ctx(tmp_path, cfg_name="demo")
        other = cfg_dir_.parent / "other"
        other.mkdir()
        (other / "other.cfg").write_text("{}", encoding="utf-8")

        # Act
        actual = cfg_status(ctx)

        # Assert
        expected = "[green]Active cfg = demo (2 configs available)[/]"
        assert actual == expected, "plural form for more than one"

    def test_cfg_status_empty_when_no_active(self):
        """No active config yields an empty status, so compose drops the line entirely."""
        # Arrange
        ctx = SimpleNamespace(config_path="")

        # Act
        actual = cfg_status(ctx)

        # Assert
        assert actual == "", "no active -> compose drops it"


class TestNsCount:
    def test_ns_count_returns_len(self):
        """The count is the number of entries in the named plugin namespace."""
        # Arrange
        ctx = SimpleNamespace(ns=lambda name: {"a": 1, "b": 2})

        # Act
        actual = ns_count(ctx, "whatever")

        # Assert
        assert actual == 2, "returns length of namespace dict"

    def test_ns_count_propagates_ns_errors(self):
        """A broken ns() raises through; only a missing ns attribute counts as zero."""

        # Arrange - a buggy ns() should surface the exception, not get
        # silently coerced to 0.  ns_count only guards MISSING ns
        # (getattr returns None), not PRESENT-but-broken ns.
        def _bad(name):
            raise RuntimeError("bad ctx")

        ctx = SimpleNamespace(ns=_bad)

        # Act / Assert
        with pytest.raises(RuntimeError, match="bad ctx"):
            ns_count(ctx, "whatever")
