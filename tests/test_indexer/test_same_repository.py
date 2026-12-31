# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: A folder that is not a git repository but holds several
#              checkouts of one: the index names them, and gives the line of
#              .cghignore that keeps only one. The .git files are written by
#              hand and no program is started, except in the one test that
#              asks the real git for its layout.

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

import cgh.server as _srv
from cgh import indexer
from cgh.core.db import get_connection, reset_connection
from cgh.state import call_log, deferred_scan

needs_modes = pytest.mark.skipif(
    sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="file modes deny nothing on Windows or to root",
)
needs_pipes = pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no named pipe here")

TICKET = [{"keep": "repo", "others": ["repo-wt"], "ignore": ["repo-wt/*"]}]
TICKET_TEXT = """\
Same repository indexed 2 times: repo, repo-wt
What they share appears once per folder. To keep only repo, add to .cghignore:
  repo-wt/*
then run: cgh reset
  It stops the cgh server of this folder and rebuilds the index. Your notes stay;
  pages kept by cgh fetch, files added by cgh force-index and the activity log are lost.
"""
not_on_windows = pytest.mark.skipif(
    sys.platform == "win32", reason="not a file name on Windows"
)


def _forget() -> None:
    """Drop what the process remembers of a repo, as a new command would."""
    reset_connection()
    indexer._cghignore_cache.clear()
    indexer._fts_conns.clear()
    call_log.reset_for_tests()


@pytest.fixture
def home(tmp_path, monkeypatch) -> None:
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("USERPROFILE", str(folder))
    monkeypatch.setattr("cgh.core.config.GLOBAL_DIR", folder / ".cgh")
    monkeypatch.setattr(deferred_scan, "_SUSPENDED", threading.Event())
    _forget()
    yield
    _forget()


@pytest.fixture
def ws(tmp_path, monkeypatch, home) -> Path:
    """An empty folder, on a machine where no program can be started."""

    def absent(*args, **kwargs):
        raise FileNotFoundError("no program is started in this test")

    monkeypatch.setattr(subprocess, "run", absent)
    monkeypatch.setattr(subprocess, "Popen", absent)
    root = tmp_path / "ws"
    (root / ".cgh").mkdir(parents=True)
    return root


def _source(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "m.py").write_text("def f(): pass\n", encoding="utf-8")


def _repo(folder: Path) -> Path:
    """A main checkout. Returns its git directory."""
    _source(folder)
    (folder / ".git").mkdir()
    return folder / ".git"


def _worktree(folder: Path, git_dir: Path, name: str = "") -> Path:
    """A linked worktree of the repository at ``git_dir``."""
    _source(folder)
    entry = git_dir / "worktrees" / (name or f"wt{len(folder.parts)}-{folder.name[:9]}")
    entry.mkdir(parents=True)
    (entry / "commondir").write_text("../..\n", encoding="utf-8")
    (folder / ".git").write_text(f"gitdir: {entry}\n", encoding="utf-8")
    return entry


def _ticket(ws: Path) -> Path:
    return _worktree(ws / "repo-wt", _repo(ws / "repo"))


def _found(ws: Path, **options) -> list[dict] | None:
    return indexer.index_repo(ws, **options).get("same_repository")


def _indexed(ws: Path) -> list[str]:
    rows = get_connection(ws).list_node_fields("File", ["path"])
    return sorted(Path(p).relative_to(ws).as_posix() for (p,) in rows)


def _index(ws: Path) -> None:
    from cgh.cli.commands_index import cmd_index

    cmd_index(argparse.Namespace(root=str(ws), no_claude_state=True))


def _reset(ws: Path) -> None:
    from cgh.cli.commands_monitor import cmd_reset

    cmd_reset(
        argparse.Namespace(
            root=str(ws), yes=True, no_reindex=False, drop_extra_dirs=False
        )
    )


# ---------------------------------------------------------------------------
# What is reported
# ---------------------------------------------------------------------------


def test_a_repo_and_its_worktree_are_reported(ws):
    _ticket(ws)
    assert _found(ws) == TICKET
    assert _indexed(ws) == ["repo-wt/m.py", "repo/m.py"]


def test_the_incremental_pass_reports_them_too(ws):
    _ticket(ws)
    indexer.index_repo(ws)
    assert indexer.incremental_reindex(ws).get("same_repository") == TICKET


def test_the_find_method_reports_them_too(ws, monkeypatch):
    _ticket(ws)
    files = [ws / "repo" / "m.py", ws / "repo-wt" / "m.py"]
    monkeypatch.setattr(indexer, "_discover_find", lambda root: files)
    assert _found(ws, method="find") == TICKET


def test_a_relative_gitdir_is_followed(ws):
    entry = _ticket(ws)
    relative = os.path.relpath(entry, ws / "repo-wt")
    (ws / "repo-wt" / ".git").write_text(f"gitdir: {relative}\n", encoding="utf-8")
    assert _found(ws) == TICKET


def test_two_worktrees_without_their_repo_are_reported(ws, tmp_path):
    git_dir = _repo(tmp_path / "elsewhere")
    _worktree(ws / "b", git_dir)
    _worktree(ws / "a", git_dir)
    assert _found(ws) == [{"keep": "a", "others": ["b"], "ignore": ["b/*"]}]


def test_the_main_checkout_is_the_one_to_keep(ws):
    _worktree(ws / "a", _repo(ws / "z"))
    kept = [{"keep": "z", "others": ["a"], "ignore": ["a/*"]}]
    assert _found(ws) == kept
    assert _found(ws) == kept


def test_sources_below_the_top_of_a_checkout_count(ws):
    _ticket(ws)
    for name in ("repo", "repo-wt"):
        _source(ws / name / "src" / "deep")
        (ws / name / "m.py").unlink()
    assert _found(ws) == TICKET


def test_past_eight_folders_the_rest_is_counted(ws, capsys):
    git_dir = _repo(ws / "repo")
    for n in range(11):
        _worktree(ws / f"wt{n:02}", git_dir, name=str(n))
    shown = [f"wt{n:02}" for n in range(8)]
    _index(ws)
    assert (
        f"Same repository indexed 12 times: repo, {', '.join(shown)}, and 3 more\n"
        in (out := capsys.readouterr().out)
    )
    assert "  wt07/*\n  and 3 more\nthen run: cgh reset" in out
    assert "wt08" not in out.split("Same repository")[1]
    assert _found(ws) == [
        {
            "keep": "repo",
            "others": shown,
            "ignore": [f"{name}/*" for name in shown],
            "more": 3,
        }
    ]


# ---------------------------------------------------------------------------
# What stays silent
# ---------------------------------------------------------------------------


def test_two_unrelated_repos_are_not_reported(ws):
    _repo(ws / "one")
    _repo(ws / "two")
    assert "same_repository" not in indexer.index_repo(ws)
    assert _indexed(ws) == ["one/m.py", "two/m.py"]


def test_a_worktree_alone_is_not_reported(ws, tmp_path):
    _worktree(ws / "wt", _repo(tmp_path / "elsewhere"))
    _repo(ws / "other")
    assert "same_repository" not in indexer.index_repo(ws)
    assert _indexed(ws) == ["other/m.py", "wt/m.py"]


def test_a_submodule_is_not_reported(ws):
    module = _repo(ws / "repo") / "modules" / "lib"
    module.mkdir(parents=True)
    _source(ws / "repo" / "lib")
    (ws / "repo" / "lib" / ".git").write_text(
        "gitdir: ../.git/modules/lib\n", encoding="utf-8"
    )
    assert "same_repository" not in indexer.index_repo(ws)
    assert _indexed(ws) == ["repo/lib/m.py", "repo/m.py"]


@pytest.mark.parametrize("method", ["auto", "find"])
def test_a_declared_subrepo_is_not_reported(ws, monkeypatch, method):
    _ticket(ws)
    (ws / ".cgh" / "config.toml").write_text(
        '[cgh]\nsubrepos = ["repo-wt"]\n', encoding="utf-8"
    )
    files = [ws / "repo" / "m.py", ws / "repo-wt" / "m.py"]
    monkeypatch.setattr(indexer, "_discover_find", lambda root: files)
    assert "same_repository" not in indexer.index_repo(ws, method=method)


def test_files_listed_by_git_are_not_examined(ws, monkeypatch):
    """An ordinary repository: the folders of its files are not looked at,
    even when they would be reported elsewhere."""
    _ticket(ws)
    files = [ws / "repo" / "m.py", ws / "repo-wt" / "m.py"]
    monkeypatch.setattr(indexer, "_git_tracked_files", lambda root: files)
    stats = indexer.index_repo(ws)
    assert stats["method"] == "git_ls_files"
    assert stats["indexed"] == 2
    assert "same_repository" not in stats


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"\n",
        b"not a pointer\n",
        b"gitdir:\n",
        b"gitdir: /nowhere/at/all\n",
        b"gitdir: a\0b\n",
        b"\xff\xfe\x00\x01",
        b"gitdir: " + b"x" * 100_000,
    ],
    ids=["empty", "blank", "text", "no-target", "gone", "nul", "binary", "huge"],
)
def test_a_broken_git_file_is_left_out(ws, content):
    _ticket(ws)
    _source(ws / "twin")
    for name in ("repo-wt", "twin"):
        (ws / name / ".git").write_bytes(content)
    stats = indexer.index_repo(ws)
    assert "same_repository" not in stats
    assert (stats["indexed"], stats["errors"]) == (3, 0)


def test_worktrees_of_a_removed_repo_are_left_out(ws, tmp_path):
    entry = tmp_path / "gone" / ".git" / "worktrees" / "wt"
    for name in ("a", "b"):
        _source(ws / name)
        (ws / name / ".git").write_text(f"gitdir: {entry}\n", encoding="utf-8")
    stats = indexer.index_repo(ws)
    assert "same_repository" not in stats
    assert (stats["indexed"], stats["errors"]) == (2, 0)


@needs_modes
def test_an_unreadable_git_file_is_left_out(ws):
    _ticket(ws)
    pointer = ws / "repo-wt" / ".git"
    mode = pointer.stat().st_mode & 0o777
    pointer.chmod(0)
    try:
        stats = indexer.index_repo(ws)
    finally:
        pointer.chmod(mode)
    assert "same_repository" not in stats
    assert (stats["indexed"], stats["errors"]) == (2, 0)


@needs_pipes
@pytest.mark.parametrize("where", ["git", "commondir"])
def test_a_named_pipe_does_not_hang_the_index(ws, where):
    entry = _ticket(ws)
    pipe = ws / "repo-wt" / ".git" if where == "git" else entry / "commondir"
    pipe.unlink()
    os.mkfifo(pipe)
    answers: list[dict] = []
    worker = threading.Thread(
        target=lambda: answers.append(indexer.index_repo(ws)), daemon=True
    )
    worker.start()
    worker.join(20)
    hung = worker.is_alive()
    # Let a stuck reader go: a writer that opens then closes ends its wait.
    for _ in range(50):
        if not worker.is_alive():
            break
        try:
            os.close(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))
        except OSError:
            pass
        worker.join(0.1)
    assert not hung
    assert "same_repository" not in answers[0]


# ---------------------------------------------------------------------------
# The line to add
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("folder", "line"),
    [
        ("repo-wt", "repo-wt/*"),
        ("deep/er/repo-wt", "deep/er/repo-wt/*"),
        ("my wt", "my wt/*"),
        (" wt", "[ ]wt/*"),
        ("#wt", "[#]wt/*"),
        ("w[1]", "w[[]1]/*"),
        pytest.param("w*t", "w[*]t/*", marks=not_on_windows),
        pytest.param("w?t", "w[?]t/*", marks=not_on_windows),
        pytest.param("wt ", "wt /*", marks=not_on_windows),
    ],
)
def test_the_line_keeps_one_copy_everywhere(ws, folder, line):
    from cgh.state.watcher import _CghHandler

    _worktree(ws / folder, _repo(ws / "repo"), name="wt")
    # The same last name elsewhere, a longer name beside it, a name the
    # special characters would match: the line must reach none of them.
    neighbours = [f"other/{Path(folder).name}", f"{folder}2", "wxt", "w1"]
    for name in neighbours:
        _repo(ws / name)
    (found,) = _found(ws) or [{}]
    assert found.get("ignore") == [line]

    (ws / ".cghignore").write_text(f"{line}\n", encoding="utf-8")
    _forget()
    _reset(ws)
    kept = sorted(f"{name}/m.py" for name in [*neighbours, "repo"])
    assert _indexed(ws) == kept
    assert "same_repository" not in indexer.index_repo(ws)
    assert "same_repository" not in indexer.incremental_reindex(ws)
    assert _indexed(ws) == kept
    watcher = _CghHandler(ws)
    assert watcher._cheap_ignore(str(ws / folder / "m.py"))
    for name in [*neighbours, "repo"]:
        assert not watcher._cheap_ignore(str(ws / name / "m.py"))


@pytest.mark.parametrize(
    ("folder", "shown"),
    [("!wt", "!wt"), pytest.param("a\nb", "a\\nb", marks=not_on_windows)],
)
def test_a_folder_no_line_can_name_is_only_named(ws, capsys, folder, shown):
    _worktree(ws / folder, _repo(ws / "repo"), name="wt")
    _index(ws)
    out = capsys.readouterr().out
    assert (
        f"Same repository indexed 2 times: repo, {shown}\n"
        "What they share appears once per folder.\n"
        f"No line of .cghignore can name exactly: {shown}\n"
    ) in out
    assert "cgh reset" not in out
    assert _found(ws) == [{"keep": "repo", "others": [shown], "ignore": []}]


def test_no_line_would_drop_the_folder_to_keep(ws):
    """The repo sits inside its own worktree: leaving the worktree out would
    leave the repo out with it."""
    git_dir = _repo(ws / "wt" / "repo")
    _worktree(ws / "wt", git_dir)
    _worktree(ws / "wt2", git_dir)
    assert _found(ws) == [
        {"keep": "wt/repo", "others": ["wt", "wt2"], "ignore": ["wt2/*"]}
    ]


def test_a_reset_loses_what_the_warning_says_and_no_more(ws):
    from cgh.analysis.fetch_index import _fetched_table

    def pages() -> int:
        conn = indexer.get_fts_conn(ws)
        _fetched_table(conn)
        return conn.execute("SELECT count(*) FROM fetched_chunks").fetchone()[0]

    _source(ws)
    _source(ws / "build")
    indexer.index_repo(ws)
    indexer.index_file(ws / "build" / "m.py", ws, force=True)
    call_log.knowledge_record("kept", "still here", repo_root=ws)
    assert pages() == 0
    conn = indexer.get_fts_conn(ws)
    conn.execute(
        "INSERT INTO fetched_chunks(url, title, chunk_no, text, fetched_at)"
        " VALUES ('https://example.com', 't', 0, 'a page', 1.0)"
    )
    conn.commit()
    assert pages() == 1
    (ws / ".cgh" / "findings.db").write_bytes(b"")
    assert _indexed(ws) == ["build/m.py", "m.py"]

    _forget()
    _reset(ws)
    assert _indexed(ws) == ["m.py"]
    assert pages() == 0
    assert (ws / ".cgh" / "findings.db").exists()
    assert [n["title"] for n in call_log.knowledge_list(repo_root=ws)] == ["kept"]


# ---------------------------------------------------------------------------
# Where it is said
# ---------------------------------------------------------------------------


def test_index_prints_the_warning(ws, capsys):
    _ticket(ws)
    _index(ws)
    assert TICKET_TEXT in capsys.readouterr().out


def test_init_prints_the_warning(ws, capsys):
    from cgh.cli.commands_init import cmd_init

    _ticket(ws)
    cmd_init(
        argparse.Namespace(
            root=str(ws),
            yes=True,
            from_="",
            no_children=True,
            secure=False,
            tools="",
            hide_footprint=False,
        )
    )
    assert TICKET_TEXT in capsys.readouterr().out


def test_index_through_a_live_server_prints_the_warning(ws, capsys, monkeypatch):
    _ticket(ws)
    answer = json.loads(json.dumps(indexer.index_repo(ws)))
    monkeypatch.setattr("cgh.state.ipc.is_owner_alive", lambda root: True)
    monkeypatch.setattr("cgh.state.ipc.read_owner_port", lambda root: 1)
    monkeypatch.setattr(
        "cgh.cli.commands_monitor._ask_owner_incremental_reindex",
        lambda root, port: answer,
    )
    _index(ws)
    assert TICKET_TEXT in capsys.readouterr().out


def test_watch_prints_the_warning(ws, capsys, monkeypatch):
    from cgh.cli.commands_index import cmd_watch

    _ticket(ws)
    monkeypatch.setattr("cgh.state.watcher.watch_forever", lambda root: None)
    cmd_watch(argparse.Namespace(root=str(ws)))
    assert TICKET_TEXT in capsys.readouterr().out


def test_a_name_is_neither_styled_nor_folded(ws, capsys):
    name = "x[red]y" + "z" * 90
    _worktree(ws / name, _repo(ws / "repo"), name="wt")
    _index(ws)
    out = capsys.readouterr().out
    assert f"indexed 2 times: repo, {name}\n" in out
    assert f"\n  x[[]red]y{'z' * 90}/*\n" in out


def test_the_git_hook_and_the_watcher_print_nothing(ws, capfd):
    from cgh.cli.commands_index import cmd_reindex_hook
    from cgh.state.watcher import _CghHandler

    _ticket(ws)
    cmd_reindex_hook(argparse.Namespace(root=str(ws)))
    assert _indexed(ws) == ["repo-wt/m.py", "repo/m.py"]
    _CghHandler(ws)._reindex(str(ws / "repo-wt" / "m.py"))
    assert capfd.readouterr() == ("", "")


def test_an_ordinary_folder_prints_nothing_more(ws, capsys):
    _repo(ws / "repo")
    _index(ws)
    out = capsys.readouterr().out
    assert "Files indexed" in out
    assert "Same repository" not in out


@pytest.mark.parametrize("tool", ["scan_repo", "incremental_reindex"])
def test_the_server_answers_json_and_prints_nothing(ws, capsys, monkeypatch, tool):
    from cgh.server.tools_index import register

    tools: dict = {}

    class _Mcp:
        def tool(self):
            return lambda fn: tools.setdefault(fn.__name__, fn)

    _ticket(ws)
    monkeypatch.setattr(_srv, "_root", ws)
    register(_Mcp())
    answer = json.loads(tools[tool]())
    assert answer.get("same_repository") == TICKET
    assert capsys.readouterr().out == ""


# ---------------------------------------------------------------------------
# With the real git
# ---------------------------------------------------------------------------


def test_the_layout_git_writes_is_recognised(tmp_path, home):
    ws = tmp_path / "ws"
    ws.mkdir()

    def git(*args: str) -> None:
        who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        quiet = ["-c", "commit.gpgsign=false"]
        subprocess.run(
            ["git", *who, *quiet, *args], cwd=ws, check=True, capture_output=True
        )

    git("init", "-q", "repo")
    _source(ws / "repo")
    git("-C", "repo", "add", ".")
    git("-C", "repo", "commit", "-qm", "init")
    git("-C", "repo", "worktree", "add", "-q", "../repo-wt", "-b", "other")
    assert _found(ws) == TICKET
