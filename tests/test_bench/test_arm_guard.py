# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Each side of the two paid benches runs with or without cgh as it
#              says. `claude` is a shell script that prints an invented log.

from __future__ import annotations

import argparse
import importlib
import json
import shutil

import pytest

from bench import agent_tasks, agent_trial
from cgh import __version__


@pytest.fixture
def guard():
    return importlib.import_module("bench.arm_guard")


def _log(server: str, tool: str = "Read", **args: str) -> str:
    servers = [{"name": "cgh", "status": server}] if server else []
    use = {"type": "tool_use", "name": tool, "input": args}
    events = [
        {"type": "system", "subtype": "init", "mcp_servers": servers,
         "claude_code_version": "9.8.7"},
        {"type": "assistant", "message": {"content": [use]}},
        {"type": "result", "subtype": "success", "total_cost_usd": 0.1, "num_turns": 1},
    ]  # fmt: skip
    return "\n".join(map(json.dumps, events))


@pytest.fixture(params=["trial", "tasks"])
def run(request, guard, tmp_path, monkeypatch):
    """One session of a bench: run(with cgh, log, shell line of the agent)."""
    work, tools = tmp_path / "work", tmp_path / "tools"
    for folder in (work, tools, tmp_path / "base"):
        folder.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", f"{tools}:/usr/bin:/bin")

    def checkout(_task, name):
        tree = agent_trial.fresh_dir(name)
        (tree / ".git" / "info").mkdir(parents=True)
        return tree

    monkeypatch.setattr(agent_trial, "WORK_DIR", work)
    monkeypatch.setattr(agent_trial, "checkout", checkout)
    monkeypatch.setattr(agent_trial, "sh", lambda *_a, **_k: "")
    monkeypatch.setattr(agent_tasks, "_prepare", lambda *_a: "{}")

    def go(with_cgh: bool, log: str, shell: str = ":", semantic: str = "off"):
        (tmp_path / "log").write_text(log, encoding="utf-8")
        claude = tools / "claude"
        claude.write_text(
            f"#!/bin/sh\nout={tmp_path}\nenv > $out/env\n{shell}\ncat $out/log\n"
        )
        claude.chmod(0o755)
        if request.param == "trial":
            arm = "answers-off" if with_cgh else "no-cgh"
            return agent_trial.session(
                {"id": "t"}, arm, "x", "p", tmp_path, "m", 1.0, "now", semantic
            )[1]
        opts = argparse.Namespace(
            claude=str(claude), model="m", cap=1.0, timeout=60, semantic=semantic
        )
        arm = "cgh" if with_cgh else "control"
        return agent_tasks._session("x", arm, "p", tmp_path / "base", work, opts)

    return go


@pytest.mark.parametrize("state", ["", "pending", "failed", "needs-auth", "new"])
def test_only_a_connected_server_counts_and_a_stop_tells_its_cost(run, tmp_path, state):
    assert run(True, _log("connected"))["cgh_server"] == "connected"
    with pytest.raises(RuntimeError, match=r"9\.8\.7.*\$0\.10") as stop:
        run(True, _log(state))
    assert (state or "absent") in str(stop.value)
    kept = json.loads((tmp_path / "work" / "stopped.jsonl").read_text())
    assert (kept["name"], kept["usd"]) == ("x", 0.1)


@pytest.mark.parametrize(
    "log",
    [
        _log("", "Bash", command="uvx cgh stats"),
        _log("", "mcp__cgh__resume"),
        _log("connected"),
    ],
)
def test_a_trace_of_cgh_stops_the_side_without_it(run, log):
    assert run(False, _log(""))["cgh_calls"] == 0
    with pytest.raises(RuntimeError, match="without cgh"):
        run(False, log)


def test_a_call_the_log_does_not_show_is_caught_on_the_path(run, tmp_path):
    with pytest.raises(RuntimeError, match="without cgh"):
        run(False, _log(""), "cgh stats 2>$out/err; echo $? >$out/code")
    assert (tmp_path / "code").read_text().strip() == "127"
    assert (tmp_path / "err").read_text() == "cgh: command not found\n"
    assert not [p for p in (tmp_path / "work" / "x").iterdir() if p.name != ".git"]


def test_the_side_with_cgh_gets_this_checkout_on_its_path(run, tmp_path):
    run(True, _log("connected"), "cgh --version >$out/version")
    assert __version__ in (tmp_path / "version").read_text()


@pytest.mark.parametrize("with_cgh", [True, False])
@pytest.mark.parametrize("semantic", ["on", "off"])
def test_the_settings_of_the_machine_stay_out(
    run, tmp_path, monkeypatch, with_cgh, semantic
):
    monkeypatch.setenv("CGH_DIR", "/elsewhere")
    run(with_cgh, _log("connected" if with_cgh else ""), semantic=semantic)
    env = (tmp_path / "env").read_text().splitlines()
    assert f"CGH_KNOWLEDGE_SEMANTIC={semantic}" in env
    assert not [line for line in env if line.startswith("CGH_DIR")]


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("cgh", True),
        ("cd x && cgh callers f", True),
        ("ls; cgh stats", True),
        ("ls\ncgh stats", True),
        ("false || cgh stats", True),
        ("ls | cgh search -", True),
        ('echo "$(cgh stats)"', True),
        ("A=1 env B=2 cgh stats", True),
        ("uvx --from cgh==1.0 cgh stats", True),
        ("uvx cgh@latest stats", True),
        ("uv run python3.12 -m cgh stats", True),
        ("bash -lc 'cgh stats'", True),
        ("~/.local/bin/cgh stats", True),
        ("timeout 5 /opt/bin/cghw stats", True),
        ("grep cgh f", False),
        ('grep -E "foo|cgh" f', False),
        ("cat .cgh/x", False),
        ("ls cgh-bench-agent-trial", False),
        ("cd /tmp/cgh-bench-agent-trial/x-no-cgh-0 && ls", False),
        ("echo cgh", False),
        ("command -v cgh", False),
        ("python -m pytest -k cgh", False),
        ("git commit -m 'a; cgh b'", False),
        ("echo it's", False),
    ],
)
def test_a_command_is_a_use_of_cgh_only_when_it_runs_it(guard, command, expected):
    assert guard.calls_cgh(command) is expected


@pytest.mark.parametrize("bench", ["trial", "tasks"])
def test_on_without_the_model_is_refused_before_spending(
    guard, bench, tmp_path, monkeypatch, capsys
):
    module = agent_trial if bench == "trial" else agent_tasks
    monkeypatch.setattr(guard, "model_available", lambda: False)
    monkeypatch.setenv("CGH_DIR", "/elsewhere")
    monkeypatch.setattr(agent_trial, "WORK_DIR", tmp_path / "w")
    monkeypatch.setattr(module, "personal_rules_above", lambda _w: [])
    monkeypatch.setattr(module.shutil, "which", lambda tool: tool)
    monkeypatch.setattr(agent_trial, "versions", lambda: {})
    monkeypatch.setattr(agent_trial, "load_yaml", lambda _p: {"tasks": []})
    monkeypatch.setattr(agent_tasks, "_checkout", lambda *_a: tmp_path)
    for name in ("session", "_session"):
        monkeypatch.setattr(
            module, name, lambda *_a: pytest.fail("spent"), raising=False
        )
    spend = ["--max-total-usd", "9"] if bench == "trial" else ["--yes"]
    if bench == "tasks":
        spend += ["--work", str(tmp_path / "w")]
    assert module.main([*spend, "--semantic", "on"]) == 1
    said = "".join(capsys.readouterr())
    assert "the model is not on this machine" in said
    assert "CGH_DIR" in said and "/elsewhere" not in said
    monkeypatch.setattr(guard, "model_available", lambda: True)
    row = guard.series("on")
    assert (row["knowledge_semantic"], row["semantic_model"]) == ("on", True)
    assert row["cgh_version"].startswith(f"{__version__}+")


def test_init_registers_the_cgh_of_this_checkout(guard, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "root"
    root.mkdir()
    folder = guard.commands(tmp_path / "bin", True)
    env = guard.run_env("on", folder)
    text = agent_tasks._prepare("cgh", root, tmp_path, env)
    server = json.loads(text)["mcpServers"]["cgh"]
    assert shutil.which(server["command"], path=env["PATH"]) == str(folder / "cgh")
    assert server["env"]["CGH_KNOWLEDGE_SEMANTIC"] == "on"
