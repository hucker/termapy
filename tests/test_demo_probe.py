"""The demo probe plugin's /probe: one survey of the device, answered as a record, on the per-config plugin path --demo uses.

``probe.py`` is the plugin the docs tell people, and their AI assistants, to
copy, so it follows the rules a copy inherits: the survey is a
``CmdResult.record`` (registry ``record-one-format``), and a query the device
does not answer fails the command (``failure-is-failure``).  Until 2026-12-22
it printed its lines by hand and answered success beside a red "(no
response)", and it took one command as an argument, which ``$(X) <- AT+TEMP``
already does.  The rig copies the plugin into the config's ``plugin/``
folder, where the engine loads it at config load exactly as ``--demo`` sets
it up, and connects the DEMO port.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

import pytest

from termapy.cli import CLITerminal
from termapy.defaults import default_cfg
from termapy.demo import FakeSerial
from termapy.plugins import format_usage

_PROBE = (
    Path(__file__).resolve().parent.parent
    / "src"
    / "termapy"
    / "builtins"
    / "demo"
    / "plugin"
    / "probe.py"
)


@pytest.fixture
def cli(tmp_path):
    """A connected CLI on the DEMO port whose config folder holds the demo probe plugin."""
    default_serial = default_cfg()["serial"]
    assert isinstance(default_serial, dict), "DEFAULT_CFG['serial'] is a dict"
    cfg = {**default_cfg(), "serial": {**default_serial, "port": "DEMO", "baud_rate": 115200}}
    config_path = tmp_path / "rig" / "rig.cfg"
    (config_path.parent / "plugin").mkdir(parents=True)
    shutil.copy(_PROBE, config_path.parent / "plugin" / "probe.py")
    config_path.write_text(json.dumps(cfg))
    terminal = CLITerminal(cfg, str(config_path), no_color=True, term_width=120)
    # The checkout has a real termapy_cfg/plugin/; keep it out of the lifecycle.
    terminal.repl.global_root = tmp_path
    # What CLITerminal.run() does first: resolve the plugin folders, so the
    # per-config probe.py registers its command.
    terminal.repl.fire_lifecycle("on_app_start")
    assert terminal._connect() is True, "the DEMO port opens"
    yield terminal
    terminal._disconnect()


def test_the_survey_answers_a_record_twice(cli):
    """Two surveys in a row each answer the product ID as the value and the three replies as data, the status a list of its lines."""
    # Act
    results = [cli.repl.dispatch_full("/probe") for _ in range(2)]

    # Assert
    for result in results:
        assert result.success, f"the survey succeeds: {result.error}"
        assert result.value == "+PROD-ID:BASSOMATIC-77", "the value is the product ID"
        assert result.data["product_id"] == "+PROD-ID:BASSOMATIC-77"
        assert re.fullmatch(r"\+TEMP: \d+\.\dC", result.data["temperature"]), (
            f"the temperature reply as the device sent it: {result.data['temperature']!r}"
        )
        actual = [line.split(":")[0] for line in result.data["status"]]
        assert actual == ["LED", "Uptime", "Connections"], "the status reply, one line each"


@pytest.mark.parametrize("flags", ["--json", "--json --quiet"])
def test_the_json_envelope_is_the_whole_answer(cli, capsys, flags):
    """With --json the survey prints one line, the envelope, with the replies in data and nothing in output_lines."""
    # Arrange
    capsys.readouterr()

    # Act
    cli.repl.dispatch_full(f"/probe {flags}")
    printed = capsys.readouterr().out.strip().splitlines()

    # Assert
    assert len(printed) == 1, f"one line, the envelope: {printed!r}"
    envelope = json.loads(printed[0])
    assert envelope["success"] is True
    assert envelope["value"] == "+PROD-ID:BASSOMATIC-77"
    assert sorted(envelope["data"]) == ["product_id", "status", "temperature"]
    assert envelope["output_lines"] == [], "the replies ride in data, never as printed lines"


def test_an_argument_is_refused(cli):
    """/probe takes no argument: one device line is captured with $(X) <- AT+TEMP, so an argument gets the usage line."""
    # Act
    result = cli.repl.dispatch_full("/probe AT+TEMP")

    # Assert
    expected = format_usage("/", "probe", cli.repl.commands["probe"])
    assert not result.success, "an argument is a usage error"
    assert result.error == expected


def test_a_silent_device_fails_the_survey(cli):
    """A chip held in reset reads nothing, so the first query gets no reply and the survey fails with it, never success."""
    # Arrange -- RTS on with DTR off holds the DEMO chip in reset once it has
    # lasted its reset time; twice that leaves no doubt under load.
    assert cli.repl.dispatch_full("/port.dtr off").success, "DTR off"
    assert cli.repl.dispatch_full("/port.rts on").success, "RTS on: the chip is held"
    time.sleep(FakeSerial.RESET_HOLD_S * 2)

    # Act
    result = cli.repl.dispatch_full("/probe")

    # Assert
    assert not result.success, "a silent device fails the survey"
    assert result.error == "No reply to AT+PROD-ID in 1 s"
