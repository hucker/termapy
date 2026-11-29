"""A test's config on disk, the one way a test writes one: ``write_config``.

Ten test files spread ``DEFAULT_CFG`` into a dict by hand to write a
config, all but one sharing its nested dicts: ``{**DEFAULT_CFG}`` copies
only the top level, so a test changing ``cfg["serial"]`` changed the
process-wide default (review 2026-11-26, D15).  Each now hands its own
defaults to this one builder, which starts from ``defaults.default_cfg``,
a deep copy.  Not ``config.new_config``: its starter buttons, side column
and connect-at-load are a new config's choices, and these tests exercise
the defaults.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def write_config(
    folder: Path, name: str = "rig", *, port: str = "DEMO", **settings: object
) -> tuple[dict, Path]:
    """``folder/<name>/<name>.cfg`` on disk, the defaults with ``port`` and ``settings``; return it and its path.

    Each of ``settings`` is laid over the defaults, a ``serial`` dict merged
    into the serial section, and the file is written by
    ``config.write_config_file`` in the standard order, so nothing else
    appears beside it: no data folder and no ``.gitignore``.

    Args:
        folder: The config root the config's own folder goes in.
        name: The config's name, its folder's and its file's.
        port: The port it names; ``""`` for none.
        **settings: Keys laid over the defaults, as written to the file.
    """
    from termapy.config import write_config_file
    from termapy.defaults import default_cfg

    cfg = default_cfg()
    cfg["serial"]["port"] = port
    for key, value in settings.items():
        if key == "serial" and isinstance(value, dict):
            cfg["serial"].update(value)
        else:
            cfg[key] = value
    path = folder / name / f"{name}.cfg"
    path.parent.mkdir(parents=True, exist_ok=True)
    write_config_file(path, cfg)
    return cfg, path
