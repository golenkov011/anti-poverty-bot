# G124 — operation-specific authorization matrix

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** DECISION-READY TECHNICAL MATRIX / OWNER GATES OPEN / NO SOURCE CHANGES  
**Основание:** G106, G109–G113, G119–G123; approved D-03 model C and A2/B3.

## 1. Purpose

G124 translates the generic external-operation model into exact preconditions, lock order, external-call boundary, outcome evidence, reconciliation authority and safe user messaging for each operation family.

It deliberately separates:
- PRODUCT operations bound to one immutable UserDataContext;
- PAYMENT operations bound to exact payment/charge/chain identity;
- OPERATIONAL/lifecycle work bound to procedure version and step identity;
- global AI spend accounting from user quota and AI request lifecycle.

This is an implementation-planning matrix, not approval to modify source/schema, contact external services, run tests or deploy.

## 2. Source basis and canonical lock order

Primary architecture source: G106, §5–6, blob SHA `f0e103f7553541b9122a7e38c491659c071b406f`.

Canonical order must remain:

| Operation family | Canonical lock order |
|---|---|
| Product write/finalization | lifecycle → generation → consent → product → receipt/operation evidence |
| Reminder authorization | lifecycle → generation → consent/entitlement → occurrence/lease |
| Reminder finish | exact occurrence/lease/fence only |
| Payment activation/cancellation | payment mutex → exact intent/event/payment/chain/subscription |
| Payment refund finalization | payment mutex → exact refund/payment/chain rows |
| AI reserve | G41/G42 global budget → lifecycle → generation → consent → entitlement/quota → request → external operation → accounting evidence |
| AI settle | G41/G42 global budget → request/operation/accounting |
| AI delivery authorization | lifecycle → generation → consent → entitlement → request/operation |
| Lifecycle close step | lifecycle → generation → exact close operation/step |

Rules:
1. No alternate lock order without a separate deadlock proof and owner review.
2. Never hold a DB transaction or any DB lock across provider/Telegram network I/O, user wait, AI generation or scheduler sleep.
3. Payment mutex is independent; do not acquire a generation lock inside a PAYMENT operation.
4. Every PRODUCT operation validates the exact immutable UserDataContext.
5. The close/revoke path serializes with new PRODUCT authorization under the same lifecycle fence.
6. UNKNOWN never means “safe to retry”; evidence-based reconciliation is required.

## 3. Operation-specific authorization matrix

### OP-124-01 — AI provider request

| Dimension | Contract |
|---|---|
| Domain | PRODUCT |
| Identity | operation_id + user_id + generation_id + AI request ID + fingerprint |
| Required context | immutable UserDataContext; exact general privacy policy version; separate AI consent evidence/version; active paid entitlement |
| Preconditions | exact ACTIVE generation; AI consent active; subscription/plan/quota valid; provider configured; global budget and per-user quota available; redacted/minimized payload prepared |
| Lock order | global AI budget → lifecycle → generation → consent → entitlement/quota → AI request → external operation → accounting evidence |
| Commit before network | reserve per-user quota and global budget; create idempotent request/operation; append audit; issue short-lived provider authorization |
| External call | provider call after UoW exit; no DB transaction held |
| Success evidence | provider request/result reference where available, model ID, token usage, actual or conservative cost; no prompt/answer in generic audit |
| Unknown evidence | timeout/network loss/ambiguous provider response → UNKNOWN; reservation remains held for reconciliation |
| Reconciliation authority | restricted operator process with provider evidence; never infer “not billed” from client timeout |
| Retry | only after verified no-effect outcome and a new lease/fence; otherwise no automatic retry |
| User message | “Запрос не удалось подтвердить. Лимит временно удержан для сверки; не отправляй тот же запрос повторно сейчас.” |
| Critical invariant | no provider call without final authorization for exact generation and AI consent |

### OP-124-02 — AI answer delivery

| Dimension | Contract |
|---|---|
| Domain | PRODUCT |
| Identity | separate delivery operation_id linked to provider operation_id; same user_id/generation_id |
| Required context | same UserDataContext; current general and AI consent; active generation; exact answer-result reference |
| Preconditions | provider operation settled or safely recorded; answer held only in short-lived process memory or approved protected result store; delivery operation idempotency known |
| Lock order | lifecycle → generation → consent → entitlement → request/operation |
| Commit before network | issue a short-lived delivery authorization for this exact generation and operation |
| External call | Telegram send after UoW exit |
| Success evidence | Telegram message_id and delivery timestamp |
| Unknown evidence | timeout after send attempt → delivery UNKNOWN; do not blindly resend |
| Reconciliation authority | Telegram message/history evidence where available; otherwise operator review or terminal unknown per approved policy |
| Retry | only if authoritative evidence proves no message was accepted |
| User message | if authorization denied: do not send the financial answer; if generic status is still allowed, send only a non-sensitive notice |
| Critical invariant | provider success does not imply user-delivery authorization |

### OP-124-03 — ordinary reminder

| Dimension | Contract |
|---|---|
| Domain | PRODUCT |
| Identity | occurrence_id + user_id + generation_id + reminder kind |
| Required context | UserDataContext, current consent, active subscription/entitlement, reminder settings |
| Preconditions | due occurrence exists; exact generation ACTIVE; reminder enabled; subscription active; no revoke/close |
| Lock order | lifecycle → generation → consent/entitlement → occurrence/lease |
| Commit before network | claim occurrence; issue short-lived delivery authorization with lease/fencing version |
| External call | Telegram send after commit |
| Success evidence | Telegram message_id; update next_due_at only for exact occurrence/lease |
| Unknown evidence | send timeout or ambiguous result → UNKNOWN; no automatic resend |
| Reconciliation authority | delivery evidence or restricted operations review |
| Retry | only after confirmed-unsent evidence and safe lease release |
| User message | normal reminder text; no sensitive financial details beyond approved reminder copy |
| Critical invariant | current legacy user_id-only due-list is not sufficient authorization |

### OP-124-04 — task reminder

| Dimension | Contract |
|---|---|
| Domain | PRODUCT |
| Identity | occurrence_id + user_id + generation_id + task_id |
| Required context | UserDataContext, exact task owner, task status/due date, consent, entitlement |
| Preconditions | task belongs to exact generation; task is still open and due; reminder enabled; subscription active |
| Lock order | lifecycle → generation → consent/entitlement → exact occurrence/task lease |
| Commit before network | claim occurrence and issue short-lived delivery authorization for task+generation |
| External call | Telegram send after commit |
| Success evidence | Telegram message_id and exact task reminder advancement |
| Unknown evidence | ambiguous send → UNKNOWN; no automatic duplicate |
| Reconciliation authority | Telegram delivery evidence/operations review |
| Retry | confirmed-unsent only |
| User message | task title and actions only if exact task/generation remains authorized |
| Critical invariant | task_id alone must never authorize disclosure of task content |

### OP-124-05 — product result/plan/diagnostic response

| Dimension | Contract |
|---|---|
| Domain | PRODUCT |
| Identity | operation_id + UserDataContext + response reference |
| Required context | exact generation and purpose-specific consent; active entitlement if response is paid |
| Preconditions | product UoW committed; response references the exact generation result; no close/revoke before authorization |
| Lock order | lifecycle → generation → consent → entitlement → operation/delivery record |
| Commit before network | short-lived delivery authorization |
| External call | Telegram send after transaction exit |
| Success evidence | Telegram message_id/status |
| Unknown evidence | ambiguous send → UNKNOWN; do not repeat sensitive response blindly |
| Reconciliation authority | Telegram evidence or operator review |
| Retry | only if confirmed unsent |
| User message | disclose only data from the authorized generation |
| Critical invariant | never re-resolve “current generation” after producing the response |

### OP-124-06 — Telegram payment event ingestion / successful_payment

| Dimension | Contract |
|---|---|
| Domain | PAYMENT |
| Identity | Telegram update/event identity + exact charge ID + invoice payload + user_id + amount/currency |
| Required context | PaymentContext; no UserDataContext |
| Preconditions | exact expected user, payload, currency and amount; unique event/charge idempotency; valid intent/chain rules |
| Lock order | payment mutex → exact intent/event/payment/chain/subscription |
| Commit before external call | not applicable for an inbound Telegram event; validate and persist event/entitlement atomically |
| External call | no outbound payment call required for event ingestion |
| Success evidence | durable unique payment event and matching payment/entitlement/chain |
| Unknown evidence | malformed/incomplete/conflicting event remains review-needed; do not grant access |
| Reconciliation authority | exact Telegram transaction history + payment event review workflow |
| Retry | duplicate update must be idempotent; no duplicate entitlement |
| User message | confirm only after local payment/entitlement commit |
| Critical invariant | payment event does not itself assign a product generation |

If the verified payment triggers a product plan/task creation, create a separate idempotent PRODUCT operation after the PAYMENT transaction commits. Capture a fresh exact UserDataContext and authorize it independently.

### OP-124-07 — subscription cancellation

| Dimension | Contract |
|---|---|
| Domain | PAYMENT |
| Identity | user_id + exact Telegram charge ID + subscription chain ID/reference hash |
| Required context | PaymentContext; exact current chain and auto-renew state |
| Preconditions | exact chain found and eligible; payment mutex; idempotent cancellation operation; no conflicting pending cancellation |
| Lock order | payment mutex → exact chain/subscription/cancellation confirmation |
| Commit before network | persist claimed operation/confirmation and audit; release transaction |
| External call | Telegram edit_user_star_subscription outside DB transaction |
| Success evidence | authoritative Telegram confirmation for exact charge; then sync local chain/subscription |
| Unknown evidence | timeout/uncertain result → UNKNOWN; preserve pending lock and inspect Telegram before repeat |
| Reconciliation authority | operator checks exact subscription state in Telegram, then exact local reconciliation |
| Retry | no blind repeat; only after evidence shows prior call had no effect |
| User message | distinguish Telegram confirmed / local sync pending / unknown; never claim success before both required states are reconciled |
| Critical invariant | disabling auto-renew does not shorten paid access; other chains remain untouched |

### OP-124-08 — refund

| Dimension | Contract |
|---|---|
| Domain | PAYMENT |
| Identity | user_id + exact Telegram charge ID + paid transaction amount/currency |
| Required context | PaymentContext; exact paid ledger row and linked subscription chain if any |
| Preconditions | exact paid transaction; refund not already final; exact charge/owner/currency/amount match; auto-renew cancellation if exact active linked chain requires it |
| Lock order | payment mutex → exact refund/payment/chain rows |
| Commit before network | persist refund_pending and operation claim; release transaction |
| External call | Telegram refund_star_payment outside DB transaction |
| Success evidence | Telegram refund confirmation or transaction-history evidence; finalize local ledger idempotently |
| Unknown evidence | keep refund_pending/UNKNOWN; query Telegram transaction history before any retry |
| Reconciliation authority | exact Telegram Stars history plus restricted operator review |
| Retry | only after confirmed no refund; Telegram duplicate protection is secondary, not the primary control |
| User message | claim refund only after external and local records are reconciled; notify as a separate delivery operation |
| Critical invariant | refund operation never inherits product generation ID |

### OP-124-09 — deletion ledger / account close

| Dimension | Contract |
|---|---|
| Domain | lifecycle/OPERATIONAL; exact final classification awaits G34 |
| Identity | close_operation_id + user/account subject reference + immutable procedure_version + step_id |
| Required context | approved close reason, exact subject, generation context for each product cleanup step, legal/owner-approved retention register |
| Preconditions | explicit user confirmation where required; close intent persisted; D-03 fence blocks new authorizations; procedure version immutable |
| Lock order | lifecycle → generation → exact close operation/step; payment cancellation is a separate PAYMENT Saga step |
| Commit before network | persist step claim/checkpoint and external ledger operation; release transaction |
| External call | deletion ledger gateway outside DB transaction |
| Success evidence | external receipt/reference hash and verified postconditions |
| Unknown evidence | ledger timeout or unavailable response → UNKNOWN/NEEDS_REVIEW; never report deletion complete |
| Reconciliation authority | restricted operator with external ledger evidence and local postcondition verification |
| Retry | idempotent by operation_id + procedure_version + step_id after evidence-based reconciliation |
| User message | report completed only after verified postconditions; disclose any retained categories according to final approved policy |
| Critical invariant | no invented retention periods; no deletion receipt before verified completion |

G34 lifecycle semantics and legal retention remain pending. The table does not decide which payment or audit records may be retained.

### OP-124-10 — operational notifications

| Dimension | Contract |
|---|---|
| Domain | OPERATIONAL |
| Identity | notification_id + operation_id + notification_kind + recipient reference |
| Required context | procedure/queue owner and recipient authorization |
| Preconditions | event is non-sensitive; recipient is authorized; outbox key is unique |
| Lock order | exact operation/outbox notification row |
| Commit before network | enqueue outbox item in the business transaction |
| External call | notification gateway after commit |
| Success evidence | provider message reference/delivery status |
| Unknown evidence | UNKNOWN; no blind resend |
| Reconciliation authority | outbox/transport evidence |
| Retry | only by approved idempotent notification key |
| User message | never include financial payload or secret operational details |
| Critical invariant | outbox delivery does not change underlying business-operation truth |

## 4. State transition mapping

The generic ExternalOperation model supplies the operation status state machine. Domain-specific records such as AI request, payment refund and reminder occurrence may have their own business states, but they must not contradict the external operation state.

| Business event | External operation transition | Domain record action |
|---|---|---|
| request accepted for processing | none → PREPARED | persist stable business identity |
| worker claims work | PREPARED/RETRYABLE_FAILURE → CLAIMED | lease owner/token/fence |
| call about to start | CLAIMED → RUNNING | authorization must already be committed |
| confirmed external success | RUNNING → SUCCEEDED | persist exact external evidence |
| proven no-effect failure | RUNNING → RETRYABLE_FAILURE | release/retry only under policy |
| ambiguous timeout/crash | RUNNING/expired lease → UNKNOWN | preserve reservations/pending business state |
| evidence conflict/incomplete | UNKNOWN → NEEDS_REVIEW | restricted manual review |
| verified reconciliation | UNKNOWN/NEEDS_REVIEW → SUCCEEDED or RETRYABLE_FAILURE | append evidence reference/audit |
| safe unstarted cancellation | PREPARED/RETRYABLE_FAILURE → CANCELLED | no external call occurred |

Domain-specific rules:
- AI provider operation success and AI answer delivery success are separate operations.
- Reminder occurrence delivered/unknown is separate from task/product completion.
- Payment refund success is separate from user notification delivery.
- Subscription cancellation success is separate from refund success.
- Lifecycle close completion is separate from deletion-ledger submission; all required steps must satisfy G34 postconditions.

## 5. User-visible messaging policy

| Internal state | Permitted wording | Forbidden claim |
|---|---|---|
| PREPARED/CLAIMED/RUNNING | “Операция обрабатывается” only when useful | “Успешно выполнено” |
| SUCCEEDED with required evidence | Confirm exact completed action | Claim unrelated side effects also succeeded |
| RETRYABLE_FAILURE | Explain action was not confirmed and safe retry is available | Hide a possibly completed external effect |
| UNKNOWN | “Результат пока не подтверждён; повторять вслепую не нужно” | “Не выполнено” or “выполнено” without evidence |
| NEEDS_REVIEW | “Нужна дополнительная сверка” | Automated success or failure assertion |
| CANCELLED before start | “Операция отменена до выполнения” | Claim external system reversed a prior action |

For AI specifically, a denied answer delivery does not mean provider cost was not incurred. For payments, Telegram success plus local sync failure must be described as a reconciliation state, not as a fully synchronized success.

## 6. G106 alignment and unresolved questions

G106 is the canonical lock-order source. G123/G124 may clarify operation-specific steps but must not introduce a parallel order.

Before implementation, owner/legal review still must decide:
1. G34 lifecycle procedure/state semantics and operation domain for deletion-ledger steps.
2. D-05/D-02 separation of global AI spend, per-user quota, AI request lifecycle and operator evidence.
3. AI provider selection, pricing, maximum budget and treatment of provider-side data retention.
4. Payment, charge, review and audit retention durations and lawful basis.
5. Whether paid wizard drafts remain ephemeral or receive durable protected storage.
6. Exact authorization record schema and how purpose/policy evidence references are represented.

No retention duration or legal basis is inferred here.

## 7. Implementation order after approvals

1. Close owner decisions and legal inputs that affect the relevant domain.
2. Approve physical schema and SQLite/PostgreSQL parity contracts.
3. Implement repository adapters/UoWs and concrete external-operation coordinator wiring.
4. Implement PRODUCT authorization and D-03 lifecycle fence before enabling any data-bearing external side effect.
5. Implement PAYMENT operation adapter with independent payment mutex and exact charge/chain identity.
6. Wire AI provider operation, settlement and separate response-delivery operation.
7. Wire reminder occurrence/lease/authorization/receipt worker.
8. Wire deletion lifecycle and external ledger only after G34 and retention approvals.
9. Add failure, race, duplicate, UNKNOWN and reconciliation tests.
10. Run tests/Actions only after the existing explicit timing/permission gate is lifted.
11. Keep production blocked until all release gates are independently approved and verified.

## 8. Proposed acceptance tests (not created or run)

- **AUTH-01** each operation type enforces the exact context/domain required by this matrix.
- **AUTH-02** lock acquisition order matches G106 exactly.
- **AUTH-03** no lock/transaction is held during external network I/O.
- **AUTH-04** authorization expires and cannot be reused.
- **AUTH-05** D-03 close/revoke serializes against all PRODUCT authorizations.
- **AUTH-06** PAYMENT operations never receive generation_id or product capabilities.
- **AUTH-07** every ambiguous external result becomes UNKNOWN and is not automatically retried.
- **AUTH-08** every reconciliation transition requires exact operation ID, expected state/fence and verified evidence.
- **AUTH-09** AI provider execution and answer delivery are separate operation identities.
- **AUTH-10** payment refund and refund notification are separate operation identities.
- **AUTH-11** deletion completion is not reported until every required step/postcondition is verified.
- **AUTH-12** user-visible wording matches the authoritative internal operation state.

These are proposed acceptance IDs only. No tests were added or run.

## 9. Open gates

| Gate | State |
|---|---|
| D-03 model C | APPROVED |
| A2/B3 principles | APPROVED within recorded scope |
| G106 canonical lock order | architecture baseline; no alternate order |
| G34 lifecycle semantics | OWNER REVIEW PENDING |
| D-01/D-02/D-05/D-07/D-08 | PENDING as recorded |
| AI provider/budget/retention | OWNER DECISION PENDING |
| Payment/legal retention | LEGAL/OWNER REVIEW PENDING |
| External-operation concrete adapters/schema | NOT IMPLEMENTED/NOT VERIFIED |
| Runtime side-effect wiring | NOT IMPLEMENTED/NOT VERIFIED |
| Source/DDL changes | NOT APPROVED by this document |
| Tests/Actions | not run; existing restrictions remain |
| Production rollout | NOT APPROVED |

## 10. Next documentation-only step

Prepare G125: a dependency-ordered implementation and approval packet that converts G119–G124 findings into a minimal, non-overlapping source/schema work plan. It must identify exact source modules, new adapter modules, migration prerequisites, owner approvals, test gates and a critical path to 2027-01-02 without reducing product scope or bypassing any existing permission boundary.

## 11. Execution record

- G124 derived from the verified G106 canonical lock order and the G123 side-effect state machine.
- Operation-specific preconditions, external call boundaries, evidence, reconciliation authority and user messaging are specified.
- Current live runtime wiring is not represented as complete.
- No database connected; no runtime behavior was exercised.
- No source code, schema, DB, production data, Neon, Infrlo, Telegram API, compile, tests, GitHub Actions, deployment, merge or PR workflow was changed or run.
- Existing explicit approval and timing restrictions remain in force.
