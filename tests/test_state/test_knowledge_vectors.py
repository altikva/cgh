# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-27
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Meaning search over the knowledge store, with a fake model. Off
#              by default or without a cached model, the answers are the ones
#              frozen before it existed. On, a note worded differently is found,
#              never a superseded, dead end or corrected one; vectors follow the
#              note's text and the model, a slow model or a locked or read-only
#              store never holds a search up, and nothing is downloaded.

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

import cgh
import cgh.server as _srv
from cgh.core import embedder as core_embedder
from cgh.core import meaning_model
from cgh.server.tools_knowledge import register
from cgh.state import knowledge_vectors as kv
from cgh.state.call_log import (
    _get_conn,
    knowledge_db_path,
    knowledge_forget,
    knowledge_outcome_record,
    knowledge_record,
    knowledge_search,
    reset_for_tests,
)
from tests.test_core import test_light_model as light

HERE = Path(__file__).parent

# Words the fake model reads as one meaning each.
_MEANINGS = (
    ("lock", "daemon", "boot"),
    ("bundle", "browser", "interface"),
    ("proxy", "gateway", "transfer"),
)


class _FakeModel:
    """One dimension per meaning, plus one for text that carries none."""

    model = "fake-1"

    def __init__(self) -> None:
        self.seen: list[str] = []
        self.delay = 0.0

    def embed(self, texts: list[str]) -> np.ndarray:
        time.sleep(self.delay)
        self.seen += texts
        rows = []
        for text in texts:
            words = text.lower()
            row = [float(any(w in words for w in group)) for group in _MEANINGS]
            row.append(0.0 if any(row) else 1.0)
            v = np.asarray(row, dtype=np.float32)
            rows.append(v / np.linalg.norm(v))
        return np.vstack(rows)


class _FakeMcp:
    def __init__(self) -> None:
        self.tools: dict = {}

    def tool(self):
        def deco(fn):
            self.tools[fn.__name__] = fn
            return fn

        return deco


@pytest.fixture
def store(tmp_path, monkeypatch):
    reset_for_tests()
    kv.reset_for_tests()
    monkeypatch.setattr("cgh.core.config.GLOBAL_DIR", tmp_path / "home" / ".cgh")
    monkeypatch.setenv("FASTEMBED_CACHE_PATH", str(tmp_path / "models"))
    monkeypatch.delenv(kv.ENV_VAR, raising=False)
    (tmp_path / ".cgh").mkdir()
    monkeypatch.setattr(_srv, "_root", tmp_path)
    yield tmp_path
    kv.reset_for_tests()
    reset_for_tests()


@pytest.fixture
def model(store, monkeypatch) -> _FakeModel:
    fake = _FakeModel()
    monkeypatch.setattr(kv, "model_available", lambda: True)
    monkeypatch.setattr(core_embedder, "MultilingualEmbedder", lambda: fake)
    monkeypatch.setenv(kv.ENV_VAR, "0.5")
    return fake


def _tool():
    mcp = _FakeMcp()
    register(mcp)
    return mcp.tools["knowledge_search"]


def _seed(root) -> dict[str, int]:
    notes = {
        "lock": ("Stale lock file", "The server leaves owner.lock behind."),
        "cache": ("Old bundle after a release", "index.html was cached too long."),
        "proxy": ("Proxy cuts downloads", "The connection closes after 30 seconds."),
    }
    return {
        key: knowledge_record(title, body, repo_root=root)
        for key, (title, body) in notes.items()
    }


# A question that shares no word with the note it is about.
ASKED = "daemon will not boot"


def _search(root, query=ASKED, **kwargs) -> list[dict]:
    hits = knowledge_search(query, repo_root=root, recall=True, **kwargs)
    return hits + kv.extra_hits(query, hits, repo_root=root)


def _ids(hits: list[dict]) -> list[int]:
    return [h["id"] for h in hits]


def _has_table(root) -> bool:
    row = (
        _get_conn(root)
        .execute("SELECT 1 FROM sqlite_master WHERE name = 'knowledge_vec'")
        .fetchone()
    )
    return row is not None


def _vectors(root) -> dict[int, tuple]:
    rows = (
        _get_conn(root)
        .execute("SELECT entry_id, model, text_hash FROM knowledge_vec")
        .fetchall()
    )
    return {r[0]: r[1:] for r in rows}


# -- off: today's answers -----------------------------------------------------


@pytest.mark.parametrize("value", ["off", "no", "0", "1.5", "true"])
def test_the_variable_turns_it_off(store, model, monkeypatch, value):
    monkeypatch.setenv(kv.ENV_VAR, value)
    _seed(store)
    assert kv.meaning_for(ASKED, repo_root=store) is None
    assert model.seen == []


def test_on_takes_the_measured_threshold(store, model, monkeypatch):
    monkeypatch.setenv(kv.ENV_VAR, "on")
    ids = _seed(store)
    assert kv.threshold() == kv.MEASURED_THRESHOLD
    assert _ids(_search(store)) == [ids["lock"]]


def test_on_by_default_with_the_model(store, model, monkeypatch):
    monkeypatch.delenv(kv.ENV_VAR)
    ids = _seed(store)
    assert kv.threshold() == kv.MEASURED_THRESHOLD
    assert _ids(_search(store)) == [ids["lock"]]


def test_no_cached_model_loads_nothing(store, monkeypatch):
    def _never():
        raise AssertionError("the model must not be loaded")

    monkeypatch.setenv(kv.ENV_VAR, "0.5")
    monkeypatch.setattr(core_embedder, "MultilingualEmbedder", _never)
    _seed(store)
    assert kv.meaning_for(ASKED, repo_root=store) is None
    assert not _has_table(store)
    assert not (store / "models").exists()


def test_without_a_model_the_answers_are_the_frozen_ones(store, monkeypatch):
    """knowledge_eval_baseline.json holds the answers of word search alone, on
    the same notes."""
    monkeypatch.setenv(kv.ENV_VAR, "0.5")
    monkeypatch.syspath_prepend(str(HERE))
    from knowledge_eval_set import NOTES

    keys = {
        knowledge_record(title, body, tags=tags, repo_root=store): key
        for key, (title, tags, body) in NOTES.items()
    }
    frozen = json.loads((HERE / "knowledge_eval_baseline.json").read_text("utf-8"))
    search = _tool()
    changed = {}
    for question, expected in frozen.items():
        answer = json.loads(search(question))
        got = {
            "confidence": answer["confidence"],
            "hits": [[keys[h["id"]], h["confidence"]] for h in answer["hits"]],
        }
        if got != expected:
            changed[question] = got
        assert all("match" not in h for h in answer["hits"]), question
    # One line each, as in the file, so a wanted change can be read and copied.
    lines = [
        f"  {json.dumps(q, ensure_ascii=False)}: {json.dumps(got, ensure_ascii=False)}"
        for q, got in changed.items()
    ]
    assert not lines, "answers changed:\n" + ",\n".join(lines)


@pytest.mark.parametrize("query", ["stale lock", "proxy downloads", ASKED, ""])
def test_off_answer_is_byte_for_byte_the_same(store, model, monkeypatch, query):
    _seed(store)
    search = _tool()
    monkeypatch.setenv(kv.ENV_VAR, "off")
    off = search(query)
    monkeypatch.setattr(kv, "meaning_for", lambda *a, **k: None)
    assert search(query) == off


@pytest.mark.parametrize("value", ["", "off"])
def test_off_never_imports_the_embedder(store, value):
    """A new process, since this one has numpy loaded already."""
    script = (
        "import sys, json\n"
        "from pathlib import Path\n"
        "import cgh.core.config\n"
        "import cgh.server as srv\n"
        "from cgh.server.tools_knowledge import register\n"
        "from cgh.state.call_log import knowledge_record\n"
        "tools = {}\n"
        "class Mcp:\n"
        "    def tool(self):\n"
        "        return lambda fn: tools.setdefault(fn.__name__, fn)\n"
        "root = Path(sys.argv[1])\n"
        "cgh.core.config.GLOBAL_DIR = root / 'home' / '.cgh'\n"
        "srv._root = root\n"
        "knowledge_record('Stale lock', 'left behind', repo_root=root)\n"
        "register(Mcp())\n"
        "assert json.loads(tools['knowledge_search']('stale lock'))['hits']\n"
        "bad = [m for m in ('numpy', 'cgh.core.embedder') if m in sys.modules]\n"
        "assert not bad, bad\n"
    )
    env = os.environ | {
        kv.ENV_VAR: value,
        "PYTHONPATH": str(Path(cgh.__file__).parents[1]),
    }
    done = subprocess.run(
        [sys.executable, "-c", script, str(store)],
        env=env,
        cwd=store,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr


# -- on -------------------------------------------------------------------------


def test_a_note_worded_differently_is_found(store, model):
    ids = _seed(store)
    answer = json.loads(_tool()(ASKED))
    assert _ids(answer["hits"]) == [ids["lock"]]
    assert answer["hits"][0]["match"] == "meaning"
    assert answer["hits"][0]["confidence"] == answer["confidence"] == "low"


def test_an_unrelated_question_brings_nothing(store, model):
    _seed(store)
    assert _search(store, "bake sourdough bread") == []


def test_a_brief_says_it_came_from_meaning(store, model):
    ids = _seed(store)
    answer = json.loads(_tool()("daemon boot interface"))
    assert sorted(_ids(answer["hits"])) == sorted([ids["lock"], ids["cache"]])
    assert [h["match"] for h in answer["hits"]] == ["meaning", "meaning"]


def test_a_superseded_note_never_comes_by_meaning(store, model):
    ids = _seed(store)
    new = knowledge_record(
        "Restart needs no cleanup now",
        "Nothing is left behind.",
        supersedes=ids["lock"],
        repo_root=store,
    )
    hits = _search(store)
    assert ids["lock"] not in _ids(hits)
    assert new not in _ids(hits)


@pytest.mark.parametrize("verdict", ["dead_end", "corrected"])
def test_a_bad_note_never_comes_by_meaning(store, model, verdict):
    ids = _seed(store)
    knowledge_outcome_record(verdict, entry_id=ids["lock"], repo_root=store)
    assert _search(store) == []


def test_an_old_dead_end_stays_out(store, model):
    ids = _seed(store)
    knowledge_outcome_record("dead_end", entry_id=ids["lock"], repo_root=store)
    conn = _get_conn(store)
    conn.execute("UPDATE knowledge_outcome SET ts = 0")
    conn.commit()
    assert _search(store) == []


def test_word_hits_keep_their_place(store, model, monkeypatch):
    """Meaning only adds after them, even when the words fill the answer."""
    for i in range(8):
        knowledge_record(f"Daemon restart {i}", "daemon", repo_root=store)
    ids = _seed(store)
    search = _tool()
    asked = "daemon restart and the interface"
    monkeypatch.setenv(kv.ENV_VAR, "off")
    words = json.loads(search(asked, limit=5))["hits"]
    monkeypatch.setenv(kv.ENV_VAR, "0.5")
    both = json.loads(search(asked, limit=5))["hits"]
    assert len(words) == 5
    assert both[:5] == words
    added = both[5:]
    assert 0 < len(added) <= kv.MAX_EXTRA
    assert all(h["match"] == "meaning" for h in added)
    assert not set(_ids(words)) & set(_ids(added))
    assert ids["cache"] in [i for i, _ in kv.meaning_for(asked, repo_root=store)]


def test_a_small_limit_also_bounds_what_meaning_adds(store, model):
    for i in range(4):
        knowledge_record(f"Lock note {i}", "nothing", repo_root=store)
    assert len(json.loads(_tool()(ASKED, limit=1))["hits"]) == 1


def test_a_long_note_is_found_by_its_end(store, model):
    filler = "Nothing to see in this sentence. " * 40
    note = knowledge_record("Runbook", f"{filler}Then boot it.", repo_root=store)
    pieces = kv.note_pieces("Runbook", "", f"{filler}Then boot it.")
    assert len(pieces) > 3
    assert all(p.startswith("Runbook\n") for p in pieces)
    assert max(map(len, pieces)) <= kv._PIECE_CHARS + len("Runbook\n")
    assert _ids(_search(store, "daemon")) == [note]


# -- vectors follow the notes and the model -------------------------------------


def test_vectors_are_computed_once(store, model):
    ids = _seed(store)
    _search(store)
    assert set(_vectors(store)) == set(ids.values())
    model.seen.clear()
    _search(store)
    assert model.seen == [ASKED]


def test_a_changed_text_is_embedded_again(store, model):
    ids = _seed(store)
    _search(store)
    old = _vectors(store)[ids["cache"]]
    conn = _get_conn(store)
    conn.execute(
        "UPDATE knowledge SET body = 'The daemon cannot boot.' WHERE id = ?",
        (ids["cache"],),
    )
    conn.commit()
    model.seen.clear()
    assert ids["cache"] in _ids(_search(store))
    assert len(model.seen) == 2  # that note and the query
    assert _vectors(store)[ids["cache"]] != old


def test_a_changed_model_embeds_everything_again(store, model):
    ids = _seed(store)
    _search(store)
    model.model = "fake-2"
    model.seen.clear()
    _search(store)
    assert len(model.seen) == len(ids) + 1
    assert {v[0] for v in _vectors(store).values()} == {"fake-2"}


def test_a_forgotten_note_loses_its_vector(store, model):
    ids = _seed(store)
    _search(store)
    assert knowledge_forget(ids["lock"], repo_root=store)
    assert ids["lock"] not in _vectors(store)
    assert _search(store) == []


def test_forgetting_works_in_a_store_with_no_vector_table(store):
    ids = _seed(store)
    assert not _has_table(store)
    assert knowledge_forget(ids["lock"], repo_root=store)


# -- never held up ----------------------------------------------------------------


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="file modes do not stop this user from writing",
)
def test_a_read_only_store_still_answers(store, model):
    ids = _seed(store)
    db = knowledge_db_path(store)
    db.chmod(0o444)
    try:
        assert _ids(_search(store)) == [ids["lock"]]
        model.seen.clear()
        assert _ids(_search(store)) == [ids["lock"]]
        assert model.seen == [ASKED]  # kept in memory
    finally:
        db.chmod(0o644)
    assert not _has_table(store)


def test_another_writer_is_neither_blocked_nor_broken(store, model):
    ids = _seed(store)
    other = sqlite3.connect(knowledge_db_path(store))
    other.execute("BEGIN IMMEDIATE")
    other.execute("UPDATE knowledge SET tags = 'held' WHERE id = ?", (ids["proxy"],))
    start = time.monotonic()
    meaning = kv.meaning_for(ASKED, repo_root=store)
    assert time.monotonic() - start < kv.BUDGET_SECONDS
    assert [i for i, _ in meaning] == [ids["lock"]]
    other.commit()
    other.close()
    # The refused vectors are written once the other writer is done.
    kv.meaning_for(ASKED, repo_root=store)
    assert set(_vectors(store)) == set(ids.values())


def test_a_slow_model_answers_by_words_then_catches_up(store, model, monkeypatch):
    monkeypatch.setattr(kv, "BUDGET_SECONDS", 0.2)
    ids = _seed(store)
    for i in range(3 * kv._BATCH):
        knowledge_record(f"Filler {i}", "nothing", repo_root=store)
    model.delay = 0.15
    start = time.monotonic()
    assert kv.meaning_for(ASKED, repo_root=store) is None
    assert time.monotonic() - start < 1.0
    model.delay = 0.0
    for _ in range(20):
        meaning = kv.meaning_for(ASKED, repo_root=store)
        if meaning is not None:
            break
    assert [i for i, _ in meaning] == [ids["lock"]]


def test_a_half_encoded_store_is_searched_by_words_only(store, model, monkeypatch):
    monkeypatch.setattr(kv, "BUDGET_SECONDS", 0.1)
    _seed(store)
    for i in range(3 * kv._BATCH):
        knowledge_record(f"Filler {i}", "nothing", repo_root=store)
    search = _tool()
    monkeypatch.setenv(kv.ENV_VAR, "off")
    by_words = search("proxy boot")
    monkeypatch.setenv(kv.ENV_VAR, "0.5")
    model.delay = 0.3
    assert search("proxy boot") == by_words
    kv.reset_for_tests()  # waits for the batch still running
    assert 0 < len(_vectors(store)) < 3 * kv._BATCH + 3


def test_a_load_longer_than_the_budget_still_encodes_the_store(
    store, model, monkeypatch
):
    """Each round is a new server that only lives for one search: the model
    takes longer to load than the search waits, yet a batch is kept each time."""

    def _slow_load():
        time.sleep(0.3)
        return model

    monkeypatch.setattr(kv, "BUDGET_SECONDS", 0.1)
    monkeypatch.setattr(core_embedder, "MultilingualEmbedder", _slow_load)
    _seed(store)
    for i in range(3 * kv._BATCH):
        knowledge_record(f"Filler {i}", "nothing", repo_root=store)
    done = []
    for _ in range(4):
        assert kv.meaning_for(ASKED, repo_root=store) is None
        kv.reset_for_tests()  # waits for the job, then forgets the loaded model
        done.append(len(_vectors(store)))
    assert done == [8, 16, 24, 27]


def test_a_model_load_that_hangs_does_not_hang_the_search(store, model, monkeypatch):
    release = threading.Event()

    def _hang():
        release.wait(10)
        return model

    monkeypatch.setattr(kv, "BUDGET_SECONDS", 0.2)
    monkeypatch.setattr(core_embedder, "MultilingualEmbedder", _hang)
    ids = _seed(store)
    try:
        start = time.monotonic()
        assert kv.meaning_for(ASKED, repo_root=store) is None
        assert kv.meaning_for(ASKED, repo_root=store) is None
        assert time.monotonic() - start < 2.0
    finally:
        release.set()
    monkeypatch.setattr(kv, "BUDGET_SECONDS", 5.0)
    assert [i for i, _ in kv.meaning_for(ASKED, repo_root=store)] == [ids["lock"]]


def test_a_model_that_fails_to_load_is_not_retried(store, model, monkeypatch):
    loads = []

    def _broken():
        loads.append(1)
        raise ValueError("corrupted model")

    monkeypatch.setattr(core_embedder, "MultilingualEmbedder", _broken)
    _seed(store)
    assert kv.meaning_for(ASKED, repo_root=store) is None
    assert kv.meaning_for(ASKED, repo_root=store) is None
    assert loads == [1]


# -- nothing is downloaded ----------------------------------------------------------


def _cached_model(store, *files: str) -> Path:
    name = "models--ibm-granite--granite-embedding-107m-multilingual"
    folder = store / "models" / name / "snapshots" / "abc"
    folder.mkdir(parents=True, exist_ok=True)
    for file in files:
        (folder / file).write_bytes(b"x")
    return folder


def test_a_cached_model_is_recognised(store):
    assert meaning_model.cached_multilingual_model() is None
    folder = _cached_model(store, "model.onnx")
    assert meaning_model.cached_multilingual_model() is None  # half a download
    _cached_model(store, "tokenizer.json")
    assert meaning_model.cached_multilingual_model() == folder


def test_a_missing_model_is_said_once(store, monkeypatch, caplog):
    monkeypatch.setenv(kv.ENV_VAR, "on")
    _seed(store)
    for _ in range(2):
        assert kv.meaning_for(ASKED, repo_root=store) is None
    assert [r.levelname for r in caplog.records if kv.ENV_VAR in r.message] == [
        "WARNING"
    ]


def test_a_missing_model_is_not_said_when_nobody_asked(store, caplog):
    _seed(store)
    assert kv.meaning_for(ASKED, repo_root=store) is None
    assert not [r for r in caplog.records if kv.ENV_VAR in r.message]


def test_the_model_folder_is_the_users_not_the_temporary_one(store, monkeypatch):
    monkeypatch.delenv("FASTEMBED_CACHE_PATH")
    assert meaning_model.multilingual_model_dir() == store / "home/.cgh/models"
    monkeypatch.setenv("FASTEMBED_CACHE_PATH", str(store / "mine"))
    assert meaning_model.multilingual_model_dir() == store / "mine"


def test_off_does_not_look_at_the_model_folder(store, monkeypatch):
    _seed(store)
    monkeypatch.setenv(kv.ENV_VAR, "off")
    before = _tool()("owner lock")

    def _never():
        raise AssertionError("looked for the model")

    monkeypatch.setattr(meaning_model, "multilingual_model_dir", _never)
    assert _tool()("owner lock") == before


def test_no_model_means_no_process(store, monkeypatch):
    monkeypatch.setattr(core_embedder.subprocess, "Popen", None)
    with pytest.raises(core_embedder.EmbedderUnavailable):
        core_embedder.MultilingualEmbedder()


# -- the process that holds the model -------------------------------------------------

# Stands for onnxruntime and tokenizers, which are optional. A text's vector is
# (its length, 1) before it is normalised, and "die" ends the process.
_FAKE_LIBRARIES = {
    "onnxruntime.py": """
import os
import numpy as np
class SessionOptions: pass
class _Input: name = "input_ids"
class InferenceSession:
    def __init__(self, path, options, providers):
        size = len(path) if isinstance(path, bytes) else os.path.getsize(path)
        if size == 0: raise ValueError("corrupted model")
    def get_inputs(self): return [_Input]
    def run(self, _, feed):
        n = feed["input_ids"][:, 0]
        return [np.stack([n, np.ones_like(n)], axis=1)[:, None].astype("f4")]
""",
    "tokenizers.py": """
import os
class _Read:
    def __init__(self, text):
        if text == "die": os._exit(3)
        self.ids = [len(text)]
class _Words:
    def pre_tokenize_str(self, text): return [(text, None)]
class Tokenizer:
    normalizer, pre_tokenizer = None, _Words()
    from_file = from_str = classmethod(lambda cls, _: cls())
    def enable_truncation(self, n): pass
    def no_padding(self): pass
    def encode(self, text): return _Read(text)
""",
}


@pytest.fixture
def worker(store, monkeypatch):
    libraries = store / "libraries"
    libraries.mkdir()
    for name, text in _FAKE_LIBRARIES.items():
        (libraries / name).write_text(text)
    here = str(Path(cgh.__file__).parent.parent)
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(libraries), here]))
    _cached_model(store, "model.onnx", "tokenizer.json")
    made = []

    def make():
        made.append(core_embedder.MultilingualEmbedder())
        return made[-1]

    yield make
    for embedder in made:
        embedder.close()


def _expected(*lengths: int) -> np.ndarray:
    rows = np.array([[n, 1.0] for n in lengths])
    return rows / np.linalg.norm(rows, axis=1, keepdims=True)


def test_the_model_answers_from_its_own_process(worker):
    embedder = worker()
    assert embedder.model.endswith("granite-embedding-107m-multilingual@abc")
    texts = ["é" * n for n in range(1, 40)]  # more than one batch
    np.testing.assert_allclose(embedder.embed(texts), _expected(*range(1, 40)), 1e-6)
    np.testing.assert_allclose(embedder.embed(["a\nb"]), _expected(3), 1e-6)


def test_a_model_process_that_ended_is_started_again(worker):
    embedder = worker()
    first = embedder._process
    first.kill()
    first.wait()
    np.testing.assert_allclose(embedder.embed(["ab"]), _expected(2), 1e-6)
    assert embedder._process is not first


def _light_model(folder: Path) -> None:
    """Files that the process can load without their large tables."""
    gather = light._node("Gather", ["table", "input_ids"], "found")
    (folder / "model.onnx").write_bytes(light._model(gather, light.IDENTITY))
    pieces = [[piece, -1.0] for piece in ("<s>", "</s>", "<unk>", "ab")]
    model = {"type": "Unigram", "unk_id": 2, "vocab": pieces}
    described = {"model": model, "pre_tokenizer": {"type": "Metaspace"}}
    (folder / "tokenizer.json").write_text(json.dumps(described))


def _said_whole(caplog) -> list[str]:
    said = [r for r in caplog.records if "loaded whole" in r.getMessage()]
    assert all(r.levelname == "WARNING" for r in said)
    return [r.getMessage() for r in said]


def test_a_model_loaded_the_light_way_says_nothing(worker, caplog):
    _light_model(meaning_model.cached_multilingual_model())
    assert worker().embed(["ab"]).shape == (1, 2)
    assert _said_whole(caplog) == []


def test_a_model_file_loaded_whole_is_said_once(worker, caplog):
    folder = meaning_model.cached_multilingual_model()
    _light_model(folder)
    (folder / "model.onnx").write_bytes(light._model(light.IDENTITY))
    embedder = worker()
    embedder._process.kill()
    embedder._process.wait()
    assert embedder.embed(["ab"]).shape == (1, 2)  # from a second process
    [line] = _said_whole(caplog)
    assert line.endswith(
        "model.onnx: UnsupportedModel: the table is not used exactly once"
    )


def test_a_tokenizer_loaded_whole_is_said(worker, caplog):
    folder = meaning_model.cached_multilingual_model()
    _light_model(folder)
    path = folder / "tokenizer.json"
    path.write_text(path.read_text().replace("Unigram", "BPE"))
    np.testing.assert_allclose(worker().embed(["ab"]), _expected(2), 1e-6)
    [line] = _said_whole(caplog)
    assert line.endswith(
        "tokenizer.json: UnsupportedTokenizer: not a plain Unigram tokenizer"
    )


@pytest.mark.parametrize("line", ["loading", "123", '"loading"', "[1]"])
def test_a_foreign_first_line_leaves_no_process(store, worker, monkeypatch, line):
    library = store / "libraries" / "onnxruntime.py"
    library.write_text(f"print({line!r}, flush=True)\n" + library.read_text())
    started = []
    popen = subprocess.Popen

    def _keep(*args, **kwargs):
        started.append(popen(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(core_embedder.subprocess, "Popen", _keep)
    with pytest.raises(ValueError):
        worker()
    [process] = started
    assert process.poll() is not None


def test_a_failed_restart_is_tried_again(worker):
    embedder = worker()
    model = meaning_model.cached_multilingual_model() / "model.onnx"
    content = model.read_bytes()
    model.write_bytes(b"")
    embedder._process.kill()
    embedder._process.wait()
    for _ in range(2):
        with pytest.raises(EOFError, match="corrupted model"):
            embedder.embed(["ab"])
    model.write_bytes(content)
    np.testing.assert_allclose(embedder.embed(["ab"]), _expected(2), 1e-6)


def test_the_documented_download_is_the_measured_revision():
    page = Path(__file__).parents[2] / "docs" / "MEMORY.md"
    text = page.read_text(encoding="utf-8")
    assert f"--revision {meaning_model.MULTILINGUAL_REVISION} " in text


def test_a_text_that_breaks_the_model_raises(worker):
    embedder = worker()
    with pytest.raises((EOFError, OSError)):
        embedder.embed(["die"])
    np.testing.assert_allclose(embedder.embed(["ab"]), _expected(2), 1e-6)


def test_a_model_that_cannot_load_raises(store, worker):
    _cached_model(store)
    (meaning_model.cached_multilingual_model() / "model.onnx").write_bytes(b"")
    with pytest.raises(EOFError, match="ValueError: corrupted model"):
        worker()


def test_the_model_process_ends_when_idle_or_abandoned(worker, monkeypatch):
    code = (
        "import sys; from pathlib import Path; from cgh.core import meaning_worker as w;"
        "w.serve(Path(sys.argv[1]), sys.stdin.buffer, sys.stdout.buffer, 0.3)"
    )
    folder = str(meaning_model.cached_multilingual_model())
    pipes = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE}
    with subprocess.Popen([sys.executable, "-c", code, folder], **pipes) as idle:
        assert idle.wait(30) == 0  # its input is still open
    process = worker()._process
    process.stdin.close()
    assert process.wait(30) == 0


def test_a_module_of_the_repo_is_not_imported_by_the_model(store, worker, monkeypatch):
    (store / "json.py").write_text("raise SystemExit(9)")
    monkeypatch.chdir(store)
    np.testing.assert_allclose(worker().embed(["ab"]), _expected(2), 1e-6)


# -- the size of an answer -----------------------------------------------------------


@pytest.mark.parametrize("drop_hits", [True, False])
def test_added_notes_go_before_the_text_of_a_word_hit(drop_hits):
    from cgh.server._budget import answer_bytes
    from cgh.server.tools_knowledge import _fit_search_answer

    words = [{"id": i, "title": "w", "body": "word " * 60} for i in range(3)]
    added = [
        {"id": 10 + i, "title": "m" * 60, "body": "near " * 60, "match": "meaning"}
        for i in range(3)
    ]
    alone = json.loads(json.dumps({"hits": words}))
    payload = json.loads(json.dumps({"hits": words + added}))
    # Room for the word hits and the count, not for an added note.
    _fit_search_answer(payload, drop_hits, answer_bytes(alone) + 40)
    assert payload["hits"] == alone["hits"]
    assert payload["meaning_dropped"] == 3
    assert "dropped" not in payload


def test_added_notes_lose_their_text_before_their_place():
    from cgh.server._budget import answer_bytes
    from cgh.server.tools_knowledge import _fit_search_answer

    payload = {
        "hits": [
            {"id": 1, "title": "w", "body": "word " * 60},
            {"id": 2, "title": "m", "body": "near " * 60, "match": "meaning"},
        ]
    }
    _fit_search_answer(payload, True, answer_bytes(payload) - 50)
    assert [h["id"] for h in payload["hits"]] == [1, 2]
    assert payload["hits"][0]["body"] == "word " * 60
    assert payload["hits"][1]["body_clipped"] and "body" not in payload["hits"][1]
    assert "meaning_dropped" not in payload


# -- the measurement command ------------------------------------------------------


def _measure(monkeypatch):
    monkeypatch.syspath_prepend(str(HERE))
    import measure_knowledge_recall as measure

    def empty():
        miss = measure.Answer(False, [])
        answers = {f: [miss] * len(q) for f, q in measure.QUESTIONS.items()}
        return answers, [miss] * len(measure.OFF_TOPIC)

    return measure, empty


@pytest.mark.parametrize(
    "judged, noisy, expected", [(True, 2, 0.5), (False, 0, None), (True, 3, None)]
)
def test_a_threshold_is_chosen_on_one_half_and_judged_on_the_other(
    monkeypatch, capsys, judged, noisy, expected
):
    measure, empty = _measure(monkeypatch)
    answers, off = empty()
    gain = measure.Answer(False, [(0.5, True)])
    for family in ("para_en", "cross_fr_question"):
        answers[family][0] = gain
        if judged:
            answers[family][20] = gain
    off[:noisy] = [measure.Answer(False, [(0.9, False)])] * noisy
    assert measure.report(answers, off) == expected


def test_a_note_the_words_found_is_not_a_gain(monkeypatch):
    measure, empty = _measure(monkeypatch)
    answers, off = empty()
    answers["para_en"][0] = measure.Answer(True, [(0.9, False)])
    result = measure.score(answers, off, measure.CHOOSE, 0.5)
    assert result.words["para_en"] == 1
    assert not any(result.gained.values())
    assert result.extras == 1


def test_the_filler_notes_are_distinct_and_leave_the_answers_alone(monkeypatch):
    monkeypatch.syspath_prepend(str(HERE))
    from knowledge_eval_filler import filler
    from knowledge_eval_set import NOTES

    titles = [title for title, _ in filler(5000)]
    assert len(set(titles)) == 5000
    assert filler(500) == filler(5000)[:500]
    assert not set(titles) & {title for title, _, _ in NOTES.values()}


def test_the_fresh_questions_cover_both_halves(monkeypatch):
    monkeypatch.syspath_prepend(str(HERE))
    import knowledge_eval_fresh as fresh
    import knowledge_eval_set as cases

    for questions in fresh.QUESTIONS.values():
        assert len(questions) == 40
        assert not {k for _, k in cases.half(questions, 0)} & {
            k for _, k in cases.half(questions, 1)
        }
    asked = [q for qs in fresh.QUESTIONS.values() for q, _ in qs]
    asked += fresh.OFF_TOPIC
    seen = {q for qs in cases.QUESTIONS.values() for q, _ in qs} | set(cases.OFF_TOPIC)
    assert len(asked) == len(set(asked)) == 200
    assert not set(asked) & seen


def test_the_questions_kept_to_judge_are_new_and_one_per_note(monkeypatch):
    monkeypatch.syspath_prepend(str(HERE))
    import knowledge_eval_fresh as fresh
    import knowledge_eval_judge as judge
    import knowledge_eval_set as cases

    keys = [k for qs in judge.QUESTIONS.values() for _, k in qs]
    assert sorted(keys) == sorted(k for k in cases.NOTES if not k.startswith("d_"))
    asked = [q for qs in judge.QUESTIONS.values() for q, _ in qs]
    asked += judge.OFF_TOPIC
    assert len(set(asked)) == len(asked) == 120
    seen = set(cases.OFF_TOPIC) | set(fresh.OFF_TOPIC)
    for questions in (*cases.QUESTIONS.values(), *fresh.QUESTIONS.values()):
        seen |= {q for q, _ in questions}
    assert not set(asked) & seen
