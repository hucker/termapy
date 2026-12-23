"""Shared folder-operation handlers for per-config data folders.

Every data folder's owning command (run/, proto/, plugin/, ss/, cap/,
sym/, dev/, firmware/, and prof/ as ``/run.profile``, lib/ as ``/dev.lib``,
viz/ as ``/proto.viz``) exposes the same uniform subcommand family:

  - ``list``    -- list files in the folder
  - ``explore`` -- open the folder in the system file explorer
  - ``show``    -- open the newest (or named) file in the system viewer
                   (showable)
  - ``dump``    -- print the newest (or named) file to the terminal
                   (dumpable)
  - ``rename``  -- rename a file, keeping its extension
  - ``delete``  -- delete one named file, or in a folder of termapy's own
                   output every file a pattern matches (generated)

Which of ``show`` and ``dump`` exist, whether ``delete`` takes a
pattern, what ``list`` counts in and where the family mounts are the
``showable / dumpable / generated / noun / family`` fields of each
``FolderSpec`` in ``termapy.folders`` -- no per-plugin decision, no
duplication -- and a guard holds every folder's family to its row
(registry ``folder-family-from-table``).  A family may replace ``list``
alone with a listing of its own: ``/run.list`` adds each script's title,
``/dev.list`` shows the loaded devices a dev/ file means, ``/dev.lib``
the library's parts.  What a plugin ships beside a folder is a noun node
(``/firmware.lib``), so the plain verbs always mean the config's folder.
A config folder is not a data folder: ``/cfg`` has its own verbs.

These factories used to live in ``cfg.py``.  They moved here so that
``ss.py``, ``cap.py``, ``proto.py``, and the ``/run.*`` hook registrations
can all reuse the same handler bodies instead of re-implementing the
folder operations per plugin.

The edit leaves live here too: ``edit_command(folder)`` builds
``/edit.<folder>`` and its noun-first twin ``/<folder>.edit`` as one
declaration, and ``edit_cfg_command`` is ``/edit.cfg`` / ``/cfg.edit``.
``dump_text_slice`` is the body of ``/log.dump`` and ``/log.diag.dump``.
A helper two plugins import is core, never another plugin's export
(registry ``plugins-import-published-only``), so the run, proto, plugin,
cfg, log and mcp plugins reach these from here, not from ``edit.py`` and
``log.py`` as they did until 2026-10-24.
"""

from __future__ import annotations

import shutil
import tempfile
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypedDict

from termapy.folders import (
    DUMP_MAX_BYTES,
    FILE_PRINT,
    FILE_PRINT_MAX_BYTES,
    FOLDER_EXTS,
    PLUGIN,
    PROTO,
    ROOT_FILE_DESKTOP,
    ROOT_FILE_OPEN,
    RUN,
    VIZ,
    FolderSpec,
    default_file_name,
    ensure_folder,
    file_suggestion,
    inside,
    is_inside,
    list_entries,
    spec_for,
    validate_file_stem,
)
from termapy.help_dynamic import compose, folder_line
from termapy.matching import is_glob, matches
from termapy.plugins import CapabilitySet, CmdResult, Command, UsageError
from termapy.plugins.command import PICKERS
from termapy.plugins.params import ParamSpec
from termapy.plugins.views import Column, Link, Piece, TextLine
from termapy.plugins.waiting import print_lines
from termapy.scripting import filename_timestamp, format_age, format_size, select_lines

if TYPE_CHECKING:
    from termapy.plugins import PluginContext


# A folder .list's one argument, on the generic listing and on a family's own
# (/run.list, /proto.list): the names it shows (review 2026-11-26, F13).
LIST_PATTERN = ParamSpec(
    "pattern",
    "str",
    positional=True,
    help="filter by name: test contains, test* a glob",
)


def listed_files(ctx: PluginContext, path: Path, pattern: str) -> list[Path]:
    """The files a folder's ``.list`` shows: ``list_entries``, those its ``pattern`` names.

    The argument is ``LIST_PATTERN``'s, read by ``matching.matches``: plain
    text contains, a wildcard an anchored glob, case ignored (registry
    ``name-one-matcher``); none matching is an empty answer.

    Args:
        ctx: The listing command's context, its ``pattern`` bound.
        path: The folder.
        pattern: The folder's own glob (``FOLDER_PATTERNS``).
    """
    wanted = str(ctx.arg("pattern") or "")
    return [file for file in list_entries(path, pattern) if matches(file.name, wanted)]


def file_record(path: Path, *, now: float | None = None) -> dict[str, Any]:
    """Structured metadata for one file: the ``CmdResult.data`` twin of a listing line.

    Shared by the ``/x.list`` handlers and the MCP capture records so every
    structured consumer sees the same shape.  Numbers stay numbers -- the
    humanized strings are prose-only.

    Args:
        path: The file.
        now: Reference POSIX timestamp for ``age_s``; defaults to the current
            time.  Exists so tests can pin the output.
    """
    try:
        st = path.stat()
    except OSError:
        return {"name": path.name, "bytes": 0, "mtime": None, "age_s": None}
    reference = time.time() if now is None else now
    return {
        "name": path.name,
        "bytes": st.st_size,
        "mtime": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
        "age_s": round(reference - st.st_mtime, 3),
    }


def _size_cell(record: dict[str, Any]) -> str:
    """``2.3 KB``, or ``?`` for a file that vanished between glob and stat."""
    return "?" if record["age_s"] is None else format_size(record["bytes"], column=True)


def _age_cell(record: dict[str, Any]) -> str:
    """``3m ago`` from the record's ``age_s``, or ``?`` for a vanished file."""
    if record["age_s"] is None:
        return "?"
    return format_age(time.time() - record["age_s"])


# The listing columns over ``file_record``: every file list starts with
# these three and may append its own (``/run.list`` adds TITLE).
FILE_COLUMNS: tuple[Column, ...] = (
    Column("NAME", lambda record: record["name"]),
    Column("SIZE", _size_cell, right=True),
    Column("UPDATED", _age_cell),
)


@dataclass(frozen=True)
class FileColumns:
    """One listing row, pre-formatted and pre-padded: ``name  size  age``.

    ``name`` and ``age`` are padded to the widest in the batch (``age`` to
    its header at least) and ``size`` is right-aligned to the widest size,
    so a consumer that joins the three
    with two spaces gets aligned columns -- and anything appended after
    ``age`` (a script's title, a config's port) lines up too.  A
    consumer that styles them (the TUI pickers dim the metadata) keeps the
    same alignment.
    """

    name: str
    size: str
    age: str


def file_columns(files: list[Path]) -> list[FileColumns]:
    """Aligned listing columns for ``files``, one row per file.

    The prose twin of ``file_record``.  A file that vanishes between
    glob and stat shows ``?`` for size and age rather than failing the
    whole listing.
    """
    if not files:
        return []
    rows: list[tuple[str, str, str]] = []
    for file in files:
        try:
            st = file.stat()
        except OSError:
            rows.append((file.name, "?", "?"))
            continue
        rows.append((file.name, format_size(st.st_size, column=True), format_age(st.st_mtime)))
    name_width = max(len(name) for name, _, _ in rows)
    size_width = max(len(size) for _, size, _ in rows)
    # A compact age ("3d ago") is narrower than its header, and the header
    # pads to the column, so the column is at least the header's width.
    age_width = max(len(FILE_COLUMNS[2].title), *(len(age) for _, _, age in rows))
    return [
        FileColumns(f"{name:<{name_width}}", f"{size:>{size_width}}", f"{age:<{age_width}}")
        for name, size, age in rows
    ]


def format_file_header(rows: list[FileColumns], detail: str = "") -> str:
    """``NAME  SIZE  UPDATED  <detail>`` sized to ``rows``' columns.

    Every header is left-aligned at its column's left edge, including the
    one over the right-aligned sizes -- one rule reads as a header row,
    per-column alignment reads as random.  Shared by the prose listings
    and the TUI pickers so a file reads the same wherever it is listed.
    ("UPDATED" fits: ``file_columns`` pads the ages to its width at least.)
    """
    if not rows:
        return ""
    first = rows[0]
    return (
        f"{'NAME':<{len(first.name)}}  {'SIZE':<{len(first.size)}}  "
        f"{'UPDATED':<{len(first.age)}}  {detail}"
    ).rstrip()


def format_file_lines(files: list[Path]) -> list[str]:
    """``name  size  age`` listing lines, one per file, columns aligned.

    The age pad is kept so a caller that appends a trailing column
    (``/run.list`` adds the script's title) gets it aligned; a caller
    that prints the line as-is should ``rstrip()`` it.  Print
    ``format_file_header`` above them so the columns are labeled.
    """
    return [f"{row.name}  {row.size}  {row.age}" for row in file_columns(files)]


def stamped_path(folder: Path, base: str, ext: str, *, stamp: str | None = None) -> Path:
    """A new file's path in ``folder``, ``<base>_<stamp><ext>``, never one that exists.

    The stamp is ``filename_timestamp``'s, to the second, so a second save
    in the same second (two lines of a paste or a script) gets ``_2``, then
    ``_3``, rather than replacing the first file without a word.

    Args:
        folder: The folder the file goes in.
        base: The name before the stamp (``screenshot``).
        ext: The extension, with its dot (``.svg``).
        stamp: The stamp to use; the current time's when omitted.

    Returns:
        A path in ``folder`` that does not exist yet.
    """
    stamp = stamp or filename_timestamp()
    path = folder / f"{base}_{stamp}{ext}"
    number = 2
    while path.exists():
        path = folder / f"{base}_{stamp}_{number}{ext}"
        number += 1
    return path


def write_destination(ctx: PluginContext, given: str, default: str) -> Path:
    """The folder a command writes into: everything for a config goes in its folder.

    With ``given`` empty, the config's ``default`` data folder, created
    through ``ensure_folder``.  A relative ``given`` is under the config's
    folder, never the process working directory, which is usually the
    user's project root (decision 2026-10-26: a write never pollutes it).
    An absolute ``given``, or one climbing out with ``..``, is honored only
    where the host allows paths outside the config sandbox
    (``ctx.fs.guard_external_path``), so an MCP client stays confined, and
    a named code folder is refused to one outright
    (``ctx.fs.guard_code_folder``).  The command declares ``config_loaded``.

    Args:
        ctx: The plugin context, for the config and the sandbox guards.
        given: The folder the user named, ``""`` for none.
        default: The ``folders.FOLDERS`` data folder used when none is named.

    Returns:
        The absolute folder; a named one may not exist yet.

    Raises:
        MissingCapability: ``given`` leaves the config sandbox or names a code
            folder, and the host does not allow it.
    """
    base = Path(ctx.config_path).parent
    if not given:
        return ensure_folder(base / default).resolve()
    ctx.fs.guard_external_path(given, "Folder")
    path = Path(given)
    folder = (path if path.is_absolute() else base / path).resolve()
    ctx.fs.guard_code_folder(folder)
    return folder


@dataclass
class Staging:
    """One receive's staging folder and its move into place (see ``staged_receive``).

    Attributes:
        folder: Where the protocol library writes: a fresh temp folder under
            ``destination``, so an older partial is never resumed.
        destination: The folder the files belong in once the transfer completes.
    """

    folder: Path
    destination: Path

    def commit(self) -> list[Path]:
        """Move every received file to its name under ``destination``; the paths, sorted.

        A file already at a name is replaced: the receive completed, so the
        new content is what the user asked for.  A name that
        ``folders.inside`` refuses (registry ``path-inside-one-check``) is a
        library writing outside its folder, reported as ``ValueError``.
        """
        landed: list[Path] = []
        for staged in sorted(self.folder.iterdir()):
            final = inside(self.destination, staged.name)
            if final is None:
                raise ValueError(f"Invalid file name from device: {staged.name!r}")
            staged.replace(final)
            landed.append(final)
        return landed


@contextmanager
def staged_receive(destination: Path) -> Generator[Staging, None, None]:
    """A folder a protocol library writes received files into; ``commit`` moves them into place.

    The library names the files after the sender, so nothing it writes may
    touch ``destination`` until the transfer completes (registry
    ``xfer-recv-staged``): it writes into a fresh ``.part-*`` folder under
    ``destination`` (the data folder itself is made by ``ensure_folder``), and
    ``Staging.commit`` moves each file to its name, replacing what was
    there.  On exit the staging folder is removed whatever happened, so a
    failed or canceled receive leaves ``destination`` as it was and no
    ``.part-*`` behind.  The staging folder is a temp folder inside a data
    folder, not a ``folders.FOLDERS`` data folder: ``mkdtemp`` is its one
    maker, and ``folders-ensure-only`` is about the data folders.

    Args:
        destination: The folder received files belong in.

    Yields:
        The ``Staging`` whose ``folder`` the library writes into.
    """
    ensure_folder(destination)
    staging = Path(tempfile.mkdtemp(dir=destination, prefix=".part-"))
    try:
        yield Staging(staging, destination)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def print_click(path: str, size: int | None, *, gui_apps: bool) -> str:
    """The click that prints ``path`` (relative to the config folder) in the log window, or opens it when big.

    Over ``folders.FILE_PRINT_MAX_BYTES`` the file opens in the system
    viewer instead (``--display``), and where the session has no desktop
    to open it on (``gui_apps``) a file that big gets no click; an unknown
    size prints.
    """
    if size is not None and size > FILE_PRINT_MAX_BYTES:
        return f"{FILE_PRINT} --display {path}" if gui_apps else ""
    return f"{FILE_PRINT} {path}"


def _own_editor(ext: str) -> bool:
    """Whether termapy's own editor opens a file with ``ext``, so editing it needs no desktop."""
    return ext in TERMAPY_EDITS


def _opener(spec: FolderSpec, *, gui_apps: bool) -> str:
    """The command that opens one of ``spec``'s files: its declared ``open``, or ``.show``, or with no desktop ``.dump``; ``""`` for none."""
    return spec.open_command if gui_apps or spec.open else spec.print_command


def newest_click(folder: str, *, gui_apps: bool) -> str:
    """The command that shows ``folder``'s newest file: its opener run bare, or, with nothing to print it, the folder's list.

    A ``.show`` and a ``.dump`` with no name take the newest file, so the
    opener bare is the newest; where there is no desktop and the folder has
    no ``.dump`` (screenshots), its ``.list`` shows the newest first.  The
    palette's Show Newest entries run this (registry
    ``links-print-without-desktop``).  A folder that declares its own
    ``open`` (``run``, ``sym.load``) has no newest file to show: ``""``.
    """
    spec = spec_for(folder)
    if spec is None or spec.open:
        return ""
    return _opener(spec, gui_apps=gui_apps) or folder_list_command(folder)


def file_click(
    folder: str, name: str, size: int | None = None, *, gui_apps: bool
) -> tuple[str, str]:
    """What a click on file ``name`` in ``folder`` runs, and the dim ``edit`` beside it; ``""`` for none.

    Read from the folder's ``FolderSpec`` (``open``, ``edit``), so every
    ``.list`` table and ``/cfg.info``'s tree agree on it (registry
    ``folder-links-declared``).  A folder that declares no click prints the
    file, or opens it when ``size`` is over the limit (``print_click``).
    Where the session has no desktop the user sees (``gui_apps``), a file
    that would open in the system viewer prints instead (its folder's
    ``.dump``; none for a folder with no ``.dump``), and an ``edit`` that
    needs the system editor is left out (registry
    ``links-print-without-desktop``).
    """
    spec = spec_for(folder)
    if spec is None:
        return "", ""
    if not spec.open_command:
        opens = print_click(f"{folder}/{name}", size, gui_apps=gui_apps)
    else:
        opener = _opener(spec, gui_apps=gui_apps)
        opens = f"{opener} {name}" if opener else ""
    editable = spec.edit and (gui_apps or _own_editor(spec.ext))
    edits = f"{spec.edit} {name}" if editable else ""
    return opens, edits


def root_file_click(config_stem: str, name: str, size: int | None = None, *, gui_apps: bool) -> str:
    """What a click on file ``name`` at a config's root opens: ``folders.ROOT_FILE_OPEN``'s, else ``print_click``'s.

    Where the session has no desktop (``gui_apps``), a file whose opener
    is the system editor (``folders.ROOT_FILE_DESKTOP``) prints instead.
    """
    for suffix, command in ROOT_FILE_OPEN.items():
        if name == f"{config_stem}{suffix}" and (gui_apps or suffix not in ROOT_FILE_DESKTOP):
            return command
    return print_click(name, size, gui_apps=gui_apps)


def reply_click(folder: str, name: str, size: int | None = None, *, gui_apps: bool) -> str:
    """What a click on file ``name`` in ``folder`` runs when a reply names it: a look at it; ``""`` for none.

    A listing is a list with buttons: its NAME does the folder's own action
    (:func:`file_click`: ``/run`` runs a script, ``/sym.load`` loads a
    table) and its EDIT edits.  A reply names one file, so its one link
    looks at it, never runs or loads it: the folder's editor where it
    declares one (a script, a plugin), else its viewer (``.show``), else,
    where there is no desktop, what prints it (``.dump``; none for a
    screenshot).  A folder with no viewer prints the file, as
    :func:`file_click` does (registry ``links-print-without-desktop``).
    """
    spec = spec_for(folder)
    if spec is None:
        return ""
    if spec.edit and (gui_apps or _own_editor(spec.ext)):
        return f"{spec.edit} {name}"
    if not (spec.family and spec.showable):
        return print_click(f"{folder}/{name}", size, gui_apps=gui_apps)
    command = f"{spec.family}.show" if gui_apps else spec.print_command
    return f"{command} {name}" if command else ""


def reply_file_click(config_path: str, path: Path, *, gui_apps: bool) -> str:
    """What a click on a file a reply names runs, from where it is: a look at it; ``""`` outside the config's folder.

    A file in a data folder takes :func:`reply_click`, one at the config's
    root what the root does (``root_file_click``), and one deeper prints
    (``print_click``).  Every reply that names a file links it with this,
    through :func:`path_pieces`.
    """
    if not config_path:
        return ""
    root = Path(config_path).parent.resolve()
    resolved = path.resolve()
    if not is_inside(resolved, root):
        return ""
    try:
        size: int | None = resolved.stat().st_size
    except OSError:
        size = None
    parts = resolved.relative_to(root).parts
    if len(parts) == 1:
        return root_file_click(Path(config_path).stem, parts[0], size, gui_apps=gui_apps)
    if len(parts) == 2 and spec_for(parts[0]) is not None:
        return reply_click(parts[0], parts[1], size, gui_apps=gui_apps)
    return print_click("/".join(parts), size, gui_apps=gui_apps)


def path_pieces(
    ctx: PluginContext, path: Path | str, before: str = "", after: str = ""
) -> list[Piece]:
    """A line naming a file termapy wrote or loaded: ``before``, the path, ``after``.

    The path keeps its full text and is marked a path, so the TUI shows it
    from the config root and every other frontend whole; it is a link to
    a look at the file (:func:`reply_file_click`), none outside the
    config's folder (registry ``tui-paths-from-cfg-root``).  Write it with
    ``ctx.io.result_segments`` or ``output_segments``.
    """
    click = reply_file_click(ctx.config_path, Path(path), gui_apps=ctx.capabilities.gui_apps)
    pieces = [
        Piece(before),
        Piece(str(path), Link(click) if click else None, path=True),
        Piece(after),
    ]
    return [piece for piece in pieces if piece.text]


def folder_list_command(folder: str) -> str:
    """The command a click on ``folder``'s name runs, its ``.list``; ``""`` for a folder with no family."""
    spec = spec_for(folder)
    return f"{spec.family}.list" if spec is not None and spec.family else ""


class FileLinks(TypedDict):
    """``file_table``'s ``run=`` and ``edit=`` for a folder's files: what a click on a name, and on EDIT, runs."""

    run: Callable[[dict[str, Any]], str] | None
    edit: Callable[[dict[str, Any]], str] | None


def folder_links(folder: str, *, gui_apps: bool) -> FileLinks:
    """``file_table``'s ``run=`` and ``edit=`` for a table of ``folder``'s files, from ``file_click``.

    ``gui_apps`` is the session's (``ctx.capabilities.gui_apps``): without
    a desktop a click prints what it would open (registry
    ``links-print-without-desktop``).
    """
    spec = spec_for(folder)
    # Every file of a known folder has a click (file_click's fallback prints
    # it); a cell whose click comes back "" is plain text.
    opens = spec is not None
    edits = spec is not None and bool(spec.edit) and (gui_apps or _own_editor(spec.ext))
    return {
        "run": (
            lambda record: file_click(
                folder, record["name"], record.get("bytes"), gui_apps=gui_apps
            )[0]
        )
        if opens
        else None,
        "edit": (lambda record: file_click(folder, record["name"], gui_apps=gui_apps)[1])
        if edits
        else None,
    }


def file_table(
    title: str,
    noun: str,
    files: list[Path],
    extra: tuple[tuple[Column, Callable[[Path], Any], str], ...] = (),
    run: Callable[[dict[str, Any]], str] | None = None,
    edit: Callable[[dict[str, Any]], str] | None = None,
) -> CmdResult:
    """A file list answer (``CmdResult.table``): NAME, [EDIT,] SIZE, UPDATED, then ``extra``.

    ``data`` is one ``file_record`` per file, the value their count, and
    dispatch prints the table from the records unless the caller wants
    the data.

    Args:
        title: The folder (``run/``).
        noun: Singular noun the count is in (``script``).
        files: The files, newest first.
        extra: ``(column, value_of, key)`` for each column after UPDATED:
            ``value_of(path)`` is stored under ``key`` in that file's
            record, and the column shows it (``/run.list``'s TITLE).
        run: The command a click on a file's NAME runs, from its record
            (``run <name>``); None leaves the names plain text.
        edit: The command a click on the row's EDIT cell runs, from its
            record (``run.edit <name>``), for a folder whose files one
            runs or opens in an editor: the cell is the word, dim, a
            second link beside the name that works in every terminal
            where a modifier click would not (decision 2026-11-13); it is
            not a field of the record, and a frontend that cannot click
            leaves the column out.  None leaves the column off.
    """
    records = []
    for file in files:
        record = file_record(file)
        for _, value_of, key in extra:
            record[key] = value_of(file)
        records.append(record)
    name = FILE_COLUMNS[0] if run is None else replace(FILE_COLUMNS[0], run=run)
    # The word "edit" is only its link: where nothing can click, the column
    # goes (link_only), so the CLI and MCP print no dead word on every row.
    edit_column = (
        ()
        if edit is None
        else (Column("EDIT", lambda record: "edit", run=edit, style=_dim, link_only=True),)
    )
    columns = (name, *edit_column, *FILE_COLUMNS[1:], *(column for column, _, _ in extra))
    return CmdResult.table(title, noun, columns, records)


def _dim(record: dict[str, Any]) -> str:
    """The EDIT cell's style: it recedes beside the name, underlined where it clicks."""
    return "dim"


def dump_text_slice(ctx: PluginContext, path: Path, args: str) -> CmdResult:
    """Print a text file: all lines, last N (N>0), or first N (N<0).

    The shared body of ``/log.dump`` and ``/log.diag.dump`` -- each does its
    own path resolution + sandbox guard, then hands the resolved path
    here.  Returns the line count via ``value=`` for scripting.

    Args:
        ctx: Plugin context for output.
        path: Resolved, already-authorized file path.
        args: Raw arg string -- empty (all), or a signed integer count.
    """
    n: int | None = None
    arg = args.strip()
    if arg:
        try:
            n = int(arg)
        except ValueError:
            raise UsageError(f"Invalid count: {arg!r}  (N>0 last N, N<0 first N)") from None
        if n == 0:
            return CmdResult.fail(msg="Invalid line count: 0")
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as e:
        return CmdResult.fail(msg=f"Read error: {e}")
    lines = select_lines(lines, n)
    print_lines(ctx, lines)
    return CmdResult.ok(value=len(lines))


def _make_list_handler(
    folder: str, pattern: str, noun: str = "file"
) -> Callable[[PluginContext, str], CmdResult]:
    """Handler: list files in the folder, newest first, with size and age.

    A ``pattern`` picks the names (``listed_files``).  A click on a name,
    and on the EDIT beside it, runs what the folder declares
    (``folder_links``, registry ``folder-links-declared``).
    """

    def handler(ctx: PluginContext, args: str) -> CmdResult:
        files = listed_files(ctx, ctx.fs.folder(folder), pattern)
        return file_table(
            f"{folder}/", noun, files, **folder_links(folder, gui_apps=ctx.capabilities.gui_apps)
        )

    # The /help.dev text of each command built here (registry handler-docstring).
    handler.__doc__ = (
        f"List the {noun}s in the config's {folder}/ folder, newest first, with size and age; "
        "a pattern picks the names."
    )
    return handler


def _make_explore_handler(folder: str) -> Callable[[PluginContext, str], CmdResult]:
    """Handler: open the folder in the system file explorer.

    Creates the folder first so the user has somewhere to drop a file:
    opening it is the one read that counts as a write.
    """

    def handler(ctx: PluginContext, args: str) -> CmdResult:
        data_dir = ctx.fs.folder(folder)
        ctx.fs.open_file(ensure_folder(data_dir))
        return CmdResult.ok(value=data_dir)

    # The /help.dev text of each command built here (registry handler-docstring).
    handler.__doc__ = (
        f"Open the config's {folder}/ folder in the system file explorer, creating it first."
    )
    return handler


def _named_file(ctx: PluginContext, folder: str, ext: str, name: str) -> Path | CmdResult:
    """The file ``name`` names in the folder, or the failure that answers it.

    The one lookup of ``.show``, ``.dump`` and ``.delete``.  The name may
    leave off the folder's ``ext`` (registry ``file-name-default-ext``); a
    name that escapes the folder or names nothing is a failure.
    """
    data_dir = ctx.fs.folder(folder)
    # Containment: these commands touch files within the folder only.
    # ``data_dir / name`` with an absolute name (or ``../``) would
    # otherwise escape to any path on disk -- an arbitrary-file read or
    # delete for an MCP client (/cap.dump C:\\Users\\me\\.secrets).
    # folders.inside keeps the target in the folder, as it does for the MCP
    # capture resource.  /show is the command for reading files outside
    # the config dir, and it is capability-gated.
    path = inside(data_dir, name)
    if path is None:
        return CmdResult.fail(msg=f"Path escapes {folder}/: {name}")
    # After the containment check: the added suffix keeps the path in
    # the same folder.
    path = default_file_name(path, ext)
    if not path.is_file():
        hint = file_suggestion(data_dir, name, ext)
        return CmdResult.fail(msg=f"File not found: {name}{hint}")
    return path


def _named_or_newest(
    ctx: PluginContext, folder: str, pattern: str, ext: str, name: str
) -> Path | CmdResult:
    """The file ``name`` names in the folder, or its newest file when ``name`` is empty.

    Anything but a file is the handler's answer: ``_named_file``'s failure
    for a name, an empty success when there is no file, which says so on
    the result channel, so ``.quiet`` and a redirect get the line (registry
    ``noop-says-so``; review 2026-11-26, F22).
    """
    if name:
        return _named_file(ctx, folder, ext, name)
    files = list_entries(ctx.fs.folder(folder), pattern)
    if not files:
        ctx.io.result(f"{folder}/ is empty.")
        return CmdResult.ok(value="")
    return files[0]


def _make_show_handler(
    folder: str, pattern: str, ext: str = "*"
) -> Callable[[PluginContext, str], CmdResult]:
    """Handler: open the newest (or named) file in the folder with the system viewer."""

    def handler(ctx: PluginContext, args: str) -> CmdResult:
        path = _named_or_newest(ctx, folder, pattern, ext, args.strip())
        if isinstance(path, CmdResult):
            return path
        ctx.io.output(f"Opening {path.name}")
        # Through the fs handle, as .explore does: it carries the gui_apps
        # gate, and a test hands it a recorder instead of a viewer.
        ctx.fs.open_file(str(path))
        return CmdResult.ok(value=path)

    # The /help.dev text of each command built here (registry handler-docstring).
    handler.__doc__ = f"Open the newest {pattern} file in the config's {folder}/ folder, or the one named, with the system viewer."
    return handler


def _make_dump_handler(
    folder: str, pattern: str, ext: str = "*"
) -> Callable[[PluginContext, str], CmdResult]:
    """Handler: print the newest (or named) file to the terminal; its text is the value.

    Any file reads: bytes that are not UTF-8 show as the replacement
    character (``/cap.bin`` writes binaries into ``cap/``), and at most
    ``folders.DUMP_MAX_BYTES`` of it, a note saying where it stopped.  The
    answer is a record (review 2026-11-26, F15): ``value`` is the text, so
    ``$(X) <- /run.dump boot`` captures it, ``data`` says how big the file
    is and whether it was cut, and the lines are the view, which a caller
    that wants data never gets beside the value.
    """

    def handler(ctx: PluginContext, args: str) -> CmdResult:
        path = _named_or_newest(ctx, folder, pattern, ext, args.strip())
        if isinstance(path, CmdResult):
            return path
        try:
            size = path.stat().st_size
            with path.open("rb") as file:
                data = file.read(DUMP_MAX_BYTES)
            # Line endings read as text mode reads them: CRLF and a lone CR are LF.
            text = data.decode("utf-8", errors="replace")
            text = text.replace("\r\n", "\n").replace("\r", "\n")
        except OSError as e:
            return CmdResult.fail(msg=f"Read error: {e}")
        truncated = size > DUMP_MAX_BYTES
        notes = []
        if truncated:
            notes = [
                (f"First {format_size(DUMP_MAX_BYTES)} of {format_size(size)} shown.", "yellow")
            ]
        elif not size:
            # Nothing to print says so, and names the file a bare .dump
            # picked (registry noop-says-so).
            notes = [(f"{path.name} is empty.", "green")]
        return CmdResult.record(
            {"path": str(path), "bytes": size, "truncated": truncated},
            [TextLine(line, "dim") for line in text.splitlines()],
            value=text,
            notes=notes,
        )

    # The /help.dev text of each command built here (registry handler-docstring).
    handler.__doc__ = (
        f"Print the newest {pattern} file in the config's {folder}/ folder, or the one named."
    )
    return handler


def _make_delete_handler(
    folder: str, pattern: str, ext: str, generated: bool
) -> Callable[[PluginContext, str], CmdResult]:
    """Handler: delete one named file from the folder, or every file a pattern matches.

    A pattern (registry ``name-one-matcher``; ``*`` is every file) works
    only in a folder of termapy's own output (``generated``); a folder of
    what someone wrote deletes one named file at a time.  Where there is
    someone to ask (the TUI and CLI) a pattern asks first, and so does a
    file someone wrote; one generated file goes without a question.  An MCP
    client never reaches this (registry ``mcp-no-file-management``).  Finding
    nothing to delete fails, for a pattern as for a name.  The value is the
    count.
    """

    def handler(ctx: PluginContext, args: str) -> CmdResult:
        name = args.strip()
        if not name:
            raise UsageError()
        if is_glob(name):
            if not generated:
                return CmdResult.fail(
                    msg=f"Invalid name: {name} ({folder}/ deletes one named file at a time)"
                )
            files = [
                file
                for file in list_entries(ctx.fs.folder(folder), pattern)
                if matches(file.name, name)
            ]
            if not files:
                return CmdResult.fail(msg=f"No files in {folder}/ match: {name}")
            shown = f"{len(files)} file" if len(files) == 1 else f"{len(files)} files"
            question = f"Delete {shown} from {folder}/ ({name})? This cannot be undone."
        else:
            path = _named_file(ctx, folder, ext, name)
            if isinstance(path, CmdResult):
                return path
            files, shown = [path], path.name
            question = "" if generated else f"Delete {shown} from {folder}/? This cannot be undone."
        for file in files:
            # The running capture's file is refused before anything goes
            # or anyone is asked (registry capture-file-held).
            ctx.fs.guard_capture_file(file)
        if question and ctx.capabilities.confirm_dialog and not ctx.ui.confirm(question):
            return CmdResult.fail(msg=f"Nothing deleted from {folder}/")
        try:
            for file in files:
                file.unlink()
        except OSError as e:
            return CmdResult.fail(msg=f"Delete failed: {e}")
        finally:
            ctx.internal.folder_changed(folder)
        ctx.io.output(f"  Deleted {shown} from {folder}/.")
        return CmdResult.ok(value=len(files))

    # The /help.dev text of each command built here (registry handler-docstring).
    handler.__doc__ = f"Delete one named file from the config's {folder}/ folder" + (
        ", or every file a pattern matches." if generated else "."
    )
    return handler


def rename_file(data_dir: Path, old_name: str, new_name: str, ext: str) -> Path:
    """Rename ``old_name`` to ``new_name`` inside ``data_dir``; return the new path.

    The rules every frontend shares (the pickers dispatch the same
    command a CLI or MCP caller types):

    - both names stay inside the folder (no separators, no ``..``);
    - the old name may leave off ``ext`` (registry ``file-name-default-ext``);
    - rename changes the name, never the extension: the file keeps ``ext``
      (``ext="*"`` folders keep the old file's own suffix), a typed copy
      of it is dropped, and any other dot is part of the name, so ``v1.3``
      becomes ``v1.3.run``;
    - nothing is overwritten; a case-only rename (``boot`` to ``Boot``) is
      not an overwrite where the OS reads the two as one file (Windows,
      macOS), so it goes ahead (review 2026-11-26, F22).

    Raises:
        ValueError: A rule above failed, or the file does not exist.
        OSError: The rename itself failed.
    """
    for name in (old_name, new_name):
        if any(char in name for char in "/\\") or name in (".", ".."):
            raise ValueError(f"Name may not contain path separators: {name}")
    old = default_file_name(data_dir / old_name, ext)
    if not old.is_file():
        raise ValueError(f"File not found: {old_name}{file_suggestion(data_dir, old_name, ext)}")
    keep_ext = old.suffix if ext == "*" else ext
    if keep_ext and new_name.endswith(keep_ext):
        new_name = new_name[: -len(keep_ext)]
    reason = validate_file_stem(new_name)
    if reason:
        raise ValueError(reason)
    new = data_dir / f"{new_name}{keep_ext}"
    if new.exists() and (new.name == old.name or not new.samefile(old)):
        raise ValueError(f"File already exists: {new.name}")
    old.rename(new)
    return new


def _make_rename_handler(folder: str, ext: str) -> Callable[[PluginContext, str], CmdResult]:
    """Handler: ``/<folder>.rename <old> <new>`` via ``rename_file``."""

    def handler(ctx: PluginContext, args: str) -> CmdResult:
        data_dir = ctx.fs.folder(folder)
        old_name = str(ctx.arg("old"))
        # The file a bare old name means, for the message: it is gone after.
        old = default_file_name(data_dir / old_name, ext)
        shown = old.name
        ctx.fs.guard_capture_file(old)  # never the running capture's (registry capture-file-held)
        try:
            new = rename_file(data_dir, old_name, ctx.arg("new"), ext)
        except ValueError as e:
            return CmdResult.fail(msg=str(e))
        except OSError as e:
            return CmdResult.fail(msg=f"Rename error: {e}")
        ctx.io.output(f"  Renamed {shown} -> {new.name}")
        return CmdResult.ok(value=new)

    # The /help.dev text of each command built here (registry handler-docstring).
    handler.__doc__ = f"Rename a file in the config's {folder}/ folder, old name then new; the {ext} extension is kept."
    return handler


def build_folder_subcommands(folder: str) -> dict[str, Command]:
    """Build the standard ``list/explore/show/dump/rename/delete`` subcommand family.

    Driven by the ``FolderSpec`` for the given folder name, and by nothing
    else: always ``list``, ``explore``, ``rename`` and ``delete``; ``show``
    and ``dump`` by the spec's ``showable`` and ``dumpable``; ``.list``'s
    title counts in the spec's ``noun`` (``proto/ - 6 scripts``).  The
    family hangs under the spec's ``family`` (``prof/`` is
    ``/run.profile``), and ``tests/test_architecture.py`` holds every
    folder's family to that mount, whole (registry
    ``folder-family-from-table``); a plugin may replace ``list`` alone
    with a listing of its own, declared ``state=True, shows=True``.

    Caller merges the result into its plugin's ``sub_commands=`` dict:

        sub_commands={
            "send": ...,           # plugin-specific subcommands
            "run": ...,
            **build_folder_subcommands("proto"),
        }
    """
    spec = spec_for(folder)
    if spec is None:
        raise ValueError(f"Unknown folder: {folder!r}")
    pattern = spec.pattern
    noun = spec.noun

    subs: dict[str, Command] = {
        "list": Command(
            help=f"List the {noun}s in {folder}/, newest first, with size and age.",
            params=[LIST_PATTERN],
            handler=_make_list_handler(folder, pattern, noun),
            shows=True,
            state=True,
            needs=CapabilitySet.CONFIG_LOADED,
        ),
        "explore": Command(
            help=f"Open {folder}/ in the system file explorer.",
            handler=_make_explore_handler(folder),
            shows=True,
            needs=CapabilitySet.CONFIG_GUI_APPS,
        ),
        "rename": Command(
            help=f"Rename a file in {folder}/ (extension kept; never overwrites).",
            handler=_make_rename_handler(folder, spec.ext),
            needs=CapabilitySet.MANAGE_FILES,
            files=folder,
            params=[
                ParamSpec(
                    "old",
                    "str",
                    positional=True,
                    required=True,
                    # A mixed folder reads only whole names (default_file_name).
                    help="current filename, with its extension"
                    if spec.ext == "*"
                    else "current filename (extension optional)",
                ),
                ParamSpec(
                    "new",
                    "str",
                    positional=True,
                    required=True,
                    help="new name (the extension is kept)",
                ),
            ],
        ),
    }
    if spec.showable:
        subs["show"] = Command(
            args="{filename}",
            help=f"Open the newest (or named) file in {folder}/ with the system viewer.",
            handler=_make_show_handler(folder, pattern, spec.ext),
            shows=True,
            needs=CapabilitySet.CONFIG_GUI_APPS,
            files=folder,
        )
    if spec.dumpable:
        subs["dump"] = Command(
            args="{filename}",
            help=f"Print the newest (or named) file from {folder}/ to the terminal.",
            handler=_make_dump_handler(folder, pattern, spec.ext),
            shows=True,
            needs=CapabilitySet.CONFIG_LOADED,
            files=folder,
        )
    subs["delete"] = Command(
        # Hand-rolled like .show and .dump: a positional param's synopsis is
        # always <name>, and a generated folder's takes a pattern too
        # (CLAUDE.md, "Declarative Command Parameters").
        args="<name|pattern>" if spec.generated else "<name>",
        help=(
            f"Delete a file from {folder}/; a pattern (* for all) deletes its matches, after a yes."
            if spec.generated
            else f"Delete a file from {folder}/, after a yes."
        ),
        handler=_make_delete_handler(folder, pattern, spec.ext, spec.generated),
        needs=CapabilitySet.MANAGE_FILES,
        files=folder,
        safety="destructive",
    )
    return subs


# ── The edit leaves ──────────────────────────────────────────────────────────
#
# ``/edit.<folder>`` and its noun-first twin ``/<folder>.edit`` are one
# declaration, built here, so the two spellings cannot drift; the run,
# proto, plugin and cfg plugins mount the twins.  The handlers decide
# WHICH file; ``ctx.internal.edit_file`` is how the frontend opens it: the
# TUI's own editor for the config, a .run or a .pro file (over SSH too),
# the system editor otherwise.

# Extensions the TUI opens in its own editor (``app._edit_file``), in a
# browser tab too; the rest go to the system editor, which needs a desktop
# the user sees (``gui_apps``).  Published: ``/edit <name>`` reads it to
# check that capability for the file it found.
TERMAPY_EDITS = frozenset({FOLDER_EXTS[RUN], FOLDER_EXTS[PROTO]})


def _folder_long_help(folder: str, text: str = "") -> Callable[[PluginContext], str]:
    """Dynamic long_help: the live file count ("42 scripts in run/", the folder's noun), then ``text``."""

    def long_help(ctx: PluginContext) -> str:
        return compose(folder_line(ctx, folder), text)

    return long_help


def _file_kind(ext: str) -> str:
    """``.run file`` for a typed folder, ``file`` for a mixed one (``firmware/``)."""
    return "file" if ext == "*" else f"{ext} file"


def open_in_editor(ctx: PluginContext, path: Path) -> CmdResult:
    """Open ``path`` in this frontend's editor; the value is the path.

    Fails with the reason when the TUI's own editor cannot read the file as
    text: it opens no editor then.
    """
    try:
        ctx.internal.edit_file(path)
    except (OSError, ValueError) as e:
        return CmdResult.fail(msg=f"Cannot edit: {e}")
    return CmdResult.ok(value=path)


def _make_edit_handler(folder: str, ext: str) -> Callable[[PluginContext, str], CmdResult]:
    """Handler: open a file by name, or list the folder when no name is given.

    Returns the opened file path as ``CmdResult.value``; bare, the
    ``/<folder>.list`` result.  A folder with a picker never gets here
    bare: the dispatcher opens the picker in the TUI and runs its list
    elsewhere (``PICKERS``).
    """

    def handler(ctx: PluginContext, args: str) -> CmdResult:
        name = args.strip()
        if not name:
            return _make_forward_list_handler(folder)(ctx, args)
        # The extension is optional (registry ``file-name-default-ext``).
        folder_dir = ctx.fs.folder(folder)
        path = default_file_name(folder_dir / name, ext)
        if not path.is_file():
            hint = file_suggestion(folder_dir, name, ext)
            return CmdResult.fail(msg=f"File not found: {name}{hint}")
        return open_in_editor(ctx, path)

    # The /help.dev text of each command built here (registry handler-docstring).
    handler.__doc__ = f"Open a {_file_kind(ext)} from the config's {folder}/ folder in the editor, or list the folder when no name is given."
    return handler


def _make_forward_list_handler(folder: str) -> Callable[[PluginContext, str], CmdResult]:
    """A bare ``/edit.<folder>`` lists with the folder family's ``.list``: one listing per folder.

    Forwarded through the engine to ``<family>.list`` (``proto.viz.list``
    for ``viz/``), so the listing (format, order, data records,
    ``/run.list``'s TITLE) is the folder command's own.
    """
    spec = spec_for(folder)
    target = f"{spec.family}.list" if spec is not None and spec.family else f"{folder}.list"

    def handler(ctx: PluginContext, args: str) -> CmdResult:
        return ctx.internal.dispatch(target)

    # The /help.dev text of each command built here (registry handler-docstring).
    handler.__doc__ = f"The same listing as {target}, so there is one listing per folder."
    return handler


# ── Handlers ─────────────────────────────────────────────────────────────────
# A handler's docstring is its developer help: /help.dev <command> prints it
# and developer /search indexes it, so keep it true (registry handler-docstring).


def _handler_edit_cfg(ctx: PluginContext, args: str) -> CmdResult:
    """``/edit.cfg`` and ``/cfg.edit``: open the loaded config."""
    return open_in_editor(ctx, Path(ctx.config_path))


def edit_command(folder: str) -> Command:
    """``/edit.<folder>`` and its noun-first twin ``/<folder>.edit``.

    One builder for both spellings, so they cannot drift: open an existing
    file from ``folder`` by name, or list the folder when bare (the TUI
    opens the folder's picker instead).  The TUI has its own editor for
    .run and .pro files, so those need ``file_editor``; a plugin's .py
    opens only in the system editor, which needs a desktop.

    Args:
        folder: A ``folders.FOLDERS`` name holding editable text files.
    """
    spec = spec_for(folder)
    if spec is None:
        raise ValueError(f"Unknown folder: {folder!r}")
    # A folder with a picker opens it on a bare call in the TUI and runs its
    # list elsewhere, which the SYNOPSIS's bare line says; a folder without
    # one is listed by the handler, which the text says.  MCP has no editor,
    # so the command is refused there, bare or not (review 2026-11-26, F20).
    picker = folder if folder in PICKERS else ""
    bare = "" if picker else f"  Bare lists {folder}/."
    own_editor = _own_editor(spec.ext)
    where = (
        "termapy's editor in the TUI, the system editor in the CLI"
        if own_editor
        else "the system editor"
    )
    optional = "" if spec.ext == "*" else f" (the {spec.ext} is optional)"
    text = (
        f"With a name, opens that existing file from {folder}/ in {where}"
        f"{optional}; a missing name fails.{bare}  "
        f"{{prefix}}{spec.family}.edit and {{prefix}}edit.{folder} are the same command."
    )
    return Command(
        args="{filename}",
        help=f"Open a {_file_kind(spec.ext)} for editing.",
        long_help=_folder_long_help(folder, text),
        handler=_make_edit_handler(folder, spec.ext),
        shows=True,
        needs=(CapabilitySet.FILE_EDITOR if own_editor else CapabilitySet.GUI_APPS).union(
            CapabilitySet(edit_files=True, code_folder_writes=folder in (PLUGIN, VIZ))
        ),
        files=folder,
        picker=picker,
    )


def edit_cfg_command() -> Command:
    """``/edit.cfg`` and its noun-first twin ``/cfg.edit``: open the current config."""
    return Command(
        help="Edit the current config file.",
        long_help=(
            "Opens the loaded config in termapy's config editor in the TUI, "
            "as F10 does, and in the system editor in the CLI.  {prefix}cfg.edit "
            "and {prefix}edit.cfg are the same command."
        ),
        handler=_handler_edit_cfg,
        shows=True,
        needs=CapabilitySet(file_editor=True, config_loaded=True, edit_files=True),
    )
