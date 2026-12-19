"""A port with plain text sends it raw (registry ``port-text-sends-raw``).

``termapy PORT -e TEXT``, where TEXT does not start with the config's
prefix, sends the text as typed with the port's line ending and prints the
reply, running no command system.  A config name, a prefixed command and
``--json`` take the full one-shot path, as before.  Every run here is a
fresh process on ``loop://``, pyserial's software loopback (sw_loopback),
which echoes what it is sent.  The guard that the raw path loads none of the
command system is ``test_cli.TestPathsStayLight``'s; the run through the
jumpered adapter is ``test_hw_loopback``'s.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from termapy.config import create_config, new_config, read_config_file, write_config_file
from termapy.defaults import cfg_value
from termapy.scripting import parse_duration

pytestmark = [pytest.mark.slow, pytest.mark.sw_loopback]

# A reply line as the CLI prints it: the platform's newline, as on the full path.
NEWLINE = os.linesep.encode()


def _termapy(cfg_dir: Path, *argv: str) -> subprocess.CompletedProcess[bytes]:
    """Run ``termapy --cfg-dir <cfg_dir> <argv>`` through main() in a fresh process; its output as bytes."""
    env = {key: value for key, value in os.environ.items() if key != "TERMAPY_CFG_DIR"}
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; sys.argv = ['termapy', *sys.argv[1:]]; "
            "from termapy.entry import main; main()",
            "--cfg-dir",
            str(cfg_dir),
            *argv,
        ],
        cwd=cfg_dir,
        env=env,
        input=b"",
        capture_output=True,
        timeout=60,
    )


def _bench_config(cfg_dir: Path) -> None:
    """Make a config named ``bench`` on ``loop://`` under ``cfg_dir``."""
    create_config(cfg_dir / "bench" / "bench.cfg", new_config("bench", port="loop://"))


@pytest.mark.rule("port-text-sends-raw")
class TestRawPortSend:
    """``termapy PORT -e TEXT`` on ``loop://``: the examples approved 2026-12-18."""

    def test_text_comes_back_as_a_line_on_each_run(self, tmp_path):
        """termapy loop:// -e hello prints the echo as one line, on the run that makes the scratch config and the one that reuses it."""
        # Act
        runs = [_termapy(tmp_path, "loop://", "-e", "hello") for _ in range(2)]

        # Assert
        actual = [(run.returncode, run.stdout) for run in runs]
        expected = [(0, b"hello" + NEWLINE)] * 2
        assert actual == expected, [run.stderr for run in runs]

    def test_wait_ends_the_reply_after_that_much_quiet(self, tmp_path):
        """--wait 100ms prints the whole echo, then ends."""
        # Act
        result = _termapy(tmp_path, "loop://", "--wait", "100ms", "-e", "hello")

        # Assert
        assert (result.returncode, result.stdout) == (0, b"hello" + NEWLINE), result.stderr

    def test_wait_zero_sends_and_leaves_without_reading(self, tmp_path):
        """--wait 0 sends the line and exits at once, printing nothing."""
        # Act
        result = _termapy(tmp_path, "loop://", "--wait", "0", "-e", "hello")

        # Assert
        assert (result.returncode, result.stdout) == (0, b""), result.stderr

    def test_text_goes_out_as_typed(self, tmp_path):
        """$(CFG) in raw text is sent literally: the raw path expands nothing."""
        # Act
        result = _termapy(tmp_path, "loop://", "-e", "name $(CFG)")

        # Assert
        assert (result.returncode, result.stdout) == (0, b"name $(CFG)" + NEWLINE), result.stderr

    def test_a_prefixed_command_runs_in_full(self, tmp_path):
        """-e /port.info on a port runs the command, which names the port, and sends nothing for the loopback to echo."""
        # Act
        result = _termapy(tmp_path, "loop://", "-e", "/port.info")

        # Assert
        assert result.returncode == 0, result.stderr
        assert b"loop://" in result.stdout, "the command's page names the port"
        assert b"/port.info" not in result.stdout, "the line was not sent to the loopback"

    def test_json_runs_in_full(self, tmp_path):
        """--json -e hello on a port answers with the full path's one envelope."""
        # Act
        result = _termapy(tmp_path, "loop://", "--json", "-e", "hello")

        # Assert
        envelope = json.loads(result.stdout)
        assert result.returncode == 0, result.stderr
        assert (envelope["cmd"], envelope["success"], envelope["value"]) == ("hello", True, "hello")

    def test_a_named_config_runs_in_full(self, tmp_path):
        """A config named on the command line takes the full path, so $(CFG) expands to its name."""
        # Arrange
        _bench_config(tmp_path)

        # Act
        result = _termapy(tmp_path, "bench", "-e", "name $(CFG)")

        # Assert
        assert (result.returncode, result.stdout) == (0, b"name bench" + NEWLINE), result.stderr

    def test_wait_applies_to_a_named_config_too(self, tmp_path):
        """--wait sets a config's one-shot gap as well: --wait 100ms -e hello on bench prints the echo."""
        # Arrange
        _bench_config(tmp_path)

        # Act
        result = _termapy(tmp_path, "bench", "--wait", "100ms", "-e", "hello")

        # Assert
        assert (result.returncode, result.stdout) == (0, b"hello" + NEWLINE), result.stderr

    def test_on_connect_commands_do_not_run(self, tmp_path):
        """A scratch config's on-connect lines stay unsent: only the typed line goes out."""
        # Arrange -- the first run makes the scratch config; then it gains on-connect lines
        _termapy(tmp_path, "loop://", "-e", "hello")
        [cfg_path] = tmp_path.glob("*/*.cfg")
        cfg = read_config_file(cfg_path)
        cfg["on_connect_cmd"] = "ON_CONNECT_LINE"
        cfg["cli_on_connect_cmd"] = "CLI_ON_CONNECT_LINE"
        write_config_file(cfg_path, cfg)

        # Act
        result = _termapy(tmp_path, "loop://", "-e", "hello")

        # Assert
        assert (result.returncode, result.stdout) == (0, b"hello" + NEWLINE), result.stderr

    def test_a_bad_wait_is_a_usage_error(self, tmp_path):
        """--wait 500, a number with no unit, is refused with the duration reader's message before any config is made."""
        # Arrange
        with pytest.raises(ValueError) as refused:
            parse_duration("500")

        # Act
        result = _termapy(tmp_path, "loop://", "--wait", "500", "-e", "hello")

        # Assert
        assert result.returncode == 2, result.stderr
        assert f"argument --wait: {refused.value}".encode() in result.stderr, result.stderr
        assert list(tmp_path.glob("*/*.cfg")) == [], "refused before the scratch config is made"

    def test_a_port_that_will_not_open_says_why_on_stderr(self, tmp_path):
        """A port nothing answers at is reported on stderr, exit 1, and stdout stays empty for the reply it never got."""
        # Arrange -- a TCP port that nothing listens on
        with socket.create_server(("127.0.0.1", 0)) as free:
            tcp_port = free.getsockname()[1]
        port = f"socket://127.0.0.1:{tcp_port}"

        # Act
        result = _termapy(tmp_path, port, "-e", "hello")

        # Assert
        said = result.stderr.decode(errors="replace").splitlines()
        assert result.returncode == 1, said
        assert result.stdout == b"", "stdout holds only a reply"
        assert any(line.startswith(f"termapy: Cannot open {port}: ") for line in said), said

    def test_a_line_ending_word_is_sent_and_saved(self, tmp_path):
        """crlf after the port sends CR LF, the echo still prints as one line, and the scratch config keeps the ending."""
        # Act
        result = _termapy(tmp_path, "loop://", "crlf", "-e", "hello")

        # Assert
        [cfg_path] = tmp_path.glob("*/*.cfg")
        assert (result.returncode, result.stdout) == (0, b"hello" + NEWLINE), result.stderr
        assert cfg_value(read_config_file(cfg_path), "eol") == "\r\n", "saved for the next run"


@pytest.mark.rule("oneshot-status-names-writes")
class TestOneShotStatus:
    """An -e run says on stderr only what it wrote, so a terminal shows the device's reply and nothing else."""

    def test_a_reused_scratch_config_goes_unsaid(self, tmp_path):
        """The second loop:// -e hello reuses the scratch config as it stands: stderr is empty, stdout the echo."""
        # Arrange -- the first run creates the config
        _termapy(tmp_path, "loop://", "-e", "hello")

        # Act
        result = _termapy(tmp_path, "loop://", "-e", "hello")

        # Assert
        actual = (result.returncode, result.stdout, result.stderr)
        assert actual == (0, b"hello" + NEWLINE, b"")

    def test_a_command_on_a_reused_config_goes_unsaid(self, tmp_path):
        """The full path is quiet too: loop:// -e /port.info on a config that exists prints no Using line."""
        # Arrange
        _termapy(tmp_path, "loop://", "-e", "hello")

        # Act
        result = _termapy(tmp_path, "loop://", "-e", "/port.info")

        # Assert
        assert result.returncode == 0, result.stderr
        assert b"Using" not in result.stderr, "a reused config goes unsaid"

    def test_a_saved_setting_is_still_said(self, tmp_path):
        """A setting typed after the port is written, so loop:// 9600 -e hello still says Updated."""
        # Arrange
        _termapy(tmp_path, "loop://", "-e", "hello")

        # Act
        result = _termapy(tmp_path, "loop://", "9600", "-e", "hello")

        # Assert
        assert result.stderr.startswith(b"termapy: Updated "), result.stderr

    def test_a_run_script_still_says_using(self, tmp_path):
        """Only -e is quiet: loop:// --run on a config that exists still names it."""
        # Arrange
        _termapy(tmp_path, "loop://", "-e", "hello")
        script = tmp_path / "hi.run"
        script.write_text("/print hi\n", encoding="utf-8")

        # Act
        result = _termapy(tmp_path, "loop://", "--run", str(script))

        # Assert
        assert result.returncode == 0, result.stderr
        assert result.stderr.startswith(b"termapy: Using "), result.stderr
