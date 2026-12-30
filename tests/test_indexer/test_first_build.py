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
    conn = db.get_connection(root)
    assert isinstance(conn, DuckDBGraphDB)
    return {
        table: sorted(map(repr, conn.raw.execute(f"SELECT * FROM {table}").fetchall()))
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
    monkeypatch.setattr(db, "first_build", lambda root: nullcontext(False))
    indexer.index_repo(repo)
    assert built == _dump(repo)
    for table in ("function", "class", "endpoint", "md_section", "tf_resource",
                  "edge_calls", "edge_inherits", "call_site", "rationale"):  # fmt: skip
        assert built[table], table


def test_only_an_empty_duckdb_graph_is_staged(repo, monkeypatch):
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
