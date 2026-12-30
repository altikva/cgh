# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Find the texts cgh installed in a repo (rules, skills, blocks of
#              AGENTS.md and the like) and bring the old ones up to date. A
#              text is replaced only when it is, apart from its line endings,
#              one that a cgh version wrote: released_texts.json holds their
#              hashes, made by scripts/released_texts.py. Anything else was
#              edited by a person and is only named. Creates no file and
#              follows no symbolic link. A Windows directory junction is not
#              seen as a link: the files behind one are read and updated.

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from cgh.core.managed_block import edit_block, read_block, replace_file
from cgh.integrations import skill_installer as installer

State = Literal["old", "updated", "error", "kept", "retired", "missing"]

RELEASED = Path(__file__).with_name("released_texts.json")

# The files that can hold a cgh block, and the two blocks.
ROOT_FILES = ("AGENTS.md", "GEMINI.md", "CLAUDE.md", ".claude/CLAUDE.md")
KINDS = ("usage", "skills")
# The marks were named after "codegraph" up to 0.19.
PREFIXES = ("cgh", "codegraph")

_CLIENTS = {".claude": "claude", ".cursor": "cursor", ".bob": "bob"}

# What the commands print.
_LABELS: dict[State, str] = {
    "old": "would update",
    "updated": "updated",
    "error": "failed",
    "kept": "kept",
    "retired": "not shipped",
    "missing": "not installed",
}
_EDITED = "it was edited"
_LINK = "it is a link, cgh does not follow it"
_CHANGED = "it changed while cgh was reading it"
_TWO_BLOCKS = "this file also has a cgh-{kind} block, delete the older one"
_GONE = "cgh no longer ships it, delete it if you do not need it"
_RENAMED = "{new} replaced it, delete it if you do not need it"
_SETUP = (
    "but it also writes the MCP config, the hooks and the permissions, and "
    "overwrites the skills you edited"
)
_TO_RENAME = "`cgh setup {client}` adds {new} in its place, " + _SETUP
_TO_ADD = "`cgh setup {client}` adds it, " + _SETUP
_SESSION = (
    "cgh: an older version wrote {count} of the cgh texts in this repo. "
    "`cgh setup refresh` updates them and nothing else."
)


@dataclass
class Text:
    """A text of cgh that is not simply up to date. ``old`` is what the repo
    holds, ``new`` what this version writes."""

    name: str
    state: State
    why: str = ""
    path: Path = Path()
    old: bytes = b""
    new: bytes = b""
    marks: tuple[str, str] | None = None

    def update(self) -> None:
        """Write the new text. A failure is kept in ``state`` and ``why``."""
        try:
            if self.marks is None:
                done = replace_file(self.path, self.old, _unix(self.new))
            elif not self._block_is_unchanged(*self.marks):
                done = False
            else:
                start, end = self.marks
                block, folder = self.new.decode(), self.path.parent
                outcome = edit_block(
                    self.path, start, end, block, within=folder, add=False
                )
                done = outcome == "written"
        except OSError as exc:
            self.state, self.why = "error", f"cannot be written ({exc.strerror})"
            return
        self.state, self.why = ("updated", "") if done else ("kept", _CHANGED)

    def _block_is_unchanged(self, start: str, end: str) -> bool:
        """Whether the file still holds the block that was compared: edit_block
        replaces whatever is between the marks. The rest of the file may have
        changed, by the update of its other block for one."""
        try:
            block = read_block(self.path.read_bytes(), start, end)
        except ValueError:
            return False
        return block is not None and block.rstrip(b"\r\n") == self.old


class Scan:
    """A read-only pass over the cgh texts of a repo. ``texts`` holds those
    that are old, edited, no longer shipped or not installed, ``current`` how
    many are up to date."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(os.path.realpath(root))
        # {text: {hash: first release that wrote it}}
        self._released: dict[str, dict[str, str]] = json.loads(
            RELEASED.read_text(encoding="utf-8")
        )
        self._files = _current_files()
        self._found: dict[str, Text] = {}
        self._absent: set[str] = set()
        self.current = 0
        for rel, new in self._files.items():
            old = self._read(rel)
            if old is not None:
                self._compare(Text(rel, "old", "", self.root / rel, old, new), rel)
        for rel in ROOT_FILES:
            data = self._read(rel)
            for kind in KINDS if data is not None else ():
                self._scan_block(rel, kind, data)
        self._scan_retired()
        self._scan_missing()
        self.texts = list(self._found.values())

    def refresh(self) -> None:
        """Replace each old text. One that fails does not stop the others."""
        for text in self.texts:
            if text.state == "old":
                text.update()

    def count(self, state: State) -> int:
        return sum(text.state == state for text in self.texts)

    def report(self) -> list[str]:
        """One line per text, the ones to update first."""
        return [
            f"  {label:<14} {text.name}" + (f": {text.why}" if text.why else "")
            for state, label in _LABELS.items()
            for text in self.texts
            if text.state == state
        ]

    def _add(self, name: str, state: State, why: str) -> None:
        self._found[name] = Text(name, state, why)

    def _read(self, rel: str) -> bytes | None:
        """The file at ``rel``. None without one, or when it cannot be used:
        it is then named in ``texts``."""
        path = self.root / rel
        try:
            if not path.is_file():
                self._absent.add(rel)
                return None
            links = [p for p in (path, *path.parents) if p.is_symlink()]
            links = [p for p in links if p.is_relative_to(self.root)]
            if links:
                self._add(links[-1].relative_to(self.root).as_posix(), "kept", _LINK)
                return None
            return path.read_bytes()
        except OSError as exc:
            self._add(rel, "error", f"cannot be read ({exc.strerror})")
            return None

    def _is_released(self, key: str, text: bytes) -> bool:
        return digest(text) in self._released.get(text_key(key), ())

    def _compare(self, text: Text, key: str) -> None:
        # A block is compared without its last line ending: it can close a
        # file that has none.
        new = text.new.rstrip(b"\n") if text.marks else text.new
        if _unix(text.old) == _unix(new):
            self.current += 1
            return
        if not self._is_released(key, text.old):
            text.state, text.why = "kept", _EDITED
        self._found[text.name] = text

    def _scan_block(self, rel: str, kind: str, data: bytes) -> None:
        """The block under the marks of today, else under the older ones."""
        newer = False
        for prefix in PREFIXES:
            pair = marks(prefix, kind)
            name = f"{rel} ({prefix}-{kind} block)"
            try:
                old = read_block(data, *pair)
            except ValueError as why:
                self._add(name, "kept", str(why))
                newer = True
                continue
            if old is None:
                continue
            if newer:
                self._add(name, "kept", _TWO_BLOCKS.format(kind=kind))
                continue
            newer = True
            path = self.root / rel
            old, new = old.rstrip(b"\r\n"), _current_block(path, self.root, kind)
            self._compare(Text(name, "old", "", path, old, new, pair), kind)

    def _scan_retired(self) -> None:
        for key in self._released:
            for rel in sorted({key, key.replace(".claude/skills/", ".bob/skills/")}):
                if "/" not in rel or rel in self._files:
                    continue  # a block, or a text of today
                text = self._read(rel)
                if text is not None:
                    edited = "" if self._is_released(key, text) else _EDITED + "; "
                    self._add(_shown(rel), "retired", edited + self._replacement(rel))

    def _replacement(self, rel: str) -> str:
        """What took the place of a text cgh no longer ships."""
        new = rel.replace("00-codegraph", "cgh").replace("codegraph", "cgh")
        if new not in self._files:
            return _GONE
        if new not in self._absent:
            return _RENAMED.format(new=_shown(new))
        return _TO_RENAME.format(client=_CLIENTS[rel.split("/")[0]], new=_shown(new))

    def _scan_missing(self) -> None:
        for folder, client in _CLIENTS.items():
            skills = [
                rel
                for rel in self._files
                if rel.startswith(folder + "/") and "/cgh-usage." not in rel
            ]
            new = [rel for rel in skills if rel in self._absent]
            if len(new) == len(skills):
                continue  # no skill of cgh for this client
            for rel in new:
                self._add(_shown(rel), "missing", _TO_ADD.format(client=client))


def session_line(root: Path) -> str:
    """What a session start says of old texts, "" when there is none."""
    count = Scan(root).count("old")
    return _SESSION.format(count=count) if count else ""


def marks(prefix: str, kind: str) -> tuple[str, str]:
    return f"<!-- {prefix}-{kind}:start -->", f"<!-- {prefix}-{kind}:end -->"


def digest(text: bytes) -> str:
    """The same for Windows and Unix line endings."""
    return hashlib.sha256(_unix(text)).hexdigest()


def text_key(rel: str) -> str:
    """Where released_texts.json keeps the hashes of a file. Bob and Claude
    Code get the same skills."""
    return rel.replace(".bob/skills/", ".claude/skills/")


def _current_files() -> dict[str, bytes]:
    """What this version writes in each file it owns outright."""
    files = {
        ".claude/rules/cgh-usage.md": installer.CLAUDE_RULE_TEXT.encode(),
        ".cursor/rules/cgh-usage.mdc": installer.CURSOR_RULE_TEXT.encode(),
        ".bob/rules/cgh-usage.md": installer.BOB_RULE_TEXT.encode(),
    }
    for name, fm, body, folder in installer._iter_skills():
        files[f".cursor/rules/{name}.mdc"] = installer._format_mdc(fm, body).encode()
        for source in sorted(folder.rglob("*")):
            if source.is_file():
                rel = f"skills/{name}/{source.relative_to(folder).as_posix()}"
                files[f".claude/{rel}"] = files[f".bob/{rel}"] = source.read_bytes()
    return files


def _current_block(path: Path, root: Path, kind: str) -> bytes:
    if kind == "skills":
        return installer._format_agents_md_section()[0].encode()
    # A CLAUDE.md that another agent reads too, through a link, keeps the
    # full text.
    claude = path.name == "CLAUDE.md" and not installer._is_shared(root, path)
    return installer._usage_block("claude" if claude else "codex").encode()


def _shown(rel: str) -> str:
    """A skill goes by its folder."""
    return "/".join(rel.split("/")[:3]) if "/skills/" in rel else rel


def _unix(text: bytes) -> bytes:
    return text.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
