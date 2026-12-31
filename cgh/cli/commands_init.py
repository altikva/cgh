# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-04-12
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: CLI commands: init, setup, parsers.

from __future__ import annotations

import argparse
import os
import re
from collections.abc import Callable
from pathlib import Path

from rich import box
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from cgh.cli import (
    LOGO,
    console,
    progress_console,
    show_progress,
)
from cgh.cli import (
    status as phase_status,
)
from cgh.cli.init_report import STOPPED_PREFIX, InitRun
from cgh.core.config import state_dir_for
from cgh.core.managed_block import leave_alone, left_alone
from cgh.core.utils import (
    ensure_dir,
    quiet_subprocess_kwargs,
    write_json_file,
)
from cgh.integrations.mcp_name import (
    SERVER_KEY as _MCP_SERVER_KEY,
)


def _effective_server_key(root: Path) -> str:
    """The key this repo's server is (or will be) registered under: "cgh",
    unless a rename blocker keeps the repo on "codegraph"."""
    import json as _json

    from cgh.integrations.mcp_name import rename_blockers, server_key_for

    servers: dict = {}
    mcp_path = root / ".mcp.json"
    if mcp_path.exists():
        try:
            data = _json.loads(mcp_path.read_text(encoding="utf-8") or "{}")
            if isinstance(data, dict) and isinstance(data.get("mcpServers"), dict):
                servers = data["mcpServers"]
        except (OSError, ValueError):
            servers = {}
    return server_key_for(servers, blocked=bool(rename_blockers(root)))


def _configure_claude_auto_accept(root: Path) -> list[str]:
    """
    Add the cgh MCP wildcards to .claude/settings.local.json so Claude
    Code doesn't prompt for every tool call. Also removes any redundant
    per-tool entries previously added via the "don't ask again" dialog.
    Returns the list of patterns that were newly added.

    The wildcards follow the server's effective name: a repo a rename
    blocker keeps on "codegraph" gets the mcp__codegraph wildcards. A
    file that cannot be read is never rewritten: it may hold deny rules.
    """
    import json as _json

    from cgh.integrations.mcp_name import (
        ALLOW_PATTERNS,
        LEGACY_ALLOW_PATTERNS,
        LEGACY_TOOL_PREFIX,
        TOOL_PREFIX,
        migrate_settings_data,
    )

    settings_dir = root / ".claude"
    ensure_dir(settings_dir)
    settings_path = settings_dir / "settings.local.json"

    data: dict = {}
    if settings_path.exists():
        try:
            data = _json.loads(settings_path.read_text(encoding="utf-8") or "{}")
        except (OSError, ValueError) as exc:
            console.print(
                f"    [red]!![/red] .claude/settings.local.json unreadable ({exc}); "
                "left untouched, no auto-accept added"
            )
            return []
        if not isinstance(data, dict):
            console.print(
                "    [red]!![/red] .claude/settings.local.json is not a JSON "
                "object; left untouched, no auto-accept added"
            )
            return []

    if _effective_server_key(root) == _MCP_SERVER_KEY:
        prefix, patterns = TOOL_PREFIX, ALLOW_PATTERNS
        # Rules an older cgh wrote under the legacy name: allow rules are
        # renamed, deny / ask rules gain their mcp__cgh twin.
        migrate_settings_data(data)
    else:
        prefix, patterns = LEGACY_TOOL_PREFIX, LEGACY_ALLOW_PATTERNS

    perms = data.setdefault("permissions", {})
    allow = perms.setdefault("allow", [])

    # Drop redundant per-tool allow entries
    allow[:] = [
        item
        for item in allow
        if not (
            isinstance(item, str) and item.startswith(prefix) and item != f"{prefix}*"
        )
    ]

    # Add wildcards if missing
    added: list[str] = []
    for pattern in patterns:
        if pattern not in allow:
            allow.append(pattern)
            added.append(pattern)

    write_json_file(settings_path, data)
    return added


def _incremental_via_owner(
    root: Path,
    port: int | None,
    console_obj,
    tool_name: str = "incremental_reindex",
    overall_timeout: int = 900,
) -> None:
    """
    Call the running MCP owner to run a scan, while live-tailing
    .cgh/activity.log so the user sees progress instead of
    staring at a frozen prompt.

    Runs the HTTP POST in a background thread with a generous timeout
    (15 min). The main thread renders a Rich Live view polling the
    activity log every 500ms. Either branch finishing the scan wins.
    """
    if not port:
        console_obj.print("  [yellow]owner port not known, skipping[/yellow]")
        return

    import http.client
    import json as _json
    import threading
    import time as _t

    from rich.live import Live
    from rich.table import Table

    from cgh.state.activity import tail as _act_tail
    from cgh.state.auth import ensure_auth_key
    from cgh.state.call_log import ORIGIN_HEADER, client_origin

    token = ensure_auth_key(root)
    origin = client_origin()
    body = _json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": {}},
        }
    )

    result_holder: dict = {"status": None, "body": None, "error": None}
    done = threading.Event()

    def _call() -> None:
        try:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=overall_timeout)
            c.request(
                "POST",
                "/mcp",
                body=body.encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                    "Authorization": f"Bearer {token}",
                    ORIGIN_HEADER: origin,
                },
            )
            resp = c.getresponse()
            result_holder["status"] = resp.status
            result_holder["body"] = resp.read().decode("utf-8", errors="replace")
            c.close()
        except Exception as exc:
            result_holder["error"] = str(exc)
        finally:
            done.set()

    t = threading.Thread(target=_call, daemon=True)
    t.start()

    def _render() -> Table:
        entries = _act_tail(root, n=8)
        tbl = Table(
            title=f"[bold cyan]owner:[/bold cyan] {tool_name} in progress…",
            title_style="",
            expand=False,
        )
        tbl.add_column("when", style="dim", width=10)
        tbl.add_column("event", width=16)
        tbl.add_column("detail", overflow="fold")
        if not entries:
            tbl.add_row("-", "[dim]waiting[/dim]", "[dim]activity log empty[/dim]")
        now = _t.time()
        for ts, event, detail in entries:
            age = now - ts
            when = f"{int(age)}s ago" if age < 60 else f"{int(age / 60)}m ago"
            style = (
                "green"
                if event.endswith("_end")
                else ("yellow" if "error" in event else "cyan")
            )
            tbl.add_row(when, f"[{style}]{event}[/{style}]", detail)
        return tbl

    try:
        with Live(_render(), console=console_obj, refresh_per_second=2) as live:
            while not done.is_set():
                _t.sleep(0.5)
                live.update(_render())
    except KeyboardInterrupt:
        console_obj.print(
            "\n  [yellow]stopped watching, owner may still be working in the background[/yellow]"
        )
        return

    # Report result
    if result_holder["error"]:
        console_obj.print(
            f"  [yellow]owner call failed:[/yellow] {result_holder['error']}  "
            "[dim](the owner itself may have completed, check `cgh status`)[/dim]"
        )
        return
    if result_holder["status"] != 200:
        console_obj.print(
            f"  [yellow]owner returned HTTP {result_holder['status']}[/yellow]"
        )
        return

    # Try to pull the JSON stats out of the MCP response
    try:
        payload = _json.loads(result_holder["body"] or "{}")
        content = (payload.get("result") or {}).get("content") or []
        text = next((c["text"] for c in content if c.get("type") == "text"), None)
        if text:
            inner = _json.loads(text)
            reindexed = inner.get("reindexed_count") or inner.get("indexed") or 0
            deleted = inner.get("deleted_count") or 0
            elapsed = inner.get("elapsed_s") or inner.get("elapsed") or "?"
            console_obj.print(
                f"  [green]+[/green] owner completed: reindexed={reindexed}, deleted={deleted}, elapsed={elapsed}s"
            )
            return
    except Exception:
        pass
    console_obj.print("  [green]+[/green] owner completed the scan")


def _detect_existing_subrepos(root: Path, max_depth: int = 4) -> list[Path]:
    """
    Walk the project up to `max_depth` levels deep looking for nested
    directories that already have a `.cgh/` of their own. These are
    candidates to federate. Skips the parent's own .cgh/ and common
    ignore dirs (node_modules, .venv, …) for speed.
    """
    skip_dirs = {
        ".git",
        ".cgh",
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        ".terraform",
        "dist",
        "build",
        ".next",
        ".tox",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
    }
    found: list[Path] = []

    def walk(d: Path, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            entries = list(d.iterdir())
        except (OSError, PermissionError):
            return
        for entry in entries:
            if not entry.is_dir():
                continue
            if entry.name in skip_dirs or entry.name.startswith("."):
                continue
            if entry == state_dir_for(root):
                continue
            # Found a nested .cgh/ → it's a candidate subrepo
            if (state_dir_for(entry)).is_dir() and entry != root:
                found.append(entry.resolve())
                # Don't descend further, subrepos federate as a whole
                continue
            walk(entry, depth + 1)

    walk(root, 0)
    return found


def _detect_existing_state(root: Path) -> dict:
    """
    Probe the project for existing cgh state so `cgh init` can
    choose the right index strategy and warn about stale artifacts.
    """
    cg_dir = state_dir_for(root)
    from cgh.core.db import detect_backend_file

    detected = detect_backend_file(root)
    graph_db = detected[1] if detected else cg_dir / "graph.duckdb"
    fts_db = cg_dir / "fts.db"

    state = {
        "initialized": cg_dir.exists(),
        "graph_db_bytes": 0,
        "fts_db_bytes": 0,
        "indexed_files": 0,
        "owner_alive": False,
        "owner_pid": None,
        "owner_port": None,
        "scan_meta": None,
        "extra_dirs": [],
        "agent_blocks": {},  # tool -> True if the cgh-usage block is already there
        "mcp_server_configured": False,
    }

    if graph_db.exists():
        try:
            state["graph_db_bytes"] = graph_db.stat().st_size
        except OSError:
            pass
    if fts_db.exists():
        try:
            state["fts_db_bytes"] = fts_db.stat().st_size
        except OSError:
            pass

    # File count from the graph (best-effort, readonly, works even if
    # the owner holds the write lock)
    try:
        from cgh.core.db import get_readonly_connection

        conn = get_readonly_connection(root)
        if conn is not None:
            try:
                state["indexed_files"] = int(conn.count_nodes("File"))
            except Exception:
                pass
    except Exception:
        pass

    # Owner status
    try:
        from cgh.state.ipc import is_owner_alive, read_owner_pid, read_owner_port

        state["owner_alive"] = is_owner_alive(root)
        state["owner_pid"] = read_owner_pid(root)
        state["owner_port"] = read_owner_port(root)
    except Exception:
        pass

    # Scan meta (last indexed sha + branch)
    try:
        from cgh.state.scan_meta import read_meta

        state["scan_meta"] = read_meta(root)
    except Exception:
        pass

    # extra_dirs from config.toml
    try:
        import tomllib

        cfg = cg_dir / "config.toml"
        if cfg.exists():
            with open(cfg, "rb") as f:
                state["extra_dirs"] = (
                    tomllib.load(f).get("cgh", {}).get("extra_dirs", [])
                )
    except Exception:
        pass

    # Existing cgh-usage blocks in agent root files
    marker = "<!-- cgh-usage:start -->"
    for tool_key, rel in (
        ("claude", "CLAUDE.md"),
        ("codex", "AGENTS.md"),
        ("gemini", "GEMINI.md"),
        ("cursor", ".cursor/rules/cgh-usage.mdc"),
    ):
        fp = root / rel
        if fp.exists():
            try:
                content = fp.read_text(encoding="utf-8", errors="replace")
                state["agent_blocks"][tool_key] = (
                    marker in content or tool_key == "cursor"
                )
            except OSError:
                state["agent_blocks"][tool_key] = False

    # Skill files + user modifications
    state["claude_skills_installed"] = []
    state["claude_skills_modified"] = []
    skills_dir = root / ".claude" / "skills"
    if skills_dir.exists():
        try:
            state["claude_skills_installed"] = sorted(
                d.name
                for d in skills_dir.iterdir()
                if d.is_dir() and d.name.startswith("cgh-")
            )
        except OSError:
            pass
        try:
            from cgh.integrations.skill_installer import detect_modified_skills

            state["claude_skills_modified"] = detect_modified_skills(root)
        except Exception:
            pass

    # MCP server config
    mcp_path = root / ".mcp.json"
    if mcp_path.exists():
        try:
            import json as _json

            data = _json.loads(mcp_path.read_text(encoding="utf-8"))
            state["mcp_server_configured"] = _MCP_SERVER_KEY in (
                data.get("mcpServers") or {}
            )
        except Exception:
            pass

    return state


def _install_git_reindex_hooks(root: Path) -> None:
    """Install the git hooks that refresh the graph after a pull, merge,
    branch switch, or rebase. Quiet and safe: skips a non-git repo, and skips
    a shared core.hooksPath (with a one-line hint) so init never touches a
    machine-global hooks directory on its own.
    """
    from cgh.state.git_hooks import hooks_target_info, install_git_hooks

    target, is_shared = hooks_target_info(root)
    if target is None:
        return  # not a git repo
    if is_shared:
        console.print(
            "  [dim]git hooks skipped: core.hooksPath is shared. Run "
            "[/dim][cyan]cgh hooks install --shared[/cyan][dim] to add them there.[/dim]"
        )
        return
    written = install_git_hooks(root)
    if written:
        console.print(
            f"  [green]+[/green] git hooks ({', '.join(written)}) "
            "[dim]reindex after pull / merge / checkout / rebase[/dim]"
        )


# ---------------------------------------------------------------------------
# cmd_init helpers
# ---------------------------------------------------------------------------


def _print_prior_state(prior_state: dict) -> None:
    """Render the 'existing cgh state detected' summary for an
    already-initialized repo. No-op when the repo is fresh."""
    if not prior_state["initialized"]:
        return
    console.print("  [bold]Existing cgh state detected:[/bold]\n")
    bits: list[str] = []
    if prior_state["indexed_files"] > 0:
        bits.append(f"{prior_state['indexed_files']:,} files indexed")
    if prior_state["graph_db_bytes"] > 0:
        bits.append(f"graph DB {prior_state['graph_db_bytes'] // 1024} KB")
    if prior_state["owner_alive"]:
        bits.append(
            f"[green]owner running[/green] (pid {prior_state['owner_pid']} port {prior_state['owner_port']})"
        )
    elif prior_state["owner_pid"]:
        bits.append(f"[yellow]stale owner.pid {prior_state['owner_pid']}[/yellow]")
    if prior_state["scan_meta"] and prior_state["scan_meta"].get("git_head"):
        sha = prior_state["scan_meta"]["git_head"][:8]
        branch = prior_state["scan_meta"].get("git_branch") or "?"
        bits.append(f"last scan at {sha} on {branch}")
    if prior_state["extra_dirs"]:
        bits.append(f"{len(prior_state['extra_dirs'])} extra_dirs")
    if prior_state["mcp_server_configured"]:
        bits.append(".mcp.json already has cgh")
    if prior_state.get("claude_skills_installed"):
        n = len(prior_state["claude_skills_installed"])
        mod = len(prior_state.get("claude_skills_modified") or [])
        label = f"{n} claude skill{'s' if n != 1 else ''}"
        if mod:
            label += f" ([yellow]{mod} modified locally[/yellow])"
        bits.append(label)
    blocks_present = [k for k, v in prior_state["agent_blocks"].items() if v]
    if blocks_present:
        bits.append("agent blocks: " + ", ".join(blocks_present))
    for b in bits:
        console.print(f"    • {b}")
    if not bits:
        console.print("    [dim](initialized but empty, safe to full scan)[/dim]")
    console.print()


def _note_deprecated_secure_flag(args: argparse.Namespace) -> None:
    """--secure is still accepted so old scripts keep running; secure
    mode itself was removed in 0.15.0, so the flag only says so."""
    if getattr(args, "secure", False):
        console.print(
            "  [yellow]--secure is deprecated and ignored:[/yellow] secure mode "
            "was removed in 0.15.0. Use your agent's own permission rules "
            "to keep files out of reach.\n"
        )


def _cleanup_guard_leftovers(root: Path) -> None:
    """Remove the guard hooks older cgh versions wrote into this repo (only
    those, identified by cgh's markers). The deny rules they wrote are kept
    and counted, with the command that removes them."""
    from cgh.cli.commands_guard import print_cleanup_report
    from cgh.state.guard import cleanup_guard_leftovers

    try:
        report = cleanup_guard_leftovers(root)
    except Exception as exc:  # cleanup must never abort an init
        console.print(f"  [dim]guard cleanup skipped: {exc}[/dim]")
        return
    if report.changed or report.kept_rules:
        print_cleanup_report(console, report)


def _probe_ai_tools(root: Path, shutil) -> list[tuple[str, str, bool]]:
    """The (name, key, detected) probes for every supported AI tool. Split
    out of _detect_ai_tools so the probing can run inside a status spinner."""
    return [
        (
            "Claude Code",
            "claude",
            (root / ".claude").exists() or shutil.which("claude") is not None,
        ),
        (
            "Cursor",
            "cursor",
            (root / ".cursor").exists() or (root / ".cursorrules").exists(),
        ),
        (
            "Codex CLI",
            "codex",
            (root / "AGENTS.md").exists() or shutil.which("codex") is not None,
        ),
        (
            "Gemini CLI",
            "gemini",
            (root / "GEMINI.md").exists()
            or (root / ".gemini").exists()
            or shutil.which("gemini") is not None,
        ),
        (
            "IBM Bob",
            "bob",
            (root / ".bob").exists()
            or (root / ".bobignore").exists()
            or shutil.which("bob") is not None,
        ),
    ]


def _detect_ai_tools(root: Path) -> list[tuple[str, str, bool]]:
    """Probe for installed AI tools, print the detection table, and return
    the full (name, key, detected) list."""
    import shutil

    console.print("  [bold]Detecting AI tools...[/bold]\n")

    # console.status renders a spinner only on a real terminal; in a
    # background / captured run it is a silent no-op, so this never spams.
    with phase_status("[dim]probing installed tools..."):
        all_tools = _probe_ai_tools(root, shutil)

    for name, _, detected in all_tools:
        icon = "[green]>[/green]" if detected else "[dim]-[/dim]"
        status = "[green]detected[/green]" if detected else "[dim]not found[/dim]"
        console.print(f"    {icon} {name:15s} {status}")

    console.print()
    return all_tools


def _select_tools(
    all_tools: list[tuple[str, str, bool]],
    detected_tools: list[tuple[str, str]],
    args: argparse.Namespace,
    cg_style,
) -> list[str]:
    """Run the interactive multi-select (or auto-pick under --yes) for which
    tools to configure, then print the skipped list. Returns the selected
    tool keys."""
    import questionary

    all_keys = [k for _, k, _ in all_tools]
    detected_keys = {key for _, key in detected_tools}

    # An explicit --tools list forces the choice (scripted or empty-repo
    # bootstrap: wire a tool cgh could not detect, e.g. Cursor with no
    # .cursor yet). Unknown names are dropped with a warning, never
    # silently wired to nothing.
    forced = getattr(args, "tools", "") or ""
    if forced:
        wanted = [t.strip() for t in forced.split(",") if t.strip()]
        selected_keys = [k for k in wanted if k in all_keys]
        unknown = [t for t in wanted if t not in all_keys]
        if unknown:
            console.print(
                f"  [yellow]unknown tool(s):[/yellow] {', '.join(unknown)} "
                f"[dim](known: {', '.join(all_keys)})[/dim]"
            )
    elif args.yes:
        selected_keys = list(detected_keys)
    else:
        # Always offer the selection, even when nothing was detected, so a
        # fresh repo can still wire a tool by hand. Detected tools are
        # pre-checked; the rest are offered unchecked.
        choices = [
            questionary.Choice(
                title=(
                    f"{name}  (MCP server + hooks)"
                    if key in detected_keys
                    else f"{name}  [not detected]"
                ),
                value=key,
                checked=key in detected_keys,
            )
            for name, key, _ in all_tools
        ]
        selected_keys = (
            questionary.checkbox(
                "Install MCP server for:",
                choices=choices,
                style=cg_style,
                instruction="(space to toggle, enter to confirm)",
            ).ask()
            or []
        )

    # Show which tools will be skipped (explicit, no silent generation)
    skipped = [k for k in all_keys if k not in selected_keys]
    if skipped:
        console.print(
            "  [dim]skipping:[/dim] "
            + ", ".join(f"[dim]{k}[/dim]" for k in skipped)
            + "  [dim](no config, no agent block, no skills)[/dim]\n"
        )
    return selected_keys


def _count_parseable_files(root: Path) -> dict[str, int]:
    """Count files the indexer will actually process, by language. Uses
    git ls-files (respects .gitignore) and falls back to glob for a
    non-git repo. Subrepo paths federated above are skipped."""
    import glob

    from cgh.analysis.federation import child_paths_to_skip, is_under_any
    from cgh.parsers import get_parser_info

    parsers = get_parser_info()
    ext_to_lang = {ext: info["lang"] for info in parsers for ext in info["extensions"]}

    # Federation skip list, if the user federated subrepos in step 3d above,
    # they should NOT contribute to the file count.
    skip_paths = child_paths_to_skip(root)

    file_counts: dict[str, int] = {}
    try:
        import subprocess

        result = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(root),
            timeout=30,
            **quiet_subprocess_kwargs(),
        )
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                if not line:
                    continue
                if skip_paths and is_under_any(root / line, skip_paths):
                    continue
                suffix = Path(line).suffix.lower()
                lang = ext_to_lang.get(suffix)
                if lang:
                    file_counts[lang] = file_counts.get(lang, 0) + 1
        else:
            raise RuntimeError("git ls-files failed")
    except (subprocess.TimeoutExpired, FileNotFoundError, RuntimeError, OSError):
        # Fallback, glob from project root. Filter out subrepo paths so
        # the count reflects what the indexer will actually process.
        for info in parsers:
            count = 0
            for ext in info["extensions"]:
                for match in glob.glob(
                    f"**/*{ext}", root_dir=str(root), recursive=True
                ):
                    full = root / match
                    if skip_paths and is_under_any(full, skip_paths):
                        continue
                    count += 1
            if count > 0:
                file_counts[info["lang"]] = count

    return file_counts


def _print_file_counts(file_counts: dict[str, int]) -> None:
    """Render the per-language 'Files to index' bar chart."""
    if not file_counts:
        return
    console.print("  [bold]Files to index:[/bold]\n")
    lang_colors = {
        "python": "green",
        "typescript": "blue",
        "javascript": "yellow",
        "terraform": "magenta",
        "markdown": "cyan",
        "vue": "green",
        "nuxt_config": "green",
    }
    for lang, count in sorted(file_counts.items(), key=lambda x: -x[1]):
        color = lang_colors.get(lang, "white")
        bar_len = min(count // 5, 30) or 1
        bar = f"[{color}]{'>' * bar_len}[/{color}]"
        console.print(f"    [{color}]{lang:12s}[/{color}] {count:>5d} files  {bar}")
    console.print()


def _print_left_alone() -> None:
    """Name the files cgh could not put its block in, if any. The reason was
    given on stderr when it happened."""
    if left_alone:
        console.print("[yellow]Left as they were, without cgh's update:[/yellow]")
        for shown in left_alone:
            console.print(f"  {shown}", soft_wrap=True, markup=False)


def _print_init_summary() -> None:
    """Render the closing 'cgh is ready!' panel."""
    console.print()
    _print_left_alone()
    title = (
        "cgh is ready, except for the files above" if left_alone else "cgh is ready!"
    )
    console.print(
        Panel(
            f"[bold]{title}[/bold]\n\n"
            "  [cyan]cgh stats[/cyan]         View graph statistics\n"
            "  [cyan]cgh search X[/cyan]      Find symbols\n"
            "  [cyan]cgh serve[/cyan]         Start MCP server\n"
            "  [cyan]cgh parsers[/cyan]       List supported languages\n"
            "  [cyan]cgh --help[/cyan]        All commands",
            border_style="green",
        )
    )


# ---------------------------------------------------------------------------
# cmd_init
# ---------------------------------------------------------------------------


def _setup_ai_tools(root: Path, args: argparse.Namespace, cg_style) -> None:
    """Init steps 2 to 3c: detect the installed AI tools, install the
    selected integrations (preserving locally edited skills), offer the
    Claude auto-accept and the usage-guidelines injection."""
    import questionary

    # -- Step 2: Detect AI tools --
    all_tools = _detect_ai_tools(root)
    detected_tools = [(name, key) for name, key, detected in all_tools if detected]

    # -- Step 3: Select which tools to configure --
    selected_keys = _select_tools(all_tools, detected_tools, args, cg_style)

    # Check for locally-edited skills before overwriting
    overwrite_skills = True
    if "claude" in selected_keys:
        from cgh.integrations.skill_installer import detect_modified_skills

        modified = detect_modified_skills(root)
        if modified and not args.yes:
            console.print(
                "  [yellow]You have locally-edited skills in .claude/skills/:[/yellow]"
            )
            for m in modified:
                console.print(
                    f"    • [yellow]{m}[/yellow] (SKILL.md differs from bundled)"
                )
            overwrite_skills = questionary.confirm(
                "Overwrite with the bundled versions? (Your edits will be lost)",
                default=False,
                style=cg_style,
            ).ask()
            if not overwrite_skills:
                console.print(
                    "  [green]Keeping your edits[/green], will refresh only new / unmodified skills.\n"
                )

    for key in selected_keys:
        _install_integration(root, key, overwrite_skills=overwrite_skills)

    if selected_keys:
        console.print()

    # -- Step 3b: offer to auto-accept cgh MCP tools in Claude Code --
    if "claude" in selected_keys:
        auto_accept = (
            args.yes
            or questionary.confirm(
                "Auto-accept cgh MCP tool calls in Claude Code (skip the per-call permission prompt)?",
                default=True,
                style=cg_style,
            ).ask()
        )
        if auto_accept:
            added = _configure_claude_auto_accept(root)
            if added:
                console.print(
                    f"    [green]+[/green] .claude/settings.local.json "
                    f"[dim](permissions.allow += {', '.join(added)})[/dim]"
                )
            else:
                console.print(
                    "    [dim]•[/dim] .claude/settings.local.json [dim](already allows cgh)[/dim]"
                )
            console.print()

    # -- Step 3c: offer to inject cgh usage guidelines into agent rules --
    if selected_keys:
        from cgh.integrations.skill_installer import install_usage_guidelines

        target_files = {
            "claude": "CLAUDE.md",
            "codex": "AGENTS.md",
            "gemini": "GEMINI.md",
            "cursor": ".cursor/rules/cgh-usage.mdc",
            "bob": ".bob/rules/cgh-usage.md",
        }
        inject_targets = [
            (k, target_files[k]) for k in selected_keys if k in target_files
        ]
        if inject_targets:
            targets_str = ", ".join(f for _, f in inject_targets)
            inject = (
                args.yes
                or questionary.confirm(
                    f"Append cgh usage guidelines to {targets_str}? "
                    "(Helps agents pick the right tool instead of reading files blindly)",
                    default=True,
                    style=cg_style,
                ).ask()
            )
            if inject:
                for tool_key, _label in inject_targets:
                    written = install_usage_guidelines(root, tool_key)
                    if written:
                        rel = written.replace(str(root) + "/", "")
                        console.print(
                            f"    [green]+[/green] {rel} [dim](cgh usage block)[/dim]"
                        )
                console.print()


def _offer_federation(root: Path, args: argparse.Namespace, cg_style) -> None:
    """Init step 3e: detect nested repos with their own .cgh and
    offer to federate them (parent skips indexing, fans out reads)."""
    import questionary

    # -- Step 3e: Detect already-initialized subrepos --
    # Look for nested directories that already have their own .cgh/.
    # Each is a candidate to federate: the parent will skip indexing them
    # and instead query their own DBs read-only at runtime. Crucial for
    # workspaces containing multiple git repos, without this, the parent
    # would count and try to index every node_modules + child source tree.
    with phase_status("[dim]searching for subrepos..."):
        detected_subrepos = _detect_existing_subrepos(root, max_depth=4)
    if detected_subrepos:
        console.print(
            f"  [bold]Detected {len(detected_subrepos)} already-initialized subrepo(s) inside this project:[/bold]\n"
        )
        for s in detected_subrepos:
            try:
                rel = s.relative_to(root)
                shown = f"./{rel}"
            except ValueError:
                shown = str(s)
            git_marker = "[dim](git)[/dim]" if (s / ".git").exists() else ""
            console.print(f"    [cyan]>[/cyan] {shown}  {git_marker}")
        console.print()
        console.print(
            "  [dim]If federated, the parent will skip indexing these and "
            "fan out queries to their existing indexes (read-only).[/dim]\n"
        )
        if (
            args.yes
            or questionary.confirm(
                "Federate them now?",
                default=True,
                style=cg_style,
            ).ask()
        ):
            from cgh.analysis.federation import add_subrepo

            for s in detected_subrepos:
                try:
                    add_subrepo(root, s)
                    console.print(f"    [green]+[/green] federated {s.name}")
                except ValueError as exc:
                    console.print(f"    [yellow]⚠[/yellow] {s.name}: {exc}")
            console.print()
        else:
            console.print(
                "  [dim]Skipped. To federate later: [cyan]cgh federate add <path>[/cyan][/dim]\n"
            )


def cmd_init(args: argparse.Namespace) -> None:
    """Run the init wizard. A file that cannot be written or read ends it
    with a report and exit code 1. Any other error keeps its traceback."""
    root = Path(os.path.abspath(args.root))
    run = InitRun(root)
    left_alone.clear()
    try:
        _run_init(root, args, run)
    except OSError as exc:
        run.report(exc, args)
        raise SystemExit(1) from None


def _run_init(root: Path, args: argparse.Namespace, run: InitRun) -> None:
    import questionary
    from questionary import Style

    from cgh.core.config import init_project

    console.print(LOGO)
    console.print(f"  [dim]Project:[/dim] [bold]{root}[/bold]\n")

    cg_style = Style(
        [
            ("qmark", "fg:cyan bold"),
            ("question", "fg:white bold"),
            ("answer", "fg:green bold"),
            ("pointer", "fg:cyan bold"),
            ("highlighted", "fg:cyan bold"),
            ("selected", "fg:green"),
            ("separator", "fg:cyan"),
            # A literal gray, not "white dim": the dim attribute only
            # parses on prompt_toolkit >= 3.0.52 and this must render
            # on every resolvable floor.
            ("instruction", "fg:#808080"),
            ("text", "fg:white"),
        ]
    )

    # -- Step 0: Probe existing state (before anything mutates disk) --
    # This counts the existing index and probes MCP / agents / skills, which
    # is a few seconds on a large repo, so show a spinner instead of a
    # silent wait right after the banner.
    with phase_status("[dim]checking existing cgh state..."):
        prior_state = _detect_existing_state(root)
    _print_prior_state(prior_state)

    # -- Step 1: Create .cgh/ --
    with phase_status("[bold cyan]Setting up cgh..."):
        result = init_project(root)

    if result["created"]:
        for f in result["created"]:
            console.print(f"  [green]+[/green] {f}")
    else:
        console.print("  [dim].cgh/ already exists[/dim]")

    console.print()

    # -- Step 1b: git hooks that keep the graph fresh after pull/merge/checkout --
    _install_git_reindex_hooks(root)

    # -- Step 1c: an older cgh registered the MCP server as "codegraph";
    # rename it in every client config, whichever tools get picked below.
    migrate_mcp_server_name(root)

    _setup_ai_tools(root, args, cg_style)

    # -- Step 3d: remove what the retired guard wrote in older versions --
    _note_deprecated_secure_flag(args)
    _cleanup_guard_leftovers(root)

    _offer_federation(root, args, cg_style)

    # -- Step 4: Detect parseable files --
    with phase_status("[dim]counting files to index..."):
        file_counts = _count_parseable_files(root)
    _print_file_counts(file_counts)

    total = sum(file_counts.values())

    # -- Step 5: Index now?, branches on prior state --
    if total > 0:
        owner_alive = prior_state.get("owner_alive", False)
        has_data = prior_state.get("indexed_files", 0) > 0
        default_method = "auto"
        choice = None

        seed_from = getattr(args, "from_", "") or ""
        if seed_from:
            # A seeded store already holds every unchanged file, so the follow-up
            # pass is incremental by construction: it reindexes only what differs
            # between the source's indexed content and this working tree.
            seeded = _seed_from_checkout(root, Path(os.path.abspath(seed_from)))
            choice = "incremental" if seeded else "full"
        elif owner_alive:
            console.print(
                "  [yellow]The MCP owner is running, it already watches this repo.[/yellow]"
            )
            if not args.yes:
                choice = (
                    questionary.select(
                        "What do you want to do?",
                        choices=[
                            questionary.Choice(
                                title="Skip, owner keeps the index fresh", value="skip"
                            ),
                            questionary.Choice(
                                title="Incremental rescan through the owner (no lock fight)",
                                value="mcp_scan",
                            ),
                            questionary.Choice(
                                title="Stop owner, wipe DB, full scan  [destructive]",
                                value="reset",
                            ),
                        ],
                        style=cg_style,
                    ).ask()
                    or "skip"
                )
            else:
                choice = "skip"
        elif has_data:
            if not args.yes:
                choice = (
                    questionary.select(
                        f"Index already has {prior_state['indexed_files']:,} files. Action?",
                        choices=[
                            questionary.Choice(
                                title="Incremental (only files changed since last scan)",
                                value="incremental",
                            ),
                            questionary.Choice(
                                title="Full scan (re-parse everything)", value="full"
                            ),
                            questionary.Choice(title="Skip, keep as-is", value="skip"),
                        ],
                        style=cg_style,
                    ).ask()
                    or "incremental"
                )
            else:
                choice = "incremental"
        else:
            if not args.yes:
                do_full = questionary.confirm(
                    f"Run full scan of {total} files now?",
                    default=True,
                    style=cg_style,
                ).ask()
                choice = "full" if do_full else "skip"
            else:
                choice = "full"

        console.print()
        if choice == "full":
            from cgh.cli.commands_index import cmd_index

            cmd_index(
                argparse.Namespace(root=str(root), verbose=False, method=default_method)
            )
        elif choice == "incremental":
            from cgh.cli.commands_index import cmd_index

            cmd_index(
                argparse.Namespace(root=str(root), verbose=False, method="incremental")
            )
        elif choice == "mcp_scan":
            _incremental_via_owner(
                root=root,
                port=prior_state.get("owner_port"),
                console_obj=console,
            )
        elif choice == "reset":
            from cgh.cli.commands_monitor import cmd_reset

            cmd_reset(
                argparse.Namespace(
                    root=str(root), yes=True, drop_extra_dirs=False, no_reindex=False
                )
            )
        else:
            console.print("  [dim]Run 'cgh index' when ready.[/dim]")
        run.index_built = choice != "skip"
    else:
        console.print(
            "  [dim]No parseable files found. Run 'cgh parsers' to see supported languages.[/dim]"
        )

    # -- Federated children: propagate the init --
    if not getattr(args, "no_children", False):
        _init_children(root, assume_yes=bool(getattr(args, "yes", False)))

    # -- Worktree: keep cgh's own writes out of git --
    # In a linked worktree these files are already committed on the branch, so
    # re-running init only produces committable diffs an agent might land by
    # accident. Hide them (skip-worktree + info/exclude) unless opted out.
    from cgh.integrations.worktree import hide_footprint

    hidden = hide_footprint(root, enabled=bool(getattr(args, "hide_footprint", True)))
    if hidden:
        console.print(
            f"\n  [green]+[/green] worktree: kept {len(hidden)} cgh file(s) out of "
            "git [dim](skip-worktree + info/exclude, so no agent commits local "
            "tooling; --no-hide-footprint to disable)[/dim]"
        )

    # -- Done --
    _print_init_summary()


def _seed_from_checkout(root: Path, from_root: Path, graph_only: bool = False) -> bool:
    """Copy another checkout's store into ``root`` and rewrite it to this root.
    With ``graph_only``, bring its graph and symbol index and nothing else.

    Both owners must be down. The source graph is an embedded DB whose writer
    holds an exclusive lock for the lifetime of its connection, so a running
    owner both blocks the read and would leave a half-written copy. A source
    owner is left to the user, since other sessions may rely on it. A target
    owner is stopped here: its store is about to be replaced wholesale, and one
    often appears on a fresh worktree on its own (a git hook or a session hook
    spawned it). Returns True when the store was seeded, False when the caller
    should fall back to a normal index.
    """
    from cgh.state.ipc import (
        is_owner_alive,
        is_pid_alive,
        read_owner_pid,
        stop_owner,
    )
    from cgh.state.relocate import RelocateError, relocate_store, seed_graph

    if not (state_dir_for(from_root)).is_dir():
        console.print(f"  [red]--from:[/red] no .cgh store under {from_root}")
        raise SystemExit(1)
    if from_root == root:
        console.print("  [red]--from:[/red] source and target are the same checkout")
        raise SystemExit(1)

    if is_owner_alive(from_root):
        console.print(
            f"  [red]--from:[/red] a cgh owner is running on the source "
            f"({from_root}).\n"
            f"  [dim]Stop it first so the graph can be copied cleanly:[/dim] "
            f"cgh stop --root {from_root}"
        )
        raise SystemExit(1)
    if is_owner_alive(root):
        pid = read_owner_pid(root)
        # stop_owner clears the pidfile either way, so ask the process itself.
        stop_owner(root)
        if pid is not None and is_pid_alive(pid):
            console.print(
                f"  [red]--from:[/red] the cgh owner on this checkout did not stop.\n"
                f"  [dim]Stop it and re-run:[/dim] cgh stop --root {root}"
            )
            raise SystemExit(1)
        console.print(
            "  [dim]--from: stopped this checkout's owner before seeding[/dim]"
        )

    from cgh.state.index_lock import holder

    running = holder(root)
    if running is not None and running["pid"] != os.getpid():
        # An index already writing here (often a git hook fired by `git
        # worktree add`) would keep writing into the store the seed replaces,
        # and a kill leaves it half built. Refuse rather than race it.
        console.print(
            f"  [red]--from:[/red] an index of this checkout is running "
            f"(pid {running['pid']}); seeding now would replace the store under it.\n"
            "  [dim]Wait for it to finish ([/dim]cgh tail -f[dim]) and re-run.[/dim]"
        )
        raise SystemExit(1)
    if graph_only:
        if busy := holder(from_root):
            console.print(
                f"  [red]--from:[/red] an index of the source is running "
                f"(pid {busy['pid']}).\n"
                "  [dim]Wait for it to finish and re-run.[/dim]"
            )
            raise SystemExit(1)
        from cgh.core.config import init_project

        init_project(root)

    from cgh.state.scan_meta import (
        GRAPH_FORMAT,
        read_meta,
        recorded_graph_format,
    )

    source_format = recorded_graph_format(read_meta(from_root))
    if not graph_only and source_format is not None and source_format < GRAPH_FORMAT:
        # The copy keeps the source's knowledge and call log, but its graph
        # gets the one-time full re-parse right after, which takes longer than
        # a fresh index. Reindexing the source once makes every later seed cheap.
        console.print(
            f"  [yellow]![/yellow] --from: the source index is in graph format "
            f"{source_format}, this cgh needs {GRAPH_FORMAT}, so the seed is "
            "followed by a full re-parse. Run [cyan]cgh index --root "
            f"{from_root}[/cyan] first to make seeds from it cheap again."
        )

    with phase_status("[bold cyan]Seeding the index from the source checkout..."):
        try:
            result = (seed_graph if graph_only else relocate_store)(from_root, root)
        except RelocateError as exc:
            console.print(f"  [yellow]--from:[/yellow] {exc}, running a normal index")
            return False

    console.print(
        f"  [green]+[/green] seeded from {from_root.name} "
        f"[dim]({', '.join(result['copied'])}; {result['rewritten_rows']:,} "
        f"stored paths rewritten to this root)[/dim]"
    )
    dropped = result.get("dropped_subrepos") or []
    if dropped:
        console.print(
            f"  [yellow]![/yellow] not federated: {from_root.name} links "
            f"{len(dropped)} other checkout(s), each on its own branch, so the "
            "seed leaves them out.\n"
            "    [dim]Re-link the ones this checkout should query:[/dim] "
            + "  ".join(f"cgh federate add {d}" for d in dropped)
        )
    left_out = result.get("left_out") or []
    if left_out:
        console.print(
            f"  [yellow]![/yellow] not copied, unknown to this cgh version: "
            f"{', '.join(left_out)}. [dim]The source was indexed by a newer cgh; "
            "the next full index restores them.[/dim]"
        )
    return True


def _init_children(root: Path, assume_yes: bool) -> None:
    """Bring every declared subrepo to the current cgh version.

    A parent that upgrades cgh, or re-runs init, propagates to its
    children: uninitialized ones get a full init + index, initialized
    ones get the idempotent refresh (hooks, missing config, auth key).
    Each child runs in its own subprocess with
    --no-children, so propagation stays single-level and a federation
    cycle cannot loop. Failures are per-child and never abort the
    parent's init.
    """
    import subprocess
    import sys as _sys

    from cgh.analysis.federation import resolve_children, verify_child
    from cgh.core.utils import quiet_subprocess_kwargs

    children = resolve_children(root)
    if not children:
        return

    fresh = [c for c in children if not verify_child(c).ok]
    console.print(
        f"\n[bold]Federated children[/bold] [dim]({len(children)} declared, "
        f"{len(fresh)} need a first init)[/dim]"
    )

    if not assume_yes:
        try:
            answer = (
                console.input(
                    f"  Initialize / refresh the {len(children)} federated "
                    "subrepo(s) now? [Y/n] "
                )
                .strip()
                .lower()
            )
        except EOFError:
            answer = "n"
        if answer in ("n", "no"):
            console.print(
                "  [dim]Skipped. Run[/dim] [cyan]cgh init --yes[/cyan] "
                "[dim]inside each subrepo when ready.[/dim]"
            )
            return

    # Each child is a full sub-init subprocess and there can be many, so show
    # a live progress bar while they run (which child, how many done, elapsed)
    # instead of a long silent wait, then print the per-child results.
    from rich.progress import (
        BarColumn,
        Progress,
        SpinnerColumn,
        TextColumn,
        TimeElapsedColumn,
    )

    results: list[str] = []
    first_failure: tuple[str, str] | None = None  # (child name, full stderr)
    with Progress(
        SpinnerColumn(),
        TextColumn("[cyan]{task.description}"),
        BarColumn(),
        TextColumn("{task.completed}/{task.total}"),
        TimeElapsedColumn(),
        console=progress_console(),
        transient=True,
        disable=not show_progress(),
    ) as progress:
        task = progress.add_task("Refreshing subrepos", total=len(children))
        for child in children:
            progress.update(task, description=f"Refreshing {child.name}")
            was_ok = verify_child(child).ok
            try:
                proc = subprocess.run(
                    [
                        _sys.executable,
                        "-P",
                        "-m",
                        "cgh",
                        "init",
                        "--root",
                        str(child),
                        "--yes",
                        "--no-children",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=900,
                    # Output is captured, so tell the child not to animate
                    # progress: no spinner/bar ANSI ends up in the pipe.
                    env={**os.environ, "CGH_NO_PROGRESS": "1"},
                    **quiet_subprocess_kwargs(),
                )
                if proc.returncode != 0:
                    full = (proc.stderr or proc.stdout or "").strip()
                    lines = full.splitlines()
                    # A child stopped by a file says so on its own line; any
                    # other failure ends with the error.
                    cause = next(
                        (
                            ln.removeprefix(STOPPED_PREFIX).strip()
                            for ln in lines
                            if ln.startswith(STOPPED_PREFIX)
                        ),
                        lines[-1] if lines else "",
                    )
                    results.append(
                        f"  [red]x[/red] {child.name}: init failed"
                        + (f" [dim]({escape(cause[:100])})[/dim]" if cause else "")
                    )
                    if first_failure is None and full:
                        first_failure = (child.name, full)
                    progress.advance(task)
                    continue
            except (subprocess.TimeoutExpired, OSError) as exc:
                results.append(f"  [red]x[/red] {child.name}: {exc}")
                progress.advance(task)
                continue

            status = verify_child(child)
            if status.ok:
                label = "refreshed" if was_ok else "initialized + indexed"
                results.append(f"  [green]+[/green] {child.name} [dim]({label})[/dim]")
            else:
                results.append(
                    f"  [yellow]~[/yellow] {child.name} "
                    "[dim]initialized but still no graph DB, run cgh index there[/dim]"
                )
            progress.advance(task)

    for line in results:
        console.print(line)

    # Children run captured, so their traceback is otherwise invisible: on a
    # failure show the first one in full (they usually share a root cause),
    # so it can be diagnosed without re-running each child by hand.
    if first_failure is not None:
        name, detail = first_failure
        console.print(
            f"\n  [dim]First failure ({name}), full output:[/dim]\n"
            + "\n".join(f"  [dim]|[/dim] {ln}" for ln in detail.splitlines()[-40:])
        )


def _claude_hook_specs(cli_prefix: str) -> list[dict]:
    """
    Single source of truth for the cgh-installed Claude Code hooks.

    `target` decides which settings file holds the hook:
      - "shared" → .claude/settings.json   (committed, applies to every
        teammate who clones the repo). Reserved for hooks that fail safely
        when cgh is missing.
      - "local"  → .claude/settings.local.json   (gitignored). Used for
        hooks that hard-require cgh on PATH, so they don't break teammates
        who haven't installed it.
    """
    specs = [
        {
            "event": "PostToolUse",
            "matcher": "Bash(git commit*)",
            "marker": "cgh-reindex-on-commit",
            "label": "post-commit reindex",
            "target": "shared",
            "command": (
                f"{cli_prefix} index --root . 2>/dev/null || true  "
                f"# cgh-reindex-on-commit"
            ),
            "async": True,
            "statusMessage": "cgh: indexing changes",
        },
        {
            "event": "PreToolUse",
            "matcher": "Grep",
            "marker": "cgh-precheck-grep",
            "label": "pre-Grep symbol hint",
            "target": "local",
            "command": f"{cli_prefix} _hook_precheck_grep  # cgh-precheck-grep",
            "async": False,
        },
        {
            "event": "PreToolUse",
            "matcher": "Read",
            "marker": "cgh-precheck-read",
            "label": "pre-Read outline hint",
            "target": "local",
            "command": f"{cli_prefix} _hook_precheck_read  # cgh-precheck-read",
            "async": False,
        },
        {
            # The Grep hint cannot see the same lookup run as a shell command
            # (git grep, grep -rn, rg, sed -n on a source file), which is the
            # usual way an agent drifts off cgh. Advisory, never blocks.
            "event": "PreToolUse",
            "matcher": "Bash",
            "marker": "cgh-precheck-bash",
            "label": "pre-Bash search hint",
            "target": "local",
            "command": f"{cli_prefix} _hook_precheck_bash  # cgh-precheck-bash",
            "async": False,
        },
        # Lifecycle hooks (no matcher): session continuity. PreCompact and
        # SessionEnd record an automatic checkpoint marker; SessionStart
        # prints the tiny resume header, the full bundle loads on demand.
        {
            "event": "PreCompact",
            "matcher": "",
            "marker": "cgh-auto-checkpoint",
            "label": "auto checkpoint before compaction",
            "target": "local",
            "command": f"{cli_prefix} _hook_checkpoint  # cgh-auto-checkpoint",
            "async": False,
        },
        {
            "event": "SessionEnd",
            "matcher": "",
            "marker": "cgh-auto-checkpoint-end",
            "label": "auto checkpoint at session end",
            "target": "local",
            "command": f"{cli_prefix} _hook_checkpoint  # cgh-auto-checkpoint-end",
            "async": False,
        },
        {
            # One line, once per size threshold, when the session transcript
            # grows large: every request resends it. Advisory, never blocks.
            "event": "UserPromptSubmit",
            "matcher": "",
            "marker": "cgh-compact-hint",
            "label": "large-session compaction hint",
            "target": "local",
            "command": f"{cli_prefix} _hook_compact_hint  # cgh-compact-hint",
            "async": False,
        },
        {
            "event": "SessionStart",
            "matcher": "",
            "marker": "cgh-resume-header",
            "label": "resume bundle header",
            "target": "local",
            "command": f"{cli_prefix} _hook_resume_header  # cgh-resume-header",
            "async": False,
        },
        {
            # Sub-agents get the MCP tools but not the session's rules: this
            # appends the cgh rule to every sub-agent brief (and, with
            # CGH_AGENT_LOCATIONS=1, the code locations). Never blocks.
            "event": "PreToolUse",
            "matcher": "Agent|Task",
            "marker": "cgh-precheck-agent",
            "label": "pre-Agent cgh rule",
            "target": "local",
            "command": f"{cli_prefix} _hook_precheck_agent  # cgh-precheck-agent",
            "async": False,
        },
    ]
    return specs


def ensure_claude_hooks_installed(root: Path, cli_prefix: str = "cgh") -> list[str]:
    """Standalone entry point for the Claude hook install: load both
    settings files, route every cgh hook spec to the right one, write
    back what changed. Returns the labels of hooks added. Used by the
    AgentIntegration surface; cgh init drives the same machinery with
    its own console output."""
    import json as _json

    settings_dir = Path(root) / ".claude"
    ensure_dir(settings_dir)
    shared_path = settings_dir / "settings.json"
    local_path = settings_dir / "settings.local.json"

    def _load(path: Path) -> dict:
        try:
            return (
                _json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            )
        except (ValueError, OSError):
            return {}

    shared = _load(shared_path)
    local = _load(local_path)
    result = _ensure_claude_hooks(shared, local, cli_prefix)
    if result["shared_changed"]:
        write_json_file(shared_path, shared)
    if result["local_changed"]:
        write_json_file(local_path, local)
    return list(result["added"])


def _entry_commands(entry: object) -> list[str]:
    """Every command string of one hook entry, not only the first."""
    if not isinstance(entry, dict):
        return []
    hooks = entry.get("hooks")
    if not isinstance(hooks, list):
        return []
    return [str(h.get("command", "")) for h in hooks if isinstance(h, dict)]


# A command that already reindexes the repo: `cgh index`, an absolute path to
# cgh, `python -m cgh index`, a Windows `.exe`.
_REINDEX_COMMAND_RE = re.compile(
    r"(?:^|[\s;&|(/\\])cgh(?:w?\.exe)?[\"']?\s+index(?=$|[\s;&|)])"
)

# Spec markers whose job a hand-written command can already do, and how to
# recognise that command.
_EQUIVALENT_COMMANDS = {"cgh-reindex-on-commit": _REINDEX_COMMAND_RE}


def _same_matcher(entry: object, spec: dict) -> bool:
    """Lifecycle hooks carry no matcher; treat missing and empty as equal."""
    return isinstance(entry, dict) and (entry.get("matcher") or "") == (
        spec["matcher"] or ""
    )


def _bucket(settings: dict, spec: dict) -> list:
    hooks_root = settings.get("hooks")
    if not isinstance(hooks_root, dict):
        return []
    bucket = hooks_root.get(spec["event"])
    return bucket if isinstance(bucket, list) else []


def _find_hook(settings: dict, spec: dict) -> bool:
    """True iff `settings` holds a hook entry on spec's event + matcher with
    any command tagged with spec['marker']."""
    return any(
        spec["marker"] in command
        for h in _bucket(settings, spec)
        if _same_matcher(h, spec)
        for command in _entry_commands(h)
    )


def _find_equivalent_hook(settings: dict, spec: dict) -> bool:
    """True iff `settings` holds an untagged entry on spec's event + matcher
    whose command already does the spec's job (a hand-written `cgh index`
    after a commit). cgh then leaves it alone and adds nothing."""
    pattern = _EQUIVALENT_COMMANDS.get(spec["marker"])
    if pattern is None:
        return False
    return any(
        spec["marker"] not in command and pattern.search(command)
        for h in _bucket(settings, spec)
        if _same_matcher(h, spec)
        for command in _entry_commands(h)
    )


def _drop_hook(settings: dict, spec: dict) -> bool:
    """Remove every command tagged with spec['marker'] from the entries on
    spec's event + matcher; an entry left with no command goes too, the
    user's other commands in it stay. Returns True if anything was dropped."""
    hooks_root = settings.get("hooks")
    if not isinstance(hooks_root, dict):
        return False
    bucket = _bucket(settings, spec)
    dropped = False
    keep: list = []
    for h in bucket:
        inner = h.get("hooks") if isinstance(h, dict) else None
        if not _same_matcher(h, spec) or not isinstance(inner, list):
            keep.append(h)
            continue
        rest = [
            c
            for c in inner
            if not (isinstance(c, dict) and spec["marker"] in str(c.get("command", "")))
        ]
        if len(rest) == len(inner):
            keep.append(h)
            continue
        dropped = True
        if rest:
            h["hooks"] = rest
            keep.append(h)
    if not dropped:
        return False
    if keep:
        hooks_root[spec["event"]] = keep
    else:
        hooks_root.pop(spec["event"], None)
    return True


def _append_hook(settings: dict, spec: dict) -> None:
    """Append a hook entry built from spec into `settings`."""
    hooks_root = settings.setdefault("hooks", {})
    bucket = hooks_root.setdefault(spec["event"], [])
    entry: dict = {"type": "command", "command": spec["command"]}
    if spec.get("async"):
        entry["async"] = True
    if spec.get("statusMessage"):
        entry["statusMessage"] = spec["statusMessage"]
    # Always emit a matcher, even "" (match all). Claude Code's matcher-taking
    # events (PreToolUse, PreCompact, SessionStart, SessionEnd) expect the field
    # present; an entry written without it is undefined and may silently not
    # fire, which is why the PreCompact auto-checkpoint hook was unreliable.
    wrapper: dict = {"matcher": spec.get("matcher", ""), "hooks": [entry]}
    bucket.append(wrapper)


def _mcp_command() -> tuple[str, list[str]]:
    """The command an IDE should spawn for the MCP server, resolved absolutely.

    A GUI process does not inherit the login shell PATH: an IDE launched from
    the Dock or the Start menu sees a bare `/usr/bin:/bin:/usr/sbin:/sbin`,
    so a bare "cgh" never resolves. On Windows the answer is the interpreter
    itself, never `cgh.exe`: the launcher pip and uv generate is unsigned and
    a Defender rule can block it (see cgh.integrations.launcher).
    """
    from cgh.integrations import launcher

    return launcher.server_command()


_BOB_MCP_TIMEOUT_MS = 120_000

# Tools that keep Bob's confirmation prompt: deleting a knowledge entry, a
# network fetch, and indexing a directory outside the repo. Everything else
# reads the graph or writes only to the repo's own .cgh store.
_BOB_CONFIRM_TOOLS = frozenset({"knowledge_forget", "add_directory"})


def _bob_always_allow() -> list[str]:
    """Names of the MCP tools Bob may run without asking.

    Read statically from the @mcp.tool() functions in cgh/server/
    tools_*.py: importing the server to list them costs seconds, and a tool
    added later is picked up without editing a list here."""
    import ast

    server_dir = Path(__file__).resolve().parent.parent / "server"
    names: set[str] = set()
    for path in server_dir.glob("tools_*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if any(
                isinstance(d, ast.Call)
                and isinstance(d.func, ast.Attribute)
                and d.func.attr == "tool"
                for d in node.decorator_list
            ):
                names.add(node.name)
    return sorted(names - _BOB_CONFIRM_TOOLS)


_BOB_HOOK_MARKER = "# cgh-bob-"


def _bob_hook_specs(cli: str, gate: bool) -> list[tuple[str, str | None, str, int]]:
    """(event, matcher, command, timeout) for each cgh Bob hook. The gate
    runs before every tool call, so it is only installed when enabled."""
    specs = [
        (
            "SessionStart",
            None,
            f"{cli} _bob_session_start  {_BOB_HOOK_MARKER}start",
            10,
        ),
        ("UserPromptSubmit", None, f"{cli} _bob_prompt  {_BOB_HOOK_MARKER}prompt", 10),
        ("PostToolUse", ".*", f"{cli} _bob_tool_log  {_BOB_HOOK_MARKER}log", 10),
        ("Stop", None, f"{cli} _bob_stop  {_BOB_HOOK_MARKER}stop", 30),
        # Documented for Bob Shell; an IDE without the event ignores it.
        ("PreCompact", None, f"{cli} _bob_stop  {_BOB_HOOK_MARKER}precompact", 30),
    ]
    if gate:
        specs.append(
            ("PreToolUse", ".*", f"{cli} _bob_gate  {_BOB_HOOK_MARKER}gate", 10)
        )
    return specs


def _install_bob_hooks(root: Path, cli: str) -> list[str]:
    """Write cgh's Bob lifecycle hooks into .bob/settings.json.

    Entries are recognised by their marker comment and replaced, so a
    re-init refreshes them; every other hook and setting in the file is
    kept. The gate follows [bob] checkpoint_gate in the cgh config.
    Returns the events written."""
    import json as _json

    from cgh.cli.commands_bob import _settings

    path = root / ".bob" / "settings.json"
    try:
        data = _json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    hooks = data.setdefault("hooks", {})
    for event in list(hooks):
        kept = [
            group
            for group in hooks[event] or []
            if not any(
                _BOB_HOOK_MARKER in str(h.get("command", ""))
                for h in (group.get("hooks") or [])
            )
        ]
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]

    written: list[str] = []
    for event, matcher, command, timeout in _bob_hook_specs(
        cli, gate=_settings(root)["gate"] > 0
    ):
        group: dict = {
            "hooks": [{"type": "command", "command": command, "timeout": timeout}]
        }
        if matcher is not None:
            group = {"matcher": matcher, **group}
        hooks.setdefault(event, []).append(group)
        written.append(event)
    ensure_dir(path.parent)
    write_json_file(path, data)
    return written


def _hook_command(settings: dict, spec: dict) -> str | None:
    """The command of the installed hook tagged with spec['marker'], or None."""
    for h in _bucket(settings, spec):
        if not _same_matcher(h, spec):
            continue
        for command in _entry_commands(h):
            if spec["marker"] in command:
                return command
    return None


def _ensure_claude_hooks(
    settings_shared: dict, settings_local: dict, cli_prefix: str
) -> dict:
    """
    Idempotently route each cgh hook to the right settings file.

    Returns:
      - added / moved: human-readable labels for breadcrumbs
      - shared_changed / local_changed: True if the corresponding dict
        was mutated (add OR drop). Caller writes each file back only when
        its flag is True so untouched files stay byte-identical on disk.
    """
    from cgh.integrations import launcher

    added: list[str] = []
    moved: list[str] = []
    shared_changed = False
    local_changed = False

    for spec in _claude_hook_specs(cli_prefix):
        right_is_shared = spec["target"] == "shared"
        right = settings_shared if right_is_shared else settings_local
        wrong = settings_local if right_is_shared else settings_shared

        in_wrong = _drop_hook(wrong, spec)
        if in_wrong:
            if right_is_shared:
                local_changed = True
            else:
                shared_changed = True

        if _find_equivalent_hook(right, spec) or _find_equivalent_hook(wrong, spec):
            # The user already runs the same thing by hand: keep their entry
            # as written, add nothing, and drop a copy of ours an older
            # setup added next to it.
            if _drop_hook(right, spec):
                if right_is_shared:
                    shared_changed = True
                else:
                    local_changed = True
            continue

        in_right = _find_hook(right, spec)
        installed = _hook_command(right, spec) if in_right else None
        if installed is not None and "\\" in installed:
            # Written by an older init with a backslashed Windows path, which
            # Git Bash cannot run: replace it with the current command.
            _drop_hook(right, spec)
            in_right = False
        elif (
            installed is not None
            and launcher.starts_with_launcher(installed)
            and not launcher.starts_with_launcher(cli_prefix)
        ):
            # Written by an older init through the cgh.exe launcher, which a
            # Defender rule can block: replace it with the interpreter command.
            _drop_hook(right, spec)
            in_right = False
        if not in_right:
            _append_hook(right, spec)
            if right_is_shared:
                shared_changed = True
            else:
                local_changed = True
            if in_wrong:
                moved.append(spec["label"])
            else:
                added.append(spec["label"])

    return {
        "added": added,
        "moved": moved,
        "shared_changed": shared_changed,
        "local_changed": local_changed,
    }


# ---------------------------------------------------------------------------
# Audit, used by `cgh doctor` to report drift between installed Claude
# integration files and what the current cgh version would write.
# ---------------------------------------------------------------------------

# Markers used to detect installed hooks. Must stay in sync with the spec
# list returned by _claude_hook_specs above. `target` decides which
# settings file should hold the hook:
#   "shared" → .claude/settings.json
#   "local"  → .claude/settings.local.json
_CLAUDE_HOOK_MARKERS = [
    (
        "cgh-reindex-on-commit",
        "PostToolUse",
        "Bash(git commit*)",
        "post-commit reindex",
        "shared",
    ),
    ("cgh-precheck-grep", "PreToolUse", "Grep", "pre-Grep symbol hint", "local"),
    ("cgh-precheck-read", "PreToolUse", "Read", "pre-Read outline hint", "local"),
    ("cgh-precheck-bash", "PreToolUse", "Bash", "pre-Bash search hint", "local"),
    ("cgh-precheck-agent", "PreToolUse", "Agent|Task", "pre-Agent cgh rule", "local"),
    (
        "cgh-compact-hint",
        "UserPromptSubmit",
        "",
        "large-session compaction hint",
        "local",
    ),
]


def _bucket_has(bucket: list, matcher: str, marker: str) -> bool:
    """Helper: scan a hooks list for an entry tagged with `marker` in any of
    its commands, or holding a hand-written equivalent of that hook."""
    equivalent = _EQUIVALENT_COMMANDS.get(marker)
    for h in bucket if isinstance(bucket, list) else []:
        if not isinstance(h, dict) or (h.get("matcher") or "") != (matcher or ""):
            continue
        for command in _entry_commands(h):
            if marker in command or (equivalent and equivalent.search(command)):
                return True
    return False


def audit_claude_integration(root: Path) -> dict:
    """
    Inspect the Claude Code integration files in `root` and report what's
    installed, missing, or stale vs the cgh version currently on PATH.

    Read-only, never writes. `cgh doctor` calls this and renders the
    result; `cgh setup claude` is the action side.
    """
    import json as _json

    from cgh.integrations.skill_installer import (
        _iter_skills,
        detect_modified_skills,
    )

    report: dict = {}

    # .mcp.json, cgh entry present? An entry still under the legacy
    # "codegraph" name works but is reported, with its fix command.
    from cgh.integrations.mcp_name import LEGACY_SERVER_KEY

    mcp_path = root / ".mcp.json"
    mcp_status = "missing"
    if mcp_path.exists():
        try:
            data = _json.loads(mcp_path.read_text(encoding="utf-8"))
            servers = data.get("mcpServers") or {}
            if LEGACY_SERVER_KEY in servers:
                mcp_status = "legacy"
            elif _MCP_SERVER_KEY in servers:
                mcp_status = "ok"
        except (OSError, _json.JSONDecodeError):
            mcp_status = "missing"
    report["mcp_json"] = {
        "status": mcp_status,
        "path": str(mcp_path.relative_to(root)) if mcp_path.exists() else ".mcp.json",
    }

    # Hooks, count present markers vs expected, per file. A hook found
    # in the wrong file (e.g. pre-Grep stuck in settings.json after the
    # split) counts as installed but misplaced; doctor surfaces it so
    # `cgh setup claude` can move it.
    def _load_settings(path: Path) -> dict:
        if not path.exists():
            return {}
        try:
            return _json.loads(path.read_text(encoding="utf-8")) or {}
        except (OSError, _json.JSONDecodeError):
            return {}

    shared = _load_settings(root / ".claude" / "settings.json")
    local = _load_settings(root / ".claude" / "settings.local.json")

    installed_markers: list[str] = []
    missing_labels: list[str] = []
    misplaced_labels: list[str] = []
    for marker, event, matcher, label, target in _CLAUDE_HOOK_MARKERS:
        right = shared if target == "shared" else local
        wrong = local if target == "shared" else shared
        if _bucket_has(right.get("hooks", {}).get(event, []), matcher, marker):
            installed_markers.append(marker)
        elif _bucket_has(wrong.get("hooks", {}).get(event, []), matcher, marker):
            installed_markers.append(marker)
            misplaced_labels.append(label)
        else:
            missing_labels.append(label)
    expected = len(_CLAUDE_HOOK_MARKERS)
    installed = len(installed_markers)
    if installed == expected and not misplaced_labels:
        hook_status = "ok"
    elif misplaced_labels and not missing_labels:
        hook_status = "misplaced"
    elif installed == 0:
        hook_status = "missing"
    else:
        hook_status = "partial"
    report["hooks"] = {
        "status": hook_status,
        "installed": installed,
        "expected": expected,
        "missing": missing_labels,
        "misplaced": misplaced_labels,
    }

    # Skills, count bundled vs on-disk + modified
    bundled = [name for name, _fm, _body, _d in _iter_skills()]
    skills_dir = root / ".claude" / "skills"
    missing_skills: list[str] = []
    for name in bundled:
        if not (skills_dir / name / "SKILL.md").is_file():
            missing_skills.append(name)
    modified_skills = detect_modified_skills(root)
    if not missing_skills and not modified_skills:
        skills_status = "ok"
    elif missing_skills and not modified_skills:
        skills_status = "missing"
    else:
        skills_status = "stale"
    report["skills"] = {
        "status": skills_status,
        "bundled": len(bundled),
        "installed": len(bundled) - len(missing_skills),
        "missing": missing_skills,
        "modified": modified_skills,
    }

    # Usage guidance: present, current, and paid only once per session?
    from cgh.integrations.skill_installer import claude_usage_status

    report["usage_block"] = claude_usage_status(root)

    report["overall"] = (
        "ok"
        if all(
            s["status"] == "ok"
            for s in (
                report["mcp_json"],
                report["hooks"],
                report["skills"],
                report["usage_block"],
            )
        )
        else "drift"
    )
    return report


def _load_mcp_config(path: Path, blocked: bool) -> tuple[dict, str]:
    """Read one client MCP config and pick the key the server goes under.
    Unblocked, a legacy "codegraph" entry is moved to "cgh" first, so the
    caller never writes both. Blocked by a rename blocker, the repo stays
    on "codegraph" and nothing is moved."""
    import json as _json

    from cgh.integrations.mcp_name import migrate_servers, server_key_for

    data = _json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not isinstance(data.get("mcpServers"), dict):
        data["mcpServers"] = {}
    if not blocked:
        migrate_servers(data["mcpServers"])
    return data, server_key_for(data["mcpServers"], blocked)


def _write_mcp_entry(path: Path, entry: dict, blocked: bool) -> None:
    """Register the cgh server in one client MCP config. Settings a user
    added to the existing entry (env, a longer timeout) are kept; the
    command and its arguments are refreshed. Other servers are untouched."""

    data, key = _load_mcp_config(path, blocked)
    previous = data["mcpServers"].get(key)
    if not isinstance(previous, dict):
        previous = {}
    data["mcpServers"][key] = {**previous, **entry}
    write_json_file(path, data)


def _write_mcp_entry_toml(path: Path, entry: dict, blocked: bool) -> bool:
    """Register the cgh server in a TOML client config (Codex config.toml).

    Codex reads MCP servers from a [mcp_servers.<name>] table, not from the
    JSON .mcp.json. Line endings, comments and other tables the user wrote are
    preserved; settings they added to the entry (env, a longer timeout) are
    kept and the command and its arguments are refreshed. Other servers are
    untouched. False when the file is not one cgh can edit: it is left as it
    was and named."""
    import tomlkit
    from tomlkit.exceptions import TOMLKitError
    from tomlkit.items import InlineTable

    from cgh.integrations.toml_config import (
        NotEditable,
        parse_config,
        reads_back,
        write_config,
    )

    old = path.read_bytes() if path.exists() else None
    try:
        doc = parse_config(old or b"")
        before = tomlkit.dumps(doc)
        servers = doc.get("mcp_servers")
        if not isinstance(servers, dict):
            servers = tomlkit.table()
            doc["mcp_servers"] = servers
        if isinstance(servers, InlineTable):
            # An inline table only holds inline tables, and the text around a
            # new one is put together by tomlkit: read it again before writing.
            try:
                _set_toml_server(servers, entry, blocked, tomlkit.inline_table)
                clean = reads_back(doc)
            except (ValueError, TOMLKitError):
                clean = False
            if not clean:
                raise NotEditable("cgh cannot add to its inline mcp_servers table")
        else:
            _set_toml_server(servers, entry, blocked, tomlkit.table)
        if tomlkit.dumps(doc) != before:
            write_config(path, old, doc)
    except NotEditable as why:
        leave_alone(str(path), str(why))
        return False
    return True


def _set_toml_server(
    servers: dict, entry: dict, blocked: bool, new_table: Callable[[], dict]
) -> None:
    """Put ``entry`` in the ``mcp_servers`` table of a TOML document."""
    from cgh.integrations.mcp_name import migrate_servers, server_key_for

    if not blocked:
        migrate_servers(servers)
    key = server_key_for(servers, blocked)
    previous = servers.get(key)
    # Edited in place: a rebuilt table loses the comments written in it.
    table = previous if isinstance(previous, dict) else new_table()
    for k, v in entry.items():
        if table.get(k) != v:
            table[k] = v
    if table is not previous:
        servers[key] = table


def print_rename_blockers(blockers: list, forced: bool = False) -> None:
    """Say what stops the codegraph to cgh rename, and how to clear it."""
    from cgh.integrations.mcp_name import MIGRATE_COMMAND, UPGRADING_DOC

    if forced:
        console.print(
            "    [bold red]!! --force: renaming despite the blockers below. "
            "These rules and hooks no longer apply to the mcp__cgh tools.[/bold red]"
        )
    else:
        console.print(
            '    [bold red]!! MCP server left on "codegraph":[/bold red] the rename '
            'to "cgh" would void these restrictions'
        )
    for b in blockers:
        console.print(f"      [red]-[/red] {b.file}: {b.what}")
        console.print(f"        [dim]fix: {b.fix}[/dim]")
    if not forced:
        console.print(
            f"    [dim]then run {MIGRATE_COMMAND} (see {UPGRADING_DOC})[/dim]"
        )


def migrate_mcp_server_name(root: Path) -> None:
    """Move every config an older cgh wrote from the "codegraph" server
    name to "cgh", and print what changed. Nothing moves while a rename
    blocker stands: the blockers are printed instead."""
    from cgh.integrations.mcp_name import migrate_repo

    result = migrate_repo(root)
    if result.blocked:
        print_rename_blockers(result.blockers)
        return
    for rel in result.servers:
        console.print(
            f"    [yellow]~[/yellow] {rel} "
            "[dim](MCP server renamed codegraph to cgh)[/dim]"
        )
    for rel in result.settings:
        console.print(
            f"    [yellow]~[/yellow] {rel} "
            "[dim](mcp__codegraph rules now mcp__cgh)[/dim]"
        )


def _install_integration(root: Path, tool: str, overwrite_skills: bool = True) -> None:
    """Install MCP config + hooks for an AI tool."""
    import json as _json

    from cgh.integrations.mcp_name import rename_blockers

    # A rename blocker keeps the server on "codegraph": writing "cgh" would
    # void a deny rule or a guard hook keyed on the old tool names.
    blocked = bool(rename_blockers(root))

    # Off Windows: the `cgh` command on PATH, else python -m cgh. On Windows:
    # always the interpreter, never the unsigned cgh.exe launcher.
    from cgh.integrations import launcher

    mcp_entry = launcher.mcp_entry()

    from cgh.integrations.skill_installer import (
        install_bob,
        install_claude,
        install_codex,
        install_cursor,
        install_gemini,
    )

    def _skills_line(tool_label: str, names: list[str]) -> None:
        if names:
            plural = "s" if len(names) != 1 else ""
            joined = ", ".join(names)
            console.print(
                f"    [green]+[/green] {tool_label} [dim]({len(names)} skill{plural}: {joined})[/dim]"
            )

    if tool == "claude":
        mcp_path = root / ".mcp.json"
        _write_mcp_entry(mcp_path, mcp_entry, blocked)
        console.print("    [green]+[/green] .mcp.json [dim](MCP server)[/dim]")

        # Claude hooks, split across two settings files. Shared hooks
        # (committed, team-wide) go into settings.json; local hooks (depend
        # on cgh being on the user's PATH) go into settings.local.json so
        # they don't break teammates who haven't installed cgh.
        settings_dir = root / ".claude"
        ensure_dir(settings_dir)
        shared_path = settings_dir / "settings.json"
        local_path = settings_dir / "settings.local.json"

        shared = (
            _json.loads(shared_path.read_text(encoding="utf-8"))
            if shared_path.exists()
            else {}
        )
        local = (
            _json.loads(local_path.read_text(encoding="utf-8"))
            if local_path.exists()
            else {}
        )

        cli_prefix = launcher.hook_prefix(mcp_entry["command"])

        result = _ensure_claude_hooks(shared, local, cli_prefix)

        if result["shared_changed"]:
            write_json_file(shared_path, shared)
        if result["local_changed"]:
            write_json_file(local_path, local)

        for label in result["added"]:
            target_file = next(
                (
                    s["target"]
                    for s in _claude_hook_specs(cli_prefix)
                    if s["label"] == label
                ),
                "shared",
            )
            target_name = (
                "settings.json" if target_file == "shared" else "settings.local.json"
            )
            console.print(
                f"    [green]+[/green] .claude/{target_name} [dim]({label})[/dim]"
            )
        for label in result["moved"]:
            console.print(
                f"    [yellow]~[/yellow] {label} [dim](moved to the correct settings file)[/dim]"
            )

        # Skills, may preserve local edits if the user said so
        _skills_line(
            ".claude/skills/", install_claude(root, overwrite_modified=overwrite_skills)
        )

    elif tool == "cursor":
        cursor_dir = root / ".cursor"
        ensure_dir(cursor_dir)
        mcp_path = cursor_dir / "mcp.json"
        _write_mcp_entry(mcp_path, mcp_entry, blocked)
        console.print("    [green]+[/green] .cursor/mcp.json [dim](MCP server)[/dim]")
        _skills_line(".cursor/rules/", install_cursor(root))

    elif tool == "codex":
        # Codex CLI reads MCP servers from a [mcp_servers] table in
        # .codex/config.toml (project scope, trusted projects), not from the
        # repo-root .mcp.json, so write the entry there.
        codex_dir = root / ".codex"
        ensure_dir(codex_dir)
        mcp_path = codex_dir / "config.toml"
        if _write_mcp_entry_toml(mcp_path, mcp_entry, blocked):
            console.print(
                "    [green]+[/green] .codex/config.toml "
                "[dim](MCP server for Codex)[/dim]"
            )
        _skills_line("AGENTS.md", install_codex(root))

    elif tool == "gemini":
        # Gemini CLI reads MCP servers from .gemini/settings.json (project
        # scope), not from the repo-root .mcp.json, so the entry goes there.
        mcp_path = root / ".gemini" / "settings.json"
        mcp_path.parent.mkdir(parents=True, exist_ok=True)
        _write_mcp_entry(mcp_path, mcp_entry, blocked)
        console.print(
            "    [green]+[/green] .gemini/settings.json "
            "[dim](MCP server for Gemini)[/dim]"
        )
        _skills_line("GEMINI.md", install_gemini(root))

    elif tool == "bob":
        # The Bob agent reads its MCP servers from .bob/mcp.json in the
        # project, or ~/.bob/settings/mcp.json globally, the project file
        # winning for a same-named server. Its own constants spell both:
        # WORKSPACE_BOB_DIR ".bob" joined with "mcp.json", and with
        # "settings"/"mcp.json" for the global one.
        #
        # The surrounding VS Code shell watches the repo-root .mcp.json as
        # well, but that is the editor's generic MCP surface, not the Bob
        # agent's. Writing both would leave two definitions of one server
        # racing for the same repo's write lock, so only .bob/ is written.
        #
        # Bob is an IDE agent, and a GUI process does not inherit the login
        # shell PATH: a bare "cgh" command fails to spawn, so Bob never
        # starts the server and behaves as if it should already be running.
        # Write the resolved absolute path as the command, and set cwd to
        # the project root so the executable and `--root .` both resolve.
        # Bob's stdio schema is command/args with an optional cwd; there is
        # no "type" field for stdio.
        #
        # Bob's "timeout" is in MILLISECONDS and bounds both the handshake
        # and every tool call; its 60 s default is shorter than a cold start
        # on a slow Windows machine (interpreter start + owner spawn), and a
        # timed-out call makes Bob kill and respawn the server, which takes
        # the owner down with it. "alwaysAllow" lists the tools Bob runs
        # without a confirmation prompt (exact names, no wildcard).
        command, args = _mcp_command()
        bob_dir = root / ".bob"
        ensure_dir(bob_dir)
        mcp_path = bob_dir / "mcp.json"
        data, key = _load_mcp_config(mcp_path, blocked)
        previous = data["mcpServers"].get(key) or {}
        timeout = previous.get("timeout")
        if not isinstance(timeout, int) or timeout < _BOB_MCP_TIMEOUT_MS:
            timeout = _BOB_MCP_TIMEOUT_MS
        # Keep any tool the user approved by hand on top of the safe set.
        always_allow = sorted(
            set(_bob_always_allow()) | set(previous.get("alwaysAllow") or [])
        )
        bob_entry = {
            "command": command,
            "args": args,
            "cwd": str(root.resolve()),
            "timeout": timeout,
            "alwaysAllow": always_allow,
        }
        data["mcpServers"][key] = {**previous, **bob_entry}
        write_json_file(mcp_path, data)
        console.print("    [green]+[/green] .bob/mcp.json [dim](MCP server)[/dim]")
        bob_cli = launcher.hook_prefix(command)
        hooks = _install_bob_hooks(root, bob_cli)
        console.print(
            f"    [green]+[/green] .bob/settings.json [dim](session hooks: "
            f"{', '.join(hooks)})[/dim]"
        )
        _skills_line(".bob/skills/", install_bob(root))
        console.print(
            "    [dim]every workspace instead: copy that entry into "
            "~/.bob/settings/mcp.json[/dim]"
        )


# ---------------------------------------------------------------------------
# cmd_parsers
# ---------------------------------------------------------------------------


def cmd_parsers(args) -> None:
    from cgh.parsers import get_parser_info, get_supported_extensions

    console.print(LOGO)

    table = Table(
        title="Registered Parsers",
        box=box.ROUNDED,
        title_style="bold cyan",
    )
    table.add_column("Language", style="bold")
    table.add_column("Extensions")
    table.add_column("Extracts", style="dim")
    table.add_column("Description", style="dim", max_width=40)

    colors = {
        "python": "green",
        "typescript": "blue",
        "terraform": "magenta",
        "markdown": "cyan",
        "rust": "red",
        "go": "blue",
        "java": "yellow",
    }

    for info in get_parser_info():
        lang = info["lang"]
        color = colors.get(lang, "white")
        exts = " ".join(f"[{color}]{e}[/{color}]" for e in info["extensions"])
        extracts = ", ".join(info["extracts"][:5])
        table.add_row(
            f"[{color}]{lang}[/{color}]",
            exts,
            extracts,
            info.get("description", ""),
        )

    console.print(table)
    console.print(
        f"\n[dim]Total: {len(get_supported_extensions())} file extensions supported[/dim]"
    )
    console.print("\n[dim]To add a new parser: create a file in cgh/parsers/[/dim]")
    console.print("[dim]with @register_parser('.ext') and subclass BaseParser.[/dim]")


# ---------------------------------------------------------------------------
# cmd_setup
# ---------------------------------------------------------------------------


def _setup_migrate(root: Path, force: bool = False) -> None:
    """`cgh setup migrate`: rename the MCP server entry and its rules from
    "codegraph" to "cgh", and nothing else. No integration is installed or
    refreshed, so a repo set up for one client is not handed the others.

    Fails closed: while a rename blocker stands (a deny / ask rule or a
    hook matcher keyed on mcp__codegraph that the rename would void, or an
    unreadable settings layer), nothing changes and the command exits 1.
    --force renames anyway, with a loud warning."""
    from cgh.integrations.mcp_name import migrate_repo

    console.print(
        Panel("[bold]MCP server name: codegraph to cgh[/bold]", border_style="cyan")
    )
    result = migrate_repo(root, force=force)
    if result.blocked:
        print_rename_blockers(result.blockers)
        console.print(
            "    [dim]--force renames anyway and voids the restrictions above[/dim]\n"
        )
        raise SystemExit(1)
    if result.blockers:
        print_rename_blockers(result.blockers, forced=True)
    for rel in result.servers:
        console.print(f"    [yellow]~[/yellow] {rel} [dim](server key now cgh)[/dim]")
    for rel in result.settings:
        console.print(
            f"    [yellow]~[/yellow] {rel} [dim](mcp__codegraph rules now mcp__cgh; "
            "deny and ask rules kept, with a mcp__cgh twin)[/dim]"
        )
    if not result.changed:
        console.print("    [dim]nothing to migrate[/dim]")
    console.print()


def _setup_repair(root: Path, dry_run: bool = False) -> None:
    """`cgh setup repair`: point the cgh entries already written under `root`
    (MCP server configs, hook settings) at the Python interpreter instead of
    the unsigned `cgh.exe` / `cghw.exe` launcher, and change nothing else.

    A Windows concern: elsewhere the launcher is a normal executable, so the
    command says so and leaves the files alone."""
    from cgh.integrations import launcher
    from cgh.integrations.launcher_repair import repair_repo, scan_repo

    console.print(
        Panel("[bold]Start cgh through the interpreter[/bold]", border_style="cyan")
    )
    if not launcher.uses_interpreter():
        console.print(
            "    [dim]nothing to repair: the launcher problem is specific to "
            "Windows with a Python install[/dim]\n"
        )
        return
    result = (scan_repo if dry_run else repair_repo)(root)
    for item in result.changed:
        what = []
        if item.servers:
            what.append(f"{item.servers} server")
        if item.hooks:
            what.append(f"{item.hooks} hook")
        verb = "would change" if dry_run else "now starts through python"
        console.print(
            f"    [yellow]~[/yellow] {item.file} [dim]({', '.join(what)}; {verb})[/dim]"
        )
    for item in result.unreadable:
        console.print(
            f"    [red]!![/red] {item.file} [dim](left alone, unreadable: "
            f"{item.unreadable})[/dim]"
        )
    if not result.changed:
        console.print("    [dim]nothing to repair[/dim]")
    console.print(
        "    [dim]plugin installs and user-level settings are not touched: "
        "see the Windows section of docs/INSTALL.md[/dim]\n"
    )


def _setup_refresh(root: Path, dry_run: bool = False) -> None:
    """`cgh setup refresh`: bring the texts cgh installed under `root` up to
    date, and nothing else. A text a person edited is kept and named.

    Exits 2 when a file could not be read or written. A dry run exits 1 when
    there is something to update."""
    from cgh.integrations.text_refresh import Scan
    from cgh.integrations.worktree import in_git_worktree

    def show(line: str = "") -> None:
        console.print(line, soft_wrap=True, markup=False, highlight=False)

    scan = Scan(root)
    if not scan.texts and not scan.current:
        show("No cgh text in this repo. `cgh init` installs them.")
        return
    if not dry_run:
        scan.refresh()

    show("cgh texts in this repo\n")
    for line in scan.report():
        show(line)
    if scan.texts:
        show()
    changed, failed = scan.count("old") + scan.count("updated"), scan.count("error")
    totals = [f"{changed} {'to update' if dry_run else 'updated'}"]
    for number, label in (
        (scan.count("kept"), "kept"),
        (scan.count("retired"), "not shipped"),
        (failed, "failed"),
    ):
        if number:
            totals.append(f"{number} {label}")
    summary = ", ".join(totals)
    if not changed and len(totals) == 1:
        summary = "Installed texts are up to date"
    show(summary + (". Nothing was written." if dry_run else "."))
    if changed and in_git_worktree(root):
        show("In this worktree, git does not show changes to files `cgh init` hid.")
    if failed:
        raise SystemExit(2)
    if dry_run and changed:
        raise SystemExit(1)


def cmd_setup(args) -> None:
    """
    Generate integration files for AI tools.

    Single source of truth: delegates the heavy lifting to
    _install_integration so MCP config, skills, and (for Claude) hooks
    stay in lock-step with `cgh init`. Adds the non-interactive extras
    on top: auto-accept permissions and the usage-guidelines block.
    """
    from cgh.integrations.skill_installer import install_usage_guidelines

    root = Path(os.path.abspath(args.root))
    target = args.target

    console.print(LOGO)

    valid = ("claude", "cursor", "codex", "gemini", "bob", "all")
    valid += ("migrate", "repair", "refresh")
    if target not in valid:
        console.print(f"[dim]Unknown target: {target}[/dim]")
        console.print(f"[dim]Options: {', '.join(valid)}[/dim]")
        return

    if target == "migrate":
        _setup_migrate(root, force=bool(getattr(args, "force", False)))
        return

    if target == "repair":
        _setup_repair(root, dry_run=bool(getattr(args, "dry_run", False)))
        return

    if target == "refresh":
        _setup_refresh(root, dry_run=bool(getattr(args, "dry_run", False)))
        return

    targets = (
        ["claude", "cursor", "codex", "gemini", "bob"] if target == "all" else [target]
    )

    left_alone.clear()
    console.print(Panel(f"[bold]Setup for {target}[/bold]", border_style="cyan"))
    # The guard was removed in 0.15.0: drop the deny entries and guard
    # hooks an older cgh wrote here, whatever the target.
    _cleanup_guard_leftovers(root)
    migrate_mcp_server_name(root)

    for tool_key in targets:
        console.print(f"\n[bold]{tool_key}[/bold]")
        _install_integration(root, tool_key, overwrite_skills=True)

        if tool_key == "claude":
            added = _configure_claude_auto_accept(root)
            if added:
                console.print(
                    f"    [green]+[/green] .claude/settings.local.json "
                    f"[dim](permissions += {', '.join(added)})[/dim]"
                )

        written = install_usage_guidelines(root, tool_key)
        if written:
            rel = written.replace(str(root) + "/", "")
            console.print(f"    [green]+[/green] {rel} [dim](usage guidelines)[/dim]")

    console.print()
    _print_left_alone()
