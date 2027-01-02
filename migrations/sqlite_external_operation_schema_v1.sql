-- SQLite schema artifact: ExternalOperation + UserAuthorizationFence
-- Artifact transition: schema_version 0 -> 1.
-- Migration key: intentionally not assigned; exact key grammar remains an owner/runner decision.
-- Target feature floor: SQLite 3.8.0 (partial indexes); target runtime compatibility is unverified.
-- Encoding contract: UTF-8 without BOM, LF line endings. Hash these exact bytes.
-- The migration runner must own the transaction boundary and insert the immutable
-- schema_migrations receipt in the same successful transition. This file does not
-- implement a runner, transaction wrapper, backup, lock, or recovery protocol.
-- Foreign-key enforcement must be enabled and verified by the future connection/session boundary.
-- No data backfill or legacy-table access is included.

CREATE TABLE schema_migrations (
    migration_key TEXT NOT NULL PRIMARY KEY,
    checksum TEXT NOT NULL
        CHECK (length(checksum) = 64 AND checksum NOT GLOB '*[^0-9a-f]*'),
    applied_at TEXT NOT NULL,
    schema_version INTEGER NOT NULL UNIQUE
        CHECK (
            typeof(schema_version) = 'integer'
            AND schema_version BETWEEN 1 AND 9223372036854775807
        )
);

CREATE TABLE external_operations (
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

CREATE TABLE external_operation_identity_aliases (
    domain TEXT NOT NULL CHECK (domain IN ('product', 'payment', 'operational')),
    user_id INTEGER NOT NULL CHECK (typeof(user_id) = 'integer' AND user_id > 0),
    provider TEXT NOT NULL
        CHECK (length(provider) BETWEEN 1 AND 80 AND provider = trim(provider)),
    operation_type TEXT NOT NULL
        CHECK (length(operation_type) BETWEEN 1 AND 100 AND operation_type = trim(operation_type)),
    external_reference_hash TEXT NOT NULL
        CHECK (length(external_reference_hash) = 64 AND external_reference_hash NOT GLOB '*[^0-9a-f]*'),
    reference_algorithm_version TEXT NOT NULL
        CHECK (
            length(reference_algorithm_version) BETWEEN 1 AND 40
            AND reference_algorithm_version = trim(reference_algorithm_version)
        ),
    reference_key_version TEXT NOT NULL
        CHECK (
            length(reference_key_version) BETWEEN 1 AND 80
            AND reference_key_version = trim(reference_key_version)
        ),
    operation_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (
        domain, user_id, provider, operation_type, external_reference_hash,
        reference_algorithm_version, reference_key_version
    ),
    FOREIGN KEY (operation_id)
        REFERENCES external_operations(operation_id)
        ON DELETE RESTRICT
        ON UPDATE RESTRICT
);

CREATE TABLE external_operation_audit_events (
    event_id TEXT NOT NULL PRIMARY KEY,
    operation_id TEXT NOT NULL,
    domain TEXT NOT NULL CHECK (domain IN ('product', 'payment', 'operational')),
    action_code TEXT NOT NULL
        CHECK (length(action_code) BETWEEN 1 AND 80 AND action_code = trim(action_code)),
    prior_status TEXT
        CHECK (
            prior_status IS NULL
            OR prior_status IN (
                'prepared', 'claimed', 'running', 'succeeded',
                'retryable_failure', 'unknown', 'needs_review', 'cancelled'
            )
        ),
    resulting_status TEXT NOT NULL
        CHECK (
            resulting_status IN (
                'prepared', 'claimed', 'running', 'succeeded',
                'retryable_failure', 'unknown', 'needs_review', 'cancelled'
            )
        ),
    actor_ref_hash TEXT
        CHECK (
            actor_ref_hash IS NULL
            OR (length(actor_ref_hash) = 64 AND actor_ref_hash NOT GLOB '*[^0-9a-f]*')
        ),
    evidence_ref_hash TEXT
        CHECK (
            evidence_ref_hash IS NULL
            OR (length(evidence_ref_hash) = 64 AND evidence_ref_hash NOT GLOB '*[^0-9a-f]*')
        ),
    created_at TEXT NOT NULL,
    FOREIGN KEY (operation_id)
        REFERENCES external_operations(operation_id)
        ON DELETE RESTRICT
        ON UPDATE RESTRICT
);

CREATE TABLE external_operation_notifications (
    notification_id TEXT NOT NULL PRIMARY KEY,
    operation_id TEXT NOT NULL,
    notification_kind TEXT NOT NULL
        CHECK (length(notification_kind) BETWEEN 1 AND 80 AND notification_kind = trim(notification_kind)),
    recipient_ref_hash TEXT NOT NULL
        CHECK (length(recipient_ref_hash) = 64 AND recipient_ref_hash NOT GLOB '*[^0-9a-f]*'),
    template_key TEXT NOT NULL
        CHECK (length(template_key) BETWEEN 1 AND 100 AND template_key = trim(template_key)),
    created_at TEXT NOT NULL,
    delivered_at TEXT,
    delivery_unknown INTEGER NOT NULL
        CHECK (typeof(delivery_unknown) = 'integer' AND delivery_unknown IN (0, 1)),
    UNIQUE (operation_id, notification_kind),
    FOREIGN KEY (operation_id)
        REFERENCES external_operations(operation_id)
        ON DELETE RESTRICT
        ON UPDATE RESTRICT,
    CHECK (delivered_at IS NULL OR delivery_unknown = 0)
);

CREATE TABLE user_authorization_fences (
    user_id INTEGER NOT NULL PRIMARY KEY
        CHECK (typeof(user_id) = 'integer' AND user_id > 0),
    authorization_version INTEGER NOT NULL
        CHECK (
            typeof(authorization_version) = 'integer'
            AND authorization_version BETWEEN 0 AND 9223372036854775807
        ),
    dispatch_blocked INTEGER NOT NULL
        CHECK (typeof(dispatch_blocked) = 'integer' AND dispatch_blocked IN (0, 1)),
    reason TEXT
        CHECK (
            reason IS NULL
            OR reason IN ('privacy_revoke', 'ai_revoke', 'account_close', 'authorized_restore')
        ),
    updated_at TEXT NOT NULL,
    CHECK (
        (authorization_version = 0 AND dispatch_blocked = 1 AND reason IS NULL)
        OR (authorization_version > 0 AND reason IS NOT NULL)
    ),
    CHECK (
        reason IS NULL
        OR (reason = 'authorized_restore' AND dispatch_blocked = 0)
        OR (reason IN ('privacy_revoke', 'ai_revoke', 'account_close') AND dispatch_blocked = 1)
    )
);

CREATE INDEX idx_external_operations_status_lease_expires_at_updated_at_operation_id
    ON external_operations (status, lease_expires_at, updated_at, operation_id);

CREATE INDEX idx_external_operations_status_updated_at_operation_id
    ON external_operations (status, updated_at, operation_id);

CREATE INDEX idx_external_operations_domain_status_updated_at_operation_id
    ON external_operations (domain, status, updated_at, operation_id);

CREATE INDEX idx_external_operations_user_id_domain_created_at
    ON external_operations (user_id, domain, created_at);

CREATE INDEX idx_external_operations_workflow_id_where_workflow_id_not_null
    ON external_operations (workflow_id)
    WHERE workflow_id IS NOT NULL;

CREATE INDEX idx_external_operations_generation_id_domain_status_where_generation_id_not_null
    ON external_operations (generation_id, domain, status)
    WHERE generation_id IS NOT NULL;

CREATE INDEX idx_external_operation_identity_aliases_operation_id
    ON external_operation_identity_aliases (operation_id);

CREATE INDEX idx_external_operation_audit_events_operation_id_created_at_event_id
    ON external_operation_audit_events (operation_id, created_at, event_id);

CREATE INDEX idx_external_operation_audit_events_created_at_event_id
    ON external_operation_audit_events (created_at, event_id);

CREATE INDEX idx_external_operation_notifications_delivered_at_delivery_unknown_created_at
    ON external_operation_notifications (delivered_at, delivery_unknown, created_at);

CREATE TRIGGER trg_schema_migrations_immutable_before_update
BEFORE UPDATE ON schema_migrations
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'schema_migrations receipts are immutable');
END;

CREATE TRIGGER trg_schema_migrations_immutable_before_delete
BEFORE DELETE ON schema_migrations
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'schema_migrations receipts are immutable');
END;

CREATE TRIGGER trg_external_operation_audit_events_immutable_before_update
BEFORE UPDATE ON external_operation_audit_events
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'external_operation_audit_events are immutable');
END;

CREATE TRIGGER trg_external_operation_audit_events_immutable_before_delete
BEFORE DELETE ON external_operation_audit_events
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'external_operation_audit_events are immutable');
END;
