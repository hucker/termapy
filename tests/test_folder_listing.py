"""Which files a folder holds has one answer, ``folders.list_entries``, and every surface that lists, counts or picks the newest agrees with it.

Registry ``folder-listing-one-owner``.  The listing hides dotfiles (the
capture counter ``.cap_seq``) and subfolders.  On 2026-12-11 ``/help cap``
said 20 files where ``/cap.list`` showed 19: the help count, the Cap
button's tooltip, ``/mcp.info``'s count and MCP's artifact snapshot each
listed ``cap/`` by hand and counted the counter.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from pathlib import Path

import pytest
from cfg_on_disk import write_config
from pilot_wait import until
from textual.widgets import Button

from termapy.cli import CLITerminal
from termapy.defaults import default_cfg
from termapy.folders import file_suggestion
from termapy.help_dynamic import file_count
from termapy.mcp.server import _snapshot_cap_dir
from termapy.plugins.capabilities import STATE_MESSAGES

CAPTURES = ["first.txt", "second.txt"]


def _cap_with_hidden_entries(config_path: Path) -> Path:
    """cap/ holding two captures, a subfolder and the counter, written in that order so the counter is newest."""
    cap = config_path.parent / "cap"
    (cap / "old").mkdir(parents=True)
    now = time.time()
    for age_s, name in ((20, "first.txt"), (10, "second.txt")):
        path = cap / name
        path.write_text(f"{name}\n", encoding="utf-8")
        os.utime(path, (now - age_s, now - age_s))
    (cap / ".cap_seq").write_text("{}", encoding="utf-8")
    return cap


@pytest.fixture
def cli(tmp_path):
    """A CLI host over a bare config, not connected: the commands here read files."""
    cfg, config_path = write_config(tmp_path, "rig", eol="\r", auto_connect=False)
    cfg["_config_path"] = str(config_path)
    terminal = CLITerminal(cfg, str(config_path), no_color=True, term_width=120)
    terminal.repl.global_root = tmp_path
    return terminal


@pytest.mark.rule("folder-listing-one-owner")
def test_every_surface_skips_the_counter_and_subfolders(cli):
    """/cap.list, the /help count, /mcp.info, MCP's artifact snapshot, a bare /cap.dump and a did-you-mean see the two captures alone."""
    # Arrange
    cap = _cap_with_hidden_entries(Path(cli.repl.ctx.config_path))
    expected = len(CAPTURES)

    # Act
    listed = cli.repl.dispatch_full("/cap.list")
    status = cli.repl.dispatch_full("/mcp.info")
    newest = cli.repl.dispatch_full("/cap.dump")

    # Assert
    assert listed.value == expected, "/cap.list counts the captures"
    assert file_count(cli.repl.ctx, "cap") == expected, "the /help page's count is the listing's"
    assert status.data["captures"] == expected, "/mcp.info's count is the listing's"
    assert sorted(_snapshot_cap_dir(cap)) == CAPTURES, "the counter is never an MCP artifact"
    assert Path(newest.data["path"]).name == "second.txt", (
        "the newest capture, not the newer counter"
    )
    assert file_suggestion(cap, ".cap_se") == "", "a dotfile is never offered"


@pytest.mark.rule("folder-listing-one-owner")
def test_with_no_config_help_counts_nothing_as_the_listing_lists_nothing(capsys):
    """With no config /cap.list answers No config loaded., and /help cap counts no files, where it counted the working folder's."""
    # Arrange
    terminal = CLITerminal(default_cfg(), "", no_color=True, term_width=120)
    capsys.readouterr()

    # Act
    listed = terminal.repl.dispatch("cap.list")
    terminal.repl.dispatch("help cap")
    page = capsys.readouterr().out

    # Assert
    assert listed.error == STATE_MESSAGES["config_loaded"], "the listing needs a config"
    assert re.search(r"\d+ files? in cap/", page) is None, (
        "no count of a folder the config does not have"
    )


@pytest.mark.rule("folder-listing-one-owner")
def test_the_cap_tooltip_counts_what_cap_list_lists(tmp_path):
    """The Cap button's tooltip counts the two captures, not the counter or the subfolder."""

    async def scenario():
        # Arrange
        from termapy.app import SerialTerminal

        cfg, config_path = write_config(tmp_path, "rig", eol="\r", auto_connect=False)
        cfg["_config_path"] = str(config_path)
        _cap_with_hidden_entries(config_path)
        app = SerialTerminal(cfg, str(config_path))
        app.repl.global_root = tmp_path
        async with app.run_test(size=(140, 40)) as pilot:
            button = app.query_one("#btn-cap-dir", Button)

            # Act
            app._sync_file_buttons()
            await until(pilot, lambda: "files" in str(button.tooltip))

            # Assert
            assert f"({len(CAPTURES)} files, newest" in str(button.tooltip)

    asyncio.run(scenario())
