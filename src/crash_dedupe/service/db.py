"""Connections and schema migrations."""

from __future__ import annotations

import logging
from importlib.resources import files
from typing import Any

from psycopg import Connection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool

log = logging.getLogger(__name__)

Conn = Connection[DictRow]
Pool = ConnectionPool[Conn]

_MIGRATION_LOCK = 0x63726173


def open_pool(url: str, size: int) -> Pool:
    options: dict[str, Any] = {"row_factory": dict_row}
    return ConnectionPool(
        url, min_size=1, max_size=size, kwargs=options, connection_class=Connection[DictRow]
    )


def migrate(pool: Pool) -> list[str]:
    """Apply new migrations in name order. Safe to run from several processes at once."""
    folder = files("crash_dedupe.service") / "migrations"
    scripts = sorted((f for f in folder.iterdir() if f.name.endswith(".sql")), key=lambda f: f.name)
    applied = []
    with pool.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_MIGRATION_LOCK,))
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations"
            " (name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {row["name"] for row in conn.execute("SELECT name FROM schema_migrations")}
        for script in scripts:
            if script.name not in done:
                conn.execute(script.read_bytes())
                conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (script.name,))
                applied.append(script.name)
                log.info("applied migration %s", script.name)
    return applied
