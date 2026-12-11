"""/cfg.load's answer says whether the config's port opened and why not, and an MCP client hears of a missing profile."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from termapy.cli import CLITerminal
from termapy.defaults import DEFAULT_CFG, default_cfg


def _config(root: Path, name: str, **settings: object) -> Path:
    """A config on disk, ``root/<name>/<name>.cfg``, port and keys as given."""
    port = str(settings.pop("port", "DEMO"))
    cfg = {**default_cfg(), "serial": {**DEFAULT_CFG["serial"], "port": port}, **settings}
    path = root / name / f"{name}.cfg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path


@pytest.fixture
def cli(tmp_path):
    """A CLI host on a config with no port to open, disconnected when the test ends."""
    start = _config(tmp_path, "start", port="", auto_connect=False)
    terminal = CLITerminal(json.loads(start.read_text(encoding="utf-8")), str(start), no_color=True)
    terminal.repl.global_root = tmp_path  # keep the checkout's plugin/ out of the boot
    yield terminal
    terminal.engine.disconnect()


@pytest.mark.rule("cfg-name-any-case")
class TestANameInAnyCase:
    """A config named in another case loads as the disk spells it."""

    def test_a_name_in_another_case_loads_the_config_cfg_list_marks_active(
        self, cli, tmp_path, monkeypatch
    ):
        """/cfg.load DEMO for demo/DEMO.cfg keeps the disk's path, so /cfg.list marks that row active."""
        # Arrange
        root = tmp_path / "cfgs"
        path = _config(root, "DEMO", port="", auto_connect=False)
        path.parent.rename(root / "demo")
        monkeypatch.setenv("TERMAPY_CFG_DIR", str(root))

        # Act
        loaded = cli.repl.dispatch("cfg.load DEMO")
        listed = cli.repl.dispatch("cfg.list")

        # Assert
        assert loaded.success, loaded.error
        actual = [(record["file"], record["active"]) for record in listed.data]
        assert actual == [("demo/DEMO.cfg", True)], (
            "the config this session loaded is the active one"
        )


@pytest.mark.rule("cfg-load-says-connected")
class TestTheAnswerSaysWhetherThePortOpened:
    """/cfg.load succeeds when the config loads, and its data says what became of the port."""

    def test_a_port_that_opens_is_connected(self, cli, tmp_path):
        """A config whose port opens answers connected, with no error."""
        # Arrange
        path = _config(tmp_path, "demo", port="DEMO", auto_connect=True)

        # Act
        result = cli.repl.dispatch(f"cfg.load {path}")

        # Assert
        assert result.success, result.error
        assert result.value == str(path), "the value stays the config's path, for scripts"
        actual = {key: result.data[key] for key in ("config", "port", "connected", "connect_error")}
        assert actual == {
            "config": "demo",
            "port": "DEMO",
            "connected": True,
            "connect_error": None,
        }

    def test_a_port_that_will_not_open_says_why(self, cli, tmp_path):
        """A config whose port does not open still loads, and the answer says it is not connected, and why."""
        # Arrange -- a port no machine has, so nothing is opened.
        path = _config(tmp_path, "gone", port="COM250", auto_connect=True)

        # Act
        result = cli.repl.dispatch(f"cfg.load {path}")

        # Assert
        assert result.success, "the load succeeded; the port is the answer's news"
        assert result.data["connected"] is False, "never read as connected"
        assert result.data["connect_error"], "the engine's reason rides along"
        assert result.data["connect_error"] == cli.engine.last_error, (
            "the reason is the engine's own"
        )

    def test_a_config_that_does_not_connect_has_no_error(self, cli, tmp_path):
        """With auto_connect off nothing was tried, so not connected is no failure to explain."""
        # Arrange
        path = _config(tmp_path, "quiet", port="COM250", auto_connect=False)

        # Act
        result = cli.repl.dispatch(f"cfg.load {path}")

        # Assert
        actual = {key: result.data[key] for key in ("auto_connect", "connected", "connect_error")}
        assert actual == {"auto_connect": False, "connected": False, "connect_error": None}

    def test_a_config_not_found_still_fails(self, cli):
        """A name that names no config fails as before: there is nothing to answer about."""
        # Act
        result = cli.repl.dispatch("cfg.load no-such-config-anywhere")

        # Assert
        assert not result.success
        assert "No config matching" in result.error


def test_an_agent_hears_that_the_named_profile_is_missing(tmp_path):
    """Under MCP a profile the config names but that is not there is a status line in the connect's answer."""
    # Arrange
    pytest.importorskip("mcp", reason="mcp SDK not installed; install with [mcp] extra")
    from termapy.mcp.server import MCPHost

    path = _config(tmp_path, "rig", port="DEMO", profile_path="missing.profile.json")
    host = MCPHost(json.loads(path.read_text(encoding="utf-8")), str(path), verbose=False)
    host.repl.global_root = tmp_path
    host._fire_app_start()

    # Act
    try:
        result = asyncio.run(host.run_command_async("/port.connect", "normal", 8.0))
    finally:
        host.engine.disconnect()

    # Assert
    text = "\n".join(line["text"] for line in result["output_lines"])
    assert "Profile not found:" in text, text
    assert "missing.profile.json (the config's profile_path); no profile loaded." in text, text
