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
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _cgh(cwd: Path, *argv: str, home: Path) -> subprocess.CompletedProcess[str]:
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
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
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


def test_root_given_before_the_command_is_kept(tmp_path):
    here = _project(tmp_path / "here", "here.py")
    there = _project(tmp_path / "there", "there.py")

    run = _cgh(here, "--root", str(there), "index", home=tmp_path / "home")

    assert run.returncode == 0, run.stderr
    assert (there / ".cgh" / "scan_meta.json").is_file()
    assert _state(here / ".cgh") == {}
