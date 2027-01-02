# G174 — product, AI and reminder generation-close fence static audit

Date: 2026-12-23
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Status: read-only static source audit; documentation only; no implementation authorized.

## 1. Scope and source snapshot

Inspected exact branch files:
- `product_repository.py` — blob SHA `e920f15e05565db017fa421f4a31a6594662b4b2`
- `reminder_repository.py` — blob SHA `f32e4bdf562262ff705390bd94c5e53ce21717ab`
- `commercial.py` — blob SHA `7b5fdc0f84917926f5acb73321ba3a35fba60907`
- `ai_assistant.py` — blob SHA `09dde00bc9ecdabc917d8b17958996670fce72e0`
- `storage.py` — blob SHA `c09a051b452123071991cea517d53b124185d91b`
- G34, G169, G171 and G172 contracts.

This is static code inspection only. No tests, compile, DB, migration, Telegram, GitHub Actions, production, deployment, merge or PR workflow action was performed.

## 2. Executive findings

1. Product repository contracts already model immutable UserDataContext and generation-bound UoWs, but the inspected module is Protocol/DTO only. Current commercial handlers still use legacy user_id-based storage functions in the inspected paths.
2. Reminder repository contracts define durable occurrence identity, lease/fencing, delivery authorization and UNKNOWN outcomes, but the live reminder worker in commercial.py still directly sends Telegram messages and advances schedules without using that contract.
3. The current reminder worker rechecks consent and subscription before sending, which is a useful safeguard, but a send exception is followed by schedule advancement. There is no durable per-occurrence UNKNOWN/reconciliation in the live worker.
4. The /ask AI path checks privacy consent, subscription and AI consent before provider dispatch and conservatively keeps reservation pending on provider/settlement uncertainty. However, after the provider returns and settlement succeeds, it does not recheck generation/consent/revocation immediately before delivering the answer. The current flow has no generation-scoped in-flight delivery fence.
5. The pure repository contracts are not evidence that the production handlers use them. No source migration or runtime verification is established.

## 3. Product data and generation context

### Existing contract strengths

`product_repository.py` defines:
- ProductOwnerKey(user_id, generation_id, generation_no, consent_version);
- ProductUnitOfWork bound to immutable UserDataContext;
- validation requirements that adapters reject non-ACTIVE generations and any mismatch in user/generation/version/consent;
- atomic diagnostic finalization and context-bound plan/expense/reminder-settings repository Protocols.

This is aligned with the direction of G34: product data belongs to one exact generation, not merely a Telegram user ID.

### Implementation gap

The inspected root source inventory contains the Protocols but no concrete ProductRepository/PlanRepository/ExpenseBreakdownRepository/ReminderSettingsRepository adapter. The live commercial.py paths still call user_id-based helpers such as has_privacy_consent, get_user, get_subscription, set_reminders and legacy task/reminder storage functions.

Finding G174-PROD-01 — HIGH:
- The generation-bound Product UoW is a contract, not the current runtime access path.
- Until adapters and callers are migrated, G34's generation close fence cannot reliably serialize all product writes/reads against revoke/delete.
- Do not claim product generation isolation is fully active based only on the Protocol.

## 4. Reminder delivery

### Existing pure contract

`reminder_repository.py` specifies:
- immutable ReminderOccurrence with UserDataContext;
- durable occurrence ID;
- lease ID/owner/expiry/fence;
- short-lived ReminderDeliveryAuthorization;
- mark_delivered, mark_unknown and release_confirmed_unsent;
- gateway send outside the transaction;
- revoke/close must serialize against delivery authorization;
- ambiguous Telegram result becomes UNKNOWN.

These are useful contracts but the module explicitly states it has no DB adapter, scheduler loop, SQL or live delivery behavior.

### Current live worker

`commercial.py::reminder_worker`:
- obtains due reminders by user ID;
- rechecks privacy consent and active subscription immediately before send;
- checks reminder due status;
- calls bot.send_message directly;
- advances the reminder after a successful send;
- on exception, logs and also advances the reminder to avoid tight retry loops.
Task reminders similarly use legacy user_id/task_id reads and direct bot.send_message; the inspected flow does not use ReminderOccurrence, lease, delivery authorization or durable UNKNOWN receipt.

Finding G174-REM-01 — HIGH:
- A timeout/exception may occur after Telegram accepted the message. The current worker advances the schedule on exception without recording whether delivery occurred.
- This avoids a tight retry loop but does not provide authoritative delivery state or operator reconciliation.
- The pure ReminderQueueRepository contract is not wired into the live worker.

Finding G174-REM-02 — HIGH:
- Consent/subscription are rechecked before send, but there is no durable authorization fence serialized with G34 close/revoke. A revoke can race after the check and before/during Telegram send.
- A simple second read narrows but does not eliminate the race; the delivery authorization must be committed against the same generation-close serialization boundary.

Finding G174-REM-03 — MEDIUM:
- Current user/task reminder occurrences are represented through legacy due queries and task IDs, not an immutable generation-scoped occurrence identity in the live path.
- Repeating schedules need stable occurrence IDs and per-occurrence deduplication to prevent duplicate dispatch across worker restart/concurrency.

## 5. AI request and response delivery

### Existing safeguards in /ask

The inspected handler:
1. checks current privacy consent; storage failure fails closed;
2. checks subscription; storage failure fails closed;
3. checks separate AI consent; storage failure fails closed;
4. checks configured global monthly request and budget limits;
5. checks provider configuration;
6. reads current profile and requires completed diagnostic;
7. builds a redacted question and financial summary;
8. reserves quota/cost using begin_ai_request;
9. calls the external provider;
10. on provider exception, keeps the reservation pending for reconciliation;
11. settles usage after provider success;
12. if settlement fails, does not deliver the answer;
13. otherwise sends the answer to the user.

These safeguards reduce cost/accounting errors and avoid delivering an answer when settlement is unresolved.

### Missing close/revoke serialization

The handler checks consent before starting the provider request, but the inspected path does not:
- capture an immutable UserDataContext/generation identity for the request;
- persist a generation close fence or AI operation authorization in the request reservation;
- recheck current consent/generation/entitlement after provider response and immediately before sending the answer;
- atomically authorize delivery against revoke/delete;
- persist a response-delivery UNKNOWN state if Telegram send outcome is ambiguous.

`/ai_revoke` calls revoke_ai_consent and responds; it does not show a durable wait/cancel/reconcile contract for in-flight AI calls.

Finding G174-AI-01 — HIGH:
- If AI consent or privacy consent is revoked while the provider request is in flight, the handler can still proceed to settle and send the returned answer because there is no post-provider delivery authorization check in the inspected path.
- The project policy in D-05/G34 requires that a result not be delivered after revoke/close; current handler does not demonstrate that guarantee.

Finding G174-AI-02 — HIGH:
- A provider timeout is conservatively pending, which is good, but no generation-bound AI request lifecycle coordinator is wired into the handler. There is no evidence here of a single fence covering reserve, provider dispatch, settlement, revoke and response delivery.

Finding G174-AI-03 — MEDIUM:
- Settlement and Telegram answer delivery are separate. If the answer send times out after Telegram accepted it, there is no durable delivery receipt/UNKNOWN reconciliation in this handler. This does not justify repeating the AI provider call; any answer-delivery recovery must be a separate idempotent/deduplicated notification path.

## 6. G34 step and decision dependencies

| Workstream | G34/D dependency | Exact gate |
|---|---|---|
| Product writes/reads | G34-O1/O3, D-03, D-07, O-113 | Capture generation context; enforce close fence; field-level retention |
| Reminder delivery | G34-O1/O3/O4, D-06, D-03, O-113 | Durable occurrence/lease/auth; UNKNOWN; no delivery after close/revoke |
| AI request lifecycle | G34-O1/O3, D-03/D-05, D-02 for integrity keying, O-113 | Generation-scoped reserve/dispatch/settle/revoke fence; provider timeout UNKNOWN |
| AI response delivery | D-05, G34 close/revoke semantics | Re-authorize after provider response and before delivery; no post-revoke result |
| User notifications | G34-O4 | Separate lifecycle notification worker and recovery SLO |

D-03 model C is approved, but its retention, legal basis, evidence policy and implementation remain open. D-05/D-06 remain owner decisions. G34-O1..O5 and O-113 remain pending.

## 7. Required future implementation order

This is a dependency proposal only:
1. Close G34 state/procedure/skip semantics and D-03/O-113 evidence rules.
2. Define shared generation-close authorization/fence API and lock order.
3. Implement concrete generation/product adapters and migrate product callers under exact approval.
4. Implement reminder occurrence persistence, lease/fence, authorization and UNKNOWN reconciliation; then route live worker through the gateway.
5. Implement AI request lifecycle with immutable generation context, durable provider invocation attempt, accounting settlement and post-provider delivery authorization.
6. Implement separate answer/notification delivery receipt/recovery, without repeating provider work.
7. Add failure-injection tests for revoke racing with product write, reminder send and AI response.
8. Only after tests and all gates, request test-account/production permissions separately.

## 8. Explicit non-actions and readiness

No source or test files changed. No schema/migration was created or run. No DB/Neon/Infrlo inspection or mutation occurred. No Telegram API call, compile, GitHub Actions run, deployment, merge or PR workflow change occurred.

Current:
- Product generation contracts: present as Protocols; runtime adapters/caller migration not established.
- Reminder durable queue contract: present as Protocol; live worker still legacy direct send.
- AI reservation/reconciliation safeguards: present in live flow; generation-close and post-provider delivery fence not established.
- G34/O-113/D-05/D-06: open.
- Production/payment readiness: NOT ESTABLISHED.
