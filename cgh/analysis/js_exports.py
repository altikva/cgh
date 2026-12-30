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


def exported_function(path: str, root: Path | None) -> tuple[str, str] | None:
    """(file, name) of what the module ``path`` exports as itself, through the
    modules that only pass on another one. None when it names no function."""
    from cgh.analysis.call_rules import EXTERNAL, Modules

    for _ in range(_MAX_HOPS):
        if not path.endswith(_SUFFIXES):
            return None
        try:
            st = os.stat(path)
        except OSError:
            return None
        module, name = _export(path, st.st_mtime_ns, st.st_size)
        if not module:
            return (path, name) if name else None
        path = Modules(FileIndex(path=path, lang="javascript"), root).lookup(module)
        if path in ("", EXTERNAL):
            return None
    return None
