# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Takes the table of word pieces out of an ONNX model. In a
#              multilingual model it is 90 % of the file, one row per piece, and
#              a text needs a few rows of it. The model is rewritten in memory
#              to receive those rows as an input, and Table reads them from the
#              file. The numbers are the same ones, so the vectors are too.
#              The protobuf fields are read by hand: the onnx package is not a
#              dependency. The file is never changed.

from __future__ import annotations

import mmap
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

# Field numbers of onnx.proto.
_MODEL_GRAPH = 7
_GRAPH_NODE, _GRAPH_INITIALIZER, _GRAPH_INPUT = 1, 5, 11
_NODE_INPUT, _NODE_OUTPUT, _NODE_TYPE, _NODE_ATTRIBUTE = 1, 2, 4, 5
_TENSOR_DIMS, _TENSOR_TYPE, _TENSOR_NAME, _TENSOR_RAW_DATA = 1, 2, 8, 9
_FLOAT = 1


class UnsupportedModel(ValueError):
    """The model does not look its word pieces up in one table."""


def _varint(data: mmap.mmap, at: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = data[at]
        at += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, at
        shift += 7


def _fields(data: mmap.mmap, at: int, end: int) -> Iterator[tuple[int, int, int, int]]:
    """Each field of a message: number, where it starts, then its value."""
    while at < end:
        start = at
        tag, at = _varint(data, at)
        kind = tag & 7
        value = at
        if kind == 0:
            _, at = _varint(data, at)
        elif kind == 1:
            at += 8
        elif kind == 2:
            size, value = _varint(data, at)
            at = value + size
        elif kind == 5:
            at += 4
        else:
            raise UnsupportedModel("not an ONNX model")
        if at > end:
            raise UnsupportedModel("the ONNX model is cut short")
        yield tag >> 3, start, value, at


def _number(value: int) -> bytes:
    out = bytearray()
    while value > 0x7F:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _message(field: int, content: bytes) -> bytes:
    return _number(field << 3 | 2) + _number(len(content)) + content


def _group(data: mmap.mmap, at: int, end: int) -> dict[int, list[tuple[int, int]]]:
    """Where the values of each field of a message are."""
    found: dict[int, list[tuple[int, int]]] = {}
    for number, _, value, stop in _fields(data, at, end):
        found.setdefault(number, []).append((value, stop))
    return found


class Table:
    """The rows of the table, read from the model file when they are needed."""

    def __init__(self, path: Path, offset: int, rows: int, columns: int) -> None:
        self.rows, self.columns = rows, columns
        self._offset = offset
        self._file = path.open("rb")

    def read(self, numbers: np.ndarray) -> np.ndarray:
        """One row per number, in the shape of numbers."""
        import numpy as np

        wanted, places = np.unique(numbers, return_inverse=True)
        if wanted.size and not 0 <= wanted[0] <= wanted[-1] < self.rows:
            raise IndexError("a word piece the model does not have")
        size = self.columns * 4
        read = bytearray()
        for number in wanted.tolist():
            self._file.seek(self._offset + number * size)
            read += self._file.read(size)
        rows = np.frombuffer(read, "<f4").reshape(-1, self.columns)
        return rows[places.reshape(numbers.shape)]


def split_model(path: Path, ids: str) -> tuple[bytes, str, Table]:
    """The model without its table of word pieces, the name of the input that
    takes the rows instead, and the table. ids is the input that holds the
    numbers of the pieces. Raises UnsupportedModel, or IndexError on a file cut
    short, when the model is not made that way."""
    with (
        path.open("rb") as file,
        mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data,
    ):
        graph = next(
            (f for f in _fields(data, 0, len(data)) if f[0] == _MODEL_GRAPH), None
        )
        if graph is None:
            raise UnsupportedModel("not an ONNX model")
        _, graph_start, graph_value, graph_end = graph
        parts = list(_fields(data, graph_value, graph_end))

        largest = max(
            (p for p in parts if p[0] == _GRAPH_INITIALIZER),
            key=lambda p: p[3] - p[2],
            default=None,
        )
        if largest is None:
            raise UnsupportedModel("no table")
        tensor = _group(data, *largest[2:])
        try:
            [(name, name_end)] = tensor[_TENSOR_NAME]
            [(raw, raw_end)] = tensor[_TENSOR_RAW_DATA]
            [(kind, _)] = tensor[_TENSOR_TYPE]
            rows, columns = _dims(data, tensor[_TENSOR_DIMS])
        except (KeyError, ValueError):
            raise UnsupportedModel("the largest table is not a plain one") from None
        if data[kind] != _FLOAT or raw_end - raw != rows * columns * 4:
            raise UnsupportedModel("the largest table is not a plain one")

        lookup, output = _lookup(data, parts, data[name:name_end], ids.encode())
        gone = (largest[1], lookup)
        content = b"".join(
            data[start:end] for _, start, _, end in parts if start not in gone
        )
        content += _message(_GRAPH_INPUT, _rows_input(output, columns))
        model = data[:graph_start] + _message(_MODEL_GRAPH, content) + data[graph_end:]
    return model, output.decode(), Table(path, raw, rows, columns)


def _dims(data: mmap.mmap, found: list[tuple[int, int]]) -> list[int]:
    """The sizes of a tensor, written one by one or all in one field."""
    dims = []
    for at, end in found:
        # Packed, the field is as long as it says; alone, it is one number.
        while at < end:
            size, at = _varint(data, at)
            dims.append(size)
    return dims


def _lookup(
    data: mmap.mmap, parts: list[tuple[int, int, int, int]], table: bytes, ids: bytes
) -> tuple[int, bytes]:
    """Where the one node that reads the table starts, and its output's name."""
    readers = []
    for number, start, value, end in parts:
        if number != _GRAPH_NODE:
            continue
        node = _group(data, value, end)
        inputs = [data[a:b] for a, b in node.get(_NODE_INPUT, [])]
        if table in inputs:
            readers.append((start, node, inputs))
    if len(readers) != 1:
        raise UnsupportedModel("the table is not used exactly once")
    [(start, node, inputs)] = readers
    # Without an attribute, Gather takes whole rows.
    if (
        inputs != [table, ids]
        or [data[a:b] for a, b in node.get(_NODE_TYPE, [])] != [b"Gather"]
        or _NODE_ATTRIBUTE in node
    ):
        raise UnsupportedModel("the table is not read by word piece")
    [(name, name_end)] = node[_NODE_OUTPUT]
    return start, data[name:name_end]


def _rows_input(name: bytes, columns: int) -> bytes:
    """An input of the graph: float32, texts by pieces by columns."""
    sizes = [_message(2, b"texts"), _message(2, b"pieces"), b"\x08" + _number(columns)]
    shape = b"".join(_message(1, size) for size in sizes)
    tensor = b"\x08" + _number(_FLOAT) + _message(2, shape)
    return _message(1, name) + _message(2, _message(1, tensor))
