# cgh benchmark harness

Public, reproducible, deterministic. It instruments real cgh tool usage on
pinned public repos instead of diffing two whole agent runs (LLM
non-determinism makes a before/after of full runs measure noise at small n).

The headline metrics are **context-token efficiency** (tier 1) and **impact
precision/recall** (tier 2). Billed API cost is not a headline: with prompt
caching the dollar delta is close to a wash, so it would mislead.

## Replay in one command

From the repo root:

```bash
python -m bench.run              # fetch + index + tier 1 + tier 2 + report
python -m bench.run --tier 1     # tier 1 only
python -m bench.run --tier 2     # tier 2 only (uses the committed PR truth)
python -m bench.run --no-fetch   # reuse the existing .bench-cache/ checkouts
```

`tiktoken` gives real `cl100k_base` counts; without it the harness falls back to
a documented bytes/4 estimate (consistently on both sides of every ratio). To
run with it under uv:

```bash
uv run --with tiktoken python -m bench.run
```

The generated report lands in `BENCHMARK.md` at the repo root, and the raw
per-question / per-PR rows in `bench/results/*.jsonl` (committed).

## What each file is

| File | Role |
|---|---|
| `repos.yaml` | Pinned repos: URL + real SHA, and the tokenizer name. |
| `questions/<repo>.yaml` | Fixed tier-1 questions (locate / callers / fts). |
| `pr_truth/<repo>.yaml` | Mechanically selected merged PRs: number, parent SHA, seed, co-change truth. |
| `fetch.py` | Clone + checkout the pinned SHA, and **verify HEAD == SHA** (abort on drift). |
| `index.py` | Build the cgh graph for each pinned checkout. |
| `context_metric.py` | Tier 1: cgh answer tokens vs grep corpus (naive + tight). |
| `impact_metric.py` | Tier 2: `build_impact_report` prediction vs PR co-change; also `--select`. |
| `speed_metric.py` | Cold and no-op index time, peak memory, lookup and Read hook latency, per backend. |
| `read_metric.py` | Tokens of a whole-file read vs the outline plus one symbol, by file size. |
| `report.py` | Aggregate `results/*.jsonl` into tables and rewrite `BENCHMARK.md`. |
| `run.py` | Orchestrator. |
| `arm_guard.py` | Shared by the two paid benches: keeps each side with or without cgh. |
| `_util.py` | Shared helpers (paths, tokenizer, git-grep corpus, percentiles). |

## Speed and whole-file reads

Two standalone measures, not part of `bench.run` or `BENCHMARK.md`:

```bash
python -m bench.speed_metric     # three repos, both backends, about 80 s here
python -m bench.read_metric      # every indexed repo, a few seconds
```

`speed_metric` depends on the machine: compare rows from one run only, and run
nothing else beside it. It deletes the checkout's `.cgh/` first, because
`cgh index --force` skips unchanged files and so does not time a cold index.
The lookup and hook figures include starting Python, which an agent pays on
every hook.

`read_metric` counts each file once and assumes the agent needs one symbol of
median size. That makes its saving a ceiling, not what a session will show.

## Agent trial (costs money)

```bash
python -m bench.agent_trial                       # check the tickets, no model
python -m bench.agent_trial --max-total-usd 10    # run, up to that amount
python -m bench.agent_trial --arms no-cgh answers-off --max-total-usd 10
```

Claude Code solves the tickets of `agent_trial.yaml` with cgh installed, hook
answers off then on, and the merged pull request's own tests say whether it
did. `--arms no-cgh answers-off` compares Claude Code without cgh to Claude Code
with it. The cgh arms get its hooks and MCP server, as the plugin installs them,
and an index built before the clock starts. One short session per arm comes
first, left out of the results: it pays for the prompt cache. `--max-run-usd` (1 by default) caps each run through Claude Code's own
budget option. The repos are public, so the model may know the fix: compare the
arms, not the solve rate alone.

**Run it on a machine that holds no secret.** The agent gets `Bash` and your
whole environment, tokens included, and nothing confines it to its checkout.
`--max-total-usd` counts one launch: a second launch starts again from zero.

Results are added to `results/agent_trial.jsonl`. Compare lines only when their
model, cgh version and Claude Code version match. The checkouts and transcripts
are in `cgh-bench-agent-trial` under the system temporary folder (`TMPDIR` moves
it). The script refuses to start under personal rules, as `agent_tasks.py` does,
or when that folder is a link, belongs to or can be written by someone else.

### With or without cgh, and how it is checked

`arm_guard.py` does this for `agent_trial.py` and `agent_tasks.py`:

- **With cgh**, a run counts only if its server was `connected` when it started.
  Absent, `pending` or `failed` stops the bench. Claude Code waits for the server
  from version 2.1.221 on; the log of the run gives the version. A server that
  is lost later in the run is not seen. The `cgh` on the `PATH` is this checkout.
- **Without cgh**, the `cgh` on the `PATH` answers "command not found" and leaves a
  trace. That trace, a cgh tool, or a shell command of the log that runs cgh stops
  the bench. Naming cgh (`grep cgh f`) does not.
- **Not seen**: a full path or `python -m cgh` inside a script, a name built in
  pieces, the files of cgh read from the disk. If the profile of your shell
  puts its own folders first on the `PATH`, only the log is left to tell.
- **False alarm**: text the agent writes through the shell (`cat > f <<EOF`) stops
  a run without cgh when one of its lines starts with `cgh`.
- **Settings**: the `CGH_*` variables of your machine are left out, and named on
  the screen. `--semantic on|off` (`off` by default) sets `CGH_KNOWLEDGE_SEMANTIC`
  on every side; `on` is refused when the model is not there. Your `~/.cgh` is
  still read.
- **Each result line** has the cgh version and commit (`-dirty` when files were
  changed), the setting, and whether the model was there.
- **A stopped run** is in no total and no median. Its cost is printed and kept in
  `stopped.jsonl` in the work folder. The runs finished before it are kept.
- **Unknown cost**: a run that goes past its time limit, or whose log has no result
  line, stops the bench but may have spent money. That cost is not in the total
  printed, nor in `stopped.jsonl`, where `agent_tasks.py` writes 0 for a log
  without a result line.

## Re-selecting the tier-2 PRs

PR selection needs the `gh` CLI (authenticated) and network. It is a separate,
explicit step so a normal replay stays offline and deterministic:

```bash
python -m bench.impact_metric --select flask requests          # default N=10
python -m bench.impact_metric --select flask -n 15             # more PRs
```

This rewrites `pr_truth/<repo>.yaml`. The selection is mechanical (see the
`rule` field it writes) so the set cannot be cherry-picked; commit the result.

## Answer formats (tier 1)

`search` emits `--json`; `lookup` and `callers` have no `--json` flag in this
cgh line, so their compact text stdout is what gets tokenised. In every case it
is the actual bytes a cgh-equipped agent reads to answer. The harness adds no
product logic: it only calls existing cgh code (`build_impact_report`,
`get_readonly_connection`, `reverse_import_bfs`) and the cgh CLI.

## Safety

Cloned repos under `.bench-cache/` are untrusted data. Each lives in its own
directory, paths are passed as arguments, and nothing inside them is executed:
the harness only clones, checks out, and parses them through cgh's indexer.
`.bench-cache/` is gitignored.

## Scope

Tiers 1 and 2 run over the full multi-language repo set (Python, JavaScript,
TypeScript, Go, Rust); `repos.yaml` names them and their language. Results are
published by language in `BENCHMARK.md`, weak languages included. Neither tier
starts an agent; the live comparison is the separate script below.

## Live agent tasks (costs money)

`agent_tasks.py` runs real Claude Code sessions, so it is not part of
`bench.run`. It takes the four tasks published by
[claude-code-routing](https://github.com/ToolMonsters/claude-code-routing) on
`psf/requests`, word for word, and runs each one with Claude Code alone and
with cgh as `cgh init` installs it. `--arms control,cgh,routing` adds that
project's own setup.

```bash
python -m bench.agent_tasks                  # print the cost, run nothing
python -m bench.agent_tasks --yes            # one run per task and setup
python -m bench.agent_tasks --runs 3 --yes   # enough to see the noise
```

It needs Python 3.11 with the dependencies of cgh, `claude` (signed in), `uv` and
`git`. It measures this checkout, not an installed cgh. Finished sessions are kept
in `cgh-bench-agent-tasks` under the system temporary folder, so a stopped run
resumes, with the same commit and the same `--semantic` only. Keep `--work` out of your home folder: Claude Code
reads the instructions of every parent folder, so your own `~/.claude` rules
would reach each setup. The script refuses to start in that case. Each setup
first gets one short session that is not counted, because the first session of
a setup pays for its prompt cache. The time to index the repo is not counted.

Answers are graded by script against the source:

| Task | Graded on |
|---|---|
| s1, inventory of 3 files | the 110 classes, functions and methods, by name |
| s2, raised and caught exceptions | the 24 functions that raise or catch, by name |
| s3, write tests | tests that pass, out of those written |
| s4, write a type stub | the 46 public classes, functions and methods |

s1 and s2 check that a name is there. They do not check what is said about it.
