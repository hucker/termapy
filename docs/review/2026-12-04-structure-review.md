# Structure review, 2026-12-04: commands, rules and the markdown files

Three read-only reviews: the declarative structures an extender learns, the
rule registry and its guards, and the markdown files. Each finding cites the
file it came from. The rule-home question was decided while the review ran:
**`docs/rules.md` holds each rule in full; CLAUDE.md is the index** (Chuck,
2026-12-04, reversing the 2026-10-13 decision that CLAUDE.md stays the
rulebook).

## The short version

- **Commands are not bloated.** Of 334 built-in commands, 126 are built by
  factories. The rest declare 1 to 3 fields beyond name, synopsis, help and
  handler, and the structural declarations are about 2.5% of
  `builtins/commands`. A third-party plugin still needs four fields
  (`examples/plugins/hello.py`).
- **The weight is the text about the rules.** Most rules are stated three or
  four times: a CLAUDE.md bullet, a `rules.md` row, a `decisions.md` entry,
  and often ARCHITECTURE.md prose. The copies have drifted (see
  `plugin-never-clears-stop` below). In 100 of the 119 rules CLAUDE.md cites,
  the CLAUDE.md copy is the longer one, so the 90 KB every session loads is
  mostly a second, longer copy of the registry.
- **One live bug turned up:** bare `/term` sends the text `help term` to the
  device (below).

## A live bug: bare `/term`

`term.py:615-622` answers a bare `/term` with `ctx.dispatch("help term")`.
`ctx.dispatch` takes a line as typed, so a line without the prefix is device
text: connected, termapy sends `help term`; in a one-shot,
`termapy demo -e /term` answers `Not connected.` (run 2026-12-04). No test
runs bare `/term`. The fix is to delete `_handler_root`: the family listing
with its intro already answers a bare family. The trap behind it is real too:
`ctx.dispatch` (prefix required, a bare line goes to the device) and
`ctx.internal.dispatch` (no prefix) differ by one word, and the plugin guide
(`writing-plugins.md:1009`) does not warn. `loader.py:411-418` records the
same mistake once before.

## Code structures (not changed in this run)

Ranked by value to someone extending termapy. Each is a code change, written
up for a decision.

1. **Make the two dispatch doors hard to confuse.** Either `ctx.dispatch`
   reads a prefix-less line as a command, or it refuses one; and the guide
   gets one table of the dispatch doors (`internal.py:102-117`).
2. **Build `register_hook` from a `Command`.** It repeats 15 `Command` fields
   as parameters (`repl.py:1557-1635`) and cannot declare seven others. A new
   `Command` field touches four places today (the field, the `PluginInfo`
   copy, the loader's field-by-field copy at `loader.py:332-357`, and
   `register_hook`); routing hooks through `_flatten_command` removes two.
3. **Derive `ctx.fs` folders from `FOLDERS`.** `ctx.fs` carries paths for 5
   of the 11 data folders (`fs.py:51-55`), `resolve()` keeps its own map with
   `"scripts"` for `run` (`fs.py:111-117`), and the TUI re-points the five by
   hand on every config switch (`app.py:1765-1770`). A new folder cannot be
   reached through `ctx.fs.resolve`.
4. **Delete dead API.** `ctx.ui.notify`, `status_bar` and `clear_screen`
   have no callers and no host wires them, yet the guide documents them
   (`ui.py:94-122`, `writing-plugins.md:997-999`); their capability fields go
   with them. Also unused: `ctx.io.output_segments`, the
   `CapabilitySet.SESSION_LOG` profile (five commands spell it inline), and
   `GROUPS` (`command.py:238`).
5. **Infer `state=True` from a setting's synopsis.** All 24 commands whose
   synopsis ends `toggle}` or `cycle}` declare it by hand, and the guard
   already infers it from exactly that (`test_architecture.py:2269-2279`).
6. **One rendering path for `help_list`.** `/help` calls a list's handler
   directly (`help.py:992`), skipping dispatch's parameter binding, while
   CURRENT STATE goes through `read_state`. Five `help_list` declarations
   equal what `PICKERS` or `bare_sub` already say.
7. **Let `/cfg` set a list or object key.** `/cfg custom_buttons <json>` is
   refused ("must be a JSON list"): `/cfg` hands the check the text. It is
   the one key no command can set.
8. **Say when a config change takes effect.** `/cfg <key> <value>` answers
   only with the value, and keys read at a moment (`auto_connect`, the
   on-connect commands, `default_ui`, `quiet_start`) change nothing until the
   next connect, load or start. Proposed: one `CfgKey` field (now, connect,
   load, start), audited once, shown by `/help <key>` and the editor.
9. **Smaller:** generate `demo.cfg` from its 7 overrides
   (`docs/rules.md:265` says it is mirrored by hand); merge `uses_port` and
   `runs_lines` (read in one place, `repl.py:1833`; a behavior choice); say
   in `Command`'s docstring that only `safety="destructive"` acts.

Left alone, on purpose: `CfgKey` and its views, `FOLDERS` and its maps, the
capability metadata, `CmdResult.table`/`record`, `shows` vs `state` (they
differ: 40 commands are state-only, 93 shows-only), the params split (most
hand-rolled commands take one token), and the small one-owner tables
(`IDIOMS`, `SESSION_KINDS`, `BOARDS`). Inheriting `needs` from a family root
helps only `/mem`.

## The rule registry and its guards

- **`docs/rules.md`**: 269 rows (232 guarantees, 37 assumptions), median row
  631 characters, longest 2,038. About 70% of statement text is detail (site
  lists, exceptions). No grouping: the category changes 141 times down the
  table. `last review check` says "never" on 89 rows, 78 of them guarantees,
  where a date means nothing (a guarantee is checked every run). The parser
  reads one table (`tests/traceability.py:37-51`), so headings inside it
  would need a code change; a topic index above it does not.
- **Drift between copies:** `plugin-never-clears-stop` is stated three ways
  (CLAUDE.md:524, rules.md:180, the `STOP_CLEAR_ALLOWED` allowlist at
  `test_architecture.py:7053-7074`), and only the allowlist is enforced.
- **`tests/test_architecture.py`**: 7,305 lines, 171 tests, about 55
  sections in date order. Two helpers are defined twice
  (`_plugin_python_files` at 164 and 292, `_call_name` at 4013 and 5976); ten
  file-listing helpers use four different path roots; about 100
  `ast.parse` sites with no cache; four empty allowlists each keep a
  stale-entry test. Proposed: one cached walker, one path convention, the
  "only X calls Y" guards through `_unallowed`, and a split into about five
  topic files. A code change.
- **Traceability:** the `@pytest.mark.rule` markers earn their keep
  (unknown ids refused at collection, `--rule` selects). The generated
  matrix (98 KB) changed in 28% of commits since 2026-11-01 and nothing reads
  it; everything in it but a four-row "pinned by no test" table is
  `pytest --rule <id> --co -q`. Proposed: retire the matrix and its script
  and freshness test. A code change.
- **`docs/decisions.md`**: 137 entries, 226 KB. The 93 entries that name a
  registry id are 177 KB and mostly restate their rule. Entries that a later
  one reverses carry no note (11 such reversals), and 30 of the 37 dates
  cited from CLAUDE.md and `rules.md` have several entries on that day
  (CLAUDE.md cites "decision 2026-10-25", which has no entry). Proposed: cite
  by heading, allow one "Superseded by" line on an old entry, archive entries
  that no longer constrain anything. A policy change for Chuck.

## The markdown files

- **CLAUDE.md** is three documents: the session's instructions, the
  contributor rulebook, and the source the registry rows cite. Stale lines:
  the gold file "~780 lines" (it is 2,576), `register_hook()` "in `app.py`"
  (it is `app_hooks.py`), the demo.cfg rule stated twice (:56, :58), and the
  merge rule (`--no-ff`) contradicts the global CLAUDE.md (`--ff-only`).
- **ARCHITECTURE.md** (155 KB): 48% generated (the test table alone is 54
  KB); stale facts (`config_version` for `termapy_cfg_ver`, `/vt100` and
  `/cli` for `/app.vt100` and `/app.cli`, the layer diagram leaving out
  `TerminalHost`); wall paragraphs (Device files is one 5,474-character
  paragraph); history narration ("Before 2026-12-01...").
- **README.md** (60 KB): copies help pages and the copies drifted
  (Ctrl+Shift+1-4 vs toolbar.md's 1-5; `/port.connect` missing `timeout=`
  and `msg=`; CI "3.11-3.15" leaves out macOS, Windows and the `t` builds;
  macOS "alpha" vs environment.md's "fully supported"). Its 26 relative links
  break on PyPI. The docs reviewer proposes cutting it to the pitch, install,
  connect, status and links (about 12 KB); that partly reverses the
  2026-11-19 decision that the README covers the terminal, so it waits for
  Chuck.
- **docs/**: shipped plans (`vt100-design.md`, `vt100-build-plan.md`,
  `device-library-design.md`, `param-spec-implementation.md`) belong in
  `docs/history/`; `param-spec-implementation.md` is a traceability id
  source (`tests/traceability.py:90`), so it moves only with that line.
  `comparison.md` and `why-line-based.md` are for users and could join the
  help site.
- **Help pages:** no reading path (the nav is a flat list of 30+ pages;
  Environment, a troubleshooting page, is second); `getting-started.md`
  repeats the title-bar table from `toolbar.md`; `commands.md` is about 190
  hand-written rows only name-checked by a test; `ports.md:214-370` is a lab
  notebook of measurements.

## What this run does (documentation only, uncommitted)

The plan Chuck approved: docs only, on `chore/structure-review`,
uncommitted, nothing lost (text cut from one file lands in the file that owns
it), every enforced rule still enforced, the full suite before hand-off. The
log of what changed, file by file, is
[2026-12-04-structure-review.status.md](2026-12-04-structure-review.status.md).

1. CLAUDE.md becomes the index: one line and its registry id per enforced
   rule, grouped by topic; unenforced conventions keep their full text;
   stale lines fixed. Detail CLAUDE.md alone held moves into the `rules.md`
   rows. A decisions entry records the reversal.
2. `rules.md`: rows carry everything CLAUDE.md said about them, drift
   resolved against the enforced code, history moved from statements to the
   source column, and a topic index above the table.
3. ARCHITECTURE.md: stale facts fixed, history narration out, wall
   paragraphs split.
4. README.md: the drifted facts fixed; the restructure waits.
5. `docs/history/`: the shipped plans that no code reads.
6. Help: a grouped reading path in `index.md` and the mkdocs nav; duplicated
   sections in `getting-started.md` replaced by links; the `ports.md`
   measurements moved out of the user page.

## Waiting for Chuck

- The code items above (the `/term` bug first).
- The README restructure (reverses part of 2026-11-19).
- Retiring the traceability matrix (deletes a script and a test).
- The `decisions.md` policy: cite by heading, "Superseded by" lines, an
  archive.
- Generating `commands.md` from the registry.
- The `--ff-only` line in the global `~/.claude/CLAUDE.md`, which
  contradicts the project's `--no-ff` (outside this repository).
