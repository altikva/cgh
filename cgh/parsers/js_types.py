# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2027-01-01
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2027 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: What the values of a JS or TS file are, read from its syntax tree
#              without types: a function, a class, an object with its members, a
#              "new" instance, and the way to one that another file exports.
#              analysis/js_types.py follows the ways through the files of the
#              repo to the function a call reaches.
#
#              A "thing" is a function, a class or an object literal of the
#              file, known by the place it starts at. A way is a tuple, its
#              first item says what the rest is:
#                T thing         the thing itself
#                N way           an instance: new w(), or w.prototype
#                M               the module, as "exports" or "module.exports"
#                i module name   an imported name; the module when name is ""
#                v name place    a variable of the file, in values
#                . way name      a member
#                ^ way           super, in a method of that instance or class
#                ( way           what a call returns
#                [ way           an item of a collection
#                l way           a collection, by what it holds
#                | ways          one of them
#                x               a value of the language
#                ?               unknown

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from tree_sitter import Node

from cgh.core.utils import normalize_identifier

from .base import Bindings

Way = tuple

UNKNOWN: Way = ("?",)
OTHER: Way = ("x",)
MODULE: Way = ("M",)

FUNCTIONS = frozenset(
    {
        *("function_declaration", "generator_function_declaration", "function"),
        *("function_expression", "generator_function", "arrow_function"),
        "method_definition",
    }
)
CLASSES = frozenset({"class_declaration", "abstract_class_declaration", "class"})
_BLOCKS = frozenset(
    {
        *("statement_block", "switch_body", "for_statement", "for_in_statement"),
        *("catch_clause", "class_static_block"),
    }
)
# (x), await x, x as T, x!: as good as x.
_SAME = frozenset(
    {
        *("parenthesized_expression", "await_expression", "as_expression"),
        *("satisfies_expression", "non_null_expression"),
    }
)
_MEMBERS = frozenset({"member_expression", "subscript_expression"})
_LITERALS = frozenset(
    {
        *("string", "template_string", "number", "true", "false", "regex"),
        *("unary_expression", "update_expression"),
    }
)
# Names of the language and its hosts that no file declares.
_GLOBALS = frozenset(
    {
        *("Array", "Object", "Promise", "Math", "JSON", "Number", "String"),
        *("Boolean", "Symbol", "Map", "Set", "WeakMap", "WeakSet", "Date"),
        *("RegExp", "Error", "TypeError", "RangeError", "Reflect", "Proxy"),
        *("Buffer", "process", "console", "globalThis", "window", "document"),
        *("Atomics", "BigInt", "Intl", "Function", "URL", "URLSearchParams"),
        *("AbortController", "Uint8Array", "ArrayBuffer", "DataView"),
    }
)
# Methods of a function that give it back, or a function that does the same.
_SAME_FUNCTION = frozenset({"bind"})
_FROZEN = frozenset({"freeze", "seal", "preventExtensions"})
_MAX_HOPS = 12


@dataclass(slots=True)
class JsThing:
    """A function, a class or an object literal."""

    kind: str  # "function", "class" or "object"
    # How the graph names a function, after "<file>::"; "" when it does not.
    id: str = ""
    members: dict[str, list[Way]] = field(default_factory=dict)
    # Those of its instances, for a class or a function called with "new".
    proto: dict[str, list[Way]] = field(default_factory=dict)
    # What a class extends, or where an object finds the members it lacks.
    bases: list[Way] = field(default_factory=list)
    # Objects that give their members to the instances: A.prototype = {...}.
    mixed: list[Way] = field(default_factory=list)
    returned: list[Way] = field(default_factory=list)


@dataclass(slots=True)
class JsFile:
    things: dict[int, JsThing] = field(default_factory=dict)
    values: dict[tuple[str, int], list[Way]] = field(default_factory=dict)
    exports: dict[str, list[Way]] = field(default_factory=dict)
    # "module.exports = ..."
    module: list[Way] = field(default_factory=list)
    # "export * from" these modules
    stars: list[str] = field(default_factory=list)
    digest: str = ""


class _Scope:
    __slots__ = ("bound", "names", "parent", "place", "this")

    def __init__(self, parent: _Scope | None, place: int) -> None:
        self.parent = parent
        self.place = place
        self.names: dict[str, _Bound] = {}
        self.this: Callable[[], Way] | None = None

    def find(self, name: str) -> tuple[_Scope, _Bound] | None:
        scope: _Scope | None = self
        while scope is not None:
            if name in scope.names:
                return scope, scope.names[name]
            scope = scope.parent
        return None


@dataclass(slots=True)
class _Bound:
    """A name and what it is given: nodes with the scope they are read in and
    the steps from their value to the name, or ways known at once."""

    nodes: list[tuple[Node, _Scope, tuple]] = field(default_factory=list)
    ways: list[Way] = field(default_factory=list)


@dataclass(slots=True)
class _Found:
    """A thing of the file while it is read."""

    node: Node
    kind: str
    scope: _Scope
    members: dict[str, list[tuple[Node, _Scope]]] = field(default_factory=dict)
    proto: dict[str, list[tuple[Node, _Scope]]] = field(default_factory=dict)
    bases: list[tuple[Node, _Scope] | Way] = field(default_factory=list)
    mixed: list[tuple[Node, _Scope] | Way] = field(default_factory=list)
    returned: list[tuple[Node, _Scope]] = field(default_factory=list)
    getters: set[str] = field(default_factory=set)


def _named(node: Node | None) -> list[Node]:
    return [c for c in node.named_children if c.type != "comment"] if node else []


def _plain(value: Node | None) -> bool:
    """Whether a value says more than the type it is declared with."""
    return value is not None and (value.type in FUNCTIONS or value.type == "object")


def _either(ways: list[Way]) -> Way:
    seen: dict[Way, None] = {}
    for way in ways:
        seen.update(dict.fromkeys(way[1:] if way[0] == "|" else (way,)))
    if not seen:
        return UNKNOWN
    return next(iter(seen)) if len(seen) == 1 else ("|", *seen)


class JsReader:
    """Reads one file. ``bindings`` holds the names it imports."""

    def __init__(self, root: Node, src: bytes, bindings: Bindings) -> None:
        self.src = src
        self.things: dict[int, _Found] = {}
        self.ids: dict[int, str] = {}
        self.exports: dict[str, list[tuple[Node, _Scope] | Way]] = {}
        self.module: list[tuple[Node, _Scope]] = []
        self.stars: list[str] = []
        self.file = JsFile()
        self._assigned: list[tuple[Node, _Scope]] = []
        self._calls: list[tuple[Node, _Scope]] = []
        # The calls outside of any function, which run when the file is loaded.
        self.loading: list[Node] = []
        # The calls of require(), and whether each is inside a function.
        self.requires: list[tuple[Node, bool]] = []
        self._at: dict[int, _Scope] = {}
        self._values: dict[tuple[str, int], _Bound] = {}
        self.top = _Scope(None, -1)
        for name, (module, symbol) in bindings.items():
            if symbol != "*":
                way = ("i", module, symbol)
                self.top.names[name] = _Bound(ways=[way])
        self.imported = frozenset(self.top.names)
        self._walk(root, self.top, self.top, None)
        for node, scope in self._assigned:
            self._assign(node, scope)
        for node, scope in self._calls:
            self._merge(node, scope)

    def text(self, node: Node) -> str:
        return normalize_identifier(
            self.src[node.start_byte : node.end_byte].decode("utf-8", "replace")
        )

    # -- what is bound --------------------------------------------------------

    def _bind(
        self,
        target: Node | None,
        scope: _Scope,
        value: tuple[Node, _Scope] | None,
        steps: tuple = (),
    ) -> None:
        if target is None:
            return
        kind = target.type
        if kind in ("identifier", "shorthand_property_identifier_pattern"):
            if scope is self.top and self.text(target) in self.imported:
                return  # const x = require("m"), already bound
            bound = scope.names.setdefault(self.text(target), _Bound())
            if value is not None:
                bound.nodes.append((*value, steps))
            else:
                bound.ways.append(UNKNOWN)
        elif kind == "object_pattern":
            for part in _named(target):
                if part.type == "pair_pattern":
                    key = part.child_by_field_name("key")
                    step = self._key(key)
                    inner = part.child_by_field_name("value")
                elif part.type == "rest_pattern":
                    step, inner = "", next(iter(_named(part)), None)
                else:
                    inner = part
                    if part.type == "object_assignment_pattern":
                        inner = part.child_by_field_name("left")
                    step = self.text(inner) if inner is not None else ""
                known = value if step else None
                self._bind(inner, scope, known, (*steps, (".", step)))
        elif kind == "array_pattern":
            for part in _named(target):
                self._bind(part, scope, value, (*steps, ("[",)))
        elif kind in ("assignment_pattern", "object_assignment_pattern"):
            self._bind(target.child_by_field_name("left"), scope, value, steps)
        elif kind == "rest_pattern":
            for part in _named(target):
                self._bind(part, scope, None)

    def _key(self, node: Node | None) -> str:
        """The name of a member; "[k]" for the one under a symbol k."""
        if node is None:
            return ""
        text = self.text(node)
        if node.type == "computed_property_name":
            named = _named(node)
            return text if named and named[0].type == "identifier" else ""
        return text.strip("\"'") if node.type == "string" else text

    # -- the walk -------------------------------------------------------------

    def _walk(
        self, node: Node, scope: _Scope, around: _Scope, inside: _Found | None
    ) -> None:
        """``around`` is the scope of the function, ``inside`` the function."""
        kind = node.type
        if kind in FUNCTIONS:
            self._function(node, scope)
            return
        if kind in CLASSES:
            self._class(node, scope, around, inside)
            return
        if kind == "object":
            self._object(node, scope, around, inside)
            return
        if kind == "call_expression":
            self._at[node.id] = scope
            if inside is None:
                self.loading.append(node)
            fn = node.child_by_field_name("function")
            if fn is not None:
                if fn.type == "identifier" and self.text(fn) == "require":
                    self.requires.append((node, inside is not None))
                last = self.src[max(fn.start_byte, fn.end_byte - 14) : fn.end_byte]
                if last.endswith(
                    (b"assign", b"inherits", b"setPrototypeOf")
                ) or last.endswith((b"defineProperty", b"efineProperties")):
                    self._calls.append((node, scope))
        elif kind in _BLOCKS:
            scope = _Scope(scope, node.start_byte)
            if kind == "catch_clause":
                self._bind(node.child_by_field_name("parameter"), scope, None)
            elif kind == "for_in_statement" and node.child_by_field_name("kind"):
                right = node.child_by_field_name("right")
                value = (right, scope) if right is not None else None
                if any(c.type == "in" for c in node.children):
                    value = None
                self._bind(node.child_by_field_name("left"), scope, value, (("[",),))
        elif kind in ("lexical_declaration", "variable_declaration"):
            where = scope if kind == "lexical_declaration" else around
            for item in node.named_children:
                if item.type == "variable_declarator":
                    self._declare(item, where, scope)
        elif kind == "assignment_expression":
            self._assigned.append((node, scope))
        elif kind == "return_statement":
            value = next(iter(_named(node)), None)
            if value is not None and inside is not None:
                inside.returned.append((value, scope))
        elif kind == "export_statement":
            self._export(node, scope)
        elif kind in ("import_statement", "interface_declaration"):
            return
        for child in node.named_children:
            if child.child_count:  # not a name or a literal
                self._walk(child, scope, around, inside)

    def _declare(self, item: Node, where: _Scope, scope: _Scope) -> None:
        target = item.child_by_field_name("name")
        value = item.child_by_field_name("value")
        typed = item.child_by_field_name("type")
        if target is None:
            return
        if typed is not None and target.type == "identifier" and not _plain(value):
            bound = where.names.setdefault(self.text(target), _Bound())
            bound.nodes.append((typed, scope, ()))
        elif value is not None:
            self._bind(target, where, (value, scope))
        elif target.type == "identifier":
            where.names.setdefault(self.text(target), _Bound())

    def _function(self, node: Node, scope: _Scope, this=None) -> None:
        kind = node.type
        found = _Found(node, "function", scope)
        place = node.start_byte
        self.things[place] = found
        name = node.child_by_field_name("name")
        if kind.endswith("_declaration") and name is not None:
            scope.names.setdefault(self.text(name), _Bound()).ways.append(("T", place))
        own = _Scope(scope, place)
        if kind != "arrow_function":
            own.this = this or (lambda: self._owner(node, scope, place))
        if name is not None and not kind.endswith(("_declaration", "_definition")):
            own.names[self.text(name)] = _Bound(ways=[("T", place)])
        for which in ("parameters", "parameter"):
            params = node.child_by_field_name(which)
            if params is None:
                continue
            if params.type == "identifier":
                self._bind(params, own, None)
                continue
            for param in _named(params):
                pattern, typed = param, None
                if param.type in ("required_parameter", "optional_parameter"):
                    pattern = param.child_by_field_name("pattern")
                    typed = param.child_by_field_name("type")
                    default = param.child_by_field_name("value")
                    if default is not None:
                        self._walk(default, own, own, found)
                    if typed is None and default is not None and pattern is not None:
                        typed = default if default.type == "new_expression" else None
                self._bind(pattern, own, (typed, own) if typed is not None else None)
        body = node.child_by_field_name("body")
        if body is None:
            return
        if body.type == "statement_block":
            for child in body.named_children:
                self._walk(child, own, own, found)
        else:
            found.returned.append((body, own))
            self._walk(body, own, own, found)

    def _owner(self, node: Node, scope: _Scope, place: int) -> Way:
        """What "this" is in a function that is no method: the object it is
        assigned to, or what calling it with "new" makes."""
        parent = node.parent
        while parent is not None and parent.type in (
            "assignment_expression",
            "parenthesized_expression",
        ):
            left = parent.child_by_field_name("left")
            if (
                left is not None
                and left.type in _MEMBERS
                and self.text(left) != "module.exports"
            ):
                way = self.way(left.child_by_field_name("object"), scope)
                if way[0] in ("T", "N", "i", ".", "v"):
                    return way
            parent = parent.parent
        return ("N", ("T", place))

    def _class(
        self, node: Node, scope: _Scope, around: _Scope, inside: _Found | None
    ) -> None:
        place = node.start_byte
        found = _Found(node, "class", scope)
        self.things[place] = found
        name = node.child_by_field_name("name")
        own = scope
        if name is not None:
            if node.type == "class":
                own = _Scope(scope, place)
            own.names.setdefault(self.text(name), _Bound()).ways.append(("T", place))
        for heritage in node.children:
            if heritage.type != "class_heritage":
                continue
            for clause in heritage.children:
                if clause.type == "extends_clause":
                    value = clause.child_by_field_name("value")
                    if value is not None:
                        found.bases.append((value, scope))
                        self._walk(value, scope, around, inside)
        body = node.child_by_field_name("body")
        for child in body.named_children if body is not None else ():
            static = any(c.type == "static" for c in child.children)
            this: Way = ("T", place) if static else ("N", ("T", place))
            table = found.members if static else found.proto
            if child.type == "method_definition":
                self._function(child, own, lambda this=this: this)
                key = self._key(child.child_by_field_name("name"))
                if key and key != "constructor":
                    table.setdefault(key, []).append((child, own))
                    if any(c.type == "get" for c in child.children):
                        found.getters.add(key)
            elif child.type == "public_field_definition":
                key = self._key(child.child_by_field_name("name"))
                value = child.child_by_field_name("value")
                typed = child.child_by_field_name("type")
                where = _Scope(own, child.start_byte)
                where.this = lambda this=this: this
                if value is not None:
                    self._walk(value, where, where, None)
                given = typed if typed is not None and not _plain(value) else value
                if key and given is not None:
                    table.setdefault(key, []).append((given, where))
            elif child.type == "class_static_block":
                where = _Scope(own, child.start_byte)
                where.this = lambda: ("T", place)
                self._walk(child, where, where, None)

    def _object(
        self, node: Node, scope: _Scope, around: _Scope, inside: _Found | None
    ) -> None:
        place = node.start_byte
        found = _Found(node, "object", scope)
        self.things[place] = found
        for child in node.named_children:
            if child.type == "method_definition":
                self._function(child, scope, lambda: ("T", place))
                key = self._key(child.child_by_field_name("name"))
                if key:
                    found.members.setdefault(key, []).append((child, scope))
                    if any(c.type == "get" for c in child.children):
                        found.getters.add(key)
            elif child.type == "pair":
                key = self._key(child.child_by_field_name("key"))
                value = child.child_by_field_name("value")
                if value is None:
                    continue
                if value.type in FUNCTIONS and value.type != "arrow_function":
                    self._function(value, scope, lambda: ("T", place))
                else:
                    self._walk(value, scope, around, inside)
                if key:
                    found.members.setdefault(key, []).append((value, scope))
            elif child.type == "shorthand_property_identifier":
                found.members.setdefault(self.text(child), []).append((child, scope))
            elif child.type == "spread_element":
                for value in _named(child):
                    self._walk(value, scope, around, inside)
                    found.bases.append((value, scope))

    def _export(self, node: Node, scope: _Scope) -> None:
        source = node.child_by_field_name("source")
        module = self.text(source).strip("\"'") if source is not None else ""
        clause = next((c for c in node.children if c.type == "export_clause"), None)
        if clause is not None:
            for spec in clause.named_children:
                if spec.type != "export_specifier":
                    continue
                name = spec.child_by_field_name("name")
                alias = spec.child_by_field_name("alias")
                if name is None:
                    continue
                public = self.text(alias if alias is not None else name)
                value = ("i", module, self.text(name)) if module else (name, scope)
                self.exports.setdefault(public, []).append(value)
            return
        if module:
            space = next(
                (c for c in node.children if c.type == "namespace_export"), None
            )
            if space is None:
                self.stars.append(module)
            else:
                name = next(iter(_named(space)), None)
                if name is not None:
                    self.exports[self.text(name)] = [("i", module, "")]
            return
        value = node.child_by_field_name("value")
        made = node.child_by_field_name("declaration")
        if any(c.type == "default" for c in node.children):
            value = value if value is not None else made
            if value is not None:
                self.exports.setdefault("default", []).append((value, scope))
        elif made is not None:
            name = made.child_by_field_name("name")
            if made.type in FUNCTIONS or made.type in CLASSES:
                if name is not None:
                    at = ("T", made.start_byte)
                    self.exports.setdefault(self.text(name), []).append(at)
            else:
                for item in made.named_children:
                    if item.type == "variable_declarator":
                        for leaf in self._leaves(item.child_by_field_name("name")):
                            self.exports.setdefault(self.text(leaf), []).append(
                                (leaf, scope)
                            )

    def _leaves(self, node: Node | None) -> Iterator[Node]:
        if node is None:
            return
        if node.type in ("identifier", "shorthand_property_identifier_pattern"):
            yield node
        elif node.type == "pair_pattern":
            yield from self._leaves(node.child_by_field_name("value"))
        elif node.type.endswith("_pattern"):
            for child in node.named_children:
                yield from self._leaves(child)

    # -- members given after the fact -----------------------------------------

    def _slots(self, node: Node | None, scope: _Scope, hops: int = 0) -> list[Way]:
        """The things of this file an expression is: T, N of a T, or M."""
        if node is None or hops > _MAX_HOPS:
            return []
        kind = node.type
        if kind in _SAME:
            return self._slots(next(iter(_named(node)), None), scope, hops)
        if node.start_byte in self.things and self.things[node.start_byte].node == node:
            return [("T", node.start_byte)]
        if kind == "assignment_expression":
            return self._slots(node.child_by_field_name("right"), scope, hops)
        if kind == "this":
            way = self._this(scope)
            return (
                [way] if way[0] == "T" or (way[0] == "N" and way[1][0] == "T") else []
            )
        if kind in ("identifier", "shorthand_property_identifier"):
            name = self.text(node)
            found = scope.find(name)
            if found is None:
                return [MODULE] if name == "exports" else []
            out = [w for w in found[1].ways if w[0] == "T"]
            for value, where, steps in found[1].nodes:
                if not steps:
                    out += self._slots(value, where, hops + 1)
            return out
        if kind in _MEMBERS:
            if self.text(node) == "module.exports":
                out = [MODULE]
                for value, where in self.module:
                    out += self._slots(value, where, hops + 1)
                return out
            owner = self._slots(node.child_by_field_name("object"), scope, hops + 1)
            name = self._property(node)
            if name == "prototype":
                return [("N", w) for w in owner if w[0] == "T"]
            return [
                slot
                for table in self._tables(owner)
                for value in table.get(name, ())
                if isinstance(value[0], Node)
                for slot in self._slots(value[0], value[1], hops + 1)
            ]
        if kind == "call_expression":
            called = self._called_name(node)
            args = _named(node.child_by_field_name("arguments"))
            if called == "Object.create":
                found = _Found(node, "object", scope)
                if args:
                    found.bases.append((args[0], scope))
                self.things[node.start_byte] = found
                return [("T", node.start_byte)]
            if called in ("Object.assign", "Object.freeze") and args:
                return self._slots(args[0], scope, hops + 1)
        return []

    def _property(self, node: Node) -> str:
        """The name in ``a.name``, ``a["name"]`` or ``a[name]``, see _key."""
        if node.type == "member_expression":
            prop = node.child_by_field_name("property")
            return self.text(prop) if prop is not None else ""
        index = node.child_by_field_name("index")
        if index is None:
            return ""
        if index.type == "identifier":
            return f"[{self.text(index)}]"
        return self._key(index) if index.type == "string" else ""

    def _called_name(self, node: Node) -> str:
        fn = node.child_by_field_name("function")
        if fn is None or fn.end_byte - fn.start_byte > 40:
            return ""
        return self.text(fn)

    def _tables(self, slots: list[Way]) -> list[dict]:
        out: list[dict] = []
        for slot in slots:
            if slot == MODULE:
                out.append(self.exports)
            elif slot[0] == "T":
                out.append(self.things[slot[1]].members)
            else:
                out.append(self.things[slot[1][1]].proto)
        return out

    def _assign(self, node: Node, scope: _Scope) -> None:
        left = node.child_by_field_name("left")
        right = node.child_by_field_name("right")
        while right is not None and right.type == "assignment_expression":
            right = right.child_by_field_name("right")
        if left is None or right is None:
            return
        if left.type == "identifier":
            found = scope.find(self.text(left))
            if found is not None and not any(w[0] == "i" for w in found[1].ways):
                found[1].nodes.append((right, scope, ()))
            return
        if left.type not in _MEMBERS:
            return
        if self.text(left) == "module.exports":
            self.module.append((right, scope))
            return
        name = self._property(left)
        if not name:
            return
        owner = self._slots(left.child_by_field_name("object"), scope)
        if name == "prototype":
            for slot in owner:
                if slot[0] == "T":
                    self.things[slot[1]].mixed.append((right, scope))
                    self._adopt(right, scope, ("N", slot))
            return
        for table in self._tables(owner):
            table.setdefault(name, []).append((right, scope))

    def _adopt(self, node: Node, scope: _Scope, owner: Way) -> None:
        """``this`` in the methods of an object whose members are given to
        another one is that other one."""
        for slot in self._slots(node, scope):
            if slot[0] == "T" and self.things[slot[1]].kind == "object":
                self.things[slot[1]].bases.append(owner)

    def _merge(self, node: Node, scope: _Scope) -> None:
        """Object.assign(a, b), inherits(A, B), Object.setPrototypeOf(a, b) and
        Object.defineProperty(a, "b", { value }) on things of the file."""
        called = self._called_name(node).rsplit(".", 1)[-1]
        args = _named(node.child_by_field_name("arguments"))
        if len(args) < 2:
            return
        target = self._slots(args[0], scope)
        if called == "inherits":
            for slot in target:
                if slot[0] == "T":
                    self.things[slot[1]].bases.append((args[1], scope))
            return
        if called == "defineProperty":
            name = self._key(args[1]) if args[1].type == "string" else ""
            for slot in self._slots(args[2], scope) if len(args) > 2 and name else ():
                for value in self.things[slot[1]].members.get("value", ()):
                    for table in self._tables(target):
                        table.setdefault(name, []).append(value)
            return
        if called not in ("assign", "setPrototypeOf"):
            return
        for slot in target:
            if slot == MODULE:
                for value in args[1:]:
                    for table in self._tables(self._slots(value, scope)):
                        for name, given in table.items():
                            self.exports.setdefault(name, []).extend(given)
                continue
            thing = self.things[slot[1] if slot[0] == "T" else slot[1][1]]
            bases = thing.bases if slot[0] == "T" else thing.mixed
            for value in args[1:]:
                bases.append((value, scope))
                if called == "assign":
                    self._adopt(value, scope, slot)

    # -- ways -----------------------------------------------------------------

    def _this(self, scope: _Scope) -> Way:
        around: _Scope | None = scope
        while around is not None:
            if around.this is not None:
                return around.this()
            around = around.parent
        return MODULE

    def name(self, name: str, scope: _Scope) -> Way:
        found = scope.find(name)
        if found is None:
            if name in ("exports", "module"):
                return MODULE if name == "exports" else UNKNOWN
            return OTHER if name in _GLOBALS else UNKNOWN
        where, bound = found
        if not bound.nodes:
            return _either(bound.ways)
        if not bound.ways and len(bound.nodes) == 1:
            node, _, steps = bound.nodes[0]
            known = self.things.get(node.start_byte)
            if not steps and known is not None and known.node == node:
                return ("T", node.start_byte)
        self._values[name, where.place] = bound
        return ("v", name, where.place)

    def way(self, node: Node | None, scope: _Scope) -> Way:
        if node is None:
            return UNKNOWN
        kind = node.type
        if kind in ("identifier", "shorthand_property_identifier", "type_identifier"):
            return self.name(self.text(node), scope)
        if kind == "shorthand_property_identifier_pattern":
            return self.name(self.text(node), scope)
        if kind in FUNCTIONS or kind in CLASSES or kind == "object":
            known = node.start_byte in self.things
            return ("T", node.start_byte) if known else UNKNOWN
        if kind == "this":
            return self._this(scope)
        if kind == "member_expression":
            return self._member(node, scope)
        if kind == "call_expression":
            return self._call(node, scope)
        if kind == "new_expression":
            made = self.way(node.child_by_field_name("constructor"), scope)
            return made if made in (UNKNOWN, OTHER) else ("N", made)
        if kind in _SAME:
            return self.way(next(iter(_named(node)), None), scope)
        if kind == "assignment_expression":
            return self.way(node.child_by_field_name("right"), scope)
        if kind == "ternary_expression":
            sides = ("consequence", "alternative")
            return _either(
                [self.way(node.child_by_field_name(s), scope) for s in sides]
            )
        if kind == "binary_expression":
            sign = node.child_by_field_name("operator")
            right = self.way(node.child_by_field_name("right"), scope)
            if sign is not None and sign.type in ("||", "??"):
                left = self.way(node.child_by_field_name("left"), scope)
                return _either([left, right])
            return right if sign is not None and sign.type == "&&" else OTHER
        if kind == "array":
            items = [self.way(c, scope) for c in _named(node)[:20]]
            return ("l", _either(items)) if items else ("l", UNKNOWN)
        if kind == "subscript_expression":
            inner = self.way(node.child_by_field_name("object"), scope)
            name = self._property(node)
            if inner in (UNKNOWN, OTHER):
                return inner
            return (".", inner, name) if name else ("[", inner)
        if kind == "super":
            this = self._this(scope)
            return ("^", this) if this[0] in "TN" else UNKNOWN
        if kind in _LITERALS:
            return OTHER
        if kind == "type_annotation" or kind.endswith("_type"):
            return self._type(node, scope)
        return UNKNOWN

    def _type(self, node: Node | None, scope: _Scope) -> Way:
        """A value of a type, when that is a class."""
        if node is None:
            return UNKNOWN
        kind = node.type
        if kind in ("type_annotation", "parenthesized_type", "readonly_type"):
            return self._type(next(iter(_named(node)), None), scope)
        if kind == "type_identifier":
            made = self.name(self.text(node), scope)
            return ("N", made) if made[0] in "Ti" else UNKNOWN
        if kind == "nested_type_identifier":
            return UNKNOWN
        if kind == "array_type":
            return ("l", self._type(next(iter(_named(node)), None), scope))
        if kind == "generic_type":
            name = node.child_by_field_name("name")
            args = _named(node.child_by_field_name("type_arguments"))
            text = self.text(name) if name is not None else ""
            if text in ("Promise", "Readonly", "Partial", "Required") and args:
                return self._type(args[0], scope)
            if text in ("Array", "Set", "ReadonlyArray", "Iterable") and args:
                return ("l", self._type(args[0], scope))
            return self._type(name, scope)
        if kind == "union_type":
            sides = [
                c
                for c in _named(node)
                if c.type != "literal_type" and self.text(c) != "undefined"
            ]
            return _either([self._type(c, scope) for c in sides])
        return UNKNOWN

    def _member(self, node: Node, scope: _Scope) -> Way:
        prop = node.child_by_field_name("property")
        owner = node.child_by_field_name("object")
        if prop is None or owner is None:
            return UNKNOWN
        name = self.text(prop)
        if name == "exports" and self._is_free(owner, "module", scope):
            return MODULE
        inner = self.way(owner, scope)
        if inner in (UNKNOWN, OTHER):
            return inner
        return ("N", inner) if name == "prototype" else (".", inner, name)

    def _is_free(self, node: Node, name: str, scope: _Scope) -> bool:
        """Whether a node is ``name``, and nothing in the file declares it."""
        named = node.type == "identifier" and self.text(node) == name
        return named and scope.find(name) is None

    def _call(self, node: Node, scope: _Scope) -> Way:
        fn = node.child_by_field_name("function")
        args = _named(node.child_by_field_name("arguments"))
        if fn is None:
            return UNKNOWN
        called = self._called_name(node)
        if called == "require" and scope.find("require") is None:
            if len(args) == 1 and args[0].type == "string":
                return ("i", self.text(args[0]).strip("\"'"), "")
            return UNKNOWN
        if called.startswith("Object.") and args:
            what = called[7:]
            if what == "create":
                found = self.things.get(node.start_byte)
                if found is not None and found.node == node:
                    return ("T", node.start_byte)
                return self.way(args[0], scope)
            if what == "assign":
                return _either([self.way(a, scope) for a in args[:6]])
            if what in _FROZEN:
                return self.way(args[0], scope)
        if fn.type == "member_expression":
            prop = fn.child_by_field_name("property")
            if prop is not None and self.text(prop) in _SAME_FUNCTION:
                return self.way(fn.child_by_field_name("object"), scope)
        inner = self.way(fn, scope)
        return inner if inner in (UNKNOWN, OTHER) else ("(", inner)

    def called(self, call: Node) -> Way:
        """The way to the receiver of a call, or ("f", way) to the function of
        one without receiver. () when this file alone says nothing."""
        scope = self._at.get(call.id)
        fn = call.child_by_field_name("function")
        if scope is None or fn is None or fn.type == "super":
            return ()
        if fn.type == "member_expression":
            way = self.way(fn.child_by_field_name("object"), scope)
            return () if way == UNKNOWN else way
        way = self.way(fn, scope)
        # A function of the file is found by its name.
        return () if way == UNKNOWN or way[0] == "T" else ("f", way)

    # -- what is kept ---------------------------------------------------------

    def _ways(self, values) -> list[Way]:
        out = []
        for value in values:
            plain = not isinstance(value[0], Node)
            out.append(value if plain else self.way(value[0], value[1]))
        return list(dict.fromkeys(out))

    def exported(self) -> list[Way]:
        """Read what the file exports. The ways it starts with."""
        file = self.file
        file.stars = self.stars
        file.module = self._ways(self.module)
        file.exports = {k: self._ways(v) for k, v in self.exports.items()}
        return [*file.module, *(w for ways in file.exports.values() for w in ways)]

    def inner(self) -> set[int]:
        """The functions that what was kept so far leads to."""
        return {p for p, t in self.file.things.items() if t.kind == "function"}

    def named(self, ids: dict[int, str]) -> None:
        """Take the names the graph gives the functions, and sum up what the
        file exports: nothing else of it matters to the other files."""
        self.ids = ids
        for place, thing in self.file.things.items():
            thing.id = ids.get(place, "")
        self.file.digest = _digest(self.file)

    def keep(self, ways: list[Way]) -> None:
        """Add to the file what the ways lead to inside it."""
        todo = [way for way in ways if way]
        while todo:
            way = todo.pop()
            kind = way[0]
            if kind == "T":
                if way[1] not in self.file.things:
                    todo += self._keep_thing(way[1])
            elif kind == "v":
                if way[1:] not in self.file.values:
                    todo += self._keep_value(way)
            else:
                todo += [w for w in way[1:] if isinstance(w, tuple)]

    def _keep_thing(self, place: int) -> list[Way]:
        found = self.things[place]
        made = JsThing(found.kind, self.ids.get(place, ""))
        self.file.things[place] = made
        for table, source in (
            (made.members, found.members),
            (made.proto, found.proto),
        ):
            for name, values in source.items():
                ways = self._ways(values)
                if name in found.getters:
                    ways = [("(", w) for w in ways]
                table[name] = ways
        made.bases = self._ways(found.bases)
        made.returned = self._ways(found.returned)
        own = found.node.child_by_field_name("return_type")
        if found.kind == "function" and own is not None:
            declared = self._type(own, found.scope)
            if UNKNOWN not in (declared, *declared[1:]):
                made.returned = [declared]
        made.mixed = self._ways(found.mixed)
        every = [*made.members.values(), *made.proto.values()]
        return [
            *made.bases,
            *made.mixed,
            *made.returned,
            *(w for ways in every for w in ways),
        ]

    def _keep_value(self, way: Way) -> list[Way]:
        _, name, place = way
        self.file.values[name, place] = []
        bound = self._values[name, place]
        out = list(bound.ways)
        for node, where, steps in bound.nodes:
            one = self.way(node, where)
            for step in steps:
                if one not in (UNKNOWN, OTHER):
                    one = ("[", one) if step == ("[",) else (".", one, step[1])
            out.append(one)
        out = list(dict.fromkeys(out))
        self.file.values[name, place] = out
        return out


def _digest(file: JsFile) -> str:
    """The same text for the same exports, wherever they are in the file."""
    order: dict[Way, int] = {}
    todo: list[Way] = []

    def plain(way):
        if not isinstance(way, tuple):
            return way
        if way and way[0] in ("T", "v"):
            if way not in order:
                order[way] = len(order)
                todo.append(way)
            return way[0], order[way]
        return tuple(plain(w) for w in way)

    def table(members: dict[str, list[Way]]):
        return [(k, [plain(w) for w in v]) for k, v in sorted(members.items())]

    seen: list = [table(file.exports), [plain(w) for w in file.module], file.stars]
    while todo:
        way = todo.pop()
        if way[0] == "v":
            seen.append([plain(w) for w in file.values.get(way[1:], ())])
            continue
        thing = file.things[way[1]]
        seen.append((thing.kind, thing.id, table(thing.members), table(thing.proto)))
        for ways in (thing.bases, thing.mixed, thing.returned):
            seen.append([plain(w) for w in ways])
    return hashlib.sha256(repr(seen).encode()).hexdigest()[:16]


# The files the parser read, by path: (mtime, size, declarations).
_READ: dict[str, tuple[int, int, JsFile]] = {}


def remember(path: str, file: JsFile) -> None:
    """Keep what the parser just read, so that the file is read once."""
    try:
        st = os.stat(path)
    except OSError:
        return
    if len(_READ) >= 8192:
        _READ.clear()
    _READ[path] = (st.st_mtime_ns, st.st_size, file)


def forget(keep: int = 0) -> None:
    """Drop the declarations read, which a server would keep in memory, but for
    the last ``keep``."""
    for path in list(_READ)[: max(0, len(_READ) - keep)]:
        _READ.pop(path, None)


def declarations_of(path: str) -> JsFile | None:
    from .typescript import TypeScriptParser

    try:
        st = os.stat(path)
        known = _READ.get(path)
        if known is None or known[:2] != (st.st_mtime_ns, st.st_size):
            TypeScriptParser().parse(Path(path))
            known = _READ.get(path)
    except (OSError, RecursionError):
        return None
    return known[2] if known is not None else None
