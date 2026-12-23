"""Tests for termapy.folders -- folder/file constants."""

import contextlib
import itertools
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from termapy.folders import (
    CAP,
    DUMPABLE,
    EXT_TO_FOLDER,
    FOLDER_EXTS,
    FOLDER_MIGRATIONS,
    FOLDER_NAMES,
    FOLDER_PATTERNS,
    FOLDERS,
    GENERATED,
    HISTORY_FILE,
    PROFILE_SUFFIX,
    PROFILE_TMP_GLOB,
    PROTO,
    SEQ_FILE,
    SHOWABLE,
    SYMBOLS_SUFFIX,
    FolderSpec,
    data_folder,
    default_file_name,
    inside,
    is_inside,
    new_file_name,
    read_atomic,
    shown_path,
    sidecar_path,
    write_atomic,
)
from termapy.help_dynamic import folder_dir
from termapy.plugins import FilesystemHandle
from termapy.variables import context_vars, folder_var_name, register_cfg_vars


class TestFolderSpec:
    def test_frozen(self):
        """A FolderSpec is frozen, so a folder's flags cannot be flipped at runtime."""
        spec = FolderSpec("test", "*.txt")
        # frozen dataclass rejects mutation
        with pytest.raises(AttributeError):
            spec.name = "other"  # ty: ignore[invalid-assignment]

    def test_defaults(self):
        """A bare FolderSpec is listable and dumpable, and not generated -- wiping by pattern is opt-in."""
        # Defaults represent the "standard browsable folder" case:
        # user-facing, contents safe to inspect/export, written by a person.
        spec = FolderSpec("test", "*.txt")
        assert spec.generated is False, "generated default (wiping by pattern is opt-in)"
        assert spec.showable is True, "showable default (user-facing)"
        assert spec.dumpable is True, "dumpable default (exportable)"
        assert spec.noun == "file", "a list counts files unless the row says what they are"
        assert spec.family == "", "a family is declared, never guessed from the name"


class TestFolders:
    def test_folder_set_is_pinned(self):
        """FOLDERS holds exactly these data folders; adding or dropping one is a deliberate edit."""
        expected = {
            "run",
            "proto",
            "plugin",
            "ss",
            "viz",
            "cap",
            "prof",
            "sym",
            "dev",
            "lib",
            "firmware",
        }
        assert set(FOLDER_NAMES) == expected, "the data-folder set changed"
        assert len(FOLDERS) == len(expected), "no duplicate folder entries"

    def test_folder_names_tuple(self):
        """FOLDER_NAMES is an immutable tuple including the run, proto, plugin, and sym folders."""
        assert isinstance(FOLDER_NAMES, tuple), "immutable"
        assert "run" in FOLDER_NAMES, "scripts folder"
        assert "proto" in FOLDER_NAMES, "protocol tests"
        assert "plugin" in FOLDER_NAMES, "plugins"
        assert "sym" in FOLDER_NAMES, "symbol tables"

    def test_generated_derived(self):
        """Only output folders (ss, cap, prof) are wipeable; user-authored run scripts are not."""
        assert "ss" in GENERATED, "screenshots generated"
        assert "cap" in GENERATED, "captures generated"
        assert "prof" in GENERATED, "profiles generated"
        assert "run" not in GENERATED, "scripts are written by a person"

    def test_showable_derived(self):
        """Both generated screenshots and authored scripts appear in folder listings."""
        assert "ss" in SHOWABLE, "screenshots showable"
        assert "run" in SHOWABLE, "scripts showable"

    def test_dumpable_derived(self):
        """Text folders like run can be dumped; binary screenshots in ss cannot."""
        assert "run" in DUMPABLE, "scripts dumpable"
        assert "ss" not in DUMPABLE, "screenshots not dumpable"

    def test_folder_patterns(self):
        """Each folder's glob is built from its extension: *.run, *.pro, and *.py."""
        assert FOLDER_PATTERNS["run"] == "*.run", "script glob"
        assert FOLDER_PATTERNS["proto"] == "*.pro", "proto glob"
        assert FOLDER_PATTERNS["plugin"] == "*.py", "plugin glob"

    def test_ext_to_folder(self):
        """A file extension routes to its home folder: .run, .pro, and .py each map to one."""
        assert EXT_TO_FOLDER[".run"] == "run", ".run -> run/"
        assert EXT_TO_FOLDER[".pro"] == "proto", ".pro -> proto/"
        assert EXT_TO_FOLDER[".py"] == "plugin", ".py -> plugin/"

    def test_migrations(self):
        """The legacy plural names captures, scripts, and plugins stay in the rename table."""
        old_names = [m[0] for m in FOLDER_MIGRATIONS]
        assert "captures" in old_names, "legacy name"
        assert "scripts" in old_names, "legacy name"
        assert "plugins" in old_names, "legacy name"

    def test_special_filenames(self):
        """Fixed names for history, capture sequence, symbol sidecar, and temp profiles hold."""
        assert HISTORY_FILE == ".cmd_history.txt", "history file"
        assert SEQ_FILE == ".cap_seq", "sequence counter"
        assert SYMBOLS_SUFFIX.startswith(".") and SYMBOLS_SUFFIX.endswith(".json"), (
            "symbol sidecar is a dotted .json suffix beside the cfg"
        )
        assert PROFILE_TMP_GLOB == "_profile_tmp_*.run", "temp profiles"


class TestNewFileName:
    """A new file gets its folder's extension once, appended when the typed name lacks it."""

    @pytest.mark.rule("file-name-default-ext")
    def test_a_bare_name_gets_the_extension_and_a_full_one_keeps_it(self):
        """file-name-default-ext, write side: boot -> boot.run, boot.run stays, never boot.run.run."""
        # Act
        actual = [new_file_name(name, ".run") for name in ("boot", "boot.run")]

        # Assert
        assert actual == ["boot.run", "boot.run"], "appended once, never doubled"

    def test_the_extension_table_mirrors_folders(self):
        """FOLDER_EXTS holds each folder's FolderSpec.ext, the one place a file type is said."""
        # Act
        actual = FOLDER_EXTS

        # Assert
        assert actual == {spec.name: spec.ext for spec in FOLDERS}, "derived, never hand-kept"
        assert actual["run"] == ".run" and actual["proto"] == ".pro", "termapy's own two types"


@pytest.mark.rule("sidecars-listed-once")
class TestSidecarPath:
    """A sidecar's path comes from the SIDECARS table: its folder there, else beside the .cfg."""

    def test_a_sidecar_lives_where_the_table_puts_it(self, tmp_path):
        """The history sits beside the config and the symbol table in sym/, each named for the config's stem."""
        # Arrange
        config = tmp_path / "bench" / "bench.cfg"

        # Act
        actual = (sidecar_path(config, ".history"), sidecar_path(config, ".symbols.json"))

        # Assert
        expected = (
            tmp_path / "bench" / "bench.history",
            tmp_path / "bench" / "sym" / "bench.symbols.json",
        )
        assert actual == expected, "the folder is the table's, the name the stem's"

    def test_a_suffix_the_table_lacks_is_refused(self, tmp_path):
        """A sidecar missing from SIDECARS is one a rename would leave behind, so its path is never built."""
        with pytest.raises(ValueError, match="Unknown sidecar"):
            sidecar_path(tmp_path / "bench.cfg", ".notes")


@pytest.mark.rule("data-folder-one-path")
class TestDataFolder:
    """A config's data folder is folders.data_folder: beside its .cfg, ``.`` with no config."""

    def test_a_data_folder_sits_beside_the_config_and_is_not_made(self, tmp_path):
        """proto/ is the cfg's sibling, a path whether or not it exists; asking creates nothing."""
        # Act
        actual = data_folder(tmp_path / "proj" / "proj.cfg", PROTO)

        # Assert
        assert actual == tmp_path / "proj" / "proto", "proto/ is a sibling of the cfg"
        assert not actual.exists(), "a read never writes"

    def test_no_config_is_the_working_folder(self):
        """With no config every data folder is ``.``, as ctx.fs.folder has always answered."""
        assert data_folder("", CAP) == Path(".")

    def test_a_name_the_table_lacks_is_refused(self, tmp_path):
        """A folder FOLDERS does not hold has no path."""
        with pytest.raises(ValueError, match="Unknown folder"):
            data_folder(tmp_path / "p.cfg", "caps")


@pytest.mark.rule("data-folder-one-path")
@pytest.mark.parametrize("has_config", [True, False], ids=["config", "no-config"])
def test_every_reader_names_the_same_folder(tmp_path, has_config):
    """ctx.fs.folder, /help's folder count and $(CFG.CAP_DIR) name the folder data_folder names, with a config and without."""
    # Arrange
    config_path = str(tmp_path / "bench" / "bench.cfg") if has_config else ""
    register_cfg_vars(lambda: config_path, dict, lambda: "")
    expected = data_folder(config_path, CAP).resolve()

    # Act
    actual = {
        "ctx.fs.folder": FilesystemHandle(_config_path=lambda: config_path).folder(CAP).resolve(),
        "/help": folder_dir(SimpleNamespace(config_path=config_path), CAP).resolve(),
        "$(CFG.CAP_DIR)": Path(context_vars()[folder_var_name(CAP)]()).resolve(),
    }

    # Assert
    assert actual == dict.fromkeys(actual, expected), "every reader names the same folder"


@pytest.mark.rule("json-files-written-whole")
class TestWriteAtomic:
    """A file is written beside itself and renamed into place, so a failed write leaves no part of it."""

    def test_a_rewrite_replaces_the_file_whole_and_leaves_no_partial(self, tmp_path):
        """The second write's text is the file, and nothing but the file is in the folder."""
        # Arrange
        target = tmp_path / "state.json"
        write_atomic(target, '{"n": 1}')

        # Act
        write_atomic(target, '{"n": 2}')

        # Assert
        actual = ([path.name for path in tmp_path.iterdir()], target.read_text(encoding="utf-8"))
        assert actual == (["state.json"], '{"n": 2}'), "the new text, and no .tmp beside it"

    def test_a_write_that_cannot_land_raises_and_removes_its_partial(self, tmp_path):
        """A rename that fails (a folder stands where the file goes) raises, and the partial is gone."""
        # Arrange
        target = tmp_path / "state.json"
        target.mkdir()

        # Act / Assert
        with pytest.raises(OSError):
            write_atomic(target, "{}")
        assert [path.name for path in tmp_path.iterdir()] == ["state.json"], "no partial left"


# Reads against a file another thread replaces without a pause.  On Windows
# about 3 in 100 unretried reads hit a rename (probe, 2026-12-18), so this many
# fail on a plain read every run and take a second or two.
_REWRITE_READS = 2000


@pytest.mark.rule("json-files-written-whole")
class TestReadAtomic:
    """A file write_atomic writes reads whole, even while another writer renames a new version over it."""

    def test_a_read_during_rewrites_gets_one_whole_version(self, tmp_path):
        """Each read returns one of the versions written: never a refusal, never a mix."""
        # Arrange
        target = tmp_path / "state.json"
        versions = ('{"n": 1}', '{"n": 2}')
        write_atomic(target, versions[0])
        stop = threading.Event()

        def rewrite() -> None:
            for text in itertools.cycle(versions):
                if stop.is_set():
                    return
                with contextlib.suppress(OSError):  # a write the reader keeps out; the next lands
                    write_atomic(target, text)

        writer = threading.Thread(target=rewrite, name="rewriter")
        writer.start()

        # Act
        try:
            reads = {read_atomic(target) for _ in range(_REWRITE_READS)}
        finally:
            stop.set()
            writer.join()

        # Assert
        expected = {text.encode() for text in versions}
        assert reads <= expected, "every read is one whole version"

    def test_a_missing_file_raises(self, tmp_path):
        """A file that is not there is an error at once, not a wait."""
        # Act / Assert
        with pytest.raises(FileNotFoundError):
            read_atomic(tmp_path / "missing.json")

    @pytest.mark.skipif(sys.platform != "win32", reason="an open that shares nothing is Windows'")
    def test_a_refusal_longer_than_a_rename_is_waited_out(self, tmp_path):
        """A file held a moment, as by a writer paused mid-rename on a loaded machine, reads once it is let go.

        The 0.86.0 sweep lost a live breadcrumb on py313 (1 read in 2000)
        after 75 ms of tries: a rename on an idle machine holds the file
        10 ms at most (probe, 2026-12-18), one paused by the scheduler as
        long as the pause.
        """
        # Arrange -- the file held with no sharing, let go after _HELD_S
        target = tmp_path / "state.json"
        write_atomic(target, '{"n": 1}')
        handle = _hold_unshared(target)
        release = threading.Timer(_HELD_S, _let_go, args=(handle,))
        release.start()

        # Act
        try:
            actual = read_atomic(target)
        finally:
            release.join()

        # Assert
        assert actual == b'{"n": 1}', "the read waited for the holder to let go"


# How long the test holds a file: past the 75 ms a write's tries span, well
# inside a read's.
_HELD_S = 0.2


def _hold_unshared(path: Path) -> int:
    """Open ``path`` sharing nothing, as a rename in progress holds it: any other open is refused."""
    if sys.platform != "win32":
        raise OSError("an open that shares nothing is Windows'")
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    generic_read, share_none, open_existing, normal = 0x80000000, 0, 3, 0x80
    handle = kernel32.CreateFileW(
        str(path), generic_read, share_none, None, open_existing, normal, None
    )
    if handle in (None, wintypes.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    return handle


def _let_go(handle: int) -> None:
    """Close a handle ``_hold_unshared`` opened."""
    if sys.platform != "win32":
        return
    import ctypes

    ctypes.WinDLL("kernel32").CloseHandle(handle)


class TestDefaultFileName:
    """A typed name may leave off its known extension; the helper probes, never guesses."""

    @pytest.mark.rule("file-name-default-ext")
    def test_default_file_name_adds_the_extension_only_when_that_file_exists(self, tmp_path):
        """A bare stem finds stem.run, and a stem with no such file stays as typed."""
        # Arrange
        (tmp_path / "hex_view.run").write_text("")

        # Act
        actual_found = default_file_name(tmp_path / "hex_view", ".run")
        actual_missing = default_file_name(tmp_path / "nothing", ".run")

        # Assert
        assert actual_found == tmp_path / "hex_view.run", (
            "the extension is added when that file exists"
        )
        assert actual_missing == tmp_path / "nothing", "the caller's not-found names what was typed"

    def test_the_name_as_typed_wins_when_both_exist(self, tmp_path):
        """A file named exactly as typed is opened even when name + ext also exists."""
        # Arrange
        (tmp_path / "notes").write_text("")
        (tmp_path / "notes.run").write_text("")

        # Act
        actual = default_file_name(tmp_path / "notes", ".run")

        # Assert
        assert actual == tmp_path / "notes", "the typed name is tried first"

    def test_a_full_name_is_not_extended_again(self, tmp_path):
        """A name that already carries its extension never becomes x.run.run."""
        # Arrange
        (tmp_path / "x.run").write_text("")

        # Act
        actual = default_file_name(tmp_path / "x.run", ".run")

        # Assert
        assert actual == tmp_path / "x.run"

    def test_a_dotted_stem_gets_the_extension(self, tmp_path):
        """v1.2 finds v1.2.run: the old "only with no suffix" rule never tried it."""
        # Arrange
        (tmp_path / "v1.2.run").write_text("")

        # Act
        actual = default_file_name(tmp_path / "v1.2", ".run")

        # Assert
        assert actual == tmp_path / "v1.2.run", "a dot in the stem is not an extension to respect"

    @pytest.mark.skipif(sys.platform == "win32", reason="Windows forbids * in file names")
    def test_a_mixed_folder_tries_only_the_name_as_typed(self, tmp_path):
        """With ext "*" (cap/, ss/) there is no known extension to add, even when trace* exists."""
        # Arrange
        (tmp_path / "trace*").write_text("")

        # Act
        actual = default_file_name(tmp_path / "trace", "*")

        # Assert
        assert actual == tmp_path / "trace", "'*' is a glob marker, never a suffix"

    def test_a_folder_is_not_the_file(self, tmp_path):
        """A folder named like the stem is passed over for the file with the extension."""
        # Arrange
        (tmp_path / "boot").mkdir()
        (tmp_path / "boot.run").write_text("")

        # Act
        actual = default_file_name(tmp_path / "boot", ".run")

        # Assert
        assert actual == tmp_path / "boot.run", "exists means is_file, so a folder never counts"

    def test_a_two_part_extension(self, tmp_path):
        """A multi-part suffix such as .profile.json is appended whole."""
        # Arrange
        (tmp_path / "board.profile.json").write_text("{}")

        # Act
        actual = default_file_name(tmp_path / "board", PROFILE_SUFFIX)

        # Assert
        assert actual == tmp_path / "board.profile.json"


class TestInside:
    @pytest.mark.rule("path-inside-one-check")
    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("x.json", "x.json"),
            ("sub/deep/x.json", "sub/deep/x.json"),
            ("sub/../x.json", "x.json"),
            (".", "."),
        ],
    )
    def test_a_name_that_stays_answers_its_path(self, tmp_path, name, expected):
        """A name below the folder, one that climbs and comes back, and the folder itself."""
        # Act
        actual = inside(tmp_path / "box", name)

        # Assert
        assert actual == (tmp_path / "box" / expected).resolve(), "resolved, under the folder"

    @pytest.mark.rule("path-inside-one-check")
    @pytest.mark.parametrize("name", ["../x.json", "sub/../../x.json", "..", "/etc/passwd"])
    def test_a_name_that_leaves_answers_none(self, tmp_path, name):
        """A climb out and an absolute path, which replaces the folder when joined."""
        assert inside(tmp_path / "box", name) is None, f"{name} leaves box/"

    def test_an_absolute_path_back_inside_is_inside(self, tmp_path):
        """An absolute path is judged by where it is, so one that names a file in the folder is inside."""
        # Arrange
        target = tmp_path / "box" / "x.json"

        # Act / Assert
        assert inside(tmp_path / "box", target) == target.resolve(), "absolute, but in box/"

    @pytest.mark.rule("path-inside-one-check")
    @pytest.mark.skipif(sys.platform != "win32", reason="Windows path forms")
    @pytest.mark.parametrize("form", ["rooted", "other drive"])
    def test_the_windows_forms_that_are_not_absolute_still_leave(self, tmp_path, form):
        """\\x and D:x are not absolute, so a text check passes them; resolving shows they leave."""
        # Arrange
        box = tmp_path / "box"
        drive = "Z:" if box.drive.upper() != "Z:" else "Y:"
        name = "\\Windows\\x.json" if form == "rooted" else f"{drive}x.json"

        # Act / Assert
        assert inside(box, name) is None, f"{name} leaves box/"

    @pytest.mark.rule("path-inside-one-check")
    def test_a_link_out_of_the_folder_is_outside(self, tmp_path):
        """A link inside the folder that points out of it is followed, so writing through it is refused."""
        # Arrange
        box = tmp_path / "box"
        box.mkdir()
        (tmp_path / "away").mkdir()
        try:
            (box / "door").symlink_to(tmp_path / "away", target_is_directory=True)
        except OSError:
            pytest.skip("this account cannot make symlinks")

        # Act / Assert
        assert inside(box, "door/x.json") is None, "the link leads out of box/"

    def test_is_inside_measures_a_relative_path_from_the_working_folder(self, tmp_path):
        """A relative path already means a place: is_inside reads it from the working folder, not the folder asked about."""
        # Arrange -- the working folder is tmp_path, and box/x.txt would be inside box/
        box = tmp_path / "box"
        box.mkdir()

        # Act
        with contextlib.chdir(tmp_path):
            relative = is_inside("x.txt", box)
            joined = inside(box, "x.txt")

        # Assert
        assert relative is False, "x.txt here is tmp_path/x.txt, outside box/"
        assert joined is not None, "the same name joined to box/ is inside it: the other function"

    def test_is_inside_takes_a_path_in_the_folder(self, tmp_path):
        """A path in the folder, at any depth, is inside; the folder's parent is not."""
        box = tmp_path / "box"
        assert is_inside(box / "a" / "b.txt", box) is True, "below box/"
        assert is_inside(tmp_path, box) is False, "box/'s parent"


class TestShownPath:
    @pytest.mark.rule("tui-paths-from-cfg-root")
    def test_a_path_under_the_root_starts_at_the_roots_name(self, tmp_path):
        """A file under the config root reads from the root's own name on, in either layer; one elsewhere keeps its full path."""
        # Arrange
        root = tmp_path / "termapy_cfg"
        paths = {
            "config layer": root / "rig" / "dev" / "adc.device.json",
            "global layer": root / "dev" / "board.device.json",
            "outside": tmp_path / "logs" / "run1.txt",
        }

        # Act
        actual = {where: shown_path(path, root) for where, path in paths.items()}

        # Assert
        expected = {
            "config layer": str(Path("termapy_cfg", "rig", "dev", "adc.device.json")),
            "global layer": str(Path("termapy_cfg", "dev", "board.device.json")),
            "outside": str(tmp_path / "logs" / "run1.txt"),
        }
        assert actual == expected
