from datetime import datetime, timedelta, timezone
import sqlite3
from uuid import UUID, uuid4

import pytest

from external_operation import (
    ExternalOperationDomain,
    ExternalOperationEnvelope,
    ExternalOperationEvidenceError,
    ExternalOperationStatus,
    new_external_operation,
)
from external_operation_repository import ExternalOperationAuditEvent
from generation_models import GenerationOperationFingerprint
from reminder_repository import ReminderOccurrenceConflict
from sqlite_payment_capabilities import SQLiteAuthorizationFenceCapability
from sqlite_reminder_capabilities import (
    SQLiteReminderExternalOperationCapability,
    SQLiteReminderOccurrenceCapability,
)
from sqlite_transaction_lock_order import SQLiteTransactionLockOrder


NOW = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
HASH = "a" * 64


def _db():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(
        """
        CREATE TABLE user_authorization_fences (
            user_id INTEGER PRIMARY KEY, authorization_version INTEGER NOT NULL,
            dispatch_blocked INTEGER NOT NULL, reason TEXT, updated_at TEXT NOT NULL
        );
        INSERT INTO user_authorization_fences VALUES
            (7, 1, 0, 'authorized_restore', '2026-12-30T10:00:00.000000Z');
        CREATE TABLE external_operations (
            operation_id TEXT PRIMARY KEY, domain TEXT NOT NULL, operation_type TEXT NOT NULL,
            provider TEXT NOT NULL, user_id INTEGER, generation_id TEXT,
            external_reference_hash TEXT, reference_algorithm_version TEXT,
            reference_key_version TEXT, fingerprint_hash TEXT NOT NULL,
            fingerprint_schema_version INTEGER NOT NULL, workflow_id TEXT,
            status TEXT NOT NULL, attempt_count INTEGER NOT NULL, fencing_version INTEGER NOT NULL,
            lease_owner TEXT, lease_token TEXT, lease_expires_at TEXT,
            created_at TEXT NOT NULL, envelope_created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL, completed_at TEXT
        );
        CREATE TABLE external_operation_audit_events (
            event_id TEXT PRIMARY KEY, operation_id TEXT NOT NULL,
            domain TEXT NOT NULL, action_code TEXT NOT NULL, prior_status TEXT,
            resulting_status TEXT NOT NULL, actor_ref_hash TEXT, evidence_ref_hash TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY(operation_id) REFERENCES external_operations(operation_id)
        );
        CREATE TABLE reminder_deliveries (
            occurrence_id TEXT PRIMARY KEY, delivery_key TEXT NOT NULL UNIQUE,
            source_kind TEXT NOT NULL, source_id TEXT NOT NULL, user_id INTEGER NOT NULL,
            scheduled_at TEXT NOT NULL, schedule_revision INTEGER NOT NULL,
            task_revision INTEGER, external_operation_id TEXT UNIQUE,
            occurrence_state TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            FOREIGN KEY(external_operation_id) REFERENCES external_operations(operation_id)
        );
        """
    )
    order = SQLiteTransactionLockOrder()
    fence = SQLiteAuthorizationFenceCapability(db, order)
    occurrences = SQLiteReminderOccurrenceCapability(db, order)
    operations = SQLiteReminderExternalOperationCapability(db, order)
    db.execute("BEGIN IMMEDIATE")
    fence.lock_authorization_fence(7)
    return db, occurrences, operations


def _operation(created_at=NOW):
    envelope = ExternalOperationEnvelope(
        operation_id=uuid4(), domain=ExternalOperationDomain.OPERATIONAL,
        operation_type="telegram_reminder_send", provider="telegram",
        fingerprint=GenerationOperationFingerprint(HASH), created_at=created_at,
        user_id=7,
    )
    return new_external_operation(envelope)


def _audit(record, prior, resulting, action, created_at=NOW):
    return ExternalOperationAuditEvent(
        event_id=uuid4(), operation_id=record.envelope.operation_id,
        domain=ExternalOperationDomain.OPERATIONAL, action_code=action,
        prior_status=prior, resulting_status=resulting,
        actor_ref_hash=None, evidence_ref_hash=None, created_at=created_at,
    )


def _lock_occurrence(db, occurrences):
    occurrence_id = uuid4()
    db.execute(
        "INSERT INTO reminder_deliveries VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (str(occurrence_id), "delivery:7:1", "user", "7", 7,
         "2026-12-30T10:00:00.000000Z", 1, None, None, "active",
         "2026-12-30T10:00:00.000000Z", "2026-12-30T10:00:00.000000Z"),
    )
    occurrences.lock_occurrence(occurrence_id)
    return occurrence_id


def test_reminder_external_operation_requires_locked_occurrence():
    db, occurrences, operations = _db()
    try:
        record = _operation()
        with pytest.raises(RuntimeError, match="occurrence must be locked"):
            operations.insert_operation(
                record, audit_event=_audit(record, None, record.status, "operation_prepared")
            )
    finally:
        db.rollback()
        db.close()


def test_reminder_external_operation_insert_claim_and_running_transition():
    db, occurrences, operations = _db()
    try:
        occurrence_id = _lock_occurrence(db, occurrences)
        record = _operation()
        prepared = operations.insert_operation(
            record, audit_event=_audit(record, None, record.status, "operation_prepared")
        )
        with pytest.raises(RuntimeError, match="must be linked"):
            operations.assert_ready_to_commit()
        with pytest.raises(ReminderOccurrenceConflict, match="does not match"):
            occurrences.link_external_operation(occurrence_id, uuid4())
        occurrences.link_external_operation(occurrence_id, prepared.envelope.operation_id)
        operations.assert_ready_to_commit()
        assert operations.get_operation(prepared.envelope.operation_id) == prepared
        token = uuid4()
        claimed, lease = operations.claim_operation(
            operation_id=prepared.envelope.operation_id,
            expected_status=ExternalOperationStatus.PREPARED,
            expected_fencing_version=0, now=NOW, owner_id="worker-1",
            lease_token=token, lease_expires_at=NOW + timedelta(minutes=2),
            audit_event=_audit(prepared, ExternalOperationStatus.PREPARED,
                               ExternalOperationStatus.CLAIMED, "operation_claimed"),
        )
        assert claimed.status is ExternalOperationStatus.CLAIMED
        assert lease.lease_token == token
        running = operations.transition_operation(
            operation_id=claimed.envelope.operation_id,
            expected_status=ExternalOperationStatus.CLAIMED,
            expected_lease_token=token, expected_fencing_version=claimed.fencing_version,
            target=ExternalOperationStatus.RUNNING, now=NOW,
            audit_event=_audit(claimed, ExternalOperationStatus.CLAIMED,
                               ExternalOperationStatus.RUNNING, "operation_running"),
        )
        assert running.status is ExternalOperationStatus.RUNNING
        succeeded = operations.transition_operation(
            operation_id=running.envelope.operation_id,
            expected_status=ExternalOperationStatus.RUNNING,
            expected_lease_token=token, expected_fencing_version=running.fencing_version,
            target=ExternalOperationStatus.SUCCEEDED, now=NOW,
            audit_event=_audit(running, ExternalOperationStatus.RUNNING,
                               ExternalOperationStatus.SUCCEEDED, "operation_succeeded"),
        )
        assert succeeded.status is ExternalOperationStatus.SUCCEEDED
    finally:
        db.rollback()
        db.close()


def test_reminder_external_operation_rejects_payment_record():
    db, occurrences, operations = _db()
    try:
        _lock_occurrence(db, occurrences)
        envelope = ExternalOperationEnvelope(
            operation_id=uuid4(), domain=ExternalOperationDomain.OPERATIONAL,
            operation_type="not_a_reminder", provider="telegram",
            fingerprint=GenerationOperationFingerprint(HASH), created_at=NOW,
            user_id=7, generation_id=uuid4(),
        )
        from external_operation import new_external_operation
        record = new_external_operation(envelope)
        with pytest.raises(ValueError, match="non-reminder"):
            operations.insert_operation(
                record, audit_event=_audit(record, None, record.status, "operation_prepared")
            )
    finally:
        db.rollback()
        db.close()


def test_claimed_operation_is_released_before_running_only_with_durable_no_running_evidence():
    db, occurrences, operations = _db()
    try:
        occurrence_id = _lock_occurrence(db, occurrences)
        claimed_at = NOW - timedelta(minutes=3)
        record = _operation(created_at=claimed_at)
        prepared = operations.insert_operation(
            record, audit_event=_audit(
                record, None, ExternalOperationStatus.PREPARED,
                "operation_prepared", created_at=claimed_at,
            )
        )
        occurrences.link_external_operation(occurrence_id, prepared.envelope.operation_id)
        token = uuid4()
        claimed, _ = operations.claim_operation(
            operation_id=prepared.envelope.operation_id,
            expected_status=ExternalOperationStatus.PREPARED,
            expected_fencing_version=0, now=claimed_at, owner_id="worker-1",
            lease_token=token, lease_expires_at=NOW + timedelta(minutes=1),
            audit_event=ExternalOperationAuditEvent(
                event_id=uuid4(), operation_id=prepared.envelope.operation_id,
                domain=ExternalOperationDomain.OPERATIONAL, action_code="operation_claimed",
                prior_status=ExternalOperationStatus.PREPARED,
                resulting_status=ExternalOperationStatus.CLAIMED,
                actor_ref_hash=None, evidence_ref_hash=None, created_at=claimed_at,
            ),
        )
        recovered = operations.release_claimed_operation_if_not_started(
            operation_id=claimed.envelope.operation_id, now=NOW
        )
        assert recovered.status is ExternalOperationStatus.RETRYABLE_FAILURE
        assert recovered.fencing_version == claimed.fencing_version + 1
    finally:
        db.rollback()
        db.close()


def test_claimed_operation_is_not_released_if_running_audit_exists():
    db, occurrences, operations = _db()
    try:
        occurrence_id = _lock_occurrence(db, occurrences)
        claimed_at = NOW - timedelta(minutes=3)
        record = _operation(created_at=claimed_at)
        prepared = operations.insert_operation(
            record, audit_event=_audit(
                record, None, ExternalOperationStatus.PREPARED,
                "operation_prepared", created_at=claimed_at,
            )
        )
        occurrences.link_external_operation(occurrence_id, prepared.envelope.operation_id)
        token = uuid4()
        claimed, _ = operations.claim_operation(
            operation_id=prepared.envelope.operation_id,
            expected_status=ExternalOperationStatus.PREPARED,
            expected_fencing_version=0, now=claimed_at, owner_id="worker-1",
            lease_token=token, lease_expires_at=NOW - timedelta(minutes=1),
            audit_event=ExternalOperationAuditEvent(
                event_id=uuid4(), operation_id=prepared.envelope.operation_id,
                domain=ExternalOperationDomain.OPERATIONAL, action_code="operation_claimed",
                prior_status=ExternalOperationStatus.PREPARED,
                resulting_status=ExternalOperationStatus.CLAIMED,
                actor_ref_hash=None, evidence_ref_hash=None, created_at=claimed_at,
            ),
        )
        db.execute(
            "INSERT INTO external_operation_audit_events "
            "(event_id,operation_id,domain,action_code,prior_status,resulting_status,"
            "actor_ref_hash,evidence_ref_hash,created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (str(uuid4()), str(prepared.envelope.operation_id), "operational",
             "operation_running", "claimed", "running", None, None, NOW.isoformat()),
        )
        with pytest.raises(ExternalOperationEvidenceError, match="RUNNING evidence"):
            operations.release_claimed_operation_if_not_started(
                operation_id=claimed.envelope.operation_id, now=NOW
            )
    finally:
        db.rollback()
        db.close()


def test_reminder_external_operation_rejects_duplicate_unlinked_operation_id():
    db, occurrences, operations = _db()
    try:
        _lock_occurrence(db, occurrences)
        record = _operation()
        db.execute(
            "INSERT INTO external_operations "
            "(operation_id,domain,operation_type,provider,user_id,generation_id,"
            "external_reference_hash,reference_algorithm_version,reference_key_version,"
            "fingerprint_hash,fingerprint_schema_version,workflow_id,status,attempt_count,"
            "fencing_version,lease_owner,lease_token,lease_expires_at,created_at,"
            "envelope_created_at,updated_at,completed_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            operations._operation_values(record),
        )
        with pytest.raises(ValueError, match="already exists"):
            operations.insert_operation(
                record, audit_event=_audit(record, None, record.status, "operation_prepared")
            )
    finally:
        db.rollback()
        db.close()
