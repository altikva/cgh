# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Measures what meaning adds to word search on invented notes, with
#              the real model, and advises a similarity threshold. It is chosen
#              on one half of the questions and judged once on the other. The
#              rule, written in issue 547 before any measure: a net gain in both
#              languages, French questions that find English notes, at most 2 of
#              20 off-topic questions answered by meaning. No word hit can be
#              lost: meaning only adds after them. Run:
#
#                HF_HUB_OFFLINE=1 uv run --extra neural \
#                  python tests/test_state/measure_knowledge_recall.py
#
#              Add a number (500, 5000) to put as many other notes in the store:
#              more of them compete for the same places.
#
#              It never downloads the model. Not a test, pytest does not
#              collect it.

from __future__ import annotations

import importlib.metadata
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import NamedTuple

import knowledge_eval_judge as kept
from knowledge_eval_filler import filler
from knowledge_eval_fresh import OFF_TOPIC, QUESTIONS
from knowledge_eval_set import CHOOSE, JUDGE, NOTES, half

from cgh.core.meaning_model import (
    MULTILINGUAL_MODEL,
    MULTILINGUAL_REVISION,
    cached_multilingual_model,
    multilingual_model_dir,
)
from cgh.state import knowledge_vectors as kv
from cgh.state.call_log import (
    _get_conn,
    knowledge_record,
    knowledge_search,
    reset_for_tests,
)

THRESHOLDS = [round(0.30 + 0.02 * i, 2) for i in range(31)]
ENGLISH = ("para_en", "cross_en_question")
FRENCH = ("para_fr", "cross_fr_question")
_NOISE_ALLOWED = 2


class Answer(NamedTuple):
    """One question: whether the words found its note, and the notes meaning
    adds at any similarity, as (similarity, is the right one)."""

    by_words: bool
    extras: list[tuple[float, bool]]


class Score(NamedTuple):
    words: dict[str, int]  # family -> questions found by words
    gained: dict[str, int]  # family -> questions found only thanks to meaning
    noisy: int  # off-topic questions meaning answers
    extras: int  # notes added over the questions that have an answer


def score(
    answers: dict[str, list[Answer]], off: list[Answer], number: int, floor: float
) -> Score:
    words, gained, extras = {}, {}, 0
    for family, all_cases in answers.items():
        cases = half(all_cases, number)
        kept = [[right for s, right in a.extras if s >= floor] for a in cases]
        words[family] = sum(a.by_words for a in cases)
        gained[family] = sum(
            any(k) and not a.by_words for a, k in zip(cases, kept, strict=True)
        )
        extras += sum(map(len, kept))
    noisy = sum(any(s >= floor for s, _ in a.extras) for a in half(off, number))
    return Score(words, gained, noisy, extras)


def holds(s: Score) -> bool:
    return (
        sum(s.gained[f] for f in ENGLISH) > 0
        and sum(s.gained[f] for f in FRENCH) > 0
        and s.gained["cross_fr_question"] > 0
        and s.noisy <= _NOISE_ALLOWED
    )


def choose(answers: dict[str, list[Answer]], off: list[Answer]) -> float | None:
    """The threshold that finds the most on the first half within the rule."""
    scores = {t: score(answers, off, CHOOSE, t) for t in THRESHOLDS}
    passing = [t for t, s in scores.items() if holds(s)]
    return max(
        passing,
        key=lambda t: (sum(scores[t].gained.values()), -scores[t].noisy, t),
        default=None,
    )


def show(s: Score) -> str:
    families = " ".join(f"{f} {s.words[f]}+{s.gained[f]}" for f in s.words)
    right = sum(s.gained.values())
    each = f"{s.extras / right:.1f}" if right else "no"
    return f"{families} | off-topic {s.noisy}/20 | {s.extras} added, {each} per gain"


def report(answers: dict[str, list[Answer]], off: list[Answer]) -> float | None:
    """Print the measure; the threshold when the rule holds on both halves."""
    print("\nfamily words+gained, 20 questions each. First half, to choose:")
    for t in THRESHOLDS:
        s = score(answers, off, CHOOSE, t)
        print(f"  {t:.2f} {'pass' if holds(s) else '    '} {show(s)}")
    shipped = kv.MEASURED_THRESHOLD
    print(f"at {shipped}, the threshold of cgh, both halves:")
    for number in (CHOOSE, JUDGE):
        print(f"  {show(score(answers, off, number, shipped))}")
    chosen = choose(answers, off)
    if chosen is None:
        print("no threshold meets the rule on the first half: keep it off")
        return None
    judged = score(answers, off, JUDGE, chosen)
    print(f"chosen: {chosen}\nsecond half, the judge:\n  {show(judged)}")
    if not holds(judged):
        print("the rule fails on the judged half: keep it off")
        return None
    print("the rule holds on both halves")
    return chosen


def main(others: int = 0) -> int:
    import resource  # not on Windows, where the tests still import this file

    if not kv.model_available():
        print(
            "No cached model. Fetch it once, on purpose, then run this again:\n"
            f"  uvx hf download {MULTILINGUAL_MODEL} model.onnx tokenizer.json "
            f"--revision {MULTILINGUAL_REVISION} "
            f"--cache-dir {multilingual_model_dir()}"
        )
        return 2
    folder = cached_multilingual_model()
    size = sum((folder / f).stat().st_size for f in ("model.onnx", "tokenizer.json"))
    print(f"{MULTILINGUAL_MODEL} at {folder.name}, {size / 1e6:.0f} MB")
    print("onnxruntime", importlib.metadata.version("onnxruntime"))
    kv.BUDGET_SECONDS = 600.0
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        ids = {
            key: knowledge_record(title, body, tags=tags, repo_root=root)
            for key, (title, tags, body) in NOTES.items()
        }
        for title, body in filler(others):
            knowledge_record(title, body, repo_root=root)
        os.environ[kv.ENV_VAR] = "0.01"
        start = time.perf_counter()
        kv.meaning_for("warm up", repo_root=root)
        print(
            f"load and encode {len(ids) + others} notes: {time.perf_counter() - start:.2f} s"
        )
        spent: list[float] = []

        def ask(question: str, key: str | None) -> Answer:
            words = knowledge_search(question, limit=5, repo_root=root, recall=True)
            began = time.perf_counter()
            extras = kv.extra_hits(question, words, repo_root=root)
            spent.append(time.perf_counter() - began)
            note = ids.get(key)
            return Answer(
                note in [h["id"] for h in words],
                [(h["score"], h["id"] == note) for h in extras],
            )

        answers = {f: [ask(q, k) for q, k in qs] for f, qs in QUESTIONS.items()}
        off = [ask(q, None) for q in OFF_TOPIC]
        last = [ask(q, k) for qs in kept.QUESTIONS.values() for q, k in qs]
        last_off = [ask(q, None) for q in kept.OFF_TOPIC]
        spent.sort()
        print(f"added to each search, median: {spent[len(spent) // 2] * 1000:.1f} ms")
        kv.reset_for_tests()  # ends the model's process, so its peak is known
        used = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        peak = used / (1e6 if sys.platform == "darwin" else 1e3)
        print(f"memory of the model's process at its peak: {peak:.0f} MB")
        sql = "SELECT SUM(LENGTH(vector)) FROM knowledge_vec"
        total = _get_conn(root).execute(sql).fetchone()[0]
        print(f"vectors: {total / (len(ids) + others):.0f} bytes per note")
        reset_for_tests()
    report(answers, off)
    floor = kv.MEASURED_THRESHOLD
    words = sum(a.by_words for a in last)
    found = sum(a.by_words or any(r for s, r in a.extras if s >= floor) for a in last)
    noisy = sum(any(s >= floor for s, _ in a.extras) for a in last_off)
    print(
        f"questions kept aside, at {floor}: {words} by words, {found} with meaning, "
        f"of {len(last)} | off-topic {noisy}/{len(last_off)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 0))
