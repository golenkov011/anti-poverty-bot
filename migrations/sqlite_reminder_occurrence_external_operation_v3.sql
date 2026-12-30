-- SQLite migration artifact: reminder occurrence ledger and reminder operation scope
-- Artifact transition: schema_version 2 -> 3.
-- Migration key: 20261230_003_reminder_occurrence_external_operation_scope.
-- Encoding contract: UTF-8 without BOM, LF line endings. Hash these exact bytes.
-- The explicit migration runner disables FK enforcement before BEGIN IMMEDIATE,
-- validates PRAGMA foreign_key_check before COMMIT, then restores FK enforcement.
-- Ordinary startup remains read-only. This artifact must never be applied at startup.

CREATE TABLE external_operations_v3 (
    operation_id TEXT NOT NULL PRIMARY KEY,
    domain TEXT NOT NULL CHECK (domain IN ('product', 'payment', 'operational')),
    operation_type TEXT NOT NULL
        CHECK (length(operation_type) BETWEEN 1 AND 100 AND operation_type = trim(operation_type)),
    provider TEXT NOT NULL
        CHECK (length(provider) BETWEEN 1 AND 80 AND provider = trim(provider)),
    user_id INTEGER
        CHECK (user_id IS NULL OR (typeof(user_id) = 'integer' AND user_id > 0)),
    generation_id TEXT,
    external_reference_hash TEXT
        CHECK (
            external_reference_hash IS NULL
            OR (length(external_reference_hash) = 64 AND external_reference_hash NOT GLOB '*[^0-9a-f]*')
        ),
    reference_algorithm_version TEXT
        CHECK (
            reference_algorithm_version IS NULL
            OR (
                length(reference_algorithm_version) BETWEEN 1 AND 40
                AND reference_algorithm_version = trim(reference_algorithm_version)
            )
        ),
    reference_key_version TEXT
        CHECK (
            reference_key_version IS NULL
            OR (
                length(reference_key_version) BETWEEN 1 AND 80
                AND reference_key_version = trim(reference_key_version)
            )
        ),
    fingerprint_hash TEXT NOT NULL
        CHECK (length(fingerprint_hash) = 64 AND fingerprint_hash NOT GLOB '*[^0-9a-f]*'),
    fingerprint_schema_version INTEGER NOT NULL
        CHECK (
            typeof(fingerprint_schema_version) = 'integer'
            AND fingerprint_schema_version BETWEEN 1 AND 9223372036854775807
        ),
    workflow_id TEXT,
    status TEXT NOT NULL
        CHECK (
            status IN (
                'prepared', 'claimed', 'running', 'succeeded',
                'retryable_failure', 'unknown', 'needs_review', 'cancelled'
            )
        ),
    attempt_count INTEGER NOT NULL
        CHECK (
            typeof(attempt_count) = 'integer'
            AND attempt_count BETWEEN 0 AND 9223372036854775807
        ),
    fencing_version INTEGER NOT NULL
        CHECK (
            typeof(fencing_version) = 'integer'
            AND fencing_version BETWEEN 0 AND 9223372036854775807
        ),
    lease_owner TEXT
        CHECK (
            lease_owner IS NULL
            OR (
                length(lease_owner) BETWEEN 1 AND 128
                AND lease_owner = trim(lease_owner)
            )
        ),
    lease_token TEXT,
    lease_expires_at TEXT,
    created_at TEXT NOT NULL,
    envelope_created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT,
    CHECK (
        (domain IN ('product', 'payment') AND user_id IS NOT NULL)
        OR domain = 'operational'
    ),
    CHECK (
        (domain = 'product' AND generation_id IS NOT NULL)
        OR (domain = 'payment' AND generation_id IS NULL)
        OR (
            domain = 'operational'
            AND (
                (user_id IS NULL AND generation_id IS NULL)
                OR (user_id IS NOT NULL AND generation_id IS NOT NULL)
                OR (
                    operation_type = 'telegram_reminder_send'
                    AND user_id IS NOT NULL
                    AND generation_id IS NULL
                )
            )
        )
    ),
    CHECK (
        (external_reference_hash IS NULL AND reference_algorithm_version IS NULL AND reference_key_version IS NULL)
        OR
        (external_reference_hash IS NOT NULL AND reference_algorithm_version IS NOT NULL AND reference_key_version IS NOT NULL)
    ),
    CHECK (
        domain <> 'payment'
        OR (
            external_reference_hash IS NOT NULL
            AND reference_algorithm_version IS NOT NULL
            AND reference_key_version IS NOT NULL
        )
    ),
    CHECK (
        operation_type <> 'telegram_reminder_send'
        OR (
            domain = 'operational'
            AND user_id IS NOT NULL
            AND generation_id IS NULL
            AND external_reference_hash IS NULL
            AND reference_algorithm_version IS NULL
            AND reference_key_version IS NULL
        )
    ),
    CHECK (
        (
            status IN ('claimed', 'running')
            AND lease_owner IS NOT NULL
            AND lease_token IS NOT NULL
            AND lease_expires_at IS NOT NULL
        )
        OR (
            status NOT IN ('claimed', 'running')
            AND lease_owner IS NULL
            AND lease_token IS NULL
            AND lease_expires_at IS NULL
        )
    ),
    CHECK (
        (status = 'succeeded' AND completed_at IS NOT NULL)
        OR (status <> 'succeeded' AND completed_at IS NULL)
    )
);

INSERT INTO external_operations_v3 (operation_id, domain, operation_type, provider, user_id, generation_id, external_reference_hash, reference_algorithm_version, reference_key_version, fingerprint_hash, fingerprint_schema_version, workflow_id, status, attempt_count, fencing_version, lease_owner, lease_token, lease_expires_at, created_at, envelope_created_at, updated_at, completed_at)
SELECT operation_id, domain, operation_type, provider, user_id, generation_id, external_reference_hash, reference_algorithm_version, reference_key_version, fingerprint_hash, fingerprint_schema_version, workflow_id, status, attempt_count, fencing_version, lease_owner, lease_token, lease_expires_at, created_at, envelope_created_at, updated_at, completed_at FROM external_operations;

DROP TABLE external_operations;
ALTER TABLE external_operations_v3 RENAME TO external_operations;

CREATE INDEX idx_external_operations_status_lease_expires_at_updated_at_operation_id ON external_operations (status, lease_expires_at, updated_at, operation_id);
CREATE INDEX idx_external_operations_status_updated_at_operation_id ON external_operations (status, updated_at, operation_id);
CREATE INDEX idx_external_operations_domain_status_updated_at_operation_id ON external_operations (domain, status, updated_at, operation_id);
CREATE INDEX idx_external_operations_user_id_domain_created_at ON external_operations (user_id, domain, created_at);
CREATE INDEX idx_external_operations_workflow_id_where_workflow_id_not_null ON external_operations (workflow_id) WHERE workflow_id IS NOT NULL;
CREATE INDEX idx_external_operations_generation_id_domain_status_where_generation_id_not_null ON external_operations (generation_id, domain, status) WHERE generation_id IS NOT NULL;

CREATE TABLE reminder_deliveries (
    occurrence_id TEXT NOT NULL PRIMARY KEY
        CHECK (
            length(occurrence_id) = 36
            AND substr(occurrence_id, 9, 1) = '-'
            AND substr(occurrence_id, 14, 1) = '-'
            AND substr(occurrence_id, 19, 1) = '-'
            AND substr(occurrence_id, 24, 1) = '-'
            AND lower(occurrence_id) = occurrence_id
            AND replace(occurrence_id, '-', '') NOT GLOB '*[^0-9a-f]*'
        ),
    delivery_key TEXT NOT NULL UNIQUE
        CHECK (length(delivery_key) BETWEEN 1 AND 200 AND delivery_key = trim(delivery_key)),
    source_kind TEXT NOT NULL CHECK (source_kind IN ('user', 'task')),
    source_id TEXT NOT NULL
        CHECK (length(source_id) BETWEEN 1 AND 128 AND source_id = trim(source_id)),
    user_id INTEGER NOT NULL
        CHECK (typeof(user_id) = 'integer' AND user_id > 0),
    scheduled_at TEXT NOT NULL
        CHECK (length(scheduled_at) BETWEEN 20 AND 64 AND scheduled_at = trim(scheduled_at)),
    schedule_revision INTEGER NOT NULL
        CHECK (typeof(schedule_revision) = 'integer' AND schedule_revision > 0),
    task_revision INTEGER
        CHECK (task_revision IS NULL OR (typeof(task_revision) = 'integer' AND task_revision > 0)),
    external_operation_id TEXT UNIQUE,
    occurrence_state TEXT NOT NULL
        CHECK (occurrence_state IN ('active', 'superseded', 'cancelled')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (
        (source_kind = 'user' AND source_id = CAST(user_id AS TEXT) AND task_revision IS NULL)
        OR
        (source_kind = 'task' AND task_revision IS NOT NULL)
    ),
    FOREIGN KEY (external_operation_id)
        REFERENCES external_operations(operation_id)
        ON DELETE RESTRICT
        ON UPDATE RESTRICT
);

CREATE INDEX idx_reminder_deliveries_due_state_scheduled_occurrence
    ON reminder_deliveries (occurrence_state, scheduled_at, occurrence_id);

CREATE INDEX idx_reminder_deliveries_user_source_revision
    ON reminder_deliveries (user_id, source_kind, source_id, schedule_revision, task_revision);

CREATE TRIGGER trg_reminder_deliveries_identity_immutable_before_update
BEFORE UPDATE ON reminder_deliveries
FOR EACH ROW
WHEN
    NEW.occurrence_id IS NOT OLD.occurrence_id
    OR NEW.delivery_key IS NOT OLD.delivery_key
    OR NEW.source_kind IS NOT OLD.source_kind
    OR NEW.source_id IS NOT OLD.source_id
    OR NEW.user_id IS NOT OLD.user_id
    OR NEW.scheduled_at IS NOT OLD.scheduled_at
    OR NEW.schedule_revision IS NOT OLD.schedule_revision
    OR NEW.task_revision IS NOT OLD.task_revision
    OR (
        OLD.external_operation_id IS NOT NULL
        AND NEW.external_operation_id IS NOT OLD.external_operation_id
    )
BEGIN
    SELECT RAISE(ABORT, 'reminder occurrence identity is immutable');
END;
