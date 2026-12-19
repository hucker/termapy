"""User-level application directories and files for termapy.

Per-project config lives in ``termapy_cfg/<name>/`` alongside the
user's work.  This module is the opposite end of the scale: **app-wide
state and config** that isn't tied to any single project.

Two concepts:

- **state** -- machine-written data the user doesn't edit by hand:
  the PyPI update-check timestamps in ``app_state_dir() / state.json``,
  and the running sessions' breadcrumbs in ``app_state_dir() / running``
  (``breadcrumbs``).  Safe to delete; the app will regenerate.
  There is no app-wide log: logs are per config (``<cfg>.log``).
- **config** -- persistent, user-editable global preferences that
  apply across all termapy projects.  Lives in
  ``app_config_dir() / config.json``; ``APP_CONFIG_DEFAULTS`` names
  every setting.

Resolved via ``platformdirs`` so paths follow each OS's convention:

- Windows: ``%LOCALAPPDATA%\\termapy\\`` (same dir for both state and
  config; Windows has no XDG-style split).
- macOS:   ``~/Library/Application Support/termapy/`` (config) and
           ``~/Library/Application Support/termapy/`` (state).
- Linux:   ``~/.config/termapy/`` (config) and
           ``~/.local/state/termapy/`` (state), honoring ``XDG_*``.

The env vars ``TERMAPY_STATE_DIR`` and ``TERMAPY_CONFIG_DIR`` override
the platform default per invocation -- handy for tests, CI runners,
and the occasional odd setup where the default location isn't
writable.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from platformdirs import user_config_dir, user_state_dir

_APP_NAME = "termapy"
_STATE_FILE_NAME = "state.json"
_CONFIG_FILE_NAME = "config.json"

# Every app-wide setting and its default: what ``config.json`` may hold.
# ``update_check``: ask PyPI once a week whether a newer termapy is out
# (``update_check``).
APP_CONFIG_DEFAULTS: dict[str, bool] = {"update_check": True}


def app_state_dir() -> Path:
    """Return the directory for app-wide state, which may not exist yet.

    Honors ``TERMAPY_STATE_DIR`` for a full override.  Intended for
    machine-written state files the user doesn't edit: caches,
    timestamps, PyPI check markers, etc.  A read: the folder is created
    by the first write into it (``save_app_state``).
    """
    override = os.environ.get("TERMAPY_STATE_DIR")
    return Path(override) if override else Path(user_state_dir(_APP_NAME, appauthor=False))


def app_config_dir() -> Path:
    """Return the directory for app-wide user config, which may not exist yet.

    Honors ``TERMAPY_CONFIG_DIR`` for a full override.  Intended for
    persistent, user-editable global preferences that apply across
    all termapy projects.  A read, like ``app_state_dir``.
    """
    override = os.environ.get("TERMAPY_CONFIG_DIR")
    return Path(override) if override else Path(user_config_dir(_APP_NAME, appauthor=False))


def app_state_file() -> Path:
    """Return the path to the app-wide state JSON file.

    The file itself may not exist yet; callers should handle that
    via ``load_app_state()`` rather than reading directly.
    """
    return app_state_dir() / _STATE_FILE_NAME


def app_config_file() -> Path:
    """Return the path to the app-wide config JSON file.

    The file itself may not exist yet; callers should handle that
    via ``load_app_config()`` rather than reading directly.
    """
    return app_config_dir() / _CONFIG_FILE_NAME


def load_app_state() -> dict:
    """Load ``state.json`` or return ``{}`` on any error.

    Missing file, malformed JSON, permissions error -- all return
    an empty dict so callers get a clean slate rather than having
    to guard against I/O.
    """
    from termapy.folders import read_atomic

    try:
        data = json.loads(read_atomic(app_state_file()))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def save_app_state(state: dict) -> None:
    """Write ``state.json``, swallowing any I/O error.

    App-wide state is non-critical; a failed save just means the
    next session starts from an older snapshot.  Not worth bothering
    the user about.
    """
    from termapy.folders import write_atomic

    try:
        path = app_state_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(path, json.dumps(state, indent=2))
    except OSError:
        pass


def load_app_config() -> dict:
    """``config.json``'s settings as the user wrote them; ``{}`` when there is no file.

    Unlike the state, a person wrote this: a file that cannot be read is
    an error, never an empty one, so a caller cannot take a typo for the
    defaults.  A byte-order mark an editor or PowerShell saved is skipped.

    Raises:
        OSError: The file is there and cannot be read.
        ValueError: It is not a JSON object in UTF-8.
    """
    from termapy.folders import read_atomic

    try:
        data = json.loads(read_atomic(app_config_file()))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    return data


def seed_app_config() -> Path:
    """Write each setting ``config.json`` lacks into it at its default, and return its path.

    What ``/app.config.edit`` opens, so the file names every setting there
    is.  What the user wrote stays; a file that cannot be read is left as
    it is, for the editor to show.

    Raises:
        OSError: The file or its folder cannot be written.
    """
    from termapy.folders import write_atomic

    path = app_config_file()
    try:
        config = load_app_config()
    except (OSError, ValueError):
        return path
    if any(name not in config for name in APP_CONFIG_DEFAULTS):
        path.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(path, json.dumps({**APP_CONFIG_DEFAULTS, **config}, indent=4) + "\n")
    return path
