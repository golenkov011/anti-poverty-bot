from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from postgres_authorization_fence import PostgresTransactionLockOrder
from postgres_payment_intent_capabilities import PostgresPaymentIntentReservationCapability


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
PAYLOAD = "premium:77:invoice-001"
CONSENT_VERSION = "recurring-v1"
CONSENT_HASH = "a" * 64


def _order(user_id=USER_ID):
    result = PostgresTransactionLockOrder()
    result.fence_user_id = user_id
    result.fence_dispatch_blocked = False
    result.payment_user_id = user_id
    return result


def _adapter(connection, monkeypatch):
    import postgres_payment_intent_capabilities as module
    monkeypatch.setattr(module, "TransactionStatus", _Status)
    return module.PostgresPaymentIntentReservationCapability(connection, _order())


def _reserve_args(**overrides):
    values = {
        "user_id": USER_ID,
        "plan": "premium",
        "amount": 500,
        "payload": PAYLOAD,
        "now": NOW,
        "recurring_consent_version": CONSENT_VERSION,
        "recurring_consent_text_hash": CONSENT_HASH,
        "recurring_consent_accepted_at": NOW - timedelta(minutes=1),
        "recurring_consent_action_id": "callback-77",
        "recurring_consent_period_days": 30,
    }
    values.update(overrides)
    return values


def _intent(**overrides):
    values = {
        "status": "pending",
        "created_at": (NOW - timedelta(minutes=2)).isoformat(),
        "checkout_claimed_at": None,
        "checkout_query_id": None,
        "plan": "premium",
        "recurring_consent_version": CONSENT_VERSION,
        "recurring_consent_text_hash": CONSENT_HASH,
        "recurring_consent_accepted_at": (NOW - timedelta(minutes=3)).isoformat(),
        "recurring_consent_action_id": "callback-77",
        "recurring_consent_period_days": 30,
    }
    values.update(overrides)
    return values


def test_reservation_requires_active_transaction_and_payment_lock(monkeypatch):
    connection = _Connection()
    adapter = _adapter(connection, monkeypatch)
    adapter._order.payment_user_id = None

    with pytest.raises(RuntimeError, match="payment lock"):
        adapter.reserve_payment_intent(**_reserve_args())

    assert connection.calls == []


def test_reservation_expires_old_intents_then_inserts_with_consent_evidence(monkeypatch):
    connection = _Connection([
        ((), 0), ((), 0), ((), 0), ((), 1),
    ])
    adapter = _adapter(connection, monkeypatch)

    assert adapter.reserve_payment_intent(**_reserve_args()) is True

    assert "status='expired'" in connection.calls[0][0]
    assert "created_at<=%s" in connection.calls[0][0]
    assert "checkout_claimed_at<=%s" in connection.calls[1][0]
    insert_sql, params = connection.calls[3]
    assert insert_sql.startswith("INSERT INTO payment_intents")
    assert params == (
        PAYLOAD, USER_ID, "premium", "XTR", 500, NOW.isoformat(),
        CONSENT_VERSION, CONSENT_HASH,
        (NOW - timedelta(minutes=1)).isoformat(), "callback-77", 30,
    )


def test_reservation_refuses_second_live_intent(monkeypatch):
    connection = _Connection([
        ((), 0), ((), 0), ([{"payload": "another-live-payload"}], 1),
    ])
    adapter = _adapter(connection, monkeypatch)

    assert adapter.reserve_payment_intent(**_reserve_args()) is False
    assert len(connection.calls) == 3


@pytest.mark.parametrize("override", [
    {"user_id": 0},
    {"user_id": True},
    {"amount": 0},
    {"plan": ""},
    {"payload": ""},
    {"recurring_consent_text_hash": "bad"},
    {"recurring_consent_accepted_at": NOW + timedelta(seconds=1)},
    {"recurring_consent_period_days": True},
])
def test_reservation_rejects_invalid_input_before_sql(monkeypatch, override):
    connection = _Connection()
    adapter = _adapter(connection, monkeypatch)

    with pytest.raises(ValueError):
        adapter.reserve_payment_intent(**_reserve_args(**override))

    assert connection.calls == []


def test_checkout_claim_is_idempotent_for_same_query_id(monkeypatch):
    intent = _intent(status="checkout", checkout_query_id="query-77")
    connection = _Connection([((), 0), ([intent], 1)])
    adapter = _adapter(connection, monkeypatch)

    assert adapter.claim_payment_intent_for_checkout(
        payload=PAYLOAD, user_id=USER_ID, currency="XTR", amount=500,
        query_id="query-77", allowed_plans=("premium",), now=NOW,
        expected_recurring_consent_version=CONSENT_VERSION,
        expected_recurring_consent_text_hash=CONSENT_HASH,
        expected_recurring_consent_period_days=30,
    ) is True
    assert len(connection.calls) == 2


def test_checkout_claim_rejects_changed_consent(monkeypatch):
    intent = _intent(recurring_consent_text_hash="b" * 64)
    connection = _Connection([((), 0), ([intent], 1)])
    adapter = _adapter(connection, monkeypatch)

    assert adapter.claim_payment_intent_for_checkout(
        payload=PAYLOAD, user_id=USER_ID, currency="XTR", amount=500,
        query_id="query-77", allowed_plans=("premium",), now=NOW,
        expected_recurring_consent_version=CONSENT_VERSION,
        expected_recurring_consent_text_hash=CONSENT_HASH,
        expected_recurring_consent_period_days=30,
    ) is False
    assert len(connection.calls) == 2


def test_checkout_claim_rejects_live_subscription(monkeypatch):
    intent = _intent()
    connection = _Connection([
        ((), 0), ([intent], 1), ((), 0), ([{"user_id": USER_ID}], 1),
    ])
    adapter = _adapter(connection, monkeypatch)

    assert adapter.claim_payment_intent_for_checkout(
        payload=PAYLOAD, user_id=USER_ID, currency="XTR", amount=500,
        query_id="query-77", allowed_plans=("premium",), now=NOW,
        expected_recurring_consent_version=CONSENT_VERSION,
        expected_recurring_consent_text_hash=CONSENT_HASH,
        expected_recurring_consent_period_days=30,
    ) is False
    assert len(connection.calls) == 4


def test_checkout_claim_updates_only_after_all_guards_pass(monkeypatch):
    intent = _intent()
    connection = _Connection([
        ((), 0), ([intent], 1), ((), 0), ((), 0), ((), 1),
    ])
    adapter = _adapter(connection, monkeypatch)

    assert adapter.claim_payment_intent_for_checkout(
        payload=PAYLOAD, user_id=USER_ID, currency="XTR", amount=500,
        query_id="query-77", allowed_plans=("premium",), now=NOW,
        expected_recurring_consent_version=CONSENT_VERSION,
        expected_recurring_consent_text_hash=CONSENT_HASH,
        expected_recurring_consent_period_days=30,
    ) is True
    assert "UPDATE payment_intents SET status='checkout'" in connection.calls[-1][0]
    assert connection.calls[-1][1] == (NOW.isoformat(), "query-77", PAYLOAD, USER_ID)


def test_failed_intent_update_is_scoped_to_pending_owned_row(monkeypatch):
    connection = _Connection([((), 1)])
    adapter = _adapter(connection, monkeypatch)

    assert adapter.mark_payment_intent_failed(payload=PAYLOAD, user_id=USER_ID) is True
    sql, params = connection.calls[0]
    assert "WHERE payload=%s AND user_id=%s AND status='pending'" in sql
    assert params == (PAYLOAD, USER_ID)


def test_failed_intent_requires_exact_payment_lock(monkeypatch):
    connection = _Connection()
    adapter = _adapter(connection, monkeypatch)
    adapter._order.payment_user_id = USER_ID + 1

    with pytest.raises(RuntimeError, match="payment lock"):
        adapter.mark_payment_intent_failed(payload=PAYLOAD, user_id=USER_ID)

    assert connection.calls == []



@pytest.mark.parametrize("created_at", [
    (NOW - timedelta(minutes=31)).isoformat(),
    (NOW + timedelta(minutes=1)).isoformat(),
])
def test_checkout_claim_rejects_stale_or_future_invoice(monkeypatch, created_at):
    intent = _intent(created_at=created_at)
    connection = _Connection([((), 0), ([intent], 1)])
    adapter = _adapter(connection, monkeypatch)

    assert adapter.claim_payment_intent_for_checkout(
        payload=PAYLOAD, user_id=USER_ID, currency="XTR", amount=500,
        query_id="query-77", allowed_plans=("premium",), now=NOW,
        expected_recurring_consent_version=CONSENT_VERSION,
        expected_recurring_consent_text_hash=CONSENT_HASH,
        expected_recurring_consent_period_days=30,
    ) is False
    assert len(connection.calls) == 2


def test_checkout_claim_refuses_another_live_intent(monkeypatch):
    connection = _Connection([
        ((), 0), ([_intent()], 1), ([{"payload": "other-live"}], 1),
    ])
    adapter = _adapter(connection, monkeypatch)

    assert adapter.claim_payment_intent_for_checkout(
        payload=PAYLOAD, user_id=USER_ID, currency="XTR", amount=500,
        query_id="query-77", allowed_plans=("premium",), now=NOW,
        expected_recurring_consent_version=CONSENT_VERSION,
        expected_recurring_consent_text_hash=CONSENT_HASH,
        expected_recurring_consent_period_days=30,
    ) is False
    assert len(connection.calls) == 3


def test_checkout_claim_rejects_invalid_expected_consent_before_sql(monkeypatch):
    connection = _Connection()
    adapter = _adapter(connection, monkeypatch)

    with pytest.raises(ValueError, match="expected recurring-consent"):
        adapter.claim_payment_intent_for_checkout(
            payload=PAYLOAD, user_id=USER_ID, currency="XTR", amount=500,
            query_id="query-77", allowed_plans=("premium",), now=NOW,
            expected_recurring_consent_version=CONSENT_VERSION,
            expected_recurring_consent_text_hash="invalid",
            expected_recurring_consent_period_days=30,
        )
    assert connection.calls == []


def test_failed_intent_returns_false_when_no_pending_row_was_updated(monkeypatch):
    connection = _Connection([((), 0)])
    adapter = _adapter(connection, monkeypatch)

    assert adapter.mark_payment_intent_failed(payload=PAYLOAD, user_id=USER_ID) is False


def test_capability_rejects_inactive_transaction_before_sql(monkeypatch):
    connection = _Connection()
    adapter = _adapter(connection, monkeypatch)
    connection.info.transaction_status = _Status.IDLE

    with pytest.raises(RuntimeError, match="active owning transaction"):
        adapter.mark_payment_intent_failed(payload=PAYLOAD, user_id=USER_ID)

    assert connection.calls == []
