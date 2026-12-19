"""Scratch configs: ``termapy PORT [SETTING ...]`` opens the port's own config, made at first use and kept.

``config.scratch_config`` is the config (one per port, ``scratch-<port>``),
``cli_flags.run_scratch`` decides that a positional is a port, and
``entry._resolve_port_positional`` hands it the positionals no config
claims.  The in-process tests point the config folder at ``tmp_path``
through ``TERMAPY_CFG_DIR`` and hand a port list in through ``source=``;
the subprocess tests at the end drive ``main()`` the way a user types it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from typing import NoReturn

import pytest

from termapy.cli import CLITerminal
from termapy.cli_flags import run_scratch
from termapy.config import (
    STARTER_BUTTONS,
    STARTER_BUTTONS_SIDE,
    scratch_config,
    scratch_config_path,
)
from termapy.defaults import DEFAULT_CFG, default_cfg
from termapy.port_control import ChipFacts


class _UsageError(Exception):
    """What the test's ``usage_error`` raises instead of exiting 2."""


def _usage_error(message: str) -> NoReturn:
    """Stand in for ``parser.error``: raise, so the test sees the message."""
    raise _UsageError(message)


def _fleet(*ports: tuple[str, str]) -> list[ChipFacts]:
    """A port list of ``(device, serial number)`` pairs."""
    return [ChipFacts(device=device, serial_number=serial) for device, serial in ports]


@pytest.fixture
def cfg_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The config folder for one test: scratch configs land here, as --cfg-dir would put them."""
    monkeypatch.setenv("TERMAPY_CFG_DIR", str(tmp_path))
    return tmp_path


def _saved(path: Path) -> dict:
    """The config file as written."""
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.rule("scratch-config-port-is-name")
class TestScratchConfigPath:
    """A scratch config is named ``scratch-`` and the port's short name, with what a file name cannot hold made a dash."""

    @pytest.mark.parametrize(
        ("port", "system", "expected"),
        [
            ("COM3", "win32", "scratch-COM3"),
            ("com3", "win32", "scratch-COM3"),
            ("socket://localhost:7000", "linux", "scratch-socket-localhost-7000"),
            ("/dev/ttyUSB0", "linux", "scratch-ttyUSB0"),
            ("ttyUSB0", "linux", "scratch-ttyUSB0"),
            ("/dev/cu.usbserial-A10K", "darwin", "scratch-usbserial-A10K"),
            ("/dev/tty.usbserial-A10K", "darwin", "scratch-tty.usbserial-A10K"),
            ("/dev/serial/by-id/usb-FTDI-x", "linux", "scratch-dev-serial-by-id-usb-FTDI-x"),
            ("58E6C5716A840000", "win32", "scratch-58E6C5716A840000"),
        ],
    )
    def test_the_name_follows_the_port(self, cfg_root, port, system, expected):
        """Every spelling of a port, typed or listed, names the one config; a link or a URL keeps its path."""
        # Act
        actual = scratch_config_path(port, system=system)

        # Assert
        assert actual == cfg_root / expected / f"{expected}.cfg"


@pytest.mark.rule("scratch-config-port-is-name")
class TestScratchConfigsStayOut:
    """A scratch config is reached by typing its port, never by a bare start."""

    def test_a_bare_start_never_counts_a_scratch_config(self, cfg_root):
        """One scratch config is no config to auto-load; beside one real config, that config still auto-loads."""
        from termapy.config import create_config, new_config
        from termapy.config_resolve import find_config

        # Arrange
        scratch_config("COM3", "")
        scratch_config("COM4", "")

        # Act
        alone = find_config()
        real = create_config(cfg_root / "bench" / "bench.cfg", new_config("bench"))
        beside = find_config()

        # Assert
        assert alone == (None, False), "two scratch configs: neither an auto-load nor a picker"
        assert beside == (str(real), False), "the one real config auto-loads as if alone"


def _old_scratch(root: Path, port: str, *, baud: int = 9600) -> Path:
    """A port's config as termapy left it before 2026-12-17: ``quick-<port>``, titled so, with a log and a history."""
    from termapy.config import create_config, new_config

    name = f"quick-{port}"
    path = create_config(root / name / f"{name}.cfg", new_config(name, port=port, baud=baud))
    path.with_suffix(".log").write_text("old log\n", encoding="utf-8")
    path.with_suffix(".history").write_text("/app.ver\n", encoding="utf-8")
    return path


@pytest.mark.rule("scratch-migration-once")
class TestQuickConfigsBecomeScratch:
    """``config.migrate_quick_configs``: a ``quick-`` config from before 2026-12-17 takes its scratch name once."""

    def test_every_quick_config_moves_with_its_log_and_history_once(self, cfg_root):
        """Two old configs move in one sweep, sidecars and title with them; a second sweep finds nothing to do."""
        from termapy.config import migrate_quick_configs

        # Arrange
        _old_scratch(cfg_root, "COM3")
        _old_scratch(cfg_root, "COM4")

        # Act
        first = migrate_quick_configs()
        second = migrate_quick_configs()

        # Assert
        moved = cfg_root / "scratch-COM3" / "scratch-COM3.cfg"
        expected = ["Renamed quick-COM3 to scratch-COM3", "Renamed quick-COM4 to scratch-COM4"]
        assert first == expected
        assert second == [], "nothing is left to move"
        assert sorted(path.name for path in cfg_root.iterdir()) == ["scratch-COM3", "scratch-COM4"]
        assert moved.with_suffix(".log").read_text(encoding="utf-8") == "old log\n", "the log moved"
        assert moved.with_suffix(".history").read_text(encoding="utf-8") == "/app.ver\n", (
            "the history moved"
        )
        assert _saved(moved)["title"] == "Scratch Config for COM3", (
            "a title that was the old name becomes the scratch title"
        )

    def test_a_taken_name_leaves_the_old_config(self, cfg_root):
        """With scratch-COM3 already there, quick-COM3 stays as it is and the line says why: nothing is overwritten."""
        from termapy.config import create_config, migrate_quick_configs, new_config

        # Arrange
        old = _old_scratch(cfg_root, "COM3", baud=9600)
        taken = create_config(
            cfg_root / "scratch-COM3" / "scratch-COM3.cfg",
            new_config("scratch-COM3", port="COM3", baud=115200),
        )

        # Act
        lines = migrate_quick_configs()

        # Assert
        assert lines == ["Left quick-COM3 as it is: scratch-COM3 already exists"]
        assert _saved(old)["serial"]["baud_rate"] == 9600, "the old config is untouched"
        assert _saved(taken)["serial"]["baud_rate"] == 115200, "the new one is not overwritten"

    def test_a_port_whose_old_config_is_on_disk_opens_it_renamed(self, cfg_root):
        """Opening COM3 with only quick-COM3 on disk opens it as scratch-COM3, its settings kept."""
        # Arrange
        _old_scratch(cfg_root, "COM3", baud=9600)

        # Act
        path, verb = scratch_config("COM3", "")

        # Assert
        assert (path, verb) == (cfg_root / "scratch-COM3" / "scratch-COM3.cfg", "Using")
        assert _saved(path)["serial"]["baud_rate"] == 9600, "the old settings came along"
        assert not (cfg_root / "quick-COM3").exists(), "nothing is left under the old name"


class TestScratchConfig:
    """``config.scratch_config``: created once, laid over by later settings, left alone without them."""

    def test_the_first_open_creates_it_connecting_on_load(self, cfg_root):
        """A new port's config has the settings typed after it and opens the port when it loads."""
        # Act
        path, verb = scratch_config("COM3", "9600 E71")

        # Assert
        serial_cfg = _saved(path)["serial"]
        assert verb == "Created"
        assert path == cfg_root / "scratch-COM3" / "scratch-COM3.cfg"
        assert (serial_cfg["port"], serial_cfg["baud_rate"]) == ("COM3", 9600)
        assert (serial_cfg["parity"], serial_cfg["byte_size"]) == ("E", 7)
        assert _saved(path)["auto_connect"] is True, "typing a port asks to connect to it"

    @pytest.mark.sw_loopback
    @pytest.mark.rule("scratch-config-port-is-name")
    def test_the_first_open_titles_it_for_its_port(self, cfg_root):
        """A new scratch config's title says what it is and which port, so a listing's TITLE column shows it."""
        # Act
        com3, _ = scratch_config("COM3", "")
        loop, _ = scratch_config("loop://", "")

        # Assert
        actual = (_saved(com3)["title"], _saved(loop)["title"])
        assert actual == ("Scratch Config for COM3", "Scratch Config for loop://")

    def test_the_first_open_turns_on_the_starter_buttons_in_a_column(self, cfg_root):
        """A new port's config shows EOL, Echo and Color beside the output; Baud stays off, Info on."""
        # Act
        path, _ = scratch_config("COM3", "")

        # Assert
        saved = _saved(path)
        enabled = [button["name"] for button in saved["custom_buttons"] if button["enabled"]]
        assert enabled == ["Info", "EOL {value}", "Echo {value}", "Color {value}"], (
            "the starter buttons join Info, in the defaults' order"
        )
        assert saved["custom_buttons_side"] == STARTER_BUTTONS_SIDE == "right", (
            "a column, not the bar"
        )

    def test_a_scratch_config_is_a_terminal(self, cfg_root):
        """The first open leaves the Proto button off: protocol testing waits until asked for."""
        # Act
        path, _ = scratch_config("COM3", "")

        # Assert
        assert _saved(path)["proto_enabled"] is False, "a session shows a terminal"

    def test_every_starter_button_is_a_default_button(self):
        """Each command STARTER_BUTTONS names is a shipped button, so a rename cannot turn on nothing."""
        commands = {button["command"] for button in DEFAULT_CFG["custom_buttons"]}
        assert set(STARTER_BUTTONS) <= commands, f"not shipped: {set(STARTER_BUTTONS) - commands}"

    def test_a_second_open_without_settings_changes_nothing(self, cfg_root):
        """Twice in a row: the second open is 'Using' and the file stays byte for byte as it was."""
        # Arrange
        path, _ = scratch_config("COM3", "9600")
        before = path.read_bytes()

        # Act
        again, verb = scratch_config("COM3", "")

        # Assert
        assert (again, verb) == (path, "Using")
        assert path.read_bytes() == before, "an open with no settings must not rewrite the config"

    @pytest.mark.rule("oneshot-status-names-writes")
    def test_a_setting_the_config_already_holds_changes_nothing(self, cfg_root):
        """COM3 9600 twice: the second open is 'Using' and the file stays byte for byte as it was."""
        # Arrange
        path, _ = scratch_config("COM3", "9600")
        before = path.read_bytes()

        # Act
        again, verb = scratch_config("COM3", "9600")

        # Assert
        assert (again, verb) == (path, "Using")
        assert path.read_bytes() == before, "a setting already saved must not rewrite the config"

    @pytest.mark.rule("oneshot-status-names-writes")
    def test_settings_typed_another_way_change_nothing(self, cfg_root):
        """9600 8N1 crlf, then 8N1 CRLF 9600: the same values in another order and case are a reuse."""
        # Arrange
        path, _ = scratch_config("COM3", "9600 8N1 crlf")
        before = path.read_bytes()

        # Act
        _, verb = scratch_config("COM3", "8N1 CRLF 9600")

        # Assert
        assert verb == "Using" and path.read_bytes() == before, "the same settings are no change"

    @pytest.mark.rule("oneshot-status-names-writes")
    def test_one_changed_setting_is_an_update(self, cfg_root):
        """9600 crlf, then 9600 lf: the line ending differs, so the open says 'Updated' and saves it."""
        # Arrange
        path, _ = scratch_config("COM3", "9600 crlf")

        # Act
        _, verb = scratch_config("COM3", "9600 lf")

        # Assert
        assert (verb, _saved(path)["eol"]) == ("Updated", "\n")

    @pytest.mark.rule("scratch-config-port-is-name")
    def test_a_reopen_puts_the_port_back(self, cfg_root):
        """A scratch config whose file names another port (a saved title-bar pick) opens on its own port again."""
        # Arrange
        path, _ = scratch_config("COM3", "9600")
        drifted = _saved(path)
        drifted["serial"]["port"] = "COM4"
        path.write_text(json.dumps(drifted), encoding="utf-8")

        # Act
        _, verb = scratch_config("COM3", "")

        # Assert
        assert verb == "Updated", "the file was put right"
        assert _saved(path)["serial"]["port"] == "COM3", "termapy COM3 opens COM3"
        assert _saved(path)["serial"]["baud_rate"] == 9600, "the other settings stay"

    @pytest.mark.rule("scratch-config-port-is-name")
    def test_a_templated_port_is_left_as_written(self, cfg_root):
        """A $(env.X) in the port is the user's own edit, so a reopen neither expands nor replaces it."""
        # Arrange
        path, _ = scratch_config("COM3", "")
        edited = _saved(path)
        edited["serial"]["port"] = "$(env.BENCH_PORT|COM3)"
        path.write_text(json.dumps(edited), encoding="utf-8")
        before = path.read_bytes()

        # Act
        _, verb = scratch_config("COM3", "")

        # Assert
        assert verb == "Using" and path.read_bytes() == before, "the template is kept as written"

    @pytest.mark.rule("config-created-once")
    def test_later_settings_are_laid_over_and_kept(self, cfg_root):
        """A new baud replaces the saved one; the frame given the first time stays."""
        # Arrange
        scratch_config("COM3", "9600 E71")

        # Act
        path, verb = scratch_config("COM3", "19200")

        # Assert
        serial_cfg = _saved(path)["serial"]
        assert verb == "Updated"
        assert serial_cfg["baud_rate"] == 19200, (
            "the new rate is what the port opens with next time"
        )
        assert serial_cfg["parity"] == "E", "a setting not typed again is kept"

    def test_two_ports_share_nothing(self, cfg_root):
        """Two ports in one session folder: two configs, so two termapys on two ports never share a file."""
        # Act
        first, _ = scratch_config("COM3", "9600")
        second, _ = scratch_config("COM5", "115200")

        # Assert
        assert first.parent != second.parent, "each port has its own folder"
        assert (_saved(first)["serial"]["baud_rate"], _saved(second)["serial"]["baud_rate"]) == (
            9600,
            115200,
        )

    def test_many_opens_stay_one_config(self, cfg_root):
        """A sustained run of opens with changing settings leaves one folder holding one config."""
        # Act
        for index in range(30):
            scratch_config("COM3", "9600" if index % 2 else "115200")

        # Assert
        folders = sorted(child.name for child in cfg_root.iterdir())
        assert folders == ["scratch-COM3"], "every open reuses the port's one config"
        assert len(list((cfg_root / "scratch-COM3").glob("*.cfg"))) == 1

    def test_an_update_keeps_an_env_template_unexpanded(self, cfg_root):
        """Settings laid over a config that names $(env.X) save the template, never its value."""
        # Arrange -- the user put a template in the file by hand
        path, _ = scratch_config("COM3", "")
        data = _saved(path)
        data["title"] = "$(env.TERMAPY_SCRATCH_TEST_TITLE)"
        path.write_text(json.dumps(data), encoding="utf-8")

        # Act
        scratch_config("COM3", "9600")

        # Assert
        assert _saved(path)["title"] == "$(env.TERMAPY_SCRATCH_TEST_TITLE)", (
            "saving must not bake an expanded value into the file"
        )

    def test_a_word_that_is_no_setting_is_refused(self, cfg_root):
        """An unknown word names itself and the settings there are, and writes nothing."""
        # Act
        with pytest.raises(ValueError, match="Unknown setting: fast") as raised:
            scratch_config("COM3", "fast")

        # Assert
        assert "cr|lf|crlf" in str(raised.value), "the refusal lists what a setting can be"
        assert not scratch_config_path("COM3").exists(), "a refused open creates no config"

    def test_a_nonstandard_baud_needs_custom(self, cfg_root):
        """A rate off the standard list is refused unless custom=true asks for it, as /port.connect does."""
        # Act
        with pytest.raises(ValueError, match="9460"):
            scratch_config("COM3", "9460")
        path, _ = scratch_config("COM3", "9460 custom=true")

        # Assert
        serial_cfg = _saved(path)["serial"]
        assert (serial_cfg["baud_rate"], serial_cfg["custom_baud"]) == (9460, True)


class TestRunScratch:
    """``cli_flags.run_scratch``: which positional is a port, and how the config names it."""

    def test_a_present_port_opens_its_config(self, cfg_root):
        """A device name the system lists opens scratch-<device>."""
        # Act
        path = run_scratch(
            "COM3", ["9600"], usage_error=_usage_error, source=lambda: _fleet(("COM3", "A1"))
        )

        # Assert
        assert path == cfg_root / "scratch-COM3" / "scratch-COM3.cfg"
        assert _saved(path)["serial"]["port"] == "COM3"

    @pytest.mark.skipif(sys.platform != "win32", reason="Windows device names ignore case")
    def test_a_device_name_takes_the_systems_spelling(self, cfg_root):
        """com3 on Windows is the COM3 the system lists, so both spellings open one config."""
        # Act
        path = run_scratch(
            "com3", [], usage_error=_usage_error, source=lambda: _fleet(("COM3", "A1"))
        )

        # Assert
        assert path.name == "scratch-COM3.cfg"
        assert _saved(path)["serial"]["port"] == "COM3", "the config names the port as listed"

    def test_a_serial_number_opens_a_config_named_for_it(self, cfg_root):
        """A USB serial number is a port, and its config is named for it, so it follows the board between COM numbers."""
        # Act
        path = run_scratch(
            "58E6C5716A840000",
            ["115200"],
            usage_error=_usage_error,
            source=lambda: _fleet(("COM9", "58E6C5716A840000")),
        )

        # Assert
        assert path.name == "scratch-58E6C5716A840000.cfg"
        assert _saved(path)["serial"]["port"] == "58E6C5716A840000", (
            "the config connects by serial number, wherever the board enumerates"
        )

    def test_a_url_is_a_port_without_opening_it(self, cfg_root):
        """A pyserial URL counts as a port whatever is listed; nothing is opened to decide."""
        # Act
        path = run_scratch("socket://localhost:7000", [], usage_error=_usage_error, source=list)

        # Assert
        assert path.name == "scratch-socket-localhost-7000.cfg"

    def test_an_unplugged_port_opens_the_config_it_had(self, cfg_root):
        """A port no longer listed still opens when a scratch session made its config before."""
        # Arrange
        made = run_scratch(
            "COM7", ["9600"], usage_error=_usage_error, source=lambda: _fleet(("COM7", ""))
        )

        # Act
        path = run_scratch("COM7", [], usage_error=_usage_error, source=list)

        # Assert
        assert path == made, "the adapter's config opens and waits for it, as a project config does"

    def test_an_unknown_name_exits_naming_what_it_meant(self, cfg_root, capsys):
        """No config, no port, no scratch config: exit 1 with the did-you-mean over configs and ports."""
        # Act
        with pytest.raises(SystemExit) as raised:
            run_scratch("COM33", [], usage_error=_usage_error, source=lambda: _fleet(("COM3", "")))

        # Assert
        assert raised.value.code == 1
        assert "Unknown config or port: COM33 -- did you mean COM3?" in capsys.readouterr().err
        assert list(cfg_root.iterdir()) == [], "an unknown name creates nothing"

    def test_a_bad_setting_is_a_usage_error(self, cfg_root):
        """A word that is no setting goes to usage_error, which exits 2 in main()."""
        # Act / Assert
        with pytest.raises(_UsageError, match="Unknown setting: fast"):
            run_scratch(
                "COM3", ["fast"], usage_error=_usage_error, source=lambda: _fleet(("COM3", ""))
            )


@pytest.fixture
def no_config(cfg_root: Path):
    """A CLI host with no config loaded, scratch configs landing in ``cfg_root``; disconnected at the end."""
    terminal = CLITerminal(default_cfg(), "", no_color=True)
    terminal.repl.global_root = cfg_root  # keep the checkout's plugin/ out of the boot
    yield terminal
    terminal.engine.disconnect()


@pytest.mark.rule("scratch-config-port-is-name")
class TestPortConnectWithNoConfig:
    """``/port.connect PORT`` with no config loaded opens the port's scratch config, in every frontend that may write one."""

    def test_a_named_port_opens_its_scratch_config_and_keeps_it(self, no_config, cfg_root):
        """The first connect makes scratch-DEMO with the settings typed; after an unload a second finds it, settings kept."""
        # Arrange
        expected = cfg_root / "scratch-DEMO" / "scratch-DEMO.cfg"

        # Act -- connect, back to no config, connect again without settings
        first = no_config.repl.dispatch("port.connect DEMO 9600")
        first_path = no_config.config_path
        no_config.unload_config()
        second = no_config.repl.dispatch("port.connect DEMO")

        # Assert
        assert first.success and second.success, (first.error, second.error)
        assert (first.value, second.value) == ("DEMO", "DEMO"), "the value is the port"
        assert (first_path, no_config.config_path) == (str(expected), str(expected))
        assert no_config.engine.is_connected, "the port is open"
        assert _saved(expected)["serial"]["baud_rate"] == 9600, "the setting is the config's"
        assert no_config.cfg["serial"]["baud_rate"] == 9600, "and the second open used it"
        assert list(cfg_root.glob("scratch-*")) == [expected.parent], "one config for the port"

    def test_a_name_no_port_answers_makes_no_config(self, no_config, cfg_root):
        """A port the machine does not list fails as before and leaves no scratch config behind."""
        # Act
        result = no_config.repl.dispatch("port.connect COM250")

        # Assert
        assert result.success is False, "the port did not open"
        assert no_config.config_path == "", "no config was loaded"
        assert list(cfg_root.glob("scratch-*")) == [], "a mistyped name makes no config"

    def test_without_edit_files_the_port_opens_with_no_config(self, no_config, cfg_root):
        """A session that may not write configs connects as before: no scratch config, none loaded."""
        # Arrange
        no_config.repl.ctx.capabilities = replace(no_config.repl.ctx.capabilities, edit_files=False)

        # Act
        result = no_config.repl.dispatch("port.connect DEMO")

        # Assert
        assert result.success, result.error
        assert no_config.engine.is_connected, "the port opened"
        assert no_config.config_path == "", "with no config"
        assert list(cfg_root.glob("scratch-*")) == [], "and none was written"


def _termapy(cwd: Path, *argv: str, env_extra: dict[str, str]) -> subprocess.CompletedProcess:
    """Run ``termapy <argv>`` through main() in ``cwd``, with no TERMAPY_CFG_DIR unless ``env_extra`` sets one."""
    env = {key: value for key, value in os.environ.items() if key != "TERMAPY_CFG_DIR"}
    env.update(env_extra)
    return subprocess.run(
        [
            sys.executable,
            "-c",
            f"import sys; sys.argv = ['termapy', *{list(argv)!r}]; "
            "from termapy.entry import main; main()",
        ],
        cwd=cwd,
        env=env,
        input="",
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.slow
class TestCommandLine:
    """``main()`` end to end, ``-e /app.ver`` standing in for the frontend as TestNewFlag's tests do.

    The one-shot loads the config and opens no port (``/app.ver`` needs none).
    """

    @pytest.mark.rule("scratch-config-port-is-name")
    def test_a_scratch_open_inside_a_project_joins_it(self, tmp_path):
        """A port typed inside a project makes its config beside the project's others, not in the user folder."""
        # Arrange -- a project folder, and a user folder the OS lookup lands in on every platform
        project = tmp_path / "project"
        (project / "termapy_cfg").mkdir(parents=True)
        home = tmp_path / "home"
        home.mkdir()
        user_folder = {"APPDATA": str(home), "XDG_CONFIG_HOME": str(home), "HOME": str(home)}

        # Act
        result = _termapy(
            project, "socket://localhost:7000", "9600", "-e", "/app.ver", env_extra=user_folder
        )

        # Assert
        made = [path.name for path in (project / "termapy_cfg").glob("*/*.cfg")]
        assert result.returncode == 0, result.stderr
        assert made == ["scratch-socket-localhost-7000.cfg"], "a scratch config is a config"
        assert list(home.rglob("scratch-*.cfg")) == [], "nothing lands in the user folder"

    def test_a_flag_may_sit_between_the_settings(self, tmp_path):
        """termapy PORT 9600 --quiet E71: the words on both sides of the flag are settings."""
        # Act
        result = _termapy(
            tmp_path,
            "socket://localhost:7000",
            "9600",
            "--quiet",
            "E71",
            "-e",
            "/app.ver",
            env_extra={"TERMAPY_CFG_DIR": str(tmp_path)},
        )

        # Assert
        serial_cfg = _saved(
            tmp_path / "scratch-socket-localhost-7000" / "scratch-socket-localhost-7000.cfg"
        )["serial"]
        assert result.returncode == 0, result.stderr
        assert (serial_cfg["baud_rate"], serial_cfg["parity"]) == (9600, "E")

    def test_settings_after_a_config_are_refused(self, tmp_path):
        """A config wins its name, and settings follow a port only: exit 2, the config untouched."""
        # Arrange
        _termapy(
            tmp_path,
            "--new",
            "dev",
            "COM9",
            "-e",
            "/app.ver",
            env_extra={"TERMAPY_CFG_DIR": str(tmp_path)},
        )
        cfg_path = tmp_path / "dev" / "dev.cfg"
        before = cfg_path.read_bytes()

        # Act
        result = _termapy(
            tmp_path, "dev", "9600", "-e", "/app.ver", env_extra={"TERMAPY_CFG_DIR": str(tmp_path)}
        )

        # Assert
        assert result.returncode == 2
        assert "settings follow a port, not a config: 9600" in result.stderr
        assert cfg_path.read_bytes() == before

    def test_mcp_never_opens_a_port_for_its_positional(self, tmp_path):
        """--mcp looks a name up among its project's configs only: a port positional makes no scratch config."""
        # Act
        result = _termapy(
            tmp_path,
            "--mcp",
            "socket://localhost:7000",
            env_extra={"TERMAPY_CFG_DIR": str(tmp_path)},
        )

        # Assert
        assert result.returncode != 0, "a name no config has stops the server, as before"
        assert "No config matching" in result.stderr, "the refusal is MCP's own"
        assert list(tmp_path.glob("scratch-*")) == [], "no scratch config is made under --mcp"

    @pytest.mark.sw_loopback
    def test_a_scratch_session_connects_with_its_settings(self, tmp_path):
        """termapy loop:// 9600 --cli -e: the one-shot runs on the port at the baud typed."""
        # Act
        result = _termapy(
            tmp_path,
            "loop://",
            "9600",
            "--cli",
            "-e",
            "/port.baud_rate",
            env_extra={"TERMAPY_CFG_DIR": str(tmp_path)},
        )

        # Assert
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "9600", "the session opened the port at the typed rate"
        assert "Created" in result.stderr, "the status line names the config it made"

    @pytest.mark.sw_loopback
    @pytest.mark.rule("scratch-migration-once")
    def test_a_mode_that_may_open_a_port_migrates_before_it_counts(self, tmp_path):
        """A bare start beside an old quick-COM250 renames it first, so the one real config still auto-loads."""
        from termapy.config import create_config, new_config

        # Arrange -- bench on loop:// (sw_loopback), so the one-shot connects anywhere
        create_config(tmp_path / "bench" / "bench.cfg", new_config("bench", port="loop://"))
        _old_scratch(tmp_path, "COM250")

        # Act
        result = _termapy(
            tmp_path, "-e", "/print $(CFG.FILE)", env_extra={"TERMAPY_CFG_DIR": str(tmp_path)}
        )

        # Assert
        assert result.returncode == 0, result.stderr
        assert Path(result.stdout.strip()).name == "bench.cfg", "the one real config auto-loaded"
        assert "termapy: Renamed quick-COM250 to scratch-COM250" in result.stderr
        assert (tmp_path / "scratch-COM250" / "scratch-COM250.cfg").is_file()

    @pytest.mark.rule("scratch-migration-once")
    def test_an_unplugged_port_finds_its_old_config(self, tmp_path):
        """termapy COM250 with no such port opens the config quick-COM250 was, renamed, its settings kept."""
        # Arrange
        _old_scratch(tmp_path, "COM250", baud=9600)

        # Act
        result = _termapy(
            tmp_path, "COM250", "-e", "/app.ver", env_extra={"TERMAPY_CFG_DIR": str(tmp_path)}
        )

        # Assert
        moved = tmp_path / "scratch-COM250" / "scratch-COM250.cfg"
        assert result.returncode == 0, result.stderr
        assert _saved(moved)["serial"]["baud_rate"] == 9600, "the old settings came along"
        assert not (tmp_path / "quick-COM250").exists(), "nothing is left under the old name"
