"""Does crcglot's compiled extension run on THIS interpreter?

An environment check, not a re-test of crcglot.  crcglot falls back to
its pure-Python engine whenever its ``_c`` extension cannot load, and
since 0.33.3 it also installs without the extension where no wheel
matches and no C compiler is present.  The fallback gives the same
answers, only far slower, so a green suite cannot tell the two engines
apart, and a new Python version is exactly what breaks a compiled
artifact.  This file asks crcglot which engine it loaded
(``crcglot.backend()``, its public answer) and runs one known vector
through each public entry point the engine serves: one call per code
path, never the catalog.

The boundary: termapy tests the facts it promises (its own outputs)
and the environment it runs in (the installed wheel executes here);
it never enumerates or re-derives crcglot's facts (catalog, languages,
math).  Those are crcglot's own suite.

The engine check FAILS rather than skips on the pure engine: every
platform termapy is developed and tested on receives a wheel, so a
pure engine there is a broken install, not a configuration.  On a
platform with no wheel and no compiler, termapy still works, on the
slower engine, and only this check fails.
"""

from __future__ import annotations

import crcglot

# Modbus, not crc32: the IEEE CRC-32 algorithms route to zlib and would
# never touch the extension.
_ALGORITHM = "crc16-modbus"
_CHECK_INPUT = b"123456789"


class TestCrcglotExtension:
    def test_the_compiled_engine_is_loaded(self):
        """A wheel whose extension does not load fails here, not as a silently slower fallback."""
        actual = crcglot.backend()
        assert actual == "c", (
            "crcglot is on its pure-Python engine: the installed wheel's "
            "extension did not load on this interpreter"
        )

    def test_compute_matches_catalog_check(self):
        """The one-shot entry point reproduces the crc16-modbus catalog check value."""
        expected = crcglot.ALGORITHMS[_ALGORITHM].check
        actual = crcglot.compute(_CHECK_INPUT, _ALGORITHM)
        assert actual == expected, "compute must reproduce the catalog check value"

    def test_crc_stream_matches_catalog_check(self):
        """The streaming entry point carries state across two updates to the catalog check value."""
        # Arrange
        expected = crcglot.ALGORITHMS[_ALGORITHM].check
        stream = crcglot.crc_stream(_ALGORITHM)
        # Act -- two chunks, so the running state crosses a call boundary
        stream.update(_CHECK_INPUT[:4])
        stream.update(_CHECK_INPUT[4:])
        actual = stream.digest()
        # Assert
        assert actual == expected, "the stream must reproduce the catalog check value"
