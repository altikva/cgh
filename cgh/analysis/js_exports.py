# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: The function a JS or TS module is, when it exports one as itself:
#              "module.exports = createApplication" or "export default run". A
#              caller gives it a name of its own ("const express = require('..')",
#              then "express()"), so its call site has to be recorded under the
#              name the function is defined with. The files are read from disk,
#              so the answer does not depend on which ones are indexed yet.

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from cgh.parsers.base import FileIndex
from cgh.parsers.typescript import module_export

# How many "module.exports = require(...)" to go through.
_MAX_HOPS = 8
_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")


@lru_cache(maxsize=4096)
def _export(path: str, mtime_ns: int, size: int) -> tuple[str, str]:
    try:
        return module_export(path)
    except (OSError, RecursionError):
        return "", ""


@lru_cache(maxsize=16)
def _size_cap(root: Path, config_mtime_ns: int) -> int:
    from cgh.core.config import load_config

    return load_config(root).max_file_size_kb * 1024


def _readable(path: str, size: int, root: Path) -> bool:
    """Whether ``path`` is in what cgh indexes, and not too large for it."""
    from cgh.core.config import CONFIG_FILE, state_dir_for
    from cgh.imports.resolver import repo_folders, within

    if not within(Path(path), repo_folders(root)):
        return False
    try:
        config = os.stat(state_dir_for(root) / CONFIG_FILE).st_mtime_ns
    except OSError:
        config = 0
    return size <= _size_cap(root, config)


def exported_function(
    path: str, root: Path | None, indexed: bool = False
) -> tuple[str, str] | None:
    """(file, name) of what the module ``path`` exports as itself, through the
    modules that only pass on another one. None when it names no function, and
    when one of them is outside the repo or too large, unless it is ``path``
    itself and it is being ``indexed`` (an extra directory, a forced file)."""
    from cgh.analysis.call_rules import EXTERNAL, Modules

    if root is None:
        return None
    for hop in range(_MAX_HOPS):
        if not path.endswith(_SUFFIXES):
            return None
        try:
            st = os.stat(path)
        except OSError:
            return None
        if not (indexed and hop == 0) and not _readable(path, st.st_size, root):
            return None
        module, name = _export(path, st.st_mtime_ns, st.st_size)
        if not module:
            return (path, name) if name else None
        path = Modules(FileIndex(path=path, lang="javascript"), root).lookup(module)
        if path in ("", EXTERNAL):
            return None
    return None
