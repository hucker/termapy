# Capabilities by reason: the MCP row is the MCP policy

A proposal for review, 2026-12-05. Once approved, the entry below goes into
`docs/decisions.md` and the work is one branch.

**Chuck's answers, 2026-12-05:** 1, the nine keys; 2, `manage_files` stays
off under MCP; 3, those commands are left as they are; 5, remove
`network_egress`. Call 4 (WEB served to the network) is a separate decision
and not part of this branch.

**Built on `feat/capabilities-by-reason`.** The entry is in
`docs/decisions.md` as built, which differs from the draft below in three
places:

- `$(env.NAME)` does have a context, so it reads `ctx.capabilities.env_access`.
  `env_flags.env_access_blocked` is gone.
- `/log.delete` (session log plus `interactive`) moved to `manage_files`.
- `/log.start` and `/log.stop` also use `interactive` for an MCP reason ("over
  MCP the log is never stopped"). They are left as they are, with call 3.

## The draft decision entry

> **2026-12-05 — A capability names one reason, and the MCP row is the MCP policy**
>
> Decision 2026-11-03 rested the MCP limits on one capability:
> "`interactive` already means a person at a terminal." It came to mean four
> things:
>
> - a person reading a screen (`/cls`, `/grep`);
> - a person typing (`/run.last`);
> - the MCP limits (`/os`, every rename and delete);
> - reasons nobody wrote down (`/seq`, `/credits`).
>
> With one capability behind every limit, no limit can be relaxed on its own.
> Four more checks go around the table:
>
> - the write guards and `/cfg`'s on-connect keys test `interactive` in code;
> - `/env` reads a process flag;
> - `/os` checks its environment variable in its handler, so `/help` lists
>   `/os` as available when it is switched off.
>
> Chuck: "I'm worried that having a bunch of rules for what can happen in MCP.
> I can see arguments for allowing most features with the exception of
> directly manipulating the tui interface." He named the fix: frontends provide
> the capabilities plugins require, so compatibility is worked out from the
> declarations instead of repeated logic.
>
> **Each capability now has one reason.** `interactive` keeps one: a person at
> the screen. Each MCP limit becomes its own capability: `manage_files`,
> `code_folder_writes`, `on_connect_commands`, `ui_settings`, `os_shell` and
> `env_access`. The TUI and CLI rows grant them and the MCP row withholds them.
> A command or config key declares what it needs, `/help` lists what MCP
> withholds, and relaxing a limit means changing one cell of the row, decided
> in an entry like this one.
>
> **Config keys declare `needs=` the way commands do.** `CfgKey.runs_unasked`
> becomes a need for `on_connect_commands`. The keys only a person's TUI reads
> need `ui_settings`, which settles the question parked on 2026-12-04: an MCP
> client does not change the interface a person will see. `/cfg` checks every
> key the same way.
>
> **What 2026-11-03 decided still holds.** No flag gives MCP any of these
> capabilities except `env_access`, whose opt-in (`TERMAPY_MCP_ENV_ENABLED`)
> already existed. The test that MCP never gains `interactive` becomes a test
> of the row: it lists every capability MCP withholds, so changing that list
> fails until the test changes too. These are still limits on termapy's own
> commands, not containment.

## The capabilities

| Capability | Means | TUI, WEB, CLI | MCP | Declared on |
|---|---|---|---|---|
| `interactive` (narrowed) | a person at the screen | yes | no | `/cls`, `/grep`, `/find`, `/exit`, `/app.tui`, `/app.cli`, `/app.stop`, `/run.last`; the info report written at exit |
| `manage_files` | rename or delete a file, or replace one outside the config's folder | yes | no, no flag | `/cfg.delete`, `/cfg.rename`, every folder's rename and delete, `/board.update`; `guard_file_write`'s outside-the-folder check |
| `code_folder_writes` | write into `plugin/` or `viz/` | yes | no, no flag | `guard_code_folder` (7 call sites) |
| `on_connect_commands` | leave a command a person's session runs at connect | yes | no, no flag | `on_connect_cmd`, `tui_on_connect_cmd`, `cli_on_connect_cmd`; `guard_file_write`'s "would be a config file" check |
| `ui_settings` | change what a person's TUI shows and what its buttons run | yes | no, no flag | the keys under "Your calls", 1 |
| `os_shell` | run a shell command | with `TERMAPY_OS_CMD_ENABLED` | no, no flag | `/os` |
| `env_access` | read the process environment | yes | with `TERMAPY_MCP_ENV_ENABLED` | `/env.*`, and `$(env.NAME)` through the same row |

## What each current check becomes

| Today | Becomes |
|---|---|
| `needs=INTERACTIVE` on `/os`, the renames and deletes, `/board.update` | the capability named for its reason |
| `if self.capabilities.interactive` in `guard_code_folder` (`plugins/handles/fs.py:235`) | reads `code_folder_writes` |
| the same in `guard_file_write` (`fs.py:303`) | reads `manage_files` and `on_connect_commands` |
| `record.runs_unasked and not interactive` (`builtins/commands/cfg.py:177`) | the key's `needs=`, one check for every key |
| `env_access_blocked()` in four `/env` handlers | `needs=` on the commands; `$(env.NAME)` has no context, so it keeps a function, which reads the MCP row's cell |
| `if not OS_CMD_ENABLED` in `/os`'s handler (`os_cmd.py:52`) | the TUI and CLI rows' cell |
| `test_the_mcp_host_is_never_interactive` | a test that lists what the MCP row withholds |

## Your calls

1. **Which keys need `ui_settings`.** These nine are read only by `app.py` or
   `title_bar.py`: `border_color`, `max_lines`, `cfg_enabled`, `run_enabled`,
   `proto_enabled`, `record_enabled`, `config_read_only`,
   `custom_buttons_side` and `custom_buttons`. `custom_buttons` matters most:
   a button runs its command in the person's session when clicked, under a
   label the client chose.
   - Other frontends have keys of the same kind: `cli_prompt` and
     `cli_completion` (CLI), `vt100_hint` (VT100), and `default_ui` (which
     frontend starts).
   - Recommended: the nine. Add the others if "interface" means every
     frontend's.
   - `title` is not one of them: config listings show it in every frontend.
2. **`manage_files` under MCP.** On 2026-11-03 you said "most things with
   rename and delete should be off limits". Recommended: keep it off in this
   branch. Turning it on later is one cell.
3. **Commands whose `interactive` may have no reason.**
   - `/credits`: display only.
   - `/seq`, `/seq.reset`: "script-state primitive".
   - `/demo`, `/demo.force`: write and load the demo config.
   - `/xfer.*`: "long-blocking", but MCP already blocks for `/expect`, and
     a receive writes files.

   Recommended: this branch leaves them as they are, so the only behavior
   change is `ui_settings`. Each can be a one-line change later.
4. **WEB served to the network.** That row copies `interactive` from the TUI,
   so a remote browser with no login can rename and delete, and can run `/os`
   when the variable is set. With the split, each of those is a separate
   cell. This branch keeps them as they are; it is worth deciding on its own.
5. **`network_egress`.** No command reads it, and its own comment says
   removing it is a pending chore. Recommended: remove it in this branch.

## What stays as it is

- **The port policy:** the allow-list, hiding the host, and network ports.
  It runs in code with no command context (`config.open_serial`, the serial
  engine, the USB tree), so it keeps reading the environment flags. The
  `spy-log-in-cap` and `mcp-host-info-opt-in` rules are unchanged.
- **Checks that depend on an argument:** `guard_external_path` and
  `--display`. They already read named capabilities (`filesystem_unconfined`,
  `gui_apps`) and refuse with the same message as dispatch.
- **Asking only where a confirm exists:** `/cfg.new`, `/cfg.delete`,
  `/board` and the folder deletes ask through `confirm_dialog` when the
  frontend has one. That is behavior, not a limit.
- **`confirm=true`** on `/mem.write` and on a profile's destructive commands.

## The work: one branch

1. Write the decision entry. Add the six fields to `capabilities.py`, each
   with its `/help` hint, and set their values in the rows.
   `MANAGE_FILES` becomes `config_loaded` + `manage_files`.
2. Move the policy declarations off `interactive` and onto their capability.
3. Make the handle checks read the named fields: `fs.py`, `cfg.py`,
   `env.py`, `os_cmd.py`.
4. Add `CfgKey.needs`, which replaces `runs_unasked`. The `ui_settings` keys
   declare it, and `/cfg` checks it for every key. Add a matching rule to
   `CFG_CHECKS` if it fits there.
5. Tests:
   - the MCP-row test;
   - the boundary tests that expect `interactive` in a refusal expect the
     new names instead;
   - a table-driven test that every key with a need is refused under MCP.
6. Docs:
   - `docs/rules.md`: the four MCP rows (`os-never-under-mcp`,
     `mcp-no-file-management`, `mcp-no-code-writes`, `mcp-no-auto-run`) are
     reworded as capability rows. They keep their ids and tests, because the
     tests pin specific things: Windows folding `plugin.` into `plugin/`,
     and the probe of every nesting form.
   - Two new rows: the MCP row is the MCP policy, and config keys declare
     their needs.
   - The CLAUDE.md MCP bullet gets shorter, and `help/mcp-server.md` lists
     what MCP withholds.

What changes for a user:

- Under MCP, `/cfg` refuses the `ui_settings` keys.
- `/help` shows `/os` as unavailable when the variable is off, and `/env`
  as unavailable under MCP without its opt-in.
- Everything refused today is still refused. The refusal names the new
  capability.
