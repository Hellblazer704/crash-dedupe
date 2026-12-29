"""The learned scorer. Needs `pip install crash-dedupe[model]`."""

from __future__ import annotations

import json
from collections.abc import Sequence
from importlib.resources import files
from typing import TYPE_CHECKING

from .features import PAIR_FEATURES, pair_features
from .matcher import Scorer, TopFramesScorer, TraceSimScorer
from .normalize import Signature
from .similarity import Alignment, FrameStats

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

SCORERS = ("top-frames", "tracesim", "model")


class ModelScorer:
    """Runs the trained network on the features of each candidate pair."""

    name = "model"

    def __init__(self, attach: float | None = None, suggest: float | None = None) -> None:
        try:
            import numpy as np
        except ModuleNotFoundError as error:
            text = 'the model needs NumPy: pip install "crash-dedupe[model]"'
            raise ModuleNotFoundError(text) from error

        folder = files("crash_dedupe") / "weights"
        card = json.loads((folder / "scorer.json").read_text())
        if tuple(card["features"]) != PAIR_FEATURES:
            raise RuntimeError("the model was trained with other features, export it again")
        self.name = f"model-{card['version']}"
        self.attach = card["attach"] if attach is None else attach
        self.suggest = card["suggest"] if suggest is None else suggest
        with (folder / "scorer.npz").open("rb") as file:
            arrays = np.load(file, allow_pickle=False)
            self._layers = [(arrays[f"weight_{i}"], arrays[f"bias_{i}"]) for i in range(3)]

    def probabilities(self, features: NDArray[np.float32]) -> NDArray[np.float32]:
        """Three small matrix products, which don't justify an inference runtime."""
        import numpy as np

        x = features
        for weight, bias in self._layers[:-1]:
            x = np.maximum(x @ weight.T + bias, 0)
        weight, bias = self._layers[-1]
        result: NDArray[np.float32] = 1 / (1 + np.exp(-(x @ weight.T + bias)[:, 0]))
        return result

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
        return [float(p) for p in self.probabilities(features)]


def load_scorer(
    name: str = "top-frames", attach: float | None = None, suggest: float | None = None
) -> Scorer:
    if name == "model":
        return ModelScorer(attach, suggest)
    simple: dict[str, type[TraceSimScorer] | type[TopFramesScorer]] = {
        "tracesim": TraceSimScorer,
        "top-frames": TopFramesScorer,
    }
    if name not in simple:
        raise ValueError(f"unknown scorer {name!r}, choose {', '.join(SCORERS)}")
    base = simple[name]()
    return simple[name](
        base.attach if attach is None else attach, base.suggest if suggest is None else suggest
    )
