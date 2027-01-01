from datetime import datetime, timedelta, timezone
import sqlite3
from uuid import uuid4

import pytest

from reminder_repository import (
    ReminderOccurrence,
    ReminderOccurrenceConflict,
    ReminderOccurrenceState,
    ReminderSourceKind,
)
from sqlite_payment_capabilities import SQLiteAuthorizationFenceCapability
from sqlite_reminder_capabilities import SQLiteReminderOccurrenceCapability
from sqlite_transaction_lock_order import SQLiteTransactionLockOrder


NOW = datetime(2026, 12, 30, 9, 0, tzinfo=timezone.utc)


def _database():
    connection = sqlite3.connect(":memory:")
    connection.execute("PRAGMA foreign_keys=ON")
    connection.executescript(
        """
        CREATE TABLE user_authorization_fences (
            user_id INTEGER PRIMARY KEY,
            authorization_version INTEGER NOT NULL,
            dispatch_blocked INTEGER NOT NULL,
            reason TEXT,
            updated_at TEXT NOT NULL
        );
        INSERT INTO user_authorization_fences VALUES
            (1, 1, 0, 'authorized_restore', '2026-12-30T09:00:00.000000Z'),
            (2, 1, 0, 'authorized_restore', '2026-12-30T09:00:00.000000Z');
        CREATE TABLE external_operations (operation_id TEXT PRIMARY KEY, status TEXT NOT NULL DEFAULT 'prepared', lease_expires_at TEXT);
        CREATE TABLE reminder_deliveries (
            occurrence_id TEXT PRIMARY KEY,
            delivery_key TEXT NOT NULL UNIQUE,
            source_kind TEXT NOT NULL,
            source_id TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            scheduled_at TEXT NOT NULL,
            schedule_revision INTEGER NOT NULL,
            task_revision INTEGER,
            external_operation_id TEXT UNIQUE,
            occurrence_state TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (external_operation_id)
                REFERENCES external_operations(operation_id)
                ON DELETE RESTRICT ON UPDATE RESTRICT
        );
        CREATE INDEX idx_reminder_deliveries_due_state_scheduled_occurrence
            ON reminder_deliveries (occurrence_state, scheduled_at, occurrence_id);
        CREATE INDEX idx_reminder_deliveries_user_source_revision
            ON reminder_deliveries (user_id, source_kind, source_id, schedule_revision, task_revision);
        """
    )
    connection.execute("BEGIN IMMEDIATE")
    order = SQLiteTransactionLockOrder()
    fence = SQLiteAuthorizationFenceCapability(connection, order)
    occurrence = SQLiteReminderOccurrenceCapability(connection, order)
    return connection, fence, occurrence


def _occurrence(*, user_id=1, key="user:1:daily:1", scheduled_at=NOW):
    return ReminderOccurrence(
        occurrence_id=uuid4(),
        delivery_key=key,
        source_kind=ReminderSourceKind.USER,
        source_id=str(user_id),
        user_id=user_id,
        scheduled_at=scheduled_at,
        schedule_revision=1,
        task_revision=None,
        external_operation_id=None,
        occurrence_state=ReminderOccurrenceState.ACTIVE,
        created_at=NOW,
        updated_at=NOW,
    )


def test_occurrence_mutation_requires_authorization_fence_first():
    connection, _, occurrences = _database()
    try:
        with pytest.raises(RuntimeError, match="authorization fence first"):
            occurrences.insert_occurrence_if_absent(_occurrence())
    finally:
        connection.rollback()
        connection.close()


def test_occurrence_lock_rejects_another_users_occurrence():
    connection, fence, occurrences = _database()
    other = _occurrence(user_id=2, key="user:2:daily:1")
    try:
        fence.lock_authorization_fence(2)
        occurrences.insert_occurrence_if_absent(other)
        connection.commit()
        connection.execute("BEGIN IMMEDIATE")
        order = SQLiteTransactionLockOrder()
        fence = SQLiteAuthorizationFenceCapability(connection, order)
        occurrences = SQLiteReminderOccurrenceCapability(connection, order)
        fence.lock_authorization_fence(1)
        with pytest.raises(RuntimeError, match="owner does not match"):
            occurrences.lock_occurrence(other.occurrence_id)
    finally:
        connection.rollback()
        connection.close()


def test_insert_is_idempotent_for_exact_delivery_key():
    connection, fence, occurrences = _database()
    try:
        fence.lock_authorization_fence(1)
        first = _occurrence()
        assert occurrences.insert_occurrence_if_absent(first) == first
        assert occurrences.insert_occurrence_if_absent(first) == first
    finally:
        connection.rollback()
        connection.close()


def test_delivery_key_cannot_be_reused_for_another_occurrence():
    connection, fence, occurrences = _database()
    try:
        fence.lock_authorization_fence(1)
        first = _occurrence()
        occurrences.insert_occurrence_if_absent(first)
        conflicting = ReminderOccurrence(
            occurrence_id=uuid4(), delivery_key=first.delivery_key,
            source_kind=first.source_kind, source_id=first.source_id,
            user_id=first.user_id, scheduled_at=first.scheduled_at,
            schedule_revision=first.schedule_revision, task_revision=None,
            external_operation_id=None, occurrence_state=first.occurrence_state,
            created_at=NOW, updated_at=NOW,
        )
        with pytest.raises(ReminderOccurrenceConflict, match="different occurrence"):
            occurrences.insert_occurrence_if_absent(conflicting)
    finally:
        connection.rollback()
        connection.close()


def test_link_external_operation_is_once_only_and_idempotent():
    connection, fence, occurrences = _database()
    try:
        fence.lock_authorization_fence(1)
        item = _occurrence()
        occurrences.insert_occurrence_if_absent(item)
        occurrences.lock_occurrence(item.occurrence_id)
        operation_id = uuid4()
        connection.execute("INSERT INTO external_operations (operation_id) VALUES (?)", (str(operation_id),))
        linked = occurrences.link_external_operation(item.occurrence_id, operation_id)
        assert linked.external_operation_id == operation_id
        assert occurrences.link_external_operation(item.occurrence_id, operation_id) == linked
        with pytest.raises(ReminderOccurrenceConflict, match="different ExternalOperation"):
            occurrences.link_external_operation(item.occurrence_id, uuid4())
    finally:
        connection.rollback()
        connection.close()


def test_occurrence_state_transition_is_compare_and_swap_and_terminal():
    connection, fence, occurrences = _database()
    try:
        fence.lock_authorization_fence(1)
        item = _occurrence()
        occurrences.insert_occurrence_if_absent(item)
        occurrences.lock_occurrence(item.occurrence_id)
        assert occurrences.transition_occurrence_state(
            item.occurrence_id,
            expected_state=ReminderOccurrenceState.ACTIVE,
            target_state=ReminderOccurrenceState.CANCELLED,
        )
        assert not occurrences.transition_occurrence_state(
            item.occurrence_id,
            expected_state=ReminderOccurrenceState.ACTIVE,
            target_state=ReminderOccurrenceState.SUPERSEDED,
        )
        with pytest.raises(ValueError, match="cannot be reopened"):
            occurrences.transition_occurrence_state(
                item.occurrence_id,
                expected_state=ReminderOccurrenceState.CANCELLED,
                target_state=ReminderOccurrenceState.ACTIVE,
            )
    finally:
        connection.rollback()
        connection.close()


def test_due_scan_is_bounded_and_deterministic():
    connection, fence, occurrences = _database()
    try:
        fence.lock_authorization_fence(1)
        first = _occurrence(key="user:1:daily:1", scheduled_at=NOW - timedelta(minutes=2))
        second = _occurrence(key="user:1:daily:2", scheduled_at=NOW - timedelta(minutes=1))
        occurrences.insert_occurrence_if_absent(first)
        # One occurrence lock per UoW; this test only exercises scan ordering.
        connection.execute(
            "INSERT INTO reminder_deliveries VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (str(second.occurrence_id), second.delivery_key, second.source_kind.value,
             second.source_id, second.user_id, second.scheduled_at.isoformat(),
             second.schedule_revision, None, None, second.occurrence_state.value,
             second.created_at.isoformat(), second.updated_at.isoformat()),
        )
        rows = occurrences.list_due_occurrences(now=NOW, limit=1)
        assert len(rows) == 1
        assert rows[0].occurrence_id == first.occurrence_id
    finally:
        connection.rollback()
        connection.close()


def test_due_scan_excludes_unknown_operations_but_keeps_succeeded_projection():
    connection, fence, occurrences = _database()
    try:
        fence.lock_authorization_fence(1)
        unknown = _occurrence(key="user:1:unknown")
        succeeded = _occurrence(key="user:1:succeeded")
        occurrences.insert_occurrence_if_absent(unknown)
        occurrences.insert_occurrence_if_absent(succeeded)
        unknown_operation = uuid4()
        succeeded_operation = uuid4()
        connection.execute(
            "INSERT INTO external_operations (operation_id,status,lease_expires_at) VALUES (?,?,?)",
            (str(unknown_operation), "unknown", None),
        )
        connection.execute(
            "INSERT INTO external_operations (operation_id,status,lease_expires_at) VALUES (?,?,?)",
            (str(succeeded_operation), "succeeded", None),
        )
        occurrences.lock_occurrence(unknown.occurrence_id)
        occurrences.link_external_operation(unknown.occurrence_id, unknown_operation)
        # One occurrence lock per transaction; commit and open a fresh transaction.
        connection.commit()
        connection.execute("BEGIN IMMEDIATE")
        order = SQLiteTransactionLockOrder()
        fence = SQLiteAuthorizationFenceCapability(connection, order)
        occurrences = SQLiteReminderOccurrenceCapability(connection, order)
        fence.lock_authorization_fence(1)
        occurrences.lock_occurrence(succeeded.occurrence_id)
        occurrences.link_external_operation(succeeded.occurrence_id, succeeded_operation)
        rows = occurrences.list_due_occurrences(now=NOW, limit=10)
        assert [item.occurrence_id for item in rows] == [succeeded.occurrence_id]
    finally:
        connection.rollback()
        connection.close()
