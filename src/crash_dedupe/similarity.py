"""How alike are two traces, and which frames say so?

The score is TraceSim's (Vasiliev et al., 2020, https://arxiv.org/abs/2009.12590): an edit distance
in which each frame costs more when it is near the failing call and rare across all traces.

TraceSim charges w(a) + w(b) to substitute a for b. That is the price of deleting one and inserting
the other, so substitution never helps, and the cheapest edit script is the one that keeps the
heaviest common subsequence. We search for that subsequence directly. Two traces have few frames in
common, so visiting only the equal pairs, with a Fenwick tree over prefixes, is much less work than
filling the whole edit-distance table. It also returns the matched frames, which are the
explanation shown to the user.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache

PRIOR_GROUPS = 20


@dataclass(frozen=True, slots=True)
class Weights:
    """Frame weight = position ** -alpha * sigmoid(beta * (rarity - gamma))."""

    alpha: float = 1.0
    beta: float = 8.0
    gamma: float = 0.35


@dataclass(slots=True)
class FrameStats:
    """How many groups contain each frame.

    Groups and not signatures: a bug with fifty variants would otherwise make its own frames look
    common, and the fifty-first variant would no longer match it.
    """

    groups: int = 0
    counts: Mapping[str, int] = field(default_factory=dict)

    def rarity(self, frame: str) -> float:
        """Inverse document frequency scaled to 0..1.

        Plain IDF grows with the number of groups, so a cut-off tuned on a large project would be
        wrong for a small one. Dividing by the largest possible value removes most of that effect.
        PRIOR_GROUPS removes the rest: with three groups so far, a frame in two of them isn't
        known to be common, so we act as if we had also seen some groups without it.
        """
        total = self.groups + PRIOR_GROUPS
        return math.log(total / max(1, self.counts.get(frame, 0))) / math.log(total)


class Snapshot(FrameStats):
    """Frame statistics that no longer change, so each frame's importance is computed once.

    One decision compares a trace with up to 50 others that share most of their frames.
    """

    __slots__ = ("_importance", "_rarity")

    def __init__(self, stats: FrameStats) -> None:
        super().__init__(stats.groups, stats.counts)
        self._rarity: dict[str, float] = {}
        self._importance: dict[Weights, dict[str, float]] = {}

    def rarity(self, frame: str) -> float:
        value = self._rarity.get(frame)
        if value is None:
            value = self._rarity[frame] = FrameStats.rarity(self, frame)
        return value

    def importance(self, weights: Weights) -> dict[str, float]:
        return self._importance.setdefault(weights, {})


@dataclass(frozen=True, slots=True)
class Match:
    left: int
    right: int
    weight: float


@dataclass(frozen=True, slots=True)
class Alignment:
    score: float
    matches: tuple[Match, ...]
    """Matched positions in both traces, most important first."""


@lru_cache
def _nearness(alpha: float, length: int) -> tuple[float, ...]:
    """How much each position counts: less the further it is from the failing call."""
    return tuple((i + 1) ** -alpha for i in range(length))


def frame_weights(frames: Sequence[str], stats: FrameStats, weights: Weights) -> list[float]:
    known = stats.importance(weights) if isinstance(stats, Snapshot) else {}
    result = []
    for frame, near in zip(frames, _nearness(weights.alpha, len(frames)), strict=False):
        value = known.get(frame)
        if value is None:
            value = 1 / (1 + math.exp(-weights.beta * (stats.rarity(frame) - weights.gamma)))
            known[frame] = value
        result.append(near * value)
    return result


def align(
    left: Sequence[str],
    right: Sequence[str],
    left_weights: Sequence[float],
    right_weights: Sequence[float],
) -> Alignment:
    """Find the heaviest common subsequence and score it from 0 (nothing shared) to 1 (equal)."""
    total = sum(left_weights) + sum(right_weights)
    if total <= 0:
        return Alignment(0.0, ())
    positions: dict[str, list[int]] = defaultdict(list)
    for j in range(len(right) - 1, -1, -1):
        positions[right[j]].append(j)

    # nodes[k] = (weight of the best chain ending here, i, j, previous node)
    nodes: list[tuple[float, int, int, int]] = []
    size = len(right)
    tree = [-1] * (size + 1)
    best = -1
    for i, frame in enumerate(left):
        # j runs downwards so that two matches of the same i can't be chained together.
        for j in positions.get(frame, ()):
            previous, k = -1, j
            while k > 0:
                node = tree[k]
                if node >= 0 and (previous < 0 or nodes[node][0] > nodes[previous][0]):
                    previous = node
                k -= k & -k
            weight = left_weights[i] + right_weights[j]
            if previous >= 0:
                weight += nodes[previous][0]
            nodes.append((weight, i, j, previous))
            current = len(nodes) - 1
            k = j + 1
            while k <= size:
                if tree[k] < 0 or nodes[tree[k]][0] < weight:
                    tree[k] = current
                k += k & -k
            if best < 0 or weight > nodes[best][0]:
                best = current
    if best < 0:
        return Alignment(0.0, ())
    score = min(1.0, nodes[best][0] / total)
    matches = []
    while best >= 0:
        _, i, j, best = nodes[best]
        matches.append(Match(i, j, (left_weights[i] + right_weights[j]) / total))
    matches.sort(key=lambda m: (-m.weight, m.left))
    return Alignment(score, tuple(matches))


def compare(
    left: Sequence[str], right: Sequence[str], stats: FrameStats, weights: Weights | None = None
) -> Alignment:
    weights = weights or Weights()
    return align(
        left, right, frame_weights(left, stats, weights), frame_weights(right, stats, weights)
    )
