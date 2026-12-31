# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-27
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Meaning side of knowledge_search. Compares a query with the
#              repo's notes through a multilingual model and adds the few
#              closest ones after those the words found: a word hit never
#              loses its place. It is on when the model is already cached on
#              this machine, unless CGH_KNOWLEDGE_SEMANTIC turns it off: nothing
#              is ever downloaded.
#              A note longer than the model reads is cut in pieces, and its
#              best piece counts. Vectors are computed at search time and kept
#              in knowledge_vec, redone when a note's text or the model
#              changes. The model runs in its own process (core/embedder.py),
#              started by the first search that uses it: a machine without the
#              model pays nothing. A search waits BUDGET_SECONDS at most and
#              otherwise answers by words; the next one carries on where this
#              one stopped. Meaning is used only once
#              every note searched has a vector: a half-encoded store would
#              favour whichever notes happen to be done. All database access uses
#              a private connection with a short busy timeout, so a second
#              server on the same store is never held up.

from __future__ import annotations

import hashlib
import importlib.util
import logging
import os
import sqlite3
import textwrap
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cgh.core.embedder import Embedder

_log = logging.getLogger(__name__)

ENV_VAR = "CGH_KNOWLEDGE_SEMANTIC"

# Lowest similarity at which a note is close enough, chosen on one half of the
# invented questions and confirmed on the other (measure_knowledge_recall.py).
MEASURED_THRESHOLD = 0.64
# The threshold when nothing is set. The model costs about 750 MB of memory while
# notes are searched, a choice the user makes by downloading it. None would keep
# meaning off.
DEFAULT_THRESHOLD: float | None = MEASURED_THRESHOLD

# The longest a search waits for the model before answering by words.
BUDGET_SECONDS = 2.0

# Most notes meaning adds after those the words found.
MAX_EXTRA = 3

# Notes encoded between two looks at the clock.
_BATCH = 8
# The model reads 128 tokens: about this many characters of a body next to the
# title. A body longer than _MAX_PIECES pieces is cut there.
_PIECE_CHARS = 280
_MAX_PIECES = 20
# How long a vector write waits for another process before giving up.
_WRITE_TIMEOUT = 0.2

_CREATE = (
    "CREATE TABLE IF NOT EXISTS knowledge_vec ("
    "entry_id INTEGER PRIMARY KEY, model TEXT NOT NULL, "
    "text_hash TEXT NOT NULL, vector BLOB NOT NULL)"
)

# One model job at a time in this process.
_BUSY = threading.Lock()
_embedder: Embedder | None = None
_load_failed = False
_warned = False  # said once that the model is missing
# Vectors the store refused (read-only, or locked by another process), kept so
# they are not computed again: (db, entry id) -> (model, text hash, vector).
_unsaved: dict[tuple[str, int], tuple[str, str, bytes]] = {}


def threshold() -> float | None:
    """The similarity threshold in force, None when meaning search is off.
    CGH_KNOWLEDGE_SEMANTIC overrides the default: "on" takes the measured
    threshold, a number between 0 and 1 its own, anything else turns it off."""
    raw = os.environ.get(ENV_VAR, "").strip()
    if not raw:
        return DEFAULT_THRESHOLD
    if raw.lower() == "on":
        return MEASURED_THRESHOLD
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if 0.0 < value < 1.0 else None


def model_available() -> bool:
    """Whether the neural model can be loaded without any download."""
    from cgh.core.meaning_model import cached_multilingual_model

    return (
        cached_multilingual_model() is not None
        and importlib.util.find_spec("onnxruntime") is not None
        and importlib.util.find_spec("tokenizers") is not None
    )


def note_pieces(title: str, tags: str, body: str) -> list[str]:
    """The text of a note as the model reads it, one piece at a time. Every
    piece carries the title, so the end of a long note keeps its subject."""
    pieces = textwrap.wrap(f"{tags} {body}", _PIECE_CHARS) or [""]
    return [f"{title}\n{piece}" for piece in pieces[:_MAX_PIECES]]


def reset_for_tests() -> None:
    global _embedder, _load_failed, _warned
    with _BUSY:
        if hasattr(_embedder, "close"):
            _embedder.close()
        _embedder = None
        _load_failed = _warned = False
        _unsaved.clear()


def meaning_for(
    query: str,
    *,
    repo_root: str | Path | None,
    kind: str | None = None,
    namespace: str | None = None,
) -> list[tuple[int, float]] | None:
    """(entry id, similarity) of the repo's live notes at or above the
    threshold, closest first. None when the search has to stay by words: meaning
    search off, no cached model, a load failure, or the time budget spent."""
    global _warned
    floor = threshold()
    if floor is None or _load_failed or not query.strip():
        return None
    try:
        if not model_available():
            # Without the setting, no model is the normal case: nothing to say.
            if not _warned and os.environ.get(ENV_VAR, "").strip():
                _warned = True
                _log.warning(
                    "%s is on but its model is not on this machine, so notes are "
                    'searched by words. See "Search by meaning" in docs/MEMORY.md.',
                    ENV_VAR,
                )
            return None
        deadline = time.monotonic() + BUDGET_SECONDS
        if not _BUSY.acquire(timeout=BUDGET_SECONDS):
            return None
    except Exception as exc:
        _log.debug("knowledge meaning search skipped: %s", exc)
        return None

    out: list[list[tuple[int, float]]] = []

    def _job(db: str) -> None:
        global _embedder, _load_failed
        try:
            if _embedder is None:
                try:
                    from cgh.core.embedder import MultilingualEmbedder

                    _embedder = MultilingualEmbedder()
                except Exception as exc:
                    _load_failed = True
                    _log.warning("knowledge search stays by words: %s", exc)
                    return
            ranked = _rank(db, _embedder, query, kind, namespace, deadline)
            if ranked is not None:
                out.append([(i, s) for i, s in ranked if s >= floor])
        except Exception as exc:
            _log.debug("knowledge meaning search failed: %s", exc)
        finally:
            _BUSY.release()

    try:
        from cgh.state.call_log import knowledge_db_path

        # A daemon thread: a model load that hangs must not delay the answer
        # nor keep the server from exiting.
        worker = threading.Thread(
            target=_job, args=(str(knowledge_db_path(repo_root)),), daemon=True
        )
        worker.start()
    except Exception as exc:
        _BUSY.release()
        _log.debug("knowledge meaning search skipped: %s", exc)
        return None
    worker.join(max(0.0, deadline - time.monotonic()))
    return out[0] if out else None


def _rank(
    db: str,
    embedder: Any,
    query: str,
    kind: str | None,
    namespace: str | None,
    deadline: float,
) -> list[tuple[int, float]] | None:
    """Every live note with its similarity to the query, closest first. Embeds
    the notes that have no current vector, newest first; None when the deadline
    passed with some still missing."""
    import numpy as np

    sql = "SELECT id, title, tags, body FROM knowledge WHERE superseded_by IS NULL"
    params: list = []
    if kind:
        sql += " AND kind = ?"
        params.append(kind)
    if namespace:
        sql += " AND namespace = ?"
        params.append(namespace)
    sql += " ORDER BY ts DESC, id DESC"

    conn = sqlite3.connect(db, timeout=_WRITE_TIMEOUT)
    try:
        notes = conn.execute(sql, params).fetchall()
        stored = _stored_vectors(conn)
        vectors: dict[int, bytes] = {}
        missing: list[tuple[int, str, list[str]]] = []
        refused: list[tuple[int, str, str, bytes]] = []
        for entry_id, title, tags, body in notes:
            pieces = note_pieces(title, tags, body)
            text = "\0".join(pieces)
            digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()
            for known in (stored.get(entry_id), _unsaved.get((db, entry_id))):
                if known and known[0] == embedder.model and known[1] == digest:
                    vectors[entry_id] = known[2]
                    if known is not stored.get(entry_id):
                        refused.append((entry_id, *known))
                    break
            else:
                missing.append((entry_id, digest, pieces))
        if refused:
            _store(conn, db, refused)
        for start in range(0, len(missing), _BATCH):
            # At least one batch per search, so a slow machine still finishes.
            if start and time.monotonic() >= deadline:
                return None
            batch = missing[start : start + _BATCH]
            matrix = embedder.embed([p for _, _, pieces in batch for p in pieces])
            rows = []
            for entry_id, digest, pieces in batch:
                own, matrix = matrix[: len(pieces)], matrix[len(pieces) :]
                blob = np.asarray(own, "<f4").tobytes()
                rows.append((entry_id, embedder.model, digest, blob))
            vectors.update((r[0], r[3]) for r in rows)
            _store(conn, db, rows)
    finally:
        conn.close()
    if not vectors:
        return []
    asked = np.asarray(embedder.embed([query])[0], "<f4")
    scored = []
    for entry_id, blob in vectors.items():
        pieces = np.frombuffer(blob, "<f4").reshape(-1, len(asked))
        scored.append((entry_id, float((pieces @ asked).max())))
    scored.sort(key=lambda s: -s[1])  # stable: newest first on ties
    return scored


def _stored_vectors(conn: sqlite3.Connection) -> dict[int, tuple[str, str, bytes]]:
    try:
        rows = conn.execute(
            "SELECT entry_id, model, text_hash, vector FROM knowledge_vec"
        ).fetchall()
    except sqlite3.OperationalError:
        return {}  # no vector written yet
    return {r[0]: (r[1], r[2], r[3]) for r in rows}


def _store(conn: sqlite3.Connection, db: str, rows: list[tuple]) -> None:
    try:
        with conn:
            conn.execute(_CREATE)
            conn.executemany(
                "INSERT OR REPLACE INTO knowledge_vec "
                "(entry_id, model, text_hash, vector) VALUES (?, ?, ?, ?)",
                rows,
            )
        for row in rows:
            _unsaved.pop((db, row[0]), None)
    except sqlite3.Error as exc:
        _log.debug("knowledge vectors kept in memory only: %s", exc)
        for entry_id, model, digest, vector in rows:
            _unsaved[(db, entry_id)] = (model, digest, vector)


def extra_hits(
    query: str,
    found: list[dict],
    limit: int = MAX_EXTRA,
    *,
    repo_root: str | Path | None,
    kind: str | None = None,
    namespace: str | None = None,
) -> list[dict]:
    """The notes closest in meaning that the words did not find, at most
    ``limit`` and MAX_EXTRA, to go after ``found``. Each carries match="meaning" and a low
    confidence. A superseded, dead end or corrected entry is never one."""
    close = meaning_for(query, repo_root=repo_root, kind=kind, namespace=namespace)
    if not close:
        return []
    from cgh.state.call_log import knowledge_live_entries

    known = {h["id"] for h in found if not h.get("scope")}
    # A shared copy of a note is the same note under another id.
    origins = {(h.get("origin_repo"), h.get("origin_id")) for h in found}
    scores = {i: s for i, s in close if i not in known}
    out: list[dict] = []
    for entry in knowledge_live_entries(list(scores), repo_root=repo_root):
        origin = (entry.get("origin_repo"), entry.get("origin_id"))
        if origin[0] and origin in origins:
            continue
        score = round(scores[entry["id"]], 4)
        out.append(entry | {"score": score, "confidence": "low", "match": "meaning"})
        if len(out) >= min(limit, MAX_EXTRA):
            break
    return out
