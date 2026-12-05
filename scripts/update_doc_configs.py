"""Update tagged config examples in help docs to match DEFAULT_CFG.

Finds <!-- validate-config-keys --> tags in markdown files, parses the
next JSON code block, and rewrites it with all current config keys in
DEFAULT_CFG order (config.ordered_cfg, the order termapy writes a config
in) when a key is missing or unknown, the version is stale, or the order
is off. Preserves non-default values from the original example (e.g.
realistic port names, custom buttons).

Usage:
    python scripts/update_doc_configs.py

Called automatically by release_prep.py. Can also be run standalone
after adding a new config key.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# Allow running as `python scripts/update_doc_configs.py`
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

CONFIG_TAG = "<!-- validate-config-keys -->"
REPO_ROOT = Path(__file__).resolve().parent.parent
HELP_DIR = REPO_ROOT / "src" / "termapy" / "help"


def _find_tagged_blocks() -> list[tuple[Path, int]]:
    """Find (file_path, tag_line_number) for each tagged block."""
    md_files = list(HELP_DIR.glob("*.md")) + [REPO_ROOT / "README.md"]
    results = []
    for md_path in sorted(md_files):
        lines = md_path.read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(lines):
            if CONFIG_TAG in line:
                results.append((md_path, i))
    return results


def _extract_json(lines: list[str], tag_line: int) -> tuple[dict, int, int] | None:
    """Extract and parse the JSON block after tag_line.

    Returns (parsed_dict, start_line, end_line) or None.
    """
    start = None
    end = None
    for i in range(tag_line + 1, len(lines)):
        if lines[i].strip().startswith("```json"):
            start = i + 1
        elif start is not None and lines[i].strip() == "```":
            end = i
            break
    if start is None or end is None:
        return None
    json_text = "\n".join(lines[start:end])
    return json.loads(json_text), start, end


def update_doc_configs() -> list[str]:
    """Update all tagged config examples. Returns list of updated file descriptions."""
    from termapy.config import ordered_cfg
    from termapy.defaults import default_cfg
    from termapy.migration import CURRENT_CONFIG_VERSION, VERSION_KEY, config_version

    defaults = default_cfg()
    expected_keys = set(defaults.keys())
    updated = []

    for file_path, tag_line in _find_tagged_blocks():
        text = file_path.read_text(encoding="utf-8")
        lines = text.splitlines()

        result = _extract_json(lines, tag_line)
        if result is None:
            print(f"  WARN: {file_path.name}:{tag_line + 1} - no JSON block found after tag")
            continue

        example_cfg, start, end = result
        actual_keys = set(example_cfg.keys())
        missing = expected_keys - actual_keys
        unknown = actual_keys - expected_keys
        version_stale = config_version(example_cfg) != CURRENT_CONFIG_VERSION
        # json.dumps keeps key order, so this compares nested keys' order too.
        out_of_order = json.dumps(example_cfg) != json.dumps(ordered_cfg(example_cfg))

        if not missing and not unknown and not version_stale and not out_of_order:
            print(f"  OK   {file_path.name}:{tag_line + 1}")
            continue

        # Build updated config in DEFAULT_CFG key order
        new_cfg = {}
        for key in defaults:
            if key == "custom_buttons":
                new_cfg[key] = example_cfg.get(key, defaults[key])
            elif key in example_cfg:
                new_cfg[key] = example_cfg[key]
            else:
                new_cfg[key] = defaults[key]
        new_cfg[VERSION_KEY] = CURRENT_CONFIG_VERSION

        # Unknown keys were left out above; nested keys take their order here.
        json_text = json.dumps(ordered_cfg(new_cfg), indent=4)
        new_lines = json_text.split("\n")

        # Rewrite the block in the file
        all_lines = text.splitlines(keepends=True)
        # Find the actual start/end in the keepends version
        s = None
        e = None
        for i in range(tag_line + 1, len(all_lines)):
            if all_lines[i].strip().startswith("```json"):
                s = i + 1
            elif s is not None and all_lines[i].strip() == "```":
                e = i
                break
        if s is not None and e is not None:
            new_block = [line + "\n" for line in new_lines]
            all_lines[s:e] = new_block
            file_path.write_text("".join(all_lines), encoding="utf-8")

        changes = []
        if missing:
            changes.append(f"added {sorted(missing)}")
        if unknown:
            changes.append(f"removed {sorted(unknown)}")
        if version_stale:
            changes.append(f"version {config_version(example_cfg)} -> {CURRENT_CONFIG_VERSION}")
        if out_of_order:
            changes.append("reordered")
        desc = f"{file_path.name}:{tag_line + 1} - {', '.join(changes)}"
        print(f"  FIXED {desc}")
        updated.append(desc)

    return updated


# ── Config field-reference table sync ─────────────────────────────────────────
#
# The reference tables in README.md / config.md restate every cfg key.  The
# Field, Default and Takes effect columns and the column alignment are
# mechanical (they drift whenever a key is renamed/added/removed), so we
# regenerate them from CFG_KEYS; the hand-written Description column is
# preserved verbatim.  A renamed-away key drops out; a new key gets a flagged
# TODO row so the author notices it needs a description.

import re  # noqa: E402 -- local to the table-sync section

from termapy.migration import VERSION_KEY  # noqa: E402 -- after the sys.path insert

REF_FILES = [HELP_DIR / "config.md"]  # config.md is the single canonical table
REF_START_RE = re.compile(r"<!-- config-reference:start.*?-->", re.DOTALL)
REF_END = "<!-- config-reference:end -->"
_ROW_SPLIT = re.compile(r"(?<!\\)\|")  # split on unescaped pipes

# The version key is auto-managed by the migration system, not a user setting;
# the reference table omits it by convention.
_REF_SKIP = {VERSION_KEY}


# Sections whose keys are set one at a time (/cfg baud_rate, /term.json_fmt.indent)
# get a row per key; any other section is one row.
_REF_EXPANDED = {"serial", "json_fmt"}


def _flat_default_map() -> dict:
    """Display-key -> default value.  An expanded section's keys are dotted keys."""
    from termapy.defaults import default_cfg

    out: dict = {}
    for k, v in default_cfg().items():
        if k in _REF_SKIP:
            continue
        if k in _REF_EXPANDED and isinstance(v, dict):
            for sk, sv in v.items():
                out[f"{k}.{sk}"] = sv
        else:
            out[k] = v
    return out


def _fmt_default(v: object) -> str:
    """Render a default value for a table cell (escapes shown, containers short)."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, dict):
        return "{...}"
    if isinstance(v, list):
        return "[]" if not v else f"[{len(v)} entries]"
    if isinstance(v, str):
        if v == "":
            return '""'
        escaped = v.encode("unicode_escape").decode("ascii")
        # A default with edge whitespace (cli_prompt's "$(CFG)> ") is quoted:
        # the space is part of the value, and a code span would hide it
        # (and trip markdownlint MD038).
        return f'"{escaped}"' if v != v.strip() else escaped
    return str(v)


def _esc_cell(s: str) -> str:
    return s.replace("|", r"\|")


def _applies_cell(key: str) -> str:
    """When a change to ``key`` takes effect, as ``/help <key>`` says it; a section's row, the moment its keys share."""
    from termapy.defaults import CFG_KEYS, applies_text

    moments = {
        record.applies
        for record in CFG_KEYS
        if record.applies is not None and (record.path == key or record.path.startswith(f"{key}."))
    }
    if len(moments) != 1:
        raise ValueError(
            f"{key}: its keys take effect at different moments; add it to _REF_EXPANDED"
        )
    return applies_text(moments.pop())


def _sync_reference_table(path: Path, write: bool = True) -> str | None:
    text = path.read_text(encoding="utf-8")
    mstart = REF_START_RE.search(text)
    if not mstart or REF_END not in text:
        return None
    end_idx = text.index(REF_END)
    block = text[mstart.end() : end_idx]

    defaults = _flat_default_map()
    descriptions: dict[str, str] = {}  # field -> its hand-written description
    for line in block.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in _ROW_SPLIT.split(line)]
        if len(cells) < 4:
            continue
        field_cell = cells[1]
        if field_cell == "Field" or set(field_cell) <= set("-: "):
            continue  # header / separator row
        # The last cell, so a table from before a generated column was added still reads.
        descriptions[field_cell.strip("`")] = cells[-2]
    # One row per key in DEFAULT_CFG's order, the order of the file itself; a
    # key renamed away drops out, and a new key gets a flagged row so the
    # author writes its description.
    rows = [(key, descriptions.get(key, "TODO: describe this key")) for key in defaults]

    field_cells = [f"`{f}`" for f, _ in rows]
    default_cells = [f"`{_esc_cell(_fmt_default(defaults[f]))}`" for f, _ in rows]
    applies_cells = [_applies_cell(f) for f, _ in rows]
    descs = [d for _, d in rows]
    # Align the three mechanical columns (Field, Default, Takes effect); leave
    # Description at its natural width -- padding it to the longest cell
    # (serial.port runs ~250 chars) would make every row absurdly wide.
    w1 = max([len("Field")] + [len(c) for c in field_cells])
    w2 = max([len("Default")] + [len(c) for c in default_cells])
    w3 = max([len("Takes effect")] + [len(c) for c in applies_cells])
    out = [
        f"| {'Field':<{w1}} | {'Default':<{w2}} | {'Takes effect':<{w3}} | Description |",
        f"| {'-' * w1} | {'-' * w2} | {'-' * w3} | --- |",
    ]
    for fc, dc, ac, desc in zip(field_cells, default_cells, applies_cells, descs):
        out.append(f"| {fc:<{w1}} | {dc:<{w2}} | {ac:<{w3}} | {desc} |")

    new_text = text[: mstart.end()] + "\n" + "\n".join(out) + "\n" + text[end_idx:]
    if new_text != text:
        if write:
            path.write_text(new_text, encoding="utf-8")
        return path.name
    return None


def sync_reference_tables(check: bool = False) -> list:
    """Regenerate Field/Default/Takes effect/alignment in each marked reference table.

    With ``check=True`` nothing is written; the returned list names the files
    that WOULD change (i.e. have drifted).  Used by the freshness test.
    """
    updated = []
    for p in REF_FILES:
        if p.exists() and (r := _sync_reference_table(p, write=not check)):
            updated.append(f"{r} field-reference table")
    return updated


if __name__ == "__main__":
    print("Updating config examples in documentation...")
    results = update_doc_configs()
    results += sync_reference_tables()
    if results:
        print(f"\nUpdated {len(results)} item(s). Review the diffs.")
        for r in results:
            print(f"  - {r}")
    else:
        print("\nAll examples and reference tables are current.")
