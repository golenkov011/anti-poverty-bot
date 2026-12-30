"""SQLite persistence for reminder occurrence identity and projection only.

This adapter never owns provider leases, attempts, Telegram outcomes or recovery.
It is bound to the caller-owned REMINDER_DISPATCH transaction.
"""
from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

from external_operation import (
    ClaimNotStartedProof,
    ExternalOperationDomain,
    ExternalOperationEvidenceError,
    ExternalOperationEnvelope,
    ExternalOperationRecord,
    ExternalOperationStatus,
    VerifiedExternalOperationEvidence,
    claim_external_operation,
    expire_running_external_operation,
    finish_external_operation,
    mark_external_operation_needs_review,
    mark_external_operation_running,
    release_claimed_external_operation_if_not_started,
    _issue_claim_not_started_proof,
)
from external_operation_repository import (
    ExternalOperationAuditEvent,
    ExternalOperationLease,
)
from generation_models import GenerationConflict, GenerationOperationFingerprint

from reminder_repository import (
    ReminderDispatchSourceSnapshot,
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
            "SELECT rd.* FROM reminder_deliveries rd "
            "WHERE rd.occurrence_state='active' AND rd.scheduled_at<=? "
            "AND (rd.external_operation_id IS NULL OR EXISTS ("
            "SELECT 1 FROM external_operations eo "
            "WHERE eo.operation_id=rd.external_operation_id AND ("
            "eo.status IN ('prepared','retryable_failure','succeeded') OR "
            "(eo.status IN ('claimed','running') AND eo.lease_expires_at<=?)"
            "))) "
            "ORDER BY rd.scheduled_at,rd.occurrence_id LIMIT ?",
            (now_text, now_text, limit),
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


    def purge_after_blocked_dispatch(self, occurrence_id: UUID) -> bool:
        """Erase occurrence data after revocation once no provider call is in flight."""
        current = self._require_occurrence_lock(occurrence_id)
        if self._order.fence_dispatch_blocked is not True:
            return False
        if current.external_operation_id is not None:
            operation = self._connection.execute(
                "SELECT status FROM external_operations WHERE operation_id=?",
                (str(current.external_operation_id),),
            ).fetchone()
            if operation is None:
                raise RuntimeError("linked reminder ExternalOperation is missing during privacy purge")
            if operation[0] in {
                ExternalOperationStatus.CLAIMED.value,
                ExternalOperationStatus.RUNNING.value,
            }:
                return False
        cursor = self._connection.execute(
            "DELETE FROM reminder_deliveries WHERE occurrence_id=? AND user_id=?",
            (str(occurrence_id), current.user_id),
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

    def _require_occurrence_scope(
        self, user_id: int | None = None, *, require_unblocked: bool = False
    ) -> None:
        _require_transaction(self._connection)
        if self._order.fence_user_id is None:
            raise RuntimeError("Authorization Fence must be locked first")
        if self._order.occurrence_id is None or self._order.occurrence_user_id != self._order.fence_user_id:
            raise RuntimeError("a reminder occurrence must be locked after its Authorization Fence")
        if user_id is not None and user_id != self._order.fence_user_id:
            raise RuntimeError("reminder ExternalOperation belongs to another user")
        if require_unblocked and self._order.fence_dispatch_blocked is not False:
            raise RuntimeError("new reminder dispatch is blocked by the Authorization Fence")

    def assert_reminder_fence_locked(self, user_id: int) -> None:
        self._require_occurrence_scope(user_id)

    def assert_ready_to_commit(self) -> None:
        _require_transaction(self._connection)
        if self._order.pending_operation_id is not None:
            raise RuntimeError(
                "prepared reminder ExternalOperation must be linked to its occurrence before commit"
            )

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
        if self._order.occurrence_operation_id != str(operation_id):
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
        self._require_occurrence_scope(record.envelope.user_id, require_unblocked=True)
        self._validate_reminder_record(record)
        if record.status is not ExternalOperationStatus.PREPARED or record.attempt_count != 0 or record.fencing_version != 0:
            raise ValueError("new reminder ExternalOperation must start PREPARED with zero attempts/fence")
        self._check_audit(audit_event, record, prior=None, resulting=record.status)
        if self._order.occurrence_operation_id is not None or self._order.pending_operation_id is not None:
            raise RuntimeError("locked reminder occurrence already has an ExternalOperation")
        existing = self._connection.execute(
            "SELECT 1 FROM external_operations WHERE operation_id=?",
            (str(record.envelope.operation_id),),
        ).fetchone()
        if existing is not None:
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
        self._require_occurrence_scope(require_unblocked=True)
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
        if target is ExternalOperationStatus.RUNNING:
            self._require_occurrence_scope(require_unblocked=True)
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
        updated = release_claimed_external_operation_if_not_started(
            current, now=now, proof=proof
        )
        return self._persist_transition(
            current, updated, expected_status=ExternalOperationStatus.CLAIMED,
            expected_fencing_version=expected_fencing_version,
            expected_lease_token=expected_lease_token, audit_event=audit_event,
        )

    def release_claimed_operation_if_not_started(
        self, *, operation_id: UUID, now: datetime, actor_ref_hash: str | None = None
    ) -> ExternalOperationRecord:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("reminder ExternalOperation not found")
        if current.status is not ExternalOperationStatus.CLAIMED:
            raise GenerationConflict("only CLAIMED reminder operations can be recovered")
        if current.lease_token is None or current.lease_expires_at is None:
            raise GenerationConflict("CLAIMED reminder operation has no complete lease")
        running = self._connection.execute(
            "SELECT 1 FROM external_operation_audit_events "
            "WHERE operation_id=? AND resulting_status='running' LIMIT 1",
            (str(operation_id),),
        ).fetchone()
        if running is not None:
            raise ExternalOperationEvidenceError(
                "durable RUNNING evidence forbids claim-not-started recovery"
            )
        claimed = self._connection.execute(
            "SELECT event_id FROM external_operation_audit_events "
            "WHERE operation_id=? AND resulting_status='claimed' "
            "ORDER BY created_at DESC,event_id DESC LIMIT 1",
            (str(operation_id),),
        ).fetchone()
        if claimed is None:
            raise ExternalOperationEvidenceError("durable CLAIMED audit evidence is missing")
        proof_ref_hash = hashlib.sha256(
            f"{operation_id}|{current.lease_token}|{current.fencing_version}|{claimed[0]}".encode("utf-8")
        ).hexdigest()
        proof = _issue_claim_not_started_proof(
            operation_id=operation_id,
            lease_token=current.lease_token,
            fencing_version=current.fencing_version,
            proof_ref_hash=proof_ref_hash,
            issued_at=now,
        )
        updated = release_claimed_external_operation_if_not_started(
            current, now=now, proof=proof
        )
        audit = ExternalOperationAuditEvent(
            event_id=uuid4(), operation_id=operation_id,
            domain=ExternalOperationDomain.OPERATIONAL,
            action_code="operation_claim_released_before_running",
            prior_status=ExternalOperationStatus.CLAIMED,
            resulting_status=ExternalOperationStatus.RETRYABLE_FAILURE,
            actor_ref_hash=actor_ref_hash, evidence_ref_hash=proof_ref_hash,
            created_at=now,
        )
        return self._persist_transition(
            current, updated, expected_status=ExternalOperationStatus.CLAIMED,
            expected_fencing_version=current.fencing_version,
            expected_lease_token=current.lease_token, audit_event=audit,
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
        # Reminder sends deliberately have no provider-reference identity.
        # Generic provider-history evidence cannot resolve their outcome.
        raise ExternalOperationEvidenceError(
            "reminder sends require a reminder-specific verifier; generic reconciliation is forbidden"
        )


class SQLiteReminderDispatchSourceCapability:
    """Read fenced reminder sources and advance them only after a confirmed send."""

    def __init__(self, connection: sqlite3.Connection, order: SQLiteTransactionLockOrder) -> None:
        self._connection = connection
        self._order = order

    def _require_fence(self, user_id: int) -> None:
        _require_transaction(self._connection)
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.fence_user_id != user_id:
            raise RuntimeError("same-user Authorization Fence must be locked first")

    def _has_paid_access(self, user_id: int, privacy_version: str, now: datetime) -> bool:
        if not isinstance(privacy_version, str) or not privacy_version or len(privacy_version) > 128:
            raise ValueError("privacy_version must be bounded and non-empty")
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        fence = self._connection.execute(
            "SELECT dispatch_blocked FROM user_authorization_fences WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if fence is None or bool(fence[0]):
            return False
        consent = self._connection.execute(
            "SELECT 1 FROM privacy_acceptances WHERE user_id=? AND version=?",
            (user_id, privacy_version),
        ).fetchone()
        if consent is None:
            return False
        subscription = self._connection.execute(
            "SELECT expires_at FROM subscriptions WHERE user_id=? AND status='active'",
            (user_id,),
        ).fetchone()
        if subscription is None:
            return False
        expires = datetime.fromisoformat(str(subscription[0]).replace("Z", "+00:00"))
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        return expires > now.astimezone(timezone.utc)

    def _snapshot_from_row(self, row: dict[str, Any], source_kind: ReminderSourceKind) -> ReminderDispatchSourceSnapshot:
        if source_kind is ReminderSourceKind.USER:
            return ReminderDispatchSourceSnapshot(
                source_kind=source_kind, source_id=str(row["user_id"]), user_id=int(row["user_id"]),
                scheduled_at=_load_dt(str(row["next_at"])),
                schedule_revision=int(row["schedule_revision"]),
                task_revision=None, interval_hours=int(row["interval_hours"]),
                timezone_name=str(row["timezone_name"]), daily_time=str(row["daily_time"]),
            )
        return ReminderDispatchSourceSnapshot(
            source_kind=source_kind, source_id=str(row["task_id"]), user_id=int(row["user_id"]),
            scheduled_at=_load_dt(str(row["next_at"])),
            schedule_revision=int(row["schedule_revision"]),
            task_revision=int(row["task_revision"]), interval_hours=int(row["interval_hours"]),
            title=str(row["title"]), due_at=_load_dt(str(row["due_at"])),
        )

    def get_due_snapshot(
        self, *, user_id: int, source_kind: ReminderSourceKind,
        source_id: str, privacy_version: str, now: datetime
    ) -> ReminderDispatchSourceSnapshot | None:
        self._require_fence(user_id)
        if not isinstance(source_kind, ReminderSourceKind):
            raise TypeError("source_kind must be a ReminderSourceKind")
        if not isinstance(source_id, str) or not source_id or source_id != source_id.strip():
            raise ValueError("source_id must be canonical and non-empty")
        if not self._has_paid_access(user_id, privacy_version, now):
            return None
        now_text = _dump_dt(now)
        if source_kind is ReminderSourceKind.USER:
            if source_id != str(user_id):
                raise ValueError("USER source_id must equal user_id")
            cursor = self._connection.execute(
                "SELECT user_id,next_at,schedule_revision,interval_hours,timezone_name,daily_time "
                "FROM user_reminders WHERE user_id=? AND enabled=1 AND next_at<=?",
                (user_id, now_text),
            )
        else:
            cursor = self._connection.execute(
                "SELECT tr.task_id,tr.user_id,tr.next_at,tr.schedule_revision,at.task_revision,"
                "at.title,at.due_at,ur.interval_hours "
                "FROM task_reminders tr JOIN action_tasks at "
                "ON at.task_id=tr.task_id AND at.user_id=tr.user_id "
                "JOIN user_reminders ur ON ur.user_id=tr.user_id "
                "WHERE tr.task_id=? AND tr.user_id=? AND tr.enabled=1 AND ur.enabled=1 "
                "AND at.status='open' AND tr.next_at<=?",
                (source_id, user_id, now_text),
            )
        row = _row_dict(cursor, cursor.fetchone())
        if row is None:
            return None
        snapshot = self._snapshot_from_row(row, source_kind)
        if source_kind is ReminderSourceKind.USER:
            from sqlite_user_data_reminder_capability import SQLiteUserDataReminderSettingsCapability
            SQLiteUserDataReminderSettingsCapability._next_daily_reminder_at(
                now, snapshot.interval_hours, snapshot.timezone_name, snapshot.daily_time
            )
        return snapshot

    def get_dispatch_snapshot(
        self, occurrence_id: UUID, *, privacy_version: str, now: datetime
    ) -> ReminderDispatchSourceSnapshot | None:
        _require_transaction(self._connection)
        if self._order.occurrence_id != str(occurrence_id):
            raise RuntimeError("reminder occurrence must be locked before source validation")
        cursor = self._connection.execute(
            "SELECT * FROM reminder_deliveries WHERE occurrence_id=?",
            (str(occurrence_id),),
        )
        row = _row_dict(cursor, cursor.fetchone())
        if row is None:
            raise LookupError("reminder occurrence not found")
        if row["occurrence_state"] != ReminderOccurrenceState.ACTIVE.value:
            return None
        user_id = int(row["user_id"])
        self._require_fence(user_id)
        if not self._has_paid_access(user_id, privacy_version, now):
            return None
        kind = ReminderSourceKind(row["source_kind"])
        source_id = str(row["source_id"])
        snapshot = self.get_due_snapshot(
            user_id=user_id, source_kind=kind, source_id=source_id,
            privacy_version=privacy_version, now=now,
        )
        if snapshot is None:
            return None
        if (
            snapshot.scheduled_at != _load_dt(str(row["scheduled_at"]))
            or snapshot.schedule_revision != int(row["schedule_revision"])
            or snapshot.task_revision != (
                int(row["task_revision"]) if row["task_revision"] is not None else None
            )
        ):
            return None
        return snapshot

    def advance_after_success(self, occurrence_id: UUID, *, now: datetime) -> bool:
        _require_transaction(self._connection)
        if self._order.occurrence_id != str(occurrence_id):
            raise RuntimeError("reminder occurrence must be locked before source advancement")
        operation_id = self._order.occurrence_operation_id
        if operation_id is None:
            raise RuntimeError("reminder occurrence has no linked ExternalOperation")
        operation = self._connection.execute(
            "SELECT status FROM external_operations WHERE operation_id=?", (operation_id,)
        ).fetchone()
        if operation is None or operation[0] != "succeeded":
            raise RuntimeError("source schedule can advance only after confirmed ExternalOperation success")
        cursor = self._connection.execute(
            "SELECT * FROM reminder_deliveries WHERE occurrence_id=?", (str(occurrence_id),)
        )
        row = _row_dict(cursor, cursor.fetchone())
        if row is None:
            raise LookupError("reminder occurrence not found")
        if row["occurrence_state"] != ReminderOccurrenceState.ACTIVE.value:
            return False
        user_id = int(row["user_id"])
        self._require_fence(user_id)
        if self._order.fence_dispatch_blocked is not False:
            self._connection.execute(
                "UPDATE reminder_deliveries SET occurrence_state='superseded',updated_at=? "
                "WHERE occurrence_id=? AND occurrence_state='active'",
                (_dump_dt(now), str(occurrence_id)),
            )
            return False
        kind = ReminderSourceKind(row["source_kind"])
        scheduled_at = str(row["scheduled_at"])
        revision = int(row["schedule_revision"])
        if kind is ReminderSourceKind.USER:
            settings = self._connection.execute(
                "SELECT interval_hours,timezone_name,daily_time,next_at,schedule_revision,enabled "
                "FROM user_reminders WHERE user_id=?", (user_id,)
            ).fetchone()
            advanced = False
            if (
                settings is not None and bool(settings[5]) and int(settings[4]) == revision
                and _load_dt(str(settings[3])) == _load_dt(scheduled_at)
            ):
                from sqlite_user_data_reminder_capability import SQLiteUserDataReminderSettingsCapability
                next_at = SQLiteUserDataReminderSettingsCapability._next_daily_reminder_at(
                    now, int(settings[0]), str(settings[1]), str(settings[2])
                )
                cursor = self._connection.execute(
                    "UPDATE user_reminders SET next_at=?,updated_at=?,schedule_revision=schedule_revision+1 "
                    "WHERE user_id=? AND enabled=1 AND schedule_revision=? AND next_at=?",
                    (_dump_dt(next_at), _dump_dt(now), user_id, revision, str(settings[3])),
                )
                advanced = cursor.rowcount == 1
        else:
            task_revision = int(row["task_revision"])
            settings = self._connection.execute(
                "SELECT ur.interval_hours,tr.next_at,tr.schedule_revision,tr.enabled,at.task_revision,at.status "
                "FROM task_reminders tr JOIN user_reminders ur ON ur.user_id=tr.user_id "
                "JOIN action_tasks at ON at.task_id=tr.task_id AND at.user_id=tr.user_id "
                "WHERE tr.task_id=? AND tr.user_id=?",
                (str(row["source_id"]), user_id),
            ).fetchone()
            advanced = False
            if (
                settings is not None and bool(settings[3]) and settings[4] == task_revision
                and settings[5] == "open" and int(settings[2]) == revision
                and _load_dt(str(settings[1])) == _load_dt(scheduled_at)
            ):
                next_at = now.astimezone(timezone.utc) + timedelta(hours=int(settings[0]))
                cursor = self._connection.execute(
                    "UPDATE task_reminders SET next_at=?,last_sent_at=?,schedule_revision=schedule_revision+1 "
                    "WHERE task_id=? AND user_id=? AND enabled=1 AND schedule_revision=? AND next_at=? "
                    "AND EXISTS (SELECT 1 FROM user_reminders ur WHERE ur.user_id=? AND ur.enabled=1) "
                    "AND EXISTS (SELECT 1 FROM action_tasks at WHERE at.task_id=task_reminders.task_id "
                    "AND at.user_id=task_reminders.user_id AND at.status='open' AND at.task_revision=?)",
                    (_dump_dt(next_at), _dump_dt(now), str(row["source_id"]), user_id,
                     revision, str(settings[1]), user_id, task_revision),
                )
                advanced = cursor.rowcount == 1
        self._connection.execute(
            "UPDATE reminder_deliveries SET occurrence_state='superseded',updated_at=? "
            "WHERE occurrence_id=? AND occurrence_state='active'",
            (_dump_dt(now), str(occurrence_id)),
        )
        return advanced
