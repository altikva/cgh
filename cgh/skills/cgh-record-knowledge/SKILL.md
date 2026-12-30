---
name: cgh-record-knowledge
description: "Persist patterns, decisions, gotchas, style preferences and session digests into cgh's knowledge store so they survive across sessions and compactions (the write side; cgh-use-memory is the read side). Triggers after an 'aha' moment, after diagnosing a non-obvious bug, or near the end of a long session."
---

# Record knowledge: cgh write side

Cgh has a persistent knowledge store backed by SQLite FTS. Unlike
memory files (which the user curates via their own memory skill), the
knowledge store is for **insights you produce during a session** so they
survive context compaction and are surfaced automatically on future
`context_for_task` calls.

## When to record (be proactive)

Call `mcp__cgh__knowledge_record` when you notice any of:

| Type | Example | `kind` |
|---|---|---|
| A recurring pattern in the codebase | "All handlers return HTTPException on 404" | `pattern` |
| A decision + its rationale | "Chose Stripe over PayPal because SEPA coverage" | `decision` |
| A non-obvious gotcha | "DuckDB rejects a RO open while a RW conn is live" | `gotcha` |
| A user style preference | "User prefers French in commit bodies" | `style` |
| A glossary term | "RFM = Recency, Frequency, Monetary" | `glossary` |
| Any other reusable insight | "Watcher debounce is 300ms in cgh" | `note` |

Do NOT record:
- Things that are already in CLAUDE.md / memory files: those are already
  surfaced via `memory_search`.
- Trivia only relevant to the current conversation turn.
- The user's questions themselves: only your answers + insights.

## How to record

```
knowledge_record(
    title="short, searchable",       # required
    body="2-5 sentences of detail",  # required
    kind="pattern|decision|gotcha|style|glossary|note",
    tags="comma,separated,short",    # these become the glossary index
    file_refs="path1,path2",         # canonical files this refers to
    session_id="<stable session id>" # optional but recommended
)
```

**Tag discipline**: tags ARE the glossary. Use 2-5 short lowercase tags
per entry. Reuse existing tags when possible: call `knowledge_terms()`
first to see what's already in use.

**A standing instruction that should rule carries a rule line.** Prose
alone is only shown at resume. To make `check_action` (and `cgh check`)
apply it, add one line per rule to the body, each alone on its line:

```
knowledge_record(
    kind="standing_instruction",
    title="No direct push to an integration branch",
    body="""Every change goes through a pull request.

cgh-rule: refuse git.push branch=main|master|develop
cgh-rule: ask git.tag tag=v*""",
)
```

The syntax is `cgh-rule: <refuse|ask|allow> <verb> [key=glob ...]`; the
verbs and their fields are listed under `check` in the CLI reference.
Read the answer: `rules` echoes what was parsed and `rule_errors` names
a line that will never rule. Write `allow` lines only when the user
asked for one: an allow your own session recorded does not count for it.

**Record outcomes**: when a knowledge entry helped or misled you, say so
with `knowledge_outcome(verdict="useful"|"dead_end"|"corrected", entry_id=...,
note="<task>")`, so later searches rank it and resume warns about dead ends.

## Context lifecycle: persist before compaction, reload after

Your context window is finite. Knowledge survives compaction: raw
conversation does not. This is the most important workflow in cgh.

### Before compaction (~80% context usage)

When you sense the window tightening (long session, many tool results,
system warns about approaching limits):

1. **Record everything non-trivial** you learned this session:
   ```
   knowledge_record(title=..., body=..., kind=..., tags=..., file_refs=...)
   ```
   Better to over-record than to lose. If in doubt, record it.

2. **Save the session**:
   ```
   checkpoint(
       session_id=<same id used during the session>,
       title="<what we worked on>",
       digest="<3-8 bullet points of what was learned / decided / shipped>",
       tags="<topics>"
   )
   ```
   This persists a `kind=note` entry stamped with the session_id. A later
   checkpoint of the same session replaces it.

### After compaction / session resume

This is CRITICAL: without this step you restart from zero:

1. `resume(session_id)`: a short summary. Follow its standing
   instructions. When `last_session` is your own (`own: true`), continue
   from its next step; `resume(section="digests")` has the full checkpoint.
2. Otherwise: `knowledge_list(limit=20)` for recent learnings,
   `knowledge_search(query)` for the current task, `memory_search(query)`
   for preferences and feedback, `context_for_task(task)` for an active plan,
   `knowledge_terms()` for the glossary of captured topics.

### Session start (new conversation)

Same reload sequence. Always start with:
```
context_for_task(task="<what the user wants>", session_id=<new_id>)
```
This automatically merges code graph + memory + plans + knowledge.
Then supplement with targeted `knowledge_search` if needed.

## Before recording: check for duplicates

1. `knowledge_search(query="<your planned title>")`
2. If a near-duplicate exists, consider `knowledge_forget(id)` then
   re-record with richer content, rather than creating a second entry.

## Don't

- Don't record the user's raw prompts.
- Don't record secrets, tokens, or PII (the DB sits in `.cgh/`
  which is gitignored but users may inspect it).
- Don't create an entry per line of a decision: one per coherent insight.
- Don't skip `tags`: without them the glossary can't aggregate the topic.
