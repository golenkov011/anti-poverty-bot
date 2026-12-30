import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from sqlite_payment_capabilities import sqlite_capability_builder
from sqlite_transaction_session import SQLiteTransactionSessionFactory
from transaction_manager import DefaultTransactionManager


NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
PRIVACY_VERSION = "privacy-v1"


class _SharedMemoryDatabase:
    """Keep an anchor alive while each transaction receives a fresh SQLite connection."""

    def __init__(self):
        self._uri = f"file:test-db-{uuid.uuid4().hex}?mode=memory&cache=shared"
        self._anchor = sqlite3.connect(self._uri, uri=True)
        self._anchor.row_factory = sqlite3.Row

    def new_connection(self):
        connection = sqlite3.connect(self._uri, uri=True)
        connection.row_factory = sqlite3.Row
        return connection

    def __getattr__(self, name):
        return getattr(self._anchor, name)


def _manager(connection):
    return DefaultTransactionManager(
        SQLiteTransactionSessionFactory(
            _connection_factory=connection.new_connection,
            _capability_builder=sqlite_capability_builder,
        )
    )


def _connection(*, consent=True, blocked=False, active=True):
    connection = _SharedMemoryDatabase()
    connection.row_factory = sqlite3.Row
    connection.executescript(
        """
        CREATE TABLE user_authorization_fences (
            user_id INTEGER PRIMARY KEY, authorization_version INTEGER NOT NULL,
            dispatch_blocked INTEGER NOT NULL, reason TEXT, updated_at TEXT NOT NULL
        );
        CREATE TABLE privacy_acceptances (
            user_id INTEGER PRIMARY KEY, accepted_at TEXT NOT NULL, version TEXT NOT NULL
        );
        CREATE TABLE subscriptions (
            user_id INTEGER PRIMARY KEY, status TEXT NOT NULL, plan TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );
        CREATE TABLE action_tasks (
            task_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, title TEXT NOT NULL,
            due_at TEXT NOT NULL, status TEXT NOT NULL, completed_at TEXT,
            created_at TEXT NOT NULL, schedule_locked INTEGER NOT NULL DEFAULT 0,
            task_revision INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE task_schedule_events (
            event_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, user_id INTEGER NOT NULL,
            old_due_at TEXT NOT NULL, new_due_at TEXT NOT NULL, source TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE task_reminders (
            task_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, enabled INTEGER NOT NULL,
            next_at TEXT NOT NULL, last_sent_at TEXT,
            schedule_revision INTEGER NOT NULL DEFAULT 1
        );
        """
    )
    now = NOW.isoformat()
    connection.execute(
        "INSERT INTO user_authorization_fences VALUES (7,1,?,?,?)",
        (int(blocked), "privacy_revoke" if blocked else "authorized_restore", now),
    )
    if consent:
        connection.execute("INSERT INTO privacy_acceptances VALUES (7,?,?)", (now, PRIVACY_VERSION))
    if active:
        connection.execute(
            "INSERT INTO subscriptions VALUES (7,'active','helper',?)",
            ((NOW + timedelta(days=30)).isoformat(),),
        )
    connection.execute(
        "INSERT INTO action_tasks VALUES ('task-1',7,'Сократить расходы',?,'open',NULL,?,0,1)",
        ((NOW - timedelta(days=3)).isoformat(), now),
    )
    connection.execute(
        "INSERT INTO action_tasks VALUES ('task-2',7,'Следующая задача',?,'open',NULL,?,0,1)",
        ((NOW - timedelta(days=2)).isoformat(), now),
    )
    connection.execute(
        "INSERT INTO task_reminders VALUES ('task-1',7,1,?,NULL,1)",
        ((NOW - timedelta(days=3)).isoformat(),),
    )
    connection.execute(
        "INSERT INTO task_reminders VALUES ('task-2',7,1,?,NULL,1)",
        ((NOW - timedelta(days=2)).isoformat(),),
    )
    connection.commit()
    return connection


def test_done_mutation_completes_task_disables_reminder_and_rebalances_in_one_uow():
    connection = _connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        result = uow.paid_followup.complete_task_and_rebalance(
            user_id=7, task_id="task-1", privacy_version=PRIVACY_VERSION, now=NOW
        )

    assert result is not None
    assert result.task_title == "Сократить расходы"
    assert result.done == 1
    assert result.total == 2
    assert result.adjusted_count == 1
    assert connection.execute("SELECT status FROM action_tasks WHERE task_id='task-1'").fetchone()[0] == "done"
    assert connection.execute("SELECT enabled FROM task_reminders WHERE task_id='task-1'").fetchone()[0] == 0
    assert connection.execute("SELECT task_revision FROM action_tasks WHERE task_id='task-1'").fetchone()[0] == 2
    assert connection.execute("SELECT schedule_revision FROM task_reminders WHERE task_id='task-1'").fetchone()[0] == 2
    assert connection.execute("SELECT task_revision FROM action_tasks WHERE task_id='task-2'").fetchone()[0] == 2
    assert connection.execute("SELECT schedule_revision FROM task_reminders WHERE task_id='task-2'").fetchone()[0] == 2
    assert connection.execute("SELECT source FROM task_schedule_events WHERE task_id='task-2'").fetchone()[0] == "adaptive"
    connection.close()


@pytest.mark.parametrize("kwargs", [{"consent": False}, {"blocked": True}, {"active": False}])
def test_done_mutation_fails_closed_without_consent_fence_or_entitlement(kwargs):
    connection = _connection(**kwargs)
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        result = uow.paid_followup.complete_task_and_rebalance(
            user_id=7, task_id="task-1", privacy_version=PRIVACY_VERSION, now=NOW
        )
    assert result is None
    assert connection.execute("SELECT status FROM action_tasks WHERE task_id='task-1'").fetchone()[0] == "open"
    connection.close()


def test_reschedule_mutation_updates_due_date_history_and_reminder_atomically():
    connection = _connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        updated = uow.paid_followup.reschedule_task(
            user_id=7, task_id="task-1", days_from_today=7,
            privacy_version=PRIVACY_VERSION, now=NOW,
        )

    assert updated is True
    task = connection.execute(
        "SELECT due_at,schedule_locked FROM action_tasks WHERE task_id='task-1'"
    ).fetchone()
    assert datetime.fromisoformat(task["due_at"]) == NOW + timedelta(days=7)
    assert task["schedule_locked"] == 1
    event = connection.execute(
        "SELECT old_due_at,new_due_at,source FROM task_schedule_events WHERE task_id='task-1'"
    ).fetchone()
    assert event["source"] == "manual"
    assert event["new_due_at"] == task["due_at"]
    reminder = connection.execute(
        "SELECT enabled,next_at,last_sent_at,schedule_revision FROM task_reminders WHERE task_id='task-1'"
    ).fetchone()
    assert tuple(reminder) == (1, task["due_at"], None, 2)
    assert connection.execute(
        "SELECT task_revision FROM action_tasks WHERE task_id='task-1'"
    ).fetchone()[0] == 2
    connection.close()


@pytest.mark.parametrize("kwargs", [{"consent": False}, {"blocked": True}, {"active": False}])
def test_reschedule_mutation_fails_closed_without_consent_fence_or_entitlement(kwargs):
    connection = _connection(**kwargs)
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        updated = uow.paid_followup.reschedule_task(
            user_id=7, task_id="task-1", days_from_today=7,
            privacy_version=PRIVACY_VERSION, now=NOW,
        )
    assert updated is None
    assert connection.execute("SELECT due_at FROM action_tasks WHERE task_id='task-1'").fetchone()[0] == (NOW - timedelta(days=3)).isoformat()
    connection.close()


def test_reschedule_rejects_missing_task_without_creating_history():
    connection = _connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        updated = uow.paid_followup.reschedule_task(
            user_id=7, task_id="missing", days_from_today=7,
            privacy_version=PRIVACY_VERSION, now=NOW,
        )
    assert updated is False
    assert connection.execute("SELECT COUNT(*) FROM task_schedule_events").fetchone()[0] == 0
    connection.close()


def test_reschedule_noop_does_not_increment_task_or_reminder_revision():
    connection = _connection()
    target = (NOW + timedelta(days=7)).isoformat()
    connection.execute(
        "UPDATE action_tasks SET due_at=?,schedule_locked=1 WHERE task_id='task-1'",
        (target,),
    )
    connection.execute(
        "UPDATE task_reminders SET next_at=? WHERE task_id='task-1'",
        (target,),
    )
    connection.commit()
    manager = _manager(connection)

    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        updated = uow.paid_followup.reschedule_task(
            user_id=7, task_id="task-1", days_from_today=7,
            privacy_version=PRIVACY_VERSION, now=NOW,
        )

    assert updated is False
    assert connection.execute(
        "SELECT task_revision FROM action_tasks WHERE task_id='task-1'"
    ).fetchone()[0] == 1
    assert connection.execute(
        "SELECT schedule_revision FROM task_reminders WHERE task_id='task-1'"
    ).fetchone()[0] == 1
    assert connection.execute("SELECT COUNT(*) FROM task_schedule_events").fetchone()[0] == 0
    connection.close()
