# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: A notes store that cannot be read is named in the answer with
#              the reason, instead of reading as an empty one: shared stores in
#              knowledge_search (words and symptom), knowledge_list and decide,
#              federated ones in knowledge_search and resume. The other stores
#              are still read, the answer keeps its size, no path leaks, and
#              an answer whose stores are all readable does not change.

from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

import cgh.core.config as config
import cgh.server as _srv
from cgh.server import tools_decision, tools_knowledge, tools_session
from cgh.server._budget import wire_bytes
from cgh.state import call_log as cl

SYMPTOM = "lock is held by pid 12"
# 2027-01-15T08:00Z, so that no answer depends on the day the test runs.
NOTED_AT = 1_800_000_000.0

needs_modes = pytest.mark.skipif(
    sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="file modes deny nothing on Windows or to root",
)


class _FakeMcp:
    def __init__(self) -> None:
        self.tools: dict = {}

    def tool(self):
        def deco(fn):
            self.tools[fn.__name__] = fn
            return fn

        return deco


class Fleet:
    """A repo with one note, and the stores a test puts next to it."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.root = base / "repo"
        (self.root / ".cgh").mkdir(parents=True)
        mcp = _FakeMcp()
        for module in (tools_knowledge, tools_decision, tools_session):
            module.register(mcp)
        self.tools = mcp.tools
        self._modes: list[tuple[Path, int]] = []

    def configure(self, *names: str, subrepos: tuple[str, ...] = ()) -> None:
        lines = ["[cgh]", f"knowledge_namespaces = {json.dumps(list(names))}"]
        if subrepos:
            lines.append(
                f"subrepos = {json.dumps([str(self.base / s) for s in subrepos])}"
            )
        (self.root / ".cgh" / "config.toml").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )

    def shared(self, name: str) -> Path:
        return config.GLOBAL_DIR / "shared" / name / "knowledge.db"

    def child(self, name: str) -> Path:
        return self.base / name / ".cgh" / "call_log.db"

    def note(self, db: Path, title: str, body: str = "the lock is held") -> None:
        """One gotcha in the store at ``db``, which is created on first use.
        Written straight to the table: recording a shared note asks git who
        owns it."""
        conn = cl._get_conn_at(db)
        conn.execute(
            "INSERT INTO knowledge (session_id, kind, title, body, tags, file_refs,"
            " ts, origin_ts, namespace, symptom, symptom_norm)"
            " VALUES ('', 'gotcha', ?, ?, 'lock', '', ?, ?, 'repo', ?, ?)",
            (title, body, NOTED_AT, NOTED_AT, SYMPTOM, cl.normalize_symptom(SYMPTOM)),
        )
        conn.commit()

    def chmod(self, path: Path, mode: int) -> None:
        self._modes.append((path, path.stat().st_mode & 0o777))
        path.chmod(mode)

    def restore_modes(self) -> None:
        for path, mode in reversed(self._modes):
            path.chmod(mode)
        self._modes.clear()

    def ask(self, tool: str, **kwargs) -> dict:
        return json.loads(self.tools[tool](**kwargs))


@pytest.fixture
def fleet(tmp_path, monkeypatch) -> Iterator[Fleet]:
    def no_program(*args, **kwargs):
        raise AssertionError(f"a test started a program: {args}")

    monkeypatch.setattr(config, "GLOBAL_DIR", tmp_path / "home" / ".cgh")
    # A child is read where the configuration says, without asking git.
    monkeypatch.setattr(
        "cgh.integrations.worktree.worktree_sibling", lambda root, child: None
    )
    monkeypatch.setattr(subprocess, "run", no_program)
    monkeypatch.setattr(subprocess, "Popen", no_program)
    cl.reset_for_tests()
    f = Fleet(tmp_path)
    monkeypatch.setattr(_srv, "_root", f.root)
    f.note(f.root / ".cgh" / "call_log.db", "repo lock")
    f.configure("fleet")
    yield f
    cl.reset_for_tests()
    f.restore_modes()


# The three ways to read the shared stores.
READS = {
    "words": ("knowledge_search", {"query": "lock"}),
    "list": ("knowledge_list", {}),
    "symptom": ("knowledge_search", {"symptom": SYMPTOM}),
}
every_read = pytest.mark.parametrize("read", READS)


def _ask(fleet: Fleet, read: str, **more) -> dict:
    tool, kwargs = READS[read]
    return fleet.ask(tool, **{**kwargs, **more})


def _titles(out: dict) -> set[str]:
    return {h["title"] for h in out.get("hits", out.get("entries"))}


def _unread(out: dict) -> dict[str, str]:
    """{store: reason}, checked against the `partial` mark: both keys are
    there, or neither."""
    named = {w["scope"]: w["error"] for w in out.get("warnings", [])}
    assert ("partial" in out, "warnings" in out) == (bool(named), bool(named))
    assert out.get("partial", True) is True
    return named


# ---------------------------------------------------------------------------
# What makes a store unreadable
# ---------------------------------------------------------------------------


def _absent(fleet: Fleet, db: Path) -> None:
    pass


def _file_denied(fleet: Fleet, db: Path) -> None:
    fleet.chmod(db, 0o000)


def _folder_denied(fleet: Fleet, db: Path) -> None:
    fleet.chmod(db.parent, 0o000)


def _not_a_database(fleet: Fleet, db: Path) -> None:
    db.write_bytes(b"not a database at all " * 400)


def _damaged_pages(fleet: Fleet, db: Path) -> None:
    data = db.read_bytes()
    db.write_bytes(data[:4096] + b"\xff" * (len(data) - 4096))


def _emptied(fleet: Fleet, db: Path) -> None:
    db.write_bytes(b"")


def _wal_read_only(fleet: Fleet, db: Path) -> None:
    fleet.chmod(db, 0o444)
    fleet.chmod(db.parent, 0o555)


def _a_folder(fleet: Fleet, db: Path) -> None:
    db.unlink()
    db.mkdir()


def _wal_blocked(fleet: Fleet, db: Path) -> None:
    """WAL mode in a folder open to writing, yet its side file cannot open."""
    db.with_name(db.name + "-shm").mkdir()
    db.with_name(db.name + "-wal").mkdir()


def _undecodable_text(fleet: Fleet, db: Path) -> None:
    """Python raises this one itself, without a SQLite error code."""
    conn = sqlite3.connect(db)
    conn.execute("UPDATE knowledge SET body = CAST(x'ff' AS TEXT)")
    conn.commit()
    conn.close()


CAUSES = [
    pytest.param(_absent, "absent", id="absent"),
    pytest.param(_file_denied, "not_permitted", id="file", marks=needs_modes),
    pytest.param(_folder_denied, "not_permitted", id="folder", marks=needs_modes),
    pytest.param(_not_a_database, "damaged", id="not-a-database"),
    pytest.param(_damaged_pages, "damaged", id="damaged-pages"),
    pytest.param(_emptied, "damaged", id="emptied"),
    pytest.param(_wal_read_only, "wal_read_only", id="wal", marks=needs_modes),
    pytest.param(_a_folder, "unreadable", id="folder-in-its-place"),
    pytest.param(_wal_blocked, "unreadable", id="wal-in-a-writable-folder"),
    pytest.param(_undecodable_text, "unreadable", id="undecodable-text"),
]


def _break(fleet: Fleet, db: Path, cause) -> None:
    """Put a store with one note at ``db`` (none for ``_absent``), closed, then
    make it unreadable."""
    if cause is not _absent:
        fleet.note(db, "note nobody can read")
    cl.reset_for_tests()
    cause(fleet, db)


@every_read
@pytest.mark.parametrize(("cause", "reason"), CAUSES)
def test_an_unreadable_shared_store_is_named(fleet, read, cause, reason):
    _break(fleet, fleet.shared("fleet"), cause)

    out = _ask(fleet, read)

    assert _unread(out) == {"fleet": reason}
    assert _titles(out) == {"repo lock"}


@every_read
@pytest.mark.parametrize(
    ("cause", "reason"),
    [
        pytest.param(_wal_blocked, "unreadable", id="writable-folder"),
        pytest.param(_file_denied, "not_permitted", id="file", marks=needs_modes),
    ],
)
def test_only_sqlite_opens_the_file_of_a_store(fleet, read, cause, reason, monkeypatch):
    """Closing the file drops the locks that a writing connection of this
    process holds on it."""
    opened: list = []

    def no_open(path, *args, **kwargs):
        opened.append(path)
        raise OSError("opened outside SQLite")

    _break(fleet, fleet.shared("fleet"), cause)
    monkeypatch.setattr(cl, "open", no_open, raising=False)

    out = _ask(fleet, read)

    assert opened == []
    assert _unread(out) == {"fleet": reason}


@every_read
def test_the_readable_store_next_to_it_is_still_read(fleet, read):
    fleet.configure("broken", "good")
    _break(fleet, fleet.shared("broken"), _not_a_database)
    fleet.note(fleet.shared("good"), "good lock")

    out = _ask(fleet, read)

    assert _unread(out) == {"broken": "damaged"}
    assert _titles(out) == {"repo lock", "good lock"}


@every_read
def test_a_store_asked_for_by_name_is_named_even_when_it_is_the_default(fleet, read):
    out = _ask(fleet, read, namespace="org-platform")

    assert _unread(out) == {"org-platform": "absent"}
    assert _titles(out) == set()


@every_read
@needs_modes
def test_a_read_only_store_out_of_wal_mode_is_read(fleet, read):
    db = fleet.shared("fleet")
    fleet.note(db, "fleet lock")
    cl.reset_for_tests()
    conn = sqlite3.connect(db)
    assert conn.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",)
    conn.close()
    _wal_read_only(fleet, db)

    out = _ask(fleet, read)

    assert _unread(out) == {}
    assert _titles(out) == {"repo lock", "fleet lock"}


@every_read
def test_a_store_linked_out_of_the_shared_folder_does_not_fail_the_answer(fleet, read):
    outside = fleet.base / "outside"
    outside.mkdir()
    link = fleet.shared("fleet").parent
    link.parent.mkdir(parents=True)
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("this account cannot create a symbolic link")

    out = _ask(fleet, read)

    assert _unread(out) == {"fleet": "unreadable"}
    assert _titles(out) == {"repo lock"}


@every_read
def test_a_defect_while_reading_a_store_is_logged_by_its_type(
    fleet, read, monkeypatch, caplog
):
    fleet.configure("broken", "good")
    fleet.note(fleet.shared("broken"), "broken lock")
    fleet.note(fleet.shared("good"), "good lock")
    broken = fleet.shared("broken")
    for name in ("knowledge_search_ro", "knowledge_symptom_search_ro"):
        real = getattr(cl, name)

        def reader(path, *args, _real=real, **kwargs):
            if path == broken.resolve():
                raise TypeError(f"secret text about {path}")
            return _real(path, *args, **kwargs)

        monkeypatch.setattr(cl, name, reader)

    # Listen on the module's own logger: once cgh has set its log file up, its
    # records no longer reach the root one.
    log = logging.getLogger(tools_knowledge.__name__)
    monkeypatch.setattr(log, "handlers", [caplog.handler])
    monkeypatch.setattr(log, "propagate", False)
    with caplog.at_level("WARNING", logger=log.name):
        out = _ask(fleet, read)

    assert _unread(out) == {"broken": "unreadable"}
    assert _titles(out) == {"repo lock", "good lock"}
    logged = [
        r.getMessage() for r in caplog.records if r.name == tools_knowledge.__name__
    ]
    assert len(logged) == 1
    assert "TypeError" in logged[0]
    assert "secret text" not in caplog.text
    assert str(fleet.base) not in caplog.text


@every_read
@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no named pipe here")
def test_a_named_pipe_does_not_hang_the_answer(fleet, read):
    pipe = fleet.shared("fleet")
    pipe.parent.mkdir(parents=True)
    os.mkfifo(pipe)
    answers: list[dict] = []
    reader = threading.Thread(
        target=lambda: answers.append(_ask(fleet, read)), daemon=True
    )
    reader.start()
    reader.join(5)
    hung = reader.is_alive()
    # Let a stuck reader go: a writer that opens then closes ends its wait.
    for _ in range(50):
        if not reader.is_alive():
            break
        try:
            os.close(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))
        except OSError:
            pass
        reader.join(0.1)

    assert not hung
    assert _unread(answers[0]) == {"fleet": "unreadable"}


# ---------------------------------------------------------------------------
# What stays silent
# ---------------------------------------------------------------------------


@every_read
def test_a_fresh_install_says_nothing(fleet, read):
    (fleet.root / ".cgh" / "config.toml").unlink()

    out = _ask(fleet, read)

    assert _unread(out) == {}
    assert _titles(out) == {"repo lock"}


@every_read
@pytest.mark.parametrize("where", ["global", "project"])
def test_the_default_store_written_in_a_configuration_is_named(fleet, read, where):
    if where == "project":
        fleet.configure("org-platform")
    else:
        fleet.configure()
        config.GLOBAL_DIR.mkdir(parents=True)
        (config.GLOBAL_DIR / "config.toml").write_text(
            '[cgh]\nknowledge_namespaces_global = ["org-platform"]\n', encoding="utf-8"
        )

    assert _unread(_ask(fleet, read)) == {"org-platform": "absent"}


@every_read
def test_the_default_store_that_was_there_is_named(fleet, read):
    fleet.configure()
    fleet.shared("org-platform").parent.mkdir(parents=True)

    assert _unread(_ask(fleet, read)) == {"org-platform": "absent"}


@every_read
@needs_modes
def test_the_default_store_behind_a_denied_folder_is_named(fleet, read):
    fleet.configure()
    config.GLOBAL_DIR.mkdir(parents=True)
    fleet.chmod(config.GLOBAL_DIR, 0o000)

    assert _unread(_ask(fleet, read)) == {"org-platform": "not_permitted"}


@every_read
def test_a_store_that_holds_no_note_says_nothing(fleet, read):
    cl._get_conn_at(fleet.shared("fleet"))

    out = _ask(fleet, read)

    assert _unread(out) == {}
    assert _titles(out) == {"repo lock"}


@every_read
def test_a_store_of_an_older_version_says_nothing(fleet, read):
    """No provenance and no symptom column: read by words and by list, and
    nothing to match for a symptom."""
    db = fleet.shared("fleet")
    db.parent.mkdir(parents=True)
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE knowledge (id INTEGER PRIMARY KEY, kind TEXT, title TEXT,"
        " body TEXT, tags TEXT, file_refs TEXT, session_id TEXT, ts REAL,"
        " superseded_by INTEGER)"
    )
    conn.execute(
        "INSERT INTO knowledge (kind, title, body, tags, file_refs, session_id, ts)"
        " VALUES ('gotcha', 'old lock', 'body', '', '', '', 1.0)"
    )
    conn.commit()
    conn.close()

    out = _ask(fleet, read)

    assert _unread(out) == {}
    old = set() if read == "symptom" else {"old lock"}
    assert _titles(out) == {"repo lock"} | old


# ---------------------------------------------------------------------------
# Federated repositories
# ---------------------------------------------------------------------------

FEDERATED_READS = {
    "search": ("knowledge_search", {"query": "lock", "scope": "all"}),
    "resume": ("resume", {"scope": "all"}),
    "section": ("resume", {"section": "federated"}),
}
every_federated_read = pytest.mark.parametrize("read", FEDERATED_READS)


def _ask_federated(fleet: Fleet, read: str) -> tuple[dict, set[str]]:
    tool, kwargs = FEDERATED_READS[read]
    out = fleet.ask(tool, **kwargs)
    rows = out["hits"] if read == "search" else out["federated_knowledge"]
    return out, {r["title"] for r in rows if r.get("scope")}


@every_federated_read
@pytest.mark.parametrize(("cause", "reason"), CAUSES[1:5] + CAUSES[6:])
def test_an_unreadable_federated_store_is_named(fleet, read, cause, reason):
    fleet.configure(subrepos=("api", "web"))
    fleet.note(fleet.child("web"), "web lock")
    _break(fleet, fleet.child("api"), cause)

    out, titles = _ask_federated(fleet, read)

    assert _unread(out) == {"api": reason}
    assert titles == {"web lock"}


@every_federated_read
def test_a_federated_repo_without_notes_says_nothing(fleet, read):
    """No checkout, no store, and a store file with no notes table yet."""
    fleet.configure(subrepos=("gone", "new", "bare"))
    (fleet.base / "new" / ".cgh").mkdir(parents=True)
    _break(fleet, fleet.child("bare"), _emptied)

    out, titles = _ask_federated(fleet, read)

    assert _unread(out) == {}
    assert titles == set()


# ---------------------------------------------------------------------------
# decide
# ---------------------------------------------------------------------------


def test_decide_names_the_store_it_could_not_read(fleet):
    _break(fleet, fleet.shared("fleet"), _not_a_database)

    out = fleet.ask("decide", question="lock")

    assert _unread(out) == {"fleet": "damaged"}
    assert out["evidence"]["supporting"][0]["title"] == "repo lock"


def test_cgh_decide_prints_the_store_it_could_not_read(fleet, capsys):
    from cgh.cli.commands_decision import cmd_decide

    _break(fleet, fleet.shared("fleet"), _not_a_database)

    cmd_decide(
        argparse.Namespace(
            root=str(fleet.root), question="lock", namespace="", limit=5, json=False
        )
    )

    assert "Not read: fleet (damaged)" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# No path, no error text, and the size of an answer
# ---------------------------------------------------------------------------

ALL_READS = {
    **READS,
    "decide": ("decide", {"question": "lock"}),
    "federated": FEDERATED_READS["search"],
    "resume": FEDERATED_READS["resume"],
}


@pytest.mark.parametrize("read", ALL_READS)
def test_the_warning_holds_a_name_and_a_reason_only(fleet, read):
    fleet.configure("fleet", subrepos=("api",))
    _break(fleet, fleet.shared("fleet"), _not_a_database)
    _break(fleet, fleet.child("api"), _not_a_database)
    tool, kwargs = ALL_READS[read]

    text = fleet.tools[tool](**kwargs)

    assert _unread(json.loads(text))
    for item in json.loads(text)["warnings"]:
        assert set(item) == {"scope", "error"}
    assert str(fleet.base) not in text
    assert ".db" not in text
    assert "not a database" not in text


# The ceiling of an answer at the default limit, and with a larger page.
SIZES = [
    ("words", {}, 2_500),
    ("words", {"limit": 60}, 10_000),
    ("list", {}, 2_500),
    ("list", {"limit": 60}, 10_000),
    ("symptom", {}, 2_500),
    ("symptom", {"limit": 60}, 10_000),
    ("decide", {}, 2_500),
    ("federated", {"limit": 60}, 10_000),
    ("resume", {}, 10_000),
    # A caller's budget counts the text before it is escaped for the wire.
    ("resume", {"budget_kb": 4}, 5 * 1024),
]


@pytest.mark.parametrize(("read", "more", "ceiling"), SIZES)
def test_the_answer_keeps_its_size_and_the_warning(fleet, read, more, ceiling):
    names = [f"{'long-store-name-' * 3}{i:02d}" for i in range(12)]
    children = tuple(f"{'long-child-name-' * 3}{i:02d}" for i in range(12))
    readable = ("good-a", "good-b", "good-c")
    fleet.configure(*names, subrepos=children + readable)
    for child in children:
        db = fleet.child(child)
        db.parent.mkdir(parents=True)
        _not_a_database(fleet, db)
    long_body = 'the "lock" is held\n' * 60
    for i in range(60):
        fleet.note(fleet.root / ".cgh" / "call_log.db", f"lock {i}", long_body)
    for child in readable:
        for i in range(5):
            fleet.note(fleet.child(child), f"{child} lock {i}", long_body)
    tool, kwargs = ALL_READS[read]

    text = fleet.tools[tool](**{**kwargs, **more})

    out = json.loads(text)
    assert wire_bytes(text) <= ceiling
    assert len(_unread(out)) == 8
    assert out["warnings_more"] == (16 if read == "federated" else 4)


# ---------------------------------------------------------------------------
# Readable stores: the whole answer, byte for byte
# ---------------------------------------------------------------------------

GOLDEN = Path(__file__).with_name("readable_stores_answers.json")


@pytest.mark.parametrize("read", ALL_READS)
def test_the_answer_of_readable_stores_does_not_change(fleet, read):
    """The file holds what each tool answered before a store could be named
    as unread."""
    fleet.configure("fleet", subrepos=("api",))
    fleet.note(fleet.shared("fleet"), "fleet lock")
    fleet.note(fleet.child("api"), "api lock")
    tool, kwargs = ALL_READS[read]

    text = fleet.tools[tool](**kwargs)

    assert text == json.loads(GOLDEN.read_text(encoding="utf-8"))[read]
