from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import postgres_user_data_capabilities as pg_user_data
from postgres_authorization_fence import PostgresTransactionLockOrder
from transaction_uow import UserPrivacyAcceptance


class _Status:
    IDLE = 0
    INTRANS = 2


class _Cursor:
    def __init__(self, rows=()):
        self.rows = list(rows)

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


def _locked_order(user_id=7, blocked=False):
    order = PostgresTransactionLockOrder()
    order.fence_user_id = user_id
    order.fence_dispatch_blocked = blocked
    return order


def _capability(connection, order=None):
    return pg_user_data.PostgresUserDataPrivacyConsentCapability(
        connection, order or _locked_order()
    )


def test_privacy_acceptance_requires_same_user_fence_before_sql(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection()
    capability = _capability(connection, PostgresTransactionLockOrder())

    with pytest.raises(RuntimeError, match="fence must be locked first"):
        capability.get_privacy_acceptance(user_id=7)

    assert connection.calls == []


@pytest.mark.parametrize("user_id", [0, -1, True, "7"])
def test_privacy_acceptance_rejects_invalid_user_without_sql(monkeypatch, user_id):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection()
    capability = _capability(connection)

    with pytest.raises(ValueError, match="positive"):
        capability.get_privacy_acceptance(user_id=user_id)

    assert connection.calls == []


def test_privacy_acceptance_maps_timezone_aware_text(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([{
        "user_id": 7,
        "accepted_at": "2027-01-02T10:15:00Z",
        "version": "2027-01",
    }])
    capability = _capability(connection)

    result = capability.get_privacy_acceptance(user_id=7)

    assert result == UserPrivacyAcceptance(
        user_id=7,
        accepted_at=datetime(2027, 1, 2, 10, 15, tzinfo=timezone.utc),
        version="2027-01",
    )
    sql, params = connection.calls[0]
    assert "WHERE user_id=%s" in sql
    assert params == (7,)


def test_privacy_acceptance_returns_none_when_absent(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection()
    result = _capability(connection).get_privacy_acceptance(user_id=7)
    assert result is None


def test_sensitive_delivery_requires_open_fence_and_exact_version(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
    ])
    result = _capability(connection).authorize_sensitive_data_delivery(
        user_id=7, privacy_version="2027-01"
    )

    assert result is True
    assert connection.calls[0][1] == (7,)
    assert connection.calls[1][1] == (7, "2027-01")


def test_sensitive_delivery_denies_blocked_or_missing_fence(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([{"dispatch_blocked": True}, {"present": 1}])
    result = _capability(connection).authorize_sensitive_data_delivery(
        user_id=7, privacy_version="2027-01"
    )
    assert result is False


def test_sensitive_delivery_denies_missing_exact_consent(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([{"dispatch_blocked": False}, None])
    result = _capability(connection).authorize_sensitive_data_delivery(
        user_id=7, privacy_version="2027-01"
    )
    assert result is False


def test_active_tasks_are_user_scoped_and_require_current_consent(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        [
            {
                "task_id": "t-1",
                "title": "Составить бюджет",
                "due_at": "2027-01-03T10:00:00Z",
                "status": "open",
                "completed_at": None,
                "created_at": "2027-01-02T09:00:00Z",
            }
        ],
    ])
    result = _capability(connection).get_active_tasks(
        user_id=7, privacy_version="2027-01"
    )

    assert len(result) == 1
    assert result[0].task_id == "t-1"
    assert result[0].completed_at is None
    assert connection.calls[2][1] == (7,)


def test_active_tasks_denies_blocked_fence_without_reading_tasks(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([{"dispatch_blocked": True}])
    result = _capability(connection).get_active_tasks(
        user_id=7, privacy_version="2027-01"
    )
    assert result is None
    assert len(connection.calls) == 1


def test_capability_requires_active_transaction(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection()
    connection.info.transaction_status = _Status.IDLE

    with pytest.raises(RuntimeError, match="active owning transaction"):
        _capability(connection).get_privacy_acceptance(user_id=7)

    assert connection.calls == []
