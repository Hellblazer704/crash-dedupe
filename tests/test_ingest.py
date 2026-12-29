from __future__ import annotations

import random
import threading
from dataclasses import replace
from datetime import timedelta

import pytest

from conftest import CHECKOUT, SEARCH, WHEN, java
from crash_dedupe.index import MemoryIndex
from crash_dedupe.matcher import TopFramesScorer, TraceSimScorer
from crash_dedupe.normalize import Signature
from crash_dedupe.service import triage
from crash_dedupe.service.ingest import Event, candidates, write_events

pytestmark = pytest.mark.service
SCORER = TraceSimScorer()


def write(pool, project, traces, prefix="e", when=WHEN, scorer=SCORER):
    events = [Event(project, f"{prefix}{i}", t, when) for i, t in enumerate(traces)]
    with pool.connection() as conn:
        return write_events(conn, events, scorer)


def rows(pool, sql, *args):
    with pool.connection() as conn:
        return conn.execute(sql, args).fetchall()


def signatures(pool, project):
    return rows(pool, "SELECT * FROM signatures WHERE project_id = %s ORDER BY id", project)


def test_same_event_twice_counts_once(pool, project):
    assert write(pool, project, [java(*CHECKOUT)] * 3) == 3
    assert write(pool, project, [java(*CHECKOUT)] * 3) == 0
    assert write(pool, project, [java(*CHECKOUT)] * 4) == 1
    (only,) = signatures(pool, project)
    assert only["event_count"] == 4


def test_similar_traces_share_a_group_and_the_reason_is_stored(pool, project):
    write(pool, project, [java(*CHECKOUT), java(*SEARCH), java(*CHECKOUT, "com.shop.Main.run")])
    first, search, longer = signatures(pool, project)
    assert first["group_id"] == longer["group_id"] != search["group_id"]
    (decision,) = rows(pool, "SELECT * FROM decisions WHERE project_id = %s", project)
    assert decision["explanation"]["matched_signature"] == first["id"]
    shared = [s["frame"] for s in decision["explanation"]["shared_frames"]]
    assert sorted(shared) == sorted(CHECKOUT)


def test_top_frames_rule_merges_on_three_and_asks_on_one(pool, project):
    same_three = [*CHECKOUT[:3], "a.B.c", "a.B.d"]
    same_one = [CHECKOUT[0], *SEARCH[1:]]
    traces = [java(*CHECKOUT), java(*same_three), java(*same_one)]
    write(pool, project, traces, scorer=TopFramesScorer())
    first, three, one = signatures(pool, project)
    assert first["group_id"] == three["group_id"] != one["group_id"]
    assert len(rows(pool, "SELECT 1 FROM suggestions WHERE project_id = %s", project)) == 1


def test_projects_do_not_see_each_other(pool, project):
    with pool.connection() as conn:
        other = conn.execute(
            "INSERT INTO projects (name, key_hash) VALUES (%s, %s) RETURNING id",
            (f"other{project}", f"other{project}".encode()),
        ).fetchone()["id"]
    write(pool, project, [java(*CHECKOUT)])
    write(pool, other, [java(*CHECKOUT)])
    assert signatures(pool, project)[0]["group_id"] != signatures(pool, other)[0]["group_id"]


def test_resolved_group_reopens_when_it_happens_again(pool, project):
    write(pool, project, [java(*CHECKOUT)])
    group = signatures(pool, project)[0]["group_id"]
    with pool.connection() as conn:
        triage.set_status(conn, group, "resolved")
    write(pool, project, [java(*CHECKOUT)])  # the same event id: nothing new happened
    assert rows(pool, "SELECT * FROM groups WHERE id = %s", group)[0]["status"] == "resolved"
    write(pool, project, [java(*CHECKOUT)], prefix="later", when=WHEN + timedelta(days=1))
    (row,) = rows(pool, "SELECT * FROM groups WHERE id = %s", group)
    assert row["status"] == "open" and row["regressed_at"] is not None


def test_sql_and_memory_retrieval_agree(pool, project):
    rng = random.Random(4)
    frames = [f"p.C{i % 7}.m{i}" for i in range(60)]
    index = MemoryIndex()
    known: dict[int, int] = {}
    for n in range(80):
        trace = java(*rng.sample(frames, 8), "java.lang.Thread.run")
        new = Signature((), tuple(x.split()[1].split("(")[0] for x in trace.splitlines()[1:]), "")
        with pool.connection() as conn:
            stats, found = candidates(conn, project, new)
        expected = index.candidates(new.frames)
        assert {known[r["id"]] for r in found} == set(expected)
        assert stats.groups == index.stats.groups
        assert all(stats.rarity(f) == index.stats.rarity(f) for f in new.frames)
        with pool.connection() as conn:
            event = Event(project, f"r{n}", trace, WHEN)
            write_events(conn, [event], TraceSimScorer(attach=2, suggest=2))
        known[signatures(pool, project)[-1]["id"]] = index.add(new.frames)


def test_workers_racing_on_the_same_new_bugs(pool, project):
    """Each thread sends overlapping batches in its own order. Nothing is lost or doubled."""
    variants = [java(*CHECKOUT[:4], f"com.shop.V{i}.run") for i in range(12)]
    variants += [java(*SEARCH[:4], f"com.shop.V{i}.run") for i in range(12)]
    events = [Event(project, f"race{i}", variants[i % 24], WHEN) for i in range(240)]
    errors, stored = [], []
    barrier = threading.Barrier(6)

    def work(seed):
        mine = random.Random(seed).sample(events, len(events))
        barrier.wait()
        try:
            for i in range(0, len(mine), 20):
                with pool.connection() as conn:
                    stored.append(write_events(conn, mine[i : i + 20], SCORER))
        except Exception as error:
            errors.append(error)

    threads = [threading.Thread(target=work, args=(s,)) for s in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert errors == []
    assert sum(stored) == 240
    found = signatures(pool, project)
    assert len(found) == 24
    assert sum(s["event_count"] for s in found) == 240
    assert all(s["event_count"] == 10 for s in found)
    assert len({s["group_id"] for s in found}) == 2
    assert_frame_counts_are_exact(pool, project)


def test_triage_racing_with_new_events(pool, project):
    write(pool, project, [java(*CHECKOUT), java(*SEARCH)])
    a, b = (s["group_id"] for s in signatures(pool, project))
    errors = []

    def send(n):
        try:
            for i in range(20):
                write(pool, project, [java(*CHECKOUT), java(*SEARCH)], prefix=f"t{n}-{i}-")
        except Exception as error:
            errors.append(error)

    def merge_and_undo():
        try:
            for _ in range(20):
                with pool.connection() as conn:
                    decision = triage.merge(conn, a, b, force=True)
                with pool.connection() as conn:
                    triage.undo(conn, decision)
        except Exception as error:
            errors.append(error)

    threads = [threading.Thread(target=send, args=(n,)) for n in range(3)]
    threads.append(threading.Thread(target=merge_and_undo))
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert errors == []
    found = signatures(pool, project)
    assert [s["event_count"] for s in found] == [61, 61]
    assert [s["group_id"] for s in found] == [a, b]
    assert_frame_counts_are_exact(pool, project)


def assert_frame_counts_are_exact(pool, project):
    """The counts are kept up to date in steps. Compare them with a count from scratch."""
    kept = rows(
        pool,
        "SELECT frame_hash, groups FROM frame_counts"
        " WHERE project_id = %s AND groups <> 0 ORDER BY 1",
        project,
    )
    counted = rows(
        pool,
        "SELECT frame_hash, count(DISTINCT group_id) AS groups FROM postings"
        " JOIN signatures ON id = signature_id WHERE postings.project_id = %s"
        " GROUP BY 1 ORDER BY 1",
        project,
    )
    assert kept == counted
    (row,) = rows(pool, "SELECT live_groups FROM projects WHERE id = %s", project)
    assert row["live_groups"] == len({s["group_id"] for s in signatures(pool, project)})


def test_one_event_id_in_one_batch(pool, project):
    event = Event(project, "same", java(*CHECKOUT), WHEN)
    with pool.connection() as conn:
        assert write_events(conn, [event, replace(event, trace=java(*SEARCH))], SCORER) == 1
    assert len(signatures(pool, project)) == 1
