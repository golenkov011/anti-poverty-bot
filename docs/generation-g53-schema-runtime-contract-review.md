# G53 — schema-to-runtime contract review and generation propagation map

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: static source review only. No code, DDL, database, test, Actions, provider or production changes.

## 1. Scope and evidence

Compared:
- G49 source-derived manifest: 25 persistent tables, 181 columns, 9 named indexes;
- G51 migration dependency graph;
- G25 ownership/key strategy proposal;
- G10 function-to-table manifest: 119 module-level storage functions (17 `storage.py`, 102 `commercial_storage.py`);
- G12 direct caller/API manifest: 140 caller/API rows and 156 direct calls across `bot.py`, `commercial.py`, `main.py`;
- current SQL in `storage.py` and `commercial_storage.py`.

Current source blob references:
- `storage.py`: `c09a051b452123071991cea517d53b124185d91b`;
- `commercial_storage.py`: `b0a823cebfc5ed294a3828258175a1f857768c2e`;
- `bot.py`: `e1e035661546697cdfb589c70104fbf21d64ebe9`;
- `commercial.py`: `09f496b1bf98b6ab05451ef1773a2513f8d98253`;
- `main.py`: `64856fc238d3542f00304d78e63886ea6d90741c`;
- G12 caller manifest: `964a8dd83d868fbe645a7cd2c35bd2814cb59230`;
- G10 function-table manifest: `557acb4f11775682713730859655586932706a3d`.

Static SQL scan of `commercial_storage.py` found 346 SQL/DDL keyword-bearing source lines distributed across storage functions. This is a source count, not the number of unique SQL statements or runtime query executions.

## 2. Runtime access map by bounded context

### 2.1 Core diagnostic/profile

| Table | Runtime access pattern | Key columns used | Generation propagation required |
|---|---|---|---|
| `user_answers` | SELECT by user; INSERT/UPSERT; profile save/delete | user_id | Add generation_id to all reads/writes/UPSERT conflict keys/deletes |
| `diagnostic_progress` | SELECT/INSERT/UPSERT/UPDATE/DELETE | user_id, current_step, answers_json | Add generation_id to all CRUD and progress-resume paths |
| `financial_snapshots` | insert; latest snapshot lookup; list ordered by recorded_at; trim to 12; delete | user_id, snapshot_id, recorded_at, risk_level, balances | Scope all filters/order/retention to generation; composite owner key |

### 2.2 Plans, tasks and scheduling

| Table | Runtime access pattern | Key columns used | Generation propagation required |
|---|---|---|---|
| `action_plan_revisions` | insert; plan summary/history; prior plan chain | plan_id, previous_plan_id, user_id, created_at | Composite plan identity and previous_plan_id must not cross generations |
| `plan_diagnostic_links` | insert and plan-to-snapshot relation | plan_id, snapshot_id, user_id, recorded_at | Both parent references must include same generation |
| `action_tasks` | insert/update/delete; list by status/due; complete/reschedule; archive/carry-forward; joins | task_id, user_id, plan_id, supersedes_task_id, status, due_at, created_at | All CRUD/UPSERT/joins and unique constraints generation-bound |
| `task_schedule_events` | insert; query schedule history; joins to tasks | event_id, task_id, user_id, created_at | Event must carry generation; join on generation + task_id + user_id |
| `task_reminders` | insert/upsert; due queue; enable/disable; update next_at/last_sent_at; joins | task_id, user_id, enabled, next_at, last_sent_at | Queue row and task join must include generation; pre-send and post-send fence |
| `user_reminders` | upsert preferences; due-user queue; check/advance next_at | user_id, enabled, next_at, interval_hours, timezone_name, daily_time | Queue must return generation_id, not user_id alone; every update fenced |

### 2.3 Payment bounded context

| Table | Runtime access pattern | Identity/filter columns | Generation rule |
|---|---|---|---|
| `payment_intents` | create/claim/fail/expire/lookup checkout | payload, user_id, status, currency, amount, checkout_query_id | PAYMENT only; no generation_id |
| `payment_user_locks` | per-user lock row and SELECT FOR UPDATE | user_id | PAYMENT lock domain; do not reuse as product generation mutex |
| `payments` | insert/lookup/update/refund/reconcile | charge_id, payload, user_id, status, created_at | Exact payment identity; no generation_id |
| `telegram_payment_events` | durable webhook inbox, claim/review/processed status | charge_id, status, received_at, payload, user_id | PAYMENT evidence; preserve across product generation deletion |
| `telegram_subscription_chains` | chain lookup/update/cancel/recovery | initial_charge_id, last_charge_id, invoice_payload, user_id, state, auto_renew | PAYMENT chain; no generation_id |
| `subscriptions` | entitlement upsert/read/cancel/renewal | user_id, status, expires_at, auto_renew, telegram_charge_id, last_payment_charge_id | Payment-owned source; product uses verified read-only entitlement projection |
| `confirmed_payment_reviews` | pending review lookup/resolve | charge_id, user_id, status | PAYMENT review evidence |
| `payment_recovery_confirmations` | create/claim/release/complete | charge_id, user_id, admin_id, status | PAYMENT operator evidence |
| `subscription_cancel_confirmations` | create/claim/list/delete | initial_charge_id, user_id, admin_id, status | PAYMENT operator evidence |

Payment operations use per-user `payment_user_locks` and exact charge/payload identity. This lock is not the proposed generation lifecycle mutex. Preserve that separation.

### 2.4 Consent, AI and expense records

| Table | Runtime access pattern | Key columns | Generation/decision rule |
|---|---|---|---|
| `ai_consents` | upsert/read/revoke by user | user_id, consented_at | Mutable projection; no canonical evidence; D-03 and G25 quarantine |
| `privacy_acceptances` | accept/read/revoke | user_id, version, accepted_at | Consent evidence migration after D-03 |
| `terms_acceptances` | accept/read | user_id, version, accepted_at | Consent evidence migration after D-03 |
| `ai_requests` | reserve/settle/reconcile/admin review | request_id, user_id, period, status, reserve/actual cost | MIXED_QUARANTINE; generation, external operation and provider accounting IDs must be designed first |
| `ai_usage` | per-user period quota and global cost checks | user_id, period, request_count, token counts, cost_kopecks | MIXED_QUARANTINE; split quota from global spend under D-02 |
| `ai_request_reconciliation_confirmations` | create/claim/list/reconcile | request_id, admin_id, status, outcome | Preserve unresolved review; D-02/D-05/D-08/D-09 |
| `expense_breakdowns` | save/get/expiry cleanup/delete | user_id, expires_at, updated_at | Add generation to all CRUD and cleanup filters; preserve 30-day product expiry only after retention approval |

## 3. High-risk SQL patterns requiring composite generation scope

The following existing patterns are currently keyed by `user_id` and/or local IDs. A generation-aware adapter must update them together, not just add a nullable column.

### 3.1 User-owned reads and writes
- `user_answers` and `diagnostic_progress` SELECT/UPSERT/UPDATE/DELETE must include `generation_id`.
- Profile finalization writes `financial_snapshots`, `action_plan_revisions`, `action_tasks`, `task_reminders` and `plan_diagnostic_links` in one business flow. All writes must share one immutable UserDataContext and transaction/fence.
- Account privacy revoke/delete currently deletes multiple user-owned rows and AI rows by user_id; replace with generation-scoped cleanup plus separate payment/consent evidence procedures.

### 3.2 Local ID alone is insufficient
- Task operations frequently identify `task_id` and `user_id`; both are required with generation context.
- Schedule event history joins `task_schedule_events` to `action_tasks` by `task_id` + `user_id`; add `generation_id` to both sides of join.
- `task_reminders` joins to `action_tasks` by `task_id` + `user_id`; add generation to both.
- `plan_diagnostic_links` connects `plan_id` to `snapshot_id`; both parent IDs must be proven to belong to the same user generation.
- `action_plan_revisions.previous_plan_id` and `action_tasks.supersedes_task_id` must not create cross-generation chains.
- Every `ON CONFLICT` key must match the final logical primary/unique key. Updating only SELECT filters while leaving UPSERT conflict targets unchanged is unsafe.

### 3.3 Worker queue and delivery boundary
- `get_due_reminders` currently selects `user_id` from enabled due `user_reminders`.
- `get_due_task_reminders` joins reminder/task/user settings and returns task/user context.
- The generation design requires queue items to include immutable `user_id + generation_id`, deterministic occurrence/operation identity, and a final active-generation/consent/entitlement fence immediately before send.
- A successful Telegram send followed by DB failure is UNKNOWN until reconciled; do not resend based only on stale `next_at`.
- Reminder schedule advancement must update the exact generation-bound occurrence/lease, not all rows for the user.

### 3.4 Payment remains separate
- No product `generation_id` should be added to payment intents, charges, Telegram events, subscription chains, or payment lock.
- `subscriptions` remains payment-owned; product handlers must read a verified entitlement projection and cannot mutate payment chain evidence.
- Account deletion and privacy revoke must not delete payment evidence without D-04/D-10 policy.

### 3.5 AI remains quarantined
- `begin_ai_request`, settlement, usage accounting and reconciliation currently span `ai_requests` and `ai_usage`.
- G44 requires one stable operation_id across AI request, external operation and provider accounting, plus a final delivery fence.
- G42 requires global provider accounting to survive user product deletion.
- Do not attach generation_id to existing mixed rows until D-02/D-05/D-08/D-09 and final ownership mapping are approved.

## 4. Index impact analysis

Existing nine named indexes are not yet generation-aware. Candidate redesign requirements (not final index DDL):

| Existing index | Current access purpose | Required future consideration |
|---|---|---|
| `idx_subscription_chains_user_state` | payment chain by user/state | Keep payment-only; no generation dimension |
| `idx_subscription_chains_user_payload` | payment chain by user/invoice payload | Keep payment-only |
| `idx_subscription_chains_last_charge` | lookup by last charge | Keep payment-only |
| `idx_telegram_payment_events_status_received` | pending payment event scan | Keep payment-only |
| `idx_task_schedule_events_user_task` | schedule history by user/task/time | Include generation in key/order |
| `idx_action_plan_revisions_previous` | unique previous-plan link | Re-evaluate uniqueness within user/generation |
| `idx_plan_diagnostic_links_user` | plan link history by user/time | Include generation; align parent composite key |
| `idx_task_reminders_due` | due reminder queue | Include generation in returned/lookup context; preserve efficient due scan |
| `idx_action_tasks_supersedes` | unique superseded task | Re-evaluate unique scope per user/generation |

Additional candidate indexes may be needed for:
- generation-scoped profile lookup `(user_id,generation_id)`;
- active task list `(user_id,generation_id,status,due_at,created_at)`;
- task reminder due scan `(enabled,next_at,user_id,generation_id,task_id)`;
- user reminder due scan `(enabled,next_at,user_id,generation_id)`;
- snapshot history `(user_id,generation_id,recorded_at DESC)`;
- plan/snapshot relationship and schedule history.
These are workload candidates only; actual plans/cardinality must be measured in isolated environments before index decisions.

## 5. Runtime functions requiring immutable context propagation

Static function groupings identified in `commercial_storage.py` include:
- diagnostic and plan: `finalize_diagnostic`, `record_financial_snapshot`, `get_financial_snapshots`, `add_plan_tasks`, `list_tasks`, `complete_task`, `_rebalance_overdue_tasks_in_transaction`, `reschedule_task`, `get_task_schedule_history`, `get_plan_calendar`, `get_plan_history`, `carry_forward_archived_task`;
- reminders: `get_due_reminders`, `get_due_task_reminders`, `is_reminder_due`, `is_task_reminder_due`, `advance_reminder`, `advance_task_reminder`, preference update functions;
- AI/consent/expense: `begin_ai_request`, `_finish_ai_request`, `reconcile_ai_request`, `reserve_ai_request`, `settle_ai_request`, consent accept/revoke, expense save/get/cleanup/delete;
- payment: checkout, subscription activation/recovery, event inbox, cancellation, refund and reconciliation APIs.

Callers in `bot.py`, `commercial.py` and `main.py` must capture UserDataContext once at scenario entry and pass it explicitly. No repository function should silently resolve "current generation" independently on each query, because that can mix generations within one scenario.

## 6. Contract acceptance criteria for future implementation

1. Every PRODUCT read/write/delete/upsert takes immutable UserDataContext, not user_id alone.
2. Every PRODUCT query includes generation ownership in WHERE, JOIN, correlated subquery and conflict target.
3. All parent/child joins use the same user_id + generation_id and local key.
4. Every product worker queue item carries generation_id and exact occurrence identity.
5. Every outbound data-bearing response is fenced immediately before delivery.
6. Payment tables and payment locks remain generation-independent and are protected by separate payment context.
7. Consent reads use approved immutable evidence semantics and exact policy version.
8. AI request, external operation and global provider accounting share stable operation identity but retain separate ownership/retention.
9. Quarantined tables cannot be read/written by new lifecycle adapters except approved migration/reconciliation paths.
10. Indexes and UPSERT keys match the final composite ownership contract.
11. No user_id-only product writer remains in audited code paths.
12. SQLite/PostgreSQL contract tests prove equivalent ownership, uniqueness, locking and deletion behavior.

These are planned acceptance criteria; no tests have been executed.

## 7. Next step — G54

Prepare a static callsite-to-context propagation matrix for all 140 G12 caller/API rows and 156 direct calls. For each caller record entry context capture, APIs requiring UserDataContext, worker/provider/Telegram boundary, and final delivery fence. Mark each row uncovered until exact source proof exists.

## 8. Restrictions retained

No DB connection/read, DDL/DML, migration, tests, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.
