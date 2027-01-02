from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from postgres_authorization_fence import PostgresTransactionLockOrder
from transaction_uow import UserTaskSnapshot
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
