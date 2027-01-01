# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2025-04-11
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2025 ALTIKVA."
# __contributors__ = ["jndjama (Joy Ndjama)"]
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# __maintainer__ = "jndjama (Joy Ndjama)"
# __email__ = "joy.ndjama@altikva.com"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Watchdog-based file watcher.  Triggers incremental re-indexing
#              when source files are created or modified.  Debounced to 300 ms
#              to avoid double-firing on editor write patterns.
#
#              Ignore chain: _IGNORE_DIRS -> .cghignore -> git check-ignore (batched)

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from collections.abc import Iterable
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from cgh.analysis.federation import child_paths_to_skip, is_under_any
from cgh.core.config import state_dir_for
from cgh.core.utils import quiet_subprocess_kwargs
from cgh.indexer import (
    _indexed_files,
    _is_cghignored,
    _on_disk,
    _rel_or_abs,
    index_at_once,
    index_file,
    skipped_path_parts,
)
from cgh.parsers import is_supported

_log = logging.getLogger(__name__)

# Debounce window in seconds
_DEBOUNCE = 0.3

# Cache git-ignored status to avoid subprocess per file
_GIT_IGNORE_CACHE: dict[str, bool] = {}
_GIT_IGNORE_CACHE_TTL = 60  # seconds
_GIT_IGNORE_CACHE_TS: float = 0


class _CghHandler(FileSystemEventHandler):
    """Event handler with batched scheduling: paths accumulate in one
    pending set, a single debounce timer flushes them together, and the
    git-ignore check runs ONCE per flush over every uncached path
    (`git check-ignore --stdin -z`) instead of once per file. On a busy
    monorepo this turns dozens of git processes per burst into one."""

    def __init__(self, repo_root: Path, extra_dirs: Iterable[Path] = ()) -> None:
        super().__init__()
        self._root = repo_root
        # Each watched directory as a full index writes it, and as the system
        # may name it in an event when a symbolic link leads there.
        self._dirs = [(d, {d, d.resolve()}) for d in (repo_root, *extra_dirs)]
        # The directories of extra_dirs below the root, written as its files are.
        root, *extra = (d.resolve() for d, _ in self._dirs)
        self._apart = [
            repo_root / d.relative_to(root)
            for d in extra
            if d != root and d.is_relative_to(root)
        ]
        self._pending: set[str] = set()
        self._batch_timer: threading.Timer | None = None
        self._lock = threading.Lock()
        # Cached at startup. Federation membership rarely changes mid-session;
        # restart the owner if the user runs `cgh federate add`.
        self._subrepos: list[Path] = child_paths_to_skip(repo_root)

    def _places(self, p: Path) -> list[tuple[Path, Path]]:
        """The watched directories that hold ``p``, each with the path below."""
        return [
            (d, p.relative_to(name))
            for d, names in self._dirs
            for name in names
            if p.is_relative_to(name)
        ]

    def _index_path(self, path: str) -> Path | None:
        """The path a full index gives this file, or None when it is left out.
        The zero-subprocess part of the ignore chain, safe to run in the
        watchdog event thread."""
        p = Path(path)

        # 1. Unsupported extension
        if not is_supported(p):
            return None

        # 2. Hardcoded ignored dirs and dot-names (MCP client configs kept),
        # below the watched directory only: where it is stored does not count.
        # The disk is asked only for a path that is under none of them.
        places = self._places(p) or self._places(
            Path(os.path.realpath(p.parent), p.name)
        )
        kept = (d / rel for d, rel in places if not skipped_path_parts(rel.parts))
        found = next(kept, None)

        # 3. .cghignore (fast, in-memory)
        if found is None or _is_cghignored(found, self._root):
            return None

        # 4. Federated subrepo, owned by its own index
        if self._subrepos and is_under_any(found, self._subrepos):
            return None
        return found

    def _cheap_ignore(self, path: str) -> bool:
        return self._index_path(path) is None

    def _judged_by_git(self, path: str) -> bool:
        """False outside the repository, and in a directory of extra_dirs: a
        full index takes its files even where git ignores them. One that holds
        the repository leaves the files of the repository to git."""
        p = Path(path)
        return p.is_relative_to(self._root) and not any(
            map(p.is_relative_to, self._apart)
        )

    def _in_repository(self) -> bool:
        """Whether the root is in a git repository, asked to the disk. git says
        "not a git repository" for a broken one too, and may be missing."""
        root = self._root.resolve()
        return any(_on_disk(d / ".git") is not False for d in (root, *root.parents))

    def _out_of_reach(self, path: str) -> bool:
        """Whether a symbolic link or another checkout, such as a submodule,
        is between the root and the file. git stops on such a path."""
        folders = list(Path(path).relative_to(self._root).parents)[:-1]
        return any(
            os.path.islink(self._root / d) or os.path.lexists(self._root / d / ".git")
            for d in folders
        )

    def _git_ignored_batch(
        self, paths: list[str], again: bool = True
    ) -> dict[str, bool]:
        """{path: ignored} for the ``paths`` git gave an answer on, from one
        `git check-ignore --stdin -z`. Exit code 1 means none ignored; anything
        above 1 is an error. One path out of reach is enough for it, so git is
        asked a second and last time without those.

        A path left out of the answer may be ignored, so a new file must not be
        indexed on it. It is not lost: the next `cgh index` lists the files
        again and takes it, in a running server too."""
        code = None
        try:
            result = subprocess.run(
                ["git", "check-ignore", "-z", "--stdin"],
                input="\0".join(paths) + "\0",
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="surrogateescape",
                cwd=str(self._root),
                timeout=5,
                **quiet_subprocess_kwargs(),
            )
            code = result.returncode
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass
        if code in (0, 1):
            ignored = set(result.stdout.split("\0"))
            return {p: p in ignored for p in paths}
        if not self._in_repository():
            return dict.fromkeys(paths, False)
        if again and code is not None:
            rest = [p for p in paths if not self._out_of_reach(p)]
            if len(rest) < len(paths):
                return self._git_ignored_batch(rest, again=False) if rest else {}
        _log.warning("no answer from git: new files wait for the next cgh index")
        return {}

    def _known(self) -> set[str]:
        """The files the index holds, or none when it cannot be read."""
        try:
            return set(_indexed_files(self._root))
        except Exception as exc:
            _log.warning("the index cannot be read: %s", exc)
            return set()

    def _resolve_gitignored(self, paths: list[str]) -> dict[str, bool]:
        """Cached batch resolution of git-ignore status: True for a file to
        leave. Only an answer is cached. Without one, a file of the index may be
        read again and a new one is left."""
        global _GIT_IGNORE_CACHE, _GIT_IGNORE_CACHE_TS

        now = time.time()
        if now - _GIT_IGNORE_CACHE_TS > _GIT_IGNORE_CACHE_TTL:
            _GIT_IGNORE_CACHE.clear()
            _GIT_IGNORE_CACHE_TS = now

        unknown = [p for p in paths if p not in _GIT_IGNORE_CACHE]
        asked = [p for p in unknown if self._judged_by_git(p)]
        _GIT_IGNORE_CACHE.update(dict.fromkeys(set(unknown) - set(asked), False))
        if asked:
            _GIT_IGNORE_CACHE.update(self._git_ignored_batch(asked))
        answers = {p: _GIT_IGNORE_CACHE.get(p) for p in paths}
        known = self._known() if None in answers.values() else set()
        return {p: p not in known if a is None else a for p, a in answers.items()}

    def _schedule(self, path: str) -> None:
        found = self._index_path(path)
        if found is None:
            return
        with self._lock:
            self._pending.add(str(found))
            if self._batch_timer is not None:
                self._batch_timer.cancel()
            self._batch_timer = threading.Timer(_DEBOUNCE, self._flush)
            self._batch_timer.start()

    def _flush(self) -> None:
        with self._lock:
            batch = sorted(self._pending)
            self._pending.clear()
            self._batch_timer = None
        if not batch:
            return
        gitignored = self._resolve_gitignored(batch)
        batch = [path for path in batch if not gitignored.get(path, False)]
        if not self._reindex_at_once(batch):
            for path in batch:
                self._reindex(path)
        self._maybe_release_lock()

    def _maybe_release_lock(self) -> None:
        """Idle release: with no MCP proxy attached, nothing can have a
        tool call in flight, so drop the cached write connection and give
        the graph file lock back, a federated parent's read-only fan-out
        needs it. Reopened lazily on the next index or tool call. The
        parent-<pid> markers that keep an auto-started child alive do not
        count: they never issue tool calls."""
        try:
            from cgh.state.ipc import mcp_workers

            if mcp_workers(self._root):
                return
            from cgh.core.db import reset_connection

            reset_connection()
        except Exception:
            pass

    def _reindex_at_once(self, batch: list[str]) -> bool:
        from cgh.state.activity import log as _activity_log

        try:
            done = index_at_once(self._root, len(batch))
        except Exception as exc:
            _log.error("error on %s files: %s", len(batch), exc)
            _activity_log(self._root, "error", f"{len(batch)} files: {exc}")
            return False
        if done:
            _log.info("+ %s files", len(batch))
        return done

    def _reindex(self, path: str) -> None:
        from cgh.state.activity import log as _activity_log

        try:
            ok = index_file(path, self._root)
            if ok:
                rel = _rel_or_abs(Path(path), self._root)
                _log.info("+ %s", rel)
                _activity_log(self._root, "reindex", rel)
        except Exception as exc:
            _log.error("error %s: %s", path, exc)
            _activity_log(self._root, "error", f"{path}: {exc}")
            self._heal(exc)

    def _heal(self, exc: Exception) -> None:
        """A fatal graph error poisons the shared connection, so every MCP
        call after it would fail until the owner restarts. Rebuild now."""
        from cgh.indexer import rebuild_corrupt_graph

        try:
            if rebuild_corrupt_graph(self._root, exc) is not None:
                _log.warning("graph was corrupt, rebuilt from source")
        except Exception as heal_exc:
            _log.error("graph rebuild failed: %s", heal_exc)

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._schedule(event.src_path)

    def on_modified(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._schedule(event.src_path)

    def on_moved(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._schedule(event.dest_path)


# Module-level handles so MCP tools can hot-extend the watcher to new dirs
_active_observer: Observer | None = None
_active_handler: _CghHandler | None = None


class _AuxRescanHandler(FileSystemEventHandler):
    """
    Debounced handler that triggers a folder-level rescan callback on
    any .md change. Used for the memory dir and the plans dir, we
    re-scan the entire (small) folder instead of tracking per-file state.
    """

    def __init__(self, repo_root: Path, label: str, scan_fn) -> None:
        super().__init__()
        self._root = repo_root
        self._label = label
        self._scan_fn = scan_fn
        self._timer: threading.Timer | None = None
        self._lock = threading.Lock()

    def _schedule(self, path: str) -> None:
        if not path.endswith(".md"):
            return
        with self._lock:
            if self._timer:
                self._timer.cancel()
            self._timer = threading.Timer(_DEBOUNCE * 3, self._rescan)
            self._timer.start()

    def _rescan(self) -> None:
        try:
            stats = self._scan_fn(self._root)
            _log.info(
                "%s rescan: indexed=%s removed=%s",
                self._label,
                stats.get("indexed", 0),
                stats.get("removed", 0),
            )
        except Exception as exc:
            _log.error("%s rescan error: %s", self._label, exc)

    def on_created(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._schedule(event.src_path)

    def on_modified(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._schedule(event.src_path)

    def on_deleted(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._schedule(event.src_path)

    def on_moved(self, event: FileSystemEvent) -> None:
        if not event.is_directory:
            self._schedule(event.dest_path)


def start_watcher(repo_root: str | Path) -> Observer:
    """
    Start a background file watcher for `repo_root`.
    Returns the Observer so the caller can stop it with observer.stop().
    Also watches extra_dirs, the Claude Code memory dir, and the plans dir.
    """
    global _active_observer, _active_handler

    root = Path(repo_root).resolve()
    observer = Observer()

    # Also watch extra_dirs from config
    extra_paths: list[Path] = []
    try:
        import tomllib

        cfg = state_dir_for(root) / "config.toml"
        if cfg.exists():
            with open(cfg, "rb") as f:
                data = tomllib.load(f)
            for rel in data.get("cgh", {}).get("extra_dirs", []):
                p = (root / rel).resolve()
                if os.path.isdir(p) and os.access(p, os.R_OK):
                    extra_paths.append(p)
    except Exception:
        pass

    # The root as it was given: a full index writes its paths that way
    handler = _CghHandler(Path(repo_root), extra_paths)
    for p in (root, *extra_paths):
        observer.schedule(handler, str(p), recursive=True)

    # Memory + plans dirs (auto-discovered; env / config-overridable)
    from cgh.claude_state.memory import scan_memory_dir
    from cgh.claude_state.plans import scan_plan_dir
    from cgh.core.config import memory_dir, plans_dir

    aux_targets: list[tuple[Path, str, object]] = []
    try:
        mdir = memory_dir(root)
        if mdir.exists() and mdir.is_dir():
            aux_targets.append((mdir, "memory", scan_memory_dir))
    except Exception:
        pass
    try:
        pdir = plans_dir(root)
        if pdir.exists() and pdir.is_dir():
            aux_targets.append((pdir, "plans", scan_plan_dir))
    except Exception:
        pass

    for path, label, scan_fn in aux_targets:
        aux_handler = _AuxRescanHandler(root, label, scan_fn)
        observer.schedule(aux_handler, str(path), recursive=False)

    observer.start()
    _log.info("watching %s", root)
    for p in extra_paths:
        _log.info("watching %s (extra_dir)", p)
    for path, label, _ in aux_targets:
        _log.info("watching %s (%s)", path, label)

    _active_observer = observer
    _active_handler = handler
    return observer


def watch_forever(repo_root: str | Path) -> None:
    """Block forever, watching for changes.  Ctrl-C to stop."""
    observer = start_watcher(repo_root)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        observer.stop()
    observer.join()
