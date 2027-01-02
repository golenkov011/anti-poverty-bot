from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import postgres_user_data_capabilities as pg_user_data
from postgres_authorization_fence import PostgresTransactionLockOrder
from user_data_preference_contracts import ReminderSettingsSnapshot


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


def _locked_order(user_id=7, blocked=False):
    order = PostgresTransactionLockOrder()
    order.fence_user_id = user_id
    order.fence_dispatch_blocked = blocked
    return order


def _capability(connection, order=None):
    return pg_user_data.PostgresUserDataReminderSettingsCapability(
        connection, order or _locked_order()
    )


def test_get_reminder_settings_requires_consent_and_maps_values(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {
            "interval_hours": 48,
            "timezone_name": "Europe/Moscow",
            "daily_time": "08:30",
            "enabled": 1,
        },
    ])

    result = _capability(connection).get_settings(
        user_id=7, privacy_version="2027-01"
    )

    assert result == ReminderSettingsSnapshot(
        interval_hours=48,
        timezone_name="Europe/Moscow",
        daily_time="08:30",
        enabled=True,
    )


def test_get_reminder_settings_returns_safe_defaults_when_missing(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        None,
    ])

    result = _capability(connection).get_settings(
        user_id=7, privacy_version="2027-01"
    )

    assert result == ReminderSettingsSnapshot(
        interval_hours=24, timezone_name="UTC", daily_time="09:00", enabled=False
    )


def test_disable_reminders_remains_available_after_privacy_revoke(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([{"dispatch_blocked": True}])
    result = _capability(connection, _locked_order(blocked=True)).update_settings(
        user_id=7,
        privacy_version="2027-01",
        now=datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc),
        enabled=False,
    )

    assert result == ReminderSettingsSnapshot(
        interval_hours=24, timezone_name="UTC", daily_time="09:00", enabled=False
    )
    assert connection.calls[0][0].startswith(
        "UPDATE user_reminders SET enabled=0"
    )


def test_enable_reminders_requires_paid_access_and_sets_next_occurrence(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        None,
        None,
        {"interval_hours": 24, "timezone_name": "UTC", "daily_time": "09:00", "enabled": 1},
    ])
    result = _capability(connection).update_settings(
        user_id=7,
        privacy_version="2027-01",
        now=datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc),
        enabled=True,
    )

    assert result.enabled is True
    assert connection.calls[4][0].startswith("INSERT INTO user_reminders")
    assert connection.calls[4][1][0] == 7


def test_reminder_settings_reject_multiple_changes_before_sql(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection()

    with pytest.raises(ValueError, match="exactly one"):
        _capability(connection).update_settings(
            user_id=7,
            privacy_version="2027-01",
            now=datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc),
            enabled=True,
            interval_hours=48,
        )

    assert connection.calls == []


@pytest.mark.parametrize("interval", [0, 12, 36, 200, True])
def test_reminder_settings_reject_invalid_interval(monkeypatch, interval):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
        None,
    ])

    with pytest.raises(ValueError, match="24, 48, 72 or 168"):
        _capability(connection).update_settings(
            user_id=7,
            privacy_version="2027-01",
            now=datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc),
            interval_hours=interval,
        )

    assert len(connection.calls) == 4
