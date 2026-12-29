"""Draw docs/tradeoff.png from the held-out packages.

python evaluation/faults/plot.py data/faults docs/tradeoff.png
"""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib.pyplot as plt
from collect import TEST
from score import METHODS, evaluate

LABELS = {
    "whole trace": "whole trace",
    "top 3 frames": "type + top 3 frames, the default",
    "top frame": "type + top frame",
    "tracesim": "TraceSim",
    "model": "trained model",
}
INK, QUIET, GRID, MAIN, OTHER = "#191919", "#666666", "#e6e6e6", "#257de0", "#8a8a8a"


def main() -> None:
    results = evaluate(Path(sys.argv[1]), METHODS, TEST)
    crashes = sum(r["crashes"] for r in results["model"].values())
    figure, axes = plt.subplots(figsize=(8, 4.6), dpi=160)
    figure.set_facecolor("white")
    for name, packages in results.items():
        x, y = (
            100 * sum(p[key] for p in packages.values()) / len(packages)
            for key in ("hidden", "scattered")
        )
        ours = name == "top 3 frames"
        axes.scatter(x, y, s=90 if ours else 60, color=MAIN if ours else OTHER, zorder=3)
        axes.annotate(
            f"{LABELS[name]}  ({x:.1f}, {y:.1f})",
            (x, y),
            # Points close to another one get their label above or below.
            xytext={"tracesim": (-10, 13), "model": (-40, -14)}.get(name, (9, 0)),
            textcoords="offset points",
            va="center",
            color=INK,
            fontsize=10,
            fontweight="bold" if ours else "normal",
        )
    axes.set_xlim(0, 20)
    axes.set_ylim(0, 85)
    axes.set_xlabel("Hidden: % of crashes in a group where another bug dominates", color=QUIET)
    axes.set_ylabel("Scattered: % outside\ntheir bug's largest group", color=QUIET)
    axes.set_title(
        f"Two ways to be wrong, on {crashes:,} Python crashes with a known cause\n",
        loc="left",
        color=INK,
        fontsize=12.5,
        fontweight="bold",
    )
    axes.text(
        0,
        1.03,
        "Average of four packages that were not used for training. Lower left is better.",
        transform=axes.transAxes,
        color=QUIET,
        fontsize=9.5,
    )
    axes.grid(color=GRID, linewidth=0.8)
    axes.tick_params(colors=QUIET, length=0)
    for side in axes.spines.values():
        side.set_visible(False)
    figure.tight_layout()
    figure.savefig(sys.argv[2])


if __name__ == "__main__":
    main()
