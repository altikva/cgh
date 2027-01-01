# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2027-01-01
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2027 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: What the watcher does with the answer of git, and without one.
#              A file git ignores never enters the index. When git says nothing,
#              a file of the index is read again and a new one waits. git is
#              asked only about the files it can judge. The tests named
#              "real_git" run it; in the others a stand-in answers.

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from watchdog.events import FileModifiedEvent

from cgh import indexer
from cgh.state import watcher
from tests.test_state.test_watcher_location import (  # noqa: F401
    _apart,
    _functions,
    _link,
    _start,
    _write,
)

_RUN = subprocess.run


@pytest.fixture
def base(tmp_path) -> Path:
    return tmp_path.resolve() / "base"


class _Git:
    """Answers `git check-ignore` as git does: it stops with 128 on the first
    path it cannot judge. Any other command finds no git."""

    def __init__(self, monkeypatch) -> None:
        self.ignored: set[str] = set()
        self.refused: set[str] = set()
        self.fails: int | Exception | None = None
        self.asked: list[list[str]] = []
        monkeypatch.setattr(subprocess, "run", self)

    def __call__(self, cmd, **kwargs):
        if cmd[:2] != ["git", "check-ignore"]:
            raise FileNotFoundError("only check-ignore is played here")
        as_bytes = kwargs["input"].encode(
            kwargs.get("encoding") or "utf-8", kwargs.get("errors") or "strict"
        )
        paths = [os.fsdecode(p) for p in as_bytes.split(b"\0") if p]
        self.asked.append(paths)
        if isinstance(self.fails, Exception):
            raise self.fails
        if self.fails:
            return subprocess.CompletedProcess(cmd, self.fails, "", "fatal: no")
        out = ""
        for path in paths:
            if path in self.refused:
                return subprocess.CompletedProcess(cmd, 128, out, "fatal: path")
            if path in self.ignored:
                out += path + "\0"
        return subprocess.CompletedProcess(cmd, 0 if out else 1, out, "")


@pytest.fixture
def git(monkeypatch) -> _Git:
    return _Git(monkeypatch)


@pytest.fixture
def warned(monkeypatch) -> list[str]:
    said: list[str] = []
    monkeypatch.setattr(watcher._log, "warning", lambda text, *a: said.append(text % a))
    return said


def _project(root: Path, *extra_dirs: str, git: bool = True) -> Path:
    """A repository whose index holds known.py."""
    listed = ", ".join(f'"{d}"' for d in extra_dirs)
    config = f"[cgh]\nextra_dirs = [{listed}]\n"
    _write(root, {"known.py": "def old(): pass\n", ".cgh/config.toml": config})
    if git:
        (root / ".git").mkdir()
    indexer.index_file(root / "known.py", root)
    return root


def _save(handler: watcher._CghHandler, files: dict[Path, str]) -> None:
    """Save several files at once, each with the one function it is given."""
    for path, name in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"def {name}(): pass\n", encoding="utf-8")
        later = path.stat().st_mtime + 10
        os.utime(path, (later, later))
    _flush(handler, *files)


def _flush(handler: watcher._CghHandler, *paths: Path) -> None:
    for path in paths:
        handler.on_modified(FileModifiedEvent(str(path)))
        if handler._batch_timer is not None:
            handler._batch_timer.cancel()
    handler._flush()


FAILURES = {
    "missing": FileNotFoundError("no git"),
    "slow": subprocess.TimeoutExpired("git", 5),
    "denied": PermissionError("git"),
    "code 128": 128,
    "code 2": 2,
}


# ---------------------------------------------------------------------------
# No answer
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("failure", FAILURES)
def test_without_an_answer_a_known_file_is_read_and_a_new_one_waits(
    base, git, warned, failure
):
    root = _project(base / "repo")
    handler = _start(root)
    git.fails = FAILURES[failure]
    _save(handler, {root / "known.py": "read_again", root / "new.py": "fresh"})
    assert _functions(root) == {"read_again"}
    assert watcher._GIT_IGNORE_CACHE == {}
    assert len(warned) == 1

    git.fails = None
    _flush(handler, root / "new.py")
    assert _functions(root) == {"read_again", "fresh"}
    assert len(warned) == 1


def test_an_answer_is_kept(base, git):
    root = _project(base / "repo")
    git.ignored = {str(root / "secret.py")}
    handler = _start(root)
    for _ in range(2):
        _save(handler, {root / "new.py": "fresh", root / "secret.py": "secret"})
    assert _functions(root) == {"old", "fresh"}
    assert len(git.asked) == 1


def test_a_file_that_waited_enters_at_the_next_index(base, git, monkeypatch):
    """The full index, and the one a running server makes for `cgh index`."""
    root = _project(base / "repo")
    handler = _start(root)
    git.fails = 128
    _save(handler, {root / "new.py": "fresh"})
    assert _functions(root) == {"old"}
    names = ["known.py", "new.py"]
    monkeypatch.setattr(indexer, "_git_names", lambda root: names)
    indexer.index_repo(root)
    assert _functions(root) == {"old", "fresh"}

    _save(handler, {root / "later.py": "later"})
    assert _functions(root) == {"old", "fresh"}
    names.append("later.py")
    indexer.incremental_reindex(root)
    assert _functions(root) == {"old", "fresh", "later"}


def test_without_git_nor_index_every_file_waits(base, git, monkeypatch):
    root = _project(base / "repo")
    handler = _start(root)
    git.fails = 128
    taken: list[str] = []

    def no_index(root):
        raise RuntimeError("the graph is held by another process")

    monkeypatch.setattr(indexer, "get_connection", no_index)
    monkeypatch.setattr(watcher, "index_file", lambda p, root: taken.append(p))
    _save(handler, {root / "known.py": "read_again", root / "new.py": "fresh"})
    assert taken == []


def test_the_target_of_an_import_is_not_a_known_file(base, git):
    """The graph has a node for it, and nothing of its content."""
    root = _project(base / "repo")
    conn = indexer.get_connection(root)
    conn.upsert_node("File", "path", str(root / "new.py"), {"lang": "python"})
    git.fails = 128
    _save(_start(root), {root / "new.py": "fresh"})
    assert _functions(root) == {"old"}


# ---------------------------------------------------------------------------
# No repository
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("failure", ["missing", "code 128"])
def test_a_folder_without_a_repository_is_watched_as_before(base, git, warned, failure):
    root = _project(base / "repo", git=False)
    handler = _start(root)
    git.fails = FAILURES[failure]
    _save(handler, {root / "known.py": "read_again", root / "new.py": "fresh"})
    assert _functions(root) == {"read_again", "fresh"}
    assert warned == []


def test_a_repository_that_starts_above_the_root_counts(base, git):
    (base / ".git").mkdir(parents=True)
    root = _project(base / "repo", git=False)
    git.fails = 128
    _save(_start(root), {root / "new.py": "fresh"})
    assert _functions(root) == {"old"}


def test_a_folder_that_cannot_be_read_may_be_a_repository(base, git, monkeypatch):
    """Nothing tells whether it has a .git, so the failure of git stands."""
    root = _project(base / "repo", git=False)
    monkeypatch.setattr(watcher, "_on_disk", lambda path: None)
    git.fails = 128
    _save(_start(root), {root / "known.py": "read_again", root / "new.py": "fresh"})
    assert _functions(root) == {"read_again"}


# ---------------------------------------------------------------------------
# What git is asked
# ---------------------------------------------------------------------------


def test_a_file_outside_the_repository_is_not_sent_to_git(base, git):
    root = _project(base / "repo", "../lib")
    _write(base / "lib", {"m.py": ""})
    outside = base / "lib" / "m.py"
    git.refused = {str(outside)}
    git.ignored = {str(root / "secret.py")}
    files = {outside: "lib", root / "secret.py": "secret", root / "new.py": "fresh"}
    _save(_start(root), files)
    assert _functions(root) == {"old", "lib", "fresh"}
    assert git.asked == [[str(root / "new.py"), str(root / "secret.py")]]


@pytest.mark.parametrize("given", ["real", "link"])
@pytest.mark.parametrize("extra", ["gen", "build/gen"])
def test_an_extra_dir_inside_the_repository_is_taken_though_ignored(
    base, git, extra, given
):
    """As a full index does: the settings name it. The system names the real
    path in its events, when the root is given through a link too."""
    real = base / "repo"
    _write(real, {f"{extra}/m.py": ""})
    root = {"real": real, "link": _link(base / "link", real)}[given]
    _project(root, extra)
    git.ignored = {str(p / extra / "m.py") for p in (real, root)}
    _save(_start(root), {real / extra / "m.py": "generated"})
    assert _functions(root) == {"old", "generated"}
    assert git.asked == []


def test_a_root_given_through_a_link_is_judged_by_git(base, git):
    real = base / "repo"
    _write(real, {"secret.py": ""})
    root = _project(_link(base / "link", real))
    git.ignored = {str(root / "secret.py")}
    _save(_start(root), {real / "secret.py": "secret", real / "new.py": "fresh"})
    assert _functions(root) == {"old", "fresh"}


def test_an_extra_dir_that_holds_the_repository_leaves_it_to_git(base, git):
    root = _project(base / "repo", "..")
    git.ignored = {str(root / "secret.py")}
    _save(_start(root), {root / "secret.py": "secret", base / "beside.py": "beside"})
    assert _functions(root) == {"old", "beside"}
    assert git.asked == [[str(root / "secret.py")]]


def test_cghignore_and_the_folders_left_out_come_before_git(base, git):
    root = _project(base / "repo")
    _write(root, {".cghignore": "left.py\n"})
    git.fails = 128
    left = [root / "left.py", root / "node_modules" / "m.py", root / ".work" / "m.py"]
    _save(_start(root), dict.fromkeys(left, "left"))
    assert _functions(root) == {"old"}
    assert git.asked == []


# ---------------------------------------------------------------------------
# Paths that make git stop
# ---------------------------------------------------------------------------


def _with_submodule(root: Path, git: _Git) -> Path:
    _write(root, {"sub/.git": "gitdir: elsewhere\n", "sub/in.py": "def in_(): pass\n"})
    indexer.index_file(root / "sub" / "in.py", root)
    git.refused = {str(root / "sub" / "in.py"), str(root / "sub" / "new.py")}
    return root / "sub"


def test_a_submodule_does_not_take_the_answer_from_the_others(base, git, warned):
    root = _project(base / "repo")
    sub = _with_submodule(root, git)
    git.ignored = {str(root / "zz.py")}
    files = {
        sub / "in.py": "sub_read_again",
        sub / "new.py": "sub_fresh",
        root / "new.py": "fresh",
        root / "zz.py": "secret",
    }
    _save(_start(root), files)
    assert _functions(root) == {"old", "sub_read_again", "fresh"}
    assert len(git.asked) == 2
    assert git.asked[1] == [str(root / "new.py"), str(root / "zz.py")]
    assert warned == []


def test_work_in_a_submodule_alone_says_nothing(base, git, warned):
    root = _project(base / "repo")
    sub = _with_submodule(root, git)
    handler = _start(root)
    for name in ("first", "second"):
        _save(handler, {sub / "in.py": name})
        assert _functions(root) == {"old", name}
    assert warned == []


def test_git_that_fails_twice_answers_nothing(base, git, warned):
    """The second request is the last, and nothing of it is kept."""
    root = _project(base / "repo")
    sub = _with_submodule(root, git)
    git.refused.add(str(root / "new.py"))
    files = {
        sub / "in.py": "sub_read_again",
        root / "a.py": "before",
        root / "known.py": "read_again",
        root / "new.py": "fresh",
    }
    _save(_start(root), files)
    assert _functions(root) == {"sub_read_again", "read_again"}
    assert len(git.asked) == 2
    assert watcher._GIT_IGNORE_CACHE == {}
    assert len(warned) == 1


def test_git_is_not_asked_twice_when_it_is_slow(base, git):
    root = _project(base / "repo")
    sub = _with_submodule(root, git)
    git.fails = FAILURES["slow"]
    _save(_start(root), {sub / "in.py": "sub_read_again", root / "new.py": "fresh"})
    assert _functions(root) == {"old", "sub_read_again"}
    assert len(git.asked) == 1


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------


def test_a_name_that_is_not_text_does_not_stop_the_batch(base, git):
    """Its bytes reach git as they are on the disk. The event is enough: some
    systems refuse to create such a file."""
    root = _project(base / "repo")
    handler = _start(root)
    _write(root, {"new.py": "def fresh(): pass\n"})
    _flush(handler, root / "caf\udce9.py", root / "new.py")
    assert _functions(root) == {"old", "fresh"}


def test_a_name_that_no_encoding_takes_raises_nothing(base, git):
    root = _project(base / "repo")
    _flush(_start(root), root / "half\ud800.py")
    assert _functions(root) == {"old"}


# ---------------------------------------------------------------------------
# The real git
# ---------------------------------------------------------------------------


@pytest.fixture
def real_git(base, monkeypatch) -> Path:
    """A repository of its own that ignores secret.py and été.py."""
    monkeypatch.setattr(subprocess, "run", _RUN)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE"):
        monkeypatch.delenv(name, raising=False)
    root = base / "repo"
    _write(root, {".gitignore": "secret.py\nété.py\ngen/\n"})
    _run(root, "init", "-q")
    return root


def _run(root: Path, *args: str) -> None:
    _RUN(["git", "-C", str(root), *args], check=True, capture_output=True)


def test_one_batch_with_the_real_git(base, real_git):
    """An ignored file, a tracked one and one of extra_dirs."""
    root = _project(real_git, "../lib", git=False)
    _run(root, "add", "known.py")
    _write(base / "lib", {"m.py": ""})
    files = {
        root / "secret.py": "secret",
        root / "known.py": "read_again",
        base / "lib" / "m.py": "lib",
    }
    _save(_start(root), files)
    assert _functions(root) == {"read_again", "lib"}


def test_a_name_that_is_not_ascii_with_the_real_git(real_git):
    root = _project(real_git, git=False)
    _save(_start(root), {root / "été.py": "summer", root / "hôte.py": "host"})
    assert _functions(root) == {"old", "host"}


def test_a_submodule_and_a_link_with_the_real_git(base, real_git):
    root = _project(real_git, git=False)
    _write(root, {"sub/.git": "gitdir: elsewhere\n"})
    _run(root, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},sub")
    _write(base / "aside", {"m.py": ""})
    link = _link(root / "link", base / "aside")
    files = {
        link / "m.py": "behind_link",
        root / "new.py": "fresh",
        root / "secret.py": "secret",
        root / "sub" / "m.py": "in_sub",
    }
    _save(_start(root), files)
    assert _functions(root) == {"old", "fresh"}


def test_an_ignored_extra_dir_with_the_real_git(real_git):
    """The full index takes it, and the watcher follows."""
    _write(real_git, {"gen/m.py": "def generated(): pass\n"})
    root = _project(real_git, "gen", git=False)
    indexer.index_repo(root)
    assert _functions(root) == {"old", "generated"}
    _save(_start(root), {root / "gen" / "m.py": "again", root / "gen" / "n.py": "new"})
    assert _functions(root) == {"old", "again", "new"}
