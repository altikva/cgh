# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-05-29
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Resolve JS / TS workspace packages (npm, pnpm, yarn) so the
# indexer can wire IMPORTS edges across monorepo boundaries.

from __future__ import annotations

import fnmatch
import json
from pathlib import Path

# Cache the package-name → directory map per workspace root so we don't
# re-walk the workspace globs on every TS file in the same repo.
_WORKSPACE_CACHE: dict[str, dict[str, Path]] = {}
_ROOTS_CACHE: dict[tuple[Path, tuple[Path, ...]], tuple[Path, ...]] = {}


def _read_json(path: Path) -> dict:
    """Best-effort JSON read; returns {} on any failure, and for a file whose
    text is not UTF-8 or whose JSON is not an object."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _find_workspace_root(start_dir: Path) -> Path | None:
    """Walk up from start_dir looking for the nearest workspace marker.

    Returns the directory containing pnpm-workspace.yaml, a package.json
    with a "workspaces" field, or a lerna.json. Returns None if none is
    found before the filesystem root.
    """
    start_dir = start_dir.resolve()
    for d in [start_dir, *start_dir.parents]:
        if (d / "pnpm-workspace.yaml").is_file():
            return d
        if (d / "lerna.json").is_file():
            return d
        pkg = d / "package.json"
        if pkg.is_file():
            data = _read_json(pkg)
            if "workspaces" in data:
                return d
    return None


def _parse_yaml_packages(text: str) -> list[str]:
    """Pull the `packages` glob list out of pnpm-workspace.yaml.

    We avoid a pyyaml dep, pnpm-workspace.yaml is a tiny YAML
    file with a single root key we can scrape with primitive line parsing.
    Handles list form (``packages:\\n  - apps/*``) and flow form
    (``packages: ['apps/*', 'libs/*']``).
    """
    packages: list[str] = []
    in_packages = False
    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if not line or line.lstrip().startswith("#"):
            continue
        stripped = line.lstrip()

        if not in_packages:
            if stripped.startswith("packages:"):
                in_packages = True
                tail = stripped[len("packages:") :].strip()
                if tail.startswith("[") and tail.endswith("]"):
                    inner = tail[1:-1]
                    for tok in inner.split(","):
                        tok = tok.strip().strip("\"'")
                        if tok:
                            packages.append(tok)
                    in_packages = False
            continue

        # Inside the `packages:` block.
        # New top-level key (no leading space) closes the block.
        if not raw_line.startswith((" ", "\t")):
            in_packages = False
            continue
        if stripped.startswith("- "):
            item = stripped[2:].strip()
            # Strip trailing `# comment` if outside a quoted string
            if not item.startswith(('"', "'")):
                hash_pos = item.find("#")
                if hash_pos >= 0:
                    item = item[:hash_pos].strip()
            item = item.strip("\"'")
            if item:
                packages.append(item)
        elif stripped == "-":
            continue
    return packages


def _workspace_globs(root: Path) -> list[str]:
    """Return the workspace glob patterns from whichever marker file exists."""
    pnpm = root / "pnpm-workspace.yaml"
    if pnpm.is_file():
        try:
            return _parse_yaml_packages(pnpm.read_text(encoding="utf-8"))
        except OSError:
            return []

    lerna = root / "lerna.json"
    if lerna.is_file():
        data = _read_json(lerna)
        pkgs = data.get("packages")
        if isinstance(pkgs, list):
            return [p for p in pkgs if isinstance(p, str)]

    pkg = root / "package.json"
    if pkg.is_file():
        data = _read_json(pkg)
        ws = data.get("workspaces")
        if isinstance(ws, list):
            return [p for p in ws if isinstance(p, str)]
        if isinstance(ws, dict):
            # yarn extended form: { "packages": [...], "nohoist": [...] }
            pkgs = ws.get("packages")
            if isinstance(pkgs, list):
                return [p for p in pkgs if isinstance(p, str)]
    return []


def _match_glob_dirs(root: Path, pattern: str) -> list[Path]:
    """Materialize a workspace glob pattern into actual directories.

    Patterns like ``"apps/*"`` resolve via Path.glob; ``"packages/**"``
    also works. Negation patterns (``"!apps/dist"``) are honored.
    """
    if pattern.startswith("!"):
        return []
    matched: list[Path] = []
    try:
        for p in root.glob(pattern):
            if p.is_dir():
                matched.append(p)
    except (OSError, ValueError):
        pass
    return matched


def _build_package_map(root: Path) -> dict[str, Path]:
    """For each workspace package under `root`, return {package_name: package_dir}.

    Reads each candidate's package.json and uses the "name" field as the
    key. Packages with missing or unnamed package.json are skipped.
    """
    globs = _workspace_globs(root)
    excludes = [p[1:] for p in globs if p.startswith("!")]
    includes = [p for p in globs if not p.startswith("!")]

    out: dict[str, Path] = {}
    for pattern in includes:
        for d in _match_glob_dirs(root, pattern):
            # Apply excludes
            rel = d.relative_to(root).as_posix()
            if any(fnmatch.fnmatch(rel, ex) for ex in excludes):
                continue
            pkg_json = d / "package.json"
            if not pkg_json.is_file():
                continue
            data = _read_json(pkg_json)
            name = data.get("name")
            if isinstance(name, str) and name:
                out[name] = d
    return out


def load_packages(start_dir: Path) -> dict[str, Path]:
    """Return the workspace package map for the workspace containing
    `start_dir`. Returns an empty dict when there is no workspace root.
    Memoized per workspace root.
    """
    root = _find_workspace_root(start_dir)
    if root is None:
        return {}
    key = str(root.resolve())
    if key not in _WORKSPACE_CACHE:
        _WORKSPACE_CACHE[key] = _build_package_map(root)
    return _WORKSPACE_CACHE[key]


def _workspace_roots(start_dir: Path, folders: tuple[Path, ...]) -> tuple[Path, ...]:
    """The workspaces ``start_dir`` is in, the nearest first: an example app
    with workspaces of its own still sees the packages of the repo around it.
    With ``folders``, the repo then its extra directories, only those that are
    in one of them or that hold an extra directory."""
    key = (start_dir, folders)
    if key not in _ROOTS_CACHE:
        roots: list[Path] = []
        root = _find_workspace_root(start_dir)
        while root is not None:
            if (
                not folders
                or any(root.is_relative_to(folder) for folder in folders)
                or any(folder.is_relative_to(root) for folder in folders[1:])
            ):
                roots.append(root)
            root = _find_workspace_root(root.parent) if root != root.parent else None
        _ROOTS_CACHE[key] = tuple(roots)
    return _ROOTS_CACHE[key]


def resolve_workspace_import(
    raw_import: str, importer_dir: Path, folders: tuple[Path, ...] = ()
) -> list[Path]:
    """
    If `raw_import` starts with a known workspace package name, return
    candidate file paths inside that package. The caller layers JS/TS
    extension / index-file resolution on top.

    Empty list when no workspace exists or the import doesn't match a
    known package name. ``folders``: see _workspace_roots.
    """
    parts = raw_import.split("/")
    size = 2 if raw_import.startswith("@") else 1
    name, subpath = "/".join(parts[:size]), "/".join(parts[size:])
    for root in _workspace_roots(importer_dir, folders):
        if name in (packages := load_packages(root)):
            return _entry_candidates(packages[name], subpath)
    return []


def _export_targets(value: object) -> list[str]:
    """The files one entry of package.json's "exports" names, whatever the
    conditions around them, those meant for code before the types."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [t for item in value for t in _export_targets(item)]
    if not isinstance(value, dict):
        return []
    keys = sorted(value, key=lambda key: (key == "types", key != "default"))
    return [t for key in keys for t in _export_targets(value[key])]


def _exported(exports: object, subpath: str) -> list[str]:
    """The files "exports" gives for ``subpath`` ("" is the package itself)."""
    if not isinstance(exports, dict) or not any(k.startswith(".") for k in exports):
        return [] if subpath else _export_targets(exports)
    wanted = f"./{subpath}" if subpath else "."
    if wanted in exports:
        return _export_targets(exports[wanted])
    best: tuple[int, list[str]] = (-1, [])
    for pattern, value in exports.items():
        prefix, star, suffix = pattern.partition("*")
        if (
            star
            and len(prefix) > best[0]
            and len(wanted) >= len(prefix) + len(suffix)
            and wanted.startswith(prefix)
            and wanted.endswith(suffix)
        ):
            middle = wanted[len(prefix) : len(wanted) - len(suffix)]
            targets = [t.replace("*", middle) for t in _export_targets(value)]
            best = (len(prefix), targets)
    return best[1]


# Where packages put what they compile; the sources sit in src/ beside it.
_OUTPUT_DIRS = frozenset({"dist", "lib", "build", "out", "es", "esm", "cjs"})


def _sources_of(pkg_dir: Path, target: str) -> list[Path]:
    """A file package.json names, then the source it is compiled from:
    ``dist/adapters/express.mjs`` comes from ``src/adapters/express``."""
    found = [pkg_dir / target]
    parts = [p for p in target.split("/") if p not in ("", ".")]
    if len(parts) > 1 and parts[0] in _OUTPUT_DIRS and ".." not in parts:
        inside = parts[1:]
        while len(inside) > 1 and inside[0] in _OUTPUT_DIRS:  # dist/esm/index.js
            inside = inside[1:]
        name = inside[-1]
        for ending in (".d.ts", ".d.mts", ".d.cts", ".mjs", ".cjs", ".js"):
            if name.endswith(ending):
                name = name[: -len(ending)]
                break
        found.append(pkg_dir.joinpath("src", *inside[:-1], name))
    return found


def _entry_candidates(pkg_dir: Path, subpath: str) -> list[Path]:
    """Compute candidate file paths for `pkg_dir/subpath`.

    What package.json's "exports", "module" and "main" name comes first, each
    followed by the source it is compiled from, since a checkout seldom holds
    the compiled files. A subpath then falls back to that path in the package
    and in its src/, the package itself to the usual index files. The caller
    adds extensions.
    """
    data = _read_json(pkg_dir / "package.json")
    targets = _exported(data.get("exports"), subpath)
    if not subpath:
        named = (data.get("module"), data.get("main"))
        targets = [t for t in named if isinstance(t, str) and t] + targets
    candidates = [path for t in targets for path in _sources_of(pkg_dir, t)]
    if subpath:
        return [*candidates, pkg_dir / subpath, pkg_dir / "src" / subpath]
    return [
        *candidates,
        *(
            pkg_dir / folder / f"index{ext}"
            for folder in ("src", "")
            for ext in (".ts", ".tsx", ".js")
        ),
    ]


def _clear_cache() -> None:
    """Test hook, reset the per-workspace cache."""
    _WORKSPACE_CACHE.clear()
    _ROOTS_CACHE.clear()
