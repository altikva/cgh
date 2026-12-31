# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: `cgh index --from <checkout>`: a checkout starts with the graph
#              and the symbol index of another one, and with nothing else of it.
#              The tests run the command as typed. Git is answered by a
#              stand-in, except in the tests that say so.

from __future__ import annotations

import hashlib
import itertools
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest

import cgh.__main__ as cli
from cgh import indexer
from cgh.core import fts
from cgh.core.db import get_connection, reset_connection
from cgh.state import call_log, deferred_scan, findings, ipc

GRAPH = {"duckdb": "graph.duckdb", "sqlite": "graph.sqlite"}
MARKS = {
    kind: f"zq{kind}mark7731" for kind in ("call", "note", "memory", "plan", "page")
}
FILES = {
    "a.py": 'def helper():\n    """Helps."""\n    return 1\n',
    "b.py": "from a import helper\n\n\ndef caller():\n    return helper()\n",
    "gone.py": "def only_in_source():\n    pass\n",
    "docs/guide.md": "# Guide\n\nHow it works.\n",
}
_real_replace = os.replace


def _forget() -> None:
    """Close what the process holds of a repo, as the end of a command would."""
    reset_connection()
    for conn in indexer._fts_conns.values():
        conn.close()
    indexer._fts_conns.clear()
    indexer._cghignore_cache.clear()
    call_log.reset_for_tests()
    findings.reset_for_tests()


@pytest.fixture(autouse=True)
def _apart(tmp_path, monkeypatch):
    """A home of its own, no scanner, no owner."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr("cgh.core.config.GLOBAL_DIR", home / ".cgh")
    monkeypatch.setattr(deferred_scan, "_SUSPENDED", threading.Event())
    monkeypatch.setattr(indexer, "_run_scanners", lambda *a, **k: None)
    monkeypatch.setattr(ipc, "is_owner_alive", lambda root: False)
    _forget()
    yield
    _forget()


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def _blob(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class _Git:
    """Stands in for git in several checkouts: what is committed in each, and
    the names .gitignore leaves out."""

    def __init__(self) -> None:
        self.heads: dict[Path, dict[str, str]] = {}
        self.ignored: set[str] = set()

    def _files(self, root: Path) -> list[str]:
        # A checkout kept inside this one is not part of it.
        inside = [r for r in self.heads if r != root and r.is_relative_to(root)]
        found = (
            p.relative_to(root).as_posix()
            for p in root.rglob("*")
            if p.is_file() and not any(p.is_relative_to(r) for r in inside)
        )
        return sorted(
            n for n in found if not n.startswith(".cgh") and n not in self.ignored
        )

    def commit(self, root: Path) -> None:
        self.heads.setdefault(root, {})
        self.heads[root] = {n: _blob(root / n) for n in self._files(root)}

    def run(self, cmd, *args, **kwargs):
        root = Path(kwargs.get("cwd") or ".").resolve()
        out = None
        end = "\0" if "-z" in cmd else "\n"
        if root in self.heads:
            head = self.heads[root]
            if cmd[:2] == ["git", "ls-files"]:
                if "--cached" in cmd:
                    out = end.join(sorted({*head, *self._files(root)}))
                elif "--others" in cmd:
                    out = "\0".join(n for n in self._files(root) if n not in head)
            elif cmd[:2] == ["git", "ls-tree"]:
                out = end.join(f"100644 blob {s}\t{n}" for n, s in head.items())
            elif cmd[:2] == ["git", "hash-object"]:
                paths = kwargs["input"].splitlines() if "input" in kwargs else cmd[2:]
                out = "\n".join(_blob(Path(p)) for p in paths)
        if out is None:
            raise FileNotFoundError(f"no program is started in this test: {cmd}")
        return subprocess.CompletedProcess(cmd, 0, out, "")


@pytest.fixture
def git(monkeypatch) -> _Git:
    stand_in = _Git()
    monkeypatch.setattr(subprocess, "run", stand_in.run)
    return stand_in


@pytest.fixture(params=["duckdb", "sqlite"])
def backend(request, monkeypatch) -> str:
    monkeypatch.setenv("CGH_DB", request.param)
    return request.param


def _cgh(monkeypatch, *argv: str) -> int:
    """Run cgh as typed. Returns its exit code."""
    _forget()
    monkeypatch.setattr(sys, "argv", ["cgh", *map(str, argv)])
    try:
        cli.main()
    except SystemExit as exc:
        return int(exc.code or 0)
    finally:
        _forget()
    return 0


def _seed(monkeypatch, src: Path, dst: Path, *more: str) -> int:
    return _cgh(
        monkeypatch,
        *("index", "--root", dst, "--from", src, "--no-claude-state", *more),
    )


@pytest.fixture
def pair(tmp_path, git, backend) -> tuple[Path, Path]:
    """An indexed checkout, and a new one of the same commit without gone.py."""
    src, dst = tmp_path.resolve() / "main", tmp_path.resolve() / "wt"
    _write(src, FILES)
    _write(dst, {n: t for n, t in FILES.items() if n != "gone.py"})
    git.commit(src)
    git.commit(dst)
    _index(src)
    return src, dst


def _index(root: Path) -> None:
    (root / ".cgh").mkdir(exist_ok=True)
    indexer.index_repo(root)
    _forget()


def _fill(root: Path, marks: dict[str, str]) -> None:
    """One call, note, memory entry, plan entry and fetched page."""
    from cgh.analysis.fetch_index import _fetched_table

    call_log.log_call("t", {"q": marks["call"]}, 1.0, 1, repo_root=root)
    call_log.knowledge_record(marks["note"], marks["note"], repo_root=root)
    conn = fts.get_fts_conn(root)
    _fetched_table(conn)
    for table, mark in (("memory", marks["memory"]), ("plan", marks["plan"])):
        conn.execute(
            f"INSERT INTO {table}_entries(path, title, body) VALUES (?, ?, ?)",
            (f"/x/{mark}.md", mark, mark),
        )
    conn.execute(
        "INSERT INTO fetched_chunks VALUES (?, 't', 0, ?, 1.0)",
        ("https://example.com", marks["page"]),
    )
    fts.rebuild_fts_indexes(conn)
    conn.execute("INSERT INTO fetched_fts(fetched_fts) VALUES('rebuild')")
    conn.commit()
    conn.close()
    _forget()


def _filled(root: Path) -> dict[str, list]:
    """What _fill and force-index put in a store, read back."""
    conn = fts.get_fts_conn(root)
    found = {
        "memory": conn.execute("SELECT title, body FROM memory_entries").fetchall(),
        "plan": conn.execute("SELECT title, body FROM plan_entries").fetchall(),
        "page": conn.execute("SELECT text FROM fetched_chunks").fetchall(),
        "forced": conn.execute("SELECT path FROM forced_files").fetchall(),
        "memory_search": conn.execute(
            "SELECT title FROM memory_fts WHERE memory_fts MATCH 'mine'"
        ).fetchall(),
    }
    conn.close()
    found["note"] = [n["title"] for n in call_log.knowledge_list(repo_root=root)]
    found["call"] = [r["args"] for r in call_log.get_logs(repo_root=root, limit=50)]
    _forget()
    return found


def _bytes(state: Path) -> dict[str, bytes]:
    """Every file of a store. Nothing in the process may hold it open."""
    _forget()
    files = (p for p in sorted(state.rglob("*")) if p.is_file())
    return {p.relative_to(state).as_posix(): p.read_bytes() for p in files}


def _outside(root: Path) -> dict[str, bytes]:
    return {n: b for n, b in _bytes(root).items() if not n.startswith(".cgh/")}


def _in_graph(root: Path) -> list[str]:
    rows = get_connection(root).list_node_fields("File", ["path", "mtime"])
    return sorted(p for p, mtime in rows if mtime is not None)


def _in_search(root: Path) -> list[str]:
    conn = fts.get_fts_conn(root)
    rows = conn.execute("SELECT DISTINCT file_path FROM symbols").fetchall()
    conn.close()
    return sorted(p for (p,) in rows)


def _names(root: Path) -> set[str]:
    """The functions the graph holds, which must be those of the search."""
    rows = get_connection(root).list_node_fields("Function", ["name"])
    graph = {n for (n,) in rows if n != "<module>"}
    conn = fts.get_fts_conn(root)
    found = conn.execute("SELECT name FROM symbols WHERE kind = 'function'").fetchall()
    conn.close()
    assert graph == {n for (n,) in found}
    return graph


def _holds(root: Path, *names: str) -> None:
    expected = sorted(str(root / n) for n in names)
    assert _in_graph(root) == expected
    assert _in_search(root) == expected
    _forget()


HERE = ("a.py", "b.py", "docs/guide.md")


# ---------------------------------------------------------------------------
# What arrives
# ---------------------------------------------------------------------------


def _tool(name: str, root: Path, monkeypatch):
    import cgh.server as srv
    from cgh.server.tools_query import register

    tools: dict = {}

    class Mcp:
        def tool(self):
            return lambda fn: tools.setdefault(fn.__name__, fn)

    monkeypatch.setattr(srv, "_root", root)
    monkeypatch.setattr(srv, "_conn", None)
    register(Mcp())
    return tools[name]


def test_the_tools_answer_with_the_paths_of_the_target(pair, git, monkeypatch, capsys):
    src, dst = pair
    parsed: list[str] = []
    real = indexer._index_file
    monkeypatch.setattr(
        indexer,
        "_index_file",
        lambda path, *a, **k: parsed.append(str(path)) or real(path, *a, **k),
    )
    assert _seed(monkeypatch, src, dst) == 0
    assert parsed == [], "an unchanged file was parsed again"
    assert "seeded from main" in " ".join(capsys.readouterr().out.split())
    _holds(dst, *HERE)

    found = _tool("symbol_lookup", dst, monkeypatch)("helper")
    callers = _tool("find_callers", dst, monkeypatch)("helper")
    for answer, name in ((found, "a.py"), (callers, "b.py")):
        # A path of the target is given relative to it, any other one whole.
        assert f'"{name}"' in answer or str(dst / name) in answer
        assert str(src) not in answer
    assert "caller" in callers
    calls = get_connection(dst).find_neighbors(
        "CALLS", dst_key=f"{dst / 'a.py'}::helper", return_src=["file_path"]
    )
    assert [row["src_file_path"] for row in calls] == [str(dst / "b.py")]


def test_the_scan_record_is_the_target_s(pair, monkeypatch):
    src, dst = pair
    assert _seed(monkeypatch, src, dst) == 0
    meta = json.loads((dst / ".cgh" / "scan_meta.json").read_text())
    assert meta["root"] == str(dst)
    assert meta["stats"]["method"] == "incremental"


# ---------------------------------------------------------------------------
# What does not arrive
# ---------------------------------------------------------------------------


def test_no_byte_of_the_notes_calls_memory_plans_or_pages_arrives(pair, monkeypatch):
    src, dst = pair
    _fill(src, MARKS)
    (src / ".cgh" / "config.toml").write_text("# zqsettingsmark7731\n[cgh]\n")
    everything = b"".join(_bytes(src / ".cgh").values())
    for mark in MARKS.values():
        assert mark.encode() in everything, f"{mark} never was in the source"

    assert _seed(monkeypatch, src, dst) == 0
    _holds(dst, *HERE)
    for name, content in _bytes(dst / ".cgh").items():
        for mark in (*MARKS.values(), "zqsettingsmark7731"):
            assert mark.encode() not in content, f"{mark} is in {name}"
    assert (dst / ".cgh" / "config.toml").is_file()
    key = (dst / ".cgh" / "auth.key").read_bytes()
    assert key != b""
    assert not (src / ".cgh" / "auth.key").exists()


def test_findings_are_not_copied(pair, monkeypatch):
    src, dst = pair
    conn = fts.get_fts_conn(src)
    path = str(src / "a.py")
    fts.upsert_symbol(conn, f"{path}::finding::x", "finding", "zqfinding", path, 1)
    conn.commit()
    conn.close()
    assert _seed(monkeypatch, src, dst) == 0
    assert not [n for n, b in _bytes(dst / ".cgh").items() if b"zqfinding" in b]


def test_a_plain_index_later_scans_the_unchanged_files(pair, monkeypatch):
    """The only pass that makes the findings that were not copied."""
    src, dst = pair
    for name in HERE:
        os.utime(dst / name, (2_000_000_000, 2_000_000_000))
    scanned: list[str] = []
    monkeypatch.setattr(
        indexer, "_run_scanners", lambda root, path, *a: scanned.append(path.name)
    )
    assert _seed(monkeypatch, src, dst) == 0
    assert scanned == []
    assert _cgh(monkeypatch, "index", "--root", dst, "--no-claude-state") == 0
    assert sorted(set(scanned)) == ["a.py", "b.py", "guide.md"]


def test_nothing_is_written_outside_the_state_dir(pair, monkeypatch, tmp_path):
    src, dst = pair
    before, home = _outside(dst), _bytes(tmp_path / "home")
    assert _seed(monkeypatch, src, dst) == 0
    assert _outside(dst) == before
    assert _bytes(tmp_path / "home") == home
    assert not (dst / ".cgh" / "seed.tmp").exists()


def test_the_seed_reads_no_memory_nor_plan(pair, monkeypatch):
    src, dst = pair
    from cgh.claude_state import memory, plans

    seen: list[str] = []
    for module, name in ((memory, "scan_memory_dir"), (plans, "scan_plan_dir")):
        monkeypatch.setattr(
            module, name, lambda root, _n=name, **k: seen.append(_n) or {}
        )
    assert _seed(monkeypatch, src, dst) == 0
    assert seen == []
    assert _cgh(monkeypatch, "index", "--root", dst, "--from", src) == 0
    assert seen == ["scan_memory_dir", "scan_plan_dir"]


# ---------------------------------------------------------------------------
# A target that already has a store
# ---------------------------------------------------------------------------

MINE = {kind: f"mine {kind}" for kind in MARKS}


def _own_store(git: _Git, dst: Path) -> dict[str, list]:
    """Give the target an index, entries, settings and a forced file."""
    _write(dst, {"forced.py": "def by_hand(): pass\n"})
    git.ignored.add("forced.py")
    git.commit(dst)
    _index(dst)
    indexer.index_file(dst / "forced.py", dst, force=True)
    indexer.mark_forced(dst, dst / "forced.py")
    _forget()
    _fill(dst, MINE)
    (dst / ".cgh" / "config.toml").write_text("# my settings\n[cgh]\n")
    return _filled(dst)


def test_the_entries_of_the_target_stay(pair, git, monkeypatch):
    src, dst = pair
    mine = _own_store(git, dst)
    assert mine["note"] and mine["call"] and mine["page"] and mine["forced"]
    _fill(src, MARKS)
    assert _seed(monkeypatch, src, dst) == 0
    assert _filled(dst) == mine
    assert (dst / ".cgh" / "config.toml").read_text() == "# my settings\n[cgh]\n"
    _holds(dst, *HERE, "forced.py")


def test_a_graph_of_the_other_backend_does_not_stay_in_front(
    pair, backend, monkeypatch
):
    src, dst = pair
    other = "sqlite" if backend == "duckdb" else "duckdb"
    monkeypatch.setenv("CGH_DB", other)
    _write(dst, {"b.py": "def old_index(): pass\n"})
    _index(dst)
    _write(dst, {"b.py": FILES["b.py"]})
    monkeypatch.delenv("CGH_DB")
    assert _seed(monkeypatch, src, dst) == 0
    assert not (dst / ".cgh" / GRAPH[other]).exists()
    assert _names(dst) == {"helper", "caller"}


# ---------------------------------------------------------------------------
# The index describes the files of the target
# ---------------------------------------------------------------------------


def test_the_index_follows_the_files_of_the_target(pair, git, monkeypatch):
    src, dst = pair
    _write(dst, {"b.py": "def changed(): pass\n", "new.py": "def added(): pass\n"})
    git.commit(dst)
    assert _seed(monkeypatch, src, dst) == 0
    _holds(dst, *HERE, "new.py")
    assert _names(dst) == {"helper", "changed", "added"}


def test_the_name_of_an_absent_file_leaves_the_sqlite_files(pair, backend, monkeypatch):
    if backend != "sqlite":
        pytest.skip("DuckDB keeps deleted rows in its file until it is rebuilt")
    src, dst = pair
    assert _seed(monkeypatch, src, dst) == 0
    held = {n for n, b in _bytes(dst / ".cgh").items() if b"only_in_source" in b}
    assert held == set()


def test_a_disk_too_full_to_shrink_the_graph_does_not_fail_the_index(
    pair, backend, monkeypatch
):
    if backend != "sqlite":
        pytest.skip("a SQLite step")
    from cgh.core import db_sqlite

    class Full(sqlite3.Connection):
        def execute(self, sql, *args):
            if sql == "VACUUM":
                raise sqlite3.OperationalError("database or disk is full")
            return super().execute(sql, *args)

    real = sqlite3.connect
    monkeypatch.setattr(
        db_sqlite.sqlite3, "connect", lambda *a, **k: real(*a, factory=Full, **k)
    )
    src, dst = pair
    assert _seed(monkeypatch, src, dst) == 0
    _holds(dst, *HERE)
    log = (dst / ".cgh" / "activity.log").read_text()
    assert "vacuum_failed\tdatabase or disk is full" in log


def test_a_change_not_committed_in_the_target_is_read(pair, monkeypatch):
    src, dst = pair
    _write(dst, {"b.py": "def not_committed(): pass\n"})
    assert _seed(monkeypatch, src, dst) == 0
    assert _names(dst) == {"helper", "not_committed"}


@pytest.mark.parametrize("put_back", [False, True])
def test_a_change_not_committed_in_the_source_stays_there(pair, monkeypatch, put_back):
    """The source was indexed with an edit under the blob sha of its HEAD."""
    src, dst = pair
    _write(src, {"b.py": "def draft(): pass\n"})
    os.utime(src / "b.py", (2_000_000_000, 2_000_000_000))
    _index(src)
    assert "draft" in _names(src)
    if put_back:
        _write(src, {"b.py": FILES["b.py"]})
    assert _seed(monkeypatch, src, dst) == 0
    assert _names(dst) == {"helper", "caller"}


def test_files_of_the_source_s_extra_dirs_leave_no_trace(pair, tmp_path, monkeypatch):
    src, dst = pair
    _write(tmp_path.resolve() / "other", {"x.py": "def from_elsewhere(): pass\n"})
    (src / ".cgh" / "config.toml").write_text('[cgh]\nextra_dirs = ["../other"]\n')
    _index(src)
    assert "from_elsewhere" in _names(src)
    assert _seed(monkeypatch, src, dst) == 0
    _holds(dst, *HERE)
    assert _names(dst) == {"helper", "caller"}


def test_the_extra_dirs_of_the_target_are_indexed(pair, tmp_path, monkeypatch):
    src, dst = pair
    _write(tmp_path.resolve() / "other", {"x.py": "def from_elsewhere(): pass\n"})
    (dst / ".cgh").mkdir()
    (dst / ".cgh" / "config.toml").write_text('[cgh]\nextra_dirs = ["../other"]\n')
    assert _seed(monkeypatch, src, dst) == 0
    assert _names(dst) == {"helper", "caller", "from_elsewhere"}


def test_what_the_target_ignores_does_not_stay(pair, monkeypatch):
    src, dst = pair
    _write(dst, {".cghignore": "docs/\n"})
    assert _seed(monkeypatch, src, dst) == 0
    _holds(dst, "a.py", "b.py")


@pytest.mark.parametrize("tracked", [False, True])
def test_a_file_forced_in_the_source_is_not_forced_here(
    pair, git, monkeypatch, tracked
):
    src, dst = pair
    for root in pair:
        _write(root, {"forced.py": "def by_hand(): pass\n"})
    git.ignored.add("forced.py")
    indexer.index_file(src / "forced.py", src, force=True)
    indexer.mark_forced(src, src / "forced.py")
    _write(src, {".cghignore": "forced.py\n"})
    _index(src)
    assert "by_hand" in _names(src)
    if tracked:
        git.ignored.clear()
        git.commit(dst)
    assert _seed(monkeypatch, src, dst) == 0
    _holds(dst, *HERE, *(["forced.py"] if tracked else []))
    conn = fts.get_fts_conn(dst)
    assert conn.execute("SELECT * FROM forced_files").fetchall() == []
    conn.close()
    assert not (dst / ".cgh" / "cghignore.last").exists()


def test_a_full_pass_after_the_copy_still_drops_absent_files(pair, monkeypatch):
    """Settings that make the incremental pass fall back to a full one, which
    does not look for deleted files."""
    src, dst = pair
    changed = iter([True])
    monkeypatch.setattr(
        indexer, "module_sources_changed", lambda *a, **k: next(changed, False)
    )
    assert _seed(monkeypatch, src, dst) == 0
    _holds(dst, *HERE)


# ---------------------------------------------------------------------------
# The source does not change
# ---------------------------------------------------------------------------


def _stats(state: Path) -> dict[str, tuple[int, int]]:
    """Sizes and dates, without opening a file that a connection holds."""
    files = (p for p in sorted(state.iterdir()) if p.is_file())
    return {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in files}


def test_the_source_is_identical_before_and_after(pair, monkeypatch):
    src, dst = pair
    _fill(src, MARKS)
    before, stats = _bytes(src), _stats(src / ".cgh")
    assert _seed(monkeypatch, src, dst) == 0
    assert _stats(src / ".cgh") == stats
    assert _bytes(src) == before


def _add_symbol_to_wal(src: Path) -> sqlite3.Connection:
    """A committed row that is only in fts.db-wal while the result is open."""
    live = sqlite3.connect(src / ".cgh" / "fts.db")
    live.execute("PRAGMA wal_autocheckpoint=0")
    path = str(src / "a.py")
    live.execute(
        "INSERT INTO symbols VALUES (?, 'function', 'in_the_wal', ?, 9, 9, '')",
        (f"{path}::in_the_wal", path),
    )
    live.commit()
    return live


@pytest.mark.skipif(sys.platform == "win32", reason="such a source is not read there")
def test_a_source_with_rows_in_its_wal_is_read_and_unchanged(pair, monkeypatch):
    src, dst = pair
    live = _add_symbol_to_wal(src)
    try:
        before = _stats(src / ".cgh")
        assert before["fts.db-wal"][0] > 0
        assert _seed(monkeypatch, src, dst) == 0
        assert _stats(src / ".cgh") == before
    finally:
        live.close()
    conn = fts.get_fts_conn(dst)
    names = {n for (n,) in conn.execute("SELECT name FROM symbols")}
    conn.close()
    assert "in_the_wal" in names


def test_a_wal_that_cannot_be_read_without_writing_is_not_read(
    pair, monkeypatch, capsys
):
    """Windows gives no promise that the reader leaves the files alone."""
    from cgh.state import relocate

    src, dst = pair
    live = _add_symbol_to_wal(src)
    try:
        before = _stats(src / ".cgh")
        monkeypatch.setattr(relocate, "_READS_WAL_UNTOUCHED", False, raising=False)
        assert _seed(monkeypatch, src, dst) == 0
        assert _stats(src / ".cgh") == before
    finally:
        live.close()
    assert "running a normal index" in " ".join(capsys.readouterr().out.split())
    _holds(dst, *HERE)


def test_a_duckdb_source_with_a_wal_is_read_and_unchanged(pair, backend, monkeypatch):
    if backend != "duckdb":
        pytest.skip("a DuckDB file")
    import duckdb

    src, dst = pair
    con = duckdb.connect(str(src / ".cgh" / "graph.duckdb"))
    con.execute("PRAGMA disable_checkpoint_on_shutdown")
    con.execute("SET wal_autocheckpoint = '1TB'")
    con.execute("UPDATE function SET docstring = 'in the wal' WHERE name = 'helper'")
    con.close()
    before = _bytes(src)
    assert before[".cgh/graph.duckdb.wal"]
    assert _seed(monkeypatch, src, dst) == 0
    assert _bytes(src) == before
    rows = get_connection(dst).list_node_fields("Function", ["name", "docstring"])
    assert ["helper", "in the wal"] in [list(r) for r in rows]


# ---------------------------------------------------------------------------
# Refusals: nothing is created
# ---------------------------------------------------------------------------


def _refused(capsys, dst: Path, code: int, said: str) -> None:
    assert code == 1
    assert said in " ".join(capsys.readouterr().out.split())
    assert not (dst / ".cgh").exists()


def test_a_source_without_a_store_is_refused(pair, monkeypatch, capsys, tmp_path):
    bare = tmp_path.resolve() / "bare"
    bare.mkdir()
    code = _seed(monkeypatch, bare, pair[1])
    _refused(capsys, pair[1], code, "no .cgh store under")


def test_the_same_checkout_is_refused(pair, monkeypatch, capsys):
    src, _ = pair
    before = _bytes(src)
    assert _seed(monkeypatch, src, src) == 1
    assert "the same checkout" in " ".join(capsys.readouterr().out.split())
    assert _bytes(src) == before


def test_an_owner_on_the_source_is_refused(pair, monkeypatch, capsys):
    src, dst = pair
    monkeypatch.setattr(ipc, "is_owner_alive", lambda root: Path(root) == src)
    code = _seed(monkeypatch, src, dst)
    _refused(capsys, dst, code, "a cgh owner is running on the source")


def _index_running(monkeypatch, where: Path) -> None:
    from cgh.state import index_lock

    monkeypatch.setattr(
        index_lock,
        "holder",
        lambda root: {"pid": 1, "since": 0.0} if Path(root) == where else None,
    )


def test_an_index_running_on_the_target_is_refused(pair, monkeypatch, capsys):
    src, dst = pair
    _index_running(monkeypatch, dst)
    code = _seed(monkeypatch, src, dst)
    _refused(capsys, dst, code, "an index of this checkout is running")


def test_an_index_running_on_the_source_is_refused(pair, monkeypatch, capsys):
    src, dst = pair
    _index_running(monkeypatch, src)
    code = _seed(monkeypatch, src, dst)
    _refused(capsys, dst, code, "Wait for it to finish")


def test_a_discovery_method_is_refused_with_from(pair, monkeypatch, capsys):
    src, dst = pair
    assert _seed(monkeypatch, src, dst, "--method", "os_walk") == 2
    assert "--method" in " ".join(capsys.readouterr().out.split())
    assert not (dst / ".cgh").exists()


# ---------------------------------------------------------------------------
# A source that cannot be used: a normal index
# ---------------------------------------------------------------------------


def _edit_meta(src: Path, **changes) -> None:
    path = src / ".cgh" / "scan_meta.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **changes}))


def _junk(path: Path) -> None:
    path.write_bytes(b"x" * 9000)


UNUSABLE = {
    "no graph": lambda src, name: (src / ".cgh" / name).unlink(),
    "no symbols": lambda src, name: (src / ".cgh" / "fts.db").unlink(),
    "never finished": lambda src, name: (src / ".cgh" / "scan_meta.json").unlink(),
    "older format": lambda src, name: _edit_meta(src, graph_format=1),
    "newer format": lambda src, name: _edit_meta(src, graph_format=9999),
    "built elsewhere": lambda src, name: _edit_meta(src, root="/elsewhere"),
    "unreadable graph": lambda src, name: _junk(src / ".cgh" / name),
    "unreadable symbols": lambda src, name: _junk(src / ".cgh" / "fts.db"),
    "journal left": lambda src, name: _junk(src / ".cgh" / "fts.db-journal"),
}


@pytest.mark.parametrize("why", UNUSABLE)
def test_a_source_that_cannot_be_used_gives_a_normal_index(
    pair, git, backend, monkeypatch, capsys, why
):
    src, dst = pair
    mine = _own_store(git, dst)
    UNUSABLE[why](src, GRAPH[backend])
    before = _bytes(src)
    capsys.readouterr()
    assert _seed(monkeypatch, src, dst) == 0
    out = capsys.readouterr().out
    assert "running a normal index" in " ".join(out.split())
    assert "seeded from" not in out
    _holds(dst, *HERE, "forced.py")
    assert _filled(dst) == mine
    assert _bytes(src) == before


def test_a_folder_without_git_gets_a_normal_index(pair, git, monkeypatch, capsys):
    src, dst = pair
    del git.heads[dst]
    assert _seed(monkeypatch, src, dst) == 0
    assert "running a normal index" in " ".join(capsys.readouterr().out.split())
    _holds(dst, *HERE)


@pytest.mark.parametrize("which", ["fts.db", "graph"])
def test_a_source_written_during_the_copy_is_not_used(
    pair, backend, monkeypatch, capsys, which
):
    """`cgh fetch` or a hook writes to a store that no owner holds."""
    src, dst = pair
    moving = src / ".cgh" / (GRAPH[backend] if which == "graph" else which)
    real = sqlite3.connect

    def connect(database, *args, **kwargs):
        conn = real(database, *args, **kwargs)
        if (src / ".cgh" / "fts.db").as_uri() in str(database):
            os.utime(moving, (2_000_000_000, 2_000_000_000))
        return conn

    monkeypatch.setattr(sqlite3, "connect", connect)
    assert _seed(monkeypatch, src, dst) == 0
    out = capsys.readouterr().out
    assert "running a normal index" in " ".join(out.split())
    assert "seeded from" not in out
    _holds(dst, *HERE)


# ---------------------------------------------------------------------------
# A copy that stops half way
# ---------------------------------------------------------------------------


class _Killed(BaseException):
    """Nothing the program does after this reaches the store."""


def _stop_at(monkeypatch, dst: Path, step: int, how) -> list[int]:
    """Call ``how`` before the given write that puts the copy in place: each
    rename while the copy exists, and the commit of the symbols."""
    seen: list[int] = []
    real_commit = fts.commit

    def count() -> None:
        if (dst / ".cgh" / "seed.tmp").is_dir():
            seen.append(1)
            if len(seen) == step:
                how()

    def replace(a, b, **kwargs):
        count()
        return _real_replace(a, b, **kwargs)

    def commit(conn):
        count()
        return real_commit(conn)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(fts, "commit", commit)
    return seen


def _tables(root: Path) -> dict[str, list]:
    """The rows of the graph and of the symbols."""
    db = get_connection(root)
    rows: dict[str, list] = {
        label: sorted(map(repr, db.list_node_fields(label, fields)))
        for label, fields in (
            ("File", ["path", "git_blob_sha"]),
            ("Function", ["id", "name"]),
        )
    }
    conn = fts.get_fts_conn(root)
    rows["symbols"] = sorted(conn.execute("SELECT * FROM symbols").fetchall())
    conn.close()
    _forget()
    return rows


def _index_of_another_day(git: _Git, dst: Path) -> dict[str, list]:
    _write(dst, {"b.py": "def of_another_day(): pass\n"})
    return _own_store(git, dst)


def test_a_copy_that_fails_leaves_the_store_as_it_was(pair, git, monkeypatch):
    src, dst = pair
    mine = _index_of_another_day(git, dst)
    record = dst / ".cgh" / "scan_meta.json"
    rows, meta = _tables(dst), record.read_bytes()
    names = set(_bytes(dst / ".cgh")) | {"auth.key", ".gitignore"}

    def fail():
        raise OSError("disk full")

    put_back = []
    stats = {"indexed": 0, "skipped": 0, "errors": 0}
    for step in itertools.count(1):
        with monkeypatch.context() as m:
            m.setattr(indexer, "index_repo", lambda *a, **k: dict(stats))
            seen = _stop_at(m, dst, step, fail)
            assert _seed(m, src, dst) == 0
        if len(seen) < step:
            break
        assert _filled(dst) == mine
        assert set(_bytes(dst / ".cgh")) <= names
        put_back.append(record.read_bytes() == meta)
        if put_back[-1]:
            assert _tables(dst) == rows
        else:
            # Once the symbols are committed there is no way back: the record
            # makes the next pass build the index again.
            assert json.loads(record.read_text())["root"] != str(dst)
            record.write_bytes(meta)
    assert len(put_back) >= 5
    assert put_back == [True] * (len(put_back) - 1) + [False]


@pytest.mark.skipif(sys.platform == "win32", reason="an open file cannot be moved")
@pytest.mark.parametrize("owned", [False, True])
def test_a_copy_killed_at_any_step_is_repaired_by_the_next_index(
    pair, git, monkeypatch, owned
):
    src, dst = pair
    mine = _index_of_another_day(git, dst) if owned else None
    _write(dst, {"b.py": FILES["b.py"]})
    git.commit(dst)
    if not owned:
        (dst / ".cgh").mkdir()
    state, aside = dst / ".cgh", dst.parent / "killed"
    saved = dst.parent / "saved"
    shutil.copytree(state, saved)

    def kill():
        # The store leaves as it is now, so no clean-up can reach it.
        state.rename(aside)
        raise _Killed

    for step in itertools.count(1):
        with monkeypatch.context() as m:
            seen = _stop_at(m, dst, step, kill)
            try:
                _seed(m, src, dst)
            except BaseException as exc:
                assert len(seen) >= step, exc
        if len(seen) < step:
            break
        shutil.rmtree(state, ignore_errors=True)
        aside.rename(state)
        assert (state / "seed.tmp").is_dir(), "the leftovers of the kill"
        assert _cgh(monkeypatch, "index", "--root", dst, "--no-claude-state") == 0
        assert not (state / "seed.tmp").exists()
        _holds(dst, *HERE, *(["forced.py"] if owned else []))
        assert _names(dst) - {"by_hand"} == {"helper", "caller"}
        if owned:
            assert _filled(dst) == mine
        _forget()
        shutil.rmtree(state)
        shutil.copytree(saved, state)
    assert step > 4


@pytest.mark.parametrize("kind", ["folder", "file", "link"])
def test_leftovers_are_removed_and_never_followed(pair, monkeypatch, tmp_path, kind):
    src, dst = pair
    precious = tmp_path / "precious"
    _write(precious, {"kept.txt": "kept"})
    left = dst / ".cgh" / "seed.tmp"
    left.parent.mkdir()
    if kind == "folder":
        _write(left, {"graph.duckdb": "half", "old/x": "half"})
    elif kind == "file":
        left.write_text("half")
    else:
        try:
            left.symlink_to(precious, target_is_directory=True)
        except OSError:
            pytest.skip("no symbolic link here")
    assert _seed(monkeypatch, src, dst) == 0
    assert not os.path.lexists(left)
    assert (precious / "kept.txt").read_text() == "kept"
    _holds(dst, *HERE)


def test_only_who_takes_the_lock_removes_leftovers(pair):
    """A pass nested in the one that copies takes the lock again: it is the
    same run, and its copy is no leftover."""
    from cgh.state.index_lock import index_lock

    copy = pair[1] / ".cgh" / "seed.tmp"
    copy.mkdir(parents=True)
    with index_lock(pair[1]):
        assert not copy.exists()
        copy.mkdir()
        with index_lock(pair[1]):
            assert copy.is_dir()
        assert copy.is_dir()


@pytest.mark.skipif(sys.platform == "win32", reason="no file modes on Windows")
def test_the_files_have_the_modes_of_a_normal_index(pair, monkeypatch):
    src, dst = pair
    assert _seed(monkeypatch, src, dst) == 0
    fresh = dst.parent / "fresh"
    shutil.copytree(dst, fresh, ignore=shutil.ignore_patterns(".cgh"))
    assert _cgh(monkeypatch, "init", "--yes", "--root", fresh, "--no-children") == 0

    def modes(root: Path) -> dict[str, int]:
        found = (p for p in (root / ".cgh").iterdir() if p.is_file())
        return {p.name: p.stat().st_mode & 0o777 for p in found}

    ours, theirs = modes(dst), modes(fresh)
    shared = set(ours) & set(theirs)
    assert {"fts.db", "scan_meta.json", "auth.key"} <= shared
    assert {n: ours[n] for n in shared} == {n: theirs[n] for n in shared}
    assert (dst / ".cgh").stat().st_mode & 0o777 == 0o700


# ---------------------------------------------------------------------------
# Which directory is seeded
# ---------------------------------------------------------------------------


def test_a_worktree_inside_its_repository_is_the_one_seeded(
    pair, git, monkeypatch, capsys
):
    src, _ = pair
    inside = src / "worktrees" / "t1"
    _write(inside, {n: t for n, t in FILES.items() if n != "gone.py"})
    git.commit(inside)
    before = _bytes(src / ".cgh")
    monkeypatch.chdir(inside)
    assert _cgh(monkeypatch, "index", "--from", src, "--no-claude-state") == 0
    assert "seeded from main" in " ".join(capsys.readouterr().out.split())
    _holds(inside, *HERE)
    assert _bytes(src / ".cgh") == before


# ---------------------------------------------------------------------------
# With the real git
# ---------------------------------------------------------------------------


@pytest.fixture
def real_pair(tmp_path, backend) -> tuple[Path, Path]:
    if shutil.which("git") is None:
        pytest.skip("git not on PATH")
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    src, dst = tmp_path.resolve() / "main", tmp_path.resolve() / "wt"
    _write(src, {**FILES, ".gitignore": ".cgh/\n"})
    who = ["-c", "user.email=t@t", "-c", "user.name=t"]
    for args in (
        ["init", "-q"],
        ["add", "-A"],
        [*who, "commit", "-q", "-m", "first"],
        ["worktree", "add", "-q", "-b", "topic", str(dst)],
    ):
        subprocess.run(
            ["git", "-C", str(src), *args], check=True, capture_output=True, env=env
        )
    _index(src)
    return src, dst


def test_with_git_a_new_worktree_starts_from_the_main_checkout(
    real_pair, monkeypatch, capsys
):
    src, dst = real_pair
    (dst / "gone.py").unlink()
    _write(dst, {"b.py": "def edited(): pass\n", "new.py": "def added(): pass\n"})
    before = _bytes(src)
    assert _seed(monkeypatch, src, dst) == 0
    assert "seeded from main" in " ".join(capsys.readouterr().out.split())
    assert _names(dst) == {"helper", "edited", "added"}
    assert _bytes(src) == before


def test_with_git_status_shows_nothing_new(real_pair, monkeypatch):
    src, dst = real_pair
    assert _seed(monkeypatch, src, dst) == 0
    status = subprocess.run(
        ["git", "-C", str(dst), "status", "--porcelain"], capture_output=True, text=True
    )
    assert (status.returncode, status.stdout) == (0, "")


# ---------------------------------------------------------------------------
# The same graph as a full index
# ---------------------------------------------------------------------------

EVERY_LANGUAGE = {
    **FILES,
    "main.tf": (
        'resource "google_storage_bucket" "b" {\n  location = var.region\n}\n'
        'module "net" {\n  source = "./net"\n  zone   = var.zone\n}\n'
    ),
    "vars.tf": 'variable "region" {}\nvariable "zone" {}\nlocals {\n  x = var.zone\n}\n',
    "prod.tfvars": 'region = "ca"\n',
    "net/net.tf": 'variable "zone" {}\noutput "z" {\n  value = var.zone\n}\n',
    "web/api.ts": (
        "import { fmt } from './fmt'\n"
        "export class Api extends Base {\n  get() { return fmt(1) }\n}\n"
    ),
    "web/fmt.ts": "export function fmt(n: number) { return String(n) }\n",
    "web/old.js": "const f = require('./lib')\nfunction g() { return f() }\n",
    "web/lib.js": "module.exports = function lib() { return 1 }\n",
    "web/Page.vue": (
        "<script setup lang=\"ts\">\nimport { fmt } from './fmt'\n"
        "function show() { return fmt(2) }\n</script>\n<template><p/></template>\n"
    ),
    "api.py": (
        "from fastapi import FastAPI\nfrom a import helper\n\napp = FastAPI()\n\n\n"
        "class Child(Base):\n    pass\n\n\n"
        '# WHY: one route is enough.\n@app.get("/x")\ndef route():\n    return helper()\n'
    ),
    "README.md": "# Top\n\nSee [the guide](docs/guide.md) and `helper`.\n",
    "go.mod": "module example.com/m\n",
    "m.go": 'package main\n\nimport "example.com/m/sub"\n\nfunc main() { sub.Run() }\n',
    "sub/s.go": "package sub\n\ntype T struct{}\n\nfunc Run() {}\n",
    "src/lib.rs": "pub struct S;\nimpl S { pub fn go(&self) {} }\n",
    "App.java": "class App extends Top {\n  void run() { stop(); }\n  void stop() {}\n}\n",
    "app.rb": "class App\n  def run\n    stop\n  end\nend\n",
    "app.cs": "class App { void Run() { Stop(); } void Stop() {} }\n",
    "schema.sql": "CREATE TABLE t (id INT, name TEXT);\n",
    "conf.yaml": "a:\n  b: 1\n",
    "conf.toml": "[a]\nb = 1\n",
    "table.csv": "a,b\n1,2\n",
    "notes.txt": "plain words\n",
    "package.json": '{"name": "web", "dependencies": {"vue": "3"}}\n',
    "pyproject.toml": '[project]\nname = "m"\ndependencies = ["fastapi"]\n',
    ".mcp.json": '{"mcpServers": {"s": {"command": "s"}}}\n',
}


def _every_table(root: Path) -> dict[str, list[str]]:
    """Every row of the graph, and of the symbols."""
    db = get_connection(root).raw
    if (root / ".cgh" / "graph.duckdb").exists():
        listing = "SELECT table_name FROM information_schema.tables"
    else:
        listing = "SELECT name FROM sqlite_master WHERE type = 'table'"
    tables = [name for (name,) in db.execute(listing).fetchall()]
    rows = {
        name: sorted(map(repr, db.execute(f"SELECT * FROM {name}").fetchall()))
        for name in tables
        if not name.startswith("sqlite_")
    }
    conn = fts.get_fts_conn(root)
    rows["symbols"] = sorted(map(repr, conn.execute("SELECT * FROM symbols")))
    conn.close()
    _forget()
    return rows


@pytest.mark.parametrize("changed", [False, True])
def test_every_table_is_the_one_of_a_full_index(
    tmp_path, git, backend, monkeypatch, changed
):
    src, dst = tmp_path.resolve() / "main", tmp_path.resolve() / "wt"
    # Not writable in every sandbox, and read like any other JSON file.
    files = {n: t for n, t in EVERY_LANGUAGE.items() if n != ".mcp.json"}
    for root in (src, dst):
        _write(root, files)
    if changed:
        _write(
            dst,
            {"main.tf": files["main.tf"] + 'output "r" {\n  value = var.region\n}\n'},
        )
    for root in (src, dst):
        git.commit(root)
        for name in files:
            os.utime(root / name, (1_900_000_000, 1_900_000_000))
    _index(dst)
    full = _every_table(dst)
    shutil.rmtree(dst / ".cgh")
    for table in ("tf_resource", "tf_var", "name_ref", "endpoint", "package", "class"):
        assert full[table], f"nothing in {table}: this test would prove nothing"
    _index(src)

    assert _seed(monkeypatch, src, dst) == 0
    seeded = _every_table(dst)
    for table, rows in full.items():
        assert seeded[table] == rows, table
        assert not [r for r in seeded[table] if str(src) in r], table
