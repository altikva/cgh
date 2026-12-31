# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: The guards of the paid trial: no process starts under personal
#              rules or in an unsafe folder, and a relaunch keeps the results.

from __future__ import annotations

import json
import os
import subprocess

import pytest

from bench import _util
from bench import agent_trial as trial
from cgh import __version__


@pytest.fixture
def work(tmp_path, monkeypatch):
    path = tmp_path / "work"
    monkeypatch.setattr(trial, "WORK_DIR", path)
    monkeypatch.setattr(trial, "personal_rules_above", lambda _w: [])
    return path


@pytest.fixture
def no_process(monkeypatch):
    def refuse(*args, **_kw):
        pytest.fail(f"started {args}")

    monkeypatch.setattr(subprocess, "Popen", refuse)  # run() goes through it


def test_the_work_folder_is_outside_the_repo():
    assert not trial.WORK_DIR.is_relative_to(trial.REPO_ROOT)


def test_rules_above_the_work_folder_stop_the_trial(
    tmp_path, monkeypatch, capsys, no_process
):
    (tmp_path / "CLAUDE.md").write_text("mine", encoding="utf-8")
    monkeypatch.setattr(trial, "WORK_DIR", tmp_path / "a" / "work")
    assert trial.main(["--max-total-usd", "10"]) == 1
    assert "would reach every session" in capsys.readouterr().err
    assert not (tmp_path / "a").exists()


def test_a_new_work_folder_is_private(work):
    trial.claim_work_dir()
    trial.claim_work_dir()  # its own folder is taken again
    assert work.stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize("case", ["other owner", "link", "dangling link", "open"])
def test_a_folder_prepared_by_someone_else_is_refused(
    work, tmp_path, monkeypatch, capsys, no_process, case
):
    if case == "link":
        work.symlink_to(tmp_path)
    elif case == "dangling link":
        work.symlink_to(tmp_path / "nowhere")
    else:
        work.mkdir()
        work.chmod(0o777 if case == "open" else 0o700)
    if case == "other owner":
        monkeypatch.setattr(os, "getuid", lambda: work.stat().st_uid + 1)
    assert trial.main(["--max-total-usd", "10"]) == 1
    assert "belongs to someone else" in capsys.readouterr().err


def test_a_second_launch_keeps_the_first_results(work, tmp_path, monkeypatch):
    results = tmp_path / "results"
    monkeypatch.setattr(trial, "RESULTS_DIR", results)
    monkeypatch.setattr(_util, "RESULTS_DIR", results)
    monkeypatch.setattr(trial.shutil, "which", lambda tool: tool)
    monkeypatch.setattr(trial, "make_venv", lambda _t: tmp_path)
    monkeypatch.setattr(trial, "required_tests", lambda _t, _v: ({"t"}, {"t"}))
    monkeypatch.setattr(trial, "passing_tests", lambda *_a: {"t"})
    monkeypatch.setattr(trial, "export", lambda *_a: None)

    def checkout(_task, name):
        tree = trial.fresh_dir(name)
        (tree / ".git" / "info").mkdir(parents=True)
        return tree

    monkeypatch.setattr(trial, "checkout", checkout)
    said = {"git": "abc1234"}
    done = _transcript("connected")

    def fake_run(args, **_kw):
        short = args[0] == "git" or args[1] == "--version"
        out = said[args[0]] if short else done
        return subprocess.CompletedProcess(args, 0, stdout=out, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    args = ["--tasks", "flask-5736", "--runs", "1", "--max-total-usd", "10"]
    for model, said["claude"] in (("m1", "1.0"), ("m2", "2.0")):
        assert trial.main([*args, "--model", model]) == 0

    rows = _util.read_jsonl(results / "agent_trial.jsonl")
    seen = [f"{r['model']} {r['claude_version']}" for r in rows]
    assert seen == ["m1 1.0", "m1 1.0", "m2 2.0", "m2 2.0"]
    assert {r["cgh_version"] for r in rows} == {f"{__version__}+abc1234"}
    assert all(r["started"] and r["solved"] for r in rows)


def _transcript(server: str, *tools: str) -> str:
    use = [{"type": "tool_use", "name": t, "input": {}} for t in tools]
    servers = [{"name": "cgh", "status": server}] if server else []
    events = [
        {"type": "system", "subtype": "init", "mcp_servers": servers},
        {"type": "assistant", "message": {"content": use}},
        {"type": "result", "total_cost_usd": 0.1, "num_turns": 1},
    ]
    return "\n".join(json.dumps(e) for e in events)


def _run_session(arm, tmp_path, monkeypatch, transcript):
    calls: list[list[str]] = []

    def checkout(_task, name):
        tree = trial.fresh_dir(name)
        (tree / ".git" / "info").mkdir(parents=True)
        return tree

    def fake_run(args, **_kw):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout=transcript, stderr="")

    monkeypatch.setattr(trial, "checkout", checkout)
    monkeypatch.setattr(subprocess, "run", fake_run)
    trial.WORK_DIR.mkdir(parents=True)
    _tree, row = trial.session(
        {"id": "t"}, arm, "x", "do it", tmp_path, "m", 1.0, "now", "off"
    )
    return calls, row


def test_the_arm_without_cgh_gets_nothing_of_it(work, tmp_path, monkeypatch):
    calls, row = _run_session("no-cgh", tmp_path, monkeypatch, _transcript("", "Read"))
    assert len(calls) == 1  # neither an index nor an owner to stop
    assert "cgh" not in " ".join(calls[0])
    assert (row["cgh_calls"], row["cgh_server"]) == (0, "")


def test_the_arms_with_cgh_count_its_calls(work, tmp_path, monkeypatch):
    text = _transcript("connected", "Read", "mcp__cgh__symbol_lookup")
    calls, row = _run_session("answers-off", tmp_path, monkeypatch, text)
    claude = next(c for c in calls if c[0] == "claude")
    assert "mcp__cgh" in claude[claude.index("--allowedTools") + 1]
    assert (row["cgh_calls"], row["whole_reads"]) == (1, 1)


def test_a_cgh_server_that_failed_stops_the_trial(work, tmp_path, monkeypatch):
    with pytest.raises(trial.BenchError, match="did not start"):
        _run_session("answers-off", tmp_path, monkeypatch, _transcript("failed"))


def test_a_stopped_run_keeps_the_paid_lines_and_its_cost_apart(
    work, tmp_path, monkeypatch, capsys
):
    from bench import arm_guard

    results = tmp_path / "results"
    monkeypatch.setattr(trial, "RESULTS_DIR", results)
    monkeypatch.setattr(_util, "RESULTS_DIR", results)
    monkeypatch.setattr(trial, "versions", lambda: {})
    monkeypatch.setattr(trial, "make_venv", lambda _t: tmp_path)
    monkeypatch.setattr(trial, "required_tests", lambda _t, _v: ({"t"}, {"t"}))
    monkeypatch.setattr(trial, "passing_tests", lambda *_a: {"t"})
    monkeypatch.setattr(trial, "export", lambda *_a: None)

    def session(_task, _arm, name, *_a):
        if name == "flask-5736-answers-on-0":
            arm_guard.stop(work, name, "no server", 0.5)
        tokens = {"input_tokens": 1, "output_tokens": 1, "denied_reads": 0}
        return tmp_path, {"cost_usd": 0.1, "turns": 1, **tokens}

    monkeypatch.setattr(trial, "session", session)
    assert trial.main(["--tasks", "flask-5736", "--max-total-usd", "10"]) == 1
    (row,) = _util.read_jsonl(results / "agent_trial.jsonl")
    assert (row["arm"], row["knowledge_semantic"]) == ("answers-off", "off")
    assert {"cgh_version", "semantic_model"} <= set(row)
    said = capsys.readouterr()
    assert "total cost=0.10" in said.out and "answers-on" not in said.out
    assert "$0.50" in said.err and "spent $0.80" in said.err


def test_the_setting_reaches_the_server(tmp_path):
    _hooks, servers = trial.agent_config(tmp_path, "on")
    env = json.loads(servers)["mcpServers"]["cgh"]["env"]
    assert env["CGH_KNOWLEDGE_SEMANTIC"] == "on"
