# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: ~/.cgh holds the user's settings: a command run below the home
#              directory never takes home for its project. Each test runs the
#              real command in its own process with an invented home directory.

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from cgh.state.ipc import owner_pidfile, port_file

REPO = Path(__file__).resolve().parents[2]
RULE = "Never push there.\n\ncgh-rule: refuse git.push branch=develop\n"


def _run(home: Path, cwd: Path, *argv: str, stdin: str = "", code: str = ""):
    env = {
        **os.environ,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "PYTHONPATH": str(REPO),
        "PYTHONIOENCODING": "utf-8",
        "CGH_NO_PROGRESS": "1",
        "COLUMNS": "400",
    }
    env.pop("CGH_HOOK_CHECK_ACTION", None)
    what = ["-c", code] if code else ["-m", "cgh"]
    return subprocess.run(
        [sys.executable, "-P", *what, *argv],
        cwd=cwd,
        env=env,
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )


def _files(home: Path) -> dict[str, bytes]:
    return {str(p): p.read_bytes() for p in home.rglob("*") if p.is_file()}


@pytest.fixture
def home(tmp_path) -> Path:
    """A home directory with settings, a project-less `new/` and another one."""
    home = (tmp_path / "home").resolve()
    for name in (".cgh", "new", "other"):
        (home / name).mkdir(parents=True)
    (home / ".cgh" / "config.toml").write_text("[cgh]\n", encoding="utf-8")
    (home / "new" / "n.py").write_text("def n():\n    pass\n", encoding="utf-8")
    (home / "other" / "a.py").write_text("a = 1\n", encoding="utf-8")
    return home


@pytest.fixture
def home_project(home) -> Path:
    """The same, for someone who made home a project: it has a graph."""
    run = _run(home, home, "init", "--yes", "--tools", "none")
    assert (home / ".cgh" / "graph.duckdb").is_file(), run.stdout + run.stderr
    return home


@pytest.mark.parametrize("state_dir", [".cgh", ".codegraph"])
@pytest.mark.parametrize(
    ("argv", "code"),
    [
        (["index"], 2),
        (["index", "--root", "."], 2),
        (["lookup", "n"], 1),
        (["search", "n"], 1),
        (["papercut", "add", "x"], 1),
        (["add-dir", "../other"], 1),
        (["reset", "--yes"], 1),
    ],
    ids=lambda v: " ".join(v) if isinstance(v, list) else None,
)
def test_below_home_there_is_no_index(home, state_dir, argv, code):
    (home / ".cgh").rename(home / state_dir)
    before = _files(home)

    run = _run(home, home / "new", *argv)

    assert run.returncode == code
    assert _files(home) == before
    assert f"No cgh index in {home / 'new'}." in run.stderr
    assert "To index this directory: cgh init\n" in run.stderr
    assert "--root" not in run.stderr


@pytest.mark.parametrize(("command", "code"), [("index", 2), ("report", 1)])
def test_the_index_of_home_is_offered_and_kept(home_project, command, code):
    home = home_project
    before = _files(home)

    run = _run(home, home / "new", command)

    assert run.returncode == code
    assert _files(home) == before
    assert f"cgh {command} --root {home}\n" in run.stderr
    assert _run(home, home / "new", command, "--root", str(home)).returncode == 0
    assert _run(home, home, command).returncode == 0


@pytest.mark.parametrize("argv", [["index"], ["reset", "--yes"]], ids=lambda v: v[0])
def test_home_without_a_graph_is_not_read(home, argv):
    before = _files(home)
    run = _run(home, home, *argv)
    assert run.returncode != 0
    assert _files(home) == before
    assert "To index your whole home directory: cgh init\n" in run.stderr


def test_json_output_stays_json(home):
    run = _run(home, home / "new", "search", "n", "--json")
    assert run.returncode == 1
    assert json.loads(run.stdout) == {"error": f"No cgh index in {home / 'new'}."}


def test_diagnostics_and_commands_without_a_project_still_run(home):
    status = _run(home, home / "new", "status", "--json")
    assert status.returncode == 0 and json.loads(status.stdout)
    assert "cgh init" in status.stderr
    for command in ("parsers", "plugins", "examples", "backend"):
        run = _run(home, home / "new", command)
        assert (run.returncode, run.stderr) == (0, ""), command


@pytest.mark.parametrize("hook", ["_hook_checkpoint", "_hook_resume_header"])
def test_hooks_stay_silent(home_project, hook):
    home = home_project
    before = _files(home)
    payload = {"session_id": "s", "cwd": str(home / "new")}
    run = _run(home, home / "new", hook, stdin=json.dumps(payload))
    assert (run.returncode, run.stdout, run.stderr) == (0, "", "")
    assert _files(home) == before


def test_a_rule_kept_in_home_still_refuses(home):
    """Reading the user's rules is not reading the home directory: losing a
    refusal without a word would take a protection away."""
    code = (
        "import sys; from cgh.state.call_log import knowledge_record as r; "
        "r(title='t', body=sys.argv[1], kind='standing_instruction', "
        "repo_root=sys.argv[2])"
    )
    made = _run(home, home, RULE, str(home), code=code)
    assert made.returncode == 0, made.stderr
    push = "git push origin develop"
    payload = {
        "session_id": "s",
        "cwd": str(home / "new"),
        "tool_name": "Bash",
        "tool_input": {"command": push},
    }

    hook = _run(home, home / "new", "_hook_precheck_bash", stdin=json.dumps(payload))
    check = _run(home, home / "new", "check", push)

    assert "cgh-rule: refuse git.push" in hook.stdout
    assert check.returncode == 2, check.stderr


@pytest.mark.parametrize("where", ["new", "."])
def test_serve_without_an_index_offers_no_tool(home, where):
    before = _files(home)
    calls = [
        {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
        {"id": 3, "method": "resources/list"},
    ]
    stdin = "".join(json.dumps({"jsonrpc": "2.0", **c}) + "\n" for c in calls)

    # The end of stdin ends the server; the time limit of _run kills it.
    argv = ["serve", "--root", ".", "--watch", "--reindex"]
    run = _run(home, home / where, *argv, stdin=stdin)

    assert run.returncode == 0, run.stderr
    hello, tools, other = map(json.loads, run.stdout.splitlines())
    assert hello["result"]["protocolVersion"] == "2025-03-26"
    assert "cgh init" in hello["result"]["instructions"]
    assert tools["result"] == {"tools": []}
    assert other["error"]["code"] == -32601
    assert _run(home, home / where, "serve", "--background").returncode == 2
    assert _files(home) == before and not (home / "new" / ".cgh").exists()


@pytest.mark.parametrize("argv", [["stop"], ["serve", "--stop"]])
def test_stop_names_the_server_of_home_and_leaves_it(home, argv):
    with socket.create_server(("127.0.0.1", 0)) as server:
        owner_pidfile(home).write_text(f"{os.getpid()}\n", encoding="utf-8")
        port_file(home).write_text(f"{server.getsockname()[1]}\n", encoding="utf-8")
        before = _files(home)
        run = _run(home, home / "new", *argv)
    assert run.returncode == 0
    assert f"cgh stop --root {home}\n" in run.stderr
    assert _files(home) == before


def test_without_a_home_state_dir_nothing_changes(home):
    (home / ".cgh" / "config.toml").unlink()
    (home / ".cgh").rmdir()
    run = _run(home, home / "new", "index")
    assert run.returncode == 0, run.stderr
    assert (home / "new" / ".cgh" / "graph.duckdb").is_file()
