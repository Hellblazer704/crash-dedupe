"""Train the scorer on injected faults and linked bug reports, and export it.

    python evaluation/faults/train.py data

Packages are kept apart, not only crashes: some train, three others pick the epoch and thresholds,
and the packages in `collect.TEST` are not read here at all.
"""

from __future__ import annotations

import argparse
import copy
import multiprocessing
import pickle
from pathlib import Path

import numpy as np
import torch
from collect import TRAIN
from score import METHODS, evaluate, grouped
from stream import streams

# isort: split
from export import write_card, write_model  # on the path because stream.py adds evaluation/
from metrics import ranking
from network import Head, choice_loss, ranking_loss
from replay import Replay
from train_netbeans import score

from crash_dedupe.features import PAIR_FEATURES

VALIDATION = ["lark", "marshmallow", "parso"]


def fit(clean, tracker, checks: dict[str, Replay], epochs: int, seed: int, share: float) -> Head:
    """Every step takes one batch of injected faults and one of linked bug reports."""
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    head = Head(0)
    optimizer = torch.optim.AdamW(head.parameters(), lr=2e-3, weight_decay=0.01)
    rows = np.flatnonzero(clean.candidates[:, 0] >= 0)
    linked = np.flatnonzero((tracker.position < 0.7) & tracker.same_bug.any(1))
    best, state = -1.0, None

    def logits_for(data, batch):
        present = data.candidates[batch] >= 0
        r, c = np.nonzero(present)
        empty = torch.zeros(len(r), 0)
        logits = torch.zeros(present.shape).index_put(
            (torch.from_numpy(r), torch.from_numpy(c)),
            head(empty, empty, torch.from_numpy(data.features[batch[r], c])),
        )
        return logits, torch.from_numpy(data.same_bug[batch]), torch.from_numpy(present)

    for epoch in range(epochs):
        head.train()
        order = rng.permutation(rows)
        for i in range(0, len(order) - 32, 32):
            loss = choice_loss(*logits_for(clean, order[i : i + 32]))
            if share:
                loss = loss + share * ranking_loss(*logits_for(tracker, rng.choice(linked, 32)))
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
        quality = 0.0
        for name, data in checks.items():
            signatures = np.zeros((max(data.candidates.max(), data.query.max()) + 1, 1))
            scores = score(None, head, data, signatures, np.arange(len(data.query)))
            r = ranking(scores, data.same_bug, data.known)
            quality += r["acc_at_1"] + r["new_vs_seen_auc"]
            print(f"{epoch} {name:9} acc@1 {r['acc_at_1']:.4f}  AUC {r['new_vs_seen_auc']:.4f}")
        if quality > best:
            best, state = quality, copy.deepcopy(head.state_dict())
    print(f"best validation sum {best:.4f}")
    head.load_state_dict(state)
    return head


def part(data: Replay, rows: np.ndarray) -> Replay:
    fields = ("query", "position", "known", "candidates", "features", "same_bug")
    return Replay(data.signatures, *(getattr(data, name)[rows] for name in fields))


def _measure(job: tuple[Path, str, float]) -> tuple[float, float, float]:
    folder, scorer, attach = job
    method = {"": grouped(scorer, attach=attach, suggest=attach)}
    packages = evaluate(folder, method, VALIDATION)[""].values()
    return (
        attach,
        float(np.mean([p["hidden"] for p in packages])),
        float(np.mean([p["scattered"] for p in packages])),
    )


def choose_threshold(folder: Path, scorer: str) -> float:
    """Scatter as little as possible without hiding more than a 3-frame fingerprint does.

    A hidden bug costs more than a duplicate, and a 3-frame fingerprint is what people would
    write themselves, so it sets the limit.
    """
    simple = evaluate(folder, {"": METHODS["top 3 frames"]}, VALIDATION)[""].values()
    limit = float(np.mean([p["hidden"] for p in simple]))
    grid = [*(round(0.40 + 0.05 * i, 2) for i in range(12)), 0.97, 0.98, 0.99]
    with multiprocessing.Pool() as pool:
        measured = pool.map(_measure, [(folder, scorer, t) for t in grid], chunksize=1)
    for attach, hidden, scattered in measured:
        print(f"{scorer} {attach:.2f}  hidden {hidden:.1%}  scattered {scattered:.1%}")
    allowed = [m for m in measured if m[1] <= limit]
    print(f"limit for hidden: {limit:.1%}")
    return min(allowed, key=lambda m: m[2])[0] if allowed else grid[-1]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("data", type=Path)
    parser.add_argument("--epochs", type=int, default=8)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument(
        "--tracker-share", type=float, default=0.3, help="weight of the bug tracker's labels"
    )
    args = parser.parse_args()
    torch.set_num_threads(1)
    folder = args.data / "faults"
    training = [n for n in TRAIN if n not in VALIDATION]
    with (args.data / "replay.pkl").open("rb") as f:
        tracker = pickle.load(f)
    later = (tracker.position >= 0.7) & (tracker.position < 0.8)
    checks = {
        "faults": streams(folder, VALIDATION),
        "netbeans": part(tracker, np.flatnonzero(later)),
    }
    head = fit(
        streams(folder, training), tracker, checks, args.epochs, args.seed, args.tracker_share
    )
    card = {
        "version": 1,
        "trained_on": [
            *(f"injected faults: {n} {TRAIN[n][0]}" for n in training),
            "linked duplicates: NetBeans bug reports, first 70% by time (figshare 14135003)",
        ],
        "validated_on": [f"{n} {TRAIN[n][0]}" for n in VALIDATION],
        "attach": 0.5,
        "suggest": 0.2,
    }
    write_model(head, **card)
    card["attach"] = choose_threshold(folder, "model")
    card["suggest"] = round(card["attach"] / 2, 3)
    write_card(features=PAIR_FEATURES, **card)
    print(f"model attaches at {card['attach']}")
    print(f"tracesim would attach at {choose_threshold(folder, 'tracesim')}")


if __name__ == "__main__":
    main()
