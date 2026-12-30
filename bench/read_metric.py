# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-29
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __contributors__ = ["jndjama (Joy Ndjama)"]
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# __maintainer__ = "jndjama (Joy Ndjama)"
# __email__ = "joy.ndjama@altikva.com"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: What a whole-file read costs, by file size, to choose the size
#              from which the Read hook answers with an outline. For each
#              indexed source file: the tokens of the full file, against the
#              tokens of the outline cgh gives plus its median-sized symbol. A
#              deterministic ceiling over the files, not a measure of what an
#              agent reads: each file counts once.

from __future__ import annotations

import sqlite3
import statistics
import sys
from pathlib import Path
from typing import Any

from bench._util import (
    RESULTS_DIR,
    BenchError,
    count_tokens,
    repo_checkout,
    repos_config,
    tokenizer_name,
    write_jsonl,
)
from cgh.cli.hook_answers import FULL_READ_ANSWER, format_outline

# The upper bound of each size band, in bytes. The last one matches the size
# past which answer mode already refuses a whole-file read.
BANDS = [
    ("under 4 KB", 4 * 1024),
    ("4 to 12 KB", 12 * 1024),
    ("12 to 32 KB", FULL_READ_ANSWER),
    ("over 32 KB", None),
]


def band_of(size: int) -> str:
    return next(label for label, top in BANDS if top is None or size <= top)


def file_costs(checkout: Path) -> list[dict[str, Any]]:
    """Token costs of every file cgh can outline in this checkout."""
    db = checkout / ".cgh" / "fts.db"
    if not db.is_file():
        raise BenchError(f"{checkout} is not indexed; run `python -m bench.index`")
    conn = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT file_path, kind, name, start_line, end_line FROM symbols "
            "WHERE kind != 'md_section' ORDER BY file_path, start_line"
        ).fetchall()
    finally:
        conn.close()
    by_file: dict[str, list[tuple]] = {}
    for path, *symbol in rows:
        by_file.setdefault(path, []).append(tuple(symbol))

    out = []
    for path, symbols in by_file.items():
        target = (checkout / path).resolve()
        if not target.is_relative_to(checkout.resolve()) or not target.is_file():
            continue
        rel = str(target.relative_to(checkout.resolve()))
        outline = format_outline(rel, symbols)
        if outline is None:
            continue  # too few symbols: cgh gives no outline either
        text = target.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        ordered = sorted(symbols, key=lambda s: s[3] - s[2])
        _, _, start, end = ordered[len(ordered) // 2]
        part = "\n".join(lines[max(start - 1, 0) : end])
        out.append(
            {
                "band": band_of(target.stat().st_size),
                "full": count_tokens(text),
                "outlined": count_tokens(outline) + count_tokens(part),
            }
        )
    return out


def summarize(repo: str, costs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    total = sum(c["full"] for c in costs) or 1
    rows = []
    for label, _ in BANDS:
        band = [c for c in costs if c["band"] == label]
        if not band:
            continue
        full = sum(c["full"] for c in band)
        outlined = sum(c["outlined"] for c in band)
        rows.append(
            {
                "repo": repo,
                "band": label,
                "files": len(band),
                "tokens_full": full,
                "share_of_tokens": round(full / total, 3),
                "tokens_outline_and_symbol": outlined,
                "saving": round(1 - outlined / full, 3),
                "median_full": round(statistics.median(c["full"] for c in band)),
                "files_where_outline_costs_more": sum(
                    c["outlined"] >= c["full"] for c in band
                ),
                "tokenizer": tokenizer_name(),
            }
        )
    return rows


def main(argv: list[str] | None = None) -> int:
    names = argv if argv is not None else sys.argv[1:]
    try:
        rows: list[dict[str, Any]] = []
        everything: list[dict[str, Any]] = []
        for name in names or list(repos_config()["repos"]):
            costs = file_costs(repo_checkout(name))
            everything += costs
            rows += summarize(name, costs)
        rows += summarize("all", everything)
        for r in rows:
            print(
                f"[read] {r['repo']:<9} {r['band']:<12} files={r['files']:>5} "
                f"share={r['share_of_tokens']:.0%} saving={r['saving']:.0%} "
                f"outline_costs_more={r['files_where_outline_costs_more']}"
            )
        write_jsonl(RESULTS_DIR / "read.jsonl", rows)
    except BenchError as exc:
        print(f"[read] ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
