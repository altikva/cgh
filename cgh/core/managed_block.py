# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Add, replace or remove the block cgh keeps in a file a person
#              owns (AGENTS.md, CLAUDE.md, .bobignore), without decoding the
#              file: its encoding, line endings and mode are not cgh's.

from __future__ import annotations

import errno
import os
import re
import secrets
import sys
from pathlib import Path
from typing import Literal

from cgh.core.utils import naming_path

Outcome = Literal["written", "unchanged", "absent", "skipped"]

# Files edit_block skipped, for the closing line of the command that ran it.
left_alone: list[str] = []

_BOM = b"\xef\xbb\xbf"
_WIDE_BOMS = (b"\xff\xfe", b"\xfe\xff")


class _Skip(Exception):
    """Why a file is left as it is."""


def edit_block(
    path: Path,
    start: str,
    end: str,
    block: str | None,
    *,
    within: Path,
    header: str = "",
    add: bool = True,
    newline: str | None = None,
) -> Outcome:
    """Make ``block`` the only cgh block between the ``start`` and ``end``
    marks of ``path``, or remove that block when ``block`` is None. ``block``
    holds both marks, each alone on its line, and ends with a newline.

    Bytes outside the block never change. An existing block is replaced where
    it is. A new one goes at the end, after one blank line, which stays when
    the block is removed. It takes the most frequent line ending of the file,
    or ``newline`` when given: a shell only reads a line feed.
    A missing file is created with ``header`` first; a ``header`` that is a
    "#!" line also goes on top of a script without one when the block is
    added, since Windows cannot run it otherwise. With ``add`` False, only a
    block already there is replaced: none is added, no file is created. The
    file keeps its mode, and a link stays a link: its target is edited.

    Returns "written", "unchanged" (nothing to do, nothing written), "absent"
    (no block to remove or replace) or "skipped". A file is skipped, named on
    stderr and added to ``left_alone`` when it resolves outside ``within``, is
    a link that loops, is UTF-16 or UTF-32, holds anything but one pair of
    marks, or changed during the edit. A read or write that fails raises
    OSError and leaves the original intact."""
    # Not Path.resolve(): on a link that loops it raises RuntimeError or not,
    # depending on the Python version.
    target = Path(os.path.realpath(path))
    add = add and block is not None
    try:
        if target.is_symlink():
            raise _Skip("it is a link that leads back to itself")
        if not target.is_relative_to(os.path.realpath(within)):
            raise _Skip("it is a link to a file outside the project")
        old = target.read_bytes() if target.exists() else None
        if old is None and not add:
            return "absent"
        base = header.encode() if old is None else old
        eol = newline.encode() if newline else None
        new = _splice(base, start, end, block, header if add else None, eol)
        if new is None:
            return "absent"
        if new == old:
            return "unchanged"
        with naming_path(target):
            _replace(target, old, new)
    except _Skip as why:
        shown = str(path) if target == path.absolute() else f"{path} ({target})"
        leave_alone(shown, str(why))
        return "skipped"
    return "written"


def leave_alone(shown: str, why: str) -> None:
    """Name on stderr a file cgh does not touch, and keep it for the closing
    line of the command."""
    if shown not in left_alone:
        left_alone.append(shown)
    print(f"cgh: left {shown} as it was: {why}", file=sys.stderr)


def why_no_text(data: bytes) -> str:
    """Why cgh cannot add bytes of text to ``data``, "" when it can."""
    if b"\0" in data or data.startswith(_WIDE_BOMS):
        return "it is not in an encoding cgh can add text to (UTF-16?)"
    return ""


def _splice(
    data: bytes,
    start: str,
    end: str,
    block: str | None,
    header: str | None,
    newline: bytes | None,
) -> bytes | None:
    """``data`` with its block set to ``block``; None when it holds no block
    and none is to be added (``header`` is None). ``newline`` is the line
    ending of the block, that of ``data`` when None."""
    if why := why_no_text(data):
        raise _Skip(why)
    span = _span(data, start, end)
    if span is None:
        if block is None or header is None:
            return None
        newline = newline or line_ending(data)
        if header.startswith("#!") and not data.startswith(b"#!"):
            data = header.encode().replace(b"\n", newline) + data
        tail = data.removeprefix(_BOM).replace(b"\r\n", b"\n").replace(b"\r", b"\n")
        missing = 0 if not tail or tail.endswith(b"\n\n") else 2 - tail.endswith(b"\n")
        return data + newline * missing + block.encode().replace(b"\n", newline)
    before, after = data[: span[0]], data[span[1] :]
    around = before + after
    newline = newline or line_ending(around if re.search(rb"[\r\n]", around) else data)
    return before + (block or "").encode().replace(b"\n", newline) + after


def read_block(data: bytes, start: str, end: str) -> bytes | None:
    """The block ``edit_block`` would replace in ``data``, marks included, or
    None without one. ValueError when the marks are not exactly one pair."""
    try:
        span = _span(data, start, end)
    except _Skip as why:
        raise ValueError(str(why)) from None
    return None if span is None else data[span[0] : span[1]]


def _span(data: bytes, start: str, end: str) -> tuple[int, int] | None:
    """Where the block of ``data`` begins and ends, None without any mark."""
    starts, ends = _marks(data, start), _marks(data, end)
    if not starts and not ends:
        return None
    if len(starts) != 1 or len(ends) != 1 or starts[0].start() > ends[0].start():
        raise _Skip(f"it does not hold exactly one pair of {start} and {end}")
    return starts[0].start(), ends[0].end()


def replace_file(target: Path, old: bytes, new: bytes) -> bool:
    """Swap ``target`` for a file holding ``new`` in the line endings of
    ``old``, with the same mode. False, and nothing written, when it no longer
    holds ``old``."""
    try:
        with naming_path(target):
            _replace(target, old, new.replace(b"\n", line_ending(old)))
    except _Skip:
        return False
    return True


def swap_file(path: Path, old: bytes | None, new: bytes) -> str:
    """Swap ``path`` for a file holding exactly ``new``, with the same mode. A
    link stays a link: its target is swapped, or created. Returns "" when
    done, else why the file was left as it was: it no longer holds ``old``
    (None: it did not exist), or it is a link that loops."""
    target = Path(os.path.realpath(path))
    if target.is_symlink():
        return "it is a link that leads back to itself"
    try:
        with naming_path(target):
            _replace(target, old, new)
    except _Skip as why:
        return str(why)
    return ""


def _marks(data: bytes, mark: str) -> list[re.Match[bytes]]:
    """The lines of ``data`` that hold ``mark`` alone, line ending included."""
    # Searched for by its bytes first: a regular expression that tries every
    # position took most of the time of a session start.
    text, found = mark.encode(), []
    line = re.compile(rb"[ \t]*%b[ \t]*(?:\r\n|\r|\n|\Z)" % re.escape(text))
    at = data.find(text)
    while at != -1:
        before = data[:at].rstrip(b" \t")
        if not before or before.endswith((b"\n", b"\r", _BOM)):
            match = line.match(data, len(before))
            if match:
                found.append(match)
        at = data.find(text, at + len(text))
    return found


def line_ending(data: bytes) -> bytes:
    """The most frequent line ending of ``data``, a line feed on a tie."""
    crlf = data.count(b"\r\n")
    counts = {
        b"\n": data.count(b"\n") - crlf,
        b"\r\n": crlf,
        b"\r": data.count(b"\r") - crlf,
    }
    return max(counts, key=lambda newline: counts[newline])


def _replace(target: Path, old: bytes | None, new: bytes) -> None:
    """Swap ``target`` for a file holding ``new``, unless it no longer holds
    ``old`` (None: it did not exist)."""
    if old is not None and not os.access(target, os.W_OK):
        # The swap only needs the directory: respect a read-only file.
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(target))
    staged = target.with_name(f".{target.name}.{secrets.token_hex(4)}.tmp")
    # A copy of a private file must not be readable by others, even while it is
    # written: it starts with the owner's rights only. A new file gets what the
    # umask leaves, as open() does.
    mode = 0o666 if old is None else target.stat().st_mode & 0o600
    try:
        with open(staged, "xb", opener=lambda *a: os.open(*a, mode)) as fh:
            fh.write(new)
        if old is not None:
            os.chmod(staged, target.stat().st_mode & 0o7777)
        if (target.read_bytes() if target.exists() else None) != old:
            raise _Skip("it changed while cgh was editing it")
        os.replace(staged, target)
    finally:
        staged.unlink(missing_ok=True)
