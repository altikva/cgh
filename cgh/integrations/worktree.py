# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-09-19
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Keep cgh's own footprint out of git inside a worktree. Running
#              `cgh init` in a git worktree writes machine-local tooling (the
#              agent usage block in CLAUDE.md/AGENTS.md, the MCP wiring, the cgh
#              skills and usage rule). On a sprint branch that already carries
#              them, those writes show up as committable changes an agent can
#              land by accident. hide_footprint does the housekeeping the
#              ondonne sprint script did by hand: mark the tracked files init
#              modified as skip-worktree, and add the untracked ones it created
#              to .git/info/exclude. Best-effort throughout: a git failure
#              leaves the files in place, it never aborts init. Only acts inside
#              a worktree (git-dir != git-common-dir); the main checkout is where
#              these files are meant to be committed and is left untouched.

from __future__ import annotations

import glob
import os
import stat
import subprocess
from pathlib import Path

from cgh.core.config import state_dir_for
from cgh.core.managed_block import leave_alone, line_ending, why_no_text

# The paths cgh init writes or edits. Files are classified per path; skill and
# rule dirs are matched by glob because their exact names depend on which
# skills shipped. .mcp.json and the settings files carry the MCP wiring.
_FOOTPRINT_FILES = (
    "CLAUDE.md",
    "AGENTS.md",
    ".mcp.json",
    ".cursor/rules/cgh-usage.mdc",
    ".claude/settings.local.json",
    ".claude/settings.json",
    ".claude/rules/cgh-usage.md",
)
_FOOTPRINT_GLOBS = (
    ".claude/skills/cgh-*",
    ".cursor/rules/cgh-*",
)
# How much of a .git or commondir file is read, in bytes.
_POINTER_MAX = 4096
# How many folders a warning names for one repository.
_NAMED_MAX = 8
_RESET_ADVICE = """\
then run: cgh reset
  It stops the cgh server of this folder and rebuilds the index. Your notes stay;
  pages kept by cgh fetch, files added by cgh force-index and the activity log are lost."""


def _git(root: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    from cgh.plugin_api import quiet_subprocess_kwargs

    cmd = ["git", "-C", str(root), *args]
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
            **quiet_subprocess_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        # git missing from PATH or hung: report a failed run so every caller
        # takes its "not a git repo" path instead of aborting init.
        return subprocess.CompletedProcess(cmd, 127, "", str(exc))


def in_git_worktree(root: Path) -> bool:
    """True when ``root`` sits in a LINKED git worktree, not the main checkout.
    A worktree's git-dir (``.../.git/worktrees/<name>``) differs from its
    common dir (``.../.git``); in the main checkout they are the same."""
    out = _git(
        root, ["rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"]
    )
    if out.returncode != 0:
        return False
    lines = [ln.strip() for ln in out.stdout.splitlines() if ln.strip()]
    if len(lines) != 2:
        return False
    git_dir, common_dir = lines
    return Path(git_dir).resolve() != Path(common_dir).resolve()


def _list_worktrees(repo: Path) -> list[Path]:
    """Absolute paths of every worktree of ``repo`` (main checkout + linked),
    from ``git worktree list``. Empty if ``repo`` is not a git repo."""
    out = _git(repo, ["worktree", "list", "--porcelain"])
    if out.returncode != 0:
        return []
    paths: list[Path] = []
    for line in out.stdout.splitlines():
        if line.startswith("worktree "):
            paths.append(Path(line[len("worktree ") :].strip()).resolve())
    return paths


def worktree_sibling(current_root: str | Path, subrepo: str | Path) -> Path | None:
    """A worktree of ``subrepo`` that sits beside ``current_root``, or None.

    When the current repo is a linked worktree, a federated child configured by
    its main-checkout path points at the wrong branch. If the child has its own
    worktree in the same parent directory as the current one (the sprint layout
    ``<root>/<chantier>/{api,front}``) and that worktree is cgh-indexed, return
    it so federation reads the matching branch. Returns None outside a worktree,
    when the configured child is itself a linked worktree, when no cgh-indexed
    sibling exists, or when several do (a flat layout where every ticket's
    worktrees share one directory), so the caller keeps the configured path."""
    current_root = Path(current_root).resolve()
    subrepo = Path(subrepo).resolve()
    if not in_git_worktree(current_root):
        return None
    # Only the child's MAIN checkout is replaced. A child configured as a
    # linked worktree (a seed checkout, another chantier) was chosen on
    # purpose: keep it.
    if in_git_worktree(subrepo):
        return None
    parent = current_root.parent
    candidates = [
        wt
        for wt in _list_worktrees(subrepo)
        if wt not in (subrepo, current_root)
        and wt.parent == parent
        and (state_dir_for(wt)).is_dir()
    ]
    # Exactly one sibling, or none: in a flat layout where every ticket
    # worktree of every repo shares one directory, several candidates sit
    # beside the current one and any pick would read another ticket's
    # branch. Keep the configured path then.
    return candidates[0] if len(candidates) == 1 else None


def _pointer(path: Path) -> str:
    """The text of a small git pointer file, "" for anything else. Only a
    regular file is opened: reading a named pipe would never end."""
    if not stat.S_ISREG(path.stat().st_mode):
        return ""
    with open(path, "rb") as fh:
        return os.fsdecode(fh.read(_POINTER_MAX)).rstrip("\r\n")


def _common_git_dir(folder: Path) -> tuple[Path, bool] | None:
    """The git directory ``folder`` shares with the other checkouts of its
    repository, and whether it is the main checkout. None when it is not the
    top of a checkout, is a submodule, or its .git leads nowhere. Reads the
    files git wrote, git is not run."""
    dot_git = folder / ".git"
    try:
        if stat.S_ISDIR(dot_git.stat().st_mode):
            return dot_git.resolve(), True
        target = _pointer(dot_git)
        if not target.startswith("gitdir: "):
            return None
        git_dir = folder / target.removeprefix("gitdir: ")
        # Only a linked worktree has a commondir; a submodule has none.
        shared = _pointer(git_dir / "commondir")
        common = (git_dir / shared).resolve()
        return (common, False) if shared and common.is_dir() else None
    except (OSError, ValueError, RuntimeError):
        return None


def _ignore_line(folder: str, keep: str) -> str | None:
    """The .cghignore line that leaves out ``folder`` and nothing beside it.
    None when no line can: a leading "!" is a negation, a character that does
    not print may end the line, and ``keep`` may sit inside ``folder``."""
    if folder.startswith("!") or not folder.isprintable():
        return None
    if keep.startswith(f"{folder}/"):
        return None
    line = glob.escape(folder) + "/*"
    # A leading "#" is a comment, a leading space is stripped.
    return f"[{line[0]}]{line[1:]}" if line[0] in "# " else line


def same_repository(root: Path, files: list[Path]) -> list[dict]:
    """The checkouts of one repository that ``files``, found by a walk of
    ``root``, come from: one entry per repository present more than once.

    ``keep`` is the main checkout, else the first by name; ``others`` the
    rest, relative to ``root``; ``ignore`` the .cghignore lines that leave
    them out; ``more`` how many were left unnamed. A declared subrepo is not
    counted, it has its own index."""
    from cgh.analysis.federation import child_paths_to_skip, is_under_any

    seen = {root}
    for folder in {f.parent for f in files}:
        while folder not in seen:
            seen.add(folder)
            folder = folder.parent
    checkouts: dict[Path, list[tuple[bool, str]]] = {}
    for folder in seen - {root}:
        if found := _common_git_dir(folder):
            common, main = found
            name = folder.relative_to(root).as_posix()
            checkouts.setdefault(common, []).append((not main, name))
    if all(len(group) < 2 for group in checkouts.values()):
        return []

    subrepos = child_paths_to_skip(root)
    out: list[dict] = []
    for group in checkouts.values():
        names = [n for _, n in sorted(group) if not is_under_any(root / n, subrepos)]
        if len(names) < 2:
            continue
        keep, *others = names
        named = others[:_NAMED_MAX]
        lines = [_ignore_line(name, keep) for name in named]
        entry = {
            "keep": _printable(keep),
            "others": [_printable(name) for name in named],
            "ignore": [line for line in lines if line],
        }
        if len(others) > len(named):
            entry["more"] = len(others) - len(named)
        out.append(entry)
    return sorted(out, key=lambda entry: entry["keep"])


def _printable(name: str) -> str:
    """``name`` on one line, a character that does not print escaped."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in name)


def same_repository_warning(entry: dict) -> str:
    """The warning for one entry of same_repository."""
    keep, others, lines = entry["keep"], entry["others"], entry["ignore"]
    more = entry.get("more", 0)
    rest = f", and {more} more" if more else ""
    text = [
        f"Same repository indexed {1 + len(others) + more} times: "
        f"{', '.join([keep, *others])}{rest}",
        "What they share appears once per folder.",
    ]
    if lines:
        text[-1] += f" To keep only {keep}, add to .cghignore:"
        text += [f"  {line}" for line in lines]
        if more:
            text.append(f"  and {more} more")
    if unnamed := [n for n in others if _ignore_line(n, keep) not in lines]:
        text.append(f"No line of .cghignore can name exactly: {', '.join(unnamed)}")
    if lines:
        text.append(_RESET_ADVICE)
    return "\n".join(text)


def _exclude_file(root: Path) -> Path | None:
    out = _git(root, ["rev-parse", "--path-format=absolute", "--git-common-dir"])
    if out.returncode != 0 or not out.stdout.strip():
        return None
    return Path(out.stdout.strip()) / "info" / "exclude"


def _footprint_relpaths(root: Path) -> list[str]:
    """The cgh-managed paths that actually exist under ``root``, repo-relative."""
    found: list[str] = []
    for rel in _FOOTPRINT_FILES:
        if (root / rel).exists():
            found.append(rel)
    for pattern in _FOOTPRINT_GLOBS:
        parent = root / str(Path(pattern).parent)
        name_glob = Path(pattern).name
        if parent.is_dir():
            for match in sorted(parent.glob(name_glob)):
                found.append(str(match.relative_to(root)))
    return found


def _path_status(root: Path, rel: str) -> str:
    """ "tracked-modified", "untracked", or "clean" for a single path, read from
    git. "clean" covers unmodified-tracked, gitignored, and anything git will
    not report, none of which needs hiding."""
    out = _git(root, ["status", "--porcelain", "--ignored", "--", rel])
    if out.returncode != 0:
        return "clean"
    line = next((ln for ln in out.stdout.splitlines() if ln.strip()), "")
    if not line:
        return "clean"
    code = line[:2]
    if code == "??":
        return "untracked"
    if code in ("!!",):
        return "clean"  # already ignored, nothing to hide
    if "M" in code or "A" in code:
        return "tracked-modified"
    return "clean"


def _add_excludes(root: Path, patterns: list[str]) -> bool:
    """Append gitignore patterns to the worktree's shared info/exclude, once.
    The file is a person's: it is compared and extended as bytes, whatever its
    encoding. False when the patterns could not be added."""
    path = _exclude_file(root)
    if path is None:
        return False
    try:
        data = path.read_bytes() if path.exists() else b""
        if why := why_no_text(data):
            leave_alone(str(path), why)
            return False
        # As git reads it: a line ends on a line feed, and a carriage return
        # just before it is not part of the pattern.
        existing = {line.removesuffix(b"\r") for line in data.split(b"\n")}
        new = [p for p in map(os.fsencode, patterns) if p not in existing]
        if not new:
            return True
        newline = b"\r\n" if line_ending(data) == b"\r\n" else b"\n"
        lead = b"" if not data or data.endswith(b"\n") else newline
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "ab") as fh:
            fh.write(lead + b"".join(p + newline for p in new))
    except OSError:
        return False
    return True


def hide_footprint(root: str | Path, *, enabled: bool = True) -> list[str]:
    """Keep cgh init's own writes out of git when run inside a worktree.

    Marks the tracked files init modified as skip-worktree and adds the
    untracked ones it created to the worktree's info/exclude. Returns the
    repo-relative paths it hid (empty when disabled, outside a worktree, or
    with nothing to hide). Best-effort: any git error is swallowed so init is
    never blocked by this housekeeping.
    """
    root = Path(root).resolve()
    if not enabled or not in_git_worktree(root):
        return []

    hidden: list[str] = []
    to_exclude: list[str] = []
    for rel in _footprint_relpaths(root):
        status = _path_status(root, rel)
        if status == "tracked-modified":
            res = _git(root, ["update-index", "--skip-worktree", rel])
            if res.returncode == 0:
                hidden.append(rel)
        elif status == "untracked":
            to_exclude.append(rel)
    if to_exclude and _add_excludes(root, ["/" + rel for rel in to_exclude]):
        hidden += to_exclude
    return hidden
