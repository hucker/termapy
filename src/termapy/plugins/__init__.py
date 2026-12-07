"""Plugin system for termapy - discovery, loading, and context API.

Plugins are .py files that export a ``COMMAND`` instance describing the
command hierarchy::

    from termapy.plugins import Command

    def _handler(ctx, args):
        ctx.io.result("Hello from plugin!")

    COMMAND = Command(
        name="mycommand",
        args="{arg1}",
        help="What this command does.",
        handler=_handler,
    )

Subcommands are declared with ``sub_commands``::

    COMMAND = Command(
        name="tool",
        help="A tool with subcommands.",
        sub_commands={
            "run": Command(args="<file>", help="Run a file.", handler=_run),
            "status": Command(help="Show status.", handler=_status),
        },
    )

Users invoke subcommands with dot notation: ``/tool.run myfile``.

Input transforms are declared with ``TRANSFORM``::

    TRANSFORM = Transform(
        name="vars",
        help="Expand $variables in serial commands.",
        serial=expand_vars,
    )

A file may export both ``COMMAND`` and ``TRANSFORM``.

The PluginContext provides a stable API for plugins to interact with
the terminal, serial port, config, and filesystem without touching
Textual or serial internals.

Load order: built-ins -> global plugins -> per-config plugins.
Later plugins can override earlier ones by using the same name.

This package re-exports the public API so plugin authors can keep using
``from termapy.plugins import Command, CmdResult, PluginContext`` -- the
internals are split across :mod:`.context`, :mod:`.command`,
:mod:`.capabilities`, and :mod:`.loader` for navigability.
"""

from termapy.markup import escape_markup
from termapy.plugins.capabilities import (
    ENVIRONMENTS,
    REQUIREMENT_HINTS,
    CapabilitySet,
    MissingCapability,
    confined_text,
    detect_gui_apps,
    environment_capabilities,
    hints_lacking,
    provided_by,
    refusal_text,
    requires_text,
    state_message,
    unavailable_text,
)
from termapy.plugins.command import (
    GROUP_DEFAULT,
    GROUP_TERMINAL,
    LIFECYCLE_HOOK_NAMES,
    MATURITY_COLORS,
    MATURITY_LEVELS,
    MATURITY_MEANINGS,
    BoundaryException,
    CmdResult,
    Command,
    Directive,
    DirectiveInfo,
    DirectiveResult,
    LifecycleHook,
    LoadResult,
    LongHelp,
    ModuleLoad,
    PluginInfo,
    Transform,
    TransformInfo,
    UsageError,
    canonical_flags,
    cfg_users,
    format_usage,
    interpolate_help,
    resolve_long_help,
    synopsis_markup,
    synopsis_pieces,
    validate_group,
    validate_synopsis,
)
from termapy.plugins.context import (
    PluginConfig,
    PluginContext,
)
from termapy.plugins.handles import (
    FilesystemHandle,
    InternalHandle,
    IOHandle,
    SerialHandle,
    UIHandle,
)
from termapy.plugins.loader import (
    builtins_dir,
    load_plugins_from_dir,
)
from termapy.plugins.output_levels import (
    DEFAULT_OUTPUT_LEVEL,
    LEVEL_FLAGS,
    OUTPUT_LEVELS,
    format_kv_lines,
    parse_output_level,
)
from termapy.plugins.views import (
    Column,
    Item,
    KvRow,
    Link,
    Piece,
    PieceLine,
    RecordView,
    TableView,
    TextLine,
)

__all__ = [
    # Capabilities
    "CapabilitySet",
    "ENVIRONMENTS",
    "MissingCapability",
    "REQUIREMENT_HINTS",
    "confined_text",
    "detect_gui_apps",
    "environment_capabilities",
    "hints_lacking",
    "provided_by",
    "refusal_text",
    "requires_text",
    "state_message",
    "unavailable_text",
    # Command + return types + helpers
    "BoundaryException",
    "CmdResult",
    "Column",
    "Command",
    "Item",
    "KvRow",
    "Link",
    "Piece",
    "PieceLine",
    "RecordView",
    "TableView",
    "TextLine",
    "Directive",
    "DirectiveInfo",
    "DirectiveResult",
    "LIFECYCLE_HOOK_NAMES",
    "LifecycleHook",
    "LoadResult",
    "LongHelp",
    "ModuleLoad",
    "PluginInfo",
    "Transform",
    "TransformInfo",
    "UsageError",
    "canonical_flags",
    "cfg_users",
    "format_usage",
    "interpolate_help",
    "resolve_long_help",
    "synopsis_markup",
    "synopsis_pieces",
    "GROUP_DEFAULT",
    "GROUP_TERMINAL",
    "MATURITY_COLORS",
    "MATURITY_LEVELS",
    "MATURITY_MEANINGS",
    "validate_group",
    "validate_synopsis",
    # Context + config + output-level utilities
    "DEFAULT_OUTPUT_LEVEL",
    "LEVEL_FLAGS",
    "OUTPUT_LEVELS",
    "PluginConfig",
    "PluginContext",
    "escape_markup",
    "format_kv_lines",
    "parse_output_level",
    # Context handles (4 capability domains + the internal escape hatch)
    "InternalHandle",
    "FilesystemHandle",
    "IOHandle",
    "SerialHandle",
    "UIHandle",
    # Loader
    "builtins_dir",
    "load_plugins_from_dir",
]
