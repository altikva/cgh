# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: The process that holds the multilingual model. It takes about
#              320 MB, and Python never gives all of that back, so the server
#              starts this one when a search needs it and it exits after
#              IDLE_SECONDS without a request, or when the server closes its end.
#              Run by cgh.core.embedder:
#
#                python -m cgh.core.meaning_worker <model folder>
#
#              Input: one JSON list of texts per line. Output: once the model is
#              loaded, one line, a JSON list of what had to be loaded whole and
#              why, then one answer per line of input. An answer is two
#              little-endian int32, rows and columns, then the float32 vectors.
#              Never touches the network.

from __future__ import annotations

import json
import os
import struct
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO

if TYPE_CHECKING:
    from collections.abc import Callable

    import numpy as np
    from onnxruntime import InferenceSession

    from cgh.core.onnx_on_disk import Table

HEADER = struct.Struct("<ii")
MODEL_FILE = "model.onnx"
TOKENIZER_FILE = "tokenizer.json"

# Longer than the pause between two searches of a working session.
IDLE_SECONDS = 600.0
# Tokens read from a text, and texts read at once.
_TOKENS = 128
_BATCH = 16
# The input that holds the numbers of the word pieces.
_IDS = "input_ids"


class Model:
    """An ONNX sentence encoder whose first token carries the meaning."""

    def __init__(self, folder: Path) -> None:
        # The files loaded whole, which takes more memory, and why.
        self.whole: list[str] = []
        self._read = _reader(folder / TOKENIZER_FILE, self.whole)
        self._session, self._rows, self._table = _session(
            folder / MODEL_FILE, self.whole
        )
        self._inputs = {i.name for i in self._session.get_inputs()}

    def embed(self, texts: list[str]) -> np.ndarray:
        import numpy as np

        rows = []
        for start in range(0, len(texts), _BATCH):
            read = [self._read(text) for text in texts[start : start + _BATCH]]
            ids = np.zeros((len(read), max(map(len, read))), dtype=np.int64)
            mask = np.zeros_like(ids)
            for row, pieces in enumerate(read):
                ids[row, : len(pieces)] = pieces
                mask[row, : len(pieces)] = 1
            feed = {
                _IDS: ids,
                "attention_mask": mask,
                "token_type_ids": np.zeros_like(ids),
            }
            feed = {name: v for name, v in feed.items() if name in self._inputs}
            if self._table is not None:
                feed[self._rows] = self._table.read(ids)
            # A copy, or each batch would keep the vectors of all its pieces.
            rows.append(self._session.run(None, feed)[0][:, 0].copy())
        matrix = np.vstack(rows).astype("<f4")
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        return matrix / np.where(norms == 0, 1.0, norms)


def _why(path: Path, exc: Exception) -> str:
    """One line: the file loaded whole, and what the light path said of it."""
    reason = " ".join(f"{type(exc).__name__}: {exc}".split())
    return f"{path.name}: {reason[:300]}"


def _reader(path: Path, whole: list[str]) -> Callable[[str], list[int]]:
    """What turns a text into the model's word pieces. Adds to whole when it has
    to load the full tokenizer."""
    from cgh.core.light_tokenizer import LightTokenizer

    try:
        return LightTokenizer(path, _TOKENS).encode
    except Exception as exc:
        whole.append(_why(path, exc))
        from tokenizers import Tokenizer

        full = Tokenizer.from_file(str(path))
        full.enable_truncation(_TOKENS)
        full.no_padding()
        return lambda text: full.encode(text).ids


def _session(
    path: Path, whole: list[str]
) -> tuple[InferenceSession, str | None, Table | None]:
    """The loaded model, and the table of word pieces when it stays on disk with
    the name of the input that takes its rows. Adds to whole when it does not."""
    import onnxruntime

    from cgh.core.onnx_on_disk import split_model

    def load(model: str | bytes) -> InferenceSession:
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = min(4, os.cpu_count() or 1)
        # Without the arena, a large batch does not keep its memory.
        options.enable_cpu_mem_arena = False
        return onnxruntime.InferenceSession(
            model, options, providers=["CPUExecutionProvider"]
        )

    try:
        model, name, table = split_model(path, _IDS)
        return load(model), name, table
    except Exception as exc:
        whole.append(_why(path, exc))
        return load(str(path)), None, None


def serve(folder: Path, requests: BinaryIO, answers: BinaryIO, idle: float) -> None:
    model = Model(folder)
    answers.write(json.dumps(model.whole).encode() + b"\n")
    answers.flush()
    while True:
        # A read cannot be given a time limit on every system: a timer ends the
        # process, and the server starts another one if it was just asking.
        timer = threading.Timer(idle, os._exit, args=(0,))
        timer.daemon = True
        timer.start()
        line = requests.readline()
        timer.cancel()
        if not line:
            return
        matrix = model.embed(json.loads(line))
        answers.write(HEADER.pack(*matrix.shape) + matrix.tobytes())
        answers.flush()


if __name__ == "__main__":
    try:
        serve(Path(sys.argv[1]), sys.stdin.buffer, sys.stdout.buffer, IDLE_SECONDS)
    except (KeyboardInterrupt, BrokenPipeError):
        os._exit(0)
