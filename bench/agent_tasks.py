# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-29
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Live agent benchmark. Runs the four tasks that the
#              claude-code-routing project published, on the same repo, with
#              Claude Code alone, with cgh, and optionally with that project's
#              own setup. Every answer is graded against the source by script.
#              Spends real money: nothing starts without --yes.
#
# The four prompts in PROMPTS are quoted unchanged from
# https://github.com/ToolMonsters/claude-code-routing (benchmark/prompts.json),
# MIT License, Copyright (c) 2026 Yonathan Cohen (Tool Monsters).

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from bench import arm_guard
from bench._util import BenchError

REQUESTS_URL = "https://github.com/psf/requests"
REQUESTS_SHA = "3c7baaa05ab4aa49cc819ce3a819d260de19c157"
ROUTING_URL = "https://github.com/ToolMonsters/claude-code-routing"
ROUTING_SHA = "4c664b54c1487e4462774abd9968c1813cf7c839"

ARMS = ("control", "cgh", "routing")
TOOLS = "Read,Grep,Glob,Bash,Write,Edit,Agent,Task"
SRC = "src/requests"

PROMPTS = {
    "s1": "Give me a complete inventory of every class, function and method defined in src/requests/sessions.py, src/requests/models.py and src/requests/adapters.py. One line per item: the qualified name and what it does. Do not skip any. Group by file.",
    "s2": "List every place in src/requests/utils.py and src/requests/cookies.py where an exception is raised or explicitly caught. For each one: the enclosing function, the exception class, and the condition. Be exhaustive, I will check against the source.",
    "s3": "Create tests/test_auth_stripping.py with pytest tests for Session.should_strip_auth and Session.rebuild_auth (src/requests/sessions.py). Match the exact style, imports, fixtures and naming conventions of tests/test_requests.py. Write the file to disk, then run: python3 -m py_compile tests/test_auth_stripping.py",
    "s4": "Create src/requests/models.pyi: a type stub with every public class and every public method and function signature from src/requests/models.py, in source order, with type hints where obvious. Write it to disk, then run: python3 -m py_compile src/requests/models.pyi",
}

# What a session cost on average in a first series on Opus 5.6, in dollars.
# Only used to announce an order of magnitude before spending.
_USD_PER_SESSION = 0.5


class TaskBenchError(BenchError):
    """The benchmark cannot go on (missing tool, drifted checkout, no login)."""


# ---------------------------------------------------------------------------
# Grading: every score is (found, expected), read from the pinned source
# ---------------------------------------------------------------------------


def definitions(source: str) -> list[str]:
    """Qualified names of every class, function and method, in source order."""
    found: list[str] = []

    def walk(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
                name = f"{prefix}{child.name}"
                found.append(name)
                walk(child, f"{name}.")
            else:
                walk(child, prefix)

    walk(ast.parse(source), "")
    return found


def exception_functions(source: str) -> set[str]:
    """Names of the functions that raise or catch, innermost function wins."""
    found: set[str] = set()

    def walk(node: ast.AST, owner: str | None) -> None:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            owner = node.name
        elif isinstance(node, ast.Raise | ast.ExceptHandler) and owner:
            found.add(owner)
        for child in ast.iter_child_nodes(node):
            walk(child, owner)

    walk(ast.parse(source), None)
    return found


def grade_inventory(answer: str, sources: list[str]) -> tuple[int, int]:
    """s1: a name defined N times across the files counts up to N mentions."""
    wanted = Counter(q.rsplit(".", 1)[-1] for s in sources for q in definitions(s))
    said = Counter(re.findall(r"[A-Za-z_]\w*", answer))
    return sum(min(n, said[name]) for name, n in wanted.items()), wanted.total()


def grade_exceptions(answer: str, sources: list[str]) -> tuple[int, int]:
    """s2: functions that raise or catch and are named in the answer."""
    said = set(re.findall(r"[A-Za-z_]\w*", answer))
    wanted = [name for s in sources for name in sorted(exception_functions(s))]
    return sum(name in said for name in wanted), len(wanted)


def grade_stub(stub: str, source: str) -> tuple[int, int]:
    """s4: public classes, functions and methods of the module in the stub."""

    def public(text: str) -> set[str]:
        return {
            q
            for q in definitions(text)
            if all(
                not p.startswith("_") or (p.startswith("__") and p.endswith("__"))
                for p in q.split(".")
            )
        }

    wanted = public(source)
    try:
        got = public(stub)
    except SyntaxError:
        return 0, len(wanted)
    return len(wanted & got), len(wanted)


def grade_tests(root: Path) -> tuple[int, int]:
    """s3: (tests that pass, tests that ran), from pytest itself."""
    target = "tests/test_auth_stripping.py"
    if not (root / target).is_file():
        return 0, 0
    if not shutil.which("uv"):
        raise TaskBenchError("uv is needed to run the tests written in s3")
    out = _run(
        [
            "uv", "run", "--no-project", "--with-editable", ".",
            "--with", "pytest", "--with", "pytest-httpbin", "--with", "pytest-mock",
            "--with", "trustme", "--with", "PySocks",
            "python", "-m", "pytest", "-q", "-p", "no:cacheprovider", target,
        ],
        cwd=root,
        check=False,
    ).stdout  # fmt: skip
    counts = {
        word: int(n)
        for n, word in re.findall(r"(\d+) (passed|failed|error)", out.splitlines()[-1])
    } if out.strip() else {}  # fmt: skip
    return counts.get("passed", 0), sum(counts.values())


def grade(task: str, root: Path, base: Path, answer: str) -> tuple[int, int]:
    """Grade one finished session against the untouched checkout in ``base``."""

    def src(*names: str) -> list[str]:
        return [(base / SRC / n).read_text(encoding="utf-8") for n in names]

    if task == "s1":
        return grade_inventory(answer, src("sessions.py", "models.py", "adapters.py"))
    if task == "s2":
        return grade_exceptions(answer, src("utils.py", "cookies.py"))
    if task == "s3":
        return grade_tests(root)
    stub = root / SRC / "models.pyi"
    text = stub.read_text(encoding="utf-8") if stub.is_file() else ""
    return grade_stub(text, src("models.py")[0])


# ---------------------------------------------------------------------------
# Transcript
# ---------------------------------------------------------------------------


def _events(path: Path) -> Iterator[dict[str, Any]]:
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            yield event


def read_transcript(path: Path) -> dict[str, Any]:
    """Cost, time, turns and tool use of one stream-json transcript.

    ``routing_usd`` is what the routing scripts spent in processes of their
    own, which the session total leaves out. ``cgh_calls`` counts MCP calls
    and shell uses of the CLI.
    """
    row: dict[str, Any] = {
        "ok": False, "answer": "", "session_usd": 0.0, "routing_usd": 0.0,
        "seconds": 0.0, "turns": 0, "full_reads": 0, "model": "", "mcp": {},
        **arm_guard.read_log(path.read_text(encoding="utf-8")),
    }  # fmt: skip
    for event in _events(path):
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            row["model"] = event.get("model", "")
            row["mcp"] = {
                s.get("name"): s.get("status") for s in event.get("mcp_servers") or []
            }
        elif kind in ("assistant", "user"):
            content = (event.get("message") or {}).get("content")
            for block in content if isinstance(content, list) else []:
                if block.get("type") == "tool_use":
                    name, args = block.get("name", ""), block.get("input") or {}
                    row["full_reads"] += name == "Read" and not (
                        args.get("offset") or args.get("limit")
                    )
                elif block.get("type") == "tool_result":
                    row["routing_usd"] += sum(
                        float(x)
                        for x in re.findall(
                            r"\[(?:code-write|bulk-read)\][^\n\"\\]*cost=\$([0-9.]+)",
                            json.dumps(block.get("content")),
                        )
                    )
        elif kind == "result":
            row["ok"] = not event.get("is_error") and event.get("subtype") == "success"
            row["answer"] = event.get("result") or ""
            row["session_usd"] = event.get("total_cost_usd") or 0.0
            row["seconds"] = (event.get("duration_ms") or 0) / 1000
            row["turns"] = event.get("num_turns") or 0
    row["usd"] = round(row["session_usd"] + row["routing_usd"], 4)
    return row


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------


def _run(
    cmd: list[str], cwd: Path, check: bool = True, timeout: int = 600,
    env: dict[str, str] | None = None,
):  # fmt: skip
    out = subprocess.run(
        cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout,
        check=False,
    )  # fmt: skip
    if check and out.returncode != 0:
        raise TaskBenchError(f"{' '.join(cmd[:3])} failed: {out.stderr.strip()[-400:]}")
    return out


def _checkout(url: str, sha: str, dest: Path) -> Path:
    """Clone ``url`` at exactly ``sha``; reuse a checkout already there."""
    if not dest.is_dir():
        dest.mkdir(parents=True)
        _run(["git", "init", "-q"], dest)
        _run(["git", "fetch", "-q", "--depth", "1", url, sha], dest)
        _run(["git", "checkout", "-q", "FETCH_HEAD"], dest)
    head = _run(["git", "rev-parse", "HEAD"], dest).stdout.strip()
    if head != sha:
        raise TaskBenchError(f"{dest} is at {head}, expected {sha}")
    return dest


def personal_rules_above(work: Path) -> list[Path]:
    """Instruction files a session run in ``work`` would pick up.

    Claude Code reads project instructions from the working directory and all
    its parents. A work folder under the home folder therefore loads the
    user's own ~/.claude rules as if they were the project's, whatever
    --setting-sources says, and every setup inherits them.
    """
    names = ("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md", ".claude/rules")
    return [p / n for p in (work, *work.parents) for n in names if (p / n).exists()]


def server_config(text: str, semantic: str) -> str:
    """The servers `cgh init` wrote, with the setting of this series."""
    config = json.loads(text)
    for server in config["mcpServers"].values():
        server["env"] = {**server.get("env", {}), arm_guard.ENV_VAR: semantic}
    return json.dumps(config)


def _prepare(arm: str, root: Path, work: Path, env: dict[str, str]) -> str:
    """Install one arm's setup in a fresh copy of the repo. Returns its MCP
    servers, as --mcp-config takes them."""
    if arm == "cgh":
        init = ["cgh", "init", "--yes", "--tools", "claude", "--root", "."]
        _run(init, root, env=env)
        written = (root / ".mcp.json").read_text(encoding="utf-8")
        return server_config(written, env[arm_guard.ENV_VAR])
    if arm == "routing":
        kit = _checkout(ROUTING_URL, ROUTING_SHA, work / "routing-kit")
        skills = root / ".claude" / "skills"
        shutil.copytree(kit / "skills", skills)
        for doc in skills.glob("*/SKILL.md"):
            text = doc.read_text(encoding="utf-8")
            doc.write_text(
                text.replace("~/.claude/bin", str(kit / "bin")), encoding="utf-8"
            )
        hook = {"type": "command", "command": f'"{kit}/hooks/block-big-reads.sh"'}
        settings = {
            "env": {"BLOCK_MIN_LINES": "350", "BLOCK_BIG_READS_BIN": str(kit / "bin")},
            "hooks": {"PreToolUse": [{"matcher": "Read|Bash", "hooks": [hook]}]},
        }
        (root / ".claude" / "settings.json").write_text(
            json.dumps(settings, indent=2), encoding="utf-8"
        )
    return '{"mcpServers": {}}'


def claude_command(
    claude: str, arm: str, prompt: str, model: str, cap: float, mcp: str
) -> list[str]:
    """The headless call. Only the project's own settings are loaded, so the
    user's hooks, permissions and MCP servers stay out of every arm. Rules are
    another matter: personal_rules_above guards those."""
    return [
        claude, "-p", prompt, "--model", model,
        "--output-format", "stream-json", "--verbose",
        "--setting-sources", "project,local",
        "--strict-mcp-config", "--mcp-config", mcp,
        "--max-budget-usd", str(cap),
        "--allowedTools", TOOLS + (",mcp__cgh" if arm == "cgh" else ""),
    ]  # fmt: skip


def _session(
    name: str, arm: str, prompt: str, base: Path, work: Path, opts: argparse.Namespace
) -> dict[str, Any]:
    """Run one headless session in a fresh copy of the repo, read its log."""
    root, log = work / name, work / f"{name}.jsonl"
    shutil.rmtree(root, ignore_errors=True)
    shutil.copytree(base, root, symlinks=True)
    commands = arm_guard.commands(work / f"bin_{name}", arm == "cgh")
    env = arm_guard.run_env(opts.semantic, commands)
    for inherited in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
        env.pop(inherited, None)
    mcp = _prepare(arm, root, work, env)
    print(f"  {name}: running", flush=True)
    try:
        with open(log, "w", encoding="utf-8") as out:
            subprocess.run(
                claude_command(opts.claude, arm, prompt, opts.model, opts.cap, mcp),
                cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=out,
                stderr=subprocess.DEVNULL, timeout=opts.timeout, check=False,
            )  # fmt: skip
    except subprocess.TimeoutExpired as exc:
        raise TaskBenchError(f"{name} ran past {opts.timeout}s") from exc
    finally:
        if arm == "cgh":
            _run(["cgh", "stop", "--root", "."], root, check=False, env=env)
    row = read_transcript(log)
    reason = arm_guard.why_not(arm == "cgh", row, commands)
    if not row["ok"]:
        reason = f"failed: {row['answer'][:300] or 'no result'}"
    if reason:
        arm_guard.stop(work, name, reason, row["usd"])
    return row


def run_one(
    arm: str, task: str, n: int, base: Path, work: Path, opts: argparse.Namespace
) -> dict[str, Any]:
    """Run and grade one session, or reuse it when it already succeeded."""
    name = f"{task}_{arm}_{n}"
    saved = work / f"{name}.json"
    if saved.is_file():
        row = json.loads(saved.read_text(encoding="utf-8"))
        for key, value in opts.series.items():
            if row.get(key) != value:
                raise TaskBenchError(
                    f"{saved} has {key} {row.get(key)}, this series has {value}. "
                    "Pass another --work folder"
                )
        print(f"  {name}: already done")
        return row
    row = _session(name, arm, PROMPTS[task], base, work, opts)
    row["found"], row["expected"] = grade(task, work / name, base, row.pop("answer"))
    row.update(task=task, arm=arm, run=n, **opts.series)
    saved.write_text(json.dumps(row, indent=2), encoding="utf-8")
    print(
        f"  {name}: ${row['usd']:.2f}, {row['seconds']:.0f}s, "
        f"{row['found']}/{row['expected']}"
    )
    return row


def warm_up(arm: str, base: Path, work: Path, opts: argparse.Namespace) -> float:
    """One short session of a setup, left out of the results: the first
    session of a setup pays to put its instructions in the prompt cache, and
    whichever task came first would carry that cost. Returns what it cost."""
    name = f"warmup_{arm}"
    return _session(name, arm, "Reply with the word ok.", base, work, opts)["usd"]


def report(rows: list[dict[str, Any]]) -> str:
    """Markdown table, one line per task and arm, medians over the runs."""
    lines = [
        "| task | setup | runs | cost | time | turns | full reads | cgh calls | graded |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for task in PROMPTS:
        for arm in ARMS:
            got = [r for r in rows if r["task"] == task and r["arm"] == arm]
            if not got:
                continue

            def mid(key: str, got: list[dict[str, Any]] = got) -> float:
                return statistics.median(r[key] for r in got)

            usd = [r["usd"] for r in got]
            spread = f" ({min(usd):.2f} to {max(usd):.2f})" if len(got) > 1 else ""
            marks = ", ".join(f"{r['found']}/{r['expected']}" for r in got)
            lines.append(
                f"| {task} | {arm} | {len(got)} | ${mid('usd'):.2f}{spread} "
                f"| {mid('seconds'):.0f}s | {mid('turns'):.0f} "
                f"| {mid('full_reads'):.0f} | {mid('cgh_calls'):.0f} | {marks} |"
            )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Live agent benchmark, spends money.")
    ap.add_argument("--runs", type=int, default=1, help="sessions per task and setup")
    ap.add_argument("--arms", default="control,cgh", help=f"among {','.join(ARMS)}")
    ap.add_argument("--tasks", default=",".join(PROMPTS))
    ap.add_argument("--model", default="opus")
    ap.add_argument("--cap", type=float, default=3.0, help="dollar cap per session")
    ap.add_argument("--timeout", type=int, default=1800, help="seconds per session")
    ap.add_argument("--claude", default=os.environ.get("CLAUDE_BIN", "claude"))
    ap.add_argument(
        "--work",
        type=Path,
        # Not under the home folder: see personal_rules_above.
        default=Path(tempfile.gettempdir()) / "cgh-bench-agent-tasks",
    )
    ap.add_argument(
        "--semantic", choices=["on", "off"], default="off",
        help="notes close in meaning in knowledge_search, for every setup",
    )  # fmt: skip
    ap.add_argument("--yes", action="store_true", help="spend the money")
    opts = ap.parse_args(argv)
    arms, tasks = opts.arms.split(","), opts.tasks.split(",")
    if set(arms) - set(ARMS) or set(tasks) - set(PROMPTS) or opts.runs < 1:
        ap.error("unknown setup or task, or fewer than one run")

    total = len(arms) * len(tasks) * opts.runs
    print(
        f"{total} graded Claude Code sessions with {opts.model}, about "
        f"${total * _USD_PER_SESSION:.0f}, never more than ${total * opts.cap:.0f} "
        f"without the routing setup's own calls, plus {len(arms)} short warm-ups."
    )
    if not opts.yes:
        print("Nothing was run. Add --yes to start.")
        return 0

    if names := arm_guard.machine_settings():
        print(f"Kept out of every session: {', '.join(names)}")
    rows: list[dict[str, Any]] = []
    warm_usd = 0.0
    try:
        needed = [opts.claude, "git"]
        needed += ["uv"] if "s3" in tasks else []
        for tool in needed:
            if not shutil.which(tool):
                raise TaskBenchError(f"{tool} is not on the PATH")
        work = opts.work.expanduser().resolve()
        if leaks := personal_rules_above(work):
            raise TaskBenchError(
                f"{leaks[0]} would reach every session. Pass a --work folder "
                "with no CLAUDE.md or .claude rules above it"
            )
        opts.series = arm_guard.series(opts.semantic)
        work.mkdir(parents=True, exist_ok=True)
        base = _checkout(REQUESTS_URL, REQUESTS_SHA, work / "base")
        for arm in arms:
            warm_usd += warm_up(arm, base, work, opts)
        for n in range(1, opts.runs + 1):
            for task in tasks:
                # Swap the order every run: the second session of a pair may
                # find part of its prompt already cached.
                for arm in arms if n % 2 else arms[::-1]:
                    rows.append(run_one(arm, task, n, base, work, opts))
    except BenchError as exc:
        spent = warm_usd + sum(r["usd"] for r in rows) + getattr(exc, "usd", 0.0)
        print(
            f"Stopped: {exc}\nThis series spent ${spent:.2f}. Finished sessions are "
            "kept, run it again to resume."
        )
        return 1

    summary = {
        "requests_sha": REQUESTS_SHA,
        "claude": _run([opts.claude, "--version"], work).stdout.strip(),
        **opts.series,
        "warm_up_usd": warm_usd,
        "sessions": rows,
    }
    out = work / "summary.json"
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(
        f"\n{report(rows)}\n\nTotal: ${sum(r['usd'] for r in rows):.2f}, and "
        f"${warm_usd:.2f} of warm-up. Data: {out}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
