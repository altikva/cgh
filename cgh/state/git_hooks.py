# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-06-05
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Install and remove git hooks that keep the cgh code graph fresh
#              after content-changing git operations. The file watcher catches
#              individual saves, but a `git pull`, `merge`, branch `checkout`,
#              or `rebase` rewrites many files at once and the watcher misses
#              them. These hooks run a backgrounded incremental reindex so the
#              graph stays accurate. Public helpers: install_git_hooks,
#              uninstall_git_hooks, git_hooks_status.

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from cgh.core.managed_block import Outcome, edit_block
from cgh.core.utils import quiet_subprocess_kwargs

# post-merge   fires after `git pull` and `git merge`.
# post-checkout fires after `git checkout <branch>` / `git switch` (and file
#               checkouts, which the hook body filters out).
# post-rewrite fires after `git rebase` and `git commit --amend`.
HOOK_EVENTS = ("post-merge", "post-checkout", "post-rewrite")

_MARKER_BEGIN = "# >>> cgh reindex >>>"
_MARKER_END = "# <<< cgh reindex <<<"

# What is left of a hook that held nothing but cgh's block.
_EMPTY_HOOKS = (b"", b"#!/bin/sh", b"#!/usr/bin/env sh")


def _git_dir(repo_root: Path) -> Path | None:
    """Resolve the repo's git dir, honoring worktrees. None if not a repo."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--git-dir"],
            timeout=30,
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
            **quiet_subprocess_kwargs(),
        ).stdout.strip()
    except (
        subprocess.CalledProcessError,
        FileNotFoundError,
        subprocess.TimeoutExpired,
    ):
        return None
    if not out:
        return None
    p = Path(out)
    return p if p.is_absolute() else (repo_root / p)


def _hooks_dir(repo_root: Path) -> Path | None:
    """Where hooks live. Honors core.hooksPath, else <git-dir>/hooks.

    Resolves the git dir FIRST: `git config --get core.hooksPath` reads the
    global config even outside a repo, so checking it before confirming we are
    in a repo would point a non-repo path at the user's global hooks dir.
    """
    git_dir = _git_dir(repo_root)
    if git_dir is None:
        return None
    try:
        configured = subprocess.run(
            ["git", "config", "--get", "core.hooksPath"],
            timeout=30,
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            **quiet_subprocess_kwargs(),
        ).stdout.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if configured:
        p = Path(configured)
        return p if p.is_absolute() else (repo_root / p)
    return git_dir / "hooks"


def hooks_target_info(repo_root: Path | str) -> tuple[Path | None, bool]:
    """Return (hooks_dir, is_shared).

    hooks_dir is None when this is not a git repo. is_shared is True when
    core.hooksPath points outside this repo, i.e. a global or shared hooks
    directory used by many repos. cgh refuses to silently write there: the
    reindex hook is repo-scoped, but a shared dir is the user's to manage.
    """
    hooks_dir = _hooks_dir(repo_root)
    if hooks_dir is None:
        return None, False
    try:
        hooks_dir.resolve().relative_to(Path(repo_root).resolve())
        return hooks_dir, False
    except ValueError:
        return hooks_dir, True


def _reindex_block(event: str) -> str:
    """The cgh-managed shell block for one hook event, marker-delimited so
    uninstall can find and remove exactly this section."""
    # post-checkout receives (prev_head, new_head, branch_flag). branch_flag
    # is 1 for a branch switch and 0 for a file checkout. Only reindex on a
    # branch switch, file checkouts are already seen by the watcher.
    guard = '[ "$3" = "1" ] || exit 0\n' if event == "post-checkout" else ""
    return (
        f"{_MARKER_BEGIN}\n"
        "# Keep the cgh code graph fresh after git changes file content.\n"
        "# Backgrounded incremental reindex, never blocks or fails the git op.\n"
        f"{guard}"
        "if command -v cgh >/dev/null 2>&1; then\n"
        '  ( cgh _reindex_hook --root "$(git rev-parse --show-toplevel)" '
        ">/dev/null 2>&1 & )\n"
        "fi\n"
        f"{_MARKER_END}\n"
    )


def _has_block(hook_path: Path) -> bool:
    return hook_path.exists() and _MARKER_BEGIN.encode() in hook_path.read_bytes()


def _edit_hook(root: Path, hook_path: Path, block: str | None) -> Outcome:
    """Set or remove cgh's block in a hook. The hook may be a link to a script
    of the repo, or sit in a hooks directory outside it (a linked worktree, a
    shared core.hooksPath)."""
    in_repo = Path(os.path.realpath(hook_path)).is_relative_to(os.path.realpath(root))
    return edit_block(
        hook_path,
        _MARKER_BEGIN,
        _MARKER_END,
        block,
        within=root if in_repo else hook_path.parent,
        header="#!/bin/sh\n\n",
        newline="\n",
    )


def install_git_hooks(
    repo_root: Path | str, events: tuple[str, ...] = HOOK_EVENTS
) -> list[str]:
    """Install (or refresh) the cgh reindex block in each hook.

    Chains onto an existing hook instead of clobbering it: the cgh block is
    appended below whatever is already there, between markers. Re-running is
    idempotent (an existing block is replaced where it is). A hook that was
    there keeps its mode: one that is not executable was turned off, so it is
    named instead of being turned on. Returns the events whose hooks hold the
    block, [] when the repo has no hooks dir (not a git repo).
    """
    root = Path(repo_root)
    hooks_dir = _hooks_dir(root)
    if hooks_dir is None:
        return []
    hooks_dir.mkdir(parents=True, exist_ok=True)

    written: list[str] = []
    for event in events:
        hook_path = hooks_dir / event
        is_new = not hook_path.exists()
        if _edit_hook(root, hook_path, _reindex_block(event)) == "skipped":
            continue
        if is_new:
            hook_path.chmod(0o755)
        elif not os.access(hook_path, os.X_OK):
            print(
                f"cgh: {hook_path} is not executable, so git does not run it, "
                "cgh's block included",
                file=sys.stderr,
            )
        if hook_path.read_bytes().partition(b"\n")[0].endswith(b"\r"):
            print(
                f"cgh: the first line of {hook_path} has a Windows line ending, "
                "so the hook cannot start on macOS or Linux, cgh's block included",
                file=sys.stderr,
            )
        written.append(event)
    return written


def uninstall_git_hooks(repo_root: Path | str) -> list[str]:
    """Remove the cgh block from each hook. If a hook is left with only a
    shebang (cgh created it), delete the file. Returns events touched."""
    root = Path(repo_root)
    hooks_dir = _hooks_dir(root)
    if hooks_dir is None:
        return []
    touched: list[str] = []
    for event in HOOK_EVENTS:
        hook_path = hooks_dir / event
        if not _has_block(hook_path) or _edit_hook(root, hook_path, None) != "written":
            continue
        left = hook_path.read_bytes().strip()
        if not hook_path.is_symlink() and left in _EMPTY_HOOKS:
            hook_path.unlink()
        touched.append(event)
    return touched


def git_hooks_status(repo_root: Path | str) -> dict[str, bool]:
    """Map each hook event to whether the cgh block is installed."""
    root = Path(repo_root)
    hooks_dir = _hooks_dir(root)
    status: dict[str, bool] = {event: False for event in HOOK_EVENTS}
    if hooks_dir is None:
        return status
    for event in HOOK_EVENTS:
        status[event] = _has_block(hooks_dir / event)
    return status
