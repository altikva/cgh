# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-29
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __contributors__ = ["jndjama (Joy Ndjama)"]
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# __maintainer__ = "jndjama (Joy Ndjama)"
# __email__ = "joy.ndjama@altikva.com"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Tier 3, a live trial. Claude Code solves the tickets of
#              agent_trial.yaml without cgh, or with cgh and hook answers off
#              or on (--arms), and the merged pull request's own tests judge
#              the result. It costs money: without --max-total-usd it only
#              checks the tickets, and calls no model.

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import stat
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from bench import arm_guard
from bench._util import (
    BENCH_DIR,
    REPO_ROOT,
    RESULTS_DIR,
    BenchError,
    load_yaml,
    repo_checkout,
    write_jsonl,
)
from bench.agent_tasks import personal_rules_above

# Outside the repo: an agent reads the instruction files of every parent folder.
WORK_DIR = Path(tempfile.gettempdir()).resolve() / "cgh-bench-agent-trial"
# CGH_HOOK_ANSWERS of each arm; None runs Claude Code without cgh.
ARMS = {"no-cgh": None, "answers-off": "0", "answers-on": "1"}
DEFAULT_ARMS = ["answers-off", "answers-on"]
# pytest 9.1 dropped a private name the flask fixtures of these commits use.
TEST_DEPS = ["pytest<9", "python-dotenv", "asgiref", "pytest-httpbin", "pytest-mock"]
TOOLS = "Read,Edit,Write,Grep,Glob,Bash"


def sh(args: list[str], cwd: Path | None = None, **kw: Any) -> str:
    proc = subprocess.run(args, cwd=cwd, capture_output=True, text=True, **kw)
    if proc.returncode != 0:
        raise BenchError(f"{' '.join(args[:4])} failed: {proc.stderr[-400:]}")
    return proc.stdout


def claim_work_dir() -> None:
    """Create the work folder, or refuse one that is not safe to run in."""
    if leaks := personal_rules_above(WORK_DIR):
        raise BenchError(
            f"{leaks[0]} would reach every session. Point TMPDIR at a folder with "
            "no CLAUDE.md or .claude rules above it"
        )
    try:
        WORK_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    except FileExistsError:
        pass  # a file or a dangling link: refused just below
    if not hasattr(os, "getuid"):
        return  # Windows: the temporary folder is the user's own
    # On a shared machine anyone can prepare this name under /tmp, and the
    # trial runs programs from it. lstat: a link is judged, not followed.
    info = WORK_DIR.lstat()
    mine = stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
    if not mine or info.st_mode & 0o022:
        raise BenchError(
            f"{WORK_DIR} is a link, belongs to someone else or can be written "
            "by others. Remove it, or point TMPDIR elsewhere"
        )


def versions() -> dict[str, str]:
    """What a result line needs so that two series are never mixed."""
    if not shutil.which("claude"):
        raise BenchError("claude is not on the PATH")
    return {"claude_version": sh(["claude", "--version"]).strip()}


def fresh_dir(name: str) -> Path:
    path = WORK_DIR / name
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    return path


def export(task: dict[str, Any], sha: str, dest: Path, paths: list[str]) -> None:
    """Write ``paths`` (everything when empty) of a commit into ``dest``."""
    tar = dest.parent / f"{dest.name}.tar"
    source = str(repo_checkout(task["repo"]))
    sh(["git", "-C", source, "archive", "-o", str(tar), sha, *paths])
    sh(["tar", "-xf", str(tar), "-C", str(dest)])
    tar.unlink()


def checkout(task: dict[str, Any], name: str) -> Path:
    """The ticket's parent commit as a new repo of one commit, so the fix is
    not in the history the agent can read."""
    dest = fresh_dir(name)
    export(task, task["parent"], dest, [])
    git = ["git", "-c", "user.name=bench", "-c", "user.email=bench@example.invalid"]
    sh(["git", "init", "-q"], cwd=dest)
    sh(["git", "add", "-A"], cwd=dest)
    sh([*git, "commit", "-qm", "base"], cwd=dest)
    return dest


def make_venv(task: dict[str, Any]) -> Path:
    """One venv per ticket with the project's dependencies. The project itself
    is imported from src/ of each run's checkout."""
    venv = WORK_DIR / f"venv-{task['id']}"
    if not (venv / "ok").is_file():
        tree = checkout(task, f"deps-{task['id']}")
        shutil.rmtree(venv, ignore_errors=True)
        sh(["uv", "venv", "-q", "-p", "3.13", str(venv)])
        extra = "[socks]" if task["repo"] == "requests" else ""
        python = ["-p", str(venv / "bin" / "python")]
        sh(["uv", "pip", "install", "-q", *python, f"{tree}{extra}", *TEST_DEPS])
        sh(["uv", "pip", "uninstall", "-q", *python, task["repo"]])
        (venv / "ok").touch()
    return venv


def run_env(
    tree: Path, venv: Path, answers: str | None, semantic: str = "off", *first: Path
) -> dict[str, str]:
    return {
        **arm_guard.run_env(semantic, *first, venv / "bin"),
        "VIRTUAL_ENV": str(venv),
        "PYTHONPATH": str(tree / "src"),
        "CGH_HOOK_ANSWERS": answers or "0",
    }


def passing_tests(task: dict[str, Any], tree: Path, venv: Path) -> set[str]:
    proc = subprocess.run(
        [str(venv / "bin" / "python"), "-m", "pytest", "-q", "-rA", *task["tests"]],
        cwd=tree,
        env=run_env(tree, venv, "0"),
        capture_output=True,
        text=True,
        timeout=300,
    )
    # A parametrized id can hold the checkout's path, which differs in each run.
    out = proc.stdout.replace(str(tree), "<tree>")
    return set(re.findall(r"^PASSED (.+?)$", out, re.M))


def required_tests(task: dict[str, Any], venv: Path) -> tuple[set[str], set[str]]:
    """(tests that pass once merged, those among them that fail before)."""
    tree = checkout(task, f"check-{task['id']}")
    export(task, task["merge"], tree, task["tests"])
    before = passing_tests(task, tree, venv)
    export(task, task["merge"], tree, ["src"])
    after = passing_tests(task, tree, venv)
    fixed = after - before
    if not fixed:
        raise BenchError(f"{task['id']}: its tests do not tell the fix apart")
    return after, fixed


def agent_config(tree: Path, semantic: str) -> tuple[str, str]:
    """The cgh hooks of the plugin and its MCP server, run from this checkout."""
    cgh = f"env -u PYTHONPATH {sys.executable} -m cgh"
    plugin = json.loads((REPO_ROOT / ".claude-plugin" / "hooks.json").read_text())
    entries = []
    for entry in plugin["hooks"]["PreToolUse"]:
        hooks = [
            {**h, "command": h["command"].replace("cgh ", f"{cgh} ", 1)}
            for h in entry["hooks"]
        ]
        entries.append({**entry, "hooks": hooks})
    server = {
        "command": sys.executable,
        "args": ["-m", "cgh", "serve", "--root", str(tree)],
        "env": {"PYTHONPATH": str(REPO_ROOT), arm_guard.ENV_VAR: semantic},
    }
    return (
        json.dumps({"hooks": {"PreToolUse": entries}}),
        json.dumps({"mcpServers": {"cgh": server}}),
    )


def read_transcript(text: str) -> dict[str, Any]:
    """Cost and token totals of a stream-json run, its Read and cgh calls, and
    the state of its cgh server ("" when it has none)."""
    result: dict[str, Any] | None = None
    whole = ranged = denied = 0
    for line in text.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "result":
            result = event
        content = (event.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if block.get("type") == "tool_use" and block.get("name") == "Read":
                args = block.get("input") or {}
                if "offset" in args or "limit" in args:
                    ranged += 1
                else:
                    whole += 1
            if block.get("type") == "tool_result" and "answered with its plan" in str(
                block.get("content")
            ):
                denied += 1
    if result is None:
        raise BenchError("the agent run gave no result line")
    if result.get("is_error") and not result.get("total_cost_usd"):
        # Signed out, offline, unknown model: not a ticket left unsolved.
        raise BenchError(f"the agent did not start: {result.get('result')}")
    usage = result.get("usage") or {}
    return {
        "cost_usd": float(result.get("total_cost_usd") or 0),
        "turns": result.get("num_turns"),
        "ended": result.get("subtype"),
        "input_tokens": sum(
            int(usage.get(k) or 0)
            for k in (
                "input_tokens",
                "cache_creation_input_tokens",
                "cache_read_input_tokens",
            )
        ),
        "output_tokens": int(usage.get("output_tokens") or 0),
        "whole_reads": whole,
        "ranged_reads": ranged,
        "denied_reads": denied,
        **arm_guard.read_log(text),
    }


def session(
    task: dict[str, Any], arm: str, name: str, prompt: str, venv: Path,
    model: str, cap: float, started: str, semantic: str,
) -> tuple[Path, dict[str, Any]]:  # fmt: skip
    """One headless run in a new checkout: the checkout, and what it cost."""
    tree = checkout(task, name)
    settings, servers, tools = "{}", '{"mcpServers": {}}', TOOLS
    with_cgh = ARMS[arm] is not None
    commands = arm_guard.commands(WORK_DIR / f"bin-{name}", with_cgh)
    clean = arm_guard.run_env(semantic)
    if with_cgh:
        # Outside git, so neither the index nor the agent's diff holds it.
        with open(tree / ".git" / "info" / "exclude", "a", encoding="utf-8") as fh:
            fh.write(".cgh/\n")
        (tree / ".cgh").mkdir()
        index = ["index", "--root", str(tree), "--force", "--no-claude-state"]
        sh([sys.executable, "-m", "cgh", *index], cwd=REPO_ROOT, env=clean)
        settings, servers = agent_config(tree, semantic)
        tools += ",mcp__cgh"
    start = time.time()
    try:
        proc = subprocess.run(
            [
                "claude", "-p", prompt,
                "--model", model, "--max-budget-usd", str(cap),
                "--output-format", "stream-json", "--verbose",
                "--no-session-persistence",
                "--setting-sources", "", "--settings", settings,
                "--strict-mcp-config", "--mcp-config", servers,
                "--permission-mode", "acceptEdits", "--allowedTools", tools,
            ],
            cwd=tree,
            env=run_env(tree, venv, ARMS[arm], semantic, commands),
            capture_output=True,
            text=True,
            timeout=1800,
            stdin=subprocess.DEVNULL,
        )  # fmt: skip
        seconds = round(time.time() - start)
    finally:
        if with_cgh:
            # The run's MCP server leaves an owner behind; it is not needed now.
            subprocess.run(
                [sys.executable, "-m", "cgh", "stop", "--root", str(tree)],
                cwd=REPO_ROOT,
                env=clean,
                capture_output=True,
            )
    (WORK_DIR / f"{started}-{name}.jsonl").write_text(proc.stdout, encoding="utf-8")
    row = {"seconds": seconds, **read_transcript(proc.stdout)}
    if reason := arm_guard.why_not(with_cgh, row, commands):
        arm_guard.stop(WORK_DIR, name, reason, row["cost_usd"])
    return tree, row


def run_agent(
    task: dict[str, Any], arm: str, n: int, venv: Path, required: set[str],
    model: str, cap: float, started: str, semantic: str,
) -> dict[str, Any]:  # fmt: skip
    prompt = f"{task['prompt']}\nChange the source, run the tests."
    name = f"{task['id']}-{arm}-{n}"
    tree, row = session(task, arm, name, prompt, venv, model, cap, started, semantic)
    export(task, task["merge"], tree, task["tests"])
    missing = required - passing_tests(task, tree, venv)
    return {
        "task": task["id"], "arm": arm, "run": n, "model": model,
        "solved": not missing, "missing_tests": len(missing), **row,
    }  # fmt: skip


def report(rows: list[dict[str, Any]]) -> None:
    for arm in ARMS:
        mine = [r for r in rows if r["arm"] == arm]
        if not mine:
            continue
        medians = {
            key: statistics.median(r[key] for r in mine)
            for key in ("cost_usd", "input_tokens", "output_tokens", "turns")
        }
        print(
            f"[trial] {arm}: solved {sum(r['solved'] for r in mine)}/{len(mine)}, "
            + ", ".join(f"median {k}={v:g}" for k, v in medians.items())
            + f", total cost={sum(r['cost_usd'] for r in mine):.2f}"
            + f", denied reads={sum(r['denied_reads'] for r in mine)}"
        )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="bench.agent_trial")
    ap.add_argument("--tasks", nargs="+", help="ticket ids (default: all)")
    ap.add_argument(
        "--arms",
        nargs="+",
        choices=list(ARMS),
        default=DEFAULT_ARMS,
        help="setups to compare (default: %(default)s)",
    )
    ap.add_argument("--runs", type=int, default=3, help="runs per ticket and arm")
    ap.add_argument("--model", default="claude-sonnet-5-6")
    ap.add_argument("--max-run-usd", type=float, default=1.0)
    ap.add_argument(
        "--max-total-usd",
        type=float,
        help="spending limit of this launch; without it, no model is called",
    )
    ap.add_argument("--out", default="agent_trial.jsonl", help="added to, in results/")
    ap.add_argument(
        "--semantic", choices=["on", "off"], default="off",
        help="notes close in meaning in knowledge_search, for every arm",
    )  # fmt: skip
    args = ap.parse_args(argv)
    rows: list[dict[str, Any]] = []
    spent = 0.0
    if names := arm_guard.machine_settings():
        print(f"[trial] kept out of every run: {', '.join(names)}")
    try:
        claim_work_dir()
        tasks = [
            t
            for t in load_yaml(BENCH_DIR / "agent_trial.yaml")["tasks"]
            if not args.tasks or t["id"] in args.tasks
        ]
        checked = []
        for task in tasks:
            venv = make_venv(task)
            required, fixed = required_tests(task, venv)
            checked.append((task, venv, required))
            print(
                f"[trial] {task['id']}: {len(fixed)} tests fail before the fix, "
                f"{len(required)} must pass after",
                flush=True,
            )
        planned = len(tasks) * len(args.arms) * args.runs
        ceiling = planned * args.max_run_usd
        print(
            f"[trial] {planned} runs planned, at most ${ceiling:.2f}, "
            f"after {len(args.arms)} warm-up runs"
        )
        if args.max_total_usd is None:
            print("[trial] check only: no model was called")
            return 0
        started = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        series = {
            "started": started, **versions(), **arm_guard.series(args.semantic),
        }  # fmt: skip
        # The first session of an arm pays to put its instructions in the prompt
        # cache. A short one, left out of the results, takes that cost.
        for arm in args.arms if checked else []:
            task, venv, _ = checked[0]
            if spent + args.max_run_usd > args.max_total_usd:
                print(f"[trial] stopped at ${spent:.2f}: limit reached")
                return 0
            _tree, row = session(
                task, arm, f"warmup-{arm}", "Reply with the word ok.", venv,
                args.model, args.max_run_usd, started, args.semantic,
            )  # fmt: skip
            spent += row["cost_usd"]
        print(f"[trial] warm-up: ${spent:.2f}", flush=True)
        # One run of every ticket and arm at a time: a trial stopped by its
        # limit still compares the arms on the same tickets.
        for n in range(args.runs):
            for task, venv, required in checked:
                pair_cap = args.max_run_usd * len(args.arms)
                if spent + pair_cap > args.max_total_usd:
                    print(f"[trial] stopped at ${spent:.2f}: limit reached")
                    report(rows)
                    return 0
                for arm in args.arms:
                    row = run_agent(
                        task, arm, n, venv, required,
                        args.model, args.max_run_usd, started, args.semantic,
                    )  # fmt: skip
                    row.update(series)
                    spent += row["cost_usd"]
                    rows.append(row)
                    write_jsonl(RESULTS_DIR / args.out, [row], append=True)
                    print(f"[trial] {json.dumps(row)}", flush=True)
        report(rows)
        print(f"[trial] spent ${spent:.2f}, warm-up included")
    except (BenchError, subprocess.TimeoutExpired) as exc:
        spent += getattr(exc, "usd", 0.0)
        print(f"[trial] ERROR: {exc}\n[trial] spent ${spent:.2f}", file=sys.stderr)
        report(rows)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
