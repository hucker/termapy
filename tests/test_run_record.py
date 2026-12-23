"""Tests for /run.record -- session capture to a .run file.

Covers:

- Start writes successful commands; failed dispatches and
  ``/run.record`` itself are skipped.
- Refuse-if-exists (mode="x" exclusive create).
- Refuse a second start while one is active.
- Stop without active recording is an error.
- Auto-`.run` suffix; reject wrong suffixes.
- Reject paths with separators (bare filename only) and names some OS
  refuses (a device name, a reserved character).
- Flush after each write: kill the process and the recorded
  lines are still on disk.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from termapy.builtins.commands import _run_record
from termapy.plugins import CapabilitySet
from termapy.repl import ReplEngine


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Minimal engine + scripts_dir wired to the temp tree.

    Also clears the recorder's module-level state before AND after
    each test so a leaked observer from one test can't contaminate
    the next.  This matters because the recorder is a singleton --
    state lives at module scope.
    """
    cfg = {"port": "COM4", "baud_rate": 115200, "eol": "\r"}
    config_path = tmp_path / "cfg" / "test.cfg"
    config_path.parent.mkdir()
    config_path.write_text(json.dumps(cfg))
    scripts_dir = config_path.parent / "run"
    scripts_dir.mkdir()
    for sub in ("plugin", "ss"):
        (config_path.parent / sub).mkdir(exist_ok=True)

    output: list = []
    eng = ReplEngine(
        cfg,
        str(config_path),
        lambda t, c=None: output.append((t, c)),
    )
    flags = eng.ctx.ns("flags")
    flags["echo"] = True
    flags["output_level"] = "verbose"
    # The internal handle the recorder reaches for is on ctx.internal;
    # wire the observer to the underlying repl method so the
    # builtin sees a configured host (TerminalHost normally does
    # this, but this test bypasses TerminalHost).
    eng.ctx.internal.add_post_dispatch_observer = eng.add_post_dispatch_observer
    # The engine's own context has no config: name this one, as a
    # frontend does, and ctx.fs's folders follow it.
    eng.ctx.config_path = str(config_path)
    # A person's session: recording writes a .run file, which needs edit_files.
    eng.ctx.capabilities = CapabilitySet(edit_files=True)

    # Ensure the recorder starts each test idle (defensive against
    # leaks from prior tests in the same session).
    if _run_record._active is not None:
        _run_record._active.file.close()
        _run_record._active = None

    yield eng, scripts_dir, output

    # Clean up after the test too -- the recorder is module-level
    # singleton state.
    if _run_record._active is not None:
        try:
            _run_record._active.file.close()
        except Exception:
            pass
        _run_record._active = None


class TestStartStop:
    @pytest.mark.rule("REC-REPLAY")
    def test_start_records_successful_dispatches(self, env):
        """Each successful command lands as one line; the start and stop calls are left out."""
        # Arrange
        eng, scripts_dir, _ = env

        # Act
        start = eng.dispatch("run.record session_a")
        eng.dispatch("app.ver")
        eng.dispatch("app.ver")
        stop = eng.dispatch("run.record")

        # Assert
        assert start.success, "start succeeded"
        assert stop.success, "stop succeeded"
        recorded = (scripts_dir / "session_a.run").read_text(encoding="utf-8")
        # Both /app.ver lines were dispatched successfully.  Bare
        # /run.record at start AND stop should NOT appear.
        assert recorded == "/app.ver\n/app.ver\n", f"expected two /app.ver lines, got: {recorded!r}"

    @pytest.mark.rule("REC-SKIP")
    def test_failed_dispatch_is_skipped(self, env):
        """A command that fails to dispatch is not written, so replay never repeats it."""
        # Arrange
        eng, scripts_dir, _ = env

        # Act
        eng.dispatch("run.record session_b")
        eng.dispatch("definitely_not_a_command")  # unknown -> fail
        eng.dispatch("app.ver")  # success
        eng.dispatch("run.record")  # stop

        # Assert
        recorded = (scripts_dir / "session_b.run").read_text(encoding="utf-8")
        assert recorded == "/app.ver\n", (
            "failed dispatch should be skipped; only successful /app.ver kept"
        )

    @pytest.mark.rule("REC-SKIP")
    def test_run_record_itself_never_recorded(self, env):
        """Every spelling of /run.record, odd whitespace included, is kept out of the file."""
        # Arrange
        eng, scripts_dir, _ = env

        # Act -- mix /run.record forms to verify the filter catches
        # all variants.
        eng.dispatch("run.record session_c")
        eng.dispatch("app.ver")
        eng.dispatch("  run.record   foo  ")  # weird whitespace
        eng.dispatch("app.ver")
        eng.dispatch("run.record")

        # Assert
        recorded = (scripts_dir / "session_c.run").read_text(encoding="utf-8")
        assert "run.record" not in recorded, "recorder must filter out /run.record in every form"
        assert recorded.count("/app.ver\n") == 2, "both /app.ver lines preserved"

    def test_stop_message_reports_count_and_path(self, env):
        """Stopping reports how many commands were recorded and the file they went to."""
        # Arrange
        eng, scripts_dir, output = env

        # Act
        eng.dispatch("run.record session_d")
        eng.dispatch("app.ver")
        eng.dispatch("app.ver")
        eng.dispatch("app.ver")
        eng.dispatch("run.record")

        # Assert
        texts = " ".join(t for t, _ in output)
        assert "Recorded 3 commands" in texts, "stop message reports the count"
        assert "session_d.run" in texts, "stop message includes the path"


class TestRefusal:
    @pytest.mark.rule("REC-EXISTING")
    def test_refuse_if_file_exists(self, env):
        """An existing .run file is never clobbered, and the refusal leaves no recording on."""
        # Arrange
        eng, scripts_dir, _ = env
        (scripts_dir / "existing.run").write_text("# pre-existing\n")

        # Act
        result = eng.dispatch("run.record existing")

        # Assert
        assert not result.success, "refuses to clobber existing file"
        assert "exists" in result.error.lower(), f"error mentions 'exists', got: {result.error!r}"
        assert "Delete it or pick a new name" in result.error, "the refusal says what to do"
        # Recorder must not be active after refusal.
        assert _run_record.is_active() is False, "no recording activated after refusal"
        # Pre-existing file is untouched.
        assert (scripts_dir / "existing.run").read_text(
            encoding="utf-8",
        ) == "# pre-existing\n", "existing file content preserved"

    def test_refuse_second_start_while_active(self, env):
        """A second start is refused while recording, and the first one keeps going."""
        # Arrange
        eng, scripts_dir, _ = env
        eng.dispatch("run.record first_session")

        # Act
        result = eng.dispatch("run.record second_session")

        # Assert
        assert not result.success, "second start refused"
        assert "already recording" in result.error.lower(), "error mentions 'already recording'"
        # Original recording still active.
        assert _run_record.is_active() is True, "first recording continues"

    def test_stop_without_active_recording_fails(self, env):
        """A bare /run.record with nothing recording is an error naming the idle state."""
        # Arrange
        eng, _, _ = env

        # Act
        result = eng.dispatch("run.record")

        # Assert
        assert not result.success, "stop without active fails"
        assert "not recording" in result.error.lower(), "error names the state"


class TestFilenameHandling:
    @pytest.mark.rule("file-name-default-ext")
    def test_auto_appends_run_suffix(self, env):
        """A bare name gets .run appended so the file shows up as a runnable script."""
        # Arrange
        eng, scripts_dir, _ = env

        # Act
        eng.dispatch("run.record sans_suffix")
        eng.dispatch("run.record")

        # Assert
        assert (scripts_dir / "sans_suffix.run").is_file(), "filename without .run gets the suffix"

    def test_rejects_wrong_suffix(self, env):
        """A non-.run suffix is refused with an explanation, and no file is created."""
        # Arrange
        eng, scripts_dir, _ = env

        # Act
        result = eng.dispatch("run.record session.txt")

        # Assert
        assert not result.success, ".txt suffix rejected"
        assert ".run" in result.error.lower(), "error explains the .run requirement"
        assert not (scripts_dir / "session.txt").exists(), "no file created on refusal"

    def test_rejects_path_separators(self, env):
        """Only a bare filename is accepted; a subfolder path is refused."""
        # Arrange
        eng, _, _ = env

        # Act -- bare filename only; subfolder paths are out of scope.
        result = eng.dispatch("run.record sub/dir/foo")

        # Assert
        assert not result.success, "path with / refused"
        assert "filename" in result.error.lower() or "path" in result.error.lower(), (
            "error explains why"
        )

    @pytest.mark.rule("names-portable")
    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("nul", "Name is reserved, a device name on Windows: nul.run"),
            ("COM1", "Name is reserved, a device name on Windows: COM1.run"),
            ("what?", "Name may not contain '?': what?.run"),
        ],
    )
    def test_a_name_some_os_refuses_is_refused(self, env, name, expected):
        """A device name or a reserved character fails on every OS, before a file is made or recording starts."""
        # Arrange
        eng, scripts_dir, _ = env

        # Act
        result = eng.dispatch(f"run.record {name}")

        # Assert
        assert (result.success, result.error) == (False, expected)
        assert list(scripts_dir.iterdir()) == [], "no file created on refusal"
        assert not _run_record.is_active(), "and nothing is recording"


class TestDurability:
    @pytest.mark.rule("REC-KEEP")
    def test_flush_after_each_write(self, env):
        """Lines reach disk as recorded, so a crash mid-session leaves a usable file."""
        # Arrange -- after recording two commands, the file on disk
        # contains both even though we haven't called stop.  This is
        # the "crash mid-recording leaves a usable file" guarantee.
        eng, scripts_dir, _ = env

        # Act
        eng.dispatch("run.record live_check")
        eng.dispatch("app.ver")
        eng.dispatch("app.ver")

        # Read the file mid-recording.  Without flush this would
        # likely be empty.
        on_disk = (scripts_dir / "live_check.run").read_text(
            encoding="utf-8",
        )

        # Cleanup (stop the recording so the fixture teardown is
        # clean) -- the assertion above is the real test.
        eng.dispatch("run.record")

        # Assert
        assert on_disk == "/app.ver\n/app.ver\n", (
            f"both lines flushed to disk before stop, got: {on_disk!r}"
        )


class TestIsActive:
    def test_is_active_false_when_idle(self, env):
        """The recorder reports idle when no recording has been started."""
        # Arrange / Act / Assert
        _eng, _, _ = env
        assert _run_record.is_active() is False, "no recording at fixture start"

    def test_is_active_true_during_recording(self, env):
        """is_active() follows the lifecycle: true after start, false again after stop."""
        # Arrange
        eng, _, _ = env

        # Act
        eng.dispatch("run.record state_check")

        # Assert
        assert _run_record.is_active() is True, "active after start"
        eng.dispatch("run.record")  # stop, for teardown cleanliness
        assert _run_record.is_active() is False, "idle after stop"


class TestReplay:
    @pytest.mark.rule("REC-REPLAY")
    def test_a_recording_replays_as_commands(self, cli, capsys):
        """A recorded command runs again on replay; it never goes to the device as text."""
        # Arrange
        cli.repl.dispatch_full("/run.record replay")
        cli.repl.dispatch_full("/print recorded hi")
        cli.repl.dispatch_full("/run.record")
        capsys.readouterr()

        # Act
        result = cli.repl.dispatch_full("/run replay")

        # Assert
        printed = [line.strip() for line in capsys.readouterr().out.splitlines()]
        assert result.success, f"the replay runs: {result.error}"
        assert "recorded hi" in printed, f"the replay ran /print: {printed}"

    @pytest.mark.rule("REC-REPLAY")
    def test_a_device_line_is_recorded_as_a_send(self, cli):
        """A device line typed while recording is written as /term.send, which replays the send."""
        # Act
        cli.repl.dispatch_full("/run.record device")
        cli.repl.dispatch_full("AT")
        cli.repl.dispatch_full("/run.record")

        # Assert
        recorded = (Path(cli.config_path).parent / "run" / "device.run").read_text(encoding="utf-8")
        assert recorded == "/term.send AT\n", f"the device line as a command: {recorded!r}"
