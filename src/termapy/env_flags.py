"""Security-policy env-var gates, read once at process start.

The policy settings live outside the cfg file because the cfg is exactly
what the policy needs to defend against -- a hostile cfg cannot flip
its own gates if the gates live in the process environment.  This
mirrors npm's ``--ignore-scripts`` / ``NPM_CONFIG_IGNORE_SCRIPTS``
shape and Python's own ``PYTHONNOUSERSITE``.

The settings:

- ``TERMAPY_TRUSTED_PLUGINS_ONLY``: when truthy, the plugin loader
  skips the two filesystem-discovery passes (global plugin folder and
  per-cfg plugin folder).  Built-in plugins -- which ship with the
  wheel in ``src/termapy/builtins/commands/`` -- always load
  regardless.  Trust boundary becomes "your Python site-packages,"
  identical to every other Python tool.

- ``TERMAPY_OS_CMD_ENABLED``: when truthy, the ``/os`` shell-escape
  built-in is enabled.  Was a cfg key (``os_cmd_enabled``) through
  v0.65; retired to env-var-only in v0.66 because cfg-level policy
  cannot defend against a cfg that simply flips its own flag.

- ``TERMAPY_MCP_ENV_ENABLED``: when truthy, process-environment access
  (``/env`` / ``/env.list`` and the ``$(env.NAME)`` transform) is
  allowed while running as an MCP server.  Default off: an MCP client
  is a remote/automated peer, and environment variables routinely hold
  secrets (API tokens, credentials), so a bare ``/env`` would dump them
  all in one call.  Interactive hosts (CLI/TUI) are the user's own
  shell and are never gated -- the gate applies only under ``--mcp``.
  Same env-var-not-cfg rationale as ``/os``: a hostile cfg must not be
  able to grant itself the read.

- ``TERMAPY_MCP_FS_UNCONFINED`` / ``TERMAPY_MCP_NET_EGRESS``: per-class
  opt-ins that lift parts of the MCP host sandbox (see the comment above
  them below).

- ``TERMAPY_MCP_HOST_INFO``: when truthy, an MCP server shows the machine
  beyond the allowed ports: ``/port.usb``, the programs holding a port,
  ``/log.fingerprint`` and ``/app.alive``.  Off, an agent sees the
  allowed devices only (decision 2026-11-12).

- ``TERMAPY_ALLOWED_PORTS``: the ports this process may open and list, one
  regex (``port_allow``).  Unset, a person's session allows every port and
  an MCP server none.  Not a boolean: a value that does not compile is the
  startup error.

- ``TERMAPY_WEB_FS_UNCONFINED``: when truthy, a ``--web`` session served to
  the network keeps host-wide file access.  Default off: served on a network
  address the browser is not the operator's desktop, so the session is
  confined to the config folder as an MCP server is (registry
  ``web-network-confined``); served on a loopback address it never applies.

- ``TERMAPY_WITHHOLD``: capability names this process's frontend does not
  get, separated by commas or spaces (``edit_files,device_writes`` lets a
  ``--web`` session drive the device without changing a file or the
  device).  It only takes away: no name grants anything (registry
  ``withhold-only-narrows``).  A name that is not a capability a frontend
  can lose is a startup error.

- ``TERMAPY_WEB_HOST``: not a policy a user sets; ``--web`` sets it to the
  address it listens on for the TUI it spawns, so that TUI knows whether its
  browser is on this machine (``web_served_locally``).

The policy settings are evaluated **once at
import time** and cached as module-level constants.  Plugin code
mutating ``os.environ`` at runtime cannot retroactively flip a decision
the loader already made -- the result has been captured in a local
Python variable.

Every variable here but the port list is a boolean a user typed, so it is read through
``scripting.parse_bool`` (registry ``bool-one-vocabulary``): any token of
the one vocabulary, case-insensitive.  Unset or blank is the declared
default -- off for a gate, "no override" for ``TERMAPY_GUI``.  A present
value outside the vocabulary is a startup error: the reader records it
and ``termapy`` refuses to start, naming the variable (see
``startup_error``), because the alternative is a typo that silently
means off.
"""

from __future__ import annotations

import functools
import os
from collections.abc import Mapping
from typing import TYPE_CHECKING

from termapy.port_allow import VARIABLE as ALLOWED_PORTS_VARIABLE, PortAllowlist, PortPolicy
from termapy.scripting import parse_bool

if TYPE_CHECKING:
    import ipaddress

# Errors found while reading the environment at import, one message per
# variable.  A reader never raises here: ``plugins.capabilities`` builds
# its tables at import, so a raise would surface as a traceback from a
# plain ``import termapy.cli``.  Instead the entry point asks
# ``startup_error()`` right after parsing its arguments and refuses to
# start, naming the variable.
STARTUP_ERRORS: list[str] = []


def _read_gate(
    name: str,
    *,
    environ: Mapping[str, str] | None = None,
    errors: list[str] | None = None,
) -> bool:
    """Read a policy gate: unset or blank is off; garbage fails closed and is recorded.

    ``environ`` and ``errors`` default to the process environment and
    ``STARTUP_ERRORS``; tests pass their own so the reader is exercised
    with explicit input rather than environment manipulation.
    """
    source = os.environ if environ is None else environ
    sink = STARTUP_ERRORS if errors is None else errors
    try:
        return parse_bool(source.get(name), default=False, what=name)
    except ValueError as e:
        sink.append(str(e))
        return False


def _read_override(
    name: str,
    *,
    environ: Mapping[str, str] | None = None,
    errors: list[str] | None = None,
) -> bool | None:
    """Read an override: unset or blank is no override (None); garbage is recorded and ignored."""
    source = os.environ if environ is None else environ
    sink = STARTUP_ERRORS if errors is None else errors
    try:
        return parse_bool(source.get(name), default=None, what=name)
    except ValueError as e:
        sink.append(str(e))
        return None


def _read_port_allowlist(
    name: str,
    *,
    environ: Mapping[str, str] | None = None,
    errors: list[str] | None = None,
) -> PortAllowlist | None:
    """Read the port list: unset or blank is no list; a bad regex is recorded and allows nothing.

    The entry point refuses to start on the recorded error; code that
    imports termapy without it gets a list that matches nothing, never
    every port (fail closed).
    """
    source = os.environ if environ is None else environ
    sink = STARTUP_ERRORS if errors is None else errors
    text = (source.get(name) or "").strip()
    if not text:
        return None
    try:
        return PortAllowlist.parse(text)
    except ValueError as e:
        sink.append(str(e))
        return PortAllowlist.matching_nothing(text)


def _read_names(name: str, *, environ: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """Read a list of names: separated by commas or spaces, case folded; unset or blank is none.

    Checked against the capabilities by ``withhold_error``, not here:
    ``plugins.capabilities`` reads this module while it builds its tables.
    """
    source = os.environ if environ is None else environ
    text = (source.get(name) or "").replace(",", " ")
    return tuple(dict.fromkeys(token.lower() for token in text.split()))


def withhold_error(names: tuple[str, ...]) -> str | None:
    """Why ``names`` is not a list ``TERMAPY_WITHHOLD`` may hold, or None.

    Each must be a capability a frontend's row can lose
    (``capabilities.ROW_CAPABILITIES``): a typo would otherwise leave the
    capability granted while the operator believes it withheld.

    Args:
        names: The names as read (``_read_names``).
    """
    if not names:
        return None
    from termapy.plugins.capabilities import ROW_CAPABILITIES

    unknown = [name for name in names if name not in ROW_CAPABILITIES]
    if not unknown:
        return None
    return (
        f"{WITHHOLD_VARIABLE}: unknown capability {', '.join(unknown)} "
        f"(one of: {', '.join(ROW_CAPABILITIES)})"
    )


def startup_error() -> str | None:
    """The first environment error, or None.  The entry point refuses to start on one."""
    if STARTUP_ERRORS:
        return STARTUP_ERRORS[0]
    return withhold_error(WITHHELD)


# Module-level constants, frozen at import time.  Re-evaluating these
# would defeat the design -- they are intentionally NOT functions.
TRUSTED_PLUGINS_ONLY: bool = _read_gate("TERMAPY_TRUSTED_PLUGINS_ONLY")
OS_CMD_ENABLED: bool = _read_gate("TERMAPY_OS_CMD_ENABLED")
MCP_ENV_ENABLED: bool = _read_gate("TERMAPY_MCP_ENV_ENABLED")

# Per-class opt-ins that lift the MCP host sandbox.  Default off: an MCP
# client is a remote/automated peer, so host access beyond the device is
# refused unless the operator opts in from the server's shell.  Each maps
# to one restrictive capability the MCP row grants only when set
# (``plugins.capabilities._build_environments``); interactive hosts (CLI/TUI)
# grant them unconditionally.  MCP_NET_EGRESS maps to no capability: the
# port policy reads it where a port opens (``port_policy``).
#   MCP_ENV_ENABLED   -> env_access (/env and $(env.NAME))
#   MCP_FS_UNCONFINED -> filesystem_unconfined (paths outside the cfg dir)
#   MCP_NET_EGRESS    -> the port policy (serial-over-URL socket://, rfc2217://)
#   MCP_HOST_INFO     -> host_info (the whole USB bus, port holders, fingerprint)
MCP_FS_UNCONFINED: bool = _read_gate("TERMAPY_MCP_FS_UNCONFINED")
MCP_NET_EGRESS: bool = _read_gate("TERMAPY_MCP_NET_EGRESS")
MCP_HOST_INFO: bool = _read_gate("TERMAPY_MCP_HOST_INFO")

# The same opt-in for a --web session served to the network, whose viewer is
# not at this desktop either: the WEB row grants filesystem_unconfined on a
# loopback address, and elsewhere only with this set (registry
# web-network-confined).
WEB_FS_UNCONFINED: bool = _read_gate("TERMAPY_WEB_FS_UNCONFINED")

# The operator's list of capabilities to take from this process's frontend
# (registry ``withhold-only-narrows``).  Frozen like the gates; a --web
# server's TUIs inherit it from the server's shell.
WITHHOLD_VARIABLE = "TERMAPY_WITHHOLD"
WITHHELD: tuple[str, ...] = _read_names(WITHHOLD_VARIABLE)

# Not a policy gate: the GUI-apps detection override (see
# ``plugins.capabilities.detect_gui_apps``).  Read here with the other
# environment booleans so a bad value is refused at startup instead of
# raising inside the capability tables that are built at import.  None
# means "no override, use the heuristic".
GUI_OVERRIDE: bool | None = _read_override("TERMAPY_GUI")

# The operator's port list (registry ``port-policy-at-opener``).  Read here,
# frozen like the gates, so nothing a session runs can widen it: ``/env.set``
# writes its own snapshot, never ``os.environ``, and this is never re-read.
ALLOWED_PORTS: PortAllowlist | None = _read_port_allowlist(ALLOWED_PORTS_VARIABLE)


# The address --web listens on, handed to the TUI it spawns (not a policy a
# user sets).  On a loopback address the browser is on this machine, so the
# desktop the TUI runs on is the viewer's and the GUI detection applies;
# anywhere else only an explicit TERMAPY_GUI says the viewer sits here.
WEB_HOST_VARIABLE = "TERMAPY_WEB_HOST"


def _address(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """``text`` as an IP address, brackets and a zone dropped, an IPv4-mapped one as IPv4; None for a name."""
    import ipaddress  # here, not at the top: a print-and-exit flag never asks

    try:
        address = ipaddress.ip_address(text.strip("[]").partition("%")[0])
    except ValueError:
        return None
    mapped = getattr(address, "ipv4_mapped", None)
    return mapped or address


@functools.lru_cache(maxsize=32)
def _resolves_to_loopback(name: str) -> bool:
    """Whether every address ``name`` resolves to is loopback; False when it does not resolve."""
    import socket

    try:
        infos = socket.getaddrinfo(name, None)
    except OSError:
        return False
    addresses = [_address(str(info[4][0])) for info in infos]
    return bool(addresses) and all(
        address is not None and address.is_loopback for address in addresses
    )


def is_loopback_host(host: str) -> bool:
    """Whether ``host`` names only this machine: ``localhost`` in any case, any ``127.x.x.x`` or ``::1``, or a name whose every address is one.

    The one reader of "loopback" (review 2026-11-26, N10): the ``--serve``
    and ``--web`` banners' network warning, ``--web``'s file confinement and
    its GUI detection (``web_served_locally``).  A name that does not resolve
    is not loopback, the safe side: a ``--web`` session on it is confined.
    A name is resolved once per process.
    """
    folded = host.casefold()
    if folded == "localhost":
        return True
    address = _address(folded)
    if address is not None:
        return address.is_loopback
    return _resolves_to_loopback(folded)


def is_unspecified_address(host: str) -> bool:
    """Whether ``host`` is the wildcard address in any spelling: ``0.0.0.0``, ``::``, ``::0``, ``0000::``, ``::ffff:0.0.0.0``.

    A listener on one listens everywhere and gives a client no address to
    name, so ``--listen`` and ``--web`` refuse it (review 2026-11-26, N9).
    A name is not one; ``port_server`` checks what a name resolves to.
    """
    address = _address(host)
    return address is not None and address.is_unspecified


def web_served_locally() -> bool | None:
    """Whether a ``--web`` session's browser is on this machine; None when not served by ``--web``.

    Read at each use, not frozen: the server sets the variable in its own
    process before printing its banner and spawning the TUI.
    """
    host = os.environ.get(WEB_HOST_VARIABLE)
    return None if host is None else is_loopback_host(host)


# Runtime marker (NOT a frozen policy constant): set once by the MCP
# server entry point so code with no PluginContext -- the port policy, read
# where a port opens or the USB tree is listed -- can tell it is running
# under --mcp.  Code that has a ctx reads ``ctx.capabilities`` instead (the
# MCP row, decision 2026-12-05); this exists for the paths that can't.  Left
# False for CLI/TUI/tests, so they are never gated.
_under_mcp: bool = False


def mark_under_mcp() -> None:
    """Record that this process is serving MCP.  Called once at startup.

    Idempotent.  Deliberately a one-way latch: nothing clears it, because
    a process that has begun speaking the MCP wire protocol never becomes
    an interactive session.
    """
    global _under_mcp
    _under_mcp = True


def port_policy() -> PortPolicy:
    """The ports this process may open and list, from the frozen list and the MCP marker.

    Read at each use rather than frozen, because the marker is set after
    import; it only ever narrows (an MCP server with no list allows no port).
    """
    return PortPolicy(
        allowlist=ALLOWED_PORTS,
        under_mcp=_under_mcp,
        network_egress=MCP_NET_EGRESS,
        host_info=MCP_HOST_INFO,
    )


__all__ = [
    "TRUSTED_PLUGINS_ONLY",
    "OS_CMD_ENABLED",
    "MCP_ENV_ENABLED",
    "MCP_FS_UNCONFINED",
    "MCP_NET_EGRESS",
    "MCP_HOST_INFO",
    "WEB_FS_UNCONFINED",
    "GUI_OVERRIDE",
    "ALLOWED_PORTS",
    "WEB_HOST_VARIABLE",
    "is_loopback_host",
    "is_unspecified_address",
    "web_served_locally",
    "port_policy",
    "STARTUP_ERRORS",
    "startup_error",
    "WITHHOLD_VARIABLE",
    "WITHHELD",
    "withhold_error",
    "mark_under_mcp",
]
