"""Read-only fail-closed checks for the supported SQLite schema."""

import json
import sqlite3
from pathlib import Path

import pytest

from sqlite_migrations import (
    SQLiteSchemaReadinessError,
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
