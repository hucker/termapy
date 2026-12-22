"""Demo plugin: survey the device and answer one record.

This plugin is a working example of a termapy plugin that talks to a
serial device.  It shows the pattern most plugin authors need:

    serial.io() -> drain -> send -> read -> decode -> CmdResult.record

Copy this file as a starting point for your own plugins.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from termapy.defaults import cfg_value
from termapy.plugins import CapabilitySet, CmdResult, Command, UsageError

if TYPE_CHECKING:
    from termapy.plugins import PluginContext


# The survey: each row's label, its key in the answer's data, the query that
# fills it, and whether the reply is several lines (kept as a list) or one.
_QUERIES = (
    ("Product ID", "product_id", "AT+PROD-ID", False),
    ("Temperature", "temperature", "AT+TEMP", False),
    ("Status", "status", "AT+STATUS", True),
)

# How long one query waits for its reply.
_REPLY_TIMEOUT_S = 1

_LONG_HELP = """\
Send three queries to the device and answer one record: its product ID,
its temperature and its status, each reply as the device sent it.

  {prefix}probe              - run the survey
  $(ID) <- {prefix}probe     - the product ID, for a script
  {prefix}probe --json       - all three replies as data

A query the device does not answer fails the survey.  To send one line
and keep its reply, capture it: $(T) <- AT+TEMP.

This is a demo plugin: read its source to learn how to write your own.
It shows:
  - ctx.serial.io(), which takes the port from the terminal's reader
  - ctx.serial.drain / send / read_raw, the cycle of one query
  - reading ctx.cfg for the encoding that decodes a reply
  - needs=CapabilitySet.SERIAL_CONNECTED, so dispatch refuses the
    command when no port is open
  - CmdResult.record for the answer and CmdResult.fail for a failure:
    dispatch prints both, so the handler prints nothing"""


def _query(ctx: PluginContext, command: str) -> str | None:
    """Send one query and return its reply, decoded and stripped; None when the device does not answer.

    The cycle most device plugins need: drain, send, read.

    Args:
        ctx: Plugin context for serial I/O and config.
        command: The line to send (e.g. ``"AT+TEMP"``).
    """
    encoding = cfg_value(ctx.cfg, "encoding")

    # 1. Drain: discard stale bytes waiting in the receive buffer.
    ctx.serial.drain()

    # 2. Send: one text line.  send adds the configured line ending and paces
    #    it (tx_char_delay_ms / tx_line_delay_ms).  ctx.serial.write is for
    #    binary, sent exactly as given.
    ctx.serial.send(command)

    # 3. Read: wait for the device to reply.
    raw = ctx.serial.read_raw(timeout_ms=_REPLY_TIMEOUT_S * 1000)
    if not raw:
        return None
    return raw.decode(encoding, errors="replace").strip()


# ── Handlers ─────────────────────────────────────────────────────────────────
# A handler's docstring is its developer help: /help.dev <command> prints it
# and developer /search indexes it, so keep it true (registry handler-docstring).


def _handler(ctx: PluginContext, args: str) -> CmdResult:
    """Survey the device: send each query in turn and answer the replies as one record.

    The answer is a ``CmdResult.record``: ``data`` holds the replies under
    their keys, the rows are its printed form, and the value is the product
    ID.  Dispatch prints the rows, or hands ``data`` to ``--json`` and MCP,
    so the handler prints nothing.  A query with no reply fails the whole
    survey through ``CmdResult.fail``, which dispatch prints once.

    Args:
        ctx: Plugin context for serial I/O, config and output.
        args: Must be empty: the survey takes no argument.
    """
    if args.strip():
        raise UsageError()
    data: dict[str, str | list[str]] = {}
    rows: list[tuple[str, str]] = []
    # ctx.serial.io() takes the port from the terminal's reader, so the
    # replies come here instead of the screen, and gives it back however the
    # block ends.
    with ctx.serial.io():
        for label, key, command, many in _QUERIES:
            reply = _query(ctx, command)
            if reply is None:
                return CmdResult.fail(f"No reply to {command} in {_REPLY_TIMEOUT_S} s")
            lines = reply.splitlines()
            data[key] = lines if many else reply
            rows.append((label, lines[0]))
            rows.extend(("", f"  {line}") for line in lines[1:])
    return CmdResult.record(data, rows, value=data["product_id"])


# ── COMMAND (must be at end of file) ──────────────────────────────────────────
COMMAND = Command(
    "Survey the device: its product ID, temperature and status.",
    name="probe",
    long_help=_LONG_HELP,
    handler=_handler,
    cfg={"encoding": "decodes each reply"},
    needs=CapabilitySet.SERIAL_CONNECTED,
)
