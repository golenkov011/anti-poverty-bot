from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest

from external_operation import ExternalOperationDomain, ExternalOperationStatus
from generation_models import GenerationContextMismatch
from external_operation_coordinator import ExternalOperationCoordinator

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


class _Uow:
    def __init__(self):
        self.calls = []
        self.record = None

    def __enter__(self):
        self.calls.append(("enter",))
        return self

    def __exit__(self, exc_type, exc, tb):
        self.calls.append(("exit", exc_type))
        return False

    def lock_product_context(self, context, *, allow_closing=False):
        self.calls.append(("product_lock", context, allow_closing))

    def lock_payment_scope(self, user_id):
        self.calls.append(("payment_lock", user_id))

    def get_operation(self, operation_id):
        self.calls.append(("get", operation_id))
        return self.record

    def insert_operation(self, record, *, audit_event):
        self.calls.append(("insert", record, audit_event))
        self.record = record
        return record


class _Repo:
    def __init__(self):
        self.uow = _Uow()

    def unit_of_work(self, *, write=False):
        assert write is True
        return self.uow


def _envelope(domain=ExternalOperationDomain.PRODUCT, user_id=42, generation_id=None):
    from external_operation import ExternalOperationEnvelope
    from generation_models import GenerationOperationFingerprint
    return ExternalOperationEnvelope(
        operation_id=uuid4(), domain=domain, operation_type="test_action",
        provider="telegram", fingerprint=GenerationOperationFingerprint("a" * 64),
        created_at=NOW, user_id=user_id,
        generation_id=(generation_id or uuid4()) if domain is ExternalOperationDomain.PRODUCT else None,
    )


def test_coordinator_requires_aware_clock():
    coordinator = ExternalOperationCoordinator(_Repo(), clock=lambda: datetime(2026, 12, 23))
    with pytest.raises(ValueError, match="timezone-aware"):
        coordinator.prepare(_envelope(), actor_ref_hash=None)


def test_product_prepare_requires_immutable_context():
    repo = _Repo()
    coordinator = ExternalOperationCoordinator(repo, clock=lambda: NOW)
    with pytest.raises(ValueError, match="UserDataContext"):
        coordinator.prepare(_envelope(), actor_ref_hash=None)


def test_product_prepare_rejects_mismatched_context_before_write():
    from generation_models import UserDataContext
    envelope = _envelope()
    context = UserDataContext(
        user_id=42, generation_id=uuid4(), generation_no=1,
        consent_version="v1", captured_at=NOW,
    )
    repo = _Repo()
    coordinator = ExternalOperationCoordinator(repo, clock=lambda: NOW)
    with pytest.raises(GenerationContextMismatch):
        coordinator.prepare(envelope, actor_ref_hash=None, context=context)
    assert not any(call[0] == "insert" for call in repo.uow.calls)


def test_payment_prepare_uses_only_payment_lock():
    envelope = _envelope(domain=ExternalOperationDomain.PAYMENT)
    repo = _Repo()
    coordinator = ExternalOperationCoordinator(repo, clock=lambda: NOW)
    coordinator.prepare(envelope, actor_ref_hash=None)
    names = [call[0] for call in repo.uow.calls]
    assert "payment_lock" in names
    assert "product_lock" not in names
    assert repo.uow.record.envelope.generation_id is None


def test_prepare_inserts_operation_and_audit_in_same_uow():
    envelope = _envelope(domain=ExternalOperationDomain.OPERATIONAL, user_id=None)
    repo = _Repo()
    coordinator = ExternalOperationCoordinator(repo, clock=lambda: NOW)
    record = coordinator.prepare(envelope, actor_ref_hash=None)
    insert = next(call for call in repo.uow.calls if call[0] == "insert")
    assert record.status is ExternalOperationStatus.PREPARED
    assert insert[2].resulting_status is ExternalOperationStatus.PREPARED
    assert repo.uow.calls[0][0] == "enter"
    assert repo.uow.calls[-1][0] == "exit"


def test_lease_duration_must_be_positive():
    with pytest.raises(ValueError, match="positive"):
        ExternalOperationCoordinator(
            _Repo(), clock=lambda: NOW, lease_duration=timedelta(0)
        )


def test_coordinator_uses_injected_id_factory():
    fixed = UUID("00000000-0000-0000-0000-000000000123")
    coordinator = ExternalOperationCoordinator(
        _Repo(), clock=lambda: NOW, id_factory=lambda: fixed
    )
    event = coordinator._audit(
        operation_id=uuid4(), domain=ExternalOperationDomain.OPERATIONAL,
        action_code="test", prior=None, resulting=ExternalOperationStatus.PREPARED,
        actor_ref_hash=None, created_at=NOW,
    )
    assert event.event_id == fixed



def test_scoped_operational_prepare_requires_context():
    envelope = _envelope(domain=ExternalOperationDomain.OPERATIONAL, user_id=42)
    repo = _Repo()
    coordinator = ExternalOperationCoordinator(repo, clock=lambda: NOW)
    with pytest.raises(ValueError, match="requires immutable"):
        coordinator.prepare(envelope, actor_ref_hash=None)
    assert not any(call[0] == "insert" for call in repo.uow.calls)


def test_close_saga_can_explicitly_allow_closing_generation():
    from generation_models import UserDataContext
    envelope = _envelope()
    context = UserDataContext(
        user_id=42, generation_id=envelope.generation_id,
        generation_no=1, consent_version="v1", captured_at=NOW,
    )
    repo = _Repo()
    coordinator = ExternalOperationCoordinator(repo, clock=lambda: NOW)
    coordinator.prepare(
        envelope, actor_ref_hash=None, context=context, allow_closing=True
    )
    lock = next(call for call in repo.uow.calls if call[0] == "product_lock")
    assert lock[2] is True
