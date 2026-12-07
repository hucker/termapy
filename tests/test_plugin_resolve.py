"""Tests for ReplEngine.resolve_plugins -- the one plugin-resolution step.

Every frontend fires ``on_app_start`` / ``on_config_load``; the engine
resolves the global and per-config ``plugin/`` folders there.  These tests
drive that path through ``fire_lifecycle`` on an engine whose global root
is a temp folder: the checkout has a real ``termapy_cfg/plugin/``, so the
default root would load the developer's own plugins.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest
from cfg_on_disk import write_config

from termapy import diag_log
from termapy.plugins import (
    CapabilitySet,
    CmdResult,
    Command,
    InternalHandle,
    IOHandle,
    PluginContext,
)
from termapy.repl import ReplEngine

pytestmark = pytest.mark.rule("plugin-load-order")

# A minimal COMMAND plugin whose handler returns a recognizable value.
_COMMAND_PLUGIN = """
from termapy.plugins import CmdResult, Command


def _handler(ctx, args):
    return CmdResult.ok(value="__TOKEN__")


COMMAND = Command(name="__NAME__", args="", help="test", handler=_handler)
"""

# A plugin exporting every kind: command, transform, directive, two hooks.
_FULL_PLUGIN = """
from termapy.plugins import CmdResult, Command, Directive, Transform


def _handler(ctx, args):
    return CmdResult.ok(value="full")


def _rewrite(line):
    return line


def _directive(line):
    return None


def on_app_start(ctx):
    ctx.ns("probe")["started"] = True


def on_config_load(ctx):
    fired = ctx.ns("probe").setdefault("fired", [])
    fired.append("__NAME__")


COMMAND = Command(name="__NAME__", args="", help="test", handler=_handler)
TRANSFORM = Transform(name="__NAME___x", help="test", repl=_rewrite)
DIRECTIVE = Directive(name="__NAME___d", help="test", handler=_directive)
"""


def _command_plugin(name: str, token: str = "x") -> str:
    return _COMMAND_PLUGIN.replace("__NAME__", name).replace("__TOKEN__", token)


def _full_plugin(name: str) -> str:
    return _FULL_PLUGIN.replace("__NAME__", name)


def _write_cfg(root: Path, name: str) -> Path:
    """``<root>/<name>/<name>.cfg`` naming no port, its load table printed.

    These tests read the printed load table; TestQuietStart covers the
    quiet default, where it goes to the log instead.
    """
    return write_config(root, name, port="", quiet_start=False)[1]


def _write_plugin(folder: Path, filename: str, content: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / filename).write_text(content, encoding="utf-8")


def _build(
    root: Path,
    config_path: str,
    *,
    trusted_only: bool = False,
    oneshot: bool = False,
):
    """An engine + context whose global root is ``root``; output captured as (text, color)."""
    cfg = json.loads(Path(config_path).read_text(encoding="utf-8")) if config_path else {}
    output: list[tuple[str, str | None]] = []

    def write(text, color=None):
        output.append((text, color))

    engine = ReplEngine(
        cfg,
        config_path,
        write,
        trusted_only=trusted_only,
        global_root=root,
    )
    internal = InternalHandle(
        plugins=engine.commands,
        in_script=lambda: engine.in_script,
        script_stop=lambda: engine._script_stop.set(),
        apply_cfg=engine._apply_cfg,
        dispatch=engine.dispatch,
    )
    ctx = PluginContext(
        cfg=cfg,
        config_path=config_path,
        internal=internal,
        io=IOHandle(_write=write, _write_markup=lambda text: output.append((text, "markup"))),
        capabilities=CapabilitySet(filesystem_unconfined=True),
        dispatch=engine.dispatch,
        is_oneshot=lambda: oneshot,
    )
    engine.set_context(ctx)
    flags = ctx.ns("flags")
    flags["echo"] = True
    flags["output_level"] = "normal"
    flags["hex"] = False
    return engine, output


@pytest.fixture
def rig(tmp_path):
    """``(root, config_path)`` for ``<tmp>/root/rig/rig.cfg``; global layer is ``<tmp>/root/plugin``."""
    root = tmp_path / "root"
    return root, _write_cfg(root, "rig")


def _report_titles(output) -> list[str]:
    """The load report's title lines: one per printed table."""
    return [text for text, _ in output if text.startswith("Loaded - ")]


def _rows(engine) -> list[tuple[str, str]]:
    """The load report as ``(layer, file)`` pairs, in load order."""
    return [(record["layer"], record["file"]) for record in engine.load_report.records]


class TestLayers:
    def test_on_app_start_loads_global_then_config(self, rig):
        """on_app_start loads the global layer, then the per-config one, labeled by cfg stem."""
        # Arrange
        root, config_path = rig
        _write_plugin(root / "plugin", "hello.py", _command_plugin("hello"))
        _write_plugin(config_path.parent / "plugin", "hi.py", _command_plugin("hi"))
        engine, output = _build(root, str(config_path))

        # Act
        engine.fire_lifecycle("on_app_start")

        # Assert
        assert engine.commands["hello"].source == "global", "the global layer loaded"
        assert engine.commands["hi"].source == "rig", "the per-config layer is labelled by cfg stem"
        expected = [("global", "plugin/hello.py"), ("rig", "plugin/hi.py")]
        assert _rows(engine) == expected, "one report row per file, global layer first"
        assert _report_titles(output) == ["Loaded - 2 files"], "printed once, as one table"

    def test_config_layer_overrides_global(self, rig):
        """A per-config plugin replaces a same-named global one, handler included."""
        # Arrange
        root, config_path = rig
        _write_plugin(root / "plugin", "same.py", _command_plugin("same", token="global"))
        _write_plugin(
            config_path.parent / "plugin", "same.py", _command_plugin("same", token="rig")
        )
        engine, _ = _build(root, str(config_path))

        # Act
        engine.fire_lifecycle("on_app_start")

        # Assert
        assert engine.commands["same"].source == "rig", "the per-config plugin wins by name"
        assert engine.dispatch("same").value == "rig", "and its handler is the one installed"

    def test_zero_config_loads_global_only(self, tmp_path):
        """With no config path, global plugins still load and the absent layer is no error."""
        # Arrange
        root = tmp_path / "root"
        _write_plugin(root / "plugin", "hello.py", _command_plugin("hello"))
        engine, output = _build(root, "")

        # Act
        engine.fire_lifecycle("on_app_start")

        # Assert
        assert "hello" in engine.commands, "global plugins load without a config"
        errors = [text for text, _ in output if text.startswith("Plugin error")]
        assert errors == [], "a missing per-config layer is not an error"

    def test_external_hook_fires_in_same_pass(self, rig):
        """A folder plugin's on_app_start fires in the same pass that loads it."""
        # Arrange
        root, config_path = rig
        _write_plugin(config_path.parent / "plugin", "full.py", _full_plugin("full"))
        engine, _ = _build(root, str(config_path))

        # Act
        engine.fire_lifecycle("on_app_start")

        # Assert
        assert engine.ctx.ns("probe").get("started") is True, (
            "a folder plugin's on_app_start fires in the resolution pass that loaded it"
        )


class TestProtection:
    def test_app_hook_is_never_overridden(self, rig):
        """An app-registered command keeps its name over a folder plugin, with a warning."""
        # Arrange
        root, config_path = rig
        _write_plugin(
            config_path.parent / "plugin",
            "hello.py",
            _command_plugin("hello", token="plugin"),
        )
        engine, output = _build(root, str(config_path))
        engine.register_hook(
            Command(
                name="hello", help="app-owned", handler=lambda ctx, args: CmdResult.ok(value="app")
            ),
            source="app",
        )

        # Act
        engine.fire_lifecycle("on_app_start")

        # Assert
        assert engine.commands["hello"].source == "app", "the app hook keeps the name"
        assert engine.dispatch("hello").value == "app", "and its handler"
        expected = ("Skipped /hello from rig - an app command has that name", "yellow")
        assert expected in output, "the collision is reported, never silent"


class TestConfigSwitch:
    def test_config_switch_drops_and_rebuilds(self, tmp_path):
        """A config switch drops every export of the old config and loads only the new one."""
        # Arrange -- rig and other each carry a full plugin
        root = tmp_path / "root"
        rig_cfg = _write_cfg(root, "rig")
        other_cfg = _write_cfg(root, "other")
        _write_plugin(rig_cfg.parent / "plugin", "rigfull.py", _full_plugin("rigfull"))
        _write_plugin(other_cfg.parent / "plugin", "otherfull.py", _full_plugin("otherfull"))
        engine, output = _build(root, str(rig_cfg))
        engine.fire_lifecycle("on_app_start")
        assert "rigfull" in engine.commands, "precondition: the rig plugin loaded"

        # Act -- the CLI/MCP switch shape: replace the cfg, re-point the ctx, fire
        engine.replace_cfg(json.loads(other_cfg.read_text(encoding="utf-8")), str(other_cfg))
        engine.ctx.config_path = str(other_cfg)
        engine.fire_lifecycle("on_config_load")

        # Assert
        assert "rigfull" not in engine.commands, "the old config's plugin is gone"
        assert engine.commands["otherfull"].source == "other", "the new config's plugin is in"
        assert all(info.source != "rig" for info in engine.registry.transforms), (
            "the old config's transform is dropped"
        )
        assert all(info.source != "rig" for info in engine.directives), (
            "the old config's directive is dropped"
        )
        assert all(hook.source != "rig" for hook in engine.registry.lifecycle_hooks), (
            "the old config's hooks are dropped"
        )
        actual = len(engine.registry.repl_transforms())
        expected = sum(1 for info in engine.registry.transforms if info.repl)
        assert actual == expected, "bare transform callables are rebuilt from the surviving infos"
        assert engine.ctx.ns("probe")["fired"] == ["otherfull"], (
            "only the new config's on_config_load fired on the switch"
        )
        assert _rows(engine) == [("other", "plugin/otherfull.py")], (
            "the report is the new config's alone"
        )
        assert not any(text.startswith("Unloaded") for text, _ in output), (
            "the drop is not a line of its own: the new table is the new state"
        )

    @pytest.mark.rule("registry-published-whole")
    def test_a_resolution_publishes_a_new_registry_the_views_follow(self, rig):
        """A held registry never changes; the live views a context holds read the one published since."""
        # Arrange
        root, config_path = rig
        _write_plugin(config_path.parent / "plugin", "full.py", _full_plugin("full"))
        engine, _ = _build(root, str(config_path))
        held = engine.registry
        commands, directives = engine.commands, engine.directives

        # Act
        engine.fire_lifecycle("on_app_start")

        # Assert
        assert "full" not in held.commands, "a registry a reader holds never changes"
        assert "full" in commands, "the live view reads the registry published since"
        actual = [directive.source for directive in directives if directive.source != "built-in"]
        expected = [config_path.stem]
        assert actual == expected, "the directive view follows the switch too"

    @pytest.mark.rule("registry-published-whole")
    def test_a_reader_on_another_thread_sees_each_switch_whole(self, tmp_path):
        """While switches run on one thread, a reader on another sees both of a config's plugins or neither.

        Two configs with two plugins each: a switch seen half done shows one
        of a pair, or none, or a mix, and a dict edited in place fails the
        reader with "changed size during iteration".  Forty switches, the
        reader looking throughout; before the registry was published whole,
        the reader saw a half-done switch on every run (2026-12-01).
        """
        # Arrange
        root = tmp_path / "root"
        configs = {}
        for cfg_name in ("rig", "other"):
            cfg_path = _write_cfg(root, cfg_name)
            for letter in "ab":
                name = f"{cfg_name}_{letter}"
                _write_plugin(cfg_path.parent / "plugin", f"{name}.py", _command_plugin(name))
            configs[cfg_name] = cfg_path
        ours = {f"{cfg_name}_{letter}" for cfg_name in configs for letter in "ab"}
        engine, _ = _build(root, str(configs["rig"]))
        engine.fire_lifecycle("on_app_start")
        seen: set[frozenset[str]] = set()
        errors: list[str] = []
        stop = threading.Event()

        def read() -> None:
            """Note which of our plugins each look finds, until told to stop."""
            while not stop.is_set():
                try:
                    seen.add(frozenset(name for name in engine.commands if name in ours))
                except RuntimeError as e:
                    errors.append(repr(e))
                    return
                # Hand the interpreter back: with a GIL, a reader that never
                # lets go slows each switch to the 15 ms the GIL takes to change hands.
                time.sleep(0)

        reader = threading.Thread(target=read, daemon=True)
        reader.start()

        # Act
        try:
            for _ in range(20):
                for cfg_name in ("other", "rig"):
                    cfg_path = configs[cfg_name]
                    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                    engine.replace_cfg(cfg, str(cfg_path))
                    engine.ctx.config_path = str(cfg_path)
                    engine.fire_lifecycle("on_config_load")
        finally:
            stop.set()
            reader.join(timeout=10)

        # Assert
        whole = {frozenset({"rig_a", "rig_b"}), frozenset({"other_a", "other_b"})}
        assert errors == [], "a reader never fails on a registry changing under it"
        half_done = sorted(sorted(names) for names in seen - whole)
        assert half_done == [], f"a reader saw a switch half done: {half_done}"
        assert seen == whole, "the reader saw both configs, so it read while the switches ran"

    def test_resolve_is_idempotent(self, rig):
        """Resolving twice replaces the folder layers rather than accumulating duplicates."""
        # Arrange
        root, config_path = rig
        _write_plugin(config_path.parent / "plugin", "full.py", _full_plugin("full"))
        engine, _ = _build(root, str(config_path))
        engine.fire_lifecycle("on_app_start")
        before = (
            len(engine.commands),
            len(engine.registry.transforms),
            len(engine.directives),
            len(engine.registry.lifecycle_hooks),
        )

        # Act
        engine.fire_lifecycle("on_app_start")

        # Assert
        after = (
            len(engine.commands),
            len(engine.registry.transforms),
            len(engine.directives),
            len(engine.registry.lifecycle_hooks),
        )
        assert after == before, "a second resolution replaces, never accumulates"


class TestGateAndReporting:
    def test_trusted_only_loads_builtins_only(self, rig):
        """Trusted-only mode skips both folder layers and prints its notice just once."""
        # Arrange
        root, config_path = rig
        _write_plugin(root / "plugin", "hello.py", _command_plugin("hello"))
        _write_plugin(config_path.parent / "plugin", "hi.py", _command_plugin("hi"))
        engine, output = _build(root, str(config_path), trusted_only=True)

        # Act
        engine.fire_lifecycle("on_app_start")
        engine.fire_lifecycle("on_config_load")

        # Assert
        assert "hello" not in engine.commands and "hi" not in engine.commands, (
            "neither folder is read under the trusted-only policy"
        )
        notices = [text for text, _ in output if text.startswith("TERMAPY_TRUSTED_PLUGINS_ONLY")]
        assert len(notices) == 1, "the notice shows once per engine, not once per resolution"

    def test_oneshot_suppresses_load_lines_not_errors(self, rig):
        """Oneshot runs hide load lines but still report a broken plugin's error."""
        # Arrange
        root, config_path = rig
        _write_plugin(config_path.parent / "plugin", "good.py", _command_plugin("good"))
        _write_plugin(config_path.parent / "plugin", "broken.py", "raise RuntimeError('boom')\n")
        engine, output = _build(root, str(config_path), oneshot=True)

        # Act
        engine.fire_lifecycle("on_app_start")

        # Assert
        assert "good" in engine.commands, "the good sibling still loads"
        assert _report_titles(output) == [], "no load table under --run / --exec"
        expected = (
            f"Plugin error: broken.py: RuntimeError: boom{diag_log.traceback_note()}",
            "red",
        )
        assert expected in output, "an error is never silent, and it names its type"
        assert ("rig", "plugin/good.py") in _rows(engine), "the rows are kept all the same"

    def test_skipped_file_reported(self, rig):
        """A plugin file that exports nothing is reported as skipped, not silently ignored."""
        # Arrange
        root, config_path = rig
        _write_plugin(config_path.parent / "plugin", "noop.py", "X = 1\n")
        engine, output = _build(root, str(config_path))

        # Act
        engine.fire_lifecycle("on_app_start")

        # Assert
        expected = ("Skipped noop.py - nothing exported (see plugin docs)", "yellow")
        assert expected in output, "a file with nothing to register is reported"


@pytest.mark.rule("load-report-one-table")
class TestLoadReport:
    """The plugin rows, the printed table and /cfg.loaded."""

    def test_row_names_what_the_file_registered(self, rig):
        """A plugin row lists each kind its file registered, and counts them."""
        # Arrange
        root, config_path = rig
        _write_plugin(config_path.parent / "plugin", "full.py", _full_plugin("full"))
        engine, _ = _build(root, str(config_path))

        # Act
        engine.fire_lifecycle("on_app_start")

        # Assert
        (actual,) = engine.load_report.records
        expected_detail = {
            "commands": ["full"],
            "transforms": ["full_x"],
            "directives": ["full_d"],
            "converters": [],
            "hooks": ["on_app_start", "on_config_load"],
        }
        assert actual["detail"] == expected_detail, "every export, by kind"
        assert actual["count"] == 5, "the count is everything registered"
        assert actual["name"] == "full", "the row is named for the module"
        assert actual["error"] == "", "it loaded"

    def test_broken_and_empty_files_are_error_rows(self, rig):
        """A file that raised, or exported nothing, is a row carrying why."""
        # Arrange
        root, config_path = rig
        _write_plugin(config_path.parent / "plugin", "broken.py", "raise RuntimeError('boom')\n")
        _write_plugin(config_path.parent / "plugin", "noop.py", "X = 1\n")
        engine, _ = _build(root, str(config_path))

        # Act
        engine.fire_lifecycle("on_app_start")

        # Assert
        actual = {record["file"]: record["error"] for record in engine.load_report.records}
        expected = {"plugin/broken.py": "RuntimeError: boom", "plugin/noop.py": "nothing exported"}
        assert actual == expected, "an agent that never saw the startup lines learns both"

    def test_app_owned_name_is_left_out_of_the_row(self, rig):
        """A command the frontend owns is skipped, so the row does not claim it."""
        # Arrange
        root, config_path = rig
        _write_plugin(config_path.parent / "plugin", "hello.py", _command_plugin("hello"))
        engine, _ = _build(root, str(config_path))
        engine.register_hook(
            Command(name="hello", help="app", handler=lambda ctx, args: CmdResult.ok(value="app")),
            source="app",
        )

        # Act
        engine.fire_lifecycle("on_app_start")

        # Assert
        (actual,) = engine.load_report.records
        assert actual["detail"]["commands"] == [], "the skipped command is not listed"
        assert actual["count"] == 0, "nor counted"

    def test_second_load_replaces_the_rows(self, rig):
        """Loading twice leaves one set of rows, and each pass prints its own table."""
        # Arrange
        root, config_path = rig
        _write_plugin(config_path.parent / "plugin", "hi.py", _command_plugin("hi"))
        engine, output = _build(root, str(config_path))

        # Act
        engine.fire_lifecycle("on_app_start")
        engine.fire_lifecycle("on_config_load")

        # Assert
        assert _rows(engine) == [("rig", "plugin/hi.py")], "replaced, never appended"
        assert _report_titles(output) == ["Loaded - 1 file", "Loaded - 1 file"], (
            "one table per load"
        )

    def test_repeated_loads_stay_bounded(self, rig):
        """Many config loads with no reader hold one load's rows, not a history."""
        # Arrange
        root, config_path = rig
        _write_plugin(config_path.parent / "plugin", "hi.py", _command_plugin("hi"))
        engine, _ = _build(root, str(config_path))

        # Act
        for _ in range(50):
            engine.fire_lifecycle("on_config_load")

        # Assert
        assert len(engine.load_report.records) == 1, "the report is the last load only"

    def test_nothing_loaded_prints_nothing(self, rig):
        """With no plugin, symbol or device file there is no table at all."""
        # Arrange
        root, config_path = rig
        engine, output = _build(root, str(config_path))

        # Act
        engine.fire_lifecycle("on_app_start")

        # Assert
        assert _report_titles(output) == [], "an empty report is not printed"

    def test_other_events_leave_the_report_alone(self, rig):
        """Only a config load replaces the rows; a connect or a script does not."""
        # Arrange
        root, config_path = rig
        _write_plugin(config_path.parent / "plugin", "hi.py", _command_plugin("hi"))
        engine, _ = _build(root, str(config_path))
        engine.fire_lifecycle("on_app_start")
        expected = engine.load_report.records

        # Act
        engine.fire_lifecycle("on_connect")
        engine.fire_lifecycle("on_script_start")

        # Assert
        assert engine.load_report.records == expected, "the rows are the config load's"

    def test_cfg_loaded_answers_with_the_rows(self, rig):
        """/cfg.loaded returns the report's rows as data and the startup table as prose."""
        # Arrange
        root, config_path = rig
        _write_plugin(root / "plugin", "hello.py", _command_plugin("hello"))
        engine, output = _build(root, str(config_path))
        engine.ctx.internal.load_report = lambda: engine.load_report.records
        engine.fire_lifecycle("on_app_start")
        startup = list(output)
        output.clear()

        # Act
        result = engine.dispatch("cfg.loaded")

        # Assert
        assert result.success, result.error
        assert result.data == engine.load_report.records, "data is the rows themselves"
        assert result.value == len(engine.load_report.records), "the value is the row count"
        assert output == startup, "the command prints exactly the startup table"

    @pytest.mark.rule("prestart-before-start")
    def test_folder_prestart_hook_is_skipped_with_a_warning(self, rig):
        """A folder plugin loads after pre-start, so its on_app_prestart is refused aloud."""
        # Arrange
        root, config_path = rig
        source = _command_plugin("early") + "\n\ndef on_app_prestart(ctx):\n    pass\n"
        _write_plugin(config_path.parent / "plugin", "early.py", source)
        engine, output = _build(root, str(config_path))

        # Act
        engine.fire_lifecycle("on_app_start")

        # Assert
        actual = [hook.name for hook in engine.registry.lifecycle_hooks if hook.plugin == "early"]
        assert actual == [], "the folder plugin's hook is never registered"
        expected = (
            "Skipped on_app_prestart in early.py from rig - "
            "folder plugins load after pre-start (use on_app_start)",
            "yellow",
        )
        assert expected in output, "a hook that could never fire is not dropped silently"
        (row,) = engine.load_report.records
        assert row["detail"]["hooks"] == [], "and the row does not claim it"
        assert row["detail"]["commands"] == ["early"], "the rest of the file still loads"


class TestQuietStart:
    """quiet_start: the load table goes to the session log, problems stay on screen."""

    @staticmethod
    def _quiet(engine) -> list[str]:
        """Turn quiet_start on and capture what reaches the session log."""
        logged: list[str] = []
        engine.ctx.cfg["quiet_start"] = True
        engine.ctx.io.log = lambda prefix, text: logged.append(text)
        return logged

    def test_the_table_goes_to_the_log_not_the_screen(self, rig):
        """Quiet keeps the whole table, in the log, and prints none of it."""
        # Arrange
        root, config_path = rig
        _write_plugin(config_path.parent / "plugin", "hi.py", _command_plugin("hi"))
        engine, output = _build(root, str(config_path))
        logged = self._quiet(engine)

        # Act
        engine.fire_lifecycle("on_app_start")

        # Assert
        assert _report_titles(output) == [], "nothing of the table on screen"
        assert "Loaded - 1 file" in logged, "the table is in the log"
        assert any("plugin/hi.py" in text for text in logged), "rows and all"

    def test_a_broken_plugin_still_reaches_the_screen(self, rig):
        """Quiet hides success, never a failure: the error prints as it always did."""
        # Arrange
        root, config_path = rig
        _write_plugin(config_path.parent / "plugin", "broken.py", "raise RuntimeError('boom')\n")
        engine, output = _build(root, str(config_path))
        self._quiet(engine)

        # Act
        engine.fire_lifecycle("on_app_start")

        # Assert
        expected = (
            f"Plugin error: broken.py: RuntimeError: boom{diag_log.traceback_note()}",
            "red",
        )
        assert expected in output, "an error is never silent"

    def test_a_cfg_without_the_key_starts_quiet(self, rig):
        """A cfg dict with no quiet_start key behaves like a loaded one: quiet."""
        # Arrange
        root, config_path = rig
        _write_plugin(config_path.parent / "plugin", "hi.py", _command_plugin("hi"))
        engine, output = _build(root, str(config_path))
        del engine.ctx.cfg["quiet_start"]

        # Act
        engine.fire_lifecycle("on_app_start")

        # Assert
        assert _report_titles(output) == [], "the default is quiet"
