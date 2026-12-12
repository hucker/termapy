"""Tests for plugin loading, COMMAND dataclass, and PluginContext."""

from dataclasses import replace

import pytest

from termapy.plugins import (
    CapabilitySet,
    PluginConfig,
    PluginContext,
    load_plugins_from_dir,
)


class TestCapabilitySet:
    """Algebra tests for the capability declaration dataclass."""

    def test_attainable_grants_the_dynamic_fields_and_keeps_a_baseline_off(self):
        """attainable() adds config, port and block_until without re-granting a baseline the set turned off."""
        from termapy.plugins.capabilities import attainable

        # Act
        actual = attainable(CapabilitySet(serial_io=False))

        # Assert
        assert (actual.config_loaded, actual.serial_connected, actual.block_until) == (
            True,
            True,
            True,
        ), "every dynamic field is attainable"
        assert actual.serial_io is False, "a union would have turned the sandboxed baseline back on"

    def test_empty_satisfies_empty(self):
        """A command with no needs runs in any environment."""
        # Arrange
        needs = CapabilitySet()
        env = CapabilitySet()

        # Act
        actual = needs.satisfied_by(env)

        # Assert
        assert actual is True, "empty needs always satisfied"

    def test_needs_satisfied_when_env_provides(self):
        """Single need met by an env that provides it."""
        # Arrange
        needs = CapabilitySet(block_until=True)
        env = CapabilitySet(block_until=True, confirm_dialog=True)

        # Act
        actual = needs.satisfied_by(env)

        # Assert
        assert actual is True, "superset env satisfies needs"

    def test_needs_unsatisfied_when_env_missing_it(self):
        """Need unmet when env lacks the capability."""
        # Arrange
        needs = CapabilitySet(block_until=True)
        env = CapabilitySet(screen_capture=True)

        # Act
        actual = needs.satisfied_by(env)

        # Assert
        assert actual is False, "disjoint env does not satisfy"

    def test_missing_from_lists_unmet_fields(self):
        """missing_from reports field names in declaration order."""
        # Arrange - needs two things; env provides one of them
        needs = CapabilitySet(block_until=True, screen_capture=True)
        env = CapabilitySet(block_until=True)

        # Act
        actual = needs.missing_from(env)

        # Assert
        expected = ["screen_capture"]
        assert actual == expected, f"{actual} == {expected}"

    def test_missing_from_empty_when_fully_satisfied(self):
        """missing_from returns an empty list when all needs met."""
        # Arrange
        needs = CapabilitySet(block_until=True)
        env = CapabilitySet(block_until=True)

        # Act
        actual = needs.missing_from(env)

        # Assert
        expected = []
        assert actual == expected, f"{actual} == {expected}"

    def test_union_combines_both_sides(self):
        """union() produces a set containing every field set in either input."""
        # Arrange
        a = CapabilitySet(block_until=True)
        b = CapabilitySet(screen_capture=True)

        # Act
        actual = a.union(b)

        # Assert
        expected = CapabilitySet(block_until=True, screen_capture=True)
        assert actual == expected, f"{actual} == {expected}"

    def test_frozen_prevents_mutation(self):
        """CapabilitySet is immutable so environments can't mutate each other's caps."""
        # Arrange
        caps = CapabilitySet(block_until=True)

        # Act / Assert
        with pytest.raises(Exception):
            caps.block_until = False  # ty: ignore[invalid-assignment]

    def test_typo_raises_at_construction(self):
        """Typos in field names fail loudly at construction time."""
        # Act / Assert - a misspelled field is not silently ignored.
        with pytest.raises(TypeError):
            CapabilitySet(bloc_until=True)  # ty: ignore[unknown-argument]

    def test_baseline_defaults_true(self):
        """Baseline capabilities default True so every environment has them."""
        # Arrange
        caps = CapabilitySet()

        # Assert - the four baseline capabilities are on by default
        assert caps.terminal_output is True, "terminal_output baseline"
        assert caps.serial_io is True, "serial_io baseline"
        assert caps.dispatch is True, "dispatch baseline"
        assert caps.config_read is True, "config_read baseline"

    def test_restrictive_defaults_false(self):
        """Restrictive capabilities default False so commands opt in."""
        # Arrange
        caps = CapabilitySet()

        # Assert - restrictive fields are off by default
        assert caps.block_until is False, "block_until default off"
        assert caps.confirm_dialog is False, "confirm_dialog default off"
        assert caps.screen_capture is False, "screen_capture default off"
        assert caps.serial_connected is False, "serial_connected default off"

    def test_restricted_env_fails_baseline_command(self):
        """A restricted env that disables a baseline capability gates
        commands that rely on the default ``CapabilitySet()`` (baseline True).
        """
        # Arrange - a hypothetical sandbox with serial_io disabled.
        restricted = CapabilitySet(serial_io=False)
        # A command that implicitly needs serial_io (via the baseline
        # default True) doesn't declare it, but still has it True.
        default_needs = CapabilitySet()

        # Act
        missing = default_needs.missing_from(restricted)

        # Assert - serial_io surfaces as missing.
        assert "serial_io" in missing, "baseline gap detected"


@pytest.fixture
def plugin_dir(tmp_path):
    """Create a temp directory for plugin files."""
    return tmp_path / "plugins"


def _write_plugin(folder, filename, content):
    """Helper to write a plugin file into a directory."""
    folder.mkdir(exist_ok=True)
    (folder / filename).write_text(content, encoding="utf-8")


class TestLoadPlugins:
    def test_loads_valid_plugin(self, plugin_dir):
        """A file with a COMMAND loads with its name, args, help, and source tag intact."""
        # Arrange
        _write_plugin(
            plugin_dir,
            "hello.py",
            """
from termapy.plugins import Command

def _handler(ctx, args):
    pass

COMMAND = Command(
    name="hello",
    args="{name}",
    help="Say hello.",
    handler=_handler,
)
""",
        )

        # Act
        result = load_plugins_from_dir(plugin_dir, "test")

        # Assert
        assert len(result.plugins) == 1, "one plugin loaded"
        assert result.plugins[0].name == "hello", "correct name"
        assert result.plugins[0].args == "{name}", "correct args"
        assert result.plugins[0].help == "Say hello.", "correct help text"
        assert result.plugins[0].source == "test", "source tag preserved"

    def test_skips_files_without_command(self, plugin_dir):
        """A .py with no COMMAND is skipped and named in skipped, not silently dropped."""
        _write_plugin(
            plugin_dir,
            "bad.py",
            """
def handler(ctx, args): pass
""",
        )
        result = load_plugins_from_dir(plugin_dir, "test")
        assert len(result.plugins) == 0, "skipped - no COMMAND"
        assert result.skipped == ["bad.py"], "file name reported"

    def test_skips_files_without_name(self, plugin_dir):
        """A COMMAND with no name cannot register, so its file is reported as skipped."""
        _write_plugin(
            plugin_dir,
            "bad.py",
            """
from termapy.plugins import Command
COMMAND = Command(help="Missing name.")
""",
        )
        result = load_plugins_from_dir(plugin_dir, "test")
        assert len(result.plugins) == 0, "skipped - no name in COMMAND"
        assert result.skipped == ["bad.py"], "file name reported"

    def test_skips_underscore_files(self, plugin_dir):
        """Underscore files, __init__.py included, are private helpers and never load."""
        _write_plugin(
            plugin_dir,
            "_private.py",
            """
from termapy.plugins import Command
def _handler(ctx, args): pass
COMMAND = Command(name="private", help="Should be skipped.", handler=_handler)
""",
        )
        _write_plugin(plugin_dir, "__init__.py", "")
        result = load_plugins_from_dir(plugin_dir, "test")
        assert len(result.plugins) == 0, "underscore-prefixed files skipped"

    def test_nonexistent_dir_returns_empty(self, tmp_path):
        """A missing plugin folder yields no plugins rather than an error."""
        result = load_plugins_from_dir(tmp_path / "nope", "test")
        assert result.plugins == [], "no directory = empty list"

    def test_multiple_plugins_sorted(self, plugin_dir):
        """Plugins load in alphabetical order regardless of file creation order."""
        # Arrange
        _write_plugin(
            plugin_dir,
            "beta.py",
            """
from termapy.plugins import Command
def _handler(ctx, args): pass
COMMAND = Command(name="beta", help="B", handler=_handler)
""",
        )
        _write_plugin(
            plugin_dir,
            "alpha.py",
            """
from termapy.plugins import Command
def _handler(ctx, args): pass
COMMAND = Command(name="alpha", help="A", handler=_handler)
""",
        )

        # Act
        result = load_plugins_from_dir(plugin_dir, "test")

        # Assert
        actual_names = [plugin.name for plugin in result.plugins]
        expected_names = ["alpha", "beta"]
        assert actual_names == expected_names, "loaded in alphabetical order"

    def test_broken_plugin_reports_error(self, plugin_dir):
        """A plugin that raises on import is reported in errors; its neighbors still load."""
        # Arrange
        _write_plugin(plugin_dir, "broken.py", "raise RuntimeError('boom')")
        _write_plugin(
            plugin_dir,
            "good.py",
            """
from termapy.plugins import Command
def _handler(ctx, args): pass
COMMAND = Command(name="good", help="Works.", handler=_handler)
""",
        )

        # Act
        result = load_plugins_from_dir(plugin_dir, "test")

        # Assert
        assert len(result.plugins) == 1, "broken plugin skipped"
        assert result.plugins[0].name == "good", "good plugin still loaded"
        assert len(result.errors) == 1, "error reported"
        assert "broken.py" in result.errors[0], "error mentions file"


class TestSubCommands:
    def test_flattens_sub_commands(self, plugin_dir):
        """Subcommands flatten into dotted entries registered beside their root."""
        # Arrange
        _write_plugin(
            plugin_dir,
            "tool.py",
            """
from termapy.plugins import Command

def _run(ctx, args): pass
def _status(ctx, args): pass

COMMAND = Command(
    name="tool",
    help="A tool.",
    sub_commands={
        "run": Command(args="<file>", help="Run a file.", handler=_run),
        "status": Command(help="Show status.", handler=_status),
    },
)
""",
        )

        # Act
        result = load_plugins_from_dir(plugin_dir, "test")

        # Assert
        names = [plugin.name for plugin in result.plugins]
        assert "tool" in names, "root node registered"
        assert "tool.run" in names, "sub_command registered with dot"
        assert "tool.status" in names, "sub_command registered with dot"
        assert len(result.plugins) == 3, "root + 2 subcommands"

    def test_root_has_children(self, plugin_dir):
        """The root records its dotted children in declaration order for /help."""
        # Arrange
        _write_plugin(
            plugin_dir,
            "tool.py",
            """
from termapy.plugins import Command

def _a(ctx, args): pass
def _b(ctx, args): pass

COMMAND = Command(
    name="tool",
    help="A tool.",
    sub_commands={
        "alpha": Command(help="First.", handler=_a),
        "beta": Command(help="Second.", handler=_b),
    },
)
""",
        )

        # Act
        result = load_plugins_from_dir(plugin_dir, "test")
        root = [plugin for plugin in result.plugins if plugin.name == "tool"][0]

        # Assert
        assert root.children == ("tool.alpha", "tool.beta"), "children tracked"

    def test_nested_sub_commands(self, plugin_dir):
        """Two levels of nesting flatten into root, interior, and leaf entries."""
        # Arrange
        _write_plugin(
            plugin_dir,
            "tool.py",
            """
from termapy.plugins import Command

def _leaf(ctx, args): pass

COMMAND = Command(
    name="tool",
    help="A tool.",
    sub_commands={
        "sub": Command(
            help="Sub group.",
            sub_commands={
                "leaf": Command(help="A leaf.", handler=_leaf),
            },
        ),
    },
)
""",
        )

        # Act
        result = load_plugins_from_dir(plugin_dir, "test")
        names = [plugin.name for plugin in result.plugins]

        # Assert
        assert "tool" in names, "root"
        assert "tool.sub" in names, "interior"
        assert "tool.sub.leaf" in names, "leaf"
        assert len(result.plugins) == 3, "root + interior + leaf"

    def test_flatten_preserves_callable_long_help(self, plugin_dir):
        """A callable long_help survives the Command -> PluginInfo copy.

        Guards against a future refactor that might coerce long_help to str
        at flatten time. Dynamic help is a contract with the renderer; the
        callable must reach it unchanged.
        """
        # Arrange
        _write_plugin(
            plugin_dir,
            "dyn.py",
            """
from termapy.plugins import Command

def _handler(ctx, args): pass
def _dyn(ctx): return "live text"

COMMAND = Command(
    name="dyn",
    help="Dynamic help test.",
    long_help=_dyn,
    handler=_handler,
)
""",
        )

        # Act
        result = load_plugins_from_dir(plugin_dir, "test")
        info = [plugin for plugin in result.plugins if plugin.name == "dyn"][0]

        # Assert - long_help is still callable (same identity isn't possible
        # across module loads, but we can check it's callable and returns our text)
        assert callable(info.long_help), "callable survived flatten"
        assert info.long_help(None) == "live text", "callable still works"

    def test_interior_gets_synthetic_handler(self, plugin_dir):
        """A root with no handler of its own gets a synthesized one, so it stays callable."""
        # Arrange
        _write_plugin(
            plugin_dir,
            "tool.py",
            """
from termapy.plugins import Command

def _leaf(ctx, args): pass

COMMAND = Command(
    name="tool",
    help="A tool.",
    sub_commands={
        "leaf": Command(help="A leaf.", handler=_leaf),
    },
)
""",
        )

        # Act
        result = load_plugins_from_dir(plugin_dir, "test")
        root = [plugin for plugin in result.plugins if plugin.name == "tool"][0]

        # Assert
        assert root.handler is not None, "synthetic handler created"
        assert callable(root.handler), "handler is callable"

    def test_defaults_for_missing_fields(self, plugin_dir):
        """Omitted args and long_help default to empty strings; a leaf has no children."""
        _write_plugin(
            plugin_dir,
            "bare.py",
            """
from termapy.plugins import Command
def _handler(ctx, args): pass
COMMAND = Command(name="bare", help="Bare.", handler=_handler)
""",
        )
        result = load_plugins_from_dir(plugin_dir, "test")
        assert result.plugins[0].args == "", "missing args defaults to empty"
        assert result.plugins[0].long_help == "", "missing long_help defaults to empty"
        assert result.plugins[0].children == (), "no children for leaf"


class TestTransformLoading:
    def test_transform_loaded(self, plugin_dir):
        """A TRANSFORM loads with working repl and serial callables and its source tag."""
        # Arrange
        _write_plugin(
            plugin_dir,
            "xform.py",
            """
from termapy.plugins import Transform
def _repl_xf(_ctx, s): return s.upper()
def _serial_xf(_ctx, s): return s.lower()
TRANSFORM = Transform(
    name="vars", help="Expand variables.",
    repl=_repl_xf, serial=_serial_xf,
)
""",
        )

        # Act
        result = load_plugins_from_dir(plugin_dir, "test")

        # Assert
        assert len(result.transforms) == 1, "one transform loaded"
        assert result.transforms[0].name == "vars", "correct name"
        assert result.transforms[0].repl(None, "hello") == "HELLO", "repl works"
        assert result.transforms[0].serial(None, "HELLO") == "hello", "serial works"
        assert result.transforms[0].source == "test", "source propagated"

    def test_transform_only_file_not_skipped(self, plugin_dir):
        """A file exporting only a TRANSFORM is valid and is not reported as skipped."""
        # Arrange
        _write_plugin(
            plugin_dir,
            "xonly.py",
            """
from termapy.plugins import Transform
TRANSFORM = Transform(name="xonly", help="Transform only.", repl=lambda s: s)
""",
        )

        # Act
        result = load_plugins_from_dir(plugin_dir, "test")

        # Assert
        assert len(result.transforms) == 1, "transform loaded"
        assert len(result.plugins) == 0, "no commands"
        assert len(result.skipped) == 0, "not counted as skipped"

    def test_file_with_both_command_and_transform(self, plugin_dir):
        """One file can contribute both a command and a transform."""
        # Arrange
        _write_plugin(
            plugin_dir,
            "both.py",
            """
from termapy.plugins import Command, Transform
def _handler(ctx, args): pass
COMMAND = Command(name="both", help="A command.", handler=_handler)
TRANSFORM = Transform(name="both_xf", help="A transform.", serial=lambda s: s)
""",
        )

        # Act
        result = load_plugins_from_dir(plugin_dir, "test")

        # Assert
        assert len(result.plugins) == 1, "command loaded"
        assert len(result.transforms) == 1, "transform loaded"

    def test_no_transforms_by_default(self, plugin_dir):
        """A command-only plugin contributes no transforms."""
        # Arrange
        _write_plugin(
            plugin_dir,
            "plain.py",
            """
from termapy.plugins import Command
def _handler(ctx, args): pass
COMMAND = Command(name="plain", help="No transforms.", handler=_handler)
""",
        )

        # Act
        result = load_plugins_from_dir(plugin_dir, "test")

        # Assert
        assert len(result.transforms) == 0, "no transforms loaded"


# -- serial_io context manager ------------------------------------------------


class TestSerialIo:
    def test_calls_claim_and_release(self):
        """ctx.serial.io() claims the port before the body and releases it after."""
        # Arrange
        from termapy.plugins import IOHandle, SerialHandle

        calls = []
        ctx = PluginContext(
            io=IOHandle(_write=lambda t, c=None: None),
            serial=SerialHandle(
                claim=lambda: calls.append("claim"),
                release=lambda: calls.append("release"),
            ),
        )

        # Act
        with ctx.serial.io():
            calls.append("body")

        # Assert
        assert calls == ["claim", "body", "release"], "claim before, release after"

    def test_releases_on_exception(self):
        """The port is released even when the body raises, so it is never left claimed."""
        # Arrange
        from termapy.plugins import IOHandle, SerialHandle

        calls = []
        ctx = PluginContext(
            io=IOHandle(_write=lambda t, c=None: None),
            serial=SerialHandle(
                claim=lambda: calls.append("claim"),
                release=lambda: calls.append("release"),
            ),
        )

        # Act
        with pytest.raises(ValueError):
            with ctx.serial.io():
                raise ValueError("boom")

        # Assert
        assert "release" in calls, "release called despite exception"


class TestNamespaces:
    """Tests for ctx.ns() - the session-scoped namespace primitive."""

    def _ctx(self):
        from termapy.plugins import IOHandle

        return PluginContext(io=IOHandle(_write=lambda t, c=None: None))

    def test_lazy_creation_returns_empty_dict(self):
        """The first ns() call for a name creates it on demand as an empty dict."""
        # Arrange
        ctx = self._ctx()

        # Act
        actual = ctx.ns("fresh")

        # Assert
        expected: dict = {}
        assert actual == expected, "new namespace should be an empty dict"

    def test_mutation_visible_on_next_access(self):
        """Writes to a namespace persist across later ns() calls in the session."""
        # Arrange
        ctx = self._ctx()
        ctx.ns("seq")["counter"] = 42

        # Act
        actual = ctx.ns("seq")["counter"]

        # Assert
        expected = 42
        assert actual == expected, "mutation should persist across ns() calls"

    def test_same_name_returns_same_dict(self):
        """ns() hands back the identical dict for a name, so cached references stay live."""
        # Arrange
        ctx = self._ctx()
        first = ctx.ns("flags")

        # Act
        second = ctx.ns("flags")

        # Assert
        assert first is second, "ns() must return the same dict for the same name"

    def test_different_names_are_independent(self):
        """Two plugins using the same key in different namespaces never collide."""
        # Arrange
        ctx = self._ctx()

        # Act
        ctx.ns("a")["x"] = 1
        ctx.ns("b")["x"] = 2

        # Assert
        actual_a = ctx.ns("a")["x"]
        actual_b = ctx.ns("b")["x"]
        assert actual_a == 1, "namespace a should not see b's writes"
        assert actual_b == 2, "namespace b should not see a's writes"

    def test_namespaces_isolated_per_context(self):
        """Each PluginContext owns its own registry; one context's state is not global."""
        # Arrange
        ctx1 = self._ctx()
        ctx2 = self._ctx()
        ctx1.ns("seq")["counter"] = 99

        # Act
        actual = ctx2.ns("seq")

        # Assert
        expected: dict = {}
        assert actual == expected, "each PluginContext has its own namespace registry"

    def test_dict_like_api_works(self):
        """A namespace is a real dict: setdefault and update work as usual."""
        # Arrange
        ctx = self._ctx()
        ns = ctx.ns("myplugin")

        # Act
        ns["a"] = 1
        ns.setdefault("b", 2)
        ns.update({"c": 3})

        # Assert
        actual = dict(ns)
        expected = {"a": 1, "b": 2, "c": 3}
        assert actual == expected, "namespace should support full dict interface"

    def test_clear_empties_in_place(self):
        """clear() empties the namespace without replacing it, keeping held refs valid."""
        # Arrange
        ctx = self._ctx()
        ns = ctx.ns("seq")
        ns["x"] = 1
        ns["y"] = 2

        # Act
        ns.clear()

        # Assert
        actual = ctx.ns("seq")
        expected: dict = {}
        assert actual == expected, "clear() should empty the namespace"
        assert actual is ns, "clear() preserves identity so cached refs stay valid"


class TestLifecycleHookDiscovery:
    """Tests for loader discovery of on_app_start / on_script_start / etc."""

    def test_discovers_on_app_start(self, plugin_dir):
        """A module-level on_app_start is found as a hook and tagged with its plugin stem."""
        # Arrange
        _write_plugin(
            plugin_dir,
            "hooked.py",
            """
from termapy.plugins import Command

def _handler(ctx, args):
    pass

def on_app_start(ctx):
    ctx.ns("hooked")["started"] = True

COMMAND = Command(name="hooked", help="x", handler=_handler)
""",
        )

        # Act
        result = load_plugins_from_dir(plugin_dir, "test")

        # Assert
        names = [lifecycle_hook.name for lifecycle_hook in result.lifecycle_hooks]
        assert "on_app_start" in names, "on_app_start hook should be discovered"
        assert len(result.lifecycle_hooks) == 1, "only one hook exported"
        assert result.lifecycle_hooks[0].plugin == "hooked", "plugin stem recorded"

    def test_discovers_all_four_hooks(self, plugin_dir):
        """All four recognized hook names are discovered from one plugin file."""
        # Arrange
        _write_plugin(
            plugin_dir,
            "fully_hooked.py",
            """
from termapy.plugins import Command

def _handler(ctx, args):
    pass

def on_app_start(ctx): pass
def on_app_stop(ctx): pass
def on_script_start(ctx): pass
def on_script_stop(ctx): pass

COMMAND = Command(name="fully_hooked", help="x", handler=_handler)
""",
        )

        # Act
        result = load_plugins_from_dir(plugin_dir, "test")

        # Assert
        actual = sorted(lifecycle_hook.name for lifecycle_hook in result.lifecycle_hooks)
        expected = ["on_app_start", "on_app_stop", "on_script_start", "on_script_stop"]
        assert actual == expected, "all four lifecycle hooks discovered"

    def test_non_hook_functions_ignored(self, plugin_dir):
        """Only the recognized hook names count; other on_* functions are ignored."""
        # Arrange
        _write_plugin(
            plugin_dir,
            "noisy.py",
            '''
from termapy.plugins import Command

def _handler(ctx, args):
    pass

def on_something_else(ctx):
    """Not a recognized hook name."""
    pass

def helper():
    pass

COMMAND = Command(name="noisy", help="x", handler=_handler)
''',
        )

        # Act
        result = load_plugins_from_dir(plugin_dir, "test")

        # Assert
        assert result.lifecycle_hooks == [], "unknown function names are not hooks"

    def test_hook_only_plugin_not_skipped(self, plugin_dir):
        """A file that exports only a hook (no COMMAND) is still a valid plugin."""
        # Arrange
        _write_plugin(
            plugin_dir,
            "hook_only.py",
            """
def on_app_start(ctx):
    pass
""",
        )

        # Act
        result = load_plugins_from_dir(plugin_dir, "test")

        # Assert
        assert len(result.lifecycle_hooks) == 1, "hook-only plugin is loaded"
        assert "hook_only.py" not in result.skipped, "not reported as skipped"


class TestFireLifecycle:
    """Tests for ReplEngine.fire_lifecycle - ordering, filtering, isolation."""

    def _engine(self, tmp_path):
        from termapy.repl import ReplEngine

        cfg_path = tmp_path / "test.cfg"
        cfg_path.write_text("{}", encoding="utf-8")
        # global_root: the checkout has a real termapy_cfg/plugin/; keep it out.
        return ReplEngine(
            {},
            str(cfg_path),
            lambda t, c=None: None,
            global_root=tmp_path,
        )

    def test_fire_calls_matching_hooks_only(self, tmp_path):
        """Firing one event runs only that event's hooks, not every registered hook."""
        # Arrange
        from termapy.plugins import LifecycleHook

        calls = []
        eng = self._engine(tmp_path)
        eng._registry = replace(
            eng.registry, lifecycle_hooks=()
        )  # clear builtin hooks for isolation
        eng.register_lifecycle_hook(
            LifecycleHook(
                name="on_app_start",
                handler=lambda ctx: calls.append("start"),
            )
        )
        eng.register_lifecycle_hook(
            LifecycleHook(
                name="on_app_stop",
                handler=lambda ctx: calls.append("stop"),
            )
        )

        # Act
        eng.fire_lifecycle("on_app_start")

        # Assert
        assert calls == ["start"], "only the named hook fires"

    def test_fire_preserves_registration_order(self, tmp_path):
        """Hooks for one event fire in the order they were registered, never reordered."""
        # Arrange
        from termapy.plugins import LifecycleHook

        calls = []
        eng = self._engine(tmp_path)
        eng._registry = replace(eng.registry, lifecycle_hooks=())
        for label in ("a", "b", "c"):
            eng.register_lifecycle_hook(
                LifecycleHook(
                    name="on_app_start",
                    handler=lambda ctx, lbl=label: calls.append(lbl),
                )
            )

        # Act
        eng.fire_lifecycle("on_app_start")

        # Assert
        actual = calls
        expected = ["a", "b", "c"]
        assert actual == expected, "hooks fire in registration order"

    def test_exception_in_one_hook_does_not_block_others(self, tmp_path):
        """A hook that raises is contained so later hooks for the event still run."""
        # Arrange
        from termapy.plugins import LifecycleHook

        calls = []
        eng = self._engine(tmp_path)
        eng._registry = replace(eng.registry, lifecycle_hooks=())

        def bad_hook(ctx):
            raise RuntimeError("boom")

        eng.register_lifecycle_hook(
            LifecycleHook(
                name="on_app_start",
                handler=bad_hook,
                plugin="bad",
            )
        )
        eng.register_lifecycle_hook(
            LifecycleHook(
                name="on_app_start",
                handler=lambda ctx: calls.append("survivor"),
            )
        )

        # Act
        eng.fire_lifecycle("on_app_start")

        # Assert
        assert calls == ["survivor"], "later hooks run despite earlier exception"

    def test_fire_with_no_matching_hooks_is_noop(self, tmp_path):
        """Firing an event nobody registered for completes quietly without raising."""
        # Arrange
        eng = self._engine(tmp_path)
        eng._registry = replace(eng.registry, lifecycle_hooks=())

        # Act + Assert - just must not raise
        eng.fire_lifecycle("on_app_stop")


# ── PluginConfig ────────────────────────────────────────────────────────────


class TestPluginConfig:
    def test_get_set_save_reload(self, tmp_path):
        """Values set and saved survive a fresh load from disk with their types intact."""
        # Arrange
        path = tmp_path / "test.cfg"
        cfg = PluginConfig(path)

        # Act
        cfg["key1"] = "value1"
        cfg["key2"] = 42
        cfg.save()

        # Assert - reload from disk
        cfg2 = PluginConfig(path)
        assert cfg2["key1"] == "value1", "should persist string value"
        assert cfg2["key2"] == 42, "should persist int value"

    def test_get_default(self, tmp_path):
        """get() returns the caller's fallback for a key that was never set."""
        # Arrange
        cfg = PluginConfig(tmp_path / "missing.cfg")

        # Act / Assert
        assert cfg.get("nope", "fallback") == "fallback", "should return default for missing key"

    def test_missing_file_returns_empty(self, tmp_path):
        """A plugin with no saved settings yet starts from an empty config."""
        # Arrange
        cfg = PluginConfig(tmp_path / "missing.cfg")

        # Assert
        assert len(cfg) == 0, "missing file should yield empty config"

    def test_pop(self, tmp_path):
        """pop() returns the value, and after save the key is gone from disk too."""
        # Arrange
        path = tmp_path / "test.cfg"
        cfg = PluginConfig(path)
        cfg["key"] = "value"
        cfg.save()

        # Act
        cfg2 = PluginConfig(path)
        actual = cfg2.pop("key", None)
        cfg2.save()

        # Assert
        assert actual == "value", "pop should return the value"
        cfg3 = PluginConfig(path)
        assert "key" not in cfg3, "key should be gone after pop + save"

    def test_contains(self, tmp_path):
        """The in operator reports set keys present and unset keys absent."""
        # Arrange
        cfg = PluginConfig(tmp_path / "test.cfg")
        cfg["present"] = True

        # Assert
        assert "present" in cfg, "should report key as present"
        assert "absent" not in cfg, "should report missing key as absent"

    def test_del(self, tmp_path):
        """del removes a key from the in-memory config."""
        # Arrange
        cfg = PluginConfig(tmp_path / "test.cfg")
        cfg["key"] = "value"

        # Act
        del cfg["key"]

        # Assert
        assert "key" not in cfg, "key should be gone after del"

    def test_creates_parent_dirs(self, tmp_path):
        """save() creates missing parent folders, so a first write never fails on layout."""
        # Arrange
        path = tmp_path / "deep" / "nested" / "test.cfg"
        cfg = PluginConfig(path)
        cfg["key"] = "value"

        # Act
        cfg.save()

        # Assert
        assert path.exists(), "save should create parent directories"

    def test_corrupt_file_returns_empty(self, tmp_path):
        """Unparseable JSON on disk loads as an empty config instead of crashing the plugin."""
        # Arrange
        path = tmp_path / "bad.cfg"
        path.write_text("not json{{{", encoding="utf-8")

        # Act
        cfg = PluginConfig(path)

        # Assert
        assert len(cfg) == 0, "corrupt JSON should yield empty config"

    def test_items(self, tmp_path):
        """items() yields every stored key-value pair."""
        # Arrange
        cfg = PluginConfig(tmp_path / "test.cfg")
        cfg["a"] = 1
        cfg["b"] = 2

        # Act
        actual = dict(cfg.items())

        # Assert
        assert actual == {"a": 1, "b": 2}, "items() should return all key-value pairs"


class TestPluginContextPluginCfg:
    def test_returns_plugin_config(self, tmp_path):
        """plugin_cfg(name) resolves to <config_dir>/plugin/<name>.cfg beside the config."""
        # Arrange
        cfg_path = tmp_path / "test.cfg"
        cfg_path.write_text("{}", encoding="utf-8")
        from termapy.plugins import IOHandle

        ctx = PluginContext(io=IOHandle(_write=lambda *a, **kw: None), config_path=str(cfg_path))

        # Act
        pcfg = ctx.plugin_cfg("myplugin")

        # Assert
        expected = tmp_path / "plugin" / "myplugin.cfg"
        assert pcfg.path == expected, "should resolve to <config_dir>/plugin/<name>.cfg"

    def test_caches_across_calls(self, tmp_path):
        """Repeated plugin_cfg calls share one instance, so unsaved edits are not lost."""
        # Arrange
        cfg_path = tmp_path / "test.cfg"
        cfg_path.write_text("{}", encoding="utf-8")
        from termapy.plugins import IOHandle

        ctx = PluginContext(io=IOHandle(_write=lambda *a, **kw: None), config_path=str(cfg_path))

        # Act
        pcfg1 = ctx.plugin_cfg("myplugin")
        pcfg2 = ctx.plugin_cfg("myplugin")

        # Assert
        assert pcfg1 is pcfg2, "should return the same instance on repeated calls"

    def test_follows_a_config_switch(self, tmp_path):
        """A plugin reads the settings of the config now loaded, not the last one.

        The TUI reuses ONE context for every config in a session
        (``app._switch_config`` reassigns ``ctx.config_path`` rather than
        rebuilding the context), so a cache keyed by plugin name alone
        keeps handing back the first config's file.  That is how one
        config's saved map path went on auto-loading under every config
        visited afterwards.
        """
        # Arrange -- two configs; only the first saves a setting for this plugin
        from termapy.plugins import IOHandle

        first = tmp_path / "first" / "first.cfg"
        second = tmp_path / "second" / "second.cfg"
        for path in (first, second):
            path.parent.mkdir()
            path.write_text("{}", encoding="utf-8")
        (first.parent / "plugin").mkdir()
        (first.parent / "plugin" / "mapper.cfg").write_text(
            '{"map_path": "first.map"}',
            encoding="utf-8",
        )
        ctx = PluginContext(
            io=IOHandle(_write=lambda *a, **kw: None),
            config_path=str(first),
        )
        assert ctx.plugin_cfg("mapper").get("map_path") == "first.map", (
            "precondition: the first config's setting is readable"
        )

        # Act -- the reassignment every config switch performs
        ctx.config_path = str(second)
        actual = ctx.plugin_cfg("mapper")

        # Assert
        expected = second.parent / "plugin" / "mapper.cfg"
        assert actual.path == expected, "resolves under the config now loaded"
        assert actual.get("map_path") is None, (
            "the previous config's setting does not leak into this one"
        )

    def test_a_returning_config_keeps_its_own_settings(self, tmp_path):
        """Switching away and back reaches the same config's file again."""
        # Arrange
        from termapy.plugins import IOHandle

        first = tmp_path / "first" / "first.cfg"
        second = tmp_path / "second" / "second.cfg"
        for path in (first, second):
            path.parent.mkdir()
            path.write_text("{}", encoding="utf-8")
        ctx = PluginContext(
            io=IOHandle(_write=lambda *a, **kw: None),
            config_path=str(first),
        )
        ctx.plugin_cfg("mapper")["map_path"] = "first.map"

        # Act -- away, then back
        ctx.config_path = str(second)
        away = ctx.plugin_cfg("mapper").get("map_path")
        ctx.config_path = str(first)
        back = ctx.plugin_cfg("mapper").get("map_path")

        # Assert
        assert away is None, "the other config sees nothing of it"
        assert back == "first.map", "returning reaches the same config's settings"

    def test_raises_without_config_path(self):
        """With no config loaded, plugin_cfg raises rather than writing to a guessed path."""
        # Arrange
        from termapy.plugins import IOHandle

        ctx = PluginContext(io=IOHandle(_write=lambda *a, **kw: None), config_path="")

        # Act / Assert
        import pytest

        with pytest.raises(RuntimeError, match="no config loaded"):
            ctx.plugin_cfg("myplugin")


# ── Named CapabilitySet profiles ─────────────────────────────────────────────


class TestCapabilityProfiles:
    """The named profiles ARE their spelled-out forms, shared and frozen."""

    @pytest.mark.parametrize(
        "profile, spelled",
        [
            (CapabilitySet.SERIAL_CONNECTED, CapabilitySet(serial_connected=True)),
            (CapabilitySet.INTERACTIVE, CapabilitySet(interactive=True)),
            (CapabilitySet.GUI_APPS, CapabilitySet(gui_apps=True)),
            (
                CapabilitySet.SCREEN_CAPTURE,
                CapabilitySet(config_loaded=True, screen_capture=True),
            ),
            (CapabilitySet.TUI_MODE, CapabilitySet(tui_mode=True)),
            (CapabilitySet.BLOCK_UNTIL, CapabilitySet(block_until=True)),
            (
                CapabilitySet.SERIAL_INTERACTIVE,
                CapabilitySet(serial_connected=True, interactive=True),
            ),
        ],
    )
    def test_profile_equals_its_spelled_form(self, profile, spelled):
        """Each named profile is equal to the CapabilitySet it abbreviates."""
        assert profile == spelled, "a profile is shorthand, not a different contract"

    def test_profiles_are_shared_instances(self):
        """A profile is one shared object, not rebuilt on every attribute access."""
        assert CapabilitySet.SERIAL_CONNECTED is CapabilitySet.SERIAL_CONNECTED, (
            "one frozen instance per profile -- that is the point"
        )

    def test_profiles_are_frozen(self):
        """A shared profile cannot be mutated, so no command can alter another's needs."""
        import dataclasses

        with pytest.raises(dataclasses.FrozenInstanceError):
            CapabilitySet.SERIAL_CONNECTED.serial_connected = False  # ty: ignore[invalid-assignment]

    def test_serial_interactive_is_the_union(self):
        """SERIAL_INTERACTIVE is exactly SERIAL_CONNECTED combined with INTERACTIVE."""
        actual = CapabilitySet.SERIAL_CONNECTED.union(CapabilitySet.INTERACTIVE)
        assert actual == CapabilitySet.SERIAL_INTERACTIVE, "the transfer profile is the pair"


class TestRequirementHints:
    """Every restrictive field carries its /help hint.

    /help's REQUIRED CAPABILITIES renderer indexes ``REQUIREMENT_HINTS``
    directly.  Before 2026-09-03 it silently skipped unknown names and
    the table was missing ``interactive`` / ``gui_apps``, so 59 command
    declarations rendered no row at all.  Since 2026-10-16 the hint is
    declared on the field (``_restricted``) and the table is computed from
    the fields, so it cannot hold a stale key; what is left to catch is a
    field written as ``bool = False`` that skipped the helper.
    """

    @staticmethod
    def _restrictive_fields() -> set[str]:
        import dataclasses

        return {field.name for field in dataclasses.fields(CapabilitySet) if field.default is False}

    @pytest.mark.rule("capability-declared-once")
    def test_every_restrictive_field_has_a_hint(self):
        """Every restrictive CapabilitySet field is declared with its /help hint."""
        from termapy.plugins import REQUIREMENT_HINTS

        actual_unhinted = sorted(self._restrictive_fields() - set(REQUIREMENT_HINTS))
        assert actual_unhinted == [], (
            "a restrictive field without a hint renders no row in "
            "REQUIRED CAPABILITIES -- declare it with _restricted(<hint>)"
        )

    @pytest.mark.rule("capability-declared-once")
    def test_hints_fit_the_requires_stem(self):
        """Each hint is a non-empty noun phrase that reads after 'requires', no period."""
        from termapy.plugins import REQUIREMENT_HINTS

        for name, hint in REQUIREMENT_HINTS.items():
            assert hint and not hint.endswith("."), (
                f"{name}: hints are noun phrases completing 'requires ...' "
                "-- non-empty, no trailing period"
            )


class TestHelpList:
    """``help_list`` is validated at load: a real child, and one /help can run bare."""

    @staticmethod
    def _node(help_list: str, list_args: str = ""):
        """A ``/tool`` node whose one child, ``list``, takes ``list_args``."""
        from termapy.plugins import Command

        return Command(
            name="tool",
            help="h",
            help_list=help_list,
            sub_commands={
                "list": Command(help="l", args=list_args, handler=lambda ctx, args: None)
            },
        )

    def test_a_typo_fails_loud_at_load(self):
        """A help_list naming no real child raises at load, as a bare_sub does."""
        from termapy.plugins.loader import _flatten_command

        with pytest.raises(ValueError, match="help_list 'bogus' names no subcommand"):
            _flatten_command(self._node("bogus"), "tool", "", "built-in")

    def test_a_list_that_requires_an_argument_fails_at_load(self):
        """/help runs its help_list bare, so a list requiring an argument is refused at load."""
        from termapy.plugins.loader import _flatten_command

        with pytest.raises(ValueError, match="help_list 'list' requires an argument"):
            _flatten_command(self._node("list", list_args="<name>"), "tool", "", "built-in")

    def test_a_list_with_an_optional_filter_loads(self):
        """A help_list whose only argument is optional runs bare, so it loads."""
        from termapy.plugins.loader import _flatten_command

        infos = _flatten_command(self._node("list", list_args="{pattern}"), "tool", "", "built-in")

        assert "tool.list" in {info.name for info in infos}, (
            "the optional filter is no reason to refuse"
        )

    def test_a_valid_help_list_reaches_plugin_info(self):
        """A help_list naming a bare child loads and is carried on the PluginInfo for /help."""
        from termapy.plugins.loader import _flatten_command

        infos = _flatten_command(self._node("list"), "tool", "", "built-in")
        assert infos[0].help_list == "list", "the root's PluginInfo names its list"

    @pytest.mark.parametrize(
        ("bare_sub", "state", "declared", "expected"),
        [
            ("list", True, "", "list"),
            ("list", False, "", ""),
            ("", True, "", ""),
            ("info", True, "list", "list"),
        ],
        ids=["bare-state-read", "bare-not-a-state-read", "no-bare-form", "declared-wins"],
    )
    def test_undeclared_it_is_the_bare_forms_state_read(self, bare_sub, state, declared, expected):
        """An undeclared help_list is the subcommand a bare call runs when it reports state; a declaration wins."""
        # Arrange
        from termapy.plugins import Command
        from termapy.plugins.loader import _flatten_command

        def _handler(ctx, args):
            """Never run."""

        node = Command(
            name="tool",
            help="h",
            bare_sub=bare_sub,
            help_list=declared,
            sub_commands={
                "list": Command(help="l", handler=_handler, state=state),
                "info": Command(help="i", handler=_handler, state=state),
            },
        )

        # Act
        actual = _flatten_command(node, "tool", "", "built-in")[0].help_list

        # Assert
        assert actual == expected


class TestBareSub:
    """``bare_sub`` is validated at load, not at use, on any node."""

    @staticmethod
    def _node(bare_sub: str, handler=None):
        """A ``/mem``-shaped node with two children, optionally with its own handler."""
        from termapy.plugins import Command

        return Command(
            name="mem",
            help="h",
            handler=handler,
            bare_sub=bare_sub,
            sub_commands={
                "dump": Command(help="d", handler=lambda ctx, args: None),
                "info": Command(help="i", handler=lambda ctx, args: None),
            },
        )

    def test_typo_fails_loud_at_load(self):
        """A bare_sub naming no real child raises when the node is flattened, not on use."""
        from termapy.plugins.loader import _flatten_command

        with pytest.raises(ValueError, match="bare_sub 'bogus' names no subcommand"):
            _flatten_command(self._node("bogus"), "mem", "", "built-in")

    def test_a_node_with_a_handler_is_validated_too(self):
        """A handler node (/run's shape) gets the same load-time check as an interior one."""
        from termapy.plugins.loader import _flatten_command

        with pytest.raises(ValueError, match="bare_sub 'bogus' names no subcommand"):
            _flatten_command(
                self._node("bogus", handler=lambda ctx, args: None), "mem", "", "built-in"
            )

    def test_valid_bare_sub_reaches_plugin_info(self):
        """A bare_sub naming a declared child loads and is carried on the PluginInfo for dispatch and /help."""
        from termapy.plugins.loader import _flatten_command

        infos = {
            info.name: info for info in _flatten_command(self._node("info"), "mem", "", "built-in")
        }
        assert infos["mem"].bare_sub == "info", "the declaration survives the flatten"
