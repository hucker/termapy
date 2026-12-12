"""PluginContext: the one object every plugin handler receives.

A stable facade over the engine, the port, the config's folders and the
frontend.  It holds a few plain fields and five handles
(:mod:`termapy.plugins.handles`), and writing-plugins.md is its reference.

A member a plugin may use has a plain name, and some plugin calls it or the
guide explains it; what only the engine and the frontends use starts with an
underscore (registry ``context-surface-used``).

The output-level vocabulary (``OUTPUT_LEVELS``, ``LEVEL_FLAGS``,
``parse_output_level``, ``format_kv_lines``) lives in
:mod:`termapy.plugins.output_levels` so both this module and
:class:`IOHandle` can reach it without circular imports.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from termapy.defaults import cmd_prefix
from termapy.plugins.capabilities import CapabilitySet
from termapy.plugins.handles.fs import FilesystemHandle
from termapy.plugins.handles.internal import InternalHandle
from termapy.plugins.handles.io import IOHandle
from termapy.plugins.handles.serial import SerialHandle
from termapy.plugins.handles.ui import UIHandle
from termapy.plugins.output_levels import (
    DEFAULT_OUTPUT_LEVEL,
)


@dataclass
class PluginContext:
    """Stable API for plugin interaction with the terminal.

    Every plugin handler receives a PluginContext as its first argument.

    Base fields:

      - ``cfg``           -- read-only config dict
      - ``config_path``   -- path to the current config file
      - ``capabilities``  -- ``CapabilitySet`` advertised by the host
      - ``environment``   -- which frontend this is (``TUI``, ``CLI``, ...)

    Handles, each a focused namespace:

      - ``io``        -- result/output/status, their markup and pieces twins, log, clear_screen
      - ``serial``    -- connect/send/write/read_raw/drain/io()/rx_observer/tx_observer/...
      - ``fs``        -- folder(name)/resolve/open_file/reveal_file/guard_*
      - ``ui``        -- confirm/export_screenshot/get_screen_text/exit_app/switch_ui
      - ``internal``  -- the engine and host services, for any plugin

    Methods on the base context (universal, not domain-specific):

      - ``dispatch(cmd)``         -- run a line as typed; pass
        ``report=False`` when returning its result as your own answer,
        so a failure prints once (registry ``failure-reported-once``)
      - ``wait_for_match(...)``   -- block until a line matches (capability-gated)
      - ``is_oneshot()``          -- True if running --run / --exec
      - ``ns(name)``              -- session-scoped namespace dict
      - ``arg(name)``             -- a declared parameter's value
      - ``flag(name)``            -- whether a declared flag was given
      - ``prefix``                -- property; active REPL command prefix (from cfg)
      - ``output_level``          -- property; current verbose/quiet/silent dial

    See the docstring on each handle module
    (``termapy.plugins.handles.{io,serial,fs,ui,internal}``) for the
    full method reference of that domain.
    """

    cfg: MappingProxyType | dict = field(default_factory=dict)
    config_path: str = ""

    # ── Capability-domain handles ────────────────────────────────────
    # Each handle is a self-contained dataclass with its own callable
    # fields.  Hosts construct PluginContext with handle objects whose
    # callables are wired to the host's implementation.  Plugins
    # invoke them via ``ctx.<handle>.<method>(...)``.
    io: IOHandle = field(default_factory=IOHandle)
    serial: SerialHandle = field(default_factory=SerialHandle)
    fs: FilesystemHandle = field(default_factory=FilesystemHandle)
    ui: UIHandle = field(default_factory=UIHandle)
    internal: InternalHandle = field(default_factory=InternalHandle)

    # ── Universal callbacks / methods stored as fields ───────────────
    # These don't fit any single domain handle (dispatch routes to all
    # commands; wait_for_match is script-runner only; is_oneshot is a
    # property of the invocation environment).
    dispatch: Callable = lambda cmd, report=True: None
    wait_for_match: Callable = lambda predicate, timeout=5.0: None
    is_oneshot: Callable = lambda: False

    # ── Capabilities ────────────────────────────────────────────────
    # Dispatch compares a command's declared ``needs`` against this set
    # before calling the handler and fails with a clear message if
    # anything is missing.  Each environment publishes its own when
    # constructing the context.
    capabilities: CapabilitySet = field(default_factory=CapabilitySet)

    # ── Environment identity ─────────────────────────────────────────
    # Which ENVIRONMENTS column this session is: "TUI", "WEB", "CLI" or
    # "MCP" (the keys of plugins.capabilities.ENVIRONMENTS).  Stamped by each
    # host right beside its ``ctx.capabilities`` assignment; /help's
    # AVAILABLE matrix marks the column "(current)".  Empty on a bare
    # test fake -> no marker, nothing breaks.
    environment: str = ""

    # ── Engine state (not part of the plugin-author API) ─────────────
    # True when the consumer of this dispatch wants machine-readable
    # structure (``CmdResult.data``) rather than rendered prose: the MCP
    # host sets it for every call; the universal ``--json`` flag sets it
    # for one dispatch (any frontend).  Read by dispatch alone (registry
    # plugins-never-read-wants-data): a handler returns a view
    # (``CmdResult.table`` / ``.record``) and dispatch prints it for a
    # person or hands ``data`` on, so neither audience pays for the
    # other's rendering.  A handler's plain ``ctx.io`` lines reach a
    # structured consumer via ``output_lines``, as progress should.
    _wants_data: bool = False
    # Per-dispatch flag set populated by ReplEngine.dispatch; read via
    # ``ctx.flag()``.
    _active_flags: set[str] = field(default_factory=set)
    # Per-dispatch coerced parameter values (Command.params); read via
    # ``ctx.arg()``.  Save/restored (not cleared) around the handler so a
    # nested ``ctx.dispatch()`` doesn't strand the outer command's params.
    _bound_params: dict[str, Any] = field(default_factory=dict)
    # Per-call output-level override; cleared after dispatch.
    _call_level: str | None = None
    # Namespace registry for session-scoped state.
    _namespaces: dict[str, dict] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Wire what the handles read from the context, live.

        Each is a callable, never a copy: a host that assigns
        ``ctx.capabilities`` or ``ctx.config_path`` after building the
        context has told every handle, with nothing to push.

          - ``IOHandle`` reads the output level, which respects the
            per-call ``_call_level`` override.
          - ``SerialHandle.send`` reads the line ending, the encoding and
            the transmit delays from the config.
          - ``FilesystemHandle`` reads the config's path, so every folder
            follows a config switch.
          - ``fs``, ``ui`` and ``internal`` gate on the ``CapabilitySet``
            the dispatcher checks.
        """
        self.io._output_level = lambda: self.output_level
        self.serial._cfg = lambda: self.cfg
        self.fs._config_path = lambda: self.config_path
        self.fs._capabilities = lambda: self.capabilities
        self.ui._capabilities = lambda: self.capabilities
        self.internal._capabilities = lambda: self.capabilities

    # -- Namespaces ------------------------------------------------------------

    def ns(self, name: str) -> dict:
        """Return a session-scoped namespace dict, creating it on first access.

        Namespaces are uniform mutable ``dict`` s keyed by name.  They live for
        the lifetime of the ``PluginContext`` (one app session) and are the
        supported way for both built-in and third-party plugins to keep
        per-session state.  Prefer this over monkey-patching ``ctx`` or using
        module-level globals.

        Namespaces are not isolated -- any caller can read or write any
        namespace by name.  The naming convention is collision avoidance, not
        access control.  Plugins that publish state for other plugins to read
        should document their key schema.

        The ``flags`` namespace is engine-reserved for toggles like ``echo``,
        ``hex``, and the ``output_level`` dial.  Third-party plugins
        should use their own namespace name (conventionally the plugin name).

        Example::

            def _handler(ctx, args):
                store = ctx.ns("myplugin")
                store["requests_sent"] = store.get("requests_sent", 0) + 1
                ctx.io.result(f"sent {store['requests_sent']} requests")

        Args:
            name: Namespace identifier.  Created empty on first access.

        Returns:
            The namespace dict.  Mutations persist for the life of the
            ``PluginContext``.  Successive calls with the same name return
            the same dict.
        """
        # One step, so two threads asking for a new namespace at once get the
        # same dict: a check and then a store could hand each its own.
        return self._namespaces.setdefault(name, {})

    def _reset_namespaces(self) -> None:
        """Empty every namespace: what a config load starts from.

        In place, because a plugin may keep the dict ``ns`` handed it, and
        that reference has to stay the session's namespace after the load.
        Through a copy of the table, since another thread may make a new
        namespace meanwhile.
        """
        for namespace in self._namespaces.copy().values():
            namespace.clear()

    def flag(self, name: str) -> bool:
        """Return True if the given flag was passed on the invoking command.

        Handlers declare flags on their ``Command(flags={...})`` dict; the
        dispatcher strips them from the args string and records them
        before calling the handler. Aliases resolve to the canonical name, so ``ctx.flag("--table")`` is true whether
        the user typed ``-t`` or ``--table``.

        Args:
            name: Canonical flag name including the leading dashes
                (e.g. ``"--table"``).

        Returns:
            True if the flag was present on the invocation.
        """
        return name in self._active_flags

    def arg(self, name: str, default: Any = None) -> Any:
        """Return the parsed value of a declared parameter for this dispatch.

        Handlers declare parameters on ``Command(params=[...])``; the
        dispatcher parses, coerces, and validates them (failing before the
        handler runs) and records the coerced values here.  A declared
        parameter is always present after a successful dispatch -- absent
        optionals hold their ``default`` -- so the ``default`` argument only
        matters when reading a name the command didn't declare.

        Args:
            name: The declared parameter name (lowercase).
            default: Returned if ``name`` was not a declared parameter.

        Returns:
            The coerced value (e.g. float seconds for a ``duration`` param,
            the canonical string for an ``enum``).
        """
        return self._bound_params.get(name, default)

    # -- Prefix ---------------------------------------------------------------

    @property
    def prefix(self) -> str:
        """The active REPL command prefix (e.g. ``/``).

        Derived live from ``ctx.cfg`` so a runtime ``cmd_prefix`` change is
        reflected immediately -- handlers building usage strings should read
        this rather than hard-coding ``/``.
        """
        return cmd_prefix(self.cfg)

    # -- Output level ---------------------------------------------------------

    @property
    def output_level(self) -> str:
        """Active output level, honoring any per-call override.

        Falls back to the global level in ``ctx.ns("flags")`` and finally
        to ``DEFAULT_OUTPUT_LEVEL`` -- never raises on a missing key.

        Plugins read this when they need to know the current verbosity.
        Most plugins should not -- the IOHandle's ``result()`` /
        ``output()`` / ``status()`` methods route through it
        automatically.
        """
        if self._call_level is not None:
            return self._call_level
        return self.ns("flags").get("output_level", DEFAULT_OUTPUT_LEVEL)
