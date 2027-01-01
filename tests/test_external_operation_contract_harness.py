from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from external_operation import (
    ExternalOperationDomain, ExternalOperationEnvelope, ExternalOperationStatus,
    ExternalOperationEvidenceOutcome, ExternalOperationLeaseError,
    _issue_verified_external_operation_evidence, build_external_reference_digest,
)
from external_operation_coordinator import ExternalOperationCoordinator
from external_operation_contract_fakes import InMemoryExternalOperationRepository
from generation_models import GenerationOperationFingerprint

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
KEY = b"contract-harness-key-material-at-least-32-bytes"


def _envelope(domain=ExternalOperationDomain.OPERATIONAL):
    values = dict(
        operation_id=uuid4(), domain=domain, operation_type="contract_harness",
        provider="test_provider", fingerprint=GenerationOperationFingerprint("f" * 64),
        created_at=NOW, user_id=None, generation_id=None,
    )
    if domain is ExternalOperationDomain.PAYMENT:
        digest = build_external_reference_digest(
            key=KEY, key_version="k1", provider="test_provider",
            reference_kind="test_charge", provider_reference="synthetic-harness-charge",
        )
        values.update(
            user_id=77, external_reference_hash=digest.value,
            reference_algorithm_version=digest.algorithm_version,
            reference_key_version=digest.key_version,
        )
    return ExternalOperationEnvelope(**values)


def _coordinator(repo, clock=lambda: NOW, lease=timedelta(seconds=30)):
    return ExternalOperationCoordinator(
        repo, clock=clock,
        lease_policy=lambda domain, operation_type: lease,
    )


def test_prepare_claim_run_finish_are_audited_atomically():
    repo = InMemoryExternalOperationRepository()
    coordinator = _coordinator(repo)
    envelope = _envelope()
    prepared = coordinator.prepare(envelope, actor_ref_hash=None)
    claimed, lease = coordinator.claim(
        envelope.operation_id, owner_id="worker-1", actor_ref_hash=None,
    )
    running = coordinator.mark_running(
        envelope.operation_id, lease_token=lease.lease_token,
        fencing_version=lease.fencing_version, actor_ref_hash=None,
    )
    finished = coordinator.finish(
        envelope.operation_id, target=ExternalOperationStatus.SUCCEEDED,
        lease_token=lease.lease_token, fencing_version=lease.fencing_version,
        actor_ref_hash=None,
    )
    assert prepared.status is ExternalOperationStatus.PREPARED
    assert claimed.status is ExternalOperationStatus.CLAIMED
    assert running.status is ExternalOperationStatus.RUNNING
    assert finished.status is ExternalOperationStatus.SUCCEEDED
    assert len(repo.uow.audit_events) == 4


def test_audit_mismatch_rolls_back_operation_insert():
    repo = InMemoryExternalOperationRepository()
    envelope = _envelope()
    coordinator = _coordinator(repo)
    record = coordinator.prepare(envelope, actor_ref_hash=None)
    repo.uow.operations.clear()
    repo.uow.audit_events.clear()
    from external_operation_repository import ExternalOperationAuditEvent
    invalid = ExternalOperationAuditEvent(
        event_id=uuid4(), operation_id=envelope.operation_id,
        domain=envelope.domain, action_code="wrong", prior_status=None,
        resulting_status=ExternalOperationStatus.SUCCEEDED,
        actor_ref_hash=None, evidence_ref_hash=None, created_at=NOW,
    )
    with pytest.raises(ValueError, match="audit event"):
        with repo.unit_of_work(write=True) as uow:
            uow.insert_operation(record, audit_event=invalid)
    assert envelope.operation_id not in repo.uow.operations
    assert not repo.uow.audit_events


def test_stale_lease_cannot_finalize_after_fencing_version_changes():
    repo = InMemoryExternalOperationRepository()
    coordinator = _coordinator(repo)
    envelope = _envelope()
    coordinator.prepare(envelope, actor_ref_hash=None)
    _, lease = coordinator.claim(envelope.operation_id, owner_id="worker", actor_ref_hash=None)
    with pytest.raises(ExternalOperationLeaseError):
        coordinator.finish(
            envelope.operation_id, target=ExternalOperationStatus.SUCCEEDED,
            lease_token=lease.lease_token, fencing_version=lease.fencing_version + 1,
            actor_ref_hash=None,
        )
    assert repo.uow.operations[envelope.operation_id].status is ExternalOperationStatus.CLAIMED


def test_expired_running_is_unknown_and_never_automatically_due():
    repo = InMemoryExternalOperationRepository()
    now = [NOW]
    coordinator = _coordinator(repo, clock=lambda: now[0], lease=timedelta(seconds=1))
    envelope = _envelope()
    coordinator.prepare(envelope, actor_ref_hash=None)
    _, lease = coordinator.claim(envelope.operation_id, owner_id="worker", actor_ref_hash=None)
    coordinator.mark_running(
        envelope.operation_id, lease_token=lease.lease_token,
        fencing_version=lease.fencing_version, actor_ref_hash=None,
    )
    now[0] = NOW + timedelta(seconds=2)
    unknown = coordinator.expire_lease(envelope.operation_id, actor_ref_hash=None)
    assert unknown.status is ExternalOperationStatus.UNKNOWN
    assert not repo.uow.list_due_operations(now=now[0])
    with pytest.raises(ValueError):
        coordinator.expire_lease(envelope.operation_id, actor_ref_hash=None)


def _payment_call(repo, callback, *, user_id=77):
    with repo.unit_of_work(write=True) as uow:
        uow.lock_payment_scope(user_id)
        return callback(uow)


def test_reconciliation_requires_complete_verifier_evidence():
    repo = InMemoryExternalOperationRepository()
    now = [NOW]
    coordinator = _coordinator(repo, clock=lambda: now[0])
    envelope = _envelope(ExternalOperationDomain.PAYMENT)
    _payment_call(repo, lambda uow: coordinator.prepare_in(
        uow, envelope, actor_ref_hash=None,
        identity_aliases=(envelope.canonical_identity,),
    ))
    _, lease = _payment_call(repo, lambda uow: coordinator.claim_in(
        uow, envelope.operation_id, owner_id="worker", actor_ref_hash=None,
    ))
    _payment_call(repo, lambda uow: coordinator.mark_running_in(
        uow, envelope.operation_id, lease_token=lease.lease_token,
        fencing_version=lease.fencing_version, actor_ref_hash=None,
    ))
    _payment_call(repo, lambda uow: coordinator.finish_in(
        uow, envelope.operation_id, target=ExternalOperationStatus.UNKNOWN,
        lease_token=lease.lease_token, fencing_version=lease.fencing_version,
        actor_ref_hash=None,
    ))
    now[0] = NOW + timedelta(seconds=5)
    evidence = _issue_verified_external_operation_evidence(
        operation_id=envelope.operation_id, provider=envelope.provider,
        external_reference_hash=envelope.external_reference_hash,
        outcome=ExternalOperationEvidenceOutcome.NO_EFFECT_CONFIRMED,
        evidence_ref_hash="e" * 64, query_scope_hash="d" * 64,
        pages_fetched=2, observed_at=now[0], query_complete=True,
    )
    resolved = _payment_call(repo, lambda uow: coordinator.reconcile_in(
        uow, envelope.operation_id, evidence=evidence, actor_ref_hash=None,
    ))
    assert resolved.status is ExternalOperationStatus.RETRYABLE_FAILURE
    assert len(repo.uow.audit_events) == 5


def test_reconciliation_rejects_stale_fencing_version():
    repo = InMemoryExternalOperationRepository()
    coordinator = _coordinator(repo)
    envelope = _envelope(ExternalOperationDomain.PAYMENT)
    _payment_call(repo, lambda uow: coordinator.prepare_in(
        uow, envelope, actor_ref_hash=None,
        identity_aliases=(envelope.canonical_identity,),
    ))
    _, lease = _payment_call(repo, lambda uow: coordinator.claim_in(
        uow, envelope.operation_id, owner_id="worker", actor_ref_hash=None,
    ))
    _payment_call(repo, lambda uow: coordinator.mark_running_in(
        uow, envelope.operation_id, lease_token=lease.lease_token,
        fencing_version=lease.fencing_version, actor_ref_hash=None,
    ))
    _payment_call(repo, lambda uow: coordinator.finish_in(
        uow, envelope.operation_id, target=ExternalOperationStatus.UNKNOWN,
        lease_token=lease.lease_token, fencing_version=lease.fencing_version,
        actor_ref_hash=None,
    ))
    from dataclasses import replace
    from external_operation_repository import ExternalOperationAuditEvent
    current = repo.uow.operations[envelope.operation_id]
    repo.uow.operations[envelope.operation_id] = replace(
        current, fencing_version=current.fencing_version + 1,
    )
    evidence = _issue_verified_external_operation_evidence(
        operation_id=envelope.operation_id, provider=envelope.provider,
        external_reference_hash=envelope.external_reference_hash,
        outcome=ExternalOperationEvidenceOutcome.EFFECT_CONFIRMED,
        evidence_ref_hash="a" * 64, query_scope_hash="b" * 64,
        pages_fetched=1, observed_at=NOW + timedelta(seconds=4), query_complete=True,
    )
    event = ExternalOperationAuditEvent(
        event_id=uuid4(), operation_id=envelope.operation_id,
        domain=ExternalOperationDomain.PAYMENT, action_code="operation_reconciled",
        prior_status=ExternalOperationStatus.UNKNOWN,
        resulting_status=ExternalOperationStatus.SUCCEEDED,
        actor_ref_hash=None, evidence_ref_hash=evidence.evidence_ref_hash,
        created_at=NOW + timedelta(seconds=4),
    )
    with pytest.raises(ExternalOperationLeaseError):
        with repo.unit_of_work(write=True) as uow:
            uow.lock_payment_scope(envelope.user_id)
            uow.reconcile_unknown(
                operation_id=envelope.operation_id,
                expected_status=ExternalOperationStatus.UNKNOWN,
                expected_fencing_version=lease.fencing_version,
                target=ExternalOperationStatus.SUCCEEDED,
                evidence=evidence, now=NOW + timedelta(seconds=4),
                audit_event=event,
            )


def test_payment_and_product_locks_are_never_combined():
    repo = InMemoryExternalOperationRepository()
    coordinator = _coordinator(repo)
    payment = _envelope(ExternalOperationDomain.PAYMENT)
    _payment_call(repo, lambda uow: coordinator.prepare_in(
        uow, payment, actor_ref_hash=None,
        identity_aliases=(payment.canonical_identity,),
    ))
    assert repo.uow.lock_events == [("payment", 77)]


def test_due_scan_is_bounded_and_deterministic():
    repo = InMemoryExternalOperationRepository()
    coordinator = _coordinator(repo)
    for _ in range(3):
        coordinator.prepare(_envelope(), actor_ref_hash=None)
    due = repo.uow.list_due_operations(now=NOW, limit=2)
    assert len(due) == 2
    assert due[0].created_at <= due[1].created_at
    assert [item.envelope.operation_id for item in due] == [
        item.envelope.operation_id for item in repo.uow.list_due_operations(now=NOW, limit=2)
    ]


def test_alias_index_is_rolled_back_with_failed_transaction():
    repo = InMemoryExternalOperationRepository()
    coordinator = _coordinator(repo)
    envelope = _envelope(ExternalOperationDomain.PAYMENT)
    with pytest.raises(RuntimeError):
        with repo.unit_of_work(write=True) as uow:
            coordinator.prepare_in(
                uow, envelope, actor_ref_hash=None,
                identity_aliases=(envelope.canonical_identity,),
            )
            raise RuntimeError("simulate caller rollback")
    assert not repo.uow.operations
    assert not repo.uow.identity_aliases
    assert not repo.uow.audit_events
