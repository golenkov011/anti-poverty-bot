from datetime import datetime, timezone
from uuid import uuid4

import pytest

from generation_models import (
    GenerationContextMismatch,
    GenerationOperationFingerprint,
    GenerationOperationStatus,
    GenerationState,
    UserDataContext,
)
from generation_repository import (
    GenerationOperationRecord,
    GenerationRecord,
    GenerationRepository,
    GenerationUnitOfWork,
    validate_context_record,
    validate_unresolved_limit,
)


NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)


def make_record(**overrides):
    values = {
        "user_id": 123,
        "generation_id": uuid4(),
        "generation_no": 1,
        "state": GenerationState.ACTIVE,
        "consent_version": "privacy-v5",
        "row_version": 1,
        "created_at": NOW,
        "updated_at": NOW,
        "activated_at": NOW,
    }
    values.update(overrides)
    return GenerationRecord(**values)


def test_generation_record_is_immutable_and_validates_identity():
    record = make_record()
    with pytest.raises((AttributeError, TypeError)):
        record.user_id = 456

    with pytest.raises(ValueError, match="positive integer"):
        make_record(row_version=0)

    with pytest.raises(ValueError, match="timezone-aware"):
        make_record(updated_at=datetime(2026, 12, 23))


def test_generation_operation_record_rejects_naive_timestamps():
    with pytest.raises(ValueError, match="timezone-aware"):
        GenerationOperationRecord(
            operation_id=uuid4(),
            user_id=123,
            generation_id=uuid4(),
            operation="privacy_revoke",
            status=GenerationOperationStatus.PREPARED,
            fingerprint=GenerationOperationFingerprint("a" * 64),
            created_at=datetime(2026, 12, 23),
            updated_at=NOW,
        )


def test_protocols_are_structural_contracts_not_concrete_adapters():
    class FakeUnitOfWork:
        def lock_generation(self, user_id, generation_id): ...
        def get_generation(self, user_id, generation_id): ...
        def get_active_generation(self, user_id): ...
        def insert_opening_generation(self, record, operation): ...
        def compare_and_set_state(self, **kwargs): ...
        def get_operation(self, operation_id): ...
        def insert_operation(self, operation): ...
        def update_operation_status(self, **kwargs): ...
        def list_unresolved_operations(self, *, limit=100): ...

    class FakeRepository:
        def unit_of_work(self, *, write=False): ...
        def schema_ready(self): ...

    assert isinstance(FakeUnitOfWork(), GenerationUnitOfWork)
    assert isinstance(FakeRepository(), GenerationRepository)


def test_context_must_match_exact_user_and_generation():
    record = make_record()
    context = UserDataContext(
        user_id=record.user_id,
        generation_id=record.generation_id,
        generation_no=record.generation_no,
        consent_version=record.consent_version,
        captured_at=NOW,
    )

    validate_context_record(context, record)

    wrong_generation = UserDataContext(
        user_id=record.user_id,
        generation_id=uuid4(),
        generation_no=record.generation_no,
        consent_version=record.consent_version,
        captured_at=NOW,
    )
    with pytest.raises(GenerationContextMismatch):
        validate_context_record(wrong_generation, record)


@pytest.mark.parametrize("limit", [0, -1, 501, True, 1.5, "10"])
def test_unresolved_scan_limit_rejects_unbounded_or_invalid_values(limit):
    with pytest.raises(ValueError):
        validate_unresolved_limit(limit)


@pytest.mark.parametrize("limit", [1, 100, 500])
def test_unresolved_scan_limit_accepts_bounded_integer(limit):
    assert validate_unresolved_limit(limit) == limit
