# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2027-01-01
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2027 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: The first index of a repo on several cores. Each worker process
#              indexes batches of files into small SQLite graphs, the indexer
#              puts these together in the order of the files, then the workers
#              link the calls over the whole. What a worker could not do is left
#              to the indexer, which does it as if there were none.
#
#              The workers are started as commands, not with multiprocessing:
#              it would import the program of the caller again, and cgh also
#              runs inside other programs.
#
#              A worker reads one JSON request per line and answers in JSON
#              lines. The files they share are in a private temporary folder,
#              removed at the end.

from __future__ import annotations

import contextlib
import json
import os
import pickle
import queue
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from cgh.core.db_sqlite import SQLiteGraphDB
from cgh.core.utils import quiet_subprocess_kwargs

# How many processes, 1 for none. By default it depends on the machine and on
# how much there is to read.
WORKERS_VARIABLE = "CGH_INDEX_WORKERS"
_MAX_WORKERS = 8
# Starting the workers costs about what reading this takes.
_WORTH_BYTES = 500_000
_MEMORY_EACH = 750_000_000
# Batches per worker: the last ones to end wait less for each other.
_BATCHES_EACH = 4
# Function names linked in one request.
_NAMES_PER_REQUEST = 1000

_SYMBOLS = (
    "CREATE TABLE worker_symbol (sym_id, kind, name, file_path, start_line, "
    "end_line, docstring)"
)
_DECLARED = (
    "CREATE TABLE worker_declared (module, path, mtime_ns, size, file, "
    "PRIMARY KEY (module, path))"
)


def worker_count(files: list[Path]) -> int:
    """How many processes should index ``files``, 1 when they would not help."""
    asked = os.environ.get(WORKERS_VARIABLE, "").strip()
    if asked.isdigit() and int(asked) > 0:
        return min(int(asked), max(1, len(files)))
    try:
        cores = len(os.sched_getaffinity(0))
    except AttributeError:  # not on macOS nor Windows
        cores = os.cpu_count() or 1
    count = min(cores, _MAX_WORKERS)
    with contextlib.suppress(AttributeError, ValueError, OSError):
        memory = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
        count = min(count, memory // _MEMORY_EACH)
    if count < 2 or sum(map(_size, files)) < _WORTH_BYTES:
        return 1
    return count


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _batches(files: list[tuple[str, str | None]], count: int) -> list[list]:
    """``files`` cut in about ``count`` runs that take as long to read."""
    # A small file is not free: a parse, a dozen rows.
    weights = [_size(Path(path)) + 2000 for path, _ in files]
    share = sum(weights) / count
    out: list[list] = [[]]
    filled = 0.0
    for file, weight in zip(files, weights, strict=True):
        if out[-1] and filled + weight / 2 > share * len(out):
            out.append([])
        out[-1].append(file)
        filled += weight
    return out


def _added(graph: SQLiteGraphDB, shard: Path) -> bool:
    try:
        graph.add_shard(str(shard))
    except sqlite3.Error as exc:
        print(f"[cgh] index of a worker not read: {exc}", file=sys.stderr, flush=True)
        return False
    return True


class Workers:
    """The processes of one first index."""

    def __init__(
        self, root: Path, count: int, scanners: list[str], plugins: bool
    ) -> None:
        self._folder = Path(tempfile.mkdtemp(prefix="cgh-index-"))
        self._processes: list[subprocess.Popen] = []
        if getattr(sys, "frozen", False):
            command = [sys.executable, "_index_worker"]
        else:
            # -P: the working folder may be the repo, and a json.py in it must
            # not be imported.
            command = [sys.executable, "-P", "-m", "cgh.index_workers"]
        said = json.dumps({"plugins": plugins, "scanners": scanners})
        command += [str(root), str(self._folder), said]
        try:
            for _ in range(count):
                self._processes.append(
                    subprocess.Popen(
                        command,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        encoding="utf-8",
                        **quiet_subprocess_kwargs(),
                    )
                )
        except OSError:
            self.close()
            raise

    def close(self) -> None:
        self._end()
        shutil.rmtree(self._folder, ignore_errors=True)

    def _end(self) -> None:
        for process in self._processes:
            process.kill()
        for process in self._processes:
            process.wait()
            for pipe in (process.stdin, process.stdout):
                with contextlib.suppress(OSError):
                    pipe.close()
        self._processes = []

    def _ask(self, requests: list[dict]) -> Iterator[tuple[int, dict | None]]:
        """Share the requests out. Yields (which one, its answer) as they come,
        with None when the worker could not."""
        waiting = deque(enumerate(requests))
        answers: queue.SimpleQueue[tuple[int, dict | None]] = queue.SimpleQueue()

        def serve(process: subprocess.Popen) -> None:
            while True:
                try:
                    at, request = waiting.popleft()
                except IndexError:
                    return
                try:
                    process.stdin.write(json.dumps(request) + "\n")
                    process.stdin.flush()
                    answers.put((at, json.loads(process.stdout.readline())))
                except (OSError, ValueError):  # it ended
                    answers.put((at, None))
                    return

        threads = [
            threading.Thread(target=serve, args=(process,), daemon=True)
            for process in self._processes
        ]
        for thread in threads:
            thread.start()
        left = len(requests)
        try:
            while left:
                alive = any(thread.is_alive() for thread in threads)
                try:
                    answer = answers.get(timeout=0.2 if alive else 0)
                except queue.Empty:
                    if not alive:  # no worker is left for the other requests
                        return
                    continue
                left -= 1
                yield answer
        finally:
            if left:
                # Stopped halfway: an answer that comes later would be taken for
                # that of another request.
                self._end()

    def index(
        self,
        graph: SQLiteGraphDB,
        files: list[tuple[str, str | None]],
        on_batch: Callable[[list[tuple[str, bool]], dict, sqlite3.Connection], None],
    ) -> set[str]:
        """Index ``files``, each with its git blob, into the empty ``graph``.
        Returns those done. ``on_batch`` gets them as the graph does, in their
        order: (file, whether it was indexed), what the worker answered, and the
        database of the batch."""
        batches = _batches(files, len(self._processes) * _BATCHES_EACH)
        requests = [
            {"index": batch, "to": f"{at}.db"} for at, batch in enumerate(batches)
        ]
        done: set[str] = set()
        ended: dict[int, dict | None] = {}
        following = 0
        with (
            graph.filled_from_shards(),
            contextlib.closing(self._ask(requests)) as answers,
        ):
            for at, answer in answers:
                ended[at] = answer
                while following in ended:
                    answer = ended.pop(following)
                    path = self._folder / f"{following}.db"
                    if answer is not None and _added(graph, path):
                        names = [file for file, _ in batches[following]]
                        done.update(names)
                        results = list(zip(names, answer["ok"], strict=True))
                        batch = sqlite3.connect(path)
                        try:
                            on_batch(results, answer, batch)
                        finally:
                            batch.close()
                    following += 1
        return done

    def link(self, graph: SQLiteGraphDB, names: list[str]) -> list[str]:
        """Link the calls of these names. Returns the names still to link."""
        if not self._processes:
            return names
        whole = self._folder / "graph.db"
        graph.copy_to(str(whole))
        step = _NAMES_PER_REQUEST
        rounds = [names[at : at + step] for at in range(0, len(names), step)]
        left = dict(enumerate(rounds))
        seen: set[tuple[str, ...]] = set()
        for at, answer in self._ask([{"link": chunk} for chunk in rounds]):
            if answer is None:
                continue
            graph.ensure_edges("CALLS", [tuple(edge) for edge in answer["calls"]])
            # Two rounds may have read the same file for the same caller.
            refs = [r for r in map(tuple, answer["refs"]) if r not in seen]
            seen.update(refs)
            graph.add_name_refs(refs)
            del left[at]
        return [name for chunk in left.values() for name in chunk]


# ---------------------------------------------------------------------------
# In the worker
# ---------------------------------------------------------------------------


def _declaration_modules() -> dict[str, Any]:
    """The modules that remember what each file declares."""
    from cgh.analysis import go_types
    from cgh.parsers import js_types, python_types

    return {"go": go_types, "js": js_types, "python": python_types}


class _Declared(dict):
    """What the files declare, read from the batches when it is asked for."""

    def __init__(self, module: str, batches: list[sqlite3.Connection]) -> None:
        super().__init__()
        self._where = {
            path: (batch, module)
            for batch in batches
            for (path,) in batch.execute(
                "SELECT path FROM worker_declared WHERE module = ?", [module]
            )
        }

    def get(self, path, default=None):
        if path not in self and path in self._where:
            batch, module = self._where.pop(path)
            mtime_ns, size, file = batch.execute(
                "SELECT mtime_ns, size, file FROM worker_declared "
                "WHERE module = ? AND path = ?",
                [module, path],
            ).fetchone()
            # Written by another worker of this index, in a folder that only
            # this user can write to.
            self[path] = (mtime_ns, size, pickle.loads(file))  # noqa: S301
        return super().get(path, default)


class _NewLinks(SQLiteGraphDB):
    """The whole graph, read only: keeps apart the links to add to it."""

    def __init__(self, path: str) -> None:
        super().__init__(path, read_only=True)
        self.calls: list[tuple] = []
        self.refs: list[tuple] = []

    def ensure_edges(self, edge_type: str, rows: list[tuple]) -> None:
        if edge_type != "CALLS":
            raise ValueError(edge_type)
        self.calls += rows

    def add_name_refs(self, rows: list[tuple[str, str, str, str, str]]) -> None:
        self.refs += rows


class _Worker:
    def __init__(self, root: Path, folder: Path) -> None:
        from cgh.core.config import load_config

        self._root = root
        self._folder = folder
        self._cfg = load_config(root)
        self._links: _NewLinks | None = None
        self._types = None

    def index(self, files: list[tuple[str, str | None]], to: str) -> dict:
        from cgh import indexer

        for module in _declaration_modules().values():
            module._READ.clear()
        graph = SQLiteGraphDB("")
        try:
            with indexer.batch_of_first_index(self._root, graph) as (symbols, found):
                ok = [
                    indexer.index_in_batch(path, self._root, blob, self._cfg)
                    for path, blob in files
                ]
            graph.raw.execute(_SYMBOLS)
            graph.raw.executemany(
                "INSERT INTO worker_symbol VALUES (?, ?, ?, ?, ?, ?, ?)", symbols
            )
            mine = {path for path, _ in files}
            graph.raw.execute(_DECLARED)
            graph.raw.executemany(
                "INSERT INTO worker_declared VALUES (?, ?, ?, ?, ?)",
                [
                    (name, path, *stat, pickle.dumps(file, pickle.HIGHEST_PROTOCOL))
                    for name, module in _declaration_modules().items()
                    for path, (*stat, file) in module._READ.items()
                    if path in mine  # not those it only imports
                ],
            )
            graph.copy_to(str(self._folder / to))
        finally:
            graph.close()
        return {"ok": ok, "counts": indexer.take_import_counts(), "found": found}

    def link(self, names: list[str]) -> dict:
        from cgh import indexer

        if self._links is None:
            batches = [
                sqlite3.connect(path) for path in sorted(self._folder.glob("[0-9]*.db"))
            ]
            for name, module in _declaration_modules().items():
                module._READ = _Declared(name, batches)
            self._links = _NewLinks(str(self._folder / "graph.db"))
            self._types = indexer.types_of(self._root)
        links = self._links
        links.calls, links.refs = [], []
        indexer.link_names(links, self._root, names, self._types)
        return {"calls": sorted(set(links.calls)), "refs": links.refs}


def main(args: list[str]) -> None:
    """Serve requests until the indexer closes its end."""
    import signal
    import traceback

    # Ctrl+C reaches every process of the terminal: the indexer ends this one.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    root, folder, said = args
    asked = json.loads(said)
    # Only the answers go out: whatever else prints goes to the error output.
    out = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    sys.stdout = sys.stderr

    if asked["plugins"]:
        from cgh.plugins import load_plugins

        load_plugins(root)
    from cgh.indexer import scanner_names

    if scanner_names() != asked["scanners"]:
        # Registered by the program that runs cgh: this process has not got them.
        sys.exit("[cgh] this index needs the scanners of its own process")
    from cgh.imports.resolver import imports_looked_up_once

    worker = _Worker(Path(root), Path(folder))
    with imports_looked_up_once():
        for line in sys.stdin.buffer:
            request = json.loads(line)
            try:
                if "index" in request:
                    answer = worker.index(request["index"], request["to"])
                else:
                    answer = worker.link(request["link"])
            except Exception:
                traceback.print_exc()
                answer = None
            try:
                out.write(json.dumps(answer) + "\n")
                out.flush()
            except OSError:  # the indexer was killed
                os._exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
