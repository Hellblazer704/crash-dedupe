"""The Redis stream between the API and the workers."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, cast

from redis import Redis
from redis.exceptions import ResponseError

from .ingest import Event

GROUP = "workers"


@dataclass(frozen=True, slots=True)
class Message:
    id: str
    payload: str


class QueueFull(Exception):
    pass


def encode(event: Event) -> str:
    return json.dumps({**asdict(event), "occurred_at": event.occurred_at.isoformat()})


def decode(payload: str) -> Event:
    data = json.loads(payload)
    return Event(**{**data, "occurred_at": datetime.fromisoformat(data["occurred_at"])})


def _messages(entries: Any) -> list[Message]:
    # A message deleted while it was pending comes back without fields.
    return [Message(key, fields["event"]) for key, fields in entries if fields]


class Queue:
    """At-least-once delivery.

    A message stays in the stream until its worker has committed it to PostgreSQL. The stream's
    length is therefore the backlog, and it's what we limit.
    """

    def __init__(self, redis: Redis, stream: str, max_backlog: int) -> None:
        self.redis = redis
        self.stream = stream
        self.max_backlog = max_backlog

    def create(self) -> None:
        try:
            self.redis.xgroup_create(self.stream, GROUP, id="0", mkstream=True)
        except ResponseError as error:
            if "BUSYGROUP" not in str(error):
                raise

    def backlog(self) -> int:
        return self.redis.xlen(self.stream)

    def put(self, events: Sequence[Event]) -> None:
        if self.backlog() + len(events) > self.max_backlog:
            raise QueueFull
        with self.redis.pipeline(transaction=True) as pipe:
            for event in events:
                pipe.xadd(self.stream, {"event": encode(event)})
            pipe.execute()

    def read(self, consumer: str, count: int, block_ms: int) -> list[Message]:
        reply = cast(
            Any,
            self.redis.xreadgroup(GROUP, consumer, {self.stream: ">"}, count=count, block=block_ms),
        )
        return _messages(reply[0][1]) if reply else []

    def take_over(self, consumer: str, count: int, idle_ms: int) -> list[Message]:
        """Claim messages whose worker has been silent for `idle_ms`."""
        reply = cast(
            Any,
            self.redis.xautoclaim(
                self.stream, GROUP, consumer, min_idle_time=idle_ms, start_id="0-0", count=count
            ),
        )
        return _messages(reply[1])

    def deliveries(self, message: Message) -> int:
        rows = cast(
            Any, self.redis.xpending_range(self.stream, GROUP, message.id, message.id, count=1)
        )
        return int(rows[0]["times_delivered"]) if rows else 1

    def done(self, messages: Sequence[Message]) -> None:
        if not messages:
            return
        ids = [m.id for m in messages]
        with self.redis.pipeline(transaction=True) as pipe:
            pipe.xack(self.stream, GROUP, *ids)
            pipe.xdel(self.stream, *ids)
            pipe.execute()
