# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2025-04-11
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2025 ALTIKVA."
# __contributors__ = ["jndjama (Joy Ndjama)"]
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# __maintainer__ = "jndjama (Joy Ndjama)"
# __email__ = "joy.ndjama@altikva.com"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Tree-sitter parser for TypeScript / JavaScript source files.
#              Plugin for the cgh parser registry.

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import tree_sitter_typescript as tsts
from tree_sitter import Language, Node, Parser

from . import register_parser
from .base import (
    IMPORT_DYNAMIC,
    IMPORT_REEXPORT,
    MODULE_NAME,
    BaseParser,
    Bindings,
    ClassDef,
    FileIndex,
    ImportRef,
    SymbolDef,
    bind_calls,
    typed_receivers,
)

_TS_LANGUAGE = Language(tsts.language_typescript())
_TSX_LANGUAGE = Language(tsts.language_tsx())

_ts_parser = Parser(_TS_LANGUAGE)
_tsx_parser = Parser(_TSX_LANGUAGE)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _text(node: Node, src: bytes) -> str:
    return src[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _ident(node: Node, src: bytes) -> str:
    """NFKC-normalized identifier extraction. See cgh.core.utils."""
    from cgh.core.utils import normalize_identifier

    return normalize_identifier(_text(node, src))


def _receiver(obj: Node, src: bytes) -> str:
    """The receiver of a member call as CallRef.receiver describes it."""
    if obj.type == "this":
        return "self"
    if obj.type == "super":
        return "super"
    if obj.type == "identifier":
        return _ident(obj, src)
    if obj.type == "member_expression":
        parts: list[str] = []
        cur: Node | None = obj
        while cur is not None and cur.type == "member_expression":
            prop = cur.child_by_field_name("property")
            if prop is None:
                return "?"
            parts.append(_ident(prop, src))
            cur = cur.child_by_field_name("object")
        if cur is None or cur.type not in ("identifier", "this"):
            return "?"
        parts.append(_ident(cur, src))
        return ".".join(reversed(parts))
    if obj.type == "parenthesized_expression" and obj.named_child_count == 1:
        return _receiver(obj.named_children[0], src)
    # new Foo().f() calls a method of Foo; foo().f() one of what foo returns.
    callee = None
    if obj.type == "new_expression":
        callee = obj.child_by_field_name("constructor")
    elif obj.type == "call_expression":
        callee = obj.child_by_field_name("function")
    if callee is not None and callee.type == "identifier":
        return f"{_ident(callee, src)}()"
    return "?"


class _Inner:
    """A function written inside another one: its own, or the outermost."""

    __slots__ = ("called", "id", "name", "node", "parent", "raw")

    def __init__(self, node: Node, name: str, parent: _Inner | None) -> None:
        self.node = node
        self.name = name
        self.parent = parent
        self.called = parent is None  # by its name, from outside of itself
        self.id = ""
        self.raw: list[tuple[str, str]] = []

    def within(self, other: _Inner) -> bool:
        cur: _Inner | None = self
        while cur is not None and cur is not other:
            cur = cur.parent
        return cur is not None

    def recorded(self) -> _Inner:
        """Itself, or the function around it that is in the graph."""
        cur = self
        while not cur.called and cur.parent is not None:
            cur = cur.parent
        return cur


# What a scope says of a name: the function it declares, or None for another
# value, which hides a function of that name further out.
_Scope = dict[str, _Inner | None]


_PATTERNS = frozenset(
    {"formal_parameters", "object_pattern", "array_pattern", "rest_pattern"}
)


def _bound_names(pattern: Node | None, src: bytes) -> Iterator[str]:
    """The names a variable or a parameter pattern binds."""
    if pattern is None:
        return
    if pattern.type in ("identifier", "shorthand_property_identifier_pattern"):
        yield _ident(pattern, src)
    elif pattern.type == "pair_pattern":
        yield from _bound_names(pattern.child_by_field_name("value"), src)
    elif pattern.type in ("assignment_pattern", "object_assignment_pattern"):
        yield from _bound_names(pattern.child_by_field_name("left"), src)
    elif pattern.type in ("required_parameter", "optional_parameter"):
        yield from _bound_names(pattern.child_by_field_name("pattern"), src)
    elif pattern.type in _PATTERNS:
        for child in pattern.named_children:
            yield from _bound_names(child, src)


_FUNCTION_VALUES = frozenset({"function_expression", "generator_function", "function"})
# What can bind names besides a function.
_BLOCKS = frozenset(
    {
        "statement_block",
        "switch_body",
        "for_statement",
        "for_in_statement",
        "catch_clause",
    }
)


def _var_names(node: Node, src: bytes) -> Iterator[str]:
    """The names of the ``var`` statements of a function, which it sees
    everywhere, whatever the block they are in."""
    for child in node.named_children:
        if child.type in _FUNCTION_NODES or child.type == "class_body":
            continue
        if child.type == "variable_declaration":
            for item in child.named_children:
                yield from _bound_names(item.child_by_field_name("name"), src)
        elif child.type == "for_in_statement":
            kind = child.child_by_field_name("kind")
            if kind is not None and kind.type == "var":
                yield from _bound_names(child.child_by_field_name("left"), src)
        yield from _var_names(child, src)


def _statements(node: Node) -> Iterator[Node]:
    """Those whose names are known in the whole of a block."""
    for child in node.named_children:
        if child.type in ("switch_case", "switch_default"):
            yield from child.named_children
        else:
            yield child


def _scope_of(node: Node, owner: _Inner, src: bytes) -> tuple[_Scope, list[_Inner]]:
    """The names a function, a block, a loop or a catch binds."""
    names: _Scope = {}
    inner: list[_Inner] = []

    def declare(fn: Node, name: str) -> None:
        names[name] = _Inner(fn, name, owner)
        inner.append(names[name])

    if node.type in _FUNCTION_NODES:
        if node.type in _FUNCTION_VALUES:
            names.update(
                dict.fromkeys(_bound_names(node.child_by_field_name("name"), src))
            )
        for field in ("parameters", "parameter"):
            found = _bound_names(node.child_by_field_name(field), src)
            names.update(dict.fromkeys(found))
        body = node.child_by_field_name("body")
        if body is not None:
            names.update(dict.fromkeys(_var_names(body, src)))
        return names, inner
    if node.type == "catch_clause":
        found = _bound_names(node.child_by_field_name("parameter"), src)
        return dict.fromkeys(found), inner
    if node.type == "for_in_statement":
        if node.child_by_field_name("kind") is not None:
            names.update(
                dict.fromkeys(_bound_names(node.child_by_field_name("left"), src))
            )
        return names, inner
    for child in _statements(node):
        if child.type in ("class_declaration", "abstract_class_declaration"):
            name = child.child_by_field_name("name")
            if name is not None:
                names[_ident(name, src)] = None
        elif child.type in ("function_declaration", "generator_function_declaration"):
            name = child.child_by_field_name("name")
            if name is not None:
                declare(child, _ident(name, src))
        elif child.type in ("lexical_declaration", "variable_declaration"):
            for item in child.named_children:
                if item.type != "variable_declarator":
                    continue
                target = item.child_by_field_name("name")
                value = item.child_by_field_name("value")
                if (
                    target is not None
                    and target.type == "identifier"
                    and value is not None
                    and value.type in _FUNCTION_NODES
                ):
                    declare(value, _ident(target, src))
                else:
                    names.update(dict.fromkeys(_bound_names(target, src)))
    return names, inner


def _collect_calls(
    node: Node, src: bytes, own_id: str, taken: set[str]
) -> list[_Inner]:
    """The calls of a function, by the function that makes them: ``node``
    itself first, then those written inside it that are called by their name.
    One that is only passed or returned stays part of the function around it,
    or nothing would lead to what it calls.

    ``raw`` holds (name, receiver) pairs. The receiver of a call to an inner
    function is "=" and its id, ``<own_id>/<name>``; ``taken`` keeps the ids of
    a file apart."""
    outer = _Inner(node, "", None)
    outer.id = own_id
    inners: dict[int, _Inner] = {}
    ordered = [outer]
    calls: list[tuple[_Inner, str, str, _Inner | None]] = []

    def walk(n: Node, scope: _Scope, owner: _Inner) -> None:
        kind = n.type
        if kind in _FUNCTION_NODES or kind in _BLOCKS:
            owner = inners.get(n.id, owner)
            names, inner = _scope_of(n, owner, src)
            if names:
                scope = scope | names
            for fn in inner:
                inners[fn.node.id] = fn
                ordered.append(fn)
        elif kind == "call_expression":
            found = _called(n, src)
            if found is not None:
                name, receiver = found
                target = None if receiver else scope.get(name)
                calls.append((owner, name, receiver, target))
                if target is not None and not owner.within(target):
                    target.called = True
        for child in n.children:
            walk(child, scope, owner)

    walk(node, {}, outer)
    recorded = [fn for fn in ordered if fn.called]
    for fn in recorded[1:]:  # an outer one comes before those inside it
        base = f"{fn.parent.recorded().id}/{fn.name}"
        fn.id = base
        nth = 1
        while fn.id in taken:
            nth += 1
            fn.id = f"{base}~{nth}"
        taken.add(fn.id)
    for owner, name, receiver, target in calls:
        if target is not None:
            # Only itself calls it: it is not in the graph.
            if not target.called:
                continue
            receiver = f"={target.id}"
        owner.recorded().raw.append((name, receiver))
    return recorded


def _called(call: Node, src: bytes) -> tuple[str, str] | None:
    """(name, receiver) of a call, None when it names nothing."""
    fn = call.child_by_field_name("function")
    if fn is None:
        return None
    name = _ident(fn, src).rsplit(".", 1)[-1]
    # Allow $ (JS identifier char) plus Unicode word chars, and `#` for a
    # private method.
    if not re.match(r"^#?[\w$]+$", name, re.UNICODE):
        return None
    if fn.type == "identifier":
        return name, ""
    obj = fn.child_by_field_name("object") if fn.type == "member_expression" else None
    return name, _receiver(obj, src) if obj is not None else "?"


def _module_calls(root: Node, src: bytes) -> list[tuple[str, str, int]]:
    """(name, receiver, line) of the calls outside of any function, which run
    when the file is loaded."""
    out = []
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type in _FUNCTION_NODES:
            continue
        if node.type == "call_expression" and (found := _called(node, src)):
            out.append((*found, node.start_point[0] + 1))
        stack.extend(reversed(node.children))
    return out


def _import_bindings(node: Node, module: str, src: bytes) -> Bindings:
    """The names an import statement binds, as {local: (module, symbol)}:
    a default import gives symbol "default", a namespace import ""."""
    out: Bindings = {}
    for child in node.children:
        if child.type != "import_clause":
            continue
        for sub in child.children:
            if sub.type == "identifier":
                out[_ident(sub, src)] = (module, "default")
            elif sub.type == "namespace_import":
                for leaf in sub.children:
                    if leaf.type == "identifier":
                        out[_ident(leaf, src)] = (module, "")
            elif sub.type == "named_imports":
                for spec in sub.children:
                    if spec.type != "import_specifier":
                        continue
                    name = spec.child_by_field_name("name")
                    alias = spec.child_by_field_name("alias")
                    if name is not None:
                        local = alias if alias is not None else name
                        out[_ident(local, src)] = (module, _ident(name, src))
    return out


def _class_bases(node: Node, src: bytes) -> list[str]:
    """The names a class extends, then the ones it implements, in source order.

    The grammar puts them in a positional ``class_heritage`` child, not a
    field. Type arguments are dropped (``Base<T>`` gives ``Base``) and a
    qualified base keeps its dots (``ns.Base``), as Python and Java store them.
    An expression base such as ``mixin(Base)`` names no class and is skipped.
    Implemented interfaces are recorded as bases, as Java and C# do.
    """
    bases: list[str] = []
    for heritage in node.children:
        if heritage.type != "class_heritage":
            continue
        for clause in heritage.children:
            if clause.type == "extends_clause":
                value = clause.child_by_field_name("value")
                if value is not None and value.type in (
                    "identifier",
                    "member_expression",
                ):
                    bases.append(_ident(value, src))
            elif clause.type == "implements_clause":
                for t in clause.named_children:
                    if t.type == "generic_type":
                        t = t.child_by_field_name("name") or t
                    if t.type in ("type_identifier", "nested_type_identifier"):
                        bases.append(_ident(t, src))
    return bases


def _ts_type_name(node: Node | None, src: bytes) -> str:
    """The class a type annotation names: ``T``, ``ns.T``, ``T | null`` or
    ``T | undefined`` give T; anything else gives ""."""
    if node is None:
        return ""
    if node.type == "type_annotation":
        named = node.named_children
        return _ts_type_name(named[0], src) if len(named) == 1 else ""
    if node.type in ("type_identifier", "nested_type_identifier"):
        return _text(node, src)
    if node.type == "union_type":
        sides = [
            c
            for c in node.named_children
            if not (c.type == "literal_type" or _text(c, src) == "undefined")
        ]
        return _ts_type_name(sides[0], src) if len(sides) == 1 else ""
    return ""


def _ts_attr_types(body: Node, src: bytes) -> dict[str, str]:
    """The class of each instance field a class body types: a field with a
    type annotation or initialised with ``new C()``, and a constructor
    parameter property (``constructor(private repo: Repo)``)."""
    seen: dict[str, set[str]] = {}
    for child in body.named_children:
        if child.type == "public_field_definition":
            name = child.child_by_field_name("name")
            if name is None:
                continue
            ann = child.child_by_field_name("type")
            value = child.child_by_field_name("value")
            cls = ""
            if ann is not None:
                cls = _ts_type_name(ann, src)
            elif value is not None and value.type == "new_expression":
                ctor = value.child_by_field_name("constructor")
                if ctor is not None and ctor.type in (
                    "identifier",
                    "member_expression",
                ):
                    cls = _text(ctor, src)
            seen.setdefault(_ident(name, src), set()).add(cls or "?")
        elif child.type == "method_definition":
            name = child.child_by_field_name("name")
            params = child.child_by_field_name("parameters")
            if name is None or params is None or _text(name, src) != "constructor":
                continue
            for p in params.named_children:
                is_property = any(
                    c.type in ("accessibility_modifier", "readonly")
                    or _text(c, src) == "readonly"
                    for c in p.children
                )
                pattern = p.child_by_field_name("pattern")
                if not is_property or pattern is None or pattern.type != "identifier":
                    continue
                cls = _ts_type_name(p.child_by_field_name("type"), src)
                seen.setdefault(_ident(pattern, src), set()).add(cls or "?")
    return {
        attr: next(iter(classes))
        for attr, classes in seen.items()
        if len(classes) == 1 and "?" not in classes
    }


def _string_literal(node: Node | None, src: bytes) -> str:
    """The value of a plain string literal, or "" for anything else (a
    template string, a variable, a concatenation): only a literal names a
    module the indexer can resolve."""
    if node is None or node.type != "string":
        return ""
    return _text(node, src).strip("\"'")


def _reexport(node: Node, src: bytes) -> ImportRef | None:
    """The re-export an ``export ... from '<module>'`` statement makes:
    ``export * from``, ``export * as ns from`` (whole module, no symbols)
    and ``export { a as b } from`` (the source-side names). None for an
    export without a ``from`` clause."""
    module = _string_literal(node.child_by_field_name("source"), src)
    if not module:
        return None
    symbols: list[str] = []
    for child in node.children:
        if child.type != "export_clause":
            continue
        for spec in child.children:
            if spec.type == "export_specifier":
                name = spec.child_by_field_name("name")
                if name is not None:
                    symbols.append(_ident(name, src))
    return ImportRef(source_module=module, symbols=symbols, kind=IMPORT_REEXPORT)


# `import(`, with what may stand between the two.
_DYNAMIC_IMPORT = re.compile(rb"\bimport\s*(?:\(|/[/*])")


def _dynamic_imports(root: Node, src: bytes) -> list[ImportRef]:
    """Every ``import('<literal>')`` in the file, wherever it sits (module
    level or inside a function body). A specifier built at run time (a
    template string, a variable) names no module the indexer can resolve
    and is skipped."""
    out: list[ImportRef] = []
    # Most files have none: a look at the text spares a walk of the tree.
    stack = [root] if _DYNAMIC_IMPORT.search(src) else []
    while stack:
        node = stack.pop()
        if node.type == "call_expression":
            fn = node.child_by_field_name("function")
            args = node.child_by_field_name("arguments")
            if fn is not None and fn.type == "import" and args is not None:
                named = args.named_children
                module = _string_literal(named[0], src) if named else ""
                if module:
                    out.append(ImportRef(source_module=module, kind=IMPORT_DYNAMIC))
        stack.extend(reversed(node.children))
    return out


def _required_module(node: Node | None, src: bytes) -> str:
    """The module of a CommonJS ``require('<literal>')`` call, else ""."""
    if node is None or node.type != "call_expression":
        return ""
    fn = node.child_by_field_name("function")
    args = node.child_by_field_name("arguments")
    if fn is None or fn.type != "identifier" or _text(fn, src) != "require":
        return ""
    named = args.named_children if args is not None else []
    return _string_literal(named[0], src) if len(named) == 1 else ""


def _require_bindings(declarator: Node, module: str, src: bytes) -> Bindings:
    """The names ``<pattern> = require('<module>')`` binds, in the form of
    _import_bindings: ``x = require(m)`` the module itself (symbol ""),
    ``{ a: b } = require(m)`` and ``b = require(m).a`` one of its members."""
    target = declarator.child_by_field_name("name")
    value = declarator.child_by_field_name("value")
    if target is None or value is None:
        return {}
    if target.type == "identifier":
        prop = None
        if value.type == "member_expression":
            prop = value.child_by_field_name("property")
        return {_ident(target, src): (module, _ident(prop, src) if prop else "")}
    out: Bindings = {}
    if target.type != "object_pattern" or value.type != "call_expression":
        return out
    for part in target.named_children:
        if part.type == "shorthand_property_identifier_pattern":
            name = _ident(part, src)
            out[name] = (module, name)
        elif part.type == "pair_pattern":
            key = part.child_by_field_name("key")
            local = part.child_by_field_name("value")
            if key is not None and local is not None and local.type == "identifier":
                out[_ident(local, src)] = (module, _ident(key, src))
    return out


def _requires(root: Node, src: bytes) -> tuple[list[ImportRef], Bindings]:
    """Every ``require('<literal>')`` in the file, as imports, and the names
    those at module level bind. One inside a function body runs later, like
    ``import()``, and is marked the same way."""
    refs: list[ImportRef] = []
    bindings: Bindings = {}
    stack = [(root, False)] if b"require" in src else []
    while stack:
        node, inside = stack.pop()
        module = _required_module(node, src)
        if module:
            # Up through `.a` and `(...)` of `require(m).a` / `require(m)(x)`.
            top = node
            while top.parent is not None and top.parent.type in (
                "member_expression",
                "call_expression",
            ):
                top = top.parent
            bound: Bindings = {}
            if top.parent is not None and top.parent.type == "variable_declarator":
                bound = _require_bindings(top.parent, module, src)
            if not inside:
                bindings.update(bound)
            refs.append(
                ImportRef(
                    source_module=module,
                    symbols=[sym for _, sym in bound.values() if sym],
                    kind=IMPORT_DYNAMIC if inside else "",
                )
            )
        inside = inside or node.type in _FUNCTION_NODES
        stack.extend((child, inside) for child in reversed(node.children))
    return refs, bindings


def _exported_value(statement: Node, src: bytes) -> Node | None:
    """The value of ``module.exports = <value>`` (or ``exports = module.exports
    = <value>``) and of ``export default <value>``."""
    if statement.type == "export_statement":
        if not any(c.type == "default" for c in statement.children):
            return None
        return statement.child_by_field_name("value") or statement.child_by_field_name(
            "declaration"
        )
    if statement.type != "expression_statement" or not statement.named_children:
        return None
    node, found = statement.named_children[0], False
    while node is not None and node.type == "assignment_expression":
        left = node.child_by_field_name("left")
        found = found or (left is not None and _text(left, src) == "module.exports")
        node = node.child_by_field_name("right")
    return node if found else None


def module_export(path: str) -> tuple[str, str]:
    """(module, name) of what a file exports as itself: ("", "f") for a
    function of the file, ("./m", "") when it is what ``./m`` exports, and
    ("", "") for anything else."""
    src = Path(path).read_bytes()
    if b"module.exports" not in src and b"export default" not in src:
        return "", ""
    parser = _tsx_parser if path.lower().endswith((".tsx", ".jsx")) else _ts_parser
    root = parser.parse(src).root_node
    value = None
    for statement in root.children:
        value = _exported_value(statement, src) or value
    if value is None:
        return "", ""
    if value.type in _FUNCTION_NODES:
        name = _fn_name(value, src)
        return "", "" if name == "<anonymous>" else name
    if module := _required_module(value, src):
        return module, ""
    if value.type != "identifier":
        return "", ""
    name = _ident(value, src)
    bindings = _requires(root, src)[1]
    for statement in root.children:
        if statement.type == "import_statement":
            source = statement.child_by_field_name("source")
            module = _text(source, src).strip("\"'") if source else ""
            bindings.update(_import_bindings(statement, module, src))
    module, symbol = bindings.get(name, ("", ""))
    if not module:
        return "", name
    return (module, "") if symbol in ("", "default") else ("", "")


def _type_decl(node: Node, src: bytes, path_str: str) -> ClassDef | None:
    """A TypeScript ``interface`` or object ``type`` alias as a ClassDef
    (kind "interface" / "type"), so shapes are found by name like classes.
    A type alias of anything but an object literal type (a union, a
    mapped type) declares no shape and is skipped."""
    name_node = node.child_by_field_name("name")
    if name_node is None:
        return None
    bases: list[str] = []
    if node.type == "interface_declaration":
        kind = "interface"
        for clause in node.children:
            if clause.type != "extends_type_clause":
                continue
            for t in clause.named_children:
                if t.type == "generic_type":
                    t = t.child_by_field_name("name") or t
                if t.type in ("type_identifier", "nested_type_identifier"):
                    bases.append(_ident(t, src))
    else:
        value = node.child_by_field_name("value")
        if value is None or value.type != "object_type":
            return None
        kind = "type"
    name = _ident(name_node, src)
    return ClassDef(
        id=f"{path_str}::{name}",
        name=name,
        file_path=path_str,
        start_line=node.start_point[0] + 1,
        end_line=node.end_point[0] + 1,
        docstring="",
        bases=bases,
        kind=kind,
    )


def _fn_name(node: Node, src: bytes) -> str:
    """Best-effort function name extraction across declaration styles."""
    # function foo() / function* foo()
    name_node = node.child_by_field_name("name")
    if name_node:
        return _ident(name_node, src)
    # const foo = () => ...  (parent is variable_declarator)
    if node.parent and node.parent.type == "variable_declarator":
        id_node = node.parent.child_by_field_name("name")
        if id_node:
            return _ident(id_node, src)
    # class A { foo = () => ... }
    if node.parent and node.parent.type == "public_field_definition":
        field = node.parent.child_by_field_name("name")
        if field is not None and field.type != "computed_property_name":
            return _ident(field, src)
    # exports.foo = () => ... / res.foo = function () ...
    if node.parent and node.parent.type == "assignment_expression":
        left = node.parent.child_by_field_name("left")
        if left is not None and left.type == "member_expression":
            left = left.child_by_field_name("property")
        if left is not None and left.type in ("identifier", "property_identifier"):
            return _ident(left, src)
    # { foo: function () ... }
    if node.parent and node.parent.type == "pair":
        key = node.parent.child_by_field_name("key")
        if key is not None and key.type == "property_identifier":
            return _ident(key, src)
    return "<anonymous>"


def _this_class(part: _Inner, current_class: str | None) -> str:
    """The class ``this`` is an instance of in an arrow function written in a
    method: arrows keep the one around them, up to the method."""
    cur = part.node
    while cur is not None and cur.type != "method_definition":
        if cur.type in _FUNCTION_NODES and cur.type != "arrow_function":
            return ""
        cur = cur.parent
    return current_class or ""


def _is_unbound(node: Node, src: bytes) -> bool:
    """Whether nothing else in the file can call this function by its bare name,
    unlike a declared one: it is the value of a property (``{ foo: function () {} }``,
    ``{ foo() {} }``, ``res.foo = () => ...``), or an expression whose own name is
    only known inside it (``on(function foo() {})``), unless the variable it is
    assigned to has that name too."""
    if node.type == "method_definition":
        return True
    if node.parent is None or node.type.endswith("_declaration"):
        return False
    target = None
    if node.parent.type == "variable_declarator":
        target = node.parent.child_by_field_name("name")
    elif node.parent.type == "assignment_expression":
        target = node.parent.child_by_field_name("left")
    own = node.child_by_field_name("name")
    if own is not None:
        return target is None or _ident(target, src) != _ident(own, src)
    if target is not None:
        return target.type == "member_expression"
    return node.parent.type == "pair"


# Nodes with a body of their own. The grammar calls `function () {}` used as a
# value a function_expression; older releases named it "function".
_FUNCTION_NODES = frozenset(
    {
        "function_declaration",
        "generator_function_declaration",
        "function_expression",
        "generator_function",
        "function",
        "arrow_function",
        "method_definition",
    }
)


# ---------------------------------------------------------------------------
# Parser plugin
# ---------------------------------------------------------------------------


@register_parser(".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
class TypeScriptParser(BaseParser):
    """Tree-sitter based parser for TypeScript and JavaScript files."""

    lang = "typescript"
    extensions = [".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"]
    extracts = ["functions", "classes", "imports", "calls", "inheritance"]
    description = "TypeScript / JavaScript parser (tree-sitter)"
    tree_sitter_lang = "typescript"

    def parse(self, path: Path) -> FileIndex:
        path_str = str(path)
        suffix = Path(path_str).suffix.lower()
        src = Path(path_str).read_bytes()

        parser = _tsx_parser if suffix in (".tsx", ".jsx") else _ts_parser
        lang_label = (
            "tsx"
            if suffix in (".tsx", ".jsx")
            else "javascript"
            if suffix in (".js", ".mjs", ".cjs")
            else "typescript"
        )

        tree = parser.parse(src)
        root = tree.root_node
        index = FileIndex(path=path_str, lang=lang_label)
        bindings: Bindings = {}
        # Each function with its raw calls, and those written inside it.
        pending: list[tuple[SymbolDef, list, list[tuple[SymbolDef, list]]]] = []
        inner_ids: set[str] = set()
        # Ids of the functions a name declares, and the functions no name reaches.
        declared: set[str] = set()
        unbound: list[SymbolDef] = []
        # Per class name, the classes of its typed fields.
        attr_types: dict[str, dict[str, str]] = {}

        def _visit(node: Node, current_class: str | None = None) -> None:
            # --- import ---
            if node.type == "import_statement":
                source_node = node.child_by_field_name("source")
                module = _text(source_node, src).strip("\"'") if source_node else ""
                bindings.update(_import_bindings(node, module, src))
                symbols: list[str] = []
                for child in node.children:
                    if child.type == "import_clause":
                        for sub in child.children:
                            if sub.type == "named_imports":
                                for spec in sub.children:
                                    if spec.type == "import_specifier":
                                        n = spec.child_by_field_name("name")
                                        if n:
                                            symbols.append(_ident(n, src))
                            elif sub.type == "identifier":
                                symbols.append(_ident(sub, src))
                index.imports.append(ImportRef(source_module=module, symbols=symbols))

            # --- re-export: export * / export { a as b } from '<module>' ---
            elif node.type == "export_statement" and (
                node.child_by_field_name("source") is not None
            ):
                ref = _reexport(node, src)
                if ref is not None:
                    index.imports.append(ref)
                return

            # --- interface / object type alias ---
            elif (
                node.type in ("interface_declaration", "type_alias_declaration")
                and current_class is None
            ):
                decl = _type_decl(node, src, path_str)
                if decl is not None:
                    index.classes.append(decl)
                return

            # --- class ---
            elif node.type == "class_declaration":
                name_node = node.child_by_field_name("name")
                name = _ident(name_node, src) if name_node else "?"
                bases = _class_bases(node, src)
                body = node.child_by_field_name("body")
                index.classes.append(
                    ClassDef(
                        id=f"{path_str}::{name}",
                        name=name,
                        file_path=path_str,
                        start_line=node.start_point[0] + 1,
                        end_line=node.end_point[0] + 1,
                        docstring="",
                        bases=bases,
                    )
                )
                if body:
                    types = _ts_attr_types(body, src)
                    attr_types[name] = {} if name in attr_types else types
                    for child in body.children:
                        _visit(child, current_class=name)
                return

            # --- function / method / arrow ---
            elif node.type in _FUNCTION_NODES:
                name = _fn_name(node, src)
                fn_id = (
                    f"{path_str}::{current_class}.{name}"
                    if current_class
                    else f"{path_str}::{name}"
                )
                kind = (
                    "method"
                    if current_class
                    else "arrow"
                    if node.type == "arrow_function"
                    else "function"
                )
                outer, *inner = _collect_calls(node, src, fn_id, inner_ids)

                def _symbol(id_: str, name: str, at: Node, raw: list) -> SymbolDef:
                    return SymbolDef(
                        id=id_,
                        name=name,
                        file_path=path_str,
                        start_line=at.start_point[0] + 1,
                        end_line=at.end_point[0] + 1,
                        docstring="",
                        calls=list(dict.fromkeys(name for name, _ in raw)),
                    )

                fn = _symbol(fn_id, name, node, outer.raw)
                fn.class_name, fn.kind = current_class, kind
                nested = []
                for part in inner:
                    child = _symbol(part.id, part.name, part.node, part.raw)
                    if part.node.type == "arrow_function":
                        child.kind = "arrow"
                        child.this_class = _this_class(part, current_class)
                    nested.append((child, part.raw))
                pending.append((fn, outer.raw, nested))
                if current_class is None and not _is_unbound(node, src):
                    declared.add(fn_id)
                elif current_class is None:
                    unbound.append(fn)
                return

            for child in node.children:
                _visit(child, current_class)

        for child in root.children:
            _visit(child)
        index.imports.extend(_dynamic_imports(root, src))
        required, names = _requires(root, src)
        index.imports.extend(required)
        bindings = names | bindings

        # `function format() {}`, `{ format: function () {} }` and
        # `on(function format() {})` share an id: the declared one keeps it,
        # wherever each is in the file.
        hidden = {id(fn) for fn in unbound if fn.id in declared}
        for fn, raw, nested in pending:
            if id(fn) in hidden:
                continue
            for part, raw_calls in ((fn, raw), *nested):
                index.functions.append(part)
                owner = part.class_name or part.this_class
                if owner:
                    raw_calls = typed_receivers(
                        raw_calls, attr_types.get(owner, {}), "this"
                    )
                part.call_refs = bind_calls(raw_calls, bindings)

        # What the module calls while it loads: only calls that a name of the
        # file or an import explains, so not the `describe` of a test file.
        known = {fn.name for fn, *_ in pending if fn.id in declared} | set(bindings)
        loading = [
            call
            for call in _module_calls(root, src)
            if (call[1] or call[0]).split(".", 1)[0].removesuffix("()") in known
        ]
        if loading:
            raw = [(name, receiver) for name, receiver, _ in loading]
            line = min(line for *_, line in loading)
            index.functions.append(
                SymbolDef(
                    id=f"{path_str}::{MODULE_NAME}",
                    name=MODULE_NAME,
                    file_path=path_str,
                    start_line=line,
                    end_line=line,
                    calls=list(dict.fromkeys(name for name, _ in raw)),
                    kind="module",
                    call_refs=bind_calls(raw, bindings),
                )
            )
        return index
