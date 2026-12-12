"""What a click on a file does, declared once per folder, and read alike by every .list table and /cfg.info's tree."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from termapy.folder_ops import (
    file_click,
    folder_links,
    folder_list_command,
    newest_click,
    print_click,
    root_file_click,
    written_file_click,
)
from termapy.folders import FILE_PRINT, FILE_PRINT_MAX_BYTES, FOLDERS, ROOT_FILE_OPEN
from termapy.plugins.views import Column
from termapy.tree_render import FileTree


@pytest.mark.rule("folder-links-declared")
def test_every_declared_click_is_a_command(cli):
    """A folder's family has a .list, its open and edit and every root file's opener name registered commands; a folder with no family declares none."""
    # Arrange
    plugins = cli.repl.ctx.internal.plugins

    # Act
    wrong = []
    for spec in FOLDERS:
        if not spec.family:
            if spec.open_command or spec.edit:
                wrong.append(f"{spec.name}: a click with no family")
            continue
        for command in (f"{spec.family}.list", spec.open_command, spec.print_command, spec.edit):
            if command and command not in plugins:
                wrong.append(f"{spec.name}: {command}")
    wrong += [
        f"root {suffix}: {command}"
        for suffix, command in {**ROOT_FILE_OPEN, "any": FILE_PRINT}.items()
        if command not in plugins
    ]

    # Assert
    assert wrong == [], "every declared click names a command that exists"


@pytest.mark.rule("folder-links-declared")
@pytest.mark.parametrize("spec", FOLDERS, ids=lambda spec: spec.name)
def test_a_list_and_the_tree_click_alike(spec):
    """folder_links, which a .list table takes, and file_click, which the tree takes, give one answer."""
    # Arrange
    links = folder_links(spec.name, gui_apps=True)
    record = {"name": "a.txt"}

    # Act
    actual = tuple(link(record) if link else "" for link in (links["run"], links["edit"]))

    # Assert
    assert actual == file_click(spec.name, "a.txt", gui_apps=True)


def test_a_run_file_runs_and_edits():
    """A .run file's name runs it and its edit opens it, as /run.list always did; the folder lists."""
    actual = (file_click("run", "boot.run", gui_apps=True), folder_list_command("run"))
    expected = (("run boot.run", "run.edit boot.run"), "run.list")
    assert actual == expected


def test_a_symbols_file_loads_and_every_folder_lists():
    """A click on a table in sym/ loads it, a visualizer opens in the viewer with edit beside it, and lib/ lists as /dev.lib.list."""
    actual = (
        file_click("sym", "demo.symbols.json", gui_apps=True),
        file_click("viz", "mine.py", gui_apps=True),
        file_click("lib", "part.device.json", gui_apps=True),
        folder_list_command("sym"),
        folder_list_command("lib"),
    )
    expected = (
        ("sym.load demo.symbols.json", ""),
        ("proto.viz.show mine.py", "proto.viz.edit mine.py"),
        ("dev.lib.show part.device.json", ""),
        "sym.list",
        "dev.lib.list",
    )
    assert actual == expected


def test_a_folder_the_table_lacks_declares_no_click():
    """A name that is no data folder has no click and no list: nothing is guessed."""
    actual = (file_click("nosuch", "a.txt", gui_apps=True), folder_list_command("nosuch"))
    assert actual == (("", ""), "")


def test_a_root_file_opens_by_its_suffix():
    """At a config's root its config, report and log open; any other file prints in the log window."""
    actual = [
        root_file_click("demo", name, gui_apps=True)
        for name in ("demo.cfg", "demo.md", "demo.log", "demo.mcp.log", "other.cfg")
    ]
    expected = ["cfg.edit", "edit.info", "edit.log", "cfg.file demo.mcp.log", "cfg.file other.cfg"]
    assert actual == expected


def test_a_big_file_opens_in_the_viewer():
    """Over FILE_PRINT_MAX_BYTES a printed click opens the file with --display instead: a root file, or any file nothing declares."""
    big = FILE_PRINT_MAX_BYTES + 1
    actual = [
        print_click("dev/chip.device.json", big, gui_apps=True),
        print_click("dev/chip.device.json", 100, gui_apps=True),
        root_file_click("demo", "notes.json", big, gui_apps=True),
        root_file_click("demo", "notes.json", 100, gui_apps=True),
    ]
    expected = [
        "cfg.file --display dev/chip.device.json",
        "cfg.file dev/chip.device.json",
        "cfg.file --display notes.json",
        "cfg.file notes.json",
    ]
    assert actual == expected


def test_a_tree_line_links_what_click_names():
    """FileTree.pieces makes each name a link to what click returns, with a dim edit beside a file that has one."""
    # Arrange
    tree = FileTree([("run/", ["boot.run"])])

    def click(folder: str, name: str) -> tuple[str, str]:
        return (
            file_click(folder, name, gui_apps=True)
            if folder
            else (folder_list_command(name[:-1]), "")
        )

    # Act
    lines = tree.pieces(click)

    # Assert
    actual = [[piece.link.command for piece in line if piece.link] for line in lines]
    expected = [["run.list"], ["run boot.run", "run.edit boot.run"]]
    assert actual == expected


def _every_click(gui_apps: bool) -> list[str]:
    """Every click and edit the rules can build, small file and big, in every folder and at the root."""
    big = FILE_PRINT_MAX_BYTES + 1
    clicks: list[str] = []
    for spec in FOLDERS:
        for size in (100, big):
            clicks += file_click(spec.name, "a.txt", size, gui_apps=gui_apps)
    for suffix in (*ROOT_FILE_OPEN, ".json"):
        for size in (100, big):
            clicks.append(root_file_click("demo", f"demo{suffix}", size, gui_apps=gui_apps))
    return [click for click in clicks if click]


@pytest.mark.rule("links-print-without-desktop")
def test_without_a_desktop_no_click_opens_a_desktop_app(cli):
    """With no desktop the user sees, no click names a command that needs one, nor --display; with one, some do."""
    # Arrange
    plugins = cli.repl.ctx.internal.plugins

    def needs_desktop(click: str) -> bool:
        return plugins[click.split()[0]].needs.gui_apps or "--display" in click.split()

    # Act
    without = [click for click in _every_click(gui_apps=False) if needs_desktop(click)]
    with_one = [click for click in _every_click(gui_apps=True) if needs_desktop(click)]

    # Assert
    assert without == [], "a click there prints, or there is none"
    assert with_one, "the probe: on a desktop the viewer clicks are there to withhold"


@pytest.mark.rule("links-print-without-desktop")
def test_without_a_desktop_a_file_prints_or_runs():
    """With no desktop a capture prints, a screenshot has no click, a script still runs and edits, a .py loses its edit."""
    big = FILE_PRINT_MAX_BYTES + 1
    actual = [
        file_click("cap", "boot.txt", 100, gui_apps=False),
        file_click("ss", "screen.svg", 100, gui_apps=False),
        file_click("run", "boot.run", gui_apps=False),
        file_click("viz", "mine.py", gui_apps=False),
        root_file_click("demo", "demo.cfg", gui_apps=False),
        root_file_click("demo", "demo.md", 100, gui_apps=False),
        root_file_click("demo", "demo.log", big, gui_apps=False),
    ]
    expected = [
        ("cap.dump boot.txt", ""),
        ("", ""),
        ("run boot.run", "run.edit boot.run"),
        ("proto.viz.dump mine.py", ""),
        "cfg.edit",
        "cfg.file demo.md",
        "",
    ]
    assert actual == expected


@pytest.mark.rule("links-print-without-desktop")
def test_a_list_cell_with_nothing_to_click_is_plain():
    """A column whose click comes back empty for a record leaves that cell without a link."""
    # Arrange
    run = folder_links("ss", gui_apps=False)["run"]
    assert run is not None
    column = Column("NAME", lambda record: record["name"], run=run)

    # Act
    actual = column.link({"name": "screen.svg", "bytes": 100})

    # Assert
    assert actual is None, "a screenshot with no desktop to open it on is plain text"


@pytest.mark.rule("links-print-without-desktop")
def test_a_written_file_clicks_as_its_listing_does(tmp_path):
    """A file termapy wrote clicks as it would in its folder's list, at the root or deeper; one outside the config folder has none."""
    # Arrange
    config = tmp_path / "rig" / "rig.cfg"
    (tmp_path / "rig" / "cap" / "deep").mkdir(parents=True)
    files = {
        "cap": tmp_path / "rig" / "cap" / "boot.txt",
        "root": tmp_path / "rig" / "notes.txt",
        "deep": tmp_path / "rig" / "cap" / "deep" / "more.txt",
        "outside": tmp_path / "elsewhere.txt",
    }
    for path in files.values():
        path.write_text("hello\n", encoding="utf-8")

    # Act
    actual = {
        (where, desktop): written_file_click(str(config), path, gui_apps=desktop)
        for where, path in files.items()
        for desktop in (True, False)
    }

    # Assert
    expected = {
        ("cap", True): "cap.show boot.txt",
        ("cap", False): "cap.dump boot.txt",
        ("root", True): "cfg.file notes.txt",
        ("root", False): "cfg.file notes.txt",
        ("deep", True): "cfg.file cap/deep/more.txt",
        ("deep", False): "cfg.file cap/deep/more.txt",
        ("outside", True): "",
        ("outside", False): "",
    }
    assert actual == expected


@pytest.mark.rule("links-print-without-desktop")
def test_the_newest_file_opens_prints_or_lists():
    """The palette's Show Newest: the viewer on a desktop; without one a capture prints, screenshots list; a script folder has none."""
    actual = [
        newest_click("cap", gui_apps=True),
        newest_click("cap", gui_apps=False),
        newest_click("ss", gui_apps=True),
        newest_click("ss", gui_apps=False),
        newest_click("run", gui_apps=False),
    ]
    expected = ["cap.show", "cap.dump", "ss.show", "ss.list", ""]
    assert actual == expected


class TestCfgInfo:
    @pytest.mark.rule("folder-links-declared")
    def test_json_is_the_files_by_folder(self, cli, capsys):
        """/cfg.info --json answers the files by folder, the root's apart with its report and no dotfile, no drawn tree."""
        # Arrange
        folder = Path(cli.ctx.config_path).parent
        (folder / "run").mkdir()
        (folder / "run" / "boot.run").write_text("# Boot\n", encoding="utf-8")
        (folder / ".hidden").write_text("x", encoding="utf-8")
        capsys.readouterr()

        # Act
        cli.repl.dispatch_full("/cfg.info --json")
        envelope = json.loads(capsys.readouterr().out.strip().splitlines()[-1])

        # Assert
        data = envelope["data"]
        root = [record["name"] for record in data["files"]]
        actual = (
            root[0],
            "rig.md" in root,
            ".hidden" in root,
            [record["name"] for record in data["folders"]["run"]],
            envelope["value"] == data["report"],
            envelope["output_lines"],
        )
        expected = ("rig.cfg", True, False, ["boot.run"], True, [])
        assert actual == expected, "each file once, as data, the tree not repeated as text"
        assert set(data["folders"]["run"][0]) == {"name", "bytes", "mtime", "age_s"}, (
            "the record every .list answers"
        )
