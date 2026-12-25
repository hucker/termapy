# termapy: Product Spec

> Behavior spec for termapy: **what the tool does for the person or agent who
> uses it**. Each requirement has a stable mnemonic id (`PREFIX-MNEMONIC`, such
> as `REC-REPLAY`), so tests can trace to it. See
> [§7 Working with this spec](#7-working-with-this-spec). An id is a name, never
> a number, so the id of a changed or removed requirement is never reused for
> another one. How the code keeps these promises is in
> [docs/rules.md](docs/rules.md); this file is the contract.

## 1. Purpose & audience

termapy is a serial terminal for embedded work. It talks to a device over a
serial port from a TUI, a CLI, an MCP server or a browser. It serves three
audiences:

- An engineer who types at the device and wants fast, clear and predictable
  behavior.
- An agent, such as an LLM over MCP, that talks to the same device and needs
  typed, structured answers.
- A device author who wants an agent to reach a device without writing an MCP
  server for it.

## 2. Assumptions & constraints (ENV)

- **ENV-OS** termapy runs on Windows, macOS and Linux, a Raspberry Pi included,
  on Python 3.11 or newer.
- **ENV-EXCLUSIVE** One termapy owns a port while it has it open. A second
  program that tries to open the same port is refused, so no two programs
  split its bytes.

## 3. Domain glossary

- **Config**: a named set of settings for one device, in
  `termapy_cfg/<name>/<name>.cfg`.
- **Config folder**: the folder of one config. It holds the config file and
  the config's data folders.
- **Data folder**: a folder in a config folder that holds one kind of file,
  such as `run/` for scripts and `cap/` for captures.
- **Command**: a line that starts with the prefix (`/` unless the config sets
  another). termapy runs it.
- **Device line**: a line without the prefix. termapy sends it to the device.
- **Script**: a `.run` file of commands and device lines that `/run` runs in
  order.
- **Recording**: a script that `/run.record` writes from what you run.
- **Capture**: a file that holds what the device sent, or what a command
  showed.
- **Session**: everything from the start of termapy, or from a config load,
  to the exit.
- **DEMO**: a simulated device that answers like a board, so termapy can be
  tried without hardware.

## 4. Functional requirements

### 4.1 Recording (REC)

- **REC-REPLAY** `/run.record <name>` writes the commands you run to
  `run/<name>.run`, and `/run <name>` runs them again. Each command keeps its
  prefix. A line you typed for the device is written as `/term.send <line>`.
- **REC-SKIP** A command that fails, and `/run.record` itself, stay out of the
  recording.
- **REC-EXISTING** A recording never replaces a file. A name that exists is
  refused, and the reply says to delete the file or pick another name.
- **REC-KEEP** Each line is on disk as soon as it is recorded, so a crash keeps
  every line recorded before it.

### 4.2 Configs (CFG)

- **CFG-SAVE** `/cfg.save` writes the settings you changed in this session to
  the config file, and leaves the rest of the file as written. A setting that
  termapy chose for itself, such as color off under `--no-color`, is never
  saved.
- **CFG-ASK** If settings are unsaved, a config load or an exit asks first,
  wherever someone can answer.
- **CFG-LOAD** A config load gives the same session that a fresh start on
  that config gives.
- **CFG-RENAME** A config rename moves the config's folder, its file and every
  file named after it, or moves nothing. When it moves nothing, the reply says
  why.
- **CFG-DELETE** A config delete asks first and names what goes. Then it
  removes the config's folder whole, or removes nothing.
- **CFG-BUSY** A config that another termapy has open is never renamed or
  deleted. The refusal names that session.
- **CFG-NEW** The New Config dialog's main button says **Create Config and
  Connect**. A click creates a folder for the config, saves the config file
  there for the chosen port, and connects.

- **CFG-VSCODE** In VS Code's terminal, a file whose name matches a
  pattern in `vscode_file_types` opens in a VS Code tab, where termapy would
  otherwise open a system app. termapy's own editors are unchanged, a folder
  still opens in the file manager, and a command or click that prints a file
  still prints it in termapy's output. Outside VS Code, or when VS Code's `code` command is not found,
  the file opens as before. The default lists the text files termapy uses,
  and the TUI's VS Code banner names them at start.

### 4.3 Captures (CAP)

- **CAP-REDIRECT** A command line that ends in `> <name>` writes what the
  command shows to `cap/<name>`, and `>> <name>` adds it to the end. A command
  that fails leaves the file as it was.
- **CAP-TEXT** `/cap.text <name> timeout=<duration>` writes the text the
  device sends to `cap/<name>`, and stops when the time runs out.
- **CAP-HELD** While a capture runs, nothing else writes, renames or deletes
  its file.
- **CAP-PORT** Closing the port ends a running capture and keeps what it
  received.
- **CAP-ONE** One capture runs at a time. A second start is refused until the
  first one stops.

### 4.4 Session log (LOG)

- **LOG-FINGERPRINT** `/log.fingerprint` writes where termapy runs into the
  session log, so a report of a slow or broken session can be compared with a
  good one. It names the Python that runs termapy and how that Python was
  built, the CPU count, a timed CPU check and the terminal's size. It also
  lists each Python or Textual setting in the environment. On Windows it adds
  the CPU's name, the memory, the GPUs and their drivers, the displays, the
  terminals' GPU preference, and the power source and mode. It names no
  person or machine: no host name, no network address, and a path under the
  home folder starts with `~`. Its reply links the log. `--show` also prints
  the fingerprint. With no config loaded there is no session log: it shows the
  fingerprint on screen and says why.

### 4.5 Boards (BOARD)

- **BOARD-BUILD** A board running termapy's firmware answers `build` with
  its build id, its revision and that revision's date: one line in text, an
  object in JSON. The id comes from the files the firmware is built from, its
  profile among them, so the same files always give the same id, and a
  change to any of them gives another. The revision and date are the
  profile's, raised with every change to the firmware. The board's ready
  line names them too.
- **BOARD-PROFILE** A board running termapy's firmware answers `profile`
  with its own profile, and `/profile.load cmd=profile` loads it in text or
  JSON framing. A board with no profile says so.
- **BOARD-INFO** A board running termapy's firmware answers `info` with
  what it is and what it runs: the board, chip, id and clock, the language
  and the runtime with its version, the SDK under it where there is one, and
  the firmware's name, revision, date and build id. Every starter answers
  the same keys in the same order, and `info <key>` answers one of them.
  The revision, date and build id are the ones `build` answers.
- **BOARD-FRESH** The board suite never tests old device code on a board.
  When the board's build id differs from the one termapy ships, the suite
  first puts the shipped device code on it: it builds and uploads an
  Arduino sketch, and copies a MicroPython board's files. It fails if the
  id still differs. It installs only to a board already running termapy's
  device code for that board, so it never changes what runtime a board
  runs.
- **BOARD-UPDATE** `/board.update` brings a board config's profile and
  device code up to what this termapy ships, after a yes. A config named
  for a board, such as `pico`, is only ever updated from that board's
  starter: naming another board is refused, and nothing changes. A config
  with any other name says which board it is by naming it.

### 4.6 Speed test (SPEED)

- **SPEED-LAYERS** `/app.speedtest` times a load of numbered 64-byte lines,
  2,000 unless `lines=` gives a number, through each part of the path that
  received text takes to the screen, so a slow machine can be compared with
  a good one, layer by layer. It never uses the session's port. Its answer is
  a table with one row per layer, and `--json` gives the same rows as
  `layers`. The rows:
  `cpu`, the fingerprint's timed CPU check; `port`, the load through a
  loopback (SPEED-PORT); `log`, the lines appended to a scratch file in the
  config's folder by the session log's writer, one write and flush per line,
  the file deleted after, and left out with no config loaded; in the TUI,
  `rx`, the TUI's own handling of received lines, one line per message as a
  slow port delivers them, `pane`, the output pane rendering them without
  drawing, and `screen`, the frames per second the TUI draws once Textual's
  frame queue is full, so the frames it times wait for the terminal; and,
  in the CLI, `terminal`, plain text written to the terminal, where one is
  attached. The TUI stays on screen throughout: its rows draw on a test
  screen, so the session's pane, line count and log are left as they were.
- **SPEED-PORT** The `port` row writes the load to a loopback through
  termapy's own write and reads it back through termapy's reader; in the
  TUI each batch then goes through the TUI's receive path before it counts,
  so the row times the whole system. The loopback is pyserial's `loop://`
  unless `port=` names an adapter with its TX joined to its RX; that adapter
  opens 8N1 at the config's baud rate unless `baud=` gives one. The row
  counts the lines that came back changed or not at all as lost. It refuses
  the config's own port, which is a device, and a named port where device
  writes are withheld; a port that sends back no load line fails the test.
- **SPEED-MACHINE** Under the rows, the answer names what the test ran on,
  so a report of a slow session carries it: the OS, the CPU with its
  threads, the memory, the power mode and whether it ran on battery or
  battery saver; the GPUs; and termapy's version, Python's version and
  build, the terminal, and the columns and rows of the screen it drew on.
  A fact not read on this OS is left out. `--json` gives them as `machine`,
  each fact typed. They never name the machine or its user, and where the
  machine's facts are withheld (MCP without `TERMAPY_MCP_HOST_INFO=1`) the
  rows show without them.

## 5. Non-functional (NFR)

No rows yet. See §7 for how areas join this file.

## 6. Out of scope (today)

- A scripting language: a `.run` file stays a list of lines run in order.
- Containment: termapy limits its own commands, but it is not a sandbox
  against code that runs as you.
- Several people in one session.

## 7. Working with this spec

The point of the ids is **traceability**: each requirement can be tied to a
test.

- **Ids are stable mnemonics, not numbers.** `REC-REPLAY` always means "a
  recording runs again as you ran it". A new requirement gets a new mnemonic,
  and nothing is renumbered.
- **Tag the test with the id.** termapy uses its one traceability marker,
  `@pytest.mark.rule("REC-REPLAY")`, which also tags the rules of
  [docs/rules.md](docs/rules.md). Collection refuses a marker that names no
  row, and `uv run pytest --rule REC-REPLAY` runs one requirement's tests.
- **Test through the consumer.** A test of something another part reads
  writes it, then reads it back with that part. A recording is replayed, a
  saved config is loaded, and a capture file is read.
- **Spec first.** For a change in behavior, edit the requirement here first.
  Then change the code, then add or adjust the test, all in the same commit.
- **Rules serve requirements.** A rule in [docs/rules.md](docs/rules.md)
  that keeps a promise made here ends its statement with "Serves `ENV-OS`."
  The matrix lists those rules beside each requirement. A change that breaks
  a rule's guard then names the promise at risk. For example,
  `cross-platform-stack` fails if Textual stops being a dependency.
- **Keep it user-facing.** Thresholds, algorithms and file formats live in the
  code and in `docs/rules.md`. A requirement names them and does not copy
  them.
- **Audit.** `tests/test_spec_traceability.py` fails when a requirement has no
  test and no stated reason in its `UNTESTED` table. It also fails when
  `TRACEABILITY.md`, the generated matrix, is stale.
- **termapy predates this file.** It was well along before its behavior was
  written down, so most areas have no rows yet. An area gets its rows when it
  is next changed, risky areas first: files that termapy reads back, and lines
  sent to the device.
- **A work in progress.** This process is new here, and it can change. It is
  the owner's proposed practice for a small team that builds with AI. Each
  project keeps the same documents: a user spec, the implementation rules,
  the decisions and the style guides. A project made of projects keeps the
  same set. It adds an interface document that says how its parts fit
  together, also as tagged requirements.
