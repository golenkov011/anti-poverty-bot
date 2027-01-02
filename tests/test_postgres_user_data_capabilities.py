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

def test_save_progress_requires_current_consent_and_uses_postgres_upsert(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
    ])
    capability = pg_user_data.PostgresUserDataDiagnosticProgressCapability(
        connection, _locked_order()
    )
    answers = '{"user_id":7,"current_step":"income"}'

    result = capability.save_progress_record(
        user_id=7,
        answers_json=answers,
        current_step="income",
        privacy_version="2027-01",
    )

    assert result is True
    sql, params = connection.calls[2]
    assert "ON CONFLICT(user_id) DO UPDATE" in sql
    assert params == (7, answers, "income")


def test_save_progress_denies_missing_consent_without_write(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([{"dispatch_blocked": False}, None])
    capability = pg_user_data.PostgresUserDataDiagnosticProgressCapability(
        connection, _locked_order()
    )

    result = capability.save_progress_record(
        user_id=7,
        answers_json='{"user_id":7,"current_step":"income"}',
        current_step="income",
        privacy_version="2027-01",
    )

    assert result is False
    assert len(connection.calls) == 2


@pytest.mark.parametrize(
    ("answers_json", "current_step"),
    [
        ("not-json", "income"),
        ('[]', "income"),
        ('{"user_id":8,"current_step":"income"}', "income"),
        ('{"user_id":7,"current_step":"debt"}', "income"),
    ],
)
def test_save_progress_rejects_invalid_or_foreign_payload_before_sql(
    monkeypatch, answers_json, current_step
):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection()
    capability = pg_user_data.PostgresUserDataDiagnosticProgressCapability(
        connection, _locked_order()
    )

    with pytest.raises(ValueError):
        capability.save_progress_record(
            user_id=7,
            answers_json=answers_json,
            current_step=current_step,
            privacy_version="2027-01",
        )

    assert connection.calls == []


def test_get_progress_record_requires_consent_and_maps_record(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"answers_json": '{"user_id":7}', "current_step": "income"},
    ])
    capability = pg_user_data.PostgresUserDataDiagnosticProgressCapability(
        connection, _locked_order()
    )

    result = capability.get_progress_record(user_id=7, privacy_version="2027-01")

    assert result.user_id == 7
    assert result.current_step == "income"
    assert result.answers_json == '{"user_id":7}'


def test_completed_profile_maps_native_postgres_boolean_columns(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {
            "user_id": 7,
            "income_kopecks": 5000000,
            "essential_expenses_kopecks": 2000000,
            "discretionary_expenses_kopecks": 500000,
            "debt_payment_kopecks": 1000000,
            "savings_kopecks": 1500000,
            "has_overdue": True,
            "tracks_expenses": False,
            "has_budget": True,
            "impulse_spending": False,
            "income_stability": "stable",
            "current_step": "complete",
        },
    ])
    capability = pg_user_data.PostgresUserDataDiagnosticProgressCapability(
        connection, _locked_order()
    )

    result = capability.get_completed_profile(user_id=7, privacy_version="2027-01")

    assert result.user_id == 7
    assert result.income_kopecks == 5000000
    assert result.has_overdue is True
    assert result.tracks_expenses is False
    assert result.has_budget is True
    assert result.current_step == "complete"


def test_delete_progress_remains_available_after_consent_revocation(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection()
    capability = pg_user_data.PostgresUserDataDiagnosticProgressCapability(
        connection, _locked_order(blocked=True)
    )

    assert capability.delete_progress_record(user_id=7) is True
    assert connection.calls == [
        ("DELETE FROM diagnostic_progress WHERE user_id=%s", (7,))
    ]

def test_financial_history_requires_consent_and_applies_bounded_limit(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        [{
            "recorded_at": "2027-01-02T09:00:00Z",
            "income_kopecks": 5000000,
            "balance_kopecks": 1500000,
            "debt_ratio": "0.2",
            "reserve_months": "1.5",
            "risk_level": "medium",
        }],
    ])
    capability = pg_user_data.PostgresUserDataFinancialHistoryCapability(
        connection, _locked_order()
    )

    result = capability.get_snapshots(
        user_id=7, privacy_version="2027-01", limit=6
    )

    assert len(result) == 1
    assert result[0].income_kopecks == 5000000
    assert result[0].risk_level == "medium"
    assert connection.calls[2][1] == (7, 6)


def test_financial_history_denies_blocked_fence_without_reading_snapshots(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([{"dispatch_blocked": True}])
    capability = pg_user_data.PostgresUserDataFinancialHistoryCapability(
        connection, _locked_order(blocked=True)
    )

    result = capability.get_snapshots(
        user_id=7, privacy_version="2027-01", limit=6
    )

    assert result is None
    assert len(connection.calls) == 1


@pytest.mark.parametrize("limit", [0, -1, 13, True, "6"])
def test_financial_history_rejects_invalid_limit_before_sql(monkeypatch, limit):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection()
    capability = pg_user_data.PostgresUserDataFinancialHistoryCapability(
        connection, _locked_order()
    )

    with pytest.raises(ValueError, match="between 1 and 12"):
        capability.get_snapshots(
            user_id=7, privacy_version="2027-01", limit=limit
        )

    assert connection.calls == []

def test_save_expense_breakdown_requires_current_paid_access(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"expires_at": "2027-02-01T00:00:00+00:00"},
    ])
    capability = pg_user_data.PostgresUserDataExpenseBreakdownCapability(
        connection, _locked_order()
    )
    now = datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc)

    result = capability.save_breakdown(
        user_id=7,
        items=(("Жильё", 150000), ("Еда", 80000)),
        privacy_version="2027-01",
        now=now,
    )

    assert result is True
    sql, params = connection.calls[3]
    assert "ON CONFLICT(user_id) DO UPDATE" in sql
    assert params[0] == 7
    assert '"category": "Жильё"' in params[1]
    assert params[2] == now.isoformat()


def test_save_expense_breakdown_denies_expired_or_missing_subscription(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        None,
    ])
    capability = pg_user_data.PostgresUserDataExpenseBreakdownCapability(
        connection, _locked_order()
    )

    result = capability.save_breakdown(
        user_id=7,
        items=(("Еда", 80000),),
        privacy_version="2027-01",
        now=datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc),
    )

    assert result is None
    assert len(connection.calls) == 3


def test_get_expense_breakdown_reads_only_under_current_consent(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {
            "data_json": '[{"category":"Еда","amount_kopecks":80000}]',
            "updated_at": "2027-01-02T10:00:00+00:00",
            "expires_at": "2027-02-01T10:00:00+00:00",
        },
    ])
    capability = pg_user_data.PostgresUserDataExpenseBreakdownCapability(
        connection, _locked_order()
    )

    result = capability.get_breakdown(
        user_id=7,
        privacy_version="2027-01",
        now=datetime(2027, 1, 2, 11, 0, tzinfo=timezone.utc),
    )

    assert result.items == (("Еда", 80000),)
    assert result.updated_at == datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc)


def test_get_expense_breakdown_deletes_expired_record(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {
            "data_json": '[{"category":"Еда","amount_kopecks":80000}]',
            "updated_at": "2026-12-01T10:00:00+00:00",
            "expires_at": "2027-01-01T10:00:00+00:00",
        },
        (),
    ])
    capability = pg_user_data.PostgresUserDataExpenseBreakdownCapability(
        connection, _locked_order()
    )

    result = capability.get_breakdown(
        user_id=7,
        privacy_version="2027-01",
        now=datetime(2027, 1, 2, 11, 0, tzinfo=timezone.utc),
    )

    assert result is None
    assert connection.calls[3][0].startswith(
        "DELETE FROM expense_breakdowns WHERE user_id=%s AND expires_at<=%s"
    )
    assert connection.calls[3][1][0] == 7


@pytest.mark.parametrize(
    "items",
    [
        (),
        (("Еда", 1), (" еда ", 2)),
        (("Еда", -1),),
        ((" " * 2, 1),),
        (("Категория" * 5, 1),),
    ],
)
def test_save_expense_breakdown_rejects_invalid_items_before_sql(monkeypatch, items):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection()
    capability = pg_user_data.PostgresUserDataExpenseBreakdownCapability(
        connection, _locked_order()
    )

    with pytest.raises(ValueError):
        capability.save_breakdown(
            user_id=7,
            items=items,
            privacy_version="2027-01",
            now=datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc),
        )

    assert connection.calls == []


def test_delete_expense_breakdown_remains_available_after_revoke(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([{"deleted": 1}])
    capability = pg_user_data.PostgresUserDataExpenseBreakdownCapability(
        connection, _locked_order(blocked=True)
    )

    assert capability.delete_breakdown(user_id=7) is True
    assert connection.calls[0] == (
        "DELETE FROM expense_breakdowns WHERE user_id=%s",
        (7,),
    )

