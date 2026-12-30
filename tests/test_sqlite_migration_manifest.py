"""Source-level contract tests for the SQLite migration chain."""

import hashlib
import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "migrations"
MANIFEST_PATH = MIGRATIONS / "sqlite_manifest.json"
BASELINE_KEY = "20261230_001_sqlite_external_operation"
BASELINE_SHA256 = "611ecd2774083065c4eacace61c2417867bfc85e733bf009a573320bfabf5835"
REVISION_KEY = "20261230_002_reminder_source_revisions"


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

    assert current_version == 2
    assert keys == [BASELINE_KEY, REVISION_KEY]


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
    assert not re.search(r"^\s*(begin|commit|rollback)\b", sql, re.MULTILINE)
