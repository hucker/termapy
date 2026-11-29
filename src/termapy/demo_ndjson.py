"""Simulated NDJSON serial device for ``DEMO_JSON`` port name.

Modern-device archetype: every wire message is a single-line JSON
object terminated by ``\\n``.  Tests and demos exercise the
recommended MCP path against this simulator without needing real
hardware.

**Wire format (matches smart_sensor.profile.json):**

Request (write):
    ``{"cmd": "<name>", "args": {...}, "id": <int>}\\n``  or the JSON-RPC
    spelling ``{"jsonrpc": "2.0", "method": "<name>", "params": {...}, "id": <int>}\\n``

Response (read), the JSON-RPC 2.0 response shape:
    ``{"result": {...}, "id": <int>}\\n``  or
    ``{"error": {"code": <int>, "message": "<msg>"}, "id": <int>}\\n``

    ``"jsonrpc": "2.0"`` leads the reply only when the request carried it, and
    such a reply always has an ``id`` (``null`` when the request had none).
    An untagged reply omits ``id`` when the request had none.

Async (read, no preceding request):
    ``{"event": "<name>", ...}\\n``  or
    ``{"error": {"code": <int>, "message": "<msg>"}}\\n``

**Startup:** the first read after open delivers a ``ready`` banner:
    ``{"event": "ready", "device": "BASSOMATIC", "fw": "1.2.3"}\\n``

**Command catalog (matches smart_sensor.profile.json):**

* ``get_temp``      -> ``{"celsius": <float>}``
* ``get_status``    -> full state dict
* ``set_threshold`` -> echo of the new threshold
* ``set_mode``      -> echo of the new mode
* ``calibrate``     -> ``{"calibrated": true}``
* ``reset``         -> fire-and-forget; banner re-emits on next read

**Async events / errors:** not auto-emitted (would make tests flaky).
Tests use ``emit_event(...)`` and ``emit_async_error(...)`` to inject
on demand; the bridge then exercises the ``ndjson_field_routing`` cfg
keys.
"""

from __future__ import annotations

import json
import time
from typing import Any

from termapy.demo_port import SimulatedPort

_BANNER: dict[str, Any] = {
    "event": "ready",
    "device": "BASSOMATIC",
    "fw": "1.2.3",
}


def _line(obj: dict) -> bytes:
    """Serialize a dict as a single NDJSON line (no embedded newlines).

    ``ensure_ascii=True`` is intentional -- the wire is bytes; pretty
    Unicode display happens in termapy's terminal layer.
    """
    return (json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8")


def _envelope(body: dict, req_id: Any, tagged: bool) -> dict:
    """Order a reply the JSON-RPC way: optional ``jsonrpc`` tag, ``body``, ``id``.

    ``id`` is included only when the request had one, unless the request was
    tagged: then it is always present (``null`` for none), so the reply is a
    complete JSON-RPC response object.  Mirrors examples/firmware/termapy_json.c.
    """
    out: dict[str, Any] = {"jsonrpc": "2.0"} if tagged else {}
    out.update(body)
    if req_id is not None or tagged:
        out["id"] = req_id
    return out


class FakeSerialNDJSON(SimulatedPort):
    """Simulated NDJSON serial device.  Duck-types ``serial.Serial``.

    Selected by setting ``cfg["serial"]["port"] = "DEMO_JSON"``.  Its pyserial
    surface is ``demo_port.SimulatedPort``'s, as ``demo.FakeSerial``'s is.
    """

    def __init__(self, baudrate: int = 115200, port: str = "DEMO_JSON") -> None:
        super().__init__(baudrate=baudrate, port=port)

        # Banner is queued on first read; tracked so reset can re-arm it.
        self._banner_pending: bool = True
        # Device state -- the "model" the LLM interrogates.
        self._state: dict[str, Any] = {
            "led": False,
            "temp_c": 23.5,
            "threshold_c": 50.0,
            "mode": "idle",
            "uptime_s": 0,
        }
        self._start_time: float = time.time()

    def _before_read(self) -> None:
        """Queue the banner before the first read, as the device prints it on power-up."""
        self._maybe_queue_banner()

    # -- Public test helpers (inject async traffic on demand) ─────────────

    def emit_event(self, event_name: str, **extra: Any) -> None:
        """Queue an async event line for the next read.

        Used by tests to exercise the bridge's NDJSON
        ``ndjson_field_routing`` cfg keys without dealing with timing.
        """
        with self._lock:
            payload = {"event": event_name}
            payload.update(extra)
            self._output_buf.extend(_line(payload))

    def emit_async_error(self, message: str, code: int = -1) -> None:
        """Queue an async (un-id'd) error line for the next read."""
        with self._lock:
            self._output_buf.extend(_line({"error": {"code": code, "message": message}}))

    # -- Internal -----------------------------------------------------------

    def _maybe_queue_banner(self) -> None:
        """Lazily queue the startup banner.

        Called from in_waiting() and read() so the first byte the host
        sees is the banner -- whether it polls or blocks first.  Caller
        must hold ``self._lock``.
        """
        if self._banner_pending:
            self._output_buf.extend(_line(_BANNER))
            self._banner_pending = False

    def _process_input(self) -> None:
        """Drain complete ``\\n``-terminated lines from the input buffer."""
        while True:
            try:
                idx = self._input_buf.index(b"\n")
            except ValueError:
                return  # no complete line yet
            raw = bytes(self._input_buf[:idx])
            del self._input_buf[: idx + 1]
            self._handle_line(raw)

    def _handle_line(self, raw: bytes) -> None:
        """Parse one inbound line as JSON; dispatch or emit error."""
        text = raw.decode("utf-8", errors="replace").strip()
        if not text:
            return  # blank lines are ignored
        try:
            req = json.loads(text)
        except json.JSONDecodeError as e:
            # Malformed input: respond with an error.  No id available
            # so the bridge will route this as an async error.
            self._output_buf.extend(_line({"error": {"code": -2, "message": f"invalid json: {e}"}}))
            return
        if not isinstance(req, dict):
            self._output_buf.extend(
                _line({"error": {"code": -3, "message": "request must be a JSON object"}})
            )
            return
        response = self._dispatch_request(req)
        if response is not None:
            self._output_buf.extend(_line(response))

    def _dispatch_request(self, req: dict) -> dict | None:
        """Route a parsed request to its handler.  Returns the response dict.

        Returning ``None`` means fire-and-forget (no response on the wire).
        ``reset`` uses this to mimic real-device behavior where the
        next thing the host sees is the post-reset banner.
        """
        cmd = req.get("cmd", req.get("method", ""))
        raw_args = req.get("args", req.get("params"))
        args: dict = raw_args if isinstance(raw_args, dict) else {}
        req_id = req.get("id")
        tagged = "jsonrpc" in req

        # Update the live uptime so /get_status sees a moving value.
        self._state["uptime_s"] = int(time.time() - self._start_time)

        if cmd == "get_temp":
            return self._ok({"celsius": self._state["temp_c"]}, req_id, tagged)
        if cmd == "get_status":
            return self._ok(dict(self._state), req_id, tagged)
        if cmd == "set_threshold":
            try:
                celsius = float(args.get("celsius", self._state["threshold_c"]))
            except (TypeError, ValueError):
                return self._err("celsius must be a number", -10, req_id, tagged)
            self._state["threshold_c"] = celsius
            return self._ok({"set": celsius}, req_id, tagged)
        if cmd == "set_mode":
            mode = str(args.get("mode", ""))
            if mode not in ("idle", "active", "sleep", "diagnostic"):
                return self._err(f"unknown mode: {mode}", -11, req_id, tagged)
            self._state["mode"] = mode
            return self._ok({"mode": mode}, req_id, tagged)
        if cmd == "calibrate":
            return self._ok({"calibrated": True}, req_id, tagged)
        if cmd == "reset":
            # Fire-and-forget: re-arm the banner so the next read sees it.
            self._banner_pending = True
            self._state["mode"] = "idle"
            return None
        return self._err(f"unknown cmd: {cmd}", -1, req_id, tagged)

    @staticmethod
    def _ok(result: dict, req_id: Any, tagged: bool = False) -> dict:
        """Build a success response: ``result``, then ``id`` per ``_envelope``."""
        return _envelope({"result": result}, req_id, tagged)

    @staticmethod
    def _err(message: str, code: int, req_id: Any, tagged: bool = False) -> dict:
        """Build an error response: the JSON-RPC error object, then ``id``."""
        return _envelope({"error": {"code": code, "message": message}}, req_id, tagged)
