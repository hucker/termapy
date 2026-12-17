"""The help pages, the Markdown under ``help/``, read as text for a reader with no browser.

``/help.open`` sends a page to a browser.  An agent over MCP, or a terminal
with no desktop, reads it here instead (``/help.page``), and MCP's
``draft_profile`` prompt embeds one.  The wheel ships the Markdown for this
(``pyproject.toml``, ``wheel-exclude``).

A heading inside a fenced code block is code, not a heading: a ``.run``
example's ``# Title`` comment starts no section.  A line that is only an
image is dropped, since neither an agent nor a terminal can show it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cached_property
from importlib.resources import files
from pathlib import Path

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_IMAGE_LINE = re.compile(r"^\s*!\[[^\]]*\]\([^)]*\)\s*$")


def help_folder() -> Path:
    """The folder the help pages live in: the source tree's, or the installed package's."""
    return Path(str(files("termapy").joinpath("help")))


@dataclass(frozen=True)
class Heading:
    """One heading of a page: its level (``#`` is 1), its text as written, the line it is on."""

    level: int
    text: str
    line: int


@dataclass(frozen=True)
class HelpPage:
    """One help page: its name (the file's stem) and its lines, image-only lines dropped."""

    name: str
    lines: tuple[str, ...]

    @cached_property
    def headings(self) -> tuple[Heading, ...]:
        """The page's headings in order, skipping a ``#`` line inside a fenced code block."""
        found = []
        in_fence = False
        for index, line in enumerate(self.lines):
            if _FENCE.match(line):
                in_fence = not in_fence
                continue
            match = None if in_fence else _HEADING.match(line)
            if match:
                found.append(Heading(len(match.group(1)), match.group(2), index))
        return tuple(found)

    @property
    def title(self) -> str:
        """The page's first top-level heading, or its name when it has none."""
        return next((heading.text for heading in self.headings if heading.level == 1), self.name)

    @property
    def sections(self) -> list[str]:
        """The headings below the title, in order: what ``section`` can find."""
        return [heading.text for heading in self.headings if heading.level > 1]

    @property
    def text(self) -> str:
        """The whole page."""
        return "\n".join(self.lines).strip()

    def section(self, word: str) -> tuple[str, str] | None:
        """The first section whose heading holds ``word`` (any case): its heading and its text.

        A section runs from its heading to the next heading at its level or
        above, so a ``##`` section keeps its ``###`` parts.  None when no
        heading holds the word.
        """
        wanted = word.casefold()
        headings = [heading for heading in self.headings if heading.level > 1]
        for heading in headings:
            if wanted in heading.text.casefold():
                end = next(
                    (
                        later.line
                        for later in self.headings
                        if later.line > heading.line and later.level <= heading.level
                    ),
                    len(self.lines),
                )
                return heading.text, "\n".join(self.lines[heading.line : end]).strip()
        return None


def page_names() -> list[str]:
    """The help pages there are, by name, sorted."""
    return sorted(path.stem for path in help_folder().glob("*.md"))


def read_page(name: str) -> HelpPage | None:
    """The page named ``name`` (any case, with or without ``.md``), or None when there is none."""
    wanted = name.strip().removesuffix(".md").casefold()
    for stem in page_names():
        if stem.casefold() == wanted:
            text = (help_folder() / f"{stem}.md").read_text(encoding="utf-8")
            lines = tuple(line for line in text.splitlines() if not _IMAGE_LINE.match(line))
            return HelpPage(stem, lines)
    return None
