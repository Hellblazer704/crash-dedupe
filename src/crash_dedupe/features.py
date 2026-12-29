"""What the learned scorer is told about a pair of signatures.

Training and serving import the same functions, so the two can't drift apart.
"""

from __future__ import annotations

import math
import re
import zlib
from collections.abc import Sequence

from .normalize import Signature
from .similarity import Alignment, FrameStats, Weights, align, frame_weights

PAIR_FEATURES = (
    "tracesim",
    "tracesim_flat",
    "coverage_new",
    "coverage_known",
    "coverage_min",
    "same_first_frame",
    "first_frame_shared",
    "common_prefix",
    "best_match",
    "rarest_shared",
    "same_type",
    "type_overlap",
    "message_overlap",
    "messages_missing",
    "log_frames_new",
    "log_frames_known",
    "length_ratio",
    "index_size",
)

FLAT = Weights(alpha=0.3)
VOCABULARY = 1 << 15
MAX_FRAMES = 64
TOKENS_PER_FRAME = 12

_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
_SEPARATOR = re.compile(r"[^\w#$<>]+|_")


def _overlap(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a or b else 0.0


def pair_features(
    new: Signature, known: Signature, stats: FrameStats, alignment: Alignment | None = None
) -> list[float]:
    """One value for each name in PAIR_FEATURES. Pass the alignment if you already have it."""
    standard = Weights()
    alignment = alignment or align(
        new.frames,
        known.frames,
        frame_weights(new.frames, stats, standard),
        frame_weights(known.frames, stats, standard),
    )
    new_flat = frame_weights(new.frames, stats, FLAT)
    known_flat = frame_weights(known.frames, stats, FLAT)
    flat = align(new.frames, known.frames, new_flat, known_flat)
    coverage_new = sum(new_flat[m.left] for m in flat.matches) / (sum(new_flat) or 1.0)
    coverage_known = sum(known_flat[m.right] for m in flat.matches) / (sum(known_flat) or 1.0)
    prefix = 0
    for a, b in zip(new.frames, known.frames, strict=False):
        if a != b:
            break
        prefix += 1
    shorter = max(1, min(len(new.frames), len(known.frames)))
    longer = max(1, len(new.frames), len(known.frames))
    new_words, known_words = set(new.message.lower().split()), set(known.message.lower().split())
    return [
        alignment.score,
        flat.score,
        coverage_new,
        coverage_known,
        min(coverage_new, coverage_known),
        float(new.frames[:1] == known.frames[:1]),
        float(bool(new.frames) and new.frames[0] in known.frames),
        min(prefix, 10) / min(shorter, 10),
        alignment.matches[0].weight if alignment.matches else 0.0,
        max((stats.rarity(new.frames[m.left]) for m in alignment.matches), default=0.0),
        float(new.types[:1] == known.types[:1]),
        _overlap(set(new.types), set(known.types)),
        _overlap(new_words, known_words),
        float(not new_words) + float(not known_words),
        math.log1p(len(new.frames)) / 5,
        math.log1p(len(known.frames)) / 5,
        shorter / longer,
        math.log1p(stats.groups) / 11,
    ]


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
