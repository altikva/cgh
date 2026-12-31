# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Read and write a TOML config a person owns (Codex config.toml).
#              TOMLFile of tomlkit writes in place, so a write cut short loses
#              the end of the file: this keeps its rule for line endings and
#              swaps the file instead.

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from cgh.core.managed_block import swap_file

if TYPE_CHECKING:
    from tomlkit import TOMLDocument


class NotEditable(Exception):
    """Why a config is left as it is. Never quotes the file."""


def parse_config(data: bytes) -> TOMLDocument:
    """The document in ``data``. NotEditable when cgh cannot edit it."""
    import tomlkit
    from tomlkit.exceptions import ParseError, TOMLKitError

    if data.startswith(b"\xef\xbb\xbf"):
        raise NotEditable("it starts with a UTF-8 byte order mark")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise NotEditable("it is not in UTF-8, the encoding of TOML") from None
    if _newline(data) == "\r\n":
        text = text.replace("\r\n", "\n")
    try:
        return tomlkit.parse(text)
    except TOMLKitError as exc:
        # Not the message of tomlkit: it can quote the file. Only a ParseError
        # has a position, a key given twice in an inline table raises another
        # error.
        why = "it is not valid TOML"
        if isinstance(exc, ParseError):
            why += f" (line {exc.line}, column {exc.col})"
        raise NotEditable(why) from None


def reads_back(doc: TOMLDocument) -> bool:
    """Whether ``doc``, once written, holds the same data."""
    import tomlkit
    from tomlkit.exceptions import TOMLKitError

    try:
        return tomlkit.parse(tomlkit.dumps(doc)).unwrap() == doc.unwrap()
    except TOMLKitError:
        return False


def write_config(path: Path, old: bytes | None, doc: TOMLDocument) -> None:
    """Swap ``path`` for a file holding ``doc``, in the line endings of
    ``old``, the bytes ``doc`` was read from (None: there was no file).
    NotEditable when the file no longer holds ``old``."""
    import tomlkit

    text = tomlkit.dumps(doc)
    if newline := _newline(old or b""):
        text = text.replace("\r\n", "\n").replace("\n", newline)
    if why := swap_file(path, old, text.encode("utf-8")):
        raise NotEditable(why)


def _newline(data: bytes) -> str:
    """The line ending of every line of ``data``, that of the system when it
    has none, "" when they differ: each line then keeps its own."""
    lines, crlf = data.count(b"\n"), data.count(b"\r\n")
    if not lines:
        return os.linesep
    return {lines: "\r\n", 0: "\n"}.get(crlf, "")
