from datetime import datetime, timedelta, timezone
import sqlite3
from uuid import uuid4

import pytest

from reminder_repository import ReminderOccurrence, ReminderOccurrenceState, ReminderSourceKind
from sqlite_payment_capabilities import SQLiteAuthorizationFenceCapability
from sqlite_reminder_capabilities import (
    SQLiteReminderDispatchSourceCapability,
    SQLiteReminderOccurrenceCapability,
)
from sqlite_transaction_lock_order import SQLiteTransactionLockOrder


NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
PRIVACY_VERSION = "privacy-v1"
USER_ID = 7


def _db():
    db = sqlite3.connect(":memory:")
    db.executescript(
        """
        CREATE TABLE user_authorization_fences (
            user_id INTEGER PRIMARY KEY, authorization_version INTEGER NOT NULL,
            dispatch_blocked INTEGER NOT NULL, reason TEXT, updated_at TEXT NOT NULL
        );
        CREATE TABLE privacy_acceptances (user_id INTEGER NOT NULL, version TEXT NOT NULL);
        CREATE TABLE subscriptions (user_id INTEGER NOT NULL, status TEXT NOT NULL, expires_at TEXT NOT NULL);
        CREATE TABLE user_reminders (
            user_id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL, next_at TEXT NOT NULL,
            updated_at TEXT NOT NULL, interval_hours INTEGER NOT NULL,
            timezone_name TEXT NOT NULL, daily_time TEXT NOT NULL, schedule_revision INTEGER NOT NULL
        );
        CREATE TABLE task_reminders (
            task_id TEXT NOT NULL, user_id INTEGER NOT NULL, enabled INTEGER NOT NULL,
            next_at TEXT NOT NULL, last_sent_at TEXT, schedule_revision INTEGER NOT NULL,
            PRIMARY KEY(task_id,user_id)
        );
        CREATE TABLE action_tasks (
            task_id TEXT NOT NULL, user_id INTEGER NOT NULL, title TEXT NOT NULL,
            due_at TEXT NOT NULL, status TEXT NOT NULL, task_revision INTEGER NOT NULL,
            PRIMARY KEY(task_id,user_id)
        );
        CREATE TABLE external_operations (operation_id TEXT PRIMARY KEY, status TEXT NOT NULL);
        CREATE TABLE reminder_deliveries (
            occurrence_id TEXT PRIMARY KEY, delivery_key TEXT NOT NULL UNIQUE,
            source_kind TEXT NOT NULL, source_id TEXT NOT NULL, user_id INTEGER NOT NULL,
            scheduled_at TEXT NOT NULL, schedule_revision INTEGER NOT NULL,
            task_revision INTEGER, external_operation_id TEXT UNIQUE,
            occurrence_state TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        INSERT INTO user_authorization_fences VALUES (7,1,0,'authorized_restore','2026-12-30T10:00:00Z');
        INSERT INTO privacy_acceptances VALUES (7,'privacy-v1');
        INSERT INTO subscriptions VALUES (7,'active','2027-01-30T00:00:00Z');
        """
    )
    order = SQLiteTransactionLockOrder()
    fence = SQLiteAuthorizationFenceCapability(db, order)
    occurrences = SQLiteReminderOccurrenceCapability(db, order)
    source = SQLiteReminderDispatchSourceCapability(db, order)
    db.execute("BEGIN IMMEDIATE")
    fence.lock_authorization_fence(USER_ID)
    return db, occurrences, source


def _dt(value):
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _insert_user_source(db, *, scheduled_at=None, revision=3, enabled=1):
    scheduled_at = scheduled_at or NOW - timedelta(minutes=5)
    db.execute(
        "INSERT INTO user_reminders VALUES (?,?,?,?,?,?,?,?)",
        (USER_ID, enabled, _dt(scheduled_at), _dt(NOW), 24, "Europe/Riga", "09:00", revision),
    )
    return scheduled_at


def _insert_occurrence(db, *, scheduled_at, revision=3, operation_id=None):
    occurrence_id = uuid4()
    db.execute(
        "INSERT INTO reminder_deliveries VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (str(occurrence_id), f"user:{USER_ID}:{revision}", "user", str(USER_ID),
         USER_ID, _dt(scheduled_at), revision, None,
         str(operation_id) if operation_id else None, "active", _dt(NOW), _dt(NOW)),
    )
    return occurrence_id


def test_due_user_snapshot_requires_consent_and_active_paid_access():
    db, _, source = _db()
    try:
        scheduled = _insert_user_source(db)
        snapshot = source.get_due_snapshot(
            user_id=USER_ID, source_kind=ReminderSourceKind.USER,
            source_id=str(USER_ID), privacy_version=PRIVACY_VERSION, now=NOW,
        )
        assert snapshot is not None
        assert snapshot.scheduled_at == scheduled
        assert snapshot.schedule_revision == 3
        assert snapshot.timezone_name == "Europe/Riga"
    finally:
        db.rollback()
        db.close()


def test_due_snapshot_fails_closed_when_subscription_expired():
    db, _, source = _db()
    try:
        _insert_user_source(db)
        db.execute("UPDATE subscriptions SET expires_at=? WHERE user_id=?", (_dt(NOW - timedelta(seconds=1)), USER_ID))
        assert source.get_due_snapshot(
            user_id=USER_ID, source_kind=ReminderSourceKind.USER,
            source_id=str(USER_ID), privacy_version=PRIVACY_VERSION, now=NOW,
        ) is None
    finally:
        db.rollback()
        db.close()


def test_dispatch_snapshot_rejects_stale_schedule_revision():
    db, occurrences, source = _db()
    try:
        scheduled = _insert_user_source(db, revision=4)
        occurrence_id = _insert_occurrence(db, scheduled_at=scheduled, revision=3)
        occurrences.lock_occurrence(occurrence_id)
        assert source.get_dispatch_snapshot(
            occurrence_id, privacy_version=PRIVACY_VERSION, now=NOW
        ) is None
    finally:
        db.rollback()
        db.close()


def test_schedule_advances_only_after_succeeded_external_operation():
    db, occurrences, source = _db()
    try:
        scheduled = _insert_user_source(db)
        db.execute(
            "UPDATE user_reminders SET next_at=? WHERE user_id=?",
            (scheduled.isoformat(), USER_ID),
        )
        operation_id = uuid4()
        db.execute("INSERT INTO external_operations VALUES (?, 'succeeded')", (str(operation_id),))
        occurrence_id = _insert_occurrence(
            db, scheduled_at=scheduled, revision=3, operation_id=operation_id
        )
        occurrences.lock_occurrence(occurrence_id)
        assert source.advance_after_success(occurrence_id, now=NOW) is True
        row = db.execute(
            "SELECT next_at,schedule_revision FROM user_reminders WHERE user_id=?", (USER_ID,)
        ).fetchone()
        assert row[1] == 4
        assert datetime.fromisoformat(row[0].replace("Z","+00:00")) > NOW
        state = db.execute(
            "SELECT occurrence_state FROM reminder_deliveries WHERE occurrence_id=?",
            (str(occurrence_id),),
        ).fetchone()[0]
        assert state == "superseded"
    finally:
        db.rollback()
        db.close()


def test_schedule_does_not_advance_without_confirmed_external_success():
    db, occurrences, source = _db()
    try:
        scheduled = _insert_user_source(db)
        operation_id = uuid4()
        db.execute("INSERT INTO external_operations VALUES (?, 'unknown')", (str(operation_id),))
        occurrence_id = _insert_occurrence(
            db, scheduled_at=scheduled, revision=3, operation_id=operation_id
        )
        occurrences.lock_occurrence(occurrence_id)
        with pytest.raises(RuntimeError, match="confirmed ExternalOperation success"):
            source.advance_after_success(occurrence_id, now=NOW)
        revision = db.execute(
            "SELECT schedule_revision FROM user_reminders WHERE user_id=?", (USER_ID,)
        ).fetchone()[0]
        assert revision == 3
    finally:
        db.rollback()
        db.close()


def test_dispatch_snapshot_returns_matching_task_content_and_revisions():
    db, occurrences, source = _db()
    try:
        scheduled = NOW - timedelta(minutes=5)
        due_at = NOW + timedelta(days=1)
        db.execute(
            "INSERT INTO user_reminders VALUES (?,?,?,?,?,?,?,?)",
            (USER_ID, 1, _dt(scheduled), _dt(NOW), 48, "Europe/Riga", "09:00", 2),
        )
        task_id = "a" * 32
        db.execute(
            "INSERT INTO task_reminders VALUES (?,?,?,?,?,?)",
            (task_id, USER_ID, 1, scheduled.isoformat(), None, 5),
        )
        db.execute(
            "INSERT INTO action_tasks VALUES (?,?,?,?,?,?)",
            (task_id, USER_ID, "Сформировать резерв", _dt(due_at), "open", 8),
        )
        occurrence_id = uuid4()
        db.execute(
            "INSERT INTO reminder_deliveries VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (str(occurrence_id), "task:8:5", "task", task_id, USER_ID,
             _dt(scheduled), 5, 8, None, "active", _dt(NOW), _dt(NOW)),
        )
        occurrences.lock_occurrence(occurrence_id)
        snapshot = source.get_dispatch_snapshot(
            occurrence_id, privacy_version=PRIVACY_VERSION, now=NOW
        )
        assert snapshot is not None
        assert snapshot.source_kind is ReminderSourceKind.TASK
        assert snapshot.title == "Сформировать резерв"
        assert snapshot.task_revision == 8
        assert snapshot.schedule_revision == 5
        assert snapshot.interval_hours == 48
        assert snapshot.due_at == due_at
    finally:
        db.rollback()
        db.close()


def test_task_schedule_advances_and_records_last_sent_only_after_success():
    db, occurrences, source = _db()
    try:
        scheduled = NOW - timedelta(minutes=5)
        due_at = NOW + timedelta(days=1)
        db.execute(
            "INSERT INTO user_reminders VALUES (?,?,?,?,?,?,?,?)",
            (USER_ID, 1, _dt(scheduled), _dt(NOW), 48, "Europe/Riga", "09:00", 2),
        )
        task_id = "b" * 32
        db.execute(
            "INSERT INTO task_reminders VALUES (?,?,?,?,?,?)",
            (task_id, USER_ID, 1, scheduled.isoformat(), None, 5),
        )
        db.execute(
            "INSERT INTO action_tasks VALUES (?,?,?,?,?,?)",
            (task_id, USER_ID, "Проверить бюджет", _dt(due_at), "open", 8),
        )
        operation_id = uuid4()
        db.execute("INSERT INTO external_operations VALUES (?, 'succeeded')", (str(operation_id),))
        occurrence_id = uuid4()
        db.execute(
            "INSERT INTO reminder_deliveries VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (str(occurrence_id), "task:8:5:sent", "task", task_id, USER_ID,
             _dt(scheduled), 5, 8, str(operation_id), "active", _dt(NOW), _dt(NOW)),
        )
        occurrences.lock_occurrence(occurrence_id)
        assert source.advance_after_success(occurrence_id, now=NOW) is True
        row = db.execute(
            "SELECT next_at,last_sent_at,schedule_revision FROM task_reminders WHERE task_id=?",
            (task_id,),
        ).fetchone()
        assert datetime.fromisoformat(row[0].replace("Z","+00:00")) == NOW + timedelta(hours=48)
        assert datetime.fromisoformat(row[1].replace("Z","+00:00")) == NOW
        assert row[2] == 6
    finally:
        db.rollback()
        db.close()
