# G399-C — Active callers, legacy SQL and worker reachability

Date: 2026-12-28
Repository: golenkov011/anti-poverty-bot
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Base: G382-G383, G397-G399-A/B
Scope: source-only caller/reachability inventory for current handlers, worker and legacy storage wrappers. No code changes, database access, grants or tests.

## 1. Status

**Status: CALLER_INVENTORY_V1 — STATIC SOURCE REVIEW — NOT A COMPLETE INTERPROCEDURAL CALL GRAPH.**

G399-C closes the current source-only inventory slice by identifying which legacy `commercial_storage.py` functions are imported by active application modules, which have concrete caller functions, and which are only imported in the inspected source. It also traces the reminder worker and startup path.

The inventory is not a proof of every callback registration, dynamic dispatch, reflection path or runtime configuration. It does not declare unused code safe to delete. Import-only symbols are recorded for later confirmation, not removed.

## 2. Source snapshot

| File | Blob SHA | Reviewed purpose |
|---|---|---|
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` | Startup, polling and reminder worker supervision |
| `bot.py` | `e962e46227b377bfe9b0511751ac7d0f7d8f497b` | Diagnostic, privacy, history and account-close handlers |
| `commercial.py` | `818bf7c2d5bb434e8432f79e1f141365acb7f225` | User-facing and admin payment, task, AI and reminder handlers |
| `commercial_storage.py` | `f9f7f9beb98b76ed14f79e21e860bc6cefec0dff` | 122 top-level storage functions; direct SQL and UoW wrappers coexist |
| `storage.py` | `48ba643d98877337b749c687cffdd70456231a0c` | Core DB selection, diagnostic persistence and initialization |
| `task_schedule.py` | `f4dd979bce3fd05e98ec3b6e5b120b84b52ee3fc` | Shared scheduling algorithm and SQL helper calls |

## 3. Module import and reachability overview

The inspected `bot.py` imports 12 names from `commercial_storage.py` (including one constant). The inspected `commercial.py` imports 58 names from that module. Comparing those imports with top-level function bodies identified:
- typed USER_DATA wrappers for diagnostic finalization, privacy lifecycle, financial history, paid delivery, task operations, reminder settings and expense breakdown;
- typed payment services for new invoice, payment receipt/settlement, subscription updates and ExternalOperation orchestration;
- direct `get_db()` storage helpers still called by user-facing, admin and worker functions;
- several imported legacy helpers with no call occurrence in the inspected module body.

The number of imported names is not the number of active DB paths. Each function below is classified by its concrete caller evidence.

## 4. Active direct-storage paths

### 4.1 Bot module

The bot's current import/caller map includes:
- `get_account_close_subscription_state` — called by `confirm_delete_me`; direct read of `subscriptions` and `telegram_subscription_chains`;
- `get_subscription` — called from diagnostic step `p_stability`; direct subscription read;
- `has_privacy_consent` — used by `require_current_privacy_consent`, `cmd_start` and `start_diag`; direct read of `privacy_acceptances`.

The sensitive data writes are not all direct:
- `persist_progress` opens USER_DATA UoW, locks the Authorization Fence and calls `diagnostic_progress.save_progress_record`;
- `finalize_diagnostic`, privacy acceptance/revocation, account-close fence/finalization and financial-history reads use typed UoW wrappers.

The import `save_user` from `storage.py` has no call occurrence in the inspected `bot.py` body. It is not deleted or declared globally unused by this review.

### 4.2 Commercial terms and subscription prechecks

Active callers:
- `accept_terms` — `accept_terms_callback`; direct INSERT/UPSERT into `terms_acceptances(user_id,accepted_at,version)`;
- `has_accepted_terms` — `_buy` and `validate_pre_checkout`; direct SELECT from `terms_acceptances(user_id,version)`;
- `has_privacy_consent` — `_require_paid_followup`, `_require_expense_privacy_consent`, `_require_savings_plan_access`, `_require_debt_plan_access`; direct SELECT from `privacy_acceptances`;
- `get_subscription` — `plans`, `_buy`, `cancel_subscription`, `_require_paid_followup`; direct SELECT from `subscriptions`;
- `get_subscription_for_cancellation` — `_buy` and `cancel_subscription`; direct subscription read.

These are active application DB paths even though other operations in the same domains use typed UoW capabilities. A precheck outside the transaction is not an authorization substitute for the final atomic fence/consent/entitlement check inside a protected write.

**Missing capability boundary:** terms acceptance has no dedicated USER_DATA capability in the inspected builder. The direct terms write/read path must be assigned a clear transaction-purpose and ownership contract before least-privilege PostgreSQL roles are finalized.

### 4.3 Reminder worker and expense cleanup

`main.py:run_workers` starts Telegram polling and `commercial.py:reminder_worker` as concurrent tasks in the same process. The worker loops every 60 seconds.

The worker actively calls:
- `cleanup_expired_expense_breakdowns` — direct DELETE of expired `expense_breakdowns` rows;
- `get_due_reminders` — direct SELECT from `user_reminders`;
- `is_reminder_due` — direct SELECT of reminder settings;
- `advance_reminder` — direct UPDATE of `user_reminders.next_at`;
- `get_due_task_reminder_candidates` — direct SELECT joining `task_reminders`, `action_tasks` and `user_reminders`;
- `get_task_reminder_delivery_snapshot` — typed USER_DATA UoW read of the task/reminder snapshot;
- `advance_task_reminder` — direct UPDATE of `task_reminders.next_at,last_sent_at`.

The worker checks paid/consent authorization through a UoW before sending. However, the candidate read, authorization/snapshot, Telegram send and subsequent direct schedule advance are not one durable claim/lease transaction.

Consequences:
- two worker processes can select the same due reminder before either advances it;
- a crash after Telegram send but before schedule advance can produce a duplicate;
- a crash before send and after a claim cannot be reconciled because this flow has no durable claim state;
- the single-process docstring and `main.py` supervisor do not prevent two deployed bot instances from running.

This confirms the G349 reminder lease blocker. Do not solve it by broadening runtime privileges; a durable claim/lease schema and PG concurrency design require a separate approved scope.

### 4.4 Payment and subscription administration

The following direct helpers have active callers in `commercial.py`:

| Direct helper | Concrete callers | Source-level data family |
|---|---|---|
| `get_payment_intent` | `_scan_unrecorded_paid_invoices`, `_scan_multiple_paid_invoice_payloads` | `payment_intents` |
| `get_payment_by_charge_id` | invoice reconciliation, `admin_refund`, payment recovery and event review | `payments`, sometimes joined to `subscriptions` |
| `has_unresolved_payment_activity` | `_buy` | pending payment/refund/review/chain activity |
| `record_orphan_star_payment_for_refund` | `admin_refund` | `payment_user_locks`, `payments`, payment event evidence |
| `get_telegram_payment_event` | admin payment recovery and event review | `telegram_payment_events` |
| `list_pending_telegram_payment_events` | `admin_payment_events` | `telegram_payment_events` |
| `reconcile_payment_event_as_processed` | `admin_reconcile_payment_event` | payment event and review state |
| `list_confirmed_payment_reviews` | `admin_payment_review` | `confirmed_payment_reviews`, joined event/payment/intent evidence |
| payment recovery prepare/claim/release/list helpers | admin payment recovery commands | `payment_recovery_confirmations`, `payment_user_locks`, `confirmed_payment_reviews` |
| `recover_confirmed_first_payment` | `admin_confirm_payment_recovery` | `payments`, `payment_intents`, `subscriptions`, `telegram_subscription_chains`, review/event/confirmation rows |
| renewal recovery prepare/recover helpers | admin renewal recovery commands | `payment_recovery_confirmations`, `subscriptions`, `telegram_subscription_chains`, review/event/payment rows |
| chain listing and cancel-confirmation helpers | admin subscription-chain and cancellation commands | `telegram_subscription_chains`, `subscription_cancel_confirmations`, `subscriptions` |

These functions are not just read-only admin dashboards. Recovery and confirmation functions perform multi-table writes and sometimes row locking. They remain callable inside the same bot process and therefore currently share the application's configured database identity.

The new typed refund and subscription-cancellation capabilities coexist with these legacy direct helpers. Before PostgreSQL activation, each admin path must either be migrated to the typed capability/service contract or be explicitly assigned a separately reviewed administrative transaction boundary. A broad runtime grant is not an acceptable shortcut.

### 4.5 AI operations and reconciliation

Active admin callers:
- `get_operational_queue_summary` — `admin_ops_status`;
- `list_unresolved_external_operations` — `admin_external_operations_pending`;
- `list_pending_ai_requests` — `admin_ai_requests_pending`;
- `prepare_ai_request_reconciliation` — `admin_prepare_ai_request_review`;
- `claim_ai_request_reconciliation` and `reconcile_ai_request` — `admin_confirm_ai_request_review`.

These functions directly read/update `external_operations`, `ai_requests`, `ai_usage` and `ai_request_reconciliation_confirmations`; some paths use PostgreSQL-specific `FOR UPDATE` when the current backend is PostgreSQL. This is a separate direct-SQL surface from the USER_DATA AI request reservation/delivery capability.

The presence of the typed `reserve_ai_request`, `settle_ai_request_by_id` and `fail_ai_request_by_id` wrappers does not imply admin reconciliation has been migrated.

### 4.6 Task helpers imported but not called

The following names are imported by `commercial.py` but have no call occurrence in its inspected function bodies:
- `task_progress`;
- `get_plan_adherence`;
- `get_repeatedly_rescheduled_tasks`.

This is import-only evidence for this file snapshot. They are not deleted, and their global repository reachability is not determined here. Their corresponding typed or legacy wrappers need a separate repository-wide caller check before removal or permission exclusion.

## 5. Legacy direct-SQL inventory classification

The static scan found 122 top-level functions in `commercial_storage.py`. A broad lexical scan identified many functions that open `get_db()` directly or execute SQL through a helper. This is expected because the module retains older compatibility paths.

The most relevant active direct categories are:
1. terms acceptance and privacy/subscription prechecks;
2. payment-intent and payment-ledger reads;
3. payment recovery, orphan-payment recording, event review and reconciliation;
4. subscription-chain and cancellation-confirmation administration;
5. reminder candidate reads and schedule advances;
6. expired expense cleanup;
7. AI request and ExternalOperation administrative reconciliation.

Not every direct function is currently imported by `bot.py` or `commercial.py`. Conversely, absence from these two import blocks does not prove that a helper is unused elsewhere. G399-C intentionally does not generate a blanket permission set from all 122 definitions.

## 6. Database identity and privilege implication

The app process starts one Telegram bot and one reminder worker. Admin command handlers and normal user handlers are registered into the same application router/process. The inspected source does not establish a separate admin DB credential or a distinct worker database role.

Therefore a single runtime credential currently needs to satisfy:
- ordinary diagnostic/profile and paid-follow-up paths;
- payment inbox/settlement/refund/cancellation services;
- administrative payment recovery and event reconciliation;
- AI reconciliation and ExternalOperation review;
- reminder worker candidate/read/advance and cleanup paths;
- startup DDL and data backfill from `init_db()` / `init_commercial_db()`.

This is incompatible with the intended least-privilege design until the responsibilities are separated. G381's runtime role must not receive schema ownership or broad DDL just to satisfy startup. Administrative SQL cannot be made harmless merely because only an admin Telegram command calls it; it executes under the same DB identity.

## 7. Required separation before final permission manifest

A safe design needs distinct, explicit execution boundaries:

1. **Migration/bootstrap identity:** manually invoked, controlled DDL and reviewed backfill only; not present in the normal worker environment.
2. **Application runtime identity:** only operational DML needed by implemented typed capabilities; no schema ownership, CREATE/ALTER/DROP or migration-ledger writes.
3. **Readiness identity:** read-only access to the exact approved schema/catalog objects needed for structural and security checks.
4. **Recovery identity/path:** tightly controlled, audited operator workflows for exceptional payment/AI reconciliation. It may be a separate service/credential or a narrowly scoped, explicitly authorized operation path; no design is selected here.
5. **Reminder worker claim protocol:** durable claim/lease and acknowledgement in a single transaction, with explicit PG concurrency behavior.
6. **Terms acceptance capability:** a fenced USER_DATA or separately defined capability with explicit acceptance version semantics.
7. **Legacy direct SQL retirement/migration:** every active direct helper must be migrated, isolated or justified before the final runtime privilege manifest.

These are architecture boundaries, not GRANT statements. Exact role names and target remain undecided under G397.

## 8. Combined blockers after G399-A/B/C

- no PostgreSQL USER_DATA/payment/refund/subscription/ExternalOperation adapters;
- no complete repository-wide call graph or dead-code proof;
- direct `get_db()` legacy helpers remain active in normal, admin and worker paths;
- terms acceptance has no typed capability boundary;
- reminder worker has no durable claim/lease protocol;
- ExternalOperation notification outbox contract/table has no inspected SQLite writer/claim/ack path;
- startup invokes DDL and compatibility backfills;
- PostgreSQL namespace and role names are undecided;
- no disposable PG17 target, backup/restore proof, catalog golden fixture or live security evidence;
- no PostgreSQL integration tests have been executed.

## 9. Next step

G400 should not be database work yet. First produce a source-only architecture decision and migration boundary plan that:
- extracts startup DDL/backfill from normal runtime;
- identifies every active direct SQL helper and its disposition;
- defines terms acceptance and reminder lease capability boundaries;
- defines how admin recovery is isolated/audited;
- maps the ExternalOperation outbox contract to an actual supported implementation or explicitly defers/removes the dormant surface through a separately approved schema decision.

Only after that plan and G397 owner decisions should implementation scopes for PG adapters and a target-specific permission manifest be proposed.

## 10. Explicit non-actions

No code changed; no functions deleted; no PostgreSQL adapters implemented; no GRANT SQL; no Neon/PostgreSQL connection or catalog inspection; no database, branch, schema, role or credential created; no DDL/DML, migration, seed, backup or restore; no tests or GitHub Actions run; no production backend/configuration change; no payment enablement, merge, PR or deployment.
