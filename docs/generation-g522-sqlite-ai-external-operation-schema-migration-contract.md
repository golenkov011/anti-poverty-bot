# G522 — SQLite AI ExternalOperation schema migration: source audit and implementation contract

Status: DESIGN / SOURCE AUDIT ONLY. No DDL, migration manifest, database, runtime, or production configuration changes are authorized by this document.

## 1. Purpose

Prepare the smallest safe SQLite schema increment that allows AI dispatch to use the existing ExternalOperation ledger without weakening PRODUCT, PAYMENT, or OPERATIONAL constraints. This is a prerequisite to a persistent AI_DISPATCH capability, not a claim that AI dispatch is implemented.

## 2. Current schema facts

The current SQLite migration manifest ends at schema version 6. The explicit migration runner verifies artifact SHA-256 values and the contiguous migration receipt chain; ordinary application startup is read-only and does not apply migrations.

The v1 ExternalOperation schema constrains the domain in three tables:
- `external_operations`
- `external_operation_identity_aliases`
- `external_operation_audit_events`

The v3 migration rebuilt `external_operations` to preserve the special reminder-operation scope. Its current domain CHECK still admits only `product`, `payment`, and `operational`. The identity-alias and audit-event domain CHECK constraints also still admit only those three values.

The identity-alias table already has the required per-user HMAC identity shape: positive `user_id`, provider, operation type, digest, algorithm version, key version, and a composite primary key. AI aliases can use that shape without storing Telegram chat/message identifiers in clear text.

The operation envelope currently permits nullable `user_id`, but its domain/generation CHECKs allow null ownership only for OPERATIONAL. AI needs a narrowly specified exception: `domain='ai'`, `generation_id IS NULL`, no raw external-reference fields, and nullable `user_id` only after approved anonymization. New AI operations must be created with a positive user owner.

The operation table is referenced by both the alias and audit tables and by `reminder_deliveries.external_operation_id`. The existing v3 migration disables FK enforcement before `BEGIN IMMEDIATE`, rebuilds the parent table, runs `PRAGMA foreign_key_check` before commit, and restores FK enforcement afterwards. A new migration must preserve that exact transactional discipline and all existing reminder references.

## 3. Required v7 constraints

### 3.1 external_operations

Add `ai` to the domain CHECK, without changing existing domain values.

Keep the existing PRODUCT, PAYMENT, and OPERATIONAL scope rules unchanged, including the OPERATIONAL `telegram_reminder_send` exception.

Add an AI-specific rule:
- `domain='ai'` requires `generation_id IS NULL`.
- All three raw external-reference fields must be NULL.
- `user_id` is a positive integer for a newly prepared operation.
- `user_id IS NULL` is permitted only as the anonymized retained-operation state.
- Existing status, lease, fencing, completion, fingerprint, and timestamp constraints remain unchanged.

Because SQL CHECK constraints cannot distinguish a newly inserted anonymized row from a retained row, application capability methods must enforce that insertion always begins with a non-null owner. The database-level nullable owner rule exists solely to permit the approved anonymization transition.

### 3.2 external_operation_identity_aliases

Add `ai` to the domain CHECK only. Keep `user_id NOT NULL`, the current composite primary key, operation FK, and RESTRICT behavior.

On AI consent revoke or account close, delete the user's AI identity aliases in the same transaction that revokes consent / performs approved anonymization. This prevents later re-association by the Telegram-message HMAC alias. Do not retain raw Telegram IDs.

### 3.3 external_operation_audit_events

Add `ai` to the domain CHECK only. Preserve the immutable audit contract, operation FK, action/status checks, and existing triggers. AI audit fields must contain only operation IDs, fixed action codes, statuses, timestamps, and approved hashes. Never store prompt, financial profile, response, Telegram IDs, or HMAC key material.

### 3.4 Existing references and indexes

Preserve every existing index, trigger, foreign key, and row exactly during table rebuild. In particular:
- `reminder_deliveries.external_operation_id -> external_operations.operation_id` remains ON DELETE RESTRICT.
- Existing identity aliases and audit rows remain attached to their original operation IDs.
- Existing reminder and payment records are copied without semantic changes.
- No migration may delete or rewrite existing operation records to make AI constraints fit.

## 4. Migration execution contract

The v7 artifact must be immutable and included in the manifest with:
- migration key `20270103_001_sqlite_ai_external_operation_domain`
- predecessor version 6
- schema version 7
- exact SHA-256 of the committed artifact bytes.

The migration must run only through the explicit SQLite bootstrap/migration command, never ordinary worker startup. It must use the existing runner's single `BEGIN IMMEDIATE` transaction and immutable receipt insertion. If rebuilding parent/child tables requires FK enforcement to be disabled, do so before BEGIN and run `PRAGMA foreign_key_check` before COMMIT. Any error must roll back both DDL and receipt. Do not execute this migration against production without separate explicit approval.

## 5. Required tests before committing the migration

Use focused migration tests first. They must prove:

1. A v6 database upgrades to v7 and the manifest checksum matches exact artifact bytes.
2. Existing PRODUCT, PAYMENT, and OPERATIONAL rows preserve every field and status.
3. Existing reminder operation rows and `reminder_deliveries` foreign keys survive the parent-table rebuild.
4. Existing identity aliases and audit events survive unchanged.
5. AI rows with a generation ID or raw reference fields are rejected.
6. New AI rows with a valid user owner and no raw reference fields are accepted.
7. AI rows with a null user owner can only be produced by the explicit anonymization method, not by the prepare/insert capability.
8. AI aliases are accepted while the owner link exists and deleted on AI revoke/account-close anonymization.
9. AI audit events are accepted and remain immutable.
10. Invalid domain values remain rejected in all three rebuilt tables.
11. `PRAGMA foreign_key_check` is empty after migration.
12. A failed migration rolls back all schema changes and does not append a v7 receipt.
13. Re-running bootstrap on an already-v7 database is idempotent and verifies the exact receipt chain.
14. A v6 checksum mismatch, unknown receipt, or partial schema fails closed.

A full-suite run is still required after focused migration tests. Existing fast `user_data` workflow is not a substitute for migration tests or the full Python suite.

## 6. AI_DISPATCH capability boundary after v7

The migration alone must not enable provider calls. The next code increment is a dedicated AI_DISPATCH UoW/capability with this order:

1. Begin caller-owned write transaction.
2. Lock the user's Authorization Fence.
3. Verify the fence is open, current privacy consent exists, AI consent exists, and paid entitlement is current.
4. Resolve all retained HMAC aliases. Same identity + same fingerprint returns the existing operation; a fingerprint conflict fails closed.
5. Atomically insert the PREPARED operation, aliases, and minimal audit evidence.
6. Reserve per-user quota and project-wide budget in the same transaction using durable project-owned accounting, not sums of deletable per-user `ai_usage` rows.
7. Persist the invocation marker / RUNNING transition before provider I/O.
8. Only a uniquely claimed, durably RUNNING operation may proceed to the provider. Any crash/timeout after this point is UNKNOWN unless trusted evidence proves no request was sent. Never automatically repeat an uncertain provider call.
9. Settle cost evidence and operation state through a separate caller-owned fenced transaction.
10. Revoke/close removes user content and AI aliases, nulls the AI operation's user link, and retains only minimum technical evidence under a separately approved retention policy.

The current `SQLiteUserDataAIConsentCapability` is not an AI_DISPATCH capability: `reserve_ai_request` generates a new random request ID per call, checks the global budget through `ai_usage`, and `authorize_ai_dispatch` is a read/check rather than a durable invocation marker. It must not be relabeled as idempotent dispatch.

## 7. Explicit non-goals

This document does not:
- implement or enable the AI handler path;
- select a retention duration;
- select or change provider, model, route, tariffs, user quotas, global budget, or currency;
- add credentials or make live provider calls;
- apply a migration to any database;
- change production configuration, merge, or deploy;
- declare commercial readiness.

## 8. Source files audited

- `migrations/sqlite_manifest.json`
- `migrations/sqlite_external_operation_schema_v1.sql`
- `migrations/sqlite_reminder_occurrence_external_operation_v3.sql`
- `sqlite_migrations.py`
- `bootstrap_sqlite.py`
- `external_operation.py`
- `sqlite_user_data_capabilities.py`
- `sqlite_payment_capabilities.py`
- `transaction_manager.py`
- `transaction_uow.py`

