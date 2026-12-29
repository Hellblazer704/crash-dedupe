"""Turn collected crashes into training rows, the way a running service would meet them."""

from __future__ import annotations

import json
import multiprocessing
import random
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from replay import CANDIDATES, Replay

from crash_dedupe import parse, signature
from crash_dedupe.features import PAIR_FEATURES, pair_features
from crash_dedupe.index import MemoryIndex

# Each stream is a random part of a package's crashes in random order. Small and large projects
# both occur, so the scorer can't rely on how rare frames are in a project of one size.
SHARES = (1.0, 0.6, 0.3, 0.15)
REPEATS = 3


def sorted_rows(path: Path) -> list[dict]:
    rows = map(json.loads, path.open())
    return sorted(rows, key=lambda r: (r["fault"], r["trace"]))


def load(path: Path) -> list[tuple[str, object]]:
    return [(r["fault"], signature(parse(r["trace"]))) for r in sorted_rows(path)]


def _streams(path: Path) -> list[tuple]:
    crashes, rows = load(path), []
    for n in range(REPEATS * len(SHARES)):
        rng = random.Random(f"{path.stem}{n}")
        share = SHARES[n % len(SHARES)]
        index, known, seen = MemoryIndex(), [], set()
        number = {}
        for fault, new in rng.sample(crashes, max(1, int(share * len(crashes)))):
            group = number.setdefault(fault, len(number))
            if new.fingerprint in seen:
                continue
            found = index.candidates(new.frames, CANDIDATES)
            pad = CANDIDATES - len(found)
            features = [pair_features(new, known[c][1], index.stats) for c in found]
            rows.append(
                (
                    any(fault == f for f, _ in known),
                    found + [-1] * pad,
                    features + [[0.0] * len(PAIR_FEATURES)] * pad,
                    [known[c][0] == fault for c in found] + [False] * pad,
                )
            )
            seen.add(new.fingerprint)
            known.append((fault, new))
            index.add(new.frames, group)
    return rows


def streams(folder: Path, names: list[str]) -> Replay:
    """Rows for the feature-only scorer. The signature numbers are not used."""
    with multiprocessing.Pool() as pool:
        parts = pool.map(_streams, [p for n in names if (p := folder / f"{n}.jsonl").exists()])
    known, candidates, features, same_bug = zip(*(r for p in parts for r in p), strict=True)
    count = len(known)
    return Replay(
        [],
        np.zeros(count, np.int64),
        np.zeros(count),
        np.array(known),
        np.array(candidates),
        np.array(features, dtype=np.float32),
        np.array(same_bug),
    )
