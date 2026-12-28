# G399-A — USER_DATA adapter method and caller mapping

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: G343-A3, G344-G357, G371-G383, G397-G398
Scope: source-only method/caller mapping for SQLite USER_DATA adapters. No code changes, PostgreSQL implementation, GRANT SQL, database access or test execution.

## 1. Status and purpose

**Status: USER_DATA_ADAPTER_MAP_V1 — SOURCE REVIEW ONLY — NOT A COMPLETE PRIVILEGE MANIFEST.**

G399-A narrows G398's broad inventory to the USER_DATA capability family and the dedicated SQLite reminder, expense-breakdown and diagnostic-finalization adapters. It maps public methods to their visible SQL table/column surface and records known application wrapper/caller paths.

The SQL was reviewed from source text, not executed. The map is a source-derived minimum inventory, not proof of all effective runtime paths. Dynamic SQL, compatibility functions, workers, administrative flows and call sites require further reconciliation before privilege design.

## 2. Source snapshot

All files below were fetched from the active branch. Blob hashes are included to make the reviewed snapshot reproducible.

| File | Blob SHA | Scope |
|---|---|---|
| `sqlite_user_data_capabilities.py` | `4ab47c1ffdb3b70d88c1a43fc26f3c3f369aefe4` | Privacy, diagnostic progress, AI consent, paid follow-up, lifecycle, financial history |
| `sqlite_user_data_reminder_capability.py` | `1a446da07b03eb67ac287b5cc3ff5952cc251a90` | Reminder settings and task reminder schedule adjustment |
| `sqlite_user_data_expense_capability.py` | `2b08f591063076b9aed406a3b43adfd86c09c772` | Paid expense breakdown storage |
| `sqlite_user_data_diagnostic_finalization.py` | `63c7a40e349b72adda75398c283c46d25385f061` | Atomic diagnostic/profile/snapshot/plan finalization |
| `sqlite_payment_capabilities.py` | `01b2fff1ad5b30e1bd710d952969adffd8a29299` | Capability composition and shared payment/fence adapter module |
| `commercial_storage.py` | `f9f7f9beb98b76ed14f79e21e860bc6cefec0dff` | Public storage wrappers and legacy direct-SQL coexistence |
| `bot.py` | `e962e46227b377bfe9b0511751ac7d0f7d8f497b` | Diagnostic, privacy, history and account-close handlers |
| `commercial.py` | `818bf7c2d5bb434e8432f79e1f141365acb7f225` | Paid follow-up, reminders, expense and AI handlers |

The lock-order helper `sqlite_transaction_lock_order.py` has blob SHA `a03dcfb628a3487d8b17e9eb61e8289544e9fc5b`. It stores ordering state in memory and issues no SQL itself.

## 3. Adapter map

### 3.1 Privacy and consent reads

Class: `SQLiteUserDataPrivacyConsentCapability`

| Method | SQL table/columns | Operation | Security/transaction condition |
|---|---|---|---|
| `get_privacy_acceptance` | `privacy_acceptances(user_id, accepted_at, version)` | SELECT | Read-only acceptance snapshot |
| `authorize_sensitive_data_delivery` | `user_authorization_fences(dispatch_blocked)`; `privacy_acceptances(user_id, version)` | SELECT | Caller-owned USER_DATA transaction; fence check precedes consent check |
| `get_active_tasks` | same fence and consent columns; `action_tasks(task_id,title,due_at,status,completed_at,created_at)` | SELECT | User ownership and current privacy consent; only open/done tasks |

These are not equivalent to unrestricted SELECT over all user records. In particular, delivery authorization is an explicit fence-and-consent gate.

### 3.2 Diagnostic progress

Class: `SQLiteUserDataDiagnosticProgressCapability`

| Method | SQL table/columns | Operation |
|---|---|---|
| `_has_current_consent` | `user_authorization_fences(dispatch_blocked)`; `privacy_acceptances(user_id,version)` | SELECT |
| `save_progress_record` | `diagnostic_progress(user_id,answers_json,current_step)` | INSERT ... ON CONFLICT UPDATE |
| `get_progress_record` | `diagnostic_progress(answers_json,current_step)` | SELECT |
| `get_completed_profile` | `user_answers(user_id,income_kopecks,essential_expenses_kopecks,discretionary_expenses_kopecks,debt_payment_kopecks,savings_kopecks,has_overdue,tracks_expenses,has_budget,impulse_spending,income_stability,current_step)` | SELECT |
| `delete_progress_record` | `diagnostic_progress(user_id)` | DELETE |

The write/read/delete methods require the same user's transaction lock and current consent as enforced by the adapter. The PostgreSQL equivalent must preserve the fence-first ordering and same-transaction boundary, not just reproduce the SQL verbs.

### 3.3 AI consent and request budget

Class: `SQLiteUserDataAIConsentCapability`

| Method | SQL table/columns | Operation |
|---|---|---|
| `_has_current_consents` | fence `dispatch_blocked`; `privacy_acceptances(user_id,version)`; `ai_consents(user_id)` | SELECT |
| `has_ai_consent` | `ai_consents(user_id)` | SELECT |
| `set_ai_consent` | fence `dispatch_blocked`; privacy acceptance `user_id,version`; `ai_consents(user_id,consented_at)` | SELECT + INSERT/UPSERT |
| `revoke_ai_consent` | `ai_consents(user_id)` | DELETE |
| `reserve_ai_request` | `subscriptions(user_id,status,expires_at)`; `ai_usage(period,request_count,cost_kopecks,user_id)`; `ai_requests(request_id,user_id,period,reserve_kopecks,status,created_at)` | SELECT + INSERT/UPSERT |
| `authorize_ai_dispatch` | subscription `user_id,status,expires_at`; `ai_requests(request_id,user_id,status)` | SELECT |
| `authorize_ai_answer_delivery` | `ai_requests(request_id,user_id,status)` | SELECT |

The reserve method performs budget aggregation and per-user usage checks before updating usage counters and inserting the request reservation. It is not a generic AI usage write endpoint. Dispatch and answer-delivery authorization are separate gates and must remain distinct.

### 3.4 Paid follow-up and task capabilities

Class: `SQLiteUserDataPaidFollowupCapability`

| Method | SQL tables and columns observed | Operation |
|---|---|---|
| `_has_paid_access` | fence `dispatch_blocked`; privacy `user_id,version`; `subscriptions(user_id,status,expires_at)` | SELECT |
| `get_plan_history` | `action_tasks`; `action_plan_revisions`; `plan_diagnostic_links` | SELECT with joins/aggregates |
| `get_task_schedule_history` | `action_tasks(task_id,title,status,due_at,user_id)`; `task_schedule_events(old_due_at,new_due_at,source,created_at,user_id,task_id)` | SELECT |
| `get_plan_calendar` | `action_tasks(task_id,title,due_at,status,completed_at,created_at,user_id)` | SELECT |
| `get_archived_open_tasks` | `action_tasks` archived-task fields and carried-task `supersedes_task_id` | SELECT with correlated existence check |
| `authorize_paid_followup_delivery` | fence, privacy acceptance and active subscription | SELECT |
| `get_task_reminder_delivery_snapshot` | `task_reminders`; `action_tasks`; `user_reminders` | SELECT with joins |
| `rebalance_overdue_tasks` | `action_tasks` scheduling/status fields | SELECT/UPDATE through transaction helper; exact SQL is delegated to the imported in-transaction scheduler and must be included in the separate scheduler review |
| `complete_task_and_rebalance` | `action_tasks(title,status,completed_at,user_id,task_id)`; `task_reminders(enabled,user_id,task_id)` | SELECT + UPDATE, then task rebalance queries/updates |
| `reschedule_task` | `action_tasks(due_at,schedule_locked,user_id,task_id,status)`; `task_schedule_events`; `task_reminders(task_id,user_id,enabled,next_at,last_sent_at)` | SELECT + UPDATE + INSERT/UPSERT |
| `carry_forward_archived_task` | `action_tasks(title,status,user_id,task_id,plan_id,supersedes_task_id,...)`; `task_reminders(task_id,user_id,enabled,next_at,last_sent_at)` | SELECT + INSERT |
| `get_progress_snapshot` | fence; privacy acceptance; subscription; `action_tasks`; `task_schedule_events`; `financial_snapshots` | SELECT with joins/aggregates |

The paid-follow-up methods enforce ownership, current consent and active entitlement where required. Exact per-column PostgreSQL grants cannot be inferred solely from this summary: query projections, update assignments, conflict targets and helper-expanded SQL still need to be recorded in a machine-checkable manifest.

### 3.5 User-data lifecycle and account close

Class: `SQLiteUserDataLifecycleCapability`

| Method | SQL table/columns | Operation |
|---|---|---|
| `_lock_or_create_blocked_fence` | `user_authorization_fences(user_id,authorization_version,dispatch_blocked,reason,updated_at)` | SELECT/INSERT |
| `accept_privacy_consent_for_user` | fence; `privacy_acceptances(user_id,accepted_at,version)` | SELECT + INSERT/UPSERT |
| `revoke_privacy_consent_for_user` | fence; `privacy_acceptances(user_id)` | SELECT + DELETE |
| `begin_account_close_for_user` | fence | SELECT/INSERT/transition |
| `revoke_privacy_consent` | `privacy_acceptances`; product data rows from the configured revoke table set; reconciliation rows by `request_id` | DELETE, within lifecycle UoW |
| `close_account` | `subscriptions(user_id,status,auto_renew)`; `telegram_subscription_chains(user_id,initial_charge_id,auto_renew,state)`; configured account-close data tables; `subscriptions(status,auto_renew,updated_at,user_id)` | SELECT + DELETE + UPDATE, only after exact cancellation receipt |

Important boundary:
- `_delete_product_rows` interpolates a table identifier from a closed, code-defined tuple; values remain bound parameters.
- The revoke and close table lists are different.
- Payment and audit evidence is intentionally preserved; account close is not permission to delete payment history or immutable audit records.
- The external cancellation request occurs outside this database transaction. A typed, user-matching cancellation receipt is required before final deletion.
- The adapter does not authorize arbitrary table deletion or direct changes to payment evidence.

The exact table tuple constants and their full column/row effects need to be checked against the current source before a final grant manifest is emitted. This document does not broaden them into a blanket DELETE privilege.

### 3.6 Financial history

Class: `SQLiteUserDataFinancialHistoryCapability`

| Method | SQL table/columns | Operation |
|---|---|---|
| `get_snapshots` | fence `dispatch_blocked`; privacy `user_id,version`; `financial_snapshots(recorded_at,income_kopecks,balance_kopecks,debt_ratio,reserve_months,risk_level,user_id)` | SELECT |

The query is bounded to a caller-supplied limit already constrained by the capability contract (1–12), ordered newest first, and requires the same-user authorization fence and current privacy acceptance.

### 3.7 Reminder settings

Class: `SQLiteUserDataReminderSettingsCapability`

| Method | SQL table/columns | Operation |
|---|---|---|
| `_has_current_consent` | fence; `privacy_acceptances(user_id,version)` | SELECT |
| `_has_paid_access` | `subscriptions(user_id,status,expires_at)` | SELECT |
| `_read_settings` / `get_settings` | `user_reminders(interval_hours,timezone_name,daily_time,enabled,user_id)` | SELECT |
| `update_settings` | `user_reminders(enabled,updated_at,user_id,next_at,interval_hours,timezone_name,daily_time)` | UPDATE + INSERT/UPSERT |
| `update_settings` (task schedule recalculation) | `task_reminders(task_id,last_sent_at,user_id,enabled,next_at)`; `action_tasks(task_id,user_id,status)` | SELECT + UPDATE |

The reminder settings adapter does not implement a durable worker claim/lease protocol. Its SQL access does not prove that multiple reminder workers are safely fenced. The earlier G349 lease requirement remains an independent blocker.

### 3.8 Expense breakdown

Class: `SQLiteUserDataExpenseBreakdownCapability`

| Method | SQL table/columns | Operation |
|---|---|---|
| `_has_current_consent` | fence; `privacy_acceptances(user_id,version)` | SELECT |
| `_has_paid_access` | `subscriptions(user_id,status,expires_at)` | SELECT |
| `save_breakdown` | `expense_breakdowns(user_id,data_json,updated_at,expires_at)` | INSERT/UPSERT |
| `get_breakdown` | same columns | SELECT; expired row may be DELETEd |
| `delete_breakdown` | `expense_breakdowns(user_id)` | DELETE |

The adapter validates/normalizes the supplied items before persistence and checks current consent and paid access. Expired-row cleanup is a conditional delete scoped to the requesting user.

### 3.9 Diagnostic finalization

Class: `SQLiteUserDataDiagnosticFinalizationCapability`

Method: `finalize_diagnostic`.

| Table | Columns/fields observed | Operation |
|---|---|---|
| `user_authorization_fences` | `user_id,dispatch_blocked` | SELECT |
| `privacy_acceptances` | `user_id,version` | SELECT |
| `subscriptions` | `plan,expires_at,user_id,status` | SELECT |
| `diagnostic_progress` | `user_id,current_step,answers_json` | SELECT + DELETE |
| `user_answers` | 12 profile/diagnostic fields including user_id and current_step | SELECT + INSERT/UPSERT |
| `financial_snapshots` | snapshot identity, user, timestamp, income, balance, debt ratio, reserve and risk fields | SELECT + INSERT + bounded retention DELETE |
| `action_tasks` | plan/status/created fields; new task identity/title/due/status/plan fields | SELECT + UPDATE + INSERT |
| `task_reminders` | task/user/enabled/next_at/last_sent_at | UPDATE + INSERT |
| `action_plan_revisions` | plan/user/previous plan/source/time and task-count fields | INSERT |
| `plan_diagnostic_links` | plan/user/snapshot and copied diagnostic fields | INSERT |

This is a multi-table atomic USER_DATA operation. PostgreSQL implementation must preserve the same connection, transaction, authorization-fence check, entitlement snapshot, idempotency behavior, row-count assertions and rollback semantics. It must not be decomposed into independent table writes or provider calls.

## 4. Caller map

### 4.1 Bot module

`bot.py` imports the following public storage wrappers from `commercial_storage.py`:
- `finalize_diagnostic`;
- `authorize_sensitive_data_delivery`;
- `get_subscription`;
- `get_account_close_subscription_state`;
- `begin_account_close`;
- `finalize_account_close`;
- `accept_privacy_consent`;
- `has_privacy_consent`;
- `revoke_privacy_consent`;
- `get_financial_snapshots_with_consent`;
- `_user_data_transaction_manager`.

The inspected handlers include diagnostic completion, privacy accept/revoke, financial history, account deletion and privacy-gated data delivery. `persist_progress` uses core storage progress functions and is a separate direct storage path; do not assume all diagnostic writes flow through the USER_DATA capability.

### 4.2 Commercial module

`commercial.py` imports these USER_DATA wrapper families:
- privacy/consent: `has_privacy_consent`, `authorize_sensitive_data_delivery`;
- paid delivery and snapshots: `authorize_paid_followup_delivery`, `get_tasks_with_consent`, `get_plan_history_with_consent`, `get_archived_open_tasks_with_consent`, `get_task_schedule_history_with_consent`, `get_task_reminder_delivery_snapshot`;
- task operations: `carry_forward_archived_task`, `reschedule_task`, `complete_task_and_rebalance`, `get_progress_snapshot`;
- reminders: `get_reminder_settings_uow`, `update_reminder_settings_uow`;
- expenses: `save_expense_breakdown_uow`, `get_expense_breakdown_uow`, `delete_expense_breakdown_uow`;
- AI request lifecycle: `reserve_ai_request`, `settle_ai_request_by_id`, `fail_ai_request_by_id`.

The module also imports numerous direct legacy storage helpers. The presence of a UoW wrapper does not establish that every caller for that business operation uses it.

### 4.3 Wrapper boundary

`commercial_storage.py` contains both:
1. UoW wrappers that call `_user_data_transaction_manager()` and a typed capability;
2. older direct SQL functions using `get_db()`.

The UoW wrapper names above are used by the bot/commercial modules, but the same storage module retains legacy functions for overlapping concepts (tasks, reminders, AI usage, expense data, privacy and financial snapshots). The final privilege manifest must therefore be based on actual call reachability, not on module names or an assumption that all old functions are dead.

### 4.4 Caller verification limitation

This pass verified imports and symbol occurrence counts in `bot.py`, `commercial.py` and `commercial_storage.py`. It did not build a complete interprocedural call graph or prove reachability for every imported helper. Admin callbacks, worker scheduling and callback registration must be followed method by method in a later pass. Counts are not call-graph evidence.

## 5. Cross-cutting PostgreSQL requirements

Any PostgreSQL adapter must preserve:
1. one connection per UoW and one transaction for the complete capability operation;
2. the exact transaction purpose allow-list;
3. same-user Authorization Fence acquisition before protected data reads/writes;
4. same-user row-lock semantics where SQLite's lock-order abstraction currently serializes work;
5. exact user ownership predicates and affected-row assertions;
6. atomic multi-table diagnostic finalization and account lifecycle operations;
7. bounded reads and retention deletes;
8. explicit consent and entitlement checks within the same transaction as the protected operation;
9. no external provider/Telegram calls while a DB transaction is open;
10. fail-closed behavior until the PostgreSQL adapter exists.

PostgreSQL must use explicit row locking and conflict handling designed for PG17; mechanically replacing SQLite placeholders or translating `ON CONFLICT` without concurrency analysis is not acceptable.

## 6. Least-privilege conclusions

The USER_DATA permission surface is broader than a single user table and narrower than unrestricted application schema access. It is transaction- and capability-dependent.

Notably:
- a user-facing read may require SELECT on the fence and consent rows before reading product rows;
- lifecycle operations require carefully scoped deletes, but only through closed table lists and typed receipts;
- diagnostic finalization has multi-table write access but must be exposed only to the finalization capability, not generic handlers;
- AI request reservation mutates usage counters and request records and is not equivalent to granting generic UPDATE on all AI tables;
- reminder settings writes do not authorize a reminder worker lease protocol;
- immutable payment/audit evidence must remain outside privacy-delete grants.

A database role cannot encode all these business invariants using table grants alone. PostgreSQL adapters must enforce the capability API and row-level ownership predicates; DB privileges are a second containment layer, not a substitute for application authorization.

## 7. Unresolved items and blockers

1. **No PostgreSQL USER_DATA adapters exist.** The current builder is SQLite-specific; the PostgreSQL session/factory does not implement these capabilities.
2. **No complete call graph.** Handler/worker/admin reachability and all legacy helper usage remain to be proven.
3. **No full per-column privilege matrix.** This document records SQL columns visible in key adapter paths, but not every dynamic query, trigger effect, sequence or helper-expanded statement.
4. **Scheduler SQL is delegated.** `task_schedule.py:rebalance_overdue_tasks_in_transaction` requires a dedicated source review.
5. **Reminder lease remains unresolved.** Durable multi-worker claims need a separate approved schema and concurrency design.
6. **Legacy direct SQL remains.** Overlapping helpers in `commercial_storage.py` may bypass capability wrappers.
7. **Startup DDL remains.** G382/G398 blockers are unchanged; normal startup still calls schema initializers.
8. **Namespace remains unresolved.** Existing PostgreSQL schema checks hard-code `public`.
9. **No live PostgreSQL golden or security evidence.** G381/G396 requirements remain unverified.

## 8. Next source-only increment

G399-B should map payment and ExternalOperation adapters method by method, including:
- transaction purpose and lock requirements;
- exact table/column projections and mutations;
- payment inbox versus settlement versus refund versus cancellation separation;
- ExternalOperation audit append-only behavior and notification writes;
- readiness catalog access;
- caller paths through payment, subscription-update, refund and admin reconciliation services.

After G399-B, a separate caller-graph pass should reconcile every direct legacy storage helper and worker/admin entry point before any privilege manifest is proposed.

## 9. Explicit non-actions

No code changed; no PostgreSQL adapter or migration runner implemented; no GRANT SQL; no Neon/PostgreSQL connection or catalog inspection; no database, branch, schema, role or credential created; no DDL/DML, migration, seed, backup or restore; no tests or GitHub Actions run; no production backend/configuration change; no payment enablement, merge, PR or deployment.
