import json
import sqlite3

import pytest

from tools.generation_profiler import (
    ProfilerSafetyError,
    open_sqlite_readonly,
    profile_sqlite,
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
        assert report["tables"]["action_tasks"]["indexes"][0]["name"] == "idx_action_tasks_user"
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
