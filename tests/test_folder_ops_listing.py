"""Tests for the shared listing producers in ``folder_ops``.

``list_entries`` / ``file_columns`` / ``format_file_lines`` / ``file_record``
feed every ``/x.list`` command, the TUI file pickers, and the MCP capture
records, so their order and shape are pinned here once rather than per
consumer.  So is what the generated folder subcommands declare they need.
"""

from __future__ import annotations

import os
import time

import pytest

from termapy.folder_ops import (
    build_folder_subcommands,
    file_columns,
    file_record,
    format_file_header,
    format_file_lines,
    list_entries,
)
from termapy.folders import FOLDERS


def _make(folder, name: str, payload: bytes, age_s: float = 0.0):
    """Write ``name`` into ``folder`` and back-date its mtime by ``age_s``."""
    path = folder / name
    path.write_bytes(payload)
    if age_s:
        stamp = time.time() - age_s
        os.utime(path, (stamp, stamp))
    return path


class TestListEntries:
    def test_newest_first_then_name_and_no_dotfiles(self, tmp_path):
        """The most recently modified file leads; dotfiles and subfolders never list."""
        # Arrange -- name order is b, a; mtime order puts a first.
        _make(tmp_path, "b.run", b"x", age_s=3600)
        _make(tmp_path, "a.run", b"x")
        _make(tmp_path, ".cmd_history.txt", b"x")
        (tmp_path / "sub").mkdir()

        # Act
        actual = [path.name for path in list_entries(tmp_path, "*")]

        # Assert
        assert actual == ["a.run", "b.run"], "newest first; dotfiles and folders excluded"

    def test_missing_folder_is_empty(self, tmp_path):
        """A folder not created yet lists as empty rather than raising."""
        assert list_entries(tmp_path / "nope", "*") == []


class TestFileColumns:
    def test_columns_are_padded_to_the_batch(self, tmp_path):
        """Names pad left, sizes pad right and ages pad left, each to the widest entry in the batch."""
        # Arrange
        short = _make(tmp_path, "a.run", b"x" * 10)
        long = _make(tmp_path, "longer_name.run", b"x" * 2048, age_s=3600)

        # Act
        rows = file_columns([long, short])

        # Assert
        assert rows[0].name == "longer_name.run" and rows[1].name == "a.run          ", (
            "names padded to the widest name"
        )
        assert rows[0].size == "2.0 KB" and rows[1].size == " 10  B", (
            "sizes right-aligned to the widest size, B under the B of KB"
        )
        assert rows[0].age == "60m ago " and rows[1].age == "just now", (
            "ages padded to the widest age, so a column after them lines up"
        )

    def test_age_column_is_at_least_as_wide_as_its_header(self, tmp_path):
        """A batch of short compact ages pads to UPDATED's width, so a detail column still starts under its header."""
        # Arrange -- every age is "3d ago", six cells, one narrower than "UPDATED"
        first = _make(tmp_path, "a.run", b"x", age_s=3 * 86400)
        second = _make(tmp_path, "b.run", b"x", age_s=3 * 86400)

        # Act
        rows = file_columns([first, second])
        header = format_file_header(rows, "TITLE")

        # Assert
        assert rows[0].age == "3d ago ", "age padded to the header's width"
        assert header.index("TITLE") == len(f"{rows[0].name}  {rows[0].size}  {rows[0].age}  "), (
            "the detail header starts where the detail column does"
        )

    def test_vanished_file_renders_question_marks(self, tmp_path):
        """A file deleted after globbing shows ? for size and age; the listing survives."""
        # Arrange -- a path that was globbed but no longer exists
        ghost = tmp_path / "gone.run"

        # Act
        actual = [line.rstrip() for line in format_file_lines([ghost])]

        # Assert
        assert actual == ["gone.run  ?  ?"], "a stat failure degrades one row, not the listing"

    def test_format_file_lines_joins_with_two_spaces(self, tmp_path):
        """Each line is name, size, and age separated by exactly two spaces."""
        path = _make(tmp_path, "a.run", b"x" * 10)
        assert format_file_lines([path]) == ["a.run  10  B  just now"]


class TestFileRecord:
    def test_shape_and_numeric_fields(self, tmp_path):
        """Records carry raw byte counts, age in seconds, and ISO mtime -- not prose."""
        # Arrange
        path = _make(tmp_path, "cap.bin", b"x" * 300, age_s=120)
        now = time.time()

        # Act
        actual = file_record(path, now=now)

        # Assert
        assert set(actual) == {"name", "bytes", "mtime", "age_s"}
        assert actual["bytes"] == 300, "raw byte count, never a humanized string"
        assert 119 <= actual["age_s"] <= 122, "age in seconds against the given now"
        assert actual["mtime"].count(":") == 2 and "T" in actual["mtime"], "ISO-8601 local"

    def test_vanished_file_keeps_the_shape(self, tmp_path):
        """A missing file still yields every key, with zero bytes and None times."""
        actual = file_record(tmp_path / "gone.bin")
        assert actual == {"name": "gone.bin", "bytes": 0, "mtime": None, "age_s": None}


class TestFolderSubcommandNeeds:
    @pytest.mark.rule("state-answered-by-gate")
    def test_every_folder_subcommand_needs_a_config(self):
        """Every generated folder subcommand declares config_loaded, so the gate answers for all."""
        # Arrange / Act
        undeclared = [
            f"{spec.name}.{sub}"
            for spec in FOLDERS
            for sub, command in build_folder_subcommands(spec.name).items()
            if not command.needs.config_loaded
        ]

        # Assert
        assert undeclared == [], (
            f"these would reach _folder_path with no config loaded: {undeclared}"
        )


@pytest.mark.rule("name-one-matcher")
class TestListPattern:
    """A folder's .list reads its one argument as a name pattern, the generic list and a family's own alike."""

    @pytest.mark.parametrize(
        ("command", "folder", "ext"),
        [("ss.list", "ss", ".svg"), ("run.list", "run", ".run"), ("proto.list", "proto", ".pro")],
    )
    def test_a_pattern_picks_the_names(self, cli, tmp_path, command, folder, ext):
        """Plain text contains, a wildcard is an anchored glob, and none matching is an empty success."""
        # Arrange
        where = tmp_path / "rig" / folder
        where.mkdir()
        for name in ("alpha", "beta"):
            (where / f"{name}{ext}").write_text("# Title\n", encoding="utf-8")

        # Act
        contains, glob, nothing = (
            cli.repl.dispatch(f"{command} {pattern}") for pattern in ("lph", "b*", "absent*")
        )

        # Assert
        actual = (
            [record["name"] for record in contains.data],
            [record["name"] for record in glob.data],
            (nothing.success, nothing.value),
        )
        expected = ([f"alpha{ext}"], [f"beta{ext}"], (True, 0))
        assert actual == expected, "the pattern filters the listing; nothing matching is no failure"

    def test_a_second_argument_is_refused(self, cli):
        """A word the list cannot read fails loud: /run.list > f.txt --json once succeeded and wrote nothing."""
        # Act
        result = cli.repl.dispatch("run.list > f.txt")

        # Assert
        assert result.success is False, "an argument the list ignored hid the misplaced redirect"
        assert "unexpected argument" in (result.error or ""), result.error
