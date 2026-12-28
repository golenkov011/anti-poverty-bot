-- PostgreSQL 17 schema artifact: generic ExternalOperation persistence.
-- Generation: G395.
-- Schema transition: version 1 -> 2.
-- Migration key: g395_external_operation_schema.
-- Encoding contract: UTF-8 without BOM, LF line endings, final LF.
--
-- This immutable artifact creates the generic ExternalOperation schema for
-- PRODUCT, PAYMENT and OPERATIONAL domains. It deliberately keeps the runtime
-- Payment UoW narrow: schema existence does not grant application privileges.
--
-- It does NOT create schema_migrations or user_authorization_fences (G376/G374),
-- roles, grants, schemas, extensions, data, seeds, backfills or application tables.
-- It does NOT implement a migration runner, lock, backup or recovery protocol.
--
-- Apply only after a separately approved migration procedure selects and verifies
-- one exact isolated target, its schema, ownership, backup and recovery plan.
-- Do not execute directly against production or an unapproved target.

CREATE TABLE external_operations (
    operation_id UUID NOT NULL,
    domain TEXT NOT NULL,
    operation_type TEXT NOT NULL,
    provider TEXT NOT NULL,
    user_id BIGINT,
    generation_id UUID,
    external_reference_hash TEXT,
    reference_algorithm_version TEXT,
    reference_key_version TEXT,
    fingerprint_hash TEXT NOT NULL,
    fingerprint_schema_version BIGINT NOT NULL,
    workflow_id UUID,
    status TEXT NOT NULL,
    attempt_count BIGINT NOT NULL,
    fencing_version BIGINT NOT NULL,
    lease_owner TEXT,
    lease_token UUID,
    lease_expires_at TEXT,
    created_at TEXT NOT NULL,
    envelope_created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT,

    CONSTRAINT pk_external_operations
        PRIMARY KEY (operation_id),

    CONSTRAINT ck_external_operations_domain
        CHECK (domain IN ('product', 'payment', 'operational')),

    CONSTRAINT ck_external_operations_operation_type
        CHECK (length(operation_type) BETWEEN 1 AND 100
               AND operation_type = btrim(operation_type)),

    CONSTRAINT ck_external_operations_provider
        CHECK (length(provider) BETWEEN 1 AND 80
               AND provider = btrim(provider)),

    CONSTRAINT ck_external_operations_user_id_positive
        CHECK (user_id IS NULL OR user_id > 0),

    CONSTRAINT ck_external_operations_fingerprint_hash
        CHECK (fingerprint_hash ~ '^[0-9a-f]{64}$'),

    CONSTRAINT ck_external_operations_fingerprint_schema_version
        CHECK (fingerprint_schema_version > 0),

    CONSTRAINT ck_external_operations_external_reference_hash
        CHECK (external_reference_hash IS NULL
               OR external_reference_hash ~ '^[0-9a-f]{64}$'),

    CONSTRAINT ck_external_operations_reference_algorithm_version
        CHECK (reference_algorithm_version IS NULL
               OR (length(reference_algorithm_version) BETWEEN 1 AND 40
                   AND reference_algorithm_version = btrim(reference_algorithm_version))),

    CONSTRAINT ck_external_operations_reference_key_version
        CHECK (reference_key_version IS NULL
               OR (length(reference_key_version) BETWEEN 1 AND 80
                   AND reference_key_version = btrim(reference_key_version))),

    CONSTRAINT ck_external_operations_status
        CHECK (status IN (
            'prepared', 'claimed', 'running', 'succeeded',
            'retryable_failure', 'unknown', 'needs_review', 'cancelled'
        )),

    CONSTRAINT ck_external_operations_attempt_count
        CHECK (attempt_count >= 0),

    CONSTRAINT ck_external_operations_fencing_version
        CHECK (fencing_version >= 0),

    CONSTRAINT ck_external_operations_lease_owner
        CHECK (lease_owner IS NULL
               OR (length(lease_owner) BETWEEN 1 AND 128
                   AND lease_owner = btrim(lease_owner))),

    CONSTRAINT ck_external_operations_domain_user
        CHECK (
            (domain IN ('product', 'payment') AND user_id IS NOT NULL)
            OR domain = 'operational'
        ),

    CONSTRAINT ck_external_operations_domain_generation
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

    CONSTRAINT ck_external_operations_reference_identity_all_or_none
        CHECK (
            (external_reference_hash IS NULL
             AND reference_algorithm_version IS NULL
             AND reference_key_version IS NULL)
            OR
            (external_reference_hash IS NOT NULL
             AND reference_algorithm_version IS NOT NULL
             AND reference_key_version IS NOT NULL)
        ),

    CONSTRAINT ck_external_operations_payment_reference_required
        CHECK (
            domain <> 'payment'
            OR (
                external_reference_hash IS NOT NULL
                AND reference_algorithm_version IS NOT NULL
                AND reference_key_version IS NOT NULL
            )
        ),

    CONSTRAINT ck_external_operations_lease_state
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

    CONSTRAINT ck_external_operations_completed_at
        CHECK (
            (status = 'succeeded' AND completed_at IS NOT NULL)
            OR (status <> 'succeeded' AND completed_at IS NULL)
        )
);

CREATE TABLE external_operation_identity_aliases (
    domain TEXT NOT NULL,
    user_id BIGINT NOT NULL,
    provider TEXT NOT NULL,
    operation_type TEXT NOT NULL,
    external_reference_hash TEXT NOT NULL,
    reference_algorithm_version TEXT NOT NULL,
    reference_key_version TEXT NOT NULL,
    operation_id UUID NOT NULL,
    created_at TEXT NOT NULL,

    CONSTRAINT pk_external_operation_identity_aliases
        PRIMARY KEY (
            domain, user_id, provider, operation_type, external_reference_hash,
            reference_algorithm_version, reference_key_version
        ),

    CONSTRAINT ck_external_operation_identity_aliases_domain
        CHECK (domain IN ('product', 'payment', 'operational')),

    CONSTRAINT ck_external_operation_identity_aliases_user_id_positive
        CHECK (user_id > 0),

    CONSTRAINT ck_external_operation_identity_aliases_provider
        CHECK (length(provider) BETWEEN 1 AND 80
               AND provider = btrim(provider)),

    CONSTRAINT ck_external_operation_identity_aliases_operation_type
        CHECK (length(operation_type) BETWEEN 1 AND 100
               AND operation_type = btrim(operation_type)),

    CONSTRAINT ck_external_operation_identity_aliases_reference_hash
        CHECK (external_reference_hash ~ '^[0-9a-f]{64}$'),

    CONSTRAINT ck_external_operation_identity_aliases_algorithm_version
        CHECK (length(reference_algorithm_version) BETWEEN 1 AND 40
               AND reference_algorithm_version = btrim(reference_algorithm_version)),

    CONSTRAINT ck_external_operation_identity_aliases_key_version
        CHECK (length(reference_key_version) BETWEEN 1 AND 80
               AND reference_key_version = btrim(reference_key_version)),

    CONSTRAINT fk_external_operation_identity_aliases_operation
        FOREIGN KEY (operation_id)
        REFERENCES external_operations (operation_id)
        ON DELETE RESTRICT
        ON UPDATE RESTRICT
);

CREATE TABLE external_operation_audit_events (
    event_id UUID NOT NULL,
    operation_id UUID NOT NULL,
    domain TEXT NOT NULL,
    action_code TEXT NOT NULL,
    prior_status TEXT,
    resulting_status TEXT NOT NULL,
    actor_ref_hash TEXT,
    evidence_ref_hash TEXT,
    created_at TEXT NOT NULL,

    CONSTRAINT pk_external_operation_audit_events
        PRIMARY KEY (event_id),

    CONSTRAINT ck_external_operation_audit_events_domain
        CHECK (domain IN ('product', 'payment', 'operational')),

    CONSTRAINT ck_external_operation_audit_events_action_code
        CHECK (length(action_code) BETWEEN 1 AND 80
               AND action_code = btrim(action_code)),

    CONSTRAINT ck_external_operation_audit_events_prior_status
        CHECK (
            prior_status IS NULL
            OR prior_status IN (
                'prepared', 'claimed', 'running', 'succeeded',
                'retryable_failure', 'unknown', 'needs_review', 'cancelled'
            )
        ),

    CONSTRAINT ck_external_operation_audit_events_resulting_status
        CHECK (resulting_status IN (
            'prepared', 'claimed', 'running', 'succeeded',
            'retryable_failure', 'unknown', 'needs_review', 'cancelled'
        )),

    CONSTRAINT ck_external_operation_audit_events_actor_ref_hash
        CHECK (actor_ref_hash IS NULL OR actor_ref_hash ~ '^[0-9a-f]{64}$'),

    CONSTRAINT ck_external_operation_audit_events_evidence_ref_hash
        CHECK (evidence_ref_hash IS NULL OR evidence_ref_hash ~ '^[0-9a-f]{64}$'),

    CONSTRAINT fk_external_operation_audit_events_operation
        FOREIGN KEY (operation_id)
        REFERENCES external_operations (operation_id)
        ON DELETE RESTRICT
        ON UPDATE RESTRICT
);

CREATE TABLE external_operation_notifications (
    notification_id UUID NOT NULL,
    operation_id UUID NOT NULL,
    notification_kind TEXT NOT NULL,
    recipient_ref_hash TEXT NOT NULL,
    template_key TEXT NOT NULL,
    created_at TEXT NOT NULL,
    delivered_at TEXT,
    delivery_unknown BOOLEAN NOT NULL,

    CONSTRAINT pk_external_operation_notifications
        PRIMARY KEY (notification_id),

    CONSTRAINT ck_external_operation_notifications_kind
        CHECK (length(notification_kind) BETWEEN 1 AND 80
               AND notification_kind = btrim(notification_kind)),

    CONSTRAINT ck_external_operation_notifications_recipient_hash
        CHECK (recipient_ref_hash ~ '^[0-9a-f]{64}$'),

    CONSTRAINT ck_external_operation_notifications_template_key
        CHECK (length(template_key) BETWEEN 1 AND 100
               AND template_key = btrim(template_key)),

    CONSTRAINT uq_external_operation_notifications_operation_kind
        UNIQUE (operation_id, notification_kind),

    CONSTRAINT fk_external_operation_notifications_operation
        FOREIGN KEY (operation_id)
        REFERENCES external_operations (operation_id)
        ON DELETE RESTRICT
        ON UPDATE RESTRICT,

    CONSTRAINT ck_external_operation_notifications_delivery_state
        CHECK (delivered_at IS NULL OR delivery_unknown IS FALSE)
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

CREATE FUNCTION reject_external_operation_audit_event_mutation()
RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = pg_catalog
AS $function$
BEGIN
    RAISE EXCEPTION 'external_operation_audit_events are immutable'
        USING ERRCODE = '55000';
END;
$function$;

CREATE TRIGGER trg_external_operation_audit_events_no_row_mutation
BEFORE UPDATE OR DELETE ON external_operation_audit_events
FOR EACH ROW
EXECUTE FUNCTION reject_external_operation_audit_event_mutation();

CREATE TRIGGER trg_external_operation_audit_events_no_truncate
BEFORE TRUNCATE ON external_operation_audit_events
FOR EACH STATEMENT
EXECUTE FUNCTION reject_external_operation_audit_event_mutation();
