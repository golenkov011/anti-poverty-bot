import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import postgres_user_data_capabilities as pg_user_data
from postgres_authorization_fence import PostgresTransactionLockOrder
from storage import StorageError
from transaction_uow import DiagnosticFinalizationCommand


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


def _command():
    answers = {
        "user_id": 7,
        "current_step": "complete",
        "income_kopecks": 5000000,
        "essential_expenses_kopecks": 2000000,
        "discretionary_expenses_kopecks": 500000,
        "debt_payment_kopecks": 1000000,
        "savings_kopecks": 1500000,
        "has_overdue": False,
        "tracks_expenses": True,
        "has_budget": True,
        "impulse_spending": False,
        "income_stability": "stable",
    }
    return DiagnosticFinalizationCommand(
        user_id=7,
        privacy_version="2027-01",
        answers_json=json.dumps(answers),
        balance_kopecks=1500000,
        debt_ratio="0.2",
        reserve_months="1.5",
        risk_level="medium",
        task_titles=("Составить бюджет",),
        due_days=(3,),
        now=datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc),
        plan_id="a" * 32,
        snapshot_id="b" * 32,
        expected_subscription_plan=None,
    )


def _progress():
    payload = json.loads(_command().answers_json)
    payload["schema_version"] = 2
    payload["current_step"] = "stability"
    payload["last_message_id"] = 123
    return {
        "user_id": 7,
        "current_step": "stability",
        "answers_json": json.dumps(payload),
    }


def _capability(connection, order=None):
    order = order or PostgresTransactionLockOrder()
    order.fence_user_id = 7
    order.fence_dispatch_blocked = False
    return pg_user_data.PostgresUserDataDiagnosticFinalizationCapability(
        connection, order
    )


def test_diagnostic_finalization_requires_same_user_fence_before_sql(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection()
    order = PostgresTransactionLockOrder()
    capability = pg_user_data.PostgresUserDataDiagnosticFinalizationCapability(
        connection, order
    )

    with pytest.raises(RuntimeError, match="fence must be locked first"):
        capability.finalize_diagnostic(command=_command())

    assert connection.calls == []


def test_diagnostic_finalization_requires_current_consent(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([
        {"dispatch_blocked": False},
        None,
    ])

    with pytest.raises(StorageError, match="Current privacy consent"):
        _capability(connection).finalize_diagnostic(command=_command())

    assert len(connection.calls) == 2


def test_diagnostic_finalization_rejects_subscription_plan_change(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        {"plan": "premium", "expires_at": "2027-02-01T00:00:00Z"},
    ])

    with pytest.raises(StorageError, match="Subscription changed"):
        _capability(connection).finalize_diagnostic(command=_command())

    assert len(connection.calls) == 3


def test_diagnostic_finalization_atomically_writes_profile_snapshot_and_plan(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        None,
        _progress(),
        None,
        {"deleted": 1},
        None,
        None,
        {"plan_id": "previous-plan", "total": 2, "open_count": 1, "done_count": 1},
        None,
        None,
        None,
        None,
        None,
        None,
    ])

    result = _capability(connection).finalize_diagnostic(command=_command())

    assert result is True
    statements = [sql for sql, _ in connection.calls]
    assert any("INSERT INTO user_answers" in sql for sql in statements)
    assert any("INSERT INTO financial_snapshots" in sql for sql in statements)
    assert any("UPDATE action_tasks SET status=CASE" in sql for sql in statements)
    assert any("UPDATE task_reminders SET enabled=0" in sql for sql in statements)
    assert any("INSERT INTO action_plan_revisions" in sql for sql in statements)
    assert any("INSERT INTO plan_diagnostic_links" in sql for sql in statements)
    assert not any("?" in sql for sql in statements)


def test_diagnostic_finalization_rejects_mismatched_progress_without_writes(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    progress = _progress()
    payload = json.loads(progress["answers_json"])
    payload["income_kopecks"] += 1
    progress["answers_json"] = json.dumps(payload)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        None,
        progress,
    ])

    with pytest.raises(StorageError, match="do not match persisted progress"):
        _capability(connection).finalize_diagnostic(command=_command())

    assert len(connection.calls) == 4

def test_diagnostic_finalization_exact_retry_returns_false_without_new_plan(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection([
        {"dispatch_blocked": False},
        {"present": 1},
        None,
        None,
        {
            "income_kopecks": 5000000,
            "essential_expenses_kopecks": 2000000,
            "discretionary_expenses_kopecks": 500000,
            "debt_payment_kopecks": 1000000,
            "savings_kopecks": 1500000,
            "has_overdue": False,
            "tracks_expenses": True,
            "has_budget": True,
            "impulse_spending": False,
            "income_stability": "stable",
            "current_step": "complete",
        },
        {"snapshot_id": "b" * 32},
    ])

    result = _capability(connection).finalize_diagnostic(command=_command())

    assert result is False
    assert len(connection.calls) == 6
    assert not any(
        sql.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
        for sql, _ in connection.calls
    )

