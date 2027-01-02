"""Contract tests for occurrence-only reminder persistence."""

from dataclasses import FrozenInstanceError, fields, replace
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from reminder_repository import (
    ReminderOccurrence,
    ReminderOccurrenceConflict,
    ReminderOccurrenceState,
    ReminderSourceKind,
)


NOW = datetime(2026, 12, 30, 9, 0, tzinfo=timezone.utc)


def _user_occurrence(**overrides):
    values = {
        "occurrence_id": uuid4(),
        "delivery_key": "user:42:2026-12-30T09:00:00+00:00:r3",
        "source_kind": ReminderSourceKind.USER,
        "source_id": "42",
        "user_id": 42,
        "scheduled_at": NOW,
        "schedule_revision": 3,
        "task_revision": None,
        "external_operation_id": None,
        "occurrence_state": ReminderOccurrenceState.ACTIVE,
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(overrides)
    return ReminderOccurrence(**values)


def test_user_occurrence_has_user_source_and_no_task_revision():
    occurrence = _user_occurrence()

    assert occurrence.source_kind is ReminderSourceKind.USER
    assert occurrence.source_id == "42"
    assert occurrence.user_id == 42
    assert occurrence.task_revision is None


def test_task_occurrence_requires_task_revision_and_task_source_id():
    occurrence = _user_occurrence(
        delivery_key="task:task-7:2026-12-30T09:00:00+00:00:r3:t5",
        source_kind=ReminderSourceKind.TASK,
        source_id="task-7",
        task_revision=5,
    )

    assert occurrence.source_kind is ReminderSourceKind.TASK
    assert occurrence.source_id == "task-7"
    assert occurrence.task_revision == 5


@pytest.mark.parametrize(
    "changes",
    [
        {"user_id": 0},
        {"source_id": ""},
        {"schedule_revision": 0},
        {"task_revision": 0, "source_kind": ReminderSourceKind.TASK, "source_id": "task-7"},
        {"task_revision": 1},
        {"scheduled_at": datetime(2026, 12, 30, 9, 0)},
    ],
)
def test_occurrence_rejects_invalid_identity_or_revision(changes):
    with pytest.raises((TypeError, ValueError)):
        _user_occurrence(**changes)


def test_occurrence_operation_link_is_nullable_then_immutable():
    occurrence = _user_occurrence()
    operation_id = uuid4()

    linked = occurrence.link_external_operation(operation_id)
    assert linked.external_operation_id == operation_id
    assert occurrence.external_operation_id is None
    assert linked.link_external_operation(operation_id) == linked

    with pytest.raises(ReminderOccurrenceConflict, match="already linked"):
        linked.link_external_operation(uuid4())


def test_occurrence_state_is_limited_to_domain_projection_states():
    occurrence = _user_occurrence(
        occurrence_state=ReminderOccurrenceState.SUPERSEDED
    )

    assert occurrence.occurrence_state is ReminderOccurrenceState.SUPERSEDED
    assert {state.value for state in ReminderOccurrenceState} == {
        "active", "superseded", "cancelled"
    }


def test_occurrence_snapshot_is_immutable():
    occurrence = _user_occurrence()

    with pytest.raises(FrozenInstanceError):
        occurrence.external_operation_id = uuid4()


def test_occurrence_contract_has_no_provider_attempt_or_outcome_authority():
    names = {field.name for field in fields(ReminderOccurrence)}

    assert names == {
        "occurrence_id",
        "delivery_key",
        "source_kind",
        "source_id",
        "user_id",
        "scheduled_at",
        "schedule_revision",
        "task_revision",
        "external_operation_id",
        "occurrence_state",
        "created_at",
        "updated_at",
    }
    forbidden = {
        "lease_id", "lease_token", "lease_owner", "lease_expires_at",
        "fence_version", "fencing_version", "attempt_count", "retry_count",
        "dispatch_started_at", "delivered_at", "telegram_message_id",
        "provider_status", "delivery_state", "receipt",
    }
    assert names.isdisjoint(forbidden)
