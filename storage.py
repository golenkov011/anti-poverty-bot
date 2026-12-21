import json
import math
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict

from models import UserAnswers

DB_PATH = "users_data.db"


class ProgressDataError(ValueError):
    """Saved diagnostic progress exists but cannot be safely restored."""


class StorageError(sqlite3.Error):
    """Database error normalized so existing bot handlers can report it safely."""


def _backend() -> str:
    """Select storage explicitly; DATABASE_URL alone never switches production."""
    backend = os.getenv("STORAGE_BACKEND", "sqlite").strip().casefold()
    if backend not in {"sqlite", "postgres"}:
        raise RuntimeError("STORAGE_BACKEND must be either 'sqlite' or 'postgres'")
    return backend


def _validate_progress_payload(payload: dict, row_user_id: int, row_step: str):
    """Reject malformed field types and unsafe financial values before restoration."""
    if type(payload.get("user_id")) is not int or payload["user_id"] != row_user_id:
        raise ValueError("Progress user_id does not match its database key")

    numeric_fields = (
        "income",
        "essential_expenses",
        "discretionary_expenses",
        "debt_payment",
        "savings",
    )
    for field in numeric_fields:
        value = payload.get(field)
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value < 0
        ):
            raise ValueError(f"Progress field {field} is not a finite non-negative number")

    boolean_fields = (
        "has_overdue",
        "tracks_expenses",
        "has_budget",
        "impulse_spending",
    )
    for field in boolean_fields:
        if type(payload.get(field)) is not bool:
            raise ValueError(f"Progress field {field} is not boolean")

    stability = payload.get("income_stability")
    if not isinstance(stability, str) or stability.strip().casefold() not in {
        "stable", "unstable", "стабильный", "нестабильный", "нестабильная"
    }:
        raise ValueError("Progress income_stability is invalid")

    if not isinstance(row_step, str) or not row_step:
        raise ValueError("Progress step is missing or invalid")


def _execute(conn, query: str, params=()):
    """Execute the same parameterized query with the selected SQL placeholder style."""
    if _backend() == "postgres":
        query = query.replace("?", "%s")
    return conn.execute(query, params)


@contextmanager
def get_db():
    """Yield a SQLite or PostgreSQL connection, normalizing driver errors."""
    if _backend() == "postgres":
        database_url = os.getenv("DATABASE_URL", "").strip()
        if not database_url:
            raise StorageError("DATABASE_URL is required when STORAGE_BACKEND=postgres")
        try:
            import psycopg
            from psycopg.rows import dict_row
        except ImportError as exc:
            raise StorageError(
                "PostgreSQL driver is unavailable; install psycopg[binary]"
            ) from exc

        conn = None
        try:
            conn = psycopg.connect(database_url, row_factory=dict_row)
            yield conn
        except psycopg.Error as exc:
            raise StorageError("PostgreSQL operation failed") from exc
        finally:
            if conn is not None:
                conn.close()
        return

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def init_db():
    with get_db() as conn:
        if _backend() == "postgres":
            _execute(
                conn,
                "CREATE TABLE IF NOT EXISTS user_answers ("
                "user_id BIGINT PRIMARY KEY, income DOUBLE PRECISION NOT NULL DEFAULT 0, "
                "essential_expenses DOUBLE PRECISION NOT NULL DEFAULT 0, "
                "discretionary_expenses DOUBLE PRECISION NOT NULL DEFAULT 0, "
                "debt_payment DOUBLE PRECISION NOT NULL DEFAULT 0, "
                "savings DOUBLE PRECISION NOT NULL DEFAULT 0, "
                "has_overdue BOOLEAN NOT NULL DEFAULT FALSE, "
                "tracks_expenses BOOLEAN NOT NULL DEFAULT FALSE, "
                "has_budget BOOLEAN NOT NULL DEFAULT FALSE, "
                "impulse_spending BOOLEAN NOT NULL DEFAULT FALSE, "
                "income_stability TEXT NOT NULL DEFAULT 'stable', "
                "current_step TEXT NOT NULL DEFAULT 'start')"
            )
        else:
            _execute(
                conn,
                "CREATE TABLE IF NOT EXISTS user_answers ("
                "user_id INTEGER PRIMARY KEY, income REAL DEFAULT 0, "
                "essential_expenses REAL DEFAULT 0, discretionary_expenses REAL DEFAULT 0, "
                "debt_payment REAL DEFAULT 0, savings REAL DEFAULT 0, "
                "has_overdue INTEGER DEFAULT 0, tracks_expenses INTEGER DEFAULT 0, "
                "has_budget INTEGER DEFAULT 0, impulse_spending INTEGER DEFAULT 0, "
                "income_stability TEXT DEFAULT 'stable', current_step TEXT DEFAULT 'start')"
            )
        _execute(
            conn,
            "CREATE TABLE IF NOT EXISTS diagnostic_progress ("
            "user_id BIGINT PRIMARY KEY, answers_json TEXT NOT NULL, "
            "current_step TEXT NOT NULL)"
            if _backend() == "postgres"
            else
            "CREATE TABLE IF NOT EXISTS diagnostic_progress ("
            "user_id INTEGER PRIMARY KEY, answers_json TEXT NOT NULL, "
            "current_step TEXT NOT NULL)"
        )
        conn.commit()


def get_user(user_id: int) -> UserAnswers:
    with get_db() as conn:
        row = _execute(
            conn, "SELECT * FROM user_answers WHERE user_id = ?", (user_id,)
        ).fetchone()
        if row is None:
            return UserAnswers(user_id=user_id)
        return UserAnswers(
            user_id=row["user_id"],
            income=row["income"] or 0.0,
            essential_expenses=row["essential_expenses"] or 0.0,
            discretionary_expenses=row["discretionary_expenses"] or 0.0,
            debt_payment=row["debt_payment"] or 0.0,
            savings=row["savings"] or 0.0,
            has_overdue=bool(row["has_overdue"]),
            tracks_expenses=bool(row["tracks_expenses"]),
            has_budget=bool(row["has_budget"]),
            impulse_spending=bool(row["impulse_spending"]),
            income_stability=row["income_stability"] or "stable",
            current_step=row["current_step"] or "start",
        )


def _save_user_record(conn, answers: UserAnswers):
    _execute(
        conn,
        "INSERT INTO user_answers "
        "(user_id, income, essential_expenses, discretionary_expenses, "
        "debt_payment, savings, has_overdue, tracks_expenses, has_budget, "
        "impulse_spending, income_stability, current_step) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(user_id) DO UPDATE SET "
        "income=excluded.income, "
        "essential_expenses=excluded.essential_expenses, "
        "discretionary_expenses=excluded.discretionary_expenses, "
        "debt_payment=excluded.debt_payment, savings=excluded.savings, "
        "has_overdue=excluded.has_overdue, "
        "tracks_expenses=excluded.tracks_expenses, "
        "has_budget=excluded.has_budget, "
        "impulse_spending=excluded.impulse_spending, "
        "income_stability=excluded.income_stability, "
        "current_step=excluded.current_step",
        (
            answers.user_id,
            answers.income,
            answers.essential_expenses,
            answers.discretionary_expenses,
            answers.debt_payment,
            answers.savings,
            bool(answers.has_overdue),
            bool(answers.tracks_expenses),
            bool(answers.has_budget),
            bool(answers.impulse_spending),
            answers.income_stability,
            answers.current_step,
        ),
    )


def save_user(answers: UserAnswers):
    with get_db() as conn:
        _save_user_record(conn, answers)
        conn.commit()


def complete_diagnostic(answers: UserAnswers):
    """Atomically save the completed profile and remove its unfinished progress."""
    with get_db() as conn:
        _save_user_record(conn, answers)
        _execute(
            conn,
            "DELETE FROM diagnostic_progress WHERE user_id = ?",
            (answers.user_id,),
        )
        conn.commit()


def save_progress(answers: UserAnswers, current_step: str):
    """Persist an unfinished diagnostic separately from the last completed profile."""
    payload = asdict(answers)
    payload["current_step"] = current_step
    with get_db() as conn:
        _execute(
            conn,
            "INSERT INTO diagnostic_progress "
            "(user_id, answers_json, current_step) VALUES (?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "answers_json=excluded.answers_json, current_step=excluded.current_step",
            (answers.user_id, json.dumps(payload, ensure_ascii=False), current_step),
        )
        conn.commit()


def get_progress(user_id: int):
    """Return unfinished answers, or None when no diagnostic is in progress."""
    with get_db() as conn:
        row = _execute(
            conn,
            "SELECT answers_json, current_step FROM diagnostic_progress "
            "WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    if row is None:
        return None

    try:
        payload = json.loads(row["answers_json"])
        if not isinstance(payload, dict):
            raise ValueError("Progress payload must be a JSON object")
        _validate_progress_payload(payload, user_id, row["current_step"])
        payload["current_step"] = row["current_step"]
        return UserAnswers(**payload)
    except (json.JSONDecodeError, TypeError, ValueError, KeyError, OverflowError) as exc:
        raise ProgressDataError(
            f"Saved diagnostic progress for user {user_id} is invalid"
        ) from exc


def delete_progress(user_id: int):
    with get_db() as conn:
        _execute(
            conn,
            "DELETE FROM diagnostic_progress WHERE user_id = ?",
            (user_id,),
        )
        conn.commit()


def delete_user(user_id: int):
    """Atomically delete all financial profile and unfinished progress for a user."""
    with get_db() as conn:
        _execute(
            conn,
            "DELETE FROM diagnostic_progress WHERE user_id = ?",
            (user_id,),
        )
        _execute(
            conn,
            "DELETE FROM user_answers WHERE user_id = ?",
            (user_id,),
        )
        conn.commit()
