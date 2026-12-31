# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: A --root without an index never makes a command rewrite the
#              index of a parent, and `cgh reset` asks before it stops a
#              server. The commands run for real in invented directories; the
#              servers are processes that only sleep, and end on their own.

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from cgh.cli.init_report import shell_command
from tests.test_cli.test_index_root import _cgh, _project, _state, workspace

__all__ = ["workspace"]  # a fixture, used by name

# What is typed, then what is offered for the parent: the same without --yes.
# "{child}" is the directory named by --root.
WRITES = [
    ("reset --yes --no-reindex", "reset --no-reindex"),
    ("force-index -y m.py", "force-index {child}/m.py"),
    ("backend sqlite --yes", "backend sqlite"),
    ("watch -v", "watch --verbose"),
    ("index --force", "index --force"),
    ("add-dir ../lib", "add-dir ../lib"),
    ("add-dir remove ../lib", "add-dir remove ../lib"),
    ("federate add sub", "federate add {child}/sub"),
    ("federate remove sub", "federate remove {child}/sub"),
    ("logs --clear", "logs --clear"),
    ("fetch --purge", "fetch --purge"),
    ("fetch --purge https://a.example/b", "fetch --purge https://a.example/b"),
]
READS = ["backend", "add-dir", "add-dir list", "federate", "logs", "fetch --search x"]


@pytest.fixture
def server():
    """Start a process that looks like the cgh server of a root and sleeps."""
    started = []

    def _start(root, pidfile=False):
        sleep = [sys.executable, "-c", "import time; time.sleep(90)"]
        named = [] if pidfile else ["_serve_owner", "--root", str(root)]
        started.append(subprocess.Popen([*sleep, *named]))
        if pidfile:
            pid = str(started[-1].pid)
            (root / ".cgh" / "owner.pid").write_text(pid, encoding="utf-8")
        return started[-1]

    yield _start
    for process in started:
        process.kill()
        process.wait(timeout=10)


@pytest.mark.parametrize("before_command", [False, True])
@pytest.mark.parametrize(("typed", "offered"), WRITES)
def test_the_index_of_a_parent_is_left_alone(
    workspace, server, tmp_path, typed, offered, before_command
):
    parent, child = workspace
    owner = server(parent, pidfile=True)
    before = _state(parent)

    root = ["--root", "my child"]
    argv = [*root, *typed.split()] if before_command else [*typed.split(), *root]
    run = _cgh(parent, *argv, home=tmp_path / "home", timeout=30)

    assert run.returncode == 2
    assert _state(parent) == before
    assert owner.poll() is None
    assert f"{child} has no cgh index, but its parent {parent} has one" in run.stderr
    words = [
        str(child / word.removeprefix("{child}/")) if "{child}" in word else word
        for word in offered.split()
    ]
    line = shell_command(["cgh", *words, "--root", str(parent)])
    assert f": {line}\n" in run.stderr


@pytest.mark.parametrize("typed", READS)
def test_a_command_that_only_reads_goes_up_to_the_parent(workspace, tmp_path, typed):
    parent, _ = workspace

    argv = [*typed.split(), "--root", "my child"]
    run = _cgh(parent, *argv, home=tmp_path / "home")

    assert run.returncode == 0, run.stderr
    assert f"Using cgh root: {parent}" in run.stderr


@pytest.mark.parametrize("root", [[], ["--root", "."]])
def test_reset_from_a_subdirectory_goes_up_to_the_parent(workspace, tmp_path, root):
    parent, child = workspace

    argv = ["reset", "--yes", "--no-reindex", *root]
    run = _cgh(child, *argv, home=tmp_path / "home")

    assert run.returncode == 0, run.stderr
    assert not (parent / ".cgh" / "scan_meta.json").exists()


@pytest.mark.parametrize("answer", ["n", "y"])
def test_reset_stops_the_server_only_after_a_yes(workspace, server, tmp_path, answer):
    parent, _ = workspace
    other = server(_project(tmp_path / "other", "o.py").resolve())
    ours = [server(parent, pidfile=True)]
    if os.name != "nt":  # without a pidfile it is found with `ps`
        ours.append(server(parent))
    before = _state(parent)

    argv = ["reset", "--no-reindex"]
    run = _cgh(parent, *argv, home=tmp_path / "home", answer=f"{answer}\n")

    assert run.returncode == 0, run.stderr
    assert "Proceed?" in run.stdout
    assert other.poll() is None
    if answer == "n":
        assert [process.poll() for process in ours] == [None] * len(ours)
        assert _state(parent) == before
    else:
        assert all(process.wait(timeout=10) is not None for process in ours)
        assert not (parent / ".cgh" / "scan_meta.json").exists()


@pytest.mark.skipif(os.name == "nt", reason="needs `ps`")
def test_reset_asks_even_when_only_a_server_is_left(server, tmp_path):
    root = _project(tmp_path / "empty", "e.py").resolve()
    stray = server(root)

    run = _cgh(root, "reset", home=tmp_path / "home", answer="n\n")

    assert "Proceed?" in run.stdout
    assert stray.poll() is None
