# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Which function a Python call reaches when only another file can
#              tell. The parser records the way to the type of the receiver (see
#              parsers/python_types.py) and PyTypes follows it: imports,
#              re-exports, annotations, what an unannotated function returns,
#              attributes given in __init__, base classes, pytest fixtures.
#              Like go_types, it reads the files on disk and not the graph, so
#              the answer does not depend on which files are indexed yet.

from __future__ import annotations

import hashlib
import json
import os
import sys
from functools import lru_cache
from pathlib import Path

from cgh.analysis.js_types import JsTypes
from cgh.parsers.base import FileIndex
from cgh.parsers.python_types import (
    PyClass,
    PyFile,
    PyFunction,
    Way,
    declarations_of,
)

# How many declarations a way may go through, which also ends a loop.
_MAX_DEPTH = 30
# Bases of a class looked at, all levels together.
_MAX_BASES = 60
_MARK = "?"

# A type is a tuple, its first item says what the rest is:
#   mod path           a module of the repo
#   cls path name      a class, and inst path name one of its values
#   super path name    what super() is in a method of the class
#   fn path class name receiver
#                      a function; receiver is the type it is taken from
#   list types         a collection, by what it holds
#   dict keys values
#   tuple types...     (one tuple of types per item)
#   context types      what a "with" gives
#   lib name           a name of another library or of the language
#   other              a value of either
#   gives types        a function of a collection, by what it returns
#   ?                  unknown
Type = tuple
_OTHER: Type = ("other",)
_UNKNOWN: Type = ("?",)

_COLLECTIONS = frozenset(
    {
        *("list", "List", "set", "Set", "frozenset", "FrozenSet", "Sequence"),
        *("MutableSequence", "Iterable", "Iterator", "Collection", "Generator"),
        *("AsyncIterable", "AsyncIterator", "AsyncGenerator", "deque", "Deque"),
        *("Reversible", "Container", "AbstractSet", "MutableSet", "KeysView"),
        "ValuesView",
    }
)
_MAPPINGS = frozenset(
    {
        *("dict", "Dict", "Mapping", "MutableMapping", "defaultdict", "DefaultDict"),
        *("OrderedDict", "ChainMap", "WeakValueDictionary"),
    }
)
# T[X] that is an X, by the position of X.
_WRAPPERS = {
    **{n: 0 for n in ("Optional", "Annotated", "Final", "ClassVar", "Awaitable")},
    **{n: 0 for n in ("Required", "NotRequired", "ReadOnly", "TypeGuard")},
    "Coroutine": 2,
}
_CONTEXTS = frozenset(
    {
        *("ContextManager", "AsyncContextManager", "AbstractContextManager"),
        "AbstractAsyncContextManager",
    }
)
# Names of another library that say nothing about the value they annotate, or
# about what calling them gives.
_VAGUE = frozenset(
    {
        *("Any", "object", "Callable", "TypeVar", "ParamSpec", "TypeVarTuple"),
        *("NewType", "Protocol", "Generic", "Self", "Type", "type", "partial"),
        *("getattr", "max", "min", "sum", "eval", "vars", "filter", "map"),
        *("reduce", "globals", "locals", "copy", "deepcopy", "import_module"),
        *("wraps", "lru_cache", "cache", "attrgetter", "itemgetter", "field"),
        *("Union", "Literal", "Unpack", "gather", "wait_for", "choice", "run"),
    }
)
# Methods of a collection, and of a mapping, that give one of its items.
_GIVE_ITEM = frozenset({"pop", "popleft", "__getitem__"})
_GIVE_VALUE = frozenset({"get", "pop", "setdefault", "__getitem__"})


def way_of(ctx: str) -> tuple[str, Way | None]:
    """A stored ctx as the call rules know it, and the way behind it."""
    plain, mark, text = ctx.partition(_MARK)
    if not mark or not text.startswith("["):
        return ctx, None
    return plain, _way(text)


def with_way(ctx: str, way: Way) -> str:
    text = json.dumps(way, separators=(",", ":"), ensure_ascii=False)
    return f"{ctx}{_MARK}{text}" if len(text) <= 1000 else ctx


@lru_cache(maxsize=65536)
def _way(text: str) -> Way:
    def tuples(value):
        return tuple(map(tuples, value)) if isinstance(value, list) else value

    return tuples(json.loads(text))


def declarations_digest(path: str) -> str:
    """What a file says about types, as a short text that changes with it."""
    file = declarations_of(path)
    if file is None:
        return ""
    return hashlib.sha256(repr(file).encode()).hexdigest()[:16]


class PyTypes:
    """Follows the ways to types of one repo. What it finds is kept, so use an
    instance for one round of links and drop it."""

    def __init__(self, root: Path | None) -> None:
        self.root = root
        self._modules: dict[tuple[str, str], str] = {}
        self._files: dict[str, PyFile | None] = {}
        self._bases: dict[tuple[str, str], tuple] = {}
        self._found: dict[tuple, tuple[tuple[Type, ...], frozenset[str]]] = {}
        # What the way being followed read, see read_for.
        self._read: set[str] = set()
        # {calling file: what the types of its calls depend on}: the files read,
        # and "?name" for a module that is not there.
        self.read_for: dict[str, set[str]] = {}
        self._doing: set[tuple] = set()
        # The same for the JS and TS files, see js_types.
        self.js = JsTypes(root, self.read_for)

    # -- the question the call rules ask --------------------------------------

    def called(
        self, way: Way, name: str, path: str
    ) -> list[tuple[str, str, str]] | None:
        """The functions a call of ``name`` reaches, as (file, class, name).
        ``way`` leads to its receiver, or to the function itself when it is a
        name or an import. An empty list when it is no function of the repo,
        None when unknown."""
        self._read = set()
        if way[0] == "f":
            types = self._follow(way[1], path, (), 0)
        else:
            types = self._attribute(self._follow(way, path, (), 0), name, 0, raw=True)
        self.read_for.setdefault(path, set()).update(self._read)
        found = [t[1:4] for t in types if t[0] == "fn"]
        if found:
            return list(dict.fromkeys(found))
        return None if not types or _UNKNOWN in types else []

    # -- files ----------------------------------------------------------------

    def _file(self, path: str) -> PyFile | None:
        self._read.add(path)
        if path not in self._files:
            self._files[path] = declarations_of(path)
        return self._files[path]

    def _module(self, module: str, path: str) -> str:
        """The file of an import of ``path``: "" when unsure, "!" when it is
        outside the repo."""
        from cgh.analysis.call_rules import EXTERNAL, Modules

        key = (os.path.dirname(path), module)
        if key not in self._modules:
            idx = FileIndex(path=path, lang="python")
            self._modules[key] = Modules(idx, self.root).lookup(module)
        found = self._modules[key]
        name = module.rsplit(".", 1)[-1]
        if found in ("", EXTERNAL) and name not in sys.stdlib_module_names:
            self._read.add(f"?{name}")
        return found

    def _imported(self, module: str, symbol: str, path: str, depth: int):
        from cgh.analysis.call_rules import EXTERNAL

        found = self._module(module, path) if module.strip(".") or symbol else ""
        if not found and module and not module.strip("."):
            # "from . import x" in a package without an __init__.py
            found = ""
        if symbol:
            if found == EXTERNAL:
                return (("lib", symbol),)
            if found:
                types = self._global(symbol, found, depth)
                if types and types != (_UNKNOWN,):
                    return types
            dot = "" if module.endswith(".") else "."
            below = self._module(f"{module}{dot}{symbol}", path)
            if below and below != EXTERNAL:
                return (("mod", below),)
            return (_UNKNOWN,)
        if found == EXTERNAL:
            return (("lib", module.rsplit(".", 1)[-1]),)
        return (("mod", found),) if found else (_UNKNOWN,)

    def _global(self, name: str, path: str, depth: int) -> tuple[Type, ...]:
        """What a name of a module is."""
        file = self._file(path)
        if file is None or depth > _MAX_DEPTH:
            return (_UNKNOWN,)
        if name in file.classes:
            return (("cls", path, name),)
        if name in file.functions:
            return (("fn", path, "", name, ()),)
        if name in file.values:
            types: dict[Type, None] = {}
            for way in file.values[name]:
                types.update(dict.fromkeys(self._follow(way, path, (), depth + 1)))
            if types or name not in file.imports:
                return tuple(types) or (_UNKNOWN,)
        if name in file.imports:
            module, symbol = file.imports[name]
            return self._imported(module, symbol, path, depth + 1)
        for module, symbol in file.imports.values():
            if symbol == "*":
                types_ = self._imported(module, name, path, depth + 1)
                if types_ != (_UNKNOWN,) and types_[0][0] != "lib":
                    return types_
        if os.path.basename(path) == "__init__.py":
            folder = os.path.dirname(path)
            for below in (f"{name}.py", os.path.join(name, "__init__.py")):
                target = os.path.join(folder, below)
                self._read.add(target)
                if os.path.isfile(target):
                    return (("mod", target),)
        return ()

    # -- ways -----------------------------------------------------------------

    def _follow(
        self, way: Way, path: str, me: tuple[Type, ...], depth: int
    ) -> tuple[Type, ...]:
        """The types a way of the file ``path`` leads to. ``me`` is the value a
        method that returns Self was called on."""
        if depth > _MAX_DEPTH:
            return (_UNKNOWN,)
        key = (way, path, me)
        if key in self._found:
            found, read = self._found[key]
            self._read |= read
            return found
        if key in self._doing:
            return (_UNKNOWN,)
        self._doing.add(key)
        before, self._read = self._read, set()
        try:
            found = tuple(dict.fromkeys(self._types(way, path, me, depth)))
        finally:
            self._doing.discard(key)
            read = frozenset(self._read)
            self._read |= before
        if len(found) > 12:
            found = (_UNKNOWN,)
        self._found[key] = (found, read)
        return found

    def _types(self, way: Way, path: str, me: tuple, depth: int) -> tuple[Type, ...]:
        kind = way[0]
        if kind == "0":
            return ()
        if kind == "x":
            return (_OTHER,)
        if kind == "|":
            return tuple(t for w in way[1:] for t in self._follow(w, path, me, depth))
        if kind == "n":
            return self._name(way[1], path, depth)
        if kind == "i":
            return self._imported(way[1], way[2], path, depth + 1)
        if kind == "r":
            return me or (_UNKNOWN,)
        if kind in ("s", "k", "u"):
            if kind == "s" and me and me[0][0] == "inst":
                return me
            what = {"s": "inst", "k": "cls", "u": "super"}[kind]
            return ((what, path, way[1]),)
        if kind == "p":
            return self._fixture(way[1], path, depth)
        if kind == "l":
            return (("list", self._follow(way[1], path, me, depth)),)
        if kind == "d":
            sides = (self._follow(w, path, me, depth) for w in way[1:3])
            return (("dict", *sides),)
        if kind == "t":
            return (("tuple", *(self._follow(w, path, me, depth) for w in way[1:])),)
        if kind == "@":
            return self._annotated(way[1], path, me, depth)
        if kind == "g":
            return self._follow(way[1], path, me, depth)
        if kind == "?":
            return (_UNKNOWN,)
        inner = self._follow(way[1], path, me, depth + 1)
        if kind == ".":
            return self._attribute(inner, way[2], depth + 1)
        out: list[Type] = []
        for one in inner:
            if kind == "(":
                out += self._result(one, depth + 1)
            elif kind == "c":
                out.append(("cls", *one[1:]) if one[0] == "inst" else _UNKNOWN)
            elif kind == "#":
                out += self._item(one, way[2], depth + 1)
            elif kind == ">":
                out += self._entered(one, depth + 1)
            elif kind == "*":
                out += self._iterated(one, depth + 1)
            else:
                out += self._subscript(one, depth + 1)
        return tuple(out)

    def _name(self, name: str, path: str, depth: int) -> tuple[Type, ...]:
        found = self._global(name, path, depth + 1)
        if found:
            return found
        from cgh.parsers.builtins import is_builtin

        return (("lib", name),) if is_builtin("python", name) else (_UNKNOWN,)

    def _annotated(
        self, way: Way, path: str, me: tuple, depth: int
    ) -> tuple[Type, ...]:
        """The values of a type."""
        kind = way[0]
        if kind == "0":
            return ()
        if kind == "|":
            return tuple(
                t for w in way[1:] for t in self._annotated(w, path, me, depth)
            )
        if kind == "r":
            return me or (_UNKNOWN,)
        held = way[2:] if kind == "g" else ()
        out: list[Type] = []

        def of(n: int) -> tuple[Type, ...]:
            if n >= len(held):
                return (_UNKNOWN,)
            return self._follow(("@", held[n]), path, me, depth + 1)

        for one in self._follow(way[1] if held else way, path, me, depth + 1):
            if one[0] == "cls":
                out.append(("inst", *one[1:]))
            elif one[0] == "lib":
                name = one[1]
                if name in _COLLECTIONS:
                    out.append(("list", of(0)))
                elif name in _MAPPINGS:
                    out.append(("dict", of(0), of(1)))
                elif name in ("tuple", "Tuple"):
                    # tuple[T, ...]: "..." is no type, so one item is known
                    if len(held) == 2 and held[1] == ("?",):
                        out.append(("list", of(0)))
                    else:
                        out.append(("tuple", *(of(n) for n in range(len(held)))))
                elif name in ("type", "Type") and held:
                    out += (
                        ("cls", *t[1:]) if t[0] == "inst" else _UNKNOWN for t in of(0)
                    )
                elif name in _WRAPPERS and held:
                    out += of(_WRAPPERS[name])
                elif name == "Union":
                    out += (t for n in range(len(held)) for t in of(n))
                elif name in _CONTEXTS:
                    out.append(("context", of(0)))
                else:
                    out.append(_UNKNOWN if name in _VAGUE else _OTHER)
            elif one[0] == "other":
                out.append(_UNKNOWN)  # the value of a call: NewType, TypeVar...
            else:
                # An alias: Headers = Union[A, B]
                out.append(one if one[0] in ("list", "dict", "tuple") else _UNKNOWN)
        return tuple(out)

    def _result(self, one: Type, depth: int) -> tuple[Type, ...]:
        """What calling a value gives."""
        kind = one[0]
        if kind == "cls":
            return (("inst", *one[1:]),)
        if kind == "lib":
            if one[1] in _MAPPINGS:
                return (("dict", (_UNKNOWN,), (_UNKNOWN,)),)
            if one[1] in _COLLECTIONS:
                return (("list", (_UNKNOWN,)),)
            return (_UNKNOWN if one[1] in _VAGUE else _OTHER,)
        if kind == "other":
            return (_OTHER,)
        if kind == "inst":
            called = self._attribute((one,), "__call__", depth, raw=True)
            return tuple(
                t for c in called if c[0] == "fn" for t in self._result(c, depth + 1)
            ) or (_UNKNOWN,)
        if kind == "gives":
            return one[1]
        if kind != "fn":
            return (_UNKNOWN,)
        _, path, owner, name, me = one
        function = self._function(path, owner, name)
        if function is None:
            return (_UNKNOWN,)
        me = (me,) if me else ()
        if function.declared:
            found = [
                t
                for way in function.declared
                for t in self._follow(("@", way), path, me, depth + 1)
            ]
            if function.kind == "context":
                held = [t for o in found if o[0] == "list" for t in o[1]]
                return (("context", tuple(held) or (_UNKNOWN,)),)
            return tuple(found)
        if function.generator:
            held = [
                t
                for way in function.yielded
                for t in self._follow(way, path, me, depth + 1)
            ]
            what = "context" if function.kind == "context" else "list"
            return ((what, tuple(dict.fromkeys(held))),)
        return tuple(
            t for way in function.returned for t in self._follow(way, path, me, depth)
        )

    def _function(self, path: str, owner: str, name: str) -> PyFunction | None:
        file = self._file(path)
        if file is None:
            return None
        if not owner:
            return file.functions.get(name)
        cls = file.classes.get(owner)
        return cls.methods.get(name) if cls else None

    def _item(self, one: Type, n: int, depth: int) -> tuple[Type, ...]:
        if one[0] == "tuple":
            return one[n + 1] if n + 1 < len(one) else (_UNKNOWN,)
        if one[0] == "list":
            return one[1]
        return (_OTHER,) if one[0] == "other" else (_UNKNOWN,)

    def _entered(self, one: Type, depth: int) -> tuple[Type, ...]:
        if one[0] == "context":
            return one[1]
        if one[0] != "inst":
            return (_OTHER,) if one[0] == "other" else (_UNKNOWN,)
        for name in ("__enter__", "__aenter__"):
            enter = [
                t
                for t in self._attribute((one,), name, depth, raw=True)
                if t[0] == "fn"
            ]
            if enter:
                found = tuple(t for e in enter for t in self._result(e, depth + 1))
                return found or (_UNKNOWN,)
        return (_UNKNOWN,)

    def _iterated(self, one: Type, depth: int) -> tuple[Type, ...]:
        if one[0] in ("list", "dict"):
            return one[1]
        if one[0] == "tuple":
            return tuple(t for item in one[1:] for t in item)
        if one[0] == "inst":
            for name in ("__iter__", "__aiter__"):
                found = self._attribute((one,), name, depth, raw=True)
                results = [
                    r
                    for f in found
                    if f[0] == "fn"
                    for r in self._result(f, depth + 1)
                    if r != one
                ]
                if results:
                    return tuple(
                        t for r in results for t in self._iterated(r, depth + 1)
                    )
            return (_UNKNOWN,)
        return (_OTHER,) if one[0] == "other" else (_UNKNOWN,)

    def _subscript(self, one: Type, depth: int) -> tuple[Type, ...]:
        if one[0] == "list":
            return one[1]
        if one[0] == "dict":
            return one[2]
        if one[0] == "tuple":
            return tuple(t for item in one[1:] for t in item)
        if one[0] in ("cls", "lib"):
            return (one,)  # Box[int]
        if one[0] == "inst":
            found = self._attribute((one,), "__getitem__", depth, raw=True)
            if any(f[0] == "fn" for f in found):
                return tuple(
                    t for f in found if f[0] == "fn" for t in self._result(f, depth + 1)
                )
        return (_OTHER,) if one[0] == "other" else (_UNKNOWN,)

    # -- attributes -------------------------------------------------------------

    def _attribute(
        self, owners: tuple[Type, ...], name: str, depth: int, raw: bool = False
    ) -> tuple[Type, ...]:
        """What ``name`` is on each of ``owners``. With ``raw``, a property is
        the function it is."""
        out: list[Type] = []
        for one in owners:
            kind = one[0]
            if kind in ("inst", "cls", "super"):
                out += self._member(one, name, depth, raw)
            elif kind == "mod":
                out += self._global(name, one[1], depth + 1) or (_UNKNOWN,)
            elif kind == "lib":
                out.append(("lib", name))
            elif kind == "list":
                out.append(("gives", one[1]) if name in _GIVE_ITEM else _OTHER)
            elif kind == "dict":
                gives = {
                    **dict.fromkeys(_GIVE_VALUE, one[2]),
                    "values": (("list", one[2]),),
                    "keys": (("list", one[1]),),
                    "items": (("list", (("tuple", one[1], one[2]),)),),
                    "copy": (one,),
                }
                out.append(("gives", gives[name]) if name in gives else _OTHER)
            else:
                out.append(_OTHER if kind in ("other", "tuple", "gives") else _UNKNOWN)
        return tuple(out)

    def _member(
        self, one: Type, name: str, depth: int, raw: bool
    ) -> tuple[Type, ...] | list[Type]:
        kind, path, cls = one
        if depth > _MAX_DEPTH:
            return (_UNKNOWN,)
        if name == "__class__" and kind == "inst":
            return (("cls", path, cls),)
        lineage, rest = self.lineage(path, cls)
        me = ("inst", path, cls) if kind != "cls" else one
        for where, owner in lineage[1:] if kind == "super" else lineage:
            made = self._class(where, owner)
            if made is None:
                continue
            if name in made.methods:
                function: Type = ("fn", where, owner, name, me)
                if made.methods[name].kind == "property" and not raw and kind != "cls":
                    return self._result(function, depth + 1)
                return (function,)
            if name in made.annotated:
                way = ("@", made.annotated[name])
                return self._follow(way, where, (me,), depth + 1)
            if name in made.assigned:
                found = [
                    t
                    for way in made.assigned[name]
                    for t in self._follow(way, where, (me,), depth + 1)
                ]
                return found or (_UNKNOWN,)
            if name in made.classes:
                return (("cls", where, f"{owner}.{name}"),)
            if "__getattr__" in made.methods:
                return (_UNKNOWN,)
        return (_OTHER,) if rest == "other" else (_UNKNOWN,)

    def _class(self, path: str, name: str) -> PyClass | None:
        file = self._file(path)
        return file.classes.get(name) if file else None

    def lineage(self, path: str, cls: str) -> tuple[list[tuple[str, str]], str]:
        """A class and its bases of the repo, the nearest first, then "other"
        when another library defines one, "?" when one is unknown."""
        key = (path, cls)
        if key in self._bases:
            found, rest, read = self._bases[key]
            self._read |= read
            return found, rest
        self._bases[key] = ([key], "?", frozenset())  # what a loop of bases sees
        before, self._read = self._read, set()
        lines: list[list[tuple[str, str]]] = []
        rest = ""
        made = self._class(path, cls)
        for way in made.bases if made else ():
            for base in self._follow(way, path, (), 1) or (_UNKNOWN,):
                if base[0] == "cls":
                    line, more = self.lineage(base[1], base[2])
                    lines.append(line)
                    rest = max(rest, more)
                elif base[0] in ("lib", "other"):
                    if base[-1] not in ("object", "Protocol", "Generic", "ABC"):
                        rest = max(rest, "other")
                else:
                    rest = max(rest, "?") if rest != "other" else rest
        # A base that two bases share comes after both.
        every = [c for line in lines for c in line]
        last = {c: n for n, c in enumerate(every)}
        found = [key, *(c for n, c in enumerate(every) if last[c] == n and c != key)]
        self._bases[key] = (found[:_MAX_BASES], rest, frozenset(self._read))
        self._read |= before
        return found[:_MAX_BASES], rest

    # -- pytest -----------------------------------------------------------------

    def _fixture(self, name: str, path: str, depth: int) -> tuple[Type, ...]:
        """What the fixture of that name gives a test of ``path``: one of the
        file, or of the nearest conftest.py above it."""
        places = [path]
        folder = os.path.dirname(path)
        top = str(self.root.resolve()) if self.root else folder
        while True:
            places.append(os.path.join(folder, "conftest.py"))
            if folder == top or os.path.dirname(folder) == folder:
                break
            folder = os.path.dirname(folder)
        for place in places:
            file = self._file(place)
            function = file.functions.get(name) if file else None
            if function is None or function.kind != "fixture":
                continue
            given = self._result(("fn", place, "", name, ()), depth + 1)
            if function.generator or (function.declared and _held(given)):
                return tuple(t for g in given if g[0] == "list" for t in g[1])
            return given
        return (_UNKNOWN,)


def _held(given: tuple[Type, ...]) -> bool:
    return bool(given) and all(g[0] == "list" for g in given)
