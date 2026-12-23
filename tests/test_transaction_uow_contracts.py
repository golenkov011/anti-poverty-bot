import pytest

from transaction_uow import (
    PaymentExternalOperationCapability, PaymentComposedUnitOfWork,
    ReadinessComposedUnitOfWork, TransactionPurpose,
    validate_payment_transaction_purpose, validate_transaction_request,
)


def test_readiness_transaction_rejects_write_before_backend_access():
    validate_transaction_request(purpose=TransactionPurpose.READINESS, write=False)
    with pytest.raises(ValueError, match="strictly read-only"):
        validate_transaction_request(purpose=TransactionPurpose.READINESS, write=True)


@pytest.mark.parametrize("purpose", [
    TransactionPurpose.PREPARE, TransactionPurpose.CLAIM,
    TransactionPurpose.FINALIZE, TransactionPurpose.RECONCILE,
])
def test_payment_uow_accepts_only_explicit_write_purposes(purpose):
    validate_payment_transaction_purpose(purpose)
    validate_transaction_request(purpose=purpose, write=True)


def test_payment_uow_rejects_readiness_purpose():
    with pytest.raises(ValueError, match="does not accept READINESS"):
        validate_payment_transaction_purpose(TransactionPurpose.READINESS)


def test_readiness_capability_is_structurally_read_only():
    methods = {
        name for name in dir(PaymentExternalOperationCapability)
        if not name.startswith("_")
    }
    assert "insert_operation_if_absent" in methods
    assert "transition_operation" in methods
    assert "lock_product_context" not in methods
    assert "insert_operation" not in methods
    assert "append_audit_event" not in methods


def test_payment_external_operation_surface_has_no_product_or_general_queue_api():
    names = {
        name for name in dir(PaymentExternalOperationCapability)
        if not name.startswith("_")
    }
    assert "lock_payment_scope" in names
    assert "lock_product_context" not in names
    assert "list_due_operations" not in names
    assert "enqueue_notification" not in names
    assert "schema_ready" not in names


def test_transaction_purpose_type_is_mandatory():
    with pytest.raises(TypeError, match="TransactionPurpose"):
        validate_transaction_request(purpose="readiness", write=False)
    with pytest.raises(TypeError, match="bool"):
        validate_transaction_request(purpose=TransactionPurpose.READINESS, write=1)


def test_write_purposes_cannot_be_requested_as_read_only():
    for purpose in (
        TransactionPurpose.PREPARE, TransactionPurpose.CLAIM,
        TransactionPurpose.FINALIZE, TransactionPurpose.RECONCILE,
    ):
        with pytest.raises(ValueError, match="write-capable"):
            validate_transaction_request(purpose=purpose, write=False)
