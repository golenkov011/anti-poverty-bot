from types import SimpleNamespace
from uuid import uuid4

import pytest

import postgres_payment_capabilities as pg_payment
from postgres_authorization_fence import PostgresTransactionLockOrder
from user_authorization_fence import AuthorizationFenceConflict
from transaction_uow import PaymentExternalOperationCapability, PaymentTransactionCapability


class _Status:
    IDLE = 0
    INTRANS = 2


class _Cursor:
    def __init__(self, rows=(), rowcount=0):
        self.rows = list(rows)
        self.rowcount = rowcount

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def fetchall(self):
        rows, self.rows = self.rows, []
        return rows


class _Connection:
    def __init__(self, rows=()):
        self.info = SimpleNamespace(transaction_status=_Status.INTRANS)
        self.rows = list(rows)
        self.calls = []

    def execute(self, sql, params=()):
        self.calls.append((sql, params))
        rows = self.rows.pop(0) if self.rows else ()
        if rows is None:
            rows = ()
        if isinstance(rows, dict):
            rows = [rows]
        return _Cursor(rows, rowcount=len(rows))


def _locked_order(user_id=7):
    order = PostgresTransactionLockOrder()
    order.fence_user_id = user_id
    order.fence_dispatch_blocked = False
    return order


def test_payment_scope_requires_same_user_fence_before_sql(monkeypatch):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    connection = _Connection()
    order = PostgresTransactionLockOrder()
    capability = pg_payment.PostgresPaymentTransactionCapability(connection, order)

    with pytest.raises(RuntimeError, match="authorization fence"):
        capability.lock_payment_scope(7)

    assert connection.calls == []


def test_payment_scope_locks_same_users_fence_row(monkeypatch):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    connection = _Connection([{
        "user_id": 7,
        "authorization_version": 1,
        "dispatch_blocked": False,
        "reason": "authorized_restore",
        "updated_at": "2027-01-02T10:00:00Z",
    }])
    order = _locked_order()
    capability = pg_payment.PostgresPaymentTransactionCapability(connection, order)

    capability.lock_payment_scope(7)

    sql, params = connection.calls[0]
    assert "user_authorization_fences" in sql
    assert "WHERE user_id=%s FOR UPDATE" in sql
    assert params == (7,)
    assert order.payment_user_id == 7


@pytest.mark.parametrize("user_id", [0, -1, True, "7"])
def test_payment_scope_rejects_invalid_user_without_sql(monkeypatch, user_id):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    connection = _Connection()
    capability = pg_payment.PostgresPaymentTransactionCapability(
        connection, _locked_order()
    )

    with pytest.raises(ValueError, match="positive"):
        capability.lock_payment_scope(user_id)

    assert connection.calls == []


def test_payment_scope_rejects_different_user_in_same_transaction(monkeypatch):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    connection = _Connection()
    order = _locked_order()
    order.payment_user_id = 7
    capability = pg_payment.PostgresPaymentTransactionCapability(connection, order)

    with pytest.raises(RuntimeError, match="multiple users"):
        capability.lock_payment_scope(8)

    assert connection.calls == []


def test_external_operation_requires_payment_scope_before_read(monkeypatch):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    connection = _Connection()
    repository = pg_payment.PostgresPaymentExternalOperationCapability(
        connection, _locked_order()
    )

    with pytest.raises(RuntimeError, match="payment scope"):
        repository.get_operation(uuid4())

    assert connection.calls == []

def test_external_operation_read_uses_native_uuid_and_payment_scope(monkeypatch):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    connection = _Connection([()])
    order = _locked_order()
    order.payment_user_id = 7
    repository = pg_payment.PostgresPaymentExternalOperationCapability(
        connection, order
    )
    operation_id = uuid4()

    assert repository.get_operation(operation_id) is None

    sql, params = connection.calls[0]
    assert "FROM external_operations WHERE operation_id=%s" in sql
    assert params == (operation_id,)


def test_external_operation_read_rejects_missing_payment_lock_before_sql(monkeypatch):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    connection = _Connection()
    repository = pg_payment.PostgresPaymentExternalOperationCapability(
        connection, _locked_order()
    )

    with pytest.raises(RuntimeError, match="payment scope"):
        repository.get_operation(uuid4())

    assert connection.calls == []

def test_postgres_payment_capabilities_match_narrow_runtime_protocols(monkeypatch):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    connection = _Connection()
    order = _locked_order()
    payment = pg_payment.PostgresPaymentTransactionCapability(connection, order)
    external_operations = pg_payment.PostgresPaymentExternalOperationCapability(
        connection, order
    )

    assert isinstance(payment, PaymentTransactionCapability)
    assert isinstance(external_operations, PaymentExternalOperationCapability)
