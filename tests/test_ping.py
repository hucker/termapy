"""/ping on the CLI DEMO rig: the value is the mean reply time, the data every round trip, the level what prints.

Until 2026-11-06 a timed-out ping still put its elapsed time in the
summary, so one ping that timed out answered ``250ms`` (the timeout itself)
and a run's average counted every timeout as a slow reply.  A timeout is
now counted, never averaged, and a run with no reply answers an empty
value.  The rig is ``conftest.py``'s ``cli``: a ``CLITerminal`` on the
DEMO port, which answers ``AT`` with ``OK`` in tens of milliseconds.
"""

from __future__ import annotations

import json

import pytest

pytestmark = [pytest.mark.rule("value-typed"), pytest.mark.rule("data-structured-twin")]


def test_one_ping_answers_its_reply_time(cli):
    """One answered ping: the value is its time in ms, the data one reply and no timeout."""
    # Act
    result = cli.repl.dispatch_full("/ping cmd=AT")

    # Assert
    assert result.success is True, result.error
    assert isinstance(result.value, float), f"the value is a time in ms, a number: {result.value!r}"
    actual = (result.data["count"], result.data["replies"], result.data["timeouts"])
    assert actual == (1, 1, 0), "one ping, one reply"


def test_several_pings_carry_every_round_trip(cli):
    """count=3: the data holds three reply times, and the stats are over them."""
    # Act
    result = cli.repl.dispatch_full("/ping count=3 cmd=AT")

    # Assert
    data = result.data
    assert len(data["times_ms"]) == 3, "one entry per round trip"
    assert data["min_ms"] <= data["avg_ms"] <= data["max_ms"], "the stats bracket the mean"
    assert result.value == round(data["avg_ms"], 1), "the value is the mean, in ms"


@pytest.mark.timing  # the DEMO's reply must arrive after the 1 ms timeout
def test_a_timeout_is_counted_never_averaged(cli):
    """A ping timing out: an empty value, None for its time, and no stats to report."""
    # Act -- 1ms is far under the DEMO's reply time, so the read gives up first. One
    # ping, never two: the first one's late reply can land after the second's drain and
    # be timed as the second's reply (3.15t CI, 2026-12-03)
    result = cli.repl.dispatch_full("/ping count=1 timeout=1ms cmd=AT")

    # Assert
    assert result.value == "", "no reply, so no reply time, never the timeout as a time"
    actual = (result.data["timeouts"], result.data["times_ms"], result.data["avg_ms"])
    assert actual == (1, [None], None), "a timeout is counted, never averaged"


@pytest.mark.timing  # the DEMO's first byte must come well inside the 500 ms gap
def test_a_round_trip_ends_at_the_replys_first_byte(cli):
    """A 500 ms frame gap is not in the time: a round trip ends when the reply starts, not when its frame is over."""
    # Arrange -- the end of a frame is 500 ms of silence after its last byte
    cli.repl.dispatch_full("/cfg proto_frame_gap_ms 500")

    # Act
    result = cli.repl.dispatch_full("/ping count=2 timeout=2s cmd=AT")

    # Assert
    assert result.success is True, result.error
    assert result.data["max_ms"] < 500, (
        f"timed to the first byte, never past the gap: {result.data['times_ms']}"
    )


def test_a_plain_ping_prints_each_time_not_the_reply(cli, capsys):
    """At normal level each round trip prints its time; the reply's text is detail, left to verbose."""
    # Arrange
    capsys.readouterr()

    # Act
    cli.repl.dispatch_full("/ping cmd=AT")
    out = capsys.readouterr().out

    # Assert
    assert "AT -- " in out, "the round trip's time"
    assert "OK" not in out, "the device's reply text waits for .verbose"


def test_verbose_adds_the_reply_text(cli, capsys):
    """/ping.verbose prints each reply's text under its time."""
    # Arrange
    capsys.readouterr()

    # Act
    cli.repl.dispatch_full("/ping.verbose cmd=AT")
    out = capsys.readouterr().out

    # Assert
    assert "AT -- " in out, "the round trip's time"
    assert "OK" in out, "the device's reply under it"


def test_a_json_reply_is_laid_out_on_a_screen(cli, capsys):
    """/ping.verbose lays a JSON reply out as the screen lays device JSON out (json_fmt), each line under the time."""
    # Arrange -- a terminal, as the TUI and an interactive CLI are; the rig has color off
    cli.repl.screen_json = True
    capsys.readouterr()

    # Act -- the DEMO answers MEM.INFO with one JSON line, then OK
    cli.repl.dispatch_full("/ping.verbose cmd=MEM.INFO")
    lines = [line.strip() for line in capsys.readouterr().out.splitlines()]

    # Assert -- stripped: the CLI's own margin is not what is pinned
    assert '"max_block": 64,' in lines, f"one key per line, as json_fmt lays it out: {lines}"
    assert "OK" in lines, "a line that is not JSON shows as it came"


def test_a_json_reply_stays_one_line_in_a_pipe(cli, capsys):
    """Off a screen, a pipe or MCP, the JSON reply is one line, as it arrived."""
    # Arrange
    cli.repl.screen_json = False
    capsys.readouterr()

    # Act
    cli.repl.dispatch_full("/ping.verbose cmd=MEM.INFO")
    lines = [line.strip() for line in capsys.readouterr().out.splitlines()]

    # Assert
    assert any(line.startswith('{"max_block": 64, "address_bits"') for line in lines), lines


@pytest.mark.rule("plugins-never-read-wants-data")
def test_a_data_caller_gets_json_as_one_line(cli):
    """json_layout answers (0, False) for a caller that wants data, screen or not: no handler asks who is reading."""
    cli.repl.screen_json = True
    cli.repl.ctx._wants_data = True
    try:
        assert cli.repl.json_layout() == (0, False)
    finally:
        cli.repl.ctx._wants_data = False


def test_a_json_answer_keeps_the_reply_as_it_came(cli, capsys):
    """/ping.verbose.json on a screen: output_lines hold the device's JSON reply as one line, not laid out."""
    # Arrange -- a terminal, where the reply alone would be laid out
    cli.repl.screen_json = True
    capsys.readouterr()

    # Act -- only the envelope prints, itself laid out for the screen
    cli.repl.dispatch_full("/ping.verbose.json cmd=MEM.INFO")
    envelope = json.loads(capsys.readouterr().out)

    # Assert
    replies = [line.strip() for line in envelope["output_lines"]]
    assert any(line.startswith('{"max_block": 64, "address_bits"') for line in replies), replies


def test_quiet_prints_only_the_summary(cli, capsys):
    """/ping.quiet is the level: the summary alone, and the same record."""
    # Arrange
    capsys.readouterr()

    # Act
    result = cli.repl.dispatch_full("/ping.quiet count=2 cmd=AT")
    out = capsys.readouterr().out

    # Assert
    assert "AT -- " not in out, "no round trip lines at quiet"
    assert "2 pings: avg=" in out, "the summary is the result"
    assert result.data["replies"] == 2, "every round trip is still measured"
