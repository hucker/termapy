# Firmware

> **Status: prototype.** This is new and incomplete: its commands, files and behavior may change or be removed in any release.

termapy ships the device-side sources a monitor compiles in to speak its
protocols. So getting them is one command, not a trip to the repository.
`/firmware` lists what ships. `.copy` writes it into the config's `firmware/`
folder, which has the file commands every data folder has.

| Target    | Language | Files                                    | Guide                                   |
| --------- | -------- | ---------------------------------------- | --------------------------------------- |
| `mem`     | C        | `termapy_mem.c`, `termapy_mem.h`         | [Memory](memory.md#the-wire-spec)       |
| `json`    | C        | `termapy_json.c`, `termapy_json.h`       | [JSON integration](firmware-json.md)    |
| `monitor` | C        | `termapy_monitor.c`, `termapy_monitor.h` | [Boards](boards.md#arduino-starters)    |

`mem` and `json` drop into a monitor you already have. `monitor` is a
whole one for a device that has none. It has these, on top of `json` (and
`mem` for the MEM commands):

- a table of commands with one-line help
- `help`
- `info`, with the facts the device gives `TermapyMonitor_SetInfo`, then
  its build ([Boards](boards.md#what-a-board-is-and-runs))
- `json on|off`
- JSON requests
- `reset soft|hard`, with the restarts the device gives
  `TermapyMonitor_SetResets`
- `build` and `profile`, with the build id, revision, date and profile the
  device gives `TermapyMonitor_SetBuild`
  ([Boards](boards.md#which-build-a-board-runs))

`monitor` is the C twin of the monitor the MicroPython board starters run,
on the same wire. The Arduino board starters are built on it.

```text
/firmware                              what ships: target, language, files, size (same as /firmware.lib)
/firmware.copy                         every module of the shipped language into the config's firmware/
/firmware.copy lang=c                  the same, naming the language
/firmware.copy mem folder=fw           one module into fw/ under the config's folder, created if missing
/firmware.lib.show json                open the shipped termapy_json.c in the system viewer
/firmware.lib.dump mem termapy_mem.h   print one shipped file to the terminal
/firmware.list                         the copies in this config's firmware/, newest first
/firmware.edit termapy_mem.c           open a copy in the system editor (also /edit.firmware)
/firmware.show, .dump, .rename, .delete   the folder's file commands, as /run has for run/
```

What ships is `/firmware.lib`. It is the noun beside the folder, as
`/dev.lib` is beside `dev/`. So the plain verbs (`.list`, `.show`, `.dump`)
always mean this config's own files ([per-folder file commands](commands.md#per-folder-file-commands)).

A module's files follow its language. In C a module is a `.c` and its
`.h`, so `mem` is `termapy_mem.c` and `termapy_mem.h`. A language with one
file per module ships one file.

Like everything termapy writes for a config, the copy lands in that
config's folder. By default it goes in the config's `firmware/`. A relative
`folder=` is under the config's folder too, never wherever termapy was
started. An absolute `folder=` puts it in your firmware project instead;
over MCP that needs host-wide file access. The reply names the full path.

`.copy` never overwrites. A file already in the folder fails the whole copy
before anything is written. So a module you have edited stays yours.
`lang=` names the language when the sources ship in several. Today
everything ships in C, so it is never needed.

Over MCP, `/firmware.lib.dump` is how an agent reads a shipped source, and
`/firmware.dump` a copied one. The file's text is the command's value.

Each module is strict C99 with no dependency beyond the standard headers.
The suite compiles each against a host harness (`tests/test_firmware_mem.py`,
`tests/test_firmware_json.py`, `tests/test_firmware_monitor.py`). So the
shipped source is the tested source. The monitor's tests also run every
line through the MicroPython monitor and require the same bytes back.
