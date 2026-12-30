import sqlite3
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from sqlite_payment_capabilities import create_sqlite_transaction_manager
from transaction_uow import TransactionPurpose


NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
PRIVACY_VERSION = "2026-12-23-plan-history-carryover-v6"
CHARGE = "telegram-premium-charge-001"
TITLES = ("Сократить расходы", "Контрольная точка 30 дней: пересмотри бюджет.")
DUE_DAYS = (30, 30)


def _open_connection(db_uri):
    connection = sqlite3.connect(db_uri, uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _connection(*, consent=True, blocked=False, payment_status="paid",
                payment_plan="premium", latest_charge=CHARGE, subscription_status="active",
                subscription_plan="premium", subscription_expires_at=None):
    db_uri = f"file:premium-plan-{uuid.uuid4().hex}?mode=memory&cache=shared"
    connection = _open_connection(db_uri)
    connection.executescript(
        """
        CREATE TABLE user_authorization_fences (
            user_id INTEGER PRIMARY KEY, authorization_version INTEGER NOT NULL,
            dispatch_blocked INTEGER NOT NULL, reason TEXT, updated_at TEXT NOT NULL
        );
        CREATE TABLE privacy_acceptances (
            user_id INTEGER PRIMARY KEY, accepted_at TEXT NOT NULL, version TEXT NOT NULL
        );
        CREATE TABLE payments (
            charge_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, plan TEXT NOT NULL,
            status TEXT NOT NULL
        );
        CREATE TABLE subscriptions (
            user_id INTEGER PRIMARY KEY, status TEXT NOT NULL, plan TEXT NOT NULL,
            last_payment_charge_id TEXT NOT NULL, expires_at TEXT NOT NULL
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
        CREATE TABLE action_plan_revisions (
            plan_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, previous_plan_id TEXT,
            source TEXT NOT NULL, created_at TEXT NOT NULL,
            previous_open_count INTEGER NOT NULL, previous_done_count INTEGER NOT NULL,
            new_task_count INTEGER NOT NULL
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
    connection.execute("INSERT INTO payments VALUES (?,?,?,?)", (CHARGE,7,payment_plan,payment_status))
    expiry = subscription_expires_at or (NOW + timedelta(days=30)).isoformat()
    connection.execute(
        "INSERT INTO subscriptions VALUES (7,?,?,?,?)",
        (subscription_status, subscription_plan, latest_charge, expiry),
    )
    connection.execute(
        "INSERT INTO action_tasks VALUES ('old-open',7,'Старая задача',?,'open',?,NULL,0,'old-plan',NULL,1)",
        ((NOW + timedelta(days=2)).isoformat(), now),
    )
    connection.execute(
        "INSERT INTO action_tasks VALUES ('old-done',7,'Выполненная задача',?,'done',?,?,0,'old-plan',NULL,1)",
        ((NOW - timedelta(days=1)).isoformat(), now, (NOW - timedelta(hours=2)).isoformat()),
    )
    connection.execute(
        "INSERT INTO task_reminders VALUES ('old-open',7,1,?,NULL,1)",
        ((NOW + timedelta(days=2)).isoformat(),),
    )
    connection.commit()
    return connection, db_uri


def _create(db_uri, *, charge_id=CHARGE, user_id=7, titles=TITLES, due_days=DUE_DAYS):
    manager = create_sqlite_transaction_manager(lambda: _open_connection(db_uri))
    with manager.payment_unit_of_work(purpose=TransactionPurpose.FINALIZE) as uow:
        fence = uow.authorization_fence.lock_authorization_fence(user_id)
        uow.payment.lock_payment_scope(user_id)
        assert uow.settlement is not None
        if fence.dispatch_blocked:
            return 0
        return uow.settlement.create_premium_plan(
            user_id=user_id, charge_id=charge_id, privacy_version=PRIVACY_VERSION,
            task_titles=titles, due_days=due_days, now=NOW,
        )


def test_premium_plan_archives_previous_plan_and_creates_tasks_and_reminders_atomically():
    connection, db_uri = _connection()
    created = _create(db_uri)
    assert created == 2
    rows = connection.execute(
        "SELECT title,status,plan_id,due_at FROM action_tasks WHERE plan_id<> 'old-plan' ORDER BY title"
    ).fetchall()
    assert len(rows) == 2
    assert {row["status"] for row in rows} == {"open"}
    revision = connection.execute(
        "SELECT previous_plan_id,source,new_task_count FROM action_plan_revisions"
    ).fetchone()
    assert tuple(revision) == ("old-plan", "premium_purchase", 2)
    assert connection.execute(
        "SELECT status FROM action_tasks WHERE task_id='old-open'"
    ).fetchone()[0] == "archived"
    assert connection.execute(
        "SELECT status FROM action_tasks WHERE task_id='old-done'"
    ).fetchone()[0] == "archived_done"
    assert connection.execute(
        "SELECT enabled FROM task_reminders WHERE task_id='old-open'"
    ).fetchone()[0] == 0
    assert connection.execute(
        "SELECT task_revision FROM action_tasks WHERE task_id IN ('old-open','old-done') "
        "ORDER BY task_id"
    ).fetchall()
    assert [tuple(row) for row in connection.execute(
        "SELECT task_revision FROM action_tasks WHERE task_id IN ('old-open','old-done') "
        "ORDER BY task_id"
    ).fetchall()] == [(2,), (2,)]
    assert connection.execute(
        "SELECT schedule_revision FROM task_reminders WHERE task_id='old-open'"
    ).fetchone()[0] == 2
    assert connection.execute(
        "SELECT MIN(task_revision),MAX(task_revision) FROM action_tasks WHERE plan_id<>'old-plan'"
    ).fetchone()
    assert tuple(connection.execute(
        "SELECT MIN(task_revision),MAX(task_revision) FROM action_tasks WHERE plan_id<>'old-plan'"
    ).fetchone()) == (1, 1)
    assert connection.execute(
        "SELECT MIN(schedule_revision),MAX(schedule_revision) FROM task_reminders WHERE task_id<>'old-open'"
    ).fetchone()
    assert tuple(connection.execute(
        "SELECT MIN(schedule_revision),MAX(schedule_revision) FROM task_reminders WHERE task_id<>'old-open'"
    ).fetchone()) == (1, 1)
    assert connection.execute(
        "SELECT COUNT(*) FROM task_reminders WHERE task_id NOT IN ('old-open') AND enabled=1"
    ).fetchone()[0] == 2
    connection.close()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"consent": False},
        {"blocked": True},
        {"payment_status": "refunded"},
        {"payment_status": "pending"},
        {"payment_plan": "helper"},
        {"latest_charge": "another-charge"},
        {"subscription_status": "cancelled"},
        {"subscription_plan": "helper"},
        {"subscription_expires_at": (NOW - timedelta(seconds=1)).isoformat()},
    ],
)
def test_premium_plan_fails_closed_without_exact_paid_current_premium_proof(kwargs):
    connection, db_uri = _connection(**kwargs)
    created = _create(db_uri)
    assert created == 0
    assert connection.execute("SELECT COUNT(*) FROM action_plan_revisions").fetchone()[0] == 0
    assert connection.execute(
        "SELECT status FROM action_tasks WHERE task_id='old-open'"
    ).fetchone()[0] == "open"
    connection.close()


def test_premium_plan_creation_is_idempotent_for_exact_charge_and_content():
    connection, db_uri = _connection()
    assert _create(db_uri) == 2
    assert _create(db_uri) == 0
    assert connection.execute("SELECT COUNT(*) FROM action_plan_revisions").fetchone()[0] == 1
    assert connection.execute(
        "SELECT COUNT(*) FROM action_tasks WHERE plan_id<>'old-plan'"
    ).fetchone()[0] == 2
    assert connection.execute(
        "SELECT task_revision FROM action_tasks WHERE task_id='old-open'"
    ).fetchone()[0] == 2
    connection.close()


def test_premium_plan_idempotency_key_cannot_be_reused_for_different_content():
    connection, db_uri = _connection()
    assert _create(db_uri) == 2
    with pytest.raises(RuntimeError, match="different plan content"):
        _create(db_uri, titles=("Другое действие",), due_days=(30,))
    connection.close()


def test_premium_plan_rejects_mismatched_title_and_due_day_lengths():
    connection, db_uri = _connection()
    with pytest.raises(ValueError, match="same number"):
        _create(db_uri, titles=("Одна задача",), due_days=(7, 14))
    connection.close()
