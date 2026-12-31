# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-04-12
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: CLI commands: index, watch, serve, force-index.

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from rich import box
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
)
from rich.table import Table

from cgh.cli import (
    LOGO,
    _lang_color,
    _short_path,
    console,
    progress_console,
    show_progress,
)
from cgh.core.config import state_dir_for

# ---------------------------------------------------------------------------
# cmd_index
# ---------------------------------------------------------------------------


def _structural_only() -> None:
    """Keep a CLI index to the graph: no LLM-backed deferred scanner.

    A foreground index (cgh index, init, force-index) would otherwise wait on
    one backend call per changed file, which turned a 3 s `init --from` into
    twenty minutes of `claude -p` once the seed source lagged behind. The
    owner keeps them for files it indexes."""
    from cgh.plugins import scanners
    from cgh.state.deferred_scan import suspend

    suspend()
    if any(getattr(s, "deferred", False) for _, s in scanners()):
        console.print(
            "[dim]LLM scanners skipped for this index; a running owner "
            "still runs them on the files it indexes.[/dim]"
        )


def cmd_index(args: argparse.Namespace) -> None:
    from cgh.core.config import migrate_state_dir
    from cgh.indexer import index_repo
    from cgh.state.ipc import is_owner_alive, read_owner_port

    root = os.path.abspath(args.root)
    force = getattr(args, "force", False)

    # A repo indexed before the rename keeps its index: move .codegraph/ to
    # .cgh/ in place (no-op once migrated, or if an owner holds the legacy dir).
    migrate_state_dir(root)

    console.print(LOGO)
    console.print(f"[dim]Repository:[/dim] [bold]{root}[/bold]\n")

    method = getattr(args, "method", "auto")
    seeded = False
    if seed_from := getattr(args, "from_", ""):
        from cgh.cli.commands_init import _seed_from_checkout

        if method not in ("auto", "incremental"):
            console.print("  [red]--from[/red] cannot be used with that --method.")
            raise SystemExit(2)
        root, source = (os.path.realpath(p) for p in (root, seed_from))
        seeded = _seed_from_checkout(Path(root), Path(source), graph_only=True)
        if seeded:
            method = "incremental"
            console.print(
                "  [dim]Its notes, calls, memory, plans, fetched pages and "
                "settings were not copied.[/dim]"
            )

    # Owner-aware routing: when an owner is alive it holds the graph DB write
    # lock for its entire lifetime, so a direct index_repo() call would race the
    # lock and fail. Route through the owner's incremental_reindex MCP tool
    # instead, it re-checks every File node's blob SHA against HEAD,
    # re-indexes drifted files, and advances scan_meta.git_head. The --force
    # escape hatch preserves the old "fail loud if locked" behavior for
    # users who really want a fresh local lock attempt.
    if not force:
        owner_port = read_owner_port(root) if is_owner_alive(root) else None
        if owner_port:
            from cgh.cli.commands_monitor import _ask_owner_incremental_reindex

            console.print(
                f"[dim]Owner alive on port {owner_port}, routing through "
                "incremental_reindex (drifted blobs, and files .cghignore now "
                "matches). Follow it with[/dim] cgh tail -f"
            )
            console.print(
                "[dim]For a full forced re-walk: stop the owner with "
                "[/dim][cyan]cgh serve --stop[/cyan][dim] then "
                "[/dim][cyan]cgh index --force[/cyan][dim].[/dim]\n"
            )
            stats = _ask_owner_incremental_reindex(root, owner_port)
            if stats is None:
                console.print(
                    Panel(
                        "[yellow]Owner reachable but incremental_reindex failed[/yellow] "
                        "(timeout or RPC error).\n"
                        "Check [cyan].cgh/owner.log[/cyan], or rerun with "
                        "[cyan]cgh index --force[/cyan] after stopping the owner.",
                        title="[yellow]Index Failed[/yellow]",
                        border_style="yellow",
                    )
                )
                return
            _print_index_summary(stats)
            if not getattr(args, "no_claude_state", False):
                _scan_claude_state(root)
            return

    _structural_only()
    task_id = None

    with Progress(
        SpinnerColumn("dots"),
        TextColumn("[bold blue]{task.description}"),
        BarColumn(bar_width=40),
        MofNCompleteColumn(),
        TextColumn("[dim]{task.fields[status]}[/dim]"),
        TimeElapsedColumn(),
        console=progress_console(),
        transient=False,
        # Off when progress is disabled (background owner, post-commit hook,
        # a federated child run with captured output) so it never spams a
        # pipe; force_terminal in progress_console keeps it visible where
        # isatty is unreliable (git-bash / mintty).
        disable=not show_progress(),
    ) as progress:

        def on_discovery(total, method):
            nonlocal task_id
            label = {
                "git_ls_files": "git ls-files",
                "incremental": "incremental",
            }.get(method, "os.walk")
            desc = f"Indexing ({label})"
            if method == "cghignore":
                desc = "Removing (.cghignore)"
            if total > 0:
                task_id = progress.add_task(desc, total=total, status="")
            else:
                task_id = progress.add_task(desc, total=None, status="scanning...")

        def on_file(file_path, status, stats):
            if task_id is not None:
                short = _short_path(str(file_path), root)
                suffix = file_path.suffix.lower()
                color = _lang_color(suffix)
                progress.update(
                    task_id,
                    advance=1,
                    status=f"[{color}]{short}[/{color}]",
                )

        try:
            stats = index_repo(
                root,
                on_file=on_file,
                on_discovery=on_discovery,
                method=method,
            )
            if seeded:
                _finish_seed(root, stats)
        except RuntimeError as exc:
            from cgh.state.index_lock import IndexBusy

            if isinstance(exc, IndexBusy):
                console.print(
                    f"\n  [yellow]Index skipped:[/yellow] another index of this repo "
                    f"is already running (pid {exc.pid}) and covers it. "
                    "[dim]Follow it with[/dim] cgh tail -f"
                )
                return
            if "Could not set lock" in str(exc):
                console.print()
                console.print(
                    Panel(
                        "[yellow]Database is locked by another cgh process.[/yellow]\n\n"
                        "An MCP owner is holding the graph DB write lock for this repo.\n"
                        "Default [cyan]cgh index[/cyan] routes through the owner via MCP, "
                        "[cyan]--force[/cyan] was passed, which skips that path.\n\n"
                        "Either drop [cyan]--force[/cyan], or stop the owner first:\n"
                        "  [cyan]cgh serve --stop[/cyan]",
                        title="[yellow]Index Skipped[/yellow]",
                        border_style="yellow",
                    )
                )
                return
            raise

    _print_index_summary(stats)
    if not getattr(args, "no_claude_state", False):
        _scan_claude_state(root)


def _finish_seed(root: str, stats: dict) -> None:
    """What the incremental pass leaves to do on a store copied from another
    checkout. Adds what it did to ``stats``."""
    import sqlite3

    from cgh.core.db import _backend, get_connection
    from cgh.indexer import _index_extra_dirs, index_repo
    from cgh.state.activity import log
    from cgh.state.index_lock import index_lock

    with index_lock(root):
        if stats.get("mode") == "fallback_full":
            # A full pass does not look for the files that are gone.
            again = index_repo(root, method="incremental")
            stats["deleted_count"] = again.get("deleted_count", 0)
        # An incremental pass removes the files of the declared extra_dirs, which
        # git does not list: without this they would miss until a full index.
        extra = {"indexed": 0, "skipped": 0, "errors": 0}
        _index_extra_dirs(Path(root), extra, log)
        stats["reindexed_count"] = stats.get("reindexed_count", 0) + extra["indexed"]
        stats["errors"] = stats.get("errors", 0) + extra["errors"]
        if _backend(root) == "sqlite":
            # The names of the files just removed stay in free pages otherwise.
            raw = get_connection(root).raw
            raw.commit()
            try:
                raw.execute("VACUUM")
            except sqlite3.Error as exc:
                # It needs room for a second copy of the file. The index is good
                # without it.
                log(root, "vacuum_failed", str(exc))


def _scan_claude_state(root: str) -> None:
    """Refresh the Claude Code memory and plan entries in the FTS index.

    Both live under ``~/.claude``, outside the repository, so the file walk
    never reaches them. Without this step a `cgh reset` leaves the index
    without them until someone remembers the two extra verbs, and a
    `memory_search` comes back empty with nothing to say why.
    """
    from cgh.claude_state.memory import scan_memory_dir
    from cgh.claude_state.plans import scan_plan_dir

    parts: list[str] = []
    for label, scan in (("memory", scan_memory_dir), ("plans", scan_plan_dir)):
        try:
            stats = scan(root)
        except (OSError, ValueError) as exc:
            # Best effort: an unreadable ~/.claude must never fail the index
            # of the repository itself, but it does not get to be silent.
            parts.append(f"{label} unavailable ({exc.__class__.__name__})")
            continue
        parts.append(f"{label} {stats.get('indexed', 0)}")
    console.print(f"[dim]Claude state: {', '.join(parts)}[/dim]")


def _print_index_summary(stats: dict) -> None:
    console.print()
    table = Table(box=box.ROUNDED, title="Index Summary", title_style="bold")
    table.add_column("Metric", style="bold")
    table.add_column("Value", justify="right")
    indexed = stats.get("indexed", stats.get("reindexed_count", 0))
    skipped = stats.get("skipped", stats.get("unchanged_count", 0))
    deleted = stats.get(
        "deleted_count",
        len(stats.get("deleted", [])) if isinstance(stats.get("deleted"), list) else 0,
    )
    method = stats.get("method", stats.get("mode", "?"))
    table.add_row("Files indexed", f"[green]{indexed}[/green]")
    table.add_row("Files skipped", f"[dim]{skipped}[/dim]")
    if deleted:
        table.add_row("Files deleted", f"[yellow]{deleted}[/yellow]")
    if ignored := stats.get("ignored_removed"):
        table.add_row("Removed (.cghignore)", f"[yellow]{ignored}[/yellow]")
    errors = stats.get("errors", 0)
    table.add_row("Errors", f"[red]{errors}[/red]" if errors else "[dim]0[/dim]")
    elapsed = stats.get("elapsed_s", "?")
    table.add_row("Elapsed", f"[cyan]{elapsed}s[/cyan]")
    table.add_row("Method", f"[dim]{method}[/dim]")
    console.print(table)
    if stats.get("cghignore_unread"):
        console.print(
            "[yellow].cghignore cannot be read:[/yellow] no file was removed, and "
            "the lines of the last index that read it still apply."
        )
    _print_same_repository(stats)


def _print_same_repository(stats: dict) -> None:
    """Warn about each repository the index holds more than once."""
    from rich.text import Text

    from cgh.integrations.worktree import same_repository_warning

    for entry in stats.get("same_repository", []):
        # A Text: a folder name is never read as markup or as an emoji.
        console.print(Text(same_repository_warning(entry)), soft_wrap=True)


# ---------------------------------------------------------------------------
# cmd_memory_index
# ---------------------------------------------------------------------------


def cmd_memory_index(args: argparse.Namespace) -> None:
    """Scan the Claude Code memory directory into the FTS index."""
    from cgh.claude_state.memory import scan_memory_dir

    root = os.path.abspath(args.root)
    console.print(LOGO)
    stats = scan_memory_dir(root, verbose=getattr(args, "verbose", False))

    from rich.table import Table

    table = Table(box=box.ROUNDED, title="Memory scan", title_style="bold cyan")
    table.add_column("Metric", style="bold")
    table.add_column("Value", justify="right")
    table.add_row("Memory dir", f"[dim]{stats['memory_dir']}[/dim]")
    table.add_row("Indexed", f"[green]{stats['indexed']}[/green]")
    table.add_row("Skipped", f"[dim]{stats['skipped']}[/dim]")
    table.add_row("Removed", f"[yellow]{stats['removed']}[/yellow]")
    console.print(table)


# ---------------------------------------------------------------------------
# cmd_plan_index
# ---------------------------------------------------------------------------


def cmd_plan_index(args: argparse.Namespace) -> None:
    """Scan ~/.claude/plans/ into the FTS index."""
    from cgh.claude_state.plans import scan_plan_dir

    root = os.path.abspath(args.root)
    console.print(LOGO)
    stats = scan_plan_dir(root, verbose=getattr(args, "verbose", False))

    from rich.table import Table

    table = Table(box=box.ROUNDED, title="Plan scan", title_style="bold cyan")
    table.add_column("Metric", style="bold")
    table.add_column("Value", justify="right")
    table.add_row("Plans dir", f"[dim]{stats['plans_dir']}[/dim]")
    table.add_row("Indexed", f"[green]{stats['indexed']}[/green]")
    table.add_row("Skipped", f"[dim]{stats['skipped']}[/dim]")
    table.add_row("Removed", f"[yellow]{stats['removed']}[/yellow]")
    console.print(table)


# ---------------------------------------------------------------------------
# cmd_watch
# ---------------------------------------------------------------------------


def cmd_watch(args: argparse.Namespace) -> None:
    from cgh.indexer import index_repo
    from cgh.state.watcher import watch_forever

    root = os.path.abspath(args.root)

    console.print(LOGO)
    console.print(f"[dim]Watching:[/dim] [bold]{root}[/bold]\n")

    from cgh.state.index_lock import IndexBusy

    try:
        with console.status("[bold blue]Initial index...", spinner="dots"):
            stats = index_repo(root, verbose=False)
        console.print(
            f"[green]Initial index done[/green] -- {stats['indexed']} files in "
            f"{stats['elapsed_s']}s"
        )
        _print_same_repository(stats)
    except IndexBusy as exc:
        console.print(
            f"[yellow]Initial index skipped:[/yellow] another index of this repo is "
            f"running (pid {exc.pid})"
        )
    console.print("[dim]Watching for changes... (Ctrl-C to stop)[/dim]\n")
    watch_forever(root)


# ---------------------------------------------------------------------------
# cmd_serve
# ---------------------------------------------------------------------------


def cmd_serve(args: argparse.Namespace) -> None:
    from cgh.core.config import migrate_state_dir

    root = os.path.abspath(args.root)

    # A repo indexed before the rename keeps its index: move .codegraph/ to
    # .cgh/ in place before the owner opens the DB (no-op once migrated, or if
    # an owner already holds the legacy dir).
    migrate_state_dir(root)

    # --background: spawn/reuse the owner, drop a persistent keepalive
    # marker (survives this process's exit), then return.
    if getattr(args, "background", False):
        from pathlib import Path

        from cgh.state.ipc import (
            is_owner_alive,
            read_owner_port,
            register_keepalive,
            spawn_owner,
        )

        root_path = Path(root).resolve()
        register_keepalive(root_path)

        if is_owner_alive(root_path):
            port = read_owner_port(root_path)
            console.print(f"[green]Owner already running on port {port}[/green]")
        else:
            port = spawn_owner(
                root_path,
                watch=getattr(args, "watch", False),
                reindex=getattr(args, "reindex", False),
            )
            if port is None:
                console.print("[red]Failed to start owner (see .cgh/owner.log)[/red]")
                return
            console.print(f"[green]Owner started on port {port}[/green]")

        console.print(
            "[dim]Background keepalive registered. "
            "Owner stays alive across Claude sessions.[/dim]\n"
            "[dim]Stop with:[/dim] [cyan]cgh stop[/cyan] [dim]or[/dim] "
            "[cyan]pkill -f 'cgh _serve_owner'[/cyan]"
        )
        return

    # --stop: kill owner + unregister this worker + remove keepalive marker.
    # Wait for the owner to actually exit so a follow-up `cgh serve` doesn't
    # race against a still-shutting-down uvicorn (would falsely report
    # "Owner already running on port X").
    if getattr(args, "stop", False):
        from pathlib import Path

        from cgh.state.ipc import (
            is_owner_alive,
            is_pid_alive,
            owner_pidfile,
            port_file,
            unregister_keepalive,
            unregister_worker,
        )

        root_path = Path(root).resolve()
        unregister_worker(root_path)
        unregister_keepalive(root_path)
        pf = owner_pidfile(root_path)
        if pf.exists():
            try:
                pid = int(pf.read_text(encoding="utf-8").strip())
                # Cross-platform stop: graceful on POSIX (so the owner runs
                # its atexit cleanup), TerminateProcess on Windows.
                from cgh.state.pidfile import terminate

                terminate(pid, graceful_timeout=5.0)
                if is_pid_alive(pid):
                    console.print(
                        f"[yellow]Owner (pid {pid}) force-killed after timeout.[/yellow]"
                    )
                else:
                    console.print(f"[green]Owner (pid {pid}) stopped.[/green]")
                # Belt-and-braces: drop stale ipc files if the owner crashed
                # without running its atexit.
                pf.unlink(missing_ok=True)
                port_file(root_path).unlink(missing_ok=True)
            except (ValueError, ProcessLookupError, PermissionError):
                console.print("[yellow]Owner already stopped.[/yellow]")
                pf.unlink(missing_ok=True)
                port_file(root_path).unlink(missing_ok=True)
        elif is_owner_alive(root_path):
            console.print("[yellow]Owner pidfile missing but port responds.[/yellow]")
        else:
            console.print("[dim]No owner running.[/dim]")
        return

    # Normal foreground serve (stdio proxy). Enter through the lean proxy
    # module, which boots from the IPC primitives alone: importing cgh.server
    # here would load FastMCP and every tool module (~1s) that the bridge
    # never uses. The owner it spawns pays that cost once, in its own process.
    from cgh.state.serve import proxy_main

    sys.exit(proxy_main(root=root, watch=args.watch, reindex=args.reindex))


def cmd_stop(args: argparse.Namespace) -> None:
    """`cgh stop`: a discoverable top-level alias for `cgh serve --stop`.
    Cleanly stops this repo's owner and unregisters the caller's worker and
    the keepalive marker, going through the exact same path (graceful
    terminate on POSIX, TerminateProcess on Windows, stale-ipc cleanup)."""
    args.stop = True
    cmd_serve(args)


def cmd_path(args: argparse.Namespace) -> None:
    """`cgh path --state`: print the resolved per-repo state directory so
    external scripts read it instead of hardcoding `.cgh/` (or the legacy
    `.codegraph/`). Prints the absolute path, one line, nothing else, so it
    is safe in `$(cgh path --state)`."""
    from cgh.core.config import state_dir_for

    print(state_dir_for(args.root).resolve())


# ---------------------------------------------------------------------------
# cmd_force_index
# ---------------------------------------------------------------------------


def cmd_force_index(args: argparse.Namespace) -> None:
    from cgh.indexer import index_file, mark_forced
    from cgh.parsers import get_parser_for_path

    root = Path(os.path.abspath(args.root))
    targets = args.paths
    _structural_only()

    if not args.yes:
        console.print(
            Panel(
                "\n".join(f"  [bold]{t}[/bold]" for t in targets),
                title="[yellow]Force Index[/yellow]",
                subtitle="[dim]Bypasses .gitignore and .git/info/exclude[/dim]",
                border_style="yellow",
            )
        )
        if console.input("[yellow]Continue? [y/N][/yellow] ").strip().lower() not in (
            "y",
            "yes",
        ):
            console.print("[dim]Aborted.[/dim]")
            return

    indexed = 0
    with console.status("[bold yellow]Force indexing...", spinner="dots") as status:
        for p in targets:
            target = Path(p) if os.path.isabs(p) else root / p
            if target.is_file():
                ok = index_file(target, root, force=True)
                if ok:
                    mark_forced(root, target)
                    indexed += 1
                    status.update(
                        "[bold yellow]Indexed:[/bold yellow] "
                        f"{_short_path(str(target), str(root))}"
                    )
            elif target.is_dir():
                for dirpath, _, filenames in os.walk(target):
                    for filename in filenames:
                        full = Path(dirpath) / filename
                        if get_parser_for_path(full) is not None:
                            ok = index_file(full, root, force=True)
                            if ok:
                                mark_forced(root, full)
                                indexed += 1
                                status.update(
                                    "[bold yellow]Indexed:[/bold yellow] "
                                    f"{_short_path(str(full), str(root))}"
                                )
            else:
                console.print(f"  [red]x[/red] {p} (not found)")

    console.print(f"[green]Force-indexed {indexed} file(s)[/green]")


def cmd_reindex_hook(args: argparse.Namespace) -> None:
    """Hidden command invoked by the cgh git hooks (post-merge, post-checkout,
    post-rewrite). Quietly runs an incremental reindex so the graph tracks the
    content brought in by a pull, merge, branch switch, or rebase.

    Never raises and never blocks: any failure here must not disturb the git
    operation that triggered it. The hook script also backgrounds this and
    redirects all output, so it stays invisible in normal use.
    """
    try:
        root = os.path.abspath(getattr(args, "root", os.getcwd()))
        if not (state_dir_for(root)).is_dir():
            return  # repo is not indexed by cgh, nothing to do

        from cgh.state.ipc import is_owner_alive, read_owner_port

        if is_owner_alive(root):
            port = read_owner_port(root)
            if port:
                from cgh.cli.commands_monitor import (
                    _ask_owner_incremental_reindex,
                )

                _ask_owner_incremental_reindex(root, port)
                return

        from cgh.indexer import index_repo
        from cgh.state.deferred_scan import suspend

        # Structural only: no LLM-backed deferred scanner from a git hook.
        # It fires on every checkout of every worktree, and would spawn one
        # backend call per file.
        suspend()
        index_repo(root, method="incremental")
    except Exception:
        # A reindex failure must never break the user's git operation.
        pass
