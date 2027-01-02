from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from postgres_authorization_fence import PostgresTransactionLockOrder
from transaction_uow import ArchivedTaskSnapshot, UserTaskSnapshot
from postgres_user_data_paid_followup import PostgresUserDataPaidFollowupCapability


class _Status:
    IDLE = 0
    INTRANS = 2


class _Cursor:
    def __init__(self, rows=()):
        self.rows = list(rows)
        self.rowcount = len(self.rows)

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def fetchall(self):
        rows, self.rows = self.rows, []
        return rows


class _Connection:
    def __init__(self, responses=()):
        self.info = SimpleNamespace(transaction_status=_Status.INTRANS)
        self.responses = list(responses)
        self.calls = []

    def execute(self, sql, params=()):
        self.calls.append((sql, params))
        rows = self.responses.pop(0) if self.responses else ()
        if rows is None:
            rows = ()
        if isinstance(rows, dict):
            rows = [rows]
        return _Cursor(rows)


def _order(user_id=7):
    order = PostgresTransactionLockOrder()
    order.fence_user_id = user_id
    order.fence_dispatch_blocked = False
    return order


def test_paid_followup_requires_active_transaction_and_same_user_fence():
    connection = _Connection()
    connection.info.transaction_status = _Status.IDLE
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    with pytest.raises(RuntimeError, match="active owning transaction"):
        capability.get_plan_calendar(
            user_id=7, privacy_version="2027-01",
            now=datetime(2027, 1, 2, tzinfo=timezone.utc),
        )

    assert connection.calls == []


def test_plan_calendar_requires_current_consent_and_active_paid_subscription():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        [
            {
                "task_id": "a" * 32,
                "title": "Составить бюджет",
                "due_at": "2027-01-03T00:00:00+00:00",
                "status": "open",
                "completed_at": None,
                "created_at": "2027-01-02T00:00:00+00:00",
            }
        ],
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    result = capability.get_plan_calendar(
        user_id=7, privacy_version="2027-01", now=now
    )

    assert result == (
        UserTaskSnapshot(
            task_id="a" * 32,
            title="Составить бюджет",
            due_at="2027-01-03T00:00:00+00:00",
            status="open",
            completed_at=None,
            created_at="2027-01-02T00:00:00+00:00",
        ),
    )
    assert all("%s" in sql or "SELECT" in sql for sql, _ in connection.calls)
    assert connection.calls[0][1] == (7,)
    assert connection.calls[1][1] == (7, "2027-01")
    assert connection.calls[2][1] == (7,)


def test_plan_calendar_denies_missing_consent_without_reading_tasks():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([
        {"dispatch_blocked": False},
        None,
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    result = capability.get_plan_calendar(
        user_id=7, privacy_version="2027-01", now=now
    )

    assert result is None
    assert len(connection.calls) == 2


def test_plan_history_returns_prior_plan_and_diagnostic_projection():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    history = {
        "plan_id": "b" * 32,
        "created_at": "2026-12-01T00:00:00+00:00",
        "total": 5,
        "completed": 2,
        "first_due_at": "2026-12-02T00:00:00+00:00",
        "last_due_at": "2026-12-10T00:00:00+00:00",
        "next_revision_source": "diagnostic_refresh",
        "revised_at": "2026-12-15T00:00:00+00:00",
        "previous_open_count": 3,
        "previous_done_count": 2,
        "new_task_count": 4,
        "diagnostic_recorded_at": "2026-12-01T00:00:00+00:00",
        "diagnostic_snapshot_id": "c" * 32,
        "diagnostic_income_kopecks": 15000000,
        "diagnostic_balance_kopecks": 2500000,
        "diagnostic_debt_ratio": 0.2,
        "diagnostic_reserve_months": 1.5,
        "diagnostic_risk_level": "medium",
    }
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        [history],
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    result = capability.get_plan_history(
        user_id=7, privacy_version="2027-01", now=now, limit=10
    )

    assert len(result) == 1
    assert result[0].plan_id == "b" * 32
    assert result[0].completed == 2
    assert result[0].diagnostic_income_kopecks == 15000000
    assert result[0].diagnostic_debt_ratio == 0.2
    assert connection.calls[-1][1] == (7, 10)
    assert "LEFT JOIN action_plan_revisions AS revision" in connection.calls[-1][0]
    assert "LEFT JOIN plan_diagnostic_links" in connection.calls[-1][0]


def test_plan_history_rejects_invalid_limit_before_history_query():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    with pytest.raises(ValueError, match="between 1 and 20"):
        capability.get_plan_history(
            user_id=7, privacy_version="2027-01", now=now, limit=21
        )

    assert len(connection.calls) == 3


def test_plan_history_denies_expired_subscription_without_reading_history():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-01-02T11:59:59+00:00"},
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    result = capability.get_plan_history(
        user_id=7, privacy_version="2027-01", now=now, limit=10
    )

    assert result is None
    assert len(connection.calls) == 3


def test_task_schedule_history_returns_only_owned_task_and_ordered_events():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    task_id = "d" * 32
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        {
            "task_id": task_id,
            "title": "Проверить расходы",
            "status": "open",
            "due_at": "2027-01-08T00:00:00+00:00",
        },
        [{
            "old_due_at": "2027-01-05T00:00:00+00:00",
            "new_due_at": "2027-01-08T00:00:00+00:00",
            "source": "user",
            "created_at": "2027-01-02T10:00:00+00:00",
        }],
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    result = capability.get_task_schedule_history(
        user_id=7, task_id=task_id, privacy_version="2027-01", now=now
    )

    assert result.task_id == task_id
    assert result.title == "Проверить расходы"
    assert len(result.events) == 1
    assert result.events[0].source == "user"
    assert connection.calls[-2][1] == (7, task_id)
    assert connection.calls[-1][1] == (7, task_id)
    assert "ORDER BY created_at,event_id" in connection.calls[-1][0]


def test_task_schedule_history_rejects_invalid_identifier_before_task_query():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    with pytest.raises(ValueError, match="Invalid task identifier"):
        capability.get_task_schedule_history(
            user_id=7, task_id="not-a-task", privacy_version="2027-01", now=now
        )

    assert len(connection.calls) == 3


def test_task_schedule_history_returns_none_for_missing_owned_task():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        None,
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    result = capability.get_task_schedule_history(
        user_id=7, task_id="e" * 32, privacy_version="2027-01", now=now
    )

    assert result is None
    assert len(connection.calls) == 4



def test_archived_open_tasks_returns_only_uncarried_owned_tasks():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    task_id = "f" * 32
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        [{
            "task_id": task_id,
            "plan_id": "a" * 32,
            "title": "Разобрать старые расходы",
            "due_at": "2026-12-20T00:00:00+00:00",
            "created_at": "2026-12-01T00:00:00+00:00",
            "schedule_locked": True,
        }],
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    result = capability.get_archived_open_tasks(
        user_id=7, privacy_version="2027-01", now=now, limit=25
    )

    assert result == (
        ArchivedTaskSnapshot(
            task_id=task_id,
            plan_id="a" * 32,
            title="Разобрать старые расходы",
            due_at="2026-12-20T00:00:00+00:00",
            created_at="2026-12-01T00:00:00+00:00",
            schedule_locked=True,
        ),
    )
    sql, params = connection.calls[-1]
    assert "archived.status='archived'" in sql
    assert "NOT EXISTS" in sql
    assert "carried.supersedes_task_id=archived.task_id" in sql
    assert "ORDER BY archived.created_at DESC,archived.due_at,archived.task_id" in sql
    assert params == (7, 25)


def test_archived_open_tasks_denies_without_paid_access():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([{"dispatch_blocked": True}])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    assert capability.get_archived_open_tasks(
        user_id=7, privacy_version="2027-01", now=now, limit=25
    ) is None
    assert len(connection.calls) == 1


@pytest.mark.parametrize("limit", [0, 101, True, 1.5])
def test_archived_open_tasks_rejects_invalid_limit(limit):
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    with pytest.raises(ValueError, match="between 1 and 100"):
        capability.get_archived_open_tasks(
            user_id=7, privacy_version="2027-01", now=now, limit=limit
        )
    assert len(connection.calls) == 3


def test_archived_open_tasks_rejects_malformed_persisted_row():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        [{"task_id": "a" * 32}],
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    with pytest.raises(RuntimeError, match="persisted archived task row is invalid"):
        capability.get_archived_open_tasks(
            user_id=7, privacy_version="2027-01", now=now, limit=25
        )




def test_rebalance_overdue_tasks_moves_unlocked_task_and_updates_reminder_audit():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    task_id = "1" * 32
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        [{
            "task_id": task_id,
            "title": "Составить бюджет",
            "due_at": "2027-01-01T12:00:00+00:00",
            "schedule_locked": False,
        }],
        [{}],  # task update
        [{}],  # reminder projection
        [{}],  # schedule audit
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    result = capability.rebalance_overdue_tasks(
        user_id=7, privacy_version="2027-01", now=now
    )

    assert result == 1
    task_sql, task_params = connection.calls[-3]
    assert "task_revision=task_revision+1" in task_sql
    assert "schedule_locked=FALSE" in task_sql
    assert task_params == (
        "2027-01-03T12:00:00+00:00", task_id, 7,
        "2027-01-01T12:00:00+00:00",
    )
    reminder_sql, reminder_params = connection.calls[-2]
    assert "schedule_revision=schedule_revision+CASE" in reminder_sql
    assert reminder_params == (
        "2027-01-03T12:00:00+00:00",
        "2027-01-03T12:00:00+00:00",
        task_id, 7,
    )
    audit_sql, audit_params = connection.calls[-1]
    assert "'adaptive'" in audit_sql
    assert audit_params[1:3] == (task_id, 7)


def test_rebalance_overdue_tasks_does_not_move_future_or_locked_tasks():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        [{
            "task_id": "2" * 32,
            "title": "Контрольная точка 30 дней: итоги",
            "due_at": "2027-01-05T12:00:00+00:00",
            "schedule_locked": True,
        }],
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    assert capability.rebalance_overdue_tasks(
        user_id=7, privacy_version="2027-01", now=now
    ) == 0
    assert len(connection.calls) == 4


def test_rebalance_overdue_tasks_denies_without_paid_access():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([{"dispatch_blocked": True}])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    assert capability.rebalance_overdue_tasks(
        user_id=7, privacy_version="2027-01", now=now
    ) is None
    assert len(connection.calls) == 1


def test_progress_snapshot_returns_task_and_financial_metrics():
    from transaction_uow import PaidFollowupProgressSnapshot

    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"plan": "monthly", "expires_at": "2027-02-01T00:00:00+00:00"},
        {"plan": "monthly"},
        [
            {"due_at": "2027-01-01T00:00:00+00:00", "status": "done",
             "completed_at": "2027-01-01T00:00:00+00:00"},
            {"due_at": "2027-01-01T00:00:00+00:00", "status": "done",
             "completed_at": "2027-01-03T00:00:00+00:00"},
            {"due_at": "2027-01-01T00:00:00+00:00", "status": "open",
             "completed_at": None},
        ],
        [{"task_id": "a" * 32, "title": "Сдвиг срока", "change_count": 2}],
        [{"recorded_at": "2027-01-02T00:00:00+00:00",
          "income_kopecks": 15000000, "balance_kopecks": -250000,
          "debt_ratio": "0.35", "reserve_months": "1.5", "risk_level": "medium"}],
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    result = capability.get_progress_snapshot(
        user_id=7, privacy_version="2027-01", now=now
    )

    assert result == PaidFollowupProgressSnapshot(
        plan="monthly", done=2, total=3, completed_on_time=1,
        completed_late=1, open_overdue=1, average_late_days=2.0,
        repeated_tasks=(("a" * 32, "Сдвиг срока", 2),),
        financial_snapshots=((
            "2027-01-02T00:00:00+00:00", 15000000, -250000,
            0.35, 1.5, "medium",
        ),),
    )
    assert connection.calls[-2][1] == (7,)
    assert connection.calls[-1][1] == (7,)


def test_progress_snapshot_denies_without_paid_access():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([{"dispatch_blocked": True}])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    assert capability.get_progress_snapshot(
        user_id=7, privacy_version="2027-01", now=now
    ) is None
    assert len(connection.calls) == 1



def test_complete_task_and_rebalance_completes_task_disables_reminder_and_returns_counts():
    from transaction_uow import PaidFollowupTaskCompletionResult

    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    task_id = "e" * 32
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        {"title": "Составить бюджет"},
        [{}],  # task completion CAS
        [{}],  # disable reminder
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        [],  # no remaining overdue tasks to rebalance
        {"done": 2, "total": 5},
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    result = capability.complete_task_and_rebalance(
        user_id=7, task_id=task_id, privacy_version="2027-01", now=now
    )

    assert result == PaidFollowupTaskCompletionResult(
        task_title="Составить бюджет", done=2, total=5, adjusted_count=0
    )
    completion_sql, completion_params = connection.calls[4]
    assert "status='done'" in completion_sql
    assert "completed_at=%s" in completion_sql
    assert "task_revision=task_revision+1" in completion_sql
    assert completion_params == (now.isoformat(), 7, task_id)
    reminder_sql, reminder_params = connection.calls[5]
    assert "enabled=FALSE" in reminder_sql
    assert "WHEN enabled IS TRUE THEN 1" in reminder_sql
    assert reminder_params == (task_id, 7)
    assert "SELECT COUNT(*) AS total" in connection.calls[-1][0]


def test_complete_task_and_rebalance_returns_counts_when_task_is_not_open():
    from transaction_uow import PaidFollowupTaskCompletionResult

    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        None,
        {"done": 3, "total": 6},
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    result = capability.complete_task_and_rebalance(
        user_id=7, task_id="f" * 32, privacy_version="2027-01", now=now
    )

    assert result == PaidFollowupTaskCompletionResult(
        task_title=None, done=3, total=6, adjusted_count=0
    )
    assert len(connection.calls) == 5


def test_complete_task_and_rebalance_returns_empty_result_on_completion_cas_miss():
    from transaction_uow import PaidFollowupTaskCompletionResult

    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        {"title": "Проверить расходы"},
        [],
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    result = capability.complete_task_and_rebalance(
        user_id=7, task_id="a" * 32, privacy_version="2027-01", now=now
    )

    assert result == PaidFollowupTaskCompletionResult(
        task_title=None, done=0, total=0, adjusted_count=0
    )
    assert len(connection.calls) == 5


def test_complete_task_and_rebalance_denies_without_paid_access():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([{"dispatch_blocked": True}])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    assert capability.complete_task_and_rebalance(
        user_id=7, task_id="b" * 32, privacy_version="2027-01", now=now
    ) is None
    assert len(connection.calls) == 1


def test_complete_task_and_rebalance_includes_calendar_adjustments_in_result():
    from transaction_uow import PaidFollowupTaskCompletionResult

    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    completed_task_id = "c" * 32
    overdue_task_id = "d" * 32
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        {"title": "Закрыть старую задачу"},
        [{}],  # completion CAS
        [{}],  # reminder disable
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        [{
            "task_id": overdue_task_id,
            "title": "Следующая задача",
            "due_at": "2027-01-01T12:00:00+00:00",
            "schedule_locked": False,
        }],
        [{}],  # rebalance task CAS
        [{}],  # reminder projection
        [{}],  # schedule audit
        {"done": 1, "total": 2},
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    result = capability.complete_task_and_rebalance(
        user_id=7, task_id=completed_task_id, privacy_version="2027-01", now=now
    )

    assert result == PaidFollowupTaskCompletionResult(
        task_title="Закрыть старую задачу", done=1, total=2, adjusted_count=1
    )
    assert connection.calls[-4][1] == (
        "2027-01-03T12:00:00+00:00", overdue_task_id, 7,
        "2027-01-01T12:00:00+00:00",
    )


def test_reschedule_task_updates_task_audit_and_reminder_atomically():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    task_id = "9" * 32
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        {"due_at": "2027-01-03T12:00:00+00:00"},
        [{}],  # task CAS
        [{}],  # schedule audit
        [{}],  # reminder upsert
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    assert capability.reschedule_task(
        user_id=7, task_id=task_id, days_from_today=5,
        privacy_version="2027-01", now=now,
    ) is True

    task_sql, task_params = connection.calls[4]
    assert "schedule_locked=TRUE" in task_sql
    assert "task_revision=task_revision+1" in task_sql
    assert task_params == (
        "2027-01-07T12:00:00+00:00", 7, task_id,
        "2027-01-03T12:00:00+00:00", "2027-01-07T12:00:00+00:00",
    )
    audit_sql, audit_params = connection.calls[5]
    assert "'manual'" in audit_sql
    assert audit_params[1:5] == (
        task_id, 7, "2027-01-03T12:00:00+00:00", "2027-01-07T12:00:00+00:00"
    )
    reminder_sql, reminder_params = connection.calls[6]
    assert "ON CONFLICT(task_id) DO UPDATE" in reminder_sql
    assert "schedule_revision=task_reminders.schedule_revision+CASE" in reminder_sql
    assert reminder_params == (task_id, 7, "2027-01-07T12:00:00+00:00")


def test_reschedule_task_returns_false_when_task_is_not_open():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        None,
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    assert capability.reschedule_task(
        user_id=7, task_id="8" * 32, days_from_today=3,
        privacy_version="2027-01", now=now,
    ) is False
    assert len(connection.calls) == 4


def test_reschedule_task_denies_without_paid_access():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([{"dispatch_blocked": True}])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    assert capability.reschedule_task(
        user_id=7, task_id="7" * 32, days_from_today=3,
        privacy_version="2027-01", now=now,
    ) is None
    assert len(connection.calls) == 1


@pytest.mark.parametrize("days", [0, 31, True, 1.5])
def test_reschedule_task_rejects_invalid_days(days):
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    with pytest.raises(ValueError, match="between 1 and 30"):
        capability.reschedule_task(
            user_id=7, task_id="6" * 32, days_from_today=days,
            privacy_version="2027-01", now=now,
        )
    assert len(connection.calls) == 3


def test_carry_forward_archived_task_creates_locked_task_and_reminder():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    archived_task_id = "a" * 32
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        {"title": "Сократить расходы"},
        {"plan_id": "b" * 32},
        None,  # no active-plan duplicate
        [{}],  # insert carried task
        [{}],  # reminder insert
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    new_task_id = capability.carry_forward_archived_task(
        user_id=7, task_id=archived_task_id, days_from_today=4,
        privacy_version="2027-01", now=now,
    )

    assert isinstance(new_task_id, str) and len(new_task_id) == 32
    insert_sql, insert_params = connection.calls[6]
    assert "schedule_locked,plan_id,supersedes_task_id" in insert_sql
    assert "'open'" in insert_sql and "ON CONFLICT DO NOTHING" in insert_sql
    assert insert_params == (
        new_task_id, 7, "Сократить расходы", "2027-01-06T12:00:00+00:00",
        "2027-01-02T12:00:00+00:00", "b" * 32, archived_task_id,
    )
    reminder_sql, reminder_params = connection.calls[7]
    assert "INSERT INTO task_reminders" in reminder_sql
    assert reminder_params == (
        new_task_id, 7, "2027-01-06T12:00:00+00:00"
    )


def test_carry_forward_archived_task_rejects_duplicate_in_active_plan():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        {"title": "  Сократить расходы "},
        {"plan_id": "b" * 32},
        {"present": 1},
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    assert capability.carry_forward_archived_task(
        user_id=7, task_id="a" * 32, days_from_today=4,
        privacy_version="2027-01", now=now,
    ) is None
    assert len(connection.calls) == 6


def test_carry_forward_archived_task_requires_existing_active_plan():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        {"title": "Сократить расходы"},
        None,
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    assert capability.carry_forward_archived_task(
        user_id=7, task_id="a" * 32, days_from_today=4,
        privacy_version="2027-01", now=now,
    ) is None
    assert len(connection.calls) == 5


def test_carry_forward_archived_task_denies_without_paid_access():
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([{"dispatch_blocked": True}])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    assert capability.carry_forward_archived_task(
        user_id=7, task_id="a" * 32, days_from_today=4,
        privacy_version="2027-01", now=now,
    ) is None
    assert len(connection.calls) == 1


@pytest.mark.parametrize("days", [0, 31, True, 2.5])
def test_carry_forward_archived_task_rejects_invalid_days(days):
    now = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
    ])
    capability = PostgresUserDataPaidFollowupCapability(connection, _order())

    with pytest.raises(ValueError, match="between 1 and 30"):
        capability.carry_forward_archived_task(
            user_id=7, task_id="a" * 32, days_from_today=days,
            privacy_version="2027-01", now=now,
        )
    assert len(connection.calls) == 3
