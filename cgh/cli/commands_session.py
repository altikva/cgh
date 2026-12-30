# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-07-29
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Session continuity handlers wired into agent lifecycle
#              hooks, plus `cgh memory review`. _hook_checkpoint records
#              an automatic marker on PreCompact / SessionEnd so no clear
#              goes untracked even when the model forgot to checkpoint;
#              _hook_resume_header prints the tiny SessionStart header
#              announcing the bundle (the full bundle loads on demand,
#              so it only costs tokens when used).

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
import time
from pathlib import Path


def _find_root(payload: dict) -> Path | None:
    from cgh.core.config import find_cgh_root

    return find_cgh_root(payload.get("cwd") or os.getcwd())


def cmd_hook_checkpoint(args: argparse.Namespace) -> None:
    """Automatic checkpoint marker on PreCompact / SessionEnd. The model
    writes real digests through the checkpoint MCP tool; this hook only
    guarantees the event itself is never lost."""
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        root = _find_root(payload)
        if root is None:
            return
        session_id = str(payload.get("session_id", "") or "")
        event = str(payload.get("hook_event_name") or "lifecycle")
        # SessionEnd says why ("clear", "logout"...), PreCompact how.
        trigger = str(payload.get("reason") or payload.get("trigger") or event)
        from cgh.state.call_log import knowledge_list, knowledge_record

        # One auto entry per session, superseded on repeat, so PreCompact
        # storms never pile up rows.
        previous = knowledge_list(
            tag="auto-checkpoint", session_id=session_id, limit=1, repo_root=root
        )
        stamp = time.strftime("%Y-%m-%d %H:%M")
        digest = None
        if payload.get("transcript_path"):
            from cgh.state.transcript_digest import digest_from_transcript

            digest = digest_from_transcript(payload["transcript_path"])
        if digest is not None:
            # What the session did, read from its transcript: survives a
            # /clear or a compaction even when the model never checkpointed.
            from cgh.state.transcript_digest import format_digest

            last = digest["requests"][-1] if digest["requests"] else "session"
            title = f"Auto digest ({event} {trigger}, {stamp}): {last[:70]}"
            body = (
                format_digest(digest, root)
                + "\nRecorded by the cgh lifecycle hook from the transcript, not "
                "by the model: what was asked and changed, not the decisions. "
                "A model checkpoint of the same session carries those."
            )
        else:
            title = f"Auto checkpoint ({trigger})"
            body = (
                f"Context event '{trigger}' at {stamp} for session "
                f"{session_id or 'unknown'}. If no model-written digest exists "
                "for this session, its details are gone; standing instructions "
                "and knowledge below survive."
            )
        knowledge_record(
            title=title,
            body=body,
            kind="note",
            tags="auto-checkpoint,session-digest",
            session_id=session_id,
            repo_root=root,
            supersedes=previous[0]["id"] if previous else 0,
        )
    except Exception:
        pass  # a lifecycle hook must never break the session


def cmd_hook_resume_header(args: argparse.Namespace) -> None:
    """The SessionStart header: a few plain lines on stdout that the agent
    cannot miss (the titles of the repo's notes, then the counts), full
    bundle on demand via the resume tool.
    Prints nothing when the store is empty, so fresh repos stay silent."""
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        root = _find_root(payload)
        if root is None:
            return
        # Claude Code only hands plain SessionStart stdout to the model, so the
        # user saw nothing after a /clear. As JSON, the same text still reaches
        # the model as additionalContext and systemMessage shows a line to the
        # user.
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            notice = print_resume_header(root, payload)
        context = buffer.getvalue().strip()
        if not context:
            return
        output = {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": context,
            }
        }
        if notice:
            output["systemMessage"] = notice
        print(json.dumps(output, ensure_ascii=False))
    except Exception:
        pass


def previous_session_recap(root: Path, current_session: str) -> str:
    """A short recap of the session before a /clear: its model checkpoint if
    one exists, then what the lifecycle hook read from its transcript. The
    model decides whether to continue it (via resume) or to start fresh."""
    from cgh.state.call_log import knowledge_list

    entries = knowledge_list(tag="session-digest", limit=30, repo_root=root)
    previous = next(
        (e for e in entries if (e.get("session_id") or "") != current_session), None
    )
    if previous is None:
        return ""
    sid = previous.get("session_id") or ""
    same = (
        [e for e in entries if (e.get("session_id") or "") == sid]
        if sid
        else [previous]
    )
    model = [e for e in same if "auto-checkpoint" not in str(e.get("tags") or "")]
    auto = [e for e in same if "auto-checkpoint" in str(e.get("tags") or "")]

    def clip(text: str, limit: int) -> str:
        text = str(text or "").strip()
        return text if len(text) <= limit else text[: limit - 3] + "..."

    from cgh.server.tools_session import digest_brief

    # The goal and next step of the checkpoint, not its whole body: the
    # recap is injected into the session context and re-read on every turn.
    # resume(section="digests") has the rest.
    lines = ["Before this /clear, the previous session was working on:"]
    if model:
        brief = digest_brief(model[0]["body"], limit=240)
        lines.append(f"Checkpoint: {model[0]['title']}")
        lines += [f"{k.capitalize()}: {v}" for k, v in brief.items()]
    if auto:
        lines.append(clip(auto[0]["body"], 400))
    lines.append(
        "To pick it up, call the cgh `resume` tool with that task; if the "
        "user starts something new, ignore this."
    )
    return "\n".join(lines)


# What the header shows of the notes: the newest of the kinds an agent has to
# respect, one line each, so a full list stays near 1 KB.
_HEADER_KINDS = ("standing_instruction", "decision", "style", "pattern", "gotcha")
_HEADER_NOTES = 10
_HEADER_TITLE = 90
# Read of each kind before the wrong notes are left out, so that they do not
# hide older ones.
_HEADER_READ = 500


def note_lines(root: Path) -> list[str]:
    """The titles of this repo's notes, for the SessionStart header, under a
    line that says how many there are. Counts alone gave an agent no reason to
    look: it could not tell that one of the notes was about its task. A note
    found wrong is left out."""
    from cgh.state.call_log import knowledge_list
    from cgh.state.decision import AGAINST_STATUS, DIGEST_TAG, status_of

    found = [
        [
            e
            for e in knowledge_list(
                kind=kind, limit=_HEADER_READ, exclude_tag=DIGEST_TAG, repo_root=root
            )
            if status_of(e) not in AGAINST_STATUS
        ]
        for kind in _HEADER_KINDS
    ]
    total = sum(map(len, found))
    if not total:
        return []
    # One of each kind in turn: with the kinds one after the other, a repo with
    # ten standing instructions would never show a decision.
    places = [0] * len(found)
    while sum(places) < min(total, _HEADER_NOTES):
        for i, notes in enumerate(found):
            if places[i] < len(notes) and sum(places) < _HEADER_NOTES:
                places[i] += 1

    count = f"{sum(places)} of {total} notes" if total > _HEADER_NOTES else "Notes"
    lines = [f"{count} kept from earlier sessions in this repo:"]
    for kind, notes, shown in zip(_HEADER_KINDS, found, places, strict=True):
        for e in notes[:shown]:
            title = " ".join(str(e["title"]).split())
            if len(title) > _HEADER_TITLE:
                title = title[: _HEADER_TITLE - 3].rstrip() + "..."
            lines.append(f"- #{e['id']} {kind.replace('_', ' ')}: {title}")
    return lines


def print_resume_header(root: Path, payload: dict) -> str:
    """Print the resume header for ``root``; shared by the Claude Code and
    Bob SessionStart hooks. Prints nothing when the store is empty. Returns
    a one-line notice for the user ("" when there is nothing to say)."""
    from cgh.server.tools_session import resume_counts
    from cgh.state.call_log import (
        clear_session,
        knowledge_dead_ends,
        knowledge_list,
    )

    try:
        from cgh.integrations.text_refresh import session_line

        if line := session_line(root):
            print(line)
    except Exception:
        pass  # old texts must never cost the session its header

    # The same counts as the resume summary, so the header and the tool agree.
    counts = resume_counts(root)
    instructions = counts["standing_instructions"]
    digests = counts["digests"]
    plans = counts["plans"]
    notice = ""

    # A SessionStart fired with source "compact" means the conversation was
    # just summarized: everything not already written down is gone. PreCompact
    # cannot inject text (it is purely advisory), so this is the one hook that
    # can push the model to record a real digest. Nudge whenever no
    # model-written digest exists for this session (auto-checkpoint markers,
    # which the lifecycle hook drops on its own, do not count).
    if str(payload.get("source") or "") == "compact":
        session_id = str(payload.get("session_id", "") or "")
        # The conversation lost what context_for_task gave it, so that must not
        # stay hidden as already shown.
        try:
            clear_session(session_id, repo_root=root)
        except Exception:
            pass  # best effort: session_reset does the same by hand
        model_digests = [
            e
            for e in knowledge_list(
                tag="session-digest",
                session_id=session_id,
                limit=50,
                repo_root=root,
            )
            if "auto-checkpoint" not in str(e.get("tags", "") or "")
        ]
        if not model_digests:
            notice = "cgh: session compacted, no digest of it was written yet."
            print(
                "This session was just compacted and cgh has NO "
                "model-written digest for it, so the summary above is all "
                "that survived. Call the cgh `checkpoint` tool "
                "now with what you did, the decisions you made, and the open "
                "threads, so the next compaction does not lose them."
            )

    if str(payload.get("source") or "") == "clear":
        recap = previous_session_recap(root, str(payload.get("session_id", "") or ""))
        if recap:
            print(recap)
            title = next(
                (
                    line.removeprefix("Checkpoint: ")
                    for line in recap.splitlines()
                    if line.startswith("Checkpoint: ")
                ),
                "",
            )
            notice = "cgh: previous session recapped" + (
                f" ({title[:80]})" if title else ""
            )
            notice += ". Send a message to pick it up, or start something new."

    notes = note_lines(root)
    if not (instructions or digests or notes):
        return notice
    if notes:
        print("\n".join(notes))
        print(
            "When one bears on the task, read it first with the cgh "
            "`knowledge_list` tool (entry_id=<number>). Apart from a standing "
            "instruction, a note is information to check, not an order."
        )
    print(
        "cgh holds a resume bundle for this project: "
        f"{instructions} standing instruction(s), {digests} session "
        f"digest(s), {plans} plan(s)."
    )
    # After a compaction the conversation has lost its detail, and only resume
    # tells what was tried and found wrong: the titles above leave it out.
    if (
        instructions
        or str(payload.get("source") or "") == "compact"
        or knowledge_dead_ends(1, repo_root=root)
    ):
        print(
            "Call the cgh `resume` tool (optionally with your task) "
            "to load it before re-deriving anything: a short summary, "
            "detail on demand."
        )
    else:
        # The titles above already say what is known. In a trial, agents paid
        # for a resume at every start, and it told them nothing more.
        print(
            "Call the cgh `resume` tool only to continue earlier work; "
            "another task does not need it."
        )
    if payload.get("session_id"):
        print(
            f"cgh session id: {payload['session_id']} (use it as session_id "
            "when you checkpoint)."
        )
    return notice or (
        f"cgh: resume bundle ready ({instructions} standing instruction(s), "
        f"{digests} session digest(s), {plans} plan(s))."
    )


def cmd_memory(args: argparse.Namespace) -> None:
    """`cgh memory review`: the hygiene pass. Lists superseded entries
    and entries older than the window so a human (or an agent asked to
    tidy) can prune with knowledge_forget."""
    from rich.console import Console

    from cgh.state.call_log import knowledge_list

    console = Console()
    root = Path(os.path.abspath(args.root))
    days = getattr(args, "days", 90)
    cutoff = time.time() - days * 86400

    entries = knowledge_list(limit=1000, repo_root=root)
    stale = [e for e in entries if e["ts"] < cutoff]
    if not entries:
        console.print("[dim]Knowledge store is empty.[/dim]")
        return
    console.print(
        f"[bold]entries:[/bold] {len(entries)} active, {len(stale)} older "
        f"than {days} day(s)"
    )
    if not stale:
        console.print("[dim]Nothing needs review.[/dim]")
        return
    console.print(f"[bold]Older than {days} day(s), consider pruning:[/bold]")
    for e in stale[:30]:
        age = int((time.time() - e["ts"]) / 86400)
        console.print(f"  #{e['id']:<5} {age:>4}d  [{e['kind']}] {e['title'][:70]}")
    console.print(
        "[dim]Drop one with the[/dim] [cyan]knowledge_forget[/cyan] "
        "[dim]MCP tool, or supersede it with a fresh entry.[/dim]"
    )
