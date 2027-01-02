import json
import sqlite3

import pytest

from tools.generation_profiler import (
    ProfilerSafetyError,
    open_sqlite_readonly,
    profile_sqlite,
    profile_sqlite_aggregates,
    profile_postgres,
    profile_postgres_aggregates,
    compare_schema_profiles,
)


def _fixture_db(path):
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE user_answers (
            user_id INTEGER PRIMARY KEY,
            income_kopecks INTEGER NOT NULL DEFAULT 0,
            secret_note TEXT
        );
        CREATE TABLE action_tasks (
            task_id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL
        );
        CREATE INDEX idx_action_tasks_user ON action_tasks(user_id);
        CREATE TABLE surprise_table (id INTEGER PRIMARY KEY, private_value TEXT);
        CREATE VIEW task_view AS SELECT task_id FROM action_tasks;
        CREATE TRIGGER task_insert_audit AFTER INSERT ON action_tasks
        BEGIN SELECT 1; END;
        INSERT INTO user_answers(user_id, income_kopecks, secret_note)
        VALUES (123456789, 9000000, 'must never appear in report');
        """
    )
    conn.commit()
    conn.close()


def test_sqlite_profiler_requires_query_only_connection(tmp_path):
    db_path = tmp_path / "source.sqlite"
    _fixture_db(db_path)
    conn = sqlite3.connect(db_path)
    try:
        with pytest.raises(ProfilerSafetyError):
            profile_sqlite(conn, source_label="synthetic", manifest={})
    finally:
        conn.close()


def test_open_sqlite_readonly_and_profile_reports_schema_not_rows(tmp_path):
    db_path = tmp_path / "source.sqlite"
    _fixture_db(db_path)
    manifest = {
        "user_answers": {
            "classification": "PRODUCT",
            "expected_columns": ["user_id", "income_kopecks", "secret_note"],
        },
        "action_tasks": {
            "classification": "PRODUCT",
            "expected_columns": ["task_id", "user_id", "title"],
        },
    }
    conn = open_sqlite_readonly(db_path, allowed_root=tmp_path)
    try:
        report = profile_sqlite(conn, source_label="synthetic-fixture", manifest=manifest)
        serialized = json.dumps(report, ensure_ascii=False)
        assert report["status"] == "INCOMPLETE"
        assert report["unknown_tables"] == ["surprise_table"]
        assert report["views"] == [{"name": "task_view"}]
        assert report["triggers"] == [{"name": "task_insert_audit", "table": "action_tasks"}]
        assert report["tables"]["user_answers"]["classification"] == "PRODUCT"
        task_index = report["tables"]["action_tasks"]["indexes"][0]
        assert task_index["name"] == "idx_action_tasks_user"
        assert task_index["columns"][0]["name"] == "user_id"
        assert "must never appear" not in serialized
        assert "123456789" not in serialized
        assert "9000000" not in serialized
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM user_answers")
    finally:
        conn.close()


def test_sqlite_profiler_marks_missing_manifest_table_and_column_drift(tmp_path):
    db_path = tmp_path / "source.sqlite"
    _fixture_db(db_path)
    manifest = {
        "user_answers": {
            "classification": "PRODUCT",
            "expected_columns": ["user_id", "income_kopecks"],
        },
        "missing_expected": {
            "classification": "PRODUCT",
            "expected_columns": ["id"],
        },
        "action_tasks": {
            "classification": "PRODUCT",
            "expected_columns": ["task_id", "user_id", "title", "generation_id"],
        },
    }
    conn = open_sqlite_readonly(db_path, allowed_root=tmp_path)
    try:
        report = profile_sqlite(conn, source_label="synthetic", manifest=manifest)
        assert report["status"] == "INCOMPLETE"
        assert report["missing_manifest_tables"] == ["missing_expected"]
        assert report["column_mismatches"] == ["action_tasks", "user_answers"]
    finally:
        conn.close()


def test_sqlite_profiler_rejects_path_outside_explicit_root(tmp_path):
    allowed = tmp_path / "allowed"
    denied = tmp_path / "denied"
    allowed.mkdir()
    denied.mkdir()
    db_path = denied / "source.sqlite"
    _fixture_db(db_path)
    with pytest.raises(ProfilerSafetyError):
        open_sqlite_readonly(db_path, allowed_root=allowed)


def test_identical_sqlite_schema_has_stable_digest(tmp_path):
    db_a = tmp_path / "a.sqlite"
    db_b = tmp_path / "b.sqlite"
    _fixture_db(db_a)
    _fixture_db(db_b)
    manifest = {
        "user_answers": {"classification": "PRODUCT"},
        "action_tasks": {"classification": "PRODUCT"},
        "surprise_table": {"classification": "UNKNOWN"},
    }
    conn_a = open_sqlite_readonly(db_a, allowed_root=tmp_path)
    conn_b = open_sqlite_readonly(db_b, allowed_root=tmp_path)
    try:
        report_a = profile_sqlite(conn_a, source_label="same", manifest=manifest)
        report_b = profile_sqlite(conn_b, source_label="same", manifest=manifest)
        assert report_a["digest"] == report_b["digest"]
    finally:
        conn_a.close()
        conn_b.close()



def test_sqlite_aggregate_profiler_reports_counts_without_row_values(tmp_path):
    db_path = tmp_path / "aggregate.sqlite"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE customer_records (
            id INTEGER PRIMARY KEY,
            user_id INTEGER,
            created_at TEXT,
            private_payload TEXT
        );
        INSERT INTO customer_records VALUES
            (1, 700001, '2026-01-01T10:00:00Z', 'secret alpha'),
            (2, 700001, '2026-01-02T10:00:00Z', 'secret beta'),
            (3, NULL, '2026-01-03T10:00:00Z', 'secret gamma');
        """
    )
    conn.commit()
    conn.close()
    manifest = {
        "customer_records": {
            "classification": "PRODUCT",
            "aggregates": {
                "owner_column": "user_id",
                "timestamp_columns": ["created_at"],
                "candidate_key_columns": ["id"],
            },
        }
    }
    conn = open_sqlite_readonly(db_path, allowed_root=tmp_path)
    try:
        report = profile_sqlite_aggregates(conn, manifest=manifest)
        serialized = json.dumps(report, ensure_ascii=False)
        metrics = report["tables"]["customer_records"]
        assert metrics["row_count"] == 3
        assert metrics["owner_null_rows"] == 1
        assert metrics["distinct_owners"] == 1
        assert metrics["duplicate_candidate_key_groups"] == 0
        assert metrics["timestamp_ranges"]["created_at"]["min"] == "2026-01-01T10:00:00Z"
        assert report["report_version"] == "1"
        assert report["backend"] == "sqlite"
        assert report["mode"] == "aggregate-only"
        assert report["digest"] == profile_sqlite_aggregates(conn, manifest=manifest)["digest"]
        assert metrics["classification"] == "PRODUCT"
        assert "700001" not in serialized
        assert "secret alpha" not in serialized
        assert "private_payload" not in serialized
    finally:
        conn.close()


def test_sqlite_aggregate_profiler_detects_duplicate_candidate_keys(tmp_path):
    db_path = tmp_path / "duplicates.sqlite"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE duplicate_rows (owner_id INTEGER, external_key TEXT, payload TEXT);
        INSERT INTO duplicate_rows VALUES
            (11, 'same', 'private one'),
            (11, 'same', 'private two'),
            (12, 'other', 'private three');
        """
    )
    conn.commit()
    conn.close()
    manifest = {
        "duplicate_rows": {
            "aggregates": {
                "owner_column": "owner_id",
                "candidate_key_columns": ["owner_id", "external_key"],
            }
        }
    }
    conn = open_sqlite_readonly(db_path, allowed_root=tmp_path)
    try:
        report = profile_sqlite_aggregates(conn, manifest=manifest)
        assert report["tables"]["duplicate_rows"]["duplicate_candidate_key_groups"] == 1
        assert "private one" not in json.dumps(report)
    finally:
        conn.close()


def test_sqlite_aggregate_profiler_fails_closed_on_unknown_manifest_column(tmp_path):
    db_path = tmp_path / "schema_mismatch.sqlite"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()
    manifest = {
        "sample": {"aggregates": {"owner_column": "telegram_user_id"}}
    }
    conn = open_sqlite_readonly(db_path, allowed_root=tmp_path)
    try:
        report = profile_sqlite_aggregates(conn, manifest=manifest)
        assert report["tables"]["sample"]["status"] == "SCHEMA_MISMATCH"
        assert "row_count" not in report["tables"]["sample"]
    finally:
        conn.close()



class _FakePostgresConnection:
    def __init__(self, *, read_only=True):
        self.read_only = read_only
        self.statements = []

    def execute(self, query, params=None):
        self.statements.append((query, params))
        if query == "SHOW transaction_read_only":
            return _FakeResult([("on" if self.read_only else "off",)])
        if "SELECT a.attname FROM pg_attribute" in query:
            return _FakeResult([("id",), ("user_id",), ("created_at",), ("payload",)])
        if "duplicate_groups" in query:
            return _FakeResult([(1,)])
        if "SELECT COUNT(*) FROM \"public\".\"sample_records\"" in query:
            if "WHERE" not in query:
                return _FakeResult([(4,)])
            if "IS NULL" in query:
                return _FakeResult([(1,)])
            if "GROUP BY" in query:
                return _FakeResult([(1,)])
        if "COUNT(DISTINCT" in query:
            return _FakeResult([(2,)])
        if "MIN(" in query and "MAX(" in query:
            return _FakeResult([("2026-01-01", "2026-01-04")])
        raise AssertionError(f"Unexpected SQL in fake PostgreSQL contract: {query}")


class _FakeResult:
    def __init__(self, rows):
        self.rows = rows

    def fetchone(self):
        return self.rows[0]

    def fetchall(self):
        return self.rows


def test_postgres_aggregate_profiler_uses_read_only_aggregate_queries():
    conn = _FakePostgresConnection()
    manifest = {
        "sample_records": {
            "aggregates": {
                "owner_column": "user_id",
                "timestamp_columns": ["created_at"],
                "candidate_key_columns": ["user_id", "id"],
            }
        }
    }
    report = profile_postgres_aggregates(conn, manifest=manifest)
    metrics = report["tables"]["sample_records"]
    assert metrics["row_count"] == 4
    assert metrics["owner_null_rows"] == 1
    assert metrics["distinct_owners"] == 2
    assert metrics["duplicate_candidate_key_groups"] == 1
    assert metrics["timestamp_ranges"]["created_at"] == {
        "min": "2026-01-01",
        "max": "2026-01-04",
    }
    assert report["report_version"] == "1"
    assert report["backend"] == "postgres"
    assert report["mode"] == "aggregate-only"
    assert isinstance(report["digest"], str) and len(report["digest"]) == 64
    sql_text = " ".join(query for query, _ in conn.statements)
    assert "SELECT *" not in sql_text
    assert "payload" not in sql_text
    assert all(not query.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE", "ALTER", "CREATE", "DROP")) for query, _ in conn.statements)


def test_postgres_aggregate_profiler_rejects_non_read_only_transaction():
    conn = _FakePostgresConnection(read_only=False)
    with pytest.raises(ProfilerSafetyError):
        profile_postgres_aggregates(conn, manifest={"sample_records": {"aggregates": {}}})



def test_sqlite_aggregate_profiler_rejects_null_byte_identifier(tmp_path):
    db_path = tmp_path / "identifier.sqlite"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()
    conn = open_sqlite_readonly(db_path, allowed_root=tmp_path)
    try:
        with pytest.raises(ProfilerSafetyError):
            profile_sqlite_aggregates(
                conn,
                manifest={"bad\x00table": {"aggregates": {"candidate_key_columns": ["id"]}}},
            )
    finally:
        conn.close()


def test_aggregate_spec_rejects_duplicate_columns_and_empty_owner(tmp_path):
    db_path = tmp_path / "aggregate_validation.sqlite"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY, user_id INTEGER)")
    conn.commit()
    conn.close()
    conn = open_sqlite_readonly(db_path, allowed_root=tmp_path)
    try:
        with pytest.raises(ProfilerSafetyError):
            profile_sqlite_aggregates(
                conn,
                manifest={"sample": {"aggregates": {"candidate_key_columns": ["id", "id"]}}},
            )
        with pytest.raises(ProfilerSafetyError):
            profile_sqlite_aggregates(
                conn,
                manifest={"sample": {"aggregates": {"owner_column": ""}}},
            )
    finally:
        conn.close()



class _FakePostgresSchemaConnection:
    def __init__(self, *, read_only=True):
        self.read_only = read_only
        self.statements = []

    def execute(self, query, params=None):
        self.statements.append((query, params))
        if query == "SHOW transaction_read_only":
            return _FakeResult([("on" if self.read_only else "off",)])
        if "SELECT c.relname, c.relkind FROM pg_class" in query:
            return _FakeResult([("user_answers", "r"), ("task_view", "v")])
        if "SELECT a.attname, format_type" in query:
            return _FakeResult([
                ("user_id", "bigint", True, False),
                ("income_kopecks", "bigint", True, True),
            ])
        if "SELECT conname, contype" in query:
            return _FakeResult([
                ("user_answers_pkey", "p", "PRIMARY KEY (user_id)"),
                ("user_answers_user_fk", "f", "FOREIGN KEY (user_id) REFERENCES users(id)"),
            ])
        if "SELECT index_class.relname" in query:
            return _FakeResult([
                ("user_answers_pkey", True, True, False, "CREATE UNIQUE INDEX user_answers_pkey ON public.user_answers USING btree (user_id)", None),
                ("idx_user_answers_income", False, False, False, "CREATE INDEX idx_user_answers_income ON public.user_answers USING btree (income_kopecks)", None),
            ])
        if "SELECT tgname FROM pg_trigger" in query:
            return _FakeResult([("user_answers_audit",)])
        raise AssertionError(f"Unexpected SQL in fake PostgreSQL schema contract: {query}")


def test_postgres_schema_profiler_reports_catalog_metadata_without_row_values():
    conn = _FakePostgresSchemaConnection()
    manifest = {
        "user_answers": {
            "classification": "PRODUCT",
            "expected_columns": ["user_id", "income_kopecks"],
        }
    }
    report = profile_postgres(
        conn,
        source_label="synthetic-postgres",
        manifest=manifest,
        schema="public",
    )
    table = report["tables"]["user_answers"]
    serialized = json.dumps(report, ensure_ascii=False)
    assert report["status"] == "COMPLETE"
    assert report["backend"] == "postgres"
    assert report["views"] == [{"name": "task_view", "kind": "view"}]
    assert table["classification"] == "PRODUCT"
    assert table["columns"][0]["declared_type"] == "bigint"
    assert table["constraints"][0]["type"] == "p"
    assert table["constraints"][1]["type"] == "f"
    assert table["indexes"][0]["primary"] is True
    assert "user_id" in table["indexes"][0]["definition"]
    assert table["triggers"] == ["user_answers_audit"]
    assert "private payload" not in serialized
    assert "123456789" not in serialized
    sql_text = " ".join(query for query, _ in conn.statements)
    assert "SELECT *" not in sql_text
    assert all(not query.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE", "ALTER", "CREATE", "DROP")) for query, _ in conn.statements)


def test_postgres_schema_profiler_rejects_non_read_only_transaction():
    conn = _FakePostgresSchemaConnection(read_only=False)
    with pytest.raises(ProfilerSafetyError):
        profile_postgres(conn, source_label="synthetic", manifest={})



def _logical_schema_pair(*, postgres_email_type="text", postgres_email_not_null=True, include_pg_email_unique=True):
    sqlite_table = {
        "columns": [
            {"name": "id", "declared_type": "INTEGER", "not_null": False, "primary_key_order": 1, "default_present": False},
            {"name": "tenant_id", "declared_type": "INT", "not_null": True, "primary_key_order": 0, "default_present": False},
            {"name": "email", "declared_type": "TEXT", "not_null": True, "primary_key_order": 0, "default_present": False},
            {"name": "parent_a", "declared_type": "INTEGER", "not_null": True, "primary_key_order": 0, "default_present": False},
            {"name": "parent_b", "declared_type": "INTEGER", "not_null": True, "primary_key_order": 0, "default_present": False},
        ],
        "primary_key": ["id"],
        "indexes": [
            {"unique": True, "partial": False, "columns": [{"name": "id"}]},
            {"unique": True, "partial": False, "columns": [{"name": "tenant_id"}, {"name": "email"}]},
        ],
        "foreign_keys": [
            {"id": 0, "sequence": 0, "from": "parent_a", "to_table": "parents", "to": "a_id"},
            {"id": 0, "sequence": 1, "from": "parent_b", "to_table": "parents", "to": "b_id"},
        ],
    }
    pg_indexes = [
        {"unique": True, "partial": False, "primary": True, "definition": "CREATE UNIQUE INDEX users_pkey ON public.users USING btree (id)"},
    ]
    if include_pg_email_unique:
        pg_indexes.append({
            "unique": True, "partial": False, "primary": False,
            "definition": "CREATE UNIQUE INDEX users_tenant_email_key ON public.users USING btree (tenant_id, email)",
        })
    postgres_table = {
        "columns": [
            {"name": "id", "declared_type": "bigint", "not_null": True, "default_present": False},
            {"name": "tenant_id", "declared_type": "bigint", "not_null": True, "default_present": False},
            {"name": "email", "declared_type": postgres_email_type, "not_null": postgres_email_not_null, "default_present": False},
            {"name": "parent_a", "declared_type": "bigint", "not_null": True, "default_present": False},
            {"name": "parent_b", "declared_type": "bigint", "not_null": True, "default_present": False},
        ],
        "primary_key": ["id"],
        "constraints": [
            {"type": "p", "definition": "PRIMARY KEY (id)"},
            {"type": "f", "definition": "FOREIGN KEY (parent_a, parent_b) REFERENCES public.parents(a_id, b_id)"},
        ],
        "indexes": pg_indexes,
    }
    return (
        {"backend": "sqlite", "mode": "schema-only", "status": "COMPLETE", "tables": {"users": sqlite_table}},
        {"backend": "postgres", "mode": "schema-only", "status": "COMPLETE", "tables": {"users": postgres_table}},
    )


def test_schema_comparator_accepts_equivalent_integer_bigint_and_composite_keys():
    sqlite_report, postgres_report = _logical_schema_pair()
    result = compare_schema_profiles(sqlite_report, postgres_report)
    assert result["status"] == "MATCH"
    assert result["findings"] == []
    assert len(result["digest"]) == 64


def test_schema_comparator_reports_type_nullability_and_unique_key_mismatches():
    sqlite_report, postgres_report = _logical_schema_pair(
        postgres_email_type="jsonb",
        postgres_email_not_null=False,
        include_pg_email_unique=False,
    )
    result = compare_schema_profiles(sqlite_report, postgres_report)
    codes = {item["code"] for item in result["findings"]}
    assert result["status"] == "MISMATCH"
    assert "COLUMN_TYPE_MISMATCH" in codes
    assert "NULLABILITY_MISMATCH" in codes
    assert "UNIQUE_KEY_MISMATCH" in codes


def test_schema_comparator_marks_incomplete_profiles_for_review():
    sqlite_report, postgres_report = _logical_schema_pair()
    sqlite_report["status"] = "INCOMPLETE"
    result = compare_schema_profiles(sqlite_report, postgres_report)
    assert result["status"] == "REVIEW"
    assert result["findings"][0]["code"] == "PROFILE_INCOMPLETE"



def test_schema_comparator_normalizes_type_modifiers_and_explicit_boolean_override():
    sqlite_report, postgres_report = _logical_schema_pair()
    sqlite_table = sqlite_report["tables"]["users"]
    postgres_table = postgres_report["tables"]["users"]
    sqlite_table["columns"][2]["declared_type"] = "VARCHAR(255)"
    postgres_table["columns"][2]["declared_type"] = "character varying(255)"
    sqlite_table["columns"].append({
        "name": "is_active", "declared_type": "INTEGER", "not_null": True,
        "primary_key_order": 0, "default_present": True,
    })
    postgres_table["columns"].append({
        "name": "is_active", "declared_type": "boolean", "not_null": True,
        "default_present": True,
    })
    result = compare_schema_profiles(
        sqlite_report,
        postgres_report,
        logical_type_overrides={"users": {"is_active": "BOOLEAN"}},
    )
    assert result["status"] == "MATCH"


def test_schema_comparator_rejects_empty_logical_type_override():
    sqlite_report, postgres_report = _logical_schema_pair()
    with pytest.raises(ProfilerSafetyError):
        compare_schema_profiles(
            sqlite_report,
            postgres_report,
            logical_type_overrides={"users": {"email": ""}},
        )



def test_schema_comparator_warns_on_partial_or_expression_indexes():
    sqlite_report, postgres_report = _logical_schema_pair()
    sqlite_report["tables"]["users"]["indexes"].append({
        "unique": True, "partial": True, "columns": [{"name": "email"}],
    })
    result = compare_schema_profiles(sqlite_report, postgres_report)
    assert result["status"] == "REVIEW"
    assert any(item["code"] == "INDEX_REVIEW_REQUIRED" for item in result["findings"])



def test_schema_comparator_detects_foreign_key_action_mismatch():
    sqlite_report, postgres_report = _logical_schema_pair()
    postgres_report["tables"]["users"]["constraints"][1]["definition"] += " ON DELETE CASCADE"
    result = compare_schema_profiles(sqlite_report, postgres_report)
    assert result["status"] == "MISMATCH"
    assert any(item["code"] == "FOREIGN_KEY_MISMATCH" for item in result["findings"])
