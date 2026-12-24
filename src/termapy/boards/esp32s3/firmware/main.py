"""termapy's starter monitor for an ESP32-S3 DevKitC-1 running MicroPython.

One command per line over USB serial, ended by CR, LF or both, on either
USB port: the chip's own USB (the one termapy's config connects to, by its
serial number) and the USB-to-UART port.  It runs on the board, not in
termapy: copy it, termapy_json.py and termapy_mem.py to the board, and
MicroPython starts it at every power-up.  Ctrl-C in a terminal stops it and returns to the
MicroPython prompt; Ctrl-D restarts it.

The commands are the decorated handlers below, each with a one-line help.
The monitor adds its own: ``help`` lists every command with its help line,
``info`` says what the board is and runs (the facts in ``main()``),
``json {on|off}`` switches the reply framing, ``reset soft|hard`` restarts
the board, and ``build`` and ``profile`` answer what termapy_build.py gives.
A new command is a handler with an ``@commands.command(name, help)`` line.
termapy_mem.py adds the MEM commands that termapy's /mem.* speaks.

``objects={"machine": machine}`` puts MicroPython's machine module on the
link with no handler written: ``machine`` lists its names, and
``machine.<name> {values}`` reads or calls one, found by attribute on the
board: ``machine.freq``, or ``machine.Pin.value 2`` for ``Pin(2).value()``.
Nothing is evaluated as Python.  A project adds its own objects to the same
dict.

The board runs asyncio: the monitor is one task, ``monitor.run()``, and the
project's own tasks start beside it in ``main()``.  A project with a super
loop of its own calls ``monitor.poll()`` on every pass instead.

termapy_json.py is the monitor every MicroPython starter shares: in text
framing a reply is the value and a failure ``ERR <reason>``; in JSON framing
each reply is one JSON-RPC response line, and a ``{...}`` request line
switches to it by itself.  termapy's ESP32-S3 profile describes these
commands, so they show in /help and reach an MCP agent as typed tools.
"""

import asyncio

import esp32
import machine
import neopixel
from termapy_json import CommandError, CommandSet, Monitor, int_arg, on_off_arg, runtime_facts
from termapy_mem import direct

# The build id, revision, date and profile termapy writes beside this file,
# for build, profile and the ready line; a board copied without
# termapy_build.py answers that it has none.
try:
    from termapy_build import BUILD, DATE, PROFILE, REV
except ImportError:
    BUILD = REV = DATE = PROFILE = None

# This firmware, as info names it: the starter's name until a project
# renames it.  Its version and date are termapy_build.py's REV and DATE.
FIRMWARE = "esp32s3"

# The DevKitC-1's addressable RGB LED, "driven by GPIO48" (Espressif's
# ESP32-S3-DevKitC-1 v1.0 user guide); one pixel, a red, a green and a
# blue LED in one package, each with its own level from 0 to 255.
pixel = neopixel.NeoPixel(machine.Pin(48, machine.Pin.OUT), 1)
# The LED keeps its last color through a reset; start it dark, matching the buffer.
pixel.write()

# led on sets the red, green and blue LEDs all to this level: a dim white.
ON_LEVEL = 32

commands = CommandSet()


@commands.command("led", "the RGB LED on, a dim white, or off: led on|off|1|0; bare led reads")
def cmd_led(args):
    if len(args) > 1:
        raise CommandError("usage: led {on|off|1|0}")
    if args:
        level = ON_LEVEL if on_off_arg(args[0], "state") else 0
        pixel[0] = (level, level, level)
        pixel.write()
    return "on" if any(pixel[0]) else "off"


@commands.command(
    "led_rgb",
    "the RGB LED's levels: led_rgb <r> <g> <b>, 0-255 each, decimal or 0x hex; bare led_rgb reads",
)
def cmd_led_rgb(args):
    if len(args) not in (0, 3):
        raise CommandError("usage: led_rgb {<r> <g> <b>}")
    if args:
        # Every level is read before any is set, so a bad one changes nothing.
        pixel[0] = tuple(int_arg(word, "level", 0, 255) for word in args)
        pixel.write()
    return list(pixel[0])


@commands.command("temp", "the on-chip temperature in degrees C")
def cmd_temp(args):
    # The chip's own sensor, whole degrees C.
    return esp32.mcu_temperature()


def unique_id():
    """The chip's unique ID in hex, as id and info answer it."""
    return "".join(f"{byte:02X}" for byte in machine.unique_id())


@commands.command("id", "the chip's unique ID in hex, its factory MAC address")
def cmd_id(args):
    return unique_id()


async def main():
    # What info answers, in this order: the hardware, the language it runs,
    # this firmware; the monitor adds its version, date and build.
    info = (
        (
            ("board", "ESP32-S3 DevKitC-1"),
            ("chip", "ESP32-S3"),
            ("id", unique_id()),
            ("cpu_mhz", machine.freq() // 1000000),
        )
        + runtime_facts()
        + (("firmware", FIRMWARE),)
    )
    # The MEM commands for termapy's /mem.*: pure reads and writes of any address.
    # termapy checks addresses against the part's JSON; this board's own rules,
    # if it needs any, are a guard(addr, count, write) passed to direct().
    # objects: machine is answered by name, machine.<name> {values} found by attribute.
    monitor = Monitor(
        commands.table,
        native=direct().commands(),
        objects={"machine": machine},
        build=BUILD,
        rev=REV,
        date=DATE,
        profile=PROFILE,
        info=info,
    )
    # The line termapy waits for after a reset, to know the board is up.
    monitor.ready("ESP32-S3 DevKitC-1")
    # The project's own tasks start here, beside the monitor's:
    # asyncio.create_task(my_task())
    await monitor.run()


asyncio.run(main())
