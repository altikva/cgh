# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Takes the table of word pieces out of an ONNX model. In a
# Description: The multilingual model in less memory: its table of word pieces
#              stays on disk, and a dictionary cuts texts into pieces.

from __future__ import annotations

import json
import random

import numpy as np
import pytest

from cgh.core import onnx_on_disk as disk
from cgh.core.light_tokenizer import LightTokenizer, UnsupportedTokenizer

TABLE = np.arange(12, dtype="<f4").reshape(4, 3)


def _text(field: int, value: str) -> bytes:
    return disk._message(field, value.encode())


def _value(name: str, kind: int, *sizes: bytes) -> bytes:
    shape = b"".join(disk._message(1, size) for size in sizes)
    tensor = b"\x08" + bytes([kind]) + disk._message(2, shape)
    return _text(1, name) + disk._message(2, disk._message(1, tensor))


def _node(kind: str, inputs: list[str], output: str, more: bytes = b"") -> bytes:
    names = b"".join(_text(1, name) for name in inputs)
    return names + _text(2, output) + _text(4, kind) + more


def _model(*nodes: bytes, dims: bytes = b"\x08\x04\x08\x03", raw=TABLE) -> bytes:
    """ids -> Gather(table, ids) -> found -> Identity -> out"""
    table = dims + b"\x10\x01" + _text(8, "table")
    table += disk._message(9, raw.tobytes())
    small = b"\x08\x01\x10\x01" + _text(8, "small") + disk._message(9, b"\0" * 4)
    graph = b"".join(disk._message(1, node) for node in nodes)
    graph += _text(2, "test")
    graph += disk._message(5, small) + disk._message(5, table)
    text, piece = _text(2, "texts"), _text(2, "pieces")
    graph += disk._message(11, _value("ids", 7, text, piece))
    graph += disk._message(12, _value("out", 1, text, piece, b"\x08\x03"))
    return b"\x08\x08" + disk._message(7, graph) + disk._message(8, b"\x10\x0d")


GATHER = _node("Gather", ["table", "ids"], "found")
IDENTITY = _node("Identity", ["found"], "out")


@pytest.fixture
def saved(tmp_path):
    def save(content: bytes):
        path = tmp_path / "model.onnx"
        path.write_bytes(content)
        return path

    return save


@pytest.mark.parametrize("dims", [b"\x08\x04\x08\x03", b"\x0a\x02\x04\x03"])
def test_the_table_is_read_from_the_file(saved, dims):
    path = saved(_model(GATHER, IDENTITY, dims=dims))
    model, name, table = disk.split_model(path, "ids")
    assert name == "found"
    assert TABLE.tobytes() not in model
    ids = np.array([[3, 0, 3], [1, 1, 2]])
    np.testing.assert_array_equal(table.read(ids), TABLE[ids])
    for wrong in (-1, 4):
        with pytest.raises(IndexError):
            table.read(np.array([[wrong]]))


def test_the_model_without_its_table_answers_the_same(saved):
    runtime = pytest.importorskip("onnxruntime")
    path = saved(_model(GATHER, IDENTITY))
    model, name, table = disk.split_model(path, "ids")
    ids = np.array([[3, 0, 3], [1, 1, 2]], dtype=np.int64)
    cpu = {"providers": ["CPUExecutionProvider"]}
    [whole] = runtime.InferenceSession(str(path), **cpu).run(None, {"ids": ids})
    split = runtime.InferenceSession(model, **cpu)
    [found] = split.run(None, {"ids": ids, name: table.read(ids)})
    np.testing.assert_array_equal(found, whole)


@pytest.mark.parametrize(
    "nodes",
    [
        [IDENTITY],
        [GATHER, GATHER, IDENTITY],
        [_node("Gather", ["table", "other"], "found")],
        [_node("MatMul", ["table", "ids"], "found")],
        [_node("Gather", ["table", "ids"], "found", _text(5, "axis"))],
    ],
    ids=["unused", "used twice", "other numbers", "not a lookup", "another axis"],
)
def test_a_table_used_otherwise_is_left_alone(saved, nodes):
    with pytest.raises(disk.UnsupportedModel):
        disk.split_model(saved(_model(*nodes)), "ids")


def test_a_file_that_is_not_a_whole_model_is_refused(saved):
    whole = _model(GATHER, IDENTITY)
    for content in (b"model", b"\x08\x08", whole[:-30], whole[: len(whole) // 2]):
        with pytest.raises((ValueError, IndexError)):
            disk.split_model(saved(content), "ids")
    with pytest.raises(disk.UnsupportedModel):
        disk.split_model(saved(_model(GATHER, raw=TABLE[:3])), "ids")


# -- word pieces ------------------------------------------------------------------

_SPLIT = {"type": "Metaspace", "replacement": "▁", "prepend_scheme": "always"}


def _described(tmp_path, **changes):
    letters = "abcdeé"
    rng = random.Random(5)  # noqa: S311 (test data)
    words = {"".join(rng.choices(letters, k=rng.randint(2, 5))) for _ in range(60)}
    pieces = ["<s>", "<pad>", "</s>", "<unk>", "▁", *letters]
    pieces += sorted(words) + [f"▁{word}" for word in sorted(words)[::2]]
    vocab = [[p, 0.0 if n < 4 else -rng.uniform(1, 9)] for n, p in enumerate(pieces)]
    model = {"type": "Unigram", "unk_id": 3, "vocab": vocab, "byte_fallback": False}
    described = {
        "version": "1.0",
        "truncation": None,
        "padding": None,
        "added_tokens": [],
        "normalizer": {"type": "NFKC"},
        "pre_tokenizer": _SPLIT,
        "post_processor": None,
        "decoder": None,
        "model": model | changes,
    }
    path = tmp_path / "tokenizer.json"
    path.write_text(json.dumps(described), encoding="utf-8")
    return path


def test_the_pieces_are_those_of_the_package(tmp_path):
    package = pytest.importorskip("tokenizers")
    path = _described(tmp_path)
    full = package.Tokenizer.from_file(str(path))
    light = LightTokenizer(path, 12)
    rng = random.Random(7)  # noqa: S311 (test data)
    texts = ["", " ", "zzz", "abzz zé", "a" * 300]
    texts += ["".join(rng.choices("abcdeéz½ ", k=30)) for _ in range(300)]
    for text in texts:
        assert light.encode(text) == [0, *full.encode(text).ids[:10], 2], text


@pytest.mark.parametrize(
    "changes", [{"type": "BPE"}, {"byte_fallback": True}, {"unk_id": None}]
)
def test_another_tokenizer_is_left_to_the_package(tmp_path, changes):
    pytest.importorskip("tokenizers")
    with pytest.raises(UnsupportedTokenizer):
        LightTokenizer(_described(tmp_path, **changes), 12)
