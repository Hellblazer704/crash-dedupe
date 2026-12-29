"""The two questions a grouper answers, measured separately."""

from __future__ import annotations

import numpy as np


def auc(positive: np.ndarray, score: np.ndarray) -> float:
    """Chance that a random positive scores above a random negative. Ties count half."""
    _, inverse, counts = np.unique(score, return_inverse=True, return_counts=True)
    ranks = (np.cumsum(counts) - (counts - 1) / 2)[inverse]
    p = int(positive.sum())
    return float((ranks[positive].sum() - p * (p + 1) / 2) / (p * (len(positive) - p)))


def ranking(scores: np.ndarray, same_bug: np.ndarray, known: np.ndarray) -> dict[str, float]:
    """`scores` has one row per query and one column per candidate, -inf where there is none."""
    best = scores.argmax(1)
    top = scores.max(1)
    right = same_bug[np.arange(len(best)), best] & np.isfinite(top)
    floor = np.nanmin(np.where(np.isfinite(top), top, np.nan)) - 1
    return {
        # Of reports whose bug was seen before: how often is the best candidate that bug?
        "acc_at_1": float(right[known].mean()),
        # Does the best score tell seen bugs from new ones?
        "new_vs_seen_auc": auc(known, np.where(np.isfinite(top), top, floor)),
        "retrieval_recall": float(same_bug[known].any(1).mean()),
        "queries": len(scores),
        "with_earlier_report": int(known.sum()),
    }
