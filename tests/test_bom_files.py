"""A file a person writes, saved with a UTF-8 byte-order mark, reads as if it had none.

Windows editors (and PowerShell's ``Set-Content -Encoding utf8``) start a
UTF-8 file with the three bytes ``EF BB BF``.  Read as plain UTF-8 they
become an invisible first character: a script's first line stopped being
a command (found 2026-11-07), and a config failed to parse as JSON.  Every
reader of a script, a config, a protocol file or a profile decodes with
``utf-8-sig``, which skips the mark when it is there and changes nothing
when it is not.
"""

from __future__ import annotations

import copy
import json

import pytest

from termapy.config import load_config
from termapy.defaults import DEFAULT_CFG
from termapy.migration import VERSION_KEY

_BOM = b"\xef\xbb\xbf"


def test_a_scripts_first_line_runs(cli, tmp_path, capsys):
    """A .run saved with a byte-order mark runs its first line as the command it is."""
    # Arrange
    script = tmp_path / "bom.run"
    script.write_bytes(_BOM + b"/print bom-first-line\n/print bom-second-line\n")
    capsys.readouterr()

    # Act
    cli.repl.dispatch_full(f"/run {script}")
    out = capsys.readouterr().out

    # Assert
    assert "bom-first-line" in out, f"the first line ran:\n{out}"
    assert "bom-second-line" in out, "and the rest after it"


def test_a_config_loads(tmp_path):
    """A .cfg saved with a byte-order mark loads, its values intact."""
    # Arrange
    cfg = copy.deepcopy(DEFAULT_CFG)
    cfg["title"] = "Gerät"  # a non-ASCII value: read as UTF-8, not the platform's code page
    path = tmp_path / "bom" / "bom.cfg"
    path.parent.mkdir()
    path.write_bytes(_BOM + json.dumps(cfg, ensure_ascii=False).encode("utf-8"))

    # Act
    loaded = load_config(str(path))

    # Assert
    assert loaded["title"] == "Gerät", "the mark is skipped and the text is UTF-8"


def _bom_config(tmp_path, cfg: dict):
    """``cfg`` written as ``tmp_path/bom/bom.cfg`` with a byte-order mark and its non-ASCII text as UTF-8."""
    path = tmp_path / "bom" / "bom.cfg"
    path.parent.mkdir()
    path.write_bytes(_BOM + json.dumps(cfg, ensure_ascii=False).encode("utf-8"))
    return path


def _check(path, capsys) -> tuple[int, dict]:
    """``termapy --check <path>``'s exit code and JSON answer (``cli_flags.run_check``)."""
    from termapy.cli_flags import run_check
    from termapy.cli_modes import CheckArgs

    capsys.readouterr()
    with pytest.raises(SystemExit) as stop:
        run_check(CheckArgs(config=str(path)))
    return int(stop.value.code or 0), json.loads(capsys.readouterr().out)


@pytest.mark.rule("config-file-read-once")
def test_every_reader_of_a_config_reads_the_mark_the_same(tmp_path, capsys):
    """--check and the config editor read a BOM'd .cfg as a load does: the editor keeps its $(env.X) template."""
    # Arrange
    from termapy.dialogs.config_editor import ConfigEditor

    cfg = copy.deepcopy(DEFAULT_CFG)
    cfg["serial"] = {**cfg["serial"], "port": "COM3"}
    cfg["title"] = "$(env.TERMAPY_BOM_TITLE)"
    path = _bom_config(tmp_path, cfg)

    # Act
    code, answer = _check(path, capsys)
    editor = ConfigEditor({**cfg, "title": "expanded"}, str(path))

    # Assert
    assert (code, answer["status"]) == (0, "ok"), f"--check failed on the mark: {answer}"
    assert editor._disk_cfg["title"] == "$(env.TERMAPY_BOM_TITLE)", (
        "the editor shows the file, not the expanded config a Save would bake in"
    )


@pytest.mark.rule("config-file-read-once")
def test_check_answers_for_the_config_a_load_sees(tmp_path, capsys):
    """--check refuses a config a newer termapy wrote, as a load does, and writes nothing to one it passes."""
    # Arrange
    from termapy.config import CURRENT_CONFIG_VERSION

    newer = tmp_path / "newer.cfg"
    newer.write_text(json.dumps({VERSION_KEY: CURRENT_CONFIG_VERSION + 1}), encoding="utf-8")
    sparse = tmp_path / "sparse.cfg"
    sparse.write_text(
        json.dumps({VERSION_KEY: CURRENT_CONFIG_VERSION, "serial": {"port": "COM3"}}),
        encoding="utf-8",
    )
    before = sparse.read_bytes()

    # Act
    newer_code, newer_answer = _check(newer, capsys)
    sparse_code, sparse_answer = _check(sparse, capsys)

    # Assert
    assert (newer_code, newer_answer["status"]) == (1, "error"), (
        f"it said ok to a file this termapy will not load: {newer_answer}"
    )
    assert "newer termapy" in newer_answer["message"], newer_answer
    assert (sparse_code, sparse_answer["status"]) == (0, "ok"), sparse_answer
    assert sparse.read_bytes() == before, (
        "a load writes the backfilled keys; --check writes nothing"
    )


@pytest.mark.rule("config-file-read-once")
def test_a_config_that_is_not_an_object_is_refused_by_name(tmp_path):
    """A .cfg holding a JSON list is refused with what it is, not a failure deep in the load."""
    # Arrange
    from termapy.config import read_config_file

    path = tmp_path / "list.cfg"
    path.write_text("[1, 2]", encoding="utf-8")

    # Act / Assert
    with pytest.raises(ValueError, match="Not a JSON object"):
        read_config_file(path)
