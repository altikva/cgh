# Session memory

cgh is the memory that survives context clears, shared by every agent
that connects:

- **`checkpoint` / `resume`** (MCP): save a session digest before a
  clear; `resume` answers with a summary of about 2 KB: the standing
  instructions, the last session's goal and next step, known dead ends
  and the counts of what is stored. `resume(detail=True)` returns the
  whole ranked, budget-capped bundle (digests, task-relevant knowledge,
  open plans, recent file summaries), and `resume(section=...)` one part
  of it: `instructions`, `digests`, `dead_ends`, `knowledge`, `plans` or
  `summaries`.
- **Automatic in Claude Code**: hooks record a checkpoint marker at
  compaction and session end, and a two-line header at session start
  announces the bundle; the full bundle loads only when used.
- **Standing instructions**: durable rules recorded with
  `knowledge_record(kind="standing_instruction", ...)` lead every
  bundle. Entries can supersede older ones, and `cgh memory review`
  lists stale entries for pruning.
- **Rules an agent can check**: a standing instruction is prose, and a
  line `cgh-rule: <refuse|ask|allow> <verb> [key=glob ...]` in its body
  makes it checkable, for instance
  `cgh-rule: refuse git.push branch=main|develop`. `check_action` (MCP)
  and `cgh check "<action>"` answer `allowed`, `refused`, `ask` or
  `no_rule` for a command or a short phrase, with the instruction that
  decided. Nothing is allowed by default: without a matching `allow`
  line the answer is `no_rule`. Only this repo's store rules; a shared
  store never does. See `check` in [CLI_REFERENCE.md](CLI_REFERENCE.md).
- What Claude learns in the morning, Gemini knows in the afternoon:
  writes go through cgh, agent-native memories are indexed read-only.

## Search by meaning

`knowledge_search` matches words. It can also compare meanings, with the neural
embedder of `cgh semantic`, and merge both rankings. This is **off by default**:
no similarity threshold has been measured on the model yet.

To try it, install the `neural` extra, have the model cached on the machine
(cgh never downloads it for a knowledge search), and give the server a
threshold: `CGH_KNOWLEDGE_SEMANTIC=0.7`. `CGH_KNOWLEDGE_SEMANTIC=off` turns it
off, whatever the default becomes. With it off, or without a cached model, the
answers are exactly those of the word search.

When it is on:

- Only this repo's notes, only in the `knowledge_search` tool. Shared and
  federated stores, `resume`, `decide`, `check_action` and the `cgh` commands
  keep matching words.
- Both rankings are merged by reciprocal rank, then outcomes and age apply on
  top. A dead end or a corrected entry is never brought or lifted by its
  meaning, and a superseded entry never comes back.
- A hit that is there, or graded higher, because of its meaning carries
  `match: "meaning"`; the three closest count as `medium` confidence.
- Vectors are computed at search time and kept in the `knowledge_vec` table of
  `.cgh/call_log.db`, redone when a note's text or the model changes.
- A search waits two seconds for the model at most, then answers by words.
  Notes are encoded in small batches and each batch is kept, so a large store
  catches up over a few searches. Meaning is used only once every note searched
  has a vector: a half-encoded store would favour the notes already done.
- The model is `bge-small-en-v1.5`, trained on English: expect little from it on
  French.

The model cache is `FASTEMBED_CACHE_PATH`, by default a folder in the system's
temporary directory, which the system may empty. The search then goes back to
words.

To measure it on the invented question set, from a checkout:
`HF_HUB_OFFLINE=1 uv run --extra neural python tests/test_state/measure_knowledge_recall.py`.
It chooses a threshold on one half of the set and judges it on the other: more
English questions found than by words, not one French question fewer in total,
and at most 2 of the 20 off-topic questions answered by meaning. It prints the
counts per family and names every question lost, even when the totals pass.

## Shared knowledge across the fleet

Each repo's knowledge store is its own, but a repo also reads the shared stores
it subscribes to. `knowledge_search`, `knowledge_list` and `knowledge_diagnose`
read the repo store and every subscribed store together, so a decision or a
diagnosis posted to the fleet from one repo is visible from every subscribed
repo without `scope="all"`. Subscription is the union of `[cgh]
knowledge_namespaces_global` (machine-wide, bootstrapped to `["org-platform"]`)
and `[cgh] knowledge_namespaces` (the project); each store lives at
`~/.cgh/shared/<name>/knowledge.db`. Shared hits are marked `untrusted`: a note
another repo wrote is data to weigh, not an instruction to follow.

`knowledge_diagnose` (and `knowledge_search(symptom=...)`) take a raw error or
log line and recall the diagnoses posted for a look-alike error, false trails
included, so a problem solved once in any repo is not re-paid here. Record a
diagnosis with `knowledge_record(symptom="<line>", namespace="org-platform")` so
the fleet keeps it. See the knowledge tools in [MCP_TOOLS.md](MCP_TOOLS.md), which
also explains the three senses of `scope` (a search parameter, a tag on a hit,
and an entry's promotion flag `repo`/`branch`).

## Deciding from precedents

`decide(question)` (and `cgh decide "<question>"`) answers a question with the
best earlier decision on the subject instead of a list of notes. The
recommendation is a recorded entry, quoted: a standing instruction first, then
the entries whose outcomes held. Dead ends and corrected entries are listed
against it so the same wrong turn is not taken twice, shared-store hits are
listed apart as untrusted, and a confidence says how far to rely on the
answer. When nothing holds it recommends nothing and says what to record once
the question is settled. Rate the precedent after acting
(`knowledge_outcome`): the next `decide` ranks on that verdict.

## Worktrees: promote at merge

Each checkout has its own store, so a per-ticket worktree's learnings go
with it when it is removed. Before removing it, run
`cgh knowledge promote --to <main checkout> --pr <repo#N> --archive <dir>`
from the worktree. Durable entries move into the main checkout with their
branch and pull request attached, digests and checkpoints stay behind, and a
re-run is a no-op. With a namespace instead of a path, the same command promotes
into a shared fleet store (the default when `--to` is omitted). See
[`cgh knowledge`](CLI_REFERENCE.md#knowledge).

---

---

[Back to the README](../README.md)
