# Serial throughput

The measurements behind the speed summary in [Serial ports](../../src/termapy/help/ports.md#when-you-need-to-know-how-fast-termapy-keeps-up); `scripts/throughput.py` produces these numbers.

## When you need to know how fast termapy keeps up

Two answers, measured on the rig described at the end of this section:

- **Commands and replies: any baud the adapter supports.**  Of 300 replies
  of 1 KB per layer at each baud from 115200 to 2 Mbaud, termapy's reader
  and the CLI received every one intact, and the TUI all but one, at
  2 Mbaud.  A reply arrived in its time on the wire plus about 16 ms.  The
  16 ms is the adapter's, since bare pyserial shows it too: most likely the
  FTDI latency timer described above, whose default is 16 ms.  The TUI
  adds 5-15 ms to put the reply on screen.
- **Large dumps: 100% intact up to 460800 on this adapter.**  At 230400
  and 460800, 2 MB through each of termapy's layers lost nothing.  From
  600000 up, the adapter loses a few lines in tens of thousands, at random,
  and at 2 Mbaud it loses some in every run.  Bare pyserial loses them
  too, often the most, so the loss happens before termapy sees the bytes.

**Commands and replies.**  300 replies of 1 KB, each sent only after the
previous one had fully arrived, as a command-and-answer session runs:

| Baud | Reply on the wire | Replies intact: reader, CLI, TUI | Typical reply time: reader, TUI |
| --- | --- | --- | --- |
| 115200 | 89 ms | 300, 300, 300 | 103 ms, 115 ms |
| 230400 | 44 ms | 300, 300, 300 | 62 ms, 72 ms |
| 460800 | 22 ms | 300, 300, 300 | 38 ms, 47 ms |
| 921600 | 11 ms | 300, 300, 300 | 28 ms, 33 ms |
| 2 Mbaud | 5 ms | 300, 300, 299 | 22 ms, 27 ms |

The one damaged reply, in the TUI at 2 Mbaud, is the adapter loss
described below; bare pyserial lost one reply at 460800 the same way.
Now and then, about one reply in a few hundred, the TUI took up to 0.8 s:
a stall on its main thread mid-session, not yet explained.  The reader's
slowest reply was within 10 ms of its typical.

**Large dumps.**  2 MB of numbered 64-byte lines (32768 of them) per layer,
sent at full line rate, the worst case of a device dumping a buffer.  Lines
lost:

| Baud | Bare pyserial | Reader | CLI | TUI | TUI behind at the end |
| --- | --- | --- | --- | --- | --- |
| 230400 | 0 | 0 | 0 | 0 | 0.4 s |
| 460800 | 0 | 0 | 0 | 0 | 3.0 s |
| 600000 | 3 | 0 | 0 | 0 | 3.3 s |
| 750000 | 45 | 0 | 8 | 0 | 4.0 s |
| 921600 | 0 | 0 | 0 | 0 | 4.2 s |
| 2 Mbaud | 322 | 12 | 4 | 44 | 4.6 s |

The losses are random: 921600 lost nothing in this sweep, and in shorter
runs before it lost up to 81 lines in 8 s.  Across every run at 460800 and
below, about 16 MB through termapy's layers lost nothing.  These runs sent
the stream as 4 KB writes; the same adapter sending 192-byte writes lost
nothing at any of these rates (see "Large sends go out in pieces" below).
If every byte of a fast link matters, use hardware flow control or a block
protocol that acknowledges and retransmits, `/xfer.xmodem` or
`/xfer.ymodem` (`/xfer.zmodem` detects a lost byte by CRC but does not
retransmit): termapy cannot recover bytes the adapter never delivered.

**What the layers mean for you:**

- The reader (what the MCP server uses) and the CLI kept pace with the line
  at every baud.  The session log, captures, `/expect` and an MCP agent get
  every byte that reaches the PC.
- The TUI keeps every line but its pane can fall behind: 0.4 s after 2 MB at
  230400, 3-5 s at 460800 and up.  In the TUI the session log, `/cap.text`
  and `/expect` ride with the pane, so they trail by the same.  `/cap.bin`
  and `/cap.struct` never go through the display.  On Python 3.15's
  free-threaded build the pane kept up far better: 0.2 s behind after 8 s
  at 921600, against 0.9 s with the GIL.
- The CLI prints on the reader thread.  A terminal window slower than the
  stream backs up into the driver's buffer and loses bytes once it is full;
  these runs printed into nothing, so the terminal's own speed is not in
  them.

### Large sends go out in pieces

termapy hands anything longer than 192 bytes to the driver in 192-byte
pieces, back to back (`tx_chunking`, on by default).  It helps large,
high-speed transfers arrive intact.  termapy's own hardware test sends
16 KB this way at 921600 and requires every line back; the megabyte
streams below are measurements, not tests, since a serial session is
commands and replies with the odd kilobyte transfer.  Measured 2026-11-10 on the same rig:
2 MB streams sent as 4 KB writes, the way a program usually writes, against
the same streams sent as 192-byte writes, lines lost of 32768 in bare
pyserial, termapy's reader and the CLI:

| Baud | 4 KB writes, two runs | 192-byte writes | Line rate kept, 192-byte writes |
| --- | --- | --- | --- |
| 750000 | 21 / 1 / 64, then 1 / 18 / 73 | 0 / 0 / 1 | 99% |
| 921600 | 61 / 31 / 0, then 24 / 52 / 2 | 0 / 0 / 0 | 99% |
| 2 Mbaud | 1 / 120 / 29, then 0 / 8 / 2 | 0 / 0 / 0 | 97% |

The one loss with 192-byte writes was the tail of a write, on the sending
side.  384-byte writes still lost a few lines; 4 KB writes with a 2 ms pause
after each lost as many as without; a pause after each 192-byte piece
changed nothing, so there is none.  192 is half the FT232R's 384-byte FIFO.
The same stream crossed the wire at the same rate either way, so what
changed is how the adapter's driver handled the writes, not what the
receiver could take.  A device sending into termapy writes its own way;
whether a receive-only link loses anything at these rates is not measured
here.  `tx_chunking` off (`/cfg tx_chunking off` for the session, then
`/cfg.save` to keep it) sends each write whole, as before.

**How it was measured.**  A USB adapter with TX jumpered to RX, so every
byte sent comes back, and four layers each on a fresh connection: bare
pyserial (the adapter and driver ceiling), termapy's reader, the CLI and
the headless TUI.  Every line is numbered and checked on arrival.  Each
layer is also timed from the first byte sent to the last line it took in:
the jumper delivers at most the line rate, so a layer that keeps pace
finishes with the wire, and a slow one finishes late by its backlog, long
before a buffer overflows.  Dumps run for seconds because the driver
buffer termapy asks for holds about 2.8 s at 921600: a short burst cannot
tell a slow reader from a fast one.  A loopback is the harder case: it
sends every byte it receives, so each "reply" was sent as 1 KB rather than
a short command, and the adapter sends and receives at full rate at once,
which a device answering you does not do.  A device may well do better.

**The rig**, 2026-11-06: an FTDI FT232R adapter with TX wired to RX, flow
control off, FTDI driver 2.12.36.20; a Dell XPS 13 9310 2-in-1, Intel Core
i7-1165G7 (4 cores, 8 threads), 16 GB, Windows 11 Pro build 26200; Python
3.14.2 with the GIL (and 3.15.0 free-threaded for the one comparison
above); termapy 0.79.0 plus the changes on main since, its bundled pyserial
3.5, Textual 8.2.8; the headless TUI at 160x48.  The adapter, as
`termapy --info COM7` reported it:

```text
  COM7
  Description  : USB Serial Port (COM7)
  Manufacturer : FTDI
  Vendor       : FTDI
  Product      : FT232R USB UART
  Serial #     : BG03U7VTA
  Location     : 1-8.2.3
  VID:PID      : 0403:6001
  Model        : FTDI FT232R / FT245R
  USB Speed    : USB Full-Speed (1 ms min latency)
  Driver       : FTSER2K
  Latency Timer: n/a (Windows - check Device Manager)
  Max Baud     : 3,000,000 baud
  Permissions  : n/a
  In Use       : no
```

To repeat it from a source checkout, with a jumpered adapter and nothing
else holding it:

```sh
uv run python scripts/throughput.py --mode repl --custom-baud --baud 115200,230400,460800,921600,2000000
uv run python scripts/throughput.py --kb 2048 --custom-baud --baud 230400,460800,600000,750000,921600,2000000
```

`--custom-baud` allows 600000, 750000 and 2 Mbaud, which are off the standard
list, as a config's `custom_baud` does.

It refuses to send unless the port echoes a probe, so it never sends into a
device.
