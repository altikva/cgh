# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-09-27
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Seeding one checkout's store from another: the prefix rewrite that
#              moves stored paths and the symbol and edge ids embedding them to
#              the new root, on both graph backends, plus what must survive it
#              untouched (blob shas, line numbers, unresolved external targets)
#              and what must not travel at all (the per-checkout auth key).

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from cgh.state.relocate import RelocateError, relocate_store


def _sqlite_source(src: Path) -> None:
    """A minimal sqlite-backend store holding source-root-absolute values."""
    cg = src / ".cgh"
    cg.mkdir(parents=True)
    con = sqlite3.connect(str(cg / "graph.sqlite"))
    con.execute("CREATE TABLE file (path TEXT PRIMARY KEY, git_blob_sha TEXT)")
    con.execute("CREATE TABLE calls (from_path TEXT, to_id TEXT)")
    con.execute("INSERT INTO file VALUES (?, ?)", (f"{src}/pkg/mod.py", "ab" * 20))
    con.execute(
        "INSERT INTO calls VALUES (?, ?)",
        (f"{src}/pkg/mod.py", f"{src}/pkg/mod.py::fn"),
    )
    # An unresolved external target carries no root prefix and must stay as is.
    con.execute(
        "INSERT INTO calls VALUES (?, ?)", (f"{src}/pkg/mod.py", "os.path::join")
    )
    con.commit()
    con.close()
    (cg / "auth.key").write_text("per-checkout secret")
    (cg / "scan_meta.json").write_text(
        json.dumps({"root": str(src), "git_head": "abc123", "git_branch": "develop"})
    )


def _roots(tmp_path: Path) -> tuple[Path, Path]:
    # The indexer stores resolved absolute paths, so a fixture must resolve too:
    # on macOS /var is a symlink to /private/var and the prefixes would not match.
    base = tmp_path.resolve()
    src, dst = base / "main", base / "wt"
    (dst / ".cgh").mkdir(parents=True)
    return src, dst


def test_relocate_rewrites_paths_and_embedded_ids(tmp_path):
    src, dst = _roots(tmp_path)
    _sqlite_source(src)

    result = relocate_store(src, dst)

    assert result["backend"] == "sqlite"
    con = sqlite3.connect(str(dst / ".cgh" / "graph.sqlite"))
    paths = [r[0] for r in con.execute("SELECT path FROM file")]
    calls = con.execute("SELECT from_path, to_id FROM calls").fetchall()
    con.close()

    assert paths == [f"{dst}/pkg/mod.py"]
    # Only the leading root moves: the "::fn" the id embeds is still there.
    assert (f"{dst}/pkg/mod.py", f"{dst}/pkg/mod.py::fn") in calls
    assert not any(str(src) in str(row) for row in calls)


def test_relocate_preserves_blob_shas(tmp_path):
    # Blob shas are content hashes, independent of the root. Keeping them is what
    # lets the follow-up incremental pass recognise unchanged files and skip them.
    src, dst = _roots(tmp_path)
    _sqlite_source(src)

    relocate_store(src, dst)

    con = sqlite3.connect(str(dst / ".cgh" / "graph.sqlite"))
    shas = [r[0] for r in con.execute("SELECT git_blob_sha FROM file")]
    con.close()
    assert shas == ["ab" * 20]


def test_relocate_leaves_unresolved_targets_alone(tmp_path):
    src, dst = _roots(tmp_path)
    _sqlite_source(src)

    relocate_store(src, dst)

    con = sqlite3.connect(str(dst / ".cgh" / "graph.sqlite"))
    calls = con.execute("SELECT from_path, to_id FROM calls").fetchall()
    con.close()
    assert (f"{dst}/pkg/mod.py", "os.path::join") in calls


def test_relocate_stamps_scan_meta_root(tmp_path):
    # incremental_reindex rebuilds from scratch when the recorded root differs
    # from the live one, so the target root must be stamped for the copied paths
    # to be trusted; the source's git head rides along until the next pass.
    src, dst = _roots(tmp_path)
    _sqlite_source(src)

    relocate_store(src, dst)

    meta = json.loads((dst / ".cgh" / "scan_meta.json").read_text())
    assert meta["root"] == str(dst.resolve())
    assert meta["git_head"] == "abc123"


def test_relocate_does_not_copy_the_auth_key(tmp_path):
    # Each checkout mints its own; a shared key would let one speak for the other.
    src, dst = _roots(tmp_path)
    _sqlite_source(src)

    relocate_store(src, dst)

    assert not (dst / ".cgh" / "auth.key").exists()


def test_relocate_without_a_graph_raises(tmp_path):
    src, dst = _roots(tmp_path)
    (src / ".cgh").mkdir(parents=True)

    with pytest.raises(RelocateError):
        relocate_store(src, dst)


def _duckdb_source(src):
    """A source store in the real DuckDB schema, holding source-root paths in
    key columns (node ids, edge keys) as an index does."""
    duckdb = pytest.importorskip("duckdb")
    from cgh.core.schema_duckdb import init_schema

    (src / ".cgh").mkdir(parents=True)
    con = duckdb.connect(str(src / ".cgh" / "graph.duckdb"))
    init_schema(con)
    con.execute(
        "INSERT INTO file (path, git_blob_sha) VALUES (?, ?)",
        [f"{src}/pkg/mod.py", "cd" * 20],
    )
    con.execute(
        "INSERT INTO function (id, name, file_path, start_line) VALUES (?, ?, ?, ?)",
        [f"{src}/pkg/mod.py::fn", "fn", f"{src}/pkg/mod.py", 12],
    )
    for to_id in (f"{src}/pkg/other.py::helper", "json::loads"):
        con.execute(
            "INSERT INTO edge_calls (from_id, to_id) VALUES (?, ?)",
            [f"{src}/pkg/mod.py::fn", to_id],
        )
    return con


def test_relocate_rewrites_the_duckdb_backend(tmp_path):
    # The pip default, and a different path from sqlite's: the target graph is
    # built fresh and filled, not copied and updated.
    duckdb = pytest.importorskip("duckdb")
    src, dst = _roots(tmp_path)
    _duckdb_source(src).close()

    result = relocate_store(src, dst)
    assert result["backend"] == "duckdb" and result["left_out"] == []

    con = duckdb.connect(str(dst / ".cgh" / "graph.duckdb"))
    fns = con.execute("SELECT id, file_path, start_line FROM function").fetchall()
    calls = con.execute("SELECT from_id, to_id FROM edge_calls").fetchall()
    shas = [r[0] for r in con.execute("SELECT git_blob_sha FROM file").fetchall()]
    con.close()

    # Both the id and the path move; the line number is not a path and is intact.
    assert fns == [(f"{dst}/pkg/mod.py::fn", f"{dst}/pkg/mod.py", 12)]
    assert (f"{dst}/pkg/mod.py::fn", f"{dst}/pkg/other.py::helper") in calls
    assert (f"{dst}/pkg/mod.py::fn", "json::loads") in calls
    assert shas == ["cd" * 20]


def test_relocated_keys_stay_unique_and_indexed(tmp_path):
    # The rebuilt primary keys must hold: a point lookup on the new id finds
    # the row, and inserting the same id again is refused.
    duckdb = pytest.importorskip("duckdb")
    src, dst = _roots(tmp_path)
    _duckdb_source(src).close()

    relocate_store(src, dst)

    con = duckdb.connect(str(dst / ".cgh" / "graph.duckdb"))
    new_id = f"{dst}/pkg/mod.py::fn"
    assert (
        con.execute("SELECT count(*) FROM function WHERE id = ?", [new_id]).fetchone()[
            0
        ]
        == 1
    )
    with pytest.raises(duckdb.ConstraintException):
        con.execute("INSERT INTO function (id, name) VALUES (?, 'dup')", [new_id])
    con.close()


def test_relocate_reports_what_the_current_schema_does_not_know(tmp_path):
    # A store written by a newer cgh can carry a table or column this version
    # has no place for; it is left out and named, never dropped silently.
    src, dst = _roots(tmp_path)
    con = _duckdb_source(src)
    con.execute("CREATE TABLE from_the_future (x TEXT)")
    con.execute("ALTER TABLE file ADD COLUMN newer_col TEXT")
    con.close()

    result = relocate_store(src, dst)

    assert set(result["left_out"]) == {"from_the_future", "file.newer_col"}


def test_relocate_never_updates_the_duckdb_graph(tmp_path, monkeypatch):
    # DuckDB runs an UPDATE of a key column as an index delete plus insert, and
    # on some real stores that delete loses keys and invalidates the database
    # ("Failed to delete all rows from index"). It could not be reproduced on
    # synthetic data, so this pins the approach that avoids it: relocation
    # inserts every row once and never issues an UPDATE on the graph.
    duckdb = pytest.importorskip("duckdb")
    src, dst = _roots(tmp_path)
    _duckdb_source(src).close()

    statements: list[str] = []
    real_connect = duckdb.connect

    class _Spy:
        def __init__(self, con):
            self._con = con

        def execute(self, sql, *args, **kwargs):
            statements.append(sql)
            return self._con.execute(sql, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._con, name)

    monkeypatch.setattr(duckdb, "connect", lambda *a, **k: _Spy(real_connect(*a, **k)))
    relocate_store(src, dst)

    assert statements, "the spy saw no DuckDB statements"
    assert not [s for s in statements if s.lstrip().upper().startswith("UPDATE")]


def _wal_fts(path: Path, rows: int) -> sqlite3.Connection:
    """An fts.db in WAL mode whose committed rows stay in the -wal file: the
    connection is left open with autocheckpoint off, as a live reader would."""
    con = sqlite3.connect(str(path))
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA wal_autocheckpoint=0")
    con.execute("CREATE TABLE symbols (sym_id TEXT, file_path TEXT)")
    con.executemany(
        "INSERT INTO symbols VALUES (?, ?)",
        [
            (f"{path.parent.parent}/m{i}.py::f", f"{path.parent.parent}/m{i}.py")
            for i in range(rows)
        ],
    )
    con.commit()
    return con


def test_relocate_carries_fts_rows_still_in_the_wal(tmp_path):
    # A byte copy of fts.db alone drops every page still in fts.db-wal and leaves
    # a torn file ("database disk image is malformed" at the next init step).
    src, dst = _roots(tmp_path)
    _sqlite_source(src)
    live = _wal_fts(src / ".cgh" / "fts.db", 500)
    try:
        assert (src / ".cgh" / "fts.db-wal").stat().st_size > 0
        relocate_store(src, dst)
    finally:
        live.close()

    con = sqlite3.connect(str(dst / ".cgh" / "fts.db"))
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    paths = [r[0] for r in con.execute("SELECT DISTINCT file_path FROM symbols")]
    con.close()
    assert len(paths) == 500
    assert all(p.startswith(f"{dst}/") for p in paths)


def test_relocate_drops_a_stale_target_wal(tmp_path):
    # A WAL left by the target's previous store would be replayed over the copy.
    src, dst = _roots(tmp_path)
    _sqlite_source(src)
    _wal_fts(src / ".cgh" / "fts.db", 10).close()
    stale = _wal_fts(dst / ".cgh" / "fts.db", 300)
    try:
        leftover = (dst / ".cgh" / "fts.db-wal").read_bytes()
    finally:
        stale.close()
    (dst / ".cgh" / "fts.db-wal").write_bytes(leftover)

    relocate_store(src, dst)

    con = sqlite3.connect(str(dst / ".cgh" / "fts.db"))
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert con.execute("SELECT count(*) FROM symbols").fetchone()[0] == 10
    con.close()


def test_relocate_over_a_target_graph_this_process_holds_open(tmp_path):
    # init probes the existing store with a cached read-only connection before
    # seeding. Re-running --from on an initialised checkout then tripped DuckDB's
    # "same database file with a different configuration" on the rewrite.
    duckdb = pytest.importorskip("duckdb")
    from cgh.core.db import get_readonly_connection, reset_connection

    src, dst = _roots(tmp_path)
    (src / ".cgh").mkdir(parents=True)
    for root in (src, dst):
        con = duckdb.connect(str(root / ".cgh" / "graph.duckdb"))
        con.execute("CREATE TABLE file (path VARCHAR, git_blob_sha VARCHAR)")
        con.execute("INSERT INTO file VALUES (?, ?)", [f"{root}/a.py", "ef" * 20])
        con.commit()
        con.close()

    try:
        assert get_readonly_connection(dst) is not None
        relocate_store(src, dst)
    finally:
        reset_connection(dst)

    con = duckdb.connect(str(dst / ".cgh" / "graph.duckdb"))
    assert con.execute("SELECT path FROM file").fetchall() == [(f"{dst}/a.py",)]
    con.close()


# --- federation links do not travel with the seed ----------------------------

_SEEDED_CONFIG = """\
[cgh]
# how far the watcher looks
include_dirs = ["docs"]
subrepos = [
    "/abs/shop-frontend",
    "./nested-child",
]
extra_dirs = ["../terraform-modules"]

[mcp]
port = 0

[plugin.codegen]
command = "claude -p --model haiku"
allow_pii = true
"""


def _seed_with_config(tmp_path, config_text):
    src, dst = _roots(tmp_path)
    _sqlite_source(src)
    (src / ".cgh" / "config.toml").write_text(config_text)
    return src, dst, relocate_store(src, dst)


def test_relocate_drops_subrepos_and_reports_them(tmp_path):
    import tomllib

    _, dst, result = _seed_with_config(tmp_path, _SEEDED_CONFIG)

    assert result["dropped_subrepos"] == ["/abs/shop-frontend", "./nested-child"]
    cfg = tomllib.loads((dst / ".cgh" / "config.toml").read_text())
    assert "subrepos" not in cfg["cgh"]


def test_relocate_keeps_the_rest_of_the_config_verbatim(tmp_path):
    # A re-emit of the parsed TOML would lose the comment and flatten the
    # nested plugin table that the sprint tooling writes; the cut must not.
    _, dst, _ = _seed_with_config(tmp_path, _SEEDED_CONFIG)

    text = (dst / ".cgh" / "config.toml").read_text()
    assert "# how far the watcher looks" in text
    assert (
        '[plugin.codegen]\ncommand = "claude -p --model haiku"\nallow_pii = true'
        in text
    )
    assert 'include_dirs = ["docs"]' in text
    assert 'extra_dirs = ["../terraform-modules"]' in text


def test_relocate_only_touches_subrepos_under_cgh(tmp_path):
    # A key named subrepos in another table is not federation.
    config = '[cgh]\nsubrepos = ["/x"]\n\n[plugin.other]\nsubrepos = ["kept"]\n'
    _, dst, result = _seed_with_config(tmp_path, config)

    assert result["dropped_subrepos"] == ["/x"]
    assert (
        '[plugin.other]\nsubrepos = ["kept"]'
        in (dst / ".cgh" / "config.toml").read_text()
    )


def test_relocate_without_subrepos_reports_nothing(tmp_path):
    config = '[cgh]\ninclude_dirs = ["docs"]\n'
    _, dst, result = _seed_with_config(tmp_path, config)

    assert result["dropped_subrepos"] == []
    assert (dst / ".cgh" / "config.toml").read_text() == config


def test_seeded_checkout_resolves_no_children(tmp_path):
    from cgh.analysis.federation import resolve_children

    child = tmp_path.resolve() / "front"
    (child / ".cgh").mkdir(parents=True)
    _, dst, _ = _seed_with_config(
        tmp_path, f'[cgh]\nsubrepos = ["{child.as_posix()}"]\n'
    )

    assert resolve_children(dst) == []


def test_relocate_keeps_the_target_plugins_table(tmp_path):
    # A per-ticket worktree that disabled summarize must not get it back from
    # the source config: the follow-up index would call it for every file.
    import tomllib

    src, dst = _roots(tmp_path)
    _sqlite_source(src)
    (src / ".cgh" / "config.toml").write_text(
        '[cgh]\ninclude_dirs = ["docs"]\n\n[plugins]\nenabled = ["summarize"]\n'
        '\n[plugin.codegen]\ncommand = "claude -p"\n'
    )
    (dst / ".cgh" / "config.toml").write_text('[plugins]\ndisabled = ["summarize"]\n')
    relocate_store(src, dst)

    cfg = tomllib.loads((dst / ".cgh" / "config.toml").read_text())
    assert cfg["plugins"] == {"disabled": ["summarize"]}
    assert cfg["cgh"]["include_dirs"] == ["docs"]
    assert cfg["plugin"]["codegen"]["command"] == "claude -p"


@pytest.mark.parametrize("backend", ["duckdb", "sqlite"])
def test_init_from_brings_calls_notes_memory_plans_pages_and_settings(
    tmp_path, monkeypatch, backend
):
    # What `cgh index --from` leaves behind, `cgh init --from` goes on copying.
    from cgh.analysis.fetch_index import _fetched_table
    from cgh.cli.commands_init import _seed_from_checkout
    from cgh.core.fts import get_fts_conn
    from cgh.state import call_log

    monkeypatch.setenv("CGH_DB", backend)
    src, dst = _roots(tmp_path)
    if backend == "duckdb":
        _duckdb_source(src).close()
    else:
        _sqlite_source(src)
    call_log.reset_for_tests()
    call_log.log_call("t", {"q": "a call"}, 1.0, 1, repo_root=src)
    call_log.knowledge_record("a note", "body", repo_root=src)
    call_log.reset_for_tests()
    con = get_fts_conn(src)
    _fetched_table(con)
    con.execute("INSERT INTO memory_entries(path, title) VALUES ('/m', 'a memory')")
    con.execute("INSERT INTO plan_entries(path, title) VALUES ('/p', 'a plan')")
    con.execute("INSERT INTO fetched_chunks VALUES ('u', 't', 0, 'a page', 1.0)")
    con.commit()
    con.close()
    (src / ".cgh" / "config.toml").write_text("# mine\n[cgh]\n")

    assert _seed_from_checkout(dst, src) is True

    con = get_fts_conn(dst)
    assert con.execute("SELECT title FROM memory_entries").fetchall() == [("a memory",)]
    assert con.execute("SELECT title FROM plan_entries").fetchall() == [("a plan",)]
    assert con.execute("SELECT text FROM fetched_chunks").fetchall() == [("a page",)]
    con.close()
    notes = [n["title"] for n in call_log.knowledge_list(repo_root=dst)]
    calls = str(call_log.get_logs(repo_root=dst))
    call_log.reset_for_tests()
    assert notes == ["a note"]
    assert "a call" in calls
    assert (dst / ".cgh" / "config.toml").read_text() == "# mine\n[cgh]\n"


def test_relocate_takes_the_source_plugins_when_the_target_has_none(tmp_path):
    import tomllib

    config = '[cgh]\ninclude_dirs = ["docs"]\n\n[plugins]\ndisabled = ["pii"]\n'
    _, dst, _ = _seed_with_config(tmp_path, config)
    cfg = tomllib.loads((dst / ".cgh" / "config.toml").read_text())
    assert cfg["plugins"] == {"disabled": ["pii"]}


@pytest.mark.parametrize("backend", ["duckdb", "sqlite"])
def test_relocate_moves_the_root_itself_and_not_its_neighbour(
    tmp_path, monkeypatch, backend
):
    # A Terraform file at the root is stored with the root as its directory, and
    # referenced as `<root>::var.region`: neither has a separator after it.
    from cgh.core.db import get_connection, reset_connection

    monkeypatch.setenv("CGH_DB", backend)
    src, dst = _roots(tmp_path)
    (src / ".cgh").mkdir(parents=True)
    kept = [f"{src}2", f"{src}2/x.tf", f"{src}2::var.a", f"see {src}", "::var.a"]
    moved = {f"{src}{end}": f"{dst}{end}" for end in ("", "/x.tf", "::var.a")}
    db = get_connection(src).raw
    for value in (*kept, *moved):
        db.execute("INSERT INTO name_ref (kind, name) VALUES ('tf_ref', ?)", [value])
    db.commit()
    reset_connection(src)

    relocate_store(src, dst)

    rows = get_connection(dst).raw.execute("SELECT name FROM name_ref").fetchall()
    reset_connection(dst)
    assert {name for (name,) in rows} == {*kept, *moved.values()}
