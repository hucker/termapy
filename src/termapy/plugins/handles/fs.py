"""FilesystemHandle -- the active config's data folders, the write guards and the file opener.

Reachable as ``ctx.fs.*``.  Domain: every data folder in
``folders.FOLDERS`` under the active config's folder, the guards a write
passes, and the system file-open primitive.

Self-contained dataclass: the active config's path (wired by
``PluginContext.__post_init__``) and the ``open_file`` callable (wired by
the host) are callable fields.  Capability gating reads from the
``capabilities`` field (a snapshot of the host's CapabilitySet, populated
by ``PluginContext.__post_init__``).
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from termapy.folders import (
    CAP,
    CONFIG_SUFFIX,
    FOLDER_NAMES,
    GENERATED,
    PLUGIN,
    PROF,
    PROTO,
    PROTO_RESULTS,
    RUN,
    SS,
    VIZ,
    inside,
    is_inside,
    spec_for,
    validate_portable_name,
)
from termapy.plugins.capabilities import (
    CapabilitySet,
    MissingCapability,
    confined_text,
    requires_text,
    unavailable_text,
)

# The folders termapy imports Python from, in the case a typed path may use.
_CODE_FOLDERS = frozenset(name.casefold() for name in (PLUGIN, VIZ))

# The folders of what a person writes, as against termapy's output
# (``FolderSpec.generated``): a write into one needs ``edit_files``.
_AUTHORED_FOLDERS = frozenset(name.casefold() for name in FOLDER_NAMES if name not in GENERATED)


def _as_windows_writes(name: str) -> str:
    """``name`` as Windows writes it, case folded: ``plugin.`` and ``x.cfg::$DATA`` lose their tails."""
    return name.split(":")[0].rstrip(". ").casefold()


@dataclass
class FilesystemHandle:
    """The active config's data folders + system file opener (gated by ``gui_apps``).

    Plugins read a folder via ``ctx.fs.folder(CAP)``, any ``FOLDERS`` key,
    or one of the five named shorthands (``ctx.fs.cap_dir``), and open
    files via ``ctx.fs.open_file(path)``.  ``open_file`` requires the
    ``gui_apps`` capability -- on a headless or SSH-without-X11 host
    the system opener succeeds silently while opening on the wrong
    machine, which is worse than a clear refusal.
    """

    # The active config's file, "" with none.  PluginContext wires it to
    # ctx.config_path, so a config switch sets one value and every folder
    # follows: no host re-points a folder.
    _config_path: Callable[[], str] = lambda: ""

    # Backing callables for the gated open_file and reveal_file: the one
    # way the desktop's opener is reached (registry raw-primitive-one-home).
    _open_file_impl: Callable = lambda path: None
    _reveal_file_impl: Callable = lambda path: None
    # The file the running capture writes, None when none runs: the
    # host's capture engine answers, and guard_file_write refuses it.
    _capture_file: Callable[[], Path | None] = lambda: None

    # Capability snapshot for the gates.  PluginContext sets this in
    # __post_init__ to its own CapabilitySet.
    capabilities: CapabilitySet = field(default_factory=CapabilitySet)

    def folder(self, name: str) -> Path:
        """The active config's data folder ``name``, any ``folders.FOLDERS`` key; ``.`` with no config.

        A location, whether or not the folder exists: asking creates nothing
        (registry ``reads-never-write``).  A write makes it at the write,
        ``ensure_folder(ctx.fs.folder(CAP)) / name`` (registry
        ``folders-ensure-only``).

        Raises:
            ValueError: ``name`` is not a ``FOLDERS`` key.
        """
        spec = spec_for(name)
        if spec is None:
            raise ValueError(f"Unknown folder: {name!r}")
        config_path = self._config_path()
        return Path(config_path).parent / spec.name if config_path else Path(".")

    @property
    def ss_dir(self) -> Path:
        """The screenshot folder, ``folder(SS)``."""
        return self.folder(SS)

    @property
    def scripts_dir(self) -> Path:
        """The ``.run`` script folder, ``folder(RUN)``."""
        return self.folder(RUN)

    @property
    def proto_dir(self) -> Path:
        """The ``.pro`` protocol script folder, ``folder(PROTO)``."""
        return self.folder(PROTO)

    @property
    def cap_dir(self) -> Path:
        """The capture folder, ``folder(CAP)``."""
        return self.folder(CAP)

    @property
    def prof_dir(self) -> Path:
        """The ``/run.profile`` timing folder, ``folder(PROF)``."""
        return self.folder(PROF)

    def _require_gui_apps(self, method: str) -> None:
        """Raise MissingCapability unless the host provides ``gui_apps``.

        Without it the desktop's opener would succeed silently on a machine
        the user cannot see (SSH without X11, a TUI served in a browser),
        which is worse than a clear refusal.
        """
        if not self.capabilities.gui_apps:
            raise MissingCapability(
                f"ctx.fs.{method} requires gui_apps capability; "
                "declare needs=CapabilitySet.GUI_APPS on your Command"
            )

    def open_file(self, path: str | Path) -> None:
        """Open a file or folder in the system viewer/editor.

        Raises:
            MissingCapability: if the environment doesn't provide
                ``gui_apps``.  Declare ``needs=CapabilitySet.GUI_APPS``
                on your Command to gate dispatch instead.
        """
        self._require_gui_apps("open_file")
        self._open_file_impl(path)

    def reveal_file(self, path: str | Path) -> None:
        """Show a file in the system file manager with it selected.

        The pickers' path links call it.  Linux has no "select this file"
        call, so there the file's folder opens.

        Raises:
            MissingCapability: if the environment doesn't provide
                ``gui_apps``, as for ``open_file``.
        """
        self._require_gui_apps("reveal_file")
        self._reveal_file_impl(path)

    # The one place caller-supplied file names become paths.  Every
    # command that reads or writes a user-named file MUST route through
    # here so containment is a single checkable invariant, not a
    # per-command discipline (which historically some commands got and
    # some missed).  See docs and the security audit.
    def resolve(self, name: str, folder: str) -> Path:
        """Resolve a caller-supplied file name against a per-config folder.

        A plain name lands inside ``folder``.  An absolute path or ``..``
        that escapes the folder is refused UNLESS the host grants
        ``filesystem_unconfined`` -- so an MCP client (a remote/automated
        peer) and a ``--web`` session served to the network are confined to
        the config sandbox, while the operator at a CLI/TUI keeps host-wide
        paths.  The containment is ``folders.inside``, as for the ``.dump``
        commands and the MCP capture resource.

        Args:
            name: Caller-supplied file name or path.
            folder: Which data folder, a ``folders.FOLDERS`` key (``CAP``,
                ``RUN``, ...), as ``folder()`` takes.

        Returns:
            The resolved absolute ``Path``.

        Raises:
            MissingCapability: ``name`` escapes ``folder`` and the host
                lacks ``filesystem_unconfined`` (dispatch converts this to
                a clean ``CmdResult.fail``).
            ValueError: unknown ``folder``.
        """
        base = self.folder(folder)
        target = inside(base, name)
        if target is not None:
            return target
        if self.capabilities.filesystem_unconfined:
            return (base / name).resolve()
        raise MissingCapability(
            f"Path {name!r} escapes the {base.name or folder}/ sandbox. {confined_text()}"
        )

    def guard_external_path(self, arg: str, what: str = "Path") -> None:
        """Refuse a free-path argument that points outside the sandbox.

        For commands whose argument is a whole path rather than a
        folder-relative name (e.g. ``/profile.save <path>``,
        ``/profile.load <path>``, ``/cfg.load <path>``): an absolute path
        or a ``..`` traversal is refused UNLESS the host grants
        ``filesystem_unconfined``.  A plain name or in-sandbox relative
        path is always allowed, so name-based loads (``/cfg.load mydevice``)
        keep working under the MCP sandbox.

        Raises:
            MissingCapability: ``arg`` escapes the sandbox and the host
                lacks ``filesystem_unconfined``.
        """
        p = Path(arg)
        escapes = p.is_absolute() or ".." in p.parts
        if escapes and not self.capabilities.filesystem_unconfined:
            raise MissingCapability(
                f"{what} {arg!r} is outside the config sandbox. {confined_text()}"
            )

    def guard_code_folder(self, folder: Path) -> None:
        """Refuse a write into a folder termapy imports code from, without ``code_folder_writes``.

        Python in ``plugin/`` or ``viz/`` runs at the next load, so an MCP
        client writing there would step around every other gate.  Unlike the
        sandbox above, no flag grants MCP the capability (registry
        ``mcp-no-code-writes``).

        Below the config root every part of the path counts, because
        ``plugin/sub/`` is still in ``plugin/``.  Above the root a folder named
        ``plugin`` is only where a project happens to live, so a path outside
        the root is judged by its last part.

        Args:
            folder: The folder the file lands in.

        Raises:
            MissingCapability: The folder is or sits in one that holds code, and
                the host lacks ``code_folder_writes``.
        """
        if self.capabilities.code_folder_writes:
            return
        resolved = folder.resolve()
        config_folder = self._config_folder()
        cfg_root = config_folder.parent if config_folder else None
        parts = (
            resolved.relative_to(cfg_root).parts
            if cfg_root and is_inside(resolved, cfg_root)
            else (resolved.name,)
        )
        for part in parts:
            # Windows makes plugin. and plugin::$INDEX_ALLOCATION the folder plugin/.
            if _as_windows_writes(part) in _CODE_FOLDERS:
                raise MissingCapability(
                    f"Folder {part!r} holds code termapy imports: an MCP client cannot write there."
                )

    def guard_capture_file(self, path: Path) -> None:
        """Refuse a change to the file a running capture writes, in every frontend.

        The file is the capture's until it stops: a write or an append would
        corrupt it, and a rename or a delete would leave the capture writing
        a file that is gone (registry ``capture-file-held``).  It is matched
        by what it is, not how it is spelled.  ``guard_file_write`` asks
        this after the name; a rename or a delete asks it alone.

        Args:
            path: The file about to be written, appended to, renamed or
                deleted.

        Raises:
            MissingCapability: The running capture writes the file.
        """
        held = self._capture_file()
        if held is not None and path.exists() and held.exists() and os.path.samefile(path, held):
            raise MissingCapability(f"File in use: {path.name} (the running capture writes it)")

    def guard_file_write(self, path: Path) -> None:
        """Refuse a file write that changes what the host may not: another's file, or a config.

        In every frontend a name some OS cannot hold is refused first
        (``validate_portable_name``, registry ``names-portable``), before
        anything asks the disk, which answers a device name such as ``nul``
        as a file that exists: Windows takes it as a device that keeps
        nothing, and a file made elsewhere with ``:`` in its name will not
        check out there.  Then the running capture's file is refused
        (``guard_capture_file``).  Inside its config's folder an MCP client
        may write over a file, as a person can (decision 2026-11-05).
        Outside it a file is not the config's to change, by replacing it or
        by adding to it, without ``manage_files``, which no flag grants MCP
        (registry ``mcp-no-code-writes``).  Nor does a file write make a
        config file, whose on-connect commands a person's session runs with
        no one asking, without ``on_connect_commands`` (registry
        ``mcp-no-auto-run``).  Nor, without ``edit_files``, does it change a
        file a person writes: a config, or one in a data folder that is not
        termapy's output (registry ``authored-writes-need-edit-files``).  A
        code folder is ``guard_code_folder``'s answer.

        Args:
            path: The file about to be written or appended to.

        Raises:
            MissingCapability: The file's name is one some OS cannot hold;
                the running capture writes the file; the host lacks
                ``manage_files`` and the file exists outside the config's
                folder or with no config loaded; it lacks
                ``on_connect_commands`` and the file is a config file; or it
                lacks ``edit_files`` and the file is one a person writes.
        """
        reason = validate_portable_name(path.name)
        if reason is not None:
            raise MissingCapability(reason)
        self.guard_capture_file(path)
        if not self.capabilities.manage_files and path.exists():
            config_folder = self._config_folder()
            if config_folder is None or not is_inside(path, config_folder):
                raise MissingCapability(
                    f"File exists: {path.name} "
                    "(an MCP client never changes a file outside the config's folder)"
                )
        if not self.capabilities.on_connect_commands and _as_windows_writes(path.name).endswith(
            CONFIG_SUFFIX
        ):
            raise MissingCapability(
                f"File {path.name} would be a config file, whose on-connect commands run "
                "in a person's session: an MCP client never writes one."
            )
        if not self.capabilities.edit_files and self._authored(path):
            raise MissingCapability(
                f"File {path.name} is one a person writes: changing it needs "
                f"{requires_text(['edit_files'], '')}; {unavailable_text(['edit_files'])}"
            )

    def _authored(self, path: Path) -> bool:
        """Whether ``path`` is a file a person writes: a config, or one in an authored data folder.

        The folder is the path's first part below the config's folder, or
        below the config root for the global layer (``plugin/``, ``dev/``,
        ``lib/``); a path outside both is not the config's (registry
        ``authored-writes-need-edit-files``).  ``proto/test/`` is
        ``/proto.run``'s results, termapy's output (``PROTO_RESULTS``).
        """
        if _as_windows_writes(path.name).endswith(CONFIG_SUFFIX):
            return True
        resolved = path.resolve()
        config_folder = self._config_folder()
        for base in (config_folder, config_folder.parent if config_folder else None):
            if base is not None and is_inside(resolved, base):
                parts = [_as_windows_writes(part) for part in resolved.relative_to(base).parts]
                if parts[:2] == [PROTO, PROTO_RESULTS] and len(parts) > 2:
                    return False
                return len(parts) > 1 and parts[0] in _AUTHORED_FOLDERS
        return False

    def _config_folder(self) -> Path | None:
        """The active config's folder, resolved, or ``None`` with no config, when the data folders are ``.``."""
        config_path = self._config_path()
        return Path(config_path).parent.resolve() if config_path else None
