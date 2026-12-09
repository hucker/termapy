"""Tests for the namespaced PluginContext handles.

After Phase 3, ``PluginContext`` has no flat fields -- every
host-provided callable lives on its capability-domain handle
(``ctx.io``, ``ctx.serial``, ``ctx.fs``, ``ctx.ui``, ``ctx.internal``).
These tests verify that:

  - Every PluginContext gets the 5 handles by default (no None).
  - Hosts can wire callables into a handle and they reach the right
    namespace.
  - Capability-gated methods on UIHandle and FilesystemHandle raise
    :class:`MissingCapability` when the host's CapabilitySet doesn't
    advertise the required flag.
  - PluginContext.__post_init__ correctly threads the capabilities
    snapshot into ``ctx.fs`` and ``ctx.ui`` so the gates fire on
    the right CapabilitySet.
  - IOHandle.result/output/status route through the live
    ``ctx.output_level`` so per-call ``--silent`` / ``cmd.quiet``
    overrides take effect.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from termapy.folders import CAP, FOLDERS, PROF, PROTO, RUN, SS
from termapy.plugins import (
    CapabilitySet,
    FilesystemHandle,
    InternalHandle,
    IOHandle,
    MissingCapability,
    PluginContext,
    SerialHandle,
    UIHandle,
)


@pytest.fixture
def ctx_with_capture():
    """PluginContext with output capture lists for assertion."""
    output = []
    markup = []
    log = []

    ctx = PluginContext(
        io=IOHandle(
            _write=lambda text, color="dim": output.append((text, color)),
            _write_markup=lambda text: markup.append(text),
            log=lambda prefix, text: log.append((prefix, text)),
        ),
        capabilities=CapabilitySet(
            confirm_dialog=True,
            screen_capture=True,
            tui_mode=True,
            gui_apps=True,
            block_until=True,
        ),
    )
    return ctx, output, markup, log


class TestHandlesAreAttached:
    """Every PluginContext gets default handles even with no kwargs."""

    def test_default_handles_are_real_instances(self):
        """A bare PluginContext gets all five handles, so plugins never need a None check."""
        ctx = PluginContext()
        assert isinstance(ctx.io, IOHandle), "ctx.io is an IOHandle"
        assert isinstance(ctx.serial, SerialHandle), "ctx.serial is a SerialHandle"
        assert isinstance(ctx.fs, FilesystemHandle), "ctx.fs is a FilesystemHandle"
        assert isinstance(ctx.ui, UIHandle), "ctx.ui is a UIHandle"
        assert isinstance(ctx.internal, InternalHandle), "ctx.internal is an InternalHandle"


@pytest.mark.rule("prefix-never-hardcoded")
class TestPrefixProperty:
    """ctx.prefix derives the REPL prefix live from cfg."""

    def test_defaults_to_slash(self):
        """With no cmd_prefix in cfg the REPL prefix falls back to /."""
        actual = PluginContext().prefix
        assert actual == "/", "default prefix is /"

    def test_reads_cmd_prefix_from_cfg(self):
        """A custom cmd_prefix in cfg is what ctx.prefix reports, read live."""
        actual = PluginContext(cfg={"cmd_prefix": "!"}).prefix
        assert actual == "!", "prefix reflects cfg cmd_prefix"


class TestIOHandle:
    """IOHandle delegates to wired callables and respects output level."""

    def test_write_delegates_to_wired_callable(self, ctx_with_capture):
        """The raw write primitive passes text and color straight to the host callable."""
        ctx, output, _, _ = ctx_with_capture
        ctx.io._write("hello", "green")
        actual = output
        expected = [("hello", "green")]
        assert actual == expected, "write goes to the wired callable"

    def test_write_markup_delegates(self, ctx_with_capture):
        """The markup primitive hands the markup string to the host callable unchanged."""
        ctx, _, markup, _ = ctx_with_capture
        ctx.io._write_markup("[bold]hi[/]")
        actual = markup
        expected = ["[bold]hi[/]"]
        assert actual == expected, "write_markup goes to the wired callable"

    def test_log_delegates(self, ctx_with_capture):
        """ctx.io.log forwards each prefix/text pair to the host log, in call order."""
        ctx, _, _, log = ctx_with_capture
        ctx.io.log(">", "out")
        ctx.io.log("<", "in")
        actual = log
        expected = [(">", "out"), ("<", "in")]
        assert actual == expected, "log goes to the wired callable"

    def test_result_routes_via_output_level(self, ctx_with_capture):
        """At quiet level result() still writes -- results are the last thing to go."""
        # Arrange -- output_level=quiet means result() shows
        ctx, output, _, _ = ctx_with_capture
        ctx.ns("flags")["output_level"] = "quiet"

        # Act
        ctx.io.result("ok", "green")

        # Assert
        actual = output
        expected = [("ok", "green")]
        assert actual == expected, "result writes when level >= quiet"

    def test_result_suppressed_at_silent_level(self, ctx_with_capture):
        """At silent level result() writes nothing, so --silent really means silent."""
        ctx, output, _, _ = ctx_with_capture
        ctx.ns("flags")["output_level"] = "silent"
        ctx.io.result("hidden")
        actual = output
        expected = []
        assert actual == expected, "result is suppressed at silent"

    def test_status_only_at_verbose(self, ctx_with_capture):
        """status() is hidden at normal and shown at verbose, keeping chatter opt-in."""
        ctx, output, _, _ = ctx_with_capture
        # quiet/normal: hidden
        ctx.ns("flags")["output_level"] = "normal"
        ctx.io.status("normal-hidden")
        # verbose: shown
        ctx.ns("flags")["output_level"] = "verbose"
        ctx.io.status("verbose-shown")
        actual = output
        expected = [("verbose-shown", "dim")]
        assert actual == expected, "status only fires at verbose"

    def test_per_call_level_override(self, ctx_with_capture):
        """A per-call _call_level outranks the global output level for that call."""
        ctx, output, _, _ = ctx_with_capture
        # Global level: silent.  Per-call override: normal.
        ctx.ns("flags")["output_level"] = "silent"
        ctx._call_level = "normal"
        ctx.io.result("via-override", "green")
        actual = output
        expected = [("via-override", "green")]
        assert actual == expected, "per-call _call_level wins over global"


class TestSerialHandle:
    """SerialHandle delegates to wired callables and provides ctx managers."""

    @pytest.mark.rule("tx-text-one-path")
    def test_send_writes_the_line_with_the_contexts_ending(self):
        """ctx.serial.send writes the text, the context's line ending added and encoded, through write."""
        written: list[bytes] = []
        ctx = PluginContext(
            serial=SerialHandle(write=written.append),
            cfg={"eol": "\r\n", "encoding": "utf-8"},
        )
        ctx.serial.send("AT+VER")
        actual = written
        expected = [b"AT+VER\r\n"]
        assert actual == expected, "one write, the eol read from the context's cfg"

    def test_io_context_manager_calls_claim_and_release(self):
        """serial.io() claims the port before the block and releases it after."""
        events = []
        ctx = PluginContext(
            serial=SerialHandle(
                claim=lambda: events.append("claim"),
                release=lambda: events.append("release"),
            ),
        )
        with ctx.serial.io():
            events.append("inside")
        actual = events
        expected = ["claim", "inside", "release"]
        assert actual == expected, "io() claims, yields, releases"

    def test_io_releases_on_exception(self):
        """An exception inside serial.io() still releases the port claim."""
        events = []
        ctx = PluginContext(
            serial=SerialHandle(
                claim=lambda: events.append("claim"),
                release=lambda: events.append("release"),
            ),
        )
        with pytest.raises(RuntimeError):
            with ctx.serial.io():
                events.append("inside")
                raise RuntimeError("boom")
        actual = events
        expected = ["claim", "inside", "release"]
        assert actual == expected, "release fires even on exception"

    def test_rx_observer_register_and_release(self):
        """rx_observer() registers the callback on entry and removes the same one on exit."""
        registered = []
        ctx = PluginContext(
            serial=SerialHandle(
                _add_rx_observer=lambda cb: registered.append(("add", cb)),
                _remove_rx_observer=lambda cb: registered.append(("remove", cb)),
            ),
        )

        def cb(data):
            return None

        with ctx.serial.rx_observer(cb):
            assert registered == [("add", cb)], "added on enter"
        actual = registered
        expected = [("add", cb), ("remove", cb)]
        assert actual == expected, "removed on exit"


class TestFilesystemHandle:
    """FilesystemHandle answers every FOLDERS row under the config's folder and gates open_file on gui_apps."""

    @pytest.mark.rule("reads-never-write")
    @pytest.mark.parametrize("spec", FOLDERS, ids=lambda spec: spec.name)
    def test_every_folder_is_its_row_and_asking_creates_nothing(self, tmp_path, spec):
        """Each FOLDERS row is ctx.fs.folder(name) and resolve's folder under the config's folder; neither creates it."""
        # Arrange
        config_folder = tmp_path / "rig"
        config_folder.mkdir()
        ctx = PluginContext(config_path=str(config_folder / "rig.cfg"))

        # Act
        actual_folder = ctx.fs.folder(spec.name)
        actual_file = ctx.fs.resolve("x.txt", spec.name)

        # Assert
        assert actual_folder == config_folder / spec.name, "the row's folder in the config's"
        expected_file = (config_folder / spec.name / "x.txt").resolve()
        assert actual_file == expected_file, "resolve takes every row"
        assert list(config_folder.iterdir()) == [], "a lookup returns a location, creating nothing"

    def test_the_named_folders_are_their_rows(self, tmp_path):
        """The five named shorthands are folder() of the SS, RUN, PROTO, CAP and PROF rows."""
        # Arrange
        ctx = PluginContext(config_path=str(tmp_path / "rig" / "rig.cfg"))

        # Act
        actual = (
            ctx.fs.ss_dir,
            ctx.fs.scripts_dir,
            ctx.fs.proto_dir,
            ctx.fs.cap_dir,
            ctx.fs.prof_dir,
        )

        # Assert
        expected = tuple(tmp_path / "rig" / name for name in (SS, RUN, PROTO, CAP, PROF))
        assert actual == expected

    def test_the_folders_follow_the_config_path(self, tmp_path):
        """Setting ctx.config_path, the one value a config switch sets, moves every folder."""
        # Arrange
        ctx = PluginContext(config_path=str(tmp_path / "first" / "first.cfg"))

        # Act
        ctx.config_path = str(tmp_path / "second" / "second.cfg")

        # Assert
        actual = {spec.name: ctx.fs.folder(spec.name) for spec in FOLDERS}
        expected = {spec.name: tmp_path / "second" / spec.name for spec in FOLDERS}
        assert actual == expected, "no folder stays on the first config"

    def test_with_no_config_every_folder_is_the_working_folder(self):
        """With no config loaded every folder is the working folder, '.'."""
        # Act
        actual = {PluginContext().fs.folder(spec.name) for spec in FOLDERS}

        # Assert
        assert actual == {Path(".")}

    def test_a_name_the_table_does_not_hold_is_refused(self):
        """A folder FOLDERS does not hold, the old 'scripts' among them, is a ValueError, never a guessed path."""
        # Act / Assert
        with pytest.raises(ValueError, match="Unknown folder: 'scripts'"):
            PluginContext().fs.folder("scripts")

    def test_open_file_raises_without_gui_apps(self):
        """Without gui_apps, open_file raises MissingCapability and never calls the impl."""
        opened = []
        ctx = PluginContext(
            fs=FilesystemHandle(_open_file_impl=lambda path: opened.append(path)),
            capabilities=CapabilitySet(),  # no gui_apps
        )
        with pytest.raises(MissingCapability) as excinfo:
            ctx.fs.open_file("/tmp/foo")
        assert "gui_apps" in str(excinfo.value), "error names the missing capability"
        assert opened == [], "underlying open_file was not called"

    def test_open_file_works_with_gui_apps(self):
        """With gui_apps granted, open_file reaches the host impl with the path."""
        opened = []
        ctx = PluginContext(
            fs=FilesystemHandle(_open_file_impl=lambda path: opened.append(path)),
            capabilities=CapabilitySet(gui_apps=True),
        )
        ctx.fs.open_file("/tmp/foo")
        actual = opened
        expected = ["/tmp/foo"]
        assert actual == expected, "gated method called the underlying impl"

    def test_reveal_file_raises_without_gui_apps(self):
        """Without gui_apps, reveal_file raises MissingCapability naming it and never calls the impl."""
        revealed = []
        ctx = PluginContext(
            fs=FilesystemHandle(_reveal_file_impl=lambda path: revealed.append(path)),
            capabilities=CapabilitySet(),  # no gui_apps
        )
        with pytest.raises(MissingCapability) as excinfo:
            ctx.fs.reveal_file("/tmp/foo")
        assert "reveal_file requires gui_apps" in str(excinfo.value), "names method and capability"
        assert revealed == [], "underlying reveal was not called"

    def test_reveal_file_works_with_gui_apps(self):
        """With gui_apps granted, reveal_file reaches the host impl with the path."""
        revealed = []
        ctx = PluginContext(
            fs=FilesystemHandle(_reveal_file_impl=lambda path: revealed.append(path)),
            capabilities=CapabilitySet(gui_apps=True),
        )
        ctx.fs.reveal_file("/tmp/foo")
        assert revealed == ["/tmp/foo"], "gated method called the underlying impl"


class TestInternalHandleGating:
    """``ctx.internal.edit_file`` refuses at run time without file_editor, as the fs and ui doors do."""

    def test_edit_file_raises_without_file_editor(self):
        """Without file_editor, edit_file raises MissingCapability naming it and never calls the impl."""
        edited = []
        ctx = PluginContext(
            internal=InternalHandle(_edit_file_impl=lambda path: edited.append(path)),
            capabilities=CapabilitySet(gui_apps=True),  # a desktop alone is not an editor
        )
        with pytest.raises(MissingCapability) as excinfo:
            ctx.internal.edit_file(Path("/tmp/foo.run"))
        assert "edit_file requires file_editor" in str(excinfo.value), "names method and capability"
        assert edited == [], "underlying editor was not called"

    def test_edit_file_works_with_file_editor(self):
        """With file_editor granted, edit_file reaches the host impl with the path."""
        edited = []
        ctx = PluginContext(
            internal=InternalHandle(_edit_file_impl=lambda path: edited.append(path)),
            capabilities=CapabilitySet(file_editor=True),
        )
        ctx.internal.edit_file(Path("/tmp/foo.run"))
        assert edited == [Path("/tmp/foo.run")], "gated method called the underlying impl"

    def test_sync_reaches_the_internal_handle(self):
        """A host that assigns ctx.capabilities later and syncs moves the edit_file gate with it."""
        ctx = PluginContext(internal=InternalHandle(_edit_file_impl=lambda path: None))
        ctx.capabilities = CapabilitySet(file_editor=True)
        ctx.sync_capabilities()
        assert ctx.internal.capabilities.file_editor is True, "the snapshot followed the assignment"


class TestUIHandleGating:
    """Every gated UIHandle method raises MissingCapability without the right flag."""

    def test_confirm_raises_without_capability(self):
        """confirm() without confirm_dialog raises and names that capability."""
        ctx = PluginContext()
        with pytest.raises(MissingCapability) as excinfo:
            ctx.ui.confirm("Are you sure?")
        assert "confirm_dialog" in str(excinfo.value), "names the capability"

    def test_screenshot_raises_without_capability(self):
        """screenshot() without screen_capture raises and names that capability."""
        ctx = PluginContext()
        with pytest.raises(MissingCapability) as excinfo:
            ctx.ui.screenshot("/tmp/x.png")
        assert "screen_capture" in str(excinfo.value), "names the capability"

    def test_export_screenshot_raises_without_capability(self):
        """export_screenshot() without screen_capture raises and names that capability."""
        ctx = PluginContext()
        with pytest.raises(MissingCapability) as excinfo:
            ctx.ui.export_screenshot()
        assert "screen_capture" in str(excinfo.value), "names the capability"

    def test_exit_app_is_not_gated(self):
        """exit_app is deliberately ungated; gating happens at dispatch via Command.needs."""
        # ctx.ui.exit_app is intentionally NOT gated -- the underlying
        # impl is a no-op in CLI/MCP and a real exit in TUI.  Plugins
        # gate via Command.needs=CapabilitySet(interactive=True) at the
        # dispatcher level instead.
        called = []
        ctx = PluginContext(ui=UIHandle(_exit_app_impl=lambda: called.append(True)))
        ctx.ui.exit_app()
        actual = called
        expected = [True]
        assert actual == expected, "exit_app calls through unconditionally"

    def test_gated_method_works_with_capability(self):
        """With the capability granted, confirm() returns the impl's answer."""
        confirms = []
        ctx = PluginContext(
            ui=UIHandle(_confirm_impl=lambda msg: confirms.append(msg) or True),
            capabilities=CapabilitySet(confirm_dialog=True),
        )
        result = ctx.ui.confirm("Delete?")
        assert result is True, "gated method returned the underlying value"
        assert confirms == ["Delete?"], "underlying confirm was called with the message"


class TestPostInitWiring:
    """PluginContext.__post_init__ threads ctx state into handles."""

    def test_io_output_level_fn_reads_ctx_level(self):
        """ctx.io sees later changes to the ctx output level, not a construction snapshot."""
        # Build a ctx where io's output_level_fn should reflect ctx.output_level
        ctx = PluginContext()
        ctx.ns("flags")["output_level"] = "verbose"
        actual = ctx.io.output_level_fn()
        expected = "verbose"
        assert actual == expected, "io reads the live ctx output_level"

    def test_fs_capabilities_match_ctx_capabilities(self):
        """ctx.fs gates on the context's CapabilitySet, threaded in by __post_init__."""
        caps = CapabilitySet(gui_apps=True)
        ctx = PluginContext(capabilities=caps)
        actual = ctx.fs.capabilities
        expected = caps
        assert actual == expected, "fs capabilities snapshot matches ctx"

    def test_ui_capabilities_match_ctx_capabilities(self):
        """ctx.ui gates on the context's CapabilitySet, threaded in by __post_init__."""
        caps = CapabilitySet(confirm_dialog=True)
        ctx = PluginContext(capabilities=caps)
        actual = ctx.ui.capabilities
        expected = caps
        assert actual == expected, "ui capabilities snapshot matches ctx"
