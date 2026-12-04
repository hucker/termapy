"""The CLI's interactive prompt: prompt_toolkit history, completion and session.

Everything in the plain-text CLI that needs prompt_toolkit lives here, and
``CLITerminal`` imports this module only when it builds an interactive
prompt.  prompt_toolkit costs ~0.2 s to import, so keeping it out of
``termapy.cli`` means a one-shot (``termapy --cli -e ...`` or ``--run``),
which never shows a prompt, does not pay for one.  No Textual dependency.
"""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

from prompt_toolkit import PromptSession
from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.history import History

from termapy.history_nav import read_history, record_history

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Iterable

    from prompt_toolkit.completion import CompleteEvent
    from prompt_toolkit.document import Document

    from termapy.repl import ReplEngine


class PlainFileHistory(History):
    """prompt_toolkit's view of the config's history file, read and written by ``history_nav``.

    The TUI and the CLI share one file per config, so both go through
    ``history_nav.read_history`` and ``record_history`` (registry
    ``history-one-mechanism``): every line the prompt accepts, typed or
    pasted, is written as it is entered, and the file is read again at
    every prompt, so a line another session entered meanwhile is one Up
    away.  These are prompt_toolkit's public ``History`` methods; its own
    cache of loaded lines is never used.
    """

    def __init__(self, filename: str) -> None:
        self.filename = filename
        super().__init__()

    async def load(self) -> AsyncGenerator[str]:
        """The history, newest first; prompt_toolkit asks again at every prompt."""
        for line in self.load_history_strings():
            yield line

    def get_strings(self) -> list[str]:
        """The history, oldest first."""
        return read_history(self.filename)

    def append_string(self, string: str) -> None:
        """Record a line the prompt accepted."""
        self.store_string(string)

    def load_history_strings(self) -> Iterable[str]:
        """The history, newest first (prompt_toolkit's contract)."""
        return reversed(read_history(self.filename))

    def store_string(self, string: str) -> None:
        """Write one entered line to the file."""
        record_history(self.filename, [string])


def _menu_rows_for_terminal() -> int:
    """Scale the completion-dropdown row reservation to terminal height.

    Prompt-toolkit reserves rows below the prompt for the completion
    dropdown, which appears as a visible empty band when idle.  Tall
    terminals can afford a generous dropdown; very short ones should
    give up completion entirely before the band eats half the
    screen.

      - height >= 40 rows  -> 8 rows  (the prompt-toolkit default)
      - height >= 10 rows  -> 4 rows  (still scannable, smaller gap)
      - height < 10 rows   -> 0 rows  (no dropdown, no gap)

    Read once at PromptSession construction; prompt-toolkit caches the
    value internally.
    """
    try:
        lines = shutil.get_terminal_size().lines
    except (OSError, ValueError):
        return 4
    if lines >= 40:
        return 8
    if lines >= 10:
        return 4
    return 0


class _TermapyCompleter(Completer):
    """Tab completer for REPL commands, device commands, and data-folder files."""

    def __init__(self, repl: ReplEngine, prefix: str) -> None:
        self._repl = repl
        self._prefix = prefix

    def get_completions(  # noqa: ARG002 -- prompt_toolkit interface
        self, document: Document, complete_event: CompleteEvent
    ) -> Iterable[Completion]:
        """Yield completions for the current input."""
        line = document.text

        # The first argument of a command that declares its folder
        # (Command.files): the folder's files, newest first.
        file_arg = self._repl.complete_file_arg(line)
        if file_arg is not None:
            start, names = file_arg
            for name in names:
                yield Completion(name, start_position=start - len(line))
            return

        # REPL command completion
        if line.startswith(self._prefix):
            for name in sorted(self._repl.commands):
                full = f"{self._prefix}{name}"
                if full.startswith(line):
                    yield Completion(full, start_position=-len(line))
            return

        # Device command completion -- pulls from the active profile's
        # commands dict.
        active = self._repl.ctx.ns("active_profile")
        profile_cmds = active.get("commands") if isinstance(active, dict) else None
        if isinstance(profile_cmds, dict) and profile_cmds:
            for name in sorted(profile_cmds):
                if name.lower().startswith(line.lower()):
                    yield Completion(name, start_position=-len(line))


def build_session(
    repl: ReplEngine, prefix: str, history_path: str, *, completion: bool = True
) -> PromptSession:
    """The CLI's prompt: shared plain-text history, and with ``completion`` tab completion and suggestions.

    With ``completion`` off (``cli_completion``, ``/term.completion off``)
    the prompt keeps its history and line editing and drops the completer,
    the suggestions and the dropdown's reserved rows.  It is still a
    prompt_toolkit session: the CLI's loop runs under ``patch_stdout`` once
    one exists, and a plain ``input()`` inside it takes no keys on Windows
    (found 2026-11-19).

    Args:
        repl: The engine whose commands, profile and folders complete.
        prefix: The REPL command prefix (``/``).
        history_path: The per-config history file, shared with the TUI.
        completion: Whether to complete, suggest and reserve the dropdown.
    """
    return PromptSession(
        history=PlainFileHistory(history_path),
        completer=_TermapyCompleter(repl, prefix) if completion else None,
        auto_suggest=AutoSuggestFromHistory() if completion else None,
        # The space kept below the prompt for the completion dropdown shows as
        # an empty band, so it scales with the terminal's height.  Read once:
        # prompt_toolkit takes it at construction.
        reserve_space_for_menu=_menu_rows_for_terminal() if completion else 0,
    )
