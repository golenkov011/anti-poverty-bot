import pytest
from typing import get_type_hints

from transaction_uow import (
    PaymentExternalOperationCapability, PaymentComposedUnitOfWork,
    PaymentTransactionCapability, ReadinessComposedUnitOfWork,
    ReadinessQueryCapability, SubscriptionUpdateRecoveryScanCapability,
    TransactionPurpose,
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
        name for name in dir(ReadinessQueryCapability)
        if not name.startswith("_")
    }
    assert methods == {"get_external_operation_readiness"}



def test_subscription_update_scan_purpose_is_strictly_read_only():
    purpose = TransactionPurpose.SUBSCRIPTION_UPDATE_SCAN
    validate_transaction_request(purpose=purpose, write=False)
    with pytest.raises(ValueError, match="strictly read-only"):
        validate_transaction_request(purpose=purpose, write=True)


def test_subscription_update_scan_capability_has_only_the_bounded_list_method():
    names = {
        name for name in dir(SubscriptionUpdateRecoveryScanCapability)
        if not name.startswith("_")
    }
    assert names == {
        "list_oldest_received_per_user",
        "list_pending_canceled_reconciliations",
    }



def test_payment_lock_authority_exists_only_on_payment_capability():
    payment_methods = {
        name for name in dir(PaymentTransactionCapability)
        if not name.startswith("_")
    }
    operation_methods = {
        name for name in dir(PaymentExternalOperationCapability)
        if not name.startswith("_")
    }
    assert payment_methods == {"lock_payment_scope"}
    assert "lock_payment_scope" not in operation_methods


def test_payment_external_operation_surface_has_no_product_or_general_queue_api():
    names = {
        name for name in dir(PaymentExternalOperationCapability)
        if not name.startswith("_")
    }
    assert "lock_product_context" not in names
    assert "list_due_operations" not in names
    assert "enqueue_notification" not in names
    assert "schema_ready" not in names


def test_refund_has_a_separate_purpose_and_cannot_use_generic_payment_uow():
    purpose = TransactionPurpose.REFUND
    validate_transaction_request(purpose=purpose, write=True)
    with pytest.raises(ValueError, match="write-capable"):
        validate_transaction_request(purpose=purpose, write=False)
    with pytest.raises(ValueError, match="does not accept READINESS"):
        validate_payment_transaction_purpose(purpose)


def test_refund_capability_is_narrow_and_does_not_expose_raw_connection():
    from transaction_uow import PaymentRefundCapability

    methods = {
        name for name in dir(PaymentRefundCapability)
        if not name.startswith("_")
    }
    assert methods == {
        "record_orphan_star_payment_for_refund",
        "get_payment_for_refund",
        "list_refund_chain_candidates",
        "mark_refund_pending",
        "finalize_refund",
        "reconcile_refunded_payment",
    }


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



def test_payment_recovery_has_a_separate_write_only_purpose():
    from transaction_uow import TransactionPurpose, validate_transaction_request

    purpose = TransactionPurpose.PAYMENT_RECOVERY
    validate_transaction_request(purpose=purpose, write=True)
    with pytest.raises(ValueError, match="write-capable"):
        validate_transaction_request(purpose=purpose, write=False)
    with pytest.raises(ValueError, match="does not accept"):
        validate_payment_transaction_purpose(purpose)


def test_payment_recovery_uow_is_narrow_and_fenced():
    from transaction_uow import (
        PaymentRecoveryCapability,
        PaymentRecoveryComposedUnitOfWork,
    )

    assert {
        name for name in dir(PaymentRecoveryCapability) if not name.startswith("_")
    } == {
        "get_user_id",
        "prepare_first_payment",
        "prepare_renewal_payment",
        "claim_confirmation",
        "release_confirmation",
        "recover_first_payment",
        "recover_renewal_payment",
    }
    assert {
        name for name in dir(PaymentRecoveryComposedUnitOfWork)
        if not name.startswith("_")
    } == {"purpose", "authorization_fence", "payment", "recovery"}


def test_reminder_dispatch_is_a_dedicated_write_only_non_payment_purpose():
    from transaction_uow import (
        TransactionPurpose,
        validate_payment_transaction_purpose,
        validate_transaction_request,
    )

    purpose = TransactionPurpose.REMINDER_DISPATCH
    validate_transaction_request(purpose=purpose, write=True)
    with pytest.raises(ValueError, match="write-capable"):
        validate_transaction_request(purpose=purpose, write=False)
    with pytest.raises(ValueError, match="does not accept"):
        validate_payment_transaction_purpose(purpose)


def test_reminder_dispatch_uow_exposes_only_fence_occurrence_operation_and_source_capabilities():
    from transaction_uow import (
        ReminderDispatchComposedUnitOfWork,
        ReminderOccurrenceCapability,
        ReminderExternalOperationCapability,
        ReminderDispatchSourceCapability,
    )

    assert {
        name for name in dir(ReminderDispatchComposedUnitOfWork)
        if not name.startswith("_")
    } == {"purpose", "authorization_fence", "occurrences", "external_operations", "source"}

    assert {
        name for name in dir(ReminderOccurrenceCapability)
        if not name.startswith("_")
    } == {
        "assert_reminder_fence_locked",
        "list_due_occurrences",
        "get_occurrence",
        "lock_occurrence",
        "insert_occurrence_if_absent",
        "link_external_operation",
        "transition_occurrence_state",
        "purge_after_blocked_dispatch",
    }

    assert {
        name for name in dir(ReminderDispatchSourceCapability)
        if not name.startswith("_")
    } == {
        "get_due_snapshot",
        "get_dispatch_snapshot",
        "advance_after_success",
    }

    assert {
        name for name in dir(ReminderExternalOperationCapability)
        if not name.startswith("_")
    } == {
        "assert_reminder_fence_locked",
        "assert_ready_to_commit",
        "get_operation",
        "insert_operation",
        "claim_operation",
        "transition_operation",
        "release_expired_claimed_operation",
        "release_claimed_operation_if_not_started",
        "expire_running_operation",
        "mark_operation_needs_review",
        "reconcile_unknown",
    }
