"""Termapy CLI entry point.

This module builds the argparse parser and dispatches to the right
runner.  Print-and-exit flags (``--info``, ``--ports``, ``--watch``,
``--check``, ``--version``) dispatch to
``termapy.cli_flags`` and never touch the TUI stack.

**Architectural constraint:** importing ``termapy.entry`` must not
trigger import of Textual, Rich, prompt-toolkit, or any other UI
framework.  Users who run ``termapy --ports`` shouldn't pay the ~300ms
+ ~40MB load cost of Textual for a command that only calls pyserial.

The TUI-mode runner (``_run_tui_mode`` in ``app.py``) is imported
**lazily**, inside the TUI dispatch branch.  ``app.py``'s module-level
``from textual import ...`` only runs when the user has actually asked
for the TUI.  The CLI-mode runner (``_run_cli_mode`` in ``cli.py``)
is Textual-free and lives outside ``app.py`` so a CLI invocation
never pulls Textual into the import graph.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, NoReturn

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from termapy.cli_modes import Mode, SessionArgs


def git_bash_root(environ: Mapping[str, str]) -> str:
    """The folder Git Bash puts in place of ``/``, as it spells it: ``C:/Program Files/Git/``; empty outside it.

    Git Bash, like every MSYS2 shell, marks its sessions with ``MSYSTEM`` and
    names its bash in ``SHELL``: ``...\\Git\\bin\\bash.exe`` for Git for
    Windows, ``...\\msys64\\usr\\bin\\bash.exe`` for MSYS2.  The root is
    the folder above ``bin``, or above ``usr\\bin``.  A root that is a whole
    drive is never one: every drive path would match it.
    """
    shell = environ.get("SHELL", "")
    if not environ.get("MSYSTEM") or not shell:
        return ""
    folder = PureWindowsPath(shell).parent
    if folder.name.lower() != "bin":
        return ""
    root = folder.parent
    if root.name.lower() == "usr":
        root = root.parent
    return f"{root.as_posix()}/" if root.name else ""


def undo_git_bash_paths(words: Sequence[str], environ: Mapping[str, str]) -> list[str]:
    """``words`` as typed, where Git Bash turned a leading ``/`` into its install folder.

    Git Bash rewrites each argument that looks like a POSIX path before a
    Windows program starts: ``/print`` arrives as
    ``C:/Program Files/Git/print``, and ``cmd=/print`` as
    ``cmd=C:/Program Files/Git/print``.  So in Git Bash no ``-e`` command ran,
    and after a port the rewritten text went to the device (2026-12-22).  The
    rewrite is exact, so the undo is too: a word that starts with the
    install folder, alone or after ``=``, gets its ``/`` back.  Outside Git
    Bash and MSYS2 (no ``MSYSTEM``) nothing changes, and with
    ``MSYS_NO_PATHCONV=1`` Git Bash rewrites nothing to undo.

    Args:
        words: The words after ``-e``, as the process received them.
        environ: The process environment.
    """
    root = git_bash_root(environ)
    if not root:
        return list(words)
    folded = root.casefold()
    restored = []
    for word in words:
        key, equals, value = word.partition("=")
        if word.casefold().startswith(folded):
            word = "/" + word[len(root) :]
        elif equals and value.casefold().startswith(folded):
            word = f"{key}=/{value[len(root) :]}"
        restored.append(word)
    return restored


class _ExecCommand(argparse.Action):
    """``-e``: the rest of the command line is the one command, as ``ssh host cmd args`` reads it.

    The words after ``-e`` are joined with single spaces (``nargs=REMAINDER``),
    so ``-e /help term.eol`` and ``-e "/help term.eol"`` run the same command
    and quotes are needed only when the command's own spacing matters.  Every
    word after ``-e`` belongs to the command, so termapy's flags go before it
    (decision 2026-11-20).  One command per invocation, never split: a second
    ``-e`` among the words (argparse's default kept the last silently, so
    ``-e A -e B`` once ran only B) and a line break inside the text are
    refused; several commands go in a .run file, the one multi-command format.
    """

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: str | Sequence[Any] | None,
        option_string: str | None = None,
    ) -> None:
        words = undo_git_bash_paths([str(word) for word in (values or [])], os.environ)
        command = " ".join(words)
        # Recorded before it is judged, so a refusal under --json still
        # answers with the command's envelope (cli_flags.answer_startup_failure).
        setattr(namespace, self.dest, command)
        if not words:
            parser.error(f"{option_string} needs a command: the words after it, quotes optional")
        if any(word in self.option_strings for word in words):
            parser.error(
                f"{option_string} takes one command; put several in a .run file and use --run"
            )
        if not command.strip():
            # An empty or blank command is falsy where --exec implies --cli,
            # so it once started the TUI and hung an unattended agent.
            parser.error(f"{option_string} needs a command: the words after it, quotes optional")
        if len(command.splitlines()) > 1:
            parser.error(
                f"{option_string} takes one command, without line breaks; "
                f"put several in a .run file and use --run"
            )


# Where --web serves when its address says nothing else: this machine only.
WEB_HOST_DEFAULT = "localhost"
WEB_PORT_DEFAULT = 8000


def _web_address(text: str) -> tuple[str, int]:
    """Read ``--web``'s ``[[HOST:]PORT]``: where the web server listens, as ``(host, port)``.

    Digits alone are a port on this machine (``9000``); anything else is a
    host, with ``:PORT`` after it or the default port (``192.168.1.50``,
    ``192.168.1.50:9000``).  An IPv6 host takes its port after brackets
    (``[fe80::1]:9000``).  Never a wildcard: textual-serve builds the
    page's links from the address it listens on, so ``0.0.0.0`` or ``::``
    would listen everywhere and hand the browser an address it cannot reach.
    Never one with a network card after a ``%``, as ``ipconfig`` shows a
    link-local address: no browser opens it.
    """
    host, port_text = WEB_HOST_DEFAULT, ""
    if text.isdigit():
        port_text = text
    elif text.startswith("["):
        inside, _, after = text[1:].partition("]")
        host, port_text = inside, after.removeprefix(":")
    elif text.count(":") == 1:
        host, _, port_text = text.partition(":")
    else:
        host = text
    if not host:
        raise argparse.ArgumentTypeError(f"Invalid address: {text}")
    from termapy.env_flags import is_unspecified_address

    if is_unspecified_address(host):
        raise argparse.ArgumentTypeError(
            f"{text} listens everywhere but gives the browser no address to come "
            "back to; give this machine's own address, e.g. 192.168.1.50"
        )
    if "%" in host:
        raise argparse.ArgumentTypeError(
            f"{text} names a network card of this computer (the part after %), "
            "which a browser cannot open; give another of this computer's addresses"
        )
    if not port_text:
        return host, WEB_PORT_DEFAULT
    if not port_text.isdigit() or not 0 < int(port_text) < 65536:
        raise argparse.ArgumentTypeError(f"Invalid port: {port_text}")
    return host, int(port_text)


def _listen_host(text: str) -> str:
    """Read ``--listen``'s HOST: the address ``--serve`` listens on, never a wildcard.

    One address for every served port; each port's TCP number is its
    entry's (``COM3=2300``), so a ``HOST:PORT`` here is refused with that
    hint.  An IPv6 address may come in brackets.  A wildcard is refused as
    ``--web`` refuses one: the banner prints the URL a client names, and
    ``0.0.0.0`` is no address a client can name (registry
    ``serve-listen-named``).
    """
    host = text[1:-1] if text.startswith("[") and text.endswith("]") else text
    if not host:
        raise argparse.ArgumentTypeError("Invalid address: an empty one")
    if host.count(":") == 1:
        raise argparse.ArgumentTypeError(
            f"{text} names a TCP port; --listen takes an address, and a port's "
            "TCP number follows it in --serve (COM3=2300)"
        )
    from termapy.env_flags import is_unspecified_address

    if is_unspecified_address(host):
        raise argparse.ArgumentTypeError(
            f"{text} listens everywhere but gives a client no address to name; "
            "give this machine's own address, e.g. 192.168.1.50"
        )
    return host


def _named(text: str) -> str:
    """Read a value that names something (a script, a board, a folder): never an empty one.

    An empty value was once read as no value at all, so ``--run ""`` started
    the TUI; a name that is empty names nothing (fuzz 2026-11-30).
    """
    if not text.strip():
        raise argparse.ArgumentTypeError("needs a value, not an empty one")
    return text


def _duration(text: str) -> float:
    """Read ``--wait``: a duration in seconds, as ``scripting.parse_duration`` reads one (``100ms``, ``2s``, ``0``)."""
    from termapy.scripting import parse_duration

    try:
        return parse_duration(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from None


def _columns(text: str) -> int:
    """Read ``--term-width``: a positive number of columns (``0`` once printed no table at all)."""
    if not text.isdigit() or int(text) == 0:
        raise argparse.ArgumentTypeError(f"Invalid width: {text} (a positive number of columns)")
    return int(text)


# A print-and-exit flag with an in-app twin: the command that does the same
# job inside a session, which a one-shot runs (registry flag-twins-declared).
# Each flag's help ends with the sentence _same_as builds, and the CLI help
# page's row for the flag says the same.
FLAG_TWINS: dict[str, str] = {
    "--ports": "port.list",
    "--info": "port.chip",
    "--version": "app.ver",
    "--usb": "port.usb",
    "--alive": "app.alive",
    "--stop": "app.stop",
    "--validate-profile": "profile.validate",
}


def _same_as(flag: str) -> str:
    """The sentence that ends a twin flag's help: the in-app command it equals."""
    return f"  Same as -e /{FLAG_TWINS[flag]}, without a session."


# Flags retired, and what does their job now (review 2026-11-26, E17).
RETIRED_FLAGS: dict[str, str] = {
    "--kill": "--stop",
    "--chips": "-e /port.chip.list",
}


class _Parser(argparse.ArgumentParser):
    """termapy's parser: an error is its one line and a pointer to ``--help``."""

    def error(self, message: str) -> NoReturn:
        """End a command line that does not parse: ``termapy: error: <why>``, then where the flags are, exit 2.

        argparse's own error prints the whole usage block first, eight lines
        that bury the one saying what is wrong (Chuck 2026-11-30); the flags
        are a ``--help`` away.  A retired flag it could not read gets
        ``-- did you mean --stop?``.
        """
        words = message.replace(",", " ").split()
        meant = [new for old, new in RETIRED_FLAGS.items() if old in words]
        if meant:
            from termapy.matching import did_you_mean

            message += did_you_mean(meant)
        from termapy.cli_flags import StartupFailure

        sys.stderr.write(f"{self.prog}: error: {message}\n({self.prog} --help lists every flag)\n")
        # The exit carries why, so a -e ... --json run answers with its
        # envelope too (cli_flags.answer_startup_failure).
        raise StartupFailure(2, message)


def build_parser() -> argparse.ArgumentParser:
    """Build the argparse parser.  No side effects; pure construction.

    Published: ``/help.cli`` renders the parser's own help in a session, so
    the command line's help reaches the TUI, the CLI and an MCP client.
    """
    parser = _Parser(
        # Without it argparse names the program after sys.argv[0], which
        # on Windows is the venv launcher: "python.exe ...\Scripts\termapy".
        prog="termapy",
        # The raw formatter keeps the line break; one line would overflow 80 columns.
        description=(
            "A serial terminal that is also a command line for the device:\n"
            "a TUI, a plain CLI, one-shots for scripts and an MCP server for agents."
        ),
        # -h joins the first group below, so no lowercase "options:" heading
        # stands above the Title Case ones.
        add_help=False,
        # No prefix abbreviation: without it, argparse silently expands
        # `--port COM3` to `--ports COM3` (a print-and-exit flag), so a
        # perfectly reasonable-looking invocation lists ports and exits 0
        # instead of doing anything with the command that followed.
        allow_abbrev=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "exit codes (one-shot --exec / --run):\n"
            "  0    success -- the command or script ran and reported success\n"
            "  1    failure -- the command failed, a script line failed, the script ended early\n"
            "       or did not start, could not connect, or config error\n"
            "  2    usage error -- bad arguments (e.g. --run and --exec together)\n"
            "  130  interrupted with Ctrl+C, outside a script (in one, Ctrl+C ends it: 1)"
        ),
    )
    # Five groups, by the job a flag does; the CLI help page's tables use the
    # same five, in the same order (decision 2026-11-20).  argparse prints a
    # group only if it holds an argument; -h is in the first.
    session = parser.add_argument_group(
        "Start a Session",
        "Open the TUI (or --cli, --vt100, --web) on a config or a port, or share ports with --serve.",
    )
    oneshot = parser.add_argument_group(
        "Run One Thing and Exit",
        "A command, a script or a protocol test on a config, without the TUI.",
    )
    settings = parser.add_argument_group(
        "Settings",
        "Shape a CLI run's output: color, how much is said, the table width.",
    )
    machine = parser.add_argument_group(
        "Ask About the Machine (No Session, No Port Opened)",
        "Print and exit; --json makes the answer JSON.",
    )
    sessions = parser.add_argument_group(
        "Running Termapys",
        "The sessions on this machine, from the breadcrumb each keeps.",
    )
    session.add_argument("-h", "--help", action="help", help="Show this help and exit.")
    machine.add_argument(
        "-v",
        "-V",
        "--version",
        action="store_true",
        help="Show the installed version and exit." + _same_as("--version"),
    )
    session.add_argument(
        "config",
        type=_named,
        nargs="?",
        default=None,
        metavar="CONFIG|PORT",
        help="A config by name or path (auto-detects a single .cfg in termapy_cfg/), "
        "else a port: a device name (COM3, /dev/ttyUSB0), a USB serial number or "
        "a URL, opened with its own scratch config, kept beside your other configs",
    )
    session.add_argument(
        "settings",
        type=_named,
        nargs="*",
        metavar="SETTING",
        help="After a port, /port.connect's settings: baud, frame (8N1), "
        "cr|lf|crlf, echo|noecho; saved with the port's scratch config",
    )
    session.add_argument(
        "--cfg-dir",
        type=_named,
        default=None,
        help="Config directory (default: ./termapy_cfg if present, else OS config dir)",
    )
    session.add_argument(
        "-d",
        "--demo",
        action="store_true",
        help="Start with simulated demo device (no hardware needed)",
    )
    session.add_argument(
        "--new",
        type=_named,
        nargs="+",
        default=None,
        # Two metavars render as "NAME PORT [SETTING ...]"; run_new
        # requires the port.
        metavar=("NAME PORT", "SETTING"),
        help="Create config NAME (title NAME) in the config directory "
        "(--cfg-dir; else ./termapy_cfg, made if absent) and "
        "start it connected.  The settings are /port.connect's: PORT, then "
        "baud, frame (8N1 or N81), cr|lf|crlf, echo|noecho; unset ones "
        "default to 115200 8N1.  An existing config asks before its .cfg "
        "is overwritten; its other files are kept.",
    )
    session.add_argument(
        "--board",
        type=_named,
        default=None,
        metavar="BOARD",
        help="Start the starter project for dev board BOARD (e.g. pico): its config "
        "in the config directory (--cfg-dir; else ./termapy_cfg), created on "
        "first use with the attached "
        "board's USB serial number as its port and reused after that.  "
        "/board.list names the boards.",
    )
    oneshot.add_argument(
        "--proto",
        type=_named,
        default=None,
        metavar="NAME",
        help="Run a .pro test script headlessly and write JSON results (no TUI)",
    )
    machine.add_argument(
        "--check",
        action="store_true",
        help="Validate config and print JSON result to stdout (no TUI)",
    )
    session.add_argument(
        "-c",
        "--cli",
        action="store_true",
        help=(
            "Use plain-text mode instead of the TUI (an interactive REPL; --run and -e imply it)"
        ),
    )
    session.add_argument(
        "--vt100",
        action="store_true",
        help=(
            "Raw VT100/ANSI passthrough terminal (no TUI): pipe the device "
            "straight to your terminal so cursor-addressed menus, vi, top, "
            "etc. render. Quit with Ctrl+]."
        ),
    )
    oneshot.add_argument(
        "-r",
        "--run",
        type=_named,
        default=None,
        metavar="SCRIPT",
        help="Run a .run script and exit (CLI mode, implies --cli)",
    )
    oneshot.add_argument(
        "--wait",
        type=_duration,
        default=None,
        metavar="DURATION",
        help=(
            "With -e: how long the device must be quiet to end its reply "
            "(default 500ms; 0 sends and exits).  Goes before -e"
        ),
    )
    oneshot.add_argument(
        "-e",
        "--exec",
        action=_ExecCommand,
        nargs=argparse.REMAINDER,
        default=None,
        metavar="COMMAND",
        dest="exec_cmd",
        help=(
            "Run one command and exit (CLI mode, implies --cli; no color "
            "into a pipe or a file).  The command is the rest of the line, quotes "
            "optional, so -e goes last.  One per invocation: several go "
            "in a .run file (--run)"
        ),
    )
    session.add_argument(
        "--web",
        nargs="?",
        const=(WEB_HOST_DEFAULT, WEB_PORT_DEFAULT),
        default=None,
        type=_web_address,
        metavar="[HOST:]PORT",
        help=(
            "Serve the TUI in a web browser via textual-serve, at "
            f"http://{WEB_HOST_DEFAULT}:{WEB_PORT_DEFAULT}, this machine only, unless "
            "[HOST:]PORT says otherwise: --web 9000 for another port, --web "
            "192.168.1.50 (this machine's network address) to open it from another "
            "computer.  There is no login: anyone who can reach it can drive the port"
        ),
    )
    session.add_argument(
        "--serve",
        # "*", not "+": a bare --serve is answered with the ports to pick from.
        nargs="*",
        default=None,
        metavar="PORT[=TCPPORT]",
        help=(
            "Share serial ports on the network over RFC 2217, with no TUI: each "
            "PORT (a name, a USB serial number, DEMO) on its own TCP port, 2217 "
            "and up unless =TCPPORT says, for a client to open as "
            "rfc2217://HOST:TCPPORT.  Needs --listen.  /app.stop serve stops it"
        ),
    )
    session.add_argument(
        "--detach",
        action="store_true",
        help=(
            "With --serve, run the server in the background, with no window: "
            "it prints its PID and addresses and returns, its output goes to a "
            "file it names, and termapy --stop serve stops it"
        ),
    )
    session.add_argument(
        "--listen",
        default=None,
        type=_listen_host,
        metavar="HOST",
        help=(
            "The address --serve listens on, which it needs: localhost for this "
            "machine only, or this machine's network address (192.168.1.50) to open "
            "the ports to other computers; --serve without it lists them.  There is "
            "no login: anyone who can reach it can drive the ports"
        ),
    )
    sessions.add_argument(
        "--alive",
        action="store_true",
        help=(
            "List the termapys running on this machine: mode, config, port and its "
            "settings, version and what started each." + _same_as("--alive")
        ),
    )
    sessions.add_argument(
        "--stop",
        type=_named,
        nargs="*",
        default=None,
        metavar="TARGET [timeout=DUR]",
        help=(
            "Stop the termapys a TARGET picks -- all, others, a session kind "
            "(the MODE --alive shows: serve, mcp, ...), a PID, a port (COM3) or a "
            "config name -- after a yes, waiting timeout= (default 3s) "
            "for them to leave.  Bare, list them as --alive does." + _same_as("--stop")
        ),
    )
    # One answer for every question, or none: --yes and --no together is a usage error.
    answer = oneshot.add_mutually_exclusive_group()
    answer.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help=(
            "Answer yes to the command line's questions: --stop, --new's overwrite, "
            "and a CLI session's (--cli, -e, --run).  Without it or --no they are "
            "asked at a terminal, else answered no: a pipe never answers.  Not the "
            "TUI's dialogs, and never under --mcp"
        ),
    )
    answer.add_argument(
        "--no",
        action="store_true",
        help=(
            "Answer no to the same questions without asking, even at a terminal, "
            "shown as answered so a log says so.  Not the TUI's dialogs, and never "
            "under --mcp"
        ),
    )
    settings.add_argument(
        "--no-color",
        action="store_true",
        help="Strip ANSI color codes from output (CLI mode)",
    )
    output_level = settings.add_mutually_exclusive_group()
    output_level.add_argument(
        "--silent",
        dest="output_level",
        action="store_const",
        const="silent",
        help="Output level: errors only (use the exit code).",
    )
    output_level.add_argument(
        "-q",
        "--quiet",
        dest="output_level",
        action="store_const",
        const="quiet",
        help="Output level: command results only.",
    )
    # Long only: -v is the version (decision 2026-11-29).
    output_level.add_argument(
        "--verbose",
        dest="output_level",
        action="store_const",
        const="verbose",
        help="Output level: results, data, and progress chatter.",
    )
    settings.add_argument(
        "--term-width",
        type=_columns,
        default=None,
        help="Override terminal width for CLI mode (default: auto-detect)",
    )
    machine.add_argument(
        "-i",
        "--info",
        nargs="?",
        const="*",
        default=None,
        metavar="PORT",
        help="Show serial port chip info and exit (verbose per-port dump). "
        "Optional PORT name (e.g. COM3, /dev/ttyUSB0); "
        "omit for all connected ports." + _same_as("--info"),
    )
    machine.add_argument(
        "-p",
        "--ports",
        nargs="?",
        const="*",
        default=None,
        metavar="PATTERN",
        help="List serial ports one line per port and exit.  "
        "Optional PATTERN shows the ports any field of which contains it "
        "(FTDI, Microchip, a serial number, COM4); a wildcard makes a glob." + _same_as("--ports"),
    )
    machine.add_argument(
        "-w",
        "--watch",
        nargs="?",
        const="ports",
        default=None,
        choices=("ports", "sessions"),
        help="Print changes as events until Ctrl+C.  Bare or ports: the serial ports "
        "(presence, in-use, serial number).  sessions: the running termapys (start, "
        "config, connect, exit) and the commands each runs; --verbose adds what the "
        "device answered and termapy's output, --quiet leaves only the events.",
    )
    machine.add_argument(
        "-u",
        "--usb",
        action="store_true",
        help="Show the whole USB tree -- every hub, device and "
        "interface -- with serial ports marked.  Windows and Linux." + _same_as("--usb"),
    )
    machine.add_argument(
        "-j",
        "--json",
        action="store_true",
        help="Emit JSON: the records instead of a table for --ports, --usb, "
        "--info, --alive and --version; with -e, the command's own --json, "
        "its JSON envelope.",
    )
    machine.add_argument(
        "--validate-profile",
        type=_named,
        default=None,
        metavar="PATH",
        help="Validate a device profile (.json or .toml) against the schema "
        "and exit.  Exit 0 if valid, 1 with errors otherwise." + _same_as("--validate-profile"),
    )
    machine.add_argument(
        "--strict",
        action="store_true",
        help="With --validate-profile: treat compatibility warnings "
        "(unknown fields, non-canonical values) as errors and exit 1. "
        "For CI and pre-commit hooks, where nobody reads warnings.",
    )
    session.add_argument(
        "--mcp",
        action="store_true",
        help="Run as a stdio MCP (Model Context Protocol) server, a preview "
        "that may change in any release.  Stdout "
        "is reserved for protocol frames; session log goes to "
        "<cfg_dir>/<name>.mcp.log.  Requires the 'mcp' extra: "
        "pip install termapy[mcp].",
    )
    session.add_argument(
        "--mcp-verbose",
        action="store_true",
        help="Dev observability for --mcp: tee log events to stderr in real "
        "time.  Stderr is safe (only stdout is the MCP wire); production "
        "users omit this flag for clean stdio.",
    )
    return parser


def _run_validate_profile(path_str: str, strict: bool = False) -> None:
    """Validate a profile file against the schema and exit.

    Exits 0 on valid, 1 with line-numbered errors otherwise.  Lint
    warnings (unknown fields and non-canonical values, which degrade
    per the compatibility policy in docs/profile-spec.md) print to
    stderr; they affect the exit code only under ``--strict``, the
    CI/pre-commit mode where a misspelled field must stop the build
    instead of scrolling by.  Stays Textual-free -- the validator only
    needs ``profile.py`` and optionally ``jsonschema``.
    """
    from termapy.profile import load_profile, validate_profile

    p = Path(path_str)
    if not p.exists():
        print(f"termapy: profile not found: {p}", file=sys.stderr)
        sys.exit(1)
    try:
        profile = load_profile(p)
    except (OSError, ValueError) as e:
        print(f"termapy: parse error: {e}", file=sys.stderr)
        sys.exit(1)
    result = validate_profile(profile)
    for w in result.warnings:
        print(f"  warning: {w}", file=sys.stderr)
    if result.ok and result.warnings and strict:
        print(
            f"FAIL: {p} ({len(result.warnings)} warning(s) escalated by --strict)",
            file=sys.stderr,
        )
        sys.exit(1)
    if result.ok:
        n = len(profile.get("commands", {})) if isinstance(profile, dict) else 0
        suffix = f", {len(result.warnings)} warning(s)" if result.warnings else ""
        print(f"OK: {p} ({n} commands{suffix})")
        sys.exit(0)
    print(f"FAIL: {p}", file=sys.stderr)
    for error in result.errors:
        print(f"  {error}", file=sys.stderr)
    sys.exit(1)


def _flag_confirm(args: argparse.Namespace) -> Callable[[str], bool]:
    """How ``--stop`` and ``--new`` ask: ``cli_flags.terminal_confirm``, the rule a CLI session asks by too."""
    from termapy.cli_flags import can_ask_at_terminal, terminal_confirm

    return terminal_confirm(can_ask_at_terminal(), yes=args.yes, no=args.no)


def _resolve_port_positional(
    args: argparse.Namespace, parser: argparse.ArgumentParser, *, say_reuse: bool
) -> bool:
    """Turn a positional that names a port into its scratch config's path (``cli_flags.run_scratch``).

    A ``.cfg``, ``.run`` or ``.pro`` name, or one ``resolve_config`` finds,
    is left as it is.  Called only for a mode whose positional may be a port
    (``cli_modes.CONFIG_OR_PORT``): ``--check`` and ``--mcp`` read a config
    by name and never make one.  Settings are refused after anything but a
    port.

    Args:
        args: The parsed command line; ``config`` becomes the scratch path.
        parser: Reports a usage error.
        say_reuse: Print the ``Using`` line for a scratch config reused as
            it stands (``cli_flags.run_scratch``).

    Returns:
        True when the positional named a port, which is now its scratch
        config.
    """
    from termapy.folders import FOLDER_EXTS, PROTO, RUN

    target = args.config
    file_types = (".cfg", FOLDER_EXTS[RUN], FOLDER_EXTS[PROTO])
    if target and Path(target).suffix.lower() not in file_types:
        from termapy.config_resolve import resolve_config

        if resolve_config(target) is None:
            from termapy.cli_flags import run_scratch

            args.config = str(
                run_scratch(target, args.settings, usage_error=parser.error, say_reuse=say_reuse)
            )
            return True
    if args.settings:
        parser.error(f"settings follow a port, not a config: {' '.join(args.settings)}")
    return False


def main() -> None:
    """termapy's entry point: ``_main``, with a Ctrl+C nothing else answered ending in one line.

    A frontend answers Ctrl+C once it runs (the CLI prompt, the TUI, MCP,
    ``--serve``); before that, during plugin, config and port loading, it
    reached the top as a traceback and Windows' exit ``0xC000013A``.  Here
    it is one line on stderr and exit 130, the shell's code for an
    interrupt, on every OS (review 2026-11-26, E14).  Cleanup still runs:
    the ``finally`` blocks it passes through.

    A run that cannot start (an unknown config or port, a config that will
    not load, a usage error) ends with ``termapy: <why>`` on stderr, and a
    ``-e ... --json`` run answers with its envelope too, read off what the
    command line said so far (registry ``json-oneshot-always-answers``).
    """
    from termapy.cli_flags import StartupFailure, answer_startup_failure

    args = argparse.Namespace()
    try:
        _main(args)
    except KeyboardInterrupt:
        print("termapy: interrupted", file=sys.stderr)
        sys.exit(130)
    except StartupFailure as failure:
        answer_startup_failure(args, failure.reason)
        raise


def _main(args: argparse.Namespace) -> None:
    """Parse the command line, choose the one mode it runs, and run it.

    The mode and the options it may take are a row of ``cli_modes.MODES``;
    anything else is a usage error the table words (registry
    ``cli-modes-one-table``), so an option is never dropped in silence.
    The print-and-exit modes run Textual-free.

    Args:
        args: The namespace the command line is read into, as it is read,
            so a usage error has what came before it.
    """
    from termapy.cli_flags import fail_startup
    from termapy.cli_modes import NO_POSITIONAL, choose_mode

    parser = build_parser()
    # Intermixed: a flag may sit between the positionals too
    # (`termapy COM3 9600 --quiet 8N1`), which plain parse_args refuses.
    parser.parse_intermixed_args(namespace=args)

    # The environment booleans are read once, at import (env_flags); a
    # value outside the vocabulary is refused here, by name, before any
    # flag or frontend runs -- a message, never a traceback.
    from termapy.env_flags import startup_error

    error = startup_error()
    if error:
        fail_startup(error)

    mode = choose_mode(args, parser)
    port_form = mode.positional != NO_POSITIONAL and _prepare_config(args, parser, mode)
    _run_mode(mode, args, parser, port_form=port_form)


def _prepare_config(args: argparse.Namespace, parser: argparse.ArgumentParser, mode: Mode) -> bool:
    """Settle the config a mode that takes one starts from, before it runs.

    ``--cfg-dir`` first, since every lookup after it reads the folder; then
    the one source ``choose_mode`` allowed: ``--new`` or ``--board`` writes
    or finds its config and hands it on as the positional, and a positional
    port opens its scratch config where the mode may take a port.  Last, a
    positional ``.run`` or ``.pro`` is read by its suffix: a ``.pro`` is the
    protocol script, and a ``.run`` the script where the mode is ``run``,
    else the file that locates the config.

    Returns:
        True when the positional named a port, which is now its scratch
        config.
    """
    from termapy.cli_flags import fail_startup
    from termapy.cli_modes import CONFIG_OR_PORT

    # An -e run says only what it wrote: a config reused as it stands goes
    # unsaid, so a terminal shows the command's output and nothing else
    # (registry oneshot-status-names-writes).
    say_reuse = mode.name != "exec"
    if args.cfg_dir:
        import termapy.config as _cfg_mod

        _cfg_mod.CFG_DIR = args.cfg_dir

    # The overwrite question needs a person: a piped stdin (or --mcp's
    # protocol) answers No rather than losing a line to the prompt.
    if args.new is not None:
        from termapy.cli_flags import run_new

        args.config = str(run_new(args.new, confirm=_flag_confirm(args), usage_error=parser.error))
    if args.board is not None:
        from termapy.cli_flags import run_board

        args.config = str(run_board(args.board, usage_error=parser.error, say_reuse=say_reuse))

    # A positional that names no config names a port: `termapy COM3 9600 8N1`
    # opens that port's scratch config, made at first use and kept.  A config
    # wins the name, as an ssh_config alias does; settings follow a port only.
    # Scratch configs were quick-<port> until 2026-12-17: the old ones take
    # their new name first, before anything counts or opens a config
    # (registry scratch-migration-once).  --demo opens the demo config only,
    # and the folder it names may not exist until the demo makes it.
    if mode.positional == CONFIG_OR_PORT:
        if not args.demo:
            from termapy.config import migrate_quick_configs

            for line in migrate_quick_configs():
                print(f"termapy: {line}", file=sys.stderr)
        if _resolve_port_positional(args, parser, say_reuse=say_reuse):
            return True

    if not args.config:
        return False
    from termapy.folders import FOLDER_EXTS, PROTO, RUN

    ext = Path(args.config).suffix.lower()
    if ext not in (FOLDER_EXTS[RUN], FOLDER_EXTS[PROTO]):
        return False
    if ext == FOLDER_EXTS[RUN] and mode.name == "run":
        args.run, args.config = args.config, None
        return False
    from termapy.config_resolve import infer_config_from_run_file

    script = args.config
    inferred = infer_config_from_run_file(script)
    if not inferred:
        fail_startup(f"cannot infer config from {Path(script).resolve()}")
    args.config = inferred
    if ext == FOLDER_EXTS[PROTO]:
        args.proto = script
    return False


def _run_mode(
    mode: Mode, args: argparse.Namespace, parser: argparse.ArgumentParser, *, port_form: bool
) -> None:
    """Run the mode ``choose_mode`` chose, giving its runner its record and nothing else.

    The record is built from the parsed line by the row's record type, and
    the runner is picked by that type, so ty checks that each runner is
    given exactly what its mode takes (registry ``cli-modes-one-table``).
    A print-and-exit mode exits inside its runner.  The rest import what
    they run here, so a flag that only prints never loads a frontend
    (registry ``flag-paths-light``).

    ``port_form`` says the positional named a port: ``-e`` text for the
    device then goes out with no command system (registry
    ``port-text-sends-raw``).
    """
    from termapy import cli_flags
    from termapy.cli_modes import (
        EXEC_WAIT_S,
        AliveArgs,
        CheckArgs,
        CliArgs,
        ExecArgs,
        InfoArgs,
        McpArgs,
        PortsArgs,
        ProtoArgs,
        RunArgs,
        ServeArgs,
        SessionArgs,
        StopArgs,
        UsbArgs,
        ValidateProfileArgs,
        VersionArgs,
        Vt100Args,
        WatchPortsArgs,
        WatchSessionsArgs,
        WebArgs,
        values_for,
    )

    record: object = mode.record(**values_for(mode.record, args))
    match record:
        case VersionArgs():
            cli_flags.run_version(record)
        case InfoArgs():
            cli_flags.run_info(record)
        case PortsArgs():
            cli_flags.run_ports(record)
        case WatchPortsArgs():
            cli_flags.run_watch(record)
        case WatchSessionsArgs():
            cli_flags.run_watch_sessions(record)
        case UsbArgs():
            cli_flags.run_usb(record)
        case AliveArgs():
            cli_flags.run_alive(record)
        case StopArgs():
            cli_flags.run_stop(record, confirm=_flag_confirm(args))
        case ValidateProfileArgs():
            _run_validate_profile(record.validate_profile, strict=record.strict)
        case ServeArgs():
            # Needs no config and none of the command system, so nothing
            # loads them (registry flag-paths-light).
            cli_flags.run_serve(record, usage_error=parser.error)
        case CheckArgs():
            cli_flags.run_check(record)
        case ProtoArgs():
            # The headless protocol runner: no TUI, but config and plugins.
            from termapy.app import _run_proto_headless

            _run_proto_headless(record)
        case WebArgs():
            # Spawns a subprocess, so the server module loads, not Textual here.
            from termapy.app import _run_web_mode

            _run_web_mode(record)
        case McpArgs():
            # Lazy, so the mcp SDK (and pydantic) loads only for --mcp.
            from termapy.mcp.server import run_mcp_stdio

            run_mcp_stdio(record)
        case ExecArgs():
            wait = EXEC_WAIT_S if record.wait is None else record.wait
            json = cli_flags.oneshot_json(record.exec_cmd, record.json)
            if port_form and not json and record.config:
                # A port and text for the device: sent raw, with no command
                # system (registry port-text-sends-raw).  It exits, unless the
                # text is a command, which runs in full below.
                cli_flags.run_port_send(record.config, record.exec_cmd, wait)
            # --exec is for piping and scripting, where ANSI escapes pollute
            # captured stdout and break grep/awk/jq: it runs without color
            # there.  At a terminal a person reads it, in color as the REPL is,
            # unless --no-color says otherwise (Rich also honors NO_COLOR).
            no_color = record.no_color or not sys.stdout.isatty()
            session = SessionArgs(**record._asdict())._replace(no_color=no_color, wait=wait)
            _run_session(session, start="cli")
        case RunArgs():
            _run_session(SessionArgs(**record._asdict()), start="cli")
        case CliArgs():
            # --cli starts the CLI; a session no flag chose starts what its
            # config's default_ui names.
            start = "cli" if mode.name == "cli" else None
            _run_session(SessionArgs(**record._asdict()), start=start)
        case Vt100Args():
            _run_session(SessionArgs(config=record.config, demo=record.demo), start="vt100")
        case _:
            raise AssertionError(f"no runner for mode {mode.name}")


def _first_frontend(session: SessionArgs) -> str:
    """The frontend a session no flag chose starts in: its config's ``default_ui``, else the TUI.

    A best-effort peek at the config: any failure is the TUI, whose own load
    of the same config then says what is wrong.
    """
    from termapy.config import load_config
    from termapy.config_resolve import find_config, resolve_config
    from termapy.defaults import UI_MODES

    peeked = None
    try:
        if session.demo:
            pass  # the demo starts in the TUI
        elif session.config:
            path = resolve_config(session.config)
            if path:
                peeked = load_config(path)
        else:
            path, _ = find_config()
            if path:
                peeked = load_config(path)
    except (OSError, ValueError):
        # OSError: config file missing / permission denied.
        # ValueError: json.JSONDecodeError is a ValueError subclass.
        pass
    frontend = (peeked or {}).get("default_ui", "tui")
    return frontend if frontend in UI_MODES else "tui"


def _run_session(session: SessionArgs, *, start: str | None) -> None:
    """Run a session's frontends: the CLI, the VT100 passthrough or the TUI, switching as asked.

    ``start`` is the frontend the mode names (``-e``, ``--run`` and ``--cli``
    the CLI, ``--vt100`` the passthrough); None reads the config's
    ``default_ui``.  ``/app.cli``, ``/app.tui`` and ``/app.vt100`` switch
    between them: a frontend that hands the session on returns a ``Switch``,
    and the next one starts on the config it names.  ``_run_cli_mode`` is
    Textual-free; ``_run_tui_mode`` is imported only when the TUI runs.
    """
    from termapy.cli_modes import TuiArgs, Vt100Args

    frontend = start or _first_frontend(session)
    previous: str | None = None
    vt100_demo = False
    while True:
        if frontend == "cli":
            from termapy.cli import _run_cli_mode

            switch = _run_cli_mode(session)
        elif frontend == "vt100":
            from termapy.vt100 import run_vt100_mode

            # Entered from the TUI (/app.vt100, /demo.vt100), Ctrl-] returns
            # to the TUI; launched with --vt100, it quits.
            switch = run_vt100_mode(
                Vt100Args(config=session.config, demo=session.demo),
                return_to="tui" if previous == "tui" else None,
                vt100_demo=vt100_demo,
            )
        elif frontend == "tui":
            from termapy.app import _run_tui_mode

            switch = _run_tui_mode(
                TuiArgs(config=session.config, demo=session.demo, output_level=session.output_level)
            )
        else:
            return
        if switch is None:
            return
        from termapy import diag_log

        diag_log.info("frontend switch: %s -> %s", frontend, switch.to)
        previous, frontend, vt100_demo = frontend, switch.to, switch.vt100_demo
        # The config goes on; a script, a one-shot and the demo's setup do not run again.
        session = session._replace(config=switch.config, exec_cmd=None, run=None, demo=False)
