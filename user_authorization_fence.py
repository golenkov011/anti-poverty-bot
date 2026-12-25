"""Pure domain contract for per-user authorization dispatch fencing.

This module deliberately contains no persistence, SQL, database, network,
provider, Telegram, environment, filesystem, clock, or random-ID behavior.
A durable adapter must provide the cross-process serialization guarantees.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


_MAX_AUTHORIZATION_VERSION = (1 << 63) - 1


class AuthorizationFenceError(Exception):
    """Base error for invalid authorization-fence domain operations."""


class AuthorizationFenceConflict(AuthorizationFenceError):
    """The expected fence version is stale or the transition is not applicable."""


class AuthorizationFenceReason(StrEnum):
    PRIVACY_REVOKE = "privacy_revoke"
    AI_REVOKE = "ai_revoke"
    ACCOUNT_CLOSE = "account_close"
    AUTHORIZED_RESTORE = "authorized_restore"


def _validate_user_id(value: int) -> None:
    if type(value) is not int or value <= 0:
        raise ValueError("user_id must be a positive integer")


def _validate_version(value: int, field_name: str) -> None:
    if type(value) is not int or value < 0:
        raise ValueError(f"{field_name} must be a non-negative integer")
    if value > _MAX_AUTHORIZATION_VERSION:
        raise ValueError(f"{field_name} exceeds the supported signed 64-bit range")


def _validate_aware_datetime(value: datetime, field_name: str) -> None:
    if not isinstance(value, datetime):
        raise TypeError(f"{field_name} must be a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field_name} must be timezone-aware")


@dataclass(frozen=True, slots=True)
class UserAuthorizationFenceRecord:
    """Persistable fence state; version zero is the fail-closed initial state."""

    user_id: int
    authorization_version: int
    dispatch_blocked: bool
    reason: AuthorizationFenceReason | None
    updated_at: datetime

    def __post_init__(self) -> None:
        _validate_user_id(self.user_id)
        _validate_version(self.authorization_version, "authorization_version")
        if type(self.dispatch_blocked) is not bool:
            raise TypeError("dispatch_blocked must be bool")
        _validate_aware_datetime(self.updated_at, "updated_at")
        if self.authorization_version == 0:
            if not self.dispatch_blocked or self.reason is not None:
                raise ValueError(
                    "version-zero fence must be blocked and have no transition reason"
                )
        elif not isinstance(self.reason, AuthorizationFenceReason):
            raise ValueError("a transitioned fence must have a valid reason")
        elif self.dispatch_blocked != (
            self.reason is not AuthorizationFenceReason.AUTHORIZED_RESTORE
        ):
            raise ValueError("fence state does not match its transition reason")


@dataclass(frozen=True, slots=True)
class AuthorizationFenceSnapshot:
    """Immutable authorization version/state observed inside a transaction."""

    user_id: int
    authorization_version: int
    dispatch_blocked: bool

    def __post_init__(self) -> None:
        _validate_user_id(self.user_id)
        _validate_version(self.authorization_version, "authorization_version")
        if type(self.dispatch_blocked) is not bool:
            raise TypeError("dispatch_blocked must be bool")
        if self.authorization_version == 0 and not self.dispatch_blocked:
            raise ValueError("version-zero snapshot must remain blocked")


@dataclass(frozen=True, slots=True)
class AuthorizationFenceTransition:
    """Explicit compare-and-swap transition for an existing fence record."""

    user_id: int
    expected_version: int
    reason: AuthorizationFenceReason
    dispatch_blocked: bool
    updated_at: datetime

    def __post_init__(self) -> None:
        _validate_user_id(self.user_id)
        _validate_version(self.expected_version, "expected_version")
        if not isinstance(self.reason, AuthorizationFenceReason):
            raise TypeError("reason must be an AuthorizationFenceReason")
        if type(self.dispatch_blocked) is not bool:
            raise TypeError("dispatch_blocked must be bool")
        _validate_aware_datetime(self.updated_at, "updated_at")
        expected_blocked = self.reason is not AuthorizationFenceReason.AUTHORIZED_RESTORE
        if self.dispatch_blocked is not expected_blocked:
            raise ValueError("dispatch_blocked is invalid for the selected reason")


def snapshot_authorization_fence(
    record: UserAuthorizationFenceRecord,
) -> AuthorizationFenceSnapshot:
    """Return a minimal immutable snapshot without changing fence state."""
    if not isinstance(record, UserAuthorizationFenceRecord):
        raise TypeError("record must be a UserAuthorizationFenceRecord")
    return AuthorizationFenceSnapshot(
        user_id=record.user_id,
        authorization_version=record.authorization_version,
        dispatch_blocked=record.dispatch_blocked,
    )


def apply_authorization_fence_transition(
    record: UserAuthorizationFenceRecord,
    transition: AuthorizationFenceTransition,
) -> UserAuthorizationFenceRecord:
    """Apply one validated transition to an existing record; never create a row."""
    if not isinstance(record, UserAuthorizationFenceRecord):
        raise TypeError("record must be an existing UserAuthorizationFenceRecord")
    if not isinstance(transition, AuthorizationFenceTransition):
        raise TypeError("transition must be an AuthorizationFenceTransition")
    if transition.user_id != record.user_id:
        raise AuthorizationFenceConflict("transition user does not match fence record")
    if transition.expected_version != record.authorization_version:
        raise AuthorizationFenceConflict("authorization fence version is stale")
    if record.authorization_version >= _MAX_AUTHORIZATION_VERSION:
        raise AuthorizationFenceConflict("authorization fence version is exhausted")

    return UserAuthorizationFenceRecord(
        user_id=record.user_id,
        authorization_version=record.authorization_version + 1,
        dispatch_blocked=transition.dispatch_blocked,
        reason=transition.reason,
        updated_at=transition.updated_at,
    )
