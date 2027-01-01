# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-05-29
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Resolve ImportRef.source_module to a file path on disk so
# the indexer can wire IMPORTS edges between File nodes. Filesystem-based
# only, no sys.path traversal. Python absolute imports are tried against
# every plausible source root (package root, src/, repo root, the
# importer's own directory); JS/TS adds tsconfig aliases and workspaces.

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import Any, TypeVar

T = TypeVar("T")

# Extensions to try when a JS/TS import has no explicit extension.
# .d.ts last: next to a .js, it only describes the code that runs.
_JS_TS_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte", ".d.ts")

# Index files to try when an import resolves to a directory.
_JS_TS_INDEX = ("index.ts", "index.tsx", "index.js", "index.jsx", "index.mjs")


def _try_paths(candidates: list[Path]) -> Path | None:
    """First existing file from the candidate list, or None. An import may lead
    into a folder that can not be read: Path.is_file() raises there up to Python
    3.13, os.path answers no."""
    for c in candidates:
        if os.path.isfile(c):
            return c.resolve()
    return None


# Source roots per importer directory. The walk is a handful of stat calls,
# but it runs once per import of every file, so memoise it.
_PY_ROOTS_CACHE: dict[str, tuple[Path, ...]] = {}


def reset_for_tests() -> None:
    """Drop the memoised source roots."""
    _PY_ROOTS_CACHE.clear()
    _JS_ROOTS_CACHE.clear()
    _JAVA_ROOTS_CACHE.clear()
    _RUST_ROOTS_CACHE.clear()
    _GO_MODULE_CACHE.clear()
    _GO_WORK_CACHE.clear()


def _python_source_roots(importer_dir: Path, repo_root: Path) -> tuple[Path, ...]:
    """Directories an absolute Python import may be written against.

    Anchoring only on the repo root misses every layout that does not put
    the top-level package there: `src/` layouts resolve nothing at all, and
    so does a package nested one directory down. The candidates, in order:

      1. the parent of the importer's own top-level package, found by
         walking up while `__init__.py` exists (covers src/ layouts and
         packages nested anywhere),
      2. `<repo>/src`, for a src layout whose packages carry no
         `__init__.py` (namespace packages),
      3. the repo root itself,
      4. the importer's own directory and every directory up to the repo
         root, nearest first: what a script run from its own folder sees,
         and what a service running with its package directory as the
         working directory sees.
    """
    key = str(importer_dir)
    cached = _PY_ROOTS_CACHE.get(key)
    if cached is not None:
        return cached

    package_root = importer_dir
    while (
        package_root / "__init__.py"
    ).is_file() and package_root.parent != package_root:
        package_root = package_root.parent

    # Directories between the importer and the repo root, nearest first. A
    # service whose code lives in `app/` and runs with `app/` as its working
    # directory writes `from providers import x`, and nothing on disk says so.
    ancestors: list[Path] = []
    walker = importer_dir
    while True:
        ancestors.append(walker)
        if walker == repo_root or walker.parent == walker:
            break
        walker = walker.parent

    roots: list[Path] = [package_root, repo_root / "src", repo_root, *ancestors]
    seen: set[str] = set()
    ordered: list[Path] = []
    for root in roots:
        text = str(root)
        if text in seen or not root.is_dir():
            continue
        seen.add(text)
        ordered.append(root)

    result = tuple(ordered)
    _PY_ROOTS_CACHE[key] = result
    return result


def resolve_python(
    source_module: str, importer_path: Path, repo_root: Path
) -> Path | None:
    """
    Resolve a Python import target to a file path.

    ``source_module`` is a dotted module name (``"foo.bar"``) or relative
    (``".foo"``, ``"..bar.baz"``). ``importer_path`` is the file doing
    the import. Returns the absolute path of the target file, or None
    if it can't be resolved (external dependency, virtual env, etc.).

    Best-effort filesystem-only resolution, no sys.path traversal, no
    site-packages lookup. We're modeling the user's repo, not their
    full dependency tree.
    """
    if not source_module:
        return None

    importer_dir = _folder_of(importer_path)

    # Relative imports: count leading dots, walk that many directories up.
    leading_dots = 0
    rest = source_module
    while rest.startswith("."):
        leading_dots += 1
        rest = rest[1:]
    if leading_dots > 0:
        base = importer_dir
        for _ in range(leading_dots - 1):
            base = base.parent
        parts = rest.split(".") if rest else []
        if not parts:
            # `from . import x`, treat as the package's __init__.
            return _try_paths([base / "__init__.py"])
        return _resolve_python_under(base, parts)

    # Absolute import: try each plausible source root, nearest first.
    parts = source_module.split(".")
    for base in _python_source_roots(importer_dir, repo_root.resolve()):
        if hit := _resolve_python_under(base, parts):
            return hit
    return None


def resolve_python_targets(
    source_module: str,
    symbols: list[str],
    importer_path: Path,
    repo_root: Path,
    *,
    package_member: bool = False,
) -> list[tuple[Path, str]]:
    """Every file a Python import statement reaches, with the name it takes.

    Returns ``(target, symbol)`` pairs, ``symbol`` being "" for a whole-module
    pull. On top of ``resolve_python`` it reads two valid forms the module
    name alone does not settle:

      * ``package_member``: ``from . import name`` became ``.name``. With no
        module ``name`` beside the importer, ``name`` is defined in the
        package's ``__init__.py``, which is the target, for that symbol.
      * a namespace package: ``from a.b import c`` where ``a/b/`` has no
        ``__init__.py`` names no file, but each imported name may be a
        module of that directory, ``a/b/c.py`` or ``a/b/c/__init__.py``.
    """
    hit = resolve_python(source_module, importer_path, repo_root)
    if hit is not None:
        return [(hit, sym) for sym in symbols or [""]]

    if package_member:
        cut = source_module.rfind(".") + 1
        package, name = source_module[:cut], source_module[cut:]
        if package.strip("."):
            package = package[:-1]  # "a.b." -> "a.b"; "." and ".." stay
        init = resolve_python(package, importer_path, repo_root) if name else None
        if init is not None and init.name in ("__init__.py", "__init__.pyi"):
            return [(init, name)]
        return []

    sep = "" if source_module.endswith(".") else "."
    out: list[tuple[Path, str]] = []
    for sym in symbols:
        if sym and sym != "*":
            sub = f"{source_module}{sep}{sym}"
            if (target := resolve_python(sub, importer_path, repo_root)) is not None:
                out.append((target, ""))
    return out


def python_package_exists(name: str, importer_path: Path, repo_root: Path) -> bool:
    """Whether a source root of the importer has a module or a directory of
    that name."""
    folder = _folder_of(importer_path)
    return once(
        ("exists", name, str(folder)),
        lambda: any(
            (base / name).exists() or (base / f"{name}.py").exists()
            for base in _python_source_roots(folder, repo_root.resolve())
        ),
    )


def _folder_of(importer: Path) -> Path:
    """The real directory of a file, looked up once in a scan."""
    return once(("folder", str(importer)), lambda: importer.resolve().parent)


def _resolve_python_under(base: Path, parts: list[str]) -> Path | None:
    """Resolve a dotted module below one source root, once in a scan: every
    file of a repo tries the same few roots."""
    return once((str(base), *parts), lambda: _python_file_under(base, parts))


def _python_file_under(base: Path, parts: list[str]) -> Path | None:
    target_dir = base.joinpath(*parts[:-1]) if len(parts) > 1 else base
    leaf = parts[-1]
    return _try_paths(
        [
            target_dir / f"{leaf}.py",
            target_dir / f"{leaf}.pyi",
            target_dir / leaf / "__init__.py",
        ]
    )


def python_local_names(paths: Iterable[Path], repo_root: Path) -> frozenset[str]:
    """Top-level names a Python import may use to reach code of this repo.

    Every Python file gives its own module name and the name of each directory
    above it, up to the repo root. The set is deliberately wider than the
    source roots the resolver tries: a script that extends `sys.path` at run
    time imports a module by a name no layout rule predicts, and that import
    is still about this repo.
    """
    root = repo_root.resolve()
    names: set[str] = set()
    for path in paths:
        if path.suffix not in (".py", ".pyi"):
            continue
        try:
            rel = path.resolve().relative_to(root)
        except ValueError:
            continue
        names.update(rel.parts[:-1])
        if rel.stem != "__init__":
            names.add(rel.stem)
    return frozenset(names)


def python_import_is_external(source_module: str, local_names: frozenset[str]) -> bool:
    """Whether an unresolved Python import points outside the repo.

    A relative import is always about the repo. The standard library wins over
    a local file of the same name, so one `logging.py` somewhere does not turn
    every `import logging` into a broken internal import. Anything else is
    internal only when its first segment names a module or a directory of the
    repo: that is an import the resolver should have found a file for.
    """
    if source_module.startswith("."):
        return False
    top = source_module.split(".", 1)[0]
    if top in sys.stdlib_module_names:
        return True
    return top not in local_names


# Project roots per importer directory, for the `~/` and `@/` conventions.
_JS_ROOTS_CACHE: dict[str, tuple[Path, ...]] = {}

# Files that mark the root of a JS/TS project inside a repo.
_JS_PROJECT_MARKERS = (
    "nuxt.config.ts",
    "nuxt.config.js",
    "nuxt.config.mjs",
    "vite.config.ts",
    "vite.config.js",
    "package.json",
)


def _js_source_roots(importer_dir: Path, repo_root: Path) -> tuple[Path, ...]:
    """Directories `~/x` and `@/x` may point at.

    Both mean "the app source root" in Nuxt and Vite, and neither is written
    down anywhere when the alias comes from the framework rather than a
    tsconfig: Nuxt generates its tsconfig into `.nuxt/`, which is a build
    artifact nobody commits. So walk up to the nearest project marker and try
    that directory, its `app/` (Nuxt 4) and its `src/` (Vite), then the same
    three at the repo root.
    """
    key = str(importer_dir)
    cached = _JS_ROOTS_CACHE.get(key)
    if cached is not None:
        return cached

    project = None
    current = importer_dir
    while True:
        if any((current / marker).is_file() for marker in _JS_PROJECT_MARKERS):
            project = current
            break
        if current == repo_root or current.parent == current:
            break
        current = current.parent

    candidates: list[Path] = []
    for base in (project, repo_root):
        if base is None:
            continue
        candidates.extend([base / "app", base / "src", base])

    seen: set[str] = set()
    ordered: list[Path] = []
    for cand in candidates:
        text = str(cand)
        if text in seen or not cand.is_dir():
            continue
        seen.add(text)
        ordered.append(cand)

    result = tuple(ordered)
    _JS_ROOTS_CACHE[key] = result
    return result


@lru_cache(maxsize=16)
def _repo_folders(root: Path, _mtimes: tuple[int, ...]) -> tuple[Path, ...]:
    from cgh.core.config import load_config, resolve_include_dirs

    try:
        extra = [root / str(folder) for folder in load_config(root).extra_dirs]
        extra += resolve_include_dirs(root)
        return (root, *(folder.resolve() for folder in extra))
    except (OSError, ValueError, TypeError):
        return (root,)


def repo_folders(repo_root: Path) -> tuple[Path, ...]:
    """The folders cgh indexes for a repo: its root, then the extra_dirs and
    include_dirs of the config."""
    from cgh.core.config import CONFIG_FILE, global_config_path, state_dir_for

    mtimes = []
    for config in (state_dir_for(repo_root) / CONFIG_FILE, global_config_path()):
        try:
            mtimes.append(Path(config).stat().st_mtime_ns)
        except OSError:
            mtimes.append(0)
    return _repo_folders(repo_root.resolve(), tuple(mtimes))


def within(path: Path, folders: tuple[Path, ...]) -> bool:
    """Whether ``path`` is in one of ``folders``, once its links are followed."""
    path = path.resolve()
    return any(path.is_relative_to(folder) for folder in folders)


def _resolve_target_with_exts(target: Path, folders: tuple[Path, ...]) -> Path | None:
    """Given a bare path, try common JS/TS extensions, then a directory's index
    file or the "main" of its package.json (``require('..')`` in the tests of a
    package). That file is read, and followed, inside ``folders`` only."""
    if os.path.isfile(target):
        return target
    with_ext = [target.with_name(target.name + ext) for ext in _JS_TS_EXTS]
    if target.suffix in (".js", ".jsx", ".mjs", ".cjs"):
        # `./a.js` in TypeScript names the file a.ts compiles to.
        with_ext += [target.with_suffix(ext) for ext in _JS_TS_EXTS]
    if target.name and (hit := _try_paths(with_ext)):
        return hit
    if not os.path.isdir(target):
        return None
    if hit := _try_paths([target / idx for idx in _JS_TS_INDEX]):
        return hit
    if not within(target, folders):
        return None
    from cgh.imports.workspaces import _read_json

    main = _read_json(target / "package.json").get("main")
    if not isinstance(main, str) or not main:
        return None
    entry = (target / main).resolve()
    if not within(entry, folders):
        return None
    return _try_paths([entry, *(Path(f"{entry}{ext}") for ext in _JS_TS_EXTS)])


def resolve_js_ts(
    source_module: str, importer_path: Path, repo_root: Path
) -> Path | None:
    """
    Resolve a JavaScript / TypeScript import target to a file path.

    Layered resolution:
      1. Relative paths (``"./foo"``, ``"../utils/bar"``)
      2. Absolute paths from the repo root (``"/src/utils"``)
      3. tsconfig.json compilerOptions.paths aliases (``"@/utils"``)
      4. the ``~/`` and ``@/`` framework convention (Nuxt, Vite)
      5. workspace packages (npm, pnpm, yarn)

    A file outside of the repo and of its configured extra directories is
    skipped, whichever layer found it.

    Bare specifiers (``"react"``, ``"h3"``, ``"node:crypto"``) return None:
    they are third-party deps, not user code.
    """
    folder = os.path.dirname(os.path.realpath(importer_path))
    return once(
        ("js", source_module, folder, str(repo_root)),
        lambda: _resolve_js_ts(source_module, importer_path, repo_root),
    )


def _resolve_js_ts(
    source_module: str, importer_path: Path, repo_root: Path
) -> Path | None:
    folders = repo_folders(repo_root)
    for hit in _js_ts_files(source_module, importer_path, repo_root, folders):
        if within(hit, folders):
            return hit
    return None


def _js_ts_files(
    source_module: str, importer_path: Path, repo_root: Path, folders: tuple[Path, ...]
) -> Iterator[Path]:
    """The files each layer of resolve_js_ts finds, in order."""
    if not source_module:
        return

    importer = importer_path.resolve()
    importer_dir = importer.parent

    root = repo_root.resolve()

    # 1. Relative, anchor at the importer's directory.
    if source_module.startswith("."):
        target = (importer_dir / source_module).resolve()
        if hit := _resolve_target_with_exts(target, folders):
            yield hit
        return

    # 2. Absolute-from-root: '/src/utils' → repo_root + 'src/utils'
    if source_module.startswith("/"):
        target = (root / source_module.lstrip("/")).resolve()
        if hit := _resolve_target_with_exts(target, folders):
            yield hit
        return

    # 3. tsconfig path alias
    from cgh.imports.tsconfig import resolve_alias

    for cand in resolve_alias(source_module, importer_dir):
        if hit := _resolve_target_with_exts(cand, folders):
            yield hit

    # 4. Framework convention: `~/x` and `@/x` address the app source root in
    # Nuxt and Vite. `@scope/pkg` is a package, not an alias, so the second
    # character has to be a slash.
    if source_module[:2] in ("~/", "@/"):
        rest = source_module[2:]
        for base in _js_source_roots(importer_dir, root):
            if hit := _resolve_target_with_exts(base / rest, folders):
                yield hit

    # 5. Workspace package (npm / pnpm / yarn). Imports of the form
    # `@scope/pkg` or `bare-pkg/subpath` resolve to the package's entry
    # point or the named subpath inside the workspace directory.
    from cgh.imports.workspaces import resolve_workspace_import

    for cand in resolve_workspace_import(source_module, importer_dir, folders):
        if hit := _resolve_target_with_exts(cand, folders):
            yield hit


# Languages with a resolver behind them. Everything else parses its imports
# and then drops them here, which is why a Go or Terraform repo shows zero
# import edges: not a missing edge, a missing resolver.
# Source roots per importer directory, for Java's package-to-path mapping.
_JAVA_ROOTS_CACHE: dict[str, tuple[Path, ...]] = {}

# Directory names that end a Java source root. A package path is written
# against one of these, never against the repo root of a Maven or Gradle
# project, and a multi-module build has one per module.
_JAVA_ROOT_SUFFIXES = (
    ("src", "main", "java"),
    ("src", "test", "java"),
    ("src", "main", "kotlin"),
    ("src",),
)


def _java_source_roots(importer_dir: Path, repo_root: Path) -> tuple[Path, ...]:
    """Directories a Java package path may be written against.

    A package maps to a directory chain, so the root is whichever ancestor
    of the importer ends the conventional prefix: `src/main/java` for a
    Maven or Gradle module, `src/test/java` for its tests, plain `src/` for
    a flat project. A multi-module build has one per module, which is why
    the walk starts at the importer and climbs rather than guessing from
    the repo root.
    """
    key = str(importer_dir)
    cached = _JAVA_ROOTS_CACHE.get(key)
    if cached is not None:
        return cached

    roots: list[Path] = []
    walker = importer_dir
    while True:
        for suffix in _JAVA_ROOT_SUFFIXES:
            if walker.parts[-len(suffix) :] == suffix:
                roots.append(walker)
                break
        if walker == repo_root or walker.parent == walker:
            break
        walker = walker.parent
    roots.append(repo_root)

    seen: set[str] = set()
    ordered: list[Path] = []
    for root in roots:
        marker = str(root)
        if marker not in seen:
            seen.add(marker)
            ordered.append(root)
    result = tuple(ordered)
    _JAVA_ROOTS_CACHE[key] = result
    return result


def resolve_java(
    source_module: str, importer_path: Path, repo_root: Path
) -> Path | None:
    """Resolve a Java import to the file that declares it.

    ``source_module`` is the dotted path tree-sitter hands back for an
    import declaration: `com.google.gson.TypeAdapter` for a plain import,
    `com.google.gson.TypeAdapter.read` for a static member import, and
    `com.google.gson` for a wildcard, because the asterisk is a separate
    node. Trailing segments are dropped one at a time, so a static import
    and a nested class both land on the file that holds the outer type,
    and a wildcard resolves to nothing rather than to a wrong file.
    """
    if not source_module:
        return None

    importer = importer_path.resolve()
    parts = [p for p in source_module.split(".") if p]
    if not parts:
        return None

    for base in _java_source_roots(importer.parent, repo_root.resolve()):
        candidate = list(parts)
        while candidate:
            target_dir = base.joinpath(*candidate[:-1]) if len(candidate) > 1 else base
            hit = _try_paths([target_dir / f"{candidate[-1]}.java"])
            if hit:
                return hit
            candidate.pop()
    return None


# Go: an import is a package directory addressed by the module path from
# go.mod, not a file. The edge has to point at a file, so the package's
# representative source is used.
_GO_MODULE_CACHE: dict[str, tuple[str | None, tuple[tuple[str, Path], ...]]] = {}
_GO_WORK_CACHE: dict[str, tuple[Path, ...]] = {}


def _go_mod(folder: Path) -> tuple[str | None, tuple[tuple[str, Path], ...]]:
    """(module path, local replaces) of the go.mod in ``folder``."""
    key = str(folder)
    if key in _GO_MODULE_CACHE:
        return _GO_MODULE_CACHE[key]
    module = None
    replaces: list[tuple[str, Path]] = []
    try:
        text = (folder / "go.mod").read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    for line in text.splitlines():
        words = line.split("//", 1)[0].removeprefix("replace ").split()
        if len(words) == 2 and words[0] == "module":
            module = words[1].strip('"')
        elif "=>" in words and words[-1].startswith("."):
            replaces.append((words[0], Path(os.path.normpath(folder / words[-1]))))
    _GO_MODULE_CACHE[key] = (module, tuple(replaces))
    return _GO_MODULE_CACHE[key]


def _go_work(root: Path) -> tuple[Path, ...]:
    """The module directories a go.work at the repo root lists."""
    key = str(root)
    if key not in _GO_WORK_CACHE:
        try:
            text = (root / "go.work").read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        words = (
            line.split("//", 1)[0].removeprefix("use ") for line in text.splitlines()
        )
        _GO_WORK_CACHE[key] = tuple(
            Path(os.path.normpath(root / w.strip()))
            for w in words
            if w.strip().startswith(".")
        )
    return _GO_WORK_CACHE[key]


def go_modules(folder: Path, root: Path) -> list[tuple[str, Path]]:
    """(module path, directory) of the modules a file of ``folder`` can import
    from this repo: the one it is in, those above, those go.work lists, and
    those a replace directive points to. A directory outside ``root`` is left
    out, links followed: the graph holds the files of the repo only."""

    def inside(d: Path) -> bool:
        return d.resolve().is_relative_to(root)

    found: dict[str, Path] = {}
    for d in filter(inside, (folder, *folder.parents, *_go_work(root))):
        module, replaces = _go_mod(d)
        for name, where in ((module, d), *replaces):
            if name and inside(where):
                found.setdefault(name, where)
    return sorted(found.items(), key=lambda m: -len(m[0]))


def _go_package_file(pkg_dir: Path) -> Path | None:
    """One file standing for a package directory, tests last."""
    if not os.path.isdir(pkg_dir):
        return None
    named = pkg_dir / f"{pkg_dir.name}.go"
    if os.path.isfile(named):
        return named.resolve()
    sources = sorted(f for f in pkg_dir.glob("*.go") if not f.name.endswith("_test.go"))
    if sources:
        return sources[0].resolve()
    return None


# During a scan, the Go packages already looked up: (module, importer's folder,
# root) -> file. Every file of a package imports the same few others, and the
# files of the repo are not expected to move while it is read.
_FOUND: ContextVar[dict[tuple[str, ...], Any] | None] = ContextVar(
    "go_found", default=None
)


@contextmanager
def imports_looked_up_once() -> Iterator[None]:
    """Remember for the length of a scan where each import leads."""
    token = _FOUND.set({})
    try:
        yield
    finally:
        _FOUND.reset(token)


def once(key: tuple[str, ...], look: Callable[[], T]) -> T:
    """What ``look`` answers, asked once for ``key`` in a scan."""
    found = _FOUND.get()
    if found is None:
        return look()
    if key not in found:
        found[key] = look()
    return found[key]


def resolve_go(source_module: str, importer_path: Path, repo_root: Path) -> Path | None:
    """Resolve a Go import to a file of this repo; see _resolve_go."""
    folder = os.path.dirname(os.path.realpath(importer_path))
    return once(
        ("go", source_module, folder, str(repo_root)),
        lambda: _resolve_go(source_module, importer_path, repo_root),
    )


def _resolve_go(
    source_module: str, importer_path: Path, repo_root: Path
) -> Path | None:
    """Resolve a Go import to a file of this repo.

    Only the packages of the repo's modules resolve: an import is `<module>/<dir>`,
    so anything not carrying the go.mod module prefix is the standard
    library or a dependency and is refused rather than guessed at.
    """
    if not source_module:
        return None
    root = repo_root.resolve()
    for module, where in go_modules(importer_path.resolve().parent, root):
        if source_module != module and not source_module.startswith(module + "/"):
            continue
        rel = source_module[len(module) + 1 :].strip("/")
        found = _go_package_file(where.joinpath(*rel.split("/")) if rel else where)
        return found if found and found.is_relative_to(root) else None
    return None


# Rust: a use path addresses a module, which is a file or a directory with
# mod.rs. `mod` declarations are what actually wire files together, and the
# parser does not emit those yet, so only `use` paths resolve here.
_RUST_ROOTS_CACHE: dict[str, tuple[Path, ...]] = {}


def _rust_crate_roots(importer_dir: Path, repo_root: Path) -> tuple[Path, ...]:
    """Crate source roots above the importer, nearest first."""
    key = str(importer_dir)
    cached = _RUST_ROOTS_CACHE.get(key)
    if cached is not None:
        return cached
    roots: list[Path] = []
    walker = importer_dir
    while True:
        if walker.name == "src":
            roots.append(walker)
        if walker == repo_root or walker.parent == walker:
            break
        walker = walker.parent
    roots.append(repo_root / "src")
    roots.append(repo_root)
    seen: set[str] = set()
    ordered = []
    for r in roots:
        if str(r) not in seen:
            seen.add(str(r))
            ordered.append(r)
    result = tuple(ordered)
    _RUST_ROOTS_CACHE[key] = result
    return result


def _rust_module_file(base: Path, parts: list[str]) -> Path | None:
    """The file holding a module path, trailing item names dropped.

    A use path names a module and then an item inside it, and a grouped
    import expands to one path per item, so `crate::escape::escape_os` has
    to fall back to `escape.rs`. Dropping from the right stops at the first
    file that exists, which is the module that actually holds the item.
    """
    candidate = list(parts)
    while candidate:
        target = base.joinpath(*candidate)
        hit = _try_paths([target.with_suffix(".rs"), target / "mod.rs"])
        if hit:
            return hit
        candidate.pop()
    return None


def _rust_self_dir(importer: Path) -> Path:
    """The directory holding a Rust module's children.

    A crate root and a `mod.rs` own the directory they sit in, so their
    submodules are siblings. Every other file owns a directory named after
    it: `src/foo.rs` declaring `mod bar;` means `src/foo/bar.rs`, never
    `src/bar.rs`. Getting this wrong points a whole module tree one level
    too high.

    Crate roots are not only `lib.rs` and `main.rs`. Cargo compiles every
    file sitting directly in `tests/`, `benches/` and `examples/`, and in
    `src/bin/`, as its own crate, so those are roots too and their modules
    are siblings as well.
    """
    if importer.stem in ("lib", "main", "mod"):
        return importer.parent
    if importer.parent.name in ("tests", "benches", "examples", "bin"):
        return importer.parent
    return importer.parent / importer.stem


def resolve_rust(
    source_module: str, importer_path: Path, repo_root: Path
) -> Path | None:
    """Resolve a Rust `use` path to the file holding that module.

    The parser hands back the raw text of the use tree, so a grouped import
    arrives as `crate::a::{b, c}` and an alias as `serde::Serialize as S`.
    Both are cut back to the path before resolving. `crate::` starts at the
    crate root, `self::` and `super::` walk from the importing file, and a
    bare path is tried against the crate root before being refused, which
    is what keeps external crates out of the graph.
    """
    if not source_module:
        return None
    head = source_module.split("{")[0].split(" as ")[0].strip()
    parts = [p for p in head.split("::") if p and p != "*"]
    if not parts:
        return None

    importer = importer_path.resolve()
    importer_dir = importer.parent
    root = repo_root.resolve()

    if parts[0] in ("self", "super"):
        base = _rust_self_dir(importer)
        rest = parts[:]
        while rest and rest[0] in ("self", "super"):
            if rest[0] == "super":
                base = base.parent
            rest = rest[1:]
        return _rust_module_file(base, rest) if rest else None

    if parts[0] == "crate":
        rest = parts[1:]
        for base in _rust_crate_roots(importer_dir, root):
            if hit := _rust_module_file(base, rest):
                return hit
        return None

    # A bare path is only ours when a matching module exists; otherwise it
    # is an external crate and must not produce an edge.
    for base in _rust_crate_roots(importer_dir, root):
        if hit := _rust_module_file(base, parts):
            return hit
    return None


RESOLVABLE_LANGS = frozenset(
    {"python", "typescript", "tsx", "javascript", "vue", "java", "go", "rust"}
)


def resolve_import(
    lang: str,
    source_module: str,
    importer_path: str | Path,
    repo_root: str | Path,
) -> Path | None:
    """
    Resolve any supported language's import to a file path.

    Returns None when the import can't be resolved, that's the common
    case (third-party deps, virtual env imports, missing files). Callers
    should skip the IMPORTS edge silently for those.
    """
    importer = Path(importer_path)
    root = Path(repo_root)

    if lang == "python":
        return resolve_python(source_module, importer, root)
    if lang in ("typescript", "tsx", "javascript", "vue"):
        return resolve_js_ts(source_module, importer, root)
    if lang == "java":
        return resolve_java(source_module, importer, root)
    if lang == "go":
        return resolve_go(source_module, importer, root)
    if lang == "rust":
        return resolve_rust(source_module, importer, root)
    return None
