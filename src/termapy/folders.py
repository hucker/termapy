"""Folder and file constants -- single source of truth.

Pure constants with no Textual or serial dependencies, plus the two
operations that create and remove a per-config data folder and the one
lookup that lets a typed file name leave off its extension.  Import
freely from any module.

A data folder exists while something is in it, and not otherwise.
Reads never create one: listing an absent ``cap/`` is "empty", not an
error.  Writes always create one: every code path that puts a file in a
data folder, or opens the folder in the file manager so the user can
drop a file in, goes through :func:`ensure_folder`.  Empty ones are
removed by :func:`prune_empty_folders` at config load and at app stop
(``ReplEngine.fire_lifecycle``), so a config that never captures or
scripts holds just its cfg, log, history and report.  ``--demo`` ships
the four folders it populates (``run/ proto/ plugin/ sym/``).  This is a
rule, not a migration: it holds for the folder ``/cap.delete *`` empties
next month as much as for one an older termapy created eagerly.
``tests/test_architecture.py`` keeps a raw ``mkdir`` off data folders.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from termapy.matching import closest, did_you_mean

if TYPE_CHECKING:
    from collections.abc import Iterable
    from importlib.resources.abc import Traversable


@dataclass(frozen=True)
class FolderSpec:
    """Definition of a per-config data folder.

    Defaults represent the common ("standard browsable folder") case:
    user-facing, contents safe to inspect/export, written by a person.
    Override flags only when an entry departs from that shape.

    Attributes:
        name: Folder name under the cfg dir.
        ext: File extension that identifies entries (``.run``, ``.py``,
            ...).  Use ``"*"`` for mixed-content folders (``ss``, ``cap``).
        generated: True when termapy writes the folder's files (screenshots,
            captures, profiles), so ``/<name>.delete`` takes a pattern and
            may remove many at once.  Default False: a folder of what a
            person wrote deletes one named file at a time, after a yes.
        showable: True when the folder appears in user-facing listings
            (``/help``, ``/cfg.info``, the title-bar buttons).  Default
            True -- override to False for an internal/secret folder.
        dumpable: True when ``/<name>.dump`` may export folder contents.
            Default True -- override to False for folders whose contents
            shouldn't leave the session (e.g. screenshots = binary
            artifacts, not exportable as text).
        family: The command the folder's ``list``/``explore``/``show``/
            ``dump``/``rename``/``delete`` family hangs under (``run.profile``
            for ``prof/``, ``proto.viz`` for ``viz/``).  Every data folder has
            one, mounted whole from ``folder_ops.build_folder_subcommands``
            (registry ``folder-family-from-table``); a family may replace
            ``list`` alone with a listing of its own (``/run.list`` adds each
            script's title, ``/dev.list`` shows the loaded devices).
        noun: What ``.list`` counts in and ``/help`` heads its table with
            (``script``, ``screenshot``, ``part``); pluralized by appending
            ``s``.
        open: The command a click on one of its files runs, the file's name
            after it (``run``, ``proto.run``); ``""`` takes ``<family>.show``,
            the system viewer.
        edit: The command the dim ``edit`` beside a name runs (``run.edit``);
            ``""`` for none.  ``open`` and ``edit`` are the one answer to what
            a click on a file does, in every ``.list`` table and in
            ``/cfg.info``'s tree (registry ``folder-links-declared``).
    """

    name: str
    ext: str
    generated: bool = False
    showable: bool = True
    dumpable: bool = True
    family: str = ""
    noun: str = "file"
    open: str = ""
    edit: str = ""

    @property
    def open_command(self) -> str:
        """The command a click on one of the folder's files runs; ``""`` for none."""
        if self.open:
            return self.open
        return f"{self.family}.show" if self.family and self.showable else ""

    @property
    def print_command(self) -> str:
        """The command that prints one of the folder's files in the log window, its ``.dump``; ``""`` for none.

        What a click runs in place of ``<family>.show`` where the session
        has no desktop to open the viewer on (``folder_ops.file_click``).
        """
        return f"{self.family}.dump" if self.family and self.dumpable else ""

    @property
    def pattern(self) -> str:
        """Glob pattern derived from extension."""
        return f"*{self.ext}" if self.ext != "*" else "*"


# Per-config data folders -- the master list.  Everything else derives
# from this.  Convention: a folder with no flags is a standard browsable
# folder (showable + dumpable, written by a person).  Add ``generated=True``
# for folders of termapy's own output, safe to wipe by pattern; add ``dumpable=False`` when contents are
# binary / shouldn't be exported.
FOLDERS = [
    FolderSpec("run", ".run", family="run", noun="script", open="run", edit="run.edit"),
    FolderSpec("proto", ".pro", family="proto", noun="script", open="proto.run", edit="proto.edit"),
    FolderSpec("plugin", ".py", family="plugin", edit="plugin.edit"),
    FolderSpec("ss", "*", generated=True, dumpable=False, family="ss", noun="screenshot"),
    # Packet visualizers the proto debug screen decodes with, so the family
    # is /proto's.
    FolderSpec("viz", ".py", family="proto.viz", noun="visualizer", edit="proto.viz.edit"),
    FolderSpec("cap", "*", generated=True, family="cap"),
    FolderSpec("prof", ".csv", generated=True, family="run.profile", noun="profile"),
    # Symbol tables (*.symbols.json) and, later, user converter modules.  A
    # click on a table loads it.
    FolderSpec("sym", "*", family="sym", noun="table", open="sym.load"),
    # Memory-mapped device register files (*.device.json).  Static chip
    # facts, not build output -- see termapy.devices.  /dev.list shows the
    # loaded devices in place of the files: a file here IS a loaded device.
    FolderSpec("dev", ".device.json", family="dev", noun="device file"),
    # The device library: parts a config picks FROM (nothing here loads).
    # A nested vendor/type/family tree, so the top folder is the data
    # folder and the pattern sees only root-level files; /dev.lib lists its
    # parts (termapy.devices.scan_library) in place of the files.  After
    # "dev" so .device.json keeps mapping to dev/ in EXT_TO_FOLDER.  Exists
    # at the cfg root too, like plugin/ and dev/ -- the per-config one wins
    # a name clash.
    FolderSpec("lib", ".device.json", family="dev.lib", noun="part"),
    # Device-side code copied for this config's board: /firmware.copy and
    # /board.firmware write here unless told otherwise.  Mixed content
    # (.c, .h, .py), written by termapy but then the user's to edit; what
    # termapy ships is /firmware.lib.
    FolderSpec("firmware", "*", family="firmware", edit="firmware.edit"),
]

# -- Derived from FOLDERS (do not edit manually) ------------------------------

# Named folder constants -- for use in imports instead of bare strings.
# These are derived from FOLDERS so the name string is defined exactly once.
_BY_NAME = {f.name: f for f in FOLDERS}


def spec_for(name: str) -> FolderSpec | None:
    """The ``FOLDERS`` row for folder ``name``, or None for a folder the table does not hold."""
    return _BY_NAME.get(name)


RUN = _BY_NAME["run"].name
PROTO = _BY_NAME["proto"].name
PLUGIN = _BY_NAME["plugin"].name
SS = _BY_NAME["ss"].name
VIZ = _BY_NAME["viz"].name
CAP = _BY_NAME["cap"].name
PROF = _BY_NAME["prof"].name
SYM = _BY_NAME["sym"].name
DEV = _BY_NAME["dev"].name
LIB = _BY_NAME["lib"].name
FIRMWARE = _BY_NAME["firmware"].name

# All folder names as a tuple
FOLDER_NAMES = tuple(f.name for f in FOLDERS)

# The subfolder of proto/ that /proto.run writes its JSON results in:
# termapy's output inside a folder of what a person writes, so changing it
# needs no edit_files (registry authored-writes-need-edit-files).
PROTO_RESULTS = "test"

# Folder name -> glob pattern
FOLDER_PATTERNS = {f.name: f.pattern for f in FOLDERS}

# Folder name -> file extension (``"*"`` for a mixed folder)
FOLDER_EXTS = {f.name: f.ext for f in FOLDERS}

# File extension -> folder name (first folder wins for shared extensions)
EXT_TO_FOLDER = {}
for _f in FOLDERS:
    if _f.ext != "*" and _f.ext not in EXT_TO_FOLDER:
        EXT_TO_FOLDER[_f.ext] = _f.name

# Capability sets
GENERATED = frozenset(f.name for f in FOLDERS if f.generated)
SHOWABLE = frozenset(f.name for f in FOLDERS if f.showable)
DUMPABLE = frozenset(f.name for f in FOLDERS if f.dumpable)

# -- Migration ----------------------------------------------------------------

FOLDER_MIGRATIONS = [
    ("captures", "cap"),
    ("scripts", "run"),
    ("plugins", "plugin"),
]

# -- Special filenames --------------------------------------------------------

# A config file: termapy_cfg/<name>/<name>.cfg (config.CONFIG_GLOB finds them).
CONFIG_SUFFIX = ".cfg"
# Per-config history lives NEXT TO the config file as <stem>.history;
# HISTORY_FILE is only the no-config fallback name (in the cfg root).
HISTORY_FILE = ".cmd_history.txt"
HISTORY_SUFFIX = ".history"
LOG_SUFFIX = ".log"
# The MCP server's session log, beside the TUI's <stem>.log (session_log).
MCP_LOG_SUFFIX = ".mcp.log"
# The /cfg.info project report, also written at exit.
INFO_REPORT_SUFFIX = ".md"
# The v2 device profile the MCP host auto-loads by convention.
PROFILE_SUFFIX = ".profile.json"
# The symbol table, in the sym/ folder (it lived beside the cfg until
# 2026-09; prepare_cfg_folder migrates it at load).
SYMBOLS_SUFFIX = ".symbols.json"
SEQ_FILE = ".cap_seq"
# /run.profile.cmd's temporary one-line script, deleted when its run ends; a
# config load sweeps one a killed process left.
PROFILE_TMP_PREFIX = "_profile_tmp_"
PROFILE_TMP_GLOB = f"{PROFILE_TMP_PREFIX}*{FOLDER_EXTS[RUN]}"

# -- Stem-named sidecars ------------------------------------------------------

# Every file named after the config's stem, with the folder it lives in
# (None = beside the .cfg).  ONE table: rename_config carries each of these
# to the new name, and prepare_cfg_folder moves any that has a folder out of
# the root at load.  A sidecar missing from here is a sidecar the rename
# will miss -- which is how <stem>.log got left behind.
SIDECARS: tuple[tuple[str, str | None], ...] = (
    (HISTORY_SUFFIX, None),
    (LOG_SUFFIX, None),
    (MCP_LOG_SUFFIX, None),
    (INFO_REPORT_SUFFIX, None),
    (PROFILE_SUFFIX, None),
    (SYMBOLS_SUFFIX, SYM),
)


def sidecar_path(config_path: str | Path, suffix: str) -> Path:
    """Where a config's ``<stem><suffix>`` sidecar lives: its ``SIDECARS`` folder, else beside the ``.cfg``.

    The one place a sidecar's path is built (review 2026-11-26, D10), so a
    sidecar is where ``rename_config`` and ``prepare_cfg_folder`` look for
    it.  A path, whether or not the file exists.

    Raises:
        ValueError: ``suffix`` is not a sidecar: one missing from the table
            is one a rename would leave behind.
    """
    homes = dict(SIDECARS)
    if suffix not in homes:
        raise ValueError(f"Unknown sidecar: {suffix}")
    config = Path(config_path)
    folder = homes[suffix]
    home = data_folder(config, folder) if folder else config.parent
    return home / f"{config.stem}{suffix}"


def data_folder(config_path: str | Path, name: str) -> Path:
    """A config's data folder ``name`` (any ``FOLDERS`` key) beside its ``.cfg``; ``.`` with no config.

    The one place a data folder's path is built (registry
    ``data-folder-one-path``), so a command (``ctx.fs.folder``), a variable
    (``$(CFG.CAP_DIR)``), a tooltip and a ``/help`` count name the same
    folder.  A location, whether or not the folder exists: asking creates
    nothing (registry ``reads-never-write``); a write makes it with
    ``ensure_folder``.  With no config (``""``) every data folder is the
    working folder, ``.``.

    Raises:
        ValueError: ``name`` is not a ``FOLDERS`` key.
    """
    spec = spec_for(name)
    if spec is None:
        raise ValueError(f"Unknown folder: {name!r}")
    return Path(config_path).parent / spec.name if config_path else Path(".")


# The command that prints any file in a config's folder to the log window,
# its path relative to the folder after it: the click on a file whose folder,
# or the root, declares none (a .json in sym/, a .history at the root).
FILE_PRINT = "cfg.file"

# A click on a file larger than this opens it in the system viewer
# (FILE_PRINT --display) instead of printing it: a device file converted
# from a vendor SVD runs to megabytes and stalls the log window.
FILE_PRINT_MAX_BYTES = 10 * 1024

# A data folder's .dump reads at most this much of a file and says when it
# stopped short: a capture in cap/ can run to megabytes (review 2026-11-26, F15).
DUMP_MAX_BYTES = 256 * 1024

# What a click on a config's own file at its folder's root opens, by the
# suffix after the config's stem: the root's half of what FolderSpec's open
# and edit declare for a data folder (registry folder-links-declared).  A
# root file with none here prints with FILE_PRINT.
ROOT_FILE_OPEN: dict[str, str] = {
    CONFIG_SUFFIX: "cfg.edit",
    INFO_REPORT_SUFFIX: "edit.info",
    LOG_SUFFIX: "edit.log",
}

# The ROOT_FILE_OPEN suffixes whose command opens the system editor, a
# desktop app: where the session has no desktop the user sees (gui_apps)
# that file prints with FILE_PRINT instead.  The config opens in termapy's
# own editor, so its click stays (registry links-print-without-desktop).
ROOT_FILE_DESKTOP: frozenset[str] = frozenset({INFO_REPORT_SUFFIX, LOG_SUFFIX})

# How many of a session log's newest lines a click prints where there is
# no desktop to open the log on (the Log button, a /log.list row).
LOG_TAIL_LINES = 40

# -- Containment: whether a path stays in a folder ----------------------------


def inside(folder: Path | str, name: Path | str) -> Path | None:
    """``name`` under ``folder``, resolved, or ``None`` when it lands outside ``folder``.

    The one test of whether a path stays in a folder (registry
    ``path-inside-one-check``).  ``..`` is collapsed and links are followed
    before asking, so a climb out, an absolute path (which replaces
    ``folder`` when joined) and the Windows forms that are not absolute yet
    leave it (``\\x``, ``D:x``) all answer ``None``; ``folder`` itself
    counts as inside.  A path the OS cannot resolve answers ``None`` too.

    Args:
        folder: The folder the path must stay in; it need not exist.
        name: A name relative to ``folder``, or any path.

    Returns:
        The resolved path, or ``None``.
    """
    try:
        root = Path(folder).resolve()
        path = (root / name).resolve()
    except OSError:
        return None
    return path if path.is_relative_to(root) else None


def is_inside(path: Path | str, folder: Path | str) -> bool:
    """Whether ``path``, resolved where it stands, is in ``folder``.

    For a path that already means a place: a relative one is measured from
    the working folder, as ``open`` would.  A name meant relative to
    ``folder`` is :func:`inside`'s.
    """
    try:
        resolved = Path(path).resolve()
    except OSError:
        return False
    return inside(folder, resolved) is not None


def shown_path(path: Path | str, root: Path | str) -> str:
    """``path`` as the TUI shows it: from ``root``'s own name on when it is in ``root``, else whole.

    ``root`` is the config root, so a file in either layer reads
    ``termapy_cfg\\demo\\dev\\x.device.json`` or ``termapy_cfg\\dev\\x.device.json``
    and a screen or screenshot never names the home folder.  A path
    outside it, a capture written to another drive, keeps its full form
    (registry ``tui-paths-from-cfg-root``).
    """
    if not is_inside(path, root):
        return str(path)
    resolved_root = Path(root).resolve()
    return str(Path(resolved_root.name, Path(path).resolve().relative_to(resolved_root)))


# -- Lifecycle: how a data folder comes and goes ------------------------------


def ensure_folder(folder: Path) -> Path:
    """Create ``folder`` (and any missing parents) and return it.

    The ONE way a data folder comes into being.  Call it at the write,
    never at a read: ``ensure_folder(ctx.fs.folder(CAP)) / name``.
    """
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def discard_temporary(path: Path) -> None:
    """Delete a temporary file termapy made for itself; one that will not go waits for the next sweep."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def read_script_text(path: Path) -> str:
    """The text of a ``.run`` or ``.pro`` file, a byte-order mark skipped: the one way one is read to run or edit.

    A person writes these in any editor, so a file can be saved in another
    encoding: an older Windows code page, or the UTF-16 that Windows
    PowerShell's ``>`` writes.

    Raises:
        OSError: The file cannot be read.
        ValueError: It is not UTF-8; the message says where, and what to do.
    """
    try:
        return path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as e:
        line = e.object.count(b"\n", 0, e.start) + 1
        raise ValueError(
            f"{path.name} is not UTF-8 text (line {line}, byte 0x{e.object[e.start]:02X}); "
            "save it as UTF-8"
        ) from None


# The waits between tries of a replace Windows refuses because a reader has
# the file open a moment (a breadcrumb is read at 10 Hz); about 75 ms in all.
# A write that still cannot land raises, and its caller keeps the old file.
_REPLACE_WAITS_S = (0.005, 0.01, 0.02, 0.04)

# The waits between tries of an open Windows refuses while a replace renames
# over the file; about 1 s in all.  A rename holds the file 10 ms at most on
# an idle machine (probe, 2026-12-18), and as long as its writer is paused on
# a loaded one: 75 ms lost a live breadcrumb in the 0.86.0 sweep.  A read
# that gives up loses a session or fails a load, so it waits longer than a
# write; it waits only while refused.
_READ_WAITS_S = (0.005, 0.01, 0.02, 0.04, 0.08, 0.16, 0.32, 0.4)


def run_script_path(line: str, prefix: str, run_folder: Path) -> Path | None:
    """The ``.run`` file that ``line`` runs (``<prefix>run NAME``), or None for any other line.

    The name as ``/run`` finds it (``default_file_name``); the file may
    not exist.

    Args:
        line: A command line, its prefix included.
        prefix: The REPL prefix.
        run_folder: The active config's ``run/`` folder.
    """
    words = line.split()
    if len(words) < 2 or words[0] != f"{prefix}run":
        return None
    return default_file_name(run_folder / words[1], FOLDER_EXTS[RUN])


def run_script_commands(line: str, prefix: str, run_folder: Path) -> list[str]:
    """The commands of the ``.run`` file that ``line`` runs (``<prefix>run NAME``), comments and blank lines left out.

    A listing of what a line does, for a page or a tooltip: ``[]`` for any
    other line and for a script that cannot be read, never an error.

    Args:
        line: A command line, its prefix included.
        prefix: The REPL prefix.
        run_folder: The active config's ``run/`` folder.
    """
    path = run_script_path(line, prefix, run_folder)
    if path is None:
        return []
    try:
        text = read_script_text(path)
    except (OSError, ValueError):
        return []
    stripped = (raw.strip() for raw in text.splitlines())
    return [command for command in stripped if command and not command.startswith("#")]


def read_atomic(path: Path | str | Traversable) -> bytes:
    """The bytes of a file ``write_atomic`` writes, read whole: the one way termapy reads a JSON file.

    Another process may rename a new version over the file as it is read.
    The read then gets the old version or the new one; on Windows it can
    also be refused while the rename holds the file, and is tried again for
    up to a second.  ``json.loads`` takes the bytes as they are and skips a
    byte-order mark.  A file shipped in the package (an
    ``importlib.resources`` path) reads the same way, so the rule has no
    exceptions (``json-files-written-whole``).

    Raises:
        OSError: The file could not be read (``FileNotFoundError`` included).
    """
    target = Path(path) if isinstance(path, str) else path
    for wait in _READ_WAITS_S:
        try:
            return target.read_bytes()
        except PermissionError:
            time.sleep(wait)
    return target.read_bytes()


def write_atomic(path: Path | str, text: str) -> None:
    """Write ``text`` to ``path`` whole: beside it first, then renamed into place.

    The one way termapy writes a file a later run reads back (a config, a
    breadcrumb, the app state, a plugin's settings, a profile, a device
    file, the ``{seqN}`` counters, a protocol result): a kill or a full disk
    mid-write leaves the old file, never half of the new one (review
    2026-11-26, D9).  The partial is named for this process, so two writers
    never share one, and a reader globbing the folder never sees it.  While
    Windows refuses the rename because a reader holds ``path`` open, it is
    tried again for a moment (review 2026-11-26, N11).  A reader uses
    ``read_atomic``.

    Raises:
        OSError: The file could not be written or renamed; the partial is removed.
    """
    target = Path(path)
    partial = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    try:
        partial.write_text(text, encoding="utf-8")
        for wait in _REPLACE_WAITS_S:
            try:
                os.replace(partial, target)
                return
            except PermissionError:
                time.sleep(wait)
        os.replace(partial, target)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


def prune_empty_folders(root: Path, names: Iterable[str]) -> list[str]:
    """Remove each ``root/<name>`` that is a folder with nothing in it.

    The ONE way a data folder goes away.  Only the given ``names``
    (``FOLDER_NAMES`` for a config folder, ``(PLUGIN,)`` for the cfg
    root), so a folder the user made is never touched, and only when
    truly empty: a lone dotfile such as ``.gitkeep`` keeps it.  A folder
    that cannot be removed (in use, permissions) is left alone; this is
    non-critical file I/O.

    Args:
        root: The folder holding the data folders.
        names: Data folder names to consider.

    Returns:
        The names removed, for tests and callers that report.
    """
    removed: list[str] = []
    for name in names:
        folder = root / name
        try:
            if folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
                removed.append(name)
        except OSError:
            continue
    return removed


# -- Listing: the files a folder holds ----------------------------------------


def _mtime(path: Path) -> float:
    """Modification time, or 0.0 when the file vanished between glob and stat."""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def list_entries(path: Path, pattern: str) -> list[Path]:
    """Files matching ``pattern`` in ``path``, newest first (name breaks ties).

    The one answer to "which files does this folder hold" (registry
    ``folder-listing-one-owner``): a count is its length, the newest file
    its first entry, so a ``.list``, a ``/help`` count, a button's tooltip
    and MCP's capture snapshot agree.  Folders and dotfiles
    (``.cap_seq``, ``.cmd_history.txt``, ``.gitignore``) are never listed.
    Newest-first is the order that answers "which one did I just make?",
    the question every ``/x.list`` exists for.  A missing folder holds
    nothing.
    """
    if not path.is_dir():
        return []
    files = [
        file for file in path.glob(pattern) if file.is_file() and not file.name.startswith(".")
    ]
    return sorted(files, key=lambda file: (-_mtime(file), file.name))


# -- Lookup: the file a typed name means --------------------------------------


def file_suggestion(folder: Path, typed: str, suffix: str = "") -> str:
    """`` -- did you mean x?`` for a file ``folder`` does not hold, or ``""`` (registry ``did-you-mean-one``).

    The one suggestion for a mistyped file name or path.  Only the last
    part of ``typed`` is matched, and the suggestion keeps the rest as
    typed, so ``C:\\packs\\PIC32CM5164LE0010.svd`` offers
    ``C:\\packs\\PIC32CM5164LE00100.svd`` and a click fills in the whole
    path.  A file is matched by its full name, its stem and its name
    without ``suffix``, so ``welcom`` offers ``welcome`` and ``welcom.run``
    offers ``welcome.run``; each file is offered once, in the form nearest
    what was typed, and dotfiles never.  A form its reader would not find
    it by (a stem, where nothing adds ``suffix`` back) offers the whole
    name, so in a mixed folder ``log1`` offers ``log1.txt``.

    Call it only for a folder the command could read anyway: under MCP
    the names it offers must stay inside the sandbox the path guard keeps.

    Args:
        folder: The folder the file was looked for in.
        typed: The name or path as typed.
        suffix: The extension this kind of file has (``FOLDER_EXTS[RUN]``,
            ``SYMBOLS_SUFFIX``); only such files are offered.  ``""`` or
            ``"*"`` offers any file, as ``default_file_name`` reads it.
    """
    name = Path(typed).name
    if not name or not typed.endswith(name):
        return ""
    lead = typed[: len(typed) - len(name)]
    suffix = "" if suffix == "*" else suffix
    try:
        files = [file.name for file in list_entries(folder, "*")]
    except OSError:
        return ""
    # Each form a file answers to, and the files that answer to it: two
    # files can share a stem (log1.txt, log1.bin).
    forms: dict[str, set[str]] = {}
    for file in files:
        if not file.casefold().endswith(suffix.casefold()):
            continue
        bare = file[: len(file) - len(suffix)] if suffix else Path(file).stem
        for form in (file, Path(file).stem, bare):
            forms.setdefault(form, set()).add(file)

    def shown(form: str, file: str) -> str:
        """The form offered: as matched when a reader finds the file by it, else the whole name.

        A reader adds ``suffix`` back to a bare name; a mixed folder adds
        nothing, so ``log1`` for ``log1.txt`` offers the whole name.
        """
        return form if form == file or (suffix and f"{form}{suffix}" == file) else file

    # The typed name itself first when it is some file's stem (``log1`` for
    # ``log1.txt``): the nearest of all, and closest never returns it
    # (review 2026-11-26, F22).
    ranked = ([name] if name in forms else []) + closest(name, forms, limit=len(forms))
    offered: list[str] = []
    named: set[str] = {name}
    for form in ranked:
        for file in sorted(forms[form] - named):
            named.add(file)
            if shown(form, file) != name:
                offered.append(shown(form, file))
    return did_you_mean(f"{lead}{text}" for text in offered[:3])


def default_file_name(name: str | Path, ext: str) -> Path:
    """The file a user means by ``name``, which may leave off its known ``ext``.

    ``name`` as given when it is a file, else ``name`` + ``ext`` when that is
    a file, else ``name`` as given, so the caller's "not found" names what
    was typed.  ``ext="*"`` (a mixed folder) tries only the name as given.
    It probes and never guesses: the extension is added only when that file
    exists, so ``v1.2`` finds ``v1.2.run`` and ``x.run`` never becomes
    ``x.run.run``.

    For reads only (registry ``file-name-default-ext``).  A command that
    creates a file appends a missing extension instead.  The caller joins
    its own folder and keeps its own search order, applying this once per
    location.

    Args:
        name: The typed name, joined to the folder being searched.
        ext: The extension the folder's files carry (``FolderSpec.ext``,
            ``PROFILE_SUFFIX``, ...), or ``"*"``.

    Returns:
        The path to open.
    """
    path = Path(name)
    if ext == "*" or path.is_file():
        return path
    with_ext = Path(f"{path}{ext}")
    return with_ext if with_ext.is_file() else path


def new_file_name(name: str, ext: str) -> str:
    """The name a NEW file gets: ``name`` with ``ext`` appended when it lacks it.

    The write-side twin of :func:`default_file_name` (registry
    ``file-name-default-ext``): a command or editor that creates a file
    names it in its folder's type, ``boot`` -> ``boot.run``, and never
    doubles it, ``boot.run`` stays ``boot.run``.

    Args:
        name: The name as typed.
        ext: The extension (``FOLDER_EXTS[RUN]``).

    Returns:
        ``name``, ending in ``ext``.
    """
    return name if name.endswith(ext) else name + ext


#: Names no config or file may take on any OS termapy supports, case ignored
#: and with or without an extension (``con.cfg`` is CON): Windows' device
#: names, the union of Microsoft's "Naming Files, Paths, and Namespaces"
#: and Python's ``ntpath.isreserved``.  A config travels in git, so a name
#: one OS refuses is refused on all (registry ``names-portable``).  The set
#: is the vendors', not termapy's, and changes only when theirs does.
RESERVED_NAMES = frozenset(
    {
        "AUX",
        "CON",
        "CONIN$",
        "CONOUT$",
        "NUL",
        "PRN",
        "COM0",
        "COM1",
        "COM2",
        "COM3",
        "COM4",
        "COM5",
        "COM6",
        "COM7",
        "COM8",
        "COM9",
        "COM¹",
        "COM²",
        "COM³",
        "LPT0",
        "LPT1",
        "LPT2",
        "LPT3",
        "LPT4",
        "LPT5",
        "LPT6",
        "LPT7",
        "LPT8",
        "LPT9",
        "LPT¹",
        "LPT²",
        "LPT³",
    }
)

#: Characters no config or file name may hold, from the same two sources:
#: Windows refuses each, and macOS's Finder shows ``:`` as a separator.
#: The path separators and whitespace have their own messages.
RESERVED_CHARS = '<>:"|?*'


def is_reserved_name(name: str) -> bool:
    """Whether ``name`` is a Windows device name (``COM7``, ``con.cfg``): case ignored, with or without an extension."""
    return name.partition(".")[0].upper() in RESERVED_NAMES


def validate_portable_name(name: str) -> str | None:
    """Why no OS termapy supports could hold ``name``, or ``None`` if every one can.

    The rule every name termapy creates passes, a typed file's last part
    as much as a config's (registry ``names-portable``): no character in
    ``RESERVED_CHARS``, no trailing dot and no device name
    (``RESERVED_NAMES``).  It is asked of the name, never of the disk:
    Windows answers that ``nul`` exists, as the device that keeps nothing.
    """
    if name.endswith("."):
        return f"Name may not end with a dot: {name}"
    for char in name:
        if char in RESERVED_CHARS:
            return f"Name may not contain '{char}': {name}"
    if is_reserved_name(name):
        return f"Name is reserved, a device name on Windows: {name}"
    return None


def validate_file_stem(name: str) -> str | None:
    """Why ``name`` cannot be a config or a renamed file's name, or ``None`` if it can.

    One rule for every config creation and every rename: a bare name, no
    path separators (so it cannot escape its folder), no whitespace
    (command arguments split on it), nothing hidden, and
    ``validate_portable_name``, so a config made anywhere checks out
    everywhere.  A load does not ask about the characters, so a config made
    before with one still opens; a device name is no config anywhere
    (``is_config_file``, ``resolve_config``).
    """
    if not name:
        return "Name is required"
    if any(char in name for char in "/\\"):
        return f"Name may not contain path separators: {name}"
    if any(char.isspace() for char in name):
        return f"Name may not contain spaces: {name}"
    if name.startswith("."):
        return f"Name may not start with a dot: {name}"
    if name in (".", ".."):
        return f"Invalid name: {name}"
    return validate_portable_name(name)
