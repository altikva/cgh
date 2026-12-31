# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Where a repository is stored does not change what the watcher
#              takes: a file is judged by its path below the repository, or
#              below the directory of extra_dirs that holds it, and goes into
#              the index under the path a full index writes. The events are
#              handed over by the tests: no observer and no program is started.

from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path

import pytest
from watchdog.events import FileModifiedEvent

from cgh import indexer
from cgh.core.db import get_connection
from cgh.state import deferred_scan, watcher
from tests.test_indexer.test_cghignore_follow import _forget, _write, needs_modes

PLACES = ["plain", "build", "dist", "venv", ".work"]
FILES = {
    name: "def f(): pass\n"
    for name in ("m.py", "dist/a.py", "node_modules/a.py", ".hidden/a.py")
}


class _Observer:
    """Keeps what it is asked to watch, and starts nothing."""

    def __init__(self) -> None:
        self.watched: list[str] = []

    def schedule(self, handler, path, recursive=False) -> None:
        self.watched.append(path)

    def start(self) -> None:
        pass


@pytest.fixture(autouse=True)
def _apart(tmp_path, monkeypatch):
    """A home of its own, no scanner, no program, no timer that fires."""

    def absent(*args, **kwargs):
        raise FileNotFoundError("no program is started in this test")

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr("cgh.core.config.GLOBAL_DIR", home / ".cgh")
    monkeypatch.setattr(deferred_scan, "_SUSPENDED", threading.Event())
    monkeypatch.setattr(indexer, "_run_scanners", lambda *a, **k: None)
    monkeypatch.setattr(subprocess, "run", absent)
    monkeypatch.setattr(watcher, "Observer", _Observer)
    monkeypatch.setattr(watcher, "_active_observer", None)
    monkeypatch.setattr(watcher, "_active_handler", None)
    monkeypatch.setattr(watcher, "_DEBOUNCE", 600)
    monkeypatch.setattr(watcher, "_GIT_IGNORE_CACHE", {})
    monkeypatch.setattr(watcher, "_GIT_IGNORE_CACHE_TS", time.time())
    _forget()
    yield
    _forget()


@pytest.fixture
def base(tmp_path) -> Path:
    return tmp_path.resolve() / "base"


def _repo(root: Path, *extra_dirs: str) -> Path:
    listed = ", ".join(f'"{d}"' for d in extra_dirs)
    config = f"[cgh]\nextra_dirs = [{listed}]\n"
    _write(root, {**FILES, ".mcp.json": "{}\n", ".cgh/config.toml": config})
    return root


def _start(root: Path) -> watcher._CghHandler:
    watcher.start_watcher(root)
    return watcher._active_handler


def _taken(handler: watcher._CghHandler, path: Path) -> list[str]:
    """What waits to be indexed once ``path`` was saved."""
    handler.on_modified(FileModifiedEvent(str(path)))
    if handler._batch_timer is not None:
        handler._batch_timer.cancel()
    waiting = sorted(handler._pending)
    handler._pending.clear()
    return waiting


def _save(handler: watcher._CghHandler, path: Path, text: str) -> None:
    """Change a file, and play the whole chain on it at once."""
    path.write_text(text, encoding="utf-8")
    later = time.time() + 10
    os.utime(path, (later, later))
    handler.on_modified(FileModifiedEvent(str(path)))
    if handler._batch_timer is not None:
        handler._batch_timer.cancel()
    handler._flush()


def _held(root: Path) -> list[str]:
    rows = get_connection(root).list_node_fields("File", ["path"])
    return sorted(path for (path,) in rows)


def _functions(root: Path) -> set[str]:
    rows = get_connection(root).list_node_fields("Function", ["name"])
    return {name for (name,) in rows}


def _link(link: Path, target: Path) -> Path:
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f"no symbolic link here: {exc}")
    return link


# ---------------------------------------------------------------------------
# Where the repository is
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("name", ["m.py", ".mcp.json"])
def test_a_saved_file_is_taken_wherever_the_repository_is(base, place, name):
    root = _repo(base / place / "repo")
    assert _taken(_start(root), root / name) == [str(root / name)]


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize("name", ["dist/a.py", "node_modules/a.py", ".hidden/a.py"])
def test_the_folders_left_out_inside_the_repository_stay_out(base, place, name):
    root = _repo(base / place / "repo")
    assert _taken(_start(root), root / name) == []


@pytest.mark.parametrize("place", PLACES)
def test_a_changed_file_is_found_in_the_index(base, place):
    root = _repo(base / place / "repo")
    indexer.index_repo(root)
    before = _held(root)
    _save(_start(root), root / "m.py", "def added(): pass\n")
    assert _functions(root) == {"added"}
    assert _held(root) == before


# ---------------------------------------------------------------------------
# extra_dirs
# ---------------------------------------------------------------------------


def test_an_extra_dir_below_a_hidden_folder_is_watched(base):
    root = _repo(base / "plain" / "repo", "../../.shared/lib")
    lib = base / ".shared" / "lib"
    _write(lib, FILES)
    handler = _start(root)
    assert _taken(handler, lib / "m.py") == [str(lib / "m.py")]
    assert _taken(handler, lib / "dist" / "a.py") == []
    assert _taken(handler, lib / ".hidden" / "a.py") == []


def test_a_file_of_no_declared_directory_is_not_taken(base):
    root = _repo(base / "plain" / "repo", "../lib")
    _write(base / "plain", {"lib/m.py": "", "lib2/m.py": "", "m.py": ""})
    handler = _start(root)
    assert _taken(handler, base / "plain" / "lib2" / "m.py") == []
    assert _taken(handler, base / "plain" / "m.py") == []
    assert _taken(handler, root / "m.py") == [str(root / "m.py")]


def test_an_extra_dir_inside_a_folder_left_out_is_watched(base):
    root = _repo(base / "plain" / "repo", "build/gen")
    _write(root, {"build/gen/m.py": "def g(): pass\n", "build/other.py": ""})
    indexer.index_repo(root)
    inside = str(root / "build" / "gen" / "m.py")
    assert inside in _held(root)
    handler = _start(root)
    assert _taken(handler, Path(inside)) == [inside]
    assert _taken(handler, root / "build" / "other.py") == []


@pytest.mark.parametrize("place", PLACES)
def test_an_extra_dir_that_holds_the_repository_opens_nothing_in_it(base, place):
    root = _repo(base / place / "repo", "..")
    _write(root.parent, {"n.py": "", "dist/a.py": ""})
    handler = _start(root)
    assert _taken(handler, root / "dist" / "a.py") == []
    assert _taken(handler, root / ".hidden" / "a.py") == []
    assert _taken(handler, root.parent / "dist" / "a.py") == []
    assert _taken(handler, root / "m.py") == [str(root / "m.py")]
    assert _taken(handler, root.parent / "n.py") == [str(root.parent / "n.py")]


def test_a_missing_extra_dir_does_not_hide_the_next_one(base):
    root = _repo(base / "plain" / "repo", "../gone", "../lib")
    lib = base / "plain" / "lib"
    _write(lib, FILES)
    handler = _start(root)
    assert str(lib) in watcher._active_observer.watched
    assert _taken(handler, root / "m.py") == [str(root / "m.py")]


@needs_modes
@pytest.mark.parametrize("name", ["locked", "locked/in"])
def test_an_extra_dir_that_cannot_be_read_does_not_hide_the_next_one(base, name):
    root = _repo(base / "plain" / "repo", f"../{name}", "../lib")
    locked, lib = base / "plain" / "locked", base / "plain" / "lib"
    _write(locked, {"in/m.py": ""})
    _write(lib, FILES)
    before = locked.stat().st_mode & 0o777
    locked.chmod(0)
    try:
        _start(root)
        watched = watcher._active_observer.watched
        assert str(lib) in watched
        assert str(base / "plain" / name) not in watched
    finally:
        locked.chmod(before)


def test_a_changed_file_of_an_extra_dir_is_no_error(base, monkeypatch):
    root = _repo(base / "plain" / "repo", "../lib")
    lib = base / "plain" / "lib"
    _write(lib, {"m.py": "def g(): pass\n"})
    indexer.index_repo(root)
    before = _held(root)
    logged: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "cgh.state.activity.log",
        lambda root, event, text="": logged.append((event, text)),
    )
    _save(_start(root), lib / "m.py", "def added(): pass\n")
    assert "added" in _functions(root)
    assert _held(root) == before
    assert logged == [("reindex", str(lib / "m.py"))]


# ---------------------------------------------------------------------------
# Symbolic links
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("place", ["plain", ".work"])
@pytest.mark.parametrize("event", ["real", "link"])
@pytest.mark.parametrize("given", ["real", "link"])
def test_a_link_to_the_repository_gives_the_same_answer(base, place, given, event):
    real = _repo(base / place / "repo")
    paths = {"real": real, "link": _link(base / "link", real)}
    handler = _start(paths[given])
    expected = [str(paths[given] / "m.py")]
    assert _taken(handler, paths[event] / "m.py") == expected
    assert _taken(handler, paths[event] / "dist" / "a.py") == []
    assert _taken(handler, paths[event] / ".hidden" / "a.py") == []


@pytest.mark.parametrize("event", ["real", "link"])
@pytest.mark.parametrize("given", ["real", "link"])
def test_a_file_reached_through_a_link_is_in_the_index_once(base, given, event):
    """What `cgh watch --root <given>` does after its first index."""
    real = _repo(base / "plain" / "repo")
    paths = {"real": real, "link": _link(base / "link", real)}
    root = paths[given]
    indexer.index_repo(root)
    before = _held(root)
    assert str(root / "m.py") in before
    _save(_start(root), paths[event] / "m.py", "def added(): pass\n")
    assert _held(root) == before
    assert _functions(root) == {"added"}


@pytest.mark.parametrize("event", ["real", "link"])
@pytest.mark.parametrize("given", ["real", "link"])
def test_a_file_of_a_federated_subrepo_is_left_to_its_own_index(base, given, event):
    real = _repo(base / "plain" / "repo")
    config = '[cgh]\nsubrepos = ["sub"]\n'
    _write(real, {"sub/m.py": "", "sub2/m.py": "", ".cgh/config.toml": config})
    paths = {"real": real, "link": _link(base / "link", real)}
    handler = _start(paths[given])
    assert _taken(handler, paths[event] / "sub" / "m.py") == []
    beside = str(paths[given] / "sub2" / "m.py")
    assert _taken(handler, paths[event] / "sub2" / "m.py") == [beside]


# ---------------------------------------------------------------------------
# Cost
# ---------------------------------------------------------------------------


def test_an_event_does_not_ask_the_disk_about_its_path(base, monkeypatch):
    """It runs in the watcher thread, for every event. The .cghignore check,
    which asks for the date of its own file, is left aside."""
    root = _repo(base / "plain" / "repo", "../lib")
    _write(base / "plain" / "lib", FILES)
    handler = _start(root)
    asked: list[str] = []

    def counted(real):
        def call(path, *args, **kwargs):
            asked.append(str(path))
            return real(path, *args, **kwargs)

        return call

    monkeypatch.setattr(watcher, "_is_cghignored", lambda *a: False)
    for name in ("stat", "lstat"):
        monkeypatch.setattr(os, name, counted(getattr(os, name)))
    monkeypatch.setattr(os.path, "realpath", counted(os.path.realpath))
    for path in (root / "m.py", root / "dist" / "a.py", root.parent / "lib" / "m.py"):
        handler._cheap_ignore(str(path))
    assert asked == []
    (root / "m.py").resolve()
    assert asked  # the count does see a path that is resolved
