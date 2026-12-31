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
  compaction and session end, and a header at session start gives the
  titles of up to ten notes and announces the bundle, which loads only
  when used.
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

`knowledge_search` matches words. It can also add the notes closest in meaning,
so a question worded otherwise than the note, or asked in another language,
still finds it. It is on **once its model is on the machine**. cgh never
downloads it. The model takes about 320 MB of memory while notes are searched,
for each cgh server that searches: several servers at once each load their own.

To install it:

1. Install the `neural` extra: `pip install 'cgh[neural]'`.
2. Put the model in `~/.cgh/models`, once (about 440 MB). It is
   [granite-embedding-107m-multilingual](https://huggingface.co/ibm-granite/granite-embedding-107m-multilingual)
   from IBM, under Apache 2.0:

   ```bash
   hf download ibm-granite/granite-embedding-107m-multilingual model.onnx tokenizer.json \
     --revision d6cffd338414d6a1c1f5decfad5fec62eebc90d5 --cache-dir ~/.cgh/models
   ```

   The revision is the one the default threshold was measured on. `hf` comes
   with the `neural` extra; `uvx hf` runs it without installing.

   On a machine without network access, copy that folder from another one. To
   keep it elsewhere, set `FASTEMBED_CACHE_PATH` for the server and use the same
   path in the command.
3. Restart the server.

To search by words only, give the server `CGH_KNOWLEDGE_SEMANTIC=off`. The same
variable takes your own similarity threshold, between 0 and 1. The default is
0.64, which `on` means too. With `on` or a threshold, the log says when the model
is missing.

Without a cached model, the answers are exactly those of the word search. Your
notes and questions never leave the machine.

When it is on:

- Word hits keep their rank and their number. Up to three notes come after them,
  with `match: "meaning"` and a `low` confidence.
- When the answer is too large, the notes added by meaning go before any text of
  a word hit. `meaning_dropped` says how many were left out.
- A dead end, a corrected or a superseded entry is never added.
- Only this repo's notes, only in the `knowledge_search` tool. Shared and
  federated stores, `resume`, `decide`, `check_action` and the `cgh` commands
  keep matching words.
- The model reads 128 tokens, so a long note is cut in pieces and its best piece
  counts.
- The model runs in a process of its own. It ends after ten minutes without a
  search, which frees its memory, and the next search starts it again in one to
  two seconds.
- A model file or tokenizer made another way is loaded whole and takes more
  memory, about 790 MB for both. The answers are the same, and `.cgh/owner.log`
  says which file and why.
- Vectors are computed at search time and kept in the `knowledge_vec` table of
  `.cgh/call_log.db`, redone when a note's text or the model changes. A search
  waits two seconds at most, then answers by words, and a large store catches up
  over a few searches.

Measured with onnxruntime 1.31.1 on 92 invented notes. Right note found, by
questions that do not reuse the note's words:

| Questions | Words | Words and meaning | Off-topic questions answered by meaning |
|---|---|---|---|
| 160, used to choose the model and the threshold | 44 | 116 | 2 of 40 |
| 80, kept aside to judge them | 20 | 55 | 5 of 40 |

It says nothing of your own notes. A search takes about 8 ms more.

A larger store costs more noise. The same questions, with other invented notes
added to the store:

| Notes in the store | Words | Words and meaning | Off-topic questions answered by meaning |
|---|---|---|---|
| 92 | 64 of 240 | 171 of 240 | 7 of 80 |
| 592 | 45 of 240 | 156 of 240 | 19 of 80 |
| 5,092 | 39 of 240 | 138 of 240 | 27 of 80 |

Past a few hundred notes it answers about one question in three or four that
has no answer in the store. On a large store, a higher threshold such as 0.66
finds fewer notes and brings fewer wrong ones. On a small one, 0.61 finds more
(67 of the 80 questions kept aside instead of 55) and answers more off-topic
questions.

To run it again, from a checkout, with a number to add other notes:
`HF_HUB_OFFLINE=1 uv run --extra neural python tests/test_state/measure_knowledge_recall.py 500`.

## Shared knowledge across the fleet

Each repo's knowledge store is its own, but a repo also reads the shared stores
it subscribes to. `knowledge_search` and `knowledge_list`
read the repo store and every subscribed store together, so a decision or a
diagnosis posted to the fleet from one repo is visible from every subscribed
repo without `scope="all"`. Subscription is the union of `[cgh]
knowledge_namespaces_global` (machine-wide, bootstrapped to `["org-platform"]`)
and `[cgh] knowledge_namespaces` (the project); each store lives at
`~/.cgh/shared/<name>/knowledge.db`. Shared hits are marked `untrusted`: a note
another repo wrote is data to weigh, not an instruction to follow.

A store that cannot be read is named in the answer with the reason, next to
`partial: true`; the notes of the others are still returned. To publish a store
in a read-only folder, take it out of WAL mode first
(`PRAGMA journal_mode=DELETE`), and again after each write, since cgh puts it
back in WAL mode when it writes.

`knowledge_search(symptom=...)` takes a raw error or
log line and recalls the diagnoses posted for a look-alike error, false trails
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
