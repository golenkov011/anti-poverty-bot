from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from postgres_authorization_fence import PostgresTransactionLockOrder
from postgres_payment_event_review_capabilities import PostgresPaymentEventReviewCapability
from transaction_uow import PaymentEventReviewStatus


class _Status:
    IDLE = 0
    INTRANS = 2


class _Cursor:
    def __init__(self, rows=(), rowcount=0):
        self.rows = list(rows)
        self.rowcount = rowcount

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None


class _Connection:
    def __init__(self, responses=()):
        self.info = SimpleNamespace(transaction_status=_Status.INTRANS)
        self.responses = list(responses)
        self.calls = []

    def execute(self, sql, params=()):
        self.calls.append((sql, params))
        response = self.responses.pop(0) if self.responses else ((), 0)
        if isinstance(response, tuple) and len(response) == 2 and isinstance(response[1], int):
            rows, rowcount = response
        else:
            rows, rowcount = response, len(response) if response else 0
        if rows is None:
            rows = ()
        if isinstance(rows, dict):
            rows = [rows]
        return _Cursor(rows, rowcount)


NOW = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
USER_ID = 77
CHARGE = "telegram-charge-77"


def _order(user_id=USER_ID, blocked=True):
    result = PostgresTransactionLockOrder()
    result.fence_user_id = user_id
    result.fence_dispatch_blocked = blocked
    result.payment_user_id = user_id
    return result


def _adapter(connection, monkeypatch, *, order=None):
    import postgres_payment_event_review_capabilities as module
    monkeypatch.setattr(module, "TransactionStatus", _Status)
    return module.PostgresPaymentEventReviewCapability(connection, order or _order())


def _event(**overrides):
    value = {
        "charge_id": CHARGE,
        "user_id": USER_ID,
        "payload": "premium:77:invoice-001",
        "currency": "XTR",
        "amount": 500,
        "is_recurring": True,
        "is_first_recurring": None,
        "expires_at": "2027-02-01T12:00:00+00:00",
        "status": "received",
    }
    value.update(overrides)
    return value


def _review(**overrides):
    value = {
        "user_id": USER_ID,
        "payload": "premium:77:invoice-001",
        "currency": "XTR",
        "amount": 500,
        "is_recurring": 1,
        "is_first_recurring": None,
        "expires_at": "2027-02-01T12:00:00+00:00",
        "status": "needs_review",
        "reason": "Existing review reason",
    }
    value.update(overrides)
    return value


def _run(adapter, **overrides):
    values = {
        "charge_id": CHARGE,
        "user_id": USER_ID,
        "reason": "Operator needs to verify this payment",
        "now": NOW,
    }
    values.update(overrides)
    return adapter.record_admin_payment_event_review(**values)


def test_review_only_transition_is_available_when_fence_is_blocked(monkeypatch):
    connection = _Connection([
        ([_event()], 1), ((), 0), ((), 0), ((), 1), ((), 1),
    ])
    adapter = _adapter(connection, monkeypatch, order=_order(blocked=True))

    assert _run(adapter) is PaymentEventReviewStatus.REVIEW_RECORDED
    insert_sql, insert_params = connection.calls[3]
    assert insert_sql.startswith("INSERT INTO confirmed_payment_reviews")
    assert insert_params[5] == 1
    assert insert_params[6] is None
    update_sql, update_params = connection.calls[4]
    assert "status='needs_review'" in update_sql
    assert update_params[-2:] == (CHARGE, USER_ID)


def test_review_returns_not_found_without_other_reads(monkeypatch):
    connection = _Connection([((), 0)])
    adapter = _adapter(connection, monkeypatch)

    assert _run(adapter) is PaymentEventReviewStatus.NOT_FOUND
    assert len(connection.calls) == 1


def test_review_rejects_foreign_event_owner(monkeypatch):
    connection = _Connection([([_event(user_id=88)], 1)])
    adapter = _adapter(connection, monkeypatch)

    assert _run(adapter) is PaymentEventReviewStatus.NOT_REVIEWABLE
    assert len(connection.calls) == 1


def test_review_refuses_already_refunded_charge(monkeypatch):
    connection = _Connection([
        ([_event()], 1), ([{"user_id": USER_ID, "status": "refunded"}], 1),
    ])
    adapter = _adapter(connection, monkeypatch)

    assert _run(adapter) is PaymentEventReviewStatus.ALREADY_REFUNDED
    assert len(connection.calls) == 2


def test_review_refuses_foreign_payment_owner(monkeypatch):
    connection = _Connection([
        ([_event()], 1), ([{"user_id": 88, "status": "paid"}], 1),
    ])
    adapter = _adapter(connection, monkeypatch)

    assert _run(adapter) is PaymentEventReviewStatus.NOT_REVIEWABLE
    assert len(connection.calls) == 2


def test_review_returns_already_processed_without_writes(monkeypatch):
    connection = _Connection([
        ([_event(status="processed")], 1), ((), 0), ((), 0),
    ])
    adapter = _adapter(connection, monkeypatch)

    assert _run(adapter) is PaymentEventReviewStatus.ALREADY_PROCESSED
    assert len(connection.calls) == 3


def test_review_returns_already_in_review_for_exact_existing_case(monkeypatch):
    connection = _Connection([
        ([_event(status="needs_review")], 1), ((), 0), ([_review()], 1),
    ])
    adapter = _adapter(connection, monkeypatch)

    assert _run(adapter) is PaymentEventReviewStatus.ALREADY_IN_REVIEW
    assert len(connection.calls) == 3


def test_review_rejects_existing_case_with_different_immutable_identity(monkeypatch):
    connection = _Connection([
        ([_event(status="needs_review")], 1), ((), 0),
        ([_review(amount=501)], 1),
    ])
    adapter = _adapter(connection, monkeypatch)

    assert _run(adapter) is PaymentEventReviewStatus.NOT_REVIEWABLE
    assert len(connection.calls) == 3


def test_review_reuses_exact_existing_case_when_event_still_received(monkeypatch):
    connection = _Connection([
        ([_event()], 1), ((), 0), ([_review()], 1), ((), 1),
    ])
    adapter = _adapter(connection, monkeypatch)

    assert _run(adapter) is PaymentEventReviewStatus.ALREADY_IN_REVIEW
    assert len(connection.calls) == 4
    assert "WHERE charge_id=%s AND user_id=%s AND status='received'" in connection.calls[3][0]


def test_review_rejects_non_received_event_state(monkeypatch):
    connection = _Connection([
        ([_event(status="failed")], 1), ((), 0), ((), 0),
    ])
    adapter = _adapter(connection, monkeypatch)

    assert _run(adapter) is PaymentEventReviewStatus.NOT_REVIEWABLE
    assert len(connection.calls) == 3


def test_review_cas_failure_raises_and_requires_transaction_rollback(monkeypatch):
    connection = _Connection([
        ([_event()], 1), ((), 0), ((), 0), ((), 1), ((), 0),
    ])
    adapter = _adapter(connection, monkeypatch)

    with pytest.raises(RuntimeError, match="compare-and-swap failed"):
        _run(adapter)


def test_review_requires_matching_fence_and_payment_lock(monkeypatch):
    connection = _Connection()
    adapter = _adapter(connection, monkeypatch, order=_order(user_id=USER_ID + 1))

    with pytest.raises(RuntimeError, match="same user"):
        _run(adapter)

    assert connection.calls == []


def test_review_requires_active_transaction(monkeypatch):
    connection = _Connection()
    connection.info.transaction_status = _Status.IDLE
    adapter = _adapter(connection, monkeypatch)

    with pytest.raises(RuntimeError, match="active owning transaction"):
        _run(adapter)

    assert connection.calls == []


def test_review_rejects_invalid_input_before_sql(monkeypatch):
    connection = _Connection()
    adapter = _adapter(connection, monkeypatch)

    with pytest.raises(ValueError, match="charge_id"):
        _run(adapter, charge_id="")

    assert connection.calls == []
