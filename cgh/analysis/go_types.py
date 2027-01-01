# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: The type of a Go value when another file of the repo declares it.
#              The parser reads one file, so for db in "db := store.Open()" it
#              records the way to the type, "?F:example.com/app/store!Open#0"
#              (see the note on types in parsers/golang.py). GoTypes follows it
#              through the declarations of the packages it names. These are read
#              from the files on disk, not from the graph, so the answer does
#              not depend on which files are indexed yet.

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from cgh.parsers.base import FileIndex
from cgh.parsers.golang import _BUILTIN, _ELEM, GoFile, go_declarations

# Declarations that need another declaration, and embedded types: how deep to
# look before giving up, which also ends a loop.
_MAX_DEPTH = 12
_HEAD = re.compile(r"\?([FVT]):([^|#]+)(?:#(\d+))?")


def is_way(text: str) -> bool:
    return text.startswith("?") and len(text) > 1


# The files read, by path: (mtime, size, declarations).
_READ: dict[str, tuple[int, int, GoFile | None]] = {}


def _read(path: str) -> GoFile | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    known = _READ.get(path)
    if known is None or known[:2] != (st.st_mtime_ns, st.st_size):
        try:
            file = go_declarations(path)
        except (OSError, RecursionError):
            file = None
        if len(_READ) >= 8192:
            _READ.clear()
        known = _READ[path] = (st.st_mtime_ns, st.st_size, file)
    return known[2]


def declarations_digest(path: str) -> str:
    """What a file says about types, as a short text that changes with it."""
    file = _read(path)
    if file is None:
        return ""
    parts = [
        sorted(file.imports.items()),
        *(sorted(getattr(file, table).items()) for table in _TABLES),
        sorted(file.types),
        sorted(file.interfaces),
    ]
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:16]


_TABLES = (
    *("fields", "results", "vars", "embeds", "elements", "aliases"),
    "underlying",
)


class _Package:
    """The declarations of the files of one directory, those of its tests
    last: {name: (what the file says, the file)} for each table."""

    def __init__(self, folder: str) -> None:
        self.types: set[str] = set()
        self.interfaces: set[str] = set()
        for table in _TABLES:
            setattr(self, table, {})
        try:
            names = [n for n in os.listdir(folder) if n.endswith(".go")]
        except OSError:
            names = []
        for name in sorted(names, key=lambda n: (n.endswith("_test.go"), n)):
            path = os.path.join(folder, name)
            file = _read(path)
            if file is None:
                continue
            self.types |= file.types
            self.interfaces |= file.interfaces
            for table in _TABLES:
                mine = getattr(self, table)
                for key, value in getattr(file, table).items():
                    mine.setdefault(key, (value, path))


class GoTypes:
    """Follow the ways to types of one repo. A package is read once, so use an
    instance for one round of links and drop it."""

    def __init__(self, root: Path | None) -> None:
        self.root = root
        self._packages: dict[str, _Package] = {}
        self._modules: dict[tuple[str, str], str] = {}
        self._folders: dict[str, str] = {}  # file: its directory

    def receiver(self, way: str, path: str) -> tuple[str, str] | None:
        """(directory, type name) of the value ``way`` leads to from the file
        ``path``; ("", "") when no type of the repo can be it, None when
        unknown."""
        found = self._follow(self._absolute(way, path), 0)
        if not found:
            return None
        if found.startswith((_BUILTIN, _ELEM)):
            return "", ""
        folder, _, name = found.rpartition("!")
        return folder, name

    def is_interface(self, folder: str, name: str) -> bool:
        return name in self._package(folder).interfaces

    def declaring(self, folder: str, cls: str, method: str) -> tuple[str, str]:
        """The type whose ``method`` a value of ``cls`` has: ``cls`` or a type
        it embeds, the nearest first. ``cls`` itself when none declares it."""
        level, seen = [(folder, cls)], set()
        while level:
            for where, name in level:
                if f"{name}.{method}" in self._package(where).results:
                    return where, name
            seen.update(level)
            below = []
            for where, name in level:
                texts, path = self._package(where).embeds.get(name, ((), ""))
                for text in texts:
                    found = self._follow(self._absolute(text, path), 0)
                    if found and not found.startswith((_BUILTIN, _ELEM)):
                        base, _, embedded = found.rpartition("!")
                        if (base, embedded) not in seen:
                            below.append((base, embedded))
            level = below
        return folder, cls

    def _package(self, folder: str) -> _Package:
        if folder not in self._packages:
            self._packages[folder] = _Package(folder)
        return self._packages[folder]

    def _folder(self, module: str, path: str) -> str:
        """The directory of an import of ``path``, "" when unsure and "!" when
        it is outside the repo."""
        from cgh.analysis.call_rules import EXTERNAL, Modules

        # Two files of a directory see the same modules.
        key = (os.path.dirname(path), module)
        if key not in self._modules:
            idx = FileIndex(path=path, lang="go")
            found = Modules(idx, self.root).lookup(module)
            if found not in ("", EXTERNAL):
                found = os.path.dirname(found) + os.sep
            self._modules[key] = found
        return self._modules[key]

    def _absolute(self, text: str, path: str) -> str:
        """A type or a way as ``path`` writes it, its package as a directory."""
        if text.startswith(_ELEM):
            inner = self._absolute(text[len(_ELEM) :], path)
            return _ELEM + inner
        if not text or text == _BUILTIN:
            return text
        prefix, rest = (text[:3], text[3:]) if is_way(text) else ("", text)
        head, bar, steps = rest.partition("|")
        module, bang, name = head.rpartition("!")
        if bang:
            folder = self._folder(module, path)
            if folder in ("", _BUILTIN):
                return folder
        else:
            folder = self._folders.get(path)
            if folder is None:
                folder = os.path.dirname(os.path.realpath(path)) + os.sep
                self._folders[path] = folder
        return f"{prefix}{folder}!{name}{bar}{steps}"

    def _follow(self, way: str, depth: int) -> str:
        """The type at the end of an absolute way: "<directory>!T", with a
        leading "[]" when it is a collection, "!" or ""."""
        if depth > _MAX_DEPTH:
            return ""
        if way.startswith(_ELEM):
            return way
        if not is_way(way):
            return self._named(way, depth)
        match = _HEAD.match(way)
        if match is None:
            return ""
        kind, head, nth = match.groups()
        folder, _, name = head.rpartition("!")
        package = self._package(folder)
        if kind == "T":
            found = self._named(head, depth)
        elif kind == "V":
            found = self._entry(package.vars, name, depth)
        elif name in package.types:
            found = self._named(head, depth)  # a conversion, T(x)
        else:
            found = self._result(package.results.get(name), int(nth or 0), depth)
        for step in filter(None, way[match.end() :].split("|")):
            found = self._step(found or "", step, depth)
            if not found:
                break
        return found or ""

    def _named(self, name: str, depth: int) -> str:
        """A type by its name, or what it is an alias of."""
        if not name or name == _BUILTIN:
            return name
        folder, _, cls = name.rpartition("!")
        package = self._package(folder)
        if cls in package.aliases:
            return self._entry(package.aliases, cls, depth) or ""
        return name if cls in package.types else ""

    def _entry(self, table: dict, key, depth: int) -> str | None:
        if key not in table:
            return None
        text, path = table[key]
        return self._follow(self._absolute(text, path), depth + 1)

    def _result(self, entry, nth: int, depth: int) -> str | None:
        if entry is None:
            return None
        texts, path = entry
        if nth >= len(texts):
            return ""
        return self._follow(self._absolute(texts[nth], path), depth + 1)

    def _step(self, owner: str, step: str, depth: int) -> str | None:
        """Where a field, a method result or an element of ``owner`` leads;
        None when the type and those it embeds have no such member."""
        if owner == _BUILTIN:
            return owner
        kind, _, name = step.partition(":")
        if owner.startswith(_ELEM):
            if kind != "e":
                return ""
            return self._follow(owner[len(_ELEM) :], depth + 1)
        if depth > _MAX_DEPTH or not owner:
            return ""
        folder, _, cls = owner.rpartition("!")
        package = self._package(folder)
        if kind == "e":
            found = self._entry(package.elements, cls, depth)
        elif kind == "f":
            found = self._entry(package.fields, (cls, name), depth)
        else:
            name, _, nth = name.partition("#")
            entry = package.results.get(f"{cls}.{name}")
            found = self._result(entry, int(nth or 0), depth)
        if found is not None:
            return found
        if cls in package.underlying and kind != "m":
            base = self._entry(package.underlying, cls, depth)
            return self._step(base or "", step, depth + 1)
        texts, path = package.embeds.get(cls, ((), ""))
        for text in texts:
            base = self._follow(self._absolute(text, path), depth + 1)
            if base and base != _BUILTIN:
                found = self._step(base, step, depth + 1)
                if found is not None:
                    return found
        return None
