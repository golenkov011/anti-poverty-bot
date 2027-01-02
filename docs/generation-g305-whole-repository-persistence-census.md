# G305 — WP-A2 whole-repository persistence census and static bootstrap boundary

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Review type: read-only GitHub source inspection and documentation only.
No database, runtime or user data was accessed.

## 1. Purpose

The owner confirmed that no offline SQLite copy is available. Therefore G304's database inspection cannot proceed. This review continues only with source evidence and answers:
- whether G302's 24 direct user-ID source tables are complete within the current repository source tree;
- whether other concrete persistence adapters or user-bearing DDL were missed;
- which schema facts can be safely concluded without inspecting a database;
- which conclusions must remain unknown until a safe target exists.

This does not replace a real target-schema inventory and does not authorize database access.

## 2. Inspection baseline

Repository: \`golenkov011/anti-poverty-bot\`
Branch: \`integration/final-diagnostic-polling-postgres-2026-12-21\`
Branch HEAD before this document: \`f846b3ec1cf54a0183882d46d909b0e360f2f153\`

GitHub recursive tree:
- 69 Python files;
- tree response not truncated;
- 26 application/domain/support Python files outside tests and tools;
- 33 test Python files;
- 5 generation tooling Python files;
- remaining support entrypoints/modules included in the 69-file count.

The following source files were fetched in full or bounded ranges and reviewed:
- \`storage.py\`
- \`commercial_storage.py\`
- \`main.py\`
- \`bot.py\`
- \`commercial.py\`
- \`diagnostic.py\`
- \`ai_assistant.py\`
- \`financial_tools.py\`
- \`models.py\`
- \`generation_models.py\`
- \`generation_repository.py\`
- \`product_repository.py\`
- \`reminder_repository.py\`
- \`external_operation.py\`
- \`external_operation_repository.py\`
- \`external_operation_coordinator.py\`
- \`transaction_manager.py\`
- \`transaction_uow.py\`
- \`sqlite_transaction_session.py\`
- \`user_authorization_fence.py\`
- \`readiness_contracts.py\`
- \`application_ports.py\`
- \`app/polling.py\`
- \`legacy_generation_migration.py\`
- \`legacy_migration_batch_planner.py\`
- \`_main__.py\`

The 33 test modules and five tooling modules were identified in the complete tree. This review did not execute them. The scan is bounded to this branch/tree and the fetched source; it is not a guarantee about external services, deployed artifacts or data schemas.

## 3. Concrete persistence and DDL census

### 3.1 Concrete application database access

The concrete application persistence found in the reviewed runtime source is concentrated in two modules:

1. \`storage.py\`
   - opens the configured SQLite file through \`sqlite3.connect\` or PostgreSQL through \`psycopg.connect\`;
   - creates/initializes \`user_answers\` and \`diagnostic_progress\`;
   - contains a guarded legacy money-schema rebuild for \`user_answers\`;
   - implements direct reads/writes/deletes for diagnostic profile and progress data.

2. \`commercial_storage.py\`
   - imports and uses \`storage.get_db()\` and \`storage._execute()\`;
   - creates/initializes the 22 commercial tables listed in G302;
   - performs startup backfills and additive ALTER TABLE migrations;
   - contains the direct payment, subscription, AI usage, reminder, task, consent and account-deletion persistence functions.

No separate concrete SQLite/PostgreSQL adapter for ExternalOperation, AuthorizationFence, GenerationRepository, ProductRepository or ReminderQueueRepository was found in the reviewed application source.

### 3.2 Backend-neutral contracts are not persistence

The following modules define pure data models or Protocols, not SQL adapters:
- \`external_operation.py\` / \`external_operation_repository.py\`;
- \`user_authorization_fence.py\`;
- \`generation_models.py\` / \`generation_repository.py\`;
- \`product_repository.py\`;
- \`reminder_repository.py\`;
- \`readiness_contracts.py\`;
- \`application_ports.py\`.

The following modules define transaction lifecycle/composition boundaries but do not select a database or build concrete domain capabilities:
- \`transaction_manager.py\`;
- \`transaction_uow.py\`;
- \`sqlite_transaction_session.py\`.

\`SQLiteTransactionSessionFactory\` requires an injected connection factory and capability builder. It deliberately does not resolve \`SQLITE_DB_PATH\`, call \`get_db()\`, instantiate repositories or create schema. The application composition root that supplies those dependencies is not present in the reviewed runtime path.

### 3.3 Test-only and tooling files

Test fakes and fixtures are not production persistence. Generation migration planners/validators are not a database migration runner. No reviewed tool module was found to open the application database and apply schema migrations.

## 4. Direct user-ID table inventory reconciliation

G302's 24 direct user-ID tables remain supported by the current DDL declarations:

### Core storage — 2
1. \`user_answers\`
2. \`diagnostic_progress\`

### Commercial storage — 22
1. \`payment_intents\`
2. \`payment_user_locks\`
3. \`payments\`
4. \`telegram_subscription_chains\`
5. \`subscription_cancel_confirmations\`
6. \`confirmed_payment_reviews\`
7. \`telegram_payment_events\`
8. \`payment_recovery_confirmations\`
9. \`subscriptions\`
10. \`financial_snapshots\`
11. \`action_tasks\`
12. \`task_schedule_events\`
13. \`action_plan_revisions\`
14. \`plan_diagnostic_links\`
15. \`user_reminders\`
16. \`task_reminders\`
17. \`ai_consents\`
18. \`privacy_acceptances\`
19. \`terms_acceptances\`
20. \`ai_usage\`
21. \`expense_breakdowns\`
22. \`ai_requests\`

One additional table, \`ai_request_reconciliation_confirmations\`, has \`request_id\` and \`admin_id\`, not a direct owning \`user_id\`; ownership can be followed only through \`ai_requests.request_id\`.

### 4.1 Legacy nullable recovery owner — confirmed source behavior

The current CREATE TABLE statement declares \`payment_recovery_confirmations.user_id BIGINT NOT NULL\`.

However, the startup additive-migration path explicitly adds the column as nullable:
\`ALTER TABLE payment_recovery_confirmations ADD COLUMN user_id BIGINT\`
when an older table lacks the column.

Therefore G302 correctly treats legacy rows as potentially nullable. The actual presence/count of such rows is unknown until target DB inspection.

## 5. Static lifecycle and population implications

### 5.1 Retained records survive product deletion

The current \`delete_account_data(user_id)\`:
- deletes task, reminder, consent, AI, diagnostic, financial snapshot and payment-intent data;
- deletes payment-recovery confirmations;
- updates the subscription row to cancelled/auto-renew disabled;
- retains the payment ledger;
- does not delete the payment-user lock or subscription-chain/payment-event/review history in the inspected deletion list.

The current \`revoke_privacy_consent(user_id)\` removes a different subset, and its docstring explicitly states that payment ledger and subscription records are retained.

A complete fence bootstrap must therefore include historical users represented only by retained commercial records. It cannot be limited to currently active bot users or diagnostic rows.

### 5.2 The 24-table union is a source-derived candidate, not a proven target population

The 24-table union is the defensible source-level candidate set for the schema presently declared in these two modules. It is not proof that:
- all 24 tables exist in a particular SQLite file;
- every historical migration has resulted in those exact columns;
- there are no out-of-band tables or records;
- all legacy IDs are positive and valid;
- no user records exist in another deployed backend or historical backup.

Do not state actual candidate counts, inserted fence counts, orphan counts or migration completeness without a read-only target inventory.

## 6. Startup migration boundary

The current \`main.py\` startup sequence calls \`init_db()\` and \`init_commercial_db()\` before creating the Telegram Bot object.

The commercial initializer currently:
- executes CREATE TABLE/INDEX statements;
- backfills task reminders from open tasks;
- adds missing columns using ALTER TABLE;
- backfills plan IDs and subscription/payment metadata.

The core initializer creates tables and may rebuild the legacy \`user_answers\` table under its explicit money-schema migration flag.

This confirms the need for a separate, manually invoked migration path for the five O300 tables. They must not be added to either existing startup initializer. The new read-only readiness gate must not silently become a migration runner.

## 7. Updated evidence matrix

| Question | Static source result | Actual DB result |
|---|---|---|
| Number of direct user-ID tables in the two concrete storage modules | 24 | Unknown |
| Request-keyed AI reconciliation table | 1, linked by request_id | Unknown |
| Nullable legacy recovery user_id possible | Yes, due additive ALTER without NOT NULL | Unknown |
| Historical payment-only users possible | Yes, payment ledger retained | Unknown |
| Concrete ExternalOperation adapter | Not found | Not applicable |
| Concrete AuthorizationFence adapter | Not found | Not applicable |
| Generation/Product/Reminder adapters | Protocols only in reviewed runtime source | Not applicable |
| Dedicated migration runner/ledger | Not found in reviewed runtime source | Not applicable |
| Current schema/version of the intended SQLite file | Cannot infer | Unknown |
| Fence table/row coverage | Cannot infer | Unknown |
| Actual backup/WAL/durability state | Cannot infer | Unknown |

## 8. Safe work possible without an offline copy

The project can continue with:
1. source-derived schema and repository contract mapping;
2. static review of G301 field/constraint coverage;
3. a table-by-table bootstrap query specification, written as a review artifact only (not executable or executed);
4. migration runner/readiness requirements;
5. dependency map and approval packet for future isolated DB work.

The project cannot safely complete:
- target schema compatibility verification;
- actual population count and completeness proof;
- nullable/orphan recovery row resolution;
- pre-existing fence conflict checks;
- migration execution/rollback evidence;
- adapter integration against a real DB.

No production database or Infrlo service should be used as a substitute for the unavailable offline copy.

## 9. Next documentation-only deliverable

Prepare G306: a table-by-table source-to-bootstrap matrix and pseudocode-level query plan, with each table's exact user_id source, inclusion rule, invalid-ID handling, deletion/retention note, and aggregate-only acceptance output. Keep all SQL explicitly illustrative and non-executable; no query may be run against any database.

After G306, prepare a migration design review packet that cleanly separates:
- owner-approved logical schema (O300);
- source-derived bootstrap candidate;
- unresolved actual target DB facts;
- later DDL/migration authoring approval;
- later isolated migration-test approval;
- later environment-specific execution approval.

## 10. Permissions and verification

This review used only GitHub source files/tree metadata. It did not:
- access an SQLite/PostgreSQL database, Neon, Infrlo or production;
- query or print user IDs, financial answers, charge IDs or row contents;
- write source code, tests, SQL or migration artifacts;
- run tests, compile, GitHub Actions, Telegram/provider calls;
- deploy, merge or change PR workflows.

No source or database changes were made by G305.
