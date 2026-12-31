# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: What the two paid benches share to be sure that a run is with or
#              without cgh as it says: its environment, the `cgh` it finds on
#              its PATH, and what its log shows. README.md lists the limits.

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from itertools import pairwise
from pathlib import Path
from typing import Any, NoReturn

from bench._util import REPO_ROOT, BenchError, write_jsonl
from cgh import __version__
from cgh.state.knowledge_vectors import ENV_VAR, model_available

_SEPARATORS = ";&|()\n`"
# What can stand before the command that really runs, and options with a value.
_BEFORE = re.compile(
    r"\w+=.*|-.*|\d+[smh]?|!|\{|env|exec|nohup|sudo|time|timeout|xargs"
    r"|uvx?|pipx|tool|run|if|then|else|do|while",
    re.S,
)
_WITH_VALUE = {"--from", "--with", "--python", "-p"}


class ArmStopped(BenchError):
    """A run that does not count, and what it cost all the same."""

    usd = 0.0


def stop(work: Path, name: str, reason: str, usd: float) -> NoReturn:
    """Give up on a paid run. ``stopped.jsonl`` keeps its cost."""
    row = {"name": name, "reason": reason, "usd": usd}
    write_jsonl(work / "stopped.jsonl", [row], append=True)
    exc = ArmStopped(f"{name}: {reason}. It cost ${usd:.2f} and is not counted")
    exc.usd = usd
    raise exc


def checkout_version() -> str:
    """The commit too: the version does not move between two checkouts."""
    describe = ["git", "describe", "--always", "--dirty", "--exclude=*"]
    out = subprocess.run(describe, cwd=REPO_ROOT, capture_output=True, text=True)
    if out.returncode != 0:
        raise BenchError(f"git describe failed: {out.stderr[-400:]}")
    return f"{__version__}+{out.stdout.strip()}"


def series(semantic: str) -> dict[str, Any]:
    """What each result line says of cgh, so that two series are never mixed."""
    model = model_available()
    if semantic == "on" and not model:
        raise BenchError("--semantic on, but the model is not on this machine")
    return {
        "cgh_version": checkout_version(),
        "knowledge_semantic": semantic,
        "semantic_model": model,
    }


def machine_settings() -> list[str]:
    """Names only: a value can be a secret."""
    return sorted(k for k in os.environ if k.startswith("CGH_"))


def run_env(semantic: str, *first_on_path: Path) -> dict[str, str]:
    """The environment of a run, without the cgh settings of the machine."""
    left_out = machine_settings()
    env = {k: v for k, v in os.environ.items() if k not in left_out}
    env["PATH"] = os.pathsep.join([*map(str, first_on_path), env["PATH"]])
    return {**env, ENV_VAR: semantic}


def commands(folder: Path, with_cgh: bool) -> Path:
    """A folder to put first on the PATH. Its `cgh` runs this checkout, or is
    not found and leaves a trace in ``called``."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "called").unlink(missing_ok=True)
    for name in ("cgh", "cghw"):
        if with_cgh:
            path, python = shlex.quote(str(REPO_ROOT)), shlex.quote(sys.executable)
            body = f'PYTHONPATH={path} exec {python} -P -m cgh "$@"'
        else:
            trace = shlex.quote(str(folder / "called"))
            body = f'echo x >> {trace}\necho "{name}: command not found" >&2\nexit 127'
        (folder / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        (folder / name).chmod(0o755)
    return folder


def calls_cgh(command: str) -> bool:
    """Whether a shell command runs cgh, not whether it names it: a false alarm
    throws away a paid run."""
    lexer = shlex.shlex(command, posix=True, punctuation_chars=_SEPARATORS)
    lexer.whitespace, lexer.whitespace_split, lexer.commenters = " \t\r", True, ""
    parts: list[list[str]] = [[]]
    try:
        for word in lexer:
            if word.strip(_SEPARATORS):
                parts[-1].append(word)
            else:
                parts.append([])
    except ValueError:
        pass  # a quote left open: what comes before it still counts
    return any(map(_runs_cgh, parts))


def _runs_cgh(words: list[str]) -> bool:
    if any("$(" in w and calls_cgh(w.split("$(", 1)[1]) for w in words):
        return True
    while words and _BEFORE.fullmatch(words[0]):
        words = words[2 if words[0] in _WITH_VALUE else 1 :]
    if not words:
        return False
    name = words[0].rsplit("/", 1)[-1]
    for flag, value in pairwise(words[1:]):
        if re.fullmatch(r"python[\d.]*", name) and flag == "-m":
            return value.split(".")[0] == "cgh"
        if name in ("sh", "bash", "zsh") and re.fullmatch(r"-\w*c", flag):
            return calls_cgh(value)
    return re.fullmatch(r"cghw?(@.*)?", name) is not None


def read_log(text: str) -> dict[str, Any]:
    """The state of the cgh server when the run started ("" when it has none),
    and the uses of cgh, by its tools or from the shell."""
    found = {"cgh_server": "", "cgh_calls": 0, "claude_code_version": ""}
    for line in text.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("subtype") == "init":
            states = {s["name"]: s["status"] for s in event.get("mcp_servers") or []}
            found["cgh_server"] = states.get("cgh", "")
            found["claude_code_version"] = event.get("claude_code_version", "")
            if errors := event.get("mcp_server_errors"):
                found["mcp_server_errors"] = errors
        content = (event.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if block.get("type") == "tool_use":
                name, args = str(block.get("name")), block.get("input") or {}
                found["cgh_calls"] += name.startswith("mcp__cgh") or (
                    name == "Bash" and calls_cgh(str(args.get("command", "")))
                )
    return found


def why_not(with_cgh: bool, found: dict[str, Any], folder: Path) -> str:
    """Why a run is not one with, or without, cgh; "" when it is."""
    state = found["cgh_server"]
    if with_cgh:
        # Without a later proof on purpose: keeping a pending server because
        # the agent used it would keep only the runs that use cgh.
        if state == "connected":
            return ""
        version = found["claude_code_version"] or "of unknown version"
        errors = found.get("mcp_server_errors", "")
        return (
            f"the cgh server did not start with the run: {state or 'absent'} "
            f"{errors} (Claude Code {version})"
        )
    if state or found["cgh_calls"] or (folder / "called").exists():
        return "a run without cgh had it or called it"
    return ""
