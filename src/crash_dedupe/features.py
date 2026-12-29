"""What the learned scorer is told about a pair of signatures.

Training and serving import the same functions, so the two can't drift apart.
"""

from __future__ import annotations

import math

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
)

FLAT = Weights(alpha=0.3)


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
    ]
