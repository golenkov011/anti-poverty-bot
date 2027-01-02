"""Deterministic reminder occurrence and ExternalOperation identity helpers."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID, NAMESPACE_URL, uuid5

from external_operation import (
    REMINDER_SEND_OPERATION_TYPE,
    ExternalOperationStatus,
    ExternalOperationDomain,
    ExternalOperationEnvelope,
)
from generation_models import GenerationOperationFingerprint
from external_operation_coordinator import ExternalOperationCoordinator
from reminder_repository import (
    ReminderDispatchSourceSnapshot,
    ReminderOccurrence,
    ReminderOccurrenceState,
    ReminderSourceKind,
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
    scheduled_at = (
        snapshot.scheduled_at.astimezone(timezone.utc)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )
    return (
        f"{snapshot.source_kind.value}:{snapshot.source_id}:"
        f"{scheduled_at}:{snapshot.schedule_revision}:{task_revision}"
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


def _coordinator(uow, *, now: datetime) -> ExternalOperationCoordinator:
    def lease_policy(domain, operation_type):
        if domain is not ExternalOperationDomain.OPERATIONAL or operation_type != REMINDER_SEND_OPERATION_TYPE:
            raise ValueError("unsupported reminder operation lease policy")
        return timedelta(minutes=5)

    # Only caller-owned *_in methods are used; no standalone repository operation
    # is permitted from the reminder dispatch path.
    return ExternalOperationCoordinator(
        uow.external_operations,
        clock=lambda: now,
        lease_policy=lease_policy,
    )


def prepare_occurrence_claim(
    transaction_manager,
    *,
    user_id: int,
    source_kind: ReminderSourceKind,
    source_id: str,
    privacy_version: str,
    now: datetime,
    owner_id: str,
) -> ReminderDispatchClaim | None:
    """Materialize, validate, prepare and claim one due occurrence in one UoW."""
    with transaction_manager.reminder_dispatch_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(user_id)
        snapshot = uow.source.get_due_snapshot(
            user_id=user_id, source_kind=source_kind, source_id=source_id,
            privacy_version=privacy_version, now=now,
        )
        if snapshot is None:
            return None

        candidate = occurrence_for(snapshot, now=now)
        occurrence = uow.occurrences.insert_occurrence_if_absent(candidate)
        occurrence = uow.occurrences.lock_occurrence(occurrence.occurrence_id)
        if occurrence.occurrence_state is not ReminderOccurrenceState.ACTIVE:
            return None

        coordinator = _coordinator(uow, now=now)
        operation = None
        if occurrence.external_operation_id is not None:
            operation = uow.external_operations.get_operation(occurrence.external_operation_id)
            if operation is None:
                raise RuntimeError("linked reminder ExternalOperation is missing")

            if operation.status is ExternalOperationStatus.CLAIMED:
                if operation.lease_expires_at is not None and operation.lease_expires_at > now:
                    current = uow.source.get_dispatch_snapshot(
                        occurrence.occurrence_id, privacy_version=privacy_version, now=now,
                    )
                    if current is None:
                        uow.external_operations.release_claimed_operation_if_not_started(
                            operation_id=operation.envelope.operation_id, now=now,
                        )
                        uow.occurrences.transition_occurrence_state(
                            occurrence.occurrence_id,
                            expected_state=ReminderOccurrenceState.ACTIVE,
                            target_state=ReminderOccurrenceState.SUPERSEDED,
                        )
                    return None
                operation = uow.external_operations.release_claimed_operation_if_not_started(
                    operation_id=operation.envelope.operation_id, now=now,
                )
            elif operation.status is ExternalOperationStatus.RUNNING:
                if operation.lease_expires_at is not None and operation.lease_expires_at <= now:
                    coordinator.expire_running_in(
                        uow.external_operations, operation.envelope.operation_id,
                        actor_ref_hash=None,
                    )
                return None
            elif operation.status is ExternalOperationStatus.SUCCEEDED:
                uow.source.advance_after_success(occurrence.occurrence_id, now=now)
                return None
            elif operation.status not in {
                ExternalOperationStatus.PREPARED,
                ExternalOperationStatus.RETRYABLE_FAILURE,
            }:
                return None

        current = uow.source.get_dispatch_snapshot(
            occurrence.occurrence_id, privacy_version=privacy_version, now=now,
        )
        if current is None:
            if operation is not None and operation.status is ExternalOperationStatus.PREPARED:
                coordinator.mark_needs_review_in(
                    uow.external_operations,
                    operation.envelope.operation_id,
                    actor_ref_hash=None,
                )
            uow.occurrences.transition_occurrence_state(
                occurrence.occurrence_id,
                expected_state=ReminderOccurrenceState.ACTIVE,
                target_state=ReminderOccurrenceState.SUPERSEDED,
            )
            return None

        if operation is None:
            envelope = envelope_for(occurrence, now=now)
            operation = coordinator.prepare_in(
                uow.external_operations, envelope, actor_ref_hash=None,
            )
            uow.occurrences.link_external_operation(
                occurrence.occurrence_id, operation.envelope.operation_id,
            )

        operation, lease = coordinator.claim_in(
            uow.external_operations, operation.envelope.operation_id,
            owner_id=owner_id, actor_ref_hash=None,
        )
        return ReminderDispatchClaim(
            occurrence_id=occurrence.occurrence_id,
            operation_id=operation.envelope.operation_id,
            lease_token=lease.lease_token,
            fencing_version=lease.fencing_version,
            user_id=user_id,
            source_kind=source_kind.value,
            source_id=source_id,
        )


def authorize_and_mark_running(
    transaction_manager,
    claim: ReminderDispatchClaim,
    *,
    privacy_version: str,
    now: datetime,
) -> ReminderDispatchSourceSnapshot | None:
    """Revalidate the exact source and persist RUNNING before provider I/O."""
    with transaction_manager.reminder_dispatch_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(claim.user_id)
        occurrence = uow.occurrences.lock_occurrence(claim.occurrence_id)
        if occurrence.external_operation_id != claim.operation_id:
            raise RuntimeError("reminder occurrence operation binding changed")
        operation = uow.external_operations.get_operation(claim.operation_id)
        if operation is None or operation.status is not ExternalOperationStatus.CLAIMED:
            return None
        if (
            operation.lease_token != claim.lease_token
            or operation.fencing_version != claim.fencing_version
            or operation.lease_expires_at is None
            or operation.lease_expires_at <= now
        ):
            return None
        snapshot = uow.source.get_dispatch_snapshot(
            claim.occurrence_id, privacy_version=privacy_version, now=now,
        )
        if snapshot is None:
            uow.external_operations.release_claimed_operation_if_not_started(
                operation_id=claim.operation_id, now=now,
            )
            uow.occurrences.transition_occurrence_state(
                claim.occurrence_id,
                expected_state=ReminderOccurrenceState.ACTIVE,
                target_state=ReminderOccurrenceState.SUPERSEDED,
            )
            uow.occurrences.purge_after_blocked_dispatch(claim.occurrence_id)
            return None
        _coordinator(uow, now=now).mark_running_in(
            uow.external_operations, claim.operation_id,
            lease_token=claim.lease_token,
            fencing_version=claim.fencing_version,
            actor_ref_hash=None,
        )
        return snapshot


def finalize_reminder_success(
    transaction_manager,
    claim: ReminderDispatchClaim,
    *,
    now: datetime,
) -> bool:
    """Commit provider success and its source schedule projection atomically."""
    with transaction_manager.reminder_dispatch_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(claim.user_id)
        occurrence = uow.occurrences.lock_occurrence(claim.occurrence_id)
        if occurrence.external_operation_id != claim.operation_id:
            raise RuntimeError("reminder occurrence operation binding changed")
        operation = uow.external_operations.get_operation(claim.operation_id)
        if operation is None or operation.status is not ExternalOperationStatus.RUNNING:
            return False
        if operation.lease_token != claim.lease_token or operation.fencing_version != claim.fencing_version:
            return False
        coordinator = _coordinator(uow, now=now)
        coordinator.finish_in(
            uow.external_operations, claim.operation_id,
            target=ExternalOperationStatus.SUCCEEDED,
            lease_token=claim.lease_token,
            fencing_version=claim.fencing_version,
            actor_ref_hash=None,
        )
        advanced = uow.source.advance_after_success(claim.occurrence_id, now=now)
        uow.occurrences.purge_after_blocked_dispatch(claim.occurrence_id)
        return advanced


def finalize_reminder_unknown(
    transaction_manager,
    claim: ReminderDispatchClaim,
    *,
    now: datetime,
) -> None:
    """Quarantine an ambiguous Telegram outcome; never advance or auto-resend."""
    with transaction_manager.reminder_dispatch_unit_of_work() as uow:
        uow.authorization_fence.lock_authorization_fence(claim.user_id)
        occurrence = uow.occurrences.lock_occurrence(claim.occurrence_id)
        if occurrence.external_operation_id != claim.operation_id:
            raise RuntimeError("reminder occurrence operation binding changed")
        operation = uow.external_operations.get_operation(claim.operation_id)
        if operation is None or operation.status is not ExternalOperationStatus.RUNNING:
            return
        if operation.lease_token != claim.lease_token or operation.fencing_version != claim.fencing_version:
            return
        _coordinator(uow, now=now).finish_in(
            uow.external_operations, claim.operation_id,
            target=ExternalOperationStatus.UNKNOWN,
            lease_token=claim.lease_token,
            fencing_version=claim.fencing_version,
            actor_ref_hash=None,
        )
        uow.occurrences.purge_after_blocked_dispatch(claim.occurrence_id)


def recover_active_occurrence(
    transaction_manager,
    occurrence_id: UUID,
    *,
    privacy_version: str,
    now: datetime,
) -> None:
    """Recover a due occurrence without ever retrying an ambiguous RUNNING send."""
    with transaction_manager.reminder_dispatch_unit_of_work() as uow:
        candidate = uow.occurrences.get_occurrence(occurrence_id)
        if candidate is None or candidate.occurrence_state is not ReminderOccurrenceState.ACTIVE:
            return
        uow.authorization_fence.lock_authorization_fence(candidate.user_id)
        occurrence = uow.occurrences.lock_occurrence(occurrence_id)
        if occurrence.occurrence_state is not ReminderOccurrenceState.ACTIVE:
            return

        coordinator = _coordinator(uow, now=now)
        operation = None
        if occurrence.external_operation_id is not None:
            operation = uow.external_operations.get_operation(occurrence.external_operation_id)
            if operation is None:
                raise RuntimeError("linked reminder ExternalOperation is missing")

            if operation.status is ExternalOperationStatus.RUNNING:
                if operation.lease_expires_at is None:
                    raise RuntimeError("RUNNING reminder operation has no lease expiry")
                if operation.lease_expires_at <= now:
                    coordinator.expire_running_in(
                        uow.external_operations, operation.envelope.operation_id,
                        actor_ref_hash=None,
                    )
                uow.occurrences.purge_after_blocked_dispatch(occurrence_id)
                return

            if operation.status is ExternalOperationStatus.SUCCEEDED:
                uow.source.advance_after_success(occurrence_id, now=now)
                uow.occurrences.purge_after_blocked_dispatch(occurrence_id)
                return

            if operation.status is ExternalOperationStatus.CLAIMED:
                if operation.lease_expires_at is None:
                    raise RuntimeError("CLAIMED reminder operation has no lease expiry")
                if operation.lease_expires_at > now:
                    snapshot = uow.source.get_dispatch_snapshot(
                        occurrence_id, privacy_version=privacy_version, now=now,
                    )
                    if snapshot is not None:
                        return
                uow.external_operations.release_claimed_operation_if_not_started(
                    operation_id=operation.envelope.operation_id, now=now,
                )
                operation = None

            elif operation.status not in {
                ExternalOperationStatus.PREPARED,
                ExternalOperationStatus.RETRYABLE_FAILURE,
            }:
                uow.occurrences.purge_after_blocked_dispatch(occurrence_id)
                return

        snapshot = uow.source.get_dispatch_snapshot(
            occurrence_id, privacy_version=privacy_version, now=now,
        )
        if snapshot is not None:
            return

        if operation is not None and operation.status is ExternalOperationStatus.PREPARED:
            coordinator.mark_needs_review_in(
                uow.external_operations,
                operation.envelope.operation_id,
                actor_ref_hash=None,
            )
        uow.occurrences.transition_occurrence_state(
            occurrence_id,
            expected_state=ReminderOccurrenceState.ACTIVE,
            target_state=ReminderOccurrenceState.SUPERSEDED,
        )
        uow.occurrences.purge_after_blocked_dispatch(occurrence_id)
