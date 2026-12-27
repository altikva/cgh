# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-27
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Measures meaning search against word search on the invented set,
#              with the real model, and advises a similarity threshold. Run:
#
#                uv run --extra neural python tests/test_state/measure_knowledge_recall.py
#
#              It never downloads the model: without a cached one it says how
#              to fetch it and stops. Not a test, pytest does not collect it.

from __future__ import annotations

import hashlib
import importlib.metadata
import os
import sys
import tempfile
import time
from pathlib import Path

from knowledge_eval_set import NOTES, OFF_TOPIC, QUESTIONS

from cgh.core.embedder import cached_neural_model
from cgh.state import knowledge_vectors as kv
from cgh.state.call_log import (
    _get_conn,
    knowledge_record,
    knowledge_search,
    reset_for_tests,
)

_THRESHOLDS = [round(0.40 + 0.02 * i, 2) for i in range(26)]
_ENGLISH = ("exact_en", "para_en", "cross_en_question")
_FRENCH = ("exact_fr", "para_fr", "cross_fr_question")
# Most off-topic questions a threshold may answer with a note found by meaning.
_NOISE_ALLOWED = 1


def _identity() -> None:
    print(f"model: {kv.NeuralEmbedder.model}")
    for package in ("fastembed", "onnxruntime"):
        print(f"{package}: {importlib.metadata.version(package)}")
    folder = cached_neural_model()
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        print(f"  {path.relative_to(folder)}  sha256:{digest}")


def _run(root: Path, ids: dict[str, int], setting: str) -> tuple[dict, int, list]:
    """(top 5 hits per family, noisy off-topic questions, search times)."""
    os.environ[kv.ENV_VAR] = setting
    spent: list[float] = []

    def search(question: str) -> list[dict]:
        start = time.perf_counter()
        meaning = kv.meaning_for(question, repo_root=root)
        hits = knowledge_search(
            question, limit=5, repo_root=root, recall=True, meaning=meaning
        )
        spent.append(time.perf_counter() - start)
        return hits

    found = {
        family: sum(ids[key] in [h["id"] for h in search(q)] for q, key in cases)
        for family, cases in QUESTIONS.items()
    }
    noisy = sum(any(h.get("match") for h in search(q)) for q in OFF_TOPIC)
    return found, noisy, sorted(spent)


def _line(label: str, found: dict, noisy: int) -> str:
    cells = " ".join(f"{found[f]:>2d}" for f in (*_ENGLISH, *_FRENCH))
    english = sum(found[f] for f in _ENGLISH)
    french = sum(found[f] for f in _FRENCH)
    return f"{label:>6s} | {cells} | EN {english:>2d} FR {french:>2d} | {noisy:>2d}"


def main() -> int:
    if not kv.model_available():
        print(
            "No cached model. Fetch it once, on purpose, then run this again:\n"
            "  uv run --extra neural python -c "
            '"from cgh.core.embedder import NeuralEmbedder; NeuralEmbedder()"'
        )
        return 2
    _identity()

    start = time.perf_counter()
    kv._embedder = kv.NeuralEmbedder(local_only=True)
    print(f"model load: {time.perf_counter() - start:.2f} s")
    kv.BUDGET_SECONDS = 600.0

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        ids = {
            key: knowledge_record(title, body, tags=tags, repo_root=root)
            for key, (title, tags, body) in NOTES.items()
        }
        words, noisy, spent = _run(root, ids, "off")
        print(f"search by words, median: {spent[len(spent) // 2] * 1000:.1f} ms")

        os.environ[kv.ENV_VAR] = "0.5"
        start = time.perf_counter()
        kv.meaning_for("warm up", repo_root=root)
        print(f"encoding {len(ids)} notes: {time.perf_counter() - start:.2f} s")
        count, size = (
            _get_conn(root)
            .execute("SELECT COUNT(*), SUM(LENGTH(vector)) FROM knowledge_vec")
            .fetchone()
        )
        print(f"vectors: {count}, {size / count:.0f} bytes each")
        spent = _run(root, ids, "0.5")[2]
        print(f"search with meaning, median: {spent[len(spent) // 2] * 1000:.1f} ms")

        print("\ntop 5 hits out of 12; off = off-topic questions with a meaning hit")
        print(f"  thr. | {' '.join(f[:2] for f in (*_ENGLISH, *_FRENCH))} | | off")
        print(f"       | columns: {', '.join((*_ENGLISH, *_FRENCH))}")
        print(_line("words", words, noisy))
        passing = []
        for value in _THRESHOLDS:
            found, noisy, _ = _run(root, ids, str(value))
            print(_line(f"{value:.2f}", found, noisy))
            gain = sum(found[f] - words[f] for f in _ENGLISH)
            french_loss = any(found[f] < words[f] for f in _FRENCH)
            if gain > 0 and not french_loss and noisy <= _NOISE_ALLOWED:
                passing.append((sum(found.values()), -noisy, value))
        reset_for_tests()

    print(
        "\nrule: more English hits than words, no French family lower, "
        f"at most {_NOISE_ALLOWED} off-topic question with a meaning hit"
    )
    if passing:
        print(f"advised DEFAULT_THRESHOLD = {max(passing)[2]}")
    else:
        print("no threshold meets the rule: keep meaning search off")
    return 0


if __name__ == "__main__":
    sys.exit(main())
