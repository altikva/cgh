# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-09-19
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Tests for worktree footprint hiding (in_git_worktree, hide_footprint).

from __future__ import annotations

import subprocess

import pytest


def _git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
    )


@pytest.fixture
def repo_and_worktree(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q")
    _git(main, "config", "user.email", "a@b.c")
    _git(main, "config", "user.name", "t")
    (main / "CLAUDE.md").write_text("original\n")
    _git(main, "add", "CLAUDE.md")
    _git(main, "commit", "-qm", "init")
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", str(wt))
    return (main, wt)


def test_worktree_is_detected(repo_and_worktree):
    from cgh.integrations.worktree import in_git_worktree

    main, wt = repo_and_worktree
    assert in_git_worktree(main) is False
    assert in_git_worktree(wt) is True


def test_hide_footprint_cleans_the_worktree(repo_and_worktree):
    from cgh.integrations.worktree import hide_footprint

    _main, wt = repo_and_worktree
    (wt / "CLAUDE.md").write_text("original\n\nblock\n")
    skill = wt / ".claude" / "skills" / "cgh-x"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("s\n")
    hidden = hide_footprint(wt)
    assert "CLAUDE.md" in hidden
    assert ".claude/skills/cgh-x" in hidden
    assert _git(wt, "ls-files", "-v", "CLAUDE.md").stdout.startswith("S")
    assert _git(wt, "status", "--porcelain").stdout.strip() == ""


def test_disabled_is_a_noop(repo_and_worktree):
    from cgh.integrations.worktree import hide_footprint

    _main, wt = repo_and_worktree
    (wt / "CLAUDE.md").write_text("original\n\nx\n")
    hidden = hide_footprint(wt, enabled=False)
    assert hidden == []
    assert _git(wt, "status", "--porcelain", "CLAUDE.md").stdout.strip() != ""


def test_main_checkout_is_left_alone(repo_and_worktree):
    from cgh.integrations.worktree import hide_footprint

    main, _wt = repo_and_worktree
    (main / "CLAUDE.md").write_text("original\n\ny\n")
    hidden = hide_footprint(main)
    assert hidden == []


def test_missing_git_binary_is_not_fatal(repo_and_worktree, monkeypatch):
    """git absent from PATH must degrade to "not a worktree", not crash init."""
    from cgh.integrations import worktree

    _main, wt = repo_and_worktree

    def _no_git(*_a, **_k):
        raise FileNotFoundError(2, "The system cannot find the file specified")

    monkeypatch.setattr(worktree.subprocess, "run", _no_git)
    assert worktree.in_git_worktree(wt) is False
    assert worktree.hide_footprint(wt, enabled=True) == []
    assert worktree.worktree_sibling(wt, _main) is None


def _exclude_with(main, wt, before: bytes):
    """Put ``before`` in the shared info/exclude, and one new cgh skill in the
    worktree for hide_footprint to add there."""
    exclude = main / ".git" / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    exclude.write_bytes(before)
    skill = wt / ".claude" / "skills" / "cgh-x"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("s\n")
    return exclude


@pytest.mark.parametrize(
    ("before", "added"),
    [
        (b"# d\xe9j\xe0 l\xe0\n*.log\n", b"/.claude/skills/cgh-x\n"),
        (b"# d\xe9j\xe0 l\xe0\r\n*.log\r\n", b"/.claude/skills/cgh-x\r\n"),
        (b"*.log\r\n*.tmp", b"\r\n/.claude/skills/cgh-x\r\n"),
        (b"*.log", b"\n/.claude/skills/cgh-x\n"),
        # git does not end a line on a lone carriage return.
        (b"*.log\r*.tmp\r", b"\n/.claude/skills/cgh-x\n"),
        (b"", b"/.claude/skills/cgh-x\n"),
    ],
    ids=["not-utf8", "not-utf8-crlf", "crlf-open-end", "open-end", "cr", "empty"],
)
def test_info_exclude_keeps_its_bytes(repo_and_worktree, before, added):
    from cgh.integrations.worktree import hide_footprint

    main, wt = repo_and_worktree
    exclude = _exclude_with(main, wt, before)

    assert hide_footprint(wt) == [".claude/skills/cgh-x"]
    assert exclude.read_bytes() == before + added
    # git reads the added line, whatever its ending.
    assert _git(wt, "status", "--porcelain").stdout.strip() == ""

    hide_footprint(wt)
    assert exclude.read_bytes() == before + added


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"], ids=["lf", "crlf"])
def test_a_pattern_already_excluded_is_not_added_again(repo_and_worktree, newline):
    from cgh.integrations.worktree import _add_excludes

    main, wt = repo_and_worktree
    before = b"# \xe9" + newline + b"/.claude/skills/cgh-x" + newline
    exclude = _exclude_with(main, wt, before)

    _add_excludes(wt, ["/.claude/skills/cgh-x"])
    assert exclude.read_bytes() == before


def test_a_utf16_info_exclude_is_left_alone_and_named(repo_and_worktree, capsys):
    """UTF-8 lines at the end of a UTF-16 file would damage it."""
    from cgh.integrations.worktree import hide_footprint

    main, wt = repo_and_worktree
    before = "*.log\r\n".encode("utf-16")
    exclude = _exclude_with(main, wt, before)

    assert hide_footprint(wt) == []
    assert exclude.read_bytes() == before
    assert "exclude as it was" in capsys.readouterr().err
