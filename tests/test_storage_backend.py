import sqlite3

import pytest

import storage
from models import UserAnswers


def test_database_url_alone_does_not_switch_away_from_sqlite(monkeypatch):
    monkeypatch.delenv("STORAGE_BACKEND", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://example.invalid/db")

    assert storage._backend() == "sqlite"


def test_postgres_backend_requires_explicit_opt_in(monkeypatch):
    monkeypatch.setenv("STORAGE_BACKEND", "postgres")
    monkeypatch.setenv("DATABASE_URL", "postgresql://example.invalid/db")

    assert storage._backend() == "postgres"


def test_unknown_backend_is_rejected(monkeypatch):
    monkeypatch.setenv("STORAGE_BACKEND", "mysql")

    with pytest.raises(RuntimeError, match="STORAGE_BACKEND"):
        storage._backend()


def test_postgres_query_uses_psycopg_placeholders(monkeypatch):
    class FakeConnection:
        def __init__(self):
            self.query = None
            self.params = None

        def execute(self, query, params):
            self.query = query
            self.params = params
            return "executed"

    monkeypatch.setenv("STORAGE_BACKEND", "postgres")
    conn = FakeConnection()

    result = storage._execute(
        conn,
        "SELECT * FROM user_answers WHERE user_id = ? AND current_step = ?",
        (42, "income"),
    )

    assert result == "executed"
    assert conn.query == (
        "SELECT * FROM user_answers WHERE user_id = %s AND current_step = %s"
    )
    assert conn.params == (42, "income")


def test_sqlite_query_keeps_sqlite_placeholders(monkeypatch):
    class FakeConnection:
        def __init__(self):
            self.query = None

        def execute(self, query, params):
            self.query = query
            return "executed"

    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    conn = FakeConnection()

    storage._execute(conn, "SELECT * FROM user_answers WHERE user_id = ?", (42,))

    assert conn.query == "SELECT * FROM user_answers WHERE user_id = ?"


def test_postgres_connection_failure_is_normalized(monkeypatch):
    import psycopg

    monkeypatch.setenv("STORAGE_BACKEND", "postgres")
    monkeypatch.setenv("DATABASE_URL", "postgresql://unavailable.invalid/db")

    def fail_connect(*args, **kwargs):
        raise psycopg.OperationalError("simulated database outage")

    monkeypatch.setattr(psycopg, "connect", fail_connect)

    with pytest.raises(storage.StorageError, match="PostgreSQL operation failed"):
        storage.get_user(987654321)


def test_delete_user_removes_profile_and_progress_from_sqlite(monkeypatch, tmp_path):
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "test.sqlite3"))
    storage.init_db()

    from models import UserAnswers

    answers = UserAnswers(user_id=4242, income=50000, current_step="complete")
    storage.save_user(answers)
    storage.save_progress(
        UserAnswers(user_id=4242, income=60000, essential_expenses=20000),
        "debt",
    )

    storage.delete_user(4242)

    assert storage.get_progress(4242) is None
    assert storage.get_user(4242) == UserAnswers(user_id=4242)


def test_invalid_progress_error_does_not_expose_telegram_user_id(monkeypatch, tmp_path):
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    monkeypatch.setattr(storage, "DB_PATH", str(tmp_path / "privacy.sqlite3"))
    storage.init_db()

    with sqlite3.connect(storage.DB_PATH) as conn:
        conn.execute(
            "INSERT INTO diagnostic_progress (user_id, answers_json, current_step) "
            "VALUES (?, ?, ?)",
            (987654321, "not-json", "income"),
        )

    with pytest.raises(storage.ProgressDataError) as error:
        storage.get_progress(987654321)

    assert "987654321" not in str(error.value)


def test_sqlite_database_path_can_target_a_persistent_mount(monkeypatch, tmp_path):
    import os

    database_file = tmp_path / "persistent" / "users_data.db"
    database_file.parent.mkdir()
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    monkeypatch.setenv("SQLITE_DB_PATH", str(database_file))

    storage.init_db()
    storage.save_user(UserAnswers(user_id=5150, income=12345))

    assert database_file.is_file()
    assert storage.get_user(5150).income_kopecks == 1_234_500


def test_sqlite_database_path_defaults_to_existing_relative_path(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STORAGE_BACKEND", "sqlite")
    monkeypatch.delenv("SQLITE_DB_PATH", raising=False)
    monkeypatch.setattr(storage, "DB_PATH", "users_data.db")

    storage.init_db()

    assert (tmp_path / "users_data.db").is_file()
