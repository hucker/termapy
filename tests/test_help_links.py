"""links-are-data for /help: names link to pages, a page tries its command, and nothing else changes.

The rows of ``/help``, SUBCOMMANDS, candidates and ``/help.plugin`` and
the SEE ALSO line are built from pieces.  In the TUI a command's name is
a link to ``/help <name>``; on its own page, NAME and SYNOPSIS fill the
input line with it, and the bare line runs the bare form (the picker, as
its button opens it).  Everywhere else the pieces are the markup the
line always was.  These tests pin both halves: what a click may run
(never more than a page or a bare form), and the same characters in the
same styles, brackets kept literal, every link pointing at a command
that exists.  The clicking itself is
``tests/test_app_pilot_targets.py::TestClickableOutput``.
"""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from rich.console import Console
from rich.text import Text

from termapy.builtins.commands.help import _landscape_row, _pad_markup
from termapy.defaults import default_cfg
from termapy.folders import LOG_TAIL_LINES
from termapy.idioms import ANY_COMMAND_FLAGS
from termapy.markup import markup_to_plain
from termapy.plugins import (
    GROUP_TERMINAL,
    CmdResult,
    PluginInfo,
    escape_markup,
    interpolate_help,
    synopsis_pieces,
)
from termapy.plugins.views import Link, Piece, command_references, pieces_markup
from termapy.repl import _EXCERPT_CHARS, _first_paragraph


def _styles(markup: str) -> list[tuple[str, str]]:
    """Each character of rendered ``markup`` with the style it is drawn in."""
    console = Console()
    text = Text.from_markup(markup)
    return [
        (char, str(text.get_style_at_offset(console, index)))
        for index, char in enumerate(text.plain)
    ]


def _engine(tmp_path):
    """A real CLI host's engine over a throwaway config, with every built-in registered."""
    from termapy.cli import CLITerminal

    config_path = tmp_path / "c" / "c.cfg"
    config_path.parent.mkdir()
    serial = default_cfg()["serial"]
    assert isinstance(serial, dict), "serial is a section"
    cfg = {**default_cfg(), "serial": {**serial, "port": ""}}
    config_path.write_text(json.dumps(cfg))
    return CLITerminal(cfg, str(config_path), no_color=True, term_width=120).repl


def _links_of(eng, command: str) -> list[Link]:
    """The links a clicking frontend receives while ``command`` runs."""
    links: list[Link] = []
    eng.ctx.io._write_segments = lambda pieces, color: links.extend(
        piece.link for piece in pieces if piece.link is not None
    )
    eng.dispatch(command)
    return links


@pytest.mark.rule("links-are-data")
def test_a_row_draws_the_same_characters_in_the_same_styles():
    """A command row's markup renders exactly so: cyan name, padding, plain help."""
    # Arrange
    plugin = PluginInfo(name="cfg.load", args="", help="Load a config.", handler=lambda c, a: None)
    # The row as markup: its own padding formula, then the help.
    before = _pad_markup("  [cyan]/cfg.load[/]", 14 + 2) + "  Load a config."

    # Act
    after = pieces_markup(_landscape_row("/", "cfg.load", plugin, 14))

    # Assert
    assert _styles(after) == _styles(before), "the CLI and MCP see what they always saw"


def test_a_search_row_keeps_its_match_underlines():
    """In /help <term> candidates, only the matched part is underlined, name and help alike."""
    # Arrange
    plugin = PluginInfo(name="cfg.load", args="", help="Load a config.", handler=lambda c, a: None)
    before = _pad_markup("  [cyan]/cfg.[u]load[/u][/]", 14 + 2) + "  [u]Load[/u] a config."

    # Act
    after = pieces_markup(_landscape_row("/", "cfg.load", plugin, 14, needles=["load"]))

    # Assert
    assert _styles(after) == _styles(before), "the why-it-matched underline survives the links"


def test_brackets_in_help_text_stay_text(tmp_path):
    """A plugin whose help says [red]x[/] shows those characters, not a red x."""
    # Arrange
    eng = _engine(tmp_path)
    eng.register_plugin(
        PluginInfo(
            name="bracketed",
            args="",
            help="Shows [red]x[/] literally.",
            handler=lambda ctx, args: CmdResult.ok(value=""),
            # The shown group, so the row is on the landscape to read; any
            # other group folds to a count and its names.
            group=GROUP_TERMINAL,
        )
    )
    shown: list[str] = []
    eng.ctx.io._write_markup = lambda markup: shown.append(markup_to_plain(markup))

    # Act
    eng.dispatch("help")

    # Assert
    row = next(line for line in shown if "/bracketed" in line)
    assert "Shows [red]x[/] literally." in row, "the brackets are text"


def _lines_of(eng, command: str) -> list[list[Piece]]:
    """The lines of pieces a clicking frontend receives while ``command`` runs."""
    lines: list[list[Piece]] = []
    eng.ctx.io._write_segments = lambda pieces, color: lines.append(list(pieces))
    eng.dispatch(command)
    return lines


def _line_with(lines: list[list[Piece]], text: str) -> list[Piece]:
    """The first line whose text contains ``text``."""
    return next(line for line in lines if text in "".join(piece.text for piece in line))


def _named(link: Link) -> str:
    """The command a link opens the page of, or runs, or fills in."""
    words = link.command.split()
    return words[1] if words[0] == "help" and len(words) > 1 else words[0]


@pytest.mark.rule("links-are-data")
def test_every_help_link_names_a_command_that_exists(tmp_path):
    """Each link /help and a man page hand out opens, runs or fills a registered command, or opens a page /help has: a key, a capability, an idiom."""
    from termapy.defaults import cfg_key_path
    from termapy.idioms import idiom_for
    from termapy.plugins.capabilities import REQUIREMENT_HINTS

    # Arrange
    eng = _engine(tmp_path)

    def is_page(name: str) -> bool:
        return (
            cfg_key_path(name) is not None
            or name in REQUIREMENT_HINTS
            or idiom_for(name) is not None
        )

    # Act
    links = (
        _links_of(eng, "help")
        + _links_of(eng, "help cfg")
        + _links_of(eng, "help cfg.load")
        + _links_of(eng, "help run")
        + _links_of(eng, "help cfg.show")
    )

    # Assert
    assert links, "the pages carry links"
    bad = [link for link in links if _named(link) not in eng.commands and not is_page(_named(link))]
    assert bad == [], "no link points at a command or page that is not there"


@pytest.mark.rule("link-explains-itself")
def test_every_command_a_click_can_run_has_a_verb(tmp_path):
    """The click line reads a command's verb from its help line, so every command a link can run opens its help with one."""
    # Arrange
    eng = _engine(tmp_path)
    plugins = eng.commands
    runnable = {
        name
        for name, plugin in plugins.items()
        if plugin.shows or plugin.state or plugin.picker or plugin.bare_sub or plugin.help_list
    }
    not_verbs = {"the", "a", "an", "already", "explicit", "local", "device", "same", ""}

    # Act
    verbs = {name: eng.link_verb(name) for name in sorted(runnable)}

    # Assert
    bad = {
        name: verb
        for name, verb in verbs.items()
        if verb in not_verbs or not verb.replace("-", "").isalpha()
    }
    assert bad == {}, "a help line opens with its verb (Load, Open, List, ...)"


@pytest.mark.rule("links-are-data")
def test_the_landscape_lists_the_scripts_as_help_run_does(tmp_path):
    """The scripts on /help are /run.list's table, each name a link that runs it; /help.run is the same table."""
    # Arrange
    eng = _engine(tmp_path)
    eng.scripts_dir.mkdir()
    (eng.scripts_dir / "hello.run").write_text("# Say hello\n/print hi\n", encoding="utf-8")

    # Act
    landscape = {link.command: link for link in _links_of(eng, "help")}
    help_run = {link.command: link for link in _links_of(eng, "help.run")}

    # Assert
    assert landscape["run hello.run"].run is True, "a click runs the script, as the Run picker does"
    assert landscape["run.edit hello.run"].run is True, "the row's EDIT cell opens it in the editor"
    assert help_run["run hello.run"].run is True, "/help.run hands out the same rows"
    assert eng.dispatch("help.run").value == 1, "and the same answer: the count"


@pytest.mark.rule("links-are-data")
def test_a_file_rows_edit_cell_is_a_link_and_not_a_field(tmp_path):
    """A run or proto row carries an EDIT cell that opens the file, a link beside the name, and the records stay as they were."""
    # Arrange
    eng = _engine(tmp_path)
    eng.scripts_dir.mkdir()
    (eng.scripts_dir / "hello.run").write_text("# Say hello\n/print hi\n", encoding="utf-8")
    eng.proto_dir.mkdir()
    (eng.proto_dir / "ping.pro").write_text(
        'name = "ping"\n[[test]]\nname = "t"\nsend = "AT"\n', encoding="utf-8"
    )

    # Act -- the handlers' own answers keep their views; dispatch prints and drops them
    run_list = eng.commands["run.list"].handler(eng.ctx, "")
    proto_list = eng.commands["proto.list"].handler(eng.ctx, "")
    links = {link.command: link for link in _links_of(eng, "proto.list")}

    # Assert
    assert [column.title for column in run_list.view.columns] == [
        "NAME",
        "EDIT",
        "SIZE",
        "UPDATED",
        "TITLE",
    ]
    assert "edit" not in run_list.data[0], "the word is a cell, not a record field"
    assert links["proto.edit ping.pro"].run is True, "proto rows edit the same way"
    assert links["proto.run ping.pro"].run is True, "and still run on the name"
    assert [column.title for column in proto_list.view.columns][:2] == ["NAME", "EDIT"]
    # The cell's hover: what the command it names does, and the verb (registry link-explains-itself).
    assert eng.link_summary("run.edit hello.run") == "Open a .run file for editing."
    assert eng.link_verb("run.edit hello.run") == "open"
    assert eng.link_summary("proto.edit ping.pro") == "Open a .pro file for editing."


@pytest.mark.rule("links-are-data")
def test_a_file_rows_edit_cell_shows_only_where_a_click_reaches_it(tmp_path):
    """The EDIT cell is nothing but its link: the TUI shows the column, and a frontend that cannot click (the CLI, MCP) leaves it out."""
    # Arrange
    eng = _engine(tmp_path)
    eng.scripts_dir.mkdir()
    (eng.scripts_dir / "hello.run").write_text("# Say hello\n/print hi\n", encoding="utf-8")
    view = eng.commands["run.list"].handler(eng.ctx, "").view

    # Act
    header = {
        clickable: "".join(piece.text for piece in view.segment_lines(clickable=clickable)[1][0])
        for clickable in (True, False)
    }

    # Assert
    assert header[True].split() == ["NAME", "EDIT", "SIZE", "UPDATED", "TITLE"], "the TUI"
    assert header[False].split() == ["NAME", "SIZE", "UPDATED", "TITLE"], (
        "where nothing can click, the word edit would be dead text"
    )


@pytest.mark.rule("links-are-data")
def test_a_page_runs_nothing_but_pages_and_bare_forms(tmp_path):
    """On every command's page a click runs only /help <name>, a declared bare form or its list's own rows."""
    # Arrange
    eng = _engine(tmp_path)
    plugins = eng.commands
    bare_forms = {name for name, plugin in plugins.items() if plugin.picker} | {
        plugin.bare_command for plugin in plugins.values() if plugin.bare_command
    }
    # A bare form's twin where there is no desktop is declared as well (/log.dump 40).
    bare_forms |= {
        plugin.bare_command_here(gui_apps=False)
        for plugin in plugins.values()
        if plugin.bare_without_desktop
    }
    # A help_list's rows do what they do in the list (load a config, run a
    # script, open a screenshot), and its "more" line runs the list.  A state
    # command's own page shows its answer the same way, and its bare form
    # changes nothing (registry state-read-immutable).
    lists = {f"{name}.{plugin.help_list}" for name, plugin in plugins.items() if plugin.help_list}
    lists |= {name for name, plugin in plugins.items() if plugin.state}
    list_rows = lists | {link.command for name in lists for link in _links_of(eng, name)}

    # Act
    runs = {link.command for name in plugins for link in _links_of(eng, f"help {name}") if link.run}

    # Assert
    bad = sorted(
        command
        for command in runs
        if not command.startswith("help ") and command not in bare_forms | list_rows
    )
    assert bad == [], "one click on /help cap.delete must never delete the captures"


@pytest.mark.rule("shows-declared")
@pytest.mark.parametrize("name", ["port.info", "port.chip", "cfg.info", "find", "mem.info"])
def test_what_acts_is_never_run_by_a_click(tmp_path, name):
    """A query in name that opens a port, writes a file, sends to the device or closes the find bar fills the input instead."""
    assert _engine(tmp_path)._click_runs(name) is False


def test_what_only_shows_still_runs_on_a_click(tmp_path):
    """Taking the tag off what acts leaves the rest: a list still runs when it is clicked."""
    assert _engine(tmp_path)._click_runs("run.list") is True


def test_a_suggestion_for_a_command_that_acts_fills_the_input(tmp_path):
    """A typo's suggestion is the path a click really takes: /port.inf offers /port.info, which waits for Enter."""
    # Act
    links = _links_of(_engine(tmp_path), "port.inf")

    # Assert
    offered = [link for link in links if link.command.startswith("port.info")]
    assert offered, f"the typo offers the command: {links}"
    assert not any(link.run for link in offered), "the click fills the input and runs nothing"


def test_the_port_info_refusal_runs_nothing_on_a_click(tmp_path):
    """/port.info with an argument names /port.info and /port.chip: both links wait for Enter, since either can open a port."""
    # Act
    links = _links_of(_engine(tmp_path), "port.info COM5")

    # Assert
    named = {link.command: link.run for link in links}
    assert named == {"port.info": False, "port.chip": False}, named


@pytest.mark.rule("shows-declared")
def test_a_bare_forms_link_runs_only_what_only_shows(tmp_path):
    """Every bare form's link runs exactly when the command it names declares shows, so /help mem sends nothing on a click."""
    # Arrange
    eng = _engine(tmp_path)
    plugins = eng.commands

    # Act -- a bare_sub, or a picker's list (/help cfg.load names /cfg.list)
    actual = {}
    for name, plugin in plugins.items():
        sub_name = plugin.bare_command
        if sub_name:
            links = _links_of(eng, f"help {name}")
            actual[sub_name] = next(link.run for link in links if link.command == sub_name)

    # Assert
    expected = {sub_name: plugins[sub_name].shows for sub_name in actual}
    assert actual == expected, "a bare form's link runs only what only shows"
    assert actual["mem.info"] is False, "reading /help mem must not send MEM.INFO"
    assert actual["run.list"] is True, "a list still runs"


@pytest.mark.rule("links-are-data")
def test_a_bare_form_only_opens_or_shows(tmp_path):
    """A declared bare_sub is a list, a folder, a viewer, an info page or a catalog (/firmware.lib): /help's link runs it."""
    # Arrange
    eng = _engine(tmp_path)

    # Act
    actual = {plugin.bare_sub for plugin in eng.commands.values() if plugin.bare_sub}

    # Assert
    assert actual <= {"list", "explore", "show", "info", "lib"}, (
        "a new bare form is run by a click on its page: review that it changes nothing, then add it"
    )


def test_a_command_name_on_its_page_fills_the_input_line(tmp_path):
    """NAME and SYNOPSIS put the command in the input line, never run it; the TUI adds the space after it."""
    # Arrange
    eng = _engine(tmp_path)

    # Act
    loaded = _line_with(_lines_of(eng, "help cfg.loaded"), "/cfg.loaded - ")
    run_lines = _lines_of(eng, "help run")
    run_name = _line_with(run_lines, "/run - ")
    run_synopsis = _line_with(run_lines, "/run {")

    # Assert
    links = [line[1].link for line in (loaded, run_name, run_synopsis)]
    actual = [(link.command, link.run) for link in links if link is not None]
    expected = [("cfg.loaded", False), ("run", False), ("run", False)]
    assert actual == expected, (
        "Enter runs it, nothing runs on its own, and the file name can follow"
    )
    for link in links:
        assert link is not None, "every one of them is a link"
        assert isinstance(link.tip, tuple), "its tip is styled pieces"
        tip = "".join(piece.text for piece in link.tip)
        for flag in ANY_COMMAND_FLAGS:
            assert flag in tip, "hovering says what any command also takes"


def test_the_bare_line_opens_the_picker_and_runs_the_list(tmp_path):
    """/help run's bare line reads as before; its picker name runs bare /run and /run.list runs itself."""
    # Arrange
    eng = _engine(tmp_path)

    # Act
    line = _line_with(_lines_of(eng, "help run"), "-- bare:")

    # Assert
    actual_text = "".join(piece.text for piece in line)
    expected_text = "  /run -- bare: opens the Run picker in the TUI; elsewhere runs /run.list"
    assert actual_text == expected_text
    actual_links = {
        piece.text: replace(piece.link, tip="") for piece in line if piece.link is not None
    }
    expected_links = {
        "/run": Link("run", run=False),
        "Run picker": Link("run"),
        "/run.list": Link("run.list"),
    }
    assert actual_links == expected_links, "the picker as its button opens it, the list as typed"


def test_a_synopsis_draws_the_same_characters_in_the_same_styles():
    """A synopsis renders as the old nested tags did: a <required> inside {optional} is yellow in green."""
    # Arrange
    args = "<file> {timeout=<dur>} {a|b} [x]"
    before = "[yellow]<file>[/] [green]{timeout=[yellow]<dur>[/]}[/] [green]{a|b}[/] \\[x]"

    # Act
    after = pieces_markup(synopsis_pieces(args))

    # Assert
    assert _styles(after) == _styles(before), "the CLI and MCP see what they always saw"


@pytest.mark.rule("links-are-data")
def test_the_page_lines_draw_the_same_characters_in_the_same_styles(tmp_path):
    """NAME, SYNOPSIS and the bare line of /help run render as their old markup did."""
    # Arrange
    eng = _engine(tmp_path)
    help_markup = escape_markup(interpolate_help(eng.commands["run"].help, "/"))
    before = [
        f"  [cyan]/run[/] - {help_markup}",
        "  [cyan]/run[/] [green]{filename}[/]",
        "  [cyan]/run[/] -- bare: opens the Run picker in the TUI; elsewhere runs /run.list",
    ]

    # Act
    lines = _lines_of(eng, "help run")
    after = [pieces_markup(_line_with(lines, start)) for start in ("/run - ", "/run {", "-- bare:")]

    # Assert
    assert [_styles(line) for line in after] == [_styles(line) for line in before], (
        "only the TUI sees a difference: the links"
    )


def test_help_cfg_ends_with_the_configs_indented_each_loading_on_a_click(tmp_path, monkeypatch):
    """/help cfg, and /cfg.help alike, end with /cfg.list's table 2 spaces in, each name loading its config."""
    # Arrange
    cfg_root = tmp_path / "cfg_root"
    (cfg_root / "bench").mkdir(parents=True)
    (cfg_root / "bench" / "bench.cfg").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("TERMAPY_CFG_DIR", str(cfg_root))
    eng = _engine(tmp_path)

    # Act
    value = eng.dispatch("cfg.help").value
    help_lines = _lines_of(eng, "help cfg")
    cfg_help_lines = _lines_of(eng, "cfg.help")

    # Assert
    texts = ["".join(piece.text for piece in line) for line in help_lines]
    assert texts[-4].strip() == "cfg_root/ - 1 config", "the list's own title closes the page"
    assert all(text.startswith("  ") for text in texts[-4:]), "indented like the rows above it"
    row_links = [piece.link for piece in help_lines[-1] if piece.link is not None]
    assert row_links == [Link("cfg.load bench")], "the listed config loads on a click"
    assert cfg_help_lines == help_lines, "/cfg.help is the same page"
    assert value == "cfg", "the resolved name, so a script can confirm the match"


def test_the_list_is_left_off_when_it_cannot_run_or_is_empty(tmp_path):
    """/help run shows SCRIPTS only with a config loaded and a script in its folder."""
    # Arrange
    from termapy.repl import ReplEngine

    eng = _engine(tmp_path)
    shown: list[str] = []
    eng.ctx.io._write_markup = lambda markup: shown.append(markup_to_plain(markup))
    no_config = ReplEngine(default_cfg(), "", lambda text, color=None: None)
    unconfigured: list[str] = []
    no_config.ctx.io._write_markup = lambda markup: unconfigured.append(markup_to_plain(markup))

    # Act
    eng.dispatch("help run")
    empty = "SCRIPTS" in shown
    folder = tmp_path / "c" / "run"
    folder.mkdir()
    (folder / "hello.run").write_text("/print hi\n", encoding="utf-8")
    eng.dispatch("help run")
    listed = "SCRIPTS" in shown
    no_config.dispatch("help run")

    # Assert
    assert not empty, "an empty folder adds nothing to the page"
    assert listed, "a script in the folder is listed"
    assert "SCRIPTS" not in unconfigured, "with no config the list cannot run, and is left off"


def test_help_plugin_links_each_command_to_its_page(tmp_path):
    """/help.plugin's rows link each listed command to /help <name>, one link per row."""
    # Arrange
    eng = _engine(tmp_path)

    # Act
    commands = {link.command for link in _links_of(eng, "help.plugin")}

    # Assert
    assert "help cfg" in commands, "a built-in's row opens its page"
    assert all(command.removeprefix("help ") in eng.commands for command in commands), (
        "every row points at a registered command"
    )


def test_see_also_links_the_siblings_and_the_parent(tmp_path):
    """A subcommand's SEE ALSO, on the --verbose page, links each sibling and the parent."""
    # Arrange
    eng = _engine(tmp_path)

    # Act
    commands = [link.command for link in _links_of(eng, "help cfg.load --verbose")]

    # Assert
    assert "help cfg.list" in commands, "a sibling"
    assert commands[-1] == "help cfg", "the parent closes the SEE ALSO line"


def _mcp_host(tmp_path):
    """A started MCP host over a throwaway config: unlike the CLI, it keeps a session log."""
    from termapy.defaults import default_cfg
    from termapy.mcp.server import MCPHost

    cfg = default_cfg()
    cfg["serial"]["port"] = ""
    config_path = tmp_path / "m" / "m.cfg"
    config_path.parent.mkdir()
    config_path.write_text(json.dumps(cfg))
    host = MCPHost(cfg, str(config_path), verbose=False)
    host.repl.global_root = tmp_path
    host._fire_app_start()
    return host


def test_help_log_ends_with_the_session_log_opening_on_a_click(tmp_path):
    """/help log ends with /log.list's rows, the frontend's own log first; with no desktop, as under MCP, a click prints its newest lines."""
    # Arrange -- MCP sessions default to quiet; ask at normal, as a call can.
    eng = _mcp_host(tmp_path).repl
    eng.ctx.ns("flags")["output_level"] = "normal"

    # Act
    lines = _lines_of(eng, "help log")
    eng.ctx._wants_data = True
    listed = eng.dispatch("log.list")

    # Assert
    row = lines[-1]
    assert "m.mcp.log" in "".join(piece.text for piece in row), "the log the frontend keeps"
    actual_links = [piece.link for piece in row if piece.link is not None]
    expected_links = [Link(f"log.dump m.mcp.log {LOG_TAIL_LINES}")]
    assert actual_links == expected_links, "a click prints that log by name, having no viewer"
    assert [record["name"] for record in listed.data] == ["m.mcp.log"], (
        "the one that exists, as data"
    )


def test_a_long_list_shows_its_newest_ten_and_links_the_rest(tmp_path):
    """/help run with twelve scripts shows ten rows, a title counting twelve, and a link to /run.list."""
    # Arrange
    eng = _engine(tmp_path)
    folder = tmp_path / "c" / "run"
    folder.mkdir()
    for index in range(12):
        (folder / f"s{index:02}.run").write_text("/print hi\n", encoding="utf-8")

    # Act
    lines = _lines_of(eng, "help run")

    # Assert
    texts = ["".join(piece.text for piece in line) for line in lines]
    start = next(i for i, text in enumerate(texts) if text.strip().startswith("run/ - "))
    assert texts[start].strip() == "run/ - 12 scripts", "the title counts them all"
    rows = texts[start + 3 : -1]
    assert len(rows) == 10, "the newest ten, so a big folder does not bury the page"
    assert texts[-1].strip() == "... 2 more: /run.list", "the rest are one click away"
    assert lines[-1][-1].link == Link("run.list"), "that click runs the whole list"


def test_mcp_gets_the_help_text_plain(tmp_path):
    """Over MCP a help page's lines are the plain text, no tags and no links."""
    # Arrange
    import asyncio

    host = _mcp_host(tmp_path)

    # Act
    result = asyncio.run(host.run_command_async("/help cfg", "verbose", 5.0))

    # Assert
    lines = [
        entry["text"] if isinstance(entry, dict) else entry for entry in result["output_lines"]
    ]
    row = next(line for line in lines if "/cfg.load" in line)
    assert "[" not in row, "no markup reaches the agent"
    assert row.split()[0] == "/cfg.load", "the row reads as it always did"


@pytest.mark.rule("link-explains-itself")
def test_the_finder_names_registered_commands_only():
    """A command reference starts a word or follows a bracket, names a registered command and stops before a sentence's period."""
    # Arrange
    text = "See /term.request. Not cfg/demo, nor /nosuch, but /run here (/run)."

    # Act
    actual = command_references(text, "/", {"term.request", "run"})

    # Assert
    expected = [(4, 17, "term.request"), (50, 54, "run"), (61, 65, "run")]
    assert actual == expected, "each span covers the prefix and the name"
    assert [text[start:end] for start, end, _ in actual] == ["/term.request", "/run", "/run"]


@pytest.mark.rule("link-explains-itself")
def test_an_excerpt_is_the_synopsis_the_help_line_and_the_first_paragraph(tmp_path):
    """/term.request's excerpt reads as its page opens: name and synopsis, help line, then the description's first paragraph joined."""
    # Act
    pieces = _engine(tmp_path).help_excerpt("term.request")

    # Assert
    actual = "".join(piece.text for piece in pieces)
    expected = (
        "/term.request {on|off|toggle}\n"
        "Toggle the session's JSON request/response mode.\n"
        "\n"
        "The session's structured dial: when on, EVERYTHING answers in JSON -- the "
        "device/termapy demarcation is deliberately invisible."
    )
    assert actual == expected, "the paragraph written at 72 columns is one line for the tooltip"


def test_an_excerpt_leaves_out_the_session_state(tmp_path):
    """/cfg's help function opens with a green state line about the session; the excerpt starts at the intro."""
    # Act
    text = "".join(piece.text for piece in _engine(tmp_path).help_excerpt("cfg"))

    # Assert
    assert "[green]" not in text, f"no state line: {text!r}"
    assert "A config is one device's settings" in text, "the intro is the first paragraph"


def test_a_name_no_command_has_has_no_excerpt(tmp_path):
    """An unknown name gives nothing to show, so its tooltip stays off."""
    assert _engine(tmp_path).help_excerpt("nosuch") == ()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("One line\nwrapped.\n\nSecond.", "One line wrapped."),
        ("Example:\n  /run x\n\nMore.", "Example:\n  /run x"),
        ("[green]Current x = 1[/]\n\nThe prose.", "The prose."),
        ("", ""),
    ],
)
def test_a_first_paragraph_is_joined_unless_it_is_laid_out(text, expected):
    """Prose wrapped in the source is one line; a paragraph with an indented line keeps its lines; a state line goes."""
    assert _first_paragraph(text) == expected


def test_a_long_first_paragraph_is_cut_at_a_word():
    """Past the tooltip's budget the paragraph ends at a word with an ellipsis, never mid-word."""
    # Act
    actual = _first_paragraph("word " * 200)

    # Assert
    assert actual.endswith("word..."), actual[-20:]
    assert len(actual) <= _EXCERPT_CHARS + 3, "within the budget, the ellipsis aside"
