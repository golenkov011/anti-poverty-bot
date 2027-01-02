from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from external_operation import (
    ExternalOperationDomain, ExternalOperationEnvelope, ExternalOperationStatus,
    build_external_reference_digest, _issue_claim_not_started_proof,
)
from external_operation_coordinator import ExternalOperationCoordinator
from external_operation_contract_fakes import InMemoryExternalOperationRepository
from generation_models import GenerationContextMismatch, GenerationOperationFingerprint, UserDataContext

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
KEY = b"coordinator-test-key-material-at-least-32-bytes"


def _envelope(domain=ExternalOperationDomain.PRODUCT):
    values = dict(
        operation_id=uuid4(), domain=domain, operation_type="coordinator_test",
        provider="test_provider", fingerprint=GenerationOperationFingerprint("a" * 64),
        created_at=NOW, user_id=None if domain is ExternalOperationDomain.OPERATIONAL else 42,
        generation_id=uuid4() if domain is ExternalOperationDomain.PRODUCT else None,
    )
    if domain is ExternalOperationDomain.PAYMENT:
        digest = build_external_reference_digest(
            key=KEY, key_version="k1", provider="test_provider",
            reference_kind="test_charge", provider_reference="synthetic-payment-01",
        )
        values.update(
            external_reference_hash=digest.value,
            reference_algorithm_version=digest.algorithm_version,
            reference_key_version=digest.key_version,
        )
    return ExternalOperationEnvelope(**values)


def _context(envelope):
    return UserDataContext(
        user_id=envelope.user_id, generation_id=envelope.generation_id,
        generation_no=1, consent_version="test-v1", captured_at=NOW,
    )


def _coordinator(repo, *, clock=lambda: NOW, lease=timedelta(seconds=30)):
    return ExternalOperationCoordinator(
        repo, clock=clock,
        lease_policy=lambda domain, operation_type: lease,
    )


def test_coordinator_requires_aware_clock():
    repo = InMemoryExternalOperationRepository()
    coordinator = _coordinator(repo, clock=lambda: datetime(2026, 12, 23, 12, 0))
    with pytest.raises(ValueError, match="timezone-aware"):
        coordinator.prepare(_envelope(ExternalOperationDomain.OPERATIONAL), actor_ref_hash=None)


def test_coordinator_requires_explicit_lease_policy():
    with pytest.raises(TypeError, match="lease_policy"):
        ExternalOperationCoordinator(InMemoryExternalOperationRepository(), clock=lambda: NOW)


def test_product_prepare_requires_immutable_context():
    repo = InMemoryExternalOperationRepository()
    with pytest.raises(ValueError, match="UserDataContext"):
        _coordinator(repo).prepare(_envelope(), actor_ref_hash=None)


def test_product_prepare_rejects_mismatched_context_before_write():
    repo = InMemoryExternalOperationRepository()
    envelope = _envelope()
    wrong = UserDataContext(
        user_id=42, generation_id=uuid4(), generation_no=2,
        consent_version="test-v1", captured_at=NOW,
    )
    with pytest.raises(GenerationContextMismatch):
        _coordinator(repo).prepare(envelope, actor_ref_hash=None, context=wrong)
    assert not repo.uow.operations


def test_product_prepare_uses_exact_generation_context():
    repo = InMemoryExternalOperationRepository()
    envelope = _envelope()
    prepared = _coordinator(repo).prepare(
        envelope, actor_ref_hash=None, context=_context(envelope), allow_closing=True,
    )
    assert prepared.status is ExternalOperationStatus.PREPARED
    assert repo.uow.lock_events == [("product", 42, envelope.generation_id, True)]


def test_payment_prepare_requires_caller_owned_payment_capability_and_aliases():
    repo = InMemoryExternalOperationRepository()
    envelope = _envelope(ExternalOperationDomain.PAYMENT)
    coordinator = _coordinator(repo)

    class PaymentLockOwner:
        def __init__(self):
            self.locked_users = []

        def lock_payment_scope(self, user_id):
            self.locked_users.append(user_id)

    payment_owner = PaymentLockOwner()
    with pytest.raises(RuntimeError, match="caller-owned composed UoW"):
        coordinator.prepare(envelope, actor_ref_hash=None)

    with repo.unit_of_work(write=True) as uow:
        payment_owner.lock_payment_scope(envelope.user_id)
        with pytest.raises(ValueError, match="dual-read alias"):
            coordinator.prepare_in(uow, envelope, actor_ref_hash=None)
        prepared = coordinator.prepare_in(
            uow, envelope, actor_ref_hash=None,
            identity_aliases=(envelope.canonical_identity,),
        )

    assert prepared.envelope.generation_id is None
    assert payment_owner.locked_users == [42]
    assert repo.uow.lock_events == []
    with pytest.raises(RuntimeError, match="caller-owned composed UoW"):
        coordinator.claim(envelope.operation_id, owner_id="worker", actor_ref_hash=None)


def test_prepare_in_uses_caller_owned_uow_without_opening_nested_scope():
    repo = InMemoryExternalOperationRepository()
    coordinator = _coordinator(repo)
    envelope = _envelope(ExternalOperationDomain.OPERATIONAL)
    with repo.unit_of_work(write=True) as uow:
        opened = repo.uow_open_count
        result = coordinator.prepare_in(uow, envelope, actor_ref_hash=None)
        assert repo.uow_open_count == opened
    assert result.status is ExternalOperationStatus.PREPARED


def test_lease_policy_must_return_positive_timedelta():
    repo = InMemoryExternalOperationRepository()
    envelope = _envelope(ExternalOperationDomain.OPERATIONAL)
    coordinator = _coordinator(repo, lease=timedelta(0))
    coordinator.prepare(envelope, actor_ref_hash=None)
    with pytest.raises(ValueError, match="positive timedelta"):
        coordinator.claim(
            envelope.operation_id, owner_id="worker", actor_ref_hash=None,
        )


def test_prepare_claim_run_finish_are_audited():
    repo = InMemoryExternalOperationRepository()
    coordinator = _coordinator(repo)
    envelope = _envelope(ExternalOperationDomain.OPERATIONAL)
    coordinator.prepare(envelope, actor_ref_hash=None)
    claimed, lease = coordinator.claim(
        envelope.operation_id, owner_id="worker", actor_ref_hash=None,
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
    assert claimed.status is ExternalOperationStatus.CLAIMED
    assert running.status is ExternalOperationStatus.RUNNING
    assert finished.status is ExternalOperationStatus.SUCCEEDED
    assert len(repo.uow.audit_events) == 4


def test_expired_claimed_requires_proof_and_releases_only_with_proof():
    repo = InMemoryExternalOperationRepository()
    now = [NOW]
    coordinator = _coordinator(repo, clock=lambda: now[0], lease=timedelta(seconds=1))
    envelope = _envelope(ExternalOperationDomain.OPERATIONAL)
    coordinator.prepare(envelope, actor_ref_hash=None)
    claimed, lease = coordinator.claim(
        envelope.operation_id, owner_id="worker", actor_ref_hash=None,
    )
    now[0] = NOW + timedelta(seconds=2)
    proof = _issue_claim_not_started_proof(
        operation_id=envelope.operation_id, lease_token=lease.lease_token,
        fencing_version=lease.fencing_version, proof_ref_hash="f" * 64,
        issued_at=now[0],
    )
    released = coordinator.expire_claimed_in(
        repo.uow, envelope.operation_id, proof=proof, actor_ref_hash=None,
    )
    assert released.status is ExternalOperationStatus.RETRYABLE_FAILURE
    assert released.fencing_version == claimed.fencing_version + 1


def test_expired_running_becomes_unknown():
    repo = InMemoryExternalOperationRepository()
    now = [NOW]
    coordinator = _coordinator(repo, clock=lambda: now[0], lease=timedelta(seconds=1))
    envelope = _envelope(ExternalOperationDomain.OPERATIONAL)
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


def test_canceled_target_state_moves_running_operation_to_needs_review():
    repo = InMemoryExternalOperationRepository()
    coordinator = _coordinator(repo)
    envelope = _envelope(ExternalOperationDomain.OPERATIONAL)
    coordinator.prepare(envelope, actor_ref_hash=None)
    _, lease = coordinator.claim(
        envelope.operation_id, owner_id="worker", actor_ref_hash=None,
    )
    coordinator.mark_running(
        envelope.operation_id, lease_token=lease.lease_token,
        fencing_version=lease.fencing_version, actor_ref_hash=None,
    )

    with repo.unit_of_work(write=True) as uow:
        reviewed = coordinator.mark_needs_review_in(
            uow, envelope.operation_id, actor_ref_hash=None,
            evidence_ref_hash="e" * 64,
        )

    assert reviewed.status is ExternalOperationStatus.NEEDS_REVIEW
    assert reviewed.fencing_version == lease.fencing_version + 1
    assert reviewed.lease_token is None
    audit = list(repo.uow.audit_events.values())[-1]
    assert audit.action_code == "operation_target_state_confirmed_cause_unverified"
    assert audit.resulting_status is ExternalOperationStatus.NEEDS_REVIEW


def test_canceled_target_state_moves_unknown_operation_to_needs_review():
    repo = InMemoryExternalOperationRepository()
    now = [NOW]
    coordinator = _coordinator(repo, clock=lambda: now[0], lease=timedelta(seconds=1))
    envelope = _envelope(ExternalOperationDomain.OPERATIONAL)
    coordinator.prepare(envelope, actor_ref_hash=None)
    _, lease = coordinator.claim(
        envelope.operation_id, owner_id="worker", actor_ref_hash=None,
    )
    coordinator.mark_running(
        envelope.operation_id, lease_token=lease.lease_token,
        fencing_version=lease.fencing_version, actor_ref_hash=None,
    )
    now[0] = NOW + timedelta(seconds=2)
    unknown = coordinator.expire_lease(envelope.operation_id, actor_ref_hash=None)
    assert unknown.status is ExternalOperationStatus.UNKNOWN

    with repo.unit_of_work(write=True) as uow:
        reviewed = coordinator.mark_needs_review_in(
            uow, envelope.operation_id, actor_ref_hash=None,
            evidence_ref_hash="f" * 64,
        )

    assert reviewed.status is ExternalOperationStatus.NEEDS_REVIEW
    assert reviewed.fencing_version == unknown.fencing_version + 1
    assert reviewed.lease_token is None


def test_mark_needs_review_is_idempotent_for_already_reviewed_operation():
    repo = InMemoryExternalOperationRepository()
    coordinator = _coordinator(repo)
    envelope = _envelope(ExternalOperationDomain.OPERATIONAL)
    coordinator.prepare(envelope, actor_ref_hash=None)
    _, lease = coordinator.claim(
        envelope.operation_id, owner_id="worker", actor_ref_hash=None,
    )
    coordinator.mark_running(
        envelope.operation_id, lease_token=lease.lease_token,
        fencing_version=lease.fencing_version, actor_ref_hash=None,
    )
    with repo.unit_of_work(write=True) as uow:
        first = coordinator.mark_needs_review_in(
            uow, envelope.operation_id, actor_ref_hash=None,
        )
        audit_count = len(repo.uow.audit_events)
        second = coordinator.mark_needs_review_in(
            uow, envelope.operation_id, actor_ref_hash=None,
        )
    assert first == second
    assert len(repo.uow.audit_events) == audit_count


def test_reminder_prepare_requires_a_fence_first_reminder_capability():
    from external_operation import REMINDER_SEND_OPERATION_TYPE
    from transaction_uow import ReminderExternalOperationCapability

    repo = InMemoryExternalOperationRepository()
    coordinator = _coordinator(repo)
    envelope = ExternalOperationEnvelope(
        operation_id=uuid4(),
        domain=ExternalOperationDomain.OPERATIONAL,
        operation_type=REMINDER_SEND_OPERATION_TYPE,
        provider="telegram",
        fingerprint=GenerationOperationFingerprint("b" * 64),
        created_at=NOW,
        user_id=42,
        generation_id=None,
    )

    class ReminderScopedUow(ReminderExternalOperationCapability):
        def __init__(self, delegate):
            self.delegate = delegate
            self.locked_users = []

        def assert_reminder_fence_locked(self, user_id):
            self.locked_users.append(user_id)
            assert user_id == 42

        def __getattribute__(self, name):
            if name in {"delegate", "locked_users", "assert_reminder_fence_locked"}:
                return object.__getattribute__(self, name)
            delegate = object.__getattribute__(self, "delegate")
            try:
                return getattr(delegate, name)
            except AttributeError:
                return object.__getattribute__(self, name)

    with repo.unit_of_work(write=True) as base_uow:
        reminder_uow = ReminderScopedUow(base_uow)
        assert isinstance(reminder_uow, ReminderExternalOperationCapability)
        prepared = coordinator.prepare_in(
            reminder_uow, envelope, actor_ref_hash=None
        )

    assert prepared.status is ExternalOperationStatus.PREPARED
    assert reminder_uow.locked_users == [42]
    assert repo.uow.operations[envelope.operation_id].envelope.generation_id is None


def test_reminder_prepare_rejects_generic_operational_uow_without_fence_capability():
    from external_operation import REMINDER_SEND_OPERATION_TYPE

    repo = InMemoryExternalOperationRepository()
    coordinator = _coordinator(repo)
    envelope = ExternalOperationEnvelope(
        operation_id=uuid4(),
        domain=ExternalOperationDomain.OPERATIONAL,
        operation_type=REMINDER_SEND_OPERATION_TYPE,
        provider="telegram",
        fingerprint=GenerationOperationFingerprint("c" * 64),
        created_at=NOW,
        user_id=42,
        generation_id=None,
    )

    with repo.unit_of_work(write=True) as uow:
        with pytest.raises(TypeError, match="ReminderExternalOperationCapability"):
            coordinator.prepare_in(uow, envelope, actor_ref_hash=None)

    assert not repo.uow.operations


def test_reminder_standalone_prepare_is_rejected_before_opening_repository_uow():
    from external_operation import REMINDER_SEND_OPERATION_TYPE

    repo = InMemoryExternalOperationRepository()
    envelope = ExternalOperationEnvelope(
        operation_id=uuid4(),
        domain=ExternalOperationDomain.OPERATIONAL,
        operation_type=REMINDER_SEND_OPERATION_TYPE,
        provider="telegram",
        fingerprint=GenerationOperationFingerprint("d" * 64),
        created_at=NOW,
        user_id=42,
        generation_id=None,
    )

    with pytest.raises(RuntimeError, match="caller-owned ReminderDispatch UoW"):
        _coordinator(repo).prepare(envelope, actor_ref_hash=None)

    assert repo.uow_open_count == 0
