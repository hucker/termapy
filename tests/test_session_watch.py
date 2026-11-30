"""session_watch: the lines --watch sessions prints for each session's start, change and exit, and for what its session log gains."""

from __future__ import annotations

import dataclasses
import json
from datetime import datetime, timedelta

import pytest

from termapy import breadcrumbs
from termapy.breadcrumbs import Crumb
from termapy.session_log import SessionLog
from termapy.session_watch import SessionWatch

pytestmark = pytest.mark.rule("watch-sessions-from-crumbs")


@pytest.fixture
def state_dir(tmp_path, monkeypatch):
    """A private app state folder, so a left-behind breadcrumb is only this test's."""
    folder = tmp_path / "state"
    monkeypatch.setenv("TERMAPY_STATE_DIR", str(folder))
    return folder


def _crumb(**fields) -> Crumb:
    """A session's breadcrumb, with any field replaced."""
    base = Crumb(
        pid=4242,
        token="t1",
        started=datetime.now().isoformat(timespec="seconds"),
        frontend="mcp",
        config="C:/proj/termapy_cfg/rig/rig.cfg",
    )
    return dataclasses.replace(base, **fields)


def _event(line: str) -> tuple[str, list[str]]:
    """A watch line's event marker and its words after the time: ``("+", ["4242", "mcp", "rig", "-"])``."""
    return line[11], line[12:].split()


def _session_log(path) -> SessionLog:
    """A session log open on ``path``, written as a session writes it."""
    log = SessionLog()
    log.open(path)
    return log


class TestEvents:
    """A session's start, change and exit, from its breadcrumb."""

    def test_the_baseline_shows_each_running_session_unmarked(self):
        """The watch opens with a banner and one blank-marked row for each session running."""
        # Arrange
        watch = SessionWatch()

        # Act
        lines = watch.baseline([_crumb(), _crumb(pid=77, token="t7", frontend="tui")])

        # Assert
        assert "monitoring 2 termapy session(s)" in lines[0], "the banner counts the sessions"
        actual = [_event(line) for line in lines[1:]]
        expected = [(" ", ["4242", "mcp", "rig", "-"]), (" ", ["77", "tui", "rig", "-"])]
        assert actual == expected, "one unmarked row each: PID, mode, config, no port"

    def test_a_new_session_is_a_plus_row(self):
        """A session that was not there at the last look is a + row."""
        # Arrange
        watch = SessionWatch()
        watch.baseline([])

        # Act
        lines = watch.poll([_crumb()])

        # Assert
        actual = [_event(line) for line in lines]
        assert actual == [("+", ["4242", "mcp", "rig", "-"])]

    def test_a_connect_is_a_tilde_row_with_the_port(self):
        """A session that opens its port is a ~ row naming the port and its settings."""
        # Arrange
        watch = SessionWatch()
        watch.baseline([_crumb()])

        # Act
        lines = watch.poll([_crumb(open_port="COM8", settings="115200 8N1")])

        # Assert
        actual = [_event(line) for line in lines]
        assert actual == [("~", ["4242", "mcp", "rig", "COM8", "115200", "8N1"])]

    def test_an_unchanged_session_says_nothing_look_after_look(self):
        """A session whose breadcrumb did not change prints nothing, at the second look as at the first."""
        # Arrange
        watch = SessionWatch()
        watch.baseline([_crumb(open_port="COM8")])

        # Act
        first = watch.poll([_crumb(open_port="COM8")])
        second = watch.poll([_crumb(open_port="COM8")])

        # Assert
        assert first == [], "nothing changed"
        assert second == [], "still nothing: a row is printed once per change"

    def test_a_session_that_removed_its_breadcrumb_exited(self, state_dir):
        """A session gone with its breadcrumb is a - row that says it exited."""
        # Arrange
        watch = SessionWatch()
        watch.baseline([_crumb()])

        # Act
        lines = watch.poll([])

        # Assert
        actual = [_event(line) for line in lines]
        assert actual == [("-", ["4242", "mcp", "rig", "exited"])]

    def test_a_session_that_left_its_breadcrumb_died(self, state_dir):
        """A session gone while its breadcrumb stays, under its own token, is an x row that says it died."""
        # Arrange
        crumb = _crumb()
        path = breadcrumbs.crumb_path(crumb.pid)
        path.parent.mkdir(parents=True)
        record = {
            "pid": crumb.pid,
            "token": crumb.token,
            "started": crumb.started,
            "frontend": "mcp",
        }
        path.write_text(json.dumps(record), encoding="utf-8")
        watch = SessionWatch()
        watch.baseline([crumb])

        # Act
        lines = watch.poll([])

        # Assert
        actual = [_event(line) for line in lines]
        assert actual == [("x", ["4242", "mcp", "rig", "died"])]
        assert path.exists(), "the watch writes nothing: the dead session's breadcrumb stays"

    def test_a_reused_pid_is_a_new_session(self, state_dir):
        """A PID back under another start token is another process: the old one exited, a new one started."""
        # Arrange
        watch = SessionWatch()
        watch.baseline([_crumb()])

        # Act
        lines = watch.poll([_crumb(token="t2")])

        # Assert
        actual = sorted(_event(line)[0] for line in lines)
        assert actual == ["+", "-"], "the PID alone does not make it the same session"


class TestLogLines:
    """What a session's log gains, shown under the session that wrote it."""

    def test_the_baseline_does_not_replay_a_log(self, tmp_path):
        """A log's lines from before the watch began are not shown."""
        # Arrange
        path = tmp_path / "rig.mcp.log"
        log = _session_log(path)
        log.write("$", ["/app.ver  (normal)"])
        watch = SessionWatch()
        watch.baseline([_crumb(log=str(path))])

        # Act
        lines = watch.poll([_crumb(log=str(path))])
        log.close()

        # Assert
        assert lines == [], "only what the log gains after the watch began"

    def test_commands_show_and_replies_and_output_wait_for_verbose(self, tmp_path):
        """At normal output a log's requests and sent lines show; --verbose adds replies and output; --quiet shows none."""
        # Arrange
        path = tmp_path / "rig.mcp.log"
        log = _session_log(path)
        crumb = _crumb(log=str(path))
        watches = {level: SessionWatch(level) for level in ("quiet", "normal", "verbose")}
        for watch in watches.values():
            watch.baseline([crumb])
        log.write("$", ["temp  (normal)"])
        log.write(">", ["temp"])
        log.write("<", ["31.3"])
        log.write("#", ["31.3"])
        log.close()

        # Act
        shown = {
            level: [line[12:].split()[3] for line in watch.poll([crumb])]
            for level, watch in watches.items()
        }

        # Assert
        assert shown["quiet"] == [], "--quiet: the events alone"
        assert shown["normal"] == ["$", ">"], "normal: what the session was asked and sent"
        assert shown["verbose"] == ["$", ">", "<", "#"], "--verbose: every line"

    def test_each_line_shows_once_two_in_a_batch_alike(self, tmp_path):
        """Two lines written between looks both show, neither shows again, and the next line shows alone."""
        # Arrange
        path = tmp_path / "rig.mcp.log"
        log = _session_log(path)
        crumb = _crumb(log=str(path))
        watch = SessionWatch()
        watch.baseline([crumb])
        log.write(">", ["first", "second"])

        # Act
        batch = watch.poll([crumb])
        again = watch.poll([crumb])
        log.write(">", ["third"])
        after = watch.poll([crumb])
        log.close()

        # Assert
        assert [line.split()[-1] for line in batch] == ["first", "second"], (
            "both lines of one write"
        )
        assert again == [], "a line shown is not shown again"
        assert [line.split()[-1] for line in after] == ["third"], (
            "the next look shows only what is new"
        )

    def test_a_line_still_being_written_waits(self, tmp_path):
        """A line with no newline yet is not shown until it is whole."""
        # Arrange
        path = tmp_path / "rig.mcp.log"
        path.write_text("", encoding="utf-8")
        crumb = _crumb(log=str(path))
        watch = SessionWatch()
        watch.baseline([crumb])
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.000")
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"[{stamp}] > half")

        # Act
        partial = watch.poll([crumb])
        with path.open("a", encoding="utf-8") as fh:
            fh.write(" done\n")
        whole = watch.poll([crumb])

        # Assert
        assert partial == [], "half a line waits"
        assert [line[12:].split()[3:] for line in whole] == [[">", "half", "done"]], (
            "then shows whole"
        )

    def test_a_session_seen_starting_shows_its_log_from_its_start(self, tmp_path):
        """A session that starts while the watch runs shows the lines it logged before the watch saw it, and no older ones."""
        # Arrange
        path = tmp_path / "rig.mcp.log"
        old = (datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S.000")
        path.write_text(f"[{old}] $ /cfg.load earlier  (normal)\n", encoding="utf-8")
        watch = SessionWatch()
        watch.baseline([])
        # Started before it logs anything, as a session does.
        crumb = _crumb(log=str(path))
        log = _session_log(path)
        log.write("$", ["/cfg.load rig  (normal)"])
        log.close()

        # Act
        lines = watch.poll([crumb])

        # Assert
        actual = [line[12:].split()[3:] for line in lines[1:]]
        assert _event(lines[0])[0] == "+", "the start first"
        assert actual == [["$", "/cfg.load", "rig", "(normal)"]], (
            "its first command, not an older session's"
        )

    def test_a_sessions_last_lines_come_before_its_exit(self, tmp_path, state_dir):
        """What a session logged just before it went shows, then its - row."""
        # Arrange
        path = tmp_path / "rig.mcp.log"
        log = _session_log(path)
        crumb = _crumb(log=str(path))
        watch = SessionWatch()
        watch.baseline([crumb])
        log.write("$", ["/exit  (normal)"])
        log.close()

        # Act
        lines = watch.poll([])

        # Assert
        actual = [_event(line)[0] + " " + line[12:].split()[3] for line in lines]
        assert actual == ["  $", "- exited"], "the last command, then the exit"
