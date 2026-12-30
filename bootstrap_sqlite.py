"""Explicit SQLite bootstrap entrypoint; never imported by the Telegram worker."""

import argparse
import os
import sqlite3
from pathlib import Path

from sqlite_migrations import SQLiteSchemaReadinessError, apply_sqlite_migrations


def _has_migration_ledger(database_path):
    database = Path(database_path)
    if not database.is_file():
        return False
    try:
        with sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True) as connection:
            return connection.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type='table' AND name='schema_migrations'"
            ).fetchone() is not None
    except sqlite3.Error as exc:
        raise SQLiteSchemaReadinessError("Cannot inspect SQLite migration ledger") from exc


def _has_external_operation_tables(database_path):
    database = Path(database_path)
    if not database.is_file():
        return False
    expected = {
        "external_operations",
        "external_operation_identity_aliases",
        "external_operation_audit_events",
        "external_operation_notifications",
        "user_authorization_fences",
    }
    try:
        with sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True) as connection:
            present = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        return bool(expected & present)
    except sqlite3.Error as exc:
        raise SQLiteSchemaReadinessError("Cannot inspect unversioned ExternalOperation schema") from exc


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Explicitly bootstrap the legacy SQLite application schema and apply versioned migrations."
    )
    parser.add_argument(
        "--database",
        default=os.getenv("SQLITE_DB_PATH", "users_data.db"),
        help="SQLite database file path",
    )
    parser.add_argument(
        "--initialize-legacy-app-schema",
        action="store_true",
        help="Explicitly run the existing application schema initializers before versioned migrations",
    )
    parser.add_argument(
        "--confirm-unversioned-baseline",
        action="store_true",
        help="Confirm that an unversioned database may receive the 0->1 ExternalOperation baseline",
    )
    args = parser.parse_args(argv)

    backend = os.getenv("STORAGE_BACKEND", "sqlite").strip().casefold()
    if backend != "sqlite":
        parser.error("SQLite bootstrap is available only when STORAGE_BACKEND=sqlite")

    database = Path(args.database)
    has_ledger = _has_migration_ledger(database)
    if not has_ledger:
        if _has_external_operation_tables(database):
            parser.error(
                "Unversioned ExternalOperation tables already exist; migration history is unknown"
            )
        if not args.initialize_legacy_app_schema or not args.confirm_unversioned_baseline:
            parser.error(
                "An unversioned database requires both "
                "--initialize-legacy-app-schema and --confirm-unversioned-baseline"
            )
        os.environ["STORAGE_BACKEND"] = "sqlite"
        os.environ["SQLITE_DB_PATH"] = str(database)
        from storage import init_db
        from commercial_storage import init_commercial_db

        init_db()
        init_commercial_db()
        version = apply_sqlite_migrations(
            database,
            allow_unversioned_baseline=True,
        )
    else:
        if args.initialize_legacy_app_schema or args.confirm_unversioned_baseline:
            parser.error(
                "Bootstrap confirmation flags are only valid for an unversioned database"
            )
        version = apply_sqlite_migrations(database)

    print(f"SQLite schema is ready at version {version}")


if __name__ == "__main__":
    main()
