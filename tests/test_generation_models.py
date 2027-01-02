from datetime import datetime, timezone
from uuid import uuid4

import pytest

from generation_models import (
    GenerationConflict,
    GenerationIntegrityError,
    GenerationState,
    UserDataContext,
    build_operation_fingerprint,
    validate_generation_transition,
)


def test_user_data_context_is_immutable_and_requires_aware_timestamp():
    context = UserDataContext(
        user_id=123,
        generation_id=uuid4(),
        generation_no=1,
        consent_version="privacy-v5",
        captured_at=datetime.now(timezone.utc),
    )

    with pytest.raises((AttributeError, TypeError)):
        context.user_id = 456

    with pytest.raises(ValueError, match="timezone-aware"):
        UserDataContext(
            user_id=123,
            generation_id=uuid4(),
            generation_no=1,
            consent_version="privacy-v5",
            captured_at=datetime(2026, 12, 23),
        )


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"user_id": True}, ValueError),
        ({"user_id": 0}, ValueError),
        ({"generation_no": 0}, ValueError),
        ({"consent_version": " "}, ValueError),
        ({"generation_id": "not-a-uuid"}, TypeError),
    ],
)
def test_user_data_context_rejects_invalid_identity(kwargs, error):
    values = {
        "user_id": 123,
        "generation_id": uuid4(),
        "generation_no": 1,
        "consent_version": "privacy-v5",
        "captured_at": datetime.now(timezone.utc),
    }
    values.update(kwargs)

    with pytest.raises(error):
        UserDataContext(**values)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (GenerationState.OPENING, GenerationState.ACTIVE),
        (GenerationState.ACTIVE, GenerationState.CLOSING),
        (GenerationState.CLOSING, GenerationState.CLOSED),
        (GenerationState.CLOSING, GenerationState.REPLAY_REQUIRED),
        (GenerationState.REPLAY_REQUIRED, GenerationState.CLOSING),
        (GenerationState.REPLAY_REQUIRED, GenerationState.CLOSED),
    ],
)
def test_allowed_generation_transitions(current, target):
    validate_generation_transition(current, target)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (GenerationState.CLOSED, GenerationState.ACTIVE),
        (GenerationState.CLOSED, GenerationState.OPENING),
        (GenerationState.ACTIVE, GenerationState.CLOSED),
        (GenerationState.OPENING, GenerationState.CLOSING),
        (GenerationState.REPLAY_REQUIRED, GenerationState.ACTIVE),
    ],
)
def test_forbidden_generation_transitions_fail_closed(current, target):
    with pytest.raises(GenerationConflict):
        validate_generation_transition(current, target)


def test_unknown_generation_state_is_integrity_error():
    with pytest.raises(GenerationIntegrityError):
        validate_generation_transition("unknown", "active")


def test_operation_fingerprint_is_deterministic_and_order_independent():
    generation_id = uuid4()
    first = build_operation_fingerprint(
        operation="privacy_revoke",
        user_id=123,
        generation_id=generation_id,
        parameters={"reason": "user_request", "version": 1},
    )
    second = build_operation_fingerprint(
        operation="privacy_revoke",
        user_id=123,
        generation_id=generation_id,
        parameters={"version": 1, "reason": "user_request"},
    )

    assert first == second
    assert len(first.value) == 64


def test_operation_fingerprint_changes_when_identity_changes():
    generation_id = uuid4()
    first = build_operation_fingerprint(
        operation="privacy_revoke",
        user_id=123,
        generation_id=generation_id,
    )
    second = build_operation_fingerprint(
        operation="account_delete",
        user_id=123,
        generation_id=generation_id,
    )

    assert first != second


def test_operation_fingerprint_rejects_non_scalar_values():
    with pytest.raises(TypeError, match="scalar safe values"):
        build_operation_fingerprint(
            operation="privacy_revoke",
            user_id=123,
            generation_id=uuid4(),
            parameters={"nested": {"not": "allowed"}},
        )
