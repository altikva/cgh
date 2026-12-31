# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: What a Python file says about the types of its values. A parser
#              reads one file, so it cannot tell what client.get() returns when
#              another file defines the client. It records the way to the type
#              instead: "what the method get of an instance of httpx.Client
#              returns". analysis/py_types.py follows the way through the files
#              it names.
#
#              A way is a list, its first item says what the rest is:
#                n name          a name of the module
#                i module name   an imported name, or a module when name is ""
#                s class         an instance of a class of the file (self)
#                k class         the class itself (cls)
#                u class         super() in a method of the class
#                p name          a parameter of a test: a pytest fixture
#                . way name      an attribute
#                ( way           what a call returns
#                [ way           an item, w[k]
#                * way           what iterating gives
#                # way n         the n-th item of a tuple
#                > way           what "with w as x" gives
#                @ type          a value annotated with a type
#                g type types    a type with parameters, list[T]
#                c way           type(w)
#                l way           a collection, by what it holds
#                d key value     a mapping
#                t ways          a tuple
#                | ways          one of them
#                x               a value of the language or another library
#                0               None
#                ?               unknown

from __future__ import annotations

import os
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import tree_sitter_python as tsp
from tree_sitter import Language, Node, Parser

from cgh.core.utils import normalize_identifier

from .base import Bindings

Way = tuple

UNKNOWN: Way = ("?",)
OTHER: Way = ("x",)
NOTHING: Way = ("0",)

# How many names a way goes through inside one function before it is dropped.
_MAX_HOPS = 10

_parser = Parser(Language(tsp.language()))

_LITERALS = frozenset(
    {
        *("string", "concatenated_string", "integer", "float", "true", "false"),
        *("comparison_operator", "not_operator"),
    }
)
_COMPREHENSIONS = frozenset(
    {
        *("list_comprehension", "set_comprehension", "generator_expression"),
        "dictionary_comprehension",
    }
)
# The nodes Scope._walk looks at: it goes straight through the others.
_BINDING = _COMPREHENSIONS | {
    *("return_statement", "yield", "assignment", "named_expression"),
    *("for_statement", "as_pattern", "import_statement", "import_from_statement"),
    *("case_clause", "global_statement", "if_statement", "elif_clause"),
    *("while_statement", "assert_statement", "function_definition"),
    *("class_definition", "lambda", "block"),
}
# f(x) that gives a collection of what x holds.
_SAME_ITEMS = frozenset({"iter", "list", "sorted", "reversed", "tuple", "set"})
_CONTEXT = frozenset({"contextmanager", "asynccontextmanager"})
_PROPERTY = frozenset({"property", "cached_property"})


@dataclass(slots=True)
class PyFunction:
    declared: list[Way] = field(default_factory=list)  # annotated returns
    returned: list[Way] = field(default_factory=list)  # else what it returns
    yielded: list[Way] = field(default_factory=list)
    generator: bool = False
    # "property", "context" (a @contextmanager), "fixture" or "".
    kind: str = ""
    overload: bool = False


@dataclass(slots=True)
class PyClass:
    bases: list[Way] = field(default_factory=list)
    methods: dict[str, PyFunction] = field(default_factory=dict)
    annotated: dict[str, Way] = field(default_factory=dict)
    assigned: dict[str, list[Way]] = field(default_factory=dict)
    classes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class PyFile:
    """The declarations of a file. A nested class is "Outer.Inner"."""

    functions: dict[str, PyFunction] = field(default_factory=dict)
    classes: dict[str, PyClass] = field(default_factory=dict)
    values: dict[str, list[Way]] = field(default_factory=dict)
    imports: Bindings = field(default_factory=dict)


def is_test_file(path: str) -> bool:
    """A file whose functions pytest calls with fixtures."""
    name = os.path.basename(path)
    return name == "conftest.py" or name.startswith("test_") or "_test." in name


def text_of(node: Node, src: bytes) -> str:
    return src[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _name(node: Node, src: bytes) -> str:
    return normalize_identifier(text_of(node, src))


def _named(node: Node) -> list[Node]:
    return [c for c in node.named_children if c.type != "comment"]


def branches(node: Node) -> list[Node]:
    """The children that have children: most nodes are names and punctuation,
    where a walk looking for statements and calls has nothing to find."""
    return [c for c in node.children if c.child_count]


Span = tuple[int, int]


@dataclass(slots=True)
class _Binding:
    """A name given a value at ``at``. It is seen inside ``scope``; the lines
    of ``block`` after it run only once it did."""

    scope: Span
    at: int
    block: Span
    value: Node | None = None
    shape: tuple = ()
    way: Way | None = None


def _span(node: Node) -> Span:
    return node.start_byte, node.end_byte


def _inside(at: int, span: Span) -> bool:
    return span[0] <= at < span[1]


class Scope:
    """The names a function binds, its inner functions included, or those a
    module binds outside of its functions."""

    def __init__(
        self,
        fn: Node | None,
        src: bytes,
        owner: str = "",
        tests: bool = False,
        module: Node | None = None,
    ) -> None:
        self.src = src
        self.owner = owner
        self.tests = tests
        self.names: dict[str, list[_Binding]] = {}
        self.functions: list[Span] = []
        # The names the module imports, set by the parser.
        self.imported: set[str] = set()
        # What the function returns and yields, and the assignments in it,
        # those of its inner functions included.
        self.results: list[Node] = []
        self.assignments: list[Node] = []
        self._in_class = False
        self._hops = 0
        self._loading = module is not None
        if fn is not None:
            self._function(fn, _span(fn), method=bool(owner))
        elif module is not None:
            self._walk(module, _span(module), _span(module))

    # -- what is bound ------------------------------------------------------

    def _bind(self, target: Node | None, binding: _Binding) -> None:
        if target is None:
            return
        kind = target.type
        if kind == "identifier":
            self.names.setdefault(_name(target, self.src), []).append(binding)
        elif kind in ("pattern_list", "tuple_pattern", "list_pattern", "as_pattern"):
            parts = _named(target)
            starred = any(p.type == "list_splat_pattern" for p in parts)
            for n, part in enumerate(parts):
                shape = (*binding.shape, n)
                one = _Binding(
                    binding.scope, binding.at, binding.block, binding.value, shape
                )
                if starred or binding.value is None:
                    one.value, one.way = None, UNKNOWN
                self._bind(part, one)
        elif kind == "list_splat_pattern":
            for part in _named(target):
                self._bind(
                    part,
                    _Binding(binding.scope, binding.at, binding.block, way=UNKNOWN),
                )
        elif kind in ("as_pattern_target", "parenthesized_expression"):
            for part in _named(target)[:1]:
                self._bind(part, binding)

    def _function(self, fn: Node, scope: Span, method: bool) -> None:
        self.functions.append(scope)
        body = fn.child_by_field_name("body")
        params = fn.child_by_field_name("parameters")
        first = method
        static = method and "staticmethod" in _decorators(fn, self.src)
        for param in _named(params) if params is not None else ():
            way, name = self._parameter(param)
            if name is None:
                continue
            if first and not static:
                on_class = "classmethod" in _decorators(fn, self.src) or _name(
                    name, self.src
                ) in ("cls", "mcs")
                way = ("k" if on_class else "s", self.owner)
            elif way is None:
                way = UNKNOWN
                if self.tests and param.type == "identifier":
                    way = ("p", _name(name, self.src))
            first = False
            self._bind(name, _Binding(scope, scope[0], scope, way=way))
        if body is not None:
            self._walk(body, scope, scope)

    def _parameter(self, param: Node) -> tuple[Way | None, Node | None]:
        kind = param.type
        if kind == "identifier":
            return None, param
        if kind in ("list_splat_pattern", "dictionary_splat_pattern"):
            return UNKNOWN, next(iter(_named(param)), None)
        if kind == "default_parameter":
            return None, param.child_by_field_name("name")
        if kind == "typed_default_parameter":
            typed = param.child_by_field_name("type")
            return ("@", self.type(typed)), param.child_by_field_name("name")
        if kind == "typed_parameter":
            way: Way = ("@", self.type(param.child_by_field_name("type")))
            name = next(iter(_named(param)), None)
            if name is not None and name.type == "list_splat_pattern":
                return ("l", way), next(iter(_named(name)), None)
            if name is not None and name.type == "dictionary_splat_pattern":
                return ("d", OTHER, way), next(iter(_named(name)), None)
            return way, name
        return None, None

    def _walk(self, node: Node, scope: Span, block: Span) -> None:
        kind = node.type
        if kind not in _BINDING:
            for child in branches(node):
                self._walk(child, scope, block)
            return
        at = node.start_byte
        if kind in ("return_statement", "yield"):
            # Not those of an inner function or a lambda.
            if not any(_inside(at, inner) for inner in self.functions[1:]):
                self.results.append(node)
        elif kind == "assignment":
            if not self._in_class:
                self.assignments.append(node)
            left = node.child_by_field_name("left")
            typed = node.child_by_field_name("type")
            right = node.child_by_field_name("right")
            # A name is bound once the value is known: x = f(x).
            bound = _Binding(scope, node.end_byte, block, right)
            if typed is not None:
                bound.value, bound.way = None, ("@", self.type(typed))
            if right is not None or typed is not None:
                self._bind(left, bound)
        elif kind == "named_expression":
            value = node.child_by_field_name("value")
            self._bind(
                node.child_by_field_name("name"),
                _Binding(scope, node.end_byte, block, value),
            )
        elif kind == "for_statement":
            right = node.child_by_field_name("right")
            inner = _span(node)
            self._bind(
                node.child_by_field_name("left"),
                _Binding(scope, at, inner, right, ("*",)),
            )
            for child in branches(node):
                # An "else" runs outside of the loop.
                self._walk(child, scope, inner if child.type == "block" else block)
            return
        elif kind in _COMPREHENSIONS:
            own = _span(node)
            for clause in node.children:
                if clause.type == "for_in_clause":
                    self._bind(
                        clause.child_by_field_name("left"),
                        _Binding(
                            own,
                            clause.start_byte - own[1],
                            own,
                            clause.child_by_field_name("right"),
                            ("*",),
                        ),
                    )
        elif kind == "as_pattern" and node.parent is not None:
            value, target = [*_named(node), None, None][:2]
            if node.parent.type == "with_item":
                bound = _Binding(scope, node.end_byte, block, value, (">",))
            elif node.parent.type in ("except_clause", "except_group_clause"):
                caught = ("@", self.type(value))
                bound = _Binding(scope, node.end_byte, block, way=caught)
            else:
                bound = _Binding(scope, node.end_byte, block, way=UNKNOWN)
            self._bind(target, bound)
        elif kind in ("import_statement", "import_from_statement"):
            from .python import _import_bindings

            for name, (module, symbol) in _import_bindings(node, self.src).items():
                bound = _Binding(scope, at, block, way=("i", module, symbol))
                self.names.setdefault(name, []).append(bound)
            return
        elif kind == "case_clause":
            for pattern in node.children:
                if pattern.type != "case_pattern":
                    continue
                for name in _identifiers(pattern, self.src):
                    bound = _Binding(scope, at, _span(node), way=UNKNOWN)
                    self.names.setdefault(name, []).append(bound)
        elif kind == "global_statement":
            for child in _named(node):
                name = _name(child, self.src)
                bound = _Binding(scope, at, scope, way=("n", name))
                self.names.setdefault(name, []).append(bound)
            return
        elif kind in ("if_statement", "elif_clause", "while_statement"):
            test = node.child_by_field_name("condition")
            then = node.child_by_field_name("consequence")
            if then is None:
                then = node.child_by_field_name("body")
            if test is not None and then is not None:
                self._narrow(test, scope, then.start_byte, _span(then))
        elif kind == "assert_statement":
            for test in _named(node)[:1]:
                self._narrow(test, scope, node.end_byte, block)
        elif kind in ("function_definition", "class_definition") and self._loading:
            name = node.child_by_field_name("name")
            if name is not None:
                way = ("n", _name(name, self.src))
                self._bind(name, _Binding(scope, at, block, way=way))
            return
        elif kind == "function_definition":
            self._bind(
                node.child_by_field_name("name"),
                _Binding(scope, at, block, way=UNKNOWN),
            )
            self._function(node, _span(node), method=False)
            return
        elif kind == "class_definition":
            self._bind(
                node.child_by_field_name("name"),
                _Binding(scope, at, block, way=UNKNOWN),
            )
            around, self._in_class = self._in_class, True
            for method in _functions_of(node):
                self._function(method, _span(method), method=False)
            self._in_class = around
            return
        elif kind == "lambda":
            own = _span(node)
            self.functions.append(own)
            params = node.child_by_field_name("parameters")
            for param in _named(params) if params is not None else ():
                way, name = self._parameter(param)
                self._bind(name, _Binding(own, at, own, way=way or UNKNOWN))
        # The body of a "with" always runs; any other block may not.
        if kind == "block" and node.parent and node.parent.type != "with_statement":
            block = _span(node)
        for child in branches(node):
            self._walk(child, scope, block)

    def _narrow(self, test: Node, scope: Span, at: int, block: Span) -> None:
        """isinstance(x, T) says what x is in the lines that follow."""
        if test.type == "parenthesized_expression":
            for inner in _named(test)[:1]:
                self._narrow(inner, scope, at, block)
        elif test.type == "boolean_operator":
            if any(c.type == "and" for c in test.children):
                for side in _named(test):
                    self._narrow(side, scope, at, block)
        elif test.type == "call":
            called = test.child_by_field_name("function")
            args = test.child_by_field_name("arguments")
            if called is None or args is None or called.type != "identifier":
                return
            given = _named(args)
            if text_of(called, self.src) == "isinstance" and len(given) == 2:
                value, cls = given
                kinds = _named(cls) if cls.type == "tuple" else [cls]
                way = _either([("@", self.type(k)) for k in kinds])
                if value.type == "identifier":
                    self._bind(value, _Binding(scope, at, block, way=way))

    # -- what a name or an expression is ------------------------------------

    def name(self, name: str, at: int) -> Way:
        found = [b for b in self.names.get(name, ()) if _inside(at, b.scope)]
        if not found:
            return ("n", name)
        nearest = min(b.scope[1] - b.scope[0] for b in found)
        found = [b for b in found if b.scope[1] - b.scope[0] == nearest]
        if any(b.way == ("n", name) for b in found):
            return ("n", name)  # a "global" name
        inner = any(
            _inside(at, f) and f != found[0].scope and f[0] >= found[0].scope[0]
            for f in self.functions
        )
        if not inner:  # an inner function runs later: any value may be there
            before = sorted(
                (b for b in found if b.at <= at), key=lambda b: b.at, reverse=True
            )
            kept = []
            for binding in before:
                kept.append(binding)
                if _inside(at, binding.block):
                    break
            found = kept or found
        if self._hops >= _MAX_HOPS:
            return UNKNOWN
        self._hops += 1
        try:
            return _either([self._value(b) for b in found])
        finally:
            self._hops -= 1

    def _value(self, binding: _Binding) -> Way:
        if binding.way is not None:
            return binding.way
        if binding.value is None:
            return UNKNOWN
        way = self.way(binding.value)
        for step in binding.shape:
            way = ("#", way, step) if isinstance(step, int) else (step, way)
        return way

    def way(self, node: Node | None) -> Way:
        """The way to the type of an expression."""
        if node is None:
            return UNKNOWN
        kind = node.type
        if kind == "identifier":
            return self.name(_name(node, self.src), node.start_byte)
        if kind == "attribute":
            attr = node.child_by_field_name("attribute")
            owner = self.way(node.child_by_field_name("object"))
            return (".", owner, _name(attr, self.src)) if attr else UNKNOWN
        if kind == "call":
            return self._call(node)
        if kind in _LITERALS:
            return OTHER
        if kind == "none":
            return NOTHING
        if kind == "assignment":
            return self.way(node.child_by_field_name("right"))
        if kind == "named_expression":
            return self.way(node.child_by_field_name("value"))
        if kind in ("await", "parenthesized_expression"):
            inner = _named(node)
            return self.way(inner[0]) if len(inner) == 1 else UNKNOWN
        if kind == "subscript":
            value = self.way(node.child_by_field_name("value"))
            keys = node.children_by_field_name("subscript")
            return value if any(k.type == "slice" for k in keys) else ("[", value)
        if kind == "conditional_expression":
            inner = _named(node)
            if len(inner) == 3:
                return _either([self.way(inner[0]), self.way(inner[2])])
        if kind == "boolean_operator":
            sides = [self.way(c) for c in _named(node)]
            both = any(c.type == "and" for c in node.children)
            return sides[-1] if both else _either(sides)
        if kind in ("list", "set", "tuple", "expression_list"):
            items = [self.way(c) for c in _named(node)[:8]]
            if kind in ("tuple", "expression_list"):
                return ("t", *items)
            return ("l", _either(items) if items else UNKNOWN)
        if kind == "dictionary":
            pairs = [c for c in _named(node)[:8] if c.type == "pair"]
            values = [self.way(p.child_by_field_name("value")) for p in pairs]
            return ("d", OTHER, _either(values) if values else UNKNOWN)
        if kind in _COMPREHENSIONS:
            body = node.child_by_field_name("body")
            if kind == "dictionary_comprehension":
                value = body.child_by_field_name("value") if body else None
                return ("d", OTHER, self.way(value))
            return ("l", self.way(body))
        return UNKNOWN

    def _call(self, node: Node) -> Way:
        called = node.child_by_field_name("function")
        args = node.child_by_field_name("arguments")
        given = _named(args) if args is not None else []
        if called is not None and called.type == "identifier":
            name = _name(called, self.src)
            if name == "super":
                return ("u", self.owner) if self.owner else UNKNOWN
            if name == "cast" and len(given) == 2:
                return ("@", self.type(given[0]))
            if len(given) >= 1 and self.name(name, node.start_byte) == ("n", name):
                if name == "type" and len(given) == 1:
                    return ("c", self.way(given[0]))
                if name == "next":
                    return ("*", self.way(given[0]))
                if name in _SAME_ITEMS:
                    return ("l", ("*", self.way(given[0])))
                if name == "enumerate":
                    return ("l", ("t", OTHER, ("*", self.way(given[0]))))
                if name == "zip":
                    return ("l", ("t", *(("*", self.way(g)) for g in given[:6])))
        return ("(", self.way(called))

    def type(self, node: Node | None) -> Way:
        """The way to the type an annotation names."""
        if node is None:
            return UNKNOWN
        kind = node.type
        if kind == "type" or kind == "parenthesized_expression":
            inner = _named(node)
            return self.type(inner[0]) if len(inner) == 1 else UNKNOWN
        if kind == "identifier":
            name = _name(node, self.src)
            for binding in self.names.get(name, ()):
                if binding.way and binding.way[0] == "i":
                    return binding.way
            return ("n", name)
        if kind == "none":
            return NOTHING
        if kind == "attribute":
            attr = node.child_by_field_name("attribute")
            owner = self.type(node.child_by_field_name("object"))
            return (".", owner, _name(attr, self.src)) if attr else UNKNOWN
        if kind == "string":
            quoted = text_of(node, self.src).lstrip("rRuUbB").strip("\"'").strip()
            return _quoted_type(quoted)
        if kind in ("binary_operator", "union_type"):
            return _either([self.type(c) for c in _named(node)])
        if kind == "generic_type":
            parts = _named(node)
            held = _named(parts[1]) if len(parts) > 1 else []
            return ("g", self.type(parts[0]), *(self.type(h) for h in held[:4]))
        if kind == "subscript":
            keys = node.children_by_field_name("subscript")
            head = self.type(node.child_by_field_name("value"))
            return ("g", head, *(self.type(k) for k in keys[:4]))
        return UNKNOWN


def _quoted_type(text: str) -> Way:
    if not text or "\n" in text or len(text) > 200:
        return UNKNOWN
    src = text.encode()
    module = _parser.parse(src).root_node
    if module.has_error or module.named_child_count != 1:
        return UNKNOWN
    statement = module.named_children[0]
    inner = _named(statement)
    if statement.type != "expression_statement" or len(inner) != 1:
        return UNKNOWN
    return Scope(None, src).type(inner[0])


def _either(ways: list[Way]) -> Way:
    seen: dict[Way, None] = {}
    for way in ways:
        for one in way[1:] if way[0] == "|" else (way,):
            if one != NOTHING:
                seen[one] = None
    if not seen:
        return NOTHING if ways else UNKNOWN
    return next(iter(seen)) if len(seen) == 1 else ("|", *seen)


def _identifiers(node: Node, src: bytes) -> list[str]:
    if node.type == "identifier":
        return [_name(node, src)]
    return [name for child in node.children for name in _identifiers(child, src)]


def _decorators(fn: Node, src: bytes) -> list[str]:
    """The last names of what decorates a function: ``@a.b(c)`` gives "b"."""
    parent = fn.parent
    if parent is None or parent.type != "decorated_definition":
        return []
    out = []
    for child in parent.children:
        if child.type == "decorator":
            text = text_of(child, src)[1:].split("(", 1)[0]
            out.append(text.strip().rsplit(".", 1)[-1])
    return out


def _functions_of(cls: Node) -> Iterator[Node]:
    body = cls.child_by_field_name("body")
    for child in body.children if body is not None else ():
        if child.type == "decorated_definition":
            child = child.child_by_field_name("definition") or child
        if child.type == "function_definition":
            yield child


# ---------------------------------------------------------------------------
# The declarations of a file
# ---------------------------------------------------------------------------


def _function(
    fn: Node, src: bytes, scope: Scope, before: PyFunction | None
) -> PyFunction | None:
    """What a function returns; None for the setter of a property."""
    names = _decorators(fn, src)
    if "setter" in names or "deleter" in names:
        return None
    out = PyFunction(overload="overload" in names)
    if before is not None and before.overload:
        out.declared = before.declared
    if _PROPERTY.intersection(names):
        out.kind = "property"
    elif _CONTEXT.intersection(names):
        out.kind = "context"
    elif "fixture" in names:
        out.kind = "fixture"
    typed = fn.child_by_field_name("return_type")
    if typed is not None:
        way = scope.type(typed)
        if scope.owner and (
            way[-1] == "Self" or text_of(typed, src) == _self_type(fn, src)
        ):
            way = ("r",)
        out.declared = [*out.declared, way]
        return out

    for node in () if out.declared else scope.results:
        value = _named(node)
        if node.type == "yield":
            out.generator = True
        if value:
            ways = out.yielded if node.type == "yield" else out.returned
            ways.append(scope.way(value[0]))
    return out


def _self_type(fn: Node, src: bytes) -> str:
    """The annotation of the first parameter: ``self: T`` gives "T"."""
    params = fn.child_by_field_name("parameters")
    first = next(iter(_named(params)), None) if params is not None else None
    if first is None or first.type != "typed_parameter":
        return ""
    typed = first.child_by_field_name("type")
    text = text_of(typed, src) if typed is not None else ""
    for prefix in ("type[", "Type["):
        text = text.removeprefix(prefix)
    return text.removesuffix("]")


class Declarations:
    """Reads the declarations of a file, and keeps the scope of each function
    so the parser asks it for the receivers of calls."""

    def __init__(self, root: Node, src: bytes, tests: bool = False) -> None:
        self.src = src
        self.tests = tests
        self.file = PyFile()
        self.scopes: dict[int, Scope] = {}
        self._module = Scope(None, src)
        self._block(root, None, "")

    def scope(self, fn: Node, owner: str) -> Scope:
        if fn.id not in self.scopes:
            asks = self.tests and (
                _name(fn.child_by_field_name("name"), self.src).startswith("test")
                or "fixture" in _decorators(fn, self.src)
            )
            self.scopes[fn.id] = Scope(fn, self.src, owner, asks)
        return self.scopes[fn.id]

    def _block(self, node: Node, cls: PyClass | None, owner: str) -> None:
        for child in node.children:
            self._statement(child, cls, owner)

    def _statement(self, node: Node, cls: PyClass | None, owner: str) -> None:
        kind = node.type
        if kind == "decorated_definition":
            inner = node.child_by_field_name("definition")
            if inner is not None:
                self._statement(inner, cls, owner)
        elif kind == "function_definition":
            self._define(node, cls, owner)
        elif kind == "class_definition":
            self._class(node, cls, owner)
        elif kind in ("import_statement", "import_from_statement"):
            from .python import _import_bindings

            if cls is None:
                self.file.imports.update(_import_bindings(node, self.src))
        elif kind == "expression_statement":
            for child in node.children:
                if child.type == "assignment":
                    self._assign(child, cls)
        elif kind in (
            *("if_statement", "elif_clause", "else_clause", "try_statement"),
            *("except_clause", "finally_clause", "with_statement", "block"),
        ):
            self._block(node, cls, owner)

    def _define(self, fn: Node, cls: PyClass | None, owner: str) -> None:
        name_node = fn.child_by_field_name("name")
        if name_node is None:
            return
        name = _name(name_node, self.src)
        table = self.file.functions if cls is None else cls.methods
        scope = self.scope(fn, owner)
        made = _function(fn, self.src, scope, table.get(name))
        if made is not None:
            table[name] = made
        if cls is not None:
            self._attributes(cls, owner, scope)

    def _class(self, node: Node, outer: PyClass | None, owner: str) -> None:
        name_node = node.child_by_field_name("name")
        body = node.child_by_field_name("body")
        if name_node is None:
            return
        name = _name(name_node, self.src)
        full = f"{owner}.{name}" if owner else name
        made = PyClass()
        supers = node.child_by_field_name("superclasses")
        for base in _named(supers) if supers is not None else ():
            if base.type not in ("keyword_argument", "list_splat"):
                while base.type == "subscript":
                    base = base.child_by_field_name("value")
                made.bases.append(self._module.way(base))
        self.file.classes[full] = made
        if outer is not None:
            outer.classes.append(name)
        if body is not None:
            self._block(body, made, full)

    def _assign(self, node: Node, cls: PyClass | None) -> None:
        left = node.child_by_field_name("left")
        typed = node.child_by_field_name("type")
        right = node.child_by_field_name("right")
        if left is None or left.type != "identifier":
            return
        name = _name(left, self.src)
        if cls is None:
            way = self._module.way(right)
            if typed is not None:
                way = ("@", self._module.type(typed))
            self.file.values.setdefault(name, []).append(way)
        elif typed is not None:
            cls.annotated[name] = self._module.type(typed)
        else:
            cls.assigned.setdefault(name, []).append(self._module.way(right))

    def _attributes(self, cls: PyClass, owner: str, scope: Scope) -> None:
        """What a method of a class gives the attributes of self."""
        for node in scope.assignments:
            left = node.child_by_field_name("left")
            typed = node.child_by_field_name("type")
            right = node.child_by_field_name("right")
            targets = [left] if left is not None else []
            if left is not None and left.type in ("pattern_list", "tuple_pattern"):
                targets = _named(left)
            for n, target in enumerate(targets):
                if target.type != "attribute":
                    continue
                attr = target.child_by_field_name("attribute")
                if scope.way(target.child_by_field_name("object")) != ("s", owner):
                    continue
                name = _name(attr, self.src)
                if typed is not None:
                    cls.annotated.setdefault(name, scope.type(typed))
                    continue
                way = scope.way(right)
                if target is not left:
                    way = ("#", way, n)
                ways = cls.assigned.setdefault(name, [])
                if way not in ways:
                    ways.append(way)


def read(src: bytes, tests: bool = False) -> PyFile:
    return Declarations(_parser.parse(src).root_node, src, tests).file


# The files the parser read, by path: (mtime, size, declarations).
_READ: dict[str, tuple[int, int, PyFile]] = {}


@lru_cache(maxsize=8192)
def _parsed(path: str, _mtime_ns: int, _size: int) -> PyFile | None:
    try:
        return read(Path(path).read_bytes(), is_test_file(path))
    except (OSError, RecursionError):
        return None


def remember(path: str, stat: os.stat_result, file: PyFile) -> None:
    """Keep what the parser just read, so that the file is read once."""
    if len(_READ) >= 8192:
        _READ.clear()
    _READ[path] = (stat.st_mtime_ns, stat.st_size, file)


def forget() -> None:
    """Drop the declarations read, which a server would keep in memory."""
    _READ.clear()
    _parsed.cache_clear()


def declarations_of(path: str) -> PyFile | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    known = _READ.get(path)
    if known is not None and known[:2] == (st.st_mtime_ns, st.st_size):
        return known[2]
    return _parsed(path, st.st_mtime_ns, st.st_size)
