"""Static contract tests for the additive PostgreSQL Authorization Fence DDL.

These tests inspect the checked-in artifact only. They do not connect to or
execute SQL against PostgreSQL.
"""
from pathlib import Path
import re


SCHEMA_PATH = (
    Path(__file__).resolve().parents[1]
    / "migrations"
    / "postgres_user_authorization_fence_v1.sql"
)


def _schema_sql() -> str:
    return SCHEMA_PATH.read_text(encoding="utf-8")


def _table_body(sql: str) -> str:
    match = re.search(
        r"CREATE\\s+TABLE\\s+user_authorization_fences\\s*\\((.*?)\\n\\);",
        sql,
        flags=re.IGNORECASE | re.DOTALL,
    )
    assert match is not None, "Authorization Fence table DDL is missing"
    return match.group(1)


def test_postgres_fence_uses_approved_native_column_types():
    body = _table_body(_schema_sql())

    assert re.search(r"\\buser_id\\s+BIGINT\\s+NOT\\s+NULL", body, re.I)
    assert re.search(
        r"\\bauthorization_version\\s+BIGINT\\s+NOT\\s+NULL", body, re.I
    )
    assert re.search(
        r"\\bdispatch_blocked\\s+BOOLEAN\\s+NOT\\s+NULL", body, re.I
    )
    assert re.search(r"\\breason\\s+TEXT(?:\\s|,)", body, re.I)
    assert re.search(r"\\bupdated_at\\s+TEXT\\s+NOT\\s+NULL", body, re.I)


def test_postgres_fence_has_exact_per_user_primary_key_and_positive_user_id():
    body = _table_body(_schema_sql())

    assert re.search(
        r"CONSTRAINT\\s+pk_user_authorization_fences\\s+PRIMARY\\s+KEY\\s*"
        r"\\(\\s*user_id\\s*\\)",
        body,
        re.I,
    )
    assert re.search(
        r"CONSTRAINT\\s+ck_user_authorization_fences_user_id_positive"
        r"\\s+CHECK\\s*\\(\\s*user_id\\s*>\\s*0\\s*\\)",
        body,
        re.I,
    )


def test_postgres_fence_preserves_signed_bigint_nonnegative_version_domain():
    body = _table_body(_schema_sql())

    assert re.search(
        r"CONSTRAINT\\s+ck_user_authorization_fences_version_nonnegative"
        r"\\s+CHECK\\s*\\(\\s*authorization_version\\s*>=\\s*0\\s*\\)",
        body,
        re.I,
    )
    # PostgreSQL BIGINT supplies the signed 64-bit upper bound intrinsically.
    assert "9223372036854775807" not in body


def test_postgres_fence_reason_enum_matches_the_domain_contract():
    body = _table_body(_schema_sql())

    reason_constraint = re.search(
        r"CONSTRAINT\\s+ck_user_authorization_fences_reason\\s+CHECK\\s*"
        r"\\((.*?)\\n\\s*\\),",
        body,
        re.I | re.S,
    )
    assert reason_constraint is not None
    for reason in (
        "privacy_revoke",
        "ai_revoke",
        "account_close",
        "authorized_restore",
    ):
        assert f"'{reason}'" in reason_constraint.group(1)


def test_postgres_fence_enforces_version_zero_blocked_without_reason():
    body = _table_body(_schema_sql())

    assert re.search(
        r"authorization_version\\s*<>\\s*0\\s+OR\\s*"
        r"\\(dispatch_blocked\\s+IS\\s+TRUE\\s+AND\\s+reason\\s+IS\\s+NULL\\)",
        body,
        re.I | re.S,
    )


def test_postgres_fence_requires_reason_after_transition_and_matches_block_state():
    body = _table_body(_schema_sql())

    assert re.search(
        r"authorization_version\\s*=\\s*0\\s+OR\\s+reason\\s+IS\\s+NOT\\s+NULL",
        body,
        re.I | re.S,
    )
    assert re.search(
        r"authorized_restore\\s+AND\\s+dispatch_blocked\\s+IS\\s+FALSE",
        body,
        re.I | re.S,
    )
    assert re.search(
        r"account_close\\)\\s+AND\\s+dispatch_blocked\\s+IS\\s+TRUE",
        body,
        re.I | re.S,
    )


def test_fence_artifact_does_not_claim_bootstrap_or_migration_ledger_ownership():
    sql = _schema_sql()
    body = _table_body(sql)

    assert len(re.findall(r"CREATE\\s+TABLE", sql, re.I)) == 1
    assert "CREATE TABLE schema_migrations" not in sql
    assert not re.search(r"\\b(INSERT|UPDATE|DELETE|TRUNCATE)\\s+", sql, re.I)
    assert not re.search(r"\\bFOREIGN\\s+KEY\\b|\\bON\\s+DELETE\\b", body, re.I)


def test_primary_key_is_the_only_index_for_the_exact_user_lookup_contract():
    sql = _schema_sql()

    assert not re.search(r"\\bCREATE\\s+(?:UNIQUE\\s+)?INDEX\\b", sql, re.I)
    assert re.search(
        r"PRIMARY\\s+KEY\\s*\\(\\s*user_id\\s*\\)", _table_body(sql), re.I
    )
