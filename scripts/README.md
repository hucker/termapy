# Release scripts

Two-stage release automation. Stdlib only, no third-party deps. Fail loud, never force-push, never auto-merge without `--yes`.

On Windows both scripts keep the machine and its display from sleeping while they run, for at most three hours (`KEEP_AWAKE_HOURS`), so a hung run still lets the machine sleep.

## Files

- `release_common.py` - shared helpers (subprocess, git checks, version validation, ANSI output, keeping Windows awake)
- `release_prep.py` - cuts the release branch and prepares the commits
- `audit_lock.py` - audits `uv.lock` for known vulnerabilities (a `release_prep` gate; CI runs it too)
- `release_publish.py` - merges to main, tags, pushes, creates the GitHub release

## Workflow

From clean main, in sync with origin:

```sh
python scripts/release_prep.py 0.53.2
```

This will:

1. Sanity-check git state (on main, clean tree, no file git does not track in `src/termapy/`, in sync with origin, tag doesn't exist) and the gates: ruff and ty at zero, nothing for `ruff format` to reformat, no undisciplined suppression added since the last tag
2. Cut `release/v0.53.2` from main
3. Bump version in `pyproject.toml` and `mkdocs.yml`, and write the version and the day into `src/termapy/release.py` (what `-v` and the Help tooltip show; the CHANGELOG entry gets the same day); `uv lock --upgrade` so every dependency the manifest does not pin moves to its newest allowed version; re-run the ruff/ty gate against that environment
4. Audit `uv.lock` for known vulnerabilities (`audit_lock.py`); a finding reviewed as unreachable is passed with `--ignore-vuln <ID>`
5. Run the hw_loopback suite (`tests/test_hw_loopback.py`) with `--require-hw-loopback`, serially and without coverage; it refuses unless the suite passes on the attached TX-RX-jumpered adapter (`TERMAPY_HW_LOOPBACK_SN`, default `BG03U7VTA`). `--skip-hw-loopback` releases without it, on the command line on purpose
6. Refresh the release-updated counts: per-module line counts in `ARCHITECTURE.md`, the test count and ty badge in `README.md`, the suppression count. Coverage is not one of them: the Codecov badge, measured by CI on every push, is the one coverage number
7. Regenerate tagged config examples (`update_doc_configs.py`) and check `credits.py` is in sync with `help/acknowledgments.md`
8. Refresh the USB vendor table from upstream `usb.ids`
9. Insert a CHANGELOG stub populated from `git log <last-tag>..HEAD --oneline --no-merges`
10. Run `pytest` without coverage, in two passes: the suite on every worker (`-m "not timing"`), then the `timing` tests alone (`-m timing -n 0`). Nothing in a release reads a local coverage figure (CI measures it for Codecov)
11. Run `tox`, whose commands are the same two passes, on every Python in its env list except the one step 10 just ran, stopping at the first version that fails (`--fail-fast`); that version still reports every failure it found
12. Build HTML help with `uvx zensical build`
13. Commit the HTML rebuild
14. Commit everything steps 3-9 wrote (version bump, release date, lock, counts, config examples, USB vendor table, CHANGELOG) as `Release v0.53.2`. A change the commit leaves behind stops prep here, since `release_publish` refuses a dirty tree

Then review the diff and rewrite the CHANGELOG stub into a real user-facing summary:

```sh
git log -p main..HEAD
# edit CHANGELOG.md, replace the TODO bullets with real notes
git add CHANGELOG.md
git commit --amend --no-edit
```

Then publish:

```sh
python scripts/release_publish.py --yes
```

This will:

1. Verify you're on `release/vN.N.N` (parses version from branch name)
2. Verify the tree is clean, `src/termapy/` holds no file git does not track, and CHANGELOG has no TODO markers left
3. Verify `HEAD` subject is `Release v<version>`
4. Verify the tag does not yet exist on origin
5. Checkout main, merge release branch with `--no-ff`
6. Tag `v<version>`
7. Push main, tag, and release branch to origin
8. Build the sdist and wheel (`uv build`, from the working tree) and publish them to PyPI
9. Create the GitHub release with notes pulled from the CHANGELOG section

The `--yes` flag is required. There is no interactive prompt - review the diff first, then re-run with `--yes`.

## Conventions enforced

- Versions must be `N.N.N`. No release candidates, no leading `v`, no suffixes.
- Releases are always cut from `main`.
- Merges to main are always `--no-ff` (preserves branch history in the graph).
- Release branches are pushed and kept, never deleted.
- HTML help rebuild is its own commit, separate from the version bump commit, so the diff stays readable.

## Dependency policy

- Lock everything; `uv.lock` ships with every release.
- The lock moves at release time only: `release_prep` runs `uv lock --upgrade`, and the suite, tox, ruff and ty gate the result. Between releases the lock stays put: no Dependabot version PRs (there is no `.github/dependabot.yml`; its security alerts are a repository setting and stay on), no per-package churn under branches in flight. The one exception is a fix worth shipping now, a reachable CVE: `uv lock --upgrade-package <name>` on a chore branch.
- The audit is of the lock, not of an environment. An environment audit sees only what it installed: the CI job `audit_lock.py` replaced ran `uv sync` without extras and pointed pip-audit at the repo root, so it audited nothing and stayed green. CI now runs the same script as the release.
- Exact pins are deliberate and `--upgrade` respects them: ruff and ty in the dev group, pip-audit in `audit_lock.py` (through `uvx` with `==`, so the audit tool's own tree never joins the lock it audits). Each moves on its own chore branch with its new findings reviewed.
- `check_dep_updates.py` (below) shows which direct-dependency bounds hold back a newer release, the one thing `--upgrade` cannot move.

## Exact numbers live in release-updated spots only

The test count (README's "Test coverage" `<details>` summary line, its one home), the ty count and badge color, and ARCHITECTURE.md's per-module line counts are written by `release_prep` and by nothing else; feature branches leave them alone, since they go stale at the next merge anyway. Prose uses general terms ("extensively tested", "more than 2000 tests"), which stay true as the numbers grow. Every substitution `release_prep` makes into one of these spots uses `re.subn` and `die()` on a miss, so a reworded target fails loud instead of drifting. Coverage has no local figure: the Codecov badge, measured by CI on every push, is the one coverage number.

## Recovering from a failed prep run

If `release_prep.py` fails partway through (e.g. tox fails on one Python version), the release branch is left in whatever state it reached. To start over:

```sh
git checkout main
git branch -D release/v<version>
# then re-run prep
```

If only the test step failed and the version files are already bumped correctly, you can also fix the underlying problem and finish manually - see the script source for the exact commit ordering (HTML rebuild commit must come *before* the `Release v<version>` commit, since publish validates `HEAD`'s subject).

## Other scripts

Helpers that aren't part of the release pipeline but live here
because they share the stdlib-only / fail-loud convention.

- `update_doc_configs.py` - regenerate tagged JSON config blocks
  in `README.md` and `help/config.md` so every example matches the
  current `DEFAULT_CFG`.  Run after adding or renaming a config
  key; `test_help_images.py` will point you at it on failure.

- `sync_format_tables.py` - regenerate the format-spec type tables
  in `README.md` and `help/protocol-testing.md` from
  `protocol/type_codes.py`, decoding every example through the real
  parser.  Not stdlib-only (it runs the decoder), so use
  `uv run python scripts/sync_format_tables.py`;
  `test_format_tables_sync.py` fails on drift.

- `format_textconv.sh` - git textconv driver that shows a `.py` file
  as `ruff format` would, so `git fdiff <old> <new>` compares across the
  2026-10-17 formatting commit without layout noise.  Inert unless a
  command opts in; the one-time alias is in CLAUDE.md "Development".

- `sync_architecture.py` - regenerate ARCHITECTURE.md's module tree
  and test table from the module and test docstrings (first
  paragraph each), keeping the line counts `release_prep` owns.
  Imports `release_prep` for `ARCHITECTURE_LINE_COUNTS`; run it as
  `uv run python scripts/sync_architecture.py` after adding a module
  or test file; `test_architecture_sync.py` fails on drift.

- `throughput.py` - send numbered lines through the jumpered
  hw_loopback adapter (SN from `TERMAPY_HW_LOOPBACK_SN`, default
  `BG03U7VTA`) and report, per layer (bare pyserial, termapy's engine,
  the CLI, the headless TUI) and per baud (`--baud` takes a list), what
  arrived intact.  `--mode repl` sends 1 KB replies one at a time and
  times each; the default stream mode sends one long stream (`--kb` for
  the same size at every baud) and shows how close each layer finished
  to the wire time.  `--chunk` and `--gap-us` shape the writes (bytes
  per write, a sleep after each): the sweep behind termapy's own
  `tx_chunking`.  The results are written up in `docs/measurements/serial-throughput.md`.  A
  measurement, not a gate: the numbers belong to the machine and the
  adapter.  Refuses to run unless the port echoes a probe, so it never
  streams into a device.  Not stdlib-only (it drives termapy), so use
  `uv run python scripts/throughput.py --baud 921600`.

- `check_dep_updates.py` - query PyPI for the latest release of
  every direct dependency and flag which ones have moved past
  our upper bound.  Run before a release (or whenever you want)
  to see if `textual`, `crcglot`, etc. have new minors
  worth testing.  Output is a sorted table with `BUMP AVAILABLE`
  rows at the top.  It complements the release's `uv lock
  --upgrade`, which moves everything the manifest allows: a
  direct dependency held under a cap is the one thing that step
  cannot move, and this table is where you see it.  Not a gate,
  because raising a cap is a decision, not a check.
