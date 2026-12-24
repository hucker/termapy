# Traceability matrix

> Generated from `SPEC.md` and `tests/` by `tests/test_spec_traceability.py`.
> Do not edit it by hand. Regenerate it with
> `uv run python tests/test_spec_traceability.py`.

**25 requirements: 24 tested, 1 not tested** (the reasons are in `UNTESTED`). **1 not met yet**: a test marked `xfail` shows the requirement failing today.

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
| **CFG-NEW** | The New Config dialog's main button says **Create Config and Connect**. A click creates a folder for the config, saves the config file there for the chosen port, and connects. | `test_with_hardware_the_first_real_port_is_highlighted` |  |
| **CFG-VSCODE** | In VS Code's terminal, a file whose name matches a pattern in `vscode_file_types` opens in a VS Code tab, where termapy would otherwise open a system app. termapy's own editors are unchanged, a folder still opens in the file manager, and a command or click that prints a file still prints it in termapy's output. Outside VS Code, or when VS Code's `code` command is not found, the file opens as before. The default lists the text files termapy uses, and the TUI's VS Code banner names them at start. | `test_a_folder_opens_in_the_file_manager_whatever_its_name`, `test_a_list_of_name_patterns_passes`, `test_a_list_set_with_cfg_reaches_the_command`, `test_a_pattern_ignores_case`, `test_anything_else_is_refused`, `test_elsewhere_the_code_command_opens_the_file`, `test_every_line_fits_the_rule_however_long_the_list`, `test_on_macos_it_names_the_tab_title_and_the_files_only`, `test_on_windows_and_linux_it_names_the_alt_keys_and_the_files`, `test_on_windows_vscode_itself_opens_the_file_never_its_batch_file`, `test_on_windows_without_code_exe_beside_bin_the_system_app_opens_the_file`, `test_otherwise_the_system_app_opens_the_file`, `test_with_an_empty_list_it_says_the_system_apps_open_files`, `test_without_the_code_command_the_system_app_opens_the_file` |  |

## CAP: Captures

| Requirement | Behavior | Tests | Rules |
| --- | --- | --- | --- |
| **CAP-REDIRECT** | A command line that ends in `> <name>` writes what the command shows to `cap/<name>`, and `>> <name>` adds it to the end. A command that fails leaves the file as it was. | `test_a_failing_command_leaves_the_file`, `test_a_redirect_writes_the_output_to_cap`, `test_a_script_line_redirects`, `test_a_second_redirect_replaces_the_first`, `test_append_adds_after_what_is_there` | `redirect-is-cap-out` |
| **CAP-TEXT** | `/cap.text <name> timeout=<duration>` writes the text the device sends to `cap/<name>`, and stops when the time runs out. | `test_a_timed_text_capture_ends_on_time`, `test_text_capture_records_rx` | `capture-ends-on-time` |
| **CAP-HELD** | While a capture runs, nothing else writes, renames or deletes its file. | `test_a_redirect_onto_it_is_refused`, `test_a_rename_or_delete_leaves_it`, `test_the_file_is_free_after_a_stop_and_held_by_the_next_capture` | `capture-file-held` |
| **CAP-PORT** | Closing the port ends a running capture and keeps what it received. | `test_closing_the_port_ends_the_capture` | `capture-ends-with-the-port` |
| **CAP-ONE** | One capture runs at a time. A second start is refused until the first one stops. | `test_a_second_start_is_refused_until_the_first_stops` |  |

## LOG: Session log

| Requirement | Behavior | Tests | Rules |
| --- | --- | --- | --- |
| **LOG-FINGERPRINT** | `/log.fingerprint` writes where termapy runs into the session log, so a report of a slow or broken session can be compared with a good one. It names the Python that runs termapy and how that Python was built, the CPU count, a timed CPU check and the terminal's size. It also lists each Python or Textual setting in the environment. On Windows it adds the CPU's name, the memory, the GPUs and their drivers, the displays, the terminals' GPU preference, and the power source and mode. It names no person or machine: no host name, no network address, and a path under the home folder starts with `~`. Its reply links the log. `--show` also prints the fingerprint. With no config loaded there is no session log: it shows the fingerprint on screen and says why. | `test_a_python_or_textual_setting_is_listed`, `test_elsewhere_the_sections_say_they_were_not_read`, `test_no_host_name_and_the_home_folder_is_a_tilde`, `test_on_windows_graphics_and_power_are_read`, `test_the_cpu_check_times_python_here`, `test_the_fingerprint_reply_links_the_log`, `test_the_report_names_the_python_and_the_cpu_count`, `test_the_terminal_section_gives_its_size`, `test_with_no_config_the_fingerprint_shows_on_screen`, `test_with_no_session_log_the_page_shows_and_says_why`, `test_with_no_setting_the_report_says_none_is_set` |  |

## BOARD: Boards

| Requirement | Behavior | Tests | Rules |
| --- | --- | --- | --- |
| **BOARD-BUILD** | A board running termapy's firmware answers `build` with its build id, its revision and that revision's date: one line in text, an object in JSON. The id comes from the files the firmware is built from, its profile among them, so the same files always give the same id, and a change to any of them gives another. The revision and date are the profile's, raised with every change to the firmware. The board's ready line names them too. | `test_a_build_file_from_other_firmware_is_stale_and_replaced`, `test_a_json_request_for_build_gets_the_id_rev_and_date_and_the_request_s_id`, `test_a_table_naming_build_or_profile_is_refused_by_both_monitors`, `test_build_answers_the_id_rev_and_date_and_profile_the_json_object`, `test_each_board_has_its_own_id_of_eight_hex_digits`, `test_line_endings_do_not_change_the_id_and_a_byte_or_a_name_does`, `test_reset_soft_answers_and_brings_the_ready_line`, `test_the_c_and_micropython_monitors_answer_build_and_profile_alike`, `test_the_c_build_header_compiles_to_the_id_and_the_profile`, `test_the_python_build_file_holds_the_id_and_the_profile` |  |
| **BOARD-PROFILE** | A board running termapy's firmware answers `profile` with its own profile, and `/profile.load cmd=profile` loads it in text or JSON framing. A board with no profile says so. | `test_a_board_with_no_profile_says_so_through_profile_load`, `test_a_reply_still_in_flight_before_the_profile_is_passed_over`, `test_build_answers_the_id_rev_and_date_and_profile_the_json_object`, `test_profile_is_the_shipped_profile_and_help_lists_its_commands`, `test_profile_load_takes_it_from_the_board`, `test_profile_load_takes_the_board_s_profile_in_either_framing`, `test_the_c_and_micropython_monitors_answer_build_and_profile_alike`, `test_the_c_build_header_compiles_to_the_id_and_the_profile`, `test_the_python_build_file_holds_the_id_and_the_profile` |  |
| **BOARD-INFO** | A board running termapy's firmware answers `info` with what it is and what it runs: the board, chip, id and clock, the language and the runtime with its version, the SDK under it where there is one, and the firmware's name, revision, date and build id. Every starter answers the same keys in the same order, and `info <key>` answers one of them. The revision, date and build id are the ones `build` answers. | `test_every_starter_gives_the_same_keys_in_order`, `test_facts_info_cannot_answer_are_refused_whole`, `test_info_answers_the_starter_s_keys_then_the_build_it_runs`, `test_info_lists_the_device_s_facts_then_the_build_s`, `test_the_c_and_micropython_monitors_answer_info_alike` |  |
| **BOARD-FRESH** | The board suite never tests old device code on a board. When the board's build id differs from the one termapy ships, the suite first puts the shipped device code on it: it builds and uploads an Arduino sketch, and copies a MicroPython board's files. It fails if the id still differs. It installs only to a board already running termapy's device code for that board, so it never changes what runtime a board runs. | `test_the_board_runs_the_build_termapy_ships` |  |
| **BOARD-UPDATE** | `/board.update` brings a board config's profile and device code up to what this termapy ships, after a yes. A config named for a board, such as `pico`, is only ever updated from that board's starter: naming another board is refused, and nothing changes. A config with any other name says which board it is by naming it. | `test_a_config_named_for_a_board_refuses_another`, `test_a_config_named_for_a_board_updates_from_its_own`, `test_a_config_named_otherwise_can_take_another_board`, `test_a_config_named_otherwise_names_its_board`, `test_a_config_named_otherwise_needs_its_board_named` |  |
