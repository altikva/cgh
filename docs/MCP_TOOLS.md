# MCP Tools

When running as an MCP server (`cgh serve`), cgh exposes 68 tools, plus whatever installed plugins register.

In a federated project (`subrepos` in `config.toml`), the tools that fan out tag each row with its `scope` and add a `scopes` map to the response: for each scope, the `head` commit and `branch` checked out, the `indexed_commit` graph answers come from, and `index_at_head`. An answer can then cite the exact commit it was read at.

Every answer an agent gets stays under a size ceiling: about 10 KB, 4 KB for `context_for_task`, 2.5 KB for `pattern_search`, 2 KB for `file_summary`. A longer answer drops whole list items from its tail, so the JSON stays valid, and carries `truncated: true`, `dropped` and a `hint` on how to narrow the call. A tool given `max_tokens` or `budget_kb` keeps that budget instead, and calls from the `cgh` CLI and the hooks get the whole answer.

`pattern_search`, `find_callers`, `search_symbols` and `symbol_lookup` take `format="json"` (the default) or `format="text"`. Text is a grep-like layout that weighs fewer tokens than the same compact JSON (measured on cgh's own index: 6% for `pattern_search`, 34% for `symbol_lookup`, 42% for `search_symbols`, 53% for `find_callers`): one header line of `key=value` metadata (`confidence`, `total`, `truncated`, `root`, `top_dirs`, `hint`, `next`...), then the rows under their file path, and one `[scope]` section per scope in a federated answer:

```
pattern=wire_bytes backend=git-grep total=3 confidence=high root=/work/cgh
cgh/server/_budget.py
  113: def wire_bytes(text: str) -> int:
tests/test_server/test_wire_caps.py
  12: from cgh.server._budget import wire_bytes
  40: assert wire_bytes(out) <= cap
```

`find_callers` and `search_symbols` rows read `  line name...` under their path (`  102 register resolved`, `  108 function answer_bytes`); `symbol_lookup` writes one line per definition, `path:start-end kind name`, with the doc on the next indented line. Other fields follow as `key=value`. A value is bare when it is a plain word or path and compact JSON otherwise; a hit text holding a newline, a tab or a leading quote is JSON-quoted. Null and empty values are left out. A cut `pattern_search` answer ends with a `[cut]` section counting the hits left out per file. Text answers hold the same size ceiling, measured on the text. Without `format`, the `[mcp] answer_format` setting decides (see [CONFIGURATION.md](CONFIGURATION.md)); the `cgh` CLI and the hooks always get JSON.

### What the answers carry

Agents load the tool descriptions in every session, so those stay short. The
detail is here.

- **`confidence`** is `high`, `medium` or `low`. A low or empty answer says
  `why` and gives `next`, a call to try. `symbol_lookup` adds `candidates`
  (close names) on a near miss.
- **A sentence instead of a name or a pattern** ("where are webhooks retried")
  is understood by `pattern_search`, `symbol_lookup` and `search_symbols`: the
  identifiers it names are searched, and its words with their French and
  English synonyms go through the full-text index. `interpreted_as` and
  `expanded` say what was searched. `pattern_search` then adds `symbols`,
  `docs` and `symbols_more`, the count of symbols cut to fit.
- **`text_matches`** (`symbol_lookup`, `fts_search`) is a bounded grep for an
  identifier the graph does not define: a comment, a string, a config value, or
  a file cgh does not parse.
- **Order.** Definitions come before Markdown sections and tests, then the most
  imported and the most recently changed files.
- **`pattern_search`** clips each line to about 160 characters around the match
  and respects `.gitignore`. Past its size, `shown` and `more` count what was
  left out per file and `top_dirs` gives globs to pass back. `capped: true`
  means `max_results` was reached and more hits may exist.
- **`search_symbols`** also takes the kinds `tf_module_arg`, `tf_provider`,
  `tf_moved`, `tf_import` and `tf_removed`. It echoes `kinds` and `name_only`.
- **`find_callers` and `find_callees` on a Terraform address** return the blocks
  that use it, and the blocks it references. When several functions share the
  name, each caller lists the matched files in `targets`.
- **`endpoints`** answers `{total, tests_excluded, by_framework}`. `full_paths`
  is empty and `full_path_partial` true when a prefix is not a string literal. A
  route declared for any method passes every `method` filter.
- **`scan_status`** also gives `indexed_at`, `current_sha`, `dirty` and up to
  200 `changed_files`.
- **`semantic_search`** scores are cosines, comparable across scopes. BM25
  scores from `fts_search` are not.
- **`knowledge_search`** matches words on their stem, without accents or case,
  with common synonyms. The first hit's body is clipped near 1.5 KB. When
  nothing matches, `suggestion` gives the kind and tags to record later.
- **`knowledge_record`** with `contradicts` retires the other entry when their
  tags overlap (`superseded`); an entry alike by its tags only is suggested,
  never retired. A rule line is echoed in `rules`, its mistakes in
  `rule_errors`.
- **`check_action`** gives the deciding `rule`, how the input was read
  (`actions`), and with `no_rule` the `related` standing instructions. Rules
  come from this repo's store only. It is a reminder for an agent acting in good
  faith, not a sandbox.

### Architecture Awareness (call these FIRST)

| Tool | Description |
|------|-------------|
| `architecture_overview(max_files_per_role?)` | Compact map of all files grouped by layer (presentation/application/domain/infra/test/doc) and role (handler/router/component/store/…) with 1-line summaries, plus a short `subsystems` list (the biggest communities): no Read needed |
| `domain_map(keyword, limit_per_role?)` | Every file whose path / role / module_doc mentions the keyword, grouped by role |
| `communities(resolution?, min_size?, max_communities?)` | Subsystems detected from the import and call graph (modularity clustering, deterministic), each named from its own files, with its size, central file, files, top symbols, cohesion and strongest links to other communities. Files linked to nearly everything are listed apart as shared utilities; test files are left out. Federated per scope, cached until the index changes |
| `architecture_report(max_items?, resolution?)` | One Markdown page built from the graph, no LLM: subsystems with names and sizes, shared utilities, pivot files (change-risk hotspots when the repo has commit history, each marked when no test imports it), bridges (the only link between two subsystems, files reaching many of them), unexpected links (layer inversions, calls with no import behind them), import cycles, and rule-made questions worth asking. Capped sections with file:line references, one section per federated scope |
| `endpoints(path_pattern?, method?, include_tests?)` | List HTTP endpoints (FastAPI, Flask, Nuxt, Express, Django urls, NestJS, Spring, Gin/Echo) with their handlers and, for FastAPI / Flask, full paths composed from router and include prefixes. A full path, a glob or a path with other parameter names finds a route; an unmatched path falls back to a flagged suffix match. Routes in test files are left out unless `include_tests`: works cross-repo when `extra_dirs` is configured |
| `packages(name?, include_external?, limit?)` | Packages declared by `package.json` (npm / pnpm / yarn workspaces) and `pyproject.toml` (uv workspaces, Poetry), each with its internal dependencies (packages declared in the same repo), external ones (name and spec, as a count unless `include_external` or `name`), the packages depending on it, and its workspace; internal dependency cycles; and the MCP servers declared in `.mcp.json`, `.cursor/mcp.json` and `.vscode/mcp.json` (transport, command or url, env and header key names, never their values). Federated per scope |

### Code Navigation

| Tool | Description |
|------|-------------|
| `symbol_lookup(name, role?, layer?)` | Find where a function, class, TF resource, or doc section is defined (each definition carries its `name`, the title for a doc section); optional `role` / `layer` filters. A function or class with rationale comments lists the first three in `rationale` |
| `find_callers(fn_name)` | Find all functions that call `fn_name`; each row says how its edge was obtained in `resolution` (see below) |
| `find_callees(fn_name, max_depth?)` | Functions `fn_name` calls, each with its `resolution`; `max_depth>1` walks the CALLS chain forward and returns the ordered trace in one call. A call to a Protocol or ABC method with a single implementation in the scope continues into it (a row marked `interface`, with `via`); with several, the row carries `implementations` and the walk stops. `Class.method` / `module.function` starts from that definition only |
| `imports_of(file_path)` | List modules imported by a file; each row's `kind` is empty for a plain import, `reexport` for a JS / TS `export ... from` and `dynamic` for `import('./x')` |
| `search_symbols(query, limit?, role?, layer?, kinds?, name_only?)` | Fuzzy search across all symbol types; optional `role` / `layer` filters, `kinds` (comma list, e.g. `function,class`) to limit the kinds, `name_only` to skip TF type and section body matches |
| `indexed_files(pattern?, limit?, path?)` | Indexed file paths containing `pattern` (`total` plus the first `limit`), or with `path` whether that one file is indexed. Sees files that define no symbol, unlike the FTS index |
| `pattern_search(pattern, glob?, max_results?, regex?, case_sensitive?, repo?, ref?)` | Regex or literal search returning hits grouped by file (`files: [{file, hits: [[line, text]]}]`, about 2.5 KB at most), instead of Grep. `ref` searches the tree at a branch, tag or commit straight from git; `repo` targets a sibling repo declared under `[cgh] siblings` (global or project config) or a subrepo this workspace federates |
| `file_at_ref(path, ref, repo?, start_line?, end_line?)` | A file's lines as they are at a branch, tag or commit, from git, without a checkout (this repo or a declared sibling; at most 400 lines per call) |
| `read_lines(path, start_line?, end_line?, symbol?)` | cgh's canonical bounded read of a working-tree file, server-side, instead of Read or `sed`/`head`/`tail` once you know the file and range: a 1-based inclusive line range (`end_line` 0 = to the end, capped at 400 lines), or a `symbol` (function/class/`Class.method`) read in place of a range, or neither for a small file whole, a larger one as its `outline`, or `head` for a language cgh does not parse. Returns `{path, total_lines, start_line, end_line, truncated, lines: [{line, text}]}` with `next_start_line` to resume; `path` must resolve inside the indexed repo (use `file_at_ref` for another branch or sibling) |
| `subgraph(file_path, depth?, max_tokens?)` | Find files related within N import hops (blast radius); `max_tokens` (about 4 characters per token of JSON) trims the farthest files first and reports `truncated` and `dropped` |
| `graph_stats()` | Node and edge counts per type |

**Call edge resolution.** The rows of `find_callers` and `find_callees`, the
impacted functions of `impact_of` and the `hops` of `path_between` over CALLS
carry a `resolution`, read from the call sites the caller recorded:

| Value | Meaning |
|-------|---------|
| `resolved` | The call's shape fixes the target: a call to a function of the same file, an import naming the target's file, `self.f()` on the caller's class or a base, a receiver whose class is known, or a hit of the opt-in precise resolver |
| `name` | Matched by the callee's name only (receiver of unknown type, no import binding it, a language without call shapes), one definition of that name |
| `ambiguous` | Matched by name, and the caller links to several definitions of it (the rows that list `targets`) |
| `interface` | Reached only through an interface method the target implements (the rows with `via`) |

Treat `name` and `ambiguous` as guesses. A caller with several edges to the
queried name keeps the most certain one.

### Code Intelligence

| Tool | Description |
|------|-------------|
| `file_summary(file_path)` | One-shot orientation for a file: role/layer/lang, its functions and classes with line ranges, what it imports, and who imports it |
| `impact_of(symbol_or_file, max_depth?, focus?, max_tokens?)` | Reverse blast radius: everything that transitively calls or imports the target, grouped by role/layer, with reaching endpoints; an impacted function carries the `resolution` of the edge that reached it. The single implementation of a Protocol or ABC method also counts the callers of that method. `max_tokens` trims the farthest nodes first (`truncated`, `dropped`). JS / TS dynamic imports count as imports, and a barrel re-exporting the target passes it on to its own importers in the same hop; each impacted file says `via` which link reached it (`import`, `reexport`, `dynamic`, `interface`, `terraform`) |
| `path_between(src, dst, edge?)` | Shortest path between two symbols/files over `CALLS` or `IMPORTS`; over CALLS, `hops` gives each step's `resolution`, and a Protocol or ABC method with a single implementation leads on to it |
| `import_cycles(limit?)` | Detect import cycles (strongly-connected components) in the file import graph |
| `shared_types(name?, min_confidence?, limit?)` | Types mirrored across federated repos, deduced at query time: a class, interface or object type alias defined under the same name in two scopes whose field names agree (a backend Pydantic model and the frontend TypeScript interface, snake_case and camelCase equal). Each pair is `{name, scopes, matched_fields, confidence, deduced: true, definitions, only_in}`; nothing is stored and children are only read. Python and TypeScript / JavaScript |
| `tests_for(symbol_or_file)` | Test files that exercise the target (inferred from imports/calls + role, not coverage) |
| `impact_report(changed_files)` | The `cgh impact --json` payload for a change set: changed symbols, importers by role/layer, endpoints, tests to run (parent scope only) |
| `pr_overlap(limit?)` | Open pull requests that collide, read through the GitHub CLI: pairs that change the same symbol (`strong`), where one PR's changed code calls what the other changes (`indirect`, one hop), or that edit the same files (`weak`). Returns `{error}` when `gh` is missing, not authenticated or the repo has no GitHub remote (parent scope only) |
| `untested(role?, layer?)` | Source files that no test file imports |
| `hotspots(limit?)` | Change-risk ranking: git churn x import centrality x recency |
| `who_knows(file_path)` | Top authors of a file by commit count and recency (from git history) |
| `rationale(target?, tag?, limit?)` | Rationale comments of a symbol (bare name or `Class.method`; a class includes its members), a file, or the whole index: comments opening with `WHY:`, `NOTE:`, `HACK:`, `SAFETY:`, `INVARIANT:`, `IMPORTANT:`, `WARNING:` or `DECISION:`, or citing an ADR (`ADR-0007`, `docs/adr/0007-x.md`). Each row gives `file`, `line`, `tag`, `text` and the `symbol` it documents (the definition right below, else the one around it, else the module), with `adr_file` when the ADR resolves to an indexed Markdown file. Python, JS / TS, Vue, Go, Rust, Java, C#, Ruby, Terraform, SQL. Same query as `cgh why` |

### Documentation

| Tool | Description |
|------|-------------|
| `search_docs(query, limit?)` | Search Markdown by heading title or body content |
| `doc_outline(file_path)` | Table of contents of a Markdown file |
| `doc_refs(symbol_name)` | Find all docs that reference a code symbol; `match` is `exact` when an inline code span names the symbol and nothing else, `heuristic` for a name picked out by its shape or a text mention |

### Full-Text & AI Context

| Tool | Description |
|------|-------------|
| `fts_search(query, limit?, kind?)` | BM25-ranked full-text search over names + docstrings |
| `semantic_search(query, limit?, mode?)` | Vector search over names + docstrings by meaning (cosine); `mode` lexical (default) or neural (opt-in `cgh[neural]`) |
| `context_for_task(task, max_nodes?)` | Build ranked context from graph + FTS for any task; the rationale comments of the served functions and classes come along (a few, short) in `rationale` and under each symbol |
| `find_dead_code(file_path?, include_private?)` | Find symbols with no incoming edges (potentially unused) |
| `fetch_and_index(url, ttl_hours?, force?)` | Fetch a URL, reduce to text, chunk and index it (gated network egress: http/https only, SSRF-guarded, refused unless `[cgh] allow_fetch = true`) |
| `search_fetched(query, limit?)` | Search the text of previously fetched pages, no further network |
| `purge_fetched(url?)` | Drop one URL's chunks, or all fetched content |

### Indexing

| Tool | Description |
|------|-------------|
| `scan_repo(verbose?)` | Full re-index of the entire repo |
| `index_changed_files(since?)` | Re-index only files changed since a git ref |
| `force_index(paths, confirmed?)` | Index files bypassing .gitignore (requires confirmation) |

### Visualization

| Tool | Description |
|------|-------------|
| `visualize_graph(scope, file_path?, symbol_name?, max_nodes?, format?)` | Generate Mermaid or Graphviz diagrams |

### Statistics

| Tool | Description |
|------|-------------|
| `call_stats()` | MCP tool usage statistics (calls, latency, errors) |
| `live_graph_stats()` | Polling-friendly snapshot: node and edge counts + FTS size + scan freshness + timestamp |

### Scan Freshness & Incremental Updates

| Tool | Description |
|------|-------------|
| `scan_status()` | Is the graph in sync with `git HEAD`? Returns `fresh`, `indexed_sha`, `behind_by`, `changed_files` |
| `incremental_reindex()` | Surgical reindex: compares per-file git blob SHAs and touches only what actually changed since the last scan |
| `add_directory(path)` | Hot-add an external directory (sibling repo) to the graph: persists to config, scans, extends the watcher. No restart needed. |

### Knowledge

| Tool | Description |
|------|-------------|
| `knowledge_record(title, body, kind?, tags?, file_refs?, session_id?, supersedes?, contradicts?, namespace?, ticket?, author?, origin_repo?, symptom?)` | Save a decision, gotcha, pattern, style rule, glossary term or note for later sessions. `namespace` picks the store (`repo` by default; a shared name routes the write to that fleet store, where `standing_instruction` and `glossary` are refused). `ticket`, `author` and `origin_repo` record where the learning came from (`author`/`origin_repo` fill in from git when blank); `symptom` stores an error signature so a look-alike error recalls the entry. `contradicts` an id auto-retires the old entry on tag overlap, and a strong supersede is auto-applied while a weak look-alike is only suggested. For a `standing_instruction` whose body carries `cgh-rule:` lines, the answer echoes the parsed `rules` and, for a line that does not parse, `rule_errors` |
| `knowledge_search(query, kind?, limit?, scope?, namespace?, symptom?)` | Search saved notes (not the code), ranked by relevance and by recorded outcomes. Reads this repo's store AND the subscribed shared stores (the fleet) by default; shared hits are tagged with their `namespace` and `scope` and marked `untrusted`. Can also add this repo's notes close in meaning, off by default (see [MEMORY.md](MEMORY.md#search-by-meaning)). `namespace` narrows to one store or local facet (`repo`, `ticket:<id>`). `symptom` recalls diagnoses for a look-alike error, false trails included. `scope="all"` is legacy: the shared stores are already read, so it only adds federated subrepos' knowledge |
| `knowledge_diagnose(symptom, namespace?, limit?)` | Paste an error or log line and recall the diagnoses already posted for a look-alike error across the fleet, split into `confirmed` (diagnoses that held or are unrated, fix in the body) and `dead_ends` (false trails already paid for, kept on purpose). Each hit carries `verdict`, `author`, `origin_repo`, `ticket`, `date` and an `already_paid` line; shared-store hits are `untrusted`. The line is normalised before matching, so a resembling error recalls it |
| `knowledge_promote(entry_id?, since?, tags?, to?, dry_run?)` | Promote matured learnings from this repo's store into a shared fleet store, so a decision taken here is visible from every subscribed repo without `scope="all"`. Select by `entry_id`/`since`/`tags` (empty = the durable kinds plus plain notes); `to` is the target namespace (defaults to `[cgh] knowledge_promote_default`, itself `org-platform`); `dry_run` reports without writing. Each promoted row keeps its origin and is idempotent on re-run; `standing_instruction` and `glossary` are never shared |
| `knowledge_list(kind?, tag?, session_id?, limit?, offset?, entry_id?, namespace?)` | Browse saved notes as briefs, 10 per page near 2.5 KB: useful entries first, corrected ones last, newest first inside each tier. `entry_id` (a string) reads one entry whole. By default lists this repo's notes AND the subscribed shared stores, each shared brief tagged with its `namespace` and `scope` and marked `untrusted`; `namespace` narrows to one store or local facet |
| `knowledge_outcome(verdict, entry_id?, query?, note?, file_refs?, corrected_by?, session_id?)` | Record whether relying on an entry, or on some files, worked: `useful`, `dead_end`, or `corrected` (the entry was wrong; `corrected_by` names the fix). Verdicts fade with a half-life (`[cgh] knowledge_half_life_days`, 30 by default) and give each entry and file a status: `preferred`, `useful`, `contested`, `dead_end`, `corrected` or `faded`. Search and list show it as an `outcome` summary, and `resume` carries the strongest recent dead ends under `known_dead_ends` |
| `decide(question, namespace?, limit?, session_id?)` | Before deciding, ask what was decided before. Answers with the best earlier decision on the subject, quoted as `recommendation` (never a generated answer, no model is called), a `confidence` (`high`, `medium`, `low`, `none`) with its `basis`, and the evidence in three lists: `supporting` (local precedents in rank order: a standing instruction first, then outcomes `preferred`, `useful`, unrated, `contested`), `against` (dead ends and corrected entries, never recommended, always shown) and `untrusted` (shared-store hits, never recommended). `contested` and `alternatives` report a rival precedent of equal standing. Below `medium` the recommendation is null and `suggestion` gives the `knowledge_record` call to make once the question is settled; otherwise `next` says how to rate the precedent after acting. Only decisions, standing instructions, patterns, gotchas and style rules are precedents. `namespace` works as in `knowledge_search`. Read-only: nothing is recorded, and `session_id` is accepted but has no effect |
| `knowledge_terms(min_count?)` | Every tag with its count: the glossary of captured topics |
| `knowledge_forget(entry_id)` | Delete one entry and its outcomes (this repo's store only; a namespaced shared-store id is refused) |

**`scope` is three different things here, so read it by position:**

- the **`scope` parameter** of `knowledge_search` selects federation reach. `scope="all"` fans the query out to federated subrepos read-only. It is legacy: the subscribed shared stores are read without it, so it is only for the subrepo case.
- the **`scope` field on a hit** names the store it came from, the shared namespace or the subrepo name, so a result says where it was read.
- the **`scope` stored on an entry** is its promotion flag, `repo` (promotable) or `branch` (an unmerged branch's note, not promoted). Read it as the entry's *promotion scope*; the physical column keeps the short name. The store an entry *belongs to* is its `namespace` (`repo`, `ticket:<id>`, or a shared name), a separate axis from this flag.

### Decisions

| Tool | Description |
|------|-------------|
| `check_action(action, session_id?)` | Check an action (a shell command or a short phrase such as "merge PR 12") against the `cgh-rule:` lines of this repo's standing instructions, before doing it. `verdict` is `allowed` (an `allow` rule matches; never a default), `refused`, `ask`, or `no_rule` when nothing rules or the input could not be read (`recognised` false). `rule` is the deciding rule with its `entry_id`, `title`, `line`, `reason` and `recorded`; `actions` shows how the input was read (`verb`, `fields`, `raw`, `verdict`, `rule_entry_id`); `others` lists the other matching rules; `ignored` the `allow` rules the calling session recorded itself, which do not count for it; `related` (with `no_rule` only) up to three standing instructions that mention the subject without ruling on it; `next` says what to do. Reads this repo's store only, never a shared store, calls no model and records nothing. Part of the core set. The rule syntax and the verbs are in [CLI_REFERENCE.md](CLI_REFERENCE.md), under `check` |

### Usage log

Every tool call is logged to `.cgh/call_log.db` with its `origin`: `agent` (an MCP client through `cgh serve`), `cli` (a `cgh` command asking the running owner), `hook` (the same from an agent or git hook) or `internal` (an in-process call). Rows logged before this column existed have no origin and show as `unknown`. `cgh stats`, `cgh logs` and `call_stats()` show the split, so hook traffic is not read as agent choices.

---

---

[Back to the README](../README.md)
