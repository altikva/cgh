# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-07-29
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Session continuity tests: the standing_instruction kind,
#              supersede links hiding replaced entries, the resume bundle
#              (priority order, budget cap, instructions never dropped),
#              federated read-only knowledge search, the lifecycle hook
#              handlers, and the hook specs shipping the new events.

from __future__ import annotations

import io
import json
from argparse import Namespace
from pathlib import Path

import pytest

import cgh.state.call_log as call_log
from cgh.server.tools_session import build_resume_bundle
from cgh.state.call_log import (
    knowledge_list,
    knowledge_record,
    knowledge_search,
    knowledge_search_ro,
)


@pytest.fixture
def repo(tmp_path):
    """A fresh call_log store bound to this tmp repo (the cache is
    keyed by root, so isolation only needs the reset hook)."""
    (tmp_path / ".cgh").mkdir()
    call_log.reset_for_tests()
    yield tmp_path
    call_log.reset_for_tests()


class TestStandingInstructionsAndSupersede:
    def test_standing_instruction_kind_is_valid(self, repo):
        knowledge_record(
            "Always use the commit skill",
            "Never raw git commit.",
            kind="standing_instruction",
            repo_root=repo,
        )
        rows = knowledge_list(kind="standing_instruction", repo_root=repo)
        assert len(rows) == 1
        assert rows[0]["kind"] == "standing_instruction"

    def test_supersede_hides_the_old_entry(self, repo):
        old = knowledge_record("Rule v1", "use X", kind="decision", repo_root=repo)
        new = knowledge_record(
            "Rule v2", "use Y instead", kind="decision", repo_root=repo, supersedes=old
        )
        ids = [r["id"] for r in knowledge_list(repo_root=repo)]
        assert new in ids and old not in ids
        hits = [h["id"] for h in knowledge_search("Rule", repo_root=repo)]
        assert new in hits and old not in hits


class TestResumeBundle:
    def test_priority_and_content(self, repo):
        knowledge_record(
            "No proposal refs",
            "Never cite internal proposals in shipped text.",
            kind="standing_instruction",
            repo_root=repo,
        )
        knowledge_record(
            "Session digest s1",
            "We shipped the guard.",
            tags="session-digest",
            session_id="s1",
            repo_root=repo,
        )
        knowledge_record(
            "DuckDB lock gotcha", "RO opens blocked while owner alive.",
            kind="gotcha", repo_root=repo,
        )  # fmt: skip

        bundle = build_resume_bundle(repo, session_id="s1", task="DuckDB lock")
        assert [r["title"] for r in bundle["standing_instructions"]] == [
            "No proposal refs"
        ]
        assert any("s1" in d["title"] for d in bundle["digests"])
        assert any("DuckDB" in k["title"] for k in bundle["knowledge"])
        assert bundle["truncated"] is False

    def test_budget_caps_but_never_drops_instructions(self, repo):
        knowledge_record(
            "Instruction", "x" * 3000, kind="standing_instruction", repo_root=repo
        )
        for i in range(10):
            knowledge_record(
                f"Digest {i}", "y" * 3000, tags="session-digest", repo_root=repo
            )

        bundle = build_resume_bundle(repo, budget_kb=4)
        assert len(bundle["standing_instructions"]) == 1  # never dropped
        assert bundle["truncated"] is True
        total = sum(len(json.dumps(v)) for v in bundle.values() if isinstance(v, list))
        assert total < 16 * 1024  # far below the uncapped size

    def test_checkpoint_supersedes_previous_digest(self, repo, monkeypatch):
        import cgh.server as srv

        monkeypatch.setattr(srv, "_root", repo)
        first = knowledge_record(
            "Session digest s9", "v1", tags="compaction,session-digest",
            session_id="s9", repo_root=repo,
        )  # fmt: skip
        second = knowledge_record(
            "Session digest s9", "v2", tags="compaction,session-digest",
            session_id="s9", repo_root=repo, supersedes=first,
        )  # fmt: skip
        digests = knowledge_list(tag="session-digest", repo_root=repo)
        assert [d["id"] for d in digests] == [second]

    def test_legacy_untagged_digest_is_rescued_over_auto_marker(self, repo):
        knowledge_record(
            "Session digest legacy",
            "we shipped the guard and the cwd fix",
            kind="note",
            session_id="sprint-legacy",
            repo_root=repo,
        )
        knowledge_record(
            "Auto checkpoint",
            "details are gone",
            kind="note",
            tags="auto-checkpoint,session-digest",
            session_id="sprint-legacy",
            repo_root=repo,
        )
        bundle = build_resume_bundle(repo, session_id="sprint-legacy")

        digest_titles = [d["title"] for d in bundle["digests"]]
        assert "Session digest legacy" in digest_titles

        knowledge_titles = [k["title"] for k in bundle["knowledge"]]
        assert "Session digest legacy" not in knowledge_titles

        # The legacy digest must come before any auto-checkpoint entry
        digests = bundle["digests"]
        legacy_index = None
        auto_checkpoint_index = None

        for i, d in enumerate(digests):
            if d["title"] == "Session digest legacy":
                legacy_index = i
            if d.get("tags") and "auto-checkpoint" in d["tags"]:
                auto_checkpoint_index = i

        assert legacy_index is not None
        if auto_checkpoint_index is not None:
            assert legacy_index < auto_checkpoint_index


class TestFederatedKnowledge:
    def test_ro_search_reads_a_child_store(self, repo):
        child = repo / "child"
        (child / ".cgh").mkdir(parents=True)
        # The keyed cache gives the child its own store directly.
        knowledge_record(
            "API contract lives here", "types come from the api repo",
            kind="decision", repo_root=child,
        )  # fmt: skip
        call_log.reset_for_tests()  # close so the RO open sees a settled file

        hits = knowledge_search_ro(child / ".cgh" / "call_log.db", "contract", limit=5)
        assert len(hits) == 1
        assert hits[0]["title"] == "API contract lives here"
        assert knowledge_search_ro(child / "nope.db", "contract") == []


class TestLifecycleHooks:
    def _payload(self, root: Path, extra: dict | None = None) -> io.StringIO:
        return io.StringIO(json.dumps({"cwd": str(root), **(extra or {})}))

    def test_hook_checkpoint_records_and_supersedes(self, repo, monkeypatch):
        from cgh.cli.commands_session import cmd_hook_checkpoint

        for trigger in ("PreCompact", "PreCompact"):
            monkeypatch.setattr(
                "sys.stdin",
                self._payload(repo, {"session_id": "s1", "trigger": trigger}),
            )
            cmd_hook_checkpoint(Namespace())

        rows = knowledge_list(tag="auto-checkpoint", repo_root=repo)
        assert len(rows) == 1  # the second superseded the first

    def test_hook_resume_header_prints_when_store_has_content(
        self, repo, monkeypatch, capsys
    ):
        from cgh.cli.commands_session import cmd_hook_resume_header

        monkeypatch.setattr("sys.stdin", self._payload(repo))
        cmd_hook_resume_header(Namespace())
        assert capsys.readouterr().out == ""  # empty store stays silent

        knowledge_record("Rule", "x", kind="standing_instruction", repo_root=repo)
        monkeypatch.setattr("sys.stdin", self._payload(repo))
        cmd_hook_resume_header(Namespace())
        out = capsys.readouterr().out
        assert "resume bundle" in out and "1 standing instruction" in out

    def test_the_header_names_the_notes(self, repo, monkeypatch, capsys):
        from cgh.cli.commands_session import cmd_hook_resume_header
        from cgh.state.call_log import knowledge_outcome_record

        def header() -> str:
            monkeypatch.setattr("sys.stdin", self._payload(repo))
            cmd_hook_resume_header(Namespace())
            out = capsys.readouterr().out
            return json.loads(out)["hookSpecificOutput"]["additionalContext"]

        # A decision alone is enough for the header to speak.
        kept = knowledge_record("Use argon2", "x", kind="decision", repo_root=repo)
        knowledge_record("Just a note", "x", kind="note", repo_root=repo)
        assert f"- #{kept} decision: Use argon2" in header()
        assert "Just a note" not in header()

        wrong = knowledge_record("Restart it", "x", kind="gotcha", repo_root=repo)
        assert "Restart it" in header()
        knowledge_outcome_record("dead_end", entry_id=wrong, repo_root=repo)
        assert "Restart it" not in header()

        for i in range(20):
            knowledge_record(f"Rule {i} {'x' * 200}", "x", kind="style", repo_root=repo)
        lines = [x for x in header().splitlines() if x.startswith("- #")]
        assert len(lines) == 10 and lines[0].endswith("Use argon2")
        assert max(map(len, lines)) < 120

    def test_no_kind_of_note_hides_another(self, repo):
        from cgh.cli.commands_session import note_lines
        from cgh.state.call_log import knowledge_outcome_record

        assert note_lines(repo) == []
        for i in range(3):
            knowledge_record(f"Choice {i}", "x", kind="decision", repo_root=repo)
        assert (
            note_lines(repo)[0].startswith("Notes kept") and len(note_lines(repo)) == 4
        )

        for i in range(26):
            knowledge_record(
                f"Rule {i}", "x", kind="standing_instruction", repo_root=repo
            )
        knowledge_record("Close the pool", "x", kind="gotcha", repo_root=repo)
        # Newer notes found wrong do not hide an older one that is right.
        for i in range(12):
            wrong = knowledge_record(f"Wrong {i}", "x", kind="gotcha", repo_root=repo)
            knowledge_outcome_record("dead_end", entry_id=wrong, repo_root=repo)
        first, *lines = note_lines(repo)
        assert first.startswith("10 of 30 notes") and len(lines) == 10
        kinds = [x.split(" ", 2)[2].split(":")[0] for x in lines]
        assert kinds == ["standing instruction"] * 6 + ["decision"] * 3 + ["gotcha"]
        assert lines[-1].endswith("Close the pool")

    def test_the_header_asks_for_resume_only_when_needed(
        self, repo, monkeypatch, capsys
    ):
        from cgh.cli.commands_session import print_resume_header
        from cgh.state.call_log import knowledge_forget, knowledge_outcome_record

        knowledge_record("Use argon2", "x", kind="decision", repo_root=repo)
        print_resume_header(repo, {})
        assert "only to continue earlier work" in capsys.readouterr().out
        print_resume_header(repo, {"source": "compact"})
        assert "before re-deriving anything" in capsys.readouterr().out
        wrong = knowledge_record("Cache it", "x", kind="decision", repo_root=repo)
        knowledge_outcome_record("dead_end", entry_id=wrong, repo_root=repo)
        print_resume_header(repo, {})
        assert "before re-deriving anything" in capsys.readouterr().out
        knowledge_forget(wrong, repo_root=repo)
        print_resume_header(repo, {})
        assert "only to continue earlier work" in capsys.readouterr().out
        knowledge_record("Rule", "x", kind="standing_instruction", repo_root=repo)
        print_resume_header(repo, {})
        assert "before re-deriving anything" in capsys.readouterr().out

    def test_hook_resume_header_nudges_after_compact(self, repo, monkeypatch, capsys):
        from cgh.cli.commands_session import cmd_hook_resume_header

        # Seed an auto-checkpoint-only marker for session "sc"
        knowledge_record(
            "Session checkpoint",
            "auto checkpoint only",
            kind="note",
            tags="auto-checkpoint,session-digest",
            session_id="sc",
            repo_root=repo,
        )

        # Feed compact source payload, expect nudge about missing model-written digest
        monkeypatch.setattr(
            "sys.stdin", self._payload(repo, {"session_id": "sc", "source": "compact"})
        )
        cmd_hook_resume_header(Namespace())
        out = capsys.readouterr().out
        assert "checkpoint" in out and "NO" in out

        # Record a real model-written digest for session "sc"
        knowledge_record(
            "Digest sc",
            "did things",
            kind="note",
            tags="compaction,session-digest",
            session_id="sc",
            repo_root=repo,
        )

        # Feed same compact payload again, expect nudge to be gone now
        monkeypatch.setattr(
            "sys.stdin", self._payload(repo, {"session_id": "sc", "source": "compact"})
        )
        cmd_hook_resume_header(Namespace())
        out = capsys.readouterr().out
        assert "NO " not in out


class TestHookSpecs:
    def test_lifecycle_specs_ship_and_render_with_empty_matcher(self):
        from cgh.cli.commands_init import (
            _append_hook,
            _claude_hook_specs,
            _find_hook,
        )

        specs = {s["marker"]: s for s in _claude_hook_specs("cgh")}
        for marker in (
            "cgh-auto-checkpoint",
            "cgh-auto-checkpoint-end",
            "cgh-resume-header",
        ):
            assert marker in specs

        settings: dict = {}
        spec = specs["cgh-resume-header"]
        _append_hook(settings, spec)
        entry = settings["hooks"]["SessionStart"][0]
        # A lifecycle event matches all triggers, so its matcher is "" — but the
        # key must be PRESENT. Claude Code treats a matcher-taking event whose
        # entry omits the field as undefined, which is why the auto-checkpoint
        # hook silently failed to fire before.
        assert entry.get("matcher") == ""
        assert _find_hook(settings, spec)
