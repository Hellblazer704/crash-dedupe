"""Changes a person makes to groups. Each is recorded as a decision and can be undone."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from .db import Conn
from .ingest import count_frames, lock_project


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


def _group(conn: Conn, group_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM groups WHERE id = %s", (group_id,)).fetchone()
    if row is None:
        raise NotFound(f"no group {group_id}")
    return row


def _members(conn: Conn, group_id: int) -> list[int]:
    rows = conn.execute("SELECT id FROM signatures WHERE group_id = %s ORDER BY id", (group_id,))
    return [row["id"] for row in rows]


def _new_group(conn: Conn, project_id: int) -> int:
    row = conn.execute(
        "INSERT INTO groups (project_id) VALUES (%s) RETURNING id", (project_id,)
    ).fetchone()
    assert row is not None
    return int(row["id"])


def _separate(conn: Conn, a: int, b: int) -> None:
    conn.execute(
        "INSERT INTO separations VALUES (%s, %s) ON CONFLICT DO NOTHING", (min(a, b), max(a, b))
    )


def _unseparate(conn: Conn, a: int, b: int) -> None:
    conn.execute(
        "DELETE FROM separations WHERE a_group = %s AND b_group = %s", (min(a, b), max(a, b))
    )


def _separated(conn: Conn, a: int, b: int) -> bool:
    found = conn.execute(
        "SELECT 1 FROM separations WHERE a_group = %s AND b_group = %s", (min(a, b), max(a, b))
    ).fetchone()
    return found is not None


def _decide(
    conn: Conn,
    project_id: int,
    kind: str,
    moves: Sequence[tuple[int, int, int]],
    undoes: int | None = None,
) -> int:
    """Record a decision and carry out its (signature, from, to) moves."""
    row = conn.execute(
        "INSERT INTO decisions (project_id, kind, actor, undoes) VALUES (%s, %s, 'user', %s)"
        " RETURNING id",
        (project_id, kind, undoes),
    ).fetchone()
    assert row is not None
    touched = sorted({group for _, source, target in moves for group in (source, target)})
    count_frames(conn, project_id, touched, -1)
    for signature_id, source, target in moves:
        conn.execute(
            "INSERT INTO moves VALUES (%s, %s, %s, %s)", (row["id"], signature_id, source, target)
        )
        conn.execute("UPDATE signatures SET group_id = %s WHERE id = %s", (target, signature_id))
    count_frames(conn, project_id, touched, +1)
    return int(row["id"])


def merge(conn: Conn, source: int, target: int, *, force: bool = False) -> int:
    """Move everything in `source` to `target`. Returns the decision id."""
    with conn.transaction():
        project_id = _group(conn, source)["project_id"]
        if source == target:
            raise Conflict("a group can't be merged into itself")
        if _group(conn, target)["project_id"] != project_id:
            raise Conflict("the groups belong to different projects")
        lock_project(conn, project_id)
        members = _members(conn, source)
        if not members or not _members(conn, target):
            raise Conflict("one of the groups is empty, so it was merged earlier")
        if _separated(conn, source, target):
            if not force:
                raise Conflict("someone marked these groups as different bugs")
            _unseparate(conn, source, target)
        # What was known to differ from the source now differs from the target.
        for row in conn.execute(
            "SELECT a_group + b_group - %(g)s AS other FROM separations"
            " WHERE a_group = %(g)s OR b_group = %(g)s",
            {"g": source},
        ).fetchall():
            _separate(conn, row["other"], target)
        return _decide(conn, project_id, "merge", [(m, source, target) for m in members])


def split(conn: Conn, group_id: int, signature_ids: Sequence[int]) -> tuple[int, int]:
    """Move some signatures to a new group. Returns the decision and the new group."""
    with conn.transaction():
        project_id = _group(conn, group_id)["project_id"]
        lock_project(conn, project_id)
        members = set(_members(conn, group_id))
        chosen = sorted(set(signature_ids))
        if not set(chosen) <= members:
            raise Conflict("some of these signatures are not in the group")
        if not chosen or len(chosen) == len(members):
            raise Conflict("choose at least one signature, and leave at least one")
        target = _new_group(conn, project_id)
        _separate(conn, group_id, target)
        return _decide(conn, project_id, "split", [(m, group_id, target) for m in chosen]), target


def undo(conn: Conn, decision_id: int) -> int:
    """Put signatures back where a decision took them from. Returns the new decision id."""
    with conn.transaction():
        decision = conn.execute("SELECT * FROM decisions WHERE id = %s", (decision_id,)).fetchone()
        if decision is None:
            raise NotFound(f"no decision {decision_id}")
        if decision["kind"] == "undo":
            raise Conflict("an undo can't be undone, make the change again instead")
        project_id = decision["project_id"]
        lock_project(conn, project_id)
        if conn.execute("SELECT 1 FROM decisions WHERE undoes = %s", (decision_id,)).fetchone():
            raise Conflict("this decision was undone before")
        moves = conn.execute(
            "SELECT m.*, s.group_id FROM moves m JOIN signatures s ON s.id = m.signature_id"
            " WHERE decision_id = %s ORDER BY signature_id",
            (decision_id,),
        ).fetchall()
        if any(m["group_id"] != m["to_group"] for m in moves):
            raise Conflict("a later decision moved these signatures, undo that one first")
        target = moves[0]["to_group"]
        if decision["kind"] == "attach" and len(_members(conn, target)) == len(moves):
            raise Conflict("nothing else is left in the group, so there is nothing to undo")
        # A worker's first placement has no earlier group to return to.
        origin = moves[0]["from_group"] or _new_group(conn, project_id)
        if decision["kind"] == "split":
            _unseparate(conn, origin, target)
        else:
            _separate(conn, origin, target)
        back = [(m["signature_id"], target, origin) for m in moves]
        return _decide(conn, project_id, "undo", back, undoes=decision_id)


def answer_suggestion(conn: Conn, suggestion_id: int, accept: bool) -> int | None:
    """Merge the suggested groups, or record that they differ."""
    with conn.transaction():
        row = conn.execute(
            """
            SELECT q.*, s.group_id AS source, c.group_id AS target
            FROM suggestions q
            JOIN signatures s ON s.id = q.signature_id
            JOIN signatures c ON c.id = q.candidate_id
            WHERE q.id = %s
            """,
            (suggestion_id,),
        ).fetchone()
        if row is None:
            raise NotFound(f"no suggestion {suggestion_id}")
        lock_project(conn, row["project_id"])
        changed = conn.execute(
            "UPDATE suggestions SET status = %s WHERE id = %s AND status = 'pending'",
            ("accepted" if accept else "rejected", suggestion_id),
        )
        if changed.rowcount == 0:
            raise Conflict("this suggestion was answered before")
        if row["source"] == row["target"]:
            if accept:
                return None
            raise Conflict("these signatures are in one group now, split it instead")
        if accept:
            return merge(conn, row["source"], row["target"], force=True)
        _separate(conn, row["source"], row["target"])
        return None


def set_status(conn: Conn, group_id: int, status: str) -> None:
    with conn.transaction():
        _group(conn, group_id)
        conn.execute("UPDATE groups SET status = %s WHERE id = %s", (status, group_id))
