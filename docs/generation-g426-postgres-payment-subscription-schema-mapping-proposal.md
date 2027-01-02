# G426 — PostgreSQL payment and subscription schema mapping proposal

Date: 2027-01-02
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Type: documentation-only mapping from existing commercial SQLite schema. No executable SQL or migration.

## 1. Purpose and boundary

G426 inventories the existing commercial tables required by the PostgreSQL payment, subscription and refund capability family. It is the prerequisite for implementing adapters against a stable schema contract.

Sources:
- `commercial_storage.py`, `init_commercial_db()` lines 160–285;
- payment intent, payment receipt, settlement, subscription and refund callsites in `commercial_storage.py`;
- `sqlite_payment_capabilities.py` payment/intent/inbox/settlement/refund/subscription adapters;
- `transaction_uow.py` capability protocols;
- G389 payment/subscription parity packet;
- G392 ExternalOperation mapping proposal;
- G425 payment lock mapping proposal.

This document does not authorize or create DDL, migrations, target inspection, grants, database access or runtime activation.

## 2. Existing SQLite source tables

The following commercial tables are directly required by the existing payment/subscription capability family:

| Table | Primary key | Columns from source declaration |
|---|---|---|
| `payment_intents` | `payload TEXT` | `user_id BIGINT NOT NULL`, `plan TEXT NOT NULL`, `currency TEXT NOT NULL`, `amount BIGINT NOT NULL`, `status TEXT NOT NULL`, `created_at TEXT NOT NULL`, `checkout_claimed_at TEXT`, `checkout_query_id TEXT`, `recurring_consent_version TEXT`, `recurring_consent_text_hash TEXT`, `recurring_consent_accepted_at TEXT`, `recurring_consent_action_id TEXT`, `recurring_consent_period_days BIGINT` |
| `payment_user_locks` | `user_id BIGINT` | persistent per-user payment serialization row; mapped separately in G425 |
| `payments` | `charge_id TEXT` | `payload TEXT NOT NULL`, `user_id BIGINT NOT NULL`, `plan TEXT NOT NULL`, `currency TEXT NOT NULL`, `amount BIGINT NOT NULL`, `status TEXT NOT NULL DEFAULT 'paid'`, `created_at TEXT NOT NULL`, `recurring_consent_version TEXT`, `recurring_consent_text_hash TEXT`, `recurring_consent_accepted_at TEXT`, `recurring_consent_action_id TEXT`, `recurring_consent_period_days BIGINT` |
| `telegram_subscription_chains` | `initial_charge_id TEXT` | `user_id BIGINT NOT NULL`, `invoice_payload TEXT NOT NULL`, `plan TEXT NOT NULL`, `currency TEXT NOT NULL`, `amount BIGINT NOT NULL`, `last_charge_id TEXT NOT NULL`, `starts_at TEXT NOT NULL`, `expires_at TEXT`, `auto_renew TEXT NOT NULL DEFAULT 'unknown'`, `state TEXT NOT NULL DEFAULT 'unknown'`, `review_reason TEXT`, `created_at TEXT NOT NULL`, `updated_at TEXT NOT NULL` |
| `subscription_cancel_confirmations` | `initial_charge_id TEXT` | `user_id BIGINT NOT NULL`, `admin_id BIGINT NOT NULL`, `created_at TEXT NOT NULL`, `status TEXT NOT NULL DEFAULT 'pending'`, `reviewed_by_admin_id BIGINT`, `reviewed_at TEXT` |
| `confirmed_payment_reviews` | `charge_id TEXT` | `user_id BIGINT NOT NULL`, `payload TEXT NOT NULL`, `currency TEXT NOT NULL`, `amount BIGINT NOT NULL`, `is_recurring INTEGER NOT NULL`, `is_first_recurring INTEGER`, `expires_at TEXT`, `reason TEXT NOT NULL`, `status TEXT NOT NULL DEFAULT 'needs_review'`, `created_at TEXT NOT NULL`, `resolved_at TEXT` |
| `telegram_payment_events` | `charge_id TEXT` | `user_id BIGINT NOT NULL`, `payload TEXT NOT NULL`, `currency TEXT NOT NULL`, `amount BIGINT NOT NULL`, `is_recurring INTEGER NOT NULL`, `is_first_recurring INTEGER`, `expires_at TEXT`, `status TEXT NOT NULL DEFAULT 'received'`, `failure_reason TEXT`, `received_at TEXT NOT NULL`, `processed_at TEXT` |
| `payment_recovery_confirmations` | `charge_id TEXT` | `user_id BIGINT NOT NULL`, `admin_id BIGINT NOT NULL`, `auto_renew INTEGER`, `created_at TEXT NOT NULL`, `status TEXT NOT NULL DEFAULT 'pending'` |
| `subscriptions` | `user_id BIGINT` | `plan TEXT NOT NULL`, `status TEXT NOT NULL`, `starts_at TEXT NOT NULL`, `expires_at TEXT NOT NULL`, `telegram_charge_id TEXT NOT NULL`, `auto_renew INTEGER NOT NULL DEFAULT 1`, `last_payment_charge_id TEXT NOT NULL DEFAULT ''`, `updated_at TEXT NOT NULL` |

## 3. PostgreSQL type mapping proposal

Preserve the current storage representation unless the adapter contract requires a native PostgreSQL type:

- BIGINT remains BIGINT.
- TEXT identifiers, statuses, plan codes, currencies, payloads, consent versions, hashes and timestamps remain TEXT.
- For the PostgreSQL `telegram_payment_events` mapping, `is_recurring` is BOOLEAN NOT NULL and `is_first_recurring` is nullable BOOLEAN. The adapter binds Python bool/None values explicitly. This is a deliberate PostgreSQL-native mapping of the existing SQLite 0/1/NULL contract.
- The legacy SQLite integer booleans in `confirmed_payment_reviews.is_recurring`, `confirmed_payment_reviews.is_first_recurring`, `payment_recovery_confirmations.auto_renew`, and `subscriptions.auto_renew` remain unresolved candidates for PostgreSQL BOOLEAN/nullable BOOLEAN. Each conversion must be explicit in its adapter bindings and verified against all consumers; do not silently mix Python bool and integer values.
- `telegram_subscription_chains.auto_renew` remains TEXT because it represents a tri-state string (including `unknown`), not a boolean.
- Keep all timestamps TEXT with the current UTC ISO serialization until a separate timestamp canonicalization migration is approved.
- Keep charge IDs and invoice payloads as TEXT in the legacy payment ledger. ExternalOperation identity aliases continue to store only versioned HMAC digests, never raw provider references or HMAC keys.

These are proposed PostgreSQL mappings, not executable DDL.

## 4. Index inventory in the existing source

The payment/subscription indexes explicitly created by `init_commercial_db()` are:

| Index | Table | Ordered columns / predicate |
|---|---|---|
| `idx_subscription_chains_user_state` | `telegram_subscription_chains` | `(user_id,state)` |
| `idx_subscription_chains_user_payload` | `telegram_subscription_chains` | `(user_id,invoice_payload)` |
| `idx_subscription_chains_last_charge` | `telegram_subscription_chains` | `(last_charge_id)` |
| `idx_telegram_payment_events_status_received` | `telegram_payment_events` | `(status,received_at)` |

The `action_plan_revisions`, `plan_diagnostic_links`, `action_tasks`, `financial_snapshots` and reminder tables are used by paid-plan/user-data workflows and belong to the separate G372 USER_DATA schema mapping. Do not duplicate them in a payment migration.

## 5. Existing uniqueness and relationship boundaries

- Preserve each source primary key exactly.
- The inspected SQLite declarations do not define foreign keys between these commercial tables. Do not invent cascading deletes or FK ownership in the PostgreSQL mapping without a separate reviewed decision.
- Payment charge IDs remain globally unique in `payments`, `confirmed_payment_reviews` and `telegram_payment_events` according to each table's own primary key.
- Subscription chain identity is `initial_charge_id`; `last_charge_id` is a lookup/indexed value, not the primary identity.
- One active invoice/checkout per user is enforced by transactional locking and intent-state logic, not by an invented uniqueness constraint.
- `payment_user_locks` rows are persistent serialization anchors; they are not lifecycle records and must not be cascaded away.

## 6. Capability-to-table dependency map

| Capability | Required tables |
|---|---|
| Payment intent reservation / checkout claim | `payment_user_locks`, `payment_intents`, `external_operations`, `external_operation_identity_aliases`, `external_operation_audit_events` |
| Payment inbox receipt / review | `telegram_payment_events`, `confirmed_payment_reviews` |
| Payment settlement / entitlement | `payment_user_locks`, `payment_intents`, `payments`, `telegram_payment_events`, `confirmed_payment_reviews`, `telegram_subscription_chains`, `subscriptions`, plus G372 plan/diagnostic tables |
| Refund | `payment_user_locks`, `payments`, `telegram_subscription_chains`, `subscriptions`, `external_operations`, aliases and audit |
| Subscription update receive/apply | dedicated subscription-update inbox schema (not present in this commercial DDL excerpt), `payment_user_locks`, `telegram_subscription_chains`, `payments`, `subscriptions`, `external_operations` |
| Subscription cancellation | `payment_user_locks`, `telegram_subscription_chains`, `subscriptions`, `subscription_cancel_confirmations`, `external_operations` |
| Admin payment recovery | `payment_user_locks`, `payment_recovery_confirmations`, `payments`, `telegram_subscription_chains`, `subscriptions`, `confirmed_payment_reviews` |

Subscription-update inbox has its own source-controlled SQLite v5 migration (G485) and is not to be silently conflated with `telegram_payment_events`. Its PostgreSQL mapping is specified below.

## 7. Subscription-update inbox mapping

The separate SQLite v5 migration defines two additional tables. Their PostgreSQL mapping must preserve the T1/T2 receipt contract and must not store raw invoice payloads.

### 7.1 `telegram_subscription_update_inbox`

| Column | Proposed PostgreSQL type | Nullability | Contract |
|---|---|---|---|
| `bot_identity` | TEXT | NOT NULL | trimmed, 1..80 chars |
| `update_id` | BIGINT | NOT NULL | non-negative; part of composite PK |
| `user_id` | BIGINT | NOT NULL | positive |
| `payload_digest` | TEXT | NOT NULL | lowercase SHA-256 hex |
| `digest_algorithm_version` | TEXT | NOT NULL | exact `hmac-sha256-v1` |
| `digest_key_version` | TEXT | NOT NULL | trimmed, 1..80 chars |
| `state` | TEXT | NOT NULL | `active`, `canceled`, `failed` |
| `received_at` | TEXT | NOT NULL | canonical UTC timestamp |
| `status` | TEXT | NOT NULL | `received`, `processed`, `needs_review`; default `received` |
| `chain_initial_charge_id` | TEXT | nullable | non-empty when present |
| `sequence_epoch` | BIGINT | nullable | positive when present |
| `failure_reason` | TEXT | nullable | preserve as stored diagnostic text |
| `processed_at` | TEXT | nullable | required when status is processed |

Primary key: (`bot_identity`, `update_id`).

Preserve the status/time relation: RECEIVED requires no processed_at; PROCESSED requires processed_at; NEEDS_REVIEW preserves the existing source allowance. Do not store raw invoice payloads.

### 7.2 `telegram_subscription_update_conflicts`

| Column | Proposed PostgreSQL type | Nullability | Contract |
|---|---|---|---|
| `bot_identity` | TEXT | NOT NULL | trimmed, 1..80 chars |
| `update_id` | BIGINT | NOT NULL | non-negative |
| `user_id` | BIGINT | NOT NULL | positive |
| `incoming_fingerprint` | TEXT | NOT NULL | lowercase SHA-256 hex |
| `received_at` | TEXT | NOT NULL | canonical UTC timestamp |

Primary key: (`bot_identity`, `update_id`, `incoming_fingerprint`).

### 7.3 Required indexes

Preserve the exact source order:
- `idx_telegram_subscription_update_inbox_user_status_received_update`: inbox (`user_id,status,received_at,update_id`);
- `idx_telegram_subscription_update_inbox_bot_user_received_update`: inbox (`bot_identity,user_id,received_at,update_id`);
- `idx_telegram_subscription_update_conflicts_bot_user_update`: conflicts (`bot_identity,user_id,update_id`).

The SQLite v5 migration is a source contract only. The PostgreSQL migration must be a separate additive artifact with its own immutable bytes, key, checksum and fingerprint scope.

## 8. Missing PostgreSQL schema artifacts

The current branch contains:
- G374 Authorization Fence SQL;
- G376 migration ledger SQL;
- G395 ExternalOperation schema SQL;
- G425 payment lock mapping proposal.

It does not contain a PostgreSQL migration/schema artifact for the nine commercial tables listed above. Therefore adapters depending on those tables may be designed and fake-driver tested, but they cannot be claimed PG17-integrated or runtime-ready. Do not write executable SQL or run migrations under this source-only authorization.

## 9. Next safe implementation sequence

1. Review G426 type choices, especially integer-to-BOOLEAN conversion and consent fields.
2. Implement payment inbox receipt adapter against the proposed table mapping.
3. Implement payment intent reservation and checkout claim with same-transaction ExternalOperation prepare.
4. Implement settlement only after G372 paid-plan table contracts are cross-checked.
5. Inventory the dedicated subscription-update inbox schema separately.
6. Implement refund and subscription application/cancellation in G422 dependency order.
7. Only after a separately approved schema/migration and disposable target, run PG17 integration and concurrency/failure-injection tests.

## 10. Non-actions

- The T1 payment event adapter source and fake-driver tests are recorded in G427; they are not PG17 integration evidence.
- No executable PostgreSQL DDL or migration was authored.
- No Neon/PostgreSQL connection or catalog inspection occurred.
- No roles, grants, data, seeds, backfills or schema objects were changed.
- No tests or GitHub Actions were run.
- No runtime backend/configuration, merge, PR or deployment was changed.

## 11. Verdict

G426 establishes the table-level mapping required to begin source-only PostgreSQL payment adapters without guessing table names or silently altering existing storage semantics. The full payment/subscription family remains NOT READY until its schema artifacts, adapters, complete purpose-bound composition and PostgreSQL 17 integration evidence are available.
