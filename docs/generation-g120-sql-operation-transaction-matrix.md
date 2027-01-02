# G120 — SQL operation and transaction matrix

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC SOURCE MATRIX / REVIEW REQUIRED / NO SOURCE CHANGES  
**Основание:** G119, source SHAs in G119 §2, function/table manifest G24–G25.

## 1. Purpose and method

G120 converts the static function-to-table inventory into a table-by-table operation matrix. It distinguishes:
- DDL (create/alter/index);
- read operations (SELECT/JOIN);
- writes (INSERT/UPSERT/UPDATE);
- deletes;
- direct SQL references from transitive helper calls and dynamic deletion loops;
- transaction-owning functions from connection-bound helper functions.

The matrix is source-derived from the reviewed storage.py and commercial_storage.py plus the current function/table manifest. It is not a live database schema report. Operation labels are operation families observed in source, not a claim that every possible branch has been executed.

## 2. Transaction boundary rules observed

1. Most public storage writes open a get_db connection and explicitly commit before returning.
2. Read-only helpers open a connection and perform SELECT without a write commit.
3. Internal helpers such as _save_user_record, _upsert_reminder_settings and _rebalance_overdue_tasks_in_transaction accept/use a caller-owned connection and do not independently own the commit.
4. finalize_diagnostic composes profile, progress, snapshot, plan/task and reminder changes in one local DB transaction.
5. revoke_privacy_consent and delete_account_data perform their table deletion loops and related local updates in one local DB transaction, then commit.
6. Payment workflows use DB locks and local transactions for ledger/entitlement changes. Telegram API operations are external effects and are not made atomic by the database transaction.
7. DDL initialization/migrations are executed through storage connection helpers and committed by the initializer. This is not a production migration approval.

## 3. Complete existing table matrix

| Table | Logical owner proposal | Source operation families | Transaction/caller notes | Generation state |
|---|---|---|---|---|
| user_answers | PRODUCT | CREATE, SELECT, INSERT/UPSERT, UPDATE/migration, DELETE | storage profile helpers; finalize_diagnostic calls profile-save helper; delete/revoke cleanup | user_id only |
| user_answers_v2 | PRODUCT / legacy migration | CREATE, SELECT, INSERT, DROP/RENAME, ALTER | temporary SQLite money-schema migration table | transitional; no runtime owner |
| diagnostic_progress | PRODUCT | CREATE, SELECT, INSERT/UPSERT, DELETE | storage progress helpers; finalize_diagnostic and revoke/delete cleanup | user_id only |
| financial_snapshots | PRODUCT | CREATE, SELECT, INSERT, DELETE | finalize_diagnostic, record/get history, revoke/delete cleanup | user_id only; A2 archive boundary |
| action_tasks | PRODUCT | CREATE, ALTER, SELECT, INSERT, UPDATE, DELETE | plan generation, task CRUD, schedule/rebalance, reminder workers, revoke/delete cleanup | user_id/entity ID; no generation_id |
| task_schedule_events | PRODUCT | CREATE, SELECT, INSERT, DELETE | reschedule/rebalance/history; revoke/delete cleanup | user_id/task ID; no generation_id |
| action_plan_revisions | PRODUCT | CREATE, SELECT, INSERT, DELETE | finalize_diagnostic, add_plan_tasks, plan history; revoke/delete cleanup | user_id/plan ID; no generation_id |
| plan_diagnostic_links | PRODUCT | CREATE, SELECT, INSERT, DELETE | finalization and plan history; revoke/delete cleanup | user_id/plan ID; no generation_id |
| user_reminders | PRODUCT | CREATE, ALTER, SELECT, INSERT/UPSERT, UPDATE, DELETE | settings, due lookup, schedule advancement; revoke/delete cleanup | user_id only |
| task_reminders | PRODUCT | CREATE, ALTER, SELECT, INSERT, UPDATE, DELETE | task creation/completion/reschedule/worker; revoke/delete cleanup | user_id/task ID; no generation_id |
| expense_breakdowns | PRODUCT | CREATE, SELECT, INSERT/UPSERT, DELETE | save/view/expiry cleanup/manual delete; revoke/delete cleanup | user_id only |
| ai_consents | CONSENT_EVIDENCE | CREATE, SELECT, INSERT/UPSERT, DELETE | set/check/revoke AI consent; general revoke/delete cleanup | user_id only; separate AI consent |
| privacy_acceptances | CONSENT_EVIDENCE | CREATE, SELECT, INSERT/UPSERT, DELETE | accept/check/revoke; account deletion | user_id only; mutable row, not B3 event ledger |
| terms_acceptances | CONSENT_EVIDENCE | CREATE, SELECT, INSERT/UPSERT, DELETE | accept/check; account deletion | user_id only; separate terms purpose |
| ai_usage | MIXED_QUARANTINE | CREATE, SELECT, INSERT/UPSERT, UPDATE, DELETE | global spend/per-user quota/request settlement and cleanup | mixed; D-05/D-02 blocked |
| ai_requests | MIXED_QUARANTINE | CREATE, SELECT, INSERT, UPDATE, DELETE | request lifecycle, reconciliation and privacy/account cleanup | mixed; D-05/D-02 blocked |
| ai_request_reconciliation_confirmations | MIXED_QUARANTINE | CREATE, SELECT, INSERT, UPDATE, DELETE | operator reconciliation; delete linked rows through request_id subquery | mixed; request_id keyed, not user_id |
| payment_intents | PAYMENT | CREATE, SELECT, INSERT, UPDATE, DELETE | checkout claims, activation/recovery, revoke/account cleanup | payment context; keep separate |
| payment_user_locks | PAYMENT | CREATE, SELECT, INSERT/UPSERT | per-user payment serialization; lock rows persist | payment context |
| payments | PAYMENT | CREATE, SELECT, INSERT, UPDATE | charge ledger, refund state, reconciliation | payment context; retained by account deletion |
| telegram_subscription_chains | PAYMENT | CREATE, SELECT, INSERT, UPDATE | chain activation/recovery/cancellation/refund reconciliation | payment context |
| subscription_cancel_confirmations | PAYMENT | CREATE, SELECT, INSERT, UPDATE, DELETE | admin cancellation confirmation lifecycle | payment context |
| confirmed_payment_reviews | PAYMENT | CREATE, SELECT, INSERT, UPDATE | review/recovery/refund reconciliation | payment context |
| telegram_payment_events | PAYMENT | CREATE, SELECT, INSERT, UPDATE | durable event inbox, review and reconciliation | payment context |
| payment_recovery_confirmations | PAYMENT | CREATE, SELECT, INSERT, UPDATE, DELETE | first/renewal payment recovery; also removed by revoke/account cleanup | payment context; deletion policy needs legal review |
| subscriptions | PAYMENT | CREATE, SELECT, INSERT, UPDATE | entitlement, renewals, cancellation; account deletion marks cancelled | payment context; not generation-owned |

The table names above account for 26 existing tables, including the transitional user_answers_v2 table.

## 4. Important transaction compositions

### TX-120-01 — diagnostic finalization

Observed composition in commercial_storage.finalize_diagnostic:
- validates and updates user profile via helper;
- reads/removes diagnostic_progress;
- writes financial snapshot;
- updates/replaces plan/task state and reminder state;
- commits the local transaction.

**Gap:** the transaction is atomic only within the current user_id-keyed schema. It does not yet include a generation lock/context, ConsentEvent projection, or the new ProductRepository adapter. A single DB transaction does not imply generation isolation.

### TX-120-02 — privacy revoke

Observed composition in commercial_storage.revoke_privacy_consent:
- removes linked operator AI reconciliation metadata;
- deletes 16 user-scoped rows via dynamic table allowlist;
- commits once after the loop.

**Gap:** current path deletes the mutable consent row and legacy snapshots. It does not append B3 revoke evidence or take the D-03 shared lifecycle fence. Future archive handling must be explicitly excluded from this generic deletion list unless the final approved retention rule authorizes a deletion exception.

### TX-120-03 — account deletion

Observed composition in commercial_storage.delete_account_data:
- removes linked operator AI reconciliation metadata;
- deletes 17 user-scoped rows via dynamic table allowlist;
- updates subscription status and auto-renew state;
- retains the payment ledger;
- commits once.

**Gap:** the function is keyed only by user_id and is not the G34 versioned deletion saga. It has no persisted step journal/checkpoint or separate B3 deletion receipt.

### TX-120-04 — payment workflows

Payment mutations generally use payment_user_locks and exact charge/payload/chain identifiers inside local transactions. The payment ledger must remain separate from product generation ownership. Telegram API confirmation/cancellation/refund is an external side effect and requires the existing reconciliation logic; it cannot be made atomic with the SQL transaction.

### TX-120-05 — reminder delivery

Reminder repositories and commercial storage use database state for due selection and advancement. Actual Telegram delivery is outside the SQL transaction. Future generation work must bind each due item and delivery authorization to the exact originating generation and re-check consent/entitlement at the permitted delivery boundary.

## 5. DDL and integrity observations

- Existing PRODUCT tables in the reviewed DDL do not carry generation_id.
- Core user_answers and diagnostic_progress use user_id as primary key.
- Several commercial tables use entity ID primary keys plus user_id, but not a composite generation owner.
- No FOREIGN KEY or REFERENCES declarations were found in the reviewed storage.py/commercial_storage.py source DDL.
- Application code therefore carries important relationship and deletion-order responsibilities that should be made explicit in future schema constraints.
- Current schema initializer creates tables from several logical owner classes in one function; initializer function classification must not be used as table ownership.
- G25 remains provisional: review/blocked/new entries are not owner-approved.

## 6. Reconciliation actions before implementation

1. Update the machine-readable table manifest to include the full dynamic deletion allowlists.
2. Record direct versus transitive table references and helper-call edges separately.
3. Record per-function operation types and whether the function owns or inherits the transaction.
4. Add exact SQL and ownership rules for A2 archive exclusion.
5. Separate the payment cleanup exceptions from product deletion scope.
6. Resolve AI mixed ownership before any AI table backfill.
7. Approve generation keys, FKs, unique constraints and delete behavior under D-07/D-08 and the relevant owner decisions.
8. Refresh source SHAs and regenerate the matrix before the implementation PR.

## 7. Proposed acceptance tests (not created or run)

- **TX-01** diagnostic finalization writes all required product rows in one composed generation-scoped transaction.
- **TX-02** failure at each finalization write rolls back every local write.
- **TX-03** revoke commits the shared lifecycle fence and B3 evidence before cleanup continues.
- **TX-04** A2 archive is not touched by ordinary generic cleanup.
- **TX-05** account deletion is resumable by immutable G34 procedure version and step checkpoint.
- **TX-06** payment ledger and exact charge identity remain separate from product generation IDs.
- **TX-07** Telegram external effects are reconciled and never assumed atomic with SQL commit.
- **TX-08** reminder due selection and delivery authorization use the exact generation context.
- **TX-09** each SQLite/PostgreSQL adapter satisfies the same operation and rollback contract.
- **TX-10** no dynamic SQL table identifier can originate from user input.

These are proposed acceptance IDs only. No tests were added or run.

## 8. Open gates

| Gate | State |
|---|---|
| A2/B3 principles | APPROVED |
| D-03 model C | APPROVED |
| G34 lifecycle semantics | OWNER REVIEW PENDING |
| D-07/D-08 generation ownership/backfill | PENDING |
| D-05/D-02 AI mixed ownership | PENDING |
| Legal retention and payment record treatment | PENDING |
| Final schema/DDL | NOT APPROVED |
| Source implementation | NOT APPROVED for these changes |
| Tests/Actions | not run; existing restrictions remain |
| Production migration/deployment | NOT APPROVED |

## 9. Next documentation-only step

Prepare G121: a caller-by-caller migration map for the SQL table groups in this matrix, linking every existing function/callsite to its target repository/UoW, immutable context requirements, consent/entitlement fence and future acceptance IDs. No source, schema or runtime changes are implied.

## 10. Execution record

- G120 created from the static source snapshot and function/table inventory.
- Dynamic deletion loops are explicitly included; operation families are not presented as live DB facts.
- No database was connected and no profiler was run.
- No source code, manifest, SQL/DDL, schema, DB, production data, Neon, Infrlo, Telegram API, compile, tests, GitHub Actions, deployment, merge or PR workflow was changed or run.
- Existing explicit approval and timing restrictions remain in force.
