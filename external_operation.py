"""Pure domain model for durable external side-effect operations.

This module has no network, database, Telegram, provider, or filesystem effects.
Unknown outcomes are terminal for automatic retry and require reconciliation.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from generation_models import (
    GenerationConflict,
    GenerationContextMismatch,
    GenerationOperationFingerprint,
    UserDataContext,
)


class ExternalOperationDomain(StrEnum):
    PRODUCT = "product"
    PAYMENT = "payment"
    OPERATIONAL = "operational"


class ExternalOperationStatus(StrEnum):
    PREPARED = "prepared"
    CLAIMED = "claimed"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    RETRYABLE_FAILURE = "retryable_failure"
    UNKNOWN = "unknown"
    NEEDS_REVIEW = "needs_review"
    CANCELLED = "cancelled"


class ExternalOperationError(Exception):
    """Base class for external-operation domain errors."""


class ExternalOperationLeaseError(ExternalOperationError):
    """A lease is missing, expired, or stale."""


class ExternalOperationUnknown(ExternalOperationError):
    """An uncertain external outcome cannot be retried automatically."""


_ALLOWED = {
    ExternalOperationStatus.PREPARED: frozenset({
        ExternalOperationStatus.CLAIMED,
        ExternalOperationStatus.CANCELLED,
    }),
    ExternalOperationStatus.CLAIMED: frozenset({
        ExternalOperationStatus.RUNNING,
        ExternalOperationStatus.RETRYABLE_FAILURE,
        ExternalOperationStatus.UNKNOWN,
        ExternalOperationStatus.NEEDS_REVIEW,
    }),
    ExternalOperationStatus.RUNNING: frozenset({
        ExternalOperationStatus.SUCCEEDED,
        ExternalOperationStatus.RETRYABLE_FAILURE,
        ExternalOperationStatus.UNKNOWN,
        ExternalOperationStatus.NEEDS_REVIEW,
    }),
    ExternalOperationStatus.RETRYABLE_FAILURE: frozenset({
        ExternalOperationStatus.CLAIMED,
        ExternalOperationStatus.CANCELLED,
    }),
    ExternalOperationStatus.UNKNOWN: frozenset({
        ExternalOperationStatus.SUCCEEDED,
        ExternalOperationStatus.RETRYABLE_FAILURE,
        ExternalOperationStatus.NEEDS_REVIEW,
    }),
    ExternalOperationStatus.NEEDS_REVIEW: frozenset({
        ExternalOperationStatus.SUCCEEDED,
        ExternalOperationStatus.RETRYABLE_FAILURE,
    }),
    ExternalOperationStatus.SUCCEEDED: frozenset(),
    ExternalOperationStatus.CANCELLED: frozenset(),
}


def _aware(value: datetime, field: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{field} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")


def _positive_id(value: int | None, field: str) -> None:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{field} must be a positive integer")


@dataclass(frozen=True, slots=True)
class ExternalOperationEnvelope:
    """Immutable, non-secret identity and scope for one logical external action."""

    operation_id: UUID
    domain: ExternalOperationDomain
    operation_type: str
    provider: str
    fingerprint: GenerationOperationFingerprint
    created_at: datetime
    user_id: int | None = None
    generation_id: UUID | None = None
    external_reference_hash: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, UUID):
            raise TypeError("operation_id must be a UUID")
        if not isinstance(self.domain, ExternalOperationDomain):
            raise TypeError("domain must be an ExternalOperationDomain")
        for value, field in (
            (self.operation_type, "operation_type"),
            (self.provider, "provider"),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field} must be non-empty")
        if len(self.operation_type) > 100 or len(self.provider) > 80:
            raise ValueError("operation_type/provider exceeds maximum length")
        if not isinstance(self.fingerprint, GenerationOperationFingerprint):
            raise TypeError("fingerprint must be a GenerationOperationFingerprint")
        _aware(self.created_at, "created_at")
        if self.domain in {ExternalOperationDomain.PRODUCT, ExternalOperationDomain.PAYMENT}:
            _positive_id(self.user_id, "user_id")
        elif self.user_id is not None:
            _positive_id(self.user_id, "user_id")
        if self.domain is ExternalOperationDomain.PRODUCT:
            if not isinstance(self.generation_id, UUID):
                raise ValueError("PRODUCT operation requires generation_id")
        elif self.domain is ExternalOperationDomain.PAYMENT:
            if self.generation_id is not None:
                raise ValueError("PAYMENT operation must not be scoped to product generation")
        elif (self.user_id is None) != (self.generation_id is None):
            raise ValueError("OPERATIONAL user_id and generation_id must be supplied together")
        if self.external_reference_hash is not None:
            value = self.external_reference_hash
            if (
                not isinstance(value, str)
                or len(value) != 64
                or any(char not in "0123456789abcdef" for char in value)
            ):
                raise ValueError("external_reference_hash must be lowercase SHA-256 hex")


@dataclass(frozen=True, slots=True)
class ExternalOperationRecord:
    envelope: ExternalOperationEnvelope
    status: ExternalOperationStatus
    attempt_count: int
    fencing_version: int
    created_at: datetime
    updated_at: datetime
    lease_owner: str | None = None
    lease_token: UUID | None = None
    lease_expires_at: datetime | None = None
    completed_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.envelope, ExternalOperationEnvelope):
            raise TypeError("envelope must be an ExternalOperationEnvelope")
        if not isinstance(self.status, ExternalOperationStatus):
            raise TypeError("status must be an ExternalOperationStatus")
        if type(self.attempt_count) is not int or self.attempt_count < 0:
            raise ValueError("attempt_count must be a non-negative integer")
        if type(self.fencing_version) is not int or self.fencing_version < 0:
            raise ValueError("fencing_version must be a non-negative integer")
        for field, value in (
            ("created_at", self.created_at),
            ("updated_at", self.updated_at),
        ):
            _aware(value, field)
        if self.lease_expires_at is not None:
            _aware(self.lease_expires_at, "lease_expires_at")
        if self.completed_at is not None:
            _aware(self.completed_at, "completed_at")
        leased = self.status in {
            ExternalOperationStatus.CLAIMED,
            ExternalOperationStatus.RUNNING,
        }
        has_lease_owner = self.lease_owner is not None
        has_lease_token = self.lease_token is not None
        has_lease_expiry = self.lease_expires_at is not None
        if leased and not (has_lease_owner and has_lease_token and has_lease_expiry):
            raise ValueError("claimed/running records require owner, token and expiry")
        if has_lease_owner and (not isinstance(self.lease_owner, str) or not self.lease_owner.strip() or len(self.lease_owner) > 128):
            raise ValueError("lease_owner must be non-empty and at most 128 chars")
        if not leased and (has_lease_owner or has_lease_token or has_lease_expiry):
            raise ValueError("non-leased operation states must clear lease fields")
        if self.status is ExternalOperationStatus.SUCCEEDED and self.completed_at is None:
            raise ValueError("succeeded operation requires completed_at")
        if self.status is not ExternalOperationStatus.SUCCEEDED and self.completed_at is not None:
            raise ValueError("only succeeded operation may set completed_at")


def new_external_operation(envelope: ExternalOperationEnvelope) -> ExternalOperationRecord:
    """Create a prepared record; no persistence or external call occurs."""
    return ExternalOperationRecord(
        envelope=envelope,
        status=ExternalOperationStatus.PREPARED,
        attempt_count=0,
        fencing_version=0,
        created_at=envelope.created_at,
        updated_at=envelope.created_at,
    )


def claim_external_operation(
    record: ExternalOperationRecord,
    *,
    now: datetime,
    lease_token: UUID,
    lease_expires_at: datetime,
    owner_id: str,
) -> ExternalOperationRecord:
    """Claim only prepared/retryable work; UNKNOWN is never automatically reclaimed."""
    _aware(now, "now")
    _aware(lease_expires_at, "lease_expires_at")
    if not isinstance(lease_token, UUID):
        raise TypeError("lease_token must be a UUID")
    if not isinstance(owner_id, str) or not owner_id.strip() or len(owner_id) > 128:
        raise ValueError("owner_id must be non-empty and at most 128 chars")
    if lease_expires_at <= now:
        raise ValueError("lease_expires_at must be later than now")
    if record.status is ExternalOperationStatus.UNKNOWN:
        raise ExternalOperationUnknown("unknown outcome requires reconciliation before retry")
    if ExternalOperationStatus.CLAIMED not in _ALLOWED[record.status]:
        raise GenerationConflict(f"cannot claim operation in state {record.status.value}")
    return replace(
        record,
        status=ExternalOperationStatus.CLAIMED,
        attempt_count=record.attempt_count + 1,
        fencing_version=record.fencing_version + 1,
        lease_owner=owner_id,
        lease_token=lease_token,
        lease_expires_at=lease_expires_at,
        updated_at=now,
    )


def _validate_lease(
    record: ExternalOperationRecord,
    *,
    now: datetime,
    lease_token: UUID,
    fencing_version: int,
) -> None:
    _aware(now, "now")
    if (
        record.lease_token != lease_token
        or record.fencing_version != fencing_version
        or record.lease_expires_at is None
        or record.lease_expires_at <= now
    ):
        raise ExternalOperationLeaseError("external operation lease is stale or expired")


def mark_external_operation_running(
    record: ExternalOperationRecord,
    *,
    now: datetime,
    lease_token: UUID,
    fencing_version: int,
) -> ExternalOperationRecord:
    _validate_lease(
        record, now=now, lease_token=lease_token, fencing_version=fencing_version
    )
    if record.status is not ExternalOperationStatus.CLAIMED:
        raise GenerationConflict("only a claimed operation can enter running")
    return replace(record, status=ExternalOperationStatus.RUNNING, updated_at=now)


def finish_external_operation(
    record: ExternalOperationRecord,
    *,
    target: ExternalOperationStatus,
    now: datetime,
    lease_token: UUID,
    fencing_version: int,
) -> ExternalOperationRecord:
    """Record a result under the exact active lease; uncertain outcomes become UNKNOWN."""
    _validate_lease(
        record, now=now, lease_token=lease_token, fencing_version=fencing_version
    )
    if target not in {
        ExternalOperationStatus.SUCCEEDED,
        ExternalOperationStatus.RETRYABLE_FAILURE,
        ExternalOperationStatus.UNKNOWN,
        ExternalOperationStatus.NEEDS_REVIEW,
    }:
        raise ValueError("invalid external operation finish state")
    if target not in _ALLOWED[record.status]:
        raise GenerationConflict(
            f"cannot finish operation from state {record.status.value}"
        )
    return replace(
        record,
        status=target,
        lease_owner=None,
        lease_token=None,
        lease_expires_at=None,
        updated_at=now,
        completed_at=now if target is ExternalOperationStatus.SUCCEEDED else None,
    )


def reconcile_external_operation(
    record: ExternalOperationRecord,
    *,
    target: ExternalOperationStatus,
    now: datetime,
    evidence_verified: bool,
    expected_fencing_version: int,
) -> ExternalOperationRecord:
    """Resolve UNKNOWN/NEEDS_REVIEW only with explicit verified external evidence."""
    _aware(now, "now")
    if type(expected_fencing_version) is not int or expected_fencing_version < 0:
        raise ValueError("expected_fencing_version must be a non-negative integer")
    if record.fencing_version != expected_fencing_version:
        raise ExternalOperationLeaseError("operation fencing version is stale")
    if record.status not in {
        ExternalOperationStatus.UNKNOWN,
        ExternalOperationStatus.NEEDS_REVIEW,
    }:
        raise GenerationConflict("only unknown/review operations can be reconciled")
    if not evidence_verified:
        raise ExternalOperationUnknown("external outcome evidence is not verified")
    if target not in {
        ExternalOperationStatus.SUCCEEDED,
        ExternalOperationStatus.RETRYABLE_FAILURE,
    }:
        raise ValueError("reconciliation target must be succeeded or retryable_failure")
    if target not in _ALLOWED[record.status]:
        raise GenerationConflict("reconciliation transition is not allowed")
    return replace(
        record,
        status=target,
        updated_at=now,
        completed_at=now if target is ExternalOperationStatus.SUCCEEDED else None,
    )


def expire_external_operation_lease(
    record: ExternalOperationRecord, *, now: datetime,
    expected_lease_token: UUID, expected_fencing_version: int,
) -> ExternalOperationRecord:
    """Turn an expired in-flight lease into UNKNOWN; expiry never proves no effect."""
    _aware(now, "now")
    if not isinstance(expected_lease_token, UUID):
        raise TypeError("expected_lease_token must be a UUID")
    if type(expected_fencing_version) is not int or expected_fencing_version < 0:
        raise ValueError("expected_fencing_version must be a non-negative integer")
    if record.status not in {
        ExternalOperationStatus.CLAIMED,
        ExternalOperationStatus.RUNNING,
    }:
        raise GenerationConflict("only claimed/running operations have an expirable lease")
    if (record.lease_token != expected_lease_token
        or record.fencing_version != expected_fencing_version):
        raise ExternalOperationLeaseError("external operation lease token or fencing version is stale")
    if record.lease_expires_at is None or record.lease_expires_at > now:
        raise ExternalOperationLeaseError("external operation lease has not expired")
    return replace(
        record,
        status=ExternalOperationStatus.UNKNOWN,
        lease_owner=None,
        lease_token=None,
        lease_expires_at=None,
        updated_at=now,
    )


def cancel_unstarted_external_operation(
    record: ExternalOperationRecord, *, now: datetime
) -> ExternalOperationRecord:
    """Cancel prepared or confirmed-retryable work, never in-flight/unknown work."""
    _aware(now, "now")
    if ExternalOperationStatus.CANCELLED not in _ALLOWED[record.status]:
        raise GenerationConflict("operation can no longer be safely cancelled")
    return replace(
        record,
        status=ExternalOperationStatus.CANCELLED,
        updated_at=now,
    )


def validate_product_operation_context(
    envelope: ExternalOperationEnvelope, context: UserDataContext
) -> None:
    """Require the exact immutable generation for every PRODUCT operation."""
    if envelope.domain is not ExternalOperationDomain.PRODUCT:
        raise ValueError("generation context fence applies only to PRODUCT operations")
    if (
        envelope.user_id != context.user_id
        or envelope.generation_id != context.generation_id
    ):
        raise GenerationContextMismatch("external operation belongs to another generation")
    """Cancel prepared or confirmed-retryable work, never in-flight/unknown work."""
    _aware(now, "now")
    if ExternalOperationStatus.CANCELLED not in _ALLOWED[record.status]:
        raise GenerationConflict("operation can no longer be safely cancelled")
    return replace(
        record,
        status=ExternalOperationStatus.CANCELLED,
        updated_at=now,
    )


def validate_product_operation_context(
    envelope: ExternalOperationEnvelope, context: UserDataContext
) -> None:
    """Require the exact immutable generation for every PRODUCT operation."""
    if envelope.domain is not ExternalOperationDomain.PRODUCT:
        raise ValueError("generation context fence applies only to PRODUCT operations")
    if (
        envelope.user_id != context.user_id
        or envelope.generation_id != context.generation_id
    ):
        raise GenerationContextMismatch("external operation belongs to another generation")
