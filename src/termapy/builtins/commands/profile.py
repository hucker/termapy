"""Built-in plugin: /profile.* commands.

Subcommands:

- ``/profile.validate <path>`` -- schema-check a profile file.
- ``/profile.load <path>`` -- load a profile from a file.
- ``/profile.load cmd=<command>`` -- fetch a profile from the connected
  device and install it as the active profile.
- ``/profile.load`` (no args) -- reload the current source (file or cmd).
- ``/profile.save`` -- write the active profile to a file (defaults to
  ``<cfg_dir>/<cfg_name>.profile.json``, which MCP loads at connect by
  convention; the TUI and CLI load it when ``profile_path`` names it).
- ``/profile.save <path>`` -- save to an explicit path.
- ``/profile.unload`` -- clear the active profile.
- ``/profile.info`` -- show metadata of the active profile.

Active-profile state lives in ``ctx.ns("active_profile")`` so multiple
consumers (the MCP catalog, /profile.info, future /mcp.* commands)
read from the same source.  Two internal fields on the namespace
track where the profile came from for the no-args reload:

- ``__source_path`` (str) -- absolute path of the loaded profile file.
- ``__source_cmd`` (str) -- device command used to fetch the profile.

Exactly one of those two is set at a time; ``/profile.unload`` and
``/profile.load`` clear both before populating one.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import TYPE_CHECKING

from termapy.defaults import cfg_value
from termapy.folders import PROFILE_SUFFIX, file_suggestion, sidecar_path
from termapy.plugins import CapabilitySet, CmdResult, Command, UsageError
from termapy.plugins.capabilities import STATE_MESSAGES
from termapy.plugins.params import ParamSpec
from termapy.profile import (
    load_profile,
    save_profile,
    validate_profile,
)
from termapy.scripting import parse_duration, parse_keywords

if TYPE_CHECKING:
    from termapy.plugins import KvRow, PluginContext


_ACTIVE_PROFILE_NS = "active_profile"

# Default timeout for a device-fetch profile load.  Long enough for a
# multi-KB JSON dump at 9600 baud on a slow device; short enough that
# a wrong cmd= name fails the call without an obviously stuck terminal.
_DEFAULT_FETCH_TIMEOUT_MS = 3000


# ── shared helpers ─────────────────────────────────────────────────────────


def _apply_profile(
    ctx: PluginContext,
    profile: dict,
    *,
    source_path: str = "",
    source_cmd: str = "",
    label: str,
) -> CmdResult:
    """Validate ``profile`` and install it in the ``active_profile`` namespace.

    Single code path used by load-from-file and load-from-device so the
    behavior after a successful parse is identical regardless of source.
    Wire-level settings live in cfg; the profile only declares the
    device's command catalog.
    """
    if not isinstance(profile, dict):
        return CmdResult.fail(msg="Profile must be a JSON/TOML object")

    result = validate_profile(profile)
    if not result.ok:
        ctx.io.output(
            f"  Profile has {len(result.errors)} schema error(s); refusing to load:",
            "red",
        )
        for error in result.errors:
            ctx.io.output(f"    - {error}", "yellow")
        return CmdResult.fail(msg=f"{len(result.errors)} validation error(s)")
    # Warnings never block a load: they flag unknown fields and
    # non-canonical values that degrade per the compatibility policy.
    if result.warnings:
        ctx.io.output(f"  {len(result.warnings)} compatibility warning(s):", "yellow")
        for w in result.warnings:
            ctx.io.output(f"    - {w}", "yellow")

    ns = ctx.ns(_ACTIVE_PROFILE_NS)
    ns.clear()
    ns.update(profile)
    # Track which source path or cmd produced the active profile so a
    # bare /profile.load can reload from the same place.  Exactly one
    # is set at a time.
    if source_path:
        ns["__source_path"] = source_path
    if source_cmd:
        ns["__source_cmd"] = source_cmd

    n = len(profile.get("commands", {}))
    rev = profile.get("profile_revision") or "(none)"
    ctx.io.result(f"Loaded {label}: {n} commands (rev {rev}).", "green")
    return CmdResult.ok(value=n)


def _about_a_profile(value: object) -> bool:
    """Whether a JSON value the device sent is a profile, or a JSON-RPC reply about one.

    A reply about one carries an object as its result, or an error.
    """
    if not isinstance(value, dict):
        return False
    return (
        "profile_version" in value
        or isinstance(value.get("result"), dict)
        or isinstance(value.get("error"), dict)
    )


def _read_profile_json(ctx: PluginContext, timeout_ms: int) -> dict | None:
    """Read serial data until a profile, or a reply about one, has arrived whole.

    Each JSON object is decoded as it completes, and the first that
    ``_about_a_profile`` takes is returned.  Any other object is passed
    over: the reply to an on-connect ``json on`` still in flight, an event.
    None when the timeout expires first.
    """
    decoder = json.JSONDecoder()
    buf = b""
    deadline = time.monotonic() + timeout_ms / 1000.0
    while time.monotonic() < deadline:
        remaining_ms = max(1, int((deadline - time.monotonic()) * 1000))
        chunk = ctx.serial.read_raw(timeout_ms=remaining_ms)
        if not chunk:
            break
        buf += chunk
        text = buf.decode(cfg_value(ctx.cfg, "encoding"), errors="replace")
        start = text.find("{")
        while start >= 0:
            try:
                value, end = decoder.raw_decode(text, start)
            except json.JSONDecodeError:
                break  # not whole yet: read more
            if _about_a_profile(value):
                return value
            start = text.find("{", end)
    return None


def _default_save_path(ctx: PluginContext) -> Path | None:
    """Return ``<cfg_dir>/<cfg_name>.profile.json`` or None if no cfg.

    Uses the config path attached to the plugin context so the default
    co-locates the saved profile with the cfg that drove the session.
    """
    cfg_path = getattr(ctx, "config_path", "") or ""
    if not cfg_path:
        return None
    return sidecar_path(cfg_path, PROFILE_SUFFIX)


# ── Handlers ─────────────────────────────────────────────────────────────────
# A handler's docstring is its developer help: /help.dev <command> prints it
# and developer /search indexes it, so keep it true (registry handler-docstring).


def _handler_validate(ctx: PluginContext, args: str) -> CmdResult:
    """Validate a profile file against the schema and report errors."""
    from termapy.config import cfg_relative_path

    # The file /profile.load would load: beside the cfg first, then the
    # CWD form, the .profile.json optional at both.
    path = cfg_relative_path(ctx.config_path, str(ctx.arg("path")), PROFILE_SUFFIX)
    if not path.exists():
        return CmdResult.fail(msg=f"Profile not found: {path}")
    try:
        profile = load_profile(path)
    except (OSError, ValueError) as e:
        return CmdResult.fail(msg=f"Parse error: {e}")
    result = validate_profile(profile)
    if result.warnings:
        ctx.io.output(f"  {len(result.warnings)} compatibility warning(s):", "yellow")
        for w in result.warnings:
            ctx.io.output(f"    - {w}", "yellow")
    if result.ok:
        n = len(profile.get("commands", {})) if isinstance(profile, dict) else 0
        ctx.io.result(f"Valid profile.  {n} commands.", "green")
        return CmdResult.ok(value=n)
    ctx.io.output(f"  Profile has {len(result.errors)} error(s):", "red")
    for error in result.errors:
        ctx.io.output(f"    - {error}", "yellow")
    return CmdResult.fail(msg=f"{len(result.errors)} validation error(s)")


def _handler_load(ctx: PluginContext, args: str) -> CmdResult:
    """Three-way dispatch on the args shape:

      /profile.load                     -> reload current source
      /profile.load <path>              -> load from file
      /profile.load cmd=<command>       -> fetch from device

    Optional kw on cmd= form: ``timeout=<duration>`` overrides the
    default 3 s fetch timeout (matches the duration-string format used
    by other timeout cfgs: ``500ms``, ``2s``, etc.).
    """
    args = args.strip()

    # No args -> reload current source (whichever was used last).
    if not args:
        ns = ctx.ns(_ACTIVE_PROFILE_NS)
        src_path = ns.get("__source_path", "")
        src_cmd = ns.get("__source_cmd", "")
        if src_path:
            return _load_from_file(ctx, src_path)
        if src_cmd:
            return _load_from_device(
                ctx,
                src_cmd,
                _DEFAULT_FETCH_TIMEOUT_MS,
            )
        return CmdResult.fail(
            msg=f"{STATE_MESSAGES['profile_loaded']}  Nothing to reload: pass a path or cmd=<command>.",
        )

    # cmd= form -> device fetch.  Anything containing = needs the
    # keyword parser; a bare path can't contain = legally.
    if "=" in args:
        try:
            kw = parse_keywords(args, {"cmd", "timeout"}, rest_keyword="cmd")
        except ValueError as e:
            return CmdResult.fail(msg=f"Usage error: {e}")
        cmd = (kw.get("cmd") or "").strip()
        if not cmd:
            raise UsageError("cmd= given without a command")
        timeout_ms = _DEFAULT_FETCH_TIMEOUT_MS
        timeout_arg = kw.get("timeout")
        if timeout_arg:
            try:
                timeout_ms = int(parse_duration(timeout_arg) * 1000)
            except ValueError as e:
                return CmdResult.fail(msg=f"Invalid timeout: {e}")
        return _load_from_device(ctx, cmd, timeout_ms)

    # Otherwise treat as a file path.
    return _load_from_file(ctx, args)


def _load_from_file(ctx: PluginContext, path_str: str) -> CmdResult:
    """Load a profile from disk and install it as the active profile."""
    # Reading an arbitrary path is a parse/existence oracle under MCP;
    # contain to the sandbox unless the operator opted out.
    ctx.fs.guard_external_path(path_str, "Profile path")
    # Beside the cfg first (a bare name loads the profile that lives with
    # this config), the CWD form otherwise -- same rule as /sym.load.  The
    # .profile.json is optional at both (registry ``file-name-default-ext``).
    from termapy.config import cfg_relative_path

    path = cfg_relative_path(ctx.config_path, path_str, PROFILE_SUFFIX)
    if not path.exists():
        # A relative name is measured from the config folder, which is
        # where to look; the guard above kept path_str in the sandbox.
        typed = Path(path_str)
        anchor = typed if typed.is_absolute() else Path(ctx.config_path).parent / typed
        hint = file_suggestion(anchor.parent, path_str, PROFILE_SUFFIX)
        return CmdResult.fail(msg=f"Profile not found: {path}{hint}")
    try:
        profile = load_profile(path)
    except (OSError, ValueError) as e:
        return CmdResult.fail(msg=f"Parse error: {e}")
    return _apply_profile(
        ctx,
        profile,
        source_path=str(path.resolve()),
        label=path.name,
    )


def _load_from_device(
    ctx: PluginContext,
    cmd: str,
    timeout_ms: int,
) -> CmdResult:
    """Send ``cmd`` to the device, read JSON back, install as profile."""
    if not ctx.serial.is_connected():
        return CmdResult.fail(msg=STATE_MESSAGES["serial_connected"])

    with ctx.serial.io():
        ctx.serial.drain()
        ctx.serial.send(cmd)
        data = _read_profile_json(ctx, timeout_ms)

    if data is None:
        return CmdResult.fail(
            msg=(f"No valid JSON received from {cmd!r} within {timeout_ms / 1000:.1f}s."),
        )
    if "profile_version" not in data:
        # A device in JSON framing answers with a JSON-RPC response around the
        # profile (termapy's board monitor does), or with the reason it has none.
        error = data.get("error")
        if isinstance(error, dict):
            return CmdResult.fail(msg=f"Device error: {error.get('message', '')}")
        if isinstance(data.get("result"), dict):
            data = data["result"]
    return _apply_profile(
        ctx,
        data,
        source_cmd=cmd,
        label=f"device:{cmd}",
    )


def _handler_save(ctx: PluginContext, args: str) -> CmdResult:
    """Write the active profile to a file.

    Default path: ``<cfg_dir>/<cfg_stem>.profile.json``: every frontend
    loads it at connect when ``profile_path`` names it, and MCP by
    convention when ``profile_path`` is empty.

    Warns if every command in the active profile has ``enabled: false``
    (typical for a freshly-fetched device dump before the engineer has
    audited each entry) -- saving is fine, but it's a useful nudge
    that the audit is pending.
    """
    # needs=profile_loaded: the gate answered a missing profile already.
    ns = ctx.ns(_ACTIVE_PROFILE_NS)
    args = args.strip()
    if args:
        # Contain to the config sandbox under MCP; the default path below
        # (co-located with the cfg) is always in-sandbox.
        ctx.fs.guard_external_path(args, "Save path")
        path = Path(args)
    else:
        default = _default_save_path(ctx)
        if default is None:
            raise UsageError("No config loaded; can't derive a default path")
        path = default
    ctx.fs.guard_file_write(path)

    # Strip internal __source_* fields before writing.  They're
    # runtime hints, not part of the profile contract.
    out = {k: v for k, v in ns.items() if not k.startswith("__")}

    try:
        save_profile(out, path)
    except (OSError, ValueError) as e:
        return CmdResult.fail(msg=f"Write error: {e}")

    commands = out.get("commands") or {}
    all_disabled = bool(commands) and all(
        isinstance(spec, dict) and spec.get("enabled") is False for spec in commands.values()
    )
    n = len(commands)
    ctx.io.result(f"Wrote {path.name}: {n} commands.", "green")
    if all_disabled:
        ctx.io.output(
            "  note: every command has enabled=false; nothing will "
            "dispatch via the profile until you audit each entry.",
            "yellow",
        )
    return CmdResult.ok(value=n)


def _handler_unload(ctx: PluginContext, args: str) -> CmdResult:
    """Clear the active profile, leaving the session unattached."""
    ns = ctx.ns(_ACTIVE_PROFILE_NS)
    if not ns:
        ctx.io.result(STATE_MESSAGES["profile_loaded"], "yellow")
        return CmdResult.ok(value=0)
    n = len(ns.get("commands") or {})
    ns.clear()
    ctx.io.result(f"Unloaded profile ({n} commands).", "green")
    return CmdResult.ok(value=n)


def _handler_info(ctx: PluginContext, args: str) -> CmdResult:
    """Show metadata of the active profile.

    A record answer (registry ``record-one-format``): the metadata is
    ``data``, with ``loaded`` True, ``device`` a dict or None and
    ``commands`` the count.  With no profile the data is
    ``{"loaded": False}`` beside the one-line answer, so an agent reads the
    state rather than the prose.
    """
    ns = ctx.ns(_ACTIVE_PROFILE_NS)
    if not ns:
        ctx.io.result(
            f"{STATE_MESSAGES['profile_loaded']}  {ctx.prefix}profile.load <path> to load one.",
            "yellow",
        )
        return CmdResult.ok(value=None, data={"loaded": False})

    source_path = ns.get("__source_path", "")
    source_cmd = ns.get("__source_cmd", "")
    source_display: str
    if source_path:
        source_display = source_path
    elif source_cmd:
        source_display = f"device:{source_cmd}"
    else:
        source_display = "(in-memory)"

    device = ns.get("device") or {}
    cmd_count = len(ns.get("commands") or {})
    data = {
        "loaded": True,
        "source": source_display,
        "profile_version": ns.get("profile_version"),
        "profile_revision": ns.get("profile_revision"),
        "profile_date": ns.get("profile_date"),
        "device": device if isinstance(device, dict) and device else None,
        "commands": cmd_count,
    }
    rows: list[KvRow | None] = [
        ("source", source_display),
        ("profile_version", str(ns.get("profile_version", "(none)"))),
        ("profile_revision", str(ns.get("profile_revision", "(none)"))),
        ("profile_date", str(ns.get("profile_date", "(none)"))),
    ]
    if data["device"]:
        rows.append(("device.name", str(device.get("name", ""))))
        if device.get("vendor"):
            rows.append(("device.vendor", str(device["vendor"])))
        if device.get("startup_banner"):
            rows.append(("device.startup_banner", str(device["startup_banner"])))
    rows.append(("commands", str(cmd_count)))
    return CmdResult.record(data, rows, value=cmd_count)


# ── COMMAND (must be at end of file) ──────────────────────────────────────────
COMMAND = Command(
    group="devices",
    name="profile",
    help="Device profile commands (MCP profile schema, validator, loader).",
    intro=(
        "A device profile describes a serial device's commands as data: typed args, "
        "help text, response shapes and error patterns. An MCP agent calls them by "
        "name."
    ),
    long_help=(
        "Wire-level settings (baud, line endings, encoding, "
        "ndjson) live in the cfg file; the profile describes the device "
        "side only.  Profiles are the input the MCP server consumes to "
        "bridge LLMs to serial devices.  See "
        "help/authoring-profiles.md for the spec."
    ),
    handler=None,
    sub_commands={
        "validate": Command(
            help="Validate an MCP device profile (.json or .toml).",
            long_help=(
                "Schema-validate a profile against profile.schema.json. "
                "Prints OK + command count on success, or line-numbered "
                "errors on failure.  Equivalent to 'termapy "
                "--validate-profile <path>' from the shell."
            ),
            handler=_handler_validate,
            params=[
                ParamSpec(
                    "path",
                    "path",
                    positional=True,
                    rest=True,
                    required=True,
                    help="profile file to validate (.json or .toml)",
                ),
            ],
        ),
        # NOT migrated to declarative params, deliberately (see
        # docs/history/param-spec-implementation.md, Phase 3 note): /profile.load is a
        # three-way shape dispatch (empty=reload / bare-path=file /
        # cmd==device) and its "{path|cmd=<command>}" synopsis expresses a
        # mutual exclusion the synthesized synopsis can't -- params would parse
        # it but document it as independent optionals and shift edge
        # disambiguation.  Hand-rolled parsing stays; this is the escape hatch.
        "load": Command(
            args="{path|cmd=<command>}",
            help=(
                "Load a device profile.  Path = file; cmd=<command> "
                "fetches from the device; no args = reload current source."
            ),
            long_help=(
                "Three forms:\n"
                "\n"
                "  {prefix}profile.load <path>            -- load from file\n"
                "  {prefix}profile.load cmd=<command>     -- fetch from device\n"
                "  {prefix}profile.load                   -- reload current source\n"
                "\n"
                "The cmd= form sends <command> to the connected device, "
                "reads a v2 profile JSON response, and installs it as the "
                "active profile.  Optional 'timeout=<duration>' overrides "
                "the default 3 s fetch timeout (e.g. timeout=500ms, "
                "timeout=10s).  Validates against the schema before "
                "installing; refuses to load on errors."
            ),
            handler=_handler_load,
            uses_port=True,  # cmd= loads from the device; a path does not
            cfg={"encoding": "decodes the profile a cmd= fetches"},
        ),
        "save": Command(
            args="{path}",
            help=(
                "Write the active profile to a file (default: <cfg_dir>/<cfg_stem>.profile.json)."
            ),
            long_help=(
                "Saves the active profile dict to disk. Every frontend loads "
                "it at connect when the config's profile_path names it; with "
                "profile_path empty, MCP loads <cfg_stem>.profile.json beside "
                "the config by convention and the TUI and CLI load nothing.\n"
                "\n"
                "Default path is <cfg_dir>/<cfg_stem>.profile.json, beside "
                "the cfg that drove the session.\n"
                "\n"
                "Warns if every command in the profile has enabled=false "
                "(typical for a freshly-fetched device dump before audit) "
                "-- saving is fine, just a nudge that audit is pending."
            ),
            handler=_handler_save,
            needs=CapabilitySet(profile_loaded=True, edit_files=True),
        ),
        "unload": Command(
            help="Clear the active profile.",
            long_help=(
                "Empties the active_profile namespace.  The session "
                "remains connected; subsequent bare commands fall "
                "through to {prefix}term.send (literal-bytes path, no "
                "profile-aware dispatch)."
            ),
            handler=_handler_unload,
        ),
        "info": Command(
            help="Print metadata of the active profile.",
            handler=_handler_info,
            shows=True,
            state=True,
        ),
    },
)
