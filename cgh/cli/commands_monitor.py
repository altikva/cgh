# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-04-12
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: CLI commands: stats, logs, history, diff, doctor, compact.

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from pathlib import Path

from rich import box
from rich.console import Group
from rich.live import Live
from rich.markup import escape as _escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from cgh.cli import LOGO, VERSION, _get_conn, _lang_color, console
from cgh.core.config import state_dir_for
from cgh.core.utils import quiet_subprocess_kwargs

# ---------------------------------------------------------------------------
# cmd_stats
# ---------------------------------------------------------------------------


def _build_stats_group(root: str) -> Group:
    """Build the stats display as a Rich Group, reusable for --live mode."""
    # Reset cached readonly connection so we see fresh counts every tick
    from cgh.core.db import reset_connection as _rst

    _rst()
    return _stats_content(root)


def cmd_stats(args: argparse.Namespace) -> None:
    root = os.path.abspath(args.root)

    if getattr(args, "json", False):
        print(_stats_json(root))
        return

    if getattr(args, "live", False):
        console.print(LOGO)
        console.print("[dim]Live stats (Ctrl-C to stop)[/dim]\n")
        try:
            with Live(
                _build_stats_group(root),
                console=console,
                refresh_per_second=2,
                screen=False,
            ) as live:
                import time as _t

                while True:
                    _t.sleep(0.5)
                    live.update(_build_stats_group(root))
        except KeyboardInterrupt:
            console.print("\n[dim]Stopped.[/dim]")
        return

    console.print(LOGO)
    console.print(_stats_content(root))


def _graph_counts(root: str, on_stuck) -> tuple[dict, dict, bool]:
    """Node and edge counts for `cgh stats`: ``(nodes, edges, locked)``.

    A live owner holds the graph DB for writing, so it is asked first
    (live_graph_stats) and the graph is only opened here when no owner
    answers. ``locked`` is True when neither could count. A timed-out owner
    exits 1 after ``on_stuck`` got the remedy. An owner from an older cgh
    reports no edges; its node counts still beat waiting on its lock.
    """
    from cgh.cli.owner_client import route_owner_read
    from cgh.core.graph_model import STATS_EDGE_TYPES, STATS_NODE_LABELS

    route, served = route_owner_read(root, "stats", "live_graph_stats", {}, on_stuck)
    if route == "owner":
        nodes = {
            label: int(count)
            for label, count in (served.get("nodes") or {}).items()
            if label in STATS_NODE_LABELS
        }
        edges = {
            edge: int(count)
            for edge, count in (served.get("edges") or {}).items()
            if count > 0
        }
        return nodes, edges, False

    graph: dict = {}
    edges = {}
    conn = _get_conn(root, readonly=True) if route == "local" else None
    if conn is None:
        return graph, edges, True
    for label in STATS_NODE_LABELS:
        try:
            graph[label] = conn.count_nodes(label)
        except Exception:
            pass
    for edge_type in STATS_EDGE_TYPES:
        try:
            c = conn.count_edges(edge_type)
            if c > 0:
                edges[edge_type] = c
        except Exception:
            pass
    return graph, edges, False


def _stats_stuck(msg: str) -> None:
    console.print(f"[yellow]{msg}[/yellow]")


def _stats_stuck_json(msg: str) -> None:
    print(json.dumps({"error": msg}, indent=2))


def _stats_content(root: str) -> Group:
    """Produce the stats renderables for a repo as a Rich Group."""
    from cgh.state.call_log import get_stats

    # Read the call log before asking the owner: the owner logs that call,
    # and the counts must match what a local open shows.
    call_stats = get_stats(root)
    graph, edges, graph_locked = _graph_counts(root, _stats_stuck)

    fts_count = 0
    try:
        from cgh.core.fts import get_fts_conn

        fts_conn = get_fts_conn(root)
        fts_count = fts_conn.execute("SELECT COUNT(*) FROM symbols").fetchone()[0]
    except Exception:
        pass

    cgh_dir = state_dir_for(root)
    db_sizes: dict = {}
    total_size = 0
    for f in sorted(cgh_dir.glob("*")) if cgh_dir.exists() else []:
        if f.is_file() and not f.name.endswith(("-shm", "-wal")):
            size = f.stat().st_size
            total_size += size
            db_sizes[f.name] = size

    renderables: list = []

    # Scan freshness banner
    try:
        from cgh.state.scan_meta import copied_notice, format_notice
        from cgh.state.scan_meta import scan_status as _scan_status

        ss = _scan_status(root)
        outdated = format_notice(ss)
        copied = copied_notice(ss)
        if copied:
            renderables.append(
                Text.from_markup(f"[yellow]copied[/yellow], {_escape(copied)}")
            )
        elif outdated:
            word = "reindexing" if ss.get("indexing") else "outdated"
            renderables.append(Text.from_markup(f"[yellow]{word}[/yellow], {outdated}"))
        elif ss.get("indexed_sha"):
            sha_short = (ss["indexed_sha"] or "")[:7]
            branch = ss.get("indexed_branch") or "?"
            dirty = ss.get("dirty")
            if ss.get("fresh"):
                msg = f"[green]fresh[/green], indexed at [bold]{sha_short}[/bold] on [bold]{branch}[/bold]"
            else:
                behind = ss.get("behind_by")
                curr = (ss.get("current_sha") or "")[:7]
                curr_branch = ss.get("current_branch") or "?"
                drift_bits = []
                if behind:
                    drift_bits.append(
                        f"{behind} commit{'s' if behind != 1 else ''} behind"
                    )
                if dirty:
                    drift_bits.append("working tree dirty")
                if branch != curr_branch:
                    drift_bits.append(f"branch {branch} → {curr_branch}")
                drift = ", ".join(drift_bits) or "drifted"
                msg = (
                    f"[yellow]stale[/yellow], indexed at [bold]{sha_short}[/bold] on [bold]{branch}[/bold]  "
                    f"[dim]→ HEAD {curr} ({drift})[/dim]  "
                    f"[dim]run scan_repo to refresh[/dim]"
                )
            renderables.append(Text.from_markup(msg))
    except Exception:
        pass

    if graph_locked:
        renderables.append(
            Panel(
                "[yellow]Graph DB is locked (indexing in progress?). Showing FTS + call log stats only.[/yellow]",
                border_style="yellow",
            )
        )
    else:
        node_table = Table(
            title="Graph Nodes",
            box=box.SIMPLE_HEAD,
            title_style="bold cyan",
            show_lines=False,
        )
        node_table.add_column("Type", style="bold")
        node_table.add_column("Count", justify="right")
        node_table.add_column("", width=20)

        total_nodes = sum(graph.values())
        colors = {
            "File": "white",
            "Function": "green",
            "Class": "yellow",
            "TFResource": "magenta",
            "TFVar": "magenta",
            "MdSection": "cyan",
        }
        for label, count in graph.items():
            if count == 0:
                continue
            color = colors.get(label, "white")
            pct = count / total_nodes * 100 if total_nodes > 0 else 0
            bar_len = int(pct / 5)
            bar = f"[{color}]{'#' * bar_len}[/{color}][dim]{'.' * (20 - bar_len)}[/dim]"
            node_table.add_row(label, f"[{color}]{count:,}[/{color}]", bar)
        node_table.add_section()
        node_table.add_row("[bold]Total[/bold]", f"[bold]{total_nodes:,}[/bold]", "")
        renderables.append(node_table)

        if edges:
            edge_table = Table(
                title="Graph Edges",
                box=box.SIMPLE_HEAD,
                title_style="bold cyan",
                show_lines=False,
            )
            edge_table.add_column("Relationship", style="bold")
            edge_table.add_column("Count", justify="right")
            for edge, count in sorted(edges.items(), key=lambda x: -x[1]):
                edge_table.add_row(edge, f"{count:,}")
            edge_table.add_section()
            edge_table.add_row(
                "[bold]Total[/bold]", f"[bold]{sum(edges.values()):,}[/bold]"
            )
            renderables.append(edge_table)

    info_table = Table(box=box.SIMPLE_HEAD, title="Index Info", title_style="bold cyan")
    info_table.add_column("", style="bold")
    info_table.add_column("", justify="right")
    info_table.add_row("FTS symbols", f"{fts_count:,}")
    for name, size in db_sizes.items():
        if size > 1024 * 1024:
            info_table.add_row(name, f"{size / 1024 / 1024:.1f} MB")
        else:
            info_table.add_row(name, f"{size / 1024:.0f} KB")
    if total_size > 0:
        info_table.add_section()
        if total_size > 1024 * 1024:
            info_table.add_row(
                "[bold]Total storage[/bold]",
                f"[bold]{total_size / 1024 / 1024:.1f} MB[/bold]",
            )
        else:
            info_table.add_row(
                "[bold]Total storage[/bold]", f"[bold]{total_size / 1024:.0f} KB[/bold]"
            )
    renderables.append(info_table)

    if call_stats["total_calls"] > 0:
        call_table = Table(
            title="MCP Tool Calls", box=box.SIMPLE_HEAD, title_style="bold cyan"
        )
        call_table.add_column("Tool", style="bold")
        call_table.add_column("Calls", justify="right")
        call_table.add_column("Agent", justify="right")
        call_table.add_column("Avg ms", justify="right")
        call_table.add_column("Max ms", justify="right")
        call_table.add_column("Errors", justify="right")
        for tool, ts in sorted(
            call_stats.get("tools", {}).items(), key=lambda x: -x[1]["calls"]
        ):
            err_str = (
                f"[red]{ts['errors']}[/red]" if ts["errors"] > 0 else "[dim]0[/dim]"
            )
            call_table.add_row(
                tool,
                str(ts["calls"]),
                str((ts.get("by_origin") or {}).get("agent", 0)),
                f"{ts['avg_latency_ms']:.1f}",
                f"{ts['max_latency_ms']:.1f}",
                err_str,
            )
        call_table.add_section()
        call_table.add_row(
            "[bold]Total[/bold]",
            f"[bold]{call_stats['total_calls']}[/bold]",
            f"[bold]{(call_stats.get('by_origin') or {}).get('agent', 0)}[/bold]",
            "",
            "",
            f"[bold]{call_stats.get('error_count', 0)}[/bold] ({call_stats.get('error_rate', '0%')})",
        )
        renderables.append(call_table)
        renderables.append(_origin_table(call_stats.get("by_origin") or {}))
    else:
        renderables.append(
            Text.from_markup("[dim]MCP tool calls: 0 (no calls logged yet)[/dim]")
        )
    recall = _recall_table(call_stats.get("knowledge_recall") or {})
    if recall is not None:
        renderables.append(recall)

    return Group(*renderables)


def _recall_table(recall: dict) -> Table | None:
    """How well knowledge_search answered: searches by confidence, and the
    zero-hit and low-confidence rates. None before the first search."""
    searches = int(recall.get("searches") or 0)
    if not searches:
        return None
    counts = recall.get("by_confidence") or {}
    table = Table(
        title="Knowledge search recall", box=box.SIMPLE_HEAD, title_style="bold cyan"
    )
    table.add_column("Answer", style="bold")
    table.add_column("Searches", justify="right")
    for key, label in (
        ("high", "high confidence"),
        ("medium", "medium confidence"),
        ("low", "low confidence"),
        ("zero", "no hit"),
    ):
        table.add_row(label, f"{int(counts.get(key) or 0):,}")
    table.add_section()
    table.add_row("[bold]Total[/bold]", f"[bold]{searches:,}[/bold]")
    table.add_row("Zero-hit rate", str(recall.get("zero_hit_rate", "0%")))
    table.add_row("Low-confidence rate", str(recall.get("low_confidence_rate", "0%")))
    return table


_ORIGIN_LABELS = {
    "agent": "agent (MCP client)",
    "hook": "hook",
    "cli": "cli (cgh commands)",
    "internal": "internal",
    "unknown": "unknown (logged before origins)",
}


def _origin_table(by_origin: dict) -> Table:
    """Calls split by who triggered them, so hook traffic is not read as
    agent choices."""
    table = Table(title="Calls by origin", box=box.SIMPLE_HEAD, title_style="bold cyan")
    table.add_column("Origin", style="bold")
    table.add_column("Calls", justify="right")
    for origin, label in _ORIGIN_LABELS.items():
        count = by_origin.get(origin, 0)
        if count:
            table.add_row(label, f"{count:,}")
    return table


def _stats_json(root: str) -> str:
    """Produce the stats as a JSON string (for --json mode)."""
    from cgh.state.call_log import get_stats

    call_stats = get_stats(root)
    graph, edges, _locked = _graph_counts(root, _stats_stuck_json)

    fts_count = 0
    try:
        from cgh.core.fts import get_fts_conn

        fts_conn = get_fts_conn(root)
        fts_count = fts_conn.execute("SELECT COUNT(*) FROM symbols").fetchone()[0]
    except Exception:
        pass

    cgh_dir = state_dir_for(root)
    db_sizes: dict = {}
    for f in sorted(cgh_dir.glob("*")) if cgh_dir.exists() else []:
        if f.is_file() and not f.name.endswith(("-shm", "-wal")):
            db_sizes[f.name] = f.stat().st_size

    return json.dumps(
        {
            "graph": {"nodes": graph, "edges": edges},
            "fts": {"indexed_symbols": fts_count},
            "calls": call_stats,
            "storage": db_sizes,
        },
        indent=2,
    )


# ---------------------------------------------------------------------------
# cmd_status
# ---------------------------------------------------------------------------


def _empty_status_source() -> dict:
    """The default 'nothing resolved' status-source dict.

    counts_source == "none" is the sentinel cmd_status checks to decide
    whether to fall through to the next tier.
    """
    return {
        "file_count": 0,
        "endpoint_count": 0,
        "counts_source": "none",
        "fts_symbols": None,
        "tools": None,
    }


def _status_via_owner(root: str, owner_alive: bool, owner_port: int | None) -> dict:
    """Tier 1: ask a live owner for counts via the live_graph_stats MCP tool.

    Only attempted when the owner is alive and its port is known. Returns a
    status-source dict, counts_source == "owner" on success, else "none".
    The owner's live stats do not include an endpoint count, so it stays 0.
    """
    src = _empty_status_source()
    if not (owner_alive and owner_port):
        return src
    try:
        stats = _ask_owner_live_stats(root, owner_port)
        if stats is not None:
            nodes = stats.get("nodes") or {}
            src["file_count"] = int(nodes.get("File", 0))
            # endpoint count not in live_graph_stats, derive separately if 0
            src["fts_symbols"] = int(stats.get("fts_symbols", 0))
            if isinstance(stats.get("tools"), dict):
                src["tools"] = stats["tools"]
            src["counts_source"] = "owner"
    except Exception:
        pass
    return src


def _status_via_ro_open(root: str) -> dict:
    """Tier 2: open the graph DB read-only and count File / Endpoint nodes.

    Works only when no owner holds the write lock. Returns a status-source
    dict, counts_source == "ro" on success, else "none".
    """
    src = _empty_status_source()
    try:
        from cgh.core.db import get_readonly_connection

        conn = get_readonly_connection(root)
        if conn is not None:
            src["file_count"] = conn.count_nodes("File")
            src["endpoint_count"] = conn.count_nodes("Endpoint")
            src["counts_source"] = "ro"
    except Exception:
        pass
    return src


def _status_via_fts(root: str) -> dict:
    """Tier 3: count symbols straight from the FTS sqlite (always RO-safe).

    Final fallback when both the owner and a RO graph open are unavailable.
    Returns a status-source dict, counts_source == "fts_only" on success,
    else "none".
    """
    src = _empty_status_source()
    try:
        import sqlite3 as _sql

        fts_path = state_dir_for(root) / "fts.db"
        if fts_path.exists():
            from cgh.core.utils import ro_sqlite_uri

            c = _sql.connect(ro_sqlite_uri(fts_path), uri=True)
            src["fts_symbols"] = c.execute("SELECT count(*) FROM symbols").fetchone()[0]
            c.close()
            src["counts_source"] = "fts_only"
    except Exception:
        pass
    return src


def _imports_coverage_line(imports: dict, partial: bool = False) -> str:
    """One line per scan: how many imports were parsed, how many resolved.

    An empty import graph used to be indistinguishable from a language with no
    resolver behind it. Now the language says which one it is.

    When the scan classified the unresolved imports (`external` recorded), the
    ratio is over the internal ones only, and only an internal import left
    unresolved is highlighted: a repo whose scripts import nothing but the
    standard library and third-party packages has nothing to resolve.
    """
    from cgh.imports.resolver import RESOLVABLE_LANGS

    if not imports:
        return "[dim]not recorded, re-run cgh index[/dim]"
    parts: list[str] = []
    for lang in sorted(imports):
        counts = imports[lang] or {}
        seen = counts.get("seen", 0)
        resolved = counts.get("resolved", 0)
        if lang not in RESOLVABLE_LANGS:
            parts.append(f"[dim]{lang} {seen:,} seen, no resolver[/dim]")
        elif "external" in counts:
            external = counts["external"]
            internal = max(seen - external, 0)
            if not internal:
                parts.append(f"[dim]{lang} {external:,} external, none internal[/dim]")
            elif not resolved:
                parts.append(
                    f"[yellow]{lang} 0/{internal:,} internal[/yellow], "
                    f"{external:,} external"
                )
            else:
                parts.append(
                    f"{lang} {resolved:,}/{internal:,} internal, {external:,} external"
                )
        elif seen and not resolved:
            parts.append(f"[yellow]{lang} 0/{seen:,}[/yellow]")
        else:
            parts.append(f"{lang} {resolved:,}/{seen:,}")
    if partial:
        parts.append("[yellow](partial scan)[/yellow]")
    return "  ".join(parts)


def _scan_line(scan: dict, ss: dict) -> str:
    """The Scan row: what was indexed, and whether it still matches the tree.

    A repository with no git HEAD still gets scanned: it may not be a git
    repository at all, which is the normal shape of a federation parent.
    Telling its owner "no scan recorded, run cgh index" sends them to re-run
    something that changes nothing. The recorded timestamp is what tells an
    absent scan apart from one that has no commit to compare against.
    """
    when = _format_indexed_at(scan.get("indexed_at"))
    when_suffix = f"  [dim]· {when}[/dim]" if when else ""
    from cgh.state.scan_meta import copied_notice, format_notice

    copied = copied_notice(ss)
    if copied:
        return f"[yellow]copied[/yellow]  {_escape(copied)}{when_suffix}"
    notice = format_notice(ss)
    if notice:
        word = "reindexing" if ss.get("indexing") else "outdated"
        return f"[yellow]{word}[/yellow]  {notice}{when_suffix}"
    running = ss.get("indexing")
    if running:
        return (
            f"[yellow]indexing[/yellow]  pid {running['pid']} since "
            f"{running['since']}, answers may be incomplete until it ends"
        )
    if ss.get("fresh"):
        return (
            f"[green]fresh[/green]  indexed [bold]{scan['indexed_sha']}[/bold] "
            f"on [bold]{ss.get('indexed_branch') or '?'}[/bold]{when_suffix}"
        )
    if scan.get("indexed_sha"):
        drift = []
        if ss.get("behind_by"):
            drift.append(
                f"{ss['behind_by']} commit{'s' if ss['behind_by'] != 1 else ''} behind"
            )
        if ss.get("dirty"):
            drift.append("working tree dirty")
        return (
            f"[yellow]stale[/yellow]  indexed [bold]{scan['indexed_sha']}[/bold] → "
            f"HEAD [bold]{scan['current_sha']}[/bold]"
            + (f"  ({', '.join(drift)})" if drift else "")
            + when_suffix
        )
    if scan.get("indexed_at"):
        why = (
            "not a git repository"
            if not scan.get("current_sha")
            else "no recorded HEAD"
        )
        return f"[green]indexed[/green]  {why}{when_suffix}"
    return "[dim]no scan recorded, run cgh index[/dim]"


def _format_indexed_at(iso: str | None) -> str:
    """Render a scan_meta ``indexed_at`` ISO timestamp as a local wall-clock
    time plus a relative age (``2026-08-15 14:32 · 3h ago``). Returns "" when
    it is missing or unparseable, so callers can append it unconditionally."""
    if not iso:
        return ""
    from datetime import UTC, datetime

    try:
        when = datetime.fromisoformat(iso)
    except ValueError:
        return ""
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    delta = datetime.now(UTC) - when
    secs = int(delta.total_seconds())
    if secs < 0:
        age = "in the future"
    elif secs < 60:
        age = "just now"
    elif secs < 3600:
        age = f"{secs // 60}m ago"
    elif secs < 86400:
        age = f"{secs // 3600}h ago"
    else:
        age = f"{secs // 86400}d ago"
    stamp = when.astimezone().strftime("%Y-%m-%d %H:%M")
    return f"{stamp} · {age}"


def cmd_status(args: argparse.Namespace) -> None:
    """Quick one-screen health check: owner, freshness, counts, extra_dirs."""
    import json as _json

    from cgh.state.ipc import (
        is_owner_alive,
        live_workers,
        read_owner_port,
    )
    from cgh.state.scan_meta import scan_status as _scan_status

    root = os.path.abspath(args.root)
    # Config deprecation notices (legacy mode = "secure", dead keys) are
    # part of this command's own output (human and --json), so keep them
    # off stderr here.
    notices = _config_notices(root)

    # Owner
    owner_pid = None
    owner_port = None
    if (state_dir_for(root)).exists():
        try:
            owner_pid = int(
                (state_dir_for(root) / "owner.pid").read_text(encoding="utf-8").strip()
            )
        except (OSError, ValueError):
            pass
        owner_port = read_owner_port(root)
    owner_alive = is_owner_alive(root)
    workers = live_workers(root)

    # --refresh: ask the owner to run incremental_reindex BEFORE we read
    # scan_meta. The watcher keeps individual files fresh on each save but
    # never advances scan_meta.git_head, running incremental_reindex does,
    # by checking every file's blob against HEAD and recording the new SHA
    # when they all match.
    if getattr(args, "refresh", False):
        if not owner_alive or not owner_port:
            console.print("[yellow]Cannot refresh: owner is not running.[/yellow]")
            console.print(
                "[dim]Start it with:[/dim] [cyan]cgh serve --background --watch[/cyan] [dim]then re-run.[/dim]\n"
            )
        else:
            console.print(
                "[dim]Calling incremental_reindex via owner, verifying every file's blob against HEAD…[/dim]"
            )
            stats = _ask_owner_incremental_reindex(root, owner_port)
            if stats is None:
                console.print(
                    "[yellow]Refresh call failed (timeout or error).[/yellow]\n"
                )
            else:
                rx = stats.get("reindexed_count", stats.get("indexed", 0))
                un = stats.get("unchanged_count", stats.get("skipped", 0))
                de = stats.get("deleted_count", 0)
                el = stats.get("elapsed_s", "?")
                console.print(
                    f"[green]✓[/green] reindexed={rx}, unchanged={un}, deleted={de}, elapsed={el}s\n"
                )

    # Scan freshness (re-read after possible refresh)
    ss = _scan_status(root)

    # Counts. The graph DB holds an exclusive lock for the lifetime of an
    # open write connection, so when our owner is alive, even a read-only
    # open from this CLI process is blocked. Order of attempts:
    #   1. If the owner is alive AND we know its port, ask it via MCP
    #      (live_graph_stats), authoritative + cheap.
    #   2. Else try a local RO open (works only when no owner is up).
    #   3. As a final fallback, read the FTS sqlite (always RO-safe).
    # Each tier is a helper returning a status-source dict, we take the
    # first one that resolved (counts_source != "none").
    src = _status_via_owner(root, owner_alive, owner_port)
    if src["counts_source"] == "none":
        src = _status_via_ro_open(root)
    if src["counts_source"] == "none":
        src = _status_via_fts(root)

    file_count = src["file_count"]
    endpoint_count = src["endpoint_count"]
    counts_source = src["counts_source"]
    fts_symbols = src["fts_symbols"]
    tools_view = _tools_view(root, src.get("tools"))
    extra_dirs: list[str] = []

    try:
        import tomllib

        cfg = state_dir_for(root) / "config.toml"
        if cfg.exists():
            with open(cfg, "rb") as f:
                extra_dirs = tomllib.load(f).get("cgh", {}).get("extra_dirs", [])
    except Exception:
        pass

    # Federated subrepos, surface them in status so users see at a glance
    # which children this owner fans queries out to and whether they're up.
    subrepos: list[dict] = []
    try:
        from cgh.analysis.federation import (
            child_owner_status,
            resolve_children,
            verify_child,
        )

        for child in resolve_children(root):
            st = verify_child(child)
            owner = child_owner_status(child) if st.ok else None
            subrepos.append(
                {
                    "name": child.name,
                    "path": str(child),
                    "ok": st.ok,
                    "status": (
                        "ok"
                        if st.ok
                        else "no graph db"
                        if st.initialized and not st.has_graphdb
                        else "uninitialized"
                        if st.exists
                        else "missing"
                    ),
                    "owner_alive": bool(owner and owner.alive),
                    "owner_port": owner.port if owner and owner.alive else None,
                }
            )
    except Exception:
        pass

    payload = {
        "version": VERSION,
        "backend": _backend_info(root),
        "root": root,
        "owner": {
            "alive": owner_alive,
            "pid": owner_pid,
            "port": owner_port,
            "workers": len(workers),
        },
        "scan": {
            "fresh": ss.get("fresh"),
            "state": ss.get("state"),
            "indexing": ss.get("indexing"),
            "graph_format": ss.get("graph_format"),
            "graph_format_current": ss.get("graph_format_current"),
            "format_outdated": ss.get("format_outdated"),
            "copied_from": ss.get("copied_from"),
            "indexed_sha": (ss.get("indexed_sha") or "")[:8] or None,
            "indexed_branch": ss.get("indexed_branch"),
            "indexed_at": ss.get("indexed_at"),
            "imports": ss.get("imports") or {},
            "current_sha": (ss.get("current_sha") or "")[:8] or None,
            "dirty": ss.get("dirty"),
            "behind_by": ss.get("behind_by"),
        },
        "graph": {
            "files": file_count,
            "endpoints": endpoint_count,
        },
        "extra_dirs": extra_dirs,
        "tools": tools_view,
        "subrepos": subrepos,
        "module_sources": _module_sources_view(root),
        "notices": notices,
    }

    if getattr(args, "json", False):
        print(_json.dumps(payload, indent=2))
        return

    console.print(LOGO)

    # Owner panel
    if owner_alive:
        owner_line = f"[green]running[/green]  pid={owner_pid} port={owner_port}  {len(workers)} worker(s)"
    elif owner_pid:
        owner_line = f"[yellow]stale pidfile[/yellow]  pid={owner_pid} (not alive)"
    else:
        owner_line = "[dim]not running[/dim]"

    # Freshness
    scan_line = _scan_line(payload["scan"], ss)

    table = Table(box=box.SIMPLE_HEAD, title="cgh status", title_style="bold cyan")
    table.add_column("", style="bold")
    table.add_column("", overflow="fold")
    table.add_row("Version", f"[cyan]{VERSION}[/cyan]")
    table.add_row("Backend", _backend_status_line(root))
    table.add_row("Owner", owner_line)
    table.add_row("Scan", scan_line)
    table.add_row(
        "Imports",
        _imports_coverage_line(
            ss.get("imports") or {}, bool(ss.get("imports_partial"))
        ),
    )
    fts_suffix = f"  [dim]· FTS {fts_symbols:,} symbols[/dim]" if fts_symbols else ""
    if counts_source == "owner":
        files_cell = f"{file_count:,}{fts_suffix}  [dim](via owner)[/dim]"
        endpoints_cell = "[dim]ask the MCP `endpoints` tool[/dim]"
    elif counts_source == "ro":
        files_cell = f"{file_count:,}{fts_suffix}"
        endpoints_cell = f"{endpoint_count:,}"
    elif counts_source == "fts_only":
        files_cell = f"[dim]graph locked[/dim]{fts_suffix}"
        endpoints_cell = "[dim]unknown (graph locked)[/dim]"
    else:
        files_cell = "[dim]unknown[/dim]"
        endpoints_cell = "[dim]unknown[/dim]"
    table.add_row("Files", files_cell)
    table.add_row("Endpoints", endpoints_cell)
    table.add_row("Tools", _tools_cell(tools_view))
    table.add_row(
        "Extra dirs", ", ".join(extra_dirs) if extra_dirs else "[dim]none[/dim]"
    )
    table.add_row("Subrepos", _format_subrepos_cell(subrepos))
    if payload["module_sources"]:
        table.add_row(
            "Module sources",
            "\n".join(_module_sources_lines(payload["module_sources"])),
        )
    console.print(table)
    for notice in notices:
        console.print(f"[yellow]!![/yellow] {notice}")

    # --workers: detailed proxy list with tty + start time + cmdline
    if getattr(args, "workers", False):
        _print_workers_table(workers, owner_pid)


def _tools_view(root: str | Path, from_owner: dict | None) -> dict:
    """[tools] exposure for status. A live owner gives the real counts;
    without one only the configured mode and extra names are known."""
    if from_owner:
        return {**from_owner, "source": "owner"}
    view: dict = {"expose": "all", "extra": [], "source": "config"}
    try:
        from cgh.core.config import load_config

        cfg = load_config(root)
        view["expose"] = cfg.tools_expose
        view["extra"] = list(cfg.tools_extra)
    except Exception:
        pass
    return view


def _tools_cell(view: dict) -> str:
    """The status line for [tools], counted by the owner when it runs."""
    if view.get("source") == "owner":
        cell = str(view.get("label") or view.get("expose"))
        hidden = int(view.get("hidden") or 0)
        if hidden:
            cell += f"  [dim]{hidden} hidden, still callable by name[/dim]"
        unknown = view.get("unknown_extra") or []
        if unknown:
            cell += (
                f"\n[yellow]unknown in extra, ignored:[/yellow] {', '.join(unknown)}"
            )
        return cell
    if view.get("expose") == "core":
        from cgh.core.tool_exposure import CORE_TOOLS

        n = len(view.get("extra") or [])
        return (
            f"core ({len(CORE_TOOLS)} + {n} extra configured)  "
            "[dim]counts need a running owner[/dim]"
        )
    return "all  [dim]counts need a running owner[/dim]"


def _config_notices(root: str | Path) -> list[str]:
    """This repo's config deprecation notices (legacy mode = "secure",
    keys nothing reads), each prefixed with config.toml. Silences the
    stderr notice first: the caller shows them in its own output."""
    from cgh.core.config import (
        config_notices,
        load_config,
        suppress_legacy_mode_warning,
    )

    suppress_legacy_mode_warning()
    try:
        out = [f"config.toml: {n}" for n in config_notices(load_config(root))]
    except Exception:
        return []
    return out + _module_sources_notices(root)


def _module_sources_notices(root: str | Path) -> list[str]:
    """The pinned refs the last scan could not find, and a mapping or ref
    changed since that scan."""
    from cgh.analysis.terraform import module_sources_notices
    from cgh.state.scan_meta import read_meta

    try:
        state = (read_meta(root) or {}).get("module_sources") or {}
        out = [f"config.toml: {n}" for n in module_sources_notices(state)]
        from cgh.indexer import module_sources_changed

        if module_sources_changed(root):
            out.append(
                "config.toml: terraform module_sources or a ref it pins changed "
                "since the last index; run `cgh index` to re-parse the Terraform files"
            )
        return out
    except Exception:
        return []


def _module_sources_view(root: str | Path) -> dict:
    """[terraform] module_sources for status and doctor: one entry per
    mapping of the current config, with its path, whether it is a git
    checkout, and the pinned refs the last scan found (with their commit)
    and missing. A mapping the last scan did not index as configured now
    (added, or its path edited) is marked ``pending`` (reindex needed), with
    the path it was indexed under, if any. {} when no mapping is configured."""
    from cgh.analysis.terraform import ModuleSources, git_toplevel
    from cgh.core.config import load_config
    from cgh.state.scan_meta import read_meta

    try:
        cfg = load_config(root)
        mapping = dict(cfg.terraform_module_sources or {})
    except Exception:
        return {}
    if not mapping:
        return {}
    state = (read_meta(root) or {}).get("module_sources") or {}
    indexed = {m.get("source"): m for m in state.get("mappings") or []}
    mappings = []
    for source, path in sorted(ModuleSources.from_config(cfg, root).mapping):
        done = indexed.get(source)
        if done is not None and done.get("path") == path:
            mappings.append(done)
            continue
        exists = os.path.isdir(path)
        entry = {
            "source": source,
            "path": path,
            "exists": exists,
            "git": bool(exists and git_toplevel(path)),
            "refs_found": {},
            "refs_missing": {},
            "pending": True,
        }
        if done is not None:
            entry["indexed_path"] = done.get("path")
        mappings.append(entry)
    return {"configured": mapping, "mappings": mappings}


def _module_sources_lines(view: dict) -> list[str]:
    """One human line per mapping of a _module_sources_view."""
    from rich.markup import escape

    lines = []
    for m in view.get("mappings") or []:
        found = ", ".join(m.get("refs_found") or {}) or "none"
        missing = ", ".join(m.get("refs_missing") or {})
        kind = "git" if m.get("git") else ("dir" if m.get("exists") else "missing")
        line = f"{escape(m['source'])} -> {escape(m['path'])} ({kind})"
        if m.get("pending"):
            was = m.get("indexed_path")
            line += (
                f" [yellow]pending reindex[/yellow] (indexed: {escape(was)})"
                if was
                else " [yellow]pending reindex[/yellow]"
            )
            lines.append(line)
            continue
        line += f"; refs found: {found}"
        if missing:
            line += f"; [yellow]missing: {escape(missing)}[/yellow]"
        lines.append(line)
    if not lines:
        lines = [
            f"{escape(k)} -> {escape(str(v))} [dim](not indexed yet)[/dim]"
            for k, v in sorted(view.get("configured", {}).items())
        ]
    return lines


def _backend_info(root: str) -> dict:
    """Structured backend info for the --json payload.

    Always returns the same shape, caller can switch on ``on_disk`` to
    distinguish the empty case without checking for missing keys.
    """
    cg = state_dir_for(root)
    duck = cg / "graph.duckdb"
    lite = cg / "graph.sqlite"

    on_disk: list[str] = []
    if duck.exists():
        on_disk.append("duckdb")
    if lite.exists():
        on_disk.append("sqlite")

    env_value = (os.environ.get("CGH_DB") or "").strip().lower()
    env_backend = "sqlite" if env_value == "sqlite" else "duckdb"

    from cgh.core.db import detect_backend_file

    detected = detect_backend_file(root)
    active = detected[0] if detected else None

    return {
        "on_disk": on_disk,
        "active": active,
        "env_var": env_value or None,
        "env_implies": env_backend if env_value else None,
        "mismatch": bool(active and env_value and env_backend != active),
    }


def _backend_status_line(root: str) -> str:
    """One-line description of which graph backend is in use for ``root``.

    Reports:
      - the backend currently on disk (graph.duckdb / graph.sqlite / none)
      - file size for the present DB
      - the CGH_DB env var if set, with a warning when it disagrees with
        what's on disk (the next `cgh index` would write a second file)
    """
    cg = state_dir_for(root)
    duck = cg / "graph.duckdb"
    lite = cg / "graph.sqlite"

    on_disk: list[tuple[str, Path]] = []
    if duck.exists():
        on_disk.append(("duckdb", duck))
    if lite.exists():
        on_disk.append(("sqlite", lite))

    env_value = (os.environ.get("CGH_DB") or "").strip().lower()
    env_backend = "sqlite" if env_value == "sqlite" else "duckdb"
    env_was_set = bool(env_value)

    if not on_disk:
        if env_was_set:
            return (
                f"[dim]none on disk[/dim]  "
                f"[dim](CGH_DB={env_value!r}, next `cgh index` writes a {env_backend} DB)[/dim]"
            )
        return "[dim]none on disk[/dim]  [dim](would create graph.duckdb)[/dim]"

    def _size(p: Path) -> str:
        size = p.stat().st_size
        if size > 1024 * 1024:
            return f"{size / 1024 / 1024:.1f} MB"
        return f"{size / 1024:.0f} KB"

    if len(on_disk) == 1:
        kind, path = on_disk[0]
        colour = "green" if kind == "duckdb" else "magenta"
        label = f"[{colour}]{kind}[/{colour}] ([dim]{path.name}, {_size(path)}[/dim])"
        if env_was_set and env_backend != kind:
            return (
                label
                + f"  [yellow]CGH_DB={env_value!r} mismatch, next index would create a {env_backend} DB[/yellow]"
            )
        return label

    # Both present (rare).
    duck_p = on_disk[0][1]
    lite_p = on_disk[1][1]
    label = (
        f"[yellow]both[/yellow] ([dim]graph.duckdb {_size(duck_p)}, "
        f"graph.sqlite {_size(lite_p)}[/dim])"
    )
    if env_was_set:
        label += f"  [dim]CGH_DB={env_value!r} -> {env_backend} wins[/dim]"
    else:
        label += "  [dim]duckdb wins by default detection[/dim]"
    return label


def _format_subrepos_cell(subrepos: list[dict]) -> str:
    """One-liner for the Subrepos row in `cgh status`.

    Compact: `2 federated · ondonne-frontend [up :54052], ondonne-infra [idle]`.
    Empty: dim "none".
    """
    if not subrepos:
        return "[dim]none[/dim]"
    parts: list[str] = []
    for s in subrepos:
        name = s["name"]
        if not s["ok"]:
            badge = f"[yellow]{s['status']}[/yellow]"
        elif s["owner_alive"]:
            badge = f"[green]up :{s['owner_port']}[/green]"
        else:
            # "idle", not "down": a child with no owner attached is the normal
            # resting state, and federated reads open its database read-only
            # without one. "down" read as a fault nobody needed to fix.
            badge = "[dim]idle[/dim]"
        parts.append(f"{name} {badge}")
    return f"{len(subrepos)} federated · " + ", ".join(parts)


def _ask_owner_incremental_reindex(root: str, port: int) -> dict | None:
    """
    HTTP-call the owner's `incremental_reindex` MCP tool. This compares every
    File node's stored git blob SHA to the current HEAD blob, re-indexes any
    that drifted, and writes scan_meta with HEAD's SHA on success, which is
    what `cgh status --refresh` needs to advance the recorded SHA.

    Generous timeout (5 min) since on a large repo with many drifted files
    this can take a while. Returns the parsed stats dict or None on failure.
    """
    return _call_owner_tool(root, port, "incremental_reindex", timeout=300.0)


def _ask_owner_live_stats(root: str, port: int, timeout: float = 1.5) -> dict | None:
    return _call_owner_tool(root, port, "live_graph_stats", timeout=timeout)


def _call_owner_tool(root: str, port: int, tool: str, timeout: float) -> dict | None:
    """
    HTTP-call any MCP tool on the running owner with the given timeout.
    Returns the parsed JSON dict on success, None on any failure (timeout,
    auth, HTTP error, malformed body). Used by cgh status when the owner
    is alive and the local CLI can't open the graph DB read-only.
    """
    from cgh.cli.owner_client import call_owner_tool

    reply = call_owner_tool(root, tool, port=port, timeout=timeout)
    if not reply.ok or not isinstance(reply.data, dict):
        return None
    return reply.data


def _print_workers_table(worker_pids: list[int], owner_pid: int | None) -> None:
    """Render a table of every proxy worker with ps metadata."""
    import subprocess

    pids = list(worker_pids)
    if owner_pid and owner_pid not in pids:
        pids.append(owner_pid)

    if not pids:
        console.print("\n[dim]No workers registered.[/dim]")
        return

    # One ps call, many PIDs → fewer subprocess invocations
    try:
        r = subprocess.run(
            [
                "ps",
                "-o",
                "pid=,tty=,lstart=,command=",
                "-p",
                ",".join(str(p) for p in pids),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            **quiet_subprocess_kwargs(),
        )
        lines = [ln.rstrip() for ln in r.stdout.splitlines() if ln.strip()]
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        lines = []

    info: dict[int, tuple[str, str, str]] = {}
    for line in lines:
        # pid tty lstart(5 tokens) command(rest)
        parts = line.split(None, 6)
        if len(parts) < 7:
            continue
        try:
            pid = int(parts[0])
        except ValueError:
            continue
        tty = parts[1]
        lstart = " ".join(parts[2:6])
        cmd = parts[6]
        info[pid] = (tty, lstart, cmd)

    tbl = Table(
        box=box.SIMPLE_HEAD,
        title="workers + owner",
        title_style="bold cyan",
    )
    tbl.add_column("role", style="bold", width=8)
    tbl.add_column("pid", justify="right", width=7)
    tbl.add_column("tty", width=10)
    tbl.add_column("started", style="dim", width=20)
    tbl.add_column("command", overflow="fold", style="dim")

    if owner_pid:
        tty, lstart, cmd = info.get(owner_pid, ("?", "?", "?"))
        tbl.add_row("[green]owner[/green]", str(owner_pid), tty, lstart, cmd)

    for pid in worker_pids:
        tty, lstart, cmd = info.get(pid, ("?", "?", "?"))
        tbl.add_row("proxy", str(pid), tty, lstart, cmd)

    console.print()
    console.print(tbl)


# ---------------------------------------------------------------------------
# cmd_reset
# ---------------------------------------------------------------------------


def _stray_owner_pids(root: Path) -> list[int]:
    """Pids of `_serve_owner` processes whose --root is exactly ``root``.
    Empty where `ps` is missing (native Windows): the pidfile stop covers
    the known owner there."""
    import subprocess

    try:
        out = subprocess.run(
            ["ps", "-axo", "pid=,args="],
            capture_output=True,
            text=True,
            timeout=3,
            **quiet_subprocess_kwargs(),
        ).stdout
    except (FileNotFoundError, OSError, subprocess.SubprocessError):
        return []
    target = str(root)
    pids: list[int] = []
    for line in out.splitlines():
        pid_str, _, args = line.strip().partition(" ")
        argv = args.split()
        if "_serve_owner" not in argv or "--root" not in argv:
            continue
        i = argv.index("--root")
        if i + 1 < len(argv) and os.path.abspath(argv[i + 1]) == target:
            try:
                pid = int(pid_str)
            except ValueError:
                continue
            if pid != os.getpid():
                pids.append(pid)
    return pids


def cmd_reset(args: argparse.Namespace) -> None:
    """
    Nuke the graph + FTS DBs, kill the owner, then optionally re-index
    and re-publish. Use after a schema migration or when the graph gets
    into a weird state.
    """
    import shutil

    from cgh.state.ipc import owner_pidfile

    root = Path(os.path.abspath(args.root))
    cg_dir = state_dir_for(root)
    if not cg_dir.exists():
        console.print("[yellow]Not initialized.[/yellow]")
        return

    # 1. Confirm, before anything is stopped or deleted
    if not args.yes:
        targets = _reset_targets(cg_dir)
        server = owner_pidfile(root).exists() or _stray_owner_pids(root)
        if targets:
            console.print("[yellow]Will delete:[/yellow]")
            for t in targets:
                console.print(f"  - {t.relative_to(root)}")
        if server:
            console.print("[yellow]Will stop the cgh server of this repo.[/yellow]")
        if targets or server:
            resp = input("Proceed? [y/N] ").strip().lower()
            if resp not in ("y", "yes"):
                console.print("[dim]Aborted.[/dim]")
                return

    # 2. Kill the owner if it's running
    owner_pid_path = owner_pidfile(root)
    if owner_pid_path.exists():
        try:
            pid = int(owner_pid_path.read_text(encoding="utf-8").strip())
            # Cross-platform: graceful on POSIX, TerminateProcess on Windows.
            from cgh.state.pidfile import terminate

            terminate(pid, graceful_timeout=3.0)
        except (ValueError, ProcessLookupError, OSError):
            pass

    # Defensive: kill a stray owner of THIS repo whose pidfile was lost. Only
    # this root: a name-only sweep killed every cgh owner on the machine, so
    # a reset in one worktree took down the servers of all the others.
    for stray in _stray_owner_pids(root):
        try:
            os.kill(stray, 9)
        except OSError:
            pass

    # 3. Delete. Listed again: a server adds and removes files as it stops.
    targets = _reset_targets(cg_dir)
    if not targets:
        console.print("[dim]Nothing to delete.[/dim]")
    else:
        for t in targets:
            try:
                if t.is_dir():
                    shutil.rmtree(t, ignore_errors=True)
                else:
                    t.unlink(missing_ok=True)
            except OSError:
                pass
        console.print(f"[green]Cleaned {len(targets)} items.[/green]")

    # 4. Optionally drop extra_dirs from config.toml
    if args.drop_extra_dirs:
        config_path = cg_dir / "config.toml"
        if config_path.exists():
            from cgh.core.config_edit import ConfigEditError, remove_key

            try:
                if remove_key(config_path, "cgh", "extra_dirs"):
                    console.print("[green]Dropped extra_dirs from config.toml[/green]")
            except ConfigEditError as exc:
                console.print(f"[red]Could not drop extra_dirs:[/red] {exc}")

    # 5. Re-index (unless --no-reindex)
    if not args.no_reindex:
        from cgh.cli.commands_index import cmd_index

        cmd_index(
            __import__("argparse").Namespace(
                root=str(root),
                verbose=False,
                method="auto",
            )
        )


def _reset_targets(cg_dir: Path) -> list[Path]:
    """What `cgh reset` deletes in a state directory: the graph, the full-text
    index and what a server left behind. Notes and settings are not in it."""
    targets = []
    # graph.duckdb is the DuckDB backend (default), graph.sqlite the
    # standalone-binary backend; a reset must remove whichever is present
    # or a corrupt graph survives the reset.
    for name in (
        "graph.duckdb",
        "graph.sqlite",
        "fts.db",
        "scan_meta.json",
        "activity.log",
    ):
        p = cg_dir / name
        if p.exists():
            targets.append(p)
    # Both backends also write .wal / .tmp / shm sidecar files.
    for p in cg_dir.iterdir():
        if (
            p.is_file()
            and (p.name.startswith("graph.") or p.name.startswith("fts.db"))
            and p not in targets
        ):
            targets.append(p)
    # Workers dir + port + pid files (leftovers)
    for name in ("server.pid", "server.port", "owner.pid", "workers"):
        p = cg_dir / name
        if p.exists():
            targets.append(p)
    return targets


def _pid_alive(pid: int) -> bool:
    # Cross-platform; os.kill(pid, 0) would terminate the process on Windows.
    from cgh.state.pidfile import process_alive

    return process_alive(pid)


# ---------------------------------------------------------------------------
# cmd_tail
# ---------------------------------------------------------------------------


def cmd_tail(args: argparse.Namespace) -> None:
    """Live view of scan/watcher activity. Works while MCP server is running."""
    import datetime as _dt
    import time as _t

    from cgh.state.activity import tail as _act_tail

    root = os.path.abspath(args.root)
    n = getattr(args, "limit", 30)

    _EVENT_STYLE = {
        "scan_start": "bold cyan",
        "scan_end": "bold green",
        "scan_progress": "cyan",
        "scan_error": "red",
        "reindex": "green",
        "error": "red",
    }

    def _build():
        entries = _act_tail(root, n=n)
        table = Table(
            title="cgh activity",
            box=box.SIMPLE_HEAD,
            title_style="bold cyan",
        )
        table.add_column("When", style="dim", width=8)
        table.add_column("Event", width=14)
        table.add_column("Detail", overflow="fold")
        if not entries:
            table.add_row("--:--:--", "[dim]no activity yet[/dim]", "")
        now = _t.time()
        for ts, event, detail in entries:
            age = now - ts
            if age < 60:
                when = f"{int(age)}s ago"
            elif age < 3600:
                when = f"{int(age / 60)}m ago"
            else:
                when = _dt.datetime.fromtimestamp(ts).strftime("%H:%M:%S")
            style = _EVENT_STYLE.get(event, "white")
            table.add_row(when, f"[{style}]{event}[/{style}]", detail)
        return table

    if not getattr(args, "follow", False):
        console.print(_build())
        return

    console.print("[dim]Tailing cgh activity (Ctrl-C to stop)[/dim]\n")
    try:
        with Live(
            _build(), console=console, refresh_per_second=2, screen=False
        ) as live:
            while True:
                _t.sleep(0.5)
                live.update(_build())
    except KeyboardInterrupt:
        console.print("\n[dim]Stopped.[/dim]")


# ---------------------------------------------------------------------------
# cmd_logs
# ---------------------------------------------------------------------------


def cmd_logs(args: argparse.Namespace) -> None:
    from cgh.state.call_log import clear_logs, get_logs

    root = os.path.abspath(args.root)

    if args.clear:
        count = clear_logs(root)
        console.print(f"[yellow]Cleared {count} log entries.[/yellow]")
        return

    logs = get_logs(
        repo_root=root,
        tool=args.tool,
        limit=args.limit,
        errors_only=args.errors,
    )

    if args.json:
        print(json.dumps(logs, indent=2))
        return

    console.print(LOGO)

    if not logs:
        console.print("[dim]No call logs found.[/dim]")
        return

    table = Table(
        title=f"Call Logs (last {len(logs)})",
        box=box.SIMPLE_HEAD,
        title_style="bold",
    )
    table.add_column("Time", style="dim", width=19)
    table.add_column("", width=3)
    table.add_column("Tool", style="bold")
    table.add_column("Origin", style="dim")
    table.add_column("Latency", justify="right")
    table.add_column("Size", justify="right")
    table.add_column("Args", max_width=40, overflow="ellipsis")

    for entry in logs:
        status = (
            Text("OK", style="green")
            if entry["success"]
            else Text("ERR", style="bold red")
        )
        try:
            parsed = json.loads(entry["args"])
            args_str = " ".join(f"{k}={v}" for k, v in parsed.items())[:40]
        except (json.JSONDecodeError, TypeError):
            args_str = entry["args"][:40]

        latency_style = (
            "red"
            if entry["latency_ms"] > 100
            else "yellow"
            if entry["latency_ms"] > 20
            else "green"
        )

        table.add_row(
            entry["timestamp"],
            status,
            entry["tool"],
            entry.get("origin") or "[dim]?[/dim]",
            f"[{latency_style}]{entry['latency_ms']:.1f}ms[/{latency_style}]",
            f"{entry['result_size']:,}B",
            f"[dim]{args_str}[/dim]",
        )

    console.print(table)


# ---------------------------------------------------------------------------
# cmd_history
# ---------------------------------------------------------------------------


def cmd_history(args: argparse.Namespace) -> None:
    """Show recent indexing activity grouped by day."""
    from datetime import datetime, timedelta

    root = os.path.abspath(args.root)
    days = args.days
    cgh_dir = state_dir_for(root)
    log_path = cgh_dir / "call_log.db"

    console.print(LOGO)

    if not log_path.exists():
        console.print(
            "[dim]No call log found. MCP tools have not been called yet.[/dim]"
        )
        return

    try:
        conn = sqlite3.connect(str(log_path))
    except Exception as exc:
        console.print(f"[red]Cannot open call_log.db: {exc}[/red]")
        return

    cutoff = (datetime.now() - timedelta(days=days)).timestamp()

    # Per-day stats
    rows = conn.execute(
        "SELECT date(timestamp, 'unixepoch', 'localtime') AS day, "
        "COUNT(*) AS total, "
        "SUM(CASE WHEN success = 0 THEN 1 ELSE 0 END) AS errors "
        "FROM call_log WHERE timestamp >= ? "
        "GROUP BY day ORDER BY day DESC",
        (cutoff,),
    ).fetchall()

    if not rows:
        console.print(f"[dim]No activity in the last {days} day(s).[/dim]")
        conn.close()
        return

    # Top tools per day
    day_tools = {}
    tool_rows = conn.execute(
        "SELECT date(timestamp, 'unixepoch', 'localtime') AS day, "
        "tool, COUNT(*) AS cnt "
        "FROM call_log WHERE timestamp >= ? "
        "GROUP BY day, tool ORDER BY day DESC, cnt DESC",
        (cutoff,),
    ).fetchall()

    for day, tool, cnt in tool_rows:
        day_tools.setdefault(day, []).append((tool, cnt))

    conn.close()

    table = Table(
        title=f"Activity: Last {days} Day(s)",
        box=box.ROUNDED,
        title_style="bold cyan",
    )
    table.add_column("Date", style="bold")
    table.add_column("Calls", justify="right")
    table.add_column("Errors", justify="right")
    table.add_column("Top Tools")

    for day, total, errors in rows:
        err_str = f"[red]{errors}[/red]" if errors > 0 else "[dim]0[/dim]"
        top = day_tools.get(day, [])[:3]
        top_str = ", ".join(f"[cyan]{t}[/cyan]({c})" for t, c in top)
        table.add_row(day, str(total), err_str, top_str)

    console.print(table)

    # Grand total
    grand_total = sum(r[1] for r in rows)
    grand_errors = sum(r[2] for r in rows)
    console.print(
        f"\n[dim]Total: {grand_total} calls, {grand_errors} errors across {len(rows)} day(s)[/dim]"
    )


# ---------------------------------------------------------------------------
# cmd_diff
# ---------------------------------------------------------------------------


def cmd_diff(args: argparse.Namespace) -> None:
    """Show files changed since last index."""
    import subprocess

    root = os.path.abspath(args.root)
    since = args.since

    console.print(LOGO)
    console.print(f"  [dim]Repository:[/dim] [bold]{root}[/bold]\n")

    # Get parseable extensions
    from cgh.parsers import get_supported_extensions

    supported = set(get_supported_extensions())

    # Changed files
    try:
        result = subprocess.run(
            ["git", "diff", "--name-only", since],
            timeout=30,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=root,
            **quiet_subprocess_kwargs(),
        )
        changed_files = [f for f in result.stdout.strip().splitlines() if f]
    except (FileNotFoundError, subprocess.TimeoutExpired):
        console.print("[red]git unavailable or timed out.[/red]")
        return

    # Untracked files
    try:
        result_untracked = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard"],
            timeout=30,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=root,
            **quiet_subprocess_kwargs(),
        )
        untracked_files = [f for f in result_untracked.stdout.strip().splitlines() if f]
    except (FileNotFoundError, subprocess.TimeoutExpired):
        untracked_files = []

    # Categorize changed files
    parseable_changed = []
    other_changed = []
    for f in changed_files:
        suffix = Path(f).suffix.lower()
        if suffix in supported:
            parseable_changed.append(f)
        else:
            other_changed.append(f)

    # Categorize untracked files
    parseable_untracked = [
        f for f in untracked_files if Path(f).suffix.lower() in supported
    ]

    if not changed_files and not parseable_untracked:
        console.print(f"[dim]No changes since {since}.[/dim]")
        return

    # Show parseable changed files
    if parseable_changed:
        table = Table(
            title=f"Changed Files (parseable) since {since}",
            box=box.SIMPLE_HEAD,
            title_style="bold cyan",
        )
        table.add_column("File", style="bold")
        table.add_column("Language")

        for f in sorted(parseable_changed):
            suffix = Path(f).suffix.lower()
            color = _lang_color(suffix)
            table.add_row(f"[{color}]{f}[/{color}]", f"[{color}]{suffix}[/{color}]")
        console.print(table)

    # Show non-parseable changed files
    if other_changed:
        console.print(
            f"\n[dim]  + {len(other_changed)} non-parseable changed file(s)[/dim]"
        )

    # Show untracked parseable
    if parseable_untracked:
        console.print()
        table = Table(
            title="Unindexed New Files (parseable)",
            box=box.SIMPLE_HEAD,
            title_style="bold yellow",
        )
        table.add_column("File", style="bold")
        table.add_column("Language")

        for f in sorted(parseable_untracked):
            suffix = Path(f).suffix.lower()
            color = _lang_color(suffix)
            table.add_row(f"[{color}]{f}[/{color}]", f"[{color}]{suffix}[/{color}]")
        console.print(table)

    # Summary
    console.print()
    console.print(
        Panel(
            f"[bold]{len(parseable_changed)}[/bold] parseable changed  |  "
            f"[bold]{len(parseable_untracked)}[/bold] new unindexed  |  "
            f"[bold]{len(other_changed)}[/bold] other",
            border_style="cyan",
        )
    )


# ---------------------------------------------------------------------------
# cmd_doctor
# ---------------------------------------------------------------------------


# How long a freshly started owner may stay silent before the probe calls it
# stuck. Callers wait up to 90 s for a cold start on a large repo.
_OWNER_STARTUP_GRACE_S = 120.0


def owner_probe(root: str | Path, timeout: float = 5.0) -> tuple[bool, str]:
    """Is this repo's owner healthy, for a supervisor to poll.

    An owner only lives while an agent needs it, so NO owner is a healthy
    state: the probe never starts one and a supervisor must not either. The
    one unhealthy state is an owner process that is alive, past its startup
    window, and does not answer a real tool call, which is what a wedged owner
    or a poisoned graph connection looks like from outside. The cure is `cgh stop`: the next
    agent call starts a fresh owner.

    Returns (healthy, one-line detail)."""
    import time as _time

    from cgh.state.index_lock import holder
    from cgh.state.ipc import (
        is_pid_alive,
        owner_pidfile,
        read_owner_pid,
        read_owner_port,
    )

    root = str(root)
    pid = read_owner_pid(root)
    if pid is None or not is_pid_alive(pid):
        return True, "no owner running (nothing to supervise)"
    if holder(root):
        # A long index keeps the owner busy; slow answers are expected.
        return True, f"owner pid {pid} is indexing"
    try:
        age = _time.time() - owner_pidfile(root).stat().st_mtime
    except OSError:
        age = None
    if age is not None and age < _OWNER_STARTUP_GRACE_S:
        # A cold start on a large repo can take over a minute before the
        # port answers; a supervisor must not stop an owner that is coming up.
        port = read_owner_port(root)
        if port is not None and _ask_owner_live_stats(root, port, timeout=timeout):
            return True, f"owner pid {pid} answers on port {port}"
        return True, f"owner pid {pid} is starting ({int(age)} s old)"
    for attempt in range(2):
        port = read_owner_port(root)
        if port is not None and _ask_owner_live_stats(root, port, timeout=timeout):
            return True, f"owner pid {pid} answers on port {port}"
        if attempt == 0:
            # Starting up or shutting down: give it one more chance.
            _time.sleep(2.0)
            if not is_pid_alive(pid):
                return True, "owner exited (nothing to supervise)"
    return False, f"owner pid {pid} is alive but does not answer; run: cgh stop"


def _launcher_findings(root: Path) -> tuple[bool | None, list[str]]:
    """(blocked, lines) for the Windows launcher check; blocked is None off
    Windows (and in the standalone binary), where there is nothing to check.

    The lines explain a blocked launcher and name the command that repairs
    the entries already written, or list the entries that still name a
    launcher that works today."""
    from cgh.integrations import launcher
    from cgh.integrations.launcher_repair import scan_repo

    if not launcher.uses_interpreter():
        return None, []
    repair = "python -m cgh setup repair"
    probes = [launcher.probe_launcher(path) for path in launcher.find_launchers()]
    blocked = [p for p in probes if p.blocked]
    lines: list[str] = []
    if blocked:
        asr = launcher.asr_rule_state()
        for probe in blocked:
            lines.extend(launcher.explain_block(probe, asr, repair))
    stale = scan_repo(root).changed
    if stale:
        files = ", ".join(f"{item.file} ({item.count})" for item in stale)
        lines.append(
            f"still started through a cgh launcher: {files}. "
            f"Run {repair} to start them through the interpreter."
        )
    return bool(blocked), lines


def cmd_doctor(args: argparse.Namespace) -> None:
    """Health check, verify all cgh components are working."""
    import shutil

    root = Path(os.path.abspath(args.root))

    if getattr(args, "owner", False):
        # Machine-friendly: one line, exit code carries the verdict.
        healthy, detail = owner_probe(root)
        print(detail)
        raise SystemExit(0 if healthy else 1)
    cgh_dir = state_dir_for(root)
    notices = _config_notices(root)

    console.print(LOGO)
    console.print(f"  [dim]Project:[/dim] [bold]{root}[/bold]\n")

    checks: list[tuple[str, bool, str]] = []

    # 1. .cgh/ exists
    cg_exists = cgh_dir.exists() and cgh_dir.is_dir()
    checks.append(
        (
            ".cgh/ directory",
            cg_exists,
            "initialized" if cg_exists else "run 'cgh init' first",
        )
    )

    # 2. graph DB accessible
    graph_ok = False
    graph_msg = "not found"
    from cgh.core.db import detect_backend_file

    detected = detect_backend_file(root)
    graph_label = detected[1].name if detected else "graph DB"
    if detected is not None:
        try:
            from cgh.core.db import get_readonly_connection

            conn = get_readonly_connection(root)
            if conn is not None:
                graph_ok = True
                graph_msg = "accessible"
            else:
                from cgh.state.ipc import is_owner_alive, read_owner_pid

                # The owner holds the write lock for its whole lifetime, so a
                # locked graph with this checkout's owner up is the healthy
                # state, not a failure. Only a lock nobody here owns blocks.
                if is_owner_alive(root):
                    graph_ok = True
                    graph_msg = (
                        f"held by this checkout's owner (pid {read_owner_pid(root)})"
                    )
                else:
                    graph_msg = "locked by another process"
        except Exception as exc:
            graph_msg = f"error: {exc}"
    checks.append((graph_label, graph_ok, graph_msg))

    # 3. fts.db accessible
    fts_ok = False
    fts_msg = "not found"
    fts_path = cgh_dir / "fts.db"
    if fts_path.exists():
        try:
            from cgh.core.fts import get_fts_conn

            fts_conn = get_fts_conn(root)
            fts_conn.execute("SELECT COUNT(*) FROM symbols").fetchone()
            fts_ok = True
            fts_msg = "accessible"
        except Exception as exc:
            fts_msg = f"error: {exc}"
    else:
        fts_msg = "not created yet (run 'cgh index')"
    checks.append(("fts.db", fts_ok, fts_msg))

    # 4. call_log.db accessible
    call_ok = False
    call_msg = "not found"
    call_path = cgh_dir / "call_log.db"
    if call_path.exists():
        try:
            from cgh.state.call_log import get_stats as _cl_stats

            _cl_stats(root)
            call_ok = True
            call_msg = "accessible"
        except Exception as exc:
            call_msg = f"error: {exc}"
    else:
        call_msg = "not created yet (created on first MCP call)"
    checks.append(("call_log.db", call_ok, call_msg))

    # 5. config.toml exists and valid
    config_ok = False
    config_msg = "not found"
    config_path = cgh_dir / "config.toml"
    if config_path.exists():
        try:
            from cgh.core.config import load_config

            load_config(root)
            config_ok = True
            config_msg = "valid"
        except Exception as exc:
            config_msg = f"parse error: {exc}"
    checks.append(("config.toml", config_ok, config_msg))

    # 6. Parsers can load
    parsers_ok = False
    parsers_msg = "import failed"
    try:
        from cgh.parsers import get_parser_info

        info = get_parser_info()
        parsers_ok = True
        parsers_msg = f"{len(info)} parser(s) loaded"
    except Exception as exc:
        parsers_msg = f"error: {exc}"
    checks.append(("parsers", parsers_ok, parsers_msg))

    # 7. git available
    git_ok = shutil.which("git") is not None
    checks.append(("git", git_ok, "found" if git_ok else "not in PATH"))

    # 8. .cghignore exists
    cghignore_path = root / ".cghignore"
    cghignore_ok = cghignore_path.exists()
    checks.append(
        (
            ".cghignore",
            cghignore_ok,
            "found" if cghignore_ok else "not found (optional)",
        )
    )

    # 9. MCP server (fastmcp import)
    mcp_ok = False
    mcp_msg = "fastmcp not installed"
    try:
        import fastmcp  # noqa: F401

        mcp_ok = True
        mcp_msg = "ready"
    except ImportError:
        mcp_msg = "fastmcp not installed"
    checks.append(("MCP server", mcp_ok, mcp_msg))

    # 10. MCP server name: an older cgh registered "codegraph"; the server
    # still starts, but agents see mcp__codegraph__ tools and the allow
    # rules drift from what this version writes. A rename blocker is worse:
    # a deny / ask rule or a guard hook keyed on mcp__codegraph that the
    # rename would void (or already voided), or a settings layer that cannot
    # be read. That one is a failure, and blocks --strict.
    from cgh.integrations.mcp_name import (
        MIGRATE_COMMAND,
        legacy_findings,
        rename_blockers,
    )

    blockers = rename_blockers(root)
    rename_blocked = bool(blockers)
    pending = sorted({rel for rel, _what in legacy_findings(root)})
    if blockers:
        name_ok = False
        name_msg = (
            f"rename blocked by {len(blockers)} restriction(s) keyed on "
            "mcp__codegraph, see below"
        )
    elif pending:
        name_ok = False
        name_msg = (
            f'still on the "codegraph" name in {", ".join(pending)}: '
            f"run {MIGRATE_COMMAND}"
        )
    else:
        name_ok, name_msg = True, "cgh"
    checks.append(("MCP server name", name_ok, name_msg))

    # 11. Windows only: the unsigned cgh.exe / cghw.exe launcher pip and uv
    # generate can be blocked by a Defender attack surface reduction rule.
    # Blocked is a failure; a configuration that still names a launcher that
    # does start is only reported below.
    launcher_blocks, launcher_lines = _launcher_findings(root)
    if launcher_blocks is not None:
        checks.append(
            (
                "launcher",
                not launcher_blocks,
                "blocked, see below" if launcher_blocks else "starts",
            )
        )

    # Display results
    table = Table(
        title="Health Check",
        box=box.ROUNDED,
        title_style="bold cyan",
    )
    table.add_column("Component", style="bold")
    table.add_column("", width=3)
    table.add_column("Status")

    pass_count = 0
    for name, ok, msg in checks:
        icon = "[green]OK[/green]" if ok else "[red]!![/red]"
        msg_style = "green" if ok else "yellow"
        table.add_row(name, icon, f"[{msg_style}]{msg}[/{msg_style}]")
        if ok:
            pass_count += 1

    console.print(table)
    for line in launcher_lines:
        console.print(f"[yellow]!![/yellow] {_escape(line)}")
    # Informational, not a check: where mapped Terraform modules resolve.
    for line in _module_sources_lines(_module_sources_view(root)):
        console.print(f"  [dim]module_sources:[/dim] {line}")
    # Informational, not a failed check: the config still loads.
    for notice in notices:
        console.print(f"[yellow]!![/yellow] {notice}")
    # What blocks the rename, each with its fix: cgh never edits these.
    for b in blockers:
        console.print(f"[red]!![/red] {_escape(str(b))}")
    if blockers:
        console.print(
            f"[red]!![/red] then run {MIGRATE_COMMAND} (docs/UPGRADING-0.19.md)"
        )
    # Informational too: an index from an older graph format still answers,
    # with fewer edges, until its one-time re-parse; never blocks --strict.
    # So is a store copied from another checkout: its answers point at that
    # tree until `cgh index` rebuilds it here.
    try:
        from cgh.state.scan_meta import (
            copied_notice,
            format_notice,
            scan_status,
        )

        ss = scan_status(root)
        outdated = format_notice(ss)
        copied = copied_notice(ss)
    except Exception:
        outdated = copied = None
    if copied:
        console.print(f"[yellow]!![/yellow] {_escape(copied)}")
    if outdated:
        console.print(f"[yellow]!![/yellow] {outdated}")
    # Informational, not a check: a stale plugin is skipped, cgh still works.
    for reason in _too_old_plugin_reasons(root):
        from rich.markup import escape

        console.print(f"[yellow]!![/yellow] plugin skipped: {escape(reason)}")

    # Overall
    total = len(checks)
    if pass_count == total:
        console.print(
            Panel(
                f"[bold green]All {total} checks passed.[/bold green]",
                border_style="green",
            )
        )
    else:
        failed = total - pass_count
        console.print(
            Panel(
                f"[bold yellow]{pass_count}/{total} checks passed, {failed} issue(s).[/bold yellow]",
                border_style="yellow",
            )
        )

    # Claude Code integration audit, separate section since it answers
    # a different question (is what's installed in .claude/ up-to-date with
    # this cgh version) and the fix command is also different (cgh setup
    # claude, not anything in this repo's .cgh/).
    try:
        from cgh.cli.commands_init import audit_claude_integration

        audit = audit_claude_integration(root)
    except Exception:
        audit = None

    if audit is not None:
        _print_claude_audit(audit)
    _print_text_report(root)

    # --strict: exit non-zero when a blocking check failed, so a script can gate
    # on it instead of parsing the table. Blocking excludes the optional
    # .cghignore and the "not created yet" states (a fresh init before the first
    # index is not a failure); a missing config.toml on an un-set-up worktree,
    # an unreadable graph, or missing parsers do count.
    if getattr(args, "strict", False):
        blocking = [
            name
            for name, ok, msg in checks
            if not ok
            and name != ".cghignore"
            # A repo merely not migrated yet still works and does not block;
            # a rename blocker (a restriction keyed on the old tool names)
            # is a failure.
            and not (name == "MCP server name" and not rename_blocked)
            and "not created yet" not in msg
            and "(optional)" not in msg
        ]
        if blocking:
            console.print(
                f"[red]strict: {len(blocking)} blocking check(s) failed: "
                f"{', '.join(blocking)}[/red]"
            )
            raise SystemExit(1)


def _too_old_plugin_reasons(root: Path) -> list[str]:
    """Why each installed first-party plugin too old for this core was
    skipped. Empty when none is, or when plugins cannot be loaded."""
    try:
        from cgh.plugins import load_plugins

        return [r.reason for r in load_plugins(root) if r.too_old]
    except Exception:
        return []


def _print_text_report(root: Path) -> None:
    """The texts cgh installed here, for every agent, that are not simply up
    to date. Informational: it never blocks --strict."""
    from cgh.integrations.text_refresh import Scan

    try:
        scan = Scan(root)
    except Exception as exc:
        console.print(
            f"[yellow]!![/yellow] cgh texts not checked: {type(exc).__name__}"
        )
        return
    if not scan.texts:
        return
    console.print("\n[bold]Texts cgh installed for your agents[/bold]")
    for line in scan.report():
        console.print(line, soft_wrap=True, markup=False, highlight=False)
    if scan.count("old"):
        console.print(
            "[yellow]!![/yellow] [cyan]cgh setup refresh[/cyan] updates the old "
            "ones and nothing else"
        )


def _print_claude_audit(audit: dict) -> None:
    """Render the Claude Code integration audit produced by
    audit_claude_integration() as a Rich table with a fix hint when stale."""
    icon = {
        "ok": "[green]OK[/green]",
        "missing": "[red]!![/red]",
        "partial": "[yellow]~~[/yellow]",
        "stale": "[yellow]~~[/yellow]",
        "misplaced": "[yellow]~~[/yellow]",
        "legacy": "[yellow]~~[/yellow]",
    }

    tbl = Table(
        title="Claude Code integration",
        box=box.ROUNDED,
        title_style="bold cyan",
    )
    tbl.add_column("Artifact", style="bold")
    tbl.add_column("", width=3)
    tbl.add_column("Detail")

    m = audit["mcp_json"]
    if m["status"] == "ok":
        mcp_detail = "[green]present[/green]"
    elif m["status"] == "legacy":
        mcp_detail = (
            '[yellow]still named "codegraph"[/yellow]  '
            "[dim](run cgh setup migrate)[/dim]"
        )
    else:
        mcp_detail = "[red]missing[/red]"
    tbl.add_row(
        ".mcp.json (cgh entry)",
        icon.get(m["status"], "[dim]?[/dim]"),
        mcp_detail,
    )

    h = audit["hooks"]
    if h["status"] == "ok":
        detail = f"[green]{h['installed']}/{h['expected']} hooks installed[/green]"
    elif h["status"] == "misplaced":
        misplaced = ", ".join(h.get("misplaced", []))
        detail = (
            f"[yellow]{h['installed']}/{h['expected']} installed[/yellow]  "
            f"[dim](in wrong settings file: {misplaced})[/dim]"
        )
    else:
        bits = []
        if h.get("missing"):
            bits.append(f"missing: {', '.join(h['missing'])}")
        if h.get("misplaced"):
            bits.append(f"wrong file: {', '.join(h['misplaced'])}")
        detail = f"[yellow]{h['installed']}/{h['expected']} installed[/yellow]  [dim]({'; '.join(bits)})[/dim]"
    tbl.add_row(
        ".claude hooks (settings + local)",
        icon.get(h["status"], "[dim]?[/dim]"),
        detail,
    )

    s = audit["skills"]
    bits = [f"{s['installed']}/{s['bundled']} installed"]
    if s["missing"]:
        bits.append(f"missing: {', '.join(s['missing'])}")
    if s["modified"]:
        bits.append(f"modified: {', '.join(s['modified'])}")
    detail = (
        ("[green]" if s["status"] == "ok" else "[yellow]")
        + ", ".join(bits)
        + ("[/green]" if s["status"] == "ok" else "[/yellow]")
    )
    tbl.add_row(".claude/skills/", icon.get(s["status"], "[dim]?[/dim]"), detail)

    u = audit["usage_block"]
    if u["status"] == "ok":
        usage_detail = f"[green]present[/green] ({u.get('path')})"
    elif u["status"] == "stale":
        usage_detail = (
            f"[yellow]stale: {u.get('path')}, {u.get('bytes', 0)} B per session"
            "[/yellow]"
        )
    else:
        usage_detail = "[red]missing[/red]"
    tbl.add_row(
        "CLAUDE.md usage block",
        icon.get(u["status"], "[dim]?[/dim]"),
        usage_detail,
    )

    console.print()
    console.print(tbl)

    if audit["overall"] != "ok":
        console.print(
            Panel(
                "[yellow]Drift detected.[/yellow] Run [cyan]cgh setup claude[/cyan] "
                "to install what is missing; it also overwrites edited skills. "
                "For old texts alone, run [cyan]cgh setup refresh[/cyan].",
                border_style="yellow",
            )
        )


# ---------------------------------------------------------------------------
# cmd_compact
# ---------------------------------------------------------------------------


def cmd_compact(args: argparse.Namespace) -> None:
    """Vacuum SQLite DBs and show before/after sizes."""
    root = os.path.abspath(args.root)
    cgh_dir = state_dir_for(root)

    console.print(LOGO)

    if not cgh_dir.exists():
        console.print("[yellow].cgh/ not found. Run 'cgh init' first.[/yellow]")
        return

    def _fmt_size(size_bytes: int) -> str:
        if size_bytes > 1024 * 1024:
            return f"{size_bytes / 1024 / 1024:.1f} MB"
        return f"{size_bytes / 1024:.0f} KB"

    # DBs to vacuum. The main graph DB is owned + write-locked, so it's
    # reported for size only, not vacuumed here.
    sqlite_dbs = ["fts.db", "call_log.db"]
    results: list[tuple[str, int, int]] = []

    for db_name in sqlite_dbs:
        db_path = cgh_dir / db_name
        if not db_path.exists():
            continue

        before = db_path.stat().st_size
        try:
            conn = sqlite3.connect(str(db_path))
            conn.execute("VACUUM")
            conn.close()
            after = db_path.stat().st_size
            results.append((db_name, before, after))
        except Exception as exc:
            console.print(f"  [red]x[/red] {db_name}: {exc}")

    # Graph DB size (read-only info)
    from cgh.core.db import detect_backend_file

    detected = detect_backend_file(root)
    graph_path = detected[1] if detected else None
    graph_label = graph_path.name if graph_path else "graph DB"
    graph_size = 0
    if graph_path is not None and graph_path.exists():
        graph_size = graph_path.stat().st_size

    # Display
    table = Table(
        title="Compact Results",
        box=box.ROUNDED,
        title_style="bold cyan",
    )
    table.add_column("Database", style="bold")
    table.add_column("Before", justify="right")
    table.add_column("After", justify="right")
    table.add_column("Saved", justify="right")

    total_saved = 0
    for db_name, before, after in results:
        saved = before - after
        total_saved += saved
        saved_str = (
            f"[green]-{_fmt_size(saved)}[/green]" if saved > 0 else "[dim]0[/dim]"
        )
        table.add_row(db_name, _fmt_size(before), _fmt_size(after), saved_str)

    if graph_size > 0:
        table.add_row(
            f"[dim]{graph_label}[/dim]",
            _fmt_size(graph_size),
            "[dim]---[/dim]",
            "[dim]N/A[/dim]",
        )

    console.print(table)

    console.print(
        Panel(
            f"[bold]Reclaimed: {_fmt_size(total_saved)}[/bold]"
            if total_saved > 0
            else "[bold]Already compact, no space reclaimed.[/bold]",
            border_style="green" if total_saved > 0 else "dim",
        )
    )
