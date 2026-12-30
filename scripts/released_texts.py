#!/usr/bin/env python3
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Write cgh/integrations/released_texts.json, the hashes by which
#              `cgh setup refresh` knows a text cgh wrote from one a person
#              edited. Run it after changing a rule, a skill or a block, with
#              the release tags fetched: uv run python scripts/released_texts.py
#              Part of the old texts lives in Python code, so for each v* tag
#              the installer of that release writes them itself, in a throwaway
#              directory. Only its functions that write texts are called. The
#              repo is read through `git show`. Each hash is stored with the
#              first release that wrote the text, or "unreleased" for one of
#              the current tree. A hash is never removed.

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from cgh.core.managed_block import read_block  # noqa: E402
from cgh.integrations.text_refresh import (  # noqa: E402
    KINDS,
    PREFIXES,
    RELEASED,
    ROOT_FILES,
    digest,
    marks,
    text_key,
)

# What the installer of a release needs, under its package. The __init__.py
# files are left out and replaced by empty ones, so no dependency is imported.
MODULES = (
    "skill_installer.py",
    "integrations/skill_installer.py",
    "integrations/tool_guide.py",
    "core/utils.py",
    "core/managed_block.py",
)

# Claude Code gets a rules file or a block of CLAUDE.md depending on its
# version: both are written, without looking for a `claude` command.
INSTALL = """
import importlib, sys
from pathlib import Path
source, module, out = sys.argv[1:]
sys.path.insert(0, source)
installer = importlib.import_module(module)
if not Path(installer.__file__).is_relative_to(source):
    sys.exit(f"imported {installer.__file__}, not the one of {source}")
tools = ["claude", "cursor", "codex", "gemini", "bob"]
for rules in (True, False):
    installer._claude_supports_rules = lambda: rules
    root = Path(out, str(rules))
    root.mkdir(parents=True)
    installer.install_for_tools(root, tools)
    for tool in tools:
        installer.install_usage_guidelines(root, tool)
"""


def git(*args: str) -> bytes:
    run = ["git", "-C", str(REPO), *args]
    return subprocess.run(run, capture_output=True, check=True, timeout=30).stdout


def release_files(tag: str) -> dict[str, str]:
    """{path: blob id} of the installer of ``tag`` and of its skills."""
    files = {}
    for line in git("ls-tree", "-r", tag).decode().splitlines():
        meta, path = line.split("\t")
        package, _, inside = path.partition("/")
        if package in PREFIXES and (inside in MODULES or inside.startswith("skills/")):
            files[path] = meta.split()[2]
    return files


def extract(files: dict[str, str], source: Path) -> str:
    """Write the files of a release under ``source``. Returns the name of its
    installer module."""
    for path, blob in files.items():
        target = source / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(git("show", blob))
        if path.endswith(".py"):
            for package in [target.parent, source / path.split("/")[0]]:
                (package / "__init__.py").touch()
    module = next(path for path in files if path.endswith("/skill_installer.py"))
    return module.removesuffix(".py").replace("/", ".")


def install(source: Path, module: str, work: Path) -> dict[str, set[str]]:
    """Let one installer write its texts under ``work``, and hash them."""
    out, home = work / "out", work / "home"
    home.mkdir(parents=True)
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home)}
    run = [sys.executable, "-I", "-B", "-c", INSTALL, str(source), module, str(out)]
    subprocess.run(run, check=True, timeout=30, cwd=work, env=env)
    found: dict[str, set[str]] = {}
    for root in out.iterdir():
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            rel, data = path.relative_to(root).as_posix(), path.read_bytes()
            if rel not in ROOT_FILES:
                found.setdefault(text_key(rel), set()).add(digest(data))
                continue
            for kind in KINDS:
                for prefix in PREFIXES:
                    block = read_block(data, *marks(prefix, kind))
                    if block is not None:
                        text = block.rstrip(b"\r\n")
                        found.setdefault(kind, set()).add(digest(text))
    return found


def main() -> int:
    tags = git("tag", "--list", "v*", "--sort=creatordate").decode().split()
    if not tags:
        print("no v* tag here: run `git fetch --tags` first", file=sys.stderr)
        return 1
    # {text: {hash: first release}}
    known: dict[str, dict[str, str]] = {}

    def add(found: dict[str, set[str]], release: str) -> None:
        for key, hashes in found.items():
            for value in hashes:
                known.setdefault(key, {}).setdefault(value, release)

    # Many releases share the same files: each set is installed once, for the
    # oldest tag that has it.
    releases: dict[frozenset[tuple[str, str]], str] = {}
    for tag in tags:
        releases.setdefault(frozenset(release_files(tag).items()), tag)
    with tempfile.TemporaryDirectory(prefix="cgh-released-") as tmp:
        for files, tag in releases.items():
            source = Path(tmp, tag, "source")
            module = extract(dict(files), source)
            add(install(source, module, Path(tmp, tag, "work")), tag)
        if RELEASED.exists():
            stored = json.loads(RELEASED.read_text(encoding="utf-8"))
            for key, hashes in stored.items():
                for value, release in hashes.items():
                    add({key: {value}}, release)
        current = install(REPO, "cgh.integrations.skill_installer", Path(tmp, "now"))
        add(current, "unreleased")

    text = json.dumps(known, indent=1, sort_keys=True)
    RELEASED.write_text(text + "\n", encoding="utf-8", newline="\n")
    count = sum(map(len, known.values()))
    print(f"{len(tags)} releases, {len(releases)} installers, {count} texts")
    return 0


if __name__ == "__main__":
    sys.exit(main())
