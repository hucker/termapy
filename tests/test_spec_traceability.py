"""SPEC.md and the tests agree: each requirement is tested or says why not, and the matrix is current.

``SPEC.md`` is the product spec, one row of the id sources in
``tests/traceability.py``; a test traces to a requirement with the same
``@pytest.mark.rule("<ID>")`` marker that traces it to a rule.  Collection
already refuses a marker that names nothing; these checks cover the rest:
each requirement has a tagged test or a reason in :data:`UNTESTED`, and
``TRACEABILITY.md`` matches what the parse makes.

Regenerate the matrix after changing SPEC.md or a requirement's tests::

    uv run python tests/test_spec_traceability.py
"""

from __future__ import annotations

import ast

import pytest
from traceability import DOCS, REPO, SPEC_ID, TESTS, index_tests, rule_serves, spec_requirements

SPEC = REPO / "SPEC.md"
MATRIX = REPO / "TRACEABILITY.md"

# A requirement no test traces to, with the reason.  It only shrinks: the fix
# for a newly untested requirement is a test, and a requirement that gains one
# leaves this table in the same change.
UNTESTED: dict[str, str] = {
    "ENV-OS": "no one test can run on three OSes; rule cross-platform-stack guards the stack and the CI matrix that do",
}

# A requirement's prefix, with the area's name, for the matrix's headings.
AREAS: dict[str, str] = {
    "ENV": "Assumptions & constraints",
    "REC": "Recording",
    "CFG": "Configs",
    "CAP": "Captures",
    "LOG": "Session log",
    "BOARD": "Boards",
    "SPEED": "Speed test",
    "NFR": "Non-functional",
}


def _requirements() -> list[tuple[str, str]]:
    """SPEC.md's requirements, ``(id, text)`` in the file's order."""
    return spec_requirements(SPEC.read_text(encoding="utf-8"))


def _tests_by_id() -> dict[str, list[str]]:
    """Each SPEC.md id with the names of the tests that carry its marker, sorted."""
    ids = {rid for rid, _ in _requirements()}
    found: dict[str, set[str]] = {}
    for name, marked in index_tests().functions.items():
        for rid in marked & ids:
            found.setdefault(rid, set()).add(name)
    return {rid: sorted(names) for rid, names in found.items()}


def _rules_by_id() -> dict[str, list[str]]:
    """Each SPEC.md id with the rules of docs/rules.md that say they serve it, sorted."""
    found: dict[str, set[str]] = {}
    for rule, ids in rule_serves((DOCS / "rules.md").read_text(encoding="utf-8")).items():
        for rid in ids:
            found.setdefault(rid, set()).add(rule)
    return {rid: sorted(rules) for rid, rules in found.items()}


def _expected_failures() -> set[str]:
    """The names of the tests marked ``xfail``: a requirement they trace to is not met yet."""
    names: set[str] = set()
    for path in TESTS.glob("test_*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.FunctionDef) and any(
                "mark.xfail" in ast.unparse(decorator) for decorator in node.decorator_list
            ):
                names.add(node.name)
    return names


def render_matrix() -> str:
    """The SPEC.md id to tests and rules matrix, as Markdown."""
    requirements = _requirements()
    tests = _tests_by_id()
    rules = _rules_by_id()
    failing = _expected_failures()
    tested = sum(1 for rid, _ in requirements if tests.get(rid))
    unmet = sum(1 for rid, _ in requirements if failing & set(tests.get(rid, [])))
    out = [
        "# Traceability matrix",
        "",
        "> Generated from `SPEC.md` and `tests/` by `tests/test_spec_traceability.py`.",
        "> Do not edit it by hand. Regenerate it with",
        "> `uv run python tests/test_spec_traceability.py`.",
        "",
        f"**{len(requirements)} requirements: {tested} tested, "
        f"{len(requirements) - tested} not tested** (the reasons are in `UNTESTED`). "
        f"**{unmet} not met yet**: a test marked `xfail` shows the requirement failing today.",
        "",
        "Rules are the rows of `docs/rules.md` whose statement says it serves the requirement:",
        "the architecture that keeps the promise, each rule with its own guard.",
    ]
    area = ""
    for rid, text in requirements:
        prefix = rid.split("-")[0]
        if prefix != area:
            area = prefix
            out += [
                "",
                f"## {prefix}: {AREAS.get(prefix, prefix)}",
                "",
                "| Requirement | Behavior | Tests | Rules |",
                "| --- | --- | --- | --- |",
            ]
        names = tests.get(rid)
        cell = (
            ", ".join(f"`{name}`" + (" (not met yet)" if name in failing else "") for name in names)
            if names
            else f"not tested: {UNTESTED.get(rid, '')}"
        )
        behavior = text.replace("|", "\\|")
        served = ", ".join(f"`{rule}`" for rule in rules.get(rid, []))
        out.append(f"| **{rid}** | {behavior} | {cell} | {served} |")
    return "\n".join(out) + "\n"


@pytest.mark.rule("spec-traced")
def test_each_id_is_well_formed_and_used_once():
    """A requirement id is PREFIX-MNEMONIC in capitals, and no two requirements share one."""
    # Arrange
    ids = [rid for rid, _ in _requirements()]

    # Act
    bad = [rid for rid in ids if not SPEC_ID.match(rid)]
    repeated = sorted({rid for rid in ids if ids.count(rid) > 1})

    # Assert
    assert len(ids) > 10, "SPEC.md yields its requirements"
    assert (bad, repeated) == ([], []), "fix the id in SPEC.md; an id is never reused"
    assert set(AREAS) >= {rid.split("-")[0] for rid in ids}, (
        "a new area's prefix gets a name in AREAS"
    )


@pytest.mark.rule("spec-traced")
def test_each_requirement_is_tested_or_says_why_not():
    """Each requirement has a tagged test or a reason in UNTESTED, never both and never neither."""
    # Arrange
    ids = {rid for rid, _ in _requirements()}
    tested = set(_tests_by_id())

    # Act
    neither = sorted(ids - tested - set(UNTESTED))
    both = sorted(tested & set(UNTESTED))
    stale = sorted(set(UNTESTED) - ids)

    # Assert
    assert neither == [], (
        "tag a test with @pytest.mark.rule(ID); a reason in UNTESTED is the last resort"
    )
    assert both == [], "the requirement is tested now: take it out of UNTESTED"
    assert stale == [], "SPEC.md has no such requirement: take it out of UNTESTED"


@pytest.mark.rule("spec-traced")
def test_each_served_id_is_a_requirement():
    """A rule that says it serves a requirement names one SPEC.md holds."""
    # Arrange
    ids = {rid for rid, _ in _requirements()}

    # Act
    unknown = sorted(rid for rid in _rules_by_id() if rid not in ids)

    # Assert
    assert unknown == [], "a rule's Serves sentence names a requirement SPEC.md does not hold"


@pytest.mark.rule("spec-traced")
def test_the_matrix_is_current():
    """TRACEABILITY.md is what the parse makes today."""
    # Arrange
    expected = render_matrix()

    # Act
    actual = MATRIX.read_text(encoding="utf-8") if MATRIX.exists() else ""

    # Assert
    assert actual == expected, "regenerate it: uv run python tests/test_spec_traceability.py"


if __name__ == "__main__":
    MATRIX.write_text(render_matrix(), encoding="utf-8", newline="\n")
    print(f"wrote {MATRIX.relative_to(REPO)}")
