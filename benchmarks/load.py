"""Measure a running service from the outside, over HTTP.

    python benchmarks/load.py --events 50000 --distinct 2000

Start `crash-dedupe serve` and one or more `crash-dedupe worker` first. Three things are timed:
how fast the API accepts events, how long one request takes, and how fast the workers store them.
"""

from __future__ import annotations

import argparse
import os
import random
import threading
import time

import httpx

HEADERS = {"Authorization": f"Bearer {os.environ['CRASH_DEDUPE_ADMIN_TOKEN']}"}


def make_traces(count: int, rng: random.Random) -> list[str]:
    """Distinct Java traces: 40 to 60 frames, a shared framework part and a varied top."""
    framework = [f"org.web.Layer{i}.handle" for i in range(35)]
    names = [f"com.shop.m{i // 40}.Class{i // 8}.method{i}" for i in range(4000)]
    traces = []
    for n in range(count):
        frames = [*rng.sample(names, rng.randint(5, 25)), *framework]
        lines = "".join(f"\n\tat {f}(F.java:{rng.randint(1, 900)})" for f in frames)
        traces.append(f"java.lang.IllegalStateException: order {n} failed{lines}")
    return traces


def percentile(values: list[float], share: float) -> float:
    return sorted(values)[min(len(values) - 1, int(share * len(values)))]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--events", type=int, default=50_000)
    parser.add_argument("--distinct", type=int, default=2_000)
    parser.add_argument("--batch", type=int, default=50, help="events in one request")
    parser.add_argument("--clients", type=int, default=8)
    args = parser.parse_args()
    rng = random.Random(0)
    traces = make_traces(args.distinct, rng)

    api = httpx.Client(base_url=args.url + "/api/v1", headers=HEADERS, timeout=30)
    project = api.post("/projects", json={"name": f"load-{time.time_ns()}"}).json()
    # Popular traces repeat far more than others, as they do in real projects.
    weights = [1 / (i + 1) for i in range(len(traces))]
    picks = traces + rng.choices(traces, weights, k=args.events - len(traces))
    rng.shuffle(picks)
    batches = [picks[i : i + args.batch] for i in range(0, len(picks), args.batch)]
    latencies: list[float] = []
    refused = 0

    def send(mine: list[list[str]]) -> None:
        nonlocal refused
        headers = {"Authorization": f"Bearer {project['key']}"}
        with httpx.Client(base_url=args.url + "/api/v1", headers=headers, timeout=30) as client:
            for batch in mine:
                body = {"events": [{"trace": t} for t in batch]}
                while True:
                    start = time.perf_counter()
                    status = client.post("/events", json=body).status_code
                    latencies.append(time.perf_counter() - start)
                    if status == 202:
                        break
                    if status != 503:
                        raise RuntimeError(f"unexpected status {status}")
                    refused += 1
                    time.sleep(0.5)

    start = time.perf_counter()
    threads = [
        threading.Thread(target=send, args=(batches[i :: args.clients],))
        for i in range(args.clients)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    accepted = time.perf_counter() - start
    while True:
        row = next(p for p in api.get("/projects").json() if p["id"] == project["id"])
        if row["events"] == args.events:
            break
        time.sleep(0.1)
    stored = time.perf_counter() - start
    ms = [1000 * x for x in latencies]
    print(f"{args.events} events, {row['signatures']} distinct, {row['groups']} groups")
    print(f"accepted  {args.events / accepted:8.0f} events/s, {refused} requests refused")
    print(f"stored    {args.events / stored:8.0f} events/s")
    p50, p99 = percentile(ms, 0.5), percentile(ms, 0.99)
    print(f"request of {args.batch}: p50 {p50:.0f} ms, p99 {p99:.0f} ms")


if __name__ == "__main__":
    main()
