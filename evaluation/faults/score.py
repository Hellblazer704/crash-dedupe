"""Group the collected crashes and compare with the faults that caused them.

    python evaluation/faults/score.py data/faults

Two mistakes are counted, as shares of all crashes, because they hurt in different ways:

* hidden: the crash sits in a group where another bug is in the majority. Nobody will see it.
* scattered: the crash is outside its bug's largest group. Somebody will triage it twice.
"""

from __future__ import annotations

import json
import multiprocessing
import random
import sys
from collections import Counter, defaultdict
from collections.abc import Callable, Hashable, Iterable
from pathlib import Path
from statistics import mean

from collect import TEST

from crash_dedupe import StackTrace, parse, signature
from crash_dedupe.grouper import Grouper
from crash_dedupe.model import load_scorer

# Grouping online depends on the order of arrival, for some packages by a lot. Too few orders give
# an answer that is mostly luck.
ORDERS = 20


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


_work: tuple[dict, dict] = ({}, {})

METHODS = {
    "whole trace": by_key(lambda t: signature(t).fingerprint),
    "top 3 frames": top_frames(3),
    "top frame": top_frames(1),
    "tracesim": grouped("tracesim"),
    "model": grouped("model"),
}


def load(path: Path) -> list[tuple[str, StackTrace]]:
    # Sorted, so that the result doesn't depend on which test run finished first.
    rows = sorted((r["fault"], r["trace"]) for r in map(json.loads, path.open()))
    return [(fault, parse(trace)) for fault, trace in rows]


def _one_order(job: tuple[str, str, int]) -> tuple[float, float, int]:
    method, package, seed = job
    items = _work[1][package]
    shuffled = random.Random(seed).sample(items, len(items))
    return mistakes([b for b, _ in shuffled], _work[0][method]([t for _, t in shuffled]))


def evaluate(folder: Path, methods, packages: Iterable[str]) -> dict[str, dict]:
    """The mean over ORDERS, for each method and package, and the values of every order."""
    global _work
    crashes = {name: load(folder / f"{name}.jsonl") for name in packages}
    _work = methods, crashes
    jobs = [(m, p, seed) for m in methods for p in crashes for seed in range(ORDERS)]
    # Forked, so the workers have the methods and the crashes already.
    with multiprocessing.get_context("fork").Pool() as pool:
        rows = dict(zip(jobs, pool.map(_one_order, jobs, chunksize=1), strict=True))
    results: dict[str, dict] = {}
    for method in methods:
        results[method] = {}
        for package, items in crashes.items():
            hidden, scattered, groups = zip(
                *(rows[method, package, seed] for seed in range(ORDERS)), strict=True
            )
            results[method][package] = {
                "crashes": len(items),
                "bugs": len({b for b, _ in items}),
                "hidden": mean(hidden),
                "scattered": mean(scattered),
                "groups": mean(groups),
                "orders": (hidden, scattered),
            }
    return results


def main() -> None:
    print(
        f"{'':14}{'package':12}{'crashes':>8}{'bugs':>6}{'groups':>8}{'hidden':>8}{'scattered':>10}"
        f"   lowest to highest over {ORDERS} orders"
    )
    for name, packages in evaluate(Path(sys.argv[1]), METHODS, TEST).items():
        for package, r in packages.items():
            print(
                f"{name:14}{package:12}{r['crashes']:8}{r['bugs']:6}{r['groups']:8.0f}"
                f"{r['hidden']:8.1%}{r['scattered']:10.1%}   "
                + ", ".join(f"{min(v):.1%} to {max(v):.1%}" for v in r["orders"])
            )
        averages = [
            [mean(p["orders"][k][seed] for p in packages.values()) for seed in range(ORDERS)]
            for k in (0, 1)
        ]
        print(
            f"{name:14}{'average':34}{mean(averages[0]):8.1%}{mean(averages[1]):10.1%}   "
            + ", ".join(f"{min(v):.1%} to {max(v):.1%}" for v in averages)
        )


if __name__ == "__main__":
    main()
