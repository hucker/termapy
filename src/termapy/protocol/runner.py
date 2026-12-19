"""Headless protocol test runner with JSON result output.

Runs .pro test scripts without the Textual TUI - opens the serial port
directly, executes tests, writes a JSON result file, and exits.

No Textual dependency.  Reuses parsing and matching from protocol.py
and serial port setup from config.py.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from termapy import diag_log
from termapy.config import cap_folder_of, open_serial
from termapy.defaults import cfg_value
from termapy.folders import PROTO_RESULTS, ensure_folder, inside, read_script_text, write_atomic
from termapy.protocol.core import (
    ProtoScript,
    TestCase,
    load_proto_script,
    match_response,
    strip_ansi,
)
from termapy.serial_port import read_frame


def _bytes_to_hex(data: bytes) -> str:
    """Format bytes as space-separated hex."""
    return " ".join(f"{byte:02X}" for byte in data)


def _bytes_to_text(data: bytes) -> str:
    """Format bytes as a repr-style text string with escape sequences."""
    # ``errors="replace"`` guarantees decode never raises -- no
    # try/except needed.  If ``data`` isn't bytes-like the caller has
    # a bug and should see the TypeError.
    text = data.decode("utf-8", errors="replace")
    return repr(text)[1:-1]  # strip surrounding quotes


class _PortReader:
    """Frames from a port the runner reads itself, with no reader thread, keeping what begins the next.

    The framing is ``serial_port.read_frame``, the loop ``SerialPort.read_raw``
    reads by, so a chunk that ends a frame is the next read's first bytes
    here too.

    Args:
        ser: Serial port object (real or FakeSerial).
    """

    def __init__(self, ser: Any) -> None:
        self.ser = ser
        self._carry = b""

    def frame(self, frame_gap_ms: int, timeout_ms: int) -> bytes:
        """The next frame, ended by ``frame_gap_ms`` of silence; empty bytes after ``timeout_ms``."""
        frame, self._carry = read_frame(self._next_chunk, self._carry, timeout_ms, frame_gap_ms)
        return frame

    def drain(self) -> None:
        """Discard pending input, the carried chunk with it."""
        self._carry = b""
        _drain(self.ser)

    def _next_chunk(self) -> bytes:
        """What the port holds now, else ``b""`` after a 10 ms wait."""
        waiting = self.ser.in_waiting if hasattr(self.ser, "in_waiting") else 0
        if waiting > 0:
            return self.ser.read(waiting)
        time.sleep(0.01)
        return b""


# A device that streams continuously never reports an empty buffer; the
# drain gives up after this long so the first test can start.
_DRAIN_LIMIT_S = 0.5


def _drain(ser: Any) -> None:
    """Discard pending input, bounded in time."""
    deadline = time.monotonic() + _DRAIN_LIMIT_S
    while time.monotonic() < deadline:
        waiting = ser.in_waiting if hasattr(ser, "in_waiting") else 0
        if waiting <= 0:
            break
        ser.read(waiting)


def _run_setup_cmds(reader: _PortReader, cmds: list[str], cfg: dict, frame_gap_ms: int) -> None:
    """Send setup/teardown commands and drain responses."""
    line_ending = cfg_value(cfg, "eol")
    enc = cfg_value(cfg, "encoding")
    for cmd_text in cmds:
        reader.ser.write((cmd_text + line_ending).encode(enc))
        reader.frame(frame_gap_ms, 1000)  # drain response


def build_test_result(
    tc: TestCase, response: bytes | None, elapsed_ms: float, passed: bool | None
) -> dict:
    """Build a JSON-serializable dict for a single test result.

    ``timeout_ms`` is the limit the test ran under and ``timed_out`` whether
    it ran out, so a reader never parses them out of ``error``'s text.
    """
    result: dict = {
        "index": tc.index,
        "name": tc.name,
        "passed": passed,
        "elapsed_ms": round(elapsed_ms, 1),
        "timeout_ms": tc.timeout_ms,
        "timed_out": response is None,
        "send_hex": _bytes_to_hex(tc.send_data),
        "expect_hex": _bytes_to_hex(tc.expect_data),
    }
    # Add text representations
    if tc.send_data:
        result["send_text"] = _bytes_to_text(tc.send_data)
    if tc.expect_data:
        result["expect_text"] = _bytes_to_text(tc.expect_data)

    if response is not None:
        result["actual_hex"] = _bytes_to_hex(response)
        result["actual_text"] = _bytes_to_text(response)
    else:
        result["actual_hex"] = ""
        result["error"] = f"Timeout ({tc.timeout_ms}ms)"

    # Include format specs if present
    if tc.send_fmt:
        result["send_fmt"] = tc.send_fmt
    if tc.expect_fmt:
        result["expect_fmt"] = tc.expect_fmt

    return result


def expand_result_template(template: str, proto_name: str, config_name: str = "") -> str:
    """Expand a result filename template.

    Supported placeholders:

    - ``{name}`` - config/project name (e.g. ``demo``)
    - ``{proto_name}`` - .pro file stem (e.g. ``at_test``)
    - ``{datetime}`` - ``YYYY-MM-DD-HH-MM-SS``
    - ``{date}`` - ``YYYYMMDD``
    - ``{time}`` - ``HHMMSS``

    For backward compatibility, ``{name}`` falls back to the proto file
    stem when no config name is provided.

    Args:
        template: Filename template string.
        proto_name: Base name from the .pro file (stem, no extension).
        config_name: Config/project name (e.g. ``demo``).

    Returns:
        Expanded filename string.
    """
    now = datetime.now()
    return template.format(
        name=config_name or proto_name,
        proto_name=proto_name,
        datetime=now.strftime("%Y-%m-%d-%H-%M-%S"),
        date=now.strftime("%Y%m%d"),
        time=now.strftime("%H%M%S"),
    )


def build_results(
    script: ProtoScript,
    pro_path: Path,
    source: str,
    cfg: Mapping,
    config_name: str,
    test_results: list[dict],
    pass_count: int,
    fail_count: int,
    elapsed_ms: float,
) -> dict:
    """The results document every runner produces.

    One shape for ``termapy --proto``, ``/proto.run`` and the debug
    screen, so a consumer reads one format whichever wrote the file.

    Args:
        script: The parsed script.
        pro_path: The script's path (its name goes in the metadata).
        source: The script text, recorded verbatim.
        cfg: The config the run used (port, baud rate, encoding).
        config_name: The config's name, ``""`` when none is loaded.
        test_results: One :func:`build_test_result` per test that ran.
        pass_count: Passing tests (iterations, under a repeat).
        fail_count: Failing tests.
        elapsed_ms: Whole-run wall time.

    Returns:
        A JSON-serializable dict: ``meta``, ``summary``, ``tests``,
        ``source``.
    """
    return {
        "meta": {
            "script": pro_path.name,
            "script_name": script.name or pro_path.stem,
            "timestamp": datetime.now().isoformat(timespec="milliseconds"),
            "config": config_name,
            "port": cfg["serial"]["port"],
            "baud_rate": cfg["serial"]["baud_rate"],
            "encoding": cfg_value(cfg, "encoding"),
        },
        "summary": {
            "total": pass_count + fail_count,
            "passed": pass_count,
            "failed": fail_count,
            "elapsed_ms": round(elapsed_ms, 1),
        },
        "tests": test_results,
        "source": source,
    }


def result_path(output_dir: Path, template: str, proto_name: str, config_name: str = "") -> Path:
    """Where a results document goes: ``template``, expanded, names a file in ``output_dir``.

    A name or a path under ``output_dir`` (``run2/x.json``), never one that
    leaves it (registry ``proto-results-in-folder``): a template often comes
    from a ``.pro`` someone else wrote, and running that script must not
    choose where on the disk a file lands.

    Args:
        output_dir: The folder the document goes in.
        template: The file name template (:func:`expand_result_template`).
        proto_name: The ``.pro`` file's stem.
        config_name: The config's name.

    Returns:
        The file's path; nothing is created.

    Raises:
        ValueError: The template names a placeholder that does not exist, or
            does not expand to a plain file name.
    """
    try:
        name = expand_result_template(template, proto_name, config_name)
    except (KeyError, IndexError, ValueError, AttributeError):
        # str.format's own errors: {oops}, {0}, a lone brace, {name.x}.
        raise ValueError(
            f"Invalid results file name: {template} "
            "(placeholders: {name} {proto_name} {datetime} {date} {time})"
        ) from None
    # A backslash is a folder on every OS, so a template means one place
    # everywhere; a colon is a drive, or on Windows a hidden stream in a file.
    path = None if ":" in name else inside(output_dir, name.replace("\\", "/"))
    if path is None or path == Path(output_dir).resolve():
        raise ValueError(
            f"Invalid results file name: {name} (it must stay inside {Path(output_dir).name}/)"
        )
    return path


def write_results(results: dict, out_path: Path) -> None:
    """Write a results document to :func:`result_path`'s answer, creating its folder.

    Raises:
        OSError: The file cannot be written.
    """
    ensure_folder(out_path.parent)
    write_atomic(out_path, json.dumps(results, indent=2))


def run_script_tests(ser: Any, script: ProtoScript, cfg: dict) -> tuple[list[dict], int, int]:
    """Run every test of ``script`` on an open port.

    A port error mid-run (the device unplugged, a driver fault) is
    recorded on the test in flight as its ``error`` and ends the run
    with every earlier result kept -- it used to propagate and discard
    them all.  The script-level teardown is skipped on that path, since
    the port is gone.

    Args:
        ser: An open serial port (real or FakeSerial).
        script: The parsed script.
        cfg: Config dict (``eol``, ``encoding`` for setup commands).

    Returns:
        ``(test_results, pass_count, fail_count)``.
    """
    frame_gap = script.frame_gap_ms
    pass_count = 0
    fail_count = 0
    test_results: list[dict] = []
    reader = _PortReader(ser)

    reader.drain()
    _run_setup_cmds(reader, script.setup, cfg, frame_gap)

    for test in script.tests:
        try:
            _run_setup_cmds(reader, test.setup, cfg, frame_gap)
            reader.drain()
            ser.write(test.send_data)

            t0 = time.monotonic()
            response = reader.frame(frame_gap, test.timeout_ms)
            elapsed_ms = (time.monotonic() - t0) * 1000
            if script.strip_ansi:
                response = strip_ansi(response)

            if response:
                passed = match_response(test.expect_data, response, test.expect_mask)
            else:
                passed = False
                response = None
            test_results.append(build_test_result(test, response, elapsed_ms, passed))
            if passed:
                pass_count += 1
            else:
                fail_count += 1

            _run_setup_cmds(reader, test.teardown, cfg, frame_gap)
        except OSError as e:
            failed = build_test_result(test, None, 0.0, False)
            failed["error"] = f"Serial error: {e}"
            test_results.append(failed)
            fail_count += 1
            return test_results, pass_count, fail_count

    _run_setup_cmds(reader, script.teardown, cfg, frame_gap)
    return test_results, pass_count, fail_count


def run_proto_tests(
    pro_path: Path,
    cfg: dict,
    output_dir: Path | None = None,
    template: str = "{name}_results.json",
) -> dict:
    """Run a .pro test script headlessly and write JSON results.

    Args:
        pro_path: Path to the .pro test script file.
        cfg: Config dict with serial settings.
        output_dir: Directory for JSON output. None = pro_path.parent / PROTO_RESULTS.
        template: Filename template for result file.

    Returns:
        JSON-serializable results dict.

    Raises:
        ValueError: If the .pro file is not UTF-8 text, or not TOML format with [[test]] sections,
            or its results template is not a plain file name.
        serial.SerialException: If the serial port cannot be opened.
    """
    # Parse script
    text = read_script_text(pro_path)
    result = load_proto_script(text)
    if result[0] != "toml":
        raise ValueError(
            f"{pro_path.name} is flat format - only TOML scripts with "
            f"[[test]] sections are supported for JSON test results"
        )
    script = result[1]

    # Where the results go, refused before the port opens: a script-level
    # json_file overrides the config template.
    if output_dir is None:
        output_dir = pro_path.parent / PROTO_RESULTS
    config_name = Path(cfg.get("_config_path", "")).stem or ""
    out_path = result_path(output_dir, script.json_file or template, pro_path.stem, config_name)

    # Open serial port
    diag_log.info("proto start: %s", pro_path)
    ser = open_serial(cfg, cap_folder=cap_folder_of(cfg.get("_config_path", "")))

    t_start = time.monotonic()

    try:
        test_results, pass_count, fail_count = run_script_tests(ser, script, cfg)
    finally:
        # Cleanup close: the only realistic failures are SerialException
        # (device vanished) or OSError; nothing actionable at this
        # point, drop the handle either way.
        import serial as _serial

        try:
            ser.close()
        except (OSError, _serial.SerialException):
            pass

    total_elapsed = (time.monotonic() - t_start) * 1000
    diag_log.info(
        "proto end: %s, %d passed, %d failed (%.0f ms)",
        pro_path.name,
        pass_count,
        fail_count,
        total_elapsed,
    )
    results = build_results(
        script,
        pro_path,
        text,
        cfg,
        config_name,
        test_results,
        pass_count,
        fail_count,
        total_elapsed,
    )

    write_results(results, out_path)

    return results
