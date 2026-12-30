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
from pathlib import Path

import tree_sitter_typescript as tsts
from tree_sitter import Language, Node, Parser

from . import register_parser
from .base import (
    IMPORT_DYNAMIC,
    IMPORT_REEXPORT,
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


def _collect_calls(node: Node, src: bytes) -> tuple[list[str], list[tuple[str, str]]]:
    """Called names (deduplicated, in order) and raw (name, receiver) pairs."""
    calls: list[str] = []
    raw: list[tuple[str, str]] = []
    visited: set[int] = set()

    def walk(n: Node) -> None:
        if id(n) in visited:
            return
        visited.add(id(n))
        if n.type == "call_expression":
            fn = n.child_by_field_name("function")
            if fn:
                name = _ident(fn, src)
                if "." in name:
                    name = name.split(".")[-1]
                # Allow $ (JS identifier char) plus Unicode word chars.
                if re.match(r"^[\w$]+$", name, re.UNICODE):
                    calls.append(name)
                    if fn.type == "identifier":
                        raw.append((name, ""))
                    elif fn.type == "member_expression":
                        obj = fn.child_by_field_name("object")
                        raw.append((name, _receiver(obj, src) if obj else "?"))
                    else:
                        raw.append((name, "?"))
        for child in n.children:
            walk(child)

    walk(node)
    return list(dict.fromkeys(calls)), raw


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
        pending: list[tuple[SymbolDef, list[tuple[str, str]]]] = []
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
                calls, raw_calls = _collect_calls(node, src)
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
                fn = SymbolDef(
                    id=fn_id,
                    name=name,
                    file_path=path_str,
                    start_line=node.start_point[0] + 1,
                    end_line=node.end_point[0] + 1,
                    docstring="",
                    class_name=current_class,
                    calls=calls,
                    kind=kind,
                )
                pending.append((fn, raw_calls))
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
        for fn, raw_calls in pending:
            if id(fn) in hidden:
                continue
            index.functions.append(fn)
            if fn.class_name:
                raw_calls = typed_receivers(
                    raw_calls, attr_types.get(fn.class_name, {}), "this"
                )
            fn.call_refs = bind_calls(raw_calls, bindings)
        return index
