"""Built-in plugin: /credits -- print the acknowledgments page.

The displayed text is embedded as a module-level constant so the
plugin is self-contained at runtime (no markdown read, no help/*.md
files in the wheel).  The string is **generated** from the canonical
source at ``src/termapy/help/acknowledgments.md`` by
``scripts/sync_acknowledgments.py`` and guarded by a test that
re-reads the markdown and asserts equality.  Edit the markdown;
re-run the sync; commit both.  CI fails fast on drift.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from termapy.plugins import CapabilitySet, CmdResult, Command

if TYPE_CHECKING:
    from termapy.plugins import PluginContext


# ── BEGIN GENERATED (sync via scripts/sync_acknowledgments.py) ────────────
# Source: src/termapy/help/acknowledgments.md
# Do not edit this block by hand -- edit the markdown and re-run the sync.
_ACKNOWLEDGMENTS = """# Acknowledgments

Termapy stands on several pieces of other people's work.  A few
deserve explicit thanks.

## reveng (Greg Cook)

Every named CRC algorithm in termapy is defined by the
[**reveng CRC catalog**](https://reveng.sourceforge.io/crc-catalogue/all.htm)
maintained by **Greg Cook** since 1999. The reveng project documents
the polynomial, initial value, reflection, and xor-out parameters for
every standardized CRC in practical use. The catalog covers 100+
algorithms. Each has a canonical `check` value over the ASCII string
`"123456789"`, so anyone can verify an implementation independently.

Without reveng, a tool like termapy would have had to reconstruct the
CRC literature from datasheets one protocol at a time. Instead,
users get the full set correct on day one. Our test suite
verifies every algorithm against the catalog's published check
values on every commit.

The reveng catalog is published as reference data. Its polynomial
parameters describe well-documented public standards (ITU, NXP, IEEE,
Modbus, Bluetooth SIG, etc.), not original creative work.
[crcglot](https://github.com/hucker/crcglot), the package behind
`/proto.crc`, is a separate Python implementation written independently
of reveng. crcglot uses the catalog's parameter values and check values, and
none of reveng's own source code. The reveng tool itself is written in C
and licensed GPLv3+. For details, see the
[reveng project page](https://reveng.sourceforge.io).

If the `/proto.crc.find` tool identifies the CRC in your packet, it's
because Greg Cook already documented it.

## pyserial

Cross-platform serial I/O is non-trivial. termapy uses
[**pyserial**](https://pyserial.readthedocs.io/) (originally by
**Chris Liechti**, now community-maintained). termapy inherits
pyserial's portability across Windows COM ports, macOS `/dev/cu.*`
devices, Linux `/dev/tty*` devices, and pyserial URLs (`rfc2217://`,
`loop://`, `hwgrep://`).

## Textual and Rich (Will McGugan / Textualize)

The TUI is built on [**Textual**](https://textual.textualize.io/) and
all formatted output goes through [**Rich**](https://rich.readthedocs.io/),
both by **Will McGugan** and the Textualize team. Textual provides
the whole widget / layout / CSS / event-pump model. Rich handles
colors, markup, tables, and the screenshot rendering. Between them,
they're what makes termapy feel modern instead of ncurses-from-1990.

## prompt_toolkit (Jonathan Slenders)

The CLI-mode REPL (history, tab completion, multi-line input,
`patch_stdout` background-thread coordination) is built on
[**prompt_toolkit**](https://python-prompt-toolkit.readthedocs.io/)
by **Jonathan Slenders**.  Every long-running command in CLI mode
renders correctly above the prompt because prompt_toolkit handles
that for us.

## Other runtime dependencies

Termapy would not exist without a long tail of packages from PyPI.
Each one below is a direct runtime dependency declared in
``pyproject.toml``:

<!-- deps:start (generated from src/termapy/credits_data.py by scripts/sync_acknowledgments.py; edit the registry, not this block) -->
- [**pygments**](https://pygments.org/) -- syntax highlighting for the
  in-app TextArea editors (config JSON, proto TOML, run scripts)
  through termapy.highlighting, and the code blocks Rich renders.
- [**packaging**](https://packaging.pypa.io/) -- PEP 440 version
  comparison for the update check, which compares the installed
  termapy against the latest PyPI release.
- [**platformdirs**](https://github.com/platformdirs/platformdirs) --
  cross-platform user state / config directory resolution (community
  fork of the original appdirs by ActiveState).
- [**crcglot**](https://github.com/hucker/crcglot) -- the Python
  engine behind every /proto.crc.* command: computation, detection /
  reversal and multi-language code generation, using the reveng
  catalog's definitions and check values; extracted from termapy into
  its own package.
- [**pyelftools**](https://github.com/eliben/pyelftools) -- reads a
  build's ELF for /sym.import: the symbol table, and each variable's C
  type from its DWARF debug info; public domain.
- [**frist**](https://github.com/hucker/frist) -- the age and duration
  engine behind every "10m ago" and "1.5s" termapy prints: unit
  selection, compact labels and calendar-accurate months, so termapy
  owns only the wording around them.
- [**yesterwind-xyzmodem**](https://github.com/ehwio/yesterwind-xyzmodem)
  -- the pure-Python ZMODEM engine behind /xfer.zmodem; termapy
  supplies the serial transport and the cancel.

Optional extras (`pip install termapy[<extra>]`):

- [**resvg-py**](https://github.com/baseplate-admin/resvg-py) (`png`
  extra) -- Python bindings to the resvg SVG renderer; /ss.png draws
  the screen's SVG into a PNG with it.
- [**mcp**](https://github.com/modelcontextprotocol/python-sdk) (`mcp`
  extra) -- the Model Context Protocol SDK that termapy --mcp is built
  on.
- [**textual-serve**](https://github.com/Textualize/textual-serve)
  (`web` extra) -- serves the TUI to a browser for termapy --web.
<!-- deps:end -->

## Vendored code

Three packages are vendored under ``src/termapy/vendor/`` rather
than being runtime dependencies. For their versions and licenses, see
[vendor/LICENSES.md](https://github.com/hucker/termapy/blob/main/src/termapy/vendor/LICENSES.md).
The three packages are:

- **pyserial** -- vendored because upstream hasn't cut a release
  since November 2020 and we need fixes that only exist in the
  tip.  Chris Liechti (above).
- **xmodem** by **Wijnand Modderman**, **Jeff Quast**, and **Andrew
  Leech** -- the classic XMODEM / XMODEM-CRC / XMODEM-1K protocol
  implementation.
- **ymodem** by **alexwoo** -- the companion YMODEM batch
  implementation (``ordered-set`` dependency replaced with built-in
  ``set()``).

## Shipped font

[**Fira Code**](https://github.com/tonsky/FiraCode) by **the Fira Code
Project Authors** is the font screenshots are drawn in. Its Regular and
Bold faces ship under ``src/termapy/fonts/`` with their SIL Open Font
License (``OFL.txt``). termapy's copies differ from the originals in two
ways: they do not join characters into one symbol, and they are named
Fira Code Plain. ``/ss.png`` draws in them and an ``/ss.svg`` file
carries them, so a screenshot reads the same on every machine.

## Docs and demo

- [**zensical**](https://zensical.org) by **the Zensical team** generates
  the HTML help site from the same Markdown files shipped with the app.
- The demo device nickname [BASSOMATIC-77](https://en.wikipedia.org/wiki/Bass-O-Matic)
  is Dan Aykroyd's, not ours.
"""
# ── END GENERATED ─────────────────────────────────────────────────────────


# ── Handlers ─────────────────────────────────────────────────────────────────
# A handler's docstring is its developer help: /help.dev <command> prints it
# and developer /search indexes it, so keep it true (registry handler-docstring).


def _handler(ctx: PluginContext, args: str) -> CmdResult:
    """Print the acknowledgments / attribution page to the terminal."""
    for line in _ACKNOWLEDGMENTS.splitlines():
        ctx.io.result(line, "dim")
    # Return the full text so scripts can capture/search the credits
    # programmatically (e.g. ``$(CRED) <- /credits.quiet``).
    return CmdResult.ok(value=_ACKNOWLEDGMENTS)


# ── COMMAND (must be at end of file) ──────────────────────────────────────────
COMMAND = Command(
    group="system",
    name="credits",
    help="Print acknowledgments / third-party attributions.",
    long_help=(
        "Prints the acknowledgments page -- every runtime dependency,\n"
        "every vendored package, and the authors behind them.\n"
        "\n"
        "Source of truth: ``src/termapy/help/acknowledgments.md``.\n"
        "The string embedded in this plugin is generated from that\n"
        "file by ``scripts/sync_acknowledgments.py`` and guarded by\n"
        "``tests/test_credits_sync.py``."
    ),
    handler=_handler,
    shows=True,
    needs=CapabilitySet.INTERACTIVE,  # display-only; for human reading
)
