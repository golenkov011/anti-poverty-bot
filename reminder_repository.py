"""Backend-neutral reminder occurrence and operation-link contracts.

The occurrence repository owns schedule identity and eligibility projection only.
ExternalOperation is the sole owner of provider leases, attempts and outcomes.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from typing import Protocol, runtime_checkable
from uuid import UUID


class ReminderOccurrenceError(Exception):
    """Base error for reminder occurrence contract violations."""


class ReminderOccurrenceConflict(ReminderOccurrenceError):
    """An occurrence identity or immutable operation link conflicts."""


class ReminderSourceKind(str, Enum):
    USER = "user"
    TASK = "task"


class ReminderOccurrenceState(str, Enum):
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class ReminderOccurrence:
    """Immutable snapshot of one source-revision-bound scheduled occurrence."""

    occurrence_id: UUID
    delivery_key: str
    source_kind: ReminderSourceKind
    source_id: str
    user_id: int
    scheduled_at: datetime
    schedule_revision: int
    task_revision: int | None
    external_operation_id: UUID | None
    occurrence_state: ReminderOccurrenceState
    created_at: datetime
    updated_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.occurrence_id, UUID):
            raise TypeError("occurrence_id must be a UUID")
        if (
            not isinstance(self.delivery_key, str)
            or not self.delivery_key
            or self.delivery_key != self.delivery_key.strip()
            or len(self.delivery_key) > 256
        ):
            raise ValueError("delivery_key must be canonical, non-empty and at most 256 chars")
        if not isinstance(self.source_kind, ReminderSourceKind):
            raise TypeError("source_kind must be a ReminderSourceKind")
        if (
            not isinstance(self.source_id, str)
            or not self.source_id
            or self.source_id != self.source_id.strip()
            or len(self.source_id) > 128
        ):
            raise ValueError("source_id must be canonical, non-empty and at most 128 chars")
        if type(self.user_id) is not int or self.user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if type(self.schedule_revision) is not int or self.schedule_revision < 1:
            raise ValueError("schedule_revision must be a positive integer")
        if self.source_kind is ReminderSourceKind.USER:
            if self.source_id != str(self.user_id):
                raise ValueError("USER source_id must equal the canonical user_id")
            if self.task_revision is not None:
                raise ValueError("USER occurrence must not include task_revision")
        else:
            if type(self.task_revision) is not int or self.task_revision < 1:
                raise ValueError("TASK occurrence requires a positive task_revision")
        if self.external_operation_id is not None and not isinstance(
            self.external_operation_id, UUID
        ):
            raise TypeError("external_operation_id must be a UUID or None")
        if not isinstance(self.occurrence_state, ReminderOccurrenceState):
            raise TypeError("occurrence_state must be a ReminderOccurrenceState")
        for value, field_name in (
            (self.scheduled_at, "scheduled_at"),
            (self.created_at, "created_at"),
            (self.updated_at, "updated_at"),
        ):
            _require_aware(value, field_name)
        if self.updated_at < self.created_at:
            raise ValueError("updated_at must not precede created_at")

    def link_external_operation(self, operation_id: UUID) -> ReminderOccurrence:
        """Return the linked snapshot; a persisted operation link is immutable."""
        if not isinstance(operation_id, UUID):
            raise TypeError("operation_id must be a UUID")
        if self.external_operation_id is not None:
            if self.external_operation_id != operation_id:
                raise ReminderOccurrenceConflict(
                    "occurrence is already linked to a different ExternalOperation"
                )
            return self
        return replace(self, external_operation_id=operation_id)


@runtime_checkable
class ReminderOccurrenceRepository(Protocol):
    """Occurrence-only persistence surface; no provider lifecycle authority."""

    def list_due_occurrences(
        self, *, now: datetime, limit: int = 100
    ) -> tuple[ReminderOccurrence, ...]:
        """Return bounded ACTIVE occurrences scheduled no later than now."""
        ...

    def get_occurrence(self, occurrence_id: UUID) -> ReminderOccurrence | None:
        """Read one occurrence within the caller-owned transaction."""
        ...

    def insert_occurrence_if_absent(
        self, occurrence: ReminderOccurrence
    ) -> ReminderOccurrence:
        """Resolve by unique delivery_key; never create a duplicate occurrence."""
        ...

    def link_external_operation(
        self, occurrence_id: UUID, operation_id: UUID
    ) -> ReminderOccurrence:
        """Set a null operation link once, or return the same existing link."""
        ...

    def transition_occurrence_state(
        self,
        occurrence_id: UUID,
        *,
        expected_state: ReminderOccurrenceState,
        target_state: ReminderOccurrenceState,
    ) -> bool:
        """CAS only the occurrence projection state; never provider outcome."""
        ...


def _require_aware(value: datetime, field: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{field} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")
