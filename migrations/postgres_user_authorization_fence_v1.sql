-- PostgreSQL schema artifact: UserAuthorizationFence.
-- Generation: G374.
-- Scope: additive table definition only; no data backfill or bootstrap.
-- Encoding contract: UTF-8 without BOM, LF line endings. Any future migration
-- receipt must hash these exact immutable bytes.
--
-- This artifact is deliberately limited to the approved O372A-01 representation
-- and row-local domain invariants. It does NOT create schema_migrations, assign
-- a migration key/version, inspect existing rows, seed fences, or implement a
-- migration runner/lock/recovery protocol. Those PostgreSQL-specific physical
-- migration-ledger decisions remain a separate review gate.
--
-- Apply only through a separately approved migration process against one exact
-- isolated target after checksum, target identity, backup and recovery approval.
-- Do not execute this file directly against production or an unapproved target.
--
-- Bootstrap policy (O372A-02/O372A-03) is intentionally not implemented here:
-- every candidate user must start blocked at version zero; no legacy consent row
-- may automatically restore authorization. Candidate inventory and insertion
-- require a separately approved target-specific migration step.

CREATE TABLE user_authorization_fences (
    user_id BIGINT NOT NULL,
    authorization_version BIGINT NOT NULL,
    dispatch_blocked BOOLEAN NOT NULL,
    reason TEXT,
    updated_at TEXT NOT NULL,

    CONSTRAINT pk_user_authorization_fences
        PRIMARY KEY (user_id),

    CONSTRAINT ck_user_authorization_fences_user_id_positive
        CHECK (user_id > 0),

    CONSTRAINT ck_user_authorization_fences_version_nonnegative
        CHECK (authorization_version >= 0),

    CONSTRAINT ck_user_authorization_fences_reason
        CHECK (
            reason IS NULL
            OR reason IN (
                'privacy_revoke',
                'ai_revoke',
                'account_close',
                'authorized_restore'
            )
        ),

    CONSTRAINT ck_user_authorization_fences_initial_state
        CHECK (
            authorization_version <> 0
            OR (dispatch_blocked IS TRUE AND reason IS NULL)
        ),

    CONSTRAINT ck_user_authorization_fences_transition_state
        CHECK (
            authorization_version = 0
            OR reason IS NOT NULL
        ),

    CONSTRAINT ck_user_authorization_fences_reason_matches_block
        CHECK (
            reason IS NULL
            OR (reason = 'authorized_restore' AND dispatch_blocked IS FALSE)
            OR (
                reason IN ('privacy_revoke', 'ai_revoke', 'account_close')
                AND dispatch_blocked IS TRUE
            )
        )
);

-- The PRIMARY KEY creates the required unique btree access path for exact
-- per-user fence lookup/locking. No secondary index is justified for this
-- one-row-per-user table by the approved G372-A query matrix.
