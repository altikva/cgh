# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-25
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: What a stopped `cgh init` left behind. The files init may
#              write are recorded before its first write, so that when one
#              cannot be written the report lists what this run created or
#              changed, from the disk rather than from what each step claims.

from __future__ import annotations

import argparse
import hashlib
import os
import shlex
import stat
import subprocess
from pathlib import Path

from rich.console import Console
from rich.text import Text

# Opens the first line of the report. A parent init looks for it in a failed
# child's output, to quote the cause rather than the last line.
STOPPED_PREFIX = "cgh init stopped:"

# Every file init may write, edit or remove, relative to the project.
_FILES = (
    ".mcp.json",
    ".bobignore",
    "AGENTS.md",
    "CLAUDE.md",
    "GEMINI.md",
    ".claude/CLAUDE.md",
    ".claude/settings.json",
    ".claude/settings.local.json",
    ".claude/rules/cgh-usage.md",
    ".cursor/mcp.json",
    ".codex/config.toml",
    ".codex/hooks.json",
    ".gemini/settings.json",
    ".bob/mcp.json",
    ".bob/settings.json",
    ".bob/rules/cgh-usage.md",
)
# Directories whose content init owns in part: walked whole.
_TREES = (
    ".cgh",
    ".codegraph",
    ".claude/skills",
    ".cursor/rules",
    ".bob/skills",
)
# Directories init creates on the way to a file: listed when one is new and
# the write that needed it failed.
_DIRS = (
    ".claude",
    ".claude/rules",
    ".codex",
    ".cursor",
    ".gemini",
    ".bob",
    ".bob/rules",
)
# Above this a file is compared by size and date: hashing a large graph
# database would slow every init down.
_HASH_LIMIT = 1 << 20

_DIR = "dir"


def _signature(path: Path) -> object:
    """What tells a file apart from its earlier self, None when there is no
    file there."""
    try:
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            return ("link", os.readlink(path))
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    if info.st_size <= _HASH_LIMIT:
        try:
            return hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            pass
    return (info.st_size, info.st_mtime_ns)


def _git_hook_files(root: Path) -> list[Path]:
    """The git hooks init writes: none outside a git repo, none when
    core.hooksPath is shared (init leaves that directory alone)."""
    from cgh.state.git_hooks import HOOK_EVENTS, hooks_target_info

    try:
        target, is_shared = hooks_target_info(root)
    except OSError:
        return []
    if target is None or is_shared:
        return []
    return [target / event for event in HOOK_EVENTS]


def shell_command(argv: list[str]) -> str:
    """``argv`` as one line to paste in the shell, paths quoted."""
    if os.name == "nt":
        return subprocess.list2cmdline(argv)
    return shlex.join(argv)


def finish_command(args: argparse.Namespace) -> str:
    """The `cgh init` to run again, with the options the user passed."""
    argv = ["cgh", "init"]
    root = getattr(args, "root", "")
    if root and os.path.abspath(root) != os.path.abspath("."):
        argv += ["--root", root]
    if getattr(args, "yes", False):
        argv.append("--yes")
    if getattr(args, "from_", ""):
        argv += ["--from", args.from_]
    if getattr(args, "tools", ""):
        argv += ["--tools", args.tools]
    if getattr(args, "no_children", False):
        argv.append("--no-children")
    if not getattr(args, "hide_footprint", True):
        argv.append("--no-hide-footprint")
    if getattr(args, "secure", False):
        argv.append("--secure")
    return shell_command(argv)


class InitRun:
    """One `cgh init` of ``root``. Create it before anything is written."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.index_built = False
        self._hooks = _git_hook_files(root)
        self._before = self._snapshot()

    def _shown(self, path: str | bytes | os.PathLike) -> str:
        """``path`` relative to the project when it is inside it."""
        path = Path(os.fsdecode(path))
        for base in (self.root, self.root.resolve()):
            try:
                return path.relative_to(base).as_posix()
            except ValueError:
                continue
        return str(path)

    def _snapshot(self) -> dict[str, object]:
        """Signature of every file init may touch that exists, and every
        directory (its key ends with a slash)."""
        # os.path, not Path.is_dir(): a directory that cannot be searched must
        # not end the run here, before there is anything to report.
        found: dict[str, object] = {}

        def add(path: Path) -> None:
            signature = _signature(path)
            if signature is not None:
                found[self._shown(path)] = signature

        for rel in _DIRS:
            if os.path.isdir(self.root / rel):
                found[rel + "/"] = _DIR
        for path in [self.root / rel for rel in _FILES] + self._hooks:
            add(path)
        for rel in _TREES:
            for current, dirs, files in os.walk(self.root / rel):
                here = Path(current)
                found[self._shown(here) + "/"] = _DIR
                # os.walk does not enter a linked directory: record the link.
                for name in files + [d for d in dirs if os.path.islink(here / d)]:
                    add(here / name)
        return found

    def changes(self) -> list[str]:
        """What this run created, changed or removed, one line each."""
        before = dict(self._before)
        after = self._snapshot()
        renamed: list[str] = []
        legacy, current = ".codegraph/", ".cgh/"
        if legacy in before and current not in before and legacy not in after:
            before = {
                (current + k[len(legacy) :] if k.startswith(legacy) else k): v
                for k, v in before.items()
            }
            renamed.append(f"{current} (renamed from {legacy})")

        written = [k for k, v in after.items() if before.get(k) != v]
        files = [k for k in written if not k.endswith("/")]
        empty_dirs = [
            d
            for d in written
            if d.endswith("/") and not any(k != d and k.startswith(d) for k in written)
        ]
        removed = [
            f"{k} (removed)" for k in before if k not in after and not k.endswith("/")
        ]
        return renamed + sorted(files + empty_dirs + removed)

    def report(self, exc: OSError, args: argparse.Namespace) -> None:
        """Say on stderr which path stopped init, why, what is already on
        disk and how to finish. Paths and reasons only, never content."""
        # A copy or a rename names its destination second.
        target = exc.filename2 or exc.filename
        reason = exc.strerror or str(exc) or type(exc).__name__
        if isinstance(target, (str, bytes, os.PathLike)):
            headline = f"{self._shown(target)}: {reason}"
        else:
            headline = reason

        out = Console(stderr=True, soft_wrap=True)

        def say(line: str, style: str = "") -> None:
            out.print(Text(line, style=style))

        say("")
        say(f"{STOPPED_PREFIX} {headline}", "bold red")
        say("")
        changes = self.changes()
        if changes:
            say("Created or changed by this run, and left in place:")
            for line in changes:
                say(f"  {line}")
        else:
            say("Nothing was written.")
        if not self.index_built:
            say("The index was not built.")
        say("")
        say("Fix the cause, then finish with:")
        say(f"  {finish_command(args)}", "cyan")
