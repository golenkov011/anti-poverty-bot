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
        conn.execute("CREATE TABLE external_operations (operation_id TEXT PRIMARY KEY)")
        conn.execute("CREATE TABLE external_operation_identity_aliases (operation_id TEXT PRIMARY KEY)")
        conn.execute("CREATE TABLE external_operation_audit_events (event_id TEXT PRIMARY KEY)")
        conn.execute("CREATE TABLE external_operation_notifications (notification_id TEXT PRIMARY KEY)")
        conn.execute("CREATE TABLE user_authorization_fences (user_id INTEGER PRIMARY KEY)")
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

    assert check_sqlite_schema_readiness(database, MANIFEST_PATH) == 2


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
            "UPDATE schema_migrations SET checksum=? WHERE schema_version=2",
            ("0" * 64,),
        )

    with pytest.raises(SQLiteSchemaReadinessError, match="history"):
        check_sqlite_schema_readiness(database, MANIFEST_PATH)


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

    assert check_sqlite_schema_readiness(database, MANIFEST_PATH) == 2
    assert database.read_bytes() == before


def test_readiness_fails_on_unknown_extra_migration_receipt(tmp_path):
    database = tmp_path / "future-version.sqlite3"
    _seed_ready_database(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO schema_migrations "
            "(migration_key,checksum,applied_at,schema_version) VALUES (?,?,?,?)",
            ("20261230_003_future", "f" * 64, "2026-12-30T00:00:00+00:00", 3),
        )

    with pytest.raises(SQLiteSchemaReadinessError, match="history"):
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
    ) == 2
    assert check_sqlite_schema_readiness(database, MANIFEST_PATH) == 2
    assert apply_sqlite_migrations(
        database, allow_unversioned_baseline=True, manifest_path=MANIFEST_PATH
    ) == 2


def test_manual_migration_refuses_partial_unversioned_external_schema(tmp_path):
    database = tmp_path / "partial-external.sqlite3"
    _seed_legacy_application_tables(database)
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE external_operations (operation_id TEXT PRIMARY KEY)")

    with pytest.raises(SQLiteSchemaReadinessError, match="unversioned external-operation"):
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
    _seed_legacy_application_tables(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "CREATE TABLE schema_migrations (migration_key TEXT PRIMARY KEY, "
            "checksum TEXT NOT NULL, applied_at TEXT NOT NULL, schema_version INTEGER NOT NULL)"
        )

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
