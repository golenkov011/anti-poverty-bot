# G14 — external side-effect and event-boundary audit

Дата: 23.12.2026  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`

## 1. Scope

Проверены актуальные исходники `commercial.py`, `bot.py`, `ai_assistant.py`, `main.py` и сопоставлены с G12/G13. Machine-readable reviewed inventory: `docs/generation-external-side-effect-manifest.json`.

В manifest — 16 high-risk external side-effect/event boundaries:
- Telegram Stars invoice-link creation, pre-checkout decision and payment history reads;
- exact-charge subscription cancellation (3 callsites) and account deletion cancellation;
- exact-charge Stars refund and refund notification;
- daily/task reminder sends;
- AI provider request at handler and adapter boundaries;
- incoming successful-payment and subscription-state events.

Это не полный список каждого `message.answer`/callback response. Такие ответы — отдельная Telegram delivery boundary; data-bearing responses также должны проходить generation fence до отправки. Manifest сознательно фиксирует high-risk API calls and event boundaries, а не все технические сообщения бота.

## 2. External operation inventory

| Operation | Source/caller | Stable identity | Domain |
|---|---|---|---|
| Invoice link | `commercial.py:_buy` | payment intent payload, user, plan, amount | PAYMENT |
| Pre-checkout decision | `validate_pre_checkout` | Telegram query ID + exact intent | PAYMENT |
| Stars history lookup | invoice scan/reconciliation helpers | transaction/charge ID | PAYMENT, read-only |
| Cancel recurring chain | `admin_confirm_chain_cancellation` | original charge ID + user + confirmation claim | PAYMENT |
| User cancellation | `cancel_subscription` | exact subscription charge ID | PAYMENT |
| Cancellation before refund | `admin_refund` | exact subscription charge ID | PAYMENT |
| Refund | `admin_refund` | exact charge ID + refund_pending | PAYMENT |
| Refund notification | `admin_refund` | refund operation + notification intent | PAYMENT delivery |
| Delete-account cancellation | `bot.py:confirm_delete_me` | exact charge ID + deletion operation | PAYMENT |
| Daily reminder | `reminder_worker` | generation + reminder + send operation | PRODUCT |
| Task reminder | `reminder_worker` | generation + task + reminder + send operation | PRODUCT |
| AI request | `commercial.py:ask_ai` | generation + AI request ID + input fingerprint | PRODUCT/OPERATIONAL |
| LLM HTTP | `ai_assistant.py:answer_financial_question` | AI request ID must propagate; currently absent in adapter args | OPERATIONAL |
| Successful payment event | `successful_payment` | Telegram charge ID + payload | PAYMENT inbound |
| Subscription update | `subscription_updated` | user + original charge ID + event state | PAYMENT inbound |

## 3. Critical findings

### 3.1. AI provider request ID is not propagated to the adapter

`ask_ai` reserves a durable request with `begin_ai_request` and stores `request_id`, then calls `answer_financial_question(safe_question, summary)` without passing that ID. `ai_assistant.py` creates an OpenAI-compatible client and performs `client.chat.completions.create` with no provider idempotency key. A timeout is conservatively left pending, which avoids releasing reserved budget, but there is no provider-side deduplication/correlation key in the current adapter call. G15 must add a typed immutable AI request envelope and keep cost settlement separate from product generation cleanup. Provider billing may already have occurred after a timeout.

### 3.2. Reminder sends have no durable send operation envelope

`get_due_reminders` and `get_due_task_reminders` return user-oriented due records; current worker rechecks consent, subscription and due state, then sends Telegram messages. There is still a race between the final check and HTTP send. The daily/task queue must carry exact generation and durable operation ID; send claim and close must serialize under the per-user lifecycle mutex. Telegram HTTP stays outside DB transactions. Post-send result must be recorded as sent/failed/unknown; unknown must be reconciled, not treated as definitely sent or retried immediately.

### 3.3. Telegram message delivery is a side effect too

Sensitive outputs are sent through `message.answer` and helper `_answer_telegram_blocks`: diagnostic result/history, plan/calendar/progress, expense/debt/savings calculations and AI answer. A generation may close after data read but before response delivery. The response envelope must retain captured generation and pass a delivery fence immediately before Telegram send. Do not rely only on current consent check at handler entry.

### 3.4. Payments remain a separate bounded context

Exact charge ID, payment intent, durable payment inbox, refund_pending and existing payment locks remain authoritative for payment lifecycle. Do not cascade-delete payment history or entitlement records as PRODUCT data. Cross-domain ordering is required:
- account deletion must first resolve external recurring cancellation and exact local sync;
- generation close must not hold generation lock during Telegram API;
- payment activation/cancellation during close must follow an explicit owner-approved handoff policy;
- payment notifications use their own outbox and must not alter payment result.

### 3.5. Incoming events are not outbound effects

`successful_payment` and `BotSubscriptionUpdated` are inbound authoritative events. They must be durably recorded and deduplicated by exact Telegram identity before state transitions. A failed renewal event is not proof that future auto-renew has been disabled. A successful payment event must not be replayed into a second entitlement.

## 4. Required side-effect protocol

Every high-risk operation must use a durable operation envelope with:
- operation_id (stable, unique per logical action);
- domain and operation type;
- user_id and exact generation_id when PRODUCT data is involved;
- external provider and external correlation identity (charge ID, query ID, request ID);
- immutable input fingerprint (no secrets or raw sensitive content in logs);
- state: prepared, claimed, running, succeeded, retryable_failure, unknown, needs_review;
- lease token/fencing version;
- attempt metadata and bounded retry policy;
- separate business completion and notification delivery state.

Protocol:
1. Capture immutable scenario context once.
2. Persist operation intent and claim under correct domain lock.
3. Check exact generation/consent immediately before external call if PRODUCT data is involved.
4. Commit/close DB transaction before network call.
5. Call provider/Telegram with stable external identity where supported.
6. Persist confirmed result under exact operation lease and fence.
7. If response is uncertain, mark unknown and reconcile against provider history; never blind retry a non-idempotent effect.
8. Before delivering any user-specific result, recheck exact generation fence.
9. Send notifications from a separate outbox; notification failure cannot roll back the business operation.

For payments, payment lock/charge identity is primary; generation close handoff is an explicit cross-domain policy. Do not acquire locks in reverse order or hold DB locks over HTTP.

## 5. Safe implementation order

1. Add immutable typed operation envelope and pure transition rules for external operation lifecycle.
2. Add AI request envelope propagation through handler → adapter; do not add provider idempotency unless provider documents/supports it.
3. Add reminder send intent/claim/result contract with generation-bound queue envelope.
4. Add Telegram response-delivery fence for sensitive report/plan/AI outputs.
5. Preserve payment bounded context and add explicit cross-domain close/payment arbitration contract.
6. Only after owner decisions and approved DB schema: implement durable journal/outbox adapters, worker recovery and reconciliation.
7. Add failure-injection tests for timeout-before/after-provider-acceptance, close racing with claim/send, successful external action plus failed local commit, and notification failure after business success.

## 6. Evidence and limits

Source blobs:
- `commercial.py`: `09f496b1bf98b6ab05451ef1773a2513f8d98253`
- `bot.py`: `e1e035661546697cdfb589c70104fbf21d64ebe9`
- `ai_assistant.py`: `09dde00bc9ecdabc917d8b17958996670fce72e0`
- `main.py`: `64856fc238d3542f00304d78e63886ea6d90741c`

Static review only. No imports/execution, provider/Telegram API, tests, Actions, DB, DDL, migration, production or deployment were run. This inventory does not prove generation isolation or payment readiness.
