# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-04-12
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Scan metadata: tags each indexing run with the git HEAD + branch.
#              Lets tools like `cgh stats`, `scan_status` MCP tool, and skills
#              decide whether the graph is fresh relative to the working tree.

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from cgh.core.config import state_dir_for
from cgh.core.utils import quiet_subprocess_kwargs

_META_FILE = "scan_meta.json"

# Version of what a completed scan leaves in the graph. Bump it when a release
# changes what indexing stores so an existing index is only correct after
# every file is parsed again: the next index (CLI, owner start, incremental)
# then re-parses the whole repo once. A meta file without the key predates
# versioning and counts as 1.
#   2: call sites are persisted (call_site table) to resolve CALLS edges
#      independently of file order and across reindexes of the callee file.
#   3: the other by-name references (class bases, markdown mentions and
#      links, cross-file endpoint handlers) are persisted (name_ref table)
#      for the same reason.
#   4: Terraform is parsed into addressed blocks (data, module, locals,
#      providers and .tfvars entries too) with reference edges between them.
#   5: call sites carry their shape (bare, self, module, attribute) and the
#      import behind the name, and CALLS edges follow it instead of linking
#      every function of the called name.
#   6: class bases are read from TypeScript / JavaScript classes (extends and
#      implements) and from subscripted Python bases (Base[T]), so INHERITS
#      edges and the calls resolved through bases change.
#   7: a call on a typed instance attribute (self.x.f() with x annotated or
#      built in __init__, this.x.f() on a TypeScript parameter property or
#      typed field) is stored as a call on that class, resolved through its
#      bases.
#   8: Terraform module inputs are blocks of their own (module.m.<arg>),
#      moved / import / removed blocks reference the addresses they name,
#      and module sources mapped by [terraform] module_sources link.
#   9: a mapped module source pinned with ?ref= is read from git at that ref
#      into a directory of its own (<dir>@<ref>), and a mapped module's
#      resources, data sources and locals are read too, not only its
#      variables and outputs.
#  10: a call on a Python local variable whose class is known (x = C(...),
#      x: C = ..., x = f() with f annotated -> C) is stored as a call on that
#      class, and an attribute typed with a class whose module a method
#      imports in its body keeps that import: such calls no longer link to
#      every method of the name.
#  11: Python route decorators spanning several lines, giving the path as
#      path=, with an empty path, or written as api_route(...) are stored as
#      endpoints (with their handler), so endpoints and impact see them, and
#      a file under a test directory or named like a test gets the test role
#      even inside a handlers/ or services/ directory.
#  12: an endpoint is keyed by its file, line, method and path (two routers of
#      one file declaring the same method and path no longer merge), records
#      its router variable and whether its file is a test file, and Python
#      files keep their router prefixes and include calls for the full path.
#  13: rationale comments (WHY:, NOTE:, HACK:, ... or an ADR reference) are
#      stored with the symbol each documents, so symbol_lookup,
#      context_for_task and the rationale tool can show them.
#  14: JavaScript / TypeScript re-exports (`export * from`, `export { a } from`)
#      and dynamic imports with a literal specifier are IMPORTS edges, marked
#      by the edge's kind, and TypeScript interfaces and object type aliases
#      are Class nodes.
#  15: package manifests (package.json, pyproject.toml) are stored as Package
#      nodes with DEPENDS_ON edges between the packages of one repo, and MCP
#      client configs (.mcp.json, .cursor/mcp.json, .vscode/mcp.json) as
#      McpServer nodes: unchanged manifests need a parse to get them.
#  16: CommonJS `require()` calls are IMPORTS edges, `res.send = function () {}`
#      and other function expressions are Function nodes, a tsconfig path with
#      its `*` in the middle resolves, and a JS / TS call to a name the file
#      neither defines nor imports no longer links to another file's function.
#      Go calls carry their package or receiver type, and embedding is a base.
#  17: a Go call on a value another file declares keeps the way to its type, a
#      call of a module that is a function carries the name of that function,
#      and `require('..')` resolves to the main of package.json.
#  18: a JS / TS function written inside another one and called by its name is a
#      Function node, `<outer>/<name>`, that holds its own calls, and the calls
#      a JS / TS file makes outside of any function belong to `<module>`.
#  19: a Python call keeps the way to the type of its receiver, so it links to
#      the method another file defines, a Python function written inside another
#      one and called by its name is a Function node, a decorator is a call of
#      the function it decorates, and the calls a Python file makes outside of
#      any function belong to `<module>`.
#  20: a JS / TS call keeps the way to its receiver, so it links to the function
#      that another file exports, returns or gives to a class, `const A = class {}`
#      is a Class node, and a function that an exported one returns in an object is
#      a Function node.
GRAPH_FORMAT = 20
# Files written by an indexer that predates the per-file stamps (file_stamp
# table) are found and parsed again one by one; the stamps needed no bump of
# their own.


def _meta_path(repo_root: str | Path) -> Path:
    return state_dir_for(repo_root) / _META_FILE


def _git(repo_root: str | Path, *args: str) -> str | None:
    """Run `git <args>` in repo_root. Return stripped stdout or None on failure."""
    try:
        r = subprocess.run(
            ["git", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(repo_root),
            timeout=5,
            **quiet_subprocess_kwargs(),
        )
        if r.returncode == 0:
            return r.stdout.strip()
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        pass
    return None


def current_git_head(repo_root: str | Path) -> str | None:
    return _git(repo_root, "rev-parse", "HEAD")


def current_git_branch(repo_root: str | Path) -> str | None:
    return _git(repo_root, "rev-parse", "--abbrev-ref", "HEAD")


def git_is_dirty(repo_root: str | Path) -> bool | None:
    """True if working tree has uncommitted changes. None if git unavailable."""
    out = _git(repo_root, "status", "--porcelain")
    if out is None:
        return None
    return bool(out.strip())


def commits_between(repo_root: str | Path, base: str, head: str = "HEAD") -> int | None:
    """Number of commits in head that are not in base. None on failure."""
    out = _git(repo_root, "rev-list", "--count", f"{base}..{head}")
    if out is None:
        return None
    try:
        return int(out)
    except ValueError:
        return None


def changed_files(repo_root: str | Path, base: str, head: str = "HEAD") -> list[str]:
    """List of files changed between base and head."""
    out = _git(repo_root, "diff", "--name-only", "--diff-filter=ACMR", base, head)
    if not out:
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def _kept_stats(repo_root: Path, stats: dict) -> dict:
    """The subset of scan stats worth persisting.

    Import coverage is carried over when a run recorded none: an incremental
    scan that re-parses nothing would otherwise erase the measurement taken by
    the last full scan, and `cgh status` would go back to saying nothing.
    """
    kept = {
        k: v
        for k, v in stats.items()
        if k
        in (
            "indexed",
            "skipped",
            "errors",
            "elapsed_s",
            "method",
            "extra_dirs",
            "imports",
            "imports_partial",
        )
    }
    # A run that short-circuits unchanged files measures only what it parsed.
    # Letting that smaller number land would replace a full measurement with a
    # partial one, and nothing downstream could tell.
    previous_stats = (read_meta(repo_root) or {}).get("stats") or {}
    previous = previous_stats.get("imports")
    previous_partial = bool(previous_stats.get("imports_partial"))
    supersedes = kept.get("imports_partial") and not previous_partial
    if previous and (not kept.get("imports") or supersedes):
        kept["imports"] = previous
        kept["imports_partial"] = previous_partial
    return kept


def write_meta(repo_root: str | Path, stats: dict) -> None:
    """Persist scan metadata after index_repo completes."""
    repo_root = Path(repo_root)
    previous = read_meta(repo_root) or {}
    meta = {
        "indexed_at": datetime.now(UTC).isoformat(timespec="seconds"),
        # Absolute root the index was built at. Graph node paths are stored
        # absolute, so an index copied or moved to a different path (a repo
        # zipped from another machine, a fresh clone at a new location) points
        # every result at the old root. Recording it lets the incremental path
        # detect the move and force a full rebuild instead of trusting the
        # unchanged git blob shas and keeping the stale paths.
        "root": str(repo_root.resolve()),
        "git_head": current_git_head(repo_root),
        "git_branch": current_git_branch(repo_root),
        "stats": _kept_stats(repo_root, stats),
        "graph_format": GRAPH_FORMAT,
    }
    # Written by record_module_sources after the scan; kept until then.
    if previous.get("module_sources"):
        meta["module_sources"] = previous["module_sources"]
    _write(repo_root, meta)


def _write(repo_root: Path, meta: dict) -> None:
    try:
        path = _meta_path(repo_root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    except Exception:
        pass


def record_module_sources(repo_root: str | Path, state: dict) -> None:
    """Store the [terraform] module_sources state of the last scan (see
    analysis.terraform.module_sources_report): its fingerprint decides when
    the Terraform files are parsed again, and `cgh status` / `cgh doctor`
    show its mappings and missing refs. No-op without a scan record."""
    meta = read_meta(repo_root)
    if meta is None:
        return
    if meta.get("module_sources") == (state or None):
        return
    if state:
        meta["module_sources"] = state
    else:
        meta.pop("module_sources", None)
    _write(Path(repo_root), meta)


def clear_meta(repo_root: str | Path) -> None:
    """Forget the last scan, so scan_status stops reporting the index fresh.
    Used when the graph was wiped and has to be rebuilt."""
    try:
        _meta_path(repo_root).unlink(missing_ok=True)
    except OSError:
        pass


def read_meta(repo_root: str | Path) -> dict | None:
    """Load scan metadata, or None if missing/invalid."""
    path = _meta_path(repo_root)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def graph_format_outdated(repo_root: str | Path) -> bool:
    """True when the last completed scan was written by an older graph
    format and the graph needs one full re-parse. No scan record at all is
    not outdated: that is a fresh or interrupted index, which the caller
    already handles as a full scan."""
    meta = read_meta(repo_root)
    if meta is None:
        return False
    try:
        return int(meta.get("graph_format", 1)) < GRAPH_FORMAT
    except (TypeError, ValueError):
        return True


def recorded_graph_format(meta: dict | None) -> int | None:
    """The graph format a scan record was written in: None without a record,
    1 for a record that predates versioning, 0 when unreadable (outdated)."""
    if meta is None:
        return None
    try:
        return int(meta.get("graph_format", 1))
    except (TypeError, ValueError):
        return 0


def outdated_store_message(repo_root: str | Path) -> str:
    """The remedy to print when the store under ``repo_root`` was written in
    an older graph format, else "". Reads the scan record only: a query on
    such a store either fails on a missing column or, worse, answers from
    a graph that lacks the edges only a re-parse adds."""
    try:
        fmt = recorded_graph_format(read_meta(repo_root))
    except Exception:  # best-effort probe: never block a query on it
        return ""
    if fmt is None or fmt >= GRAPH_FORMAT:
        return ""
    return (
        f"cgh: this index was written in graph format {fmt}, this cgh needs "
        f"{GRAPH_FORMAT}. Run `cgh index` once to upgrade it (an MCP owner "
        "does it on its own when it starts)."
    )


def foreign_root(meta: dict | None, repo_root: str | Path) -> str:
    """The root a scan record was written at when it is not ``repo_root``
    (a .cgh copied from another checkout), else "". Only reads the
    record: an older writer recorded no root, and that case is left to the
    indexer, which checks the stored paths."""
    recorded = (meta or {}).get("root")
    if not recorded:
        return ""
    try:
        current = str(Path(repo_root).resolve())
    except OSError:
        return ""
    return str(recorded) if str(recorded) != current else ""


def copied_store_message(repo_root: str | Path) -> str:
    """The refusal to print when the store under ``repo_root`` was copied
    from another checkout, else "". For commands that look a file up by its
    path (impact, outline, files --check) or answers with one (endpoints):
    the store holds the old tree's paths, so every lookup misses and the
    answer would be silently empty or point at the other tree."""
    try:
        old = foreign_root(read_meta(repo_root), repo_root)
    except Exception:  # best-effort probe: never block a command on it
        return ""
    if not old:
        return ""
    return (
        f"cgh: this .cgh was built at {old}. It holds that tree's paths, "
        "so a path here matches nothing. Run `cgh index` here to rebuild it."
    )


def copied_notice(ss: dict) -> str | None:
    """One line on a store copied from another root, from a scan_status()
    result, or None when the store was built here."""
    old = ss.get("copied_from")
    if not old:
        return None
    return (
        f"this .cgh was built at {old}: results point at that tree until "
        "it is rebuilt here. Run `cgh index`"
    )


def format_notice(ss: dict) -> str | None:
    """One line on an index older than this cgh's graph format, from a
    scan_status() result, or None when the format is current."""
    if not ss.get("format_outdated"):
        return None
    old, cur = ss.get("graph_format"), ss.get("graph_format_current")
    if ss.get("indexing"):
        return (
            f"one-time re-parse running (index format {old}, this cgh writes "
            f"{cur}): answers may be incomplete until it ends"
        )
    return (
        f"index written in graph format {old}, this cgh needs {cur}: answers "
        "miss cross-file edges until the one-time re-parse. Run `cgh index` "
        "or start the owner"
    )


def git_tree_blob_shas(repo_root: str | Path) -> dict[str, str] | None:
    """
    Return {relative_path: blob_sha} for every file in HEAD.
    Uses `git ls-tree -r -z HEAD`: without -z, git quotes a name that is not
    ASCII. Returns None if git unavailable.
    """
    out = _git(repo_root, "ls-tree", "-r", "-z", "HEAD")
    if out is None:
        return None
    result: dict[str, str] = {}
    for line in out.split("\0"):
        # Format: "<mode> <type> <sha>\t<path>"
        try:
            meta, path = line.split("\t", 1)
            parts = meta.split()
            if len(parts) >= 3 and parts[1] == "blob":
                result[path] = parts[2]
        except ValueError:
            continue
    return result


def git_hash_object(repo_root: str | Path, path: str | Path) -> str | None:
    """
    Compute git blob SHA for a file's current on-disk content (may differ
    from HEAD for dirty files). Returns None if git unavailable.
    """
    out = _git(repo_root, "hash-object", str(path))
    return out if out else None


def git_hash_objects(repo_root: str | Path, paths: list[Path]) -> dict[str, str]:
    """Blob SHAs of many files in one ``git hash-object --stdin-paths`` run,
    as {str(path): sha}: the values git_hash_object gives one by one,
    without a subprocess per file. {} when git fails (a path vanished, no
    git), so callers fall back to the per-file call."""
    if not paths:
        return {}
    try:
        r = subprocess.run(
            ["git", "hash-object", "--stdin-paths"],
            input="".join(f"{p}\n" for p in paths),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(repo_root),
            timeout=max(5, len(paths) // 50),
            **quiet_subprocess_kwargs(),
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return {}
    shas = r.stdout.split()
    if r.returncode != 0 or len(shas) != len(paths):
        return {}
    return {str(p): sha for p, sha in zip(paths, shas, strict=True)}


def scan_status(repo_root: str | Path) -> dict:
    """
    Compute the freshness of the graph vs the working tree.
    Returns a dict with:
      indexed_sha, indexed_branch, indexed_at  (from meta)
      current_sha, current_branch               (live from git)
      dirty                                      (bool | None, working tree)
      behind_by                                  (int | None, commits)
      changed_files                              (list[str], since indexed_sha)
      fresh                                      (bool, no drift, the graph
                                                  format is current and the
                                                  store was built here)
      copied_from                                (root the store was built
                                                  at, when not this one)
      indexing                                   ({pid, since} | None)
      graph_format, graph_format_current,
      format_outdated                            (index older than this cgh)
      state      fresh | stale | outdated | copied | reindexing |
                 indexing | indexed | none

    ``indexing`` is set while an index of this repo is running. The metadata
    is only written when an index completes, so during a first index
    indexed_sha is null although the store is being built; without this flag
    that read as "never indexed".
    """
    from cgh.state.index_lock import holder

    root = Path(repo_root)
    running = holder(root)
    indexing = (
        {
            "pid": running["pid"],
            "since": datetime.fromtimestamp(running["since"], UTC).isoformat(
                timespec="seconds"
            ),
        }
        if running
        else None
    )
    meta = read_meta(root) or {}
    indexed_sha = meta.get("git_head")
    indexed_branch = meta.get("git_branch")
    indexed_at = meta.get("indexed_at")

    current_sha = current_git_head(root)
    current_branch = current_git_branch(root)
    dirty = git_is_dirty(root)

    behind_by: int | None = None
    changed: list[str] = []
    if indexed_sha and current_sha and indexed_sha != current_sha:
        behind_by = commits_between(root, indexed_sha, current_sha)
        changed = changed_files(root, indexed_sha, current_sha)

    # Fresh means the graph matches HEAD. Dirty (uncommitted changes) is
    # NOT stale, the watcher keeps the index in sync on each file save.
    # If the watcher is down, a separate check would be needed, but the
    # git-vs-index sha comparison alone is the right coarse signal.
    # An index written by an older graph format lacks edges only a re-parse
    # adds, so it is not fresh whatever its git HEAD says.
    recorded = recorded_graph_format(meta or None)
    outdated = recorded is not None and recorded < GRAPH_FORMAT
    # A store copied from another checkout holds that checkout's absolute
    # paths: not fresh, whatever its git HEAD says, until `cgh index`
    # rebuilds it here.
    copied_from = foreign_root(meta, root)
    fresh = (
        indexed_sha is not None
        and current_sha is not None
        and indexed_sha == current_sha
        and not outdated
        and not copied_from
    )
    if copied_from:
        state = "reindexing" if indexing else "copied"
    elif outdated:
        state = "reindexing" if indexing else "outdated"
    elif indexing:
        state = "indexing"
    elif fresh:
        state = "fresh"
    elif indexed_sha:
        state = "stale"
    else:
        state = "indexed" if meta.get("indexed_at") else "none"

    return {
        "state": state,
        "graph_format": recorded,
        "graph_format_current": GRAPH_FORMAT,
        "format_outdated": outdated,
        "copied_from": copied_from or None,
        "imports": (meta.get("stats") or {}).get("imports") or {},
        "imports_partial": bool((meta.get("stats") or {}).get("imports_partial")),
        "module_sources": meta.get("module_sources") or {},
        "indexed_sha": indexed_sha,
        "indexed_branch": indexed_branch,
        "indexed_at": indexed_at,
        "current_sha": current_sha,
        "current_branch": current_branch,
        "dirty": dirty,
        "behind_by": behind_by,
        "changed_files": changed,
        "fresh": fresh,
        "indexing": indexing,
    }
