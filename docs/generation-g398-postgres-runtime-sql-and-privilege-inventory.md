# G398 — PostgreSQL runtime SQL and privilege inventory

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: G371, G382, G383, G381, G397
Scope: source-derived inventory and readiness audit only; no GRANT SQL, database access, catalog inspection, SQL execution or runtime changes.

## 1. Purpose and status

G398 advances the source-only work proposed by G397. It traces the current runtime entry point, persistence modules, capability boundaries and SQL operations visible in the active branch.

**Status: SOURCE_INVENTORY_V1 — NOT A COMPLETE COLUMN-LEVEL PRIVILEGE MANIFEST — NOT AUTHORIZED FOR GRANTS OR DATABASE ACCESS.**

The inventory deliberately separates:
- schema initialization/migration work;
- ordinary direct SQL paths;
- purpose-bound USER_DATA and payment UoW capabilities;
- SQLite-only adapters;
- PostgreSQL work that is not implemented.

A regex-derived operation inventory is a discovery aid, not proof that every dynamic, nested or compatibility SQL path has been found. The table-operation summary below must not be used to generate GRANT statements.

## 2. Source snapshot inspected

Active branch: `integration/final-diagnostic-polling-postgres-2026-12-21`.

| File | Blob SHA | Source role |
|---|---|---|
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` | Process startup and worker orchestration |
| `storage.py` | `48ba643d98877337b749c687cffdd70456231a0c` | Core diagnostic persistence and backend selection |
| `commercial_storage.py` | `f9f7f9beb98b76ed14f79e21e860bc6cefec0dff` | Commercial schema initialization and legacy/direct persistence functions |
| `bot.py` | `e962e46227b377bfe9b0511751ac7d0f7d8f497b` | Diagnostic, privacy, history and account-close handlers |
| `commercial.py` | `818bf7c2d5bb434e8432f79e1f141365acb7f225` | Payments, subscriptions, paid follow-up, reminders and AI handlers |
| `transaction_uow.py` | `046d6f5a2cf9988628820a004fe50703cd9231b9` | Backend-neutral purpose/capability contracts |
| `transaction_manager.py` | `718450e018c65499245fdd8e4fc0ca99416ded4f` | Purpose-bound UoW composition |
| `postgres_transaction_session.py` | `b1a713353d8bea847523b85c6d75e9037fa5b3a5` | PostgreSQL transaction session/factory only |
| `sqlite_payment_capabilities.py` | `01b2fff1ad5b30e1bd710d952969adffd8a29299` | SQLite payment, fence, ExternalOperation and readiness adapters |
| `sqlite_transaction_session.py` | `4af39805fa06fef702463376f2755a6b3fadbb6f` | SQLite session/factory |
| `sqlite_user_data_capabilities.py` | `4ab47c1ffdb3b70d88c1a43fc26f3c3f369aefe4` | SQLite USER_DATA capability adapters |

The four additional SQLite USER_DATA adapters imported by `sqlite_payment_capabilities.py` are:
- `sqlite_user_data_reminder_capability.py`;
- `sqlite_user_data_expense_capability.py`;
- `sqlite_user_data_diagnostic_finalization.py`;
- `sqlite_transaction_lock_order.py`.

Their existence and import relationship were confirmed from the adapter module. This generation did not complete a method-by-method SQL review of each of those four files.

## 3. Startup and schema mutation findings

### 3.1 Exact startup order

`main.py` imports `init_db` and `init_commercial_db`. During `main()`, after BOT_TOKEN validation and before constructing the Telegram Bot/session, it calls:

1. `init_db()`;
2. `init_commercial_db()`;
3. only then constructs the Telegram Bot, Dispatcher and starts polling/reminder workers.

Therefore schema initialization is on the normal production process startup path, not an isolated migration command.

### 3.2 Core storage initialization

`storage.py:init_db()` opens `get_db()` and:
- creates `user_answers` when needed;
- on PostgreSQL invokes `_migrate_postgres_money_schema()`;
- creates `diagnostic_progress`;
- commits the initialization connection.

The PostgreSQL money-schema migration inspects `information_schema.columns` with `table_schema='public'` and can rename columns, drop defaults, alter types, set NOT NULL and set defaults. This is DDL on normal startup and is hard-coded to `public`.

The module also retains SQLite-specific schema inspection/rebuild logic using `sqlite_master` and `PRAGMA`. Those branches must not be treated as PostgreSQL behavior.

### 3.3 Commercial storage initialization

`commercial_storage.py:init_commercial_db()` opens the same general `get_db()` path and:
- creates 23 commercial tables;
- creates nine declared indexes in its schema statement list;
- backfills `task_reminders` from open `action_tasks`;
- inspects PostgreSQL columns through `information_schema.columns`, again hard-coded to `table_schema='public'`;
- conditionally ALTERs `action_tasks`, `user_reminders`, `payment_recovery_confirmations`, `payment_intents`, `subscriptions`, `payments` and `ai_usage`;
- backfills `action_tasks.plan_id` and `subscriptions.last_payment_charge_id`;
- commits the connection.

This combines schema DDL, compatibility migration and data backfill with application startup. A restricted runtime role cannot safely be granted broad DDL to accommodate this design. The initialization/migration responsibilities must be separated from runtime operation before a least-privilege PostgreSQL role can be finalized.

### 3.4 Backend selection

`storage.py` owns the shared `get_db()` backend selection. The module documents that the presence of `DATABASE_URL` alone does not switch production storage. The production backend selection and explicit migration-allowance policy must be preserved; no automatic backend switch is authorized by G398.

## 4. Application table inventory

The inspected schema initializer declares 2 core tables and 23 commercial tables. G374/G376/G395 add 6 migration-managed infrastructure tables. This is a source inventory of the currently identified groups, not a claim that every repository SQL object has been enumerated.

### 4.1 Core diagnostic tables

| Table | Observed SQL operations | Notes |
|---|---|---|
| `user_answers` | SELECT, INSERT, UPDATE, DELETE | Profile/diagnostic answers; includes PostgreSQL-specific money-schema migration DDL. |
| `diagnostic_progress` | SELECT, INSERT, DELETE | In-progress questionnaire state; progress payload and ownership checks are in storage/UoW paths. |

### 4.2 Commercial tables

The following operations were detected in SQL text in `commercial_storage.py`. Operations implemented through SQLite capability adapters may not appear in this legacy-module scan. SELECT may include joins/subqueries and is not a column-level projection.

| Table | Detected operations in `commercial_storage.py` |
|---|---|
| `payment_intents` | SELECT, INSERT, UPDATE, ALTER |
| `payment_user_locks` | SELECT, INSERT |
| `payments` | SELECT, INSERT, UPDATE, ALTER |
| `telegram_subscription_chains` | SELECT, INSERT, UPDATE |
| `subscription_cancel_confirmations` | SELECT, INSERT, UPDATE, DELETE |
| `confirmed_payment_reviews` | SELECT, INSERT, UPDATE |
| `telegram_payment_events` | SELECT, INSERT, UPDATE |
| `payment_recovery_confirmations` | SELECT, INSERT, UPDATE, DELETE, ALTER |
| `subscriptions` | SELECT, INSERT, UPDATE, ALTER |
| `financial_snapshots` | SELECT, INSERT, DELETE |
| `action_tasks` | SELECT, INSERT, UPDATE, ALTER |
| `task_schedule_events` | SELECT, INSERT |
| `action_plan_revisions` | SELECT, INSERT |
| `plan_diagnostic_links` | No operation reliably classified by the bounded lexical scan; SQL references and capability paths require a dedicated follow-up. |
| `user_reminders` | SELECT, INSERT, UPDATE, ALTER |
| `task_reminders` | SELECT, INSERT, UPDATE |
| `ai_consents` | SELECT, INSERT, DELETE |
| `privacy_acceptances` | SELECT detected in this module; lifecycle capability performs writes through a separate adapter. |
| `terms_acceptances` | SELECT, INSERT |
| `ai_usage` | SELECT, INSERT, UPDATE, ALTER |
| `expense_breakdowns` | SELECT, INSERT, DELETE |
| `ai_request_reconciliation_confirmations` | SELECT, INSERT, UPDATE, DELETE |
| `ai_requests` | SELECT, INSERT, UPDATE |

The scan is intentionally conservative about missing operations: an absent verb in this table does not prove that the operation is unnecessary. In particular, UoW adapters, nested queries, dynamic SQL, compatibility functions and future call paths must be inspected separately.

### 4.3 Migration-managed infrastructure tables

G396 fingerprints exactly these six tables:
- `user_authorization_fences`;
- `schema_migrations`;
- `external_operations`;
- `external_operation_identity_aliases`;
- `external_operation_audit_events`;
- `external_operation_notifications`.

The SQLite implementation uses `sqlite_payment_capabilities.py` for Authorization Fence, payment, refund, subscription update/cancellation, ExternalOperation and readiness capabilities. Its required-table list includes the six migration-managed tables above.

The source-level role boundaries are not uniform:
- `schema_migrations` is an immutable migration receipt ledger; runtime must not insert/update/delete/truncate it.
- `external_operation_audit_events` is immutable evidence; runtime mutation is prohibited by its schema trigger contract.
- ExternalOperation operational tables require narrowly scoped insert/read/update behavior through the corresponding capabilities, not blanket table access.
- `user_authorization_fences` must be accessed through the ordered/fenced capability contract; exact runtime DML privileges remain unresolved.
- `external_operation_identity_aliases` and `external_operation_notifications` require method-level access mapping before any privilege decision.

No grants are proposed here.

## 5. Runtime call paths and capability boundaries

### 5.1 Core bot handlers

`bot.py` imports direct core storage functions (`save_user`, progress serialization/deserialization and progress persistence) and selected commercial functions. It also uses purpose-bound operations for:
- diagnostic finalization;
- privacy acceptance/revocation;
- financial-history retrieval;
- account-close fence, cancellation proof and finalization.

The account-close flow is not equivalent to a general-purpose DELETE grant. It is a multi-step, fenced workflow and must retain the exact capability/transaction boundary.

### 5.2 Commercial handlers

`commercial.py` imports both direct legacy storage helpers and dedicated services/UoW wrappers. The visible call families include:
- payment intent reservation and checkout claim;
- durable Telegram payment inbox receipt and fenced settlement;
- subscription update inbox/application and cancellation;
- refund and payment reconciliation;
- external-operation queue/review;
- AI request reservation, dispatch/delivery authorization and reconciliation;
- expense-breakdown save/read/delete;
- task/plan/progress operations;
- reminder settings and reminder delivery;
- privacy/terms/AI consent checks.

This is not one uniform permission set. Inbox receipt, payment settlement, refund, subscription cancellation, readiness and USER_DATA are distinct transaction purposes and expose different capability sets.

### 5.3 Purpose-bound UoW

`transaction_uow.py` and `transaction_manager.py` define separate capability compositions for:
- USER_DATA;
- payment PREPARE/CLAIM/FINALIZE/RECONCILE;
- payment REFUND;
- payment inbox receive;
- subscription-update inbox receive;
- subscription-update application;
- subscription cancellation;
- read-only READINESS.

The composition layer intentionally avoids exposing a raw connection. The PostgreSQL session/factory exists, but this is not evidence that PostgreSQL capability adapters exist.

### 5.4 Backend adapter gap

`commercial_storage.py:_user_data_transaction_manager()` explicitly rejects every backend other than SQLite with:
`PostgreSQL user-data lifecycle adapter is not implemented; operation refused`.

It then imports `create_sqlite_transaction_manager` from `sqlite_payment_capabilities.py`.

The inspected adapter graph contains SQLite implementations for the USER_DATA and payment capability families. The repository's PostgreSQL transaction session/factory provides connection and transaction lifecycle, not the ten PostgreSQL USER_DATA adapters, payment adapters, ExternalOperation repositories or readiness/security collectors needed for production.

Consequently, do not infer PostgreSQL runtime readiness from the existence of `postgres_transaction_session.py`.

## 6. Locking, transaction and external-call boundaries

The capability contracts and source modules establish these design requirements:
- one physical connection per UoW/session;
- purpose validation before capabilities are exposed;
- one transaction boundary per composed UoW;
- Authorization Fence lock before same-user payment lock where the workflow requires both;
- payment user lock serializes payment-domain writes;
- receipt-only inbox transactions do not receive entitlement mutation capabilities;
- external Telegram/provider calls occur outside database transactions, with durable operation state before dispatch and evidence-based finalization/reconciliation;
- read-only readiness has no write-capable capability;
- commit outcome uncertainty must not be retried as if the transaction definitely failed.

G398 does not claim that all existing direct legacy helpers have been migrated to these UoWs. The remaining direct SQL surface in `commercial_storage.py` is a material audit and privilege-design concern.

## 7. Permission manifest status

A safe PostgreSQL runtime permission manifest is **NOT READY**.

Still required before any GRANT design:
1. complete method-by-method SQL review of all SQLite adapters and their table/column projections;
2. full call graph from handlers, workers, admin commands and scheduled paths to each storage function;
3. classification of every direct `commercial_storage.py` function as active, compatibility-only or unused, with evidence;
4. complete SQL inventory including dynamic fragments, CTEs, joins, nested subqueries, column-level writes and conflict clauses;
5. exact table/column/action requirements per capability and transaction purpose;
6. sequence, function, type, temporary-object and schema privileges, if any;
7. a separate migration/bootstrap identity and a read-only startup/readiness identity;
8. removal of normal-startup DDL and data backfill from the application runtime;
9. namespace-safe SQL and replacement of hard-coded `public` assumptions;
10. owner approval of the final target-specific permission manifest.

Do not generate `GRANT` statements from the operation summary in §4.

## 8. Blocking architecture findings

### B398-01 — Startup DDL conflicts with least privilege

The normal worker startup path invokes two schema initializers that create and alter tables/indexes and backfill data. A runtime role with these privileges violates G381. A runtime role without them may fail startup. This must be resolved by a separately controlled schema/bootstrap and compatibility-migration process, followed by read-only readiness.

### B398-02 — Namespace mismatch

The PostgreSQL money migration and commercial column inspection assume `public`. G378 has not selected an approved namespace. These assumptions cannot be carried into a dedicated-schema target without explicit source changes and a new review.

### B398-03 — Legacy direct SQL remains

The UoW/capability architecture coexists with direct `get_db()` SQL functions. The permission boundary is therefore not yet fully enforced at the module level.

### B398-04 — PostgreSQL capability adapters are missing

The PostgreSQL transaction session is only the transaction substrate. PostgreSQL USER_DATA, payment, refund, subscription, ExternalOperation and readiness adapters remain unimplemented. Fail-closed behavior must remain in place.

### B398-05 — Reminder worker persistence needs a separate review

The worker calls due-reminder candidate/read/advance functions. The durable reminder claim/lease design was previously blocked on schema approval. Current source inventory does not establish a safe multi-worker claim protocol or a PostgreSQL locking strategy. Do not infer one from ordinary SELECT/UPDATE grants.

## 9. Required next source-only work

Continue with a method-level adapter and caller audit:
1. review each SQLite adapter method and extract exact SQL tables, columns, predicates, locks and writes;
2. trace every active caller from `bot.py`, `commercial.py` and `main.py`;
3. separate direct compatibility functions from runtime-used functions;
4. map each capability to exact read/write columns and transaction purpose;
5. identify all startup DDL/backfill statements for extraction into an explicit migration/bootstrap path;
6. produce a reviewed proposed permission manifest with no GRANT SQL.

Only after the source inventory is complete should a target-specific security manifest be proposed. Database inspection remains a separate owner decision under G397.

## 10. Explicit non-actions

No Neon/PostgreSQL connection or catalog inspection; no database/branch/schema/role creation; no credentials; no backup/restore; no DDL/DML or grants; no migration/bootstrap/seed; no runtime backend switch; no adapter implementation; no tests or GitHub Actions run; no payment enablement; no merge, PR or deployment.
