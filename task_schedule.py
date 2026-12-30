"""Shared action-plan calendar adaptation algorithm.

The caller supplies the SQL executor so SQLite and PostgreSQL keep their
existing placeholder handling while sharing one scheduling policy.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime, timedelta, timezone


def rebalance_overdue_tasks_in_transaction(conn, user_id: int, now: datetime, execute) -> int:
    """Move overdue, unlocked actions forward without crossing fixed schedule barriers."""
    def iso(value: datetime) -> str:
        return value.astimezone(timezone.utc).isoformat()

    rows = execute(
        conn,
        "SELECT task_id,title,due_at,schedule_locked FROM action_tasks "
        "WHERE user_id=? AND status='open' ORDER BY due_at,created_at,task_id",
        (user_id,),
    ).fetchall()
    if not rows:
        return 0

    checkpoint_re = re.compile(r"^Контрольная точка\s+(30|60|90)\s+дней:", re.IGNORECASE)
    parsed = []
    fixed_barriers = []
    has_overdue = False
    for row in rows:
        due = datetime.fromisoformat(row["due_at"])
        if due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        is_checkpoint = bool(checkpoint_re.match(row["title"].strip()))
        is_locked = bool(row["schedule_locked"])
        parsed.append((row, due, is_checkpoint, is_locked))
        if (is_checkpoint or is_locked) and due > now:
            fixed_barriers.append(due)
        if due < now and not is_locked and not is_checkpoint:
            has_overdue = True
    if not has_overdue:
        return 0
    fixed_barriers.sort()

    cursor = now + timedelta(days=1)
    changed = 0
    for row, due, is_checkpoint, is_locked in parsed:
        if is_checkpoint or is_locked:
            cursor = max(cursor, due + timedelta(days=1))
            continue

        if due < cursor:
            candidate = cursor
            next_barrier = next(
                (point for point in fixed_barriers if point > now and candidate.date() >= point.date()),
                None,
            )
            if next_barrier is not None:
                candidate = next_barrier - timedelta(days=1)
            if candidate < cursor or candidate <= due or candidate <= now:
                cursor = max(cursor, due + timedelta(days=1))
                continue

            new_due_at = iso(candidate)
            updated = execute(
                conn,
                "UPDATE action_tasks SET due_at=?,task_revision=task_revision+1 "
                "WHERE task_id=? AND user_id=? AND status='open' "
                "AND due_at=? AND schedule_locked=0",
                (new_due_at, row["task_id"], user_id, row["due_at"]),
            )
            if updated.rowcount == 1:
                execute(
                    conn,
                    "UPDATE task_reminders SET next_at=?,last_sent_at=NULL,"
                    "schedule_revision=schedule_revision+CASE WHEN next_at<>? THEN 1 ELSE 0 END "
                    "WHERE task_id=? AND user_id=?",
                    (new_due_at, new_due_at, row["task_id"], user_id),
                )
                execute(
                    conn,
                    "INSERT INTO task_schedule_events "
                    "(event_id,task_id,user_id,old_due_at,new_due_at,source,created_at) "
                    "VALUES (?,?,?,?,?,'adaptive',?)",
                    (uuid.uuid4().hex, row["task_id"], user_id, row["due_at"], new_due_at, iso(now)),
                )
                changed += 1
                due = candidate
        cursor = max(cursor, due + timedelta(days=1))
    return changed
