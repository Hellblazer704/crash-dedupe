"""Replay the reports in the order they arrived and record what a matcher would have seen.

For each new signature we store the candidates found among *earlier* reports, the pair features as
computed at that moment, and whether each candidate is the same bug. Nothing from the future can
leak in, because the index holds only what had arrived.
"""

from __future__ import annotations

import multiprocessing
import sys
from dataclasses import dataclass
from pathlib import Path

import netbeans
import numpy as np

from crash_dedupe.features import PAIR_FEATURES, pair_features
from crash_dedupe.index import MemoryIndex
from crash_dedupe.normalize import Signature, signature

CANDIDATES = 50
WORKERS = 4


@dataclass
class Replay:
    signatures: list[Signature]
    """One for each distinct trace, in order of arrival."""
    query: np.ndarray
    """Signature number of each query."""
    position: np.ndarray
    """Where the query's report sits in the time order, from 0 to 1."""
    known: np.ndarray
    """True if an earlier report has the same bug."""
    candidates: np.ndarray
    """(queries, CANDIDATES) signature numbers, -1 where there were fewer."""
    features: np.ndarray
    same_bug: np.ndarray


def report_signature(report: netbeans.Report) -> Signature:
    """Join the traces of a pasted log. Their order in the report is kept."""
    parts = [signature(trace) for trace in report.traces]
    return Signature(
        types=tuple(t for p in parts for t in p.types)[:10],
        frames=tuple(f for p in parts for f in p.frames)[:300],
        message=next((p.message for p in parts if p.message), ""),
    )


def _part(job: tuple[Path, int, float]) -> tuple[list[Signature], list[tuple]]:
    folder, worker, start = job
    reports = list(netbeans.load(folder))
    index = MemoryIndex()
    signatures: list[Signature] = []
    # A trace that is filed under several bugs belongs to all of them.
    bugs: list[set[int]] = []
    number: dict[str, int] = {}
    seen_bugs: set[int] = set()
    rows = []
    for i, report in enumerate(reports):
        new = report_signature(report)
        if new.fingerprint in number:
            bugs[number[new.fingerprint]].add(report.bug)
        else:
            key = len(signatures)
            if i >= start * len(reports) and key % WORKERS == worker:
                found = index.candidates(new.frames, CANDIDATES)
                pad = CANDIDATES - len(found)
                features = [pair_features(new, signatures[c], index.stats) for c in found]
                rows.append(
                    (
                        key,
                        i / len(reports),
                        report.bug in seen_bugs,
                        found + [-1] * pad,
                        features + [[0.0] * len(PAIR_FEATURES)] * pad,
                        [report.bug in bugs[c] for c in found] + [False] * pad,
                    )
                )
            number[new.fingerprint] = index.add(new.frames)
            signatures.append(new)
            bugs.append({report.bug})
        seen_bugs.add(report.bug)
    return signatures, rows


def replay(folder: Path, start: float = 0.25) -> Replay:
    """`start` skips queries while the index is still filling up."""
    with multiprocessing.Pool(WORKERS) as pool:
        parts = pool.map(_part, [(folder, w, start) for w in range(WORKERS)])
    rows = sorted((r for _, part in parts for r in part), key=lambda r: r[0])
    query, position, known, candidates, features, same_bug = zip(*rows, strict=True)
    return Replay(
        parts[0][0],
        np.array(query),
        np.array(position),
        np.array(known),
        np.array(candidates),
        np.array(features, dtype=np.float32),
        np.array(same_bug),
    )


if __name__ == "__main__":
    import pickle

    # Pickle records where a class lives, so it must not be "__main__".
    from replay import replay as run

    data = Path(sys.argv[1] if len(sys.argv) > 1 else "data")
    result = run(data)
    with (data / "replay.pkl").open("wb") as f:
        pickle.dump(result, f, protocol=5)
    print(f"{len(result.query)} queries, {int(result.known.sum())} with an earlier report")
