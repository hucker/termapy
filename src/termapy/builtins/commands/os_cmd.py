"""Built-in plugin: run a shell command.

Named os_cmd.py because 'os.py' would shadow Python's os module.

Gated by the ``os_shell`` capability, which the TUI and CLI rows grant
when the ``TERMAPY_OS_CMD_ENABLED`` env var is set, NOT a cfg key.
The cfg cannot grant /os to itself -- a hostile cfg flipping its
own gate would defeat the policy.  Set the env var once in your
shell session (or never, leaving /os disabled).  MCP never has it.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from termapy.plugins import CapabilitySet, CmdResult, Command, UsageError

if TYPE_CHECKING:
    from termapy.plugins import PluginContext


# ── Handlers ─────────────────────────────────────────────────────────────────
# A handler's docstring is its developer help: /help.dev <command> prints it
# and developer /search indexes it, so keep it true (registry handler-docstring).


def _failed(ctx: PluginContext, msg: str) -> CmdResult:
    """The failure for a shell command that exited nonzero or timed out.

    Inside a .run script the next lines usually depend on the command
    having worked (a copy before a reconnect), so the script stops here.
    """
    if ctx.internal.in_script():
        ctx.internal.script_stop_event.set()
    return CmdResult.fail(msg=msg)


def _handler(ctx: PluginContext, args: str) -> CmdResult:
    """Run a shell command and display its output.

    Gated by the ``os_shell`` capability, which ``TERMAPY_OS_CMD_ENABLED``
    (any boolean token, read once at startup by ``env_flags``) grants the
    TUI and the CLI.  Runs the command via ``subprocess.run()`` with a
    10-second timeout.  Stdout is
    displayed in white, stderr in red.  A nonzero exit code or the
    timeout fails the line and stops a running script.

    Args:
        ctx: Plugin context for output.
        args: Shell command string to execute.
    """
    if not args.strip():
        raise UsageError()
    try:
        result = subprocess.run(args, shell=True, capture_output=True, text=True, timeout=10)
        for line in result.stdout.splitlines():
            ctx.io.output(line, "white")
        for line in result.stderr.splitlines():
            ctx.io.output(line, "red")
    except subprocess.TimeoutExpired:
        return _failed(ctx, "Command timed out (10s limit)")
    if result.returncode != 0:
        return _failed(ctx, f"Command failed (exit code {result.returncode})")
    # Return stdout so scripts can capture command output via
    # ``$(OUT) <- /os hostname`` etc.
    return CmdResult.ok(value=result.stdout)


# ── COMMAND (must be at end of file) ──────────────────────────────────────────
COMMAND = Command(
    group="system",
    name="os",
    args="<cmd>",
    help="Run a shell command and show output (10s timeout). e.g. {prefix}os dir",
    long_help="""\
Runs a shell command via the system shell and displays its output.
Stdout is shown in white, stderr in red.

Gated by the TERMAPY_OS_CMD_ENABLED env var (disabled by default
for safety).  Set it to 1 in your shell to enable:

    # bash/zsh
    export TERMAPY_OS_CMD_ENABLED=1
    # PowerShell
    $env:TERMAPY_OS_CMD_ENABLED = "1"

Commands time out after 10 seconds.  A nonzero exit code or a
timeout is an error, and in a script it stops the script, so the
lines after a failed copy or build never run.

Examples:
  {prefix}os dir                - list files (Windows)
  {prefix}os ls -la             - list files (Unix)
  {prefix}os python --version   - check Python version
  {prefix}os ping -c 1 host     - network test""",
    handler=_handler,
    needs=CapabilitySet(os_shell=True),
)
