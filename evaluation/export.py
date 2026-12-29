"""Write the scorer to the package as plain arrays, with a card that says how it was made."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import torch
from network import Head

from crash_dedupe.features import PAIR_FEATURES
from crash_dedupe.model import ModelScorer

WEIGHTS = Path(__file__).resolve().parents[1] / "src/crash_dedupe/weights"


def write_model(head: Head, **card: object) -> None:
    head.eval()
    WEIGHTS.mkdir(exist_ok=True)
    first, second, last = (m for m in head.layers if isinstance(m, torch.nn.Linear))
    with torch.no_grad():
        # Once training is over, normalising the input is a fixed scale and shift. Fold it into
        # the first layer.
        scale = head.norm.weight / torch.sqrt(head.norm.running_var + head.norm.eps)
        shift = head.norm.bias - head.norm.running_mean * scale
        layers = [
            (first.weight * scale, first.bias + first.weight @ shift),
            (second.weight, second.bias),
            (last.weight, last.bias),
        ]
        arrays = {}
        for i, (weight, bias) in enumerate(layers):
            arrays |= {f"weight_{i}": weight.numpy(), f"bias_{i}": bias.numpy()}
        np.savez(WEIGHTS / "scorer.npz", **arrays)
        write_card(**card)

        sample = torch.rand(1000, len(PAIR_FEATURES))
        empty = sample[:, :0]
        expected = head(empty, empty, sample).sigmoid().numpy()
    if not np.allclose(ModelScorer().probabilities(sample.numpy()), expected, atol=1e-5):
        raise RuntimeError("the exported model gives other answers than the trained one")


def write_card(**card: object) -> None:
    text = json.dumps({"features": PAIR_FEATURES, **card}, indent=2)
    (WEIGHTS / "scorer.json").write_text(text + "\n")
