"""The learned scorer. Needs `pip install crash-dedupe[model]`."""

from __future__ import annotations

import json
from collections.abc import Sequence
from importlib.resources import files
from importlib.util import find_spec

from .features import PAIR_FEATURES, pair_features
from .matcher import Scorer, TraceSimScorer
from .normalize import Signature
from .similarity import Alignment, FrameStats


class ModelScorer:
    """Runs the exported network on the features of each candidate pair."""

    name = "model"

    def __init__(self, attach: float | None = None, suggest: float | None = None) -> None:
        import onnxruntime

        folder = files("crash_dedupe") / "weights"
        card = json.loads((folder / "scorer.json").read_text())
        if tuple(card["features"]) != PAIR_FEATURES:
            raise RuntimeError("the model was trained with other features, export it again")
        self.name = f"model-{card['version']}"
        self.attach = card["attach"] if attach is None else attach
        self.suggest = card["suggest"] if suggest is None else suggest
        options = onnxruntime.SessionOptions()
        # The network is tiny. Handing it to a thread pool costs more than running it.
        options.intra_op_num_threads = 1
        self._session = onnxruntime.InferenceSession(
            (folder / "scorer.onnx").read_bytes(), options, providers=["CPUExecutionProvider"]
        )

    def scores(
        self,
        new: Signature,
        known: Sequence[Signature],
        alignments: Sequence[Alignment],
        stats: FrameStats,
    ) -> list[float]:
        import numpy as np

        features = np.array(
            [pair_features(new, k, stats, a) for k, a in zip(known, alignments, strict=True)],
            dtype=np.float32,
        )
        (probabilities,) = self._session.run(None, {"features": features})
        return [float(p) for p in probabilities]


def load_scorer(
    name: str = "auto", attach: float | None = None, suggest: float | None = None
) -> Scorer:
    if name == "auto":
        name = "model" if find_spec("onnxruntime") else "tracesim"
    if name == "model":
        return ModelScorer(attach, suggest)
    if name == "tracesim":
        base = TraceSimScorer()
        return TraceSimScorer(
            base.attach if attach is None else attach, base.suggest if suggest is None else suggest
        )
    raise ValueError(f"unknown scorer {name!r}, choose auto, tracesim or model")
