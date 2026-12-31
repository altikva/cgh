# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-11
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: `cgh setup repair`. Points the cgh entries already written in a
#              repo at the interpreter instead of the unsigned `cgh.exe` /
#              `cghw.exe` launcher. Only an MCP server entry whose command is a
#              cgh launcher (or a bare `python -m cgh`) and a hook command that
#              starts with a cgh launcher are rewritten; every other entry, and
#              every other field of a rewritten entry, is kept as written.
#                scan_repo     what would change, writing nothing
#                repair_repo   the same, written to disk

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from cgh.core.utils import write_json_file
from cgh.integrations import launcher
from cgh.integrations.mcp_name import MCP_CONFIG_FILES
from cgh.integrations.toml_config import NotEditable, parse_config, write_config

CODEX_CONFIG = ".codex/config.toml"
HOOK_SETTINGS_FILES = (
    ".claude/settings.json",
    ".claude/settings.local.json",
    ".bob/settings.json",
)


@dataclass
class Repair:
    """One file and how many entries in it point at a launcher."""

    file: str
    servers: int = 0
    hooks: int = 0
    unreadable: str = ""

    @property
    def count(self) -> int:
        return self.servers + self.hooks


@dataclass
class RepairResult:
    files: list[Repair] = field(default_factory=list)
    written: bool = False

    @property
    def changed(self) -> list[Repair]:
        return [f for f in self.files if f.count]

    @property
    def unreadable(self) -> list[Repair]:
        return [f for f in self.files if f.unreadable]


def _repair_json_servers(data: object, command: str, args: list[str]) -> int:
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return 0
    return sum(
        1
        for entry in servers.values()
        if isinstance(entry, dict) and launcher.rewrite_server(entry, command, args)
    )


def _repair_hooks(data: object, prefix: str) -> int:
    hooks = data.get("hooks") if isinstance(data, dict) else None
    if not isinstance(hooks, dict):
        return 0
    changed = 0
    for groups in hooks.values():
        if not isinstance(groups, list):
            continue
        for group in groups:
            inner = group.get("hooks") if isinstance(group, dict) else None
            for hook in inner if isinstance(inner, list) else []:
                text = hook.get("command") if isinstance(hook, dict) else None
                if not isinstance(text, str):
                    continue
                new = launcher.rewrite_hook_command(text, prefix)
                if new is not None and new != text:
                    hook["command"] = new
                    changed += 1
    return changed


def _load_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def _repair_toml(path: Path, command: str, args: list[str], write: bool) -> int:
    old = path.read_bytes()
    doc = parse_config(old)
    servers = doc.get("mcp_servers")
    if not isinstance(servers, dict):
        return 0
    changed = 0
    for entry in servers.values():
        if not isinstance(entry, dict):
            continue
        plain = {
            "command": entry.get("command"),
            "args": list(entry.get("args") or []),
        }
        if launcher.rewrite_server(plain, command, args):
            entry["command"] = plain["command"]
            entry["args"] = plain["args"]
            changed += 1
    if changed and write:
        write_config(path, old, doc)
    return changed


def _run(
    root: Path, write: bool, python: str | None, windows: bool | None
) -> RepairResult:
    command, args = launcher.interpreter(python), list(launcher.MODULE_ARGS)
    prefix = launcher.hook_prefix(command, windows, python)
    result = RepairResult(written=write)

    for rel in MCP_CONFIG_FILES:
        path = root / rel
        if not path.is_file():
            continue
        entry = Repair(rel)
        try:
            data = _load_json(path)
        except (OSError, ValueError) as exc:
            entry.unreadable = str(exc)
            result.files.append(entry)
            continue
        entry.servers = _repair_json_servers(data, command, args)
        if entry.servers and write:
            write_json_file(path, data)
        result.files.append(entry)

    toml_path = root / CODEX_CONFIG
    if toml_path.is_file():
        entry = Repair(CODEX_CONFIG)
        try:
            entry.servers = _repair_toml(toml_path, command, args, write)
        except (NotEditable, OSError) as exc:
            entry.unreadable = str(exc)
        except Exception as exc:
            # The message of tomlkit can quote the file.
            entry.unreadable = f"cgh cannot edit it ({type(exc).__name__})"
        result.files.append(entry)

    for rel in HOOK_SETTINGS_FILES:
        path = root / rel
        if not path.is_file():
            continue
        entry = Repair(rel)
        try:
            data = _load_json(path)
        except (OSError, ValueError) as exc:
            entry.unreadable = str(exc)
            result.files.append(entry)
            continue
        entry.hooks = _repair_hooks(data, prefix)
        if entry.hooks and write:
            write_json_file(path, data)
        result.files.append(entry)

    return result


def scan_repo(
    root: Path, python: str | None = None, windows: bool | None = None
) -> RepairResult:
    """The entries under `root` that still start cgh through a launcher.
    Writes nothing."""
    return _run(root, False, python, windows)


def repair_repo(
    root: Path, python: str | None = None, windows: bool | None = None
) -> RepairResult:
    """Rewrite those entries to start through the interpreter. A second run
    finds nothing left to change."""
    return _run(root, True, python, windows)
