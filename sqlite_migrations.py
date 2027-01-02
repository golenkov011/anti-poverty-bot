"""Read-only, fail-closed readiness checks for the supported SQLite schema."""

import hashlib
import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


SUPPORTED_SCHEMA_VERSION = 7
_KEY_PATTERN = re.compile(r"\d{8}_\d{3}_[a-z0-9_]+\Z")
_REQUIRED_LEDGER_COLUMNS = {"migration_key", "checksum", "applied_at", "schema_version"}
_REQUIRED_EXTERNAL_OPERATION_TABLES = {
    "external_operations",
    "external_operation_identity_aliases",
    "external_operation_audit_events",
    "external_operation_notifications",
    "user_authorization_fences",
}
_REQUIRED_PAYMENT_RECOVERY_COLUMNS = {
    "charge_id", "user_id", "admin_id", "auto_renew", "created_at", "status",
    "evidence_source", "provider_bot_identity", "provider_update_id",
}
_REQUIRED_REVISION_COLUMNS = {
    "user_reminders": ("schedule_revision",),
    "task_reminders": ("schedule_revision",),
    "action_tasks": ("task_revision",),
}


class SQLiteSchemaReadinessError(RuntimeError):
    """The configured database is not at the exact supported schema revision."""


def _load_verified_manifest(manifest_path):
    path = Path(manifest_path)
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SQLiteSchemaReadinessError("SQLite migration manifest is unavailable or invalid") from exc

    if not isinstance(manifest, dict):
        raise SQLiteSchemaReadinessError("SQLite migration manifest root must be an object")

    if (
        manifest.get("format_version") != 1
        or manifest.get("backend") != "sqlite"
        or manifest.get("canonical_migration_key_format") != "YYYYMMDD_NNN_short_slug"
    ):
        raise SQLiteSchemaReadinessError("SQLite migration manifest contract is unsupported")

    entries = manifest.get("migrations")
    if not isinstance(entries, list) or not entries:
        raise SQLiteSchemaReadinessError("SQLite migration manifest has no migration chain")

    current_version = 0
    keys = set()
    expected_receipts = []
    for entry in entries:
        try:
            key = entry["migration_key"]
            filename = entry["file"]
            predecessor = entry["predecessor_schema_version"]
            version = entry["schema_version"]
            expected_digest = entry["sha256"]
        except (KeyError, TypeError) as exc:
            raise SQLiteSchemaReadinessError("SQLite migration manifest entry is incomplete") from exc

        if (
            not isinstance(key, str)
            or not _KEY_PATTERN.fullmatch(key)
            or key in keys
            or type(predecessor) is not int
            or type(version) is not int
            or predecessor != current_version
            or version != current_version + 1
            or not isinstance(filename, str)
            or Path(filename).name != filename
            or not isinstance(expected_digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", expected_digest)
        ):
            raise SQLiteSchemaReadinessError("SQLite migration manifest chain is invalid")

        artifact_path = path.parent / filename
        try:
            actual_digest = hashlib.sha256(artifact_path.read_bytes()).hexdigest()
        except OSError as exc:
            raise SQLiteSchemaReadinessError(
                f"SQLite migration artifact is unavailable: {filename}"
            ) from exc
        if actual_digest != expected_digest:
            raise SQLiteSchemaReadinessError(
                f"SQLite migration artifact checksum mismatch: {filename}"
            )

        keys.add(key)
        current_version = version
        expected_receipts.append((key, expected_digest, version))

    if current_version != SUPPORTED_SCHEMA_VERSION:
        raise SQLiteSchemaReadinessError("SQLite schema version is unsupported")

    return expected_receipts


def check_sqlite_schema_readiness(database_path, manifest_path=None):
    """Verify the exact SQLite migration history and revision columns without writes."""
    manifest_path = (
        Path(manifest_path)
        if manifest_path is not None
        else Path(__file__).resolve().parent / "migrations" / "sqlite_manifest.json"
    )
    expected_receipts = _load_verified_manifest(manifest_path)

    database = Path(database_path)
    if not database.is_file():
        raise SQLiteSchemaReadinessError("SQLite database file is missing")

    connection = None
    try:
        connection = sqlite3.connect(
            database.resolve().as_uri() + "?mode=ro",
            uri=True,
            timeout=2.0,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")

        ledger_exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
        ).fetchone()
        if ledger_exists is None:
            raise SQLiteSchemaReadinessError("SQLite migration ledger is missing")

        ledger_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(schema_migrations)")
        }
        if not _REQUIRED_LEDGER_COLUMNS.issubset(ledger_columns):
            raise SQLiteSchemaReadinessError("SQLite migration ledger structure is unsupported")

        present_tables = _table_names(connection)
        missing_external_tables = _REQUIRED_EXTERNAL_OPERATION_TABLES - present_tables
        if missing_external_tables:
            missing = ", ".join(sorted(missing_external_tables))
            raise SQLiteSchemaReadinessError(
                f"Required ExternalOperation schema tables are missing: {missing}"
            )

        if "payment_recovery_confirmations" not in present_tables:
            raise SQLiteSchemaReadinessError("Payment recovery confirmation table is missing")
        recovery_columns = {
            row["name"] for row in connection.execute(
                "PRAGMA table_info(payment_recovery_confirmations)"
            )
        }
        if not _REQUIRED_PAYMENT_RECOVERY_COLUMNS.issubset(recovery_columns):
            raise SQLiteSchemaReadinessError("Payment recovery evidence provenance columns are incomplete")
        invalid_recovery_evidence = connection.execute(
            "SELECT 1 FROM payment_recovery_confirmations WHERE "
            "(status='pending' AND (evidence_source IS NOT NULL "
            "OR provider_bot_identity IS NOT NULL OR provider_update_id IS NOT NULL)) "
            "OR (evidence_source IS NULL AND (provider_bot_identity IS NOT NULL "
            "OR provider_update_id IS NOT NULL)) "
            "OR (evidence_source IS NOT NULL AND evidence_source NOT IN "
            "('provider_receipt','operator_attestation')) "
            "OR (evidence_source='operator_attestation' AND "
            "(provider_bot_identity IS NOT NULL OR provider_update_id IS NOT NULL)) "
            "OR (evidence_source='provider_receipt' AND "
            "(provider_bot_identity IS NULL OR length(trim(provider_bot_identity)) NOT BETWEEN 1 AND 80 "
            "OR provider_update_id IS NULL OR provider_update_id < 0)) LIMIT 1"
        ).fetchone()
        if invalid_recovery_evidence is not None:
            raise SQLiteSchemaReadinessError("Payment recovery evidence provenance data is invalid")
        recovery_triggers = {
            row["name"] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger' "
                "AND tbl_name='payment_recovery_confirmations'"
            )
        }
        required_recovery_triggers = {
            "trg_payment_recovery_confirmation_evidence_insert",
            "trg_payment_recovery_confirmation_evidence_update",
        }
        if not required_recovery_triggers.issubset(recovery_triggers):
            raise SQLiteSchemaReadinessError("Payment recovery evidence provenance triggers are incomplete")

        required_subscription_tables = {
            "telegram_subscription_update_inbox",
            "telegram_subscription_update_conflicts",
        }
        missing_subscription_tables = required_subscription_tables - present_tables
        if missing_subscription_tables:
            missing = ", ".join(sorted(missing_subscription_tables))
            raise SQLiteSchemaReadinessError(
                f"Telegram subscription-update schema tables are missing: {missing}"
            )

        inbox_columns = {
            row["name"] for row in connection.execute(
                "PRAGMA table_info(telegram_subscription_update_inbox)"
            )
        }
        required_inbox_columns = {
            "bot_identity", "update_id", "user_id", "payload_digest",
            "digest_algorithm_version", "digest_key_version", "state", "received_at",
            "status", "chain_initial_charge_id", "sequence_epoch", "failure_reason",
            "processed_at", "cancellation_reconciliation_status",
            "cancellation_reconciliation_reason",
        }
        if inbox_columns != required_inbox_columns:
            raise SQLiteSchemaReadinessError(
                "Telegram subscription-update inbox columns are incomplete or incompatible"
            )

        conflict_columns = {
            row["name"] for row in connection.execute(
                "PRAGMA table_info(telegram_subscription_update_conflicts)"
            )
        }
        required_conflict_columns = {
            "bot_identity", "update_id", "user_id", "incoming_fingerprint", "received_at",
        }
        if conflict_columns != required_conflict_columns:
            raise SQLiteSchemaReadinessError(
                "Telegram subscription-update conflict columns are incomplete or incompatible"
            )

        required_subscription_indexes = {
            "idx_telegram_subscription_update_inbox_user_status_received_update":
                ("telegram_subscription_update_inbox", ("user_id", "status", "received_at", "update_id")),
            "idx_telegram_subscription_update_inbox_bot_user_received_update":
                ("telegram_subscription_update_inbox", ("bot_identity", "user_id", "received_at", "update_id")),
            "idx_telegram_subscription_update_conflicts_bot_user_update":
                ("telegram_subscription_update_conflicts", ("bot_identity", "user_id", "update_id")),
        }
        for index_name, (table_name, expected_columns) in required_subscription_indexes.items():
            index_owner = connection.execute(
                "SELECT tbl_name FROM sqlite_master WHERE type='index' AND name=?",
                (index_name,),
            ).fetchone()
            index_rows = connection.execute(
                f"PRAGMA index_info({index_name})"
            ).fetchall()
            index_list = connection.execute(
                f"PRAGMA index_list({table_name})"
            ).fetchall()
            index_definition = next(
                (row for row in index_list if row["name"] == index_name), None
            )
            actual_columns = tuple(row["name"] for row in index_rows)
            if (
                index_owner is None
                or index_owner["tbl_name"] != table_name
                or index_definition is None
                or index_definition["unique"] != 0
                or index_definition["partial"] != 0
                or actual_columns != expected_columns
            ):
                raise SQLiteSchemaReadinessError(
                    f"Telegram subscription-update index is missing or incompatible: {index_name}"
                )

        reconciliation_index_name = "idx_telegram_subscription_update_canceled_reconciliation_pending"
        reconciliation_index_owner = connection.execute(
            "SELECT tbl_name,sql FROM sqlite_master WHERE type='index' AND name=?",
            (reconciliation_index_name,),
        ).fetchone()
        reconciliation_index_columns = tuple(
            row["name"] for row in connection.execute(
                f"PRAGMA index_info({reconciliation_index_name})"
            )
        )
        reconciliation_index_definition = next(
            (row for row in connection.execute(
                "PRAGMA index_list(telegram_subscription_update_inbox)"
            ) if row["name"] == reconciliation_index_name),
            None,
        )
        reconciliation_index_sql = " ".join(
            (reconciliation_index_owner["sql"] or "").casefold().split()
        ) if reconciliation_index_owner else ""
        if (
            reconciliation_index_owner is None
            or reconciliation_index_owner["tbl_name"] != "telegram_subscription_update_inbox"
            or reconciliation_index_definition is None
            or reconciliation_index_definition["unique"] != 0
            or reconciliation_index_definition["partial"] != 1
            or reconciliation_index_columns != (
                "received_at", "user_id", "bot_identity", "update_id"
            )
            or "where status='processed' and state='canceled' "
               "and cancellation_reconciliation_status='pending'" not in reconciliation_index_sql
        ):
            raise SQLiteSchemaReadinessError(
                "Telegram canceled-reconciliation index is missing or incompatible"
            )

        inbox_schema_row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' "
            "AND name='telegram_subscription_update_inbox'"
        ).fetchone()
        conflict_schema_row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' "
            "AND name='telegram_subscription_update_conflicts'"
        ).fetchone()
        inbox_sql = " ".join((inbox_schema_row["sql"] or "").casefold().split())
        conflict_sql = " ".join((conflict_schema_row["sql"] or "").casefold().split())
        inbox_contract = (
            "primary key (bot_identity, update_id)",
            "length(trim(bot_identity)) between 1 and 80",
            "typeof(update_id) = 'integer' and update_id >= 0",
            "typeof(user_id) = 'integer' and user_id > 0",
            "payload_digest not glob '*[^0-9a-f]*'",
            "digest_algorithm_version = 'hmac-sha256-v1'",
            "length(trim(digest_key_version)) between 1 and 80",
            "state in ('active', 'canceled', 'failed')",
            "status in ('received', 'processed', 'needs_review')",
            "status = 'processed' and processed_at is not null",
            "cancellation_reconciliation_status in ( 'not_applicable', 'pending', 'completed', 'needs_review'",
            "cancellation_reconciliation_reason is null or cancellation_reconciliation_reason in",
            "length(trim(received_at)) > 0",
        )
        conflict_contract = (
            "primary key (bot_identity, update_id, incoming_fingerprint)",
            "length(trim(bot_identity)) between 1 and 80",
            "typeof(update_id) = 'integer' and update_id >= 0",
            "typeof(user_id) = 'integer' and user_id > 0",
            "incoming_fingerprint not glob '*[^0-9a-f]*'",
            "length(trim(received_at)) > 0",
        )
        if (
            any(token not in inbox_sql for token in inbox_contract)
            or any(token not in conflict_sql for token in conflict_contract)
        ):
            raise SQLiteSchemaReadinessError(
                "Telegram subscription-update schema constraints are incompatible"
            )

        invalid_subscription_data = connection.execute(
            "SELECT 1 FROM telegram_subscription_update_inbox WHERE "
            "length(trim(bot_identity)) NOT BETWEEN 1 AND 80 "
            "OR typeof(update_id) != 'integer' OR update_id < 0 "
            "OR typeof(user_id) != 'integer' OR user_id <= 0 "
            "OR length(payload_digest) != 64 OR payload_digest GLOB '*[^0-9a-f]*' "
            "OR digest_algorithm_version != 'hmac-sha256-v1' "
            "OR length(trim(digest_key_version)) NOT BETWEEN 1 AND 80 "
            "OR state NOT IN ('active','canceled','failed') "
            "OR status NOT IN ('received','processed','needs_review') "
            "OR (status='received' AND processed_at IS NOT NULL) "
            "OR (status='processed' AND processed_at IS NULL) "
            "OR cancellation_reconciliation_status NOT IN "
            "('not_applicable','pending','completed','needs_review') "
            "OR (cancellation_reconciliation_status != 'not_applicable' "
            "AND (status != 'processed' OR state != 'canceled')) "
            "OR (status='processed' AND state='canceled' "
            "AND cancellation_reconciliation_status='not_applicable') "
            "OR (cancellation_reconciliation_status='needs_review' "
            "AND cancellation_reconciliation_reason IS NULL) "
            "OR (cancellation_reconciliation_status!='needs_review' "
            "AND cancellation_reconciliation_reason IS NOT NULL) "
            "OR (cancellation_reconciliation_reason IS NOT NULL AND "
            "cancellation_reconciliation_reason NOT IN "
            "('receipt_mismatch','receipt_not_processed_canceled',"
            "'receipt_missing_chain_sequence','receipt_hmac_key_unavailable',"
            "'chain_mismatch','earlier_receipt_key_unavailable',"
            "'earlier_receipt_pending','local_cancellation_not_confirmed',"
            "'no_matching_cancellation_operation','operation_identity_mismatch',"
            "'operation_not_reconcilable','identity_alias_conflict')) "
            "OR (sequence_epoch IS NOT NULL AND "
            "(typeof(sequence_epoch) != 'integer' OR sequence_epoch <= 0)) "
            "LIMIT 1"
        ).fetchone()
        if invalid_subscription_data is not None:
            raise SQLiteSchemaReadinessError(
                "Telegram subscription-update inbox data is invalid"
            )
        invalid_subscription_conflicts = connection.execute(
            "SELECT 1 FROM telegram_subscription_update_conflicts WHERE "
            "length(trim(bot_identity)) NOT BETWEEN 1 AND 80 "
            "OR typeof(update_id) != 'integer' OR update_id < 0 "
            "OR typeof(user_id) != 'integer' OR user_id <= 0 "
            "OR length(incoming_fingerprint) != 64 "
            "OR incoming_fingerprint GLOB '*[^0-9a-f]*' "
            "LIMIT 1"
        ).fetchone()
        if invalid_subscription_conflicts is not None:
            raise SQLiteSchemaReadinessError(
                "Telegram subscription-update conflict data is invalid"
            )

        actual_receipts = [
            (row["migration_key"], row["checksum"], row["schema_version"], row["applied_at"])
            for row in connection.execute(
                "SELECT migration_key,checksum,schema_version,applied_at "
                "FROM schema_migrations ORDER BY schema_version"
            )
        ]
        expected_with_time = [(key, digest, version) for key, digest, version in expected_receipts]
        actual_without_time = [(key, digest, version) for key, digest, version, _ in actual_receipts]
        if (
            actual_without_time != expected_with_time
            or any(not isinstance(applied_at, str) or not applied_at.strip()
                   for _, _, _, applied_at in actual_receipts)
        ):
            raise SQLiteSchemaReadinessError("SQLite migration history is unknown or conflicting")

        reminder_columns = {
            row["name"]: row
            for row in connection.execute("PRAGMA table_info(reminder_deliveries)")
        }
        required_reminder_columns = {
            "occurrence_id", "delivery_key", "source_kind", "source_id", "user_id",
            "scheduled_at", "schedule_revision", "task_revision",
            "external_operation_id", "occurrence_state", "created_at", "updated_at",
        }
        if not required_reminder_columns.issubset(reminder_columns):
            raise SQLiteSchemaReadinessError("Reminder occurrence table structure is unsupported")
        reminder_indexes = {
            row["name"] for row in connection.execute("PRAGMA index_list(reminder_deliveries)")
        }
        required_reminder_indexes = {
            "idx_reminder_deliveries_due_state_scheduled_occurrence",
            "idx_reminder_deliveries_user_source_revision",
        }
        if not required_reminder_indexes.issubset(reminder_indexes):
            raise SQLiteSchemaReadinessError("Reminder occurrence indexes are incomplete")
        reminder_foreign_keys = list(connection.execute("PRAGMA foreign_key_list(reminder_deliveries)"))
        if not any(
            row["table"] == "external_operations"
            and row["from"] == "external_operation_id"
            and row["to"] == "operation_id"
            and row["on_delete"].upper() == "RESTRICT"
            for row in reminder_foreign_keys
        ):
            raise SQLiteSchemaReadinessError("Reminder occurrence ExternalOperation foreign key is missing")
        reminder_trigger = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='trigger' "
            "AND name='trg_reminder_deliveries_identity_immutable_before_update'"
        ).fetchone()
        if reminder_trigger is None:
            raise SQLiteSchemaReadinessError("Reminder occurrence identity trigger is missing")
        operation_schema = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='external_operations'"
        ).fetchone()
        operation_sql = (operation_schema["sql"] or "").casefold() if operation_schema else ""
        if (
            "telegram_reminder_send" not in operation_sql
            or "generation_id is null" not in operation_sql
        ):
            raise SQLiteSchemaReadinessError("Reminder ExternalOperation scope constraint is missing")
        ai_domain_contract = (
            "('product', 'payment', 'operational', 'ai')",
            "domain <> 'ai'",
            "operation_type = 'ai_message_response'",
            "provider = 'telegram'",
            "external_reference_hash is null",
            "reference_algorithm_version is null",
            "reference_key_version is null",
        )
        if any(token not in operation_sql for token in ai_domain_contract):
            raise SQLiteSchemaReadinessError("AI ExternalOperation schema constraints are missing")
        for table_name in (
            "external_operation_identity_aliases",
            "external_operation_audit_events",
        ):
            schema_row = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                (table_name,),
            ).fetchone()
            table_sql = " ".join((schema_row["sql"] or "").casefold().split()) if schema_row else ""
            if "('product', 'payment', 'operational', 'ai')" not in table_sql:
                raise SQLiteSchemaReadinessError(
                    f"AI ExternalOperation domain is missing from {table_name}"
                )
        invalid_ai_operations = connection.execute(
            "SELECT 1 FROM external_operations WHERE domain='ai' AND ("
            "operation_type!='ai_message_response' OR provider!='telegram' "
            "OR generation_id IS NOT NULL OR external_reference_hash IS NOT NULL "
            "OR reference_algorithm_version IS NOT NULL OR reference_key_version IS NOT NULL"
            ") LIMIT 1"
        ).fetchone()
        if invalid_ai_operations is not None:
            raise SQLiteSchemaReadinessError("AI ExternalOperation data is invalid")

        for table_name, required_columns in _REQUIRED_REVISION_COLUMNS.items():
            table_columns = {
                row["name"]: row
                for row in connection.execute(f"PRAGMA table_info({table_name})")
            }
            if not table_columns:
                raise SQLiteSchemaReadinessError(f"Required SQLite table is missing: {table_name}")
            for column_name in required_columns:
                column = table_columns.get(column_name)
                if column is None:
                    raise SQLiteSchemaReadinessError(
                        f"Required revision column is missing: {table_name}.{column_name}"
                    )
                default_value = str(column["dflt_value"]).strip("() ") if column["dflt_value"] is not None else None
                if (
                    str(column["type"]).upper() != "INTEGER"
                    or column["notnull"] != 1
                    or default_value != "1"
                ):
                    raise SQLiteSchemaReadinessError(
                        f"Revision column contract is unsupported: {table_name}.{column_name}"
                    )
                invalid_value = connection.execute(
                    f"SELECT 1 FROM {table_name} "
                    f"WHERE typeof({column_name}) != 'integer' OR {column_name} < 1 LIMIT 1"
                ).fetchone()
                if invalid_value is not None:
                    raise SQLiteSchemaReadinessError(
                        f"Revision data is invalid: {table_name}.{column_name}"
                    )

        return SUPPORTED_SCHEMA_VERSION
    except SQLiteSchemaReadinessError:
        raise
    except sqlite3.Error as exc:
        raise SQLiteSchemaReadinessError("SQLite schema readiness check failed") from exc
    finally:
        if connection is not None:
            connection.close()


def check_storage_readiness():
    """Check the configured backend without initializing or modifying its schema."""
    backend = os.getenv("STORAGE_BACKEND", "sqlite").strip().casefold()
    if backend != "sqlite":
        raise SQLiteSchemaReadinessError(
            f"Read-only schema readiness is not implemented for backend: {backend}"
        )
    database_path = os.getenv("SQLITE_DB_PATH", "users_data.db").strip() or "users_data.db"
    return check_sqlite_schema_readiness(database_path)



def _execute_sql_artifact(connection, sql_text):
    """Execute complete SQLite statements without executescript's implicit commit."""
    pending = ""
    for line in sql_text.splitlines(keepends=True):
        pending += line
        if sqlite3.complete_statement(pending):
            statement = pending.strip()
            if statement:
                connection.execute(statement)
            pending = ""

    if pending.strip():
        raise SQLiteSchemaReadinessError("SQLite migration artifact contains an incomplete statement")


def _table_names(connection):
    return {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }


def _apply_one_migration(connection, entry, artifact_path):
    try:
        sql_text = artifact_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise SQLiteSchemaReadinessError(
            f"SQLite migration artifact cannot be read: {artifact_path.name}"
        ) from exc

    _execute_sql_artifact(connection, sql_text)
    connection.execute(
        "INSERT INTO schema_migrations "
        "(migration_key,checksum,applied_at,schema_version) VALUES (?,?,?,?)",
        (
            entry["migration_key"],
            entry["sha256"],
            datetime.now(timezone.utc).isoformat(),
            entry["schema_version"],
        ),
    )


def apply_sqlite_migrations(
    database_path,
    *,
    allow_unversioned_baseline=False,
    manifest_path=None,
):
    """Explicitly apply pending SQLite migrations; never called by ordinary startup.

    An unversioned database requires explicit operator confirmation before the
    0->1 baseline can be installed. Existing partial external-operation tables
    or an empty/conflicting ledger are treated as unknown history and rejected.
    All pending DDL and its immutable receipts commit in one SQLite transaction.
    """
    manifest_path = (
        Path(manifest_path)
        if manifest_path is not None
        else Path(__file__).resolve().parent / "migrations" / "sqlite_manifest.json"
    )
    expected_receipts = _load_verified_manifest(manifest_path)
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SQLiteSchemaReadinessError("SQLite migration manifest is unavailable or invalid") from exc
    entries = manifest["migrations"]

    database = Path(database_path)
    if not database.is_file():
        raise SQLiteSchemaReadinessError("SQLite database file is missing")
    if allow_unversioned_baseline is not True and allow_unversioned_baseline is not False:
        raise SQLiteSchemaReadinessError("Baseline confirmation must be an explicit boolean")

    required_application_tables = {
        "user_reminders", "task_reminders", "action_tasks",
        "payment_recovery_confirmations",
    }
    external_operation_tables = {
        "external_operations",
        "external_operation_identity_aliases",
        "external_operation_audit_events",
        "external_operation_notifications",
        "user_authorization_fences",
    }

    connection = None
    try:
        connection = sqlite3.connect(database, timeout=5.0)
        connection.row_factory = sqlite3.Row
        # The v3 parent-table rebuild must run with FK enforcement disabled.
        # This PRAGMA is effective only before BEGIN; integrity is checked before COMMIT.
        connection.execute("PRAGMA foreign_keys=OFF")
        if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 0:
            raise SQLiteSchemaReadinessError("SQLite foreign-key enforcement cannot be suspended for migration")

        connection.execute("BEGIN IMMEDIATE")
        try:
            present_tables = _table_names(connection)
            missing_application_tables = required_application_tables - present_tables
            if missing_application_tables:
                missing = ", ".join(sorted(missing_application_tables))
                raise SQLiteSchemaReadinessError(
                    f"Required application tables must be bootstrapped first: {missing}"
                )

            ledger_exists = "schema_migrations" in present_tables
            if not ledger_exists:
                if not allow_unversioned_baseline:
                    raise SQLiteSchemaReadinessError(
                        "Unversioned SQLite database requires explicit baseline confirmation"
                    )
                partial_tables = external_operation_tables & present_tables
                if partial_tables:
                    raise SQLiteSchemaReadinessError(
                        "Unversioned external-operation schema is partial or has unknown history"
                    )
                applied_count = 0
            else:
                missing_external_tables = _REQUIRED_EXTERNAL_OPERATION_TABLES - present_tables
                if missing_external_tables:
                    missing = ", ".join(sorted(missing_external_tables))
                    raise SQLiteSchemaReadinessError(
                        f"Required ExternalOperation schema tables are missing: {missing}"
                    )

                ledger_columns = {
                    row["name"] for row in connection.execute("PRAGMA table_info(schema_migrations)")
                }
                if not _REQUIRED_LEDGER_COLUMNS.issubset(ledger_columns):
                    raise SQLiteSchemaReadinessError("SQLite migration ledger structure is unsupported")

                actual = [
                    (row["migration_key"], row["checksum"], row["schema_version"], row["applied_at"])
                    for row in connection.execute(
                        "SELECT migration_key,checksum,schema_version,applied_at "
                        "FROM schema_migrations ORDER BY schema_version"
                    )
                ]
                actual_without_time = [(key, digest, version) for key, digest, version, _ in actual]
                expected_prefix = expected_receipts[:len(actual)]
                if (
                    not actual
                    or len(actual) > len(expected_receipts)
                    or actual_without_time != expected_prefix
                    or any(not isinstance(applied_at, str) or not applied_at.strip()
                           for _, _, _, applied_at in actual)
                ):
                    raise SQLiteSchemaReadinessError(
                        "SQLite migration history is unknown or conflicting"
                    )
                applied_count = len(actual)

            for entry in entries[applied_count:]:
                _apply_one_migration(
                    connection,
                    entry,
                    manifest_path.parent / entry["file"],
                )
            violations = connection.execute("PRAGMA foreign_key_check").fetchall()
            if violations:
                raise SQLiteSchemaReadinessError("SQLite migration would leave foreign-key violations")
            connection.commit()
        except Exception:
            connection.rollback()
            raise

        connection.execute("PRAGMA foreign_keys=ON")
        if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise SQLiteSchemaReadinessError("SQLite foreign-key enforcement could not be restored")
        connection.close()
        connection = None
        return check_sqlite_schema_readiness(database, manifest_path)
    except SQLiteSchemaReadinessError:
        raise
    except (OSError, sqlite3.Error) as exc:
        raise SQLiteSchemaReadinessError("Explicit SQLite migration failed") from exc
    finally:
        if connection is not None:
            connection.close()
