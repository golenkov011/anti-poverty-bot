"""SQLite persistence for reminder occurrence identity and projection only.

This adapter never owns provider leases, attempts, Telegram outcomes or recovery.
It is bound to the caller-owned REMINDER_DISPATCH transaction.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from external_operation import (
    ClaimNotStartedProof,
    ExternalOperationDomain,
    ExternalOperationEnvelope,
    ExternalOperationRecord,
    ExternalOperationStatus,
    VerifiedExternalOperationEvidence,
    claim_external_operation,
    expire_running_external_operation,
    finish_external_operation,
    mark_external_operation_needs_review,
    mark_external_operation_running,
    reconcile_external_operation,
    release_expired_claimed_external_operation,
)
from external_operation_repository import (
    ExternalOperationAuditEvent,
    ExternalOperationLease,
)
from generation_models import GenerationConflict, GenerationOperationFingerprint

from reminder_repository import (
    ReminderOccurrence,
    ReminderOccurrenceConflict,
    ReminderOccurrenceState,
    ReminderSourceKind,
)
from sqlite_transaction_lock_order import SQLiteTransactionLockOrder


def _require_transaction(connection: sqlite3.Connection) -> None:
    if not connection.in_transaction:
        raise RuntimeError("SQLite reminder capability requires its owning transaction")


def _dump_dt(value: datetime) -> str:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("reminder timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _load_dt(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("stored reminder timestamp is not timezone-aware")
    return parsed


def _row_dict(cursor: sqlite3.Cursor, row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    if isinstance(row, sqlite3.Row):
        return dict(row)
    return dict(zip((item[0] for item in cursor.description or ()), row))


def _occurrence_from_row(row: dict[str, Any]) -> ReminderOccurrence:
    return ReminderOccurrence(
        occurrence_id=UUID(row["occurrence_id"]),
        delivery_key=row["delivery_key"],
        source_kind=ReminderSourceKind(row["source_kind"]),
        source_id=row["source_id"],
        user_id=row["user_id"],
        scheduled_at=_load_dt(row["scheduled_at"]),
        schedule_revision=row["schedule_revision"],
        task_revision=row["task_revision"],
        external_operation_id=(
            UUID(row["external_operation_id"]) if row["external_operation_id"] else None
        ),
        occurrence_state=ReminderOccurrenceState(row["occurrence_state"]),
        created_at=_load_dt(row["created_at"]),
        updated_at=_load_dt(row["updated_at"]),
    )


class SQLiteReminderOccurrenceCapability:
    """Occurrence repository requiring the same user's fence before mutation."""

    def __init__(
        self, connection: sqlite3.Connection, order: SQLiteTransactionLockOrder
    ) -> None:
        self._connection = connection
        self._order = order

    def assert_reminder_fence_locked(self, user_id: int) -> None:
        _require_transaction(self._connection)
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.fence_user_id != user_id:
            raise RuntimeError("reminder occurrence access requires the same user's authorization fence first")

    def _require_occurrence_lock(self, occurrence_id: UUID) -> ReminderOccurrence:
        if not isinstance(occurrence_id, UUID):
            raise TypeError("occurrence_id must be a UUID")
        if self._order.occurrence_id != str(occurrence_id):
            raise RuntimeError("reminder occurrence must be locked after its authorization fence")
        current = self.get_occurrence(occurrence_id)
        if current is None:
            raise LookupError("reminder occurrence not found")
        if current.user_id != self._order.occurrence_user_id:
            raise RuntimeError("reminder occurrence lock owner changed")
        return current

    def list_due_occurrences(
        self, *, now: datetime, limit: int = 100
    ) -> tuple[ReminderOccurrence, ...]:
        _require_transaction(self._connection)
        now_text = _dump_dt(now)
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        cursor = self._connection.execute(
            "SELECT * FROM reminder_deliveries "
            "WHERE occurrence_state='active' AND scheduled_at<=? "
            "ORDER BY scheduled_at,occurrence_id LIMIT ?",
            (now_text, limit),
        )
        return tuple(_occurrence_from_row(row) for row in (
            _row_dict(cursor, item) for item in cursor.fetchall()
        ))

    def get_occurrence(self, occurrence_id: UUID) -> ReminderOccurrence | None:
        _require_transaction(self._connection)
        if not isinstance(occurrence_id, UUID):
            raise TypeError("occurrence_id must be a UUID")
        cursor = self._connection.execute(
            "SELECT * FROM reminder_deliveries WHERE occurrence_id=?",
            (str(occurrence_id),),
        )
        row = _row_dict(cursor, cursor.fetchone())
        return _occurrence_from_row(row) if row is not None else None

    def lock_occurrence(self, occurrence_id: UUID) -> ReminderOccurrence:
        _require_transaction(self._connection)
        if not isinstance(occurrence_id, UUID):
            raise TypeError("occurrence_id must be a UUID")
        if self._order.fence_user_id is None:
            raise RuntimeError("authorization fence must be acquired before reminder occurrence")
        if self._order.occurrence_id not in (None, str(occurrence_id)):
            raise RuntimeError("one reminder transaction cannot lock multiple occurrences")
        current = self.get_occurrence(occurrence_id)
        if current is None:
            raise LookupError("reminder occurrence not found")
        if current.user_id != self._order.fence_user_id:
            raise RuntimeError("reminder occurrence owner does not match the locked authorization fence")
        self._order.occurrence_id = str(occurrence_id)
        self._order.occurrence_user_id = current.user_id
        self._order.occurrence_operation_id = (
            str(current.external_operation_id) if current.external_operation_id else None
        )
        self._order.pending_operation_id = None
        return current

    def insert_occurrence_if_absent(
        self, occurrence: ReminderOccurrence
    ) -> ReminderOccurrence:
        _require_transaction(self._connection)
        if not isinstance(occurrence, ReminderOccurrence):
            raise TypeError("occurrence must be a ReminderOccurrence")
        self.assert_reminder_fence_locked(occurrence.user_id)
        if self._order.fence_dispatch_blocked is not False:
            raise RuntimeError("reminder occurrence creation is blocked by the authorization fence")
        try:
            self._connection.execute(
                "INSERT INTO reminder_deliveries "
                "(occurrence_id,delivery_key,source_kind,source_id,user_id,scheduled_at,"
                "schedule_revision,task_revision,external_operation_id,occurrence_state,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(delivery_key) DO NOTHING",
                (
                    str(occurrence.occurrence_id), occurrence.delivery_key,
                    occurrence.source_kind.value, occurrence.source_id, occurrence.user_id,
                    _dump_dt(occurrence.scheduled_at), occurrence.schedule_revision,
                    occurrence.task_revision,
                    str(occurrence.external_operation_id) if occurrence.external_operation_id else None,
                    occurrence.occurrence_state.value, _dump_dt(occurrence.created_at),
                    _dump_dt(occurrence.updated_at),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ReminderOccurrenceConflict("reminder occurrence identity conflicts with persisted data") from exc
        cursor = self._connection.execute(
            "SELECT * FROM reminder_deliveries WHERE delivery_key=?", (occurrence.delivery_key,)
        )
        row = _row_dict(cursor, cursor.fetchone())
        if row is None:
            raise ReminderOccurrenceConflict("reminder occurrence insert did not produce a row")
        persisted = _occurrence_from_row(row)
        if (
            persisted.occurrence_id != occurrence.occurrence_id
            or persisted.source_kind is not occurrence.source_kind
            or persisted.source_id != occurrence.source_id
            or persisted.user_id != occurrence.user_id
            or persisted.scheduled_at != occurrence.scheduled_at
            or persisted.schedule_revision != occurrence.schedule_revision
            or persisted.task_revision != occurrence.task_revision
        ):
            raise ReminderOccurrenceConflict("delivery key already belongs to a different occurrence")
        return persisted

    def link_external_operation(
        self, occurrence_id: UUID, operation_id: UUID
    ) -> ReminderOccurrence:
        if not isinstance(operation_id, UUID):
            raise TypeError("operation_id must be a UUID")
        current = self._require_occurrence_lock(occurrence_id)
        pending = self._order.pending_operation_id
        if pending is not None and pending != str(operation_id):
            raise ReminderOccurrenceConflict("operation ID does not match the prepared reminder occurrence operation")
        if self._order.occurrence_operation_id not in (None, str(operation_id)):
            raise ReminderOccurrenceConflict("reminder occurrence is already bound to another ExternalOperation")
        linked = current.link_external_operation(operation_id)
        if linked is current:
            self._order.occurrence_operation_id = str(operation_id)
            self._order.pending_operation_id = None
            return current
        cursor = self._connection.execute(
            "UPDATE reminder_deliveries SET external_operation_id=?,updated_at=? "
            "WHERE occurrence_id=? AND external_operation_id IS NULL",
            (str(operation_id), _dump_dt(current.updated_at), str(occurrence_id)),
        )
        if cursor.rowcount != 1:
            refreshed = self.get_occurrence(occurrence_id)
            if refreshed is None or refreshed.external_operation_id != operation_id:
                raise ReminderOccurrenceConflict("reminder occurrence operation link compare-and-swap failed")
            self._order.occurrence_operation_id = str(operation_id)
            self._order.pending_operation_id = None
            return refreshed
        self._order.occurrence_operation_id = str(operation_id)
        self._order.pending_operation_id = None
        return linked

    def transition_occurrence_state(
        self, occurrence_id: UUID, *,
        expected_state: ReminderOccurrenceState,
        target_state: ReminderOccurrenceState,
    ) -> bool:
        if not isinstance(expected_state, ReminderOccurrenceState) or not isinstance(
            target_state, ReminderOccurrenceState
        ):
            raise TypeError("occurrence states must be ReminderOccurrenceState values")
        current = self._require_occurrence_lock(occurrence_id)
        if current.occurrence_state is not expected_state:
            return False
        if expected_state is target_state:
            return True
        if expected_state is not ReminderOccurrenceState.ACTIVE or target_state is ReminderOccurrenceState.ACTIVE:
            raise ValueError("terminal reminder occurrence states cannot be reopened or changed")
        cursor = self._connection.execute(
            "UPDATE reminder_deliveries SET occurrence_state=? "
            "WHERE occurrence_id=? AND occurrence_state=?",
            (target_state.value, str(occurrence_id), expected_state.value),
        )
        return cursor.rowcount == 1


class SQLiteReminderExternalOperationCapability:
    """Reminder-only ExternalOperation persistence; caller owns the transaction.

    Every operation requires the same user's Authorization Fence and one locked
    reminder occurrence. This capability never reads or mutates payment rows.
    """

    def __init__(self, connection: sqlite3.Connection, order: SQLiteTransactionLockOrder) -> None:
        self._connection = connection
        self._order = order

    def _require_occurrence_scope(self, user_id: int | None = None) -> None:
        _require_transaction(self._connection)
        if self._order.fence_user_id is None or self._order.fence_dispatch_blocked is not False:
            raise RuntimeError("an unblocked Authorization Fence must be locked first")
        if self._order.occurrence_id is None or self._order.occurrence_user_id != self._order.fence_user_id:
            raise RuntimeError("a reminder occurrence must be locked after its Authorization Fence")
        if (
            self._order.occurrence_operation_id is None
            and self._order.pending_operation_id is None
        ):
            # A fresh operation may be inserted for this locked occurrence; reads
            # and transitions still require an exact operation-to-occurrence link.
            pass
        if user_id is not None and user_id != self._order.fence_user_id:
            raise RuntimeError("reminder ExternalOperation belongs to another user")

    def assert_reminder_fence_locked(self, user_id: int) -> None:
        self._require_occurrence_scope(user_id)

    def _read(self, operation_id: UUID) -> ExternalOperationRecord | None:
        self._require_occurrence_scope()
        if not isinstance(operation_id, UUID):
            raise TypeError("operation_id must be a UUID")
        cursor = self._connection.execute(
            "SELECT * FROM external_operations WHERE operation_id=?", (str(operation_id),)
        )
        row = _row_dict(cursor, cursor.fetchone())
        if row is None:
            return None
        record = self._record_from_row(row)
        self._validate_reminder_record(record)
        allowed = {self._order.occurrence_operation_id, self._order.pending_operation_id}
        if str(operation_id) not in allowed:
            raise RuntimeError("ExternalOperation is not linked to the locked reminder occurrence")
        return record

    def _validate_reminder_record(self, record: ExternalOperationRecord) -> None:
        envelope = record.envelope
        if (
            envelope.domain is not ExternalOperationDomain.OPERATIONAL
            or envelope.operation_type != "telegram_reminder_send"
            or envelope.user_id != self._order.occurrence_user_id
            or envelope.generation_id is not None
            or envelope.external_reference_hash is not None
            or envelope.workflow_id is not None
        ):
            raise ValueError("reminder capability cannot access a non-reminder ExternalOperation")

    @staticmethod
    def _record_from_row(row: dict[str, Any]) -> ExternalOperationRecord:
        envelope = ExternalOperationEnvelope(
            operation_id=UUID(row["operation_id"]),
            domain=ExternalOperationDomain(row["domain"]),
            operation_type=row["operation_type"],
            provider=row["provider"],
            fingerprint=GenerationOperationFingerprint(row["fingerprint_hash"]),
            created_at=_load_dt(row["envelope_created_at"]),
            user_id=row["user_id"],
            generation_id=UUID(row["generation_id"]) if row["generation_id"] else None,
            external_reference_hash=row["external_reference_hash"],
            reference_algorithm_version=row["reference_algorithm_version"],
            reference_key_version=row["reference_key_version"],
            fingerprint_schema_version=row["fingerprint_schema_version"],
            workflow_id=UUID(row["workflow_id"]) if row["workflow_id"] else None,
        )
        return ExternalOperationRecord(
            envelope=envelope,
            status=ExternalOperationStatus(row["status"]),
            attempt_count=row["attempt_count"],
            fencing_version=row["fencing_version"],
            created_at=_load_dt(row["created_at"]),
            updated_at=_load_dt(row["updated_at"]),
            lease_owner=row["lease_owner"],
            lease_token=UUID(row["lease_token"]) if row["lease_token"] else None,
            lease_expires_at=_load_dt(row["lease_expires_at"]),
            completed_at=_load_dt(row["completed_at"]),
        )

    @staticmethod
    def _operation_values(record: ExternalOperationRecord) -> tuple[Any, ...]:
        envelope = record.envelope
        return (
            str(envelope.operation_id), envelope.domain.value, envelope.operation_type,
            envelope.provider, envelope.user_id,
            str(envelope.generation_id) if envelope.generation_id else None,
            envelope.external_reference_hash, envelope.reference_algorithm_version,
            envelope.reference_key_version, envelope.fingerprint.value,
            envelope.fingerprint_schema_version,
            str(envelope.workflow_id) if envelope.workflow_id else None,
            record.status.value, record.attempt_count, record.fencing_version,
            record.lease_owner, str(record.lease_token) if record.lease_token else None,
            _dump_dt(record.lease_expires_at) if record.lease_expires_at else None,
            _dump_dt(record.created_at), _dump_dt(envelope.created_at),
            _dump_dt(record.updated_at),
            _dump_dt(record.completed_at) if record.completed_at else None,
        )

    def _check_audit(
        self, event: ExternalOperationAuditEvent, record: ExternalOperationRecord,
        *, prior: ExternalOperationStatus | None, resulting: ExternalOperationStatus,
    ) -> None:
        if (
            event.operation_id != record.envelope.operation_id
            or event.domain is not ExternalOperationDomain.OPERATIONAL
            or event.prior_status is not prior
            or event.resulting_status is not resulting
        ):
            raise ValueError("audit event does not match reminder ExternalOperation transition")

    def _append_audit(self, event: ExternalOperationAuditEvent) -> None:
        values = (
            str(event.event_id), str(event.operation_id), event.domain.value,
            event.action_code, event.prior_status.value if event.prior_status else None,
            event.resulting_status.value, event.actor_ref_hash, event.evidence_ref_hash,
            _dump_dt(event.created_at),
        )
        cursor = self._connection.execute(
            "SELECT operation_id,domain,action_code,prior_status,resulting_status,"
            "actor_ref_hash,evidence_ref_hash,created_at "
            "FROM external_operation_audit_events WHERE event_id=?",
            (str(event.event_id),),
        )
        existing = cursor.fetchone()
        if existing is not None:
            if tuple(existing) != values[1:]:
                raise ValueError("ExternalOperation audit event ID already has different content")
            return
        self._connection.execute(
            "INSERT INTO external_operation_audit_events "
            "(event_id,operation_id,domain,action_code,prior_status,resulting_status,"
            "actor_ref_hash,evidence_ref_hash,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            values,
        )

    def _persist_transition(
        self, current: ExternalOperationRecord, updated: ExternalOperationRecord,
        *, expected_status: ExternalOperationStatus, expected_fencing_version: int,
        expected_lease_token: UUID | None, audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        self._check_audit(audit_event, updated, prior=current.status, resulting=updated.status)
        values = self._operation_values(updated)
        sql = (
            "UPDATE external_operations SET domain=?,operation_type=?,provider=?,user_id=?,"
            "generation_id=?,external_reference_hash=?,reference_algorithm_version=?,"
            "reference_key_version=?,fingerprint_hash=?,fingerprint_schema_version=?,"
            "workflow_id=?,status=?,attempt_count=?,fencing_version=?,lease_owner=?,"
            "lease_token=?,lease_expires_at=?,created_at=?,envelope_created_at=?,updated_at=?,"
            "completed_at=? WHERE operation_id=? AND status=? AND fencing_version=?"
        )
        params = values[1:] + (
            str(current.envelope.operation_id), expected_status.value, expected_fencing_version,
        )
        if expected_lease_token is not None:
            sql += " AND lease_token=?"
            params += (str(expected_lease_token),)
        cursor = self._connection.execute(sql, params)
        if cursor.rowcount != 1:
            raise GenerationConflict("reminder ExternalOperation compare-and-swap failed")
        self._append_audit(audit_event)
        return updated

    def get_operation(self, operation_id: UUID) -> ExternalOperationRecord | None:
        return self._read(operation_id)

    def insert_operation(
        self, record: ExternalOperationRecord, *, audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        self._require_occurrence_scope(record.envelope.user_id)
        self._validate_reminder_record(record)
        if record.status is not ExternalOperationStatus.PREPARED or record.attempt_count != 0 or record.fencing_version != 0:
            raise ValueError("new reminder ExternalOperation must start PREPARED with zero attempts/fence")
        self._check_audit(audit_event, record, prior=None, resulting=record.status)
        if self._order.occurrence_operation_id is not None or self._order.pending_operation_id is not None:
            raise RuntimeError("locked reminder occurrence already has an ExternalOperation")
        if self._read(record.envelope.operation_id) is not None:
            raise ValueError("reminder ExternalOperation ID already exists")
        self._connection.execute(
            "INSERT INTO external_operations "
            "(operation_id,domain,operation_type,provider,user_id,generation_id,"
            "external_reference_hash,reference_algorithm_version,reference_key_version,"
            "fingerprint_hash,fingerprint_schema_version,workflow_id,status,attempt_count,"
            "fencing_version,lease_owner,lease_token,lease_expires_at,created_at,"
            "envelope_created_at,updated_at,completed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            self._operation_values(record),
        )
        self._append_audit(audit_event)
        self._order.pending_operation_id = str(record.envelope.operation_id)
        return record

    def claim_operation(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_fencing_version: int, now: datetime, owner_id: str,
        lease_token: UUID, lease_expires_at: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> tuple[ExternalOperationRecord, ExternalOperationLease]:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("reminder ExternalOperation not found")
        if current.status is not expected_status or current.fencing_version != expected_fencing_version:
            raise GenerationConflict("reminder ExternalOperation claim compare-and-swap failed")
        updated = claim_external_operation(
            current, now=now, owner_id=owner_id,
            lease_token=lease_token, lease_expires_at=lease_expires_at,
        )
        result = self._persist_transition(
            current, updated, expected_status=expected_status,
            expected_fencing_version=expected_fencing_version,
            expected_lease_token=None, audit_event=audit_event,
        )
        lease = ExternalOperationLease(
            operation_id=operation_id, owner_id=owner_id, lease_token=lease_token,
            fencing_version=result.fencing_version, expires_at=lease_expires_at,
        )
        return result, lease

    def transition_operation(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_lease_token: UUID, expected_fencing_version: int,
        target: ExternalOperationStatus, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("reminder ExternalOperation not found")
        if current.status is not expected_status or current.fencing_version != expected_fencing_version:
            raise GenerationConflict("reminder ExternalOperation transition compare-and-swap failed")
        if target is ExternalOperationStatus.RUNNING:
            updated = mark_external_operation_running(
                current, now=now, lease_token=expected_lease_token,
                fencing_version=expected_fencing_version,
            )
        else:
            updated = finish_external_operation(
                current, target=target, now=now, lease_token=expected_lease_token,
                fencing_version=expected_fencing_version,
            )
        return self._persist_transition(
            current, updated, expected_status=expected_status,
            expected_fencing_version=expected_fencing_version,
            expected_lease_token=expected_lease_token, audit_event=audit_event,
        )

    def release_expired_claimed_operation(
        self, *, operation_id: UUID, expected_lease_token: UUID,
        expected_fencing_version: int, proof: ClaimNotStartedProof,
        now: datetime, audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("reminder ExternalOperation not found")
        if current.fencing_version != expected_fencing_version or current.lease_token != expected_lease_token:
            raise GenerationConflict("reminder ExternalOperation claim proof is stale")
        updated = release_expired_claimed_external_operation(current, now=now, proof=proof)
        return self._persist_transition(
            current, updated, expected_status=ExternalOperationStatus.CLAIMED,
            expected_fencing_version=expected_fencing_version,
            expected_lease_token=expected_lease_token, audit_event=audit_event,
        )

    def expire_running_operation(
        self, *, operation_id: UUID, expected_lease_token: UUID,
        expected_fencing_version: int, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("reminder ExternalOperation not found")
        updated = expire_running_external_operation(
            current, now=now, expected_lease_token=expected_lease_token,
            expected_fencing_version=expected_fencing_version,
        )
        return self._persist_transition(
            current, updated, expected_status=ExternalOperationStatus.RUNNING,
            expected_fencing_version=expected_fencing_version,
            expected_lease_token=expected_lease_token, audit_event=audit_event,
        )

    def mark_operation_needs_review(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_fencing_version: int, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("reminder ExternalOperation not found")
        if current.status is not expected_status:
            raise GenerationConflict("reminder ExternalOperation review status changed")
        updated = mark_external_operation_needs_review(
            current, now=now, expected_fencing_version=expected_fencing_version,
        )
        return self._persist_transition(
            current, updated, expected_status=expected_status,
            expected_fencing_version=expected_fencing_version,
            expected_lease_token=None, audit_event=audit_event,
        )

    def reconcile_unknown(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_fencing_version: int, target: ExternalOperationStatus,
        evidence: VerifiedExternalOperationEvidence, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("reminder ExternalOperation not found")
        # Reminder sends deliberately have no provider reference identity. The
        # generic verifier therefore cannot prove their outcome; quarantine is
        # the only safe resolution until a reminder-specific verifier is approved.
        updated = reconcile_external_operation(
            current, evidence=evidence, now=now,
            expected_fencing_version=expected_fencing_version,
        )
        if updated.status is not target or current.status is not expected_status:
            raise ValueError("reminder reconciliation target/status does not match verified evidence")
        return self._persist_transition(
            current, updated, expected_status=expected_status,
            expected_fencing_version=expected_fencing_version,
            expected_lease_token=None, audit_event=audit_event,
        )
