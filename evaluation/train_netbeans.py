"""Train the learned scorer on the replayed reports.

    python evaluation/train.py data runs/siamese
    python evaluation/train.py data runs/features --features-only

The first 70% of reports (by time) train, the next 10% choose the epoch, the last 20% are only
touched by `evaluate.py`.
"""

from __future__ import annotations

import argparse
import copy
import json
import pickle
import time
from pathlib import Path

import numpy as np
import torch
from metrics import ranking
from network import Encoder, Head, choice_loss

from crash_dedupe.features import encode_frames

NEGATIVES = 15


def score(encoder, head, data, tokens, rows, batch=256) -> np.ndarray:
    """Score all candidates of the given queries. Vectors are computed once per trace."""
    candidates = data.candidates[rows]
    present = candidates >= 0
    head.eval()
    out = np.full(candidates.shape, -np.inf, dtype=np.float32)
    with torch.no_grad():
        vectors = torch.zeros(1, 1)
        place = np.zeros(len(tokens), dtype=np.int64)
        if encoder:
            encoder.eval()
            needed = np.unique(np.concatenate([data.query[rows], candidates[present]]))
            place[needed] = np.arange(len(needed))
            vectors = torch.cat(
                [encoder(tokens[needed[i : i + 512]]) for i in range(0, len(needed), 512)]
            )
        for i in range(0, len(rows), batch):
            r, c = np.nonzero(present[i : i + batch])
            r += i
            if not len(r):
                continue
            left = vectors[place[data.query[rows[r]]]]
            right = vectors[place[candidates[r, c]]]
            out[r, c] = head(left, right, torch.from_numpy(data.features[rows[r], c])).numpy()
    return out


def sample(data, rows, rng) -> np.ndarray:
    """Pick columns for each query: a right answer if there is one, the top few, some others."""
    columns = np.tile(np.arange(NEGATIVES + 1), (len(rows), 1))
    for n, row in enumerate(rows):
        count = int((data.candidates[row] >= 0).sum())
        if count > NEGATIVES + 1:
            columns[n, 8:] = rng.choice(np.arange(8, count), NEGATIVES - 7, replace=False)
            right = np.flatnonzero(data.same_bug[row])
            if len(right) and not np.isin(right, columns[n]).any():
                columns[n, -1] = rng.choice(right)
    return columns


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("data", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--features-only", action="store_true")
    parser.add_argument("--epochs", type=int, default=6)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--threads", type=int, default=torch.get_num_threads())
    args = parser.parse_args()
    torch.manual_seed(args.seed)
    torch.set_num_threads(args.threads)
    rng = np.random.default_rng(args.seed)
    with (args.data / "replay.pkl").open("rb") as f:
        data = pickle.load(f)
    train = np.flatnonzero((data.position < 0.7) & (data.candidates[:, 0] >= 0))
    validation = np.flatnonzero((data.position >= 0.7) & (data.position < 0.8))
    tokens = torch.tensor(np.array([encode_frames(s.frames) for s in data.signatures], np.int64))
    encoder = None if args.features_only else Encoder()
    head = Head(0 if encoder is None else encoder.output.out_features)
    parameters = [*head.parameters(), *(encoder.parameters() if encoder else [])]
    optimizer = torch.optim.AdamW(parameters, lr=2e-3, weight_decay=0.01)
    size = 32
    steps = args.epochs * (len(train) // size)
    schedule = torch.optim.lr_scheduler.OneCycleLR(optimizer, 2e-3, total_steps=steps)
    best, state, history = -1.0, None, []
    for epoch in range(args.epochs):
        started, losses = time.time(), []
        head.train()
        if encoder:
            encoder.train()
        order = rng.permutation(train)
        for i in range(0, len(order) - size + 1, size):
            rows = order[i : i + size]
            columns = sample(data, rows, rng)
            picked = data.candidates[rows[:, None], columns]
            present = picked >= 0
            r, c = np.nonzero(present)
            features = torch.from_numpy(data.features[rows[r], columns[r, c]])
            left = right = torch.zeros(len(r), 1)
            if encoder:
                unique, inverse = np.unique(
                    np.concatenate([data.query[rows], picked[present]]), return_inverse=True
                )
                vectors = encoder(tokens[unique])
                left, right = vectors[inverse[: len(rows)][r]], vectors[inverse[len(rows) :]]
            logits = torch.zeros(present.shape).index_put(
                (torch.from_numpy(r), torch.from_numpy(c)), head(left, right, features)
            )
            loss = choice_loss(
                logits,
                torch.from_numpy(data.same_bug[rows[:, None], columns]),
                torch.from_numpy(present),
            )
            optimizer.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(parameters, 1.0)
            optimizer.step()
            schedule.step()
            losses.append(loss.item())
        scores = score(encoder, head, data, tokens, validation)
        result = ranking(scores, data.same_bug[validation], data.known[validation])
        result |= {"epoch": epoch, "loss": float(np.mean(losses)), "seconds": time.time() - started}
        history.append(result)
        print({k: round(v, 4) for k, v in result.items()}, flush=True)
        if (quality := result["acc_at_1"] + result["new_vs_seen_auc"]) > best:
            best = quality
            state = copy.deepcopy((encoder.state_dict() if encoder else None, head.state_dict()))
    args.out.mkdir(parents=True, exist_ok=True)
    torch.save({"encoder": state[0], "head": state[1]}, args.out / "model.pt")
    (args.out / "history.json").write_text(json.dumps(history, indent=2))


if __name__ == "__main__":
    main()
