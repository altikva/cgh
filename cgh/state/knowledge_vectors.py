# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-27
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Meaning side of knowledge_search. Compares a query with the
#              repo's notes through the neural embedder and hands the closest
#              ones to the word search, which merges both rankings by
#              reciprocal rank. It is off unless a similarity threshold is set
#              (DEFAULT_THRESHOLD, or CGH_KNOWLEDGE_SEMANTIC) and the model is
#              already cached on this machine: nothing is ever downloaded.
#              Vectors are computed at search time and kept in knowledge_vec,
#              redone when a note's text or the model changes. The embedder,
#              and numpy with it, is imported only when the threshold turns the
#              feature on: off costs nothing. A search waits
#              BUDGET_SECONDS at most and otherwise answers by words; the next
#              one carries on where this one stopped. Meaning is used only once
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
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cgh.core.embedder import Embedder

_log = logging.getLogger(__name__)

ENV_VAR = "CGH_KNOWLEDGE_SEMANTIC"

# Lowest cosine similarity at which a note is close enough in meaning. None
# keeps meaning search off by default: no value has been measured on the model
# yet, and an untried threshold brings unrelated notes into answers. Setting a
# measured number here turns it on for everyone who has the model cached.
DEFAULT_THRESHOLD: float | None = None

# The longest a search waits for the model before answering by words.
BUDGET_SECONDS = 2.0

# Reciprocal rank fusion: each ranking adds 1 / (RRF_K + rank) to a note.
RRF_K = 60
# Most notes the meaning ranking brings, and how many of its first ones count as
# a medium confidence match on meaning alone.
MEANING_POOL = 30
MEANING_STRONG = 3

_BATCH = 16
# The model reads about 512 tokens: more text than this is cut off anyway.
_TEXT_CHARS = 2000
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
# Vectors the store refused (read-only, or locked by another process), kept so
# they are not computed again: (db, entry id) -> (model, text hash, vector).
_unsaved: dict[tuple[str, int], tuple[str, str, bytes]] = {}


def threshold() -> float | None:
    """The similarity threshold in force, None when meaning search is off.
    CGH_KNOWLEDGE_SEMANTIC overrides the default: a number between 0 and 1
    turns it on with that threshold, anything else ("off") turns it off."""
    raw = os.environ.get(ENV_VAR, "").strip()
    if not raw:
        return DEFAULT_THRESHOLD
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if 0.0 < value < 1.0 else None


def model_available() -> bool:
    """Whether the neural model can be loaded without any download."""
    from cgh.core.embedder import cached_neural_model

    return (
        cached_neural_model() is not None
        and importlib.util.find_spec("fastembed") is not None
    )


def note_text(title: str, tags: str, body: str) -> str:
    """The text of a note as the model reads it."""
    return f"{title}\n{tags}\n{body}"[:_TEXT_CHARS]


def reset_for_tests() -> None:
    global _embedder, _load_failed
    with _BUSY:
        _embedder = None
        _load_failed = False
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
    floor = threshold()
    if floor is None or _load_failed or not query.strip():
        return None
    try:
        if not model_available():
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
                    from cgh.core.embedder import NeuralEmbedder

                    _embedder = NeuralEmbedder(local_only=True)
                except Exception as exc:
                    _load_failed = True
                    _log.warning("knowledge search stays by words: %s", exc)
                    return
            ranked = _rank(db, _embedder, query, kind, namespace, deadline)
            if ranked is not None:
                out.append([(i, s) for i, s in ranked if s >= floor][:MEANING_POOL])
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
        missing: list[tuple[int, str, str]] = []
        refused: list[tuple[int, str, str, bytes]] = []
        for entry_id, title, tags, body in notes:
            text = note_text(title, tags, body)
            digest = hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()
            for known in (stored.get(entry_id), _unsaved.get((db, entry_id))):
                if known and known[0] == embedder.model and known[1] == digest:
                    vectors[entry_id] = known[2]
                    if known is not stored.get(entry_id):
                        refused.append((entry_id, *known))
                    break
            else:
                missing.append((entry_id, digest, text))
        if refused:
            _store(conn, db, refused)
        for start in range(0, len(missing), _BATCH):
            # At least one batch per search, so a slow machine still finishes.
            if start and time.monotonic() >= deadline:
                return None
            batch = missing[start : start + _BATCH]
            matrix = embedder.embed([text for _, _, text in batch])
            rows = [
                (entry_id, embedder.model, digest, np.asarray(v, "<f4").tobytes())
                for (entry_id, digest, _), v in zip(batch, matrix, strict=True)
            ]
            vectors.update((r[0], r[3]) for r in rows)
            _store(conn, db, rows)
    finally:
        conn.close()
    if not vectors:
        return []
    ids = list(vectors)
    matrix = np.vstack([np.frombuffer(vectors[i], "<f4") for i in ids])
    scores = matrix @ np.asarray(embedder.embed([query])[0], "<f4")
    order = np.argsort(-scores, kind="stable")
    return [(ids[i], float(scores[i])) for i in order]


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


def fuse(
    by_words: list[int], by_meaning: list[int]
) -> list[tuple[int, float, int | None]]:
    """Both rankings merged by reciprocal rank: (entry id, fused score, rank in
    the meaning list or None), best first. A tie keeps the word ranking."""
    word_rank = {entry_id: i for i, entry_id in enumerate(by_words, 1)}
    meaning_rank = {entry_id: i for i, entry_id in enumerate(by_meaning, 1)}
    merged = []
    for entry_id in [*by_words, *(i for i in by_meaning if i not in word_rank)]:
        ranks = (word_rank.get(entry_id), meaning_rank.get(entry_id))
        score = sum(1.0 / (RRF_K + r) for r in ranks if r is not None)
        merged.append((entry_id, score, meaning_rank.get(entry_id)))
    merged.sort(key=lambda m: -m[1])  # stable: words first on ties
    return merged
