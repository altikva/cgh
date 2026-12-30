# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-30
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: The process that holds the multilingual model. It takes about
#              750 MB, and Python never gives all of that back, so the server
#              starts this one when a search needs it and it exits after
#              IDLE_SECONDS without a request, or when the server closes its end.
#              Run by cgh.core.embedder:
#
#                python -m cgh.core.meaning_worker <model folder>
#
#              Input: one JSON list of texts per line. Output: a first empty
#              answer once the model is loaded, then one answer per line. An
#              answer is two little-endian int32, rows and columns, then the
#              float32 vectors. Never touches the network.

from __future__ import annotations

import json
import os
import struct
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO

if TYPE_CHECKING:
    import numpy as np

HEADER = struct.Struct("<ii")
MODEL_FILE = "model.onnx"
TOKENIZER_FILE = "tokenizer.json"

# Longer than the pause between two searches of a working session.
IDLE_SECONDS = 600.0
# Tokens read from a text, and texts read at once.
_TOKENS = 128
_BATCH = 16


class Model:
    """An ONNX sentence encoder whose first token carries the meaning."""

    def __init__(self, folder: Path) -> None:
        import onnxruntime
        from tokenizers import Tokenizer

        self._tokenizer = Tokenizer.from_file(str(folder / TOKENIZER_FILE))
        self._tokenizer.enable_truncation(_TOKENS)
        self._tokenizer.enable_padding()
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = min(4, os.cpu_count() or 1)
        # Without the arena, a large batch does not keep its memory.
        options.enable_cpu_mem_arena = False
        self._session = onnxruntime.InferenceSession(
            str(folder / MODEL_FILE), options, providers=["CPUExecutionProvider"]
        )
        self._inputs = {i.name for i in self._session.get_inputs()}

    def embed(self, texts: list[str]) -> np.ndarray:
        import numpy as np

        rows = []
        for start in range(0, len(texts), _BATCH):
            read = self._tokenizer.encode_batch(texts[start : start + _BATCH])
            ids = np.array([r.ids for r in read], dtype=np.int64)
            feed = {
                "input_ids": ids,
                "attention_mask": np.array(
                    [r.attention_mask for r in read], dtype=np.int64
                ),
                "token_type_ids": np.zeros_like(ids),
            }
            feed = {name: v for name, v in feed.items() if name in self._inputs}
            rows.append(self._session.run(None, feed)[0][:, 0])
        matrix = np.vstack(rows).astype("<f4")
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        return matrix / np.where(norms == 0, 1.0, norms)


def serve(folder: Path, requests: BinaryIO, answers: BinaryIO, idle: float) -> None:
    model = Model(folder)
    answers.write(HEADER.pack(0, 0))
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
