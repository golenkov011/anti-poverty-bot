# G380 — PostgreSQL 17 CHECK/function golden-capture worksheet

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: 3c33088211501f8b518bac5043d0235ea2017560
Scope: source-derived capture worksheet only. No target, no connection, no SQL execution, no catalog values captured.

## 1. Purpose

G380 prepares the exact evidence needed to finish PostgreSQL 17 catalog golden fixtures for G377/G379.

It deliberately separates:
- immutable source SQL expressions;
- catalog-deparsed CHECK definitions returned by PostgreSQL 17;
- actual pg_proc.prosrc function-body text.

These are not interchangeable representations. The expected catalog values must be captured from an approved disposable PostgreSQL 17 instance after the exact approved DDL artifacts have been applied through a separately approved process.

**Current status: NOT CAPTURED.** No golden values are fabricated or inferred from the source SQL.

## 2. Capture prerequisites

Before running any query in this worksheet, the owner must separately approve:
1. exact disposable PostgreSQL 17 provider/instance identity;
2. exact database name and schema name;
3. backup/snapshot identifier and restore procedure;
4. read-only catalog-inspection access;
5. evidence retention and disposal policy.

This document does not approve any of those items. It does not authorize applying G374/G376, bootstrapping the ledger, connecting to Neon, or inspecting any database.

Capture must happen only after the immutable G374 and G376 artifacts are applied to that exact disposable target by a separately approved operation. Record their raw-byte SHA-256 values and confirm they match the G376 manifest before collecting catalog output.

## 3. Source CHECK expression inventory

The following source expressions are copied from the approved immutable SQL files. They are references for provenance and human review, **not** expected catalog-deparsed output strings.

### 3.1 G374 — user_authorization_fences

| Constraint | Source expression |
|---|---|
| ck_user_authorization_fences_user_id_positive | user_id > 0 |
| ck_user_authorization_fences_version_nonnegative | authorization_version >= 0 |
| ck_user_authorization_fences_reason | reason IS NULL OR reason IN ('privacy_revoke', 'ai_revoke', 'account_close', 'authorized_restore') |
| ck_user_authorization_fences_initial_state | authorization_version <> 0 OR (dispatch_blocked IS TRUE AND reason IS NULL) |
| ck_user_authorization_fences_transition_state | authorization_version = 0 OR reason IS NOT NULL |
| ck_user_authorization_fences_reason_matches_block | reason IS NULL OR (reason = 'authorized_restore' AND dispatch_blocked IS FALSE) OR (reason IN ('privacy_revoke', 'ai_revoke', 'account_close') AND dispatch_blocked IS TRUE) |

### 3.2 G376 — schema_migrations

| Constraint | Source expression |
|---|---|
| ck_schema_migrations_key | migration_key ~ '^g[0-9]{3}_[a-z0-9]+(_[a-z0-9]+)*$' |
| ck_schema_migrations_checksum | checksum ~ '^[0-9a-f]{64}$' |
| ck_schema_migrations_applied_at_utc | applied_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$' |
| ck_schema_migrations_schema_version_positive | schema_version > 0 |

For each row, the future capture record must contain:
- constraint name;
- table qualified identity;
- PostgreSQL major version (must be 17);
- exact output of pg_catalog.pg_get_constraintdef(constraint_oid, false);
- capture timestamp and target identity;
- source artifact path and checksum;
- operator/reviewer approval state.

Do not copy the source expression into the catalog-golden field. Do not normalize whitespace, parentheses, casts, qualification, or regex text after capture.

## 4. PostgreSQL 17 catalog capture query templates

These are query templates for a future, separately approved read-only inspection. They have not been executed. The schema name must be supplied as a bound value, not interpolated into SQL.

### 4.1 CHECK definitions

~~~sql
SELECT
    n.nspname AS schema_name,
    t.relname AS table_name,
    c.conname AS constraint_name,
    pg_catalog.pg_get_constraintdef(c.oid, false) AS catalog_definition
FROM pg_catalog.pg_constraint AS c
JOIN pg_catalog.pg_class AS t
  ON t.oid = c.conrelid
JOIN pg_catalog.pg_namespace AS n
  ON n.oid = t.relnamespace
WHERE n.nspname = $1
  AND c.contype = 'c'
  AND (
      (t.relname = 'user_authorization_fences'
       AND c.conname IN (
           'ck_user_authorization_fences_user_id_positive',
           'ck_user_authorization_fences_version_nonnegative',
           'ck_user_authorization_fences_reason',
           'ck_user_authorization_fences_initial_state',
           'ck_user_authorization_fences_transition_state',
           'ck_user_authorization_fences_reason_matches_block'
       ))
      OR
      (t.relname = 'schema_migrations'
       AND c.conname IN (
           'ck_schema_migrations_key',
           'ck_schema_migrations_checksum',
           'ck_schema_migrations_applied_at_utc',
           'ck_schema_migrations_schema_version_positive'
       ))
  )
ORDER BY t.relname COLLATE "C", c.conname COLLATE "C";
~~~

Acceptance:
- exactly ten rows;
- every expected name appears exactly once;
- no unexpected CHECK constraint exists on either expected table (checked by the complete collector inventory, not this filtered query alone);
- output is captured as exact text, including parentheses and spacing;
- server major version and target identity are recorded separately.

### 4.2 Trigger function source and attributes

~~~sql
SELECT
    n.nspname AS schema_name,
    p.proname AS function_name,
    pg_catalog.pg_get_function_identity_arguments(p.oid) AS identity_arguments,
    l.lanname AS language_name,
    tn.nspname || '.' || rt.typname AS return_type_identity,
    p.prosecdef AS security_definer,
    p.proisstrict AS is_strict,
    p.provolatile AS volatility,
    p.proparallel AS parallel_safety,
    p.proconfig AS configuration,
    p.prosrc AS source_body
FROM pg_catalog.pg_proc AS p
JOIN pg_catalog.pg_namespace AS n
  ON n.oid = p.pronamespace
JOIN pg_catalog.pg_language AS l
  ON l.oid = p.prolang
JOIN pg_catalog.pg_type AS rt
  ON rt.oid = p.prorettype
JOIN pg_catalog.pg_namespace AS tn
  ON tn.oid = rt.typnamespace
WHERE n.nspname = $1
  AND p.proname = 'reject_schema_migrations_mutation'
  AND p.pronargs = 0
ORDER BY p.oid;
~~~

Acceptance:
- exactly one matching zero-argument function;
- language_name is plpgsql;
- return_type_identity is exactly pg_catalog.trigger;
- all function attributes match G376/R2;
- exact source_body is captured without trimming, newline conversion, or display-layer normalization.

### 4.3 Function-body boundary reconciliation

The G376 SQL artifact is written as:

~~~sql
AS $function$
BEGIN
    RAISE EXCEPTION 'schema_migrations receipts are immutable'
        USING ERRCODE = '55000';
END;
$function$;
~~~

There is a newline immediately after the opening dollar-quote delimiter and immediately before the closing delimiter. The G377-R2 displayed body does not show those boundary newlines. A future PostgreSQL 17 capture must establish the exact prosrc value and record the precise escaped representation or UTF-8 bytes.

The fixture must state explicitly:
- whether the leading newline is present;
- whether the trailing newline is present;
- exact internal line endings;
- UTF-8 byte length;
- SHA-256 of the UTF-8 body bytes.

The expected value is then reviewed against the immutable G376 source artifact. No trimming or "helpful" newline normalization is permitted.

## 5. Golden fixture record format

The approved fixture file should be a separate append-only artifact, created only after actual capture and owner review. Proposed logical structure:

~~~json
{
  "format": "postgres17-catalog-golden/v1",
  "postgres_major_version": 17,
  "target_contract_id": "<owner-approved non-secret identifier>",
  "source_artifacts": [
    {
      "path": "migrations/postgres_user_authorization_fence_v1.sql",
      "sha256": "e1bba4f729146cb9c05fa682cc42da7cd5902000f645abac383b25b438fa939f"
    },
    {
      "path": "migrations/postgres_schema_migrations_ledger_v1.sql",
      "sha256": "ac49351b99cda9a74553dbad79a5a3b3643997a318381367b9dcdc70d3046a57"
    }
  ],
  "check_constraints": [],
  "function": {
    "identity": "<approved_schema>.reject_schema_migrations_mutation()",
    "source_body": null,
    "source_body_utf8_length": null,
    "source_body_sha256": null
  },
  "capture_status": "NOT_CAPTURED"
}
~~~

The example is a schema template only. It is not a captured golden fixture. Do not replace nulls with guessed strings or approve the placeholder schema.

The final artifact must include all ten CHECK definitions, function body and function metadata. It must not include OIDs, credentials, connection strings, user data or secrets.

## 6. Review checklist

A reviewer must reject the fixture if:
- PostgreSQL major version is not exactly 17;
- either source-artifact checksum differs from the approved G376 manifest;
- any expected CHECK constraint is missing or duplicated;
- a catalog definition was copied from source SQL instead of captured from PostgreSQL;
- the function body was trimmed or normalized;
- the target identity is incomplete or not approved;
- the capture is not reproducible from the recorded disposable target contract;
- any fixture field contains credentials, connection strings, or user data.

Two-person review is recommended for the captured golden strings: one reviewer verifies the source artifact provenance, another verifies the raw catalog output and byte-level function body. The owner approval remains a separate gate.

## 7. Current status and boundary

- Source CHECK expressions: inventoried from G374/G376.
- PostgreSQL 17 CHECK deparse values: NOT CAPTURED.
- PostgreSQL 17 function prosrc: NOT CAPTURED.
- Disposable target: NOT APPROVED.
- Database inspection: NOT AUTHORIZED.
- Migration execution/bootstrap: NOT AUTHORIZED.
- Collector implementation: NOT AUTHORIZED.
- Runtime changes, merge, PR and deployment: NOT AUTHORIZED.

No SQL in this worksheet was executed. No database or Neon project was accessed. No source migration, manifest, database, role, grant, runtime or production setting was changed.
