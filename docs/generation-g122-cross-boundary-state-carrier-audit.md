# G122 — cross-boundary state-carrier audit

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** STATIC SOURCE AUDIT / FINDINGS OPEN / NO SOURCE CHANGES  
**Основание:** G54, G118–G121, D-03 model C, approved A2/B3.

## 1. Purpose

G122 проверяет, как идентичность пользователя, поколения, согласия, подписки и конкретной операции проходит через:
- Telegram FSM и временные wizard-черновики;
- сохранённую диагностику;
- напоминания и фонового worker;
- внешний AI provider request и последующую доставку ответа;
- Telegram callback/message delivery;
- закрытие поколения, отзыв согласия и удаление данных.

Главный вопрос: не теряется ли исходный контекст между шагами, не подменяется ли новым активным состоянием и выполняется ли повторная авторизация прямо перед внешним побочным эффектом.

Проверялись исходники и pure contracts в указанной ветке. Это статический анализ, не runtime-проверка.

## 2. Source snapshot

| Файл | Blob SHA | Назначение |
|---|---|---|
| main.py | 64856fc238d3542f00304d78e63886ea6d90741c | Dispatcher, FSM storage, worker lifecycle |
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 | diagnosis, consent, revoke/delete, FSM handlers |
| commercial.py | 09f496b1bf98b6ab05451ef1773a2513f8d98253 | paid wizards, AI, reminders, payment callbacks |
| ai_assistant.py | 09dde00bc9ecdabc917d8b17958996670fce72e0 | provider boundary and token-cost estimate |
| commercial_storage.py | b0a823cebfc5ed294a3828258175a1f857768c2e | legacy user-keyed reminder and commercial persistence |
| reminder_repository.py | f32e4bdf562262ff705390bd94c5e53ce21717ab | future reminder lease/authorization Protocol |
| generation_models.py | d81ae490e2e7f8b9386bd45042cf7b33520f96e4 | immutable UserDataContext |
| external_operation_coordinator.py | 6cfc0eb0027c28ee43996a2698cce61a9c0679f0 | future external-operation coordination contract |

Re-fetch all sources before any future patch.

## 3. Executive findings

| ID | Severity | Finding | Current state |
|---|---|---|---|
| F-122-01 | HIGH | FSM uses process-local MemoryStorage | paid drafts lost on restart; diagnostic has a separate DB progress copy |
| F-122-02 | CRITICAL | FSM state carries no immutable UserDataContext | user/generation identity is not pinned across a multi-step flow |
| F-122-03 | CRITICAL | legacy reminder worker uses user_id-only due checks and sends directly | no generation-bound delivery authorization |
| F-122-04 | CRITICAL | reminder check/send is a time-of-check/time-of-use window | revoke/close can race after check and before Telegram send |
| F-122-05 | CRITICAL | AI provider call and answer delivery are not fenced by generation lifecycle | consent/entitlement are checked before reservation, not revalidated at final external boundaries |
| F-122-06 | HIGH | AI request lifecycle is keyed by user/request ID, not immutable generation context | cannot prove provider request belongs to a still-active generation |
| F-122-07 | HIGH | post-provider settlement failure suppresses answer but has no generation-bound delivery receipt | accounting is reconciled, but lifecycle provenance is incomplete |
| F-122-08 | HIGH | diagnosis state is split between DB progress and RAM FSM | recovery is possible only through reconstruction and remains user-scoped |
| F-122-09 | MEDIUM | callback and message handlers use Telegram update/message context, not a propagated operation envelope | idempotency and stale callback handling are uneven |
| F-122-10 | HIGH | account deletion/revoke clears current FSM state only in the current update handler | other active external work/other worker process is not fenced by FSM clear |

These findings describe the current branch source, not a claim that a race has occurred in production.

## 4. FSM and wizard state

### 4.1 Storage lifetime

main.py constructs Dispatcher with Dispatcher(storage=MemoryStorage()). The storage is process-local RAM. There is no durable FSM adapter or recovery journal in the startup path.

Implications:
- all paid wizard drafts are lost on process restart;
- diagnostic FSM state is also lost, but its latest answers/step have a separate DB progress record and can be reconstructed when the user starts diagnosis again;
- there is no durable operation ID, generation ID or captured consent version in the FSM storage configuration.

### 4.2 Carried fields

The diagnostic flow stores UserAnswers and last_message_id in FSM data. UserAnswers is keyed to user_id in the legacy model; it does not carry generation_id, generation_no or captured_at.

Paid flows store these values in RAM:
- expenses: expense_items list;
- savings: target_kopecks, current_kopecks, monthly_contribution_kopecks;
- debt: monthly_income_kopecks, essential_expenses_kopecks, other_fixed_expenses_kopecks, debts list, strategy.

These drafts are intentionally not persisted, as the user-facing copy says. However, the FSM payload also does not bind the data to a captured immutable UserDataContext or operation fingerprint. Each step rechecks current user-level privacy consent and paid entitlement, but it does not prove that the current generation is the same one under which the wizard began.

### 4.3 State clearing

/start, /cancel, /revoke_privacy and /delete_me clear the current user's FSM state in their handler. This clears the current FSM context, not a cross-process generation fence, not already-running provider calls, and not a reminder worker already processing a due item.

The serialized update handling in main.py reduces concurrent handler overlap within this one polling process, but it does not serialize the independent reminder worker against revoke/delete, nor does it provide a distributed lock across multiple process instances.

### 4.4 Required target

At the start of every data-bearing wizard:
1. capture one immutable UserDataContext and a stable operation ID;
2. capture the exact wizard schema/version and consent purpose/version;
3. carry the same context through every step and completion;
4. reject if the generation is no longer active or the context has changed;
5. do not silently re-resolve a new generation midway through the wizard;
6. for ephemeral drafts, either explicitly accept restart loss with a clear resume/restart UX or add an approved encrypted/durable draft store with retention controls. This is an owner/product decision; G122 does not choose persistence.

## 5. Diagnostic progress carrier

The diagnostic flow stores answers and next_step in the legacy diagnostic_progress table before advancing RAM state. On /start it reconstructs UserAnswers from the DB and repopulates FSM state.

This provides a useful recovery mechanism, but:
- persistence remains user_id-keyed;
- the in-memory UserAnswers object contains no immutable generation identity;
- the consent check is a user-level boolean;
- finalization does not carry an immutable generation context from first answer through the final snapshot/plan write.

Required target: capture UserDataContext when starting the diagnostic; persist its generation_id and operation identity with progress; validate exact context on every answer and at finalization; close progress atomically with the generation-scoped Product UoW.

## 6. Reminder worker and delivery boundary

### 6.1 Current path

commercial.py reminder_worker:
1. obtains due user reminders and task reminders from legacy commercial_storage;
2. checks has_privacy_consent(user_id);
3. checks get_subscription(user_id);
4. checks is_reminder_due(user_id) or is_task_reminder_due(user_id, task_id);
5. calls bot.send_message(user_id, ...);
6. advances the reminder schedule.

The checks are valuable fail-closed guards, but the worker carries only user_id/task_id and reminder fields. It does not carry UserDataContext, generation_id, generation_no, ConsentEvidenceContext, lease ID or operation fence version.

### 6.2 TOCTOU gap

There is a gap between the last consent/subscription/due check and bot.send_message. A revoke, account close, subscription expiry or task change can occur after the check but before Telegram accepts the send.

The current worker is a separate asyncio task. The polling dispatcher serializes Telegram update handlers, but does not serialize them against the reminder worker. If deployment ever runs more than one process, the current user_id-only design also lacks a distributed claim/lease fence.

### 6.3 Error handling nuance

For ordinary reminders, the current exception handler advances the schedule after any exception in the delivery block, including errors that may occur before Telegram send. This avoids tight retries but can skip a reminder after a transient storage/eligibility failure.

For task reminders, the code tracks delivery_attempted and advances only after a Telegram send attempt. This is safer for pre-send failures, but an ambiguous Telegram timeout still advances the schedule without a durable UNKNOWN receipt. It avoids immediate duplicate sends but loses explicit reconciliation evidence.

### 6.4 Future Protocol exists but is not wired

reminder_repository.py defines:
- ReminderOccurrence with immutable UserDataContext;
- ReminderLease with lease owner and fence version;
- ReminderDeliveryAuthorization bound to context and lease;
- mark_delivered, mark_unknown and release_confirmed_unsent;
- ReminderDeliveryGateway.

This is a pure Protocol only. The reviewed main.py/commercial.py path still uses legacy get_due_reminders/get_due_task_reminders and direct bot.send_message. No concrete adapter, lease, authorization, delivery receipt or UNKNOWN reconciliation path is wired into the runtime.

### 6.5 Required target sequence

1. list due occurrences with immutable UserDataContext;
2. claim occurrence with durable lease and fencing version;
3. in one authorization transaction, verify exact active generation, consent purpose/version, paid entitlement and current reminder state;
4. issue short-lived delivery authorization bound to occurrence + lease + generation;
5. exit DB transaction;
6. send Telegram message immediately using the exact authorized context;
7. persist authoritative delivered receipt, or UNKNOWN if Telegram outcome is ambiguous;
8. never automatically resend UNKNOWN without reconciliation;
9. close/revoke must serialize against authorization issuance, consistent with approved D-03 model C.

The existing contract correctly states that a send already authorized before revoke may still complete. Do not promise atomic recall of a Telegram message.

## 7. AI request and response boundary

### 7.1 Current sequence

ask_ai currently:
1. checks general privacy consent by user_id;
2. checks subscription by user_id;
3. checks separate AI consent by user_id;
4. checks global monthly limits, provider configuration and plan quota;
5. loads current user profile using get_user(user_id);
6. builds a financial summary;
7. creates an AI request reservation with begin_ai_request(user_id, limit, reserve, period);
8. calls answer_financial_question(question, summary);
9. settles request by request_id;
10. sends the answer with message.answer(answer).

The provider adapter sends the redacted question and financial summary to the configured external provider. The provider call is outside the database transaction, as it should be for external I/O.

### 7.2 Missing generation and final authorization

The current flow does not capture UserDataContext before building the summary. get_user, has_privacy_consent, has_ai_consent, get_subscription and begin_ai_request all operate through user/request identifiers rather than one immutable generation context.

There is no final D-03 authorization immediately before the provider call, and no new authorization check immediately before delivering the answer to Telegram. If the user revokes consent or the generation closes while the provider request is in flight, the handler can continue to settlement and then attempt message.answer(answer).

The code comment says provider timeout may mean the provider accepted a billable request; keeping the reservation pending is prudent. However, the pending AI request has no generation-scoped operation authorization or explicit response-delivery status in the current call path.

### 7.3 Required target sequence

1. capture immutable UserDataContext and AI consent evidence version;
2. verify active paid entitlement and AI-specific consent;
3. create idempotent AI operation and reserve per-user quota/global spend separately;
4. obtain short-lived provider-call authorization under D-03 lifecycle fence;
5. call provider outside transaction;
6. settle exact request and global spend; preserve UNKNOWN when provider outcome is ambiguous;
7. before sending answer, obtain a second short-lived response-delivery authorization for the same generation and consent state;
8. if generation is closed/revoked, suppress delivery and record a safe terminal state without exposing the answer;
9. do not release an already incurred provider cost merely because user delivery was denied.

The provider adapter should receive only the minimized/redacted payload. Do not put prompts, answers or financial content into operation fingerprints or general operational logs.

## 8. Telegram callbacks and payment events

Telegram update handlers are the current entry points. Payment successful_payment uses the exact Telegram charge and invoice fields to update payment/subscription state. Payment identity remains separate from product generation identity.

If successful_payment creates product tasks/plan data, that is a distinct product-side operation. It must capture/validate UserDataContext independently and use its own idempotency key. A payment event is not itself a generation authorization.

Callbacks and ordinary messages currently do not share one universal operation envelope carrying:
- update_id/message_id/callback_query_id;
- user_id and immutable generation identity where applicable;
- operation ID/fingerprint;
- consent/entitlement snapshot;
- procedure version;
- idempotency and retry classification.

G54's 140 direct call rows do not fully inventory all Telegram delivery/callback state. A separate Telegram update and callback replay inventory remains necessary.

## 9. Cross-boundary race and failure matrix

| Scenario | Current protection | Remaining gap | Target invariant |
|---|---|---|---|
| process restart during paid wizard | draft intentionally held only in RAM | draft lost, no recovery record | clear restart UX or approved durable draft |
| process restart during diagnosis | DB progress can reconstruct answers | user-scoped, no generation pin | restore exact generation context |
| revoke during expense/debt/savings wizard | consent checked at each next step | no captured generation; current FSM clear only | exact context and active-generation check |
| revoke after AI reservation, before provider call | initial consent check and reserve | no final provider authorization | lifecycle fence before provider call |
| revoke while AI provider is running | request reserve retained | no response-delivery fence | suppress response if authorization denied |
| revoke between reminder check and send | check immediately before send | TOCTOU race remains | atomic short-lived authorization |
| duplicate reminder workers | single process intended | no durable lease in runtime path | claim + fencing token |
| Telegram send timeout | task reminder advances after attempt | ambiguous result lacks UNKNOWN receipt | durable UNKNOWN, no blind resend |
| ordinary reminder DB exception | catch-and-advance | may skip notification on pre-send failure | distinguish confirmed-unsent vs unknown |
| account deletion during external operation | current handler clears its FSM | other in-flight side effects not fenced | G34 lifecycle coordinator + operation leases |
| successful payment followed by product creation | exact payment verification | product context not captured by payment identity | separate idempotent generation-scoped product operation |

## 10. Required implementation backlog (not authorized by this audit)

| ID | Change | Dependencies / approval |
|---|---|---|
| CARRIER-01 | add operation envelope carrying UserDataContext, operation ID and policy versions | G34 and source approval |
| CARRIER-02 | decide whether paid wizard drafts remain ephemeral or become durable | product/owner + legal retention decision |
| CARRIER-03 | persist diagnostic progress with exact generation ID and operation identity | D-07/D-08 + schema approval |
| CARRIER-04 | wire ReminderQueueRepository and delivery gateway adapters | G34, D-03, schema/source approval |
| CARRIER-05 | add reminder lease, authorization, delivered/unknown receipts | G34 and tests approval |
| CARRIER-06 | add AI provider-call and response-delivery authorization | D-03, D-05/D-02, AI budget/consent policy |
| CARRIER-07 | distinguish AI provider outcome UNKNOWN from response-delivery DENIED | AI lifecycle decisions and implementation approval |
| CARRIER-08 | add Telegram update/callback idempotency and replay envelope | source review and acceptance tests |
| CARRIER-09 | add process-restart recovery contract for all multi-step flows | product/owner decision |
| CARRIER-10 | add distributed worker ownership/lease if multi-instance deployment is supported | deployment topology decision |

## 11. Proposed acceptance tests (not created or run)

- **FSM-01** paid wizard process restart produces the documented restart behavior and never silently reuses partial stale input.
- **FSM-02** every wizard step retains the same immutable generation context.
- **FSM-03** generation close/revoke rejects the next data-bearing wizard step.
- **DIAG-01** diagnostic progress restores only into its exact generation.
- **DIAG-02** stale progress from a prior generation cannot be finalized in a new generation.
- **REM-01** reminder cannot be claimed twice while a valid lease exists.
- **REM-02** revoke and delivery authorization serialize under the same lifecycle fence.
- **REM-03** no Telegram send occurs without an unexpired authorization for the exact generation and lease.
- **REM-04** ambiguous Telegram result becomes UNKNOWN and is not automatically resent.
- **REM-05** confirmed-unsent errors may be retried only after the lease is safely released.
- **REM-06** pre-send database errors do not advance ordinary reminder schedules.
- **AI-01** provider call requires exact generation and AI-consent authorization.
- **AI-02** revoke after reservation but before provider authorization prevents the provider call.
- **AI-03** revoke while provider is running prevents answer delivery but retains incurred cost.
- **AI-04** answer delivery requires a fresh authorization for the same generation.
- **AI-05** provider timeout retains UNKNOWN/reconciliation state without duplicate request.
- **AI-06** settlement retry is idempotent and cannot double-charge quota or global spend.
- **TG-01** replayed Telegram update/callback cannot repeat a product/payment side effect.
- **TG-02** payment event identity remains separate from product generation identity.
- **OPS-01** generation close invalidates all not-yet-authorized side effects for that generation.

These are proposed acceptance IDs only. No tests were added or run.

## 12. Open gates

| Gate | State |
|---|---|
| A2/B3 principles | APPROVED within recorded scope |
| D-03 model C | APPROVED |
| G34 lifecycle state machine | OWNER REVIEW PENDING |
| D-07/D-08 generation ownership | PENDING |
| D-05/D-02 AI mixed ownership split | PENDING |
| AI budget/provider decision | OWNER DECISION PENDING |
| paid wizard persistence policy | OWNER/PRODUCT DECISION PENDING |
| source/DDL implementation for these findings | NOT APPROVED |
| runtime tests / GitHub Actions | not run; existing restrictions remain |
| production migration/deployment | NOT APPROVED |

## 13. Next documentation-only step

Prepare G123: a precise external-side-effect authorization and delivery state machine, aligning AI provider calls, Telegram message sends, reminder delivery, payment API calls and deletion-ledger operations with the approved D-03 lifecycle fence and the existing external-operation journal contracts. Keep payment authorization separate from product-generation authorization and identify which operations need their own context type.

## 14. Execution record

- Read-only inspection of exact source snapshots listed in §2 completed.
- Confirmed MemoryStorage startup, paid wizard FSM payloads, diagnostic DB/RAM split, legacy reminder worker and AI provider call sequence.
- Compared runtime paths with pure ReminderQueueRepository and UserDataContext contracts; these contracts are not wired into the reviewed runtime.
- No database connected; no runtime behavior was exercised.
- No source code, schema, DB, production data, Neon, Infrlo, Telegram API, compile, tests, GitHub Actions, deployment, merge or PR workflow was changed or run.
- Existing explicit approval and timing restrictions remain in force.
