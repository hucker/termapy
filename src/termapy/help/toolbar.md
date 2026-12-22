# Toolbar and shortcuts

## Title bar buttons

The title bar holds these buttons, with the config name in the center:

| Button          | Position    | Action                                          |
| --------------- | ----------- | ----------------------------------------------- |
| **Help**        | Top-left    | Open this help guide                            |
| **Cfg**         | Top-left    | Load / Edit / Explorer (Finder, Files) / New / Rename / Delete a config |
| **Run**         | Top-left    | Run / Edit / New / Rename / Delete a script     |
| **Proto**       | Top-left    | Run / Debug / Edit / New / Rename / Delete a .pro script |
| **Update**      | Top-left    | Appears only when the weekly check finds a newer termapy on PyPI ([turn it off](installation.md#the-update-check)) |
| **Config name** | Center      | Click to edit the currently-loaded config       |
| **Port name**   | Top-right   | Click to open the serial port picker            |
| **Status**      | Far-right   | Green Connected or red Disconnected; click to connect or disconnect |
| **X**           | Corner (OS) | Red — close the connection and quit             |

**Help** and `/help.open` open this guide in your browser. A small help server
on this machine serves it. The server keeps running after termapy exits, so an
open help tab keeps working. One server serves every termapy that asks. It
stops after an hour without use, or when you run `/app.stop help`.

The **X** is at the top left on macOS and Linux, and at the top right on
Windows, as each platform places its window controls. To hide Cfg, Run or Proto
for a config, set `cfg_enabled`, `run_enabled` or `proto_enabled` to false.

A bare command does what its button does: `/cfg`, `/run`, `/proto`, and
`/port` for the port name. The CLI has no pickers, so there a bare command runs
the matching `.list` instead.

The Cfg, Run and Proto pickers list files newest first, with size and age
columns under a header row. Run also shows each script's title, Proto each test's `name`, and Cfg
each config's port, baud rate and title. The highlighted file's full path shows
at the top right. Click it to show the file in Explorer (Finder on macOS, the
folder on Linux). In the Cfg picker, click it to open the config folder.

Hover over the config, port or status button to see a tooltip with the current
settings and the chip information. Each hover reads the ports again. So when you
plug in or remove a board, the next hover shows it.

![Port button tooltip with chip info](img/doc_33_port_tooltip.png)

### Port picker

To open the port picker, click the port name, or pick **Select Port** in the
command palette. The picker lists every connected serial
port with its USB chip. The list refreshes about once a second, so a device you
plug in or unplug shows without reopening the picker. To find which port
belongs to which device, unplug the device and see which port goes.

[Serial ports](ports.md) covers the port picker in full, with `/port.info`,
`/port.chip`, `termapy --info` and the other serial-port diagnostics.

## Toolbar buttons

The bottom bar holds these buttons. Some show only in the condition the table
gives:

![Title bar and toolbar](img/doc_16_toolbar.svg)

| Button      | When Visible                 | Action                                          |
| ----------- | ---------------------------- | ----------------------------------------------- |
| **/**       | Always                       | Show REPL command picker (filters as you type)  |
| **\<Rec\>** | `record_enabled` (default)   | Record typed commands to a .run script          |
| **DTR 0/1** | `flow_control` is `"manual"` | Toggle the DTR line: runs `/port.dtr toggle`    |
| **RTS 0/1** | `flow_control` is `"manual"` | Toggle the RTS line: runs `/port.rts toggle`    |
| **Break**   | `flow_control` is `"manual"` | Send a 250ms break: runs `/port.break`          |
| **Custom**  | `custom_buttons` enabled     | Your own buttons; `custom_buttons_side` can move them to a column, as in the demo |
| **Log**     | Always                       | Open the session log in your editor             |
| **SS**      | Always                       | Open the screenshot folder                      |
| **Cap**     | Always                       | Open the cap/ folder                            |
| **^ v x**   | While `/find` is active      | Previous / next match, close the find bar       |

DTR and RTS show each line's level, as bare `/port.dtr` and `/port.rts` report
it. The buttons update after every command, and when the port connects or
disconnects. `-` means that no port is open. Each tooltip says the level now
and the level a click sets.

Some sessions have no desktop to open things on: over SSH, or in a `--web` tab
served to the network. There, three buttons print in the log window instead.
**Log** prints the
session log's newest lines, and **SS** and **Cap** list their folders. Bare
`/log`, `/ss` and `/cap` do what the three buttons do, either way. `/help
<cmd>` states a command's bare form in its SYNOPSIS.

To pick and run a script, click **Run** in the title bar, or type `/run`. To
quit, click the red **X** in the title bar, or press Ctrl+Q.

## Keyboard shortcuts

| Key                    | Action                                              |
| ---------------------- | --------------------------------------------------- |
| **Ctrl+Q**             | Quit (also dismisses any open dialog)               |
| **Escape**             | Stop, close; clear prompt; empty: Esc to the device |
| **F1**–**F4**          | Help / Cfg / Run / Proto (same as the buttons)      |
| **F10**                | Edit the current config                             |
| **Ctrl+Shift+1**–**5** | Same four, plus Edit Config on **5**                |
| **Ctrl+P** / **Alt+P** | Open command palette                                |
| **Ctrl+S** / **Alt+S** | Save SVG screenshot (runs `/ss.svg`)                |
| **Ctrl+T** / **Alt+T** | Save text screenshot (runs `/ss.txt`)               |
| **Ctrl+C** / **Cmd+C** | Copy the selection; with none, Ctrl-C to the device |
| **Ctrl+D**             | On an empty prompt, send Ctrl-D to the device       |
| **Ctrl+Z**             | On an empty prompt, send Ctrl-Z to the device       |
| **Ctrl+V** / **Cmd+V** | Paste into the prompt; several lines are all sent   |
| **Ctrl+A**             | Select all output text (click the output first)     |
| **Shift+Up**           | Select output from the newest line, from the prompt |
| **Shift+arrows**       | Grow or shrink an output selection                  |
| **Up/Down**            | Cycle through command history                       |
| **Right**              | Accept type-ahead suggestion                        |

VS Code's integrated terminal takes some F-keys and Ctrl chords for itself.
There, use the `Ctrl+Shift+digit` and `Alt+letter` aliases.

To clear the screen, type `/cls`, or pick Clear Screen in the palette. To open
the screenshot folder, click **SS**, or type `/ss.explore`.

## Pasting several lines

When you paste several lines into the prompt, termapy sends them one after
another, as if you typed each line and pressed Enter. TeraTerm does the same.

- A device line goes as pasted, indentation and all.
- A blank line sends a bare line ending.
- A line that starts with `/` runs as a command, so a pasted script works too.

Each line goes `multiline_paste_delay_ms` after the one before it (10 by
default, as in TeraTerm), so the device has time to take it. **Escape** stops
the rest.

A line that fails prints its error, and the next line runs, as in a `.run`
script. So a pasted test can check error replies too. With the port closed,
termapy refuses each pasted device line.

When a pasted line connects the port, the lines after it wait for the
on-connect commands to finish. So they never reach the device before that
setup.

A one-line paste lands in the prompt for you to edit. To paste only the first
line of a block, set `multiline_paste` to `false`.

A **transcript** is text copied from the output pane. When you paste one,
termapy asks before it runs anything. termapy knows the prompt it puts before
each command it echoes (`esp32s3>` and a space, from `echo_fmt`). It lists the
lines that start with that prompt, with the prompt taken off. **Yes** runs only
those lines and skips the output between them, so the output never goes to the
device. **Cancel** or **Escape** runs none of it, so a transcript left in the
clipboard by accident does no harm.

A transcript of a `/run` also holds the lines the script sent, with the same
prompt. **Yes** would send them a second time, after the `/run` itself. The
list shows them, so you see this before anything runs.

termapy knows only the current config's prompt. A transcript from another
config pastes as plain lines. This is best effort: a command wider than the
window copies as wrapped lines, and only its first line runs. Paste a long
command by itself.

## Copying text

To copy text, drag across the main output window to select it. Then press
**Ctrl+C** (**Cmd+C** on macOS). The copy is the text as shown: wrapped lines
and table rules stay, and colors go. To select everything, click the window.
Then press **Ctrl+A**.

The copy goes through the terminal's OSC 52 channel. So it reaches the
clipboard of the machine your terminal runs on, also over SSH. Terminals limit
the size of one copy, and cut a larger copy short without a warning. The
session log holds the whole session. A few older terminals do not support OSC
52. If the copy does nothing, hold **Shift** (**Alt** in some terminals) while
you drag. This uses your terminal's own selection.

With nothing selected, **Ctrl+C** goes to the device, as in any terminal:
termapy sends Ctrl-C (byte 03), which stops a running MicroPython program. On
an empty prompt, **Ctrl+D** sends Ctrl-D, and **Ctrl+Z** sends Ctrl-Z, which an
AT modem takes to send an SMS. With nothing running, **Escape** clears the
prompt. On an empty prompt, it sends Esc. To keep these keys for termapy, run
`/term.control_keys off` for the session, or set `"control_keys": false` in the
config file. `/term.ctrl` sends any control character from a script or the
CLI.

The keyboard selects too. From the prompt, **Shift+Up** selects the newest
output line, and each further press grows the selection one line up. In the
output window, these keys move the end of the selection:

- **Shift** and an arrow key: one character or one line.
- **Shift+Home** and **Shift+End**: to the start or the end of the line.
- **Shift+PageUp** and **Shift+PageDown**: one page.

The selection starts where you last clicked, or extends a selection you
dragged. While text is selected, the window stops following new output, so the
selection stays in place. When the selection ends, the window catches up.
**Escape** clears the selection and moves you to the prompt. Typing a character
does the same, and types the character there.

## Command palette

To open the command palette, press **Ctrl+P**. If your terminal takes Ctrl+P
for itself, as VS Code's integrated terminal does, press **Alt+P**.

The palette drops down from the top center of the window, as in VS Code. It
filters as you type, with fuzzy matching. With nothing typed, it lists the
commands you used most recently.

![Command palette](img/doc_20_palette.svg)

Some of its commands:

- Help
- Find in scrollback / Grep scrollback / Search command help
- Select Port
- Connect / Disconnect
- Edit, Load, or Create a Config
- Load Run Script
- View / Delete Log File
- Clear Screen
- Save SVG / PNG / Text Screenshot
- Open Screenshot Folder
- Open Captures Folder
- Show Newest Screenshot
- Show Newest Text Capture
- Exit
