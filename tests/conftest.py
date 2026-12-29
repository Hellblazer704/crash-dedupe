from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest

DATABASE = os.environ.get("CRASH_DEDUPE_TEST_DATABASE_URL")
REDIS = os.environ.get("CRASH_DEDUPE_TEST_REDIS_URL")


def java(*functions: str, kind: str = "java.lang.IllegalStateException", message: str = "x") -> str:
    lines = "".join(f"\n\tat {f}(File.java:{i + 1})" for i, f in enumerate(functions))
    return f"{kind}: {message}{lines}"


CHECKOUT = [f"com.shop.Checkout.{m}" for m in ("total", "discount", "submit", "handle", "route")]
SEARCH = [f"com.shop.Search.{m}" for m in ("parse", "query", "rank", "handle", "route")]
WHEN = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    """A new database for this test run, dropped afterwards."""
    if not DATABASE:
        pytest.skip("set CRASH_DEDUPE_TEST_DATABASE_URL and CRASH_DEDUPE_TEST_REDIS_URL")
    import psycopg
    from psycopg.conninfo import make_conninfo

    name = f"crash_dedupe_test_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(DATABASE, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
        yield make_conninfo(DATABASE, dbname=name)
        conn.execute(f'DROP DATABASE "{name}" WITH (FORCE)')


@pytest.fixture(scope="session")
def pool(database_url):
    from crash_dedupe.service.db import migrate, open_pool

    with open_pool(database_url, 10) as pool:
        migrate(pool)
        yield pool


@pytest.fixture
def project(pool) -> int:
    with pool.connection() as conn:
        name = uuid.uuid4().hex
        row = conn.execute(
            "INSERT INTO projects (name, key_hash) VALUES (%s, %s) RETURNING id",
            (name, name.encode()),
        ).fetchone()
    return row["id"]


@pytest.fixture
def queue():
    if not REDIS:
        pytest.skip("set CRASH_DEDUPE_TEST_REDIS_URL")
    from redis import Redis

    from crash_dedupe.service.queue import Queue

    redis = Redis.from_url(REDIS, decode_responses=True)
    queue = Queue(redis, f"test:{uuid.uuid4().hex}", 1000)
    queue.create()
    yield queue
    redis.delete(queue.stream)
    redis.close()
