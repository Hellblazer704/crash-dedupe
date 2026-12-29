"""Guards the shipped model. The crashes are from sqlparse, which it was not trained on."""

import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

import pytest

from conftest import CHECKOUT, SEARCH, java
from crash_dedupe import extract, parse, signature
from crash_dedupe.features import PAIR_FEATURES, pair_features
from crash_dedupe.grouper import Grouper
from crash_dedupe.model import load_scorer
from crash_dedupe.similarity import FrameStats

HERE = Path(__file__).parent


@pytest.fixture(scope="module")
def model():
    pytest.importorskip("numpy")
    return load_scorer("model")


def outside_largest(table):
    return sum(c.total() - max(c.values()) for c in table.values())


def test_quality_has_not_dropped(model):
    lines = (HERE / "data/sqlparse_crashes.jsonl").read_text().splitlines()
    crashes = [(r["fault"], parse(r["trace"])) for r in map(json.loads, lines)]
    random.Random(0).shuffle(crashes)
    grouper = Grouper(model)
    by_group, by_fault = defaultdict(Counter), defaultdict(Counter)
    for fault, trace in crashes:
        group = grouper.add(trace).id
        by_group[group][fault] += 1
        by_fault[fault][group] += 1
    assert outside_largest(by_group) / len(crashes) <= 0.12
    assert outside_largest(by_fault) / len(crashes) <= 0.45


def test_example_log_never_mixes_bugs_and_links_the_near_misses(model):
    grouper = Grouper(model)
    for trace in extract((HERE.parent / "examples/app.log").read_text()):
        grouper.add(trace)
    # Each of the three bugs in the example raises its own exception type.
    kinds = [{v.signature.types for v in g.variants} for g in grouper.groups]
    assert all(len(k) == 1 for k in kinds)
    linked = {g.id: g.similar_to for g in grouper.groups}
    apart = [g.id for g in grouper.groups if linked[g.id] is None]
    assert len(apart) == 3
    for group, other in linked.items():
        if other:
            assert kinds[group - 1] == kinds[other - 1]


def test_features_have_names_and_sane_values():
    a, b = signature(parse(java(*CHECKOUT))), signature(parse(java(*SEARCH)))
    same = dict(zip(PAIR_FEATURES, pair_features(a, a, FrameStats()), strict=True))
    different = dict(zip(PAIR_FEATURES, pair_features(a, b, FrameStats()), strict=True))
    assert same["tracesim"] == pytest.approx(1)
    assert same["common_prefix"] == same["same_type"] == 1
    assert different["same_first_frame"] == 0
    assert different["tracesim"] < 0.2


def test_without_numpy_the_message_says_what_to_install(monkeypatch):
    monkeypatch.setitem(sys.modules, "numpy", None)
    with pytest.raises(ModuleNotFoundError, match="pip install"):
        load_scorer("model")
