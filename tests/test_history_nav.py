"""Unit tests for history_nav: the Up/Down cursor and the one reader and writer of a history file."""

from __future__ import annotations

import pytest

from termapy.history_nav import HISTORY_LIMIT, HistoryNavigator, read_history, record_history


def _lines(path) -> list[str]:
    """The history file's lines as written."""
    return path.read_text(encoding="utf-8").splitlines()


class TestReadHistory:
    """The file reader: never raises, trims, drops blanks, keeps each line once."""

    def test_missing_file_is_empty(self, tmp_path):
        """A first run with no history file yields an empty list rather than raising."""
        assert read_history(tmp_path / "nope.history") == [], "no file, no history"

    def test_blank_lines_dropped_and_whitespace_trimmed(self, tmp_path):
        """Blank lines never become recall entries, and stray padding is stripped from each."""
        # Arrange
        path = tmp_path / "h"
        path.write_text("/one\n\n  /two  \n\n", encoding="utf-8")

        # Act / Assert
        assert read_history(path) == ["/one", "/two"], "blanks out, ends trimmed"

    def test_the_limit_keeps_the_newest(self, tmp_path):
        """Over the limit, reading drops from the front of the file, since the last lines are the newest."""
        # Arrange
        path = tmp_path / "h"
        path.write_text("\n".join(f"/cmd{i}" for i in range(HISTORY_LIMIT + 5)), encoding="utf-8")

        # Act
        actual = read_history(path)

        # Assert
        assert len(actual) == HISTORY_LIMIT, "bounded however long the file grew"
        assert (actual[0], actual[-1]) == ("/cmd5", f"/cmd{HISTORY_LIMIT + 4}"), "the tail is kept"

    def test_a_hand_written_repeat_reads_once_at_its_newest_place(self, tmp_path):
        """A file appended to by hand may repeat a line; it reads as recorded history does."""
        # Arrange
        path = tmp_path / "h"
        path.write_text("/a\n/b\n/a\n", encoding="utf-8")

        # Act / Assert
        assert read_history(path) == ["/b", "/a"], "/a once, where it was last entered"

    def test_undecodable_file_is_empty_not_fatal(self, tmp_path):
        """A corrupt, non-UTF-8 history file reads as empty so it cannot block startup."""
        # Arrange
        path = tmp_path / "h"
        path.write_bytes(b"\xff\xfe\x00binary")

        # Act / Assert
        assert read_history(path) == [], "a corrupt file must not stop startup"


@pytest.mark.rule("history-one-mechanism")
class TestRecordHistory:
    """The file writer every frontend uses: each entry written as it is entered."""

    def test_a_line_is_written_as_a_plain_line(self, tmp_path):
        """An entered line is in the file at once, a bare line with no timestamp or marker."""
        # Arrange
        path = tmp_path / "dev.history"

        # Act
        actual = record_history(path, ["/port.list"])

        # Assert
        assert actual == ["/port.list"], "the history as it now stands"
        assert path.read_text(encoding="utf-8") == "/port.list\n", "plain lines only"

    def test_the_same_line_twice_is_one_entry(self, tmp_path):
        """Entering a line again in a row leaves one entry, never two."""
        # Arrange
        path = tmp_path / "h"
        record_history(path, ["/ping"])

        # Act
        record_history(path, ["/ping"])

        # Assert
        assert _lines(path) == ["/ping"], "a repeat does not double"

    def test_a_repeat_moves_to_the_newest_place(self, tmp_path):
        """A line entered again is the first Up, not left where it was first entered."""
        # Arrange
        path = tmp_path / "h"
        record_history(path, ["/a"])
        record_history(path, ["/b"])

        # Act
        record_history(path, ["/a"])

        # Assert
        assert _lines(path) == ["/b", "/a"], "/a moved to the end, the newest"

    def test_a_paste_records_every_line_in_order(self, tmp_path):
        """A batch (a paste) keeps its order, a line repeated inside it kept at its last place."""
        # Arrange
        path = tmp_path / "h"
        record_history(path, ["/before"])

        # Act
        record_history(path, ["/x", "AT+GMR", "/x", "/y"])

        # Assert
        assert _lines(path) == ["/before", "AT+GMR", "/x", "/y"], "the paste, newest last"

    def test_a_line_is_kept_as_entered_apart_from_its_ends_and_breaks(self, tmp_path):
        """Blanks are skipped, line breaks join with a space, the ends are trimmed, inner spacing stays."""
        # Arrange
        path = tmp_path / "h"

        # Act
        record_history(path, ["", "   ", "line1\nline2", "    return  1", "/print a  b"])

        # Assert
        expected = ["line1 line2", "return  1", "/print a  b"]
        assert _lines(path) == expected, "one entry is one line, its text otherwise untouched"

    def test_another_sessions_lines_are_kept(self, tmp_path):
        """Two sessions on one config add to the file: a line written since this one read it survives."""
        # Arrange -- this session recorded a line, then another writer added one
        path = tmp_path / "h"
        record_history(path, ["/mine first"])
        with path.open("a", encoding="utf-8") as history:
            history.write("/theirs\n")

        # Act
        actual = record_history(path, ["/mine again"])

        # Assert
        assert actual == ["/mine first", "/theirs", "/mine again"], "nobody's line is lost"

    def test_a_long_run_stays_at_the_limit(self, tmp_path):
        """With no one trimming by hand, the file never holds more than the limit, the newest kept."""
        # Arrange
        path = tmp_path / "h"
        count = HISTORY_LIMIT + 50

        # Act
        for i in range(count):
            record_history(path, [f"/cmd{i}"])

        # Assert
        actual = _lines(path)
        assert len(actual) == HISTORY_LIMIT, "bounded"
        assert actual[-1] == f"/cmd{count - 1}", "the newest is kept"
        assert actual[0] == f"/cmd{count - HISTORY_LIMIT}", "the oldest fell off"

    def test_a_missing_cfg_root_is_created(self, tmp_path):
        """With no config loaded the file sits in the cfg root, which the first write creates."""
        # Arrange
        path = tmp_path / "termapy" / ".cmd_history.txt"

        # Act
        record_history(path, ["/ver"])

        # Assert
        assert _lines(path) == ["/ver"], "the root was created, the line not lost"

    def test_an_unwritable_file_is_not_an_error(self, tmp_path):
        """History is a convenience: a file that cannot be written still returns the list to show."""
        # Arrange -- the history's folder is a file, so nothing can be written
        blocker = tmp_path / "blocker"
        blocker.write_text("", encoding="utf-8")
        path = blocker / "h.history"

        # Act
        actual = record_history(path, ["/still shown"])

        # Assert
        assert actual == ["/still shown"], "the entry is shown though it was not saved"

    def test_nothing_entered_writes_nothing(self, tmp_path):
        """Only blank lines entered: no file is created for them."""
        # Arrange
        path = tmp_path / "h"

        # Act
        actual = record_history(path, ["", "  "])

        # Assert
        assert actual == [], "nothing to recall"
        assert not path.exists(), "no write for nothing"


def test_starts_not_browsing():
    """A fresh navigator is on the live draft, so the first key is not a history step."""
    nav = HistoryNavigator()

    # Assert
    assert nav.browsing is False, "a fresh navigator holds the live draft, not history"


def test_up_on_empty_history_is_noop():
    """Up with no history returns None and stays out of browsing, leaving input alone."""
    nav = HistoryNavigator()

    # Act
    value = nav.up([], "draft")

    # Assert
    assert value is None, "no history means nothing to recall -- input untouched"
    assert nav.browsing is False, "an empty-history Up does not enter browsing"


def test_first_up_jumps_to_newest_and_stashes_draft():
    """The first Up recalls the newest entry and enters browsing mode."""
    nav = HistoryNavigator()
    history = ["one", "two", "three"]

    # Act
    value = nav.up(history, "half-typed")

    # Assert
    assert value == "three", "first Up recalls the newest entry"
    assert nav.browsing is True, "recalling an entry enters browsing"


def test_successive_up_walks_toward_older_and_floors():
    """Repeated Up walks newest to oldest, then stays on the oldest instead of wrapping."""
    nav = HistoryNavigator()
    history = ["one", "two", "three"]

    # Act
    steps = [nav.up(history, "draft"), nav.up(history, "draft"), nav.up(history, "draft")]
    floored = nav.up(history, "draft")  # already at oldest

    # Assert
    assert steps == ["three", "two", "one"], "Up walks newest -> oldest"
    assert floored == "one", "Up at the oldest entry stays put"


def test_down_when_not_browsing_is_noop():
    """Down outside a browse returns None so the typed input is left untouched."""
    nav = HistoryNavigator()

    # Act
    value = nav.down(["one", "two"])

    # Assert
    assert value is None, "Down without an active browse leaves the input alone"


def test_down_walks_toward_newer():
    """Down after two Ups steps back one entry toward the newest."""
    nav = HistoryNavigator()
    history = ["one", "two", "three"]
    nav.up(history, "draft")  # -> three
    nav.up(history, "draft")  # -> two

    # Act
    value = nav.down(history)  # back toward newer

    # Assert
    assert value == "three", "Down steps from an older entry toward newer ones"


def test_down_off_the_newest_restores_stashed_draft():
    """Stepping Down past the newest entry hands back the half-typed draft and ends browsing."""
    nav = HistoryNavigator()
    history = ["one", "two"]
    nav.up(history, "half-typed")  # stashes the draft, recalls "two"

    # Act
    value = nav.down(history)  # walk down past the newest entry

    # Assert
    assert value == "half-typed", "walking down off the newest entry restores the draft"
    assert nav.browsing is False, "restoring the draft returns to not-browsing"


def test_empty_draft_is_restored_as_empty_string_not_none():
    """An empty draft comes back as '' so callers can tell it from the None no-op."""
    nav = HistoryNavigator()
    history = ["one"]
    nav.up(history, "")  # started browsing from an empty input

    # Act
    value = nav.down(history)

    # Assert
    assert value == "", "an empty draft round-trips as '' (distinct from the None no-op)"
    assert nav.browsing is False, "still returns to not-browsing"


def test_reset_stops_browsing():
    """reset() abandons the browse, as on submit, config switch, or Escape."""
    nav = HistoryNavigator()
    nav.up(["one", "two"], "draft")

    # Act
    nav.reset()

    # Assert
    assert nav.browsing is False, "reset abandons the browse (submit / config switch / Escape)"


def test_up_after_reset_restashes_current_draft():
    """After reset, the next browse stashes the current draft, not the stale earlier one."""
    nav = HistoryNavigator()
    history = ["one", "two"]
    nav.up(history, "first-draft")
    nav.reset()

    # Act -- a new browse should stash the NEW draft, not the stale one
    nav.up(history, "second-draft")
    restored = nav.down(history)

    # Assert
    assert restored == "second-draft", "a fresh browse stashes the current draft"
