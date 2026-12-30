import json
import sqlite3
import uuid
from datetime import datetime, timezone

import pytest

from sqlite_payment_capabilities import sqlite_capability_builder
from sqlite_transaction_session import SQLiteTransactionSessionFactory
from transaction_manager import DefaultTransactionManager
from transaction_uow import DiagnosticFinalizationCommand
from storage import StorageError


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


def _connection(*, consent=True, blocked=False):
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
            user_id INTEGER PRIMARY KEY, plan TEXT NOT NULL, status TEXT NOT NULL,
            starts_at TEXT NOT NULL, expires_at TEXT NOT NULL,
            telegram_charge_id TEXT NOT NULL, auto_renew INTEGER NOT NULL DEFAULT 1,
            last_payment_charge_id TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL
        );
        CREATE TABLE diagnostic_progress (
            user_id INTEGER PRIMARY KEY, answers_json TEXT NOT NULL, current_step TEXT NOT NULL
        );
        CREATE TABLE financial_snapshots (
            snapshot_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, recorded_at TEXT NOT NULL,
            income_kopecks INTEGER NOT NULL, balance_kopecks INTEGER NOT NULL,
            debt_ratio TEXT, reserve_months TEXT, risk_level TEXT NOT NULL
        );
        CREATE TABLE user_answers (
            user_id INTEGER PRIMARY KEY, income_kopecks INTEGER NOT NULL,
            essential_expenses_kopecks INTEGER NOT NULL,
            discretionary_expenses_kopecks INTEGER NOT NULL,
            debt_payment_kopecks INTEGER NOT NULL, savings_kopecks INTEGER NOT NULL,
            has_overdue INTEGER NOT NULL, tracks_expenses INTEGER NOT NULL,
            has_budget INTEGER NOT NULL, impulse_spending INTEGER NOT NULL,
            income_stability TEXT NOT NULL, current_step TEXT NOT NULL
        );
        CREATE TABLE action_tasks (
            task_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, title TEXT NOT NULL,
            due_at TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
            completed_at TEXT, plan_id TEXT NOT NULL,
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
        CREATE TABLE plan_diagnostic_links (
            plan_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, snapshot_id TEXT NOT NULL,
            recorded_at TEXT NOT NULL, income_kopecks INTEGER NOT NULL,
            balance_kopecks INTEGER NOT NULL, debt_ratio TEXT, reserve_months TEXT,
            risk_level TEXT NOT NULL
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
    connection.commit()
    return connection


def _manager(connection):
    return DefaultTransactionManager(
        SQLiteTransactionSessionFactory(
            _connection_factory=connection.new_connection,
            _capability_builder=sqlite_capability_builder,
        )
    )


def test_diagnostic_progress_save_and_read_use_one_consent_bound_capability():
    connection = _connection()
    manager = _manager(connection)
    payload = '{"user_id":7,"income_kopecks":5000000,"current_step":"essential"}'
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        uow.diagnostic_progress.save_progress_record(
            user_id=7, answers_json=payload, current_step="essential",
            privacy_version=PRIVACY_VERSION,
        )
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        record = uow.diagnostic_progress.get_progress_record(
            user_id=7, privacy_version=PRIVACY_VERSION
        )
    assert record is not None
    assert (record.user_id, record.answers_json, record.current_step) == (
        7, payload, "essential"
    )
    connection.close()


@pytest.mark.parametrize(
    "kwargs",
    [{"consent": False}, {"blocked": True}],
)
def test_diagnostic_progress_save_fails_closed_without_current_consent(kwargs):
    connection = _connection(**kwargs)
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        saved = uow.diagnostic_progress.save_progress_record(
            user_id=7, answers_json='{"user_id":7,"current_step":"essential"}', current_step="essential",
            privacy_version=PRIVACY_VERSION,
        )
    assert saved is False
    assert connection.execute("SELECT COUNT(*) FROM diagnostic_progress").fetchone()[0] == 0
    connection.close()


def test_diagnostic_progress_read_fails_closed_after_consent_version_changes():
    connection = _connection()
    connection.execute(
        "INSERT INTO diagnostic_progress VALUES (7,'{}','essential')"
    )
    connection.execute(
        "UPDATE privacy_acceptances SET version='privacy-v2' WHERE user_id=7"
    )
    connection.commit()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        record = uow.diagnostic_progress.get_progress_record(
            user_id=7, privacy_version=PRIVACY_VERSION
        )
    assert record is None
    connection.close()


def test_diagnostic_progress_delete_is_allowed_after_consent_revoke():
    connection = _connection(blocked=True, consent=False)
    connection.execute("INSERT INTO diagnostic_progress VALUES (7,'{}','essential')")
    connection.commit()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        deleted = uow.diagnostic_progress.delete_progress_record(user_id=7)
    assert deleted is True
    assert connection.execute("SELECT COUNT(*) FROM diagnostic_progress").fetchone()[0] == 0
    connection.close()


def test_diagnostic_progress_capability_requires_fence_lock_first():
    connection = _connection()
    manager = _manager(connection)
    with pytest.raises(RuntimeError, match="fence"):
        with manager.user_data_unit_of_work() as uow:
            uow.diagnostic_progress.get_progress_record(
                user_id=7, privacy_version=PRIVACY_VERSION
            )
    connection.close()


def test_financial_history_reads_bounded_newest_first_under_current_consent():
    connection = _connection()
    connection.executemany(
        "INSERT INTO financial_snapshots VALUES (?,?,?,?,?,?,?,?)",
        [
            ("old", 7, "2026-12-01T00:00:00+00:00", 100, 10, "0.1", "1.0", "low"),
            ("new", 7, "2026-12-02T00:00:00+00:00", 200, 20, "0.2", "2.0", "medium"),
            ("other", 8, "2026-12-03T00:00:00+00:00", 300, 30, "0.3", "3.0", "high"),
        ],
    )
    connection.commit()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        rows = uow.financial_history.get_snapshots(
            user_id=7, privacy_version=PRIVACY_VERSION, limit=1
        )
    assert rows is not None
    assert len(rows) == 1
    assert rows[0].recorded_at == "2026-12-02T00:00:00+00:00"
    assert rows[0].balance_kopecks == 20
    connection.close()


@pytest.mark.parametrize(
    "kwargs", [{"consent": False}, {"blocked": True}]
)
def test_financial_history_fails_closed_without_current_consent(kwargs):
    connection = _connection(**kwargs)
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        rows = uow.financial_history.get_snapshots(
            user_id=7, privacy_version=PRIVACY_VERSION, limit=12
        )
    assert rows is None
    connection.close()


def test_financial_history_requires_fence_and_bounded_limit():
    connection = _connection()
    manager = _manager(connection)
    with pytest.raises(RuntimeError, match="fence"):
        with manager.user_data_unit_of_work() as uow:
            uow.financial_history.get_snapshots(
                user_id=7, privacy_version=PRIVACY_VERSION, limit=12
            )
    with pytest.raises(ValueError, match="limit"):
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            uow.financial_history.get_snapshots(
                user_id=7, privacy_version=PRIVACY_VERSION, limit=13
            )
    connection.close()


def _diagnostic_finalization_command(*, plan_id=None, snapshot_id=None, expected_subscription_plan=None):
    task_titles = ("Составить бюджет", "Сформировать резерв")
    due_days = (7, 14)
    if expected_subscription_plan == "premium":
        task_titles += ("Контрольная точка 90 дней: повтори диагностику и обнови план.",)
        due_days += (90,)
    elif expected_subscription_plan == "helper":
        task_titles += ("Контрольная точка 30 дней: пересмотри бюджет и оцени прогресс.",)
        due_days += (30,)
    answers = {
        "user_id": 7,
        "income_kopecks": 5000000,
        "essential_expenses_kopecks": 1200000,
        "discretionary_expenses_kopecks": 300000,
        "debt_payment_kopecks": 400000,
        "savings_kopecks": 800000,
        "has_overdue": False,
        "tracks_expenses": True,
        "has_budget": True,
        "impulse_spending": False,
        "income_stability": "unstable",
        "current_step": "complete",
    }
    progress = dict(answers)
    progress["income_stability"] = "stable"
    progress["current_step"] = "stability"
    progress["schema_version"] = 2
    progress["last_message_id"] = 123
    return DiagnosticFinalizationCommand(
        user_id=7,
        privacy_version=PRIVACY_VERSION,
        answers_json=json.dumps(answers),
        balance_kopecks=1000000,
        debt_ratio="0.08",
        reserve_months="0.67",
        risk_level="medium",
        task_titles=task_titles,
        due_days=due_days,
        now=NOW,
        plan_id=plan_id or uuid.uuid4().hex,
        snapshot_id=snapshot_id or uuid.uuid4().hex,
        expected_subscription_plan=expected_subscription_plan,
    ), progress


def _insert_final_progress(connection, progress):
    connection.execute(
        "INSERT INTO diagnostic_progress VALUES (?,?,?)",
        (7, json.dumps(progress), "stability"),
    )
    connection.commit()


def test_diagnostic_finalization_commits_profile_snapshot_and_plan_atomically():
    connection = _connection()
    command, progress = _diagnostic_finalization_command()
    _insert_final_progress(connection, progress)
    connection.executemany(
        "INSERT INTO action_tasks "
        "(task_id,user_id,title,due_at,status,created_at,completed_at,plan_id) "
        "VALUES (?,?,?,?,?,?,?,?)",
        [
            ("old-open",7,"Старая открытая задача","2026-12-29T12:00:00+00:00",
             "open","2026-12-20T12:00:00+00:00",None,"old-plan"),
            ("old-done",7,"Старая выполненная задача","2026-12-27T12:00:00+00:00",
             "done","2026-12-20T12:00:00+00:00","2026-12-27T12:00:00+00:00","old-plan"),
        ],
    )
    connection.executemany(
        "INSERT INTO task_reminders VALUES (?,?,1,?,NULL,1)",
        [
            ("old-open",7,"2026-12-29T12:00:00+00:00"),
            ("old-done",7,"2026-12-27T12:00:00+00:00"),
        ],
    )
    connection.commit()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        assert uow.diagnostic_finalization.finalize_diagnostic(command=command) is True

    profile = connection.execute(
        "SELECT income_stability,current_step FROM user_answers WHERE user_id=7"
    ).fetchone()
    assert tuple(profile) == ("unstable", "complete")
    assert connection.execute("SELECT COUNT(*) FROM diagnostic_progress").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM financial_snapshots").fetchone()[0] == 1
    assert connection.execute("SELECT COUNT(*) FROM action_tasks WHERE status='open'").fetchone()[0] == 2
    assert connection.execute("SELECT COUNT(*) FROM task_reminders WHERE enabled=1").fetchone()[0] == 2
    assert connection.execute(
        "SELECT task_revision FROM action_tasks WHERE task_id IN ('old-open','old-done') "
        "ORDER BY task_id"
    ).fetchall()
    assert [tuple(row) for row in connection.execute(
        "SELECT task_revision FROM action_tasks WHERE task_id IN ('old-open','old-done') "
        "ORDER BY task_id"
    ).fetchall()] == [(2,), (2,)]
    assert connection.execute(
        "SELECT schedule_revision FROM task_reminders WHERE task_id IN ('old-open','old-done') "
        "ORDER BY task_id"
    ).fetchall()
    assert [tuple(row) for row in connection.execute(
        "SELECT schedule_revision FROM task_reminders WHERE task_id IN ('old-open','old-done') "
        "ORDER BY task_id"
    ).fetchall()] == [(2,), (2,)]
    assert connection.execute(
        "SELECT MIN(task_revision),MAX(task_revision) FROM action_tasks WHERE status='open'"
    ).fetchone()
    assert tuple(connection.execute(
        "SELECT MIN(task_revision),MAX(task_revision) FROM action_tasks WHERE status='open'"
    ).fetchone()) == (1, 1)
    assert connection.execute(
        "SELECT MIN(schedule_revision),MAX(schedule_revision) FROM task_reminders WHERE enabled=1"
    ).fetchone()
    assert tuple(connection.execute(
        "SELECT MIN(schedule_revision),MAX(schedule_revision) FROM task_reminders WHERE enabled=1"
    ).fetchone()) == (1, 1)
    assert connection.execute("SELECT COUNT(*) FROM action_plan_revisions").fetchone()[0] == 1
    assert connection.execute("SELECT COUNT(*) FROM plan_diagnostic_links").fetchone()[0] == 1
    archived = connection.execute(
        "SELECT task_id,status FROM action_tasks WHERE plan_id='old-plan' ORDER BY task_id"
    ).fetchall()
    assert [tuple(row) for row in archived] == [
        ("old-done", "archived_done"), ("old-open", "archived")
    ]
    assert connection.execute(
        "SELECT COUNT(*) FROM task_reminders WHERE user_id=7 AND enabled=0"
    ).fetchone()[0] == 2
    revision = connection.execute(
        "SELECT previous_plan_id,previous_open_count,previous_done_count "
        "FROM action_plan_revisions"
    ).fetchone()
    assert tuple(revision) == ("old-plan", 1, 1)
    connection.close()


def test_diagnostic_finalization_exact_retry_is_idempotent():
    connection = _connection()
    command, progress = _diagnostic_finalization_command()
    _insert_final_progress(connection, progress)
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        assert uow.diagnostic_finalization.finalize_diagnostic(command=command) is True
    retry, _ = _diagnostic_finalization_command()
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        assert uow.diagnostic_finalization.finalize_diagnostic(command=retry) is False
    assert connection.execute("SELECT COUNT(*) FROM financial_snapshots").fetchone()[0] == 1
    assert connection.execute("SELECT COUNT(*) FROM action_tasks").fetchone()[0] == 2
    connection.close()


def test_diagnostic_finalization_fails_closed_without_current_consent():
    connection = _connection(consent=False)
    command, progress = _diagnostic_finalization_command()
    _insert_final_progress(connection, progress)
    manager = _manager(connection)
    with pytest.raises(StorageError, match="privacy consent"):
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            uow.diagnostic_finalization.finalize_diagnostic(command=command)
    assert connection.execute("SELECT COUNT(*) FROM diagnostic_progress").fetchone()[0] == 1
    assert connection.execute("SELECT COUNT(*) FROM user_answers").fetchone()[0] == 0
    connection.close()


def test_diagnostic_finalization_rolls_back_every_write_on_plan_failure():
    connection = _connection()
    command, progress = _diagnostic_finalization_command()
    _insert_final_progress(connection, progress)
    connection.execute(
        "CREATE TRIGGER reject_plan_revision BEFORE INSERT ON action_plan_revisions "
        "BEGIN SELECT RAISE(ABORT,'forced plan revision failure'); END"
    )
    connection.commit()
    manager = _manager(connection)
    with pytest.raises(sqlite3.IntegrityError, match="forced plan revision failure"):
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            uow.diagnostic_finalization.finalize_diagnostic(command=command)
    assert connection.execute("SELECT COUNT(*) FROM user_answers").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM diagnostic_progress").fetchone()[0] == 1
    assert connection.execute("SELECT COUNT(*) FROM financial_snapshots").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM action_tasks").fetchone()[0] == 0
    connection.close()


def test_diagnostic_finalization_rejects_mismatched_submitted_answers_without_writes():
    connection = _connection()
    command, progress = _diagnostic_finalization_command()
    progress["income_kopecks"] += 1
    _insert_final_progress(connection, progress)
    manager = _manager(connection)
    with pytest.raises(StorageError, match="do not match persisted progress"):
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            uow.diagnostic_finalization.finalize_diagnostic(command=command)
    assert connection.execute("SELECT COUNT(*) FROM user_answers").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM diagnostic_progress").fetchone()[0] == 1
    assert connection.execute("SELECT COUNT(*) FROM financial_snapshots").fetchone()[0] == 0
    connection.close()


def test_diagnostic_finalization_fails_closed_when_authorization_fence_is_blocked():
    connection = _connection(blocked=True)
    command, progress = _diagnostic_finalization_command()
    _insert_final_progress(connection, progress)
    manager = _manager(connection)
    with pytest.raises(StorageError, match="privacy consent"):
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            uow.diagnostic_finalization.finalize_diagnostic(command=command)
    assert connection.execute("SELECT COUNT(*) FROM user_answers").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM diagnostic_progress").fetchone()[0] == 1
    connection.close()


def test_diagnostic_finalization_requires_same_user_fence_lock_first():
    connection = _connection()
    command, progress = _diagnostic_finalization_command()
    _insert_final_progress(connection, progress)
    manager = _manager(connection)
    with pytest.raises(RuntimeError, match="fence"):
        with manager.user_data_unit_of_work() as uow:
            uow.diagnostic_finalization.finalize_diagnostic(command=command)
    assert connection.execute("SELECT COUNT(*) FROM user_answers").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM diagnostic_progress").fetchone()[0] == 1
    connection.close()


def test_sensitive_data_delivery_is_authorized_only_with_current_consent_and_open_fence():
    connection = _connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        assert uow.privacy_consent.authorize_sensitive_data_delivery(
            user_id=7, privacy_version=PRIVACY_VERSION
        ) is True
    connection.close()


def test_sensitive_data_delivery_is_rejected_after_privacy_consent_is_removed():
    connection = _connection(consent=False)
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        assert uow.privacy_consent.authorize_sensitive_data_delivery(
            user_id=7, privacy_version=PRIVACY_VERSION
        ) is False
    connection.close()


def test_sensitive_data_delivery_is_rejected_when_authorization_fence_is_blocked():
    connection = _connection(blocked=True)
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        assert uow.privacy_consent.authorize_sensitive_data_delivery(
            user_id=7, privacy_version=PRIVACY_VERSION
        ) is False
    connection.close()


def test_sensitive_data_delivery_requires_same_user_fence_lock_first():
    connection = _connection()
    manager = _manager(connection)
    with pytest.raises(RuntimeError, match="fence"):
        with manager.user_data_unit_of_work() as uow:
            uow.privacy_consent.authorize_sensitive_data_delivery(
                user_id=7, privacy_version=PRIVACY_VERSION
            )
    connection.close()


def test_sensitive_data_delivery_rejects_stale_privacy_version():
    connection = _connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        assert uow.privacy_consent.authorize_sensitive_data_delivery(
            user_id=7, privacy_version="old-privacy-version"
        ) is False
    connection.close()


def test_sensitive_data_delivery_is_rejected_if_consent_is_revoked_after_finalization():
    connection = _connection()
    command, progress = _diagnostic_finalization_command()
    _insert_final_progress(connection, progress)
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        assert uow.diagnostic_finalization.finalize_diagnostic(command=command) is True

    connection.execute("DELETE FROM privacy_acceptances WHERE user_id=7")
    connection.commit()
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        assert uow.privacy_consent.authorize_sensitive_data_delivery(
            user_id=7, privacy_version=PRIVACY_VERSION
        ) is False
    connection.close()


def test_active_plan_tasks_are_read_as_immutable_snapshot_under_current_consent():
    connection = _connection()
    now = NOW.isoformat()
    connection.execute(
        "INSERT INTO action_tasks VALUES (?,?,?,?,?,?,?,?,1)",
        ("task-open",7,"Сократить расходы",(NOW+timedelta(days=2)).isoformat(),
         "open",now,None,"plan-7"),
    )
    connection.execute(
        "INSERT INTO action_tasks VALUES (?,?,?,?,?,?,?,?,1)",
        ("task-done",7,"Составить бюджет",(NOW-timedelta(days=1)).isoformat(),
         "done",now,(NOW-timedelta(hours=1)).isoformat(),"plan-7"),
    )
    connection.execute(
        "INSERT INTO action_tasks VALUES (?,?,?,?,?,?,?,?,1)",
        ("other-user",8,"Чужая задача",now,"open",now,None,"plan-8"),
    )
    connection.commit()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        tasks = uow.privacy_consent.get_active_tasks(
            user_id=7, privacy_version=PRIVACY_VERSION
        )

    assert [(task.task_id, task.status) for task in tasks] == [
        ("task-done", "done"), ("task-open", "open")
    ]
    assert tasks[0].completed_at == (NOW-timedelta(hours=1)).isoformat()
    assert tasks[1].title == "Сократить расходы"
    connection.close()


@pytest.mark.parametrize(
    "connection",
    [_connection(consent=False), _connection(blocked=True)],
)
def test_active_plan_tasks_fail_closed_without_current_consent_or_open_fence(connection):
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        assert uow.privacy_consent.get_active_tasks(
            user_id=7, privacy_version=PRIVACY_VERSION
        ) is None
    connection.close()


def test_active_plan_tasks_require_same_user_fence_lock_first():
    connection = _connection()
    manager = _manager(connection)
    with pytest.raises(RuntimeError, match="fence"):
        with manager.user_data_unit_of_work() as uow:
            uow.privacy_consent.get_active_tasks(
                user_id=7, privacy_version=PRIVACY_VERSION
            )
    connection.close()


def test_active_plan_tasks_reject_stale_privacy_version():
    connection = _connection()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        assert uow.privacy_consent.get_active_tasks(
            user_id=7, privacy_version="stale-version"
        ) is None
    connection.close()


def test_last_result_profile_and_active_tasks_are_read_under_one_consent_fenced_uow():
    connection = _connection()
    now = NOW.isoformat()
    connection.execute(
        "INSERT INTO user_answers VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (7,5000000,2000000,500000,300000,1000000,0,1,1,0,"stable","complete"),
    )
    connection.execute(
        "INSERT INTO action_tasks VALUES (?,?,?,?,?,?,?,?,1)",
        ("a"*32,7,"Сформировать резерв",(NOW).isoformat(),"open",now,None,"plan-1"),
    )
    connection.commit()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        allowed = uow.privacy_consent.authorize_sensitive_data_delivery(
            user_id=7, privacy_version=PRIVACY_VERSION
        )
        profile = uow.diagnostic_progress.get_completed_profile(
            user_id=7, privacy_version=PRIVACY_VERSION
        )
        tasks = uow.privacy_consent.get_active_tasks(
            user_id=7, privacy_version=PRIVACY_VERSION
        )
    assert allowed is True
    assert profile is not None
    assert (profile.user_id, profile.income_kopecks, profile.current_step) == (
        7, 5000000, "complete"
    )
    assert len(tasks) == 1
    assert (tasks[0].task_id, tasks[0].title, tasks[0].status) == (
        "a"*32, "Сформировать резерв", "open"
    )
    connection.close()


@pytest.mark.parametrize("kwargs", [{"consent": False}, {"blocked": True}])
def test_last_result_profile_and_tasks_are_unavailable_without_current_consent(kwargs):
    connection = _connection(**kwargs)
    now = NOW.isoformat()
    connection.execute(
        "INSERT INTO user_answers VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (7,5000000,2000000,500000,300000,1000000,0,1,1,0,"stable","complete"),
    )
    connection.commit()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        allowed = uow.privacy_consent.authorize_sensitive_data_delivery(
            user_id=7, privacy_version=PRIVACY_VERSION
        )
        profile = uow.diagnostic_progress.get_completed_profile(
            user_id=7, privacy_version=PRIVACY_VERSION
        )
        tasks = uow.privacy_consent.get_active_tasks(
            user_id=7, privacy_version=PRIVACY_VERSION
        )
    assert allowed is False
    assert profile is None
    assert tasks is None
    connection.close()


def test_completed_diagnostic_profile_requires_same_user_fence_lock_first():
    connection = _connection()
    manager = _manager(connection)
    with pytest.raises(RuntimeError, match="fence"):
        with manager.user_data_unit_of_work() as uow:
            uow.diagnostic_progress.get_completed_profile(
                user_id=7, privacy_version=PRIVACY_VERSION
            )
    connection.close()


def test_completed_diagnostic_profile_does_not_expose_in_progress_answers():
    connection = _connection()
    connection.execute(
        "INSERT INTO user_answers VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (7,5000000,2000000,500000,300000,1000000,0,1,1,0,"stable","income"),
    )
    connection.commit()
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        profile = uow.diagnostic_progress.get_completed_profile(
            user_id=7, privacy_version=PRIVACY_VERSION
        )
    assert profile is None
    connection.close()


def test_diagnostic_finalization_rejects_subscription_plan_changed_after_preflight():
    connection = _connection()
    now = NOW.isoformat()
    connection.execute(
        "INSERT INTO subscriptions VALUES (7,'helper','active',?,?, 'charge-1',1,'charge-1',?)",
        (now, (NOW.replace(day=29)).isoformat(), now),
    )
    command, progress = _diagnostic_finalization_command(expected_subscription_plan="premium")
    _insert_final_progress(connection, progress)
    manager = _manager(connection)
    with pytest.raises(StorageError, match="subscription changed"):
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            uow.diagnostic_finalization.finalize_diagnostic(command=command)
    assert connection.execute("SELECT COUNT(*) FROM user_answers").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM financial_snapshots").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM action_tasks").fetchone()[0] == 0
    connection.close()


def test_diagnostic_finalization_rejects_subscription_expired_before_atomic_commit():
    connection = _connection()
    now = NOW.isoformat()
    expired = NOW.replace(day=27).isoformat()
    connection.execute(
        "INSERT INTO subscriptions VALUES (7,'premium','active',?,?, 'charge-1',1,'charge-1',?)",
        (expired, expired, now),
    )
    command, progress = _diagnostic_finalization_command(expected_subscription_plan="premium")
    _insert_final_progress(connection, progress)
    manager = _manager(connection)
    with pytest.raises(StorageError, match="subscription changed"):
        with manager.user_data_unit_of_work() as uow:
            uow.authorization_fence.lock_authorization_fence(7)
            uow.diagnostic_finalization.finalize_diagnostic(command=command)
    assert connection.execute("SELECT COUNT(*) FROM user_answers").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM financial_snapshots").fetchone()[0] == 0
    assert connection.execute("SELECT COUNT(*) FROM action_tasks").fetchone()[0] == 0
    connection.close()


def test_diagnostic_finalization_accepts_matching_active_subscription_plan():
    connection = _connection()
    now = NOW.isoformat()
    expires = NOW.replace(day=29).isoformat()
    connection.execute(
        "INSERT INTO subscriptions VALUES (7,'premium','active',?,?, 'charge-1',1,'charge-1',?)",
        (now, expires, now),
    )
    command, progress = _diagnostic_finalization_command(expected_subscription_plan="premium")
    _insert_final_progress(connection, progress)
    manager = _manager(connection)
    with manager.user_data_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(7)
        assert uow.diagnostic_finalization.finalize_diagnostic(command=command) is True
    assert connection.execute("SELECT COUNT(*) FROM action_tasks WHERE title LIKE 'Контрольная точка 90 дней%'").fetchone()[0] == 1
    connection.close()
