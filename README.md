<p align="center">
  <a href="https://pypi.org/project/cgh/"><img src="https://img.shields.io/pypi/v/cgh?color=3775A9&label=PyPI" alt="PyPI version"></a>
  <a href="https://pypi.org/project/cgh/"><img src="https://img.shields.io/pypi/pyversions/cgh" alt="Python versions"></a>
  <a href="https://www.npmjs.com/package/@altikva/cgh"><img src="https://img.shields.io/npm/v/%40altikva%2Fcgh?color=CB3837&label=npx" alt="npx"></a>
  <a href="https://github.com/altikva/cgh/actions/workflows/ci.yml"><img src="https://github.com/altikva/cgh/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-3DA639" alt="License: Apache-2.0"></a>
</p>

**cgh, the context graph hub: the project memory of your coding agents.**

<p align="center">
  <img src="https://raw.githubusercontent.com/altikva/cgh/develop/assets/img/cgh-graph.png" alt="cgh graph in the browser: the files of the cgh repo as colored dots, linked by their imports, with panels to group, filter and search" width="880">
</p>
<p align="center"><sub>The cgh repo drawn by <code>cgh graph</code>, tests and files without imports hidden. Each dot is a file, each line an import.</sub></p>

A coding agent finds its way through a project by opening files, one after the other. When the session ends, most of what it learned goes with it, and the next one starts over.

cgh gives the agent a map and a logbook. The map is a graph of your code and docs: the agent asks where something is or who calls it, and gets the exact `file:line`. The logbook keeps decisions, gotchas and session digests, so the next session picks up where the last one stopped.

```bash
pip install cgh && cgh init   # index the repo and wire your agent
cgh graph                     # open the graph in your browser
```

cgh is not a coding agent. It is an MCP server and a CLI that the agent you already use plugs into: Claude Code, Codex, Cursor, Gemini or IBM Bob.

- **A code and document graph.** Files, functions, classes, calls, imports, Terraform resources and Markdown sections are indexed locally. The agent reads the lines it needs instead of whole files. Sibling repos can be federated into one view.
- **Shared project memory.** Each entry can say where it came from: the session, the files, the ticket. One promoted to another repo also carries its branch, commit and PR. Every connected agent reads the same store. It survives a `/clear` or a compaction, and it can be exported to another repo.
- **Gates on what leaves the machine.** Scanner findings (PII, secrets, confidentiality labels) are recorded in the graph, and plugins check them before a file goes to a cloud model.

On code questions, agents take 18 to 40% fewer turns. On a whole ticket the bill stays the same. Both are [measured below](#why-cgh-the-measured-gains).

---

## See your code as a graph

`cgh graph` opens the whole repo in your browser, as files and imports, functions and calls, or docs and sections. Color it by folder, language or role, hide what you don't need, and search for a name. The page is a single HTML file with no network call, so it works offline.

Double-click a node to keep only its neighborhood. Here is one function, with the 14 that call it and the 3 it calls. Those 14 are where to look before you change it:

<p align="center">
  <img src="https://raw.githubusercontent.com/altikva/cgh/develop/assets/img/cgh-graph-function.png" alt="The neighborhood of is_owner_alive in cgh graph: fourteen callers and three callees around it, listed with their files in a side panel" width="880">
</p>

| Command | What you get |
|---|---|
| `cgh graph` | the whole repo, interactive |
| `cgh graph --html graph.html` | the same page, saved to share |
| `cgh callers is_owner_alive` | the callers as a tree in the terminal, with `file:line` |
| `cgh export --out graph.graphml` | the graph for Gephi, yEd or Cytoscape (run `cgh stop` first if an agent is connected) |

The function view keeps the 400 most connected functions by default, so a large repo can hide some callers. Raise it with `--max-symbols` (the image above shows them all). `cgh callers` and your agent always query the full graph.

---

## Why cgh: the measured gains

<p align="center">
  <img src="https://raw.githubusercontent.com/altikva/cgh/main/assets/img/cgh-hero.svg" alt="cgh vs grep: 203x less context pulled for the same answer, from real benchmark data (flask, callers of url_for)" width="820">
</p>

cgh answers code questions from the graph, returning exact `file:line`, instead of the agent reading whole files or grepping. Two benchmarks measure what that buys, at two scales. Both compare cost only across runs that every arm got right, so a cheap wrong answer never reads as a saving.

**Per code question: fewer turns, fewer tokens.** A two-arm benchmark asks the same navigation questions (where is X defined, who calls Y, what breaks if Z changes) twice against the same repo, once with cgh and once with Read/Grep only, over five runs of 5 to 8 tasks:

| | with cgh, against Read/Grep only |
|---|---|
| turns | 18 to 40% fewer |
| wall time | 19 to 36% faster |
| billed tokens, cache included | 12 to 31% fewer in four runs, 5% more in one |
| non-cached tokens (input and output, under 1% of the bill) | 33 to 61% fewer |
| correct answers | unchanged (all correct in both arms) |

The gap is widest on multi-file questions, where a graph beats text search. For "what breaks if I change `_backend`?", the agent has to follow call edges across a module:

| | turns | non-cached tokens |
|---|---|---|
| Read / Grep | 13 | 2607 |
| cgh | 6 | 886 |

That question is one command:

<p align="center">
  <img src="https://raw.githubusercontent.com/altikva/cgh/main/assets/img/cgh-callers.svg" alt="cgh callers: the call graph of resolve_import rendered as a tree with exact file and line" width="820">
</p>

**Per ticket: the same bill, a faster agent.** A second benchmark replays already-merged tickets (API, front end, a Python service) from their parent commit: 78 runs, up to three per ticket and setup, judged blind against the merged pull request, with CI required. There, navigation is a small part of the work, and the per-question saving does not show in dollars:

| | Claude Code alone, cgh as installed, cgh with a full ticket setup |
|---|---|
| cost per ticket, every token type priced | the same: all three within x0.96 to x1.04 of each other |
| quality (blind judge, CI, the merged PR's own tests) | the same, within the run-to-run noise |
| wall time | about 2x faster with the full ticket setup, which hands the agent the file locations at the start and routes its searches to cgh. That setup is not yet part of `cgh init` |

So cgh makes finding code cheaper and quicker, and with the full ticket setup a ticket quicker, but not cheaper. Large token savings claimed for code graphs measure a single question against reading raw files, not a full piece of work.

**Delegating writes.** The [`cgh-codegen`](plugins/cgh-codegen) plugin does the same for writes: predictable, pattern-following code (tests, stubs, config, boilerplate) is handed to a cheap or local model that mirrors an existing file, and the reference never enters the primary model's context. cgh picks the file to mirror from the graph, so selecting it costs zero model tokens.

| task | reference size | primary-model tokens (without -> with) |
|---|---|---|
| generate an auth-stripping test suite | 108KB test file | ~27,980 -> ~100 (99.6%) |
| generate a `models.pyi` type stub | 41KB module | ~14,000 -> ~100 (99.3%) |

**Per task, what the agent does instead of reading files:**

| Task | Without cgh | With cgh |
|------|-------------|----------|
| Find where `process_data` is defined | Read 3-5 files (~2,000 tokens) | `symbol_lookup` (< 50 tokens) |
| Find all callers of `save_record` | Read every candidate file | `find_callers` (< 50 tokens) |
| Understand blast radius of `utils.py` | Read imports manually | `file_summary` lists its importers (2 KB at most) |
| Find docs about reconciliation | Read all `.md` files | `search_docs` (< 50 tokens) |
| Build context for a task | 5-10 file reads (~5,000 tokens) | `context_for_task` (< 200 tokens) |

**What this is not.** The billed cost, once the model's prompt cache is counted, is roughly a wash on the read side: the cache dominates the invoice, so fewer turns do not cut it much. cgh's gain there is a smaller working context and fewer turns, not a smaller bill. On a trivial one-file edit cgh adds nothing. Run-to-run variance is real (around 20%), so read these as ratios over a task set rather than a single guaranteed number.

---

## Install

```bash
pip install cgh                 # or: pipx install cgh / uv tool install cgh
pip install "cgh[docs]"         # parse pdf, docx, xlsx and pptx
pip install "cgh[full]"         # docs, plugins, extra language parsers, precise Python calls
```

`cgh[plugins]` and `cgh[full]` bring cgh-codegen and cgh-bugreport. CSV
parsing is built in; pdf, Word, Excel and PowerPoint parsing is opt-in with
`cgh[docs]` (it pulls the Office and pdf readers and their native wheels,
kept out of the core so a minimal install stays lean). Without the extra,
those files are skipped with a one-line hint.
cgh-pii (on-demand secret scanning, PII redaction) and cgh-vision (image
understanding) install by name; see [docs/PLUGINS.md](docs/PLUGINS.md).

Upgrading from 0.14 or older? Read
[docs/UPGRADING-0.15.md](docs/UPGRADING-0.15.md) first: cgh no longer blocks
agent file access, the default plugin set is smaller, and the upgrade
command needs `-U`.

No Python? Run the standalone binary through npm, or download it from the
[latest release](https://github.com/altikva/cgh/releases/latest):

```bash
npx @altikva/cgh serve          # fetches the binary for your OS, verifies it, runs it
npx @altikva/cgh --egress serve # the egress build, with the model-calling plugins
```

The binary uses the SQLite backend; `uvx cgh` bundles DuckDB and every plugin.
One-line installers for macOS, Linux, WSL, Git Bash and Windows PowerShell, corporate mirror
settings, optional extras and the `cgh: command not found` fix are in
**[docs/INSTALL.md](docs/INSTALL.md)**. Python 3.11 through 3.14.

**Windows and Microsoft Defender.** pip and uv generate an unsigned `cgh.exe`
launcher, which the attack surface reduction rule "Block executable files from
running unless they meet a prevalence, age, or trusted list criterion" blocks.
On Windows cgh therefore starts its MCP server and hooks through the
interpreter (`python.exe -P -m cgh`, absolute path), never through the
launcher. If a repo was set up before, run `python -m cgh setup repair`, and
`python -m cgh doctor` to see whether the launcher is blocked. Details in
[docs/INSTALL.md](docs/INSTALL.md#windows-cghexe-blocked-by-microsoft-defender).

## Quick start

```bash
# 1. Initialize (interactive wizard)
cgh init

# 2. Build the graph
cgh index

# 3. Check what was indexed
cgh stats

# 4. Look at the graph
cgh graph

# 5. Start the MCP server for your AI tool
cgh serve --watch --reindex
```

Run `cgh` alone to see every command:

<p align="center">
  <img src="https://raw.githubusercontent.com/altikva/cgh/main/assets/img/cgh-cli.svg" alt="The cgh CLI landing screen: banner, command list, and examples" width="820">
</p>

`cgh status` tells you what the graph holds and whether it still matches the working tree:

<p align="center">
  <img src="https://raw.githubusercontent.com/altikva/cgh/main/assets/img/cgh-status.svg" alt="cgh status: backend, owner, scan freshness, import coverage and file count" width="820">
</p>

## How it works

```
AI Assistant (Claude / Cursor / Codex / Gemini / IBM Bob)
    |  symbol_lookup("process_data")
    |  search_docs("reconciliation")
    |  context_for_task("fix auth bug")
    v
MCP server (cgh)                <-- stdio, no network
    |  SQL graph query + BM25 FTS
    v
DuckDB graph DB (.cgh/graph.duckdb)   <-- embedded, file-based
SQLite FTS5 (.cgh/fts.db)       <-- BM25 full-text search
    |  indexed from
    v
Your source files (.py / .ts / .java / .go / .rs / .vue / .tf / .md)
    ^
File watcher (watchdog)         <-- live incremental updates on save
```

Instead of reading `services.py` (800 tokens) to find where `verify_token` is defined, your AI calls `symbol_lookup("verify_token")` and gets back the file, the line range, the kind and the docstring, then reads only those lines.

## Languages

Six languages get a full symbol graph, functions and classes and the calls
between them, with their imports resolved into `File -> File` edges:

| | | imports resolved |
|---|---|---|
| Python | `.py .pyw` | yes |
| TypeScript, JavaScript | `.ts .tsx .js .jsx .mjs .cjs` | yes |
| Java | `.java` | yes |
| Go | `.go` | yes |
| Rust | `.rs` | yes |
| Vue SFC | `.vue` | yes |

C# and Ruby parse too, behind `pip install "cgh[langs]"`.

Alongside them, Markdown becomes a heading tree with its links and code
references, Terraform yields resources, variables and outputs, and JSON,
TOML, YAML and SQL expose their structure as sections. Every one of them is
searchable and reachable from the graph.

Documents are read out of the box, no plugin needed: PDF pages, Word
headings and tables, Excel sheets, PowerPoint slides with their speaker
notes, and CSV / TSV summaries (header, size, first rows) all land in the
index as sections, so `search_docs` and `cgh search --text` find what is
inside them. Big files stay cheap: the size cap applies first and each
format bounds its own work (see [docs/PARSERS.md](docs/PARSERS.md)).

---

## Documentation

| Guide | What it covers |
|---|---|
| [Install](docs/INSTALL.md) | one-line installers, extras, corporate mirrors, PATH |
| [Upgrading to 0.15](docs/UPGRADING-0.15.md) | what changed for your agent, the upgrade command, old findings, rollback |
| [Upgrading to 0.16](docs/UPGRADING-0.16.md) | the one-time re-parse, what refuses until then, federation and seeds, removed plugins, rollback |
| [Upgrading to 0.22](docs/UPGRADING-0.22.md) | bringing the rules, skills and blocks cgh installed in a repo up to date |
| [CLI reference](docs/CLI_REFERENCE.md) | every verb and flag |
| [Configuration](docs/CONFIGURATION.md) | `config.toml`, environment variables, `.cghignore` |
| [MCP tools](docs/MCP_TOOLS.md) | the tools your agent calls, by category |
| [Integrations](docs/INTEGRATIONS.md) | Claude Code, Cursor, Codex, Gemini, IBM Bob |
| [Federation](docs/FEDERATION.md) | one parent repo querying its sub-repos read-only |
| [Session memory](docs/MEMORY.md) | knowledge and plans that survive a context clear |
| [Security](docs/SECURITY.md) | what can leave the machine, findings, the egress gate, the MCP auth key |
| [Plugins](docs/PLUGINS.md) | installing them, disabling them, writing one |
| [Parsers](docs/PARSERS.md) | the parser interface and how to add a language |
| [Graph schema](docs/SCHEMA.md) | the nodes and edges the index holds |
| [Embedding (SDK)](docs/EMBEDDING.md) | using cgh as a library |

---

## Limitations

- **CALLS resolution is name-based by default, guided by imports.** For Python and TS/JS a call follows its shape: a same-file definition wins, then the file an import names (`from lib import f`, `import * as m`), `self.f()` the class and its bases, `obj.f()` on a local or attribute whose class is known (built, annotated or returned by an annotated factory) that class, and `obj.f()` on an object of unknown type only the few methods of that name (or one in a file the caller imports). Calls into third-party modules and from production code into test files get no edge. Other languages link to a same-file function of that name, else to every function with that name outside test files. Cross-file edges stay best-effort: without types, `obj.f()` can miss its target or pick a look-alike. For Python you can opt into precise resolution with `pip install cgh[lsp]` and `precise_calls = true` (jedi-backed).
- **Terraform is read file by file, not evaluated.** Blocks, references, module inputs and `moved`/`import`/`removed` are parsed with a real HCL grammar, but nothing is planned: `count`/`for_each` instances, dynamic blocks and computed addresses stay unexpanded, and a remote module is only read when `[terraform] module_sources` maps it to a local checkout.
- **Imports resolve to files in your repo, never to dependencies.** Python, JS/TS, Vue, Java, Go and Rust each map an import onto the file it names, following that language's own layout rules. Anything outside the repo stays unresolved on purpose: the standard library, a Go module you do not own, an external crate or npm package gets no node and no edge, because inventing one would be a lie about your code. Cross-repo edges are not inferred either, each federated scope is canonical for its own files.
- **Markdown code refs are heuristic.** PascalCase and snake_case patterns are matched, so a ref can be a false positive.
- **Large repos take minutes to index.** Incremental updates stay fast (well under a second per changed file), and a pull or merge reindexes only the changed files via the git hooks.

---

## License

Licensed under the [Apache License, Version 2.0](./LICENSE), from version 0.19 on. That covers cgh itself, the first-party plugins under `plugins/`, the SDK and the npx wrapper. Copyright 2026 ALTIKVA; see [NOTICE](./NOTICE).


Versions 0.18.x and earlier were published under MIT and CC BY-NC-SA 4.0 and keep that license.
