# Traceability matrix

> Generated from `SPEC.md` and `tests/` by `tests/test_spec_traceability.py`.
> Do not edit it by hand. Regenerate it with
> `uv run python tests/test_spec_traceability.py`.

**17 requirements: 16 tested, 1 not tested** (the reasons are in `UNTESTED`). **1 not met yet**: a test marked `xfail` shows the requirement failing today.

Rules are the rows of `docs/rules.md` whose statement says it serves the requirement:
the architecture that keeps the promise, each rule with its own guard.

## ENV: Assumptions & constraints

| Requirement | Behavior | Tests | Rules |
| --- | --- | --- | --- |
| **ENV-OS** | termapy runs on Windows, macOS and Linux, a Raspberry Pi included, on Python 3.11 or newer. | not tested: no one test can run on three OSes; rule cross-platform-stack guards the stack and the CI matrix that do | `cross-platform-stack`, `spec-traced` |
| **ENV-EXCLUSIVE** | One termapy owns a port while it has it open. A second program that tries to open the same port is refused, so no two programs split its bytes. | `test_a_held_adapter_refuses_a_second_open`, `test_a_second_open_of_a_held_port_fails` | `port-open-exclusive` |

## REC: Recording

| Requirement | Behavior | Tests | Rules |
| --- | --- | --- | --- |
| **REC-REPLAY** | `/run.record <name>` writes the commands you run to `run/<name>.run`, and `/run <name>` runs them again. Each command keeps its prefix. A line you typed for the device is written as `/term.send <line>`. | `test_a_device_line_is_recorded_as_a_send`, `test_a_recording_replays_as_commands`, `test_start_records_successful_dispatches` |  |
| **REC-SKIP** | A command that fails, and `/run.record` itself, stay out of the recording. | `test_failed_dispatch_is_skipped`, `test_run_record_itself_never_recorded` |  |
| **REC-EXISTING** | A recording never replaces a file. A name that exists is refused, and the reply says to delete the file or pick another name. | `test_refuse_if_file_exists` |  |
| **REC-KEEP** | Each line is on disk as soon as it is recorded, so a crash keeps every line recorded before it. | `test_flush_after_each_write` |  |

## CFG: Configs

| Requirement | Behavior | Tests | Rules |
| --- | --- | --- | --- |
| **CFG-SAVE** | `/cfg.save` writes the settings you changed in this session to the config file, and leaves the rest of the file as written. A setting that termapy chose for itself, such as color off under `--no-color`, is never saved. | `test_a_launch_overlay_is_never_a_change`, `test_a_save_from_the_cli_keeps_the_files_echo` (not met yet), `test_a_save_writes_the_changes_over_the_file_as_written`, `test_a_second_save_writes_nothing`, `test_cfg_save_writes_what_the_session_changed` | `cfg-save-one-way` |
| **CFG-ASK** | If settings are unsaved, a config load or an exit asks first, wherever someone can answer. | `test_a_cli_exit_asks_only_where_someone_can_answer`, `test_a_cli_load_asks_before_dropping_unsaved_settings`, `test_quit_asks_and_no_keeps_the_session`, `test_quit_asks_and_yes_leaves` | `leave-asks-unsaved` |
| **CFG-LOAD** | A config load gives the same session that a fresh start on that config gives. | `test_a_load_equals_a_fresh_start` | `config-load-deterministic` |
| **CFG-RENAME** | A config rename moves the config's folder, its file and every file named after it, or moves nothing. When it moves nothing, the reply says why. | `test_a_log_held_open_puts_the_rest_back`, `test_a_refused_folder_move_leaves_the_config_where_it_was`, `test_a_sidecar_that_cannot_move_puts_the_rest_back`, `test_log_report_profile_and_symbol_table_follow`, `test_refuses_to_overwrite_an_existing_config`, `test_standard_layout_moves_folder_file_and_history` | `config-deleted-once` |
| **CFG-DELETE** | A config delete asks first and names what goes. Then it removes the config's folder whole, or removes nothing. | `test_a_config_held_open_is_refused_with_nothing_removed`, `test_the_question_counts_what_goes`, `test_the_standard_layout_loses_its_whole_folder` | `config-deleted-once` |
| **CFG-BUSY** | A config that another termapy has open is never renamed or deleted. The refusal names that session. | `test_a_delete_is_refused_and_names_the_session`, `test_a_rename_is_refused_and_names_the_session` | `config-deleted-once` |

## CAP: Captures

| Requirement | Behavior | Tests | Rules |
| --- | --- | --- | --- |
| **CAP-REDIRECT** | A command line that ends in `> <name>` writes what the command shows to `cap/<name>`, and `>> <name>` adds it to the end. A command that fails leaves the file as it was. | `test_a_failing_command_leaves_the_file`, `test_a_redirect_writes_the_output_to_cap`, `test_a_script_line_redirects`, `test_a_second_redirect_replaces_the_first`, `test_append_adds_after_what_is_there` | `redirect-is-cap-out` |
| **CAP-TEXT** | `/cap.text <name> timeout=<duration>` writes the text the device sends to `cap/<name>`, and stops when the time runs out. | `test_a_timed_text_capture_ends_on_time`, `test_text_capture_records_rx` | `capture-ends-on-time` |
| **CAP-HELD** | While a capture runs, nothing else writes, renames or deletes its file. | `test_a_redirect_onto_it_is_refused`, `test_a_rename_or_delete_leaves_it`, `test_the_file_is_free_after_a_stop_and_held_by_the_next_capture` | `capture-file-held` |
| **CAP-PORT** | Closing the port ends a running capture and keeps what it received. | `test_closing_the_port_ends_the_capture` | `capture-ends-with-the-port` |
| **CAP-ONE** | One capture runs at a time. A second start is refused until the first one stops. | `test_a_second_start_is_refused_until_the_first_stops` |  |
