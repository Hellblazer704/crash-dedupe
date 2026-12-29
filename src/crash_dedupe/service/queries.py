"""What the API reads."""

from __future__ import annotations

from typing import Any

from .db import Conn
from .triage import NotFound

Row = dict[str, Any]

_SORTS = {
    "last_seen": "last_seen DESC",
    "first_seen": "first_seen DESC",
    "events": "events DESC",
}


def projects(conn: Conn) -> list[Row]:
    return conn.execute(
        """
        SELECT p.id, p.name, p.created_at, count(s.id) AS signatures,
               count(DISTINCT s.group_id) AS groups,
               coalesce(sum(s.event_count), 0)::bigint AS events
        FROM projects p LEFT JOIN signatures s ON s.project_id = p.id
        GROUP BY p.id ORDER BY p.name
        """
    ).fetchall()


def groups(
    conn: Conn, project_id: int, status: str | None, search: str, sort: str, limit: int, offset: int
) -> tuple[list[Row], int]:
    # The most frequent signature gives the group its title.
    rows = conn.execute(
        f"""
        WITH g AS (
            SELECT g.id, g.status, g.regressed_at,
                   sum(s.event_count)::bigint AS events,
                   count(*) AS signatures,
                   min(s.first_seen) AS first_seen,
                   max(s.last_seen) AS last_seen,
                   (array_agg(s.id ORDER BY s.event_count DESC, s.id))[1] AS main
            FROM groups g JOIN signatures s ON s.group_id = g.id
            WHERE g.project_id = %(project)s
              AND (%(status)s::text IS NULL OR g.status = %(status)s)
            GROUP BY g.id
            HAVING %(search)s = '' OR bool_or(
                position(lower(%(search)s) IN
                         lower(s.message || ' ' || s.types::text || ' ' || s.frames::text)) > 0)
        )
        SELECT g.id, g.status, g.regressed_at, g.events, g.signatures, g.first_seen, g.last_seen,
               s.types[1] AS type, s.message, s.frames[1] AS top_frame, s.language,
               count(*) OVER () AS total
        FROM g JOIN signatures s ON s.id = g.main
        ORDER BY {_SORTS[sort]}, g.id DESC LIMIT %(limit)s OFFSET %(offset)s
        """,  # sort comes from the fixed table above
        {
            "project": project_id,
            "status": status,
            "search": search,
            "limit": limit,
            "offset": offset,
        },
    ).fetchall()
    total = rows[0]["total"] if rows else 0
    for row in rows:
        del row["total"]
    return rows, total


def group(conn: Conn, group_id: int) -> Row:
    row = conn.execute(
        "SELECT id, project_id, status, regressed_at, created_at FROM groups WHERE id = %s",
        (group_id,),
    ).fetchone()
    if row is None:
        raise NotFound(f"no group {group_id}")
    # Why is each signature here? The latest decision that moved it says so.
    row["signatures"] = conn.execute(
        """
        SELECT s.id, s.language, s.types, s.frames, s.message, s.example, s.event_count,
               s.first_seen, s.last_seen, d.id AS decision_id, d.kind AS decision_kind,
               d.score, d.explanation,
               (SELECT frames FROM signatures
                WHERE id = (d.explanation->>'matched_signature')::bigint) AS matched_frames
        FROM signatures s
        LEFT JOIN LATERAL (
            SELECT d.* FROM moves m JOIN decisions d ON d.id = m.decision_id
            WHERE m.signature_id = s.id ORDER BY d.id DESC LIMIT 1
        ) d ON true
        WHERE s.group_id = %s ORDER BY s.event_count DESC, s.id
        """,
        (group_id,),
    ).fetchall()
    row["moved_to"] = None
    if not row["signatures"]:
        moved = conn.execute(
            "SELECT to_group FROM moves WHERE from_group = %s ORDER BY decision_id DESC LIMIT 1",
            (group_id,),
        ).fetchone()
        row["moved_to"] = moved["to_group"] if moved else None
    row["recent_events"] = conn.execute(
        """
        SELECT e.event_id, e.signature_id, e.occurred_at, e.message, e.release, e.environment
        FROM signatures s CROSS JOIN LATERAL (
            SELECT * FROM events WHERE signature_id = s.id ORDER BY occurred_at DESC LIMIT 20
        ) e
        WHERE s.group_id = %s ORDER BY e.occurred_at DESC LIMIT 20
        """,
        (group_id,),
    ).fetchall()
    return row


def suggestions(conn: Conn, project_id: int, limit: int) -> list[Row]:
    return conn.execute(
        """
        SELECT q.id, q.score, q.explanation, q.created_at,
               s.group_id, s.types[1] AS type, s.message, s.frames, s.event_count,
               c.group_id AS candidate_group_id, c.types[1] AS candidate_type,
               c.message AS candidate_message, c.frames AS candidate_frames,
               c.event_count AS candidate_event_count
        FROM suggestions q
        JOIN signatures s ON s.id = q.signature_id
        JOIN signatures c ON c.id = q.candidate_id
        WHERE q.project_id = %s AND q.status = 'pending' AND s.group_id <> c.group_id
          AND NOT EXISTS (
              SELECT 1 FROM separations
              WHERE a_group = least(s.group_id, c.group_id)
                AND b_group = greatest(s.group_id, c.group_id))
        ORDER BY q.score DESC, q.id LIMIT %s
        """,
        (project_id, limit),
    ).fetchall()


def decisions(conn: Conn, project_id: int, group_id: int | None, limit: int) -> list[Row]:
    return conn.execute(
        """
        SELECT d.id, d.kind, d.actor, d.score, d.explanation, d.undoes, d.created_at,
               u.id AS undone_by, m.moves
        FROM decisions d
        LEFT JOIN decisions u ON u.undoes = d.id
        JOIN LATERAL (
            SELECT json_agg(json_build_object('signature_id', signature_id,
                                              'from_group', from_group, 'to_group', to_group)
                            ORDER BY signature_id) AS moves,
                   bool_or(from_group = %(group)s OR to_group = %(group)s) AS touches
            FROM moves WHERE decision_id = d.id
        ) m ON true
        WHERE d.project_id = %(project)s AND (%(group)s::bigint IS NULL OR m.touches)
        ORDER BY d.id DESC LIMIT %(limit)s
        """,
        {"project": project_id, "group": group_id, "limit": limit},
    ).fetchall()


def dead_letters(conn: Conn, limit: int) -> list[Row]:
    return conn.execute("SELECT * FROM dead_letters ORDER BY id DESC LIMIT %s", (limit,)).fetchall()
