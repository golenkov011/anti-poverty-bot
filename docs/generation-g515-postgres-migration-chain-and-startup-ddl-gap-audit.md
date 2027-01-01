# G515 — PostgreSQL migration-chain and startup-DDL gap audit

Date: 2027-01-02  
Repository: golenkov011/anti-poverty-bot  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Inputs: G375, G376, G377, G378, G381, G387, G390, G391, G395, G396, G514.  
Scope: read-only source audit and dependency plan. No code, tests, SQL, manifest, database, Actions, runtime, merge or deployment changed.

## 1. Executive result

The checked-in PostgreSQL migration chain currently has two approved-for-design-only schema transitions:

- version 0 → 1: G374 Authorization Fence;
- version 1 → 2: G395 ExternalOperation schema.

The G376 ledger bootstrap is a separate baseline operation and is not self-recorded. Both migrations and the ledger bootstrap remain **NOT AUTHORIZED FOR EXECUTION**. The manifest v2 explicitly records that status and its exact artifact checksums.

This chain does **not** cover the current application schema created or mutated by normal startup. G390 inventories a materially larger surface:
- 2 base tables from `storage.init_db()`;
- 23 commercial tables;
- 9 commercial indexes;
- 16 additive column changes;
- 3 data backfills;
- a separately guarded legacy money conversion;
- hard-coded `public` namespace introspection.

Therefore, the PostgreSQL ledger currently describes only the initial infrastructure foundation, not a complete deployable application schema. It is unsafe to infer that G374 + G395 are sufficient to activate any PostgreSQL application path.

## 2. Exact current migration chain

Source inspected:
- `migrations/postgres_schema_migrations_ledger_v1.sql`;
- `migrations/postgres_user_authorization_fence_v1.sql`;
- `migrations/postgres_external_operation_schema_v2.sql`;
- `migrations/postgres_migration_manifest_v1.json`;
- `migrations/postgres_migration_manifest_v2.json`;
- G376 owner approval record;
- G395 implementation report;
- G396 fingerprint v2 contract.

| Component | Version / key | Source artifact | Raw-byte SHA-256 | Status |
|---|---|---|---|---|
| Ledger bootstrap | baseline 0, not self-recorded | `postgres_schema_migrations_ledger_v1.sql` | `ac49351b99cda9a74553dbad79a5a3b3643997a318381367b9dcdc70d3046a57` | Approved immutable source artifact; target bootstrap not authorized |
| Authorization Fence | 0 → 1, `g374_user_authorization_fence` | `postgres_user_authorization_fence_v1.sql` | `e1bba4f729146cb9c05fa682cc42da7cd5902000f645abac383b25b438fa939f` | Approved immutable source artifact; migration not authorized |
| ExternalOperation | 1 → 2, `g395_external_operation_schema` | `postgres_external_operation_schema_v2.sql` | `d907fe6047d8675c00432944f5f305278232a98c2b0ac1faf1d343b0b8145e3a` | Approved immutable source artifact; migration not authorized |

The v2 manifest is the current combined chain. The v1 manifest is a historical one-migration snapshot and must not be used as the current complete chain after G395.

G396 fingerprints exactly six infrastructure tables, 57 constraints, 18 indexes, two trigger functions and four triggers. This is intentionally a scoped fingerprint. It is not a fingerprint of all application data tables, and STRUCTURE_MATCH for this scope cannot imply application-schema readiness.

## 3. Application schema surface missing from the migration chain

G390 statically inspected `main.py`, `storage.py` and `commercial_storage.py` at its recorded baseline and identified:

### 3.1 Base storage
- `user_answers`;
- `diagnostic_progress`.

### 3.2 Commercial tables (23)
- `payment_intents`;
- `payment_user_locks`;
- `payments`;
- `telegram_subscription_chains`;
- `subscription_cancel_confirmations`;
- `confirmed_payment_reviews`;
- `telegram_payment_events`;
- `payment_recovery_confirmations`;
- `subscriptions`;
- `financial_snapshots`;
- `action_tasks`;
- `task_schedule_events`;
- `action_plan_revisions`;
- `plan_diagnostic_links`;
- `user_reminders`;
- `task_reminders`;
- `ai_consents`;
- `privacy_acceptances`;
- `terms_acceptances`;
- `ai_usage`;
- `expense_breakdowns`;
- `ai_request_reconciliation_confirmations`;
- `ai_requests`.

### 3.3 Indexes and schema evolution
G390 found nine commercial indexes and sixteen additive column changes. The three reminder/task revision columns added by the later SQLite O480-03 decision are additionally mapped in G510 and must be included in the future PostgreSQL schema contract. They are not covered by the current v2 manifest.

### 3.4 Backfills
The ordinary startup path performs three data writes:
1. creates task reminders for pre-existing open tasks;
2. assigns legacy `plan_id` values to action tasks with an empty plan ID;
3. backfills `subscriptions.last_payment_charge_id` from the latest paid payment.

These are not schema creation statements; they are data migrations with independent preconditions and postconditions. They must be versioned and verified separately. They must not be copied into an unbounded startup initializer.

### 3.5 Legacy money migration
`storage.init_db()` also invokes a separately guarded legacy ruble-to-kopeck migration check. Even though actual conversion requires the explicit legacy migration flag, its current location in normal initialization is part of the startup boundary and must be extracted into an explicit migration operation.

## 4. Critical runtime and namespace incompatibility

G390 records that normal startup calls `storage.init_db()` and `commercial_storage.init_commercial_db()` before Telegram polling. The latter performs table/index creation, additive ALTERs, introspection and backfills.

This conflicts with G378/G381 least-privilege intent: the bot runtime must not own schema objects or possess broad CREATE/ALTER privileges. Giving the runtime those privileges is not an acceptable shortcut.

The source also hard-codes `table_schema='public'` in seven commercial introspection paths and `public.user_answers` in the base money migration. G378 has not approved an exact target schema name. Replacing `public` by string interpolation would introduce an identifier-safety and target-selection problem, not solve it.

The required architecture remains:
1. a separately invoked migration/bootstrap executor;
2. read-only startup readiness against an exact approved schema/target;
3. least-privilege bot runtime;
4. separately scoped operator/worker access where needed.

Normal startup must not create tables, alter columns, backfill rows or silently repair schema.

## 5. Reconciled interpretation of G514

G514 correctly states that no complete application PostgreSQL schema artifact exists. The following precision is important:

- G374, G376 and G395 **do** provide immutable source artifacts for the six-table infrastructure scope.
- G395 is not merely a mapping proposal; its PostgreSQL 17 DDL and manifest v2 identity exist and were owner-approved for source/design use only.
- G426 and G510 are logical mapping proposals for payment/subscription and revision fields, not physical PostgreSQL DDL.
- G372 describes the USER_DATA schema declared by shared application source, but that shared DDL is currently executed by startup and is not represented by the immutable PostgreSQL migration chain.
- No live database catalog was inspected. No statement here asserts that any of these objects exist in Neon or production.

This clarification does not change G514's NOT READY conclusion.

## 6. Recommended future migration decomposition

Do not create one giant migration that copies all startup SQL. Subject to later schema/runner/target approvals, the next design should divide the missing application schema by dependency and rollback boundary:

| Proposed work package | Scope | Dependencies / restrictions |
|---|---|---|
| A. Base diagnostic schema | `user_answers`, `diagnostic_progress`, money-column contract | G374 fence semantics; separate legacy money migration; preserve integer kopeck representation |
| B. USER_DATA core | privacy/terms/AI consent, snapshots, tasks, plan history, diagnostic links, expense breakdowns | G372 mapping; G510 revision columns; complete fence bootstrap and deletion semantics |
| C. Reminder schema | user/task reminders, schedule events, occurrence/outbox state and indexes | O480/G469 ownership split; do not merge source occurrence identity with ExternalOperation lease ownership |
| D. Payment core | payment intents, persistent payment locks, payments, subscriptions, chains, event inbox, reviews and recovery/cancellation confirmations | G425/G426/G427; G513 exact state-machine contract; preserve bool/int/TEXT tri-state mappings |
| E. Subscription update inbox | `telegram_subscription_update_inbox` and conflict table | G485 T1/T2 receipt contract; separate from `telegram_payment_events` |
| F. AI usage and reconciliation | `ai_usage`, `ai_requests`, reconciliation confirmations | G498/G506 source-to-SQL manifest; budget/consent/evidence semantics |
| G. Data backfills | three G390 backfills and any approved legacy conversion | Each receives exact precondition, row-count bounds, idempotency, postcondition and unknown-outcome recovery |
| H. Final schema inventory | combined manifest and G396+ structural fingerprint revision | Only after all immutable migration bytes and PostgreSQL 17 catalog golden values are approved |

This is a dependency proposal, not assignment of migration keys or versions. Do not assume the next version numbers or create migration manifest entries until each physical artifact is reviewed and immutable.

## 7. Mandatory gates before implementation or execution

### Source/design gates
- finish table/column/type/default/nullability/index/constraint crosswalk for every application table;
- resolve the exact target schema namespace and identifier-safe SQL strategy;
- reconcile G372, G426, G485, G510, G513, G498 and existing startup SQL;
- define FK candidates only after ownership, orphan and deletion-order evidence;
- define migration keys, predecessor/result versions and exact-byte checksums only after artifacts are approved;
- update the G396 structural inventory for every newly approved object.

### Separate owner approvals
- physical DDL authoring scope;
- migration runner implementation;
- exact isolated PostgreSQL 17 target and schema;
- backup/recovery and target identity;
- catalog inspection and PG17 integration tests;
- role names, ownership, grants and security readiness;
- migration execution and any production switch.

No approval is implied by this audit.

## 8. Non-actions

No application code, test, SQL, DDL, manifest, checksum or migration artifact changed. No database, Neon, SQLite, Infrlo or production target was accessed. No roles/grants, provider, Telegram or AI service was touched. No pytest, compile or GitHub Actions run. No runtime configuration, backend selection, payment enablement, merge, PR or deployment occurred.

## 9. Final verdict

The source-controlled PostgreSQL chain is a valid, narrowly scoped infrastructure foundation at schema version 2, not a complete application schema. The ordinary startup path still contains DDL and data backfills incompatible with least-privilege runtime. PostgreSQL application support and payment settlement remain **NOT READY / FAIL CLOSED**.

The next safe step is a complete source-only application schema crosswalk and migration decomposition review. Implementation and target execution remain separate approval gates.
