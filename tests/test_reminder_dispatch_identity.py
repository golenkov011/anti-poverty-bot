from datetime import datetime, timezone
from uuid import uuid4

from reminder_dispatch import delivery_key_for, envelope_for, occurrence_for
from reminder_repository import ReminderDispatchSourceSnapshot, ReminderSourceKind
from external_operation import ExternalOperationDomain, REMINDER_SEND_OPERATION_TYPE


NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)


def _snapshot(revision=3, task_revision=None):
    return ReminderDispatchSourceSnapshot(
        source_kind=ReminderSourceKind.USER,
        source_id="7", user_id=7, scheduled_at=NOW,
        schedule_revision=revision, task_revision=task_revision,
        interval_hours=24, timezone_name="Europe/Riga", daily_time="09:00",
    )


def test_delivery_key_is_deterministic_and_revision_bound():
    first = _snapshot()
    assert delivery_key_for(first) == delivery_key_for(first)
    assert delivery_key_for(first) != delivery_key_for(_snapshot(revision=4))


def test_occurrence_and_external_operation_ids_are_stable_for_same_schedule():
    snapshot = _snapshot()
    first = occurrence_for(snapshot, now=NOW)
    second = occurrence_for(snapshot, now=NOW)
    assert first.occurrence_id == second.occurrence_id
    assert first.delivery_key == second.delivery_key
    envelope = envelope_for(first, now=NOW)
    assert envelope.operation_id == envelope_for(second, now=NOW).operation_id
    assert envelope.domain is ExternalOperationDomain.OPERATIONAL
    assert envelope.operation_type == REMINDER_SEND_OPERATION_TYPE
    assert envelope.user_id == 7
    assert envelope.generation_id is None
    assert envelope.external_reference_hash is None


def test_task_occurrence_identity_includes_task_revision():
    base = ReminderDispatchSourceSnapshot(
        source_kind=ReminderSourceKind.TASK, source_id="a" * 32, user_id=7,
        scheduled_at=NOW, schedule_revision=2, task_revision=5,
        interval_hours=48, title="Проверить бюджет", due_at=NOW,
    )
    changed = ReminderDispatchSourceSnapshot(
        source_kind=ReminderSourceKind.TASK, source_id="a" * 32, user_id=7,
        scheduled_at=NOW, schedule_revision=2, task_revision=6,
        interval_hours=48, title="Проверить бюджет", due_at=NOW,
    )
    assert delivery_key_for(base) != delivery_key_for(changed)
