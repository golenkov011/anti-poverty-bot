"""Application coordinator for durable external operations.

The coordinator owns transaction boundaries and domain fences only. It never
performs network I/O; providers/workers must call them after UoW exit.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable
from uuid import UUID, uuid4

from external_operation import (
    ExternalOperationDomain,
    ExternalOperationEnvelope,
    ExternalOperationRecord,
    ExternalOperationStatus,
    claim_external_operation,
    expire_external_operation_lease,
    finish_external_operation,
    mark_external_operation_running,
    new_external_operation,
    reconcile_external_operation,
    validate_product_operation_context,
)
from external_operation_repository import (
    ExternalOperationAuditEvent,
    ExternalOperationRepository,
)
from generation_models import UserDataContext


Clock = Callable[[], datetime]
IdFactory = Callable[[], UUID]


class ExternalOperationCoordinator:
    """Coordinates persistence, domain locks, leases and append-only audit."""

    def __init__(
        self,
        repository: ExternalOperationRepository,
        *,
        clock: Clock,
        id_factory: IdFactory = uuid4,
        lease_duration: timedelta = timedelta(minutes=2),
    ) -> None:
        if lease_duration <= timedelta(0):
            raise ValueError("lease_duration must be positive")
        self._repository = repository
        self._clock = clock
        self._id_factory = id_factory
        self._lease_duration = lease_duration

    def _now(self) -> datetime:
        value = self._clock()
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("clock must return a timezone-aware datetime")
        return value

    def _audit(
        self,
        *,
        operation_id: UUID,
        domain: ExternalOperationDomain,
        action_code: str,
        prior: ExternalOperationStatus | None,
        resulting: ExternalOperationStatus,
        actor_ref_hash: str | None,
        evidence_ref_hash: str | None = None,
        created_at: datetime,
    ) -> ExternalOperationAuditEvent:
        return ExternalOperationAuditEvent(
            event_id=self._id_factory(),
            operation_id=operation_id,
            domain=domain,
            action_code=action_code,
            prior_status=prior,
            resulting_status=resulting,
            actor_ref_hash=actor_ref_hash,
            evidence_ref_hash=evidence_ref_hash,
            created_at=created_at,
        )

    @staticmethod
    def _lock_scope(
        uow, envelope: ExternalOperationEnvelope,
        context: UserDataContext | None, *, allow_closing: bool = False,
    ) -> None:
        if envelope.domain is ExternalOperationDomain.PRODUCT:
            if context is None:
                raise ValueError("PRODUCT operation requires immutable UserDataContext")
            validate_product_operation_context(envelope, context)
            uow.lock_product_context(context, allow_closing=allow_closing)
        elif envelope.domain is ExternalOperationDomain.PAYMENT:
            if context is not None:
                raise ValueError("PAYMENT operation must not receive product generation context")
            uow.lock_payment_scope(envelope.user_id)
        elif envelope.user_id is not None:
            if context is None:
                raise ValueError("scoped OPERATIONAL operation requires immutable UserDataContext")
            if envelope.user_id != context.user_id or envelope.generation_id != context.generation_id:
                raise ValueError("OPERATIONAL context does not match operation scope")
            uow.lock_product_context(context, allow_closing=allow_closing)
        elif context is not None:
            raise ValueError("global OPERATIONAL operation must not receive product context")

    def prepare(
        self,
        envelope: ExternalOperationEnvelope,
        *,
        actor_ref_hash: str | None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ) -> ExternalOperationRecord:
        now = self._now()
        if envelope.created_at > now:
            raise ValueError("operation created_at cannot be in the future")
        record = new_external_operation(envelope)
        audit = self._audit(
            operation_id=envelope.operation_id,
            domain=envelope.domain,
            action_code="operation_prepared",
            prior=None,
            resulting=ExternalOperationStatus.PREPARED,
            actor_ref_hash=actor_ref_hash,
            created_at=now,
        )
        with self._repository.unit_of_work(write=True) as uow:
            self._lock_scope(uow, envelope, context, allow_closing=allow_closing)
            return uow.insert_operation(record, audit_event=audit)

    def claim(
        self,
        operation_id: UUID,
        *,
        owner_id: str,
        actor_ref_hash: str | None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ):
        now = self._now()
        lease_token = self._id_factory()
        expires = now + self._lease_duration
        with self._repository.unit_of_work(write=True) as uow:
            current = uow.get_operation(operation_id)
            if current is None:
                raise LookupError("external operation not found")
            self._lock_scope(uow, current.envelope, context, allow_closing=allow_closing)
            expected_status = current.status
            expected_fencing_version = current.fencing_version
            predicted = claim_external_operation(
                current, now=now, lease_token=lease_token, lease_expires_at=expires,
                owner_id=owner_id,
            )
            audit = self._audit(
                operation_id=operation_id,
                domain=current.envelope.domain,
                action_code="operation_claimed",
                prior=current.status,
                resulting=predicted.status,
                actor_ref_hash=actor_ref_hash,
                created_at=now,
            )
            return uow.claim_operation(
                operation_id=operation_id,
                expected_status=expected_status,
                expected_fencing_version=expected_fencing_version,
                now=now,
                owner_id=owner_id,
                lease_token=lease_token,
                lease_expires_at=expires,
                audit_event=audit,
            )

    def mark_running(
        self,
        operation_id: UUID,
        *,
        lease_token: UUID,
        fencing_version: int,
        actor_ref_hash: str | None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ) -> ExternalOperationRecord:
        now = self._now()
        with self._repository.unit_of_work(write=True) as uow:
            current = uow.get_operation(operation_id)
            if current is None:
                raise LookupError("external operation not found")
            self._lock_scope(uow, current.envelope, context, allow_closing=allow_closing)
            predicted = mark_external_operation_running(
                current, now=now, lease_token=lease_token,
                fencing_version=fencing_version,
            )
            audit = self._audit(
                operation_id=operation_id, domain=current.envelope.domain,
                action_code="operation_running", prior=current.status,
                resulting=predicted.status, actor_ref_hash=actor_ref_hash,
                created_at=now,
            )
            return uow.transition_operation(
                operation_id=operation_id, expected_status=current.status,
                expected_lease_token=lease_token,
                expected_fencing_version=fencing_version,
                target=predicted.status, now=now, audit_event=audit,
            )

    def finish(
        self,
        operation_id: UUID,
        *,
        target: ExternalOperationStatus,
        lease_token: UUID,
        fencing_version: int,
        actor_ref_hash: str | None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ) -> ExternalOperationRecord:
        now = self._now()
        with self._repository.unit_of_work(write=True) as uow:
            current = uow.get_operation(operation_id)
            if current is None:
                raise LookupError("external operation not found")
            self._lock_scope(uow, current.envelope, context, allow_closing=allow_closing)
            predicted = finish_external_operation(
                current, target=target, now=now, lease_token=lease_token,
                fencing_version=fencing_version,
            )
            audit = self._audit(
                operation_id=operation_id, domain=current.envelope.domain,
                action_code=f"operation_{target.value}", prior=current.status,
                resulting=predicted.status, actor_ref_hash=actor_ref_hash,
                created_at=now,
            )
            return uow.transition_operation(
                operation_id=operation_id, expected_status=current.status,
                expected_lease_token=lease_token,
                expected_fencing_version=fencing_version,
                target=predicted.status, now=now, audit_event=audit,
            )

    def expire_lease(
        self,
        operation_id: UUID,
        *,
        actor_ref_hash: str | None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ) -> ExternalOperationRecord:
        now = self._now()
        with self._repository.unit_of_work(write=True) as uow:
            current = uow.get_operation(operation_id)
            if current is None:
                raise LookupError("external operation not found")
            self._lock_scope(uow, current.envelope, context, allow_closing=allow_closing)
            if current.lease_token is None:
                raise ValueError("operation has no active lease token")
            expected_status = current.status
            expected_token = current.lease_token
            expected_fencing_version = current.fencing_version
            predicted = expire_external_operation_lease(
                current, now=now, expected_lease_token=expected_token,
                expected_fencing_version=expected_fencing_version,
            )
            audit = self._audit(
                operation_id=operation_id, domain=current.envelope.domain,
                action_code="operation_lease_expired_unknown",
                prior=current.status, resulting=predicted.status,
                actor_ref_hash=actor_ref_hash, created_at=now,
            )
            return uow.expire_operation_lease(
                operation_id=operation_id, expected_status=expected_status,
                expected_lease_token=expected_token,
                expected_fencing_version=expected_fencing_version,
                now=now, audit_event=audit,
            )

    def reconcile(
        self,
        operation_id: UUID,
        *,
        target: ExternalOperationStatus,
        evidence_verified: bool,
        evidence_ref_hash: str,
        actor_ref_hash: str | None,
        context: UserDataContext | None = None,
        allow_closing: bool = False,
    ) -> ExternalOperationRecord:
        now = self._now()
        with self._repository.unit_of_work(write=True) as uow:
            current = uow.get_operation(operation_id)
            if current is None:
                raise LookupError("external operation not found")
            self._lock_scope(uow, current.envelope, context, allow_closing=allow_closing)
            expected_status = current.status
            expected_fencing_version = current.fencing_version
            predicted = reconcile_external_operation(
                current, target=target, now=now,
                evidence_verified=evidence_verified,
                expected_fencing_version=expected_fencing_version,
            )
            audit = self._audit(
                operation_id=operation_id, domain=current.envelope.domain,
                action_code="operation_reconciled", prior=current.status,
                resulting=predicted.status, actor_ref_hash=actor_ref_hash,
                evidence_ref_hash=evidence_ref_hash, created_at=now,
            )
            return uow.reconcile_unknown(
                operation_id=operation_id, expected_status=expected_status,
                expected_fencing_version=expected_fencing_version,
                target=predicted.status, evidence_ref_hash=evidence_ref_hash,
                now=now, audit_event=audit,
            )
