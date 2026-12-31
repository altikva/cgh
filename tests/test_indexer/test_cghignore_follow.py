# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Every index pass follows .cghignore: a file it matches leaves the
#              graph and the full-text index, comes back with its links when the
#              line goes, and is never brought in by the incremental pass. Only
#              a match removes a file, and what a person put in the store stays.
#              Git is answered by a stand-in, except in the tests that say so.

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from cgh import indexer
from cgh.core.db import get_connection, reset_connection
from cgh.state import call_log, deferred_scan, findings

needs_modes = pytest.mark.skipif(
    sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="file modes deny nothing on Windows or to root",
)
needs_pipes = pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no named pipe here")

PASSES = {"full": indexer.index_repo, "incremental": indexer.incremental_reindex}


def _forget() -> None:
    """Drop what the process remembers of a repo, as a new command would."""
    reset_connection()
    indexer._cghignore_cache.clear()
    indexer._fts_conns.clear()
    call_log.reset_for_tests()
    findings.reset_for_tests()


@pytest.fixture(autouse=True)
def _apart(tmp_path, monkeypatch):
    """A home of its own, and no scanner."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr("cgh.core.config.GLOBAL_DIR", home / ".cgh")
    monkeypatch.setattr(deferred_scan, "_SUSPENDED", threading.Event())
    monkeypatch.setattr(indexer, "_run_scanners", lambda *a, **k: None)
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
    """Stands in for git: every file is committed, but those in ``ignored``
    (left out by .gitignore) and in ``untracked``."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.ignored: set[str] = set()
        self.untracked: set[str] = set()
        self.committed: dict[str, str] = {}

    def _files(self) -> list[str]:
        found = (p for p in self.root.rglob("*") if p.is_file())
        names = (p.relative_to(self.root).as_posix() for p in found)
        return sorted(
            n for n in names if not n.startswith(".cgh/") and n not in self.ignored
        )

    def commit(self) -> None:
        self.committed = {
            n: _blob(self.root / n) for n in self._files() if n not in self.untracked
        }

    def run(self, cmd, *args, **kwargs):
        out = None
        end = "\0" if "-z" in cmd else "\n"
        if cmd[:2] == ["git", "ls-files"]:
            if "--cached" in cmd:
                out = end.join(sorted({*self.committed, *self._files()}))
            elif "--others" in cmd:
                out = "\0".join(n for n in self._files() if n not in self.committed)
        elif cmd[:2] == ["git", "ls-tree"]:
            rows = self.committed.items()
            out = end.join(f"100644 blob {sha}\t{name}" for name, sha in rows)
        elif cmd[:2] == ["git", "hash-object"]:
            paths = kwargs["input"].splitlines() if "input" in kwargs else cmd[2:]
            out = "\n".join(_blob(Path(p)) for p in paths)
        if out is None:
            raise FileNotFoundError(f"no program is started in this test: {cmd}")
        return subprocess.CompletedProcess(cmd, 0, out, "")


@pytest.fixture
def ws(tmp_path) -> Path:
    root = tmp_path.resolve() / "ws"
    (root / ".cgh").mkdir(parents=True)
    _write(
        root,
        {
            "a/m.py": "def f(): pass\n",
            "b/m.py": "def f(): pass\n",
            "b2/m.py": "def f(): pass\n",
        },
    )
    return root


@pytest.fixture
def git(ws, monkeypatch) -> _Git:
    stand_in = _Git(ws)
    monkeypatch.setattr(subprocess, "run", stand_in.run)
    stand_in.commit()
    return stand_in


@pytest.fixture(params=["folder", "git"])
def kind(request, ws, monkeypatch) -> _Git | None:
    """A git repository, or None for a folder that is not one."""
    if request.param == "git":
        return request.getfixturevalue("git")

    def absent(*args, **kwargs):
        raise FileNotFoundError("no program is started in this test")

    monkeypatch.setattr(subprocess, "run", absent)
    return None


@pytest.fixture(params=sorted(PASSES))
def index(request):
    return PASSES[request.param]


@pytest.fixture(params=["duckdb", "sqlite"])
def backend(request, monkeypatch) -> str:
    monkeypatch.setenv("CGH_DB", request.param)
    reset_connection()
    return request.param


def _ignore(ws: Path, *lines: str) -> None:
    (ws / ".cghignore").write_text("".join(f"{x}\n" for x in lines), encoding="utf-8")


def _in_graph(ws: Path) -> list[str]:
    """The indexed files; a file only named by an import has no mtime."""
    rows = get_connection(ws).list_node_fields("File", ["path", "mtime"])
    return sorted(Path(p).relative_to(ws).as_posix() for p, m in rows if m is not None)


def _in_search(ws: Path) -> list[str]:
    conn = indexer.get_fts_conn(ws)
    try:
        rows = conn.execute("SELECT DISTINCT file_path FROM symbols").fetchall()
    finally:
        conn.close()
    return sorted(Path(p).relative_to(ws).as_posix() for (p,) in rows)


def _holds(ws: Path, *names: str) -> None:
    assert _in_graph(ws) == sorted(names)
    assert _in_search(ws) == sorted(names)


def _force(ws: Path, *paths: str) -> None:
    from cgh.cli.commands_index import cmd_force_index

    cmd_force_index(argparse.Namespace(root=str(ws), paths=list(paths), yes=True))


# ---------------------------------------------------------------------------
# A line added, a line taken out
# ---------------------------------------------------------------------------


def test_a_file_ignored_after_it_was_indexed_leaves(ws, kind, backend, index):
    indexer.index_repo(ws)
    _holds(ws, "a/m.py", "b/m.py", "b2/m.py")
    _ignore(ws, "b/*")
    _forget()
    stats = index(ws)
    _holds(ws, "a/m.py", "b2/m.py")
    assert stats["ignored_removed"] == 1


def test_the_incremental_pass_does_not_bring_an_ignored_file_in(ws, git, backend):
    _ignore(ws, "b/*")
    indexer.index_repo(ws)
    _holds(ws, "a/m.py", "b2/m.py")
    stats = indexer.incremental_reindex(ws)
    _holds(ws, "a/m.py", "b2/m.py")
    assert stats["reindexed"] == []


def test_a_line_taken_out_brings_the_files_back(ws, kind, index):
    indexer.index_repo(ws)
    _ignore(ws, "b/*", "a/*")
    index(ws)
    _holds(ws, "b2/m.py")
    _ignore(ws, "a/*")
    index(ws)
    _holds(ws, "b/m.py", "b2/m.py")
    (ws / ".cghignore").unlink()
    index(ws)
    _holds(ws, "a/m.py", "b/m.py", "b2/m.py")


def test_without_a_change_nothing_is_removed(ws, kind, index):
    _ignore(ws, "b/*")
    indexer.index_repo(ws)
    for _ in range(2):
        stats = index(ws)
        assert "ignored_removed" not in stats
        assert not stats.get("deleted")
        _holds(ws, "a/m.py", "b2/m.py")


def test_a_file_added_or_changed_while_ignored_stays_out(ws, git, index):
    _ignore(ws, "b/*")
    indexer.index_repo(ws)
    _write(ws, {"b/m.py": "def g(): pass\n", "b/new.py": "def h(): pass\n"})
    git.untracked = {"b/new.py"}
    git.commit()
    index(ws)
    _holds(ws, "a/m.py", "b2/m.py")


def _graph(ws: Path) -> dict[str, list[str]]:
    """Every row of every table of the graph."""
    raw = get_connection(ws)._conn

    def rows(query: str) -> list[tuple]:
        return [tuple(r) for r in raw.execute(query).fetchall()]

    names = rows("SELECT name FROM sqlite_master WHERE type = 'table'")
    return {
        name: sorted(map(str, rows(f"SELECT * FROM {name}")))
        for (name,) in sorted(names)
    }


def test_a_round_trip_gives_the_same_graph(ws, kind, backend, index):
    _write(
        ws,
        {
            "lib/__init__.py": "",
            "lib/base.py": "class Base:\n    def run(self): pass\n\ndef help(): pass\n",
            "lib/util.js": "export function tool() {}\n",
            "use.py": (
                "from lib.base import Base, help\n\n"
                "class Child(Base):\n    def go(self):\n        help()\n"
            ),
            "use.js": "import { tool } from './lib/util.js'\nfunction go() { tool() }\n",
            "README.md": "# Read\n\nSee [base](lib/base.py).\n",
        },
    )
    if kind:
        kind.commit()
    indexer.index_repo(ws)
    before = _graph(ws)
    assert before["edge_imports"] and before["edge_calls"] and before["edge_inherits"]

    _ignore(ws, "lib/*")
    index(ws)
    index(ws)
    assert not [n for n in _in_graph(ws) if n.startswith("lib/")]

    (ws / ".cghignore").unlink()
    index(ws)
    after = _graph(ws)
    for table, rows in before.items():
        assert after[table] == rows, table


# ---------------------------------------------------------------------------
# Only a match removes a file
# ---------------------------------------------------------------------------


@needs_modes
def test_an_unreadable_file_is_not_an_ignored_one(ws, kind, index):
    """a/m.py imports the file that leaves, so it is due for another read."""
    _write(ws, {"a/m.py": "import b.m\n\ndef f(): pass\n"})
    if kind:
        kind.commit()
    indexer.index_repo(ws)
    _ignore(ws, "b/*")
    mode = (ws / "a" / "m.py").stat().st_mode & 0o777
    (ws / "a" / "m.py").chmod(0)
    try:
        index(ws)
        _holds(ws, "a/m.py", "b2/m.py")
    finally:
        (ws / "a" / "m.py").chmod(mode)


def test_a_folder_that_is_not_there_is_not_an_ignored_one(ws, kind, index):
    _write(ws, {"a/m.py": "import b.m\n\ndef f(): pass\n"})
    if kind:
        kind.commit()
    indexer.index_repo(ws)
    _ignore(ws, "b/*")
    (ws / "a").rename(ws.parent / "unmounted")
    index(ws)
    _holds(ws, "a/m.py", "b2/m.py")


@needs_modes
def test_an_unreadable_cghignore_is_not_an_absent_one(ws, kind, index):
    _ignore(ws, "b/*")
    indexer.index_repo(ws)
    path = ws / ".cghignore"
    mode = path.stat().st_mode & 0o777

    _ignore(ws, "b/*", "a/*")
    path.chmod(0)
    try:
        stats = index(ws)
        assert stats["errors"] == 0
        assert "ignored_removed" not in stats
        _holds(ws, "a/m.py", "b2/m.py")
    finally:
        path.chmod(mode)
    index(ws)
    _holds(ws, "b2/m.py")

    path.unlink()
    index(ws)
    _holds(ws, "a/m.py", "b/m.py", "b2/m.py")


@needs_modes
def test_a_new_process_with_an_unreadable_cghignore_removes_nothing(ws, kind, index):
    indexer.index_repo(ws)
    _ignore(ws, "b/*")
    path = ws / ".cghignore"
    mode = path.stat().st_mode & 0o777
    path.chmod(0)
    _forget()
    try:
        stats = index(ws)
    finally:
        path.chmod(mode)
    assert stats["errors"] == 0
    _holds(ws, "a/m.py", "b/m.py", "b2/m.py")


@needs_modes
def test_an_unreadable_cghignore_lets_no_ignored_file_in(ws, kind, index):
    """A new process follows the lines of the last pass that read them."""
    _ignore(ws, "b/*")
    indexer.index_repo(ws)
    path = ws / ".cghignore"
    mode = path.stat().st_mode & 0o777
    path.chmod(0)
    _forget()
    try:
        for _ in range(2):
            assert index(ws)["errors"] == 0
            _holds(ws, "a/m.py", "b2/m.py")
    finally:
        path.chmod(mode)
    path.unlink()
    index(ws)
    path.mkdir()
    _forget()
    index(ws)
    _holds(ws, "a/m.py", "b/m.py", "b2/m.py")


@pytest.mark.parametrize("process", ["same", "new"])
def test_a_link_to_a_missing_cghignore_is_not_an_absent_one(ws, kind, index, process):
    """The file is shared, and the share is not mounted for a moment."""
    shared = ws.parent / "share" / "lines"
    _write(ws.parent, {"share/lines": "b/*\n"})
    try:
        (ws / ".cghignore").symlink_to(shared)
    except OSError:
        pytest.skip("no symbolic link here")
    indexer.index_repo(ws)
    _holds(ws, "a/m.py", "b2/m.py")
    shared.parent.rename(ws.parent / "unmounted")
    if process == "new":
        _forget()
    for _ in range(2):
        assert index(ws)["cghignore_unread"] is True
        _holds(ws, "a/m.py", "b2/m.py")
    (ws / ".cghignore").unlink()
    assert "cghignore_unread" not in index(ws)
    _holds(ws, "a/m.py", "b/m.py", "b2/m.py")


@needs_modes
def test_index_says_that_cghignore_can_not_be_read(ws, kind, index, capsys):
    from cgh.cli.commands_index import cmd_index

    _ignore(ws, "b/*")
    indexer.index_repo(ws)
    path = ws / ".cghignore"
    mode = path.stat().st_mode & 0o777
    path.chmod(0)
    try:
        assert index(ws)["cghignore_unread"] is True
        cmd_index(argparse.Namespace(root=str(ws), no_claude_state=True))
    finally:
        path.chmod(mode)
    said = " ".join(capsys.readouterr().out.split())
    assert ".cghignore cannot be read: no file was removed" in said
    assert "cghignore_unread" not in index(ws)


@pytest.mark.parametrize("state", ["folder", "binary", "cut"])
def test_damaged_last_lines_neither_fail_nor_remove(ws, kind, index, state):
    """The kept lines only serve when .cghignore can not be read."""
    _ignore(ws, "b/*", "a/*")
    indexer.index_repo(ws)
    (ws / ".cghignore").unlink()
    indexer.index_repo(ws)
    last = ws / ".cgh" / "cghignore.last"
    last.unlink()
    if state == "folder":
        last.mkdir()
    else:
        last.write_bytes(b"\xff\xfe\x00a/*" if state == "binary" else b"b/")
    (ws / ".cghignore").mkdir()
    _forget()
    assert index(ws)["errors"] == 0
    _holds(ws, "a/m.py", "b/m.py", "b2/m.py")

    (ws / ".cghignore").rmdir()
    _ignore(ws, "b/*")
    assert index(ws)["errors"] == 0
    _holds(ws, "a/m.py", "b2/m.py")


def test_a_reset_and_a_copied_store_leave_the_last_lines(ws, git):
    from cgh.cli.commands_monitor import cmd_reset
    from cgh.state.relocate import relocate_store

    _ignore(ws, "b/*")
    indexer.index_repo(ws)
    last = ws / ".cgh" / "cghignore.last"
    assert last.read_text(encoding="utf-8") == "b/*\n"
    _forget()
    other = ws.parent / "other"
    shutil.copytree(ws, other, ignore=shutil.ignore_patterns(".cgh"))
    relocate_store(ws, other)
    assert not (other / ".cgh" / "cghignore.last").exists()
    cmd_reset(
        argparse.Namespace(
            root=str(ws), yes=True, no_reindex=True, drop_extra_dirs=False
        )
    )
    assert last.read_text(encoding="utf-8") == "b/*\n"


def test_a_deleted_file_leaves_the_search_of_other_processes(ws, git):
    indexer.index_repo(ws)
    (ws / "b" / "m.py").unlink()
    git.commit()
    assert indexer.incremental_reindex(ws)["deleted_count"] == 1
    _holds(ws, "a/m.py", "b2/m.py")


def test_a_folder_named_cghignore_removes_nothing(ws, kind, index):
    indexer.index_repo(ws)
    (ws / ".cghignore").mkdir()
    index(ws)
    _holds(ws, "a/m.py", "b/m.py", "b2/m.py")


@needs_pipes
def test_a_pipe_named_cghignore_does_not_hang_the_index(ws, kind):
    indexer.index_repo(ws)
    pipe = ws / ".cghignore"
    os.mkfifo(pipe)
    asked: list[bool] = []
    worker = threading.Thread(
        target=lambda: asked.append(indexer._is_cghignored(ws / "b" / "m.py", ws)),
        daemon=True,
    )
    worker.start()
    worker.join(10)
    hung = worker.is_alive()
    if hung:  # a writer that opens then closes ends the wait of the reader
        os.close(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))
        worker.join(10)
    assert not hung
    assert asked == [False]


# ---------------------------------------------------------------------------
# What a person put in the store stays
# ---------------------------------------------------------------------------


def test_notes_pages_settings_and_other_findings_stay(ws, kind, index):
    from types import SimpleNamespace

    from cgh.analysis.fetch_index import _fetched_table, search_fetched

    config = ws / ".cgh" / "config.toml"
    config.write_text('[cgh]\nproject_name = "kept"\n', encoding="utf-8")
    indexer.index_repo(ws)
    call_log.knowledge_record("kept", "about b/m.py", repo_root=ws)
    conn = indexer.get_fts_conn(ws)
    _fetched_table(conn)
    conn.execute(
        "INSERT INTO fetched_chunks(rowid, url, title, chunk_no, text, fetched_at)"
        " VALUES (1, 'https://example.com/b/m.py', 't', 0, 'a page', 1.0)"
    )
    conn.execute(
        "INSERT INTO fetched_fts(rowid, title, text, url)"
        " VALUES (1, 't', 'a page', 'https://example.com/b/m.py')"
    )
    conn.commit()
    conn.close()
    found = SimpleNamespace(key="k", value="v", line=1, severity="low")
    for name in ("a", "b"):
        findings.record_findings(ws, str(ws / name / "m.py"), "s", [found])

    _ignore(ws, "b/*", "*page*", "kept")
    index(ws)
    _holds(ws, "a/m.py", "b2/m.py")
    assert [n["title"] for n in call_log.knowledge_list(repo_root=ws)] == ["kept"]
    assert [p["url"] for p in search_fetched(ws, "page")] == [
        "https://example.com/b/m.py"
    ]
    assert config.read_text(encoding="utf-8") == '[cgh]\nproject_name = "kept"\n'
    assert findings.findings_for_file(ws, str(ws / "a" / "m.py"))
    assert not findings.findings_for_file(ws, str(ws / "b" / "m.py"))


@pytest.mark.parametrize("first", ["line", "force"])
def test_a_forced_file_stays_although_a_line_matches_it(ws, kind, index, first):
    _write(ws, {"b/other.py": "def o(): pass\n"})
    if kind:
        kind.commit()
    if first == "line":
        _ignore(ws, "b/*")
    indexer.index_repo(ws)
    _force(ws, "b/m.py")
    _ignore(ws, "b/*")
    _forget()
    for _ in range(2):
        index(ws)
        _holds(ws, "a/m.py", "b/m.py", "b2/m.py")


def test_a_forced_file_is_read_again_when_it_changes(ws, kind, index):
    """Neither discovery nor the watcher looks at a file that is left out."""
    _ignore(ws, "b/*")
    if kind:
        kind.ignored = {"b/m.py"}
        kind.commit()
    indexer.index_repo(ws)
    _force(ws, "b/m.py")
    path = ws / "b" / "m.py"
    path.write_text("def changed(): pass\n", encoding="utf-8")
    os.utime(path, (1_000_000_000, 1_000_000_000))
    index(ws)
    names = get_connection(ws).function_names_in(str(path))
    assert list(names) == ["changed"]


def test_the_incremental_pass_keeps_a_forced_file_git_ignores(ws, git):
    git.ignored = {"b/m.py"}
    git.commit()
    indexer.index_repo(ws)
    _holds(ws, "a/m.py", "b2/m.py")
    _force(ws, "b/m.py")
    indexer.incremental_reindex(ws)
    _holds(ws, "a/m.py", "b/m.py", "b2/m.py")
    (ws / "b" / "m.py").unlink()
    indexer.incremental_reindex(ws)
    _holds(ws, "a/m.py", "b2/m.py")


def test_the_mark_of_a_forced_file_follows_a_copied_store(ws, git, monkeypatch):
    """A store copied to another checkout marks the file of that checkout."""
    from cgh.state.relocate import relocate_store

    git.ignored = {"b/m.py"}
    git.commit()
    indexer.index_repo(ws)
    _force(ws, "b/m.py")
    _forget()
    other = ws.parent / "other"
    shutil.copytree(ws, other, ignore=shutil.ignore_patterns(".cgh"))
    relocate_store(ws, other)
    shutil.rmtree(ws)
    git.root = other
    indexer.incremental_reindex(other)
    _holds(other, "a/m.py", "b/m.py", "b2/m.py")


def test_a_forced_file_outside_the_root_stays(ws, git):
    outside = ws.parent / "outside" / "s.py"
    _write(ws.parent, {"outside/s.py": "def s(): pass\n"})
    config = ws / ".cgh" / "config.toml"
    config.write_text('[cgh]\nextra_dirs = ["../outside"]\n', encoding="utf-8")
    indexer.index_repo(ws)
    _force(ws, str(outside))
    _ignore(ws, "outside/")
    indexer.incremental_reindex(ws)
    rows = get_connection(ws).list_node_fields("File", ["path"])
    assert (str(outside),) in [tuple(r) for r in rows]


# ---------------------------------------------------------------------------
# The other ways into the index
# ---------------------------------------------------------------------------


def test_the_folders_of_the_config_follow_it_too(ws, kind, index):
    _write(ws.parent, {"sib/s.py": "def s(): pass\n"})
    (ws / ".cgh" / "config.toml").write_text(
        '[cgh]\nextra_dirs = ["../sib"]\ninclude_dirs = ["b"]\n', encoding="utf-8"
    )
    if kind:
        kind.ignored = {"b/m.py"}
        kind.commit()

    def held() -> list[str]:
        rows = get_connection(ws).list_node_fields("File", ["path"])
        return sorted(Path(p).parent.name for (p,) in rows)

    indexer.index_repo(ws)
    assert held() == ["a", "b", "b2", "sib"]
    _ignore(ws, "b/*", "sib/")
    index(ws)
    assert held() == ["a", "b2"]


def test_a_live_server_follows_the_new_lines(ws, kind):
    from cgh.analysis.on_demand import _skipped
    from cgh.state.watcher import _CghHandler

    target = ws / "b" / "m.py"
    indexer.index_repo(ws)
    watcher = _CghHandler(ws)
    for lines, left_out in ((["b/*"], True), (["zz/*", "yy/*"], False)):
        _ignore(ws, *lines)
        assert watcher._cheap_ignore(str(target)) is left_out
        assert _skipped(target, Path("b/m.py"), ws) is left_out
        assert indexer.index_file(target, ws) is not left_out


def test_cghignore_is_read_once_per_change(ws, monkeypatch):
    reads: list[Path] = []
    real = Path.read_text

    def counted(self, *args, **kwargs):
        if self.name == ".cghignore":
            reads.append(self)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counted)
    for count, line in enumerate(("b/*", "a/m.*", "b2/m.py"), start=1):
        _ignore(ws, line)
        for name in ("a", "b", "b2") * 20:
            indexer._is_cghignored(ws / name / "m.py", ws)
        assert len(reads) == count


# ---------------------------------------------------------------------------
# What is said
# ---------------------------------------------------------------------------


def test_index_says_how_many_files_left(ws, kind, capsys):
    from cgh.cli.commands_index import cmd_index

    args = argparse.Namespace(root=str(ws), no_claude_state=True)
    cmd_index(args)
    assert ".cghignore" not in capsys.readouterr().out
    _ignore(ws, "b*/*")
    cmd_index(args)
    (row,) = [x for x in capsys.readouterr().out.splitlines() if ".cghignore" in x]
    assert "removed" in row.lower()
    assert " 2 " in row


def test_the_removal_reports_its_progress(ws, kind, index):
    indexer.index_repo(ws)
    _ignore(ws, "b*/*")
    totals: list[tuple[int, str]] = []
    seen: list[tuple[str, str]] = []
    index(
        ws,
        on_discovery=lambda total, method: totals.append((total, method)),
        on_file=lambda path, status, stats: seen.append((path.parent.name, status)),
    )
    assert (2, "cghignore") in totals
    assert [x for x in seen if x[1] == "removed"] == [
        ("b", "removed"),
        ("b2", "removed"),
    ]


# ---------------------------------------------------------------------------
# With the real git
# ---------------------------------------------------------------------------


@pytest.fixture
def real_git(ws) -> Path:
    if shutil.which("git") is None:
        pytest.skip("git not on PATH")
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    (ws / ".gitignore").write_text(".cgh/\n", encoding="utf-8")
    who = ["-c", "user.email=t@t", "-c", "user.name=t"]
    for args in (["init", "-q"], ["add", "-A"], [*who, "commit", "-q", "-m", "init"]):
        subprocess.run(
            ["git", "-C", str(ws), *args], check=True, capture_output=True, env=env
        )
    return ws


def test_with_git_an_indexed_file_leaves_once_ignored(real_git, index):
    assert indexer.index_repo(real_git)["method"] == "git_ls_files"
    _ignore(real_git, "b/*")
    _forget()
    index(real_git)
    _holds(real_git, "a/m.py", "b2/m.py")


def test_with_git_the_incremental_pass_leaves_an_ignored_file_out(real_git):
    _ignore(real_git, "b/*")
    indexer.index_repo(real_git)
    assert indexer.incremental_reindex(real_git)["mode"] == "incremental"
    _holds(real_git, "a/m.py", "b2/m.py")
