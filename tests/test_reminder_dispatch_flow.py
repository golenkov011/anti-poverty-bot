from datetime import datetime, timedelta, timezone
import sqlite3

from external_operation import ExternalOperationStatus
from reminder_dispatch import (
    authorize_and_mark_running,
    finalize_reminder_success,
    finalize_reminder_unknown,
    prepare_occurrence_claim,
    recover_active_occurrence,
)
from reminder_repository import ReminderSourceKind
from sqlite_payment_capabilities import create_sqlite_transaction_manager


NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
USER_ID = 7
PRIVACY_VERSION = "privacy-v1"


def _dt(value):
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _manager(tmp_path):
    path = tmp_path / "reminders.sqlite3"
    with sqlite3.connect(path) as db:
        db.executescript(
            """
            CREATE TABLE user_authorization_fences (
                user_id INTEGER PRIMARY KEY, authorization_version INTEGER NOT NULL,
                dispatch_blocked INTEGER NOT NULL, reason TEXT, updated_at TEXT NOT NULL
            );
            CREATE TABLE privacy_acceptances (user_id INTEGER NOT NULL, version TEXT NOT NULL);
            CREATE TABLE subscriptions (user_id INTEGER NOT NULL, status TEXT NOT NULL, expires_at TEXT NOT NULL);
            CREATE TABLE user_reminders (
                user_id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL, next_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, interval_hours INTEGER NOT NULL,
                timezone_name TEXT NOT NULL, daily_time TEXT NOT NULL, schedule_revision INTEGER NOT NULL
            );
            CREATE TABLE task_reminders (
                task_id TEXT NOT NULL, user_id INTEGER NOT NULL, enabled INTEGER NOT NULL,
                next_at TEXT NOT NULL, last_sent_at TEXT, schedule_revision INTEGER NOT NULL,
                PRIMARY KEY(task_id,user_id)
            );
            CREATE TABLE action_tasks (
                task_id TEXT NOT NULL, user_id INTEGER NOT NULL, title TEXT NOT NULL,
                due_at TEXT NOT NULL, status TEXT NOT NULL, task_revision INTEGER NOT NULL,
                PRIMARY KEY(task_id,user_id)
            );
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
            INSERT INTO user_authorization_fences VALUES
                (7,1,0,'authorized_restore','2026-12-30T10:00:00Z');
            INSERT INTO privacy_acceptances VALUES (7,'privacy-v1');
            INSERT INTO subscriptions VALUES (7,'active','2027-01-30T00:00:00Z');
            """
        )
        db.execute(
            "INSERT INTO user_reminders VALUES (?,?,?,?,?,?,?,?)",
            (USER_ID, 1, _dt(NOW - timedelta(hours=24)), _dt(NOW),
             24, "Europe/Riga", "09:00", 1),
        )
    def connect():
        connection = sqlite3.connect(path)
        connection.row_factory = sqlite3.Row
        return connection
    return create_sqlite_transaction_manager(connect), path


def _claim(manager):
    return prepare_occurrence_claim(
        manager, user_id=USER_ID, source_kind=ReminderSourceKind.USER,
        source_id=str(USER_ID), privacy_version=PRIVACY_VERSION,
        now=NOW, owner_id="test-worker",
    )


def test_reminder_dispatch_persists_running_before_success_and_advances_atomically(tmp_path):
    manager, path = _manager(tmp_path)
    claim = _claim(manager)
    assert claim is not None

    snapshot = authorize_and_mark_running(
        manager, claim, privacy_version=PRIVACY_VERSION, now=NOW
    )
    assert snapshot is not None
    with sqlite3.connect(path) as db:
        status = db.execute(
            "SELECT status FROM external_operations WHERE operation_id=?",
            (str(claim.operation_id),),
        ).fetchone()[0]
    assert status == ExternalOperationStatus.RUNNING.value

    assert finalize_reminder_success(manager, claim, now=NOW + timedelta(seconds=2)) is True
    with sqlite3.connect(path) as db:
        operation_status = db.execute(
            "SELECT status FROM external_operations WHERE operation_id=?",
            (str(claim.operation_id),),
        ).fetchone()[0]
        revision = db.execute(
            "SELECT schedule_revision FROM user_reminders WHERE user_id=?", (USER_ID,)
        ).fetchone()[0]
        occurrence_state = db.execute(
            "SELECT occurrence_state FROM reminder_deliveries WHERE occurrence_id=?",
            (str(claim.occurrence_id),),
        ).fetchone()[0]
    assert operation_status == ExternalOperationStatus.SUCCEEDED.value
    assert revision == 2
    assert occurrence_state == "superseded"


def test_ambiguous_telegram_result_becomes_unknown_without_advancing_schedule(tmp_path):
    manager, path = _manager(tmp_path)
    claim = _claim(manager)
    assert claim is not None
    assert authorize_and_mark_running(
        manager, claim, privacy_version=PRIVACY_VERSION, now=NOW
    ) is not None

    finalize_reminder_unknown(manager, claim, now=NOW + timedelta(seconds=2))
    with sqlite3.connect(path) as db:
        operation_status = db.execute(
            "SELECT status FROM external_operations WHERE operation_id=?",
            (str(claim.operation_id),),
        ).fetchone()[0]
        revision = db.execute(
            "SELECT schedule_revision FROM user_reminders WHERE user_id=?", (USER_ID,)
        ).fetchone()[0]
    assert operation_status == ExternalOperationStatus.UNKNOWN.value
    assert revision == 1


def test_source_change_after_claim_releases_unstarted_operation_without_sending(tmp_path):
    manager, path = _manager(tmp_path)
    claim = _claim(manager)
    assert claim is not None
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE user_reminders SET enabled=0,schedule_revision=schedule_revision+1 WHERE user_id=?",
            (USER_ID,),
        )

    assert authorize_and_mark_running(
        manager, claim, privacy_version=PRIVACY_VERSION, now=NOW
    ) is None
    with sqlite3.connect(path) as db:
        operation_status = db.execute(
            "SELECT status FROM external_operations WHERE operation_id=?",
            (str(claim.operation_id),),
        ).fetchone()[0]
        occurrence_state = db.execute(
            "SELECT occurrence_state FROM reminder_deliveries WHERE occurrence_id=?",
            (str(claim.occurrence_id),),
        ).fetchone()[0]
    assert operation_status == ExternalOperationStatus.RETRYABLE_FAILURE.value
    assert occurrence_state == "superseded"


def test_recovery_expires_running_operation_to_unknown_without_retry(tmp_path):
    manager, path = _manager(tmp_path)
    claim = _claim(manager)
    assert claim is not None
    assert authorize_and_mark_running(
        manager, claim, privacy_version=PRIVACY_VERSION, now=NOW
    ) is not None

    recover_active_occurrence(
        manager, claim.occurrence_id, privacy_version=PRIVACY_VERSION,
        now=NOW + timedelta(minutes=6),
    )
    with sqlite3.connect(path) as db:
        status = db.execute(
            "SELECT status FROM external_operations WHERE operation_id=?",
            (str(claim.operation_id),),
        ).fetchone()[0]
        occurrence = db.execute(
            "SELECT occurrence_state FROM reminder_deliveries WHERE occurrence_id=?",
            (str(claim.occurrence_id),),
        ).fetchone()
    assert status == ExternalOperationStatus.UNKNOWN.value
    # Keep the occurrence as durable recovery evidence; UNKNOWN must never be retried.
    assert occurrence is not None
    assert occurrence[0] == "active"


def test_recovery_releases_claim_if_source_is_revoked_before_running(tmp_path):
    manager, path = _manager(tmp_path)
    claim = _claim(manager)
    assert claim is not None
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE user_reminders SET enabled=0,schedule_revision=schedule_revision+1 WHERE user_id=?",
            (USER_ID,),
        )

    recover_active_occurrence(
        manager, claim.occurrence_id, privacy_version=PRIVACY_VERSION, now=NOW,
    )
    with sqlite3.connect(path) as db:
        status = db.execute(
            "SELECT status FROM external_operations WHERE operation_id=?",
            (str(claim.operation_id),),
        ).fetchone()[0]
        occurrence_state = db.execute(
            "SELECT occurrence_state FROM reminder_deliveries WHERE occurrence_id=?",
            (str(claim.occurrence_id),),
        ).fetchone()[0]
    assert status == ExternalOperationStatus.RETRYABLE_FAILURE.value
    assert occurrence_state == "superseded"


def test_confirmed_success_is_recorded_when_fence_is_blocked_mid_send(tmp_path):
    manager, path = _manager(tmp_path)
    claim = _claim(manager)
    assert claim is not None
    assert authorize_and_mark_running(
        manager, claim, privacy_version=PRIVACY_VERSION, now=NOW
    ) is not None
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE user_authorization_fences SET dispatch_blocked=1, reason='privacy_revoke' WHERE user_id=?",
            (USER_ID,),
        )

    assert finalize_reminder_success(manager, claim, now=NOW + timedelta(seconds=2)) is True
    with sqlite3.connect(path) as db:
        status = db.execute(
            "SELECT status FROM external_operations WHERE operation_id=?",
            (str(claim.operation_id),),
        ).fetchone()[0]
        occurrence_count = db.execute(
            "SELECT COUNT(*) FROM reminder_deliveries WHERE occurrence_id=?",
            (str(claim.occurrence_id),),
        ).fetchone()[0]
        revision = db.execute(
            "SELECT schedule_revision FROM user_reminders WHERE user_id=?",
            (USER_ID,),
        ).fetchone()[0]
    assert status == ExternalOperationStatus.SUCCEEDED.value
    assert occurrence_count == 0
    assert revision == 2


def test_ambiguous_result_is_recorded_when_fence_is_blocked_mid_send(tmp_path):
    manager, path = _manager(tmp_path)
    claim = _claim(manager)
    assert claim is not None
    assert authorize_and_mark_running(
        manager, claim, privacy_version=PRIVACY_VERSION, now=NOW
    ) is not None
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE user_authorization_fences SET dispatch_blocked=1, reason='privacy_revoke' WHERE user_id=?",
            (USER_ID,),
        )

    finalize_reminder_unknown(manager, claim, now=NOW + timedelta(seconds=2))
    with sqlite3.connect(path) as db:
        status = db.execute(
            "SELECT status FROM external_operations WHERE operation_id=?",
            (str(claim.operation_id),),
        ).fetchone()[0]
        occurrence_count = db.execute(
            "SELECT COUNT(*) FROM reminder_deliveries WHERE occurrence_id=?",
            (str(claim.occurrence_id),),
        ).fetchone()[0]
    assert status == ExternalOperationStatus.UNKNOWN.value
    assert occurrence_count == 0


def test_expired_running_operation_can_be_quarantined_after_fence_block(tmp_path):
    manager, path = _manager(tmp_path)
    claim = _claim(manager)
    assert claim is not None
    assert authorize_and_mark_running(
        manager, claim, privacy_version=PRIVACY_VERSION, now=NOW
    ) is not None
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE user_authorization_fences SET dispatch_blocked=1, reason='privacy_revoke' WHERE user_id=?",
            (USER_ID,),
        )

    recover_active_occurrence(
        manager, claim.occurrence_id, privacy_version=PRIVACY_VERSION,
        now=NOW + timedelta(minutes=6),
    )
    with sqlite3.connect(path) as db:
        status = db.execute(
            "SELECT status FROM external_operations WHERE operation_id=?",
            (str(claim.operation_id),),
        ).fetchone()[0]
    assert status == ExternalOperationStatus.UNKNOWN.value


def test_blocked_fence_prevents_new_reminder_claim(tmp_path):
    manager, path = _manager(tmp_path)
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE user_authorization_fences SET dispatch_blocked=1, reason='privacy_revoke' WHERE user_id=?",
            (USER_ID,),
        )

    assert _claim(manager) is None
    with sqlite3.connect(path) as db:
        occurrence_count = db.execute(
            "SELECT COUNT(*) FROM reminder_deliveries WHERE user_id=?",
            (USER_ID,),
        ).fetchone()[0]
    assert occurrence_count == 0


def test_blocked_fence_releases_claimed_operation_and_purges_occurrence(tmp_path):
    manager, path = _manager(tmp_path)
    claim = _claim(manager)
    assert claim is not None
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE user_authorization_fences SET dispatch_blocked=1, reason='privacy_revoke' WHERE user_id=?",
            (USER_ID,),
        )

    recover_active_occurrence(
        manager, claim.occurrence_id, privacy_version=PRIVACY_VERSION, now=NOW,
    )
    with sqlite3.connect(path) as db:
        status = db.execute(
            "SELECT status FROM external_operations WHERE operation_id=?",
            (str(claim.operation_id),),
        ).fetchone()[0]
        occurrence_count = db.execute(
            "SELECT COUNT(*) FROM reminder_deliveries WHERE occurrence_id=?",
            (str(claim.occurrence_id),),
        ).fetchone()[0]
    assert status == ExternalOperationStatus.RETRYABLE_FAILURE.value
    assert occurrence_count == 0


def test_confirmed_success_after_privacy_revoke_does_not_restore_deleted_schedule(tmp_path):
    manager, path = _manager(tmp_path)
    claim = _claim(manager)
    assert claim is not None
    assert authorize_and_mark_running(
        manager, claim, privacy_version=PRIVACY_VERSION, now=NOW
    ) is not None
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE user_authorization_fences SET dispatch_blocked=1, reason='privacy_revoke' WHERE user_id=?",
            (USER_ID,),
        )
        db.execute("DELETE FROM user_reminders WHERE user_id=?", (USER_ID,))

    assert finalize_reminder_success(manager, claim, now=NOW + timedelta(seconds=2)) is False
    with sqlite3.connect(path) as db:
        status = db.execute(
            "SELECT status FROM external_operations WHERE operation_id=?",
            (str(claim.operation_id),),
        ).fetchone()[0]
        occurrence_count = db.execute(
            "SELECT COUNT(*) FROM reminder_deliveries WHERE occurrence_id=?",
            (str(claim.occurrence_id),),
        ).fetchone()[0]
        reminder_count = db.execute(
            "SELECT COUNT(*) FROM user_reminders WHERE user_id=?",
            (USER_ID,),
        ).fetchone()[0]
    assert status == ExternalOperationStatus.SUCCEEDED.value
    assert occurrence_count == 0
    assert reminder_count == 0


def test_pre_send_authorization_releases_and_purges_when_fence_is_blocked(tmp_path):
    manager, path = _manager(tmp_path)
    claim = _claim(manager)
    assert claim is not None
    with sqlite3.connect(path) as db:
        db.execute(
            "UPDATE user_authorization_fences SET dispatch_blocked=1, reason='privacy_revoke' WHERE user_id=?",
            (USER_ID,),
        )

    assert authorize_and_mark_running(
        manager, claim, privacy_version=PRIVACY_VERSION, now=NOW
    ) is None
    with sqlite3.connect(path) as db:
        status = db.execute(
            "SELECT status FROM external_operations WHERE operation_id=?",
            (str(claim.operation_id),),
        ).fetchone()[0]
        occurrence_count = db.execute(
            "SELECT COUNT(*) FROM reminder_deliveries WHERE occurrence_id=?",
            (str(claim.occurrence_id),),
        ).fetchone()[0]
    assert status == ExternalOperationStatus.RETRYABLE_FAILURE.value
    assert occurrence_count == 0
