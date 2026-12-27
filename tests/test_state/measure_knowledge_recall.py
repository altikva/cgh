# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-27
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Measures meaning search against word search on the invented set,
#              with the real model, and advises a similarity threshold. The
#              threshold is chosen on one half of the set and judged on the
#              other, so the gain shown is not the one it was picked for. Run:
#
#                HF_HUB_OFFLINE=1 uv run --extra neural \
#                  python tests/test_state/measure_knowledge_recall.py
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

from knowledge_eval_set import CHOOSE, JUDGE, NOTES, OFF_TOPIC, QUESTIONS, half

from cgh.core.embedder import NEURAL_MODEL, NeuralEmbedder, cached_neural_model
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
# Most off-topic questions of a half (12) a threshold may answer with a note
# found by meaning.
_NOISE_ALLOWED = 1


def _identity() -> None:
    print(f"model: {NEURAL_MODEL}")
    for package in ("fastembed", "onnxruntime"):
        print(f"{package}: {importlib.metadata.version(package)}")
    folder = cached_neural_model()
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        print(f"  {path.relative_to(folder)}  sha256:{digest}")


def _run(root: Path, ids: dict[str, int], setting: str) -> tuple[dict, list, list]:
    """(per family whether each question found its note in the top five, per
    off-topic question whether meaning brought a note, search times)."""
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
        family: [ids[key] in [h["id"] for h in search(q)] for q, key in cases]
        for family, cases in QUESTIONS.items()
    }
    noisy = [any(h.get("match") for h in search(q)) for q in OFF_TOPIC]
    return found, noisy, sorted(spent)


def score(found: dict, noisy: list, number: int) -> tuple[dict, int]:
    """One half of a run: hits per family, noisy off-topic questions."""
    return (
        {family: sum(half(hits, number)) for family, hits in found.items()},
        sum(half(noisy, number)),
    )


def holds(words: dict, found: dict, noisy: int) -> bool:
    """More English hits than words, no French family lower, little noise."""
    return (
        sum(found[f] - words[f] for f in _ENGLISH) > 0
        and all(found[f] >= words[f] for f in _FRENCH)
        and noisy <= _NOISE_ALLOWED
    )


def _line(label: str, found: dict, noisy: int) -> str:
    cells = " ".join(f"{found[f]:>2d}" for f in (*_ENGLISH, *_FRENCH))
    english = sum(found[f] for f in _ENGLISH)
    french = sum(found[f] for f in _FRENCH)
    return (
        f"{label:>11s} | {cells} | EN {english:>2d} FR {french:>2d} | off {noisy:>2d}"
    )


def report(runs: dict[float, tuple[dict, list]], words: tuple[dict, list]) -> None:
    """Choose a threshold on one half, judge it on the other, print both."""
    print(
        "\ntop 5 hits per family and half; off = off-topic questions of the half"
        "\n(12) with a note found by meaning. Columns:"
        f"\n  {', '.join((*_ENGLISH, *_FRENCH))}"
        "\nVery few questions per family and half: 6, and only 3 for the two"
        "\ncross-language ones. One question moves a family by one, so small"
        "\ndifferences say little."
    )
    base = score(*words, CHOOSE)
    print("\nfirst half, where the threshold is chosen")
    print(_line("words", *base))
    passing = []
    for value, run in runs.items():
        found, noisy = score(*run, CHOOSE)
        print(_line(f"{value:.2f}", found, noisy))
        if holds(base[0], found, noisy):
            passing.append((sum(found.values()), -noisy, value))
    print(
        f"\nrule: more English hits than words, no French family lower, at most "
        f"{_NOISE_ALLOWED} off-topic question of 12"
    )
    if not passing:
        print("no threshold meets the rule on the first half: keep meaning search off")
        return
    chosen = max(passing)[2]
    print(f"\nchosen on the first half: {chosen}")
    for number, name in ((CHOOSE, "chosen on"), (JUDGE, "judged on")):
        print(f"{name} this half:")
        print(_line("words", *score(*words, number)))
        print(_line(f"{chosen:.2f}", *score(*runs[chosen], number)))
    judged_words = score(*words, JUDGE)[0]
    if holds(judged_words, *score(*runs[chosen], JUDGE)):
        print(f"\nthe rule holds on the judged half: DEFAULT_THRESHOLD = {chosen}")
    else:
        print("\nthe rule fails on the judged half: keep meaning search off")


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
    kv._embedder = NeuralEmbedder(local_only=True)
    print(f"model load: {time.perf_counter() - start:.2f} s")
    kv.BUDGET_SECONDS = 600.0

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        ids = {
            key: knowledge_record(title, body, tags=tags, repo_root=root)
            for key, (title, tags, body) in NOTES.items()
        }
        found, noisy, spent = _run(root, ids, "off")
        words = (found, noisy)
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

        runs = {value: _run(root, ids, str(value))[:2] for value in _THRESHOLDS}
        reset_for_tests()

    report(runs, words)
    return 0


if __name__ == "__main__":
    sys.exit(main())
