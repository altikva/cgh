# Changelog

All notable changes to **cgh** are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project
uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

The Python import name is `cgh`; the PyPI package and CLI are `cgh`.

## [Unreleased]

### Removed
- **17 MCP tools that agents did not use.** Over eight months and 47 projects,
  10 tools made 95 % of the agent calls and 39 made none. What to use instead:
  - `impact_of`: `cgh impact`, or `impact_report(files)`.
  - `path_between`, `subgraph`: `find_callers` and `find_callees`, one hop at a
    time.
  - `import_cycles`, `hotspots`: `cgh report`, or `architecture_report`.
  - `untested`: `tests_for(path)`, one file at a time.
  - `graph_stats`: `cgh stats`, or `live_graph_stats`.
  - `doc_refs`: `search_docs`.
  - `plan_search`, `plan_list`: `context_for_task`, which still points at the
    matching plans.
  - `plan_rescan`, `memory_rescan`: nothing to call, the stores refresh on their
    own.
  - `force_index`, `fetch_and_index`, `search_fetched`: `cgh force-index` and
    `cgh fetch`.
  - `who_knows`: `git shortlog`.
  - `find_dead_code` has no replacement. It listed too many functions that are
    called in ways the graph cannot see.
- **Six more tools are now part of another one.** `compact_session` is
  `checkpoint(tags=, file_refs=)`, `index_changed_files` is
  `incremental_reindex(since=)`, `knowledge_diagnose` is
  `knowledge_search(symptom=)`, `memory_list` is `memory_search()` without a
  query, `imports_of` is `file_summary(imports=True)`, and `call_stats` is
  `cgh stats`.
- **For this version, a call to a removed tool answers with what replaces it.**
  It does nothing else, except `compact_session`, which still saves its text. No
  list shows these names: a client may refuse one before cgh gets it (#683).

### Changed
- **An index with much to do builds the graph again instead of editing it.** After
  an upgrade that reads every file again, mongoose takes 4 s instead of 79, and
  hugo 4 s instead of more than two minutes. So does a branch switch, a pull or a
  commit that changes many files: 400 files of hugo take 4 s instead of 64. The
  graph in use answers until the new one takes its place, in one step, and it
  stays when the build fails. With a plugin that scans files or `precise_calls`,
  changed files are still indexed one by one.
- **A search over several linked repos asks them at the same time**, instead of
  one after the other.
- **The first index uses several cores.** The files are shared between up to eight
  processes, then the calls are linked by them too. On 4 cores mongoose takes 5 s
  instead of 12, undici 4.4 s instead of 16 and hugo 5 s instead of 13, and the
  graph is the same, row for row. This is for DuckDB and SQLite graphs, with
  plugins and `precise_calls` too. Small repos still use one process. Each process
  takes about 200 MB while it runs, and `CGH_INDEX_WORKERS=1` keeps to one.
- **An index after a change of one file, or of none, is faster.** The files that
  did not change are told apart with one query instead of one each: 0.2 s instead
  of 0.8 s on mongoose (738 files), plus the start of the command. A changed file
  keeps the calls other files make to what stayed the same in it, and cgh looks
  again only for the calls to what was added, removed or renamed. The server also
  remembers what the last 200 files declare (about 15 MB), so from the second edit
  on, a file is indexed in 0.16 s instead of 0.30 s on mongoose.
- **The first index is up to three times faster.** Calls are linked once every
  file is read, instead of again for each file that defines a name, and a Go
  import is looked up once per package. hugo (1,131 files) takes 8 s instead of
  26 s, caddy 3 s instead of 9 s, and the graph is the same. JavaScript repos
  gain less: vue-core goes from 7 s to 4.5 s. This is for DuckDB, the default;
  a SQLite graph is still linked file by file.
- **Search by meaning takes less than half the memory.** 320 MB instead of about
  790, and 350 MB instead of 1.1 GB when the model loads. Most of the model is a
  table with one row per word piece: it now stays on disk, and a search reads the
  rows it needs. The notes found are the same, and the model on your machine is
  used as it is. When its file or its tokenizer cannot be read that way, it is
  loaded whole as before, and `.cgh/owner.log` says which one and why.
- **Notes are searched by meaning as soon as the model is on the machine.** It no
  longer takes `CGH_KNOWLEDGE_SEMANTIC=on`. cgh still never downloads the model:
  without it, answers are unchanged. With it, the first search starts a process
  that takes about 320 MB until ten minutes pass without a search.
  `CGH_KNOWLEDGE_SEMANTIC=off` keeps the search by words.
- **Search by meaning finds more notes and brings fewer wrong ones.**
  `knowledge_search` now uses IBM's
  `granite-embedding-107m-multilingual`. On 80 invented questions kept aside to
  judge it, the right note was found for 55, against 39 with the former model.
  The model runs in a process that ends after ten minutes without a search, so
  the server no longer keeps its memory. **If you had it on**,
  download the new model (see "Search by meaning" in docs/MEMORY.md): until
  then notes are searched by words, and the log says so. `on` now means 0.64, and
  a threshold of your own has to be chosen again.
- **`resume` is no longer asked for at every session start.** With no standing
  instruction and no known dead end in the store, the header now says to call it
  only to continue earlier work, except right after a compaction. In a trial, all
  12 sessions called it and had already read the note they needed. The text
  installed in a repo changes at its next `cgh setup`.
- **A new session sees the titles of the repo's notes.** The session start header
  only gave counts of instructions and digests, and said nothing of a decision
  recorded earlier, so an agent had no reason to look for it. It now lists up to
  ten titles (standing instructions, decisions, styles, patterns, gotchas),
  about 1 KB at most. The kinds take turns, so many instructions do not hide
  a decision. A note marked as a dead end or corrected is left out.
- **Agents see 35 tools instead of 68.** 45 stay registered. Ten of them serve
  the command line or a person more than an agent (`architecture_report`,
  `communities`, `impact_report`, `indexed_files`, `live_graph_stats`,
  `packages`, `pr_overlap`, `rationale`, `shared_types`, `visualize_graph`).
  They are left out of the list an agent gets and still answer a script or a `cgh` command.
  Name one in `[tools] extra`, or set `expose = "all"`, to list it.
- **Claude Code loads 19 tools upfront.** `semantic_search`, `find_callees`,
  `domain_map` and `tests_for` are found through tool search when needed.
- **`context_for_task` says when it left something out.** With a `session_id`, it
  hides what it already gave the session, and it did so silently. The answer now
  carries `hidden`, the count, and names `session_reset`. After a compaction,
  the SessionStart hook resets the session by itself: the agent no longer has
  that content, so it must be able to get it again.
- **The first index is 5 to 7 times faster on DuckDB.** Indexing issues dozens
  of small statements per file, and DuckDB spends about a millisecond planning
  each one. A first index now builds the graph in a temporary SQLite database
  and copies it over in one transaction, with the same rows. Later indexes
  write to DuckDB directly, as before. Stopping a first index with Ctrl-C keeps
  what it indexed; a killed process now starts over.
- **cgh takes less room in every session.** Claude Code loads the 24 core tools
  upfront, and their descriptions explained every field of every answer. They
  now say when to use the tool and what to do with the answer: 22,400
  characters down to 8,400. The detail moved to `docs/MCP_TOOLS.md`. The server
  instructions go from 3,000 to 1,650 characters, so older Claude Code versions,
  which cut them at 2,048, read them whole. In all, cgh
  adds 30,200 characters to the first request of a session instead of 46,300. No
  tool, argument or answer changed.
- **With hook answers on, a source file over 12 KB is answered with its
  outline.** A full Read of a source file of 12 to 32 KB used to get the outline
  beside the whole file, so the agent paid for both. It is now denied with the
  outline, as past 32 KB, when cgh has one; repeating the same Read lets it
  through. Over the pinned bench repos, the outline and one symbol weigh a
  tenth of such a file. Files without an outline keep the 32 KB limit, and
  nothing changes with answers off, the default (#478).
- **`recorded` in `knowledge_list` is now the date a note was first written.**
  For a note promoted or shared from another checkout it gave the date of the
  copy, so an old note shared yesterday looked new.
- **`[tools] expose = "auto"` shows every agent tool to `claude-code` only.** Any
  client with "claude" in its name got them, with or without a tool search. Set
  `expose = "all"` to show them to another client (#683).
- **`resume` says again to continue only from your own session** (`own` is
  true), and `last_session` lists the session's earlier digests with their id
  and date. With `scope="all"`, notes of other repos are dated too (#683).

### Added
- **`cgh index --from <checkout>` starts a checkout with the index of another
  one, and nothing else.** `cgh init --from` also copies the notes, the call
  log, memory, plans, fetched pages and settings, and sets up the agents. The new
  option brings the graph and the symbols, reindexes the files that differ, and
  writes only in `.cgh/`. What the checkout already had stays, and the source is
  not changed. On 1,500 invented files it takes 0.9 s instead of 4.2 s, and 1.4 s
  instead of 14.8 s with SQLite. The gain is on the start: the first plain
  `cgh index` after it reads every file of a new worktree again. See
  "index --from" in docs/CLI_REFERENCE.md (#652).
- **`cgh setup refresh` updates the texts cgh installed in a repo, and nothing
  else.** The rules, skills and blocks of `AGENTS.md`, `GEMINI.md` and
  `CLAUDE.md` stayed as they were after an upgrade, and could name tools that no
  longer exist. `cgh setup <agent>` updates them but also writes the MCP config,
  the hooks and the permissions, and overwrites an edited skill. The new command
  creates no file. It replaces a text only when a released cgh wrote it, and
  keeps and names one you edited. `--dry-run` writes nothing and exits 1 when
  there is something to update. `cgh doctor` now checks these texts for every
  agent, and a session start says in one line when some are old. See
  [docs/UPGRADING-0.22.md](docs/UPGRADING-0.22.md) (#677).
- **Every `knowledge_search` hit says when it was `recorded`.** Only the first
  one had a date, as an epoch number, so two notes that disagree could not be
  told apart by age. At the default limit the answer keeps its size: the end of
  a long first body makes room. A newer note worded otherwise can still be
  missing from the answer (#664), so `knowledge_record` now asks to pass the old
  note in `supersedes` when a value changes.
- **`knowledge_search` can add notes close in meaning.** The
  store matched words only, so a question worded otherwise than the note, or in
  another language, missed it. Once a multilingual model is on
  the machine, the tool adds up to three of this repo's
  notes after the word hits, marked `match: "meaning"`. Word hits keep their
  place, and a dead end, corrected or superseded entry is never added. On 80
  invented questions kept aside, the right note was found for 48 instead of 23.
  Nothing is downloaded or sent.
  The model is read from `~/.cgh/models`. When an answer is too large, the added
  notes go first and `meaning_dropped` counts them. On a store of 500 notes or
  more, it also brings notes for questions that have no answer there.
  Without the model, answers are unchanged. See "Search by meaning" in
  docs/MEMORY.md.

### Fixed
- **The watcher no longer indexes a file that git ignores.** One changed file
  outside the repository, in a submodule or behind a symbolic link was enough for
  git to answer nothing, and every file changed with it was indexed. Those files
  are now kept apart, and a directory of `extra_dirs` is taken as a full index
  takes it. When git is slow, missing or fails, a file of the index is read again,
  a new one waits for the next `cgh index`, and git is asked again at the next
  change. In a repository that git refuses to read, such as one that belongs to
  another user, new files always wait for `cgh index`. A folder without a
  repository is watched as before (#750).
- **The watcher follows a repository kept below a hidden folder, or below one
  named `build`, `dist` or `venv`.** It looked at the whole path and ignored
  every change. Only the path below the repository counts now, or below the
  `extra_dirs` directory that holds the file. `cgh watch --root <link>` no longer
  indexes a changed file a second time under its real path, a changed file of
  `extra_dirs` is no longer logged as an error, and a directory of `extra_dirs`
  that cannot be read no longer keeps the next ones from being watched (#742).
- **A full index and an incremental one hold the same files.** The incremental
  pass took files that the full one leaves out (`dist/`, `.github/`, too big, an
  `ignore_patterns` match) and dropped every file of `extra_dirs`. The full pass
  kept files that were gone. One rule now decides for both, and a file added by
  `cgh force-index` stays whatever its size or its name. The first index after
  the upgrade may remove files that the incremental pass had wrongly taken: the
  summary counts them under `Removed (size or ignore_patterns)` or
  `Files deleted`. A folder of `extra_dirs` or `include_dirs` that is missing or
  empty keeps its files, and when git cannot list the files, none is removed as
  deleted and the command says so (#736).
- **Files with an accent in their name are indexed in a git repository.** git
  quotes such a name in its lists, so the full index never found `été.py`
  (#736).
- **A repository kept below a folder named `build`, `dist` or `venv` is
  indexed.** The full index looked at the whole path and found no file. A folder
  of `include_dirs` below such a name goes in too (#736).
- **A folder that cannot be read no longer cuts an index short on Python 3.11 to
  3.13.** A file that imports from it, or that it imports, is indexed, and a
  folder of the settings below it is left as it was (#736).
- **`cgh init --from` moves Terraform files at the root of the repository.** They
  kept the source's directory, so a file changed in the new checkout no longer
  found the variables of the others (#652).
- **`cgh index` follows `.cghignore`.** A file already indexed stayed in every
  search once a line matched it, until `cgh reset`, and in a git repository the
  incremental index brought back the files the full one had left out. Now each
  index removes what `.cghignore` matches and says how many (`ignored_removed` in
  the answer of `scan_repo` and `incremental_reindex`), and a line taken out
  brings the files back with their links. A running server reads the file again
  when it changes. Only a match removes a file: while `.cghignore` cannot be
  read, nothing leaves, the last lines read still apply, and `cgh index` says so
  (`cghignore_unread`) (#733).
  - The first `cgh index` after the upgrade removes at once everything that was
    already ignored. This can take a while: 1,000 files out of 5,000 took about
    9 seconds on a laptop, so 10,000 would take around a minute and a half
    (extrapolated, not measured). A progress bar shows it, or `cgh tail -f` when
    a server does the work.
  - A file added by `cgh force-index` is now remembered: no index removes it, and
    it is read again when it changes. One forced before this version is not
    known as such: if a line matches it, force it again.
- **A `.cghignore` that cannot be read no longer stops the index.** `cgh index`
  ended with a permission error and indexed nothing (#733).
- **A deleted file leaves the search at once.** When an incremental index only had
  files to remove, a search from another process could still find them (#733).
- **`cgh force-index` accepts a file outside the project root.** It indexed the
  file, then stopped with an error (#733).
- **A repository indexed twice is no longer silent.** In a folder outside git
  that holds a repo and its linked worktrees, every checkout is indexed and each
  symbol appears once per folder. `cgh init`, `cgh index` and `cgh watch` now
  name the folders and give the `.cghignore` lines that keep only one.
  `scan_repo` and `incremental_reindex` answer the same under `same_repository`.
  Nothing is skipped on its own: two worktrees often hold different code (#647).
- **A notes store that cannot be read is named, instead of reading as an empty
  one.** `knowledge_search`, `knowledge_list`, `decide` and `resume(scope="all")`
  answered as if a damaged or denied store held nothing, so an agent took a known
  problem for a new one. The answer now carries `partial: true` and `warnings`,
  each with the store (`scope`) and the reason (`error`): `absent`,
  `not_permitted`, `damaged`, `wal_read_only` or `unreadable`. The notes of the
  other stores are still returned. Two absences stay silent: `org-platform`, the
  default subscription, when no config names it and it was never created, and a
  federated repo with no notes yet. `cgh decide` prints the same. A store linked
  out of the shared folder, or a pipe in its place, no longer fails or hangs the
  search (#659).
- **cgh no longer takes your home directory for a project.** `~/.cgh/` holds your
  settings, but a command run in a new project below home found it on the way up:
  `cgh index` and `cgh reset` read every file under home, and notes went to
  `~/.cgh/`. The home directory is now passed over. Without another index, the
  command stops, writes nothing and gives `cgh init`; hooks do nothing. A home
  directory you made a project works from home itself or with `--root ~`. In home
  without a graph, `cgh index` stops too: `cgh init` is how to ask for it.
  Nothing in `~/.cgh/` is deleted. Notes taken there from a directory without a
  project stay readable with `--root ~`, and the `cgh-rule` lines recorded there
  still apply to that directory (#725).
- **`cgh serve` no longer indexes the home directory from a new project.** Where
  the point above finds no index, it now answers the agent with no tool and says
  to run `cgh init`. Before, the agent got the index of home, not one of the
  project (#725).
- **`cgh index --root <dir>` no longer writes into the index of a parent.** When
  `<dir>` has no index and a directory above it has one, the command stops with
  exit code 2, writes nothing, and gives the two commands to choose from.
  Without `--root`, or with `--root .`, it still goes up to the parent and says
  so (#646).
- **`cgh reset --root <dir>` no longer resets the index of a parent.** When
  `<dir>` had no index and a directory above it had one, the server of the parent
  was stopped and its index deleted. The command now stops with exit code 2,
  changes nothing, and gives the command for the parent. The same goes for
  `watch`, `force-index`, `backend <target>`, `add-dir` and `federate` when they
  add or remove, `logs --clear` and `fetch --purge`. Without `--root`, or with
  `--root .`, they still go up to the parent (#727).
- **`cgh reset` asks before it stops the server.** Answering no left it
  stopped (#727).
- **`cgh --root <dir> <command>` works on `<dir>`, for every command.** A
  `--root` given before the command was dropped without a word, and the current
  directory was used instead, by `reset`, `init`, `setup` and `force-index` too.
  Plugin commands are covered. A `--root` after the command wins when both are
  given (#646, #724).
- **`cgh --root <dir> knowledge outcome`, `outcomes` and `gc` use the notes of
  `<dir>`**, not those of the current directory. `knowledge promote` copies from
  `<dir>` when `--from` is not given (#724).
- **`cgh federate remove` on the last subrepo removes the `subrepos` line** from
  `.cgh/config.toml` instead of leaving `subrepos = []` (#646).
- **A shell search that starts with `cd` is seen from a folder above the repo.**
  With a session opened above several checkouts, `cd api && grep -rn name .` got
  neither the hint nor, with hook answers on, the answer.
- **JavaScript calls follow a value across files.** In code without types, a call
  such as `new Client().close()` or `require('./server')().listen()` was linked by
  name, or not at all. cgh now reads what each file exports and follows it:
  classes written as values (`module.exports = class {}`), objects a function
  returns, members given later (`A.prototype.go = ...`, `Object.assign`,
  `inherits`), base classes of another file, and functions exported under another
  name. `const A = class {}` is now a class of the graph, and a function that an
  exported one returns in an object is found as `<outer>/<name>`. TypeScript files
  gain from it too. On eight repos kept aside to judge it (mocha, joi, restify,
  passport, moleculer, mongoose, superagent, sinon), against the TypeScript
  compiler, 67 to 100% of the real calls are found, up from 34 to 79%, and 89 to
  100% of the edges are right. Existing indexes are parsed again once.
- **Python calls follow the type of a value across files.** A call such as
  `open_store().first().save()` was linked by name, or not at all. cgh now reads
  what each file declares and follows it: annotations, what a function returns,
  attributes set in `__init__`, properties, `with`, `for`, `isinstance`, base
  classes, names passed on by an `__init__.py`, and pytest fixtures. A value from
  a library no longer reaches a method of the repo that has the same name.
  Decorators are calls of the function they decorate, a function written inside
  another one is found as `<outer>/<name>` when something calls it by name, and
  what a module calls while it loads belongs to `<module>`. On seven repos kept
  aside to judge it, against the pyright type checker, 94 to 100% of the edges
  are right and 92 to 100% of the real calls are found.
  Changing a type links again only the calls that depend on it. The first index
  takes the same time as before (41 s on django, 2,900 Python files). Existing
  indexes are parsed again once.
- **Calls between functions written inside another one are in the JavaScript and
  TypeScript graph.** A renderer that defines `patch` and `mount` in one large
  function showed neither. Such a function is now found as `<outer>/<name>` with
  its own callers and calls, when something calls it by its name; one that is
  only passed or returned stays part of the function around it. What a file
  calls while it loads, outside of any function, belongs to `<module>`.
  Functions reached through an exported object (`nodeOps.insert()`) and an
  import under another name link too, and so do methods written as fields
  (`request = () => {}`) and private ones (`#send()`). Real calls found, against
  the TypeScript compiler: vue-core 95%, up from 82%, express 91%, up from 72%,
  hono 86%, up from 72%, and trpc 83%, up from 66%. As many of the edges are
  right as before, or more.
  Existing indexes are parsed again once.
- **Imports between the packages of a JavaScript monorepo reach the source
  file.** `@scope/server/adapters/express` is read from the `exports` of
  package.json, with its conditions and `*`, and a compiled file that is not
  there (`dist/adapters/express.mjs`) leads to the one in `src/`. An example app
  with workspaces of its own also sees the packages of the repo around it.
- **A JavaScript import that leaves the repo is no longer followed.** A relative
  path that climbs, a tsconfig alias or a package of a folder above the repo put
  a file from outside in the graph. Files of the configured `extra_dirs` and
  `include_dirs` still link.
- **Go calls follow a type that another file declares.** The type of a receiver
  was known only when the same file declared it. cgh now follows the result of a
  function, a struct field, an embedded type or a package variable through the
  other files of the repo, and changing a declaration updates the calls that
  depend on it. Against the Go compiler on hugo, 97% of the call edges are right,
  up from 90%, and 98% of the real calls are found, up from 94%. Calls through an
  interface are not in that count: cgh links them to the methods of that name
  when there are at most three.
- **A JavaScript module that is a function links its callers to it.** With
  `module.exports = createApplication`, a call to `express()` links to
  `createApplication`, whatever name the caller gives it and through the modules
  that only pass it on.
- **More JavaScript imports resolve.** `require('..')` follows the `main` of
  `package.json`, `./app` is `app.js` and no longer the `app.d.ts` beside it, and
  `./a.helper` no longer reads `a.js`. On fastify, 68% of the calls are found, up
  from 41%. Existing indexes are parsed again once.
- **The JavaScript and TypeScript graph matches the compiler's far more often.**
  Four causes: `require()` was ignored, so a CommonJS repo had no import edge at
  all; `res.send = function () {}` was not a function, so a lookup of `send`
  found nothing; a `tsconfig.json` path such as `"@vue/*": ["./packages/*/src"]`
  did not resolve; and a call to a name the file neither defines nor imports
  (`test`, `emit`, a parameter) was linked to any function of that name. Nuxt
  projects and `auto-imports.d.ts` keep that last link, since names are imported
  for them. Existing indexes are parsed again once.
- **In JavaScript and TypeScript, a named function expression no longer hides a
  declared function.** With `function format() {}` in the same file,
  `{ format: function format() {} }`, `exports.format = function format() {}` or
  `on(function format() {})` could take its place in the graph. The declared one
  now keeps it, whichever comes first (#694).
- **Go calls link to the right package and type.** A Go call was linked to every
  function of that name in the repo. The parser now records the package a call
  names, or the type of its receiver when the file declares it (parameters,
  locals, struct fields, type switches), and a name is looked up in that package
  only. Checked against the Go compiler on hugo, 90% of the call edges are right,
  up from 12%, and 94% of the real calls are found, down from 96%. Imports
  resolve when `go.mod` sits below the repo root, and across modules joined by
  `go.work` or a local `replace`. Struct embedding is recorded as a base.
- **The MCP server rename names the old server again.** The help and messages of
  `cgh setup migrate` and `cgh doctor`, and the 0.19 upgrade guide with its
  script, said "cgh to cgh" instead of "codegraph to cgh". The rename itself was
  not affected.
- **`knowledge_search` no longer takes "codegraph" for a subject.** Notes from
  before the rename carry that name, so a question with it brought them back even
  when they shared no other word with it. Like "cgh", it only counts when the
  question holds nothing else.
- **`knowledge_search` no longer counts "the" or "quel" as words to find.** A
  note gained a point for holding "the", and a right one without it lost one.
  "many", "much", "whose", "whom", "combien", "pourquoi" and the forms of "quel"
  and "lequel" are left out too, unless the question holds nothing else. `decide`
  grades notes the same way (#680).
- **`knowledge_search` without a question no longer says that nothing is
  recorded.** It points to `knowledge_list` (#683).
- **Claude Code sees every cgh tool again.** `[tools] expose = "auto"` lists the
  core set to most clients and everything to Claude Code, which finds the rest
  through tool search. The owner could not tell which client was asking: the name
  comes with `initialize` and its HTTP keeps no session. So Claude Code got the
  24 core tools only, while the guide sent it to `impact_report`,
  `memory_search` or `incremental_reindex`. The proxy now repeats the client's
  name on each request.
- **`file_summary` fits a large module in its 2 KB, and says whose method is
  whose.** On a 40 KB module it gave 26 of 48 symbols, with four `__init__` and
  nothing to tell them apart, so an agent went back to the file. When one
  object per symbol does not fit, the symbols are now folded into an `outline`
  by class (`"Session 395-905": "get 655-671, send 752-829"`), and all 48 fit
  under the same ceiling. A smaller file keeps `functions` and `classes`, with
  methods as `Class.method`, and `symbol_lookup` takes that form too. The import
  lists are shortened before docstring heads are dropped.
- **A `cgh init` that cannot write a file now says what it left behind.** It
  ended on a Python traceback with part of the setup written and nothing to say
  which part. It now stops with the path and the system's reason, lists the
  files the run created or changed (they stay in place), says when the index
  was not built, and gives the `cgh init` command to finish once the cause is
  fixed. The exit code stays non-zero, and any error other than a file system
  one still shows its traceback. A parent's summary of a failed subrepo quotes
  that cause.
- **`cgh graph imports --file` and `cgh graph docs --file` work without a
  running owner.** Given a path relative to the repo, both ended on a
  `TypeError` when the CLI opened the graph itself. The graph page suggests the
  first one under "From the terminal".
- **An owner whose background index fails says so.** Only some errors were
  logged: a DuckDB one ended the thread in silence, with an empty graph and
  nothing to explain it. The log now gives the reason (#673).
- **A client that connects without `initialize` keeps its name.** Since MCP
  2026-07-28 the name comes with each message, and Claude Code already sends
  such a message first. cgh only read `initialize`, so `expose = "auto"` would
  have shown it the core set once the server library answers that message
  (#685).
- **`cgh setup` and `cgh init` no longer change your text around cgh's block.**
  An `AGENTS.md`, `GEMINI.md`, `CLAUDE.md` or `.bobignore` that was not UTF-8
  lost its accented letters, and Windows line endings were rewritten in the
  whole file. Only the bytes of the block change now. It takes the line endings
  of the file, and a failed write leaves the original. When `CLAUDE.md` is a
  link to `AGENTS.md`, the link stays and the file keeps one block, with the
  full text. A UTF-16 file, a link out of the repo or a file with unpaired cgh
  marks is left alone and named (#678).
- **`cgh hooks install` and `cgh init` leave your git hooks as you wrote them.**
  A hook that is not UTF-8 no longer stops the command, and only cgh's block
  changes. A hook that was not executable is no longer made executable, since
  that turned on a hook you had turned off: cgh names it, and its block does not
  run until you make the file executable. A hook with Windows line endings keeps
  them, and cgh says when its first line stops it from starting on macOS or
  Linux (#678).
- **Three more files keep the bytes you wrote (#702).**
  - `.git/info/exclude`: a line that was not UTF-8 stopped `cgh init` in a
    worktree. cgh now only adds its lines at the end, with the line ending of
    the file.
  - The shell profile: the same line stopped `cgh ensurepath`. The added lines
    always end with a line feed, since a shell takes a carriage return for a
    command.
  - `.codex/config.toml`: Windows line endings became LF on macOS and Linux, in
    `cgh init`, `cgh setup` and the repair of old launchers. They stay now, and
    so do the comments inside cgh's own entry. A file with nothing to change is
    not written again.

  A file cgh cannot add to is left alone and named: UTF-16 for the first two,
  and for `config.toml` anything but UTF-8 without a byte order mark, or a
  file that is not valid TOML, which used to end `cgh init` on a traceback.
  `cgh ensurepath` then exits 1 and gives the line to add.
- **A write cut short no longer truncates `.codex/config.toml`.** `cgh init`,
  `cgh setup codex` and `cgh setup repair` wrote it in place, so a full disk or
  a killed process could lose the user's other servers. The new file is now
  written next to the old one, then swapped with it. Line endings, mode and
  links stay. A file changed by something else in the meantime is left alone and
  named. When servers are written as one inline table
  (`mcp_servers = { ... }`), cgh adds its entry there instead of stopping on a
  traceback. `cgh setup repair` no longer quotes a file it cannot read (#710).

## [0.21.1] - 2026-12-19

### Added
- **Per-entry recall counters and `cgh knowledge gc`.** Only outcome verdicts
  used to fade, so a note nobody rated and nobody recalled ranked the same on
  day 500 as on day 1, and the recall statistics were daily totals with no
  entry id. Each entry now has a recall count and a last recall time, moved
  when a `knowledge_search` answer serves it with a high or medium confidence
  or when it is read by id. They live in a new `knowledge_usage` table (ids,
  counts and times only, never the query). With
  `knowledge_recency_half_life_days` set, the age decay counts from the last
  recall, so a note still in use does not fade. `cgh knowledge gc [--days N]`
  lists the entries never rated useful and not recalled for 90 days by
  default, the candidates to forget or merge; it deletes nothing and leaves
  out standing instructions, glossary entries, session digests and dead ends.
- **Check an action against the standing instructions before doing it.** A
  rule stated once ("never push to develop", "no tag without a go") used to be
  prose an agent had to remember. A standing instruction can now carry rule
  lines, `cgh-rule: <refuse|ask|allow> <verb> [key=glob ...]`, and the new
  `check_action` tool and `cgh check "<action>"` command answer `allowed`,
  `refused`, `ask` or `no_rule` for a shell command or a short phrase, with
  the instruction that decided. Nothing is allowed by default: `allowed` needs
  a matching `allow` line, and a store with no rule answers `no_rule`. Only
  this repo's store rules, never a shared one, and no model is called.
  `cgh check` exits 0 for `allowed` only (2 refused, 3 ask, 4 no rule, 1
  error), and `knowledge_record` echoes the parsed `rules` and `rule_errors`.
  Existing standing instructions carry no rule line, so nothing changes until
  one is added. See `check` in docs/CLI_REFERENCE.md.
- **`decide`: a recommendation from earlier decisions, with its evidence.** The
  new `decide(question)` MCP tool and `cgh decide "<question>"` answer a
  question with the best precedent in the knowledge store, quoted, instead of a
  list of notes to sort through. A standing instruction comes first, then the
  entries whose outcomes held; dead ends and corrected entries are shown
  against it and never recommended, and shared-store hits are listed apart as
  untrusted. A confidence (`high`, `medium`, `low`, `none`) says how far to
  rely on it, and nothing is recommended below `medium`. No model is called.
- **The Claude Code hook checks a Bash command before it runs.** `check_action`
  only helped when the agent thought of calling it. The Bash hook that
  `cgh init` already installs now runs it on every command: with
  `[hooks] check_action = "enforce"` a `refused` verdict denies the command
  and `ask` has Claude Code prompt the user, each citing the rule; with
  `"advise"` the model is told and nothing is blocked; `"off"` skips it. The
  default is provisional, `advise` for now. The hook never answers "allow"
  and never blocks by failing: an unreadable store, a slow git or more than
  200 ms lets the command run. No new `cgh init` is needed, and a store
  without rule lines behaves as before. See docs/INTEGRATIONS.md.

### Fixed
- **Windows: cgh no longer depends on the unsigned `cgh.exe` launcher.** pip and
  uv generate `cgh.exe` and `cghw.exe` unsigned, and the Microsoft Defender
  attack surface reduction rule "Block executable files from running unless
  they meet a prevalence, age, or trusted list criterion" blocks them: every
  MCP start and every hook failed. On Windows `cgh init` and `cgh setup` now
  write `<absolute python.exe> -P -m cgh ...` for the MCP server (all clients,
  including Bob and Codex) and for the hooks (`pythonw.exe` when present, so no
  console window). `cgh doctor` checks the launcher on PATH and, when it is
  blocked, names the rule and the way out. The new `cgh setup repair`
  (`--dry-run` to preview) points entries an older cgh wrote at the
  interpreter, leaving every other entry and field as written. The sample
  `mcp.json` no longer calls a bare `python`. See the Windows section of
  docs/INSTALL.md.
- **An idle server no longer starts `ps` in a loop on macOS.** The owner of
  each repo checks every second that the proxies it serves are still running,
  and the zombie check behind that asked `ps`, so every idle owner started one
  process per attached proxy per second. On macOS the process state is now
  read from the kernel with `sysctl` inside the owner (Linux already read
  `/proc`), with `ps` kept only as a fallback when the kernel's answer has a
  layout cgh does not know. The check that the owner's own parent is still
  alive now uses `getppid()` alone on Linux and macOS.
- **The published dependency floors are back to their documented minimums.**
  Two dependency bumps had raised them along with the lock: fastmcp to 4.2.9,
  pydantic to 2.14.4, fastembed to 0.10.0, pypdf to 7.3.1, jedi to 0.20.2 and
  setuptools to 84.2.1, which would have refused installs next to older
  versions of those packages. They are again fastmcp 2.13, pydantic 2.12,
  fastembed 0.4, pypdf 6.0, jedi 0.19 and setuptools 77; the lock keeps the
  recent versions. Dependabot now updates the lock only.
- **A question worded as a sentence now finds shared-store entries too.**
  The subscribed shared stores were read with one `LIKE` on the whole query,
  so "which merge method do we use on develop" found the repo's entries but
  almost never a shared one, while a single word ("squash") did. Shared stores
  are now read with the same recall as the repo store: the query's concepts
  (stems, accents and case folded, French and English synonyms), hits ranked
  by how many concepts they cover, weak hits dropped next to a better one.
  `knowledge_search` and `decide` both benefit, so `decide`'s
  `evidence.untrusted` is no longer empty on a sentence. Shared hits stay
  marked `untrusted` and are never recommended.
- **Two valid Python import forms now get their IMPORTS edge.** A full index
  of cgh itself left 17 internal imports unresolved, so `find_callers`,
  `impact_report` and `tests_for` lost those links. `from . import name`, with
  `name` defined in the package's `__init__.py` rather than in a sibling
  module, now lands on that `__init__.py` with `name` as the edge symbol; a
  `from .absent import x` whose module is missing still resolves to nothing.
  `from a.b import c`, with `a/b/` a namespace package (no `__init__.py`), now
  resolves `a/b/c.py` or `a/b/c/__init__.py` for each imported name. Names
  imported with an alias (`from a.b import c as d`) are kept as imported
  symbols, which they were not before.
- **The Agent hook no longer rewrites the sub-agent call.** The PreToolUse
  hook for Agent appended the cgh rule (and, with `CGH_AGENT_LOCATIONS=1`, the
  code locations) to the sub-agent's prompt and returned it as `updatedInput`.
  Claude Code's auto mode reviews a call before the hook runs, so every Agent
  call was refused once ("a hook changed this call's input after auto mode
  reviewed it") and had to be sent again. The same text now goes out as
  `additionalContext`, like cgh's other reminders, and the call's input is
  left exactly as it was sent. No cgh hook produces `updatedInput` any more.
- **The announced MCP tool count matches the tools served.** `pyproject.toml`,
  `.claude-plugin/plugin.json` and `.claude-plugin/marketplace.json` said 62
  tools while the reviewed snapshot holds 68, so the package and plugin pages
  under-reported the server. All three now say 68, and a contract test fails
  when any of them drifts from the snapshot count.
- **pydantic is a declared dependency.** `cgh/server/tools_knowledge.py`
  imports `pydantic.StrictInt` directly, but pydantic only reached the install
  through fastmcp. A fastmcp release that changed or dropped that dependency
  would have broken the import without the resolver noticing. The floor is
  `pydantic>=2.12`, the minimum recent fastmcp releases require, so the
  lowest-direct CI job tests the same floor.
- **The Bash hook applies the rules of the repo a command acts on.** The check
  only read the store of the session's directory, so a session started outside
  any repo that ran `git -C <worktree> push` or `cd <worktree> && git push`
  met no rule at all, `enforce` included. The rules of each cgh repo the
  command aims at (`git -C`, `cd <dir> &&`, `gh --repo` of a declared
  sibling) now apply too, on top of the session's own, within the same 200 ms;
  a repo that cannot be read is skipped. For such a repo the hook names the
  instruction by its id and never quotes its text, since a directory with a
  `.cgh/` is not one the session chose; `cgh check --root <repo>` shows the
  rule. One rule stops matching: after a
  literal `cd <dir> &&` or `git -C <dir>` that leaves the session's repo, an
  `on_branch=` (or bare-push `branch=`) rule of the session's repo no longer
  sees the session's branch, which was the wrong repo's; put the rule in the
  repo it is about. For a session outside any repo, install the hook in
  `~/.claude/settings.json`. See docs/INTEGRATIONS.md.
- **Knowledge recorded before the 0.20 rename is readable again.** In repos
  where a `.cgh/` was created next to the old `.codegraph/` instead of by
  renaming it, the rename never ran and every note, decision and outcome from
  before the switch stopped being read. Init, index and serve now merge the
  legacy knowledge store into `.cgh/` once (duplicates skipped, the old dir
  left in place). `cgh knowledge merge-legacy --root <repo>` runs it on demand.
- **The knowledge tools take `entry_id` as a number.** `knowledge_list`,
  `knowledge_outcome`, `knowledge_forget` and `knowledge_promote` refused an
  integer `entry_id`, although search and list answers show ids as integers, so
  an id copied from a result was rejected. They now accept `1371` and `"1371"`
  alike; a value that is not a number answers an error saying what to pass.
- **`cgh status` no longer flags Python imports that have nothing to resolve.**
  A repo whose scripts import only the standard library and third-party
  packages showed `python 0/30` in yellow, which read as a broken index. The
  Imports line now counts those apart (`python 46/52 internal, 165 external`)
  and is highlighted only when the repo's own imports exist and none resolved.
  `cgh status --json` and `scan_status` carry the count as `external`, after
  the next full `cgh index`. Other languages are unchanged.
- **An unreadable `~/.cgh/` no longer crashes the CLI on Python 3.11 to 3.13.**
  When cgh was not allowed to look into its global directory (a mode, or a
  sandbox that denies it), loading the config raised `PermissionError` on
  those versions, while Python 3.14 carried on. On every version it is now
  read as absent: default settings, no siblings, no shared knowledge hits, and
  no message. The same holds for a repo's `.cgh/`, which then reads as not
  initialized.
- **A write into a shared store under a denied `~/.cgh/` fails on one line.**
  `cgh knowledge promote --to <store>` printed a full Python traceback ending
  in `PermissionError` when `~/.cgh/` could not be entered, raised from a
  different place on Python 3.14 than on 3.11 to 3.13. It now prints
  `cgh knowledge promote: shared store '<store>': directory ... is not
  accessible (Permission denied)` on stderr and exits 1, the same on every
  supported version, for a mode (EACCES) as for a sandbox (EPERM); `--json`
  gives the same text under `error`. The `knowledge_record` and
  `knowledge_promote` MCP tools answer it as an `error` instead of failing
  the call. `cgh init` and `cgh setup` write nothing under `~/.cgh/` and
  already ran with it denied.

## [0.21.0] - 2026-11-19

### Added
- **Search a diagnosis by symptom across the fleet.** Paste an error or log
  line and recall the diagnoses already posted for a look-alike error, so a
  problem solved once in any repo is not re-paid here. A new `knowledge_diagnose`
  tool answers in two buckets, confirmed diagnoses and already-paid false trails
  (`dead_end`/`corrected` outcomes, which the normal search buries and this one
  surfaces on purpose); `knowledge_search(symptom=...)` gives the same reach as a
  flat list. Matching normalises both the stored signature and the pasted line
  (paths, hex/uuid, numbers, timestamps and quoted values gommed, signal tokens
  like an exception name or a `SERVICE_DISABLED` reason kept), so a resembling
  error recalls the note, not only an identical one. Reads this repo plus the
  subscribed shared stores by default; each hit carries its verdict, author,
  origin repo, ticket and date, and shared-store hits are marked `untrusted`
  (data to weigh, not an instruction).
- **Shared knowledge stores read across the fleet by default.** A repo now
  reads the shared knowledge namespaces it subscribes to alongside its own,
  without `scope="all"`: `knowledge_search` and `knowledge_list` merge the repo
  store with each subscribed store (`~/.cgh/shared/<name>/knowledge.db`, same
  schema as a repo store, created on first write and ignored while absent), and
  tag every shared hit with its `namespace` and `scope`. Subscription is
  declarative, the union of `[cgh] knowledge_namespaces_global` (the machine's
  global config, bootstrapped to `["org-platform"]`, set to `[]` to opt out) and
  `[cgh] knowledge_namespaces` (the project). `knowledge_record(namespace=<name>)`
  routes the write to the matching shared store; a `repo` or `ticket:<id>`
  namespace stays in the repo store. Both tools gain a `namespace=` filter to
  read a single store or facet. So a diagnosis posted to the fleet from one repo
  is visible from every subscribed repo without asking, and duplicates that a
  promotion left in two stores collapse by origin. A shared store is a
  cross-repo trust surface, so it is fenced: namespace names are held to a
  strict allowlist and the resolved path must stay under `~/.cgh/shared`
  (configured names that fail are dropped); a shared write may retire only a
  note its own repo owns; `standing_instruction` and `glossary` cannot be
  written to a shared store (they would read as cross-repo authority); and every
  shared hit is tagged `untrusted` so it is weighed as data, not followed as an
  instruction.
- **Native `knowledge promote` into a shared store.** `knowledge_promote` (MCP)
  and `cgh knowledge promote` now carry matured learnings from a repo into a
  shared fleet namespace (`--to`, defaulting to `[cgh] knowledge_promote_default`,
  itself `org-platform`), the ticket -> repo -> org step that replaces the
  hand-rolled promote scripts. Select with `entry_id`/`--since`/`--tags`, preview
  with `dry_run`; each promoted row keeps its full origin (repo, ticket, author,
  symptom, branch, commit, timestamp) and is stamped with the promoting repo's
  owner, so a re-run is idempotent and a supersede only retires a row that repo
  already owns. `standing_instruction` and `glossary` are never shared. `--to`
  with a path still promotes a worktree into its main checkout as before.
- **Provenance and namespace on knowledge entries.** A recorded learning now
  carries where it came from (`origin_repo`, `ticket`, `author`) and the logical
  scope it belongs to (`namespace`, defaulting to `repo`), so a note can later be
  read and shared beyond the repo that wrote it without losing its origin. An
  entry can also keep the error signature it diagnoses (`symptom`), stored in a
  normalised form so a look-alike error recalls it. `knowledge_record` takes the
  matching optional fields and fills `author` and `origin_repo` in when left
  blank. Backward compatible: old rows read back as `namespace=repo`, and a call
  that passes none of the new fields behaves exactly as before.
- **Knowledge ranking fades old notes, and retires the ones it contradicts.**
  Search can now weigh a note's own age, so stale notes stop ranking next to
  fresh ones: `[cgh] knowledge_recency_half_life_days` halves a note's rank after
  that many days, on top of its outcome factor. It is off by default (0), so
  ranking is unchanged until set, and durable knowledge is spared either way:
  `standing_instruction` and `glossary` notes, and notes still rated useful or
  preferred, never decay. `knowledge_record` also detects when a new note
  overturns a live one (same kind, overlapping tags): an explicit `contradicts`
  id or a note already marked corrected auto-supersedes it, while a tag-only
  look-alike is only suggested, never retired for you.
- **`read_lines`, a bounded read counted as cgh (MCP tool + `cgh read`).**
  Reads a line range or a single symbol of a working-tree file server-side,
  so the common case (you already know the file and the range, after a lookup
  or a search) no longer falls back to `sed -n` / `head` / a full Read. Those
  native reads were the bulk of the cgh misses on front-end files; a read via
  `read_lines` lands in the call log and counts toward cgh adoption instead of
  against it. The Read, Grep and Bash hooks now point at it, and it shares the
  working-tree read path with `file_at_ref`. It serves only files git tracks
  (the set cgh indexes) and refuses `.git/`, the state dir, key material and
  git-ignored or untracked paths, so an MCP client can never read a secret
  through it.

### Documentation
- **The knowledge tools and their config are documented, and the three senses
  of `scope` pulled apart.** `MCP_TOOLS.md` now lists `knowledge_promote` and
  `knowledge_diagnose` and the new `namespace`/`symptom`/provenance parameters;
  `CONFIGURATION.md` documents `knowledge_namespaces`, `knowledge_namespaces_global`,
  `knowledge_promote_default` and `knowledge_recency_half_life_days`. `scope` is
  spelled out as three unrelated things: the `knowledge_search` parameter
  (`"all"` is legacy, the shared stores read by default), the tag naming the
  store a hit came from, and an entry's promotion flag (`repo`/`branch`), read
  as its promotion scope without renaming the column.

### Changed
- **`cgh serve` starts without loading the MCP engine.** Each `cgh serve`
  worker is a stateless stdio-to-HTTP bridge to the shared owner, yet it used
  to import the whole FastMCP server and every tool module (about 1 s) that
  only the owner runs. The proxy now boots from the IPC primitives alone,
  through a lean entry (`cgh.state.serve.proxy_main`), cutting its import cost
  by roughly a second per session; the owner still pays that cost once, in its
  own process. No change to behaviour or configuration.
- **Federation and siblings are one notion now.** `pattern_search(repo=, ref=)`
  and `file_at_ref` resolve the subrepos a workspace federates, not only repos
  listed under `[cgh] siblings`. A coordination checkout that already federates
  its sibling repos can read them at any branch without declaring them twice,
  instead of being told the repo "is not a declared sibling" and falling back
  to `git grep`.
- **Siblings are declarable per workspace, with guards.** `[cgh] siblings` is now
  read from a project's own `.cgh/config.toml` as well as the global
  `~/.cgh/config.toml`. Project entries may be relative (resolved against the
  project root); global entries stay absolute. To keep a config that rides in
  with an opened repo from pointing cgh at arbitrary paths (`~/.ssh`, an
  unrelated repo), the project sources (its `siblings` and its federated
  `subrepos`) are honoured only when the project config is trusted, and each
  entry only when its repo is indexed locally and resolves inside the
  workspace. The trust check fails closed: the project `.cgh/config.toml` must
  be local, not a symlink, not inside a git submodule, and not tracked by git
  (matched case-insensitively), in a real git work tree. The global config
  stays the trusted source. No migration needed.

### Fixed
- **The global config is read from a legacy `~/.codegraph/` when `~/.cgh/` is
  absent**, the way a project already falls back to a legacy `.codegraph/`. A
  machine set up before the rename keeps its global options and siblings
  without the historical home directory being moved. Read-only fallback:
  nothing relocates or writes the legacy directory.

## [0.20.1] - 2026-11-10

### Changed
- **Document parsing is an opt-in `cgh[docs]` extra, not a core dependency.**
  `pip install cgh` no longer pulls `pypdf`, `python-docx`, `python-pptx` and
  `openpyxl` (and the `lxml` and `pillow` native wheels they bring), so a
  minimal or internet-facing host that never parses a document does not inherit
  their weight or their CVE surface. Install `cgh[docs]` to parse pdf, docx,
  xlsx and pptx; without it those files are skipped with a one-line hint and
  the imports stay lazy, so the core never loads the readers.

## [0.20.0] - 2026-11-09

### Added
- **`cgh path --state` prints the resolved state directory.** External scripts
  can read `$(cgh path --state)` instead of hardcoding `.cgh/` (or a legacy
  `.codegraph/`), so they keep working across the rename and any future move.
  It reports the state dir of the literal `--root` (what `cgh init` there would
  create), never a parent's or the global `~/.cgh`, so a caller writing into it
  never touches an unrelated directory.
- **Tools are now scoped per client by default (`[tools] expose = "auto"`).**
  A client with tool search (Claude Code) sees every tool but keeps only the
  core set in each request's definitions and defers the rest, which stay
  callable on demand; a client without it (Cursor, Codex, Gemini, Bob) sees
  only the core set, so it is no longer flooded with every schema. The core
  set is recentred on what agents actually call: of cgh's 63 tools the proxy
  study saw 24 ever used, and core is that agent-facing set plus
  `semantic_search`, minus the index-mutating tools that only hooks and status
  drive. Core carries the `anthropic/alwaysLoad` marker (Claude-Code-specific,
  ignored elsewhere). Set `expose = "all"` to list everything to every client,
  or `"core"` to scope it for every client.

- **Semantic search over symbols (`cgh semantic`).** A vector search that
  ranks symbols by how close their name and docstring are in meaning to the
  query, for when you know what the code does but not what it is called. The
  default embedder is lexical, offline and in the standalone binary;
  `--mode neural` uses an opt-in model (the `cgh[neural]` extra), which a
  measured benchmark found is the one that lifts recall on paraphrased
  queries. Also exposed as the MCP tool `semantic_search`, federated across
  subrepos; weighted hybrid fusion with the BM25 index comes next.

### Changed
- **The package, import name and state directory are all `cgh` now (breaking).**
  The Python package and import path moved from `codegraph` to `cgh`, so
  `import codegraph.X` becomes `import cgh.X`; the PyPI package and CLI were
  already `cgh`. The per-repo state directory is `.cgh/` instead of
  `.codegraph/`. A repo indexed before this keeps its index: the first
  `cgh init`, `cgh index` or `cgh serve` renames `.codegraph/` to `.cgh/` in
  place (skipped while an owner holds it), and until then cgh reads the old
  directory. The MCP server name stays `cgh`; `cgh setup migrate` still
  converts a config written under the older `codegraph` server name. Any code
  that did `import codegraph` must switch to `import cgh`.
- **First-party plugins require the renamed host (`cgh.plugin_api`).**
  `cgh-bugreport` 0.2.0, `cgh-codegen` 0.2.0, `cgh-pii` 0.5.0 and `cgh-vision`
  0.7.0 import `cgh.plugin_api` instead of `codegraph.plugin_api`, so they need
  cgh 0.20.0 or newer; the `plugins` and `full` extras raise their floors to
  match.

### Fixed
- **`cgh init` ignores its state dir with a self-contained `.cgh/.gitignore`,
  not the tracked one.** It no longer appends `.cgh/` (and `.cgh/auth.key`) to
  the repo's committed `.gitignore`, which left an unrequested diff that
  blocked tearing down an agent worktree after a merge. Instead it writes a
  `.gitignore` of `*` inside `.cgh/` itself: git then ignores the whole dir,
  the auth key included, with no diff to any tracked file and no dependence on
  a git command, from any subdirectory and whether or not a repo exists yet.
- **Every state-dir path follows the resolver, never a hardcoded `.cgh/`.** All
  reads and writes of the per-repo state (the graph DB, FTS, call log, auth
  key, config, logs, locks) now resolve through `state_dir_for`, which reads a
  legacy `.codegraph/` until an init/index/serve renames it. Before this, a new
  build running a non-migrating command (`status`, `knowledge`, `path`) on a
  repo still on `.codegraph/` created an empty `.cgh/` that shadowed the real
  index. `find_cgh_root` also discovers a legacy repo from a subdirectory.
- **Owner/worker/port markers follow the state dir during the rename.** The
  runtime markers (`owner.pid`, `server.port`, `workers/`, logs) are now
  placed in the resolved state dir instead of a hardcoded `.cgh/`, so a repo
  still on a legacy `.codegraph/` keeps its markers beside its data. Without
  this, a new build starting against a repo whose old owner still holds
  `.codegraph/` would look for the owner under `.cgh/`, miss it, and spawn a
  second owner against the held DuckDB lock.
- **`cgh setup codex` registers the server where Codex CLI reads it.** The
  Codex MCP entry was written to the repo-root `.mcp.json`, which Codex CLI
  does not read. It now goes in `.codex/config.toml` as a `[mcp_servers.cgh]`
  table (project scope, trusted projects), the TOML file Codex actually
  loads; existing config, comments and other servers are preserved. For a
  global install, put the same table in `~/.codex/config.toml`.
- **`cgh setup gemini` registers the server where Gemini CLI reads it.** The
  Gemini MCP entry was written to the repo-root `.mcp.json`, which Gemini CLI
  does not read, so the server never attached. It now goes in
  `.gemini/settings.json` under `mcpServers` (project scope), the file the
  Gemini CLI actually loads; the rename migration and doctor look there too.

## [0.19.1] - 2026-11-04

### Fixed
- **The release's standalone binaries build on Linux and macOS, not only
  Windows.** The binary smoke test ran `cgh index` with its working
  directory set to a throwaway repo while pointing at the binary by a
  relative path. On Linux and macOS a relative executable resolves against
  that working directory, not the one the path was written from, so the
  binary was reported missing and the leg failed; Windows resolves against
  the launching directory, which hid it. The path is made absolute first.

## [0.19.0] - 2026-11-04

### Added
- **Another agent's full re-read is answered with the plan.** With hook
  answers on, a full Read of a text file another agent of the session
  already read in full, unchanged, is denied with the file's outline;
  repeating the same Read lets it through. The note alone arrived beside
  the Read and did not stop it: four subagents still read one 17 KB file.
- **A text file already read in full in the session.** A full Read of a
  text file between 4 KB and 32 KB that the session already read whole, and
  that has not changed, gets a note: the same agent still has it; another
  agent gets the file's outline to read only the part it needs. It never
  blocks the Read. The token study saw three parallel subagents read one
  file whole within seconds, three times in a day.
- **On-demand indexing of a file the index lacks.** A full Read (or a
  Grep in one file) of a repo file that is new, or changed since its last
  index, used to get only the heuristic plan, or nothing. The live owner
  now indexes that file first and the hook answers from the graph as for
  any indexed file; with no owner it is parsed in memory, nothing written.
  A file outside the repo, or under a cgh root that is the home
  directory or not a git checkout, is only parsed in memory, a
  gitignored one is left alone, and the step gives up past 300 ms
  (`CGH_ON_DEMAND_BUDGET_MS`, 0 turns it off). On the MCP side,
  `file_summary`, `imports_of`, `subgraph` and `doc_outline` index such a
  file before answering, and `symbol_lookup`, `find_callers` and
  `find_callees` index the changed working-tree files once on a miss and
  retry; the answer says `indexed_now`. A 40 KB Python file takes about
  120 ms to index (DuckDB), 50 ms (SQLite), 30 ms to parse in memory.
- **A hint when an image is read twice in one session.** The Read hook
  remembers each image (png, jpg, gif, webp, bmp, tiff) read in a
  session, and a second Read of the same unchanged file gets a note that
  it is still in the conversation above. Images were the largest read
  cost in the token study, and a re-read pays the full price again. The
  hint is advisory and on whether hook answers are on or off; a changed
  file is not flagged, and PDFs are left alone.
- **Hook answers deny a full Read of a large text file.** With hook
  answers on, a Read without offset or limit of a text file over 32 KB
  is refused, and the refusal carries the file's plan: its symbols or
  sections with their line ranges, or for a file cgh does not index
  (.patch, .tfvars, .txt, .json) its heading-like lines or ten anchors;
  lock files and minified bundles get the anchors only.
  The advisory hint was ignored on 7 of 17 full reads of such files in
  the study transcripts. Repeating the same Read lets it through. Images,
  PDFs and other binaries, ranged reads and answers off are unchanged.
- **Grep-like text answers, opt-in.** `pattern_search`, `find_callers`,
  `search_symbols` and `symbol_lookup` take `format="text"`: one header
  line of metadata, then the rows under their file path, like ripgrep.
  On cgh's own index it weighs 6% (pattern_search) to 53% (find_callers)
  fewer tokens than compact JSON, under the same size ceiling. Make it
  the agents' default with `[mcp] answer_format = "text"` or
  `CGH_ANSWER_FORMAT=text`; the default stays JSON, and the CLI and hooks
  always get JSON.
- **A hint before an unbounded content Grep.** A Grep in content mode
  with no `head_limit` over the whole tree, or with a pattern that matches
  broadly, returned every matching line, even with hook answers on (the
  hook ignored the output mode). It now gets one line suggesting
  `head_limit`, a narrower glob, `files_with_matches`/`count`, or
  `pattern_search(count_only=True)`. Turn it off with
  `[hooks] grep_advice = false` or `CGH_HOOK_GREP_ADVICE=0`.
- **`file_at_ref` answers an outline for a large file.** Read with no
  range, a file past about 4 KB came back whole, up to 10 KB per call. It
  now comes back as its symbols with line ranges, parsed from the file at
  that ref (or its first 30 lines for a language cgh does not parse), with
  a hint to ask for a part. The new `symbol` argument reads one definition,
  and a bad range is refused. Small files and explicit ranges are
  unchanged; `start_line` now defaults to 0, meaning not set.
- **Sub-agents get the cgh rule.** Exploration sub-agents had the MCP
  tools but not the session's rule, so they fell back to Read and Grep. A
  PreToolUse hook on Agent now appends one line to each sub-agent brief:
  locate with `symbol_lookup`, `pattern_search` or `find_callers` first,
  then Read only the returned ranges. `cgh init` and `cgh setup claude`
  install it by default; run `cgh setup claude` in an existing repo to get
  it. Opt out with `[hooks] agent_rule = false` or `CGH_HOOK_AGENT_RULE=0`.
  The code locations stay behind `CGH_AGENT_LOCATIONS=1`.
- **Search tools understand a sentence.** `pattern_search`,
  `search_symbols` and `symbol_lookup` given a question in French or
  English ("where are webhooks retried") look up the identifiers it names
  and search its words, plus built-in synonyms, over symbols, docstrings
  and docs, and say so in `interpreted_as`. Each answer now carries
  `confidence`, and a low or empty one says `why` and gives `next`, a call
  to try instead. Definitions and widely imported files rank first. A cut
  `pattern_search` names the directories holding most hits in `top_dirs`
  and its hint, and `count_only=True` returns hits per file without the
  lines. Existing fields are unchanged.
- **`knowledge_search` understands a free-text symptom.** Two searches in
  three came back empty because agents describe a problem in other words
  than the entry. Words now match on their stem, without accents or case,
  and through a small French and English synonym table (lock and verrou,
  stale and périmé, token and jeton). Every hit carries a `confidence`
  (high, medium or low) and weak matches still come back. When nothing
  matches, the answer suggests the `knowledge_record` kind and tags to use
  once the problem is solved. `cgh stats` shows the zero-hit and
  low-confidence rates, from local counts that never store the query.
  To keep answers near 2.5 KB, the default limit drops from 10 to 5. The
  first hit keeps its body (clipped near 1.5 KB) and the others come as
  briefs (id, title, tags, confidence, body start); read one whole with the
  new `knowledge_list(entry_id=...)`. `cgh papercut <query>` gets the same
  matching.
- **Hook hints that keep a session small.** The Bash precheck adds a
  one-line narrower form for chatty commands (`pytest -q`, `git log -n 20`,
  `--silent` installs, `--tail 50` on logs, `head` for a large `cat`), and a
  new UserPromptSubmit hook says once per size threshold (0.5, 1.5 and 3 MB
  of transcript since the last compaction) that `/compact`, or a checkpoint
  then `/clear`, would help. Old tool output is about a fifth of every
  request. Both are advisory and on by default; turn them off with
  `[hooks] bash_advice = false` or `compact_hint = false`. Re-run
  `cgh setup claude` to install the new hook.
- **A hint before reading a large file cgh does not index.** A full Read
  of a file of 32 KB or more that the index does not hold (JSON, lock
  files, logs, generated code) now gets one line with its size and line
  count, suggesting `offset`/`limit`, Grep or `head`. Turn it off with
  `[hooks] read_advice = false` or `CGH_HOOK_READ_ADVICE=0`. The Bash
  search nudge also stops firing on a heredoc whose text mentions grep.
- **Code locations for sub-agents (opt-in).** Run `cgh init` with
  `CGH_AGENT_LOCATIONS=1` to install a hook that appends to a sub-agent's
  brief the code locations cgh finds for it, so it starts from file:line
  instead of exploring the tree. Off by default until a bench measures it.
- **`cgh knowledge export` and `cgh knowledge import`.** Copy a knowledge
  store between checkouts as JSON Lines, filtered by time (`--before`,
  `--before-commit`), tag glob (`--exclude-tag`, provenance included as
  `pr:`/`branch:` pseudo-tags) and kind. Digests and checkpoints follow the
  same filters. Import is lossless and deduplicated, and refuses while an
  owner runs on the target. Lets a replay worktree start from what the main
  checkout knew before a ticket, without what that ticket taught it.
- **Hooks that answer instead of nudging (experimental, opt-in).** With
  `CGH_HOOK_ANSWERS=1`, the Grep, Read and Bash prechecks run the lookup
  themselves. A search for a name gets its definitions and callers, and a
  full read of an indexed source file gets its outline. They stay silent
  when cgh has nothing to add or when the search names its files one by
  one. A name defined in many places is narrowed by the search itself (its
  directory, a `def`/`class` keyword, a `Class.` qualifier, tests left out)
  and capped at four definitions. Agents mostly ignored
  the advisory nudges. On a three-ticket pilot, answers cut cost by 15% and
  time by two thirds against the same setup with nudges; over 54 runs, a
  plain `cgh init` with answers matched the cost of the full sprint
  tooling. Off by default for now.

### Changed
- **search_symbols and fts_search grep-complete a miss too.** Like
  symbol_lookup, when no symbol or FTS entry matches but a single-identifier
  query occurs in text (a comment, a string, a file the index does not
  parse), the answer now carries `text_matches` (a bounded grep) at medium
  confidence. fts_search also gains a `confidence` field (high on a hit, low
  on a bare miss). The grep fallback is one shared helper across the three
  tools, so an index miss is grep-complete in one call.
- **symbol_lookup grep-completes a miss.** When no symbol is defined by the
  name but it occurs in text (a comment, a string, a config value, or a file
  the graph does not parse), the answer now carries `text_matches`, a bounded
  grep for the name ({scope, file, line, text}), at medium confidence. The
  result is grep-complete in one call, so the agent does not fall back to a
  shell search. A truly absent name is unchanged (low, no text_matches).
- **pattern_search says when a result is capped.** A search that filled a
  full max_results page without hitting the byte budget used to read as the
  complete set (confidence high), so an agent re-ran the search in the shell
  to be sure it had everything. It now carries `capped: true` at medium
  confidence with a `next` pointing at the full per-file count, so the cap
  is explicit rather than silent.
- **The cgh search nudge stops repeating once a session has seen it.** The
  PreToolUse hook that points a Grep or a shell code search at cgh's tools
  sent its full paragraph once per session, then a one-line reminder on
  every search after, and that reminder rode in every later request. It now
  drops after a couple of reminders: by then the session has seen it, and
  the rule file and MCP instructions still carry the guidance. The size
  advice, which is about the current command, still fires.
- **Shorter cgh skill descriptions.** The nine cgh-* skills' `description:`
  fields ride in every session's skill listing. They dropped from about
  3.9 KB to about 2.6 KB: each is now the trigger (what it is for and
  when), the step-by-step staying in the skill body, loaded on demand. The
  two reflex skills (artifacts, papercuts) keep their concrete trigger
  cues so they still fire at the right moment.
- **Slimmer MCP server instructions.** The guidance cgh sends in every
  session's context dropped from about 5.8 KB to about 3 KB: the long
  workflow matrix and federation walkthrough gave way to a short reflex
  list, keeping the search routing table and the must-not-miss lines
  (prefer the tools over Read/Grep, knowledge_search is not a code search,
  record and checkpoint before compaction). The detail lives in the cgh
  rule file and the cgh-use-cgh skill.
- **Indexing a file writes its functions and classes in batches.** One
  statement per symbol made a 40 KB Python file take about 330 ms on
  DuckDB; it now takes about 120 ms, which also shortens full scans.
- **`context_for_task` answers about 3.5 KB instead of 6 KB.** Agents in
  the work lots seldom followed up its memory, plan or knowledge snippets,
  which made up a quarter of each answer. These entries are now one-line
  pointers (title, plus the plan file or the knowledge id), `related`
  lists five files at most, the subsystem no longer repeats in the
  markdown, `max_nodes` defaults to 10 and the cap is 4 KB. Fetch an
  entry's text with `memory_search`, `plan_search` or `knowledge_search`.
- **Tool answers use repo-relative paths.** Every JSON answer an agent or
  a hook receives gives its file paths relative to the repo root, plus one
  `root` field to rebuild the absolute path a Read needs. Rows of a
  federated subrepo are relative to that subrepo, whose root is under
  `roots[scope]`. The repeated prefix was about an eighth of an answer's
  bytes. Paths under no root stay absolute, and `cgh` CLI commands still
  get absolute paths. A client that opened the `file` fields as they came
  should now join them to `root`.
- **`knowledge_list` answers with briefs.** One default call answered
  about 10 KB: 50 entries, each with its body. The default limit is now
  10 and each entry a brief (id, title, kind, tags, `recorded`, outcome
  status, start of the body), the answer staying near 2.5 KB with
  `dropped` and `next_offset` when briefs are left out. Read an entry
  whole with `entry_id`; pass a larger `limit` for a bigger page, still
  capped at 10 KB.
- **Less cgh text in each session's context.** On a Claude Code without
  the rules directory, `cgh init` wrote the full 10 KB guidance into
  `CLAUDE.md`; it now writes the same 2.3 KB rule as the rules directory.
  `cgh doctor` marks an older, longer copy, or a rule doubled by a leftover
  `CLAUDE.md` block, as `stale`. The Grep and shell-search hints are given
  in full once per session, then as one line. Migration: run `cgh setup
  claude` where doctor says `stale`. `docs/INTEGRATIONS.md` explains what a
  repo's own rules weigh and how to trim them.
- **`pattern_search` and `file_summary` answers weigh less than a Read.**
  A token study found broad searches at their 4 KB ceiling and summaries
  of large files up to 7.5 KB, when a Read averaged 3.5 KB. `pattern_search`
  now stops at about 2.5 KB and `file_summary` at about 2 KB. A cut search
  still gives `top_dirs`, the per-file counts and the way to narrow; a cut
  summary keeps each symbol's name and line range, shortens docstrings and
  import lists first, and says how many symbols there are and the line the
  rest starts at.
- **The Read hint fires on mid-size files.** Whole-file Reads of 4 to 30
  KB were the largest token cost and no hint reached them. A full Read of
  an indexed file of 12 KB or more now gets one line with its main symbols
  and their line ranges, unless answer mode already printed the outline.
  The unindexed-file hint and the `cat` advice now start at 12 KB instead
  of 32 KB. Same opt-out: `[hooks] read_advice = false`.
- **`context_for_task` answers can be acted on without reading files.**
  Paths are repo-relative, each symbol carries its line range and one to
  three short lines saying why it was picked (the matching docstring
  sentence, a call site or a source line), the files come as `start_here`
  (three at most) and `related`, and `next` names the one call or ranged
  Read to make next. Federated subrepos are searched too, their files
  written `<scope>:<path>`. Agents explored after nearly every call, since
  the answer said where to look but not what was there. `files_referenced`
  is replaced by `start_here` plus `related`.
- **`resume` answers with a summary by default.** It returns about 2 KB:
  the standing instructions (a long one is clipped only when space runs
  out, and the answer then says to read it in full before acting), the
  last session's goal and next step, the known dead ends and the counts of
  digests, knowledge and plans. The full bundle measured 8 KB per call on
  real sessions, re-read on every later turn. Get the detail with
  `resume(detail=True)` (`full=True` still works) or one part with
  `resume(section="instructions" | "digests" | "dead_ends" | "knowledge" |
  "plans" | "summaries")`. The answer for a session with a checkpoint
  (mode "session") is folded into the summary, under `last_session` with
  `own: true`. The `/clear` recap the SessionStart hook injects shrinks the
  same way, to the checkpoint's goal and next step.
- **Hook answers can be turned on from a config file.** `answers = true`
  under `[hooks]`, in a repo's `.cgh/config.toml` or in
  `~/.cgh/config.toml`, turns on the answer mode that only
  `CGH_HOOK_ANSWERS=1` enabled before. Hooks read the file on every call, so
  sessions already running pick it up at their next search, where the
  variable only reached sessions started after it was set. The variable
  still wins when set, to `1` or `0`.
- **The Claude Code rule is short; the details load on demand.** The
  `.claude/rules/cgh-usage.md` that `cgh init` writes drops from about
  10 KB to 2.3 KB: the tool picker, locate-with-cgh-first, papercuts and
  `resume()`, then the bundled skills by name. Claude Code loads a rules file
  into every session but a skill only when its situation arises; on real
  sessions the full text was followed by a cgh call one time in five.
  Codex, Gemini, Cursor and Bob keep the full guidance. Migration: run
  `cgh init` (or `cgh setup`) again in a repo to rewrite its rule.
- **Tool answers stay small.** Every byte of an answer is re-read on each
  later turn of the session, and real sessions measured `pattern_search`
  at 4.4 KB a call, `file_at_ref` at 7.4 KB, `search_symbols` at 15.8 KB
  and one `file_summary` at 43.7 KB. `pattern_search` now stops at about
  4 KB, groups hits by file and clips each line to about 160 characters
  around the match. `search_symbols` applies `limit` to all kinds together
  (it used to apply it to each kind, up to four times the rows), an exact
  name first. `file_summary`, `file_at_ref` and `search_symbols` stop at
  about 10 KB. A cut answer says `truncated: true`, with `more` or
  `dropped` and a hint on how to narrow. Answers are compact JSON, and rows
  carry `scope` only when some come from a federated child.
  Every other tool now has a ceiling too, about 10 KB, and
  `context_for_task` about 6 KB, its best symbols kept first; what it
  leaves out comes back on the next call with the same `session_id`. On
  this repo
  `find_dead_code` went from 846 KB to 10 KB, `impact_of` on a hub function
  from 150 KB, `knowledge_list` from 73 KB, `find_callees` from 43 KB and
  `context_for_task` from 9 to 16 KB down to under 6. `knowledge_list`
  sets `next_offset` to the first entry left out. A tool given
  `max_tokens` (`impact_of`, `subgraph`) or `budget_kb` (`resume`) keeps
  that budget, and calls from the `cgh` CLI and the hooks get the whole
  answer.
  Migration: `pattern_search` returns `files: [{file, hits: [[line,
  text]]}]` instead of `hits: [{scope, file, line, text}]`, and its `note`
  is now `hint`; `file_at_ref` adds `next_start_line` when it stops early.
- **`resume(session_id)` answers short.** For a session that wrote a
  checkpoint, `resume` now returns that checkpoint, the standing
  instructions, the known dead ends and up to 3 entries matching the task,
  instead of the whole project bundle; `full=True` brings the bundle back.
  The reload instructions no longer send the agent to `knowledge_list`
  after such a resume. In a bench, a resumed agent re-read 10 KB and more of
  other sessions' digests, and once launched a sub-agent to find its own
  checkpoint.
- **PDF, Word, Excel, PowerPoint and CSV are read out of the box.** The
  pdf, docx and xlsx parsers of the cgh-docs plugin are now part of cgh,
  joined by pptx (slide text, tables, speaker notes) and a CSV / TSV
  summary (header, size, first rows; at most 1,000 rows read). Most
  installs had no plugin, so cgh read none of these files before.
  Each format works under fixed limits, and an office file that would
  inflate past 64 MB, or looks like a zip bomb, is skipped before it is
  opened (see docs/PARSERS.md).
  Existing indexes pick the files up on the next index, no full re-parse.
  cgh-docs is no longer published and an installed copy is ignored with a
  notice: uninstall it. These formats no longer count as opaque artifacts.

- **The MCP server is named `cgh`.** `cgh init` and `cgh setup` register
  it as `cgh` instead of `codegraph`, so agents see `mcp__cgh__<tool>` and
  the Claude allow rules are `mcp__cgh` / `mcp__cgh__*`. The product has
  one name everywhere. Migration: run `cgh setup migrate` once per repo
  (`cgh init` and `cgh setup <tool>` do it too). It moves the old entry in
  `.mcp.json`, `.cursor/mcp.json` and `.bob/mcp.json` with its settings
  and renames the `mcp__codegraph` allow rules in `.claude/settings*.json`;
  deny and ask rules keep the original and gain a `mcp__cgh` twin. The
  rename is refused, and the repo stays on `codegraph`, while a deny / ask
  rule in user or managed settings, a hook matcher, or an unreadable
  settings file would stop applying to the new names (`--force`
  overrides). `cgh doctor` flags a repo still on the old name, and fails
  on a refused rename. See [docs/UPGRADING-0.19.md](docs/UPGRADING-0.19.md).

- **Name: cgh, the context graph hub.** The banner, `--version` line,
  README and package descriptions now present cgh as the project memory of
  your coding agents, plus a code and document graph. Nothing to migrate
  beyond the MCP server rename above: the command, the PyPI and npm
  packages, the `codegraph` import and the `.codegraph/` directory keep
  their names.

- **License: Apache-2.0.** cgh, its first-party plugins, the SDK and the
  npx wrapper are now Apache-2.0 only, replacing MIT and CC BY-NC-SA 4.0
  and its SDK and plugin exceptions. Apache-2.0 allows commercial use and
  carries an explicit patent grant, which makes cgh easier to adopt.
  Versions 0.18.x and earlier keep their original license.

### Fixed
- **No console window flashes open per repo on Windows.** The owner was
  launched with `DETACHED_PROCESS`, which allocates a fresh console when
  the parent has none (an MCP client, or a federation parent starting one
  owner per child), so a window flashed open for every repo. It now uses
  `CREATE_NO_WINDOW`, keeping the owner detached and windowless; its
  output already goes to `.cgh/owner.log`.
- **`cgh setup claude` keeps your settings readable and your own
  reindex hook.** Rewriting `.claude/settings.json`, `settings.local.json`
  or `.mcp.json` turned every non-ASCII character in your own entries
  (accented letters or emoji) into `\uXXXX`; they now stay as written. A
  commit hook you wrote yourself that already runs `cgh index` now counts as the
  reindex-on-commit hook, so setup no longer adds a second one and every
  commit reindexes once; a copy an earlier setup added next to it is
  removed. A cgh hook is also recognised when it is not the first command
  of its entry.
- **`pattern_search` reads the same regex and glob on every backend.**
  Without ripgrep, git grep ran the pattern as POSIX ERE, so `\w`, `\d`
  and `\b` found nothing. The pattern is now Python-style everywhere:
  git grep uses `-P` when git has PCRE, else POSIX classes, else the
  Python backend. A glob with no `/` such as `module_*.py` now matches in
  subfolders on every backend, and a glob with a `/` such as `api/**`
  works with ripgrep, where it matched nothing. `ref=` searches get the
  same fix.
- **`pattern_search` answers stay under 2.5 KB.** In a federated project,
  adding the `scopes` note re-wrote the answer as indented JSON with every
  accent escaped, so capped answers reached 4 to 5.7 KB. The answer now
  stays compact, names only the scopes it shows, and its size is checked
  on the text the agent receives. Other federated tools also stay compact.
- **Every tool's size cap now holds on what the agent receives.** Caps were
  measured on the raw answer, but the agent gets it escaped inside a
  structured-content envelope, about 10% larger, so answers arrived over
  their cap (file_summary at 2.1 KB against 2 KB). The caps keep their
  values; a large JSON list is now trimmed under `items` instead of passing
  whole. Every tool also answers compact JSON, with no indentation or
  spaces after separators, so symbol_lookup answers weigh about 23% less.
  Clients that parse the JSON see no change.
- **`cgh pii scan` now finds provider API tokens** (cgh-pii 0.4.1). It
  caught AWS keys but missed Anthropic, OpenAI, GitHub, GitLab, Slack,
  Google and Stripe live keys. Each is now a `secret.*` finding at block
  severity, so `cgh pii scan` exits 1 on them and a guard that blocks on
  secrets stops them.
- **`cgh pii redact` now masks API tokens** (cgh-pii 0.4.2). It only knew
  AWS and private keys, so the tokens `cgh pii scan` reports came out in
  clear text. Every `secret.*` kind of the scanner is now a redaction
  category (`github_token` gives `[GITHUB_TOKEN_1]`), and a hardcoded
  `password = "..."` keeps its name with the value masked. In pseudonym
  mode a secret gets a random pseudonym per run instead of a keyed hash
  of its value, so it cannot be brute-forced from the output.
- **`cgh pii` now catches unquoted secret assignments** (cgh-pii 0.4.3).
  Only `password = "..."` was matched, so a `.env` or shell line such as
  `PASSWORD=hunter2hunter2` was neither reported nor masked. A bare value
  of 8 characters or more now counts, and redaction masks only the value,
  however long it is.
  Prefixed names such as `DB_PASSWORD`, `GH_TOKEN` or `client_secret` now
  count too, quoted or not. `$VAR` and `${VAR}` references, `<placeholder>`
  values, `****`, names ending in `_URL` or `_PATH`, and code such as
  `token = self.token` are left alone.
- **`cgh pii` now catches credentials in URLs and `;`-terminated values**
  (cgh-pii 0.4.4). A password in a URL's userinfo
  (`scheme://user:password@host`) is now a `secret.url_credential` finding
  whatever the variable name, so `DATABASE_URL=postgres://app:...@db` and
  `TOKEN_URL=https://user:...@host` no longer slip past the `_URL` skip;
  redaction masks only the password and keeps the scheme, user and host
  readable. A bare secret value may also end on a `;` (a connection string,
  `Password=hunter2hunter2;`), while a `,`-terminated value stays out so a
  keyword argument in code (`token=access_token,`) is not flagged.
- **A file moved or deleted during `cgh index` no longer aborts the scan.**
  It is skipped. Before, a file that disappeared between the directory walk
  and its turn, for example a ticket another tool was moving, stopped the
  whole index with `FileNotFoundError`.
- **A reindex no longer reports success after a fatal DuckDB error.** When
  the database was invalidated mid-run (a failed checkpoint, a corrupt
  index), `incremental_reindex` still returned `mode: incremental`, marked
  the index fresh and left the poisoned connection cached, so every later
  query failed. The connection is now dropped and reopened, and a run whose
  writes did not all land rebuilds the graph from source (reported as
  `mode: rebuilt_after_fatal`) or fails without marking the index fresh. A
  sanity check after each run also lists half-written files as errors.

## [0.18.0] - 2026-10-13

### Added
- **Shorter tool list on request.** `[tools] expose = "core"` in
  `.cgh/config.toml` makes `tools/list` show 15 core tools, the
  names in `[tools] extra`, and every plugin tool. Some MCP clients load
  every listed tool's schema into the context; this keeps that cost down.
  Hidden tools still answer when called by name, so hooks and scripts are
  unaffected. The default, `"all"`, changes nothing. `cgh status` shows
  the result on a new `Tools` line.
- **Packages and MCP servers in the graph.** The new `packages` MCP tool
  and `cgh packages` list the packages declared by `package.json` (npm,
  pnpm and yarn workspaces) and `pyproject.toml` (uv workspaces too), which
  ones depend on each other inside the repo, who depends on a given
  package, internal dependency cycles, and external dependencies by name
  and spec. They also list the MCP servers declared in `.mcp.json`,
  `.cursor/mcp.json` and `.vscode/mcp.json`: env and header key names and
  the argument count only, never a value. An agent sees how a monorepo's
  packages and tools fit together without reading every manifest.
  Existing indexes are re-parsed once.
- **Rationale comments.** Comments opening with `WHY:`, `NOTE:`, `HACK:`,
  `SAFETY:`, `INVARIANT:`, `IMPORTANT:`, `WARNING:` or `DECISION:`, or
  citing an ADR, are indexed with the function, class or module they
  document, so an agent sees why odd-looking code is that way before it
  changes it. `symbol_lookup` and `context_for_task` carry a short
  `rationale` list, the new `rationale` MCP tool and `cgh why <symbol|file>`
  list them all, and an ADR reference links to its indexed Markdown file.
  Existing indexes are re-parsed once to fill it in.
- **Overlapping open PRs.** `cgh prs overlap` (and the `pr_overlap` MCP
  tool) reads the open pull requests through `gh` and lists the pairs that
  change the same symbols, call into each other's changes, or only share
  files, so collisions show up before review. A missing or logged-out `gh`
  or a repo without a GitHub remote gives a clear message.
- **GraphML export.** `cgh export --format graphml [--out FILE] [--scope
  PATH]` writes the code graph (files, symbols, typed edges, call
  resolution) for Gephi or yEd, on both graph backends.
- **Architecture report.** `cgh report` (and the `architecture_report` MCP
  tool) writes one Markdown page on how the code is put together: the
  subsystems, the files everything leans on and whether tests reach them,
  the single links between subsystems, imports that go up the layers, calls
  with no import behind them, import cycles, and review questions drawn
  from those findings. Deterministic, no LLM; `--out FILE` saves it.
- **Subsystems from how the code connects.** The new `communities` MCP tool
  and `cgh communities` cluster the file graph (imports and calls) into
  communities and name each one from its own files, so an agent sees which
  files form one unit even where the directories do not say. Widely shared
  utility files are listed apart instead of gluing everything together.
  The answer is deterministic, federated per scope and cached until the
  index changes. `architecture_overview` gains a short `subsystems` list,
  and `context_for_task` names the subsystem its best matches belong to.
- **Call rows say how sure they are.** `find_callers`, `find_callees`,
  `impact_of` and `path_between` (its new `hops` list) give each call edge
  a `resolution`: `resolved` when the call's shape fixes the target (same
  file, an import, a known receiver class), `name` for a match on the
  callee's name, `ambiguous` when several definitions share it, `interface`
  through an implemented interface method. An agent can tell the certain
  callers from the guesses. `cgh callers` and `cgh callees` mark the
  guessed rows with `?` / `??`. Works on existing indexes, no reindex.
- **Traversals follow a single interface implementation.** `find_callees`,
  `impact_of` and `path_between` no longer stop at a Protocol or ABC
  method that has exactly one implementation in the scope: they continue
  into it, the step marked `interface`. With several implementations they
  still stop (`find_callees` gives their count). `find_callees` and
  `cgh callees` accept `Class.method` / `module.function`.
- **Token budget for `subgraph` and `impact_of`.** An optional
  `max_tokens` trims the farthest rows first and reports `truncated` and
  `dropped`. Without it the answers are unchanged.
- **Exact doc mentions.** An inline code span naming one identifier
  (`` `verify_token` ``) links the doc section to the symbol of that very
  name; `doc_refs` marks each reference `match: exact` or `heuristic`.
  Existing indexes pick it up as Markdown files are reindexed
  (`cgh force-index` for all at once).
- **Knowledge outcomes.** The new `knowledge_outcome` MCP tool (and `cgh
  knowledge outcome` / `outcomes`) records whether relying on a knowledge
  entry, or on some files, worked: `useful`, `dead_end` or `corrected`.
  Verdicts fade with age (`[cgh] knowledge_half_life_days`, 30 by
  default). Search and list rank useful entries up and corrected ones down,
  each rated hit shows its standing, and `resume` lists known dead ends so a
  new session does not retry a path that already failed. Existing stores
  gain a new table on open; nothing else changes for them.
- **Shared types across federated repos.** The new `shared_types` MCP tool
  and `cgh shared-types` list types defined under the same name in two
  scopes whose fields agree, such as a backend Pydantic model and the
  frontend TypeScript interface mirroring it, with the matched fields, a
  confidence and the fields only one side has. The pairs are deduced at
  query time and marked so: nothing is stored, subrepos are only read.

### Changed
- **`impact_of` follows JS / TS barrels and dynamic imports.** `export *
  from`, `export { a as b } from` and `import('./x')` with a literal
  specifier are now import edges, resolved like any import (tsconfig paths,
  workspaces). A change behind an `index.ts` reaches the barrel's importers
  without spending depth on the chain, each impacted file says `via` which
  link reached it, and `imports_of` rows carry a `kind`. TypeScript
  interfaces and object type aliases are indexed as classes. Existing
  indexes are re-parsed once.
- **Lookup verbs exit non-zero when the name is missing or ambiguous.**
  `cgh lookup`, `cgh callers` and `cgh callees` exit 3 when nothing defines
  the name, and `cgh callees` exits 4, listing the candidates on stderr,
  when several functions share it. Scripts that read exit 0 as "nothing
  found" must check for 3.
- **Built-in filter rebuilt from the language references.** The Python list
  is now the full built-in functions table of the Python docs, and the
  JS/TS list the callable and namespace properties of the ECMAScript global
  object plus the web globals common to browsers and Node (typed arrays,
  `Function`, `eval`, `atob`, `WeakRef`...). A call to one of these no
  longer produces a CALLS edge to a repo function that shadows the name.

### Fixed
- **Windows: no more `~gh-...` skills after an upgrade.** pip and uv can
  leave a replaced folder behind under `~` plus its name minus the first
  letter, and cgh listed and installed it as a skill (`~gh-papercuts` next
  to `cgh-papercuts`). Bundled skills now need a valid name, and the next
  `cgh init` or `cgh setup` removes the copies an older cgh installed.

## [0.17.1] - 2026-10-11

### Added
- **Federated answers name the commit they were read at.** In a project
  with subrepos, the federated MCP tools add a `scopes` map: for each
  scope, the commit and branch checked out, the commit its index was built
  at, and whether the two agree. `cgh federate list` shows the same in a
  `commit` column (in place of the yes/no `git` column), flagging a child
  whose index is behind its checkout. An agent can cite the exact commit
  of a sibling repo it relied on.

## [0.17.0] - 2026-10-11

### Added
- **Graph answers say when the index can't be trusted.** On an index written
  in an older graph format (until the one-time re-parse after an upgrade
  has finished) or copied from another checkout, the graph MCP tools
  (`find_callers`, `symbol_lookup`, `impact_of`, `endpoints`...) add
  `stale: true` and a `stale_reason` to their response. Before, an empty
  answer from such an index looked exactly like "no callers".
- **Read another branch, or a sibling repo, without a checkout.**
  `pattern_search` takes `ref` (a branch, tag or commit, e.g.
  `origin/develop`) and `repo`, and a new `file_at_ref` tool returns a
  file's lines at a ref. Both read straight from git. A frontend worktree
  can now search the API's develop branch without falling back to
  `git grep` / `git show` in a shell. Only this repo and the repos listed
  under the new `[cgh] siblings` key of your global
  `~/.cgh/config.toml` are reachable; nothing is fetched. A
  project's own `config.toml` can't declare siblings, so a cloned repo
  can't open your other repos.

### Fixed
- **After an upgrade, the owner of an open session stopped every 30
  seconds.** An owner that exits because cgh changed on disk deleted the
  markers of the proxies still running, so each owner they started next
  saw no client, stopped after 30 s and cut short the one-time index
  upgrade. The exiting owner now keeps live markers, a proxy registers
  again before starting a new owner, and an owner counts the live proxy
  that started it. This last point also covers sessions still running a
  proxy from before this fix, with no reconnect needed.
- **A file not yet added to git was invisible.** Incremental reindex only
  looked at the files committed at HEAD, so a file an agent had just created
  was never indexed, and was dropped from the graph when the watcher had
  already added it. `pattern_search` missed it too when it ran on `git grep`
  (no ripgrep installed). Both now include untracked files; gitignored
  files stay out.

## [0.16.1] - 2026-10-10

### Security
- **A repo could run its own code as the cgh owner.** The owner, and the
  MCP server and hooks `cgh init` writes when no `cgh` binary is on PATH,
  run `python -m cgh` from inside the indexed repo, so a repo with a
  top-level `cgh/` package was imported in place of the installed
  cgh. They now run Python with `-P`, which keeps the current directory
  off the import path. Re-run `cgh init` in a repo whose `.mcp.json` or
  hooks use the `python -m cgh` form to pick it up.

### Changed
- cgh-bugreport resolves from PyPI again (0.1.3 is published).

## [0.16.0] - 2026-10-10

**Upgrading from 0.15.** The first `cgh index` or owner start re-parses
every file once (about two minutes on a 1,300-file repo). Until then the
`cgh` query commands refuse the old index with `run cgh index`, and a
federated parent warns about each child still on the old format. Expect
far fewer CALLS edges and smaller `impact` results: guessed links and
links into test code are gone, not real callers. To stay on 0.15, pin
`cgh<0.16`. Details, seeds and rollback:
[docs/UPGRADING-0.16.md](docs/UPGRADING-0.16.md).

### Removed
- **cgh-summarize and cgh-classify left the repo.** Their final releases,
  0.3.0 and 0.2.0, stay on PyPI and cgh still loads them
  (`--with cgh-summarize`); older releases are still refused. The
  `summarize-local` example went with them.

### Changed
- **Config keys nothing reads any more load with one notice.** Besides
  `mode = "secure"`, the cgh-summarize keys its 0.3.0 release dropped
  (`allow_pii`, `egress`, `claude_model`, `gemini_model` under
  `[plugin.summarize]`) are named in a single stderr line per process
  (never in hook output) and in `cgh status` and `cgh doctor`. They are
  never rejected; delete the lines. The `cgh init` template no longer
  lists the summarize and classify tables.

### Added
- **Terraform is a real graph now.** `.tf` files are parsed with
  tree-sitter-hcl (new dependency, abi3 wheels) into resource, data,
  module, variable, output, provider and per-entry locals blocks, each
  found by its Terraform address (`cgh lookup var.region`,
  `symbol_lookup("module.iam")`). Every `var.x`, `local.x`, `data.t.n`,
  `t.n` and `module.m.out` an expression uses, nested blocks, strings and
  heredocs included, becomes an edge to the block that defines it in the
  same module directory, and a local `module` source links the block to
  that directory's variables and outputs. `find_callers`, `find_callees`,
  `impact_of` and `cgh impact` answer from these edges. `.tfvars`
  assignments are searchable and point at their variable, and YAML under a
  `contracts/` directory is indexed one entry per key, three levels deep.
  Existing indexes re-parse once on the next index.
- **Remote Terraform modules can be linked to a local checkout.** The
  opt-in `[terraform] module_sources` table in `.cgh/config.toml`
  maps a git or registry source to a directory (the `//subdir` is
  followed), so module arguments and `module.m.out` link to that module's
  variables and outputs. A directory outside the index is read on demand,
  read-only, resources included: `cgh lookup google_x.y` and
  `module.kms.google_x.y` find a block inside the module. Nothing is
  fetched. See docs/CONFIGURATION.md.
- **A pinned `?ref=` is honoured when the mapped directory is a git
  checkout.** Each ref is read from git at that tag, branch or commit (no
  checkout, no fetch), so modules pinned at different refs link to their
  own variables and outputs (`kms@v0.1.0`, `cloud_run@v1.0.1`). A ref the
  checkout lacks falls back to its working tree with a notice in
  `cgh status` and `cgh doctor`, which now list each mapping with the refs
  found and missing (`module_sources` in `cgh status --json`).
- **Callers through an interface.** `cgh callers` and `find_callers` accept
  `Class.method` and `module.Class.method`. For a method implementing an
  interface (a base class, an ABC, or a `typing.Protocol` whose methods
  the class all defines) they also list the callers of the interface's
  method, since a call on `self._kms: KmsClient` links there, each marked
  `via` (`via KmsClient.destroy_crypto_key`). `impact_of` and `cgh impact`
  count those callers too. The CALLS edges are unchanged.
- The call log records who triggered each tool call: `agent` (an MCP
  client), `cli` (a `cgh` command asking the owner), `hook` or `internal`,
  plus the repo root. `cgh stats`, `cgh logs` and `call_stats` show the
  split (new `by_origin` fields; existing fields unchanged), so hook traffic
  no longer reads as agent choices. Existing logs are migrated in place;
  their older rows show as `unknown`. The log stays in
  `.cgh/call_log.db`: cgh sends it nowhere, and crash reports do not
  include it.
- **`cgh endpoints` lists HTTP routes from the shell**, with method, full
  path, handler and `file:line` (`--method`, `--include-tests`, `--limit`,
  `--json`), through the same query as the MCP `endpoints` tool and federated
  the same way. On an index copied from another checkout it refuses with the
  `cgh index` remedy, like `cgh impact`.
- **Endpoints carry their full paths.** A FastAPI or Flask route's router
  prefix and the `include_router` / `register_blueprint` prefixes reaching it
  are composed across files into `full_paths` (one per mount), so
  `endpoints("/v1/donations/{id}/cancel")` or the concrete URL
  `/v1/donations/123/cancel` finds the route agents would otherwise look up
  in openapi.json. Parameter names are ignored, a `{p:path}` catch-all takes
  the rest of the path on an exact match only (ranked after any more specific route), and an `ANY`
  route answers every method filter. A path that matches no full path
  exactly falls back to the routes it is a suffix of
  (`/donations/{id}/cancel`), flagged `match: "suffix"`. A prefix that is not
  a string literal leaves the route without a full path
  (`full_path_partial`). The endpoints of `cgh impact` and `impact_of` carry
  `full_paths` too. Existing indexes re-parse once on the next index.

### Fixed
- **A federated child on an older index format answered short and
  silently.** The parent opens children read-only and cannot upgrade them,
  so a child not yet re-indexed returned fewer results with no error. It is
  now left out of graph answers with a warning naming the child and the
  command to run, and `cgh federate verify` shows it as `outdated`.
- **Two routers of one file declaring the same method and path kept only
  one route.** Endpoints were keyed by file, method and path, so a second
  `@images_router.get("")` replaced the first `@router.get("")`. They are now
  keyed by file, line, method and path (shop-api: 704 to 706 routes).
- **Routes declared in test files mixed with the real ones.** They are now
  tagged as test routes and left out of `endpoints`, `cgh endpoints` (opt in
  with `include_tests` / `--include-tests`) and the endpoints of `impact_of`
  and `cgh impact`, which list the tests to run on their own.
- **A query on an index from an older cgh crashed or answered short before
  the first reindex.** `cgh lookup` or `cgh search` right after upgrading
  printed a database error (a missing `tf_resource` column), and `cgh
  callers`, `callees` and `impact` silently answered from the old graph
  (8 callers instead of 11). Every graph query answering without an owner
  now checks the recorded graph format first and, on an older one, says
  to run `cgh index` once and exits 1; an MCP owner already upgrades the
  index when it starts.
- **`cgh callers Class.method` listed calls on other classes.** A call on
  a local built from a sibling implementation (`kms = InMemoryKmsClient()`),
  on an object a typed factory returns (`fernet = _get_fernet()`, a
  `MultiFernet`), or on an attribute built from a library class imported
  inside `__init__` was linked to every method of the name. Python calls
  on such locals and attributes now resolve to their class (no edge for a
  library class), and a `Class.method` query drops a caller only when its
  receiver's class is known and unrelated (not the class, a base, a
  subclass, an interface it implements, or a mixin composed with it in
  some class). Calls through an interface, on a call result whose return
  type is not annotated, and on receivers of unknown type are still
  listed; `get_event_bus().publish()` is typed by the factory's `-> EventBus`
  annotation, imported or not. The first index after upgrading re-parses
  the repo once.
- **`cgh status` called a copied `.cgh` fresh.** Until the next
  index, a store copied from another checkout answered with the old tree's
  paths while status said `fresh`. `cgh status` (state `copied`,
  `scan.copied_from` in `--json`), `cgh stats` and `cgh doctor` now say
  where it was built and to run `cgh index`; query commands print a
  one-line warning on stderr. A store seeded by `cgh init --from` is not
  flagged.
- **`cgh impact` on a copied `.cgh` answered empty with exit 0.** Its
  diff maps to this checkout's paths while the store holds the old tree's,
  so nothing matched. `cgh impact`, `cgh outline` and `cgh files --check`
  now refuse such a store with exit 1 and say to run `cgh index` (`{"error":
  ...}` on stdout with `--json`); `cgh files` warns like the query commands.
- **Route decorators written over several lines were not endpoints.**
  `@router.post(` with the path on the next line, a `path="..."` argument,
  an empty path (`@router.get("")`) and `@router.api_route(..., methods=[...])`
  are now extracted with their handler, so `endpoints` lists them and
  `cgh impact` reaches them from an edited function (540 to 704 endpoints
  on a FastAPI app). The first index after upgrading re-parses the repo once.
- **A test under a `handlers/` or `services/` directory was classed by that
  directory.** `tests/unit/handlers/test_x.py` counted as an impacted
  handler and was missing from `tests_to_run`. A file under a test
  directory or named like a test (`test_*.py`, `*_test.py`, `*.test.ts`,
  `*.spec.ts`, `__tests__/`) now always gets the test role; custom
  `[roles]` rules still come first.
- **The `cgh status` "Module sources" row showed the indexed mapping after
  an edit.** It now shows the mapping from the current config and marks a
  changed or new entry `pending reindex`, with the path it was indexed
  under.
- **`cgh add-dir <path>` failed.** A path in place of the action now adds
  it, as `cgh add-dir add <path>` does; `add`, `remove` and `list` work as
  before.
- **Editing `[terraform] module_sources` needed a deleted `.cgh`.** A
  changed mapping, or a pinned ref now resolving to another commit, makes
  the next `cgh index`, incremental reindex or owner start parse the
  Terraform files again; scan metadata keeps a fingerprint of both. The
  first index after upgrading re-parses the repo once.
- **Terraform module inputs were invisible to name search.** Each argument
  of a module call is now an entry, `module.kms.<argument>`, so `cgh search`
  and `search_symbols` on an input name land on the call, and
  `find_callees` on it reaches the module's variable. `cgh search` lists
  Terraform blocks at all now, as `search_symbols` did. String values stay
  in text search.
- **`moved` blocks were not linked.** `moved`, `import` and `removed`
  blocks now reference the addresses they name, so `find_callers` and
  impact on a resource or module list them.
- **`cgh impact` on one line of a `.tf` file reported every file of its
  directory.** Terraform impact now starts from the blocks the diff
  touches and follows only the blocks that reference them (one changed
  line in shop-infra's staging `kms.tf`: 29 files before, 6 now), and
  lists contracts entries that mention a changed address under `related`.
  `impact_of` on a `.tf` path is block-precise too.
- **`cgh add-dir` printed success and wrote nothing** when config.toml had
  no `[cgh]` table, or only the commented `extra_dirs` line of the
  default template. `add-dir`, `add_directory`, `federate add/remove` and
  `clean --drop-extra-dirs` now edit the key in place: the table is created
  when missing, comments and other tables are kept, and a write that does
  not read back fails with an error instead of a success line. `federate`
  no longer rewrites the whole file, which used to drop comments and break
  nested tables such as `[plugin.codegen]`.
- **A copied `.cgh` kept the old root's nodes.** `cgh index` on a
  store built in another directory upserted the new paths beside the old
  ones, so every caller showed up twice. Every index entry point now
  rebuilds from scratch when the recorded root differs, or when a store
  without one holds files outside the root and its extra dirs.
- **`cgh impact` marked every symbol of a changed code file.** The diff
  hunks now select the innermost functions and classes they touch: an edit
  inside a method marks that method only, and its class counts as changed
  only when a hunk touches the class's own lines (an attribute, the bases).
  The blast radius is the callers of the changed symbols, plus the file's
  direct importers when a class changed (a one-line edit of a method in
  shop-api's `order_manager.py` marked 37 symbols and 210 impacted
  files before). The tests to run and the endpoints follow the same walk:
  the tests and route handlers that reach a changed symbol, not every test
  importing the file or every route of a router file holding a caller
  (that edit: 14 tests and 11 endpoints before, 3 and 1 now). A change
  outside any symbol keeps the whole-file radius. Changed lines are read
  from the same diff as the file list, so uncommitted edits are precise
  too; a `.tf` edit not yet committed used to count as a whole-file change
  (one module argument of shop-infra's `module.kms`: 8 entries marked
  changed before, the call and that argument now).
- **A full index hashed untracked and extra-dir files one subprocess at a
  time, and searched the text index without an index on the file path.**
  Both are batched or indexed now, with the same graph: shop-api
  indexes in 117 s instead of 130 s, shop-infra with terraform-modules in
  4.7 s instead of 6.3 s.
- **A federated worktree could read another ticket's branch.** When a repo
  is a linked git worktree, federation replaced each configured child with a
  worktree of that child sitting in the same directory. In a layout where all
  ticket worktrees share one directory, it picked an arbitrary ticket of the
  other repo instead of the configured seed. Only a child configured by its
  main checkout is now replaced, and only when exactly one sibling worktree
  qualifies; otherwise the configured path is used.
- **TypeScript and JavaScript classes had no bases.** `extends` and
  `implements` were never read, so INHERITS was empty for TS, JS and TSX,
  and `this.f()` / `super.f()` could not follow the base class. Type
  arguments are dropped (`extends Store<T>` links to `Store`). Classes in
  `.vue` files and `abstract class` declarations are still not indexed.
  The first index after upgrading re-parses the whole repo once.
- **Python generic bases were dropped.** `class A(Base[T])`,
  `Generic[T]`, `mod.Base[T]` and `Base[int, str]` now record `Base`,
  `Generic` and `mod.Base` like their plain forms.
- **Indexing on the DuckDB backend was slow without pandas.** DuckDB
  searched the whole import path for pandas twice per query parameter;
  cgh now makes that lookup fail at once when pandas is not installed. A
  full index of a 1,300 file repo takes about a third less time.
- **cgh-bugreport refused about one crash report in 50,000** (0.1.3). Its
  random report id could look like an international phone number, which
  its own PII tripwire then rejected, with a message blaming cgh-bugreport.
  The id now starts with a letter.
- **`find_callers` and every tool built on CALLS edges silently missed
  callers in other files.** A call into a file indexed after the caller was
  never linked, and saving the callee's file erased all its callers in other
  files until the next full index. Call sites are now stored, so edges are
  resolved from both ends whatever the order. No action needed: the first
  index after upgrading (`cgh index`, or the owner's start) re-parses the
  whole repo once.
- **CALLS edges linked a call to every function of the same name.**
  `data.get(...)` landed on any `get` in the repo, `atexit.register` on
  every `register`, production code on test doubles, and an imported name
  on its look-alikes in other modules, so `find_callers` and `impact_of`
  were mostly noise on common names. Python and TS/JS calls now follow
  their shape and imports: `f()` goes to the definition the file imports
  (aliases included), `self.f()` to the class and its bases, `module.f()`
  to that module, `obj.f()` only to methods, and calls into third-party or
  standard library modules get no edge. Code outside tests never links
  into test files. Calls the old rule hid behind a same-named local
  function (a router calling the handler method of the same name) are now
  linked. The first index after upgrading re-parses the repo once.
- **A call on a typed attribute went to the wrong class.**
  `self.manager.get_by_id()` with `manager` a `ReceiptManager` landed on
  the `get_by_id` of whatever other manager the file imported. An
  attribute typed in its class (annotation, `self.x = C(...)`, annotated
  `__init__` parameter; in TypeScript a typed field or a constructor
  parameter property) now resolves to that class's method or the nearest
  base defining it, and a call on a library type gets no edge. The first
  index after upgrading re-parses the repo once.
- **`cgh impact` and `impact_report` ignored CALLS.** The blast radius and
  the tests to run came from module-level imports only, so a test importing
  the changed module inside a test function was not listed. Both now also
  follow imports made in function bodies and the callers of the changed
  files' functions over CALLS (up to three calls away). The report keeps
  its shape.
- **`cgh impact --since <ref>` ignored uncommitted work.** It compared
  commits only, so `--since HEAD` reported nothing on a dirty tree. It now
  compares the working tree, as its help says: staged, unstaged and
  untracked files count.
- **Inheritance, docs references and route handlers had the same blind
  spot.** A base class, a function or class mentioned in a Markdown doc, or
  a file a doc links to was missed when defined in a file indexed later, and
  saving that file dropped the links from other files. These now hold
  whatever the order and after saves. An endpoint whose handler lives in
  another file (a Django `urls.py` pointing at `views.user_detail`) is now
  linked to it when the route file imports that module. Existing indexes
  re-parse once automatically, as above.
- **Coming back from a rollback to 0.15 no longer leaves stale edges.**
  cgh 0.15 can read and update a 0.16 index, but files it saves or deletes
  lose the edges other files had into them and keep their old stored
  references. Each file is now stamped when indexed, and the next index or
  owner start parses again the files an older cgh touched. Interrupting
  the one-time re-parse is safe: it starts over on the next run. See
  `docs/UPGRADING-0.16.md` for the rollback steps.
- **`cgh status` said "fresh" for an index that still needed its
  one-time re-parse**, and kept saying it while the re-parse ran. It now
  reads `outdated` (with the command to run) or `reindexing`; `--json`
  gains `scan.state`, `scan.indexing`, `scan.graph_format`,
  `scan.graph_format_current` and `scan.format_outdated`, and
  `scan.fresh` is false until the re-parse is done. `cgh stats` and the
  `scan_status` tool follow. `cgh doctor` shows an outdated index as a
  `!!` line that never fails `--strict`.
- `cgh init --from` now says up front when the source index is in an
  older graph format: the seed is then followed by a full re-parse, slower
  than a fresh index, and reindexing the source first makes seeds cheap
  again.
- `cgh callers` on a name with several definitions repeated the list of
  candidate files on every row (one repo went from 710 to 3,794 lines).
  Callers are now grouped under each distinct list, printed once. The
  `find_callers` tool output is unchanged.
- `cgh graph` waited 15 seconds or more on a stuck owner, ignoring
  `CGH_OWNER_TIMEOUT`, then tried the locked graph. It now uses that
  timeout and exits with the same hint as `cgh lookup`.
- `cgh lookup`, `cgh search`, `cgh files` and `cgh stats` no longer stall
  for about 12 seconds while an agent session runs. They now ask the running
  owner, like `cgh callers` does since 0.15.0, and answer from the graph:
  `stats` shows its node and edge counts again instead of a lock notice, and
  `files` lists files that define no symbol. Without an owner nothing
  changes. MCP side: a new read-only `indexed_files` tool, a `name` on each
  `symbol_lookup` definition, `edges` in `live_graph_stats`, and optional
  `kinds` / `name_only` arguments on `search_symbols`; existing fields are
  unchanged.

## [0.15.0] - 2026-10-08

### Removed
- **Breaking: secure mode is gone.** Its guarantees rested on a regex PII
  detector that misses too much to promise anything. `mode = "secure"` in
  `config.toml` is now ignored, with a one-line notice on stderr and in
  `cgh status` and `cgh doctor`; delete the line. `cgh init --secure` still
  parses and only prints a deprecation note. Who is affected, the upgrade
  command, old findings and rollback:
  [docs/UPGRADING-0.15.md](docs/UPGRADING-0.15.md).
- **Breaking: cgh no longer blocks agent file access.** The guard hooks
  (`cgh _hook_guard`, `cgh _hook_guard_codex`) now always allow, and cgh no
  longer writes `Read()` deny rules or a `.bobignore` block. Use your agent's
  own permission rules to keep files out of reach. `cgh init`, `cgh setup`
  and `cgh guard` remove the guard hooks an older cgh wrote. The deny rules
  and `.bobignore` block it wrote still protect files, so they stay, with a
  count and the command that removes them: `cgh guard --remove-rules`
  removes exactly those. The plugin API's `sync_static_rules` writes and
  removes nothing.
- **New findings are no longer pseudonymized at rest.** Pseudonyms already
  stored stay as they are; there is no migration.
- **Breaking: `cgh[plugins]` installs cgh-docs, cgh-codegen and cgh-bugreport
  only** (`cgh[full]` likewise, plus the langs and lsp extras). The pii,
  vision, summarize and classify scanners ran on every index for findings
  agents rarely read. Upgrade with
  `uv tool install --force -U "cgh[plugins]"`; without `-U`, uv keeps the
  plugins it already resolved. cgh-pii and cgh-vision still install by name:
  `uv tool install --force -U "cgh[plugins]" --with cgh-pii`.
- **Breaking: the standalone binaries carry the same default set.** The
  sealed build (`cgh`) bundles cgh-docs, the egress build (`cgh-egress`)
  adds cgh-codegen and cgh-bugreport. cgh-pii, cgh-classify and
  cgh-summarize are no longer bundled; install cgh with Python for them.
- **cgh-summarize 0.3.0 and cgh-classify 0.2.0 are final releases, frozen.**
  cgh-summarize keeps local backends only (Ollama, a loopback
  OpenAI-compatible server); the `claude -p` and other agent CLI backends
  and its egress gate are gone. Agent-written summaries (`cgh artifact note`,
  `knowledge_record`) cover the use case.

### Changed
- **Breaking: `fetch_and_index` and `cgh fetch` need `allow_fetch = true`**
  under `[cgh]` for everyone. Assist mode used to allow them by
  default.
- **Breaking (SDK): `egress_decision` defaults to the assist behavior.**
  Passing `mode` is deprecated and emits a `DeprecationWarning`;
  `mode="secure"` still applies the allowlist for now.
- The cgh-codegen gate defaults to `open`; set its
  `egress = "strict"` for the allowlist. Any other value now fails closed
  to `strict`. cgh-bugreport always shows the
  payload before sending unless `--yes`.
- **Breaking: plugins no longer scan at index by default.** cgh-pii 0.4.0,
  cgh-vision 0.6.0 and cgh-classify 0.2.0 register their index-time scanner
  only with `scan_on_index = true` under `[plugin.<name>]`; cgh-summarize
  0.3.0 has none. cgh-pii checks secrets only unless `pii = true`: regex
  secret detection is precise, regex PII detection is not.
- A plugin whose `register()` fails after registering a CLI verb, scanner or
  MCP tool no longer leaves them behind; `cgh plugins` reports it broken.
- **cgh refuses first-party plugins too old for it**: cgh-pii before 0.4.0,
  cgh-summarize before 0.3.0, cgh-classify before 0.2.0 and cgh-vision
  before 0.6.0 are not loaded, since they relied on secure mode or scanned
  on every index. `cgh plugins` reports them broken and `cgh doctor` lists
  them, with the upgrade command. Third-party plugins are not affected.

### Added
- **cgh-codegen refuses to send known secret formats to any model**
  (0.1.2). The reference, a file being extended and the spec are checked
  with built-in regex patterns (private keys, AWS and GCP keys, GitHub,
  Slack, Stripe and bearer tokens, hardcoded credentials) for every
  backend, with no dependency on cgh-pii or on index-time findings. The
  refusal names file and line, never the value. It is best effort, not a
  guarantee: a secret in a format it has no pattern for is sent.
- **`cgh pii scan [PATH...]`** (cgh-pii 0.4.0) reports secrets on demand in
  files git does not ignore, `--pii` adds the PII patterns, `--json` for
  tools. It exits 1 on a private key or cloud key, so it can gate CI. It
  knows three regex shapes (AWS access key ids, PEM private keys, hardcoded
  credentials), so a clean run is best effort, not proof of no secret.
- **`cgh search --text "<prose>"` searches the full-text index with a
  sentence.** Looking up a ticket's prose meant importing the internal search
  function by hand, and a sentence passed as is matched nothing because every
  word was required. `--text` drops English and French stopwords, splits
  elided articles (`l'utilisateur`), matches any remaining term ranked by
  bm25, and takes `--limit` and `--json`. It reads the index read-only, so it
  works while the owner runs. The `fts_search` MCP tool now retries a query
  that matches nothing as written the same way; its response is unchanged.
- **`cgh knowledge promote` recognises what it already carried and follows
  revisions.** Each promoted entry now records its source worktree and its id
  there, so an entry revised on the branch (`supersedes`) replaces its earlier
  copy in the main checkout instead of sitting next to it, and a re-run never
  brings back an entry the main checkout has since replaced. `--from` defaults
  to the current directory; new `--dry-run`, `--json`, and `--archive DIR`
  (every row of the source store as JSON lines, written before promoting).
  `--kinds` is now the exact list, without plain notes added on top.
  `knowledge_list`, `knowledge_search` and the resume bundle give a promoted
  entry a `provenance` object (branch, PR, worktree, origin id, promoted_at);
  other entries are unchanged.

### Fixed
- **The standalone binary crashed when indexing any markdown, docx, pdf or
  xlsx file** (`table md_section has no column named kind`). The section
  kind column was added to the DuckDB schema only; the SQLite schema the
  binary uses now has it too, and an existing SQLite graph gains it on open.
- **Agents searched the code with `knowledge_search`.** An IBM Bob
  session used it for a whole task, because its description spoke of
  looking up "a pattern by keyword". The knowledge tools now say they hold
  notes, not code, and point to the code tools; `fts_search` says it takes
  a sentence in French or English; and a short "which tool answers which
  question" guide leads the MCP server instructions and the usage rules
  `cgh setup` installs for every agent. Rerun `cgh setup <agent>` to
  refresh installed rules.
- **Opening a knowledge store held its write lock until the next write.** Any
  other process writing the same store, such as a CLI command or a hook next to
  a running owner, waited five seconds and failed with "database is locked".
- **cgh could fail to start with pydantic 2.14** when an older fastmcp was
  installed: fastmcp before 2.12 imports a pydantic helper that 2.14 removed,
  and with fastmcp before 2.13 the owner could not start at all. The fastmcp
  floor is now 2.13.
- **Links to `github.com/altikva/cgh` were dead.** The footer of the
  HTML that `cgh graph` writes and the header of a generated `config.toml`
  pointed there; they now point at `github.com/altikva/cgh`.
- **`cgh impact`, `callers`, `callees` and `outline` failed while an owner
  ran**, so during every agent session. The owner holds the graph lock, so
  they now ask it over HTTP (a new `impact_report` MCP tool serves
  `cgh impact`) and open the graph themselves only when no owner answers.
  Output is unchanged. A silent owner times out after 30s
  (`CGH_OWNER_TIMEOUT`) with a pointer to `cgh doctor --owner` and `cgh stop`.
  An owner started by an older cgh, which lacks the tool, makes them exit at
  once with a pointer to `cgh stop` instead of waiting on the graph lock.

## [0.14.5] - 2026-10-07

### Added
- **`cgh doctor --owner`, a probe for supervisors.** It exits 1 only when a
  repo's owner process is alive but no longer answers, and 0 otherwise,
  including when no owner runs: an owner lives only while an agent needs it,
  so the probe never starts one. An owner that is still starting or busy
  indexing counts as healthy. The integrations guide shows a Spero policy
  that stops a stuck owner and leaves the restart to the next agent call.

### Fixed
- **Bob IDE: the `UserPromptSubmit` and `PreCompact` hooks failed and blocked
  the event.** The hook commands cgh writes end with a `# marker` comment. A
  host that runs them without a POSIX shell passes the marker as arguments,
  cgh exited with a usage error, and Bob treats that exit code as a block.
  Hook commands now ignore anything that follows them, so upgrading cgh fixes
  existing `.bob/settings.json` files without a re-init.

## [0.14.4] - 2026-10-07

### Fixed
- **A fatal DuckDB error left every graph call failing until `cgh stop`**, and
  `scan_status` kept reporting the index as fresh. It happened when the file
  watcher re-indexed a saved file, or a tool read the graph, and DuckDB
  invalidated the database. cgh now rebuilds the graph from source by itself
  on those two paths as it already did during a reindex: the watcher rebuilds
  at once, a tool call starts the rebuild in the background and says so, and
  the index is not reported fresh until the rebuild is done. Knowledge,
  memory and config are untouched.
- **`cgh init` and the skill install failed on a WebDAV or network drive** on
  Windows with `FileExistsError`: such a drive can report a folder as already
  existing before it shows up as a directory. Creating `.claude`, `.cursor`,
  `.bob` and the skill folders now retries briefly instead of failing.

## [0.14.3] - 2026-10-06

### Added
- **A Claude Code `/clear` no longer loses the task in progress.** At
  `SessionEnd` and `PreCompact`, cgh reads the session transcript and records
  a digest without calling the model: the last requests, the files edited, the
  commands run and the end of the last answer. After a `/clear`, the new
  session starts with a short recap of the previous one and can continue it
  with `resume`, and the user sees a one-line notice that the recap was
  loaded. A new `cgh-checkpoint` skill (`/cgh-checkpoint`) has the model
  write the goal, what is done, the decisions and the next step before
  clearing.
- **IBM Bob sessions save to cgh before they are compacted or closed.** Bob
  compacts a task around 190k tokens and caps it at 270k without telling the
  model. `cgh setup bob` now also writes session hooks into
  `.bob/settings.json`: the model gets its session id at start, cgh journals
  the files and commands of the task and turns them into an automatic digest
  on Stop and PreCompact, and after 40 tool calls without a checkpoint the
  next prompt asks for one. An opt-in `[bob] checkpoint_gate` blocks a tool
  call until the model saves. Existing hooks in that file are kept.

### Fixed
- **Bob: cgh's MCP server worked only after manual tweaks**, especially on
  Windows. `.bob/mcp.json` now sets a 120 s timeout (Bob's 60 s default is
  shorter than a cold Windows start, and a timed-out call makes Bob kill the
  server) and pre-approves cgh's read and index tools; deleting knowledge,
  fetching a URL and adding a directory still ask first. A longer timeout or
  tools approved by hand survive a re-init.
- **Accented text came out garbled on Windows**: the MCP stdio bridge used the
  ANSI codepage instead of UTF-8 in both directions. It is UTF-8 now.
- **`cgh init` crashed on a Windows console** that could not print the
  spinner, and **without git on the PATH**. Both now degrade instead.
- **Bob skipped two bundled skills** (cgh-artifacts, cgh-papercuts): their
  descriptions were invalid YAML. They are quoted now.
- **cgh's Claude Code hooks failed on Windows** with "cghw.EXE: command not
  found": init wrote the launcher as `C:\Users\...\cghw.EXE`, and Claude Code
  runs hook commands through Git Bash, which reads the backslashes as escapes.
  The error was non-blocking, so the hooks silently did nothing. Hook commands
  now use forward slashes, and re-running `cgh init` replaces the broken ones.
- **`cgh init --from` could take twenty minutes**: the index it runs after
  the seed called the LLM summarizer for every changed file, one `claude -p`
  each, so a seed source that lagged behind turned seconds into minutes. A
  CLI index (`cgh index`, `init`, `force-index`) now builds the graph and
  search index only; `cgh summarize` backfills summaries.
- **`init --from` re-enabled plugins the checkout had disabled**: the seed
  copied the source's config over the target's, `[plugins]` included. The
  target's own `[plugins]` table is now kept.

## [0.14.2] - 2026-09-29

### Fixed
- **Deleted files stayed searchable forever**: when a graph was rebuilt with
  the search index kept (a backend migration, a corrupt-graph recovery), the
  files already gone kept their search rows, and `context_for_task` and
  `search_symbols` kept returning them. `init --from` then copied them into
  every seeded worktree. Every index now drops the search rows of files the
  graph does not hold, so existing stores clean themselves on their next index.
- **A half-built index stayed half built**: an index killed partway (a
  stopped owner, a killed hook) records no scan, and an owner started without
  `--reindex` served that partial graph indefinitely. An owner now finishes
  the index whenever no completed scan is recorded.
- **`init --from` seeded under a running index**, which kept writing into
  the store being replaced. It now refuses and says which process to wait for.
- **`cgh reset` stopped every cgh server on the machine**, not just its
  repo's, so a reset in one worktree took down all the others. It now stops
  only the owner of the repo being reset.
- **`find_callers` listed the same caller twice** when several functions
  share the name, such as a method and its test double: calls are matched by
  name, so the caller links to both, and each link showed as its own identical
  row. Each caller now appears once, with `targets` naming the files of the
  matched definitions.
- **Two re-indexes of one file at the same moment collided in DuckDB**
  ("Conflict on tuple deletion"), such as the watcher reacting to a save while
  a reindex touched the same file. Single-file indexing now waits its turn on
  the repo's index lock.
- **The git-hook reindex ran the LLM summarizer on every file**, even in a
  worktree whose config disabled it: the hook read the plugin settings when it
  started, and a script that wrote `[plugins] disabled` right after the
  checkout came too late. A dozen fresh worktrees meant a dozen `claude -p`
  storms. The hook reindex is now structural only (`cgh summarize` backfills),
  and a plugin disabled in the config stops scanning without a restart.
- **`cgh force-index` crashed on start** with an ImportError, so the verb
  for repairing a wrong index could not run at all. It runs again.
- **A tool call slower than 60 seconds ran up to three times**: the
  `cgh serve` bridge between the agent and the owner gave up waiting after
  60 seconds, took the silence for a dead owner and sent the same request
  again, twice. The owner ran every copy. A slow `codegen_write` generated and
  wrote its file three times, the later copies overwriting the earlier ones,
  and a long reindex could run beside a copy of itself. A request is now only
  sent again when it never reached the owner, and the bridge waits for the
  answer as long as the tool runs.
- **`cgh init --from` failed on some DuckDB stores** with "Failed to delete
  all rows from index": moving the stored paths rewrote key columns in place,
  and DuckDB lost index entries doing it, although the source store was
  sound. The new checkout's graph is now built fresh and filled with the
  paths already moved, so no key is ever rewritten. It is also faster.
- **cgh-codegen 0.1.1: a file written during generation was overwritten**:
  codegen checked the target before calling the model and wrote after, and
  the call can take minutes. A file created or edited in between, by hand or
  by another call, was replaced without a word. The target is now checked
  again at the moment of writing; if anyone else touched it, it is left as is
  and the call fails and says so.
- **`pattern_search` found nothing with a brace glob** such as `*.{ts,vue}`
  on a machine without ripgrep: git and the Python fallback do not understand
  braces, so the glob matched no file and the search came back empty without
  an error. Braces are now expanded into one pattern per alternative.
- **Every owner start re-indexed the whole repo**: `--reindex` ran a full
  index even when the store was already indexed, so each start re-parsed every
  file; with a dozen worktree owners starting together the machine saturated,
  and two full indexes of one worktree could run side by side (init, then the
  owner). An owner now starts with an incremental pass that only reindexes
  what changed, and falls back to a full index only when there is nothing to
  compare against. Only one index of a repo runs at a time: a second one is
  skipped and says which process holds the repo.
- **`scan_status` looked empty during a first index**: `indexed_sha` stays
  null until the index completes, which read as "never indexed". It now
  reports `indexing` (the process and start time) while an index is running.

## [0.14.1] - 2026-09-28

### Added
- **`cgh init --from <checkout>` seeds a new checkout from an existing one**: a
  fresh worktree started empty and paid a full index before an agent could ask
  it anything, which on a large repo is minutes per ticket. Init now copies the
  graph, the search index and the knowledge store from another checkout of the
  same repo, moves every stored path to the new root, and reindexes only the
  files that differ. The source's owner must be stopped first, since the
  graph's writer holds an exclusive lock; init stops the new checkout's own.
  Federation links are not carried: the source's `subrepos` point at other
  repos' checkouts on their own branches, so the new checkout starts
  unfederated and init prints the `cgh federate add` lines to restore them.
  Without the flag nothing changes.
- **`cgh knowledge promote --from <worktree> --to <checkout>`**: a per-ticket
  worktree accumulated the learnings for that ticket and took them to the bin
  when it was torn down. Promote carries the durable ones into the main
  checkout at merge, skipping session digests and auto-checkpoints, and records
  where each came from (branch, commit, pull request, session). Re-running it
  promotes nothing new, so it is safe to call from a merge script.
- **`cgh doctor --strict` exits non-zero when a blocking check fails**, so CI
  and setup scripts can gate on a healthy store instead of parsing the table.
- **Shell code searches get the same cgh hint as Grep**: the hint that points
  an agent from Grep to cgh's symbol search never saw the same lookup typed as
  a shell command, and agents drift off cgh exactly that way, with `git grep`,
  `grep -r`, `rg` or `sed -n` on a source file. `cgh init` now also installs a
  Bash hook that names the cgh tool answering the command, and the installed
  usage rule, skill and server instructions say so too. The hint is advisory
  and never blocks; searches through logs, configs or piped output stay silent.
  Re-run `cgh init` in an existing repo to add the hook.

### Fixed
- **The npx package (`@altikva/cgh`) was stuck at 0.13.0**: 0.14.0 bumped
  the Python version but not the npm wrapper's, and the npm publish refuses a
  mismatch with the tag, so 0.14.0 never reached npm. The wrapper and the
  Claude Code plugin manifests now carry 0.14.1, and a test fails any pull
  request where one of them drifts from the Python version.
- **`context_for_task` occasionally failed with `KeyError: 'dst_name'`**: an
  owner answers several tool calls at once, and on the DuckDB backend two graph
  queries running at the same moment could each get the other's result, so a
  lookup of what a function calls came back with the columns of a lookup of
  who calls it. Rare, and more likely on long tasks. Graph queries in one
  owner now run one after another, which DuckDB was already doing for
  execution, so nothing gets slower.
- **Symbol search failed with "database disk image is malformed"**: rebuilding
  the search index stored symbol names in a different form from the one later
  deletes remove, so every delete after a rebuild left dangling entries, and a
  ranked search that reached one failed. `context_for_task` was the usual
  victim. The repair routine that runs on a damaged index was itself doing
  those rebuilds, so it kept the damage coming. Rebuilds now store names the
  way deletes expect, each store is repaired once the first time the new
  version opens it (well under a second), and a search that still meets a
  damaged index repairs it and retries instead of failing the tool.
- **`resume` returned no knowledge in a busy store**: the bundle filled its
  knowledge slots with the most recent entries whatever their kind, so in a
  store dominated by automatic session checkpoints the real learnings, being
  older, never surfaced and a resuming agent restarted from zero. Digests are
  now kept out of that bucket, which is what the digest section is for.

## [0.14.0] - 2026-09-22

### Added
- **cgh-codegen ships as a first-party PyPI plugin**: the code-generation
  plugin was local-path only, installable just from a dev checkout. It now
  publishes to PyPI on release like the other first-party plugins and joins the
  `cgh[plugins]` and `cgh[full]` bundles, so `pip install "cgh[plugins]"` gets
  it too. It stays inert until a backend is configured.
- **`owner.log` lines carry a timestamp**: a background log line recorded its
  level and logger name but not the time, so an error could not be placed
  against a specific event, a crash window or an owner restart. Lines now lead
  with the date and time.
- **Worktree-aware init and federation**: across git worktrees, `cgh init`
  keeps its own files out of the worktree's git tracking, and federation
  resolves a child to its sibling worktree rather than the child's main
  checkout, so a multi-worktree layout indexes the tree the agent is in.
- **Rust `mod` declarations become import edges**: Rust has no import
  statement for a crate's own files, the parent module declares the child with
  `mod foo;`, and the parser ignored those. A crate's file tree stayed
  disconnected whatever its `use` lines said. On ripgrep this is 87 more
  resolved edges and internal import coverage rising from 28% to 35%. Inline
  `mod foo { }` declares nothing outside its file and gets no edge.
- **`cgh codegen gen --extend` adds to an existing file**: generation could
  only create a file, so growing one meant writing it by hand. The target now
  goes to the model as the text to add to and the model returns only the block
  to append, so the existing content never passes through the model's output.
  A failed `--verify` restores the original rather than leaving a damaged file.
- **Go and Rust imports resolve to edges**: both parsed their imports and
  resolved none, so their file graphs were nodes without edges. A Go import
  names a package directory through the module path in `go.mod`, so only the
  module's own packages resolve and the edge points at the file naming the
  package. A Rust `use` path names a module, resolved as `<path>.rs` or
  `<path>/mod.rs`, with `crate::` starting at the crate root and `self::` and
  `super::` walking from the importing file; grouped imports and `as` aliases
  are cut back to the path first. The standard library, third-party modules
  and external crates stay unresolved, because an edge to code that is not in
  the repo would be a lie about it.
- **A Rust grouped import counts as one import per module it names**: the
  parser collapsed `use crate::{a::X, b::Y}` into a single entry whose text
  carried the braces, so the idiomatic form of the language resolved to
  nothing. The use tree is walked now and each member becomes its own import,
  which is also what makes them resolvable. On BurntSushi/ripgrep this took
  the import graph from 9 to 99 edges.
- **Java imports resolve to edges**: a Java package maps to a directory chain
  under a source root, and that root is per module, so anchoring on the repo
  root missed every Maven and Gradle layout. The resolver climbs from the
  importing file to the ancestor ending `src/main/java`, `src/test/java` or
  `src`, then drops trailing segments so a static member import and a nested
  class both land on the file holding the outer type. A wildcard arrives as
  the package alone and stays unresolved rather than inventing an edge. On
  google/gson this took the import graph from 0 to 344 edges, coverage
  reported as `java 390/2,674`, the remainder being the JDK and third-party
  packages that are not in the repo.
- **The graph colours the languages a repo actually holds**: the three most
  present take the palette slots and everything else folds into the neutral,
  so a Java or Go repo no longer paints every node "Other". Three is the cap
  the palette validates for a node-link diagram, where any two nodes can sit
  side by side.
- **`cgh artifact`, a read-through cache for files cgh can't parse** (PDFs,
  images, office documents): after an agent opens one with vision or an
  extractor, it saves a summary; the next session recalls it instead of paying
  the read again. The Read pre-hook surfaces a saved summary automatically, and
  flags it stale when the file's hash no longer matches, so a changed file gets
  re-read. `cgh artifact recall`/`list` is the human and external-agent surface;
  connected agents use the knowledge tools, guided by a bundled `cgh-artifacts`
  skill that `cgh init` installs.

### Fixed
- **Rust `self::` and `super::` resolved one level too high**: both walked from
  the importing file's directory, which is only right for a crate root or a
  `mod.rs`. A `src/foo.rs` declaring `mod bar;` means `src/foo/bar.rs`, and
  Cargo also treats every file directly in `tests/`, `benches/`, `examples/`
  and `src/bin/` as a crate root. Whole module trees pointed at the wrong
  directory, and `super::` reached the crate root instead of the parent module.
- **A generated file containing Markdown fences was silently truncated**: code
  extraction stopped at the first closing fence, so a file with a fence of its
  own (a test building a fenced model reply, a docs generator) was cut off,
  often mid-string. Extraction now runs to the last fence when the reply holds
  more than the outer pair.
- **The resume bundle came back without its knowledge after a compaction**: a
  long standing instruction plus a few digests could spend the whole budget
  before the knowledge section, so a cleared session reloaded an empty bucket
  that read as lost memory. Knowledge now holds a reserved share of the budget,
  the digest list prefers a content-bearing digest over the contentless
  auto-checkpoint marker, and every section that drops entries to the budget
  reports the count instead of returning a silent empty list.
- **A model-written session digest was hidden behind an empty marker**: the
  resume bundle drew its digests only from rows tagged `session-digest`, so a
  digest written before that tag existed (a plain note carrying only a session
  id) fell into the knowledge bucket while the contentless auto-checkpoint took
  the digest slot and read as lost memory. Such digests are recovered into the
  digest bucket now.
- **PreCompact and SessionStart lifecycle hooks could silently never fire**:
  `cgh init` wrote them with no `matcher` key, which Claude Code can treat as
  undefined, so the auto-checkpoint never ran. The hooks always carry a matcher
  now (empty means every trigger), and a SessionStart after a compaction nudges
  the model to record a real digest, since PreCompact cannot inject one itself.
- **An owner could lock another repo's session store across git worktrees**:
  the per-repo owner served from its launch directory rather than its `--root`,
  so state that falls back to the current directory (the call log, findings,
  full-text search) was read and written under the wrong repo when an agent
  worked across sibling worktrees. The owner pins its working directory to
  `--root` now.
- **A same-version reinstall left a stale owner serving old code**: the owner
  drift guard compared only the version string, so a develop-to-develop
  reinstall that kept the number was invisible and a stale owner kept running.
  The stamp now folds a hash of the installer's file record, so a same-version
  code change is detected and the owner respawns on the current code.
- **Reindexing a file crashed on a legacy integer-typed id column**: deleting a
  file's edges bound its node ids into an `IN` clause, and a database whose id
  column was integer-typed (an old table a later schema never migrated) handed
  back integers, which made the delete cast a text column to `INT32` and abort
  the reindex, silently dropping the file. Ids are bound as strings now. i18n
  locale JSON, whose section ids are `path::key`, was the visible casualty.
- **Two owners spawned at once could both claim the single-writer slot**: the
  claim was a non-atomic check-then-write, so a race could leave the pidfile
  naming a crashed loser while another process kept serving, and `cgh status`
  then read "stale" for a store that was live. The claim is atomic now, a
  staged pid hard-linked into place.
- **A dead owner could wedge a store or read as alive**: a zombie owner process
  satisfied the liveness probe, so a new `cgh serve` refused to start against a
  store with no working owner. A zombie is treated as dead now, the owner reaps
  its own dead child, a transient DuckDB file lock is waited out rather than
  aborted, and owner startup is capped under the client handshake budget so a
  slow start no longer reads as a dead server.
- **`cgh codegen --force` silently discarded hand edits**: force overwrote the
  target with the model's output whatever was on disk, so a corrected generated
  file lost its corrections without warning. Force records what codegen wrote
  now and refuses to overwrite a file that changed since, pointing at `--extend`
  or deleting the file to regenerate.
- **A codegen call could hang on a wedged graph**: reference selection queried
  the graph with no timeout, so a stuck owner could block a codegen call
  indefinitely. The query is bounded now (ten seconds, tunable via
  `reference_timeout_s`) and falls back to filesystem siblings.

## [0.13.0] - 2026-09-19

### Added
- **`cgh papercut`, a native log of tooling and environment time-sinks**:
  record a papercut (a wedged tool, an auth gotcha, a CI job stuck for no
  obvious reason) with `cgh papercut add "<symptom>" --fix "<fix>"`, and find
  it later with `cgh papercut <query>` or plain `cgh papercut`. Entries live in
  the repo's knowledge store (kind `gotcha`, tag `papercut`), so they are
  searchable and resurface in the resume bundle, and a bundled `cgh-papercuts`
  skill that `cgh init` installs tells connected agents to read the log first
  when tooling fails and to add one when they lose time to it. So the next
  session does not re-pay the same lost time.

### Removed
- **The legacy Kuzu graph backend, entirely**: the `kuzu` extra
  (`pip install cgh[kuzu]`), the `CGH_DB=kuzu` selection and the `graph.db`
  on-disk detection, `db_kuzu.py`, and the `cgh migrate-to-duckdb` command are
  all gone. The two backends are now DuckDB (the pip and uvx default) and
  SQLite (the standalone binary's). Kuzu had been opt-in and non-default since
  the 0.4 cycle; a repo still holding an old `graph.db` is simply reindexed
  into DuckDB on the next `cgh index`, and if you set `CGH_DB=kuzu`, drop it.
- **The ruflo integration**: `context_for_task` shelled out to `npx ruflo` on
  every call to merge an external memory store into its answer. The subprocess
  ran with the repository as its working directory, so ruflo created its own
  stores there: `ruvector.db` at 1.5 MB, `agentdb.rvf` and a lock file, none of
  them ignored by git, in every repo where a task context was built. The bridge
  is gone, along with the `[ruflo]` config table, the `CGH_RUFLO_ENABLED`
  variable and the `ruflo_memory_hits` field of the `context_for_task`
  response. Claude Code memory, plans and knowledge are untouched: they come
  from the local FTS index and never went through this path.
### Fixed
- **The graph's call view carries the language again**: a function node
  shipped an empty `l`, so colouring `Functions · calls` by language put
  every node in the grey "Other" bucket and Python never appeared. The graph
  keeps `lang` on File only, and the symbols view was the one view of four
  that did not receive the file rows, so it could not look it up.
- **`cgh setup bob` wrote a command Bob cannot spawn**: the MCP entry named
  `cgh` bare, and an IDE launched from the Dock or the Start menu inherits
  none of the login shell PATH, so the agent could never start the server.
  The command is resolved to an absolute path at setup time now, and to
  `cghw.exe` on Windows, where `cgh.exe` is a console application whose
  window would flash each time a GUI parent starts it. Destinations are
  unchanged and confirmed against the shipped agent: `.bob/mcp.json` for the
  project, `.bob/skills/<name>/SKILL.md`, `.bob/rules/`, and
  `~/.bob/settings/mcp.json` to cover every workspace.

### Changed
- **The npx wrapper no longer offers an Intel-Mac binary**: GitHub retired the
  Intel macOS hosted runner and PyInstaller cannot cross-compile one, so `npx
  @altikva/cgh` on an Intel Mac now points to `uvx cgh` instead of trying to
  download a binary that does not exist. Apple Silicon, Linux and Windows are
  unchanged.

## [0.12.0] - 2026-09-17

### Changed
- **A federated child with no owner reads as `idle`, not `down`**: `cgh status`
  and `cgh federate list` labelled the normal resting state of every child as
  `down`, which reads as a fault. Nothing is wrong and nothing needs starting:
  the parent opens each child's database read-only, so federated queries work
  with every child idle. The `cgh federate up` and `cgh federate down` verbs
  are unchanged.

### Fixed
- **A deferred scanner no longer locks the index out of its own database**: the
  scan queue runs on a worker thread and opened its own SQLite connection to
  write findings, while the index loop wrote through the cached one. The
  module lock serialises the helpers but cannot serialise two transactions on
  two connections, so the loop's `DELETE FROM symbols` died with `database is
  locked` and took the whole scan with it. It reuses the cached connection.
  A workspace whose scanners actually fire could not be re-indexed at all.
- **`cgh status` no longer claims a scanned repository was never scanned**: a
  repository with no git HEAD, which is the normal shape of a federation
  parent, showed `no scan recorded, run cgh index` however recently it had
  been indexed, and re-running changed nothing. It now reports the scan and
  says there is no commit to compare against.
- **A partial scan no longer overwrites the import coverage of a full one**: a
  file whose content has not changed is short-circuited before it reaches a
  parser, yet still counts as indexed, so a re-scan could report `31/190` where
  the repo really holds `217` imports and `cgh status` would show that smaller
  number as the truth. A run now records whether it skipped any file, keeps the
  previous complete measurement instead of replacing it with a partial one, and
  says `(partial scan)` when only a partial one exists.
- **Python imports resolve outside a flat layout**: an absolute import was only
  ever tried against the repo root, so a `src/` layout or a package nested one
  directory down resolved nothing at all, and those repos showed an import
  graph with zero edges. `subgraph`, `impact_of` and the import neighbourhood
  answered empty for them without a word. Absolute imports are now tried
  against the importer's own package root, `src/`, the repo root, then every
  directory from the importer up to the repo root, nearest first: the last
  of those covers a service whose code lives in `app/` and runs from there,
  a convention no file on disk records. On one 310-file repo this took the
  import graph from 0 to 760 edges. Re-index (`cgh reset`) to pick it up.
- **`~/` and `@/` imports resolve in Nuxt and Vite projects**: both mean "the
  app source root", and neither is written down anywhere the indexer could
  read it, because Nuxt generates its tsconfig into `.nuxt/`, a build artifact
  nobody commits. They are now tried against the nearest project directory
  (the one holding `nuxt.config.*`, `vite.config.*` or `package.json`), its
  `app/` and `src/`, then the same three at the repo root. A scoped package
  such as `@nuxt/ui` is still a package, not an alias.
- **`Dockerfile` and `Makefile` no longer count as scan errors**: they were
  mapped to extension keys with no parser behind them, so `is_supported` said
  yes and `get_parser_for_path` said no, and every scan reported an error per
  such file. They count as skipped, like any other unparsed file.

### Added
- **A no-Python standalone binary**: cgh now ships as a self-contained
  executable per operating system, so a machine without Python can run it.
  `npx @altikva/cgh` fetches the right build, verifies its checksum and runs
  it, and the same binaries are attached to every GitHub release. There are two
  variants: the default `cgh` is sealed, carrying the core plus the local-only
  `pii` and `classify` plugins and nothing that can reach the network, so it
  cannot phone home; `cgh-egress` adds the plugins that can call a model
  (`codegen`, `summarize`, `bugreport`), which stay behind the egress gate and
  do nothing until configured.
- **A SQLite graph backend, with an adaptive default in the binary**: alongside
  DuckDB, cgh can store the graph in SQLite. The standalone binary defaults to
  SQLite, which keeps the download small and needs no native database, while
  the pip and uvx installs keep DuckDB. `cgh backend` shows the backend in use,
  switches between them by reindexing, and points to `uvx cgh` when a graph
  outgrows SQLite.
- **A Claude Code plugin manifest**: `.claude-plugin/` lets cgh install as a
  Claude Code plugin with `/plugin marketplace add altikva/cgh`, wiring the MCP
  server, the bundled skills and the Read, Grep and post-commit hooks in one
  step. It assumes the `cgh` binary is on PATH.
- **`cgh index` refreshes the Claude Code memory and plans**: both live under
  `~/.claude`, outside the repository, so the file walk never reached them and
  a `cgh reset` left the index without either until someone remembered the two
  separate verbs. They now run with every index. `cgh index --no-claude-state`
  skips them, and `cgh memory-index` / `cgh plan-index` still work on their own.
- **`cgh graph` opens an interactive view of the whole graph**: a force-directed
  canvas instead of a 40-node Mermaid diagram. Hovering a node lights it and its
  neighbours, clicking opens a detail panel with its imports, callers and the
  matching `cgh` command, and a double-click narrows the canvas to its
  neighbourhood. Colour groups (folder, language, role), filters, label density
  and the forces themselves are adjustable, with a search box and a table view.
  The page is self-contained: no CDN, no network access, works from `file://`.
  The former diagrams stay available as `cgh graph overview|imports|calls|classes|docs|layers`.
  The view opens on whichever side of the graph carries edges: most indexed
  repos resolve no file imports, so those open on `Symbols · calls` instead of
  a cloud of unconnected files. Measured in Chrome on a synthetic repo: about
  33 frames per second while laying out 3,000 files, and 9 while laying out
  8,500, which then pans at about 30 once settled.
- **The graph view carries Terraform resources and documentation sections**,
  not just imports and calls. An infrastructure repo shows each resource
  hanging off the file that declares it, and any repo shows its heading trees,
  including the links between documents. The payload ships one entry per view
  and the page only offers the views a repo actually has, so a Terraform stack
  no longer opens on an empty file graph.
- **Import coverage is recorded and shown**: each scan counts imports parsed
  against imports resolved, per language, keeps it in `scan_meta` and prints it
  in `cgh status`. An empty import graph is no longer indistinguishable from a
  language with no resolver: Go, Rust, Java and Terraform parse their imports
  and say so, instead of silently reporting nothing. An incremental scan keeps
  the last full scan's measurement rather than erasing it.
- **Documentation sections are told apart from config keys**: JSON, TOML and
  YAML files expose their keys through the same section model as Markdown
  headings, which mixed `.mcp.json` in with real documentation. Sections now
  carry a `kind` (`doc` or `config`), set by the parser that creates them, so
  both the graph view and the MCP tools can tell which is which. Existing
  indexes gain the column on open.
- **Plugins can read the graph**: the public plugin API now exposes
  `find_symbol_files`, a read-only, parent-scope query returning the files
  that define a symbol by name. It returns `None` when the graph cannot be
  read (no index, or an owner holds the write lock) so a plugin can fall back
  rather than fail. Enables graph-aware plugins such as reference selection
  for code generation.

## [0.11.8] - 2026-09-01

### Fixed
- **A running owner no longer serves code that was upgraded out from under it**:
  the per-repo owner process now stamps the cgh version it started under and
  exits when the installed version changes on disk, so the next call respawns a
  fresh owner on current code. A new session likewise restarts a still-running
  owner whose version no longer matches. Previously an upgrade left the daemon
  serving deleted code until it failed with an import error naming an unrelated
  module.
- **A new fastmcp major no longer breaks cgh on an unrelated reinstall**: the
  dependency was pinned `fastmcp>=2.0` with no ceiling, so a routine tool-env
  rebuild could pull the next major and relocate a module the server imports.
  The pin now caps at `<5`, admitting fastmcp 4 while holding the next major
  back until it is tested.

## [0.11.7] - 2026-08-29

### Fixed
- **`cgh graph overview` no longer crashes**: the default graph view built the
  repo label with `root.name`, but the CLI passes the root as a string, so the
  command raised `AttributeError` instead of rendering. It now derives the
  basename from either a string or a path.

## [0.11.6] - 2026-08-22

### Fixed
- **A moved or copied index rebuilds itself instead of serving dead paths**:
  graph paths are stored absolute, so an index built elsewhere (a repo zipped
  from another machine, a fresh clone at a new path) pointed every result at
  the old location, and an incremental reindex kept them because the git blob
  shas still matched. The index now records the root it was built at and forces
  a clean full rebuild when the current root differs.
- **`cgh lookup` now finds terraform variables and outputs**: they live in a
  separate node table that symbol lookup and `search_symbols` skipped, so a
  `variable`/`output` was invisible by name while resources resolved fine.
- **`cgh init` now wires a working MCP server for IBM Bob**: Bob is an IDE
  agent whose GUI process does not inherit the login shell PATH, so the
  bare `cgh` command never spawned and Bob acted as if the server was
  already running. `.bob/mcp.json` now uses the resolved absolute command
  path and sets `cwd` to the project root.
- **`cgh search` now shows subrepo results in a federated workspace**: the
  page was filled parent-first, so every child hit fell past the `--limit`
  slice as soon as the parent matched enough symbols on its own. Scopes are
  now merged round-robin, each one getting a share of the page.
- **A locked subrepo no longer drops out of a federated search or lookup**: a
  child whose own owner holds the graph write lock cannot be opened read-only
  from the parent, so it came back as an empty scope with a warning.
  `cgh search`, `cgh lookup` and the `search_symbols` / `symbol_lookup` MCP
  tools now fall back to that child's FTS index, which takes concurrent
  readers. A search or lookup filtered by `role` / `layer` still reports the
  scope as partial, since those filters need the child's graph.

## [0.11.5] - 2026-08-16

### Added
- **`cgh status` shows when the index was last scanned**: the `Scan` row
  now carries the `indexed_at` timestamp as a local wall-clock time plus a
  relative age (`indexed <sha> on <branch> · 2026-08-15 14:32 · 3h ago`).
  The timestamp was already recorded in scan_meta and present in
  `--json`; only the display was missing it.
- **`cgh stop`**: a discoverable top-level verb to stop this repo's owner
  and unregister the caller's worker plus the keepalive marker. It is an
  alias for `cgh serve --stop` and goes through the exact same teardown
  (graceful terminate on POSIX so the owner runs its cleanup,
  TerminateProcess on Windows, stale-ipc files removed if it crashed).
- **`cgh vision` can auto-extract a repo in the background** (cgh-vision):
  set `[plugin.vision] auto_extract = true` and the deferred scanner, which
  already runs off the indexing hot path when a local backend is reachable,
  also writes a structured `<file>.json` for every indexed image and PDF, so
  a whole repo of diagrams gets extracted with no manual `cgh vision` call.
  PDFs are rasterized and extracted per page. Sidecars land under
  `.cgh/vision/` by default (outside the working tree, cleaned with
  the index); `auto_extract_out = "beside"` writes `<file>.json` next to the
  source, or point it at any directory. The extraction is cached by file
  fingerprint and shared with the interactive `cgh vision` command, so
  neither recomputes what the other already ran.

### Fixed
- **The Grep/Read PreToolUse nudges now actually reach the model**: the
  `cgh init` hooks that suggest cgh's tools over a raw Grep or full Read
  wrote to stderr, which a PreToolUse hook never delivers to the model, so
  they nudged nobody. They now emit `hookSpecificOutput.additionalContext`
  instead, still advisory and silent on the skip cases. No rewiring needed;
  if you manually wrapped the precheck to capture its stderr, drop the
  wrapper and point the hook back at the plain command.

## [0.11.4] - 2026-08-13

### Added
- **`cgh vision` caches its result per file**: vision inference is slow,
  so running the same image twice (once to look, again with `--out` to
  save) used to recompute the whole thing. The result is now cached by the
  input file's fingerprint plus the parameters that shape it (profile,
  models, hint, `num_ctx`), so a re-run returns instantly. A different
  profile never returns another profile's answer. Cached results live in a
  temp dir with a 24 h TTL (`[plugin.vision] cache_ttl_hours`, 0 disables;
  `cache_dir` to relocate); `cgh vision --force` recomputes and refreshes
  the cache. PDF pages are cached per page too. The key also covers the
  pre-scaling settings, since those change the pixels sent to the model.
- **`cgh vision` reports how long each call took**: vision inference runs
  for many seconds, so each extraction now leaves a persistent `extracted
  in N.Ns` line on stderr once its progress bar clears (per page for a
  PDF). A cache hit stays instant and prints its cached-result note
  instead. stdout keeps only the markdown or json, so it still pipes.
- **`cgh examples`**: list runnable examples bundled inside the installed
  packages and install one locally to modify (`cgh examples install
  <name> [--dest DIR]`). Examples ship as package data, so this works
  with no git checkout and no network. Discovery spans the base package
  and every plugin (each can bundle its own under `<package>/examples/`);
  the base ships `starter-config` and cgh-vision ships `pdf-to-vision`.
- **`cgh files`**: list the indexed files (optionally filtered by a path
  substring), and `cgh files --check <path>` answers "is this file
  indexed, and if not, why was it skipped" using the same decision the
  indexer makes (no parser for the suffix, over the `max_file_size_kb`
  cap, or an ignore rule). The why-skipped answer is a pure function of
  the file and config, so it works even while an owner holds the graph
  lock; listing falls back to the FTS in that case.
- **`cgh vision` reads PDFs** (cgh-vision): pass a `.pdf` and it rasterizes
  the pages to images (via pypdfium2, behind the `cgh-vision[pdf]` extra)
  and runs the vision pipeline per page, emitting a per-page report; a
  `--pages 1-3` / `--pages 2,5` selects pages. A non-image, non-pdf input
  now fails fast with a clear message instead of a cryptic Pillow error.
  pypdfium2 is PDFium (BSD/Apache, pip wheels, no system binary, not AGPL).
- **Plain-text files are indexed now**: `.txt`, `.text`, `.log`, `.csv`,
  `.tsv` and `.rst` had no parser, and the indexer skips any file no parser
  claims, so they were never indexed and never scanned for PII or secrets.
  A core plain-text parser now claims them and exposes their content as
  `scan_text`, with a preview section so they are findable.
- **Images are indexed now** (cgh-vision): the indexer skips any file no
  parser claims, so `.png` / `.jpg` / `.jpeg` / `.webp` were never indexed
  and the deferred vision scanner (which only runs on indexed files) never
  fired on repo images. cgh-vision now registers a minimal image parser, so
  an image becomes a known indexed file and the vision scanner reaches it.
  The scan stays deferred and gated as before (size bounds, a reachable
  vision backend, the egress rule for non-loopback endpoints); disable it
  with `[plugins] disabled = ["vision"]` if you do not want vision
  inference running over repo images.
- **Ollama backends auto-pick an installed model** (cgh-summarize and the
  cgh-pii LLM tier): both used to send a hardcoded model name
  (`qwen2.5:1.5b`, `qwen2.5:3b`), so a running daemon that had not pulled
  that exact model answered every file with `http error 404: not found`
  during `cgh init` / `reset`. They now query `/api/tags`: the configured
  model is used when installed, otherwise an installed generative model is
  auto-picked (family preference, embedding models excluded), and when
  nothing is installed the backend reads as unavailable so the scan
  degrades cleanly instead of erroring per file.
- **The default `config.toml` documents every plugin option**: the
  `[plugin.pii]` block now lists the LLM tier (`llm`, `llm_model`, the
  Ollama / OpenAI-compatible endpoints, `pii_llm_allow_remote`, `ner`,
  `disable_keys`) with defaults and one-line explanations, and the
  summarize / vision model options note the auto-pick behavior.

### Fixed
- **Deferred scan errors no longer flood the output**: a misconfigured
  deferred scanner (say a summarize model that 404s) logged one error line
  per file, so an index of 100 files printed the same error 100 times. The
  background worker now collapses errors by message and emits one summary
  line per distinct error when the burst goes quiet: identical errors read
  as `... x100 (e.g. <file>)`, different errors each keep their own line.
- **`cgh init` actually installs the bundled skills now**: the skill
  source directory resolved to `cgh/integrations/skills` (next to
  the installer module) instead of `cgh/skills`, so it always found
  zero skills and every tool setup (Claude, Cursor, Bob, ...) installed
  none. Fixed to look one level up; a regression test now asserts the
  skills are found and land as `SKILL.md` files under the tool's dir.
- **`cgh init` wires a tool cgh could not auto-detect**: the tool
  multi-select only appeared when at least one agent was detected, so a
  fresh repo with no agent CLI on PATH (or an IDE-only tool like Cursor,
  which has no CLI to probe) got nothing wired and no chance to choose.
  The selection is now offered even when nothing is detected (detected
  tools pre-checked, the rest offered unchecked), and a new `--tools
  claude,cursor,bob` forces the choice for a scripted or empty-repo
  "init cgh before the LLM" bootstrap.
- **`cgh init` now writes the usage guidelines for IBM Bob**: Bob's rules
  target (`.bob/rules/00-cgh-usage.md`) was missing from the
  injection map, so a Bob setup installed the skills but never the
  "when to use the cgh tools" rules. Bob now gets them like every
  other agent.
- **cgh-vision sets a roomy Ollama context so images stop 400-ing**: a
  vision model encodes an image into many tokens, so a detailed diagram
  plus the prompt overflowed Ollama's small default context and returned
  `400 ... exceeds the available context size`. Each request now sets
  `num_ctx` (default 8192, `[plugin.vision] num_ctx` to change), and a
  context-overflow 400 points at that lever instead of a raw error. The
  manual-GGUF instructions and the `manual_gguf_steps` output now include
  `PARAMETER num_ctx 8192` in the Modelfile too.
- **cgh-vision: a request timeout no longer reads as a dead daemon**: when
  Ollama answered the socket but the extraction call ran past the deadline
  (the model loading on first use, or slow CPU inference), the error said
  "Ollama unreachable ... (is the daemon running?)", which is wrong and
  sent people chasing a daemon that was up. A timeout now says so and
  points at the fix (warm the model with `ollama run <model>`, raise
  `[plugin.vision] timeout_s`, or `--profile fast`); a real connection
  refusal still names the daemon. The per-call default timeout is raised
  to 300s (fast 120s) so a cold model on CPU has room. `timeout_s` was
  already configurable; only its default changed.
- **PII scanning now reads a document's extracted text, not its raw
  bytes**: scanners were fed `read_text(errors="replace")` of the file,
  so for a pdf they matched the binary stream (phantom `pii.card` /
  `pii.phone` hits at huge offsets on diagram PDFs) and for a zip-based
  xlsx they saw compressed garbage and missed the real cell content
  entirely. Parsers now expose their extracted text as `FileIndex.scan_text`
  (pdf pages, xlsx cell values across data rows, docx paragraphs and table
  cells), and both the inline and the deferred scan paths run on that when
  present, falling back to raw bytes only for source files. This removes
  the diagram-PDF false positives and makes PII inside spreadsheets and
  Word tables detectable.
- **Tighter card and phone matching**: a card candidate must now start
  with a real network IIN (3/4/5/6) and not be a single repeated digit or
  a straight run, on top of the Luhn check; a phone candidate must hold a
  plausible E.164 digit count (8 to 15) and not be a mostly-separator
  spaced sequence. Cuts the coincidental matches that number-heavy text
  still produces even after the extracted-text fix.

## [0.11.3] - 2026-08-12

### Added
- **cgh-pii gains an optional LLM detection tier**: with `[plugin.pii]
  llm = true` it probes each file with a local Ollama or a configured
  OpenAI-compatible endpoint and flags the PII the regex and NER tiers
  miss (names in odd formats, quasi-identifiers, addresses,
  context-bound identifiers). It runs deferred like NER (never inline),
  emits count-only `pii.llm.*` findings, and needs no extra package. On
  demand: `cgh pii probe <file>` lists what it would flag, and `cgh pii
  redact <file> --llm` folds its hits into the redaction (a catch-all
  `other` token for id numbers, orgs, credentials). Egress is gated the
  same way as `fetch_and_index`: a loopback endpoint is free, a
  non-loopback one needs `pii_llm_allow_remote = true`, and every probe,
  allowed or denied, is audited. A quote the model invents (absent
  verbatim) redacts nothing, so a hallucination cannot anonymize the
  wrong bytes.
- **cgh-vision prints the manual GGUF steps when every automatic route
  fails**: if a model is missing and the automatic Hugging Face pull
  cannot resolve it either, the error now spells out the by-hand path for
  that specific model (download the weights and the mmproj projector, write
  a two-line Modelfile, `ollama create` under the profile's name) instead
  of only pointing at the README. The same steps are documented under
  "When `ollama pull` is blocked" and aligned on the default `ggml-org`
  3B/4B repos.

### Fixed
- **The MCP proxy self-heals when its owner has died**: the owner shuts
  down when its last worker leaves, so a long-lived session's proxy could
  outlive the owner it attached to and then answer every tool call with
  `proxy: [Errno 61] Connection refused` forever, with no way back short
  of killing the stale proxies and restarting by hand. The proxy now
  treats a refused connection as a dead owner: it re-attaches to one that
  another session respawned, or spawns a fresh owner itself (no reindex,
  the graph is on disk), and retries the request against the new port.
  Recovery is bounded and fails cleanly with a proxy error if no owner can
  be brought up.

## [0.11.2] - 2026-08-08

### Added
- **cgh-vision auto-fetches a missing model from Hugging Face**: on the
  Ollama backend, a missing default model is now pulled from Hugging Face
  via Ollama's own `hf.co/...` pull (which works where the Ollama registry
  is blocked but HF is not), then aliased to the profile's name. It runs
  pre-flight (before the extraction bar) so Ollama's own download progress
  shows cleanly, and again as a retry if the model 404s mid-run. Opt out
  with `[plugin.vision] vision_auto_fetch = false`; an unmapped custom
  model still gets the manual guidance.

### Fixed
- **cgh-vision: a clear error instead of a crash when Ollama is missing
  the model or is down**: `_ask_ollama` did not catch HTTP / connection
  errors, so a 404 (model not pulled) or an unreachable daemon raised a
  raw urllib traceback and a crash report. It now raises a VisionError
  the CLI catches: when auto-fetch cannot help, a 404 names the model and
  the ways to get it (ollama pull, a local GGUF, or `cgh vision setup
  --llamacpp`), an unreachable daemon says so, and the command exits
  non-zero cleanly.

## [0.11.1] - 2026-08-06

### Fixed
- **MCP server no longer times out on startup for large repos**: the
  owner ran the startup `--reindex` synchronously before publishing its
  port, so a big repo's index (30s+) blocked the MCP initialize handshake
  and the client gave up ("failed to restart cgh mcp, timeout after
  30000ms"). The reindex now runs in a background thread; the owner
  publishes its port and answers the handshake immediately, and queries
  hit the existing graph until the reindex catches up.
- **Secure-mode init crashed on a non-UTF-8 config.toml**: enabling
  secure mode reads `.cgh/config.toml` to edit the `mode` line; a
  CP1252 byte in it (an em dash in a comment) raised UnicodeDecodeError
  and took down every federated child refresh. It now decodes leniently
  and the write-back repairs the file to valid UTF-8. A failed federated
  child now also prints its full traceback (they run captured), so such
  crashes are diagnosable from the parent run.
- **Incremental reindex shows progress**: it drove no progress callbacks,
  so `cgh init` with the incremental choice was a silent wait. It now
  feeds the same spinner/bar as a full scan (and its fallback does too).
- **The `cgh` banner is the correct figlet again**: the hand-tweaked
  logo had a misaligned underscore floating above the `h`; it is now the
  clean Standard figlet of `cgh`.
- **The non-UTF-8 tolerance now also covers the agent docs read during
  init**: `CLAUDE.md`, `AGENTS.md` and `GEMINI.md` are read to splice in
  the cgh block; a CP1252 byte in a templated one crashed init
  (notably every federated child). Those reads decode leniently too.
- **`cgh init` no longer crashes on a non-UTF-8 ignore file**: a
  template `.gitignore` carrying a CP1252 byte (an em dash in a header
  comment) raised `UnicodeDecodeError` and took down init across every
  federated subrepo. The `.gitignore`, `.cghignore` and `.bobignore`
  reads now decode leniently (`errors="replace"`); they only scan for a
  substring, so a mangled byte elsewhere is harmless.
- **`cgh init` self-heals a corrupt DuckDB graph**: when indexing hits
  the DuckDB `Failed to delete all rows from index` fatal (a corrupt ART
  index left by an earlier crash), index_repo now wipes the graph and
  retries a full scan once instead of crashing. The graph is derived
  from source, so only the index is rebuilt (FTS, knowledge, config
  stay).
- **`cgh reset` now removes the DuckDB graph**: the name filter only
  matched the Kuzu `graph.db`, so on a DuckDB repo (the default since
  v0.4) reset left `graph.duckdb` in place and could not recover a
  corrupt graph. It now targets `graph.*` (both backends and their
  wal/shm sidecars), keeping `call_log.db` (knowledge) untouched.
- **Re-indexing no longer corrupts the trigram FTS index**: the symbol,
  memory and plan upserts did `INSERT OR REPLACE` into the content table
  (which reassigns the row's rowid) and then wrote the new postings
  without removing the old rowid's, so every reindex orphaned postings
  in the external-content trigram index until it corrupted into
  `database disk image is malformed` and crashed `cgh init`. The upserts
  now delete the old rowid's postings before the replace, and
  `delete_file_symbols` rebuilds the index from its content table and
  retries once when it meets an already-corrupt index instead of
  crashing the reindex. Indexes corrupted by an earlier build self-heal
  on the next index.


### Added
- **Progress feedback across every init phase**: spinners while detecting
  AI tools, searching for subrepos and counting files, plus the indexing
  and federated-refresh bars. Rendered on real terminals AND on git-bash /
  mintty (where isatty is unreliable), and suppressed via CGH_NO_PROGRESS
  in background / captured runs (federated children, hooks) so a pipe or
  log never gets ANSI. A federated child that fails now shows its full
  traceback (they run captured), not just the last line.
- **Progress bar while refreshing federated subrepos**: `cgh init` runs
  a full sub-init per child, so the refresh of many subrepos no longer
  waits silently. A live bar shows the current child, count and elapsed
  time, then the per-child results are printed.

## [0.11.0] - 2026-08-05

### Added
- **`find_callees` walks the call chain in one call**: it gained a
  `max_depth` argument (default 1, unchanged behavior). With `max_depth>1`
  it traverses the CALLS edges forward and returns the ordered chain, each
  callee tagged with its `depth`, so tracing a flow no longer costs one
  round-trip per hop. Bounded by a depth ceiling and fan-out / total caps
  (`truncated` flag when hit), and federated per scope like the one-hop
  form. The `cgh-usage` guidance now steers multi-hop questions to a
  single server-side traversal (`find_callees(max_depth)`, `impact_of`,
  `path_between`, `subgraph`) instead of chaining single-hop lookups.
- **Intent-driven filtering on `impact_of`**: a large blast radius used
  to be capped to the arbitrary first N impacted nodes. It now takes an
  optional `focus`, and when the result overflows the cap it keeps the
  nodes matching the focus terms (matched on path, role and layer)
  instead, so a relevant file beyond the cap in raw order survives
  (`impact_of("db.py", focus="router")`). The truncation is never
  silent: the response carries a `focus_note` saying how many were kept
  and dropped, and how to narrow. The `focus_filter` helper is shared
  and applies to the other large-output tools as they adopt it.
- **Fetch a URL into the searchable index**: `fetch_and_index` (MCP)
  and `cgh fetch <url>` pull a page, reduce it to text, chunk and
  index it, so `search_fetched` / `cgh fetch --search` read it back
  with no further network. Results cache by URL with a TTL (default
  24 h). A fetch is gated network egress: http/https only, private,
  loopback and link-local hosts refused (SSRF), refused in secure
  mode unless `[cgh] allow_fetch` is set, and every fetch and
  refusal is written to the activity log.
- **PII redaction: `cgh pii redact` and `sdk.redact_text`**: produce an
  anonymized copy of a text or markdown file, keeping only the
  categories you ask for (`--only person` to anonymize just names).
  Tokens are either numbered placeholders (`[PERSON_1]`, distinct
  within the document) or keyed pseudonyms (`<pii.person:hex>`, stable
  across documents with a shared `CGH_REDACT_SECRET`); the same value
  always maps to the same token. Person and location names come from
  the NER tier (`cgh-pii[ner]`); requesting them without it fails
  clearly. Since NER can miss repeat mentions, a detected name is
  propagated to all its literal occurrences, so it is redacted
  everywhere. Word documents are redacted with the `docx` extra
  (`pip install "cgh-pii[docx]"`): body paragraphs and table cells,
  one shared token map across the file, formatting inside changed
  paragraphs flattened (the only way to redact PII split across
  runs). PDF stays unsupported (real redaction needs an AGPL
  library); extract the pdf text and redact that.
- **`cgh vision --hint`** (and the `hint` config key): a short steering
  instruction appended to the extraction prompts, for example
  `--hint "labels are in French"` or "prefer application service
  names". It is added after the format rules and never replaces the
  JSON contract, so it nudges the model without breaking parsing.
- **`cgh vision setup --llamacpp`**: one command to run vision without
  Ollama. It finds or installs llama.cpp through its official channel
  (brew on macOS, the signed GitHub-release binaries on Windows, never
  a bundled binary), writes a `[plugin.vision]` block pointing
  cgh-vision at a local llama-server, and offers to start it. The
  server auto-downloads our default vision model and its mmproj
  projector on first run, and stays the user's process to keep running,
  like the Ollama daemon; cgh starts it on request but does not
  supervise it. Benchmarked as the best node/edge transport.
- **cgh-vision runs without Ollama, on any OpenAI-compatible vision
  endpoint**: set `openai_base_url` and the transport switches to
  `/chat/completions` with a base64 image. That serves the GGUF
  weights from Hugging Face through llama.cpp's own `llama-server`
  (no daemon, no `ollama.exe`), or LM Studio, vLLM, or an approved
  internal gateway. Egress is judged from the active endpoint, not the
  backend name: a loopback llama-server stays local and secure mode is
  satisfied, a remote gateway is gated like any cloud. Ollama stays the
  default; nothing changes without the new key.
- **`cgh vision` helps install Ollama through its official channel**:
  when the daemon is unreachable it now prints the OS-appropriate
  install command (winget on Windows, Homebrew on macOS, the vendor
  script shown but never auto-piped on Linux) and, in an interactive
  terminal, offers to run it. cgh points at the publisher's own
  installer only: it never bundles, mirrors or obfuscates the binary.
  A network that blocks every official channel is a policy to resolve
  with IT or by pointing `ollama_url` at an approved internal server,
  not something cgh works around.
- **cgh-vision names the models it is missing, and documents the route
  when `ollama pull` is blocked**: `cgh vision` now checks the daemon's
  model list before starting and prints what is absent with the pull
  command, instead of failing a minute later mid-extraction. Corporate
  networks that block the Ollama registry have a documented
  alternative in the plugin README: download the GGUF weights and the
  mandatory vision projector from Hugging Face, register them with
  `ollama create`, and point `nodes_model` at the local name. cgh only
  ever asks the daemon for a name, so a locally registered model is
  indistinguishable from a pulled one.
- **cgh-vision consults a second structure reader when the first comes
  back empty-handed**: an extraction with two boxes or fewer, or with
  no arrows at all, now gets one retry from the arrow model (config
  `fallback_model`, empty to disable, off on the `fast` profile), and
  the retry replaces the first result only when it found more. The
  two models fail differently, which is the whole point: benchmarked
  over every local vision model, the arrow reader rescues all five
  thin-line cases the primary reader cannot see (2 nodes / 1 edge
  becoming 13 / 27), including the two that pre-scaling could not
  save, while needing no extra download. It never fires on the
  synthetic corpus the default already reads correctly, so precision
  and zones are untouched.

### Changed
- **Symbol search fuses BM25 with a trigram substring ranking (RRF)**:
  `search_symbols` / `fts_search` kept a word-tokenized FTS index that
  splits identifiers ("DonationHandler" to "Donation Handler"), so a
  fragment inside an identifier ("andl") matched nothing. A parallel
  trigram index now catches those fragments, and the two rankings are
  merged with Reciprocal Rank Fusion, so whole-word queries still win
  and partial-identifier queries finally hit. Existing indexes
  backfill the trigram table once on open; no reindex needed. Fixed
  along the way: external-content FTS deletes replayed empty strings
  instead of the indexed values, which left the index inconsistent.
- **`memory_search` and `plan_search` now fuse the same way**: both
  gained a parallel trigram index and RRF fusion, so a fragment inside
  a memory title or a plan slug ("ationpars" inside "DonationParser")
  matches where the word-tokenized index missed it. Existing indexes
  backfill their trigram table once on open, and the deletes pass the
  real indexed values so the external-content index stays consistent.

### Fixed
- **The installers survive a bad network and speak to internal
  mirrors**: `install.sh` aborted on the first failing installer
  instead of falling through to the next (`set -e` on the uv line),
  and `install.ps1` was worse, reporting success after a failed
  install because a non-zero native exit does not raise in PowerShell.
  Both now try uv, pipx and pip in turn on their exit status, and the
  PowerShell version also catches the terminating error that
  PowerShell 7.4 raises instead. New knobs, honored by all three
  installers: `CGH_INDEX_URL` for an internal PyPI mirror,
  `CGH_TRUSTED_HOST` for its self-signed certificate, `CGH_TIMEOUT`
  and `CGH_RETRIES` for a slow link. When everything fails the message
  names those options rather than leaving a stack trace.
- **Windows stops flashing a console window on every agent action**:
  the Claude Code hooks fire on each tool call and `cgh.exe` is a
  console application, so Windows created (and destroyed) a console
  for each one, multiplied by every repo in a federated workspace.
  cgh now also ships `cghw`, the same entry point built as a
  windowless launcher, and the hook wiring points at it on Windows
  when it is present, falling back to the console launcher on older
  installs. Three plugin subprocess calls that also lacked the
  no-window flag are fixed alongside: the summarize agent-CLI backend
  (one spawn per summarized file, inside the detached owner) and the
  `git ls-files` calls of classify and summarize.

### Security
- **SSRF hardening on `fetch_and_index`** (found by the commit security
  review): the guard only checked bare IP literals, so three bypasses
  slipped through: a hostname resolving to a private address
  (DNS-based SSRF), a decimal/hex/IPv6-encoded loopback
  (`http://2130706433/`), and a public URL redirecting to a private
  host. The guard now resolves the host through getaddrinfo and refuses
  if any resulting IP is private, loopback, link-local, reserved,
  multicast or unspecified (a host that resolves to nothing is refused
  too, fail closed), and a custom opener re-guards every redirect hop.

## [0.10.1] - 2026-08-03

### Fixed
- **Scanners crashed on repos indexed from outside their directory**:
  the plugin registry loads once per process and the CLI loads it
  before `--root` is parsed, so running `cgh index --root <repo>`
  from elsewhere left every scanner bound to `repo_root=None` and the
  first `Path(None)` blew up per file (`argument should be a str or
  an os.PathLike object`, seen on Windows/OneDrive). The scan sites
  now late-bind the authoritative root, and the classify and
  summarize scanners answer empty instead of crashing when loaded
  rootless (SDK `scan_text`). The xlsx parser also silences
  openpyxl's cosmetic "no default style" warning that spammed stderr
  on such repos.

## [0.10.0] - 2026-08-03

### Added
- **A shared `--out PATH` option for artifact-emitting verbs**: the
  result still prints on stdout (pipeable), `--out` also writes it to
  a file with a stderr confirmation, and interactive sessions without
  it get a one-line tip advertising the flag. Wired on `cgh vision`
  and `cgh impact`; plugins reach the same contract through the
  plugin API (`add_out_option`, `emit_result`).
- **A shared `--format md|json` option**: same convention as `--out`
  (one helper, plugin API re-export). `cgh vision --format json`
  emits the structured extraction exactly as the SDK returns it
  (inventory, diagram nodes/edges/zones/identities, mermaid, tables,
  charts) instead of the markdown projection, and composes with
  `--out report.json`. `cgh impact --format` and `cgh findings
  --json` already spoke JSON and are unchanged.
- **`cgh vision` shows its progress**: the pipeline announces each
  model pass (inventory, structure, enrichment, arrows, tables) to an
  optional observer and the CLI renders it as a transient spinner
  with elapsed time on stderr, so the 30 seconds of model time no
  longer look like a hang. The SDK surface stays silent by default.

### Changed
- **cgh-vision pre-scales small images before extraction**: images
  whose smaller dimension is under 1000 px are upscaled 2x (Lanczos)
  for the diagram passes, which the benchmark showed rescues
  thin-line drawio exports (2 nodes / 1 edge becoming 6 / 7) and
  never hurts the others; 3x was measured worse than 2x. Tunable via
  `prescale` / `prescale_min_px` under `[plugin.vision]` (documented
  in the default config template), and the plugin now depends on
  pillow.

### Fixed
- **Zones emitted as nested lists render correctly**: some models
  return `zones: [["Cluster GKE"], []]`; the labels came out as
  stringified Python lists in the markdown and the Mermaid subgraphs,
  and empty zones survived. Nested lists now flatten to their label
  and empty zones are dropped.

## [0.9.0] - 2026-08-02

### Added
- **Public exception hierarchy** (`cgh.errors`): `CghError`
  base with `ConfigurationError`, `BackendError`, `IndexingError`;
  `CapabilityMissing` now inherits it (RuntimeError kept for
  compatibility) and the SDK exports the base, so embedders catch one
  type for everything cgh raises on purpose.
- **PEP 561 markers everywhere**: `py.typed` ships in the core package
  and all six plugins; SDK consumers finally get type checking from
  the annotations that were already there.
- **Strict pytest configuration**: `--strict-config --strict-markers`,
  declared `kuzu`/`network` markers and testpaths in pyproject; a
  typo'd marker is now an error instead of a silently empty filter.
- **cgh-vision plugin** (in `plugins/cgh-vision`, published separately):
  the benchmarked image pipeline as a deferred scanner and a `cgh
  vision` CLI verb. A content inventory decides what each image
  contains (never assuming a diagram), then only the warranted
  extractors run: diagrams to markdown + Mermaid (qwen nodes, gemma
  arrows constrained to the found labels), tables and charts to data,
  dense text to a summary. Identities read off diagrams (IPs, FQDNs,
  hostnames) are split out of labels and recorded as
  `pii.image_identity` findings, so the secure-at-rest layer
  pseudonymizes them. Local Ollama only; the SDK `image_*` functions
  now resolve. Joins the `plugins` and `full` extras.
- **Embedding SDK** (`cgh.sdk`): the documented surface for
  using cgh's bricks inside third-party code, without CLI, owner, MCP
  or a `.cgh/` repo: `scan_text` over installed scanners, the
  egress gate as a pure function (secure allowlist by default),
  caller-keyed pseudonymization, `summarize` through the cgh-summarize
  backends (local-only by default), vision entry points raising a
  clear error until cgh-vision ships, and an in-memory finding store.
  `SDK_API = 1`, SemVer on the surface, everything else stays
  internal. Recipes in docs/EMBEDDING.md.
- **SDK embedding exception** (LICENSE): code exercised solely through
  `cgh.sdk` may be used under MIT alone, including commercially;
  the graph index, MCP server, federation and shared memory stay under
  the dual license. cgh-pii, cgh-classify and cgh-summarize move to
  plain MIT so the grant is real end to end.
- **Sensitive findings pseudonymized at rest (secure mode)**: `pii.*`
  and `secret.*` finding values are replaced at write time by stable
  one-way pseudonyms keyed per repo (HMAC, `.cgh/pseudo.key`),
  so the raw datum never reaches disk and reading the SQLite files
  directly, bypassing MCP, yields nothing recoverable. Dedup and
  cross-file search keep working on the pseudonyms.
- **The index is guard-protected in secure mode**: agent Read/Grep and
  any shell command touching `.cgh/` are denied with a reason
  pointing at the MCP tools, and the static deny lists (Claude
  settings, `.bobignore`) carry a standing index entry.

### Changed
- **Claude usage guidelines install as a native rule**: when the
  installed Claude Code supports the `.claude/rules/` directory
  (probed via `claude --version`), `cgh init`/`cgh setup claude` write
  `.claude/rules/cgh-usage.md`, a file cgh owns outright
  (auto-discovered, versioned with the repo, overwritten on update),
  and migrate away the legacy marker block from CLAUDE.md so the
  guidance is not paid twice. Older or undetectable Claude versions
  keep the legacy CLAUDE.md block unchanged. The design proposals, the
  benchmark harness and the maintainer release runbook also leave the
  public tree for a gitignored internal/ directory.
- **Parser dataclasses use `slots=True`**: the eight `FileIndex`
  building blocks (`SymbolDef`, `ClassDef`, `ImportRef`, ...) are the
  highest-volume allocations during indexing; slots cut their peak
  memory by a measured 13% on 100k instances with no API change. (An
  FTS write-batching change was prototyped alongside, benchmarked at
  exactly zero gain, and dropped.)
- **The three longest functions are split into their jobs**: the CLI's
  500-line `main()` becomes four grouped command registrars plus a
  module-level parser class; `cmd_init` extracts the AI-tool setup and
  the federation offer into named steps; `index_repo` separates
  discovery, filtering, deletion handling and extra_dirs indexing from
  the shared index loop. Same behavior, tested; each piece now reads
  and diffs on its own.
- **Background processes use real logging**: the owner, the MCP proxy,
  the watcher and the deferred-scan worker emit through per-module
  loggers behind one `[cgh]`-prefixed stderr handler (configured
  at the two daemon entrypoints, never on the root logger, so an
  embedding application keeps control). Twenty stderr prints converted
  with levels; owner.log now carries levels and module names, and
  unconfigured library use still surfaces warnings through logging's
  last-resort handler. CLI user output stays print/rich.
- **CI proves the floors and the artifact**: a new advisory job
  resolves every direct dependency to its declared minimum
  (`--resolution lowest-direct`) and runs the suite, so a lower bound
  nobody tests can no longer pretend to be a compatibility statement;
  every PR now also builds the wheel and passes `twine check` instead
  of discovering packaging breakage at release time; and the dev
  toolchain is declared in `[dependency-groups]`.
- **Explicit ruff configuration, whole-tree formatting, format gate in
  CI**: the linter ran on its narrow defaults (E4/E7/E9/F), leaving
  bugbear, security, simplify and modernize off. `[tool.ruff.lint]`
  now selects E/F/B/I/S/SIM/UP/RUF with documented, deliberate
  ignores (formatter owns line length; audited subprocess posture;
  triaged except-pass discipline) and per-file test allowances; ~180
  findings were auto-fixed or corrected (including a real
  loop-variable closure bug in the bench report), the long-deferred
  `ruff format` debt is settled (40 files), and CI now gates
  formatting alongside linting.
- **The plugin API covers what plugins actually need**: the finding
  store, activity log, knowledge record, config resolution, parser
  lookup, federation children, subprocess hygiene and a `server_root()`
  accessor are re-exported (lazily) from `cgh.plugin_api`, the
  one import path with a stability promise. All six first-party
  plugins migrated off `cgh.state/*` and friends, and a boundary
  test now fails any plugin import that reaches into internals, which
  is what keeps `API_VERSION` honest.
- **Plugin floors in the install extras track plugin releases**: a
  stale floor let `uv tool install --force` keep an already-resolved
  older plugin, so the extras now pin the floors to what this release
  ships. The five published plugins get patch releases carrying the
  MIT relicense and the audit fixes (`cgh-docs`, `cgh-pii`,
  `cgh-classify`, `cgh-bugreport` 0.1.1; `cgh-summarize` 0.2.1) and
  `cgh[plugins]`/`cgh[full]` require them; cgh-vision 0.1.0 publishes
  for the first time.

### Fixed
- **One backend factory, identifier allow-list in both backends**:
  which graph backend a repo uses (and which file) was decided by
  copies of the same if/else in the connection cache, federation and
  the status commands; `detect_backend_file` in `core.db` is now the
  single tie-break authority and `open_graphdb_file_ro` the shared
  read-only opener (federation and status consume them; a
  factory-opened Kuzu connection closes its Database handle with the
  connection). And every SQL/Cypher identifier interpolation in the
  two adapters (26 sites: where/contains field names, return_fields,
  order_by, edge property keys) now passes an allow-list gate that
  raises `BackendError` on anything not identifier-shaped, closing
  the latent injection the audit flagged even though current callers
  pass constants.
- **The plugin test suites actually run**: pytest only collected
  `tests/`, so the six plugins' own suites (~95 tests) never executed,
  locally or in CI. They are collected now (self-skipping when a
  plugin is not installed), the lowest-resolution advisory job
  installs the plugins so their dependency floors (pypdf, python-docx,
  openpyxl) are proven too, and the plugins gained module loggers: a
  corrupt pdf/docx/xlsx that indexes empty now leaves a warning
  instead of looking like success, and raised errors use named
  exception types (`SummarizeError`, `VisionError`).
- **The declared dependency floors are now real** (first catches of the
  lowest-resolution CI job): the `duckdb` floor rises to 1.2 because
  1.0 and 1.1 reject the node upsert (their binder refuses
  `ON CONFLICT DO UPDATE` touching a constrained column); `pyyaml` is
  declared as the direct dependency it always was (the YAML section
  parser imported it, but only a transitive install made it appear);
  and the init wizard's instruction style uses a literal gray instead
  of the `dim` attribute that only the newest prompt_toolkit parses,
  which made `cgh init` crash outright on older resolutions. The full
  suite now passes with every direct dependency at its floor.
- **Connection caches keyed by repo root**: the graph connection cache
  and the knowledge/call-log connection were first-caller-wins process
  globals, so a second repo touched in the same process (federation,
  SDK embedding, tests) silently received the first repo's database.
  Both now follow the findings-store pattern: a dict keyed by resolved
  root, per-root or global reset, and call_log gains the
  reset_for_tests hook it lacked.
- **`cgh graph` works on DuckDB**: the CLI visualization went through
  raw-Cypher generators that only Kuzu understood, so every scope
  silently rendered "No edges found" on the default backend. The
  generators now live once in `cgh.viz.graphviews`, speak the
  GraphDB protocol only, and serve both entry points (the
  `visualize_graph` MCP tool and the CLI); the Kuzu-only ancestors are
  retired, and the init wizard's file count uses the protocol too.
- **Silent failures on write paths now log**: a failed node deletion in
  the incremental reindex (previously a ghost-node source reporting
  success), dropped CALLS edges from the precise resolver, a malformed
  config skipping `extra_dirs`, a failed read-only close before a
  write open, and the FTS MATCH falling back to LIKE all leave a trace
  in the activity log or on stderr instead of being swallowed.
- **Timeouts on every git subprocess**: seven call sites (post-commit
  hook, git hooks setup, changed-files MCP tool, `cgh changes`) ran
  git with no deadline; a wedged git froze the caller. All now time
  out (30-60 s) and their callers handle the expiry.

### Security
- **A "local" backend claim is now earned by the URL, not declared**:
  the Ollama backends of cgh-summarize and cgh-vision labeled
  themselves local while `ollama_url` accepted any host, so in secure
  mode file content and raw image bytes could reach a non-loopback
  daemon without ever meeting the egress gate. A shared
  `is_loopback_url` helper (exposed through the plugin API) now
  classifies the backend from the configured host: summarize treats a
  remote Ollama as cloud (gated), vision refuses it outright in secure
  mode and audit-logs the departure in assist mode. Malformed URLs
  read as unavailable instead of crashing the probe.
- **cgh-bugreport's mode probe fails closed**: an unreadable config
  made the pre-send secure-mode confirmation silently skip; unknown
  mode now behaves as secure. The report spool directory is also
  created 0700, and the plugins' `git ls-files` calls carry the
  timeout every other subprocess in the tree already had.
- **The secure-mode probe fails closed**: if `record_findings` cannot
  determine the guard mode (unreadable config, transient error), it
  now pseudonymizes sensitive values instead of silently falling back
  to raw storage, and logs the failed probe. A broken probe can no
  longer void the secure-at-rest guarantee.
- **`add_directory` is confined**: the MCP tool indexes paths inside
  the repo root freely, but a path outside the root is only accepted
  when a human already declared it in `[cgh] extra_dirs` (via
  `cgh add-dir add` or config.toml), and the acceptance is logged.
  Without this, any prompt-injected MCP client could walk and index
  arbitrary readable directories, making their content queryable.

## [0.8.0] - 2026-07-29

### Added
- **Secure mode from the init wizard**: `cgh init` now asks whether to
  enable secure mode (assist stays the default and `--yes` alone never
  changes posture), and `cgh init --secure` enables it without
  prompting. Federated children initialized by a secure parent inherit
  the posture automatically, so a monorepo hardens as one unit.
- **Self-documenting default config**: the `config.toml` written by
  `cgh init` now lists every option cgh reads, active defaults live,
  optional ones commented out with an explanation (`mode`, log
  rotation, `extra_dirs`, `[plugins]` narrowing and the first-party
  `[plugin.*]` tables included). The file doubles as the reference a
  user edits instead of hunting through the docs, and a test keeps
  the template valid TOML even with every option uncommented.
- **IBM Bob integration** (`cgh setup bob`, detected by `cgh init`): a
  repo using Bob is recognized by its `.bob/` folder, a `.bobignore`
  file, or the `bob` binary on PATH. Setup registers the MCP server in
  `.bob/mcp.json` (Bob's project-level config), installs the bundled
  skills verbatim under `.bob/skills/` (Bob speaks the same Agent
  Skills standard as Claude Code, SKILL.md front matter included),
  drops the usage guidelines in `.bob/rules/` where every Bob mode
  loads them, and in secure mode the guard mirrors barred paths into a
  managed `.bobignore` block that `cgh guard sync` keeps fresh. Bob
  publishes no pre-tool veto hook, so the enforcement level is
  declared "partial": static file denies, honestly labeled.
- **IBM Bob summarize backend** (`cli:bob` in cgh-summarize): BobShell's
  headless mode (`bob -p`) joins the agent CLI backends. No model
  option: Bob's orchestration engine routes each call to a model on
  its own. Auto-selected after claude/gemini/codex when installed,
  and the Windows `.cmd` shim handling applies to it like the others.

## [0.7.3] - 2026-07-29

### Fixed
- **Deferred scans of binary documents on Windows**: docx/xlsx files
  decoded with `errors="replace"` kept embedded null characters, which
  no OS accepts in a subprocess argument, so summarize calls died with
  "embedded null character". Nulls are now stripped at both scanner
  text entry points, and when the excerpt is replacement-character
  soup the summarize prompt falls back to the parser's section
  previews (the real document text) instead of raw bytes.
- **npm-installed agent CLIs on Windows**: `claude`/`gemini` installed
  through npm are `.cmd` shims that `shutil.which` finds but
  `CreateProcess` cannot launch, so every summarize attempt failed
  with "[WinError 2] file not found" misleadingly pointing at the
  scanned file. The summarize backends now run the resolved
  `.cmd`/`.bat` path through `cmd /c`, and a backend failure is
  re-raised named after the backend, leaving nothing recorded so the
  file retries on its next change.

## [0.7.2] - 2026-07-29

### Added
- **`cgh[full]` extra**: the five first-party plugins plus the `langs`
  and `lsp` extras in one install. The tree-sitter grammars ship abi3
  wheels covering every Python cgh supports and jedi is pure Python,
  so the superset is safe everywhere; only the legacy kuzu backend
  stays out. The install scripts' `CGH_PLUGINS=1` now uses it.

## [0.7.1] - 2026-07-29

### Added
- **One-shot install**: `pip install "cgh[plugins]"` (or
  `uv tool install "cgh[plugins]"`) brings the core and the five
  first-party plugins together, and the one-line install scripts do
  the same with `CGH_PLUGINS=1` (bash) or `$env:CGH_PLUGINS = 1`
  (PowerShell).

## [0.7.0] - 2026-07-29

### Added
- **cgh-bugreport plugin** (in `plugins/cgh-bugreport`, published
  separately): crash reports that keep the egress promise. Payloads
  are built by allowlist, never by scrubbing: versions, OS, command
  name, exception type and stack frames normalized to cgh's own
  modules; exception messages, paths, arguments and log lines are not
  fields, so they structurally cannot leave, and the PII scanner runs
  over the finished payload as a loud tripwire. Reports spool locally
  (capped, purged, never indexed), `cgh bug preview` prints the exact
  raw payload, and `cgh bug send` is always explicit: it goes through
  the user's own gh CLI to a private repo only (public refused,
  unverifiable refused), dedups by fingerprint (version excluded so
  known crashes stay one issue), confirms the payload first in secure
  mode, and lands in activity.log. The core itself still contains no
  reporting code at all. Incident playbook in
  `docs/BUGREPORT_PLAYBOOK.md`.
- **`cgh init` propagates to federated children.** On a federated
  parent, init now offers (or, with `--yes`, just does) an init of
  every declared subrepo: uninitialized ones get a full init and
  index, initialized ones get the idempotent refresh (Kuzu
  auto-migration, hooks, missing config). Each child runs in its own
  subprocess with the new `--no-children` flag, so propagation stays
  single-level, a federation cycle cannot loop, and one failing child
  never aborts the others. Upgrading cgh on a big monorepo is now one
  `cgh init --yes` at the parent instead of one per subrepo.
- **Guard adapters for Gemini CLI and Codex CLI**, wired against their
  verified hook surfaces. Gemini enforces like Claude: a `BeforeTool`
  hook in `.gemini/settings.json` (matcher on `read_file`,
  `read_many_files`, `run_shell_command`, `search_file_content`,
  `glob`) feeds the same guard handler, exit 2 with a named reason
  denies. Codex is partial by nature: its `PreToolUse` hooks intercept
  shell commands only, so `cgh _hook_guard_codex` answers with the
  stdout JSON decision (both accepted field spellings) and the
  `codex_hooks = true` feature flag is set in `.codex/config.toml`.
  `cgh setup gemini|codex` installs the hooks; `cgh guard status` now
  reports each detected agent from its declared capability.
- **AgentIntegration surface**: the knowledge of each AI tool (detect
  it, install the cgh instructions, wire the guard, declare an honest
  enforcement level) now lives behind one protocol, with the four
  built-ins (Claude Code, Cursor, Codex, Gemini) as its first
  consumers. Plugins add new tools under the `integration` extension
  namespace and `cgh setup` and `cgh guard status` pick them up.
- **Session continuity: checkpoint and resume.** Clearing an agent's
  context stops costing anything. The `checkpoint` MCP tool persists a
  session digest that supersedes the previous one for the same session;
  `resume` returns ONE ranked, budget-capped bundle: standing
  instructions first (never truncated), then recent digests,
  task-relevant knowledge, open plans, and recent file summaries.
  Claude Code lifecycle hooks make it automatic: PreCompact and
  SessionEnd record a checkpoint marker even when the model forgot,
  and SessionStart prints a two-line header announcing the bundle, the
  full bundle loading on demand so it only costs tokens when used.
- **Knowledge store upgrades**: a `standing_instruction` kind for
  durable user rules (they lead every resume bundle), supersede links
  (a new entry can replace an older one, which drops out of searches
  and bundles), read-only federation on request (`scope="all"` on
  `knowledge_search` and `resume` pulls subrepo knowledge,
  scope-tagged, never by default), and `cgh memory review` listing
  stale entries for pruning.
- **Confidentiality guard**: detection is now enforced by default at the
  agent's own tools, not just at cgh's MCP responses. `cgh init` /
  `cgh setup claude` install a Claude Code pre-tool-use hook that
  consults the finding store before every Read, Grep, Glob or Bash call
  and denies access (exit 2 with a named reason) to files flagged
  confidential or carrying block-severity findings, in single-digit
  milliseconds via direct SQLite reads. Bash matching follows the mode:
  `assist` guards known read commands, `secure` denies any command
  whose arguments hit a flagged path. Fail posture follows the mode
  too: assist fails open with a logged warning, secure fails closed. In
  secure mode a second static layer mirrors flagged paths into
  `Read()` deny rules in `.claude/settings.local.json` (synced after
  `cgh classify train` or via `cgh guard sync`, user-authored rules
  never touched). `cgh guard status` reports the honest per-agent map:
  enforce, advisory, or unprotected, where the only barrier is the
  MCP-side gate. Every denial lands in activity.log.
- **cgh-classify plugin** (in `plugins/cgh-classify`, published
  separately): human-trainable confidentiality classification, pure
  standard library. `cgh classify label <file> [--not]` maintains the
  ground truth, `train` fits a TF-IDF + naive Bayes model on it and
  sweeps the repo, `review` lists the files the model is unsure about.
  The safety asymmetry is deliberate: a model prediction can only ever
  block (a predicted-confidential file gets the `confidential` finding),
  while only a human label can clear a file when `mode = "secure"`
  makes the egress gate an allowlist. Labels and model live next to the
  index, machine-local, retraining is instant.
- **cgh-summarize plugin** (in `plugins/cgh-summarize`, published
  separately): prose summaries of indexed files, produced by whatever
  model is already at hand. Backends: the agent CLIs in headless mode
  (`cli:claude` on a light model, `cli:gemini` flash tier, `cli:codex`),
  a local Ollama daemon (the model is one config line), any
  OpenAI-compatible endpoint (vLLM, LM Studio, watsonx, hosted APIs),
  and `structural`, cgh's own outline with no model at all. Third-party
  backends join through the `summarize.backend` extension namespace.
  Before any cloud backend sees a file, the egress gate checks its
  findings: confidential flags, block-severity secrets, and PII (unless
  `allow_pii = true`) stop it; with the new global `mode = "secure"`
  the gate switches to allowlist and only files explicitly labeled
  non-confidential go out. Local backends bypass the gate, every cloud
  call and every denial is logged to activity.log. Files under 4 KB are
  skipped; changed files keep their summary while drift stays under 30%
  of lines across at most 5 changes. Ships `cgh summarize status|run`,
  `cgh insights`, and the `summaries` / `corpus_insights` MCP tools;
  insights batch the gate-cleared summaries into one model call and
  persist the result to the knowledge store.
- **Global `mode` switch** in `[cgh]`: `assist` (default) or
  `secure`. Secure is assist plus enforcement, nothing turns off; gate
  and guard consumers derive their defaults from it, each overridable.
- **cgh-pii plugin** (in `plugins/cgh-pii`, published separately): every
  indexed file is scanned inline for personal data and credentials.
  Emails, international phone numbers, mod-97-validated IBANs and
  Luhn-validated card numbers become `pii.*` findings (severity warn);
  AWS access keys and PEM private key blocks become `secret.*` findings
  (severity block); hardcoded `password = "..."` assignments are warned
  about. Finding values carry only the match count and first line,
  never the matched data, so the FTS never spreads what the scanner
  detects. Keys can be disabled per repo, and an optional deferred NER
  tier (person names, locations) activates with `cgh-pii[ner]` plus
  `ner = true` under `[plugin.pii]`.
- **cgh-docs plugin** (in `plugins/cgh-docs`, published separately):
  pdf, docx and xlsx parsers. Pages, outline entries, Word headings and
  Excel sheets become document sections, searchable through
  `search_docs`, `doc_outline`, `fts_search` and the federated fan-out
  exactly like markdown. Parsing is best effort: an encrypted pdf or a
  corrupt workbook yields an empty index and a log line, never a failed
  scan. First pip-installable plugin, exercising the loader end to end.
- **Finding store and scanner pipeline**: plugin scanners now run,
  inline ones right after a file is indexed, heavy ones through a
  deferred queue that dedupes by git blob SHA and stays off the watcher
  hot path. Findings (`pii.email`, `secret.aws_key`, `confidential`,
  `summary`, ...) live in `.cgh/findings.db`, SQLite in WAL mode
  so they stay readable while an owner holds the graph write lock and
  when no owner runs at all. They feed the full-text search (a search
  for "IBAN" surfaces flagged files), are purged with their file, and
  are queryable through the federated `findings` MCP tool and the new
  `cgh findings` command (filters by file, key prefix, severity, scope
  tag per subrepo).
- **Plugin loader**: cgh discovers pip-installed plugins through the
  `cgh` entry point group. A plugin exposes `CGH_PLUGIN_API = 1` and
  `register(api)`; the versioned `PluginAPI` covers parsers (shared
  registry, indexer and watcher pick them up), per-file scanners
  (registered now, invoked once the finding store lands), MCP tools
  (called with the FastMCP instance at owner startup), CLI subcommands,
  and a generic namespaced extension registry so a plugin can extend
  another plugin. `[plugins] enabled / disabled` in config gates
  loading per repo, `[plugin.<name>]` tables pass through to each
  plugin, and the new `cgh plugins` command lists status, version, and
  surfaces. A broken, incompatible, or duplicate plugin is a warning
  and a status line, never a crash.

### Changed
- **License: plugin exception added.** Plugins that interact with cgh only
  through the documented plugin interfaces (the `cgh` entry-point group and
  the public plugin API) are not treated as derivative works and may be
  licensed under any terms, including commercial ones. Using cgh itself
  remains governed by the MIT + CC BY-NC-SA dual license. Groundwork for
  the plugin architecture design.

### Fixed
- **Federated children no longer starve the parent's fan-out.** An
  auto-started child owner held its graph write connection forever
  after the first watcher index, and since the graph backend refuses
  cross-process opens while a writer holds the lock, the parent's
  read-only fan-out lost that scope (`db unavailable (locked)`) until
  the child restarted; on a busy monorepo every child ended up locked
  within minutes. The child's owner now releases its write connection
  after each watcher burst when no MCP proxy is attached (reopened
  lazily on the next index or tool call), auto-started children are
  kept alive by a distinct `parent-<pid>` marker that never counts as
  an MCP worker, and the owner's tool connection cache was unified
  into the core connection authority so the release takes effect
  everywhere at once.
- **Flashing console windows on Windows.** A detached owner has no
  console, so every `git.exe` the watcher spawned opened its own
  conhost window; on a busy monorepo that meant a constant stream of
  flashing terminals (measured at ~24 git processes per 30 seconds).
  Every git and ripgrep subprocess now runs with `CREATE_NO_WINDOW`
  on Windows, and the watcher was reworked to batch: one debounce
  timer for the whole event burst and a single
  `git check-ignore --stdin` call for every uncached path, instead of
  one process per file. The dozens-of-git-per-burst pattern collapses
  to one, on every platform.
- **Kuzu migration on installs without the kuzu package**: on a kuzu-less
  install (the default on Python 3.14), the old `graph.db` reads as 0 rows,
  so the migration verifier flagged the fresh DuckDB index as "unexplained
  gains" and refused the swap forever, even with `--force`. The migration
  now detects that the kuzu package is missing, skips the meaningless count
  comparison, and completes the swap with an explicit `kuzu_unreadable`
  status: DuckDB is canonical by construction since it was just rebuilt from
  a full index of the working tree.

## [0.6.0] - 2026-07-24

### Added
- **Federated children auto-start**: when a parent owner starts, it now also
  starts the owner (with watcher) of every initialized subrepo whose owner is
  down, so child indexes stay fresh without running `cgh federate up` by hand.
  Children started this way carry the parent owner's pid as a worker marker
  and stop on their own a few seconds after the parent owner exits. Children
  already up are left untouched, which also keeps two repos federating each
  other from pinning each other alive. Opt out per repo with
  `federate_auto_up = false` under `[cgh]`.

### Fixed
- **CLI queries crashed on DuckDB repos**: `cgh search`, `cgh lookup`,
  `cgh callers`, `cgh callees`, and `cgh outline` still sent raw Cypher to the
  graph connection, which the DuckDB backend rejects with a ParserException.
  They now go through the backend-neutral GraphDB protocol, so they work on
  DuckDB and Kuzu alike. The crash only showed when no owner was running
  (with an owner up, the CLI silently fell back to FTS), which made federated
  setups look broken whenever the repos' owners were off.
- **CLI queries are now federated**: `cgh search` / `lookup` / `callers` /
  `callees` / `outline` fan out to subrepos like the MCP tools do, tagging
  results with a scope column instead of silently searching the parent only.

## [0.5.0] - 2026-06-08

A large feature release built on a full code audit (security, correctness,
readability, and roadmap). The MCP server now exposes 47 tools, there is a
new CI-oriented CLI command, broader language and framework coverage, and two
optional extras. Everything is additive and backwards compatible; the new
extras are opt-in and defaults are unchanged.

### Added
- **Code-intelligence MCP tools**: `file_summary` (one-shot file orientation),
  `impact_of` (reverse blast radius), `path_between` (shortest call/import
  path), `import_cycles` (SCC cycle detection), `tests_for` / `untested`
  (test-to-code mapping inferred from imports/calls + roles), `hotspots`
  (git churn x import centrality), and `who_knows` (file ownership from git).
- **`role` / `layer` filters** on `search_symbols` and `symbol_lookup`.
- **`cgh impact --since <ref>`**: a non-MCP CLI command for CI and PR bots that
  reports changed symbols, blast radius grouped by role/layer, endpoints
  touched, and tests to run, as a markdown summary or JSON. Reads the graph
  read-only, so no server needs to be running.
- **`cgh graph layers`**: a layer-to-layer dependency diagram (Mermaid/Graphviz).
- **Config-as-data parsers** for JSON / JSONC, YAML, and TOML (top-level keys
  become navigable sections: CI jobs, k8s kinds, compose services,
  package.json scripts, pyproject tables), and a **SQL DDL parser** that turns
  `CREATE TABLE` / `ALTER TABLE` into table sections with columns.
- **More endpoint frameworks**: Django urls, NestJS, Spring, and Gin/Echo, on
  top of the existing FastAPI / Flask / Nuxt / Express.
- **Optional `langs` extra** (`pip install "cgh[langs]"`): C# and Ruby
  tree-sitter parsers, kept optional so the core install stays lean and
  Python-3.14-safe.
- **Optional `lsp` extra** (`pip install "cgh[lsp]"`): opt-in precise
  cross-file CALLS resolution for Python via jedi, behind a `precise_calls`
  config flag (or `CGH_PRECISE_CALLS`).
- **Walk-up root discovery**: `cgh` now resolves the nearest ancestor
  `.cgh/` from any subdirectory, the way git finds its repo root, so the
  commands work from anywhere inside an initialized project.

### Fixed
- **DuckDB / Kuzu parity**: `purge_file_data` now also removes the inbound side
  of self-referential edges (CALLS, INHERITS) on DuckDB, so `find_callers` no
  longer returns ghost callers after a symbol changes.
- **CALLS resolution** prefers a same-file definition before falling back to
  repo-wide name matching, cutting spurious cross-file edges, and memoizes
  lookups per file.
- The indexer now **honors `max_file_size_kb` and `ignore_patterns`** (they
  were defined and documented but never enforced).
- **Federated subrepos are skipped on Windows.** `is_under_any` left an
  absolute candidate path unresolved and compared case-sensitively, so on the
  case-insensitive Windows filesystem every federated subrepo missed the skip
  list and the parent scanned the whole tree. Paths are now resolved and
  case-normalized on both sides.
- Module-level FTS and `.cghignore` caches are keyed by repo root, so a
  multi-repo process no longer crosses streams.
- `cgh status` shows `would create graph.duckdb` (not the Kuzu file) and
  `Endpoints: unknown` instead of a bare comma when the graph is unreadable.
- Markdown links resolve relative to the file that contains them.
- Barrel re-exports cap their per-import symbol edges; the git-diff discovery
  timeout matches `git ls-files`; `find` prunes ignore dirs at the walk level;
  and several silently-swallowed failures (connection close, query iteration,
  scan deletions) are now surfaced.

### Changed
- The parent + children federation fan-out is now a single shared helper
  (`federate_scoped` / `federate_flat`); the server modules use the canonical
  `_graphdb` names instead of the deprecated `_kuzu` aliases.
- `cmd_init` and `cmd_status` were decomposed into named phase helpers, the
  repeated `--root` argparse boilerplate was factored out, and CLI handlers
  are typed; `cmd_status`'s owner/RO/FTS fallback ladder gained tests.

### Security
- The owner's bearer-token check is now constant-time (`hmac.compare_digest`).
- Removed the dead `.mcp.json` auth env-injection path: the `0600`
  `.cgh/auth.key` file is the shared secret, and `.cgh/` is created
  `0700`. Corrected the auth documentation to match.
- `index_changed_files` rejects a `since` ref beginning with `-`, and
  `pattern_search` passes the user pattern after `--` (ripgrep) / via `-e`
  (git-grep), closing argument-injection vectors that could reach ripgrep's
  preprocessor.
- `force_index` refuses absolute paths that resolve outside the repo.
- The generated HTML diagram pins the Mermaid CDN script with an SRI hash.

## [0.4.6] - 2026-06-06

A cross-platform audit pass. Five parallel reviews of signals, paths, file
locking, terminal I/O, and shell handling surfaced a batch of Windows bugs,
all fixed here. `cgh serve`, `cgh reset`, `cgh federate`, and the memory and
plan indexes now work on Windows where they previously crashed or silently
did nothing.

### Fixed
- `cgh federate` on Windows stored subrepo paths with backslashes, which
  produced invalid TOML, so federated subrepos silently read back as none.
  Paths are now stored with forward slashes and the config writer escapes
  backslashes.
- Read-only SQLite opens used a `file:` URI built from a raw path, which is
  invalid on Windows. The FTS fan-out, the `cgh status` fallback, and the
  Read hook hint all silently failed there. Fixed with a portable URI helper.
- Git subprocess output was decoded with the locale codec on Windows, so
  non-ASCII filenames or commit messages produced mojibake or errors. All
  text-mode subprocess and file reads now use UTF-8.
- `cgh reset` ran `pkill`, which does not exist on Windows, and crashed.
- Stopping a process (`cgh serve --stop`, `cgh reset`, `cgh federate down`)
  used raw signals; on Windows that skipped cleanup. A cross-platform
  `terminate()` now handles both worlds. The spawned owner also detaches
  correctly on Windows so `--background` survives the launching shell.
- The Claude memory and plan index used a path slug that was wrong on
  Windows, so it pointed at a directory that never existed and returned no
  results. The slug now matches Claude Code on every platform.
- `.cghignore` patterns with a slash now match on Windows, and `owner.log`
  rotation no longer fails there.

### Changed
- `cgh ensurepath` on Windows prints a safe user-PATH edit instead of `setx`,
  which would duplicate and truncate PATH.

### Docs
- Refreshed the Limitations section: JS/TS imports do resolve to local files
  now (relative, tsconfig aliases, workspace packages); the large-repo timing
  note reflects the DuckDB default.

## [0.4.5] - 2026-06-05

This release focuses on Windows support and install ergonomics.

### Fixed
- `cgh serve` now works on Windows. Three platform breakages were fixed: the
  owner crashed referencing `signal.SIGHUP` (POSIX-only); the liveness probes
  used `os.kill(pid, 0)`, which terminates the target process on Windows
  rather than checking it; and a CRLF-tainted command token like `serve\r`
  was rejected by the argument parser.

### Added
- `python -m cgh` works as an alias for the `cgh` command, handy on Windows
  when the Scripts directory holding `cgh.exe` is not on PATH.
- `cgh ensurepath` adds the directory holding the `cgh` executable to your
  shell PATH (like `pipx ensurepath`). It detects Git Bash, WSL, Linux,
  macOS, and native Windows.
- Git hooks (`post-merge`, `post-checkout`, `post-rewrite`) that run an
  incremental reindex after a pull, merge, branch switch, or rebase, so the
  graph stays fresh when content arrives through git rather than a save.
  `cgh init` installs them, and `cgh hooks install | uninstall | status`
  manages them. cgh will not write into a shared `core.hooksPath` without
  `--shared`.
- The `cgh` banner now also shows on `--version`.

### Changed
- `install.sh` detects the environment (macOS, Linux, WSL, Git Bash), installs
  the correct PyPI package, and offers to fix PATH. A new `install.ps1` does
  the same for native Windows PowerShell.
- CI runs the full 3.11 through 3.14 matrix and a no-em-dashes prose check;
  `uv.lock` is committed and verified on every run.

## [0.4.4] - 2026-06-04

### Fixed
- The error shown when a repo is on the Kuzu backend but the `kuzu` package
  is not installed no longer dumps a Python traceback. It prints a clean
  panel with the reason and the ways to fix it, and re-raises the full stack
  only under `--verbose`. The error has its own `KuzuNotInstalled` type, still
  a `RuntimeError` subclass so existing handlers keep working.
- That same message no longer points at `docs/CONFIGURATION.md`, which is not
  shipped in the wheel, so pip and uv-tool users could not open it. It now
  lists copy-pasteable commands, one per line, including "delete graph.db and
  run `cgh index`" to reindex fresh on DuckDB.

### Changed
- Documentation now states the dual license is conjunctive: MIT **and**
  CC BY-NC-SA 4.0 apply together, not a choice between them. Added a
  `CHANGELOG.md` and a Changelog link in the package metadata.

## [0.4.3] - 2026-06-03

### Fixed
- `cgh federate add` now accepts subrepos indexed on DuckDB. It previously
  rejected them with ".cgh/ exists but graph.db missing" because the
  CLI gated on the Kuzu file instead of "any graph DB present". The status
  table also reports the backend per subrepo (`ok (duckdb)` / `ok (kuzu)`).
- Federated read-only fan-out degrades gracefully when a Kuzu child repo is
  declared under a parent install that lacks the optional `kuzu` extra,
  instead of raising `ModuleNotFoundError` mid-query.

## [0.4.2] - 2026-06-03

### Added
- Python 3.14 support. `requires-python` no longer carries an upper cap and
  the `Programming Language :: Python :: 3.14` classifier ships in the
  package metadata.

### Changed
- Kuzu is now an optional extra. `pip install cgh` pulls only DuckDB; run
  `pip install cgh[kuzu]` to enable the legacy Kuzu backend. This is what
  unblocks installs on Python 3.14, where Kuzu has no wheels yet. The Kuzu
  imports across `core/db.py` and `core/schema.py` are lazy, and selecting
  the Kuzu backend without the extra installed raises a clear error pointing
  at `pip install cgh[kuzu]` or `cgh migrate-to-duckdb`.

## [0.4.1] - 2026-06-03

This is the first published release of the 0.4 line (0.4.0 was withdrawn from
PyPI and its version number is permanently blocked there).

### Added
- DuckDB graph backend, selectable via `CGH_DB=duckdb` or auto-detected from
  the files on disk (`graph.duckdb` -> DuckDB, `graph.db` -> Kuzu).
- `cgh migrate-to-duckdb` command: re-indexes a Kuzu repo into DuckDB,
  verifies node/edge counts, and optionally deletes the old `graph.db`.
- Backend row in `cgh status` showing which graph backend is active.
- Backend-neutral federation: a parent can fan out read-only queries across
  child subrepos running a mix of Kuzu and DuckDB.

### Changed
- **DuckDB is now the default graph backend.** Fresh repos index into
  `graph.duckdb`; existing Kuzu repos are auto-migrated to DuckDB on the next
  `cgh init`. DuckDB is roughly 2x smaller on disk and indexes substantially
  faster than Kuzu on the same source.
- The whole graph layer was ported behind `GraphDB` / `QueryResult` protocols
  so backends are swappable: indexer, query tools, arch/docs/dead-code tools,
  viz, CLI stats, and federation all run backend-neutral.

### Fixed
- `cgh init` no longer crashes mid-index when a read-only connection is
  already cached: DuckDB rejects a same-file RO + RW pair in one process, so
  the cached RO connection is now closed before opening RW.
- The migrate verifier tolerates known "stale Kuzu" signatures (IMPORTS edges
  going from 0 to N, or any metric where DuckDB <= Kuzu from ghost rows left
  by deleted files) and accepts DuckDB as canonical instead of bailing.

## [0.4.0] - 2026-05-31 (withdrawn)

Never successfully published to PyPI; the version is permanently blocked
there after the upload was deleted. Its contents shipped in 0.4.1 and later.
Highlights from this line:

### Added
- Go, Rust, and Java tree-sitter parsers.
- TypeScript path-alias resolution from `tsconfig.json`.
- npm / pnpm / yarn workspace package import resolution.
- `cgh status` shows the installed cgh version.

### Changed
- Repository restructured: the top of `cgh/` is now three files
  (`__init__.py`, `__main__.py`, `indexer.py`) with everything else grouped
  into subpackages (`core/`, `parsers/`, `imports/`, `state/`, `analysis/`,
  `server/`, `cli/`, ...).

### Fixed
- IMPORTS edges are actually written to the graph (they were computed but
  never persisted).
- Identifiers are NFKC-normalized and the call filter is Unicode-aware.
- Parse errors are handled robustly and bad files are skipped cleanly.
- CALLS edges to language builtins are skipped.

## [0.3.1] - 2026-05-29

### Added
- Claude Code `PreToolUse` hooks for Grep and Read, plus `cgh doctor` to
  audit the Claude Code integration for drift.
- `cgh index` routes through a running owner via MCP when one is alive.

### Fixed
- Python capped to `<3.14` until Kuzu ships cp314 wheels (lifted again in
  0.4.2 once Kuzu became optional).

## [0.3.0] - 2026-05-17

First tagged release on PyPI.

[Unreleased]: https://github.com/altikva/cgh/compare/v0.21.1...HEAD
[0.21.1]: https://github.com/altikva/cgh/compare/v0.21.0...v0.21.1
[0.21.0]: https://github.com/altikva/cgh/compare/v0.20.1...v0.21.0
[0.20.1]: https://github.com/altikva/cgh/compare/v0.20.0...v0.20.1
[0.20.0]: https://github.com/altikva/cgh/compare/v0.19.1...v0.20.0
[0.19.1]: https://github.com/altikva/cgh/compare/v0.19.0...v0.19.1
[0.19.0]: https://github.com/altikva/cgh/compare/v0.18.0...v0.19.0
[0.18.0]: https://github.com/altikva/cgh/compare/v0.17.1...v0.18.0
[0.17.1]: https://github.com/altikva/cgh/compare/v0.17.0...v0.17.1
[0.17.0]: https://github.com/altikva/cgh/compare/v0.16.1...v0.17.0
[0.16.1]: https://github.com/altikva/cgh/compare/v0.16.0...v0.16.1
[0.16.0]: https://github.com/altikva/cgh/compare/v0.15.0...v0.16.0
[0.15.0]: https://github.com/altikva/cgh/compare/v0.14.5...v0.15.0
[0.14.5]: https://github.com/altikva/cgh/compare/v0.14.4...v0.14.5
[0.14.4]: https://github.com/altikva/cgh/compare/v0.14.3...v0.14.4
[0.14.3]: https://github.com/altikva/cgh/compare/v0.14.2...v0.14.3
[0.14.2]: https://github.com/altikva/cgh/compare/v0.14.1...v0.14.2
[0.14.1]: https://github.com/altikva/cgh/compare/v0.14.0...v0.14.1
[0.14.0]: https://github.com/altikva/cgh/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/altikva/cgh/compare/v0.12.0...v0.13.0
[0.12.0]: https://github.com/altikva/cgh/compare/v0.11.8...v0.12.0
[0.11.8]: https://github.com/altikva/cgh/compare/v0.11.7...v0.11.8
[0.11.7]: https://github.com/altikva/cgh/compare/v0.11.6...v0.11.7
[0.11.6]: https://github.com/altikva/cgh/compare/v0.11.5...v0.11.6
[0.11.5]: https://github.com/altikva/cgh/compare/v0.11.4...v0.11.5
[0.11.4]: https://github.com/altikva/cgh/compare/v0.11.3...v0.11.4
[0.11.3]: https://github.com/altikva/cgh/compare/v0.11.2...v0.11.3
[0.11.2]: https://github.com/altikva/cgh/compare/v0.11.1...v0.11.2
[0.11.1]: https://github.com/altikva/cgh/compare/v0.11.0...v0.11.1
[0.11.0]: https://github.com/altikva/cgh/compare/v0.10.1...v0.11.0
[0.10.1]: https://github.com/altikva/cgh/compare/v0.10.0...v0.10.1
[0.10.0]: https://github.com/altikva/cgh/compare/v0.9.0...v0.10.0
[0.9.0]: https://github.com/altikva/cgh/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/altikva/cgh/compare/v0.7.3...v0.8.0
[0.7.3]: https://github.com/altikva/cgh/compare/v0.7.2...v0.7.3
[0.7.2]: https://github.com/altikva/cgh/compare/v0.7.1...v0.7.2
[0.7.1]: https://github.com/altikva/cgh/compare/v0.7.0...v0.7.1
[0.7.0]: https://github.com/altikva/cgh/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/altikva/cgh/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/altikva/cgh/compare/v0.4.6...v0.5.0
[0.4.6]: https://github.com/altikva/cgh/compare/v0.4.5...v0.4.6
[0.4.5]: https://github.com/altikva/cgh/compare/v0.4.4...v0.4.5
[0.4.4]: https://github.com/altikva/cgh/compare/v0.4.3...v0.4.4
[0.4.3]: https://github.com/altikva/cgh/compare/v0.4.2...v0.4.3
[0.4.2]: https://github.com/altikva/cgh/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/altikva/cgh/compare/v0.3.1...v0.4.1
[0.4.0]: https://github.com/altikva/cgh/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/altikva/cgh/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/altikva/cgh/releases/tag/v0.3.0
