"""Group the collected crashes and compare with the faults that caused them.

    python evaluation/faults/score.py data/faults

Two mistakes are counted, as shares of all crashes, because they hurt in different ways:

* hidden: the crash sits in a group where another bug is in the majority. Nobody will see it.
* scattered: the crash is outside its bug's largest group. Somebody will triage it twice.
"""

from __future__ import annotations

import json
import random
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Hashable, Iterable
from pathlib import Path

from collect import TEST

from crash_dedupe import StackTrace, parse, signature
from crash_dedupe.grouper import Grouper
from crash_dedupe.model import load_scorer

ORDERS = 3


def mistakes(bugs: list[str], groups: list[Hashable]) -> tuple[float, float, int]:
    in_group, in_bug = defaultdict(Counter), defaultdict(Counter)
    for bug, group in zip(bugs, groups, strict=True):
        in_group[group][bug] += 1
        in_bug[bug][group] += 1

    def outside_largest(table: Iterable[Counter]) -> float:
        return sum(c.total() - max(c.values()) for c in table) / len(bugs)

    return outside_largest(in_group.values()), outside_largest(in_bug.values()), len(in_group)


def by_key(key: Callable[[StackTrace], Hashable]):
    return lambda traces: [key(t) for t in traces]


def top_frames(n: int):
    def key(trace: StackTrace) -> Hashable:
        s = signature(trace)
        return s.types, s.frames[:n]

    return by_key(key)


def grouped(scorer: str, **options):
    def run(traces: list[StackTrace]) -> list[Hashable]:
        grouper = Grouper(load_scorer(scorer, **options))
        return [grouper.add(t).id for t in traces]

    return run


METHODS = {
    "whole trace": by_key(lambda t: signature(t).fingerprint),
    "top 3 frames": top_frames(3),
    "top frame": top_frames(1),
    "tracesim": grouped("tracesim"),
    "model": grouped("model"),
}


def evaluate(folder: Path, methods, packages: Iterable[str]) -> dict[str, dict]:
    crashes = {
        name: [
            (r["fault"], parse(r["trace"]))
            for r in map(json.loads, (folder / f"{name}.jsonl").open())
        ]
        for name in packages
    }
    results = {}
    for name, method in methods.items():
        rows = []
        for package, items in crashes.items():
            # Grouping online depends on the order of arrival, so average over several.
            for seed in range(ORDERS):
                shuffled = random.Random(seed).sample(items, len(items))
                bugs = [b for b, _ in shuffled]
                hidden, scattered, groups = mistakes(bugs, method([t for _, t in shuffled]))
                rows.append((package, len(items), len(set(bugs)), hidden, scattered, groups))
        results[name] = {
            package: {
                "crashes": len(items),
                "bugs": len({b for b, _ in items}),
                **{
                    label: sum(r[column] for r in rows if r[0] == package) / ORDERS
                    for label, column in (("hidden", 3), ("scattered", 4), ("groups", 5))
                },
            }
            for package, items in crashes.items()
        }
    return results


if __name__ == "__main__":
    print(
        f"{'':14}{'package':12}{'crashes':>8}{'bugs':>6}{'groups':>8}{'hidden':>8}{'scattered':>10}"
    )
    for name, packages in evaluate(Path(sys.argv[1]), METHODS, TEST).items():
        for package, r in packages.items():
            print(
                f"{name:14}{package:12}{r['crashes']:8}{r['bugs']:6}{r['groups']:8.0f}"
                f"{r['hidden']:8.1%}{r['scattered']:10.1%}"
            )
