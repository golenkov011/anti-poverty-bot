"""Backend-neutral contracts for consent-scoped user preferences and saved reports."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class ExpenseBreakdownSnapshot:
    """Validated, non-expired expense categories read under current privacy consent."""

    items: tuple[tuple[str, int], ...]
    updated_at: datetime
    expires_at: datetime


@runtime_checkable
class UserDataExpenseBreakdownCapability(Protocol):
    def save_breakdown(
        self, *, user_id: int, items: tuple[tuple[str, int], ...],
        privacy_version: str, now: datetime
    ) -> bool | None:
        """Save a paid expense breakdown only under current consent and entitlement."""
        ...

    def get_breakdown(
        self, *, user_id: int, privacy_version: str, now: datetime
    ) -> ExpenseBreakdownSnapshot | None:
        """Read a non-expired expense breakdown only under current privacy consent."""
        ...

    def delete_breakdown(self, *, user_id: int) -> bool:
        """Delete the user's saved expense breakdown even after consent or access expiry."""
        ...


@dataclass(frozen=True, slots=True)
class ReminderSettingsSnapshot:
    """Consent-scoped reminder preferences and their enabled state."""

    interval_hours: int
    timezone_name: str
    daily_time: str
    enabled: bool


@runtime_checkable
class UserDataReminderSettingsCapability(Protocol):
    def get_settings(
        self, *, user_id: int, privacy_version: str
    ) -> ReminderSettingsSnapshot | None:
        """Read reminder preferences only under current consent and an open fence."""
        ...

    def update_settings(
        self, *, user_id: int, privacy_version: str, now: datetime,
        enabled: bool | None = None, interval_hours: int | None = None,
        timezone_name: str | None = None, daily_time: str | None = None,
    ) -> ReminderSettingsSnapshot | None:
        """Update preferences atomically; disabling remains possible without paid access."""
        ...
