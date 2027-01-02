-- PostgreSQL migration ledger schema.
-- Generation: G376.
-- Scope: ledger structure and immutable-receipt enforcement only.
-- Encoding: UTF-8 without BOM, LF line endings.
--
-- This artifact creates the receipt ledger; it does not apply domain migrations,
-- insert a receipt, acquire a migration lock, inspect a target, or run bootstrap.
-- The ledger bootstrap itself is a separately controlled baseline operation and
-- is not self-recorded. Establishing that baseline requires a separately
-- approved isolated-target procedure. An empty ledger is not proof of an empty DB.
--
-- Apply only through a separately approved process to one exact isolated target.
-- Do not execute directly against production or an unapproved target.
--
-- Runtime roles must not own this table or function. Role grants are intentionally
-- omitted because actual role names and ownership are target-specific. The
-- deployment contract must grant the runner SELECT/INSERT only and runtime SELECT
-- only (or no access), with no UPDATE/DELETE/TRUNCATE and no ownership privileges.
--
-- The trigger blocks ordinary UPDATE, DELETE and TRUNCATE operations. It is not
-- a boundary against the table owner/superuser, who can alter/drop triggers.
-- Keep owner/superuser credentials outside application runtime.

CREATE TABLE schema_migrations (
    migration_key TEXT NOT NULL,
    checksum TEXT NOT NULL,
    applied_at TEXT NOT NULL,
    schema_version BIGINT NOT NULL,

    CONSTRAINT pk_schema_migrations
        PRIMARY KEY (migration_key),

    CONSTRAINT uq_schema_migrations_schema_version
        UNIQUE (schema_version),

    CONSTRAINT ck_schema_migrations_key
        CHECK (migration_key ~ '^g[0-9]{3}_[a-z0-9]+(_[a-z0-9]+)*$'),

    CONSTRAINT ck_schema_migrations_checksum
        CHECK (checksum ~ '^[0-9a-f]{64}$'),

    CONSTRAINT ck_schema_migrations_applied_at_utc
        CHECK (applied_at ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$'),

    CONSTRAINT ck_schema_migrations_schema_version_positive
        CHECK (schema_version > 0)
);

CREATE FUNCTION reject_schema_migrations_mutation()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog
AS $function$
BEGIN
    RAISE EXCEPTION 'schema_migrations receipts are immutable'
        USING ERRCODE = '55000';
END;
$function$;

CREATE TRIGGER trg_schema_migrations_no_row_mutation
BEFORE UPDATE OR DELETE ON schema_migrations
FOR EACH ROW
EXECUTE FUNCTION reject_schema_migrations_mutation();

CREATE TRIGGER trg_schema_migrations_no_truncate
BEFORE TRUNCATE ON schema_migrations
FOR EACH STATEMENT
EXECUTE FUNCTION reject_schema_migrations_mutation();
