"""Read-only fail-closed checks for the supported SQLite schema."""

import json
import sqlite3
from pathlib import Path

import pytest

from sqlite_migrations import (
    SQLiteSchemaReadinessError,
    apply_sqlite_migrations,
    check_sqlite_schema_readiness,
)


ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "migrations" / "sqlite_manifest.json"


def _seed_ready_database(path, manifest=None):
    manifest = manifest or json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE schema_migrations ("
            "migration_key TEXT NOT NULL PRIMARY KEY, checksum TEXT NOT NULL, "
            "applied_at TEXT NOT NULL, schema_version INTEGER NOT NULL UNIQUE)"
        )
        for entry in manifest["migrations"]:
            conn.execute(
                "INSERT INTO schema_migrations "
                "(migration_key,checksum,applied_at,schema_version) VALUES (?,?,?,?)",
                (
                    entry["migration_key"],
                    entry["sha256"],
                    "2026-12-30T00:00:00+00:00",
                    entry["schema_version"],
                ),
            )
        conn.execute(
            "CREATE TABLE external_operations (operation_id TEXT PRIMARY KEY, "
            "domain TEXT CHECK (domain IN ('product', 'payment', 'operational', 'ai')), "
            "operation_type TEXT, provider TEXT, user_id INTEGER, generation_id TEXT, "
            "external_reference_hash TEXT, reference_algorithm_version TEXT, reference_key_version TEXT, "
            "CHECK (operation_type != 'telegram_reminder_send' OR "
            "(domain = 'operational' AND user_id IS NOT NULL AND generation_id IS NULL)), "
            "CHECK (domain <> 'ai' OR (operation_type = 'ai_message_response' AND "
            "provider = 'telegram' AND generation_id IS NULL AND external_reference_hash IS NULL "
            "AND reference_algorithm_version IS NULL AND reference_key_version IS NULL)))"
        )
        conn.execute("CREATE TABLE external_operation_identity_aliases (operation_id TEXT PRIMARY KEY, domain TEXT CHECK (domain IN ('product', 'payment', 'operational', 'ai')))")
        conn.execute("CREATE TABLE external_operation_audit_events (event_id TEXT PRIMARY KEY, domain TEXT CHECK (domain IN ('product', 'payment', 'operational', 'ai')))")
        conn.execute("CREATE TABLE external_operation_notifications (notification_id TEXT PRIMARY KEY)")
        conn.execute("CREATE TABLE user_authorization_fences (user_id INTEGER PRIMARY KEY)")
        conn.execute(
            "CREATE TABLE reminder_deliveries ("
            "occurrence_id TEXT PRIMARY KEY, delivery_key TEXT NOT NULL UNIQUE, "
            "source_kind TEXT NOT NULL, source_id TEXT NOT NULL, user_id INTEGER NOT NULL, "
            "scheduled_at TEXT NOT NULL, schedule_revision INTEGER NOT NULL, task_revision INTEGER, "
            "external_operation_id TEXT UNIQUE, occurrence_state TEXT NOT NULL, "
            "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, "
            "FOREIGN KEY (external_operation_id) REFERENCES external_operations(operation_id) "
            "ON DELETE RESTRICT ON UPDATE RESTRICT)"
        )
        conn.execute(
            "CREATE INDEX idx_reminder_deliveries_due_state_scheduled_occurrence "
            "ON reminder_deliveries (occurrence_state, scheduled_at, occurrence_id)"
        )
        conn.execute(
            "CREATE INDEX idx_reminder_deliveries_user_source_revision "
            "ON reminder_deliveries (user_id, source_kind, source_id, schedule_revision, task_revision)"
        )
        conn.execute(
            "CREATE TRIGGER trg_reminder_deliveries_identity_immutable_before_update "
            "BEFORE UPDATE ON reminder_deliveries BEGIN SELECT RAISE(ABORT, 'immutable'); END"
        )
        conn.execute(
            "CREATE TABLE payment_recovery_confirmations ("
            "charge_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL, admin_id BIGINT NOT NULL, "
            "auto_renew INTEGER, created_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending')"
        )
        conn.executescript(
            (ROOT / "migrations" / "sqlite_payment_recovery_evidence_provenance_v4.sql").read_text(
                encoding="utf-8"
            )
        )
        conn.executescript(
            (ROOT / "migrations" / "sqlite_telegram_subscription_update_inbox_v5.sql").read_text(
                encoding="utf-8"
            )
        )
        conn.executescript(
            (ROOT / "migrations" / "sqlite_processed_canceled_reconciliation_v6.sql").read_text(
                encoding="utf-8"
            )
        )
        conn.execute(
            "CREATE TABLE user_reminders ("
            "user_id INTEGER PRIMARY KEY, schedule_revision INTEGER NOT NULL DEFAULT 1)"
        )
        conn.execute(
            "CREATE TABLE task_reminders ("
            "task_id TEXT PRIMARY KEY, schedule_revision INTEGER NOT NULL DEFAULT 1)"
        )
        conn.execute(
            "CREATE TABLE action_tasks ("
            "task_id TEXT PRIMARY KEY, task_revision INTEGER NOT NULL DEFAULT 1)"
        )


def test_readiness_accepts_exact_supported_sqlite_schema(tmp_path):
    database = tmp_path / "ready.sqlite3"
    _seed_ready_database(database)

    assert check_sqlite_schema_readiness(database, MANIFEST_PATH) == 7


def test_readiness_fails_when_migration_ledger_is_missing(tmp_path):
    database = tmp_path / "missing-ledger.sqlite3"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE user_reminders (user_id INTEGER PRIMARY KEY)")

    with pytest.raises(SQLiteSchemaReadinessError, match="migration ledger"):
        check_sqlite_schema_readiness(database, MANIFEST_PATH)


def test_readiness_fails_on_receipt_checksum_conflict(tmp_path):
    database = tmp_path / "bad-checksum.sqlite3"
    _seed_ready_database(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE schema_migrations SET checksum=? WHERE schema_version=3",
            ("0" * 64,),
        )

    with pytest.raises(SQLiteSchemaReadinessError, match="history"):
        check_sqlite_schema_readiness(database, MANIFEST_PATH)


def test_recovery_provenance_trigger_rejects_partial_provider_identity(tmp_path):
    database = tmp_path / "partial-provider-identity.sqlite3"
    _seed_ready_database(database)

    with sqlite3.connect(database) as conn:
        with pytest.raises(sqlite3.IntegrityError, match="invalid payment recovery evidence"):
            conn.execute(
                "INSERT INTO payment_recovery_confirmations "
                "(charge_id,user_id,admin_id,auto_renew,created_at,status,evidence_source,"
                "provider_bot_identity,provider_update_id) "
                "VALUES ('partial-provider',1,7,0,'2026-12-30T00:00:00Z','processing',"
                "'provider_receipt','test-bot',NULL)"
            )


def test_readiness_fails_when_revision_column_is_missing(tmp_path):
    database = tmp_path / "missing-column.sqlite3"
    _seed_ready_database(database)
    with sqlite3.connect(database) as conn:
        conn.execute("ALTER TABLE action_tasks RENAME TO action_tasks_with_revision")
        conn.execute(
            "CREATE TABLE action_tasks (task_id TEXT PRIMARY KEY, status TEXT NOT NULL)"
        )

    with pytest.raises(SQLiteSchemaReadinessError, match="task_revision"):
        check_sqlite_schema_readiness(database, MANIFEST_PATH)


def test_readiness_is_read_only(tmp_path):
    database = tmp_path / "read-only.sqlite3"
    _seed_ready_database(database)
    before = database.read_bytes()

    assert check_sqlite_schema_readiness(database, MANIFEST_PATH) == 7
    assert database.read_bytes() == before


def test_readiness_fails_on_unknown_extra_migration_receipt(tmp_path):
    database = tmp_path / "future-version.sqlite3"
    _seed_ready_database(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO schema_migrations "
            "(migration_key,checksum,applied_at,schema_version) VALUES (?,?,?,?)",
            ("20270101_002_future", "f" * 64, "2027-01-01T00:00:00+00:00", 7),
        )

    with pytest.raises(SQLiteSchemaReadinessError, match="history"):
        check_sqlite_schema_readiness(database, MANIFEST_PATH)


def test_readiness_rejects_processed_canceled_receipt_without_reconciliation_marker(tmp_path):
    database = tmp_path / "missing-cancellation-reconciliation-marker.sqlite3"
    _seed_ready_database(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO telegram_subscription_update_inbox "
            "(bot_identity,update_id,user_id,payload_digest,digest_algorithm_version,"
            "digest_key_version,state,received_at,status,processed_at) "
            "VALUES ('test-bot',1,99,?,'hmac-sha256-v1','V1','canceled',"
            "'2027-01-01T00:00:00Z','processed','2027-01-01T00:01:00Z')",
            ("a" * 64,),
        )

    with pytest.raises(SQLiteSchemaReadinessError, match="inbox data is invalid"):
        check_sqlite_schema_readiness(database, MANIFEST_PATH)


def test_readiness_fails_when_revision_data_is_not_a_positive_integer(tmp_path):
    database = tmp_path / "invalid-revision.sqlite3"
    _seed_ready_database(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO action_tasks (task_id,task_revision) VALUES ('invalid',0)"
        )

    with pytest.raises(SQLiteSchemaReadinessError, match="Revision data is invalid"):
        check_sqlite_schema_readiness(database, MANIFEST_PATH)


def test_readiness_rejects_non_object_manifest(tmp_path):
    manifest = tmp_path / "invalid-manifest.json"
    manifest.write_text("[]", encoding="utf-8")

    with pytest.raises(SQLiteSchemaReadinessError, match="root must be an object"):
        check_sqlite_schema_readiness(tmp_path / "unused.sqlite3", manifest)


def _seed_legacy_application_tables(path, *, include_action_tasks=True):
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE user_reminders (user_id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE task_reminders (task_id TEXT PRIMARY KEY, enabled INTEGER NOT NULL)"
        )
        if include_action_tasks:
            conn.execute(
                "CREATE TABLE action_tasks (task_id TEXT PRIMARY KEY, status TEXT NOT NULL)"
            )
        conn.execute(
            "CREATE TABLE payment_recovery_confirmations ("
            "charge_id TEXT PRIMARY KEY, user_id BIGINT NOT NULL, admin_id BIGINT NOT NULL, "
            "auto_renew INTEGER, created_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending')"
        )


def test_manual_migration_requires_explicit_unversioned_baseline_confirmation(tmp_path):
    database = tmp_path / "unversioned.sqlite3"
    _seed_legacy_application_tables(database)

    with pytest.raises(SQLiteSchemaReadinessError, match="explicit baseline confirmation"):
        apply_sqlite_migrations(database, manifest_path=MANIFEST_PATH)

    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone() is None


def test_manual_migration_applies_exact_chain_and_is_idempotent(tmp_path):
    database = tmp_path / "migration-chain.sqlite3"
    _seed_legacy_application_tables(database)

    assert apply_sqlite_migrations(
        database, allow_unversioned_baseline=True, manifest_path=MANIFEST_PATH
    ) == 7
    assert check_sqlite_schema_readiness(database, MANIFEST_PATH) == 7
    assert apply_sqlite_migrations(
        database, allow_unversioned_baseline=True, manifest_path=MANIFEST_PATH
    ) == 7


def test_manual_migration_refuses_partial_unversioned_external_schema(tmp_path):
    database = tmp_path / "partial-external.sqlite3"
    _seed_legacy_application_tables(database)
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE external_operations (operation_id TEXT PRIMARY KEY)")

    with pytest.raises(SQLiteSchemaReadinessError, match="Unversioned external-operation"):
        apply_sqlite_migrations(
            database, allow_unversioned_baseline=True, manifest_path=MANIFEST_PATH
        )


def test_manual_migration_preflights_required_application_tables(tmp_path):
    database = tmp_path / "missing-application-table.sqlite3"
    _seed_legacy_application_tables(database, include_action_tasks=False)

    with pytest.raises(SQLiteSchemaReadinessError, match="action_tasks"):
        apply_sqlite_migrations(
            database, allow_unversioned_baseline=True, manifest_path=MANIFEST_PATH
        )

    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone() is None


def test_manual_migration_refuses_empty_or_unknown_ledger(tmp_path):
    database = tmp_path / "unknown-ledger.sqlite3"
    _seed_ready_database(database)
    with sqlite3.connect(database) as conn:
        conn.execute("DELETE FROM schema_migrations")

    with pytest.raises(SQLiteSchemaReadinessError, match="history"):
        apply_sqlite_migrations(
            database, allow_unversioned_baseline=True, manifest_path=MANIFEST_PATH
        )


def test_readiness_fails_when_external_operation_schema_table_is_missing(tmp_path):
    database = tmp_path / "missing-external-table.sqlite3"
    _seed_ready_database(database)
    with sqlite3.connect(database) as conn:
        conn.execute("DROP TABLE external_operation_notifications")

    with pytest.raises(SQLiteSchemaReadinessError, match="external_operation_notifications"):
        check_sqlite_schema_readiness(database, MANIFEST_PATH)


def test_manual_migration_rolls_back_baseline_when_revision_ddl_conflicts(tmp_path):
    database = tmp_path / "atomic-rollback.sqlite3"
    _seed_legacy_application_tables(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "ALTER TABLE action_tasks ADD COLUMN task_revision INTEGER NOT NULL DEFAULT 1"
        )

    with pytest.raises(SQLiteSchemaReadinessError, match="Explicit SQLite migration failed"):
        apply_sqlite_migrations(
            database, allow_unversioned_baseline=True, manifest_path=MANIFEST_PATH
        )

    with sqlite3.connect(database) as conn:
        names = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert "schema_migrations" not in names
    assert "external_operations" not in names


def test_readiness_fails_when_reminder_occurrence_index_is_missing(tmp_path):
    database = tmp_path / "missing-reminder-index.sqlite3"
    _seed_ready_database(database)
    with sqlite3.connect(database) as conn:
        conn.execute("DROP INDEX idx_reminder_deliveries_due_state_scheduled_occurrence")
    with pytest.raises(SQLiteSchemaReadinessError, match="indexes are incomplete"):
        check_sqlite_schema_readiness(database, MANIFEST_PATH)


def test_readiness_fails_when_reminder_occurrence_foreign_key_is_missing(tmp_path):
    database = tmp_path / "missing-reminder-fk.sqlite3"
    _seed_ready_database(database)
    with sqlite3.connect(database) as conn:
        conn.execute("ALTER TABLE reminder_deliveries RENAME TO old_reminder_deliveries")
        conn.execute(
            "CREATE TABLE reminder_deliveries ("
            "occurrence_id TEXT PRIMARY KEY, delivery_key TEXT NOT NULL UNIQUE, "
            "source_kind TEXT NOT NULL, source_id TEXT NOT NULL, user_id INTEGER NOT NULL, "
            "scheduled_at TEXT NOT NULL, schedule_revision INTEGER NOT NULL, task_revision INTEGER, "
            "external_operation_id TEXT UNIQUE, occurrence_state TEXT NOT NULL, "
            "created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )
        conn.execute("DROP TABLE old_reminder_deliveries")
        conn.execute(
            "CREATE INDEX idx_reminder_deliveries_due_state_scheduled_occurrence "
            "ON reminder_deliveries (occurrence_state, scheduled_at, occurrence_id)"
        )
        conn.execute(
            "CREATE INDEX idx_reminder_deliveries_user_source_revision "
            "ON reminder_deliveries (user_id, source_kind, source_id, schedule_revision, task_revision)"
        )
    with pytest.raises(SQLiteSchemaReadinessError, match="foreign key is missing"):
        check_sqlite_schema_readiness(database, MANIFEST_PATH)

def test_readiness_fails_when_subscription_update_inbox_table_is_missing(tmp_path):
    database = tmp_path / "missing-subscription-inbox.sqlite3"
    _seed_ready_database(database)
    with sqlite3.connect(database) as conn:
        conn.execute("DROP TABLE telegram_subscription_update_inbox")

    with pytest.raises(SQLiteSchemaReadinessError, match="subscription-update schema tables"):
        check_sqlite_schema_readiness(database, MANIFEST_PATH)


def test_readiness_fails_when_subscription_update_conflict_index_is_missing(tmp_path):
    database = tmp_path / "missing-subscription-conflict-index.sqlite3"
    _seed_ready_database(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "DROP INDEX idx_telegram_subscription_update_conflicts_bot_user_update"
        )

    with pytest.raises(SQLiteSchemaReadinessError, match="index is missing or incompatible"):
        check_sqlite_schema_readiness(database, MANIFEST_PATH)


def test_readiness_rejects_extra_raw_payload_column_in_subscription_inbox(tmp_path):
    database = tmp_path / "raw-payload-column.sqlite3"
    _seed_ready_database(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "ALTER TABLE telegram_subscription_update_inbox "
            "ADD COLUMN invoice_payload TEXT"
        )

    with pytest.raises(SQLiteSchemaReadinessError, match="columns are incomplete or incompatible"):
        check_sqlite_schema_readiness(database, MANIFEST_PATH)



def test_v6_migration_backfills_only_processed_canceled_receipts(tmp_path):
    database = tmp_path / "v6-backfill.sqlite3"
    with sqlite3.connect(database) as conn:
        conn.execute(
            "CREATE TABLE telegram_subscription_update_inbox ("
            "bot_identity TEXT NOT NULL, update_id INTEGER NOT NULL, "
            "user_id INTEGER NOT NULL, state TEXT NOT NULL, status TEXT NOT NULL, "
            "received_at TEXT NOT NULL, PRIMARY KEY(bot_identity,update_id))"
        )
        conn.executemany(
            "INSERT INTO telegram_subscription_update_inbox "
            "(bot_identity,update_id,user_id,state,status,received_at) VALUES (?,?,?,?,?,?)",
            [
                ("bot", 1, 10, "canceled", "processed", "2026-12-31T00:00:00.000000Z"),
                ("bot", 2, 10, "active", "processed", "2026-12-31T00:01:00.000000Z"),
                ("bot", 3, 10, "canceled", "received", "2026-12-31T00:02:00.000000Z"),
                ("bot", 4, 10, "failed", "needs_review", "2026-12-31T00:03:00.000000Z"),
            ],
        )
        migration = (ROOT / "migrations" / "sqlite_processed_canceled_reconciliation_v6.sql").read_text(
            encoding="utf-8"
        )
        conn.executescript(migration)
        rows = conn.execute(
            "SELECT update_id,cancellation_reconciliation_status "
            "FROM telegram_subscription_update_inbox ORDER BY update_id"
        ).fetchall()
    assert rows == [(1, "pending"), (2, "not_applicable"),
                    (3, "not_applicable"), (4, "not_applicable")]


def test_sqlite_v7_accepts_anonymizable_ai_operation_and_preserves_audit_invariants(tmp_path):
    database = tmp_path / "ai-operation-v7.sqlite3"
    _seed_legacy_application_tables(database)

    assert apply_sqlite_migrations(
        database, allow_unversioned_baseline=True, manifest_path=MANIFEST_PATH
    ) == 7

    with sqlite3.connect(database) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute(
            "INSERT INTO external_operations ("
            "operation_id,domain,operation_type,provider,user_id,generation_id,"
            "external_reference_hash,reference_algorithm_version,reference_key_version,"
            "fingerprint_hash,fingerprint_schema_version,workflow_id,status,attempt_count,"
            "fencing_version,lease_owner,lease_token,lease_expires_at,created_at,"
            "envelope_created_at,updated_at,completed_at"
            ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "ai-op-1", "ai", "ai_message_response", "telegram", 123, None,
                None, None, None, "a" * 64, 1, None, "prepared", 0, 0,
                None, None, None, "2027-01-03T00:00:00Z",
                "2027-01-03T00:00:00Z", "2027-01-03T00:00:00Z", None,
            ),
        )
        conn.execute(
            "INSERT INTO external_operation_identity_aliases ("
            "domain,user_id,provider,operation_type,external_reference_hash,"
            "reference_algorithm_version,reference_key_version,operation_id,created_at"
            ") VALUES ('ai',123,'telegram','ai_message_response',?,'hmac-sha256-v1','V1',"
            "'ai-op-1','2027-01-03T00:00:00Z')",
            ("b" * 64,),
        )
        conn.execute(
            "INSERT INTO external_operation_audit_events ("
            "event_id,operation_id,domain,action_code,prior_status,resulting_status,"
            "actor_ref_hash,evidence_ref_hash,created_at"
            ") VALUES ('ai-audit-1','ai-op-1','ai','prepared',NULL,'prepared',NULL,NULL,"
            "'2027-01-03T00:00:00Z')"
        )
        conn.execute(
            "UPDATE external_operations SET user_id=NULL WHERE operation_id='ai-op-1'"
        )
        assert conn.execute(
            "SELECT user_id,domain FROM external_operations WHERE operation_id='ai-op-1'"
        ).fetchone() == (None, "ai")
        assert conn.execute(
            "SELECT user_id FROM external_operation_identity_aliases WHERE operation_id='ai-op-1'"
        ).fetchone() == (123,)
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute(
                "UPDATE external_operation_audit_events SET action_code='changed' "
                "WHERE event_id='ai-audit-1'"
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO external_operations ("
                "operation_id,domain,operation_type,provider,user_id,generation_id,"
                "external_reference_hash,reference_algorithm_version,reference_key_version,"
                "fingerprint_hash,fingerprint_schema_version,status,attempt_count,fencing_version,"
                "created_at,envelope_created_at,updated_at"
                ") VALUES ('ai-invalid','ai','ai_message_response','telegram',123,NULL,?,"
                "'hmac-sha256-v1','V1',?,1,'prepared',0,0,'t','t','t')",
                ("c" * 64, "d" * 64),
            )
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
