# Custom buttons

Add custom buttons to the toolbar by configuring `custom_buttons`
in your JSON config. Each button can send serial commands, run REPL commands,
or execute scripts. The defaults have five buttons:

- **Info**, which runs `/cfg.info`
- **Baud** (`/port.baud_rate cycle`)
- **EOL** (`/term.eol cycle`)
- **Echo** (`/term.echo toggle`)
- **Color** (`/term.color toggle`)

The last four are one for each setting you change most, and each shows its
value.

A config that termapy creates from any of these turns on Info, EOL, Echo and
Color, in a column on the right of the output:

- the New Config dialog
- `/cfg.new`
- `--new`
- a board starter
- a port's first open (a [scratch config](getting-started.md#scratch-configs-just-a-port))

Such a config leaves Baud off until you enable it.

Edit the buttons, enable them, or add more entries.

Each button object has these fields:

| Field     | Description                                   |
| --------- | --------------------------------------------- |
| `enabled` | `true` to show the button, `false` to hide it |
| `name`    | Label displayed on the button; see `{value}`  |
| `command` | Command to execute when clicked               |
| `tooltip` | Hover text for the button                     |

## Example

```json
"custom_buttons": [
    {
        "enabled": true,
        "name": "Info",
        "command": "/cfg.info",
        "tooltip": "Project info"
    },
    {
        "enabled": true,
        "name": "Reset",
        "command": "ATZ",
        "tooltip": "Send ATZ reset"
    },
    {
        "enabled": false,
        "name": "Btn3",
        "command": "",
        "tooltip": "Custom button 3"
    }
]
```

From the prompt, `/cfg custom_buttons` shows the list as JSON.
`/cfg custom_buttons [...]` replaces the list for the session with the JSON
that follows. `/cfg.save` keeps it.

## Command format

- Plain text is sent to the serial device (e.g. `"ATZ"`)
- Commands starting with `/` run as REPL commands (e.g. `"/run test.run"`)
- `{prefix}` at the start of a command stands for the config's `cmd_prefix`, so a button
  keeps working when the prefix is not `/`. The shipped Info button is `"{prefix}cfg.info"`
- A button runs one command, as written. For several, put them in a `.run` file
  and have the button run it: `"/run setup"`. The file can mix device lines,
  `/delay 500ms` and other commands. A command holding a line break does not
  run, and the load warning names the button
- A setting's `toggle` or `cycle` makes a one-click switch: `"/term.hex toggle"` flips
  hex display, and `"/term.output cycle"` steps through the output levels

## Showing a setting

`{value}` in a button's name shows the setting its command toggles or cycles:

```json
{
    "enabled": true,
    "name": "Timestamps {value}",
    "command": "{prefix}term.timestamps toggle",
    "tooltip": "Timestamps on received lines"
}
```

The button reads `Timestamps off`, and a click turns it into `Timestamps on*`.
The value is what the bare command answers (`/term.timestamps` answers `off`).
termapy reads it again after every command, so a change typed or made by a
script shows too. The `*` means the session changed the setting and the config
file still has its old value. Opening the config editor offers to save it
([Configuration](config.md)). `{value}` needs a command that toggles or cycles
a setting. On any other command, the config load warns and the button shows
`-`. The button also shows `-` when the setting has nothing to give.

The tooltip says the same value, so the name never has to mean two things.
Under the button's own tooltip and a rule, it adds what the setting is now and
what a click sets it to, each in its own color:

```text
Timestamps on received lines
────────────────────────────
  Now  off
Click  on
```

A cycle's Click line names the value it steps to, such as `lf` after `cr` on
the EOL button. A setting the session changed says `(not saved)` after its
value. With no port open, the Now line says
`Disconnected.` and there is no Click line.

## What a click runs

Every other button's tooltip says what a click runs, in the same layout. The
Click line is the command. A command marked destructive says so beside it.
Under it, each config key the command reads shows its value:

```text
Restart the device's program
────────────────────────────
     Click  /port.reset.soft  (destructive)
reset_soft  AT+RESET
```

When the command or a key's value runs a `.run` file, the script's title and
command count are listed under it, then its first five commands. A longer
script ends with a line that names its file, to open from Run (F3):

```text
Run every demo check
────────────────────
Click  /run smoke_test
         Smoke Test: 47 commands
         /print === Demo smoke test started {starttime} ===
         /cls
         AT+HELP
         /delay 500ms
         /ss.svg s{seq2+}_{seq1+}_help
         42 more: open smoke_test.run from Run (F3)
```

The tooltip is built each time the mouse enters the
button, from the config and the script. So it shows an edit at once, and it
never sends anything to the device.

## Placement

`custom_buttons_side` sets where the buttons go:

| Value              | Placement                                                 |
| ------------------ | --------------------------------------------------------- |
| `bottom` (default) | In the bottom bar, between the hardware buttons and Log   |
| `left`             | A column on the left edge of the output                   |
| `right`            | A column on the right edge of the output                  |

The bottom bar fits only a few buttons. A column stacks them with a blank
row above each, and scrolls when there are more than fit. The column is as
wide as the longest name, up to 24 columns. `/cfg custom_buttons_side right`
moves the buttons for the session. The config editor saves the setting.

In the bottom bar, a small gap separates the custom buttons from the hardware
buttons and the system buttons (Log, SS, Cap). The demo config puts its eight
buttons in a column on the right:

![The demo's custom buttons in a column on the right](img/doc_16_toolbar.svg)
