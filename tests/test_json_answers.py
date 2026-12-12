"""A JSON answer is JSON, and says null for what it does not know.

Two promises every ``--json`` envelope and MCP reply keep, whatever the
command: a float JSON has no word for (NaN, an infinity) is null, so a
strict reader takes the whole answer; and a fact an answer does not have
is null, never ``""``, so "unknown" does not read as empty text.
"""

from __future__ import annotations

import json
import math
from dataclasses import replace

import pytest

from termapy.cli import CLITerminal
from termapy.config import load_config, setup_demo_config
from termapy.plugins.command import CmdResult, finite

_NAN = "00 00 C0 7F"
_INFINITY = "00 00 80 7F"


def _strict(text: str) -> dict:
    """``text`` as a reader that follows the standard takes it: a bare NaN or Infinity is an error."""

    def _refuse(word: str) -> None:
        raise ValueError(f"{word} is not JSON")

    return json.loads(text, parse_constant=_refuse)


@pytest.fixture
def demo(tmp_path):
    """A connected CLI on the shipped demo config: its symbols, device file and scripts loaded.

    It has no desktop: a page walk that met ``/edit.info`` on one opened
    the report in the editor of whoever ran the tests.
    """
    path = setup_demo_config(tmp_path)
    host = CLITerminal(load_config(str(path)), str(path), no_color=True, term_width=120)
    # The checkout has a real termapy_cfg/plugin/; keep it out of the lifecycle.
    host.repl.global_root = tmp_path
    host.ctx.capabilities = replace(host.ctx.capabilities, gui_apps=False)
    host._fire_app_start()
    assert host._connect() is True, "the DEMO port opens"
    yield host
    host._disconnect()


# ── A float JSON cannot carry ───────────────────────────────────────────────


@pytest.mark.rule("json-answer-is-json")
def test_finite_changes_only_what_json_cannot_carry():
    """NaN and both infinities become None at any depth; every other value is itself, in its own type."""
    # Arrange
    data = {
        "reading": math.nan,
        "rows": [{"values": [1.5, math.inf, -math.inf]}, (2, math.nan)],
        "kept": [0, 0.0, False, "nan", None, 2**63],
    }

    # Act
    actual = finite(data)

    # Assert
    expected = {
        "reading": None,
        "rows": [{"values": [1.5, None, None]}, [2, None]],
        "kept": [0, 0.0, False, "nan", None, 2**63],
    }
    assert actual == expected
    assert [type(item) for item in actual["kept"]] == [int, float, bool, str, type(None), int]


@pytest.mark.rule("json-answer-is-json")
@pytest.mark.parametrize("raw", [_NAN, _INFINITY], ids=["nan", "infinity"])
def test_a_memory_reading_that_is_no_number_is_null(demo, capsys, raw):
    """/mem.read and /mem.dump of a NaN or infinite float print JSON a strict reader takes, the raw bytes beside the null."""
    # Arrange
    demo.repl.dispatch(f"mem.write 0x1000 {raw}")
    capsys.readouterr()

    # Act
    demo.repl.dispatch("mem.read.json 0x1000 f32")
    demo.repl.dispatch("mem.dump.json 0x1000 4 f32")
    read, dump = (_strict(line) for line in capsys.readouterr().out.splitlines())

    # Assert
    expected_hex = raw.replace(" ", "")
    assert (read["value"], read["data"]["value"]) == (None, None), "no number to give"
    assert read["data"]["bytes_hex"] == expected_hex, "what the device holds is still there"
    assert dump["data"]["rows"][0]["values"] == [None], "a dump's cells the same"


def test_a_person_and_a_script_still_read_nan(demo, capsys):
    """Only the JSON says null: the printed answer and the captured variable say nan."""
    # Arrange
    demo.repl.dispatch(f"mem.write 0x1000 {_NAN}")
    capsys.readouterr()

    # Act
    demo.repl.dispatch("mem.read 0x1000 f32")
    demo.repl.dispatch("var.capture READING cmd=/mem.read 0x1000 f32")
    printed = capsys.readouterr().out
    captured = demo.repl.dispatch("var READING").value

    # Assert
    assert "0x1000 = nan" in printed
    assert captured == "nan"


@pytest.mark.rule("json-answer-is-json")
def test_a_device_reply_holding_nan_stays_json(demo):
    """A device that answers with a bare NaN, which Python reads, is passed on as null."""
    # Arrange
    reply = json.loads('{"temp": NaN, "unit": "C"}')

    # Act
    envelope = CmdResult.ok(value='{"temp": NaN, "unit": "C"}', data=reply).envelope("TEMP?", [])

    # Assert
    assert _strict(json.dumps(envelope))["data"] == {"temp": None, "unit": "C"}
    assert "NaN" in envelope["value"], "the reply's text is the device's, as it came"


# ── A fact an answer does not have ──────────────────────────────────────────

# Pages whose texts are the user's own, where an empty one is empty.
_USER_TEXT = {"env.list", "var.list"}

# Beyond every .list, .lib and .info: the other pages, and records with an
# optional fact left out (a lookup that misses, a write with nothing to skip).
_MORE_PAGES = (
    "cfg.loaded",
    "help.group",
    "help.group devices",
    "help.idioms",
    "seq",
    "run.last",
    "sym main",
    "sym 1",
    "sym.search *",
    "dev.regs demo_uart",
    "proto.crc.info crc32",
    "mem.dump 0x1000 64",
    "mem.read gTemp",
    "mem.write 0x1000 1B 00",
    "mem.or gFlags 0",
)


def _blanks(value: object, path: str) -> list[str]:
    """Where ``value`` holds ``""``, each as a path (``data[].error``)."""
    if isinstance(value, dict):
        return [found for key, item in value.items() for found in _blanks(item, f"{path}.{key}")]
    if isinstance(value, (list, tuple)):
        return sorted({found for item in value for found in _blanks(item, f"{path}[]")})
    return [path] if value == "" else []


def _pages(host: CLITerminal) -> list[str]:
    """Every list and info page this host has, less the one that asks PyPI."""
    named = (name for name in host.repl.commands if name.endswith((".list", ".lib", ".info")))
    return [*sorted(set(named) - _USER_TEXT - {"app.ver.info"}), *_MORE_PAGES]


@pytest.mark.rule("null-for-nothing")
def test_no_page_says_empty_text_for_a_missing_fact(demo):
    """Every list and info page on the demo device says null, never "", for a fact it does not have."""
    # Arrange
    demo.ctx._wants_data = True

    # Act
    answers = {page: demo.repl.dispatch(page) for page in _pages(demo)}
    offenders = [
        f"/{page}: {found}"
        for page, answer in answers.items()
        for found in _blanks(answer.data, "data")
    ]

    # Assert
    assert offenders == [], "a record says `text or None`:\n  " + "\n  ".join(offenders)
    unanswered = sorted(page for page, answer in answers.items() if not answer.success)
    assert set(unanswered) <= {"cfg.icon.list", "edit.info", "log.list", "proto.crc.info"}, (
        "only a page this host has no session log or desktop for, or that needs a name, is unchecked"
    )


@pytest.mark.rule("null-for-nothing")
def test_the_blank_finder_finds_one():
    """The finder behind the guard names each blank once, at any depth, and passes null, 0 and text."""
    data = [{"error": "", "detail": {"ref": ""}, "count": 0}, {"error": "", "note": None, "x": "y"}]
    assert _blanks(data, "data") == ["data[].detail.ref", "data[].error"]
