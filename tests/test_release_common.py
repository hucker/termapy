"""A release ships only what git tracks: the release scripts refuse a stray file in the package folder.

``uv build`` bundles every file under ``src/termapy/``, ignored by git or
not, so two empty ``.coverage`` databases rode in the 0.83.0 wheel and sdist
(found 2026-12-02).  The check runs real git against a throwaway repository,
since what it relies on is how ``git status`` reports ignored files.
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SCRIPTS_DIR = _REPO_ROOT / "scripts"
sys.path.insert(0, str(_SCRIPTS_DIR))

from release_common import stray_package_files  # noqa: E402 -- scripts/ prepended to sys.path above

pytestmark = pytest.mark.rule("release-ships-tracked-files")


def _write(root: Path, rel: str, text: str = "x") -> None:
    """Write ``text`` to ``rel`` under ``root``, making its folders."""
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A git repository whose package folder holds one tracked file and ignores ``.coverage``."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    _write(tmp_path, ".gitignore", ".coverage\n__pycache__/\n")
    _write(tmp_path, "src/termapy/app.py")
    subprocess.run(["git", "add", "src/termapy/app.py"], cwd=tmp_path, check=True)
    return tmp_path


def test_an_ignored_or_untracked_file_in_the_package_is_a_stray(repo):
    """An ignored file (the shipped .coverage) and a never-added file in the package folder are both found."""
    # Arrange
    _write(repo, "src/termapy/html/.coverage")
    _write(repo, "src/termapy/notes.txt")

    # Act
    actual = sorted(stray_package_files(cwd=repo))

    # Assert
    expected = ["src/termapy/html/.coverage", "src/termapy/notes.txt"]
    assert actual == expected, "every file git does not track would ship in the wheel"


def test_caches_and_files_outside_the_package_are_not_strays(repo):
    """Bytecode caches, which uv_build drops, and files beside the package folder are left alone."""
    # Arrange
    _write(repo, "src/termapy/__pycache__/app.cpython-314.pyc")
    _write(repo, ".coverage")
    _write(repo, "src/termapy.egg-info/PKG-INFO")

    # Act
    actual = stray_package_files(cwd=repo)

    # Assert
    assert actual == [], "none of these goes into the wheel"


@pytest.mark.parametrize("script", ["release_prep.py", "release_publish.py"])
def test_each_release_script_runs_the_check(script):
    """release_prep checks before it cuts the branch, release_publish again before it merges anything."""
    # Arrange
    tree = ast.parse((_SCRIPTS_DIR / script).read_text(encoding="utf-8"))

    # Act
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "assert_package_holds_only_tracked_files"
    ]

    # Assert
    assert len(calls) == 1, f"{script} refuses a stray file before a release ships it"
