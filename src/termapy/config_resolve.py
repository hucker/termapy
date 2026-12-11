"""Config-path resolution helpers.

Pure stdlib (``pathlib``) logic for finding and resolving termapy
config files.  Extracted from ``app.py`` so callers that must not
import Textual -- the CLI entry point, the ``--check`` flag -- can
share one implementation instead of duplicating it.

Public API:

- ``find_config()`` -- scan ``cfg_dir()`` for ``termapy_cfg/<name>/<name>.cfg``
  files and decide whether to auto-load, show a name picker, or show a
  file picker.
- ``resolve_config(name)`` -- turn a user-supplied name, path, or
  directory into a concrete ``.cfg`` path via a 5-rule chain.
- ``infer_config_from_run_file(path)`` -- walk up from a ``.run`` (or
  ``.pro``) script path to find the enclosing config.
- ``find_mcp_root(project)`` and ``choose_mcp_configs(root)`` -- how an MCP
  server finds its project's config folder and its config at launch.

All three are Textual-free and import ``cfg_dir`` lazily so importing
this module doesn't force the rest of ``termapy.config`` to load.
"""

from __future__ import annotations

from pathlib import Path

from termapy.folders import FOLDER_EXTS, PROTO, default_file_name, is_reserved_name, new_file_name
from termapy.matching import matches

# Where an MCP server looks for a project's config folder, in order.
MCP_CFG_PARENTS = (".", "src", "source")

# The name that makes a config the one an MCP server starts on.
MCP_CONFIG_PATTERN = "mcp_*"


def find_config() -> tuple[str | None, bool]:
    """Find config in ``termapy_cfg/<name>/<name>.cfg``.

    Returns ``(path, show_picker)``:

    - 1 cfg file:  ``(path, False)`` -- auto-load
    - 0 cfg files: ``(None, False)`` -- show name picker for new config
    - 2+ cfg files: ``(None, True)`` -- show file picker

    A quick session's config (``config.is_quick_config``) never counts: a
    bare start after a ``termapy COM3`` must not open COM3 unasked, nor
    turn the auto-load of the one real config into a picker (registry
    ``quick-config-port-is-name``).  A read: it writes nothing (``--check``
    relies on that).
    """
    from termapy.config import cfg_dir, config_files, is_quick_config

    cfg_files = [path for path in config_files(cfg_dir()) if not is_quick_config(path)]
    if len(cfg_files) == 1:
        return str(cfg_files[0]), False
    if len(cfg_files) > 1:
        return None, True
    return None, False


def find_mcp_root(project: Path) -> Path | None:
    """The config folder an MCP server uses for ``project``: the first of ``MCP_CFG_PARENTS``.

    The first folder that exists wins, whatever it holds.  There is no
    fallback to the OS config directory: a server enabled for an unrelated
    project must not pick up the user's other configs.  A read: it writes
    nothing.

    Args:
        project: The project's folder.

    Returns:
        The config folder, or None when the project has none.
    """
    from termapy.config import _LOCAL_DIR_NAME

    for parent in MCP_CFG_PARENTS:
        candidate = project / parent / _LOCAL_DIR_NAME
        if candidate.is_dir():
            return candidate
    return None


def choose_mcp_configs(root: Path) -> tuple[list[Path], str]:
    """The configs an MCP server tries at launch, in order, and why when there are none.

    The only config, else every ``mcp_*`` config: one is the choice, and
    several are a chain the server walks until a port opens.  Otherwise an
    agent picks, because a guess would open some device's port.  A read: it
    writes nothing.

    Args:
        root: The config folder.

    Returns:
        ``(paths, reason)``: paths to try in name order, and for an empty
        list the reason, one sentence naming no command.
    """
    from termapy.config import config_files

    files = config_files(root)
    if not files:
        return [], f"No configs in {root}."
    if len(files) == 1:
        return files, ""
    named = [path for path in files if matches(path.stem, MCP_CONFIG_PATTERN)]
    if named:
        return named, ""
    return [], f"{len(files)} configs and none named {MCP_CONFIG_PATTERN}, so none was chosen."


def resolve_config(name: str) -> str | None:
    """Resolve a config name, path, or directory to a ``.cfg`` file.

    A device name (``COM7``, ``con.cfg``: ``folders.RESERVED_NAMES``) names
    no config on any OS, and the file system is not asked (registry
    ``device-name-never-a-config``).  Config names are cross-platform, so
    one rule holds everywhere; on Windows the name is the device itself, a
    busy port answers ``is_file()`` True and reading it opens the port,
    which made ``termapy COM7`` report "failed to load config" while
    another program held COM7 (review 2026-11-19, M8).

    Resolution chain (first match wins):

    1. Exact file -- path exists and is a file.
    2. Directory -- look for ``<dirname>.cfg`` inside.
    3. ``cfg_dir()/<name>/<name>.cfg`` -- bare name via configured cfg dir.
    4. ``./termapy_cfg/<name>/<name>.cfg`` -- bare name via cwd.
    5. ``<name>.cfg`` appended -- in case the extension was omitted.

    A config is read in any case and answered as the disk spells it
    (``_named_config``): ``DEMO`` finds ``demo/DEMO.cfg`` on every OS, and
    the path a load keeps is the one ``/cfg.list`` lists.

    Returns ``None`` if nothing matched.
    """
    from termapy.config import cfg_dir

    p = Path(name)
    if is_reserved_name(p.name):
        return None
    # 1. Exact file.
    if p.is_file():
        return str(_as_on_disk(p))
    # 2. Directory -- look for <dirname>.cfg inside.
    if p.is_dir():
        candidate = p / f"{p.name}.cfg"
        if candidate.exists():
            return str(_as_on_disk(candidate))
    # 3. cfg_dir/<name>/<name>.cfg (configured cfg dir).  A bare name is the
    # config's name as typed: `v1.2` is the config v1.2, not v1, and every
    # quick config for a network port has dots (review 2026-11-26, F6).
    stem = p.stem if p.suffix.lower() == ".cfg" else p.name
    try:
        found = _named_config(Path(cfg_dir()), stem)
        if found is not None:
            return str(found)
    except SystemExit:
        pass  # cfg_dir doesn't exist yet -- skip this rule.
    # 4. ./termapy_cfg/<name>/<name>.cfg (cwd fallback).
    found = _named_config(Path("termapy_cfg"), stem)
    if found is not None:
        return str(found)
    # 5. Append .cfg.
    if not name.endswith(".cfg"):
        candidate = Path(f"{name}.cfg")
        if candidate.exists():
            return str(candidate)
    return None


def _named_config(root: Path, name: str) -> Path | None:
    """The config ``name`` names in ``root``, spelled as the disk spells it; None when none or two do.

    A name is read in any case, as Windows and macOS read a path, and
    answered as ``config.config_files`` lists it, so the path a load keeps
    is the one ``/cfg.list`` compares against, and a case-sensitive file
    system finds ``demo/DEMO.cfg`` from ``DEMO`` too.  An exact name wins
    where a case-sensitive one holds two configs that differ only in case;
    two and no exact one name nothing.
    """
    from termapy.config import config_files

    folded = name.casefold()
    found = [path for path in config_files(root) if path.stem.casefold() == folded]
    picks = [path for path in found if path.stem == name] or found
    return picks[0] if len(picks) == 1 else None


def _as_on_disk(path: Path) -> Path:
    """A config's path typed in another case, as the disk spells it; any other path as it is."""
    from termapy.config import is_config_file

    if not is_config_file(path):
        return path
    found = _named_config(path.parent.parent, path.stem)
    return found if found is not None and found.samefile(path) else path


def infer_config_from_run_file(run_path: str) -> str | None:
    """Infer config path from a ``.run`` (or ``.pro``) script path.

    If the script is at ``termapy_cfg/<name>/scripts/foo.run``, the
    config is ``termapy_cfg/<name>/<name>.cfg``.  Walks up the parent
    chain looking for any ``*.cfg`` file, stopping short of the
    ``termapy_cfg`` root so we don't mistakenly pick a sibling config.
    """
    p = Path(run_path).resolve()
    for parent in p.parents:
        cfgs = list(parent.glob("*.cfg"))
        if cfgs and parent.name != "termapy_cfg":
            return str(cfgs[0])
    return None


def proto_dir_for(config_path: str) -> Path:
    """The ``proto/`` folder that sits beside a config file.

    Args:
        config_path: Path to a ``.cfg`` file.

    Returns:
        The sibling ``proto/`` directory (which may not exist).
    """
    return Path(config_path).parent / "proto"


def proto_script_name(name: str) -> str:
    """Normalize a ``.pro`` script name, appending the extension if absent.

    Exposed separately so an error message can report the name that was
    actually searched for (``smoke.pro``) rather than what the user typed
    (``smoke``), without the caller re-implementing the rule.

    Args:
        name: User-supplied script name, with or without ``.pro``.

    Returns:
        The name with a single ``.pro`` extension.
    """
    return new_file_name(name, FOLDER_EXTS[PROTO])


def resolve_proto_path(name: str, config_path: str) -> Path | None:
    """Resolve a ``.pro`` script name to an existing file, or None.

    Two locations are tried, in order: the name as given (so a path
    typed relative to the shell's cwd wins), then inside the config's
    ``proto/`` folder.  Either may leave off ``.pro``, so ``smoke`` and
    ``smoke.pro`` behave identically.

    Returns None rather than exiting so the caller owns the error
    message and exit code -- this stays a pure lookup.

    Args:
        name: User-supplied script name or path, with or without ``.pro``.
        config_path: Path to the active ``.cfg`` file.

    Returns:
        The resolved path, or None when neither location has the file.
    """
    for path in (Path(name), proto_dir_for(config_path) / name):
        found = default_file_name(path, FOLDER_EXTS[PROTO])
        if found.is_file():
            return found
    return None
