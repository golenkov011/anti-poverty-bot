from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from external_operation import (
    ExternalOperationDomain,
    ExternalOperationEvidenceError,
    ExternalOperationEvidenceOutcome,
    ExternalOperationEnvelope,
    ExternalOperationStatus,
    ExternalOperationLeaseError,
    ExternalOperationUnknown,
    _issue_verified_external_operation_evidence,
    build_external_reference_digest,
    claim_external_operation,
    finish_external_operation,
    mark_external_operation_running,
    new_external_operation,
    reconcile_external_operation,
)
from generation_models import GenerationOperationFingerprint


NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
TEST_KEY = b"no-effect-verifier-test-key-material-32-bytes"


def make_unknown_operation():
    digest = build_external_reference_digest(
        key=TEST_KEY,
        key_version="test-v1",
        provider="telegram",
        reference_kind="telegram_subscription_chain_cancel",
        provider_reference="synthetic-charge-001",
    )
    envelope = ExternalOperationEnvelope(
        operation_id=uuid4(),
        domain=ExternalOperationDomain.PAYMENT,
        operation_type="telegram_subscription_auto_renew_cancel",
        provider="telegram",
        fingerprint=GenerationOperationFingerprint("a" * 64),
        created_at=NOW,
        user_id=123,
        external_reference_hash=digest.value,
        reference_algorithm_version=digest.algorithm_version,
        reference_key_version=digest.key_version,
    )
    prepared = new_external_operation(envelope)
    token = uuid4()
    claimed = claim_external_operation(
        prepared,
        now=NOW + timedelta(seconds=1),
        lease_token=token,
        lease_expires_at=NOW + timedelta(minutes=5),
        owner_id="test-verifier",
    )
    running = mark_external_operation_running(
        claimed,
        now=NOW + timedelta(seconds=2),
        lease_token=token,
        fencing_version=claimed.fencing_version,
    )
    unknown = finish_external_operation(
        running,
        target=ExternalOperationStatus.UNKNOWN,
        now=NOW + timedelta(seconds=3),
        lease_token=token,
        fencing_version=running.fencing_version,
    )
    return envelope, unknown


def make_no_effect_evidence(envelope, *, query_complete=True, operation_id=None, provider=None, reference_hash=None):
    return _issue_verified_external_operation_evidence(
        operation_id=operation_id or envelope.operation_id,
        provider=provider or envelope.provider,
        external_reference_hash=reference_hash or envelope.external_reference_hash,
        outcome=ExternalOperationEvidenceOutcome.NO_EFFECT_CONFIRMED,
        evidence_ref_hash="b" * 64,
        query_scope_hash="c" * 64,
        pages_fetched=1,
        observed_at=NOW + timedelta(seconds=4),
        query_complete=query_complete,
    )


def test_complete_exact_no_effect_evidence_is_the_only_model_transition_to_retryable():
    envelope, unknown = make_unknown_operation()
    evidence = make_no_effect_evidence(envelope)

    retryable = reconcile_external_operation(
        unknown,
        evidence=evidence,
        now=NOW + timedelta(seconds=5),
        expected_fencing_version=unknown.fencing_version,
    )

    assert retryable.status is ExternalOperationStatus.RETRYABLE_FAILURE
    assert retryable.completed_at is None
    retried = claim_external_operation(
        retryable,
        now=NOW + timedelta(seconds=6),
        lease_token=uuid4(),
        lease_expires_at=NOW + timedelta(minutes=6),
        owner_id="test-retry-after-proof",
    )
    assert retried.status is ExternalOperationStatus.CLAIMED
    assert retried.attempt_count == 2


@pytest.mark.parametrize(
    "overrides",
    [
        {"operation_id": uuid4()},
        {"provider": "different-provider"},
        {"reference_hash": "d" * 64},
    ],
)
def test_no_effect_evidence_for_another_operation_or_reference_is_rejected(overrides):
    envelope, unknown = make_unknown_operation()
    evidence = make_no_effect_evidence(envelope, **overrides)

    with pytest.raises(ExternalOperationEvidenceError):
        reconcile_external_operation(
            unknown,
            evidence=evidence,
            now=NOW + timedelta(seconds=5),
            expected_fencing_version=unknown.fencing_version,
        )


def test_incomplete_no_effect_evidence_cannot_be_issued():
    envelope, _unknown = make_unknown_operation()

    with pytest.raises(ExternalOperationEvidenceError):
        make_no_effect_evidence(envelope, query_complete=False)


def test_stale_fencing_version_cannot_use_no_effect_evidence():
    envelope, unknown = make_unknown_operation()
    evidence = make_no_effect_evidence(envelope)

    with pytest.raises(ExternalOperationLeaseError):
        reconcile_external_operation(
            unknown,
            evidence=evidence,
            now=NOW + timedelta(seconds=5),
            expected_fencing_version=unknown.fencing_version + 1,
        )


def test_unknown_without_no_effect_evidence_remains_non_claimable():
    _envelope, unknown = make_unknown_operation()

    with pytest.raises(ExternalOperationUnknown, match="unknown outcome requires reconciliation"):
        claim_external_operation(
            unknown,
            now=NOW + timedelta(seconds=6),
            lease_token=uuid4(),
            lease_expires_at=NOW + timedelta(minutes=6),
            owner_id="must-not-retry",
        )
