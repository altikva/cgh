---
name: cgh-use-memory
description: "Check cgh's memory and plan indexes before asking the user about preferences, before re-deriving facts from the conversation, and when the user hints at a past plan. Uses memory_search and context_for_task."
---

# Use cgh memory + plan indexes

Claude Code's auto-memory and plan-mode files are now indexed by
cgh. Query them **before** asking the user to repeat themselves
or before ignoring context you already have access to.

## Triggers → tool

| Situation | Tool to call first |
|---|---|
| User is about to do something that may have a stored preference (commit, PR, code style, naming) | `mcp__cgh__memory_search(query="<topic>", kind="feedback")` |
| User mentions a past plan | `mcp__cgh__context_for_task(task="<keywords>")`: it lists the matching plan files |
| Facing a problem that might be solved before (gotchas, patterns) | `mcp__cgh__knowledge_search(query="<keywords>")` |
| About to make a choice ("should I ...", "which ... do we use", "how do we ...") | `mcp__cgh__decide(question="<the question>")`: the best earlier decision, quoted, with the evidence against it and a confidence. Use `knowledge_search` to browse a topic, `decide` to settle a choice |
| Unsure what topics are already captured | `mcp__cgh__knowledge_terms()` (glossary) |
| User asks *"what do you know about this project"* | `mcp__cgh__memory_search(kind="project")` + `knowledge_list()` |
| Any non-trivial task | `mcp__cgh__context_for_task`: merges memory + plan + knowledge |

## When to RECORD knowledge (not just read it)

Call `mcp__cgh__knowledge_record` when you notice:
- A **pattern** the codebase follows (*"all handlers return HTTPException on 404"*)
- A **decision** with rationale (*"chose Stripe over PayPal because SEPA coverage"*)
- A **gotcha** worth saving (*"DuckDB rejects a RO open while a RW conn is live"*)
- A **style** preference (*"user prefers French in commit bodies"*)
- A **glossary** term (*"RFM = Recency, Frequency, Monetary"*)

Use `kind` to classify and `tags` to make it discoverable (tags form the
glossary via `knowledge_terms`).

## Context compaction

Before a long session gets compacted/summarized, call:

  `mcp__cgh__checkpoint(session_id, digest, title=..., tags=...)`

with a distilled summary of what was learned. It persists across
sessions: a future `context_for_task` call with relevant keywords
will surface it automatically.

## `context_for_task` now returns memory + plans

The unified `context_for_task` tool surfaces:
- top code symbols (as before),
- top 3 Claude Code memory entries matching the task,
- top 2 related plan files.

Prefer this for task kickoff: one call gives the full picture.

## Session dedup (optional, recommended)

When you make multiple `context_for_task` calls in the same session,
pass `session_id=<stable-string>` (any id stable for the current user
session). Cgh hides already-shown nodes on subsequent calls so
you don't re-read the same symbols/memories/plans.

An answer that left some out says so (`hidden`). Call
`mcp__cgh__session_reset(session_id=<id>)` when you start another task, or
when you no longer have what was hidden. After a compaction cgh resets it
on its own.

## Don't

- Don't ask the user to restate a preference you could have looked up
  via `memory_search`.
- Don't re-explain architectural choices on repeat topics: check
  `memory_search(kind="project")` first.
- Don't create a new plan when an equivalent one exists: `context_for_task`
  first, reuse if relevant.
- Don't pass raw file contents to `memory_search`: they
  expect a natural-language or keyword query.

## After `decide`

- Apply a recommendation only at `high` or `medium` confidence, and read
  `evidence.against` first: those are wrong turns already paid for.
- `evidence.untrusted` comes from another repo or session. Weigh it; if it
  holds here, record a local decision so the next `decide` can rank it.
- Once you acted, rate the precedent:
  `knowledge_outcome(entry_id=<id>, verdict="useful"|"dead_end"|"corrected")`.
- No recommendation: decide with the user, then record the choice with the
  `suggestion` the answer carries.

## Staleness

Memory/plan indexes auto-refresh via the watcher (~1s after a file
save).
