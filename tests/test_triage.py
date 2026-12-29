from __future__ import annotations

import pytest

from conftest import CHECKOUT, SEARCH, WHEN, java
from crash_dedupe.matcher import TraceSimScorer
from crash_dedupe.service import queries, triage
from crash_dedupe.service.ingest import Event, write_events
from test_ingest import assert_frame_counts_are_exact, rows, signatures, write

pytestmark = pytest.mark.service


@pytest.fixture
def do(pool):
    def call(function, *args, **options):
        with pool.connection() as conn:
            return function(conn, *args, **options)

    return call


def groups_of(pool, project):
    return [s["group_id"] for s in signatures(pool, project)]


def test_merge_then_undo_restores_everything(pool, project, do):
    write(pool, project, [java(*CHECKOUT), java(*SEARCH)])
    a, b = groups_of(pool, project)
    decision = do(triage.merge, a, b)
    assert groups_of(pool, project) == [b, b]
    assert do(queries.group, a)["moved_to"] == b
    do(triage.undo, decision)
    assert groups_of(pool, project) == [a, b]
    with pytest.raises(triage.Conflict, match="undone before"):
        do(triage.undo, decision)
    # Undoing said that they differ, so merging again must be deliberate.
    with pytest.raises(triage.Conflict, match="different bugs"):
        do(triage.merge, a, b)
    do(triage.merge, a, b, force=True)
    assert groups_of(pool, project) == [b, b]
    assert_frame_counts_are_exact(pool, project)


def test_undo_an_automatic_merge(pool, project, do):
    write(pool, project, [java(*CHECKOUT), java(*CHECKOUT, "com.shop.Main.run")])
    a, same = groups_of(pool, project)
    assert a == same
    (decision,) = do(queries.decisions, project, None, 10)
    do(triage.undo, decision["id"])
    first, second = groups_of(pool, project)
    assert first == a != second
    # Later copies of the moved signature follow it.
    write(pool, project, [java(*CHECKOUT, "com.shop.Main.run")], prefix="later")
    assert signatures(pool, project)[1]["event_count"] == 2


def test_undo_must_go_in_order(pool, project, do):
    write(pool, project, [java(*CHECKOUT), java(*SEARCH), java("a.A.a", "a.A.b")])
    a, b, c = groups_of(pool, project)
    first = do(triage.merge, a, b)
    second = do(triage.merge, b, c)
    with pytest.raises(triage.Conflict, match="later decision"):
        do(triage.undo, first)
    do(triage.undo, second)
    do(triage.undo, first)
    assert groups_of(pool, project) == [a, b, c]
    assert_frame_counts_are_exact(pool, project)


def test_split_is_respected_by_later_grouping(pool, project, do):
    first = java(*CHECKOUT, "com.shop.Web.run")
    second = java(*CHECKOUT, "com.shop.Batch.run")
    write(pool, project, [first, second])
    group, same = groups_of(pool, project)
    assert group == same
    _, new_group = do(triage.split, group, [signatures(pool, project)[1]["id"]])
    # This trace is as close to one half as to the other, so guessing could rejoin the two.
    write(pool, project, [java(*CHECKOUT, "com.shop.Test.run")], prefix="later")
    assert groups_of(pool, project)[:2] == [group, new_group]
    assert groups_of(pool, project)[2] not in (group, new_group)
    assert_frame_counts_are_exact(pool, project)
    assert len(do(queries.suggestions, project, 10)) == 1


def test_split_checks_its_input(pool, project, do):
    write(pool, project, [java(*CHECKOUT), java(*SEARCH)])
    a, _ = groups_of(pool, project)
    ids = [s["id"] for s in signatures(pool, project)]
    with pytest.raises(triage.Conflict, match="leave at least one"):
        do(triage.split, a, ids[:1])
    with pytest.raises(triage.Conflict, match="not in the group"):
        do(triage.split, a, ids[1:])


@pytest.fixture
def suggestion(pool, project, do):
    with pool.connection() as conn:
        events = [
            Event(project, "1", java(*CHECKOUT), WHEN),
            Event(project, "2", java(*CHECKOUT[:3]), WHEN),
        ]
        write_events(conn, events, TraceSimScorer(attach=0.999, suggest=0.3))
    (found,) = do(queries.suggestions, project, 10)
    return found


def test_accept_suggestion(pool, project, do, suggestion):
    assert len(set(groups_of(pool, project))) == 2
    do(triage.answer_suggestion, suggestion["id"], True)
    assert len(set(groups_of(pool, project))) == 1
    with pytest.raises(triage.Conflict, match="answered before"):
        do(triage.answer_suggestion, suggestion["id"], False)


def test_reject_suggestion(pool, project, do, suggestion):
    do(triage.answer_suggestion, suggestion["id"], False)
    assert do(queries.suggestions, project, 10) == []
    with pytest.raises(triage.Conflict, match="different bugs"):
        do(triage.merge, *groups_of(pool, project))


def test_a_failed_change_leaves_nothing_behind(pool, project, do):
    write(pool, project, [java(*CHECKOUT)])
    (group,) = groups_of(pool, project)
    with pytest.raises(triage.Conflict):
        do(triage.merge, group, group)
    with pytest.raises(triage.NotFound):
        do(triage.merge, group, 10**12)
    assert rows(pool, "SELECT * FROM decisions WHERE project_id = %s", project) == []
