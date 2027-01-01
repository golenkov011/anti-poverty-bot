"""Deterministic in-memory fake for the current ExternalOperation Protocol.

This fake validates pure/application contracts only. It does not establish
SQLite/PostgreSQL isolation, durable proof issuance, or multi-connection safety.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from uuid import UUID

from external_operation import (
    ExternalOperationIdentityConflict, ExternalOperationLeaseError,
    ExternalOperationRecord, ExternalOperationStatus, ExternalOperationIdentity,
    ClaimNotStartedProof, VerifiedExternalOperationEvidence,
    claim_external_operation, expire_running_external_operation,
    finish_external_operation, mark_external_operation_running,
    reconcile_external_operation, mark_external_operation_needs_review,
    release_expired_claimed_external_operation,
)
from external_operation_repository import (
    ExternalOperationAuditEvent, ExternalOperationLease,
    ExternalOperationNotification, ExternalOperationPrepareResult,
    validate_scan_limit,
)


class InMemoryExternalOperationUnitOfWork:
    def __init__(self):
        self.operations = {}
        self.audit_events = {}
        self.notifications = {}
        self.notification_keys = set()
        self.identity_aliases = {}
        self.lock_events = []
        self._snapshot = None

    def __enter__(self):
        self._snapshot = deepcopy((
            self.operations, self.audit_events, self.notifications,
            self.notification_keys, self.identity_aliases, self.lock_events,
        ))
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is not None and self._snapshot is not None:
            (
                self.operations, self.audit_events, self.notifications,
                self.notification_keys, self.identity_aliases, self.lock_events,
            ) = self._snapshot
        self._snapshot = None
        return False

    def lock_payment_scope(self, user_id: int):
        self.lock_events.append(("payment", user_id))

    def lock_product_context(self, context, *, allow_closing=False):
        self.lock_events.append(("product", context.user_id, context.generation_id, allow_closing))

    def get_operation(self, operation_id: UUID):
        return self.operations.get(operation_id)

    def get_operation_by_identity(self, identity: ExternalOperationIdentity):
        operation_id = self.identity_aliases.get(identity)
        return self.operations.get(operation_id) if operation_id else None

    @staticmethod
    def _check_audit(event, *, operation_id, domain, prior, resulting):
        if (
            event.operation_id != operation_id or event.domain is not domain
            or event.prior_status is not prior or event.resulting_status is not resulting
        ):
            raise ValueError("audit event does not match operation transition")

    def _append_audit(self, event):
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
        operation_id = record.envelope.operation_id
        existing = self.operations.get(operation_id)
        if existing is not None:
            if existing.envelope != record.envelope:
                raise ExternalOperationIdentityConflict("operation ID collision")
            return existing
        self.operations[operation_id] = record
        self._append_audit(audit_event)
        return record

    def insert_operation_if_absent(self, record, *, aliases, audit_event):
        existing_ids = {self.identity_aliases[a] for a in aliases if a in self.identity_aliases}
        if len(existing_ids) > 1:
            raise ExternalOperationIdentityConflict("aliases resolve to multiple operations")
        if existing_ids:
            existing = self.operations[next(iter(existing_ids))]
            if existing.envelope.fingerprint != record.envelope.fingerprint:
                raise ExternalOperationIdentityConflict("same identity has different fingerprint")
            old_workflow = existing.envelope.workflow_id
            new_workflow = record.envelope.workflow_id
            if new_workflow is not None and old_workflow != new_workflow:
                raise ExternalOperationIdentityConflict("workflow_id correlation mismatch")
            for alias in aliases:
                owner = self.identity_aliases.get(alias)
                if owner is not None and owner != existing.envelope.operation_id:
                    raise ExternalOperationIdentityConflict("identity alias collision")
                self.identity_aliases[alias] = existing.envelope.operation_id
            return ExternalOperationPrepareResult(existing, False)
        for alias in aliases:
            if alias in self.identity_aliases:
                raise ExternalOperationIdentityConflict("identity alias already belongs to another operation")
        self._check_audit(
            audit_event, operation_id=record.envelope.operation_id,
            domain=record.envelope.domain, prior=None, resulting=record.status,
        )
        self.operations[record.envelope.operation_id] = record
        for alias in aliases:
            self.identity_aliases[alias] = record.envelope.operation_id
        self._append_audit(audit_event)
        return ExternalOperationPrepareResult(record, True)

    def register_identity_aliases(self, *, operation_id, aliases, audit_event):
        current = self.operations.get(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        for alias in aliases:
            owner = self.identity_aliases.get(alias)
            if owner is not None and owner != operation_id:
                raise ExternalOperationIdentityConflict("identity alias cannot be remapped")
        self._check_audit(
            audit_event, operation_id=operation_id, domain=current.envelope.domain,
            prior=current.status, resulting=current.status,
        )
        for alias in aliases:
            self.identity_aliases[alias] = operation_id
        self._append_audit(audit_event)

    def claim_operation(
        self, *, operation_id, expected_status, expected_fencing_version,
        now, owner_id, lease_token, lease_expires_at, audit_event,
    ):
        current = self.operations[operation_id]
        if current.status is not expected_status or current.fencing_version != expected_fencing_version:
            raise ExternalOperationLeaseError("operation status/fencing CAS conflict")
        claimed = claim_external_operation(
            current, now=now, lease_token=lease_token,
            lease_expires_at=lease_expires_at, owner_id=owner_id,
        )
        self._check_audit(
            audit_event, operation_id=operation_id, domain=current.envelope.domain,
            prior=current.status, resulting=claimed.status,
        )
        lease = ExternalOperationLease(
            operation_id=operation_id, owner_id=owner_id, lease_token=lease_token,
            fencing_version=claimed.fencing_version, expires_at=lease_expires_at,
        )
        self.operations[operation_id] = claimed
        self._append_audit(audit_event)
        return claimed, lease

    def transition_operation(
        self, *, operation_id, expected_status, expected_lease_token,
        expected_fencing_version, target, now, audit_event,
    ):
        current = self.operations[operation_id]
        if current.status is not expected_status or current.fencing_version != expected_fencing_version:
            raise ExternalOperationLeaseError("operation status/fencing CAS conflict")
        if current.lease_token != expected_lease_token:
            raise ExternalOperationLeaseError("operation lease token CAS conflict")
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
            audit_event, operation_id=operation_id, domain=current.envelope.domain,
            prior=current.status, resulting=updated.status,
        )
        self.operations[operation_id] = updated
        self._append_audit(audit_event)
        return updated

    def release_expired_claimed_operation(
        self, *, operation_id, expected_lease_token, expected_fencing_version,
        proof: ClaimNotStartedProof, now, audit_event,
    ):
        current = self.operations[operation_id]
        if current.lease_token != expected_lease_token or current.fencing_version != expected_fencing_version:
            raise ExternalOperationLeaseError("claim release CAS conflict")
        updated = release_expired_claimed_external_operation(current, now=now, proof=proof)
        self._check_audit(
            audit_event, operation_id=operation_id, domain=current.envelope.domain,
            prior=current.status, resulting=updated.status,
        )
        self.operations[operation_id] = updated
        self._append_audit(audit_event)
        return updated

    def expire_running_operation(
        self, *, operation_id, expected_lease_token, expected_fencing_version,
        now, audit_event,
    ):
        current = self.operations[operation_id]
        updated = expire_running_external_operation(
            current, now=now, expected_lease_token=expected_lease_token,
            expected_fencing_version=expected_fencing_version,
        )
        self._check_audit(
            audit_event, operation_id=operation_id, domain=current.envelope.domain,
            prior=current.status, resulting=updated.status,
        )
        self.operations[operation_id] = updated
        self._append_audit(audit_event)
        return updated

    def mark_operation_needs_review(
        self, *, operation_id, expected_status, expected_fencing_version,
        now, audit_event,
    ):
        current = self.operations[operation_id]
        if current.status is not expected_status:
            raise ExternalOperationLeaseError("operation review status CAS conflict")
        updated = mark_external_operation_needs_review(
            current, now=now, expected_fencing_version=expected_fencing_version,
        )
        self._check_audit(
            audit_event, operation_id=operation_id, domain=current.envelope.domain,
            prior=current.status, resulting=updated.status,
        )
        self.operations[operation_id] = updated
        self._append_audit(audit_event)
        return updated

    def reconcile_unknown(
        self, *, operation_id, expected_status, expected_fencing_version,
        target, evidence: VerifiedExternalOperationEvidence, now, audit_event,
    ):
        current = self.operations[operation_id]
        if current.status is not expected_status or current.fencing_version != expected_fencing_version:
            raise ExternalOperationLeaseError("reconciliation status/fencing CAS conflict")
        updated = reconcile_external_operation(
            current, evidence=evidence, now=now,
            expected_fencing_version=expected_fencing_version,
        )
        if updated.status is not target:
            raise ValueError("requested target does not match verified evidence")
        self._check_audit(
            audit_event, operation_id=operation_id, domain=current.envelope.domain,
            prior=current.status, resulting=updated.status,
        )
        if audit_event.evidence_ref_hash != evidence.evidence_ref_hash:
            raise ValueError("audit evidence reference mismatch")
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
        return tuple(sorted(due, key=lambda item: (
            item.created_at, str(item.envelope.operation_id)
        ))[:limit])

    def list_unresolved_operations(self, *, domain=None, limit: int = 100):
        validate_scan_limit(limit)
        unresolved = [
            record for record in self.operations.values()
            if record.status not in {
                ExternalOperationStatus.SUCCEEDED, ExternalOperationStatus.CANCELLED,
            } and (domain is None or record.envelope.domain is domain)
        ]
        return tuple(sorted(unresolved, key=lambda item: (
            item.created_at, str(item.envelope.operation_id)
        ))[:limit])


class InMemoryExternalOperationRepository:
    def __init__(self):
        self.uow = InMemoryExternalOperationUnitOfWork()
        self.uow_open_count = 0

    def unit_of_work(self, *, write=False):
        self.uow_open_count += 1
        return self.uow

    def schema_ready(self):
        return True
