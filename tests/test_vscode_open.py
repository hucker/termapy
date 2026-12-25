"""In VS Code's terminal, files named in vscode_file_types open in a VS Code tab (spec CFG-VSCODE).

The command is built by ``config.vscode_command``; nothing here launches
it.  Each case passes the environment and a ``which`` of its own, so no
test patches the machine it runs on.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from termapy.app import vscode_tip_lines
from termapy.config import check_cfg_value, vscode_command
from termapy.defaults import VSCODE_FILE_TYPES, cfg_value

pytestmark = pytest.mark.rule("CFG-VSCODE")

IN_VSCODE = {"TERM_PROGRAM": "vscode"}
PATTERNS = ["*.json", "*.txt"]


def _install(tmp_path: Path) -> Path:
    """A VS Code install laid out as on Windows: ``Code.exe`` one folder above ``bin/code.cmd``."""
    root = tmp_path / "Microsoft VS Code"
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "code.cmd").write_text("@echo off\n", encoding="utf-8")
    (root / "Code.exe").write_bytes(b"")
    return root


def _finds(found: Path | None):
    """A ``which`` that finds ``code`` at ``found``, and nothing else."""
    return lambda name: str(found) if name == "code" and found is not None else None


class TestTheCommand:
    def test_on_windows_vscode_itself_opens_the_file_never_its_batch_file(self, tmp_path):
        """Code.exe opens the file: a batch file's arguments would pass through cmd.exe, where & runs a command."""
        # Arrange
        root = _install(tmp_path)
        path = str(tmp_path / "x&calc&.txt")

        # Act
        actual = vscode_command(
            path, PATTERNS, IN_VSCODE, _finds(root / "bin" / "code.cmd"), "win32"
        )

        # Assert
        expected = [str(root / "Code.exe"), "--reuse-window", path]
        assert actual == expected

    def test_elsewhere_the_code_command_opens_the_file(self, tmp_path):
        """On macOS and Linux code is a script run without a shell, so it opens the file itself."""
        code = tmp_path / "bin" / "code"

        actual = vscode_command(
            "/home/me/dev/board.json", PATTERNS, IN_VSCODE, _finds(code), "linux"
        )

        assert actual == [str(code), "--reuse-window", "/home/me/dev/board.json"]

    @pytest.mark.parametrize(
        ("name", "patterns", "env", "why"),
        [
            ("board.json", PATTERNS, {}, "not in VS Code's terminal"),
            ("board.json", PATTERNS, {"TERM_PROGRAM": "Apple_Terminal"}, "another terminal"),
            ("shot.svg", PATTERNS, IN_VSCODE, "no pattern names an .svg"),
            ("board.json", [], IN_VSCODE, "an empty list keeps the system apps"),
        ],
    )
    def test_otherwise_the_system_app_opens_the_file(self, tmp_path, name, patterns, env, why):
        """Outside VS Code, or for a name no pattern matches, there is no VS Code command."""
        root = _install(tmp_path)

        actual = vscode_command(
            str(tmp_path / name), patterns, env, _finds(root / "bin" / "code.cmd"), "win32"
        )

        assert actual is None, why

    def test_a_folder_opens_in_the_file_manager_whatever_its_name(self, tmp_path):
        """A folder named like a pattern (a config called bench.log) never becomes VS Code's workspace."""
        root = _install(tmp_path)
        folder = tmp_path / "bench.log"
        folder.mkdir()

        actual = vscode_command(
            str(folder), ["*.log"], IN_VSCODE, _finds(root / "bin" / "code.cmd"), "win32"
        )

        assert actual is None

    def test_a_pattern_ignores_case(self, tmp_path):
        """BOARD.JSON matches *.json, as every name pattern in termapy matches."""
        code = tmp_path / "bin" / "code"

        actual = vscode_command("/dev/BOARD.JSON", PATTERNS, IN_VSCODE, _finds(code), "linux")

        assert actual is not None

    def test_without_the_code_command_the_system_app_opens_the_file(self, tmp_path):
        """VS Code's code command is not on the PATH: the click still opens the file, in the system app."""
        actual = vscode_command(
            str(tmp_path / "board.json"), PATTERNS, IN_VSCODE, _finds(None), "linux"
        )

        assert actual is None

    def test_on_windows_without_code_exe_beside_bin_the_system_app_opens_the_file(self, tmp_path):
        """A code.cmd with no Code.exe one folder up is not a VS Code install termapy knows."""
        root = _install(tmp_path)
        (root / "Code.exe").unlink()

        actual = vscode_command(
            str(tmp_path / "board.json"),
            PATTERNS,
            IN_VSCODE,
            _finds(root / "bin" / "code.cmd"),
            "win32",
        )

        assert actual is None


class TestTheKey:
    @pytest.mark.parametrize("value", [[], ["*.py"], ["*.py", "*.json", "notes"]])
    def test_a_list_of_name_patterns_passes(self, value):
        """An empty list, one pattern or several: each is a list of name patterns."""
        assert check_cfg_value("vscode_file_types", value) is None

    @pytest.mark.parametrize("value", ["*.py", ["*.py", 3], ["*.py", " "], [{"name": "*.py"}]])
    def test_anything_else_is_refused(self, value):
        """Text that is not in a list, a number, a blank pattern or an object: each is refused."""
        finding = check_cfg_value("vscode_file_types", value)

        assert finding is not None
        assert "list of name patterns" in finding.reason

    def test_a_list_set_with_cfg_reaches_the_command(self, cli, tmp_path):
        """/cfg sets the patterns from JSON text, and the command builder reads them from the config."""
        # Arrange -- a desktop, as on a workstation: the key needs gui_apps,
        # and CI's Linux runners have none
        cli.repl.ctx.capabilities = replace(cli.repl.ctx.capabilities, gui_apps=True)
        code = tmp_path / "bin" / "code"

        # Act
        result = cli.repl.dispatch_full('/cfg vscode_file_types ["*.json"]')
        patterns = cfg_value(cli.cfg, "vscode_file_types")

        # Assert
        assert result.success, result.error
        assert patterns == ["*.json"]
        assert (
            vscode_command("/dev/board.json", patterns, IN_VSCODE, _finds(code), "linux")
            is not None
        )


class TestTheBanner:
    @pytest.mark.parametrize("platform", ["win32", "linux"])
    def test_on_windows_and_linux_it_names_the_alt_keys_and_the_files(self, platform):
        """VS Code takes the Ctrl keys there: the banner names their Alt keys, then the files a click opens."""
        # Act
        lines = vscode_tip_lines(platform, VSCODE_FILE_TYPES)
        text = "\n".join(lines)

        # Assert
        assert lines[1].startswith("VS Code detected: F-keys"), "the captured keys come first"
        assert "Alt+P=palette" in text
        assert "Files:       a click opens *.py *.md" in text, "the files line names the patterns"
        assert all(pattern in text for pattern in VSCODE_FILE_TYPES), "every pattern is named"

    def test_on_macos_it_names_the_tab_title_and_the_files_only(self):
        """macOS VS Code passes Ctrl through, so its banner has no key lines: the tab title (Cmd+click) and the files."""
        lines = vscode_tip_lines("darwin", VSCODE_FILE_TYPES)
        text = "\n".join(lines)

        assert lines[1] == "VS Code detected."
        assert "Alt+" not in text and "F-keys" not in text, "no captured keys to name"
        assert "Tab title:   Cmd+click" in text
        assert "Files:       a click opens *.py" in text

    def test_with_an_empty_list_it_says_the_system_apps_open_files(self):
        """A config that sets [] keeps the system apps, and the banner says so."""
        # The line wraps: read it as words.
        text = " ".join(" ".join(vscode_tip_lines("win32", [])).split())

        assert "system apps (vscode_file_types is [])" in text

    @pytest.mark.parametrize("platform", ["win32", "darwin"])
    def test_every_line_fits_the_rule_however_long_the_list(self, platform):
        """A long list wraps under the 72-column rule, with each pattern whole."""
        # Arrange
        patterns = [f"*.ext{i}" for i in range(30)]

        # Act
        lines = vscode_tip_lines(platform, patterns)

        # Assert
        too_wide = [line for line in lines if len(line) > 72]
        assert too_wide == []
        assert all(pattern in " ".join(lines).split() for pattern in patterns), (
            "no pattern is split"
        )
