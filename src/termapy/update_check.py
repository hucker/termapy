"""The weekly update check: one request to PyPI, and whether the user allows it.

The one web request termapy makes on its own (registry
``web-request-one-home``), kept as small as it can be (registry
``update-check-limits``):

- **Who asks:** the TUI, on a background thread.  ``/app.ver.latest`` and
  ``/app.ver.info`` ask when someone runs them.
- **What is sent:** a GET of termapy's public page on pypi.org, with
  ``User-Agent: termapy``.  No version, no identifier, nothing about the
  machine or its devices.
- **When:** at most once in 7 days, a failed attempt included, and never in
  the first 7 days: a new install is current, and its user has had no
  chance yet to say no.
- **What is taken from the reply:** one version number.  A redirect, a
  reply over 1 MB, or anything that is not a version number is dropped.
  Nothing is downloaded or installed.
- **Off:** ``"update_check": false`` in the app-wide ``config.json``
  (``/app.config.edit``).  A ``config.json`` termapy cannot read is off too.

**Any failure is silent.**  Network down, PyPI's page moved, changed or
gone, state file corrupt: the check gives up for the week, shows nothing,
and writes one line to the diagnostic log (``diag_log``) that says why.

PyPI's JSON page is the source because ``info.version`` is PyPI's own
answer for the current release, which skips a withdrawn one; its smaller
addresses list every release and leave the choice to the reader (decision
2026-12-12).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from packaging.version import InvalidVersion, Version

from termapy import diag_log
from termapy.app_dirs import (
    APP_CONFIG_DEFAULTS,
    load_app_config,
    load_app_state,
    save_app_state,
)
from termapy.scripting import parse_bool

# Tunables -- module-level so tests can patch them cleanly.
_PYPI_JSON_URL = "https://pypi.org/pypi/termapy/json"
_HTTP_TIMEOUT_S = 2.0
_CHECK_INTERVAL_DAYS = 7
# PyPI's reply was 140 KB in 2026-12.
_MAX_REPLY_BYTES = 1_000_000
_MAX_VERSION_CHARS = 64
# A failure's reason can quote the server (its status line).
_MAX_REASON_CHARS = 200

# Subkey under which this feature stores its slice of state.json.
# Other features get their own subkeys; the file is a shared dict
# keyed by feature name so we don't scatter N small JSON files.
_STATE_KEY = "update_check"
# The setting in the app-wide config.json.
_SETTING = "update_check"


def enabled() -> bool:
    """Whether termapy may ask PyPI on its own: ``update_check`` in the app-wide ``config.json``, on by default.

    A file or a value that cannot be read is off: someone wrote it, most
    likely to say no, so a typo never becomes a request.  The diagnostic
    log says why.
    """
    try:
        value = load_app_config().get(_SETTING, APP_CONFIG_DEFAULTS[_SETTING])
        return value if isinstance(value, bool) else parse_bool(str(value), what=_SETTING)
    except (OSError, ValueError) as e:
        diag_log.warning("update check off, config.json error: %s", e, once=_SETTING)
        return False


def _load_state() -> dict:
    """Load this feature's slice of the shared app state file.

    Returns the ``update_check`` subkey of ``state.json``, or an
    empty dict if the file / subkey is missing or unreadable.
    """
    whole = load_app_state()
    slice_ = whole.get(_STATE_KEY)
    return slice_ if isinstance(slice_, dict) else {}


def _save_state(slice_: dict) -> None:
    """Persist this feature's slice back into the shared app state file.

    Reads the full ``state.json``, replaces the ``update_check``
    subkey, writes the whole thing back.  Other features' subkeys
    are preserved.
    """
    whole = load_app_state()
    whole[_STATE_KEY] = slice_
    save_app_state(whole)


def _now() -> datetime:
    """Return current UTC time.  Seam for test clock injection."""
    return datetime.now(UTC)


def _parse_iso(value: str) -> datetime | None:
    """Parse an ISO-8601 string (a trailing ``Z`` is UTC); return None on any failure."""
    try:
        dt = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def _claim_week(now: datetime) -> bool:
    """Whether this start may ask PyPI: the last attempt is 7 days old, and this one is on record.

    The attempt is written down before the request and read back, so no
    failure, kill or second window asks again within the week, and a state
    folder that cannot be written means no request rather than one at every
    start.  With no time on record (a new install), or one in the future (a
    clock set back), a new week starts and nothing is asked.
    """
    state = _load_state()
    last = _parse_iso(state.get("last_checked", ""))
    in_past = last is not None and last <= now
    if in_past and now - last < timedelta(days=_CHECK_INTERVAL_DAYS):
        return False
    _save_state({**state, "last_checked": now.isoformat()})
    return in_past and _load_state().get("last_checked") == now.isoformat()


def _valid_version(value: object) -> str | None:
    """``value`` as a version number, None for anything else: all that a reply or the state file can put on screen."""
    if not isinstance(value, str) or len(value) > _MAX_VERSION_CHARS:
        return None
    try:
        return str(Version(value))
    except InvalidVersion:
        return None


def _fetch_pypi_latest(url: str = _PYPI_JSON_URL) -> str | None:
    """The latest termapy version on PyPI, or None on any error, its reason one line in the diagnostic log.

    One GET, answered by ``url`` itself.  The opener is made of only what
    that takes, the system's proxy and the certificate check included: it
    has no part that follows a redirect or opens a file or FTP address, so
    no reply can send it anywhere else.  ``urllib`` is imported here because
    only this check needs it (~20 ms at startup otherwise).

    Args:
        url: The address asked; a test gives its own server's.
    """
    import http.client
    import urllib.request

    opener = urllib.request.OpenerDirector()
    for handler in (
        urllib.request.ProxyHandler,
        urllib.request.HTTPHandler,
        urllib.request.HTTPSHandler,
        urllib.request.HTTPErrorProcessor,
        urllib.request.HTTPDefaultErrorHandler,
    ):
        opener.add_handler(handler())
    request = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": "termapy"}
    )
    try:
        with opener.open(request, timeout=_HTTP_TIMEOUT_S) as reply:
            body = reply.read(_MAX_REPLY_BYTES + 1)
        if len(body) > _MAX_REPLY_BYTES:
            raise ValueError(f"the reply is over {_MAX_REPLY_BYTES} bytes")
        version = _valid_version(json.loads(body)["info"]["version"])
        if version is None:
            raise ValueError("the reply names no valid version")
        return version
    # URLError, HTTPError and a timeout are OSErrors; bad JSON and bad UTF-8 ValueErrors.
    except (
        OSError,
        http.client.HTTPException,
        ValueError,
        LookupError,
        TypeError,
        RecursionError,
    ) as e:
        reason = "".join(filter(str.isprintable, f"{type(e).__name__}: {e}"))
        diag_log.warning("no termapy version from PyPI: %s", reason[:_MAX_REASON_CHARS])
        return None


def _is_newer(latest: str, current: str) -> bool:
    """PEP 440 version compare.  Return False on any parse error."""
    try:
        return Version(latest) > Version(current)
    except InvalidVersion:
        return False


def check_now(current_version: str) -> tuple[str | None, bool]:
    """On-demand version compare against PyPI.  No throttle, no setting, no state writes.

    Used by ``/app.ver.latest`` and ``/app.ver.info``, where the user
    asked for a fresh comparison: ``update_check`` and the 7-day limit
    are about what termapy does unasked.

    Args:
        current_version: Installed termapy version (typically from
            ``importlib.metadata.version("termapy")``).

    Returns:
        Tuple of ``(latest, outdated)``.  ``latest`` is the version
        string PyPI reports, or ``None`` on any fetch error
        (caller decides how loud to be).  ``outdated`` is True iff
        ``latest`` is strictly higher than ``current_version`` per
        PEP 440 ordering; False otherwise (including when
        ``latest`` is None).
    """
    latest = _fetch_pypi_latest()
    if latest is None:
        return None, False
    return latest, _is_newer(latest, current_version)


def cached_status(current_version: str) -> tuple[str | None, bool]:
    """Network-free read of the last PyPI version ``check`` cached.

    For ambient UI (the Help tooltip) that wants to show an
    up-to-date / update-available line without ever blocking on the
    network or risking an error on render.  Reads ``latest_seen`` from
    ``state.json`` -- populated by the background ``check`` -- and
    compares it to ``current_version``.

    The value is at most ``_CHECK_INTERVAL_DAYS`` stale, matching the
    background check's cadence; interactive callers wanting a fresh
    answer use ``check_now`` instead.  With the check off there is
    nothing to say: an old answer would only grow more wrong.

    Args:
        current_version: Installed termapy version.

    Returns:
        Tuple of ``(latest_seen, outdated)``.  ``latest_seen`` is the
        cached PyPI version string, or ``None`` if no check has ever
        succeeded or the check is off (nothing to show -- caller stays
        silent).
        ``outdated`` is True iff ``latest_seen`` is strictly higher
        than ``current_version``.  Never raises.
    """
    try:
        latest = _valid_version(_load_state().get("latest_seen")) if enabled() else None
        if latest is None:
            return None, False
        return latest, _is_newer(latest, current_version)
    except Exception:
        # Same silent contract as the rest of the module: silent on screen.
        diag_log.exception("update check's cached status raised")
        return None, False


def check(current_version: str) -> str | None:
    """Ask PyPI if the setting and the week allow it.  Return a newer version, or None.

    None when the check is off, when the week is not up (``_claim_week``),
    when PyPI gave no version number, when the version is not newer than
    ``current_version``, and on any unexpected exception.
    """
    try:
        if not enabled() or not _claim_week(_now()):
            return None
        latest = _fetch_pypi_latest()
        # Kept for ``cached_status``, newer or not.  No answer replaces an old
        # "you have the latest version", which nothing now backs, and leaves
        # an old "update available", which is still true.
        if latest is not None or not cached_status(current_version)[1]:
            _save_state({**_load_state(), "latest_seen": latest})
        return latest if latest and _is_newer(latest, current_version) else None
    except Exception:
        # Catch-all guard: nothing from this module should ever propagate.
        diag_log.exception("update check raised")
        return None
