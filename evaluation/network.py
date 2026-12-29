"""The learned scorer: a siamese trace encoder, then a small head that also sees pair features."""

from __future__ import annotations

import re
import zlib
from collections.abc import Sequence

import torch
from torch import Tensor, nn

from crash_dedupe.features import PAIR_FEATURES

VOCABULARY = 1 << 15
MAX_FRAMES = 64
TOKENS_PER_FRAME = 12

_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
_SEPARATOR = re.compile(r"[^\w#$<>]+|_")


def frame_tokens(frame: str) -> list[int]:
    """Hash the words of a frame name to ids from 1 to VOCABULARY - 1. 0 is padding.

    Hashing needs no vocabulary file, and a renamed package still shares most of its words.
    """
    words = [w for part in _SEPARATOR.split(frame) for w in _WORD.findall(part)]
    # The end of the name (class and method) says the most, so keep that when we must cut.
    kept = [w.lower() for w in words[-(TOKENS_PER_FRAME - 1) :]] + [f"={frame}"]
    return [1 + zlib.crc32(w.encode()) % (VOCABULARY - 1) for w in kept]


def encode_frames(frames: Sequence[str]) -> list[list[int]]:
    """MAX_FRAMES rows of TOKENS_PER_FRAME ids, padded with 0."""
    rows = [frame_tokens(f) for f in frames[:MAX_FRAMES]]
    rows = [r + [0] * (TOKENS_PER_FRAME - len(r)) for r in rows]
    return rows + [[0] * TOKENS_PER_FRAME] * (MAX_FRAMES - len(rows))


class Encoder(nn.Module):
    """Trace to vector. It sees one trace at a time, so vectors can be stored and reused."""

    def __init__(self, width: int = 64, dropout: float = 0.2) -> None:
        super().__init__()
        self.words = nn.EmbeddingBag(VOCABULARY, width, mode="mean", padding_idx=0)
        self.gru = nn.GRU(width, width, batch_first=True, bidirectional=True)
        self.attention = nn.Linear(2 * width, 1)
        self.dropout = nn.Dropout(dropout)
        self.output = nn.Linear(4 * width, 2 * width)

    def forward(self, tokens: Tensor) -> Tensor:
        batch, frames, words = tokens.shape
        x = self.words(tokens.reshape(batch * frames, words)).reshape(batch, frames, -1)
        real = tokens[:, :, 0] != 0
        # Even an empty trace needs one position to look at, or the softmax below has none.
        real = torch.cat([torch.ones_like(real[:, :1]), real[:, 1:]], 1)
        hidden, _ = self.gru(self.dropout(x))
        blocked = ~real.unsqueeze(-1)
        weight = self.attention(hidden).masked_fill(blocked, -1e4).softmax(1)
        pooled = torch.cat([(weight * hidden).sum(1), hidden.masked_fill(blocked, -1e4).amax(1)], 1)
        return self.output(self.dropout(pooled))


class Head(nn.Module):
    """Two vectors and the pair features to one logit. Above 0 beats the "new bug" option."""

    def __init__(self, vector: int, dropout: float = 0.2, hidden: int = 64) -> None:
        super().__init__()
        self.vector = vector
        self.norm = nn.BatchNorm1d(len(PAIR_FEATURES))
        inputs = len(PAIR_FEATURES) + (2 * vector + 1 if vector else 0)
        self.layers = nn.Sequential(
            nn.Linear(inputs, hidden),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(hidden, hidden),
            nn.ReLU(),
            nn.Linear(hidden, 1),
        )

    def forward(self, new: Tensor, known: Tensor, features: Tensor) -> Tensor:
        x = self.norm(features)
        if self.vector:
            cosine = nn.functional.cosine_similarity(new, known, dim=1).unsqueeze(1)
            x = torch.cat([x, cosine, (new - known).abs(), new * known], 1)
        return self.layers(x).squeeze(1)


def choice_loss(logits: Tensor, same_bug: Tensor, present: Tensor) -> Tensor:
    """Cross-entropy over "one of these candidates" or "none of them, it is a new bug".

    The new-bug option has a fixed logit of 0. This trains exactly the decision the service makes,
    where scoring each pair on its own would not. If several candidates are right, any will do.
    """
    logits = logits.masked_fill(~present, -1e4)
    everything = torch.cat([torch.zeros_like(logits[:, :1]), logits], 1)
    has_answer = same_bug.any(1)
    right = torch.cat([~has_answer.unsqueeze(1), same_bug], 1)
    picked = everything.masked_fill(~right, -1e4).logsumexp(1)
    return (everything.logsumexp(1) - picked).mean()


def ranking_loss(logits: Tensor, same_bug: Tensor, present: Tensor) -> Tensor:
    """The same without the new-bug option, for queries that have a right answer.

    In a bug tracker "marked as a duplicate" is reliable and "not marked" is not: most reports of
    one bug are never linked. This loss uses only the reliable half of such labels.
    """
    logits = logits.masked_fill(~present, -1e4)
    picked = logits.masked_fill(~same_bug, -1e4).logsumexp(1)
    return (logits.logsumexp(1) - picked).mean()
