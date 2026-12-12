"""The handles a PluginContext carries: io, serial, fs, ui and internal.

Four modules own a capability-domain handle -- ``ctx.io``,
``ctx.serial``, ``ctx.fs``, ``ctx.ui`` -- each a focused public
namespace.  The fifth, ``ctx.internal`` (:class:`InternalHandle`), is
deliberately not a domain: it holds the engine and host services, for any
plugin.

Each handle is a dataclass of callables the host wires at construction,
plus methods built on them.  What a handle needs from the context (the
output level, the config, the capabilities) is a callable
``PluginContext.__post_init__`` wires, read when it is needed.

Capability gating happens at the handle-method level for restrictive
(default-False) capabilities only.  Baseline capabilities are
guaranteed by every shipped environment, so a runtime gate would
never fire and just adds noise.

See :class:`MissingCapability` in ``capabilities`` for the exception
that gated methods raise when their capability is absent.
"""

from termapy.plugins.handles.fs import FilesystemHandle
from termapy.plugins.handles.internal import InternalHandle
from termapy.plugins.handles.io import IOHandle
from termapy.plugins.handles.serial import SerialHandle
from termapy.plugins.handles.ui import UIHandle

__all__ = [
    "InternalHandle",
    "FilesystemHandle",
    "IOHandle",
    "SerialHandle",
    "UIHandle",
]
