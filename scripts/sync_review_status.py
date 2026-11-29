"""Regenerate each review's status ledger from the marks in its Addenda.

A review in ``docs/review/`` is frozen once merged: what became of a finding
goes in a dated entry under its ``## Addenda`` (``docs/review/index.md``,
Conventions).  The ledger beside it, ``<review>.status.md``, is the generated
view: one row per finding, its resolution read from those entries.  An entry
is headed ``- **<date>, branch `<branch>`:**`` (or ``- **<date>:**``) and
marks a finding with its id and ``FIXED``, ``PARTLY FIXED`` or ``AS-IS``
(``F21 FIXED``); a finding no entry marks is open, and a mark that names no
finding is an error.  ``tests/test_review_status_sync.py`` fails when a
ledger is stale or hand-edited::

    uv run python scripts/sync_review_status.py          # rewrite
    uv run python scripts/sync_review_status.py --check  # exit 1 when stale

Only the reviews in ``REVIEWS`` have a ledger: older ones record their
dispositions in a looser form these marks would misread.  Stdlib only.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
REVIEW_DIR = REPO_ROOT / "docs" / "review"

#: The reviews whose Addenda mark their findings, oldest first.
REVIEWS = ("2026-11-26-v0.82.1-fable-5.1.md",)

_FINDING_ROW = re.compile(r"^\| ([A-Z]\d{1,2}) \|")
_ENTRY_HEAD = re.compile(r"^- \*\*(\d{4}-\d{2}-\d{2})(?:, branch `([^`]+)`)?:\*\*", re.MULTILINE)
_MARK = re.compile(r"\b([A-Z]\d{1,2})\s+(PARTLY\s+FIXED|FIXED|AS-IS)\b")
_UNESCAPED_PIPE = re.compile(r"(?<!\\)\|")

# How much of a finding's text a ledger row shows: three or four lines in a preview.
_SUMMARY_CHARS = 220


@dataclass
class Finding:
    """One graded row of a review, and what its Addenda say became of it."""

    id: str
    severity: str
    text: str
    fixed: list[str] = field(default_factory=list)
    partly: list[str] = field(default_factory=list)
    as_is: list[str] = field(default_factory=list)

    @property
    def state(self) -> str:
        """``closed``, ``partly closed``, ``as-is`` or ``open``."""
        if self.fixed:
            return "closed"
        if self.partly:
            return "partly closed"
        return "as-is" if self.as_is else "open"

    def resolution(self) -> str:
        """The ledger's Resolution cell."""
        if self.fixed:
            text = "closed in " + ", ".join(f"`{where}`" for where in self.fixed)
            if self.partly:
                text += " (partly in " + ", ".join(f"`{where}`" for where in self.partly) + ")"
            return text
        if self.partly:
            return (
                "partly closed in "
                + ", ".join(f"`{where}`" for where in self.partly)
                + "; the rest open"
            )
        if self.as_is:
            return "as-is (" + ", ".join(self.as_is) + ")"
        return "open"


def _summary(text: str) -> str:
    """``text`` cut at a word near ``_SUMMARY_CHARS``, its code spans whole."""
    if len(text) <= _SUMMARY_CHARS:
        return text
    cut = text[:_SUMMARY_CHARS].rsplit(" ", 1)[0]
    if cut.count("`") % 2:
        cut = cut[: cut.rfind("`")].rstrip()
    return cut + " ..."


def findings(review: Path) -> tuple[str, list[Finding]]:
    """The review's title and its findings, in the order the body grades them, with their marks.

    Raises:
        ValueError: An addendum marks an id that is no finding.
    """
    text = review.read_text(encoding="utf-8")
    body, _, rest = text.partition("\n## Addenda")
    addenda = rest.partition("\n## ")[0]
    title = body.splitlines()[0].lstrip("# ").strip()
    rows: dict[str, Finding] = {}
    for line in body.splitlines():
        if _FINDING_ROW.match(line):
            cells = [cell.strip() for cell in _UNESCAPED_PIPE.split(line)[1:-1]]
            rows[cells[0]] = Finding(cells[0], cells[1], cells[3])
    heads = list(_ENTRY_HEAD.finditer(addenda))
    for number, head in enumerate(heads):
        end = heads[number + 1].start() if number + 1 < len(heads) else len(addenda)
        where = head.group(2) or head.group(1)
        for mark in _MARK.finditer(addenda[head.end() : end]):
            finding = rows.get(mark.group(1))
            if finding is None:
                raise ValueError(
                    f"{review.name}: an addendum marks {mark.group(1)}, which is no finding"
                )
            verdict = " ".join(mark.group(2).split())
            places = {
                "FIXED": finding.fixed,
                "PARTLY FIXED": finding.partly,
                "AS-IS": finding.as_is,
            }[verdict]
            if where not in places:
                places.append(where)
    return title, list(rows.values())


def render(review: Path) -> str:
    """The ledger for ``review``."""
    title, rows = findings(review)
    counts = {
        state: sum(row.state == state for row in rows)
        for state in ("open", "closed", "partly closed", "as-is")
    }
    lines = [
        f"# Status: {title}",
        "",
        f"Generated from the Addenda of [the review]({review.name}) by `scripts/sync_review_status.py`;",
        "do not edit. A fix records itself in an addendum (`F21 FIXED`, `F20 PARTLY FIXED`,",
        "`F13 AS-IS`) and this file follows: run the script after writing one. A branch named here",
        "may not be merged yet.",
        "",
        f"{counts['open']} open, {counts['closed']} closed, {counts['partly closed']} partly closed, "
        f"{counts['as-is']} as-is, of {len(rows)} findings.",
        "",
        "| Id | Sev / kind | Finding | Resolution |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| {row.id} | {row.severity} | {_summary(row.text)} | {row.resolution()} |" for row in rows
    ]
    return "\n".join(lines) + "\n"


def ledger_path(review: Path) -> Path:
    """Where ``review``'s ledger lives: beside it, ``<stem>.status.md``."""
    return review.with_name(f"{review.stem}.status.md")


def main(argv: list[str] | None = None) -> int:
    """Rewrite every ledger, or with ``--check`` report the stale ones; 0 when none is stale."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 when a ledger is stale")
    args = parser.parse_args(argv)
    stale = []
    for name in REVIEWS:
        review = REVIEW_DIR / name
        target = ledger_path(review)
        wanted = render(review)
        current = target.read_text(encoding="utf-8") if target.exists() else ""
        if current == wanted:
            print(f"{target.relative_to(REPO_ROOT)} is in sync")
            continue
        stale.append(target)
        if not args.check:
            target.write_text(wanted, encoding="utf-8", newline="\n")
            print(f"{target.relative_to(REPO_ROOT)} updated")
    if args.check and stale:
        for target in stale:
            print(
                f"{target.relative_to(REPO_ROOT)} is stale: run scripts/sync_review_status.py",
                file=sys.stderr,
            )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
