import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
LEDGER_SQL_PATH = ROOT / "migrations" / "postgres_schema_migrations_ledger_v1.sql"
FENCE_SQL_PATH = ROOT / "migrations" / "postgres_user_authorization_fence_v1.sql"
MANIFEST_PATH = ROOT / "migrations" / "postgres_migration_manifest_v1.json"


def _read_utf8_lf(path: Path) -> bytes:
    raw = path.read_bytes()
    assert not raw.startswith(b"\\xef\\xbb\\xbf")
    assert b"\\r\\n" not in raw
    assert raw.endswith(b"\\n")
    raw.decode("utf-8")
    return raw


def test_ledger_declares_exact_four_field_receipt_shape():
    sql = _read_utf8_lf(LEDGER_SQL_PATH).decode("utf-8")

    assert "CREATE TABLE schema_migrations" in sql
    assert "migration_key TEXT NOT NULL" in sql
    assert "checksum TEXT NOT NULL" in sql
    assert "applied_at TEXT NOT NULL" in sql
    assert "schema_version BIGINT NOT NULL" in sql


def test_ledger_enforces_key_checksum_timestamp_and_positive_version():
    sql = _read_utf8_lf(LEDGER_SQL_PATH).decode("utf-8")

    assert "migration_key ~ '^g[0-9]{3}_[a-z0-9]+(_[a-z0-9]+)*$'" in sql
    assert "checksum ~ '^[0-9a-f]{64}$'" in sql
    assert "applied_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$'" in sql
    assert "CHECK (schema_version > 0)" in sql


def test_ledger_has_primary_key_and_unique_resulting_version():
    sql = _read_utf8_lf(LEDGER_SQL_PATH).decode("utf-8")

    assert "PRIMARY KEY (migration_key)" in sql
    assert "UNIQUE (schema_version)" in sql


def test_row_update_and_delete_are_rejected_by_trigger():
    sql = _read_utf8_lf(LEDGER_SQL_PATH).decode("utf-8")

    assert "BEFORE UPDATE OR DELETE ON schema_migrations" in sql
    assert "FOR EACH ROW" in sql
    assert "ERRCODE = '55000'" in sql


def test_truncate_is_rejected_by_statement_trigger():
    sql = _read_utf8_lf(LEDGER_SQL_PATH).decode("utf-8")

    assert "BEFORE TRUNCATE ON schema_migrations" in sql
    assert "FOR EACH STATEMENT" in sql
    assert "EXECUTE FUNCTION reject_schema_migrations_mutation()" in sql


def test_manifest_proposes_g374_as_first_linear_migration():
    manifest = json.loads(_read_utf8_lf(MANIFEST_PATH))

    assert manifest["status"] == "PROPOSED_NOT_APPROVED_FOR_EXECUTION"
    assert manifest["baseline"]["schema_version"] == 0
    assert manifest["migrations"] == [
        {
            "migration_key": "g374_user_authorization_fence",
            "path": "migrations/postgres_user_authorization_fence_v1.sql",
            "sha256": "e1bba4f729146cb9c05fa682cc42da7cd5902000f645abac383b25b438fa939f",
            "expected_predecessor_version": 0,
            "schema_version": 1,
            "status": "PROPOSED_NOT_APPROVED_FOR_EXECUTION",
        }
    ]


def test_manifest_checksums_match_exact_artifact_bytes():
    manifest = json.loads(_read_utf8_lf(MANIFEST_PATH))
    bootstrap = manifest["baseline"]["ledger_bootstrap"]
    migration = manifest["migrations"][0]

    assert hashlib.sha256(_read_utf8_lf(ROOT / bootstrap["path"])).hexdigest() == bootstrap["sha256"]
    assert hashlib.sha256(_read_utf8_lf(ROOT / migration["path"])).hexdigest() == migration["sha256"]


def test_manifest_keeps_ledger_bootstrap_outside_its_own_receipt_chain():
    manifest = json.loads(_read_utf8_lf(MANIFEST_PATH))

    assert manifest["baseline"]["ledger_bootstrap"]["installation"] == (
        "separately approved bootstrap; not self-recorded"
    )
    assert "does not authorize target inspection" in manifest["approval_boundary"]
