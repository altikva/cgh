# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# __creation__ = 2026-12-31
# __author__ = "jndjama (Joy Ndjama)"
# __copyright__ = "Copyright 2026 ALTIKVA."
# __licence__ = "Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0)"
# -#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#-#
# Description: Cuts a text into the word pieces of a multilingual model, the
#              same ones as the tokenizers package in a third of the memory.
#              That package builds a tree of its 250,000 pieces (280 MB); a
#              dictionary is enough for notes. It still cleans the text and
#              splits it into words. One difference: a marker of the model
#              written in a note, such as <mask>, is read as text.

from __future__ import annotations

import json
from array import array
from pathlib import Path

# What the package takes from the best score for a character no piece holds.
_UNKNOWN_PENALTY = 10.0


class UnsupportedTokenizer(ValueError):
    """The file describes something else than the pieces this one knows."""


class LightTokenizer:
    """A unigram tokenizer: of all the ways to cut a word into known pieces, the
    one with the best total score."""

    def __init__(self, path: Path, limit: int) -> None:
        from tokenizers import Tokenizer

        described = json.loads(path.read_text(encoding="utf-8"))
        model = described["model"]
        if (
            model.get("type") != "Unigram"
            or model.get("byte_fallback")
            or model.get("unk_id") is None
            or not described.get("pre_tokenizer")
        ):
            raise UnsupportedTokenizer("not a plain Unigram tokenizer")
        pieces = model["vocab"]
        self._unknown: int = model["unk_id"]
        self._ids = {piece: number for number, (piece, _) in enumerate(pieces)}
        self._scores = array("d", (score for _, score in pieces))
        self._longest = max(map(len, self._ids))
        self._unknown_score = min(self._scores) - _UNKNOWN_PENALTY
        try:
            self._first, self._last = self._ids["<s>"], self._ids["</s>"]
        except KeyError:
            raise UnsupportedTokenizer("no <s> or </s> piece") from None
        self._limit = limit - 2  # those two

        # The package keeps its text cleaning, without the pieces.
        model["vocab"] = pieces[: self._unknown + 1]
        described |= {
            "added_tokens": [],
            "post_processor": None,
            "truncation": None,
            "padding": None,
        }
        small = Tokenizer.from_str(json.dumps(described))
        self._normalizer = small.normalizer
        self._words = small.pre_tokenizer

    def encode(self, text: str) -> list[int]:
        if self._normalizer is not None:
            text = self._normalizer.normalize_str(text)
        ids: list[int] = []
        for word, _ in self._words.pre_tokenize_str(text):
            ids += self._cut(word)
            if len(ids) >= self._limit:
                break
        return [self._first, *ids[: self._limit], self._last]

    def _cut(self, word: str) -> list[int]:
        # For each position: the best score that reaches it, where its last
        # piece starts, and that piece.
        best: list[tuple[float, int, int] | None] = [None] * (len(word) + 1)
        best[0] = (0.0, 0, 0)
        for start in range(len(word)):
            reached = best[start][0]
            alone = False
            for end in range(start + 1, min(len(word), start + self._longest) + 1):
                piece = self._ids.get(word[start:end])
                if piece is None:
                    continue
                alone = alone or end == start + 1
                score = reached + self._scores[piece]
                if best[end] is None or score > best[end][0]:
                    best[end] = (score, start, piece)
            if not alone:
                score = reached + self._unknown_score
                if best[start + 1] is None or score > best[start + 1][0]:
                    best[start + 1] = (score, start, self._unknown)
        ids: list[int] = []
        end = len(word)
        while end:
            _, end, piece = best[end]
            # Unknown characters that follow each other count as one.
            if piece != self._unknown or not ids or ids[-1] != piece:
                ids.append(piece)
        return ids[::-1]
