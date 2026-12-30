# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: What the merged tools took over: checkpoint keeps the tags and
#              file refs of compact_session, incremental_reindex(since=) the
#              work of index_changed_files, memory_search without a query the
#              listing of memory_list. Also the reset of the already-shown
#              record when Claude Code reports a compaction.

from __future__ import annotations

import json
import subprocess

import pytest

import cgh.server as _srv
from cgh.state.call_log import (
    filter_unseen,
    knowledge_list,
    record_mentions,
    reset_for_tests,
)


class _FakeMcp:
    def __init__(self) -> None:
        self.tools: dict = {}

    def tool(self):
        def deco(fn):
            self.tools[fn.__name__] = fn
            return fn

        return deco


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr("cgh.core.config.GLOBAL_DIR", tmp_path / "home" / ".cgh")
    reset_for_tests()
    repo = tmp_path / "repo"
    (repo / ".cgh").mkdir(parents=True)
    monkeypatch.setattr(_srv, "_root", repo)
    yield repo
    reset_for_tests()


def _git(root, *args: str) -> None:
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", *ident, *args], cwd=root, check=True, capture_output=True)


def test_checkpoint_keeps_the_callers_tags_and_file_refs(root):
    from cgh.server.tools_session import register

    m = _FakeMcp()
    register(m)
    m.tools["checkpoint"](
        session_id="s1", digest="did it", tags="billing", file_refs="app/a.py"
    )
    (entry,) = knowledge_list(tag="session-digest", repo_root=root)
    assert "billing" in str(entry["tags"])
    assert "app/a.py" in str(entry["file_refs"])


def test_reindex_since_takes_the_changed_files_only(root, monkeypatch):
    from cgh.server.tools_index import _reindex_since

    seen: list[str] = []

    def _fake_index(path, _root):
        seen.append(path.name)
        return True

    monkeypatch.setattr("cgh.indexer.index_file", _fake_index)
    (root / "a.py").write_text("a = 1\n", encoding="utf-8")
    (root / "b.py").write_text("b = 1\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "a.py", "b.py")
    _git(root, "commit", "-qm", "one")
    (root / "b.py").write_text("b = 2\n", encoding="utf-8")

    out = json.loads(_reindex_since(root, "HEAD"))
    assert (out["mode"], out["indexed"], seen) == ("since", ["b.py"], ["b.py"])
    assert json.loads(_reindex_since(root, "staged"))["indexed"] == []
    _git(root, "add", "b.py")
    assert json.loads(_reindex_since(root, "staged"))["indexed"] == ["b.py"]


def test_reindex_since_refuses_a_flag_and_reports_a_bad_ref(root):
    from cgh.server.tools_index import _reindex_since

    _git(root, "init", "-q")
    assert "invalid git ref" in json.loads(_reindex_since(root, "--output=x"))["error"]
    assert "error" in json.loads(_reindex_since(root, "no-such-ref"))


def test_memory_search_without_a_query_lists_the_entries(root, monkeypatch):
    from cgh.core.fts import get_fts_conn, list_memory_entries
    from cgh.server.tools_memory import register

    m = _FakeMcp()
    register(m)
    out = json.loads(m.tools["memory_search"]())
    assert out["total"] == len(list_memory_entries(get_fts_conn(root)))
    assert out["query"] == "" and out["hits"] == []


@pytest.mark.parametrize(
    ("source", "forgotten"), [("compact", True), ("resume", False)]
)
def test_a_compaction_forgets_what_was_already_shown(root, capsys, source, forgotten):
    from cgh.cli.commands_session import print_resume_header

    shown = [("symbol", "a.py:1")]
    record_mentions("s1", shown, repo_root=root)
    print_resume_header(root, {"source": source, "session_id": "s1"})
    left = filter_unseen("s1", shown, repo_root=root)
    assert (left == shown) is forgotten
