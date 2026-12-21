"""Opt-in integration tests against a dedicated PostgreSQL test database.

These tests are intentionally skipped unless BOTH opt-in variables are set.
Never point POSTGRES_TEST_DATABASE_URL at production or the live bot database.
"""
import json
import os
import sqlite3
import uuid

import pytest

from models import UserAnswers
import storage


@pytest.fixture
def postgres_user_id(monkeypatch):
    database_url = os.getenv("POSTGRES_TEST_DATABASE_URL", "").strip()
    if not database_url or os.getenv("RUN_POSTGRES_INTEGRATION") != "1":
        pytest.skip(
            "Set RUN_POSTGRES_INTEGRATION=1 and POSTGRES_TEST_DATABASE_URL "
            "for an isolated PostgreSQL test database"
        )

    monkeypatch.setenv("STORAGE_BACKEND", "postgres")
    monkeypatch.setenv("DATABASE_URL", database_url)

    # Negative IDs are valid BIGINT keys and avoid collision with Telegram IDs.
    user_id = -(uuid.uuid4().int % (2**62))
    storage.init_db()
    try:
        yield user_id
    finally:
        # Delete only this test's uniquely generated rows.
        import psycopg

        with psycopg.connect(database_url) as conn:
            conn.execute(
                "DELETE FROM diagnostic_progress WHERE user_id = %s",
                (user_id,),
            )
            conn.execute(
                "DELETE FROM user_answers WHERE user_id = %s",
                (user_id,),
            )


def test_postgres_completed_profile_round_trip_and_upsert(postgres_user_id):
    original = UserAnswers(
        user_id=postgres_user_id,
        income=72000.5,
        essential_expenses=25000,
        discretionary_expenses=7000,
        debt_payment=12000,
        savings=18000,
        has_overdue=True,
        tracks_expenses=True,
        has_budget=False,
        impulse_spending=True,
        income_stability="нестабильный",
        current_step="complete",
    )

    storage.save_user(original)
    assert storage.get_user(postgres_user_id) == original

    updated = UserAnswers(
        user_id=postgres_user_id,
        income=81000,
        savings=22000,
        current_step="complete",
    )
    storage.save_user(updated)
    assert storage.get_user(postgres_user_id) == updated


def test_postgres_progress_round_trip_and_profile_isolation(postgres_user_id):
    completed = UserAnswers(
        user_id=postgres_user_id,
        income=90000,
        current_step="complete",
    )
    partial = UserAnswers(
        user_id=postgres_user_id,
        income=70000,
        essential_expenses=23000,
        debt_payment=15000,
        income_stability="нестабильный",
    )

    storage.save_user(completed)
    storage.save_progress(partial, "debt")

    assert storage.get_progress(postgres_user_id) == UserAnswers(
        user_id=postgres_user_id,
        income=70000,
        essential_expenses=23000,
        debt_payment=15000,
        income_stability="нестабильный",
        current_step="debt",
    )
    assert storage.get_user(postgres_user_id) == completed


def test_postgres_complete_diagnostic_replaces_profile_and_clears_progress(
    postgres_user_id,
):
    storage.save_user(
        UserAnswers(user_id=postgres_user_id, income=50000, current_step="complete")
    )
    storage.save_progress(
        UserAnswers(user_id=postgres_user_id, income=65000), "savings"
    )

    completed = UserAnswers(
        user_id=postgres_user_id,
        income=85000,
        essential_expenses=27000,
        savings=19000,
        income_stability="stable",
        current_step="complete",
    )
    storage.complete_diagnostic(completed)

    assert storage.get_user(postgres_user_id) == completed
    assert storage.get_progress(postgres_user_id) is None


def test_postgres_delete_progress_keeps_completed_profile(postgres_user_id):
    completed = UserAnswers(
        user_id=postgres_user_id,
        income=61000,
        current_step="complete",
    )
    storage.save_user(completed)
    storage.save_progress(UserAnswers(user_id=postgres_user_id, income=62000), "income")

    storage.delete_progress(postgres_user_id)

    assert storage.get_progress(postgres_user_id) is None
    assert storage.get_user(postgres_user_id) == completed



def test_sqlite_migration_dry_run_then_apply(postgres_user_id, tmp_path):
    """Exercise the migration end-to-end against the isolated Neon test database."""
    from scripts.migrate_sqlite_to_postgres import migrate

    database_url = os.environ["POSTGRES_TEST_DATABASE_URL"]
    source = tmp_path / "source.db"

    with sqlite3.connect(source) as conn:
        conn.executescript(
            """
            CREATE TABLE user_answers (
                user_id INTEGER PRIMARY KEY,
                income REAL DEFAULT 0,
                essential_expenses REAL DEFAULT 0,
                discretionary_expenses REAL DEFAULT 0,
                debt_payment REAL DEFAULT 0,
                savings REAL DEFAULT 0,
                has_overdue INTEGER DEFAULT 0,
                tracks_expenses INTEGER DEFAULT 0,
                has_budget INTEGER DEFAULT 0,
                impulse_spending INTEGER DEFAULT 0,
                income_stability TEXT DEFAULT 'stable',
                current_step TEXT DEFAULT 'start'
            );
            CREATE TABLE diagnostic_progress (
                user_id INTEGER PRIMARY KEY,
                answers_json TEXT NOT NULL,
                current_step TEXT NOT NULL
            );
            """
        )
        conn.execute(
            "INSERT INTO user_answers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                postgres_user_id, 72000.5, 25000, 7000, 12000, 18000,
                1, 1, 0, 1, "нестабильный", "complete",
            ),
        )
        progress = {
            "user_id": postgres_user_id,
            "income": 73000.5,
            "essential_expenses": 26000,
            "discretionary_expenses": 6000,
            "debt_payment": 11000,
            "savings": 19000,
            "has_overdue": False,
            "tracks_expenses": True,
            "has_budget": True,
            "impulse_spending": False,
            "income_stability": "нестабильный",
            "current_step": "debt",
        }
        conn.execute(
            "INSERT INTO diagnostic_progress VALUES (?, ?, ?)",
            (postgres_user_id, json.dumps(progress, ensure_ascii=False), "debt"),
        )

    dry_report = migrate(
        source, tmp_path / "dry-run-backup.db", database_url, apply=False
    )
    assert dry_report == {"users": 1, "progress": 1, "applied": 0}

    import psycopg

    with psycopg.connect(database_url) as conn:
        assert conn.execute("SELECT COUNT(*) FROM user_answers").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM diagnostic_progress").fetchone()[0] == 0

    applied_report = migrate(
        source, tmp_path / "apply-backup.db", database_url, apply=True
    )
    assert applied_report == {"users": 1, "progress": 1, "applied": 1}

    assert storage.get_user(postgres_user_id) == UserAnswers(
        user_id=postgres_user_id,
        income=72000.5,
        essential_expenses=25000,
        discretionary_expenses=7000,
        debt_payment=12000,
        savings=18000,
        has_overdue=True,
        tracks_expenses=True,
        has_budget=False,
        impulse_spending=True,
        income_stability="нестабильный",
        current_step="complete",
    )
    assert storage.get_progress(postgres_user_id) == UserAnswers(
        user_id=postgres_user_id,
        income=73000.5,
        essential_expenses=26000,
        discretionary_expenses=6000,
        debt_payment=11000,
        savings=19000,
        has_overdue=False,
        tracks_expenses=True,
        has_budget=True,
        impulse_spending=False,
        income_stability="нестабильный",
        current_step="debt",
    )
