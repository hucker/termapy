"""The help pages read as text, for an agent or a terminal with no browser (registry help-pages-readable).

``/help.open`` sends a page to a browser; ``/help.page`` prints it, or one
section of it, and MCP's ``draft_profile`` prompt embeds one, all through
``help_pages``.  The wheel ships the Markdown for them.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from termapy.help_pages import HelpPage, help_folder, page_names

pytestmark = pytest.mark.rule("help-pages-readable")

_REPO = Path(__file__).resolve().parent.parent


def _out(cli, capsys, line: str):
    """What ``line`` answers and prints."""
    capsys.readouterr()
    result = cli.repl.dispatch_full(line)
    return result, capsys.readouterr().out


def test_bare_lists_every_page_with_its_title(cli):
    """Bare /help.page is a table of every page, its name a link, with its title."""
    # Act
    result = cli.repl.dispatch_full("/help.page")

    # Assert
    actual = (
        result.success,
        result.value,
        {"page": "variables", "title": "Variables"} in result.data,
    )
    expected = (True, len(list(help_folder().glob("*.md"))), True)
    assert actual == expected


def test_a_page_prints_as_written_without_its_images(cli, capsys):
    """/help.page variables prints the page, its value the same text, a line that is only an image left out."""
    # Act
    result, out = _out(cli, capsys, "/help.page variables")

    # Assert
    assert result.success, result.error
    assert result.value.splitlines()[0] == "# Variables"
    assert "Assign variables directly at the command line" in out
    assert "![Variable listing]" not in out, "an image-only line is dropped"


def test_a_section_runs_to_the_next_heading_at_its_level(cli):
    """/help.page scripting assert prints the section whose heading holds the word, up to the next one."""
    # Act
    result = cli.repl.dispatch_full("/help.page scripting assert")

    # Assert
    actual = (result.value.splitlines()[0], result.data["section"], "## Profiling" in result.value)
    expected = ("## Checking values: `/assert`", "Checking values: `/assert`", False)
    assert actual == expected


def test_a_section_keeps_its_subsections():
    """A ## section runs through its ### parts and stops at the next ##."""
    # Arrange
    page = HelpPage("x", ("# X", "## One", "a", "### One.1", "b", "## Two", "c"))

    # Act
    found = page.section("one")

    # Assert
    assert found == ("One", "## One\na\n### One.1\nb")


def test_a_heading_in_a_code_block_starts_no_section():
    """A # line inside a fenced block (a .run example's title) is code, not a heading."""
    # Arrange
    page = HelpPage("x", ("# X", "## Script", "```", "# Title", "/print hi", "```", "after"))

    # Act
    actual = (page.sections, page.section("script"))

    # Assert
    assert actual == (["Script"], ("Script", "## Script\n```\n# Title\n/print hi\n```\nafter"))


def test_an_unknown_page_offers_the_nearest(cli):
    """A misspelled page fails and names the page it is closest to."""
    # Act
    result = cli.repl.dispatch_full("/help.page scriptng")

    # Assert
    assert (result.success, result.error) == (
        False,
        "Help page not found: scriptng -- did you mean scripting?",
    )


def test_an_unknown_section_lists_the_sections(cli):
    """A word no heading holds fails and lists the page's sections."""
    # Act
    result = cli.repl.dispatch_full("/help.page variables nosuchword")

    # Assert
    assert not result.success
    assert result.error.startswith("Section not found in variables: nosuchword (use one of: ")
    assert "Setting variables" in result.error


def test_json_names_the_pages_sections(cli, capsys):
    """--json answers the text as value and names the page, its title and its sections."""
    # Act
    _, out = _out(cli, capsys, "/help.page scripting --json")

    # Assert
    envelope = json.loads(out)
    data = envelope["data"]
    actual = (data["page"], data["title"], data["section"], "Profiling" in data["sections"])
    assert actual == ("scripting", "Scripting", None, True)
    assert envelope["value"].startswith("# Scripting")


def test_help_names_a_page_of_that_name(cli, capsys):
    """/help scripting, no command of that name, succeeds with a link to the page."""
    # Act
    result, out = _out(cli, capsys, "/help scripting")

    # Assert
    assert (result.success, result.value) == (True, "scripting")
    assert "No command matches 'scripting'. Help page: /help.page scripting" in out


def test_help_names_the_page_before_its_candidates(cli, capsys):
    """/help variables links the page, then lists the commands that match, as before."""
    # Act
    result, out = _out(cli, capsys, "/help variables")

    # Assert
    first = out.strip().splitlines()[0].strip()
    assert first == "Help page: /help.page variables"
    assert (result.success, isinstance(result.value, int)) == (True, True)


def test_the_authoring_prompt_embeds_its_page():
    """MCP's draft_profile prompt embeds the authoring-profiles page, read by the same reader."""
    # Arrange
    pytest.importorskip("mcp")
    from termapy.mcp.prompts import _load_authoring_guide

    # Act
    guide = _load_authoring_guide()

    # Assert
    assert guide.startswith("# Authoring device profiles")
    assert "not found" not in guide


@pytest.mark.slow
def test_the_wheel_ships_every_help_page_and_the_vendored_licenses(tmp_path):
    """A built wheel holds every help page's Markdown, and the vendored code's license notices (MIT asks they travel with it)."""
    # Arrange
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is not on PATH")

    # Act
    subprocess.run(
        [uv, "build", "--wheel", "--out-dir", str(tmp_path)],
        cwd=_REPO,
        check=True,
        capture_output=True,
    )

    # Assert
    wheel = next(tmp_path.glob("*.whl"))
    names = set(zipfile.ZipFile(wheel).namelist())
    missing = [name for name in page_names() if f"termapy/help/{name}.md" not in names]
    assert missing == [], "the wheel drops these help pages"
    assert "termapy/vendor/LICENSES.md" in names, "the vendored code ships without its notices"
