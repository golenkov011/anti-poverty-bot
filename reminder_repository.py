"""Backend-neutral reminder queue and delivery-fence contracts.

Pure interfaces only. No Telegram client, DB adapter, scheduler loop, SQL,
environment access or live delivery behavior is implemented here.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Protocol, runtime_checkable
from uuid import UUID

from generation_models import UserDataContext


class ReminderOperationError(Exception):
    """Base error for reminder occurrence/lease operations."""


class ReminderLeaseConflict(ReminderOperationError):
    """The occurrence is already claimed or the lease fence is stale."""


class ReminderOutcomeUnknown(ReminderOperationError):
    """Telegram may have accepted the send but the result is not authoritative."""


class ReminderDeliveryState(str, Enum):
    CLAIMED = "claimed"
    DELIVERED = "delivered"
    UNKNOWN = "unknown"
    NEEDS_REVIEW = "needs_review"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class ReminderOccurrence:
    occurrence_id: UUID
    context: UserDataContext
    kind: str
    due_at: datetime
    task_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.occurrence_id, UUID):
            raise TypeError("occurrence_id must be a UUID")
        if not isinstance(self.context, UserDataContext):
            raise TypeError("context must be a UserDataContext")
        if self.kind not in {"user", "task"}:
            raise ValueError("kind must be 'user' or 'task'")
        _require_aware(self.due_at, "due_at")
        if self.kind == "task" and (
            not isinstance(self.task_id, str) or not self.task_id.strip()
        ):
            raise ValueError("task reminder requires task_id")
        if self.kind == "user" and self.task_id is not None:
            raise ValueError("user reminder must not include task_id")


@dataclass(frozen=True, slots=True)
class ReminderLease:
    occurrence_id: UUID
    lease_id: UUID
    lease_owner: str
    lease_expires_at: datetime
    fence_version: int

    def __post_init__(self) -> None:
        if not isinstance(self.occurrence_id, UUID) or not isinstance(self.lease_id, UUID):
            raise TypeError("occurrence_id and lease_id must be UUID values")
        if not isinstance(self.lease_owner, str) or not self.lease_owner.strip():
            raise ValueError("lease_owner must be non-empty")
        _require_aware(self.lease_expires_at, "lease_expires_at")
        if type(self.fence_version) is not int or self.fence_version <= 0:
            raise ValueError("fence_version must be a positive integer")


@dataclass(frozen=True, slots=True)
class ReminderDeliveryReceipt:
    occurrence_id: UUID
    telegram_message_id: int
    delivered_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.occurrence_id, UUID):
            raise TypeError("occurrence_id must be a UUID")
        if type(self.telegram_message_id) is not int or self.telegram_message_id <= 0:
            raise ValueError("telegram_message_id must be a positive integer")
        _require_aware(self.delivered_at, "delivered_at")


@dataclass(frozen=True, slots=True)
class ReminderDeliveryAuthorization:
    occurrence_id: UUID
    lease_id: UUID
    context: UserDataContext
    authorized_at: datetime
    authorization_expires_at: datetime
    fence_version: int

    def __post_init__(self) -> None:
        if not isinstance(self.occurrence_id, UUID) or not isinstance(self.lease_id, UUID):
            raise TypeError("occurrence_id and lease_id must be UUID values")
        if not isinstance(self.context, UserDataContext):
            raise TypeError("context must be a UserDataContext")
        _require_aware(self.authorized_at, "authorized_at")
        _require_aware(self.authorization_expires_at, "authorization_expires_at")
        if self.authorization_expires_at <= self.authorized_at:
            raise ValueError("authorization expiry must follow authorization time")
        if type(self.fence_version) is not int or self.fence_version <= 0:
            raise ValueError("fence_version must be a positive integer")


@runtime_checkable
class ReminderQueueRepository(Protocol):
    """Durable occurrence/lease contract; all claims are fenced and idempotent."""

    def list_due_occurrences(
        self, *, now: datetime, limit: int = 100
    ) -> tuple[ReminderOccurrence, ...]:
        """Return due occurrence identities with immutable generation contexts."""
        ...

    def claim_occurrence(
        self,
        occurrence_id: UUID,
        *,
        lease_owner: str,
        lease_expires_at: datetime,
    ) -> ReminderLease | None:
        """Atomically claim one occurrence and advance its fencing version."""
        ...

    def authorize_delivery(
        self, lease: ReminderLease, *, now: datetime
    ) -> ReminderDeliveryAuthorization:
        """Issue a short-lived authorization bound to this exact lease and fence.

        Generation close/revoke must serialize against this authorization. The
        caller must send immediately; an expired or stale authorization is not
        reusable. An ambiguous Telegram result must become UNKNOWN.
        """
        ...

    def mark_delivered(
        self,
        lease: ReminderLease,
        receipt: ReminderDeliveryReceipt,
        *,
        next_due_at: datetime | None,
    ) -> bool:
        """Commit confirmed delivery and schedule advancement for this lease only."""
        ...

    def mark_unknown(
        self,
        lease: ReminderLease,
        *,
        reason_code: str,
    ) -> None:
        """Persist ambiguous Telegram outcome; never schedule an automatic resend."""
        ...

    def release_confirmed_unsent(
        self,
        lease: ReminderLease,
        *,
        retry_at: datetime,
        reason_code: str,
    ) -> bool:
        """Release only when evidence proves Telegram did not accept the send."""
        ...


@runtime_checkable
class ReminderDeliveryGateway(Protocol):
    """External Telegram boundary; implementation must return authoritative evidence."""

    async def send(
        self,
        occurrence: ReminderOccurrence,
        authorization: ReminderDeliveryAuthorization,
    ) -> ReminderDeliveryReceipt:
        """Send outside the DB transaction; timeout/ambiguous outcomes are UNKNOWN."""
        ...


def _require_aware(value: datetime, field: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{field} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")
