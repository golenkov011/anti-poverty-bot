from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from generation_models import GenerationConflict, GenerationContextMismatch, GenerationOperationFingerprint, UserDataContext
from external_operation import (
    ExternalOperationDomain, ExternalOperationEnvelope, ExternalOperationEvidenceError,
    ExternalOperationIdentityConflict, ExternalOperationLeaseError, ExternalOperationStatus,
    ExternalOperationUnknown, PaymentFingerprintSchema, ExternalOperationEvidenceOutcome,
    _issue_verified_external_operation_evidence, build_external_reference_digest,
    build_payment_operation_fingerprint, claim_external_operation,
    expire_running_external_operation, finish_external_operation,
    mark_external_operation_running, new_external_operation,
    reconcile_external_operation, validate_product_operation_context,
)

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
TEST_KEY = b"test-only-hmac-key-material-32-bytes-minimum"


def make_envelope(domain=ExternalOperationDomain.PRODUCT, **overrides):
    values = {
        "operation_id": uuid4(), "domain": domain,
        "operation_type": "test_external_effect", "provider": "test_provider",
        "fingerprint": GenerationOperationFingerprint("a" * 64),
        "created_at": NOW, "user_id": 123,
        "generation_id": uuid4() if domain is ExternalOperationDomain.PRODUCT else None,
    }
    if domain is ExternalOperationDomain.PAYMENT:
        digest = build_external_reference_digest(
            key=TEST_KEY, key_version="k1", provider="test_provider",
            reference_kind="test_charge", provider_reference="synthetic-charge-001",
        )
        values.update(
            external_reference_hash=digest.value,
            reference_algorithm_version=digest.algorithm_version,
            reference_key_version=digest.key_version,
        )
    values.update(overrides)
    return ExternalOperationEnvelope(**values)


def claim(record, *, now=NOW, duration=timedelta(seconds=30)):
    token = uuid4()
    claimed = claim_external_operation(
        record, now=now, lease_token=token,
        lease_expires_at=now + duration, owner_id="test-worker",
    )
    return claimed, token


def test_product_envelope_requires_user_and_generation():
    with pytest.raises(ValueError, match="generation_id"):
        make_envelope(generation_id=None)


def test_payment_envelope_requires_versioned_reference_and_has_no_generation():
    envelope = make_envelope(ExternalOperationDomain.PAYMENT)
    assert envelope.generation_id is None
    assert envelope.canonical_identity.reference_key_version == "k1"
    with pytest.raises(ValueError, match="versioned external reference"):
        make_envelope(
            ExternalOperationDomain.PAYMENT, external_reference_hash=None,
            reference_algorithm_version=None, reference_key_version=None,
        )
    with pytest.raises(ValueError, match="must not be scoped"):
        make_envelope(ExternalOperationDomain.PAYMENT, generation_id=uuid4())


def test_operational_envelope_requires_user_and_generation_together():
    with pytest.raises(ValueError, match="supplied together"):
        make_envelope(ExternalOperationDomain.OPERATIONAL, user_id=123, generation_id=None)


def test_reference_digest_is_typed_versioned_and_does_not_expose_input():
    one = build_external_reference_digest(
        key=TEST_KEY, key_version="k1", provider="test_provider",
        reference_kind="charge", provider_reference="synthetic-123",
    )
    same = build_external_reference_digest(
        key=TEST_KEY, key_version="k1", provider="test_provider",
        reference_kind="charge", provider_reference="synthetic-123",
    )
    other_kind = build_external_reference_digest(
        key=TEST_KEY, key_version="k1", provider="test_provider",
        reference_kind="refund", provider_reference="synthetic-123",
    )
    assert one == same
    assert one.value != other_kind.value
    assert one.key_version == "k1"
    assert "synthetic-123" not in repr(one)
    with pytest.raises(ValueError, match="at least 32 bytes"):
        build_external_reference_digest(
            key=b"short", key_version="k1", provider="test_provider",
            reference_kind="charge", provider_reference="x",
        )


def test_payment_fingerprint_enforces_safe_allowlist_and_version():
    schema = PaymentFingerprintSchema(
        operation_type="subscription_invoice", version=2,
        allowed_fields=frozenset({"plan_code", "currency_code"}),
    )
    first = build_payment_operation_fingerprint(
        schema=schema, operation_type="subscription_invoice", user_id=12,
        provider="telegram", parameters={"plan_code": "helper", "currency_code": "XTR"},
    )
    second = build_payment_operation_fingerprint(
        schema=schema, operation_type="subscription_invoice", user_id=12,
        provider="telegram", parameters={"plan_code": "helper", "currency_code": "XTR"},
    )
    assert first == second
    with pytest.raises(ValueError, match="outside its allowlist"):
        build_payment_operation_fingerprint(
            schema=schema, operation_type="subscription_invoice", user_id=12,
            provider="telegram", parameters={"charge_id": "raw-charge"},
        )
    with pytest.raises(ValueError, match="uppercase"):
        build_payment_operation_fingerprint(
            schema=schema, operation_type="subscription_invoice", user_id=12,
            provider="telegram", parameters={"currency_code": "xtr"},
        )


def test_claim_increments_attempt_and_fencing_version():
    record = new_external_operation(make_envelope())
    claimed, token = claim(record)
    assert claimed.status is ExternalOperationStatus.CLAIMED
    assert claimed.attempt_count == claimed.fencing_version == 1
    assert claimed.lease_token == token


def test_running_and_finish_require_exact_active_lease():
    claimed, token = claim(new_external_operation(make_envelope()))
    running = mark_external_operation_running(
        claimed, now=NOW + timedelta(seconds=1), lease_token=token,
        fencing_version=claimed.fencing_version,
    )
    assert running.status is ExternalOperationStatus.RUNNING
    with pytest.raises(ExternalOperationLeaseError):
        finish_external_operation(
            running, target=ExternalOperationStatus.SUCCEEDED,
            now=NOW + timedelta(seconds=2), lease_token=uuid4(),
            fencing_version=running.fencing_version,
        )
    done = finish_external_operation(
        running, target=ExternalOperationStatus.SUCCEEDED,
        now=NOW + timedelta(seconds=2), lease_token=token,
        fencing_version=running.fencing_version,
    )
    assert done.completed_at == NOW + timedelta(seconds=2)


def test_expired_running_becomes_unknown_not_retryable():
    claimed, token = claim(new_external_operation(make_envelope()), duration=timedelta(seconds=1))
    running = mark_external_operation_running(
        claimed, now=NOW, lease_token=token, fencing_version=claimed.fencing_version,
    )
    unknown = expire_running_external_operation(
        running, now=NOW + timedelta(seconds=2), expected_lease_token=token,
        expected_fencing_version=running.fencing_version,
    )
    assert unknown.status is ExternalOperationStatus.UNKNOWN
    with pytest.raises(ExternalOperationUnknown):
        claim_external_operation(
            unknown, now=NOW + timedelta(seconds=3), lease_token=uuid4(),
            lease_expires_at=NOW + timedelta(seconds=10), owner_id="worker",
        )


def test_reconciliation_requires_verifier_issued_complete_exact_evidence():
    envelope = make_envelope(ExternalOperationDomain.PAYMENT)
    claimed, token = claim(new_external_operation(envelope))
    running = mark_external_operation_running(
        claimed, now=NOW + timedelta(seconds=1), lease_token=token,
        fencing_version=claimed.fencing_version,
    )
    unknown = finish_external_operation(
        running, target=ExternalOperationStatus.UNKNOWN,
        now=NOW + timedelta(seconds=2), lease_token=token,
        fencing_version=running.fencing_version,
    )
    evidence = _issue_verified_external_operation_evidence(
        operation_id=envelope.operation_id, provider=envelope.provider,
        external_reference_hash=envelope.external_reference_hash,
        outcome=ExternalOperationEvidenceOutcome.EFFECT_CONFIRMED,
        evidence_ref_hash="b" * 64, query_scope_hash="c" * 64,
        pages_fetched=1, observed_at=NOW + timedelta(seconds=3), query_complete=True,
    )
    resolved = reconcile_external_operation(
        unknown, evidence=evidence, now=NOW + timedelta(seconds=4),
        expected_fencing_version=unknown.fencing_version,
    )
    assert resolved.status is ExternalOperationStatus.SUCCEEDED
    assert resolved.completed_at == NOW + timedelta(seconds=4)


def test_untrusted_or_mismatched_reconciliation_evidence_is_rejected():
    envelope = make_envelope(ExternalOperationDomain.PAYMENT)
    claimed, token = claim(new_external_operation(envelope))
    running = mark_external_operation_running(
        claimed, now=NOW + timedelta(seconds=1), lease_token=token,
        fencing_version=claimed.fencing_version,
    )
    unknown = finish_external_operation(
        running, target=ExternalOperationStatus.UNKNOWN,
        now=NOW + timedelta(seconds=2), lease_token=token,
        fencing_version=running.fencing_version,
    )
    with pytest.raises(ExternalOperationEvidenceError):
        reconcile_external_operation(
            unknown, evidence=object(), now=NOW + timedelta(seconds=3),
            expected_fencing_version=unknown.fencing_version,
        )
    wrong = _issue_verified_external_operation_evidence(
        operation_id=uuid4(), provider=envelope.provider,
        external_reference_hash=envelope.external_reference_hash,
        outcome=ExternalOperationEvidenceOutcome.EFFECT_CONFIRMED,
        evidence_ref_hash="d" * 64, query_scope_hash="e" * 64,
        pages_fetched=1, observed_at=NOW + timedelta(seconds=3), query_complete=True,
    )
    with pytest.raises(ExternalOperationEvidenceError):
        reconcile_external_operation(
            unknown, evidence=wrong, now=NOW + timedelta(seconds=3),
            expected_fencing_version=unknown.fencing_version,
        )


def test_product_context_must_match_exact_generation():
    envelope = make_envelope()
    context = UserDataContext(
        user_id=123, generation_id=envelope.generation_id,
        generation_no=1, consent_version="v1", captured_at=NOW,
    )
    validate_product_operation_context(envelope, context)
    wrong = UserDataContext(
        user_id=123, generation_id=uuid4(), generation_no=2,
        consent_version="v1", captured_at=NOW,
    )
    with pytest.raises(GenerationContextMismatch):
        validate_product_operation_context(envelope, wrong)


def test_only_prepared_or_confirmed_retryable_work_can_be_cancelled():
    from external_operation import cancel_unstarted_external_operation
    prepared = new_external_operation(make_envelope())
    cancelled = cancel_unstarted_external_operation(prepared, now=NOW + timedelta(seconds=1))
    assert cancelled.status is ExternalOperationStatus.CANCELLED
    claimed, token = claim(new_external_operation(make_envelope()))
    with pytest.raises(GenerationConflict):
        cancel_unstarted_external_operation(claimed, now=NOW + timedelta(seconds=1))


def test_reminder_operational_envelope_is_user_scoped_without_generation():
    from external_operation import REMINDER_SEND_OPERATION_TYPE

    envelope = make_envelope(
        ExternalOperationDomain.OPERATIONAL,
        operation_type=REMINDER_SEND_OPERATION_TYPE,
        user_id=123,
        generation_id=None,
    )

    assert envelope.user_id == 123
    assert envelope.generation_id is None
    assert envelope.domain is ExternalOperationDomain.OPERATIONAL


def test_reminder_operation_type_cannot_be_global_or_generation_scoped():
    from external_operation import REMINDER_SEND_OPERATION_TYPE

    with pytest.raises(ValueError, match="user-scoped"):
        make_envelope(
            ExternalOperationDomain.OPERATIONAL,
            operation_type=REMINDER_SEND_OPERATION_TYPE,
            user_id=None,
            generation_id=None,
        )

    with pytest.raises(ValueError, match="must not include generation_id"):
        make_envelope(
            ExternalOperationDomain.OPERATIONAL,
            operation_type=REMINDER_SEND_OPERATION_TYPE,
            user_id=123,
            generation_id=uuid4(),
        )


def test_other_operational_operations_still_require_user_and_generation_together():
    with pytest.raises(ValueError, match="supplied together"):
        make_envelope(
            ExternalOperationDomain.OPERATIONAL,
            operation_type="other_user_scoped_operation",
            user_id=123,
            generation_id=None,
        )


def test_reminder_operation_rejects_external_reference_alias_fields():
    from external_operation import REMINDER_SEND_OPERATION_TYPE

    digest = build_external_reference_digest(
        key=TEST_KEY,
        key_version="k1",
        provider="test_provider",
        reference_kind="reminder",
        provider_reference="synthetic-reminder-01",
    )
    with pytest.raises(ValueError, match="must not include external reference identity"):
        make_envelope(
            ExternalOperationDomain.OPERATIONAL,
            operation_type=REMINDER_SEND_OPERATION_TYPE,
            user_id=123,
            generation_id=None,
            external_reference_hash=digest.value,
            reference_algorithm_version=digest.algorithm_version,
            reference_key_version=digest.key_version,
        )


def test_leased_record_can_represent_missing_expiry_for_fail_closed_quarantine():
    claimed, token = claim(new_external_operation(make_envelope()))
    damaged = claimed.__class__(
        envelope=claimed.envelope,
        status=claimed.status,
        attempt_count=claimed.attempt_count,
        fencing_version=claimed.fencing_version,
        created_at=claimed.created_at,
        updated_at=claimed.updated_at,
        lease_owner=claimed.lease_owner,
        lease_token=token,
        lease_expires_at=None,
    )
    assert damaged.lease_expires_at is None
