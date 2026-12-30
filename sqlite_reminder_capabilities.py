"""SQLite persistence for reminder occurrence identity and projection only.

This adapter never owns provider leases, attempts, Telegram outcomes or recovery.
It is bound to the caller-owned REMINDER_DISPATCH transaction.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from reminder_repository import (
    ReminderOccurrence,
    ReminderOccurrenceConflict,
    ReminderOccurrenceState,
    ReminderSourceKind,
)
from sqlite_transaction_lock_order import SQLiteTransactionLockOrder


def _require_transaction(connection: sqlite3.Connection) -> None:
    if not connection.in_transaction:
        raise RuntimeError("SQLite reminder capability requires its owning transaction")


def _dump_dt(value: datetime) -> str:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("reminder timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _load_dt(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("stored reminder timestamp is not timezone-aware")
    return parsed


def _row_dict(cursor: sqlite3.Cursor, row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    if isinstance(row, sqlite3.Row):
        return dict(row)
    return dict(zip((item[0] for item in cursor.description or ()), row))


def _occurrence_from_row(row: dict[str, Any]) -> ReminderOccurrence:
    return ReminderOccurrence(
        occurrence_id=UUID(row["occurrence_id"]),
        delivery_key=row["delivery_key"],
        source_kind=ReminderSourceKind(row["source_kind"]),
        source_id=row["source_id"],
        user_id=row["user_id"],
        scheduled_at=_load_dt(row["scheduled_at"]),
        schedule_revision=row["schedule_revision"],
        task_revision=row["task_revision"],
        external_operation_id=(
            UUID(row["external_operation_id"]) if row["external_operation_id"] else None
        ),
        occurrence_state=ReminderOccurrenceState(row["occurrence_state"]),
        created_at=_load_dt(row["created_at"]),
        updated_at=_load_dt(row["updated_at"]),
    )


class SQLiteReminderOccurrenceCapability:
    """Occurrence repository requiring the same user's fence before mutation."""

    def __init__(
        self, connection: sqlite3.Connection, order: SQLiteTransactionLockOrder
    ) -> None:
        self._connection = connection
        self._order = order

    def assert_reminder_fence_locked(self, user_id: int) -> None:
        _require_transaction(self._connection)
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.fence_user_id != user_id:
            raise RuntimeError("reminder occurrence access requires the same user's authorization fence first")

    def _require_occurrence_lock(self, occurrence_id: UUID) -> ReminderOccurrence:
        if not isinstance(occurrence_id, UUID):
            raise TypeError("occurrence_id must be a UUID")
        if self._order.occurrence_id != str(occurrence_id):
            raise RuntimeError("reminder occurrence must be locked after its authorization fence")
        current = self.get_occurrence(occurrence_id)
        if current is None:
            raise LookupError("reminder occurrence not found")
        if current.user_id != self._order.occurrence_user_id:
            raise RuntimeError("reminder occurrence lock owner changed")
        return current

    def list_due_occurrences(
        self, *, now: datetime, limit: int = 100
    ) -> tuple[ReminderOccurrence, ...]:
        _require_transaction(self._connection)
        now_text = _dump_dt(now)
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        cursor = self._connection.execute(
            "SELECT * FROM reminder_deliveries "
            "WHERE occurrence_state='active' AND scheduled_at<=? "
            "ORDER BY scheduled_at,occurrence_id LIMIT ?",
            (now_text, limit),
        )
        return tuple(_occurrence_from_row(row) for row in (
            _row_dict(cursor, item) for item in cursor.fetchall()
        ))

    def get_occurrence(self, occurrence_id: UUID) -> ReminderOccurrence | None:
        _require_transaction(self._connection)
        if not isinstance(occurrence_id, UUID):
            raise TypeError("occurrence_id must be a UUID")
        cursor = self._connection.execute(
            "SELECT * FROM reminder_deliveries WHERE occurrence_id=?",
            (str(occurrence_id),),
        )
        row = _row_dict(cursor, cursor.fetchone())
        return _occurrence_from_row(row) if row is not None else None

    def lock_occurrence(self, occurrence_id: UUID) -> ReminderOccurrence:
        _require_transaction(self._connection)
        if not isinstance(occurrence_id, UUID):
            raise TypeError("occurrence_id must be a UUID")
        if self._order.fence_user_id is None:
            raise RuntimeError("authorization fence must be acquired before reminder occurrence")
        if self._order.occurrence_id not in (None, str(occurrence_id)):
            raise RuntimeError("one reminder transaction cannot lock multiple occurrences")
        current = self.get_occurrence(occurrence_id)
        if current is None:
            raise LookupError("reminder occurrence not found")
        if current.user_id != self._order.fence_user_id:
            raise RuntimeError("reminder occurrence owner does not match the locked authorization fence")
        self._order.occurrence_id = str(occurrence_id)
        self._order.occurrence_user_id = current.user_id
        return current

    def insert_occurrence_if_absent(
        self, occurrence: ReminderOccurrence
    ) -> ReminderOccurrence:
        _require_transaction(self._connection)
        if not isinstance(occurrence, ReminderOccurrence):
            raise TypeError("occurrence must be a ReminderOccurrence")
        self.assert_reminder_fence_locked(occurrence.user_id)
        if self._order.fence_dispatch_blocked is not False:
            raise RuntimeError("reminder occurrence creation is blocked by the authorization fence")
        if self._order.occurrence_id not in (None, str(occurrence.occurrence_id)):
            raise RuntimeError("one reminder transaction cannot mutate multiple occurrences")
        try:
            self._connection.execute(
                "INSERT INTO reminder_deliveries "
                "(occurrence_id,delivery_key,source_kind,source_id,user_id,scheduled_at,"
                "schedule_revision,task_revision,external_operation_id,occurrence_state,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(delivery_key) DO NOTHING",
                (
                    str(occurrence.occurrence_id), occurrence.delivery_key,
                    occurrence.source_kind.value, occurrence.source_id, occurrence.user_id,
                    _dump_dt(occurrence.scheduled_at), occurrence.schedule_revision,
                    occurrence.task_revision,
                    str(occurrence.external_operation_id) if occurrence.external_operation_id else None,
                    occurrence.occurrence_state.value, _dump_dt(occurrence.created_at),
                    _dump_dt(occurrence.updated_at),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ReminderOccurrenceConflict("reminder occurrence identity conflicts with persisted data") from exc
        cursor = self._connection.execute(
            "SELECT * FROM reminder_deliveries WHERE delivery_key=?", (occurrence.delivery_key,)
        )
        row = _row_dict(cursor, cursor.fetchone())
        if row is None:
            raise ReminderOccurrenceConflict("reminder occurrence insert did not produce a row")
        persisted = _occurrence_from_row(row)
        if (
            persisted.occurrence_id != occurrence.occurrence_id
            or persisted.source_kind is not occurrence.source_kind
            or persisted.source_id != occurrence.source_id
            or persisted.user_id != occurrence.user_id
            or persisted.scheduled_at != occurrence.scheduled_at
            or persisted.schedule_revision != occurrence.schedule_revision
            or persisted.task_revision != occurrence.task_revision
        ):
            raise ReminderOccurrenceConflict("delivery key already belongs to a different occurrence")
        self._order.occurrence_id = str(persisted.occurrence_id)
        self._order.occurrence_user_id = persisted.user_id
        return persisted

    def link_external_operation(
        self, occurrence_id: UUID, operation_id: UUID
    ) -> ReminderOccurrence:
        if not isinstance(operation_id, UUID):
            raise TypeError("operation_id must be a UUID")
        current = self._require_occurrence_lock(occurrence_id)
        linked = current.link_external_operation(operation_id)
        if linked is current:
            return current
        cursor = self._connection.execute(
            "UPDATE reminder_deliveries SET external_operation_id=?,updated_at=? "
            "WHERE occurrence_id=? AND external_operation_id IS NULL",
            (str(operation_id), _dump_dt(current.updated_at), str(occurrence_id)),
        )
        if cursor.rowcount != 1:
            refreshed = self.get_occurrence(occurrence_id)
            if refreshed is None or refreshed.external_operation_id != operation_id:
                raise ReminderOccurrenceConflict("reminder occurrence operation link compare-and-swap failed")
            return refreshed
        return linked

    def transition_occurrence_state(
        self, occurrence_id: UUID, *,
        expected_state: ReminderOccurrenceState,
        target_state: ReminderOccurrenceState,
    ) -> bool:
        if not isinstance(expected_state, ReminderOccurrenceState) or not isinstance(
            target_state, ReminderOccurrenceState
        ):
            raise TypeError("occurrence states must be ReminderOccurrenceState values")
        current = self._require_occurrence_lock(occurrence_id)
        if current.occurrence_state is not expected_state:
            return False
        if expected_state is target_state:
            return True
        if expected_state is not ReminderOccurrenceState.ACTIVE or target_state is ReminderOccurrenceState.ACTIVE:
            raise ValueError("terminal reminder occurrence states cannot be reopened or changed")
        cursor = self._connection.execute(
            "UPDATE reminder_deliveries SET occurrence_state=? "
            "WHERE occurrence_id=? AND occurrence_state=?",
            (target_state.value, str(occurrence_id), expected_state.value),
        )
        return cursor.rowcount == 1
