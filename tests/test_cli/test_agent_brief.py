# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-10-15
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: The sub-agent brief: the cgh rule line (default on, opt-out),
#              the locations (CGH_AGENT_LOCATIONS=1), delivered as
#              additionalContext with the tool input left as it was, and the
#              default install.

from __future__ import annotations

import argparse
import io
import json

import pytest

from cgh.cli import agent_brief as ab
from cgh.cli import commands_hooks as h
from cgh.core.fts import get_fts_conn, upsert_symbol


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A repo with an FTS index holding one function, the switch on."""
    conn = get_fts_conn(tmp_path)
    src = tmp_path / "app" / "billing.py"
    src.parent.mkdir()
    src.write_text("x = 1\n")
    upsert_symbol(conn, "b::charge_card", "function", "charge_card", str(src), 10, 30)
    conn.commit()
    conn.close()
    monkeypatch.setenv("CGH_AGENT_LOCATIONS", "1")
    monkeypatch.delenv("CGH_HOOK_AGENT_RULE", raising=False)
    monkeypatch.setattr("cgh.core.config.GLOBAL_DIR", tmp_path / "home")
    return tmp_path


def _run(monkeypatch, capsys, payload: dict) -> dict:
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    with pytest.raises(SystemExit) as exc:
        h.cmd_hook_precheck_agent(argparse.Namespace())
    assert exc.value.code == 0
    out = capsys.readouterr().out
    return json.loads(out)["hookSpecificOutput"] if out else {}


def _context(out: dict) -> str:
    """The hook's additionalContext, after checking it is all it carries."""
    assert set(out) == {"hookEventName", "additionalContext"}
    assert out["hookEventName"] == "PreToolUse"
    return out["additionalContext"]


def test_agent_call_gets_only_additional_context(monkeypatch, capsys, repo):
    tool_input = {"description": "fix", "prompt": "Make `charge_card` retry once."}
    sent = json.loads(json.dumps(tool_input))
    out = _run(monkeypatch, capsys, {"tool_input": tool_input, "cwd": str(repo)})
    assert "updatedInput" not in out
    assert "permissionDecision" not in out
    _context(out)
    # The prompt and every other field stay as they were sent.
    assert tool_input == sent


def test_sub_agent_brief_gets_the_locations(monkeypatch, capsys, repo):
    tool_input = {"description": "fix", "prompt": "Make `charge_card` retry once."}
    out = _run(monkeypatch, capsys, {"tool_input": tool_input, "cwd": str(repo)})
    context = _context(out)
    assert context.startswith("[cgh] Start from")
    assert "app/billing.py:10-30  function charge_card" in context
    assert context.endswith(ab.rule_line(repo))
    # A brief that already carries the rule and the locations: nothing to add.
    enriched = {**tool_input, "prompt": tool_input["prompt"] + "\n\n" + context}
    assert ab.agent_brief(repo, enriched) is None


def test_sub_agent_brief_without_a_match_gets_only_the_rule(monkeypatch, capsys, repo):
    out = _run(
        monkeypatch,
        capsys,
        {"tool_input": {"prompt": "Write a haiku."}, "cwd": str(repo)},
    )
    assert _context(out) == ab.rule_line(repo)


def test_locations_switch_off_still_gives_the_rule(monkeypatch, capsys, repo):
    monkeypatch.delenv("CGH_AGENT_LOCATIONS")
    tool_input = {"prompt": "Make `charge_card` retry once."}
    out = _run(monkeypatch, capsys, {"tool_input": tool_input, "cwd": str(repo)})
    assert _context(out) == ab.rule_line(repo)


def test_rule_already_in_the_brief_is_not_repeated(monkeypatch, capsys, repo):
    monkeypatch.delenv("CGH_AGENT_LOCATIONS")
    prompt = "Make `charge_card` retry once.\n\n" + ab.rule_line(repo)
    tool_input = {"prompt": prompt}
    assert _run(monkeypatch, capsys, {"tool_input": tool_input, "cwd": str(repo)}) == {}


def test_rule_line_is_short_and_names_the_prefix(repo):
    assert "the cgh MCP tools" in ab.rule_line(repo)
    (repo / ".mcp.json").write_text(json.dumps({"mcpServers": {"cgh": {}}}))
    assert "mcp__cgh__*" in ab.rule_line(repo)
    (repo / ".mcp.json").write_text(json.dumps({"mcpServers": {"cgh": {}}}))
    line = ab.rule_line(repo)
    assert "mcp__cgh__*" in line
    for name in ("symbol_lookup", "pattern_search", "find_callers"):
        assert name in line
    assert "\n" not in line
    assert len(("\n\n" + line).encode()) < ab.RULE_MAX_BYTES
    (repo / ".mcp.json").write_text("not json")
    assert "the cgh MCP tools" in ab.rule_line(repo)


def test_rule_opt_out_by_env(monkeypatch, capsys, repo):
    monkeypatch.delenv("CGH_AGENT_LOCATIONS")
    monkeypatch.setenv("CGH_HOOK_AGENT_RULE", "0")
    tool_input = {"prompt": "Make `charge_card` retry once."}
    assert _run(monkeypatch, capsys, {"tool_input": tool_input, "cwd": str(repo)}) == {}


def test_rule_opt_out_by_config(monkeypatch, capsys, repo):
    monkeypatch.delenv("CGH_AGENT_LOCATIONS")
    (repo / ".cgh" / "config.toml").write_text("[hooks]\nagent_rule = false\n")
    tool_input = {"prompt": "Make `charge_card` retry once."}
    assert _run(monkeypatch, capsys, {"tool_input": tool_input, "cwd": str(repo)}) == {}


def test_opt_out_keeps_the_locations(monkeypatch, capsys, repo):
    monkeypatch.setenv("CGH_HOOK_AGENT_RULE", "0")
    tool_input = {"prompt": "Make `charge_card` retry once."}
    out = _run(monkeypatch, capsys, {"tool_input": tool_input, "cwd": str(repo)})
    context = _context(out)
    assert "app/billing.py:10-30" in context
    assert ab.rule_line(repo) not in context


def test_outside_a_cgh_repo_is_silent(monkeypatch, capsys, tmp_path):
    bare = tmp_path / "bare"
    bare.mkdir()
    tool_input = {"prompt": "Make `charge_card` retry once."}
    assert _run(monkeypatch, capsys, {"tool_input": tool_input, "cwd": str(bare)}) == {}


def test_bad_payload_never_blocks(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))
    with pytest.raises(SystemExit) as exc:
        h.cmd_hook_precheck_agent(argparse.Namespace())
    assert exc.value.code == 0
    assert capsys.readouterr().out == ""


def test_hook_installs_by_default(monkeypatch, tmp_path):
    from pathlib import Path

    from cgh.cli.commands_init import (
        _CLAUDE_HOOK_MARKERS,
        _claude_hook_specs,
        ensure_claude_hooks_installed,
    )

    monkeypatch.delenv("CGH_AGENT_LOCATIONS", raising=False)
    specs = {s["marker"]: s for s in _claude_hook_specs("cgh")}
    assert specs["cgh-precheck-agent"]["matcher"] == "Agent|Task"
    assert "_hook_precheck_agent" in specs["cgh-precheck-agent"]["command"]
    assert any(m[0] == "cgh-precheck-agent" for m in _CLAUDE_HOOK_MARKERS)
    ensure_claude_hooks_installed(tmp_path)
    ensure_claude_hooks_installed(tmp_path)  # idempotent
    local = json.loads((tmp_path / ".claude" / "settings.local.json").read_text())
    agent = [g for g in local["hooks"]["PreToolUse"] if g["matcher"] == "Agent|Task"]
    assert len(agent) == 1
    plugin = json.loads(
        (Path(__file__).parents[2] / ".claude-plugin" / "hooks.json").read_text()
    )
    commands = [
        hook["command"]
        for group in plugin["hooks"]["PreToolUse"]
        for hook in group["hooks"]
    ]
    assert "cgh _hook_precheck_agent" in commands
