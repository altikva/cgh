# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-04-12
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Shared utility functions: single source of truth.

from __future__ import annotations

import re
import sys
import time
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


def resolve_signals(*names: str) -> list:
    """Return the signals from ``names`` that exist on this platform.

    SIGHUP and other POSIX signals are absent on Windows. Referencing
    ``signal.SIGHUP`` directly there raises AttributeError, which would
    crash `cgh serve` on startup, so resolve by name and skip what is
    missing.
    """
    import signal as _signal

    found = []
    for name in names:
        sig = getattr(_signal, name, None)
        if sig is not None:
            found.append(sig)
    return found


def ensure_dir(path: Path, attempts: int = 5) -> None:
    """mkdir -p that tolerates network/WebDAV drives.

    On a WebDAV mount (``net use Z: \\\\localhost@port\\DavWWWRoot``) the
    redirector can answer ERROR_ALREADY_EXISTS to mkdir while its stat
    cache still says the directory is absent, so pathlib's own
    ``exist_ok`` check (``is_dir()``) fails and FileExistsError escapes.
    Re-check a few times before giving up; a real file in the way still
    raises.
    """
    for i in range(attempts):
        try:
            path.mkdir(parents=True, exist_ok=True)
            return
        except FileExistsError:
            if path.is_dir():
                return
            if i == attempts - 1:
                raise
            time.sleep(0.05 * (2**i))


def rows(result) -> list[dict]:
    """Convert a graph query result to a list of dicts.

    Stays resilient (returns whatever rows were read) but no longer fails
    silently: an unexpected error here used to masquerade as an empty result
    and hide query bugs, so it is logged to stderr.
    """
    out: list[dict] = []
    try:
        col_names = result.get_column_names()
        while result.has_next():
            row = result.get_next()
            out.append(dict(zip(col_names, row, strict=False)))
    except Exception as exc:
        print(f"[cgh] warning: rows() failed: {exc}", file=sys.stderr)
    return out


def short_path(path: str, root: str | Path) -> str:
    """Shorten an absolute path to be relative to *root*."""
    try:
        return str(Path(path).relative_to(root))
    except ValueError:
        return path


def normalize_identifier(text: str) -> str:
    """NFKC-normalize an identifier so visually-identical forms collapse.

    Composed (``é`` = U+00E9) and decomposed (``é`` = e + combining
    acute) representations of the same character become byte-identical.
    Fullwidth ``Ｆｏｏ`` collapses to ASCII ``Foo``. Critical for repos
    with non-ASCII identifiers (CJK, accented Latin, Cyrillic, etc.) so
    the graph doesn't fork a single symbol into two nodes.

    Whitespace is preserved (callers strip it as needed); only Unicode
    canonical compatibility composition is applied.
    """
    if not text:
        return text
    return unicodedata.normalize("NFKC", text)


def safe_id(name: str) -> str:
    """Make a string safe for use as a Mermaid node ID."""
    return (
        name.replace("/", "_")
        .replace(".", "_")
        .replace("-", "_")
        .replace(" ", "_")
        .replace("(", "")
        .replace(")", "")
        .replace("'", "")
        .replace('"', "")
        .replace("`", "")
        .replace(":", "_")
        .replace(",", "")[:60]
    )


def lang_color(suffix: str) -> str:
    """Return a Rich color name for a file extension."""
    return {
        ".py": "green",
        ".ts": "blue",
        ".tsx": "blue",
        ".js": "yellow",
        ".mjs": "yellow",
        ".tf": "magenta",
        ".md": "cyan",
        ".mdx": "cyan",
    }.get(suffix, "white")


def ro_sqlite_uri(db_path: str | Path) -> str:
    """Build a read-only SQLite ``file:`` URI that is valid on every platform.

    A naive ``f"file:{path}?mode=ro"`` breaks on Windows: backslashes are
    literal filename characters in a file URI and a bare ``C:\\...`` is not a
    valid URI path, so the open fails. ``pathname2url`` produces the correct
    ``/C:/...`` form and percent-encodes special characters.
    """
    from urllib.request import pathname2url

    return "file:" + pathname2url(str(db_path)) + "?mode=ro"


def quiet_subprocess_kwargs() -> dict:
    """Keyword arguments that stop a child process from opening a console
    window on Windows. A detached owner has no console of its own, so
    every git.exe it spawns otherwise gets a fresh flashing conhost
    (one per watcher poll on a busy repo). No-op on other platforms.
    """
    import os as _os

    if _os.name == "nt":
        import subprocess as _sp

        return {"creationflags": getattr(_sp, "CREATE_NO_WINDOW", 0)}
    return {}


def is_loopback_url(url: str) -> bool:
    """True only when the URL's host is unambiguously this machine:
    ``localhost``, 127.0.0.0/8 or ``::1``. Egress classification builds
    on this ("local backend" claims must be earned by the URL, not by a
    class attribute), so anything unparsable is NOT loopback: the
    decision fails closed."""
    from urllib.parse import urlsplit

    try:
        host = urlsplit(url if "//" in url else f"//{url}").hostname or ""
    except ValueError:
        return False
    if host.lower() == "localhost":
        return True
    import ipaddress

    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


_SQL_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def checked_identifier(name: str) -> str:
    """Allow-list gate for identifiers interpolated into SQL/Cypher
    (field names, order_by entries). Values are always parameterized;
    identifiers cannot be, so anything not identifier-shaped raises
    before it reaches a query string, even though today's callers pass
    constants (defense in depth, per the audit)."""
    if not isinstance(name, str) or not _SQL_IDENT_RE.match(name):
        from cgh.errors import BackendError

        raise BackendError(f"invalid identifier in query: {name!r}")
    return name


def chunks(items: list, size: int = 500) -> list[list]:
    """Split ``items`` into lists of at most ``size``, so an IN (...) or a
    multi-row VALUES stays under the backend's bound-parameter limit."""
    return [items[i : i + size] for i in range(0, len(items), size)]


@contextmanager
def naming_path(path: Path) -> Iterator[None]:
    """Name ``path`` on an OSError that carries no file name: a write that
    fails once the file is open (disk full) reports only the reason."""
    try:
        yield
    except OSError as exc:
        if exc.filename is None:
            exc.filename = str(path)
        raise


def write_json_file(path: Path, data: object) -> None:
    """Write a JSON config file a person also edits (.claude/settings.json,
    .mcp.json and the like): two-space indent, key order kept, UTF-8 with
    non-ASCII text left as is, so accented letters or emoji in the user's
    own entries do not turn into `\\uXXXX` escapes."""
    import json

    with naming_path(path):
        path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
