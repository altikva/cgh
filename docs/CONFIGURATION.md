# Configuration

cgh uses a layered configuration system. Settings are resolved in order, with later sources overriding earlier ones.

---

## Resolution Order

1. **Hardcoded defaults** (built into cgh)
2. **Global config**: `~/.cgh/config.toml`
3. **Project config**: `.cgh/config.toml`
4. **Environment variables**
5. **CLI flags**

---

## config.toml

TOML format. Created automatically by `cgh init`. Both the global and project configs use the same schema.

### Full Reference

```toml
# .cgh/config.toml

[cgh]
# Directories to skip during indexing (in addition to .gitignore).
# These are matched by exact directory name.
ignore_dirs = [
    ".git", ".cgh", "node_modules", "__pycache__",
    ".venv", "venv", ".terraform", "dist", "build", ".next",
    ".tox", ".mypy_cache", ".pytest_cache", ".ruff_cache",
    "coverage", ".coverage", "htmlcov", ".eggs", "*.egg-info",
]

# File glob patterns to skip.
ignore_patterns = ["*.min.js", "*.bundle.js", "*.map", "*.pyc", "*.pyo", "*.so", "*.dylib",
                   "package-lock.json", "yarn.lock", "pnpm-lock.yaml"]

# Skip files larger than this (in KB). Prevents indexing generated files.
max_file_size_kb = 500

# Let `cgh fetch` reach the network (off by default).
# allow_fetch = false

# Additional directories to include in the graph (relative to project root).
# Useful for multi-repo setups. Add with: cgh add-dir add ../frontend
# extra_dirs = ["../shop-frontend", "../shop-infra"]

# Owner log rotation (.cgh/owner.log). Checked at owner spawn time:
# owners restart often (stop/start, --reindex, new sessions) so spawn-time
# rotation bounds disk use without an interceptor process.
# log_max_mb = 0       disables rotation entirely
# log_backup_count = 0 truncates instead of keeping backups
log_max_mb = 5
log_backup_count = 3

# Federated subrepos: sub-projects with their own .cgh/ index. The
# parent indexes only files OUTSIDE these paths and federates queries
# (read-only) to the children at runtime. Each subrepo can be a separate
# git repo with its own .gitignore; the parent doesn't try to walk into
# them. Add via: cgh federate add ../child-repo
# subrepos = ["./apps/api", "./apps/web", "../shared-lib"]

# When this repo's owner starts, also start the owner of every initialized
# subrepo whose owner is idle (watcher included, so child indexes stay
# fresh). Children started this way stop on their own shortly after the
# parent owner exits. Set to false to opt out.
# federate_auto_up = true

# Knowledge outcomes (the knowledge_outcome tool, `cgh knowledge outcome`)
# fade with age: a verdict this many days old weighs half as much as a
# fresh one when entries and files are scored for search, list and the
# resume bundle's known dead ends. Three half-lives on, a lone verdict no
# longer steers anything; a correction never fades. 0 turns decay off.
# knowledge_half_life_days = 30

# A knowledge note's own age can fade its search rank too, on top of its
# outcome factor: a note this many days old ranks half as high. 0 (the
# default) is off, so ranking is unchanged until set. standing_instruction
# and glossary notes, and notes rated useful or preferred, never decay.
# knowledge_recency_half_life_days = 0

# Shared knowledge stores this repo reads by default, without scope="all".
# Each resolves to ~/.cgh/shared/<name>/knowledge.db, created on first write to
# that namespace. A store named here that cannot be read, or is not there yet,
# is reported in the answer (`partial`, `warnings`). The effective set is the union
# of knowledge_namespaces_global (machine-wide, set in ~/.cgh/config.toml,
# bootstrapped to ["org-platform"]; set to [] there to unsubscribe the machine)
# and knowledge_namespaces (this project).
# knowledge_namespaces = ["org-platform", "team-notes"]

# Where knowledge_promote / `cgh knowledge promote` send a matured learning
# when no explicit target is given.
# knowledge_promote_default = "org-platform"


[parsers]
# Restrict which parsers are active. Omit to enable all available parsers.
# enabled = ["python", "typescript", "markdown"]

# Disable specific parsers (applied after enabled list).
# disabled = ["terraform"]


[terraform]
# Map a remote module source to a local checkout (opt-in, read-only).
# module_sources = { "git::https://github.com/example-org/terraform-modules" = "../terraform-modules" }


[mcp]
# Auto-start file watcher when the MCP server starts.
auto_watch = true

# Rebuild the index before accepting MCP connections.
reindex_on_start = true

# Default answer of pattern_search, find_callers, search_symbols and
# symbol_lookup for agents: "json" or "text" (grep-like, fewer tokens).
# answer_format = "json"

[tools]
# Which MCP tools tools/list shows: "all" (default) or "core".
# A hidden tool still answers a direct call, but Claude Code only calls
# the tools it was shown.
# expose = "all"
# extra = ["find_callees", "impact_report"]

[bob]
# IBM Bob session hooks: ask for a checkpoint after this many tool calls
# without one, and (opt-in, 0 = off) block a tool call past this many.
checkpoint_every = 40
checkpoint_gate = 0


[plugins]
# Narrow or bar installed plugins without uninstalling them.
# enabled = ["docs", "codegen"]
# disabled = ["bugreport"]

# Per-plugin settings live in [plugin.<name>] tables (singular). See each
# plugin's README for its keys; the template written by `cgh init` lists
# the first-party ones commented out.
# [plugin.pii]
# scan_on_index = false
```

### Section Details

#### `[plugin.<name>]` index-time scanning

| Key | Plugin | Default | Description |
|-----|--------|---------|-------------|
| `scan_on_index` | pii, vision | `false` | Register the plugin's scanner so it runs on every indexed file (vision also indexes images). Off, the plugin only answers its own commands (`cgh pii scan`, `cgh vision`). |
| `pii` | pii | `false` | Add the PII patterns (emails, phones, IBANs, cards) to the secret ones, for `cgh pii scan` and the index-time scanner. `cgh.sdk.scan_text` keeps them on unless this is set to `false`. |

#### Ignored keys

These keys still load without error but nothing reads them. A config
that carries one gets a single notice per process on stderr (never in
hook output) and in `cgh status` / `cgh doctor`. Delete the lines.

| Key | Since | Why |
|-----|-------|-----|
| `[cgh] mode = "secure"` | 0.15.0 | Secure mode was removed. `mode = "assist"` stays silent. |
| `[plugin.summarize] allow_pii`, `egress`, `claude_model`, `gemini_model` | 0.15.0 | cgh-summarize 0.3.0 dropped its cloud backends and egress gate, and cgh refuses older releases. |

#### `[cgh]`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `ignore_dirs` | `list[str]` | See defaults below | Directory names to skip |
| `ignore_patterns` | `list[str]` | See defaults below | Glob patterns for files to skip |
| `max_file_size_kb` | `int` | `500` | Max file size in KB |
| `extra_dirs` | `list[str]` | `[]` | Extra directories to index (relative paths). See [Files that leave the index](#files-that-leave-the-index) |
| `include_dirs` | `list[str]` | `[]` | Folders of the project to index even when git ignores them |
| `siblings` | `list[str]` | `[]` | Sibling git repos that `pattern_search(repo=, ref=)` and `file_at_ref` may read at any branch, straight from git (named by directory). Read-only, never fetched, nothing else reachable. Declarable in the global `~/.cgh/config.toml` (absolute or `~` paths) **or** a project's own `.cgh/config.toml` (relative paths allowed, resolved against the project root). The `subrepos` this workspace federates are readable the same way without being listed here. |
| `log_max_mb` | `int` | `5` | Rotate `owner.log` when it exceeds this size at owner spawn. `0` disables rotation. |
| `log_backup_count` | `int` | `3` | How many `owner.log.N` backups to keep. `0` truncates without keeping backups. |
| `subrepos` | `list[str]` | `[]` | Federated sub-projects with their own `.cgh/` index. Parent indexes only files outside these paths and federates read-only queries to them at runtime. Manage with `cgh federate add/remove/list/verify`. |
| `allow_fetch` | `bool` | `false` | Let `cgh fetch` reach the network. Private and loopback hosts stay refused, every fetch is logged. |
| `mode` | `str` | `"assist"` | Deprecated. `"secure"` was removed in 0.15.0: it is ignored, with a notice on stderr and in `cgh status` / `cgh doctor`. Delete the line. |
| `federate_auto_up` | `bool` | `true` | When the parent owner starts, also start each initialized subrepo's owner (with watcher) if it is idle. Those children live exactly as long as the parent owner. |
| `knowledge_half_life_days` | `float` | `30` | How fast a knowledge *outcome* verdict fades: a verdict this many days old weighs half as much when entries and files are scored. `0` turns the decay off. |
| `knowledge_recency_half_life_days` | `float` | `0` | How fast a knowledge *note* fades by its own age, on top of its outcome factor: a note this many days old ranks half as high. `0` (the default) is off. `standing_instruction` and `glossary` notes, and notes rated useful or preferred, never decay. |
| `knowledge_namespaces` | `list[str]` | `[]` | Shared knowledge stores this project reads by default (alongside `knowledge_namespaces_global`), each `~/.cgh/shared/<name>/knowledge.db`, created on first write. One that cannot be read, or is not there yet, is named in the answer. |
| `knowledge_namespaces_global` | `list[str]` | `["org-platform"]` | Machine-wide shared stores every repo reads, set in the global `~/.cgh/config.toml`. The effective set a repo reads is the union with `knowledge_namespaces`. Set to `[]` to unsubscribe the whole machine. |
| `knowledge_promote_default` | `str` | `"org-platform"` | The shared namespace `knowledge_promote` / `cgh knowledge promote` send a matured learning into when `--to` is omitted. |

**Default `ignore_dirs`:**

```
.git, .cgh, node_modules, __pycache__, .venv, venv,
.terraform, dist, build, .next, .tox, .mypy_cache,
.pytest_cache, .ruff_cache, coverage, .coverage, htmlcov,
.eggs, *.egg-info
```

**Default `ignore_patterns`:**

```
*.min.js, *.bundle.js, *.map, *.pyc, *.pyo, *.so, *.dylib,
package-lock.json, yarn.lock, pnpm-lock.yaml
```

**Shared knowledge namespaces.** A repo's knowledge store is private to that
repo, but it also reads the shared stores it subscribes to. The subscription is
the union of `knowledge_namespaces_global` (machine-wide) and
`knowledge_namespaces` (project), resolved to `~/.cgh/shared/<name>/knowledge.db`.
`knowledge_search` and `knowledge_list` read the repo
store and every subscribed store together, so a diagnosis posted to the fleet
from one repo surfaces in every subscribed repo without `scope="all"`. Shared
hits are tagged with their namespace and marked `untrusted`: a note another repo
wrote is data to weigh, not an instruction to follow. `knowledge_record(namespace=<name>)`
writes into a shared store; a `repo` or `ticket:<id>` namespace stays local.
`knowledge_promote` moves a matured learning into `knowledge_promote_default`.
Namespace names are held to a strict allowlist and must resolve under
`~/.cgh/shared`; a configured name that fails is dropped.

The word `scope` carries three unrelated meanings in the knowledge tools, told
apart by position:

- the **`scope` parameter** of `knowledge_search` sets federation reach.
  `scope="all"` fans the query out to federated subrepos read-only. It is legacy:
  the subscribed shared stores are read without it.
- the **`scope` field on a hit** names the store the hit came from (a shared
  namespace, or a subrepo name under `scope="all"`).
- the **`scope` stored on an entry** is its promotion flag, `repo` (promotable)
  or `branch` (an unmerged branch's note, not promoted). Read it as the entry's
  *promotion scope*; the column keeps the short name. It is a separate axis from
  the `namespace` an entry belongs to.

#### `[parsers]`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | `list[str]` or omitted | all available | Whitelist of parser language names |
| `disabled` | `list[str]` | `[]` | Blacklist of parser language names |

Parser language names correspond to the `lang` attribute on each parser class: `python`, `typescript`, `terraform`, `markdown`, `vue`.

If `enabled` is set, only those parsers are active. `disabled` is then applied on top to further exclude.

#### `[terraform]`

`module_sources` maps a remote Terraform module source (git URL, registry
address) to a local directory, so a `module` block with that source links
to the module's variables and outputs like a local `./` source does: its
arguments to the module's `var.<name>`, `module.m.out` to the module's
output. Without it a remote module is opaque.

```toml
[terraform]
module_sources = { "git::https://github.com/example-org/terraform-modules" = "../terraform-modules" }
```

- The key is matched as a prefix of the source's package, the part before
  its `//subdir`, on a path boundary: `git::` and a trailing `.git` are
  ignored on both sides, and the longest matching key wins. So the key
  above maps
  `git::https://github.com/example-org/terraform-modules.git//modules/kms?ref=v0.1.0`
  to `../terraform-modules/modules/kms`. A registry address works the same way
  (`"acme/kms/google" = "../modules/kms"`).
- The `//subdir` is joined to the mapped directory.
- When the mapped directory is not indexed by this graph and sits in a git
  checkout, the `?ref=` is honoured: the module's `.tf` files are read from
  git at that tag, branch (local, or `origin/<branch>`) or commit, with
  `git ls-tree` and `git cat-file`. Nothing is checked out, no worktree is
  made and nothing is fetched, so the ref must already be in the checkout
  (`git fetch --tags` there yourself). Each ref gets its own copy, shown as
  `<dir>@<ref>` (`../terraform-modules/modules/kms@v0.1.0/main.tf`), so modules
  pinned at different refs link to their own variables and outputs. A ref
  the checkout lacks falls back to the working tree, with a warning in the
  index log and a notice in `cgh status` and `cgh doctor` naming the ref and
  the module. Without a ref, or when the directory is no git checkout or is
  indexed here, the working tree is read as is.
- Paths are relative to the project root, or absolute.
- When the mapped directory is indexed by this graph (inside the repo or an
  `extra_dirs` entry) the links are ordinary edges. Otherwise (outside every
  index, or inside a federated subrepo) cgh reads that directory's blocks
  into this graph when a calling file is indexed: resources, data sources,
  locals, variables and outputs (variables and outputs only inside a
  federated subrepo), read-only, nothing written there, nothing fetched
  over the network. `cgh lookup google_x.y` finds a resource of the module,
  and `module.kms.google_x.y` the one inside the module `kms` calls.
- A change to the mapping, or a pinned ref that now resolves to another
  commit (a moved branch, a tag fetched since), is noticed by the next
  `cgh index`, incremental reindex or owner start, which parses the
  Terraform files again. `cgh status` (human and `--json`, key
  `module_sources`) and `cgh doctor` list each mapping of the current
  config with its path and the refs found and missing; a mapping edited
  since the last index is marked `pending reindex` (`pending` and
  `indexed_path` in `--json`).

#### `[mcp]`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `auto_watch` | `bool` | `true` | Start file watcher alongside MCP server |
| `reindex_on_start` | `bool` | `true` | Rebuild index when `cgh serve` starts |
| `answer_format` | `str` | `"json"` | Default answer format of `pattern_search`, `find_callers`, `search_symbols` and `symbol_lookup` for agents. `"text"` answers a grep-like layout that weighs 6 to 53% fewer tokens (see [MCP_TOOLS.md](MCP_TOOLS.md)). A call's own `format` argument wins, `CGH_ANSWER_FORMAT=json` or `text` overrides the file, an unknown value keeps JSON. The `cgh` CLI and the hooks always get JSON. Read on every call, so a running owner takes a change at the next one |

#### `[tools]`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `expose` | `str` | `"auto"` | `"auto"` lists every agent tool to Claude Code, which loads the core set and finds the rest through tool search, and only the core set to any other client. `"all"` lists every MCP tool in `tools/list`. `"core"` lists the core set, the names in `extra`, and every plugin tool. |
| `extra` | `list[str]` | `[]` | Tool names added to the listed set, under `"auto"` and `"core"`. |

Ten tools only serve `cgh` commands and `"auto"` leaves them out:
`architecture_report`, `communities`, `impact_report`, `indexed_files`,
`live_graph_stats`, `packages`, `pr_overlap`, `rationale`, `shared_types` and
`visualize_graph`. Name one in `extra` to show it to agents again.

`"auto"` knows Claude Code by the name it gives when it connects, exactly
`claude-code` in any case. Every other name, or none, gets the core set. If your
client has a tool search of its own, set `expose = "all"` to show it every tool.

What each client sends, seen on 2026-12-30:

| Client | Version | Name |
|---|---|---|
| Claude Code, command line | 2.1.358 | `claude-code` |
| Claude Agent SDK for Python | 0.2.205 | `claude-code` |
| Claude Code started as its VS Code extension starts it | 2.1.358 | `claude-code` |

The last one was the command line with the extension's
`CLAUDE_CODE_ENTRYPOINT=claude-vscode`, not the extension in an editor.

Claude Code refuses a tool missing from its list without asking the server. A
hidden tool therefore stays callable for scripts and `cgh` commands, but not for
Claude Code: name it in `extra` first.

Some MCP clients load the schema of every listed tool into the model's
context, and so does Claude Code when its tool search is off. `expose = "core"`
keeps that list short:

```toml
[tools]
expose = "core"
extra = ["find_callees", "impact_report"]
```

The core set is `pattern_search`, `symbol_lookup`, `search_symbols`,
`semantic_search`, `fts_search`, `file_summary`, `find_callers`,
`find_callees`, `endpoints`, `domain_map`, `search_docs`, `doc_outline`,
`context_for_task`, `knowledge_record`, `knowledge_search`, `knowledge_list`,
`check_action`, `checkpoint`, `resume`, `scan_status`,
`file_at_ref`, `read_lines` and `tests_for`.

- Only `tools/list` is narrowed. A hidden tool still answers `tools/call`
  by name, so hooks (which call `incremental_reindex` and others over
  HTTP), `cgh` commands and scripts keep working. An agent, though, can
  only call what it sees listed: hide a tool and the agent stops using it.
- Tools registered by plugins are always listed, whatever the setting.
- The setting fails open. An unknown `expose` value lists every tool, with
  a warning and a notice in `cgh status` / `cgh doctor`. Unknown names in
  `extra` are ignored and logged in `owner.log`.
- The owner reads the setting on every `tools/list`, so an edit applies
  the next time the client lists tools (for most clients, a restart of the
  MCP connection). Like other keys, a `[tools]` table in the global
  `~/.cgh/config.toml` applies to every repo unless the project
  config sets its own.
- `cgh status` shows the result on its `Tools` line, for example
  `all (64 listed)` or `core (15 + 2 extra + 2 plugin)`, counted by the
  running owner (`tools` in `--json`).

#### `[bob]`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `checkpoint_every` | `int` | `40` | Tool calls without a cgh checkpoint before Bob's next prompt carries a reminder |
| `checkpoint_gate` | `int` | `0` | When above 0, block one tool call past this many calls without a checkpoint, until the model saves. Re-run `cgh setup bob` after changing it |

#### `[hooks]`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `answers` | `bool` | `false` | The Grep, Read and Bash prechecks run the lookup themselves (definitions and callers of a searched name, the outline of a fully read indexed file) instead of pointing at a cgh tool. A full Read of a text file over 32 KB, or over 12 KB for a source file cgh can outline, is denied with the file's plan (its symbols, sections or heading-like lines with their line numbers); repeating the same Read lets it through. `CGH_HOOK_ANSWERS=1` or `0` overrides it. Read on every hook call, so sessions already running take a change at their next search |
| `bash_advice` | `bool` | `true` | The Bash precheck adds a one-line narrower form for a command known to print a lot (`pytest` without `-q`, `git log` without `-n`, `npm install` without `--silent`, `find` or `ls -R` over the whole tree, `cat` of a large file, `docker`/`kubectl logs` without `--tail`). Silent when the command is already piped, redirected or limited. `CGH_HOOK_BASH_ADVICE=1` or `0` overrides it |
| `read_advice` | `bool` | `true` | Before a full Read (no `offset`/`limit`) of a file of 12 KB or more, the Read precheck adds a one-line hint under 300 bytes. For a file cgh does not index (JSON, a lock file, a log, generated code) it gives the size and line count: read a range, Grep for a pattern, or `head` it. For an indexed file it lists the main symbols with their line ranges (`parse 12-80, Index 82-240, +3 more`), unless answer mode already printed the outline. Silent for ranged reads and smaller files. `CGH_HOOK_READ_ADVICE=1` or `0` overrides it |
| `grep_advice` | `bool` | `true` | Before a Grep in `output_mode: "content"` with no `head_limit` (or `head_limit: 0`), the Grep precheck adds a one-line hint under 300 bytes: set `head_limit`, narrow `glob`/`type`, use `files_with_matches` or `count`, or size it first with `pattern_search(count_only=True)`. Silent when a `glob`, `type` or subdirectory `path` narrows a specific pattern, when `path` is one file, and in the other output modes. A pattern that matches broadly (no literal of 4 characters, 3 or more alternatives, a word like `import` or `return`) gets the hint even with a glob. In answer mode the hint goes after the answer, in the same message. Only inside a cgh repo. `CGH_HOOK_GREP_ADVICE=1` or `0` overrides it |
| `compact_hint` | `bool` | `true` | A UserPromptSubmit hook says once, at 0.5, 1.5 and 3 MB of session transcript since the last compaction, that the session is large and suggests `/compact`, or a cgh checkpoint then `/clear`. `CGH_HOOK_COMPACT_HINT=1` or `0` overrides it |
| `agent_rule` | `bool` | `true` | The Agent precheck adds one line as context to every sub-agent call (`additionalContext`, the call itself is left unchanged): locate code with the cgh MCP tools (`symbol_lookup`, `pattern_search`, `find_callers`) before Read or Grep, then Read only the returned ranges. It names the `mcp__cgh__` or `mcp__codegraph__` prefix when `.mcp.json` declares the server. The code locations for the brief stay behind `CGH_AGENT_LOCATIONS=1`. `CGH_HOOK_AGENT_RULE=1` or `0` overrides it |
| `check_action` | `string` | `"advise"` (provisional) | Before a Bash command runs, the Claude Code hook checks it against the rule lines (`cgh-rule`) of this repo's standing instructions, as `cgh check` does. `"enforce"`: a `refused` verdict denies the command and an `ask` verdict has Claude Code prompt the user, both with the rule line, its instruction and its reason. `"advise"`: the same text goes to the model as a note and nothing is blocked. `"off"`: no check. `allowed` and `no_rule` never produce anything. A failure (no store, a locked or corrupt one, a slow `git`, an error, more than 200 ms) lets the command run and says so on the hook's stderr; so does any other value, which turns the check off. `CGH_HOOK_CHECK_ACTION` overrides it. See "Before a Bash command runs" in INTEGRATIONS.md |

**On-demand indexing.** Before the Read precheck answers (in answer mode, or for a file of 12 KB or more), a repo file the index lacks or holds in an older version is indexed by the live owner, then answered from the graph; with no owner it is parsed in memory and nothing is written. A file outside the repo, or under a cgh root that is the home directory or not a git checkout, is only parsed in memory, a gitignored one is left alone, and plain text, logs and binary documents are skipped. A Grep in one such file has the owner index it. The MCP tools that take a file (`file_summary`, `imports_of`, `subgraph`, `doc_outline`) index it the same way, and `symbol_lookup`, `find_callers` and `find_callees` index the changed working-tree files once on a miss, then retry; their answer carries `indexed_now`. The step gives up after 300 ms; `CGH_ON_DEMAND_BUDGET_MS` sets the budget, and `0` turns it off.

---

## Global Config

Located at `~/.cgh/config.toml`. Applied to all projects before the project-level config.

Useful for setting personal preferences that apply everywhere:

```toml
# ~/.cgh/config.toml

[cgh]
max_file_size_kb = 1000

[parsers]
disabled = ["terraform"]
```

---

## Federated subrepos

When you have a parent project that contains (or sits next to) several
sub-projects each with their own `git` repository and their own
`.cgh/` index, the parent should NOT try to re-index everything.
Each sub-repo's `.gitignore` and parsers are self-contained, and re-indexing
from the parent would either miss files (its `git ls-files` doesn't see the
children's tracked files) or duplicate work.

The federation model: the parent acts as a **passe-plat**. It indexes only
files that don't fall under any declared subrepo, and at runtime each MCP
read tool fans out to the children's `.cgh/` databases (read-only)
and aggregates results, tagging each with a `scope` field (`parent`,
`<child-name>`).

**Setup**

```bash
# In each subrepo (one-time, by whoever owns that repo)
cd apps/api && cgh init && cgh index

# In the parent
cd ../..
cgh init                           # creates parent's own .cgh/, auto-detects nested subrepos
cgh federate add ./apps/api ./apps/web ../shared-lib    # if you want to add manually
cgh federate list                  # status table per child (status, owner, git, path)
cgh index                          # parent indexes only its own files
cgh serve --background --watch     # parent owner federates queries to children

# Starting the parent owner also starts each child's owner (with its
# watcher) if it is idle, so child indexes stay fresh. Those children
# stop on their own once the parent owner exits. Opt out with
# federate_auto_up = false in the parent's config.toml.
#
# To start children that OUTLIVE the parent (keepalive marker):
cgh federate up                    # spawns `cgh _serve_owner --watch` per child
cgh federate down                  # stops them all
```

**Owner lifecycle**: the parent reads each child's `.cgh/` files
directly (read-only), children's owners exist only to keep their own index
fresh. When the parent owner starts it also starts the owner (with watcher)
of every initialized child whose owner is idle, unless `federate_auto_up =
false`. Children started this way carry the parent owner's pid as a worker
marker, so they stop on their own a few seconds after the parent owner
exits. Children that were already up are left alone: they keep whatever
lifecycle started them, and two repos federating each other can't keep each
other alive forever. `cgh federate up` remains the explicit way to start
children that outlive the parent (keepalive marker), `cgh federate down`
stops them. If a child's owner is mid-write when the parent queries it,
that scope returns `partial: true / warnings: [...]`; results from other
scopes still flow.

**What's federated** (read-only, scope-tagged):

| Tool | Aggregation |
|---|---|
| `symbol_lookup`, `search_symbols`, `find_callers`, `find_callees` | Concat per scope |
| `file_summary` | Concat: cross-repo edges are NOT inferred (each scope's IMPORTS graph is canonical for its own files) |
| `pattern_search` | Runs ripgrep in each scope's tree |
| `fts_search` | Concat + sort by score (BM25 not renormalized across repos) |
| `search_docs`, `doc_outline` | Concat |
| `architecture_overview` | Returns `{by_scope: {parent: {…}, child1: {…}}}` when subrepos present |
| `domain_map`, `endpoints` | Concat with per-result scope tag |

**What's NOT federated** (parent-local only):
- `knowledge_*`, `memory_*` (each project keeps its own)
- `index`, `incremental_reindex` (write-side, parent only)
- `context_for_task`, `session_reset` (parent-local)

**Edge cases**

- Subrepo not initialized → `cgh federate add` warns, skipped at query time
- Subrepo's graph DB locked by its own owner → that scope returns
  `error: db unavailable`; results include `partial: true` + `warnings: [...]`
- Subrepo deleted from disk → marked `unreachable` in `cgh federate list`,
  silently skipped at query time
- Federation membership changes mid-session → restart the parent's owner
  (`cgh serve --stop && cgh serve --background`) to refresh the watcher's
  cached subrepo list

---

## .cghignore

Optional file at the project root (next to `.gitignore`). Uses the same syntax as `.gitignore`. Patterns listed here are excluded from indexing in addition to `.gitignore` rules.

```gitignore
# .cghignore

# Skip generated API client
api/generated/*
openapi_client/

# Skip vendored dependencies
vendor/

# Skip large data files
fixtures/*.json
```

cgh already respects `.gitignore` via `git ls-files`. The `.cghignore` is for files that are tracked by git but should not be indexed (e.g., generated code, vendored libs).

After a change, run `cgh index`. No reset and no server restart is needed:

- The files a new line matches leave the graph and the search, with their scanner findings. The summary counts them under `Removed (.cghignore)`, and the MCP tools `scan_repo` and `incremental_reindex` under `ignored_removed`, absent when it is zero.
- The files of a line you take out come back, with the links other files have to them.
- A running server stops indexing the files a new line matches as soon as `.cghignore` is saved. Those already indexed leave at the next `cgh index`.
- `.cghignore` applies to `include_dirs` and `extra_dirs` too.
- Notes, pages kept by `cgh fetch` and settings are never touched. A file added by `cgh force-index` stays, even when a line matches it.
- Only a match removes a file here. While `.cghignore` exists but cannot be read, nothing is removed and cgh follows the lines of the last index, kept in `.cgh/cghignore.last`. `cgh index` says so, and the MCP tools answer `cghignore_unread: true`. If no index ever read the file, it is followed from the first one that can. Deleting `.cghignore` empties the kept lines. `cgh reset` leaves them, and `cgh init --from` does not copy them: the first index of the new checkout writes its own.

### One repository in several folders

A folder that is not a git repository can hold a repo and its linked worktrees. cgh indexes each of them, because their code may differ, so what they share appears once per folder. `cgh init`, `cgh index` and `cgh watch` then print a warning:

```
Same repository indexed 2 times: repo, repo-wt
What they share appears once per folder. To keep only repo, add to .cghignore:
  repo-wt/*
then run: cgh index
```

- Keep the `/*` at the end. `repo-wt/` would leave out every folder of that name, and `team/repo-wt/` matches nothing.
- The files already indexed leave at the next `cgh index`.
- The folder to keep is the main checkout, or the first one by name. To keep another one, write the line for the folders you do not want.
- At most 8 folders are named per repository, then their number.
- The MCP tools `scan_repo` and `incremental_reindex` give the same in the `same_repository` key of their answer, which is absent when there is nothing to report.
- A subrepo declared in `subrepos` is not counted. A worktree added through `extra_dirs` or `include_dirs` is not detected.

---

## Environment Variables

| Variable | Description | Example |
|----------|-------------|---------|
| `CGH_ROOT` | Override the project root directory | `/home/user/myproject` |
| `CGH_DIR` | Override the `.cgh/` directory location | `/tmp/cgh-index` |
| `CGH_AUTH_KEY` | MCP server auth key (auto-generated by `cgh init`) | `<token_urlsafe(32)>` |
| `CGH_ANSWER_FORMAT` | Default agent answer format of the four search tools, overrides `[mcp] answer_format` | `text` |
| `CGH_KNOWLEDGE_SEMANTIC` | Notes close in meaning in `knowledge_search`: `off`, `on`, or a similarity threshold between 0 and 1. Anything else turns it off. Needs the `neural` extra and a cached model, and is then on. See [MEMORY.md](MEMORY.md#search-by-meaning) | `on` once the model is cached |
| `FASTEMBED_CACHE_PATH` | Folder of the model that adds notes close in meaning | `~/.cgh/models` |

### `CGH_AUTH_KEY`

The MCP server auth key. Auto-generated by `cgh init` and stored in `.cgh/auth.key`. Injected into `.mcp.json` env block by `cgh init` and `cgh setup`. Defense-in-depth for future HTTP transport.

```bash
# Key is managed automatically: no manual steps needed
# To regenerate: delete .cgh/auth.key and run cgh init
```

### `CGH_ROOT`

Overrides the project root. Useful when running cgh from a different directory than the project:

```bash
CGH_ROOT=/home/user/my-project cgh stats
```

### `CGH_DIR`

Overrides where the `.cgh/` directory is located. By default it is `<project_root>/.cgh/`. This lets you store the index in a different location (e.g., a tmpfs for speed, or a shared location):

```bash
CGH_DIR=/tmp/my-project-cgh cgh index
```

## File Discovery

cgh discovers files to index using this strategy:

1. **Git repos**: `git ls-files --exclude-standard` -- respects `.gitignore`, `.git/info/exclude`, and global gitignore
2. **Non-git directories**: `os.walk` with `ignore_dirs` and `ignore_patterns` filtering
3. **Extra directories**: paths listed in `extra_dirs` are scanned using the same strategy
4. **Force-index**: `cgh force-index` bypasses all ignore rules for specified paths

Files are then filtered by:
- Extension must match a registered parser
- File size must be under `max_file_size_kb`
- Parser must not be disabled
- No line of `ignore_patterns` or `.cghignore` matches it
- No folder between the project root and the file is one that is never indexed: `node_modules`, `dist`, `build`, or a name that starts with a dot, among others. A folder of `include_dirs` may be below one

A full index and an incremental one apply the same filters. A file added by `cgh force-index` only needs a parser.

### Files that leave the index

In a git repository, `cgh index` removes the files that are gone and those the filters now leave out, whichever pass runs:

- A file deleted from disk but still tracked stays until the deletion is committed.
- When git cannot list the files, none is removed as deleted. `cgh index` says so, and the MCP tools answer `git_list_unread: true`.
- The summary counts the files that `max_file_size_kb` or `ignore_patterns` leave out under `Removed (size or ignore_patterns)`, and the MCP tools under `excluded_removed`, absent when it is zero.
- A folder of `extra_dirs` or `include_dirs` that is missing, empty or unreadable keeps its files: it may be a disk that is not mounted. So the last file you delete from such a folder stays too, and so do the files of a folder you delete for good. To remove them, take the folder out of the config, then run `cgh index`.

---

## Storage Layout

After initialization and indexing, the `.cgh/` directory contains:

```
.cgh/
    config.toml      # project configuration
    graph.duckdb     # DuckDB graph database (nodes + edges): default backend
    graph.sqlite     # SQLite graph database (nodes + edges): standalone binary / CGH_DB=sqlite
    fts.db           # SQLite FTS5 full-text search index
    call_log.db      # SQLite log of MCP tool calls
```

Typical storage usage for a 200-file project: 4-8 MB total on DuckDB.

Use `cgh compact` to vacuum the SQLite databases and reclaim space.

---

## Backend selection

The default graph backend is **DuckDB**. The standalone binary ships a SQLite backend instead (no bundled DuckDB library). Resolution order when opening a repo's graph:

1. `CGH_DB` env var, if set to `duckdb` or `sqlite`.
2. Auto-detect from `.cgh/`: `graph.duckdb` → DuckDB, `graph.sqlite` → SQLite.
3. Fresh repos with no `.cgh/` → DuckDB when the DuckDB library is importable, otherwise SQLite.

Pin a specific backend per shell:

```bash
CGH_DB=duckdb cgh index    # force DuckDB
CGH_DB=sqlite cgh index    # force the SQLite backend
```

---

## Processes of an index

The first index of a repo is shared between processes: one per
core, eight at most, fewer on a machine with little memory. A repo with less than
500 KB to read uses one. `CGH_INDEX_WORKERS` sets the number yourself:

```bash
CGH_INDEX_WORKERS=1 cgh index    # one process
CGH_INDEX_WORKERS=4 cgh index    # four
```

Later runs only read what changed, in one process. When many files changed (a branch
switch), or when a new version of cgh reads every file again, the graph is built
again like the first time, next to the one in use, and then takes its place.

---

## Precedence Examples

**Disable Terraform globally, re-enable it for one project:**

```toml
# ~/.cgh/config.toml
[parsers]
disabled = ["terraform"]
```

```toml
# my-infra-project/.cgh/config.toml
[parsers]
disabled = []
```

**Override max file size via env var:**

```bash
# config.toml says 500, but override to 2000 for this run
CGH_ROOT=. cgh index  # uses config.toml value
# env vars don't override max_file_size_kb directly --
# edit .cgh/config.toml instead
```

**Multi-repo indexing:**

```toml
# shop-api/.cgh/config.toml
[cgh]
extra_dirs = ["../shop-frontend", "../shop-infra"]
```

Then `cgh index` indexes all three repos into a single graph.
