# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: The full and the incremental index hold the same files: the same
#              rules let a file in, and the same checks take one out. What can
#              not be read for a moment is never taken for a deleted file.
#              Git is answered by a stand-in, except in the tests that say so.

from __future__ import annotations

import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from cgh import indexer
from cgh.core.db import get_connection
from cgh.state import deferred_scan, scan_meta
from tests.test_cli.test_index_from import EVERY_LANGUAGE, _every_table
from tests.test_indexer.test_cghignore_follow import (
    PASSES,
    _force,
    _forget,
    _Git,
    _in_search,
    _write,
    needs_modes,
)

BIG = "x = 1\n" * 100_000  # 600 KB, over the 500 KB of the default settings
EXTRA = 'extra_dirs = ["../sib"]\n'


class _Repo(_Git):
    """The stand-in, with the names that `git add` staged, git's quoting of the
    names that are not ASCII, and a listing that fails or comes back empty."""

    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.staged: set[str] = set()
        self.listing = ""
        self.hashed: list[str] = []

    def run(self, cmd, *args, **kwargs):
        if cmd[:2] == ["git", "hash-object"]:
            self.hashed += kwargs.get("input", "").splitlines() or cmd[2:]
        done = super().run(cmd, *args, **kwargs)
        if cmd[1] not in ("ls-files", "ls-tree"):
            return done
        if cmd[1] == "ls-files" and self.listing:
            code = 128 if self.listing == "fails" else 0
            return subprocess.CompletedProcess(cmd, code, "", "")
        if "--others" in cmd and "--cached" not in cmd:
            names = [n for n in done.stdout.split("\0") if n not in self.staged]
            done.stdout = "\0".join(names)
        if "-z" not in cmd:
            lines = []
            for line in done.stdout.split("\n"):
                head, tab, name = line.rpartition("\t")
                if not name.isascii():
                    octal = (chr(b) if b < 128 else f"\\{b:o}" for b in name.encode())
                    name = f'"{"".join(octal)}"'
                lines.append(f"{head}{tab}{name}")
            done.stdout = "\n".join(lines)
        return done

    def settings(self, text: str) -> None:
        (self.root / ".cgh" / "config.toml").write_text(text, encoding="utf-8")

    def write(self, name: str, text: str = "def g(): pass\n") -> Path:
        path = Path(os.path.normpath(self.root / name))
        _write(path.parent, {path.name: text})
        return path

    def held(self) -> set[str]:
        """The indexed files; a file only named by an import has no mtime."""
        rows = get_connection(self.root).list_node_fields("File", ["path", "mtime"])
        return {
            Path(os.path.relpath(p, self.root)).as_posix()
            for p, mtime in rows
            if mtime is not None
        }

    def functions(self) -> set[str]:
        rows = get_connection(self.root).list_node_fields("Function", ["name"])
        return {name for (name,) in rows}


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


@pytest.fixture(params=["duckdb", "sqlite"], autouse=True)
def backend(request, _apart, monkeypatch) -> str:
    monkeypatch.setenv("CGH_DB", request.param)
    return request.param


def _repo_at(root: Path, monkeypatch) -> _Repo:
    (root / ".cgh").mkdir(parents=True)
    _write(root, {"a/m.py": "def f(): pass\n"})
    repo = _Repo(root)
    monkeypatch.setattr(subprocess, "run", repo.run)
    repo.commit()
    return repo


@pytest.fixture
def repo(tmp_path, monkeypatch) -> _Repo:
    return _repo_at(tmp_path.resolve() / "ws", monkeypatch)


@pytest.fixture(params=sorted(PASSES))
def index(request):
    return PASSES[request.param]


# ---------------------------------------------------------------------------
# What comes in
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "text", "settings"),
    [
        ("big.py", BIG, ""),
        ("a/x.min.js", "function g() {}\n", ""),
        ("dist/m.py", "def g(): pass\n", ""),
        (".github/ci.yml", "a: 1\n", ""),
        ("a/.x.json", '{"a": 1}\n', ""),
        ("sub/m.py", "def g(): pass\n", 'subrepos = ["sub"]\n'),
        ("inc/big.py", BIG, 'include_dirs = ["inc"]\n'),
        ("inc/x.min.js", "function g() {}\n", 'include_dirs = ["inc"]\n'),
        ("../sib/big.py", BIG, EXTRA),
        ("../sib/x.min.js", "function g() {}\n", EXTRA),
    ],
    ids=[
        *("size", "pattern", "folder", "hidden-folder", "hidden-name", "subrepo"),
        *("include-size", "include-pattern", "extra-size", "extra-pattern"),
    ],
)
def test_the_incremental_pass_leaves_out_what_the_full_one_does(
    repo, name, text, settings
):
    repo.settings(f"[cgh]\n{settings}")
    indexer.index_repo(repo.root)
    repo.write(name, text)
    if name.startswith("inc/"):
        repo.ignored.add(name)
    repo.commit()
    for _ in range(2):
        stats = indexer.incremental_reindex(repo.root)
        assert repo.held() == {"a/m.py"}
        assert (stats["reindexed_count"], stats["errors"]) == (0, 0)
    indexer.index_repo(repo.root)
    assert repo.held() == {"a/m.py"}


def test_a_staged_file_stays(repo, index):
    repo.write("new.py")
    repo.staged = {"new.py"}
    indexer.index_repo(repo.root)
    index(repo.root)
    assert repo.held() == {"a/m.py", "new.py"}


def test_a_name_with_an_accent_goes_in_and_stays(repo):
    repo.write("été.py")
    repo.write("à côté.py")
    repo.untracked = {"à côté.py"}
    repo.commit()
    for run in (*PASSES.values(), *PASSES.values()):
        stats = run(repo.root)
        assert repo.held() == {"a/m.py", "été.py", "à côté.py"}
    assert indexer.incremental_reindex(repo.root)["reindexed_count"] == 0
    assert stats["errors"] == 0


def test_a_repository_below_a_folder_named_build(tmp_path, monkeypatch):
    repo = _repo_at(tmp_path.resolve() / "build" / "ws", monkeypatch)
    indexer.index_repo(repo.root)
    assert repo.held() == {"a/m.py"}
    indexer.incremental_reindex(repo.root)
    assert repo.held() == {"a/m.py"}


def test_a_folder_a_person_includes_is_indexed_below_build(repo, index):
    repo.settings('[cgh]\ninclude_dirs = ["build/gen"]\n')
    indexer.index_repo(repo.root)
    repo.write("build/gen/m.py")
    repo.write("build/other.py")
    repo.commit()
    index(repo.root)
    assert repo.held() == {"a/m.py", "build/gen/m.py"}


# ---------------------------------------------------------------------------
# One pass after the other
# ---------------------------------------------------------------------------


def test_every_table_is_the_same_after_an_incremental_pass(repo):
    # .mcp.json can not be written in every sandbox, and is read like any JSON.
    _write(repo.root, {n: t for n, t in EVERY_LANGUAGE.items() if n != ".mcp.json"})
    repo.settings(f'[cgh]\n{EXTRA}include_dirs = ["inc"]\n')
    repo.write("../sib/s.py", "def beside(): pass\n")
    repo.write("inc/i.py", "def included(): pass\n")
    repo.write("dist/m.py")
    repo.write("big.py", BIG)
    forced = repo.write("out/x.min.js", "function forced() {}\n")
    repo.ignored = {"inc/i.py", "out/x.min.js"}
    repo.commit()
    indexer.index_repo(repo.root)
    _force(repo.root, str(forced))
    indexer.index_repo(repo.root)
    assert {"../sib/s.py", "inc/i.py", "out/x.min.js"} <= repo.held()
    full = _every_table(repo.root)
    for table in ("tf_resource", "tf_var", "name_ref", "endpoint", "package", "class"):
        assert full[table], f"nothing in {table}: this test would prove nothing"

    for run in (indexer.incremental_reindex, indexer.index_repo):
        run(repo.root)
        after = _every_table(repo.root)
        for table, rows in full.items():
            assert after[table] == rows, table


def test_a_second_incremental_pass_has_nothing_to_do(repo, monkeypatch):
    repo.settings(f"[cgh]\n{EXTRA}")
    for i in range(5):
        repo.write(f"../sib/s{i}.py")
    indexer.index_repo(repo.root)
    before = repo.held()
    assert len(before) == 6
    parsed: list[str] = []
    real = indexer._index_file
    monkeypatch.setattr(
        indexer,
        "_index_file",
        lambda path, *a, **k: parsed.append(str(path)) or real(path, *a, **k),
    )
    repo.hashed.clear()
    stats = indexer.incremental_reindex(repo.root)
    assert (parsed, repo.hashed) == ([], [])
    assert (stats["reindexed_count"], stats["deleted_count"]) == (0, 0)
    assert repo.held() == before


# ---------------------------------------------------------------------------
# A file that a person forced
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "text"),
    [("dist/big.py", "def forced(): pass\n" + BIG), ("x.min.js", "function f() {}\n")],
    ids=["size", "name"],
)
def test_a_forced_file_stays_whatever_its_size_or_name(repo, index, name, text):
    path = repo.write(name, text)
    repo.commit()
    indexer.index_repo(repo.root)
    _force(repo.root, str(path))
    index(repo.root)
    assert repo.held() == {"a/m.py", name}
    path.write_text(text.replace("forced", "again").replace("f()", "again()"))
    os.utime(path, (1_900_000_000, 1_900_000_000))
    index(repo.root)
    assert "again" in repo.functions()


def test_a_forced_file_is_read_again_after_a_change_of_format(repo, index, monkeypatch):
    path = repo.write("out/x.py", "def forced(): pass\n")
    repo.ignored = {"out/x.py"}
    indexer.index_repo(repo.root)
    _force(repo.root, str(path))
    files = [str(path), str(repo.root / "a" / "m.py")]
    for name in files:
        # What an older format wrote, and only another read replaces.
        get_connection(repo.root).upsert_node("File", "path", name, {"role": "old"})
    monkeypatch.setattr(scan_meta, "GRAPH_FORMAT", scan_meta.GRAPH_FORMAT + 1)
    index(repo.root)
    roles = dict(get_connection(repo.root).list_node_fields("File", ["path", "role"]))
    assert [name for name in files if roles[name] == "old"] == []


# ---------------------------------------------------------------------------
# What leaves
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("why", ["size", "pattern"])
def test_an_indexed_file_now_left_out_leaves_and_comes_back(repo, index, why):
    small = "def g(): pass\n"
    repo.settings("[cgh]\n")
    path = repo.write("b/m.py", small)
    repo.write("a/m.py", "from b.m import g\n\n\ndef f(): return g()\n")
    repo.commit()
    indexer.index_repo(repo.root)

    if why == "size":
        path.write_text(small + BIG)
        repo.commit()
    else:
        repo.write("b/n.py")
        repo.settings('[cgh]\nignore_patterns = ["m.*"]\n')
        path.write_text(small + "# edited\n")
        repo.write("a/n.py", "from b.m import g\n\n\ndef f(): return g()\n")
        repo.commit()
    stats = index(repo.root)
    assert "b/m.py" not in repo.held()
    assert "b/m.py" not in _in_search(repo.root)
    assert stats["excluded_removed"] == (1 if why == "size" else 2)
    assert stats["errors"] == 0
    assert "ignored_removed" not in stats
    assert "excluded_removed" not in index(repo.root)

    path.write_text(small)
    repo.settings("[cgh]\n")
    repo.commit()
    index(repo.root)
    assert "b/m.py" in repo.held()
    calls = get_connection(repo.root).find_neighbors(
        "CALLS", dst_key=f"{path}::g", return_src=["file_path"]
    )
    assert str(repo.root / "a" / "m.py") in {row["src_file_path"] for row in calls}


def test_index_says_how_many_files_the_settings_left_out(repo, capsys):
    import argparse

    from cgh.cli.commands_index import cmd_index

    args = argparse.Namespace(root=str(repo.root), no_claude_state=True)
    repo.write("b.py")
    repo.commit()
    cmd_index(args)
    assert "ignore_patterns" not in capsys.readouterr().out
    repo.write("b.py", BIG)
    cmd_index(args)
    out = capsys.readouterr().out
    rows = [line.lower() for line in out.splitlines() if "ignore_patterns" in line]
    assert any("removed" in row and " 1 " in row for row in rows), out


def test_settings_that_cannot_be_read_remove_nothing(repo, index):
    repo.settings(f"[cgh]\nmax_file_size_kb = 2000\n{EXTRA}include_dirs = ['inc']\n")
    repo.write("big.py", BIG)
    repo.write("inc/i.py")
    repo.write("../sib/s.py")
    repo.ignored = {"inc/i.py"}
    repo.commit()
    indexer.index_repo(repo.root)
    before = repo.held()
    assert before == {"a/m.py", "big.py", "inc/i.py", "../sib/s.py"}
    repo.settings("[cgh\n")
    index(repo.root)
    assert repo.held() == before


@pytest.mark.parametrize("how", ["committed", "ignored"])
def test_a_file_git_no_longer_lists_leaves(repo, index, how):
    path = repo.write("gone.py")
    repo.commit()
    indexer.index_repo(repo.root)
    assert "gone.py" in repo.held()
    if how == "committed":
        path.unlink()
    else:
        repo.ignored = {"gone.py"}
    repo.commit()
    stats = index(repo.root)
    assert repo.held() == {"a/m.py"}
    assert _in_search(repo.root) == ["a/m.py"]
    assert stats["deleted_count"] == 1


@pytest.mark.parametrize("name", ["dist/m.py", ".github/ci.yml"])
def test_a_tracked_file_indexed_alone_in_an_ignored_folder_leaves(repo, index, name):
    path = repo.write(name, "a: 1\n" if name.endswith("yml") else "def g(): pass\n")
    repo.commit()
    indexer.index_repo(repo.root)
    indexer.index_file(path, repo.root)  # what a hook does after a commit
    assert name in repo.held()
    index(repo.root)
    assert repo.held() == {"a/m.py"}


def test_a_file_deleted_but_still_listed_stays_until_the_commit(repo, index):
    path = repo.write("gone.py")
    repo.commit()
    indexer.index_repo(repo.root)
    path.unlink()
    assert index(repo.root)["errors"] == 0
    assert repo.held() == {"a/m.py", "gone.py"}


def test_a_walk_of_the_folders_removes_nothing(repo):
    """Only the list of git says that a file is gone."""
    path = repo.write("gone.py")
    repo.commit()
    indexer.index_repo(repo.root)
    path.unlink()
    repo.commit()
    indexer.index_repo(repo.root, method="os_walk")
    assert repo.held() == {"a/m.py", "gone.py"}


# ---------------------------------------------------------------------------
# What can not be read for a moment
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("listing", ["fails", "empty"])
def test_a_list_git_does_not_give_removes_nothing(repo, index, listing, capsys):
    from cgh.cli.commands_index import _print_index_summary

    repo.write("new.py")
    repo.untracked = {"new.py"}
    repo.commit()
    _print_index_summary(indexer.index_repo(repo.root))
    assert "git" not in capsys.readouterr().out.replace("git_ls_files", "")
    repo.listing = listing
    stats = index(repo.root)
    assert repo.held() == {"a/m.py", "new.py"}
    assert stats["git_list_unread"] is True
    _print_index_summary(stats)
    said = " ".join(capsys.readouterr().out.split())
    assert "git did not list the files" in said
    assert "no file was removed" in said


def test_a_full_pass_that_loses_git_on_the_way_says_so(repo, monkeypatch):
    """git lists the files to read, then fails when asked which ones are gone."""
    path = repo.write("gone.py")
    repo.commit()
    indexer.index_repo(repo.root)
    path.unlink()
    repo.commit()
    run, lists = subprocess.run, []

    def once(cmd, *args, **kwargs):
        if cmd[:2] == ["git", "ls-files"]:
            repo.listing = "fails" if lists else ""
            lists.append(cmd)
        return run(cmd, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", once)
    stats = indexer.index_repo(repo.root)
    if len(lists) > 1:
        assert repo.held() == {"a/m.py", "gone.py"}
        assert stats.get("git_list_unread") is True
    else:
        assert repo.held() == {"a/m.py"}


def test_an_incremental_pass_without_the_list_of_git_brings_in_no_ignored_file(repo):
    """A walk of the folders would: it does not know .gitignore."""
    repo.write("local.py")
    repo.ignored = {"local.py"}
    repo.commit()
    indexer.index_repo(repo.root)
    repo.listing = "fails"
    stats = indexer.incremental_reindex(repo.root)
    assert repo.held() == {"a/m.py"}
    assert (stats["mode"], stats["errors"]) == ("incremental", 0)
    assert stats["git_list_unread"] is True


def test_a_name_that_is_not_utf8_changes_nothing_for_the_others(repo, index):
    repo.write("local.py")
    repo.commit()
    indexer.index_repo(repo.root)
    repo.ignored = {"local.py"}
    repo.commit()
    # What a byte that is not UTF-8 becomes when the list is read.
    repo.committed["caf\ufffd.py"] = "0" * 40
    assert index(repo.root)["errors"] == 0
    assert repo.held() == {"a/m.py"}


@needs_modes
def test_a_forced_file_that_cannot_be_reached_is_not_a_deleted_one(repo, index):
    path = repo.write("out/x.py")
    repo.ignored = {"out/x.py"}
    indexer.index_repo(repo.root)
    _force(repo.root, str(path))
    path.parent.chmod(0)
    try:
        index(repo.root)
        assert repo.held() == {"a/m.py", "out/x.py"}
    finally:
        path.parent.chmod(0o755)
    path.unlink()
    index(repo.root)
    assert repo.held() == {"a/m.py"}


@needs_modes
@pytest.mark.parametrize("mode", [0, 0o300])
@pytest.mark.parametrize("tracked", [False, True])
def test_a_folder_that_cannot_be_read_keeps_its_files(repo, index, mode, tracked):
    path = repo.write("b/deep/new.py")
    if not tracked:
        repo.untracked = {"b/deep/new.py"}
    repo.commit()
    indexer.index_repo(repo.root)
    folder = path.parent.parent
    before = folder.stat().st_mode & 0o777
    folder.chmod(mode)
    try:
        index(repo.root)
        assert repo.held() == {"a/m.py", "b/deep/new.py"}
    finally:
        folder.chmod(before)


@needs_modes
def test_an_importer_that_cannot_be_reached_does_not_stop_the_pass(repo, index):
    """A new name for the default export has its importers read again. The file
    also imports from the folder that can not be read."""
    text = "import { g } from './b/y'\nexport default function first() {}\n"
    repo.write("x.js", text)
    path = repo.write("b/y.js", "import f from '../x'\nexport const g = () => f()\n")
    repo.commit()
    indexer.index_repo(repo.root)
    rows = get_connection(repo.root).find_neighbors(
        "IMPORTS", dst_key=str(repo.root / "x.js"), return_src=["path"]
    )
    assert str(path) in {row["src_path"] for row in rows}
    repo.write("x.js", text.replace("first", "second"))
    repo.commit()
    path.parent.chmod(0)
    try:
        stats = index(repo.root)
        assert repo.held() == {"a/m.py", "x.js", "b/y.js"}
        assert repo.functions() == {"f", "second", "g"}
        assert stats["errors"] == 1  # the importer, still to be read again
    finally:
        path.parent.chmod(0o755)
    assert index(repo.root)["errors"] == 0
    assert repo.functions() == {"f", "second", "g"}


# ---------------------------------------------------------------------------
# extra_dirs
# ---------------------------------------------------------------------------


@pytest.fixture
def beside(repo) -> _Repo:
    """A repository with two files in a folder of extra_dirs."""
    repo.settings(f"[cgh]\n{EXTRA}")
    repo.write("../sib/s.py", "def kept(): pass\n")
    repo.write("../sib/t.py", "def other(): pass\n")
    indexer.index_repo(repo.root)
    assert repo.held() == {"a/m.py", "../sib/s.py", "../sib/t.py"}
    return repo


def test_the_files_of_extra_dirs_are_followed(beside, index):
    index(beside.root)
    assert beside.held() == {"a/m.py", "../sib/s.py", "../sib/t.py"}
    changed = beside.write("../sib/s.py", "def edited(): pass\n")
    os.utime(changed, (1_900_000_000, 1_900_000_000))
    beside.write("../sib/new.py", "def added(): pass\n")
    (beside.root.parent / "sib" / "t.py").unlink()
    index(beside.root)
    assert beside.held() == {"a/m.py", "../sib/s.py", "../sib/new.py"}
    assert beside.functions() == {"f", "edited", "added"}


DECLARED = [
    pytest.param("extra_dirs", "../sib", id="extra"),
    pytest.param("include_dirs", "../sib", id="include-beside"),
    pytest.param("include_dirs", "inc", id="include-below"),
]


def _declared(repo: _Repo, key: str, folder: str) -> set[str]:
    """Index a folder of the settings that git does not list."""
    repo.settings(f'[cgh]\n{key} = ["{folder}"]\n')
    names = {f"{folder}/s.py", f"{folder}/t.py"}
    for name in names:
        repo.write(name)
    repo.ignored = names
    indexer.index_repo(repo.root)
    assert repo.held() == {"a/m.py", *names}
    return repo.held()


@pytest.mark.parametrize("state", ["absent", "empty", "unreadable"])
@pytest.mark.parametrize(("key", "name"), DECLARED)
def test_a_folder_not_mounted_for_a_moment_keeps_its_files(
    repo, index, state, key, name
):
    before = _declared(repo, key, name)
    folder = Path(os.path.normpath(repo.root / name))
    if state == "unreadable":
        if os.name == "nt" or os.geteuid() == 0:
            pytest.skip("file modes deny nothing on Windows or to root")
        folder.chmod(0)
    else:
        folder.rename(repo.root.parent / "away")
        if state == "empty":
            folder.mkdir()  # what a mount point looks like
    try:
        index(repo.root)
        assert repo.held() == before
    finally:
        if state == "unreadable":
            folder.chmod(0o755)


@needs_modes
@pytest.mark.parametrize(
    ("key", "name"),
    [
        pytest.param("extra_dirs", "../far/sib", id="extra"),
        pytest.param("include_dirs", "../far/sib", id="include-beside"),
        pytest.param("include_dirs", "far/sib", id="include-below"),
    ],
)
def test_a_folder_below_one_that_cannot_be_read_keeps_its_files(repo, index, key, name):
    before = _declared(repo, key, name)
    above = Path(os.path.normpath(repo.root / name)).parent
    above.chmod(0)
    try:
        stats = index(repo.root)
        assert repo.held() == before
        assert stats["errors"] == 0
    finally:
        above.chmod(0o755)


@pytest.mark.parametrize(("key", "name"), DECLARED)
def test_a_file_deleted_from_a_folder_of_the_settings_leaves(repo, index, key, name):
    before = _declared(repo, key, name)
    (repo.root / name / "t.py").unlink()
    index(repo.root)
    assert repo.held() == before - {f"{name}/t.py"}


@pytest.mark.parametrize(("key", "name"), DECLARED)
def test_a_folder_taken_out_of_the_settings_leaves(repo, index, key, name):
    _declared(repo, key, name)
    repo.settings("[cgh]\n")
    index(repo.root)
    assert repo.held() == {"a/m.py"}


def test_a_link_to_a_folder_not_mounted_keeps_its_files(repo, index):
    """The files are stored where the link leads, so without the link nothing
    says which folder of the settings they came from."""
    repo.write("../sib/s.py")
    link = repo.root.parent / "link"
    try:
        link.symlink_to(repo.root.parent / "sib", target_is_directory=True)
    except OSError:
        pytest.skip("no symbolic link here")
    repo.settings('[cgh]\nextra_dirs = ["../link"]\n')
    indexer.index_repo(repo.root)
    assert repo.held() == {"a/m.py", "../sib/s.py"}
    link.unlink()
    index(repo.root)
    assert repo.held() == {"a/m.py", "../sib/s.py"}


# ---------------------------------------------------------------------------
# With the real git
# ---------------------------------------------------------------------------


@pytest.fixture
def real_git(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git not on PATH")
    root = tmp_path.resolve() / "ws"
    (root / ".cgh").mkdir(parents=True)
    _write(root, {".gitignore": ".cgh/\n", "a/m.py": "def f(): pass\n"})
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

    def run(*args: str) -> None:
        subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "-c",
                "user.email=t@t",
                "-c",
                "user.name=t",
                *args,
            ],
            check=True,
            capture_output=True,
            env=env,
        )

    run("init", "-q")
    run("add", "-A")
    run("commit", "-q", "-m", "first")
    repo = _Repo(root)
    repo.git = run
    return repo


def test_with_git_both_passes_hold_the_same_files(real_git, index):
    real_git.settings(f"[cgh]\n{EXTRA}")
    indexer.index_repo(real_git.root)
    real_git.write("../sib/s.py")
    for name in ("été.py", "dist/m.py", ".github/ci.yml", "gone.py"):
        real_git.write(name, "a: 1\n" if name.endswith("yml") else "def g(): pass\n")
    real_git.write("big.py", BIG)
    real_git.git("add", "-A")
    real_git.git("commit", "-q", "-m", "second")
    index(real_git.root)
    assert real_git.held() == {"a/m.py", "../sib/s.py", "été.py", "gone.py"}
    real_git.git("rm", "-q", "gone.py")
    real_git.write("staged.py")
    real_git.git("add", "staged.py")
    real_git.write("à côté.py")
    index(real_git.root)
    expected = {"a/m.py", "../sib/s.py", "été.py", "staged.py", "à côté.py"}
    assert real_git.held() == expected


@needs_modes
def test_with_git_an_unreadable_folder_keeps_its_untracked_files(real_git, index):
    path = real_git.write("b/new.py")
    indexer.index_repo(real_git.root)
    path.parent.chmod(0)
    try:
        index(real_git.root)
        assert real_git.held() == {"a/m.py", "b/new.py"}
    finally:
        path.parent.chmod(0o755)


@pytest.mark.parametrize("method", ["auto", "git_diff"])
@pytest.mark.parametrize("existing", [True, False])
@pytest.mark.parametrize("head", [True, False])
def test_full_scan_without_git_list(real_git, monkeypatch, method, existing, head):
    repo = real_git
    repo.write("été.py")
    repo.git("add", "été.py")
    repo.git("commit", "-qm", "accent")
    repo.write("local.py")
    if existing:
        indexer.index_repo(repo.root)
    repo.write(".gitignore", ".cgh/\nignored.py\n")
    repo.write("ignored.py")
    monkeypatch.setattr(indexer, "_git_names", lambda root: None)
    if not head:
        monkeypatch.setattr(scan_meta, "git_tree_blob_shas", lambda root: None)
    if not existing and not head:
        with pytest.raises(RuntimeError, match="--method os_walk"):
            indexer.index_repo(repo.root, method=method)
        return
    stats = indexer.index_repo(repo.root, method=method)
    assert repo.held() == {"a/m.py", "été.py"} | ({"local.py"} if existing else set())
    assert stats["git_list_unread"]


def test_unreadable_checkout_preserves_foreign_index(real_git, monkeypatch):
    indexer.index_repo(real_git.root)
    monkeypatch.setattr(indexer, "_foreign_root", lambda root: "old -> new")
    monkeypatch.setattr(indexer, "_git_names", lambda root: None)
    monkeypatch.setattr(scan_meta, "git_tree_blob_shas", lambda root: None)
    with pytest.raises(RuntimeError, match="--method os_walk"):
        indexer.index_repo(real_git.root)
    assert real_git.held() == {"a/m.py"}
