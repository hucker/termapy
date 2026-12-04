# Structure review, 2026-12-04: what the unattended run changed

Branch `chore/structure-review`, all uncommitted. Documentation only, as
agreed: the code files touched carry comment or docstring pointer fixes, no
behavior change. **Behavior removed:** none. The review itself is
[2026-12-04-structure-review.md](2026-12-04-structure-review.md).

Sizes: CLAUDE.md 90 KB to 22 KB; `docs/rules.md` 186 KB to 212 KB (it now
holds each rule in full); README 59 KB to 63 KB (absolute links); ARCHITECTURE
flat. In all, 1,908 lines removed and 1,004 added, plus three new files.

## Decided before committing

1. **The `ports.md` measurements moved**, verbatim, to
   `docs/measurements/serial-throughput.md`; `ports.md` keeps three plain
   bullets and the `tx_chunking` section, and links the page. Kept (Chuck,
   2026-12-04); the 2026-11-24 entry that said they stay carries a line.
2. **The 2026-10-13 decision is reversed** by a new 2026-12-04 entry at the
   end of `decisions.md` ("rules.md states each rule in full; CLAUDE.md is
   its index"), as Chuck chose. The old entry is unchanged.
3. **Spelling and markdownlint** were checked with their CLIs (`npx cspell`,
   `npx markdownlint-cli2`) over every touched file: 24 words added to
   `cspell.json` (Chuck: all fine), five markdownlint errors fixed in the
   moved `docs/history/vt100-build-plan.md`.

## File by file

- **CLAUDE.md**: rewritten as the session's working rules plus the index.
  Every one of the 119 registry ids it cited is still named, each with a
  one-line rule; conventions no test checks keep their full text. Gone from
  it, and where each went: the rule detail (into the `rules.md` rows), the
  release and dependency policy (`scripts/README.md`), the loopback,
  coverage, Pilot, port-enumeration and gold detail (`tests/README.md`),
  the VS Code settings (CONTRIBUTING.md). Stale lines fixed: the gold
  file's "~780 lines", `register_hook` "in `app.py`" (it is `app_hooks.py`),
  "SS/Scripts" (the button is Run), the demo.cfg rule stated twice, the
  dangling "decision 2026-10-25". Added: `terminal_host.py` and
  `serial_engine.py` to the key files. The parameters bullet keeps the name
  "Declarative Command Parameters", which nine code comments cite.
- **docs/rules.md**: 108 of 269 rows carry the facts CLAUDE.md alone held;
  history in a statement ("Found 2026-...") moved to its `source` column;
  a "Rules by topic" index (13 topics, every id once) sits above the table;
  the intro is present tense. No id, kind, test or column changed (the
  parser and guards read them; 269 rows, registry tests pass). Eight places
  where CLAUDE.md and a row disagreed were settled by what the code
  enforces: `plugin-never-clears-stop`, `session-kinds-one-table` (`help`
  was missing), `idioms-one-table`, `symbols-one-owner`,
  `io-semantic-channels` (`_write_segments`), `link-explains-itself`,
  `state-messages-one-owner` (eight answers, not five), `bare-declared`.
- **ARCHITECTURE.md**: stale facts fixed against the code (the hooks' homes
  and `demo.vt100`; MCP registers no hooks; the CLI uses prompt_toolkit, not
  readline; nine dynamic capabilities, `script_idle` was missing; flags seeded
  by `TerminalHost._init_flags`; the MCP log is `<cfg>.mcp.log`, read with
  `/log.dump`; `/app.vt100`, `/app.cli`, `/app.tui`; `termapy_cfg_ver`; the
  threading diagram's `_paste_on_thread` and `_run_on_connect`;
  `proto_debug.py` has a Pilot test); the layer diagram gains `TerminalHost`;
  the walls (capability gating, Device files, VT100) are split; history
  narration rewritten in the present tense. Generated blocks untouched.
  Three PIC32CM figures it dropped are kept in
  `docs/history/device-library-design.md`.
- **README.md**: structure unchanged (the restructure waits for you). Twenty
  facts fixed against the code, among them the shortcut keys (F1-F4, F10,
  Ctrl+Shift+1-5), a dozen command synopses (`/port.connect`, `/delay`,
  `/repeat`, `/term.output`, `/term.json_fmt`, `/cap.out`, `/log`), "every
  TUI session is logged" (the CLI keeps no session log), the demo tree,
  config-check output (run to confirm), the `/crcsend` demo plugin,
  `--run`/`-e` implying `--cli`, macOS fully supported, and the CI matrix.
  29 relative links made absolute so they work on PyPI.
- **Help pages and nav**: `index.md` and the mkdocs nav grouped the same way
  (Start, Daily Use, Tools, Your Device, Automation, Extending, Reference,
  About; 31 pages, none renamed or dropped). `getting-started.md` trimmed:
  the `--new` and quick-open walls became steps, the title-bar section a link
  to `toolbar.md` (which took the three facts only it held), the folder tree
  fixed. `ports.md`: item 1 above. A present-tense sweep removed history
  from `writing-plugins.md`, `config.md`, `boards.md`, `memory.md`,
  `symbols.md`, `firmware-json.md`, `mcp-server.md`, and a false "pyserial
  is no longer actively maintained".
- **docs/history/**: `vt100-design.md`, `vt100-build-plan.md` and
  `device-library-design.md` moved here, with a short README; links fixed in
  `decisions.md`, `why-line-based.md` and a `vt100.py` comment.
- **New:** `tests/README.md` (how the suite runs, the two loopbacks,
  coverage, Pilot, ports in tests, rule markers, the gold);
  `docs/measurements/serial-throughput.md`; `docs/history/README.md`.
- **Pointer fixes in code files, comments only:** `plugins/command.py` (the
  synopsis grammar cites its registry id), `serial_port.py`,
  `tests/test_tx_chunk.py`, `tests/test_hw_loopback.py` (the measurements'
  new home), `.github/workflows/tests.yml` (a CLAUDE.md section name).
- **CONTRIBUTING.md**: the editor settings; the conventions paragraph says
  where each kind of rule lives now. **scripts/README.md**: a dependency
  policy section and the exact-numbers rule.

## Found, for you to decide (code, not changed)

- **Bare `/term` sends `help term` to the device** (the review's first
  item). Fix: delete `term._handler_root`.
- **A guard gap:** `repeat.py` and `proto.py` clear the script-stop event
  through `getattr(ctx.internal, "script_stop_event")`, which the
  `plugin-never-clears-stop` scan does not see. The row now names them as
  review-only sites.
- The README's generated "Full config reference" block shows
  `"custom_buttons": []` while the default holds five entries; the release's
  `update_doc_configs.py` regenerates it.
- Synopses print `{<pattern>}` where the convention reads `{pattern}`.
- Your private `docs/pic32-edc2svd.md` links `docs/device-library-design.md`,
  now in `docs/history/` (not edited).
- The global `~/.claude/CLAUDE.md` says `git merge --ff-only`; this project
  says `--no-ff` (outside the repository, not edited).
- The rest of the review's code and policy items:
  [Waiting for Chuck](2026-12-04-structure-review.md#waiting-for-chuck).

## Checks

- ruff, ruff format and ty clean; `sync_architecture` and
  `sync_traceability` in sync; the registry, traceability, help-image,
  maturity, format-table, config-reference and architecture-sync tests pass.
- Full suite: 8795 passed, 62 skipped, 0 failed (2026-12-04, about 8
  minutes).

## Suggested commits

One branch, a commit per area so each diff reads alone: (1) CLAUDE.md,
`rules.md`, `decisions.md`, CONTRIBUTING.md, `scripts/README.md`,
`tests/README.md` and the pointer fixes; (2) ARCHITECTURE.md and
`docs/history/`; (3) README.md; (4) the help pages, mkdocs.yml and
`docs/measurements/`; (5) the two review files.
