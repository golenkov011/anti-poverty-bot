# G259 — Runtime Writer-to-UserAuthorizationFence Coverage Matrix

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Type: read-only static source/callsite inventory; no implementation authorization.

## 1. Purpose and scope

G259 converts the approved O246 fence-first rule into a source-level coverage matrix. It identifies the current runtime entry points, persistence writers, provider dispatchers and read-only paths that must be considered before introducing UserAuthorizationFence.

This is a bounded audit of the current root runtime modules and contract modules listed below. It is not a claim that every dynamic/imported/transitive call in the whole repository has been AST-validated. The repository callsite manifest still has a stale commercial.py fingerprint and its AST validator has not been executed against this exact branch.

## 2. Exact source baseline

All files were fetched from branch integration/final-diagnostic-polling-postgres-2026-12-21.

| File | Blob SHA |
|---|---|
| commercial.py | 7b5fdc0f84917926f5acb73321ba3a35fba60907 |
| commercial_storage.py | 9dccc2ba2efa911d08fe3a1a1e7cd9cc39275f17 |
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 |
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c |
| storage.py | c09a051b452123071991cea517d53b124185d91b |
| ai_assistant.py | 09dde00bc9ecdabc917d8b17958996670fce72e0 |
| reminder_repository.py | f32e4bdf562262ff705390bd94c5e53ce21717ab |
| external_operation.py | d7afd92a65e29467398a275a87151cdcceb94f18 |
| external_operation_repository.py | 867adee80fe546f68f925e91ed4a977c47937eb0 |
| external_operation_coordinator.py | faa62ff875b5e3e972dd9346408c81e161e06ba3 |
| transaction_uow.py | 17bc1a32b33e597d9d50897866a68a82e83bed50 |
| generation_repository.py | 65d1228e717fc8f022f6c6a636aa6e601a45f9fc |
| product_repository.py | e920f15e05565db017fa421f4a31a6594662b4b2 |

No UserAuthorizationFence implementation or concrete shared operational UoW was found in the reviewed runtime surface. The earlier G243 lexical scan also found no exact UserAuthorizationFence symbol among the 24 root-level Python files. This is a source-surface finding, not a proof that no equivalent mechanism exists in any unreviewed module or external service.

## 3. Writer and dispatcher matrix

### 3.1 Payment, subscription and external payment effects

| Runtime entry / caller | Current persistence writers or readers | Provider boundary | Fence requirement |
|---|---|---|---|
| Purchase / invoice flow: commercial.py::_buy | create_payment_intent, mark_payment_intent_failed, get_subscription, get_subscription_for_cancellation, has_unresolved_payment_activity | bot.create_invoice_link | User fence must serialize account-close/authorization state against new purchase intent and invoice dispatch. Payment intent/checkout lock remains a separate domain lock. |
| Pre-checkout: commercial.py::validate_pre_checkout | get_payment_intent, claim_payment_intent_for_checkout, has_accepted_terms | Telegram pre-checkout answer | Revalidate close/authorization and exact intent state before approving checkout. |
| Paid event: commercial.py::successful_payment | record_telegram_payment_event, activate_subscription, record_confirmed_payment_for_review, mark_telegram_payment_event_processed; add_plan_tasks for applicable product path | Telegram payment update is inbound; later user message response | Delayed paid event after committed close must be evidence/review, not automatic entitlement. Payment lock order remains payment-domain local order after the fence where cross-context authorization is required. |
| Subscription update: commercial.py::subscription_updated | sync_subscription_auto_renew | Inbound Telegram subscription update | Must not reverse or bypass a committed close/account-delete state; exact payment-chain evidence still required. |
| User cancellation: commercial.py::cancel_subscription | get_subscription_for_cancellation, mark_subscription_cancelled | bot.edit_user_star_subscription | Fence first; exact subscription and ExternalOperation marker must be committed before Telegram; result and local sync reconciled after network. |
| Admin chain cancellation: commercial.py::admin_confirm_chain_cancellation / admin_reconcile_chain_cancellation | get_telegram_subscription_chain, claim/finish confirmation, mark_telegram_subscription_chain_cancelled | bot.edit_user_star_subscription | Same canonical provider-effect identity as user/account-delete cancellation; admin authorization does not create a second provider identity. |
| Refund: commercial.py::admin_refund | get_payment_by_charge_id, mark_payment_refund_pending/refunded, mark_subscription_cancelled, record_orphan_star_payment_for_refund | bot.edit_user_star_subscription; bot.refund_star_payment | Fence first for user-scoped close precedence; cancellation and refund remain separate correlated ExternalOperations; ambiguous outcome blocks blind retry. |
| Payment recovery/admin review routes | prepare/claim/release/recover confirmation; event and payment lookups; event review/finalization | Authoritative Telegram history lookup is currently operator-driven; no automatic provider mutation for read-only review | Read-only review may remain read-only, but any entitlement mutation must acquire fence and payment serialization and preserve close precedence. |

Payment storage functions in commercial_storage.py that write payment/subscription state include create_payment_intent, claim_payment_intent_for_checkout, activate_subscription, record_confirmed_payment_for_review, recover_confirmed_first_payment, mark_telegram_payment_event_processed, mark_telegram_subscription_chain_cancelled, mark_subscription_cancelled, sync_subscription_auto_renew, mark_payment_refund_pending, mark_payment_refunded, recover_confirmed_renewal_payment, record_orphan_star_payment_for_refund and reconcile_payment_event_as_processed.

These functions currently own their storage transactions. They must not be called from inside a future composed operational UoW unless separately refactored into connection-accepting methods under explicit approval.

### 3.2 AI consent, accounting and answer delivery

| Runtime entry / caller | Current persistence writers or readers | Provider boundary | Fence requirement |
|---|---|---|---|
| AI consent grant: commercial.py::ai_consent | has_privacy_consent, set_ai_consent | None | Consent change increments/updates authorization version under the same per-user fence used by /ask dispatch. |
| AI consent revoke: commercial.py::ai_revoke | revoke_ai_consent | None | Must fence in-flight authorization. Before invocation marker: prevent provider call. After marker: preserve potentially billable evidence and suppress answer delivery independently. |
| AI request: commercial.py::ask_ai | get_subscription, has_privacy_consent, has_ai_consent, begin_ai_request, settle_ai_request_by_id | AI provider call; then Telegram message.answer | Fence at reservation and again at durable invocation authorization; provider call outside DB transaction; separate durable answer-delivery state remains absent. |
| AI reconciliation: admin_confirm_ai_request_review | claim_ai_request_reconciliation, reconcile_ai_request | No automatic provider invocation in reviewed path | Evidence/reconciliation mutations must preserve the same AI request lock order and cannot erase unresolved evidence after revoke/close. |
| Privacy revoke/account delete | revoke_privacy_consent/delete_account_data currently delete user AI rows and confirmations | Telegram auto-renew cancellation only in account-delete route | Fence first; unresolved in-flight provider/accounting evidence must be handed off/preserved before destructive user-data cleanup. |

AI storage writers include set_ai_consent, revoke_ai_consent, begin_ai_request, _finish_ai_request, prepare_ai_request_reconciliation, claim_ai_request_reconciliation, reconcile_ai_request and legacy aggregate quota/cost APIs. The legacy APIs remain in source; G212 is only a bounded callsite inventory and did not authorize removal.

The current /ask path reserves accounting before provider call, but no durable invocation-start marker or answer-delivery record is wired. The quota period and exact counting semantics remain open under O203-06/G208-G214; G259 does not change them.

### 3.3 Privacy revoke and account deletion

| Runtime entry | Current sequence / storage calls | Fence requirement |
|---|---|---|
| bot.py::confirm_privacy_revoke | revoke_privacy_consent | Acquire fence first; commit privacy authorization-version/block transition before any cleanup; do not cancel subscription as a side effect of privacy revoke. |
| bot.py::confirm_delete_me | get_subscription_for_cancellation → Telegram cancellation → mark_subscription_cancelled → delete_account_data | Must begin with durable fence + G34 close intent; Telegram cancellation must be owned by ExternalOperation with RUNNING committed before the provider call; no cleanup before G34 ledger receipt. |
| commercial.py::ai_revoke | revoke_ai_consent | AI-only revoke is distinct from full privacy revoke and account deletion; fence the AI dispatch/answer path without deleting payment entitlement. |
| commercial_storage.py::delete_account_data | deletes user-scoped product/AI data and updates subscription state | Current function does not acquire payment_user_locks for subscription updates and has no G34 operation/ledger checkpoint. It cannot be treated as the future close orchestrator. |
| commercial_storage.py::revoke_privacy_consent | deletes user-scoped AI/product data but preserves payment ledger/subscription | Current function has no shared fence and is not G34 cleanup. |

Current account deletion is sequential and does not have a durable G34 close ledger/checkpoint or integrated ExternalOperation receipt. Current privacy revoke intentionally does not cancel subscription auto-renew. These behaviors must remain distinct.

### 3.4 Diagnostic, product, task and financial-profile writes

| Runtime entry / caller | Current writers | Fence requirement |
|---|---|---|
| Diagnostic progress: bot.py::persist_progress and diagnostic answer handlers | storage.py::save_progress, get_progress, delete_progress | User fence before writes; stale progress mutation after close/revoke must be rejected or scoped to the current authorization generation. |
| Diagnostic finalization: bot.py::p_stability | commercial_storage.py::finalize_diagnostic; reads snapshots | Fence first; completed profile, snapshot, tasks, reminders and plan revision must commit under one user authorization context. |
| Alternate plan generation: commercial.py plan-generation path | commercial_storage.py::add_plan_tasks | Fence first; avoid writes to a closing/closed user context. |
| Task completion/reschedule/rebalance | complete_task, reschedule_task, rebalance_overdue_tasks | Fence first; use exact task state/revision; reminder occurrence revision must not be overwritten by stale workers. |
| Archived task carry-forward | carry_forward_archived_task | Fence first; retain unique supersedes-task constraint and atomic task/reminder insertion; close/cleanup must serialize against successor creation. |
| Expense analysis saved report | save_expense_breakdown, delete_expense_breakdown | Fence first for persisted personal data; FSM draft is volatile and must not be confused with durable storage. |
| Debt/savings plan wizards | reviewed handlers primarily use FSM state before final response; no separate durable writer was identified in the bounded call graph | Do not invent a persistent record. If later persistence is added, it requires explicit fence and retention design. |

storage.py::complete_diagnostic exists but no caller was found in the bounded runtime route scan; the live finalization path uses commercial_storage.finalize_diagnostic. Do not treat the unused function as a live writer without a wider callsite proof.

### 3.5 Reminder settings and delivery

| Runtime entry / caller | Current persistence writers/readers | Provider boundary | Fence requirement |
|---|---|---|---|
| commercial.py::reminders | get_reminder_settings, set_reminder_interval_hours, set_reminder_timezone, set_reminder_daily_time, set_reminders | None | Opt-in/off and schedule-setting changes increment or validate authorization/schedule revision under fence. |
| commercial.py::reminder_worker | get_due_reminders, is_reminder_due, get_due_task_reminders, is_task_reminder_due, subscription/consent reads, advance_reminder, advance_task_reminder | bot.send_message | O246-04: one transaction validates fence, consent, entitlement, opt-in, task revision, occurrence lease and writes ExternalOperation RUNNING; Telegram only after commit. |
| Task writers: completion/reschedule/archive/carry-forward | task and task_reminders tables | None | Same fence first; task status/revision must serialize with occurrence authorization. |

The current worker is a separate asyncio task from polling. It has no durable occurrence claim/lease, no ExternalOperation wiring, no shared fence, and no durable UNKNOWN recovery. The existing ReminderQueueRepository and ReminderDeliveryGateway are protocols, not runtime adapters.

### 3.6 Read-only paths

The following reviewed route families are read-only with respect to the protected domain state, subject to normal message/UI responses:
- plan display, history, calendar, task schedule history and progress display;
- archived task list before carry-forward is confirmed;
- subscription/payment audit and queue-status inspection;
- AI pending-review listing and payment event listing;
- reminder settings read;
- privacy/terms information display;
- last diagnostic result and financial-history reads.

Read-only queries should not acquire a write lock solely to display data. However, any read used to authorize a later mutation or provider call is only a preliminary read; the final authorization must be revalidated under UserAuthorizationFence in the same transaction as the durable mutation/invocation marker.

## 4. Fence coverage classification

| Class | Meaning | Current result |
|---|---|---|
| F0 | No fence implementation / no concrete fence capability in reviewed runtime | Current state across the reviewed paths |
| F1 | Fence required before user-scoped durable mutation | Payment, AI consent/accounting, privacy/delete, diagnostic/product/task, reminder settings |
| F2 | Fence required again at provider dispatch boundary | Invoice creation/checkout authorization where applicable; Telegram subscription cancellation/refund; AI provider invocation; reminder send |
| F3 | Fence not required for pure display/read-only query | Read-only route families, unless the result is then used for an external effect |
| F4 | Evidence-preserving exception after invocation marker | AI/Telegram effects already marked RUNNING: do not erase minimum outcome evidence; suppress later answer/new occurrences as policy requires |

The exact fence scope for financial audit aggregates that survive user deletion remains subject to D-04/D-05/D-09/O-113 legal and retention decisions. G259 does not decide which personal fields are retained.

## 5. Cross-cutting implementation constraints

- UserAuthorizationFence must be the first serialization resource where the operation changes user authorization or authorizes a user-scoped mutation/provider dispatch.
- A single transaction must bind the current fence version to the protected mutation or durable RUNNING marker.
- Do not hold a DB transaction open across Telegram or AI provider network calls.
- Do not call existing high-level storage functions that open/commit their own get_db() connection from inside a future composed UoW.
- Preserve payment_user_locks and the established payment-local row order after the fence; do not silently broaden the Payment-only UoW with product/lifecycle locks.
- G34 remains separate from the authorization fence and owns lifecycle steps, ledger receipt, cleanup checkpoints and final CLOSED state.
- One generic ExternalOperation owns each external provider effect; no reminder-only or lifecycle-only competing provider journal.
- Read-only route handlers do not gain write capabilities merely because a future shared service is injected.
- No current source is changed by this inventory.

## 6. G259 findings and unresolved proof

- G259-F01 HIGH: no concrete UserAuthorizationFence implementation or shared operational transaction capability exists in the reviewed runtime source surface.
- G259-F02 HIGH: payment, AI, privacy/delete, product/task and reminder writers have no common first-lock authorization boundary.
- G259-F03 HIGH: current account deletion crosses Telegram and payment storage before deleting data, but has no G34 close intent/ledger/checkpoint or canonical ExternalOperation handoff.
- G259-F04 HIGH: AI consent revoke is not serialized with in-flight provider invocation or answer delivery.
- G259-F05 HIGH: reminder worker authorization and Telegram send are separate from task/revoke/close mutations; durable occurrence lease and UNKNOWN handling are absent.
- G259-F06 HIGH: legacy storage helpers own independent transactions and cannot be nested in a composed operational UoW.
- G259-F07 MEDIUM: diagnostic progress uses storage.py while finalization uses commercial_storage.py; both must participate in the same authorization generation despite different storage modules.
- G259-F08 MEDIUM: product_repository/reminder_repository/generation_repository/ExternalOperation adapters are contracts/protocols rather than a concrete shared runtime persistence path in the reviewed baseline.
- G259-F09 MEDIUM: the callsite manifest is not AST-validated against the current commercial.py fingerprint; this inventory does not close G221/G243.

## 7. Required next proof work

1. G260: map each transaction capability to the exact writer methods it must expose, identify prohibited legacy nested calls, and define transaction boundaries without choosing unapproved source APIs.
2. Extend the resource graph to include all writer rows and provider marker transactions.
3. Prove the fence-first order against every existing local lock order and unique-index conflict.
4. Only after static closure, prepare exact source-file and test-authoring permission packets. No implementation permission is implied.

## 8. Non-actions and permission boundary

G259 is documentation-only:
- no source/test file changed or authored;
- no tests or compile run;
- no schema, DDL, migration, database or Neon operation;
- no Telegram/provider API call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge, retarget, close or PR workflow operation.

G34-O1..O5, D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10, O-113-01..10, R241 reminder product decisions and detailed O203-06 quota semantics remain open. Exact source, test, schema, database and production permissions remain not granted.
