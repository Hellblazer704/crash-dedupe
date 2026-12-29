"""Find the few known signatures worth comparing with a new one."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

from .similarity import FrameStats

QUERY_FRAMES = 12
MAX_POSTINGS = 5000


class MemoryIndex:
    """An inverted index from frames to signatures, for the command line and the evaluation.

    The service asks PostgreSQL the same question (see `store.candidates`). Both look up only the
    rarest frames of the query: a frame such as `Thread.run` is in nearly every trace, costs the
    most to look up and says the least.
    """

    def __init__(self) -> None:
        self._counts: dict[str, int] = defaultdict(int)
        self._postings: dict[str, list[int]] = defaultdict(list)
        self._group_frames: dict[int, set[str]] = {}
        self._size = 0
        self.stats = FrameStats(0, self._counts)

    def __len__(self) -> int:
        return self._size

    def add(self, frames: Sequence[str], group: int | None = None) -> int:
        """Add a signature to a group, or to one of its own. Ids count up from 0."""
        key = self._size
        self._size += 1
        distinct = set(frames)
        for frame in distinct:
            self._postings[frame].append(key)
        if group is None:
            new_to_group = distinct
            self.stats.groups += 1
        else:
            if group not in self._group_frames:
                self._group_frames[group] = set()
                self.stats.groups += 1
            new_to_group = distinct - self._group_frames[group]
            self._group_frames[group] |= distinct
        for frame in new_to_group:
            self._counts[frame] += 1
        return key

    def candidates(self, frames: Sequence[str], limit: int = 50) -> list[int]:
        known = [f for f in dict.fromkeys(frames) if f in self._postings]
        known.sort(key=lambda f: self._counts[f])
        scores: dict[int, float] = defaultdict(float)
        for n, frame in enumerate(known[:QUERY_FRAMES]):
            postings = self._postings[frame]
            if n and len(postings) > MAX_POSTINGS:
                break
            rarity = self.stats.rarity(frame)
            for key in postings[-MAX_POSTINGS:]:
                scores[key] += rarity
        return sorted(scores, key=lambda k: (-scores[k], -k))[:limit]
