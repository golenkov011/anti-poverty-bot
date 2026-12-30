"""Deterministic reminder occurrence and ExternalOperation identity helpers."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID, NAMESPACE_URL, uuid5

from external_operation import (
    REMINDER_SEND_OPERATION_TYPE,
    ExternalOperationDomain,
    ExternalOperationEnvelope,
)
from generation_models import GenerationOperationFingerprint
from reminder_repository import (
    ReminderDispatchSourceSnapshot,
    ReminderOccurrence,
    ReminderOccurrenceState,
)


@dataclass(frozen=True, slots=True)
class ReminderDispatchClaim:
    occurrence_id: UUID
    operation_id: UUID
    lease_token: UUID
    fencing_version: int
    user_id: int
    source_kind: str
    source_id: str


def delivery_key_for(snapshot: ReminderDispatchSourceSnapshot) -> str:
    """Return one stable key for an exact source schedule revision."""
    task_revision = snapshot.task_revision if snapshot.task_revision is not None else 0
    return (
        f"{snapshot.source_kind.value}:{snapshot.source_id}:"
        f"{snapshot.scheduled_at.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")}:"
        f"{snapshot.schedule_revision}:{task_revision}"
    )


def occurrence_for(
    snapshot: ReminderDispatchSourceSnapshot, *, now: datetime
) -> ReminderOccurrence:
    key = delivery_key_for(snapshot)
    occurrence_id = uuid5(NAMESPACE_URL, f"antibednost:reminder-occurrence:{key}")
    return ReminderOccurrence(
        occurrence_id=occurrence_id,
        delivery_key=key,
        source_kind=snapshot.source_kind,
        source_id=snapshot.source_id,
        user_id=snapshot.user_id,
        scheduled_at=snapshot.scheduled_at,
        schedule_revision=snapshot.schedule_revision,
        task_revision=snapshot.task_revision,
        external_operation_id=None,
        occurrence_state=ReminderOccurrenceState.ACTIVE,
        created_at=now,
        updated_at=now,
    )


def envelope_for(
    occurrence: ReminderOccurrence, *, now: datetime
) -> ExternalOperationEnvelope:
    operation_id = uuid5(
        NAMESPACE_URL, f"antibednost:reminder-operation:{occurrence.occurrence_id}"
    )
    fingerprint = hashlib.sha256(occurrence.delivery_key.encode("utf-8")).hexdigest()
    return ExternalOperationEnvelope(
        operation_id=operation_id,
        domain=ExternalOperationDomain.OPERATIONAL,
        operation_type=REMINDER_SEND_OPERATION_TYPE,
        provider="telegram",
        fingerprint=GenerationOperationFingerprint(fingerprint),
        created_at=now,
        user_id=occurrence.user_id,
    )
