"""Score the last 20% of the NetBeans reports, which nothing was trained or tuned on.

python evaluation/netbeans_report.py data runs
"""

from __future__ import annotations

import pickle
import sys
from pathlib import Path

import netbeans
import numpy as np
import onnxruntime
import torch
from export import WEIGHTS
from metrics import ranking
from network import Encoder, Head, encode_frames
from replay import report_signature
from train_netbeans import score

from crash_dedupe.features import PAIR_FEATURES


def identical_traces(folder: Path, start: float) -> tuple[float, int]:
    """How often is a report with a trace we have seen labelled as one of the same bug?"""
    reports = list(netbeans.load(folder))
    bugs: dict[str, set[int]] = {}
    right = total = 0
    for i, report in enumerate(reports):
        known = bugs.setdefault(report_signature(report).fingerprint, set())
        if known and i >= start * len(reports):
            total += 1
            right += report.bug in known
        known.add(report.bug)
    return right / total, total


def main() -> None:
    folder, runs = Path(sys.argv[1]), Path(sys.argv[2])
    with (folder / "replay.pkl").open("rb") as f:
        data = pickle.load(f)
    rows = np.flatnonzero(data.position >= 0.8)
    present = data.candidates[rows] >= 0
    features = data.features[rows]
    column = {name: features[:, :, i] for i, name in enumerate(PAIR_FEATURES)}
    # Candidates come best first, so a tie goes to the one that retrieval preferred.
    rule = column["same_type"] * column["same_first_frame"]
    scores = {
        "exception type + top frame": np.where(present, rule, -np.inf),
        "tracesim": np.where(present, column["tracesim"], -np.inf),
    }

    session = onnxruntime.InferenceSession(str(WEIGHTS / "scorer.onnx"))
    shipped = np.full(present.shape, -np.inf, dtype=np.float32)
    shipped[present] = session.run(None, {"features": features[present]})[0]
    scores["shipped model (faults + NetBeans links)"] = shipped

    tokens = torch.zeros(len(data.signatures), 1)
    head = Head(0)
    head.load_state_dict(torch.load(runs / "features/model.pt")["head"])
    scores["same features, trained on NetBeans"] = score(None, head, data, tokens, rows)

    saved = torch.load(runs / "siamese/model.pt")
    encoder = Encoder()
    encoder.load_state_dict(saved["encoder"])
    head = Head(encoder.output.out_features)
    head.load_state_dict(saved["head"])
    tokens = torch.tensor(np.array([encode_frames(s.frames) for s in data.signatures], np.int64))
    scores["features + siamese encoder, NetBeans"] = score(encoder, head, data, tokens, rows)

    for name, values in scores.items():
        r = ranking(values, data.same_bug[rows], data.known[rows])
        print(f"{name:45} acc@1 {r['acc_at_1']:.3f}  new-vs-seen AUC {r['new_vs_seen_auc']:.3f}")
    print({k: r[k] for k in ("queries", "with_earlier_report", "retrieval_recall")})
    share, count = identical_traces(folder, 0.8)
    print(f"identical traces share a bug label {share:.1%} of the time ({count} reports)")


if __name__ == "__main__":
    main()
