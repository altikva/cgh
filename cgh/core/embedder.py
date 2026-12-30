# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-11-08
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Text embedders for semantic search. The default is a pure-numpy
#              lexical hashing embedder: deterministic, offline, no model to
#              download, so it ships in the standalone binary. The neural
#              embedder (fastembed / bge-small) is opt-in via the `neural`
#              extra; a measured benchmark showed it is the one that lifts
#              recall on paraphrased "by concept" queries, where the lexical
#              embedder only duplicates BM25's signal. Mode is chosen once; a
#              query must be embedded with the same mode the corpus was.

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import IO, Protocol

import numpy as np

_DEFAULT_DIM = 512
_TOKEN = re.compile(r"[A-Za-z0-9]+")


class Embedder(Protocol):
    """Maps texts to unit-norm vectors of a fixed dimension."""

    dim: int
    mode: str

    def embed(self, texts: list[str]) -> np.ndarray:  # (len(texts), dim)
        ...


def _split_identifier(word: str) -> list[str]:
    """Break camelCase and snake_case into lowercase word parts."""
    parts = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", word).replace("_", " ").split()
    return [p.lower() for p in parts]


def tokenize(text: str) -> list[str]:
    out: list[str] = []
    for w in _TOKEN.findall(text):
        out += _split_identifier(w)
    return out


def _char_ngrams(text: str, n: int = 3) -> list[str]:
    s = "^" + re.sub(r"\s+", " ", text.lower()) + "$"
    return [s[i : i + n] for i in range(max(0, len(s) - n + 1))]


class LexicalEmbedder:
    """Signed feature hashing over char 3-grams and word tokens.

    Deterministic and offline: the same text always maps to the same vector,
    so the corpus and a later query embed identically. It captures subword and
    morphological overlap, not true synonymy, which is why it is a baseline and
    fallback rather than the semantic win (that is the neural embedder)."""

    mode = "lexical"

    def __init__(self, dim: int = _DEFAULT_DIM) -> None:
        self.dim = dim

    def _one(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        for feat in _char_ngrams(text) + tokenize(text):
            h = int.from_bytes(
                hashlib.blake2b(feat.encode(), digest_size=8).digest(), "big"
            )
            v[h % self.dim] += 1.0 if (h >> 20) & 1 else -1.0
        n = float(np.linalg.norm(v))
        return v / n if n else v

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        return np.vstack([self._one(t) for t in texts])


class NeuralEmbedder:
    """fastembed (bge-small-en-v1.5) ONNX embeddings, loaded lazily.

    Opt-in: the model is ~90 MB downloaded on first use, so it is never in the
    standalone binary. Requires the `neural` extra (`pip install cgh[neural]`)."""

    mode = "neural"
    _MODEL = "BAAI/bge-small-en-v1.5"

    def __init__(self) -> None:
        try:
            from fastembed import TextEmbedding
        except ImportError as exc:  # pragma: no cover - exercised via get_embedder
            raise EmbedderUnavailable(
                "neural embeddings need the optional dependency: "
                "pip install 'cgh[neural]'"
            ) from exc
        self._emb = TextEmbedding(self._MODEL)
        self.dim = 384  # bge-small-en-v1.5

    def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        mat = np.vstack(list(self._emb.embed(texts))).astype(np.float32)
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        return mat / np.where(norms == 0, 1.0, norms)


MULTILINGUAL_MODEL = "ibm-granite/granite-embedding-107m-multilingual"
# The one the threshold was measured on; docs/MEMORY.md downloads it.
MULTILINGUAL_REVISION = "d6cffd338414d6a1c1f5decfad5fec62eebc90d5"
_MULTILINGUAL_FILES = ("model.onnx", "tokenizer.json")
_MULTILINGUAL_FOLDER = "models--ibm-granite--granite-embedding-107m-multilingual"


class MultilingualEmbedder:
    """The multilingual model, for texts in several languages. It runs in a
    process of its own (cgh/core/meaning_worker.py) that ends when it is no
    longer used, so the server does not keep its memory. Never downloads: it
    raises when the model is not cached."""

    mode = "multilingual"

    def __init__(self) -> None:
        folder = cached_multilingual_model()
        if folder is None:
            raise EmbedderUnavailable(f"{MULTILINGUAL_MODEL} is not cached")
        self._folder = folder
        self._process: subprocess.Popen[bytes] | None = None
        self._errors: IO[bytes] | None = None
        # The revision is part of the name: vectors of two do not compare.
        self.model = f"{MULTILINGUAL_MODEL}@{folder.name}"
        self._start()

    def _start(self) -> None:
        self.close()
        self._errors = tempfile.TemporaryFile()  # noqa: SIM115 (closed with it)
        # -P: the repo being served is the working folder, and a json.py in it
        # must not be imported.
        self._process = subprocess.Popen(
            [sys.executable, "-P", "-m", "cgh.core.meaning_worker", str(self._folder)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._errors,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            self._answer()  # sent once the model is loaded
        except (OSError, EOFError):
            self.close()
            raise

    def _answer(self) -> np.ndarray:
        from cgh.core.meaning_worker import HEADER

        rows, columns = HEADER.unpack(self._read(HEADER.size))
        return np.frombuffer(self._read(rows * columns * 4), "<f4").reshape(
            rows, columns
        )

    def _read(self, size: int) -> bytes:
        data = self._process.stdout.read(size)
        if len(data) < size:
            raise EOFError(f"the model process ended: {self._last_error()}")
        return data

    def _last_error(self) -> str:
        """The last line the process wrote about what stopped it."""
        with contextlib.suppress(subprocess.TimeoutExpired):
            self._process.wait(5)  # its output ended: it is on its way out
        size = self._errors.seek(0, os.SEEK_END)
        self._errors.seek(max(0, size - 2000))
        lines = self._errors.read().decode("utf-8", "replace").split("\n")
        return next((x.strip()[:300] for x in reversed(lines) if x.strip()), "no error")

    def _ask(self, texts: list[str]) -> np.ndarray:
        self._process.stdin.write(json.dumps(texts).encode() + b"\n")
        self._process.stdin.flush()
        return self._answer()

    def embed(self, texts: list[str]) -> np.ndarray:
        if self._process is None:  # the last start failed
            self._start()
            return self._ask(texts)
        try:
            return self._ask(texts)
        except (OSError, EOFError):
            self._start()  # it ended after a while without a search
            return self._ask(texts)

    def close(self) -> None:
        process, self._process = self._process, None
        errors, self._errors = self._errors, None
        if errors is not None:
            errors.close()
        if process is None:
            return
        process.kill()
        process.wait()
        for pipe in (process.stdin, process.stdout):
            try:
                pipe.close()
            except OSError:  # a request it never read
                pass


def multilingual_model_dir() -> Path:
    """Where the model is looked for: FASTEMBED_CACHE_PATH, else ~/.cgh/models.
    The Hugging Face layout, so its own download command fills it."""
    from cgh.core import config

    chosen = os.getenv("FASTEMBED_CACHE_PATH")
    return Path(chosen).expanduser() if chosen else config.GLOBAL_DIR / "models"


def cached_multilingual_model() -> Path | None:
    """The folder of the multilingual model already on this machine, or None.
    Only looks at files: nothing is imported, created or downloaded."""
    try:
        for folder in sorted(multilingual_model_dir().iterdir()):
            if folder.name.lower() != _MULTILINGUAL_FOLDER:
                continue
            for snapshot in sorted((folder / "snapshots").iterdir()):
                if all((snapshot / name).is_file() for name in _MULTILINGUAL_FILES):
                    return snapshot
    except OSError:
        return None
    return None


class EmbedderUnavailable(RuntimeError):
    """The requested embedder cannot be constructed (missing optional dep)."""


def get_embedder(mode: str = "lexical") -> Embedder:
    """Build the embedder for a mode. 'lexical' (default) is always available;
    'neural' needs the optional dependency and raises EmbedderUnavailable if
    it is missing."""
    if mode == "neural":
        return NeuralEmbedder()
    if mode == "lexical":
        return LexicalEmbedder()
    raise ValueError(f"unknown embed mode: {mode!r} (use 'lexical' or 'neural')")
