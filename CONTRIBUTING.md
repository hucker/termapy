# Contributing to Termapy

Pull requests are welcome! Plugins especially.

## Quick start

```sh
git clone https://github.com/hucker/termapy
cd termapy
uv sync --all-extras
git config core.hooksPath .githooks   # format + ruff + ty on every commit
uv run termapy --demo     # verify it works
uv run pytest              # run tests
```

## Tooling

termapy uses [Astral](https://astral.sh)'s tools and nothing else for Python: **uv** (Python versions, environments, dependencies), **ruff** (lint, format, import order) and **ty** (type checking, and the editor's language server). Please don't add pylint, black, isort, mypy, flake8 or Pylance: they read their own defaults instead of `pyproject.toml` and report problems the project doesn't hold.

In VS Code, accept the recommended extensions (`.vscode/extensions.json`: `charliermarsh.ruff`, `astral-sh.ty`), disable pylint, black, isort, mypy and flake8 for the workspace, and add to `.vscode/settings.json` (gitignored, so it stays personal):

```json
"python.languageServer": "None",
"[python]": {
  "editor.defaultFormatter": "charliermarsh.ruff",
  "editor.formatOnSave": true,
  "editor.codeActionsOnSave": {
    "source.fixAll.ruff": "explicit",
    "source.organizeImports.ruff": "explicit"
  }
}
```

`"python.languageServer": "None"` turns Pylance off, so ty is the one language server; the Python extension stays for the debugger and the interpreter picker. The editor then shows what the commit gate enforces, no more and no less.

## Writing plugins

The easiest way to contribute is to write a plugin. Drop a `.py` file in a folder and it becomes a command. See the [Writing Plugins](src/termapy/help/writing-plugins.md) guide for the full API.

Good plugin ideas:

- Device-specific command wrappers (Modbus polling, SCPI instruments, GPS loggers)
- Data visualization (charts, gauges, dashboards)
- Protocol decoders
- Automation tools (test sequences, calibration routines)

If your plugin is generally useful, open a PR to include it in `builtins/commands/`.

## Code contributions

1. Create a feature branch from `main`
2. Make your changes
3. Run `uv run pytest` - all tests must pass
4. Run `uv run tox` - must pass on Python 3.11-3.15
5. Update docs if you changed commands, config, or architecture (the Markdown under `src/termapy/help/`; do not rebuild the HTML help in a PR, the release does that). Write them in the house style of [`docs/writing.md`](docs/writing.md)
6. Open a PR

### Conventions

Every rule the code relies on is a row of `docs/rules.md`, stated in full, with the tests that enforce it. `CLAUDE.md` at the repo root (the filename is the AI tooling's convention; the content is for every contributor) indexes those rules in one line each and holds the conventions no test checks: code style, error-message style, the testing conventions (test headers, AAA comments, assert order, the CLI gold test). `ARCHITECTURE.md` explains the structure the rules protect, `tests/README.md` the test suite, and `scripts/README.md` the release. Read `CLAUDE.md` before a non-trivial change.

## Reporting issues

Open an issue at <https://github.com/hucker/termapy/issues> with:

- What you expected
- What happened
- Steps to reproduce
- Python version and OS
