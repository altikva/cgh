# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-05-29
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Go parser plugin. Extracts functions, methods, structs,
# interfaces, imports, and call references using tree-sitter-go.

from __future__ import annotations

import re
from pathlib import Path

import tree_sitter_go as tsg
from tree_sitter import Language, Node, Parser

from . import register_parser
from .base import BaseParser, CallRef, ClassDef, FileIndex, ImportRef, SymbolDef

GO_LANGUAGE = Language(tsg.language())
_parser = Parser(GO_LANGUAGE)


def _text(node: Node, src: bytes) -> str:
    return src[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def _ident(node: Node, src: bytes) -> str:
    from cgh.core.utils import normalize_identifier

    return normalize_identifier(_text(node, src))


def _strip_quotes(s: str) -> str:
    return s.strip().strip("\"'`")


_BLOCKS = frozenset(
    {
        *("block", "func_literal", "if_statement", "for_statement"),
        *("expression_case", "default_case", "type_case", "communication_case"),
        *("expression_switch_statement", "type_switch_statement"),
    }
)
_VERSION = re.compile(r"v\d+")

# A type as the resolver needs it: "T" for a type of this package, "module!T" for
# one of an imported package, "" when unknown. A leading "[]" marks a slice,
# array, map or channel of that type. What only another file can tell is written
# as the way to it, after a "?": "?F:Open#0" is the first result of the function
# Open, "?V:x" the variable x, "?T:Mux" the type Mux, each with "module!" before
# the name when it is imported, and "|f:db", "|m:Get#0", "|e" step to a field, to
# a result of a method, to an element. See cgh/analysis/go_types.py.
_ELEM = "[]"
# The type of a value that has no method of the repo: a string, a func...
_BUILTIN = "!"
_BUILTIN_TYPES = frozenset(
    {
        *("string", "bool", "byte", "rune", "error", "any", "uintptr"),
        *("int", "int8", "int16", "int32", "int64", "float32", "float64"),
        *("uint", "uint8", "uint16", "uint32", "uint64"),
        *("complex64", "complex128"),
    }
)


def _type_name(node: Node | None, src: bytes) -> str:
    if node is None:
        return ""
    kind = node.type
    if kind == "type_identifier":
        name = _ident(node, src)
        return _BUILTIN if name in _BUILTIN_TYPES else name
    if kind == "qualified_type":
        return _ident(node, src)
    if kind == "generic_type":
        return _type_name(node.child_by_field_name("type"), src)
    if kind in ("pointer_type", "parenthesized_type"):
        return _type_name(node.named_child(0), src)
    if kind in ("slice_type", "array_type", "implicit_length_array_type"):
        return _ELEM + _type_name(node.child_by_field_name("element"), src)
    if kind in ("map_type", "channel_type"):
        return _ELEM + _type_name(node.child_by_field_name("value"), src)
    if kind in ("function_type", "interface_type", "struct_type"):
        return _BUILTIN if kind == "function_type" else ""
    return ""


def _import_name(module: str) -> str:
    """The name a package is used by when the import gives none: the last part
    of its path, without a major version and the usual go- prefix."""
    parts = module.split("/")
    if len(parts) > 1 and _VERSION.fullmatch(parts[-1]):
        parts.pop()
    name = re.sub(r"\.v\d+$", "", parts[-1])
    return name.removeprefix("go-").removesuffix("-go").removesuffix(".go")


class GoFile:
    """What the declarations of one file say about types."""

    def __init__(self, root: Node, src: bytes) -> None:
        self.src = src
        self.modules: list[str] = []
        self.imports: dict[str, str] = {}
        self.fields: dict[tuple[str, str], str] = {}
        self.results: dict[str, list[str]] = {}  # "F" or "T.m"
        self.vars: dict[str, str] = {}
        self.types: set[str] = set()
        self.interfaces: set[str] = set()
        self.embeds: dict[str, list[str]] = {}
        # type T []E, map[K]E: the type of an element; type A = B: what A is.
        self.elements: dict[str, str] = {}
        self.aliases: dict[str, str] = {}
        # type T Other: T has the fields of Other, not its methods.
        self.underlying: dict[str, str] = {}
        for node in root.children:
            if node.type == "import_declaration":
                self._import(node)
        for node in root.children:
            if node.type == "type_declaration":
                for spec in node.children:
                    if spec.child_by_field_name("type") is not None:
                        self._type(spec)
            elif node.type in ("function_declaration", "method_declaration"):
                recv = _receiver_type(node, src)
                name = _ident(node.child_by_field_name("name"), src)
                self._results(node, f"{recv}.{name}" if recv else name)
        for node in root.children:
            if node.type == "var_declaration":
                _Scope(self, self.vars).walk(node)

    def _import(self, decl: Node) -> None:
        for spec in _descend(decl, "import_spec", stop="import_spec"):
            path = spec.child_by_field_name("path")
            module = _strip_quotes(_text(path, self.src)) if path else ""
            if module:
                self.modules.append(module)
                alias = spec.child_by_field_name("name")
                name = _ident(alias, self.src) if alias else _import_name(module)
                self.imports[name] = module

    def type_name(self, node: Node | None) -> str:
        """_type_name with the module of an imported type."""
        found = _type_name(node, self.src)
        name = found.lstrip(_ELEM)
        pkg, dot, cls = name.rpartition(".")
        if not dot:
            return found
        module = self.imports.get(pkg)
        return found[: -len(name)] + (f"{module}!{cls}" if module else _BUILTIN)

    def _type(self, spec: Node) -> None:
        name = _ident(spec.child_by_field_name("name"), self.src)
        body = spec.child_by_field_name("type")
        self.types.add(name)
        if spec.type == "type_alias":
            self.aliases[name] = self.type_name(body)
        elif body.type == "struct_type":
            embeds = self.embeds.setdefault(name, [])
            for field in _descend(body, "field_declaration", stop="struct_type"):
                ftype = self.type_name(field.child_by_field_name("type"))
                names = field.children_by_field_name("name")
                for n in names:
                    self.fields[(name, _ident(n, self.src))] = ftype
                if not names and ftype:
                    self.fields[(name, re.split(r"[.!]", ftype)[-1])] = ftype
                    embeds.append(ftype)
        elif body.type == "interface_type":
            self.interfaces.add(name)
            embeds = self.embeds.setdefault(name, [])
            for item in body.named_children:
                if item.type == "method_elem":
                    method = _ident(item.child_by_field_name("name"), self.src)
                    self._results(item, f"{name}.{method}")
                elif item.type == "type_elem" and item.named_child_count == 1:
                    embeds.append(self.type_name(item.named_child(0)))
        else:
            found = self.type_name(body)
            if found.startswith(_ELEM):
                self.elements[name] = found[len(_ELEM) :]
            elif found != _BUILTIN and found:
                self.underlying[name] = found

    def _results(self, node: Node, name: str) -> None:
        out: list[str] = []
        result = node.child_by_field_name("result")
        if result is not None and result.type == "parameter_list":
            for p in result.named_children:
                if p.type == "parameter_declaration":
                    count = len(p.children_by_field_name("name")) or 1
                    out += [self.type_name(p.child_by_field_name("type"))] * count
        elif result is not None:
            out = [self.type_name(result)]
        self.results[name] = out


# The last file GoParser read: its declarations are asked for right after.
_last_parsed: GoFile | None = None


def go_declarations(path: str) -> GoFile:
    """The declarations of a Go file, its function bodies left aside."""
    src = Path(path).read_bytes()
    last = _last_parsed
    if last is not None and last.src == src:
        return last
    return GoFile(_parser.parse(src).root_node, src)


def _descend(node: Node, kind: str, stop: str) -> list[Node]:
    """The nodes of ``kind`` under ``node``, not looking inside a ``stop``."""
    out = []
    for child in node.children:
        if child.type == kind:
            out.append(child)
        elif child.type != stop:
            out += _descend(child, kind, stop)
    return out


def _receiver_type(method: Node, src: bytes) -> str | None:
    """The base type name of a method's receiver:
    ``func (g *Greeter) Hello()`` and ``func (l *List[T]) Len()`` give
    ``Greeter`` and ``List``."""
    recv = method.child_by_field_name("receiver")
    for child in recv.children if recv is not None else ():
        if child.type == "parameter_declaration":
            return _type_name(child.child_by_field_name("type"), src) or None
    return None


_GO_BUILTINS = frozenset(
    {
        *("len", "cap", "copy", "delete", "panic", "recover", "print", "println"),
        *("close", "complex", "real", "imag", "min", "max", "clear"),
    }
)


def _step(way: str, step: str) -> str:
    """The way to a type from another one, see the note on types above."""
    if not way or way.startswith((_BUILTIN, _ELEM)):
        return _BUILTIN if way.startswith(_BUILTIN) else ""
    return f"{way}|{step}" if way.startswith("?") else f"?T:{way}|{step}"


def _called(call: Node) -> Node | None:
    """What a call expression calls: ``f``, ``x.f``, and ``f`` in ``f[int](x)``."""
    fn = call.child_by_field_name("function")
    while fn is not None and fn.type == "parenthesized_expression":
        fn = fn.named_child(0)
    if fn is not None and fn.type == "index_expression":
        fn = fn.child_by_field_name("operand")
    return fn


class _Scope:
    """Walk a function body in order, keeping the type of each variable in
    scope, and record the calls it makes."""

    def __init__(self, file: GoFile, names: dict[str, str]) -> None:
        self.file = file
        self.src = file.src
        self.names = names
        self.refs: dict[tuple[str, ...], CallRef] = {}

    # -- types of expressions -------------------------------------------------

    def types(self, node: Node, count: int = 1) -> list[str]:
        """The types of the ``count`` values an expression gives."""
        if node.type == "call_expression":
            out = self._call_types(node, count)
        elif node.type == "type_assertion_expression":
            out = [self.file.type_name(node.child_by_field_name("type")), _BUILTIN]
        else:
            out = [self.type(node), _BUILTIN]
        return (out + [""] * count)[:count]

    def type(self, node: Node | None) -> str:
        if node is None:
            return ""
        kind = node.type
        if kind == "identifier":
            name = _ident(node, self.src)
            if name in self.names:
                return self.names[name]
            if name in self.file.imports or name in ("nil", "true", "false", "iota"):
                return ""
            return self.file.vars.get(name) or f"?V:{name}"
        if kind in ("composite_literal", "type_conversion_expression"):
            return self.file.type_name(node.child_by_field_name("type"))
        if kind in ("unary_expression", "parenthesized_expression"):
            operand = node.child_by_field_name("operand") or node.named_child(0)
            op = node.child_by_field_name("operator")
            found = self.type(operand)
            if op is not None and op.type == "<-":
                return self._element(found)
            return found
        if kind == "selector_expression":
            operand = node.child_by_field_name("operand")
            name = _ident(node.child_by_field_name("field"), self.src)
            if module := self._package(operand):
                return f"?V:{module}!{name}"
            owner = self.type(operand)
            known = self.file.fields.get((owner, name))
            return known if known is not None else _step(owner, f"f:{name}")
        if kind == "index_expression":
            return self._element(self.type(node.child_by_field_name("operand")))
        if kind == "slice_expression":
            return self.type(node.child_by_field_name("operand"))
        if kind in ("call_expression", "type_assertion_expression"):
            return self.types(node)[0]
        if kind == "func_literal" or kind.endswith("_literal"):
            return _BUILTIN
        return ""

    def _element(self, found: str) -> str:
        return found[len(_ELEM) :] if found.startswith(_ELEM) else _step(found, "e")

    def _package(self, node: Node | None) -> str:
        """The module an identifier names, unless a variable hides it."""
        if node is None or node.type != "identifier":
            return ""
        name = _ident(node, self.src)
        if name in self.names or name in self.file.vars:
            return ""
        return self.file.imports.get(name, "")

    def _call_types(self, node: Node, count: int) -> list[str]:
        fn = _called(node)
        if fn is None:
            return []
        if fn.type == "identifier":
            name = _ident(fn, self.src)
            if name in ("new", "make"):
                args = node.child_by_field_name("arguments")
                return [self.file.type_name(args.named_child(0) if args else None)]
            if name == "append":
                args = node.child_by_field_name("arguments")
                return [self.type(args.named_child(0) if args else None)]
            if name in self.names or name in _GO_BUILTINS:
                return []
            known = self.file.results.get(name)
            way = f"?F:{name}"
        elif fn.type == "selector_expression":
            operand = fn.child_by_field_name("operand")
            name = _ident(fn.child_by_field_name("field"), self.src)
            if module := self._package(operand):
                known, way = None, f"?F:{module}!{name}"
            else:
                owner = self.type(operand)
                known = self.file.results.get(f"{owner}.{name}")
                way = _step(owner, f"m:{name}")
        else:
            return []
        if known is not None:
            return known
        return [f"{way}#{i}" for i in range(count)] if way.startswith("?") else []

    # -- statements -----------------------------------------------------------

    def declare(self, params: Node | None) -> None:
        for p in params.named_children if params is not None else ():
            ptype = self.file.type_name(p.child_by_field_name("type"))
            if p.type == "variadic_parameter_declaration":
                ptype = _ELEM + ptype
            for name in p.children_by_field_name("name"):
                self.names[_ident(name, self.src)] = ptype

    def walk(self, node: Node) -> None:
        kind = node.type
        if kind in _BLOCKS:
            outer = self.names
            self.names = dict(outer)
            if kind == "func_literal":
                self.declare(node.child_by_field_name("parameters"))
                self.declare(_params(node.child_by_field_name("result")))
            elif kind == "type_switch_statement":
                # A switch without a variable gives no type to the outer one's.
                self.names.pop(_SWITCH, None)
                alias = node.child_by_field_name("alias")
                for name in alias.named_children if alias is not None else ():
                    self.names[_SWITCH] = _ident(name, self.src)
            elif kind == "type_case" and _SWITCH in self.names:
                cases = node.children_by_field_name("type")
                one = self.file.type_name(cases[0]) if len(cases) == 1 else ""
                self.names[self.names[_SWITCH]] = one
            self._children(node)
            self.names = outer
            return
        self._children(node)
        if kind == "call_expression":
            self._call(node)
        elif kind in ("short_var_declaration", "range_clause"):
            left = node.child_by_field_name("left")
            right = node.child_by_field_name("right")
            if left is None or right is None:
                return
            names = [n for n in left.children if n.is_named]
            if kind == "range_clause":
                self._assign(names, ["", self._element(self.type(right))])
            else:
                self._assign(names, self._values(right, len(names)))
        elif kind == "var_spec":
            names = node.children_by_field_name("name")
            declared = node.child_by_field_name("type")
            value = node.child_by_field_name("value")
            if declared is not None:
                self._assign(names, [self.file.type_name(declared)] * len(names))
            elif value is not None:
                self._assign(names, self._values(value, len(names)))

    def _children(self, node: Node) -> None:
        for child in node.children:
            self.walk(child)

    def _values(self, right: Node, count: int) -> list[str]:
        values = [n for n in right.children if n.is_named]
        if len(values) == 1:
            return self.types(values[0], count)
        return [self.type(v) for v in values]

    def _assign(self, names: list[Node], types: list[str]) -> None:
        for name, found in zip(names, types, strict=False):
            if name.type == "identifier":
                self.names[_ident(name, self.src)] = found

    # -- calls ----------------------------------------------------------------

    def _record(self, name: str, receiver: str = "", module: str = "") -> None:
        symbol = receiver.removesuffix("()") if receiver.endswith("()") else ""
        ref = CallRef(name, receiver, module, symbol if module else "")
        self.refs.setdefault((name, receiver, module), ref)

    def _call(self, node: Node) -> None:
        fn = _called(node)
        if fn is None:
            return
        if fn.type == "identifier":
            name = _ident(fn, self.src)
            if name not in self.names and name not in self.file.vars:
                self._record(name)
            return
        if fn.type != "selector_expression":
            return
        name = _ident(fn.child_by_field_name("field"), self.src)
        operand = fn.child_by_field_name("operand")
        if module := self._package(operand):
            self._record(name, _ident(operand, self.src), module)
            return
        found = self.type(operand)
        if found.startswith((_BUILTIN, _ELEM)):
            return
        if not found or found.startswith("?"):
            self._record(name, found or "?")
            return
        module, _, cls = found.rpartition("!")
        self._record(name, f"{cls}()", module)


_SWITCH = "<switch>"


def _params(node: Node | None) -> Node | None:
    return node if node is not None and node.type == "parameter_list" else None


def _calls(fn_node: Node, file: GoFile) -> list[CallRef]:
    """The calls of a function or method, each with the package or the type
    it is made on when the file says so."""
    body = fn_node.child_by_field_name("body")
    if body is None:
        return []
    scope = _Scope(file, {})
    scope.declare(fn_node.child_by_field_name("receiver"))
    scope.declare(fn_node.child_by_field_name("parameters"))
    scope.declare(_params(fn_node.child_by_field_name("result")))
    scope.walk(body)
    return list(scope.refs.values())


@register_parser(".go")
class GoParser(BaseParser):
    """Tree-sitter parser for Go source files."""

    lang = "go"
    extensions = [".go"]
    extracts = ["functions", "classes", "imports", "calls"]
    description = "Go source files (.go)"
    tree_sitter_lang = "go"

    def parse(self, path: Path) -> FileIndex:
        path = Path(path)
        path_str = str(path)
        src = path.read_bytes()
        tree = _parser.parse(src)
        root = tree.root_node

        index = FileIndex(path=path_str, lang=self.lang)

        def _emit_function(fn_node: Node, receiver: str | None) -> None:
            name_node = fn_node.child_by_field_name("name")
            name = _ident(name_node, src) if name_node else "?"
            refs = _calls(fn_node, file)
            fn_id = (
                f"{path_str}::{receiver}.{name}" if receiver else f"{path_str}::{name}"
            )
            index.functions.append(
                SymbolDef(
                    id=fn_id,
                    name=name,
                    file_path=path_str,
                    start_line=fn_node.start_point[0] + 1,
                    end_line=fn_node.end_point[0] + 1,
                    docstring="",
                    class_name=receiver,
                    calls=list(dict.fromkeys(r.name for r in refs)),
                    call_refs=refs,
                    kind="method" if receiver else "function",
                )
            )

        def _emit_type_decl(type_spec: Node) -> None:
            name_node = type_spec.child_by_field_name("name")
            name = _ident(name_node, src) if name_node else "?"
            kind_node = type_spec.child_by_field_name("type")
            kind = "struct"
            if kind_node and kind_node.type == "interface_type":
                kind = "interface"
            bases: list[str] = []
            if kind_node is not None and kind_node.type == "struct_type":
                for f in _descend(kind_node, "field_declaration", stop="struct_type"):
                    if not f.children_by_field_name("name"):
                        bases.append(_type_name(f.child_by_field_name("type"), src))
            elif kind == "interface":
                for e in kind_node.named_children:
                    if e.type == "type_elem" and e.named_child_count == 1:
                        bases.append(_type_name(e.named_child(0), src))
            index.classes.append(
                ClassDef(
                    id=f"{path_str}::{name}",
                    name=name,
                    file_path=path_str,
                    start_line=type_spec.start_point[0] + 1,
                    end_line=type_spec.end_point[0] + 1,
                    docstring="",
                    bases=[b for b in bases if b and b != _BUILTIN],
                    kind=kind,
                )
            )

        global _last_parsed
        file = _last_parsed = GoFile(root, src)
        index.imports += [ImportRef(source_module=m, symbols=[]) for m in file.modules]

        for node in root.children:
            if node.type == "type_declaration":
                for child in node.children:
                    if child.type == "type_spec":
                        _emit_type_decl(child)

            elif node.type == "function_declaration":
                _emit_function(node, None)

            elif node.type == "method_declaration":
                _emit_function(node, _receiver_type(node, src))

        return index
