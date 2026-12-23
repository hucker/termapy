"""The id sources a test's ``rule`` marker may name, the marker index, and the checks that keep them honest.

A test that pins a rule says so with ``@pytest.mark.rule("<id>")``: one marker
per rule, ``pytestmark`` for a whole module.  The id is a row of the rule
registry (``docs/rules.md``) or a requirement of the product spec
(``SPEC.md``), the two rows of :data:`SOURCES`.  ``conftest.py`` refuses a
marker that names nothing at collection and runs the tests of one id under
``--rule``; ``test_architecture.py`` checks the reverse, that every test a
registry row names carries the row's marker.  ``docs/traceability.md`` is the
process and the plan.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DOCS = REPO / "docs"
TESTS = REPO / "tests"

MARKER = "rule"
RULE_ID = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)+$")
# A SPEC.md requirement: PREFIX-MNEMONIC, bold at the start of a bullet.
SPEC_ID = re.compile(r"^[A-Z]{2,5}-[A-Z]+$")
SPEC_ROW = re.compile(r"^- \*\*([A-Z]{2,5}-[A-Z]+)\*\* (.+)$")
# A registry row names a test function, a Test class or a test file.
TEST_REF = re.compile(r"\btest_\w+(?:\.py)?|\bTest[A-Z]\w*")
PROBE_REF = re.compile(r"probe `([\w.]+)`")


# ── Id sources ────────────────────────────────────────────────────────────────


def registry_rows(text: str) -> list[dict[str, str]]:
    """The registry table's data rows, each a dict keyed by the header cells."""
    rows: list[dict[str, str]] = []
    header: list[str] | None = None
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip().strip("`") for cell in line.strip().strip("|").split("|")]
        if header is None:
            header = [cell.lower() for cell in cells]
            continue
        if all(set(cell) <= set("-: ") for cell in cells):
            continue  # the separator row
        rows.append(dict(zip(header, cells, strict=False)))
    return rows


def registry_ids(text: str) -> set[str]:
    """The ids of a rule registry's rows."""
    return {row.get("id", "") for row in registry_rows(text)}


def spec_requirements(text: str) -> list[tuple[str, str]]:
    """``(id, text)`` of every SPEC.md requirement, in the file's order, its wrapped lines joined.

    A wrapped line is indented under its bullet; any other line ends the
    requirement, so the next bullet's lines never join it.
    """
    rows: list[tuple[str, str]] = []
    joining = False
    for line in text.splitlines():
        match = SPEC_ROW.match(line)
        if match:
            rows.append((match.group(1), match.group(2).strip()))
            joining = True
        elif joining and line.startswith("  ") and line.strip():
            rid, body = rows[-1]
            rows[-1] = (rid, f"{body} {line.strip()}")
        else:
            joining = False
    return rows


# A rule's statement names the requirements it exists for: "Serves `ENV-OS`."
SERVES = re.compile(r"\bServes ([^.]*)\.")
SERVED_ID = re.compile(r"`([A-Z]{2,5}-[A-Z]+)`")


def rule_serves(text: str) -> dict[str, set[str]]:
    """Each rule registry row that serves a SPEC.md requirement, with the ids its ``Serves`` sentence names.

    The link runs from the architecture to the product: a rule says which user
    promise it keeps, so a change that breaks the rule names the promise at risk.
    """
    found: dict[str, set[str]] = {}
    for row in registry_rows(text):
        for match in SERVES.finditer(row.get("statement", "")):
            ids = set(SERVED_ID.findall(match.group(1)))
            if ids:
                found.setdefault(row.get("id", ""), set()).update(ids)
    return found


def spec_ids(text: str) -> set[str]:
    """The ids of SPEC.md's requirements."""
    return {rid for rid, _ in spec_requirements(text)}


@dataclass(frozen=True)
class IdSource:
    """A document whose ids a ``rule`` marker may name.

    ``what`` says what one of its ids is, in a refusal.
    """

    path: Path
    what: str
    parse: Callable[[str], set[str]]

    def ids(self) -> set[str]:
        """Every id the document holds today."""
        return self.parse(self.path.read_text(encoding="utf-8"))


SOURCES: tuple[IdSource, ...] = (
    IdSource(DOCS / "rules.md", "a rule registry row", registry_ids),
    IdSource(REPO / "SPEC.md", "a SPEC.md requirement", spec_ids),
)


def known_ids() -> dict[str, str]:
    """Every id a marker may name, each with what it is (its source's ``what``)."""
    found: dict[str, str] = {}
    for source in SOURCES:
        for rule_id in source.ids():
            found.setdefault(rule_id, source.what)
    return found


def marker_problems(
    marked: Iterable[tuple[str, tuple[object, ...]]],
    ids: Collection[str],
) -> list[str]:
    """One line per ``rule`` marker that names nothing.

    ``marked`` pairs a test's name with one marker's arguments; a marker takes
    exactly one argument, a known id.
    """
    problems: list[str] = []
    for name, args in marked:
        if len(args) != 1 or not isinstance(args[0], str):
            problems.append(f"{name}: rule() takes one id, got {args!r}")
        elif args[0] not in ids:
            problems.append(f"{name}: unknown rule id {args[0]!r}")
    return problems


# ── The marker index ──────────────────────────────────────────────────────────
#
# Read from the source with ``ast``, never by importing a test module, so the
# guards see every test file the same way pytest's collection
# does and need no fixtures to do it.


@dataclass
class MarkIndex:
    """Every test under tests/ with the rule ids in effect on it, by function, class and file name.

    A name shared by tests in two files maps to the union of their ids, so a
    row that names it is satisfied when any of them carries the marker.
    ``markers`` is every ``rule`` marker literal with where it stands and its
    arguments, for the check that each names a known id; ``problems`` is a
    shape that reads as marked but is not: a second ``pytestmark`` assignment,
    which replaces the first at import.
    """

    functions: dict[str, set[str]] = field(default_factory=dict)
    classes: dict[str, set[str]] = field(default_factory=dict)
    files: dict[str, set[str]] = field(default_factory=dict)
    markers: list[tuple[str, tuple[object, ...]]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def rule_calls(expr: ast.expr) -> list[tuple[object, ...]]:
    """The argument tuples of every ``pytest.mark.rule(...)`` in ``expr``, a call or a list of them."""
    found: list[tuple[object, ...]] = []
    for call in expr.elts if isinstance(expr, ast.List) else [expr]:
        if (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == MARKER
            and isinstance(call.func.value, ast.Attribute)
            and call.func.value.attr == "mark"
        ):
            found.append(
                tuple(arg.value if isinstance(arg, ast.Constant) else "<expr>" for arg in call.args)
            )
    return found


def ids_named(calls: list[tuple[object, ...]]) -> set[str]:
    """The ids well-formed ``rule`` calls name; a malformed one names nothing and is reported elsewhere."""
    return {args[0] for args in calls if len(args) == 1 and isinstance(args[0], str)}


def index_module(tree: ast.Module, rel: str, index: MarkIndex) -> None:
    """Add one test module's tests to ``index``."""
    module_ids: set[str] = set()
    assignments = 0
    for node in tree.body:
        is_pytestmark = isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "pytestmark" for target in node.targets
        )
        if is_pytestmark:
            assert isinstance(node, ast.Assign)
            assignments += 1
            calls = rule_calls(node.value)
            index.markers.extend((rel, args) for args in calls)
            module_ids.update(ids_named(calls))
    if assignments > 1:
        index.problems.append(
            f"{rel}: {assignments} pytestmark assignments; only the last applies, so merge "
            "them into one list"
        )
    index.files[rel] = module_ids

    def walk(body: list[ast.stmt], inherited: set[str], prefix: str) -> None:
        for node in body:
            is_test = isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
                node.name.startswith("test")
            )
            is_class = isinstance(node, ast.ClassDef) and node.name.startswith("Test")
            if not (is_test or is_class):
                continue
            assert isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            calls = [args for decorator in node.decorator_list for args in rule_calls(decorator)]
            qualname = f"{prefix}{node.name}"
            index.markers.extend((f"{rel}::{qualname}", args) for args in calls)
            own = ids_named(calls)
            if isinstance(node, ast.ClassDef):
                index.classes.setdefault(node.name, set()).update(inherited | own)
                walk(node.body, inherited | own, f"{qualname}.")
            else:
                index.functions.setdefault(node.name, set()).update(inherited | own)

    walk(tree.body, set(module_ids), "")


def index_tests(tests_dir: Path = TESTS) -> MarkIndex:
    """Index every test module under ``tests_dir``."""
    index = MarkIndex()
    for path in sorted(tests_dir.rglob("test_*.py")):
        index_module(ast.parse(path.read_text(encoding="utf-8")), path.name, index)
    return index
