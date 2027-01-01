# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2027-01-01
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2027 ALTIKVA."
# __contributors__ = ["jndjama (Joy Ndjama)"]
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# __maintainer__ = "jndjama (Joy Ndjama)"
# __email__ = "joy.ndjama@altikva.com"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: A first index shared between processes (cgh/index_workers.py)
#              gives the graph that one process gives, also when a worker fails.

import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("duckdb")

from cgh import index_workers, indexer
from cgh.core import db
from cgh.state import scan_meta

FILES = {
    "lib/base.py": "class Base:\n    def run(self):\n        return 1\n",
    "lib/child.py": "from lib.base import Base\n\n\nclass Child(Base):\n    pass\n",
    "app/views.py": (
        "from lib.child import Child\n\n\ndef detail(request):\n"
        "    # WHY: one call, for the children\n    return Child().run()\n"
    ),
    "app/urls.py": (
        "from django.urls import path\n\nfrom app import views\n\n"
        'urlpatterns = [path("items/", views.detail)]\n'
    ),
    "web/store.js": "exports.open = function open() { return {} }\n",
    "web/main.js": (
        "const store = require('./store')\n"
        "function start() { return store.open() }\nmodule.exports = { start }\n"
    ),
    "go.mod": "module example.com/x\n",
    "pkg/shape.go": "package pkg\n\ntype Shape struct{}\n\nfunc (s Shape) Area() int { return 1 }\n",
    "cmd/main.go": (
        'package main\n\nimport "example.com/x/pkg"\n\n'
        "func main() {\n\tvar s pkg.Shape\n\ts.Area()\n}\n"
    ),
    "package.json": '{"name": "root", "workspaces": ["p/*"]}',
    "p/a/package.json": '{"name": "a", "dependencies": {"b": "1"}}',
    "p/b/package.json": '{"name": "b"}',
    "docs/a.md": "# A\n\nSee [b](b.md), [lib](../lib/base.py) and `detail`, `Base`.\n",
    "docs/b.md": "# B\n\nBack to [a](a.md#a).\n",
    "main.tf": (
        'variable "region" {\n  default = "eu"\n}\n\n'
        'resource "google_x" "y" {\n  location = var.region\n}\n'
    ),
    "broken.ipynb": "{",
}


@pytest.fixture(params=["duckdb", "sqlite"])
def repo(request, tmp_path, monkeypatch):
    monkeypatch.setenv("CGH_DB", request.param)
    root = tmp_path / "repo"
    for name, text in FILES.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    yield root
    db.reset_connection(root)


def _index(root: Path, monkeypatch, count: int, **options) -> tuple[dict, dict]:
    """(every row of a new index, what index_repo said)"""
    monkeypatch.setenv(index_workers.WORKERS_VARIABLE, str(count))
    db.reset_connection(root)
    if (fts := indexer._fts_conns.pop(str(root.resolve()), None)) is not None:
        fts.close()
    shutil.rmtree(root / ".cgh", ignore_errors=True)
    (root / ".cgh").mkdir()
    stats = indexer.index_repo(root, **options)
    del stats["elapsed_s"]
    return _rows(root), stats


def _rows(root: Path) -> dict[str, list[str]]:
    conn = db.get_connection(root)
    rows = {
        table: sorted(
            map(repr, conn.raw.execute(f'SELECT * FROM "{table}"').fetchall())
        )
        for table in conn._tables()
    }
    fts = indexer._get_fts(root)
    for table in ("symbols", "symbols_fts", "symbols_tri"):
        rows[table] = sorted(map(repr, fts.execute(f"SELECT * FROM {table}")))
    for table in ("symbols_fts", "symbols_tri"):
        found = fts.execute(f"SELECT rowid FROM {table} WHERE {table} MATCH 'detail'")
        rows[f"{table} found"] = [str(len(found.fetchall()))]
    return rows


def _same(rows: dict, expected: dict) -> None:
    # The order of two files can differ, so can their row numbers.
    assert rows.keys() == expected.keys()
    for table, wanted in expected.items():
        assert rows[table] == wanted, table


def test_the_graph_is_the_one_of_a_single_process(repo, monkeypatch):
    alone, said_alone = _index(repo, monkeypatch, 1)
    started: list[int] = []
    real = index_workers.Workers.__init__

    def counted(self, root, count, *others):
        started.append(count)
        real(self, root, count, *others)

    monkeypatch.setattr(index_workers.Workers, "__init__", counted)
    shared, said = _index(repo, monkeypatch, 3)
    assert started == [3]
    _same(shared, alone)
    assert said == said_alone
    # The links between files are there to compare.
    for table in (
        *("edge_calls", "edge_inherits", "edge_implemented_by", "edge_depends_on"),
        *("edge_md_links_to", "edge_md_refs_symbol", "edge_md_refs_class"),
        *("edge_imports", "edge_tf_refs_var", "rationale"),
    ):
        assert alone[table], table


def test_every_file_is_told_once(repo, monkeypatch):
    told: list[tuple[str, str]] = []
    _index(
        repo,
        monkeypatch,
        2,
        on_file=lambda path, status, _: told.append((path, status)),
    )
    names = [path.relative_to(repo).as_posix() for path, _ in told]
    assert sorted(names) == sorted(set(names))
    assert {"lib/base.py", "main.tf", "docs/a.md"} <= {*names}


def test_workers_that_end_leave_the_files_to_the_indexer(repo, monkeypatch):
    alone, _ = _index(repo, monkeypatch, 1)
    real = index_workers.Workers.__init__

    def killed(self, *args, **options):
        real(self, *args, **options)
        for process in self._processes:
            process.kill()
            process.wait()

    monkeypatch.setattr(index_workers.Workers, "__init__", killed)
    shared, said = _index(repo, monkeypatch, 2)
    _same(shared, alone)
    assert said["errors"] == 0


def test_a_batch_that_cannot_be_read_is_indexed_again(repo, monkeypatch):
    alone, said_alone = _index(repo, monkeypatch, 1)
    real = index_workers._added
    monkeypatch.setattr(
        index_workers,
        "_added",
        lambda graph, shard: shard.name not in ("1.db", "2.db") and real(graph, shard),
    )
    shared, said = _index(repo, monkeypatch, 2)
    for table in ("symbols", "symbols_fts", "symbols_tri"):  # in another order
        assert len(shared.pop(table)) == len(alone.pop(table))
    _same(shared, alone)
    assert said["indexed"] == said_alone["indexed"]


def test_workers_that_end_before_the_links(repo, monkeypatch):
    alone, _ = _index(repo, monkeypatch, 1)
    real = index_workers.Workers.link

    def link(self, graph, names):
        for process in self._processes:
            process.kill()
            process.wait()
        return real(self, graph, names)

    monkeypatch.setattr(index_workers.Workers, "link", link)
    shared, _ = _index(repo, monkeypatch, 2)
    _same(shared, alone)


def test_an_index_stopped_halfway_is_finished_by_the_next(repo, monkeypatch, tmp_path):
    alone, _ = _index(repo, monkeypatch, 1)
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    monkeypatch.setattr(index_workers.tempfile, "tempdir", str(temporary))
    started: list = []
    real = index_workers.Workers.__init__

    def kept(self, *args, **options):
        real(self, *args, **options)
        started.extend(self._processes)
        assert list(temporary.iterdir())

    monkeypatch.setattr(index_workers.Workers, "__init__", kept)

    def stop(_path, _status, stats):
        if stats["indexed"] == 3:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _index(repo, monkeypatch, 2, on_file=stop)
    assert len(started) == 2
    assert all(process.poll() is not None for process in started)
    assert not list(temporary.iterdir())

    indexer.index_repo(repo)
    rows = _rows(repo)
    for table in ("edge_calls", "edge_inherits", "function", "class", "edge_imports"):
        assert rows[table] == alone[table], table


def test_a_small_repo_is_indexed_by_one_process(tmp_path, monkeypatch):
    monkeypatch.delenv(index_workers.WORKERS_VARIABLE, raising=False)
    monkeypatch.setattr(index_workers.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(
        index_workers.os, "sched_getaffinity", lambda _: set(range(8)), raising=False
    )
    small, large = tmp_path / "a.py", tmp_path / "b.py"
    small.write_text("x = 1\n")
    large.write_text("x = 1\n" * 200_000)
    assert index_workers.worker_count([small]) == 1
    assert index_workers.worker_count([small, large, tmp_path / "gone.py"]) > 1
    monkeypatch.setenv(index_workers.WORKERS_VARIABLE, "1")
    assert index_workers.worker_count([small, large]) == 1


class _Scanner:
    name = "marks"
    deferred = False

    def scan(self, path, text, idx):
        return [
            SimpleNamespace(key="mark", value=path.name, line=3, severity="low")
            for _ in range(text.count("WHY"))
        ]


def _marks(root: Path) -> tuple[list, list]:
    from cgh.state.findings import _get_conn

    stored = _get_conn(root).execute(
        "SELECT file_path, key, value, line, severity FROM findings WHERE key <> ''"
    )
    searched = indexer._get_fts(root).execute(
        "SELECT name, file_path FROM symbols WHERE kind = 'finding'"
    )
    return stored.fetchall(), searched.fetchall()


def test_scanners_of_this_process_only_are_not_lost(repo, monkeypatch):
    """A worker that has not got them leaves the files to the indexer."""
    alone, _ = _index(repo, monkeypatch, 1)
    monkeypatch.setattr("cgh.plugins.scanners", lambda: [("one", _Scanner())])
    shared, _ = _index(repo, monkeypatch, 2)
    views = str(repo / "app/views.py")
    expected = [(views, "mark", "views.py", 3, "low")], [("mark", views)]
    assert _marks(repo) == expected
    assert shared["edge_calls"] == alone["edge_calls"]

    # Nor when the graph is built again.
    monkeypatch.setattr(scan_meta, "graph_format_outdated", lambda _: True)
    indexer.index_repo(repo)
    assert _marks(repo) == expected


def test_a_worker_tells_what_the_scanners_found(repo, monkeypatch, tmp_path):
    monkeypatch.setattr("cgh.plugins.scanners", lambda: [("one", _Scanner())])
    (repo / ".cgh").mkdir()
    worker = index_workers._Worker(repo, tmp_path)
    views = str(repo / "app/views.py")
    answer = json.loads(json.dumps(worker.index([(views, "sha")], "0.db")))
    assert answer["found"] == [
        [views, "sha", "marks", [["mark", "views.py", 3, "low"]]]
    ]


def test_precise_calls_are_found_by_the_workers(repo, monkeypatch):
    pytest.importorskip("jedi")
    monkeypatch.setenv("CGH_PRECISE_CALLS", "1")
    alone, _ = _index(repo, monkeypatch, 1)
    shared, _ = _index(repo, monkeypatch, 3)
    _same(shared, alone)
    assert alone["edge_calls"]


def test_the_files_of_another_folder_are_shared_too(repo, monkeypatch, tmp_path):
    (tmp_path / "beside").mkdir()
    (tmp_path / "beside" / "more.py").write_text("def more():\n    return 1\n")
    monkeypatch.setattr(
        indexer,
        "_extra_dir_files",
        lambda *_: (["../beside"], [tmp_path / "beside" / "more.py"]),
    )
    alone, said_alone = _index(repo, monkeypatch, 1)
    shared, said = _index(repo, monkeypatch, 3)
    _same(shared, alone)
    assert said["indexed"] == said_alone["indexed"]
    assert any("more.py::more" in row for row in shared["function"])


# ---------------------------------------------------------------------------
# A graph built again next to the one in use
# ---------------------------------------------------------------------------


def _edit(root: Path) -> None:
    (root / "lib/base.py").write_text(
        "class Base:\n    def walk(self):\n        pass\n"
    )
    (root / "web/store.js").write_text("exports.shut = function shut() {}\n")
    (root / "docs/b.md").unlink()


@pytest.mark.parametrize("count", [1, 3])
def test_an_index_of_an_older_format_is_replaced(repo, monkeypatch, count):
    _index(repo, monkeypatch, count)
    _edit(repo)
    monkeypatch.setattr(scan_meta, "graph_format_outdated", lambda _: True)
    seen: list[int] = []
    conn = db.get_connection(repo)

    def reader(*_):
        # Another thread still gets the graph in use.
        thread = threading.Thread(
            target=lambda: seen.append(db.get_connection(repo) is conn)
        )
        thread.start()
        thread.join()

    indexer.index_repo(repo, on_file=reader)
    assert seen
    assert all(seen)
    rows = _rows(repo)
    monkeypatch.undo()
    monkeypatch.setenv("CGH_DB", db._backend(repo))
    _same(rows, _index(repo, monkeypatch, 1)[0])


def test_a_graph_stays_when_its_replacement_fails(repo, monkeypatch):
    before, _ = _index(repo, monkeypatch, 2)
    _edit(repo)
    monkeypatch.setattr(scan_meta, "graph_format_outdated", lambda _: True)

    def stop(*_):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        indexer.index_repo(repo, on_file=stop)
    _same(_rows(repo), before)


def _rebuilds(monkeypatch) -> list[bool]:
    asked: list[bool] = []
    real = db.first_build

    def first_build(root, again=False):
        asked.append(again)
        return real(root, again)

    monkeypatch.setattr(db, "first_build", first_build)
    return asked


def test_many_changed_files_are_indexed_as_a_whole(repo, monkeypatch):
    def git(*args):
        subprocess.run(
            ["git", "-c", "user.name=a", "-c", "user.email=a@b.c", *args],
            cwd=repo,
            check=True,
            capture_output=True,
        )

    (repo / ".gitignore").write_text(".cgh\n")
    git("init", "-q")
    git("add", "-A")
    git("commit", "-qm", "one")
    _index(repo, monkeypatch, 2)
    for name in FILES:
        if name.endswith((".py", ".js", ".go", ".md")):
            with (repo / name).open("a") as file:
                file.write("\n")
    git("add", "-A")
    git("commit", "-qm", "two")
    asked = _rebuilds(monkeypatch)
    said = indexer.incremental_reindex(repo)
    assert asked == [True]
    assert said["mode"] == "incremental"
    assert "lib/base.py" in said["reindexed"]
    assert said["reindexed_count"] == len(said["reindexed"]) >= 10
    rows = _rows(repo)
    _same(rows, _index(repo, monkeypatch, 1)[0])


def test_changed_files_one_by_one_or_at_once(repo, monkeypatch):
    _index(repo, monkeypatch, 2)
    asked = _rebuilds(monkeypatch)
    assert not indexer.index_at_once(repo, 1)
    assert asked == []
    for name in FILES:
        os.utime(repo / name, (1, 1))
    assert indexer.index_at_once(repo, len(FILES))
    assert asked == [True]


def test_a_graph_with_files_the_scan_did_not_find_is_not_replaced(repo, monkeypatch):
    _index(repo, monkeypatch, 2)
    monkeypatch.setattr(scan_meta, "graph_format_outdated", lambda _: True)
    real = indexer._discover_candidates

    def fewer(*args):
        candidates, *others = real(*args)
        return [p for p in candidates if p.name != "base.py"], *others

    monkeypatch.setattr(indexer, "_discover_candidates", fewer)
    asked = _rebuilds(monkeypatch)
    indexer.index_repo(repo)
    assert asked == [False]
    assert any("base.py::Base" in row for row in _rows(repo)["class"])


def test_the_standalone_binary_starts_a_worker_by_command(repo, tmp_path):
    folder = tmp_path / "shared"
    folder.mkdir()
    (repo / ".cgh").mkdir()
    said = json.dumps({"plugins": False, "scanners": []})
    request = {"index": [[str(repo / "lib" / "base.py"), None]], "to": "0.db"}
    ended = subprocess.run(
        [sys.executable, "-m", "cgh", "_index_worker", str(repo), str(folder), said],
        input=json.dumps(request) + "\n",
        capture_output=True,
        text=True,
        timeout=60,
    )
    answer = json.loads(ended.stdout.split("\n")[0])
    assert answer["ok"] == [True]
    assert (folder / "0.db").exists()
