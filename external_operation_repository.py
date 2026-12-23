"""Backend-neutral persistence contracts for external side-effect operations.

No SQL, driver, network, provider, Telegram or filesystem effects belong here.
Every claim/CAS/audit/outbox mutation must occur in one caller-owned UoW.
"""
from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

from generation_models import UserDataContext

from external_operation import (
    ClaimNotStartedProof,
    ExternalOperationDomain,
    ExternalOperationIdentity,
    ExternalOperationIdentityConflict,
    ExternalOperationRecord,
    ExternalOperationStatus,
    VerifiedExternalOperationEvidence,
)


def _aware(value: datetime, field: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{field} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")


def validate_scan_limit(limit: int) -> int:
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("limit must be an integer between 1 and 500")
    return limit


@dataclass(frozen=True, slots=True)
class ExternalOperationLease:
    operation_id: UUID
    owner_id: str
    lease_token: UUID
    fencing_version: int
    expires_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, UUID):
            raise TypeError("operation_id must be a UUID")
        if not isinstance(self.lease_token, UUID):
            raise TypeError("lease_token must be a UUID")
        if not isinstance(self.owner_id, str) or not self.owner_id.strip():
            raise ValueError("owner_id must be non-empty")
        if len(self.owner_id) > 128:
            raise ValueError("owner_id exceeds maximum length")
        if type(self.fencing_version) is not int or self.fencing_version < 1:
            raise ValueError("fencing_version must be a positive integer")
        _aware(self.expires_at, "expires_at")


@dataclass(frozen=True, slots=True)
class ExternalOperationAuditEvent:
    event_id: UUID
    operation_id: UUID
    domain: ExternalOperationDomain
    action_code: str
    prior_status: ExternalOperationStatus | None
    resulting_status: ExternalOperationStatus
    actor_ref_hash: str | None
    evidence_ref_hash: str | None
    created_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.event_id, UUID) or not isinstance(self.operation_id, UUID):
            raise TypeError("event_id and operation_id must be UUIDs")
        if not isinstance(self.domain, ExternalOperationDomain):
            raise TypeError("domain must be an ExternalOperationDomain")
        if not isinstance(self.resulting_status, ExternalOperationStatus):
            raise TypeError("resulting_status must be an ExternalOperationStatus")
        if self.prior_status is not None and not isinstance(
            self.prior_status, ExternalOperationStatus
        ):
            raise TypeError("prior_status must be an ExternalOperationStatus or None")
        if not isinstance(self.action_code, str) or not self.action_code.strip():
            raise ValueError("action_code must be non-empty")
        if len(self.action_code) > 80:
            raise ValueError("action_code exceeds maximum length")
        for value, field in (
            (self.actor_ref_hash, "actor_ref_hash"),
            (self.evidence_ref_hash, "evidence_ref_hash"),
        ):
            if value is not None and (
                not isinstance(value, str)
                or len(value) != 64
                or any(char not in "0123456789abcdef" for char in value)
            ):
                raise ValueError(f"{field} must be lowercase SHA-256 hex")
        _aware(self.created_at, "created_at")


@dataclass(frozen=True, slots=True)
class ExternalOperationNotification:
    notification_id: UUID
    operation_id: UUID
    notification_kind: str
    recipient_ref_hash: str
    template_key: str
    created_at: datetime
    delivered_at: datetime | None = None
    delivery_unknown: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.notification_id, UUID) or not isinstance(self.operation_id, UUID):
            raise TypeError("notification_id and operation_id must be UUIDs")
        for value, field, maximum in (
            (self.notification_kind, "notification_kind", 80),
            (self.template_key, "template_key", 100),
        ):
            if not isinstance(value, str) or not value.strip() or len(value) > maximum:
                raise ValueError(f"{field} must be non-empty and at most {maximum} chars")
        for value, field in (
            (self.recipient_ref_hash, "recipient_ref_hash"),
        ):
            if (
                not isinstance(value, str)
                or len(value) != 64
                or any(char not in "0123456789abcdef" for char in value)
            ):
                raise ValueError(f"{field} must be lowercase SHA-256 hex")
        _aware(self.created_at, "created_at")
        if self.delivered_at is not None:
            _aware(self.delivered_at, "delivered_at")
        if self.delivered_at is not None and self.delivery_unknown:
            raise ValueError("delivered notification cannot have unknown delivery")


@dataclass(frozen=True, slots=True)
class ExternalOperationPrepareResult:
    """Atomic prepare-or-get result; created is true only for the first insert."""

    record: ExternalOperationRecord
    created: bool

    def __post_init__(self) -> None:
        if not isinstance(self.record, ExternalOperationRecord):
            raise TypeError("record must be an ExternalOperationRecord")
        if type(self.created) is not bool:
            raise TypeError("created must be bool")


@runtime_checkable
class ExternalOperationUnitOfWork(Protocol):
    """Single transaction scope for operation, audit and outbox changes.

    Implementations commit on clean exit and rollback on exception. They must
    never perform network I/O or commit independently inside these methods.
    """

    def lock_product_context(
        self, context: UserDataContext, *, allow_closing: bool = False
    ) -> None:
        """Lock exact generation; normally require ACTIVE, allow CLOSING only for close-saga steps."""
        ...

    def lock_payment_scope(self, user_id: int) -> None:
        """Acquire the independent payment mutex; never acquire a generation lock."""
        ...

    def get_operation(self, operation_id: UUID) -> ExternalOperationRecord | None:
        """Read inside the UoW; mutation methods must re-lock or exact-CAS the row."""
        ...

    def get_operation_by_identity(
        self, identity: ExternalOperationIdentity
    ) -> ExternalOperationRecord | None:
        """Resolve any still-valid versioned HMAC alias to its one logical operation."""
        ...

    def register_identity_aliases(
        self, *, operation_id: UUID, aliases: tuple[ExternalOperationIdentity, ...],
        audit_event: ExternalOperationAuditEvent,
    ) -> None:
        """Atomically attach rotation aliases and append audit; conflicts never remap an alias."""
        ...

    def insert_operation(
        self,
        record: ExternalOperationRecord,
        *,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        """Insert once and append creation audit atomically."""
        ...

    def insert_operation_if_absent(
        self,
        record: ExternalOperationRecord,
        *,
        aliases: tuple[ExternalOperationIdentity, ...],
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationPrepareResult:
        """Atomically resolve/insert aliases and append audit only on first insert.

        Same identity and fingerprint returns the existing record. A fingerprint
        mismatch raises ExternalOperationIdentityConflict. A supplied workflow_id
        must match an existing non-null workflow_id; correlation is never rewritten.
        Alias uniqueness and operation creation must share this transaction.
        """
        ...

    def claim_operation(
        self,
        *,
        operation_id: UUID,
        expected_status: ExternalOperationStatus,
        expected_fencing_version: int,
        now: datetime,
        owner_id: str,
        lease_token: UUID,
        lease_expires_at: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> tuple[ExternalOperationRecord, ExternalOperationLease]:
        """Lock exact row or CAS expected status+fence; require rowcount=1, persist lease and audit atomically."""
        ...

    def transition_operation(
        self,
        *,
        operation_id: UUID,
        expected_status: ExternalOperationStatus,
        expected_lease_token: UUID,
        expected_fencing_version: int,
        target: ExternalOperationStatus,
        now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        """Lock exact row or CAS status+token+fence; require rowcount=1; append audit in same transaction."""

        ...

    def release_expired_claimed_operation(
        self, *, operation_id: UUID, expected_lease_token: UUID,
        expected_fencing_version: int, proof: ClaimNotStartedProof,
        now: datetime, audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        """Release CLAIMED only with durable proof no provider invocation began."""
        ...

    def expire_running_operation(
        self, *, operation_id: UUID, expected_lease_token: UUID,
        expected_fencing_version: int, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        """Exact RUNNING/token/fence CAS to UNKNOWN; never auto-retry."""
        ...

    def reconcile_unknown(
        self,
        *,
        operation_id: UUID,
        expected_status: ExternalOperationStatus,
        expected_fencing_version: int,
        target: ExternalOperationStatus,
        evidence: VerifiedExternalOperationEvidence,
        now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        """Persist only verifier-issued evidence and its exact state transition."""
        ...

    def append_audit_event(
        self, event: ExternalOperationAuditEvent
    ) -> ExternalOperationAuditEvent:
        """Append-only; duplicate event ID with different content conflicts."""
        ...

    def enqueue_notification(
        self, notification: ExternalOperationNotification
    ) -> ExternalOperationNotification:
        """Unique (operation_id, notification_kind); independent of business status."""
        ...

    def list_due_operations(
        self, *, now: datetime, limit: int = 100
    ) -> tuple[ExternalOperationRecord, ...]:
        """Bounded deterministic scan; excludes UNKNOWN and NEEDS_REVIEW."""
        ...

    def list_unresolved_operations(
        self, *, domain: ExternalOperationDomain | None = None, limit: int = 100
    ) -> tuple[ExternalOperationRecord, ...]:
        """Bounded operator/recovery view without sensitive payloads."""
        ...


@runtime_checkable
class ExternalOperationRepository(Protocol):
    def unit_of_work(
        self, *, write: bool = False
    ) -> AbstractContextManager[ExternalOperationUnitOfWork]:
        """Return one transaction scope; no implicit DDL or schema migration."""
        ...

    def schema_ready(self) -> bool:
        """Read-only schema/constraint readiness check."""
        ...


@runtime_checkable
class ReadOnlyExternalOperationQueries(Protocol):
    """Read-only operator/readiness view; deliberately exposes no UoW or mutators."""

    def get_operation(self, operation_id: UUID) -> ExternalOperationRecord | None:
        ...

    def list_unresolved_operations(
        self, *, domain: ExternalOperationDomain | None = None, limit: int = 100
    ) -> tuple[ExternalOperationRecord, ...]:
        ...

    def schema_ready(self) -> bool:
        ...
