"""Source-level contract tests for the SQLite migration chain."""

import hashlib
import json
import re
import sqlite3
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "migrations"
MANIFEST_PATH = MIGRATIONS / "sqlite_manifest.json"
BASELINE_KEY = "20261230_001_sqlite_external_operation"
BASELINE_SHA256 = "611ecd2774083065c4eacace61c2417867bfc85e733bf009a573320bfabf5835"
REVISION_KEY = "20261230_002_reminder_source_revisions"
OCCURRENCE_KEY = "20261230_003_reminder_occurrence_external_operation_scope"
RECOVERY_KEY = "20261230_004_payment_recovery_evidence_provenance"
SUBSCRIPTION_INBOX_KEY = "20261230_005_telegram_subscription_update_inbox"
CANCELED_RECONCILIATION_KEY = "20270101_001_processed_canceled_reconciliation"
AI_EXTERNAL_OPERATION_KEY = "20270103_001_sqlite_ai_external_operation_domain"


def _manifest():
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def test_sqlite_manifest_has_unique_contiguous_version_chain():
    manifest = _manifest()

    assert manifest["format_version"] == 1
    assert manifest["backend"] == "sqlite"
    assert manifest["canonical_migration_key_format"] == "YYYYMMDD_NNN_short_slug"

    entries = manifest["migrations"]
    keys = [entry["migration_key"] for entry in entries]
    assert len(keys) == len(set(keys))
    assert all(re.fullmatch(r"\d{8}_\d{3}_[a-z0-9_]+", key) for key in keys)

    current_version = 0
    for entry in entries:
        assert entry["predecessor_schema_version"] == current_version
        assert entry["schema_version"] == current_version + 1
        current_version = entry["schema_version"]

    assert current_version == 7
    assert keys == [
        BASELINE_KEY, REVISION_KEY, OCCURRENCE_KEY, RECOVERY_KEY,
        SUBSCRIPTION_INBOX_KEY, CANCELED_RECONCILIATION_KEY, AI_EXTERNAL_OPERATION_KEY,
    ]


def test_sqlite_manifest_checksums_match_exact_artifact_bytes():
    for entry in _manifest()["migrations"]:
        artifact = MIGRATIONS / entry["file"]
        assert artifact.is_file()
        digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
        assert digest == entry["sha256"]


def test_existing_external_operation_baseline_identity_is_pinned():
    entry = _manifest()["migrations"][0]

    assert entry["migration_key"] == BASELINE_KEY
    assert entry["file"] == "sqlite_external_operation_schema_v1.sql"
    assert entry["predecessor_schema_version"] == 0
    assert entry["schema_version"] == 1
    assert entry["sha256"] == BASELINE_SHA256


def test_revision_migration_adds_only_the_three_approved_revision_columns():
    entry = _manifest()["migrations"][1]
    sql = (MIGRATIONS / entry["file"]).read_text(encoding="utf-8")
    normalized = " ".join(sql.split()).casefold()

    expected = (
        "alter table user_reminders add column "
        "schedule_revision integer not null default 1;",
        "alter table task_reminders add column "
        "schedule_revision integer not null default 1;",
        "alter table action_tasks add column "
        "task_revision integer not null default 1;",
    )
    for statement in expected:
        assert statement in normalized

    assert normalized.count("alter table ") == 3
    assert "create trigger" not in normalized


def test_migration_artifact_leaves_receipt_and_transaction_to_runner():
    entry = _manifest()["migrations"][1]
    sql = (MIGRATIONS / entry["file"]).read_text(encoding="utf-8").casefold()

    assert "insert into schema_migrations" not in sql
    assert not re.search(r"^\s*(?:begin(?:\s+(?:immediate|exclusive|deferred|transaction))?\s*;|commit\s*;|rollback\s*;)", sql, re.MULTILINE)


def test_reminder_occurrence_migration_rebuilds_operation_scope_and_preserves_children():
    entry = _manifest()["migrations"][2]
    sql = (MIGRATIONS / entry["file"]).read_text(encoding="utf-8").casefold()
    assert entry["migration_key"] == OCCURRENCE_KEY
    assert entry["predecessor_schema_version"] == 2
    assert entry["schema_version"] == 3
    assert "create table external_operations_v3" in sql
    assert "insert into external_operations_v3" in sql
    assert "drop table external_operations" in sql
    assert "alter table external_operations_v3 rename to external_operations" in sql
    assert "telegram_reminder_send" in sql
    assert "generation_id is null" in sql
    assert "create table reminder_deliveries" in sql
    assert "length(delivery_key) between 1 and 256" in sql
    assert "references external_operations(operation_id)" in sql
    assert "on delete restrict" in sql
    for name in (
        "idx_external_operations_status_lease_expires_at_updated_at_operation_id",
        "idx_external_operations_status_updated_at_operation_id",
        "idx_external_operations_domain_status_updated_at_operation_id",
        "idx_external_operations_user_id_domain_created_at",
        "idx_external_operations_workflow_id_where_workflow_id_not_null",
        "idx_external_operations_generation_id_domain_status_where_generation_id_not_null",
    ):
        assert name in sql
    assert "insert into schema_migrations" not in sql
    assert not re.search(r"^\s*(?:begin(?:\s+(?:immediate|exclusive|deferred|transaction))?\s*;|commit\s*;|rollback\s*;)", sql, re.MULTILINE)


def test_reminder_migration_runner_checks_foreign_keys_before_commit_and_restores_enforcement():
    source = (ROOT / "sqlite_migrations.py").read_text(encoding="utf-8")
    off = source.index('connection.execute("PRAGMA foreign_keys=OFF")')
    begin = source.index('connection.execute("BEGIN IMMEDIATE")', off)
    check = source.index('connection.execute("PRAGMA foreign_key_check")', begin)
    commit = source.index("connection.commit()", check)
    on = source.index('connection.execute("PRAGMA foreign_keys=ON")', commit)
    assert off < begin < check < commit < on


def test_payment_recovery_provenance_migration_is_additive_and_short_lived():
    entry = _manifest()["migrations"][3]
    sql = (MIGRATIONS / entry["file"]).read_text(encoding="utf-8").casefold()
    assert entry["migration_key"] == RECOVERY_KEY
    assert entry["predecessor_schema_version"] == 3
    assert entry["schema_version"] == 4
    assert sql.count("alter table payment_recovery_confirmations") == 3
    assert "evidence_source" in sql
    assert "provider_bot_identity" in sql
    assert "provider_update_id" in sql
    assert "create trigger trg_payment_recovery_confirmation_evidence_insert" in sql
    assert "create trigger trg_payment_recovery_confirmation_evidence_update" in sql
    assert "raw_payload" not in sql
    assert "create table" not in sql
    assert "insert into schema_migrations" not in sql
    assert not re.search(r"^\s*(?:begin(?:\s+(?:immediate|exclusive|deferred|transaction))?\s*;|commit\s*;|rollback\s*;)", sql, re.MULTILINE)

def test_subscription_update_inbox_migration_creates_exact_t1_t2_schema():
    entry = _manifest()["migrations"][4]
    sql = (MIGRATIONS / entry["file"]).read_text(encoding="utf-8").casefold()
    assert entry["migration_key"] == SUBSCRIPTION_INBOX_KEY
    assert entry["predecessor_schema_version"] == 4
    assert entry["schema_version"] == 5
    assert "create table telegram_subscription_update_inbox" in sql
    assert "create table telegram_subscription_update_conflicts" in sql
    assert "primary key (bot_identity, update_id)" in sql
    assert "primary key (bot_identity, update_id, incoming_fingerprint)" in sql
    assert "hmac-sha256-v1" in sql
    assert "needs_review" in sql
    assert "raw_payload" not in sql
    assert "invoice_payload" not in sql
    assert "create index idx_telegram_subscription_update_inbox_user_status_received_update" in sql
    assert "create index idx_telegram_subscription_update_inbox_bot_user_received_update" in sql
    assert "create index idx_telegram_subscription_update_conflicts_bot_user_update" in sql
    assert "insert into schema_migrations" not in sql
    assert not re.search(r"^\s*(?:begin(?:\s+(?:immediate|exclusive|deferred|transaction))?\s*;|commit\s*;|rollback\s*;)", sql, re.MULTILINE)


def test_processed_canceled_reconciliation_migration_is_additive_and_backfills_pending():
    entry = _manifest()["migrations"][5]
    sql = (MIGRATIONS / entry["file"]).read_text(encoding="utf-8").casefold()
    assert entry["migration_key"] == CANCELED_RECONCILIATION_KEY
    assert entry["predecessor_schema_version"] == 5
    assert entry["schema_version"] == 6
    assert sql.count("alter table telegram_subscription_update_inbox") == 2
    assert "cancellation_reconciliation_status" in sql
    assert "cancellation_reconciliation_reason" in sql
    assert "'not_applicable', 'pending', 'completed', 'needs_review'" in sql
    assert "where status='processed' and state='canceled'" in sql
    assert "create index idx_telegram_subscription_update_canceled_reconciliation_pending" in sql
    assert "where status='processed'" in sql
    assert "insert into schema_migrations" not in sql
    assert not re.search(r"^\s*(?:begin(?:\s+(?:immediate|exclusive|deferred|transaction))?\s*;|commit\s*;|rollback\s*;)", sql, re.MULTILINE)


def test_processed_canceled_reconciliation_migration_backfills_only_processed_canceled_rows(
    tmp_path,
):
    database = tmp_path / "wp533-backfill.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE telegram_subscription_update_inbox ("
            "bot_identity TEXT NOT NULL, update_id INTEGER NOT NULL, user_id INTEGER NOT NULL, "
            "payload_digest TEXT NOT NULL, digest_algorithm_version TEXT NOT NULL, "
            "digest_key_version TEXT NOT NULL, state TEXT NOT NULL, received_at TEXT NOT NULL, "
            "status TEXT NOT NULL, chain_initial_charge_id TEXT, sequence_epoch INTEGER, "
            "failure_reason TEXT, processed_at TEXT, PRIMARY KEY(bot_identity,update_id))"
        )
        connection.executemany(
            "INSERT INTO telegram_subscription_update_inbox "
            "(bot_identity,update_id,user_id,payload_digest,digest_algorithm_version,"
            "digest_key_version,state,received_at,status,processed_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            [
                ("bot", 1, 101, "a" * 64, "hmac-sha256-v1", "V1", "canceled",
                 "2027-01-01T00:00:00Z", "processed", "2027-01-01T00:01:00Z"),
                ("bot", 2, 102, "b" * 64, "hmac-sha256-v1", "V1", "active",
                 "2027-01-01T00:00:00Z", "processed", "2027-01-01T00:01:00Z"),
                ("bot", 3, 103, "c" * 64, "hmac-sha256-v1", "V1", "canceled",
                 "2027-01-01T00:00:00Z", "received", None),
            ],
        )
        migration = (MIGRATIONS / "sqlite_processed_canceled_reconciliation_v6.sql").read_text(
            encoding="utf-8"
        )
        connection.executescript(migration)
        rows = connection.execute(
            "SELECT update_id,cancellation_reconciliation_status "
            "FROM telegram_subscription_update_inbox ORDER BY update_id"
        ).fetchall()
        assert rows == [(1, "pending"), (2, "not_applicable"), (3, "not_applicable")]
        index = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' "
            "AND name='idx_telegram_subscription_update_canceled_reconciliation_pending'"
        ).fetchone()
        assert index is not None
