"""/help.cli: the command line's own help, rendered by the parser in a session, and a twin command's page naming its flag."""

from __future__ import annotations

import argparse
import asyncio
import json

import pytest

from termapy.cli import CLITerminal
from termapy.defaults import default_cfg
from termapy.entry import FLAG_TWINS, build_parser


def _cli(tmp_path, term_width: int) -> CLITerminal:
    """A CLI host over a throwaway config, every built-in registered, at ``term_width`` columns."""
    serial = default_cfg()["serial"]
    cfg = {**default_cfg(), "serial": {**serial, "port": "DEMO"}}
    path = tmp_path / "c" / "c.cfg"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(cfg))
    terminal = CLITerminal(cfg, str(path), no_color=True, term_width=term_width)
    terminal.repl.global_root = tmp_path  # keep the checkout's plugin/ out of the boot
    return terminal


def _page(cli: CLITerminal, capsys, line: str) -> str:
    """What ``line`` prints."""
    capsys.readouterr()
    cli.repl.dispatch_full(line)
    return capsys.readouterr().out


def _parser_help(width: int | None) -> list[str]:
    """The parser's own help at ``width`` columns, as ``termapy --help`` would print it there."""
    parser = build_parser()
    parser.formatter_class = lambda prog: argparse.RawDescriptionHelpFormatter(prog, width=width)
    setattr(parser, "color", False)
    return parser.format_help().rstrip().splitlines()


class TestHelpCli:
    """/help.cli is the parser's help, whole, at the frontend's width."""

    @pytest.mark.parametrize("term_width", [60, 120])
    def test_the_page_is_the_parsers_help_at_the_frontends_width(
        self, tmp_path, capsys, term_width
    ):
        """The page is exactly what the parser renders at the width the frontend reports, never a copy."""
        # Arrange
        cli = _cli(tmp_path, term_width)
        expected = _parser_help(cli.repl.ctx.io.width())

        # Act
        actual = _page(cli, capsys, "/help.cli").rstrip().splitlines()

        # Assert
        assert actual == expected

    def test_every_option_the_parser_declares_is_on_the_page(self, tmp_path, capsys):
        """No option of the command line is missing from its help in a session."""
        # Arrange
        cli = _cli(tmp_path, 120)
        options = {
            max(action.option_strings, key=len)
            for action in build_parser()._actions
            if action.option_strings
        }

        # Act
        page = _page(cli, capsys, "/help.cli")

        # Assert
        missing = sorted(option for option in options if option not in page)
        assert missing == [], "options the page leaves out"

    def test_bracketed_text_reaches_the_page_whole(self, tmp_path, capsys):
        """argparse's [CONFIG|PORT] and [-h] survive: each line is escaped, never read as markup."""
        # Arrange
        cli = _cli(tmp_path, 120)

        # Act
        page = _page(cli, capsys, "/help.cli")

        # Assert
        assert "[CONFIG|PORT]" in page, "a positional's brackets"
        assert "[-h]" in page, "an option's brackets"


class TestHelpCliStyle:
    """The page is styled as the help pages are: headings bold, each option in the flag color, prose plain."""

    @staticmethod
    def _styled() -> tuple[list[str], argparse.ArgumentParser]:
        """The real parser's help, styled, at 100 columns, and the parser."""
        from termapy.builtins.commands.help import _cli_help_markup

        parser = build_parser()
        return _cli_help_markup("\n".join(_parser_help(100)), parser), parser

    def test_each_group_title_and_usage_is_a_heading(self):
        """usage: and the title of every group the help prints are bold, as a help page's sections are."""
        # Arrange -- argparse's own two groups are empty here, so the help never prints them.
        lines, parser = self._styled()
        printed = [group for group in parser._action_groups if group._group_actions]
        titles = ["usage", *(group.title for group in printed if group.title)]

        # Act
        actual = [
            title
            for title in titles
            if not any(line.startswith(f"[bold]{title}:[/]") for line in lines)
        ]

        # Assert
        assert actual == [], "titles left plain"

    def test_each_option_and_positional_is_in_the_flag_color(self):
        """Every option's invocation, and each positional, opens its line in the flag color."""
        # Arrange
        from termapy.builtins.commands.help import _OPT

        lines, parser = self._styled()
        styled = " ".join(line for line in lines if line.startswith(f"  [{_OPT}]"))
        names = [
            max(action.option_strings, key=len) if action.option_strings else str(action.metavar)
            for action in parser._actions
        ]

        # Act
        actual = [name for name in names if name not in styled]

        # Assert
        assert actual == [], "options or positionals left plain"

    def test_prose_stays_plain(self):
        """The description, the group descriptions and a wrapped help line are never styled as an option."""
        # Arrange
        lines, _parser = self._styled()

        # Act
        deeper = [line for line in lines if line.startswith("   ") and "[/]" in line]

        # Assert
        assert "A serial terminal that is also a command line for the device:" in lines, (
            "the description"
        )
        assert deeper == [], "a wrapped line, a flag at its start or not, is never an option"


@pytest.mark.rule("flag-twins-declared")
class TestShellTwin:
    """A twin command's own page names the flag that runs its job from the shell."""

    @pytest.mark.parametrize(("flag", "command"), sorted(FLAG_TWINS.items()))
    def test_a_twin_commands_synopsis_names_its_flag(self, tmp_path, capsys, flag, command):
        """/help <command> shows `termapy <flag>` under SYNOPSIS, read from FLAG_TWINS the other way round."""
        # Arrange
        cli = _cli(tmp_path, 120)

        # Act
        page = _page(cli, capsys, f"/help {command}")

        # Assert
        assert f"termapy {flag} -- from the shell, without a session" in page, page

    def test_a_command_with_no_twin_names_no_flag(self, tmp_path, capsys):
        """A command no flag runs shows no shell line."""
        # Arrange
        cli = _cli(tmp_path, 120)

        # Act
        page = _page(cli, capsys, "/help port.connect")

        # Assert
        assert "from the shell" not in page, "no twin, no line"


def test_an_agent_at_its_quiet_default_gets_the_page(tmp_path):
    """Over MCP, whose session level is quiet, /help.cli still answers: the page is the command's result."""
    # Arrange
    pytest.importorskip("mcp", reason="mcp SDK not installed; install with [mcp] extra")
    from termapy.mcp.server import MCPHost

    cfg = default_cfg()
    path = tmp_path / "cfg" / "test.cfg"
    path.parent.mkdir()
    path.write_text(json.dumps(cfg))
    host = MCPHost(cfg, str(path), verbose=False)
    host.repl.global_root = tmp_path

    # Act
    result = asyncio.run(host.run_command_async("/help.cli", "quiet", 5.0))

    # Assert
    text = "\n".join(line["text"] for line in result["output_lines"])
    assert result["success"] is True, result["error"]
    assert "--serve" in text, "the flags reach the agent"
    assert "[CONFIG|PORT]" in text, "as plain text, brackets whole"
