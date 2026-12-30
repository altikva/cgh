## codegraph, use MCP tools before Read/Grep

This project is indexed by **codegraph**, a local code graph +
Claude Code memory + plans + persistent knowledge, all exposed via
MCP. Always prefer codegraph tools over reading files directly.

**Token cost mental model**: MCP tool execution is server-side and
costs ZERO model tokens. The only tokens you spend are on the JSON
response, which is capped, truncated, and structured. Read/Grep,
in contrast, pull the full file into the transcript. Rule of thumb:
when in doubt, call a codegraph tool; it's almost always cheaper
than reading.

**Workflow matrix, when to call what**

- **Task kickoff / new feature** (*"how does X work"*, *"where to add Y"*):
  1. `mcp__codegraph__context_for_task(task, session_id=<id>)`
, merges graph + memory + plans + knowledge in one call
  2. `mcp__codegraph__architecture_overview()` or `domain_map(keyword)`
  3. `mcp__codegraph__endpoints(path_pattern)` for API questions
- **Symbol lookup** (*"where is X defined"*, *"what calls Y"*):
  1. `symbol_lookup` / `find_callers` / `find_callees`
  2. `search_symbols` for fuzzy, `fts_search` for docstrings
- **Text/regex pattern search** (*"find every occurrence of X"*):
  1. `pattern_search(pattern, glob?, max_results?)`, INSTEAD of Grep.
     Returns structured {file, line, text}. Then Read only those lines.
  2. The same holds in the shell: `git grep`, `grep -r`, `rg`, `find -name`
     and `sed -n` / `cat` on a source file are Grep and Read by another
     route. Locate with cgh first; keep shell search for logs and files
     cgh does not index.
- **Known-preference territory** (commit style, naming, workflow):
  1. `memory_search(query, kind="feedback")` BEFORE asking the user
- **User hints at a past plan** (*"the refactor we planned"*):
  1. `plan_search(query)`
- **Problem that might have been solved before**:
  1. `knowledge_search(query)`, persisted learnings across sessions
  2. `knowledge_terms()` for the glossary of captured topics
- **You learn something worth remembering** (pattern / decision /
  gotcha / style / glossary term):
  1. `knowledge_record(title, body, kind, tags, file_refs?)`
- **Tooling or the environment fails (NOT your code)**: a wedged process, a
  held lock, `SERVICE_DISABLED`, a CI job stuck `queued`, a stale token while
  another credential works, a flag that misbehaves. This is a *papercut*, and
  handling it is not optional:
  1. FIRST, before investigating: `knowledge_search("papercut <symptom>")`.
     Someone may have already paid for the fix.
  2. AFTER you lose time and find the fix: `knowledge_record(title="Papercut:
     <symptom>", body="Symptom ... Fix ...", kind="gotcha", tags="papercut,
     <tool>")`, so the next session does not re-pay it. `cgh papercut add` is
     the no-MCP backup; `cgh papercut` lets the human read the list.
- **About to inspect a file cgh can't parse** (pdf, image, office doc) and
  **after** you do: it is opaque, so treat it as a cache.
  1. BEFORE reading: the Read hook surfaces any saved summary automatically;
     outside Claude Code, `cgh artifact recall <path>` first. Use a fresh
     summary instead of re-reading.
  2. AFTER reading: `knowledge_record(title="<file>", body="<what it holds>",
     kind="note", tags="artifact", file_refs=["<path>"])`, so the next session
     does not re-pay the read. `cgh artifact note` is the no-MCP backup;
     `cgh artifact recall`/`list` lets the human read them.
- **After `git pull` / `checkout` / `rebase`**:
  1. `scan_status` → `incremental_reindex` if stale
- **Including a sibling repo**: `add_directory(path)` (hot, no restart)

**Federation, multi-repo workspaces**

When this project declares `subrepos = […]` in `.codegraph/config.toml`
(check via `cgh federate list`), every read tool above transparently
fans out to each subrepo's read-only DB and aggregates results. You
don't call extra tools, same `symbol_lookup`, same `find_callers`,
same `pattern_search`. What changes is the response shape:

- **Every result has a `scope` field**: `"parent"` or `"<subrepo-name>"`.
  Use it to disambiguate when the same symbol exists in multiple repos
  (common for utility names like `init`, `Config`, `handler`), and to
  know which working tree to pass to `Read`, child symbols live under
  the child's path, not the parent's.
- **Cross-repo edges are NOT inferred**. `find_callers("foo")` in
  subrepo A won't list callers from subrepo B. `subgraph` import edges
  stop at repo boundaries. Treat each scope as an independent island.
  When tracing a call chain across repos, run the tool once per scope
  (the federation already does this, but interpret results accordingly).
- **`find_dead_code` is per-scope**. A symbol marked dead in scope X may
  actually be called from scope Y. The response has an explicit `note`
  field reminding you. Never delete based on a single-scope dead verdict
  in a federated workspace.
- **Partial results**: if a child DB is locked (its own owner is
  reindexing) or schema-mismatched, the response has `partial: true` and
  `warnings: [{scope, error}]`. Results are useful but incomplete for
  that scope. Re-query in a moment if you need full coverage.
- **NOT federated**: `knowledge_*`, `memory_*`, `plan_*`. Each project
  keeps its own. `knowledge_search` from the parent only sees the
  parent's stored entries, to learn from a child's knowledge, you'd
  need to switch context to that child or import explicitly.
- **Setup**: `cgh federate add <path>`, `cgh federate list`,
  `cgh federate verify`. Init auto-detects nested `.codegraph/` dirs and
  offers federation when run from a workspace folder.

**Context lifecycle, persist before compaction, reload after**

Your context window is finite. codegraph knowledge survives across
sessions and compactions, but only if you write it before the window
shrinks and reload it after.

- **When context usage exceeds ~80%** (you feel the window tightening,
  or the system warns about approaching limits):
  1. Proactively call `knowledge_record(title, body, kind, tags)` for
     every non-trivial insight, decision, or pattern learned this session
     that is NOT already captured. Better to over-record than to lose.
  2. Call `compact_session(session_id, title, digest, tags)` to persist
     a structured summary of the full session into knowledge.
  3. These survive compaction, raw conversation context does not.

- **When you cannot see your context usage** (IBM Bob compacts a task
  around 190k tokens and caps it at 270k, with no warning to you): do
  not wait for a signal. Call `checkpoint(session_id, digest)` after each
  finished step and before any long sub-task, with what is done, the
  decisions and what is still open. The session id is the one the
  SessionStart header gave you. A cgh nudge or a blocked tool call
  asking for a checkpoint means do it now, then go on.

- **Before a `/clear`, or when the user wants to wrap up**: run the
  `cgh-checkpoint` skill (`/cgh-checkpoint` in Claude Code). It writes the
  goal, what is done, the decisions, what is open and the next step. The
  lifecycle hooks only record what changed, not why.

- **Immediately after context compaction / session resume**:
  1. `knowledge_list(limit=20)`, reload recent learnings
  2. `knowledge_search(query)`, targeted reload for the current task
  3. `memory_search(query)`, reload user preferences and feedback
  4. `plan_search(query)`, reload any active plan
  5. This is CRITICAL: without this step you restart from zero. With it,
     you resume with full cross-session continuity.

- **Session start** (new conversation on this project):
  1. Same reload sequence: `knowledge_list` + `memory_search("feedback")`
  2. `knowledge_terms()` to see the glossary of what's been captured

Only use `Read` on the exact line ranges returned by a codegraph tool.
Never `ls`/`find`/`tree` for structure, `architecture_overview` has it.
Never `git grep` / `grep -r` / `rg` / `sed -n` to find what to edit:
`symbol_lookup` and `pattern_search` return the file:line directly.
Never re-derive a fact that could be looked up via `memory_search` or
`knowledge_search`.
