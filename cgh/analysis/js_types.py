# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2027-01-01
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2027 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: The function a JS or TS call reaches through what other files
#              export. The parser leaves with each call the way to its receiver
#              (see parsers/js_types.py); this follows it through the modules of
#              the repo, into what a module exports, what a function returns and
#              the classes an instance inherits from. The files are read from
#              disk, so the answer does not depend on which ones are indexed.

from __future__ import annotations

import os
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

from cgh.parsers.base import FileIndex
from cgh.parsers.js_types import JsFile, JsThing, Way, declarations_of

_MAX_DEPTH = 60
_MAX_TYPES = 12
# Ways followed for one call before it is given up as unknown.
_MAX_STEPS = 3000
_NO_LOOP = 1 << 30
_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")

# A value is a tuple, its first item says what the rest is:
#   T path thing     a function, a class or an object of a file
#   N path thing     an instance of a class, or of a function
#   M path           a module
#   l values         a collection, by what it holds
#   x                a value of the language or of another library
#   ?                unknown
Value = tuple
_OTHER: Value = ("x",)
_UNKNOWN: Value = ("?",)
_Values = tuple[Value, ...]


@lru_cache(maxsize=16)
def _size_cap(root: Path, config_mtime_ns: int) -> int:
    from cgh.core.config import load_config

    return load_config(root).max_file_size_kb * 1024


def _readable(path: str, root: Path | None) -> bool:
    """Whether ``path`` is in what cgh indexes, and not too large for it."""
    from cgh.core.config import CONFIG_FILE, state_dir_for
    from cgh.imports.resolver import repo_folders, within

    if root is None or not within(Path(path), repo_folders(root)):
        return False
    try:
        config = os.stat(state_dir_for(root) / CONFIG_FILE).st_mtime_ns
    except OSError:
        config = 0
    try:
        return os.stat(path).st_size <= _size_cap(root, config)
    except OSError:
        return False


class JsTypes:
    """Follows the ways of one repo. What it finds is kept, so use an instance
    for one round of links and drop it. ``read_for`` gets, for each calling
    file, the files that its answers depend on."""

    def __init__(self, root: Path | None, read_for: dict[str, set[str]]) -> None:
        self.root = root
        self.read_for = read_for
        # {calling file: (name of a function, name it is called by)}
        self.renamed: dict[str, set[tuple[str, str]]] = {}
        self._files: dict[str, JsFile | None] = {}
        self._modules: dict[tuple[str, str], str] = {}
        self._found: dict[tuple, tuple[_Values, frozenset[str]]] = {}
        self._doing: dict[tuple, int] = {}
        # The outermost way being followed that a loop came back to.
        self._loop = _NO_LOOP
        self._steps = 0
        self._caller = ""
        self._read: set[str] = set()

    def called(self, way: Way, name: str, path: str) -> list[tuple[str, str]] | None:
        """The functions a call of ``name`` reaches, as (file, id after the
        path). ``way`` leads to its receiver, or to the function itself after an
        "f". An empty list when it leaves the repo, None when unknown."""
        self._read, self._steps, self._loop = set(), 0, _NO_LOOP
        self._caller = path
        if way[0] == "f":
            values = self._follow(way[1], path, 0)
        else:
            values = self._members(self._follow(way, path, 0), name, 0)
        values = tuple(v for one in values for v in self._value(one, 0))
        self.read_for.setdefault(path, set()).update(self._read)
        if self._steps > _MAX_STEPS:
            return None
        found: dict[tuple[str, str], None] = {}
        for value in values:
            if value[0] != "T":
                continue
            thing = self._thing(value)
            if thing is not None and thing.kind == "function":
                found[value[1], thing.id] = None
        named = [one for one in found if one[1]]
        if named or not values:
            return named or None
        # A function without a name is in the repo, but not in the graph.
        return [] if found or all(v == _OTHER for v in values) else None

    # -- files ------------------------------------------------------------------

    def _file(self, path: str) -> JsFile | None:
        self._read.add(path)
        if path not in self._files:
            read = path.endswith(_SUFFIXES) and (
                path == self._caller or _readable(path, self.root)
            )
            self._files[path] = declarations_of(path) if read else None
        return self._files[path]

    def _thing(self, value: Value) -> JsThing | None:
        file = self._file(value[1])
        return file.things.get(value[2]) if file is not None else None

    def _module(self, module: str, path: str) -> _Values:
        from cgh.analysis.call_rules import EXTERNAL, Modules

        key = (os.path.dirname(path), module)
        if key not in self._modules:
            idx = FileIndex(path=path, lang="javascript")
            self._modules[key] = Modules(idx, self.root).lookup(module)
        found = self._modules[key]
        if found == EXTERNAL:
            return (_OTHER,)
        if not found:
            where = os.path.normpath(os.path.join(os.path.dirname(path), module))
            stem, ext = os.path.splitext(os.path.basename(where))
            self._read.add(f"?{stem if ext in _SUFFIXES else stem + ext}")
            return (_UNKNOWN,)
        return (("M", found),)

    # -- ways -------------------------------------------------------------------

    def _follow(self, way: Way, path: str, depth: int) -> _Values:
        kind = way[0]
        if kind == "x":
            return (_OTHER,)
        if kind == "T":
            return (("T", path, way[1]),)
        if kind == "M":
            return (("M", path),)
        if kind == "?":
            return (_UNKNOWN,)
        return self._once((way, path), lambda: self._values(way, path, depth + 1))

    def _once(self, key: tuple, find: Callable[[], _Values]) -> _Values:
        """What ``find`` gives, kept for the next time. () for a question asked
        while looking for its own answer."""
        self._steps += 1
        if len(self._doing) > _MAX_DEPTH or self._steps > _MAX_STEPS:
            return (_UNKNOWN,)
        if key in self._found:
            found, read = self._found[key]
            self._read |= read
            return found
        if key in self._doing:
            self._loop = min(self._loop, self._doing[key])
            return ()
        place = self._doing[key] = len(self._doing)
        before, self._read = self._read, set()
        around, self._loop = self._loop, _NO_LOOP
        try:
            found = tuple(dict.fromkeys(find()))
        finally:
            del self._doing[key]
            read = frozenset(self._read)
            self._read |= before
        if len(found) > _MAX_TYPES:
            found = (_UNKNOWN,)
        # Inside a loop that started further out, this is only a part.
        if self._loop >= place and self._steps <= _MAX_STEPS:
            self._found[key] = (found, read)
            self._loop = around
        else:
            self._loop = min(self._loop, around)
        return found

    def _all(self, ways, path: str, depth: int) -> _Values:
        return tuple(v for way in ways for v in self._follow(way, path, depth))

    def _values(self, way: Way, path: str, depth: int) -> _Values:
        kind = way[0]
        if kind == "|":
            return self._all(way[1:], path, depth)
        if kind == "v":
            file = self._file(path)
            return self._all(file.values.get(way[1:], ()) if file else (), path, depth)
        if kind == "i":
            found = self._module(way[1], path)
            return self._members(found, way[2], depth) if way[2] else found
        if kind == "l":
            return (("l", self._follow(way[1], path, depth)),)
        inner = self._follow(way[1], path, depth)
        if kind == ".":
            return self._members(inner, way[2], depth)
        if kind == "^":
            return tuple(v for one in inner for v in self._above(one, depth))
        out: list[Value] = []
        for one in inner:
            if kind == "[":
                out += one[1] if one[0] == "l" else (_keep(one),)
                continue
            for value in self._value(one, depth):
                if value[0] != "T":
                    out.append(_keep(value))
                elif kind == "N":
                    out.append(("N", *value[1:]))
                else:
                    thing = self._thing(value)
                    if thing is None or not thing.returned:
                        out.append(_UNKNOWN)
                    else:
                        out += self._all(thing.returned, value[1], depth)
        return tuple(out)

    def _value(self, one: Value, depth: int) -> _Values:
        """What a module exports as itself, when the value is a module."""
        if one[0] != "M" or depth > _MAX_DEPTH:
            return (one,)
        file = self._file(one[1])
        if file is None:
            return (_UNKNOWN,)
        ways = file.module or file.exports.get("default")
        if not ways:
            return (one,)
        found = self._all(ways, one[1], depth + 1)
        return tuple(v for f in found for v in self._value(f, depth + 1))

    # -- members ----------------------------------------------------------------

    def _members(self, owners: _Values, name: str, depth: int) -> _Values:
        out: list[Value] = []
        for one in owners:
            out += self._member(one, name, depth + 1) or (_UNKNOWN,)
        return tuple(dict.fromkeys(out))

    def _member(self, one: Value, name: str, depth: int) -> _Values:
        """What ``name`` is on a value, () when it has none."""
        kind = one[0]
        if depth > _MAX_DEPTH:
            return (_UNKNOWN,)
        if kind == "l" and name[0] == "[":
            return one[1]
        if kind in ("x", "l"):
            return (_OTHER,)
        if kind == "?":
            return (_UNKNOWN,)
        if kind == "M":
            return self._exported(one[1], name, depth)
        return self._once((one, name), lambda: self._own_member(one, name, depth))

    def _own_member(self, one: Value, name: str, depth: int) -> _Values:
        thing = self._thing(one)
        if thing is None:
            return (_UNKNOWN,)
        table = thing.members if one[0] == "T" else thing.proto
        ways = table.get(name)
        if ways:
            return self._all(ways, one[1], depth)
        return self._from(self._above(one, depth), name, depth)

    def _from(self, above: _Values, name: str, depth: int) -> _Values:
        """A member looked up in several places: the first that has it."""
        unsure = False
        other = False
        for one in above:
            found = self._member(one, name, depth + 1)
            sure = tuple(v for v in found if v not in (_UNKNOWN, _OTHER))
            if sure:
                return sure
            unsure = unsure or _UNKNOWN in found
            other = other or _OTHER in found
        return (_UNKNOWN,) if unsure else (_OTHER,) if other else ()

    def _above(self, one: Value, depth: int) -> _Values:
        """Where a value finds the members it does not have itself."""
        if one[0] not in ("T", "N"):
            return (one,)
        thing = self._thing(one)
        if thing is None or depth > _MAX_DEPTH:
            return (_UNKNOWN,)
        bases = [
            v
            for base in self._all(thing.bases, one[1], depth + 1)
            for v in self._value(base, depth + 1)
        ]
        if one[0] == "T":
            return tuple(bases)
        mixed = self._all(thing.mixed, one[1], depth + 1)
        made = (("N", *b[1:]) if b[0] == "T" else b for b in bases)
        return (*mixed, *made)

    def _exported(self, path: str, name: str, depth: int) -> _Values:
        file = self._file(path)
        if file is None:
            return (_UNKNOWN,)
        ways = file.exports.get(name)
        if ways:
            return self._all(ways, path, depth)
        if name == "default" and file.module:
            return self._all(file.module, path, depth)
        above = [v for w in file.module for v in self._follow(w, path, depth)]
        for module in file.stars:
            above += self._module(module, path)
        found = self._from(tuple(above), name, depth)
        if not found and name == "default":
            return (("M", path),)
        return found


def _keep(value: Value) -> Value:
    """What is got out of a value that is no thing of the repo."""
    return _OTHER if value[0] in ("x", "l") else _UNKNOWN
