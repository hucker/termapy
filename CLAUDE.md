# CLAUDE.md

## Project

Termapy: a serial terminal with a TUI, a CLI, an MCP server and a browser
frontend. Textual + pyserial. Python 3.11+. Paths below are relative to
`src/termapy/` unless they start with a top-level folder.

Key files:

- `app.py`: the Textual app (UI wiring only); `app_hooks.py`: the TUI's
  registered hooks (`app.repl.register_hook`)
- `repl.py`: `ReplEngine`, dispatch and scripting; `terminal_host.py`:
  `TerminalHost`, what every frontend shares (context, reset, config load);
  `serial_engine.py`: `SerialEngine`, the port and its reader thread
- `plugins/`: the plugin system: `command.py` (`Command`, `PluginInfo`,
  `CmdResult`), `params.py`, `capabilities.py`, `views.py`, `loader.py`,
  `context.py` and `handles/`
- `builtins/`: the built-in commands, each a plugin
- `scripting.py`: pure functions (templates, durations, the value readers)
- `defaults.py`: `CFG_KEYS`, the config schema; `folders.py`: `FOLDERS`,
  the data folders
- `help/`: in-app help (Markdown; the release rebuild renders `html/`)

## Where the rules live

- **`docs/rules.md` states every rule in full**: a stable id, whether a test
  enforces it (guarantee) or review does (assumption), and its tests.
  This file indexes them in one line each; read the row before changing
  what a rule covers. A new rule gets a row the same day, an assumption
  until its guard exists (registry `rules-registry`).
- **`SPEC.md` says what termapy does for its user**: requirements with
  stable `PREFIX-MNEMONIC` ids, traced by the same marker
  (`@pytest.mark.rule("REC-REPLAY")`; registry `spec-traced`). Spec first:
  edit the requirement, then the code and its test, in one commit. A test of
  what another part reads goes through that part. After a change, `uv run
  python tests/test_spec_traceability.py` regenerates `TRACEABILITY.md`.
- **`docs/decisions.md` says why**: a choice that is not a rule (what is
  vendored, how the lock moves) gets a dated entry.
- **`ARCHITECTURE.md` explains how it fits together**: threading, loading
  order, config and filesystem, device files, import cost.
- A guard that fails names its fix; `uv run pytest --rule <id> -n 0
  --no-cov` runs one rule's tests. A test that pins a rule carries
  `@pytest.mark.rule("<id>")`. An allowlist in a guard only shrinks: the fix
  for a red guard is the code or the test, never a new entry.

## Before every commit

- **Branch first; never edit on `main`.** Merge with `git merge --no-ff`.
- Run `uv run ruff check --fix && uv run ruff format && uv run ty check
  --fix` (no paths: `pyproject.toml`'s excludes are the scope). All of
  `ruff format --check`, `ruff check`, `ty check` and the merge's tests
  ("Testing") must be clean; the pre-commit hook holds the first three, and so does
  `tests/test_hygiene.py` (registries `ruff-clean`, `ruff-formatted`,
  `ty-clean`). Never `--no-verify`, `ty --add-ignore` or `ruff
  --add-noqa`; a suppression carries its rule code and a reason
  (`# ty: ignore[rule] -- why`; ty ignores mypy-style codes). If
  `ruff format --check` still finds a file right after `ruff format`, run
  the formatter once more: its layout can settle only on the second pass.
- **The touched files' VS Code Problems panel is empty.** Fix what is
  there in the same change, pre-existing or not, except a fix that would
  change behavior: flag that one. A markdownlint warning is rewritten,
  never silenced in `.markdownlint.json`. Spelling is Chuck's call: fix a typo you
  made; add any other flagged word to `cspell.json` (alphabetical) and list
  it verbatim in the hand-off under "Dictionary additions to confirm".
- Run the gates with every extra synced (`uv sync --all-extras`); guard an
  optional import with `try/except ImportError`, never `# ty:
  ignore[unresolved-import]`.
- A new dependency gets a `Credit` in `credits_data.py`, then `python
  scripts/sync_acknowledgments.py`.
- After adding a module or test file, or rewording a docstring's first
  paragraph: `uv run python scripts/sync_architecture.py` (registry
  `architecture-generated`).
- Format-spec type codes live in `protocol/type_codes.py`; after an edit,
  `uv run python scripts/sync_format_tables.py`.
- Docs: update README.md (the terminal) or the feature's help page, and
  ARCHITECTURE.md's prose when structure changes. Prose follows
  `docs/writing.md`, from ASD-STE100 (`prose-house-style`): sentences of 20
  words at most in a procedure, 25 elsewhere; one instruction per sentence,
  written as a command; active voice; the condition before the command.
  Never hand-update the test count, ty count or line counts:
  `release_prep.py` refreshes them, and prose uses general terms
  ("extensively tested"). Never rebuild the HTML help in a feature commit.

## Development

```sh
uv run pytest              # full suite, ~8 min: at release, after 5 merges
uv run pytest -m "not slow"  # still ~5 min: run the files you touched instead
uv run termapy             # the app; uv run termapy --cfg-dir . uses cwd
git config core.hooksPath .githooks   # once per clone
git config alias.fblame 'blame --ignore-revs-file .git-blame-ignore-revs'
git config alias.fdiff '!git -c diff.ruff-format.textconv="sh scripts/format_textconv.sh" diff'
```

`git fdiff <old> <new>` compares Python as ruff formats both sides, so a
branch older than the 2026-10-17 formatting commit (tagged `pre-format`)
diffs by content. The toolchain is Astral's alone: uv, ruff, ty; no pylint,
black, isort, mypy, flake8 or Pylance (decision 2026-11-23). Editor setup is
in CONTRIBUTING.md.

## Architecture

The rules in one line each; each id is a `docs/rules.md` row.

- **Layering.** Textual is confined to the UI layer: `app.py`, `dialogs/`,
  `widgets/`, `capture_view.py`, `title_bar.py`, `proto_debug.py`,
  `info_views.py`, `palette_provider.py`, an exact list (`ui-layer-textual`).
  `plugins/`, `repl.py` and `scripting.py` import no Textual or pyserial.
  Each path loads only what it shows: flags, one-shots and `--serve` load no
  UI, command system or Rich they do not need; a library one function needs
  is imported in it (`flag-paths-light`). Core imports a plugin's published
  names only (`core-imports-published-only`); a plugin imports core's
  published names and only its own `_helper` modules, never another plugin
  (`plugins-import-published-only`).
- **`app.py` health is not a line count** (decision 2026-07-16): logic
  stays in the engines (`SerialEngine`, `ReplEngine`, `TerminalHost`,
  handles), device behavior is a plugin, nothing is duplicated. Extract only
  for real pain, and only when the moved code gains a test.
- **Infrastructure never lives under `builtins/`.** What core needs at
  startup or on the dispatch path is core; a command is a thin surface over
  it (`variables.py` behind `/var`, `port_control.py` behind `/port`).
- **Plugins.** Load order: builtins, global, per-config, app hooks, later
  wins (`plugin-load-order`); a saved folder plugin reloads at the next
  entry point, never inside one (`plugin-reload-between-entries`). Every
  plugin, built-in or not, has the whole context, `ctx.internal` included; the built-ins use nothing an external
  plugin cannot. One handler per command in every frontend: a frontend
  changes how through a host method or handle field
  (`one-handler-per-command`). A plugin runs a command with
  `ctx.internal.dispatch`, or `ctx.dispatch` with the prefix: there a
  prefix-less line is device text (`ctx-dispatch-prefixed`).
- **Output.** Handlers use the semantic channels, never `ctx.io._write`
  (`io-semantic-channels`). Text interpolated into Rich markup goes through
  `escape_markup()` or is named `_markup` (`markup-escape`); a Textual
  widget gets `markup=False` or a `rich.text.Text` (`widget-text-literal`).
  Non-terminal consumers get `markup.markup_to_plain()`.
- **MCP's policy is its row** (decisions 2026-11-03, 2026-12-05): the
  capabilities the MCP row of `BASE_ENVIRONMENTS` withholds are its limits,
  each with one reason, and no flag grants one (`mcp-row-is-the-policy`): no
  shell (`os_shell`, `os-never-under-mcp`), no rename or delete
  (`CapabilitySet.MANAGE_FILES`, `mcp-no-file-management`), no write into `plugin/` or
  `viz/` (`code_folder_writes`, `mcp-no-code-writes`), nothing a person's
  session runs unasked (`on_connect_commands`, `mcp-no-auto-run`), no TUI
  setting (`ui_settings`); the machine beyond the allowed devices only by
  opt-in (`mcp-host-info-opt-in`), a `spy://` log only in `cap/`
  (`spy-log-in-cap`); its config is found by rule (`mcp-finds-its-config`).
  A command or config key declares the capability it needs (`needs=`,
  `CfgKey.needs`; `cfg-key-needs-declared`); a check in code reads the named
  field, never `interactive` for a limit. A command that writes a user-named
  file calls `ctx.fs.guard_file_write`.
  These limit termapy's own commands; they are not containment.
- **Capabilities.** A frontend is a row of `BASE_ENVIRONMENTS`
  (`web-is-an-environment`, `web-network-confined`, `web-address-works`).
  Raw primitives (`subprocess`, `webbrowser`, `input()`, `platform`) live
  only in their homes (`raw-primitive-one-home`); a handler that calls a
  gated door declares the need or checks `ctx.capabilities`
  (`gated-call-declares-need`); a TUI affordance dispatches the command,
  never the primitive. termapy
  makes one web request on its own, the opt-out weekly update check
  (`web-request-one-home`, `update-check-limits`); a page or picture it
  hands a browser makes none (`browser-fetches-nothing`), and a screenshot
  shows the characters the terminal did (`screenshot-as-shown`).
  `TERMAPY_WITHHOLD` only takes cells away (`withhold-only-narrows`); a
  write of what a person authors needs `edit_files`
  (`authored-writes-need-edit-files`), a change to the device
  `device_writes` (`device-writes-declared`).
- **Tables are the one place a fact is said.** Data folders: `FOLDERS`,
  created only by `ensure_folder` and pruned empty (`folders-ensure-only`),
  globs and extensions read from the table (`folder-globs-from-table`,
  `folder-exts-from-table`), each with the one command family
  (`folder-family-from-table`). Session kinds: `SESSION_KINDS`
  (`session-kinds-one-table`). Inside-a-folder checks:
  `folders.inside`/`is_inside` (`path-inside-one-check`). A config: one
  reader (`config-files-one-reader`); a port opens exclusively
  (`port-open-exclusive`). A new table shared across threads is published
  whole (`registry-published-whole`).
- **A read never writes** (`reads-never-write`): a lookup a listing, viewer
  or MCP path reaches returns a location and creates nothing; a config
  folder's setup runs in `config.prepare_cfg_folder`, at load and creation.
- **Boards** are `/board`, never `/demo`: one row of `boards.BOARDS` and one
  folder per board, device code shared per runtime. What `/firmware` and
  `/board` ship is plain ASCII (`firmware-ascii-only`).
- The help server is its own process (`help-server-outlives-session`).

## Config

- A load ends where a fresh start on that config would, in every frontend,
  through `TerminalHost._reset_session` (`config-load-deterministic`).
  Session state a plugin keeps goes in `ctx.ns()`. A key that starts a flag
  is marked `session_flag` (`cfg-keys-start-flags`). A script is not a load
  (`script-start-one-way`).
- **Everything a command writes goes in the active config's folder**
  (`writes-in-cfg-folder`): a default destination is a data folder made with
  `ensure_folder`, a relative path is under the config's folder (never the
  working directory), an absolute one passes `ctx.fs.guard_external_path`,
  and the reply names the full path (`folder_ops.write_destination`).
- One schema: a key is one row of `defaults.CFG_KEYS` (`cfg-schema-one-table`);
  `DEFAULT_CFG` is read-only, so start a config from `default_cfg()`
  (`defaults-untouched`); `config.check_cfg_value` is the one check; a new
  rule is a kind in `CFG_CHECKS`. Files are written in table order by
  `config.write_config_file` (`cfg-written-in-order`), so a new key goes in
  its group, never at the end. Every row declares `applies`, when a change
  takes effect: `now`, `connect`, `load` or `start` (`cfg-applies-declared`).
- **A new key also goes in** `builtins/demo/demo.cfg`, the `help/config.md`
  field reference and the example configs `scripts/update_doc_configs.py`
  keeps.
- A file is a config only if `config.read_config_file` says so
  (`cfg-identity-before-write`). A config is created, deleted and renamed one
  way each (`config-created-once`, `config-deleted-once`); a scratch
  config is named for its port (`scratch-config-port-is-name`). Stem-named
  sidecars are listed once in `folders.SIDECARS` (`sidecars-listed-once`).
- Device files (`dev/*.device.json`) are the board's registers, never the
  build's (`device-files-not-build`); only `symbols/session.py` writes
  `ctx.ns("symbols")` (`symbols-one-owner`).
- `termapy_cfg/` is gitignored; most users have one config per project, and
  each project folder gets its own `termapy_cfg/`. `plugin/`, `dev/` and
  `lib/` also exist at the config root as a global layer; the per-config one
  wins a name clash. A shipped `.run` or `.pro` file opens with a Title Case
  title comment; a config sets `title`.

## Commands

Copy any built-in: a `_handler`/`_handler_<sub>` typed `(ctx: PluginContext,
args: str) -> CmdResult` with a docstring, and the `COMMAND` declaration last,
after the `# ── COMMAND (must be at end of file) ──` rule (registries
`handler-naming`, `handler-returns-cmdresult`, `handler-docstring`).
New commands are plugins in `builtins/`; one needing Textual is a hook in
`app_hooks.py`. Each new command ships with a test naming it
(`command-has-test`) and runs in the gold script or says why not
(`command-in-gold`).

- **Synopsis grammar** (validated at registration): `""` none, `{opt}`
  optional, `<req>` required, `...` repeatable; no spaces inside a group
  (`{on|off}`). Subcommands are distinct operations (`port.list`,
  `port.connect`); toggles and values are arguments (`echo on`).
- **Setting commands never mutate bare: bare queries.** A boolean takes
  `{on|off|toggle}` through `scripting.parse_bool_setting`; an enum takes
  `{a|b|cycle}` through `next_in_cycle`, with `peek=` naming the value a
  cycle sets (`cycle-peek-declared`); anything else errors, never flips.
  A button dispatches the explicit `toggle`/`cycle`. The reply is the value
  and nothing else (`setting-reply-is-value`); `apply_cfg` prints nothing.
- **Declare, don't code, what the system reads:** a bare form (`picker=`,
  `bare_sub=`; `bare-declared`), a family's `intro=` (`family-has-intro`),
  `state=True` for a bare query a setting's synopsis does not already say
  (`state-read-immutable`, `state-declared`),
  `files=` for a data-folder file argument (`file-arg-declared`), `cfg=` for
  every config key read, through `defaults.cfg_value` (`cfg-declared`,
  `cfg-declared-read`, `cfg-read-one-reader`), `maturity=` on a family root
  (`maturity-declared-once`), `needs=` with a named `CapabilitySet` profile
  (never a module-local constant) for session state the gate answers
  (`state-answered-by-gate`, `state-messages-one-owner`), and
  `uses_port=True` or `runs_lines=True` when port use depends on arguments
  (`uses-port-declared`, `oneshot-connects-on-need`). A restrictive
  capability is declared once on its field (`capability-declared-once`).
- **Results.** Scriptable data returns `CmdResult.ok(value=...)`: one
  typed scalar (`value-is-scalar`, `value-typed`), with `data` its JSON
  twin. A list returns `CmdResult.table` (`list-one-format`,
  `table-value-is-count`, `table-fits-the-frontend`); a status page
  `CmdResult.record` (`record-one-format`); a clickable cell is a
  `Column(run=...)`, never text (`links-are-data`). Handlers never read
  `ctx._wants_data` (`plugins-never-read-wants-data`). A command with nothing
  to do says so in one line and succeeds (`noop-says-so`).
- **Failures.** `CmdResult.fail(msg)` with the reason, printed once by
  dispatch, never `ok` beside a red line (`failure-is-failure`,
  `failure-reported-once`). Wrong arity: `raise UsageError()`, never a
  hand-written "Usage:".
- **Help.** A family says what it is for; a help line opens with its verb;
  a page shows what is specific to the command (`help-page-specific`); a link
  explains itself (`link-explains-itself`); shared words are one row of
  `idioms.IDIOMS` (`idioms-one-table`). The REPL prefix is never spelled in
  code: `cmd_prefix(cfg)` / `ctx.prefix`, `{prefix}cmd` in text
  (`prefix-never-hardcoded`); docs show `/`.
- **Declarative Command Parameters** (`Command.params`) vs hand-rolled.
  Use `params` (`ParamSpec`) for positional tokens,
  `key=value` keywords, one rest and one variadic. Stay hand-rolled for:
  variable-arity mode dispatch (`profile.load`, bare `/cfg`), a keyword with
  spaces followed by more keywords (`cap.struct fmt=`, `proto.crc.reverse`,
  a permanent holdout), bare `-flag` literals (`search`), and an ordering
  constraint (`os_cmd`). A hand-rolled command a reader might expect to use
  params says why in a comment. A trivial one-token command gains nothing
  from migrating. `plugins.params.resolve_deref` gives a holdout `$(*NAME)`.
  `docs/history/param-spec-implementation.md` has the detail.
- **UI.** Buttons use the rainbow palette, Exit is always red; the SS and Run
  buttons are always visible with file-count tooltips. Modals return tuples
  (`("run", path)`, `("new",)`).

## Values: one vocabulary, one reader each

- Booleans: `scripting.parse_bool` and its twelve tokens, directly or
  through `parse_bool_setting` / `ParamSpec(type="bool")`; a bad token always
  raises; hints come from `BOOL_TOKENS_HELP` (`bool-one-vocabulary`).
- Numbers: plain counts are decimal (`ParamSpec(type="int")` or `int()` with
  an `Invalid <thing>: X` error, never a silent default). Address, size and
  mask-shaped values use `symbols.parse_number` (decimal, `0x`, `Nh`; bare hex
  never guessed). USB ids alone are bare hex (`port_format.split_vid_pid`).
- Durations: `ParamSpec(type="duration")` / `scripting.parse_duration`, unit
  required; a key holding a time ends with its unit and holds a number of it
  or text with its own (`time-names-its-unit`).
- Hex payloads: `protocol.core.parse_data` (hex and quoted text),
  `parse_hex` (hex only), `parse_pattern` (wildcards); a `0x` prefix marks
  one byte; output is uppercase (`hex-one-reader`, `hex-output-uppercase`).
- Strings: quoted escapes are `protocol.core.TEXT_ESCAPES`. A command string
  is one command, never split on newlines; several are a `.run` file.
- File names: a reader accepts the name with or without its extension
  (`folders.default_file_name`), a creator appends it (`new_file_name`)
  (`file-name-default-ext`); extensions come from `FOLDER_EXTS`.
- Name patterns: `matching.matches` (`name-one-matcher`); a name that names
  nothing offers `matching.did_you_mean` (`did-you-mean-one`).
- Port names: lenient in, strict out (`port-short-name`).

## Threading

The model is ARCHITECTURE.md "Threading model". The serial reader is
`SerialEngine`'s (`reader-owned-by-engine`; a port server joins its own,
`serve-pumps-joined`). Every command runs off the main thread, none
marshalled to it (`commands-off-main`); output helpers marshal themselves
(`output-helpers-marshal`); no `read_loop` callback blocks (`rx-never-blocks`);
main never parks on the dispatch guard (`dispatch-guard-main-never-parks`).
One outermost script at a time, enforced in the engine
(`script-single-owner`); a plugin never clears the script-stop event
(`plugin-never-clears-stop`); `_confirm` runs off main (`confirm-off-main`);
`_BLOCKING_COMMANDS` is only for the `ScriptCtx` (`blocking-commands-need-sctx`).
A paste waits for on-connect commands (`paste-waits-for-on-connect`); a
reconnect owns its cancel token (`reconnect-survives-connect-attempts`); a
one-shot UI timer checks it is still wanted (`ui-timer-stale-fire`). termapy
runs free-threaded and nothing turns the GIL on (`gil-stays-off`).

## Errors and messages

- Never crash to a stack trace. `call_from_thread` catches `RuntimeError`
  (shutdown); serial writes catch `(OSError, SerialException)`; config load
  and write catch `OSError`/`Exception`; non-critical file I/O (history,
  logs) swallows `OSError`. A broad catch logs through `diag_log` and the
  user's line names the log (`broad-catch-logged`); the diagnostic log is
  `diag_log`, never `logging` (`diag-log-folder`, `diag-log-per-process`).
- `CmdResult.fail(msg=...)` text: sentence case (a literal keyword keeps its
  case: `cmd= must ...`); no leading space (dispatch adds `Error:`). State
  statements end with a period (`No config loaded.`); validation and lookup
  errors do not (`Unknown config key: X`). Reuse: `Unknown <thing>: <name>`,
  `Invalid <thing>: <value>`, `<Thing> not found: <name>`, `<Thing> error:
  {e}`. A module prefix (`Expect: ...`) only when every error of that plugin
  uses it.
- A label on a label/value page is Title Case; messages are sentence case
  (`labels-title-case`).
- Be polite and plain: no praise, no flattery, no emotional language.

## Code style

- `ruff format` owns layout, always: never hand-align, never `# fmt: off`.
- State goes in a class, not closures over shared variables; pure functions
  are preferred where there is no state (`scripting.py` is pure, no I/O).
- Google-style docstrings and type hints. `pathlib.Path`, never splitting on
  `/` or `\\`.
- `for singular in plural:` (`for token in tokens`, never `for tok`);
  `folder`, never `dir`. Exempt: `i/j/k`, `x/y/z`, `_`, tuple slots that name
  themselves, and whole words like `key`, `row`, `cmd`, `hex`, `url`.
- Warn about hacks, threads, delays, magic, monkeypatching and test
  constants. Large code for a small problem means the approach is wrong:
  stop and re-scope.

## Testing

- **A merge runs its narrow tests:** the test files of what the branch
  changed and of the modules it touches, and the shared checks
  (`test_architecture`, `test_architecture_sync`, `test_traceability`,
  `test_spec_traceability`, `test_hygiene`, `test_cli_gold`). The hand-off
  names the files. **The full suite** (`uv run pytest`, ~8 min) runs at
  release and on `main` after 5 merges since the last full run.
  `git update-ref refs/local/full-suite main` marks a green run;
  `git rev-list --count --merges refs/local/full-suite..main` counts the
  merges since (decision 2026-12-24). For iteration, run the files you
  touched. Wall-clock tests carry `timing` and run alone
  (`timing-tests-run-alone`). Markers: ARCHITECTURE.md "Test markers".
- **Two loopbacks, named every time:** `sw_loopback` is pyserial's
  `loop://`, runs anywhere (`sw-loopback-labeled`); `hw_loopback` is the
  jumpered adapter, gated, never on GitHub (`hw-loopback-never-on-github`,
  `hw-loopback-demanded-fails-loud`). A branch that changes serial I/O
  (`serial_engine.py`, `serial_port.py`, `port_control.py`,
  `port_server.py`, `zmodem_transport.py`, `protocol/`) runs every
  `sw_loopback` test (`uv run pytest -m sw_loopback`) and, with the adapter
  attached, the hardware loopback (`uv run pytest --run-hw-loopback -m
  hw_loopback -n 0 --no-cov`). Other branches skip both; release runs both.
  A branch that changes a board (`boards/`, its firmware included) or the
  XMODEM host (`xfer.py`, `_xmodem_handlers.py`, `vendor/xmodem.py`) runs
  the board suite with the boards attached (`uv run pytest --run-hw-board
  -m hw_board -n 0 --no-cov`). tests/README.md has the rest.
- Every test opens with a one-line docstring header saying what it pins,
  never "Test that ..." (`test-headers`).
- AAA comments (`# Arrange`, `# Act`, `# Assert`) mark the phases of a test
  that has them; a short test skips them.
- Asserts: `actual == expected`, with `actual`/`expected` variables for a
  non-trivial check; a message states the intent when the assert is not
  self-evident; a comment on an assert becomes its message.
- A message with one owner is asserted through the owner
  (`test-messages-through-owner`).
- **Avoid mocking and monkeypatching; confirm with Chuck first.** Port
  enumeration takes `source=` (a callable fleet) instead of a stub;
  `TERMAPY_DEMO_FLEET` is for tests that drive `main()`.
- **A fix's new tests are seen to fail without the fix**
  (`fix-test-fails-first`): run them on the old code before writing the fix.
  At least one fails because the behavior is wrong, not because a name is
  missing. The hand-off says how many failed, and why the rest did not.
- Anything stateful is tested twice and long: the operation twice, two items
  in one batch, a sustained run with no consumer (decision 2026-10-14).
- `app.py` is tested by driving it (`app.run_test()`, Pilot) and waiting for
  the state it checks (`tests/pilot_wait.py`), never one `pilot.pause()`.
- **CLI gold:** `tests/cli_gold/cli_test.run` and `cli_test.expected`. A
  change the CLI can show deterministically adds its lines in the same
  branch: splice only the new lines, run twice to prove them deterministic
  (`uv run pytest tests/test_cli_gold.py -n 0 --no-cov`, ~15 s). Only
  deterministic, ASCII-only output; the expected file is reviewed by hand.

## References

- crcglot's map, to read before working on `/proto.crc.*`:
  <https://raw.githubusercontent.com/hucker/crcglot/main/llms.txt> (the
  four verbs, the `LANGUAGES` and `ALGORITHMS` registries, the per-surface
  docs).

## Release

`scripts/README.md` is the one home for the release: the two scripts, the
hard gates, the dependency policy and recovery. Never from anything but a
clean `main`; no RC versions; no leading `v`. The lock moves only at
release time (or a chore branch for a reachable CVE). A release ships only
tracked files (`release-ships-tracked-files`).
