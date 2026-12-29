import itertools
import json
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from crash_dedupe import parse, signature
from crash_dedupe.grouper import Grouper
from crash_dedupe.model import load_scorer
from crash_dedupe.similarity import FrameStats, Weights, align, compare, frame_weights

frames = st.lists(st.sampled_from("abcdef"), min_size=1, max_size=12)
STATS = FrameStats(100, {"a": 90, "b": 40, "c": 10, "d": 3, "e": 1})


def tracesim_by_the_paper(left, right, lw, rw):
    """The edit-distance table exactly as published, to check the faster search against."""
    row = [0.0]
    for w in rw:
        row.append(row[-1] + w)
    for i, a in enumerate(left):
        new = [row[0] + lw[i]]
        for j, b in enumerate(right):
            new.append(
                min(
                    row[j + 1] + lw[i],
                    new[j] + rw[j],
                    row[j] + (0 if a == b else lw[i] + rw[j]),
                )
            )
        row = new
    return 1 - row[-1] / (sum(lw) + sum(rw))


@given(frames, frames)
def test_matches_the_published_edit_distance(left, right):
    lw = frame_weights(left, STATS, Weights())
    rw = frame_weights(right, STATS, Weights())
    result = align(left, right, lw, rw)
    assert result.score == pytest.approx(tracesim_by_the_paper(left, right, lw, rw), abs=1e-9)
    # The explanation is a real common subsequence and adds up to the score.
    pairs = sorted((m.left, m.right) for m in result.matches)
    assert all(left[i] == right[j] for i, j in pairs)
    assert all(a[0] < b[0] and a[1] < b[1] for a, b in itertools.pairwise(pairs))
    assert sum(m.weight for m in result.matches) == pytest.approx(result.score)


@given(frames, frames)
def test_symmetric_and_bounded(left, right):
    score = compare(left, right, STATS).score
    assert score == pytest.approx(compare(right, left, STATS).score)
    assert 0 <= score <= 1
    assert compare(left, left, STATS).score == pytest.approx(1)


def test_rare_and_top_frames_count_for_more():
    assert compare("ex", "ey", STATS).score > compare("ax", "ay", STATS).score
    assert compare("cxyz", "cuvw", STATS).score > compare("xyzc", "uvwc", STATS).score


def test_no_common_frames():
    assert compare("ab", "cd", STATS).score == 0
    assert compare("", "", STATS).score == 0


def test_top_frames_rule_on_known_crashes_equals_grouping_by_key():
    lines = (Path(__file__).parent / "data/sqlparse_crashes.jsonl").read_text().splitlines()
    grouper, groups = Grouper(load_scorer("top-frames")), {}
    for line in lines:
        trace = parse(json.loads(line)["trace"])
        s = signature(trace)
        groups.setdefault((s.types, s.frames[:3]), set()).add(grouper.add(trace).id)
    assert all(len(ids) == 1 for ids in groups.values())
    assert len(grouper.groups) == len(groups)
