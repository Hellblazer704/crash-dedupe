"""Moves events from the queue to the store."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Sequence

import psycopg
from redis.exceptions import RedisError

from ..matcher import Scorer
from .db import Pool
from .ingest import write_events
from .queue import Message, Queue, decode

log = logging.getLogger(__name__)


class Worker:
    def __init__(
        self,
        pool: Pool,
        queue: Queue,
        scorer: Scorer,
        *,
        consumer: str,
        batch_size: int = 64,
        claim_after_ms: int = 30_000,
        max_deliveries: int = 5,
    ) -> None:
        self.pool = pool
        self.queue = queue
        self.scorer = scorer
        self.consumer = consumer
        self.batch_size = batch_size
        self.claim_after_ms = claim_after_ms
        self.max_deliveries = max_deliveries
        self._next_claim = 0.0

    def run(self, stop: threading.Event) -> None:
        self.queue.create()
        log.info("worker %s started with scorer %s", self.consumer, self.scorer.name)
        delay = 1.0
        while not stop.is_set():
            try:
                self.step(block_ms=1000)
                delay = 1.0
            except (RedisError, psycopg.OperationalError) as error:
                # Nothing was acknowledged, so nothing is lost. Wait for the server to return.
                log.warning("server unavailable, retrying in %.0f s: %s", delay, error)
                stop.wait(delay)
                delay = min(delay * 2, 30.0)
        log.info("worker %s stopped", self.consumer)

    def step(self, block_ms: int = 0) -> int:
        """Handle one batch. Returns the number of messages finished."""
        messages: list[Message] = []
        if time.monotonic() >= self._next_claim:
            messages = self.queue.take_over(self.consumer, self.batch_size, self.claim_after_ms)
            if not messages:
                self._next_claim = time.monotonic() + self.claim_after_ms / 2000
        if not messages:
            messages = self.queue.read(self.consumer, self.batch_size, block_ms or 1)
        return self._handle(messages)

    def _handle(self, messages: Sequence[Message]) -> int:
        if not messages:
            return 0
        try:
            self._store(messages)
        except (RedisError, psycopg.OperationalError):
            raise
        except Exception as error:
            if len(messages) == 1:
                return self._failed(messages[0], repr(error))
            # One bad event must not hold up the others.
            log.warning("batch of %d failed, trying them one by one", len(messages))
            return sum(self._handle([m]) for m in messages)
        return len(messages)

    def _store(self, messages: Sequence[Message]) -> None:
        events = [decode(m.payload) for m in messages]
        with self.pool.connection() as conn:
            stored = write_events(conn, events, self.scorer)
        # Dying here is safe: the messages come back, and their event ids are already stored.
        self.queue.done(messages)
        log.debug("stored %d of %d events", stored, len(messages))

    def _failed(self, message: Message, error: str) -> int:
        """Leave the message for another try, or set it aside after too many."""
        deliveries = self.queue.deliveries(message)
        if deliveries < self.max_deliveries:
            log.warning("event failed, try %d of %d: %s", deliveries, self.max_deliveries, error)
            return 0
        log.error("giving up on an event after %d tries: %s", deliveries, error)
        with self.pool.connection() as conn:
            conn.execute(
                "INSERT INTO dead_letters (payload, error, deliveries) VALUES (%s, %s, %s)",
                (message.payload, error, deliveries),
            )
        self.queue.done([message])
        return 1
