from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from conftest import CHECKOUT, REDIS, SEARCH, java
from crash_dedupe.matcher import TraceSimScorer
from crash_dedupe.service.worker import Worker

pytestmark = pytest.mark.service
ADMIN = {"Authorization": "Bearer admin-token-for-tests"}


@pytest.fixture
def client(database_url, queue):
    from fastapi.testclient import TestClient

    from crash_dedupe.service.api import create_app
    from crash_dedupe.service.config import Settings

    config = Settings(
        database_url=database_url,
        redis_url=REDIS,
        admin_token="admin-token-for-tests",
        stream=queue.stream,
        max_backlog=20,
        max_trace_bytes=5000,
    )
    with TestClient(create_app(config)) as client:
        yield client


@pytest.fixture
def shop(client):
    reply = client.post("/api/v1/projects", json={"name": uuid.uuid4().hex}, headers=ADMIN)
    assert reply.status_code == 201
    return reply.json()


def send(client, shop, *events):
    headers = {"Authorization": f"Bearer {shop['key']}"}
    return client.post("/api/v1/events", json={"events": list(events)}, headers=headers)


def test_from_event_to_undo(client, shop, pool, queue):
    longer = java(*CHECKOUT, "com.shop.Main.run")
    reply = send(
        client,
        shop,
        {"trace": java(*CHECKOUT, message="cart 17 is empty"), "event_id": "a", "release": "1.2"},
        {"trace": longer},
        {"trace": java(*SEARCH)},
    )
    assert reply.status_code == 202
    assert reply.json()["event_ids"][0] == "a"
    Worker(pool, queue, TraceSimScorer(), consumer="w").step()

    listing = client.get(f"/api/v1/projects/{shop['id']}/groups?sort=events", headers=ADMIN).json()
    assert listing["total"] == 2
    top = listing["groups"][0]
    assert (top["events"], top["signatures"], top["message"]) == (2, 2, "cart <n> is empty")

    group = client.get(f"/api/v1/groups/{top['id']}", headers=ADMIN).json()
    assert {e["release"] for e in group["recent_events"]} == {"1.2", None}
    merged = next(s for s in group["signatures"] if s["decision_kind"] == "attach")
    assert merged["matched_frames"] == CHECKOUT
    assert merged["explanation"]["shared_frames"][0]["frame"] == CHECKOUT[0]

    undo = f"/api/v1/decisions/{merged['decision_id']}/undo"
    assert client.post(undo, headers=ADMIN).status_code == 200
    assert client.post(undo, headers=ADMIN).status_code == 409
    listing = client.get(f"/api/v1/projects/{shop['id']}/groups", headers=ADMIN).json()
    assert listing["total"] == 3


def test_search_and_status_filter(client, shop, pool, queue):
    send(client, shop, {"trace": java(*CHECKOUT)}, {"trace": java(*SEARCH)})
    Worker(pool, queue, TraceSimScorer(), consumer="w").step()
    url = f"/api/v1/projects/{shop['id']}/groups"
    (found,) = client.get(url, params={"q": "search.RANK"}, headers=ADMIN).json()["groups"]
    # % and _ are ordinary characters here.
    assert client.get(url, params={"q": "%"}, headers=ADMIN).json()["total"] == 0
    client.patch(f"/api/v1/groups/{found['id']}", json={"status": "resolved"}, headers=ADMIN)
    assert client.get(url, params={"status": "resolved"}, headers=ADMIN).json()["total"] == 1


@pytest.mark.parametrize(
    ("event", "why"),
    [
        ({"trace": "it broke"}, "no Python, Java or JavaScript"),
        ({"trace": java(*CHECKOUT) + "x" * 6000}, "larger than"),
        (
            {
                "trace": java(*CHECKOUT),
                "occurred_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
            },
            "future",
        ),
        ({"trace": java(*CHECKOUT), "occurred_at": "0001-01-01T00:00:00+14:00"}, "1970"),
    ],
)
def test_a_bad_event_is_refused_and_named(client, shop, queue, event, why):
    reply = send(client, shop, {"trace": java(*CHECKOUT)}, event)
    assert reply.status_code == 422
    assert "events[1]" in reply.json()["detail"] and why in reply.json()["detail"]
    assert queue.backlog() == 0


def test_nul_bytes_do_not_reach_the_database(client, shop, pool, queue):
    assert send(client, shop, {"trace": java(*CHECKOUT, message="a\x00b")}).status_code == 202
    assert send(client, shop, {"trace": java("a.B.c"), "release": "1\x00"}).status_code == 422
    assert Worker(pool, queue, TraceSimScorer(), consumer="w").step() == 1


@pytest.mark.parametrize("field", ["trace", "release", "event_id"])
def test_broken_unicode_is_refused(client, shop, queue, field):
    event = {"trace": java(*CHECKOUT)}
    event[field] = java(*CHECKOUT) + "\ud800"
    reply = client.post(
        "/api/v1/events",
        content=json.dumps({"events": [event]}),
        headers={"Authorization": f"Bearer {shop['key']}", "Content-Type": "application/json"},
    )
    assert reply.status_code == 422
    assert queue.backlog() == 0


def test_a_full_queue_answers_503(client, shop):
    events = [{"trace": java(*CHECKOUT)}] * 15
    assert send(client, shop, *events).status_code == 202
    reply = send(client, shop, *events)
    assert reply.status_code == 503 and "retry-after" in reply.headers


def test_keys_open_only_their_own_door(client, shop):
    key = {"Authorization": f"Bearer {shop['key']}"}
    assert client.get("/api/v1/projects").status_code == 401
    assert client.get("/api/v1/projects", headers=key).status_code == 403
    event = {"events": [{"trace": java(*CHECKOUT)}]}
    assert client.post("/api/v1/events", json=event).status_code == 401
    assert client.post("/api/v1/events", json=event, headers=ADMIN).status_code == 403


def test_every_management_route_needs_the_admin_token(client):
    paths = client.get("/openapi.json").json()["paths"]
    checked = 0
    for path, methods in paths.items():
        if path in ("/healthz", "/readyz", "/api/v1/events"):
            continue
        for method in methods:
            url = path.replace("{answer}", "accept")
            for name in ("project_id", "group_id", "suggestion_id", "decision_id", "letter_id"):
                url = url.replace(f"{{{name}}}", "1")
            assert client.request(method, url).status_code == 401, (method, path)
            checked += 1
    assert checked >= 13


def test_retry_a_dead_letter(client, shop, pool, queue):
    from crash_dedupe.service.ingest import Event
    from crash_dedupe.service.queue import encode

    when = datetime(2026, 1, 1, tzinfo=UTC)
    payload = encode(Event(shop["id"], "late", java(*CHECKOUT), when))
    with pool.connection() as conn:
        letter = conn.execute(
            "INSERT INTO dead_letters (payload, error, deliveries)"
            " VALUES (%s, 'x', 5) RETURNING id",
            (payload,),
        ).fetchone()["id"]
    url = f"/api/v1/dead-letters/{letter}/retry"
    assert client.post(url, headers=ADMIN).status_code == 200
    assert client.post(url, headers=ADMIN).status_code == 404
    assert Worker(pool, queue, TraceSimScorer(), consumer="w").step() == 1


def test_health_and_metrics(client, shop):
    assert client.get("/healthz").json()["status"] == "ok"
    assert client.get("/readyz").json() == {"postgres": "ok", "redis": "ok"}
    text = client.get("/metrics", headers=ADMIN).text
    assert "crash_dedupe_backlog 0" in text
    assert f'crash_dedupe_groups{{project="{shop["id"]}"}} 0' in text
