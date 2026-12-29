# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-29
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __contributors__ = ["jndjama (Joy Ndjama)"]
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# __maintainer__ = "jndjama (Joy Ndjama)"
# __email__ = "joy.ndjama@altikva.com"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Speed of cgh on the pinned checkouts: cold index, index with
#              nothing to do, peak memory, and the wall time of one lookup and
#              one Read hook, each in a fresh process as an agent pays for it.
#              Timings depend on the machine, so they are never mixed with the
#              deterministic tiers. Runs are sequential on purpose.

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from bench._util import (
    CACHE_DIR,
    REPO_ROOT,
    RESULTS_DIR,
    BenchError,
    load_yaml,
    repo_checkout,
    repos_config,
    write_jsonl,
)

# Small enough to finish in about a minute. `--repos` takes any pinned repo.
DEFAULT_REPOS = ["express", "flask", "gin"]
# DuckDB, the default, last: its graph stays in the cache for the other tiers.
BACKENDS = ["sqlite", "duckdb"]


def timed_cgh(
    args: list[str], backend: str, stdin: str = ""
) -> tuple[float, float, str]:
    """Run one cgh command; return (seconds, peak RSS in MB, stdout).

    Output goes to files, so a chatty child never blocks on a full pipe, and
    os.wait4 gives the peak memory of this child alone.
    """
    env = {**os.environ, "NO_COLOR": "1", "CGH_DB": backend}
    with (
        tempfile.TemporaryFile("w+") as fin,
        tempfile.TemporaryFile("w+") as out,
        tempfile.TemporaryFile("w+") as err,
    ):
        fin.write(stdin)
        fin.seek(0)
        start = time.perf_counter()
        proc = subprocess.Popen(
            [sys.executable, "-m", "cgh", *args],
            cwd=str(REPO_ROOT),
            stdin=fin,
            stdout=out,
            stderr=err,
            env=env,
        )
        _, status, usage = os.wait4(proc.pid, 0)
        seconds = time.perf_counter() - start
        proc.returncode = os.waitstatus_to_exitcode(status)
        out.seek(0)
        err.seek(0)
        if proc.returncode != 0:
            raise BenchError(f"cgh {args[0]} failed: {err.read()[-500:]}")
        # ru_maxrss is in KB on Linux and in bytes on macOS.
        divisor = 1024 * 1024 if sys.platform == "darwin" else 1024
        return seconds, usage.ru_maxrss / divisor, out.read()


def reset_graph(checkout: Path) -> None:
    """Drop the checkout's .cgh/ so the next index parses every file.

    `cgh index --force` skips unchanged files, so it does not time a cold run.
    Only ever deletes inside the benchmark cache.
    """
    state = checkout / ".cgh"
    if not state.resolve().is_relative_to(CACHE_DIR.resolve()):
        raise BenchError(f"refusing to delete {state}: outside {CACHE_DIR}")
    shutil.rmtree(state, ignore_errors=True)
    state.mkdir(parents=True)


def first_question(name: str) -> dict[str, Any]:
    """The repo's first `locate` question, reused as the timed lookup."""
    spec = load_yaml(REPO_ROOT / "bench" / "questions" / f"{name}.yaml")
    return next(q for q in spec["questions"] if q["kind"] == "locate")


def biggest_source(checkout: Path) -> Path:
    """The largest tracked source file under 32 KB, for the Read hook."""
    listed = subprocess.run(
        [
            "git",
            "-C",
            str(checkout),
            "ls-files",
            "*.py",
            "*.js",
            "*.ts",
            "*.go",
            "*.rs",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    sizes = [
        (p.stat().st_size, p)
        for p in (checkout / f for f in listed)
        if p.is_file() and not p.is_symlink()
    ]
    return max((s, p) for s, p in sizes if s < 32 * 1024)[1]


def measure(name: str, backend: str, repeat: int) -> dict[str, Any]:
    checkout = repo_checkout(name)
    if not (checkout / ".git").is_dir():
        raise BenchError(f"{checkout} is missing; run `python -m bench.fetch`")
    root = str(checkout)
    index = ["index", "--root", root, "--force", "--no-claude-state"]
    question = first_question(name)
    target = biggest_source(checkout)
    payload = json.dumps(
        {
            "tool_name": "Read",
            "tool_input": {"file_path": str(target)},
            "cwd": root,
        }
    )

    reset_graph(checkout)
    cold, rss, _ = timed_cgh(index, backend)
    graph = "graph.sqlite" if backend == "sqlite" else "graph.duckdb"
    if not (checkout / ".cgh" / graph).is_file():
        raise BenchError(f"{name}: cgh did not build the {backend} graph")
    noop = [timed_cgh(index, backend)[0] for _ in range(repeat)]
    lookups = []
    for _ in range(repeat):
        seconds, _, answer = timed_cgh(
            ["lookup", question["arg"], "--root", root], backend
        )
        if question["expect"] not in answer:
            raise BenchError(f"{name}/{backend}: wrong answer to {question['id']}")
        lookups.append(seconds)
    hooks = [
        timed_cgh(["_hook_precheck_read"], backend, stdin=payload)[0]
        for _ in range(repeat)
    ]
    files = subprocess.run(
        ["git", "-C", root, "ls-files"], capture_output=True, text=True, check=True
    ).stdout.count("\n")
    return {
        "repo": name,
        "backend": backend,
        "tracked_files": files,
        "cold_index_s": round(cold, 2),
        "peak_rss_mb": round(rss),
        "noop_index_s": round(statistics.median(noop), 2),
        "lookup_cli_ms": round(statistics.median(lookups) * 1000),
        "read_hook_ms": round(statistics.median(hooks) * 1000),
        "repeat": repeat,
        "machine": f"{platform.system()} {platform.machine()}, {os.cpu_count()} cpus",
        "python": platform.python_version(),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="bench.speed_metric", description=__doc__)
    ap.add_argument("--repos", nargs="+", default=DEFAULT_REPOS)
    ap.add_argument("--backends", nargs="+", default=BACKENDS, choices=BACKENDS)
    ap.add_argument("--repeat", type=int, default=5)
    args = ap.parse_args(argv)
    try:
        unknown = set(args.repos) - set(repos_config()["repos"])
        if unknown:
            raise BenchError(f"not a pinned repo: {', '.join(sorted(unknown))}")
        rows = []
        for name in args.repos:
            for backend in args.backends:
                row = measure(name, backend, args.repeat)
                rows.append(row)
                print(
                    f"[speed] {name:<9} {backend:<7} cold={row['cold_index_s']:>7}s "
                    f"noop={row['noop_index_s']}s rss={row['peak_rss_mb']}MB "
                    f"lookup={row['lookup_cli_ms']}ms hook={row['read_hook_ms']}ms",
                    flush=True,
                )
        write_jsonl(RESULTS_DIR / "speed.jsonl", rows)
    except BenchError as exc:
        print(f"[speed] ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
