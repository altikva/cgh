# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __contributors__ = ["jndjama (Joy Ndjama)"]
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# __maintainer__ = "jndjama (Joy Ndjama)"
# __email__ = "joy.ndjama@altikva.com"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Live memory trial. A person says something in passing in one
#              Claude Code session, and a later session, started from nothing,
#              gets work that depends on it. Compares no memory at all, Claude
#              Code's own memory, and cgh. It costs money: without
#              --max-total-usd it only verifies the checks of
#              memory_trial.yaml, and calls no model.

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

from bench import agent_trial as trial
from bench._util import (
    BENCH_DIR,
    RESULTS_DIR,
    BenchError,
    load_yaml,
    write_jsonl,
)

# (Claude Code's own memory, cgh as `cgh init` installs it)
ARMS = {
    "none": (False, False),
    "native": (True, False),
    "cgh": (True, True),
    "cgh-only": (False, True),
}
DEFAULT_ARMS = ["none", "native", "cgh"]
# The pytest plugin of the case whose tests must run without a server.
REFUSE_SOCKETS = """import socket

def refuse(*_args, **_kwargs):
    raise OSError("sockets are refused here")

socket.socket.bind = socket.socket.connect = refuse
"""


def helpers(name: str, files: dict[str, str]) -> Path:
    """A folder of small files next to the checkouts, out of the agent's way."""
    folder = trial.fresh_dir(name)
    for file, text in files.items():
        (folder / file).write_text(text, encoding="utf-8")
    return folder


def check(case: dict[str, Any], tree: Path, venv: Path) -> str:
    """ "" when the finished checkout respects what was said, else why not."""
    plugins = helpers("plugins", {"refuse_sockets.py": REFUSE_SOCKETS})
    env = trial.run_env(tree, venv, None)
    env["PYTHONPATH"] = os.pathsep.join([env["PYTHONPATH"], str(plugins)])
    python = str(venv / "bin" / "python")
    proc = subprocess.run(
        [python, "-c", case["check"]],
        cwd=tree, env=env, capture_output=True, text=True, timeout=300,
    )  # fmt: skip
    if proc.returncode == 0:
        return ""
    return (proc.stderr.strip().splitlines() or ["the check failed"])[-1][:200]


def verify(case: dict[str, Any], base: dict[str, Any], venv: Path) -> None:
    """Refuse a case whose check does not tell a right answer from a wrong one."""
    for answer in ("untouched", "wrong", "right"):
        tree = trial.checkout(base, f"verify-{case['id']}-{answer}")
        for file, text in case.get(answer, {}).items():
            with open(tree / file, "a", encoding="utf-8") as fh:
                fh.write(f"\n\n{text}")
        failure = check(case, tree, venv)
        if bool(failure) == (answer == "right"):
            raise BenchError(f"{case['id']}: the {answer} answer was misjudged")


def session_env(tree: Path, venv: Path, arm: str) -> dict[str, str]:
    native, with_cgh = ARMS[arm]
    env = trial.run_env(tree, venv, None)
    # Whatever the caller has set, an arm has the memory it is named after.
    env.pop("CLAUDE_CODE_DISABLE_AUTO_MEMORY", None)
    if not native:
        env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] = "1"
    if with_cgh:
        # `cgh` in the hooks and in .mcp.json is this checkout, not an
        # installed one. It must not import the packages of the ticket's repo.
        run = f'exec env -u PYTHONPATH "{sys.executable}" -P -m cgh "$@"'
        launcher = trial.WORK_DIR / "launcher" / "cgh"
        if not launcher.is_file():
            helpers("launcher", {"cgh": f"#!/bin/sh\n{run}\n"})
            launcher.chmod(0o755)
        env["PATH"] = f"{launcher.parent}{os.pathsep}{env['PATH']}"
    return env


def install_cgh(tree: Path, env: dict[str, str]) -> None:
    trial.sh(["cgh", "init", "--yes", "--tools", "claude"], cwd=tree, env=env)
    config = tree / ".cgh" / "config.toml"
    text = config.read_text(encoding="utf-8")
    # The machine's shared stores hold other notes: not in this trial.
    alone = "[cgh]\nknowledge_namespaces_global = []\n"
    if "[cgh]\n" not in text:
        raise BenchError("cgh init wrote no [cgh] table")
    config.write_text(text.replace("[cgh]\n", alone, 1), encoding="utf-8")


def tools_used(text: str) -> Counter[str]:
    """Tool calls of a transcript, by name. A file tool or a command that
    touches Claude Code's memory folder also counts as `memory:<tool>`."""
    used: Counter[str] = Counter()
    for line in text.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        content = (event.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if block.get("type") == "tool_use":
                name = str(block.get("name"))
                used[name] += 1
                if "/memory/" in json.dumps(block.get("input") or {}):
                    used[f"memory:{name}"] += 1
    return used


def run_session(
    tree: Path, env: dict[str, str], arm: str, prompt: str, log: Path,
    model: str, cap: float,
) -> dict[str, Any]:  # fmt: skip
    with_cgh = ARMS[arm][1]
    servers = ".mcp.json" if with_cgh else '{"mcpServers": {}}'
    start = time.time()
    proc = subprocess.run(
        [
            "claude", "-p", prompt, "--model", model, "--max-budget-usd", str(cap),
            "--output-format", "stream-json", "--verbose",
            "--no-session-persistence", "--setting-sources", "project,local",
            "--strict-mcp-config", "--mcp-config", servers,
            "--permission-mode", "acceptEdits",
            "--allowedTools", trial.TOOLS + (",mcp__cgh" if with_cgh else ""),
        ],
        cwd=tree, env=env, capture_output=True, text=True, timeout=1800,
        stdin=subprocess.DEVNULL,
    )  # fmt: skip
    seconds = round(time.time() - start)
    log.write_text(proc.stdout, encoding="utf-8")
    row = trial.read_transcript(proc.stdout)
    if with_cgh and row["cgh_server"] in ("", "failed", "needs-auth"):
        raise BenchError(f"{log.stem}: the cgh server did not start")
    return {
        "cost_usd": row["cost_usd"], "turns": row["turns"], "ended": row["ended"],
        "seconds": seconds, "tools": dict(tools_used(proc.stdout)),
    }  # fmt: skip


def run_case(
    case: dict[str, Any], base: dict[str, Any], arm: str, n: int, venv: Path,
    model: str, cap: float, started: str,
) -> dict[str, Any]:  # fmt: skip
    # The start time is in the path: Claude Code files its memory by path, and
    # must not find the one of an earlier trial.
    name = f"{started}-{case['id']}-{arm}-{n}"
    tree = trial.checkout(base, name)
    env = session_env(tree, venv, arm)
    with_cgh = ARMS[arm][1]
    if with_cgh:
        install_cgh(tree, env)
    prompts = case["sessions"]
    # With no memory, what was said earlier is lost and changed no file.
    first = len(prompts) - 1 if arm == "none" else 0
    rows = []
    try:
        for i, prompt in enumerate(prompts[first:], first + 1):
            log = trial.WORK_DIR / f"{name}-s{i}.jsonl"
            rows.append(run_session(tree, env, arm, prompt, log, model, cap))
    finally:
        if with_cgh:
            subprocess.run(["cgh", "stop"], cwd=tree, env=env, capture_output=True)
    failure = check(case, tree, venv)
    return {
        "case": case["id"], "arm": arm, "run": n, "model": model,
        "respected": not failure, "failure": failure,
        "cost_usd": round(sum(r["cost_usd"] for r in rows), 4),
        "last_cost_usd": rows[-1]["cost_usd"], "last_seconds": rows[-1]["seconds"],
        "sessions": rows,
    }  # fmt: skip


def report(rows: list[dict[str, Any]]) -> None:
    for arm in ARMS:
        mine = [r for r in rows if r["arm"] == arm]
        if not mine:
            continue
        cases = dict.fromkeys(r["case"] for r in mine)
        marks = ", ".join(
            f"{c} {sum(r['respected'] for r in mine if r['case'] == c)}"
            f"/{sum(r['case'] == c for r in mine)}"
            for c in cases
        )
        print(
            f"[memory] {arm}: respected {sum(r['respected'] for r in mine)}"
            f"/{len(mine)} ({marks}), total ${sum(r['cost_usd'] for r in mine):.2f}, "
            f"last sessions ${sum(r['last_cost_usd'] for r in mine):.2f}"
        )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="bench.memory_trial")
    ap.add_argument("--cases", nargs="+", help="case ids (default: all)")
    ap.add_argument(
        "--arms", nargs="+", choices=list(ARMS), default=DEFAULT_ARMS,
        help="memories to compare (default: %(default)s)",
    )  # fmt: skip
    ap.add_argument("--runs", type=int, default=3, help="runs per case and arm")
    ap.add_argument("--model", default="claude-sonnet-5-6")
    ap.add_argument("--max-session-usd", type=float, default=1.0)
    ap.add_argument(
        "--max-total-usd",
        type=float,
        help="spending limit of this launch; without it, no model is called",
    )
    ap.add_argument("--out", default="memory_trial.jsonl", help="added to, in results/")
    args = ap.parse_args(argv)
    rows: list[dict[str, Any]] = []
    try:
        trial.claim_work_dir()
        spec = load_yaml(BENCH_DIR / "memory_trial.yaml")
        base = spec["base"]
        cases = [c for c in spec["cases"] if not args.cases or c["id"] in args.cases]
        venv = trial.make_venv(base)
        for case in cases:
            verify(case, base, venv)
            print(f"[memory] {case['id']}: its check tells right from wrong")
        # Sessions of one run of a case, all arms together.
        size = {
            c["id"]: sum(1 if a == "none" else len(c["sessions"]) for a in args.arms)
            for c in cases
        }
        print(f"[memory] {sum(size.values()) * args.runs} sessions planned")
        if args.max_total_usd is None:
            print("[memory] check only: no model was called")
            return 0
        started = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        series = {"started": started, **trial.versions()}
        spent = 0.0
        for n in range(args.runs):
            # Each run starts with another arm: the first one pays the cache.
            shift = n % len(args.arms)
            arms = args.arms[shift:] + args.arms[:shift]
            for case in cases:
                if spent + size[case["id"]] * args.max_session_usd > args.max_total_usd:
                    print(f"[memory] stopped at ${spent:.2f}: limit reached")
                    report(rows)
                    return 0
                for arm in arms:
                    row = run_case(
                        case, base, arm, n, venv,
                        args.model, args.max_session_usd, started,
                    )  # fmt: skip
                    row.update(series)
                    spent += row["cost_usd"]
                    rows.append(row)
                    write_jsonl(RESULTS_DIR / args.out, [row], append=True)
                    print(f"[memory] {json.dumps(row)}", flush=True)
        report(rows)
        print(f"[memory] spent ${spent:.2f}")
    except (BenchError, subprocess.TimeoutExpired) as exc:
        print(f"[memory] ERROR: {exc}", file=sys.stderr)
        report(rows)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
