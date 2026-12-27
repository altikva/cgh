# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-27
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Measures meaning search against word search on the invented set,
#              with the real model, and advises a similarity threshold. The
#              threshold is chosen on one half of the set and judged on the
#              other, so the gain shown is not the one it was picked for. It
#              prints raw counts per family and half (found by words, by meaning
#              alone, merged, gained, lost) and names every question lost. The
#              rule: more English questions found than by words, not one French
#              question fewer in total, few off-topic questions answered. Run:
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
from typing import NamedTuple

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
# Most off-topic questions of a half (20) a threshold may answer with a note
# found by meaning.
_NOISE_ALLOWED = 2


class Run(NamedTuple):
    """One setting over the whole set. Per family, whether each question found
    its note in the top five: in the answer (``found``) and in the meaning
    ranking alone (``alone``). Per off-topic question, whether meaning brought
    a note."""

    found: dict[str, list[bool]]
    alone: dict[str, list[bool]]
    noisy: list[bool]


def _identity() -> None:
    print(f"model: {NEURAL_MODEL}")
    for package in ("fastembed", "onnxruntime"):
        print(f"{package}: {importlib.metadata.version(package)}")
    folder = cached_neural_model()
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        print(f"  {path.relative_to(folder)}  sha256:{digest}")


def _run(root: Path, ids: dict[str, int], setting: str) -> tuple[Run, list[float]]:
    """The run at one setting of the threshold, and its search times."""
    os.environ[kv.ENV_VAR] = setting
    spent: list[float] = []

    def search(question: str) -> tuple[list[dict], list[int]]:
        start = time.perf_counter()
        meaning = kv.meaning_for(question, repo_root=root)
        hits = knowledge_search(
            question, limit=5, repo_root=root, recall=True, meaning=meaning
        )
        spent.append(time.perf_counter() - start)
        return hits, [entry_id for entry_id, _ in (meaning or [])[:5]]

    found: dict[str, list[bool]] = {}
    alone: dict[str, list[bool]] = {}
    for family, cases in QUESTIONS.items():
        found[family], alone[family] = [], []
        for question, key in cases:
            hits, by_meaning = search(question)
            found[family].append(ids[key] in [h["id"] for h in hits])
            alone[family].append(ids[key] in by_meaning)
    noisy = [any(h.get("match") for h in search(q)[0]) for q in OFF_TOPIC]
    return Run(found, alone, noisy), sorted(spent)


def score(run: Run, number: int) -> tuple[dict[str, int], int]:
    """One half of a run: hits per family, noisy off-topic questions."""
    return (
        {family: sum(half(hits, number)) for family, hits in run.found.items()},
        sum(half(run.noisy, number)),
    )


def _total(found: dict[str, int], families: tuple[str, ...]) -> int:
    return sum(found[family] for family in families)


def holds(words: Run, merged: Run, number: int) -> bool:
    """On one half: more English questions found than by words, not one French
    question fewer in total, little noise."""
    before, _ = score(words, number)
    after, noisy = score(merged, number)
    return (
        _total(after, _ENGLISH) > _total(before, _ENGLISH)
        and _total(after, _FRENCH) >= _total(before, _FRENCH)
        and noisy <= _NOISE_ALLOWED
    )


def lost(words: Run, merged: Run, number: int) -> list[tuple[str, str, str]]:
    """(family, question, expected note) the words found and the merge does not."""
    out = []
    for family in (*_ENGLISH, *_FRENCH):
        before = half(words.found[family], number)
        after = half(merged.found[family], number)
        for (question, key), was, now in zip(
            half(QUESTIONS[family], number), before, after, strict=True
        ):
            if was and not now:
                out.append((family, question, key))
    return out


def _table(words: Run, run: Run, number: int) -> None:
    print(f"{'family':>18s} | words meaning merged gained lost")
    totals = {"English": [0] * 5, "French": [0] * 5}
    for language, families in (("English", _ENGLISH), ("French", _FRENCH)):
        for family in families:
            before = half(words.found[family], number)
            after = half(run.found[family], number)
            row = [
                sum(before),
                sum(half(run.alone[family], number)),
                sum(after),
                sum(now and not was for was, now in zip(before, after, strict=True)),
                sum(was and not now for was, now in zip(before, after, strict=True)),
            ]
            totals[language] = [
                a + b for a, b in zip(totals[language], row, strict=True)
            ]
            print(f"{family:>18s} | " + " ".join(f"{n:>6d}" for n in row))
    for language, row in totals.items():
        print(f"{language:>18s} | " + " ".join(f"{n:>6d}" for n in row))
    print(
        f"off-topic with a note found by meaning: {score(run, number)[1]} of "
        f"{len(half(OFF_TOPIC, number))}"
    )


def report(runs: dict[float, Run], words: Run) -> None:
    """Choose a threshold on the first half, judge it on the second."""

    def rank(value: float) -> tuple[int, int, float]:
        found, noisy = score(runs[value], CHOOSE)
        return sum(found.values()), -noisy, value

    before, _ = score(words, CHOOSE)
    print(
        f"\nfirst half, where the threshold is chosen. Words alone: English "
        f"{_total(before, _ENGLISH)}, French {_total(before, _FRENCH)}"
    )
    passing = []
    for value, run in runs.items():
        found, noisy = score(run, CHOOSE)
        passes = holds(words, run, CHOOSE)
        print(
            f"  {value:.2f} | English {_total(found, _ENGLISH):>2d} French "
            f"{_total(found, _FRENCH):>2d} | off {noisy:>2d}"
            f"{' | passes' if passes else ''}"
        )
        if passes:
            passing.append(value)
    print(
        f"\nrule: more English questions found than by words, not one French "
        f"question fewer\nin total, at most {_NOISE_ALLOWED} off-topic questions "
        f"of {len(half(OFF_TOPIC, CHOOSE))}"
    )
    shown = max(passing or runs, key=rank)
    if passing:
        print(f"\nchosen on the first half: {shown}")
    else:
        print(
            "\nno threshold meets the rule on the first half: keep meaning search off"
            f"\nraw counts at {shown}, the most found there, for the record"
        )
    for number, name in ((CHOOSE, "first half"), (JUDGE, "second half, the judge")):
        print(f"\n{name}, threshold {shown}")
        _table(words, runs[shown], number)
        dropped = lost(words, runs[shown], number)
        print(f"questions lost: {len(dropped) or 'none'}")
        for family, question, key in dropped:
            print(f"  {family}: {question!r} (note {key})")
    if not passing:
        return
    if holds(words, runs[shown], JUDGE):
        print(f"\nthe rule holds on the judged half: DEFAULT_THRESHOLD = {shown}")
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
        words, spent = _run(root, ids, "off")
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
        spent = _run(root, ids, "0.5")[1]
        print(f"search with meaning, median: {spent[len(spent) // 2] * 1000:.1f} ms")

        runs = {value: _run(root, ids, str(value))[0] for value in _THRESHOLDS}
        reset_for_tests()

    report(runs, words)
    return 0


if __name__ == "__main__":
    sys.exit(main())
