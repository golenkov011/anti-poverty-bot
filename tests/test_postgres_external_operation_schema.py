from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SQL_PATH = ROOT / "migrations" / "postgres_external_operation_schema_v2.sql"
MANIFEST_PATH = ROOT / "migrations" / "postgres_migration_manifest_v2.json"

EXPECTED_TABLES = [
    "external_operations",
    "external_operation_identity_aliases",
    "external_operation_audit_events",
    "external_operation_notifications",
]

EXPECTED_INDEXES = [
    "idx_external_operations_status_lease_expires_at_updated_at_operation_id",
    "idx_external_operations_status_updated_at_operation_id",
    "idx_external_operations_domain_status_updated_at_operation_id",
    "idx_external_operations_user_id_domain_created_at",
    "idx_external_operations_workflow_id_where_workflow_id_not_null",
    "idx_external_operations_generation_id_domain_status_where_generation_id_not_null",
    "idx_external_operation_identity_aliases_operation_id",
    "idx_external_operation_audit_events_operation_id_created_at_event_id",
    "idx_external_operation_audit_events_created_at_event_id",
    "idx_external_operation_notifications_delivered_at_delivery_unknown_created_at",
]

EXPECTED_COLUMNS = {
    "external_operations": [
        ("operation_id", "UUID"),
        ("domain", "TEXT"),
        ("operation_type", "TEXT"),
        ("provider", "TEXT"),
        ("user_id", "BIGINT"),
        ("generation_id", "UUID"),
        ("external_reference_hash", "TEXT"),
        ("reference_algorithm_version", "TEXT"),
        ("reference_key_version", "TEXT"),
        ("fingerprint_hash", "TEXT"),
        ("fingerprint_schema_version", "BIGINT"),
        ("workflow_id", "UUID"),
        ("status", "TEXT"),
        ("attempt_count", "BIGINT"),
        ("fencing_version", "BIGINT"),
        ("lease_owner", "TEXT"),
        ("lease_token", "UUID"),
        ("lease_expires_at", "TEXT"),
        ("created_at", "TEXT"),
        ("envelope_created_at", "TEXT"),
        ("updated_at", "TEXT"),
        ("completed_at", "TEXT"),
    ],
    "external_operation_identity_aliases": [
        ("domain", "TEXT"),
        ("user_id", "BIGINT"),
        ("provider", "TEXT"),
        ("operation_type", "TEXT"),
        ("external_reference_hash", "TEXT"),
        ("reference_algorithm_version", "TEXT"),
        ("reference_key_version", "TEXT"),
        ("operation_id", "UUID"),
        ("created_at", "TEXT"),
    ],
    "external_operation_audit_events": [
        ("event_id", "UUID"),
        ("operation_id", "UUID"),
        ("domain", "TEXT"),
        ("action_code", "TEXT"),
        ("prior_status", "TEXT"),
        ("resulting_status", "TEXT"),
        ("actor_ref_hash", "TEXT"),
        ("evidence_ref_hash", "TEXT"),
        ("created_at", "TEXT"),
    ],
    "external_operation_notifications": [
        ("notification_id", "UUID"),
        ("operation_id", "UUID"),
        ("notification_kind", "TEXT"),
        ("recipient_ref_hash", "TEXT"),
        ("template_key", "TEXT"),
        ("created_at", "TEXT"),
        ("delivered_at", "TEXT"),
        ("delivery_unknown", "BOOLEAN"),
    ],
}


def _sql() -> str:
    return SQL_PATH.read_text(encoding="utf-8")


def _table_body(sql: str, table_name: str) -> str:
    match = re.search(
        rf"CREATE TABLE {re.escape(table_name)}\s*\((.*?)\n\);",
        sql,
        flags=re.DOTALL | re.IGNORECASE,
    )
    assert match is not None, f"missing CREATE TABLE for {table_name}"
    return match.group(1)


def _declared_columns(body: str) -> list[tuple[str, str]]:
    result = []
    for line in body.splitlines():
        match = re.match(r"^\s{4}([a-z][a-z0-9_]*)\s+(UUID|TEXT|BIGINT|BOOLEAN)\b", line)
        if match:
            result.append((match.group(1), match.group(2)))
    return result


def test_external_operation_artifact_declares_exactly_four_tables() -> None:
    sql = _sql()
    actual = re.findall(
        r"^CREATE TABLE\s+([a-z][a-z0-9_]*)\s*\(",
        sql,
        flags=re.MULTILINE | re.IGNORECASE,
    )
    assert actual == EXPECTED_TABLES
    assert "CREATE TABLE schema_migrations" not in sql
    assert "CREATE TABLE user_authorization_fences" not in sql


def test_external_operation_columns_and_postgres_types_are_exact() -> None:
    sql = _sql()
    for table_name, expected in EXPECTED_COLUMNS.items():
        assert _declared_columns(_table_body(sql, table_name)) == expected


def test_external_operation_constraints_cover_domains_and_state_invariants() -> None:
    sql = _sql()
    expected_constraint_names = [
        "pk_external_operations",
        "ck_external_operations_domain",
        "ck_external_operations_operation_type",
        "ck_external_operations_provider",
        "ck_external_operations_user_id_positive",
        "ck_external_operations_fingerprint_hash",
        "ck_external_operations_fingerprint_schema_version",
        "ck_external_operations_external_reference_hash",
        "ck_external_operations_reference_algorithm_version",
        "ck_external_operations_reference_key_version",
        "ck_external_operations_status",
        "ck_external_operations_attempt_count",
        "ck_external_operations_fencing_version",
        "ck_external_operations_lease_owner",
        "ck_external_operations_domain_user",
        "ck_external_operations_domain_generation",
        "ck_external_operations_reference_identity_all_or_none",
        "ck_external_operations_payment_reference_required",
        "ck_external_operations_lease_state",
        "ck_external_operations_completed_at",
        "pk_external_operation_identity_aliases",
        "ck_external_operation_identity_aliases_domain",
        "ck_external_operation_identity_aliases_user_id_positive",
        "ck_external_operation_identity_aliases_provider",
        "ck_external_operation_identity_aliases_operation_type",
        "ck_external_operation_identity_aliases_reference_hash",
        "ck_external_operation_identity_aliases_algorithm_version",
        "ck_external_operation_identity_aliases_key_version",
        "fk_external_operation_identity_aliases_operation",
        "pk_external_operation_audit_events",
        "ck_external_operation_audit_events_domain",
        "ck_external_operation_audit_events_action_code",
        "ck_external_operation_audit_events_prior_status",
        "ck_external_operation_audit_events_resulting_status",
        "ck_external_operation_audit_events_actor_ref_hash",
        "ck_external_operation_audit_events_evidence_ref_hash",
        "fk_external_operation_audit_events_operation",
        "pk_external_operation_notifications",
        "ck_external_operation_notifications_kind",
        "ck_external_operation_notifications_recipient_hash",
        "ck_external_operation_notifications_template_key",
        "uq_external_operation_notifications_operation_kind",
        "fk_external_operation_notifications_operation",
        "ck_external_operation_notifications_delivery_state",
    ]
    actual = re.findall(r"^\s+CONSTRAINT\s+([a-z][a-z0-9_]*)\s*$", sql, re.MULTILINE)
    assert actual == expected_constraint_names
    assert sql.count("ON DELETE RESTRICT") == 3
    assert sql.count("ON UPDATE RESTRICT") == 3
    assert "delivery_unknown BOOLEAN NOT NULL" in sql
    assert "delivery_unknown IS FALSE" in sql


def test_external_operation_secondary_indexes_match_the_ten_object_inventory() -> None:
    sql = _sql()
    actual = re.findall(
        r"^CREATE INDEX\s+([a-z][a-z0-9_]*)\s*$",
        sql,
        flags=re.MULTILINE | re.IGNORECASE,
    )
    assert actual == EXPECTED_INDEXES
    assert "ON external_operations (workflow_id)\n    WHERE workflow_id IS NOT NULL" in sql
    assert (
        "ON external_operations (generation_id, domain, status)\n"
        "    WHERE generation_id IS NOT NULL"
    ) in sql


def test_audit_events_are_immutable_for_update_delete_and_truncate() -> None:
    sql = _sql()
    assert "CREATE FUNCTION reject_external_operation_audit_event_mutation()" in sql
    function = sql.split(
        "CREATE FUNCTION reject_external_operation_audit_event_mutation()", 1
    )[1].split("$function$;", 1)[0]
    assert "LANGUAGE plpgsql" in function
    assert "SECURITY INVOKER" in function
    assert "SET search_path = pg_catalog" in function
    assert "SECURITY DEFINER" not in function
    assert re.search(
        r"BEFORE UPDATE OR DELETE ON external_operation_audit_events\s+"
        r"FOR EACH ROW\s+EXECUTE FUNCTION reject_external_operation_audit_event_mutation\(\);",
        sql,
        re.DOTALL,
    )
    assert re.search(
        r"BEFORE TRUNCATE ON external_operation_audit_events\s+"
        r"FOR EACH STATEMENT\s+EXECUTE FUNCTION reject_external_operation_audit_event_mutation\(\);",
        sql,
        re.DOTALL,
    )


def test_artifact_contains_no_target_or_data_mutation_commands() -> None:
    sql = _sql()
    forbidden = [
        r"^\s*CREATE\s+SCHEMA\b",
        r"^\s*CREATE\s+ROLE\b",
        r"^\s*CREATE\s+EXTENSION\b",
        r"^\s*GRANT\b",
        r"^\s*REVOKE\b",
        r"^\s*ALTER\s+TABLE\b",
        r"^\s*DROP\b",
        r"^\s*INSERT\s+INTO\b",
        r"^\s*UPDATE\s+[a-z]",
        r"^\s*DELETE\s+FROM\b",
        r"^\s*TRUNCATE\b",
    ]
    for pattern in forbidden:
        assert re.search(pattern, sql, re.MULTILINE | re.IGNORECASE) is None, pattern
    assert len(re.findall(r"^CREATE TABLE\b", sql, re.MULTILINE)) == 4
    assert len(re.findall(r"^CREATE INDEX\b", sql, re.MULTILINE)) == 10
    assert len(re.findall(r"^CREATE TRIGGER\b", sql, re.MULTILINE)) == 2


def test_manifest_preserves_g374_g376_and_pins_exact_g395_bytes() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    sql_bytes = SQL_PATH.read_bytes()
    migrations = {item["migration_key"]: item for item in manifest["migrations"]}

    assert manifest["status"] == "APPROVED_DESIGN_ONLY_NOT_AUTHORIZED_FOR_EXECUTION"
    assert manifest["baseline"]["ledger_bootstrap"]["sha256"] == (
        "ac49351b99cda9a74553dbad79a5a3b3643997a318381367b9dcdc70d3046a57"
    )
    assert migrations["g374_user_authorization_fence"]["sha256"] == (
        "e1bba4f729146cb9c05fa682cc42da7cd5902000f645abac383b25b438fa939f"
    )
    g395 = migrations["g395_external_operation_schema"]
    assert g395["expected_predecessor_version"] == 1
    assert g395["schema_version"] == 2
    assert g395["status"] == "APPROVED_DESIGN_ONLY_NOT_AUTHORIZED_FOR_EXECUTION"
    assert g395["sha256"] == hashlib.sha256(sql_bytes).hexdigest()
    assert g395["path"] == "migrations/postgres_external_operation_schema_v2.sql"

    assert not sql_bytes.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in sql_bytes
    assert sql_bytes.endswith(b"\n")
    assert manifest["approval"]["execution_authorized"] is False
    assert manifest["approval"]["target_inspection_authorized"] is False
    assert manifest["approval"]["migration_execution_authorized"] is False
    assert manifest["approval"]["production_use_authorized"] is False

    g374_bytes = (ROOT / migrations["g374_user_authorization_fence"]["path"]).read_bytes()
    ledger_bytes = (ROOT / manifest["baseline"]["ledger_bootstrap"]["path"]).read_bytes()
    assert hashlib.sha256(g374_bytes).hexdigest() == migrations["g374_user_authorization_fence"]["sha256"]
    assert hashlib.sha256(ledger_bytes).hexdigest() == manifest["baseline"]["ledger_bootstrap"]["sha256"]
