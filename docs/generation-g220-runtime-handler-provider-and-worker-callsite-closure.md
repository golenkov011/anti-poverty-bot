# G220 — Runtime handler, provider and worker callsite closure

**Status:** bounded static source audit; no runtime verification  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Scope:** close G219 gaps for account deletion/privacy revoke, AI provider invocation, reminders/task routes, and runtime router wiring.

## 1. Evidence baseline

Exact branch files fetched for this review:

| File | Blob SHA |
|---|---|
| `bot.py` | `e1e035661546697cdfb589c70104fbf21d64ebe9` |
| `commercial.py` | `7b5fdc0f84917926f5acb73321ba3a35fba60907` |
| `commercial_storage.py` | `9dccc2ba2efa911d08fe3a1fae7cd9cc39275f17` |
| `storage.py` | `c09a051b452123071991cea517d53b124185d91b` |
| `ai_assistant.py` | `09dde00bc9ecdabc917d8b17958996670fce72e0` |
| `main.py` | `64856fc238d3542f00304d78e63886ea6d90741c` |

Line numbers below refer only to these exact blobs. The inventory is bounded to the runtime modules above; it is not a repository-wide symbol index.

## 2. Router registration and runtime topology

`main.py` initializes `storage.init_db()` and `commercial_storage.init_commercial_db()`, creates an aiogram Dispatcher with `MemoryStorage()`, includes `bot.router` and `commercial.router`, and starts polling and `reminder_worker(bot)` as separate asyncio tasks through `run_workers`. Polling uses `handle_as_tasks=False`; this serializes polling updates within that polling loop but does not serialize the independent reminder task or database transactions across processes.

### 2.1 `bot.router` — account, consent and diagnostics

Registered handlers:

| Entry | Handler |
|---|---|
| `/start` | `cmd_start` |
| `/privacy` | `cmd_privacy` |
| `/accept_privacy` | `cmd_accept_privacy_command` |
| consent button text | `cmd_accept_privacy` |
| `/revoke_privacy` | `cmd_revoke_privacy` |
| revoke confirmation FSM | `confirm_privacy_revoke` |
| `/info` | `cmd_info` |
| `/last_result` | `cmd_last_result` |
| `/financial_history` | `cmd_financial_history` |
| `/delete_me` | `cmd_delete_me` |
| delete confirmation FSM | `confirm_delete_me` |
| `/cancel` | `cmd_cancel` |
| start-diagnostic button | `start_diag` |
| ten diagnostic FSM states | `p_income`, `p_essential`, `p_discretionary`, `p_debt`, `p_savings`, `p_overdue`, `p_tracking`, `p_budget`, `p_impulse`, `p_stability` |

The router is globally filtered to private chats. Financial diagnostic answers therefore do not run in group chats.

### 2.2 `commercial.router` — business and paid-product routes

The source registers these route families:

- Terms and tariff: `/terms`, `/accept_terms`, callback `accept_terms`, `/plans`.
- Purchase and payment: `buy:helper|premium`, `/buy_helper`, `/buy_premium`, pre-checkout, subscription update, successful-payment message.
- Subscription and payment administration: `/chain_cancel_pending`, `/cancel_chain`, `/confirm_cancel_chain`, `/cancel_subscription`, `/refund`, `/ops_status`, `/payment_reconcile`, `/payment_review`, `/payment_recovery_pending`, `/payment_recover`, `/confirm_payment_recover`, `/payment_events`, `/payment_event_review`, `/subscription_chains`, `/subscription_audit`, `/paysupport`, `/payment_renewal_recover`, `/confirm_payment_renewal_recover`, `/reconcile_chain_cancel`, `/payment_event_reconcile`.
- AI operations: `/ai_requests_pending`, `/ai_request_review`, `/confirm_ai_request`, `/ai_consent`, `/ai_revoke`, `/ask`.
- Expense analysis: `/expenses`, `/expenses_cancel`, `/expenses_view`, `/expenses_delete`, `/expenses_done`, `ExpenseAnalysisForm.entering`.
- Savings and debt planning: `/savings_plan`, `/savings_plan_cancel`, savings FSM states; `/debt_plan`, `/debt_plan_cancel`, `/debt_done`, debt FSM states.
- Plan and task lifecycle: `/plan`, `/calendar`, `/plan_history`, `/plan_archive`, `/carry_task`, `/task_history`, `/done`, `/reschedule`, `/progress`.
- Reminder controls: `/reminders`.

This closes the route-registration gap for the named payment, AI, task, and reminder workflows in the reviewed module. It does not prove that no additional dynamic registrations exist elsewhere in the repository.

## 3. Account deletion and privacy-revoke exact sequence

### 3.1 Privacy revoke

1. `/revoke_privacy` clears the current FSM state and enters `PrivacyActions.revoke_confirmation`.
2. Confirmation accepts only `ОТКАЗ` / `ОТОЗВАТЬ`; cancellation changes no persistent data.
3. `confirm_privacy_revoke` calls `revoke_privacy_consent(user_id)`.
4. The storage function opens its own `get_db()` connection, deletes AI reconciliation confirmations for the user's requests, then deletes user-scoped rows in a fixed loop: privacy acceptances, answers, diagnostic progress, snapshots, plan/task/reminder data, AI consent, AI usage, AI requests, expense breakdowns, payment intents and payment recovery confirmations; it commits once.
5. The handler then reports completion. Payment ledger and subscription records are intentionally retained; subscription cancellation is not performed.

**Concurrency consequence:** the deletion transaction removes AI confirmation/usage/request rows but does not use a shared authorization fence. It also deletes confirmation rows before usage and requests, which must be reconciled with the AI request→usage locking sequence identified in G202/G215. No live deadlock is claimed.

### 3.2 Account deletion

1. `/delete_me` clears FSM state and asks for explicit confirmation.
2. `confirm_delete_me` accepts only `УДАЛИТЬ` / `УДАЛИТЬ МОИ ДАННЫЕ`.
3. It reads `get_subscription_for_cancellation(user_id)`.
4. If a subscription is returned, it calls Telegram `edit_user_star_subscription(user_id, exact telegram_charge_id, is_canceled=True)`.
5. If Telegram does not confirm, the flow stops before local deletion.
6. It then calls `mark_subscription_cancelled(user_id, exact charge_id)`; false/error stops the flow and warns that Telegram auto-renew may already have been disabled.
7. Only after this does it call `delete_account_data(user_id)`.
8. `delete_account_data` opens a separate DB connection/transaction, deletes AI reconciliation confirmations and user-scoped product/AI/consent/expense/payment-intent/recovery/snapshot/progress/profile rows, updates all subscription rows for the user to cancelled/auto_renew=0, retains the payment ledger, and commits.
9. The handler reports the retained payment evidence and deleted user data.

**Important boundary:** Telegram cancellation is an external side effect before the local cancellation sync and before account-data deletion. These are separate commits and there is no durable G34 close ledger/checkpoint or ExternalOperation receipt joining them. `delete_account_data` itself updates subscriptions without acquiring the `payment_user_locks` mutex used by payment mutation paths. The current flow is sequential in one handler but is not a restartable cross-system saga.

### 3.3 Diagnostic writes and cancellation

- `persist_progress` calls `storage.save_progress`; the ten FSM handlers call the shared progress helper as answers are accepted.
- Final diagnostic completion calls `finalize_diagnostic(answers, result, task_titles, horizon_days)` from the last diagnostic state. It is the atomic profile/snapshot/task writer used by this handler.
- `/cancel` clears paid wizard FSM drafts without deleting diagnostic progress; for the diagnostic path it calls `storage.delete_progress(user_id)`.
- `/start` and diagnostic FSM state clearing are in-memory FSM operations; they are not a durable close fence.

## 4. AI consent, provider call graph and failure classification

### 4.1 Consent handlers

- `/ai_consent` first checks current privacy consent, then calls `set_ai_consent(user_id)`, then sends a disclosure message.
- `/ai_revoke` calls `revoke_ai_consent(user_id)`; the storage function deletes the `ai_consents` row and commits. The handler immediately replies that consent is revoked.
- The revoke path does not update/fence an already reserved or in-flight AI request and does not suppress a later answer delivery in an already running `/ask` coroutine.

### 4.2 Exact `/ask` call sequence

1. Check privacy consent.
2. Parse question.
3. Read active subscription.
4. Check separate AI consent.
5. Read global monthly request and budget limits from environment; require positive values.
6. Check provider configuration.
7. Resolve tariff quota.
8. Read completed diagnostic profile and calculate current diagnostic result.
9. Build provider summary with exact numeric ruble values for income, essential/discretionary expenses, debt payment and monthly balance, plus debt ratio, reserve months, arrears, income stability and risk level.
10. Redact obvious email/phone/long digit sequences in the user's question and cap it at 800 characters.
11. Calculate maximum cost reserve and call `begin_ai_request(user_id, limit, reserve_kopecks, UTC YYYY-MM period)`. This creates the durable reservation before the provider request.
12. Call `answer_financial_question(safe_question, summary)`.
13. On any provider/helper exception, retain the reservation for manual reconciliation and tell the user not to retry immediately.
14. On provider success, call `settle_ai_request_by_id(request_id, input_tokens, output_tokens, cost_kopecks)`.
15. If settlement fails, do not send the answer; retain the conservative accounting state for reconciliation.
16. If settlement succeeds, call `message.answer(answer)`.

There is no durable provider-invocation marker between reservation and external call, and no durable answer-delivery receipt after settlement.

### 4.3 Provider helper `ai_assistant.answer_financial_question`

- Uses `AsyncOpenAI` against configured Yandex or OpenAI-compatible endpoint.
- Provider configuration selects base URL/model/project and API key from environment; Yandex defaults to its configured API base URL and sends `x-data-logging-enabled: false`.
- Client timeout is 20 seconds; `max_retries=0`.
- One `chat.completions.create` call is made with the configured model, temperature 0.2, maximum output 300 tokens and the assembled system/user messages.
- On non-empty answer, reads prompt/completion token usage; if usage is absent or both token counts are zero, uses the reserved maximum estimate, otherwise calculates cost from the local model price table.
- Returns answer (capped to 2,500 chars), token counts and estimated cost; closes the client in `finally`.
- Empty response raises RuntimeError. The caller treats all exceptions uniformly as potentially accepted/billable and retains the reservation. The source does not classify definitive provider rejection separately from timeout/network ambiguity.

**Data-boundary finding:** the consent copy describes anonymized indicators, but the actual provider payload includes exact monetary amounts. This discrepancy was already identified in G178/G179 and remains open; this document does not resolve it.

## 5. Reminder and task writer callsites

### 5.1 Reminder settings

`/reminders` supports:
- enable/disable via `set_reminders(user_id, enabled)`;
- interval via `set_reminder_interval_hours`;
- local daily time via `set_reminder_daily_time`;
- timezone via `set_reminder_timezone`;
- settings read via `get_reminder_settings`.

Turning reminders on and changing schedule require the paid-followup check; turning reminders off remains available after subscription expiry. This handler writes settings directly and is not serialized with a worker delivery by a durable occurrence lease/fence.

### 5.2 Daily user reminder worker

For each loop:
1. Run expired expense-breakdown cleanup.
2. Read due users through `get_due_reminders()` (read-only query of enabled rows whose `next_at` is due).
3. Re-check privacy consent; if absent, disable reminders with `set_reminders(user_id, False)`.
4. Re-check active subscription; if absent, disable reminders.
5. Re-check `is_reminder_due(user_id)`.
6. Call Telegram `bot.send_message`.
7. On success, call `advance_reminder(user_id)` to compute and store the next daily time.
8. On any send/iteration exception in this user loop, log and still call `advance_reminder(user_id)` to avoid a tight retry loop.

### 5.3 Task reminder worker

1. Read due task reminders through `get_due_task_reminders()`, joining task reminders, open action tasks and enabled user reminders.
2. Re-check privacy consent and active subscription; disable reminders if either is absent.
3. Re-check `is_task_reminder_due(user_id, task_id)`.
4. Parse due date and call Telegram `bot.send_message`.
5. On success, call `advance_task_reminder(user_id, task_id)`.
6. If an exception occurs after the send attempt was marked as started, also advance the schedule (24-hour-style configured interval); failures before send attempt remain eligible for next poll.

Both advance functions open their own DB connection and commit independently. The task advance update additionally checks that the task remains open. Neither flow has a durable per-occurrence claim, provider invocation marker, send receipt, fencing token or UNKNOWN state. A crash/timeout around Telegram send can therefore be ambiguous; the schedule update is not atomic with the external send.

### 5.4 Task/product write routes

The reviewed route-to-writer paths include:
- `/done` → `complete_task(user_id, task_id)`.
- `/reschedule` → `reschedule_task(user_id, task_id, days)`.
- `/carry_task` → archived-task carry/plan revision storage APIs.
- `/expenses_done` → `save_expense_breakdown(...)`; `/expenses_delete` → `delete_expense_breakdown(user_id)`; `/expenses_view` reads stored breakdown.
- `/plan`, `/calendar`, `/plan_history`, `/plan_archive`, `/task_history`, `/progress` are read-oriented handlers in this route set.
- `/debt_plan` and `/savings_plan` wizards hold their in-progress inputs in FSM memory; the reviewed completion paths calculate and return results rather than persisting the full wizard draft as a new durable financial profile.

The task/product writer APIs are high-level storage functions with independent transaction ownership; they are not currently composed with a common lifecycle close transaction.

## 6. Work-package and acceptance mapping

| Finding / callsite family | Target work package | Relevant acceptance evidence |
|---|---|---|
| Shared consent/close authorization across revoke, delete, AI and tasks | WP-01, WP-05, WP-06 | G217-T01..T04, T12..T16 |
| AI request reserve, provider marker, settlement and answer delivery | WP-02 | G217-T01..T04, T13, T15 |
| Account-delete Telegram cancellation and payment mutex handoff | WP-03, WP-06 | G217-T05..T08, T15 |
| Reminder occurrence lease, send outcome and revoke/disable race | WP-04 | G217-T09..T11, T15 |
| Task/product writers and diagnostic completion | WP-05 | G217-T12, T15, T16 |
| Concrete adapters and shared transaction boundary | WP-07 | G217-T01..T16, especially PostgreSQL/SQLite parity and two-session proof |

This mapping is a dependency map, not an implementation approval. The candidate global lock order remains unproven.

## 7. Closed gaps and remaining proof obligations

**Closed by this bounded review**
- Router registration map for the two runtime routers.
- Exact account-delete and privacy-revoke storage/provider order.
- AI helper/provider call boundary, timeout/retry settings and uniform exception treatment.
- Reminder settings, due-read, consent/subscription checks, Telegram send and schedule-advance sequence.
- Task/diagnostic route writers and runtime worker concurrency topology.

**Still open**
1. Repository-wide search for all callers, wrappers, decorators, dynamically registered handlers and direct SQL writers outside the six reviewed files.
2. Concrete shared UserAuthorizationFence/TransactionManager and persistent adapters; current runtime still uses legacy high-level storage helpers.
3. Durable ExternalOperation integration for Telegram cancellation/refund and lifecycle-close handoff.
4. AI definitive rejection versus ambiguous provider outcome classification, invocation marker, durable answer-delivery lifecycle and user/global accounting separation.
5. Alignment of AI consent text with exact-value provider payload.
6. Reminder per-occurrence idempotency, Telegram send ambiguity and durable reconciliation.
7. PostgreSQL two-session deadlock/serialization proof, SQLite parity and full runtime acceptance.
8. G34/O-113/legal, retention, provider and owner decisions already tracked in prior packets remain prerequisites where applicable.

## 8. Non-actions and permission boundary

This review changed documentation only. No source code, tests, schema, migrations, database/Neon, provider API, Telegram API, compile, GitHub Actions, production configuration, deployment, merge or PR workflow was changed or executed. No runtime test or live payment/reminder/AI request was performed.

The existing permission boundary remains unchanged: continue documentation/static analysis autonomously; obtain a separate explicit approval for any new source/test/schema/migration/database/provider/Telegram/compile/Actions/production/deployment/merge/PR operation.
