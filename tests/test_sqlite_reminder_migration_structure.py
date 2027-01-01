"""Structural regression tests for the SQLite reminder schema migration."""

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "migrations"
BASELINE = (MIGRATIONS / "sqlite_external_operation_schema_v1.sql").read_text(encoding="utf-8")
V3 = (MIGRATIONS / "sqlite_reminder_occurrence_external_operation_v3.sql").read_text(encoding="utf-8")
RUNNER = (ROOT / "sqlite_migrations.py").read_text(encoding="utf-8")


def _table_definition(sql: str, table_name: str) -> str:
    match = re.search(
        rf"CREATE TABLE\s+{re.escape(table_name)}\s*\(",
        sql,
        flags=re.IGNORECASE,
    )
    assert match is not None, f"missing CREATE TABLE for {table_name}"
    start = match.end()
    depth = 1
    quote = None
    index = start
    while index < len(sql):
        char = sql[index]
        if quote is not None:
            if char == quote:
                if index + 1 < len(sql) and sql[index + 1] == quote:
                    index += 1
                else:
                    quote = None
        elif char in {"'", '"', "`"}:
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return sql[start:index]
        index += 1
    raise AssertionError(f"unterminated CREATE TABLE for {table_name}")


def _top_level_items(body: str) -> list[str]:
    items = []
    start = 0
    depth = 0
    quote = None
    index = 0
    while index < len(body):
        char = body[index]
        if quote is not None:
            if char == quote:
                if index + 1 < len(body) and body[index + 1] == quote:
                    index += 1
                else:
                    quote = None
        elif char in {"'", '"', "`"}:
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            items.append(body[start:index].strip())
            start = index + 1
        index += 1
    items.append(body[start:].strip())
    return items


def _normalized(value: str) -> str:
    return " ".join(value.split()).casefold()


def test_v3_rebuild_preserves_every_original_external_operation_column_and_check():
    original = _top_level_items(_table_definition(BASELINE, "external_operations"))
    rebuilt = _top_level_items(_table_definition(V3, "external_operations_v3"))
    original_column_defs = {
        item.split()[0]: _normalized(item)
        for item in original if not item.upper().startswith("CHECK")
    }
    rebuilt_column_defs = {
        item.split()[0]: _normalized(item)
        for item in rebuilt if not item.upper().startswith("CHECK")
    }
    assert rebuilt_column_defs == original_column_defs

    original_checks = {
        _normalized(item) for item in original if item.upper().startswith("CHECK")
    }
    rebuilt_checks = {
        _normalized(item) for item in rebuilt if item.upper().startswith("CHECK")
    }
    original_scope_check = next(
        item for item in original_checks
        if "(domain = 'product' and generation_id is not null)" in item
    )
    rebuilt_scope_check = next(
        item for item in rebuilt_checks
        if "(domain = 'product' and generation_id is not null)" in item
    )
    # V3 adds exactly one narrowly scoped operational reminder exception.
    without_reminder_exception = re.sub(
        r"\s+or\s+\(\s*operation_type = 'telegram_reminder_send'\s+"
        r"and user_id is not null\s+and generation_id is null\s*\)",
        "",
        rebuilt_scope_check,
    )
    assert without_reminder_exception == original_scope_check
    assert (original_checks - {original_scope_check}) <= rebuilt_checks


def test_v3_rebuild_copies_all_columns_and_recreates_parent_indexes():
    columns = [
        "operation_id", "domain", "operation_type", "provider", "user_id",
        "generation_id", "external_reference_hash", "reference_algorithm_version",
        "reference_key_version", "fingerprint_hash", "fingerprint_schema_version",
        "workflow_id", "status", "attempt_count", "fencing_version", "lease_owner",
        "lease_token", "lease_expires_at", "created_at", "envelope_created_at",
        "updated_at", "completed_at",
    ]
    normalized = _normalized(V3)
    copy_statement = re.search(
        r"insert into external_operations_v3\s*\((.*?)\)\s*select\s+(.*?)\s+from external_operations",
        normalized,
    )
    assert copy_statement is not None
    assert [part.strip() for part in copy_statement.group(1).split(",")] == columns
    assert [part.strip() for part in copy_statement.group(2).split(",")] == columns

    expected_indexes = {
        "idx_external_operations_status_lease_expires_at_updated_at_operation_id",
        "idx_external_operations_status_updated_at_operation_id",
        "idx_external_operations_domain_status_updated_at_operation_id",
        "idx_external_operations_user_id_domain_created_at",
        "idx_external_operations_workflow_id_where_workflow_id_not_null",
        "idx_external_operations_generation_id_domain_status_where_generation_id_not_null",
    }
    actual_indexes = set(re.findall(r"create index\s+(\w+)", normalized))
    assert expected_indexes <= actual_indexes
    assert "drop table external_operations;" in normalized
    assert "alter table external_operations_v3 rename to external_operations;" in normalized
    for child in (
        "external_operation_identity_aliases",
        "external_operation_audit_events",
        "external_operation_notifications",
    ):
        assert f"drop table {child}" not in normalized


def test_reminder_occurrence_table_contains_only_identity_and_schedule_projection():
    body = _table_definition(V3, "reminder_deliveries")
    items = _top_level_items(body)
    columns = {item.split()[0] for item in items if not item.upper().startswith(("CHECK", "FOREIGN"))}
    assert columns == {
        "occurrence_id", "delivery_key", "source_kind", "source_id", "user_id",
        "scheduled_at", "schedule_revision", "task_revision",
        "external_operation_id", "occurrence_state", "created_at", "updated_at",
    }
    assert "ON DELETE RESTRICT" in body
    assert "ON UPDATE RESTRICT" in body
    assert "external_operation_id TEXT UNIQUE" in body
    assert "task_revision IS NOT NULL" in body


def test_occurrence_trigger_allows_only_the_initial_operation_link():
    trigger = V3.split("CREATE TRIGGER trg_reminder_deliveries_identity_immutable_before_update", 1)[1]
    trigger = trigger.split("END;", 1)[0]
    for field in (
        "occurrence_id", "delivery_key", "source_kind", "source_id", "user_id",
        "scheduled_at", "schedule_revision", "task_revision",
    ):
        assert f"NEW.{field} IS NOT OLD.{field}" in trigger
    assert "OLD.external_operation_id IS NOT NULL" in trigger
    assert "NEW.external_operation_id IS NOT OLD.external_operation_id" in trigger
    assert "occurrence_state" not in trigger


def test_explicit_migration_runner_checks_foreign_keys_inside_transaction():
    apply_start = RUNNER.index("def apply_sqlite_migrations")
    apply_end = RUNNER.find("\ndef ", apply_start + 10)
    if apply_end < 0:
        apply_end = len(RUNNER)
    apply = RUNNER[apply_start:apply_end]
    assert apply.index("PRAGMA foreign_keys=OFF") < apply.index("BEGIN IMMEDIATE")
    assert apply.index("PRAGMA foreign_key_check") < apply.index("connection.commit()")
    assert apply.index("connection.commit()") < apply.index("PRAGMA foreign_keys=ON")


def test_ordinary_readiness_is_read_only_and_never_applies_migrations():
    start = RUNNER.index("def check_sqlite_schema_readiness")
    end = RUNNER.index("\ndef ", start + 10)
    readiness = RUNNER[start:end]
    assert "mode=ro" in readiness
    assert "PRAGMA query_only=ON" in readiness
    assert "apply_sqlite_migrations(" not in readiness
    assert not re.search(r"(?<![\w-])(?:INSERT|UPDATE|DELETE|ALTER|DROP|CREATE)\s+", readiness, re.I)
