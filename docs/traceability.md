# Traceability

**Status: experimental.** Traceability is new (2026-11-08): the marker and the
id sources may change shape as requirement documents join. Two sources are
traced today: the rule registry and, since 2026-12-23, the user requirements
in [`SPEC.md`](../SPEC.md). A marker on a rule is an entry point, never a
coverage claim; a requirement's coverage is checked (below). A rule that
keeps a requirement says so ("Serves `ENV-OS`."), and the matrix shows the
link.

The whole process is a work in progress. It is the owner's proposed
practice for small teams that build with AI; `SPEC.md` section 7 says
more.

How a test says what it pins, and where that is going. The first half is what
runs today; the second is the plan, and says so.

## Today: a test names its rule

A test that pins a rule carries a marker naming the rule's id:

```python
@pytest.mark.rule("bare-declared")
def test_bare_picker_commands_open_their_picker(app):
    """A bare /cfg in the TUI opens the config picker and never reaches the handler."""
```

One marker per rule, stacked when a test pins two; a class marker covers its
methods and `pytestmark = pytest.mark.rule("...")` covers a module, a list when
the module pins several (a second assignment would replace the first, and the
guard says so). Most tests pin no rule and carry no marker. The docstring header stays prose, what the
test pins in words; the marker carries the id, so the id has one owner.

An id is a row of the rule registry, [`rules.md`](rules.md): the rules the
code relies on, each with a kind (a **guarantee** has a test that enforces it
everywhere, an **assumption** holds by review) and the test or tests that pin
it.

The id sources are one table, `SOURCES` in `tests/traceability.py`, each with
the parser that finds its ids. It has two rows: the registry, and `SPEC.md`,
whose ids are `PREFIX-MNEMONIC` in capitals (`REC-REPLAY`). A test traces to
a requirement with the same marker: `@pytest.mark.rule("REC-REPLAY")`.
`tests/test_spec_traceability.py` (registry `spec-traced`) checks that each
requirement has a tagged test or a reason in its `UNTESTED` table, and that
the generated matrix, [`TRACEABILITY.md`](../TRACEABILITY.md), is current.

What keeps it honest, all in `uv run pytest`:

- **Collection refuses a marker that names nothing.** `tests/conftest.py` reads
  the sources once and ends the session, naming the test and the id, when a
  marker names an id no source holds or takes anything but one id. A typo
  cannot tag a test with a rule nobody wrote down, and a retired rule cannot
  keep its tests.
- **A registry row and its tests agree both ways** (registry `rules-registry`,
  `tests/test_architecture.py`): every test a row names exists and carries the
  row's marker, a guarantee names at least one, and every guard in that file
  carries a registered id.
- **A misspelled marker name fails** under `--strict-markers`, which is in the
  suite's `addopts`.

A registry row names only the guard, the test whose failure means the rule is
broken anywhere, and its probe; every other test that pins the rule is found
from its marker, by pytest. To work on one rule:

```sh
uv run pytest --rule bare-declared -n 0 --no-cov   # every test that pins it
uv run pytest --rule bare-declared --co -q         # just list them
```

To add a rule: a row in `rules.md` (an assumption until its guard exists), then
the marker on the tests that pin it, the guard's included. To retire one:
remove the row and the markers in the same change; collection names any you
miss.

## Plan: requirements, tagged the same way

The registry is the entry point, not the end: it holds the rules the code
relies on, which is not the same as what the product must do. The direction
is a set of requirement documents, each a Markdown file under `docs/`, each
requirement a short section with a stable id, traced into tests by the same
marker and into code by a reference still to be chosen:

- **User requirements**: what a person at the terminal, or an agent over MCP,
  can do and what they see. These are [`SPEC.md`](../SPEC.md) now, in the
  layout of the owner's newer projects, and they grow an area at a time.
- **Architectural requirements**: the shape the code keeps, most of which the
  registry's `structure` and `concurrency` rows already state.
- **Performance requirements**: what termapy keeps up with and how fast it
  answers (the throughput numbers in
  `docs/measurements/serial-throughput.md` are the first measurements).
- **Security requirements**: what an MCP client can never reach, which the
  registry's `mcp-*` and `os-never-under-mcp` rows state today.

Each file becomes a row of `SOURCES` when it exists; a requirement with no
tagged test is then a question a test can ask, and the answer is a test or a
stated reason. `SPEC.md` is the first. The others do not exist yet, and
nothing here claims their coverage: each one is added as a document and a
marker, not as a new system.
