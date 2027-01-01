# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-09-16
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: SQLite backend implementing the GraphDB protocol. A near-line-for
#              -line port of the DuckDB backend: both speak SQL, so the schema,
#              the ON CONFLICT upserts, the recursive-CTE traversals and the
#              "?"-parameter queries are identical. The point of this backend is
#              weight: SQLite is already bundled for FTS, so it adds ~0 to a
#              frozen binary, where DuckDB's native library is ~50 MB. Two
#              dialect adjustments vs DuckDB: LIKE is forced case-sensitive to
#              match DuckDB's contains semantics, and writes run in WAL with a
#              commit on close.

from __future__ import annotations

import re
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from cgh.core.protocol import QueryResult
from cgh.core.utils import checked_identifier as _ident
from cgh.core.utils import chunks as _chunks

# The DDL is dialect-neutral enough that DuckDB and SQLite share it verbatim
# (SQLite gives DOUBLE/BIGINT the usual affinities; composite PKs, partial
# indexes and IF NOT EXISTS all work). Kept inline so this backend has no
# import dependency on the duckdb-importing schema module.
_NODE_TABLES = [
    """CREATE TABLE IF NOT EXISTS file (
        path TEXT PRIMARY KEY, lang TEXT, mtime DOUBLE, git_blob_sha TEXT,
        role TEXT, layer TEXT, module_doc TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS endpoint (
        id TEXT PRIMARY KEY, method TEXT, path TEXT, framework TEXT,
        file_path TEXT, start_line BIGINT, router TEXT, is_test BOOLEAN
    )""",
    """CREATE TABLE IF NOT EXISTS function (
        id TEXT PRIMARY KEY, name TEXT, file_path TEXT, start_line BIGINT,
        end_line BIGINT, docstring TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS class (
        id TEXT PRIMARY KEY, name TEXT, file_path TEXT, start_line BIGINT,
        end_line BIGINT, docstring TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS tf_resource (
        id TEXT PRIMARY KEY, name TEXT, type TEXT, file_path TEXT,
        start_line BIGINT, end_line BIGINT, kind TEXT, address TEXT,
        module_dir TEXT, source_dir TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS tf_var (
        id TEXT PRIMARY KEY, name TEXT, kind TEXT, file_path TEXT, start_line BIGINT,
        end_line BIGINT, address TEXT, module_dir TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS md_section (
        id TEXT PRIMARY KEY, title TEXT, level BIGINT, file_path TEXT,
        start_line BIGINT, end_line BIGINT, body_preview TEXT, anchor TEXT,
        kind TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS package (
        id TEXT PRIMARY KEY, name TEXT, pkg_key TEXT, ecosystem TEXT, version TEXT,
        file_path TEXT, start_line BIGINT, workspaces TEXT, workspace_root TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS mcp_server (
        id TEXT PRIMARY KEY, name TEXT, file_path TEXT, start_line BIGINT,
        transport TEXT, command TEXT, url TEXT, arg_count BIGINT, env_keys TEXT,
        header_keys TEXT
    )""",
]

# Columns added after a graph may already exist on disk, mirrored from the
# DuckDB backend's MIGRATIONS. SQLite has no ADD COLUMN IF NOT EXISTS, so
# each is applied only when the column is missing.
_MIGRATIONS = [
    ("md_section", "kind", "TEXT"),
    ("tf_resource", "kind", "TEXT"),
    ("tf_resource", "address", "TEXT"),
    ("tf_resource", "module_dir", "TEXT"),
    ("tf_resource", "source_dir", "TEXT"),
    ("tf_var", "end_line", "BIGINT"),
    ("tf_var", "address", "TEXT"),
    ("tf_var", "module_dir", "TEXT"),
    ("call_site", "kind", "TEXT NOT NULL DEFAULT ''"),
    ("call_site", "hint", "TEXT NOT NULL DEFAULT ''"),
    ("call_site", "ctx", "TEXT NOT NULL DEFAULT ''"),
    ("endpoint", "router", "TEXT"),
    ("endpoint", "is_test", "BOOLEAN"),
    ("edge_imports", "kind", "TEXT DEFAULT ''"),
]

_EDGE_TABLES = [
    """CREATE TABLE IF NOT EXISTS edge_imports (
        from_path TEXT, to_path TEXT, symbol TEXT NOT NULL DEFAULT '',
        kind TEXT DEFAULT '',
        PRIMARY KEY (from_path, to_path, symbol)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_defines_fn (
        from_path TEXT, to_id TEXT, PRIMARY KEY (from_path, to_id)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_defines_class (
        from_path TEXT, to_id TEXT, PRIMARY KEY (from_path, to_id)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_calls (
        from_id TEXT, to_id TEXT, PRIMARY KEY (from_id, to_id)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_inherits (
        from_id TEXT, to_id TEXT, PRIMARY KEY (from_id, to_id)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_has_method (
        from_id TEXT, to_id TEXT, PRIMARY KEY (from_id, to_id)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_tf_depends (
        from_id TEXT, to_id TEXT, PRIMARY KEY (from_id, to_id)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_tf_refs_var (
        from_id TEXT, to_id TEXT, PRIMARY KEY (from_id, to_id)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_tf_var_depends (
        from_id TEXT, to_id TEXT, PRIMARY KEY (from_id, to_id)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_tf_var_refs (
        from_id TEXT, to_id TEXT, PRIMARY KEY (from_id, to_id)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_defines_resource (
        from_path TEXT, to_id TEXT, PRIMARY KEY (from_path, to_id)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_defines_tfvar (
        from_path TEXT, to_id TEXT, PRIMARY KEY (from_path, to_id)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_defines_section (
        from_path TEXT, to_id TEXT, PRIMARY KEY (from_path, to_id)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_md_links_to (
        from_id TEXT, to_path TEXT, label TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (from_id, to_path, label)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_md_refs_symbol (
        from_id TEXT, to_id TEXT, context TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (from_id, to_id, context)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_md_refs_class (
        from_id TEXT, to_id TEXT, context TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (from_id, to_id, context)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_contains_section (
        from_id TEXT, to_id TEXT, PRIMARY KEY (from_id, to_id)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_defines_endpoint (
        from_path TEXT, to_id TEXT, PRIMARY KEY (from_path, to_id)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_implemented_by (
        from_id TEXT, to_id TEXT, PRIMARY KEY (from_id, to_id)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_defines_package (
        from_path TEXT, to_id TEXT, PRIMARY KEY (from_path, to_id)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_depends_on (
        from_id TEXT, to_id TEXT, dep_group TEXT NOT NULL DEFAULT '',
        spec TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (from_id, to_id, dep_group, spec)
    )""",
    """CREATE TABLE IF NOT EXISTS edge_defines_mcp_server (
        from_path TEXT, to_id TEXT, PRIMARY KEY (from_path, to_id)
    )""",
]

# Mirrors schema_duckdb.SIDE_TABLES: call sites by callee name (or resolved
# target id) and the other by-name references, so their edges can be rebuilt
# from either end, plus the per-file stamps that reveal an older writer.
_SIDE_TABLES = [
    """CREATE TABLE IF NOT EXISTS call_site (
        from_id TEXT, file_path TEXT, name TEXT, to_id TEXT NOT NULL DEFAULT '',
        kind TEXT NOT NULL DEFAULT '', hint TEXT NOT NULL DEFAULT '',
        ctx TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE IF NOT EXISTS name_ref (
        kind TEXT, from_id TEXT, file_path TEXT, name TEXT,
        extra TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE IF NOT EXISTS file_stamp (path TEXT, mtime REAL)""",
    """CREATE TABLE IF NOT EXISTS rationale (
        file_path TEXT, line INTEGER, tag TEXT, text TEXT,
        symbol_id TEXT NOT NULL DEFAULT '', symbol TEXT NOT NULL DEFAULT '',
        symbol_kind TEXT NOT NULL DEFAULT '', symbol_line INTEGER,
        adr TEXT NOT NULL DEFAULT ''
    )""",
]

_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_imports_to ON edge_imports(to_path)",
    "CREATE INDEX IF NOT EXISTS idx_calls_to ON edge_calls(to_id)",
    "CREATE INDEX IF NOT EXISTS idx_inherits_to ON edge_inherits(to_id)",
    "CREATE INDEX IF NOT EXISTS idx_has_method_to ON edge_has_method(to_id)",
    "CREATE INDEX IF NOT EXISTS idx_function_file ON function(file_path)",
    "CREATE INDEX IF NOT EXISTS idx_class_file ON class(file_path)",
    "CREATE INDEX IF NOT EXISTS idx_md_section_file ON md_section(file_path)",
    "CREATE INDEX IF NOT EXISTS idx_endpoint_file ON endpoint(file_path)",
    "CREATE INDEX IF NOT EXISTS idx_call_site_name ON call_site(name)",
    "CREATE INDEX IF NOT EXISTS idx_call_site_file ON call_site(file_path)",
    "CREATE INDEX IF NOT EXISTS idx_call_site_to ON call_site(to_id)",
    "CREATE INDEX IF NOT EXISTS idx_name_ref_name ON name_ref(name)",
    "CREATE INDEX IF NOT EXISTS idx_name_ref_file ON name_ref(file_path)",
    "CREATE INDEX IF NOT EXISTS idx_name_ref_from ON name_ref(from_id)",
    "CREATE INDEX IF NOT EXISTS idx_file_stamp_path ON file_stamp(path)",
    "CREATE INDEX IF NOT EXISTS idx_rationale_file ON rationale(file_path)",
    "CREATE INDEX IF NOT EXISTS idx_rationale_symbol ON rationale(symbol_id)",
    # These have no DuckDB equivalent: DuckDB's columnar scan needs no index,
    # but SQLite's nested-loop join does. Without idx_function_name, a
    # find_callers/find_callees join full-scans the edge table (measured 27 ms
    # vs 0.002 ms with it on a 58k-edge graph). The from-side calls index and
    # the name indexes let the planner anchor the join on the named symbol.
    "CREATE INDEX IF NOT EXISTS idx_function_name ON function(name)",
    "CREATE INDEX IF NOT EXISTS idx_class_name ON class(name)",
    "CREATE INDEX IF NOT EXISTS idx_calls_from ON edge_calls(from_id)",
    "CREATE INDEX IF NOT EXISTS idx_inherits_from ON edge_inherits(from_id)",
    "CREATE INDEX IF NOT EXISTS idx_tf_resource_dir ON tf_resource(module_dir)",
    "CREATE INDEX IF NOT EXISTS idx_tf_var_dir ON tf_var(module_dir)",
    "CREATE INDEX IF NOT EXISTS idx_tf_resource_address ON tf_resource(address)",
    "CREATE INDEX IF NOT EXISTS idx_tf_var_address ON tf_var(address)",
    "CREATE INDEX IF NOT EXISTS idx_tf_resource_file ON tf_resource(file_path)",
    "CREATE INDEX IF NOT EXISTS idx_tf_var_file ON tf_var(file_path)",
    "CREATE INDEX IF NOT EXISTS idx_tf_depends_to ON edge_tf_depends(to_id)",
    "CREATE INDEX IF NOT EXISTS idx_tf_refs_var_to ON edge_tf_refs_var(to_id)",
    "CREATE INDEX IF NOT EXISTS idx_tf_var_depends_to ON edge_tf_var_depends(to_id)",
    "CREATE INDEX IF NOT EXISTS idx_tf_var_refs_to ON edge_tf_var_refs(to_id)",
    "CREATE INDEX IF NOT EXISTS idx_package_key ON package(pkg_key)",
    "CREATE INDEX IF NOT EXISTS idx_depends_on_to ON edge_depends_on(to_id)",
]

_INDEX_NAMES = [ddl.split(" ON ")[0].rsplit(" ", 1)[-1] for ddl in _INDEXES]

_NAMED_PARAM = re.compile(r"\$(\w+)")


class SQLiteQueryResult:
    """Adapter wrapping a sqlite3 cursor to match the QueryResult protocol.
    Materialises rows + column names up front, like the DuckDB adapter."""

    def __init__(self, cursor: sqlite3.Cursor) -> None:
        desc = cursor.description or []
        self._columns: list[str] = [d[0] for d in desc]
        self._rows: list[tuple[Any, ...]] = cursor.fetchall()
        self._pos = 0

    def has_next(self) -> bool:
        return self._pos < len(self._rows)

    def get_next(self) -> list[Any]:
        row = self._rows[self._pos]
        self._pos += 1
        return list(row)

    def get_column_names(self) -> list[str]:
        return list(self._columns)


class SQLiteGraphDB:
    """Adapter wrapping sqlite3.Connection to match the GraphDB protocol."""

    def __init__(self, db_path: str, read_only: bool = False) -> None:
        if read_only:
            # Open read-only via URI so a reader never creates the file or
            # takes a write lock (mirrors DuckDB's read_only connect).
            self._conn = sqlite3.connect(
                f"file:{db_path}?mode=ro", uri=True, check_same_thread=False
            )
            self._read_only = True
        else:
            self._read_only = False
            self._conn = sqlite3.connect(db_path, check_same_thread=False)
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
        # DuckDB's LIKE is case-sensitive and cgh's contains queries rely on
        # that (Cypher CONTAINS is case-sensitive too). SQLite LIKE is
        # case-insensitive by default, so force the match.
        self._conn.execute("PRAGMA case_sensitive_like=ON")
        if not read_only:
            for ddl in _NODE_TABLES + _EDGE_TABLES + _SIDE_TABLES:
                self._conn.execute(ddl)
            # Migrations before the indexes: an index can name a column an
            # older table only gets from its migration.
            for table, column, sql_type in _MIGRATIONS:
                have = {r[1] for r in self._conn.execute(f"PRAGMA table_info({table})")}
                if column not in have:
                    self._conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}"
                    )
            for ddl in _INDEXES:
                self._conn.execute(ddl)
            self._conn.commit()

    def execute(self, query: str, params: dict | None = None) -> QueryResult:
        if params is None:
            cursor = self._conn.execute(query)
        elif isinstance(params, dict):
            # DuckDB raw queries use $name; SQLite's binding wants :name.
            cursor = self._conn.execute(_NAMED_PARAM.sub(r":\1", query), params)
        else:
            cursor = self._conn.execute(query, params)
        return SQLiteQueryResult(cursor)

    def close(self) -> None:
        # SQLite batches writes in a transaction; commit before releasing so
        # the owner's work is durable (DuckDB auto-commits, this matches it).
        # PRAGMA optimize refreshes the stats the query planner uses to pick a
        # join order, so the next reader gets index-anchored plans, not scans.
        try:
            if not self._read_only:
                self._conn.execute("PRAGMA optimize")
            self._conn.commit()
        except sqlite3.Error:
            pass
        self._conn.close()

    # --- Write helpers --------------------------------------------------

    def upsert_node(
        self, label: str, key_field: str, key_value: Any, props: dict[str, Any]
    ) -> None:
        from cgh.core.graph_model import NODES

        if label not in NODES:
            raise ValueError(f"Unknown node label: {label!r}")
        table = NODES[label].table

        cols = [key_field, *props.keys()]
        values = [key_value, *props.values()]
        placeholders = ", ".join("?" for _ in cols)
        col_list = ", ".join(cols)
        if props:
            update_clause = ", ".join(f"{c} = excluded.{c}" for c in props)
            sql = (
                f"INSERT INTO {table} ({col_list}) VALUES ({placeholders}) "
                f"ON CONFLICT ({key_field}) DO UPDATE SET {update_clause}"
            )
        else:
            sql = (
                f"INSERT INTO {table} ({col_list}) VALUES ({placeholders}) "
                f"ON CONFLICT ({key_field}) DO NOTHING"
            )
        self._conn.execute(sql, values)

    def upsert_nodes(
        self, label: str, key_field: str, rows: list[tuple[Any, dict[str, Any]]]
    ) -> None:
        """Batched upsert_node: one multi-row statement per chunk. A key
        given twice keeps its last props (one statement may not update the
        same row twice)."""
        from cgh.core.graph_model import NODES

        if label not in NODES:
            raise ValueError(f"Unknown node label: {label!r}")
        if not rows:
            return
        table = NODES[label].table
        last = {key: props for key, props in rows}
        keys = list(next(iter(last.values())).keys())
        if any(list(props.keys()) != keys for props in last.values()):
            raise ValueError(f"{label} rows need the same props")
        cols = [key_field, *keys]
        conflict = (
            "DO UPDATE SET " + ", ".join(f"{c} = excluded.{c}" for c in keys)
            if keys
            else "DO NOTHING"
        )
        row_ph = "(" + ", ".join("?" for _ in cols) + ")"
        items = list(last.items())
        for chunk in _chunks(items, max(1, 400 // len(cols))):
            self._conn.execute(
                f"INSERT INTO {table} ({', '.join(cols)}) VALUES "
                + ", ".join(row_ph for _ in chunk)
                + f" ON CONFLICT ({key_field}) {conflict}",
                [v for key, props in chunk for v in (key, *props.values())],
            )

    def ensure_edge(
        self,
        edge_type: str,
        src_key_value: Any,
        dst_key_value: Any,
        edge_props: dict[str, Any] | None = None,
    ) -> None:
        from cgh.core.graph_model import EDGES

        if edge_type not in EDGES:
            raise ValueError(f"Unknown edge type: {edge_type!r}")
        spec = EDGES[edge_type]

        cols = [spec.src_column, spec.dst_column, *spec.prop_columns]
        values: list[Any] = [src_key_value, dst_key_value]
        if spec.prop_columns:
            if edge_props is None:
                raise ValueError(
                    f"Edge {edge_type!r} requires props {spec.prop_columns}, got None"
                )
            for col in spec.prop_columns:
                values.append(edge_props.get(col, ""))
        placeholders = ", ".join("?" for _ in cols)
        col_list = ", ".join(cols)
        sql = (
            f"INSERT INTO {spec.table} ({col_list}) VALUES ({placeholders}) "
            f"ON CONFLICT DO NOTHING"
        )
        self._conn.execute(sql, values)

    def ensure_edges(self, edge_type: str, pairs: list[tuple[Any, ...]]) -> None:
        """Batched ensure_edge: (src, dst, *props) rows, props in the edge's
        prop_columns order."""
        from cgh.core.graph_model import EDGES

        if edge_type not in EDGES:
            raise ValueError(f"Unknown edge type: {edge_type!r}")
        spec = EDGES[edge_type]
        cols = [spec.src_column, spec.dst_column, *spec.prop_columns]
        width = len(cols)
        rows = [(*row[:2], *("" if v is None else v for v in row[2:])) for row in pairs]
        if any(len(row) != width for row in rows):
            raise ValueError(f"Edge {edge_type!r} rows need {width} values")
        unique = list(dict.fromkeys(rows))
        row_ph = "(" + ", ".join("?" for _ in cols) + ")"
        for chunk in _chunks(unique, 400 // width * 2):
            values = ", ".join(row_ph for _ in chunk)
            self._conn.execute(
                f"INSERT INTO {spec.table} ({', '.join(cols)}) "
                f"VALUES {values} ON CONFLICT DO NOTHING",
                [v for row in chunk for v in row],
            )

    def purge_file_data(self, file_path: str) -> None:
        from cgh.core.graph_model import NODES, edges_touching

        for spec in NODES.values():
            if not spec.has_file_path:
                continue
            ids_rows = self._conn.execute(
                f"SELECT id FROM {spec.table} WHERE file_path = ?", [file_path]
            ).fetchall()
            ids = [r[0] for r in ids_rows]

            for edge in edges_touching(spec.label):
                if edge.src_label == spec.label:
                    column = edge.src_column
                    if column.endswith("_path"):
                        self._conn.execute(
                            f"DELETE FROM {edge.table} WHERE {column} = ?", [file_path]
                        )
                    elif ids:
                        ph = ", ".join("?" for _ in ids)
                        self._conn.execute(
                            f"DELETE FROM {edge.table} WHERE {column} IN ({ph})", ids
                        )
                if edge.dst_label == spec.label:
                    column = edge.dst_column
                    if column.endswith("_path"):
                        self._conn.execute(
                            f"DELETE FROM {edge.table} WHERE {column} = ?", [file_path]
                        )
                    elif ids:
                        ph = ", ".join("?" for _ in ids)
                        self._conn.execute(
                            f"DELETE FROM {edge.table} WHERE {column} IN ({ph})", ids
                        )

        for spec in NODES.values():
            if not spec.has_file_path:
                continue
            self._conn.execute(
                f"DELETE FROM {spec.table} WHERE file_path = ?", [file_path]
            )

        self._conn.execute("DELETE FROM edge_imports WHERE from_path = ?", [file_path])
        self._conn.execute("DELETE FROM call_site WHERE file_path = ?", [file_path])
        self._conn.execute("DELETE FROM name_ref WHERE file_path = ?", [file_path])
        self._conn.execute("DELETE FROM file_stamp WHERE path = ?", [file_path])
        self._conn.execute("DELETE FROM rationale WHERE file_path = ?", [file_path])

    # --- Writer stamps --------------------------------------------------

    def stamp_file(self, file_path: str, mtime: float) -> None:
        self._conn.execute("DELETE FROM file_stamp WHERE path = ?", [file_path])
        self._conn.execute(
            "INSERT INTO file_stamp (path, mtime) VALUES (?, ?)", [file_path, mtime]
        )

    def unstamped_files(self) -> tuple[list[str], list[str]]:
        from cgh.core.graph_model import ORPHAN_REFS_SQL, STALE_FILES_SQL

        stale = self._conn.execute(STALE_FILES_SQL).fetchall()
        orphans = self._conn.execute(ORPHAN_REFS_SQL).fetchall()
        return sorted(r[0] for r in stale), sorted(r[0] for r in orphans)

    # --- Rationale comments ---------------------------------------------

    def replace_rationale(self, file_path: str, rows: list[tuple[Any, ...]]) -> None:
        self._conn.execute("DELETE FROM rationale WHERE file_path = ?", [file_path])
        for chunk in _chunks(rows, 100):
            values = ", ".join("(?, ?, ?, ?, ?, ?, ?, ?, ?)" for _ in chunk)
            params = [v for row in chunk for v in (file_path, *row)]
            self._conn.execute(
                "INSERT INTO rationale (file_path, line, tag, text, symbol_id, "
                f"symbol, symbol_kind, symbol_line, adr) VALUES {values}",
                params,
            )

    def rationale_rows(
        self,
        symbol: str = "",
        file_suffix: str = "",
        tag: str = "",
        symbol_ids: list[str] | None = None,
        file_paths: list[str] | None = None,
        limit: int = 0,
    ) -> list[dict[str, Any]]:
        from cgh.core.graph_model import RATIONALE_COLUMNS, rationale_rows_sql

        if symbol_ids is not None or file_paths is not None:
            # Chunk the longer IN list so a statement stays under the
            # parameter limit; the other one is passed whole.
            out: list[dict[str, Any]] = []
            ids = None if symbol_ids is None else sorted(set(symbol_ids))
            paths = None if file_paths is None else sorted(set(file_paths))
            for chunk in _chunks(ids if ids is not None else paths or []):
                chunk_ids, chunk_paths = (
                    (chunk, paths) if ids is not None else (None, chunk)
                )
                sql, params = rationale_rows_sql(
                    symbol, file_suffix, tag, chunk_ids, chunk_paths, 0
                )
                rows = self._conn.execute(sql, params).fetchall()
                out.extend(dict(zip(RATIONALE_COLUMNS, r, strict=True)) for r in rows)
            out.sort(key=lambda r: (r["file_path"], r["line"]))
            return out[:limit] if limit and limit > 0 else out
        sql, params = rationale_rows_sql(symbol, file_suffix, tag, None, None, limit)
        rows = self._conn.execute(sql, params).fetchall()
        return [dict(zip(RATIONALE_COLUMNS, r, strict=True)) for r in rows]

    # --- Name references ------------------------------------------------

    def replace_name_refs(
        self, file_path: str, rows: list[tuple[str, str, str, str]]
    ) -> None:
        self._conn.execute("DELETE FROM name_ref WHERE file_path = ?", [file_path])
        for chunk in _chunks(rows, 150):
            values = ", ".join("(?, ?, ?, ?, ?)" for _ in chunk)
            params = [v for k, f, n, e in chunk for v in (k, f, file_path, n, e)]
            self._conn.execute(
                "INSERT INTO name_ref (kind, from_id, file_path, name, extra) "
                f"VALUES {values}",
                params,
            )

    def add_name_refs(self, rows: list[tuple[str, str, str, str, str]]) -> None:
        for chunk in _chunks(rows, 150):
            values = ", ".join("(?, ?, ?, ?, ?)" for _ in chunk)
            self._conn.execute(
                "INSERT INTO name_ref (kind, from_id, file_path, name, extra) "
                f"VALUES {values}",
                [v for row in chunk for v in row],
            )

    def name_refs_into(
        self, names: list[str], exclude_file: str
    ) -> list[tuple[str, str, str, str, str]]:
        out: list[tuple[str, str, str, str, str]] = []
        for chunk in _chunks(sorted(set(names))):
            ph = ", ".join("?" for _ in chunk)
            rows = self._conn.execute(
                "SELECT kind, from_id, file_path, name, extra FROM name_ref "
                f"WHERE name IN ({ph}) AND file_path <> ?",
                [*chunk, exclude_file],
            ).fetchall()
            out.extend(tuple(r) for r in rows)
        return out

    def name_refs_of_kind(self, kind: str) -> list[tuple[str, str, str]]:
        rows = self._conn.execute(
            "SELECT from_id, name, extra FROM name_ref WHERE kind = ? "
            "ORDER BY from_id, name, extra",
            [kind],
        ).fetchall()
        return [tuple(r) for r in rows]

    def node_keys_matching(
        self, label: str, field: str, values: list[Any]
    ) -> list[tuple[Any, Any]]:
        from cgh.core.graph_model import NODES

        if label not in NODES:
            raise ValueError(f"Unknown node label: {label!r}")
        spec = NODES[label]
        col = _ident(field)
        out: list[tuple[Any, Any]] = []
        for chunk in _chunks(sorted(set(values))):
            ph = ", ".join("?" for _ in chunk)
            rows = self._conn.execute(
                f"SELECT {spec.key_field}, {col} FROM {spec.table} "
                f"WHERE {col} IN ({ph})",
                chunk,
            ).fetchall()
            out.extend(tuple(r) for r in rows)
        return out

    # --- Call sites -----------------------------------------------------

    def replace_call_sites(self, file_path: str, rows: list[tuple[str, ...]]) -> None:
        self._conn.execute("DELETE FROM call_site WHERE file_path = ?", [file_path])
        full = [(*row, "", "", "")[:6] for row in rows]
        for chunk in _chunks(full, 120):
            values = ", ".join("(?, ?, ?, ?, ?, ?, ?)" for _ in chunk)
            params = [
                v for f, n, t, k, h, c in chunk for v in (f, file_path, n, t, k, h, c)
            ]
            self._conn.execute(
                "INSERT INTO call_site (from_id, file_path, name, to_id, kind, hint, ctx) "
                f"VALUES {values}",
                params,
            )

    def call_sites_into(
        self, names: list[str], ids: list[str], exclude_file: str
    ) -> list[tuple[str, ...]]:
        out: list[tuple[str, ...]] = []
        for column, guard, keys in (
            ("name", "to_id = '' AND ", names),
            ("to_id", "", ids),
        ):
            for chunk in _chunks(sorted(set(keys))):
                ph = ", ".join("?" for _ in chunk)
                rows = self._conn.execute(
                    "SELECT from_id, file_path, name, to_id, kind, hint, ctx "
                    f"FROM call_site WHERE {guard}{column} IN ({ph}) AND file_path <> ?",
                    [*chunk, exclude_file],
                ).fetchall()
                out.extend(tuple("" if v is None else v for v in r) for r in rows)
        return out

    def call_sites_in(self, paths: list[str]) -> list[tuple[str, ...]]:
        out: list[tuple[str, ...]] = []
        for chunk in _chunks(sorted(set(paths))):
            ph = ", ".join("?" for _ in chunk)
            rows = self._conn.execute(
                "SELECT from_id, file_path, name, to_id, kind, hint, ctx "
                f"FROM call_site WHERE file_path IN ({ph})",
                chunk,
            ).fetchall()
            out.extend(tuple("" if v is None else v for v in r) for r in rows)
        return out

    def call_sites_from(self, from_ids: list[str]) -> list[tuple[str, ...]]:
        out: list[tuple[str, ...]] = []
        for chunk in _chunks(sorted(set(from_ids)), 200):
            # A Function id starts with its file path: filter on the indexed
            # file column first, then on the exact ids.
            files = sorted({i.rsplit("::", 1)[0] for i in chunk})
            rows = self._conn.execute(
                "SELECT from_id, file_path, name, to_id, kind, hint, ctx FROM call_site "
                f"WHERE file_path IN ({', '.join('?' for _ in files)}) "
                f"AND from_id IN ({', '.join('?' for _ in chunk)})",
                [*files, *chunk],
            ).fetchall()
            out.extend(tuple("" if v is None else v for v in r) for r in rows)
        return out

    def function_defs_named(self, names: list[str]) -> list[tuple[str, str, str]]:
        out: list[tuple[str, str, str]] = []
        for chunk in _chunks(sorted(set(names))):
            ph = ", ".join("?" for _ in chunk)
            rows = self._conn.execute(
                f"SELECT id, name, file_path FROM function WHERE name IN ({ph})",
                chunk,
            ).fetchall()
            out.extend(tuple(r) for r in rows)
        return out

    def call_targets_named(
        self, names: list[str]
    ) -> list[tuple[str, str, str, str, tuple[str, ...]]]:
        found: dict[str, tuple[str, str, str, str]] = {}
        bases: dict[str, set[str]] = {}
        for chunk in _chunks(sorted(set(names))):
            ph = ", ".join("?" for _ in chunk)
            rows = self._conn.execute(
                "SELECT f.id, f.name, f.file_path, h.from_id, r.name FROM function f "
                "LEFT JOIN edge_has_method h ON h.to_id = f.id "
                "LEFT JOIN name_ref r ON r.from_id = h.from_id AND r.kind = 'inherits' "
                f"WHERE f.name IN ({ph})",
                chunk,
            ).fetchall()
            for fn_id, name, file_path, class_id, base in rows:
                found.setdefault(fn_id, (fn_id, name, file_path, class_id or ""))
                if base:
                    bases.setdefault(fn_id, set()).add(base)
        return [(*row, tuple(sorted(bases.get(row[0], ())))) for row in found.values()]

    def class_bases_named(self, names: list[str]) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for chunk in _chunks(sorted(set(names))):
            ph = ", ".join("?" for _ in chunk)
            rows = self._conn.execute(
                'SELECT DISTINCT c.name, r.name FROM "class" c '
                "JOIN name_ref r ON r.from_id = c.id AND r.kind = 'inherits' "
                f"WHERE c.name IN ({ph})",
                chunk,
            ).fetchall()
            out.extend(tuple(r) for r in rows)
        return sorted(out)

    def class_children_named(self, names: list[str]) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for chunk in _chunks(sorted(set(names)), 100):
            ph = ", ".join("?" for _ in chunk)
            like = " OR ".join("r.name LIKE ?" for _ in chunk)
            rows = self._conn.execute(
                'SELECT DISTINCT c.name, r.name FROM name_ref r JOIN "class" c '
                "ON c.id = r.from_id WHERE r.kind = 'inherits' "
                f"AND (r.name IN ({ph}) OR {like})",
                [*chunk, *(f"%.{n}" for n in chunk)],
            ).fetchall()
            out.extend(tuple(r) for r in rows)
        return sorted(out)

    def call_site_names_on(self, classes: list[str]) -> list[str]:
        out: set[str] = set()
        for chunk in _chunks(sorted(set(classes))):
            ph = ", ".join("?" for _ in chunk)
            rows = self._conn.execute(
                "SELECT DISTINCT name FROM call_site "
                f"WHERE to_id = '' AND kind = 'cls' AND substr(ctx, 1, instr(ctx || '?', '?') - 1) IN ({ph})",
                chunk,
            ).fetchall()
            out.update(r[0] for r in rows)
        return sorted(out)

    def go_typed_site_names(self) -> list[str]:
        rows = self._conn.execute(
            "SELECT DISTINCT name FROM call_site "
            "WHERE to_id = '' AND kind = 'attr' AND substr(ctx, 1, 1) = '?'"
        ).fetchall()
        return sorted(r[0] for r in rows)

    def followed_site_names(self) -> list[str]:
        rows = self._conn.execute(
            "SELECT DISTINCT name FROM call_site "
            "WHERE to_id = '' AND instr(ctx, '?[') > 0"
        ).fetchall()
        return sorted(r[0] for r in rows)

    def definitions_in(self, file_path: str) -> set[tuple[str, ...]]:
        functions = self._conn.execute(
            "SELECT f.id, f.name, COALESCE(h.from_id, ''), COALESCE(r.name, '') "
            "FROM function f "
            "LEFT JOIN edge_has_method h ON h.to_id = f.id "
            "LEFT JOIN name_ref r ON r.from_id = h.from_id AND r.kind = 'inherits' "
            "WHERE f.file_path = ?",
            [file_path],
        ).fetchall()
        classes = self._conn.execute(
            "SELECT '', c.name, c.id, COALESCE(r.name, '') FROM \"class\" c "
            "LEFT JOIN name_ref r ON r.from_id = c.id AND r.kind = 'inherits' "
            "WHERE c.file_path = ?",
            [file_path],
        ).fetchall()
        return {tuple(r) for r in (*functions, *classes)}

    def calls_into(self, file_path: str) -> list[tuple[str, str]] | None:
        whole = self._conn.execute(
            "SELECT 1 FROM file f JOIN file_stamp s ON s.path = f.path "
            "WHERE f.path = ? AND abs(s.mtime - f.mtime) < 0.01",
            [file_path],
        ).fetchone()
        if whole is None:
            return None
        rows = self._conn.execute(
            "SELECT e.from_id, e.to_id FROM edge_calls e "
            "JOIN function t ON t.id = e.to_id "
            "JOIN function s ON s.id = e.from_id "
            "WHERE t.file_path = ? AND s.file_path <> ?",
            [file_path, file_path],
        ).fetchall()
        return [(r[0], r[1]) for r in rows]

    def function_names_in(self, file_path: str) -> list[str]:
        rows = self._conn.execute(
            "SELECT DISTINCT name FROM function WHERE file_path = ?", [file_path]
        ).fetchall()
        return [r[0] for r in rows]

    def calls_by_name(
        self, names: list[str], exclude_file: str
    ) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for chunk in _chunks(sorted(set(names)), 250):
            ph = ", ".join("?" for _ in chunk)
            rows = self._conn.execute(
                "SELECT e.from_id, e.to_id FROM edge_calls e "
                "WHERE e.from_id IN (SELECT from_id FROM call_site "
                f"  WHERE to_id = '' AND file_path <> ? AND name IN ({ph})) "
                f"AND e.to_id IN (SELECT id FROM function WHERE name IN ({ph}))",
                [exclude_file, *chunk, *chunk],
            ).fetchall()
            out.extend(tuple(r) for r in rows)
        return out

    def delete_calls(self, pairs: list[tuple[str, str]]) -> None:
        for chunk in _chunks(sorted(set(pairs)), 200):
            cond = " OR ".join("(from_id = ? AND to_id = ?)" for _ in chunk)
            self._conn.execute(
                f"DELETE FROM edge_calls WHERE {cond}", [v for p in chunk for v in p]
            )

    def name_refs_from(self, kind: str, paths: list[str]) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for chunk in _chunks(sorted(set(paths))):
            ph = ", ".join("?" for _ in chunk)
            rows = self._conn.execute(
                "SELECT DISTINCT file_path, name FROM name_ref "
                f"WHERE kind = ? AND file_path IN ({ph})",
                [kind, *chunk],
            ).fetchall()
            out.extend(tuple(r) for r in rows)
        return out

    def find_node_keys(
        self, label: str, where_field: str, where_value: Any
    ) -> list[Any]:
        from cgh.core.graph_model import NODES

        if label not in NODES:
            raise ValueError(f"Unknown node label: {label!r}")
        spec = NODES[label]
        rows = self._conn.execute(
            f"SELECT {spec.key_field} FROM {spec.table} WHERE {where_field} = ?",
            [where_value],
        ).fetchall()
        return [r[0] for r in rows]

    def query_node_field(
        self, label: str, key_field: str, key_value: Any, return_field: str
    ) -> Any | None:
        from cgh.core.graph_model import NODES

        if label not in NODES:
            raise ValueError(f"Unknown node label: {label!r}")
        spec = NODES[label]
        row = self._conn.execute(
            f"SELECT {return_field} FROM {spec.table} WHERE {key_field} = ?",
            [key_value],
        ).fetchone()
        return None if row is None else row[0]

    def list_node_fields(self, label: str, return_fields: list[str]) -> list[list[Any]]:
        from cgh.core.graph_model import NODES

        if label not in NODES:
            raise ValueError(f"Unknown node label: {label!r}")
        spec = NODES[label]
        cols = ", ".join(_ident(f) for f in return_fields)
        rows = self._conn.execute(f"SELECT {cols} FROM {spec.table}").fetchall()
        return [list(r) for r in rows]

    def delete_file_completely(self, file_path: str) -> None:
        self.purge_file_data(file_path)
        self._conn.execute("DELETE FROM edge_imports WHERE to_path = ?", [file_path])
        # Markdown links that pointed at this file: purge only drops a doc's own
        # outbound links. The stored link references relink them if it returns.
        self._conn.execute(
            "DELETE FROM edge_md_links_to WHERE to_path = ?", [file_path]
        )
        self._conn.execute("DELETE FROM file WHERE path = ?", [file_path])

    def find_nodes(
        self,
        label: str,
        where: dict[str, Any] | None = None,
        contains: dict[str, Any] | None = None,
        return_fields: list[str] | None = None,
        order_by: list[str] | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        from cgh.core.graph_model import NODES

        if label not in NODES:
            raise ValueError(f"Unknown node label: {label!r}")
        spec = NODES[label]

        params: list[Any] = []
        clauses: list[str] = []
        if where:
            for field, value in where.items():
                clauses.append(f"{_ident(field)} = ?")
                params.append(value)
        if contains:
            sub_clauses = []
            for field, value in contains.items():
                sub_clauses.append(f"{_ident(field)} LIKE ?")
                params.append(f"%{value}%")
            if sub_clauses:
                clauses.append("(" + " OR ".join(sub_clauses) + ")")

        select_clause = (
            ", ".join(_ident(f) for f in return_fields)
            if return_fields and return_fields != ["*"]
            else "*"
        )
        where_clause = "WHERE " + " AND ".join(clauses) if clauses else ""
        order_clause = (
            "ORDER BY " + ", ".join(_ident(f) for f in order_by) if order_by else ""
        )
        limit_clause = f"LIMIT {int(limit)}" if limit else ""
        sql = (
            f"SELECT {select_clause} FROM {spec.table} "
            f"{where_clause} {order_clause} {limit_clause}"
        )
        cursor = self._conn.execute(sql, params)
        cols = [d[0] for d in (cursor.description or [])]
        return [dict(zip(cols, row, strict=False)) for row in cursor.fetchall()]

    def count_nodes(self, label: str, where: dict[str, Any] | None = None) -> int:
        from cgh.core.graph_model import NODES

        if label not in NODES:
            raise ValueError(f"Unknown node label: {label!r}")
        spec = NODES[label]
        params: list[Any] = []
        clauses: list[str] = []
        if where:
            for field, value in where.items():
                clauses.append(f"{_ident(field)} = ?")
                params.append(value)
        where_clause = "WHERE " + " AND ".join(clauses) if clauses else ""
        row = self._conn.execute(
            f"SELECT count(*) FROM {spec.table} {where_clause}", params
        ).fetchone()
        return int(row[0]) if row else 0

    def count_edges(self, edge_type: str) -> int:
        from cgh.core.graph_model import EDGES

        if edge_type not in EDGES:
            raise ValueError(f"Unknown edge type: {edge_type!r}")
        spec = EDGES[edge_type]
        row = self._conn.execute(f"SELECT count(*) FROM {spec.table}").fetchone()
        return int(row[0]) if row else 0

    def find_nodes_without_incoming(
        self,
        label: str,
        edge_type: str,
        contains: dict[str, Any] | None = None,
        exclude_name_prefix: str | None = None,
        return_fields: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        from cgh.core.graph_model import EDGES, NODES

        if label not in NODES:
            raise ValueError(f"Unknown node label: {label!r}")
        if edge_type not in EDGES:
            raise ValueError(f"Unknown edge type: {edge_type!r}")
        spec = NODES[label]
        edge = EDGES[edge_type]

        if not return_fields:
            return_fields = [
                spec.key_field,
                "name",
                "file_path",
                "start_line",
                "end_line",
            ]

        params: list[Any] = []
        clauses: list[str] = [
            f"NOT EXISTS (SELECT 1 FROM {edge.table} e "
            f"WHERE e.{edge.dst_column} = n.{spec.key_field})"
        ]
        if exclude_name_prefix:
            clauses.append("substr(n.name, 1, ?) <> ?")
            params.append(len(exclude_name_prefix))
            params.append(exclude_name_prefix)
        if contains:
            for field, value in contains.items():
                clauses.append(f"n.{_ident(field)} LIKE ?")
                params.append(f"%{value}%")

        select_clause = ", ".join(f"n.{_ident(f)}" for f in return_fields)
        sql = (
            f"SELECT {select_clause} FROM {spec.table} n WHERE {' AND '.join(clauses)}"
        )
        cursor = self._conn.execute(sql, params)
        cols = [d[0] for d in (cursor.description or [])]
        return [dict(zip(cols, row, strict=False)) for row in cursor.fetchall()]

    def find_neighbors(
        self,
        edge_type: str,
        src_key: Any | None = None,
        dst_key: Any | None = None,
        src_where: dict[str, Any] | None = None,
        dst_where: dict[str, Any] | None = None,
        return_src: list[str] | None = None,
        return_dst: list[str] | None = None,
        return_edge: list[str] | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        from cgh.core.graph_model import EDGES, NODES

        if edge_type not in EDGES:
            raise ValueError(f"Unknown edge type: {edge_type!r}")
        edge = EDGES[edge_type]
        src = NODES[edge.src_label]
        dst = NODES[edge.dst_label]

        select_parts: list[str] = []
        for f in return_src or []:
            select_parts.append(f"a.{_ident(f)} AS src_{f}")
        for f in return_dst or []:
            select_parts.append(f"b.{_ident(f)} AS dst_{f}")
        for f in return_edge or []:
            select_parts.append(f"e.{_ident(f)} AS edge_{f}")
        if not select_parts:
            select_parts = [f"b.{dst.key_field} AS dst_{dst.key_field}"]

        params: list[Any] = []
        clauses: list[str] = [
            f"e.{edge.src_column} = a.{src.key_field}",
            f"e.{edge.dst_column} = b.{dst.key_field}",
        ]
        if src_key is not None:
            clauses.append(f"a.{src.key_field} = ?")
            params.append(src_key)
        if dst_key is not None:
            clauses.append(f"b.{dst.key_field} = ?")
            params.append(dst_key)
        if src_where:
            for field, value in src_where.items():
                clauses.append(f"a.{_ident(field)} = ?")
                params.append(value)
        if dst_where:
            for field, value in dst_where.items():
                clauses.append(f"b.{_ident(field)} = ?")
                params.append(value)

        select_clause = ", ".join(select_parts)
        where_clause = "WHERE " + " AND ".join(clauses)
        limit_clause = f"LIMIT {int(limit)}" if limit else ""
        sql = (
            f"SELECT {select_clause} FROM {edge.table} e, "
            f"{src.table} a, {dst.table} b {where_clause} {limit_clause}"
        )
        cursor = self._conn.execute(sql, params)
        cols = [d[0] for d in (cursor.description or [])]
        return [dict(zip(cols, row, strict=False)) for row in cursor.fetchall()]

    def reach_via_edge(
        self,
        edge_type: str,
        start_key: Any,
        max_depth: int = 1,
        return_fields: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        from cgh.core.graph_model import EDGES, NODES

        if edge_type not in EDGES:
            raise ValueError(f"Unknown edge type: {edge_type!r}")
        edge = EDGES[edge_type]
        dst = NODES[edge.dst_label]
        return_fields = return_fields or [dst.key_field]
        return_clause = ", ".join(f"dst_node.{f}" for f in return_fields)

        sql = f"""
        WITH RECURSIVE reach(key, depth) AS (
            SELECT {edge.dst_column}, 1 FROM {edge.table}
            WHERE {edge.src_column} = ?
            UNION ALL
            SELECT e.{edge.dst_column}, r.depth + 1
            FROM {edge.table} e
            JOIN reach r ON e.{edge.src_column} = r.key
            WHERE r.depth < ?
        )
        SELECT DISTINCT {return_clause}
        FROM reach
        JOIN {dst.table} dst_node ON dst_node.{dst.key_field} = reach.key
        """
        cursor = self._conn.execute(sql, [start_key, int(max_depth)])
        cols = [d[0] for d in (cursor.description or [])]
        return [dict(zip(cols, row, strict=False)) for row in cursor.fetchall()]

    @property
    def raw(self) -> sqlite3.Connection:
        return self._conn

    # --- First build ----------------------------------------------------

    def _tables(self) -> list[str]:
        rows = self._conn.execute(
            "SELECT name FROM main.sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY rowid"
        )
        return [name for (name,) in rows.fetchall()]

    def is_empty(self) -> bool:
        """True when no table holds a row."""
        return not any(
            self._conn.execute(f"SELECT 1 FROM {_ident(table)} LIMIT 1").fetchone()
            for table in self._tables()
        )

    def load_from(self, source: sqlite3.Connection) -> None:
        """Put every table of another graph in the place of those of this one, in
        one transaction: all of it lands, or none."""
        source.commit()
        with tempfile.TemporaryDirectory(prefix="cgh-graph-") as folder:
            copy = str(Path(folder) / "graph.db")
            source.execute("VACUUM INTO ?", [copy])
            self._conn.commit()
            self._conn.execute("ATTACH ? AS built", [copy])
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                for name in _INDEX_NAMES:
                    self._conn.execute(f"DROP INDEX IF EXISTS main.{_ident(name)}")
                for table in map(_ident, self._tables()):
                    names = ", ".join(self._columns(table))
                    self._conn.execute(f"DELETE FROM main.{table}")
                    self._conn.execute(
                        f"INSERT INTO main.{table} ({names}) "
                        f"SELECT {names} FROM built.{table} ORDER BY rowid"
                    )
                for ddl in _INDEXES:
                    self._conn.execute(ddl)
                self._conn.commit()
            finally:
                self._conn.rollback()
                self._conn.execute("DETACH built")

    def _columns(self, table: str) -> list[str]:
        rows = self._conn.execute(f"PRAGMA main.table_info({table})")
        return [row[1] for row in rows]

    # --- First index on several cores (cgh/index_workers.py) ----------------

    def copy_to(self, path: str) -> None:
        """Write the whole graph to a new file."""
        self._conn.commit()
        self._conn.execute("VACUUM INTO ?", [path])

    @contextmanager
    def filled_from_shards(self) -> Iterator[None]:
        """Around the add_shard calls that fill this empty graph. What the files
        of one shard refer to in another is linked at the end, also after an
        error: the shards added stay."""
        # Much cheaper to build once than to keep up to date.
        for name in _INDEX_NAMES:
            self._conn.execute(f"DROP INDEX IF EXISTS {_ident(name)}")
        try:
            yield
        finally:
            for ddl in _INDEXES:
                self._conn.execute(ddl)
            self._link_shards()
            self._conn.commit()

    def add_shard(self, path: str) -> None:
        """Add the rows of a graph that holds other files of the same repo."""
        self._conn.commit()
        self._conn.execute("ATTACH ? AS shard", [path])
        try:
            for table in self._tables():
                cols = self._columns(table)
                names = ", ".join(cols)
                # A File node without an mtime is only the target of an import:
                # the shard that indexed the file has the rest.
                conflict = (
                    "ON CONFLICT (path) DO UPDATE SET "
                    + ", ".join(f"{c} = excluded.{c}" for c in cols[1:])
                    + " WHERE excluded.mtime IS NOT NULL"
                    if table == "file"
                    else "ON CONFLICT DO NOTHING"
                )
                self._conn.execute(
                    f"INSERT INTO main.{table} ({names}) SELECT {names} "
                    f"FROM shard.{table} WHERE true ORDER BY rowid {conflict}"
                )
            self._conn.commit()
        finally:
            self._conn.rollback()
            self._conn.execute("DETACH shard")

    def _link_shards(self) -> None:
        """Link every name reference of the graph to what it names, by the rules
        of indexer._resolve_inbound_refs."""
        for edge, source in (
            ("edge_inherits", "class t ON t.name = r.name WHERE r.kind = 'inherits'"),
            (
                "edge_implemented_by",
                "function t ON t.name = r.name AND t.file_path = r.extra "
                "WHERE r.kind = 'handler'",
            ),
        ):
            self._conn.execute(
                f"INSERT OR IGNORE INTO {edge} (from_id, to_id) "
                f"SELECT r.from_id, t.id FROM name_ref r JOIN {source}"
            )
        for edge, column, source in (
            ("edge_md_refs_symbol", "context", "function t ON t.name = r.name"),
            ("edge_md_refs_class", "context", "class t ON t.name = r.name"),
        ):
            self._conn.execute(
                f"INSERT OR IGNORE INTO {edge} (from_id, to_id, {column}) "
                f"SELECT r.from_id, t.id, r.extra FROM name_ref r JOIN {source} "
                "WHERE r.kind = 'md_ref'"
            )
        self._conn.execute(
            "INSERT OR IGNORE INTO edge_md_links_to (from_id, to_path, label) "
            "SELECT r.from_id, f.path, r.extra FROM name_ref r "
            "JOIN file f ON f.path = r.name WHERE r.kind = 'md_link'"
        )
        packages = self._conn.execute(
            "SELECT r.from_id, p.id, r.extra FROM name_ref r "
            "JOIN package p ON p.pkg_key = r.name "
            "WHERE r.kind = 'pkg_dep' AND p.id <> r.from_id"
        ).fetchall()
        self.ensure_edges(
            "DEPENDS_ON",
            [
                (source, target, *extra.split("\t", 2)[::2])
                for source, target, extra in packages
            ],
        )


__all__ = ["SQLiteGraphDB", "SQLiteQueryResult"]
