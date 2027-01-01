# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-09-29
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Callers of a function name, one row per calling function.
#              CALLS edges are name-matched, so a call can link to every
#              definition of that name (the real method and a test double);
#              the row then names those definitions instead of repeating
#              the caller once per edge. A Terraform address (var.region,
#              google_x.y, module.m) answers from the reference edges: the
#              "callers" are the blocks whose expressions use it. A
#              `Class.method` name adds the callers reaching it through an
#              interface method it implements (analysis/interfaces.py), and
#              drops the direct callers whose receiver is known to be of an
#              unrelated class (the edge was a guess by name).

from __future__ import annotations

from collections.abc import Callable


def callers_of(conn, fn_name: str) -> list[dict]:
    """Every function calling `fn_name`, as {caller, file, line}, in first-seen
    order. When the name matches more than one definition, each row also
    carries `targets`: the files of the definitions that caller links to.

    A `Class.method` name also answers for the interface methods that
    method implements (a base class, an ABC, a Protocol it conforms to): a
    call through the interface links to the interface's method, so its
    callers are listed too, each with `via` naming the interface method it
    was reached through. A caller that also calls the method directly has
    no `via`.

    `resolution` says how the edge was obtained (analysis/provenance.py):
    the most certain of the caller's direct edges, "interface" for a row
    reached only through an interface method."""
    from cgh.analysis.interfaces import (
        InterfaceResolver,
        label,
        qualified_methods,
    )
    from cgh.analysis.provenance import (
        INTERFACE,
        RESOLVED,
        EdgeProvenance,
        best,
    )
    from cgh.analysis.terraform import users_of

    prov = EdgeProvenance(conn)
    by_name = conn.find_neighbors(
        "CALLS",
        dst_where={"name": fn_name},
        return_src=["id", "name", "file_path", "start_line"],
        return_dst=["id", "file_path"],
    )
    # Every edge into the name: a caller's same-named targets are known.
    same: dict[str, list[str]] = {}
    for r in by_name:
        same.setdefault(str(r.get("src_id") or ""), []).append(
            str(r.get("dst_id") or "")
        )
    prov.prefetch(set(same) - {""})
    rows = [
        (
            r["src_name"],
            r["src_file_path"],
            r["src_start_line"],
            r["dst_file_path"],
            None,
            _resolution(prov, r, same.get(str(r.get("src_id") or ""))),
        )
        for r in by_name
    ]
    if "." in fn_name:
        resolver = InterfaceResolver(conn)
        for fn_id in qualified_methods(conn, fn_name):
            ifaces = resolver.interfaces_of(fn_id)
            keep = _receiver_filter(conn, resolver, fn_id, ifaces)
            rows += _calls_into(conn, fn_id, None, keep=keep, prov=prov)
            for iface in ifaces:
                rows += _calls_into(
                    conn, iface, label(iface), skip=fn_id, keep=keep, prov=prov
                )
        rows += [
            (
                r["src_address"],
                r["src_file_path"],
                r["src_start_line"],
                r["dst_file_path"],
                None,
                RESOLVED,  # a Terraform reference names its address exactly
            )
            for r in users_of(conn, fn_name)
        ]
    grouped: dict[tuple, dict] = {}
    vias: dict[tuple, list[str] | None] = {}
    direct: dict[tuple, list[str]] = {}
    definitions: set[str] = set()
    for name, file_path, line, target, via, resolution in rows:
        key = (name, file_path, line)
        entry = grouped.setdefault(
            key,
            {"caller": key[0], "file": key[1], "line": key[2], "targets": []},
        )
        if via is None:
            vias[key] = None
            direct.setdefault(key, []).append(resolution)
            definitions.add(target)
            if target not in entry["targets"]:
                entry["targets"].append(target)
        elif vias.setdefault(key, []) is not None and via not in vias[key]:
            vias[key].append(via)
    out = list(grouped.values())
    for entry in out:
        key = (entry["caller"], entry["file"], entry["line"])
        if len(definitions) <= 1 or not entry["targets"]:
            del entry["targets"]
        else:
            entry["targets"].sort()
        if vias.get(key):
            entry["via"] = ", ".join(sorted(vias[key]))
        entry["resolution"] = best(direct[key]) if key in direct else INTERFACE
    return out


def _resolution(prov, row: dict, same: list[str] | None) -> str:
    """The resolution of the CALLS edge of a find_neighbors row."""
    from cgh.analysis.provenance import NAME

    src = str(row.get("src_id") or "")
    dst = str(row.get("dst_id") or "")
    if not src or not dst:
        return NAME
    return prov.of(src, dst, same)


def _calls_into(
    conn,
    fn_id: str,
    via: str | None,
    skip: str = "",
    keep: Callable[[str], bool] | None = None,
    prov=None,
) -> list[tuple]:
    """Callers of the Function ``fn_id`` as callers_of rows; ``skip`` drops
    one caller (the queried method, reaching its own interface), ``keep``
    the callers it rejects (by caller id). A row reached ``via`` an
    interface method reads "interface"; a direct one asks ``prov``."""
    from cgh.analysis.provenance import INTERFACE, NAME

    out: list[tuple] = []
    for r in conn.find_neighbors(
        "CALLS",
        dst_key=fn_id,
        return_src=["id", "name", "file_path", "start_line"],
        return_dst=["file_path"],
    ):
        if (skip and r["src_id"] == skip) or (
            keep is not None and not keep(r["src_id"])
        ):
            continue
        if via is not None:
            resolution = INTERFACE
        elif prov is not None:
            resolution = _resolution(prov, {**r, "dst_id": fn_id}, None)
        else:
            resolution = NAME
        out.append(
            (
                r["src_name"],
                r["src_file_path"],
                r["src_start_line"],
                r["dst_file_path"],
                via,
                resolution,
            )
        )
    return out


def _receiver_filter(
    conn, resolver, fn_id: str, ifaces: list[str]
) -> Callable[[str], bool] | None:
    """For the method ``fn_id`` of a class, a test telling whether a caller's
    CALLS edge to it (or to an interface method it implements) can be a
    call of that class's method.

    A caller is rejected only when every call of the name in it is on a
    receiver whose class is positively known (a ``C().f()``, a typed
    attribute or local, ``self.f()`` in class C, ``f().m()`` with ``f``
    annotated ``-> C``) and unrelated to the method's class: not the class
    itself, a base, a subclass, an interface it implements, nor a class
    some indexed class composes with it (two mixins of one handler).
    Anything uncertain keeps the caller: a receiver of unknown type, a call
    result whose return type is not known, a name that is no class of the
    repo. None for a plain function."""
    from cgh.analysis.call_rules import ATTR, CLS, SELF, class_bases, family, subclasses
    from cgh.analysis.interfaces import label
    from cgh.analysis.py_types import way_of

    owner = resolver.owner(fn_id)
    if not owner:
        return None
    cls = label(owner)
    below = subclasses(conn, {cls})
    related = set(class_bases(conn, {cls})) | below
    related.update(label(resolver.owner(i)) for i in ifaces if resolver.owner(i))
    method = label(fn_id).rsplit(".", 1)[-1]
    sites: dict[str, list[tuple[str, str, str, str, str]]] = {}
    for row in conn.call_sites_into([method], [fn_id, *ifaces], ""):
        from_id, path, _name, to_id, kind, hint, ctx = row[:7]
        ctx, way = way_of(ctx)
        if way is not None and family(path) == "js":
            kind = ATTR  # linked by what the way leads to, not by a class name
        sites.setdefault(from_id, []).append((to_id, kind, ctx, hint, path))
    verdicts: dict[str, bool] = {}
    classes: dict[str, bool] = {}

    def is_class(name: str) -> bool:
        if name not in classes:
            classes[name] = bool(
                conn.find_nodes(
                    "Class", where={"name": name}, return_fields=["id"], limit=1
                )
            )
        return classes[name]

    def is_related(known: str) -> bool:
        if known not in verdicts:
            verdicts[known] = (
                known in related
                or bool(subclasses(conn, {known}) & below)  # composed with it
            )
        return verdicts[known]

    def keep(caller: str) -> bool:
        for to_id, kind, ctx, hint, path in sites.get(caller, ()):
            if to_id:
                return True  # resolved to this very function or interface
            if kind == CLS:
                known = ctx.rsplit(".", 1)[-1]
                if known and not is_class(known):
                    # f().m(): the class f returns, when its annotation says.
                    known = _returned_class(conn, known, hint, path)
                    if known and not is_class(known):
                        known = ""
            elif kind == SELF:
                known = ctx.partition(":")[0]
            else:
                return True  # receiver of unknown type
            if not known or is_related(known):
                return True
        # No site at all: an edge from a parser without call shapes.
        return not sites.get(caller)

    return keep


def _returned_class(conn, name: str, hint: str, caller_file: str) -> str:
    """The class the module-level function ``name`` is annotated to return,
    for an ``f().m()`` receiver: the definition in the file the call's
    import names (``hint``), else in the caller's own file. "" when none
    is found, several disagree, or the return is not annotated with one
    class."""
    from cgh.analysis.call_rules import EXTERNAL, real
    from cgh.analysis.interfaces import label
    from cgh.parsers.python import return_types

    if hint == EXTERNAL:
        return ""
    defs = [
        (str(r.get("file_path") or ""), int(r.get("start_line") or 0))
        for r in conn.find_nodes(
            "Function",
            where={"name": name},
            return_fields=["id", "file_path", "start_line"],
        )
        if label(str(r.get("id") or "")) == name
    ]
    defs = [d for d in defs if d[0].endswith((".py", ".pyw", ".pyi"))]
    if hint:
        wanted = set(hint.split("|"))
        defs = [d for d in defs if real(d[0]) in wanted]
    else:
        defs = [d for d in defs if d[0] == caller_file]
    found = {return_types(path).get(line, "") for path, line in defs}
    if len(found) != 1:
        return ""
    return found.pop().rsplit(".", 1)[-1]
