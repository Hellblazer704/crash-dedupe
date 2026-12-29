"""Write the scorer to the package as ONNX, with a card that says how it was made."""

from __future__ import annotations

import json
import warnings
from pathlib import Path

import torch
from network import Head
from torch import nn

from crash_dedupe.features import PAIR_FEATURES

WEIGHTS = Path(__file__).resolve().parents[1] / "src/crash_dedupe/weights"


class Probability(nn.Module):
    def __init__(self, head: Head) -> None:
        super().__init__()
        self.head = head

    def forward(self, features: torch.Tensor) -> torch.Tensor:
        empty = features[:, :0]
        return self.head(empty, empty, features).sigmoid()


def write_model(head: Head, **card: object) -> None:
    head.eval()
    WEIGHTS.mkdir(exist_ok=True)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        torch.onnx.export(
            Probability(head),
            (torch.zeros(2, len(PAIR_FEATURES)),),
            str(WEIGHTS / "scorer.onnx"),
            input_names=["features"],
            output_names=["probability"],
            dynamic_axes={"features": {0: "pairs"}, "probability": {0: "pairs"}},
            dynamo=False,
        )
    write_card(features=PAIR_FEATURES, **card)


def write_card(**card: object) -> None:
    path = WEIGHTS / "scorer.json"
    path.write_text(json.dumps(card, indent=2) + "\n")
