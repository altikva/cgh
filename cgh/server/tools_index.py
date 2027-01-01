# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-04-12
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: MCP indexing tools: scan_repo, incremental_reindex, scan_status,
#              add_directory.

from __future__ import annotations

import os
from pathlib import Path

from cgh.core.config import state_dir_for
from cgh.core.utils import quiet_subprocess_kwargs
from cgh.server._budget import dumps_answer


def _load_config_toml(root: Path) -> tuple[Path, dict]:
    """Load .cgh/config.toml. Returns (config_path, data)."""
    import tomllib

    from cgh.core.config import CONFIG_FILE

    config_path = state_dir_for(root) / CONFIG_FILE
    if not config_path.exists():
        return config_path, {}
    with open(config_path, "rb") as f:
        return config_path, tomllib.load(f)


def _reindex_since(root: Path, since: str) -> str:
    """Re-index the files git reports as changed since ``since``, or the
    staged ones for "staged"."""
    import subprocess

    from cgh.indexer import index_at_once, index_file, indexed_among

    if since == "staged":
        cmd = ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"]
    else:
        # Reject a leading dash so a value like "--output=/path" can't be
        # parsed as a git flag (argument injection via the MCP arg). The
        # trailing "--" keeps the ref from being read as a pathspec.
        if since.startswith("-"):
            return dumps_answer({"error": f"invalid git ref: {since!r}"})
        cmd = ["git", "diff", "--name-only", "--diff-filter=ACMR", since, "--"]

    try:
        result = subprocess.run(
            cmd,
            timeout=60,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(root),
            **quiet_subprocess_kwargs(),
        )
    except Exception as exc:
        return dumps_answer({"error": f"git diff failed: {exc}"})
    if result.returncode:
        reason = (result.stderr.strip().splitlines() or ["unknown error"])[0]
        return dumps_answer({"error": f"git diff failed: {reason}"})
    files = [f.strip() for f in result.stdout.splitlines() if f.strip()]

    indexed = []
    skipped = []
    errors = []
    there = [root / name for name in files if (root / name).exists()]
    try:
        if index_at_once(root, len(there)):
            done = {str(path) for path in indexed_among(root, there)}
            indexed = [name for name in files if str(root / name) in done]
            skipped = [name for name in files if str(root / name) not in done]
            files = []
    except Exception as exc:
        errors.append({"file": "", "error": str(exc)})
    for rel_path in files:
        full_path = root / rel_path
        if not full_path.exists():
            skipped.append(rel_path)
            continue
        try:
            ok = index_file(full_path, root)
            if ok:
                indexed.append(rel_path)
            else:
                skipped.append(rel_path)
        except Exception as exc:
            errors.append({"file": rel_path, "error": str(exc)})

    return dumps_answer(
        {
            "mode": "since",
            "since": since,
            "indexed": indexed,
            "skipped": skipped,
            "errors": errors,
            "indexed_count": len(indexed),
        }
    )


def register(mcp) -> None:
    """Register indexing tools on the given FastMCP instance."""
    import cgh.server as _server
    from cgh.server import _logged_tool

    @mcp.tool()
    @_logged_tool
    def scan_repo(verbose: bool = False) -> str:
        """
        Full re-index of the entire repository.
        Call this after major changes (branch switch, rebase, pull) to refresh
        the graph. Returns stats: files indexed, errors, time elapsed.
        """
        from cgh.core.db import reset_connection
        from cgh.indexer import index_repo

        _server._conn = None
        reset_connection()
        stats = index_repo(_server._root, verbose=verbose)
        return dumps_answer(
            {
                "action": "full_reindex",
                "root": str(_server._root),
                **stats,
            }
        )

    @mcp.tool()
    @_logged_tool
    def incremental_reindex(since: str = "") -> str:
        """
        Surgical reindex: compare stored git blob SHAs to the current HEAD
        and re-index only files whose content changed. Much faster than
        scan_repo after `git pull`, `git checkout <branch>`, or `git rebase`.

        Falls back automatically to a full scan if the index is too old
        (pre-0.4 DB without blob SHA tracking).

        since: a git ref ("HEAD~1", "main") or "staged", to re-index only the
              files changed since it, committed or not. Empty compares with
              what the index holds.

        Returns JSON: {mode, reindexed_count, deleted_count, unchanged_count,
        errors, elapsed_s}.
        """
        from cgh.indexer import incremental_reindex as _incr

        root = _server._root
        if root is None:
            return dumps_answer({"status": "error", "message": "repo root not set"})
        if since:
            return _reindex_since(root, since)
        result = _incr(root)
        # Truncate lists for token economy
        if len(result.get("reindexed", [])) > 100:
            result["reindexed"] = result["reindexed"][:100]
            result["reindexed_truncated"] = True
        if len(result.get("deleted", [])) > 100:
            result["deleted"] = result["deleted"][:100]
            result["deleted_truncated"] = True
        return dumps_answer(result)

    @mcp.tool()
    @_logged_tool
    def scan_status() -> str:
        """
        Say whether the code graph matches the current git HEAD. Call it after a
        pull, checkout or rebase, before trusting the other answers. When
        `fresh` is false, call incremental_reindex. While `indexing` is set an
        index is already running: wait for it, do not start another.
        """
        from cgh.state.scan_meta import scan_status as _scan_status

        root = _server._root
        if root is None:
            return dumps_answer({"status": "error", "message": "repo root not set"})
        ss = _scan_status(root)
        # Truncate changed_files for token economy
        if len(ss.get("changed_files", [])) > 200:
            ss["changed_files"] = ss["changed_files"][:200]
            ss["changed_files_truncated"] = True
        return dumps_answer(ss)

    @mcp.tool()
    @_logged_tool
    def add_directory(path: str) -> str:
        """
        Add an external directory to the code graph and hot-index it.

        Use this when the user wants to include a related repo or sub-project
        in the graph so cross-repo symbol lookups work (e.g., a frontend repo
        while this MCP server runs inside the backend repo).

        Behavior:
        - Resolves the path relative to the repo root
        - Persists it to .cgh/config.toml (extra_dirs)
        - Immediately scans all parseable files in the directory
        - Extends the file watcher to include the new path (hot reload,
          no need to restart the MCP server)

        Args:
            path: absolute or relative path to a directory (e.g., "../frontend")
        """
        from cgh.cli.commands_graph import _write_extra_dirs
        from cgh.indexer import index_file
        from cgh.parsers import is_supported

        root = _server._root
        if root is None:
            return dumps_answer({"status": "error", "message": "repo root not set"})

        # Resolve + validate
        target = Path(path) if os.path.isabs(path) else (root / path)
        resolved = target.resolve()
        if not resolved.exists() or not resolved.is_dir():
            return dumps_answer(
                {
                    "status": "error",
                    "message": f"Directory does not exist or is not a directory: {resolved}",
                }
            )

        config_path, data = _load_config_toml(root)
        if not config_path.exists():
            return dumps_answer(
                {
                    "status": "error",
                    "message": "cgh not initialized (missing .cgh/config.toml)",
                }
            )
        extra_dirs = data.get("cgh", {}).get("extra_dirs", [])

        # Containment: inside the repo root is always fine. Outside it,
        # only directories a human already declared in extra_dirs may be
        # indexed: without this, the tool is an arbitrary-filesystem-read
        # primitive for any prompt-injected MCP client (walk + index makes
        # the content queryable). Declaring a sibling repo is a human
        # decision, made via `cgh add-dir add` or config.toml.
        root_resolved = root.resolve()
        inside_root = resolved == root_resolved or str(resolved).startswith(
            str(root_resolved) + os.sep
        )
        if not inside_root:
            declared: set[str] = set()
            for entry in extra_dirs:
                entry_path = Path(entry)
                if not entry_path.is_absolute():
                    entry_path = root / entry
                try:
                    declared.add(str(entry_path.resolve()))
                except OSError:
                    continue
            if str(resolved) not in declared:
                return dumps_answer(
                    {
                        "status": "error",
                        "message": (
                            f"{resolved} is outside the repo root and not "
                            "declared in [cgh] extra_dirs. Declare it "
                            "first (a human decision): `cgh add-dir add "
                            f"{path}` or add it to .cgh/config.toml."
                        ),
                    }
                )
            try:
                from cgh.state.activity import log as _activity

                _activity(
                    root, "index", f"add_directory outside root (declared): {resolved}"
                )
            except Exception:
                pass
        try:
            rel = os.path.relpath(resolved, root)
        except ValueError:
            rel = str(resolved)
        already_configured = rel in extra_dirs
        if not already_configured:
            extra_dirs.append(rel)
            from cgh.core.config_edit import ConfigEditError

            try:
                _write_extra_dirs(config_path, data, extra_dirs)
            except (ConfigEditError, OSError) as exc:
                return dumps_answer(
                    {
                        "status": "error",
                        "message": f"could not record {rel} in extra_dirs: {exc}",
                    }
                )

        # Hot-index the directory
        indexed: list[str] = []
        errors: list[dict] = []
        for dirpath, dirnames, filenames in os.walk(resolved):
            # Skip hidden + ignored dirs
            dirnames[:] = [
                d
                for d in dirnames
                if not d.startswith(".")
                and d
                not in {"node_modules", "__pycache__", ".venv", "venv", "dist", "build"}
            ]
            for filename in filenames:
                full = Path(dirpath) / filename
                if not is_supported(full):
                    continue
                try:
                    if index_file(full, root):
                        indexed.append(
                            str(
                                full.relative_to(root) if root in full.parents else full
                            )
                        )
                except Exception as exc:
                    errors.append({"file": str(full), "error": str(exc)[:200]})

        # Hot-extend the watcher, if one is running
        watcher_extended = False
        try:
            from cgh import watcher as _watcher_mod

            observer = getattr(_watcher_mod, "_active_observer", None)
            handler = getattr(_watcher_mod, "_active_handler", None)
            if observer is not None and handler is not None:
                observer.schedule(handler, str(resolved), recursive=True)
                watcher_extended = True
        except Exception:
            pass

        return dumps_answer(
            {
                "status": "ok",
                "action": "add_directory",
                "path": str(resolved),
                "relative": rel,
                "already_configured": already_configured,
                "indexed_count": len(indexed),
                "error_count": len(errors),
                "errors": errors[:5],
                "watcher_extended": watcher_extended,
                "note": (
                    "Directory added and indexed. File watcher extended, no restart needed."
                    if watcher_extended
                    else "Directory added and indexed. Watcher will pick up changes after next MCP server restart."
                ),
            }
        )
