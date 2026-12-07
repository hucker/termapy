"""TERMAPY_WITHHOLD: the operator takes capabilities from a frontend at launch (decision 2026-12-07).

The variable lists capability names; every row loses them, so a ``--web``
session can drive the device and run what is there without changing a
file (``edit_files``) or the device (``device_writes``).  It only takes
away, a name it does not know refuses the start, and the two capabilities
it was made for are declared where files and the device change.

Most tests here give a host the row the variable would make
(``capabilities.withhold``), which is the function the rows use; the two
that show the variable itself reaching the row run a fresh interpreter, as
the other launch-time gates' tests do (tests/test_env_var_gates.py).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import fields

import pytest
from person_capabilities import person_capabilities

from termapy import env_flags
from termapy.cli import CLITerminal
from termapy.defaults import default_cfg
from termapy.plugins import PluginContext
from termapy.plugins.capabilities import (
    BASE_ENVIRONMENTS,
    ROW_CAPABILITIES,
    CapabilitySet,
    MissingCapability,
    refusal_text,
    withhold,
)


def _cli(tmp_path, *withheld: str, port: str = "DEMO") -> CLITerminal:
    """A CLI on a config of its own, with ``withheld`` taken from its row as TERMAPY_WITHHOLD would."""
    serial = default_cfg()["serial"]
    assert isinstance(serial, dict), "DEFAULT_CFG['serial'] is a dict"
    cfg = {**default_cfg(), "serial": {**serial, "port": port}}
    path = tmp_path / "rig" / "rig.cfg"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(cfg), encoding="utf-8")
    cli = CLITerminal(cfg, str(path), no_color=True, term_width=120)
    cli.repl.global_root = tmp_path  # keep the checkout's plugin/ out of the boot
    cli.repl.ctx.capabilities = withhold(cli.repl.ctx.capabilities, withheld)
    cli.repl.ctx.sync_capabilities()
    return cli


@pytest.mark.rule("withhold-only-narrows")
class TestTheList:
    """The variable is a list of capability names; one that is not a row's to lose stops termapy."""

    def test_names_split_on_commas_and_spaces_and_fold_case(self):
        """Commas, spaces and case are forgiven, and a repeated name counts once."""
        # Act
        actual = env_flags._read_names(
            "TERMAPY_X", environ={"TERMAPY_X": " Edit_Files, device_writes  edit_files"}
        )

        # Assert
        assert actual == ("edit_files", "device_writes")

    @pytest.mark.parametrize("environ", [{}, {"TERMAPY_X": ""}, {"TERMAPY_X": " , "}])
    def test_unset_or_blank_withholds_nothing(self, environ):
        """No names, no change: the rows are as they would be without the variable."""
        assert env_flags._read_names("TERMAPY_X", environ=environ) == ()

    def test_a_name_it_does_not_know_is_a_startup_error(self):
        """A typo would leave the capability granted while the operator thinks it gone, so it stops the start."""
        # Act
        actual = env_flags.withhold_error(("edit_files", "edit_file"))

        # Assert
        expected = f"TERMAPY_WITHHOLD: unknown capability edit_file (one of: {', '.join(ROW_CAPABILITIES)})"
        assert actual == expected

    @pytest.mark.parametrize(
        "name", ["config_loaded", "serial_connected", "block_until", "dispatch"]
    )
    def test_session_state_and_the_baseline_are_not_a_rows_to_lose(self, name):
        """What a session reaches (a config, a port, a script's thread) and the baseline are not limits of a row."""
        assert env_flags.withhold_error((name,)) is not None, f"{name} is refused"

    def test_the_capabilities_it_was_made_for_pass(self):
        """edit_files, device_writes and the MCP limits are names the variable may hold."""
        assert env_flags.withhold_error(("edit_files", "device_writes", "manage_files")) is None


@pytest.mark.rule("withhold-only-narrows")
class TestOnlyNarrows:
    """A row loses exactly the names listed and gains nothing, whatever the list says."""

    @pytest.mark.parametrize("frontend", sorted(BASE_ENVIRONMENTS))
    def test_a_row_loses_exactly_the_names(self, frontend):
        """Withholding two capabilities turns those two off and leaves every other field as the row had it."""
        # Arrange
        row = BASE_ENVIRONMENTS[frontend]
        names = ("edit_files", "device_writes")

        # Act
        narrowed = withhold(row, names)

        # Assert
        changed = {
            spec.name
            for spec in fields(CapabilitySet)
            if getattr(narrowed, spec.name) != getattr(row, spec.name)
        }
        assert {name: getattr(narrowed, name) for name in names} == dict.fromkeys(names, False)
        assert changed <= set(names), "only the listed fields change"

    @pytest.mark.parametrize("frontend", sorted(BASE_ENVIRONMENTS))
    def test_no_list_grants_anything(self, frontend):
        """Every name a row decides at once, and names it does not know, never turn a field on."""
        # Arrange
        row = BASE_ENVIRONMENTS[frontend]

        # Act
        narrowed = withhold(row, (*ROW_CAPABILITIES, "not_a_capability", "config_loaded"))

        # Assert
        gained = [
            spec.name
            for spec in fields(CapabilitySet)
            if getattr(narrowed, spec.name) and not getattr(row, spec.name)
        ]
        assert gained == [], "a list only takes away"
        assert narrowed.manage_files is False, "MCP's limits stay limits"

    @pytest.mark.parametrize("frontend", sorted(BASE_ENVIRONMENTS))
    def test_every_row_may_change_files_and_the_device_until_withheld(self, frontend):
        """Without the variable no frontend loses anything it had: both new capabilities are every row's."""
        row = BASE_ENVIRONMENTS[frontend]
        for name in ("edit_files", "device_writes"):
            assert getattr(row, name) or name in env_flags.WITHHELD, f"{frontend} grants {name}"


# The commands that write a file a person authors: a config, a script, a
# protocol, a device or symbols file, device code, termapy's own settings.
_AUTHORING = [
    "cfg.new",
    "cfg.save",
    "cfg.edit",
    "cfg.icon",
    "cfg.icon.remove",
    "board.new",
    "board.firmware",
    "board.update",
    "firmware.copy",
    "firmware.edit",
    "dev.import",
    "dev.use",
    "sym.import",
    "profile.save",
    "demo",
    "demo.force",
    "app.state.edit",
    "app.config.edit",
    "run.record",
    "run.edit",
    "proto.edit",
    "plugin.edit",
    "proto.viz.edit",
    "edit",
    "edit.run",
    "edit.cfg",
]


@pytest.mark.rule("authored-writes-need-edit-files")
class TestAuthoredWrites:
    """Writing what a person authors needs edit_files: declared on the commands, checked on every write."""

    def test_the_authoring_commands_declare_it(self, tmp_path):
        """Each command that writes a config, a script, a device file or device code needs edit_files."""
        # Arrange
        cli = _cli(tmp_path)

        # Act
        undeclared = [name for name in _AUTHORING if not cli.repl.commands[name].needs.edit_files]

        # Assert
        assert undeclared == []

    def test_the_gate_refuses_one_before_it_runs(self, tmp_path):
        """Without edit_files /cfg.save fails at the gate, and the file keeps what it had."""
        # Arrange
        cli = _cli(tmp_path, "edit_files")
        before = (tmp_path / "rig" / "rig.cfg").read_text(encoding="utf-8")

        # Act
        result = cli.repl.dispatch_full("/cfg.save")

        # Assert
        assert result.success is False
        assert result.error == refusal_text("cfg.save", ["edit_files"], "/")
        assert (tmp_path / "rig" / "rig.cfg").read_text(encoding="utf-8") == before

    def test_output_needs_nothing(self, tmp_path):
        """Captures, screenshots and logs are what using a session makes: no capture command needs edit_files."""
        # Arrange
        cli = _cli(tmp_path)

        # Act
        declared = sorted(
            name
            for name, plugin in cli.repl.commands.items()
            if name.split(".")[0] in ("cap", "ss", "log") and plugin.needs.edit_files
        )

        # Assert
        assert declared == []

    @pytest.mark.parametrize(
        ("relative", "refused"),
        [
            ("rig/run/boot.run", True),
            ("rig/proto/check.pro", True),
            ("rig/dev/uart.device.json", True),
            ("rig/firmware/main.c", True),
            ("rig/proto/test/check.json", False),
            ("rig/cap/out.txt", False),
            ("rig/ss/shot.txt", False),
            ("rig/cap/copy.cfg", True),
            ("lib/part.device.json", True),
            ("rig/notes.txt", False),
        ],
    )
    def test_the_write_guard_knows_an_authored_file(self, tmp_path, relative, refused):
        """guard_file_write refuses a config and a file in an authored folder, never termapy's output, without edit_files."""
        # Arrange -- the config at tmp_path/rig/rig.cfg, so tmp_path is its root
        config_path = tmp_path / "rig" / "rig.cfg"
        config_path.parent.mkdir()
        fs = PluginContext(
            config_path=str(config_path),
            capabilities=withhold(person_capabilities(), ["edit_files"]),
        ).fs

        # Act
        try:
            fs.guard_file_write(tmp_path / relative)
            actual = False
        except MissingCapability:
            actual = True

        # Assert
        assert actual == refused

    def test_with_edit_files_the_guard_lets_a_script_be_written(self, tmp_path):
        """The same run/ write passes when the session has edit_files: the check is the capability."""
        # Arrange
        config_path = tmp_path / "rig" / "rig.cfg"
        config_path.parent.mkdir()
        fs = PluginContext(config_path=str(config_path), capabilities=person_capabilities()).fs

        # Act, Assert -- no raise
        fs.guard_file_write(tmp_path / "rig" / "run" / "boot.run")

    def test_nothing_is_asked_about_when_nothing_can_be_kept(self, tmp_path):
        """A changed setting is not offered for saving when saving is withheld; with edit_files it is."""
        # Arrange
        withheld = _cli(tmp_path / "a", "edit_files")
        granted = _cli(tmp_path / "b")
        for cli in (withheld, granted):
            assert cli.repl.dispatch_full("/term.timestamps on").success

        # Act
        actual = (len(withheld.changes_to_keep()), len(granted.changes_to_keep()))

        # Assert
        assert actual == (0, 1), "(withheld, granted): the timestamps change"
        assert withheld.session_changes(), "the session still differs from the file"


# The commands that change the device: its memory, and a file put on it.
_DEVICE_WRITES = [
    "mem.write",
    "mem.or",
    "mem.and",
    "mem.xor",
    "mem.clear",
    "mem.not",
    "xfer.xmodem.send",
    "xfer.ymodem.send",
    "xfer.zmodem.send",
]


def _await_tx(cli: CLITerminal) -> int:
    """Poll the engine's TX count until a byte has gone out or 5 s pass; return the last seen."""
    deadline = time.monotonic() + 5.0
    actual = cli.engine.byte_counts()[0]
    while actual == 0 and time.monotonic() < deadline:
        time.sleep(0.02)
        actual = cli.engine.byte_counts()[0]
    return actual


@pytest.mark.rule("device-writes-declared")
class TestDeviceWrites:
    """Changing the device needs device_writes: memory writes, sends, and what its profile calls destructive."""

    def test_the_commands_that_change_the_device_declare_it(self, tmp_path):
        """Every memory write and every file send needs device_writes; a memory read does not."""
        # Arrange
        cli = _cli(tmp_path)

        # Act
        undeclared = [
            name for name in _DEVICE_WRITES if not cli.repl.commands[name].needs.device_writes
        ]
        reads = [
            name for name in ("mem.read", "mem.dump") if cli.repl.commands[name].needs.device_writes
        ]

        # Assert
        assert undeclared == []
        assert reads == [], "reading the device is using it"

    @pytest.mark.sw_loopback
    @pytest.mark.parametrize(
        ("line", "withheld", "sent"),
        [
            ("erase", True, False),
            ("mystery", True, False),
            ("status", True, True),
            ("unknown to the profile", True, True),
            ("erase", False, True),
        ],
        ids=["destructive", "unknown-tier", "readonly", "not-in-profile", "granted"],
    )
    def test_a_destructive_profile_command_never_reaches_the_wire(
        self, tmp_path, line, withheld, sent
    ):
        """Without device_writes a line the profile marks destructive, or with a tier it does not know, writes nothing."""
        # Arrange -- loop://, a profile with one command of each kind
        cli = _cli(tmp_path, *(["device_writes"] if withheld else []), port="loop://")
        assert cli._connect() is True, "loop:// opens"
        try:
            cli.repl.ctx.ns("active_profile").update(
                {
                    "commands": {
                        "erase": {"safety": "destructive"},
                        "mystery": {"safety": "explosive"},
                        "status": {"safety": "readonly"},
                    }
                }
            )

            # Act
            result = cli.repl.dispatch_full(line)
            actual_tx = _await_tx(cli) if sent else cli.engine.byte_counts()[0]
        finally:
            cli._disconnect()

        # Assert
        assert result.success is sent, result.error
        assert (actual_tx > 0) is sent, f"bytes on the wire: {actual_tx}"
        if not sent:
            assert "device_writes" in result.error, "the refusal names the capability"


@pytest.mark.slow  # fresh interpreters: the variable is read at import
class TestTheVariableAtLaunch:
    """TERMAPY_WITHHOLD set in the shell reaches the row, and a bad name stops termapy before it starts."""

    @staticmethod
    def _environ(value: str) -> dict[str, str]:
        """This process's environment with TERMAPY_WITHHOLD set to ``value``."""
        environ = {k: v for k, v in os.environ.items() if k != env_flags.WITHHOLD_VARIABLE}
        environ[env_flags.WITHHOLD_VARIABLE] = value
        return environ

    @pytest.mark.rule("withhold-only-narrows")
    def test_a_withheld_capability_is_refused_naming_the_variable(self, tmp_path):
        """With TERMAPY_WITHHOLD=edit_files a CLI's /cfg.save is refused, and the refusal names the variable."""
        # Arrange
        cfg_path = tmp_path / "c" / "c.cfg"
        cfg_path.parent.mkdir()
        cfg_path.write_text(json.dumps(default_cfg()), encoding="utf-8")
        probe = (
            "from termapy.cli import CLITerminal\n"
            "from termapy.defaults import default_cfg\n"
            f"cli = CLITerminal(default_cfg(), {str(cfg_path)!r}, no_color=True)\n"
            "result = cli.repl.dispatch_full('/cfg.save')\n"
            "print('SUCCESS', result.success)\n"
            "print('ERROR', result.error)\n"
        )

        # Act
        result = subprocess.run(
            [sys.executable, "-c", probe],
            env=self._environ("edit_files"),
            capture_output=True,
            text=True,
            timeout=60,
        )

        # Assert
        assert result.returncode == 0, result.stderr
        assert "SUCCESS False" in result.stdout, result.stdout
        assert "withheld by TERMAPY_WITHHOLD" in result.stdout, result.stdout

    @pytest.mark.rule("withhold-only-narrows")
    def test_a_name_it_does_not_know_stops_termapy(self):
        """TERMAPY_WITHHOLD=edit_file makes termapy --ports exit 1 naming the name, with no traceback."""
        # Act
        result = subprocess.run(
            [sys.executable, "-m", "termapy", "--ports"],
            env=self._environ("edit_file"),
            capture_output=True,
            text=True,
            timeout=60,
        )

        # Assert
        assert result.returncode == 1, result.stderr
        assert "termapy: TERMAPY_WITHHOLD: unknown capability edit_file" in result.stderr
        assert "Traceback" not in result.stderr, "a message, never a stack trace"
