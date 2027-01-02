"""Read-only schema inventory for Generation Foundation.

This module has no application imports and never initializes or migrates an app DB.
Callers must supply an already read-only SQLite connection or PostgreSQL transaction.
No row payloads or user identifiers are selected.
"""
from __future__ import annotations

import hashlib
import json
import re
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
                    "columns": [
                        {
                            "sequence": int(index_column["seqno"]),
                            "column_id": int(index_column["cid"]),
                            "name": index_column["name"],
                        }
                        for index_column in conn.execute(
                            f'PRAGMA index_xinfo("{row["name"].replace(chr(34), chr(34)*2)}")'
                        ).fetchall()
                        if bool(index_column["key"])
                    ],
                }
                for row in indexes
            ],
            "foreign_keys": [
                {
                    "id": int(row["id"]),
                    "sequence": int(row["seq"]),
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
            "(i.indpred IS NOT NULL), pg_get_indexdef(i.indexrelid), "
            "pg_get_expr(i.indpred, i.indrelid) "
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
                {
                    "name": row[0],
                    "unique": bool(row[1]),
                    "primary": bool(row[2]),
                    "partial": bool(row[3]),
                    "definition": row[4],
                    "predicate": row[5],
                }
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



def _logical_type(backend: str, declared_type: str | None) -> str:
    """Map backend-specific declarations to conservative cross-backend families."""
    value = (declared_type or "").strip().casefold()
    value = re.sub(r"\s*\([^)]*\)", "", value).strip()
    if backend == "sqlite":
        if "int" in value:
            return "INTEGER"
        if any(token in value for token in ("char", "clob", "text")):
            return "TEXT"
        if not value or "blob" in value:
            return "BLOB"
        if any(token in value for token in ("real", "floa", "doub")):
            return "REAL"
        return "NUMERIC"
    aliases = {
        "int2": "INTEGER", "smallint": "INTEGER",
        "int": "INTEGER", "int4": "INTEGER", "integer": "INTEGER",
        "int8": "INTEGER", "bigint": "INTEGER",
        "varchar": "TEXT", "character varying": "TEXT",
        "char": "TEXT", "character": "TEXT", "text": "TEXT", "name": "TEXT",
        "decimal": "NUMERIC", "numeric": "NUMERIC",
        "float4": "REAL", "real": "REAL", "float8": "REAL",
        "double precision": "REAL",
        "bytea": "BLOB",
        "bool": "BOOLEAN", "boolean": "BOOLEAN",
        "date": "DATE",
        "uuid": "UUID",
        "json": "JSON", "jsonb": "JSON",
        "timestamp without time zone": "TIMESTAMP",
        "timestamp with time zone": "TIMESTAMP_TZ",
        "time without time zone": "TIME",
        "time with time zone": "TIME_TZ",
    }
    return aliases.get(value, value.upper() or "UNKNOWN")


def _simple_identifier_list(value: str) -> tuple[str, ...] | None:
    parts = [part.strip() for part in value.split(",")]
    names = []
    for part in parts:
        part = part.strip('"')
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", part):
            return None
        names.append(part)
    return tuple(names)


def _postgres_index_columns(definition: str | None) -> tuple[str, ...] | None:
    if not definition:
        return None
    match = re.search(r"\((.*)\)\s*$", definition)
    if not match:
        return None
    return _simple_identifier_list(match.group(1))


def _unique_keys(table: Mapping[str, Any], backend: str) -> set[tuple[str, ...]]:
    result: set[tuple[str, ...]] = set()
    primary = tuple(table.get("primary_key", []))
    if primary:
        result.add(primary)
    if backend == "postgres":
        for constraint in table.get("constraints", []):
            if constraint.get("type") == "u":
                match = re.search(r"UNIQUE \((.*?)\)", constraint.get("definition") or "", re.IGNORECASE)
                columns = _simple_identifier_list(match.group(1)) if match else None
                if columns:
                    result.add(columns)
    for index in table.get("indexes", []):
        if not index.get("unique") or index.get("partial"):
            continue
        if backend == "sqlite":
            columns = index.get("columns", [])
            names = tuple(item.get("name") for item in columns)
            if names and all(isinstance(name, str) and name for name in names):
                result.add(names)
        else:
            names = _postgres_index_columns(index.get("definition"))
            if names:
                result.add(names)
    return result


def _postgres_fk_action(definition: str, action: str) -> str:
    match = re.search(
        rf"ON {action} (NO ACTION|RESTRICT|CASCADE|SET NULL|SET DEFAULT)",
        definition,
        flags=re.IGNORECASE,
    )
    return match.group(1).upper() if match else "NO ACTION"


def _foreign_keys(table: Mapping[str, Any], backend: str) -> tuple[set[tuple[Any, ...]], bool]:
    result: set[tuple[Any, ...]] = set()
    complete = True
    if backend == "sqlite":
        grouped: dict[int, list[Mapping[str, Any]]] = {}
        for fk in table.get("foreign_keys", []):
            grouped.setdefault(int(fk.get("id", 0)), []).append(fk)
        for rows in grouped.values():
            ordered = sorted(rows, key=lambda item: int(item.get("sequence", 0)))
            result.add((
                tuple(item.get("from") for item in ordered),
                ordered[0].get("to_table"),
                tuple(item.get("to") for item in ordered),
                ordered[0].get("on_update", "NO ACTION").upper(),
                ordered[0].get("on_delete", "NO ACTION").upper(),
            ))
    else:
        for constraint in table.get("constraints", []):
            if constraint.get("type") != "f":
                continue
            definition = constraint.get("definition") or ""
            match = re.search(
                r"FOREIGN KEY \((.*?)\) REFERENCES ([^ (]+)\((.*?)\)",
                definition,
                flags=re.IGNORECASE,
            )
            if not match:
                complete = False
                continue
            local = _simple_identifier_list(match.group(1))
            remote = _simple_identifier_list(match.group(3))
            target = match.group(2).strip('"').split(".")[-1].strip('"')
            if local is None or remote is None:
                complete = False
                continue
            result.add((
                local,
                target,
                remote,
                _postgres_fk_action(definition, "UPDATE"),
                _postgres_fk_action(definition, "DELETE"),
            ))
    return result, complete


def compare_schema_profiles(
    sqlite_report: Mapping[str, Any],
    postgres_report: Mapping[str, Any],
    *,
    table_names: list[str] | None = None,
    logical_type_overrides: Mapping[str, Mapping[str, str]] | None = None,
) -> dict[str, Any]:
    """Compare schema-only SQLite/PostgreSQL reports without reading table rows.

    Only conservative logical type families and simple identifier-based keys are
    compared. Complex expression/partial indexes and unparseable FK definitions
    are reported as review warnings rather than silently treated as equivalent.
    """
    if sqlite_report.get("backend") != "sqlite" or sqlite_report.get("mode") != "schema-only":
        raise ProfilerSafetyError("First report must be a SQLite schema-only profile")
    if postgres_report.get("backend") != "postgres" or postgres_report.get("mode") != "schema-only":
        raise ProfilerSafetyError("Second report must be a PostgreSQL schema-only profile")
    if logical_type_overrides is not None and not isinstance(logical_type_overrides, Mapping):
        raise ProfilerSafetyError("Logical type overrides must be a table-to-column mapping")
    sqlite_tables = sqlite_report.get("tables", {})
    postgres_tables = postgres_report.get("tables", {})
    selected = sorted(set(table_names) if table_names is not None else set(sqlite_tables) | set(postgres_tables))
    findings: list[dict[str, Any]] = []
    if sqlite_report.get("status") != "COMPLETE" or postgres_report.get("status") != "COMPLETE":
        findings.append({
            "table": "*",
            "code": "PROFILE_INCOMPLETE",
            "severity": "WARNING",
            "detail": "At least one source profile is incomplete; absence findings may be caused by incomplete inventory",
        })

    def add(table: str, code: str, severity: str, detail: str) -> None:
        findings.append({"table": table, "code": code, "severity": severity, "detail": detail})

    for name in selected:
        left = sqlite_tables.get(name)
        right = postgres_tables.get(name)
        if left is None or right is None:
            add(name, "TABLE_MISSING", "ERROR", "Table exists in only one backend profile")
            continue
        left_cols = {item["name"]: item for item in left.get("columns", [])}
        right_cols = {item["name"]: item for item in right.get("columns", [])}
        for col in sorted(set(left_cols) - set(right_cols)):
            add(name, "COLUMN_MISSING_POSTGRES", "ERROR", f"Column {col} is absent in PostgreSQL")
        for col in sorted(set(right_cols) - set(left_cols)):
            add(name, "COLUMN_MISSING_SQLITE", "ERROR", f"Column {col} is absent in SQLite")
        for col in sorted(set(left_cols) & set(right_cols)):
            a, b = left_cols[col], right_cols[col]
            table_overrides = (logical_type_overrides or {}).get(name, {})
            if not isinstance(table_overrides, Mapping):
                raise ProfilerSafetyError("Per-table logical type overrides must be a column mapping")
            override = table_overrides.get(col)
            if override is not None and (not isinstance(override, str) or not override.strip()):
                raise ProfilerSafetyError("Logical type overrides must be non-empty strings")
            at = override.strip().upper() if override else _logical_type("sqlite", a.get("declared_type"))
            bt = override.strip().upper() if override else _logical_type("postgres", b.get("declared_type"))
            if at != bt:
                add(name, "COLUMN_TYPE_MISMATCH", "ERROR", f"Column {col}: SQLite {at}, PostgreSQL {bt}")
            a_not_null = bool(a.get("not_null") or a.get("primary_key_order"))
            b_not_null = bool(b.get("not_null"))
            if bool(a.get("not_null")) is False and col in right.get("primary_key", []):
                b_not_null = True
            if a_not_null != b_not_null:
                add(name, "NULLABILITY_MISMATCH", "ERROR", f"Column {col} has different effective NOT NULL semantics")
            if bool(a.get("default_present")) != bool(b.get("default_present")):
                add(name, "DEFAULT_PRESENCE_MISMATCH", "WARNING", f"Column {col} differs in default presence; expressions need review")
        left_pk = tuple(left.get("primary_key", []))
        right_pk = tuple(
            _simple_identifier_list(match.group(1)) or ()
            for constraint in right.get("constraints", [])
            if constraint.get("type") == "p"
            for match in [re.search(r"PRIMARY KEY \((.*?)\)", constraint.get("definition") or "", re.IGNORECASE)]
            if match
        )
        right_pk = right_pk[0] if right_pk else ()
        if left_pk != right_pk:
            add(name, "PRIMARY_KEY_MISMATCH", "ERROR", f"SQLite PK {left_pk!r}; PostgreSQL PK {right_pk!r}")
        left_unique = _unique_keys(left, "sqlite")
        right_unique = _unique_keys(right, "postgres")
        if left_unique != right_unique:
            add(name, "UNIQUE_KEY_MISMATCH", "ERROR", f"SQLite unique keys {sorted(left_unique)!r}; PostgreSQL unique keys {sorted(right_unique)!r}")
        left_fk, left_fk_complete = _foreign_keys(left, "sqlite")
        right_fk, right_fk_complete = _foreign_keys(right, "postgres")
        complex_indexes = any(
            index.get("partial")
            or (
                backend == "sqlite"
                and any(not item.get("name") for item in index.get("columns", []))
            )
            or (
                backend == "postgres"
                and index.get("unique")
                and _postgres_index_columns(index.get("definition")) is None
            )
            for backend, table in (("sqlite", left), ("postgres", right))
            for index in table.get("indexes", [])
        )
        if complex_indexes:
            add(name, "INDEX_REVIEW_REQUIRED", "WARNING", "Partial or expression index semantics require manual review")
        if not left_fk_complete or not right_fk_complete:
            add(name, "FOREIGN_KEY_REVIEW_REQUIRED", "WARNING", "A foreign-key definition could not be normalized safely")
        elif left_fk != right_fk:
            add(name, "FOREIGN_KEY_MISMATCH", "ERROR", "SQLite and PostgreSQL foreign-key relationships differ")
    status = "MISMATCH" if any(item["severity"] == "ERROR" for item in findings) else ("REVIEW" if findings else "MATCH")
    report = {
        "report_version": REPORT_VERSION,
        "mode": "schema-compare",
        "status": status,
        "tables_compared": selected,
        "findings": findings,
    }
    report["digest"] = _canonical_digest(report)
    return report


def _quote_sqlite_identifier(value: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ProfilerSafetyError("Invalid SQLite identifier in profiler manifest")
    return '"' + value.replace('"', '""') + '"'


def _quote_postgres_identifier(value: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ProfilerSafetyError("Invalid PostgreSQL identifier in profiler manifest")
    return '"' + value.replace('"', '""') + '"'


def _aggregate_spec(entry: Mapping[str, Any]) -> dict[str, Any]:
    """Validate the explicitly allowlisted aggregate fields for one table."""
    spec = entry.get("aggregates", {})
    if not isinstance(spec, Mapping):
        raise ProfilerSafetyError("Aggregate manifest entry must be an object")
    owner = spec.get("owner_column")
    timestamps = spec.get("timestamp_columns", [])
    keys = spec.get("candidate_key_columns", [])
    if not isinstance(timestamps, (list, tuple)) or not isinstance(keys, (list, tuple)):
        raise ProfilerSafetyError("Timestamp and candidate-key columns must be lists")
    if owner is not None and (not isinstance(owner, str) or not owner):
        raise ProfilerSafetyError("Owner column must be a non-empty string")
    values = ([owner] if owner is not None else []) + list(timestamps) + list(keys)
    for value in values:
        if not isinstance(value, str) or not value:
            raise ProfilerSafetyError("Aggregate columns must be non-empty strings")
    if len(set(timestamps)) != len(timestamps) or len(set(keys)) != len(keys):
        raise ProfilerSafetyError("Aggregate column lists must not contain duplicates")
    return {
        "owner_column": owner,
        "timestamp_columns": list(timestamps),
        "candidate_key_columns": list(keys),
    }


def _timestamp_report_value(value: Any) -> Any:
    """Convert driver date/time values to deterministic JSON-safe representations."""
    if value is None or isinstance(value, (str, int, float)):
        return value
    isoformat = getattr(value, "isoformat", None)
    if callable(isoformat):
        return isoformat()
    raise ProfilerSafetyError("Unsupported timestamp value type in aggregate report")


def _aggregate_report(*, backend: str, tables: Mapping[str, Any], schema: str | None = None) -> dict[str, Any]:
    report: dict[str, Any] = {
        "report_version": REPORT_VERSION,
        "backend": backend,
        "mode": "aggregate-only",
        "tables": dict(tables),
    }
    if schema is not None:
        report["schema"] = schema
    report["digest"] = _canonical_digest(report)
    return report


def _sqlite_table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    quoted = _quote_sqlite_identifier(table)
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({quoted})").fetchall()}


def _postgres_table_columns(conn: Any, schema: str, table: str) -> set[str]:
    rows = conn.execute(
        "SELECT a.attname FROM pg_attribute a "
        "JOIN pg_class c ON c.oid=a.attrelid "
        "JOIN pg_namespace n ON n.oid=c.relnamespace "
        "WHERE n.nspname=%s AND c.relname=%s "
        "AND a.attnum>0 AND NOT a.attisdropped",
        (schema, table),
    ).fetchall()
    return {row[0] for row in rows}


def profile_sqlite_aggregates(
    conn: sqlite3.Connection,
    *,
    manifest: Mapping[str, Any],
) -> dict[str, Any]:
    """Return opt-in aggregate quality metrics; never returns row values or identifiers."""
    if conn.execute("PRAGMA query_only").fetchone()[0] != 1:
        raise ProfilerSafetyError("SQLite connection must have PRAGMA query_only=ON")
    results: dict[str, Any] = {}
    for table, entry in manifest.items():
        if not isinstance(entry, Mapping) or not isinstance(entry.get("aggregates"), Mapping):
            continue
        table_q = _quote_sqlite_identifier(table)
        available = _sqlite_table_columns(conn, table)
        spec = _aggregate_spec(entry)
        requested = ([spec["owner_column"]] if spec["owner_column"] else []) + spec["timestamp_columns"] + spec["candidate_key_columns"]
        if not set(requested).issubset(available):
            results[table] = {"status": "SCHEMA_MISMATCH", "classification": _classification(table, manifest)}
            continue
        row_count = conn.execute(f"SELECT COUNT(*) FROM {table_q}").fetchone()[0]
        metrics: dict[str, Any] = {"row_count": int(row_count)}
        owner = spec["owner_column"]
        if owner:
            owner_q = _quote_sqlite_identifier(owner)
            metrics["owner_null_rows"] = int(conn.execute(
                f"SELECT COUNT(*) FROM {table_q} WHERE {owner_q} IS NULL"
            ).fetchone()[0])
            metrics["distinct_owners"] = int(conn.execute(
                f"SELECT COUNT(DISTINCT {owner_q}) FROM {table_q}"
            ).fetchone()[0])
        if spec["candidate_key_columns"]:
            keys_q = ", ".join(_quote_sqlite_identifier(col) for col in spec["candidate_key_columns"])
            metrics["duplicate_candidate_key_groups"] = int(conn.execute(
                f"SELECT COUNT(*) FROM (SELECT 1 FROM {table_q} GROUP BY {keys_q} HAVING COUNT(*) > 1)"
            ).fetchone()[0])
        timestamp_metrics = {}
        for column in spec["timestamp_columns"]:
            col_q = _quote_sqlite_identifier(column)
            lo, hi = conn.execute(
                f"SELECT MIN({col_q}), MAX({col_q}) FROM {table_q}"
            ).fetchone()
            # Timestamp ranges are emitted only for manifest-allowlisted columns.
            timestamp_metrics[column] = {"min": _timestamp_report_value(lo), "max": _timestamp_report_value(hi)}
        if timestamp_metrics:
            metrics["timestamp_ranges"] = timestamp_metrics
        metrics["status"] = "OK"
        metrics["classification"] = _classification(table, manifest)
        results[table] = metrics
    return _aggregate_report(backend="sqlite", tables=results)


def profile_postgres_aggregates(
    conn: Any,
    *,
    manifest: Mapping[str, Any],
    schema: str = "public",
) -> dict[str, Any]:
    """Return opt-in PostgreSQL aggregate quality metrics in a read-only transaction."""
    read_only = conn.execute("SHOW transaction_read_only").fetchone()[0]
    if str(read_only).lower() not in {"on", "true", "1"}:
        raise ProfilerSafetyError("PostgreSQL transaction must be READ ONLY")
    results: dict[str, Any] = {}
    schema_q = _quote_postgres_identifier(schema)
    for table, entry in manifest.items():
        if not isinstance(entry, Mapping) or not isinstance(entry.get("aggregates"), Mapping):
            continue
        table_q = _quote_postgres_identifier(table)
        available = _postgres_table_columns(conn, schema, table)
        spec = _aggregate_spec(entry)
        requested = ([spec["owner_column"]] if spec["owner_column"] else []) + spec["timestamp_columns"] + spec["candidate_key_columns"]
        if not set(requested).issubset(available):
            results[table] = {"status": "SCHEMA_MISMATCH"}
            continue
        qualified = f"{schema_q}.{table_q}"
        row_count = conn.execute(f"SELECT COUNT(*) FROM {qualified}").fetchone()[0]
        metrics: dict[str, Any] = {"row_count": int(row_count)}
        owner = spec["owner_column"]
        if owner:
            owner_q = _quote_postgres_identifier(owner)
            metrics["owner_null_rows"] = int(conn.execute(
                f"SELECT COUNT(*) FROM {qualified} WHERE {owner_q} IS NULL"
            ).fetchone()[0])
            metrics["distinct_owners"] = int(conn.execute(
                f"SELECT COUNT(DISTINCT {owner_q}) FROM {qualified}"
            ).fetchone()[0])
        if spec["candidate_key_columns"]:
            keys_q = ", ".join(_quote_postgres_identifier(col) for col in spec["candidate_key_columns"])
            metrics["duplicate_candidate_key_groups"] = int(conn.execute(
                f"SELECT COUNT(*) FROM (SELECT 1 FROM {qualified} GROUP BY {keys_q} HAVING COUNT(*) > 1) AS duplicate_groups"
            ).fetchone()[0])
        timestamp_metrics = {}
        for column in spec["timestamp_columns"]:
            col_q = _quote_postgres_identifier(column)
            lo, hi = conn.execute(
                f"SELECT MIN({col_q}), MAX({col_q}) FROM {qualified}"
            ).fetchone()
            timestamp_metrics[column] = {"min": lo, "max": hi}
        if timestamp_metrics:
            metrics["timestamp_ranges"] = timestamp_metrics
        metrics["status"] = "OK"
        metrics["classification"] = _classification(table, manifest)
        results[table] = metrics
    return _aggregate_report(backend="postgres", schema=schema, tables=results)
