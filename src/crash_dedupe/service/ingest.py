"""Write a batch of events to PostgreSQL, grouping signatures not seen before.

Redis delivers each message at least once, so a batch may arrive twice, and two workers may hold
parts of the same batch. Two rules make that harmless:

* An event is written with its id as the key, and counters move only for rows really inserted.
* Locks are taken in one global order: projects, then events, then signatures. Workers can wait
  for each other but never in a circle.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

from psycopg.types.json import Jsonb

from ..index import MAX_POSTINGS, QUERY_FRAMES
from ..matcher import Decision, Scorer, decide
from ..normalize import Signature, signature
from ..parse import parse
from ..similarity import FrameStats
from .db import Conn

CANDIDATES = 50
AMBIGUITY_MARGIN = 0.05


@dataclass(frozen=True, slots=True)
class Event:
    project_id: int
    event_id: str
    trace: str
    occurred_at: datetime
    release: str | None = None
    environment: str | None = None


@dataclass(slots=True)
class _Parsed:
    event: Event
    signature: Signature
    language: str
    message: str


def frame_hash(frame: str) -> int:
    return int.from_bytes(hashlib.blake2b(frame.encode(), digest_size=8).digest(), signed=True)


def lock_project(conn: Conn, project_id: int) -> None:
    """Allow one transaction at a time to change this project's groups."""
    conn.execute("SELECT pg_advisory_xact_lock(1, %s::int)", (project_id,))


def candidates(
    conn: Conn, project_id: int, new: Signature
) -> tuple[FrameStats, list[dict[str, Any]]]:
    """The same search as `index.MemoryIndex.candidates`, as SQL."""
    hashes = {frame_hash(f): f for f in new.frames}
    project = conn.execute(
        "SELECT live_groups FROM projects WHERE id = %s", (project_id,)
    ).fetchone()
    assert project is not None
    counts = {
        hashes[row["frame_hash"]]: row["groups"]
        for row in conn.execute(
            "SELECT frame_hash, groups FROM frame_counts"
            " WHERE project_id = %s AND frame_hash = ANY(%s)",
            (project_id, list(hashes)),
        )
    }
    stats = FrameStats(project["live_groups"], counts)
    order = {f: i for i, f in enumerate(dict.fromkeys(new.frames))}
    rarest = sorted(counts, key=lambda f: (counts[f], order[f]))[:QUERY_FRAMES]
    picked = [f for n, f in enumerate(rarest) if n == 0 or counts[f] <= MAX_POSTINGS]
    if not picked:
        return stats, []
    rows = conn.execute(
        """
        SELECT s.id, s.group_id, s.types, s.frames, s.message
        FROM (
            SELECT p.signature_id, sum(q.rarity) AS score
            FROM unnest(%s::bigint[], %s::float8[]) AS q (frame_hash, rarity)
            CROSS JOIN LATERAL (
                SELECT signature_id FROM postings
                WHERE project_id = %s AND frame_hash = q.frame_hash
                ORDER BY signature_id DESC LIMIT %s
            ) p
            GROUP BY p.signature_id
            ORDER BY score DESC, p.signature_id DESC
            LIMIT %s
        ) best JOIN signatures s ON s.id = best.signature_id
        ORDER BY best.score DESC, s.id DESC
        """,
        (
            [frame_hash(f) for f in picked],
            [stats.rarity(f) for f in picked],
            project_id,
            MAX_POSTINGS,
            CANDIDATES,
        ),
    ).fetchall()
    # Scoring needs the rarity of the candidates' frames too, not only of the new trace's.
    others = {f for row in rows for f in row["frames"]} - set(new.frames)
    by_hash = {frame_hash(f): f for f in others}
    for row in conn.execute(
        "SELECT frame_hash, groups FROM frame_counts"
        " WHERE project_id = %s AND frame_hash = ANY(%s)",
        (project_id, list(by_hash)),
    ):
        counts[by_hash[row["frame_hash"]]] = row["groups"]
    return stats, rows


def count_frames(conn: Conn, project_id: int, group_ids: list[int], sign: int) -> None:
    """Add (+1) or remove (-1) what these groups contribute to the frame counts.

    Call it with -1 before moving signatures between groups and with +1 after. That keeps the
    counts exact and reads only the groups involved. The project lock must be held.
    """
    conn.execute(
        """
        INSERT INTO frame_counts
        SELECT %(project)s, frame_hash, %(sign)s * count(DISTINCT s.group_id)
        FROM signatures s JOIN postings p
          ON p.signature_id = s.id AND p.project_id = s.project_id
        WHERE s.group_id = ANY(%(groups)s)
        GROUP BY frame_hash
        ON CONFLICT (project_id, frame_hash)
        DO UPDATE SET groups = frame_counts.groups + excluded.groups
        """,
        {"project": project_id, "groups": group_ids, "sign": sign},
    )
    conn.execute(
        """
        UPDATE projects SET live_groups = live_groups + %(sign)s * (
            SELECT count(DISTINCT group_id) FROM signatures WHERE group_id = ANY(%(groups)s))
        WHERE id = %(project)s
        """,
        {"project": project_id, "groups": group_ids, "sign": sign},
    )


def _to_signature(row: dict[str, Any]) -> Signature:
    return Signature(tuple(row["types"]), tuple(row["frames"]), row["message"])


def explanation(decision: Decision, candidate_id: int, scorer: Scorer) -> dict[str, Any]:
    return {
        "scorer": scorer.name,
        "threshold": scorer.attach,
        "matched_signature": candidate_id,
        "shared_frames": [asdict(s) for s in decision.shared],
    }


def _is_ambiguous(
    conn: Conn, decision: Decision, rows: Sequence[dict[str, Any]], best_group: int
) -> bool:
    """Is a group that a person separated from the best one almost as good a match?"""
    close = {
        row["group_id"]
        for row, score in zip(rows, decision.scores, strict=True)
        if score >= decision.score - AMBIGUITY_MARGIN and row["group_id"] != best_group
    }
    if not close:
        return False
    found = conn.execute(
        "SELECT 1 FROM separations WHERE (a_group = %(g)s AND b_group = ANY(%(c)s))"
        " OR (b_group = %(g)s AND a_group = ANY(%(c)s)) LIMIT 1",
        {"g": best_group, "c": list(close)},
    ).fetchone()
    return found is not None


def _add_signature(conn: Conn, item: _Parsed, scorer: Scorer) -> int:
    """Group a new signature and return its id. The project lock must be held."""
    project_id, new = item.event.project_id, item.signature
    stats, rows = candidates(conn, project_id, new)
    decision = decide(new, [_to_signature(r) for r in rows], stats, scorer)
    best = rows[decision.candidate] if decision.candidate is not None else None
    attach = (
        decision.kind == "attach"
        and best is not None
        and not _is_ambiguous(conn, decision, rows, best["group_id"])
    )
    if attach and best is not None:
        group_id = best["group_id"]
        count_frames(conn, project_id, [group_id], -1)
    else:
        row = conn.execute(
            "INSERT INTO groups (project_id) VALUES (%s) RETURNING id", (project_id,)
        ).fetchone()
        assert row is not None
        group_id = row["id"]
    row = conn.execute(
        """
        INSERT INTO signatures (project_id, group_id, fingerprint, language, types, frames,
                                message, example, first_seen, last_seen)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
        """,
        (
            project_id,
            group_id,
            new.fingerprint,
            item.language,
            list(new.types),
            list(new.frames),
            new.message,
            item.event.trace,
            item.event.occurred_at,
            item.event.occurred_at,
        ),
    ).fetchone()
    assert row is not None
    signature_id: int = row["id"]
    if best is not None and decision.kind != "new":
        why = Jsonb(explanation(decision, best["id"], scorer))
        if attach:
            conn.execute(
                """
                WITH d AS (
                    INSERT INTO decisions (project_id, kind, actor, score, explanation)
                    VALUES (%s, 'attach', 'worker', %s, %s) RETURNING id
                )
                INSERT INTO moves SELECT id, %s, NULL, %s FROM d
                """,
                (project_id, decision.score, why, signature_id, group_id),
            )
        else:
            conn.execute(
                "INSERT INTO suggestions"
                " (project_id, signature_id, candidate_id, score, explanation)"
                " VALUES (%s, %s, %s, %s, %s)",
                (project_id, signature_id, best["id"], decision.score, why),
            )
    hashes = sorted({frame_hash(f) for f in new.frames})
    conn.execute(
        "INSERT INTO postings SELECT %s, unnest(%s::bigint[]), %s",
        (project_id, hashes, signature_id),
    )
    count_frames(conn, project_id, [group_id], +1)
    return signature_id


def _known_signatures(conn: Conn, project_id: int, fingerprints: list[str]) -> dict[str, int]:
    rows = conn.execute(
        "SELECT fingerprint, id FROM signatures WHERE project_id = %s AND fingerprint = ANY(%s)",
        (project_id, fingerprints),
    )
    return {row["fingerprint"]: row["id"] for row in rows}


def _parse(event: Event) -> _Parsed:
    trace = parse(event.trace)
    return _Parsed(event, signature(trace), trace.language, trace.root.message[:1000])


def write_events(conn: Conn, events: Sequence[Event], scorer: Scorer) -> int:
    """Store events in one transaction. Returns how many were not stored before."""
    by_project: dict[int, dict[str, Event]] = defaultdict(dict)
    for event in events:
        by_project[event.project_id].setdefault(event.event_id, event)

    with conn.transaction():
        signature_of: dict[tuple[int, str], int] = {}
        parsed: list[_Parsed] = []
        for project_id in sorted(by_project):
            wanted = by_project[project_id]
            stored = conn.execute(
                "SELECT event_id FROM events WHERE project_id = %s AND event_id = ANY(%s)",
                (project_id, list(wanted)),
            )
            for row in stored:
                del wanted[row["event_id"]]
            items = [_parse(e) for e in wanted.values()]
            parsed += items
            first = {i.signature.fingerprint: i for i in reversed(items)}
            known = _known_signatures(conn, project_id, list(first))
            if missing := [
                f for f in dict.fromkeys(i.signature.fingerprint for i in items) if f not in known
            ]:
                lock_project(conn, project_id)
                # Another worker may have added some while we waited for the lock.
                known |= _known_signatures(conn, project_id, missing)
                for fingerprint in missing:
                    if fingerprint not in known:
                        known[fingerprint] = _add_signature(conn, first[fingerprint], scorer)
            signature_of |= {(project_id, f): s for f, s in known.items()}
        if not parsed:
            return 0
        parsed.sort(key=lambda i: (i.event.project_id, i.event.event_id))
        rows = [
            (
                i.event.project_id,
                i.event.event_id,
                signature_of[i.event.project_id, i.signature.fingerprint],
                i.event.occurred_at,
                i.message,
                i.event.release,
                i.event.environment,
            )
            for i in parsed
        ]
        inserted = conn.execute(
            """
            INSERT INTO events
            SELECT * FROM unnest(%s::bigint[], %s::text[], %s::bigint[], %s::timestamptz[],
                                 %s::text[], %s::text[], %s::text[])
            ON CONFLICT DO NOTHING RETURNING signature_id, occurred_at
            """,
            [list(column) for column in zip(*rows, strict=True)],
        ).fetchall()
        _count(conn, inserted)
        return len(inserted)


def _count(conn: Conn, inserted: list[dict[str, Any]]) -> None:
    times: dict[int, list[datetime]] = defaultdict(list)
    for row in inserted:
        times[row["signature_id"]].append(row["occurred_at"])
    if not times:
        return
    ids = sorted(times)
    # An UPDATE locks rows in whatever order it meets them, so lock them in id order first.
    # NO KEY matters: inserting events took a shared key lock on these rows, through the foreign
    # key, and so did every other worker with the same signature. A plain FOR UPDATE conflicts
    # with those, and two workers would each wait for the other to let go.
    conn.execute(
        "SELECT 1 FROM signatures WHERE id = ANY(%s) ORDER BY id FOR NO KEY UPDATE", (ids,)
    )
    conn.execute(
        """
        UPDATE signatures s SET
            event_count = event_count + n,
            first_seen = least(first_seen, low),
            last_seen = greatest(last_seen, high)
        FROM unnest(%s::bigint[], %s::bigint[], %s::timestamptz[], %s::timestamptz[])
             AS u (id, n, low, high)
        WHERE s.id = u.id
        """,
        (
            ids,
            [len(times[i]) for i in ids],
            [min(times[i]) for i in ids],
            [max(times[i]) for i in ids],
        ),
    )
    # A resolved bug that happens again isn't resolved.
    conn.execute(
        """
        UPDATE groups SET status = 'open', regressed_at = now()
        WHERE status = 'resolved' AND id IN (
            SELECT g.id FROM groups g JOIN signatures s ON s.group_id = g.id
            WHERE s.id = ANY(%s) AND g.status = 'resolved' ORDER BY g.id FOR NO KEY UPDATE OF g
        )
        """,
        (ids,),
    )


def now() -> datetime:
    return datetime.now(UTC)
