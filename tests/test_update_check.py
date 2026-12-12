"""The weekly update check: when it may ask PyPI, what it sends, what it takes from the reply, and that every failure is silent."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from termapy import diag_log, update_check

pytestmark = pytest.mark.rule("update-check-limits")

# -- Fixtures ----------------------------------------------------------------


@pytest.fixture
def pin_state_dir(monkeypatch, tmp_path):
    """Redirect the app state and config folders to tmp_path for the duration of the test."""
    monkeypatch.setenv("TERMAPY_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("TERMAPY_CONFIG_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def freeze_time(monkeypatch):
    """Freeze update_check._now() to a settable datetime."""
    holder = {"now": datetime(2026, 6, 1, 12, 0, tzinfo=UTC)}
    monkeypatch.setattr(update_check, "_now", lambda: holder["now"])
    return holder


@pytest.fixture
def mock_pypi(monkeypatch):
    """Pin update_check._fetch_pypi_latest to a settable return value, counting the times it is ``asked``."""
    holder: dict[str, Any] = {"result": None, "asked": 0}

    def _answer() -> str | None:
        holder["asked"] += 1
        return holder["result"]

    monkeypatch.setattr(update_check, "_fetch_pypi_latest", _answer)
    return holder


@pytest.fixture(autouse=True)
def pin_check_interval(monkeypatch):
    """Tests assume the 7-day check interval regardless of any dev
    override of the constant.  Applied automatically."""
    monkeypatch.setattr(update_check, "_CHECK_INTERVAL_DAYS", 7)


def _write_state(tmp_path: Path, state: dict) -> None:
    """Seed state.json with only the update_check slice populated."""
    (tmp_path / "state.json").write_text(json.dumps({"update_check": state}))


def _read_state(tmp_path: Path) -> dict:
    """Return the update_check slice of state.json (empty if missing)."""
    path = tmp_path / "state.json"
    if not path.exists():
        return {}
    whole = json.loads(path.read_text())
    return whole.get("update_check") or {}


@pytest.fixture
def due(pin_state_dir, freeze_time):
    """A state whose last attempt is 8 days old, so the next check may ask; returns its folder."""
    last = freeze_time["now"] - timedelta(days=8)
    _write_state(pin_state_dir, {"last_checked": last.isoformat()})
    return pin_state_dir


# -- Happy path --------------------------------------------------------------


class TestHappyPath:
    def test_a_due_check_returns_the_newer_version(self, due, freeze_time, mock_pypi):
        """A check whose week is up returns a newer release and stamps the time."""
        # Arrange
        mock_pypi["result"] = "0.61.0"

        # Act
        actual = update_check.check(current_version="0.60.0")

        # Assert
        assert actual == "0.61.0", "new version returned for the Update button"
        assert _read_state(due)["last_checked"] == freeze_time["now"].isoformat()


# -- A new install asks nothing for a week -----------------------------------


class TestFirstWeek:
    def test_a_new_install_asks_nothing_until_a_week_has_passed(
        self, pin_state_dir, freeze_time, mock_pypi
    ):
        """Started every day for 15 days, a new install asks PyPI on day 7 and day 14 alone."""
        # Arrange
        mock_pypi["result"] = "0.61.0"
        first = freeze_time["now"]
        asked_on = []

        # Act
        for day in range(15):
            freeze_time["now"] = first + timedelta(days=day)
            before = mock_pypi["asked"]
            update_check.check(current_version="0.60.0")
            if mock_pypi["asked"] > before:
                asked_on.append(day)

        # Assert
        assert asked_on == [7, 14]

    def test_a_machine_that_never_reaches_pypi_asks_once_a_week(
        self, pin_state_dir, freeze_time, mock_pypi
    ):
        """With every attempt failing, 10 starts a day for 15 days make two attempts, not one per start."""
        # Arrange
        mock_pypi["result"] = None
        first = freeze_time["now"]

        # Act
        for start in range(150):
            freeze_time["now"] = first + timedelta(hours=2.4 * start)
            update_check.check(current_version="0.60.0")

        # Assert
        assert mock_pypi["asked"] == 2

    def test_a_clock_set_back_starts_a_new_week(self, pin_state_dir, freeze_time, mock_pypi):
        """A last attempt in the future is replaced by now, so the check waits a week rather than forever."""
        # Arrange
        now = freeze_time["now"]
        _write_state(pin_state_dir, {"last_checked": (now + timedelta(days=900)).isoformat()})

        # Act
        update_check.check(current_version="0.60.0")
        asked_now = mock_pypi["asked"]
        freeze_time["now"] = now + timedelta(days=7)
        update_check.check(current_version="0.60.0")

        # Assert
        assert (asked_now, mock_pypi["asked"]) == (0, 1)

    def test_no_request_when_the_attempt_cannot_be_recorded(self, due, freeze_time, mock_pypi):
        """A state file that cannot be replaced means no request, not one at every start."""
        # Arrange: a folder where the state file should be, so nothing can be read or written.
        (due / "state.json").unlink()
        (due / "state.json").mkdir()

        # Act
        for _start in range(3):
            freeze_time["now"] += timedelta(days=8)
            update_check.check(current_version="0.60.0")

        # Assert
        assert mock_pypi["asked"] == 0


# -- The off switch ----------------------------------------------------------


class TestOffSwitch:
    @pytest.mark.parametrize(
        "text",
        [
            pytest.param('{"update_check": false}', id="false"),
            pytest.param('{"update_check": "off"}', id="a word that means no"),
            pytest.param('{"update_check": "nope"}', id="a word that means nothing"),
            pytest.param('{"update_check": null}', id="null"),
            pytest.param('{"update_check": false', id="broken JSON"),
            pytest.param('["update_check"]', id="not an object"),
        ],
    )
    def test_off_or_unreadable_asks_nothing(self, due, mock_pypi, text):
        """An update_check that says no, or a config.json that cannot be understood, makes no request."""
        # Arrange
        (due / "config.json").write_text(text, encoding="utf-8")
        mock_pypi["result"] = "0.61.0"

        # Act
        actual = update_check.check(current_version="0.60.0")

        # Assert
        assert (actual, mock_pypi["asked"]) == (None, 0)

    @pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16"])
    def test_off_as_powershell_saves_it(self, due, mock_pypi, encoding):
        """A config.json PowerShell wrote, with a byte-order mark or in UTF-16, still turns the check off."""
        # Arrange
        (due / "config.json").write_bytes('{"update_check": false}'.encode(encoding))

        # Act
        update_check.check(current_version="0.60.0")

        # Assert
        assert mock_pypi["asked"] == 0

    @pytest.mark.parametrize(
        "text", [None, "{}", '{"update_check": true}', '{"update_check": "on"}']
    )
    def test_on_unless_told_otherwise(self, due, mock_pypi, text):
        """No config.json, one without the setting, or one that says yes leaves the weekly check on."""
        # Arrange
        if text is not None:
            (due / "config.json").write_text(text, encoding="utf-8")
        mock_pypi["result"] = "0.61.0"

        # Act
        actual = update_check.check(current_version="0.60.0")

        # Assert
        assert (actual, mock_pypi["asked"]) == ("0.61.0", 1)

    def test_off_hides_the_cached_answer(self, pin_state_dir):
        """With the check off the tooltip gets nothing to say, whatever an earlier check found."""
        # Arrange
        _write_state(pin_state_dir, {"latest_seen": "0.67.0"})
        (pin_state_dir / "config.json").write_text('{"update_check": false}', encoding="utf-8")

        # Act / Assert
        assert update_check.cached_status("0.66.0") == (None, False)

    def test_a_typed_command_still_asks(self, pin_state_dir, mock_pypi):
        """/app.ver.latest's check_now asks with the setting off: someone typed it."""
        # Arrange
        (pin_state_dir / "config.json").write_text('{"update_check": false}', encoding="utf-8")
        mock_pypi["result"] = "0.66.1"

        # Act / Assert
        assert update_check.check_now("0.66.0") == ("0.66.1", True)


# -- The request itself, against a local server ------------------------------


class _Pypi:
    """A web server on this machine that records each request and answers as told."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, dict[str, str]]] = []
        self.status = 200
        self.reason: str | None = None
        self.headers: dict[str, str] = {}
        self.body = b""
        pypi = self

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                pypi.requests.append((self.path, dict(self.headers)))
                self.send_response(pypi.status, pypi.reason)
                for name, value in pypi.headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(pypi.body)

            def log_message(self, format: str, *args: object) -> None:
                """Keep the test output clean."""

        self.server = HTTPServer(("127.0.0.1", 0), _Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/pypi/termapy/json"


@pytest.fixture
def pypi() -> Iterator[_Pypi]:
    """A running ``_Pypi``, stopped at the end of the test."""
    stand_in = _Pypi()
    thread = threading.Thread(target=stand_in.server.serve_forever, daemon=True)
    thread.start()
    yield stand_in
    stand_in.server.shutdown()
    stand_in.server.server_close()
    thread.join(timeout=5)


def _says(version: object) -> bytes:
    """PyPI's reply, as far as termapy reads it, naming ``version``."""
    return json.dumps({"info": {"version": version}}).encode()


class TestRequest:
    def test_one_get_that_says_only_termapy(self, pypi):
        """One request, whose headers name the program and nothing about its version, user or machine."""
        # Arrange
        pypi.body = _says("0.61.0")

        # Act
        actual = update_check._fetch_pypi_latest(pypi.url)

        # Assert
        [(path, headers)] = pypi.requests
        headers.pop("Host")
        assert (actual, path) == ("0.61.0", "/pypi/termapy/json")
        assert headers == {
            "Accept-Encoding": "identity",
            "Accept": "application/json",
            "User-Agent": "termapy",
            "Connection": "close",
        }

    def test_it_asks_pypi_over_https(self):
        """The address it asks unless a test says otherwise is termapy's own page on pypi.org."""
        assert update_check._PYPI_JSON_URL == "https://pypi.org/pypi/termapy/json"

    def test_a_redirect_is_not_followed(self, pypi):
        """A redirect ends the check: the second address is never asked."""
        # Arrange
        pypi.status, pypi.headers = 302, {"Location": "/elsewhere"}
        pypi.body = _says("0.61.0")

        # Act
        actual = update_check._fetch_pypi_latest(pypi.url)

        # Assert
        assert (actual, len(pypi.requests)) == (None, 1)

    @pytest.mark.parametrize(
        "make_body",
        [
            pytest.param(lambda: b"", id="nothing"),
            pytest.param(lambda: b"<html>log in to the guest network</html>", id="a login page"),
            pytest.param(lambda: b"\xff\xfe\x00", id="not text"),
            pytest.param(lambda: b"[" * 500_000, id="JSON nested half a million deep"),
            pytest.param(lambda: b'{"info": []}', id="another shape"),
            pytest.param(lambda: b'{"info": {}}', id="no version"),
            pytest.param(lambda: _says(None), id="a null version"),
            pytest.param(lambda: _says("[red]9.9[/]"), id="markup for a version"),
            pytest.param(lambda: _says("9." * 40 + "9"), id="a version 81 characters long"),
            pytest.param(lambda: _says("9.9") + b" " * 1_000_000, id="over the size limit"),
        ],
    )
    def test_a_reply_that_is_not_a_version_is_dropped(self, pypi, make_body: Callable[[], bytes]):
        """Anything but a version number in a reply of at most 1 MB is no answer, and raises nothing."""
        # Arrange
        pypi.body = make_body()

        # Act / Assert
        assert update_check._fetch_pypi_latest(pypi.url) is None

    @pytest.mark.parametrize(
        ("status", "headers", "body", "reason"),
        [
            pytest.param(404, {}, b"", "HTTPError: HTTP Error 404: Not Found", id="page gone"),
            pytest.param(
                301, {"Location": "/new"}, b"", "HTTPError: HTTP Error 301: ", id="page moved"
            ),
            pytest.param(200, {}, b'{"project": {}}', "KeyError: 'info'", id="reply changed shape"),
            pytest.param(
                200,
                {},
                _says("soon"),
                "ValueError: the reply names no valid version",
                id="no version",
            ),
        ],
    )
    def test_a_changed_pypi_is_one_log_line_a_week_and_nothing_on_screen(
        self,
        pin_state_dir,
        freeze_time,
        pypi,
        monkeypatch,
        caplog,
        capsys,
        status,
        headers,
        body,
        reason,
    ):
        """With PyPI's page gone, moved or changed, 10 starts a day for 15 days log two lines that say why."""
        # Arrange: the real request, sent to this machine's stand-in.
        pypi.status, pypi.headers, pypi.body = status, headers, body
        fetch = update_check._fetch_pypi_latest
        monkeypatch.setattr(update_check, "_fetch_pypi_latest", lambda: fetch(pypi.url))
        first = freeze_time["now"]

        # Act
        with caplog.at_level(logging.WARNING, logger=diag_log.LOGGER_NAME):
            for start in range(150):
                freeze_time["now"] = first + timedelta(hours=2.4 * start)
                assert update_check.check(current_version="0.60.0") is None

        # Assert
        lines = [record.getMessage() for record in caplog.records if "PyPI" in record.getMessage()]
        assert len(lines) == 2, lines
        assert all(line.startswith(f"no termapy version from PyPI: {reason}") for line in lines)
        assert all(record.exc_info is None for record in caplog.records), "a line, no traceback"
        assert capsys.readouterr() == ("", "")

    def test_a_reason_the_server_wrote_is_one_short_plain_line(self, pypi, caplog):
        """A status line full of escape codes is logged without them, at most 200 characters of it."""
        # Arrange
        pypi.status, pypi.reason = 500, "\x1b[2J" + "x" * 1000

        # Act
        with caplog.at_level(logging.WARNING, logger=diag_log.LOGGER_NAME):
            update_check._fetch_pypi_latest(pypi.url)

        # Assert
        [line] = [record.getMessage() for record in caplog.records if "PyPI" in record.getMessage()]
        assert line.isprintable()
        assert len(line) < 250

    def test_a_server_that_is_not_a_web_server_is_no_answer(self, pypi):
        """A reply that is not HTTP at all raises nothing: /app.ver.latest reports PyPI as unreachable."""
        # Arrange: a header line longer than http.client takes.
        pypi.headers = {"X-Long": "x" * 70_000}

        # Act / Assert
        assert update_check._fetch_pypi_latest(pypi.url) is None


# -- 7-day check interval ----------------------------------------------------


class TestCheckInterval:
    def test_recent_check_skips_fetch(self, pin_state_dir, freeze_time, mock_pypi, monkeypatch):
        """Inside the 7-day window with a cached version, PyPI is never contacted."""
        # Arrange - last check was 1 day ago AND a version is already
        # cached, so the throttle applies; fetch must not be called.
        now = freeze_time["now"]
        _write_state(
            pin_state_dir,
            {
                "last_checked": (now - timedelta(days=1)).isoformat(),
                "latest_seen": "0.60.0",
            },
        )
        fetch_called = [False]

        def _fail_if_fetched():
            fetch_called[0] = True
            return "0.61.0"

        monkeypatch.setattr(update_check, "_fetch_pypi_latest", _fail_if_fetched)

        # Act
        actual = update_check.check(current_version="0.60.0")

        # Assert
        assert actual is None, "returns None when inside 7-day window"
        assert fetch_called[0] is False, "skips network when inside window"

    def test_old_check_triggers_fetch(self, pin_state_dir, freeze_time, mock_pypi):
        """A check older than the window fetches again and reports the newer release."""
        # Arrange - last check was 10 days ago; due for new check.
        now = freeze_time["now"]
        _write_state(
            pin_state_dir,
            {"last_checked": (now - timedelta(days=10)).isoformat()},
        )
        mock_pypi["result"] = "0.61.0"

        # Act
        actual = update_check.check(current_version="0.60.0")

        # Assert
        assert actual == "0.61.0", "fetches and returns after 7-day window"

    def test_exactly_7_days_is_due(self, pin_state_dir, freeze_time, mock_pypi):
        """The window boundary is inclusive: exactly 7 days old is due for a check."""
        # Arrange - last check exactly 7 days ago is due (>=).
        now = freeze_time["now"]
        _write_state(
            pin_state_dir,
            {"last_checked": (now - timedelta(days=7)).isoformat()},
        )
        mock_pypi["result"] = "0.61.0"

        # Act
        actual = update_check.check(current_version="0.60.0")

        # Assert
        assert actual == "0.61.0", "7 days exact is eligible"


# -- Version comparison ------------------------------------------------------


class TestVersionCompare:
    def test_same_version_returns_none(self, due, mock_pypi):
        """PyPI matching the installed version produces no update banner."""
        # Arrange - PyPI reports the same version we're running.
        mock_pypi["result"] = "0.60.0"

        # Act
        actual = update_check.check(current_version="0.60.0")

        # Assert
        assert (actual, mock_pypi["asked"]) == (None, 1), "no banner when versions match"

    def test_older_version_returns_none(self, due, mock_pypi):
        """A dev install ahead of PyPI is never told to downgrade."""
        # Arrange - user is ahead of PyPI (dev install).
        mock_pypi["result"] = "0.59.0"

        # Act
        actual = update_check.check(current_version="0.60.0")

        # Assert
        assert (actual, mock_pypi["asked"]) == (None, 1), "no banner when PyPI is older"


# -- Fetch failure -----------------------------------------------------------


class TestFetchFailure:
    def test_pypi_unreachable_returns_none(self, due, freeze_time, mock_pypi):
        """A failed fetch still stamps the attempt so a flaky network is not hammered."""
        # Arrange - _fetch_pypi_latest returns None on any network issue.
        mock_pypi["result"] = None

        # Act
        actual = update_check.check(current_version="0.60.0")

        # Assert
        assert actual is None, "network failure is silent"
        assert _read_state(due)["last_checked"] == freeze_time["now"].isoformat(), (
            "records the attempt so we don't hammer on flaky net"
        )


# -- State file corruption ---------------------------------------------------


class TestStateCorruption:
    def test_malformed_json_treated_as_empty(self, pin_state_dir, freeze_time, mock_pypi):
        """A corrupt state.json reads as a new install: nothing is asked, and the next check is in a week."""
        # Arrange - write junk bytes where JSON should be.
        (pin_state_dir / "state.json").write_text("{not valid json")
        mock_pypi["result"] = "0.61.0"

        # Act
        actual = update_check.check(current_version="0.60.0")

        # Assert
        assert (actual, mock_pypi["asked"]) == (None, 0), "corrupt state is tolerated, not fatal"
        assert _read_state(pin_state_dir)["last_checked"] == freeze_time["now"].isoformat()

    def test_missing_state_dir_still_works(self, monkeypatch, tmp_path, freeze_time, mock_pypi):
        """A state folder that does not exist yet is created rather than failing."""
        # Arrange - point to a dir that doesn't exist yet.
        monkeypatch.setenv("TERMAPY_STATE_DIR", str(tmp_path / "does_not_exist"))

        # Act
        update_check.check(current_version="0.60.0")

        # Assert
        actual = _read_state(tmp_path / "does_not_exist")["last_checked"]
        assert actual == freeze_time["now"].isoformat(), "missing dir auto-created"


# -- The 'never raises' guarantee --------------------------------------------


class TestNeverRaises:
    def test_arbitrary_exception_in_fetch_is_swallowed(self, due, monkeypatch):
        """An unexpected exception from the fetch is swallowed into a None result."""

        # Arrange - make _fetch_pypi_latest raise something unexpected.
        def _explode():
            raise RuntimeError("totally unexpected")

        monkeypatch.setattr(update_check, "_fetch_pypi_latest", _explode)

        # Act / Assert - must not raise
        actual = update_check.check(current_version="0.60.0")
        assert actual is None, "unexpected exception swallowed, returns None"


# -- _parse_iso: the state file's timestamps ---------------------------------


class TestParseIso:
    @pytest.mark.parametrize("text", ["2026-06-01T12:00:00Z", "2026-06-01T12:00:00+00:00"])
    def test_a_utc_suffix_parses_either_way(self, text):
        """A trailing Z and +00:00 both read as the same UTC moment."""
        actual = update_check._parse_iso(text)
        assert actual == datetime(2026, 6, 1, 12, 0, tzinfo=UTC), (
            "Z is UTC, as fromisoformat reads it"
        )

    def test_a_naive_time_is_taken_as_utc(self):
        """A timestamp with no zone is UTC, so it compares with _now()."""
        actual = update_check._parse_iso("2026-06-01T12:00:00")
        assert actual == datetime(2026, 6, 1, 12, 0, tzinfo=UTC), "no zone means UTC"

    @pytest.mark.parametrize("value", ["yesterday", "", None, 12])
    def test_anything_else_is_none(self, value):
        """Text that is not a timestamp, or not text at all, is None rather than an exception."""
        assert update_check._parse_iso(value) is None, "a bad state value never raises"


# -- check_now: on-demand path used by /app.ver.latest and /app.ver.info ------------


class TestCheckNow:
    """``check_now`` powers ``/app.ver.latest`` and ``/app.ver.info`` -- the
    user-typed-the-command path.  Different contract from
    ``check``: no 7-day throttle, no state-file writes, network
    failure returns ``(None, False)`` for the caller to surface.
    """

    def test_returns_latest_and_outdated_true_when_newer(self, mock_pypi):
        """A newer PyPI release comes back verbatim with outdated set."""
        # Arrange
        mock_pypi["result"] = "0.66.1"

        # Act
        latest, outdated = update_check.check_now("0.66.0")

        # Assert
        assert latest == "0.66.1", "PyPI version returned verbatim"
        assert outdated is True, "0.66.1 > 0.66.0 -> outdated"

    def test_returns_latest_and_outdated_false_when_same(self, mock_pypi):
        """An equal PyPI version is still returned, with outdated cleared."""
        # Arrange
        mock_pypi["result"] = "0.66.0"

        # Act
        latest, outdated = update_check.check_now("0.66.0")

        # Assert
        assert latest == "0.66.0", "PyPI version returned even when same"
        assert outdated is False, "same version -> not outdated"

    def test_returns_none_when_pypi_fetch_fails(self, mock_pypi):
        """A failed fetch yields (None, False) for the command to report."""
        # Arrange
        mock_pypi["result"] = None

        # Act
        latest, outdated = update_check.check_now("0.66.0")

        # Assert
        assert latest is None, "fetch failure surfaces as None"
        assert outdated is False, "no latest -> can't be outdated"

    def test_does_not_touch_state_file(
        self,
        pin_state_dir,
        mock_pypi,
    ):
        """The interactive path never writes state.json; only the background check does."""
        # Arrange -- check_now must NOT write state.json (that's the
        # background banner's contract; this is the interactive path).
        mock_pypi["result"] = "0.66.1"

        # Act
        update_check.check_now("0.66.0")

        # Assert
        assert not (pin_state_dir / "state.json").exists(), (
            "check_now must not write state.json -- only check() does"
        )

    def test_bypasses_7_day_throttle(
        self,
        pin_state_dir,
        freeze_time,
        mock_pypi,
    ):
        """A check one minute ago does not stop the on-demand path from fetching."""
        # Arrange -- state.json shows we just checked 1 minute ago.
        # check() would skip; check_now must fetch anyway.
        now = freeze_time["now"]
        _write_state(
            pin_state_dir,
            {
                "last_checked": (now - timedelta(minutes=1)).isoformat(),
            },
        )
        mock_pypi["result"] = "0.66.1"

        # Act
        latest, outdated = update_check.check_now("0.66.0")

        # Assert -- throttle is bypassed; we got the PyPI value.
        assert latest == "0.66.1", "throttle bypassed; PyPI hit anyway"
        assert outdated is True, "still detects newer version"


# -- latest_seen persistence (feeds the Help-tooltip status line) ------------


class TestLatestSeenPersistence:
    """``check`` caches the PyPI version it saw so ``cached_status`` can
    render an up-to-date / behind line network-free -- even on days the
    7-day throttle skips the fetch.
    """

    def test_caches_latest_seen_on_successful_fetch(self, due, mock_pypi):
        """A successful fetch caches the PyPI version for later network-free reads."""
        # Arrange -- first check, PyPI reports a newer release.
        mock_pypi["result"] = "0.61.0"

        # Act
        update_check.check(current_version="0.60.0")

        # Assert
        state = _read_state(due)
        assert state.get("latest_seen") == "0.61.0", (
            "PyPI version cached for the tooltip status line"
        )

    def test_caches_latest_seen_even_when_up_to_date(self, due, mock_pypi):
        """An up-to-date install returns no banner yet still caches the version."""
        # Arrange -- installed == latest; check() returns None (no banner)
        # but must still cache the version so the tooltip can say so.
        mock_pypi["result"] = "0.66.0"

        # Act
        result = update_check.check(current_version="0.66.0")

        # Assert
        assert result is None, "no banner when already current"
        state = _read_state(due)
        assert state.get("latest_seen") == "0.66.0", (
            "latest cached even when not newer -- powers the up-to-date line"
        )

    def test_failed_fetch_preserves_prior_latest_seen(self, pin_state_dir, freeze_time, mock_pypi):
        """A failed fetch keeps a known newer version: "update available" is still true."""
        # Arrange -- a prior good check cached 0.66.0; now (>7 days later)
        # the network is down.  The last known version must survive.
        now = freeze_time["now"]
        _write_state(
            pin_state_dir,
            {
                "last_checked": (now - timedelta(days=10)).isoformat(),
                "latest_seen": "0.66.0",
            },
        )
        mock_pypi["result"] = None  # fetch fails this time

        # Act
        update_check.check(current_version="0.65.0")

        # Assert
        state = _read_state(pin_state_dir)
        assert state.get("latest_seen") == "0.66.0", (
            "network failure preserves the last known PyPI version"
        )

    def test_failed_fetch_ends_an_old_claim_to_be_current(self, due, freeze_time, mock_pypi):
        """With no new answer the tooltip stops saying "you have the latest version": nothing backs it now."""
        # Arrange
        now = freeze_time["now"]
        _write_state(
            due,
            {"last_checked": (now - timedelta(days=10)).isoformat(), "latest_seen": "0.66.0"},
        )
        mock_pypi["result"] = None
        before = update_check.cached_status("0.66.0")

        # Act
        update_check.check(current_version="0.66.0")

        # Assert
        assert (before, update_check.cached_status("0.66.0")) == (("0.66.0", False), (None, False))


# -- cached_status (network-free tooltip read) -------------------------------


class TestCachedStatus:
    """Network-free status read for ambient UI (the Help tooltip)."""

    def test_none_when_never_checked(self, pin_state_dir, monkeypatch):
        """With no cache it reports nothing and never falls back to the network."""

        # Arrange -- no state file, and the network must never be touched.
        def _no_network():
            raise AssertionError("cached_status must not hit the network")

        monkeypatch.setattr(update_check, "_fetch_pypi_latest", _no_network)

        # Act
        latest, outdated = update_check.cached_status("0.66.0")

        # Assert
        assert latest is None, "no cached version -> nothing to show"
        assert outdated is False, "no latest -> can't be outdated"

    def test_outdated_true_when_cached_is_newer(self, pin_state_dir):
        """A cached version newer than installed reports an update available."""
        # Arrange
        _write_state(pin_state_dir, {"latest_seen": "0.67.0"})

        # Act
        latest, outdated = update_check.cached_status("0.66.0")

        # Assert
        assert latest == "0.67.0", "cached version surfaced verbatim"
        assert outdated is True, "0.67.0 > 0.66.0 -> update available"

    def test_outdated_false_when_cached_equals_current(self, pin_state_dir):
        """A cached version equal to installed reports up to date."""
        # Arrange
        _write_state(pin_state_dir, {"latest_seen": "0.66.0"})

        # Act
        latest, outdated = update_check.cached_status("0.66.0")

        # Assert
        assert latest == "0.66.0", "cached version surfaced verbatim"
        assert outdated is False, "same version -> up to date"

    @pytest.mark.parametrize("cached", [123, "", "[red]9.9[/]"])
    def test_a_cached_value_that_is_no_version_is_ignored(self, pin_state_dir, cached):
        """A cached value that is not a version number is treated as absent rather than raising."""
        # Arrange -- corrupt state must not raise, just yield nothing.
        _write_state(pin_state_dir, {"latest_seen": cached})

        # Act
        latest, outdated = update_check.cached_status("0.66.0")

        # Assert
        assert latest is None, "a cached value that is no version is treated as absent"
        assert outdated is False, "nothing to compare -> not outdated"
