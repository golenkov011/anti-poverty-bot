from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from external_operation import (
    ExternalOperationLeaseError,
    ExternalOperationDomain,
    ExternalOperationEnvelope,
    ExternalOperationStatus,
)
from external_operation_coordinator import ExternalOperationCoordinator
from generation_models import GenerationOperationFingerprint
from external_operation_contract_fakes import InMemoryExternalOperationRepository

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


def _envelope(domain=ExternalOperationDomain.OPERATIONAL):
    return ExternalOperationEnvelope(
        operation_id=uuid4(), domain=domain, operation_type="contract_test",
        provider="test_provider", fingerprint=GenerationOperationFingerprint("f" * 64),
        created_at=NOW, user_id=None, generation_id=None,
    )


def test_prepare_claim_run_finish_are_audited_atomically():
    repository = InMemoryExternalOperationRepository()
    coordinator = ExternalOperationCoordinator(repository, clock=lambda: NOW)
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
    assert claimed.lease_owner == "worker-1"
    assert claimed.lease_owner == lease.owner_id
    assert running.status is ExternalOperationStatus.RUNNING
    assert finished.status is ExternalOperationStatus.SUCCEEDED
    assert len(repository.uow.audit_events) == 4


def test_audit_mismatch_rolls_back_operation_insert():
    repository = InMemoryExternalOperationRepository()
    envelope = _envelope()
    coordinator = ExternalOperationCoordinator(repository, clock=lambda: NOW)
    record = coordinator.prepare(envelope, actor_ref_hash=None)
    repository.uow.operations.clear()
    repository.uow.audit_events.clear()
    from external_operation_repository import ExternalOperationAuditEvent
    invalid = ExternalOperationAuditEvent(
        event_id=uuid4(), operation_id=envelope.operation_id,
        domain=envelope.domain, action_code="wrong",
        prior_status=None, resulting_status=ExternalOperationStatus.SUCCEEDED,
        actor_ref_hash=None, evidence_ref_hash=None, created_at=NOW,
    )
    with pytest.raises(ValueError, match="audit event"):
        with repository.unit_of_work(write=True) as uow:
            uow.insert_operation(record, audit_event=invalid)
    assert envelope.operation_id not in repository.uow.operations
    assert not repository.uow.audit_events


def test_stale_lease_cannot_finish_after_fencing_version_changes():
    repository = InMemoryExternalOperationRepository()
    coordinator = ExternalOperationCoordinator(repository, clock=lambda: NOW)
    envelope = _envelope()
    coordinator.prepare(envelope, actor_ref_hash=None)
    _, lease = coordinator.claim(envelope.operation_id, owner_id="worker", actor_ref_hash=None)
    current = repository.uow.operations[envelope.operation_id]
    current = current.__class__(
        envelope=current.envelope, status=current.status,
        attempt_count=current.attempt_count, fencing_version=current.fencing_version + 1,
        created_at=current.created_at, updated_at=current.updated_at,
        lease_owner=current.lease_owner, lease_token=current.lease_token,
        lease_expires_at=current.lease_expires_at,
    )
    repository.uow.operations[envelope.operation_id] = current
    with pytest.raises(ExternalOperationLeaseError):
        coordinator.mark_running(
            envelope.operation_id, lease_token=lease.lease_token,
            fencing_version=lease.fencing_version, actor_ref_hash=None,
        )


def test_expiry_and_reconciliation_use_exact_fencing_contract():
    repository = InMemoryExternalOperationRepository()
    now = [NOW]
    coordinator = ExternalOperationCoordinator(
        repository, clock=lambda: now[0], lease_duration=timedelta(seconds=1)
    )
    envelope = _envelope()
    coordinator.prepare(envelope, actor_ref_hash=None)
    _, lease = coordinator.claim(
        envelope.operation_id, owner_id="worker-expiry", actor_ref_hash=None,
    )
    now[0] = NOW + timedelta(seconds=2)
    unknown = coordinator.expire_lease(envelope.operation_id, actor_ref_hash=None)
    assert unknown.status is ExternalOperationStatus.UNKNOWN
    assert unknown.lease_owner is None
    assert unknown.lease_token is None
    retryable = coordinator.reconcile(
        envelope.operation_id,
        target=ExternalOperationStatus.RETRYABLE_FAILURE,
        evidence_verified=True,
        evidence_ref_hash="e" * 64,
        actor_ref_hash=None,
    )
    assert retryable.status is ExternalOperationStatus.RETRYABLE_FAILURE
    assert retryable.fencing_version == lease.fencing_version
    assert len(repository.uow.audit_events) == 4


def test_stale_claim_cas_rolls_back_without_audit_append():
    repository = InMemoryExternalOperationRepository()
    coordinator = ExternalOperationCoordinator(repository, clock=lambda: NOW)
    envelope = _envelope()
    coordinator.prepare(envelope, actor_ref_hash=None)
    from external_operation_repository import ExternalOperationAuditEvent
    event = ExternalOperationAuditEvent(
        event_id=uuid4(), operation_id=envelope.operation_id,
        domain=envelope.domain, action_code="operation_claimed",
        prior_status=ExternalOperationStatus.PREPARED,
        resulting_status=ExternalOperationStatus.CLAIMED,
        actor_ref_hash=None, evidence_ref_hash=None, created_at=NOW,
    )
    with pytest.raises(ExternalOperationLeaseError, match="fencing version"):
        with repository.unit_of_work(write=True) as uow:
            uow.claim_operation(
                operation_id=envelope.operation_id,
                expected_status=ExternalOperationStatus.PREPARED,
                expected_fencing_version=99,
                now=NOW, owner_id="worker-stale", lease_token=uuid4(),
                lease_expires_at=NOW + timedelta(minutes=1),
                audit_event=event,
            )
    current = repository.uow.operations[envelope.operation_id]
    assert current.status is ExternalOperationStatus.PREPARED
    assert current.attempt_count == 0
    assert current.fencing_version == 0
    assert len(repository.uow.audit_events) == 1


def test_stale_expiry_cas_rolls_back_without_audit_append():
    repository = InMemoryExternalOperationRepository()
    coordinator = ExternalOperationCoordinator(repository, clock=lambda: NOW)
    envelope = _envelope()
    coordinator.prepare(envelope, actor_ref_hash=None)
    _, lease = coordinator.claim(
        envelope.operation_id, owner_id="worker-stale", actor_ref_hash=None,
    )
    from external_operation_repository import ExternalOperationAuditEvent
    event = ExternalOperationAuditEvent(
        event_id=uuid4(), operation_id=envelope.operation_id,
        domain=envelope.domain, action_code="operation_lease_expired_unknown",
        prior_status=ExternalOperationStatus.CLAIMED,
        resulting_status=ExternalOperationStatus.UNKNOWN,
        actor_ref_hash=None, evidence_ref_hash=None,
        created_at=NOW + timedelta(seconds=3),
    )
    with pytest.raises(ExternalOperationLeaseError):
        with repository.unit_of_work(write=True) as uow:
            uow.expire_operation_lease(
                operation_id=envelope.operation_id,
                expected_status=ExternalOperationStatus.CLAIMED,
                expected_lease_token=lease.lease_token,
                expected_fencing_version=lease.fencing_version + 1,
                now=NOW + timedelta(seconds=3),
                audit_event=event,
            )
    current = repository.uow.operations[envelope.operation_id]
    assert current.status is ExternalOperationStatus.CLAIMED
    assert current.lease_token == lease.lease_token
    assert len(repository.uow.audit_events) == 2


def test_stale_reconciliation_cas_rolls_back_without_audit_append():
    repository = InMemoryExternalOperationRepository()
    now = [NOW]
    coordinator = ExternalOperationCoordinator(
        repository, clock=lambda: now[0], lease_duration=timedelta(seconds=1)
    )
    envelope = _envelope()
    coordinator.prepare(envelope, actor_ref_hash=None)
    _, lease = coordinator.claim(envelope.operation_id, owner_id="worker", actor_ref_hash=None)
    now[0] = NOW + timedelta(seconds=2)
    unknown = coordinator.expire_lease(envelope.operation_id, actor_ref_hash=None)
    from external_operation_repository import ExternalOperationAuditEvent
    event = ExternalOperationAuditEvent(
        event_id=uuid4(), operation_id=envelope.operation_id,
        domain=envelope.domain, action_code="operation_reconciled",
        prior_status=ExternalOperationStatus.UNKNOWN,
        resulting_status=ExternalOperationStatus.RETRYABLE_FAILURE,
        actor_ref_hash=None, evidence_ref_hash="e" * 64,
        created_at=NOW + timedelta(seconds=3),
    )
    with pytest.raises(ExternalOperationLeaseError, match="fencing version"):
        with repository.unit_of_work(write=True) as uow:
            uow.reconcile_unknown(
                operation_id=envelope.operation_id,
                expected_status=ExternalOperationStatus.UNKNOWN,
                expected_fencing_version=lease.fencing_version + 1,
                target=ExternalOperationStatus.RETRYABLE_FAILURE,
                evidence_ref_hash="e" * 64,
                now=NOW + timedelta(seconds=3),
                audit_event=event,
            )
    current = repository.uow.operations[envelope.operation_id]
    assert current.status is ExternalOperationStatus.UNKNOWN
    assert current.fencing_version == unknown.fencing_version
    assert len(repository.uow.audit_events) == 3


def test_unknown_operation_is_not_in_due_queue():
    repository = InMemoryExternalOperationRepository()
    coordinator = ExternalOperationCoordinator(
        repository, clock=lambda: NOW, lease_duration=timedelta(seconds=1)
    )
    envelope = _envelope()
    coordinator.prepare(envelope, actor_ref_hash=None)
    coordinator.claim(envelope.operation_id, owner_id="worker", actor_ref_hash=None)
    repository.uow.operations[envelope.operation_id] = repository.uow.operations[
        envelope.operation_id
    ].__class__(
        envelope=envelope, status=ExternalOperationStatus.UNKNOWN,
        attempt_count=1, fencing_version=1, created_at=NOW, updated_at=NOW,
    )
    assert not repository.uow.list_due_operations(now=NOW)


def test_payment_and_product_locks_are_never_combined():
    repository = InMemoryExternalOperationRepository()
    coordinator = ExternalOperationCoordinator(repository, clock=lambda: NOW)
    payment = ExternalOperationEnvelope(
        operation_id=uuid4(), domain=ExternalOperationDomain.PAYMENT,
        operation_type="payment_action", provider="telegram",
        fingerprint=GenerationOperationFingerprint("a" * 64),
        created_at=NOW, user_id=77, generation_id=None,
    )
    coordinator.prepare(payment, actor_ref_hash=None)
    assert repository.uow.lock_events == [("payment", 77)]


def test_due_scan_is_bounded_and_deterministic():
    repository = InMemoryExternalOperationRepository()
    coordinator = ExternalOperationCoordinator(repository, clock=lambda: NOW)
    for _ in range(3):
        coordinator.prepare(_envelope(), actor_ref_hash=None)
    due = repository.uow.list_due_operations(now=NOW, limit=2)
    assert len(due) == 2
    assert due[0].created_at <= due[1].created_at
    assert [item.envelope.operation_id for item in due] == [
        item.envelope.operation_id for item in repository.uow.list_due_operations(now=NOW, limit=2)
    ]
