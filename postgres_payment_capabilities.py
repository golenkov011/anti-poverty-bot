"""PostgreSQL payment lock and ExternalOperation capabilities.

All SQL runs on the one caller-owned psycopg connection for this UoW. This
module never opens/closes connections, manages transactions, performs network
I/O, creates schema objects, or falls back to SQLite.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from uuid import UUID, uuid4

from psycopg.pq import TransactionStatus

from external_operation import (
    ClaimNotStartedProof,
    ExternalOperationDomain,
    ExternalOperationIdentity,
    ExternalOperationIdentityConflict,
    ExternalOperationLeaseError,
    ExternalOperationRecord,
    ExternalOperationStatus,
    VerifiedExternalOperationEvidence,
    _issue_claim_not_started_proof,
    claim_external_operation,
    expire_running_external_operation,
    finish_external_operation,
    mark_external_operation_needs_review,
    mark_external_operation_running,
    reconcile_external_operation,
    release_expired_claimed_external_operation,
    release_claimed_external_operation_if_not_started,
)
from external_operation_repository import (
    ExternalOperationAuditEvent,
    ExternalOperationLease,
    ExternalOperationPrepareResult,
)
from generation_models import GenerationConflict, GenerationOperationFingerprint
from postgres_authorization_fence import PostgresTransactionLockOrder
from user_authorization_fence import AuthorizationFenceConflict


def _dump_dt(value: datetime) -> str:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _load_dt(value: str | None) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("persisted timestamp must be text")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("persisted timestamp must be timezone-aware")
    return parsed


def _uuid(value):
    if value is None or isinstance(value, UUID):
        return value
    return UUID(str(value))


def _record_from_row(row: dict) -> ExternalOperationRecord:
    from external_operation import ExternalOperationEnvelope

    envelope = ExternalOperationEnvelope(
        operation_id=_uuid(row["operation_id"]),
        domain=ExternalOperationDomain(row["domain"]),
        operation_type=row["operation_type"],
        provider=row["provider"],
        fingerprint=GenerationOperationFingerprint(row["fingerprint_hash"]),
        created_at=_load_dt(row["envelope_created_at"]),
        user_id=row["user_id"],
        generation_id=_uuid(row["generation_id"]),
        external_reference_hash=row["external_reference_hash"],
        reference_algorithm_version=row["reference_algorithm_version"],
        reference_key_version=row["reference_key_version"],
        fingerprint_schema_version=row["fingerprint_schema_version"],
        workflow_id=_uuid(row["workflow_id"]),
    )
    return ExternalOperationRecord(
        envelope=envelope,
        status=ExternalOperationStatus(row["status"]),
        attempt_count=row["attempt_count"],
        fencing_version=row["fencing_version"],
        created_at=_load_dt(row["created_at"]),
        updated_at=_load_dt(row["updated_at"]),
        lease_owner=row["lease_owner"],
        lease_token=_uuid(row["lease_token"]),
        lease_expires_at=_load_dt(row["lease_expires_at"]),
        completed_at=_load_dt(row["completed_at"]),
    )


def _operation_values(record: ExternalOperationRecord) -> tuple:
    envelope = record.envelope
    return (
        envelope.operation_id, envelope.domain.value, envelope.operation_type,
        envelope.provider, envelope.user_id, envelope.generation_id,
        envelope.external_reference_hash, envelope.reference_algorithm_version,
        envelope.reference_key_version, envelope.fingerprint.value,
        envelope.fingerprint_schema_version, envelope.workflow_id,
        record.status.value, record.attempt_count, record.fencing_version,
        record.lease_owner, record.lease_token,
        _dump_dt(record.lease_expires_at) if record.lease_expires_at else None,
        _dump_dt(record.created_at), _dump_dt(envelope.created_at),
        _dump_dt(record.updated_at),
        _dump_dt(record.completed_at) if record.completed_at else None,
    )


class PostgresPaymentTransactionCapability:
    """Acquire the payment lock after the same user's Authorization Fence.

    The existing payment_user_locks row is the per-user serialization anchor.
    The row is created idempotently and then locked in this caller-owned
    transaction, matching the established commercial-storage contract.
    """

    _ENSURE_LOCK_ROW_SQL = (
        "INSERT INTO payment_user_locks (user_id) VALUES (%s) "
        "ON CONFLICT (user_id) DO NOTHING"
    )
    _LOCK_SQL = (
        "SELECT user_id FROM payment_user_locks WHERE user_id=%s FOR UPDATE"
    )

    def __init__(self, connection, order: PostgresTransactionLockOrder) -> None:
        self._connection = connection
        self._order = order

    def lock_payment_scope(self, user_id: int) -> None:
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._connection.info.transaction_status != TransactionStatus.INTRANS:
            raise RuntimeError("payment scope requires the active owning transaction")
        if self._order.payment_user_id not in (None, user_id):
            raise RuntimeError("one transaction cannot lock payment scopes for multiple users")
        if self._order.fence_user_id != user_id:
            raise RuntimeError("lock the same user's authorization fence before payment scope")
        self._connection.execute(self._ENSURE_LOCK_ROW_SQL, (user_id,))
        row = self._connection.execute(self._LOCK_SQL, (user_id,)).fetchone()
        if row is None or row["user_id"] != user_id:
            raise AuthorizationFenceConflict(
                "payment scope lock row is missing or belongs to another user"
            )
        self._order.payment_user_id = user_id


class PostgresPaymentExternalOperationCapability:
    """Payment-only ExternalOperation adapter sharing the caller's UoW."""

    _COLUMNS = (
        "operation_id,domain,operation_type,provider,user_id,generation_id,"
        "external_reference_hash,reference_algorithm_version,reference_key_version,"
        "fingerprint_hash,fingerprint_schema_version,workflow_id,status,attempt_count,"
        "fencing_version,lease_owner,lease_token,lease_expires_at,created_at,"
        "envelope_created_at,updated_at,completed_at"
    )

    def __init__(self, connection, order: PostgresTransactionLockOrder) -> None:
        self._connection = connection
        self._order = order

    def _active(self) -> None:
        if self._connection.info.transaction_status != TransactionStatus.INTRANS:
            raise RuntimeError("PostgreSQL capability requires its active owning transaction")

    def _require_payment_lock(self, user_id: int) -> None:
        self._active()
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if self._order.fence_user_id != user_id:
            raise RuntimeError("authorization fence must lock this user first")
        if self._order.payment_user_id != user_id:
            raise RuntimeError("PaymentTransactionCapability must lock this user first")

    def _read(self, operation_id: UUID) -> ExternalOperationRecord | None:
        self._active()
        if self._order.fence_user_id is None or self._order.payment_user_id is None:
            raise RuntimeError("payment scope must be locked before operation access")
        if self._order.fence_user_id != self._order.payment_user_id:
            raise RuntimeError("payment scope and authorization fence user do not match")
        if not isinstance(operation_id, UUID):
            raise TypeError("operation_id must be a UUID")
        row = self._connection.execute(
            "SELECT " + self._COLUMNS + " FROM external_operations WHERE operation_id=%s",
            (operation_id,),
        ).fetchone()
        if row is None:
            return None
        record = _record_from_row(row)
        if record.envelope.domain is not ExternalOperationDomain.PAYMENT:
            raise ValueError("payment capability cannot access a non-PAYMENT operation")
        self._require_payment_lock(record.envelope.user_id)
        return record

    @staticmethod
    def _check_audit(event, record, *, prior, resulting) -> None:
        if (
            not isinstance(event, ExternalOperationAuditEvent)
            or event.operation_id != record.envelope.operation_id
            or event.domain is not ExternalOperationDomain.PAYMENT
            or event.prior_status is not prior
            or event.resulting_status is not resulting
        ):
            raise ValueError("audit event does not match the payment operation transition")

    def _append_audit(self, event: ExternalOperationAuditEvent) -> None:
        self._active()
        values = (
            event.event_id, event.operation_id, event.domain.value, event.action_code,
            event.prior_status.value if event.prior_status else None,
            event.resulting_status.value, event.actor_ref_hash, event.evidence_ref_hash,
            _dump_dt(event.created_at),
        )
        existing = self._connection.execute(
            "SELECT operation_id,domain,action_code,prior_status,resulting_status,"
            "actor_ref_hash,evidence_ref_hash,created_at "
            "FROM external_operation_audit_events WHERE event_id=%s",
            (event.event_id,),
        ).fetchone()
        if existing is not None:
            existing_values = (
                existing["operation_id"], existing["domain"], existing["action_code"],
                existing["prior_status"], existing["resulting_status"],
                existing["actor_ref_hash"], existing["evidence_ref_hash"],
                existing["created_at"],
            )
            if existing_values != values[1:]:
                raise ExternalOperationIdentityConflict(
                    "audit event ID already has different content"
                )
            return
        self._connection.execute(
            "INSERT INTO external_operation_audit_events "
            "(event_id,operation_id,domain,action_code,prior_status,resulting_status,"
            "actor_ref_hash,evidence_ref_hash,created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            values,
        )

    @staticmethod
    def _validate_alias(alias: ExternalOperationIdentity, envelope=None) -> None:
        if not isinstance(alias, ExternalOperationIdentity):
            raise TypeError("identity aliases must be ExternalOperationIdentity values")
        if alias.domain is not ExternalOperationDomain.PAYMENT:
            raise ValueError("payment operation aliases must have PAYMENT domain")
        if envelope is not None and (
            alias.user_id != envelope.user_id
            or alias.provider != envelope.provider
            or alias.operation_type != envelope.operation_type
        ):
            raise ValueError("identity alias does not match the payment operation")

    def _insert_alias(self, alias, operation_id: UUID, *, created_at: datetime) -> None:
        self._validate_alias(alias)
        self._connection.execute(
            "INSERT INTO external_operation_identity_aliases "
            "(domain,user_id,provider,operation_type,external_reference_hash,"
            "reference_algorithm_version,reference_key_version,operation_id,created_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (
                alias.domain.value, alias.user_id, alias.provider, alias.operation_type,
                alias.external_reference_hash, alias.reference_algorithm_version,
                alias.reference_key_version, operation_id, _dump_dt(created_at),
            ),
        )
        row = self._connection.execute(
            "SELECT operation_id FROM external_operation_identity_aliases WHERE "
            "domain=%s AND user_id=%s AND provider=%s AND operation_type=%s "
            "AND external_reference_hash=%s AND reference_algorithm_version=%s "
            "AND reference_key_version=%s",
            (
                alias.domain.value, alias.user_id, alias.provider, alias.operation_type,
                alias.external_reference_hash, alias.reference_algorithm_version,
                alias.reference_key_version,
            ),
        ).fetchone()
        if row is None or _uuid(row["operation_id"]) != operation_id:
            raise ExternalOperationIdentityConflict(
                "identity alias already belongs to another operation"
            )

    def get_operation(self, operation_id: UUID) -> ExternalOperationRecord | None:
        return self._read(operation_id)

    def get_operation_by_workflow(
        self, *, user_id: int, workflow_id: UUID, operation_type: str
    ) -> ExternalOperationRecord | None:
        self._require_payment_lock(user_id)
        if not isinstance(workflow_id, UUID):
            raise TypeError("workflow_id must be a UUID")
        if (
            not isinstance(operation_type, str) or not operation_type
            or operation_type != operation_type.strip() or len(operation_type) > 100
        ):
            raise ValueError("operation_type must be canonical and bounded")
        rows = self._connection.execute(
            "SELECT operation_id FROM external_operations WHERE domain='payment' "
            "AND user_id=%s AND workflow_id=%s AND operation_type=%s "
            "ORDER BY created_at,operation_id LIMIT 2",
            (user_id, workflow_id, operation_type),
        ).fetchall()
        if len(rows) > 1:
            raise ExternalOperationIdentityConflict(
                "multiple payment operations share the same workflow and operation type"
            )
        if not rows:
            return None
        record = self._read(_uuid(rows[0]["operation_id"]))
        if record is None or (
            record.envelope.user_id != user_id
            or record.envelope.workflow_id != workflow_id
            or record.envelope.operation_type != operation_type
        ):
            raise ExternalOperationIdentityConflict(
                "workflow lookup returned an inconsistent payment operation"
            )
        return record

    def get_operation_by_identity(
        self, identity: ExternalOperationIdentity
    ) -> ExternalOperationRecord | None:
        self._validate_alias(identity)
        self._require_payment_lock(identity.user_id)
        row = self._connection.execute(
            "SELECT operation_id FROM external_operation_identity_aliases WHERE "
            "domain=%s AND user_id=%s AND provider=%s AND operation_type=%s "
            "AND external_reference_hash=%s AND reference_algorithm_version=%s "
            "AND reference_key_version=%s",
            (
                identity.domain.value, identity.user_id, identity.provider,
                identity.operation_type, identity.external_reference_hash,
                identity.reference_algorithm_version, identity.reference_key_version,
            ),
        ).fetchone()
        if row is None:
            return None
        record = self._read(_uuid(row["operation_id"]))
        if record is None or (
            record.envelope.user_id != identity.user_id
            or record.envelope.provider != identity.provider
            or record.envelope.operation_type != identity.operation_type
        ):
            raise ExternalOperationIdentityConflict(
                "identity alias points to an inconsistent payment operation"
            )
        return record

    def register_identity_aliases(
        self, *, operation_id: UUID, aliases: tuple[ExternalOperationIdentity, ...],
        audit_event: ExternalOperationAuditEvent,
    ) -> None:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._require_payment_lock(current.envelope.user_id)
        self._check_audit(
            audit_event, current, prior=current.status, resulting=current.status
        )
        if not isinstance(aliases, tuple) or not aliases or len(aliases) > 16:
            raise ValueError("identity aliases must be a non-empty tuple of at most 16 versions")
        for alias in aliases:
            self._validate_alias(alias, current.envelope)
            self._insert_alias(alias, operation_id, created_at=audit_event.created_at)
        self._append_audit(audit_event)

    def insert_operation_if_absent(
        self, record: ExternalOperationRecord, *,
        aliases: tuple[ExternalOperationIdentity, ...],
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationPrepareResult:
        envelope = record.envelope
        if envelope.domain is not ExternalOperationDomain.PAYMENT or envelope.user_id is None:
            raise ValueError("PostgreSQL payment repository accepts PAYMENT records only")
        self._require_payment_lock(envelope.user_id)
        self._check_audit(audit_event, record, prior=None, resulting=record.status)
        if not isinstance(aliases, tuple) or not aliases or len(aliases) > 16:
            raise ValueError("payment operation requires a non-empty bounded alias tuple")

        existing_ids = set()
        for alias in aliases:
            self._validate_alias(alias, envelope)
            row = self._connection.execute(
                "SELECT operation_id FROM external_operation_identity_aliases WHERE "
                "domain=%s AND user_id=%s AND provider=%s AND operation_type=%s "
                "AND external_reference_hash=%s AND reference_algorithm_version=%s "
                "AND reference_key_version=%s",
                (
                    alias.domain.value, alias.user_id, alias.provider, alias.operation_type,
                    alias.external_reference_hash, alias.reference_algorithm_version,
                    alias.reference_key_version,
                ),
            ).fetchone()
            if row is not None:
                existing_ids.add(_uuid(row["operation_id"]))
        if len(existing_ids) > 1:
            raise ExternalOperationIdentityConflict(
                "identity aliases resolve to multiple operations"
            )
        if existing_ids:
            existing = self._read(next(iter(existing_ids)))
            if existing is None:
                raise ExternalOperationIdentityConflict(
                    "identity alias points to a missing operation"
                )
            if (
                existing.envelope.user_id != envelope.user_id
                or existing.envelope.provider != envelope.provider
                or existing.envelope.operation_type != envelope.operation_type
            ):
                raise ExternalOperationIdentityConflict(
                    "identity alias points to a different payment scope"
                )
            if existing.envelope.fingerprint != envelope.fingerprint:
                raise ExternalOperationIdentityConflict(
                    "same identity has a different fingerprint"
                )
            if envelope.workflow_id is not None and existing.envelope.workflow_id != envelope.workflow_id:
                raise ExternalOperationIdentityConflict(
                    "workflow correlation does not match"
                )
            for alias in aliases:
                self._insert_alias(
                    alias, existing.envelope.operation_id, created_at=audit_event.created_at
                )
            return ExternalOperationPrepareResult(existing, False)

        if self._read(envelope.operation_id) is not None:
            raise ExternalOperationIdentityConflict("operation ID already exists")
        values = _operation_values(record)
        placeholders = ",".join(["%s"] * len(values))
        self._connection.execute(
            "INSERT INTO external_operations (" + self._COLUMNS + ") VALUES (" + placeholders + ")",
            values,
        )
        for alias in aliases:
            self._insert_alias(alias, envelope.operation_id, created_at=audit_event.created_at)
        self._append_audit(audit_event)
        return ExternalOperationPrepareResult(record, True)

    def _persist_transition(
        self, *, current, updated, where_sql: str, where_params: tuple,
        audit_event: ExternalOperationAuditEvent,
    ):
        self._check_audit(
            audit_event, updated, prior=current.status, resulting=updated.status
        )
        values = _operation_values(updated)
        assignments = ",".join(
            column + "=%s" for column in self._COLUMNS.split(",")[1:]
        )
        cursor = self._connection.execute(
            "UPDATE external_operations SET " + assignments
            + " WHERE operation_id=%s AND " + where_sql,
            values[1:] + (updated.envelope.operation_id,) + where_params,
        )
        if cursor.rowcount != 1:
            raise GenerationConflict("external operation compare-and-swap failed")
        self._append_audit(audit_event)
        return updated

    def claim_operation(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_fencing_version: int, now: datetime, owner_id: str,
        lease_token: UUID, lease_expires_at: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> tuple[ExternalOperationRecord, ExternalOperationLease]:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._require_payment_lock(current.envelope.user_id)
        if current.status is not expected_status or current.fencing_version != expected_fencing_version:
            raise GenerationConflict("external operation status/fencing compare-and-swap failed")
        updated = claim_external_operation(
            current, now=now, owner_id=owner_id, lease_token=lease_token,
            lease_expires_at=lease_expires_at,
        )
        self._persist_transition(
            current=current, updated=updated,
            where_sql="status=%s AND fencing_version=%s",
            where_params=(expected_status.value, expected_fencing_version),
            audit_event=audit_event,
        )
        lease = ExternalOperationLease(
            operation_id=operation_id, owner_id=owner_id, lease_token=lease_token,
            fencing_version=updated.fencing_version, expires_at=lease_expires_at,
        )
        return updated, lease

    def transition_operation(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_lease_token: UUID, expected_fencing_version: int,
        target: ExternalOperationStatus, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._require_payment_lock(current.envelope.user_id)
        if (
            current.status is not expected_status
            or current.lease_token != expected_lease_token
            or current.fencing_version != expected_fencing_version
        ):
            raise GenerationConflict("external operation lease compare-and-swap failed")
        updated = (
            mark_external_operation_running(
                current, now=now, lease_token=expected_lease_token,
                fencing_version=expected_fencing_version,
            )
            if target is ExternalOperationStatus.RUNNING
            else finish_external_operation(
                current, target=target, now=now, lease_token=expected_lease_token,
                fencing_version=expected_fencing_version,
            )
        )
        return self._persist_transition(
            current=current, updated=updated,
            where_sql="status=%s AND lease_token=%s AND fencing_version=%s",
            where_params=(expected_status.value, expected_lease_token, expected_fencing_version),
            audit_event=audit_event,
        )

    def release_expired_claimed_operation(
        self, *, operation_id: UUID, expected_lease_token: UUID,
        expected_fencing_version: int, proof: ClaimNotStartedProof,
        now: datetime, audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._require_payment_lock(current.envelope.user_id)
        if (
            current.status is not ExternalOperationStatus.CLAIMED
            or current.lease_token != expected_lease_token
            or current.fencing_version != expected_fencing_version
        ):
            raise GenerationConflict("claimed operation lease compare-and-swap failed")
        updated = release_expired_claimed_external_operation(current, now=now, proof=proof)
        return self._persist_transition(
            current=current, updated=updated,
            where_sql="status='claimed' AND lease_token=%s AND fencing_version=%s",
            where_params=(expected_lease_token, expected_fencing_version),
            audit_event=audit_event,
        )

    def release_claimed_operation_if_not_started(
        self, *, operation_id: UUID, now: datetime, actor_ref_hash: str | None = None
    ) -> ExternalOperationRecord:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._require_payment_lock(current.envelope.user_id)
        if current.status is not ExternalOperationStatus.CLAIMED:
            raise GenerationConflict("only CLAIMED operations can be released before RUNNING")
        if current.lease_token is None:
            raise ExternalOperationLeaseError("CLAIMED operation has no active lease token")
        proof_ref_hash = hashlib.sha256(
            (
                "payment-claim-not-started-v1|"
                f"{current.envelope.operation_id}|{current.lease_token}|"
                f"{current.fencing_version}|{_dump_dt(current.updated_at)}"
            ).encode("utf-8")
        ).hexdigest()
        proof = _issue_claim_not_started_proof(
            operation_id=current.envelope.operation_id,
            lease_token=current.lease_token,
            fencing_version=current.fencing_version,
            proof_ref_hash=proof_ref_hash,
            issued_at=now,
        )
        updated = release_claimed_external_operation_if_not_started(
            current, now=now, proof=proof
        )
        audit_event = ExternalOperationAuditEvent(
            event_id=uuid4(), operation_id=current.envelope.operation_id,
            domain=ExternalOperationDomain.PAYMENT,
            action_code="claim_released_before_running", prior_status=current.status,
            resulting_status=updated.status, actor_ref_hash=actor_ref_hash,
            evidence_ref_hash=proof_ref_hash, created_at=now,
        )
        return self._persist_transition(
            current=current, updated=updated,
            where_sql="status='claimed' AND lease_token=%s AND fencing_version=%s",
            where_params=(current.lease_token, current.fencing_version),
            audit_event=audit_event,
        )

    def expire_running_operation(
        self, *, operation_id: UUID, expected_lease_token: UUID,
        expected_fencing_version: int, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._require_payment_lock(current.envelope.user_id)
        updated = expire_running_external_operation(
            current, now=now, expected_lease_token=expected_lease_token,
            expected_fencing_version=expected_fencing_version,
        )
        return self._persist_transition(
            current=current, updated=updated,
            where_sql="status='running' AND lease_token=%s AND fencing_version=%s",
            where_params=(expected_lease_token, expected_fencing_version),
            audit_event=audit_event,
        )

    def mark_operation_needs_review(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_fencing_version: int, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._require_payment_lock(current.envelope.user_id)
        if current.status is not expected_status:
            raise GenerationConflict("external operation review status compare-and-swap failed")
        updated = mark_external_operation_needs_review(
            current, now=now, expected_fencing_version=expected_fencing_version,
        )
        return self._persist_transition(
            current=current, updated=updated,
            where_sql="status=%s AND fencing_version=%s",
            where_params=(expected_status.value, expected_fencing_version),
            audit_event=audit_event,
        )

    def reconcile_unknown(
        self, *, operation_id: UUID, expected_status: ExternalOperationStatus,
        expected_fencing_version: int, target: ExternalOperationStatus,
        evidence: VerifiedExternalOperationEvidence, now: datetime,
        audit_event: ExternalOperationAuditEvent,
    ) -> ExternalOperationRecord:
        current = self._read(operation_id)
        if current is None:
            raise LookupError("external operation not found")
        self._require_payment_lock(current.envelope.user_id)
        updated = reconcile_external_operation(
            current, evidence=evidence, now=now,
            expected_fencing_version=expected_fencing_version,
        )
        if current.status is not expected_status or updated.status is not target:
            raise GenerationConflict(
                "external operation reconciliation target or state mismatch"
            )
        return self._persist_transition(
            current=current, updated=updated,
            where_sql="status=%s AND fencing_version=%s",
            where_params=(expected_status.value, expected_fencing_version),
            audit_event=audit_event,
        )


class PostgresPaymentEventCapability:
    """T1 durable Telegram payment receipt; no fence or entitlement access."""

    _IMMUTABLE_COLUMNS = (
        "user_id,payload,currency,amount,is_recurring,is_first_recurring,expires_at"
    )

    def __init__(self, connection) -> None:
        self._connection = connection

    def _active(self) -> None:
        if self._connection.info.transaction_status != TransactionStatus.INTRANS:
            raise RuntimeError("payment inbox capability requires its active owning transaction")

    @staticmethod
    def _payment_timestamp(value: datetime) -> str:
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("payment timestamp must be timezone-aware")
        return value.astimezone(timezone.utc).isoformat()

    @staticmethod
    def _validate(
        *, charge_id: str, user_id: int, payload: str, currency: str,
        amount: int, is_recurring: bool, is_first_recurring: bool | None,
        expires_at: datetime | None, received_at: datetime,
    ) -> tuple:
        if not isinstance(charge_id, str) or not charge_id or len(charge_id) > 256:
            raise ValueError("charge_id must be a bounded non-empty string")
        if type(user_id) is not int or user_id <= 0:
            raise ValueError("user_id must be a positive integer")
        if not isinstance(payload, str) or not payload or len(payload) > 128:
            raise ValueError("payload must be a bounded non-empty string")
        if not isinstance(currency, str) or not currency or len(currency) > 16:
            raise ValueError("currency must be a bounded non-empty string")
        if type(amount) is not int or amount <= 0:
            raise ValueError("amount must be a positive integer")
        if type(is_recurring) is not bool:
            raise ValueError("is_recurring must be bool")
        if is_first_recurring is not None and type(is_first_recurring) is not bool:
            raise ValueError("is_first_recurring must be bool or None")
        if expires_at is not None and (
            not isinstance(expires_at, datetime)
            or expires_at.tzinfo is None or expires_at.utcoffset() is None
        ):
            raise ValueError("expires_at must be timezone-aware")
        return (
            user_id, payload, currency, amount, is_recurring, is_first_recurring,
            PostgresPaymentEventCapability._payment_timestamp(expires_at)
            if expires_at is not None else None,
            PostgresPaymentEventCapability._payment_timestamp(received_at),
        )

    def record_event(
        self, *, charge_id: str, user_id: int, payload: str, currency: str,
        amount: int, is_recurring: bool, is_first_recurring: bool | None,
        expires_at: datetime | None, received_at: datetime,
    ) -> bool:
        self._active()
        values = self._validate(
            charge_id=charge_id, user_id=user_id, payload=payload, currency=currency,
            amount=amount, is_recurring=is_recurring,
            is_first_recurring=is_first_recurring, expires_at=expires_at,
            received_at=received_at,
        )
        cursor = self._connection.execute(
            "INSERT INTO telegram_payment_events "
            "(charge_id,user_id,payload,currency,amount,is_recurring,is_first_recurring,"
            "expires_at,status,received_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'received',%s) "
            "ON CONFLICT (charge_id) DO NOTHING",
            (charge_id, *values),
        )
        if cursor.rowcount == 1:
            return True
        if cursor.rowcount != 0:
            raise RuntimeError("payment event insert returned an invalid row count")
        row = self._connection.execute(
            "SELECT " + self._IMMUTABLE_COLUMNS
            + " FROM telegram_payment_events WHERE charge_id=%s",
            (charge_id,),
        ).fetchone()
        if row is None:
            raise RuntimeError("Telegram payment event conflict could not be reconciled")
        actual = tuple(row[column] for column in self._IMMUTABLE_COLUMNS.split(","))
        if actual != values[:-1]:
            raise ValueError("Telegram charge ID conflicts with an existing payment event")
        return False

    def get_event_status(self, charge_id: str) -> str | None:
        self._active()
        if not isinstance(charge_id, str) or not charge_id or len(charge_id) > 256:
            raise ValueError("charge_id is required")
        row = self._connection.execute(
            "SELECT status FROM telegram_payment_events WHERE charge_id=%s",
            (charge_id,),
        ).fetchone()
        return row["status"] if row is not None else None
