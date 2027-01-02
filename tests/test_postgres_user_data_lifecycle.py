from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import postgres_user_data_capabilities as pg_user_data
from postgres_authorization_fence import PostgresTransactionLockOrder
from transaction_uow import (
    AccountCloseCancellationOutcome,
    AccountCloseCancellationReceipt,
)
from user_authorization_fence import (
    AuthorizationFenceConflict,
    AuthorizationFenceReason,
    AuthorizationFenceTransition,
    UserAuthorizationFenceRecord,
    apply_authorization_fence_transition,
)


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


class _Fence:
    def __init__(self, order, record):
        self.order = order
        self.record = record
        self.transitions = []

    def lock_authorization_fence(self, user_id):
        if self.record.user_id != user_id:
            raise AuthorizationFenceConflict("wrong fence owner")
        self.order.fence_user_id = user_id
        self.order.fence_dispatch_blocked = self.record.dispatch_blocked
        return self.record

    def transition_authorization_fence(self, transition):
        self.record = apply_authorization_fence_transition(self.record, transition)
        self.order.fence_dispatch_blocked = self.record.dispatch_blocked
        self.transitions.append(transition)
        return self.record


def _lifecycle(connection, *, record=None):
    now = datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc)
    order = PostgresTransactionLockOrder()
    record = record or UserAuthorizationFenceRecord(
        user_id=7,
        authorization_version=0,
        dispatch_blocked=True,
        reason=None,
        updated_at=now,
    )
    fence = _Fence(order, record)
    capability = pg_user_data.PostgresUserDataLifecycleCapability(
        connection, order, fence
    )
    return capability, order, fence


def test_accept_privacy_consent_creates_only_blocked_fence_then_restores(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    connection = _Connection()
    capability, order, fence = _lifecycle(connection)
    now = datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc)

    capability.accept_privacy_consent_for_user(
        user_id=7, version="2027-01", now=now
    )

    assert order.fence_user_id == 7
    assert len(fence.transitions) == 1
    assert fence.transitions[0].reason is AuthorizationFenceReason.AUTHORIZED_RESTORE
    assert fence.record.dispatch_blocked is False
    assert "VALUES (%s,0,TRUE,NULL,%s)" in connection.calls[0][0]
    assert "INSERT INTO privacy_acceptances" in connection.calls[1][0]


def test_accept_privacy_consent_rejects_irreversible_account_close(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    now = datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc)
    record = UserAuthorizationFenceRecord(
        user_id=7,
        authorization_version=2,
        dispatch_blocked=True,
        reason=AuthorizationFenceReason.ACCOUNT_CLOSE,
        updated_at=now,
    )
    connection = _Connection()
    capability, _, fence = _lifecycle(connection, record=record)

    with pytest.raises(RuntimeError, match="irreversible"):
        capability.accept_privacy_consent_for_user(
            user_id=7, version="2027-01", now=now
        )

    assert fence.transitions == []
    assert len(connection.calls) == 1


def test_begin_account_close_blocks_and_withdraws_privacy_without_deleting_data(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    now = datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc)
    record = UserAuthorizationFenceRecord(
        user_id=7,
        authorization_version=1,
        dispatch_blocked=False,
        reason=AuthorizationFenceReason.AUTHORIZED_RESTORE,
        updated_at=now,
    )
    connection = _Connection()
    capability, order, fence = _lifecycle(connection, record=record)

    updated = capability.begin_account_close_for_user(user_id=7, now=now)

    assert updated.reason is AuthorizationFenceReason.ACCOUNT_CLOSE
    assert updated.dispatch_blocked is True
    assert order.fence_user_id == 7
    assert len(fence.transitions) == 1
    assert len(connection.calls) == 2
    assert connection.calls[1] == (
        "DELETE FROM privacy_acceptances WHERE user_id=%s", (7,)
    )


def test_revoke_privacy_blocks_fence_and_deletes_only_product_rows(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    now = datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc)
    record = UserAuthorizationFenceRecord(
        user_id=7,
        authorization_version=1,
        dispatch_blocked=False,
        reason=AuthorizationFenceReason.AUTHORIZED_RESTORE,
        updated_at=now,
    )
    connection = _Connection()
    capability, _, fence = _lifecycle(connection, record=record)

    capability.revoke_privacy_consent_for_user(user_id=7, now=now)

    assert fence.record.reason is AuthorizationFenceReason.PRIVACY_REVOKE
    assert fence.record.dispatch_blocked is True
    statements = [sql for sql, _ in connection.calls]
    assert any("DELETE FROM reminder_deliveries" in sql for sql in statements)
    assert any("DELETE FROM ai_request_reconciliation_confirmations" in sql for sql in statements)
    assert not any("DELETE FROM payments" in sql for sql in statements)
    assert not any("DELETE FROM subscriptions" in sql for sql in statements)
    assert not any("DELETE FROM external_operations" in sql for sql in statements)


def test_close_account_requires_exact_disabled_provider_chain(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    now = datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc)
    record = UserAuthorizationFenceRecord(
        user_id=7,
        authorization_version=2,
        dispatch_blocked=True,
        reason=AuthorizationFenceReason.ACCOUNT_CLOSE,
        updated_at=now,
    )
    connection = _Connection([
        {"telegram_charge_id": "charge-7", "auto_renew": 0},
        {"auto_renew": "disabled", "state": "active"},
    ])
    capability, _, fence = _lifecycle(connection, record=record)
    fence.lock_authorization_fence(7)
    receipt = AccountCloseCancellationReceipt(
        user_id=7,
        outcome=AccountCloseCancellationOutcome.SUCCEEDED,
        verified_at=now,
        initial_charge_id="charge-7",
    )
    transition = AuthorizationFenceTransition(
        user_id=7,
        expected_version=2,
        reason=AuthorizationFenceReason.ACCOUNT_CLOSE,
        dispatch_blocked=True,
        updated_at=now,
    )

    capability.close_account(
        transition=transition, cancellation=receipt, now=now
    )

    assert len(fence.transitions) == 1
    assert fence.record.reason is AuthorizationFenceReason.ACCOUNT_CLOSE
    assert any(
        sql.startswith("UPDATE subscriptions SET status='cancelled'")
        for sql, _ in connection.calls
    )


def test_close_account_rejects_mismatched_cancellation_receipt(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    now = datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc)
    record = UserAuthorizationFenceRecord(
        user_id=7,
        authorization_version=2,
        dispatch_blocked=True,
        reason=AuthorizationFenceReason.ACCOUNT_CLOSE,
        updated_at=now,
    )
    connection = _Connection()
    capability, _, fence = _lifecycle(connection, record=record)
    fence.lock_authorization_fence(7)
    receipt = AccountCloseCancellationReceipt(
        user_id=8,
        outcome=AccountCloseCancellationOutcome.NO_ACTIVE_SUBSCRIPTION,
        verified_at=now,
    )
    transition = AuthorizationFenceTransition(
        user_id=7,
        expected_version=2,
        reason=AuthorizationFenceReason.ACCOUNT_CLOSE,
        dispatch_blocked=True,
        updated_at=now,
    )

    with pytest.raises(ValueError, match="does not match"):
        capability.close_account(
            transition=transition, cancellation=receipt, now=now
        )

    assert fence.transitions == []
    assert connection.calls == []


def test_close_account_no_subscription_requires_no_unknown_provider_chain(monkeypatch):
    monkeypatch.setattr(pg_user_data, "TransactionStatus", _Status)
    now = datetime(2027, 1, 2, 10, 0, tzinfo=timezone.utc)
    record = UserAuthorizationFenceRecord(
        user_id=7,
        authorization_version=2,
        dispatch_blocked=True,
        reason=AuthorizationFenceReason.ACCOUNT_CLOSE,
        updated_at=now,
    )
    connection = _Connection([
        None,
        {"initial_charge_id": "chain-unknown"},
    ])
    capability, _, fence = _lifecycle(connection, record=record)
    fence.lock_authorization_fence(7)
    receipt = AccountCloseCancellationReceipt(
        user_id=7,
        outcome=AccountCloseCancellationOutcome.NO_ACTIVE_SUBSCRIPTION,
        verified_at=now,
    )
    transition = AuthorizationFenceTransition(
        user_id=7,
        expected_version=2,
        reason=AuthorizationFenceReason.ACCOUNT_CLOSE,
        dispatch_blocked=True,
        updated_at=now,
    )

    with pytest.raises(ValueError, match="requires exact cancellation evidence"):
        capability.close_account(
            transition=transition, cancellation=receipt, now=now
        )

    assert fence.transitions == []
    assert len(connection.calls) == 2
