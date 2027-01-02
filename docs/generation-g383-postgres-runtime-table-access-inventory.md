# G383 — first-pass PostgreSQL runtime table-access inventory

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: 694c9ffb0ffbdb8edf6dc00aa608bc708212751f
Scope: read-only static inventory of selected persistence modules. No source changes, database connection, SQL execution, tests or grants.

## 1. Purpose

G382 found that startup currently performs DDL and data backfills through the ordinary bot database connection. G383 begins the next required task: identify the database objects used by application persistence so a least-privilege runtime manifest can be derived from actual call sites rather than guessed.

This is a first-pass inventory of the active branch's persistence modules, not yet a complete per-column privilege manifest. It intentionally does not generate GRANT statements.

Inspected source modules:
- storage.py;
- commercial_storage.py;
- sqlite_user_data_capabilities.py;
- sqlite_user_data_diagnostic_finalization.py;
- sqlite_user_data_expense_capability.py;
- sqlite_user_data_reminder_capability.py;
- sqlite_payment_capabilities.py;
- external_operation_repository.py;
- reminder_repository.py;
- payment_confirmation_service.py;
- payment_intent_service.py;
- payment_refund_service.py;
- main.py.

Service modules that delegate to capabilities are included as call-path context; table access is primarily implemented in repositories/adapters.

## 2. First-pass application table inventory

### 2.1 Core diagnostic storage

| Table | Observed persistence area | Initial operation family |
|---|---|---|
| user_answers | storage.py; diagnostic finalization UoW | SELECT, INSERT/UPSERT, UPDATE |
| diagnostic_progress | storage.py; diagnostic progress UoW | SELECT, INSERT/UPSERT, UPDATE, DELETE |

These are core diagnostic tables and are separate from the G374/G376 two-table migration artifacts.

### 2.2 Commercial and user-data storage

The commercial_storage.py initializer declares these 23 tables:

| Table | Domain |
|---|---|
| payment_intents | checkout intent and claim |
| payment_user_locks | per-user payment serialization |
| payments | payment evidence and entitlement source |
| telegram_subscription_chains | recurring Stars chain state |
| subscription_cancel_confirmations | operator cancellation workflow |
| confirmed_payment_reviews | payment exception review |
| telegram_payment_events | durable successful-payment event inbox |
| payment_recovery_confirmations | payment recovery workflow |
| subscriptions | paid entitlement |
| financial_snapshots | financial diagnostic history |
| action_tasks | user action plan tasks |
| task_schedule_events | task rescheduling history |
| action_plan_revisions | plan version history |
| plan_diagnostic_links | diagnostic-to-plan linkage |
| user_reminders | user-level reminder preferences |
| task_reminders | task-level reminder schedule |
| ai_consents | explicit AI consent |
| privacy_acceptances | privacy consent/version |
| terms_acceptances | terms acceptance/version |
| ai_usage | AI usage and budget counters |
| expense_breakdowns | derived expense analysis |
| ai_request_reconciliation_confirmations | AI cost reconciliation workflow |
| ai_requests | AI request reservation/settlement state |

The initializer also creates multiple indexes and conditionally adds columns. Its DDL/backfill behavior is separately documented in G382.

### 2.3 Purpose-bound capability and payment infrastructure

Additional tables referenced by the capability layer include:

| Table | Observed persistence area | Security significance |
|---|---|---|
| user_authorization_fences | authorization fence capability | dispatch authorization and revocation boundary |
| external_operations | external operation coordinator/repository | durable external-effect state |
| external_operation_audit_events | external operation audit history | append/audit evidence |
| external_operation_identity_aliases | external operation identity mapping | idempotency/reconciliation identity |
| telegram_subscription_update_inbox | subscription update receipt | provider event evidence |
| telegram_subscription_update_conflicts | subscription update conflict evidence | manual review/reconciliation |
| schema_migrations | migration ledger readiness | immutable migration receipt evidence |

These objects are not all created by init_commercial_db(). Their DDL/migration ownership and current schema readiness must be inventoried separately. Do not infer that the presence of a repository reference means a matching PostgreSQL migration has already been applied.

## 3. Capability-to-table mapping observed in source

### 3.1 User-data capability family

The UserDataCapabilitySet exposes ten logical capabilities. The inspected SQLite adapters reference these persistence objects:

- Authorization fence: user_authorization_fences.
- Privacy/lifecycle and consent: privacy_acceptances, ai_consents, user_authorization_fences.
- Diagnostic progress and profile: user_answers, diagnostic_progress.
- Diagnostic finalization/history: user_answers, diagnostic_progress, financial_snapshots, action_plan_revisions, action_tasks, plan_diagnostic_links, task_reminders, subscriptions, privacy_acceptances, user_authorization_fences.
- Paid follow-up and task state: subscriptions, action_tasks, action_plan_revisions, task_schedule_events, task_reminders, telegram_subscription_chains, privacy_acceptances, user_authorization_fences.
- Reminder settings: user_reminders, task_reminders, action_tasks, subscriptions, privacy_acceptances, user_authorization_fences.
- Expense breakdown: expense_breakdowns, subscriptions, privacy_acceptances, user_authorization_fences.
- AI consent and request lifecycle: ai_consents, privacy_acceptances, ai_usage, ai_requests, ai_request_reconciliation_confirmations, subscriptions, user_authorization_fences.
- Financial history: financial_snapshots and authorization/consent checks.

This table map is based on the SQLite capability implementations currently in the branch. A PostgreSQL USER_DATA adapter does not yet exist; SQL dialect, row-locking and transaction parity must be implemented and tested separately.

### 3.2 Payment and subscription capability family

The inspected SQLite payment capability implementation references:
- payment_intents;
- payments;
- subscriptions;
- telegram_subscription_chains;
- confirmed_payment_reviews;
- telegram_payment_events;
- external_operations;
- external_operation_audit_events;
- external_operation_identity_aliases;
- telegram_subscription_update_inbox;
- telegram_subscription_update_conflicts;
- user_authorization_fences;
- schema_migrations;
- action_tasks, action_plan_revisions, task_reminders and privacy_acceptances for entitlement/plan interactions.

Payment services such as payment_intent_service.py and payment_refund_service.py delegate through capability/coordinator interfaces rather than issuing the persistence SQL directly. The eventual PostgreSQL adapter must preserve the existing capability boundaries and transaction/lock ordering; it must not grant broad direct SQL access to Telegram handlers.

### 3.3 Legacy/direct storage surface

commercial_storage.py still contains a large set of direct database functions that use get_db() and issue SQL against commercial tables. The presence of purpose-bound UoW adapters does not establish that every caller has been migrated away from this legacy surface.

Before the PostgreSQL runtime privilege manifest can be finalized, each direct function must be classified as:
- active runtime call path;
- compatibility-only path;
- test/fixture path;
- dead/unreferenced path requiring a separate cleanup decision.

Do not remove legacy functions merely because a newer capability exists. Verify callers and preserve behavior.

## 4. Security conclusions

### Finding F383-01 — runtime access cannot be reduced to the two G374/G376 tables

The bot requires a much larger application schema. G374/G376 currently describe only the authorization-fence table and migration ledger. They are not a complete application schema baseline.

### Finding F383-02 — least-privilege grants must follow call-site migration

Some data paths already use purpose-bound capability interfaces, but commercial_storage.py still exposes direct SQL operations. Granting table-wide permissions based only on the new capability layer could break active legacy call paths; granting broad permissions to preserve all legacy functions would undermine least privilege.

The correct sequence is to map active callers, migrate approved paths to purpose-bound capabilities, then derive grants from the final call-site inventory.

### Finding F383-03 — PostgreSQL adapter parity is not established

The inspected capability implementations are SQLite-specific. G371 already established that all ten USER_DATA PostgreSQL adapters are missing. This inventory does not change that verdict.

### Finding F383-04 — schema ownership and application DML are separate

The runtime role must not receive schema DDL privileges. It may still require narrow SELECT/INSERT/UPDATE/DELETE privileges on approved application tables. Those rights must be specified per table and, where useful, per column after call-site classification.

### Finding F383-05 — financial and payment evidence needs explicit preservation boundaries

Payment records, Telegram event inboxes, subscription state, external-operation receipts/audit events and manual-review records are not interchangeable with revocable user profile data. Account-close/privacy deletion rules and database grants must preserve the already-approved evidence boundaries.

## 5. Remaining inventory work

This first pass does not yet provide:
- exact per-table/per-column SELECT/INSERT/UPDATE/DELETE privilege requirements;
- every SQL statement and all dynamic SQL call sites;
- complete ownership and DDL artifact mapping for all tables/indexes/constraints;
- exact active caller graph for each legacy commercial_storage function;
- complete generation/migration tables beyond those already identified;
- PostgreSQL-specific row-locking requirements for each UoW.

Next source-only steps:
1. inventory direct commercial_storage callers and classify active versus compatibility paths;
2. map each capability method to exact table/column/action requirements;
3. map payment and external-operation persistence objects to their migration artifacts;
4. reconcile the complete object inventory with startup DDL and the migration ledger;
5. prepare a proposed runtime permission manifest, still without GRANT SQL or database access.

## 6. Safety boundary

G383 is a read-only source inventory and design audit.

No code, tests, SQL grant scripts, migration, database connection, Neon access, SQL execution, role creation, grant change, ledger bootstrap, fence seeding, runtime backend switch, payment enablement, merge, PR or deployment was performed.
