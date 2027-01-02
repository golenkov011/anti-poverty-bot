import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from sqlite_payment_capabilities import sqlite_capability_builder
from sqlite_transaction_session import SQLiteTransactionSessionFactory
from transaction_manager import DefaultTransactionManager


NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
PRIVACY_VERSION = "privacy-v1"
ARCHIVED_ID = "0123456789abcdef0123456789abcdef"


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


def _connection(*, consent=True, blocked=False, active=True, duplicate=False):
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
            due_at TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
            completed_at TEXT, schedule_locked INTEGER NOT NULL DEFAULT 0,
            plan_id TEXT NOT NULL DEFAULT '', supersedes_task_id TEXT,
            task_revision INTEGER NOT NULL DEFAULT 1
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
        "INSERT INTO action_tasks "
        "(task_id,user_id,title,due_at,status,created_at,plan_id) "
        "VALUES ('active-1',7,?,?, 'open',?,'plan-current')",
        ("Действующая задача", (NOW + timedelta(days=2)).isoformat(), now),
    )
    archived_title = "Согласовать новый бюджет"
    if duplicate:
        connection.execute(
            "INSERT INTO action_tasks "
            "(task_id,user_id,title,due_at,status,created_at,plan_id) "
            "VALUES ('duplicate-1',7,?,?, 'open',?,'plan-current')",
            (archived_title, (NOW + timedelta(days=3)).isoformat(), now),
        )
    connection.execute(
        "INSERT INTO action_tasks "
        "(task_id,user_id,title,due_at,status,created_at,plan_id) "
        "VALUES (?,7,?,?, 'archived',?,'plan-old')",
        (ARCHIVED_ID, archived_title, (NOW - timedelta(days=4)).isoformat(), now),
    )
    connection.commit()
    return connection


def _carry(uow, *, task_id=ARCHIVED_ID, days=7):
    return uow.paid_followup.carry_forward_archived_task(
        user_id=7, task_id=task_id, days_from_today=days,
        privacy_version=PRIVACY_VERSION, now=NOW,
    )


def test_carry_forward_copies_archived_task_into_active_plan_and_creates_reminder_atomically():
    connection = _connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        new_task_id = _carry(uow)

    assert isinstance(new_task_id, str) and len(new_task_id) == 32
    task = connection.execute(
        "SELECT title,due_at,status,schedule_locked,plan_id,supersedes_task_id,task_revision "
        "FROM action_tasks WHERE task_id=?",
        (new_task_id,),
    ).fetchone()
    assert tuple(task) == (
        "Согласовать новый бюджет", (NOW + timedelta(days=7)).isoformat(),
        "open", 1, "plan-current", ARCHIVED_ID, 1,
    )
    reminder = connection.execute(
        "SELECT enabled,next_at,schedule_revision FROM task_reminders WHERE task_id=?", (new_task_id,)
    ).fetchone()
    assert tuple(reminder) == (1, task["due_at"], 1)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        repeated = _carry(uow)
    assert repeated is None
    connection.close()


@pytest.mark.parametrize(
    "kwargs", [{"consent": False}, {"blocked": True}, {"active": False}]
)
def test_carry_forward_fails_closed_without_consent_fence_or_entitlement(kwargs):
    connection = _connection(**kwargs)
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        new_task_id = _carry(uow)
    assert new_task_id is None
    assert connection.execute(
        "SELECT COUNT(*) FROM action_tasks WHERE supersedes_task_id=?", (ARCHIVED_ID,)
    ).fetchone()[0] == 0
    connection.close()


def test_carry_forward_rejects_duplicate_title_and_repeat_of_same_archived_task():
    connection = _connection(duplicate=True)
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        first = _carry(uow)
    assert first is None
    assert connection.execute(
        "SELECT COUNT(*) FROM action_tasks WHERE supersedes_task_id=?", (ARCHIVED_ID,)
    ).fetchone()[0] == 0
    connection.close()


def test_carry_forward_rejects_invalid_or_missing_archived_task():
    connection = _connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        invalid = _carry(uow, task_id="not-an-id")
    assert invalid is None
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        missing = _carry(uow, task_id="ffffffffffffffffffffffffffffffff")
    assert missing is None
    connection.close()


def test_carry_forward_requires_same_user_fence_lock_first():
    connection = _connection()
    manager = _manager(connection)
    with pytest.raises(RuntimeError, match="fence"):
        with manager.user_data_unit_of_work() as uow:
            _carry(uow)
    connection.close()
