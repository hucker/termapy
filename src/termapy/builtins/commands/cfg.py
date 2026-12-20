"""Built-in plugin: show or change config values, project info, file listings."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from termapy import diag_log, load_report, port_control
from termapy.builtins.commands._cfg_icon import (
    _FLAGS as _ICON_FLAGS,
    _LONG_HELP as _ICON_LONG_HELP,
    _handler as _handler_icon,
    _handler_list as _handler_icon_list,
    _handler_remove as _handler_icon_remove,
    retire_launcher,
)
from termapy.config import (
    CONFIG_GLOB,
    ConfigExistsError,
    cfg_choice,
    cfg_data_dir,
    cfg_dir,
    cfg_history_path,
    cfg_path_for_name,
    cfg_value_text,
    check_cfg_value,
    check_port_allowed,
    config_names,
    config_summary,
    create_config,
    delete_config,
    delete_config_question,
    describe_saved,
    global_plugins_dir,
    is_config_file,
    is_scratch_config,
    listed_title,
    new_config_from_args,
    rename_config,
    session_log_file,
)
from termapy.config_resolve import resolve_config
from termapy.defaults import CFG_CHOICES, cfg_key, cfg_key_paths, cfg_slot, cfg_value
from termapy.folder_ops import (
    FILE_COLUMNS,
    edit_cfg_command,
    file_click,
    file_record,
    folder_list_command,
    root_file_click,
)
from termapy.folders import (
    FOLDER_PATTERNS,
    FOLDERS,
    INFO_REPORT_SUFFIX,
    PLUGIN,
    file_suggestion,
    inside,
    list_entries,
    sidecar_path,
)
from termapy.help_dynamic import cfg_status, compose
from termapy.matching import closest, did_you_mean
from termapy.plugins import (
    CapabilitySet,
    CmdResult,
    Column,
    Command,
    Link,
    MissingCapability,
    Piece,
    PieceLine,
    UsageError,
    requires_text,
    unavailable_text,
)
from termapy.plugins.capabilities import state_message
from termapy.plugins.params import ParamSpec
from termapy.plugins.waiting import print_lines
from termapy.scripting import coerce_to_type, duration_value

if TYPE_CHECKING:
    from termapy.plugins import PluginContext


# ── Handlers ─────────────────────────────────────────────────────────────────
# A handler's docstring is its developer help: /help.dev <command> prints it
# and developer /search indexes it, so keep it true (registry handler-docstring).


# ── /cfg handler ───────────────────────────────────────────────────────────────


def _cfg_answer(val: object) -> CmdResult:
    """A key's value as the answer: ``data`` with its JSON type, ``value`` the same when it is a scalar.

    A switch, a number or text is the value itself (registry
    ``value-typed``); a container, which a value cannot be, is compact JSON
    the way the config file spells it (``config.cfg_value_text``).
    """
    scalar = val is None or isinstance(val, (bool, int, float, str))
    return CmdResult.ok(value=val if scalar else cfg_value_text(val), data=val)


def _handler(ctx: PluginContext, args: str) -> CmdResult:
    """Show a single key, or set it for this session.

    Bare never arrives (the picker or ``/cfg.list`` runs).  With a key
    only, prints that key's current value.  With key and value, validates
    the type against the existing value and applies it for the session,
    in every frontend alike; ``/cfg.save`` keeps it.  Every answer carries
    the key's value as ``data``, with its JSON type.

    Args:
        ctx: Plugin context for config access and output.
        args: Optional ``"key"`` or ``"key value"`` string.
    """
    # Hand-rolled (not declarative params): this
    # is a variable-arity mode dispatch -- bare /cfg opens the picker, `/cfg key`
    # queries, `/cfg key value` sets -- which params' fixed synopsis can't
    # express (see CLAUDE.md "Declarative Command Parameters").  /cfg.load is
    # likewise a trivial single positional kept hand-rolled.
    parts = args.strip().split(None, 1)
    # Bare /cfg never arrives: the dispatcher opens the Cfg picker in the
    # TUI (picker="cfg") and runs its list, /cfg.list, elsewhere (PICKERS).
    # Use /cfg.dump to print the loaded config as JSON.
    if not parts:
        raise UsageError()
    key = parts[0]
    slot = cfg_slot(ctx.cfg, key)
    if slot is None:
        return _unknown_key(ctx.cfg, key)
    container, leaf = slot
    # /cfg key - show value
    if len(parts) == 1:
        val = container[leaf]
        ctx.io.result(cfg_value_text(val))
        return _cfg_answer(val)
    # /cfg key value - validate and apply for the session
    try:
        new_val = _typed_value(ctx, container, leaf, parts[1])
    except ValueError as e:
        return CmdResult.fail(msg=str(e))
    # A session change, as every setter's is: the * and the leave
    # question guard it, and /cfg.save keeps it (review 2026-11-19, M5).
    # The answer is the value, set or already so (registry
    # setting-reply-is-value).
    if new_val != container[leaf]:
        try:
            ctx.internal.apply_cfg(key, new_val)
        except (ValueError, OSError) as e:
            # An open port takes its settings as they are set, and may refuse one.
            return CmdResult.fail(msg=f"Port error: {e}")
    ctx.io.result(cfg_value_text(new_val))
    return _cfg_answer(new_val)


def _typed_value(ctx: PluginContext, container: Mapping, key: str, value_str: str) -> object:
    """``value_str`` as the value ``key`` will hold, checked by the schema's one validator.

    A key the schema does not hold takes the type of what the config has.
    A list key (``custom_buttons``) reads the text as JSON; a section is
    set one leaf at a time, each with its own guards, so it is refused
    whole.

    Raises:
        ValueError: The key is termapy's own or a section, the text is not
            the key's type (a ``Type error``) or not JSON for a list key, or
            the check refuses the value.
        MissingCapability: A path value escapes the MCP sandbox, or the
            session lacks a capability the key declares (``CfgKey.needs``).
    """
    record = cfg_key(key)
    if record is not None and record.managed:
        raise ValueError(f"Managed key: {key} (termapy writes it)")
    if record is not None and record.kind == "section":
        # Set whole, a section's keys would skip their own checks and
        # guards (the port policy on serial.port).
        leaves = ", ".join(path for path in cfg_key_paths() if path.startswith(f"{record.path}."))
        raise ValueError(f"Section: {key} (set its keys one at a time: {leaves})")
    if record is not None and record.needs:
        # A key needs what it declares, as a command does (registry
        # cfg-key-needs-declared): saved, on_connect_cmd would run at a
        # person's next connect with their reach (mcp-no-auto-run), and
        # custom_buttons would change the TUI a person sees.
        needs = CapabilitySet(**dict.fromkeys(record.needs, True))
        missing = needs.missing_from(ctx.capabilities)
        if missing:
            raise MissingCapability(
                f"{key} requires {requires_text(missing, ctx.prefix)}; {unavailable_text(missing)}"
            )
    if record is not None and record.kind == "path" and value_str:
        # A path key turns a later read or load into a file primitive
        # (log_file -> /log.dump), so it is held to the MCP sandbox.
        ctx.fs.guard_external_path(value_str, f"cfg {key}")
    if key == "log_file" and value_str:
        # The session log is appended to at every start, so the file it
        # names is held to the write guards where the log will land: never
        # a config, never a code folder (registry cfg-values-held-to-their-use).
        target = session_log_file({key: value_str}, ctx.config_path or None)
        if target is not None:
            ctx.fs.guard_file_write(target)
    if key == "port" and value_str:
        check_port_allowed(value_str)
    if key in CFG_CHOICES:
        return cfg_choice(key, value_str)
    if record is not None and record.kind == "duration":
        # A time is kept as typed: digits are a number in the name's unit
        # (50 is 50 ms), anything else is text with its own unit (1.5m).
        value = duration_value(value_str)
    else:
        try:
            value = coerce_to_type(value_str, record.default if record else container[key])
        except json.JSONDecodeError as e:
            raise ValueError(
                f"Invalid {key}: {value_str} (not JSON: {e.msg} at column {e.colno})"
            ) from e
        except (ValueError, TypeError) as e:
            raise ValueError(f"Type error: {e}") from e
    finding = check_cfg_value(key, value, ctx.cfg)
    if finding is not None:
        raise ValueError(f"Invalid {key}: {value_str} ({finding.reason})")
    return value


def _unknown_key(cfg: Mapping, key: str) -> CmdResult:
    """The failure for a key the config does not have, naming the nearest keys it does."""
    leaves = [leaf for value in cfg.values() if isinstance(value, Mapping) for leaf in value]
    keys = [*cfg, *leaves]
    return CmdResult.fail(msg=f"Unknown config key: {key}{did_you_mean(closest(key, keys))}")


# ── /cfg.save handler ─────────────────────────────────────────────────────────


def _handler_save(ctx: PluginContext, args: str) -> CmdResult:
    """Write the settings this session changed into the config file: the one way to keep a setting.

    The same save as the TUI's unsaved question's Save
    (``ctx.internal.save_session``): only the changed keys are written,
    over the file as written.  The value is how many were saved; ``data``
    names each with its value.  A name renames a scratch config after the
    save, through ``/cfg.rename``'s own steps (decision 2026-12-09): a port
    that earned a name keeps its settings, history and log under it.
    """
    words = args.split()
    if len(words) > 1:
        raise UsageError()
    # The gate answers "No config loaded." first (needs=EDIT_FILES holds it).
    current = Path(ctx.config_path)
    name = words[0] if words and words[0] != current.stem else ""
    if name:
        if not is_scratch_config(current):
            return CmdResult.fail(
                msg=f"{current.stem} is not a scratch config; "
                f"{ctx.prefix}cfg.rename {current.stem} {name} renames it"
            )
        if not ctx.capabilities.manage_files:
            return CmdResult.fail(
                msg=f"Naming a config requires {requires_text(['manage_files'], ctx.prefix)}"
            )
    try:
        saved = ctx.internal.save_session()
    except (OSError, ValueError) as e:
        return CmdResult.fail(msg=f"Save error: {e}")
    if not saved:
        ctx.io.result("Nothing to save.")
    else:
        ctx.io.result(describe_saved(ctx.config_path, saved), "green")
    if name:
        renamed = _rename(ctx, current, name)
        if not renamed.success:
            return renamed
    return CmdResult.ok(
        value=len(saved),
        data=[{"key": change.path, "value": change.session} for change in saved],
    )


# ── /cfg.list handler ─────────────────────────────────────────────────────────


def _handler_list(ctx: PluginContext, args: str) -> CmdResult:
    """List the configs newest first: the Cfg picker's rows, ``*`` on the loaded one.

    Each data record is the file's ``file_record`` plus ``name`` (what
    ``/cfg.load`` takes), ``file``, ``active``, ``config.config_summary``'s
    port, baud and title, and ``device``: the device the port names, which
    the PORT column shows (registry ``port-display``). ``port`` stays the
    file's spelling, a serial number or a fallback chain included, so an
    agent sees both; the devices are resolved once for the whole list,
    the active config showing the port this session has open.  A config
    with no port or no title, or a file that will not load, has null
    there, never ``""``.

    Args:
        ctx: Plugin context for output.
        args: Unused.
    """
    root = cfg_dir()
    paths = [path for path in list_entries(root, CONFIG_GLOB) if is_config_file(path)]
    summaries = {path: config_summary(path) for path in paths}
    ser = ctx.internal.port()
    devices = port_control.listing_devices(
        {str(path): summary["port"] for path, summary in summaries.items()},
        active=ctx.config_path or None,
        open_device=str(getattr(ser, "port", "") or "") if ser is not None else "",
    )
    records = [
        {
            **file_record(path),
            "name": path.stem,
            "file": f"{path.parent.name}/{path.name}",
            "active": str(path) == ctx.config_path,
            "port": summaries[path]["port"] or None,
            "baud_rate": summaries[path]["baud_rate"],
            "title": summaries[path]["title"] or None,
            "device": devices[str(path)] or None,
        }
        for path in paths
    ]
    columns = (
        Column(
            "NAME",
            lambda record: record["name"] + (" *" if record["active"] else ""),
            run=lambda record: f"cfg.load {record['name']}",
        ),
        *FILE_COLUMNS[1:],
        Column("PORT", lambda record: record["device"] or ""),
        Column("BAUD", lambda record: str(record["baud_rate"] or ""), right=True),
        Column("TITLE", lambda record: listed_title(record["name"], record["title"] or "")),
    )
    return CmdResult.table(f"{root.name}/", "config", columns, records)


# ── /cfg.loaded handler ───────────────────────────────────────────────────


def _handler_loaded(ctx: PluginContext, args: str) -> CmdResult:
    """What the last config load put in the session: the startup table again.

    One row per plugin file, symbol table, device file and (MCP) profile,
    loaded or failed (``termapy.load_report``); ``data`` is the rows.

    Args:
        ctx: Plugin context; the rows come through ``ctx.internal``.
        args: Unused.
    """
    return load_report.result(ctx.internal.load_report())


# ── /cfg.load handler ──────────────────────────────────────────────────────


def _handler_load(ctx: PluginContext, args: str) -> CmdResult:
    """Load a different config in the current session.

    Accepts a bare config name (``myproj``), a relative path, or an
    absolute path -- same resolution as the ``[config]`` positional
    command-line argument.  Disconnects any currently-open port,
    replaces the in-memory config, and reconnects if the new cfg has
    ``auto_connect: true``.

    Available in CLI, TUI, and MCP frontends.  Particularly useful in
    MCP mode where the model can hot-swap between device configs
    without spawning a new server process for each one.

    A bare call never arrives: the dispatcher opens the Cfg picker in the
    TUI (``picker="cfg"``), whose Load runs this, and runs its list,
    ``/cfg.list``, elsewhere (``PICKERS``), each name a link that loads it.

    Args:
        ctx: Plugin context (uses ``ctx.internal.load_config``).
        args: The config name / path to load.
    """
    name = args.strip()
    if not name:
        raise UsageError()
    # A bare name / in-sandbox relative path (the MCP hot-swap case) is
    # allowed; an absolute path or ``..`` -- which load_config would read
    # AND rewrite with defaults, clobbering any JSON file -- is refused
    # under the MCP sandbox.
    ctx.fs.guard_external_path(name, "Config")
    return ctx.internal.load_config(name)


def _handler_new(ctx: PluginContext, args: str) -> CmdResult:
    """Create config NAME for PORT where ``/cfg.list`` looks; ``/cfg.load`` switches to it.

    Read and written exactly as ``termapy --new`` is
    (``config.new_config_from_args``, ``config.create_config``), so the
    command, the flag and the New Config wizard make the same files.  It
    creates and does not load: loading is ``/cfg.load``'s job, and a
    script that keeps running after it keeps its state.  A config already
    there is replaced only on a yes to the shared question, and then only
    its ``.cfg``; a host with no one to ask (MCP) refuses instead.  Bare,
    the TUI opens the New Config wizard (``picker="setup"``).

    Args:
        ctx: Plugin context.
        args: ``NAME PORT [SETTING ...]``.
    """
    # Hand-rolled (CLAUDE.md "Declarative Command Parameters"): the
    # settings are /port.connect's grammar, read by its own reader.
    name, _, settings = args.strip().partition(" ")
    if not name:
        raise UsageError()
    try:
        cfg = new_config_from_args(name, settings)
    except ValueError as e:
        return CmdResult.fail(msg=str(e))
    path = cfg_path_for_name(name)
    overwritten = False
    try:
        try:
            create_config(path, cfg)
        except ConfigExistsError as e:
            if not ctx.capabilities.confirm_dialog:
                return CmdResult.fail(msg=str(e))
            if not ctx.ui.confirm(e.question):
                return CmdResult.fail(msg=f"Config not changed: {name}")
            create_config(path, cfg, overwrite=True)
            overwritten = True
    except (ValueError, RuntimeError, OSError) as e:
        return CmdResult.fail(msg=str(e))
    if overwritten:
        ctx.io.result(f"Replaced {path.name}; the other files in {name}/ are kept.", "green")
    else:
        ctx.io.result(f"Created config {name}.", "green")
    return CmdResult.ok(
        value=str(path),
        data={"name": name, "path": str(path), "overwritten": overwritten},
    )


def _named_config(ctx: PluginContext, arg: str) -> Path | CmdResult:
    """The ``.cfg`` that ``arg`` names, or the failure when none does.

    Resolved as ``/cfg.load`` resolves (a name, a relative path, or -- outside
    the MCP sandbox -- an absolute one).
    """
    ctx.fs.guard_external_path(arg, "Config")
    found = resolve_config(arg)
    if found is None or Path(found).suffix != ".cfg":
        hint = did_you_mean(closest(arg, config_names()))
        return CmdResult.fail(msg=f"Config not found: {arg}{hint}")
    return Path(found)


def _is_active(ctx: PluginContext, path: Path) -> bool:
    """Whether ``path`` is the config this session has loaded."""
    return bool(ctx.config_path) and Path(ctx.config_path).resolve() == path.resolve()


def _handler_delete(ctx: PluginContext, args: str) -> CmdResult:
    """Delete a config and its folder, after a yes (``config.delete_config``).

    The one delete in every frontend: the config picker's Delete button
    dispatches this command.  The TUI and CLI ask the shared question; it
    needs ``interactive``, so an MCP client never reaches it (registry
    ``config-deleted-once``).  The active config goes too: the session
    first returns to the start with no config loaded
    (``ctx.internal.unload_config``), which leaves nothing of it open in
    the folder, and comes back to the config if the delete then fails.
    """
    arg = args.strip()
    if not arg:
        raise UsageError()
    path = _named_config(ctx, arg)
    if isinstance(path, CmdResult):
        return path
    if ctx.capabilities.confirm_dialog and not ctx.ui.confirm(delete_config_question(path)):
        return CmdResult.fail(msg=f"Config not deleted: {path.stem}")
    # Its unsaved settings go with it, so the leave question is not asked.
    active = _is_active(ctx, path) and ctx.internal.unload_config("")
    try:
        count = delete_config(path)
    except (OSError, RuntimeError) as e:
        if active:
            ctx.internal.load_config(str(path))
        return CmdResult.fail(msg=f"Delete failed: {e}")
    noun = "file" if count == 1 else "files"
    ctx.io.result(f"Deleted config {path.stem} ({count} {noun}).", "green")
    if active:
        ctx.io.result(state_message("config_loaded", ctx.prefix))
    # A launcher pointing at a deleted config is a dead link.
    retired = retire_launcher(path)
    if retired is not None:
        ctx.io.result(*retired)
    return CmdResult.ok(value=str(path), data={"name": path.stem, "files": count})


def _handler_rename(ctx: PluginContext, args: str) -> CmdResult:
    """Rename a config, folder and file together (``config.rename_config``).

    The active config too: the session leaves it first, asking about
    unsaved settings as a load does (``ctx.internal.unload_config``), so its
    folder holds nothing open while it moves, then loads it under the new
    name, or under the old one again if the rename fails.  The one rename
    in every frontend: the config picker's Rename button dispatches it.
    """
    parts = args.strip().rsplit(maxsplit=1)
    if len(parts) != 2:
        raise UsageError()
    arg, new_name = parts
    path = _named_config(ctx, arg)
    if isinstance(path, CmdResult):
        return path
    return _rename(ctx, path, new_name)


def _rename(ctx: PluginContext, path: Path, new_name: str) -> CmdResult:
    """Rename config ``path`` to ``new_name``, the active one through an unload and a load: ``/cfg.rename`` and a named ``/cfg.save``."""
    active = _is_active(ctx, path)
    if active and not ctx.internal.unload_config("Rename"):
        return CmdResult.fail(msg="Canceled.")
    try:
        new_path = rename_config(str(path), new_name)
    except (ValueError, OSError) as e:
        if active:
            ctx.internal.load_config(str(path))
        return CmdResult.fail(msg=f"Rename failed: {e}")
    ctx.io.result(f"Renamed config: {path.stem} -> {Path(new_path).stem}", "green")
    # The launcher embeds the old path, so it is a dead link now.
    retired = retire_launcher(path)
    if retired is not None:
        ctx.io.result(*retired)
    if active:
        loaded = ctx.internal.load_config(str(new_path))
        if not loaded.success:
            return loaded
    return CmdResult.ok(value=new_path)


# ── /cfg.explore handler ──────────────────────────────────────────────────────


def _handler_dump(ctx: PluginContext, args: str) -> CmdResult:
    """Print the config in memory as JSON; it needs no config file.

    Lets `.quiet` mode capture the output for scripting
    (e.g. ``$(JSON) <- /cfg.dump.quiet``).  A file from the config
    folder is ``/cfg.file <name>``: until 2026-10-16 it was this command
    with a name, which needed a config where the bare form did not, so
    the handler had to check for one itself.
    """
    if args.strip():
        raise UsageError(f"For a file in the config folder use {ctx.prefix}cfg.file <name>")
    text = json.dumps(dict(ctx.cfg), indent=4)
    ctx.io.result(text, "dim")
    return CmdResult.ok(value=text)


def _handler_file(ctx: PluginContext, args: str) -> CmdResult:
    """Print a file from the active config folder to the terminal, or open it with ``--display``.

    Names resolve RELATIVE TO THE CFG ROOT ONLY (subfolders allowed):
    absolute paths and ``..`` traversal are refused for every frontend,
    so this can never read outside the config folder.  ``--display`` needs
    the desktop, the option, not the command, so the handler checks it
    first (registry ``gated-call-declares-need``); ``/cfg.info``'s tree
    links a big file to it.
    """
    if ctx.flag("--display") and not ctx.capabilities.gui_apps:
        return CmdResult.fail(msg=f"--display requires {requires_text(['gui_apps'], ctx.prefix)}")
    name = ctx.arg("name")
    root = Path(ctx.config_path).parent.resolve()
    rel = Path(name)
    path = inside(root, rel)
    # One refusal for every way out: an absolute name, any "..", and a
    # symlink that resolves outside the folder.
    if rel.is_absolute() or ".." in rel.parts or path is None:
        return CmdResult.fail(msg=f"Path must be relative to the config folder: {name}")
    if not path.is_file():
        # The folder is the cfg root or one under it: the containment check passed.
        return CmdResult.fail(msg=f"File not found: {name}{file_suggestion(path.parent, name)}")
    if ctx.flag("--display"):
        ctx.fs.open_file(path)
        return CmdResult.ok(value=str(path))
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return CmdResult.fail(msg=f"Read error: {e}")
    print_lines(ctx, text.splitlines())
    return CmdResult.ok(value=text)


def _handler_explore(ctx: PluginContext, args: str) -> CmdResult:
    """Open the config data directory in the system file explorer.

    Args:
        ctx: Plugin context.
        args: Unused.
    """
    data_dir = Path(ctx.config_path).parent
    ctx.fs.open_file(data_dir)
    return CmdResult.ok(value=data_dir)


def _handler_show(ctx: PluginContext, args: str) -> CmdResult:
    """Open the current config file in the system viewer.

    Mirrors ``/edit.cfg``; named ``cfg.show`` for symmetry with the
    folder ``.show`` family on /run, /proto, /ss, etc.
    """
    ctx.fs.open_file(Path(ctx.config_path))
    return CmdResult.ok(value=Path(ctx.config_path))


def _handler_help(ctx: PluginContext, args: str) -> CmdResult:
    """Same as ``/help cfg``: the page, ending with the configs ``/cfg.list`` shows."""
    return ctx.internal.dispatch("help cfg")


# ── Tree-building helpers (shared by info and folder listings) ────────────────


def _names(directory: Path, pattern: str) -> list[str]:
    """The names ``list_entries`` lists, sorted by name for the tree."""
    return sorted(path.name for path in list_entries(directory, pattern))


def _tree_click(config_path: str, *, gui_apps: bool) -> Callable[[str, str], tuple[str, str]]:
    """What a click on a name in a config's ``/cfg.info`` tree runs, and its ``edit``.

    A folder lists, a file in one does what its folder declares
    (``folder_ops.file_click``), and a file at the root what
    ``folders.ROOT_FILE_OPEN`` says (``root_file_click``): the config opens
    in its editor, the report and the log in the viewer (registry
    ``folder-links-declared``).  A file either prints passes its size, so a
    big one opens in the viewer instead.  Without a desktop (``gui_apps``)
    what would open in the viewer prints (registry
    ``links-print-without-desktop``).
    """
    data_dir = Path(config_path).parent
    stem = Path(config_path).stem

    def size_of(path: Path) -> int | None:
        try:
            return path.stat().st_size
        except OSError:
            return None

    def click(folder: str, name: str) -> tuple[str, str]:
        if folder:
            return file_click(folder, name, size_of(data_dir / folder / name), gui_apps=gui_apps)
        if name.endswith("/"):
            return folder_list_command(name.rstrip("/")), ""
        return root_file_click(stem, name, size_of(data_dir / name), gui_apps=gui_apps), ""

    return click


def _build_tree(
    config_path: str,
    entries: list[tuple[str, list[str]]],
    global_names: list[str] | None = None,
    *,
    gui_apps: bool,
) -> tuple[list[PieceLine | None], str]:
    """The tree as a page for the terminal, and as plain text for the report.

    The page names files only, each a link where its folder declares one;
    the report's tree appends size / created / modified to each file, its
    columns space-padded to line up in a monospace ``text`` fence.

    Args:
        config_path: Path to the config file.
        entries: The sections on disk (``_all_sections``).
        global_names: Optional global plugin filenames.
        gui_apps: Whether the session has a desktop the user sees: without
            one the folder's path is plain, since a click would open it in
            the file manager.

    Returns:
        The page's lines (``None`` a blank one) and the plain tree.
    """
    from termapy.tree_render import FileTree

    abs_root = Path(config_path).parent.resolve().as_posix() + "/"
    data_dir = Path(config_path).parent

    # Pad all file names to the longest one (across both top-level and
    # nested files, plus any global plugins) so the metadata columns
    # line up in the monospace markdown fence.
    name_width = 0
    for name, files in entries:
        if not name.endswith("/"):
            name_width = max(name_width, len(name))
        else:
            for fname in files:
                name_width = max(name_width, len(fname))
    for fname in global_names or []:
        name_width = max(name_width, len(fname))

    explore = Link("cfg.explore") if gui_apps else None
    page: list[PieceLine | None] = [PieceLine((Piece(abs_root, explore, "cyan"),))]
    click = _tree_click(config_path, gui_apps=gui_apps)
    page += [PieceLine(tuple(line)) for line in FileTree(entries, base_dir=data_dir).pieces(click)]
    plain_lines = [abs_root] + FileTree(
        entries,
        base_dir=data_dir,
        file_dates=True,
        color=False,
        name_width=name_width,
    ).render()

    if global_names:
        global_sections = [(fname, []) for fname in global_names]
        page += [None, PieceLine((Piece("plugin/ (global)", None, "cyan"),))]
        page += [
            PieceLine(tuple(line))
            for line in FileTree(global_sections, base_dir=global_plugins_dir()).pieces(
                lambda folder, name: ("", "")
            )
        ]

        plain_lines.append("")
        plain_lines.append("plugin/ (global)")
        plain_lines.extend(
            FileTree(
                global_sections,
                base_dir=global_plugins_dir(),
                file_dates=True,
                color=False,
                name_width=name_width,
            ).render()
        )

    return page, "\n".join(plain_lines)


def _info_record(
    config_path: str,
    entries: list[tuple[str, list[str]]],
    global_names: list[str],
    report_path: Path,
) -> dict[str, Any]:
    """``/cfg.info``'s data: the config, its folder and report, then its files by folder.

    Each file is a ``file_record``, the shape every ``.list`` answers, and
    the folders are a mapping from name to files, so an agent looks a
    folder up instead of reading the drawn tree.
    """
    data_dir = Path(config_path).parent
    return {
        "config": Path(config_path).stem,
        "folder": str(data_dir.resolve()),
        "report": str(report_path),
        "files": [file_record(data_dir / name) for name, _ in entries if not name.endswith("/")],
        "folders": {
            name.rstrip("/"): [file_record(data_dir / name / fname) for fname in files]
            for name, files in entries
            if name.endswith("/")
        },
        "global": {"plugin": [file_record(global_plugins_dir() / fname) for fname in global_names]},
    }


def _all_sections(config_path: str, writing: str = "") -> list[tuple[str, list[str]]]:
    """Build the sections list for a config: every file at its root, then every data folder that exists.

    The config comes first, then the rest of the root's files by name: its
    sidecars (the report, the log, the history) and anything else there,
    with ``writing``, a file about to be written (the report), among them.
    Data folders appear on first write, so an absent one is not listed --
    the tree shows what is on disk, not the maximum layout.
    """
    data_dir = Path(config_path).parent
    config_file = Path(config_path).name
    on_disk = set(_names(data_dir, "*"))
    others = sorted((on_disk | ({writing} if writing else set())) - {config_file})
    sections: list[tuple[str, list[str]]] = [(name, []) for name in (config_file, *others)]
    for spec in FOLDERS:
        folder = data_dir / spec.name
        if folder.is_dir():
            sections.append((f"{spec.name}/", _names(folder, spec.pattern)))
    return sections


# ── /cfg.info handler ──────────────────────────────────────────────────────────


# Trailing lines of the session log and the command history the report keeps.
_TAIL_LINES = 40


def _tail_section(title: str, path: Path) -> list[str]:
    """``## <title> (last N lines)`` over the end of ``path``, or nothing.

    A missing or empty file yields no section rather than an empty one.
    The fence is four backticks: device output can contain a
    three-backtick line, and a longer fence legitimately contains a
    shorter one.
    """
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if not lines:
        return []
    kept = lines[-_TAIL_LINES:]
    return [
        f"## {title} (last {len(kept)} lines)",
        "",
        "````text",
        *kept,
        "````",
        "",
    ]


def write_info_report(
    ctx: PluginContext, *, trigger: str
) -> tuple[Path, list[PieceLine | None], dict[str, Any]]:
    """Write ``<config>.md`` beside the config; return its path, the tree's page and its data.

    A ``Written`` line with the time and ``trigger`` (what caused the
    write), then folder tree, config, active custom buttons, and the tails
    of the session log and the command history.  Shared by ``/cfg.info``
    and the exit hook below, so the two can never disagree about what the
    report holds -- only about who wrote it, which the line records.

    Args:
        ctx: Plugin context.
        trigger: Phrase completing "Written <time> ...", e.g. ``"at exit"``.

    Raises:
        OSError: The folder could not be scanned or the file written.
        TypeError: The config holds a value ``json.dumps`` cannot encode.
        RuntimeError: The config is a bundled read-only template.
    """
    # The report this call writes belongs in its own tree, even the first time.
    entries = _all_sections(
        ctx.config_path, writing=sidecar_path(ctx.config_path, INFO_REPORT_SUFFIX).name
    )
    global_names = _names(global_plugins_dir(), FOLDER_PATTERNS[PLUGIN])
    page, plain_tree = _build_tree(
        ctx.config_path, entries, global_names, gui_apps=ctx.capabilities.gui_apps
    )

    cfg_display = {k: v for k, v in ctx.cfg.items() if k != "custom_buttons"}
    buttons = cfg_value(ctx.cfg, "custom_buttons")
    active = [button for button in buttons if button.get("enabled")]
    config_name = Path(ctx.config_path).stem

    md_lines: list[str] = [
        f"# Project: {config_name}",
        "",
        f"Written {datetime.now().isoformat(timespec='seconds')} {trigger}.",
        "",
        "```text",
        plain_tree,
        "```",
        "",
        "## Config",
        "",
        "```json",
        json.dumps(cfg_display, indent=4),
        "```",
        "",
    ]
    if active:
        md_lines.extend(
            [
                f"## Custom Buttons ({len(active)} active)",
                "",
                "```json",
                json.dumps(active, indent=4),
                "```",
                "",
            ]
        )
    session_log = ctx.internal.session_log_path()
    if session_log is not None:
        md_lines.extend(_tail_section("Log", session_log))
    md_lines.extend(_tail_section("History", Path(cfg_history_path(ctx.config_path))))

    cfg_data_dir(ctx.config_path)  # refuses the bundled template
    report_path = sidecar_path(ctx.config_path, INFO_REPORT_SUFFIX)
    report_path.write_text("\n".join(md_lines), encoding="utf-8")
    return report_path, page, _info_record(ctx.config_path, entries, global_names, report_path)


def _handler_info(ctx: PluginContext, args: str) -> CmdResult:
    """Write the project report and answer with the config's folder tree.

    A record answer (registry ``record-one-format``): the tree is the page,
    each name a link that does what its folder declares (registry
    ``folder-links-declared``), and the files by folder are the data; the
    report's path is the value.

    With ``--display``, also opens the report in the system viewer.  The
    option, not the command, needs the desktop, so the handler checks the
    capability itself and refuses before writing anything (registry
    ``gated-call-declares-need``).

    Args:
        ctx: Plugin context.
        args: ``"--display"`` to open report externally.
    """
    if ctx.flag("--display") and not ctx.capabilities.gui_apps:
        return CmdResult.fail(msg=f"--display requires {requires_text(['gui_apps'], ctx.prefix)}")
    try:
        report_path, page, record = write_info_report(ctx, trigger=f"by {ctx.prefix}cfg.info")
        if ctx.flag("--display"):
            ctx.fs.open_file(report_path)
    except OSError as e:
        return CmdResult.fail(msg=f"Info error: {e}")
    except TypeError as e:
        # json.dumps() hit a non-serializable value in the config.
        # Worth a specific message so the user knows what to fix.
        return CmdResult.fail(msg=f"Config has non-JSON value: {e}")
    return CmdResult.record(record, page, value=str(report_path))


def on_app_stop(ctx: PluginContext) -> None:
    """Rewrite the report at exit so it reflects the session just ended.

    Interactive sessions only, and never the one-shot ``--run`` / ``--exec``
    forms: a server loading a config, or a script, must not write into the
    config folder as a side effect.  Silent, including on failure -- the
    explicit command is the loud form.  The history and the log are
    written as they grow, so the tails are this session's.
    """
    if not ctx.config_path or ctx.is_oneshot() or not ctx.capabilities.interactive:
        return
    try:
        write_info_report(ctx, trigger="at exit")
    except (OSError, TypeError, RuntimeError):
        diag_log.exception("info report at exit failed")


# ── Dynamic long_help ─────────────────────────────────────────────────────────

_CFG_PROSE = """\
Three modes:
  {prefix}cfg                  - TUI: open Cfg picker.  CLI: list configs.
  {prefix}cfg baud_rate        - show current value of 'baud_rate'
  {prefix}cfg baud_rate 115200 - change it for the session ({prefix}cfg.save keeps it)

The value is read as the key's type: a number, text, a boolean word
({prefix}help boolean), or one of a key's fixed values in any case
(parity, json_fmt.indent, custom_buttons_side, ...).  A list key
(custom_buttons) takes JSON, the rest of the line.
A key inside a section is named by its path (json_fmt.indent) or,
when no other section has one, its own name (baud_rate); a section
is set one key at a time.
A change lasts for this session; {prefix}cfg.save keeps it in the
config file.

Use {prefix}cfg.dump to print every key/value pair as JSON."""


def _cfg_long_help(ctx: PluginContext) -> str:
    """Green status line (active cfg + total count) prepended to the prose."""
    return compose(cfg_status(ctx), _CFG_PROSE)


# ── COMMAND (must be at end of file) ──────────────────────────────────────────
COMMAND = Command(
    group="terminal",
    name="cfg",
    args="{key {value}}",
    help="Show or set config values.",
    intro=(
        "A config is one device's settings: a JSON file in its own folder, with that "
        "device's scripts, logs and captures beside it. Create, load, edit and change"
        " configs here."
    ),
    long_help=_cfg_long_help,
    handler=_handler,
    picker="cfg",
    sub_commands={
        "list": Command(
            help="List all config files.",
            handler=_handler_list,
            shows=True,
            state=True,
        ),
        "load": Command(
            args="<name>",
            help="Load a different config in this session (hot-swap).",
            long_help=(
                "Puts the session where a fresh start on that config would: what "
                "this session changed is gone, including settings, user variables, "
                "{prefix}env.set values, counters and the device profile.  A capture or a "
                "recording stops.  The port opens only if the config says "
                "auto_connect.  What you asked for at launch, such as --no-color or "
                "--quiet, still holds."
            ),
            handler=_handler_load,
            picker="cfg",
        ),
        "loaded": Command(
            help="Show what the config load loaded: plugins, symbols, devices.",
            long_help=(
                "The table every config load reports, at startup and on a "
                "switch: one row per plugin file, symbol table and device file "
                "the load read, from the global layer and the config's own, "
                "with what each registered.  A file that failed is a row with "
                "its error.  It goes to the session log, and to the screen too "
                "when quiet_start is off.  "
                "Under MCP the profile auto-loaded on connect is a row too.  "
                "Later imports and loads ({prefix}sym.import, {prefix}dev.import, "
                "{prefix}profile.load) answer for themselves and are not added."
            ),
            handler=_handler_loaded,
            shows=True,
            state=True,
        ),
        "new": Command(
            args="<name> <port> {baud} {mode} {cr|lf|crlf} {echo|noecho} {custom=<bool>}",
            help="Create a config for a port; {prefix}cfg.load <name> switches to it.",
            long_help=(
                "Create config <name> (title <name>) for <port>, where "
                "{prefix}cfg.list looks, set to connect when it loads.  The "
                "settings after the port are {prefix}port.connect's, in any "
                "order: baud, frame (8N1 or N81), cr|lf|crlf, echo|noecho, and "
                "custom=true for a rate off the standard list; unset ones are "
                "115200 8N1.  It creates and does not load: {prefix}cfg.load "
                "<name> switches to it.\n"
                "\n"
                "A config already there is replaced only after you say yes, "
                "and then only its .cfg; the scripts and data in its folder "
                "stay.  MCP has no one to ask, so it refuses.  termapy --new "
                "NAME PORT [SETTING ...] does the same from the command line "
                "and starts the new config."
            ),
            handler=_handler_new,
            needs=CapabilitySet(edit_files=True),
            picker="setup",
        ),
        "delete": Command(
            args="<name>",
            help="Delete a config and its whole folder (asks first).",
            long_help=(
                "Delete config <name> and everything in its folder: the .cfg, "
                "run scripts, profile, logs and captures.  Asks first.  The "
                "active config can go too: the session is left with no config "
                "loaded, as termapy starts when it finds none.  A config that "
                "another program holds open is refused with nothing removed.  "
                "Its desktop launcher, if any, goes too."
            ),
            handler=_handler_delete,
            needs=CapabilitySet(manage_files=True),
            safety="destructive",
        ),
        "save": Command(
            args="{name}",
            help="Write the settings this session changed into the config file.",
            long_help=(
                "A setter ({prefix}term.echo on), a setting button or {prefix}cfg <key> "
                "<value> changes a setting for this session; {prefix}cfg.save writes "
                "every one changed into the config file, and only those, over the "
                "file as written.  The setting buttons' * marks what it would "
                "write.  In the TUI, leaving with unsaved settings asks first; its "
                "Save does the same.\n"
                "\n"
                "In a scratch session (scratch-COM3) a name renames the config after the "
                "save, as {prefix}cfg.rename does: {prefix}cfg.save bench keeps the "
                "port's settings, history and log under bench.  The TUI's question "
                "offers the same name field."
            ),
            handler=_handler_save,
            needs=CapabilitySet.EDIT_FILES,
        ),
        "rename": Command(
            args="<name> <new>",
            help="Rename a config, folder and file together.",
            long_help=(
                "Rename config <name> to <new>: its folder, its .cfg and every "
                "stem-named file (history, log, profile, symbols) move "
                "together.  A title that was the old name becomes the new one; "
                "a title you set is kept.  Nothing is overwritten.  Renaming the active "
                "config asks about unsaved settings first, as a load does, "
                "then loads it under the new name.  Its desktop launcher, if "
                "any, is removed -- {prefix}cfg.icon makes a new one."
            ),
            handler=_handler_rename,
            needs=CapabilitySet(manage_files=True),
        ),
        "info": Command(
            args="",
            flags={"--display": "Open full report in the system viewer."},
            help="Print project summary (tree + config + buttons).",
            handler=_handler_info,
            cfg={"custom_buttons": "the enabled buttons, in the report"},
            needs=CapabilitySet.CONFIG_LOADED,
        ),
        "explore": Command(
            help="Open config directory in file explorer.",
            handler=_handler_explore,
            shows=True,
            needs=CapabilitySet.CONFIG_GUI_APPS,
        ),
        "edit": edit_cfg_command(),
        "dump": Command(
            help="Print the config in memory as JSON to the terminal.",
            handler=_handler_dump,
            shows=True,
        ),
        "file": Command(
            help="Print a file from the config folder to the terminal.",
            flags={"--display": "Open the file in the system viewer instead of printing it."},
            handler=_handler_file,
            shows=True,
            needs=CapabilitySet.CONFIG_LOADED,
            params=[
                ParamSpec(
                    "name",
                    "path",
                    positional=True,
                    required=True,
                    rest=True,
                    help="file relative to the config folder (subfolders allowed)",
                ),
            ],
        ),
        "show": Command(
            help="Open the current config file in the system viewer.",
            handler=_handler_show,
            shows=True,
            needs=CapabilitySet.CONFIG_GUI_APPS,
        ),
        "help": Command(
            help="Show {prefix}cfg help.",
            handler=_handler_help,
            shows=True,
        ),
        # Desktop/menu launchers only make sense on a graphical host, and
        # creating one spawns a subprocess (PowerShell on Windows).  Gate
        # the whole family on gui_apps -- like /cfg.show / /cfg.explore --
        # so a headless MCP peer can't write a launcher or spawn a process.
        # (needs is per-command: subcommands don't inherit the parent's.)
        "icon": Command(
            args="{--force}",
            help="Create a desktop / menu launcher for the current cfg.",
            intro=(
                "A desktop or menu launcher that opens this config directly: create one, list"
                " them, or remove one."
            ),
            long_help=_ICON_LONG_HELP,
            handler=_handler_icon,
            cfg={"title": "names the launcher"},
            flags=_ICON_FLAGS,
            needs=CapabilitySet.CONFIG_GUI_APPS.union(CapabilitySet.EDIT_FILES),
            sub_commands={
                "remove": Command(
                    help="Delete the launcher for the current cfg.",
                    handler=_handler_icon_remove,
                    cfg={"title": "names the launcher it removes"},
                    needs=CapabilitySet.CONFIG_GUI_APPS.union(CapabilitySet.EDIT_FILES),
                    safety="mutable",
                ),
                "list": Command(
                    help=("List every termapy launcher this platform can see."),
                    handler=_handler_icon_list,
                    shows=True,
                    needs=CapabilitySet.GUI_APPS,
                ),
            },
        ),
    },
)
