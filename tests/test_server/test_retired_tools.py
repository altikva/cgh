# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: A removed tool answers with its replacement through a real tool
#              call and is in no list. compact_session still saves its text,
#              beside the session's checkpoint and never in its place.

from __future__ import annotations

import asyncio
import json

import pytest
from fastmcp import Client, FastMCP

import cgh.server as srv
from cgh.server.retired_tools import RETIRED_TOOLS, RetiredToolsMiddleware
from cgh.server.tool_exposure import registered_tool_names
from cgh.state.call_log import knowledge_list, knowledge_record, reset_for_tests


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr("cgh.core.config.GLOBAL_DIR", tmp_path / "home" / ".cgh")
    reset_for_tests()
    repo = tmp_path / "repo"
    (repo / ".cgh").mkdir(parents=True)
    monkeypatch.setattr(srv, "_root", repo)
    yield repo
    reset_for_tests()


def _call(name: str, server: FastMCP = srv.mcp, **args) -> dict:
    async def run() -> str:
        async with Client(server) as client:
            return (await client.call_tool(name, args)).content[0].text

    return json.loads(asyncio.run(run()))


def test_every_removed_name_answers_with_its_replacement(root):
    assert len(RETIRED_TOOLS) == 23
    for name, use in RETIRED_TOOLS.items():
        out = _call(name, x=1)
        assert out["removed_tool"] == name
        assert out["use_instead"] == (use or "nothing: it has no replacement")
    assert [n for n, use in RETIRED_TOOLS.items() if not use] == ["find_dead_code"]
    assert knowledge_list(repo_root=root) == []  # nothing else happened


@pytest.mark.parametrize("expose", ["all", "auto", "core"])
def test_a_removed_name_is_in_no_list(root, monkeypatch, expose):
    config = root / ".cgh" / "config.toml"
    config.write_text(f'[tools]\nexpose = "{expose}"\n', encoding="utf-8")
    names = registered_tool_names(srv.mcp)
    monkeypatch.setattr(srv.tool_exposure, "builtin_names", names)

    async def listed() -> set[str]:
        async with Client(srv.mcp) as client:
            return {t.name for t in await client.list_tools()}

    shown = asyncio.run(listed())
    assert "resume" in shown
    assert not (shown | names) & set(RETIRED_TOOLS)


def test_a_plugin_tool_of_that_name_wins():
    server = FastMCP(name="retired-test")
    server.add_middleware(RetiredToolsMiddleware())

    @server.tool
    def hotspots() -> str:
        return '{"from": "the plugin"}'

    assert _call("hotspots", server) == {"from": "the plugin"}


def test_compact_session_saves_beside_the_checkpoint(root):
    rich = "Goal: ship it.\nNext step: open the pull request."
    saved = _call("checkpoint", session_id="s1", digest=rich)
    poor = _call("compact_session", session_id="s1", title="t", digest="short")
    assert poor["saved"] is True
    auto = "auto-checkpoint,session-digest"  # the hook's marker: never listed
    knowledge_record("Auto", "x", tags=auto, session_id="s1", repo_root=root)

    last = _call("resume", session_id="s1")["last_session"]
    assert (last["id"], last["excerpt"]) == (poor["id"], "short")
    (earlier,) = last["earlier_digests"]
    assert (earlier["id"], earlier["recorded"][:2]) == (saved["id"], "20")
    detail = _call("resume", session_id="s1", section="digests")
    assert [d["body"] for d in detail["digests"]] == ["short", rich, "x"]


def test_compact_session_without_its_text_says_nothing_was_saved(root):
    assert _call("compact_session", session_id="s1")["saved"] is False
    assert knowledge_list(repo_root=root) == []


def test_knowledge_search_without_a_question_points_to_the_list(root):
    knowledge_record("A note", "body", kind="note", repo_root=root)
    empty = _call("knowledge_search")["suggestion"]
    assert "knowledge_list" in empty and "Nothing recorded" not in empty
    asked = _call("knowledge_search", query="zebra")["suggestion"]
    assert "Nothing recorded" in asked["why"]


def test_resume_dates_the_notes_of_other_repos(root, monkeypatch):
    child = root.parent / "child"
    (child / ".cgh").mkdir(parents=True)
    knowledge_record("Child note", "body", kind="note", repo_root=child)
    monkeypatch.setattr("cgh.analysis.federation.resolve_children", lambda _r: [child])
    (note,) = _call("resume", scope="all")["federated_knowledge"]
    assert (note["title"], note["scope"]) == ("Child note", "child")
    assert note["recorded"].startswith("20")
    assert "origin_ts" not in note
