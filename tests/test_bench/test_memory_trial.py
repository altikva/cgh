# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: The arms of the paid memory trial: each has the memory it is
#              named after and no other, and the arm without memory only runs
#              the last session.

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bench import agent_trial as trial
from bench import memory_trial as memory

OFF = "CLAUDE_CODE_DISABLE_AUTO_MEMORY"
CASE = {"id": "c", "sessions": ["one", "two", "three"], "check": ""}


@pytest.fixture
def work(tmp_path, monkeypatch):
    monkeypatch.setattr(trial, "WORK_DIR", tmp_path / "work")
    trial.WORK_DIR.mkdir()
    return trial.WORK_DIR


@pytest.mark.parametrize("before", ["1", None])
def test_an_arm_has_the_memory_it_is_named_after(work, monkeypatch, before):
    if before:
        monkeypatch.setenv(OFF, before)
    else:
        monkeypatch.delenv(OFF, raising=False)
    env = {arm: memory.session_env(work, work, arm) for arm in memory.ARMS}
    assert {arm for arm, e in env.items() if OFF not in e} == {"native", "cgh"}
    launcher = str(work / "launcher")
    with_cgh = {a for a, e in env.items() if e["PATH"].startswith(launcher)}
    assert with_cgh == {"cgh", "cgh-only"}


@pytest.mark.parametrize(("arm", "said"), [("none", 1), ("native", 3)])
def test_without_memory_only_the_last_session_runs(work, monkeypatch, arm, said):
    prompts: list[str] = []

    def session(_tree, _env, _arm, prompt, _log, _model, _cap):
        prompts.append(prompt)
        return {"cost_usd": 0.1, "seconds": 1}

    names: list[str] = []
    monkeypatch.setattr(trial, "checkout", lambda _b, n: names.append(n) or work)
    monkeypatch.setattr(memory, "run_session", session)
    monkeypatch.setattr(memory, "check", lambda *_a: "")
    row = memory.run_case(CASE, {}, arm, 0, Path("venv"), "m", 1.0, "20261230T0")
    assert prompts == CASE["sessions"][-said:]
    assert row["respected"] and row["cost_usd"] == pytest.approx(0.1 * said)
    assert names[0].startswith("20261230T0-")


def test_a_misjudged_answer_stops_the_trial(work, monkeypatch):
    monkeypatch.setattr(trial, "checkout", lambda _b, _n: work)
    monkeypatch.setattr(memory, "check", lambda *_a: "")
    with pytest.raises(trial.BenchError, match="untouched answer was misjudged"):
        memory.verify(CASE, {}, work)


def test_calls_that_touch_the_memory_folder_are_told_apart():
    calls = [
        ("Write", "/h/memory/a.md"),
        ("Write", "/r/a.py"),
        ("mcp__cgh__resume", ""),
    ]
    content = [
        {"type": "tool_use", "name": name, "input": {"file_path": path}}
        for name, path in calls
    ]
    line = json.dumps({"message": {"content": content}})
    assert memory.tools_used(f"not json\n{line}") == {
        "Write": 2,
        "memory:Write": 1,
        "mcp__cgh__resume": 1,
    }
