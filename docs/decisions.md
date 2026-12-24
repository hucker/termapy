# Decisions

The design decisions the code relies on, one dated entry each, in one place. A
rule the code must keep is a row in [`rules.md`](rules.md); this file
holds the choices behind those rules and the choices that are not rules at all
(what is vendored, how the lock moves, what a feature may never require), so
that they are neither re-litigated nor re-derived. Until 2026-10-13 they lived
in CLAUDE.md parentheticals, in review Addenda (which only catch a decision
made during a review), in build plans, and in an assistant's memory outside
the repository.

**Reading an entry.** The heading is the date and the decision in a few words.
The body is the decision in a sentence or two, why, and where it is enforced
or recorded: a registry id, a test, a script, or "review only". Entries are
appended, never edited; a reversed decision gets a new entry naming the one it
reverses. A CLAUDE.md bullet cites an entry by date instead of carrying the
story. Dates are the day the decision was recorded in the repository; where a
practice predates its record, the entry says so.

## 2026-04-07 — Releases are `N.N.N`, cut from main, no release candidates

A version is `N.N.N` with no suffix and no leading `v`; a release is cut from
`main` only, merged back `--no-ff`, its branch pushed and kept, and the HTML
help rebuild is its own commit ahead of the version bump. **Why:** one shape of
release means the scripts can refuse anything else, and a readable diff on the
release commit. **Where:** `scripts/release_prep.py` and `release_publish.py`
refuse otherwise; `scripts/README.md` "Conventions enforced".

## 2026-05-03 — One MCP server per config with a profile

Each config directory with a v2 profile is its own `termapy --mcp <cfg>`
process and a separate entry in the MCP client's configuration; there is no
hot-switching of configs inside a running server, and none is to be added.
**Why:** one process owns one port, so there is no contention; the config
directory is the device boundary (its log, history, captures and plugins all
describe one device); the client's server list is already the device
registry, and switching inside termapy would duplicate it in a worse place.
**Where:** review only; `help/mcp-server.md` "Architecture: one server per
device".

## 2026-06-21 — `vendor/` holds only unmaintained dependencies

Only abandoned libraries are vendored (pyserial, xmodem, ymodem); everything
maintained is a declared dependency or an optional extra. Recorded on this
date; the practice is older. **Why:** vendor the dead, depend on the living. A
license question about a maintained library is answered as for a pip
dependency, not as copied source. **Where:** `tests/test_credits_data.py`
diffs the vendored tree against the `Credit` table; the policy itself is
review only.

## 2026-07-04 — No mocking or monkey-patching without confirmation

Tests drive real engines: the DEMO rig and `FakeSerial`, a `CLITerminal`,
Pilot on the real app. Where a test needs to control an input, the code takes
it as a parameter (`source=` for port enumeration) rather than being stubbed.
**Why:** a stub swallows every signature change silently; two did when
`source=` was added. **Where:** review only; CLAUDE.md Testing.

## 2026-07-14 — Exact counts live in one release-refreshed spot each

The test count lives on the README's "Test coverage" summary line, the
coverage percent on that line and its badge, the ty count on its badge, and
per-module line counts in the ARCHITECTURE.md tree. Prose everywhere else uses
floor language ("more than 2000 tests", "100+ algorithms") and never a figure.
**Why:** a hand-maintained number drifts and churns every diff; a floor stays
true as the real number grows. **Where:** `scripts/release_prep.py`, whose
substitutions fail loud (`re.subn` + `die()`) when a target is reworded.

## 2026-07-16 — `app.py` health is not a line count; no size gate

A feature-rich TUI has irreducible essential complexity, so a large `app.py`
is honest. Health is three things, none of them size: logic stays out of the
UI, new device behavior is a plugin, no duplication. A `release_prep`
line-count ratchet was built and removed. Sharpened 2026-08-18: the metric
worth moving is the untested footprint, and an AST audit found no cohesive
Textual-free module left to extract, so Pilot is the lever, not extraction.
**Why:** relocating UI code into helpers moves lines without removing
complexity; the one honest extraction is a self-contained widget or pure
function that gains a test. **Where:** review only; CLAUDE.md Architecture and
Testing.

## 2026-07-16 — Headless Pilot does not reproduce focus or worker-timing bugs

`app.run_test()` does not model real-terminal focus and blur or `@work`
scheduling, so a TUI focus or input-state bug is fixed by live iteration with
a candidate fix, never by building a headless reproduction. State transitions
(config switch, dispatch paths, dialogs) go to Pilot. **Why:** headless
restores focus correctly and masks the bug. **Where:** review only; CLAUDE.md
Testing.

## 2026-08-17 — `/proto.crc.reverse` is a permanent hand-rolled holdout

Its documented grammar puts keywords after a to-end-of-line `cmd=`, which the
declarative parser would swallow into the trigger text; reaching a primitive
such as `$(*NAME)` is never a reason to migrate a command to `params=`, since
the primitive is public. **Why:** the hand-rolled parser is load-bearing, not
legacy. **Where:** CLAUDE.md "Declarative Command Parameters"; the why-comment
on the handler.

## 2026-08-20 — Structural rules are pytest guards on `ast`, not CI greps

A boundary rule lives in `tests/test_architecture.py`, matches on AST nodes,
keeps an explicit allowlist with a companion test that fails when an entry
goes stale, and is proven to fire with a throwaway probe. Converting a grep
replaces it. **Why:** pytest is the loop that runs before a commit and on
Windows; a CI-only grep kept `main` red for a month while local tests were
green, and a grep once forced a comment to be reworded to appease it.
**Where:** registry `invariants-registry` and every guard in that file.

## 2026-08-20 — Infrastructure never lives under `builtins/`

What core needs at startup or on the dispatch path is core; a command that
exposes it is a thin surface under `builtins/`. Decided when the variable
engine was found under `builtins/` with five core modules importing from a
plugin, and moved to `variables.py`. **Why:** a plugin's privates are free to
change and core has no contract with them. **Where:** registry
`infra-not-under-builtins` (review) and `core-imports-published-only` (the
import direction, enforced).

## 2026-09-15 — Data-folder lifetime is a rule, not a migration

A data folder exists while something is in it: created at the write, pruned
when empty at load and stop, both halves in `folders` as named operations.
Chuck: "if a user empties a folder then it is deleted, that is tidy." **Why:**
a migration fires once and goes inert; a rule keeps acting, and naming it a
migration hid the ongoing behavior. **Where:** registry `folders-ensure-only`.

## 2026-09-30 — The lock moves at release only, and the lock is what is audited

`uv.lock` ships with every release and is upgraded by `release_prep` (`uv lock
--upgrade`), with the suite, tox, ruff and ty gating the result; between
releases the lock is left alone, no Dependabot, the one exception a reachable
CVE fixed with `--upgrade-package` on a chore branch. The audit is of the
exported lock, every extra and group, not of an environment. Gate tools are
pinned exactly. **Why:** an environment audit sees only what it installed; the
CI job this replaced audited zero packages and stayed green for months.
**Where:** `scripts/audit_lock.py` as a `release_prep` gate and the CI `audit`
job; CLAUDE.md Release.

## 2026-10-02 — `/mem.*` is optional, and standard when present

No termapy feature (profiles, device files, symbols, MCP, staleness) may
require a `MEM` interface on the device; "no memory interface" is a normal
state. Additions to the wire spec are optional keys or verbs with a defined
meaning for absence; the reference firmware stays at R, W, INFO and optional
M. **Why:** the spec's value is that one small drop-in buys everything, and a
device without it loses nothing else. **Where:** review only;
`help/memory.md` "The wire spec".

## 2026-10-09 — The ty gate covers `tests/`, and both gates run at every commit

`ruff check` and `ty check` run over `src/termapy/` and `tests/`, with all
extras synced, from the pre-commit hook and again in `release_prep`. **Why:**
while ty ran on `src/` alone at release time, 101 problems built up in tests
unseen, 12 of them real mistakes. **Where:** `.githooks/pre-commit`;
`release_prep` refuses a release otherwise.

## 2026-10-12 — One boolean vocabulary, one reader; `TERMAPY_DEMO_FLEET` stays a switch

Every place termapy turns user text into a boolean reads it through
`scripting.parse_bool`; absence takes the default the reader declares, a
present unrecognized token always errors, and an environment gate with a bad
value refuses startup naming the variable. `TERMAPY_DEMO_FLEET` is
presence-only, a switch rather than a boolean, and is documented as such.
**Why:** three vocabularies had grown in core while the guard scanned only
commands. **Where:** registry `bool-one-vocabulary`.

## 2026-10-13 — CLAUDE.md stays the engineering rulebook; each fact is stated once

The project's rules, conventions and rationale stay in CLAUDE.md, whose name
is the AI tooling's convention and whose content is for every contributor;
CONTRIBUTING.md defers to it and the invariants registry indexes it. Moving the
design prose to `docs/` was considered and declined. Each fact is stated in
full in one file and linked from the others: ARCHITECTURE.md for the
narrative (threading, loading order, folders, device files), the
plugin-writing guide for the PluginContext API, `scripts/README.md` for
release mechanics, this file for decisions. **Why:** the threading model
existed in three files and one copy was wrong; the project's own rule for
tables ("one table, iterated by every surface") applies to prose. **Where:**
review only.

## 2026-10-13 — Two loopbacks, two labels: `sw_loopback` runs anywhere, `hw_loopback` is gated

`sw_loopback` is the software loopback, pyserial's virtual `loop://` port; a
marker on every test that uses it, and it runs anywhere, CI included.
`hw_loopback` is the hardware loopback, the TX-RX-jumpered adapter
(`tests/test_hw_loopback.py`, `TERMAPY_HW_LOOPBACK_SN`); its marker is gated.
It runs before a branch is handed for merge whenever the adapter is attached,
and `release_prep` refuses a release unless it passes: `--require-hw-loopback`
turns an absent, busy or silent adapter into a failure rather than a skip, and
releasing without it is an explicit `--skip-hw-loopback` on the release command
line. A skipped run is reported as skipped, never as a pass. It never runs on
GitHub Actions in any form: both of its flags are refused there before
collection, so a runner's ports are never enumerated, let alone written. Every
flag, file, marker, variable and message names its loopback by label. Chuck:
"having real hardware break because it was never tested is embarrassing", "it
is critical that this doesn't ever run on github", and "I need to have clear
words and labeling for these like sw_loopback and hw_loopback." **Why:** the
hardware loopback is the only test of the OS driver, bridge FIFO and real baud
pacing, which `FakeSerial` and the software loopback cannot model; it had been
opt-in since August with no gate passing the flag, so a release could ship with
it never run, and "the loopback suite" read as either one. **Where:** registry
`hw-loopback-demanded-fails-loud`, `hw-loopback-never-on-github` and
`sw-loopback-labeled`; `tests/test_hw_loopback_gate.py`; `tests/conftest.py`;
`release_prep` step 5.

## 2026-10-13 — The invariants registry says what each row is

`invariants.md` is "the rules the code relies on", and only some of them are
invariants in the strict sense (a predicate over state that every operation
preserves). Each row now carries a `category`: `data`, `concurrency`,
`structure`, `repository`, `contract` or `requirement`. The strict state
invariants are the `data` rows and the ownership rows under `concurrency`; the
`requirement` rows are the seed of a specification that does not yet exist,
and they stay in the registry until it does. **Why:** each category has a
different strongest guard, and a `data` row written as "who reads it" rather
than "what set it is in" is a candidate to move from a test to a constructor.
**Where:** the registry's intro and the `category` column.

## 2026-10-13 — Hex: one reading in any case, `0x` marks one byte, uppercase out; quotes only where text belongs

Hex reads the same in every command, any spelling and either case (`01 03`,
`0x01 0x03`, `0X01`, `0103`). A `0x` prefix marks exactly one byte:
`0xDEADBEEF` is refused with the fix in the message, because it reads as a
number whose byte order nobody stated. Bare run-together hex is bytes in the
order written, so unquoted text that happens to be hex (`CAFE`, `DEADBEEF`)
is bytes, not text; that is the rule, documented, and a behavior change for
`/proto.crc.calc` worth a line in the next release notes. Quotes exist only
where a payload can hold text: `/proto.send`, `/proto.crc.calc`,
`/traffic.snoop` and `.pro` files read with `protocol.parse_data`; the packet
commands (`/proto.crc.verify`, `.find bin=`, `.reverse`, `/mem.write`) are hex
only, with `parse_hex`. The same `0x` rule applies to a device's lines in a
hex capture, which abort on `0xDEADBEEF` as on any non-hex line. Every hex
termapy prints or returns is uppercase. Chuck chose each: calc reads "the same
as /proto.send"; uppercase, after asking whether a standard exists (none does;
software tools lean lowercase, hardware documents uppercase, every reader
accepts both); quotes "only where text belongs", after asking why quotes are
needed at all (a hex-digit token is ambiguous between bytes and characters,
and quotes are the marker that settles it, as `asc=` does for
`/proto.crc.find`); and "0x marks one byte". **Why:** four `/proto.crc.*` commands each had a
private tokenizer with its own rules, and calc's guessed: `0x01 0x03 ...` and
`0103...` silently got the CRC of their characters. Values disagreed on case
(`/proto.send` lowercase, `/mem` uppercase). **Where:** registry
`hex-one-reader` and `hex-output-uppercase`; `tests/test_hex_vocabulary.py`.

## 2026-10-13 — Plugins are cookie-cutter: one handler shape, one template

A command's handler is `_handler`, a subcommand's `_handler_<sub>`, typed
`(ctx: PluginContext, args: str) -> CmdResult`, in the built-ins, the demo
plugins and the example plugins; the example plugins are the template and
match the built-ins (typed, `help=` keyword, a returned `CmdResult`). Chuck:
"it should be cookie cutter to add a new function to the system." **Why:**
five naming styles were in use, three of them in `proto.py`, and the examples
taught an untyped handler with no return value and an old folder name.
**Where:** registry `handler-naming`; `help/writing-plugins.md` "Plugin file
structure" and "Bytes and hex".

## 2026-10-13 — Text is escaped into markup; widgets take Text; agents and logs get plain

termapy writes two kinds of string, text and Rich markup, and never lets the
first reach a markup parser as the second. A value interpolated into markup
goes through `markup.escape_markup()`; a value that is markup already carries a
`_markup` name. Help text is prose: the renderer escapes it, and a whole-line
`help_dynamic.green` state line is the one markup a `long_help` carries.
Textual's widgets parse Textual's own markup, which has no clean escape
(`[Rec]` and `[$var]` vanish though Rich's escape leaves them alone, and a
trailing backslash still eats the close tag), so a widget showing text takes
`markup=False` or a `rich.text.Text`. The consumers that are not terminals,
the `--json` envelope, an MCP agent's `output_lines` (raw markup until now)
and the session log (which skipped the markup channel), get it flattened with
`markup.markup_to_plain()`. `escape_markup` also corrects Rich's own escape,
which handles a trailing backslash right only where a tag follows. Chuck:
"that is a big problem with textual. It has hit me many times." **Why:** Rich
drops a `[word]` tag it does not know without an error. `/var` listed
`$(TAG) = [ok] boot` as `$(TAG) =  boot`; `/help proto` said "[] sections",
and the CLI gold file had recorded it; `/port.connect` lost its Syntax line;
`/proto.crc.c` displayed `crc ^ data` for `crc ^ data[i]`; markup f-strings
interpolated values in 20 modules with no escape, and the demo traffic plugin
sent markup down a plain channel, where its tags showed as text. **Where:**
registry `markup-escape` (`test_text_reaches_markup_escaped`,
`tests/test_markup_escape.py`) and `widget-text-literal`.

## 2026-10-14 — The registry is `rules.md`: it lists rules, not only invariants

`docs/invariants.md` became `docs/rules.md`, titled "Rule registry", and its
self-check id `invariants-registry` became `rules-registry`. The 2026-10-13
entry gave every row a category, and only the `data` rows are invariants in
the strict sense; the file is the list of every rule the code relies on,
which is how CLAUDE.md already described it. The `contract` category widened
in the same change, from a handler's pre- or postcondition to a pipeline
stage's too, so that what the serial reader promises its consumers has an
honest home. Chuck, on a delivery rule filed as a `requirement`: at that
level "I would need to say you need a tui, you need a help menu" -- product
features are not registry rows. Earlier entries and dated reviews keep the
old name; they record what was true when written. **Why:** a file named for
one category of its contents invites rows to be argued into the wrong
category. **Where:** registry `rules-registry`
(`test_rules_registry_matches_the_guards`).

## 2026-10-14 — Anything stateful is tested twice and long, not once

A buffer, queue, watcher or claim is tested beyond the happy path three
ways: the operation twice in a row, two items arriving in one batch, and a
sustained run with no consumer. **Why:** the serial-path review that day
found three bugs present since March in lines the suite already executed,
each one invisible to a single call: a second `/expect` re-matched the first reply,
a line arriving in the same read as a match was never buffered, and the raw
RX queue kept every byte of a session because nothing read it between
commands. Every test of those paths called the operation once. **Where:**
CLAUDE.md "Testing"; review only, since no `ast` scan can tell a stateful
feature's tests from any other.

## 2026-10-14 — `/raw` sends its text and nothing after it

`/raw <text>` puts the text on the wire exactly as typed, encoded with the
cfg encoding, with no line ending, in every frontend; `/term.send` is the
literal send that adds the line ending. Until this date `/raw` had three
implementations with two behaviors: a typed `/raw` appended the cfg `eol`
everywhere, while the CLI's registered command, reached by any other route,
sent none. **Why:** the CLI's help and `/term.send`'s own help already
promised no line ending, a line with its ending already has a literal
command, and a partial line or a device that frames without a line ending
had no command at all. A typed `/raw` that relied on the line ending now
needs `/term.send`. **Where:** review only for the choice; the behavior is
pinned by `test_raw_sends_exactly_its_text`, `test_raw_sends_data` and
`test_raw_send_bypasses_transforms`.

## 2026-10-14 — A command string is one command; several are a `.run` file

An on-connect field (`on_connect_cmd` and its `tui_`/`cli_`/`mcp_`
variants) holds one command, dispatched as written, and `-e` takes one
command per invocation. Neither is ever split. Several commands are a
`.run` file the field or `--run` names. Until this date the on-connect
fields were split on a newline or a typed `\n`, in four inline copies, and
a repeated `-e` silently ran only the last. **Why:** the `\n` separator
predates string parsing. Splitting after JSON had already decoded the
escapes cut a payload's own `\n` (`/proto.send "AT\r\n"` became two broken
commands), and a separator inside one string is a second command grammar
beside `.run`, which already has comments, delays and `/expect`. The
v29 -> v30 migration moves each existing chain into `run/<field>.run`
(never overwriting) and points the field at it, so an old config keeps
doing what it did. **Where:** `config.on_connect_commands` (a field holding
a line break is skipped, and `validate_config` names it), `entry._OneCommand`
for `-e`, `migration._migrate_v29_to_v30`.

## 2026-10-17 — The floor is Python 3.11, and ruff's pyupgrade holds the code to it

Python 3.10 support is dropped (3.11 through 3.15 are supported), and the
code is written for the floor rather than for the oldest version ever
supported: `collections.abc` over `typing` for abstract types, unquoted
annotations under `from __future__ import annotations`, `datetime.UTC`, the
builtin `TimeoutError` (asyncio's and concurrent.futures' are the same class
since 3.11), and `fromisoformat` reading a trailing `Z` itself. **Why:** a
workaround outliving the version that needed it reads as a requirement, and
nobody can tell which ones still matter. **Where:** ruff's `UP` family in
`[tool.ruff.lint]`, which flags the next set of upgrades when the floor moves;
the gate (`.githooks/pre-commit`, `release_prep`) runs it. Other ruff families
were surveyed the same day and land one per branch, findings reviewed:
the gate's scope (`scripts/`, `examples/`), then B, A, chosen RUF rules,
small style families, and RUF100 last. S, ANN, D, PL, E501, TRY, T20, DTZ,
BLE, SIM and PTH are not planned: they mostly flag the project's deliberate
choices. `ruff format` is a separate decision.

## 2026-10-17 — Code is formatted by ruff, always, with no exceptions

Every Python file the project owns is formatted by `ruff format`, and nothing
is hand-laid-out: no aligned columns, no wrapping to taste, no `# fmt: off`,
not even for data tables. **Why:** code that always has the formatter's layout
reads the same in every project, and layout stops being something to write,
review or argue about. The one-time cost was one commit touching 288 files,
plus a second pass for two files whose layout settles only then (ruff
0.16.8); both hold nothing but `ruff format` output, `.git-blame-ignore-revs`
makes `git blame` skip them, the commit before it is tagged `pre-format`, and
`git fdiff` (a textconv diff driver, `scripts/format_textconv.sh`) formats both
sides so a branch older than it still diffs cleanly. Excluded: the vendored
tree, the generated HTML, and the generated `usb/_vendors_full.py`. **Where:**
`[tool.ruff.format]`; the pre-commit hook and `release_prep` run
`ruff format --check --no-cache` over the whole project (the cache records
what `ruff format` wrote, even when a second pass would still move it).

## 2026-10-17 — Each path loads only what it shows

A library is imported on the path that uses it, never at the top of a
module every path loads. Investigating a slow-feeling TUI start found
termapy's own startup unchanged since v0.74 (the felt slowdown was `uv run`
reinstalling the package while the MCP server held `termapy.exe`), but it
also found the print-and-exit flags and the CLI one-shot paying for
libraries they never use, each through a transitive import:
`importlib.metadata` from `entry.py`'s eager `--version` lookup, `frist`
from tables `scripting.py` built at import, Rich from `termapy.markup`
reached through the `plugins` package, `urllib` from the update check, and
prompt_toolkit from `cli.py` even for `-e`. Measured before and after the
fix, on Windows:

| Path | Before | After |
|---|---|---|
| `--ports` | 274 ms | 135 ms |
| `--usb` | 455 ms | 128 ms |
| `--chips` | 151 ms | 66 ms |
| `--check` | 246 ms | 77 ms |
| `--cli -e` one-shot | 640 modules | 436 modules |
| `import termapy.app` (TUI) | 0.64 s | 0.52 s |

**Why:** the flags and one-shots are what scripts, agents and the watcher
run over and over, and a cost one path needs should not be charged to the
rest. **Where:** the techniques are in ARCHITECTURE.md "Import cost"; the
guard is `tests/test_cli.py::TestPathsStayLight` (registry
`flag-paths-light`). The same day `termapy.protocol` stopped building
`GENERATORS` / `GENERATORS_FROM_ENTRY` at import, a crcglot 0.8.0
leftover that touched every language's `.generator` and so loaded all
eleven `crcglot.lang` modules for the one function that generates code;
it now reads `crcglot.LANGUAGES[lang]` there. The next cost is in
crcglot itself: building `crcglot.VERBS`, which termapy reads at plugin
load, imports every language generator though no verb generates code.

**2026-11-20, the plugins' turn.** A `--cli -e /print` one-shot took 650 ms,
180 of them the interpreter. `-X importtime` put the ZMODEM handlers at
80 ms (yesterwind-xyzmodem imports asyncio), the vendored XMODEM at 10 (it
imports `logging`), the boards table at 9 (`port_control` and
`importlib.resources`) and the stale-pyc scan at 13 (a stat per cached
file, 222 of them with five interpreters' caches in the built-ins folder).
Each library is now imported where its handler runs and the scan lists the
sources once: 404 modules became 338 and, on an idle machine, the median
one-shot 676 ms became 505 (best run 663 to 472). What is left is the one-shot's own:
Rich for the CLI console, `termapy.config`, and `crcglot.verbs` for the
`/proto.crc.detect` manifest, which today imports every comment style
(17 ms) rather than every language generator; that one is crcglot's to
fix. The guard gained `test_cli_one_shot_loads_no_handler_library`.

## 2026-10-18 — A name is honored at its size and access; `/mem.write` takes a value there

A named target is the symbol's whole extent and nothing past it.
`/mem.read` of a symbol with no type reads the unsigned integer of its
size when that is 1, 2, 4 or 8 bytes, and `/mem.write` at a named scalar
(typed, of such a size, or a register) takes a number in the address
grammar's vocabulary and encodes it at that width in the device's byte
order. Hex bytes remain the form for a literal address, an offset and an
array, bounded by the symbol a name points into. A type or a payload that
would run past the symbol's end is refused, and a symbol in `text` or
`rodata` defaults to `access: ro`, which every writing command refuses.
**Why:** a linker map knows two facts about every name, where it is and
how big it is, and the memory commands used only the first: `/mem.read
sCmdCount` asked for a type the map cannot supply, `u32` on a 2-byte
variable read the next one, and a byte-order-reversed hex payload was the
only way to set a register. Making the user spell the bytes of a named
value is the byte-order mistake the rest of termapy designs out.
**Behavior change:** `/mem.write gTemp 2C01` (bytes) is refused on a
named scalar; write `300` or `0x12C`. Bare digits are decimal, as in the
address grammar. **Where:** registry `mem-named-bounds` and
`section-default-access`; `tests/test_mem_commands.py`,
`tests/test_symbols_table.py`.

## 2026-10-18 — A build's ELF is the symbol source; pyelftools reads it

`/sym.import` reads an ELF as well as a linker map, and the ELF is the
preferred source. Its symbol table gives every name, address and size,
and its DWARF debug info gives each variable's C type: signedness, float,
pointer, enum, array element, struct members. A linker map has no types
at all, and its layout differs by toolchain. A type is written only where
DWARF states it plainly (registry `elf-types-or-none`). The format is
recognized by the file's signature before any text marker (registry
`converter-magic-first`), so there is no separate command. pyelftools
(public domain, pure Python, no dependencies) is a runtime dependency,
imported only inside the converter. **Why:** names without types made
`/mem.read` read every value as unsigned; every current 32-bit toolchain
writes ELF with DWARF because every debugger reads it. Measured on the
board build (XC32 v5, DWARF 2): 1,083 of the map's 1,097 symbols
identical, none missing, 180 more; the 6 that differ are map converter
errors (a function's `.rodata.<function>` constant pool named after the
function); 1.46 s per import. The map converter stays for toolchains
without an ELF, and as the only source of the linker script's named
regions. **Where:** `symbols/converters/elf.py`, `tests/test_symbols_elf.py`
(fixtures from GCC and Clang, DWARF 2 and 5, little and big-endian).

## 2026-10-19 — A name pattern reads one way everywhere

Every command that filters or picks names by a typed pattern reads it
through `matching.matches`: a wildcard (`*`, `?`, `[`) makes a glob
anchored at both ends, plain text means contains, and case is ignored on
every platform. A filter that matches nothing answers with no rows and
succeeds; a command that acts on what it picks (deleting files) fails
when it finds nothing, as it does for a name that is not there. **Why:**
the 2026-10-15 review (V4, decision 1) found six matchers: glob only,
glob-else-exact, glob-or-substring, substring, an exact-glob-regex-substring
ladder and regex, each with its own wildcard test, and misses that failed
in some commands and succeeded in others. `fnmatch.fnmatch` follows the
OS, so `/env pa*` found PATH on Windows while `/env path` failed. Chuck
chose contains for plain text (`/dev.lib pic32` keeps working), an empty
success for a miss (a script or agent tests the value), and glob-only for
`/sym.search` (its regex mode goes). Text search over prose or output
(`/grep`, `/find`, `/search`, `/help <term>`), identity lookups (ports,
symbols) and prefix completion are not name filters. crcglot's own
`algorithms=` and `form=` globs are crcglot's. **Where:** registry
`name-one-matcher`; `termapy/matching.py`, `tests/test_matching.py`.

## 2026-10-20 — A system name comes from the code: typed constants, never macros

The firmware says what a peripheral is for in one place a build keeps: a
typed constant. `volatile PortGroup *const SPI_PORT = &PORT->Group[2];`
reaches the ELF with its name, its pointer type and its value, so
`/sym.import` reads the initializer of every `const` scalar (registry
`elf-values-const-only`) and, when a pointer to a struct holds exactly one
loaded block's base, the merged table names that block's registers under
the constant's name: `PORTC_DIR` is also `SPI_PORT_DIR`, with the
register's address, size, type and safety trio unchanged (registry
`alias-from-pointer-constant`). An alias lives in the merged view only: it
needs the build half and the device half, is rebuilt with them, and goes
away with the code that defined it. **Why:** Chuck wanted system names
(`SPI_PINS`, not `PORTC`) and wanted them to come from the code rather
than from a hand-written board file whose addresses are copied and drift.
Of the three places such a fact can live, a `#define` does not survive
preprocessing (reading it would need DWARF macro info pyelftools does not
parse, or a C parser, ruled out with the register-table design), an
X-macro table was deferred with `feat/regs-table`, and a typed constant is
what every `-g` build already carries. The firmware side is one line with
external linkage; a `static const` pointer is folded away and never
reaches the ELF. A pointer to one register is a value, not an alias:
naming the register after it would collide with the pointer object's own
name. A pin is a pair, port and bit, so pin-level names wait for `const`
tables of structs (PinDiag's own tables) once struct-member access lands.
**Where:** `symbols/converters/elf.py` (`_constant_value`,
`_pointee_of`), `devices.alias_blocks`, `symbols/session.py`;
`tests/test_symbols_elf.py::TestConstants`,
`tests/test_devices.py::TestAliasBlocks`,
`tests/test_sym_commands.py::TestBlockAliases`; the ELF fixtures rebuilt
from `tests/fixtures/elf/elf_sample.c` with the constants added.

## 2026-10-20 — The /mem commands follow the output level

Every `/mem.*` command reads at the session output level, so it is as loud
or as terse as the rest of the prompt. The value a command computes is the
answer and rides the result channel (quiet and up), so a script in quiet
mode still gets it: `/mem.read gTemp` is `gTemp = 27`, `/mem.dump.quiet` is a
bare byte grid. Normal adds the readable context -- the dump ASCII column
and the symbol label. Verbose adds the locators that repeat what you
already know: the dump address column, the `(word 0x.. at 0x..)` after a
field read or write, the hex twin after a scalar read, and the `(was ..)`
before-value after a write or mask. The dump `addr=`/`ascii=` flags default
off and coexist with the level by raising it: `shown = flag OR the level
says so`, so `addr=on` forces the address column even at quiet, and the
level can only add a column a flag left off, never remove one a flag set.
**Why:** Chuck asked for /mem to be consistent with termapy's verbose/quiet
dial, and for a way to dump bytes with no addresses and no strings. The
dial already existed (`/term.output`, `cmd.<level>`, `cmd --<level>`) and
gated whole channels; the work was re-tiering the existing lines onto it
and moving the dump grid from the output channel (normal+) to the result
channel so quiet keeps the bytes. No raw-args re-parse: the flags became
plain off-default bools and the level is read with `ctx.output_level`. The
address column moved off the normal default deliberately -- it is the most
redundant element when you know where you are -- which is a visible change
to a plain `/mem.dump`. **Where:** `builtins/commands/mem.py` (`_verbose`,
`_normal_or_louder`, the dump column gates); registry `mem-output-levels`;
`tests/test_mem_commands.py`; the gold exercises every tier at the default
level.

## 2026-10-27 — The device moves bytes; termapy checks the addresses

A device's MEM commands read and write whatever address they are given.
Knowing the part -- its memory map, its registers, which reads have effects
-- is termapy's job, from the JSON that describes it (the device file, the
memory regions), because a chip's whole map carried in the chip does not
scale to the small devices termapy is for. What a device may add is a lock
of its own: a guard function injected at initialization,
`guard(addr, count, write)`, that sees every access before it runs and
refuses it with `ERR range`. With none, every address goes through. A MEM
line is answered in the wire spec's text whatever the board's reply
framing, as the C module writes its text beside `termapy_json.c`, so
`/mem.*` reads a board the same way in the TUI and over MCP. **Why:**
Chuck, when the MicroPython MEM module was planned with a memory map per
board copied from the vendors' manuals: "the code on the termapy side
would be responsible for checking ... supporting all knowledge about the
chip, in the chip does not scale to smaller devices", with "global locks"
in the embedded code as an injected guard. **Where:**
`boards/micropython/firmware/termapy_mem.py` (`Memory`, `direct`), the
monitor's `native` commands in `termapy_json.py`; registry
`board-mem-pure`, `board-mem-native-text`. **Open:** `termapy_mem.c` still
takes a map (`TermapyMem_Region`, the Unreleased "reference MEM module takes
the platform's memory map"), which this replaces with the same guard: a
branch of its own. termapy does not yet refuse an address outside the
part's JSON, so until it does a mistyped `/mem.read` on a board with no
guard faults the chip; the ESP32-S3 resets.

## 2026-10-29 — The output pane selects and copies; the fix is carried until Textual has it

Textual selects text in a widget that stamps its rendered lines with
content offsets and extracts the text under a selection. `Log` does
both; `RichLog`, the output pane's base, does neither, so a drag in the
pane selected the whole widget invisibly and Ctrl+C copied an empty
string, while `help/toolbar.md` said that drag and Ctrl+C copies. The
pane is now `widgets.SelectableRichLog`, which adds the two hooks over
the rendered strips (the copy is the text as shown: wrapped lines, table
rules, no colors) and drops a selection the moment its line numbers stop
meaning what they did (a clear, or `max_lines` trimming the top). The
find view is one too. **Why:** the terminal-level alternative (hold
Shift, drag over the whole screen, borders and all) is the one thing
people new to termapy reliably dislike, and the help already promised
the better one. The same change, made in `RichLog` itself, goes to
Textual as a pull request under its conventions (snapshot test,
CHANGELOG, black); when termapy's floor passes the release that has it,
the override goes and `LinkLog` subclasses `RichLog` again. With the
focus, which a click gives it, Ctrl+A selects every line. The keyboard
selects on the same hooks, which Textual offers for no log widget:
Shift+Up from the prompt selects the newest line and moves the keys into
the pane, where Shift with an arrow, Home, End, PageUp or PageDown moves
the selection's end; Escape clears it and returns to the prompt without
stopping a script, and any typed character goes back to the prompt. While
anything is selected the pane stops following new output. Chuck: up/down
and left/right both, or neither. This part stays termapy's; the mouse
half is what Textual could take. The Textual floor moves from 0.80 to 2.0, the
release with the selection API; whether the code already needs a newer
one is a chore of its own.

## 2026-10-29 — A command says how settled it is: stable, preview or prototype

Every command has a maturity, one of `MATURITY_LEVELS` in
`plugins/command.py`: **stable** is covered by termapy's compatibility
promise; **preview** works but may change in any release, outside it;
**prototype** is new and incomplete, and may change or be removed. A
family declares it on its root `Command(maturity=...)`, every subcommand
inherits from the nearest ancestor that declares one, and any of them may
override; an undeclared root is stable. `/help` shows it as a STATUS line
in green, yellow or red, and every listed row shows its level in a column
after the command's name, stable included, so no row reads as unknown
(Chuck, on seeing an untagged `/profile` among tagged rows: "everything
should be at some level"); the MCP catalog carries it on each entry and gives
the server's own level; a prototype family prints one note a session the
first time it runs. It is a label, not a gate: everything still runs.
Preview now: the MCP server and `/mcp`, `/dev`, `/sym`, `/mem`. Prototype:
`/board`, `/firmware`. **Why:** Chuck, "MCP, device files and sym files are
still in development and may change while the rest of the code is ready
for public testing", "so we know the edges of sanity". The models are
Node.js's stability index (colored banners, a warning for experimental
features), PEP 411's provisional packages (outside the compatibility
promise; graduate, stay or go), Kubernetes feature stages (written
promotion criteria) and Rust's stability attributes (an unmarked item
inherits its parent's). **Graduation:** a family becomes stable by a dated
entry here. The MCP server graduates when every host-access limit
`help/mcp-server.md` states is enforced, the 2026-10-29 security review's
Tier 1 and 2a; the others when their commands and file formats stop
changing.

## 2026-10-30 — One did-you-mean: case ignored, edit distance, a reach that grows with the name

A name that names nothing is answered with the names it most likely
meant, picked by `matching.closest` and phrased by `matching.did_you_mean`
(registry `did-you-mean-one`). It replaced four homemade copies (a
hand-written edit distance in `repl.py` for commands and flags, a private
import of it in the config editor, `difflib` in the profile loader) worded
four ways, and reaches the places that had none: config keys and names,
scripts and data-folder files, symbols and registers, devices and library
parts. **Why:** Chuck mistyped `pic32cm51641e00100` (a one for an L) and
asked that the user "work less from memory"; the algorithm had only to be
"good enough for the cases we will throw at it", and speed was not the
test ("waiting .3 seconds when you make a mistake isn't that bad"). **The
evidence:** 1,300 generated typos of termapy's real names (301 commands,
63 config keys, a PIC32CM's 2517 registers, 12 part numbers; dropped,
doubled, swapped and wrong letters, one-for-L and zero-for-O, case, two at
once) and ten words that are typos of nothing. Ignoring case was worth
about fifteen points everywhere, since neither old algorithm did. With it,
edit distance put the name meant first 94-100% of the time. `difflib`
scored about the same overall but failed where registers live: it does not
count a swap of neighbors as one edit, and its ties among numbered
siblings (SERCOM0 to SERCOM5) ranked 5, 4, 3, so `SERCOM_2USART...` never
offered SERCOM2; it also answered `status` and `config` with register
lists. A flat two-edit limit answered junk for short words (`foo` became
`/log` and `/os`), so the reach scales with the length typed: one edit up
to 4 characters, two up to 10, three beyond. A candidate whose length
alone is out of reach is skipped before its distance is computed. No
algorithm can tell which digit of a numbered family was meant, which is
why three names come back. crcglot keeps ranking its own algorithm names
(its knowledge, by the library boundary rule); termapy only phrases them.
The same day it reached every file a command looks for and misses
(Chuck: "can we extend this to file names? That could be very
useful"): the folder the command searched is listed, only the last
part of the typed path is matched, and the suggestion keeps the rest
as typed, so a mistyped vendor SVD path offers the whole corrected
path. It lists a folder only where the command could already read:
every site guards its path first or is unreachable over MCP, and
`/profile.validate`, which reads its path unguarded, is left without one.

## 2026-10-30 — A config file is laid out in one order, grouped by order and not by nesting

The config file is termapy's settings UI: a developer edits the JSON with
the editor's per-line help and validation. So its layout is part of the
interface, and it had drifted: every key a migration or backfill added
was appended, and Chuck's oldest config had 46 of its 50 keys out of
place (`serial`, port and baud, was 37th). `DEFAULT_CFG`'s order is now
the layout, in groups by what you configure, the settings edited most
first and the long button list last: identity, port, connecting, line
text, display, device replies, device profile, files, protocol tests,
startup and frontends, buttons. Every write goes through
`config.write_config_file` (registry `cfg-written-in-order`): load's
migration write-back, `create_config` and the config editor's Save, which
reorders what was typed rather than keeping it. A key the defaults lack
comes last. The v32 step makes every existing file be rewritten once.
**Related settings are grouped by order, not nesting.** `eol`, `eol_rx`
and `eol_markers` sit together as flat keys rather than an `eol` dict:
v28 named them for their `/term.eol` commands, `/cfg` looks keys up only
at the top level and in `serial`, and the editor validates by key name,
so a dict would have cost a migration and changes in all three for what
adjacency gives free. This settles the "future grouping decision" the
comment above `serial` used to leave open; only the pyserial arguments
are nested.

## 2026-11-01 — A command declares the config keys it uses, with how; the help derives the rest

Five long helps said "persisted via cfg echo" or "persist with `/cfg
eol`" when every `/term.*` setter and `/cfg <key> <value>` are
session-only and only the config editor's Save writes the file. Fixing
the sentences by hand was the second-class fix (Chuck: "you remember to
update the help"): the next command would forget again. So a command's
config dependencies are data, `Command(cfg={"eol": "appended to each
sent line"})`, a key path (`defaults.cfg_key_paths`; a bare leaf
resolves) to a phrase for how this command uses the value, validated at
load like a synopsis. `/help <cmd>` renders them as a CONFIG section
(key, live value, phrase) and one generated line on where a change
lasts, naming the config file; `/help <key>` is a new page (meaning,
value, the file and the key's JSON spelling in it, the commands that
use it and how); `/search` indexes the keys; the editor's help line
names the users; the MCP catalog carries `cfg`. The false sentences
were deleted, not replaced. A phrase rather than a role vocabulary
(reads / sets / seeds), chosen by Chuck from three: the ask was "the
dependencies and how they are used", and a phrase says it where a role
says less; it is the `help=` pattern applied to a key. The guard holds a
plugin module's literal config reads, and those of the `_helper`
modules it imports, to its declarations (registry `cfg-declared`); that
a declared key is really touched is review (`cfg-declared-read`). Found
on the way and parked for their own branch: `echo`, `hex` and `line_no`
only seed session flags at startup, so `/cfg echo on` changes nothing
visible, and `encoding` and `eol_markers` are captured into the reader
at connect. The editor's panel grew a fourth line for "Used by", which
exposed a message that had been below the fold: a `$(CFG)` in a value
was reported "variable - not resolved" because the editor expanded only
`$(env.NAME)`. It now tells an unset environment variable, an unknown
name and a known session variable apart, asking `variables.resolve_one`,
the namespace's one owner, whether a name exists.

## 2026-11-01 — One reader of a config value, with the table's default

A config value with a default is read through `defaults.cfg_value(cfg,
"path")`. `cfg.get("key", literal)` is gone from every module but the
table itself (`defaults.py`), the frozen history (`migration.py`) and
three readers of a file as written in `config.py` (`validate_config`;
`load_config`, whose `config_version` must read 0 when missing, not the
current version; `config_summary`), each allowlisted with its reason.
137 sites restated a default in a literal and five restated it wrong
(`echo_fmt`, `cli_prompt`, `request_err_pattern`, `border_color`, the
`/` prefix in the MCP server), so the same key had two defaults
depending on who asked. The sweep was an `ast` rewrite driven by the
guard's own finder, so the rewritten set is exactly the flagged set. A
subscript (`cfg["eol"]`) stays allowed: it is loud when the key is
missing, which a loaded config never is. A container default comes back
as a copy, as `default_cfg` copies, so no caller holds the table's own
list. Registry `cfg-read-one-reader`. The first half of H1 in the
2026-11-01 config review; the schema table is the second.

## 2026-11-02 — A command declares that it reports state, and /help runs it

`Command(state=True)` says that running a command bare reports its current
state. `/help <cmd>` runs it and shows the answer in a CURRENT STATE section
right after STATUS: a short value in full, a record's rows, a list's rows, and
past twenty rows the start and a link to the rest. Chuck asked for it
because the pages that showed live state were the hand-written ones: of 27
bare-query settings, 8 showed their value. A hand-written state line is the
second-class solution the `cfg=` declaration replaced, with a second defect:
the page and the command can disagree (`/help port.mode` built its own frame
text, and `/help port.dtr` said `?` with the port closed).

The word is `state`, not `status`, because STATUS is already the page's
maturity section. It is not `shows`: `/term.echo` reports state bare and acts
with an argument, so a click on it must not run it, and `shows` includes
viewer-openers. It is a plain boolean with no config key to turn it off; the
renderer handles size, so a declaration has nothing to tune.

The read is the ordinary dispatch path at the silent level, so the capability
gate still answers and `Not connected.` is shown as the state. The promise is
behavioral, so its guard is too: every tagged command is read twice against a
connected DEMO and the session, the files and the wire are compared (registry
`state-read-immutable`). A query in name is not always a query in fact, and
these stay untagged with their reason in `STATE_EXEMPT`: `/port.info` and
`/port.chip` open the port on Windows while disconnected to test whether it is
in use, `/mem.info` sends `MEM.INFO`, `/cfg.info` writes its report, and
`/app.ver.info` calls PyPI.

The hand-written state lines on the twelve port settings and signal lines are
deleted, their prose kept: the value now appears once, and it is what the
command answers. The green line's label also named a signal's direction
(`DTR (out)`); `Show or set` and `read-only` in each command's help say the same.
Summaries on a family's page (`/help port`, `/help cfg`, `/help sym`) stay
hand-written, because no single command gives them as one line.

## 2026-11-02 — The config schema is one table, and one validator answers for all three surfaces

Every config key is one `CfgKey` row in `defaults.CFG_KEYS`: its default, its
kind, what bounds it, and its help. `DEFAULT_CFG`, `CFG_HELP`, `CFG_CHOICES` and
`MANAGED_CFG_KEYS` are views of the table under their old names, so no consumer
moved. `config.check_cfg_value` reads the kinds, and a load, the config editor
and `/cfg` all ask it. The 2026-11-01 review's H1 and H2: the schema lived in five
places, "is this value OK" had three answers, and validation never refused. The
editor's baud list lacked 110, 600, 14400 and 28800, which a load accepted;
`/cfg.auto max_lines 0`, `encoding nope` and `config_version 99` all succeeded.

A new key is one row, in its group, because the table's order is the layout of a
config file. Kinds are a closed list with one check each, and a test holds every
row to it. There is no setter field: who sets a key is the `cfg=` declarations'
job. `/cfg` now refuses what the check refuses (`Invalid max_lines: 0 (must be a
positive integer)`) and `config_version` by name. A non-standard baud rate stays
allowed, since some hardware needs one: it is a finding with `refuse=False`, so a
load warns, the editor shows yellow and `/cfg` takes it with a note. The editor
keeps the two things only a live editor can say, whether a port is plugged in and
that a rate is custom.

The messages are now one vocabulary (`must be true or false`), replacing
`expected bool, got str` in load warnings and `must be positive` in the editor,
which it showed for a key that may be zero. Refusing also closed a gap: `/cfg` set
a path key without `/cfg.auto`'s sandbox check, and `file_xfer_root` was not on the
list at all. `port_control.PORT_PROPS` stays as the pyserial attribute map, held to
the table by a test.

## 2026-11-02 — A status says what it means

`stable` reads "tested and part of the standard release" and `preview` "works
and is used daily, but may change in any release". Both used to lean on
"termapy's compatibility promise", in the words the 2026-10-29 entry chose, and
no document ever defined one, so the phrase claimed something that did not exist.
Chuck's definition: stable means tested and part of the standard release.

## 2026-11-02 — A config load ends where a fresh start on that config would

Chuck: "It is very important that the ENTIRE state of the app is controlled ...
so the cfg always loads to a known state (if the user changes settings then
that is on them)." Measured by starting on config B in one process and arriving
at B from a used A in another, the config dict always matched and the session
did not. The TUI kept eight things, the CLI two, and a wider probe that flipped
every setting by its declaration found three more: `/env.set`, a running
`/run.record` and an open find bar. The cause was two paths: the CLI and MCP
rebuild the context on a load, the TUI reset a hand-kept subset, and neither
knew about module-level state.

There is now one reset, `TerminalHost._reset_session`, and a guard that compares
each frontend with a fresh start. Chuck's answers settled the choices it needed:

- **User variables reset.** So do `/env.set` values, `{seq}` counters, the device
  profile and `/find.max_count`. A capture and a recording stop.
- **The port follows `auto_connect`.** The TUI used to reconnect any port that was
  connected, whatever the new config said.
- **`color` and `output_level` are config keys** (v36), so a file can set every
  session flag. `echo_repl` stays keyless: its right default is per-host.
- **Startup flags hit after the load.** `--no-color` and `--quiet` outlast every
  load, as do a host's rules (MCP's JSON stays uncolored, quiet and without echo).

Two calls were made while building it, and either is one keyword to reverse. An
editor Save counts as a load, so the session resets, but a connected port stays
connected: a saved edit is not a request to drop the link. And a port change from
the title bar or picker is not a load at all, since the config did not change; it
used to run the whole switch, which would now have wiped the session.

Session state goes in `ctx.ns()`, which this reset empties. The first build reset
the `/find` globals from an `on_config_load` hook, the smaller change, and its guard
accepted a hook or a namespace alike. Chuck asked why state `ns` exists for was not
in it, and there was no reason. `/find` moved, and a hook no longer satisfies the
guard: module state needs an entry in `MODULE_STATE_OUTSIDE_NS` saying why. The
`/run.record` file and the replay guard stay outside on their merits, a cleared dict
cannot close a file and a replayed `/cfg.load` must not clear its own guard. The
`/env.set` values and the user variables followed once transforms and `expand_vars`
took a `ctx`; launch and context variables stay module-level as the process's, and
`SESSION_*` as the running script's, which outlasts a `/cfg.load` inside it.

A key that starts a flag is marked `session_flag`, and `/cfg` moves the flag with
the key. It used to change only the dict: `/cfg.auto echo false` answered `False`
while `/term.echo` went on answering `on`.

A script is not a load. `/run`, the Scripts button and the Run menu start one the
same way and reset nothing (registry `script-start-one-way`): it sees the session
it was launched into and leaves its changes behind. One that needs a known start
says so with `/cfg.load` as its first line, and `termapy --run` gets one anyway,
being a fresh process.

Restoring state when a script ends was considered and rejected. It protects what
runs after a script but not the script itself, which was the concern, and it
needed exceptions for serial settings and setup scripts. The picker used to clear
user variables and freeze `$(SESSION_*)` where `/run` did neither, so one script
behaved two ways depending on how it was launched. Now the picker clears nothing
and every outermost script freezes the moment.

## 2026-11-03 — The words commands share explain themselves

Chuck had forgotten how `cycle` works: only the plugin author's page said, and
`/help cycle` was an error. `--json` and `--quiet` work on every command, and no
page said that either. Tooltips were the obvious fix, but they exist only in the
TUI, so the CLI and an agent would have got nothing. Pages are the foundation and
tooltips a surface on them: `idioms.IDIOMS` is one table, `/help cycle` and
`/help.idioms` read it, and a synopsis word links to its page by being in the
synopsis, with nothing for a command to declare.

A page lists the commands that take its word, generated from the registry. Chuck
thought `cycle` was on every enumeration; it is on four. Closing that gap is its
own branch, and the page stays true either way.

A hidden command now gives way to a config key or an idiom: `/help color` used to
open the legacy alias's page rather than the key's, and `/help verbose` would have
done the same to the idiom.

A tooltip gives the answer rather than the address. Chuck, looking at a config
key's link that said only "Click to run: /help output_level": "the tool tip saves
the trip". Every definition was already written once (`help=`, `CfgKey.help`,
`Idiom.summary`), so a link looks up whatever it names at hover, in `/help`'s lookup
order (registry `link-explains-itself`). No link carries its own text, so none can
disagree with the page it opens, and a plugin's command is covered by its `help=`.

A help page shows what is about this command (registry `help-page-specific`). Chuck:
"I hate seeing a command that toggles a mode have a full page of help." `/help
term.hex` was 32 lines, and 9 of them were the same on nearly every page: a `stable`
STATUS, an all-yes AVAILABLE, the sibling list, and where a config change lasts. Those
now appear only when they are news. `--verbose` is the existing way to ask for more, so
it prints them in every frontend, and in the TUI they are a hover away, on the
command's name or the config key.

A row no longer prints its level. Chuck: the column put the status "a bit too much in
people's faces", and most commands are the tested, released system. A name not yet
stable is italic with its level in the tooltip, and stable goes unmarked, which reverses
his own 2026-10-29 choice of a column on every row. A row in a plain terminal shows no
mark; there the page's STATUS, `/help.group`'s LEVEL column and the MCP catalog carry it
in text.

A tooltip has a shape, because the name's was a wall of same-weight lines. The
definition leads in bold, the click line is last and dim, and blank lines part them.
`Link.tip` takes pieces as well as a string, so the level and the flag names can carry
the colors they have on the page; a piece's text is literal, so no markup reaches a
parser. Chuck chose this over plain text knowing it widened a published type.

## 2026-11-03 — Under MCP termapy is conservative, and no flag widens it

An MCP client never reaches a shell (registry `os-never-under-mcp`), never renames or
deletes a file (`mcp-no-file-management`), and never writes into `plugin/` or `viz/` or
over a file that exists (`mcp-no-code-writes`). Chuck: "/os should NOT be allowed under
MCP, that is an escape to freedom", and "most things with rename and delete should be
off limits". Agents lose nothing they cannot do without: captures pile up until a
person removes them, and a new capture takes a new name.

`confirm=true` stopped being the control for these. A client sets it itself, and the
gate behind it reads only the outermost line, so `/repeat count=1 cmd=/plugin.delete x`
deleted with no confirm at all. A capability is checked in dispatch, and a probe of
every nesting form found it holds. It stays the control for `/mem.write` and a
profile's destructive device commands, until that gate moves into dispatch (Tier 2a of
the 2026-10-29 security review).

No new capability, and no opt-in flag. `interactive` already means a person at a
terminal, and already refused `/os` and `/log.delete`; a test fails if MCP ever gains
it, so granting it for approval prompts would have to be decided rather than happen.
Chuck on the flag: "I don't want to give mcp access through a flag."

These are limits on termapy's own commands, and they are not containment. A client
that can write files some other way needs only to learn the folder names, and Chuck
was plain about that: "that isn't my problem". The MCP client's own permissions remain
the real boundary, as `help/mcp-server.md` says.

## 2026-11-03 — An MCP server finds its project's config, and may switch within it

Amends 2026-05-03, "One MCP server per config with a profile". Its reasons stand for a
device: one process owns one port, and two devices at once are two servers. But
`/cfg.load` has worked under MCP since 2026-05-10, a week after that entry, while the help
still said "No hot-swap". So `termapy --mcp` with no config worked by luck: the working
folder happened to be the workspace, which Claude Code's docs do not promise, and an agent
ran `/cfg.load m3_bin`.

Chuck's rules (registry `mcp-finds-its-config`): from `CLAUDE_PROJECT_DIR`, the project
root Claude Code sets for a server so it need not depend on its working folder, or else
that folder, use the first of `./termapy_cfg`, `./src/termapy_cfg`, `./source/termapy_cfg`.
Start on a config named at launch, else the only config, else the only `mcp_*`; with
several `mcp_*`, the first whose port opens. "It should continue on", so a second server
moves to `mcp_cfg2` when `mcp_cfg1` is busy. Otherwise start with none and tell the agent
what it can load: "you have a path to be explicit and you have a fall through."

"The highest priority is the command line, everything else is hierarchical convenience."
So a config named at launch is the only choice: if it does not exist the server exits with
an error, as `--cfg-dir` naming a missing folder does, instead of an agent carrying on
with another device's config. A config named by its path brings its folder. And an agent
cannot move a server off a config the command line named: `termapy-left` would otherwise
drive the right board under a name that no longer says so. Only a config the rules chose,
or none, can be left, which keeps the no-lockout case. That is also Chuck's daily setup:
`termapy-a` and `termapy-b` are two identical entries naming no config, "so I can debug
two ports at the same time", and the agent loads a device into each.

Unless the launch named a config, an agent may load any in that folder by bare name,
because "those are related to your project". Pinning every server to its first config was
considered and dropped: with several devices, "you don't want to be locked out". A `.mcp`
manifest was rejected
because a project's `.mcp.json` already names a config, and an `mcp-enable` config key
because, with loading open, it would only pick a default. A "never for agents" key is the
one use that would earn it; not until a device needs it. There is no fallback to the OS
config folder: a user-scope server enabled in an unrelated project must not see the
user's other configs.

The chain needed `exclusive=True` on the open (registry `port-open-exclusive`). Without it
only Windows refuses a second open, and on Linux or macOS a second server would share the
first device and split its bytes. The chain loads each config before trying its port
rather than trial-opening first, because an open and close can reset a board through DTR.

## 2026-11-04 — A raw traffic log is pyserial's `spy://`, documented and not wrapped

Chuck: "document it as a 'feature' and just allow pyserial to do its thing." termapy passes
a port string to `serial_for_url`, so `spy://COM3?file=traffic.txt` already logs every byte
in both directions, and `help/ports.md` says how to use it and what to expect. No code.

Three ways to wrap it were considered and dropped, because each traded a free feature for
code of our own: recording the bytes in `SerialEngine`, a `/cap.serial` command that reopens
the port (a reset on an auto-reset board, at both start and stop), and a `spy_file` config
key. So pyserial's limits are ours, stated rather than fixed: every connect starts the file
over, a serial number is not resolved inside the URL, and `raw` fails on a file.

The one thing termapy does change is where the file goes (registry `spy-log-in-cap`). Left
alone, `file=traffic.txt` landed in the working folder, usually a project's root, against
`writes-in-cfg-folder`. Chuck: "I would like for the user to ONLY provide a relative path and
the file goes in the cap folder." So `config.open_serial` moves `file=` under the config's
`cap/`, and refuses a full path or a `..`, in every frontend and under no flag.

Under MCP that keeps the URL away from `plugin/`, `viz/` and the rest of the disk. Inside
`cap/` a log may replace a file, and an agent may do that too: Chuck, "It is ok to overwrite
files and send to a comport." So a `spy://` log is the one user-named exception to "a write
never replaces a file" (registry `mcp-no-code-writes`). For the same reason there is no check
on device names: `file=COM4` is a relative path like any other. On the Windows 11 bench it
makes an ordinary file; other versions were not tried.

## 2026-11-04 — An agent may load any config in the project, however the server started

Amends 2026-11-03, "An MCP server finds its project's config", which refused to move a
server off a config the command line named. Chuck: "It is better functionality to have the
file loadable by the agent. Take out whatever mechanism we have in place to lock out changes
under mcp." An agent may want the config a user just edited, or a different one, and the lock
never held the device anyway: `/port` could move a named server to another port. So
`config_fixed` is gone, and naming a config at launch picks where a server starts.

The command line still comes first at launch: a named config that does not exist stops the
server rather than letting it start on another. `termapy-left` now means the left device only
until an agent loads another config or moves its port, and the help says so. No port lock was
added either, for the same reason.

What did not move: `/cfg.load` takes a bare name from the project's folder and nothing else,
because a path or a stray file would be rewritten as a config and its folder's plugins run.
Renaming and deleting a config still need a person.

## 2026-11-05 — Under MCP a write may replace a file inside the config's folder

Reverses the "over a file that exists" half of the 2026-11-03 entry, and with it the 2026-11-04
entry's treatment of a `spy://` log as an exception. Chuck: "mcp should be able to write json,
cfg, run etc to its own folders. My concern is writing outside of folders", then "Yes mcp can
change files". The refusal was the assistant's extension of 2026-11-03, whose quotes cover `/os`,
rename and delete; "overwriting destroys a file as a delete does" was its reasoning, not his. It
stopped work an agent needs: re-running a script with a fixed `json_file`, updating its saved
profile, `/run.legacy --fix`.

`ctx.fs.guard_replace` now refuses only a file outside the active config's folder, or any file
with no config loaded, and no flag lifts it (registry `mcp-no-code-writes`). The cost is accepted:
an agent can wipe a capture by reusing its name, though it still cannot delete one.

What did not move: `/os`, rename and delete, and writing into `plugin/` or `viz/`, whose Python
runs at the next load. `/cfg.new` over an existing config still needs a person's yes, and
`/firmware.copy`, `/board.firmware` and `/run.record` never overwrite for anyone.

## 2026-11-05 — termapy keeps a diagnostic log, one file per process

Chuck asked for a review of the glue (exceptions, logging, utilities, threading), which "just
does whatever it needs to without a lot of thoughtful consideration." The census found about
forty broad catches with three markers for a reviewed one (`BoundaryException`, a `# noqa:
BLE001` that ruff does not check, none), no Python `logging` outside the vendored tree, and no
traceback kept anywhere: dispatch reported a handler's `KeyError('port')` as `Plugin error (x):
'port'`, and `show_traceback`, whose help promised stack traces, was read by nothing.

**What it records.** Lifecycle and failures, not the transcript: the process (pid, Python,
platform, command line), each frontend and each switch between TUI, CLI and vt100 ("a major
thing", Chuck), each config load and every file it brought in (the load report's rows, so the
folder plugins a session runs are named), each on-connect command with the config key it came
from (so a script it starts reads as the config's), ports opening and closing, the reader
stopping, script and proto runs, and every broad catch's traceback beside the command that
raised. The TUI's `$(FRONT_END)` became `tui` (it was `textual`), so the log, the mode loop
and the variable name the frontends `tui`, `cli` and `mcp` alike; `/mem`'s audit line had
kept its own map from the old name. The session log stays the record of what was typed and what the device sent; copying
it would make two files that drift and would put device data in a file meant for bug reports.
Per-command tracing, if ever wanted, is an opt-in DEBUG level, not built.

**Where.** The config root's `log/` (his choice: where he already looks), else `log/` in the app
state folder, so a log never creates a `termapy_cfg/` for an MCP server or a quick session.
`TERMAPY_DIAG_DIR` overrides both, which is how the test suite keeps its logs out of the
checkout's own folder.

**One file per process, not one shared file.** Several termapy processes run at once (the TUI
and MCP servers on one project). Python's documentation says logging to one file from several
processes is not supported: on Windows an append is a seek and then a write, so two processes
overwrite each other's lines, and a file another process has open cannot be renamed, so
rotation fails. A file per process needs no lock and no platform code. A start prunes the folder
to the newest 100 and never deletes a file whose process is running; a file stops at 1 MB.
The count is high because every run makes a file, a `-e` one-shot and an MCP start included,
so twenty would let a script's loop push out the session worth reading. It is a constant, not
a setting: the app folder's `config.json` has no keys yet, and the first should come from a
need this number turned out not to meet. SQLite was considered and
declined: it would solve the sharing, but the log would stop being readable with an editor or by
an agent, and a live database in a synced folder (OneDrive) risks a corrupt copy.

**How it is called.** `diag_log.info`, `.warning` and `.exception`, never `logging` directly:
`logging` costs tens of milliseconds to import, so it loads at the first record and the
print-and-exit flags never pay for it (registry `flag-paths-light`; `TestPathsStayLight` now
checks it). The version is written before the first warning or error rather than at start,
because reading it costs ~50 ms a CLI one-shot would otherwise pay on every run. The handler is
on the `termapy` logger and the vendored libraries', never the root, so the MCP SDK's own
`basicConfig` behaves as before.

**The rule.** Every broad catch records its exception or re-raises (registry
`broad-catch-logged`, an `ast` guard), and the line the user sees names the type and the log
file. The guard checks what the body does rather than how the catch is spelled, so
`BoundaryException` stays a published name but is no longer the only mark of a reviewed catch.
Catches that only guessed at what could raise were narrowed instead (Rich's `ColorParseError`,
Textual's `OptionDoesNotExist`, pyserial's modem-line reads, `parse_format_spec`'s
`ValueError`), and a `try` around code that cannot fail was removed. `show_traceback` is removed
(config v37): the traceback is always in the log.

## 2026-11-05 — Every frontend's session log is the same kind of file

Chuck: "there is an mcp log that appears to be an irregular log file, why wouldn't this just be
another log file". It was separate for one good reason, a TUI and an MCP server can run on one
config at once and a file two processes append to is unsafe on Windows, and irregular for no
good one: `mcp/session.log` in a folder of its own, no timestamps at all, its own line markers,
a second writer in `mcp/server.py` that reopened the file per write, and its own command family
(`/mcp.log`, `.dump`, `.path`).

Now one writer, `session_log.SessionLog`, owned by `TerminalHost` and used by the TUI and MCP
alike: every line `[stamp] <marker> <text>`, with `>` sent, `<` received, `#` termapy's output,
`$` an MCP request and `!` a failure MCP recorded, and every session framed by Session Start and
Session End. The files stay two, named alike beside the config: `<cfg>.log` (or `log_file`) and
`<cfg>.mcp.log`, a sidecar that a config rename carries. A load moves an old `mcp/session.log`
there; nothing else was ever written to `mcp/`, so an emptied folder goes too.

`/log.list`, `/log.show {name}` and `/log.dump {name} {N}` reach either log from any frontend
with a config, the CLI included, which is what `/mcp.log.dump` did for an SSH session. Behavior
removed: `/mcp.log`, `/mcp.log.dump` and `/mcp.log.path` (the path is in `/log.list`'s data).
Behavior changed: a word where `/log.dump`'s count goes is a log's name, so `/log.dump abc` says
`Unknown log: abc` rather than showing the usage. Two MCP servers on one config would still
share `<cfg>.mcp.log`; the two server slots normally run different configs, so that is noted
rather than designed around.

## 2026-11-06 — A typed baud rate is a standard one unless it is asked for as custom

Chuck: "the baud rate allows ANY number, that is high risk for typos". The New Config dialog
already guarded against it, a list of standard rates unless its custom box is checked, but
everywhere else a rate is typed took any whole number. `/port.baud_rate 11520`, `/port.mode`
and `/port.connect` set it silently, `termapy --new` and `/cfg.new` derived `custom_baud: true`
from it, and `/cfg` and the config editor only warned. The 2026-11-02 schema entry had made a
non-standard rate deliberately "unusual, not wrong", since some hardware needs one.

Now one rule, `config.check_baud`: a rate on `STANDARD_BAUD_RATES`, or any from 300 up when
asked for as custom. A config asks with `custom_baud`; a command that sets a rate asks with
`custom=true` (`/port.baud_rate 9460 custom=true`, also on `/port.mode`, `/port.connect`,
`--new` and `/cfg.new`), read by one `parse_bool` reader, `port_control.take_custom`, absent
meaning false, which also sets the session's `custom_baud`. Without it the rate is refused
and the error names the remedy. `scripts/throughput.py` takes `--custom-baud` for the same
reason. The non-refusing finding that existed only for this (`CfgFinding.refuse`) is gone, so
the editor shows the rate red and `/cfg` refuses it; a load still only warns, as loads do.
Behavior removed: a non-standard rate without asking, and `new_config` guessing
`custom_baud` from the rate. None of the configs in use had one.

## 2026-11-06 — Every function is annotated, and ruff's ANN checks it

Reverses ANN's place on the 2026-10-17 list of ruff families not planned. CLAUDE.md asked for
type hints from the start, but no gate checked them, and ty checks only what is annotated: an
unannotated parameter is unknown to it, so a misspelled method on an untyped `ctx` passed. Now
ruff selects `ANN` over the gate's whole scope (`src/`, `scripts/`, `examples/`), with `ANN401`
(an explicit `Any`) off, since an `Any` is a statement rather than an omission. Exempt: `tests/`,
where pytest's fixtures and test functions go unannotated by convention, and a board's firmware,
which runs under MicroPython and which ty already skips. Typing the 212 functions that lacked
annotations found a real bug at once: `/search` failed with an `AttributeError` whenever a loaded
profile had device commands, because it handed a device command's view to `resolve_long_help`,
which reads attributes only a `PluginInfo` has. **Where:** `[tool.ruff.lint]` in
`pyproject.toml`; the pre-commit hook and `release_prep` run `ruff check`.

## 2026-11-07 — JSON is laid out for a person on screen and stays one line in a pipe

Chuck: the board should stay JSON-native, with JSON a person can read, rather than switching to
the text REPL. `json_style` (`compact|indent|color`) shaped only termapy's own envelopes, so a
board's JSON lines printed raw whatever it said. Now the setting covers every JSON line on screen,
the board's included (`markup.received_json_markup`), and is two settings instead of one enum:
the `json_fmt` section, `highlight` (on) and `indent` (0, 2 or 4, default 2; 0 is one line,
as in `JSON.stringify` and `jq --indent`), set by `/term.json_fmt.highlight` and `/term.json_fmt.indent`.
Highlighting is separate from `color`, the terminal's ANSI color, and shows only when that is on.
**Laid out for a person only:** the TUI and a CLI at a terminal (`ReplEngine.screen_json`) get
the layout; a pipe, a file, MCP and the session log get one line per JSON value, so
help/cli.md's promise to a program reading stdout line by line holds with the new defaults.

This reverses the 2026-10-30 entry's "only the pyserial arguments are nested" for one more
section, Chuck's call. What it cost is what that entry named: `/cfg`, the session store and the
TUI's confirm learned to find a key through its path (`defaults.cfg_slot`, `store_cfg`), so a
nested key is set as `/cfg json_fmt.indent 4` or by its unique leaf, `/cfg indent 4`. The
section and its command are named `json_fmt` (`fmt` as in `echo_fmt`), not `json`: `/help json`
is the `--json` idiom's page and `/help` reads a config key before an idiom, and `.json` on a
command's name asks for a JSON answer, as `.quiet` asks for a level, so no command may end in it
(registry `suffix-words-reserved`). It was `/term.json` and `json_display` for an afternoon,
unreleased, until Chuck found the two `.json`s colliding. Config v38 maps `json_style` across
(`indent` turns highlighting off; `compact`, which every config was written with, takes the
defaults). Behavior removed: the old `/term.json compact|indent|color` and `cycle`; bare
`/term.json_fmt` reports both settings.

The same rule took two more names off the suffix words, also Chuck's call ("do the right thing
without worrying about the existing code"). `/ping.quiet` (each round trip without the reply's
text) is now plain `/ping`: the reply's text is its detail, shown at `.verbose`, and
`/ping.quiet` is the level, the summary alone. Behavior changed: bare `/ping` no longer prints
each reply. The hidden `/term.verbose` alias is gone; `/term.output verbose` is the command.

## 2026-11-07 — The terminal is line-based; the TUI gets no keystroke mode

Chuck: line-based tooling is the design, not a gap. The device collects characters until a line
ending and acts on the whole line; editing, history and type-ahead are termapy's. Dropped as a
goal: a keystroke mode and a screen emulator in the TUI, which had been planned as the way to
match TeraTerm's terminal. A console termapy did not write uses `--vt100`; Phase 2 of
[vt100-build-plan.md](history/vt100-build-plan.md), an emulator with no display that an agent reads,
stays open. The argument is [why-line-based.md](why-line-based.md). **Where:** review only.

## 2026-11-08 — A port on the command line opens its own config

Chuck wanted `termapy COM1 9600 8N1` to work the way `termapy foo.cfg` does, for the "just a
terminal" use of 2026-10-29. The positional named a config only. Now it is tried as a config
first and then as a port, as ssh tries a `Host` alias before a host name and tio a profile before
a device, so a config always wins its name. A port is one `port_control.port_present` finds (a
device name, a USB serial number, a reserved port, a URL) or one a quick session opened before.
The words after it are `/port.connect`'s settings, read by its reader, and flags may go anywhere
on the line (`parse_intermixed_args`).

A quick session is a real config, never a temporary one, because its log, history, screenshots
and captures all live in a config's folder. It is `quick-<port>` (`config.quick_config`), one
per port so that two termapys on two ports share no file, created at the first open, updated
with the settings typed after the port, and kept, so `termapy COM3` opens with what it had last.
It lives in the OS user folder, never a `./termapy_cfg` (registry `quick-open-outside-project`):
a project gains no config, which would also change the config its MCP server starts on by
itself. `--cfg-dir` and `TERMAPY_CFG_DIR` still decide where. `--mcp` keeps its own lookup, a
config in the project's folder, and never opens a port for its positional.

Settings after a config are refused rather than laid over it for the session (`termapy foo 9600`,
as minicom's `-b` overrides its configuration): every frontend's start, the TUI, CLI, VT100, web
and protocol runner, would have to carry the override, with a rule for a frontend switch.
**Where:** `tests/test_quick_open.py`.

## 2026-11-08 — A command's table or status page shows at quiet

Found testing quick open: `termapy COM9 --quiet --cli -e "/port.mode"` printed nothing, and so
did every list and status command at quiet, because dispatch printed `CmdResult.view` on the
output channel (normal and up). That broke the 2026-10-20 rule that the value a command computes
is its answer and rides the result channel, and `--quiet`'s own help, "command results only".
Now dispatch prints the view on the result channel (registry `view-is-the-answer`): quiet shows
the table or page, silent shows nothing, a JSON or MCP caller still gets the records alone.
`ctx.io.result_segments` is the result twin of `output_segments`, so a quiet table keeps its
clickable cells in the TUI. Behavior changed: at quiet, every list and status page now prints.
A handler that prints a listing or a file by hand on `ctx.io.output` (`/cfg.dump`, `/log.dump`,
`/firmware.dump`) still shows it at normal and up only.

## 2026-11-08 — A value is typed, and a table answers its count

Found testing quick open: every table but `/port.chip.list` set `value` to the newline-joined
names of its rows, so a `--json` or MCP envelope carried them twice, 58 `NAME=value` lines
beside `data` for `/var`. Chuck: a non-JSON answer gets the table, and under JSON "your result
is something like X records, which is a count of items, and data contains the list/tree form".
And the count is a number, not `"58"`: the JSON is for the AI first, so it gets typed data, not
"data soiled with human shortcuts". `data` already had real JSON types (2026-10-15); `value`
never did, because every handler spelled it for a person at the source.

Now a value carries its natural type (registry `value-typed`): an int count, a bool switch, a
str, None for nothing. A JSON envelope and MCP pass it through (MCP's `None`/`""` coercion
compares by equality, so `0` and `False` survive); the REPL spells it for a person at its
boundary only, through one function, `scripting.value_text` (a bool as `on`/`off`, the boolean
vocabulary's answer), at the three places a value becomes text: `$(X) <- cmd`, a `/cap.poll`
cell and `/help`'s CURRENT STATE line. `config.cfg_value_text` spells its scalars through it.
`CmdResult.table` takes no `value` any more and sets `len(records)` itself (registry
`table-value-is-count`): the constructor is the guard, and an empty list answers `0`, so
`/help`'s state section shows an empty table as its own `<title> - empty` line rather than the
value. Behavior changed: every list's captured value is its count (`$(N) <- /run.list` is a
number; `$(env.X)` reads one environment variable where `/env.list X` once gave `X=value`), and
`/port.chip.list`'s `"12"` is `12`. The audit of every other `value=str(count)` and `"on"`/`"off"`
answer, and of composite tokens such as `/port.mode`'s `115200 8N1`, is the next branch, as the
2026-11-06 `data` audit was its own. **Where:** `tests/test_views.py`, `tests/test_scripting.py`,
`tests/test_var.py`, `tests/test_mcp_server.py`.

## 2026-11-08 — A plugin never reads `wants_data`; it returns a view and dispatch chooses

The same test found `/port.list` printing nothing at `--quiet` after the entry above it: it had
never become a table. It branched on `ctx.wants_data` and printed its rows by hand, as the
`CmdResult.data` bullet of CLAUDE.md told a "LARGE listing" to, while the list bullet two lines
down said never; the `list-one-format` guard checks only the data shape of `.list` and `.lib`
names, so seven commands kept their branches. Now no module under `builtins/` reads
`wants_data` (registry `plugins-never-read-wants-data`, an `ast` guard with no allowlist): a
handler returns `CmdResult.table` or `CmdResult.record` and dispatch prints the view for a
person or hands the data on. `/port.list` and `/sym.search` are tables; `/port.usb` (the tree as
data, its drawing the page, the serial-port count the value), `/mem.dump` (its hex grid the
page, the hex string still the value, as help/memory.md promises) and `/firmware.dump` are
record pages; `/var NAME` is a record shaped like one row of the table, and a name nothing
defines fails with `Unknown variable: $(NAME)` and a did-you-mean, as `/print` already said;
`/proto.run` always carries its results as `data` and its narration is progress on the output
channel, which quiet, MCP's default level, hides; `/ping` asks `json_layout`, which answers
`(0, False)` for a caller that wants data. Behavior changed: `/firmware.dump`, which the entry
above left at normal and up, shows at quiet, the file being the answer; `/var MISSING` fails
where it reported success with an empty value; `/port.list` prints `Ports - empty` for no ports
and `/sym.search` an empty table for no match; `/proto.run --json` at normal carries the
narration in `output_lines`.

A table is fitted to the frontend (registry `table-fits-the-frontend`), which the port table
needed: `Column(drop=)` ranks a column's expendability and `Column(hide_empty=)` hides one no
row fills, and dispatch passes `IOHandle.width()`, the output pane's width in the TUI (posted by
`LinkLog.Width` on resize, held for the dispatch workers), the console's less the gutter in a CLI
at a terminal, None in a pipe. `port_format.PORT_TABLE_COLUMNS` is built from the schema the
picker and `--ports` already used (`PORT_COLUMNS`, `COLUMN_HEADERS`, `DROP_ORDER`,
`OPTIONAL_COLUMNS`), so the three agree; moving the picker and `--ports` onto the view is a
follow-up. **Where:** `tests/test_architecture.py`, `tests/test_views.py`,
`tests/test_port_commands.py`, `tests/test_sym_commands.py`, the CLI gold.

## 2026-11-08 — Every value is typed: the audit the entry above deferred

The same day, every `value` a handler spelled for a person became its own type (registry
`value-typed`, now a guarantee). Counts are ints: `/sym.info`, `/sym.load`, `/mcp.info`,
`/profile.info`, `/var.clear`, `/repeat`, `/run.last`, `/grep`, `/find`, `/log.dump`, `/mem.write`'s
byte count, the folder deletes, `/term.usb_db`, `/cap.poll`'s samples, the demo `/traffic.*`
counts. Switches are bools: every `_bool_setting` and `_cfg_toggle` command (`/term.echo`,
`/term.hex`, `/term.line_no`, `/term.traffic`, `/term.request`, `/term.control_keys`, ...),
`/proto.hex`, the CLI's `/cli.completion`, and `/confirm`, whose yes is a bool a person sees as
`on`. Numbers are numbers: `/port.baud_rate` and the port properties answer the config's typed
value, `/port.cts` and its siblings a level `0`/`1` (an int, the vocabulary `$(PORT.CTS)` uses, so
`value_text` agrees), `/mem.read` the decoded scalar, `/delay` its seconds, `/ping` its mean in
ms (the unit lives in `data`'s key, as `avg_ms`), `/term.json_fmt.indent` its indent, `/cfg KEY` a
scalar key's own value (a container stays compact JSON, since a value is a scalar). Hex words
keep the hex vocabulary (`/mem.or`'s `F0A5`, the demo CRC), `/port.mode`'s `115200 8N1` stays
the round-trippable token the command accepts, and the status pages' summary lines stay text:
their typed facts are `data`. Behavior changed, for a `--json` or MCP caller only: `"value": "on"`
reads `true`, `"42"` reads `42`, `"123ms"` reads `123.4`; a script sees the same text as before,
through `value_text`, except that `$(T) <- /ping` is now `123.4` without the `ms`. The guard
flags the two idioms that spelled a value at the source. **Where:** `tests/test_architecture.py`;
the ~90 tests that pinned the spelled form now pin the type; the gold's `/term.request off`
envelope.

## 2026-11-08 — A test names the rule it pins with a marker

A review of `docs/rules.md` for obsolete rows found the link between a rule and its tests kept
twice by hand: the row's `enforced by` column, and about 500 docstring headers leading with an
id (`"""bare-declared: ..."""`), which nothing outside `test_architecture.py` compared with the
table. Chuck: "Ideally each test would be tagged with which rule is being tested (if any), a
decorator on the test function would work", as an entry point to traceability, "NOT a claim of
100% anything"; long term, "requirements that are tagged and tested so you can figure out what
everything is".

Now the id lives on a pytest marker, `@pytest.mark.rule("<id>")`, one per rule, `pytestmark` for
a module, and the header is prose. The ids a marker may name come from a table of sources,
`tests/traceability.py` `SOURCES`: the registry's rows and the `param-...` section ids of
`docs/history/param-spec-implementation.md`, whose six ids had been cited in headers with no registry
row; a requirements file is one more source when it exists. Collection refuses a marker that
names nothing (`conftest.py`), `--rule <id>` runs one rule's tests, `--strict-markers` is on, and
the registry guard now also checks that every test a row names carries the row's marker. The
headers were converted by script, the registry's named tests marked from the table, three names
that live in two files resolved by hand. `docs/traceability.md` holds the process and the plan:
user, architectural, performance and security requirements as Markdown files with ids, traced
into tests by the same marker. **Where:** `tests/traceability.py`, `tests/conftest.py`,
`tests/test_architecture.py`, `tests/test_traceability.py`, every test file with a header that
carried an id, `pyproject.toml`.

The same day, the second step: `docs/traceability-matrix.md` is generated from the markers by
`scripts/sync_traceability.py` (registry `traceability-matrix-generated`): a table of the ids no
test pins, then one section per id source with every test that pins each id by file, the row's
guard and probe marked; `tests/test_traceability.py` fails when it is stale. Chuck named it for
traceability rather than rules, since specs and requirement documents will join the registry
there. The registry's `enforced by` column
names only a guarantee's guard and probe, or `review`: the instance lists, which had grown to
sixteen names on a row, left the table for the matrix, 37 rows trimmed by script. The marker
index moved out of `test_architecture.py` into `tests/traceability.py`, so the guard, the script
and the tests read the markers with one walker. **Where:** `scripts/sync_traceability.py`,
`docs/traceability-matrix.md`, `docs/rules.md`, `tests/traceability.py`.

**2026-12-04:** the matrix is retired; see that day's entry, "The traceability matrix is
retired".

And the three tool gates became tests, so the registry can take credit for them (Chuck: "it would
be good for us to take credit for ruff/ty being clean"): `tests/test_hygiene.py` runs `ruff
check`, `ruff format --check --no-cache` and `ty check` over the whole project and fails on any
finding, under three rows of a new category, `hygiene` (registry `ruff-clean`, `ruff-formatted`,
`ty-clean`; Chuck's word for it). Until then only the hook and `release_prep` ran them, both on one Windows machine; CI
ran neither. CI now syncs `--all-extras` instead of `--extra mcp`, because ty's count depends on
what is installed and the gate names the all-extras environment. The editor's other checks,
markdownlint and cSpell, stay review: no CLI here, no Python port that matches the extensions, and
a skip is not a pass. **Where:** `tests/test_hygiene.py`, `docs/rules.md`,
`.github/workflows/tests.yml`.

Later the same day, a pass over the tests no marker reached (Chuck: "There are a bunch of no
tagged tests. Is that just an oversight, are there issues?"). Most bare tests pin a feature, not a
rule, and stay bare. But the conversion had tagged only a test whose header carried an id or whose
row named it, so a test that pinned a rule without either was missed: 42 files gained markers by
judgment, the nine param spec sections' tests in `test_params.py` among them, and six review-only
rows turned out to have tests already (`usage-from-declaration`, `call-from-thread-wrapped`,
`no-crash-to-trace`, `xfer-no-port-contention`, `device-files-not-build`,
`demo-cfg-mirrors-defaults`), each tagged and each still an assumption, since the tests pin part of
the statement. One row became a guarantee: `plugin-never-clears-stop` gained an `ast` guard over
every `clear()` of the script-stop event, direct or through a local name, with the four sites that
may (the engine starting a script, the paste, `plugins.waiting.wait`, `/run.last`) allowlisted with
why. Found on the way and left open: `test_port_noninvasive.py` pins a rule the registry has no row
for (resolution and enumeration never open a port), and the lint test `param-help-noduplicate`
promises was never written. **Where:** `tests/test_architecture.py`, `docs/rules.md`, the tagged
test files.

## 2026-11-09 — A config listing shows the device, not the spec

Chuck: "the config selector showing the port name as the serial number. Port means something
like COM2 or /dev/tty_xyz not random text." The rule was already in the registry (`port-display`,
from his report of 2026-10-26), and the fix then reached the title bar, its tooltips and the
connect banners, which the row named; the Cfg picker and `/cfg.list` share `config_summary`,
whose port is the file's spelling, and nothing named them, so review passed them for two weeks.
Now a listing resolves every row against one enumeration, `port_control.listing_devices`: a
serial number shows the device it names, the active config shows the port this session has open
whatever its file says, and a spec nothing attached answers, or one two devices share, shows as
written, since an unplugged board has no device to name. One snapshot, not one per row, because a
picker with a dozen configs would otherwise enumerate a dozen times. `/cfg.list`'s JSON record
keeps `port` as the file's spelling and adds `device`, so an agent sees both. The row stays an
assumption: which displays show a port is not a shape an `ast` walk can find, so each new one is
review, and the three listings now have instance tests. **Where:** `port_control.py`,
`dialogs/config_picker.py`, `app.py`, `builtins/commands/cfg.py`, `docs/rules.md`.

## 2026-11-09 — `--vt100` runs on the engine and writes the session log

Passthrough opened the bare pyserial object and let the vendored miniterm read it, so nothing in
termapy saw the bytes and the mode wrote no session log, the one TeraTerm habit it broke. The
bypass was for byte transparency, but `SerialEngine` already hands every raw chunk to its RX
observers unchanged (that is how `/cap` works), so the engine reads the port now: an observer feeds
the console, the line path feeds the TUI's `<cfg>.log`, and a key goes through `SerialPort.write`.
miniterm stays for what it is good at, raw key input and VT processing on Windows, with its reader
never started. The log holds received lines only, ANSI stripped: in passthrough each key goes as
typed and the device's own echo is the record of what it accepted, so a `>` line per key would
double every character and log the backspaces. Chuck's framing, which settled the shape: in the
TUI a line exists before it leaves, so `>` lines stay there; `--vt100` is the one mode where
nothing on termapy's side holds a line. **Where:** registry `vt100-on-engine`.

## 2026-11-09 — The legacy aliases and `/run.legacy` are gone

Ten hidden forwarders (`/echo`, `/color`, `/line_no`, `/show_line_endings`, `/verbose`, `/clr`,
`/log.clear`, `/ver`, `/ver.latest`, `/ver.info`), three hidden aliases in the command tables
(`/port.open`, `/port.close`, `/term.line_endings`), the `/run.legacy` scanner that rewrote old
names in `.run` files, and the `hidden` flag that kept them off every listing are removed. Chuck's
rule settles it: one user, no shims, no deprecation cycles. A hidden alias was a deprecation cycle
under another name, and every other reason to hide a command already has a visible mechanism
(maturity, safety tier, capability gate). An old name now answers `Unknown command: echo -- did you
mean term.echo?`, and a `.run` file that still uses one fails on that line with the new name in the
message; the config migrations that rewrite `/color` and `/ver` in on-connect fields stay. The
MCP catalog no longer carries a `hidden` field. **Where:** registry `one-handler-per-command`
(its legacy-table clause dropped); todo item 5.

## 2026-11-10 — A large send reaches the driver in 192-byte pieces

The throughput page said the adapter loses lines in 2 MB streams above 460800 baud. A sweep on the
jumpered FT232R narrowed it: the same stream sent as 4 KB writes lost 20 to 120 lines a run in every
layer, bare pyserial included; sent as 192-byte writes, with or without a pause between them, it
lost none in 27 runs at 97 to 99.5% of the line rate. 384-byte writes still lost a few; 4 KB writes
with a 2 ms pause lost as many as without. So what the adapter's driver does with a large write is
the loss, not a receiver that cannot keep up, and the remedy costs nothing. `SerialPort.write` now
hands anything longer than `TX_CHUNK_BYTES` (192, half the FT232R's FIFO) to the driver in pieces
that size, one `>` line for the whole write, under the config key `tx_chunking`, on by default
(migration v39); off sends each write whole. No pause between pieces: none was needed, and a
sub-millisecond `time.sleep` on Windows is 1 to 2 ms anyway, while a spin on a dispatch worker
would hold the GIL against the reader. Chuck's framing: a boolean, on, explained as helping large
high-speed transfers, and a toggle rather than tunable sizes on purpose: a serial terminal sending a
massive payload in one shot is the wrong tool for the job, the transfer protocols are for that, so
the chunking needs to be good enough to forget about, not a surface to tune. Left open: whether a device streaming into termapy loses anything at these
rates, which needs two adapters crossed with the sender in its own process. **Where:** registry
`tx-chunked-writes`; `scripts/throughput.py --chunk` and `--gap-us` reproduce the sweep.

## 2026-11-10 — tree-sitter stops below 0.26.1

The v0.80.0 release prep's `uv lock --upgrade` moved tree-sitter from 0.26.0 to 0.26.1, inside the
existing `<0.27` cap, and the full suite then lost test workers to a Windows access violation. Every
crash was in the config editor's tests, while Textual's `TextArea` loaded its highlight query
through tree-sitter. Run six times each on CPython 3.14.2, with nothing else changed,
`tests/test_cfg_schema.py` crashed 4 times under 0.26.1 and passed 6 times under 0.26.0. CI could not
have shown it: it runs the committed lock, and the crash is Windows-only. The cap is now
`>=0.25.0,<0.26.1`, which keeps the lock at 0.26.0. Lift it on a chore branch once a later
tree-sitter passes that test file repeatedly on Windows, as the cap's comment says of every move.
**Where:** `pyproject.toml`'s tree-sitter line.

## 2026-11-11 — The release gate runs each Python once, without coverage, and stops at the first failure

One `release_prep` run had grown to about an hour on the Windows dev machine: the full suite once in
the pytest step and once more for each of tox's five Pythons, every run with coverage on. The v0.80.0
run failed four times on Pilot and subprocess tests whose time windows a loaded machine outran, and
each failure cost a full restart. Three changes, none to what the gate checks:

- **No coverage.** Nothing in a release reads a local coverage figure; CI measures it for Codecov.
  `release_prep`'s pytest step passes `--no-cov`, and `tox.ini` runs `pytest --no-cov`. Measured on
  Python 3.11 through tox: 11 min 34 s with coverage, 9 min 18 s without.
- **No duplicate Python.** The pytest step runs the suite on uv's Python, so tox skips that env
  (`--skip-env`, read from `uv run python` rather than written down).
- **Stop at the first failing Python** (`tox --fail-fast`). The failing env still reports every
  failure it found; the Pythons after it no longer run for a release that has already failed.

Measured on the way, for the follow-up: the time is spread across the suite, not in its slow tests
(`-m "not slow"` still took about 5 min), Defender used about 6% of the machine during a run, and the
heaviest single tests are `test_config_load_state.py`'s three frontends (about 1 to 1.5 min each) and
`test_traceability.py`'s `TestSession`, whose child sessions collect the whole suite (about 50 s each).
**Where:** `scripts/release_prep.py` (`run_pytest`, `run_tox`), `tox.ini`, `scripts/README.md`.

## 2026-11-11 — `TERMAPY_ALLOWED_PORTS` limits the ports termapy opens and lists; an MCP server with none set opens none

Chuck asked for a way to limit which serial ports termapy can reach on a machine, by name or by
serial number, several at once and by pattern, "fail correctly no matter how they are specified".
It is one environment variable, one regex with `|` between alternatives, matched against the whole
of a port's canonical name or its USB serial number, ignoring case. The choices, each his:

- **The environment, not a config key.** An agent can write `.cfg` files; it cannot change the
  environment of the server it is talking to. The list is read once, at import, so `/env.set`
  (which writes its own snapshot) and anything else a session runs cannot widen it.
- **Unset: everything for a person, nothing under MCP.** A person at the TUI or CLI keeps today's
  behavior. An MCP server with no list opens and lists no hardware or network port, so a
  registration that loses its environment fails closed; `.*` allows every device.
- **The simulator and `loop://` are always allowed.** They reach no device and no network.
- **A network port is named exactly.** `socket://` and `rfc2217://` open only when one alternative
  spells the endpoint out as `scheme://host:port`; `.*` allows every device and no host, and the
  decision is made on the text, so a refused host is never looked up. Under MCP
  `TERMAPY_MCP_NET_EGRESS` is needed too, now checked where the port opens rather than only in
  `/port.connect`, which `/port <url>`, `/cfg port`, a config load and the startup connect skipped.
  `hwgrep://` is always refused (pyserial picks its port after the check, and `&skip_busy` opens
  every match), as is any scheme termapy cannot read.
- **Hidden, not just refused.** Every listing leaves out what the list does not allow, before
  anything is looked up, so the Windows in-use probe (which opens the port) never touches one and
  an agent cannot read other devices' serial numbers; under MCP `/port.usb` draws only the branches
  that lead to an allowed port. A denial names the variable, so the reader stops trying other
  spellings. A person is told which it is, a refused port that is plugged in or one not found (a
  port allowed only by serial number is recognized only while plugged in); an MCP client gets one
  answer for both, `Port not allowed or not found`.

A port's identity is never the spelling typed: an enumerated device is the name the system lists
and its serial number; anything else is its canonical name, which on Windows must be a plain name
(`COM2\..\COM5` and `COM5:` may open COM5 and have none) and on Linux and macOS is the real path.
The list limits termapy's own commands, not the machine: any other program reaches what the
operating system lets it, an agent's shell included, and a USB serial number is whatever the
device's firmware says.
**Where:** `port_allow.py`, `env_flags.ALLOWED_PORTS`, `port_control.system_ports` and
`resolve_port_for_open`, `config.open_serial`; registry `port-policy-at-opener`,
`ports-enumerated-once`, `network-port-named-exactly`; `help/ports.md`, `help/mcp-server.md`.

## 2026-11-12 — Under MCP termapy shows the allowed devices; the machine beyond them is opt-in

Chuck: code that shows the makeup of a machine is a problem under MCP; `/port.usb` lists every
device, which can point at vulnerabilities. Against that, the usual user is a developer getting a
board working, the facts help an agent troubleshoot, and a shell has them anyway (`lsusb`,
`Get-PnpDevice`, `hostname`, `ps`). The line: an MCP client sees everything about the devices
`TERMAPY_ALLOWED_PORTS` allows (`/port.list`, `/port.info` and `/port.chip` on those ports, with
each one's location and USB interface); the whole USB bus (`/port.usb`), the programs holding a
port, the host fingerprint and the other termapy sessions (`/app.running`: PIDs, configs, ports)
only with `TERMAPY_MCP_HOST_INFO=1`. A person's TUI or CLI always has the view. This replaces
2026-11-11's pruned `/port.usb` under MCP: `/port.list` already gives an allowed port's location,
so the hubs above it were all the pruned tree added, and they describe the machine.

**Why:** the shell argument holds only where the agent has an approved shell. The gate matters
where it does not: termapy's one tool, `run_command`, is usually approved once while each shell
command still prompts, so without the gate an approved tool would show what the shell would have
asked about; a client with no shell (Claude Desktop, a restricted Claude Code) sees the machine
only through termapy; and a hostile device or profile could have an agent read the host and write
it back down the serial line. A flag, not a refusal: read-only exposure already opts in that way
(`TERMAPY_MCP_ENV_ENABLED`); "no flag widens MCP" (2026-11-03) covers what destroys or runs code.
`/log.fingerprint` also read terminal variables straight from the process, past the `/env` gate;
the capability closes that too.
**Where:** `env_flags.MCP_HOST_INFO`, `CapabilitySet.host_info` (`needs=` on `/port.usb`,
`/log.fingerprint` and `/app.running`), `PortPolicy.hides_host` (`serial_engine.shown_holder`); registry
`mcp-host-info-opt-in`; `help/mcp-server.md`, README's Security table.

## 2026-11-12 — Stopping a session asks it to leave; termapy never ends a process itself

`/app.kill` and `termapy --kill` write a request, `running/<pid>.stop` holding the session's start
token and the asking PID, for each session they stop, and wait up to `timeout=` (default
`STOP_GRACE_S`, 3 s). Each session's stop watch, one thread per process, looks for its own request
every 100 ms (`STOP_POLL_S`, one file check) and leaves
the way `/exit` makes it leave: the TUI exits through `on_unmount` (history, port, `Session End`)
and restores its terminal, the CLI ends its prompt as Ctrl+D does or stops its script, vt100 leaves
as a lost port does, the web server as Ctrl+C. A session still running when the wait is over, hung,
partway through a firmware write or started by an older termapy, keeps running, and the reply names
the command that ends it (`breadcrumbs.kill_command`: `taskkill -PID <pid> -F`, the one spelling
cmd, PowerShell and Git Bash all accept, or `kill -9 <pid>`, a forced end like `-F`). The
asker leaves last, through `/exit`, when it picked itself, and stays open while any session it picked
is still running. Behavior removed: until this entry `--kill` ended every picked session outright
(TerminateProcess on Windows, SIGTERM then SIGKILL elsewhere); termapy now signals no process.

**Why:** ending a TUI outright left its window in Textual's state (Chuck's went black and white
after `/app.kill all`) and lost its history and log ending. No OS offers a graceful "please exit"
to a process in another console window on Windows: Ctrl+Break through `AttachConsole` reaches
every process in that console, the shell included, and `WM_CLOSE` closes the whole tab; on POSIX
SIGTERM would serve, but a TUI or CLI does not handle it. A request the session reads works the
same on every OS. One request per session, not one shared file (Chuck's first sketch): a shared
file cannot carry a target (`COM4`, `m3_bin`), a session started during the stop would see it and
leave, and one left behind by a crashed asker would stop every termapy after it. The token is the
session's, so a PID the OS reuses never acts on a request (`stop-verifies-identity`), and
`prune_stale` deletes a request no live session carries. No automatic hard kill as the fallback
(Chuck): a session that did not leave may be mid-flash or mid-transfer, and ending it is the
person's call, made knowing that, with the command in hand.

MCP ends with `os._exit` after its teardown: the SDK's stdio loop waits on a thread blocked reading
stdin, which neither `_thread.interrupt_main` nor closing the handle wakes on Windows (tried), so a
normal unwind would hang until the client wrote. The teardown it runs first is the one its
shutdown always runs (`MCPHost.shut_down`), queued on the command worker behind any command in
flight. Handling SIGTERM in every frontend, for `kill <pid>` and `docker stop`, is a separate item.
**Where:** `breadcrumbs.request_stop` / `StopWatch` / `on_stop_request` / `stop_sessions`,
`TerminalHost._watch_for_stop` and each frontend's `_leave_on_request`; registry `stop-asks-first`;
`help/cli.md`.

## 2026-11-12 — `--web [[HOST:]PORT]` is the one web flag; `/cli` and `/vt100` need a console

`--web` takes where to serve as one optional value: bare is `localhost:8000`, digits alone are a
port, anything else is a host with an optional `:PORT` (`[fe80::1]:9000` for IPv6), read by
`entry._web_address`. A wildcard (`0.0.0.0`, `::`) is refused, because textual-serve builds the
page's links from the address it listens on. Behavior removed: `--web-port` and `--web-host`
(Chuck: "why isn't WEB_PORT just optional for --web?"); `--web 9000` and `--web 192.168.1.50`
replace them.

A new capability, `console` (the terminal the process runs in), is what `/cli`, `/vt100` and
`/demo.vt100` need: the TUI has it unless Textual says it is served in a browser (`App.is_web`), the
CLI always, MCP never. In a browser tab those switches ended the page; now they fail at the gate.
The capability names what is missing, as `gui_apps` does, rather than naming the web frontend.

**Why:** the other flags that take an optional value already have this shape (`--kill [TARGET]`,
`--info [PORT]`), and three web flags were two too many. A browser tab has no terminal to hand
over, and a command that cannot run should say so, not take the session down.
**Where:** `entry._web_address`, `CapabilitySet.console`, the three hooks in `app_hooks`;
`help/cli.md`. Serving to another computer is not yet tried from a second machine.

## 2026-11-13 — The landscape's scripts are `/run.list`'s table

The scripts on the `/help` landscape were a hand-formatted list, plain text, while `/help run`
ended with `/run.list`'s table: names that run on a click, size, when saved, the docstring
summary. The landscape now draws that same table, through the same `_render_help_list`, and
`/help.run` forwards to `/run.list` (Chuck: "`/help run` already does exactly what we want, can't we
just replicate that?"). Behavior changed: `/help.run` answers with the count, as every list does,
where it answered a newline-joined list of stems. I had started a per-link file tooltip
(`file_summary`) instead; that was a second way to say what the table's columns already say.

A file one runs or opens also wants editing, so a run or proto row now carries an EDIT cell beside
the name: the word, dim, a second link that opens the file in the editor (`file_table(edit=)`;
`/run.edit <name>`, `/proto.edit <name>`). Chuck chose it over a modifier click, "crude but works
everywhere": Shift-click is every terminal's own text selection, right-click its menu or paste,
Ctrl-click a secondary click on Mac Terminal, and a modifier is invisible until a tooltip teaches
it, while a second underlined cell clicks in every terminal and prints as a word in the CLI. It is
not a field of the record, so `--json` is unchanged. `/cfg.list` has no EDIT cell yet: `/cfg.edit`
edits the loaded config only, and editing another is the picker's alone.

With the title now shown in three places, the demo files were made to carry one: every `.run` and
`.pro` under `builtins/demo` opens with a Title Case title on its first comment line and its
description on the lines after (`# AT Command Demo -- Walks through...` became two lines;
`# crc_tour.run -- the whole...` became `# CRC Tour`), and the configs already had `title`. That
is the convention for a shipped file (CLAUDE.md), and `help/scripting.md` and the README's sample
say it.

The same first line went under two names: `/proto.list` and the Proto picker said TITLE, `/run.list`
and the Run picker said SUMMARY, with a `summary` key in each `--json` record. It is one thing, the
file's title, so `/run.list`'s column and record key are `TITLE` and `title` too. Behavior changed: a
consumer reading `summary` from `/run.list --json` reads `title`. The editor's new-script template
opened with `# Script: untitled`, which the listing would have shown as the title; it opens with
`# Untitled Script` and a line saying what the first line is.

**Where:** `help._handler` (landscape), `help._handler_run`, `folder_ops.file_table`,
`run._handler_list`, `dialogs/script_picker.py`, `defaults.SCRIPT_TEMPLATE`,
`builtins/demo/run/*.run`, `builtins/demo/proto/*.pro`; registries `list-one-format`,
`links-are-data`.

## 2026-11-13 — A frontend is a row of one table, WEB is the TUI in a browser, and nothing sneaks around a capability

Each frontend's capabilities are one row of `capabilities.BASE_ENVIRONMENTS`, read by its host
through `environment_capabilities` and by `/help` through `ENVIRONMENTS`; until now the TUI, the
CLI and the MCP server each built their own set beside the table `/help` read. The TUI served in a
browser (`--web`, Textual's `App.is_web`) is the WEB row: the TUI without `console`, and with
`gui_apps` by the usual detection when served on a loopback address, where the browser is on the
desktop the TUI runs on (a file opens in the local editor, as Chuck expects), but only with an
explicit `TERMAPY_GUI=1` when served to the network, since detection looks at the server and a
remote viewer sees none of it. The TUI learns the address from `TERMAPY_WEB_HOST`, which `--web`
sets for the TUI it spawns (`env_flags.web_served_locally`). `/help` gains a WEB column, the web banner lists what the
row lacks (`hints_lacking`), and the pickers take the session's `gui_apps` and a gated opener
instead of a `web=` flag. Behavior removed: the config picker hid its Explore button under `--web`;
it is now disabled with the `TERMAPY_GUI` tooltip, like any session without a desktop, and the web
server no longer sets `TERMAPY_GUI=0` for its child.

The audit Chuck asked for (2026-11-12) found five places that reached the desktop around the gate:
`/cfg.info --display` (declared only a loaded config), the palette's two "show newest" entries, the
Help button and palette entry, and the proto-debug Log button, all opening a file on the machine
serving a `--web` session, unseen. `/log.show`, `/log.diag.show` and `/cfg.explore` were declared
but called the raw opener. Now every one goes through `ctx.fs.open_file` or dispatches the command
that does, `/cfg.info --display` refuses when the session has no desktop, `ctx.fs.reveal_file` is
the pickers' gated "show in file manager", and `ctx.internal.edit_file` refuses at run time without
`file_editor`, as the other doors do. Two guards keep it so: a raw primitive (`subprocess`,
`webbrowser`, `platform`, `socket`; `open_with_system`, `reveal_in_file_manager`, `os.startfile`,
`input()`, `breadcrumbs.read_running`) is referenced only in its listed homes, and a registered
handler that calls a gated door declares the capability or checks it first.

The gate's refusal says what kind of thing it lacks and what that stands for: `/cfg.show requires
the gui_apps capability, a local desktop that can open apps the user sees; not available in this
environment` (one phrasing, `capabilities.requires_text`, which `/cfg.info --display` uses too).
Before, `requires: gui_apps` named a bare field (Chuck: the word capability belongs in it). The
vocabulary has pages (same day, `feat/help-capability`): `capability` is an idiom row, so
`/help capability` explains the idea and lists every restrictive capability from the fields, each a
link; `/help <capability>` shows its hint, who provides it (the frontends from the table, or the
session state it is), whether this session has it, and NEEDED BY, the commands whose `needs`
declare it, read from the registry as an idiom's TAKEN BY is; a REQUIRED CAPABILITIES row on a
command page links there and hovers with the hint, and its title links to the idiom. The gate's
sentence is `refusal_text`; the page describes it in prose rather than quoting it (a quoted example
needed a wrap, an import and a color convention for one sentence; Chuck: "getting a bit
ridiculous"). The 2026-11-03 rule stands for the rows
themselves: a met REQUIRED CAPABILITIES row is the plugin writer's, not the device engineer's
(Chuck: "what user cares about required capabilities?"), so it waits behind `--verbose`, and a
missing one stays because it explains a refusal. What changed is that the words are now links
wherever a person meets them: the section title, a `(missing)` row and the capability names in the
AVAILABLE note (`WEB/MCP does not provide: gui_apps`) open the pages, and a default page ends with
one dim line that runs its `--verbose` form, so nothing it left out is further than a click. A link's tooltip
closed with "Click to run: /cfg.load hw_loopback" whatever the click did (Chuck: it should say load);
the verb is now the command's own, `ReplEngine.link_verb`: `open` for a picker's bare form, `show`
for a state command's, a bare form's subcommand's, else the first word of the command's help line,
which is why a help line opens with its verb (`env.list` and `var.list` no longer start "Explicit
alias", `/help`'s line starts "Show"). Also found by his look at the table: `/edit <name>` declares only `file_editor`, which the
TUI has in a browser tab too (its own editors are Textual screens), so a `.py` it found went to the
system editor's backstop message; the handler now checks `gui_apps` for a type termapy has no editor
for (`folder_ops.TERMAPY_EDITS`) and refuses with the gate's wording.

**Why:** a frontend is an environment lacking capabilities; commands declare needs; the gate,
`/help` AVAILABLE and the web banner read the same facts. Nothing tests "am I in a browser" except
where the session's capabilities are set (Chuck: the architecture paying off). The holes were all
TUI affordances or option branches that skipped dispatch, which is why the guards look at the raw
primitives and at the handlers rather than at any one frontend.
**Where:** `capabilities.BASE_ENVIRONMENTS` / `environment_capabilities` / `hints_lacking`;
`FilesystemHandle.reveal_file`, `InternalHandle.edit_file`; `RAW_MODULE_HOMES`, `RAW_NAME_HOMES`,
`GATED_CALLS` in `tests/test_architecture.py`; registries `web-is-an-environment`,
`raw-primitive-one-home`, `gated-call-declares-need`; `help/cli.md`, `help/environment.md`.

## 2026-11-13 — Ages and durations are frist's, tiers and labels alike

`format_age` uses frist's `Age.PLURAL_UNITS`, the table frist 0.22 made its default: a unit is
handed off at 2 min, 2 hr, 48 hr, 2 weeks, 2 months and 2 years, the rule `docker ps` uses, so no
age reads "1" of anything. Before, the tiers were frist's humanize table, where "1 day ago" covered
everything from 22 to 45 hours and "1 mo ago" from 26 days on. Both formatters spell the unit with
frist 0.23's compact style (`style="compact"`: `s`, `m`, `h`, `d`, `w`, `mo`, `y`, no space, and
`<1us` under the smallest unit), so the label tables termapy kept for its 38-column picker are
gone and no unit label lives in termapy; `just now` under 45 s and the `ago` suffix stay here,
wording rather than units. Behavior changed: a file saved an hour ago reads `60m ago`, not
`1 hr ago`; 34 hours is `34h ago`, not `1 day ago`; 40 days is `6w ago`, not `1 mo ago`; a
duration reads `1.5m`, `2h`, `3d`, and a zero duration `<1us`, not `0us`. Chuck expected the frist
upgrade to bring the tiers by itself; it did not, because termapy passed its own tier table, so
the table was switched and the labels followed in one chore branch (`chore/frist-0.23`).
**Where:** `scripting.format_age`, `scripting.format_duration`;
`tests/test_scripting.py::TestFormatAge`, `::TestFormatDuration`.

## 2026-11-14 — A setting command answers with its value and nothing else

Chuck, on seeing `/find.max_count 300` answer `/find.max_count = 300`: "These things should all
just return a value", not even `var = 123` in verbose mode, "because you should be able to say
`x <- func` and get the value". An audit of every setting-style command on the demo config found
five other shapes beside the term family's bare `on` / `cr` / `2`: `/proto.hex` answered in prose
(`Hex display mode enabled.`); the port family's set forms answered `Data bits -> 8` while their
queries answered `8`, and `/port.stop_bits` answered `1` bare and `1.0` on set; every setter that
applies a config key printed `key = value  (session)` from `ReplEngine._apply_cfg` and then its
own value; `/xfer.root` and the port queries carried notes (`(default)`, `(disconnected)`,
`(custom)`). Now the one line a setting command prints is `scripting.value_text` of the value it
returns, on query and on set; `_apply_cfg` prints nothing; a set's `value` is what was set
(`$(X) <- /port.baud_rate 9600` is 9600, not empty); stop bits are whole where they are whole.
Behavior removed: the `(session)`, `(disconnected)`, `(custom)` and `(default)` notes, and
`/cfg key value`'s "already" line; the facts stay in `data` (`/port.baud_rate`'s `custom`) and
in `/cfg custom_baud`. `/port <name>`'s banner (`Port changed to COM4 (session)`) is a connect
status, not a reply, and stays. **Where:** `docs/rules.md` row `setting-reply-is-value`;
`tests/test_setting_replies.py`; `repl._apply_cfg`, `builtins/commands/{cfg,find,proto,xfer,
port}.py`, `port_control.get_set_prop` / `get_set_flow` / `get_set_hw_line` / `set_mode`.

## 2026-11-14 — ZMODEM is a dependency on an alpha; XMODEM and YMODEM stay vendored; a received name is the host's to place

`/xfer.zmodem.send` and `/xfer.zmodem.recv` run on the `yesterwind-xyzmodem` package
(0.1.2, MIT, pure Python, no dependencies), pinned `>=0.1.2,<0.2` and used for ZMODEM only.
Chuck asked whether the PyPI `modem` package could replace the vendored `xmodem` and `ymodem`
and add Z; it cannot: `modem` 1.0 (2011) has no distribution files, its code is a Python 2
branch last touched 2011-08-24, and its ZMODEM class is receive-only. `yesterwind-xyzmodem`
is the one live Python ZMODEM; it is five months old, alpha, async-only, and has no mid-transfer
error recovery (a CRC error ends the session) and no local cancel. **Why a dependency:** it is
maintained, so under the 2026-06-21 rule it is depended on, not vendored; if it dies it is
vendored (five modules) and the pin goes. **Why X and Y stay:** they work against real devices
and the demo responder, and a newborn library earns trust on the new protocol before it carries
the old ones; both upstreams have shipped since the vendoring (`xmodem` 0.5.0 on 2026-03-04),
which is a separate chore. **Why preview:** the alpha status and the missing recovery; the
engine's one `asyncio.wait_for` is served by the bridge yielding to its private loop only while
the queue is empty, and the bridge sends lrzsz's cancel sequence (eight CAN, ten BS) itself on
Esc and on failure, since the engine never does. `tests/test_maturity.py` was widened to
sub-families so a preview below a stable root cannot escape the README row and the help banner.
**The receive-name guard:** both libraries open the received files themselves under the sender's
name, so termapy hands them a fresh `.part-*` staging folder under the destination and moves
the files into place only on success (`folder_ops.staged_receive`, registry
`xfer-recv-staged`); the vendored ymodem additionally reduces the name to its base name before
opening it, a one-line change listed in `vendor/LICENSES.md`. Found 2026-11-14 while reading
the handlers, and left for a fix branch: the YMODEM progress callback's arguments are swapped
(`Socket.py` calls `callback(index, name, total, sent)`), a YMODEM cancel busy-waits up to
60 s on send and 100 s on receive, an XMODEM cancel during a send retransmits the block up to
16 times first, and `ModemSocket` reports a remote CAN as success. The library has no logger,
so `diag_log.VENDORED_LOGGERS` is unchanged. **The demo speaks ZMODEM:** the engine, its byte
transports and the transfer cores are `termapy.zmodem_transport` (core, not a plugin: the demo
device needs them, so by the infra-not-under-builtins rule they are core and the `/xfer.zmodem`
handlers are a thin surface over them, cf. `variables.py`); the demo device's `AT+ZMODEM` runs
the same engine on a background thread bound to the FakeSerial's buffers
(`demo_zmodem.DemoZmodemPeer`), so `termapy --demo` is a real ZMODEM peer and the ZMODEM tests
round-trip against it as the X/Y tests do. **Where:** `zmodem_transport.py`,
`builtins/commands/_zmodem_handlers.py`, `demo_zmodem.py`, `folder_ops.staged_receive`,
`vendor/ymodem/Socket.py`; `tests/test_zmodem.py` (the DEMO peer, the engine behind a
`socket://` port, and lrzsz over pipes where installed),
`tests/test_ymodem.py::TestRecvCommand`, `tests/test_maturity.py`.

## 2026-11-14 — XMODEM responder in the shared MicroPython firmware, with a real-serial test

An attached MicroPython board now answers XMODEM, so termapy's transfer protocol is tested
against an independent implementation on real hardware over real USB-CDC -- coverage
`FakeSerial`, the `socket://` rig and lrzsz pipes cannot give (none has an OS driver or a
USB-CDC link). The device code is `termapy_xmodem.py` in `MICROPYTHON.files` (every
MicroPython board gets it, one copy) and an `xmodem` builtin in the monitor (`termapy_json.py`);
the command grammar is the firmware's own bare `xmodem recv|send`, NOT the demo FakeSerial's
`AT+XMODEM=`. **Why a builtin, not a board command:** the responder ships shared, so the
command lives in the shared monitor's builtins and every board has it without touching its
`main.py`. **The raw seam:** a builtin handler runs synchronously inside `Monitor.handle`
after the line is dispatched, so it takes over the raw link (`sys.stdin.buffer` /
`sys.stdout.buffer`) for the transfer and returns a status line; `poll`/`feed`/`handle` are
untouched, so the line contract holds for every other command. **kbd_intr:** a transfer
disables the REPL's Ctrl-C capture (`micropython.kbd_intr(-1)`) for its duration, because a
0x03 data byte in an XMODEM block would otherwise drop the board to the REPL mid-transfer
(found on the bench). **Blocking:** the transfer blocks the monitor's asyncio task; fine for
the Pico starter (the monitor is its only task), bounded by per-read timeouts so a wedged host
cannot hang the board; documented in the module. Checksum mode is the floor (device sends NAK
to start), CRC detected by block size. The received file is held in a RAM buffer so
`xmodem send` streams it back, which the round-trip test checks. **The hardware test is its
own lane:** `tests/test_hw_pico.py`, marker `hw_pico`, flags `--run-hw-pico` /
`--require-hw-pico`, found by `TERMAPY_PICO_SN` via `resolve_port`, identity by the firmware's
`id` command and VID:PID (NOT the hw_loopback echo gate -- a board answers the protocol, it
does not echo), never on GitHub (registry `hw-pico-never-on-github`), one xdist worker. It
assumes a flashed board and skips loudly if the `xmodem` command is absent. YMODEM and ZMODEM
on the device are follow-ups. **Where:** `boards/micropython/firmware/termapy_xmodem.py`,
`termapy_json.py` (the `xmodem` builtin), `boards/__init__.py` (`MICROPYTHON.files`),
`tests/test_hw_pico.py`, `tests/test_hw_loopback_gate.py` (the gate tests), `tests/conftest.py`
and `pyproject.toml` (the flags and marker); registry `hw-pico-never-on-github`. Verified live
against the attached Pico (COM5, SN E66548545710822C): the round trip passes.

## 2026-11-14 — The hardware-board test lane is one lane over every MicroPython board

The 2026-11-14 XMODEM-on-the-Pico entry gave the real-serial test a Pico-specific lane
(`test_hw_pico.py`, `--run-hw-pico`, `TERMAPY_PICO_SN`). The responder is in the SHARED
firmware, so every MicroPython board has it; the lane is now one, over every such board.
`tests/test_hw_board.py` parametrizes its tests over the MicroPython `BOARDS` rows, finds each
board by the VID:PID in its `usb` tuple among the enumerated ports (`_gather_all_chip_facts`,
no env serial to maintain), reads its serial from the port list, and confirms the firmware by
the `id` reply being a PREFIX of that serial -- the Pico's `machine.unique_id` is the whole USB
serial, the ESP32-S3's is a 12-hex prefix of its 16-hex serial. A board not attached skips; the
flag is `--run-hw-board` / `--require-hw-board`, marker `hw_board`, registry
`hw-board-never-on-github`. The ESP32-S3 runs the same responder with NO firmware change: the
`kbd_intr` raw mode and the timing carried over to its TinyUSB CDC unchanged, verified live
(COM9, serial 58E6C5716A840000) -- the round trip and id/led/temp/MEM.INFO all pass. Reverses
the Pico-only lane of the entry above. **Where:** `tests/test_hw_board.py` (replaces
`test_hw_pico.py`), `tests/test_hw_loopback_gate.py`, `tests/conftest.py`, `pyproject.toml`,
`docs/rules.md` (`hw-board-never-on-github`).

## 2026-11-14 — Board commands: a @command decorator option, and no forced device dependencies

Two choices about the device side, from Chuck's concern that adding monitor functions be VERY
simple and that a board a user flashes force no dependencies on them.

**A `@command` decorator, now the starter form.** `termapy_json.CommandSet` lets a project
register its handlers with `@commands.command(name, help)` and pass `commands.table` to
`Monitor`. The shipped starters (`pico`/`esp32s3` `main.py`) USE the decorator -- so it is the
first-class pattern a device author copies, not an unused option -- and a plain
`COMMANDS = {name: (help, handler)}` dict is the equivalent alternative for anyone who prefers
every command in one place (`commands.table` IS that dict). No discovery magic: the decorator
just fills a dict, so an undecorated handler is simply unregistered, the same as a row left
out. Verified LIVE on the Pico and ESP32-S3: id/led/temp/MEM.INFO and the round trip all pass
with the decorator-form firmware. The profile-completeness guard (`test_boards.py`) reads the
command names from EITHER form by AST (`_firmware_command_names`). **Why not auto-discovery
like the host plugins:** the host earns it with a test suite, a dev machine and `/help.dev`
reflection to catch a missing registration; a board has none of that, so the name is written
explicitly in the decorator rather than inferred from the function.

**No forced device dependencies (registry `firmware-no-forced-deps`).** Every Python firmware
file termapy ships imports only modules the runtime provides itself -- stdlib and board builtins
(`machine`, `esp32`, `neopixel`, ...) -- or termapy's own copied `termapy_*` files. A board the
user flashes needs nothing pip-installed; there is no pip layer on the device. Enforced by
`test_firmware.py` against a `RUNTIME_PROVIDED` set that names only what the shipped firmware
imports, so a new runtime-provided module is a one-line add with intent and a stray
`import some_pip_lib` fails. **Where:** `boards/micropython/firmware/termapy_json.py`
(`CommandSet`), `tests/test_boards.py`, `tests/test_firmware.py`, `docs/rules.md`
(`firmware-no-forced-deps`).

**Noted, not done here (Chuck 2026-11-14):** XMODEM on the board was TEST SCAFFOLDING, not an
intended board feature -- a way to test termapy's XMODEM against independent hardware. It should
move out of the standard firmware/builtins/profiles into an OPT-IN test kit a `/board`
subcommand installs (the kit registers through the decorator above). A follow-up branch
`feat/board-test-kit`; until then XMODEM stays a shipped board command.

## 2026-11-15 — A board's `machine` module is on the link by name: a path and values, never evaluated

Chuck asked for MicroPython's `machine` interface on the monitor, reachable by discovery, with
as little code on the board as possible. `Monitor(..., objects={"machine": machine})` puts a
Python object on the link under a name (registry `board-object-by-name`). The name alone
answers the object's public names, and a class answers its own, so a caller walks from
`machine` to `machine.Pin` without a table anywhere. `machine.<path> {values}` is found by
attribute on the board and answered in the existing envelope: a function is called with the
values, a constant answers its value. `machine.freq`, `machine.Pin.value 2 1`,
`machine.I2C.scan 0`.

**The notation is a command's, not Python's** (Chuck: "so it keeps with the repl style
interface"): a name, then values separated by spaces, as every other board command is written,
and as a JSON-RPC request already carries it (`method` and `params`). A value is a number
(decimal or `0x` hex), a quoted string, a path under an object (`machine.Pin.OUT`) or
`name=value`; a bare word is refused, so `on` never arrives as a truthy string.

**Why not `eval`.** The first build evaluated the line as a Python expression. It was the
least code, and it ran anything: the line had to open with `machine.`, but an argument could
be `__import__("os").remove("main.py")`. The MCP confirmation is a courtesy the agent sets
itself, so nothing stood behind it. The walk has no such reach: it follows public attributes
of the objects `main.py` chose, and a test fails if a shared board file calls `eval` or
`exec`. It is not a fence around the hardware: `machine.reset`, `machine.bootloader` and
every pin are still names under `machine`, which is what the object was put there for.

**A method needs its object.** Direct hardware access is any pin by number,
`Pin(15).value()`, a call in the middle of the path. The rule that keeps the notation flat: a
method reached through its class takes the object's id as its first value, so
`machine.Pin.value 15` is `Pin(15).value()`. Every `machine` class is made from one id (a pin,
a bus or a timer number), and one that needs more is an object the project names in `objects`
(`"bus": machine.I2C(0, scl=..., sda=...)`, then `bus.scan`).

**Why not typed commands on the board, and not the built-in REPL.** A handler per pin, ADC or
bus operation is device code for every board and still covers only what was wrapped. Entering
the REPL stops `main.py`, so the project being looked at stops running, and its replies are
text with no envelope, id or error code.

**What it costs.** About seventy lines in the one shared file, nothing per board. Each board's
profile carries two entries: `machine`, the listing, `readonly`; and `machine.`, the path,
`destructive`. A call that never returns stops the monitor and every other task until a reset.

**Not done here.** Bytes as a value (`I2C.writeto`). Typed profile entries per name, generated
on the host from the published MicroPython stubs (`micropython-rp2-stubs`,
`micropython-esp32-stubs`: argument names, types and docstrings for most of `machine`) and
filtered by what the board lists, with pin ranges and safety tiers from a per-board table. A
profile for the runtime merged with each board's at `/board.new`, which would end the copy of
the shared commands in every board's profile. **Where:**
`boards/micropython/firmware/termapy_json.py` (`Monitor._call`, `_value`, `_plain`), both
boards' `main.py` and `profile.json`, `tests/test_boards.py` (`TestMonitorObjects`),
`help/boards.md`.

## 2026-11-15 — `/board.update` refreshes a board config, and `profile_path` loads in every frontend

A board config made by `/board.new` keeps the profile and device code of the termapy that made
it, and nothing brought them forward: `/board.new` refuses an existing config,
`/board.firmware` refuses an existing file. Chuck's bench showed it, an ESP32-S3 profile at
revision 1.1.0 with four commands while termapy shipped 2.2.0, and asked for the fix to be one
command in the REPL ("the whole point of this is that it is easy").

**`/board.update`** (registry `board-update`) compares the config's `<name>.profile.json` and
`firmware/` copies with the shipped files byte for byte, lists the ones that differ, asks, and
writes them. It replaces an edited file too, which is why the list is shown before the yes and
why it needs `MANAGE_FILES`: the profile holds the safety tiers, so an MCP agent never
replaces it. It ends by loading the profile and, when device code changed, printing the
`mpremote` line: termapy still never writes to the board. The board defaults to the one the
config is named for, the name `/board.new` gives it.

**`profile_path` loads in every frontend** (registry `profile-path-loads-everywhere`). Until
now only MCP loaded a profile at connect, by `profile_path` or by the `<name>.profile.json`
convention; the TUI and CLI loaded nothing unless asked, on purpose, so a config with a
profile beside it stayed text to text. A board starter's promise is that its commands are in
`/help` on day one, which that broke in the TUI. The convention stays MCP's alone, so no
existing config changes; a `profile_path` the config sets is now an explicit choice every
frontend honors, as the first of its on-connect commands. `/board.new` sets it, and
`/board.update` sets it on a config that has none. MCP now reads a bare `profile_path` beside
the config, as `/profile.load` does, where before it was taken from the working folder.

**Not done.** A profile loaded by the TUI or CLI at connect is not a `/cfg.loaded` row; only
MCP's auto-load records one (registry `load-report-one-table`). **Where:**
`boards/__init__.py` (`stale_files`, `replace_stale`, `name_profile`), `builtins/commands/board.py`
(`_handler_update`), `config.on_connect_commands`, `mcp/server.py`
(`_on_connect_auto_load_profile`), `defaults.py` (`profile_path`), `help/boards.md`,
`help/config.md`.

## 2026-11-15 — JSON mode sends ids to a device that takes JSON lines

Chuck: "setup json mode to automatically do id. The device side doesn't need to know anything,
termapy will just send ids by default", and "ONLY in json mode. When acting as a repl there is no
such thing as id" (registry `json-mode-ids`). In JSON mode (`/term.request on`, a `--json` device
line, MCP's profile executor) each device command goes out as `{"cmd":"<name>","args":"<rest>",
"id":<n>}`, `n` one more than the session's last, and the answer is the one line that carries the
id back. Collection goes on past a stray line until that line arrives; the other lines are not the
answer (request mode's `output_lines`, MCP's `not_the_reply` async events), and none within the wait
is `No reply with id <n>`. What it buys with one request in flight: a late reply to a timed-out
command is never taken for the next answer, and a print from the device's own code is told apart
from a reply. It is not pipelining.

**Only a device that takes JSON lines.** JSON mode is also used with text devices (the gold script
runs `AT` against the demo in request mode), which cannot parse a JSON request. So the switch is
the device's config, `protocol: "ndjson"`, which was defined and documented but read by nothing
until now; its `ndjson_field_routing.response_id` names the id field. No session flag: whether
ids work is the device's wire, not a choice made per session. Board configs set it, and
`/board.update` brings it to an older board config with the settings its code depends on
(`boards.BOARD_KEYS`). Both device monitors already echo an integer id, and a `{` request switches
a board to JSON framing by itself, so no firmware changed.

**Not done.** A reply's value is still the raw line; reading `{"result":X}` into a typed value is
the parked device JSON-RPC reader. A bare MCP line with no profile entry is written and not read,
so it carries no id. `ndjson_field_routing.error_field` and `.event_field` are still read by
nothing. **Where:** `request_response.py` (`id_field`, `json_request`, `pick_reply`,
`request_response(reply_id=)`), `repl._exec_request_mode`, `ReplEngine.next_request_id`,
`mcp/server.py` (`_dispatch_via_profile`), the board `config.json` files, `boards.missing_settings`,
`defaults.py` (`protocol`, `ndjson_field_routing`), `help/boards.md`, `help/config.md`,
`docs/profile-spec.md`.

## 2026-11-16 — Arduino starters, on a C monitor that is the MicroPython one's twin

Chuck, making demos for termapy: "the point of this is to have sample C code under the termapy
project that can program arduino". Arduino, not the vendors' SDKs, because the demos are for
termapy's audience, which mostly builds with Arduino (he asked which was more popular). Two rows,
`pico-arduino` and `esp32s3-arduino`: the same boards, the same commands and buttons as the
MicroPython starters, so `/mem.*`, the profile and an MCP agent are unchanged; `machine` and
`xmodem` stay MicroPython's.

**A C monitor in the `/firmware` kit, not in the boards.** A sketch needed what `termapy_json.py`'s
`Monitor` gives a MicroPython board (a command table with one-line help, `help`, `json on|off`,
`{...}` requests with their ids, `ERR` refusals, a bounded line), and nothing in C gave it:
`termapy_json.c` encodes replies and leaves dispatch to the device. `termapy_monitor.c` is that
monitor in portable C99, so any C device can start from it with `/firmware.copy monitor`, and the
`ARDUINO` runtime's shared code is the kit's own files rather than a copy (`Runtime.folder` became a
path from the package root for that). Its tests run every line both monitors take through both and
require the same bytes back (registry `monitor-c-wire`). It buffers nothing, so a JSON request for
a native command (MEM) gets the text as the result string, where the MicroPython monitor gives lines
and an `ERR` line as an error.

**MEM keeps a memory map on C boards.** `termapy_mem.c` gates every access by a region table, unlike
MicroPython's `termapy_mem.py`, which reads any address. The sketches map what is safe to name from
the SDK headers in each core: the Pico's boot ROM read-only and its SRAM (`ROM_BASE`, `SRAM_BASE` to
`SRAM_END`), the ESP32-S3's data RAM (`SOC_DRAM_LOW` to `SOC_DRAM_HIGH`). No peripheral windows.

**A sketch takes its folder's name.** `arduino-cli` builds a folder whose `.ino` is named for it, so
the shipped `firmware.ino` is copied under the name of the folder it lands in (`boards.copy_name`):
`firmware.ino` in a config's `firmware/`, `fw.ino` for `/board.firmware ... folder=fw`, and
`/board.update` compares by the same rule. `/board.firmware` prints `arduino-cli compile --upload
... <folder>` (the install line's new `{folder}`). termapy still never writes to the board.

**Ids.** The arduino-pico core gives a Pico `2E8A:000A` and the same flash serial number MicroPython
gives it, so a Pico's MicroPython config still connects to it after the change and `/board.new
pico-arduino` names that config; delete it first. Arduino-ESP32's default USB mode answers on the
chip's built-in USB Serial/JTAG (`303A:1001`), the port the chip has whatever it runs, so that row
finds any ESP32-S3 on its own USB. Each MicroPython row now also counts the other runtime as
"attached, not running MicroPython". Toolchain: `arduino-cli` 1.6.0, arduino-pico 6.3.2,
Arduino-ESP32 3.3.12; the build test skips where they are absent. **Where:** `firmware/c/
termapy_monitor.{c,h}`, `firmware/__init__.py`, `boards/__init__.py`, `boards/pico-arduino/`,
`boards/esp32s3-arduino/`, `help/boards.md`, `help/firmware.md`, `tests/test_firmware_monitor.py`,
`tests/fixtures/firmware/monitor_host.c`, `tests/test_boards.py`.

## 2026-11-19 — A configured color is drawn or reported, never dropped or fatal

A color the user names is read by the parser of what draws it, and one it cannot draw is reported
and the default drawn (registry `cfg-colors-drawable`). `border_color` is drawn by Textual, so
`title_bar.parse_color` (Textual's parser) reads it for the title bar and for the config editor's
check of the new `color` kind; core has no Textual, so a load cannot check it, and the TUI warns
when it applies the color. A Rich alias table (`defaults.COLOR_ALIASES`, `resolve_color`) bridged
CSS names to Rich's for the editor's preview and fed the app too: it turned `darkorange` and
`lightcoral` into Rich names Textual refused, and the TUI died at mount. It is gone; Rich-style
underscore names (`light_blue`) now warn and draw blue, and `lightgray` draws CSS's light gray.
`echo_fmt` is drawn by Rich, which drops a style it cannot read without a word (`[bold steel]`
loses the bold too) and raises on a stray closing tag, which failed the TUI on the first echo. It
is a `markup` key now, checked by Rich at a load, in the editor and from `/cfg`, and the echo uses
the default format when the configured one fails the check.

**Title-bar buttons stand apart from the bar** (registry `title-bar-stands-apart`): Chuck runs
several instances told apart by `border_color`, and a red or green bar swallowed the red or green
connection badge. A button within `BLEND_DISTANCE` (CIE76 delta E 40, measured on renders) of the
bar is shaded away from the bar's lightness, keeping its hue, rather than the palette being
reserved or the bar painted only in its gaps (which shrink to nothing on a narrow terminal).

**`--check` loads Rich** (Chuck's call, amending `flag-paths-light`): about 65 ms, because only
Rich's parser can say whether `echo_fmt` draws, and a `--check` that passed a broken one would
not be doing its job. **Where:** `title_bar.py`, `config._check_markup`, `ReplEngine._echo_fmt`,
`dialogs/config_editor.py`, `tests/test_title_colors.py`, `tests/test_cfg_schema.py`.

## 2026-11-19 — A quick config's port is its name

The 2026-11-19 review found that one Save after picking another port in the
title bar re-pointed `quick-COM7` at COM8 (H1), that a bare `termapy` after one
`termapy COM3` opened COM3 unasked or turned the one real config's auto-load
into a picker (M2), and that on Linux and macOS the short name typed for an
unplugged port looked for a config the plugged-in open never made (M4). All
three come from a quick config being a config in every mechanism but not in
its home: the 2026-11-08 entry put it in the user folder, never a project's
`termapy_cfg/`, so from inside a project the picker could not list the config
the session was running (L6). Chuck, shown that: "Why would they be saved in
a different place? They are just cfgs." The fear behind 11-08, a
`termapy_cfg/` appearing in a folder that just wanted a terminal, was already
met by `cfg_dir()`, which never creates one. Decided: a quick config is a
config. It lives where every config lives, is named for the port's short
name, so every spelling reaches one file; the port is the name, so every open
puts the file's port back, and a port picked in the title bar of a quick
session opens that port's own quick config instead of changing this one; and
a bare start never counts a quick config. Registry `quick-config-port-is-name`
replaces `quick-open-outside-project`. **Behavior changed:** inside a project
the config goes into the project (the ones already in the user folder still
open from any non-project folder); on Linux and macOS it is `quick-ttyUSB0`,
not `quick-dev-ttyUSB0` (a day old, in no release); a quick config no longer
auto-loads or shows in a bare start's picker. **Where:**
`config.quick_config_path`, `config.quick_config`, `config.is_quick_config`,
`config_resolve.find_config`, `title_bar.update_port`.

## 2026-11-19 — The README covers the terminal; the rest is one page away

Chuck's rule for termapy's breadth: you only use what you need, and lots more
is available; the extras (protocol testing, CRC, memory and symbols, file
transfer, boards, plugins, MCP) are there for agents more than for people.
Not a mode, not a download: a download buys a few megabytes (crcglot and
pyelftools are under 2 MB each and never load until used) and costs a second
release flow, and a mode is a knob the user must find, two apps to test and a
new seam. The gate is exposure, which already existed in two of the three
places: `/help`'s landing page shows the terminal group in full and folds the
others to one row each, and the palette lists only terminal entries. The
third is the README, which now covers the terminal and ends with a "More,
when you need it" table, one row per group linking its help page; the two
sections it held on protocol testing and extending termapy moved to their
pages (the inline-format screenshot, the log sample, the minimal `hello.py`
and the `examples/plugins/` list went with them), the generated format table
lives on the protocol page only, and the collapsed command list is the
terminal group's. A quick config ships with the Proto button off: a session
is a terminal. Presence-based promotion (a folded group opening when a config
has a `proto/` folder) was considered and left out until the folded rows,
which show counts and names, prove not enough. **Where:** README.md,
`help/protocol-testing.md`, `help/writing-plugins.md`,
`scripts/sync_format_tables.py`, `config.quick_config`.

## 2026-11-19 — The UI switches are /app's, with one handler each

`/cli`, `/tui` and `/vt100` were three bare top-level words, each a
different handler in each frontend (allowlisted in
`KNOWN_DIVERGENT_COMMANDS`), and the review's taxonomy question made the
drift visible. Chuck: `/app.tui`, `/app.cli`, `/app.vt100`, verbs that end
one frontend and start another, not a `/app.ui {mode}` setting (the setting
is the config key `default_ui`). Each is now one builtin in `app.py` with
one handler calling `ctx.ui.switch_ui(mode)`; what the switch does is the
host's, wired like `exit_app` (`SerialTerminal._switch_ui`,
`CLITerminal._switch_ui`), and a host already in that mode does nothing and
succeeds, so a script written for one frontend runs in the other. The
allowlist shrank by the two entries. `/cli.completion`, the CLI prompt's own
setting, is `/term.completion`: a builtin like the other `/term` toggles,
gated by a new `cli_repl` capability only the CLI's row has, so the TUI
answers "requires the cli_repl capability, the CLI's prompt (switch with
/app.cli)" rather than "Unknown command" (found by Chuck typing it in the
TUI), and `/help` says CLI only; the CLI's `_apply_cfg` rebuilds its prompt
when the key changes. A childless `/app.cli` may not carry the intro a
family needs, which is why the setting is not its child. Turning it off
used to drop the prompt to a plain `input()` inside prompt_toolkit's
patched stdout, which on Windows takes no keys (Chuck, trying
`/term.completion off`; the old `/cli.completion off` did the same): off
now means a prompt_toolkit session without the completer, the
suggestions and the dropdown's rows, never no session. **Migration v39 ->
v40** renames the four spellings in every command line a config holds (the
on-connect keys and each custom button), as the file spells its prefix or
with the `{prefix}` placeholder, whole names only (`/demo.vt100` keeps its
name). A user's own `.run` files are not rewritten: an old spelling fails
with a did-you-mean naming the new one. **Where:**
`builtins/commands/app.py`, `plugins/handles/ui.py`, `app.py`,
`app_hooks.py`, `cli.py`, `migration.py`.

## 2026-11-19 — /raw is /term.raw

A bare top-level word for what is `/term.send` without the line ending;
Chuck: "shouldn't raw be /term.raw?" Now a `/term` subcommand with the
encode-and-write `/raw` always had (`ctx.serial.write` is the primitive every
plugin has). The first cut invented a `SerialHandle.send_raw` for it, because
the encoded-write guard allowlisted per file and `term.py` also holds
`/term.send`, the command the guard protects; Chuck: no context function
invented to satisfy a test. So the guard's allowlist is `(module, function)`
keyed now, as the hex guard's is, `_handler_raw` has its own entry, and the
handle grew nothing. The dispatcher's typed-text fast path keys on
`repl.RAW_COMMAND`. Migration v40 -> v41 renames it wherever a config holds
a command line. **Where:** `builtins/commands/term.py`,
`plugins/handles/serial.py`, `repl.py`, `migration.py`.

## 2026-11-20 — A paste runs past a failing line, as a script does

Chuck, after a seven-line test paste stopped at its second line (a bare
`/term.raw`, there to show its usage line): "Should we add a 'continue on
error' mechanism for testing?" No new flag: a `.run` script already runs past a
failing line and ends only at a stop (`/expect` timeout, `/confirm` cancel,
`/stop`, Escape); the CLI gold depends on it. The paste was the one runner that
broke at any failure, and its docstring claimed it did so "as it stops a
script", which was false. Now a paste follows the script's rule (registry
`run-ends-only-at-a-stop`). **Behavior removed:** a paste of device lines into
a closed port answered `Not connected.` once and stopped; it now refuses each
line, as a script does. `/run.last` keeps stopping at the first failure: each
of its lines once succeeded, so a failure there means the state has changed,
and the line is a replay, not a test. **Where:** `app._paste_on_thread`,
`help/toolbar.md`.

## 2026-11-20 — -e takes the rest of the line

Chuck: "I usually want to run a quick command and not need quote chars."
`-e` read one string, so `termapy -e /help term.eol` was two tokens and a
usage error; the help page taught `MUST be quoted`. Now `-e` is
`nargs=REMAINDER` joined with single spaces, the shape `ssh host cmd args`
and `watch cmd args` use: `-e /help term.eol` and `-e "/help term.eol"` are
the same command, and quotes are needed only when the command's own spacing
matters or the shell would expand something. The cost is ssh's too: every
word after `-e` belongs to the command, a `--flag` included, so termapy's
flags go before it. Still refused: a second `-e` among the words and a line
break in the text (several commands are a .run file). **Where:**
`entry._ExecCommand`, `help/cli.md` "Quoting".

## 2026-11-20 — A one-shot opens the port only when its command needs it

From the command-line review Chuck asked for: seven print-and-exit flags
have an in-app twin (`--ports` and `/port.list`, `--usb` and `/port.usb`,
...), and the one thing that kept the twins necessary was that `-e` ran
inside a session that connected first. `termapy my_cfg -e /port.list` with
the board unplugged exited 1 with "Cannot open COM99 ... check the port
name with /port.list". Now the CLI asks the engine, `ReplEngine.needs_port`,
before connecting: a device line or a command whose declaration says
`serial_connected` connects first and fails as before; any other command
runs without the port, and the exec idle wait is skipped when no port is
open. The declaration is trustworthy by `state-answered-by-gate`. `--run`
stays eager: a script is a session (Chuck). The knowledge lives in the
engine so the TUI and MCP can ask the same question later (Chuck).
Such a one-shot's breadcrumb records the config's port but no open port.
**Where:** `repl.ReplEngine.needs_port`, `cli.CLITerminal._connects_first`.

## 2026-11-20 — --json before -e is the command's --json

Item 2 of the command-line review. `termapy --json -e /port.list` printed
the text table: the flag's help said it applied to three print-and-exit
flags, so with `-e` it was a silent no-op, while `-e /port.list --json`
gave the envelope. Now the flag means JSON wherever it stands: with `-e`
it is appended to the command as its own `--json` (a doubled flag is
harmless), so both spellings print the same envelope, and a bare device
line comes back as the envelope of the exchange, as a typed `AT --json`
does. Refusing with a usage error was the alternative; an unambiguous
request deserves the answer, not a correction (registry
`json-flag-reaches-the-command`). Folded in from Chuck's question the
same day: with no config loaded, a key page's closing line said the
editor "saves it to the config file", a file that did not exist; it now
says no config is loaded. **Where:** `entry.main`,
`builtins/commands/help._cfg_scope_text`.

## 2026-11-20 — --help groups the flags by job

Item 3 of the command-line review. Thirty flags in one flat list, in
declaration order, was the command line's real usability cost; the CLI
help page had the same flat table in a different order. Now both use
five argparse argument groups, in one order: start a session; run one
thing and exit; settings (Chuck: color, the output levels and the table
width "are not run one thing, they are settings"); ask about the machine
(no session, no port opened); running termapys. A flag that serves two groups (`-y`, `--json`) sits in
the one that uses it most and its help names the others. The usage line
and the exit-code epilog are unchanged. Chuck, on the first cut: "Why are
the blue titles in lower case?" The titles are Title Case (registry
`labels-title-case`), and `-h` sits in the first group so argparse's own
lowercase "options:" heading is gone (`add_help=False`). The description,
"TUI serial terminal with ANSI color support", was the first day's; the
one sentence `--help` and the pyproject now share says what termapy is
today. And the common flags have short forms, by convention: `-p -w -i -u`
for the discovery set, `-j`, `-V` for version (`-v` is verbose everywhere,
python, pip, ssh, curl), `-q -v`, `-c -r -d`; the rest stay long only.
**Where:** `entry._build_parser`, `help/cli.md` "Every flag, by job",
`pyproject.toml`.

## 2026-11-20 — A command that uses the port by argument says so

Found running the CRC tour after item 1 of the command-line review: with
one-shots connecting only for a declared need, `termapy --demo -e
/proto.crc.find cmd=AT+RND` answered `Not connected.` The command declares
no need because its need depends on its arguments (`cmd=` sends, `bin=`
does not), so its handler checks the port itself, which the rules allow
for exactly that case; the CLI used to connect for every one-shot, so the
check never fired there. An AST scan found thirteen in-handler checks:
reporters that only show the state, and six commands that use the port by
argument: `/proto.send` (`--dry-run` needs none), `/proto.crc.find`,
`/proto.crc.reverse`, `/profile.load cmd=`, `/cap.poll`, `/var.capture`.
Now `Command(uses_port=True)` declares that: `ReplEngine.needs_port` reads
it beside `needs.serial_connected`, so a one-shot connects first; `/help`
shows a hedged `serial_connected` row for it; and a guard makes it the one
license for a handler's own refusal (registry `uses-port-declared`). The
reporters are untouched: they return a view, not the refusal.
**Where:** `plugins/command.py`, `repl.ReplEngine.needs_port`, six
declarations, `tests/test_architecture.py`.

## 2026-11-20 — The flag twins are one table, and --chips is retired

Items 4 and 5 of the command-line review. Seven print-and-exit flags did
the job of an in-app command, and only `--alive` and `--kill` said so in
their help. Now `entry.FLAG_TWINS` maps each flag to its command, every
twin flag's `--help` ends with the sentence the table builds, "Same as -e
/port.list, without a session", the CLI help page's rows say the same, and
a test holds the three together and checks each twin is a registered
command (registry `flag-twins-declared`). The reason the twins stay is the
one stated in the review: a flag opens no session and no port, loads
nothing but what it prints, and answers before a config exists. Two
corrections while filling the table: `--info`'s twin is `/port.chip`, the
command that shares its producer (`port_control.chip_info`), not
`/port.info`, which reports the connected port's status and signals; and
`--version` has one, `/app.ver`. Not in the table: `--check`, `--watch`
and `--strict` have no in-app twin, and `--run` and `--proto` are session
runners, whose `-e /run` and `-e /proto.run` spellings are a question for
another day.
**Behavior removed:** `--chips` and `--chips=ftdi`. Their twin,
`/port.chip.list {pattern}`, dumps the same table through the same filter,
and `-e /port.chip.list --json` gives the records, which now carry `vid`
and `pid` as ints as the flag's JSON did. The flag was typed by nobody
before a config existed, which is the one thing a flag buys. **Where:**
`entry.FLAG_TWINS`, `cli_flags.py` (the runner gone), `help/cli.md`.

## 2026-11-21 — The editors highlight with Pygments, and tree-sitter is gone

The config, proto and script editors color their text through
`termapy.highlighting`, a Textual-free module that turns the document and a
lexer name (`json`, `toml`, `run`) into Textual's per-line highlight map in
UTF-8 byte offsets; `EditorTextArea` fills that map in place of the
tree-sitter query a `language=` would need. The four tree-sitter pins
(`tree-sitter`, `-json`, `-toml`, `-bash`) leave `pyproject.toml`; Pygments,
already a dependency (Rich requires it), does the work.

**Why:** tree-sitter was the only compiled dependency left in core termapy,
there for the cosmetics of three editors, and it cost more than it gave:
0.26.1 crashed the process on Windows while a TextArea loaded its query
(decision 2026-11-10 pinned it out), its binding ships no free-threaded wheel
and re-enables the GIL when loaded (py-tree-sitter #458, help wanted since
May 2026), and each release meant checking four pre-1.0 caps by hand. With
it gone, core termapy installs anywhere Python runs, the free-threaded build
included. The `run` lexer is termapy's own small grammar (comment lines,
`/command`, `$(NAME)`, `<-`, quoted text, numbers), which colors a script
better than the bash grammar that stood in for it. The same day the three
editors took one theme, `EDITOR_THEME`, whose JSON styles are read from
Rich's console table: until then the config editor wore Monokai (keys
pink, strings yellow) while `/cfg.show` printed the same file in Rich's
colors (keys blue, strings green), and the other two editors wore a third
palette; Chuck asked why. **Where:** `highlighting.py`,
`dialogs/_common.py`; the guard is `tests/test_architecture.py` (registry
`editor-highlight-pygments`).

## 2026-11-22 — No OS's reserved name is a name, and a quick config keeps its prefix

Chuck asked whether `quick-<port>` follows prior art or is a termapy
coinage. Tools that make a profile per thing name it for the thing and mark
the generator in the data (Windows Terminal's `source`, NetworkManager's
`id`), so a quick config named for its port alone, `COM3`, was weighed and
dropped: `COM1` to `COM9` are Windows device names. Windows 10 refuses them
as a folder or file name with any extension, and Windows 11, whose file
APIs accept them, still refuses them in Explorer. The prefix is what makes
the name legal, and the serial tool that names files after devices agrees:
minicom's are `minirc.<device>`, a fixed prefix and the device. Decided:
`quick-<port>` stays. Asked next whether a user may name a config `CON`,
Chuck wanted one disallow list for every supported OS, case ignored, rather
than a Windows rule (registry `names-portable`): a config travels in git,
and a name made on Linux must check out on Windows. The list is the union
of Microsoft's naming page and Python's `ntpath.isreserved`, which termapy
cannot call while it supports Python 3.11. **Behavior changed:** `/cfg.new`,
`--new`, the wizard, Save As, `/cfg.rename` and the data-file renames refuse
those names; a config made before with a reserved character still opens.
**Behavior removed:** a config made before with a device's name (`aux`,
`con`, `nul`) is no config on any OS, Linux and macOS included, so it is no
longer listed or loaded (registry `device-name-never-a-config`); rename its
folder and file to load it. This entry said such a config still opened
until the 2026-11-26 review (F22) found it untrue. **Where:**
`folders.validate_file_stem`, `folders.RESERVED_NAMES`,
`folders.RESERVED_CHARS` (moved from `config` by F21).

## 2026-11-22 — A new config is made one way, and --demo keeps the demo

The 2026-11-19 review found the creators of a config disagreeing while the
docs and the registry said they made the same files (H2): the New Config
dialog wrote `auto_connect: false`, so a config made with its Connect sat
disconnected at the next start, while `/cfg.new`, `--new` and a quick open
wrote `true`; and only a quick open turned on the EOL, Echo and Color
buttons that README's first minute teaches (M9). Decided: the rule is
`config.new_config`'s, not each caller's (registry `new-config-one-rule`).
A config connects when it loads if it names a port, the one case where
there is something to open, and starts with the starter buttons
(`STARTER_BUTTONS`, renamed from `QUICK_BUTTONS`). A quick open keeps one
difference, the Proto button off, since a session is a terminal. Where a
config lands stays two answers, now documented: `--new` from a shell starts
a project folder, every other creator writes where `/cfg.list` looks.

`--demo` rewrote the demo config and every shipped file at each launch
(`force=True` in the TUI and the CLI), while `/demo` and `termapy demo`
kept them, so a setting saved in a `--demo` session was gone next time
(M12). Now `--demo` keeps the demo too, and `/demo.force` is the one reset.
The cost: after an upgrade a demo script edited before keeps its old text;
a shipped file the user never had still arrives. **Behavior changed:** the
New Config dialog's configs reconnect at the next start; every new config
shows the EOL, Echo and Color buttons (a config written before keeps its
own); `--demo` no longer resets the demo. **Where:** `config.new_config`,
`config.STARTER_BUTTONS`, `app.py` and `cli.py` at `--demo`.

## 2026-11-22 — A setting is kept by /cfg.save, and every leave asks

The 2026-11-19 review found three ways to change a setting that differed
only in whether they asked, none in the CLI to keep one, and leaves that did
not ask (M3, M5, M6), and the `*` lighting up for what the config itself set
(H3). Decided, as the review recommended: a setting is changed for the
session by a setter, a button or `/cfg <key> <value>` alike, and kept by
`/cfg.save`, in every frontend, writing through the same method as the TUI
question's Save (registry `cfg-save-one-way`); every leave that would drop
unsaved settings asks where someone can answer (registry
`leave-asks-unsaved`); and what a config's own on-connect commands set is
the config's (registry `on-connect-is-the-config`), folded into the baseline
by measuring what the run moved, so a change the user made before connecting
is not swallowed with it. A stop request asks too, in the TUI: a session
with unsaved settings may outlast `--kill`'s grace period rather than lose
them. The CLI asks at the prompt, only when stdin and stdout are terminals, and
not on a stop request, which arrives while the prompt owns the terminal. **Behavior
removed:** `/cfg.auto`, and the TUI's Yes/No dialog on `/cfg <key> <value>`
(`CfgConfirm`): `/cfg` applies at once in every frontend, as `/cfg.auto` did.
**Behavior changed:** `/app.cli`, `/app.vt100` and a stop request ask in the
TUI; `/exit`, `/app.tui` and `/cfg.load` ask in an interactive CLI.
**Where:** `TerminalHost._config_owns_its_changes`, `_may_leave`,
`describe_saved`; `cfg.py` `_handler_save`.

## 2026-11-23 — An MCP client never leaves a command a person's session runs unasked

Found while planning `/cap.out`: with no flag set, an MCP client could run
`/cfg on_connect_cmd <command>` and `/cfg.save`, and the person's next TUI or
CLI connect ran that command with the person's reach, outside every MCP
fence. Today that could overwrite any file of theirs with device output
(`/cap.text <absolute path>`); with `/cap.out` it would be
`/print anything >> ~/.bashrc`. Chuck chose "Fence auto-run": the line is
what runs with no one asking, the reason `plugin/` and `viz/` are fenced.

`/cfg` refuses an MCP client a key `CfgKey.runs_unasked` marks
(`on_connect_cmd`, `tui_on_connect_cmd`, `cli_on_connect_cmd`), so no save
keeps one, and `ctx.fs.guard_file_write` (renamed from `guard_replace`)
refuses a file write that would make a config file. Every `command` key that
runs outside MCP carries the mark (registry `mcp-no-auto-run`). An append now
counts as changing a file: outside the config's folder it is refused as a
replace is, which closes `mode=append` onto a file such as `~/.bashrc` when
`TERMAPY_MCP_FS_UNCONFINED=1` is set.

What did not move: the 2026-11-05 entry's "mcp should be able to write json,
cfg, run etc to its own folders". `mcp_on_connect_cmd` runs only under MCP
and stays the client's; so do `.run` scripts, which run when a person names
one, and `custom_buttons`, which run on a click (both weighed and left open).
**Behavior removed:** an MCP client setting `on_connect_cmd`,
`tui_on_connect_cmd` or `cli_on_connect_cmd`, appending to a file outside the
config's folder, and writing a `.cfg` by a capture or `/profile.save`.
**Behavior changed:** plugins call `ctx.fs.guard_file_write`; `guard_replace`
is gone.

## 2026-11-23 — A trailing > or >> writes a command's output to cap/, and a cmd= line keeps its flags

Chuck asked for shell-style redirects on REPL lines; he reads `<<` the C++ way,
and the trailing `> file` / `>> file` form won. A typed termapy line ending in
one is `/cap.out <file> mode=new|append cmd=<line>`, read off the line as typed
by the engine (`ReplEngine._redirected`), as a bare line becomes `/term.send`:
a directive cannot do it, since it sees neither the prefix nor which commands
take their text raw (registry `redirect-is-cap-out`). `/cap.out` runs the line
through `ReplEngine.dispatch_to`, the new door that runs a line as typed with
what it prints handed to a writer. Writes stay in `cap/` behind `/cap.text`'s
guards, which the same day stopped an MCP client appending outside the config's
folder and writing a config file.

The redirect needed the inner command to keep its flags: the dispatcher took
`--json` and the level flags off the whole line, so `/cap.out f cmd=/term.info
--json` gave `/cap.out` the envelope, as `$(X) <- /cfg.list --json` gives
`/var.capture` one. Now a command whose command line is its `cmd=` (a keyword
`command` param) owns only the flags before it (registry
`command-arg-keeps-its-flags`). **Behavior changed:** for `/repeat`, `/ping`,
`/cap.text`, `/cap.bin`, `/cap.poll` and `/cap.wire`, a flag after `cmd=` is
the inner line's; `/repeat --json count=3 cmd=...` still gives `/repeat`'s
envelope. A nested line prints no envelope of its own except through
`dispatch_to`, so `--json` after `/repeat`'s `cmd=` now changes nothing. The
hand-rolled holdouts (`/var.capture`, `/profile.load cmd=`, `/cap.struct`,
`/cap.hex`) read flags as before.

## 2026-11-24 — A status page's value is the fact that leads, or None, never a summary

Found testing the redirect: `/term.info --json >> info.jsonl` wrote every fact twice, once
typed in `data` and once as a sixteen-line `echo=off` string in `value`. The 2026-11-08 audit
left the status pages' summary lines as text; they were the one place a composite
`x=on, y=3` summary was still a `value`, which the same day's rule says a value never is.
Now a `CmdResult.record`'s value is the fact that leads, a name or a count, or None when the
facts are independent settings, each answered by its own command (registry `value-is-scalar`,
whose guard now flags a record whose value is an f-string or a join, followed through a local
name, probe-proven). Nothing reported is `None` rather than `""` (`value-typed`: None for
nothing). **Behavior changed**, as a script and an agent see it: `/term.info`,
`/term.json_fmt` and `/proto.info` answer None (`$(X) <- /term.info` is empty; read one
setting through its own command, `/term.echo`, `/proto.hex`); `/seq` answers its number of
counters (`0` with none) where it answered `seq1=3, seq2=7`; `/port.chip *` answers its number
of ports where it answered the device names one per line; `/profile.info`, `/sym.info` with
nothing loaded and a `/port.chip` that finds no port answer None where they answered `""`,
which a script reads the same. The pages a person reads are unchanged. Not in this entry: nine
answers still join a list into `value` (`/search`, `/help`'s candidate list, `/help.target`,
`/firmware.copy`, `/board.firmware`, `/proto.crc.<lang>`'s written files, `/app.explore`,
`/app.kill` and MCP's profile dispatch); they are lists, a family of their own.

## 2026-11-24 — A capture keeps the value, the page, or with --json the envelope

Testing the entry above, `$(T) <- /term.info` stored nothing: a capture kept the command's
`value`, and the page's value had become None. Chuck: the REPL is for a person exploring, JSON
mode for code, and the output levels already choose what a command prints. Capturing the printed
text alone would break the pipeline idiom (`$(crc) <- /proto.crc.find cmd=AT+PKT` then
`/proto.crc.c $(crc)`: at quiet `/proto.crc.find` prints the match with its details, and
`/port.disconnect` and `/var.clear` print nothing), so a capture keeps (registry
`capture-reads-the-flag`, `ReplEngine.capture`) the value as a person reads it, or the page the
line prints at quiet when it has none, and with `--json` the envelope, one line. A mode that kept
a level flag's text was built and dropped the same day: nothing needed it, and the rule reads
better without it; a level flag on the line sets only how the line runs. `$(X) <- line` is now `/var.capture X cmd=<line>`, so the line
keeps its flags and its text as written (registry `command-arg-keeps-its-flags`) and runs through
`dispatch_to`, the door `> file` uses; `split_rest` stopped rewriting `a = b` inside the line after
`cmd=` for every command that takes one. `/help capture` is the page (an idioms row). Text
that leaves the screen, a capture or a `> file`, is laid out as a terminal shows it less termapy's
two-space gutter: a plain line gets the gutter from its frontend and a markup line carries it in
its text, so `$(T) <- /term.info` kept each row's screen indent until the block lost the indent
it shares. A value of several lines shows under its `$(T) =` line.
**Behavior changed:** `/var.capture NAME <command>` is `/var.capture NAME cmd=<command>`; the
positional form fails with its usage. `$(X) <- /cmd --json` stores the line's envelope where it gave
`/var.capture` its own; the capture's own `--json` goes before `cmd=`. A captured line runs at quiet
where it ran silent, its output collected, not shown. `/repeat cmd=/print a = b` prints `a = b`
where it printed `a=b`.

## 2026-11-24 — An answer that is text prints at quiet; the session's level is only the screen's

Reviewing the output levels against variables: `/print` put its text on the output channel, so a
quiet session or script showed nothing, and `/print Hello > foo.txt` at quiet wrote an empty file.
Chuck: `/print --quiet foo` should print `foo`. Quiet is the result channel and errors, and a
command whose answer is text it prints prints it there (registry `answer-text-on-result`, an `ast`
guard, probe-proven): `/print`, `/print.r`, every folder `.dump`, `/log.dump`, `/cfg.dump`, the
`/app` dumps, `/app.state` and `/app.config`'s paths and `/run.help <script>`'s docstring. The
unknown-variable warning moved there too: it exists so a typo does not reach the device in silence,
and quiet is MCP's level. A `> file` runs its line at normal unless the line names one (registry
`redirect-is-cap-out`), since the session's level says what the screen shows, not what a file asked
for holds. A bare `$X = 5`, refused and never run, is an error, not a warning beside success
(registry `failure-is-failure`). `/help level` and `cli.md` say silent prints only errors, which it
always did. **Behavior changed:** at quiet those commands print their text and the warning shows;
`/print` and the dumps keep their dim color; a bare `$X = 5` fails, so a script shows it as an
error where a yellow warning stood, and runs on; a redirect at a quiet or silent session writes what the line
prints at normal.

## 2026-11-24 — A list answers its count, wherever it is not a table

The status-page entry above left nine answers that joined a list into `value`, one name per line:
`/search`, `/help`'s candidate list, `/help.target`, `/firmware.copy`, `/board.firmware`,
`/proto.crc.<lang> file=`, `/app.explore`, `/app.kill` and MCP's profile dispatch when a silent
command answers; the widened guard found two more through a local name, `/ymodem.send` and
`/zmodem.send`, which joined their file names with commas. Each now answers its count, its names in `data`, as a table does (registry
`value-is-scalar`, whose guard now flags any value built by a join, followed through a local name,
probe-proven; an f-string only on a record, since elsewhere it is often one fact a command accepts
back); `/proto.crc.c`'s generated source, one document its join lays out, is the allowlisted
exception. `/proto.crc.<lang>` prints its source, and its `file=` reply naming what it wrote, on
the result channel, as `/firmware.copy` does (registry `answer-text-on-result`). **Behavior changed**, for a script and an agent: `$(N) <- /search kettle` is a count, `0`
with no match, where it was the names or empty; the same for the others; `--json` and MCP read the
names in `data`.

## 2026-11-24 — What a click on a file does is declared once per folder

Chuck: `/cfg.info` is a file and folder lister, so it should link in the terminal and answer a
dictionary in JSON mode, as a generalish solution to the file and folder commands. It printed its
tree as markup, so `--json` carried the drawing as one string and no data. What a click on a file
did was spelled in three places: `/run.list` and `/proto.list` by hand, the generic `.list` as
`<folder>.show`, and `/cfg.info` not at all. Now it is declared once, on the folder's `FolderSpec`
(registry `folder-links-declared`): `family`, the command its `list`/`show`/`dump` family hangs
under (`run.profile` for `prof/`, which `build_folder_subcommands` took as an argument); `open`, the
command a click on a file runs, `<family>.show` unless the folder says otherwise (`run`,
`proto.run`); and `edit`, the dim `edit` beside it (`run.edit`, `proto.edit`, `plugin.edit`).
`folder_ops.file_click` and `folder_links` are its readers, for every `.list` table and for
`/cfg.info`'s tree, which `FileTree.pieces` draws as a page of links over the same walk `render`
uses. Its root lists every file there, not the config and its log alone: the report it writes,
the history, the MCP log and anything else but a dotfile, which no `.list` shows either, the
config's own opening by suffix from
`folders.ROOT_FILE_OPEN` (the config in its editor, the report and the session log in the viewer).
Chuck asked why a `.json` was no link: a file nothing declares, in `sym/`, `dev/` or at the root,
now prints in the log window with `/cfg.file` (`folders.FILE_PRINT`), or, over 10 KB
(`FILE_PRINT_MAX_BYTES`), opens in the system viewer with `/cfg.file --display`: Chuck clicked a
device file converted from an SVD and the log window stalled, and the "escape to cancel" the prompt
showed did nothing: a file's text now prints through `waiting.print_lines`, which Escape (Ctrl+C in
the CLI) ends with `Stopped after N of M lines.`, the value still the whole text. `/cfg.file`, `/show`,
`/credits` and `/mcp.catalog` print on the result channel, the dumps the levels sweep missed
(its guard now reads a loop over the value's lines). `/cfg.info` answers a record: the page, the files by folder as data (each a `file_record`,
the shape every `.list` answers, the folders a mapping from name to files) and the report's path as
the value. A record page could not carry links until now: `RecordView.lines` flattened a
`PieceLine` to markup, so dispatch prints a page through `RecordView.segment_lines` and
`IOHandle.result_markup_segments`, the result twin of `output_markup_segments`, and a frontend that
cannot click prints the markup it always did. `viz/`, `sym/`, `dev/`, `lib/` and `firmware/` have no
command family, so their names stay listless until one is mounted; their files print with `/cfg.file`. **Behavior changed:** `/cfg.info --json` answers the dictionary, its
`output_lines` empty, where it carried the drawn tree; its tree prints on the result channel, so
quiet shows it; `/plugin.list` gains the EDIT link `/run.list` and `/proto.list` have.

## 2026-11-24 — A flag that names a subcommand points at it

`/demo --force` answered `Usage: /demo`, though the reset is `/demo.force`: the flag was retired for
the subcommand, and a command with no declared flags hands an unknown `--word` to its handler as
text. termapy spells an operation as a subcommand, never a flag, so a person will type `--force`
for `.force` anywhere. Dispatch now answers a `--word` the command does not declare, where
`<command>.<word>` is a subcommand, with `Unknown flag: --force -- did you mean /demo.force?` before
the handler runs (registry `flag-names-subcommand`). A command that takes its text as written
(`/term.send`, `/print`) keeps the token.

## 2026-11-24 — Every data folder has the one command family, from its row

Chuck, on the folder families: the commands spread across `/proto`, `/cfg`, `/plugin` and the rest
will not stay consistent unless the way they are handled is table driven. The table is `folders.FOLDERS`,
and `folder_ops.build_folder_subcommands` already built one family from a row's flags; what varied was
where it was mounted and whether it was mounted at all: `sym/`, `dev/`, `lib/`, `viz/` and `firmware/`
had no `.list`/`.show`/`.dump` (their files printed through `/cfg.file`), each caller passed its own
`noun=`, and `/firmware` spelled `.list`, `.show` and `.dump` of its own over the shipped catalog, so
one verb meant the config's folder in one family and termapy's package in another. Now every row
declares `family` and `noun` (registry `folder-family-from-table`): `sym` (a click on a table runs
`/sym.load`), `dev` (its `.list` stays the loaded devices, since a dev/ file is one, and bare `/dev` runs it; `/dev.delete <part>`
removes a part from the config and the host reloads the devices through `folder_changed`), `dev.lib` (its
`.list` the library's parts, since lib/ is a tree whose root-level files say nothing), `proto.viz` (a new
node under `/proto`, with `edit` and `/edit.viz`) and `firmware` (with `edit` and `/edit.firmware`). The
guard holds each family to its row, whole, and lets a plugin replace `.list` alone with a listing
declared `state=True, shows=True`. The shipped firmware catalog is `/firmware.lib`, bare `/firmware`
still, with `.lib.show` and `.lib.dump`: the noun beside the folder, as `/dev.lib` is beside `dev/`, so
the plain verbs always mean the config's folder. Weighed and not taken: mounting the family under a
`.files` node where a plugin had verbs of its own (one more spelling per folder), and letting the
loader mount families itself (hides the declaration from the plugin file the next command is copied
from). **Behavior changed:** `/firmware.list`, `.show` and `.dump` are the config's `firmware/` folder;
the catalog's verbs are `/firmware.lib`, `.lib.show`, `.lib.dump` (migration v42 renames them in a
config's command lines). `/sym`, `/dev`, `/dev.lib`, `/proto.viz` and `/firmware` gain `.list`,
`.explore`, `.show`, `.dump`, `.rename` and `.delete`; `/cfg.info`'s tree links their folder names and
files. Open: `/sym.delete` of the loaded sidecar leaves the table loaded until `/sym.unload` or the next
load; `fs.py`'s `_FOLDER_ATTRS` is a second, older folder table (`ctx.fs.resolve`) not yet read from
`FOLDERS`.

## 2026-11-24 — A --web session served to the network is confined to the config folder

Branch 3 of the `/cap.out` plan (Chuck, 2026-11-24: "careful that we handle security properly").
The WEB row inherited the TUI's `filesystem_unconfined`, so a browser on another computer, which
reaches the port with no login, could capture to or `>>` onto any path on the serving machine. The
row now follows `gui_apps`' loopback rule (decision 2026-11-13): served on a loopback address the
viewer is the operator at this desktop and keeps host-wide paths; served to the network the session
is confined to the config folder as an MCP server is, and `TERMAPY_WEB_FS_UNCONFINED=1` in the
server's shell, the twin of `TERMAPY_MCP_FS_UNCONFINED`, lifts it (registry `web-network-confined`).
The web banner lists the confinement beside what else the row lacks, since it is generated from the
row. The three confinement refusals (`ctx.fs.resolve`, `ctx.fs.guard_external_path`, `/log.dump`)
said "The MCP host is confined ... set TERMAPY_MCP_FS_UNCONFINED=1", wrong under `--web`; they are
one sentence now, `capabilities.confined_text`, built from the capability's hint, which names both
opt-ins. Not moved: a network-served WEB session keeps `host_info` and `network_egress`; whether a
remote viewer should see the USB bus and open `socket://` ports is open. **Behavior removed:** a
`--web` session on a network address reading or writing a path outside the config folder without
the opt-in.

## 2026-11-24 — Bare /dev keeps its family page

A correction to the folder-families entry above, which says bare `/dev` runs `/dev.list`. That
change was made after the branch's suite had run, and the merged suite caught it: a bare family
printing what it is for and its subcommands is established behavior (registry `family-has-intro`,
`tests/test_family_intro.py`), so bare `/dev` keeps it and `/help dev` ends with no devices table.
`/dev.list` is still the `dev/` family's list, the loaded devices. Behavior is as before the folder
families.

## 2026-11-24 — pyserial is vendored at its unreleased master, one commit

pyserial is maintained again since late 2025 but has cut no release after 3.5 (November 2020), and
3.5's RFC 2217 client calls `Thread.setDaemon` and `setName`, which Python has deprecated; that
client is every `rfc2217://` port termapy opens, and `termapy --serve` stands on the same module.
Chuck chose to vendor upstream's `master` at commit `a5c48d44` (2026-02-27) whole, after checking
that the vendored copy carried no changes of its own (it was 3.5 byte for byte, apart from line
endings). This reverses his 2026-10-31 call, made after a throwaway trial, not to vendor
unreleased upstream. What changes for termapy: the thread fix; on Linux and macOS an open no
longer clears the input buffer, so bytes a device sent before the port opened now arrive; Linux
custom baud rates use the right `termios2` constants on more architectures; macOS skips `tcdrain`
on a PTY, where it could block forever; `spy://` gains `rawlog=` and `log=`, which write to
Python's logging; `serialcli.py` and `serialjava.py` are gone. termapy uses none of the internals
that changed (`ListPortInfo.apply_usb_info`, `serialutil.Timeout`'s attributes, `portstr`).
`vendor/LICENSES.md` names the commit; the vendoring rule of 2026-06-21 stands, and when pyserial
releases past 3.5, it moves from `vendor/` to a declared dependency.

## 2026-11-24 — termapy's hardware tests stop at 16 KB transfers

The hw_loopback's chunked-write test sent 2 MB, the stream `help/ports.md` measured, and failed on
the bench rig at 921600 since 2026-11-20, with bare pyserial losing lines too, so it measured the
adapter and the PC rather than termapy, and it blocked the release gate. Chuck: serial interfaces
and termapy are not meant for transfers like that; the median exchange is under 64 bytes, with an
occasional one-way kilobyte, so fretting over 2 MB is not worth it, and 16 KB is the ceiling for a
test transfer. The test now sends 16 KB (256 numbered lines) through `SerialPort.write` at 921600
and requires every line; its docstring says why it stops there. The 64 KB flood of the
driver-buffer test stays: it is a detector for silent byte loss, not a transfer. The megabyte
tables in `help/ports.md` stay as dated measurements. **Behavior removed:** the hardware check of a
2 MB stream.

**2026-12-04:** the megabyte tables moved, verbatim, to `docs/measurements/serial-throughput.md`;
`help/ports.md` keeps the plain advice and links them (Chuck, in the structure review).

## 2026-11-24 — termapy --serve shares serial ports on the network, as a session kind of its own

Chuck asked how to reach a serial port on another machine. pyserial's `rfc2217://` client is the
near side and was always in termapy; the far side needed pyserial's example script,
`rfc2217_server.py`, which is not installed with pyserial. termapy's vendored pyserial already has
the server's protocol, `serial.rfc2217.PortManager`, so `termapy --serve PORT[=TCPPORT] ...` is
the far side: each named port on its own TCP port, 2217 and up, one client at a time, the client's
baud rate, frame and lines applied to the real port. Chuck's choices, asked one at a time: several
ports per process, named one by one (M of N, so a client's URL never changes; no pattern or `all`
form); one address for all of them, `--listen HOST`, loopback without it and never a wildcard,
as `--web`; and a port that is unplugged or resets is reopened about once a second while its TCP
port keeps listening, while a port that fails its first open ends the run (a mistyped name is an
error, never a silent wait). A port opens through `config.open_serial`, so the allowlist, the
exclusive lock and serial-number names hold (registry `serve-opens-like-a-session`); the bridge
owns its threads and joins them (`serve-pumps-joined`); listening stays local by default
(`serve-local-by-default`).

After the first plan Chuck added two requirements. A port server is a session kind of its own,
stopped through `/app.kill`: the kinds are one table, `breadcrumbs.SESSION_KINDS` (`tui`, `cli`,
`mcp`, `web`, `vt100`, `serve`), a kind is a `/app.kill` and `--kill` target (`/app.kill serve`), a
breadcrumb may name several ports (`Crumb.open_ports`), and the server answers a stop request as
a session does (registry `session-kinds-one-table`). And a server, like a one-shot, starts fast
because it needs none of the system: `flag-paths-light` now names the server path, and two
top-level imports moved into the functions that use them (`port_control`'s plugin-framework
imports, `config`'s `shutil`), which took the server path's imports from about 290 ms to about
160 ms. The simulators gained the pyserial members an RFC 2217 client asks a port for
(`reset_output_buffer`, `break_condition`), so `--serve DEMO` needs no hardware. Weighed and not
taken: a raw `socket://` mode (netcat, PuTTY raw; the baud rate would be fixed on the server), a
Windows service (pywin32), and a wall-clock ceiling test (it flakes; the module set is what
regresses). Then, with several things running, Chuck wanted `--alive` to say more than the mode:
a server's breadcrumb now names where it answers (`Crumb.address`: each `rfc2217://` URL, a `--web`
server's `http://` one) and the client on each served port (`Crumb.clients`, the current one only,
never a history), as JSON lists an older termapy ignores; `--alive` shows them in an ADDRESS column
that hides while no server runs. The address is bound once at start; the client changes at each
connect and leave, when the breadcrumb is rewritten, as a session's is at a connect. And starting
one in the background took PowerShell's `Start-Process` with an argument list (Chuck: "what kind
of insanity is that"), so `--detach` does it on every OS: the same command, started by
`port_server.start_detached` with no console and no controlling terminal, its output in a
`<stamp>-serve.log` the diagnostic log prunes, and the command returns once the new server's
breadcrumb names the addresses asked for (registry `serve-detaches`); every event is in the
server's diagnostic log too. Last, a client whose far end vanished without closing (a laptop
asleep, Wi-Fi gone) sent nothing, so the server waited on it forever and refused every other
client; each connection now has TCP keepalive (probes after 30 s of silence, every 5 s, given up
after 4), and the receive that times out is told apart from the loop's own poll timeout by its
errno, so the client ends and the port is free (registry `serve-pumps-joined`). **Behavior
changed:** `/app.kill` and `--kill` take a kind as a target, and pick a config named like a kind
as well; `crumb_holding` matches any port a breadcrumb names; `--alive` and `/app.alive` gain
ADDRESS, and their JSON records `address` and `clients`.

## 2026-11-24 — The vendored pyserial carries one change: no `platform` import

The first CI run of pyserial's `master` failed `TestPathsStayLight` on every Linux and macOS job:
`serialposix.py`, which Windows never loads, now imports `platform` at load, only to call
`platform.machine()` when it picks Linux's `termios2` constants. On POSIX that value is
`os.uname().machine`, so the copy reads it there and drops the import (marked `termapy:`, listed
in `vendor/LICENSES.md`), and a one-shot still loads no `platform` (registry `flag-paths-light`).
Chuck chose the patch over counting `platform` as a start-up library on POSIX. This amends the
entry above that vendored `master` whole; it is a candidate for a pull request upstream. The same
CI run found termapy's ZMODEM receive from lrzsz's `sz` failing its CRC-32 check on macOS, the
first macOS run that had ZMODEM in it; ZMODEM is a preview, so that test is marked `xfail` on
macOS and the release notes say so, until it is debugged on the Mac bench.

## 2026-11-24 — A ZMODEM receive that fails its CRC check ships as a known issue

The next CI run showed the failure above is not lrzsz's: two tests receiving from termapy's own
sender over a `socket://` port failed the same CRC-32 check on macOS 3.15, after passing on both
macOS jobs of the run before, and a receive test failed once on Windows the same day with "Unknown
header format byte". A failed receive lands nothing, since its files land only when the transfer
completes (registry `xfer-recv-staged`). ZMODEM is a preview, so Chuck chose to release with the
bug named in the release notes: every test where termapy receives is `xfail` on macOS, non-strict
because it does not fail every run, from one marker in `tests/test_zmodem.py`. This widens the
entry above from one test; the bug is the next thing debugged.

## 2026-11-25 — ZMODEM is a prototype until its receive is fixed

The release prep's tox run failed `TestRecvCommand::test_two_files_in_one_session` on Windows
under Python 3.14 with the same `Data subpacket CRC-32 error` macOS CI showed, so the receive
bug is on every OS, not macOS alone. Chuck chose to say so the way the dev-board commands do:
`/xfer.zmodem` moves from preview to prototype (new and incomplete, may change or be removed,
a note once a session when it first runs), its help page names the error, and the receive
tests are known failures on every OS, non-strict, from the one marker in
`tests/test_zmodem.py`. This widens the entries of 2026-11-24 above. It returns to preview,
by a dated entry, once the receive is fixed. The same day he cancelled the v0.82.0 release to
fix the network-port gaps first.

## 2026-11-25 — A network port refuses the commands it cannot carry out

pyserial's `socket://` carries bytes and nothing else: it ignores the baud rate, frame, flow
control, DTR, RTS and break, and reads CTS, DSR and CD as 1, so `/port.baud_rate 9600`,
`/port.dtr off` and `/port.break` reported success on a port they never reached. Chuck chose to
refuse what cannot work rather than warn, and asked whether that breaks a config pointed at a
network port; it does not, since connecting runs none of these commands. Two session-state
capabilities say it: `port_settings`, false only while a `socket://` port is open, which the
`/port` setting commands declare (`CapabilitySet.PORT_SETTINGS`, so a bare query still answers
the config's value with no port open) and the line commands with an open port
(`SERIAL_LINES`); and `local_timing`, false while any network port is open, which
`/proto.send` reads for an inline `~Nms` delay. `rfc2217://` carries the settings and lines, so
only the delay refuses there. Framed request and reply commands (`/ping`, `/proto.*`,
`/cap.poll`) keep working on a network port: their 50 ms silence framing can split or merge
a reply over a network, a known limit, not refused (registry `socket-port-settings-refused`).

## 2026-11-25 — A network port is typed in the port dialogs and tested with /port.test

Nothing discovers a serial port on another machine, so its URL has to be typed, and until now
that meant editing the `.cfg` or typing `/port.connect`. Chuck asked for a way to enter one in
the Select Serial Port dialog, with a test. `/port.test <port>` opens a port with the session's
settings and closes it again, through the connect's own opener (the port policy, the exclusive
lock) and its error wording (`serial_engine.classify_serial_error`, published for it); it
refuses the port the session has open. Select Serial Port and the New Config wizard gain a
**Network Port...** button that swaps the port list for a field, with Test and, in the picker,
Use; Test dispatches `/port.test` from a worker, as a dialog action dispatches its command
rather than open the port itself (registry `raw-primitive-one-home`), and Use dismisses the
URL, so whatever applies a picked port applies it. A port a local `termapy --serve` shares is a
row by its URL, read from the server's breadcrumb. **Behavior changed:** the picker opens even
when the machine has one port, where it used to pick that port without asking, since the
dialog is now also where a network port is typed.

## 2026-11-25 — A network port answers fast and fails in plain words

A read-only run against the COM4 bench board served over `rfc2217://localhost:2217` found three
things. Every `rfc2217://localhost` open took 2.4 s on Windows where `127.0.0.1` took 0.4 s:
`localhost` names `::1` first, `--serve` listened on `127.0.0.1` alone, and Windows takes two
seconds to refuse an address nothing listens on. `--serve` now listens on every address its
host names, one socket each on the one TCP port (registry `serve-local-by-default`). `/ping`
stopped its clock when `read_raw` ended the frame, after the reply's last byte and the frame
gap's silence, so every time it reported, on any port, was about 50 ms high; it now times
the round trip to the reply's first byte, through `ctx.serial.wait_for_data`, which only the
TUI had wired: the CLI and MCP got the handle's stub, which always said no, and
`TerminalHost` now wires it for every frontend. And pyserial words a network port's failures by
its internals (`[WinError 10061] ...`, `Remote does not seem to support RFC2217 or BINARY
mode`, `connection failed (reader thread died)`); `serial_engine.network_error_text` says what
happened with the `host:port` it concerns, at the open and in the reader. **Behavior changed:**
`/ping`'s times drop by the frame gap.

## 2026-11-25 — --serve makes you name the address it listens on

Chuck asked why `--serve` defaulted to `localhost` when the point of the feature is the network.
termapy can find the LAN address (the one the default route uses: here the Wi-Fi's, with the
WSL vEthernet and link-local adapters beside it), but he chose to make the person pick: guessing
is the problem, since the wrong adapter opens a port with no login to the wrong network. So
`--listen` is required with `--serve`, and leaving it out is a usage error listing this
machine's addresses (`port_server.listen_choices`: `localhost` for this machine only, then the
default route's, marked, then the rest), with an example built from the ports named; a bare
`--serve` lists the serial ports to share. The registry row `serve-local-by-default` becomes
`serve-listen-named`. **Behavior changed:** `termapy --serve COM3` no longer serves on
`localhost`; it says to add `--listen localhost` or an address.

## 2026-11-25 — --detach opens no window on Windows

`--serve --detach` started the server with `DETACHED_PROCESS`, and on Windows a console window
flashed up: a venv's `python.exe` is a launcher that starts the real interpreter, and a detached
launcher leaves that interpreter no console, so Windows opened it one of its own.
`start_detached` now uses `CREATE_NO_WINDOW` (`port_server._detach_flags`): the launcher gets a
console that is never shown, and the interpreter shares it. It is still not the console
`--detach` was typed in, so closing that window does not reach the server, and the process group
of its own still keeps a Ctrl+C there from reaching it. Windows ignores `CREATE_NO_WINDOW` beside
`DETACHED_PROCESS`, so the second is gone (registry `serve-detaches`). Released as 0.82.1.

## 2026-11-25 — A command names the ability it needs, never the OS

Asked whether an OS-specific command should declare a capability such as `windows_required`, we
read every `sys.platform` check behind a command. Most are one command doing what each OS allows
(the in-use column of `--watch`, the in-use probe of `--ports`, the launcher `/cfg.icon` makes)
and have nothing to refuse. The `/port.chip` fields only some OSes report (`negotiated`,
`latency_timer`, `driver`, `permissions`) answer `n/a` elsewhere, a true answer that depends on
the chip as much as the OS. One command cannot work at all on one OS: `/port.usb` has no reader
on macOS. It now needs the `usb_tree` capability, named for the ability rather than an OS: a
capability says what a command needs, never where it runs, and an OS name would turn false the
day a reader is written (macOS keeps the tree in its IOKit registry; termapy reads none).
`capabilities.detect_usb_tree` is the one answer, read by every frontend's row and by
`usb_tree.gather_usb_tree` (registry `usb-tree-capability`).

The same reading found the `/` popup hiding, off Linux, every command whose help line matched
"linux ... only" (`app._LINUX_ONLY_RE`): a fact the code relied on lived in prose, so rewording
a help line changed the UI. The regex is gone, and a guard keeps code from deciding anything from
help text (registry `help-text-not-behavior`). **Behavior changed:** the `/` popup lists
`/port.chip.negotiated` and `/port.chip.latency_timer` on every OS, where off Linux they answer
`n/a` (on Windows the latency timer points to Device Manager); on macOS the gate refuses
`/port.usb` with the capability's hint instead of the handler's "USB tree is not available on
darwin", which `termapy --usb` keeps, since a flag calls the core directly.

## 2026-11-26 — Stopping a session is /app.stop; kill is left for a forced end

`/app.kill` and `termapy --kill` never ended a process: they ask each session to leave the way
`/exit` leaves, wait, and name the OS command that forces one that stays (registry
`stop-asks-first`). The name promised more than the command does, and the code behind it already
said stop (`request_stop`, `stop_sessions`, `running/<pid>.stop`). They are now `/app.stop` and
`termapy --stop`, and `/app.alive`'s link column is STOP, as `docker stop` asks and waits where
`docker kill` forces. The registry ids follow (`stop-asks-first`, `stop-verifies-identity`).
`kill` stays free for a command that forces an end, which termapy does not have.
**Behavior changed:** the old names are gone, with no alias. Config migration v43 renames the
command in the on-connect keys and custom buttons; a `.run` file that names it is not rewritten.

## 2026-11-28 — Compatibility reaches two config versions back

termapy has no installed base to protect: one person runs it, and the migration ladder is more
insurance than need. So a config, script or install more than two config versions old carries no
weight in a design trade: it never decides which module owns a table, never keeps a shim alive,
and is never the example a test is built around. The migration mechanism itself stays (a renamed
key or command still gets its rung), and pruning old rungs is a separate call.

The first thing it retires is the runtime rewrite of `{clock}` and `{datetime}`, which
`variables.expand_vars` ran on every line so a script from before config v24 kept its stamps.
**Behavior removed:** a `.run` file or a typed line that still spells them prints them as text;
`$(TIME)` and `$(DATETIME:%Y%m%d_%H%M%S)` are the spellings. A config's on-connect commands were
rewritten by the v24 migration and still are, and `{datetime}` in a protocol result's
`json_file` name, a placeholder of its own, is unchanged.

## 2026-11-28 — A quoted payload reads every escape termapy writes

The `--ascii` view of a byte dump writes `\a \b \v \f \"` and `\xNN` besides the five escapes a
quoted payload read (`\r \n \t \\ \0`), and the reader replaced them one after another, so a
dump pasted back as a payload sent other bytes: `61 5C 6E 62` came back `61 5C 0A 62`, and a
quote mark could not be written inside quotes at all. The reader now knows everything the writer
writes, from one table in `protocol/core.py` (`TEXT_ESCAPES`), read in one pass; `\xNN` is the
byte itself, and an escape outside the table stays as written (registry `quoted-text-round-trips`).
**Behavior changed:** inside a quoted payload (`/proto.send`, `/proto.crc.calc`, `/traffic.snoop`,
`.pro` files, an expect pattern) `\a \b \v \f \"` and `\xNN` are now the bytes they name, where
they were sent as typed, and `\\n` is a backslash and an `n`.

## 2026-11-28 — One hex dump layout, hexdump -C's

`/mem.dump` and the `/proto` dumps laid bytes out two ways: memory's address, hex and `|ascii|`
with no gap, and protocol's `0000 | ... | ascii` with a gap but bars of its own. Chuck picked the
layout most people already read, `hexdump -C`'s: a gap after the eighth byte and `|ascii|` after
two spaces. Each tool keeps its address spelled as termapy spells one, `0x`-prefixed to its width
(`0x00001000` for a 32-bit part, `0x0000` for a payload's offset), so it can be typed back. One
writer, `memory.format_row`, behind both (registry `hex-dump-one-layout`). **Behavior changed:**
a `/mem.dump` row of more than eight bytes has the gap, and a `/proto` dump reads
`0x0000  01 03 ...  |....|` where it read `0000 | 01 03 ... | ....`.

## 2026-11-29 — -v is the version

`termapy -v` started the TUI at the verbose output level, where the person typing it wanted the
version, as `--version` and `-V` print it. Chuck: it should do the same thing as `--version`. So
`-v`, `-V` and `--version` are one flag, and the verbose output level is `--verbose` alone; `-q`
stays `--quiet`'s short form. This replaces the 2026-11-20 entry's "`-V` for version (`-v` is
verbose everywhere)" and its `-q -v` pair. Inside a session the output levels were already long
only (`--verbose`, or the `.verbose` suffix), so the command line now matches. **Behavior removed:** `-v` as
the verbose output level on the command line; `--verbose` is the way to ask for it, and `-v`
beside `-e` or `--run` is now the usage error a print-and-exit flag gets. **Where:**
`entry._build_parser`, `help/cli.md` "Every flag, by job".

## 2026-11-29 — The active config can be renamed and deleted

`/cfg.rename` and `/cfg.delete` refused the active config, because its folder holds what the
session has open (the session log, the history, a capture, the port's `spy://` log) and Windows
cannot move or delete a folder that holds an open file. The TUI's Rename button worked around it
with a rename of its own (`app._rename_config`: the rename, the launcher, a reload) that the
command did not have, and the Cfg picker closed on Rename and Delete where the Run and Proto
pickers act in place. Chuck: unify them; rename and delete keep the dialog open, rename works,
and delete works with confirmation and goes to a default state. The session leaves the config
first, `TerminalHost.unload_config`, to the start termapy already has when it finds no config
(default settings, no config loaded; the TUI's screen rebuilt by its own switch), so nothing of
it is open in the folder. A delete leaves the session there, and in the TUI the picker is still
open to load another; a rename loads the config under its new name; a failure loads it as it
was. A rename asks about unsaved settings first, as a load does; a delete does not, since the
settings go with the file. One path in every frontend: the buttons dispatch the commands, and the
TUI's own rename is gone (registry `config-deleted-once`). **Behavior changed:** `/cfg.rename` and
`/cfg.delete` act on the active config in the CLI as in the TUI, where they said `Cannot rename
the active config` and `Cannot delete the active config`; the Cfg picker stays open on Rename and
Delete, and its title-row path is the highlighted config's folder rather than the config root.
**Where:** `TerminalHost.unload_config`, `builtins/commands/cfg.py`, `pickers.config_action`,
`dialogs/config_picker.py`.

## 2026-11-30 — A command line runs one mode, and takes only that mode's options

A sandboxed fuzz of the command line (1541 cases, 0 tracebacks) found one class of
defect: an option accepted and never read, exit 0. `--version --serve DEMO` printed the
version, `--mcp rig -e /app.ver` started an MCP server, `rig --run ""` started the TUI,
`--check loop://` made a quick config, and `--term-width 0` printed no table. The cause was
the design, not the cases: one flat parser that accepted every option beside every other,
and a dispatch chain in which the first match won, with seven hand-written conflict checks
added one finding at a time (E18's covered only `-e` and `--run`). Chuck: "there will be more
code bolting on fixes to an old design that ignored this rather than just designing code that
handles this better ... each cli has a command and parameters and ONLY those params are
allowed." Two designs were weighed: subcommands (`termapy ports`, `termapy serve`), which
argparse enforces and which give each command its own `--help`, and one table over the flags
as they are. Chuck kept the flags: nothing that works today breaks, `termapy --mcp` in every
agent's registration among them. Now `cli_modes.MODES` is the table: each mode names the
option that chooses it, the options it reads (from a read of every `args.<dest>`, so strict
by construction), the ones it implies, and whether its positional may name a config, or a
config or a port; `choose_mode` reads the parsed line against it before anything runs, and
the refusal's words come from the table (`--listen needs --serve`, `--stop takes no --json`,
`use --version or --serve, not both`: Chuck found the first wording, "each choose what termapy
runs; give one", unclear, and picked this one). A usage error is its one line and `(termapy
--help lists every flag)`, never argparse's usage block, eight lines that buried it. An option counts when it is
given, never by its truthiness, and a value that names something is never empty. A test walks
every mode against every option, and an ast guard keeps `entry` from refusing a combination by
hand again (registry `cli-modes-one-table`). **Behavior changed:** an option the mode does not
read is refused where it was ignored: `--demo` beside a config, `--vt100` beside `-e`,
`--check --demo`, `--mcp --demo`, `--run --json`, `--json` on a session, `--strict` without
`--validate-profile`, `--mcp-verbose` without `--mcp`, the settings flags beside a flag that
only prints (but `--no-color` with `--ports` and `--usb`, and the output levels with `--watch
sessions`), and two print flags at once. `--stop --json` is refused; `--alive --json` is the
JSON list. `--check` takes a config only, and makes no quick config for a port; `--new` and
`--board` no longer go with it, so a config they make is checked in its own run. `--run ""`,
`--cfg-dir ""`, `--stop ""` and `--term-width 0` are usage errors. **Where:** `cli_modes.py`,
`entry._main` (`_prepare_config`, `_run_mode`, `_run_session`), `tests/test_cli_modes.py`.

## 2026-11-30 — A mode's runner is given its record, never the parsed namespace

The table of modes refused a combination at the door, but past the door every runner still
took the whole `argparse.Namespace` and could read any option: about ninety reads in six
modules, so a row could drift from what its code read and no test would say. Chuck: "We are
currently allowing code to reach back into the args objects, ideally they would be passed a
context that only has what they asked for, not unlike the context in the app." Two shapes were
weighed: a namespace that exposes only the mode's options and raises on the rest, and a typed
record per mode. Chuck chose the record. Each row of `cli_modes.MODES` now names a `NamedTuple`
(`PortsArgs`, `ServeArgs`, `ExecArgs`) whose fields are the options its runner reads, under
their dest names; the row's options are those fields plus what `entry` settles before the
runner runs (`--cfg-dir`, `--new`, `--board`, and `--stop`'s answer). `entry._run_mode` builds
the record and picks the runner by the record's class, so ty checks that each runner is given
exactly its type and reads nothing else. A session's frontends take turns on one
`SessionArgs`; the TUI and the passthrough are given narrower views (`TuiArgs`, `Vt100Args`),
and a frontend hands the session on by returning a `Switch(to, config, vt100_demo)`, where it
once wrote `args.config` and the smuggled `args._vt100_demo` and `args._vt100_return_to` onto
the namespace. Only the edge takes the namespace: the parser's own action, `entry`,
`cli_modes`, and `cli_flags.answer_startup_failure`, which answers before any mode exists; a
test fails for any other function that takes one (registry `cli-modes-one-table`). Making the
switch found one type the records made honest: `--serve`'s entries are a tuple, so
`port_server.parse_entries` takes any sequence. **Where:** `cli_modes.py` (the records,
`Switch`), `entry._run_mode` and `_run_session`, the runners in `cli_flags.py`, `cli.py`,
`app.py`, `vt100.py` and `mcp/server.py`.

## 2026-12-01 — termapy runs free-threaded, and the suite fails when the GIL turns on

Chuck intends termapy's default install to run only on the free-threaded builds of 3.14 and
3.15, and wants a hard failure when new code turns the GIL back on. A free-threaded build
starts with the GIL off and turns it on, for the rest of the process, when it imports a C
extension that has not declared it can run without one; the only sign is one
`RuntimeWarning` on stderr, easy to miss when the TUI owns the screen and when the import is
one of termapy's function-local ones, made mid-session. The suite now holds it (registry
`gil-stays-off`) in two layers, from `tests/gil_guard.py`. The warning is an error, through
pytest's own `filterwarnings` (added in `pytest_configure`; a filter set from `conftest`
directly is undone when the context pytest imports it in closes), so the import fails where it
happens and names the module. And an autouse fixture fails the first test after which the GIL
is on, in each process: the layer that holds, because a refused import has already turned the
GIL on, so a refusal swallowed on a thread or under a silenced warning is still caught. The
probe is CPython's own `_testmultiphase_null_slots`, a module with no slots, loaded in a child
process. CI runs the suite on 3.14t and 3.15t on Linux with every extra; on Windows the `mcp`
extra needs pywin32, which has no free-threaded build, so a Windows `t` job waits, and tox is
unchanged for the same reason. The fix is upstream: python-sdk issue #2233 (open, `needs
decision`, as of 2026-12-01), where replacing pywin32 with `ctypes` would keep the server's
`SetStdHandle` rebind (python-sdk #3117), which a soft import would silently skip. On a build
with a GIL the guard is inert and the pytest header says so. Not covered: a child process a
test starts. **Where:** `tests/gil_guard.py`, `tests/conftest.py` (`pytest_configure`,
`_gil_stays_off`, `pytest_report_header`), `tests/test_free_threading.py`,
`.github/workflows/tests.yml`.

## 2026-12-01 — The engine's registry is published whole, and its entries are frozen

The free-threading review found the one shared structure edited in place while other threads
read it. `/cfg.load` runs on a worker and rebuilt `ReplEngine._plugins` in place: it deleted
every folder plugin, then added each layer's back one by one, and `register_hook` cleared and
appended to a parent's `children` list. The main thread reads that dict without the dispatch
guard (completion, the commands popup, link hovers, the config editor's key users), so it could see a
switch half done or fail with "dictionary changed size during iteration". It was filtered in
place on purpose, because `InternalHandle.plugins`, `.directives` and `.converters` held
references to the containers themselves. A probe on the GIL build saw a half-done switch
(no folder plugins, or one of a pair) on three runs of three. Now the registrations are one
frozen value, `plugins.registry.Registry`: a change is a `RegistryDraft`, built by the one
thread making it under the engine's lock and published with a single assignment, and
`resolve_plugins` builds the whole switch, the drop and every layer, as one draft. Readers take
no lock and see the registry before the switch or after it. `PluginInfo` is frozen, its
containers stored read-only (a tuple, a `MappingProxyType`), so a parent gains a child as a new
entry; the loader passes a subcommand's name down instead of writing it onto the plugin's own
`Command`. The handle keeps its fields as live read-only views (`LiveMapping`, `LiveSequence`)
that read the registry of the moment, so the plugin API is unchanged, and the four readers
outside the engine use `ReplEngine.commands` rather than the private dict. Registry
`registry-published-whole`. **Where:** `plugins/registry.py`, `ReplEngine.registry`,
`_editing_registry`, `resolve_plugins`, `register_hook`, `PluginInfo.__post_init__`,
`plugins/loader._flatten_command`.

The names that changed, old to new (a "view" reads the registry of the moment; `registry.*` is
one snapshot):

- `ReplEngine._plugins` (a dict edited in place) to `ReplEngine.commands` (view) and
  `ReplEngine.registry.commands`
- `._directives` to `.directives` (view) and `.registry.directives`
- `._converters` and the `converters` property (a list) to `.converters` (view) and
  `.registry.converters`
- `._lifecycle_hooks` to `.registry.lifecycle_hooks`; `._transform_infos` to
  `.registry.transforms`; `._repl_transforms` and `._serial_transforms` to
  `.registry.repl_transforms()` and `.registry.serial_transforms()`
- `_drop_external()` to `RegistryDraft.keep_sources(_EXTERNAL_KEEP)`; `_install_layer(result,
  source, folder)` to `_install_layer(draft, result, source, folder)`; the body of
  `resolve_plugins` after the drop to `_load_folders(draft)`
- `loader._flatten_command(node, prefix, source, ...)` to `_flatten_command(node, name, prefix,
  source, ...)`
- `PluginInfo.children`, `.params` (lists) to tuples; `.flags`, `.cfg` (dicts) to
  `MappingProxyType`
- `InternalHandle.plugins`, `.directives`, `.converters`: the engine's containers to its views,
  typed `Mapping` and `Sequence`

## 2026-12-01 — A help group names a purpose; an undeclared command is a terminal command

Chuck, reading `/help`: the groups were "advanced, devices, plugins, protocol", with a
terminal group that was the default view, and "it feels odd, as if some commands don't live in
a real group". `Command.group` was doing three jobs. `protocol` and `devices` named what their
commands are for, as registry `help-group-declared` says a group does; `advanced` named a level
(not everyday), over `/app`, `/credits`, `/edit`, `/env`, `/mcp`, `/os`, `/plugin`, `/seq`,
`/show`, `/var`, `/confirm` and `/expect`; and `plugins`, `GROUP_DEFAULT`, held whatever
declared nothing, named for where a command came from, which the rule itself rules out. On top
of those, `/confirm` and `/expect` showed in a "Script Commands" section of their own, picked
by a capability rather than their group, and `terminal` was the page's frame, never shown as a
group. Now a group names a purpose: `advanced` became `scripting` (`/var`, `/env`, `/seq`,
`/expect`, `/confirm`), `files` (`/edit`, `/show`, `/plugin`) and `system` (`/app`,
`/credits`, `/mcp`, `/os`); the script-only commands sit in `scripting` and the separate
section is gone; the terminal heading names `/help.group terminal`, as every folded row names
its command. Prominence keeps its one rule (2026-11-19): `terminal` in full, every other group
one row. `GROUP_DEFAULT` is `terminal`: a person who drops a plugin into their own folder wants
it at hand, and a plugin that wants folding declares a group. Every built-in declares its group,
and the guard now reads the `COMMAND` declarations (an `ast` walk over `builtins/commands/`),
since an undeclared command and one that declared `terminal` look alike once loaded. The demo
config's plugins (`/crcsend`, `/probe`, `/temp_plot`, `/traffic`) declare none, so they now
show with the terminal commands. **Where:** `plugins/command.py` (`GROUPS`, `GROUP_DEFAULT`),
the twelve built-ins' `group=`, `builtins/commands/help.py` (the landscape),
`tests/test_architecture.py` (`test_every_built_in_root_declares_a_group`).

## 2026-12-01 — A config is a .cfg file carrying termapy_cfg_ver, checked before anything writes

Chuck: "cfg files should ONLY be allowed to be .cfg files, never .json", and "the .cfg
extension is a small safety that gives us hope that the file is valid". The listing, the picker
and MCP already took only `<name>/<name>.cfg`, but a config named by path was any existing file,
and `load_config` checked only that it was a JSON object before it prepared the folder,
migrated (a missing `config_version` read as version 0), backfilled every default and wrote the
file back; `validate_config`, which runs last, only warns. A probe: `termapy package.json -e
/app.ver` exited 0 and turned an 87-byte `package.json` into a 3103-byte termapy config with a
`.gitignore` beside it (fuzz 2026-11-30, finding 5). Now `config.read_config_file`, the one
reader every load, listing, check, editor and write-back goes through, refuses anything that is
not a `.cfg` file holding a JSON object with an integer version, with the reason, before any
caller changes anything (registry `cfg-identity-before-write`). Identity is one marker, not a
minimum set of keys: every other key has a default, the set moves with each version, and a
count is a guess, while extra keys stay what they were (kept on a save, warned about when
unknown). The marker is renamed `termapy_cfg_ver`, a name no other program's file carries
(Chuck: "That has zero chance of collision"), by the v43 to v44 migration; `config_version` is
read only as that migration's input. What an older termapy does with a renamed config was
weighed and set aside: "we are still in the user base of 1 phase". The `<name>/<name>.cfg`
shape is not checked at load: 101 test files load configs from loose paths, so it waits on its
own decision. **Where:** `migration.VERSION_KEY`, `migration.config_version`,
`_migrate_v43_to_v44`, `config.read_config_file`, `defaults.CFG_KEYS`.

## 2026-12-02 — The HTML help is served by a process of its own

Help and `/help.open` served the built help from a thread inside termapy (since 2026-04-05,
8257d04a, because Zensical's search does not run from `file://`). Chuck found the two costs: a
help tab stopped working when termapy exited, and its links stalled until the browser
restarted. The stall was the server answering one connection at a time while Chrome and Edge
open spare connections that send nothing until a click. Asked whether the help needs a process
of its own: yes. Opening the files instead, with Zensical's offline build and its bundled
`iframe-worker` shim for search, was built and dropped: Ubuntu's default Firefox and Chromium
are snaps that cannot read files under a top-level hidden home folder (`~/.local`, where
`uv tool` and `pipx` install termapy) or outside home, and a `127.0.0.1` server works in every
browser. So `help_server` is a process started by `port_server.start_detached` in the help
folder it serves; any termapy reuses a live one whose breadcrumb's `cwd` is its own help
folder. It answers each connection on its own thread, leaves a `help` breadcrumb (`/app.alive`,
`/app.stop help`) and stops by itself after an hour with no request, so one left behind costs
nothing for long; Help starts another on demand (registry `help-server-outlives-session`).
**Where:** `help_server.ensure`, `help_server.serve`, `TerminalHost._hook_help_open`,
`breadcrumbs.SESSION_KINDS`.

## 2026-12-04 — Command history keeps 200 lines a person entered, the same way in every frontend

Chuck asked whether history depth should be a config key: no, nobody tunes it twice. The TUI
kept 30 lines without repeats and left pastes out, while the CLI, on the same file, kept every
line with its repeats and pastes, until a TUI exit cut the file to 30. Now both read and write
through `history_nav` (registry `history-one-mechanism`). The depth was measured, not
borrowed: in Chuck's session logs, for each command entered again, the number of different
commands entered since its last use. On the bench device's config (40 days, 299 repeats) a
depth of 30 had already lost 16% of them, 100 lost 9%, 200 lost 1% and 500 none more; the demo
config agreed. Chuck preferred 100 and asked for the reasoning, and took 200 once pastes went
in. Pastes go in because he types when exploring a device and pastes when working with an
LLM, and both are his input; the CLI could never tell them apart anyway. What termapy runs for
him, the on-connect commands, a script or a button, stays out. Each line is written as it is
entered, the file read first, so two sessions on one config add to it and a crash loses
nothing; nothing is saved at exit any more. **Where:** `history_nav.HISTORY_LIMIT`,
`history_nav.record_history`, `cli_prompt.PlainFileHistory`, `app._record_history`.

## 2026-12-04 — `docs/rules.md` states each rule in full; CLAUDE.md is its index

This reverses 2026-10-13, "CLAUDE.md stays the engineering rulebook". That
entry's own principle, each fact stated in full once, had stopped holding:
most rules were stated in a CLAUDE.md bullet, a `rules.md` row and often a
decision too, and in 100 of the 119 rules CLAUDE.md cited, its bullet was the
longer copy. The copies had drifted (`plugin-never-clears-stop` was stated
three ways, and only the guard's allowlist was enforced), and every session
loaded the 90 KB second copy. Chuck chose the registry as the one home:
CLAUDE.md keeps one line and its id per enforced rule, the conventions no test
checks in full, and what a session needs every time (the commit gate, git,
the project map). What CLAUDE.md alone said moved to the rows; its release
policy to `scripts/README.md`, its testing detail to `tests/README.md`, its
editor settings to CONTRIBUTING.md. A rule is found by topic in the CLAUDE.md
index or "Rules by topic" in `rules.md`, or from a failing guard, which names
its fix. **Where:** CLAUDE.md, `docs/rules.md`, `scripts/README.md`,
`tests/README.md`, CONTRIBUTING.md, `docs/review/2026-12-04-structure-review.md`.

## 2026-12-04 — The traceability matrix is retired

`docs/traceability-matrix.md` (98 KB, generated) changed in 28% of the commits since
2026-11-01, and nothing read it: everything in it but its first table was
`uv run pytest --rule <id> --co -q`, and that table, the ids no test pins, held four: two
assumptions, which no test pins by kind (`commands-off-main`, `error-message-style`), and two
spec sections (`param-help-noduplicate`, `param-parse-order`). The structure review proposed
retiring it and Chuck agreed. What made the markers worth having stays: collection refuses
an id no source holds, `--rule` selects by id, and the registry guard checks a row's tests
carry its marker. Gone: `scripts/sync_traceability.py`, the matrix, its freshness test and
probe, the registry row `traceability-matrix-generated`, and the marker index's per-module
counts, which only the matrix read. **Behavior removed:** the generated listing of every
test by id, and of the ids no test pins. **Where:** `tests/traceability.py`,
`tests/test_traceability.py`, `docs/traceability.md`, `docs/rules.md`, CLAUDE.md,
`scripts/README.md`, `tests/README.md`.

## 2026-12-05 — A capability names one reason, and the MCP row is the MCP policy

Decision 2026-11-03 rested the MCP limits on one capability: "`interactive` already means a
person at a terminal." It came to mean four things: a person reading a screen (`/cls`,
`/grep`), a person typing (`/run.last`), the MCP limits (`/os`, every rename and delete), and
reasons nobody wrote down (`/seq`, `/credits`). With one capability behind every limit, none
could be relaxed alone, and four checks went around the table: the write guards and `/cfg`'s
on-connect keys tested `interactive` in code, `/env` read a process flag, and `/os` checked
its environment variable in its handler, so `/help` listed `/os` as available when it was
off. Chuck: "I'm worried that having a bunch of rules for what can happen in MCP. I can see
arguments for allowing most features with the exception of directly manipulating the tui
interface." He named the fix: frontends provide the capabilities plugins require, so
compatibility is worked out from the declarations, not repeated logic.

Each capability now has one reason. `interactive` keeps one: a person at the screen. Each
MCP limit is its own: `manage_files` (rename, delete, or replace a file outside the config's
folder), `code_folder_writes`, `on_connect_commands`, `ui_settings` and `os_shell`, which the
TUI and CLI rows grant and the MCP row withholds, with `env_access` beside them, which MCP
has only with `TERMAPY_MCP_ENV_ENABLED`. A command or config key declares what it needs, the
dispatch gate, `/help` and the MCP catalog read the one row, and relaxing a limit is one cell
of it, decided in an entry like this one (registry `mcp-row-is-the-policy`). `os_shell` is
`TERMAPY_OS_CMD_ENABLED` in the TUI and CLI rows, so with the variable off `/help` says no
frontend has it.

Config keys declare `needs` the way commands do (registry `cfg-key-needs-declared`):
`CfgKey.runs_unasked` became a need for `on_connect_commands`, and `/cfg` checks every key
the same way. The names are strings, so reading the schema loads no command system. The
keys only the TUI reads need `ui_settings`, which settles the question parked on
2026-12-04 (`feat/cfg-set-json` had let MCP set `custom_buttons`): an MCP client does not
change the TUI a person will see. Chuck chose the nine read only by `app.py` or
`title_bar.py`; the CLI's `cli_prompt` and `cli_completion`, `vt100_hint` and `default_ui`
stay settable.

Why each is withheld, in Chuck's words the next day: "I need this tool to be useful and
safe. Useful means it can access the device via MCP. We have a system in place for that with
the profile. We limit the use of the OS command because we should... an agent can run os
commands if the user has enabled bash or equivalent." Under MCP termapy supplies the device:
ports, profiles with their safety tiers, captures, protocol tests, memory. The host belongs
to the agent's own tools, which the MCP client's permission system governs action by action,
so withholding `os_shell`, `manage_files`, `code_folder_writes` and `env_access` costs a
user nothing: one who wants the agent to have a shell or to manage files grants it through
the client, and termapy is not a second route around that permission. `on_connect_commands`
and `ui_settings` are withheld for the other reason: they act later, in a person's own
session, where no client permission reaches. Elicitation, when it is built, is for a
destructive device command, not for reopening a host action.

What 2026-11-03 decided still holds. No flag gives MCP any limit, and the test that MCP
never gains `interactive` became a test of the row, which lists every capability MCP
withholds, so a change fails until the list moves with it. `manage_files` stays off under
MCP (Chuck: keep it off). The commands whose `interactive` may have no reason (`/credits`,
`/seq`, `/demo`, `/xfer.*`, and `/log.start` and `/log.stop`, "over MCP the log is never
stopped") stay as they are, each a one-line change later. A `--web` session served to the
network still copies the TUI row's limits; that is its own decision. These are still limits
on termapy's own commands, not containment.

**Behavior removed:** `network_egress`, which no command read (the port policy reads
`TERMAPY_MCP_NET_EGRESS` where a port opens), leaves `/help capability`; `/os` with the
variable off answers with the gate's refusal, naming the variable, instead of its own
message. **Where:** `plugins/capabilities.py`, `defaults.py` (`CfgKey.needs`),
`builtins/commands/cfg.py`, `env.py`, `os_cmd.py`, `log.py`, `plugins/handles/fs.py`,
`builtins/commands/help.py` (a capability page lists the keys needing it), `env_flags.py`,
`help/mcp-server.md`, `docs/rules.md`, CLAUDE.md,
`docs/review/2026-12-05-capabilities-by-reason.md`.

## 2026-12-07 — A launch-time list takes capabilities away; changing files and the device are capabilities

Call 4 of the 2026-12-05 review asked whether a `--web` session served to the network should
lose what MCP loses. Chuck: "The purpose of the web interface is to be able to work remotely so
having access isn't a bug." A remote viewer is normally the operator, and a capability row
cannot tell the operator from a stranger, so the WEB row keeps the TUI's capabilities; who can
reach the port is the network's job (an SSH tunnel to a `localhost` server is treated as local).
He added: "I can also see it being a way to interact with the system, not change it. Typically
we handle this with env variables used at the time of launch on the web server."

**One variable, a list of names.** `TERMAPY_WITHHOLD` names capabilities, separated by commas
or spaces, and every row loses them (`capabilities.withhold`). Chuck chose it over a variable
per feature: since the 2026-12-05 split each limit is one cell, so a list of cell names gives
any granularity, and a capability added later can be listed with no new variable. It applies
to every frontend: a `--web` server's TUIs inherit it, and it can narrow a kiosk TUI or an MCP
server. It only takes away. Granting stays what it was, one flag per capability with a dated
decision; taking away cannot open a hole, so it needs none. A name that is not a row's to lose
(session state, an attainable field, a typo) refuses the start, because a typo would leave the
capability granted while the operator believes it gone. A refusal says `withheld by
TERMAPY_WITHHOLD`, and the web banner lists what is withheld, since it compares two rows that
both lost it (registry `withhold-only-narrows`).

**`edit_files`: writing what a person authors.** "Interact, not change" had no capability:
today's covered renames and deletes, code folders, on-connect commands, the TUI keys, the
shell and the environment, never an ordinary edit inside the config's folder. The line was
already in `FOLDERS`: `generated` marks termapy's output (`ss/`, `cap/`, `prof/`), and every
other folder holds what a person writes. `edit_files` covers a config, those folders, and
termapy's own settings; every command that writes one declares it, `ctx.fs.guard_file_write`
checks a write whose path is an argument (`/proto.crc.<lang> file=`, a redirect into `run/`),
and output needs nothing. The TUI's editors wrote their files directly, never asking a
capability, which never mattered under MCP, which has none; now every editor opens through
`app.may_edit`, the pickers grey out Edit and New, Rename and Delete follow `manage_files`, and
a leave or a load asks about unsaved settings only when they could be saved
(`TerminalHost.changes_to_keep`) (registry `authored-writes-need-edit-files`).

**`device_writes`: changing the device.** Chuck: "make the firmware board update and mem.write
part of it." `/firmware.copy` and `/board.update` turned out to write files only ("termapy
never writes to the board itself"), so they are `edit_files`. What changes the device is the
`/mem` writes, `/xfer.*.send`, and device text the active profile marks `destructive` (or with
a tier this build does not know, as the MCP confirmation already treats it), which is refused
before it reaches the wire in every frontend. Chuck chose to include both of the latter. Device
text the profile does not know passes: termapy cannot tell what it does (registry
`device-writes-declared`).

Every row grants both, so nothing changes without the variable; MCP keeps writing inside the
config's folder and `/mem.write` with `confirm=true` as before. Both registry rows are
assumptions for new commands: a test pins today's commands, the write guard and the profile
check. **Where:** `env_flags.py` (`WITHHELD`, `withhold_error`), `plugins/capabilities.py`,
`plugins/handles/fs.py`, `repl.py` (`_refuse_device_change`), `terminal_host.py`, `app.py`,
`pickers.py`, `dialogs/file_picker.py`, `dialogs/config_picker.py`, the declaring commands,
`help/environment.md`, `help/mcp-server.md`, README.md, `docs/rules.md`, CLAUDE.md.

## 2026-12-08 — PNG screenshots are the SVG drawn by resvg, in a shipped Fira Code

`/ss.png` takes the SVG `/ss.svg` saves and draws it with `resvg-py` (Rust, no Python
dependencies, 2.6 MB installed, wheels for every platform termapy runs on, the free-threaded
builds included). It is the `png` extra, in `[all]`, not a runtime dependency: Chuck worries
that a long dependency list puts people off a project, so `/ss.png` without it fails with an
install hint (`PNG_EXTRA_MISSING`) and nothing else changes. The SVG holds text, not pixels: it names Fira Code and leaves the drawing to
whatever shows it. On a machine without Fira Code the PNG came out in Courier New, thin and
hard to read in the dim colors, so termapy ships Fira Code 6.2's Regular and Bold faces (SIL
OFL, about 600 KB) in `src/termapy/fonts/` and resvg also draws the title, whose `arial` it does
not match, in them. Chuck: "Consistent look is a plus." **Why not the others:** Pillow would
mean drawing the screen ourselves; cairosvg needs the Cairo library installed on the system;
a headless browser is a 150 MB download; JPG blurs text. `/ss.png` is one handler in every
frontend, reaching the screen through `ctx.ui.export_screenshot`, not a third stub the TUI
replaces. **Where:** `builtins/commands/ss.py` (`svg_to_png`), `plugins/handles/ui.py`,
`credits_data.py`, `help/acknowledgments.md`.

## 2026-12-09 — `/port` takes no name; `/port.connect <name>` opens a port by name

`/port COM4` set the session's port, closed the open one and opened the new one: the job
`/port.connect COM4` does, without its care. It did not stop a running capture, left the session
naming a port that never opened, and answered success when the open failed (review 2026-11-04,
P9); its own docstring said it did not connect. Chuck: "isn't really a great idea since there is
a command for that". Now `/port` has no handler of its own: bare, it opens the Port picker in the
TUI and runs `/port.list` elsewhere, as before; a word after it is a subcommand (the loader's
family handler), so `/port COM4` fails with `/port takes no argument; COM4 is not a subcommand`
and the list, which names `connect`, and `/port connect COM4` is `/port.connect COM4`. Chuck
asked why a port name was called a subcommand, so every family root now words it that way: the
family takes no argument, and the word is not one of its subcommands. No hint written for the old form:
one user, no shims. **Behavior removed:** `/port <name>`; `ctx.serial.update_port`, which only
it called (a plugin dispatches `port.connect` instead); the CLI and MCP `Port changed to X
(session)` line, which the 2026-11-14 entry kept. The TUI's port picker is unchanged: a pick
switches through `title_bar.update_port`, which in a quick session opens that port's own
config (registry `quick-config-port-is-name`). **Where:** `builtins/commands/port.py`,
`plugins/handles/serial.py`, `terminal_host.py`; `tests/test_port_commands.py`.

## 2026-12-09 — With no config loaded, a named port opens its quick config, MCP included

`/port.connect PORT [SETTING ...]` with no config loaded, and a port picked in the TUI's title
bar then (which dispatches it), opens the port's quick config as `termapy PORT` does: made at
first use, the settings written into it, loaded with the port closed, then opened by the
command, so `timeout=` and the one failure line are unchanged. Chuck: "yes we should open the
quick-port". A name no port answers to and no quick config holds makes no config
(`config.quick_port`, the test `termapy PORT` already used). **MCP included** (Chuck: "Every
frontend"): MCP holds `edit_files`, and keeping it out would take a new capability, since a limit
is never read from `interactive`; the gate is `edit_files`, so a session without it connects
with no config, as before. An agent's `/port.connect COM8` on a server with no config now makes
and loads `quick-COM8`. **Where:** `TerminalHost.open_quick_config`,
`builtins/commands/port.py`, `title_bar.update_port`; registry `quick-config-port-is-name`;
`tests/test_quick_open.py`.

## 2026-12-09 — A quick config is named as it is saved

Chuck asked that a quick config offer a name when it is saved, rather than stay named for its
port. `/cfg.save <name>` saves the session's settings, then renames the config
through `/cfg.rename`'s own steps (unload, move, load under the new name), so the port's
settings, history and log stay together under a real name; the next `termapy PORT` makes a fresh
quick config. In a quick session the TUI's unsaved-settings question shows a name field
("Save as:") prefilled with the config's name: kept, Save is the plain save; changed, Save runs `/cfg.save
<name>` and the leave goes on only once it succeeds. The CLI's question names the command. Only a
quick config is named this way: on a project config a name would read as a Save As (a copy), so it
is refused, pointing at `/cfg.rename`. Naming needs `manage_files`, which MCP withholds.
Rejected: `/cfg.save <name>` alone, and a separate "name this config" link. A new name at Exit
loads the renamed config before leaving, so its port opens briefly: the rename is the one way a
config is renamed. A rename, named save or `/cfg.rename`, also gives a config titled with its old
name the new one (`config._title_follows_name`), or the title bar would still say `quick-COM7`; a
title the user set is kept. **Where:** `builtins/commands/cfg.py` (`_handler_save`, `_rename`),
`dialogs/session_changes.py`, `app.py` (`_unsaved_question`, `_save_named_then`), `cli.py`
`_may_leave`; registry `cfg-save-one-way`; `tests/test_session_changes.py`.

## 2026-12-09 — crcglot's floor rises between releases when termapy calls a newer API

`/proto.crc.info` shows which engine computes CRCs, crcglot's own `backend()` (`c`, or
`python` where its compiled extension did not load, possible since crcglot 0.33.3 installs
without a compiler). `backend()` arrived in crcglot 0.33.0 and termapy's floor was 0.32.1,
so an install inside the floor would crash the page. Chuck raised the floor on the feature
branch rather than wait for the release, first to 0.33.0, then, once crcglot 0.33.4 was
out, to 0.33.4 with the lock moving crcglot alone (`uv lock --upgrade-package crcglot`, 0.33.1
to 0.33.4): an exception to the release-time lock rule, for a dependency of his own whose
release this branch's feature is about. 0.33.3 is the one that installs without a
compiler; 0.33.4 only reformats crcglot's source. The
engine is not shown per algorithm: CRC-32 and JAMCRC run through zlib on either engine, and
saying so would write crcglot's routing into termapy (library boundary). **Where:**
`pyproject.toml`, `uv.lock`, `builtins/commands/proto.py` (`_handler_crc_info`);
`tests/test_proto_crc_info.py`, `tests/test_crcglot_abi.py`.

## 2026-12-10 — termapy 0.85.0 takes crcglot 0.34.0 before its release

crcglot 0.34.0 came out while termapy's 0.85.0 release was being prepared,
so Chuck took it on a chore branch first: the floor rises to 0.34.0 and the
lock moves crcglot alone (`uv lock --upgrade-package crcglot`, 0.33.4 to
0.34.0), the same exception to the release-time lock rule as 2026-12-09.
Four changes reach termapy. A generator raises `UnknownAlgorithmError` for an
unknown name instead of returning `None`, and refuses an explicit variant the
CRC's width cannot have (`/proto.crc.c crc5-usb --table`) where it used to
emit bitwise code under the name asked for; the codegen commands catch both
and fail the line, the first with termapy's `Unknown algorithm:` and its
suggestions, the second with crcglot's reason. A custom CRC's entry is now
built by `crcglot.custom_algorithm()`, which checks each value against the
width and writes the description, so termapy no longer spells a parameter
list that crcglot's header already states (library boundary).
`/proto.crc.reverse` reads both byte orders, crcglot's new default, since it
passes none. **Where:** `pyproject.toml`, `uv.lock`,
`builtins/commands/proto.py` (`_crc_codegen`);
`tests/test_proto_crc_errors.py`, `tests/test_proto_crc_custom.py`.

## 2026-12-11 — A port fact has one name and one type in every document

`termapy --info --json` handed an agent display text: `"max_baud": "2,000,000 baud"`,
`"in_use": "no"`, `"interface_number": "0"`, `"usb_speed": "USB Full-Speed (1 ms min
latency)"`, because every `ChipFacts` field was a string spelled where it was gathered.
`--ports --json` already typed the same facts under other names (`serial_number` where
`--info` said `serial`, `chip` for `model`, `speed` for `usb_speed`), and `manufacturer` was
the raw descriptor string in one and its short alias in the other. Chuck's decisions: the
facts are typed where they are gathered (`max_baud_rate` an int, `in_use` a bool with the holder
in `in_use_by`, `interface_number` an int, `None` for the old `"n/a"`, `"unknown"` and `"not
a USB device"` words); `--info`'s record is `--ports`'s record (`facts_to_json_record`) plus
the facts only a chip page has, so a shared fact has one name, one type and one builder; a
number names its unit (`latency_timer_ms`, `negotiated_mbps`); and the renames reach the
`/port.chip.<field>` commands and the `$(PORT.<FIELD>)` variables without a shim (one user,
no installs to carry). The rate the port runs at and the chip's ceiling are two facts
with paired names: `baud_rate` everywhere for the rate (the `data` of `/port.baud_rate`
and `/port.mode` said `baud`, and `$(CFG.BAUD)` is now `$(CFG.BAUD_RATE)`), and
`max_baud_rate` for the chip's datasheet limit (was `max_baud`), printed `up to 3,000,000
baud` so a reply on its own never reads as the rate in use. `port_control.chip_fact_text`
is the one speller of a fact for a person, used by the pages, a field's printed line, its `*` table, and the port
button's tooltip; a variable takes the plain value (`3000000`) through
`scripting.value_text`, since a script passes it on. The rest of the survey (counts answered
as strings, `""` for null, `/ping`'s timeout value, `/port.chip.list`'s `model` and `"full"`)
and a guard over `data` come next, on their own branch. **Where:** `port_control.py`
(`ChipFacts`, `chip_record`, `chip_fact_text`), `port_format.py`, `usb_tree.py`,
`builtins/commands/port.py`, `variables.py`, `title_bar.py`, `cli_flags.py`; `help/cli.md`,
`help/ports.md`, `help/variables.md`.

## 2026-12-11 — The rest of the survey: numbers as numbers, and which nulls

The port-facts branch left a survey of other answers that spelled a number or a switch as
text. Fixed: `/sym.unload`, `/profile.unload` and `/grep` answered an empty count as `"0"`;
`/mem.write` on a named scalar answered `"300"` where `/mem.read` answers `300`;
`/dev.lib`'s register count was `-1` for a file with no register list (now `null`, its
cell `?`); `/port.chip.list` said `model` and `"full"` where a port's facts say `chip` and
`"Full-Speed"` (the speed words are `usb.SPEED_NAMES`, the chip table's), and a part that
is not a UART had `max_baud_rate` `0` (now `null`, as in the port facts); a `/proto.run`
test had its time limit only in `error`'s text (now `timeout_ms` and `timed_out`). Chuck's
decisions: a modem line is its level, `0` or `1`, everywhere, the serial vocabulary
scripts already compare against, so only `/port.info`'s `signals` changed (from
booleans); `""` becomes `null` only in the `--alive` / `/app.alive` session records and
`/cfg.list`, the two the survey named, while the dozen other records the gold run shows
with `""` for nothing (`/sym`'s `alias_of`, `/firmware`'s `guide`, `/mem.write`'s
`before_skipped`, `/cfg.loaded`'s `error`) wait for their own pass; and the guard is
static: `test_a_value_is_not_spelled_at_the_source` now also refuses a quoted number or
switch word as `value=`. A guard that walked every gold command's JSON was weighed and
dropped: a recorder over the gold run showed the remaining number- and bool-shaped strings
are text by nature (variable contents, `*_hex` bytes, register field names), so it would
start with exemptions. `/ping`'s `""` when every ping times out stays: it is `CmdResult`'s
own "no value", which a `$(X) <-` capture reads as empty, where `None` would capture the
printed timeouts. **Where:** `builtins/commands/` (`sym.py`, `profile.py`, `grep.py`,
`mem.py`, `port.py`, `cfg.py`), `devices/__init__.py`, `symbols/format.py`, `usb/chips.py`,
`port_control.py`, `port_format.py`, `protocol/runner.py`, `breadcrumbs.py`;
`tests/test_architecture.py`.

## 2026-12-11 — With no desktop, a click prints and a button lists

Over SSH, or in a `--web` tab served to the network, termapy has no desktop the user sees
(`gui_apps`), so a viewer or a file manager would open on a screen nobody is looking at.
Until now the Log, SS and Cap buttons, a click on a file in `/cap.list` or `/cfg.info`'s
tree, and a `/log.list` row stayed live there and answered with a refusal, and a capture's
completion line had no link at all. Chuck's decisions: the buttons do the terminal's
version of their job (Log prints the session log's newest lines, `folders.LOG_TAIL_LINES`;
SS and Cap run `/ss.list` and `/cap.list`), rather than greying out; a click on a file
prints it through one rule in `folder_ops.file_click` (the folder's `.dump`, or
`/cfg.file`), and a file with nothing to print it (a screenshot, a root file too big to
print) has no click; the capture's completion line links its file through the same rule.
The buttons now dispatch the commands, as `affordance-dispatches` asks, where SS and Cap
called the file opener themselves. In the same branch `/show`, which prints and never
opened anything, stops declaring `gui_apps`: it reads any path on the machine, so it
declares `filesystem_unconfined` instead, which keeps it out of MCP and a network `--web`
as before, and `/show.cfg` needs only a config. **Where:** `folder_ops.py`, `folders.py`
(`FolderSpec.print_command`, `ROOT_FILE_DESKTOP`, `LOG_TAIL_LINES`), `plugins/views.py`
(an empty click leaves a cell plain), `capture.py`, `app.py` (`_FILE_BUTTONS`),
`builtins/commands/` (`cap.py`, `cfg.py`, `log.py`, `proto.py`, `run.py`, `show.py`); rule
`links-print-without-desktop`.

## 2026-12-11 — A bare form that opens a desktop app has a twin

The first no-desktop branch left two things that still opened a viewer over SSH: the
palette's Show Newest Screenshot and Show Newest Text Capture, and bare `/log`, `/ss` and
`/cap`, so a bare command and its button disagreed exactly where the button had been
fixed. Chuck asked for both. A bare form is a declaration (`bare-declared`), so its
no-desktop form is one too: `Command.bare_without_desktop` names the subcommand and
arguments a bare call runs in place of `bare_sub` where there is no desktop (`/cap` and
`/ss` list, `/log` and `/log.diag` print the newest `LOG_TAIL_LINES` lines), `/help` states
both on the SYNOPSIS line, and the loader refuses a twin that needs a desktop itself or
sits beside a bare form that needs none. The Log, SS and Cap buttons now run the bare
commands, so the button and the command are one declaration and the app's table keeps
only the tooltips. A bare form that tried the opener and fell back on refusal was weighed
and dropped: a declared twin is what `/help` can state and the loader can check. The
palette's Show Newest entries take `folder_ops.newest_click`, the folder's opener run bare:
the newest capture prints (`/cap.dump`), and screenshots, which nothing prints, list newest
first (`/ss.list`). **Where:** `plugins/command.py`, `plugins/loader.py`, `repl.py`,
`builtins/commands/` (`cap.py`, `ss.py`, `log.py`, `help.py`), `folder_ops.py`, `app.py`;
rule `links-print-without-desktop`.

## 2026-12-12 — The plugin context holds what a plugin uses

`PluginContext` and its five handles had grown to 123 public members, and the surface pass
counted who calls each. 27 went, leaving 96. Three had no caller at all: `io.notify`,
`io.status_bar` (and the status bar's timed messages behind it; `/term.traffic` had replaced
the example plugin that used it) and `ui.screenshot` (`/ss.svg` called the app's own save,
and now writes what `export_screenshot` returns). `ctx.plugin_cfg` and `PluginConfig` had
none either, and Chuck chose to delete them: a plugin keeps a JSON file of its own in the
config's folder, and session state in `ctx.ns()`. Eleven were core's alone and took an
underscore or went (`_wants_data`, `_active_flags`, `_bound_params`, `_reset_namespaces`,
`serial._claim` and `_release`, `io._output_level` and `_result_segments`,
`internal._open_picker`; the Record button asks the recorder, and the gate asks
`fs._capture_file`, so `is_recording` and `capture_active` are gone). The rest said a thing
twice: `script_stop()` beside `script_stop_event`; an observer's `remove` beside its `add`,
which now returns the call that removes it; five folder names beside `fs.folder(name)`;
`describe_saved`, a pure function of the config (`config.describe_saved`); and the
capabilities, copied into three handles by a `sync_capabilities()` every host had to
remember, where a handle now asks the context. `guard_file_write` asks `guard_code_folder`
about its file's folder, since every caller but one called both. The members that stay are
each called by a plugin or explained in writing-plugins.md, and a guard keeps it so. Two
that look alike both stay: `internal.effective_capabilities()` is what can run right now (a
port is open, a script runs), `ctx.capabilities` what the session was given.
`guard_code_folder` stays public for a command that has only a folder
(`folder_ops.write_destination`). `converters`, `library_layers` and `reload_devices` looked
unused only because `/dev` and `/sym` reached them through `getattr`; they read them plainly
now. **Where:** `plugins/context.py`, `plugins/handles/`, `repl.py`, `terminal_host.py`,
`app.py`, `cli.py`, `mcp/server.py`, `builtins/commands/`; rule `context-surface-used`.

## 2026-12-12 — The update check: opt out, weekly, one request

termapy asked PyPI for its current version from the first start, with no way to turn it off
and nothing in the docs that said so, and a machine that had never reached PyPI asked at
every start. Chuck: opt out, since nobody would turn it on, and "as benign as possible". The
setting is `update_check` in the app-wide `config.json`, its first one: whether a machine may
reach the internet is a fact about the machine, not about a project's config. A file that
cannot be read counts as off, because someone wrote it and most likely to say no. A new
install asks nothing for a week: it is current, and its user has had no chance to say no.

PyPI has no small address for the current version. Its JSON page is 140 KB, its simple index
48 KB and its release feed 13 KB; the last two list releases and leave it to the reader to
skip a withdrawn one, where `info.version` is PyPI's own answer, so the JSON page stays.
Weighed and dropped: PyPI's `ETag`, which makes an unchanged answer empty, because termapy
would store a value the server chose and send it back, the way a tracking cookie works; a
one-line file on the docs site, which adds a second site to trust and goes stale when a docs
deploy fails; GitHub's latest-release redirect, which sets cookies. **Where:**
`update_check.py`, `app_dirs.py` (`APP_CONFIG_DEFAULTS`), `builtins/commands/app.py`; rules
`update-check-limits`, `web-request-one-home`.

## 2026-12-12 — A JSON answer is JSON, and null is its word for nothing

Chuck asked whether the list layout and the info-page layout both make clean JSON in all
cases. About 900 answers said yes, with three exceptions, fixed together. A float that is NaN
or infinite came out as `NaN` or `Infinity`, Python's words and not JSON's, so a strict reader
refused the whole answer: `/mem.read` and `/mem.dump` of erased flash as `f32` did it, at
`--json` and in the text of an MCP reply. It is now `null`, changed where the answer is built
and not in each command, so a plugin's answer and a device's own reply get it too. `"NaN"` as
text was weighed and dropped: a number that is sometimes a string makes every reader check the
type, and the bytes beside it say which NaN or infinity it was. The MCP reply is now built by
the same `CmdResult.envelope`, so its `value` is `null` for no value, where it said `""`, and
its `elapsed_s` is rounded as the terminal's is.

The records the 2026-12-11 survey left for their own pass now say `null` for a missing fact
(`/sym`, `/dev`, `/cfg.loaded`, `/firmware.lib`, `/help.group`, `/mem`). A blanket `""` to
`null` at the exit was weighed and dropped: an empty variable or environment value is text
that is empty, so only the record's builder knows. The guard walks every list and info page on
the demo device, which the last survey dropped for number-shaped text; for `""` it needs only
two exemptions, the user's own variables. And `/port.chip.<field> *` with no ports is an empty
list, not a sentence. **Where:** `plugins/command.py` (`finite`), `mcp/server.py`,
`symbols/format.py`, `load_report.py`, `memory.py`, `builtins/commands/`; rules
`json-answer-is-json`, `null-for-nothing`.

## 2026-12-12 — A browser showing termapy asks no other site for a font

The README had to say that a browser may load a font from Google (the `--web` page) and from
Cloudflare (an SVG screenshot opened on a computer without Fira Code). Both are gone, and so is
the sentence. Chuck approved six examples before any code was written; they are the tests.

**The web page** loads the Roboto Mono that textual-serve ships and never uses, so it looks
pixel for pixel as it did. `WebServer.handle_index` corrects textual-serve's page as it is
served, which needs no copy of its template and no temporary folder. Only the upright face is
declared: with the italic one too, the terminal painted its first italic lines before that file
had loaded and kept them in Courier. **An SVG screenshot** carries its font, 46 KB for both
faces: every character termapy draws is in it, and Greek, Cyrillic, Chinese and emoji come from
the viewer's fonts. Weighed and dropped: only removing the links, which leaves Courier New on a
machine without Fira Code; carrying the font in the help's figures too, over 1 MB more in the
package for a picture that loads no font in a page.

**Found on the way:** Fira Code draws `->`, `!=` and `>=` as one symbol each, so a screenshot
showed characters the device never sent, `/ss.png` since v0.85.0. resvg ignores the CSS that
turns this off, and it picks an installed Fira Code over the file it is given, so the shipped
font is now Fira Code without those symbols under its own name, Fira Code Plain, built by
`scripts/build_fonts.py` from the official 6.2 release (the SIL license allows both). Without
them the two faces are 247 KB where they were 609. **Where:** `local_fonts.py`, `web_server.py`,
`app.py` (`export_screenshot`), `builtins/commands/ss.py`, `fonts/`, the two figure scripts;
rules `browser-fetches-nothing`, `screenshot-as-shown`, `web-request-one-home`.

## 2026-12-15 — `/assert`: one-line checks, not a general language

A .run script checks what came back with `/assert <name> <op> <value> {msg=<text>}`: a
variable, a dotted path into its JSON (`R.data.cells.1`, positions from 0, as jq and
JavaScript count), one operator of eight and a value. `/assert` fails the line and stops the
script on a miss; `/assert.soft` records the miss and goes on; `/assert.results` reports every
check since the outermost script started and fails when one failed, so `termapy --run` exits 1
either way. **Why:** an agent checking every reply itself is slow and not deterministic, and
pytest is too much for "did the voltage stay under 5". The line stays linear: one comparison,
no `and`, `or`, `not`, arithmetic, branches or loops (Chuck: a programming language, but not a
general purpose one). Organizing tests, fixtures and reports is pytest's, which runs a script
through `termapy --run`. Only a second operator in a value is refused: `and`, `or` and `not` are
text, since device replies hold them (`not ready`) and a shell strips the quotes that would
protect them. Weighed and dropped: a run-wide hard or soft mode, since a line's
meaning would depend on a setting made elsewhere, and `/assert.hard`, a second name for
`/assert`. **Where:** `scripting.py` (`ASSERT_OPS`, `check`, `json_path`, `check_value`),
`builtins/commands/assert_cmd.py`; rule `assert-one-comparison`.

## 2026-12-15 — A soft miss fails its line

`/assert.soft` answered a miss as a success with the value false, so a script whose soft
checks missed exited 0 from `termapy --cli --run` unless it ended in `/assert.results`, and
`-e "/assert.soft ..."` exited 0 too: a CI job or a production station reading the exit code
passed a failing unit. A soft miss now fails its line as a hard one does (`Assert failed: ...`,
value false), and the two differ only in that `/assert` stops the script. **Why:** if anything
fails, it fails (Chuck): a file of checks presumes every line runs, and the checks judge the
values, so the exit code says whether the run held. Weighed and dropped: a `-a` flag making the
exit code follow the checks, which a CI job that forgot it would pass, and keeping the yellow
`FAIL` line beside a failed line, which rule `failure-reported-once` refuses. `-e "/run
file"` still exited 0 whatever its lines did: the next entry. **Where:**
`builtins/commands/assert_cmd.py`.

## 2026-12-15 — `/run` answers for its lines

`/run` answered as the script started, so `-e "/run file"` exited 0 and an agent's `/run`
answered success whatever the lines did; only `--run` counted failed lines, in a wrapper of
its own in `cli.py`. The runner now keeps the count, nested scripts' lines included, and
`ReplEngine.run_script` answers it: `--run` exits 1 on it, and `/run` fails with it
(`checks.run: 2 lines failed`) where it waits for the run, in the CLI, `-e` and MCP. The TUI's
`/run` still answers when the script starts, on a worker; each failed line shows its own
error there. **Why:** the same rule as a soft miss, anything that fails, fails, and an exit
code that depends on how the script was started is one a CI step cannot trust. Every failure
counts, so a line that another termapy's `--stop` or `/app.stop` cuts short now makes `--run`
exit 1 where it exited 0 (Chuck's call): a run stopped before its checks ran did not pass.
Still open: Ctrl+C during `-e "/run file"` exits 0 where `--run` exits 130, since the host
catches it to end the script cleanly and `/run` then answers as it started. **Where:**
`repl.py` (`run_script`), `terminal_host.py` (`_run_script`), `cli.py` (`_run_script_mode`),
`app.py` (`_script_worker`); rule `run-answers-for-its-lines`. The TUI's part changed the next
day: see 2026-12-16.

## 2026-12-15 — A closed port is `Disconnected.`, the title bar's word

The gate's answer for a command that needs an open port was `Not connected.`; it is now
`Disconnected.`, beside the title bar's Connected and `$(PORT.STATE)`'s `connected` /
`disconnected`. **Why:** a state and its opposite get a word each, as true and false do, not a
word and its negation (Chuck). The title bar, the toast when the port drops and the disconnect
line already said `Disconnected`, so the word has one owner, `capabilities.DISCONNECTED`, which
the state answer is built from and they all read. **Where:** `plugins/capabilities.py`; rule
`state-messages-one-owner`. The earlier entries that quote `Not connected.` are history.

## 2026-12-16 — The TUI's `/run` waits for its script, and a line waits its turn

The TUI ran a script on a second worker, so its `/run` answered as the script started:
`/run checks --json` said success true before any line ran. The second worker was left over
from March 2026, when commands ran on the main thread. Now the script runs on the worker that
dispatched `/run`, which holds the dispatch guard to the end, and `/run` answers with the count
as in the CLI, `-e` and MCP. Two things followed. A connect inside a script hands its on-connect
commands to the script, which sends them after the same settling pause and before its next
line: on their own worker they would wait for the guard, and they used to race the script's
next lines to the device. During a script the Stop bar still replaces the bottom bar, prompt
included: waiting for a command is normal (Chuck's call, 2026-12-16, over a second row that
kept the prompt open). A clicked link, or a line typed right after a connect, waits for the
script or the on-connect commands, says so once (`/port.info runs when checks.run finishes.`),
and then runs; one line waits at a time, Enter on another answers Busy, and Escape drops the
waiting line, which stays in the history. **Why:** a command that waits for its script reports
how the script went, in every frontend. **Where:** `app.py`
(`_run_started_script`, `_run_pending_on_connect`, `_wait_turn`); rules
`run-answers-for-its-lines`, `paste-waits-for-on-connect`, `typed-line-waits-its-turn`.

## 2026-12-16 — A run that ended early fails

A run counted only its failed lines, so four ways of ending early passed: a stop that landed
between two lines (Escape while a device line waited for its reply, `/stop`, another termapy's
`--stop`), a script error (`/run.profile` that cannot write its timing file), a Ctrl+C in the
middle of a line, and a nested script that broke. `-e "/run file"` exited 0 for each, and
`--run` for the first and the last. Now `ReplEngine.run_script` answers whether the run
finished as well as its count (`ScriptRun`), and a run that ended early fails:
`checks.run did not finish` when none of its lines failed, else the count as before. A nested
run that ended early with no failed line of its own fails its `/run` line, so each failure
counts once. A Ctrl+C in a script is a stop, as it already was in a wait, so `--run` exits 1
for it wherever it lands, where it exited 130 outside a wait and 1 inside one (Chuck's call
over 130 everywhere, which would have carried an "interrupted" mark from the wait to the exit
code); 130 is left for a Ctrl+C while termapy starts. **Why:** the same rule as the soft miss:
a run whose checks did not all run did not pass. **Where:** `repl.py` (`ScriptRun`,
`run_script`, `_script_run`, `_script_session`), `terminal_host.py`, `cli.py`; rule
`run-answers-for-its-lines`.

## 2026-12-16 — `/run` answers its count as data

`/run --json` carried the outcome only in its `error` text, with `data` null, and a failed
run lost its path (`value` was empty). Now `/run` answers the script's full path as value,
and `{"path", "failed", "finished"}` as data, passed or failed, in every frontend: an agent,
a pytest wrapper or a script reads a typed count instead of parsing a sentence. The counts
of `/assert` stay with `/assert.results --json`: they are that command's, and `/run` is the
runner, which knows no kind of check (Chuck agreed, 2026-12-16). A soft miss fails its line,
so `failed` counts every missed check anyway. The same change fixed a double count: a nested
run reached through dispatch (`$(R) <- /run inner`) failed its line on top of the inner
lines already counted, where a plain `/run inner` line did not, so one bad line counted two
or three times. Both now answer through `ScriptRun.answer`, which fails a nested run only
when it ended early with no failed line of its own. **Where:** `repl.py` (`ScriptRun.answer`,
`_script_run`), `terminal_host.py` (`_run_script`); rule `run-answers-for-its-lines`.

## 2026-12-16 — `$(R.data.x)` reads a field of a JSON variable

A `$(...)` name that is no variable but starts with a variable you set is a path into its JSON:
`$(R.data.baud_rate)` after `$(R) <- /port.baud_rate --json`, `$(L.data.0.name)` for a list's
first item. The field is spelled the way a capture spells a value (`scripting.value_text`):
digits, `on`/`off`, nothing for null, text bare; an object or a list is compact JSON, as the
envelope writes it. A path that leads nowhere stays in the line as typed and warns where it
stopped (`$(R.data.speed): no field speed`), as an unknown name stays and warns. **Why:**
termapy already hands back typed JSON, and reading one field out of it meant a check
(`/assert`) or an agent; a script can now pass the field on (Chuck: "a useful way to do
things since we have a json mode of extracting data"). `on`/`off` over `true`/`false`, his
pick, keeps one speller at the REPL's boundary, and a device that takes `on|off` takes it as
it is. A near miss of a variable's name still warns as a typo first: with a variable `PORT`
set, `$(PORT.STAT)` means `PORT.STATE`, not a field of `PORT`. A path reads only into a
variable you set: a built-in holds text, never JSON, so `$(CFG.NOPE)` is a misspelled
`CFG.*` name and warns as unknown, never `CFG is a value, not JSON` (found the same day, when
that warning depended on whether an earlier test had registered `$(CFG)`). **Where:**
`variables.py` (`resolve_one`, `split_path`, `read_path`, the reader `/assert`, `$(...)` and
`$(*...)` share), `builtins/commands/var.py` (the warning).

## 2026-12-16 — `/assert.results --json` lists every check

The data is the counts and `checks`, every check in the order it ran with `passed`, `msg`,
`check`, `actual` and `reason`, in place of `failures`, the misses alone; a pass's reason,
a missing `msg=` and the actual of a path that led nowhere are `null`. `actual` is what the
check read, typed: a JSON field in its own type, a variable's text as text, even when the
check read it as a number (`$(B) <- /port.baud_rate` stays `"115200"`; capture `--json`
for the number). A pass records its measurement too, which a station keeps per unit and an
agent would otherwise capture again. **Why:** an agent (MCP) or a station record wants what passed as
well as what failed (Chuck asked for each check's status and message), and a list an agent
filters beats two lists that repeat each other. `/assert` had not shipped in a release, so
the rename broke no one. Weighed and dropped: a `/run` flag or `.verbose` to carry the
checks, since a level flag changes how much text a command prints, never its `data`, and a
flag an agent must remember fails open; and the checks in `/run`'s own data, since `/run` is
a plugin that cannot read `/assert`'s record. **Where:** `builtins/commands/assert_cmd.py`.

## 2026-12-16 — A pasted transcript asks before it runs

A paste with a line that starts with the echo's prompt is a transcript, and the TUI now
shows Yes/Cancel with the commands it found (up to seven; past that, the first six and how
many more, each cut to the dialog's width) before any runs; a plain paste still runs at once, and there is no setting.
**Why:** content cannot tell a device line from output, since a device command can be
anything, so the prompt termapy wrote is the only clue, and a transcript in the clipboard is
most often an accident (Chuck has never pasted one on purpose, and one pasted 2026-12-16
ran six lines). Asking
costs one key on a deliberate replay and nothing on a pasted script, Chuck's daily use. It
also shows a script's own sent lines, which carry the same prompt and would run again after
the `/run`. Weighed and dropped: indenting a script's echo, which changed every script's
output in every frontend for a rare paste; and an invisible marker on typed echoes, which
would ride along in everything copied out of termapy, look like a Trojan Source trick, and
break the copy's column mapping. **Where:** `app.py` `on_prompt_input_multiline_paste`.

## 2026-12-16 — A run's data lists its lines

`/run --json` answers each line it ran (its line in the file, `cmd` as written, `success`,
`elapsed_s`, `error`) and every failure, a nested script's included, with its path; a
profiled run adds its CSV as `csv`, and `/run.profile.cmd` answers the command's time as
its value. **Why:** an agent, a capture or `/assert` gets which line failed, why and how
long each took from one call, where before it had the count and the error text. One shape
for every run, not a profile-only list (Chuck's call): the runner times every line anyway.
`failures` is a flat list because `/assert` cannot filter one; a nested run's full record
stays its own (`$(R) <- /run inner --json`) rather than a tree inside the outer one. `cmd`
is the line before `$(...)` expands, so a saved file never holds an expanded secret. A
device line's time now runs until its reply goes quiet, in the CSV too: before, it was the
send alone, about 0 s, so a profile hid the slow lines and a timing check on one meant
nothing (Chuck's call). No total: the envelope's `elapsed_s` is the run's. Saving is the
redirect that exists, `/run.profile x --json > x.json`. A review by a second model (Fable,
from the code alone) found the device timing, the file line number and that a run's own
lines, a failed line's error among them, printed beside a `--json` envelope; the output
swap behind `--json` and `> file` now takes the engine's writer too, and the runner writes
through it. **Where:** `repl.py` `ScriptRun`, `ScriptCtx.record`, `run_script`,
`_run_line`, `_io_redirected`; `builtins/commands/run.py`.

The same day, a nested `/run` line in a script learned `--json`, the level flags and
`> file`: the runner ran `/run` itself and refused them (`Unknown flag: --json`, `File not
found: inner > inner.txt`), while typed or over MCP they worked. Such a line is now
dispatched (`_asks_for_dispatch`), as a capture's `$(R) <- /run` always was; the "second
worker" the runner once avoided is gone since the TUI's `/run` waits on its own worker.
The runner keeps running a plain `/run` line itself, to pass its progress and verbose on.

Also the same day, a capture with `--json` keeps a failed line's envelope (Chuck's call).
`$(B) <- /run checks --json` at the prompt left `B` unset when the run failed, or holding
an older value, so the failure the envelope describes was out of reach, and `/run`'s help
("a failure reads as A.data.failures.0.error") was true only inside a script. The line
still fails; without `--json` a failed line has no value and the variable stays as it was.

## 2026-12-16 — The help pages ship as Markdown, and read as text

The wheel dropped every `*.md` (about 190 KB compressed), keeping only the rendered
`html/` tree, which `/help.open` sends to a browser. So an agent over MCP, or a
terminal with no desktop, had no way to read a help page: `/help scripting` answered
"No command matches", and MCP's `draft_profile` prompt, which embeds
`authoring-profiles.md`, sent its "guide not found" fallback from every installed copy
(an editable install hid it). Agents are first-class users (Chuck), so the Markdown
ships (3.0 to 3.2 MB) and `/help.page` prints a page, or one section, as text; its
`--json` names the sections, so a long page is read a part at a time. Turning the
shipped HTML back into text was the other way, and was not taken: more code, tied to
zensical's page template, and worse text for the agent. The same exclude had kept
`vendor/LICENSES.md`, the vendored xmodem and ymodem code's MIT notices, out of every
wheel; it ships now too, since MIT asks its notice travel with the code. **Where:** `help_pages.py`
(the one reader, the prompt's too), `/help.page` in `builtins/commands/help.py`,
`pyproject.toml` `wheel-exclude`. Rule `help-pages-readable`.

## 2026-12-16 — The docs follow a house style from ASD-STE100

The help pages ran long: across them and the README, a third of the sentences
had more than 20 words and a fifth more than 25, and `toolbar.md` averaged 24.
Agents now read the pages too (`/help.page`), and people and agents both follow
a short sentence with one instruction more reliably than a long one. Chuck chose
ASD-STE100 Simplified Technical English as the model. `docs/writing.md` takes its
writing rules (sentence length, one instruction per sentence, commands, active
voice, condition first, lists, notes, warnings, one meaning per word) and leaves
out its dictionary: that word list was made for aircraft maintenance and would
make software documentation read stilted. termapy's own words (its commands,
config keys and the command verbs) are the technical words STE allows.

The official standard's site refused automated fetches, so the rule numbers come
from a published summary of Issue 9, and the 25-word limit for a description
from TechScribe; `docs/writing.md` says so. A pilot on `toolbar.md` and
`installation.md` brought the share of sentences over 25 words from 40% to 2%
and from 13% to 5%, with every heading, code block and table unchanged. Review
enforces the style, not a test: a hard sentence-length guard would push toward
awkward splits. The other pages change when someone edits or rewrites them.
**Where:** `docs/writing.md`, the Docs bullet of `CLAUDE.md`, `CONTRIBUTING.md`.
Rule `prose-house-style`.

## 2026-12-17 — A port's own config is a scratch config

`termapy COM3` opens the port with a config made for it. Until this entry that
config was `quick-COM3`. "Quick" did not say what the config holds, and the
word also named the Quick Setup dialog, which makes a named config. A beginner
opens a port this way first, so the name must say what it is. Chuck wanted the
config to feel like a throwaway. It is now a scratch config, `scratch-COM3`.
Programmers know the word for a file that is kept until you delete it and is
not part of the project (JetBrains scratch files, Emacs `*scratch*`).

Rejected:

- `auto-`: a bare `termapy` auto-detects a config, and it never opens this one.
- `default-`: termapy uses the word for built-in values (`defaults.py`).
- `port-`: it reads as the config for every COM3.
- `temp-`: it says the config goes away by itself, and it does not.

The prefix stays, because COM1 to COM9 are reserved names on Windows (rule
`names-portable`). Every name changes: the messages, the help, the code, the
test file and the rule id. Quick Setup keeps its name, and it is now the only
"quick". The entries of 2026-12-09 keep their wording.

A scratch config's title is `Scratch Config for COM3`. The config picker hides a
title that only repeats the name, so a title equal to the name left the TITLE
column blank. `config._starting_title` holds the rule, and `new_config` and a
rename both use it. A rename gives the new name's title to a config that still
has its starting title. The migration gives an old config the scratch title.

A config made before the change is renamed once, so it keeps its settings, log
and history. Without that, an old `quick-COM3` would become an ordinary config.
A bare `termapy` would count it, and the next `termapy COM3` would start with
fresh settings. Chuck: "why wouldn't we do a migration on quick*.cfg to
scratch*.cfg". `config.migrate_quick_configs` is the one place that names the
old prefix. It runs on two write paths, never on a read path
(`reads-never-write`):

- a command line whose positional may name a port (a session, `-e`, `--cli`,
  `--vt100`, `--run`, `--proto`, `--web`), before termapy looks for a config.
  `--demo` skips it: it opens the demo config only, and its folder may not
  exist yet;
- `config.scratch_config`, which covers MCP and `/port.connect` with no config
  loaded.

It never writes over an existing scratch config. When a rename fails, the line
says so, and a later start tries again. Windows refuses a folder that a running
session has a file open in. Elsewhere, a session left running from before the
change could save under the old name again. The next start then says that
`quick-COM3` stays, because `scratch-COM3` exists. No settings are lost. Chuck
chose this over a check of the running sessions: `config.py` may not read them
(the raw-primitive guard), and a new home for that read needs review. **Where:**
`config.py` (`SCRATCH_PREFIX`, `_starting_title`, `migrate_quick_configs`,
`scratch_config`), `entry._prepare_config`; registries
`scratch-config-port-is-name` and `scratch-migration-once`;
`tests/test_scratch_open.py`.

## 2026-12-17 — The version is a constant

termapy reads its version from `release.VERSION`, never from the installed
package's metadata. `release_prep` writes `VERSION` beside `RELEASE_DATE` in
the step that bumps `pyproject.toml`. A test holds `VERSION` to pyproject's
version, and a guard refuses any import of `importlib.metadata`
(`version-one-constant`).

Before, nine places read `importlib.metadata.version("termapy")`. That import
loads up to 72 modules, among them `email` and `shutil` with its compressors. A checkout that was never installed has no metadata, so each read
had its own fallback: `unknown`, `?`, an empty string or `(dev / source
checkout)`. Now a checkout shows the last release's version, as `RELEASE_DATE`
already showed the last release's date.

Measured on Windows with Python 3.15, each path in a fresh process, the median
of three runs:

| Path | Modules before | Modules after | Private MB before | Private MB after |
| --- | ---: | ---: | ---: | ---: |
| `--serve`, listening | 218 | 169 | 22.8 | 18.9 |
| `--version` | 165 | 93 | 16.7 | 12.0 |
| `--cli -e /app.ver` | 468 | 434 | 34.7 | 31.6 |

The other flags and one-shots did not read the version. Each gains one module,
`termapy.release`, and its memory stays inside the noise of half a megabyte.

The breadcrumb read its version only at the first detailed write, because the
read cost a tenth of a second. The read is now free, so every breadcrumb
records the version, a one-shot's too. Only the starting program waits, for its
process snapshot.

Chuck put this change first. The 3.15 floor and lazy imports follow on their
own branches. **Where:** `release.py` (renamed from `release_date.py`),
`release_prep.bump_release`; registries `version-one-constant` and
`flag-paths-light`; `tests/test_release.py`, `tests/test_architecture.py`.

## 2026-12-18 — A port and text go to the device raw, with no command system

`termapy PORT -e TEXT` sends TEXT to the device and prints the reply without
loading the command system. It does so when PORT names a port, not a config,
and TEXT does not start with the prefix. A config name, a prefixed command or
`--json` takes the full path, as before. **Why:** Chuck expects people to run
a few commands back to back from a shell. A one-shot paid for every plugin,
the REPL and crcglot before it sent one line.

The raw path keeps the scratch config: the settings typed after the port are
saved, and the port opens with them next time. It differs from the full path
in four ways:

- The text goes out as typed: no `$(...)` is expanded.
- No on-connect command runs.
- Each line ending that `eol_rx` finds prints as the platform newline, and the
  bytes between the endings print as received.
- A port that does not open is reported on stderr, so stdout holds only the
  reply.

Chuck chose this detection over a separate `-o` flag, so the user learns
nothing new. Printing the exact bytes was approved first, then dropped before
any code: a device that ends its lines with CR alone prints each line over the
last one at a terminal.

`--wait DURATION` sets the quiet that ends the reply, on both paths. It
replaces the full path's fixed 500 ms. `0` sends and exits without reading.

Reading a reply by its silence gap moved from `protocol.core` to
`serial_port`. "Send a command, get a response" is what a terminal does, so
it is not the protocol package's. The serial engine imported the capture
engine, which imported `protocol`, which imported crcglot. Now the serial
layer imports no feature package. The raw path reads its config with
`load_config(check=False)`: the check parses `echo_fmt` with Rich (about 35
ms and 40 modules), and nothing on that path shows its findings.

A `--wait` under 200 ms showed a loss on the full path. The reader holds a
line that ends in a lone CR for 200 ms of quiet, in case its LF is still
coming, so the one-shot left first and dropped it. Now the one-shot takes that
line from the stopped reader (`SerialEngine.held_lines`).

Measured on Windows with Python 3.15 against `loop://`, each command in a
fresh process, the median of seven runs:

| One-shot | ms before | ms after | Modules before | Modules after |
| --- | ---: | ---: | ---: | ---: |
| `termapy loop:// -e hello` | 1071 | 745 | 438 | 196 |
| `termapy loop:// --wait 0 -e hello` | — | 236 | — | 196 |
| `termapy loop:// -e /app.ver` | 529 | 502 | 433 | 433 |

Of the 745 ms, 500 is the wait for the device to go quiet.

An `-e` run also stopped saying `termapy: Using <config>` on stderr. Chuck:
"I don't want the noise". It still says `Created` or `Updated`, because those
name a write. A setting that the scratch config already holds is no longer an
update: termapy compares the file before it writes, so a script that repeats
`termapy COM7 115200 crlf -e ...` prints only the replies. **Where:**
`cli_flags.run_port_send`, `entry._run_mode`, `config.scratch_config`;
registries `port-text-sends-raw`, `serial-layer-imports-no-feature` and
`oneshot-status-names-writes`; `tests/test_port_raw_send.py`,
`tests/test_cli.py::TestPathsStayLight`.

## 2026-12-18 — No 3.15 floor or lazy imports for now

This reverses the last paragraph of 2026-12-17, "The version is a constant":
the 3.15 floor and lazy imports do not follow. **Why:** their main reason was
`--serve` on a small machine such as a Raspberry Pi. termapy does not run
there: a Linux machine beside the device forwards the port with an existing
tool, and termapy is the client. The TUI and the MCP server run long
sessions, so their startup time is not worth engineering. The one exception
is the raw port send of the entry above.

Loading the built-in commands on first use was measured and parked with
them: it saves about 90 ms and 3 MB of a TUI that starts in under two
seconds. **Where:** review only; revisit when termapy requires 3.15.

## 2026-12-20 — A custom button runs one command

A button's `command` is one command, dispatched as written, like an
on-connect field since 2026-10-14. That change missed the buttons: they still
split on a newline or a typed `\n`, so a button sending `/proto.send "AT\r\n"`
cut its own payload and sent the half after the cut to the device as text.
Several commands go in a `.run` file the button runs. A command holding a
line break does not run: a click shows a toast, and the load names the
button (`custom_buttons[N].command`). **No migration:** only the shipped demo
config chained commands, and its two buttons now run one command each.
**Where:** `app._run_custom_button`, `config.validate_config`, the button's
`command` field in `defaults.CUSTOM_BUTTON_FIELDS` (kind `command`).

## 2026-12-20 — A time always says its unit

A number is never read in a unit someone assumed. A key that holds a time
ends with its unit (`cmd_delay_ms`, `timeout_ms`, `settle_ms`) and holds a
number in that unit, or text with its own unit (`"2s"`) that the one parser
reads. Text with no unit (`"50"`) is refused, because nothing says what it
counts. The name and the text are each enough, so neither repeats the other:
a key named in ms can still hold `"1.5m"` where minutes read better.

The parser gained `m`, `h`, `d` and `w`, the units `format_duration` already
printed. A month and a year vary in length, so the week is the largest unit.
A bare `0` stays the one time without a unit.

**Why:** before this, a `.pro` file's `timeout` and `frame_gap` named no unit
and read a bare number as milliseconds, config keys refused `"2s"`, and
`/port.break 100` read its number as milliseconds with no unit anywhere on the
line. A command line is text, so a time typed there carries its unit
(`/port.break 100ms`, `timeout=3s`). A result stays a number that names its
unit (`elapsed_ms`), so a program computes with it unparsed.

**What moved:** the four `.pro` time keys took their unit (`timeout_ms`,
`frame_gap_ms`, `delay_ms`, `flush_ms`). A rename on disk gets a migration:
a config's load renames them in its `proto/` files, values as written, and
the parser refuses an old name elsewhere with the new one. The config keys
kept their names, so their files did not change. **Where:**
`scripting.parse_duration`, `duration_seconds`, `whole_ms`;
`defaults.cfg_seconds` and `config._check_duration` (kind `duration`);
`migration.migrate_pro_text`; rule `time-names-its-unit`.

## 2026-12-22 — A saved plugin reloads between entry points, found by comparing files

A folder plugin saved while termapy runs loads at the next entry point: a
typed, clicked or CLI line, an MCP call, a paste. It never loads inside one,
so a script, a paste or a command finishes on the code it started with. A
failure then shows the reload line right above it. Each entry point compares
the plugin folders' files, by modification time and size, with what the last
load saw.

**No file watcher.** A watcher was asked for first, as an optional extra with
the comparison as its fallback. Two findings dropped it. The comparison costs
44 us on Linux and 116 us on Windows for five files, paid once per entry
point; a Pi is slower but still well under a millisecond. Under WSL, a
watchdog observer on a folder on the Windows disk saw no events, neither from
Windows nor from WSL. An installed watcher would then report no change while
the plugins went stale. The comparison is correct everywhere, and reading
that disk costs 13.8 ms there.

**No switch of its own.** Under MCP an agent can write a plugin only with its
own file tools, and `/cfg.load` already loads such a file. A switch that
turned off only the reload would block nothing.
`TERMAPY_TRUSTED_PLUGINS_ONLY` reads no plugin folder, so it stops both.
termapy's MCP server cannot write a plugin itself (`mcp-no-code-writes`).

**`/plugin.reload` loads on request.** It loads every file, changed or not,
and lists them. A script may use it, so a `.run` test can edit a plugin and
try it: the script's author asked for that reload, so it does not break the
unit. Its CHANGE column says what changed since the config loaded or since
the last `/plugin.reload`, whichever reload loaded it. A column for this
line only was weighed: it would show nothing for an edit the automatic
check loaded a few lines earlier. **Where:** `ReplEngine.reload_changed_plugins` and `reload_plugins`,
`loader.plugin_files`, `loader._SourceOnlyLoader`, `/plugin.reload`; rule
`plugin-reload-between-entries`.

## 2026-12-22 — `-e` puts back the `/` that Git Bash rewrote

Git Bash on Windows rewrites each argument that looks like a POSIX path
before it starts a Windows program. `/print hi` arrives as
`C:/Program Files/Git/print hi`. Every `-e` command starts with `/`, so none
ran from Git Bash. After a port, the rewritten text went to the device as a
device line.

**Undo, not a hint.** The rewrite is exact. `MSYSTEM` marks the session, and
`SHELL` names its bash, so the folder that replaced `/` is known. termapy puts
the `/` back in each `-e` word that starts with that folder, alone or after
`=`. A hint in the error was weighed: the text would still reach a device
first, and the friction would stay. A literal path under the Git install,
typed after `-e`, would lose its folder; no use for one was found.

**Only the `-e` words.** Git Bash converts the other flags' paths correctly:
`--cfg-dir /c/work` arrives as `C:/work`, which is what was meant.
**Where:** `entry.undo_git_bash_paths`, `entry.git_bash_root`, `_ExecCommand`.

## 2026-12-23 — The TUI shows a path from the config root

A screenshot of the TUI named the home folder: the startup `Device:` line
printed the device file's full path. The TUI now shows a file under the
config root from the root's own name on, such as
`termapy_cfg\demo\dev\console.device.json`. A path outside the root, such as a
capture written to another drive, is shown whole.

**Only the TUI.** A link's click is data, never its text (`links-are-data`),
so a shorter text clicks the same. The CLI keeps the full path: there the
terminal finds paths itself, and only a full one works from any folder.
The session log, the JSON and MCP keep it too, so a path copied from them
works anywhere. The TUI's hover names the full path.

**Each path is a link, to a look at the file.** A command that prints a
file it wrote or loaded builds the line with `folder_ops.path_pieces`. A
listing is a list with buttons: its NAME does the folder's own action, so
`/run.list` runs a script and `/sym.list` loads a table, and its EDIT cell
edits. A reply names one file, so its one link looks at it: the folder's
editor, else its viewer, else what prints it. A link like the listing's was
weighed. A click on `Recorded 5 commands to x.run` would have run the
script, and the startup `Symbols:` line would have reloaded a table that
was already loaded. For this, `IOHandle.result_segments`
is public again, and `output_segments` is new. The entry of 2026-12-12 made
`_result_segments` private because only dispatch called it. Commands now
call it too.
**Where:** `folders.shown_path`, `folder_ops.path_pieces`, `reply_click`, `reply_file_click`,
`SerialTerminal._shown_piece`, `ReplEngine.cfg_root`; rule
`tui-paths-from-cfg-root`.

## 2026-12-23 — termapy gets a user-facing spec, `SPEC.md`

`/run.record` wrote each command without its `/` from the day it was added, so
a replay sent the commands to the device as text. Its tests passed throughout:
they compared the file with what the recorder wrote, and nothing replayed a
recording. The help's "plays back cleanly" was never tested. A test that
copies its expected value from the code's output only shows that the code does
what it does.

**The answer from practice.** Safety-critical work (DO-178C) derives tests
from written requirements, never from the code, and traces each requirement
to its tests. Studies of LLM-written tests find their assertions follow the
code as it is, bugs included. The owner's newer projects keep a `SPEC.md` of
user-facing requirements with stable `PREFIX-MNEMONIC` ids; termapy predates
that, and takes the same layout.

**One mechanism, not two.** `docs/traceability.md` had planned for
requirement documents as more rows of `SOURCES`, traced by the same `rule`
marker. `SPEC.md` is that row: collection refuses a marker that names nothing,
and `--rule REC-REPLAY` runs one requirement's tests. A second marker was
weighed and dropped; the ids' capitals tell a requirement from a rule.

**Grown, not written at once.** The first areas are recording, configs and
captures, where termapy writes files that it or a person reads back. Each
existing test was tagged only after reading that it checks its row through the
consumer; one was tightened (`REC-EXISTING`'s advice). Writing `CFG-SAVE`
found a bug: the CLI loop turns echo off for itself, and `/cfg.save` saves
that as the user's change. Its test is a strict `xfail` until the fix, and the
matrix shows the requirement as not met.

**Rules serve requirements.** The spec says what termapy promises;
`docs/rules.md` says how it is built. A rule that keeps a promise ends its
statement with "Serves `ENV-OS`." A guard refuses an id that `SPEC.md` does
not hold, and the matrix lists each requirement's rules. It is a sentence,
not a new column, so the registry's rows and the open branches keep their
shape. The first such rule is `cross-platform-stack`: termapy is
cross-platform by its stack (Textual, prompt-toolkit, the vendored pyserial)
and by CI on three OSes. A change that drops one fails a guard that names
`ENV-OS`. Nine existing rules got their link in the same change.

**A work in progress.** The owner proposes this as a practice for small teams
that build with AI. Every project keeps the same documents: a user spec,
implementation rules, decisions and style guides. A project of projects adds
an interface document, in tagged requirements, that says how its parts fit.
**Where:** `SPEC.md`, `TRACEABILITY.md`, `tests/traceability.py`
(`spec_requirements`, `rule_serves`), `tests/test_spec_traceability.py`,
`tests/test_architecture.py` (`cross-platform-stack`).

## 2026-12-24 — In VS Code's terminal, chosen files open in VS Code

A person who runs termapy in VS Code's terminal wants a log or a JSON file in a
VS Code tab, not in Notepad. `vscode_file_types` lists the names that open
there. The default lists the text files termapy writes or reads: Python,
Markdown, JSON, text, logs, CSV, TOML and `.pro` (TOML). It acts only in VS
Code's terminal, so elsewhere nothing changes; `[]` keeps the system apps.
Every config gets the list at its next load, as any added key does.

**Code.exe, never code.cmd.** On Windows `code` is a batch file, and a batch
file's arguments pass through `cmd.exe`. There a file named `x&calc&.txt` would
run `calc`, and a name can come from a capture an agent made. So termapy starts
`Code.exe`, one folder above `bin`, as Explorer's "Open with Code" does. On
macOS and Linux `code` is a script that runs without a shell, so termapy runs
it.

**The window used last.** `--reuse-window` opens the file in the VS Code window
used most recently. A click in termapy's terminal makes that window the one.

**Later:** under Remote-SSH termapy sees no desktop, so a click prints the file.
VS Code's remote `code` could open it in the local window; that is a later step.
**Where:** `config.vscode_command`, `config.open_with_system`, the
`vscode_file_types` row of `defaults.CFG_KEYS`, `tests/test_vscode_open.py`.

## 2026-12-24 — A merge runs its narrow tests; the full suite runs every fifth merge

The full suite takes about 8 minutes, and every merge waited for it. Most
branches change one area and touch no hardware, so most of that time
re-checked code the branch never reached.

**A merge runs its narrow tests:** the test files of what the branch changed
and of the modules it touches, plus the shared checks. Those are the guards,
the architecture sync, both traceability checks, hygiene (ruff, the
formatter, ty) and the CLI gold. The hand-off names the files it ran.

**The full suite runs at release** (`release_prep`, with tox) **and on `main`
after 5 merges since the last full run.** A local ref marks the last green
run: `git update-ref refs/local/full-suite main`. `git rev-list --count
--merges refs/local/full-suite..main` counts the merges since. The ref is
under `refs/local/`, so no push sends it. CI still runs everything on each
push.

**The cost:** a branch that breaks something far from its own files is
caught at the fifth merge or at release, and a later change fixes it.

**Loopbacks go with serial I/O.** A branch that changes serial I/O runs every
`sw_loopback` test and, with the adapter attached, the hardware loopback.
Serial I/O is the engine, the port, port control, the port server, ZMODEM and
`protocol/`. Other branches skip both, and release runs both. The hardware
loopback had been due at every merge while the adapter was attached. It needs
COM7 free, which can mean closing a session, a cost a branch that changes no
port does not justify. The board suite (`hw_board`) follows the same pattern:
a branch that changes a board or the XMODEM host runs it with the boards
attached. The release does not run it, since that would need both boards on
current firmware at every release.
**Where:** CLAUDE.md "Testing", `tests/README.md`.

## 2026-12-24 — `info`: a board says what it is and what it runs

Designed on 2026-11-17 on `feat/board-info`, which was never merged; this
entry brings it forward onto the current monitor. Chuck: "I do want to know
the board, language, and software info in a way that is very useful to the
user/llm". **One command, named `info`:** in termapy's verbs `info` is the
key/value summary (`/port.info`, `/cfg.info`), and `rev` would cover only
versions.

**The monitor's, in both runtimes.** `info` sits beside `help` and `json` in
the MicroPython monitor and in `termapy_monitor.c`, so every project built on
a starter has it. The device gives its facts (`Monitor(info=...)`, the C
`TermapyMonitor_SetInfo`), and the two monitors answer them byte for byte
alike (registry `monitor-c-wire`). A fact `info` cannot answer refuses the
start.

**One set of keys, in one order, on every starter** (registry
`starter-info`): the hardware, then the language and what runs it, then the
firmware. The versions come from the runtime itself, never typed: MicroPython's
`sys.implementation`, the Arduino cores' and SDKs' version macros.

**Changed from November: the firmware facts come from the build file.** In
November each starter typed `FIRMWARE_VERSION`, and a test kept it equal to
the profile's revision. Now the monitor adds `firmware_version`,
`firmware_date` and `build` from what `SetBuild` gave it, so `info` and
`build` cannot disagree. The date is the profile's date, not a compile time:
`arduino-cli` caches objects, so `__DATE__` can be older than the image.

**The ID button became Info** on every starter config. `info` includes the
ID, and `id` stays a command. **Where:** `firmware/c/termapy_monitor.{c,h}`,
`boards/micropython/firmware/termapy_json.py`, each starter's device code,
profile and config, `help/boards.md`, `help/firmware.md`,
`tests/test_boards.py`, `tests/test_firmware_monitor.py`, the board suites.
