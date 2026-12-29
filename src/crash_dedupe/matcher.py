"""Decide which known signature, if any, a new one belongs with, and say why."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from .normalize import Signature
from .similarity import Alignment, FrameStats, Snapshot, Weights, align, frame_weights

EXPLAINED_FRAMES = 20


class Scorer(Protocol):
    name: str
    attach: float
    """At or above this score, merge without asking."""
    suggest: float
    """At or above this score, but below `attach`, ask a person."""

    def scores(
        self,
        new: Signature,
        known: Sequence[Signature],
        alignments: Sequence[Alignment],
        stats: FrameStats,
    ) -> list[float]: ...


class TraceSimScorer:
    """No training and no dependencies: the alignment score is the answer."""

    name = "tracesim"

    def __init__(self, attach: float = 0.87, suggest: float = 0.6) -> None:
        self.attach = attach
        self.suggest = suggest

    def scores(
        self,
        new: Signature,
        known: Sequence[Signature],
        alignments: Sequence[Alignment],
        stats: FrameStats,
    ) -> list[float]:
        return [a.score for a in alignments]


class TopFramesScorer:
    """The rule many people write themselves: same exception type and same three top frames.

    If only the type and the top frame agree, that is worth a question to a person.
    """

    name = "top-frames"

    def __init__(self, attach: float = 1.0, suggest: float = 0.5) -> None:
        self.attach = attach
        self.suggest = suggest

    def scores(
        self,
        new: Signature,
        known: Sequence[Signature],
        alignments: Sequence[Alignment],
        stats: FrameStats,
    ) -> list[float]:
        def score(k: Signature) -> float:
            if new.types != k.types or new.frames[:1] != k.frames[:1]:
                return 0.0
            return 1.0 if new.frames[:3] == k.frames[:3] else 0.5

        return [score(k) for k in known]


@dataclass(frozen=True, slots=True)
class SharedFrame:
    frame: str
    new_position: int
    known_position: int
    weight: float
    """Share of the alignment score that comes from this frame."""


@dataclass(frozen=True, slots=True)
class Decision:
    kind: Literal["attach", "suggest", "new"]
    candidate: int | None
    """Position in the list of candidates of the best match, if there was any."""
    score: float
    shared: tuple[SharedFrame, ...] = ()
    """The frames both traces have, most important first."""
    scores: tuple[float, ...] = ()
    """The score of every candidate, in the order given."""


def decide(
    new: Signature, known: Sequence[Signature], stats: FrameStats, scorer: Scorer
) -> Decision:
    if not known or not new.frames:
        return Decision("new", None, 0.0)
    weights = Weights()
    stats = Snapshot(stats)
    mine = frame_weights(new.frames, stats, weights)
    alignments = [
        align(new.frames, k.frames, mine, frame_weights(k.frames, stats, weights)) for k in known
    ]
    scores = scorer.scores(new, known, alignments, stats)
    best = max(range(len(scores)), key=scores.__getitem__)
    score = scores[best]
    kind: Literal["attach", "suggest", "new"] = "new"
    if score >= scorer.attach:
        kind = "attach"
    elif score >= scorer.suggest:
        kind = "suggest"
    shared = tuple(
        SharedFrame(new.frames[m.left], m.left, m.right, m.weight)
        for m in alignments[best].matches[:EXPLAINED_FRAMES]
    )
    return Decision(kind, best, score, shared, tuple(scores))
