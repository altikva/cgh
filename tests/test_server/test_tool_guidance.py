# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-10-08
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Agents pick tools from their descriptions and the server
#              instructions. An IBM Bob session searched the code with
#              knowledge_search for a whole task, so the guide must reach
#              every agent and must name only tools that exist.

from __future__ import annotations

import asyncio
import re

import cgh.server as srv
from cgh.core.tool_exposure import CORE_TOOLS
from cgh.integrations.skill_installer import _USAGE_BODY
from cgh.integrations.tool_guide import SEARCH_GUIDE


def _tools() -> dict[str, str]:
    if hasattr(srv.mcp, "list_tools"):
        tools = asyncio.run(srv.mcp.list_tools())
        return {t.name: t.description or "" for t in tools}
    return {n: t.description or "" for n, t in asyncio.run(srv.mcp.get_tools()).items()}


def test_guide_reaches_server_instructions_and_installed_rules() -> None:
    assert SEARCH_GUIDE in (srv.mcp.instructions or "")
    assert SEARCH_GUIDE in _USAGE_BODY


def test_guide_names_only_registered_tools() -> None:
    tools = _tools()
    named = set(re.findall(r"\b([a-z_]+)\(", SEARCH_GUIDE))
    missing = named - set(tools)
    assert not missing, f"guide names unknown tools: {sorted(missing)}"


def test_knowledge_tools_say_they_do_not_search_code() -> None:
    tools = _tools()
    for name in ("knowledge_search", "knowledge_list"):
        text = " ".join(tools[name].split()).lower()
        assert "not the code" in text, name
        assert "fts_search" in text, name


def test_fts_search_says_it_takes_a_sentence() -> None:
    text = " ".join(_tools()["fts_search"].split()).lower()
    assert "sentence" in text and "code" in text


def test_resume_says_whose_work_to_continue() -> None:
    """Several sessions can share a repo: one must not take over another's."""
    text = " ".join(_tools()["resume"].split())
    assert "continue from it only when `own` is true" in text


def test_session_start_stays_light() -> None:
    """Every session pays for this text. Answer details belong in
    docs/MCP_TOOLS.md, not in a description."""
    # Recent fastmcp moves the Args section to the parameter schema, the oldest
    # supported one leaves it in the description: count the same text in both.
    core = {
        n: d.partition("\nArgs:\n")[0] for n, d in _tools().items() if n in CORE_TOOLS
    }
    assert set(core) == CORE_TOOLS
    assert sum(map(len, core.values())) < 9_000
    assert not {n: len(d) for n, d in core.items() if len(d) > 800}
    # Claude Code before 2.1.296 cuts the instructions past this length.
    assert len(srv.mcp.instructions or "") < 2_048
