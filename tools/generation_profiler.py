"""Read-only schema inventory for Generation Foundation.

This module has no application imports and never initializes or migrates an app DB.
Callers must supply an already read-only SQLite connection or PostgreSQL transaction.
No row payloads or user identifiers are selected.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any, Mapping

REPORT_VERSION = "1"
ALLOWED_CLASSES = {
    "PRODUCT",
    "CONSENT_EVIDENCE",
    "PAYMENT",
    "OPERATIONAL",
    "UNKNOWN",
}


class ProfilerSafetyError(RuntimeError):
    """Raised when the supplied connection is not demonstrably read-only."""


def open_sqlite_readonly(path: str | Path, *, allowed_root: str | Path) -> sqlite3.Connection:
    """Open an existing SQLite file read-only, constrained to an explicit test root."""
    db_path = Path(path).expanduser().resolve(strict=True)
    root = Path(allowed_root).expanduser().resolve(strict=True)
    if not db_path.is_file() or not db_path.is_relative_to(root):
        raise ProfilerSafetyError("SQLite source is outside the explicitly allowed root")
    uri = db_path.as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    if conn.execute("PRAGMA query_only").fetchone()[0] != 1:
        conn.close()
        raise ProfilerSafetyError("SQLite query_only mode could not be enabled")
    return conn


def _classification(name: str, manifest: Mapping[str, Any]) -> str:
    entry = manifest.get(name)
    if not isinstance(entry, Mapping):
        return "UNKNOWN"
    value = entry.get("classification", "UNKNOWN")
    return value if value in ALLOWED_CLASSES else "UNKNOWN"


def _canonical_digest(report: Mapping[str, Any]) -> str:
    # Exclude wall-clock timestamps: the digest describes schema facts, not run time.
    stable = {
        key: value
        for key, value in report.items()
        if key not in {"started_at", "finished_at", "report_id", "digest"}
    }
    encoded = json.dumps(
        stable, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def profile_sqlite(
    conn: sqlite3.Connection,
    *,
    source_label: str,
    manifest: Mapping[str, Any],
) -> dict[str, Any]:
    """Collect schema-only metadata from a query-only SQLite connection."""
    if conn.execute("PRAGMA query_only").fetchone()[0] != 1:
        raise ProfilerSafetyError("SQLite connection must have PRAGMA query_only=ON")

    objects = conn.execute(
        "SELECT type, name, tbl_name FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite_%' AND type IN ('table','view','trigger') "
        "ORDER BY type, name"
    ).fetchall()
    tables: dict[str, Any] = {}
    views = []
    triggers = []
    for obj in objects:
        kind, name, table_name = obj["type"], obj["name"], obj["tbl_name"]
        if kind == "view":
            views.append({"name": name})
            continue
        if kind == "trigger":
            triggers.append({"name": name, "table": table_name})
            continue
        columns = conn.execute(f'PRAGMA table_info("{name.replace(chr(34), chr(34)*2)}")').fetchall()
        indexes = conn.execute(f'PRAGMA index_list("{name.replace(chr(34), chr(34)*2)}")').fetchall()
        foreign_keys = conn.execute(f'PRAGMA foreign_key_list("{name.replace(chr(34), chr(34)*2)}")').fetchall()
        column_names = [row["name"] for row in columns]
        expected = manifest.get(name, {})
        expected_columns = expected.get("expected_columns") if isinstance(expected, Mapping) else None
        column_mismatch = (
            sorted(column_names) != sorted(expected_columns)
            if expected_columns is not None else False
        )
        tables[name] = {
            "classification": _classification(name, manifest),
            "columns": [
                {
                    "name": row["name"],
                    "declared_type": row["type"],
                    "not_null": bool(row["notnull"]),
                    "primary_key_order": int(row["pk"]),
                    "default_present": row["dflt_value"] is not None,
                }
                for row in columns
            ],
            "primary_key": [
                row["name"] for row in sorted(columns, key=lambda item: item["pk"])
                if row["pk"]
            ],
            "indexes": [
                {
                    "name": row["name"],
                    "unique": bool(row["unique"]),
                    "origin": row["origin"],
                    "partial": bool(row["partial"]),
                }
                for row in indexes
            ],
            "foreign_keys": [
                {
                    "from": row["from"],
                    "to_table": row["table"],
                    "to": row["to"],
                    "on_update": row["on_update"],
                    "on_delete": row["on_delete"],
                }
                for row in foreign_keys
            ],
            "column_manifest_mismatch": column_mismatch,
        }

    expected_names = set(manifest)
    actual_names = set(tables)
    unknown = sorted(name for name in actual_names if _classification(name, manifest) == "UNKNOWN")
    missing = sorted(expected_names - actual_names)
    mismatches = sorted(
        name for name, info in tables.items() if info["column_manifest_mismatch"]
    )
    status = "INCOMPLETE" if unknown or missing or mismatches else "COMPLETE"
    report = {
        "report_version": REPORT_VERSION,
        "source_label": source_label,
        "backend": "sqlite",
        "mode": "schema-only",
        "status": status,
        "tables": tables,
        "views": views,
        "triggers": triggers,
        "unknown_tables": unknown,
        "missing_manifest_tables": missing,
        "column_mismatches": mismatches,
    }
    report["digest"] = _canonical_digest(report)
    return report


def profile_postgres(
    conn: Any,
    *,
    source_label: str,
    manifest: Mapping[str, Any],
    schema: str = "public",
) -> dict[str, Any]:
    """Collect PostgreSQL catalog metadata inside a read-only transaction."""
    read_only = conn.execute("SHOW transaction_read_only").fetchone()[0]
    if str(read_only).lower() not in {"on", "true", "1"}:
        raise ProfilerSafetyError("PostgreSQL transaction must be READ ONLY")

    table_rows = conn.execute(
        "SELECT c.relname, c.relkind FROM pg_class c "
        "JOIN pg_namespace n ON n.oid=c.relnamespace "
        "WHERE n.nspname=%s AND c.relkind IN ('r','p','v','m','f') "
        "ORDER BY c.relname",
        (schema,),
    ).fetchall()
    tables: dict[str, Any] = {}
    views = []
    for table_row in table_rows:
        name, relkind = table_row[0], table_row[1]
        if relkind in {"v", "m"}:
            views.append({"name": name, "kind": "view" if relkind == "v" else "materialized_view"})
            continue
        columns = conn.execute(
            "SELECT a.attname, format_type(a.atttypid,a.atttypmod), a.attnotnull, "
            "pg_get_expr(d.adbin,d.adrelid) IS NOT NULL "
            "FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid "
            "JOIN pg_namespace n ON n.oid=c.relnamespace "
            "LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum "
            "WHERE n.nspname=%s AND c.relname=%s AND a.attnum>0 AND NOT a.attisdropped "
            "ORDER BY a.attnum",
            (schema, name),
        ).fetchall()
        constraints = conn.execute(
            "SELECT conname, contype, pg_get_constraintdef(con.oid, true) FROM pg_constraint con "
            "JOIN pg_class c ON c.oid=con.conrelid "
            "JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname=%s AND c.relname=%s ORDER BY conname",
            (schema, name),
        ).fetchall()
        indexes = conn.execute(
            "SELECT index_class.relname, i.indisunique, i.indisprimary, "
            "(i.indpred IS NOT NULL) "
            "FROM pg_index i JOIN pg_class table_class ON table_class.oid=i.indrelid "
            "JOIN pg_namespace n ON n.oid=table_class.relnamespace "
            "JOIN pg_class index_class ON index_class.oid=i.indexrelid "
            "WHERE n.nspname=%s AND table_class.relname=%s ORDER BY index_class.relname",
            (schema, name),
        ).fetchall()
        triggers = conn.execute(
            "SELECT tgname FROM pg_trigger t "
            "JOIN pg_class c ON c.oid=t.tgrelid "
            "JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname=%s AND c.relname=%s AND NOT t.tgisinternal "
            "ORDER BY tgname",
            (schema, name),
        ).fetchall()
        column_names = [row[0] for row in columns]
        expected = manifest.get(name, {})
        expected_columns = expected.get("expected_columns") if isinstance(expected, Mapping) else None
        mismatch = sorted(column_names) != sorted(expected_columns) if expected_columns is not None else False
        tables[name] = {
            "classification": _classification(name, manifest),
            "columns": [
                {
                    "name": row[0],
                    "declared_type": row[1],
                    "not_null": bool(row[2]),
                    "default_present": bool(row[3]),
                }
                for row in columns
            ],
            "constraints": [{"name": row[0], "type": row[1], "definition": row[2]} for row in constraints],
            "indexes": [
                {"name": row[0], "unique": bool(row[1]), "primary": bool(row[2]), "partial": bool(row[3])}
                for row in indexes
            ],
            "triggers": [row[0] for row in triggers],
            "column_manifest_mismatch": mismatch,
        }

    expected_names = set(manifest)
    actual_names = set(tables)
    unknown = sorted(name for name in actual_names if _classification(name, manifest) == "UNKNOWN")
    missing = sorted(expected_names - actual_names)
    mismatches = sorted(name for name, info in tables.items() if info["column_manifest_mismatch"])
    report = {
        "report_version": REPORT_VERSION,
        "source_label": source_label,
        "backend": "postgres",
        "schema": schema,
        "mode": "schema-only",
        "status": "INCOMPLETE" if unknown or missing or mismatches else "COMPLETE",
        "tables": tables,
        "views": views,
        "unknown_tables": unknown,
        "missing_manifest_tables": missing,
        "column_mismatches": mismatches,
    }
    report["digest"] = _canonical_digest(report)
    return report
