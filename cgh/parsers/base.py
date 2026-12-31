# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-04-12
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Base class for all cgh parsers.
#              Subclass this + use @register_parser to add a new language.

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------------------
# Shared data classes, all parsers produce these
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class CallRef:
    """One call a function makes, with the shape the call resolver needs.

    ``receiver`` is "" for a bare call ``f()``, "self" for a call on the
    instance or class (self, cls, this), "super" for a call on the parent
    class, the dotted receiver text for ``a.b.f()`` ("a.b"), "C()" for a
    call on what a plain call returns (``C(x).f()``, ``new C().f()``), or
    "?" for any other receiver (a subscript, a literal, a chained call).
    ``module`` and ``symbol`` describe the import binding the bare name, or
    the receiver's first segment: ``from m import s`` gives ("m", "s") and
    ``import m`` gives ("m", ""); both stay "" when nothing imports it.
    A call to a function written inside the calling one, or beside it in the
    function around both, has "=" and the id of that function as receiver.
    ``way`` leads to the type of the receiver in a Python file, see
    parsers/python_types.py; ("f", way) leads to the function itself.
    ``name`` is the callee's defined name: an aliased import
    (``from m import s as t; t()``) records "s".
    """

    name: str
    receiver: str = ""
    module: str = ""
    symbol: str = ""
    way: tuple = ()


# The name of the function that stands for the calls a file makes while it is
# loaded, outside of any function.
MODULE_NAME = "<module>"


@dataclass(slots=True)
class SymbolDef:
    """A function, method, or callable."""

    id: str  # "<file_path>::<qualified_name>"
    name: str
    file_path: str
    start_line: int
    end_line: int
    docstring: str = ""
    class_name: str | None = None  # set when it's a method
    # Set when it is written inside a method and shares its ``this``.
    this_class: str = ""
    calls: list[str] = field(default_factory=list)
    kind: str = "function"  # "function", "method", "arrow", "handler", etc.
    # Filled by the parsers that know call shapes and imports (Python and
    # TS/JS). Empty for the others, whose calls are linked by name alone.
    call_refs: list[CallRef] = field(default_factory=list)


# An import binding: local name -> (module, symbol), symbol "" for a module.
Bindings = dict[str, tuple[str, str]]


def bind_calls(
    raw: list[tuple[str, str]], bindings: Bindings, ways: list[tuple] | None = None
) -> list[CallRef]:
    """Attach import bindings to raw (name, receiver) calls, deduplicated.

    A bare call takes the binding of its own name (and the imported name when
    it was aliased); an attribute call takes the binding of its receiver's
    first segment. ``self``, ``super`` and ``?`` receivers are never bound.
    Star imports sit in ``bindings`` under "*<module>" as (module, "*"); a
    bare call nothing else binds gets them all, as ("m1|m2", "*"). ``ways``
    holds the way of each call.
    """
    stars = "|".join(sorted(m for k, (m, s) in bindings.items() if s == "*"))
    out: dict[tuple, CallRef] = {}
    for (name, receiver), way in zip(raw, ways or [()] * len(raw), strict=True):
        module = symbol = ""
        if not receiver:
            bound = bindings.get(name)
            if bound is not None:
                module, symbol = bound
                if symbol and symbol != "default":
                    name = symbol.rsplit(".", 1)[-1]
            elif stars:
                module, symbol = stars, "*"
        elif receiver not in ("self", "super", "?") and receiver[0] != "=":
            bound = bindings.get(receiver.split(".", 1)[0].removesuffix("()"))
            if bound is not None:
                module, symbol = bound
        ref = CallRef(name, receiver, module, symbol, way)
        out.setdefault((name, receiver, module, symbol, way), ref)
    return list(out.values())


def typed_receivers(
    raw: list[tuple[str, str]], types: dict[str, str], instance: str
) -> list[tuple[str, str]]:
    """Rewrite a call on a typed instance attribute (``self.x.f()``,
    ``this.x.f()``, ``instance`` naming the receiver) as a call on its
    class, ``types`` mapping the attribute to the class name: ``T()`` for a
    plain name (an instance of T), the dotted name itself for ``m.T``, the
    shapes the call resolver already reads as a call on a class."""
    if not types:
        return raw
    out: list[tuple[str, str]] = []
    for name, receiver in raw:
        head, dot, attr = receiver.partition(".")
        cls = types.get(attr) if head == instance and dot and "." not in attr else None
        if cls:
            receiver = cls if "." in cls else f"{cls}()"
        out.append((name, receiver))
    return out


@dataclass(slots=True)
class ClassDef:
    """A class, struct, interface, trait, type, etc."""

    id: str
    name: str
    file_path: str
    start_line: int
    end_line: int
    docstring: str = ""
    bases: list[str] = field(default_factory=list)
    kind: str = "class"  # "class", "interface", "struct", "trait", "type"


@dataclass(slots=True)
class ImportRef:
    """An import/require/include statement.

    ``kind`` is "" for a plain import, "reexport" for a statement that
    forwards another module's names (``export * from './x'``,
    ``export { a as b } from './x'``) and "dynamic" for a call whose
    specifier is a string literal (``import('./x')``).

    ``package_member`` marks a Python ``from . import name`` split into one
    ``.name`` reference per name. ``name`` may be a sibling module or a name
    defined in the package's ``__init__.py``; the resolver tries the module
    first and falls back to the package, which it must not do for a
    ``from .name import x`` whose module is missing.
    """

    source_module: str
    symbols: list[str] = field(default_factory=list)
    kind: str = ""
    package_member: bool = False


# ImportRef.kind values, stored as the `kind` property of IMPORTS edges.
IMPORT_REEXPORT = "reexport"
IMPORT_DYNAMIC = "dynamic"


@dataclass(slots=True)
class ResourceDef:
    """A generic resource (Terraform resource, Docker service, K8s manifest, etc.)."""

    id: str
    name: str
    type: str
    file_path: str
    start_line: int
    end_line: int = 0
    kind: str = "resource"  # "resource", "variable", "output", "service"
    # Terraform: the in-module address ("google_x.y", "data.t.n", "var.v",
    # "local.l", "module.m", "output.o"), the addresses the block's
    # expressions reference (as written: "module.m.out" keeps the output),
    # a module block's raw `source` and its input argument names, and a
    # one-line summary for text search.
    address: str = ""
    refs: list[str] = field(default_factory=list)
    source: str = ""
    inputs: list[str] = field(default_factory=list)
    docstring: str = ""


@dataclass(slots=True)
class SectionDef:
    """A documentation section (Markdown heading, RST section, etc.)."""

    id: str
    title: str
    level: int
    file_path: str
    start_line: int
    end_line: int
    body_preview: str = ""
    anchor: str = ""
    # "doc" for prose headings, "config" for the keys config files expose
    # through this same model. Without it a docs view is mostly YAML.
    kind: str = "doc"


@dataclass(slots=True)
class CodeRef:
    """A reference to a code symbol found in docs."""

    symbol: str
    line: int
    context: str = "inline"  # "inline", "inline_exact", "fenced", "link"


@dataclass(slots=True)
class LinkRef:
    """An internal link between files."""

    target: str
    label: str = ""
    line: int = 0


@dataclass(slots=True)
class FileIndex:
    """
    The universal output of every parser.
    Each parser populates whichever fields are relevant.
    """

    path: str
    lang: str

    # Code symbols
    functions: list[SymbolDef] = field(default_factory=list)
    classes: list[ClassDef] = field(default_factory=list)
    imports: list[ImportRef] = field(default_factory=list)

    # Infrastructure / config
    resources: list[ResourceDef] = field(default_factory=list)

    # Documentation
    sections: list[SectionDef] = field(default_factory=list)
    code_refs: list[CodeRef] = field(default_factory=list)
    links: list[LinkRef] = field(default_factory=list)

    # Full text a parser extracted for a binary/compound format (pdf, xlsx,
    # docx). Scanners (PII, secrets, summaries) run on THIS when set, not on
    # the raw file bytes: reading a pdf or a zip-based xlsx as text yields
    # binary noise (false-positive card/phone matches) and hides the real
    # cell / page content (missed PII). Empty for source files, whose raw
    # text is already the right thing to scan.
    scan_text: str = ""


# ---------------------------------------------------------------------------
# Base parser
# ---------------------------------------------------------------------------


class BaseParser(ABC):
    """
    Abstract base class for all cgh parsers.

    To add a new language:
      1. Create a new file in cgh/parsers/
      2. Subclass BaseParser
      3. Set class attributes: lang, extensions, extracts
      4. Implement parse()
      5. Decorate with @register_parser(".ext1", ".ext2")

    That's it, cgh auto-discovers and uses it.
    """

    # --- Class attributes (override in subclass) ---
    lang: str = "unknown"
    extensions: list[str] = []
    extracts: list[str] = []  # e.g., ["functions", "classes", "imports"]
    description: str = ""  # one-line human description
    tree_sitter_lang: str | None = None  # if using tree-sitter, the grammar name

    @abstractmethod
    def parse(self, path: Path) -> FileIndex:
        """
        Parse a source file and return a FileIndex.
        Must not raise on malformed input. Return partial results instead.
        """
        ...

    def can_parse(self, path: Path) -> bool:
        """Check if this parser can handle a file (default: check extension)."""
        return path.suffix.lower() in self.extensions

    def __repr__(self) -> str:
        exts = ", ".join(self.extensions)
        return f"<{self.__class__.__name__} lang={self.lang} exts=[{exts}]>"
