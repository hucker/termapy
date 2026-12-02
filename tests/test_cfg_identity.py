"""A file is read as a config only if it is one, and anything else is left as it was.

A config is a ``.cfg`` file holding a JSON object with an integer
``termapy_cfg_ver`` (``config_version`` before v44), and
``config.read_config_file`` checks that before any caller migrates,
backfills, writes it back or prepares its folder (registry
``cfg-identity-before-write``).  Before, any JSON object passed: a
``package.json`` named by mistake was rewritten as a termapy config, with a
``.gitignore`` beside it (fuzz 2026-11-30, finding 5).
"""

from __future__ import annotations

import json

import pytest

from termapy.config import check_config, load_config, read_config_file
from termapy.migration import CURRENT_CONFIG_VERSION, VERSION_KEY

pytestmark = pytest.mark.rule("cfg-identity-before-write")

_PACKAGE_JSON = '{\n  "name": "my-web-app",\n  "version": "1.0.0"\n}\n'


def _folder_state(folder) -> dict[str, bytes]:
    """Every file under ``folder`` by relative path, with its bytes."""
    return {
        str(path.relative_to(folder)): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


def test_a_json_file_named_as_a_config_is_refused_and_left_alone(tmp_path):
    """A package.json is refused for its extension, and its folder is byte for byte as it was."""
    # Arrange
    package = tmp_path / "package.json"
    package.write_text(_PACKAGE_JSON, encoding="utf-8")
    before = _folder_state(tmp_path)

    # Act
    with pytest.raises(
        ValueError, match=r"Not a termapy config: .*package\.json \(a config is a \.cfg file\)"
    ):
        load_config(str(package))

    # Assert
    assert _folder_state(tmp_path) == before, "nothing written: no rewrite, no .gitignore"


@pytest.mark.parametrize(
    "content",
    [
        '{"serial": {"port": "COM250"}}',
        '{"termapy_cfg_ver": "44"}',
        '{"termapy_cfg_ver": true}',
        '{"version": "1.0.0"}',
    ],
    ids=["no-version", "version-text", "version-bool", "someone-elses-version"],
)
def test_a_cfg_without_an_integer_version_is_refused_and_left_alone(tmp_path, content):
    """A .cfg whose JSON carries no integer termapy_cfg_ver is no config, and nothing is written."""
    # Arrange
    folder = tmp_path / "rig"
    folder.mkdir()
    path = folder / "rig.cfg"
    path.write_text(content, encoding="utf-8")
    before = _folder_state(tmp_path)

    # Act
    with pytest.raises(
        ValueError, match=rf"Not a termapy config: .*rig\.cfg \(it has no {VERSION_KEY}\)"
    ):
        load_config(str(path))

    # Assert
    assert _folder_state(tmp_path) == before, "nothing written beside or over the file"


def test_a_config_from_before_v44_loads_and_takes_the_new_key(tmp_path):
    """A config carrying config_version is one; a load renames the key to termapy_cfg_ver."""
    # Arrange
    folder = tmp_path / "rig"
    folder.mkdir()
    path = folder / "rig.cfg"
    path.write_text(json.dumps({"config_version": 43, "title": "bench"}), encoding="utf-8")

    # Act
    cfg = load_config(str(path))
    written = read_config_file(path)

    # Assert
    assert cfg[VERSION_KEY] == CURRENT_CONFIG_VERSION, "the load migrated it to this version"
    assert "config_version" not in written, "the old name is gone from the file"
    assert written[VERSION_KEY] == CURRENT_CONFIG_VERSION, "the file carries the new key"
    assert written["title"] == "bench", "the user's settings survived the migration"


def test_a_config_from_before_v44_checks_clean_and_is_left_as_written(tmp_path):
    """--check migrates in memory, so config_version is renamed before validation and the file keeps it."""
    # Arrange
    folder = tmp_path / "rig"
    folder.mkdir()
    path = folder / "rig.cfg"
    path.write_text(
        json.dumps({"config_version": 43, "serial": {"port": "DEMO"}}), encoding="utf-8"
    )
    before = _folder_state(tmp_path)

    # Act
    warnings = check_config(path)

    # Assert
    assert warnings == [], "the old key is the migration's input, never an unknown key"
    assert _folder_state(tmp_path) == before, "a check writes nothing"


def test_a_current_config_loads_twice_unchanged(tmp_path):
    """A config at this version loads, and a second load reads back what the first wrote."""
    # Arrange
    folder = tmp_path / "rig"
    folder.mkdir()
    path = folder / "rig.cfg"
    path.write_text(json.dumps({VERSION_KEY: CURRENT_CONFIG_VERSION}), encoding="utf-8")
    first = load_config(str(path))
    written = path.read_bytes()

    # Act
    second = load_config(str(path))

    # Assert
    assert second == first, "the same config both times"
    assert path.read_bytes() == written, "the second load wrote nothing"
