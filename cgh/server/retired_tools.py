# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: For one version, a removed tool answers with its replacement.
#              Never registered, so in no list. To drop this, delete the file,
#              its test and its two lines in cgh/server/__init__.py.

from __future__ import annotations

from typing import Any

from fastmcp.exceptions import NotFoundError
from fastmcp.server.middleware import Middleware
from mcp.types import TextContent

from cgh.server._budget import dumps_answer

try:
    from fastmcp.tools import ToolResult
except ImportError:  # fastmcp 2.x does not export it there
    from fastmcp.tools.tool import ToolResult

_FRESH = "nothing to call: the store refreshes on its own"

RETIRED_TOOLS: dict[str, str] = {
    "call_stats": "the command `cgh stats`",
    "compact_session": "checkpoint(session_id, digest, title, tags, file_refs)",
    "doc_refs": "search_docs(query)",
    "fetch_and_index": "the command `cgh fetch`",
    "find_dead_code": "",
    "force_index": "the command `cgh force-index`",
    "graph_stats": "live_graph_stats(), or the command `cgh stats`",
    "hotspots": "architecture_report(), or the command `cgh report`",
    "impact_of": "impact_report(changed_files), or the command `cgh impact`",
    "import_cycles": "architecture_report(), or the command `cgh report`",
    "imports_of": "file_summary(file_path, imports=True)",
    "index_changed_files": "incremental_reindex(since=...)",
    "knowledge_diagnose": "knowledge_search(symptom=...)",
    "memory_list": "memory_search() without a query",
    "memory_rescan": _FRESH,
    "path_between": "find_callers(fn_name) and find_callees(fn_name), hop by hop",
    "plan_list": "context_for_task(task), which points at the matching plans",
    "plan_rescan": _FRESH,
    "plan_search": "context_for_task(task), which points at the matching plans",
    "search_fetched": "the command `cgh fetch --search`",
    "subgraph": "find_callers(fn_name) and find_callees(fn_name), hop by hop",
    "untested": "tests_for(symbol_or_file), one file at a time",
    "who_knows": "the command `git shortlog`",
}


def _answer(name: str, args: dict[str, Any]) -> str:
    out: dict[str, Any] = {
        "removed_tool": name,
        "use_instead": RETIRED_TOOLS[name] or "nothing: it has no replacement",
    }
    if name != "compact_session":
        return dumps_answer(out)
    # Installed rules ask for this call right before a compaction: unsaved, the
    # text is lost. It never replaces an earlier digest, which may say more.
    import cgh.server as _srv
    from cgh.server.tools_session import save_digest

    fields = ("session_id", "digest", "title", "tags", "file_refs")
    given = {k: str(args.get(k) or "") for k in fields}
    out["saved"] = bool(given["session_id"] and given["digest"])
    if out["saved"]:
        out["id"] = save_digest(_srv._root, **given, replace=False)
    else:
        out["missing"] = "session_id and digest are both required"
    return dumps_answer(out)


async def _registered(context: Any, name: str) -> bool:
    try:
        return await context.fastmcp_context.fastmcp.get_tool(name) is not None
    except NotFoundError:  # fastmcp 2.x raises where later ones return None
        return False


class RetiredToolsMiddleware(Middleware):
    """Answers a call to a removed name. A plugin tool of that name wins."""

    async def on_call_tool(self, context, call_next):
        name = context.message.name
        if name not in RETIRED_TOOLS or await _registered(context, name):
            return await call_next(context)
        from cgh.server import _logged_tool

        def retired(**args: Any) -> str:
            return _answer(name, args)

        retired.__name__ = name  # the name the call log records
        text = _logged_tool(retired)(**(context.message.arguments or {}))
        return ToolResult(content=[TextContent(type="text", text=text)])
