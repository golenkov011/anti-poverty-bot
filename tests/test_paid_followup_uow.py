import sqlite3
import uuid
from datetime import datetime, timezone, timedelta

import pytest

from sqlite_payment_capabilities import sqlite_capability_builder
from sqlite_transaction_session import SQLiteTransactionSessionFactory
from transaction_manager import DefaultTransactionManager
from transaction_uow import PaidFollowupProgressSnapshot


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


def _connection(*, consent=True, blocked=False, expires_at=None):
    connection = _SharedMemoryDatabase()
    connection.row_factory = sqlite3.Row
    connection.executescript(
        """
        CREATE TABLE user_authorization_fences (
            user_id INTEGER PRIMARY KEY,
            authorization_version INTEGER NOT NULL,
            dispatch_blocked INTEGER NOT NULL,
            reason TEXT,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE privacy_acceptances (
            user_id INTEGER PRIMARY KEY,
            accepted_at TEXT NOT NULL,
            version TEXT NOT NULL
        );
        CREATE TABLE subscriptions (
            user_id INTEGER PRIMARY KEY,
            status TEXT NOT NULL,
            plan TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );
        CREATE TABLE action_tasks (
            task_id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            due_at TEXT NOT NULL,
            status TEXT NOT NULL,
            completed_at TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE task_schedule_events (
            event_id INTEGER PRIMARY KEY,
            task_id TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            source TEXT NOT NULL,
            old_due_at TEXT NOT NULL,
            new_due_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE financial_snapshots (
            user_id INTEGER NOT NULL,
            recorded_at TEXT NOT NULL,
            income_kopecks INTEGER,
            balance_kopecks INTEGER NOT NULL,
            debt_ratio REAL,
            reserve_months REAL,
            risk_level TEXT NOT NULL
        );
        """
    )
    now_text = NOW.isoformat()
    connection.execute(
        "INSERT INTO user_authorization_fences VALUES (7,1,?,?,?)",
        (1 if blocked else 0, "privacy_revoke" if blocked else "authorized_restore", now_text),
    )
    if consent:
        connection.execute(
            "INSERT INTO privacy_acceptances VALUES (7,?,?)",
            (now_text, PRIVACY_VERSION),
        )
    expiry = expires_at or (NOW + timedelta(days=30))
    connection.execute(
        "INSERT INTO subscriptions VALUES (7,'active','helper',?)",
        (expiry.isoformat(),),
    )
    connection.execute(
        "INSERT INTO action_tasks VALUES "
        "('task-open',7,'Сократить расходы',?, 'open',NULL,?)",
        ((NOW - timedelta(days=1)).isoformat(), now_text),
    )
    connection.execute(
        "INSERT INTO action_tasks VALUES "
        "('task-done',7,'Сформировать бюджет',?, 'done',?,?)",
        ((NOW - timedelta(days=3)).isoformat(),
         (NOW - timedelta(days=2)).isoformat(), now_text),
    )
    connection.execute(
        "INSERT INTO task_schedule_events "
        "(task_id,user_id,source,old_due_at,new_due_at,created_at) "
        "VALUES ('task-open',7,'manual',?,?,?)",
        (now_text, (NOW + timedelta(days=1)).isoformat(), now_text),
    )
    connection.execute(
        "INSERT INTO task_schedule_events "
        "(task_id,user_id,source,old_due_at,new_due_at,created_at) "
        "VALUES ('task-open',7,'manual',?,?,?)",
        ((NOW + timedelta(days=1)).isoformat(),
         (NOW + timedelta(days=2)).isoformat(), now_text),
    )
    connection.execute(
        "INSERT INTO financial_snapshots VALUES (7,?,100000,50000,0.25,2.0,'medium')",
        (now_text,),
    )
    connection.commit()
    return connection


def test_progress_snapshot_reads_entitlement_consent_and_all_progress_data_in_one_uow():
    connection = _connection()
    manager = _manager(connection)

    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        snapshot = uow.paid_followup.get_progress_snapshot(
            user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
        )

    assert isinstance(snapshot, PaidFollowupProgressSnapshot)
    assert snapshot.plan == "helper"
    assert (snapshot.done, snapshot.total) == (1, 2)
    assert snapshot.completed_late == 1
    assert snapshot.open_overdue == 1
    assert snapshot.repeated_tasks == (("task-open", "Сократить расходы", 2),)
    assert len(snapshot.financial_snapshots) == 1
    connection.close()


@pytest.mark.parametrize(
    "connection",
    [
        _connection(consent=False),
        _connection(blocked=True),
        _connection(expires_at=NOW - timedelta(seconds=1)),
    ],
)
def test_progress_snapshot_fails_closed_without_current_consent_or_entitlement(connection):
    manager = _manager(connection)

    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        snapshot = uow.paid_followup.get_progress_snapshot(
            user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
        )

    assert snapshot is None
    connection.close()


def test_progress_snapshot_requires_same_users_fence_to_be_locked_first():
    connection = _connection()
    manager = _manager(connection)

    with manager.user_data_unit_of_work() as uow:
        with pytest.raises(RuntimeError, match="fence must be locked first"):
            uow.paid_followup.get_progress_snapshot(
                user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
            )

    connection.close()


def test_progress_snapshot_rejects_another_users_fence():
    connection = _connection()
    manager = _manager(connection)

    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        with pytest.raises(RuntimeError, match="fence must be locked first"):
            uow.paid_followup.get_progress_snapshot(
                user_id=8, privacy_version=PRIVACY_VERSION, now=NOW
            )

    connection.close()


def _calendar_connection(*, consent=True, blocked=False, active=True):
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
        CREATE TABLE task_reminders (
            task_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, enabled INTEGER NOT NULL,
            next_at TEXT NOT NULL, last_sent_at TEXT,
            schedule_revision INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE task_schedule_events (
            event_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, user_id INTEGER NOT NULL,
            old_due_at TEXT NOT NULL, new_due_at TEXT NOT NULL,
            source TEXT NOT NULL, created_at TEXT NOT NULL
        );
        """
    )
    now_text = NOW.isoformat()
    connection.execute(
        "INSERT INTO user_authorization_fences VALUES (7,1,?,?,?)",
        (int(blocked), "privacy_revoke" if blocked else "authorized_restore", now_text),
    )
    if consent:
        connection.execute(
            "INSERT INTO privacy_acceptances VALUES (7,?,?)",
            (now_text, PRIVACY_VERSION),
        )
    if active:
        connection.execute(
            "INSERT INTO subscriptions VALUES (7,'active','helper',?)",
            ((NOW + timedelta(days=30)).isoformat(),),
        )
    connection.execute(
        "INSERT INTO action_tasks VALUES (?,?,?,?,?,?,?,0,1)",
        ("task-overdue",7,"Сократить расходы",(NOW-timedelta(days=1)).isoformat(),
         "open",None,now_text),
    )
    connection.execute(
        "INSERT INTO task_reminders VALUES (?,?,1,?,?,1)",
        ("task-overdue",7,(NOW-timedelta(hours=1)).isoformat(),now_text),
    )
    connection.commit()
    return connection


def test_calendar_rebalance_runs_under_current_consent_and_paid_entitlement():
    connection = _calendar_connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        changed = uow.paid_followup.rebalance_overdue_tasks(
            user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
        )
    assert changed == 1
    task = connection.execute(
        "SELECT due_at FROM action_tasks WHERE task_id='task-overdue'"
    ).fetchone()
    assert datetime.fromisoformat(task[0]) == NOW + timedelta(days=1)
    reminder = connection.execute(
        "SELECT next_at,last_sent_at FROM task_reminders WHERE task_id='task-overdue'"
    ).fetchone()
    assert reminder[0] == (NOW + timedelta(days=1)).isoformat()
    assert reminder[1] is None
    assert connection.execute(
        "SELECT task_revision FROM action_tasks WHERE task_id='task-overdue'"
    ).fetchone()[0] == 2
    assert connection.execute(
        "SELECT schedule_revision FROM task_reminders WHERE task_id='task-overdue'"
    ).fetchone()[0] == 2
    event = connection.execute(
        "SELECT source,old_due_at,new_due_at FROM task_schedule_events"
    ).fetchone()
    assert tuple(event) == (
        "adaptive", (NOW-timedelta(days=1)).isoformat(),
        (NOW+timedelta(days=1)).isoformat(),
    )
    connection.close()


@pytest.mark.parametrize(
    "connection",
    [
        _calendar_connection(consent=False),
        _calendar_connection(blocked=True),
        _calendar_connection(active=False),
    ],
)
def test_calendar_rebalance_fails_closed_without_consent_or_paid_access(connection):
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        changed = uow.paid_followup.rebalance_overdue_tasks(
            user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
        )
    assert changed is None
    task = connection.execute(
        "SELECT due_at FROM action_tasks WHERE task_id='task-overdue'"
    ).fetchone()
    assert task[0] == (NOW-timedelta(days=1)).isoformat()
    assert connection.execute(
        "SELECT task_revision FROM action_tasks WHERE task_id='task-overdue'"
    ).fetchone()[0] == 1
    assert connection.execute(
        "SELECT schedule_revision FROM task_reminders WHERE task_id='task-overdue'"
    ).fetchone()[0] == 1
    assert connection.execute("SELECT COUNT(*) FROM task_schedule_events").fetchone()[0] == 0
    connection.close()


def test_calendar_rebalance_requires_same_user_fence_lock_first():
    connection = _calendar_connection()
    manager = _manager(connection)
    with pytest.raises(RuntimeError, match="fence"):
        with manager.user_data_unit_of_work() as uow:
            uow.paid_followup.rebalance_overdue_tasks(
                user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
            )
    connection.close()


def _archive_connection(*, consent=True, blocked=False, active=True):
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
            created_at TEXT NOT NULL, plan_id TEXT NOT NULL,
            schedule_locked INTEGER NOT NULL DEFAULT 0, supersedes_task_id TEXT
        );
        CREATE TABLE task_schedule_events (
            event_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, user_id INTEGER NOT NULL,
            old_due_at TEXT NOT NULL, new_due_at TEXT NOT NULL,
            source TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE action_plan_revisions (
            plan_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, previous_plan_id TEXT,
            source TEXT NOT NULL, created_at TEXT NOT NULL,
            previous_open_count INTEGER NOT NULL, previous_done_count INTEGER NOT NULL,
            new_task_count INTEGER NOT NULL
        );
        CREATE TABLE plan_diagnostic_links (
            plan_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, snapshot_id TEXT NOT NULL,
            recorded_at TEXT NOT NULL, income_kopecks INTEGER NOT NULL,
            balance_kopecks INTEGER NOT NULL, debt_ratio REAL, reserve_months REAL,
            risk_level TEXT NOT NULL
        );
        """
    )
    now_text = NOW.isoformat()
    connection.execute(
        "INSERT INTO user_authorization_fences VALUES (7,1,?,?,?)",
        (int(blocked), "privacy_revoke" if blocked else "authorized_restore", now_text),
    )
    if consent:
        connection.execute(
            "INSERT INTO privacy_acceptances VALUES (7,?,?)",
            (now_text, PRIVACY_VERSION),
        )
    if active:
        connection.execute(
            "INSERT INTO subscriptions VALUES (7,'active','helper',?)",
            ((NOW + timedelta(days=30)).isoformat(),),
        )
    connection.executemany(
        "INSERT INTO action_tasks VALUES (?,?,?,?,?,?,?,?,?,?)",
        [
            ("archived-1",7,"Сократить расходы",(NOW-timedelta(days=5)).isoformat(),
             "archived",None,(NOW-timedelta(days=10)).isoformat(),"plan-old",0,None),
            ("archived-2",7,"Создать резерв",(NOW-timedelta(days=4)).isoformat(),
             "archived",None,(NOW-timedelta(days=9)).isoformat(),"plan-old",0,None),
            ("carried-1",7,"Сократить расходы",(NOW+timedelta(days=2)).isoformat(),
             "open",None,now_text,"plan-new",1,"archived-1"),
            ("other-user",8,"Чужая задача",now_text,"archived",None,now_text,"plan-other",0,None),
        ],
    )
    history_task_id = "a" * 32
    connection.execute(
        "INSERT INTO action_tasks VALUES (?,?,?,?,?,?,?,?,?,?)",
        (history_task_id,7,"Соблюдать бюджет",now_text,"open",None,now_text,"plan-new",0,None),
    )
    connection.executemany(
        "INSERT INTO task_schedule_events VALUES (?,?,?,?,?,?,?)",
        [
            ("event-1",history_task_id,7,(NOW-timedelta(days=2)).isoformat(),
             (NOW-timedelta(days=1)).isoformat(),"manual",(NOW-timedelta(days=2)).isoformat()),
            ("event-2",history_task_id,7,(NOW-timedelta(days=1)).isoformat(),
             now_text,"adaptive",(NOW-timedelta(days=1)).isoformat()),
        ],
    )
    connection.execute(
        "INSERT INTO action_plan_revisions VALUES (?,?,?,?,?,?,?,?)",
        ("plan-new",7,"plan-old","diagnostic",now_text,2,0,1),
    )
    connection.execute(
        "INSERT INTO plan_diagnostic_links VALUES (?,?,?,?,?,?,?,?,?)",
        ("plan-old",7,"snapshot-old",now_text,25000000,8000000,0.25,2.0,"medium"),
    )
    connection.commit()
    return connection


def test_archived_open_task_snapshot_excludes_carried_tasks_and_other_users():
    connection = _archive_connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        tasks = uow.paid_followup.get_archived_open_tasks(
            user_id=7, privacy_version=PRIVACY_VERSION, now=NOW, limit=30
        )
    assert [(task.task_id, task.title) for task in tasks] == [
        ("archived-2", "Создать резерв")
    ]
    assert tasks[0].plan_id == "plan-old"
    connection.close()


@pytest.mark.parametrize(
    "connection",
    [
        _archive_connection(consent=False),
        _archive_connection(blocked=True),
        _archive_connection(active=False),
    ],
)
def test_archived_open_task_snapshot_fails_closed_without_consent_or_paid_access(connection):
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        assert uow.paid_followup.get_archived_open_tasks(
            user_id=7, privacy_version=PRIVACY_VERSION, now=NOW, limit=30
        ) is None
    connection.close()


def test_archived_open_task_snapshot_requires_same_user_fence_lock_first():
    connection = _archive_connection()
    manager = _manager(connection)
    with pytest.raises(RuntimeError, match="fence"):
        with manager.user_data_unit_of_work() as uow:
            uow.paid_followup.get_archived_open_tasks(
                user_id=7, privacy_version=PRIVACY_VERSION, now=NOW, limit=30
            )
    connection.close()


def test_task_schedule_history_snapshot_reads_owned_task_and_ordered_events():
    connection = _archive_connection()
    manager = _manager(connection)
    task_id = "a" * 32
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        history = uow.paid_followup.get_task_schedule_history(
            user_id=7, task_id=task_id, privacy_version=PRIVACY_VERSION, now=NOW
        )
    assert history is not None
    assert (history.task_id, history.title, history.status) == (
        task_id, "Соблюдать бюджет", "open"
    )
    assert [event.source for event in history.events] == ["manual", "adaptive"]
    assert history.events[0].new_due_at == (NOW-timedelta(days=1)).isoformat()
    connection.close()


@pytest.mark.parametrize(
    "connection",
    [
        _archive_connection(consent=False),
        _archive_connection(blocked=True),
        _archive_connection(active=False),
    ],
)
def test_task_schedule_history_fails_closed_without_consent_or_paid_access(connection):
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        assert uow.paid_followup.get_task_schedule_history(
            user_id=7, task_id="a"*32, privacy_version=PRIVACY_VERSION, now=NOW
        ) is None
    connection.close()


def test_task_schedule_history_requires_same_user_fence_lock_first():
    connection = _archive_connection()
    manager = _manager(connection)
    with pytest.raises(RuntimeError, match="fence"):
        with manager.user_data_unit_of_work() as uow:
            uow.paid_followup.get_task_schedule_history(
                user_id=7, task_id="a"*32, privacy_version=PRIVACY_VERSION, now=NOW
            )
    connection.close()


def test_plan_history_snapshot_reads_revision_and_linked_diagnostic_metrics():
    connection = _archive_connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        history = uow.paid_followup.get_plan_history(
            user_id=7, privacy_version=PRIVACY_VERSION, now=NOW, limit=5
        )
    assert len(history) == 1
    plan = history[0]
    assert (plan.plan_id, plan.total, plan.completed) == ("plan-old", 2, 0)
    assert plan.next_revision_source == "diagnostic"
    assert plan.diagnostic_snapshot_id == "snapshot-old"
    assert plan.diagnostic_income_kopecks == 25000000
    assert plan.diagnostic_balance_kopecks == 8000000
    connection.close()


@pytest.mark.parametrize(
    "connection",
    [
        _archive_connection(consent=False),
        _archive_connection(blocked=True),
        _archive_connection(active=False),
    ],
)
def test_plan_history_snapshot_fails_closed_without_consent_or_paid_access(connection):
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        assert uow.paid_followup.get_plan_history(
            user_id=7, privacy_version=PRIVACY_VERSION, now=NOW, limit=5
        ) is None
    connection.close()


def test_plan_history_snapshot_requires_same_user_fence_lock_first():
    connection = _archive_connection()
    manager = _manager(connection)
    with pytest.raises(RuntimeError, match="fence"):
        with manager.user_data_unit_of_work() as uow:
            uow.paid_followup.get_plan_history(
                user_id=7, privacy_version=PRIVACY_VERSION, now=NOW, limit=5
            )
    connection.close()


def test_calendar_rebalance_and_task_snapshot_share_one_authorized_uow():
    connection = _calendar_connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        adjusted = uow.paid_followup.rebalance_overdue_tasks(
            user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
        )
        tasks = uow.paid_followup.get_plan_calendar(
            user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
        )
    assert adjusted == 1
    assert len(tasks) == 1
    assert tasks[0].task_id == "task-overdue"
    assert tasks[0].due_at == (NOW+timedelta(days=1)).isoformat()
    connection.close()


@pytest.mark.parametrize(
    "connection",
    [
        _calendar_connection(consent=False),
        _calendar_connection(blocked=True),
        _calendar_connection(active=False),
    ],
)
def test_calendar_snapshot_fails_closed_without_consent_or_paid_access(connection):
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        assert uow.paid_followup.get_plan_calendar(
            user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
        ) is None
    connection.close()


def test_paid_followup_delivery_authorization_requires_current_consent_and_entitlement():
    connection = _connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        assert uow.paid_followup.authorize_paid_followup_delivery(
            user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
        ) is True
    connection.close()


@pytest.mark.parametrize(
    "connection",
    [
        _connection(consent=False),
        _connection(blocked=True),
        _connection(expires_at=NOW-timedelta(seconds=1)),
    ],
)
def test_paid_followup_delivery_authorization_fails_closed_without_access(connection):
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        assert uow.paid_followup.authorize_paid_followup_delivery(
            user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
        ) is False
    connection.close()


def test_paid_followup_delivery_authorization_requires_same_user_fence_lock_first():
    connection = _connection()
    manager = _manager(connection)
    with pytest.raises(RuntimeError, match="fence"):
        with manager.user_data_unit_of_work() as uow:
            uow.paid_followup.authorize_paid_followup_delivery(
                user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
            )
    connection.close()


def _task_reminder_connection(*, consent=True, blocked=False, active=True, enabled=True, task_status="open"):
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
            due_at TEXT NOT NULL, status TEXT NOT NULL
        );
        CREATE TABLE user_reminders (
            user_id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL
        );
        CREATE TABLE task_reminders (
            task_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, enabled INTEGER NOT NULL,
            next_at TEXT NOT NULL
        );
        """
    )
    now_text = NOW.isoformat()
    connection.execute(
        "INSERT INTO user_authorization_fences VALUES (7,1,?,?,?)",
        (int(blocked), "privacy_revoke" if blocked else "authorized_restore", now_text),
    )
    if consent:
        connection.execute(
            "INSERT INTO privacy_acceptances VALUES (7,?,?)",
            (now_text, PRIVACY_VERSION),
        )
    if active:
        connection.execute(
            "INSERT INTO subscriptions VALUES (7,'active','helper',?)",
            ((NOW + timedelta(days=30)).isoformat(),),
        )
    task_id = "b" * 32
    connection.execute(
        "INSERT INTO action_tasks VALUES (?,?,?,?,?)",
        (task_id,7,"Сократить расходы",(NOW+timedelta(days=2)).isoformat(),task_status),
    )
    connection.execute("INSERT INTO user_reminders VALUES (7,?)", (int(enabled),))
    connection.execute(
        "INSERT INTO task_reminders VALUES (?,?,?,?)",
        (task_id,7,int(enabled), (NOW-timedelta(minutes=1)).isoformat()),
    )
    connection.commit()
    return connection, task_id


def test_task_reminder_delivery_snapshot_reads_task_content_only_under_paid_access():
    connection, task_id = _task_reminder_connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        snapshot = uow.paid_followup.get_task_reminder_delivery_snapshot(
            user_id=7, task_id=task_id, privacy_version=PRIVACY_VERSION, now=NOW
        )
    assert snapshot is not None
    assert snapshot.task_id == task_id
    assert snapshot.title == "Сократить расходы"
    assert snapshot.due_at == (NOW+timedelta(days=2)).isoformat()
    connection.close()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"consent": False},
        {"blocked": True},
        {"active": False},
        {"enabled": False},
        {"task_status": "done"},
    ],
)
def test_task_reminder_delivery_snapshot_fails_closed_when_access_or_reminder_is_unavailable(kwargs):
    connection, task_id = _task_reminder_connection(**kwargs)
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        assert uow.paid_followup.get_task_reminder_delivery_snapshot(
            user_id=7, task_id=task_id, privacy_version=PRIVACY_VERSION, now=NOW
        ) is None
    connection.close()


def test_task_reminder_delivery_snapshot_requires_same_user_fence_lock_first():
    connection, task_id = _task_reminder_connection()
    manager = _manager(connection)
    with pytest.raises(RuntimeError, match="fence"):
        with manager.user_data_unit_of_work() as uow:
            uow.paid_followup.get_task_reminder_delivery_snapshot(
                user_id=7, task_id=task_id, privacy_version=PRIVACY_VERSION, now=NOW
            )
    connection.close()


def test_ai_context_profile_is_read_only_when_privacy_ai_consent_and_paid_access_share_one_uow():
    connection = _connection()
    connection.execute(
        "CREATE TABLE ai_consents (user_id INTEGER PRIMARY KEY, consented_at TEXT NOT NULL)"
    )
    connection.execute(
        "CREATE TABLE user_answers (user_id INTEGER PRIMARY KEY, income_kopecks INTEGER NOT NULL,"
        "essential_expenses_kopecks INTEGER NOT NULL,discretionary_expenses_kopecks INTEGER NOT NULL,"
        "debt_payment_kopecks INTEGER NOT NULL,savings_kopecks INTEGER NOT NULL,"
        "has_overdue INTEGER NOT NULL,tracks_expenses INTEGER NOT NULL,has_budget INTEGER NOT NULL,"
        "impulse_spending INTEGER NOT NULL,income_stability TEXT NOT NULL,current_step TEXT NOT NULL)"
    )
    connection.execute("INSERT INTO ai_consents VALUES (7,?)", (NOW.isoformat(),))
    connection.execute(
        "INSERT INTO user_answers VALUES (7,5000000,2000000,500000,300000,1000000,0,1,1,0,'stable','complete')"
    )
    connection.commit()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        privacy_allowed = uow.privacy_consent.authorize_sensitive_data_delivery(
            user_id=7, privacy_version=PRIVACY_VERSION
        )
        ai_allowed = uow.ai_consent.has_ai_consent(user_id=7)
        paid = uow.paid_followup.get_progress_snapshot(
            user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
        )
        profile = (
            uow.diagnostic_progress.get_completed_profile(
                user_id=7, privacy_version=PRIVACY_VERSION
            )
            if privacy_allowed and ai_allowed and paid is not None
            else None
        )
    assert privacy_allowed is True
    assert ai_allowed is True
    assert paid is not None and paid.plan == "helper"
    assert profile is not None and profile.income_kopecks == 5000000
    connection.close()


def test_ai_context_profile_is_not_read_when_separate_ai_consent_is_missing():
    connection = _connection()
    connection.execute(
        "CREATE TABLE ai_consents (user_id INTEGER PRIMARY KEY, consented_at TEXT NOT NULL)"
    )
    connection.execute(
        "CREATE TABLE user_answers (user_id INTEGER PRIMARY KEY, income_kopecks INTEGER NOT NULL,"
        "essential_expenses_kopecks INTEGER NOT NULL,discretionary_expenses_kopecks INTEGER NOT NULL,"
        "debt_payment_kopecks INTEGER NOT NULL,savings_kopecks INTEGER NOT NULL,"
        "has_overdue INTEGER NOT NULL,tracks_expenses INTEGER NOT NULL,has_budget INTEGER NOT NULL,"
        "impulse_spending INTEGER NOT NULL,income_stability TEXT NOT NULL,current_step TEXT NOT NULL)"
    )
    connection.execute(
        "INSERT INTO user_answers VALUES (7,5000000,2000000,500000,300000,1000000,0,1,1,0,'stable','complete')"
    )
    connection.commit()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        privacy_allowed = uow.privacy_consent.authorize_sensitive_data_delivery(
            user_id=7, privacy_version=PRIVACY_VERSION
        )
        ai_allowed = uow.ai_consent.has_ai_consent(user_id=7)
        paid = (
            uow.paid_followup.get_progress_snapshot(
                user_id=7, privacy_version=PRIVACY_VERSION, now=NOW
            )
            if privacy_allowed and ai_allowed else None
        )
        profile = (
            uow.diagnostic_progress.get_completed_profile(
                user_id=7, privacy_version=PRIVACY_VERSION
            )
            if paid is not None else None
        )
    assert privacy_allowed is True
    assert ai_allowed is False
    assert paid is None
    assert profile is None
    connection.close()
