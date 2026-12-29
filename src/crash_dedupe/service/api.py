"""The HTTP API, and the built web page when there is one."""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Any, Literal

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints
from redis import Redis
from redis.exceptions import RedisError

from .. import ParseError, __version__, parse
from . import queries, triage
from .config import Settings, settings
from .db import Conn, Pool, migrate, open_pool
from .ingest import Event, now
from .queue import Queue, QueueFull, decode

log = logging.getLogger(__name__)

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
# PostgreSQL text can't hold NUL, so refuse it here instead of failing in the worker.
Label = Annotated[str, StringConstraints(min_length=1, max_length=200, pattern=r"^[^\x00]*$")]


class NewProject(BaseModel):
    name: Name


class NewEvent(BaseModel):
    trace: Annotated[str, Field(min_length=1, description="A stack trace as text")]
    event_id: Label | None = Field(
        None, description="Your id for this event. Sending the same id again has no effect."
    )
    occurred_at: AwareDatetime | None = None
    release: Label | None = None
    environment: Label | None = None


class EventBatch(BaseModel):
    events: Annotated[list[NewEvent], Field(min_length=1, max_length=500)]


class Merge(BaseModel):
    into: int
    force: bool = Field(False, description="Merge even if someone marked them as different bugs")


class Split(BaseModel):
    signature_ids: Annotated[list[int], Field(min_length=1, max_length=1000)]


class Status(BaseModel):
    status: Literal["open", "resolved", "ignored"]


def _hash(key: str) -> bytes:
    # Keys are 256 random bits, so a fast hash is enough. There is nothing to guess.
    return hashlib.sha256(key.encode()).digest()


bearer = HTTPBearer(auto_error=False)
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


def _token(credentials: HTTPAuthorizationCredentials | None) -> str:
    if credentials is None:
        raise HTTPException(401, "send a token in the Authorization header")
    return credentials.credentials


def connection(request: Request) -> Iterator[Conn]:
    pool: Pool = request.app.state.pool
    with pool.connection() as conn:
        yield conn


Db = Annotated[Conn, Depends(connection)]


def admin(request: Request, credentials: Credentials) -> None:
    expected = request.app.state.settings.admin_token.get_secret_value()
    if not hmac.compare_digest(_token(credentials).encode(), expected.encode()):
        raise HTTPException(403, "wrong admin token")


def sending_project(conn: Db, credentials: Credentials) -> int:
    row = conn.execute(
        "SELECT id FROM projects WHERE key_hash = %s", (_hash(_token(credentials)),)
    ).fetchone()
    if row is None:
        raise HTTPException(403, "unknown project key")
    return int(row["id"])


def _event(project_id: int, new: NewEvent, limit: int) -> Event:
    if len(new.trace.encode()) > limit:
        raise ValueError(f"the trace is larger than {limit} bytes")
    trace = new.trace.replace("\x00", "")
    parse(trace)
    current = now()
    occurred = new.occurred_at or current
    if occurred > current + timedelta(minutes=5):
        raise ValueError("occurred_at is in the future")
    if occurred < datetime(1970, 1, 1, tzinfo=UTC):
        raise ValueError("occurred_at is before 1970")
    event_id = new.event_id or uuid.uuid4().hex
    return Event(project_id, event_id, trace, occurred, new.release, new.environment)


def create_app(config: Settings | None = None) -> FastAPI:
    config = config or settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        pool = open_pool(config.database_url, config.pool_size)
        redis = Redis.from_url(config.redis_url, decode_responses=True)
        try:
            migrate(pool)
            app.state.pool = pool
            app.state.settings = config
            app.state.queue = Queue(redis, config.stream, config.max_backlog)
            app.state.queue.create()
            yield
        finally:
            pool.close()
            redis.close()

    app = FastAPI(title="crash-dedupe", version=__version__, lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    def invalid(_: Request, error: RequestValidationError) -> JSONResponse:
        # The default answer repeats the input. That fails for text that isn't valid Unicode, and
        # would copy traces into the sender's logs.
        details = [{k: e[k] for k in ("type", "loc", "msg")} for e in error.errors()]
        return JSONResponse({"detail": details}, 422)

    @app.exception_handler(triage.NotFound)
    def not_found(_: Request, error: triage.NotFound) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, 404)

    @app.exception_handler(triage.Conflict)
    def conflict(_: Request, error: triage.Conflict) -> JSONResponse:
        return JSONResponse({"detail": str(error)}, 409)

    @app.exception_handler(QueueFull)
    @app.exception_handler(RedisError)
    def busy(_: Request, error: Exception) -> JSONResponse:
        log.warning("refused events: %r", error)
        return JSONResponse(
            {"detail": "can't accept events now, try again later"}, 503, {"Retry-After": "5"}
        )

    @app.post("/api/v1/events", status_code=202, tags=["ingest"])
    def send_events(
        batch: EventBatch, request: Request, project: Annotated[int, Depends(sending_project)]
    ) -> dict[str, list[str]]:
        """Queue events. Either all are accepted or none."""
        events = []
        for i, new in enumerate(batch.events):
            try:
                events.append(_event(project, new, config.max_trace_bytes))
            except (ParseError, ValueError) as error:
                raise HTTPException(422, f"events[{i}]: {error}") from error
        request.app.state.queue.put(events)
        return {"event_ids": [e.event_id for e in events]}

    manage = {"dependencies": [Depends(admin)], "tags": ["triage"]}

    @app.get("/api/v1/projects", **manage)  # type: ignore[arg-type]
    def list_projects(conn: Db) -> list[dict[str, Any]]:
        return queries.projects(conn)

    @app.post("/api/v1/projects", status_code=201, **manage)  # type: ignore[arg-type]
    def create_project(new: NewProject, conn: Db) -> dict[str, Any]:
        """The key is shown once. Only its hash is stored."""
        key = f"cd_{secrets.token_urlsafe(32)}"
        try:
            row = conn.execute(
                "INSERT INTO projects (name, key_hash) VALUES (%s, %s) RETURNING id",
                (new.name, _hash(key)),
            ).fetchone()
        except psycopg.errors.UniqueViolation as error:
            raise HTTPException(409, "a project with this name exists") from error
        assert row is not None
        return {"id": row["id"], "name": new.name, "key": key}

    @app.get("/api/v1/projects/{project_id}/groups", **manage)  # type: ignore[arg-type]
    def list_groups(
        project_id: int,
        conn: Db,
        status: Literal["open", "resolved", "ignored"] | None = None,
        q: Annotated[str, Query(max_length=200)] = "",
        sort: Literal["last_seen", "first_seen", "events"] = "last_seen",
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, Any]:
        rows, total = queries.groups(conn, project_id, status, q, sort, limit, offset)
        return {"groups": rows, "total": total}

    @app.get("/api/v1/groups/{group_id}", **manage)  # type: ignore[arg-type]
    def get_group(group_id: int, conn: Db) -> dict[str, Any]:
        return queries.group(conn, group_id)

    @app.patch("/api/v1/groups/{group_id}", **manage)  # type: ignore[arg-type]
    def set_status(group_id: int, change: Status, conn: Db) -> dict[str, str]:
        triage.set_status(conn, group_id, change.status)
        return {"status": change.status}

    @app.post("/api/v1/groups/{group_id}/merge", **manage)  # type: ignore[arg-type]
    def merge(group_id: int, change: Merge, conn: Db) -> dict[str, int]:
        return {"decision_id": triage.merge(conn, group_id, change.into, force=change.force)}

    @app.post("/api/v1/groups/{group_id}/split", **manage)  # type: ignore[arg-type]
    def split(group_id: int, change: Split, conn: Db) -> dict[str, int]:
        decision, new_group = triage.split(conn, group_id, change.signature_ids)
        return {"decision_id": decision, "new_group_id": new_group}

    @app.get("/api/v1/projects/{project_id}/suggestions", **manage)  # type: ignore[arg-type]
    def list_suggestions(
        project_id: int, conn: Db, limit: Annotated[int, Query(ge=1, le=200)] = 50
    ) -> list[dict[str, Any]]:
        return queries.suggestions(conn, project_id, limit)

    @app.post("/api/v1/suggestions/{suggestion_id}/{answer}", **manage)  # type: ignore[arg-type]
    def answer_suggestion(
        suggestion_id: int, answer: Literal["accept", "reject"], conn: Db
    ) -> dict[str, int | None]:
        return {"decision_id": triage.answer_suggestion(conn, suggestion_id, answer == "accept")}

    @app.get("/api/v1/projects/{project_id}/decisions", **manage)  # type: ignore[arg-type]
    def list_decisions(
        project_id: int,
        conn: Db,
        group: int | None = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> list[dict[str, Any]]:
        return queries.decisions(conn, project_id, group, limit)

    @app.post("/api/v1/decisions/{decision_id}/undo", **manage)  # type: ignore[arg-type]
    def undo(decision_id: int, conn: Db) -> dict[str, int]:
        return {"decision_id": triage.undo(conn, decision_id)}

    @app.get("/api/v1/dead-letters", **manage)  # type: ignore[arg-type]
    def list_dead_letters(
        conn: Db, limit: Annotated[int, Query(ge=1, le=200)] = 50
    ) -> list[dict[str, Any]]:
        return queries.dead_letters(conn, limit)

    @app.post("/api/v1/dead-letters/{letter_id}/retry", **manage)  # type: ignore[arg-type]
    def retry_dead_letter(letter_id: int, request: Request, conn: Db) -> dict[str, bool]:
        with conn.transaction():
            row = conn.execute(
                "DELETE FROM dead_letters WHERE id = %s RETURNING payload", (letter_id,)
            ).fetchone()
            if row is None:
                raise triage.NotFound(f"no dead letter {letter_id}")
            # If this fails, the delete is rolled back. A repeat is harmless.
            request.app.state.queue.put([decode(row["payload"])])
        return {"queued": True}

    @app.get("/healthz", tags=["operations"])
    def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/readyz", tags=["operations"])
    def readyz(request: Request, response: Response) -> dict[str, str]:
        checks = {}
        try:
            with request.app.state.pool.connection(timeout=2) as conn:
                conn.execute("SELECT 1")
            checks["postgres"] = "ok"
        except Exception:
            checks["postgres"] = "unavailable"
        try:
            request.app.state.queue.redis.ping()
            checks["redis"] = "ok"
        except RedisError:
            checks["redis"] = "unavailable"
        if set(checks.values()) != {"ok"}:
            response.status_code = 503
        return checks

    @app.get(
        "/metrics",
        tags=["operations"],
        response_class=PlainTextResponse,
        dependencies=[Depends(admin)],
    )
    def metrics(request: Request, conn: Db) -> str:
        """Prometheus text. Scrape it with the admin token."""
        letters = conn.execute("SELECT count(*) AS n FROM dead_letters").fetchone()
        assert letters is not None
        lines = [
            "# TYPE crash_dedupe_backlog gauge",
            f"crash_dedupe_backlog {request.app.state.queue.backlog()}",
            "# TYPE crash_dedupe_dead_letters gauge",
            f"crash_dedupe_dead_letters {letters['n']}",
            "# TYPE crash_dedupe_events_total counter",
            "# TYPE crash_dedupe_signatures gauge",
            "# TYPE crash_dedupe_groups gauge",
        ]
        for row in queries.projects(conn):
            label = f'{{project="{row["id"]}"}}'
            lines.append(f"crash_dedupe_events_total{label} {row['events']}")
            lines.append(f"crash_dedupe_signatures{label} {row['signatures']}")
            lines.append(f"crash_dedupe_groups{label} {row['groups']}")
        return "\n".join(lines) + "\n"

    page = Path(str(files("crash_dedupe.service"))) / "static"
    if (page / "index.html").exists():
        app.mount("/", StaticFiles(directory=page, html=True), name="page")
    return app
