-- SQLite migration: add AI to the unified ExternalOperation domain.
-- Schema transition: 6 -> 7. Explicit bootstrap only; ordinary startup is read-only.
-- Existing operation, reminder, notification, alias and audit references are preserved.
-- AI rows must have no generation or raw external-reference fields. User ownership is
-- required at creation by the application; NULL is permitted only for later anonymization.
-- Identity aliases remain user-linked and must be deleted on revoke/account closure.
-- Retention duration is intentionally not defined by this schema migration.

CREATE TABLE external_operations_v7 (
    operation_id TEXT NOT NULL PRIMARY KEY,
    domain TEXT NOT NULL CHECK (domain IN ('product', 'payment', 'operational', 'ai')),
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
        OR domain IN ('operational', 'ai')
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
        OR (domain = 'ai' AND generation_id IS NULL)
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
        domain <> 'ai'
        OR (
            operation_type = 'ai_message_response'
            AND provider = 'telegram'
            AND generation_id IS NULL
            AND external_reference_hash IS NULL
            AND reference_algorithm_version IS NULL
            AND reference_key_version IS NULL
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


INSERT INTO external_operations_v7 (
 operation_id,domain,operation_type,provider,user_id,generation_id,
 external_reference_hash,reference_algorithm_version,reference_key_version,
 fingerprint_hash,fingerprint_schema_version,workflow_id,status,attempt_count,
 fencing_version,lease_owner,lease_token,lease_expires_at,created_at,
 envelope_created_at,updated_at,completed_at
)
SELECT operation_id,domain,operation_type,provider,user_id,generation_id,
 external_reference_hash,reference_algorithm_version,reference_key_version,
 fingerprint_hash,fingerprint_schema_version,workflow_id,status,attempt_count,
 fencing_version,lease_owner,lease_token,lease_expires_at,created_at,
 envelope_created_at,updated_at,completed_at
FROM external_operations;

DROP TABLE external_operations;
ALTER TABLE external_operations_v7 RENAME TO external_operations;
CREATE INDEX idx_external_operations_status_lease_expires_at_updated_at_operation_id ON external_operations (status, lease_expires_at, updated_at, operation_id);
CREATE INDEX idx_external_operations_status_updated_at_operation_id ON external_operations (status, updated_at, operation_id);
CREATE INDEX idx_external_operations_domain_status_updated_at_operation_id ON external_operations (domain, status, updated_at, operation_id);
CREATE INDEX idx_external_operations_user_id_domain_created_at ON external_operations (user_id, domain, created_at);
CREATE INDEX idx_external_operations_workflow_id_where_workflow_id_not_null ON external_operations (workflow_id) WHERE workflow_id IS NOT NULL;
CREATE INDEX idx_external_operations_generation_id_domain_status_where_generation_id_not_null ON external_operations (generation_id, domain, status) WHERE generation_id IS NOT NULL;

CREATE TABLE external_operation_identity_aliases_v7 (
    domain TEXT NOT NULL CHECK (domain IN ('product', 'payment', 'operational', 'ai')),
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


INSERT INTO external_operation_identity_aliases_v7 (
 domain,user_id,provider,operation_type,external_reference_hash,
 reference_algorithm_version,reference_key_version,operation_id,created_at
)
SELECT domain,user_id,provider,operation_type,external_reference_hash,
 reference_algorithm_version,reference_key_version,operation_id,created_at
FROM external_operation_identity_aliases;

DROP TABLE external_operation_identity_aliases;
ALTER TABLE external_operation_identity_aliases_v7 RENAME TO external_operation_identity_aliases;
CREATE INDEX idx_external_operation_identity_aliases_operation_id
    ON external_operation_identity_aliases (operation_id);

CREATE TABLE external_operation_audit_events_v7 (
    event_id TEXT NOT NULL PRIMARY KEY,
    operation_id TEXT NOT NULL,
    domain TEXT NOT NULL CHECK (domain IN ('product', 'payment', 'operational', 'ai')),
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


INSERT INTO external_operation_audit_events_v7 (
 event_id,operation_id,domain,action_code,prior_status,resulting_status,
 actor_ref_hash,evidence_ref_hash,created_at
)
SELECT event_id,operation_id,domain,action_code,prior_status,resulting_status,
 actor_ref_hash,evidence_ref_hash,created_at
FROM external_operation_audit_events;

DROP TABLE external_operation_audit_events;
ALTER TABLE external_operation_audit_events_v7 RENAME TO external_operation_audit_events;
CREATE INDEX idx_external_operation_audit_events_operation_id_created_at_event_id
    ON external_operation_audit_events (operation_id, created_at, event_id);
CREATE INDEX idx_external_operation_audit_events_created_at_event_id
    ON external_operation_audit_events (created_at, event_id);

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
