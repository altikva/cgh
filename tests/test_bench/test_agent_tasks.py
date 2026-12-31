# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-29
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: The live agent benchmark, without an agent: grading, transcript
#              reading, isolation of the headless call, and the rule that
#              nothing is spent without --yes.

from __future__ import annotations

import json

import pytest

from bench import agent_tasks as at

SOURCE = """
class Box:
    def open(self):
        try:
            return self._key()
        except KeyError:
            raise ValueError

    def _key(self):
        return 1


def close():
    return None
"""


def test_inventory_counts_each_definition_once():
    everything = "Box, Box.open, Box._key, close"
    assert at.grade_inventory(everything, [SOURCE]) == (4, 4)
    assert at.grade_inventory("Box and close, close, close", [SOURCE]) == (2, 4)


def test_inventory_wants_a_shared_name_twice():
    assert at.grade_inventory("close", ["def close(): ...", SOURCE])[0] == 1


def test_exceptions_are_graded_by_function():
    assert at.grade_exceptions("open raises ValueError", [SOURCE]) == (1, 1)
    assert at.grade_exceptions("close raises", [SOURCE]) == (0, 1)


def test_stub_is_graded_on_public_names_only():
    stub = "class Box:\n    def open(self) -> int: ...\n"
    assert at.grade_stub(stub, SOURCE) == (2, 3)
    assert at.grade_stub("def broken(", SOURCE) == (0, 3)


def test_transcript_adds_the_routing_calls_to_the_bill(tmp_path):
    log = tmp_path / "s.jsonl"
    events = [
        {"type": "system", "subtype": "init", "model": "m",
         "mcp_servers": [{"name": "cgh", "status": "connected"}]},
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Read", "input": {"file_path": "a"}},
            {"type": "tool_use", "name": "Read", "input": {"file_path": "a", "limit": 5}},
            {"type": "tool_use", "name": "mcp__cgh__file_summary", "input": {}},
            {"type": "tool_use", "name": "Bash", "input": {"command": "cd x && cgh callers f"}},
            {"type": "tool_use", "name": "Bash", "input": {"command": "ls .cgh"}},
        ]}},
        {"type": "user", "message": {"content": [
            {"type": "tool_result", "content": "[code-write] refs=1 haiku: in=1 out=2 cost=$0.0500"}
        ]}},
        {"type": "result", "subtype": "success", "is_error": False, "result": "done",
         "total_cost_usd": 0.25, "duration_ms": 9000, "num_turns": 4},
    ]  # fmt: skip
    log.write_text("\n".join(map(json.dumps, events)) + "\nnot json", encoding="utf-8")
    row = at.read_transcript(log)
    assert (row["ok"], row["usd"], row["seconds"], row["turns"]) == (True, 0.3, 9, 4)
    assert (row["full_reads"], row["cgh_calls"]) == (1, 2)
    assert row["mcp"] == {"cgh": "connected"}


def test_only_the_cgh_arm_gets_the_server_and_no_arm_gets_user_settings(tmp_path):
    for arm in at.ARMS:
        cmd = at.claude_command("claude", arm, "s1", "opus", 3.0, "servers")
        assert cmd[cmd.index("--setting-sources") + 1] == "project,local"
        assert "--strict-mcp-config" in cmd
        assert ("mcp__cgh" in cmd[-1]) == (arm == "cgh")
        assert cmd[cmd.index("--mcp-config") + 1] == "servers"
    none = at._prepare("control", tmp_path, tmp_path, {})
    assert json.loads(none) == {"mcpServers": {}}


def test_nothing_runs_without_yes(monkeypatch, capsys, tmp_path):
    def refuse(*_a, **_k):
        raise AssertionError("a process was started")

    monkeypatch.setattr(at.subprocess, "run", refuse)
    assert at.main(["--work", str(tmp_path / "w")]) == 0
    assert "Nothing was run" in capsys.readouterr().out
    assert not (tmp_path / "w").exists()


def test_rules_above_the_work_folder_are_found(tmp_path):
    work = tmp_path / "home" / ".cache" / "work"
    before = at.personal_rules_above(work)
    rules = tmp_path / "home" / ".claude" / "rules"
    rules.mkdir(parents=True)
    assert set(at.personal_rules_above(work)) - set(before) == {rules}


def test_a_work_folder_under_personal_rules_stops_before_any_session(
    monkeypatch, capsys, tmp_path
):
    (tmp_path / "CLAUDE.md").write_text("mine", encoding="utf-8")
    monkeypatch.setattr(at.shutil, "which", lambda tool: tool)
    monkeypatch.setattr(at, "_checkout", lambda *a: pytest.fail("went on"))
    assert at.main(["--work", str(tmp_path / "w"), "--yes"]) == 1
    assert "would reach every session" in capsys.readouterr().out


def test_a_stop_keeps_the_paid_sessions_and_only_the_same_series_resumes(
    monkeypatch, capsys, tmp_path
):
    from bench import arm_guard

    work = tmp_path / "w"
    monkeypatch.setattr(at, "personal_rules_above", lambda _w: [])
    monkeypatch.setattr(at.shutil, "which", lambda tool: tool)
    monkeypatch.setattr(at, "_checkout", lambda *_a: tmp_path)
    monkeypatch.setattr(at, "grade", lambda *_a: (1, 1))

    def session(name, *_a):
        if name == "s1_cgh_1":
            arm_guard.stop(work, name, "no server", 0.5)
        return {"usd": 0.1, "seconds": 1, "answer": ""}

    monkeypatch.setattr(at, "_session", session)
    args = ["--work", str(work), "--tasks", "s1", "--yes"]
    assert at.main(args) == 1
    said = capsys.readouterr().out
    assert "$0.50" in said and "spent $0.80" in said
    row = json.loads((work / "s1_control_1.json").read_text(encoding="utf-8"))
    assert row["knowledge_semantic"] == "off"
    assert not (work / "s1_cgh_1.json").exists()

    monkeypatch.setattr(arm_guard, "model_available", lambda: True)
    assert at.main([*args, "--semantic", "on"]) == 1
    assert "knowledge_semantic" in capsys.readouterr().out
    monkeypatch.setattr(arm_guard, "checkout_version", lambda: "0+other")
    assert at.main(args) == 1
    assert "cgh_version" in capsys.readouterr().out


def test_the_setting_reaches_the_server():
    text = '{"mcpServers": {"cgh": {"command": "x", "env": {"A": "1"}}}}'
    server = json.loads(at.server_config(text, "on"))["mcpServers"]["cgh"]
    assert server["env"] == {"A": "1", "CGH_KNOWLEDGE_SEMANTIC": "on"}
