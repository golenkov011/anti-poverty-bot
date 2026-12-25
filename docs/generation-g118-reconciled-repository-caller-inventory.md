# G118 — reconciled repository caller inventory

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** READ-ONLY INVENTORY RECONCILIATION / NO SOURCE CHANGES  
**Основание:** G115/G116/G117; current `docs/generation-callsite-manifest.json`; existing generation callsite inventory/fence audit.

## 1. Purpose

G118 reconciles the machine-readable direct-call baseline with the previously identified consent, financial-history, diagnostic, paid-product, reminder and deletion flows. It prevents the narrower /financial_history audit from being mistaken for the full migration surface.

## 2. Manifest baseline

The current branch manifest declares:
- manifest version: 1;
- total direct callsite rows: 140;
- total direct imported module-level calls: 156;
- source files represented: `bot.py`, `commercial.py`, `main.py`;
- manifest source SHAs: `bot.py` e1e035661546697cdfb589c70104fbf21d64ebe9, `commercial.py` 09f496b1bf98b6ab05451ef1773a2513f8d98253, `main.py` 64856fc238d3542f00304d78e63886ea6d90741c.

The manifest description explicitly limits its scope to direct calls to imported module-level storage functions. It is not a full call graph, SQL inventory, dynamic dispatch inventory, or proof of generation fencing. It does not establish that every test/helper/admin path is covered.

The current manifest blob SHA is `964a8dd83d868fbe645a7cd2c35bd2814cb59230`.

## 3. User/product-relevant direct callsites

A broad name-based filter for consent, financial, diagnostic, user, progress, task, plan, expense, debt, savings, reminder and deletion APIs returns **66 rows**. This is a review shortlist, not a severity classification; some entries (e.g. reminders or paid product) require different treatment from consent/snapshot APIs.

| Source | Storage module | API | Caller | Count |
|---|---|---|---|---:|
| `bot.py` | `commercial_storage` | `accept_privacy_consent` | `cmd_accept_privacy` | 1 |
| `bot.py` | `storage` | `delete_progress` | `cmd_cancel` | 1 |
| `bot.py` | `commercial_storage` | `get_financial_snapshots` | `cmd_financial_history` | 1 |
| `bot.py` | `commercial_storage` | `has_privacy_consent` | `cmd_financial_history` | 1 |
| `bot.py` | `storage` | `get_user` | `cmd_last_result` | 1 |
| `bot.py` | `commercial_storage` | `has_privacy_consent` | `cmd_last_result` | 1 |
| `bot.py` | `commercial_storage` | `list_tasks` | `cmd_last_result` | 1 |
| `bot.py` | `commercial_storage` | `has_privacy_consent` | `cmd_start` | 1 |
| `bot.py` | `commercial_storage` | `delete_account_data` | `confirm_delete_me` | 1 |
| `bot.py` | `commercial_storage` | `get_subscription_for_cancellation` | `confirm_delete_me` | 1 |
| `bot.py` | `commercial_storage` | `mark_subscription_cancelled` | `confirm_delete_me` | 1 |
| `bot.py` | `commercial_storage` | `revoke_privacy_consent` | `confirm_privacy_revoke` | 1 |
| `bot.py` | `commercial_storage` | `finalize_diagnostic` | `p_stability` | 1 |
| `bot.py` | `commercial_storage` | `get_financial_snapshots` | `p_stability` | 1 |
| `bot.py` | `storage` | `save_progress` | `persist_progress` | 1 |
| `bot.py` | `commercial_storage` | `has_privacy_consent` | `require_current_privacy_consent` | 1 |
| `bot.py` | `storage` | `get_progress` | `start_diag` | 1 |
| `bot.py` | `commercial_storage` | `has_privacy_consent` | `start_diag` | 1 |
| `commercial.py` | `commercial_storage` | `has_privacy_consent` | `_require_debt_plan_access` | 1 |
| `commercial.py` | `commercial_storage` | `has_privacy_consent` | `_require_expense_privacy_consent` | 1 |
| `commercial.py` | `commercial_storage` | `has_privacy_consent` | `_require_savings_plan_access` | 1 |
| `commercial.py` | `commercial_storage` | `has_privacy_consent` | `ai_consent` | 1 |
| `commercial.py` | `commercial_storage` | `set_ai_consent` | `ai_consent` | 1 |
| `commercial.py` | `commercial_storage` | `revoke_ai_consent` | `ai_revoke` | 1 |
| `commercial.py` | `storage` | `get_user` | `ask_ai` | 1 |
| `commercial.py` | `commercial_storage` | `has_ai_consent` | `ask_ai` | 1 |
| `commercial.py` | `commercial_storage` | `has_privacy_consent` | `ask_ai` | 1 |
| `commercial.py` | `commercial_storage` | `carry_forward_archived_task` | `carry_archived_task` | 1 |
| `commercial.py` | `commercial_storage` | `utc_now` | `carry_archived_task` | 1 |
| `commercial.py` | `commercial_storage` | `delete_expense_breakdown` | `delete_saved_expense_analysis` | 1 |
| `commercial.py` | `commercial_storage` | `save_expense_breakdown` | `finish_expense_analysis` | 1 |
| `commercial.py` | `commercial_storage` | `complete_task` | `mark_task_done` | 1 |
| `commercial.py` | `commercial_storage` | `get_plan_calendar` | `mark_task_done` | 1 |
| `commercial.py` | `commercial_storage` | `rebalance_overdue_tasks` | `mark_task_done` | 1 |
| `commercial.py` | `commercial_storage` | `task_progress` | `mark_task_done` | 1 |
| `commercial.py` | `commercial_storage` | `get_subscription` | `plans` | 1 |
| `commercial.py` | `commercial_storage` | `advance_reminder` | `reminder_worker` | 2 |
| `commercial.py` | `commercial_storage` | `advance_task_reminder` | `reminder_worker` | 2 |
| `commercial.py` | `commercial_storage` | `cleanup_expired_expense_breakdowns` | `reminder_worker` | 1 |
| `commercial.py` | `commercial_storage` | `get_due_reminders` | `reminder_worker` | 1 |
| `commercial.py` | `commercial_storage` | `get_due_task_reminders` | `reminder_worker` | 1 |
| `commercial.py` | `commercial_storage` | `get_subscription` | `reminder_worker` | 2 |
| `commercial.py` | `commercial_storage` | `has_privacy_consent` | `reminder_worker` | 2 |
| `commercial.py` | `commercial_storage` | `is_reminder_due` | `reminder_worker` | 1 |
| `commercial.py` | `commercial_storage` | `is_task_reminder_due` | `reminder_worker` | 1 |
| `commercial.py` | `commercial_storage` | `set_reminders` | `reminder_worker` | 4 |
| `commercial.py` | `commercial_storage` | `get_reminder_settings` | `reminders` | 2 |
| `commercial.py` | `commercial_storage` | `set_reminder_daily_time` | `reminders` | 1 |
| `commercial.py` | `commercial_storage` | `set_reminder_interval_hours` | `reminders` | 1 |
| `commercial.py` | `commercial_storage` | `set_reminder_timezone` | `reminders` | 1 |
| `commercial.py` | `commercial_storage` | `set_reminders` | `reminders` | 1 |
| `commercial.py` | `commercial_storage` | `reschedule_task` | `reschedule_plan_task` | 1 |
| `commercial.py` | `commercial_storage` | `get_archived_open_tasks` | `show_archived_plan_tasks` | 1 |
| `commercial.py` | `commercial_storage` | `list_tasks` | `show_plan` | 1 |
| `commercial.py` | `commercial_storage` | `get_plan_calendar` | `show_plan_calendar` | 1 |
| `commercial.py` | `commercial_storage` | `rebalance_overdue_tasks` | `show_plan_calendar` | 1 |
| `commercial.py` | `commercial_storage` | `utc_now` | `show_plan_calendar` | 1 |
| `commercial.py` | `commercial_storage` | `get_plan_history` | `show_plan_history` | 1 |
| `commercial.py` | `commercial_storage` | `get_financial_snapshots` | `show_progress` | 1 |
| `commercial.py` | `commercial_storage` | `get_plan_adherence` | `show_progress` | 1 |
| `commercial.py` | `commercial_storage` | `get_repeatedly_rescheduled_tasks` | `show_progress` | 1 |
| `commercial.py` | `commercial_storage` | `task_progress` | `show_progress` | 1 |
| `commercial.py` | `commercial_storage` | `get_task_schedule_history` | `show_task_schedule_history` | 1 |
| `commercial.py` | `commercial_storage` | `add_plan_tasks` | `successful_payment` | 1 |
| `commercial.py` | `storage` | `get_user` | `successful_payment` | 1 |
| `commercial.py` | `commercial_storage` | `get_expense_breakdown` | `view_expense_analysis` | 1 |

## 4. Caller clusters and migration implications

### 4.1 Consent and privacy
Direct consent-related callers include:
- `bot.py`: `cmd_accept_privacy`, `cmd_start`, `require_current_privacy_consent`, `start_diag`, `cmd_last_result`, `cmd_financial_history`, `confirm_privacy_revoke`;
- `commercial.py`: paid debt/expense/savings access gates, AI consent, AI request, reminder worker consent checks.

Implication: replacing only the /financial_history check is insufficient. Consent authorization must be migrated consistently across diagnostic, paid financial, AI and reminder flows. AI consent remains separate from privacy consent. Each flow needs an explicit rule about whether the same captured generation context must be carried through FSM, provider call, settlement and delivery.

### 4.2 Diagnostic and profile
Direct callers include `persist_progress`, `start_diag`, `p_stability`, `cmd_last_result`, and the consent guards above.

Implication: the generation context must be captured once at scenario entry and retained in FSM/progress; it must not be re-resolved by user_id on each message. Diagnostic finalization, snapshot creation, task plan and progress deletion must share one transaction and exact generation owner.

### 4.3 Financial history and snapshots
Direct snapshot callers in the manifest:
- `bot.py:cmd_financial_history`;
- `bot.py:p_stability`;
- `commercial.py:show_progress`.

Implication: all three read paths must use the context-bound ProductRepository. A new /financial_history-only adapter would leave comparison/progress paths able to read legacy user_id-only rows.

### 4.4 Plans, tasks and reminders
The manifest includes task completion, rescheduling, carry-forward, calendar/history, archived tasks, task schedule history, progress aggregation, reminder configuration and reminder worker calls.

Implication: these APIs are generation-owned product state. Workers must carry generation identity in due envelopes; stale tasks/reminders must not resolve the user's new active generation after close. Archive/carry-forward semantics need explicit owner policy.

### 4.5 Expenses, debt, savings and AI
The manifest includes expense breakdown persistence/view/delete, debt/savings/expense privacy gates, AI consent/revoke, AI request and provider-facing user/profile lookups.

Implication: temporary FSM drafts, completed expense reports, AI request reservations/settlements and post-provider responses must retain the exact originating context. Global AI provider budget is not the same as per-user generation quota.

### 4.6 Account deletion and payment boundary
The manifest includes `confirm_delete_me`, exact subscription lookup/cancellation sync, and `delete_account_data`.

Implication: product deletion must be coordinated with generation close and G34 procedure. Payment ledger/charge records are a separate bounded context; their retention and entitlement behavior after revoke/delete remain explicit legal/owner decisions.

## 5. Migration disposition matrix

| Cluster | Direct caller coverage | Target contract | Priority | Status |
|---|---|---|---|---|
| Privacy consent | multiple bot + commercial handlers | ConsentEvent/Projection + exact policy + shared lifecycle fence | P0 | OPEN |
| Diagnostic/profile/progress | bot handlers + storage APIs | immutable UserDataContext; generation-aware profile/progress | P0 | OPEN |
| Snapshots/history | 3 direct callers in bot/commercial | generation-scoped Product UoW; no legacy fallback | P0 | OPEN |
| Plans/tasks/schedule | commercial handlers/workers | generation-scoped product repositories and ownership joins | P1 | OPEN |
| Reminders | commands + worker | generation-bound due envelope + send-intent reconciliation | P1 | OPEN |
| Expenses/debt/savings | paid FSM handlers | same context across all wizard steps; fail closed | P1 | OPEN |
| AI consent/requests | AI handlers/provider workflow | separate AI consent + immutable request generation + settlement/delivery fence | P1 | OPEN |
| Account deletion/revoke | bot handlers | G34 versioned lifecycle saga + B3 evidence | P0 | OPEN |
| Payments/subscriptions | payment handlers/recovery | separate payment bounded context; exact charge/chain semantics | separate | POLICY OPEN |

## 6. What this inventory does and does not prove

**Proves within its declared scope:**
- the machine-readable manifest currently contains 140 direct-call rows and 156 direct calls;
- the listed direct callers are mapped to source file, storage module, API, caller function and count;
- the filtered list identifies 66 direct-call rows that should be reviewed for user/product/generation ownership.

**Does not prove:**
- all dynamic SQL, direct SQL calls, repository calls, callbacks, decorators, indirect wrappers or worker entry paths;
- no other Python file or test invokes storage APIs dynamically;
- current database schema/rows match source DDL;
- any caller is already generation-safe;
- tests pass or runtime behavior is correct.

The existing inventory/fence-audit documents cover additional storage functions and target requirements; they must be reconciled with this manifest, not treated as a replacement for a fresh AST/source audit. A final implementation PR must refresh the manifest and source SHAs and close all uncovered direct/indirect calls.

## 7. Required next audit before implementation

1. Re-run the pure AST manifest generator only in an authorized test/verification window; do not run it now if that would violate current test/Actions restrictions.
2. Compare manifest source SHAs with current branch head before every implementation packet.
3. Search all Python source and tests for direct imports and calls into `storage` and `commercial_storage`, including aliased imports and dynamic `getattr`/wrapper patterns.
4. Inventory direct SQL against user-owned tables, including helper queries and cleanup jobs.
5. Inventory callbacks, FSM state payloads, reminder due envelopes and background worker handoffs for generation identity.
6. Reconcile payment/entitlement flows separately; do not force product generation context into every payment record.
7. Update the manifest only from actual static tooling output; do not hand-edit counts or claim full coverage without evidence.

## 8. Approval boundaries

- A2/B3 and D-03 remain approved only within their recorded scope.
- G34 and remaining D-01–D-10 decisions remain open as previously recorded.
- G118 grants no source, schema, database, test, Actions, production, deployment, merge or PR workflow approval.
- Existing timing restrictions remain in force.

## 9. Execution record

- Manifest fetched from the exact branch and parsed read-only.
- No source code or manifest was modified.
- No compile, tests, GitHub Actions, database access, production, Neon, Infrlo, Telegram API, deployment, merge or PR workflow action was performed.
