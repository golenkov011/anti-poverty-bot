# G123 — external side-effect authorization and delivery state machine

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** ARCHITECTURE ALIGNMENT / PROPOSED CONTRACT / NO SOURCE CHANGES  
**Основание:** G34, G41–G45, G106, G109–G112, G119–G122; approved D-03 model C and A2/B3.

## 1. Purpose

G123 aligns external side effects with:
- the approved D-03 lifecycle fence for product operations;
- the existing pure ExternalOperation domain model and coordinator Protocol;
- independent payment identity and payment locks;
- reminder delivery authorization;
- AI provider-call and user-response delivery;
- deletion-ledger and operational recovery work.

The key distinction is between **recording an intention**, **authorizing one external call**, **performing the call outside the DB transaction**, and **recording/reconciling its outcome**.

This document is a proposed architecture contract. It does not approve schema, source changes, live provider calls, Telegram API calls, database access or production rollout.

## 2. Source baseline

| File | Blob SHA | Observed role |
|---|---|---|
| external_operation.py | 18ab2b92b7b81efc3832c8810d95fb812cead97a | pure external operation envelope/status/lease state machine |
| external_operation_repository.py | 8d0c1823e2e4a84167b9ea7297d08bc0d3afb3d0 | repository/UoW Protocol, audit and notification contracts |
| external_operation_coordinator.py | 6cfc0eb0027c28ee43996a2698cce61a9c0679f0 | transaction/lock/lease coordinator |
| generation_models.py | d81ae490e2e7f8b9386bd45042cf7b33520f96e4 | immutable UserDataContext and generation states |
| reminder_repository.py | f32e4bdf562262ff705390bd94c5e53ce21717ab | reminder occurrence/lease/delivery authorization Protocol |
| commercial.py | 09f496b1bf98b6ab05451ef1773a2513f8d98253 | live AI, reminder, subscription cancellation and refund handlers |
| ai_assistant.py | 09dde00bc9ecdabc917d8b17958996670fce72e0 | external AI provider adapter |
| bot.py | e1e035661546697cdfb589c70104fbf21d64ebe9 | account deletion and user-facing Telegram handlers |

Re-fetch before any future patch.

## 3. Existing pure external-operation contract

### 3.1 Domains

The pure model defines three non-interchangeable domains:
- PRODUCT: requires user_id and generation_id; operation must be validated against immutable UserDataContext.
- PAYMENT: requires user_id but explicitly forbids product generation_id.
- OPERATIONAL: may be global or user/generation-scoped, but if scoped the two identity fields must be supplied together.

This is the correct separation. Payment identity must not be forced into product generation identity. An external side effect caused by a payment may create a separate PRODUCT operation with its own generation context.

### 3.2 Existing statuses

The pure model defines:
- PREPARED
- CLAIMED
- RUNNING
- SUCCEEDED
- RETRYABLE_FAILURE
- UNKNOWN
- NEEDS_REVIEW
- CANCELLED

Unknown outcomes are not automatically claimable. They can only be reconciled to SUCCEEDED or RETRYABLE_FAILURE after verified external evidence. Expiry of an in-flight lease becomes UNKNOWN; lease expiry is not proof that the external system did nothing.

### 3.3 Repository/UoW expectations

The repository Protocol requires one transaction scope for:
- operation row;
- audit event;
- lease/status CAS;
- notification outbox.

It requires exact expected status, lease token and fencing version; rowcount=1; bounded scans; no network I/O inside the UoW.

The coordinator locks:
- exact product generation for PRODUCT operations;
- independent payment scope for PAYMENT operations;
- explicit operational scope for OPERATIONAL operations.

The coordinator must not perform network I/O. External calls happen only after transaction exit.

### 3.4 Critical implementation status

These are pure models and Protocols. The reviewed runtime paths in main.py, bot.py and commercial.py do not wire the external-operation repository/coordinator to the reminder worker, AI calls, subscription cancellation, refund API or account deletion. No concrete adapter or schema was verified in this source snapshot.

Therefore the existence of these contracts is not evidence that runtime side effects are currently fenced.

## 4. Canonical operation lifecycle

### 4.1 Prepare and claim

1. Build an immutable envelope with UUID operation_id, domain, operation_type, provider, created_at and non-sensitive fingerprint.
2. PRODUCT envelope includes user_id + generation_id and is validated against the exact UserDataContext.
3. PAYMENT envelope includes user_id and exact payment reference hash/charge identity but no generation_id.
4. OPERATIONAL envelope declares global or explicit scoped identity.
5. Persist PREPARED plus creation audit atomically.
6. Claim with expected status and fencing version; persist owner, lease token, expiry and audit atomically.
7. Before external execution, transition CLAIMED -> RUNNING under the same exact lease/fence.

A repeated operation_id with a different fingerprint is a conflict, not a new interpretation of the old operation.

### 4.2 Authorize, execute, finish

Before network I/O:
- PRODUCT: lock exact generation and require ACTIVE; verify the current D-03 authorization and purpose-specific consent; issue a short-lived authorization for the exact operation.
- PAYMENT: lock the independent payment scope; verify exact payment/charge/chain state and operation idempotency. Do not acquire or infer a product generation lock.
- OPERATIONAL: verify procedure version, scope and required owner/ledger conditions.

Then:
1. commit authorization/operation state;
2. exit the DB transaction;
3. perform exactly one external call using the exact envelope;
4. classify the result as confirmed success, confirmed no-effect failure, or ambiguous/unknown;
5. persist the outcome using the same operation ID and exact lease token/fencing version;
6. append audit evidence in the same transaction as the transition.

Do not keep a database transaction open across a provider or Telegram network call.

### 4.3 Result semantics

| External evidence | Result state | Automatic retry |
|---|---|---|
| authoritative success | SUCCEEDED | no |
| authoritative rejection proving no effect, retry policy permits | RETRYABLE_FAILURE | only after a new claim/fence |
| timeout/connection loss where effect may have happened | UNKNOWN | never blindly |
| conflicting/incomplete evidence | NEEDS_REVIEW | no |
| operation not yet started and safe to cancel | CANCELLED | no |

A generic exception is not automatically proof of no effect. Each provider adapter must classify errors based on its documented semantics.

## 5. Lifecycle fence and revoke/close interaction

### 5.1 Product operations

Every PRODUCT operation that reads, changes or discloses generation-owned information must be authorized against the exact UserDataContext and the D-03 shared lifecycle fence.

The close/revoke path and new authorizations serialize on the same generation/lifecycle lock:
- if revoke/close commits first, later authorization must fail;
- if a short-lived authorization commits first, the already-authorized external call may complete;
- after close/revoke commit, no new operation or delivery authorization is issued for that generation.

This preserves the approved D-03 rule: already-authorized in-flight Telegram send may complete; do not claim atomic recall or atomic external delivery.

### 5.2 Payment operations

Payment operations are not generation-scoped. Payment cancellation/refund must be bound to exact user_id, charge ID, invoice/chain identity, currency/amount and verified state.

If a payment operation later creates product access or product records:
- first reconcile/commit the PAYMENT result;
- then create a separate idempotent PRODUCT operation;
- capture and authorize the exact active UserDataContext at that product operation boundary;
- if no active generation is eligible, do not invent one or attach payment data to an arbitrary generation. Record the product follow-up as blocked/review according to approved policy.

### 5.3 Operational/deletion operations

Deletion ledger and lifecycle close operations use OPERATIONAL or the approved G34 lifecycle domain as explicitly decided in the final design. They must have a procedure version, stable operation ID, bounded step checkpoints and auditable recovery.

Do not treat a deletion-ledger write as a PRODUCT operation. Do not put Telegram user IDs, financial answers, chat content, secrets or raw charge IDs in general operation fingerprints/audit metadata. Use approved opaque references/hashes where necessary.

## 6. Side-effect-specific contracts

### 6.1 AI provider request

**Domain:** PRODUCT for the user's financial question and generation-bound financial summary. Global provider spend is a separate accounting owner/ledger; it must not be merged into per-user product entitlement.

**Required flow:**
1. capture UserDataContext;
2. verify active generation, current general privacy authorization, separate AI consent and active paid entitlement;
3. reserve per-user quota and global provider budget with a unique AI request ID and idempotent operation ID;
4. obtain short-lived PRODUCT authorization for the exact provider call;
5. call provider outside transaction with minimized/redacted payload;
6. persist provider outcome and settle actual or conservative reserved cost;
7. if provider outcome is ambiguous, mark UNKNOWN and do not issue a duplicate call automatically;
8. before user delivery, obtain a second PRODUCT authorization for the same generation and current consent state;
9. if delivery authorization is denied, suppress the answer, preserve incurred cost, and record a non-sensitive terminal delivery status.

Provider execution success and user delivery success are different facts and require separate evidence/status fields. A provider answer must not be logged into the generic operation journal.

### 6.2 Reminder and task reminder

**Domain:** PRODUCT.

**Required flow:**
1. create a due occurrence bound to UserDataContext, reminder kind and task ID (if applicable);
2. claim with a durable lease and fencing version;
3. authorize delivery under exact active generation, privacy consent, paid entitlement and current reminder/task state;
4. send Telegram message outside transaction;
5. persist DELIVERED with Telegram message reference and next due time, or UNKNOWN on ambiguous outcome;
6. release/retry only when evidence proves Telegram did not accept the send.

The existing ReminderQueueRepository is a relevant pure contract, but the live reminder_worker still calls legacy user_id-only getters and bot.send_message directly. Runtime wiring is not complete.

### 6.3 User-facing Telegram response after a product operation

**Domain:** PRODUCT when the message contains or reveals generation-owned financial information; otherwise a separately defined OPERATIONAL notification may apply.

A response should carry a reference to the operation that produced it. Immediately before send, check a short-lived delivery authorization bound to the exact generation and operation. Avoid putting full answer text in the operation journal; store only delivery outcome metadata.

A simple non-sensitive generic status message may have a different policy, but that exception must be explicit and must not accidentally include personal financial context.

### 6.4 Subscription cancellation

**Domain:** PAYMENT.

The current code calls Telegram edit_user_star_subscription for exact charge IDs and then synchronizes the local subscription/chain ledger. Some paths retain a pending/confirmation row to block blind retries. This is a useful payment-specific safety pattern, but it is not the generic ExternalOperationCoordinator at runtime.

Target operation:
- exact charge/chain reference hash;
- payment scope lock;
- pre-call verification that the exact chain is eligible;
- durable operation claim;
- Telegram call outside transaction;
- UNKNOWN on ambiguous result;
- reconcile Telegram state before any repeat;
- sync local ledger only after authoritative evidence;
- never shorten already-paid access merely because auto-renew was disabled.

### 6.5 Refund

**Domain:** PAYMENT.

The current refund path uses refund_pending before Telegram API call, checks Telegram transaction history for a previously completed refund, and marks the payment refunded after authoritative evidence. This should remain payment-specific and exact-charge keyed.

Target operation:
- verify exact paid transaction and charge identity;
- stop auto-renew only when the exact linked active subscription requires it;
- persist refund_pending and operation claim;
- call refund API outside transaction;
- if response is uncertain, reconcile against Telegram Stars history;
- never blindly duplicate an uncertain refund call;
- finalize ledger idempotently;
- notify the user as a separate delivery operation after refund truth is settled.

The existing Telegram behavior may provide an additional duplicate-refund safeguard, but it does not replace local idempotency, exact charge checks or reconciliation.

### 6.6 Deletion ledger and account deletion

**Domain:** lifecycle/OPERATIONAL according to G34 final decision; not PAYMENT and not ordinary PRODUCT delivery.

Target flow:
- persist close intent and exact procedure version;
- prevent new generation authorizations under D-03;
- run bounded deletion steps with checkpoints;
- write the approved minimal deletion receipt only after verified postconditions;
- preserve payment ledger rows only as explicitly authorized by final legal/owner retention decisions;
- never interpret an external ledger timeout as proof of deletion success;
- UNKNOWN/NEEDS_REVIEW requires evidence-based reconciliation.

G34 and legal retention decisions remain open; this is not a final deletion implementation spec.

## 7. Operation-to-domain mapping

| Operation | Domain | Required context | Authorization boundary | Outcome evidence |
|---|---|---|---|---|
| AI provider request | PRODUCT | UserDataContext + AI consent version | before provider call | provider request ID/status/usage or UNKNOWN |
| AI answer delivery | PRODUCT | same UserDataContext + operation reference | immediately before Telegram send | Telegram message ID or delivery UNKNOWN/DENIED |
| ordinary reminder | PRODUCT | UserDataContext + reminder occurrence | immediately before send | message receipt or UNKNOWN |
| task reminder | PRODUCT | UserDataContext + task ID + occurrence | immediately before send | message receipt or UNKNOWN |
| plan/diagnostic response with personal data | PRODUCT | UserDataContext + producing operation | before disclosure | Telegram delivery receipt/status |
| subscription cancellation | PAYMENT | PaymentContext + exact charge/chain | before Telegram cancellation API | Telegram confirmed state or UNKNOWN |
| refund | PAYMENT | PaymentContext + exact charge | before refund API | Telegram transaction-history evidence |
| payment event ingestion | PAYMENT | exact update/charge/payload identity | before ledger mutation | unique event/charge reconciliation |
| deletion ledger write | OPERATIONAL/lifecycle | procedure version + close operation ID | according to G34 | external ledger receipt or UNKNOWN |
| generic non-sensitive ops alert | OPERATIONAL | operation ID + recipient authorization | before alert | outbox delivery receipt |

## 8. Required operation envelope additions/clarifications

The existing ExternalOperationEnvelope contains operation_id, domain, operation_type, provider, fingerprint, created_at, optional user_id, generation_id and external_reference_hash.

Before implementation, clarify:
1. consent policy version/purpose evidence reference: must be stored as a minimal non-sensitive reference, not as consent content;
2. authorization ID and expiry: whether represented in the operation row, a separate authorization record, or both;
3. response delivery is a separate side effect and needs its own operation ID linked to the provider operation;
4. payment context must carry exact charge/chain identity through a payment-specific typed object, not raw secrets;
5. deletion operation must include immutable procedure version and step identity;
6. global provider spend ledger identity is separate from PRODUCT generation identity and per-user quota;
7. all fingerprints exclude financial answers, prompts, model output, secrets, Telegram tokens, raw payment IDs and other personal payloads.

No field/schema change is approved by G123.

## 9. Required acceptance tests (not created or run)

### Generic operation lifecycle
- **EXT-01** same operation ID + same fingerprint is idempotent.
- **EXT-02** same operation ID + different fingerprint conflicts.
- **EXT-03** stale lease token or fencing version cannot transition the operation.
- **EXT-04** expired RUNNING lease becomes UNKNOWN, never automatic retry.
- **EXT-05** UNKNOWN cannot be claimed until verified reconciliation.
- **EXT-06** network I/O is never performed inside the operation UoW.
- **EXT-07** audit and status transition commit/rollback atomically.

### D-03 lifecycle fence
- **LIFE-01** close committed before authorization rejects it.
- **LIFE-02** authorization committed before close may complete only that already-authorized side effect.
- **LIFE-03** no new authorization is issued after close/revoke commit.
- **LIFE-04** stale context from generation N cannot authorize generation N+1.
- **LIFE-05** payment scope lock is independent from generation lock.

### AI
- **AI-EXT-01** provider call requires exact generation and AI consent authorization.
- **AI-EXT-02** provider timeout becomes UNKNOWN and is not automatically resent.
- **AI-EXT-03** response delivery has a separate operation ID and fresh authorization.
- **AI-EXT-04** revoke while provider is running prevents answer delivery but preserves incurred cost.
- **AI-EXT-05** global spend and per-user quota cannot be double-counted or conflated.

### Telegram reminders/messages
- **TG-EXT-01** every personal reminder send requires an unexpired authorization for exact occurrence/generation.
- **TG-EXT-02** duplicate worker claims cannot send the same occurrence twice.
- **TG-EXT-03** ambiguous send outcome becomes UNKNOWN.
- **TG-EXT-04** a stale callback/message cannot mutate a closed generation.

### Payments
- **PAY-EXT-01** cancellation is bound to the exact subscription charge/chain.
- **PAY-EXT-02** refund is bound to exact paid charge, amount/currency and owner.
- **PAY-EXT-03** ambiguous cancellation/refund requires Telegram evidence reconciliation.
- **PAY-EXT-04** payment operation envelope has no product generation ID.
- **PAY-EXT-05** any product follow-up after payment is a separate idempotent PRODUCT operation.

### Deletion
- **DEL-EXT-01** close intent prevents new authorizations before data cleanup starts.
- **DEL-EXT-02** deletion step replay is idempotent and procedure-versioned.
- **DEL-EXT-03** receipt is written only after verified postconditions.
- **DEL-EXT-04** unknown external ledger outcome is not reported as deletion success.

These are proposed acceptance IDs only. No tests were added or run.

## 10. Open gates

| Gate | State |
|---|---|
| D-03 model C | APPROVED |
| A2/B3 principles | APPROVED within recorded scope |
| G34 lifecycle procedure/state machine | OWNER REVIEW PENDING |
| D-01/D-02/D-05/D-07/D-08 | PENDING as recorded in decision register |
| Payment retention/legal treatment | PENDING LEGAL/OWNER REVIEW |
| AI provider/budget/consent accounting decisions | PENDING |
| External operation repository concrete adapter/schema | NOT IMPLEMENTED/NOT VERIFIED |
| Reminder repository concrete adapter/runtime wiring | NOT IMPLEMENTED/NOT VERIFIED |
| Source/DDL changes | NOT APPROVED by this document |
| Tests/Actions | not run; existing restrictions remain |
| Production rollout | NOT APPROVED |

## 11. Next documentation-only step

Prepare G124: an operation-specific authorization matrix with exact preconditions, lock order, external call boundary, success/unknown evidence, reconciliation authority and user-visible messaging for AI, reminders, subscription cancellation, refunds and deletion-ledger operations. This will expose any missing decision before implementation is requested.

## 12. Execution record

- Read-only review of the pure external-operation state machine, repository/UoW Protocol, coordinator and live Telegram/AI/reminder call paths completed.
- Confirmed the operation model enforces PRODUCT vs PAYMENT identity separation and UNKNOWN reconciliation semantics.
- Confirmed current live paths do not yet wire the generic coordinator/repository to those external effects.
- No database connected; no runtime behavior was exercised.
- No source code, schema, DB, production data, Neon, Infrlo, Telegram API, compile, tests, GitHub Actions, deployment, merge or PR workflow was changed or run.
- Existing explicit approval and timing restrictions remain in force.
