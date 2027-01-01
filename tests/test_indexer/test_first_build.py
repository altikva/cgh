# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-29
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __contributors__ = ["jndjama (Joy Ndjama)"]
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# __maintainer__ = "jndjama (Joy Ndjama)"
# __email__ = "joy.ndjama@altikva.com"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: The first index of a DuckDB graph is built on a private SQLite
#              graph and copied over (core/db.py first_build).

import logging
import threading
from contextlib import nullcontext

import pytest

pytest.importorskip("duckdb")

from cgh import indexer
from cgh.core import db
from cgh.core.db_duckdb import DuckDBGraphDB
from cgh.core.db_sqlite import SQLiteGraphDB


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("CGH_DB", "duckdb")
    (tmp_path / ".cgh").mkdir()
    (tmp_path / "lib.py").write_text(
        'class Base:\n    """Doc."""\n\n    def run(self):\n        return 1\n\n\n'
        "def helper():\n    # WHY: a rationale comment\n    return Base().run()\n"
    )
    (tmp_path / "api.py").write_text(
        "from fastapi import APIRouter\n\nfrom lib import Base, helper\n\n"
        "router = APIRouter()\n\n\nclass Child(Base):\n    pass\n\n\n"
        '@router.get("/items")\ndef items():\n    return helper()\n'
    )
    (tmp_path / "README.md").write_text(
        "# Title\n\nSee [lib](lib.py) and `helper`.\n\n## Part\n\ntext\n"
    )
    (tmp_path / "main.tf").write_text(
        'variable "region" {\n  default = "eu"\n}\n\n'
        'resource "google_x" "y" {\n  location = var.region\n}\n'
    )
    yield tmp_path
    db.reset_connection(tmp_path)


def _dump(root) -> dict[str, list[str]]:
    """Every row but the files that types came from: file by file, those of a
    call to a name no file defines are noted too."""
    conn = db.get_connection(root)
    assert isinstance(conn, DuckDBGraphDB)
    return {
        table: sorted(
            repr(row)
            for row in conn.raw.execute(f"SELECT * FROM {table}").fetchall()
            if indexer.TYPES_FROM not in row
        )
        for table in conn._tables()
    }


def _wipe(root) -> None:
    db.reset_connection(root)
    for path in (root / ".cgh").glob("graph.*"):
        path.unlink()


def test_first_build_gives_the_same_graph_as_direct_writes(repo, monkeypatch):
    indexer.index_repo(repo)
    built = _dump(repo)
    _wipe(repo)
    monkeypatch.setattr(db, "first_build", lambda *_: nullcontext(False))
    indexer.index_repo(repo)
    assert built == _dump(repo)
    for table in ("function", "class", "endpoint", "md_section", "tf_resource",
                  "edge_calls", "edge_inherits", "call_site", "rationale"):  # fmt: skip
        assert built[table], table


@pytest.mark.parametrize("per_round", [1, 2000])
def test_calls_linked_at_the_end_are_those_linked_file_by_file(
    repo, monkeypatch, per_round
):
    """Go types, a method both files define, a JS module that is a function,
    and a call each way between two files."""
    sources = {
        "go.mod": "module example.com/m\n",
        "a/a.go": "package a\n\ntype DB struct{}\n\nfunc Open() *DB { return nil }\n\n"
        "func (d *DB) Get() int { return 1 }\n",
        "b/b.go": 'package b\n\nimport "example.com/m/a"\n\ntype C struct{}\n\n'
        "func (c C) Get() int { return a.Open().Get() }\n\nfunc Use() { C{}.Get() }\n",
        "one.js": "const two = require('./two');\nfunction ping() { two(); }\n"
        "exports.ping = ping;\n",
        "two.js": "function create() { require('./one').ping(); }\n"
        "module.exports = create;\n",
    }
    for name, text in sources.items():
        (repo / name).parent.mkdir(exist_ok=True)
        (repo / name).write_text(text)
    monkeypatch.setattr(indexer, "_NAMES_PER_ROUND", per_round)
    indexer.index_repo(repo)
    built = _dump(repo)
    calls = " ".join(built["edge_calls"])
    for link in ("::Use", "a.go::Open", "a.go::DB.Get", "two.js::create"):
        assert link in calls, link
    _wipe(repo)
    monkeypatch.setattr(db, "first_build", lambda *_: nullcontext(False))
    indexer.index_repo(repo)
    assert built == _dump(repo)


def test_an_interrupted_build_links_the_calls_it_read(repo):
    def stop(path, status, stats):
        if path.name == "lib.py":
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        indexer.index_repo(repo, on_file=stop)
    assert any("helper" in row and "run" in row for row in _dump(repo)["edge_calls"])


def test_calls_left_unlinked_are_all_there_after_the_next_index(repo, monkeypatch):
    indexer.index_repo(repo)
    whole = _dump(repo)
    _wipe(repo)
    link = indexer._link_rows

    def stop(*args, **kwargs):
        link(*args, **kwargs)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(indexer, "_link_rows", stop)
        with pytest.raises(KeyboardInterrupt):
            indexer.index_repo(repo)
    assert _dump(repo)["file"] == []
    indexer.index_repo(repo)
    assert _dump(repo) == whole


def test_where_a_go_import_leads_is_forgotten_after_the_scan(repo):
    from cgh.imports.resolver import imports_looked_up_once, resolve_go

    (repo / "go.mod").write_text("module example.com/m\n")
    importer = repo / "main.go"
    package = repo / "a" / "a.go"
    with imports_looked_up_once():
        assert resolve_go("example.com/m/a", importer, repo) is None
        package.parent.mkdir()
        package.write_text("package a\n")
        assert resolve_go("example.com/m/a", importer, repo) is None
    assert resolve_go("example.com/m/a", importer, repo) == package.resolve()


def test_only_an_empty_graph_is_staged(repo, monkeypatch):
    with db.first_build(repo) as staged:
        assert staged
        assert isinstance(db.get_connection(repo), SQLiteGraphDB)
    indexer.index_repo(repo)
    with db.first_build(repo) as staged:
        assert not staged
        assert isinstance(db.get_connection(repo), DuckDBGraphDB)
    _wipe(repo)
    monkeypatch.setenv("CGH_DB", "sqlite")
    with db.first_build(repo) as staged:
        assert staged
    indexer.index_repo(repo)
    with db.first_build(repo) as staged:
        assert not staged


@pytest.mark.parametrize("last", ["lib.py", "api.py"])
def test_an_interrupted_build_keeps_what_it_indexed(repo, monkeypatch, last):
    # The walk order differs between file systems: cover the importer coming
    # before the file it imports, and after it.
    parseable = indexer._filter_parseable
    monkeypatch.setattr(
        indexer,
        "_filter_parseable",
        lambda *a: sorted(parseable(*a), key=lambda p: (p.name == last, p.name)),
    )

    def stop(path, status, stats):
        if stats["indexed"] == 2:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        indexer.index_repo(repo, on_file=stop)
    # Stamps, not File nodes: an import also adds a bare node for a target
    # that the walk has not reached yet.
    assert len(_dump(repo)["file_stamp"]) == 2
    indexer.index_repo(repo)
    assert len(_dump(repo)["file_stamp"]) == 4


def test_a_failed_copy_leaves_the_graph_empty(repo):
    conn = db.get_connection(repo)
    source = SQLiteGraphDB("")
    source.upsert_node("Class", "id", "a", {"name": "A"})
    source.raw.execute("DROP TABLE file")  # comes after `class`
    with pytest.raises(Exception, match="no such table"):
        conn.load_from(source.raw)
    source.close()
    assert conn.is_empty()


def test_a_reset_during_the_build_is_not_reported_as_success(repo):
    before = db.invalidation_count(repo)
    with db.first_build(repo):
        db.reset_connection(repo)
    assert db.invalidation_count(repo) == before + 1


def test_a_file_saved_during_the_copy_waits_and_is_kept(repo, monkeypatch):
    late = repo / "late.py"
    writer = threading.Thread(target=lambda: indexer.index_file(late, repo))
    load_from = DuckDBGraphDB.load_from
    waited = []

    def load_while_saving(self, source):
        late.write_text("def late():\n    return 1\n")
        writer.start()
        writer.join(0.3)
        waited.append(writer.is_alive())
        load_from(self, source)

    monkeypatch.setattr(DuckDBGraphDB, "load_from", load_while_saving)
    indexer.index_repo(repo)
    writer.join(10)
    assert waited == [True]
    stamps = " ".join(_dump(repo)["file_stamp"])
    for name in ("lib.py", "api.py", "README.md", "main.tf", "late.py"):
        assert name in stamps


def test_a_failed_copy_is_logged_by_the_owner_then_rebuilt(repo, monkeypatch, caplog):
    import duckdb

    from cgh.server import _startup_reindex

    def fail(self, source):
        raise duckdb.Error("copy refused")

    with monkeypatch.context() as patch:
        patch.setattr(DuckDBGraphDB, "load_from", fail)
        with caplog.at_level(logging.ERROR):
            _startup_reindex(repo)
    assert "reindex failed" in caplog.text
    assert "copy refused" in caplog.text
    assert db.get_connection(repo).is_empty()
    _startup_reindex(repo)
    assert len(_dump(repo)["file_stamp"]) == 4
