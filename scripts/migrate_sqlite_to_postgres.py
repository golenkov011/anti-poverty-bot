"""Safely migrate an offline SQLite snapshot into an empty PostgreSQL database.

Dry-run is the default. The script never deletes source data and refuses to
merge into non-empty target tables. Stop application writes before taking the
snapshot; the SQLite backup API itself produces a consistent database copy.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

USER_COLUMNS = (
    "user_id", "income", "essential_expenses", "discretionary_expenses",
    "debt_payment", "savings", "has_overdue", "tracks_expenses",
    "has_budget", "impulse_spending", "income_stability", "current_step",
)
NUMERIC_COLUMNS = (
    "income", "essential_expenses", "discretionary_expenses", "debt_payment", "savings",
)
BOOLEAN_COLUMNS = ("has_overdue", "tracks_expenses", "has_budget", "impulse_spending")
ALLOWED_STABILITY = {"stable", "unstable", "стабильный", "нестабильный", "нестабильная"}
ALLOWED_PROGRESS_STEPS = {
    "income", "essential", "discretionary", "debt", "savings",
    "overdue", "tracking", "budget", "impulse", "stability",
}


class MigrationError(RuntimeError):
    """Raised when source data or target state is unsafe to migrate."""


def _validate_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MigrationError(f"Invalid numeric value in {field}")
    try:
        normalized = float(value)
    except (OverflowError, TypeError, ValueError) as exc:
        raise MigrationError(f"Invalid numeric value in {field}") from exc
    if not math.isfinite(normalized) or normalized < 0:
        raise MigrationError(f"Non-finite or negative value in {field}")
    return normalized


def validate_user_row(row: dict[str, Any]) -> tuple[Any, ...]:
    user_id = row.get("user_id")
    if isinstance(user_id, bool) or not isinstance(user_id, int):
        raise MigrationError("Invalid user_id in user_answers")
    values: list[Any] = [user_id]
    values.extend(_validate_number(row.get(field), field) for field in NUMERIC_COLUMNS)
    for field in BOOLEAN_COLUMNS:
        value = row.get(field)
        if value not in (0, 1, False, True):
            raise MigrationError(f"Invalid boolean value in {field}")
        values.append(bool(value))
    stability = row.get("income_stability")
    if not isinstance(stability, str) or stability.strip().casefold() not in ALLOWED_STABILITY:
        raise MigrationError("Invalid income_stability in user_answers")
    step = row.get("current_step")
    if not isinstance(step, str) or not step:
        raise MigrationError("Invalid current_step in user_answers")
    values.extend((stability, step))
    return tuple(values)


def validate_progress_row(row: dict[str, Any]) -> tuple[Any, ...]:
    user_id = row.get("user_id")
    step = row.get("current_step")
    if isinstance(user_id, bool) or not isinstance(user_id, int):
        raise MigrationError("Invalid user_id in diagnostic_progress")
    if not isinstance(step, str) or step not in ALLOWED_PROGRESS_STEPS:
        raise MigrationError("Invalid current_step in diagnostic_progress")
    try:
        payload = json.loads(row.get("answers_json"))
    except (TypeError, json.JSONDecodeError) as exc:
        raise MigrationError(f"Invalid progress JSON for user {user_id}") from exc
    if not isinstance(payload, dict) or type(payload.get("user_id")) is not int:
        raise MigrationError(f"Invalid progress payload for user {user_id}")
    if payload["user_id"] != user_id:
        raise MigrationError(f"Progress user_id mismatch for user {user_id}")
    for field in NUMERIC_COLUMNS:
        _validate_number(payload.get(field), field)
    for field in BOOLEAN_COLUMNS:
        if type(payload.get(field)) is not bool:
            raise MigrationError(f"Invalid progress boolean {field} for user {user_id}")
    stability = payload.get("income_stability")
    if not isinstance(stability, str) or stability.strip().casefold() not in ALLOWED_STABILITY:
        raise MigrationError(f"Invalid progress income_stability for user {user_id}")
    return user_id, row["answers_json"], step


def create_backup(source_path: Path, backup_path: Path) -> None:
    if source_path.resolve() == backup_path.resolve():
        raise MigrationError("Backup path must differ from SQLite source")
    if backup_path.exists():
        raise MigrationError(f"Backup already exists; refusing to overwrite: {backup_path}")
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(f"file:{source_path.resolve()}?mode=ro", uri=True)
    destination = sqlite3.connect(str(backup_path))
    try:
        source.backup(destination)
        result = destination.execute("PRAGMA integrity_check").fetchone()
        if not result or result[0] != "ok":
            raise MigrationError("SQLite backup integrity_check failed")
    finally:
        destination.close()
        source.close()


def read_source(snapshot: Path) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    conn = sqlite3.connect(f"file:{snapshot.resolve()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise MigrationError("SQLite source integrity_check failed")
        tables = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "user_answers" not in tables:
            raise MigrationError("Required SQLite table user_answers is missing")
        user_rows = [
            validate_user_row(dict(row))
            for row in conn.execute(
                f"SELECT {', '.join(USER_COLUMNS)} FROM user_answers ORDER BY user_id"
            ).fetchall()
        ]
        progress_rows = []
        if "diagnostic_progress" in tables:
            progress_rows = [
                validate_progress_row(dict(row))
                for row in conn.execute(
                    "SELECT user_id, answers_json, current_step "
                    "FROM diagnostic_progress ORDER BY user_id"
                ).fetchall()
            ]
        return user_rows, progress_rows
    finally:
        conn.close()


def inspect_target(conn) -> tuple[int, int]:
    user_table = conn.execute("SELECT to_regclass('public.user_answers')").fetchone()[0]
    progress_table = conn.execute("SELECT to_regclass('public.diagnostic_progress')").fetchone()[0]
    users = conn.execute("SELECT COUNT(*) FROM user_answers").fetchone()[0] if user_table else 0
    progress = (
        conn.execute("SELECT COUNT(*) FROM diagnostic_progress").fetchone()[0]
        if progress_table else 0
    )
    return users, progress


def verify_target(conn, expected_users, expected_progress) -> None:
    actual_users = conn.execute(
        "SELECT " + ", ".join(USER_COLUMNS) + " FROM user_answers ORDER BY user_id"
    ).fetchall()
    actual_progress = conn.execute(
        "SELECT user_id, answers_json, current_step "
        "FROM diagnostic_progress ORDER BY user_id"
    ).fetchall()
    if [tuple(row) for row in actual_users] != expected_users:
        raise MigrationError("PostgreSQL user_answers content verification failed")
    if [tuple(row) for row in actual_progress] != expected_progress:
        raise MigrationError("PostgreSQL diagnostic_progress content verification failed")


def ensure_schema(conn) -> None:
    conn.execute(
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
    conn.execute(
        "CREATE TABLE IF NOT EXISTS diagnostic_progress ("
        "user_id BIGINT PRIMARY KEY, answers_json TEXT NOT NULL, current_step TEXT NOT NULL)"
    )


def migrate(source: Path, backup: Path, database_url: str, apply: bool) -> dict[str, int]:
    if not source.is_file():
        raise MigrationError(f"SQLite source file not found: {source}")
    create_backup(source, backup)
    users, progress = read_source(backup)

    import psycopg

    with psycopg.connect(database_url) as conn:
        target_users, target_progress = inspect_target(conn)
        if target_users or target_progress:
            raise MigrationError(
                "Target database is not empty "
                f"(user_answers={target_users}, diagnostic_progress={target_progress}); "
                "no rows were changed."
            )
        if apply:
            ensure_schema(conn)
            conn.executemany(
                "INSERT INTO user_answers ("
                + ", ".join(USER_COLUMNS)
                + ") VALUES ("
                + ", ".join(["%s"] * len(USER_COLUMNS))
                + ")",
                users,
            )
            conn.executemany(
                "INSERT INTO diagnostic_progress (user_id, answers_json, current_step) "
                "VALUES (%s, %s, %s)",
                progress,
            )
            verify_target(conn, users, progress)
        else:
            conn.rollback()

    return {
        "users": len(users),
        "progress": len(progress),
        "applied": int(apply),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sqlite-path", required=True, help="Path to the downloaded SQLite database")
    parser.add_argument("--backup-path", help="Backup destination; must not already exist")
    parser.add_argument(
        "--apply", action="store_true",
        help="Actually write to PostgreSQL. Without this flag the run is dry-run only.",
    )
    args = parser.parse_args()

    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        parser.error("Set DATABASE_URL in the environment; do not put credentials in command arguments")

    source = Path(args.sqlite_path).expanduser().resolve()
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = (
        Path(args.backup_path).expanduser().resolve()
        if args.backup_path
        else source.with_name(source.name + f".backup-{timestamp}")
    )

    try:
        report = migrate(source, backup, database_url, args.apply)
    except Exception as exc:
        print(f"MIGRATION STOPPED: {exc}", file=sys.stderr)
        return 2

    mode = "APPLIED" if args.apply else "DRY-RUN (no PostgreSQL writes)"
    print(f"{mode}: users={report['users']} progress={report['progress']}")
    print(f"SQLite backup: {backup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
