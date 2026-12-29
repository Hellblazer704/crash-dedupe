from __future__ import annotations

import os
import signal
import subprocess
import sys
import time

import pytest

from conftest import CHECKOUT, REDIS, SEARCH, WHEN, java
from crash_dedupe.matcher import TraceSimScorer
from crash_dedupe.service.ingest import Event
from crash_dedupe.service.queue import Queue, QueueFull
from crash_dedupe.service.worker import Worker
from test_ingest import rows, signatures

pytestmark = pytest.mark.service


def make(pool, queue, name="w", **options):
    return Worker(pool, queue, TraceSimScorer(), consumer=name, **options)


def events(project, n):
    return [Event(project, f"e{i}", java(*(CHECKOUT, SEARCH)[i % 2]), WHEN) for i in range(n)]


def test_moves_events_and_empties_the_queue(pool, project, queue):
    queue.put(events(project, 10))
    assert make(pool, queue).step() == 10
    assert queue.backlog() == 0
    assert [s["event_count"] for s in signatures(pool, project)] == [5, 5]


def test_dying_after_commit_does_not_count_twice(pool, project, queue, monkeypatch):
    queue.put(events(project, 6))
    monkeypatch.setattr(queue, "done", lambda _: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        make(pool, queue, "dies").step()
    monkeypatch.undo()
    assert queue.backlog() == 6
    time.sleep(0.02)
    assert make(pool, queue, "next", claim_after_ms=10).step() == 6
    assert queue.backlog() == 0
    assert sum(s["event_count"] for s in signatures(pool, project)) == 6


def test_a_bad_event_is_set_aside_and_the_rest_go_through(pool, project, queue):
    queue.put([*events(project, 4), Event(project, "bad", "not a trace", WHEN)])
    worker = make(pool, queue, claim_after_ms=1, max_deliveries=3)
    for _ in range(4):
        worker.step()
        worker._next_claim = 0
        time.sleep(0.01)
    assert queue.backlog() == 0
    assert sum(s["event_count"] for s in signatures(pool, project)) == 4
    letters = rows(
        pool, "SELECT * FROM dead_letters WHERE payload LIKE %s", f'%: {project},%"bad"%'
    )
    assert len(letters) == 1 and letters[0]["deliveries"] == 3
    assert "ParseError" in letters[0]["error"]


def test_a_full_queue_refuses_all_or_nothing(queue, project):
    small = Queue(queue.redis, queue.stream, 5)
    small.put(events(project, 4))
    with pytest.raises(QueueFull):
        small.put(events(project, 2))
    assert small.backlog() == 4


def test_kill_9_loses_nothing(pool, project, queue, database_url):
    """Kill real worker processes at random moments, then let one finish the work."""
    total = 900
    queue.put(events(project, total))
    env = {
        **os.environ,
        "CRASH_DEDUPE_DATABASE_URL": database_url,
        "CRASH_DEDUPE_REDIS_URL": REDIS,
        "CRASH_DEDUPE_ADMIN_TOKEN": "0123456789abcdef",
        "CRASH_DEDUPE_STREAM": queue.stream,
        "CRASH_DEDUPE_SCORER": "tracesim",
        "CRASH_DEDUPE_BATCH_SIZE": "10",
        "CRASH_DEDUPE_CLAIM_AFTER_MS": "300",
        "CRASH_DEDUPE_MAX_DELIVERIES": "50",
    }
    command = [sys.executable, "-m", "crash_dedupe", "worker"]

    def start():
        return subprocess.Popen(command, env=env, stderr=subprocess.DEVNULL)

    def wait_for(done, seconds=30):
        end = time.monotonic() + seconds
        while not done():
            assert time.monotonic() < end, "timed out"
            time.sleep(0.005)

    kills = 0
    for _ in range(3):
        before = queue.backlog()
        workers = [start(), start()]
        wait_for(lambda before=before: queue.backlog() <= before - 100)
        for worker in workers:
            worker.send_signal(signal.SIGKILL)
            worker.wait()
            kills += 1
    assert kills == 6 and queue.backlog() > 0
    last = start()
    wait_for(lambda: queue.backlog() == 0)
    last.send_signal(signal.SIGTERM)
    assert last.wait(10) == 0
    assert sum(s["event_count"] for s in signatures(pool, project)) == total
    (row,) = rows(pool, "SELECT count(*) AS n FROM events WHERE project_id = %s", project)
    assert row["n"] == total
