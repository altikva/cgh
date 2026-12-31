# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Which directory `cgh index` works on. Each test runs the real
#              command in its own process, with a home directory of its own,
#              so the user's ~/.cgh and ~/.claude are never read or written.

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from cgh.cli.commands_init import _claude_hook_specs
from cgh.cli.init_report import shell_command

REPO = Path(__file__).resolve().parents[2]


def _cgh(
    cwd: Path, *argv: str, home: Path, answer: str = "", timeout: int = 120
) -> subprocess.CompletedProcess[str]:
    home.mkdir(exist_ok=True)
    env = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "PYTHONPATH": str(REPO),
        "PYTHONIOENCODING": "utf-8",
        "CGH_NO_PROGRESS": "1",
        "COLUMNS": "400",
    }
    return subprocess.run(
        [sys.executable, "-P", "-m", "cgh", *argv],
        cwd=cwd,
        env=env,
        input=answer,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout,
    )


def _project(path: Path, source: str) -> Path:
    """A directory with its own .cgh/ and one source file."""
    (path / ".cgh").mkdir(parents=True)
    (path / source).write_text("def f():\n    pass\n", encoding="utf-8")
    return path


def _state(root: Path) -> dict[str, bytes]:
    """Every file of the index, by name, with its content."""
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.fixture
def workspace(tmp_path):
    """An indexed parent and, inside it, a child that has no index."""
    parent = _project(tmp_path / "ws", "top.py")
    child = parent / "my child"
    child.mkdir()
    (child / "m.py").write_text("def g():\n    pass\n", encoding="utf-8")
    run = _cgh(parent, "index", home=tmp_path / "home")
    assert run.returncode == 0, run.stderr
    return parent.resolve(), child.resolve()


@pytest.mark.parametrize("state_dir", [".cgh", ".codegraph"])
@pytest.mark.parametrize("before_command", [False, True])
def test_another_directory_under_an_index_is_refused(
    workspace, tmp_path, state_dir, before_command
):
    parent, child = workspace
    (parent / ".cgh").rename(parent / state_dir)
    before = _state(parent)

    root = ["--root", "my child"]
    argv = [*root, "index"] if before_command else ["index", *root]
    run = _cgh(parent, *argv, home=tmp_path / "home")

    assert run.returncode == 2
    assert _state(parent) == before
    assert [p.name for p in child.iterdir()] == ["m.py"]
    assert f"{child} has no cgh index, but its parent {parent} has one" in run.stderr
    # The path holds a space: the commands must survive a copy and paste.
    assert f"cgh init --root {shell_command([str(child)])}\n" in run.stderr
    assert f"cgh index --root {shell_command([str(parent)])}\n" in run.stderr


def test_the_home_directory_is_never_offered_as_the_index_to_refresh(tmp_path):
    """~/.cgh holds the user's settings, it does not make home a project."""
    home = tmp_path / "home"
    (home / ".cgh").mkdir(parents=True)
    (home / "new").mkdir()

    run = _cgh(home, "index", "--root", "new", home=home)

    assert run.returncode == 2
    assert "cgh init --root" in run.stderr
    assert "cgh index --root" not in run.stderr
    assert _state(home) == {}


def test_a_root_with_its_own_index_is_indexed(workspace, tmp_path):
    parent, child = workspace
    (child / ".cgh").mkdir()
    before = _state(parent / ".cgh")

    run = _cgh(parent, "index", "--root", "my child", home=tmp_path / "home")

    assert run.returncode == 0, run.stderr
    assert (child / ".cgh" / "scan_meta.json").is_file()
    assert _state(parent / ".cgh") == before


def _hook_argv() -> list[str]:
    """The arguments of the reindex command `cgh setup claude` installs."""
    command = next(
        s["command"]
        for s in _claude_hook_specs("cgh")
        if s["marker"] == "cgh-reindex-on-commit"
    )
    return shlex.split(command.split("2>")[0])[1:]


@pytest.mark.parametrize("argv", [["index"], _hook_argv()], ids=["bare", "hook"])
def test_from_a_subdirectory_the_parent_is_refreshed(workspace, tmp_path, argv):
    parent, child = workspace
    (child / "added.py").write_text("def h():\n    pass\n", encoding="utf-8")
    before = _state(parent / ".cgh")

    run = _cgh(child, *argv, home=tmp_path / "home")

    assert run.returncode == 0, run.stderr
    assert f"Using cgh root: {parent}" in run.stderr
    assert _state(parent / ".cgh") != before
    assert not (child / ".cgh").exists()


def test_root_given_before_the_command_is_kept(tmp_path):
    here = _project(tmp_path / "here", "here.py")
    there = _project(tmp_path / "there", "there.py")

    run = _cgh(here, "--root", str(there), "index", home=tmp_path / "home")

    assert run.returncode == 0, run.stderr
    assert (there / ".cgh" / "scan_meta.json").is_file()
    assert _state(here / ".cgh") == {}
