"""How does the cost of a new trace grow with the project?

    CRASH_DEDUPE_TEST_DATABASE_URL=... python benchmarks/growth.py data

Writes real NetBeans traces straight through the store, in the order they were reported. Nearly
all of them are new to the project, which is the expensive case. A trace seen before is timed too.
"""

from __future__ import annotations

import os
import sys
import time
import uuid
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evaluation"))
import netbeans

from crash_dedupe import extract
from crash_dedupe.model import load_scorer
from crash_dedupe.service.db import migrate, open_pool
from crash_dedupe.service.ingest import Event, now, write_events

BATCH = 64
STEP = 2_000


def text(report: netbeans.Report) -> str:
    root = report.traces[0].root
    lines = "".join(f"\n\tat {f.function}(F.java:1)" for f in root.frames)
    # A few types in the data are scraps of text. Make them look like a Java type.
    kind = root.type if "." in root.type else f"unknown.{root.type or 'Error'}"
    message = root.message.replace("\x00", "").split("\n")[0]  # the API removes NUL as well
    return f"{kind}: {message}{lines}"


def main() -> None:
    total = int(sys.argv[2]) if len(sys.argv) > 2 else 20_000
    reports = netbeans.load(Path(sys.argv[1]))
    traces = [t for r, _ in zip(reports, range(total), strict=False) if any(extract(t := text(r)))]
    server = os.environ["CRASH_DEDUPE_TEST_DATABASE_URL"]
    name = f"crash_dedupe_bench_{uuid.uuid4().hex[:8]}"
    scorer = load_scorer("model")
    with psycopg.connect(server, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
        try:
            with open_pool(make_conninfo(server, dbname=name), 1) as pool:
                migrate(pool)
                run(pool, traces, scorer)
        finally:
            conn.execute(f'DROP DATABASE "{name}" WITH (FORCE)')


def write(pool, project: int, traces: list[str], prefix: str, scorer) -> float:
    start = time.perf_counter()
    for i in range(0, len(traces), BATCH):
        events = [
            Event(project, f"{prefix}{i + j}", trace, now())
            for j, trace in enumerate(traces[i : i + BATCH])
        ]
        with pool.connection() as conn:
            write_events(conn, events, scorer)
    return time.perf_counter() - start


def run(pool, traces: list[str], scorer) -> None:
    with pool.connection() as conn:
        row = conn.execute(
            "INSERT INTO projects (name, key_hash) VALUES ('bench', '') RETURNING id"
        ).fetchone()
    project = row["id"]
    before = 0
    print(f"{'distinct traces':>16}{'groups':>8}{'ms per new trace':>18}{'ms per known trace':>20}")
    for i in range(0, len(traces), STEP):
        part = traces[i : i + STEP]
        new = write(pool, project, part, f"new{i}-", scorer)
        known = write(pool, project, part, f"known{i}-", scorer)
        with pool.connection() as conn:
            row = conn.execute(
                "SELECT count(*) AS n, count(DISTINCT group_id) AS g FROM signatures"
            ).fetchone()
        added = row["n"] - before
        before = row["n"]
        # The first pass holds a few repeats as well. Take out what those cost.
        each_known = known / len(part)
        each_new = (new - each_known * (len(part) - added)) / added
        print(f"{row['n']:16}{row['g']:8}{1000 * each_new:18.1f}{1000 * each_known:20.2f}")


if __name__ == "__main__":
    main()
