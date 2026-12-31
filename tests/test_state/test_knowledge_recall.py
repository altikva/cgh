# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-10-23
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Free-text recall in knowledge_search: French and English
#              symptoms find entries worded differently, accents and case are
#              folded, weak matches come back graded low, a zero hit carries a
#              record suggestion, and the recall counters store counts only.

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import pytest

from cgh.state import knowledge_recall as kr
from cgh.state.call_log import (
    _get_conn,
    get_stats,
    knowledge_db_path,
    knowledge_record,
    knowledge_search,
    knowledge_search_ro,
    record_recall_outcome,
    reset_for_tests,
)


@pytest.fixture
def store(tmp_path):
    reset_for_tests()
    (tmp_path / ".cgh").mkdir()
    knowledge_record(
        "Stale lock after an owner crash",
        "The owner left .cgh/owner.lock behind; delete it and restart.",
        kind="gotcha",
        tags="papercut,owner,lock",
        repo_root=tmp_path,
    )
    knowledge_record(
        "gh token expired",
        "Run gh auth refresh when the push fails with a 401.",
        kind="gotcha",
        tags="papercut,github,auth",
        repo_root=tmp_path,
    )
    knowledge_record(
        "Délai dépassé sur le proxy",
        "Le proxy coupe la connexion au bout de 30 s; passer --timeout 120.",
        kind="gotcha",
        tags="papercut,proxy",
        repo_root=tmp_path,
    )
    yield tmp_path
    reset_for_tests()


def _titles(hits: list[dict]) -> list[str]:
    return [h["title"] for h in hits]


# --- matching -------------------------------------------------------------------


def test_french_symptom_finds_an_english_entry(store):
    hits = knowledge_search("le verrou est périmé", repo_root=store, recall=True)
    assert hits[0]["title"] == "Stale lock after an owner crash"
    assert hits[0]["confidence"] == "high"


def test_english_symptom_finds_a_french_entry(store):
    hits = knowledge_search(
        "requests through the proxy hit a timeout", repo_root=store, recall=True
    )
    assert hits[0]["title"] == "Délai dépassé sur le proxy"


def test_stems_match_other_word_forms(store):
    # "locked" and "expires" never appear as written in the store.
    assert "Stale lock after an owner crash" in _titles(
        knowledge_search("database is locked.", repo_root=store, recall=True)
    )
    hits = knowledge_search("jeton expires", repo_root=store, recall=True)
    assert hits[0]["title"] == "gh token expired"


def test_accents_and_case_are_folded(store):
    for query in ("DELAI DEPASSE", "délai dépassé", "Délai Dépassé"):
        hits = knowledge_search(query, repo_root=store, recall=True)
        assert hits[0]["title"] == "Délai dépassé sur le proxy", query
        assert hits[0]["confidence"] == "high"
    assert kr.fold("Périmé ÉCHEC") == "perime echec"


def test_without_recall_the_plain_search_is_unchanged(store):
    assert knowledge_search("le verrou est périmé", repo_root=store) == []
    hits = knowledge_search("stale lock", repo_root=store)
    assert "confidence" not in hits[0]


def test_fts_syntax_still_works_with_recall(store):
    hits = knowledge_search('"auth refresh"', repo_root=store, recall=True)
    assert _titles(hits) == ["gh token expired"]


# --- confidence -----------------------------------------------------------------


def test_weak_match_comes_back_low(store):
    # One concept out of four covered: still returned, graded low.
    hits = knowledge_search(
        "proxy rejects the certificate chain signature", repo_root=store, recall=True
    )
    assert hits
    assert {h["confidence"] for h in hits} == {"low"}


def test_close_spelling_is_a_low_match(store):
    hits = knowledge_search("timout", repo_root=store, recall=True)
    assert hits and hits[0]["confidence"] == "low"


def test_weak_matches_are_capped(store):
    for i in range(6):
        knowledge_record(f"proxy note {i}", "about the proxy", repo_root=store)
    hits = knowledge_search(
        "proxy certificate chain signature mismatch", repo_root=store, recall=True
    )
    assert 0 < len(hits) <= 3


def test_strong_matches_rank_before_weak_ones(store):
    hits = knowledge_search("stale lock owner", repo_root=store, recall=True)
    grades = [kr.CONFIDENCE_ORDER.index(h["confidence"]) for h in hits]
    assert grades == sorted(grades)


def test_confidence_thresholds():
    assert kr.confidence(0, 3) is None
    assert kr.confidence(1, 4) == "low"
    assert kr.confidence(1, 2) == "medium"
    assert kr.confidence(2, 3) == "high"
    assert kr.confidence(3, 3) == "high"


def test_generic_words_do_not_count(store):
    # Every papercut matches "papercut"; that alone is not a match.
    items = kr.concepts("papercut zebra")
    assert kr.coverage(items, "papercut lock") == (0, 1)


@pytest.mark.parametrize("name", ["cgh", "codegraph"])
def test_the_name_of_the_tool_is_not_a_subject(name):
    # Notes from before the rename say codegraph where newer ones say cgh.
    items = kr.concepts(f"{name} zebra")
    assert kr.coverage(items, f"{name} lock") == (0, 1)
    # Alone in the query, it still finds them.
    assert kr.coverage(kr.concepts(name), f"{name} lock") == (1, 1)


@pytest.fixture
def sizes(store):
    """The store plus a right note, and one that only shares "the" and "many"."""
    knowledge_record(
        "Maximum size of an uploaded file",
        "La taille maximale est de 32 Mo par fichier.",
        repo_root=store,
    )
    knowledge_record(
        "The theme of the console",
        "Many colours, whose names are in the palette.",
        repo_root=store,
    )
    return store


def _grades(hits: list[dict]) -> list[tuple[str, str]]:
    return sorted((h["title"], h["confidence"]) for h in hits)


@pytest.mark.parametrize(
    "asked, bare",
    [
        ("What is the maximum size per file?", "What is maximum size per file?"),
        ("How many files is the maximum size?", "files maximum size"),
        ("whose lock is the stale one", "lock is stale"),
        ("Quelle est la taille maximale ?", "taille maximale"),
        ("Pour quel fichier et pourquoi ?", "fichier"),
        ("Combien de temps avant le délai du proxy ?", "temps délai proxy"),
    ],
)
def test_articles_and_question_words_do_not_change_the_grades(sizes, asked, bare):
    expected = _grades(knowledge_search(bare, repo_root=sizes, recall=True))
    assert expected
    assert _grades(knowledge_search(asked, repo_root=sizes, recall=True)) == expected
    # The reader of the stores that belong to another repo grades by itself.
    path = knowledge_db_path(sizes)
    expected = _grades(knowledge_search_ro(path, bare, recall=True))
    assert expected
    assert _grades(knowledge_search_ro(path, asked, recall=True)) == expected


@pytest.mark.parametrize(
    "word",
    [
        *("the", "many", "much", "whom", "whose", "combien", "pourquoi"),
        *("quel", "quelle", "quels", "quelles"),
        *("lequel", "laquelle", "lesquels", "lesquelles"),
    ],
)
def test_an_article_or_a_question_word_is_not_a_word_to_find(word):
    assert kr.concepts(f"{word} zebra") == kr.concepts("zebra")
    assert kr.concepts(f"{word.upper()} zebra") == kr.concepts("zebra")
    assert word not in kr.suggest_record(f"{word} zebra")["tags"].split(",")
    # With nothing else in the question, it is still searched for.
    assert [c.word for c in kr.concepts(word)] == [word]


def test_a_question_of_such_words_only_still_finds_them(store):
    expected = [
        ("Stale lock after an owner crash", "medium"),
        ("gh token expired", "medium"),
    ]
    assert _grades(knowledge_search("the", repo_root=store, recall=True)) == expected
    path = knowledge_db_path(store)
    assert _grades(knowledge_search_ro(path, "what the", recall=True)) == expected
    assert kr.concepts("what is it") == []
    expected = [(title, "low") for title, _ in expected]
    hits = knowledge_search("the how many", repo_root=store, recall=True)
    assert _grades(hits) == expected
    assert _grades(knowledge_search_ro(path, "the how many", recall=True)) == expected


def test_a_generic_word_counts_alone_next_to_an_article():
    assert kr.concepts("the bug") == kr.concepts("bug")
    assert kr.coverage(kr.concepts("the bug"), "A bug in the parser") == (1, 1)
    assert kr.coverage(kr.concepts("the bug"), "The parser") == (0, 1)


def test_a_title_with_the_gains_nothing_on_its_neighbour(tmp_path):
    reset_for_tests()
    (tmp_path / ".cgh").mkdir()
    for title in ("The cache of the site", "A cache for a site"):
        knowledge_record(title, "Cleared at night.", repo_root=tmp_path)
    expected = [("A cache for a site", "high"), ("The cache of the site", "high")]
    hits = knowledge_search("the cache", repo_root=tmp_path, recall=True)
    assert _grades(hits) == expected
    path = knowledge_db_path(tmp_path)
    assert _grades(knowledge_search_ro(path, "the cache", recall=True)) == expected
    reset_for_tests()


def test_a_question_word_that_names_a_subject_still_counts():
    # In French "comment" asks how; in English a note can be about one.
    found = [c.word for c in kr.concepts("comment on a pull request")]
    assert found == ["comment", "pull", "request"]


# Answered while "the" counted as a word to find, no longer since.
_LOST = {
    # "the" was the only word it shared with its note.
    "the app dies in airplane mode",
    # One word in common with their note, no more than with the notes ahead.
    "the web page is not allowed to talk to our backend from another site",
    "moving a resource to a module would drop the SQL instance",
}


@pytest.fixture
def measured(tmp_path, monkeypatch):
    """The notes of the recall measure in a store, their ids by key, and the
    two sets of questions."""
    monkeypatch.syspath_prepend(str(Path(__file__).parent))
    import knowledge_eval_fresh as fresh
    import knowledge_eval_set as first

    reset_for_tests()
    (tmp_path / ".cgh").mkdir()
    ids = {
        key: knowledge_record(title, body, tags=tags, repo_root=tmp_path)
        for key, (title, tags, body) in first.NOTES.items()
    }
    yield ids, first, fresh
    reset_for_tests()


def test_more_questions_are_answered_than_lost(measured, tmp_path, monkeypatch):
    """By words alone, with and without articles and question words among the
    words to find."""
    ids, first, fresh = measured
    asked = [
        case
        for questions in (first.QUESTIONS, fresh.QUESTIONS)
        for cases in questions.values()
        for case in cases
    ]

    def found() -> set[str]:
        out = set()
        for question, key in asked:
            hits = knowledge_search(question, limit=5, repo_root=tmp_path, recall=True)
            if ids[key] in [h["id"] for h in hits]:
                out.add(question)
        return out

    after = found()
    monkeypatch.setattr(kr, "QUESTION_WORDS", frozenset())
    before = found()
    assert before - after == _LOST
    assert len(after) >= len(before)


def test_a_question_without_an_answer_gets_weak_hits_at_most(measured, tmp_path):
    _ids, first, fresh = measured
    asked = first.OFF_TOPIC + fresh.OFF_TOPIC
    assert len(asked) == 80
    sure = {}
    for question in asked:
        hits = knowledge_search(question, limit=5, repo_root=tmp_path, recall=True)
        if any(h["confidence"] != "low" for h in hits):
            sure[question] = _grades(hits)
    assert sure == {}


def test_body_only_words_weigh_less():
    items = kr.concepts("stale lock")
    assert kr.coverage(items, "stale lock") == (2, 2)
    assert kr.coverage(items, "", "stale lock") == (2 * kr.BODY_WEIGHT, 2)
    assert kr.confidence(*kr.coverage(items, "stale", "lock")) == "high"
    assert kr.confidence(*kr.coverage(items, "", "lock")) == "low"


def test_synonym_table_is_plain_data():
    assert all(isinstance(g, tuple) and g for g in kr.SYNONYMS)
    stems = next(c.stems for c in kr.concepts("jeton"))
    assert "token" in stems


# --- the MCP tool ---------------------------------------------------------------


class _FakeMcp:
    def __init__(self) -> None:
        self.tools: dict = {}

    def tool(self):
        def deco(fn):
            self.tools[fn.__name__] = fn
            return fn

        return deco


@pytest.fixture
def tool(store, monkeypatch):
    import cgh.server as _srv
    from cgh.server.tools_knowledge import register

    monkeypatch.setattr(_srv, "_root", store)
    m = _FakeMcp()
    register(m)
    return m.tools["knowledge_search"]


def test_tool_answer_keeps_its_fields_and_adds_confidence(tool):
    out = json.loads(tool(query="verrou périmé"))
    assert {"query", "kind", "total", "hits"} <= set(out)
    assert out["confidence"] == "high"
    assert "suggestion" not in out
    assert all("confidence" in h for h in out["hits"])


def test_zero_hit_comes_with_a_record_suggestion(tool):
    out = json.loads(tool(query="papercut uv sync hangs on zscaler"))
    assert out["total"] == 0 and out["hits"] == []
    assert out["confidence"] == "none"
    s = out["suggestion"]
    assert s["tool"] == "knowledge_record"
    assert s["kind"] == "gotcha"
    tags = s["tags"].split(",")
    assert tags[0] == "papercut"
    assert {"uv", "zscaler"} <= set(tags)


def test_suggestion_keeps_the_kind_filter():
    assert kr.suggest_record("zebra stripes", kind="decision")["kind"] == "decision"
    assert kr.suggest_record("zebra stripes")["kind"] == "note"


# --- counters -------------------------------------------------------------------


def test_tool_counts_each_answer_by_confidence(tool, store):
    tool(query="verrou périmé")
    tool(query="papercut zebra quagga okapi")
    tool(query="proxy rejects the certificate chain signature")
    recall = get_stats(store)["knowledge_recall"]
    assert recall["searches"] == 3
    assert recall["by_confidence"] == {"high": 1, "medium": 0, "low": 1, "zero": 1}
    assert recall["zero_hit_rate"] == "33.3%"
    assert recall["low_confidence_rate"] == "33.3%"


def test_counters_store_no_text(store):
    secret = "secret-symptom-xyzzy"
    record_recall_outcome("zero", repo_root=store)
    record_recall_outcome("bogus", repo_root=store)  # ignored
    conn = _get_conn(store)
    rows = conn.execute("SELECT * FROM knowledge_recall_stats").fetchall()
    assert len(rows) == 1
    day, outcome, count = rows[0]
    assert (outcome, count) == ("zero", 1)
    assert len(day) == 10  # YYYY-MM-DD, nothing else
    cols = [r[1] for r in conn.execute("PRAGMA table_info(knowledge_recall_stats)")]
    assert cols == ["day", "outcome", "count"]
    raw = (store / ".cgh" / "call_log.db").read_bytes()
    assert secret.encode() not in raw


def test_tool_never_writes_the_query_to_the_counters(tool, store):
    tool(query="xyzzy-plugh-unique-symptom")
    conn = _get_conn(store)
    dump = "\n".join(conn.iterdump())
    stats_lines = [ln for ln in dump.splitlines() if "knowledge_recall_stats" in ln]
    assert stats_lines
    assert not any("xyzzy" in ln for ln in stats_lines)


def test_stats_without_any_search(tmp_path):
    reset_for_tests()
    (tmp_path / ".cgh").mkdir()
    recall = get_stats(tmp_path)["knowledge_recall"]
    assert recall["searches"] == 0
    assert recall["zero_hit_rate"] == "0%"
    reset_for_tests()


def test_stats_table_renders(store):
    from cgh.cli.commands_monitor import _recall_table

    assert _recall_table({}) is None
    record_recall_outcome("high", repo_root=store)
    table = _recall_table(get_stats(store)["knowledge_recall"])
    assert table is not None and table.row_count == 7


def test_old_store_gets_the_counter_table(tmp_path):
    reset_for_tests()
    db = Path(tmp_path) / ".cgh" / "call_log.db"
    db.parent.mkdir()
    sqlite3.connect(db).close()
    record_recall_outcome("low", repo_root=tmp_path)
    assert get_stats(tmp_path)["knowledge_recall"]["by_confidence"]["low"] == 1
    reset_for_tests()


# --- answer size ----------------------------------------------------------------


def _bulky(store, n: int = 8) -> None:
    for i in range(n):
        body = "\n".join(
            f"line {j} about the stale lock in the owner" for j in range(80)
        )
        knowledge_record(
            f"Stale lock case {i}",
            body,
            kind="gotcha",
            tags="papercut,lock,stale,owner",
            repo_root=store,
        )


def test_first_hit_keeps_its_body_others_are_briefs(tool, store):
    _bulky(store)
    out = json.loads(tool(query="stale lock owner", limit=20))
    first, rest = out["hits"][0], out["hits"][1:]
    assert len(first["body"]) <= kr.FIRST_BODY + len(" [...]")
    assert first["body_clipped"] is True
    assert "file_refs" in first and "score" in first
    assert rest
    for h in rest:
        assert set(h) <= {
            "id", "title", "kind", "tags", "confidence", "body",
            "body_clipped", "outcome", "scope", "recorded",
        }  # fmt: skip
        assert len(h.get("body", "")) <= kr.BRIEF_BODY + len(" [...]")
    assert all(h["recorded"].endswith("Z") for h in out["hits"])
    assert "knowledge_list(entry_id=" in out["read_more"]


YEAR_AGO, WRITTEN = 1_700_000_000.0, "2023-11-14T22:13Z"


@pytest.mark.parametrize("ns", ["repo", "org-platform"])
def test_a_copied_note_shows_when_it_was_first_written(store, monkeypatch, ns):
    """A note promoted or shared gets a new ts: its age is the original's."""
    import cgh.server as _srv
    from cgh.server.tools_knowledge import register

    monkeypatch.setattr("cgh.core.config.GLOBAL_DIR", store / "home")
    monkeypatch.setattr(_srv, "_root", store)
    register(m := _FakeMcp())
    copy = {"namespace": ns, "origin_ts": YEAR_AGO, "promoted_at": time.time()}
    knowledge_record("Zebra quota", "Ten zebras.", repo_root=store, **copy)
    found = json.loads(m.tools["knowledge_search"](query="zebra", namespace=ns))
    listed = json.loads(m.tools["knowledge_list"](namespace=ns))
    assert found["hits"][0]["recorded"] == WRITTEN
    assert "origin_ts" not in found["hits"][0]
    notes = [e for e in listed["entries"] if e["title"] == "Zebra quota"]
    assert [e["recorded"] for e in notes] == [WRITTEN]


def test_a_store_without_origin_dates_shows_its_own(tmp_path):
    db = tmp_path / "old.db"
    with sqlite3.connect(db) as conn:
        conn.execute(
            "CREATE TABLE knowledge(id INTEGER PRIMARY KEY, kind, title, body, "
            "tags, file_refs, session_id, ts, superseded_by)"
        )
        conn.execute(
            "INSERT INTO knowledge VALUES (1,'note','Zebra','x','','','',?,NULL)",
            (YEAR_AGO,),
        )
    conn.close()
    hits = knowledge_search_ro(db, "zebra", recall=True, with_provenance=True)
    kr.shape_hits(hits)
    assert [h["recorded"] for h in hits] == [WRITTEN]


@pytest.mark.parametrize("origin", [None, "", "last year", 0, float("inf")])
def test_an_unreadable_origin_date_falls_back(origin):
    assert kr.recorded_at({"ts": YEAR_AGO, "origin_ts": origin}) == WRITTEN
    assert kr.recorded_at({"origin_ts": origin}) is None
    hits = [{"id": 1, "body": "x", "origin_ts": origin}]
    kr.shape_hits(hits)
    assert "recorded" not in hits[0]


@pytest.mark.parametrize("first", ["word " * 290, "line of a note\n" * 95, "short"])
def test_dates_cost_no_note_at_the_byte_target(first):
    """The end of the first body pays for the dates, not the other notes."""
    from cgh.server._budget import answer_bytes
    from cgh.server.tools_knowledge import SEARCH_TARGET_BYTES, _fit_search_answer

    def fitted(dated: bool, title: str) -> dict:
        hits = [{"id": i, "title": title, "body": "brief " * 30} for i in range(5)]
        hits[0]["body"] = first
        for h in hits if dated else []:
            h["recorded"] = WRITTEN
        _fit_search_answer(payload := {"hits": hits}, drop_hits=True)
        assert answer_bytes(payload) <= SEARCH_TARGET_BYTES
        return payload

    for size in range(1, 60):
        before, after = fitted(False, "t" * size), fitted(True, "t" * size)
        if first != "short":
            old, new = before["hits"], after["hits"]
            assert [h.get("body") for h in new[1:]] == [h.get("body") for h in old[1:]]
            assert len(old[0]["body"]) - len(new[0]["body"]) <= 250
    fitted(True, "t" * 500)  # nothing to take from a short body: briefs go


@pytest.mark.parametrize("limit, cut", [(40, False), (50, True)])
def test_a_large_page_holds_the_ceiling_and_says_what_it_cut(tool, store, limit, cut):
    from cgh.server._budget import ANSWER_MAX_BYTES, wire_bytes

    _bulky(store, 50)
    raw = tool(query="stale lock owner", limit=limit)
    out = json.loads(raw)
    assert all("recorded" in h for h in out["hits"])
    assert ("dropped" in out) is cut
    assert len(out["hits"]) + out.get("dropped", 0) == limit
    assert wire_bytes(raw) <= ANSWER_MAX_BYTES


def test_symptom_answers_carry_no_recorded_date(tool, store):
    line = "database is locked"
    knowledge_record("Locked", "Close it.", symptom=line, repo_root=store)
    hits = json.loads(tool(symptom=line))["hits"]
    assert hits and all("date" in h and "recorded" not in h for h in hits)


def test_default_answer_stays_under_the_target(tool, store):
    from cgh.server._budget import answer_bytes
    from cgh.server.tools_knowledge import SEARCH_TARGET_BYTES

    _bulky(store)
    raw = tool(query="stale lock owner")
    out = json.loads(raw)
    assert len(raw.encode("utf-8")) <= SEARCH_TARGET_BYTES
    assert answer_bytes(out) <= SEARCH_TARGET_BYTES
    assert 1 <= len(out["hits"]) <= kr.DEFAULT_LIMIT
    assert out["hits"][0]["title"].startswith("Stale lock")


def test_default_limit_is_five(store):
    import inspect

    from cgh.server.tools_knowledge import register

    m = _FakeMcp()
    register(m)
    params = inspect.signature(m.tools["knowledge_search"]).parameters
    assert params["limit"].default == kr.DEFAULT_LIMIT == 5


def test_clip_cuts_at_a_line_end():
    text = "first line\n" + "x" * 50 + "\nthird line"
    head, clipped = kr.clip(text, 40)
    # No break in the second half: a hard cut at the limit.
    assert clipped and head == text[:40] + " [...]"
    assert kr.clip("short", 40) == ("short", False)
    head, _ = kr.clip("a" * 30 + "\n" + "b" * 30, 50)
    assert head == "a" * 30 + " [...]"


def test_a_brief_hit_is_read_whole_by_id(store, monkeypatch):
    import cgh.server as _srv
    from cgh.server.tools_knowledge import register

    _bulky(store, 3)
    monkeypatch.setattr(_srv, "_root", store)
    m = _FakeMcp()
    register(m)
    out = json.loads(m.tools["knowledge_search"](query="stale lock owner"))
    brief = next(h for h in out["hits"][1:] if "case" in h["title"])
    whole = json.loads(m.tools["knowledge_list"](entry_id=brief["id"]))
    assert whole["returned"] == 1
    entry = whole["entries"][0]
    assert entry["id"] == brief["id"]
    assert entry["body"].count("\n") == 79
    missing = json.loads(m.tools["knowledge_list"](entry_id=99999))
    assert "error" in missing
