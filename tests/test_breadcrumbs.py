"""breadcrumbs: the file each running termapy leaves, how --alive lists them, and how --stop picks and stops them."""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
import threading
from contextlib import contextmanager
from unittest.mock import patch

import pytest

from termapy import breadcrumbs
from termapy.breadcrumbs import Breadcrumb, Crumb
from termapy.cli_modes import AliveArgs, StopArgs
from termapy.defaults import default_cfg
from termapy.release import VERSION

# Reads against a breadcrumb another thread rewrites without a pause.  On
# Windows about 3 in 100 unretried reads hit a rename (probe, 2026-12-18), so
# this many fail on the old code every run and take a second or two.
_REWRITE_READS = 2000


@pytest.fixture
def state_dir(tmp_path, monkeypatch):
    """A private app state folder, so each test sees only its own breadcrumbs."""
    folder = tmp_path / "state"
    monkeypatch.setenv("TERMAPY_STATE_DIR", str(folder))
    return folder


def _end(crumb: Crumb) -> None:
    """End a test's own child session, if its process is still the one the breadcrumb names."""
    import signal

    if breadcrumbs._is_live(crumb):
        try:
            os.kill(crumb.pid, signal.SIGTERM)
        except OSError:
            pass


# A child that also answers a request to leave: it watches, and once asked it
# returns, so the interpreter exits normally (exit code 0, breadcrumb removed).
_ANSWERS = (
    "import threading\n"
    "from termapy.breadcrumbs import StopWatch\n"
    "asked = threading.Event()\n"
    "watch = StopWatch(crumb.pid, crumb.token, poll_s=0.05)\n"
    "watch.set_handler(lambda by: asked.set())\n"
    "watch.start()\n"
)


@contextmanager
def _child_session(
    state_dir, *, config: str = "rig.cfg", open_port: str = "COM9", answers: bool = False
):
    """A child process that leaves a breadcrumb and waits; yields it and its breadcrumb.

    With ``answers`` it also watches for a request to leave and exits
    normally when asked; without, only a signal ends it, as an older
    termapy that never answers one.

    The breadcrumb is found by what it holds: on Windows a venv's python.exe
    is a launcher whose own child runs the code, so the breadcrumb's PID is
    not ``child.pid``.  Ending the interpreter ends its launcher too, which is
    why the cleanup stops the breadcrumb's process rather than ``child``.
    """
    child = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import time\n"
            "from termapy.breadcrumbs import Breadcrumb\n"
            "crumb = Breadcrumb()\n"
            f"crumb.write('cli', config={config!r}, open_port={open_port!r})\n"
            + (_ANSWERS if answers else "")
            + "print('ready', flush=True)\n"
            + ("asked.wait(60)\n" if answers else "time.sleep(60)\n"),
        ],
        stdout=subprocess.PIPE,
        text=True,
        env={**os.environ, "TERMAPY_STATE_DIR": str(state_dir)},
    )
    crumb = None
    try:
        assert child.stdout is not None
        assert child.stdout.readline().strip() == "ready", "the child wrote its breadcrumb"
        crumb = next(crumb for crumb in breadcrumbs.read_running() if crumb.open_port == open_port)
        yield child, crumb
    finally:
        if crumb is not None:
            _end(crumb)
        if child.poll() is None:
            child.kill()
        if child.stdout is not None:
            child.stdout.close()


def _crumb(**fields) -> Crumb:
    """A breadcrumb for this test process, with any field replaced."""
    base = Crumb(
        pid=os.getpid(),
        token=breadcrumbs.process_token(os.getpid()) or "",
        started="2026-10-31T09:00:00",
        frontend="cli",
        config="C:/proj/termapy_cfg/rig/rig.cfg",
        port="COM7",
        open_port="COM7",
    )
    return dataclasses.replace(base, **fields)


class TestProcessToken:
    """A process is identified by its PID and its start time together, since a PID is reused."""

    def test_a_running_process_has_a_stable_token(self):
        """The same live process gives the same token on every call."""
        # Act
        first = breadcrumbs.process_token(os.getpid())
        second = breadcrumbs.process_token(os.getpid())

        # Assert
        assert first, "a running process has a token"
        assert first == second, "the token names the process, so it does not change"

    def test_a_process_that_has_exited_has_none(self):
        """Once a process exits its PID has no token, so its breadcrumb reads as stale."""
        # Arrange
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait(timeout=30)

        # Act
        actual = breadcrumbs.process_token(child.pid)

        # Assert
        assert actual is None, "an exited process is not running"


# The chain ``uv run termapy`` builds on Windows: the shell starts uv, uv the
# termapy console script, that the venv's python launcher, and that the
# interpreter running termapy.
_UV_CHAIN = {
    17604: (900, "powershell.exe"),
    15876: (17604, "uv.exe"),
    27136: (15876, "termapy.exe"),
    18488: (27136, "python.exe"),
    22056: (18488, "python.exe"),
}


class TestWhoStartedIt:
    """The program that started a termapy is its first ancestor that is not python, termapy or uv."""

    def test_the_starter_is_past_the_launchers(self):
        """uv run termapy on Windows: python, python, termapy.exe and uv.exe are skipped to reach the shell."""
        assert breadcrumbs.starting_process(22056, _UV_CHAIN) == (17604, "powershell.exe")

    def test_a_starter_that_is_no_launcher_is_the_parent(self):
        """An MCP server an editor starts directly names the editor."""
        table = {50: (1, "Code.exe"), 60: (50, "termapy")}
        assert breadcrumbs.starting_process(60, table) == (50, "Code.exe")

    @pytest.mark.parametrize(
        "table",
        [
            {10: (11, "python.exe"), 11: (10, "uv.exe")},
            {10: (11, "python.exe"), 11: (99, "uv.exe")},
            {10: (0, "python.exe")},
            {},
        ],
        ids=["a loop", "a parent that has exited", "no parent", "not in the table"],
    )
    def test_no_starter_found_is_none(self, table):
        """A walk that loops or runs out of processes gives None, never a launcher."""
        assert breadcrumbs.starting_process(10, table) is None

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("python.exe", True),
            ("Python.EXE", True),
            ("pythonw.exe", True),
            ("python3", True),
            ("python3.14", True),
            ("/usr/bin/python3.14", True),
            ("termapy.exe", True),
            ("uv", True),
            ("uvx.exe", True),
            ("powershell.exe", False),
            ("bash", False),
            ("Code.exe", False),
            ("python3-config", False),
            ("termapy-web", False),
        ],
    )
    def test_launcher_names(self, name, expected):
        """Python by pattern, termapy and uv by name, case and .exe ignored; anything else is a starter."""
        assert breadcrumbs.is_launcher(name) is expected

    def test_the_process_table_holds_this_process(self):
        """The real snapshot finds this process under the parent the OS reports for it."""
        # Act
        table = breadcrumbs.process_table()

        # Assert
        assert table[os.getpid()][0] == os.getppid(), "one snapshot, the OS's own parent link"


class TestBreadcrumb:
    """This process's breadcrumb: written, rewritten, removed."""

    def test_a_write_names_the_session(self, state_dir):
        """The file holds the frontend, config, ports and the token that proves the PID."""
        # Arrange
        crumb = Breadcrumb()

        # Act
        crumb.write("mcp", config="rig.cfg", port="SN:BG03U7VTA", open_port="COM7")

        # Assert
        actual = json.loads((state_dir / "running" / f"{os.getpid()}.json").read_text("utf-8"))
        expected = {
            "pid": os.getpid(),
            "token": breadcrumbs.process_token(os.getpid()),
            "frontend": "mcp",
            "config": os.path.abspath("rig.cfg"),
            "port": "SN:BG03U7VTA",
            "open_port": "COM7",
        }
        assert {key: actual[key] for key in expected} == expected

    def test_every_path_is_absolute(self, state_dir):
        """A relative config or log is written absolute, so a reader in another folder finds the right file."""
        # Act
        Breadcrumb().write("cli", config="rig/rig.cfg", log="rig/log/rig.log")

        # Assert
        actual = breadcrumbs.read_running()[0]
        paths = (actual.config, actual.log, actual.python, actual.cwd)
        assert [os.path.isabs(path) for path in paths] == [True] * 4, paths
        assert actual.config == os.path.join(os.getcwd(), "rig", "rig.cfg"), (
            "against its own folder"
        )

    def test_a_second_write_replaces_the_first(self, state_dir):
        """Twice in a row: a disconnect rewrites the one file, so --stop sees the port released."""
        # Arrange
        crumb = Breadcrumb()
        crumb.write("cli", config="rig.cfg", port="COM7", open_port="COM7")

        # Act
        crumb.write("cli", config="rig.cfg", port="COM7", open_port="")

        # Assert
        files = list((state_dir / "running").glob("*.json"))
        assert len(files) == 1, "one process, one breadcrumb"
        assert breadcrumbs.read_running()[0].open_port == "", "the latest write is what is read"

    def test_a_plain_write_reads_nothing_costly(self, state_dir):
        """Without detailed, no starter, so a one-shot stays fast; the free facts, the version among them, are there."""
        # Act
        Breadcrumb().write("cli")

        # Assert
        actual = breadcrumbs.read_running()[0]
        assert (actual.version, actual.parent_pid, actual.parent_name) == (VERSION, 0, "")
        assert (actual.python, actual.cwd) == (os.path.abspath(sys.executable), os.getcwd())

    def test_a_detailed_write_records_the_version_and_starter(self, state_dir):
        """A long-lived session's breadcrumb names the termapy version and the program that started it."""
        # Arrange
        expected_starter = breadcrumbs.starting_process(os.getpid(), breadcrumbs.process_table())

        # Act
        Breadcrumb().write("tui", detailed=True)

        # Assert
        actual = breadcrumbs.read_running()[0]
        assert actual.version == VERSION, "the version is release.VERSION"
        assert (actual.parent_pid, actual.parent_name) == (expected_starter or (0, ""))

    def test_the_port_details_round_trip(self, state_dir):
        """Settings, the port's serial number and the session log are read back as written."""
        # Arrange
        log = str(state_dir / "rig.mcp.log")

        # Act
        Breadcrumb().write(
            "mcp", open_port="COM7", settings="115200 8N1", port_serial="BG03U7VTA", log=log
        )

        # Assert
        actual = breadcrumbs.read_running()[0]
        assert (actual.settings, actual.port_serial, actual.log) == ("115200 8N1", "BG03U7VTA", log)

    def test_remove_deletes_it(self, state_dir):
        """At exit the breadcrumb goes, so a cleanly closed session leaves nothing behind."""
        # Arrange
        crumb = Breadcrumb()
        crumb.write("cli")

        # Act
        crumb.remove()

        # Assert
        assert breadcrumbs.read_running() == [], "nothing left to find"


class TestReadRunning:
    """Only breadcrumbs whose process is still running count, and reading deletes nothing."""

    def _plant(self, state_dir, crumb: Crumb) -> None:
        """Write ``crumb`` as a file, the way a session would have."""
        folder = state_dir / "running"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{crumb.pid}.json").write_text(json.dumps(vars(crumb)), encoding="utf-8")

    def test_a_dead_process_is_skipped_and_its_file_kept(self, state_dir):
        """A crashed session's breadcrumb is not listed, and a read leaves the file for prune_stale."""
        # Arrange
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait(timeout=30)
        self._plant(state_dir, _crumb(pid=child.pid, token="1234"))

        # Act
        actual = breadcrumbs.read_running()

        # Assert
        assert actual == [], "a process that is gone is not running"
        assert (state_dir / "running" / f"{child.pid}.json").exists(), "a read never writes"

    @pytest.mark.rule("stop-verifies-identity")
    def test_a_reused_pid_is_not_the_same_process(self, state_dir):
        """A live PID with another start token is another program, never listed."""
        # Arrange -- this process's PID with a token from some earlier process
        self._plant(state_dir, _crumb(token="not-this-process"))

        # Act
        actual = breadcrumbs.read_running()

        # Assert
        assert actual == [], "the PID is alive but belongs to a different process"

    def test_an_older_breadcrumb_still_reads(self, state_dir):
        """A session started by an older termapy, with none of the newer fields, is listed with them blank."""
        # Arrange
        old_keys = ("pid", "token", "started", "frontend", "config", "port", "open_port")
        old = {key: getattr(_crumb(), key) for key in old_keys}
        folder = state_dir / "running"
        folder.mkdir(parents=True)
        (folder / f"{os.getpid()}.json").write_text(json.dumps(old), encoding="utf-8")

        # Act
        actual = breadcrumbs.read_running()

        # Assert
        assert [crumb.open_port for crumb in actual] == ["COM7"], "still listed"
        assert (actual[0].version, actual[0].parent_pid, actual[0].settings) == ("", 0, "")

    def test_an_unreadable_file_is_skipped(self, state_dir):
        """A half-written or foreign file in the folder is ignored, not an error."""
        # Arrange
        folder = state_dir / "running"
        folder.mkdir(parents=True)
        (folder / "123.json").write_text("{not json", encoding="utf-8")

        # Act
        actual = breadcrumbs.read_running()

        # Assert
        assert actual == []

    def test_prune_stale_removes_only_the_dead(self, state_dir):
        """prune_stale deletes a dead session's breadcrumb and keeps a live one."""
        # Arrange
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait(timeout=30)
        self._plant(state_dir, _crumb(pid=child.pid, token="1234"))
        Breadcrumb().write("cli")

        # Act
        pruned = breadcrumbs.prune_stale()

        # Assert
        remaining = sorted(path.name for path in (state_dir / "running").glob("*.json"))
        assert (pruned, remaining) == (1, [f"{os.getpid()}.json"]), "only the live one stays"

    @contextmanager
    def _rewritten(self):
        """This process's breadcrumb, rewritten without a pause by a second thread while the block runs."""
        own = Breadcrumb()
        own.write("help")
        stop = threading.Event()

        def rewrite() -> None:
            while not stop.is_set():
                own.write("help")

        writer = threading.Thread(target=rewrite, name="crumb-rewriter")
        writer.start()
        try:
            yield
        finally:
            stop.set()
            writer.join()

    @pytest.mark.rule("json-files-written-whole")
    def test_a_session_rewriting_its_breadcrumb_is_still_listed(self, state_dir):
        """A live session stays listed while it rewrites its breadcrumb: no read lands between versions."""
        # Arrange / Act
        with self._rewritten():
            misses = sum(1 for _ in range(_REWRITE_READS) if not breadcrumbs.read_running())

        # Assert
        assert misses == 0, f"{misses} of {_REWRITE_READS} reads lost the session mid-rewrite"

    @pytest.mark.rule("json-files-written-whole")
    def test_prune_stale_keeps_a_breadcrumb_being_rewritten(self, state_dir):
        """prune_stale never deletes a live session's breadcrumb because a rewrite held it for an instant."""
        # Arrange / Act
        with self._rewritten():
            pruned = sum(breadcrumbs.prune_stale() for _ in range(_REWRITE_READS))

        # Assert
        assert pruned == 0, f"a live breadcrumb was deleted {pruned} times mid-rewrite"

    def test_prune_stale_removes_a_partial_its_dead_writer_left(self, state_dir):
        """A running/*.tmp whose writing process is gone is removed; one a live process is writing stays."""
        # Arrange -- a writer that has exited, and this process
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait(timeout=30)
        folder = state_dir / "running"
        folder.mkdir(parents=True, exist_ok=True)
        dead = folder / f"{child.pid}.json.{child.pid}.tmp"
        live = folder / f"{os.getpid()}.json.{os.getpid()}.tmp"
        for partial in (dead, live):
            partial.write_text("{", encoding="utf-8")

        # Act
        breadcrumbs.prune_stale()

        # Assert
        assert (dead.exists(), live.exists()) == (False, True), (
            "a partial left by a killed write was never pruned"
        )


class TestSelect:
    @pytest.mark.rule("stop-verifies-identity")
    def test_a_pid_above_a_session_through_its_launchers_picks_it(self):
        """--stop <pid> picks the session a launcher PID started (Windows' termapy.exe), not the shell above it."""
        # Arrange -- pwsh 100 started termapy.exe 200, which started python 300
        crumb = _crumb(pid=300)
        table = {300: (200, "python.exe"), 200: (100, "termapy.exe"), 100: (1, "pwsh.exe")}

        # Act
        by_launcher = breadcrumbs.select([crumb], "200", table=table)
        by_shell = breadcrumbs.select([crumb], "100", table=table)

        # Assert
        assert by_launcher == [crumb], "the caller's PID was the launcher's, and matched nothing"
        assert by_shell == [], "the shell above is not this session's"

    """--stop's target: all, a PID, a port, or a config name."""

    @pytest.mark.parametrize(("target", "expected"), [("other", "others"), ("al", "all")])
    def test_a_mistyped_target_word_suggests_it(self, target, expected):
        """The target words are offered like names: other is answered with others."""
        # Arrange
        crumbs = [_crumb(pid=22056, config="a/rig.cfg")]

        # Act
        actual = breadcrumbs.suggest(crumbs, target)

        # Assert
        assert actual == f" -- did you mean {expected}?"

    def test_a_mistyped_pid_suggests_the_running_one(self):
        """A PID one digit off is answered with the PID that is running."""
        # Arrange
        crumbs = [_crumb(pid=22056, config="a/rig.cfg")]

        # Act
        actual = breadcrumbs.suggest(crumbs, "22057")

        # Assert
        assert actual == " -- did you mean 22056?"

    @pytest.mark.parametrize(
        ("target", "expected"),
        [
            ("all", [1, 2, 3]),
            ("ALL", [1, 2, 3]),
            ("others", [1, 2, 3]),
            ("COM7", [1]),
            ("COM4", [3]),
            ("rig", [1]),
            ("RIG", [1]),
            ("rig*", [1, 2]),
            ("2", [2]),
            ("nothing", []),
        ],
        ids=[
            "all",
            "all, any case",
            "others: all, until a session drops itself",
            "the port open now",
            "the config's port, not open",
            "a config name",
            "a config name, any case",
            "a glob picks several",
            "a PID",
            "no match",
        ],
    )
    def test_the_target_picks(self, target, expected):
        """A port matches the open port or the config's setting; a name matches the config's stem."""
        # Arrange
        crumbs = [
            _crumb(pid=1, config="a/rig.cfg", port="COM7", open_port="COM7"),
            _crumb(pid=2, config="b/rig2.cfg", port="COM8", open_port="COM8"),
            _crumb(pid=3, config="c/other.cfg", port="COM4", open_port=""),
        ]

        # Act
        actual = [crumb.pid for crumb in breadcrumbs.select(crumbs, target)]

        # Assert
        assert actual == expected


_ASKED_PID = 4242  # a PID the tests' requests name; no process is behind it


def _asked(token: str = "t") -> Crumb:
    """The breadcrumb of a session at ``_ASKED_PID`` with start ``token``."""
    return _crumb(pid=_ASKED_PID, token=token)


@pytest.mark.rule("stop-asks-first")
class TestStopRequest:
    """A request to leave names the session by PID and start token, and says who asked."""

    def test_a_request_names_the_session_and_who_asked(self, state_dir):
        """The request file holds the session's token and the asking PID, read back by the session."""
        # Act
        written = breadcrumbs.request_stop(_asked(), by=99)

        # Assert
        actual = json.loads((state_dir / "running" / f"{_ASKED_PID}.stop").read_text("utf-8"))
        assert (written, actual) == (True, {"token": "t", "by": 99})
        assert breadcrumbs._read_request(_ASKED_PID, "t") == 99, "the session reads who asked"

    @pytest.mark.rule("stop-verifies-identity")
    def test_another_process_under_the_pid_ignores_it(self, state_dir):
        """A request carrying an earlier process's token is never acted on by the PID's new owner."""
        # Arrange
        breadcrumbs.request_stop(_asked(token="earlier-process"), by=99)

        # Act
        actual = breadcrumbs._read_request(_ASKED_PID, "this-process")

        # Assert
        assert actual is None, "the token is the session's, not the PID's"

    def test_prune_drops_a_request_no_session_carries(self, state_dir):
        """A request whose session is gone is deleted, so a crashed asker leaves nothing armed."""
        # Arrange
        breadcrumbs.request_stop(_asked(), by=99)

        # Act
        breadcrumbs.prune_stale()

        # Assert
        assert not (state_dir / "running" / f"{_ASKED_PID}.stop").exists()


@pytest.mark.rule("stop-asks-first")
class TestStopWatch:
    """A session's watch answers its own request once, through the handler its frontend registered."""

    def test_a_request_is_answered_once(self, state_dir):
        """The handler gets the asking PID, the request is deleted, and a second look finds nothing."""
        # Arrange
        calls: list[int] = []
        watch = breadcrumbs.StopWatch(_ASKED_PID, "t")
        watch.set_handler(calls.append)
        breadcrumbs.request_stop(_asked(), by=99)

        # Act
        first = watch.check()
        second = watch.check()

        # Assert
        assert (first, second, calls) == (True, False, [99]), "answered once"
        assert not (state_dir / "running" / f"{_ASKED_PID}.stop").exists(), "request consumed"

    def test_twice_in_a_row_each_is_answered(self, state_dir):
        """Two requests one after the other each reach the handler: the watch keeps watching."""
        # Arrange
        calls: list[int] = []
        watch = breadcrumbs.StopWatch(_ASKED_PID, "t")
        watch.set_handler(calls.append)

        # Act
        for asker in (98, 99):
            breadcrumbs.request_stop(_asked(), by=asker)
            watch.check()

        # Assert
        assert calls == [98, 99]

    def test_with_no_handler_the_request_waits(self, state_dir):
        """Between two frontends of one process a request stays on disk for the next one."""
        # Arrange
        calls: list[int] = []
        watch = breadcrumbs.StopWatch(_ASKED_PID, "t")
        breadcrumbs.request_stop(_asked(), by=99)

        # Act
        unanswered = watch.check()
        watch.set_handler(calls.append)
        answered = watch.check()

        # Assert
        assert (unanswered, answered, calls) == (False, True, [99]), "held, then answered"

    def test_an_older_frontend_never_clears_a_newer_handler(self, state_dir):
        """A frontend that ends releases only its own handler; one registered after it stays."""
        # Arrange
        calls: list[str] = []

        def older(by: int) -> None:
            calls.append("older")

        def newer(by: int) -> None:
            calls.append("newer")

        watch = breadcrumbs.StopWatch(_ASKED_PID, "t")
        watch.set_handler(older)
        watch.set_handler(newer)

        # Act
        watch.clear_handler(older)
        breadcrumbs.request_stop(_asked(), by=99)
        watch.check()

        # Assert
        assert calls == ["newer"]

    def test_a_handler_that_raises_does_not_stop_the_watch(self, state_dir):
        """A failing handler is recorded and the watch answers the next request."""
        # Arrange
        calls: list[int] = []

        def handler(by: int) -> None:
            calls.append(by)
            raise RuntimeError("frontend already gone")

        watch = breadcrumbs.StopWatch(_ASKED_PID, "t")
        watch.set_handler(handler)

        # Act
        breadcrumbs.request_stop(_asked(), by=98)
        watch.check()
        breadcrumbs.request_stop(_asked(), by=99)
        watch.check()

        # Assert
        assert calls == [98, 99], "both requests reached the handler"

    def test_the_thread_answers_and_cancel_ends_it(self, state_dir):
        """Started, the watch finds a request by itself; cancelled, its thread ends."""
        # Arrange
        asked = threading.Event()
        watch = breadcrumbs.StopWatch(_ASKED_PID, "t", poll_s=0.02)
        watch.set_handler(lambda by: asked.set())
        watch.start()

        # Act
        breadcrumbs.request_stop(_asked(), by=99)
        answered = asked.wait(10)
        watch.cancel(timeout=10)

        # Assert
        assert answered, "the watch thread answered the request"
        assert not watch._thread.is_alive(), "cancel ended the thread"


@pytest.mark.rule("stop-asks-first")
class TestStopSessions:
    """A stop asks every session to leave and never ends one: what stays is reported, not killed."""

    def test_a_session_already_gone_is_left_alone(self, state_dir):
        """A session that exited is counted gone: nothing asked, nothing signalled."""
        # Arrange
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait(timeout=30)
        crumb = _crumb(pid=child.pid, token="1234")

        # Act
        actual = breadcrumbs.stop_sessions([crumb], grace_s=0)

        # Assert
        assert (actual.left, actual.refused) == ((crumb,), ())

    def test_a_session_still_running_is_named_with_the_command_that_ends_it(self):
        """A session that did not leave is reported with the OS command, which termapy never runs."""
        # Arrange
        left = _crumb(pid=1)
        stayed = _crumb(pid=2)
        expected_command = "taskkill -PID 2 -F" if sys.platform == "win32" else "kill -9 2"

        # Act
        outcome = breadcrumbs.StopOutcome(left=(left,), refused=(stayed,))

        # Assert
        assert outcome.stopped_lines() == [f"Stopped 1 ({left.summary})"]
        assert outcome.refused_lines() == [
            f"Could not shut down process 2 ({stayed.summary}). "
            f'Please kill it using "{expected_command}".'
        ], "it is the person's call, with the command in hand"

    @pytest.mark.slow
    def test_a_session_that_answers_leaves_without_a_signal(self, state_dir):
        """Asked, a watching session exits on its own: exit code 0, not the code of a killed process."""
        with _child_session(state_dir, answers=True) as (child, crumb):
            # Act
            actual = breadcrumbs.stop_sessions([crumb], grace_s=30)

            # Assert
            assert (actual.left, actual.refused) == ((crumb,), ()), "it left when asked"
            assert child.wait(timeout=10) == 0, "it exited normally, nothing ended it"

    @pytest.mark.slow
    def test_a_session_that_never_answers_is_reported_and_left_running(self, state_dir):
        """A session with no watch, as an older termapy, keeps running and keeps its breadcrumb."""
        with _child_session(state_dir) as (child, crumb):
            # Act
            actual = breadcrumbs.stop_sessions([crumb], grace_s=0.5)

            # Assert
            assert (actual.left, actual.refused) == ((), (crumb,)), "reported, not stopped"
            assert child.poll() is None, "termapy signalled nothing"
            assert breadcrumbs.read_running() == [crumb], "still listed as running"
            assert not (state_dir / "running" / f"{crumb.pid}.stop").exists(), "request withdrawn"


@contextmanager
def _termapy_session(tmp_path, state_dir, *args: str):
    """A real termapy started with ``args``; yields the process and its breadcrumb once written.

    Its diagnostic log goes to ``tmp_path / "diag"``.  Whatever is still
    running at the end is ended by the test.
    """
    import time

    cfg_root = tmp_path / "cfg"
    cfg_root.mkdir(exist_ok=True)
    env = {
        **os.environ,
        "TERMAPY_STATE_DIR": str(state_dir),
        "TERMAPY_DIAG_DIR": str(tmp_path / "diag"),
    }
    env.pop("CLAUDE_PROJECT_DIR", None)
    child = subprocess.Popen(
        [sys.executable, "-m", "termapy", "--cfg-dir", str(cfg_root), *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
        cwd=tmp_path,
    )
    crumb = None
    try:
        deadline = time.monotonic() + 60
        while crumb is None and time.monotonic() < deadline and child.poll() is None:
            time.sleep(0.1)
            crumb = next(iter(breadcrumbs.read_running()), None)
        assert crumb is not None, "the session left its breadcrumb"
        yield child, crumb
    finally:
        if crumb is not None:
            _end(crumb)
        if child.poll() is None:
            child.kill()
        if child.stdin is not None:
            child.stdin.close()


@pytest.mark.slow  # real termapy processes
@pytest.mark.rule("stop-asks-first")
class TestFrontendsLeaveWhenAsked:
    """A real MCP server and a real CLI script leave through their own teardown when asked."""

    def test_an_mcp_server_leaves_with_its_client_still_attached(self, tmp_path, state_dir):
        """With stdin open, as under a client, the server tears down and exits 0 instead of being ended."""
        with _termapy_session(tmp_path, state_dir, "--mcp") as (child, crumb):
            # Act
            actual = breadcrumbs.stop_sessions([crumb], grace_s=30)

            # Assert
            assert (actual.left, actual.refused) == ((crumb,), ()), "it left when asked"
            assert child.wait(timeout=10) == 0, "it exited on its own"
        diag = "".join(path.read_text("utf-8") for path in (tmp_path / "diag").glob("*.log"))
        assert "process exit: stopped by termapy PID" in diag, "it ran its teardown first"

    def test_a_script_in_a_delay_stops_when_asked(self, tmp_path, state_dir):
        """A --run script waiting in /delay stops at once, well before the delay ends; it did not finish, so exit 1."""
        # Arrange
        script = tmp_path / "wait.run"
        script.write_text("/delay 60s\n", encoding="utf-8")

        with _termapy_session(tmp_path, state_dir, "--cli", "--demo", "--run", str(script)) as (
            child,
            crumb,
        ):
            # Act
            actual = breadcrumbs.stop_sessions([crumb], grace_s=30)

            # Assert
            assert (actual.left, actual.refused) == ((crumb,), ()), "it left when asked"
            assert child.wait(timeout=10) == 1, (
                "it exited on its own, failing the run the stop cut short"
            )


class TestAliveFlag:
    """termapy --alive: the sessions, in /app.alive's table, and nothing stopped."""

    def test_alive_prints_the_app_alive_table(self, state_dir, capsys):
        """--alive prints the table /app.alive answers with, columns and title alike, and exits 0."""
        # Arrange
        from termapy.cli_flags import run_alive
        from termapy.plugins.views import TableView

        Breadcrumb().write(
            "mcp", config="a/rig.cfg", port="COM7", open_port="COM7", settings="9600 8N1"
        )
        records = tuple(breadcrumbs.session_record(crumb) for crumb in breadcrumbs.read_running())
        view = TableView(
            breadcrumbs.SESSIONS_TITLE, "session", breadcrumbs.session_columns(), records
        )

        # Act
        with pytest.raises(SystemExit) as exit_info:
            run_alive(AliveArgs())

        # Assert -- captured output is not a terminal, so the table gets its full width
        expected = [text for text, _color in view.lines(200)]
        assert (exit_info.value.code, capsys.readouterr().out.splitlines()) == (0, expected)
        assert breadcrumbs.read_running(), "a listing stops nothing"


class TestStopFlag:
    """termapy --stop: bare lists as --alive does, a target asks and stops."""

    @staticmethod
    def _run(target: str, *, answer: bool = False) -> int:
        """Run --stop with ``target``, answering the question with ``answer``; return the exit code."""
        from termapy.cli_flags import run_stop

        with pytest.raises(SystemExit) as exit_info:
            run_stop(StopArgs(stop=tuple(target.split())), confirm=lambda question: answer)
        return int(exit_info.value.code or 0)

    def test_nothing_running_says_so(self, state_dir, capsys):
        """With no session running, --stop says so and succeeds."""
        # Act
        code = self._run("")

        # Assert
        assert (code, capsys.readouterr().out.strip()) == (0, "No termapy is running.")

    def test_bare_lists_and_stops_nothing(self, state_dir, capsys):
        """Bare --stop is a query: it lists the running sessions and leaves them running."""
        # Arrange
        Breadcrumb().write("mcp", config="a/rig.cfg", port="COM7", open_port="COM7")

        # Act
        code = self._run("")

        # Assert
        out = capsys.readouterr().out
        assert code == 0
        assert str(os.getpid()) in out and "rig" in out and "COM7" in out, out
        assert breadcrumbs.read_running(), "still running"

    def test_a_target_that_picks_nothing_suggests_one(self, state_dir, capsys):
        """A mistyped config name fails and names the one it most likely meant."""
        # Arrange
        Breadcrumb().write("cli", config="a/rig.cfg", port="COM7", open_port="COM7")

        # Act
        code = self._run("rgi")

        # Assert
        assert code == 1
        assert "no running termapy matches rgi -- did you mean rig?" in capsys.readouterr().err

    def test_me_is_refused_from_the_command_line(self, state_dir, capsys):
        """--stop me names no session (the command line is none), and says where me works."""
        # Arrange
        Breadcrumb().write("cli", config="a/rig.cfg", port="COM7", open_port="COM7")

        # Act
        code = self._run("me", answer=True)

        # Assert
        assert code == 1, "nothing to stop"
        assert "app.stop me in the session" in capsys.readouterr().err, "points to where me works"
        assert breadcrumbs.read_running(), "still running"

    @pytest.mark.slow  # a real termapy and a child session
    def test_yes_answers_for_you_with_no_terminal(self, state_dir, tmp_path):
        """-y stops the picked sessions from a pipe, where the answer would be no, and shows the assumed yes."""
        with _child_session(state_dir, answers=True) as (child, _):
            # Act
            result = subprocess.run(
                [sys.executable, "-m", "termapy", "--stop", "all", "-y"],
                capture_output=True,
                text=True,
                timeout=60,
                cwd=tmp_path,
                env={**os.environ, "TERMAPY_STATE_DIR": str(state_dir)},
            )

            # Assert
            assert result.returncode == 0, result.stderr
            assert "[y/N] y (--yes)" in result.stdout, "the log shows what was assumed"
            assert child.wait(timeout=10) == 0, "the session left when asked"

    def test_a_bad_timeout_is_refused(self, state_dir, capsys):
        """--stop all timeout=soon names the bad duration and stops nothing."""
        # Arrange
        Breadcrumb().write("cli", config="a/rig.cfg", port="COM7", open_port="COM7")

        # Act
        code = self._run("all timeout=soon", answer=True)

        # Assert
        assert (code, capsys.readouterr().err.strip()) == (1, "termapy: Invalid timeout: soon")
        assert breadcrumbs.read_running(), "still running"

    def test_no_answer_stops_nothing(self, state_dir, capsys):
        """Answering no leaves every session running and says so."""
        # Arrange
        Breadcrumb().write("cli", config="a/rig.cfg", port="COM7", open_port="COM7")

        # Act
        code = self._run("all", answer=False)

        # Assert
        assert code == 1, "the request was not carried out"
        assert "Nothing stopped." in capsys.readouterr().out
        assert breadcrumbs.read_running(), "still running"


class TestSessionTrail:
    """A session's breadcrumb follows it: start, connect, disconnect."""

    def test_the_breadcrumb_follows_connect_and_disconnect(self, cli_demo, state_dir):
        """Twice in a row: the open port appears on connect and clears on disconnect, each time."""
        # Arrange
        own = state_dir / "running" / f"{os.getpid()}.json"

        def open_port() -> str:
            return json.loads(own.read_text(encoding="utf-8"))["open_port"]

        # Act
        cli_demo._fire_app_start()
        at_start = open_port()
        steps = []
        for _ in range(2):
            cli_demo._connect()
            steps.append(open_port())
            cli_demo._disconnect()
            steps.append(open_port())

        # Assert
        record = json.loads(own.read_text(encoding="utf-8"))
        assert (record["frontend"], record["port"]) == ("cli", "DEMO")
        assert at_start == "", "nothing is open at start"
        assert steps == ["DEMO", "", "DEMO", ""], "connect names the port, disconnect clears it"

    def test_the_breadcrumb_carries_the_open_ports_settings(self, cli_demo, state_dir):
        """Connect records the settings and serial number, a baud change rewrites them, disconnect clears them."""
        # Arrange
        own = state_dir / "running" / f"{os.getpid()}.json"

        def port_fields() -> tuple[str, str]:
            record = json.loads(own.read_text(encoding="utf-8"))
            return record["settings"], record["port_serial"]

        cli_demo._fire_app_start()

        # Act
        cli_demo._connect()
        connected = port_fields()
        changed = cli_demo.repl.dispatch_full("/port.baud_rate 9600")
        after_baud = port_fields()
        cli_demo._disconnect()
        disconnected = port_fields()

        # Assert
        assert changed.success, changed.error
        assert connected == ("115200 8N1", "TERMAPY-DEMO"), "the simulator's settings and serial"
        assert after_baud == ("9600 8N1", "TERMAPY-DEMO"), "a settings change is rewritten"
        assert disconnected == ("", ""), "no port, no settings"

    def test_an_interactive_session_records_its_version(self, cli_demo, state_dir):
        """A CLI at its prompt is long-lived, so its breadcrumb carries the version."""
        # Act
        cli_demo._fire_app_start()

        # Assert
        record = json.loads((state_dir / "running" / f"{os.getpid()}.json").read_text("utf-8"))
        assert record["version"] == VERSION

    @pytest.mark.slow  # a fresh interpreter, so the breadcrumb is its own
    def test_a_one_shot_records_its_version_but_no_starter(self, tmp_path):
        """termapy -e answers fast: its breadcrumb skips the process walk; the version costs nothing."""
        # Arrange
        cfg_root = tmp_path / "cfg"
        cfg_root.mkdir()

        # Act
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "termapy",
                "--cli",
                "--demo",
                "--cfg-dir",
                str(cfg_root),
                "-e",
                "/app.alive.json",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            cwd=tmp_path,
            env={**os.environ, "TERMAPY_STATE_DIR": str(tmp_path / "state")},
        )

        # Assert
        envelope = json.loads(result.stdout)
        own = [record for record in envelope["data"] if record["this_session"]]
        assert [(record["version"], record["parent_pid"]) for record in own] == [(VERSION, None)]
        assert own[0]["port"], "the config's port, a free fact, is still there"
        assert (own[0]["open_port"], own[0]["settings"]) == (None, None), (
            "a one-shot whose command needs no port opens none, so there is no open port to record"
        )


class TestAppCommands:
    """/app.alive and /app.stop: the same breadcrumbs, from inside a session."""

    def test_alive_lists_this_session_marked(self, cli_demo, state_dir):
        """/app.alive answers a record per session and marks the one that ran it."""
        # Arrange
        cli_demo._fire_app_start()

        # Act
        result = cli_demo.repl.dispatch_full("/app.alive")

        # Assert
        assert result.success, result.error
        actual = [
            (record["pid"], record["frontend"], record["config"], record["this_session"])
            for record in result.data
        ]
        assert actual == [(os.getpid(), "cli", "rig", True)]

    def test_alive_json_carries_what_the_table_leaves_out(self, cli_demo, state_dir):
        """The paths and the port's serial number are in the record; the table has no room for them."""
        # Arrange
        cli_demo._fire_app_start()
        cli_demo._connect()

        # Act
        result = cli_demo.repl.dispatch_full("/app.alive")

        # Assert
        record = result.data[0]
        actual = {key: record[key] for key in ("python", "cwd", "port_serial", "settings")}
        assert actual == {
            "python": os.path.abspath(sys.executable),
            "cwd": os.getcwd(),
            "port_serial": "TERMAPY-DEMO",
            "settings": "115200 8N1",
        }

    def test_alive_table_drops_the_starter_first(self):
        """A narrow frontend loses STARTED BY first; the session's identity columns never go."""
        # Arrange
        from termapy.plugins.views import TableView

        crumb = _crumb(
            settings="115200 8N1", version="0.80.0", parent_pid=17604, parent_name="pwsh.exe"
        )
        view = TableView(
            breadcrumbs.SESSIONS_TITLE,
            "session",
            breadcrumbs.session_columns(),
            (breadcrumbs.session_record(crumb),),
        )

        def headers(width: int) -> list[str]:
            return next(text for text, _ in view.lines(width) if text.startswith("PID")).split()

        # Act
        wide = headers(200)
        narrow = headers(70)

        # Assert
        assert wide == [
            "PID",
            "MODE",
            "CONFIG",
            "PORT",
            "SETTINGS",
            "VERSION",
            "STARTED",
            "STARTED",
            "BY",
        ], "every column at full width"
        assert narrow[:4] == ["PID", "MODE", "CONFIG", "PORT"], "identity stays"
        assert "BY" not in narrow, "the starter goes first"

    def test_stop_ends_this_session_through_exit(self, cli_demo, state_dir):
        """Picked by its own target, the session is not killed: after a yes it leaves through /exit."""
        # Arrange
        cli_demo._fire_app_start()

        # Act
        with patch("builtins.input", return_value="y"):
            result = cli_demo.repl.dispatch_full("/app.stop rig")

        # Assert
        assert result.success, result.error
        assert cli_demo._exit_requested is True, "the session asked to exit, the clean way"

    def test_me_is_exit(self, cli_demo, state_dir):
        """/app.stop me ends this session the way /exit does, asking nothing."""
        # Arrange
        cli_demo._fire_app_start()

        # Act
        with patch("builtins.input", side_effect=AssertionError("/exit asks nothing")):
            result = cli_demo.repl.dispatch_full("/app.stop ME")

        # Assert
        assert result.success, result.error
        assert cli_demo._exit_requested is True, "the session leaves through /exit"

    def test_a_pid_picks_that_session(self, cli_demo, state_dir):
        """This session's own PID picks it: after a yes it leaves through /exit."""
        # Arrange
        cli_demo._fire_app_start()

        # Act
        with patch("builtins.input", return_value="y"):
            result = cli_demo.repl.dispatch_full(f"/app.stop {os.getpid()}")

        # Assert
        assert result.success, result.error
        assert cli_demo._exit_requested is True, "the PID was this session's"

    def test_all_includes_this_session(self, cli_demo, state_dir):
        """all means every session, this one too, which leaves last through /exit (tmux kill-server)."""
        # Arrange
        cli_demo._fire_app_start()

        # Act
        with patch("builtins.input", return_value="y"):
            result = cli_demo.repl.dispatch_full("/app.stop all")

        # Assert
        assert result.success, result.error
        assert cli_demo._exit_requested is True, "this session was part of all"

    def test_others_never_includes_this_session(self, cli_demo, state_dir):
        """others means every session but this one (tmux kill-session -a); alone, there is none."""
        # Arrange
        cli_demo._fire_app_start()

        # Act
        result = cli_demo.repl.dispatch_full("/app.stop others")

        # Assert
        assert (result.success, result.error) == (False, "No other termapy is running.")
        assert cli_demo._exit_requested is False, "this session keeps running"

    def test_a_no_keeps_this_session_open(self, cli_demo, state_dir):
        """Answering no to a target that picks this session leaves it running."""
        # Arrange
        cli_demo._fire_app_start()

        # Act
        with patch("builtins.input", return_value="n"):
            result = cli_demo.repl.dispatch_full("/app.stop rig")

        # Assert
        assert (result.success, result.error) == (False, "Nothing stopped.")
        assert cli_demo._exit_requested is False, "no exit was asked for"

    def test_bare_stop_lists_and_stops_nothing(self, cli_demo, state_dir):
        """Bare /app.stop is a query, as bare --stop is: /app.alive's answer, no question, no exit."""
        # Arrange
        cli_demo._fire_app_start()

        # Act
        with patch("builtins.input", side_effect=AssertionError("nothing to confirm")):
            bare = cli_demo.repl.dispatch_full("/app.stop")
        alive = cli_demo.repl.dispatch_full("/app.alive")

        # Assert
        assert (bare.success, bare.data) == (True, alive.data), "the same answer as /app.alive"
        assert cli_demo._exit_requested is False, "a listing ends nothing"

    @pytest.mark.rule("stop-asks-first")
    def test_a_waiting_prompt_ends_as_ctrl_d_when_asked(self, cli_demo):
        """A request while the CLI prompt waits for a line ends the prompt, as Ctrl+D does."""
        # Arrange
        from prompt_toolkit import PromptSession
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.output import DummyOutput

        with create_pipe_input() as pipe:
            cli_demo._session = PromptSession(input=pipe, output=DummyOutput())
            # Either order ends it: before the prompt starts, its pre_run does.
            asker = threading.Timer(0.2, cli_demo._leave_on_request, args=(99,))
            asker.start()

            # Act / Assert
            with pytest.raises(EOFError):
                cli_demo._session.prompt("> ", pre_run=cli_demo._end_prompt_if_asked)
            asker.join(10)

        # Assert
        assert cli_demo._exit_requested is True, "the loop ends instead of prompting again"

    @pytest.mark.rule("stop-asks-first")
    def test_a_request_before_the_script_starts_is_not_lost(self, cli_demo, tmp_path, capsys):
        """A request that came in while the session started stops its --run script before any line."""
        # Arrange
        script = tmp_path / "say.run"
        script.write_text("/echo the script ran\n", encoding="utf-8")
        cli_demo._run_script_mode(str(script))
        before = capsys.readouterr().out

        # Act
        cli_demo._leave_on_request(99)
        cli_demo._run_script_mode(str(script))
        after = capsys.readouterr().out

        # Assert
        assert "the script ran" in before, "with no request the script runs"
        assert "the script ran" not in after, "start_script's reset did not swallow the request"

    @pytest.mark.rule("stop-asks-first")
    def test_a_prompt_that_starts_after_the_request_ends_at_once(self, cli_demo):
        """A request already in when the prompt starts ends it at once, and a script stops too."""
        # Arrange
        from prompt_toolkit import PromptSession
        from prompt_toolkit.input import create_pipe_input
        from prompt_toolkit.output import DummyOutput

        cli_demo._leave_on_request(99)
        with create_pipe_input() as pipe:
            cli_demo._session = PromptSession(input=pipe, output=DummyOutput())

            # Act / Assert
            with pytest.raises(EOFError):
                cli_demo._session.prompt("> ", pre_run=cli_demo._end_prompt_if_asked)

        # Assert
        assert cli_demo.repl._script_stop.is_set(), "a running script stops at its next line"

    @pytest.mark.slow  # a child process
    @pytest.mark.rule("stop-asks-first")
    def test_a_session_that_does_not_leave_fails_with_the_command(self, cli_demo, state_dir):
        """/app.stop all fails naming the session that stayed and its command, and this session stays."""
        # Arrange
        cli_demo._fire_app_start()
        with _child_session(state_dir, config="probe.cfg") as (child, crumb):
            # Act -- a short timeout= instead of the default wait
            with patch("builtins.input", return_value="y"):
                result = cli_demo.repl.dispatch_full("/app.stop all timeout=300ms")

            # Assert
            assert result.success is False, "a session is still running"
            assert f"Could not shut down process {crumb.pid}" in result.error, result.error
            assert breadcrumbs.kill_command(crumb.pid) in result.error, "the command to end it"
            assert child.poll() is None, "termapy ended nothing"
            assert cli_demo._exit_requested is False, "this session stays open to show why"

    def test_a_yes_session_answers_its_own_questions(self, tmp_path, state_dir, capsys):
        """A CLI started with -y answers /app.stop's question itself and leaves through /exit."""
        # Arrange
        from termapy.cli import CLITerminal

        serial = default_cfg()["serial"]
        assert isinstance(serial, dict)
        cfg = {**default_cfg(), "serial": {**serial, "port": "DEMO"}, "auto_connect": False}
        config_path = tmp_path / "rig" / "rig.cfg"
        config_path.parent.mkdir()
        config_path.write_text(json.dumps(cfg), encoding="utf-8")
        cli = CLITerminal(cfg, str(config_path), assume_yes=True)
        cli._fire_app_start()

        # Act
        with patch("builtins.input", side_effect=AssertionError("--yes asks no one")):
            result = cli.repl.dispatch_full("/app.stop rig")

        # Assert
        assert result.success, result.error
        assert cli._exit_requested is True, "the yes was given, so the session leaves"
        assert "[y/N] y (--yes)" in capsys.readouterr().out, "the assumed answer is shown"

    def test_stop_is_out_of_an_agents_reach(self, cli_demo):
        """/app.stop needs a person and a yes, which MCP has neither of, so an agent cannot end sessions."""
        # Act
        plugin = cli_demo.repl.plugin_for("app.stop")

        # Assert
        assert plugin is not None, "/app.stop is registered"
        assert (plugin.needs.interactive, plugin.needs.confirm_dialog) == (True, True)

    @pytest.mark.slow
    def test_stop_suggests_then_asks_then_stops(self, cli_demo, state_dir):
        """Twice in a row: a typo gets a suggestion, a no keeps the other session, then others stops it alone."""
        # Arrange
        cli_demo._fire_app_start()
        with _child_session(state_dir, config="probe.cfg", open_port="COM9", answers=True) as (
            child,
            _,
        ):
            # Act
            typo = cli_demo.repl.dispatch_full("/app.stop prbe")
            with patch("builtins.input", return_value="n"):
                declined = cli_demo.repl.dispatch_full("/app.stop probe")
            still_running = child.poll() is None
            with patch("builtins.input", return_value="y"):
                stopped = cli_demo.repl.dispatch_full("/app.stop others")

            # Assert
            assert typo.error == "No running termapy matches prbe -- did you mean probe?"
            assert (declined.success, declined.error) == (False, "Nothing stopped.")
            assert still_running, "a no left the other session running"
            assert stopped.success, stopped.error
            assert child.wait(timeout=10) is not None, "the other session's process has exited"
            assert cli_demo._exit_requested is False, "others left this session running"


def _held_error() -> Exception:
    """An open that failed because another process holds the port, as pyserial chains it."""
    outer = Exception("could not open port")
    outer.__cause__ = PermissionError("Access is denied")
    return outer


def _locked_error() -> Exception:
    """A POSIX open whose exclusive lock another process holds, as pyserial raises it inside its except."""
    import errno

    from serial import SerialException

    outer = SerialException(errno.EAGAIN, "Could not exclusively lock port COM9: busy")
    outer.__context__ = BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable")
    return outer


@pytest.mark.rule("busy-port-names-session")
class TestBusyPortNamesItsSession:
    """A port another termapy holds is reported as held by that session, with what stops it (review 2026-11-19, M8)."""

    @pytest.mark.slow  # a child session
    def test_the_holder_is_named_with_its_pid_config_and_how_to_stop_it(self, state_dir):
        """The message names the session's frontend, PID and config, and both commands that ask it to leave."""
        from termapy.serial_engine import classify_serial_error

        with _child_session(state_dir, config="rig.cfg", open_port="COM9") as (_child, crumb):
            # Act
            actual = classify_serial_error(_held_error(), "COM9")

        # Assert
        expected = (
            f"in use by termapy cli, PID {crumb.pid}, config rig -- stop it with "
            f"/app.stop {crumb.pid}, or termapy --stop {crumb.pid} from a shell"
        )
        assert actual == expected, "the session, and how to free the port"

    @pytest.mark.slow  # a child session
    def test_a_serial_number_is_matched_as_the_port_it_names(self, state_dir):
        """A config naming its port by USB serial number finds the session holding that physical port."""
        from termapy.port_control import _build_demo_fleet
        from termapy.serial_engine import classify_serial_error

        # Arrange -- in the demo fleet serial A1B2C3D4 is COM3
        with _child_session(state_dir, open_port="COM3") as (_child, crumb):
            # Act
            actual = classify_serial_error(_held_error(), "A1B2C3D4", source=_build_demo_fleet)

        # Assert
        assert actual.startswith(f"COM3 is in use by termapy cli, PID {crumb.pid}"), (
            f"the alias resolves to the physical port its holder names: {actual}"
        )

    @pytest.mark.slow  # a child session
    def test_a_refused_lock_names_the_holder_too(self, state_dir):
        """On macOS and Linux a second termapy meets the first's lock, not a refused open: the session is named all the same."""
        from termapy.serial_engine import classify_serial_error

        with _child_session(state_dir, open_port="COM9") as (_child, crumb):
            # Act
            actual = classify_serial_error(_locked_error(), "COM9")

        # Assert
        assert actual.startswith(f"in use by termapy cli, PID {crumb.pid}"), (
            f"a refused lock is a busy port: {actual}"
        )

    def test_a_real_refused_lock_reads_as_in_use(self, state_dir):
        """pyserial's own error for a pty another open_serial holds reads as in use, not as an errno."""
        import serial

        from termapy.config import open_serial
        from termapy.defaults import DEFAULT_CFG
        from termapy.serial_engine import classify_serial_error

        if sys.platform == "win32":
            pytest.skip("Windows refuses the open itself; the lock is POSIX's")

        # Arrange -- one open holds the pty's exclusive lock
        master, slave = os.openpty()
        port = os.ttyname(slave)
        cfg = {"serial": {**DEFAULT_CFG["serial"], "port": port}}
        first = open_serial(cfg)
        try:
            with pytest.raises(serial.SerialException) as refused:
                open_serial(cfg)
        finally:
            first.close()
            os.close(slave)
            os.close(master)

        # Act
        actual = classify_serial_error(refused.value, port)

        # Assert
        assert actual.startswith("In use by another program"), actual

    def test_a_refused_lock_no_session_holds_says_another_program(self, state_dir):
        """A lock refused with no termapy holding the port reads as in use, never as a raw errno."""
        from termapy.serial_engine import classify_serial_error

        # Act
        actual = classify_serial_error(_locked_error(), "COM9")

        # Assert
        assert actual.startswith("In use by another program"), actual

    def test_this_sessions_own_hold_suggests_nothing(self, state_dir):
        """A port this process holds reads as this session, with no command to stop itself."""
        from termapy.serial_engine import classify_serial_error

        # Arrange
        crumb = Breadcrumb()
        crumb.write("cli", open_port="COM9")
        try:
            # Act
            actual = classify_serial_error(_held_error(), "COM9")
        finally:
            crumb.remove()

        # Assert
        assert actual == "in use by this session", "no stop suggested for oneself"

    def test_a_port_no_session_holds_keeps_the_general_answer(self, state_dir):
        """With no breadcrumb naming the port, the answer is the general one, never a guessed session."""
        from termapy.serial_engine import classify_serial_error

        # Act
        actual = classify_serial_error(_held_error(), "COM9")

        # Assert
        assert "termapy" not in actual, f"no session is named: {actual}"
        assert actual.startswith("Permission denied"), "the general in-use answer"


@pytest.fixture
def cli_demo(tmp_path):
    """A CLI session on the DEMO simulator, its config on disk, with someone at its terminal.

    ``can_ask`` says a person can answer, so a question is asked and a
    test answers it through a patched ``input``.
    """
    from termapy.cli import CLITerminal

    serial = default_cfg()["serial"]
    assert isinstance(serial, dict)
    cfg = {**default_cfg(), "serial": {**serial, "port": "DEMO"}, "auto_connect": False}
    config_path = tmp_path / "rig" / "rig.cfg"
    config_path.parent.mkdir()
    config_path.write_text(json.dumps(cfg), encoding="utf-8")
    cli = CLITerminal(cfg, str(config_path))
    cli.can_ask = True
    yield cli
    if cli.engine.is_connected:
        cli._disconnect()


@pytest.mark.rule("session-kinds-one-table")
class TestSessionKinds:
    """A session's kind is a row of breadcrumbs.SESSION_KINDS, and a kind is an /app.stop target."""

    def test_a_kind_picks_every_session_of_it(self):
        """serve picks every port server and nothing else; a near miss is answered with the kind."""
        # Arrange
        crumbs = [
            _crumb(pid=1, frontend="serve", config="", port="COM3", open_port="COM3"),
            _crumb(pid=2, frontend="tui"),
            _crumb(pid=3, frontend="serve", config="", port="DEMO", open_port="DEMO"),
        ]

        # Act
        picked = [crumb.pid for crumb in breadcrumbs.select(crumbs, "serve")]
        by_case = [crumb.pid for crumb in breadcrumbs.select(crumbs, "SERVE")]
        hint = breadcrumbs.suggest(crumbs, "serv")

        # Assert
        assert picked == [1, 3], "every port server, no other kind"
        assert by_case == [1, 3], "a kind is read in any case, as a config name is"
        assert hint == " -- did you mean serve?", "the running kinds are offered"


@pytest.mark.rule("serve-opens-like-a-session")
class TestServeCrumb:
    """A --serve process holds several ports, and its breadcrumb names each."""

    def test_a_serve_crumb_holds_each_of_its_ports(self):
        """open_port lists every served device; the holder lookup and --stop find the server by any one of them."""
        from termapy.port_control import crumb_holding

        # Arrange
        server = _crumb(
            pid=7,
            frontend="serve",
            config="",
            port=breadcrumbs.PORT_LIST_SEPARATOR.join(["BG03U7VTA", "COM4"]),
            open_port=breadcrumbs.PORT_LIST_SEPARATOR.join(["COM7", "COM4"]),
        )
        crumbs = [server, _crumb(pid=8, port="COM9", open_port="COM9")]

        # Act
        actual = (
            server.open_ports,
            crumb_holding("COM4", crumbs),
            [crumb.pid for crumb in breadcrumbs.select(crumbs, "COM7")],
            [crumb.pid for crumb in breadcrumbs.select(crumbs, "BG03U7VTA")],
        )

        # Assert
        assert actual == (("COM7", "COM4"), server, [7], [7])

    @pytest.mark.slow  # a --serve process
    @pytest.mark.sw_loopback
    def test_app_stop_serve_stops_a_port_server(self, cli_demo, state_dir):
        """A running termapy --serve is the serve kind in /app.alive, and /app.stop serve stops it: it exits 0 and its TCP port closes."""
        import socket

        # Arrange -- a free TCP port on this machine for the server to take
        with socket.create_server(("127.0.0.1", 0)) as probe:
            tcp_port = probe.getsockname()[1]
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "termapy",
                "--serve",
                f"loop://={tcp_port}",
                "--listen",
                "127.0.0.1",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env={**os.environ, "TERMAPY_STATE_DIR": str(state_dir)},
        )
        try:
            assert server.stdout is not None
            assert any("->" in line for line in iter(server.stdout.readline, "")), "the banner"
            crumb = next(
                (crumb for crumb in breadcrumbs.read_running() if crumb.frontend == "serve"), None
            )
            cli_demo._fire_app_start()

            # Act
            with patch("builtins.input", return_value="y"):
                stopped = cli_demo.repl.dispatch_full("/app.stop serve")

            # Assert
            assert crumb is not None and crumb.open_ports == ("loop://",), (
                "the serve kind, its port"
            )
            assert crumb.address == (f"rfc2217://127.0.0.1:{tcp_port}",), "and where it answers"
            assert stopped.success, stopped.error
            assert server.wait(timeout=10) == 0, "it left when asked, as a session does"
            with pytest.raises(OSError):
                socket.create_connection(("127.0.0.1", tcp_port), timeout=0.5)
        finally:
            if server.poll() is None:
                running = [
                    crumb for crumb in breadcrumbs.read_running() if crumb.frontend == "serve"
                ]
                for crumb in running:
                    _end(crumb)
                server.kill()


@pytest.mark.rule("serve-opens-like-a-session")
class TestServerAddress:
    """A server's breadcrumb names where it answers and who is on each port, and --alive shows it."""

    def test_an_address_and_its_clients_round_trip(self, state_dir):
        """Written as JSON lists, read back as the same tuples; the record carries them as lists."""
        # Arrange
        crumb_file = Breadcrumb()
        urls = ["rfc2217://192.168.1.57:2217", "rfc2217://192.168.1.57:2218"]

        # Act
        crumb_file.write(
            "serve", open_port="COM7, COM4", address=urls, clients=["192.168.1.20", ""]
        )
        crumb = breadcrumbs._load(crumb_file.path)
        crumb_file.remove()

        # Assert
        assert crumb is not None
        assert (crumb.address, crumb.clients) == (tuple(urls), ("192.168.1.20", ""))
        record = breadcrumbs.session_record(crumb)
        assert (record["address"], record["clients"]) == (urls, ["192.168.1.20", ""]), "JSON lists"

    @pytest.mark.parametrize("value", [None, "rfc2217://host:2217", 7])
    def test_an_older_or_odd_breadcrumb_has_no_address(self, state_dir, value):
        """A breadcrumb with no address list (an older termapy's, or a bad one) still loads, with none."""
        # Arrange
        path = breadcrumbs.running_dir() / "4242.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {"pid": 4242, "token": "t", "started": "2026-11-24T09:00:00", "frontend": "cli"}
        if value is not None:
            record["address"] = value
        path.write_text(json.dumps(record), encoding="utf-8")

        # Act
        crumb = breadcrumbs._load(path)

        # Assert
        assert crumb is not None, "the session is still listed"
        assert (crumb.address, crumb.clients) == ((), ())

    def test_the_alive_table_shows_where_a_server_answers(self):
        """ADDRESS names each URL without its scheme and the client on it, and hides when no server runs."""
        from termapy.plugins.views import TableView

        # Arrange
        server = _crumb(
            frontend="serve",
            config="",
            open_port="COM7, COM4",
            address=("rfc2217://192.168.1.57:2217", "rfc2217://192.168.1.57:2218"),
            clients=("192.168.1.20", ""),
        )
        web = _crumb(
            pid=9, frontend="web", config="", open_port="", address=("http://localhost:8000",)
        )

        def table(*crumbs: Crumb) -> list[str]:
            view = TableView(
                breadcrumbs.SESSIONS_TITLE,
                "session",
                breadcrumbs.session_columns(),
                tuple(breadcrumbs.session_record(crumb) for crumb in crumbs),
            )
            return [text for text, _ in view.lines(200)]

        # Act
        with_servers = "\n".join(table(server, web))
        sessions_only = "\n".join(table(_crumb()))

        # Assert
        assert "192.168.1.57:2217 (192.168.1.20), 192.168.1.57:2218" in with_servers
        assert "localhost:8000" in with_servers, "a web server's address too"
        assert "rfc2217://" not in with_servers, "MODE says which kind of server it is"
        assert "ADDRESS" not in sessions_only, "no server running, no column"

    @pytest.mark.parametrize(
        ("host", "expected"),
        [("192.168.1.57", "rfc2217://192.168.1.57:2217"), ("fe80::1", "rfc2217://[fe80::1]:2217")],
    )
    def test_a_listen_url_brackets_an_ipv6_address(self, host, expected):
        """listen_url is the one spelling of a server's address; an IPv6 host goes in brackets."""
        assert breadcrumbs.listen_url("rfc2217", host, 2217) == expected


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to replace an open file")
class TestARewriteWhileAReaderHoldsTheFile:
    """A breadcrumb rewrite outlasts a reader that has the file open for a moment, and gives up quietly on one that keeps it."""

    @pytest.mark.timing
    def test_a_reader_holding_it_briefly_does_not_lose_the_rewrite(self, state_dir):
        """The replace is tried again while the reader holds the file, so --alive shows the new state."""
        # Arrange
        crumb = breadcrumbs.Breadcrumb()
        crumb.write("cli", port="COM1")
        reader = open(crumb.path, "rb")  # noqa: SIM115 -- held open across the rewrite on purpose
        threading.Timer(0.02, reader.close).start()

        # Act
        crumb.write("cli", port="COM2")

        # Assert
        assert json.loads(crumb.path.read_text(encoding="utf-8"))["port"] == "COM2", (
            "rewritten, not lost"
        )

    def test_a_reader_that_keeps_it_leaves_the_old_one_and_no_error(self, state_dir):
        """With the file held through every try, the write gives up without raising and the old breadcrumb stands."""
        # Arrange
        crumb = breadcrumbs.Breadcrumb()
        crumb.write("cli", port="COM1")

        # Act
        with open(crumb.path, "rb"):
            crumb.write("cli", port="COM2")

        # Assert
        assert json.loads(crumb.path.read_text(encoding="utf-8"))["port"] == "COM1", (
            "the last good one"
        )
