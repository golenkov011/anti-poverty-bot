from types import SimpleNamespace
from datetime import datetime, timezone
from uuid import uuid4

import pytest

import postgres_payment_capabilities as pg_payment
from postgres_authorization_fence import PostgresTransactionLockOrder
from user_authorization_fence import AuthorizationFenceConflict
from external_operation import (
    ExternalOperationDomain, ExternalOperationEnvelope, ExternalOperationIdentity,
    ExternalOperationStatus, new_external_operation,
)
from external_operation_repository import ExternalOperationAuditEvent
from generation_models import GenerationOperationFingerprint
from transaction_uow import (
    PaymentEventCapability, PaymentExternalOperationCapability, PaymentTransactionCapability,
)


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


def test_payment_scope_locks_dedicated_payment_user_row(monkeypatch):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    connection = _Connection([None, {"user_id": 7}])
    order = _locked_order()
    capability = pg_payment.PostgresPaymentTransactionCapability(connection, order)

    capability.lock_payment_scope(7)

    insert_sql, insert_params = connection.calls[0]
    sql, params = connection.calls[1]
    assert "INSERT INTO payment_user_locks" in insert_sql
    assert "ON CONFLICT (user_id) DO NOTHING" in insert_sql
    assert insert_params == (7,)
    assert "payment_user_locks" in sql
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
    connection = _Connection([])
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


def test_external_operation_read_rejects_mismatched_fence_and_payment_users(monkeypatch):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    connection = _Connection()
    order = _locked_order()
    order.payment_user_id = 8
    repository = pg_payment.PostgresPaymentExternalOperationCapability(
        connection, order
    )

    with pytest.raises(RuntimeError, match="do not match"):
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


def _prepared_operation():
    now = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
    digest = "a" * 64
    identity = ExternalOperationIdentity(
        domain=ExternalOperationDomain.PAYMENT,
        user_id=7,
        provider="telegram",
        operation_type="telegram_stars_invoice",
        external_reference_hash=digest,
        reference_algorithm_version="hmac-sha256-v1",
        reference_key_version="key-v1",
    )
    envelope = ExternalOperationEnvelope(
        operation_id=uuid4(),
        domain=ExternalOperationDomain.PAYMENT,
        operation_type="telegram_stars_invoice",
        provider="telegram",
        fingerprint=GenerationOperationFingerprint("b" * 64),
        created_at=now,
        user_id=7,
        external_reference_hash=digest,
        reference_algorithm_version="hmac-sha256-v1",
        reference_key_version="key-v1",
    )
    record = new_external_operation(envelope)
    audit = ExternalOperationAuditEvent(
        event_id=uuid4(),
        operation_id=envelope.operation_id,
        domain=ExternalOperationDomain.PAYMENT,
        action_code="operation_prepared",
        prior_status=None,
        resulting_status=ExternalOperationStatus.PREPARED,
        actor_ref_hash=None,
        evidence_ref_hash=None,
        created_at=now,
    )
    return record, identity, audit


def test_prepare_inserts_operation_alias_and_audit_in_same_uow(monkeypatch):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    record, identity, audit = _prepared_operation()
    connection = _Connection([
        None,  # no existing alias
        None,  # operation ID is unused
        None,  # operation insert
        None,  # alias insert
        {"operation_id": record.envelope.operation_id},  # alias insert verification
        None,  # audit event ID is unused
    ])
    order = _locked_order()
    order.payment_user_id = 7
    repository = pg_payment.PostgresPaymentExternalOperationCapability(
        connection, order
    )

    result = repository.insert_operation_if_absent(
        record, aliases=(identity,), audit_event=audit
    )

    assert result.record is record
    assert result.created is True
    statements = [sql for sql, _ in connection.calls]
    assert any(sql.startswith("INSERT INTO external_operations") for sql in statements)
    assert any("ON CONFLICT DO NOTHING" in sql for sql in statements)
    assert any("INSERT INTO external_operation_audit_events" in sql for sql in statements)


def test_prepare_rejects_alias_set_for_another_user_before_sql(monkeypatch):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    record, identity, audit = _prepared_operation()
    connection = _Connection()
    order = _locked_order()
    order.payment_user_id = 7
    repository = pg_payment.PostgresPaymentExternalOperationCapability(
        connection, order
    )
    foreign_identity = ExternalOperationIdentity(
        domain=identity.domain,
        user_id=8,
        provider=identity.provider,
        operation_type=identity.operation_type,
        external_reference_hash=identity.external_reference_hash,
        reference_algorithm_version=identity.reference_algorithm_version,
        reference_key_version=identity.reference_key_version,
    )

    with pytest.raises(ValueError, match="does not match"):
        repository.insert_operation_if_absent(
            record, aliases=(foreign_identity,), audit_event=audit
        )

    assert connection.calls == []


def test_payment_scope_fails_closed_when_lock_row_is_not_returned(monkeypatch):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    connection = _Connection([None, None])
    order = _locked_order()
    capability = pg_payment.PostgresPaymentTransactionCapability(connection, order)

    with pytest.raises(AuthorizationFenceConflict, match="payment scope lock row"):
        capability.lock_payment_scope(7)

    assert len(connection.calls) == 2
    assert order.payment_user_id is None



def _payment_event_values():
    received_at = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
    expires_at = datetime(2027, 2, 2, 12, 0, tzinfo=timezone.utc)
    return {
        "charge_id": "charge-123",
        "user_id": 7,
        "payload": "premium-monthly",
        "currency": "XTR",
        "amount": 500,
        "is_recurring": False,
        "is_first_recurring": None,
        "expires_at": expires_at,
        "received_at": received_at,
    }


def test_postgres_payment_event_adapter_satisfies_narrow_protocol(monkeypatch):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    adapter = pg_payment.PostgresPaymentEventCapability(_Connection())

    assert isinstance(adapter, PaymentEventCapability)


def test_postgres_payment_event_receipt_inserts_once_with_boolean_values(monkeypatch):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    connection = _Connection([[{}]])
    adapter = pg_payment.PostgresPaymentEventCapability(connection)

    assert adapter.record_event(**_payment_event_values()) is True

    sql, params = connection.calls[0]
    assert sql.startswith("INSERT INTO telegram_payment_events")
    assert "ON CONFLICT (charge_id) DO NOTHING" in sql
    assert params[0] == "charge-123"
    assert params[5] is False
    assert params[6] is None
    assert params[7].endswith("+00:00")


def test_postgres_payment_event_duplicate_compares_all_immutable_fields(monkeypatch):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    values = _payment_event_values()
    connection = _Connection([
        [],
        [{
            "user_id": values["user_id"],
            "payload": values["payload"],
            "currency": values["currency"],
            "amount": values["amount"],
            "is_recurring": values["is_recurring"],
            "is_first_recurring": values["is_first_recurring"],
            "expires_at": pg_payment.PostgresPaymentEventCapability._payment_timestamp(values["expires_at"]),
        }],
    ])
    adapter = pg_payment.PostgresPaymentEventCapability(connection)

    assert adapter.record_event(**values) is False
    assert len(connection.calls) == 2
    assert connection.calls[1][1] == ("charge-123",)


def test_postgres_payment_event_duplicate_with_changed_identity_fails_closed(monkeypatch):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    values = _payment_event_values()
    existing = {
        "user_id": 8,
        "payload": values["payload"],
        "currency": values["currency"],
        "amount": values["amount"],
        "is_recurring": values["is_recurring"],
        "is_first_recurring": values["is_first_recurring"],
        "expires_at": pg_payment.PostgresPaymentEventCapability._payment_timestamp(values["expires_at"]),
    }
    adapter = pg_payment.PostgresPaymentEventCapability(_Connection([[], [existing]]))

    with pytest.raises(ValueError, match="conflicts"):
        adapter.record_event(**values)


def test_postgres_payment_event_status_read_is_transaction_bound(monkeypatch):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    connection = _Connection([[{"status": "processed"}]])
    adapter = pg_payment.PostgresPaymentEventCapability(connection)

    assert adapter.get_event_status("charge-123") == "processed"
    assert connection.calls[0][1] == ("charge-123",)


def test_postgres_payment_event_rejects_non_positive_user_before_sql(monkeypatch):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    connection = _Connection()
    adapter = pg_payment.PostgresPaymentEventCapability(connection)
    values = _payment_event_values()
    values["user_id"] = 0

    with pytest.raises(ValueError, match="positive"):
        adapter.record_event(**values)

    assert connection.calls == []


def test_postgres_payment_event_requires_active_transaction(monkeypatch):
    monkeypatch.setattr(pg_payment, "TransactionStatus", _Status)
    connection = _Connection()
    connection.info.transaction_status = _Status.IDLE
    adapter = pg_payment.PostgresPaymentEventCapability(connection)

    with pytest.raises(RuntimeError, match="active owning transaction"):
        adapter.get_event_status("charge-123")

    assert connection.calls == []
