import json
import math
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict

from models import UserAnswers

DB_PATH = "users_data.db"


class ProgressDataError(ValueError):
    """Saved diagnostic progress exists but cannot be safely restored."""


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


@contextmanager
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def init_db():
    with get_db() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS user_answers ("
            "user_id INTEGER PRIMARY KEY, income REAL DEFAULT 0, "
            "essential_expenses REAL DEFAULT 0, discretionary_expenses REAL DEFAULT 0, "
            "debt_payment REAL DEFAULT 0, savings REAL DEFAULT 0, "
            "has_overdue INTEGER DEFAULT 0, tracks_expenses INTEGER DEFAULT 0, "
            "has_budget INTEGER DEFAULT 0, impulse_spending INTEGER DEFAULT 0, "
            "income_stability TEXT DEFAULT 'stable', current_step TEXT DEFAULT 'start')"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS diagnostic_progress ("
            "user_id INTEGER PRIMARY KEY, answers_json TEXT NOT NULL, "
            "current_step TEXT NOT NULL)"
        )
        conn.commit()


def get_user(user_id: int) -> UserAnswers:
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM user_answers WHERE user_id = ?", (user_id,)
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
    conn.execute(
        "INSERT OR REPLACE INTO user_answers "
        "(user_id, income, essential_expenses, discretionary_expenses, "
        "debt_payment, savings, has_overdue, tracks_expenses, has_budget, "
        "impulse_spending, income_stability, current_step) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            answers.user_id,
            answers.income,
            answers.essential_expenses,
            answers.discretionary_expenses,
            answers.debt_payment,
            answers.savings,
            int(answers.has_overdue),
            int(answers.tracks_expenses),
            int(answers.has_budget),
            int(answers.impulse_spending),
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
        conn.execute(
            "DELETE FROM diagnostic_progress WHERE user_id = ?",
            (answers.user_id,),
        )
        conn.commit()


def save_progress(answers: UserAnswers, current_step: str):
    """Persist an unfinished diagnostic separately from the last completed profile."""
    payload = asdict(answers)
    payload["current_step"] = current_step
    with get_db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO diagnostic_progress "
            "(user_id, answers_json, current_step) VALUES (?, ?, ?)",
            (answers.user_id, json.dumps(payload, ensure_ascii=False), current_step),
        )
        conn.commit()


def get_progress(user_id: int):
    """Return unfinished answers, or None when no diagnostic is in progress."""
    with get_db() as conn:
        row = conn.execute(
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
        conn.execute(
            "DELETE FROM diagnostic_progress WHERE user_id = ?", (user_id,)
        )
        conn.commit()
