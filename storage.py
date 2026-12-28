import json
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import asdict
from decimal import Decimal, InvalidOperation

from models import MAX_MONEY_KOPECKS, UserAnswers, _rubles_to_kopecks

DB_PATH = "users_data.db"
MONEY_FIELDS = (
    "income",
    "essential_expenses",
    "discretionary_expenses",
    "debt_payment",
    "savings",
)
KOPECK_FIELDS = tuple(f"{field}_kopecks" for field in MONEY_FIELDS)
SCHEMA_VERSION = 2
PROGRESS_STEPS = frozenset({
    "income", "essential", "discretionary", "debt", "savings",
    "overdue", "tracking", "budget", "impulse", "stability",
})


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


def _migration_allowed() -> bool:
    return os.getenv("ALLOW_LEGACY_MONEY_MIGRATION", "").strip() == "1"


def _validate_progress_payload(payload: dict, row_user_id: int, row_step: str):
    """Validate and normalize versioned progress JSON into integer kopecks."""
    if type(payload.get("user_id")) is not int or payload["user_id"] != row_user_id:
        raise ValueError("Progress user_id does not match its database key")

    version = payload.get("schema_version", 1)
    if type(version) is not int:
        raise ValueError("Progress schema version is invalid")
    if version == 1:
        for old_name in MONEY_FIELDS:
            if old_name not in payload:
                raise ValueError(f"Legacy progress field {old_name} is missing")
            payload[f"{old_name}_kopecks"] = _rubles_to_kopecks(payload.pop(old_name))
        payload["schema_version"] = SCHEMA_VERSION
    elif version != SCHEMA_VERSION:
        raise ValueError("Progress schema version is unsupported")

    for field in KOPECK_FIELDS:
        value = payload.get(field)
        if type(value) is not int or value < 0 or value > MAX_MONEY_KOPECKS:
            raise ValueError(f"Progress field {field} is not a valid integer kopeck amount")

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

    if not isinstance(row_step, str) or row_step not in PROGRESS_STEPS:
        raise ValueError("Progress step is missing or unsupported")
    payload_step = payload.get("current_step")
    if not isinstance(payload_step, str) or payload_step not in PROGRESS_STEPS:
        raise ValueError("Progress payload step is missing or unsupported")
    if payload_step != row_step:
        raise ValueError("Progress payload step does not match its database row")

    payload.pop("schema_version", None)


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

    sqlite_path = os.getenv("SQLITE_DB_PATH", DB_PATH).strip() or DB_PATH
    conn = sqlite3.connect(sqlite_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _sqlite_create_user_table(conn, table_name="user_answers"):
    conn.execute(
        f"CREATE TABLE {table_name} ("
        "user_id INTEGER PRIMARY KEY, "
        "income_kopecks INTEGER NOT NULL DEFAULT 0, "
        "essential_expenses_kopecks INTEGER NOT NULL DEFAULT 0, "
        "discretionary_expenses_kopecks INTEGER NOT NULL DEFAULT 0, "
        "debt_payment_kopecks INTEGER NOT NULL DEFAULT 0, "
        "savings_kopecks INTEGER NOT NULL DEFAULT 0, "
        "has_overdue INTEGER NOT NULL DEFAULT 0, "
        "tracks_expenses INTEGER NOT NULL DEFAULT 0, "
        "has_budget INTEGER NOT NULL DEFAULT 0, "
        "impulse_spending INTEGER NOT NULL DEFAULT 0, "
        "income_stability TEXT NOT NULL DEFAULT 'stable', "
        "current_step TEXT NOT NULL DEFAULT 'start')"
    )


def _migrate_sqlite_money_schema(conn):
    column_meta = {
        row["name"]: (row["type"].upper(), bool(row["notnull"]))
        for row in conn.execute("PRAGMA table_info(user_answers)").fetchall()
    }
    columns = set(column_meta)
    legacy = set(MONEY_FIELDS)
    current = set(KOPECK_FIELDS)
    if current.issubset(columns) and not legacy.intersection(columns):
        if any(
            column_meta[field] != ("INTEGER", True) for field in KOPECK_FIELDS
        ):
            raise StorageError(
                "SQLite kopeck columns must be NOT NULL INTEGER fields"
            )
        return
    if not legacy.issubset(columns) or current.intersection(columns):
        raise StorageError("Unrecognized user_answers schema; refusing unsafe migration")
    if not _migration_allowed():
        raise StorageError(
            "Legacy ruble schema detected. Explicitly enable the reviewed migration "
            "with ALLOW_LEGACY_MONEY_MIGRATION=1 before startup."
        )

    conn.execute("BEGIN IMMEDIATE")
    try:
        expected_legacy_columns = {
            "user_id",
            *legacy,
            "has_overdue",
            "tracks_expenses",
            "has_budget",
            "impulse_spending",
            "income_stability",
            "current_step",
        }
        if columns != expected_legacy_columns:
            raise StorageError(
                "Legacy SQLite schema has unexpected columns; refusing a migration "
                "that could discard data."
            )

        custom_objects = conn.execute(
            "SELECT type, name FROM sqlite_master "
            "WHERE tbl_name = 'user_answers' "
            "AND type IN ('index', 'trigger') AND sql IS NOT NULL"
        ).fetchall()
        if custom_objects:
            names = ", ".join(row["name"] for row in custom_objects)
            raise StorageError(
                "Legacy SQLite table has custom indexes or triggers "
                f"({names}); refusing a migration that would discard them."
            )

        # Table-level UNIQUE constraints create implicit indexes whose SQL is NULL
        # in sqlite_master. They are invisible to the query above but would be
        # silently lost when rebuilding the table, so reject every non-PK index.
        implicit_indexes = conn.execute(
            "PRAGMA index_list('user_answers')"
        ).fetchall()
        unsafe_indexes = [
            row for row in implicit_indexes if row["origin"] != "pk"
        ]
        if unsafe_indexes:
            names = ", ".join(row["name"] for row in unsafe_indexes)
            raise StorageError(
                "Legacy SQLite table has implicit unique constraints or "
                f"non-primary indexes ({names}); refusing an unsafe migration."
            )

        rows = conn.execute("SELECT * FROM user_answers").fetchall()
        converted = []
        for row in rows:
            values = []
            for field in MONEY_FIELDS:
                try:
                    values.append(_rubles_to_kopecks(row[field] or 0))
                except (ValueError, TypeError, InvalidOperation) as exc:
                    raise StorageError(
                        f"Legacy money value in {field} cannot be converted exactly"
                    ) from exc
            converted.append((
                row["user_id"], *values,
                row["has_overdue"] or 0,
                row["tracks_expenses"] or 0,
                row["has_budget"] or 0,
                row["impulse_spending"] or 0,
                row["income_stability"] or "stable",
                row["current_step"] or "start",
            ))

        _sqlite_create_user_table(conn, "user_answers_v2")
        conn.executemany(
            "INSERT INTO user_answers_v2 "
            "(user_id, income_kopecks, essential_expenses_kopecks, "
            "discretionary_expenses_kopecks, debt_payment_kopecks, savings_kopecks, "
            "has_overdue, tracks_expenses, has_budget, impulse_spending, "
            "income_stability, current_step) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            converted,
        )
        conn.execute("DROP TABLE user_answers")
        conn.execute("ALTER TABLE user_answers_v2 RENAME TO user_answers")
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _migrate_postgres_money_schema(conn):
    rows = _execute(
        conn,
        "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = 'user_answers'",
    ).fetchall()
    column_meta = {
        row["column_name"]: (row["data_type"], row["is_nullable"])
        for row in rows
    }
    columns = set(column_meta)
    legacy = set(MONEY_FIELDS)
    current = set(KOPECK_FIELDS)
    if current.issubset(columns) and not legacy.intersection(columns):
        if any(
            column_meta[field] != ("bigint", "NO") for field in KOPECK_FIELDS
        ):
            raise StorageError(
                "PostgreSQL kopeck columns must be NOT NULL BIGINT fields"
            )
        return
    if not legacy.issubset(columns) or current.intersection(columns):
        raise StorageError("Unrecognized PostgreSQL user_answers schema")
    if not _migration_allowed():
        raise StorageError(
            "Legacy PostgreSQL ruble schema detected. Explicitly enable the reviewed "
            "migration with ALLOW_LEGACY_MONEY_MIGRATION=1 before startup."
        )

    for field in MONEY_FIELDS:
        invalid = _execute(
            conn,
            f"SELECT COUNT(*) AS count FROM user_answers "
            f"WHERE {field} IS NOT NULL AND ({field} < 0 OR "
            f"{field} > 90000000000000000 OR "
            f"({field}::text)::numeric * 100 "
            f"<> TRUNC(({field}::text)::numeric * 100))",
        ).fetchone()["count"]
        if invalid:
            raise StorageError(
                f"Legacy PostgreSQL values in {field} contain fractions of a kopeck"
            )

    for field in MONEY_FIELDS:
        new_field = f"{field}_kopecks"
        _execute(conn, f"ALTER TABLE user_answers RENAME COLUMN {field} TO {new_field}")
        _execute(
            conn,
            f"ALTER TABLE user_answers ALTER COLUMN {new_field} DROP DEFAULT",
        )
        _execute(
            conn,
            f"UPDATE user_answers SET {new_field} = 0 WHERE {new_field} IS NULL",
        )
        _execute(
            conn,
            f"ALTER TABLE user_answers ALTER COLUMN {new_field} TYPE BIGINT "
            f"USING ((({new_field}::text)::numeric * 100)::BIGINT)",
        )
        _execute(
            conn,
            f"ALTER TABLE user_answers ALTER COLUMN {new_field} SET NOT NULL",
        )
        _execute(
            conn,
            f"ALTER TABLE user_answers ALTER COLUMN {new_field} SET DEFAULT 0",
        )


def init_db():
    with get_db() as conn:
        if _backend() == "postgres":
            _execute(
                conn,
                "CREATE TABLE IF NOT EXISTS user_answers ("
                "user_id BIGINT PRIMARY KEY, "
                "income_kopecks BIGINT NOT NULL DEFAULT 0, "
                "essential_expenses_kopecks BIGINT NOT NULL DEFAULT 0, "
                "discretionary_expenses_kopecks BIGINT NOT NULL DEFAULT 0, "
                "debt_payment_kopecks BIGINT NOT NULL DEFAULT 0, "
                "savings_kopecks BIGINT NOT NULL DEFAULT 0, "
                "has_overdue BOOLEAN NOT NULL DEFAULT FALSE, "
                "tracks_expenses BOOLEAN NOT NULL DEFAULT FALSE, "
                "has_budget BOOLEAN NOT NULL DEFAULT FALSE, "
                "impulse_spending BOOLEAN NOT NULL DEFAULT FALSE, "
                "income_stability TEXT NOT NULL DEFAULT 'stable', "
                "current_step TEXT NOT NULL DEFAULT 'start')"
            )
            _migrate_postgres_money_schema(conn)
        else:
            columns = _execute(
                conn, "SELECT name FROM sqlite_master WHERE type='table' AND name='user_answers'"
            ).fetchone()
            if columns is None:
                _sqlite_create_user_table(conn)
            else:
                _migrate_sqlite_money_schema(conn)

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
            income_kopecks=row["income_kopecks"] or 0,
            essential_expenses_kopecks=row["essential_expenses_kopecks"] or 0,
            discretionary_expenses_kopecks=row["discretionary_expenses_kopecks"] or 0,
            debt_payment_kopecks=row["debt_payment_kopecks"] or 0,
            savings_kopecks=row["savings_kopecks"] or 0,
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
        "(user_id, income_kopecks, essential_expenses_kopecks, "
        "discretionary_expenses_kopecks, debt_payment_kopecks, savings_kopecks, "
        "has_overdue, tracks_expenses, has_budget, impulse_spending, "
        "income_stability, current_step) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(user_id) DO UPDATE SET "
        "income_kopecks=excluded.income_kopecks, "
        "essential_expenses_kopecks=excluded.essential_expenses_kopecks, "
        "discretionary_expenses_kopecks=excluded.discretionary_expenses_kopecks, "
        "debt_payment_kopecks=excluded.debt_payment_kopecks, "
        "savings_kopecks=excluded.savings_kopecks, "
        "has_overdue=excluded.has_overdue, tracks_expenses=excluded.tracks_expenses, "
        "has_budget=excluded.has_budget, impulse_spending=excluded.impulse_spending, "
        "income_stability=excluded.income_stability, current_step=excluded.current_step",
        (
            answers.user_id,
            answers.income_kopecks,
            answers.essential_expenses_kopecks,
            answers.discretionary_expenses_kopecks,
            answers.debt_payment_kopecks,
            answers.savings_kopecks,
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


def serialize_progress_payload(
    answers: UserAnswers,
    current_step: str,
    last_message_id: int | None = None,
) -> str:
    """Build the canonical versioned progress JSON without opening a database."""
    if last_message_id is not None and (
        type(last_message_id) is not int or last_message_id <= 0
    ):
        raise ValueError("last_message_id must be a positive integer")
    payload = asdict(answers)
    payload["schema_version"] = SCHEMA_VERSION
    payload["current_step"] = current_step
    payload["last_message_id"] = last_message_id
    return json.dumps(payload, ensure_ascii=False)


def deserialize_progress_record(user_id: int, answers_json: str, current_step: str):
    """Validate a versioned progress record and rebuild UserAnswers without database I/O."""
    try:
        payload = json.loads(answers_json)
        if not isinstance(payload, dict):
            raise ValueError("Progress payload must be a JSON object")
        _validate_progress_payload(payload, user_id, current_step)
        last_message_id = payload.pop("last_message_id", None)
        if last_message_id is not None and (
            type(last_message_id) is not int or last_message_id <= 0
        ):
            raise ValueError("Progress last_message_id is invalid")
        payload["current_step"] = current_step
        answers = UserAnswers(**payload)
        answers.last_message_id = last_message_id
        return answers
    except (json.JSONDecodeError, TypeError, ValueError, KeyError, OverflowError) as exc:
        raise ProgressDataError(
            "Saved diagnostic progress is invalid"
        ) from exc


def save_progress(
    answers: UserAnswers,
    current_step: str,
    last_message_id: int | None = None,
):
    """Legacy storage wrapper; runtime diagnostic writes use the USER_DATA UoW."""
    answers_json = serialize_progress_payload(answers, current_step, last_message_id)
    with get_db() as conn:
        _execute(
            conn,
            "INSERT INTO diagnostic_progress "
            "(user_id, answers_json, current_step) VALUES (?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET "
            "answers_json=excluded.answers_json, current_step=excluded.current_step",
            (answers.user_id, answers_json, current_step),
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

    return deserialize_progress_record(
        user_id, row["answers_json"], row["current_step"]
    )


def delete_progress(user_id: int):
    with get_db() as conn:
        _execute(
            conn,
            "DELETE FROM diagnostic_progress WHERE user_id = ?",
            (user_id,),
        )
        conn.commit()


def delete_user(user_id: int):
    """Legacy helper: delete only profile/progress; use delete_account_data for full deletion."""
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
