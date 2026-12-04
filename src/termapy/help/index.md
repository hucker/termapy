# Termapy help

Welcome to `termapy`, a TUI serial terminal with scripting, protocol testing, and data capture.

![Termapy TUI](img/doc_01_main_tui.svg)

## Start

- [Installation](installation.md): requirements, install with uv or pip
- [Demo mode](demo.md): try everything without hardware
- [Getting started](getting-started.md): connect to real hardware, config files, folder layout
- [Toolbar and shortcuts](toolbar.md): buttons, keyboard shortcuts, command palette

## Daily use

- [Configuration](config.md): JSON config, field reference, config management
- [Serial ports](ports.md): picking a port, chip info, USB speed, latency tuning
- [Network ports](network-ports.md): a port on another machine, and sharing this machine's with `termapy --serve`
- [VT100 mode](vt100.md): raw ANSI passthrough for cursor-addressed devices
- [Using with git](using-git.md): version control, team workflow, env vars

## Tools

- [Serial tools](serial-tools.md): `/proto.send` raw bytes with inline delays, hex mode, the CRC catalog, detection and code generation
- [Protocol testing](protocol-testing.md): `.pro` send/expect test scripts, the format-spec language, packet visualizers
- [Data capture](data-capture.md): text and binary capture to files
- [File transfer](file-transfer.md): XMODEM, YMODEM and ZMODEM send and receive over serial

## Your device

- [Dev boards](boards.md): starter projects for real boards, `/board.new pico` and `termapy --board pico`
- [Device help](device-help.md): integrate your device's commands into termapy
- [Authoring profiles](authoring-profiles.md): write the device profile that powers device help and MCP
- [Firmware](firmware.md): the device-side C termapy ships and `/firmware.copy`
- [JSON integration](firmware-json.md): wire the reply envelope into an existing monitor
- [Symbols](symbols.md): named addresses from your linker map, the `/sym` commands and the address grammar
- [Devices](devices.md): a part's registers from its SVD, the part library, and placing a part on your board (`/dev`)
- [Memory](memory.md): `/mem.dump` and `/mem.write` by address or name, the MEM wire spec a device implements

## Automation

- [Variables](variables.md): `$(NAME)` expansion, environment and date/time variables, `$(*NAME)` dereference
- [Scripting](scripting.md): automating command sequences
- [MCP server](mcp-server.md): let an LLM client like Claude drive your device through typed JSON tools

## Extending

- [Custom buttons](custom-buttons.md): adding toolbar buttons
- [Writing plugins](writing-plugins.md): add custom commands with Python

## Reference

- [REPL commands](commands.md): full command reference table
- [Command-line flags](cli.md): `--ports`, `--watch`, `--info`, and friends
- [Environment & compatibility](environment.md): OS, terminal emulators, VS Code quirks, KVM/keyboard gotchas

## About

- [On AI assistance](on-ai-assistance.md): how termapy was built with Claude, and what testing has to do with it
- [Acknowledgments](acknowledgments.md): the open-source projects and authors termapy depends on
