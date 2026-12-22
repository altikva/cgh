# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-09
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Per-entry recall counters on the knowledge store: a search
#              answer and a read by id count one recall per entry of this
#              repo's store (weak and shared hits do not), the counters hold
#              ids and timestamps only, a recall restarts the opt-in age
#              decay, and `cgh knowledge gc` lists the entries nobody recalls
#              nor rated useful, leaving durable kinds, session state and
#              dead ends out.

from __future__ import annotations

import argparse
import json
import sqlite3
import time
from pathlib import Path

import pytest

from cgh.state.call_log import (
    _get_conn,
    knowledge_forget,
    knowledge_outcome_record,
    knowledge_record,
    knowledge_search,
    knowledge_stale,
    knowledge_usage,
    record_entry_recalls,
    reset_for_tests,
)

DAY = 86400.0


@pytest.fixture
def store(tmp_path):
    reset_for_tests()
    (tmp_path / ".cgh").mkdir()
    yield tmp_path
    reset_for_tests()


def _record(store: Path, title: str, body: str = "", **kw) -> int:
    kw.setdefault("kind", "gotcha")
    return knowledge_record(title, body or title, repo_root=store, **kw)


def _age(store: Path, entry_id: int, days: float) -> None:
    """Move an entry's timestamp ``days`` into the past."""
    conn = _get_conn(store)
    then = time.time() - days * DAY
    conn.execute(
        "UPDATE knowledge SET ts = ?, origin_ts = ? WHERE id = ?",
        (then, then, entry_id),
    )
    conn.commit()


class _FakeMcp:
    def __init__(self) -> None:
        self.tools: dict = {}

    def tool(self):
        def deco(fn):
            self.tools[fn.__name__] = fn
            return fn

        return deco


@pytest.fixture
def tools(store, monkeypatch):
    import cgh.server as _srv
    from cgh.server.tools_knowledge import register

    monkeypatch.setattr(_srv, "_root", store)
    m = _FakeMcp()
    register(m)
    return m.tools


# --- counters -------------------------------------------------------------------


def test_recalls_are_counted_per_entry(store):
    a = _record(store, "Stale lock after an owner crash")
    b = _record(store, "gh token expired")
    assert record_entry_recalls([a, b, a], repo_root=store, now=1000.0) == 2
    assert record_entry_recalls([a], repo_root=store, now=2000.0) == 1
    usage = knowledge_usage(repo_root=store)
    assert usage[a] == (2, 2000.0)
    assert usage[b] == (1, 1000.0)


def test_foreign_and_unknown_ids_are_not_counted(store):
    a = _record(store, "Stale lock after an owner crash")
    counted = record_entry_recalls(
        ["org-platform:1", True, 0, -3, 9999, None, a], repo_root=store
    )
    assert counted == 1
    assert set(knowledge_usage(repo_root=store)) == {a}


def test_counters_hold_no_text(store):
    a = _record(store, "secret-title-xyzzy")
    record_entry_recalls([a], repo_root=store)
    conn = _get_conn(store)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(knowledge_usage)")]
    assert cols == ["entry_id", "recall_count", "last_recalled_ts"]


def test_forget_drops_the_counter(store):
    a = _record(store, "Stale lock after an owner crash")
    record_entry_recalls([a], repo_root=store)
    assert knowledge_forget(a, repo_root=store)
    assert knowledge_usage(repo_root=store) == {}


def test_old_store_gets_the_usage_table(tmp_path):
    reset_for_tests()
    db = tmp_path / ".cgh" / "call_log.db"
    db.parent.mkdir()
    raw = sqlite3.connect(db)
    raw.execute(
        "CREATE TABLE knowledge (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "session_id TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '', "
        "body TEXT NOT NULL DEFAULT '', tags TEXT NOT NULL DEFAULT '', "
        "kind TEXT NOT NULL DEFAULT 'note', file_refs TEXT NOT NULL DEFAULT '', "
        "ts REAL NOT NULL)"
    )
    raw.execute("INSERT INTO knowledge(title, body, ts) VALUES ('kept', 'old', 1)")
    raw.commit()
    raw.close()
    try:
        assert record_entry_recalls([1], repo_root=tmp_path) == 1
        assert knowledge_usage(repo_root=tmp_path)[1][0] == 1
    finally:
        reset_for_tests()


# --- the MCP hook ---------------------------------------------------------------


def test_search_answer_counts_its_hits(store, tools):
    lock = _record(store, "Stale lock after an owner crash", tags="lock,owner")
    other = _record(store, "Docs build needs graphviz", tags="docs,build")
    out = json.loads(tools["knowledge_search"](query="verrou périmé"))
    assert [h["id"] for h in out["hits"]] == [lock]
    usage = knowledge_usage(repo_root=store)
    assert usage[lock][0] == 1
    assert other not in usage
    tools["knowledge_search"](query="stale lock")
    assert knowledge_usage(repo_root=store)[lock][0] == 2


def test_weak_hits_are_not_recalls(store, tools):
    _record(store, "Proxy timeout on uploads", body="The proxy cuts at 30 s.")
    out = json.loads(
        tools["knowledge_search"](query="proxy rejects the certificate chain signature")
    )
    assert out["hits"] and all(h["confidence"] == "low" for h in out["hits"])
    assert knowledge_usage(repo_root=store) == {}


def test_reading_an_entry_by_id_counts(store, tools):
    a = _record(store, "Stale lock after an owner crash")
    tools["knowledge_list"](entry_id=a)
    tools["knowledge_list"](entry_id=str(a))
    assert knowledge_usage(repo_root=store)[a][0] == 2
    # A plain listing is browsing, not a recall.
    tools["knowledge_list"]()
    assert knowledge_usage(repo_root=store)[a][0] == 2


def test_search_never_writes_the_query_to_the_counters(store, tools):
    _record(store, "Stale lock after an owner crash")
    tools["knowledge_search"](query="stale lock xyzzy-plugh")
    dump = "\n".join(_get_conn(store).iterdump())
    lines = [ln for ln in dump.splitlines() if "knowledge_usage" in ln]
    assert lines and not any("xyzzy" in ln for ln in lines)


# --- age decay ------------------------------------------------------------------


def test_a_recall_restarts_the_age_clock(store):
    (store / ".cgh" / "config.toml").write_text(
        "[cgh]\nknowledge_recency_half_life_days = 30\n", encoding="utf-8"
    )
    # Same words, same age: the one ranked second before a recall is the one
    # recalled, so only the recall can move it up.
    for _ in range(2):
        _age(store, _record(store, "Stale lock in the owner", body="the lock"), 300)
    idle, used = (h["id"] for h in knowledge_search("stale lock", repo_root=store))
    record_entry_recalls([used], repo_root=store)
    hits = knowledge_search("stale lock", repo_root=store)
    assert [h["id"] for h in hits[:2]] == [used, idle]


def test_without_age_decay_recalls_leave_ranking_alone(store):
    first = _record(store, "Stale lock in the owner", body="delete the lock")
    second = _record(store, "Stale lock in the owner", body="delete the lock")
    before = [h["id"] for h in knowledge_search("stale lock", repo_root=store)]
    record_entry_recalls([second], repo_root=store)
    after = [h["id"] for h in knowledge_search("stale lock", repo_root=store)]
    assert before == after and set(after) == {first, second}


# --- gc -------------------------------------------------------------------------


def test_gc_lists_old_entries_nobody_recalls(store):
    old = _record(store, "Old note nobody reads")
    young = _record(store, "Fresh note")
    recalled = _record(store, "Old note still served")
    for e in (old, recalled):
        _age(store, e, 200)
    record_entry_recalls([recalled], repo_root=store, now=time.time() - 10 * DAY)
    report = knowledge_stale(idle_days=90, repo_root=store)
    assert [e["id"] for e in report["entries"]] == [old]
    assert young not in {e["id"] for e in report["entries"]}
    entry = report["entries"][0]
    assert entry["recall_count"] == 0 and entry["last_recalled"] is None
    assert entry["idle_days"] >= 199
    assert entry["reason"].startswith("never recalled")


def test_gc_counts_idle_time_from_the_last_recall(store):
    e = _record(store, "Recalled long ago")
    _age(store, e, 400)
    record_entry_recalls([e], repo_root=store, now=time.time() - 120 * DAY)
    entry = knowledge_stale(idle_days=90, repo_root=store)["entries"][0]
    assert entry["recall_count"] == 1
    assert 119 <= entry["idle_days"] <= 120
    assert entry["reason"].startswith("not recalled for")


def test_gc_leaves_durable_and_proven_entries_out(store):
    ids = {
        "rule": _record(store, "Never push to develop", kind="standing_instruction"),
        "term": _record(store, "RFM", kind="glossary"),
        "digest": _record(store, "Session wrap", kind="note", tags="session-digest"),
        "useful": _record(store, "Worked once"),
        "dead": _record(store, "False trail"),
        "corrected": _record(store, "Was wrong"),
        "plain": _record(store, "Unused gotcha"),
    }
    for e in ids.values():
        _age(store, e, 365)
    knowledge_outcome_record("useful", entry_id=ids["useful"], repo_root=store)
    knowledge_outcome_record("dead_end", entry_id=ids["dead"], repo_root=store)
    knowledge_outcome_record("corrected", entry_id=ids["corrected"], repo_root=store)
    report = knowledge_stale(idle_days=90, repo_root=store)
    listed = {e["id"]: e for e in report["entries"]}
    assert set(listed) == {ids["corrected"], ids["plain"]}
    assert listed[ids["corrected"]]["outcome"] == {"status": "corrected"}
    assert "outcome" not in listed[ids["plain"]]


def test_gc_skips_superseded_entries(store):
    old = _record(store, "Old way")
    _age(store, old, 365)
    _record(store, "New way", supersedes=old)
    assert knowledge_stale(idle_days=90, repo_root=store)["total"] == 0


def test_gc_orders_stalest_first_and_limits(store):
    a, b, c = (_record(store, f"Note {i}") for i in range(3))
    _age(store, a, 200)
    _age(store, b, 500)
    _age(store, c, 300)
    report = knowledge_stale(idle_days=90, limit=2, repo_root=store)
    assert report["total"] == 3
    assert [e["id"] for e in report["entries"]] == [b, c]


def _gc_args(**kw) -> argparse.Namespace:
    base = {"knowledge_cmd": "gc", "days": 90.0, "limit": 50, "json": False}
    base.update(kw)
    return argparse.Namespace(**base)


def test_gc_command_json(store, monkeypatch, capsys):
    from cgh.cli.commands_knowledge import cmd_knowledge

    e = _record(store, "Old note nobody reads")
    _age(store, e, 200)
    monkeypatch.chdir(store)
    cmd_knowledge(_gc_args(json=True))
    out = json.loads(capsys.readouterr().out)
    assert out["total"] == 1 and out["entries"][0]["id"] == e
    # Read-only: the entry is still there.
    assert knowledge_stale(idle_days=90, repo_root=store)["total"] == 1


def test_gc_command_text(store, monkeypatch, capsys):
    from cgh.cli.commands_knowledge import cmd_knowledge

    monkeypatch.chdir(store)
    cmd_knowledge(_gc_args())
    assert "No stale entry" in capsys.readouterr().out
    e = _record(store, "Old note nobody reads")
    _age(store, e, 200)
    cmd_knowledge(_gc_args())
    text = capsys.readouterr().out
    assert "1 stale entry" in text
    assert f"#{e}" in text and "never recalled" in text
    assert "Nothing was deleted" in text


def test_gc_command_refuses_a_negative_window(store, monkeypatch):
    from cgh.cli.commands_knowledge import cmd_knowledge

    monkeypatch.chdir(store)
    with pytest.raises(SystemExit):
        cmd_knowledge(_gc_args(days=-1.0))
