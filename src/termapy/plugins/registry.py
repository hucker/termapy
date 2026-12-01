"""The engine's registrations as one value, replaced whole and never edited (registry ``registry-published-whole``).

Commands, input transforms, directives, lifecycle hooks and folder-loaded
converters are read on every thread: dispatch on a worker, completion, the
palette and link hovers on the UI thread.  A config switch rebuilds them on
a worker.  Edited in place, a reader could see the rebuild half done, or
fail iterating a dict that changed size, so a change is built as a
:class:`RegistryDraft` by the one thread making it and published as a new
:class:`Registry` with a single assignment.  A reader that holds a registry
keeps a consistent one, and its entries are frozen (``PluginInfo``).

A plugin context lives across config switches, so it holds the live views
(:class:`LiveMapping`, :class:`LiveSequence`): each read goes to the
registry published at that moment, and nothing can write through them.
"""

from __future__ import annotations

from collections.abc import Callable, ItemsView, Iterator, KeysView, Mapping, Sequence, ValuesView
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, TypeVar, overload

from termapy.plugins.command import DirectiveInfo, LifecycleHook, PluginInfo, TransformInfo

if TYPE_CHECKING:
    from termapy.converters import ConverterSpec

V = TypeVar("V")
T = TypeVar("T")


@dataclass(frozen=True)
class Registry:
    """Everything registered, published whole: a reader sees one registry, never part of two.

    Attributes:
        commands: Every command by its dotted name.
        transforms: Input transforms, in load order.
        directives: Pre-dispatch directives, in load order.
        lifecycle_hooks: Lifecycle hooks, in load order.
        converters: Folder-loaded converters of every kind, in load order;
            the built-in ones live in their own registries.
    """

    commands: Mapping[str, PluginInfo] = field(default_factory=lambda: MappingProxyType({}))
    transforms: tuple[TransformInfo, ...] = ()
    directives: tuple[DirectiveInfo, ...] = ()
    lifecycle_hooks: tuple[LifecycleHook, ...] = ()
    converters: tuple[ConverterSpec, ...] = ()

    def repl_transforms(self) -> tuple[Callable, ...]:
        """The transforms applied to a REPL line, in load order."""
        return tuple(info.repl for info in self.transforms if info.repl)

    def serial_transforms(self) -> tuple[Callable, ...]:
        """The transforms applied to a line sent to the device, in load order."""
        return tuple(info.serial for info in self.transforms if info.serial)

    def draft(self) -> RegistryDraft:
        """A mutable copy to build the next registry from."""
        return RegistryDraft(self)


class RegistryDraft:
    """The next registry while it is built, private to the one thread building it.

    ``freeze`` copies what it holds, so a draft used after freezing changes
    nothing published.
    """

    def __init__(self, base: Registry) -> None:
        self.commands: dict[str, PluginInfo] = dict(base.commands)
        self.transforms: list[TransformInfo] = list(base.transforms)
        self.directives: list[DirectiveInfo] = list(base.directives)
        self.lifecycle_hooks: list[LifecycleHook] = list(base.lifecycle_hooks)
        self.converters: list[ConverterSpec] = list(base.converters)

    def add_converter(self, spec: ConverterSpec) -> None:
        """Add a converter, replacing one of the same ``(kind, format)``: the later layer wins."""
        self.converters = [
            existing
            for existing in self.converters
            if (existing.kind, existing.format) != (spec.kind, spec.format)
        ]
        self.converters.append(spec)

    def keep_sources(self, sources: frozenset[str]) -> None:
        """Drop every registration whose source is not one of ``sources``."""
        self.commands = {
            name: info for name, info in self.commands.items() if info.source in sources
        }
        self.transforms = [info for info in self.transforms if info.source in sources]
        self.directives = [info for info in self.directives if info.source in sources]
        self.lifecycle_hooks = [hook for hook in self.lifecycle_hooks if hook.source in sources]
        self.converters = [spec for spec in self.converters if spec.source in sources]

    def freeze(self) -> Registry:
        """The registry this draft describes, sharing nothing the draft can change."""
        return Registry(
            commands=MappingProxyType(dict(self.commands)),
            transforms=tuple(self.transforms),
            directives=tuple(self.directives),
            lifecycle_hooks=tuple(self.lifecycle_hooks),
            converters=tuple(self.converters),
        )


class LiveMapping(Mapping[str, V]):
    """A read-only mapping that reads the latest published one on every call.

    Iterate it with ``items()``, ``keys()`` or ``values()``: each is a view
    of one published mapping, so a swap during the loop cannot change what
    it sees.  A name taken from one call and looked up in another may have
    gone meanwhile.
    """

    def __init__(self, current: Callable[[], Mapping[str, V]]) -> None:
        self._current = current

    def __getitem__(self, key: str) -> V:
        return self._current()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._current())

    def __len__(self) -> int:
        return len(self._current())

    def __contains__(self, key: object) -> bool:
        return key in self._current()

    def items(self) -> ItemsView[str, V]:
        """The latest mapping's items, fixed for the life of the view."""
        return self._current().items()

    def keys(self) -> KeysView[str]:
        """The latest mapping's keys, fixed for the life of the view."""
        return self._current().keys()

    def values(self) -> ValuesView[V]:
        """The latest mapping's values, fixed for the life of the view."""
        return self._current().values()

    def __repr__(self) -> str:
        return f"LiveMapping({dict(self._current())!r})"


class LiveSequence(Sequence[T]):
    """A read-only sequence that reads the latest published tuple on every call."""

    def __init__(self, current: Callable[[], Sequence[T]]) -> None:
        self._current = current

    @overload
    def __getitem__(self, index: int) -> T: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[T]: ...

    def __getitem__(self, index: int | slice) -> T | Sequence[T]:
        return self._current()[index]

    def __iter__(self) -> Iterator[T]:
        return iter(self._current())

    def __len__(self) -> int:
        return len(self._current())

    def __repr__(self) -> str:
        return f"LiveSequence({list(self._current())!r})"
