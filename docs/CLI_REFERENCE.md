# cgh CLI Reference

Reference for the core CLI verbs. The single entry point is `cgh`;
plugin verbs (`vision`, `pii`, `bug`, `codegen`, ...) are documented in
their plugin's README.

Global flag available on all commands:

```
--root <DIR>    Target a different project root (default: current directory)
```

It goes before or after the command. Given in both places, the one after the
command wins.

A command goes up from there to the nearest directory with a `.cgh/`. The home
directory is passed over: `~/.cgh/` holds your settings and does not make home a
project. When nothing else is found, a command that needs an index writes
nothing, says so and gives `cgh init`. Its exit code is 2 for `index`, `watch`
and `force-index`, 1 for the others. If you made home a project with `cgh init`,
use it from the home directory itself or with `--root ~`.

A command that rewrites or deletes what a project holds does not go up when
`--root` names another directory without an index and a directory above it has
one. It stops with exit code 2, changes nothing, and gives the command for the
parent. These are `index`, `watch`, `reset`, `force-index`, `backend <target>`,
`add-dir` and `federate` when they add or remove, `logs --clear` and
`fetch --purge`. With `--root .` or without the option, they go up too.

Shared options on artifact-emitting verbs (`vision`, `impact`, more
adopting over time):

```
--out <PATH>         Also write the result to a file (stdout keeps it too);
                     without it, interactive runs print a one-line tip.
--format md|json     md is the human default; json is the machine shape,
                     the same dicts the SDK returns.
```

---

## Getting Started

### `init`

Interactive wizard that initializes cgh in a project. Detects AI tools, installs MCP server configs and hooks, scans for parseable files, and optionally runs the first index.

```
cgh init [--yes | -y] [--from CHECKOUT] [--no-children] [--tools LIST] [--root DIR]
```

| Flag | Description |
|------|-------------|
| `--yes`, `-y` | Accept all defaults, skip interactive prompts |
| `--secure` | Deprecated and ignored (secure mode was removed in 0.15.0); prints a note so old scripts keep running |
| `--from` | Seed the index and knowledge from another checkout of this repo, then reindex only the files that differ |
| `--no-children` | Don't initialize / refresh federated subrepos |
| `--tools` | Comma-separated tools to wire regardless of detection (`claude,cursor,codex,gemini,bob`). For a fresh repo where cgh cannot detect the tool yet |

The interactive selection is offered even when no tool is detected (a
fresh repo can still wire one by hand); `--tools` forces the choice for a
scripted or empty-repo bootstrap.

**What it does:**

1. Creates `.cgh/` directory and `config.toml`
2. Generates MCP auth key (`.cgh/auth.key`)
3. Adds `.cgh/` and `.cgh/auth.key` to `.gitignore`
4. Detects installed AI tools (Claude Code, Cursor, Codex, Gemini, IBM Bob)
5. Removes the guard hooks an older cgh wrote (only those); keeps its deny rules and `.bobignore` block and prints how many remain (`cgh guard --remove-rules` removes them)
5. Prompts (multi-select) which tools to install MCP configs for: pick one or many
6. For selected tools: writes MCP config, installs the bundled skills, and (optional) writes the cgh usage guidelines to the agent's rules (CLAUDE.md / AGENTS.md / GEMINI.md / `.cursor/rules/` / `.bob/rules/`)
7. Offers Claude-specific auto-accept for MCP tool calls
8. Counts parseable files by language
9. Optionally runs `cgh index`

#### When a file cannot be written

If a file or directory cannot be written (permission, read-only file system, a
directory in the way, disk full), `cgh init` stops there with exit code 1 and
reports on stderr:

```
cgh init stopped: .mcp.json: Permission denied

Created or changed by this run, and left in place:
  .cgh/.gitignore
  .cgh/auth.key
  .cgh/config.toml
The index was not built.

Fix the cause, then finish with:
  cgh init --yes
```

Nothing is rolled back or deleted, and only paths are printed, never file
content. Fix the cause and run the command it gives: `cgh init` completes a
partial setup. `cgh setup repair` does not, it only rewrites the start command
of entries that already exist.

#### Seeding a new checkout with `--from`

A fresh worktree starts with no index and pays a full scan before an agent can
ask it anything. `--from` points at another checkout of the same repo and copies
its graph, search index and knowledge store, moves every stored path to the new
root, then reindexes only the files that differ:

```bash
cgh init --yes --from ~/code/myrepo    # in the new worktree
```

Both checkouts' owners must be stopped first (`cgh stop --root <checkout>`): the
graph's writer holds an exclusive lock for the lifetime of its connection, so a
live owner both blocks the read and would leave a half-written copy. The target
mints its own `auth.key` rather than sharing the source's, and the scanners
regenerate the finding store on the next pass.

The source's `config.toml` is copied with two exceptions. Its `subrepos` list
is dropped, since those paths point at other checkouts on their own branches;
init prints the `cgh federate add` lines to restore the ones this checkout
should query. And the target keeps its own `[plugins]` table.

To start from the index alone, use [`cgh index --from`](#index---from) instead.
What each command takes from the source:

| | `cgh init --from` | `cgh index --from` |
|---|---|---|
| Code graph and symbol index | copied | copied |
| Knowledge and call log (`call_log.db`) | copied | not copied |
| Memory entries, plan entries, pages of `cgh fetch` | copied | not copied |
| Files marked by `cgh force-index` | copied | not copied |
| `config.toml` | copied, but for `subrepos` and `[plugins]` | not copied: the target keeps its own, or gets the default one |
| `auth.key`, owner files, logs, `findings.db` | not copied | not copied |
| MCP config, client settings, skills, usage blocks, git hooks | written, as any `cgh init` | not written: nothing outside `.cgh/` |
| Entries the target already had | replaced by the source's | kept |

### `reset`

Nuke the graph + FTS DBs, stop this repo's owner (owners of other repos are left alone), and re-index from scratch. Useful after schema migrations or when the graph gets into a weird state.

It asks first: until you answer yes, the server keeps running and nothing is deleted.

```
cgh reset [--yes | -y] [--drop-extra-dirs] [--no-reindex] [--root DIR]
```

| Flag | Description |
|------|-------------|
| `--yes`, `-y` | Skip confirmation |
| `--drop-extra-dirs` | Also remove `extra_dirs` from `config.toml` |
| `--no-reindex` | Don't re-index after cleaning (leave empty DB) |

### `tail`

Live view of scan/watcher activity. Works even when the MCP owner holds the graph write lock.

```
cgh tail [--follow | -f] [--limit N] [--root DIR]
```

### `index --method`

Choose the file-discovery strategy:

```
cgh index --method {auto,git_ls_files,os_walk,find,git_diff,incremental}
```

- `auto`: git_ls_files, falls back to os_walk (default)
- `git_ls_files`: force git, respects `.gitignore`
- `os_walk`: Python walk, respects `_IGNORE_DIRS` + `.cghignore`
- `find`: GNU `find -type f`, fast on big repos
- `git_diff`: only files changed since the last scan
- `incremental`: only files whose git blob SHA drifted

### `index --from`

Start from the graph and the symbol index of another checkout of the same
repository, then reindex only the files that differ:

```bash
cgh index --from ~/code/myrepo    # in the new worktree
```

`.cgh/` is prepared as `cgh init` does it, and nothing is written outside it.
The directory seeded is the current one, or `--root`: never a parent that has an
index. The source is only read, and none of its files changes. The table under
"Seeding a new checkout with `--from`" says what is copied.

- It stops with exit code 1, and creates nothing, when the source has no
  `.cgh/`, is the same checkout, or has a running owner or index, or when an
  index is running here. An owner running here is stopped.
- When the source cannot be used, the command says why and runs a normal index:
  no finished index, another version of the graph, a damaged file, a source
  written to during the copy. On Windows, a SQLite file of the source that still
  has a `-wal` file is one of these cases.
- A copy that fails leaves the store as it was. If the command is killed, the
  next index removes what it left, and rebuilds the graph if it has to.
- A file is parsed again when its content differs between the two checkouts,
  committed or not.
- The findings of plugin scanners are not copied, and a file that did not change
  is not scanned. A plain `cgh index` afterwards reads each file whose date is
  not the source's, all of them in a new worktree, and scans it.
- With DuckDB, no query returns the files that the target does not have, but
  `graph.duckdb` can still contain their names until a `cgh reset`.

`--method` can only be `auto` or `incremental` with this option.

### `stats --live`

Refresh stats every 500 ms (Rich Live). Ctrl-C to stop.

**Example:**

```bash
cgh init
cgh init --yes    # CI-friendly, no prompts
```

---

### `parsers`

List all registered language parsers with their file extensions and extracted symbols.

```
cgh parsers
```

No flags. Output shows language name, supported extensions, what each parser extracts, and a short description.

---

### `setup`

Generate integration files for a specific AI tool without the full interactive wizard.

```
cgh setup <target> [--root DIR] [--dry-run]
```

| Argument | Values |
|----------|--------|
| `target` | `claude`, `cursor`, `codex`, `gemini`, `bob`, `all`, `migrate`, `repair`, `refresh` |
| `--dry-run` | `repair` and `refresh` only: list what would change and write nothing |

The server is registered as `cgh` in every client config, so its tools
reach the agent as `mcp__cgh__<tool>`. Each target also renames an entry
an older cgh wrote as `codegraph`, keeping its settings. The rename is
refused (and `setup migrate` exits 1) while a deny / ask rule or hook
matcher keyed on `mcp__codegraph`, or an unreadable settings file, would
stop applying; `cgh setup migrate --force` overrides.

**Example:**

```bash
cgh setup claude     # writes .mcp.json
cgh setup cursor     # writes .cursor/mcp.json
cgh setup bob        # writes .bob/mcp.json + .bob/skills/
cgh setup all        # writes configs for all tools
cgh setup migrate    # only renames codegraph to cgh, see docs/UPGRADING-0.19.md
cgh setup repair     # Windows: start entries already written through python, not cgh.exe
cgh setup refresh    # only updates the rules, skills and blocks cgh already installed
```

`cgh setup refresh` brings the texts an older cgh wrote up to date, for every
agent. It creates no file and leaves the MCP config, the hooks and the
permissions alone. A text is replaced only when it matches one a released cgh
wrote, whatever its line endings. One you edited, one reached through a symbolic
link and a skill cgh no longer ships are kept and named. A Windows directory
junction is not seen as a link: the files behind one are updated.

| Exit code | `cgh setup refresh` | with `--dry-run` |
|---|---|---|
| 0 | done, even if a text was kept | nothing to update |
| 1 | | something to update |
| 2 | a file could not be read or written, the others are updated | a file could not be read |

`cgh doctor` lists the same texts, and a session start says in one line when some
are old. See [UPGRADING-0.22.md](UPGRADING-0.22.md).

On Windows the MCP server and every hook start through the interpreter
(`<absolute python.exe> -P -m cgh ...`), never through the unsigned `cgh.exe`
launcher that a Defender attack surface reduction rule can block.
`cgh setup repair` rewrites the entries an older cgh wrote, in `.mcp.json`,
`.cursor/mcp.json`, `.gemini/settings.json`, `.bob/mcp.json`,
`.codex/config.toml`, `.claude/settings*.json` and `.bob/settings.json`, and
touches nothing else in those files. Elsewhere it changes nothing. See the
Windows section of [INSTALL.md](INSTALL.md).

---

### `index`

Build or rebuild the full code graph. Discovers files via `git ls-files` (falls back to `os.walk` in non-git dirs). Parses every supported file and stores nodes/edges in the graph DB (DuckDB by default, SQLite via `CGH_DB=sqlite`) and BM25 FTS index.

A CLI index builds the graph and search index only: plugin scanners that call an LLM per file are skipped, so the command never waits on a model. A running owner still runs them on the files it indexes.

```
cgh index [--verbose | -v] [--root DIR] [--from CHECKOUT]
```

| Flag | Description |
|------|-------------|
| `--verbose`, `-v` | Show per-file parsing details |
| `--root DIR` | Directory to index. If it has no index and a directory above it has one, the command stops with exit code 2 and writes nothing. Without the option, or with `--root .`, the nearest index above the current directory is refreshed |
| `--from CHECKOUT` | Start from the graph and symbol index of another checkout, see [`index --from`](#index---from) |

**Example:**

```bash
cgh index
cgh index --verbose
```

The command shows a progress bar with file count, current file, and elapsed time. On completion, prints an Index Summary table.

---

### `watch`

Run a full index then watch the filesystem for changes indefinitely. Uses watchdog with debounced incremental re-indexing.

```
cgh watch [--verbose | -v] [--root DIR]
```

Press Ctrl-C to stop.

---

### `serve`

Start the MCP server over stdio transport. This is the command that AI tools invoke via their MCP config.

```
cgh serve [--watch] [--reindex] [--background] [--stop] [--root DIR]
```

| Flag | Description |
|------|-------------|
| `--watch` | Enable live file watcher alongside the MCP server |
| `--reindex` | Catch the graph up on start, in the background: an incremental reindex of what changed while no owner ran (a full index when there is nothing to compare against). A store with no completed scan is indexed on start even without this flag |
| `--background`, `-b` | Spawn the owner in the background and exit, keeping the graph alive across sessions |
| `--stop` | Stop the running owner and unregister this worker (see also `cgh stop`) |

Below a home directory that has a `~/.cgh/`, a directory without an index gets a
server with no tool, which writes nothing. Run `cgh init` there, then restart the
MCP connection. `--background` exits with code 2 instead.

**Example (in `.mcp.json`):**

```json
{
  "mcpServers": {
    "cgh": {
      "command": "cgh",
      "args": ["serve", "--root", ".", "--watch", "--reindex"]
    }
  }
}
```

---

### `stop`

Stop this repo's owner process and unregister the caller's worker and keepalive marker. A discoverable alias for `cgh serve --stop`, going through the same teardown (graceful terminate on POSIX so the owner runs its cleanup, `TerminateProcess` on Windows, stale ipc files removed if it crashed).

```
cgh stop [--root DIR]
```

---

### `path`

Print the resolved per-repo state directory, so a script reads it instead of hardcoding `.cgh/` (or a legacy `.codegraph/`). It prints the absolute path of the state dir for the literal `--root` (the `.cgh/` that `cgh init` there would create), one line and nothing else, so it is safe in a command substitution. It never climbs to a parent or the global `~/.cgh`.

```
cgh path --state [--root DIR]
```

Example: `sqlite3 "$(cgh path --state)/call_log.db" ...`.

---

## Query

**Graph queries work while the owner runs.** A live owner keeps the graph DB
open for writing, which blocks a read-only open from any other process. So
`cgh impact`, `cgh callers`, `cgh callees`, `cgh outline`, `cgh endpoints`,
`cgh packages`, `cgh shared-types`, `cgh why`, `cgh communities`, `cgh report`, `cgh graph`, `cgh lookup`, `cgh search`, `cgh files` and `cgh stats` first ask the repo's
running owner over its local HTTP port, and open the graph read-only
themselves only when no owner answers (in CI, say). They never start an owner,
and the output and `--json` shape are the same either way.

An owner started by an older cgh may lack the tool a command needs. It still
holds the graph, so `cgh lookup`, `cgh search` and `cgh files` then answer at
once from the full-text index (which misses files that define no symbol),
`cgh stats` shows its full-text and call-log counts only, and the other
commands exit 1 with the fix: `cgh stop`, and the next agent call starts a
current owner.

A call to the owner gives up after 30 seconds (`CGH_OWNER_TIMEOUT` changes
that) and prints how to recover: `cgh doctor --owner` to probe it, `cgh stop`
to restart it. Set `CGH_DEBUG_ROUTE=1` to see on stderr which path answered.

### `search`

Fuzzy search symbols (functions, classes, doc sections) by substring match.

```
cgh search <query> [--limit N | -n N] [--offset N] [--json] [--root DIR]
cgh search --text "<prose>" [--limit N | -n N] [--json] [--root DIR]
```

| Flag | Default | Description |
|------|---------|-------------|
| `--text`, `-t` | | Free-text search instead of a symbol-name match (see below) |
| `--limit`, `-n` | 100, 20 with `--text` | Maximum results |
| `--offset`, `-o` | 0 | Skip the first N results (name search only) |
| `--json` | | Output as JSON instead of a table |

**Example:**

```bash
cgh search "Handler"
cgh search "receipt" --limit 5
cgh search "validate" --json
```

#### Free-text search with `--text`

`--text` searches the full-text index (symbol names, docstrings and Markdown
sections, the same store as the `fts_search` MCP tool) with a sentence, such
as the prose of a ticket. A sentence handed to FTS5 as written requires every
word, so it rarely matches. `--text` keeps only the meaningful terms and
matches any of them, ranked by bm25:

- English and French stopwords are dropped, compared without accents
  (`à`, `a`, `été` and `ete` are all stopwords).
- Elided articles are split at the apostrophe: `l'utilisateur` searches
  `utilisateur`.
- camelCase identifiers also contribute their parts.
- Every term is quoted, so FTS5 operators, quotes or parentheses in the text
  cannot break the query.

```bash
cgh search --text "comment le serveur gère la reprise de session après un clear"
cgh search --text "where is an expired token rejected" -n 5 --json
```

`--json` prints `{text, terms, returned, results}`, each result being
`{scope, file, line, symbol, kind, snippet, score}`. The score is the negated
bm25 value (higher is better) and is relative to one repo's index; in a
federated workspace each subrepo is searched too and tagged with its `scope`.

The search opens the FTS store read-only through SQLite, so it works while the
repo's MCP owner is running (only the graph DB is write-locked).

---

### `lookup`

Find the exact definition of a named symbol (function, class, TF resource, or doc section).

```
cgh lookup <name> [--root DIR]
```

Returns symbol kind, name, file path, and line range. If the name matches a Markdown section title (substring match), doc sections are included.

**Example:**

```bash
cgh lookup verify_token
cgh lookup BaseHandler
cgh lookup "Multi-tenancy"    # matches doc sections
```

**Exit codes** of `lookup`, `callers` and `callees`, for scripts:

| Code | Meaning |
|------|---------|
| 0 | Answered: definitions found, or the callers / callees list (even an empty one for a name that is defined) |
| 1 | Could not answer (an owner that timed out or is older than this cgh) |
| 3 | Not found: nothing in the index defines the name (`lookup`: no symbol and no doc section; `callers` / `callees`: no function, class or Terraform block of that name) |
| 4 | Ambiguous, `callees` only: a bare name defined by several functions. The candidates are listed on stderr; qualify the name as `Class.method` or `module.function` |

A subrepo that could not be read leaves `lookup` at 0, since the name may live there.

---

### `callers`

Show all functions that call a given function, displayed as a tree.

```
cgh callers <fn_name> [--root DIR]
```

**Example:**

```bash
cgh callers verify_token
cgh callers GoogleKmsClient.destroy_crypto_key
cgh callers app.services.envelope_encryption.GoogleKmsClient.destroy_crypto_key
```

`Class.method` (optionally prefixed by its module path) selects that
method. It also lists the callers of the interface methods it implements:
a class it inherits (an ABC, a class named in TypeScript `extends` or
`implements`) or a
`typing.Protocol` it conforms to (it defines every method the Protocol
declares). A call through `self._kms: KmsClient` links to
`KmsClient.destroy_crypto_key`; those callers are shown with
`via KmsClient.destroy_crypto_key`.

A caller matched by the callee's name only is marked `?`, and `??` when
several definitions share the name; unmarked rows are fixed by the call's
shape (same file, an import, a known receiver class) or reached through an
interface. `cgh callees` marks its rows the same way.

---

### `callees`

Show all functions called by a given function, displayed as a tree.

```
cgh callees <fn_name> [--root DIR]
```

**Example:**

```bash
cgh callees get_current_user
cgh callees UserService.get_current_user   # one definition of a shared name
```

A name defined by several functions exits 4 with the candidates on stderr
(see the exit codes under `lookup`): their callees would read as one list.

---

### `outline`

Display the heading structure of a Markdown file as a hierarchical tree.

```
cgh outline <file> [--root DIR]
```

Accepts relative or absolute paths. The file must be indexed.

**Example:**

```bash
cgh outline CLAUDE.md
cgh outline docs/ARCHITECTURE.md
```

---

### `read`

Print a bounded slice of a working-tree file, server-side: cgh's canonical
read once you already know the file and the range (the usual case after a
`lookup`, `search` or a `file:line`). Reach for it instead of `sed -n` /
`head` / `tail` or opening the whole file.

```
cgh read <file> [START] [END] [--symbol NAME] [--json] [--root DIR]
```

Accepts relative or absolute paths; the file must resolve inside the repo.

- **START / END**: 1-based, inclusive line range (END omitted or `0` = to the
  end of the file), capped at 400 lines per call.
- `--symbol`, `-S`: read a function, class or method (`Class.method`) defined
  in the file, in place of a line range.
- With neither a range nor a symbol: a small file comes back whole, a larger
  one as its outline (symbols with line ranges), or `head` (first lines) for a
  language cgh does not parse.
- `--json`: `{path, total_lines, start_line, end_line, truncated, lines:
  [{line, text}]}`, plus `{symbol, kind}` when a symbol was read.

**Example:**

```bash
cgh read cgh/indexer.py 1 40
cgh read cgh/server/tools_query.py --symbol read_lines
```

---

### `endpoints`

List HTTP routes with their method, full path, handler and `file:line`. Same
query as the MCP `endpoints` tool, federated across subrepos (a non-parent
scope is shown next to the route).

```
cgh endpoints [PATTERN] [--method M] [--include-tests] [--limit N] [--json] [--root DIR]
```

- **Full paths**: a FastAPI or Flask route's full path joins its router's
  `APIRouter(prefix=...)` / `Blueprint(url_prefix=...)` with the prefixes of
  the `include_router` / `register_blueprint` calls that reach it, across
  files and through nested routers. A router included under several prefixes
  has several full paths. Only string literals compose: a prefix taken from a
  constant or an f-string leaves the route without a full path, marked
  `prefix not literal` (`full_path_partial` in JSON).
- **PATTERN**: a path or a glob, matched against the full paths, then the
  local path. Parameter names are ignored (`{id}` matches `{donation_id}`).
  A path starting with `/` that matches nothing falls back to routes whose
  local path is a suffix of it, marked `suffix match`: several routers can
  declare the same local path, so check the file.
- `--method`: keep one method (any case).
- `--include-tests`: also list the routes declared in test files, left out by
  default (the summary line counts them).
- `--limit N`: show the first N routes (default: all).
- `--json`: `{pattern, total, tests_excluded, truncated, endpoints, warnings}`.

**Example:**

```bash
cgh endpoints "/v1/donations/{id}/cancel"
cgh endpoints "*/donations*" --method POST
cgh endpoints --include-tests --json
```

---

### `packages`

List the packages the repo's manifests declare and how they depend on each
other, plus the MCP servers its client configs declare. Same query as the MCP
`packages` tool, federated across subrepos (a non-parent scope is shown next
to the package).

```
cgh packages [NAME] [--external] [--limit N] [--json] [--root DIR]
```

- **Manifests**: every `package.json` (npm, pnpm and yarn workspaces, read
  the way the import resolver reads them) and every `pyproject.toml` that
  declares a package or dependencies (`[project]`, optional extras,
  `[dependency-groups]`, Poetry tables, uv workspace members). A
  `pyproject.toml` that only configures tools is skipped.
- **Internal or external**: a dependency is internal (`->`) when it names a
  package declared in the same repo, external otherwise, kept as name and
  version spec only. Python names are compared normalized (`My_Lib` matches
  `my-lib`). `<-` lines list the packages that depend on this one.
- **Cycles**: internal dependency cycles are printed after the list.
- **MCP servers**: `.mcp.json`, `.cursor/mcp.json` and `.vscode/mcp.json`
  (comments allowed) give each server's transport and command or url. Env
  vars and headers are listed by key name only and arguments by their
  count; none of their values reaches the index. A command keeps its first
  word, a url its scheme, host and path.
- **NAME**: show only that package (exact name first, else a substring),
  with its external dependencies and its dependents.
- `--external`: list external dependencies instead of a count.
- `--limit N`: show the first N packages (default 200).
- `--json`: `{total, internal_edges, truncated, packages, cycles,
  mcp_servers, warnings?}`.

### `shared-types`

Types mirrored across federated repos: a class, interface or object type
alias defined under the same name in two scopes (the parent and a subrepo, or
two subrepos) whose field names agree, such as a backend Pydantic model and
the frontend TypeScript interface that mirrors it. Same view as the MCP
`shared_types` tool.

```
cgh shared-types [NAME] [--min-confidence F] [--limit N] [--json] [--root DIR]
```

- The pairs are **deduced** at query time, never stored: federation keeps no
  cross-repo edge, and this verb adds none. Each subrepo's graph is opened
  read-only, and fields are read from the declarations in the source files
  (Python annotated attributes; TypeScript / JavaScript property signatures
  and class fields).
- Field names compare without case or underscores, so `created_at` matches
  `createdAt`. `confidence` is the matched fields over all fields of the
  pair; `only_in` lists the fields one side lacks (drift).
- **NAME**: only that type name.
- `--min-confidence F`: lowest confidence reported, 0 to 1 (default 0.5).
- `--limit N`: most pairs, best first (default 100).
- `--json`: `{shared_types, count, scopes, min_confidence, truncated, note,
  warnings?}`, each pair `{name, scopes, matched_fields, confidence,
  deduced, definitions, only_in}`.

### `why`

List the rationale comments of a symbol, a file, or the whole index: the
comments that say why the code is the way it is. Same query as the MCP
`rationale` tool, federated across subrepos.

```
cgh why [TARGET] [--tag T] [--limit N] [--json] [--root DIR]
```

A comment counts when it opens with `WHY:`, `NOTE:`, `HACK:`, `SAFETY:`,
`INVARIANT:`, `IMPORTANT:`, `WARNING:` or `DECISION:` (upper case, colon
required; an owner in parentheses is fine, as in `HACK(joy):`), or when it
cites an ADR (`ADR-0007`, `docs/adr/0007-x.md`); one that only cites an ADR is
listed under the `ADR` tag. The comment lines right after a tag continue it. It
is attached to the function or class right below it (decorators in between are
fine, a blank line is not), else the innermost one around it, else the module.
An ADR reference that matches an indexed Markdown file (`ADR-7` finds
`docs/adr/0007-*.md`) is shown with that file. Read from Python,
JavaScript / TypeScript, Vue, Go, Rust, Java, C#, Ruby, Terraform and SQL;
`TODO` and `FIXME` are not rationale and are left out.

- **TARGET**: a symbol name (bare, or `Class.method`; a class also lists its
  members' comments), a file path (absolute or a suffix like `app/store.py`),
  or nothing for every comment in the index.
- `--tag`, `-t`: keep one tag (any case).
- `--limit`, `-n`: maximum rows per scope (default 50, at most 200).
- `--json`: `{target, tag, total, truncated, rationale}`, each row being
  `{scope, file, line, tag, text, symbol, symbol_kind, adr?, adr_file?}`.

**Example:**

```bash
cgh packages
cgh packages @acme/core       # who depends on it, what it pulls in
cgh packages --external --json
cgh shared-types
cgh shared-types UserOut --json
cgh shared-types --min-confidence 0.8
cgh why Store.get
cgh why app/billing/refund.py --tag HACK
cgh why --tag ADR --json
```

---

### `communities`

Subsystems found from how the code connects rather than from its
directories. Imports and calls are folded into a weighted file graph,
clustered by modularity, and each cluster is named from its own files: the
directory most of them share, then the file-name words that recur in it and
rarely elsewhere. Same query as the MCP `communities` tool, federated across
subrepos (each scope clustered on its own graph, shown in a `scope` column).

```
cgh communities [--resolution R] [--min-size N] [--limit N] [--json] [--root DIR]
```

- One row per community: name, file count, cohesion (the share of its link
  weight that stays inside it), most central file, and the ids of the
  communities it links to most.
- **Shared utilities**: files linked to so many others that they would glue
  every subsystem together are left out of clustering and listed below the
  table with their neighbour count.
- Test files are left out; `tests_for` maps them to what they exercise.
- `--resolution R`: above 1 gives more, smaller communities; below 1 fewer,
  larger ones (default 1.0).
- `--min-size N`: hide communities with fewer files (default 2).
- `--limit N`: at most N communities per scope (default 30), biggest first.
- `--json`: the MCP tool payload, `{communities, shared_utilities, scopes,
  count, truncated, note}`.

The same graph always gives the same communities. The result is cached until
the index changes, so asking twice costs nothing.

**Example:**

```bash
cgh communities
cgh communities --resolution 1.5 --min-size 3
cgh communities --json
```

---

### `report`

An architecture report in Markdown, assembled from the graph with no LLM.
Same report as the MCP `architecture_report` tool. The same index gives the
same page.

```
cgh report [--limit N] [--resolution R] [--json] [--out FILE] [--root DIR]
```

Sections, each capped at `--limit` rows (default 10):

- **Overview**: files clustered, subsystems, modularity, counts of what follows.
- **Subsystems**: the communities of `cgh communities`, with cohesion, central
  file, strongest links, and the most called symbol of each at `file:line`.
- **Shared utilities**: files linked to so many others that they were left out
  of the clustering.
- **Pivot files**: the change-risk hotspots (churn, importers, recency) when
  the repo has commit history, else the most imported files; each says
  whether any test imports it.
- **Bridges**: pairs of subsystems joined by a single file link, and files
  reaching three or more subsystems besides their own.
- **Unexpected links**: imports that go up the layers (a domain file importing
  presentation code), and calls into a file with no import behind them. A call
  resolved into several files (one interface, several implementations) is not
  counted.
- **Import cycles**: those crossing subsystems first.
- **Questions worth asking**: generated by fixed rules from the findings, for
  example whether the only link between two subsystems is intended.

In a federated project each scope gets its own section. `--out FILE` also
writes the page to a file (stdout keeps it); `--json` prints the tool
payload, `{markdown, questions, scopes}`.

**Example:**

```bash
cgh report --out ARCHITECTURE.md
cgh report --limit 5
```

---

### `graph`

Open the code graph in the browser: an interactive view by default, a Mermaid diagram for the other scopes.

```
cgh graph [scope] [--symbol NAME | -s NAME] [--file PATH | -f PATH]
          [--max-nodes N | -n N] [--max-symbols N] [--mermaid] [--html FILE] [--root DIR]
```

| Argument/Flag | Default | Description |
|---------------|---------|-------------|
| `scope` | `explore` | What to visualize: `explore` (the interactive whole graph), `overview`, `imports`, `calls`, `classes`, `docs`, `layers` |
| `--symbol`, `-s` | | Filter to a symbol (for `calls`, `classes`) |
| `--file`, `-f` | | Filter to a file (for `imports`, `docs`) |
| `--max-nodes`, `-n` | 40 | Maximum nodes in the diagram |
| `--max-symbols` | 400 | Functions carried into the `explore` view, most connected first |
| `--mermaid` | | Output raw Mermaid to stdout instead of opening browser |
| `--html FILE` | | Write HTML to a file instead of opening browser |

**Examples:**

```bash
cgh graph                           # explore the whole graph
cgh graph overview                  # overview diagram
cgh graph imports                   # all file imports
cgh graph imports -f auth.py        # imports of auth.py only
cgh graph calls -s verify_token     # call graph around verify_token
cgh graph classes                   # class hierarchy
cgh graph docs                      # documentation structure
cgh graph calls --mermaid           # raw Mermaid output
cgh graph imports --html graph.html # save to file
```

---

### `export`

Write the code graph to a file other graph tools open. GraphML opens in
Gephi, yEd and Cytoscape.

```
cgh export [--format graphml] [--out FILE] [--scope PATH] [--root DIR]
```

| Flag | Default | Description |
|------|---------|-------------|
| `--format` | `graphml` | Export format |
| `--out` | stdout | Write to this file instead of stdout |
| `--scope` | whole repo | Keep only the files under this repo-relative directory or file, their symbols, and the edges between kept nodes |

Nodes are the files, functions, classes, endpoints, Terraform blocks and
Markdown sections, with their kind, repo-relative file, line span, and
role / layer for files. Edges carry their `type` (`IMPORTS`, `CALLS`,
`DEFINES_FN`, `HAS_METHOD`, ...), the imported `symbol` on IMPORTS, and on
CALLS the `resolution` (`resolved`, `name`, `ambiguous`) also shown by
`cgh callers`. Parent scope only. The graph is opened read-only: when a
running owner holds it, the command says so; stop the owner with
`cgh stop` and retry.

```bash
cgh export --out graph.graphml
cgh export --scope src/api --out api.graphml
cgh export > graph.graphml
```

---

## Monitor

### `stats`

Display comprehensive statistics: graph nodes, edges, MCP call stats, FTS index, and storage sizes.

```
cgh stats [--json] [--root DIR]
```

| Flag | Description |
|------|-------------|
| `--json` | Output as JSON |

**Example:**

```bash
cgh stats
cgh stats --json
```

---

### `logs`

View MCP tool call history with timestamps, latency, result sizes, and error status.

```
cgh logs [--tool NAME | -t NAME] [--errors | -e] [--limit N | -n N]
         [--json] [--clear] [--root DIR]
```

| Flag | Default | Description |
|------|---------|-------------|
| `--tool`, `-t` | | Filter by tool name |
| `--errors`, `-e` | | Show only failed calls |
| `--limit`, `-n` | 50 | Max entries to show |
| `--json` | | Output as JSON |
| `--clear` | | Delete all log entries |

**Example:**

```bash
cgh logs
cgh logs --tool symbol_lookup
cgh logs --errors --limit 10
cgh logs --clear
```

---

### `history`

Show recent MCP activity grouped by day, with per-day call counts and top tools.

```
cgh history [--days N | -d N] [--root DIR]
```

| Flag | Default | Description |
|------|---------|-------------|
| `--days`, `-d` | 7 | Number of days to show |

**Example:**

```bash
cgh history
cgh history --days 30
```

---

### `diff`

Show files changed since a git ref, categorized into parseable and non-parseable. Also shows untracked parseable files not yet indexed.

```
cgh diff [--since REF] [--root DIR]
```

| Flag | Default | Description |
|------|---------|-------------|
| `--since` | `HEAD` | Git ref to diff against |

**Example:**

```bash
cgh diff
cgh diff --since HEAD~5
cgh diff --since main
```

---

### `prs`

Read the open pull requests through the GitHub CLI and report the pairs
that collide.

```
cgh prs overlap [--limit N] [--json | --format md|json] [--out FILE] [--root DIR]
```

| Flag | Default | Description |
|------|---------|-------------|
| `--limit` | 30 | Open PRs to read, newest first (max 100) |
| `--json` / `--format` | `md` | Markdown summary or JSON |
| `--out` | | Also write the report to this file |

Each PR's diff is mapped onto the graph symbols it changes, the way
`cgh impact` does, using the diff's base-side line numbers (keep the index
fresh on the PRs' base branch). Pairs are ranked:

| Level | Meaning |
|-------|---------|
| `strong` | Both PRs change the same function or class |
| `indirect` | Code one PR changes calls a symbol the other PR changes (one CALLS hop) |
| `weak` | Both PRs edit the same files, with no shared symbol |

Only read-only `gh` calls are made (`gh pr list`, `gh pr diff`, and
`gh pr view` when a diff is too large). When `gh` is missing, not
authenticated, or the repo has no GitHub remote, the command prints a
clear message and exits 1. Served by the `pr_overlap` MCP tool while an
owner runs.

```bash
cgh prs overlap
cgh prs overlap --json --limit 50 --out overlap.json
```

---

### `files`

List the indexed files (optionally filtered by a path substring), or check
whether a specific file is indexed and, if not, why it was skipped.

```
cgh files [PATTERN] [--check PATH] [--limit N] [--root DIR]
```

| Flag | Default | Description |
|------|---------|-------------|
| `PATTERN` | (all) | Only list indexed files whose path contains this |
| `--check` | | Report whether PATH is indexed; if not, the reason (no parser for the suffix, over the `max_file_size_kb` cap, an ignore rule) |
| `--limit` | `200` | Max files to list |

**Example:**

```bash
cgh files                       # every indexed file
cgh files .xlsx                 # indexed files whose path has ".xlsx"
cgh files --check report.xlsx   # indexed? if not, why
```

---

## Maintenance

### `doctor`

Run a health check that verifies all cgh components are operational.

```
cgh doctor [--strict] [--owner] [--root DIR]
```

| Flag | Description |
|------|-------------|
| `--owner` | Probe only this repo's running owner and print one line, for a supervisor to poll. Exit 0 when no owner runs (an owner lives only while an agent needs it), when it answers a real tool call, when it is busy indexing, or during its first two minutes (a cold start can take that long). A repo directory that no longer exists counts as no owner. Exit 1 when the owner process is alive but does not answer; `cgh stop` is the cure, and the next agent call starts a fresh owner. Never starts an owner. |
| `--strict` | Exit 1 when a blocking check fails, so CI and setup scripts can gate on a healthy store instead of parsing the table. Optional checks (`.cghignore`) and not-yet-created files do not block. |

Checks performed:

1. `.cgh/` directory exists
2. Graph DB (`graph.duckdb` or `graph.sqlite`) is accessible. A graph locked by
   this checkout's own running owner counts as healthy (the owner holds the
   write lock for its whole life); a lock with no owner here fails.
3. `fts.db` (SQLite FTS5) is accessible
4. `call_log.db` is accessible
5. `config.toml` is valid TOML
6. Parsers load successfully
7. `git` is available in PATH
8. `.cghignore` exists (optional)
9. `fastmcp` is importable (MCP server dependency)
10. MCP server name (`cgh`, not the legacy name)
11. Windows only: the `cgh` / `cghw` launcher on PATH starts. When it is
    blocked, the report names the likely cause (the Defender attack surface
    reduction rule) and the fix, and `--strict` exits 1. Entries that still
    name a launcher that works are listed with `cgh setup repair`.

---

### `compact`

Vacuum SQLite databases (`fts.db`, `call_log.db`) to reclaim space. Shows before/after sizes. The graph DB (`graph.duckdb` or `graph.db`) is displayed for reference but is not vacuumable via this command.

```
cgh compact [--root DIR]
```

---

### `backend`

Show the graph backend in use, or switch between DuckDB and SQLite by
re-indexing. The pip and uvx installs default to DuckDB; the standalone binary
ships with SQLite only and defaults to it. When a graph outgrows SQLite the
command suggests moving to `uvx cgh`, which bundles DuckDB.

```
cgh backend                 # show the current and available backends
cgh backend duckdb          # switch to DuckDB (reindexes, drops the old file)
cgh backend sqlite          # switch to SQLite
```

Switching reindexes the repo into the new backend and removes the previous
graph file once the new one is written. On a SQLite-only binary, `cgh backend
duckdb` prints how to get a DuckDB-capable build instead of failing.

---

## Advanced

### `add-dir`

Manage extra directories included in the graph. Useful for multi-repo setups (e.g., indexing both `shop-api` and `shop-frontend` together).

```
cgh add-dir [action] [paths...] [--root DIR]
```

| Action | Description |
|--------|-------------|
| `list` (default) | Show configured extra directories |
| `add <paths...>` | Add directory paths to the config |
| `remove <paths...>` | Remove directory paths from the config |
| `<paths...>` | Same as `add <paths...>`: a first argument that is not an action is a path to add |

**Example:**

```bash
cgh add-dir list
cgh add-dir ../shop-frontend ../shop-infra   # same as: cgh add-dir add ...
cgh add-dir remove ../shop-infra
```

After adding, run `cgh index` to include the new directories.

---

### `force-index`

Index specific files or directories that are normally excluded by `.gitignore` or `.git/info/exclude`. Always requires confirmation (unless `--yes`).

```
cgh force-index <paths...> [--yes | -y] [--verbose | -v] [--root DIR]
```

| Flag | Description |
|------|-------------|
| `--yes`, `-y` | Skip confirmation prompt |
| `--verbose`, `-v` | Show details during indexing |

**Example:**

```bash
cgh force-index build/output.py docs/generated/
cgh force-index build/output.py --yes
```

cgh remembers these files. `cgh index` keeps them, even when git or `.cghignore` ignores them, and reads them again when they change. To take one out while it is still on disk, the only way is `cgh reset`, which forgets them all: run `force-index` again for those you want to keep. In a git repository, one that you delete from disk leaves at the next index, full or incremental. It stays while its folder cannot be read. A file forced by a version that did not remember it has to be forced again.

### `plugins`

List installed cgh plugins with their status. Plugins are discovered
through the `cgh` entry point group; anything installed with pip that
exposes it shows up here.

```
cgh plugins [--json] [--root DIR]
```

| Column | Meaning |
|--------|---------|
| `status` | `active`, `disabled` (via `[plugins]` config), `incompatible` (API version mismatch), `broken` (import or registration failed, or a first-party plugin older than this cgh accepts, never imported), `duplicate` |
| `api` | The `CGH_PLUGIN_API` version the plugin declares |
| `surfaces` | What it registered: `parsers`, `scanners`, `mcp`, `cli`, `extensions` |
| `note` | The reason for any non-active status |

**Example:**

```bash
cgh plugins
cgh plugins --json      # machine-readable, for scripts
```

### `findings`

Query the finding store: what scanner plugins know about each file
(`pii.email`, `secret.aws_key`, `confidential`, `summary`, ...).
Federated over subrepos with a `scope` column.

```
cgh findings [FILE] [--key PREFIX] [--severity info|warn|block] [--limit N] [--json] [--root DIR]
```

**Example:**

```bash
cgh findings --key pii.            # every PII finding in the repo
cgh findings src/billing.py       # everything known about one file
cgh findings --severity block     # what the gates would stop
```

### `papercut`

Read and log **papercuts**: the tooling and environment time-sinks that slow a
session down (a wedged process, a held lock, `SERVICE_DISABLED`, a stuck CI job,
a stale token, a flag that misbehaves). A papercut is a knowledge entry of kind
`gotcha` tagged `papercut`, so it is searchable and resurfaces in the resume
bundle. This verb is mainly the human read surface; connected agents record and
read through the knowledge MCP tools, guided by the bundled `cgh-papercuts`
skill that `cgh init` installs.

```
cgh papercut                                   # list this repo's papercuts, newest first
cgh papercut <query>                           # search them
cgh papercut add "<symptom>" --fix "<fix>"     # log one (--project to override the scope)
```

### `check`

Check an action against the rules of this repo's standing instructions, before
doing it. The action is a shell command or a short phrase, French or English.

```
cgh check "git push origin develop"            # a shell command, compound ones included
cgh check "merge PR 12"                        # a short phrase
cgh check "$cmd" --json                        # the check_action payload
cgh check "$cmd" --session-id <id>             # an allow rule that session recorded does not count
cgh check "$cmd" --root <repo>                 # another checkout (default: cwd)
```

A rule is a line in the body of a standing instruction
(`knowledge_record(kind="standing_instruction", ...)`):

```
cgh-rule: <refuse|ask|allow> <verb> [key=glob ...]
```

for instance

```
Never push to an integration branch: every change goes through a pull request.

cgh-rule: refuse git.push branch=main|master|develop
cgh-rule: refuse git.commit on_branch=main|master|develop
cgh-rule: ask git.tag tag=v*
cgh-rule: ask *.publish
cgh-rule: allow git.push branch=feature/*
```

The verb is dotted and may be a glob (`git.*`). Each `key=glob` constrains one
field of the action, with `|` between alternatives; a key the action does not
carry never matches. The rest of the body is the reason, printed with the
verdict. A line that does not parse never rules: `knowledge_record` reports it
in `rule_errors`.

| Verb | Read from | Fields |
|---|---|---|
| `git.push` | `git push ...` | `remote`, `branch` (the destination of each refspec; the current branch when none is named), `force`, `tags`, `delete`, `all` |
| `git.commit` | `git commit ...` | `on_branch`, `amend` |
| `git.tag` | `git tag <name>` (not `-l`, not `-d`) | `tag` |
| `git.branch.delete` | `git branch -d/-D`, `git push --delete` | `branch` |
| `git.reset` | `git reset --hard` | `hard` |
| `git.rebase`, `git.merge`, `git.checkout`, `git.stash` | the matching subcommand | `branch` where one is named |
| `gh.pr.merge` | `gh pr merge ...` | `pr`, `method`, `admin` |
| `gh.pr.create`, `gh.pr.close` | the matching subcommand | `base`, `pr` |
| `gh.release.create` | `gh release create ...` | `tag` |
| `gh.issue.create` | `gh issue create ...` | `repo` |
| `pkg.publish` | `uv publish`, `twine upload`, `npm publish`, `pnpm publish`, `cargo publish` | `tool` |
| `tool.install` | `uv tool install/upgrade`, `pipx install/upgrade` | `tool`, `package` |
| `proc.kill` | `pkill`, `killall` | `pattern` |
| `shell.<program>` | any other command | `args` |

Flags read as `yes` when present (`force=yes`). A compound command (`&&`, `||`,
`;`, `|`, newlines, `bash -c '...'`) is checked segment by segment and the
strictest verdict wins. Commands inside a substitution (`$(...)`, backticks,
`<(...)`), after `eval`, or behind `sudo`, `env`, `xargs`, `timeout`, `nice` and
the like are read too. The phrases understood are "merge PR 12" / "fusionner la
PR 12", "tag v0.22.0", "push to develop" / "pousser sur develop", "release
v0.22.0" and "commit on main". The branch is read with one
`git rev-parse --abbrev-ref HEAD`, given two seconds; when it cannot be read the
field is absent and a rule constraining it does not match. An `allow` rule does
not clear such an action either when a `refuse` or `ask` rule constrains the
field that could not be read (the branch of `git push --all`, of a push from a
directory outside the checkout): the answer is then "no rule", not `allowed`.

| Exit code | Verdict |
|---|---|
| 0 | `allowed`: an `allow` rule matches, and nothing refuses or asks |
| 2 | `refused`: a `refuse` rule matches |
| 3 | `ask`: an `ask` rule matches |
| 4 | no rule covers the action, or cgh could not read it (`--json` carries `recognised`) |
| 1 | error: no cgh store here, or the store cannot be read |

Exit 0 is reserved for a matching `allow` rule, so `cgh check "$cmd" && $cmd`
never runs a command the store was silent about. A `refuse` beats an `ask`,
which beats an `allow`: to carve an exception out of a refusal, narrow or
supersede the refusing rule. Rules come from this checkout's own store only,
never from a shared store or a federated subrepo, and a superseded instruction
no longer rules. No model is called.

This is a reminder for an agent acting in good faith, not a sandbox: a command
phrased in a way cgh does not recognise is not covered, and the agent's own
permission rules remain the enforcement layer.

### `artifact`

A read-through cache for files cgh cannot parse into the graph: images, and
legacy or OpenDocument office files (doc, xls, ppt, odt, ods, odp, rtf, epub).
PDF, docx, xlsx, pptx and csv are parsed into sections and need no cache.
Opening an opaque file costs vision or extractor tokens, so the finding
is saved once and recalled after. A summary is a knowledge entry of kind `note`
tagged `artifact`, with the file's SHA-256 in the body, so `recall` can tell a
still-accurate summary from one whose file has changed. The Read pre-hook
surfaces a saved summary automatically before an agent re-opens the file; this
verb is the human and external-agent surface.

```
cgh artifact                                    # list saved summaries in this repo
cgh artifact recall <path>                      # show the summary and whether it is still fresh
cgh artifact note <path> --summary "<what it holds>"   # save one (hashes the file)
```

Connected agents record and read through the knowledge MCP tools
(`knowledge_record(..., kind="note", tags="artifact", file_refs=[path])`),
guided by the bundled `cgh-artifacts` skill that `cgh init` installs.

### `decide`

Ask the knowledge store what was decided before on a question. The answer is
the best earlier decision, quoted, with the evidence for and against it. No
model is called: the recommendation is a recorded entry, not a generated text.

```
cgh decide "<question>" [--root PATH] [--namespace NAME] [--limit N] [--json]
```

The text output gives the recommendation (or `No recommendation.`), the
confidence and its basis, then three lists:

- **Supporting**: the local precedents in rank order. A standing instruction
  comes first, then entries whose outcome is `preferred`, `useful`, unrated,
  and `contested` last. An entry that barely matches the question never heads
  the list.
- **Against**: dead ends and corrected entries, with the note of the last
  verdict. They are never recommended and always shown.
- **Untrusted**: hits from the shared stores, written by another repo or
  session. They are never recommended and never raise the confidence.

Confidence is `high` when the best precedent matches the question well and is
a standing instruction or has a `preferred` or `useful` outcome, with no rival
of equal standing; `medium` when it has a rival, was never rated, or matches
less well but proved useful; `low` otherwise, and `none` when nothing was
found. A recommendation is given only at `high` or `medium`. Below that the
command says what to record once the question is settled.

Only decisions, standing instructions, patterns, gotchas and style rules count
as precedents; notes, glossary entries and session digests do not.

`--namespace` reads one store only: a local facet (`repo`, `ticket:<id>`) or a
shared store name. `--limit` caps each evidence list (5 by default). `--json`
prints the payload of the `decide` MCP tool. The command opens the store
directly, so no server needs to run. Exit code 0 whenever the lookup ran,
whatever the confidence; 1 on error.

After acting on a recommendation, record whether it held with
`cgh knowledge outcome useful|dead_end|corrected --id N`: the next `decide`
ranks on it.

### `knowledge`

Carries a per-ticket worktree's learnings into its main checkout, so they
outlive the worktree. Run it at merge, before the worktree is removed. It is
safe while the main checkout's owner is running: the knowledge store is
SQLite in WAL mode, not the locked graph.

```
cgh knowledge promote --to <checkout> [--from <worktree>] [--pr repo#N] \
    [--kinds a,b] [--no-notes] [--since EPOCH] [--archive DIR] [--dry-run] [--json] \
    [--branch B] [--commit SHA] [--session ID]
```

| Flag | Description |
|------|-------------|
| `--to` | Target checkout; must hold a `.cgh/` store |
| `--from` | Source worktree (default: a `--root` given before the command, else the current directory) |
| `--pr` | Pull request stored on each promoted entry, e.g. `shop-api#2142` |
| `--kinds` | Exact kinds to promote (default: decision, gotcha, pattern, style, glossary, standing_instruction, and plain notes) |
| `--no-notes` | Leave plain notes out of the default kinds |
| `--since` | Only entries recorded at or after this epoch timestamp (default: all) |
| `--archive DIR` | First write every row of the source store, digests and superseded entries included, to `DIR/knowledge-<branch>-<time>.jsonl` |
| `--dry-run` | Report the outcome without writing to the target |
| `--json` | Print the counts and one line per entry as JSON |
| `--branch`, `--commit`, `--session` | Provenance overrides; branch and commit default to `--from`'s git state |

What moves: live, repo-scoped entries of the wanted kinds. Session digests,
checkpoints and superseded entries stay behind. For each entry:

- the same kind, title and body already in the target, even superseded there:
  skipped as a duplicate, so a re-run adds nothing and never brings back an
  entry the main checkout has replaced;
- an entry that replaced older ones on the branch (`supersedes`) whose copies
  are live in the target: inserted, and those copies are superseded by it;
- anything else: inserted.

Each promoted entry keeps its original timestamp and records its branch,
commit, pull request, source worktree, id in the source store and promotion
time. `knowledge_list(entry_id=...)` and `knowledge_search` return these under
`provenance`; a `knowledge_list` brief marks the entry `promoted`.
Outcomes are not promoted: they stay in the store they were recorded in.

Outcomes record whether relying on an entry, or on some files, worked. They
are what the `knowledge_outcome` MCP tool writes, from the shell:

```
cgh knowledge outcome useful|dead_end|corrected [--id N | --query Q] \
    [--file PATH ...] [--note TEXT] [--corrected-by N] [--json]
cgh knowledge outcomes [--limit N] [--json]
```

`outcome` needs an entry (`--id`, or `--query` for the best search hit), one
or more `--file`, or both; `corrected` needs an entry and takes the id of the
entry that fixed it. `outcomes` lists the rated entries and files with their
status (`preferred`, `useful`, `contested`, `dead_end`, `corrected`, `faded`),
decayed score and verdict counts. Verdicts fade with a half-life set by
`[cgh] knowledge_half_life_days` (30 days by default).

#### `knowledge gc`

List the entries nobody uses: never rated useful, and not recalled for a
while. They are the candidates to forget, or to merge into a newer entry.

```
cgh knowledge gc [--days N] [--limit N] [--json]
```

A recall is a `knowledge_search` answer that served the entry with a high or
medium confidence, or a read of the entry with `knowledge_list(entry_id=...)`.
Each one adds to the entry's recall count and moves its last recall time; a
weak (low confidence) hit, a shared-store hit and a plain listing do not
count. The counters live in their own `knowledge_usage` table (entry id,
count, last recall time, never the query) and stay in the store they were
counted in: export, import and promotion leave them behind.

An entry is listed when it was last recalled more than `--days` ago (90 by
default), or was never recalled and was recorded more than `--days` ago. The
stalest come first, with the idle time, the recall count and the outcome
status when one is on record. Left out on purpose: standing instructions and
glossary entries, session digests and checkpoints, superseded entries, and
entries with a `useful` or `dead_end` verdict (a false trail is kept so nobody
pays for it twice). The command deletes nothing: forget an entry with the
`knowledge_forget` MCP tool, or merge it with `knowledge_record(supersedes=N)`.

With `[cgh] knowledge_recency_half_life_days` set, a recall also restarts the
entry's age clock for search ranking: a note searches keep serving does not
fade, one nobody recalls fades from its origin.

#### `knowledge export` / `knowledge import`

Copy a filtered knowledge store from one checkout to another, from the shell,
without MCP.

```
cgh knowledge export [--root R] [--before TIME | --before-commit REV] \
    [--exclude-tag GLOB ...] [--kinds a,b] [--include-digests | --no-include-digests]
cgh knowledge import [--root R] [FILE | -] [--json]
```

`export` writes JSON Lines to stdout, one row per line with every column
(provenance included) plus a `record` field: `knowledge` for an entry,
`outcome` for an outcome. It reads the store read-only, so it works while the
source's owner runs.

| Flag | Description |
|------|-------------|
| `--root` | Store to read (default: the current checkout) |
| `--before TIME` | Keep entries whose `ts` is strictly before TIME, an epoch or an ISO date (UTC when no zone) |
| `--before-commit REV` | Same, at REV's committer date, resolved in `--root` |
| `--exclude-tag GLOB` | Drop entries with a tag matching GLOB (repeatable). Tags are split on commas and spaces. Provenance matches as pseudo-tags: `pr:<source_pr>`, `branch:<source_branch>`, `commit:<source_commit>`, `session:<source_session>` |
| `--kinds` | Keep only these kinds |
| `--no-include-digests` | Drop session digests and checkpoints (tagged `session-digest`, `auto-checkpoint` or `auto-digest`, or a note carrying a session id) |

Session digests and checkpoints are ordinary rows of the knowledge table, so
every filter applies to them. `ts` is when an entry entered this store: for a
promoted entry that is the promotion time, not the original `origin_ts`, so
`--before` errs on the side of dropping. A supersede link to a dropped entry is
cleared, since the older entry was still live at that time. An outcome is
kept when its own `ts` passes and the entry it rates was kept.

`import` inserts the rows with new ids and keeps `ts` and provenance. An entry
whose kind, title and body already exist in the target is skipped, so a re-run
adds nothing; supersede links and outcome targets are remapped. The full-text
index follows through the table's triggers. It refuses while an owner runs on
the target (`cgh stop --root R` first).

Other inputs of `resume` are not part of the store and need no copy: open
plans come from the agent's own plan files, and file summaries are findings
that `cgh init` recomputes against the checkout's files.

Seeding a replay worktree with what the main checkout knew before a ticket,
minus what its own PR promoted:

```
cgh init --root "$WT"            # full index, no --from
cgh stop --root "$WT"            # if a hook spawned an owner
cgh knowledge export --root "$MAIN" --before-commit "$PARENT_SHA" \
    --exclude-tag 'pr:*#2488' --exclude-tag 'branch:fix/2488*' \
  | cgh knowledge import --root "$WT"
```

### `guard`

Deprecated. cgh stopped guarding agent file access in 0.15.0; use your
agent's own permission rules (for example `permissions.deny` in Claude
Code settings) to keep files out of reach.

```
cgh guard [status|sync] [--remove-rules] [--root DIR]
```

Both actions do the same thing: print the deprecation note and remove
the guard hook entries an older cgh wrote into the Claude Code, Gemini
CLI and Codex configs (they do nothing any more). The `Read()` deny rules
it recorded in `.cgh/guard_denies.json` and its managed block in
`.bobignore` still keep files from your agent, so they are kept and
counted. `--remove-rules` removes exactly those, and the sidecar.
Entries you wrote yourself are never touched. `cgh init` and `cgh setup`
run the same cleanup without `--remove-rules`.

### `memory`

Shared memory hygiene. cgh's knowledge store is the canonical
cross-agent memory (standing instructions, session digests, learnings);
this command keeps it dense instead of noisy.

```
cgh memory review [--days N] [--root DIR]
```

Lists entries older than the window (default 90 days) so a human, or an
agent asked to tidy, can prune with the `knowledge_forget` MCP tool or
supersede them with fresh entries.

---

### `examples`

List runnable examples bundled inside the installed packages, or install
one locally to modify. Examples ship as package data, so this works with
no git checkout and no network. Each plugin can bundle its own.

```
cgh examples [list]
cgh examples install <name> [--dest DIR] [--package PKG] [--force]
```

**Example:**

```bash
cgh examples                                # name + description + source
cgh examples install pdf-to-vision          # copy it into ./pdf-to-vision
cgh examples install starter-config --dest .
```
