"""Tests for ``config.rename_config``, ``folder_ops.rename_file``, ``config.delete_config``, ``config.write_config_file`` and ``folders.validate_file_stem``.

A config is ``termapy_cfg/<name>/<name>.cfg``: the folder carries the
run/, proto/, cap/ ... data, so renaming must move the folder and the
file together, with every stem-named sidecar, and never overwrite; deleting
removes the folder whole, and refuses before anything goes when it cannot.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from cfg_on_disk import write_config
from child_session import child_session

from termapy.config import (
    delete_config,
    delete_config_question,
    read_config_file,
    rename_config,
    write_config_file,
)
from termapy.config_resolve import resolve_config
from termapy.folder_ops import rename_file
from termapy.folders import validate_file_stem


def _make_cfg(root: Path, name: str, *, folder: str | None = None, history: bool = False):
    """A config in ``root/<folder or name>/<name>.cfg`` with a run/ folder."""
    cfg_folder = root / (folder or name)
    cfg_folder.mkdir(parents=True)
    path = cfg_folder / f"{name}.cfg"
    path.write_text(json.dumps({"title": name}), encoding="utf-8")
    (cfg_folder / "run").mkdir()
    (cfg_folder / "run" / "hello.run").write_text("/echo hi\n", encoding="utf-8")
    if history:
        (cfg_folder / f"{name}.history").write_text("/echo hi\n", encoding="utf-8")
    return path


class TestRenameConfig:
    @pytest.mark.rule("CFG-RENAME")
    def test_standard_layout_moves_folder_file_and_history(self, tmp_path):
        """A <name>/<name>.cfg rename moves the folder, its data and the history together."""
        # Arrange
        old = _make_cfg(tmp_path, "bench", history=True)

        # Act
        actual = rename_config(str(old), "lab")

        # Assert
        expected = tmp_path / "lab" / "lab.cfg"
        assert Path(actual) == expected, "returns the new .cfg path"
        assert expected.is_file() and not old.exists(), "file moved"
        assert (tmp_path / "lab" / "run" / "hello.run").is_file(), (
            "the folder (with its data) moved with the file"
        )
        assert (tmp_path / "lab" / "lab.history").is_file(), "history sidecar renamed"
        assert not (tmp_path / "bench").exists(), "old folder gone"

    def test_typed_extension_is_not_doubled(self, tmp_path):
        """A new name typed with .cfg is taken as the stem, not xm.cfg/xm.cfg.cfg."""
        # Arrange -- the user types the name WITH its extension
        old = _make_cfg(tmp_path, "xmitter")

        # Act
        actual = rename_config(str(old), "xm.cfg")

        # Assert -- xm/xm.cfg, not xm.cfg/xm.cfg.cfg (seen live)
        assert Path(actual) == tmp_path / "xm" / "xm.cfg"
        assert (tmp_path / "xm" / "xm.cfg").is_file()

    @pytest.mark.rule("sidecars-listed-once")
    def test_non_standard_layout_renames_only_the_file(self, tmp_path):
        """A folder not named after the config is left alone; only the .cfg is renamed."""
        # Arrange -- folder named differently from the config
        old = _make_cfg(tmp_path, "bench", folder="hardware")

        # Act
        actual = rename_config(str(old), "lab")

        # Assert
        assert Path(actual) == tmp_path / "hardware" / "lab.cfg"
        assert (tmp_path / "hardware").is_dir(), "a folder that is not named after the cfg stays"

    @pytest.mark.rule("CFG-RENAME")
    def test_refuses_to_overwrite_an_existing_config(self, tmp_path):
        """Renaming onto an existing config fails and moves nothing."""
        # Arrange
        old = _make_cfg(tmp_path, "bench")
        _make_cfg(tmp_path, "lab")

        # Act / Assert
        with pytest.raises(ValueError, match="already exists"):
            rename_config(str(old), "lab")
        assert old.is_file(), "nothing moved"

    def test_refuses_the_same_name(self, tmp_path):
        """Renaming a config to its current name is an error, not a silent no-op."""
        old = _make_cfg(tmp_path, "bench")
        with pytest.raises(ValueError, match="already named"):
            rename_config(str(old), "bench")

    def test_a_case_only_rename_goes_ahead(self, tmp_path):
        """bench to Bench renames the folder, the file and the history, on an OS that reads them as one name too.

        Windows found its own folder under the new spelling and refused it
        as an existing config (review 2026-11-26, F22).
        """
        # Arrange
        old = _make_cfg(tmp_path, "bench", history=True)

        # Act
        actual = rename_config(str(old), "Bench")

        # Assert -- names as listed, since exists() ignores case on Windows
        assert Path(actual) == tmp_path / "Bench" / "Bench.cfg", "returns the new .cfg path"
        assert [path.name for path in tmp_path.iterdir()] == ["Bench"], (
            "the folder takes the new spelling"
        )
        actual_files = sorted(path.name for path in (tmp_path / "Bench").iterdir())
        assert actual_files == ["Bench.cfg", "Bench.history", "run"], "the file and sidecar follow"

    @pytest.mark.rule("config-deleted-once")
    def test_a_title_that_was_the_name_follows_it(self, tmp_path):
        """A config titled with its old name is titled with the new one, so the title bar shows the name it now has."""
        # Arrange -- a config starts titled with its name (new_config)
        _, old = write_config(tmp_path, "bench", title="bench")

        # Act
        actual = rename_config(str(old), "pico")

        # Assert
        assert read_config_file(actual)["title"] == "pico"

    @pytest.mark.rule("config-deleted-once")
    def test_a_scratch_title_follows_it(self, tmp_path):
        """A scratch config still titled for its port takes the new name as its title, as a name-titled config does."""
        # Arrange
        _, old = write_config(
            tmp_path, "scratch-COM7", port="COM7", title="Scratch Config for COM7"
        )

        # Act
        actual = rename_config(str(old), "pico")

        # Assert
        assert read_config_file(actual)["title"] == "pico"

    @pytest.mark.rule("config-deleted-once")
    def test_a_title_the_user_set_is_kept(self, tmp_path):
        """A title that is not the old name is the user's, and a rename leaves it."""
        # Arrange
        _, old = write_config(tmp_path, "rig", title="Bench rig")

        # Act
        actual = rename_config(str(old), "lab")

        # Assert
        assert read_config_file(actual)["title"] == "Bench rig"


class TestRenameFile:
    def test_a_case_only_rename_goes_ahead(self, tmp_path):
        """boot.run to Boot is a rename, not a clash with the file itself (review 2026-11-26, F22)."""
        # Arrange
        (tmp_path / "boot.run").write_text("/print hi\n", encoding="utf-8")

        # Act
        actual = rename_file(tmp_path, "boot", "Boot", ".run")

        # Assert
        assert actual.name == "Boot.run", "returns the new path"
        assert [path.name for path in tmp_path.iterdir()] == ["Boot.run"], (
            "the file takes the new spelling"
        )

    def test_another_file_of_that_name_is_still_refused(self, tmp_path):
        """A rename onto a different existing file fails and moves nothing."""
        # Arrange
        (tmp_path / "boot.run").write_text("", encoding="utf-8")
        (tmp_path / "main.run").write_text("", encoding="utf-8")

        # Act / Assert
        with pytest.raises(ValueError, match="File already exists: main.run"):
            rename_file(tmp_path, "boot", "main", ".run")
        assert (tmp_path / "boot.run").is_file(), "nothing moved"

    @pytest.mark.rule("did-you-mean-one")
    def test_a_stem_in_a_mixed_folder_names_the_whole_file(self, tmp_path):
        """In cap/, which reads whole names only, log1 for log1.txt fails offering log1.txt."""
        # Arrange
        (tmp_path / "log1.txt").write_text("", encoding="utf-8")

        # Act / Assert
        with pytest.raises(ValueError, match=r"File not found: log1 -- did you mean log1\.txt\?"):
            rename_file(tmp_path, "log1", "run1", "*")

    def test_missing_config(self, tmp_path):
        """A config path that does not exist raises FileNotFoundError."""
        with pytest.raises(FileNotFoundError):
            rename_config(str(tmp_path / "nope" / "nope.cfg"), "lab")

    @pytest.mark.parametrize("bad", ["", "a b", "a/b", "a\\b", ".hidden", "..", "nul", "a:b"])
    def test_refuses_names_that_cannot_be_a_stem(self, tmp_path, bad):
        """Empty, spaced, path-separated or dot-led names are refused before any move."""
        old = _make_cfg(tmp_path, "bench")
        with pytest.raises(ValueError):
            rename_config(str(old), bad)
        assert old.is_file(), "nothing moved"


class TestValidateFileStem:
    def test_good_names_pass(self):
        """Ordinary names with underscores or hyphens validate as None (no reason)."""
        assert validate_file_stem("smoke_test") is None
        assert validate_file_stem("bench-2") is None

    @pytest.mark.parametrize(
        "bad, fragment",
        [
            ("", "required"),
            ("a b", "spaces"),
            ("a/b", "separators"),
            ("a\\b", "separators"),
            (".hidden", "dot"),
        ],
    )
    def test_bad_names_say_why(self, bad, fragment):
        """Each kind of bad stem returns a reason naming the specific problem."""
        reason = validate_file_stem(bad)
        assert reason is not None and fragment in reason

    @pytest.mark.rule("names-portable")
    @pytest.mark.parametrize(
        "name", ["con", "CON", "Nul", "aux.cfg", "com3", "COM9.old", "lpt\u00b9", "conin$"]
    )
    def test_a_device_name_is_refused_in_any_case_and_with_any_extension(self, name):
        """Windows' device names are refused on every OS, case ignored, and with an extension too: con.cfg is CON."""
        reason = validate_file_stem(name)
        assert reason == f"Name is reserved, a device name on Windows: {name}", reason

    @pytest.mark.rule("names-portable")
    @pytest.mark.parametrize(
        "name, expected",
        [
            ("a:b", "Name may not contain ':': a:b"),
            ("a|b", "Name may not contain '|': a|b"),
            ("what?", "Name may not contain '?': what?"),
            ("a*", "Name may not contain '*': a*"),
            ('say"hi', "Name may not contain '\"': say\"hi"),
            ("a<b>", "Name may not contain '<': a<b>"),
            ("bench.", "Name may not end with a dot: bench."),
        ],
    )
    def test_a_character_some_os_refuses_is_refused_everywhere(self, name, expected):
        """Windows' reserved characters and a trailing dot are refused, each named."""
        assert validate_file_stem(name) == expected

    @pytest.mark.rule("names-portable")
    @pytest.mark.parametrize(
        "name",
        [
            "com10",
            "console",
            "conf",
            "auxiliary",
            "lpt",
            "nul_test",
            "com3_bench",
            "scratch-COM3",
            "v1.2",
        ],
    )
    def test_a_name_that_only_resembles_a_device_is_fine(self, name):
        """Only the device name itself, before any extension, is reserved: com10, console and scratch-COM3 pass."""
        assert validate_file_stem(name) is None


class TestRenameCarriesEverySidecar:
    """Every stem-named sidecar in ``folders.SIDECARS`` follows a rename."""

    @pytest.mark.rule("CFG-RENAME")
    def test_log_report_profile_and_symbol_table_follow(self, tmp_path):
        """Log, report, profile and sym/ table are renamed too; no old-name file remains."""
        # Arrange -- the sidecars a real session leaves behind, log included
        old = _make_cfg(tmp_path, "bench", history=True)
        folder = old.parent
        (folder / "bench.log").write_text("> hi", encoding="utf-8")
        (folder / "bench.md").write_text("# Project: bench", encoding="utf-8")
        (folder / "bench.profile.json").write_text("{}", encoding="utf-8")
        (folder / "sym").mkdir()
        (folder / "sym" / "bench.symbols.json").write_text("{}", encoding="utf-8")

        # Act
        rename_config(str(old), "lab")

        # Assert
        lab = tmp_path / "lab"
        for name in ("lab.history", "lab.log", "lab.md", "lab.profile.json"):
            assert (lab / name).is_file(), f"{name} followed the rename"
        assert (lab / "sym" / "lab.symbols.json").is_file(), (
            "the symbol table followed, inside sym/"
        )
        left = sorted(path.name for path in lab.rglob("bench*"))
        assert left == [], f"nothing keeps the old name: {left}"


@pytest.mark.rule("config-deleted-once")
class TestRenamePutsBackAPartialMove:
    """A rename that stops partway puts back every file it moved, and says nothing was renamed."""

    @pytest.mark.rule("CFG-RENAME")
    def test_a_sidecar_that_cannot_move_puts_the_rest_back(self, tmp_path):
        """A sidecar whose new name a folder holds stops the rename, and the .cfg and history moved before it go back."""
        # Arrange -- bench.log cannot become lab.log: a folder has that name
        old = _make_cfg(tmp_path, "bench", history=True)
        folder = old.parent
        (folder / "bench.log").write_text("> hi", encoding="utf-8")
        (folder / "lab.log").mkdir()

        # Act
        with pytest.raises(OSError) as caught:
            rename_config(str(old), "lab")

        # Assert
        actual = sorted(path.name for path in folder.iterdir())
        expected = ["bench.cfg", "bench.history", "bench.log", "lab.log", "run"]
        assert actual == expected, "every file moved before the failure went back"
        assert not (tmp_path / "lab").exists(), "the folder kept its name"
        assert str(caught.value).startswith("Nothing renamed: bench.log could not be moved"), (
            "the error names the file that stopped it"
        )

    @pytest.mark.skipif(
        sys.platform != "win32", reason="only Windows refuses to rename an open file"
    )
    @pytest.mark.rule("CFG-RENAME")
    def test_a_log_held_open_puts_the_rest_back(self, tmp_path):
        """A log another program holds open stops the rename at the log, and the .cfg and history go back (2026-12-22)."""
        # Arrange -- as a second session holds its log
        old = _make_cfg(tmp_path, "bench", history=True)
        folder = old.parent
        log = folder / "bench.log"
        log.write_text("> hi", encoding="utf-8")

        # Act
        with log.open(encoding="utf-8"), pytest.raises(OSError) as caught:
            rename_config(str(old), "lab")

        # Assert
        actual = sorted(path.name for path in folder.iterdir())
        expected = ["bench.cfg", "bench.history", "bench.log", "run"]
        assert actual == expected, "the config is whole under its old name"
        assert str(caught.value).startswith("Nothing renamed: bench.log could not be moved"), (
            "the error names the file that stopped it"
        )


@pytest.mark.rule("config-deleted-once")
class TestAConfigOpenInAnotherTermapy:
    """A config another running termapy has loaded is neither renamed nor deleted, and the error names that session."""

    @pytest.mark.rule("CFG-BUSY")
    def test_a_rename_is_refused_and_names_the_session(self, tmp_path):
        """The rename refuses before it moves anything, naming the session by its frontend and PID."""
        # Arrange
        old = _make_cfg(tmp_path, "bench", history=True)
        state = os.environ["TERMAPY_STATE_DIR"]

        # Act
        with (
            child_session(state, config=str(old), open_port="COM4") as (_, crumb),
            pytest.raises(OSError) as caught,
        ):
            rename_config(str(old), "lab")

        # Assert
        actual = str(caught.value)
        expected = f"Config in use, nothing renamed: bench is open in termapy cli, PID {crumb.pid}"
        assert actual == expected, "the error names the session to close"
        assert old.is_file(), "the config kept its name"
        assert not (tmp_path / "lab").exists(), "nothing moved to the new name"

    @pytest.mark.rule("CFG-BUSY")
    def test_a_delete_is_refused_and_names_the_session(self, tmp_path):
        """The delete refuses before it removes anything, naming the session by its frontend and PID."""
        # Arrange
        path = _make_cfg(tmp_path, "bench")
        state = os.environ["TERMAPY_STATE_DIR"]

        # Act
        with (
            child_session(state, config=str(path), open_port="COM4") as (_, crumb),
            pytest.raises(OSError) as caught,
        ):
            delete_config(path)

        # Assert
        actual = str(caught.value)
        expected = f"Config in use, nothing deleted: bench is open in termapy cli, PID {crumb.pid}"
        assert actual == expected, "the error names the session to close"
        assert (path.parent / "run" / "hello.run").is_file(), "the folder is whole"


@pytest.mark.rule("config-deleted-once")
class TestDeleteConfig:
    """``delete_config`` removes a config's whole folder, or only its own files."""

    @pytest.mark.rule("CFG-DELETE")
    def test_the_standard_layout_loses_its_whole_folder(self, tmp_path):
        """The folder named after the config goes with the .cfg, run script and all."""
        # Arrange
        path = _make_cfg(tmp_path, "mydev", history=True)

        # Act
        actual_count = delete_config(path)

        # Assert
        assert actual_count == 3, "the .cfg, its history and the run script"
        assert not path.parent.exists(), "the folder is gone"
        assert list(tmp_path.iterdir()) == [], "nothing is left aside"

    def test_twice_in_a_row_the_second_is_not_found(self, tmp_path):
        """A deleted config is gone: deleting it again names it as not found."""
        # Arrange
        path = _make_cfg(tmp_path, "mydev")
        delete_config(path)

        # Act / Assert
        with pytest.raises(FileNotFoundError, match="Config not found: mydev"):
            delete_config(path)

    def test_a_shared_folder_keeps_everything_but_the_config(self, tmp_path):
        """A config in a folder of another name takes only its .cfg and stem-named sidecars."""
        # Arrange
        path = _make_cfg(tmp_path, "mydev", folder="shared", history=True)

        # Act
        actual_count = delete_config(path)

        # Assert
        assert actual_count == 2, "the .cfg and its history"
        assert (tmp_path / "shared" / "run" / "hello.run").is_file(), "the folder's script stays"

    def test_a_folder_left_aside_by_a_failed_delete_is_cleared(self, tmp_path):
        """A .<name>.deleting leftover is removed, not mistaken for an obstacle."""
        # Arrange
        path = _make_cfg(tmp_path, "mydev")
        leftover = tmp_path / ".mydev.deleting"
        leftover.mkdir()
        (leftover / "stale.txt").write_text("x", encoding="utf-8")

        # Act
        delete_config(path)

        # Assert
        assert list(tmp_path.iterdir()) == [], "the config and the leftover are both gone"

    @pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to move an open file")
    @pytest.mark.rule("CFG-DELETE")
    def test_a_config_held_open_is_refused_with_nothing_removed(self, tmp_path):
        """A file another program holds open blocks the rename aside, so nothing is deleted."""
        # Arrange
        path = _make_cfg(tmp_path, "mydev")
        held = path.parent / "mydev.log"

        # Act
        with open(held, "w", encoding="utf-8"), pytest.raises(OSError, match="nothing deleted"):
            delete_config(path)

        # Assert
        assert path.is_file(), "the .cfg is still there"
        assert (path.parent / "run" / "hello.run").is_file(), "so is the run script"

    @pytest.mark.rule("CFG-DELETE")
    def test_the_question_counts_what_goes(self, tmp_path):
        """The one delete question, word for word, as every frontend shows it."""
        # Arrange
        path = _make_cfg(tmp_path, "mydev")
        expected = (
            f"Delete config 'mydev' and its folder {path.parent} (2 files, "
            "its run/ folder included)? This cannot be undone."
        )

        # Act
        actual = delete_config_question(path)

        # Assert
        assert actual == expected

    @pytest.mark.parametrize(
        ("folders", "expected_tail"),
        [
            ((), "(1 file)"),
            (("cap", "log"), "(3 files, its cap/ and log/ folders included)"),
            (("run", "cap", "log"), "(4 files, its cap/, log/ and run/ folders included)"),
        ],
    )
    def test_the_question_names_only_the_folders_that_hold_files(
        self, tmp_path, folders, expected_tail
    ):
        """A fresh config's question claims no scripts or captures; a used one names its folders, sorted."""
        # Arrange
        folder = tmp_path / "bench"
        folder.mkdir()
        path = folder / "bench.cfg"
        path.write_text("{}", encoding="utf-8")
        (folder / "empty").mkdir()
        for name in folders:
            (folder / name).mkdir()
            (folder / name / "one.txt").write_text("x", encoding="utf-8")

        # Act
        actual = delete_config_question(path)

        # Assert
        assert (
            actual
            == f"Delete config 'bench' and its folder {folder} {expected_tail}? This cannot be undone."
        )


class TestRenameAndWriteFailures:
    """A rename or a write that fails partway leaves the config as it was, findable by its name."""

    @pytest.mark.skipif(
        sys.platform != "win32",
        reason="only Windows refuses to move a folder with a file open in it",
    )
    @pytest.mark.rule("CFG-RENAME")
    def test_a_refused_folder_move_leaves_the_config_where_it_was(self, tmp_path):
        """A folder move the OS refuses undoes the file renames, so the config keeps its name and is found."""
        # Arrange -- a file held open inside the folder
        old = _make_cfg(tmp_path, "bench", history=True)
        held = (old.parent / "run" / "hello.run").open(encoding="utf-8")

        # Act
        try:
            with pytest.raises(OSError):
                rename_config(str(old), "lab")
        finally:
            held.close()

        # Assert
        actual = sorted(path.name for path in old.parent.iterdir())
        assert actual == ["bench.cfg", "bench.history", "run"], "every rename was undone"
        assert not (tmp_path / "lab").exists(), "nothing was left under the new name"

    def test_a_write_that_fails_partway_leaves_the_old_config(self, tmp_path):
        """A write that fails partway (a value JSON cannot hold) leaves the old file whole and no partial beside it."""
        # Arrange
        path = tmp_path / "bench.cfg"
        write_config_file(path, {"title": "old"})

        # Act
        with pytest.raises(TypeError):
            write_config_file(path, {"title": "new", "note": object()})

        # Assert
        actual = (
            json.loads(path.read_text(encoding="utf-8")),
            sorted(p.name for p in tmp_path.iterdir()),
        )
        assert actual == ({"title": "old"}, ["bench.cfg"]), "the old config, whole, and no .tmp"

    def test_a_dotted_name_resolves_to_its_own_config(self, tmp_path, monkeypatch):
        """A bare name with a dot is the config's whole name: v1.2 finds v1.2/v1.2.cfg, not v1/v1.cfg."""
        # Arrange
        old = _make_cfg(tmp_path, "v1.2")
        monkeypatch.setenv("TERMAPY_CFG_DIR", str(tmp_path))

        # Act
        actual = resolve_config("v1.2")

        # Assert
        assert actual == str(old)

    def test_a_typed_cfg_extension_still_comes_off(self, tmp_path, monkeypatch):
        """A name typed with .cfg resolves as the bare name does."""
        # Arrange
        old = _make_cfg(tmp_path, "bench")
        monkeypatch.setenv("TERMAPY_CFG_DIR", str(tmp_path))

        # Act
        actual = resolve_config("bench.cfg")

        # Assert
        assert actual == str(old)
