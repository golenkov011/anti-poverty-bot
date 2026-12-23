"""Deterministic in-memory fake for external-operation contract tests.

This fake validates application-level semantics only. It is not evidence of
SQLite/PostgreSQL transaction isolation or multi-connection concurrency.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from uuid import UUID

from external_operation import (
    ExternalOperationLeaseError,
    ExternalOperationDomain,
    ExternalOperationRecord,
    ExternalOperationStatus,
    claim_external_operation,
    expire_external_operation_lease,
    finish_external_operation,
    mark_external_operation_running,
    reconcile_external_operation,
)
from external_operation_repository import (
    ExternalOperationAuditEvent,
    ExternalOperationLease,
    ExternalOperationNotification,
    validate_scan_limit,
)


class InMemoryExternalOperationUnitOfWork:
    def __init__(self):
        self.operations: dict[UUID, ExternalOperationRecord] = {}
        self.audit_events: dict[UUID, ExternalOperationAuditEvent] = {}
        self.notifications: dict[UUID, ExternalOperationNotification] = {}
        self.notification_keys: set[tuple[UUID, str]] = set()
        self.lock_events: list[tuple] = []
        self._snapshot = None

    def __enter__(self):
        self._snapshot = deepcopy((
            self.operations, self.audit_events, self.notifications,
            self.notification_keys, self.lock_events,
        ))
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is not None and self._snapshot is not None:
            (
                self.operations, self.audit_events, self.notifications,
                self.notification_keys, self.lock_events,
            ) = self._snapshot
        self._snapshot = None
        return False

    def lock_product_context(self, context, *, allow_closing=False):
        self.lock_events.append(("product", context.user_id, context.generation_id, allow_closing))

    def lock_payment_scope(self, user_id: int):
        self.lock_events.append(("payment", user_id))

    def get_operation(self, operation_id: UUID):
        return self.operations.get(operation_id)

    @staticmethod
    def _check_audit(
        event: ExternalOperationAuditEvent,
        *,
        operation_id: UUID,
        domain: ExternalOperationDomain,
        prior: ExternalOperationStatus | None,
        resulting: ExternalOperationStatus,
    ) -> None:
        if (
            event.operation_id != operation_id
            or event.domain is not domain
            or event.prior_status is not prior
            or event.resulting_status is not resulting
        ):
            raise ValueError("audit event does not match operation transition")

    def _append_audit(self, event: ExternalOperationAuditEvent):
        existing = self.audit_events.get(event.event_id)
        if existing is not None and existing != event:
            raise ValueError("audit event ID collision")
        self.audit_events[event.event_id] = event
        return event

    def insert_operation(self, record: ExternalOperationRecord, *, audit_event):
        self._check_audit(
            audit_event, operation_id=record.envelope.operation_id,
            domain=record.envelope.domain, prior=None, resulting=record.status,
        )
        existing = self.operations.get(record.envelope.operation_id)
        if existing is not None:
            if existing.envelope != record.envelope:
                raise ValueError("operation identity conflict")
            self._append_audit(audit_event)
            return existing
        self.operations[record.envelope.operation_id] = record
        self._append_audit(audit_event)
        return record

    def claim_operation(
        self, *, operation_id, expected_status, expected_fencing_version,
        now, owner_id, lease_token, lease_expires_at, audit_event
    ):
        current = self.operations[operation_id]
        if current.status is not expected_status:
            raise ExternalOperationLeaseError("operation status CAS conflict")
        if current.fencing_version != expected_fencing_version:
            raise ExternalOperationLeaseError("operation fencing version CAS conflict")
        claimed = claim_external_operation(
            current, now=now, lease_token=lease_token,
            lease_expires_at=lease_expires_at, owner_id=owner_id,
        )
        if claimed.lease_owner != owner_id:
            raise ValueError("persisted lease owner mismatch")
        self._check_audit(
            audit_event, operation_id=operation_id,
            domain=current.envelope.domain, prior=current.status,
            resulting=claimed.status,
        )
        lease = ExternalOperationLease(
            operation_id=operation_id, owner_id=owner_id,
            lease_token=lease_token, fencing_version=claimed.fencing_version,
            expires_at=lease_expires_at,
        )
        self.operations[operation_id] = claimed
        self._append_audit(audit_event)
        return claimed, lease

    def transition_operation(
        self, *, operation_id, expected_status, expected_lease_token,
        expected_fencing_version, target, now, audit_event,
    ):
        current = self.operations[operation_id]
        if current.status is not expected_status:
            raise ExternalOperationLeaseError("operation status CAS conflict")
        if target is ExternalOperationStatus.RUNNING:
            updated = mark_external_operation_running(
                current, now=now, lease_token=expected_lease_token,
                fencing_version=expected_fencing_version,
            )
        else:
            updated = finish_external_operation(
                current, target=target, now=now,
                lease_token=expected_lease_token,
                fencing_version=expected_fencing_version,
            )
        self._check_audit(
            audit_event, operation_id=operation_id,
            domain=current.envelope.domain, prior=current.status,
            resulting=updated.status,
        )
        self.operations[operation_id] = updated
        self._append_audit(audit_event)
        return updated

    def expire_operation_lease(
        self, *, operation_id, expected_status, expected_lease_token,
        expected_fencing_version, now, audit_event,
    ):
        current = self.operations[operation_id]
        if current.status is not expected_status:
            raise ExternalOperationLeaseError("operation status CAS conflict")
        updated = expire_external_operation_lease(
            current, now=now, expected_lease_token=expected_lease_token,
            expected_fencing_version=expected_fencing_version,
        )
        self._check_audit(
            audit_event, operation_id=operation_id,
            domain=current.envelope.domain, prior=current.status,
            resulting=updated.status,
        )
        self.operations[operation_id] = updated
        self._append_audit(audit_event)
        return updated

    def reconcile_unknown(
        self, *, operation_id, expected_status, target,
        evidence_ref_hash, expected_fencing_version, now, audit_event,
    ):
        current = self.operations[operation_id]
        if current.status is not expected_status:
            raise ExternalOperationLeaseError("operation status CAS conflict")
        if current.fencing_version != expected_fencing_version:
            raise ExternalOperationLeaseError("operation fencing version CAS conflict")
        if audit_event.evidence_ref_hash != evidence_ref_hash:
            raise ValueError("audit evidence reference mismatch")
        updated = reconcile_external_operation(
            current, target=target, now=now, evidence_verified=True,
            expected_fencing_version=expected_fencing_version,
        )
        self._check_audit(
            audit_event, operation_id=operation_id,
            domain=current.envelope.domain, prior=current.status,
            resulting=updated.status,
        )
        self.operations[operation_id] = updated
        self._append_audit(audit_event)
        return updated

    def append_audit_event(self, event):
        return self._append_audit(event)

    def enqueue_notification(self, notification: ExternalOperationNotification):
        key = (notification.operation_id, notification.notification_kind)
        if key in self.notification_keys:
            existing = next(
                item for item in self.notifications.values()
                if (item.operation_id, item.notification_kind) == key
            )
            if existing != notification:
                raise ValueError("notification idempotency conflict")
            return existing
        self.notification_keys.add(key)
        self.notifications[notification.notification_id] = notification
        return notification

    def list_due_operations(self, *, now: datetime, limit: int = 100):
        validate_scan_limit(limit)
        due = [
            record for record in self.operations.values()
            if record.status in {
                ExternalOperationStatus.PREPARED,
                ExternalOperationStatus.RETRYABLE_FAILURE,
            } and record.updated_at <= now
        ]
        return tuple(sorted(due, key=lambda item: (item.created_at, str(item.envelope.operation_id)))[:limit])

    def list_unresolved_operations(self, *, domain=None, limit: int = 100):
        validate_scan_limit(limit)
        unresolved = [
            record for record in self.operations.values()
            if record.status not in {
                ExternalOperationStatus.SUCCEEDED,
                ExternalOperationStatus.CANCELLED,
            } and (domain is None or record.envelope.domain is domain)
        ]
        return tuple(sorted(unresolved, key=lambda item: (item.created_at, str(item.envelope.operation_id)))[:limit])


class InMemoryExternalOperationRepository:
    def __init__(self):
        self.uow = InMemoryExternalOperationUnitOfWork()

    def unit_of_work(self, *, write=False):
        return self.uow

    def schema_ready(self):
        return True
