"""Pure domain types for generation-scoped user data.

This module deliberately has no database, Telegram, provider, or filesystem side effects.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Mapping
from uuid import UUID


class GenerationState(StrEnum):
    OPENING = "opening"
    ACTIVE = "active"
    CLOSING = "closing"
    CLOSED = "closed"
    REPLAY_REQUIRED = "replay_required"


class GenerationCloseReason(StrEnum):
    PRIVACY_REVOKE = "privacy_revoke"
    ACCOUNT_DELETE = "account_delete"


class GenerationOperationStatus(StrEnum):
    PREPARED = "prepared"
    CLOSING = "closing"
    LEDGER_PENDING = "ledger_pending"
    APPLIED = "applied"
    COMPLETED = "completed"
    NEEDS_REVIEW = "needs_review"


class GenerationError(Exception):
    """Base class for safe, domain-level generation failures."""


class GenerationNotFound(GenerationError):
    """The exact user/generation pair does not exist."""


class GenerationNotActive(GenerationError):
    """The exact generation is not accepting product operations."""


class GenerationContextMismatch(GenerationError):
    """The supplied immutable context does not match persisted generation data."""


class GenerationConflict(GenerationError):
    """A concurrent or stale state transition could not be applied."""


class GenerationAlreadyExists(GenerationConflict):
    """The user already has an unresolved generation."""


class GenerationOperationConflict(GenerationConflict):
    """An idempotency key was reused with a different request fingerprint."""


class GenerationStorageUnavailable(GenerationError):
    """Generation persistence is unavailable; callers must fail closed."""


class GenerationSchemaNotReady(GenerationError):
    """The required generation schema or migration gate is not ready."""


class GenerationLedgerUnavailable(GenerationError):
    """The external deletion ledger did not provide a confirmed result."""


class GenerationIntegrityError(GenerationError):
    """Persisted generation data is malformed or internally inconsistent."""


@dataclass(frozen=True, slots=True)
class UserDataContext:
    """Immutable context captured once at a user-operation boundary."""

    user_id: int
    generation_id: UUID
    generation_no: int
    consent_version: str
    captured_at: datetime

    def __post_init__(self) -> None:
        if type(self.user_id) is not int or self.user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if not isinstance(self.generation_id, UUID):
            raise TypeError("generation_id must be a UUID")
        if type(self.generation_no) is not int or self.generation_no <= 0:
            raise ValueError("generation_no must be a positive integer")
        if (
            not isinstance(self.consent_version, str)
            or not self.consent_version.strip()
        ):
            raise ValueError("consent_version must be a non-empty string")
        if not isinstance(self.captured_at, datetime):
            raise TypeError("captured_at must be a datetime")
        if (
            self.captured_at.tzinfo is None
            or self.captured_at.utcoffset() is None
        ):
            raise ValueError("captured_at must be timezone-aware")


@dataclass(frozen=True, slots=True)
class GenerationOperationFingerprint:
    """Stable digest of non-sensitive operation identity and parameters."""

    value: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.value, str)
            or len(self.value) != 64
            or any(char not in "0123456789abcdef" for char in self.value)
        ):
            raise ValueError("fingerprint must be a lowercase SHA-256 hex digest")


_ALLOWED_TRANSITIONS = {
    GenerationState.OPENING: frozenset({GenerationState.ACTIVE}),
    GenerationState.ACTIVE: frozenset({GenerationState.CLOSING}),
    GenerationState.CLOSING: frozenset(
        {GenerationState.CLOSED, GenerationState.REPLAY_REQUIRED}
    ),
    GenerationState.REPLAY_REQUIRED: frozenset(
        {GenerationState.CLOSING, GenerationState.CLOSED}
    ),
    GenerationState.CLOSED: frozenset(),
}


def validate_generation_transition(
    current: GenerationState | str,
    target: GenerationState | str,
) -> None:
    """Raise GenerationConflict unless the requested state transition is allowed."""
    try:
        current_state = GenerationState(current)
        target_state = GenerationState(target)
    except (TypeError, ValueError) as exc:
        raise GenerationIntegrityError("unknown generation state") from exc

    if target_state not in _ALLOWED_TRANSITIONS[current_state]:
        raise GenerationConflict(
            f"generation transition {current_state.value} -> "
            f"{target_state.value} is not allowed"
        )


def build_operation_fingerprint(
    *,
    operation: str,
    user_id: int,
    generation_id: UUID,
    parameters: Mapping[str, str | int | bool | None] | None = None,
) -> GenerationOperationFingerprint:
    """Build a deterministic digest without accepting arbitrary payload objects.

    Callers must not include financial answers, prompts, charge IDs, tokens, or
    other sensitive values in parameters.
    """
    if not isinstance(operation, str) or not operation.strip():
        raise ValueError("operation must be a non-empty string")
    if type(user_id) is not int or user_id <= 0:
        raise ValueError("user_id must be a positive integer")
    if not isinstance(generation_id, UUID):
        raise TypeError("generation_id must be a UUID")

    safe_parameters: dict[str, str | int | bool | None] = {}
    for key, value in (parameters or {}).items():
        if not isinstance(key, str) or not key:
            raise ValueError("parameter names must be non-empty strings")
        if value is not None and type(value) not in {str, int, bool}:
            raise TypeError("fingerprint parameters must be scalar safe values")
        safe_parameters[key] = value

    canonical = {
        "version": 1,
        "operation": operation.strip(),
        "user_id": user_id,
        "generation_id": str(generation_id),
        "parameters": safe_parameters,
    }
    encoded = json.dumps(
        canonical,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return GenerationOperationFingerprint(hashlib.sha256(encoded).hexdigest())
