"""Policy-neutral application ports for time and operational read models.

These contracts expose bounded, non-sensitive operational metadata only.
They contain no database, Telegram, provider, or network implementation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable


@runtime_checkable
class Clock(Protocol):
    """Injectable source of timezone-aware current time."""

    def now(self) -> datetime:
        """Return the current timezone-aware instant."""
        ...


@dataclass(frozen=True, slots=True)
class OperationalQueueSummary:
    """Bounded aggregate view of one operational queue; no user-level payloads."""

    queue_key: str
    sampled_at: datetime
    pending_count: int
    leased_count: int
    unknown_count: int = 0
    oldest_pending_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.queue_key, str) or not self.queue_key.strip():
            raise ValueError("queue_key must be a non-empty string")
        _require_aware(self.sampled_at, "sampled_at")
        for field_name in ("pending_count", "leased_count", "unknown_count"):
            value = getattr(self, field_name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{field_name} must be a non-negative integer")
        if self.oldest_pending_at is not None:
            _require_aware(self.oldest_pending_at, "oldest_pending_at")
            if self.pending_count == 0:
                raise ValueError("oldest_pending_at requires pending_count > 0")


@runtime_checkable
class OperationalReadModel(Protocol):
    """Read-only, bounded operational statistics; never returns user data."""

    def get_queue_summary(self, queue_key: str) -> OperationalQueueSummary | None:
        """Return aggregate queue counts, or None when the queue is unknown."""
        ...


def _require_aware(value: datetime, field_name: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{field_name} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")
