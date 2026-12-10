"""``/proto.crc.info <name>``: one algorithm's parameters, and the crcglot engine that computes it."""

from __future__ import annotations

import json

import crcglot


def test_json_names_the_engine_crcglot_reports(cli, capsys):
    """--json carries the engine as crcglot's own word (backend()), beside the parameters."""
    # Arrange
    capsys.readouterr()

    # Act
    cli.repl.dispatch_full("/proto.crc.info crc16-modbus --json")
    envelope = json.loads(capsys.readouterr().out.strip().splitlines()[-1])

    # Assert
    actual = (envelope["value"], envelope["data"]["engine"], envelope["data"]["check"])
    expected = ("crc16-modbus", crcglot.backend(), 0x4B37)
    assert actual == expected, (
        "the record names the algorithm, crcglot's engine and the check value"
    )
