from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from generation_models import (
    GenerationConflict,
    GenerationContextMismatch,
    GenerationOperationFingerprint,
    UserDataContext,
)
from external_operation import (
    ExternalOperationDomain,
    ExternalOperationEnvelope,
    ExternalOperationLeaseError,
    ExternalOperationStatus,
    ExternalOperationUnknown,
    cancel_unstarted_external_operation,
    expire_external_operation_lease,
    claim_external_operation,
    finish_external_operation,
    mark_external_operation_running,
    new_external_operation,
    reconcile_external_operation,
    validate_product_operation_context,
)

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


def make_envelope(domain=ExternalOperationDomain.PRODUCT, **overrides):
    values = {
        "operation_id": uuid4(),
        "domain": domain,
        "operation_type": "send_financial_reminder",
        "provider": "telegram",
        "fingerprint": GenerationOperationFingerprint("a" * 64),
        "created_at": NOW,
        "user_id": 123,
        "generation_id": uuid4() if domain is ExternalOperationDomain.PRODUCT else None,
    }
    values.update(overrides)
    return ExternalOperationEnvelope(**values)


def claim(record, *, now=NOW):
    token = uuid4()
    claimed = claim_external_operation(
        record,
        now=now,
        lease_token=token,
        lease_expires_at=now + timedelta(minutes=2),
        owner_id="test-worker",
    )
    return claimed, token


def test_product_envelope_requires_user_and_generation():
    with pytest.raises(ValueError, match="generation_id"):
        make_envelope(generation_id=None)


def test_payment_envelope_is_not_generation_scoped():
    envelope = make_envelope(ExternalOperationDomain.PAYMENT)
    assert envelope.generation_id is None
    with pytest.raises(ValueError, match="must not be scoped"):
        make_envelope(
            ExternalOperationDomain.PAYMENT,
            generation_id=uuid4(),
        )


def test_operational_envelope_requires_user_and_generation_together():
    with pytest.raises(ValueError, match="supplied together"):
        make_envelope(
            ExternalOperationDomain.OPERATIONAL,
            user_id=123,
            generation_id=None,
        )


def test_claim_increments_attempt_and_fencing_version():
    record = new_external_operation(make_envelope())
    claimed, token = claim(record)
    assert claimed.status is ExternalOperationStatus.CLAIMED
    assert claimed.attempt_count == 1
    assert claimed.fencing_version == 1
    assert claimed.lease_owner == "test-worker"
    assert claimed.lease_token == token


def test_running_requires_exact_current_lease():
    record, token = claim(new_external_operation(make_envelope()))
    running = mark_external_operation_running(
        record,
        now=NOW + timedelta(seconds=1),
        lease_token=token,
        fencing_version=record.fencing_version,
    )
    assert running.status is ExternalOperationStatus.RUNNING
    with pytest.raises(ExternalOperationLeaseError):
        mark_external_operation_running(
            record,
            now=NOW + timedelta(seconds=1),
            lease_token=uuid4(),
            fencing_version=record.fencing_version,
        )


def test_expired_lease_cannot_start_or_finish():
    record, token = claim(new_external_operation(make_envelope()))
    expired_at = NOW + timedelta(minutes=2)
    with pytest.raises(ExternalOperationLeaseError):
        mark_external_operation_running(
            record,
            now=expired_at,
            lease_token=token,
            fencing_version=record.fencing_version,
        )


def test_unknown_outcome_cannot_be_claimed_again_until_reconciled():
    record, token = claim(new_external_operation(make_envelope()))
    running = mark_external_operation_running(
        record, now=NOW + timedelta(seconds=1), lease_token=token,
        fencing_version=record.fencing_version,
    )
    unknown = finish_external_operation(
        running, target=ExternalOperationStatus.UNKNOWN,
        now=NOW + timedelta(seconds=2), lease_token=token,
        fencing_version=running.fencing_version,
    )
    with pytest.raises(ExternalOperationUnknown):
        claim(unknown, now=NOW + timedelta(seconds=3))


def test_unknown_requires_verified_reconciliation_before_retry():
    record, token = claim(new_external_operation(make_envelope()))
    running = mark_external_operation_running(
        record, now=NOW + timedelta(seconds=1), lease_token=token,
        fencing_version=record.fencing_version,
    )
    unknown = finish_external_operation(
        running, target=ExternalOperationStatus.UNKNOWN,
        now=NOW + timedelta(seconds=2), lease_token=token,
        fencing_version=running.fencing_version,
    )
    with pytest.raises(ExternalOperationUnknown):
        reconcile_external_operation(
            unknown, target=ExternalOperationStatus.RETRYABLE_FAILURE,
            now=NOW + timedelta(seconds=3), evidence_verified=False,
            expected_fencing_version=unknown.fencing_version,
        )
    retryable = reconcile_external_operation(
        unknown, target=ExternalOperationStatus.RETRYABLE_FAILURE,
        now=NOW + timedelta(seconds=4), evidence_verified=True,
        expected_fencing_version=unknown.fencing_version,
    )
    assert retryable.status is ExternalOperationStatus.RETRYABLE_FAILURE
    next_attempt, _ = claim(retryable, now=NOW + timedelta(seconds=5))
    assert next_attempt.attempt_count == 2
    assert next_attempt.fencing_version == 2


def test_stale_lease_cannot_finalize_after_reclaim():
    record = new_external_operation(make_envelope())
    first, first_token = claim(record)
    failed = finish_external_operation(
        first, target=ExternalOperationStatus.RETRYABLE_FAILURE,
        now=NOW + timedelta(seconds=1), lease_token=first_token,
        fencing_version=first.fencing_version,
    )
    second, second_token = claim(failed, now=NOW + timedelta(seconds=2))
    with pytest.raises(ExternalOperationLeaseError):
        finish_external_operation(
            second, target=ExternalOperationStatus.SUCCEEDED,
            now=NOW + timedelta(seconds=3), lease_token=first_token,
            fencing_version=first.fencing_version,
        )
    succeeded = finish_external_operation(
        second, target=ExternalOperationStatus.SUCCEEDED,
        now=NOW + timedelta(seconds=3), lease_token=second_token,
        fencing_version=second.fencing_version,
    )
    assert succeeded.completed_at == NOW + timedelta(seconds=3)
    assert succeeded.lease_owner is None
    assert succeeded.lease_token is None


def test_reconciliation_success_is_explicit_and_terminal():
    record, token = claim(new_external_operation(make_envelope()))
    running = mark_external_operation_running(
        record, now=NOW + timedelta(seconds=1), lease_token=token,
        fencing_version=record.fencing_version,
    )
    unknown = finish_external_operation(
        running, target=ExternalOperationStatus.UNKNOWN,
        now=NOW + timedelta(seconds=2), lease_token=token,
        fencing_version=running.fencing_version,
    )
    succeeded = reconcile_external_operation(
        unknown, target=ExternalOperationStatus.SUCCEEDED,
        now=NOW + timedelta(seconds=3), evidence_verified=True,
        expected_fencing_version=unknown.fencing_version,
    )
    assert succeeded.status is ExternalOperationStatus.SUCCEEDED
    assert succeeded.completed_at == NOW + timedelta(seconds=3)


def test_product_context_must_match_exact_generation():
    envelope = make_envelope()
    context = UserDataContext(
        user_id=envelope.user_id,
        generation_id=envelope.generation_id,
        generation_no=1,
        consent_version="privacy-v5",
        captured_at=NOW,
    )
    validate_product_operation_context(envelope, context)
    wrong = UserDataContext(
        user_id=envelope.user_id,
        generation_id=uuid4(),
        generation_no=1,
        consent_version="privacy-v5",
        captured_at=NOW,
    )
    with pytest.raises(GenerationContextMismatch):
        validate_product_operation_context(envelope, wrong)


def test_only_prepared_work_can_be_cancelled():
    prepared = new_external_operation(make_envelope())
    cancelled = cancel_unstarted_external_operation(prepared, now=NOW)
    assert cancelled.status is ExternalOperationStatus.CANCELLED
    claimed, _ = claim(new_external_operation(make_envelope()))
    with pytest.raises(GenerationConflict):
        cancel_unstarted_external_operation(claimed, now=NOW + timedelta(seconds=1))


def test_record_rejects_partial_lease_fields():
    from external_operation import ExternalOperationRecord

    envelope = make_envelope()
    with pytest.raises(ValueError, match="owner, token and expiry"):
        ExternalOperationRecord(
            envelope=envelope,
            status=ExternalOperationStatus.CLAIMED,
            attempt_count=1,
            fencing_version=1,
            created_at=NOW,
            updated_at=NOW,
            lease_owner="worker",
            lease_token=uuid4(),
            lease_expires_at=None,
        )


def test_record_rejects_lease_fields_after_operation_leaves_lease_state():
    from external_operation import ExternalOperationRecord

    envelope = make_envelope()
    with pytest.raises(ValueError, match="must clear lease fields"):
        ExternalOperationRecord(
            envelope=envelope,
            status=ExternalOperationStatus.PREPARED,
            attempt_count=0,
            fencing_version=0,
            created_at=NOW,
            updated_at=NOW,
            lease_owner="worker",
            lease_token=uuid4(),
            lease_expires_at=NOW + timedelta(minutes=2),
        )


def test_expired_running_lease_becomes_unknown_not_retryable():
    record, token = claim(new_external_operation(make_envelope()))
    running = mark_external_operation_running(
        record, now=NOW + timedelta(seconds=1), lease_token=token,
        fencing_version=record.fencing_version,
    )
    expired = expire_external_operation_lease(
        running, now=NOW + timedelta(minutes=2),
        expected_lease_token=token,
        expected_fencing_version=running.fencing_version,
    )
    assert expired.status is ExternalOperationStatus.UNKNOWN
    assert expired.lease_owner is None
    assert expired.lease_token is None
    with pytest.raises(ExternalOperationUnknown):
        claim(expired, now=NOW + timedelta(minutes=2, seconds=1))


def test_expiry_rejects_stale_token_or_fencing_version():
    record, token = claim(new_external_operation(make_envelope()))
    with pytest.raises(ExternalOperationLeaseError, match="stale"):
        expire_external_operation_lease(
            record, now=NOW + timedelta(minutes=3),
            expected_lease_token=uuid4(),
            expected_fencing_version=record.fencing_version,
        )
    with pytest.raises(ExternalOperationLeaseError, match="stale"):
        expire_external_operation_lease(
            record, now=NOW + timedelta(minutes=3),
            expected_lease_token=token,
            expected_fencing_version=record.fencing_version + 1,
        )


def test_reconciliation_rejects_stale_fencing_version():
    record, token = claim(new_external_operation(make_envelope()))
    unknown = expire_external_operation_lease(
        record, now=NOW + timedelta(minutes=2),
        expected_lease_token=token,
        expected_fencing_version=record.fencing_version,
    )
    with pytest.raises(ExternalOperationLeaseError, match="stale"):
        reconcile_external_operation(
            unknown, target=ExternalOperationStatus.RETRYABLE_FAILURE,
            now=NOW + timedelta(minutes=3), evidence_verified=True,
            expected_fencing_version=unknown.fencing_version + 1,
        )


def test_unexpired_lease_cannot_be_expired():
    record, _ = claim(new_external_operation(make_envelope()))
    with pytest.raises(ExternalOperationLeaseError, match="has not expired"):
        expire_external_operation_lease(
            record, now=NOW + timedelta(minutes=1),
            expected_lease_token=record.lease_token,
            expected_fencing_version=record.fencing_version,
        )


def test_confirmed_retryable_work_can_be_cancelled_without_restarting():
    claimed, token = claim(new_external_operation(make_envelope()))
    retryable = finish_external_operation(
        claimed,
        target=ExternalOperationStatus.RETRYABLE_FAILURE,
        now=NOW + timedelta(seconds=1),
        lease_token=token,
        fencing_version=claimed.fencing_version,
    )
    cancelled = cancel_unstarted_external_operation(
        retryable, now=NOW + timedelta(seconds=2)
    )
    assert cancelled.status is ExternalOperationStatus.CANCELLED
