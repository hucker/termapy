"""End-to-end tests for ``--exec`` / ``-e`` one-shot CLI mode.

These are subprocess-spawning tests (mirroring ``test_cli_gold.py`` and
``test_cli_prefix.py``) because the behavior we care about -- exit
code, stdout shape, autorun suppression -- only manifests through the
real entry point.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from termapy.entry import undo_git_bash_paths
from termapy.plugins.capabilities import STATE_MESSAGES

pytestmark = pytest.mark.slow  # subprocess spawn + full app boot


def _run(
    *extra_args: str, cfg_dir: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess:
    """Spawn ``termapy --cli --demo`` with extra args.  Captures both
    streams and returns the CompletedProcess for the caller to inspect
    ``returncode``, ``stdout``, ``stderr``.  ``env`` adds variables to the
    child's environment."""
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; "
            f"sys.argv = ['termapy', '--cli', '--demo', '--no-color', "
            f"'--cfg-dir', {cfg_dir!r}, "
            + ", ".join(repr(extra_arg) for extra_arg in extra_args)
            + "]; from termapy.entry import main; main()",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        env={**os.environ, **env} if env else None,
    )


def _run_on_absent_port(*extra_args: str, cfg_dir: str) -> subprocess.CompletedProcess:
    """Spawn ``termapy probe --cli`` on a config whose port, COM99, is not on the machine."""
    from termapy.config import create_config, new_config

    create_config(Path(cfg_dir) / "probe" / "probe.cfg", new_config("probe", port="COM99"))
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; "
            f"sys.argv = ['termapy', 'probe', '--cli', '--no-color', "
            f"'--cfg-dir', {cfg_dir!r}, "
            + ", ".join(repr(extra_arg) for extra_arg in extra_args)
            + "]; from termapy.entry import main; main()",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )


class TestOneShotConnectsOnNeed:
    """A one-shot opens the port only when its command uses it (registry oneshot-connects-on-need)."""

    @pytest.mark.rule("oneshot-connects-on-need")
    def test_a_one_shot_that_needs_no_port_runs_without_the_device(self, tmp_path):
        """With the board absent, a command that does not use the port runs and exits 0."""
        # Act
        result = _run_on_absent_port("-e", "/print", "no port needed", cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
        assert result.stdout.strip() == "no port needed", "the command ran, nothing else printed"
        assert "Cannot open" not in result.stdout + result.stderr, "no connect was attempted"

    @pytest.mark.rule("oneshot-connects-on-need")
    def test_a_one_shot_device_line_still_needs_the_port(self, tmp_path):
        """A bare device line sends bytes, so the one-shot connects first and fails on the absent port."""
        # Act
        result = _run_on_absent_port("-e", "AT", cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 1, f"stdout={result.stdout!r} stderr={result.stderr!r}"
        assert "Cannot open COM99" in result.stdout + result.stderr, "the port error, as before"

    @pytest.mark.rule("oneshot-connects-on-need")
    def test_a_one_shot_command_that_declares_the_port_still_connects(self, tmp_path):
        """A command whose declaration says serial_connected connects first, /term.raw among them."""
        # Act
        result = _run_on_absent_port("-e", "/term.raw", "AT", cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 1, f"stdout={result.stdout!r} stderr={result.stderr!r}"
        assert "Cannot open COM99" in result.stdout + result.stderr, (
            "the declaration asked for the port"
        )

    @pytest.mark.rule("uses-port-declared")
    def test_a_one_shot_connects_for_a_command_that_may_use_the_port(self, tmp_path):
        """A command declaring uses_port gets the port opened first, so its own check never answers Disconnected."""
        # Act -- what detection names is the demo's business, the connect is ours
        result = _run("-e", "/proto.crc.find", "cmd=AT+PKT", cfg_dir=str(tmp_path))

        # Assert
        assert STATE_MESSAGES["serial_connected"] not in result.stdout + result.stderr, (
            f"the one-shot opened the port first; stdout={result.stdout!r}"
        )

    @pytest.mark.rule("uses-port-declared")
    @pytest.mark.parametrize(
        "words",
        [
            ["/proto.crc.find", "bin=01", "03", "00", "00", "00", "0A", "C5", "CD"],
            ["/proto.send", "--dry-run", "01", "02", "03"],
            ["$(X)", "<-", "/app.ver"],
        ],
    )
    def test_arguments_that_use_no_port_open_none(self, tmp_path, words):
        """bin=, --dry-run and a capture of a command run with the board absent: the declaration names the argument that decides."""
        # Act
        result = _run_on_absent_port("-e", *words, cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
        assert "Cannot open" not in result.stdout + result.stderr, "no connect was attempted"

    @pytest.mark.rule("uses-port-declared")
    @pytest.mark.parametrize(
        "words",
        [
            ["/proto.send", "01", "02", "03"],
            ["$(X)", "<-", "AT"],
        ],
    )
    def test_arguments_that_use_the_port_still_open_it(self, tmp_path, words):
        """A send without --dry-run and a capture of a device line still connect first, and fail on the absent port."""
        # Act
        result = _run_on_absent_port("-e", *words, cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 1, f"stdout={result.stdout!r} stderr={result.stderr!r}"
        assert "Cannot open COM99" in result.stdout + result.stderr, "the port was asked for"


class TestCliExec:
    """``--exec``/``-e`` runs one command, prints to stdout, exits."""

    def test_exec_success_exits_zero(self, tmp_path):
        """A successful one-shot command exits 0 and prints its output to stdout."""
        # Arrange / Act -- /help port is a deterministic local command
        # with multi-line output.  Always succeeds.
        result = _run("--exec", "/help port", cfg_dir=str(tmp_path))

        # Assert
        actual_code = result.returncode
        expected_code = 0
        assert actual_code == expected_code, (
            f"--exec /help port should exit 0, got {actual_code}; stderr={result.stderr!r}"
        )
        assert "port" in result.stdout.lower(), (
            f"stdout should mention port help, got {result.stdout!r}"
        )

    def test_exec_unknown_command_exits_one(self, tmp_path):
        """A CmdResult.fail from the one-shot command becomes exit 1 for shell callers."""
        # Arrange / Act -- a command that doesn't exist.  Dispatch
        # returns CmdResult.fail, exec mode maps that to exit code 1.
        result = _run("--exec", "/notacommand", cfg_dir=str(tmp_path))

        # Assert
        actual_code = result.returncode
        expected_code = 1
        assert actual_code == expected_code, (
            f"--exec on unknown command should exit 1, got {actual_code}; "
            f"stdout={result.stdout!r} stderr={result.stderr!r}"
        )

    def test_exec_and_run_are_two_modes(self, tmp_path):
        """--run with --exec is refused up front: each chooses what termapy runs (cli_modes)."""
        # Arrange / Act -- refused before anything runs.
        result = _run(
            "--run",
            "any.run",
            "--exec",
            "AT+VER",
            cfg_dir=str(tmp_path),
        )

        # Assert
        assert result.returncode == 2, f"a usage error; stderr={result.stderr!r}"
        assert "use --run or -e, not both" in result.stderr, result.stderr

    @pytest.mark.rule("exec-is-the-rest-of-the-line")
    def test_the_rest_of_the_line_is_the_command(self, tmp_path):
        """The words after -e are the command, joined with spaces, so a one-liner needs no quotes."""
        # Act
        result = _run("-e", "/print", "hello", "wide", "world", cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 0, f"stderr={result.stderr!r}"
        assert result.stdout.strip() == "hello wide world", "the words joined with single spaces"

    @pytest.mark.rule("exec-is-the-rest-of-the-line")
    def test_quoted_and_unquoted_run_the_same_command(self, tmp_path):
        """One quoted word and the same text as separate words are the same command."""
        # Act
        quoted = _run("-e", "/print hello wide world", cfg_dir=str(tmp_path))
        unquoted = _run("-e", "/print", "hello", "wide", "world", cfg_dir=str(tmp_path))

        # Assert
        assert quoted.stdout == unquoted.stdout, "the join makes the two spellings one command"

    @pytest.mark.rule("exec-is-the-rest-of-the-line")
    def test_a_flag_after_exec_belongs_to_the_command(self, tmp_path):
        """Everything after -e is the command, a termapy flag included, so termapy's flags go before it."""
        # Act -- argparse's own --version would print the version and exit
        result = _run("-e", "/print", "after", "--version", cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 0, f"stderr={result.stderr!r}"
        assert result.stdout.strip() == "after --version", "the flag reached the command as text"

    def test_an_empty_exec_is_refused(self, tmp_path):
        """-e with nothing after it is a usage error that says what -e takes."""
        # Act
        result = _run("-e", cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 2, f"a usage error; stderr={result.stderr!r}"
        assert "needs a command" in result.stderr, "says what is missing"

    @pytest.mark.rule("json-flag-reaches-the-command")
    def test_json_before_exec_is_the_commands_json(self, tmp_path):
        """--json before -e is handed to the command, so the one-shot prints the command's envelope."""
        # Act
        before = _run("--json", "-e", "/print", "hi", cfg_dir=str(tmp_path))
        after = _run("-e", "/print", "hi", "--json", cfg_dir=str(tmp_path))

        # Assert
        assert before.returncode == 0, f"stderr={before.stderr!r}"
        envelope = json.loads(before.stdout)
        assert (envelope["cmd"], envelope["value"]) == ("/print hi", "hi"), "the command's envelope"
        twin = json.loads(after.stdout)
        envelope.pop("elapsed_s"), twin.pop("elapsed_s")
        assert envelope == twin, "the two spellings are one command, timing aside"

    @pytest.mark.rule("json-flag-reaches-the-command")
    def test_json_before_exec_reaches_a_bare_device_line(self, tmp_path):
        """A bare device line takes --json as a typed line does: the exchange comes back as the envelope."""
        # Act
        result = _run("--json", "-e", "AT+INFO", cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 0, f"stderr={result.stderr!r}"
        envelope = json.loads(result.stdout.strip().splitlines()[-1])
        assert envelope["cmd"] == "AT+INFO", "the device line is the request"
        assert envelope["success"] and envelope["value"], "the reply is the value"

    @pytest.mark.rule("envelope-is-the-whole-answer")
    def test_a_one_shot_device_line_prints_the_envelope_alone(self, tmp_path):
        """--json -e on a device line prints one envelope and nothing beside it, no request echo."""
        # Act
        result = _run("--json", "-e", "AT+INFO", cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 0, f"stderr={result.stderr!r}"
        envelope = json.loads(result.stdout)
        assert envelope["cmd"] == "AT+INFO", "all of stdout is the one envelope"

    def test_a_second_exec_is_refused(self, tmp_path):
        """-e twice is refused, where argparse used to run only the last one silently."""
        # Act
        result = _run("-e", "/print a", "-e", "/print b", cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 2, f"a usage error; stderr={result.stderr!r}"
        assert "takes one command" in result.stderr, "names the rule"
        assert "--run" in result.stderr, "and the way to run several"
        assert result.stdout.strip() == "", "neither command ran"

    def test_a_line_break_in_exec_is_refused(self, tmp_path):
        """A line break inside -e is refused rather than run as one mangled command."""
        # Act
        result = _run("-e", "/print a\n/print b", cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 2, f"a usage error; stderr={result.stderr!r}"
        assert "without line breaks" in result.stderr, "names what is wrong"


class TestOneShotAnswers:
    """What a one-shot tells an agent: the port when a line needs it, the exit status, the flag as data."""

    @pytest.mark.rule("oneshot-connects-on-need")
    def test_a_command_that_runs_a_device_line_gets_the_port(self, tmp_path):
        """/cap.wire cmd= declares uses_port, so the one-shot opens the port and its bytes go out."""
        # Act
        result = _run("-e", "/cap.wire cmd=AT+INFO", "--json", cfg_dir=str(tmp_path))

        # Assert -- the envelope is the first line; the wire dump follows it
        envelope = json.loads(result.stdout.splitlines()[0])
        assert envelope["success"] is True, envelope
        assert "41 54 2B 49 4E 46 4F" in result.stdout, (
            "the TX hex of AT+INFO is in the dump: the port was open before /cap.wire sent"
        )

    @pytest.mark.rule("oneshot-connects-on-need")
    def test_a_run_one_shot_gets_the_port_for_its_script(self, tmp_path):
        """-e /run <script> declares runs_lines, so the script's device line is answered."""
        # Arrange
        script = tmp_path / "info.run"
        script.write_text("# Info\nAT+INFO\n", encoding="utf-8")

        # Act
        result = _run("-e", f"/run {script}", cfg_dir=str(tmp_path))

        # Assert
        output = result.stdout + result.stderr
        assert STATE_MESSAGES["serial_connected"] not in output, output
        assert "Free memory" in result.stdout, "the device answered the script's line"

    def test_a_run_script_with_a_failing_line_exits_1_and_runs_on(self, tmp_path):
        """--run exits 1 when a line failed, and still ran past it (run-ends-only-at-a-stop)."""
        # Arrange
        script = tmp_path / "bad.run"
        script.write_text("# Bad\n/nosuchcmd\n/print after\n", encoding="utf-8")

        # Act
        result = _run("--run", str(script), cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 1, result.stdout
        assert "after" in result.stdout, "the line after the failure still ran"

    def test_a_missing_run_script_exits_1_and_names_it(self, tmp_path):
        """--run of a script that is not there exits 1 and says which one."""
        # Act
        result = _run("--run", str(tmp_path / "absent.run"), cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 1, result.stdout
        assert "absent" in result.stdout, "the missing script is named"

    def test_a_clean_run_script_exits_0(self, tmp_path):
        """--run of a script whose every line succeeds exits 0."""
        # Arrange
        script = tmp_path / "fine.run"
        script.write_text("# Fine\n/print ok\n", encoding="utf-8")

        # Act
        result = _run("--run", str(script), cfg_dir=str(tmp_path))

        # Assert
        assert (result.returncode, "ok" in result.stdout) == (0, True), result.stdout

    def test_a_run_script_whose_checks_pass_exits_0(self, tmp_path):
        """--run of a script whose /assert checks and summary pass exits 0, for pytest to read."""
        # Arrange
        script = tmp_path / "checks.run"
        script.write_text(
            "# Checks\n$(R) <- /port.baud_rate --json\n/assert R.success == true\n"
            "/assert.soft R.value == 115200\n/assert.results\n",
            encoding="utf-8",
        )

        # Act
        result = _run("--run", str(script), cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 0, result.stdout
        assert "PASS  2/2  All tests pass" in result.stdout

    def test_a_run_script_stops_at_a_missed_assert_and_exits_1(self, tmp_path):
        """--run stops at a missed /assert and exits 1."""
        # Arrange
        script = tmp_path / "checks.run"
        script.write_text(
            "# Checks\n$(B) <- /port.baud_rate\n/assert B == 9600\n/print after\n", encoding="utf-8"
        )

        # Act
        result = _run("--run", str(script), cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 1, result.stdout
        assert "after" not in result.stdout, "the line after the missed check never ran"

    def test_a_soft_miss_fails_the_run_without_a_summary(self, tmp_path):
        """--run of a script with a soft miss and no /assert.results runs to its end and exits 1."""
        # Arrange
        script = tmp_path / "checks.run"
        script.write_text(
            "# Checks\n$(B) <- /port.baud_rate\n/assert.soft B == 9600\n/print after\n",
            encoding="utf-8",
        )

        # Act
        result = _run("--run", str(script), cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 1, result.stdout
        assert "after" in result.stdout, "a soft miss never stops the script"

    def test_a_one_shot_soft_miss_exits_1(self, tmp_path):
        """-e of a soft check that misses exits 1, as a missed /assert does."""
        # Act
        result = _run("-e", "/assert.soft PORT.STATE == nope", cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 1, result.stdout

    @pytest.mark.rule("run-answers-for-its-lines")
    @pytest.mark.parametrize(
        "body",
        [
            "$(B) <- /port.baud_rate\n/assert B == 9600\n",
            "$(B) <- /port.baud_rate\n/assert.soft B == 9600\n/print after\n",
            "/nosuchcmd\n/print after\n",
        ],
        ids=["hard-miss", "soft-miss", "bad-line"],
    )
    def test_a_one_shot_run_exits_1_when_a_line_failed(self, tmp_path, body):
        """-e "/run file" exits 1 when a line of the script failed, as --run does."""
        # Arrange
        script = tmp_path / "checks.run"
        script.write_text(f"# Checks\n{body}", encoding="utf-8")

        # Act
        result = _run("-e", f"/run {script}", cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 1, result.stdout
        assert "checks.run: 1 line failed" in result.stdout, "the run names its count"

    @pytest.mark.rule("run-answers-for-its-lines")
    @pytest.mark.parametrize(
        ("args", "said"),
        [
            (("-e", "/run {script}"), "ki.run did not finish"),
            (("--run", "{script}"), "Script interrupted"),
        ],
        ids=["one-shot", "run"],
    )
    def test_a_ctrl_c_in_a_script_exits_1(self, tmp_path, args, said):
        """A Ctrl+C in the middle of a script's line ends the run as a stop does: exit 1, under -e and --run."""
        # Arrange -- a global plugin whose command raises, as a Ctrl+C there does
        plugin_folder = tmp_path / "plugin"
        plugin_folder.mkdir()
        (plugin_folder / "ctrl_c.py").write_text(
            "from termapy.plugins import CmdResult, Command\n\n\n"
            "def _handler(ctx, args: str) -> CmdResult:\n"
            '    """Raise as a Ctrl+C in the middle of a command does."""\n'
            "    raise KeyboardInterrupt\n\n\n"
            'COMMAND = Command(name="ctrl_c", help="Raise a Ctrl+C.", handler=_handler)\n',
            encoding="utf-8",
        )
        script = tmp_path / "ki.run"
        script.write_text("# Ctrl+C\n/print before\n/ctrl_c\n/print after\n", encoding="utf-8")

        # Act
        result = _run(*(arg.format(script=script) for arg in args), cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 1, result.stdout + result.stderr
        assert said in result.stdout, result.stdout
        assert "after" not in result.stdout, "the line after the Ctrl+C never ran"

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_run_a_stop_ended_exits_1(self, tmp_path):
        """--run of a script that /stop ended between lines exits 1: its checks never ran."""
        # Arrange
        script = tmp_path / "stopped.run"
        script.write_text("# Stopped\n/print before\n/stop\n/print after\n", encoding="utf-8")

        # Act
        result = _run("--run", str(script), cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 1, result.stdout
        assert "after" not in result.stdout, "the line after the stop never ran"

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_one_shot_run_envelope_carries_the_count(self, tmp_path):
        """-e "/run file --json" prints one envelope whose data holds the path, the count, that it finished, and the failed line."""
        # Arrange
        script = tmp_path / "checks.run"
        script.write_text("# Checks\n/nosuchcmd\n/print after\n", encoding="utf-8")

        # Act
        result = _run("-e", f"/run {script} --json", cfg_dir=str(tmp_path))
        envelopes = [
            json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")
        ]

        # Assert
        keys = ("path", "failed", "finished")
        actual = [
            (
                envelope["success"],
                envelope["value"],
                {key: envelope["data"][key] for key in keys},
                [(row["line"], row["cmd"]) for row in envelope["data"]["failures"]],
            )
            for envelope in envelopes
        ]
        full = str(script.resolve())
        expected = [
            (False, full, {"path": full, "failed": 1, "finished": True}, [(2, "/nosuchcmd")])
        ]
        assert actual == expected, result.stdout

    @pytest.mark.rule("run-answers-for-its-lines")
    def test_a_one_shot_run_that_passes_exits_0(self, tmp_path):
        """-e "/run file" of a script whose checks pass exits 0."""
        # Arrange
        script = tmp_path / "checks.run"
        script.write_text(
            "# Checks\n$(B) <- /port.baud_rate\n/assert B == 115200\n", encoding="utf-8"
        )

        # Act
        result = _run("-e", f"/run {script}", cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 0, result.stdout

    def test_a_run_script_with_soft_misses_runs_on_and_exits_1(self, tmp_path):
        """--run of a script whose only misses are soft, ending in /assert.results, runs to its end and exits 1."""
        # Arrange
        script = tmp_path / "checks.run"
        script.write_text(
            "# Checks\n$(B) <- /port.baud_rate\n/assert.soft B == 9600\n/assert.results\n"
            "/print after\n",
            encoding="utf-8",
        )

        # Act
        result = _run("--run", str(script), cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 1, result.stdout
        assert "after" in result.stdout, "a soft miss never stops the script"

    @pytest.mark.rule("json-flag-reaches-the-command")
    def test_json_before_exec_keeps_the_line_as_typed(self, tmp_path):
        """--json before -e rides as the command's suffix, so the line's own spacing survives."""
        # Act
        result = _run("--json", "-e", "/print a  b", cfg_dir=str(tmp_path))

        # Assert
        envelope = json.loads(result.stdout)
        assert envelope["success"] is True, envelope
        assert "a  b" in envelope["output_lines"], (
            "two spaces kept: the flag was not pasted onto the line"
        )

    @pytest.mark.rule("json-flag-reaches-the-command")
    def test_json_before_exec_stays_out_of_a_cmd_value(self, tmp_path):
        """--json before -e never lands inside cmd=, so the outer command answers the envelope."""
        # Act
        result = _run("--json", "-e", "/repeat count=1 cmd=/app.ver", cfg_dir=str(tmp_path))

        # Assert
        envelope = json.loads(result.stdout)
        assert envelope["success"] is True, envelope

    @pytest.mark.rule("failure-is-failure")
    def test_a_port_page_for_a_missing_port_fails(self, tmp_path):
        """/port.chip on a port that is not there is a failure, in the envelope and the exit status."""
        # Act
        result = _run("-e", "/port.chip COM99", "--json", cfg_dir=str(tmp_path))

        # Assert
        envelope = json.loads(result.stdout)
        assert (result.returncode, envelope["success"]) == (1, False), envelope
        assert "COM99" in envelope["error"], "the error names the port"

    @pytest.mark.rule("failure-is-failure")
    def test_a_port_field_for_a_missing_port_fails(self, tmp_path):
        """/port.chip.<field> on a port that is not there fails instead of answering the message as its value."""
        # Act
        result = _run("-e", "/port.chip.driver COM99", "--json", cfg_dir=str(tmp_path))

        # Assert
        envelope = json.loads(result.stdout)
        assert (result.returncode, envelope["success"]) == (1, False), envelope
        assert envelope["value"] in ("", None), "no value is handed on for a missing port"


class TestOneShotHangs:
    """A one-shot never parks an unattended agent: a blank command, a UI switch, a reader that left."""

    def test_an_empty_exec_is_a_usage_error(self, tmp_path):
        """-e with an empty command exits 2 and says what -e needs, instead of starting the TUI."""
        # Act
        result = _run("-e", "", cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 2, result.stderr
        assert "-e needs a command" in result.stderr, "the usage error names the flag"

    def test_a_blank_exec_is_a_usage_error(self, tmp_path):
        """-e with only whitespace exits 2 instead of sending the whitespace to the device."""
        # Act
        result = _run("-e", "   ", cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 2, result.stderr

    @pytest.mark.rule("noop-says-so")
    def test_a_ui_switch_in_a_one_shot_is_refused(self, tmp_path):
        """-e /app.tui has no terminal to hand over, so it fails with a sentence instead of starting the TUI."""
        # Act
        result = _run("-e", "/app.tui", cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 1, result.stdout
        assert "Not available in a one-shot." in result.stdout, "the refusal says why"

    def test_a_vt100_switch_in_a_one_shot_is_refused(self, tmp_path):
        """-e /app.vt100 is refused before the CLI sees it: its tui_mode gate answers, exit 1."""
        # Act
        result = _run("-e", "/app.vt100", cfg_dir=str(tmp_path))

        # Assert
        assert (result.returncode, "not available" in result.stdout.lower()) == (1, True), (
            result.stdout
        )

    def test_a_run_script_with_a_ui_switch_runs_on_and_exits(self, tmp_path):
        """A --run script containing /app.tui refuses that line, runs the rest and exits 1."""
        # Arrange
        script = tmp_path / "switch.run"
        script.write_text("# Switch\n/print before\n/app.tui\n/print after\n", encoding="utf-8")

        # Act
        result = _run("--run", str(script), cfg_dir=str(tmp_path))

        # Assert
        assert result.returncode == 1, result.stdout
        assert "after" in result.stdout, "the script ran past the refused switch"

    def test_a_reader_that_closes_stdout_ends_the_run_quietly(self, tmp_path):
        """A one-shot whose stdout reader leaves (| head) exits with no traceback and no plugin error."""
        # Arrange -- the same spawn as _run, but with a pipe this test closes early
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import sys; "
                f"sys.argv = ['termapy', '--cli', '--demo', '--no-color', '--cfg-dir', {str(tmp_path)!r}, "
                "'-e', '/help']; from termapy.entry import main; main()",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert process.stdout is not None and process.stderr is not None

        # Act -- read one line, then walk away; stderr is small, so waiting first cannot fill its pipe
        process.stdout.readline()
        process.stdout.close()
        process.wait(timeout=30)
        stderr = process.stderr.read()
        process.stderr.close()

        # Assert
        text = stderr.decode("utf-8", errors="replace")
        assert "Traceback" not in text, text
        assert "Plugin error" not in text, "a closed pipe is not the command's fault"
        assert process.returncode == 0, f"exit {process.returncode}; stderr: {text}"


class TestCtrlCBeforeTheCommand:
    """A Ctrl+C before a frontend runs ends termapy in one line, exit 130."""

    @pytest.mark.rule("interrupt-one-line")
    def test_a_ctrl_c_while_plugins_load_is_one_line(self, tmp_path):
        """An interrupt during plugin load says so in one line on stderr and exits 130, with no traceback."""
        # Arrange -- a config plugin that raises at import, as a Ctrl+C there does
        from termapy.config import create_config, new_config
        from termapy.folders import PLUGIN

        create_config(tmp_path / "probe" / "probe.cfg", new_config("probe", port="DEMO"))
        plugin_folder = tmp_path / "probe" / PLUGIN
        plugin_folder.mkdir()
        (plugin_folder / "ctrl_c.py").write_text("raise KeyboardInterrupt\n", encoding="utf-8")

        # Act
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; "
                f"sys.argv = ['termapy', 'probe', '--no-color', '--cfg-dir', {str(tmp_path)!r}, "
                "'-e', '/print never']; from termapy.entry import main; main()",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )

        # Assert
        assert (result.returncode, result.stderr) == (130, "termapy: interrupted\n"), result.stderr
        assert "never" not in result.stdout, "the command never ran"


# What a Git for Windows bash session puts in a program's environment.
_GIT_BASH = {"MSYSTEM": "MINGW64", "SHELL": r"C:\Program Files\Git\bin\bash.exe"}


class TestGitBashPaths:
    """In Git Bash, -e gets back each / the shell turned into its install folder (2026-12-22).

    The words are the ones Git Bash handed termapy in a probe on Windows 11:
    ``/print`` arrived as ``C:/Program Files/Git/print``.
    """

    def test_a_command_gets_its_slash_back(self):
        """The command word Git Bash rewrote is the command again."""
        actual = undo_git_bash_paths(["C:/Program Files/Git/print", "hi"], _GIT_BASH)
        assert actual == ["/print", "hi"]

    def test_a_key_value_gets_its_slash_back(self):
        """A command after cmd= gets its / back too, since Git Bash rewrites after the =."""
        words = ["C:/Program Files/Git/run.every", "1s", "cmd=C:/Program Files/Git/print", "tick"]
        actual = undo_git_bash_paths(words, _GIT_BASH)
        assert actual == ["/run.every", "1s", "cmd=/print", "tick"]

    def test_msys2s_root_is_above_usr_bin(self):
        """Under MSYS2 the folder / means is the one above usr/bin."""
        env = {"MSYSTEM": "UCRT64", "SHELL": r"C:\msys64\usr\bin\bash.exe"}
        actual = undo_git_bash_paths(["C:/msys64/print", "hi"], env)
        assert actual == ["/print", "hi"]

    def test_a_drive_path_the_user_typed_is_kept(self):
        """/c/logs/x.txt arrives as C:/logs/x.txt, a real path outside the install folder, so it stays."""
        words = ["C:/Program Files/Git/cap.text", "C:/logs/x.txt"]
        actual = undo_git_bash_paths(words, _GIT_BASH)
        assert actual == ["/cap.text", "C:/logs/x.txt"]

    def test_outside_git_bash_nothing_changes(self):
        """With no MSYSTEM, a word that only looks rewritten is left as it came."""
        words = ["C:/Program Files/Git/print", "hi"]
        actual = undo_git_bash_paths(words, {"SHELL": _GIT_BASH["SHELL"]})
        assert actual == words

    def test_a_one_shot_from_git_bash_runs_the_command(self, tmp_path):
        """End to end: the words Git Bash hands termapy run /print, not a device line."""
        # Act
        result = _run(
            "-e", "C:/Program Files/Git/print", "hi", cfg_dir=str(tmp_path), env=_GIT_BASH
        )

        # Assert
        assert result.returncode == 0, f"stderr={result.stderr!r}"
        assert result.stdout.strip() == "hi", "the command ran; nothing went to the device"


@pytest.fixture
def json_cli(tmp_path):
    """A ``--json`` one-shot's CLI on the DEMO port, writing to a terminal (``screen_json``), in color."""
    from termapy.cli import CLITerminal
    from termapy.defaults import default_cfg

    default_serial = default_cfg()["serial"]
    assert isinstance(default_serial, dict), "DEFAULT_CFG['serial'] is a dict"
    cfg = {**default_cfg(), "serial": {**default_serial, "port": "DEMO", "baud_rate": 115200}}
    config_path = tmp_path / "rig" / "rig.cfg"
    config_path.parent.mkdir()
    config_path.write_text(json.dumps(cfg), encoding="utf-8")
    terminal = CLITerminal(cfg, str(config_path), term_width=120, exec_json=True)
    terminal.repl.global_root = tmp_path
    assert terminal._connect() is True, "the DEMO port opens"
    # What the CLI sets when stdout is a terminal (capsys is not one).
    terminal.repl.screen_json = True
    yield terminal
    terminal._disconnect()


@pytest.mark.rule("json-oneshot-stdout-is-envelopes")
class TestJsonOneShotAtATerminal:
    """At a terminal a --json one-shot's envelope is laid out for a person; a pipe keeps one line each."""

    def test_the_envelope_is_laid_out_by_json_fmt(self, json_cli, capsys):
        """At a terminal the envelope is indented by json_fmt.indent, and highlighting leaves no markup behind."""
        # Arrange
        capsys.readouterr()

        # Act
        json_cli.repl.dispatch_full(json_cli.repl.with_json("/print hi"))

        # Assert
        out = capsys.readouterr().out
        lines = out.splitlines()
        assert json.loads(out)["cmd"] == "/print hi", f"stdout is one JSON document: {out!r}"
        assert lines[:2] == ["{", '  "cmd": "/print hi",'], f"indented by 2: {lines[:3]}"

    def test_indent_0_keeps_one_line_at_a_terminal(self, json_cli, capsys):
        """json_fmt.indent 0 is one line, at a terminal as in a pipe."""
        # Arrange
        json_cli.repl.store_cfg("json_fmt.indent", 0)
        capsys.readouterr()

        # Act
        json_cli.repl.dispatch_full(json_cli.repl.with_json("/print hi"))

        # Assert
        [envelope] = _envelopes(capsys.readouterr().out)
        assert envelope["success"] is True, envelope


def _envelopes(stdout: str) -> list[dict]:
    """Every line of ``stdout`` read as JSON: a line that is not fails the test."""
    return [json.loads(line) for line in stdout.splitlines() if line.strip()]


@pytest.mark.rule("json-oneshot-stdout-is-envelopes")
class TestJsonOneShotStdout:
    """Under --json a one-shot's stdout is its envelope and nothing else; every other line goes to stderr."""

    def test_a_port_that_will_not_open_is_an_envelope(self, tmp_path):
        """A device line on an absent port answers with an envelope carrying the open error, exit 1."""
        # Act
        result = _run_on_absent_port("--json", "-e", "AT", cfg_dir=str(tmp_path))

        # Assert
        [envelope] = _envelopes(result.stdout)
        assert result.returncode == 1, result.stderr
        assert (envelope["success"], envelope["error"].startswith("Cannot open COM99")) == (
            False,
            True,
        )

    def test_a_reply_after_a_send_is_not_on_stdout(self, tmp_path):
        """/term.send's envelope is stdout's one line; the device's reply that follows goes to stderr."""
        # Act
        result = _run("--json", "-e", "/term.send AT", cfg_dir=str(tmp_path))

        # Assert
        [envelope] = _envelopes(result.stdout)
        assert (result.returncode, envelope["success"]) == (0, True), result.stderr

    def test_a_device_error_exits_0_and_says_so_in_the_envelope(self, tmp_path):
        """A device's error reply exits 0 as without --json: termapy dispatched it; the envelope says success false."""
        # Act
        result = _run("--json", "-e", "AT+NOPE", cfg_dir=str(tmp_path))

        # Assert
        [envelope] = _envelopes(result.stdout)
        assert result.returncode == 0, "the exit code follows the dispatch, not the reply"
        assert (envelope["success"], "AT+NOPE" in envelope["error"]) == (False, True), envelope

    def test_a_prototype_note_goes_to_stderr(self, tmp_path):
        """A prototype family's once-a-session note goes to stderr, so stdout stays one envelope."""
        # Act
        result = _run("--json", "-e", "/firmware", cfg_dir=str(tmp_path))

        # Assert
        assert len(_envelopes(result.stdout)) == 1, result.stdout
        assert "is a prototype" in result.stderr, result.stderr

    def test_an_answered_question_goes_to_stderr(self, tmp_path):
        """The --yes answer to a delete's question goes to stderr beside the notes, not before the envelope."""
        # Arrange
        other = tmp_path / "other" / "other.cfg"
        other.parent.mkdir()
        other.write_text(json.dumps({"title": "other"}), encoding="utf-8")

        # Act
        result = _run("--yes", "--json", "-e", "/cfg.delete other", cfg_dir=str(tmp_path))

        # Assert
        [envelope] = _envelopes(result.stdout)
        assert envelope["success"] is True, envelope
        assert "[y/N] y (--yes)" in result.stderr, result.stderr


def _termapy(*argv: str, cfg_dir: str) -> subprocess.CompletedProcess:
    """Spawn ``termapy`` with ``argv`` beside ``--no-color --cfg-dir`` and nothing else: no --demo, no --cli."""
    command = ["termapy", "--no-color", "--cfg-dir", cfg_dir, *argv]
    return subprocess.run(
        [
            sys.executable,
            "-c",
            f"import sys; sys.argv = {command!r}; from termapy.entry import main; main()",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.rule("json-oneshot-always-answers")
class TestJsonOneShotAlwaysAnswers:
    """A one-shot asked for JSON prints one envelope whatever happens, a run that cannot start included."""

    @pytest.mark.parametrize(
        ("argv", "code", "error"),
        [
            (["nosuch", "--json", "-e", "/app.ver"], 1, "Unknown config or port: nosuch"),
            (["nosuch.cfg", "--json", "-e", "/app.ver"], 1, "config not found: "),
            (["broken", "--json", "-e", "/app.ver"], 1, "failed to load config: "),
            (
                ["--json", "--version", "-e", "/app.ver"],
                2,
                "use --version or -e, not both",
            ),
            (["--json", "--bogus", "-e", "/app.ver"], 2, "unrecognized arguments: --bogus"),
            (["--json", "-e", " "], 2, "-e needs a command"),
        ],
        ids=[
            "unknown config or port",
            "config not found",
            "config will not load",
            "usage error",
            "unknown flag",
            "-e refused",
        ],
    )
    def test_a_run_that_cannot_start_answers_with_its_envelope(self, tmp_path, argv, code, error):
        """The envelope carries why the run could not start; stderr keeps its line and the exit code is unchanged."""
        # Arrange
        broken = tmp_path / "broken" / "broken.cfg"
        broken.parent.mkdir()
        broken.write_text("{ not json", encoding="utf-8")

        # Act
        result = _termapy(*argv, cfg_dir=str(tmp_path))

        # Assert
        [envelope] = _envelopes(result.stdout)
        assert result.returncode == code, result.stderr
        assert (envelope["success"], envelope["error"].startswith(error)) == (False, True), envelope
        assert "termapy: " in result.stderr, "stderr keeps the line a person reads"

    def test_silent_answers_a_run_that_cannot_start_with_nothing(self, tmp_path):
        """--silent prints no envelope for a run that cannot start, as it prints none for a command."""
        # Act
        result = _termapy("--silent", "nosuch", "--json", "-e", "/app.ver", cfg_dir=str(tmp_path))

        # Assert
        assert (result.returncode, result.stdout) == (1, ""), result.stderr

    @pytest.mark.parametrize(
        "argv",
        [["--json", "-e", "/nosuch"], ["-e", "/nosuch", "--json"]],
        ids=["flag first", "flag last"],
    )
    def test_an_unknown_command_answers_with_an_envelope(self, tmp_path, argv):
        """An unknown command's error is an envelope however --json is written, and the run exits 1."""
        # Act
        result = _run(*argv, cfg_dir=str(tmp_path))

        # Assert
        [envelope] = _envelopes(result.stdout)
        assert result.returncode == 1, result.stderr
        assert envelope["error"] == "Unknown command: nosuch", envelope

    @pytest.mark.parametrize(
        "argv",
        [["-e", "/firmware.list", "--json"], ["-e", "/firmware.list.json"]],
        ids=["flag after the command", "suffix"],
    )
    def test_a_command_asking_for_json_keeps_stdout_for_the_envelope(self, tmp_path, argv):
        """A command that asks for JSON itself makes a JSON one-shot as --json before -e does: the prototype note goes to stderr."""
        # Act
        result = _run(*argv, cfg_dir=str(tmp_path))

        # Assert
        assert len(_envelopes(result.stdout)) == 1, result.stdout
        assert "is a prototype" in result.stderr, result.stderr

    def test_a_one_shot_with_no_config_answers_in_json(self, tmp_path):
        """With no config anywhere, -e still honors --json: the command's envelope alone on stdout."""
        # Act
        result = _termapy("--json", "-e", "/print hi", cfg_dir=str(tmp_path))

        # Assert
        [envelope] = _envelopes(result.stdout)
        assert (result.returncode, envelope["value"]) == (0, "hi"), result.stderr

    @pytest.mark.rule("list-one-format")
    def test_a_chip_fact_for_every_port_is_an_empty_list_when_there_are_none(
        self, tmp_path, monkeypatch
    ):
        """/port.chip.<field> * with no port to list answers count 0 and {}, as every empty list does, not a sentence."""
        # Arrange -- a port list that allows none of the machine's
        monkeypatch.setenv("TERMAPY_ALLOWED_PORTS", "NOSUCHPORT")

        # Act
        result = _run("--json", "-e", "/port.chip.driver *", cfg_dir=str(tmp_path))

        # Assert
        [envelope] = _envelopes(result.stdout)
        actual = (envelope["value"], envelope["data"], envelope["output_lines"])
        assert actual == (0, {}, []), result.stderr
