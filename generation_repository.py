"""Backend-neutral contracts for generation persistence.

No SQL or concrete database connection belongs in this module. SQLite and
PostgreSQL adapters must implement the same transaction semantics.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

from generation_models import (
    GenerationOperationFingerprint,
    GenerationOperationStatus,
    GenerationState,
    UserDataContext,
)


@dataclass(frozen=True, slots=True)
class GenerationRecord:
    user_id: int
    generation_id: UUID
    generation_no: int
    state: GenerationState
    consent_version: str
    row_version: int
    created_at: datetime
    updated_at: datetime
    activated_at: datetime | None = None
    closed_at: datetime | None = None

    def __post_init__(self) -> None:
        if type(self.user_id) is not int or self.user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if not isinstance(self.generation_id, UUID):
            raise TypeError("generation_id must be a UUID")
        if type(self.generation_no) is not int or self.generation_no <= 0:
            raise ValueError("generation_no must be a positive integer")
        if not isinstance(self.state, GenerationState):
            raise TypeError("state must be a GenerationState")
        if not isinstance(self.consent_version, str) or not self.consent_version.strip():
            raise ValueError("consent_version must be non-empty")
        if type(self.row_version) is not int or self.row_version < 1:
            raise ValueError("row_version must be a positive integer")
        _require_aware(self.created_at, "created_at")
        _require_aware(self.updated_at, "updated_at")
        if self.activated_at is not None:
            _require_aware(self.activated_at, "activated_at")
        if self.closed_at is not None:
            _require_aware(self.closed_at, "closed_at")


@dataclass(frozen=True, slots=True)
class GenerationOperationRecord:
    operation_id: UUID
    user_id: int
    generation_id: UUID
    operation: str
    status: GenerationOperationStatus
    fingerprint: GenerationOperationFingerprint
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.operation_id, UUID):
            raise TypeError("operation_id must be a UUID")
        if type(self.user_id) is not int or self.user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if not isinstance(self.generation_id, UUID):
            raise TypeError("generation_id must be a UUID")
        if not isinstance(self.operation, str) or not self.operation.strip():
            raise ValueError("operation must be non-empty")
        if not isinstance(self.status, GenerationOperationStatus):
            raise TypeError("status must be a GenerationOperationStatus")
        if not isinstance(self.fingerprint, GenerationOperationFingerprint):
            raise TypeError("fingerprint must be a GenerationOperationFingerprint")
        _require_aware(self.created_at, "created_at")
        _require_aware(self.updated_at, "updated_at")
        if self.completed_at is not None:
            _require_aware(self.completed_at, "completed_at")


def _require_aware(value: datetime, field: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{field} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")


@runtime_checkable
class GenerationUnitOfWork(Protocol):
    """One DB transaction. A write UoW must serialize generation writers.

    Implementations commit on clean context-manager exit and rollback on any
    exception. No method may commit independently or open a second connection.
    """

    def lock_generation(self, user_id: int, generation_id: UUID) -> GenerationRecord:
        """Lock exact generation row (PG) or acquire write transaction (SQLite)."""
        ...

    def get_generation(
        self, user_id: int, generation_id: UUID
    ) -> GenerationRecord | None:
        """Read only the exact user/generation pair."""
        ...

    def get_active_generation(self, user_id: int) -> GenerationRecord | None:
        """Return active record only; unresolved states are never treated as active."""
        ...

    def insert_opening_generation(
        self, record: GenerationRecord, operation: GenerationOperationRecord
    ) -> GenerationRecord:
        """Insert generation and its idempotency operation atomically."""
        ...

    def compare_and_set_state(
        self,
        *,
        user_id: int,
        generation_id: UUID,
        expected_state: GenerationState,
        target_state: GenerationState,
        expected_row_version: int,
        operation_id: UUID,
        updated_at: datetime,
    ) -> GenerationRecord:
        """CAS transition; increment row_version or raise GenerationConflict."""
        ...

    def get_operation(self, operation_id: UUID) -> GenerationOperationRecord | None:
        """Read operation by idempotency key."""
        ...

    def insert_operation(self, operation: GenerationOperationRecord) -> GenerationOperationRecord:
        """Insert once; same ID/different fingerprint must conflict."""
        ...

    def update_operation_status(
        self,
        *,
        operation_id: UUID,
        expected_status: GenerationOperationStatus,
        target_status: GenerationOperationStatus,
        updated_at: datetime,
        completed_at: datetime | None = None,
    ) -> GenerationOperationRecord:
        """Compare-and-set operation status; never overwrite a newer status."""
        ...

    def list_unresolved_operations(
        self, *, limit: int = 100
    ) -> tuple[GenerationOperationRecord, ...]:
        """Return bounded, non-sensitive operation metadata."""
        ...


@runtime_checkable
class GenerationRepository(Protocol):
    """Factory for backend-specific transaction units."""

    def unit_of_work(
        self, *, write: bool = False
    ) -> AbstractContextManager[GenerationUnitOfWork]:
        """Return one transaction scope; no implicit schema migration."""
        ...

    def schema_ready(self) -> bool:
        """Read-only readiness check; must not create or alter schema."""
        ...


def validate_unresolved_limit(limit: int) -> int:
    """Bound recovery scans so a caller cannot request an unbounded result."""
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("limit must be an integer between 1 and 500")
    return limit


def validate_context_record(
    context: UserDataContext, record: GenerationRecord
) -> None:
    """Ensure an immutable request context matches the exact persisted record."""
    if not isinstance(context, UserDataContext):
        raise TypeError("context must be a UserDataContext")
    if not isinstance(record, GenerationRecord):
        raise TypeError("record must be a GenerationRecord")
    if (
        context.user_id != record.user_id
        or context.generation_id != record.generation_id
        or context.generation_no != record.generation_no
        or context.consent_version != record.consent_version
    ):
        from generation_models import GenerationContextMismatch

        raise GenerationContextMismatch("generation context does not match record")
