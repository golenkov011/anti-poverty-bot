from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from generation_models import GenerationOperationFingerprint
from external_operation import (
    ExternalOperationDomain, ExternalOperationEnvelope,
    ExternalOperationIdentityConflict, ExternalOperationStatus,
    build_external_reference_digest,
)
from external_operation_repository import (
    ExternalOperationAuditEvent, ExternalOperationLease,
    ExternalOperationNotification, ExternalOperationUnitOfWork,
    validate_scan_limit,
)
from external_operation_contract_fakes import InMemoryExternalOperationRepository
from external_operation_coordinator import ExternalOperationCoordinator
from transaction_uow import PaymentTransactionCapability

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
KEY = b"repository-test-key-material-at-least-32-bytes"


def _payment_envelope(*, key_version="k1", key=KEY, fingerprint="a" * 64, workflow_id=None):
    digest = build_external_reference_digest(
        key=key, key_version=key_version, provider="test_provider",
        reference_kind="test_charge", provider_reference="synthetic-charge-42",
    )
    return ExternalOperationEnvelope(
        operation_id=uuid4(), domain=ExternalOperationDomain.PAYMENT,
        operation_type="subscription_charge", provider="test_provider",
        fingerprint=GenerationOperationFingerprint(fingerprint), created_at=NOW,
        user_id=42, generation_id=None, external_reference_hash=digest.value,
        reference_algorithm_version=digest.algorithm_version,
        reference_key_version=digest.key_version, workflow_id=workflow_id,
    )


def _coordinator(repo):
    return ExternalOperationCoordinator(
        repo, clock=lambda: NOW,
        lease_policy=lambda domain, operation_type: timedelta(seconds=30),
    )


class _PaymentLockOwner:
    def lock_payment_scope(self, user_id: int) -> None:
        self.locked_user_id = user_id


def _prepare_payment(repo, coordinator, envelope, **kwargs):
    payment_owner: PaymentTransactionCapability = _PaymentLockOwner()
    assert isinstance(payment_owner, PaymentTransactionCapability)
    payment_owner.lock_payment_scope(envelope.user_id)
    with repo.unit_of_work(write=True) as uow:
        return coordinator.prepare_in(uow, envelope, **kwargs)


def test_scan_limit_is_bounded():
    assert validate_scan_limit(100) == 100
    for invalid in (0, 501, True):
        with pytest.raises(ValueError):
            validate_scan_limit(invalid)


def test_repository_uow_does_not_expose_payment_lock_authority():
    methods = {
        name for name in dir(ExternalOperationUnitOfWork)
        if not name.startswith("_")
    }
    assert "lock_payment_scope" not in methods


def test_lease_requires_exact_identity_and_positive_fence():
    lease = ExternalOperationLease(
        operation_id=uuid4(), owner_id="worker-1", lease_token=uuid4(),
        fencing_version=1, expires_at=NOW,
    )
    assert lease.fencing_version == 1
    with pytest.raises(ValueError, match="positive"):
        ExternalOperationLease(
            operation_id=uuid4(), owner_id="worker-1", lease_token=uuid4(),
            fencing_version=0, expires_at=NOW,
        )


def test_lease_owner_is_bounded_and_nonempty():
    with pytest.raises(ValueError, match="owner_id"):
        ExternalOperationLease(
            operation_id=uuid4(), owner_id=" ", lease_token=uuid4(),
            fencing_version=1, expires_at=NOW,
        )


def test_audit_event_requires_redacted_hash_references():
    event = ExternalOperationAuditEvent(
        event_id=uuid4(), operation_id=uuid4(),
        domain=ExternalOperationDomain.PRODUCT,
        action_code="operation_reconciled",
        prior_status=ExternalOperationStatus.UNKNOWN,
        resulting_status=ExternalOperationStatus.SUCCEEDED,
        actor_ref_hash="a" * 64, evidence_ref_hash="b" * 64, created_at=NOW,
    )
    assert event.action_code == "operation_reconciled"
    with pytest.raises(ValueError, match="SHA-256"):
        ExternalOperationAuditEvent(
            event_id=uuid4(), operation_id=uuid4(),
            domain=ExternalOperationDomain.PRODUCT, action_code="review",
            prior_status=None, resulting_status=ExternalOperationStatus.NEEDS_REVIEW,
            actor_ref_hash="raw-user-id", evidence_ref_hash=None, created_at=NOW,
        )


def test_audit_event_status_types_are_checked():
    with pytest.raises(TypeError, match="resulting_status"):
        ExternalOperationAuditEvent(
            event_id=uuid4(), operation_id=uuid4(),
            domain=ExternalOperationDomain.PRODUCT, action_code="review",
            prior_status=None, resulting_status="succeeded",
            actor_ref_hash=None, evidence_ref_hash=None, created_at=NOW,
        )


def test_notification_uses_hash_and_template_not_raw_recipient():
    notification = ExternalOperationNotification(
        notification_id=uuid4(), operation_id=uuid4(),
        notification_kind="close_complete", recipient_ref_hash="c" * 64,
        template_key="privacy_close_done", created_at=NOW,
    )
    assert notification.template_key == "privacy_close_done"
    with pytest.raises(ValueError, match="SHA-256"):
        ExternalOperationNotification(
            notification_id=uuid4(), operation_id=uuid4(),
            notification_kind="close_complete", recipient_ref_hash="raw-recipient",
            template_key="privacy_close_done", created_at=NOW,
        )


def test_notification_cannot_be_both_delivered_and_unknown():
    with pytest.raises(ValueError, match="unknown delivery"):
        ExternalOperationNotification(
            notification_id=uuid4(), operation_id=uuid4(),
            notification_kind="close_complete", recipient_ref_hash="d" * 64,
            template_key="privacy_close_done", created_at=NOW,
            delivered_at=NOW, delivery_unknown=True,
        )


def test_datetime_fields_must_be_timezone_aware():
    with pytest.raises(ValueError, match="timezone-aware"):
        ExternalOperationLease(
            operation_id=uuid4(), owner_id="worker-1", lease_token=uuid4(),
            fencing_version=1, expires_at=datetime(2026, 12, 23, 12, 0),
        )


def test_notification_kind_and_template_are_bounded():
    with pytest.raises(ValueError, match="notification_kind"):
        ExternalOperationNotification(
            notification_id=uuid4(), operation_id=uuid4(),
            notification_kind="x" * 81, recipient_ref_hash="e" * 64,
            template_key="template", created_at=NOW,
        )


def test_prepare_or_get_is_idempotent_for_same_identity_and_fingerprint():
    repo = InMemoryExternalOperationRepository()
    coordinator = _coordinator(repo)
    first = _payment_envelope()
    created = _prepare_payment(repo, coordinator, 
        first, actor_ref_hash=None, identity_aliases=(first.canonical_identity,),
    )
    second = _payment_envelope()
    existing = _prepare_payment(repo, coordinator, 
        second, actor_ref_hash=None, identity_aliases=(second.canonical_identity,),
    )
    assert created.envelope.operation_id == existing.envelope.operation_id
    assert len(repo.uow.operations) == 1
    assert len(repo.uow.audit_events) == 1


def test_same_identity_with_different_fingerprint_conflicts():
    repo = InMemoryExternalOperationRepository()
    coordinator = _coordinator(repo)
    first = _payment_envelope()
    _prepare_payment(repo, coordinator, first, actor_ref_hash=None, identity_aliases=(first.canonical_identity,))
    different = _payment_envelope(fingerprint="b" * 64)
    with pytest.raises(ExternalOperationIdentityConflict):
        _prepare_payment(repo, coordinator, 
            different, actor_ref_hash=None,
            identity_aliases=(different.canonical_identity,),
        )


def test_dual_read_aliases_resolve_to_one_logical_operation():
    repo = InMemoryExternalOperationRepository()
    coordinator = _coordinator(repo)
    old = _payment_envelope(key_version="k1", key=KEY)
    new = _payment_envelope(key_version="k2", key=b"rotated-key-material-also-at-least-32-bytes")
    # Same logical provider reference but different HMAC key versions.
    created = _prepare_payment(repo, coordinator, 
        new, actor_ref_hash=None,
        identity_aliases=(old.canonical_identity, new.canonical_identity),
    )
    lookup_old = repo.uow.get_operation_by_identity(old.canonical_identity)
    lookup_new = repo.uow.get_operation_by_identity(new.canonical_identity)
    assert lookup_old.envelope.operation_id == created.envelope.operation_id
    assert lookup_new.envelope.operation_id == created.envelope.operation_id


def test_alias_cannot_be_remapped_to_another_operation():
    repo = InMemoryExternalOperationRepository()
    coordinator = _coordinator(repo)
    first = _payment_envelope()
    second = _payment_envelope(
        key_version="k2", key=b"rotated-key-material-also-at-least-32-bytes",
    )
    _prepare_payment(repo, coordinator, first, actor_ref_hash=None, identity_aliases=(first.canonical_identity,))
    _prepare_payment(repo, coordinator, second, actor_ref_hash=None, identity_aliases=(second.canonical_identity,))
    from external_operation_repository import ExternalOperationAuditEvent
    payment_owner: PaymentTransactionCapability = _PaymentLockOwner()
    payment_owner.lock_payment_scope(second.user_id)
    with pytest.raises(ExternalOperationIdentityConflict):
        repo.uow.register_identity_aliases(
            operation_id=second.operation_id,
            aliases=(first.canonical_identity,),
            audit_event=ExternalOperationAuditEvent(
                event_id=uuid4(), operation_id=second.operation_id,
                domain=ExternalOperationDomain.PAYMENT,
                action_code="operation_identity_aliases_registered",
                prior_status=ExternalOperationStatus.PREPARED,
                resulting_status=ExternalOperationStatus.PREPARED,
                actor_ref_hash=None, evidence_ref_hash=None, created_at=NOW,
            ),
        )


def test_workflow_correlation_is_not_rewritten():
    repo = InMemoryExternalOperationRepository()
    coordinator = _coordinator(repo)
    workflow = uuid4()
    first = _payment_envelope(workflow_id=workflow)
    _prepare_payment(repo, coordinator, first, actor_ref_hash=None, identity_aliases=(first.canonical_identity,))
    second = _payment_envelope(workflow_id=uuid4())
    with pytest.raises(ExternalOperationIdentityConflict):
        _prepare_payment(repo, coordinator, 
            second, actor_ref_hash=None, identity_aliases=(second.canonical_identity,),
        )
