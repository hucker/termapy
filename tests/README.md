# The test suite

How termapy's tests are run, laid out and written. The conventions every
test follows (headers, AAA comments, asserts, no mocks) are in CLAUDE.md
"Testing"; each rule named here is a row of `docs/rules.md`.

## Running it

- `uv run pytest` runs the whole suite in parallel (about 8 minutes on an
  8-thread Windows machine). It runs at release, and on `main` after 5
  merges since the last full run; a merge runs its narrow tests (CLAUDE.md
  "Testing").
- `uv run pytest -m "not slow"` skips the subprocess, real-loopback and
  sleep-based tests, but the time is spread across the whole suite, so it
  still takes about 5 minutes; while iterating, run the files you touched.
- `uv run pytest --rule <id> -n 0 --no-cov` runs the tests of one rule.
- Every gate (`release_prep`, tox, CI) runs `pytest -m "not timing"`, then
  `pytest -m timing -n 0`: a test whose result depends on wall-clock time
  carries `timing` and runs alone (`timing-tests-run-alone`). A test that
  only acts too early waits for the state it checks instead
  (`tests/pilot_wait.py`: `until`, `steady`, `has_link`). Every marker is
  listed in ARCHITECTURE.md "Test markers", generated from `pyproject.toml`.
- termapy runs free-threaded: on a `t` build the suite fails the test whose
  code turned the GIL on (`tests/gil_guard.py`, `gil-stays-off`); on a build
  with a GIL the guard is inert, as the pytest header says.

## Two loopbacks

Say which one you mean, by label, every time.

- **`sw_loopback`** is pyserial's virtual `loop://` port: no hardware, it
  runs anywhere, CI included. Every test that opens `loop://` carries the
  marker (`sw-loopback-labeled`).
- **`hw_loopback`** is a TX-RX-jumpered USB-serial adapter, found by serial
  number (`TERMAPY_HW_LOOPBACK_SN`, default `BG03U7VTA`) through termapy's
  own `resolve_port`, so it survives COM-number reshuffles
  (`tests/test_hw_loopback.py`).
  - It is deselected unless `--run-hw-loopback`, and then it skips cleanly
    when the adapter is absent; `--require-hw-loopback` makes an absent,
    busy or silent adapter fail instead (`hw-loopback-demanded-fails-loud`).
  - It never runs on GitHub Actions: `conftest.pytest_configure` refuses
    both flags there before collection, so a workflow that adds one goes red
    instead of touching a runner's ports (`hw-loopback-never-on-github`).
  - Run it serially and without coverage: `uv run pytest --run-hw-loopback
    -m hw_loopback -n 0 --no-cov`. CPU contention under the parallel suite
    fakes the data-loss signature it exists to catch.
  - Run it, and every `sw_loopback` test, before a merge whose branch
    changes serial I/O, whenever the adapter is attached (CLAUDE.md
    "Testing"); `release_prep` requires it (decision 2026-10-13). A skip is
    reported as a skip, never as a pass.
  - It covers what `FakeSerial` and `sw_loopback` cannot show: neither has
    an OS driver, a bridge FIFO or real baud pacing, so neither can drop a
    byte. The fixture refuses unless the port echoes itself, since these
    tests write tens of KB at speed, harmless into a jumper and unacceptable
    into a device. Its tests share an `xdist_group` (one process may hold the
    port), hence `--dist loadgroup` in `addopts`.

## The board suite

- **`hw_board`** drives the boards termapy ships over USB serial. The
  MicroPython boards get XMODEM round trips and their own commands
  (`tests/test_hw_board.py`). The Arduino boards get their own commands,
  `build` and `profile` (`tests/test_hw_board_arduino.py`). Each board is
  found by the VID:PID in its `BOARDS` row.
- A board must answer `build` with the id termapy ships (`BOARD-FRESH`).
  When it does not, the shared rig (`tests/hw_board_rig.py`) installs the
  shipped device code with the board's own install line first:
  `arduino-cli` builds and uploads a sketch, `uvx mpremote` copies a
  MicroPython board's files. It installs only to a board whose `id` begins
  its USB serial number, which is termapy's device code. The tool, and for
  Arduino the board's core, must be installed.
- It is deselected unless `--run-hw-board`. A board that is absent, or
  runs other firmware, skips; `--require-hw-board` makes it fail. It never
  runs on GitHub Actions (`hw-board-never-on-github`).
- Run it before a merge whose branch changes a board or the XMODEM host,
  with the boards attached: `uv run pytest --run-hw-board -m hw_board -n 0
  --no-cov` (CLAUDE.md "Testing"). The release does not run it.

## Coverage

Coverage omits `__init__.py`, `builtins/*.py` (plugins, covered by behavior)
and `vendor/*` (`[tool.coverage.run]` in `pyproject.toml`). `app.py` and
`dialogs/` are measured: `tests/test_app_pilot*.py` boot the real
`SerialTerminal` headless with `app.run_test()`, and `tests/test_dialogs*.py`
push each dialog into a bare host app. The coverage number is Codecov's,
measured by CI.

## Driving the TUI

`app.py` is orchestration glue (`_switch_config` is a list of calls on the
engines), so it is tested by driving the app, `app.run_test()` and Pilot,
then asserting on state, not by unit tests. `run_test()` does not model a
real terminal's focus and blur or `@work` timing, so Pilot covers state
transitions; input focus is checked live. Each of these cost a debugging
session once:

- A dialog taller than the 80x24 headless default needs
  `run_test(size=...)`, or its lower buttons are out of bounds to a click.
- Textual drops a click on a Button still showing its 0.2 s active effect,
  so a repeat click on the same button waits for the `-active` class to
  clear.
- The output widget wraps a long path whatever the screen size: compare
  with whitespace removed.
- Never name a Screen attribute `_running`: it shadows Textual's
  `MessagePump._running`, True while mounted.

## Ports in tests

Port enumeration takes `source=` and `trust_env=`
(`port_control.resolve_port_source`), three layers, highest first: an
explicit `source=`, then `TERMAPY_DEMO_FLEET` unless `trust_env=False`, then
real hardware.

- Hand a fleet in rather than stubbing `_gather_all_chip_facts`: a
  `lambda *a, **kw:` stub swallows every signature change, and an
  environment variable cannot say "no ports" or a sequence of snapshots.
  `source=` is a callable invoked once per gather.
- `source=` reaches the whole port stack (`list_ports`, `chip_info`,
  `chip_field`, `port_info`, `cli_flags.run_info` / `run_ports` /
  `run_watch`, `serial_engine.classify_serial_error`); `trust_env=` does
  not, since whether the environment may speak is the discovery layer's
  call. No production caller sets `source`.
- Two places keep the older levers, each commented where it lives: a test
  that drives `main()` uses `TERMAPY_DEMO_FLEET`, since injection cannot
  reach through a process entry point (`tests/test_cli.py::TestPortsFlag`),
  and a test about enumeration itself patches `comports`
  (`tests/test_port_noninvasive.py`).

## Capabilities in tests

A host that stands for a person gets `person_capabilities()`
(`tests/person_capabilities.py`). That is the CLI row of
`capabilities.BASE_ENVIRONMENTS` with the cells this machine decides
(`gui_apps`, `file_editor`, `os_shell`, `usb_tree`) turned off, so a test
answers the same everywhere. A test turns on what it needs:
`person_capabilities(gui_apps=True)`.

A capability the TUI and CLI rows gain reaches every such fixture through
the row. A fixture that lists a person's capabilities by hand misses it,
which broke six tests when the MCP limits got capabilities of their own
(decision 2026-12-05). A test about one gate builds the set it is about,
with `CapabilitySet(...)` or a real host with one cell replaced.

## Rules and the tests that pin them

- A test that pins a rule carries `@pytest.mark.rule("<id>")`, one marker
  per rule, `pytestmark` for a whole module. The id is a `docs/rules.md` row,
  the one id source in `tests/traceability.py`; collection refuses any other.
  The header stays prose and never carries the id.
- `uv run pytest --rule <id> --co -q` lists every test that pins a rule;
  drop `--co -q` (and add `-n 0 --no-cov`) to run them.
- The guards in `tests/test_architecture.py` keep allowlists that only
  shrink, each with a stale-entry test: `KNOWN_UNTESTED_COMMANDS` (a new
  command ships with a test naming it, `command-has-test`),
  `ALLOWED_HEADERLESS` (`test-headers`), `NOT_IN_GOLD` and the rest.

## The CLI gold test

`tests/cli_gold/cli_test.run` is a deterministic script that exercises every
command family; `cli_test.expected` is its output, the source of truth,
reviewed by hand. Every family runs in it, or `NOT_IN_GOLD` says why it
cannot: it opens an app, needs hardware or the network, prints an absolute
path or a time, shows crcglot's output, or ends or reloads the run
(`command-in-gold`).

- A user-visible change the CLI can show deterministically adds its gold
  lines in the same branch. Splice only the new lines into
  `cli_test.expected` (normalize both sides as the harness does) and run the
  script twice to prove them deterministic: `uv run pytest
  tests/test_cli_gold.py -n 0 --no-cov`, about 15 seconds.
- Only deterministic commands: no timestamps, random values or
  hardware-dependent output; ASCII only (hyphens, not em dashes).
- It does not run `/help proto.crc`: that page's SUBCOMMANDS list comes from
  `crcglot.LANGUAGES`, so a crcglot release would redden the gold with no
  termapy change. `/proto.crc.info` and `.calc` stay in.
