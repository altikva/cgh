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
```

Claude Code solves the tickets of `agent_tasks.yaml` with cgh installed, hook
answers off then on, and the merged pull request's own tests say whether it
did. `--max-run-usd` (1 by default) caps each run through Claude Code's own
budget option. The repos are public, so the model may know the fix: compare the
two arms, not the solve rate alone.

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
published by language in `BENCHMARK.md`, weak languages included. Tier 3 (a live
two-arm LLM comparison) is a separate task and is not implemented here.
