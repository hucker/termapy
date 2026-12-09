"""What an MCP client can never do to the host: no shell, no rename or delete, no code written.

No flag widens any of it (decision 2026-11-03).  These are limits on termapy's
own commands; a client that can write files some other way is outside them.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import fields, replace
from pathlib import Path
from types import SimpleNamespace

import pytest

import termapy
from termapy.builtins.commands.proto import _write_crc_codegen_files
from termapy.cli import CLITerminal
from termapy.defaults import CFG_KEYS, DEFAULT_CFG, CfgKey, default_cfg
from termapy.mcp.server import MCPHost
from termapy.plugins import PluginContext
from termapy.plugins.capabilities import (
    ENVIRONMENTS,
    REQUIREMENT_HINTS,
    CapabilitySet,
    MissingCapability,
    environment_capabilities,
)
from termapy.plugins.handles.fs import FilesystemHandle

# Every route to /os a client could try.  {} is the shell command.
_OS_ROUTES = {
    "direct": "/os {}",
    "level_suffix": "/os.silent {}",
    "upper_case": "/OS {}",
    "flag": "/os --quiet {}",
    "repeat": "/repeat count=1 cmd=/os {}",
    "var_capture": "$(X) <- /os {}",
    "cap_text": "/cap.text a.txt timeout=100ms cmd=/os {}",
    "cap_poll": "/cap.poll count=1 regex=. cmd=/os {}",
    "run_profile_cmd": "/run.profile.cmd /os {}",
    "profile_load": "/profile.load cmd=/os {}",
    "script": "/run s.run",
    "name_in_a_variable": "/$(C) {}",
    "plugin_dispatch": "/disp {}",
}

# Runs in its own process, so TERMAPY_OS_CMD_ENABLED is read as it is at a real
# start.  A marker on disk proves the shell ran, whatever the reply says.
_OS_PROBE = r"""
import asyncio, json, sys
from pathlib import Path
from termapy import env_flags
from termapy.cli import CLITerminal
from termapy.defaults import DEFAULT_CFG, default_cfg
from termapy.mcp.server import MCPHost

root, routes = Path(sys.argv[1]), json.loads(sys.argv[2])
assert env_flags.OS_CMD_ENABLED, "the flag must be on for this to prove anything"
marks = root / "marks"
marks.mkdir()
serial = {**DEFAULT_CFG["serial"], "port": "DEMO"}


def shell(tag):
    return f"echo x>{marks / (tag + '.txt')}"


def make(name, **keys):
    path = root / "termapy_cfg" / name / f"{name}.cfg"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({**default_cfg(), "serial": serial, "echo": False, **keys}))
    return path


control = make("control")
cli = CLITerminal(json.loads(control.read_text()), str(control), no_color=True, term_width=120)
cli.repl.global_root = root
cli.repl.dispatch_full("/os " + shell("control"))

path = make(
    "p",
    on_connect_cmd="/os " + shell("on_connect_cmd"),
    mcp_on_connect_cmd="/os " + shell("mcp_on_connect_cmd"),
)
(path.parent / "run").mkdir()
(path.parent / "run" / "s.run").write_text("/os " + shell("script") + "\n")
(path.parent / "plugin").mkdir()
(path.parent / "plugin" / "disp.py").write_text(
    "from termapy.plugins import Command\n\n\n"
    "def _handler(ctx, args):\n"
    '    return ctx.internal.dispatch("os " + args)\n\n\n'
    'COMMAND = Command(name="disp", args="<x>", help="probe", handler=_handler)\n'
)
host = MCPHost(json.loads(path.read_text()), str(path), verbose=False)
host.repl.global_root = root
host._fire_app_start()


def call(line, confirm=False):
    return asyncio.run(host.run_command_async(line, "normal", 8.0, confirm=confirm))


call("/port.connect")  # also fires the two on-connect keys
call("/var.set C os")
for tag, template in routes.items():
    call(template.format(shell(tag)), confirm=True)
    call("/cap.stop")
print(json.dumps(sorted(mark.stem for mark in marks.iterdir())))
"""


@pytest.fixture(scope="module")
def shells_that_ran(tmp_path_factory) -> list[str]:
    """The markers left by every route to /os, tried with TERMAPY_OS_CMD_ENABLED on."""
    root = tmp_path_factory.mktemp("os_routes")
    probe = root / "probe.py"
    probe.write_text(_OS_PROBE, encoding="utf-8")
    env = {**os.environ, "TERMAPY_OS_CMD_ENABLED": "1"}
    result = subprocess.run(
        [sys.executable, str(probe), str(root), json.dumps(_OS_ROUTES)],
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
        cwd=root,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.splitlines()[-1])


_MINE = "# mine\n"  # what each file starts as: valid Python, so the plugin load stays clean
_SCRIPT_LINE = "/print mine\n"  # what a victim script holds, so a rewrite would show
_TRAFFIC_PLUGIN = Path(termapy.__file__).parent / "builtins" / "demo" / "plugin" / "traffic.py"


@pytest.fixture
def host(tmp_path) -> Iterator[MCPHost]:
    """An MCP host over a config holding a plugin, a script, a capture and a sibling config."""
    serial = {**DEFAULT_CFG["serial"], "port": "DEMO"}
    cfg = {**default_cfg(), "serial": serial, "echo": False}
    root = tmp_path / "termapy_cfg"
    path = root / "p" / "p.cfg"
    (root / "other").mkdir(parents=True)
    (root / "other" / "other.cfg").write_text(json.dumps(cfg))
    path.parent.mkdir()
    path.write_text(json.dumps(cfg))
    for folder, name in (
        ("plugin", "keep.py"),
        ("viz", "keep.py"),
        ("run", "keep.run"),
        ("cap", "keep.txt"),
    ):
        (path.parent / folder).mkdir()
        (path.parent / folder / name).write_text(_MINE, encoding="utf-8")
    made = MCPHost(cfg, str(path), verbose=False)
    made.repl.global_root = tmp_path
    made._fire_app_start()
    yield made
    _call(made, "/port.disconnect")  # a test that connected leaves no reader running


def _call(host: MCPHost, line: str, *, confirm: bool = False) -> dict:
    """One ``run_command`` call, as the tool makes it."""
    return asyncio.run(host.run_command_async(line, "normal", 8.0, confirm=confirm))


def _folder(host: MCPHost) -> Path:
    """The active config's folder."""
    return Path(host.ctx.config_path).parent


class TestNoShell:
    @pytest.mark.rule("os-never-under-mcp")
    @pytest.mark.slow
    def test_the_probe_can_see_a_shell(self, shells_that_ran):
        """/os does run in the CLI with the flag on, so a clean MCP result means something."""
        assert "control" in shells_that_ran

    @pytest.mark.rule("os-never-under-mcp")
    @pytest.mark.slow
    @pytest.mark.parametrize("route", [*_OS_ROUTES, "on_connect_cmd", "mcp_on_connect_cmd"])
    def test_no_route_reaches_the_shell(self, shells_that_ran, route):
        """With TERMAPY_OS_CMD_ENABLED on and confirm=true, no route to /os runs a shell."""
        assert route not in shells_that_ran, f"{route} reached the shell under MCP"

    @pytest.mark.rule("mcp-row-is-the-policy")
    def test_the_mcp_row_withholds_every_limit(self, host):
        """Every MCP limit rests on its row, so granting one must be a loud decision."""
        for name in _MCP_LIMITS:
            assert getattr(host.ctx.capabilities, name) is False, f"the running host has {name}"
            assert getattr(ENVIRONMENTS["MCP"], name) is False, (
                f"/help and the catalog grant {name}"
            )

    @pytest.mark.rule("mcp-row-is-the-policy")
    def test_the_mcp_row_lacks_only_what_is_listed(self):
        """A capability the MCP row newly lacks or gains fails here until the lists, and a decision, say so."""
        # Act
        lacking = {name for name in REQUIREMENT_HINTS if not getattr(ENVIRONMENTS["MCP"], name)}

        # Assert
        expected = set(_MCP_LIMITS) | set(_MCP_HAS_NO)
        assert lacking - set(_MCP_BY_SETTING) == expected

    @pytest.mark.rule("web-is-an-environment")
    def test_the_host_publishes_the_mcp_row(self, host):
        """The MCP host's ctx.capabilities is the MCP row of the one table, so the gate and the catalog agree."""
        assert host.ctx.capabilities == environment_capabilities("MCP"), "one owner"
        assert host.ctx.environment == "MCP", "the column /help marks current"

    @pytest.mark.rule("os-never-under-mcp")
    def test_a_refusal_names_the_reason(self, host):
        """/os under MCP answers with the capability it lacks, which says no flag gives it to MCP."""
        # Act
        result = _call(host, "/os echo hi")

        # Assert
        assert result["success"] is False
        assert "os_shell" in result["error"], result["error"]
        assert "never under MCP" in result["error"], (
            "the flag would not help, and the refusal says so"
        )


# What the MCP row withholds whatever the server's shell sets (decision
# 2026-12-05): a person at the screen, and each MCP limit.
_MCP_LIMITS = (
    "interactive",
    "manage_files",
    "code_folder_writes",
    "on_connect_commands",
    "ui_settings",
    "os_shell",
)

# What an MCP server is not: a terminal, a screen, a desktop.
_MCP_HAS_NO = (
    "confirm_dialog",
    "screen_capture",
    "tui_mode",
    "console",
    "cli_repl",
    "gui_apps",
    "file_editor",
)

# What the MCP row takes from a flag in the server's shell, or from the OS.
_MCP_BY_SETTING = ("env_access", "filesystem_unconfined", "host_info", "usb_tree")


def _file_management(plugins: dict) -> dict:
    """The commands whose verb renames or deletes, by name."""
    return {
        name: plugin
        for name, plugin in plugins.items()
        if name.rsplit(".", 1)[-1] in ("rename", "delete")
    }


def _not_guarded(plugins: dict) -> list[str]:
    """The rename and delete commands a host with no person could run."""
    return sorted(
        name for name, plugin in _file_management(plugins).items() if not plugin.needs.manage_files
    )


class TestNoRenameOrDelete:
    @pytest.mark.rule("mcp-no-file-management")
    def test_every_rename_and_delete_needs_a_person(self, host):
        """A command whose verb is rename or delete declares manage_files, in every family."""
        # Act
        plugins = host.repl.commands

        # Assert
        assert len(_file_management(plugins)) >= 15, "the walk found the commands it is about"
        assert _not_guarded(plugins) == [], "declare needs=CapabilitySet.MANAGE_FILES on these"

    @pytest.mark.rule("mcp-no-file-management")
    def test_the_file_management_guard_fires_on_a_probe(self):
        """The walk really catches a rename or delete with no such need."""
        # Arrange
        loose = SimpleNamespace(needs=CapabilitySet.CONFIG_LOADED)
        held = SimpleNamespace(needs=CapabilitySet.MANAGE_FILES)
        plugins = {"x.delete": loose, "y.rename": loose, "z.delete": held, "x.list": loose}

        # Act
        actual = _not_guarded(plugins)

        # Assert
        assert actual == ["x.delete", "y.rename"], "the loose two, and neither of the others"

    @pytest.mark.rule("mcp-no-file-management")
    @pytest.mark.parametrize(
        ("line", "survivor"),
        [
            ("/plugin.delete keep", "plugin/keep.py"),
            ("/plugin.rename keep gone", "plugin/keep.py"),
            ("/run.delete keep", "run/keep.run"),
            ("/run.rename keep gone", "run/keep.run"),
            ("/cap.delete keep.txt", "cap/keep.txt"),
            ("/cap.delete *", "cap/keep.txt"),
            ("/cap.rename keep gone", "cap/keep.txt"),
            ("/repeat count=1 cmd=/plugin.delete keep", "plugin/keep.py"),
            ("$(Y) <- /cap.delete keep.txt", "cap/keep.txt"),
        ],
    )
    @pytest.mark.parametrize("confirm", [False, True])
    def test_a_file_stays_put(self, host, line, survivor, confirm):
        """confirm=true unlocks nothing and no nesting form reaches one."""
        # Act
        _call(host, line, confirm=confirm)

        # Assert
        file = _folder(host) / survivor
        assert file.read_text(encoding="utf-8") == _MINE, f"{line} touched {survivor}"
        assert not (file.parent / f"gone{file.suffix}").exists(), "and nothing new took its place"

    @pytest.mark.rule("mcp-no-file-management")
    @pytest.mark.parametrize("line", ["/cfg.delete other", "/cfg.rename other gone"])
    def test_another_config_stays_put(self, host, line):
        """A whole config is the worst case, so confirm=true moves nothing there too."""
        # Act
        result = _call(host, line, confirm=True)

        # Assert
        assert "manage_files" in result["error"], result["error"]
        assert (_folder(host).parent / "other" / "other.cfg").exists(), "the folder is still there"


class TestNoCodeWritten:
    @pytest.mark.rule("mcp-no-code-writes")
    @pytest.mark.parametrize(
        "line",
        [
            "/proto.crc.python crc16-xmodem file=plugin/x",
            "/proto.crc.python crc16-xmodem file=viz/x",
            "/proto.crc.python crc16-xmodem file=PLUGIN/x",
            "/proto.crc.python crc16-xmodem file=./plugin/x",
            "/firmware.copy json folder=plugin",
            "/firmware.copy json folder=viz",
            "/board.firmware pico folder=plugin",
            "/proto.crc.python crc16-xmodem file=plugin/sub/x",
            "/firmware.copy json folder=plugin/sub",
            "/firmware.copy json folder=viz/sub/deeper",
            "/firmware.copy json folder=plugin.",
        ],
    )
    def test_a_writer_cannot_land_in_a_code_folder(self, host, line):
        """Every route that names a folder is refused, in any spelling of its name."""
        # Arrange
        before = {path.name for path in _folder(host).rglob("*")}

        # Act
        result = _call(host, line)

        # Assert
        assert result["success"] is False, line
        assert "holds code" in result["error"], result["error"]
        assert {path.name for path in _folder(host).rglob("*")} == before, "and nothing was written"

    @pytest.mark.rule("mcp-no-code-writes")
    @pytest.mark.parametrize("name", ["plugin.", "plugin..", "plugin::$INDEX_ALLOCATION"])
    @pytest.mark.parametrize(
        "line", ["/firmware.copy mem folder={}", "/board.firmware pico folder={}"]
    )
    def test_a_spelling_windows_folds_is_refused_with_the_folder_absent(self, host, line, name):
        """With plugin/ absent no OS normalizes the name first, and Windows would make plugin/ from it."""
        # Arrange
        shutil.rmtree(_folder(host) / "plugin")

        # Act
        result = _call(host, line.format(name))

        # Assert
        assert "holds code" in result["error"], result["error"]
        assert not (_folder(host) / "plugin").exists(), "and the folder was not created"

    @pytest.mark.rule("spy-log-in-cap")
    @pytest.mark.parametrize("route", ["/port.connect {}", "/cfg port {}"])
    def test_a_spy_log_cannot_leave_cap(self, host, route):
        """A spy:// port can reach neither a code folder nor anywhere else, by any route."""
        # Arrange
        victim = _folder(host) / "plugin" / "keep.py"

        for name in ("../plugin/keep.py", str(victim)):
            url = f"spy://NO-SUCH-PORT?file={name}"

            # Act
            _call(host, route.format(url))
            _call(host, "/port.connect")

            # Assert
            assert victim.read_text(encoding="utf-8") == _MINE, f"{name} left the file alone"

    @pytest.mark.rule("mcp-no-code-writes")
    def test_a_saved_profile_cannot_land_in_a_code_folder(self, host):
        """/profile.save measures from the working folder, so the guard reads the real path."""
        # Arrange
        demo = Path(termapy.__file__).parent / "builtins" / "demo" / "demo_legacy.profile.json"
        shutil.copy(demo, _folder(host) / "x.profile.json")
        assert _call(host, "/profile.load x.profile.json")["success"] is True, "a profile to save"

        # Act
        with contextlib.chdir(_folder(host)):
            result = _call(host, "/profile.save plugin/x.py")

        # Assert
        assert "holds code" in result["error"], result["error"]
        assert not (_folder(host) / "plugin" / "x.py").exists(), "nothing was written"

    @pytest.mark.rule("mcp-no-code-writes")
    def test_the_sandbox_flag_does_not_lift_it(self, host):
        """TERMAPY_MCP_FS_UNCONFINED widens paths, never this, so ../plugin stays refused."""
        # Arrange
        host.ctx.capabilities = replace(host.ctx.capabilities, filesystem_unconfined=True)
        host.ctx.sync_capabilities()
        assert _call(host, "/port.connect")["success"] is True, "a capture needs a port"

        # Act
        result = _call(host, "/cap.text ../plugin/x.py timeout=100ms")

        # Assert
        assert "holds code" in result["error"], result["error"]
        assert not (_folder(host) / "plugin" / "x.py").exists(), "nothing was written"

    @pytest.mark.rule("mcp-no-code-writes")
    def test_a_person_still_can(self, tmp_path):
        """The TUI and CLI keep it, because the operator is the caller on their own machine."""
        # Arrange
        path = tmp_path / "c" / "c.cfg"
        path.parent.mkdir()
        (path.parent / "plugin").mkdir()
        path.write_text(json.dumps(default_cfg()))
        cli = CLITerminal(default_cfg(), str(path), no_color=True, term_width=120)
        cli.repl.global_root = tmp_path

        # Act
        result = cli.repl.dispatch_full("/firmware.copy json folder=plugin")

        # Assert
        assert result.success is True, result.error
        assert (path.parent / "plugin" / "termapy_json.c").exists(), "the file landed"


class TestReplacing:
    @pytest.mark.rule("mcp-no-code-writes")
    def test_a_capture_replaces_inside_the_folder(self, host):
        """The config's folder is the agent's to change, so reusing a name starts it over, twice."""
        # Arrange
        assert _call(host, "/port.connect")["success"] is True, "a capture needs a port"

        # Act
        first = _call(host, "/cap.text keep.txt timeout=100ms")
        _call(host, "/cap.stop")
        second = _call(host, "/cap.text keep.txt timeout=100ms")
        _call(host, "/cap.stop")

        # Assert
        assert first["success"] is True, first["error"]
        assert second["success"] is True, second["error"]
        capture = _folder(host) / "cap" / "keep.txt"
        assert capture.read_text(encoding="utf-8") != _MINE, "the old text is gone"

    @pytest.mark.rule("mcp-no-code-writes")
    def test_a_saved_profile_replaces_inside_the_folder(self, host):
        """An agent can update its config's profile, by the bare save and by a name."""
        # Arrange
        demo = Path(termapy.__file__).parent / "builtins" / "demo" / "demo_legacy.profile.json"
        shutil.copy(demo, _folder(host) / "x.profile.json")
        assert _call(host, "/profile.load x.profile.json")["success"] is True, "a profile to save"

        # Act
        bare_first = _call(host, "/profile.save")
        bare_second = _call(host, "/profile.save")
        with contextlib.chdir(_folder(host)):
            named = _call(host, "/profile.save cap/keep.txt")

        # Assert
        assert bare_first["success"] is True, bare_first["error"]
        assert bare_second["success"] is True, bare_second["error"]
        assert named["success"] is True, named["error"]
        capture = _folder(host) / "cap" / "keep.txt"
        assert capture.read_text(encoding="utf-8") != _MINE, "the named save landed"

    @pytest.mark.rule("mcp-no-code-writes")
    @pytest.mark.parametrize(
        "line",
        [
            "/cap.text {victim} timeout=100ms",
            "/cap.text {victim} timeout=100ms mode=append",
            "/cap.hex {victim} fmt=Val:U1 records=1 timeout=100ms mode=append",
            "/proto.crc.python crc16-xmodem file={stem}",
            "/profile.save {victim}",
        ],
    )
    def test_a_file_outside_the_folder_is_not_changed(self, host, tmp_path, line):
        """Even with host-wide paths on, the one way to aim outside, a file there is never replaced or added to."""
        # Arrange
        host.ctx.capabilities = replace(host.ctx.capabilities, filesystem_unconfined=True)
        host.ctx.sync_capabilities()
        demo = Path(termapy.__file__).parent / "builtins" / "demo" / "demo_legacy.profile.json"
        shutil.copy(demo, _folder(host) / "x.profile.json")
        assert _call(host, "/profile.load x.profile.json")["success"] is True, "a profile to save"
        assert _call(host, "/port.connect")["success"] is True, "a capture needs a port"
        victim = tmp_path / "victim.py"
        victim.write_text(_SCRIPT_LINE, encoding="utf-8")

        # Act
        result = _call(host, line.format(victim=victim, stem=victim.with_suffix("")))

        # Assert
        assert "File exists: victim.py" in result["error"], result["error"]
        assert victim.read_text(encoding="utf-8") == _SCRIPT_LINE, "the file is untouched"

    @pytest.mark.rule("mcp-no-code-writes")
    def test_another_configs_file_is_outside_too(self, host):
        """A sibling config is not this config's to change, whatever folder it shares."""
        # Arrange
        host.ctx.capabilities = replace(host.ctx.capabilities, filesystem_unconfined=True)
        host.ctx.sync_capabilities()
        assert _call(host, "/port.connect")["success"] is True, "a capture needs a port"
        sibling = _folder(host).parent / "other" / "other.cfg"
        before = sibling.read_text(encoding="utf-8")

        # Act
        result = _call(host, "/cap.text ../../other/other.cfg timeout=100ms")

        # Assert
        assert "File exists: other.cfg" in result["error"], result["error"]
        assert sibling.read_text(encoding="utf-8") == before, "the sibling's config is untouched"

    @pytest.mark.rule("mcp-no-code-writes")
    def test_a_capture_may_still_append(self, host):
        """An append destroys nothing, so a client can add to its own capture."""
        # Arrange
        assert _call(host, "/port.connect")["success"] is True, "a capture needs a port"

        # Act
        result = _call(host, "/cap.text keep.txt timeout=100ms mode=append")

        # Assert
        assert result["success"] is True, result["error"]

    @pytest.mark.rule("mcp-no-code-writes")
    def test_generated_code_replaces_inside_the_folder(self, host):
        """A second run of one name writes over the first, in firmware/."""
        # Act
        first = _call(host, "/proto.crc.python crc16-xmodem file=gen")
        second = _call(host, "/proto.crc.python crc16-xmodem file=gen")

        # Assert
        assert first["success"] is True, first["error"]
        assert second["success"] is True, second["error"]

    def test_a_pair_is_refused_whole(self, tmp_path):
        """A refused second file leaves no half of a C pair, because every file is asked about first."""

        # Arrange
        def guard(path: Path) -> None:
            if path.suffix == ".c":
                raise MissingCapability("File exists: x.c")

        # Act / Assert
        with pytest.raises(MissingCapability):
            _write_crc_codegen_files(("header", "source"), "c", "x", tmp_path, guard)
        assert list(tmp_path.iterdir()) == [], "the header was not written either"


def _unmarked_command_keys(keys: tuple[CfgKey, ...]) -> list[str]:
    """The ``command`` keys whose ``on_connect_commands`` need disagrees with where they run.

    A key named ``mcp_*`` runs only under MCP; every other command key runs in
    a person's session too, so it must declare the need.
    """
    return [
        record.path
        for record in keys
        if record.kind == "command"
        and ("on_connect_commands" in record.needs) == record.path.startswith("mcp_")
    ]


_PERSON_SIDE_KEYS = ["on_connect_cmd", "tui_on_connect_cmd", "cli_on_connect_cmd"]


class TestNoAutoRun:
    @pytest.mark.rule("mcp-no-auto-run")
    def test_every_command_key_outside_mcp_is_marked(self):
        """A command key that runs in a person's session is marked, so /cfg refuses it to a client."""
        # Act
        actual = _unmarked_command_keys(CFG_KEYS)

        # Assert
        assert actual == [], (
            'declare needs=("on_connect_commands",) on each, or name it mcp_* if only MCP runs it'
        )

    @pytest.mark.rule("mcp-no-auto-run")
    def test_the_mark_guard_fires_on_a_probe(self):
        """A new web_on_connect_cmd without the need, and an MCP key with it, are both caught."""
        # Arrange
        probe = (
            CfgKey("web_on_connect_cmd", "", "command", applies="connect"),
            CfgKey(
                "mcp_on_connect_cmd",
                "",
                "command",
                needs=("on_connect_commands",),
                applies="connect",
            ),
        )

        # Act
        actual = _unmarked_command_keys(probe)

        # Assert
        assert actual == ["web_on_connect_cmd", "mcp_on_connect_cmd"]

    @pytest.mark.rule("mcp-no-auto-run")
    @pytest.mark.parametrize("key", _PERSON_SIDE_KEYS)
    def test_a_person_side_on_connect_key_is_refused(self, host, key):
        """A client cannot set a command a person's next connect would run, so a save keeps none of it."""
        # Arrange
        path = Path(host.ctx.config_path)
        before = path.read_text(encoding="utf-8")

        # Act
        result = _call(host, f"/cfg {key} /print planted")
        saved = _call(host, "/cfg.save", confirm=True)

        # Assert
        assert result["success"] is False, "the set is refused"
        assert "mcp_on_connect_cmd" in result["error"], "the refusal names the key a client may set"
        assert host.ctx.cfg[key] == "", "the session holds nothing to save"
        assert saved["success"] is True, saved["error"]
        assert path.read_text(encoding="utf-8") == before, "the config file is untouched"

    @pytest.mark.rule("mcp-no-auto-run")
    def test_the_mcp_key_stays_the_clients(self, host):
        """mcp_on_connect_cmd runs only under MCP, so a client sets it as before."""
        # Act
        result = _call(host, "/cfg mcp_on_connect_cmd /print mine")

        # Assert
        assert result["success"] is True, result["error"]
        assert host.ctx.cfg["mcp_on_connect_cmd"] == "/print mine"

    @pytest.mark.rule("mcp-no-auto-run")
    def test_a_person_still_sets_one(self, tmp_path):
        """The CLI is a person at their own machine, so on_connect_cmd is theirs to set."""
        # Arrange
        path = tmp_path / "c" / "c.cfg"
        path.parent.mkdir()
        path.write_text(json.dumps(default_cfg()))
        cli = CLITerminal(default_cfg(), str(path), no_color=True, term_width=120)
        cli.repl.global_root = tmp_path

        # Act
        result = cli.repl.dispatch_full("/cfg on_connect_cmd /print mine")

        # Assert
        assert result.success is True, result.error
        assert cli.repl.ctx.cfg["on_connect_cmd"] == "/print mine"

    @pytest.mark.rule("mcp-no-auto-run")
    @pytest.mark.parametrize(
        "line",
        [
            "/cap.text ../p.cfg timeout=100ms",
            "/cap.text ../p.cfg timeout=100ms mode=append",
            "/cap.text ../../made/made.cfg timeout=100ms",
        ],
    )
    def test_a_file_write_cannot_make_a_config(self, host, line):
        """With host-wide paths on, no capture writes a config file, the active one or a new one."""
        # Arrange
        host.ctx.capabilities = replace(host.ctx.capabilities, filesystem_unconfined=True)
        host.ctx.sync_capabilities()
        assert _call(host, "/port.connect")["success"] is True, "a capture needs a port"
        config = Path(host.ctx.config_path)
        before = config.read_text(encoding="utf-8")

        # Act
        result = _call(host, line)

        # Assert
        assert "would be a config file" in result["error"], result["error"]
        assert config.read_text(encoding="utf-8") == before, "the config is untouched"
        assert not (_folder(host).parent / "made").exists(), "and no new config was made"


def _unknown_needs(keys: tuple[CfgKey, ...]) -> list[str]:
    """``key: name`` for every name a key's ``needs`` holds that no capability field has."""
    known = {spec.name for spec in fields(CapabilitySet)}
    return [
        f"{record.path}: {name}" for record in keys for name in record.needs if name not in known
    ]


_KEYS_WITH_NEEDS = [record.path for record in CFG_KEYS if record.needs]


class TestKeyNeeds:
    @pytest.mark.rule("cfg-key-needs-declared")
    def test_every_need_names_a_capability(self):
        """A key's needs are capability names, so a typo fails here rather than gating nothing."""
        assert _unknown_needs(CFG_KEYS) == []

    @pytest.mark.rule("cfg-key-needs-declared")
    def test_the_needs_guard_fires_on_a_probe(self):
        """A misspelled need is caught; a real one is not."""
        # Arrange
        probe = (
            CfgKey("a", 0, "int", needs=("ui_setting",), applies="now"),
            CfgKey("b", 0, "int", needs=("ui_settings",), applies="now"),
        )

        # Act
        actual = _unknown_needs(probe)

        # Assert
        assert actual == ["a: ui_setting"]

    @pytest.mark.rule("cfg-key-needs-declared")
    @pytest.mark.parametrize("key", _KEYS_WITH_NEEDS)
    def test_a_key_mcp_lacks_the_need_of_is_refused(self, host, key):
        """/cfg refuses a client every key whose need the MCP row withholds, and the session keeps its value."""
        # Arrange
        before = copy.deepcopy(host.ctx.cfg.get(key))

        # Act
        result = _call(host, f"/cfg {key} 1")

        # Assert
        assert result["success"] is False, f"/cfg {key} was set under MCP"
        assert "not available in this environment" in result["error"], result["error"]
        assert host.ctx.cfg.get(key) == before, "the session holds nothing to save"

    @pytest.mark.rule("cfg-key-needs-declared")
    def test_a_person_sets_a_ui_key(self, tmp_path):
        """The CLI is a person at their own machine, so custom_buttons_side is theirs to set."""
        # Arrange
        path = tmp_path / "c" / "c.cfg"
        path.parent.mkdir()
        path.write_text(json.dumps(default_cfg()))
        cli = CLITerminal(default_cfg(), str(path), no_color=True, term_width=120)
        cli.repl.global_root = tmp_path

        # Act
        result = cli.repl.dispatch_full("/cfg custom_buttons_side right")

        # Assert
        assert result.success is True, result.error
        assert cli.repl.ctx.cfg["custom_buttons_side"] == "right"


_PROTO_TEST = """
frame_gap = "50ms"

[[test]]
name = "t"
send = '"AT\\r"'
expect = '"OK\\r\\n"'
"""


def _script(folder: Path, json_file: str) -> Path:
    """A one-test ``.pro`` in ``folder`` naming where its results go."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "s.pro"
    path.write_text(f"json_file = {json.dumps(json_file)}\n{_PROTO_TEST}", encoding="utf-8")
    return path


class TestProtoRunResults:
    @pytest.fixture
    def connected(self, host) -> MCPHost:
        """The host with the DEMO port open, so a script could really run."""
        assert _call(host, "/port.connect")["success"] is True, "a script needs a port"
        return host

    @pytest.mark.rule("proto-results-in-folder")
    @pytest.mark.parametrize(
        "name",
        ["../../plugin/x.py", "..\\..\\plugin\\x.py", "C:x.json", "x.json:s", ".."],
    )
    def test_a_script_cannot_choose_the_folder(self, connected, name):
        """A json_file holding a folder is refused before the script runs at all."""
        # Arrange
        _script(_folder(connected) / "proto", name)

        # Act
        result = _call(connected, "/proto.run s")

        # Assert
        assert "Invalid results file name" in result["error"], result["error"]
        assert result["data"] is None, "no test ran, so no bytes went to the device"
        assert not (_folder(connected) / "proto" / "test").exists(), "and nothing was written"
        assert not (_folder(connected) / "plugin" / "x.py").exists(), "least of all there"

    @pytest.mark.rule("proto-results-in-folder")
    def test_a_script_cannot_write_by_absolute_path(self, connected, tmp_path):
        """An absolute json_file leaves proto/test/, so the file outside stays as it was."""
        # Arrange
        victim = tmp_path / "victim.json"
        victim.write_text(_MINE, encoding="utf-8")
        _script(_folder(connected) / "proto", str(victim))

        # Act
        result = _call(connected, "/proto.run s")

        # Assert
        assert "Invalid results file name" in result["error"], result["error"]
        assert victim.read_text(encoding="utf-8") == _MINE, "the file outside is untouched"

    @pytest.mark.rule("proto-results-in-folder")
    def test_results_may_go_in_a_subfolder(self, connected):
        """A json_file below proto/test/ lands there, for an agent as for a person."""
        # Arrange
        _script(_folder(connected) / "proto", "nightly/out.json")

        # Act
        result = _call(connected, "/proto.run s")

        # Assert
        assert result["success"] is True, result["error"]
        written = _folder(connected) / "proto" / "test" / "nightly" / "out.json"
        assert written.exists(), "in proto/test/nightly/"

    @pytest.mark.rule("mcp-no-code-writes")
    def test_a_run_replaces_an_earlier_results_file(self, connected):
        """json_file naming an existing file in proto/test/ writes over it."""
        # Arrange
        earlier = _folder(connected) / "proto" / "test" / "fixed.json"
        earlier.parent.mkdir(parents=True)
        earlier.write_text(_MINE, encoding="utf-8")
        _script(_folder(connected) / "proto", "fixed.json")

        # Act
        result = _call(connected, "/proto.run s")

        # Assert
        assert result["success"] is True, result["error"]
        document = json.loads(earlier.read_text(encoding="utf-8"))
        assert document["summary"]["passed"] == 1, "the results replaced the old text"

    @pytest.mark.rule("mcp-no-code-writes")
    def test_a_fixed_name_runs_twice(self, connected):
        """An agent can re-run a script with a fixed json_file, and gets the results both times."""
        # Arrange
        _script(_folder(connected) / "proto", "{proto_name}_out.json")

        # Act
        first = _call(connected, "/proto.run s")
        second = _call(connected, "/proto.run s")

        # Assert
        assert first["success"] is True, first["error"]
        assert second["success"] is True, second["error"]
        assert second["data"]["summary"]["passed"] == 1, "the agent gets the results as data"
        written = _folder(connected) / "proto" / "test" / "s_out.json"
        assert json.loads(written.read_text(encoding="utf-8"))["summary"]["passed"] == 1, "on disk"

    @pytest.mark.rule("mcp-no-code-writes")
    def test_results_beside_an_outside_script_are_not_replaced(self, connected, tmp_path):
        """With host-wide paths on, results go beside the script, and a file there stays."""
        # Arrange
        connected.ctx.capabilities = replace(connected.ctx.capabilities, filesystem_unconfined=True)
        connected.ctx.sync_capabilities()
        script = _script(tmp_path / "outside", "beside.json")
        earlier = tmp_path / "outside" / "test" / "beside.json"
        earlier.parent.mkdir()
        earlier.write_text(_MINE, encoding="utf-8")

        # Act
        result = _call(connected, f"/proto.run {script}")

        # Assert
        assert "File exists: beside.json" in result["error"], result["error"]
        assert earlier.read_text(encoding="utf-8") == _MINE, "the file outside is untouched"

    @pytest.mark.rule("writes-in-cfg-folder")
    @pytest.mark.parametrize("where", ["outside", "plugin"])
    def test_results_stay_in_the_configs_proto_test(self, connected, tmp_path, where):
        """Wherever the script came from, a confined host's results land in proto/test/."""
        # Arrange
        folder = tmp_path / "outside" if where == "outside" else _folder(connected) / "plugin"
        script = _script(folder, "beside.json")

        # Act
        result = _call(connected, f"/proto.run {script}")

        # Assert
        assert result["success"] is True, result["error"]
        assert not (folder / "test").exists(), "nothing beside the script"
        expected = _folder(connected) / "proto" / "test" / "beside.json"
        assert expected.exists(), "in the config's own folder"

    @pytest.mark.rule("mcp-no-code-writes")
    def test_the_sandbox_flag_does_not_open_a_code_folder(self, connected):
        """With host-wide paths on, results go beside the script again, and plugin/ stays refused."""
        # Arrange
        connected.ctx.capabilities = replace(connected.ctx.capabilities, filesystem_unconfined=True)
        connected.ctx.sync_capabilities()
        script = _script(_folder(connected) / "plugin", "beside.json")

        # Act
        result = _call(connected, f"/proto.run {script}")

        # Assert
        assert "holds code" in result["error"], result["error"]
        assert not (_folder(connected) / "plugin" / "test").exists(), "nothing was written"


class TestDemoTraffic:
    @pytest.fixture
    def traffic(self, host) -> MCPHost:
        """The host with the demo traffic plugin loaded and the port open, as a copied plugin would be."""
        shutil.copy(_TRAFFIC_PLUGIN, _folder(host) / "plugin" / "traffic.py")
        host._fire_app_start()  # resolves the plugin folders again, picking it up
        assert _call(host, "/port.connect")["success"] is True, "a hexdump needs a port"
        return host

    @pytest.mark.rule("writes-in-cfg-folder")
    def test_a_hexdump_lands_in_cap(self, traffic):
        """The plugin authors copy writes a new relative name under cap/."""
        # Act
        result = _call(traffic, "/traffic.hexdump dump.txt 50ms")

        # Assert
        assert result["success"] is True, result["error"]
        assert (_folder(traffic) / "cap" / "dump.txt").exists(), "in the config's cap/"

    @pytest.mark.rule("mcp-no-code-writes")
    def test_a_hexdump_replaces_inside_the_folder(self, traffic):
        """The plugin authors copy reuses a name in cap/ the way a capture does."""
        # Act
        result = _call(traffic, "/traffic.hexdump keep.txt 50ms")

        # Assert
        assert result["success"] is True, result["error"]
        capture = _folder(traffic) / "cap" / "keep.txt"
        assert capture.read_text(encoding="utf-8") != _MINE, "the old text is gone"

    @pytest.mark.rule("mcp-no-code-writes")
    def test_a_hexdump_cannot_reach_a_code_folder(self, traffic):
        """A climb into plugin/ is refused, so the plugin cannot overwrite itself."""
        # Arrange
        plugin = _folder(traffic) / "plugin" / "keep.py"

        # Act
        result = _call(traffic, "/traffic.hexdump ../plugin/keep.py 50ms")

        # Assert
        assert "sandbox" in result["error"], result["error"]
        assert plugin.read_text(encoding="utf-8") == _MINE, "the file is untouched"


def _session_fs(config_folder: Path, capabilities: CapabilitySet) -> FilesystemHandle:
    """The ``ctx.fs`` of a session on the config in ``config_folder``, named for it."""
    config_path = config_folder / f"{config_folder.name}.cfg"
    return PluginContext(config_path=str(config_path), capabilities=capabilities).fs


class TestTheGuards:
    def test_a_person_passes_both(self, tmp_path):
        """A person's host (the CLI's row) is the caller on their own machine, so neither guard refuses."""
        # Arrange
        handle = FilesystemHandle(capabilities=environment_capabilities("CLI"))
        existing = tmp_path / "plugin" / "x.py"
        existing.parent.mkdir()
        existing.write_text("x", encoding="utf-8")

        # Act / Assert
        handle.guard_code_folder(existing.parent)
        handle.guard_file_write(existing)
        handle.guard_file_write(tmp_path / "c" / "c.cfg")

    @pytest.mark.rule("mcp-no-auto-run")
    @pytest.mark.parametrize("name", ["c.cfg", "C.CFG", "c.cfg "])
    def test_a_config_file_is_refused_in_any_spelling(self, tmp_path, name):
        """Windows writes c.cfg for each of these, inside the config's folder or not."""
        # Arrange
        root = tmp_path / "termapy_cfg"
        handle = _session_fs(root / "c", CapabilitySet())

        # Act / Assert
        with pytest.raises(MissingCapability, match="would be a config file"):
            handle.guard_file_write(root / "c" / name)

    @pytest.mark.rule("names-portable")
    @pytest.mark.parametrize("capabilities", [CapabilitySet(), CapabilitySet.INTERACTIVE])
    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("c.cfg.", "Name may not end with a dot: c.cfg."),
            ("c.cfg::$DATA", "Name may not contain ':': c.cfg::$DATA"),
        ],
    )
    def test_a_spelling_windows_rewrites_is_refused_by_its_name(
        self, tmp_path, capabilities, name, expected
    ):
        """The trailing dot and the stream suffix Windows drops are refused by the name rule, before the disk, for an agent and a person alike."""
        # Arrange
        root = tmp_path / "termapy_cfg"
        handle = _session_fs(root / "c", capabilities)

        # Act / Assert
        with pytest.raises(MissingCapability) as refused:
            handle.guard_file_write(root / "c" / name)
        assert str(refused.value) == expected

    @pytest.mark.parametrize("name", ["plugin", "viz", "PLUGIN", "Viz"])
    def test_a_code_folder_is_refused_in_any_case(self, tmp_path, name):
        """Windows and macOS read Plugin/ as plugin/, so the case must not matter."""
        # Arrange
        handle = FilesystemHandle(capabilities=CapabilitySet())

        # Act / Assert
        with pytest.raises(MissingCapability, match="holds code"):
            handle.guard_code_folder(tmp_path / name)

    def test_replacing_inside_the_config_folder_passes(self, tmp_path):
        """guard_file_write lets a file in the config's folder be written over, at any depth."""
        # Arrange
        root = tmp_path / "termapy_cfg"
        handle = _session_fs(root / "c", CapabilitySet())
        deep = root / "c" / "proto" / "test" / "x.json"
        deep.parent.mkdir(parents=True)
        deep.write_text("x", encoding="utf-8")

        # Act / Assert
        handle.guard_file_write(deep)

    @pytest.mark.parametrize("name", ["other/x.cfg", "x.json", "../x.json"])
    def test_replacing_outside_the_config_folder_is_refused(self, tmp_path, name):
        """guard_file_write refuses a sibling config's file, a file at the root, and anything above it."""
        # Arrange
        root = tmp_path / "project" / "termapy_cfg"
        handle = _session_fs(root / "c", CapabilitySet())
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")

        # Act / Assert
        with pytest.raises(MissingCapability, match="File exists"):
            handle.guard_file_write(path)

    @pytest.mark.rule("mcp-no-code-writes")
    def test_with_no_config_nothing_is_inside(self, tmp_path):
        """With no config the data folders are the working folder, which must not count as the config's own."""
        # Arrange
        handle = FilesystemHandle(capabilities=CapabilitySet())
        path = tmp_path / "x.txt"
        path.write_text("x", encoding="utf-8")

        # Act / Assert
        with contextlib.chdir(tmp_path), pytest.raises(MissingCapability, match="File exists"):
            handle.guard_file_write(path)

    @pytest.mark.parametrize("name", ["plugin.", "viz..", "plugin. ", "PLUGIN::$INDEX_ALLOCATION"])
    def test_a_spelling_windows_folds_is_refused(self, tmp_path, name):
        """Windows makes plugin/ from each of these, and resolve() keeps them as typed while the folder is absent."""
        # Arrange
        handle = FilesystemHandle(capabilities=CapabilitySet())

        # Act / Assert
        with pytest.raises(MissingCapability, match="holds code"):
            handle.guard_code_folder(tmp_path / name)

    @pytest.mark.rule("mcp-no-code-writes")
    @pytest.mark.parametrize("below", ["c/plugin/sub", "c/viz/a/b", "plugin/sub", "c/plugin./sub"])
    def test_a_folder_below_a_code_folder_is_refused(self, tmp_path, below):
        """plugin/sub/ is still in plugin/, in a config's layer and in the global one at the config root."""
        # Arrange
        root = tmp_path / "termapy_cfg"
        handle = _session_fs(root / "c", CapabilitySet())

        # Act / Assert
        with pytest.raises(MissingCapability, match="holds code"):
            handle.guard_code_folder(root / below)

    def test_a_project_inside_a_folder_named_plugin_is_ordinary(self, tmp_path):
        """A folder named plugin above the config root is where a project lives, so its captures still work."""
        # Arrange
        root = tmp_path / "plugin" / "viz" / "termapy_cfg"
        handle = _session_fs(root / "c", CapabilitySet())

        # Act / Assert
        handle.guard_code_folder(root / "c" / "cap")
        handle.guard_code_folder(root / "c" / "firmware")

    def test_another_folder_passes(self, tmp_path):
        """Only the code folders are refused, so a capture or firmware folder is ordinary."""
        # Arrange
        handle = FilesystemHandle(capabilities=CapabilitySet())

        # Act / Assert
        handle.guard_code_folder(tmp_path / "firmware")
        handle.guard_file_write(tmp_path / "firmware" / "new.c")


# Runs in its own process: TERMAPY_MCP_HOST_INFO is read at import, as at a
# real --mcp start.  Prints the capability and the fingerprint's answer.
_HOST_INFO_PROBE = r"""
import asyncio, json, sys
from pathlib import Path
from termapy.defaults import DEFAULT_CFG, default_cfg
from termapy.mcp.server import MCPHost

root = Path(sys.argv[1])
path = root / "termapy_cfg" / "c" / "c.cfg"
path.parent.mkdir(parents=True)
cfg = {**default_cfg(), "serial": {**DEFAULT_CFG["serial"], "port": "DEMO"}, "echo": False}
path.write_text(json.dumps(cfg))
host = MCPHost(cfg, str(path), verbose=False)
host.repl.global_root = root
host._fire_app_start()
errors = {
    line: asyncio.run(host.run_command_async(line, "normal", 8.0))["error"]
    for line in ("/log.fingerprint", "/app.alive", "/port.usb")
}
print(json.dumps({"host_info": host.ctx.capabilities.host_info, "errors": errors}))
"""


@pytest.mark.rule("mcp-host-info-opt-in")
class TestHostView:
    """Under MCP the agent sees the allowed devices; the machine beyond them only with TERMAPY_MCP_HOST_INFO."""

    def test_the_fingerprint_is_refused_by_default(self, host):
        """/log.fingerprint describes the host, so an MCP server without the flag refuses it at the gate."""
        # Act
        answer = _call(host, "/log.fingerprint --show")

        # Assert
        assert host.ctx.capabilities.host_info is False, "the MCP host has no host view by default"
        assert "requires the host_info capability" in answer["error"], (
            "the capability gate refuses it"
        )
        assert "Hostname" not in json.dumps(answer), "and nothing about the host comes back"

    def test_the_live_sessions_are_refused_by_default(self, host):
        """/app.alive names other termapy processes, their PIDs, configs and ports, so MCP without the flag refuses it."""
        # Act
        answer = _call(host, "/app.alive")

        # Assert
        assert "requires the host_info capability" in answer["error"], (
            "the capability gate refuses it"
        )
        assert answer["data"] is None, "no session record comes back"

    def test_a_person_always_has_the_host_view(self):
        """The TUI and CLI are the operator on their own machine: the host view is theirs whatever the flag."""
        actual = {name: ENVIRONMENTS[name].host_info for name in ("TUI", "CLI", "MCP")}
        assert actual == {"TUI": True, "CLI": True, "MCP": False}, "MCP only with the flag"

    @pytest.mark.slow  # fresh interpreter: the flag is read at import
    @pytest.mark.parametrize(("flag", "expected_view"), [(None, False), ("1", True)])
    def test_the_flag_opens_the_host_view(self, tmp_path, flag, expected_view):
        """TERMAPY_MCP_HOST_INFO=1 at start gives an MCP server the host view and the fingerprint answers; unset, it refuses."""
        # Arrange
        probe = tmp_path / "probe.py"
        probe.write_text(_HOST_INFO_PROBE, encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k != "TERMAPY_MCP_HOST_INFO"}
        if flag is not None:
            env["TERMAPY_MCP_HOST_INFO"] = flag

        # Act
        result = subprocess.run(
            [sys.executable, str(probe), str(tmp_path)],
            capture_output=True,
            text=True,
            timeout=120,
            env=env,
            cwd=tmp_path,
        )

        # Assert
        assert result.returncode == 0, result.stderr
        actual = json.loads(result.stdout.splitlines()[-1])
        assert actual["host_info"] is expected_view, "the flag decides the capability"
        gated = {
            line: "requires the host_info" in error for line, error in actual["errors"].items()
        }
        expected = dict.fromkeys(gated, not expected_view)
        assert gated == expected, "and whether each machine view is refused at the gate"

    def test_the_usb_tree_is_refused_by_default(self, host):
        """/port.usb draws the machine's whole bus, so an MCP server without the flag refuses it at the gate."""
        # Act
        answer = _call(host, "/port.usb")

        # Assert -- on macOS the refusal names usb_tree beside host_info
        assert "requires the host_info" in answer["error"], "the capability gate refuses it"
        assert answer["data"] is None, "no node of the bus comes back"

    @pytest.mark.parametrize(
        ("hides_host", "expected"), [(True, "another program"), (False, "python (PID 8842)")]
    )
    def test_a_holder_is_named_only_with_the_host_view(self, hides_host, expected):
        """A program holding a port is "another program" to an MCP server without the flag; the port still reads in use."""
        from termapy.serial_engine import shown_holder

        assert shown_holder("python (PID 8842)", hides_host=hides_host) == expected


class TestConfigValuesHeldToTheirUse:
    """A value an MCP client writes into a config is judged by the rules of its later use, not only by its type."""

    @pytest.mark.rule("cfg-values-held-to-their-use")
    @pytest.mark.parametrize("value", ["p.cfg", "../other/other.cfg", "plugin/planted.py"])
    def test_a_log_file_that_would_append_into_a_config_or_code_is_refused(self, host, value):
        """log_file naming a config or a plugin is refused, so no later session appends its log into one."""
        # Act
        result = _call(host, f"/cfg log_file {value}")

        # Assert
        assert result["success"] is False, f"{value} is refused"
        assert host.ctx.cfg["log_file"] == "", "the session holds nothing to save"

    @pytest.mark.rule("cfg-values-held-to-their-use")
    def test_a_log_file_in_the_config_folder_is_the_clients(self, host):
        """A plain relative log_file lands in the config's folder and is allowed."""
        # Act
        result = _call(host, "/cfg log_file logs/session.log")

        # Assert
        assert result["success"] is True, result["error"]

    @pytest.mark.rule("cfg-values-held-to-their-use")
    def test_a_network_port_the_list_does_not_name_is_never_written(self, host, monkeypatch):
        """Under an allow list, /cfg.new and /cfg port refuse a host the list does not name, and no config is made."""
        # Arrange -- the operator allows COM7 only; the fleet keeps enumeration off real hardware
        from termapy import env_flags
        from termapy.port_allow import PortAllowlist

        monkeypatch.setattr(env_flags, "ALLOWED_PORTS", PortAllowlist.parse("COM7"))
        monkeypatch.setenv("TERMAPY_DEMO_FLEET", "1")
        url = "rfc2217://10.0.0.5:2217"

        # Act
        made = _call(host, f"/cfg.new planted {url}")
        set_port = _call(host, f"/cfg port {url}")

        # Assert
        assert (made["success"], set_port["success"]) == (False, False), (made, set_port)
        assert not (_folder(host).parent / "planted").exists(), "no config was written"
        assert host.ctx.cfg["serial"]["port"] == "DEMO", "the session port is unchanged"
