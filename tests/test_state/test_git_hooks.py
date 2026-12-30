# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-06-05
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Tests for the git reindex hooks (install / uninstall / status,
#              chaining onto existing hooks, the shared-hooksPath guard).

from __future__ import annotations

import stat
import subprocess

import pytest

from cgh.state.git_hooks import (
    HOOK_EVENTS,
    git_hooks_status,
    hooks_target_info,
    install_git_hooks,
    uninstall_git_hooks,
)


def _git(repo, *args):
    subprocess.run(["git", *args], cwd=str(repo), check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init")
    # Pin a local hooks dir so a developer's global core.hooksPath doesn't
    # leak into the test.
    _git(tmp_path, "config", "core.hooksPath", ".git/hooks")
    return tmp_path


class TestInstall:
    def test_installs_all_events(self, repo):
        written = install_git_hooks(repo)
        assert set(written) == set(HOOK_EVENTS)
        for event in HOOK_EVENTS:
            hook = repo / ".git" / "hooks" / event
            assert hook.exists()
            assert "cgh _reindex_hook" in hook.read_text()
            # executable bit set
            assert hook.stat().st_mode & stat.S_IXUSR

    def test_status_reflects_install(self, repo):
        assert git_hooks_status(repo) == {e: False for e in HOOK_EVENTS}
        install_git_hooks(repo)
        assert git_hooks_status(repo) == {e: True for e in HOOK_EVENTS}

    def test_post_checkout_guards_on_branch_flag(self, repo):
        install_git_hooks(repo)
        body = (repo / ".git" / "hooks" / "post-checkout").read_text()
        # Only reindex on a branch switch ($3 == 1), not a file checkout.
        assert '[ "$3" = "1" ] || exit 0' in body

    def test_idempotent(self, repo):
        install_git_hooks(repo)
        first = (repo / ".git" / "hooks" / "post-merge").read_text()
        install_git_hooks(repo)
        second = (repo / ".git" / "hooks" / "post-merge").read_text()
        assert first == second
        # exactly one cgh block, not stacked
        assert second.count("# >>> cgh reindex >>>") == 1


class TestChaining:
    def test_preserves_existing_hook(self, repo):
        hooks = repo / ".git" / "hooks"
        hooks.mkdir(parents=True, exist_ok=True)
        (hooks / "post-merge").write_text('#!/bin/sh\necho "mine"\n')
        install_git_hooks(repo)
        body = (hooks / "post-merge").read_text()
        assert 'echo "mine"' in body
        assert "cgh _reindex_hook" in body

    def test_uninstall_restores_existing_hook(self, repo):
        hooks = repo / ".git" / "hooks"
        hooks.mkdir(parents=True, exist_ok=True)
        (hooks / "post-merge").write_text('#!/bin/sh\necho "mine"\n')
        install_git_hooks(repo)
        uninstall_git_hooks(repo)
        body = (hooks / "post-merge").read_text()
        assert 'echo "mine"' in body
        assert "cgh reindex" not in body

    def test_uninstall_deletes_cgh_only_hook(self, repo):
        install_git_hooks(repo)
        uninstall_git_hooks(repo)
        # A hook cgh created from scratch (shebang + block only) is removed.
        assert not (repo / ".git" / "hooks" / "post-merge").exists()
        assert git_hooks_status(repo) == {e: False for e in HOOK_EVENTS}


class TestUserBytes:
    """A hook a person wrote keeps its bytes and its mode."""

    @pytest.fixture
    def hook(self, repo):
        path = repo / ".git" / "hooks" / "post-merge"
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    @pytest.mark.parametrize("mode", [0o755, 0o644])
    def test_latin1_hook_keeps_its_bytes_and_mode(self, repo, hook, mode, capsys):
        raw = b"#!/bin/sh\necho \xe9t\xe9\n"
        hook.write_bytes(raw)
        hook.chmod(mode)
        assert "post-merge" in install_git_hooks(repo)
        assert hook.read_bytes().startswith(raw)
        assert hook.stat().st_mode & 0o777 == mode
        assert ("not executable" in capsys.readouterr().err) == (mode == 0o644)
        assert git_hooks_status(repo)["post-merge"]
        uninstall_git_hooks(repo)
        assert hook.read_bytes() == raw + b"\n"

    def test_a_shebang_is_added_once(self, repo, hook):
        hook.write_bytes(b"echo \xe9\n")
        install_git_hooks(repo)
        install_git_hooks(repo)
        text = hook.read_bytes()
        assert text.startswith(b"#!/bin/sh\n\necho \xe9\n") and text.count(b"#!") == 1

    @pytest.mark.parametrize("first", [b"#!/bin/sh\n", b"#!/bin/sh\r\n"])
    def test_the_block_is_in_lf_even_in_a_crlf_hook(self, repo, hook, first, capsys):
        raw = first + b"echo a\r\necho b\r\n"
        hook.write_bytes(raw)
        install_git_hooks(repo)
        text = hook.read_bytes()
        assert text.startswith(raw) and b"\r" not in text[len(raw) :]
        named = "Windows line ending" in capsys.readouterr().err
        assert named == first.endswith(b"\r\n")

    def test_a_block_without_its_end_is_left_alone(self, repo, hook, capsys):
        raw = b"#!/bin/sh\n# >>> cgh reindex >>>\necho mine\n"
        hook.write_bytes(raw)
        assert "post-merge" not in install_git_hooks(repo)
        assert uninstall_git_hooks(repo) == ["post-checkout", "post-rewrite"]
        assert hook.read_bytes() == raw
        assert str(hook) in capsys.readouterr().err

    def test_a_hook_linked_to_a_script_of_the_repo(self, repo, hook):
        script = repo / "post-merge.sh"
        script.write_bytes(b"#!/bin/sh\necho mine\n")
        hook.symlink_to(script)
        install_git_hooks(repo)
        assert hook.is_symlink() and b"_reindex_hook" in script.read_bytes()

    def test_the_command_does_not_claim_an_install(self, repo, hook, capsys):
        from argparse import Namespace

        from cgh.cli.commands_githooks import cmd_githooks

        for event in HOOK_EVENTS:
            hook.with_name(event).write_bytes("#!/bin/sh\n".encode("utf-16"))
        cmd_githooks(Namespace(root=str(repo), action="install", shared=False))
        assert "Installed git hooks" not in capsys.readouterr().out


class TestSharedHooksPath:
    def test_shared_path_is_flagged(self, tmp_path):
        repo = tmp_path / "r"
        repo.mkdir()
        _git(repo, "init")
        shared = tmp_path / "global-hooks"
        shared.mkdir()
        _git(repo, "config", "core.hooksPath", str(shared))

        target, is_shared = hooks_target_info(repo)
        assert is_shared is True
        assert target == shared

    def test_local_path_not_flagged(self, repo):
        _target, is_shared = hooks_target_info(repo)
        assert is_shared is False


class TestNonGitRepo:
    def test_returns_empty_outside_git(self, tmp_path):
        assert install_git_hooks(tmp_path) == []
        target, _is_shared = hooks_target_info(tmp_path)
        assert target is None
