from datetime import datetime, timezone
from uuid import uuid4

import pytest

from external_operation import ExternalOperationDomain, ExternalOperationStatus
from external_operation_repository import (
    ExternalOperationAuditEvent,
    ExternalOperationLease,
    ExternalOperationNotification,
    validate_scan_limit,
)

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


def test_scan_limit_is_bounded():
    assert validate_scan_limit(100) == 100
    with pytest.raises(ValueError):
        validate_scan_limit(0)
    with pytest.raises(ValueError):
        validate_scan_limit(501)
    with pytest.raises(ValueError):
        validate_scan_limit(True)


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
        actor_ref_hash="a" * 64, evidence_ref_hash="b" * 64,
        created_at=NOW,
    )
    assert event.action_code == "operation_reconciled"
    with pytest.raises(ValueError, match="SHA-256"):
        ExternalOperationAuditEvent(
            event_id=uuid4(), operation_id=uuid4(),
            domain=ExternalOperationDomain.PRODUCT,
            action_code="review", prior_status=None,
            resulting_status=ExternalOperationStatus.NEEDS_REVIEW,
            actor_ref_hash="raw-user-id", evidence_ref_hash=None,
            created_at=NOW,
        )


def test_audit_event_status_types_are_checked():
    with pytest.raises(TypeError, match="resulting_status"):
        ExternalOperationAuditEvent(
            event_id=uuid4(), operation_id=uuid4(),
            domain=ExternalOperationDomain.PRODUCT,
            action_code="review", prior_status=None,
            resulting_status="succeeded", actor_ref_hash=None,
            evidence_ref_hash=None, created_at=NOW,
        )


def test_notification_uses_hash_and_template_not_raw_recipient():
    notification = ExternalOperationNotification(
        notification_id=uuid4(), operation_id=uuid4(),
        notification_kind="close_complete",
        recipient_ref_hash="c" * 64, template_key="privacy_close_done",
        created_at=NOW,
    )
    assert notification.template_key == "privacy_close_done"
    with pytest.raises(ValueError, match="SHA-256"):
        ExternalOperationNotification(
            notification_id=uuid4(), operation_id=uuid4(),
            notification_kind="close_complete",
            recipient_ref_hash="telegram-user-id",
            template_key="privacy_close_done", created_at=NOW,
        )


def test_notification_cannot_be_both_delivered_and_unknown():
    with pytest.raises(ValueError, match="unknown delivery"):
        ExternalOperationNotification(
            notification_id=uuid4(), operation_id=uuid4(),
            notification_kind="close_complete",
            recipient_ref_hash="d" * 64, template_key="privacy_close_done",
            created_at=NOW, delivered_at=NOW, delivery_unknown=True,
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
            notification_kind="x" * 81,
            recipient_ref_hash="e" * 64, template_key="template",
            created_at=NOW,
        )
