# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-06-07
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Read-only graph-insight MCP tools built over the GraphDB
#              protocol: file_summary (one-shot file orientation) and
#              shared_types (same-named types with agreeing fields in two
#              federated scopes, deduced at query time). Both are federated
#              across subrepos and return JSON strings.

from __future__ import annotations

import os
from pathlib import Path

from cgh.server._budget import dumps_answer

# Hard caps so a pathological graph never blows up the JSON response.
_SYMBOL_CAP = 200


# What file_summary keeps of a docstring once the answer is over its ceiling,
# and of the lists of import edges, before the symbol list itself is cut.
_SUMMARY_DOC_CLIP = 60
_SUMMARY_MODULE_DOC_CLIP = 160
_SUMMARY_EDGES_KEPT = 3
# Room kept for the hint and the counts added when the symbol list is cut.
_SUMMARY_HINT_ROOM = 300


def _qualified_name(row: dict) -> str:
    """`Class.method` for a method, from the node id
    ("<file_path>::<qualified_name>"); the bare name when the id has none."""
    name = row["name"]
    qualified = str(row.get("id") or "").rpartition("::")[2]
    return qualified if qualified.endswith(f".{name}") else name


def _first_line(row: dict) -> int:
    """Start line of a symbol row, from its "start-end" range."""
    try:
        return int(str(row.get("lines", "")).split("-", 1)[0])
    except ValueError:
        return 0


def _outline(symbols: list[dict]) -> dict[str, str]:
    """The symbols folded by class: ``{"Session 395-905": "get 655-671, ..."}``,
    with the module's own functions under "". A row costs its name and line
    range, about a third of what it takes as an object of its own."""
    ordered = sorted(symbols, key=_first_line)
    spans = {row["name"]: row["lines"] for row in ordered if row.get("_class")}
    folded: dict[str, list[str]] = {}
    for row in ordered:
        if row.get("_class"):
            folded.setdefault(f"{row['name']} {row['lines']}", [])
            continue
        owner, _, name = row["name"].rpartition(".")
        folded.setdefault(f"{owner} {spans.get(owner, '')}".strip(), []).append(
            f"{name} {row['lines']}"
        )
    return {owner: ", ".join(rows) for owner, rows in folded.items()}


def _fit_summary(payload: dict, max_bytes: int) -> None:
    """Bring a file_summary answer under ``max_bytes``, keeping each symbol's
    name and line range. Docstring heads are clipped and the import lists
    shortened to a few rows, then the heads are dropped from the last symbol
    up. Past that the symbols are folded into an `outline` by class, the module
    doc is clipped and the import lists shrink to their totals. Only then does
    the outline lose its tail, with `symbols_total`, `dropped` and a hint
    saying where the rest starts."""
    from cgh.server._budget import answer_bytes

    symbols = payload["functions"] + payload["classes"]
    for row in symbols:
        if not row.get("doc"):
            row.pop("doc", None)
    if answer_bytes(payload) <= max_bytes:
        return
    budget = max_bytes - _SUMMARY_HINT_ROOM
    for row in symbols:
        if len(row.get("doc", "")) > _SUMMARY_DOC_CLIP:
            row["doc"] = row["doc"][:_SUMMARY_DOC_CLIP]

    def cut_edges(kept: int) -> None:
        for key in ("imported_by", "imports"):
            rows = payload[key]
            if len(rows) > kept and answer_bytes(payload) > budget:
                payload.setdefault(f"{key}_total", len(rows))
                del rows[kept:]
                payload["truncated"] = True
                payload["hint"] = (
                    "Import lists cut to fit: imports=True lists them all."
                )

    # The symbols matter more here than the import edges imports=True lists.
    cut_edges(_SUMMARY_EDGES_KEPT)
    for row in reversed(symbols):
        if answer_bytes(payload) <= budget:
            return
        row.pop("doc", None)
    if answer_bytes(payload) <= budget:
        return
    symbols = [
        *payload.pop("functions"),
        *({**row, "_class": True} for row in payload.pop("classes")),
    ]
    symbols.sort(key=_first_line)
    payload["outline"] = _outline(symbols)
    payload["module_doc"] = payload["module_doc"][:_SUMMARY_MODULE_DOC_CLIP]
    cut_edges(0)
    kept = len(symbols)
    while answer_bytes(payload) > budget and kept > 1:
        kept -= 1
        payload["outline"] = _outline(symbols[:kept])
    if kept == len(symbols):
        return
    payload["truncated"] = True
    payload["symbols_total"] = len(symbols)
    payload["dropped"] = (payload.get("dropped") or 0) + len(symbols) - kept
    payload["hint"] = (
        f"Symbol list cut to fit: {kept} of {len(symbols)} shown, the others "
        f"start at line {_first_line(symbols[kept])} or later. symbol_lookup(name) "
        "for one symbol, imports=True for the imports, or Read a line range."
    )


def register(mcp) -> None:
    """Register graph-insight tools on the given FastMCP instance."""
    import cgh.server as _srv
    from cgh.analysis.federation import federate_flat
    from cgh.server import _get_conn, _logged_tool

    def _federate(query_fn):
        """Parent + federated children fan-out, flattened. Returns
        (results_with_scope, warnings). See federation.federate_flat."""
        return federate_flat(_get_conn, _srv._root, query_fn)

    def _abs(path: str) -> str:
        """Resolve a repo-relative path against the parent root."""
        if not os.path.isabs(path) and _srv._root:
            return str(_srv._root / path)
        return path

    def _looks_like_path(arg: str) -> bool:
        """Heuristic: does this argument name a file rather than a symbol?"""
        if "/" in arg or "\\" in arg:
            return True
        _, ext = os.path.splitext(arg)
        return ext in {
            ".py",
            ".ts",
            ".tsx",
            ".js",
            ".jsx",
            ".vue",
            ".go",
            ".rs",
            ".java",
            ".tf",
            ".md",
        }

    @mcp.tool()
    @_logged_tool
    def file_summary(file_path: str, imports: bool = False) -> str:
        """
        One-shot orientation for a single file. Returns its role / layer /
        lang / module_doc, the functions and classes it defines (name, as
        `Class.method` for a method, line range, docstring head), the modules it imports, and the files that
        import it. Use this BEFORE reading a file to decide which line
        ranges actually matter.

        Args:
          file_path: repo-relative or absolute path to the File node.
          imports: list only what the file imports, whole: module, symbol and
                   kind ("reexport", "dynamic", or "" for a plain import)

        Federated: the file may live in the parent or in any subrepo, so we
        query all scopes and aggregate. Each symbol / import row carries a
        `scope` tag when some come from a federated child. Symbols are
        capped at 200 with a truncation note, and the answer at about
        2 KB: past that, docstring heads are clipped then dropped and the
        import lists keep a few rows (`imports_total`,
        `imported_by_total`); a file with many symbols gets `outline` in
        place of `functions` and `classes`, one entry per class
        ({"Session 395-905": "get 655-671, send 752-829"}, "" for the
        module's own functions). Last, the outline loses its tail, with
        `truncated`, `symbols_total`, `dropped` and a `hint` naming the
        line the rest starts at. Each symbol keeps its name and line range.

        A repo file the graph does not hold yet (new, or changed since its
        last index) is indexed first: the answer then carries
        `indexed_now: true` and `on_demand: "indexed"`. A gitignored file
        is never indexed (`on_demand: "ignored"`).
        """
        from cgh.analysis import on_demand
        from cgh.server._budget import (
            FILE_SUMMARY_MAX_BYTES,
            drop_parent_scope,
            dumps_answer,
        )

        target = _abs(file_path)
        # A repo file the graph lacks or holds in an older version is
        # indexed now, then summarized (the owner holds the write connection).
        status = (
            on_demand.ensure_indexed(_srv._root, Path(target))
            if _srv._root
            else "fresh"
        )

        if imports:

            def edges(conn):
                return [
                    {
                        "module": row["dst_path"],
                        "symbol": row.get("edge_symbol", ""),
                        "kind": row.get("edge_kind") or "",
                    }
                    for row in conn.find_neighbors(
                        "IMPORTS",
                        src_key=target,
                        return_dst=["path"],
                        return_edge=["symbol", "kind"],
                    )
                ]

            found_edges, warnings = _federate(edges)
            out = {
                "file": target,
                "imports": found_edges,
                **on_demand.answer_fields(status),
            }
            if warnings:
                out["partial"] = True
                out["warnings"] = warnings
            return dumps_answer(out)

        def query(conn):
            rows: list[dict] = []
            # File node metadata. There is at most one per scope.
            for f in conn.find_nodes(
                "File",
                where={"path": target},
                return_fields=["path", "lang", "role", "layer", "module_doc"],
            ):
                rows.append(
                    {
                        "_kind": "file",
                        "path": f["path"],
                        "lang": f.get("lang") or "",
                        "role": f.get("role") or "",
                        "layer": f.get("layer") or "",
                        "module_doc": (f.get("module_doc") or "")[:300],
                    }
                )
            for label, kind in [("Function", "function"), ("Class", "class")]:
                for s in conn.find_nodes(
                    label,
                    where={"file_path": target},
                    return_fields=["id", "name", "start_line", "end_line", "docstring"],
                    order_by=["start_line"],
                    limit=_SYMBOL_CAP + 1,
                ):
                    rows.append(
                        {
                            "_kind": "symbol",
                            "symbol_kind": kind,
                            "name": _qualified_name(s),
                            "lines": f"{s['start_line']}-{s['end_line']}",
                            "doc": (s.get("docstring") or "")[:100],
                        }
                    )
            for imp in conn.find_neighbors(
                "IMPORTS", src_key=target, return_dst=["path"]
            ):
                rows.append({"_kind": "import", "module": imp["dst_path"]})
            for imp in conn.find_neighbors(
                "IMPORTS", dst_key=target, return_src=["path"]
            ):
                rows.append({"_kind": "imported_by", "file": imp["src_path"]})
            return rows

        results, warnings = _federate(query)

        meta = {"role": "", "layer": "", "lang": "", "module_doc": ""}
        functions: list[dict] = []
        classes: list[dict] = []
        modules: list[dict] = []
        imported_by: list[dict] = []
        found = False
        for row in results:
            kind = row.pop("_kind")
            scope = row.get("scope", "parent")
            if kind == "file":
                found = True
                for k in ("role", "layer", "lang", "module_doc"):
                    if not meta[k] and row.get(k):
                        meta[k] = row[k]
            elif kind == "symbol":
                bucket = functions if row["symbol_kind"] == "function" else classes
                bucket.append(
                    {
                        "name": row["name"],
                        "lines": row["lines"],
                        "doc": row["doc"],
                        "scope": scope,
                    }
                )
            elif kind == "import":
                modules.append({"module": row["module"], "scope": scope})
            elif kind == "imported_by":
                imported_by.append({"file": row["file"], "scope": scope})

        total_symbols = len(functions) + len(classes)
        truncated = total_symbols > _SYMBOL_CAP
        if truncated:
            # Trim functions first, then classes, to the global cap.
            keep_fn = min(len(functions), _SYMBOL_CAP)
            functions = functions[:keep_fn]
            classes = classes[: max(0, _SYMBOL_CAP - keep_fn)]

        payload: dict = {
            "file": target,
            "found": found,
            "role": meta["role"],
            "layer": meta["layer"],
            "lang": meta["lang"],
            "module_doc": meta["module_doc"],
            "functions": functions,
            "classes": classes,
            "imports": modules,
            "imported_by": imported_by,
            "truncated": truncated,
        }
        if truncated:
            payload["note"] = f"symbols capped at {_SYMBOL_CAP}"
        if status not in ("fresh", "unsupported"):
            payload["on_demand"] = status
            if status == "indexed":
                payload["indexed_now"] = True
                payload["note"] = " ".join(
                    filter(None, [payload.get("note"), on_demand.note(status)])
                )
        if warnings:
            payload["partial"] = True
            payload["warnings"] = warnings
        drop_parent_scope(functions + classes + modules + imported_by)
        _fit_summary(payload, FILE_SUMMARY_MAX_BYTES)
        return dumps_answer(payload)

    @mcp.tool()
    @_logged_tool
    def shared_types(
        name: str = "", min_confidence: float = 0.5, limit: int = 100
    ) -> str:
        """
        Types shared across federated repos, deduced at query time: a class,
        interface or object type alias defined under the same name in two
        scopes whose field names agree, such as a backend Pydantic model and
        the frontend TypeScript interface mirroring it. Federation stores no
        cross-repo edge; this view stores nothing either.

        Args:
          name:           only this type name (default: every shared name).
          min_confidence: lowest share of matching fields to report, 0..1
                          (default 0.5). snake_case and camelCase compare
                          equal.
          limit:          most pairs to return, best first (default 100).

        Returns JSON `shared_types`: one `{name, scopes, matched_fields,
        confidence, deduced: true, definitions, only_in}` per pair, with
        `definitions` giving each side's scope, file, line and fields and
        `only_in` the fields one side lacks (drift). Reads Python and
        TypeScript / JavaScript declarations. Children are opened read-only.
        """
        from cgh.analysis.shared_types import shared_types_report

        payload = shared_types_report(
            _get_conn,
            _srv._root,
            name=name,
            min_confidence=float(min_confidence),
            limit=int(limit),
        )
        return dumps_answer(payload)
