"""Group traces in memory. This is what the command line uses, and the simplest API."""

from __future__ import annotations

from dataclasses import dataclass, field

from .index import MemoryIndex
from .matcher import Decision, Scorer, TopFramesScorer, decide
from .normalize import Signature, signature
from .trace import StackTrace


@dataclass(slots=True)
class Variant:
    """One distinct signature inside a group, and why it was put there."""

    signature: Signature
    example: StackTrace
    count: int = 1
    matched: Signature | None = None
    decision: Decision | None = None


@dataclass(slots=True)
class Group:
    id: int
    similar_to: int | None = None
    """Another group that looked alike when this one was opened, but not enough to merge."""
    similarity: float = 0.0
    variants: list[Variant] = field(default_factory=list)

    @property
    def count(self) -> int:
        return sum(v.count for v in self.variants)


class Grouper:
    """Feed it traces in the order they happened.

    >>> grouper = Grouper()
    >>> group = grouper.add(parse(text))  # doctest: +SKIP
    """

    def __init__(self, scorer: Scorer | None = None) -> None:
        self.scorer = scorer or TopFramesScorer()
        self.groups: list[Group] = []
        self._index = MemoryIndex()
        self._variants: list[Variant] = []
        self._group_of: list[Group] = []
        self._known: dict[str, int] = {}

    def add(self, trace: StackTrace) -> Group:
        new = signature(trace)
        key = self._known.get(new.fingerprint)
        if key is not None:
            self._variants[key].count += 1
            return self._group_of[key]
        found = self._index.candidates(new.frames)
        candidates = [self._variants[c].signature for c in found]
        decision = decide(new, candidates, self._index.stats, self.scorer)
        variant = Variant(new, trace)
        if decision.kind == "attach" and decision.candidate is not None:
            group = self._group_of[found[decision.candidate]]
            variant.matched = candidates[decision.candidate]
            variant.decision = decision
        else:
            group = Group(len(self.groups) + 1)
            if decision.kind == "suggest" and decision.candidate is not None:
                group.similar_to = self._group_of[found[decision.candidate]].id
                group.similarity = decision.score
            self.groups.append(group)
        group.variants.append(variant)
        self._known[new.fingerprint] = self._index.add(new.frames, group.id)
        self._variants.append(variant)
        self._group_of.append(group)
        return group
