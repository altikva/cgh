# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-10-09
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Which functions a by-name call site links to. The parser
#              records each call's shape (bare f(), self.f(), module.f(),
#              obj.f()) and the import binding its name or receiver comes
#              from; site_rows turns that into the stored call_site row and
#              targets_for picks the CALLS targets among the functions that
#              carry the called name. targets_for only reads the site row,
#              the candidate functions and the files the caller imports, so
#              the indexer can recompute it from either end of the edge and
#              the graph stays independent of the order files are indexed in.

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from cgh.parsers.base import CallRef, FileIndex, SymbolDef

if TYPE_CHECKING:
    from cgh.analysis.py_types import PyTypes

# Site kinds stored in call_site.kind. "" is a site without shape (languages
# whose parser records no call shapes): linked by name alone.
BARE = "bare"  # f()
SELF = "self"  # self.f(), cls.f(), this.f(), super().f(); ctx "Class:Base1,Base2"
MOD = "mod"  # m.f() where m is an imported module; hint = its file
CLS = "cls"  # C.f(), C().f() or self.x.f() with x typed C; ctx = "C"
ATTR = "attr"  # obj.f() on a receiver of unknown type
INNER = "inner"  # f() where f is written inside a function; hint = its id
# A Python call on a value another file declares. Never stored: typed_sites
# finds the function; hint = its file, ctx = its class or "".
EXACT = "exact"
# A JS / TS call on a value followed to a function. Never stored; hint = its
# file, ctx = its id after the path.
NAMED = "named"
# A Go call on an interface. Never stored: typed_sites tells it from CLS.
IFACE = "iface"

# call_site.hint for an import that does not resolve to a repo file: a
# third-party or standard library module, so the call has no target here.
EXTERNAL = "!"

# An attribute call on a receiver of unknown type links to every method of
# that name only when there are at most this many in the repo (outside the
# files the caller imports, which always win). Above it the name is too
# common to guess: get, run, commit, register...
MAX_METHOD_FANOUT = 3

# How many levels of base classes a call on a known class climbs to find the
# method it inherits, and how many levels of subclasses a change to a class
# reaches when the calls typed by them are resolved again.
MAX_CLASS_DEPTH = 8

_JS_LANGS = frozenset({"javascript", "typescript", "tsx", "vue"})

# Methods every codebase calls on objects of other libraries: builtin
# containers and strings, files and paths, DB sessions and cursors, HTTP
# clients, loggers, JS arrays, maps and promises. ``session.add(x)`` or
# ``data.get(k)`` says nothing about which class of the repo is meant, so on
# a receiver of unknown type these link only to a method of a file the caller
# imports, never to "the few methods of that name" in the repo.
COMMON_METHODS = frozenset(
    {
        # dict, list, set, tuple
        *("get", "items", "keys", "values", "update", "pop", "popitem"),
        *("setdefault", "copy", "clear", "append", "extend", "insert", "remove"),
        *("index", "count", "sort", "reverse", "add", "discard", "union"),
        *("intersection", "difference", "issubset", "issuperset"),
        # str, bytes
        *("join", "split", "rsplit", "strip", "lstrip", "rstrip", "replace"),
        *("format", "encode", "decode", "startswith", "endswith", "lower"),
        *("upper", "title", "find", "rfind", "splitlines", "partition"),
        # files, paths, io
        *("read", "write", "close", "open", "readline", "readlines", "flush"),
        *("seek", "exists", "mkdir", "unlink", "read_text", "write_text"),
        *("read_bytes", "write_bytes", "iterdir", "glob", "rglob", "resolve"),
        *("relative_to", "with_suffix", "is_file", "is_dir", "stat", "touch"),
        # DB-API, SQLAlchemy sessions and queries
        *("execute", "executemany", "commit", "rollback", "fetchone"),
        *("fetchall", "fetchmany", "cursor", "scalar", "scalars", "scalar_one"),
        *("scalar_one_or_none", "first", "one", "one_or_none", "all"),
        *("refresh", "merge", "delete", "begin", "connect", "query", "filter"),
        *("filter_by", "where", "order_by", "limit", "offset", "group_by"),
        *("returning", "unique", "expunge", "begin_nested"),
        # HTTP clients, futures, threads, queues
        *("post", "put", "patch", "request", "send", "json", "raise_for_status"),
        *("wait", "cancel", "result", "done", "set_result", "put_nowait"),
        *("get_nowait", "start", "stop", "run", "is_alive", "text"),
        # logging
        *("debug", "info", "warning", "warn", "error", "exception", "critical"),
        *("log", "trace", "fatal"),
        # JS arrays, maps, promises, events
        *("push", "shift", "unshift", "slice", "splice", "map", "reduce"),
        *("forEach", "findIndex", "includes", "indexOf", "some", "every"),
        *("concat", "entries", "from", "then", "catch", "finally", "toString", "trim"),
        *("toLowerCase", "toUpperCase", "startsWith", "endsWith", "has", "set"),
        *("emit", "on", "off", "once"),
    }
)

# The same for Go: methods of the standard library's types and interfaces, and
# the ones every package gives its own types.
_GO_COMMON_METHODS = frozenset(
    {
        *(f"{name[:1].upper()}{name[1:]}" for name in COMMON_METHODS),
        *("String", "Error", "Len", "Less", "Swap", "Name", "Path", "Size", "Mode"),
        *("IsDir", "IsZero", "IsValid", "IsNil", "Type", "Kind", "Value", "Bytes"),
        *("WriteString", "WriteByte", "WriteTo", "ReadFrom", "ReadAll", "Header"),
        *("ServeHTTP", "Scan", "Next", "Err", "Done", "Reset", "Lock", "Unlock"),
        *("Printf", "Println", "Print", "Errorf", "Fatal", "Fatalf", "Logf"),
        *("Infof", "Warnf", "Debugf", "Encode", "Decode", "Unwrap", "Equal"),
        *("Now", "Unix", "Before", "After", "Sub", "Parse", "Walk", "Lookup"),
    }
)

_TEST_DIRS = frozenset({"tests", "test", "__tests__", "spec", "e2e", "cypress"})
_TEST_SUFFIXES = (
    "_test.py",
    "_test.go",
    "_spec.rb",
    "_test.rb",
    "Test.java",
    "Tests.java",
    "Test.kt",
    "Tests.cs",
    "Test.cs",
)
_JS_EXTS = ("ts", "tsx", "js", "jsx", "mjs", "cjs", "mts", "cts")

# What mocha, jest and vitest put in scope of a test file. Nothing imports them,
# so without this a repo function named "test" gets a call from every test.
_JS_TEST_GLOBALS = frozenset(
    {
        *("describe", "context", "suite", "it", "test", "specify", "expect"),
        *("before", "after", "beforeEach", "afterEach", "beforeAll", "afterAll"),
        *("setup", "teardown", "xit", "xdescribe", "fit", "fdescribe"),
    }
)

# Functions of one family may call each other; a Python call never lands on a
# TypeScript function of the same name.
_FAMILY = {
    ".py": "py",
    ".pyw": "py",
    ".pyi": "py",
    **{f".{e}": "js" for e in _JS_EXTS},
    ".vue": "js",
    ".svelte": "js",
}


@lru_cache(maxsize=65536)
def is_test_path(path: str, root: str | None) -> bool:
    """True for a test file or a file under a test directory (relative to
    ``root``, so a repo checked out under a directory named tests/ is not
    all test code)."""
    rel = path
    if root:
        prefix = str(root).rstrip("/") + "/"
        if path.startswith(prefix):
            rel = path[len(prefix) :]
    parts = rel.replace("\\", "/").split("/")
    if any(p in _TEST_DIRS for p in parts[:-1]):
        return True
    base = parts[-1]
    if base == "conftest.py" or (base.startswith("test_") and base.endswith(".py")):
        return True
    if base.endswith(_TEST_SUFFIXES):
        return True
    stem, _, ext = base.rpartition(".")
    return ext in _JS_EXTS and (stem.endswith(".test") or stem.endswith(".spec"))


@lru_cache(maxsize=65536)
def family(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    return _FAMILY.get(ext, ext)


@lru_cache(maxsize=65536)
def real(path: str) -> str:
    """Canonical path, so a hint from the import resolver (which resolves
    symlinks) compares equal to a Function's file_path."""
    return os.path.realpath(path)


# ---------------------------------------------------------------------------
# Site rows, from a parsed file
# ---------------------------------------------------------------------------


def _in_package(path: str, module: str) -> bool:
    """Whether a file of a package imports the standard library: `import json`
    in flask/json/provider.py is never flask/json, which a script would get."""
    return module.split(".", 1)[0] in sys.stdlib_module_names and os.path.isfile(
        os.path.join(os.path.dirname(path), "__init__.py")
    )


class Modules:
    """Resolve the modules one file imports to repo files, memoised.

    lookup returns the repo path, EXTERNAL for a module that is not in the
    repo, or "" when unsure (an unresolved relative import, or a name that
    exists in the repo but did not resolve).
    """

    def __init__(self, idx: FileIndex, root: Path | None) -> None:
        self.idx = idx
        self.root = root
        self.cache: dict[str, str] = {}

    def lookup(self, module: str) -> str:
        if module in self.cache:
            return self.cache[module]
        out = self._lookup(module)
        self.cache[module] = out
        return out

    def _lookup(self, module: str) -> str:
        if not module or self.root is None:
            return ""
        if self.idx.lang == "python" and _in_package(self.idx.path, module):
            return EXTERNAL
        from cgh.imports.resolver import resolve_import

        try:
            target = resolve_import(
                self.idx.lang, module, Path(self.idx.path), self.root
            )
        except Exception:
            return ""
        if target is not None:
            return real(str(target))
        return EXTERNAL if self._external(module) else ""

    def _external(self, module: str) -> bool:
        if self.idx.lang == "python":
            if module.startswith("."):
                return False
            from cgh.imports.resolver import python_package_exists

            top = module.split(".", 1)[0]
            return not python_package_exists(top, Path(self.idx.path), self.root)
        if self.idx.lang == "go":
            from cgh.imports.resolver import go_modules

            # A dotted first part is a host name: outside the standard library.
            return "." not in module.split("/", 1)[0] or bool(
                go_modules(Path(self.idx.path).resolve().parent, self.root.resolve())
            )
        # JS/TS: a bare package specifier. Relative paths and the common
        # project aliases stay unsure when they do not resolve.
        return not module.startswith((".", "/", "~", "@/", "#"))


@lru_cache(maxsize=4096)
def _auto_imports_dir(folder: Path, root: Path) -> bool:
    if any(
        (folder / name).is_file()
        for name in (
            "nuxt.config.ts",
            "nuxt.config.js",
            "nuxt.config.mjs",
            "auto-imports.d.ts",
        )
    ):
        return True
    return (
        folder != root
        and root in folder.parents
        and _auto_imports_dir(folder.parent, root)
    )


def _auto_imports(path: str, root: Path | None) -> bool:
    """Whether the project of this file imports names by itself: Nuxt (its
    composables and utils), or unplugin-auto-import. An unbound name there may
    well be a function of another file."""
    return root is not None and _auto_imports_dir(Path(path).parent, Path(root))


def _pyjoin(module: str, name: str) -> str:
    return f"{module}{name}" if module.endswith(".") else f"{module}.{name}"


def _go_shape(ref: CallRef, path: str, modules: Modules) -> tuple[str, str, str]:
    """(kind, hint, ctx) of a Go call. A name is looked up in one package, so
    the hint is a directory: the caller's own, or the imported one."""
    where = os.path.dirname(real(path)) + os.sep
    if ref.receiver.startswith("?"):
        # The way to the type of the receiver, see go_types.
        return ATTR, where, ref.receiver[1:] and ref.receiver
    if ref.module:
        where = modules.lookup(ref.module)
        if where not in ("", EXTERNAL):
            where = os.path.dirname(where) + os.sep
    if not ref.receiver:
        return BARE, where, ""
    if where == EXTERNAL or not ref.receiver.endswith("()"):
        return MOD, where, ""
    return CLS, where, ref.receiver[:-2]


def _shape(
    ref: CallRef,
    fn: SymbolDef,
    bases: dict[str, list[str]],
    modules: Modules,
    lang: str,
) -> tuple[str, str, str]:
    """(kind, hint, ctx) of one call, see the kind constants."""
    if lang == "go":
        return _go_shape(ref, fn.file_path, modules)
    if not ref.receiver:
        if ref.symbol == "*":
            # Only star imports can bind it: their repo files, if any.
            paths = {modules.lookup(m) for m in ref.module.split("|")}
            if "" in paths:
                return BARE, "", ""
            return BARE, "|".join(sorted(paths - {EXTERNAL})) or EXTERNAL, ""
        if ref.module:
            return BARE, modules.lookup(ref.module), ""
        if lang == "python" and not ref.module:
            # Not defined here and not imported: a parameter, a local, a
            # nested function or a builtin, never a function of another file.
            return BARE, EXTERNAL, ""
        if ref.name in _JS_TEST_GLOBALS and is_test_path(
            fn.file_path, str(modules.root) if modules.root else None
        ):
            return BARE, EXTERNAL, ""
        if modules.idx.imports and not _auto_imports(fn.file_path, modules.root):
            # Same in a JS / TS module. A file that imports nothing may be a
            # classic script, which does see the globals of the others.
            return BARE, EXTERNAL, ""
        return BARE, "", ""
    if ref.receiver.startswith("="):
        return INNER, ref.receiver[1:], ""
    if ref.receiver in (SELF, "super"):
        own = fn.class_name or fn.this_class
        own_bases = ",".join(bases.get(own, ()))
        return SELF, "", f"{'' if ref.receiver == 'super' else own}:{own_bases}"
    if ref.receiver == "?":
        return ATTR, "", ""
    if ref.receiver.endswith("()"):
        # C(...).f(): a method of C when C is a class. An import of C from
        # another library leaves nothing to link.
        name = ref.receiver[:-2]
        if not ref.module:
            return CLS, "", name
        path = modules.lookup(ref.module)
        if path == EXTERNAL:
            return MOD, EXTERNAL, ""
        cls = ref.symbol if ref.symbol and ref.symbol != "default" else name
        return CLS, path, cls
    if not ref.module:
        return ATTR, "", ""
    rest = ref.receiver.split(".")[1:]
    if lang == "python":
        head = _pyjoin(ref.module, ref.symbol) if ref.symbol else ref.module
        for k in range(len(rest), -1, -1):
            path = modules.lookup(".".join([head, *rest[:k]]))
            if path and path != EXTERNAL:
                return (MOD, path, "") if k == len(rest) else (CLS, path, rest[k])
        if ref.symbol:
            path = modules.lookup(ref.module)
            if path == EXTERNAL:
                return MOD, EXTERNAL, ""
            if path and not rest:
                return CLS, path, ref.symbol
            return ATTR, "", ""
        if modules.lookup(head) == EXTERNAL:
            return MOD, EXTERNAL, ""
        return ATTR, "", ""
    path = modules.lookup(ref.module)
    if path == EXTERNAL:
        return MOD, EXTERNAL, ""
    if not path:
        return ATTR, "", ""
    if not ref.symbol:
        return (MOD, path, "") if not rest else (CLS, path, rest[0])
    if rest:
        return ATTR, "", ""
    cls = ref.receiver if ref.symbol == "default" else ref.symbol
    return CLS, path, cls


def site_rows(
    idx: FileIndex, root: Path | None
) -> tuple[list[tuple[str, str, str, str, str, str]], frozenset[str]]:
    """The by-name call sites of a parsed file, as call_site rows
    (from_id, name, "", kind, hint, ctx), and the repo files the file
    imports, at module level or inside a function body.

    Names matching a language built-in callable are filtered out (see
    parsers/builtins.py) unless an import binds them, so callees like
    isinstance / println / parseInt don't accumulate spurious edges.
    """
    from cgh.analysis.py_types import with_way
    from cgh.parsers.builtins import is_builtin

    lang = idx.lang
    modules = Modules(idx, root)
    bases = {c.name: [b.rsplit(".", 1)[-1] for b in c.bases if b] for c in idx.classes}
    imported: set[str] = set()
    for imp in idx.imports:
        imported.add(modules.lookup(imp.source_module))
        if lang == "python":
            imported.update(
                modules.lookup(_pyjoin(imp.source_module, sym)) for sym in imp.symbols
            )
    rows: list[tuple[str, str, str, str, str, str]] = []
    seen: set[tuple[str, ...]] = set()
    for fn in idx.functions:
        if fn.call_refs:
            for ref in fn.call_refs:
                unbound = not ref.module or ref.symbol == "*"
                if unbound and not ref.way and lang and is_builtin(lang, ref.name):
                    continue
                if ref.module and ref.symbol != "*":
                    imported.add(modules.lookup(ref.module))
                kind, hint, ctx = _shape(ref, fn, bases, modules, lang)
                own = fn.class_name or fn.this_class
                if kind == ATTR and own and lang != "go":
                    # The caller's class and bases, see unknown_receiver.
                    ctx = f"{own}:{','.join(bases.get(own, ()))}"
                if ref.way in (("x",), ("f", ("x",))):
                    # A value of the language: [].push(), JSON.parse().
                    kind, hint, ctx = MOD, EXTERNAL, ""
                elif ref.way and hint != EXTERNAL:
                    ctx = with_way(ctx, ref.way)
                row = (fn.id, ref.name, "", kind, hint, ctx)
                if row not in seen:
                    seen.add(row)
                    rows.append(row)
            continue
        for name in fn.calls:
            row = (fn.id, name, "", "", "", "")
            if row in seen or (lang and is_builtin(lang, name)):
                continue
            seen.add(row)
            rows.append(row)
    imported.discard("")
    imported.discard(EXTERNAL)
    imported.discard(real(idx.path))
    return rows, frozenset(imported)


# ---------------------------------------------------------------------------
# Targets of one site
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Site:
    from_id: str
    file_path: str
    name: str
    kind: str = ""
    hint: str = ""
    ctx: str = ""


@dataclass(frozen=True, slots=True)
class Target:
    """A function a site may call. ``bases`` are the base class names of
    the method's class, as its own file declares them."""

    id: str
    name: str
    file_path: str
    class_name: str = ""
    bases: tuple[str, ...] = ()


def typed_sites(
    sites: list[Site], root: Path | None, types: PyTypes | None = None
) -> list[Site]:
    """``sites`` with the calls on a value that another file declares turned
    into calls on its type. ``types`` keeps what several rounds share."""
    if types is None:
        from cgh.analysis.py_types import PyTypes

        types = PyTypes(root)
    return _followed(_go_typed(sites, root), types)


def _followed(sites: list[Site], types: PyTypes) -> list[Site]:
    """The same for Python, JS and TS: one EXACT or NAMED site for each function
    the call may reach, none when it leaves the repo, the site without its way
    when the type is unknown."""
    from cgh.analysis.py_types import way_of

    out: list[Site] = []
    for site in sites:
        ctx, way = way_of(site.ctx)
        if way is None:
            out.append(site)
            continue
        if family(site.file_path) == "js":
            there = types.js.called(way, site.name, site.file_path)
            if there is None:
                out.append(replace(site, ctx=ctx))
            for path, qual in there or ():
                name = re.split(r"[./]", qual)[-1].partition("~")[0]
                if name != site.name:
                    pairs = types.js.renamed.setdefault(site.file_path, set())
                    pairs.add((name, site.name))
                out.append(
                    replace(site, name=name, kind=NAMED, hint=real(path), ctx=qual)
                )
            continue
        found = types.called(way, site.name, site.file_path)
        if found is None:
            out.append(replace(site, ctx=ctx))
            continue
        for path, cls, name in found:
            if name == site.name:
                cls = cls.rsplit(".", 1)[-1]
                out.append(replace(site, kind=EXACT, hint=real(path), ctx=cls))
    return out


def _go_typed(sites: list[Site], root: Path | None) -> list[Site]:
    """``sites`` with each Go call on a value another file declares turned
    into a call on its type, or left out when that is no type of the repo.
    The calls on an interface become IFACE sites."""
    from cgh.analysis.go_types import GoTypes, is_way

    types = GoTypes(root)
    out: list[Site] = []
    for site in sites:
        if site.kind == ATTR and is_way(site.ctx):
            found = types.receiver(site.ctx, site.file_path)
            if found is not None:
                folder, cls = found
                if not cls:
                    continue
                site = replace(site, kind=CLS, hint=folder, ctx=cls)
        if site.kind == CLS and site.hint.endswith(os.sep):
            folder, cls = types.declaring(site.hint, site.ctx, site.name)
            kind = IFACE if types.is_interface(folder, cls) else CLS
            site = replace(site, kind=kind, hint=folder, ctx=cls)
        out.append(site)
    return out


def in_package(targets: list[Target], folder: str) -> list[Target]:
    """The targets of the files right in ``folder``, a Go package."""
    return [t for t in targets if os.path.dirname(real(t.file_path)) == folder[:-1]]


class _Pool:
    """The functions of one name a given caller may reach (its language
    family, test files only for test callers), indexed for the rules."""

    def __init__(self, targets: list[Target]) -> None:
        self.fns = [t for t in targets if not t.class_name]
        self.methods = [t for t in targets if t.class_name]
        self.by_file: dict[tuple[bool, str], list[Target]] = {}
        self.by_real: dict[tuple[bool, str], list[Target]] = {}
        self.by_class: dict[str, list[Target]] = {}
        for t in targets:
            is_method = bool(t.class_name)
            self.by_file.setdefault((is_method, t.file_path), []).append(t)
            self.by_real.setdefault((is_method, real(t.file_path)), []).append(t)
            if is_method:
                self.by_class.setdefault(t.class_name, []).append(t)
        self._roots: list[Target] | None = None

    def in_file(self, methods: bool, path: str) -> list[Target]:
        return self.by_file.get((methods, path), [])

    def outside_tests(self, root: str | None) -> list[Target]:
        """The functions of the name, those of test files only when there is no
        other: a test may call a helper of another test, but an imported name
        that could be either is the one of the code under test."""
        return [t for t in self.fns if not is_test_path(t.file_path, root)] or self.fns

    def from_hint(self, hint: str) -> list[Target] | None:
        """Functions in the hinted files, else in their packages (a hint on
        an __init__.py or index file), else None."""
        if hint.endswith(os.sep):
            return in_package(self.fns, hint)
        hints = hint.split("|")
        exact = [t for h in hints for t in self.by_real.get((False, h), ())]
        if exact:
            return exact
        dirs = tuple(
            os.path.dirname(h) + os.sep
            for h in hints
            if os.path.basename(h) == "__init__.py"
            or os.path.basename(h).startswith("index.")
        )
        if not dirs:
            return None
        return [t for t in self.fns if real(t.file_path).startswith(dirs)] or None

    def roots(self) -> list[Target]:
        """The methods no other candidate's class overrides from: when
        Child(Base) and Base both define f, Base.f."""
        if self._roots is None:
            classes = set(self.by_class)
            self._roots = [t for t in self.methods if not classes.intersection(t.bases)]
        return self._roots

    def inherited(
        self, cls: str, hierarchy: dict[str, tuple[str, ...]]
    ) -> list[Target]:
        """The methods of the nearest base classes of ``cls`` that define the
        name, climbing ``hierarchy`` ({class name: base names}) level by
        level: ReceiptManager(BaseManager) gives BaseManager.get_by_id."""
        seen = {cls}
        level = sorted(set(hierarchy.get(cls, ())) - seen)
        for _ in range(MAX_CLASS_DEPTH):
            if not level:
                break
            found = [t for b in level for t in self.by_class.get(b, ())]
            if found:
                return found
            seen.update(level)
            level = sorted({p for b in level for p in hierarchy.get(b, ())} - seen)
        return []

    def few_roots(self, name: str) -> list[Target]:
        """The methods left once overriding ones are set aside, when they
        are few and the name is not one every library uses."""
        if name in COMMON_METHODS:
            return []
        roots = self.roots()
        return roots if len(roots) <= MAX_METHOD_FANOUT else []

    def unknown_receiver(self, site: Site, imported: frozenset[str]) -> list[Target]:
        """Methods an ``obj.f()`` on an object of unknown type may call: the
        ones of the caller's file or of a file it imports, else few_roots.
        The object is not the caller's own instance (that is a self call),
        so the caller's own class is left out: ``self.manager.update()``
        in ``Handler.update`` calls the manager, not itself."""
        caller = site.file_path
        qual = site.from_id.rsplit("::", 1)[-1]
        skip = {qual.rsplit(".", 1)[0]} if "." in qual else set()
        if site.kind == ATTR and site.name in COMMON_METHODS:
            # self.session.flush() in a BaseManager subclass: the file
            # imports BaseManager to inherit from it, not to call its flush.
            skip.update(b for b in site.ctx.partition(":")[2].split(",") if b)
        near = [t for t in self.in_file(True, caller) if t.class_name not in skip]
        for path in imported:
            near.extend(
                t
                for t in self.by_real.get((True, path), ())
                if t.class_name not in skip
            )
        if near:
            return list(dict.fromkeys(near))
        return self.few_roots(site.name)


def is_inner(fn_id: str) -> bool:
    """Whether a JS / TS function is written inside another one: its id is
    ``<file>::<outer>/<name>``, and no other file can call it by its name."""
    _, slash, name = fn_id.rsplit("::", 1)[-1].rpartition("/")
    return bool(slash) and name.partition("~")[0].replace("$", "_").isidentifier()


class Candidates:
    """Every function of one name, with the pools of each kind of caller."""

    def __init__(self, targets: list[Target], root: str | None) -> None:
        self.root = root
        self.inner = {t.id: t for t in targets if is_inner(t.id)}
        targets = [t for t in targets if t.id not in self.inner]
        self.info = [
            (t, family(t.file_path), is_test_path(t.file_path, root)) for t in targets
        ]
        self._pools: dict[tuple[str, bool], _Pool] = {}

    def named(self, path: str, qual: str) -> list[Target]:
        """The function of ``path`` whose id ends with ``qual``."""
        inner = self.inner.values() if "/" in qual else ()
        return [
            t
            for t in (*inner, *(t for t, *_ in self.info))
            if t.id.endswith(f"::{qual}") and real(t.file_path) == path
        ][:1]

    def pool(self, fam: str, caller_test: bool) -> _Pool:
        key = (fam, caller_test)
        if key not in self._pools:
            self._pools[key] = _Pool(
                [
                    t
                    for t, f, test in self.info
                    if f == fam and (caller_test or not test)
                ]
            )
        return self._pools[key]


def _go_targets(
    site: Site, pool: _Pool, hierarchy: dict[str, tuple[str, ...]]
) -> list[Target]:
    """The targets of a Go call whose package is known. No other package can
    define them, except the types a struct embeds."""
    if site.kind == ATTR:
        near = in_package(pool.methods, site.hint)
        if not near and site.name in _GO_COMMON_METHODS:
            return []
        found = near or pool.methods
        return found if len(found) <= MAX_METHOD_FANOUT else []
    if site.kind not in (CLS, IFACE):
        return in_package(pool.fns, site.hint)
    found = in_package(pool.by_class.get(site.ctx, []), site.hint) or pool.inherited(
        site.ctx, hierarchy
    )
    # The method of an interface is one of the types that implement it. A
    # struct without the method gets it from a type outside the repo.
    if not found and site.kind == IFACE and site.name not in _GO_COMMON_METHODS:
        return pool.few_roots(site.name)
    return found


def targets_for(
    site: Site,
    candidates: Candidates | list[Target],
    root: str | None,
    imported: frozenset[str] = frozenset(),
    hierarchy: dict[str, tuple[str, ...]] | None = None,
) -> list[Target]:
    """The functions ``site`` calls among ``candidates`` (every function
    named ``site.name``). ``imported`` holds the repo files the caller's file
    imports, ``hierarchy`` the base class names of the classes a CLS site
    names and of their bases (see class_bases). Production code never links
    into test files, and a call never crosses language families."""
    if not isinstance(candidates, Candidates):
        candidates = Candidates(candidates, root)
    caller = site.file_path
    if site.kind == INNER:
        target = candidates.inner.get(site.hint)
        return [target] if target else []
    if site.kind == NAMED:
        return candidates.named(site.hint, site.ctx)
    pool = candidates.pool(family(caller), is_test_path(caller, root))
    if site.kind == EXACT:
        there = pool.by_real.get((bool(site.ctx), site.hint), [])
        return [t for t in there if t.class_name == site.ctx]
    kind = site.kind
    if not kind:
        local = pool.in_file(False, caller) + pool.in_file(True, caller)
        return local or pool.fns + pool.methods
    if site.hint.endswith(os.sep):
        return _go_targets(site, pool, hierarchy or {})
    if kind == BARE:
        if site.hint not in ("", EXTERNAL) and family(caller) == "js":
            # `import { f as g }` next to a function f of this file.
            found = pool.from_hint(site.hint)
            if found:
                return found
        local = pool.in_file(False, caller)
        if local:
            return local
        if site.hint == EXTERNAL:
            return []
        return (pool.from_hint(site.hint) if site.hint else None) or pool.outside_tests(
            root
        )
    if kind == MOD:
        if site.hint == EXTERNAL:
            return []
        found = pool.from_hint(site.hint) if site.hint else None
        if found:
            return found
        found = pool.outside_tests(root)
        if family(caller) == "js" and (
            site.name in COMMON_METHODS or len(found) > MAX_METHOD_FANOUT
        ):
            # `const app = require('./app')(); app.get()`: what the module
            # returns, so a common name is a guess.
            return []
        return found
    if kind == SELF:
        own, _, bases = site.ctx.partition(":")
        if own:
            mine = [t for t in pool.in_file(True, caller) if t.class_name == own]
            if mine:
                return mine
        inherited = [t for b in bases.split(",") if b for t in pool.by_class.get(b, ())]
        if inherited:
            return inherited
        # Defined further up the hierarchy, or not in the repo at all (a
        # base from a library): the receiver's class is known, so the files
        # the caller imports say nothing about it.
        return pool.few_roots(site.name)
    if kind == CLS:
        # The receiver's class is known: its own method, else the one it
        # inherits, before any guess from the files the caller imports.
        found = pool.by_class.get(site.ctx) or pool.inherited(site.ctx, hierarchy or {})
        if (
            not found
            and site.hint
            and site.ctx[:1].islower()
            and family(caller) == "js"
        ):
            # `export const nodeOps = { insert, remove }`: an object, which
            # holds functions of the module it comes from.
            found = pool.from_hint(site.hint)
        return found or pool.unknown_receiver(site, imported)
    return pool.unknown_receiver(site, imported)


def class_bases(conn, classes: set[str]) -> dict[str, tuple[str, ...]]:
    """{class name: base names} for ``classes`` and their bases, up to
    MAX_CLASS_DEPTH levels, from the recorded class bases (a dotted base
    keeps its last segment, as INHERITS matches it)."""
    out: dict[str, set[str]] = {}
    todo = set(classes)
    for _ in range(MAX_CLASS_DEPTH + 1):
        todo -= set(out)
        if not todo:
            break
        for name in todo:
            out[name] = set()
        for name, base in conn.class_bases_named(sorted(todo)):
            if name in out and base:
                out[name].add(base.rsplit(".", 1)[-1])
        todo = {b for name in todo for b in out.get(name, ())}
    return {k: tuple(sorted(v)) for k, v in out.items()}


def subclasses(conn, classes: set[str]) -> set[str]:
    """``classes`` and the classes deriving from them, up to MAX_CLASS_DEPTH
    levels: the classes whose method lookup a change to ``classes`` can
    alter."""
    out = set(classes)
    level = set(classes)
    for _ in range(MAX_CLASS_DEPTH):
        if not level:
            break
        rows = conn.class_children_named(sorted(level))
        level = {c for c, base in rows if c and base.rsplit(".", 1)[-1] in level}
        level -= out
        out |= level
    return out


def needs_imports(kind: str) -> bool:
    """Whether targets_for reads the caller's imported files for ``kind``."""
    return kind in (CLS, ATTR)
