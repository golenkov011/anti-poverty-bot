# G203 — Cross-Context Concurrency Remediation Blueprint and Owner Decision Packet

**Date:** 2026-12-24  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Status:** documentation-only design; no source or test authorization requested or used.  
**Source baseline:** G202 source snapshot and its recorded blob SHAs; rechecked current files on this branch before drafting.  
**Related:** G148–G159, G170–G175, G180–G201, G202.  

## 1. Purpose and boundaries

G202 found a potential PostgreSQL lock-order deadlock between AI settlement/reconciliation and privacy revoke/account deletion, plus missing serialization between account deletion and payment mutation, AI consent and dispatch, and reminder delivery and revoke/disable.

This packet converts those findings into a dependency-ordered remediation design. It does not claim that a global lock order is already proven. It deliberately separates:
- a per-user authorization/close fence (the decision to allow or stop new work);
- lifecycle state and deletion-ledger orchestration (G34);
- domain state (AI accounting, payment entitlement, product data, reminders);
- provider-side effects and UNKNOWN/reconciliation (ExternalOperation);
- delivery state for Telegram messages.

Previously approved G148 Option A and O150-01..08 remain in force. This document does not approve any new API, schema, retention period, source edit, test edit, migration, DB operation or production action.

## 2. Recommended target architecture

### 2.1 One authorization linearization point per user

Adopt the G201 conceptual `UserAuthorizationFence` as the serialization point for decisions that can authorize new processing or begin closure. The fence is a technical concurrency primitive, not a substitute for separate privacy consent, AI consent, subscription entitlement or generation lifecycle state.

Candidate state (schema not approved):
- `user_id` primary identity;
- monotonically increasing `authorization_version` / fencing generation;
- `close_state` or lifecycle reference sufficient to reject new work once close begins;
- `row_version` for compare-and-set;
- timestamps only where required by approved audit policy.

Do not store raw financial answers, chat content, Telegram charge IDs, AI prompts or provider payloads in the fence. Do not invent a retention duration. Whether this is a dedicated row or a field on the G34 lifecycle record is an owner/schema decision; the runtime contract must expose one stable lock/CAS point either way.

All operations that authorize new work must read and validate the fence in the same transaction that reserves the work:
- privacy-consent acceptance/revocation;
- AI-consent grant/revocation;
- AI request reservation and the durable pre-provider invocation marker;
- payment checkout/activation/recovery decisions that may create or extend entitlement;
- product writes and reminder delivery authorization;
- account-close initiation and subsequent close steps.

External network calls happen only after the authorization/claim transaction commits. Before sending a provider request, the worker must hold a durable marker/lease tied to the exact fence version. If the result is ambiguous, record UNKNOWN; never assume that timeout means the provider did nothing.

### 2.2 Separate state machines remain separate

| Concern | Owner | Must not be conflated with |
|---|---|---|
| Privacy consent | consent/notice evidence | AI consent or subscription |
| AI consent | AI authorization | privacy notice acceptance alone |
| Authorization/close fence | user-level serialization | consent text or deletion ledger |
| Lifecycle close | G34 procedure, steps, ledger, cleanup | provider-operation status |
| Payment entitlement | payment domain | lifecycle final CLOSED state |
| External provider effect | ExternalOperation | local entitlement or deletion state |
| AI accounting | AI request/usage ledger | answer delivery |
| Reminder delivery | occurrence/lease/receipt | reminder schedule alone |

Privacy revoke must not cancel a subscription. AI-only revoke must not delete unrelated financial profile data. Account deletion follows G34 and its evidence gates. In-flight potentially billable AI/payment operations retain only the minimum evidence legally approved to reconcile them.

## 3. Provisional lock-order proposal

### 3.1 Proposed hierarchy for design review

The recommended starting point is:

1. **User authorization fence** — exact user row, locked/CASed first by any user-scoped operation that can authorize, revoke, close or mutate user-owned state.
2. **Lifecycle generation/close row** — only for lifecycle/product/reminder operations that require an exact generation context; do not acquire this after a payment lock.
3. **Domain serialization resource** — one of: payment user mutex; AI request/usage serialization; product context; reminder occurrence lease. A transaction should acquire only the domains it needs.
4. **Domain records in a documented local order** — payment: intent/subscription/chain/payment rows then ExternalOperation record/aliases/audit as specified by the payment adapter; AI: request → reconciliation confirmation → usage; product: generation-scoped records; reminder: occurrence → receipt/schedule.
5. **Audit/outbox rows** — append/update only after the owning state transition is validated, in the same transaction.

This is a candidate hierarchy, not a proven global invariant. In particular, existing P0 `PaymentExternalOperationCapability` says payment transactions acquire the payment mutex and must not acquire a generation lock. Existing `ExternalOperationUnitOfWork` also describes product and payment locks as independent. Those contracts must be reconciled before an adapter is written. Do not implement the hierarchy by simply adding a fence call to current code.

### 3.2 Required lock-order rules

- No path may acquire the user fence after taking `payment_user_locks`, an AI row lock, a generation lock or a reminder occurrence lease.
- No payment path may acquire a generation lock after `payment_user_locks`.
- No path may acquire the period-wide AI advisory lock after locking an AI request/usage row.
- AI terminal settlement, reconciliation and privacy/account deletion must all use the same AI row order: request → confirmation (when applicable) → usage. Deletion must not begin by locking confirmation or usage before request.
- When a transaction touches multiple domain resources, it must declare its purpose and exact lock set before acquisition. Unrelated AI/product/reminder capabilities must not be exposed in a Payment UoW.
- Do not hold any DB transaction, row lock, advisory lock or user fence while calling Telegram or an AI provider.
- All conditional state transitions must use exact expected state/version/fence and verify affected row counts.
- SQLite must use a documented writer-serialization equivalent (`BEGIN IMMEDIATE` where appropriate); SQLite passing does not prove PostgreSQL lock-order safety.

### 3.3 Advisory-lock treatment

`begin_ai_request()` currently takes a PostgreSQL period-scoped advisory transaction lock before reading/updating `ai_usage` and inserting a new request. Preserve global budget serialization, but make the order explicit: user authorization fence first, then period advisory lock, then usage row, then new request insert. No transaction may take that advisory lock after it has acquired an AI request or usage row. Revalidate that no legacy caller violates this rule before implementation.

## 4. Exact remediation packages

### P0 — AI settlement/revoke/delete deadlock (G202-F01)

**Design recommendation:** route all AI lifecycle mutations through one connection-owning AI transaction service. Under the user fence, lock the exact request rows first, then any corresponding reconciliation confirmation rows, then usage aggregates. Revoke/delete must first close authorization for the user, then resolve in-flight requests under the same row order before deleting user-scoped data.

Important details:
- Do not delete a reserved request that may already have reached the provider. Preserve minimal billing/reconciliation evidence until the provider outcome is resolved or the approved retention policy permits final disposal.
- If the provider call was not started, release the reservation only with durable proof from the pre-invocation marker protocol.
- If the provider call may have started, transition to UNKNOWN/NEEDS_REVIEW and block destructive cleanup of the required evidence.
- AI-only revoke prevents new dispatch but does not erase the accounting evidence of a possibly billable in-flight call.
- Privacy revoke removes user financial/product data according to policy but must retain the minimum in-flight AI evidence required to avoid orphaning a billable request.
- Keep provider I/O outside the transaction; use a separate worker/reconciliation action after commit.

**Do not solve only by reordering the two DELETE statements.** That may remove this specific cycle while leaving the consent race and loss of in-flight billing evidence unresolved.

### P1 — Account close versus payment mutation (G202-F02)

**Design recommendation:** account-close initiation must acquire the user fence before any payment/lifecycle state changes. Payment activation, renewal recovery, cancellation sync and refund orchestration must either observe that fence as active or be treated as an already-started operation that G34 reconciles.

Rules:
- Preserve the exact `payment_user_locks` mutex and canonical ExternalOperation payment identity; do not replace them with a generic user lock without a proven atomic adapter.
- Delayed `successful_payment` events must be durably recorded even if close has started, but must not silently activate entitlement after close wins. They enter a review/reconciliation path governed by explicit payment policy.
- If payment activation linearizes before close, G34 must account for the resulting active entitlement and exact Telegram auto-renew cancellation requirement.
- If close linearizes first, no later payment handler may create or extend access; it must retain the payment evidence for operator reconciliation/refund handling.
- Privacy revoke remains separate and does not cancel subscription.

### P2 — AI consent and provider dispatch (G202-F03)

**Design recommendation:** one atomic authorization/reservation protocol:

1. Lock user fence and verify lifecycle ACTIVE, current privacy consent, current AI consent, active subscription, plan quota and configured budget.
2. Create AI request reservation and persist the authorization version.
3. In a separate short transaction, claim the request and persist a durable `invocation_started` marker with the same authorization version.
4. Immediately before provider I/O, reject stale fence/version or stale lease. No network call while the transaction is open.
5. On provider result, settle exact request and usage under request → confirmation → usage order. If result is ambiguous, persist UNKNOWN and preserve reservation/evidence.
6. Answer delivery is a separate state machine; revoke after provider dispatch may prohibit sending the answer while accounting still settles.

Whether a provider call already authorized before revocation may still be sent is an explicit owner/legal policy decision. The conservative default is: revocation winning before the durable invocation marker prevents the call; marker winning first means potentially billable work is reconciled, but answer delivery is independently checked.

### P3 — Reminder delivery (G202-F04)

**Design recommendation:** implement the existing `ReminderQueueRepository` contract rather than extending the legacy worker's read-check-send-advance sequence.

1. List due occurrence IDs without locking a broad queue.
2. Claim one exact occurrence with lease owner, expiry and incremented fencing version.
3. In a short transaction, authorize delivery against current user fence, lifecycle generation, privacy consent and active subscription; bind authorization to exact occurrence and lease.
4. Commit, then call Telegram outside the transaction.
5. Confirmed send → persist receipt and advance schedule atomically for that lease.
6. Ambiguous timeout/network error → UNKNOWN; do not automatically resend.
7. Confirmed unsent → release only with authoritative evidence and a fresh retry time.
8. Revoke/disable/close winning before delivery authorization prevents the send. If authorization won first, behavior after that point must follow the approved policy and be represented in the audit.

Do not treat `advance_reminder()` after any exception as proof of delivery or proof of non-delivery.

### P4 — Concrete TransactionManager and adapters (G202-F05/F06)

Implement only after the lock hierarchy and purpose matrix are approved.

Required adapter properties:
- exactly one backend connection per UoW;
- explicit `BEGIN`/write serialization, commit once on clean exit, rollback on every exception or incomplete exit, and close in `finally`;
- no nested UoWs and no high-level legacy storage helper that opens/commits another connection;
- typed, purpose-bound capabilities; no raw connection exposed to application services;
- consistent error translation and row-count/CAS handling across SQLite and PostgreSQL;
- schema readiness is read-only and cannot create/alter tables;
- no network I/O in a transaction;
- no implicit schema migration at startup;
- SQLite foreign-key enforcement and transaction mode explicitly set;
- PostgreSQL row/advisory locks follow the approved order;
- observability logs only safe operation IDs/status/reason codes; no secrets, prompts, financial answers or raw provider references.

## 5. Migration and rollout sequence

| Step | Work package | Depends on | Gate |
|---|---|---|---|
| 0 | Owner decisions on lock hierarchy, AI revoke semantics, close/payment precedence, reminder send policy | This packet | Written approval |
| 1 | Update static API/transaction contracts and capability matrix | Step 0 | Contract review |
| 2 | Schema and migration plan for user fence, AI invocation/evidence, reminder occurrence receipts, lifecycle links | Steps 0–1; G34/D-01..D-10/O-113 | Legal + schema approval |
| 3 | Concrete TransactionManager and SQLite/PostgreSQL adapters | Steps 1–2 | Adapter design review |
| 4 | AI path migration and deadlock remediation | Steps 1–3 | Focused source approval |
| 5 | Payment/G34 handoff and delayed payment policy | Steps 1–3; G34 + payment gates | Focused source approval |
| 6 | Product/reminder integration | Steps 1–3 | Focused source approval |
| 7 | Concurrency, failure-injection, rollback, crash-recovery and parity tests | Steps 4–6 | Separate test-authoring and test-run permissions |
| 8 | Readiness evidence and release review | Steps 0–7 | Explicit production approval after gates |

Do not parallelize schema-dependent adapter implementations before the user-fence schema and lock hierarchy are fixed. Independent source inventories and test design can proceed in parallel, but they cannot be represented as runtime proof.

## 6. Owner decisions required before implementation

### O203-01 — Authorization fence placement

**Recommended:** a single per-user fence is the first lock/CAS point for every user-scoped operation that authorizes, revokes, closes or mutates user-owned state. Decide whether it is a separate table or a field on the G34 lifecycle aggregate. Do not approve both alternatives simultaneously.

### O203-02 — Close versus payment event precedence

**Recommended:** first committed fence transition wins. A delayed Telegram payment after close starts is recorded as paid evidence but does not automatically grant entitlement; it enters a durable review/refund path. If payment activation committed before close, close must reconcile the active entitlement and auto-renew state.

### O203-03 — AI revoke after invocation marker

**Recommended:** before marker, revoke prevents provider call and permits reservation release only with durable not-started proof. After marker, treat provider result as potentially billable, retain minimum accounting evidence, and settle/reconcile; independently suppress answer delivery if AI consent is no longer current.

### O203-04 — Reminder send authorization boundary

**Recommended:** delivery authorization under the fence is the linearization point. If revoke/disable/close commits first, do not send. If delivery authorization commits first, one send attempt may proceed; ambiguous outcome becomes UNKNOWN and is not retried automatically.

### O203-05 — Lock hierarchy

**Recommended:** approve the provisional hierarchy in section 3 only as a design direction, conditional on a complete caller/adapter proof. Specifically resolve the conflict between payment UoW's no-generation-lock restriction and G34 close handoff before any implementation.

### O203-06 — AI request quota semantics

Still open from G199: quota currently counts reservations/attempts, not necessarily successfully delivered answers. Choose whether plan quota counts attempted provider calls, billable calls, completed provider responses or delivered answers. This affects refund/retry and outbox design.

## 7. Acceptance gates

- G203-A01: all user-scoped mutating/authorizing paths acquire the user fence first or are explicitly documented as read-only/exempt.
- G203-A02: no stale authorization version can reserve, dispatch, mutate or deliver after a newer revoke/close fence.
- G203-A03: AI finish/reconcile/revoke/delete use one row order and no deadlock under independent PostgreSQL connections.
- G203-A04: in-flight potentially billable AI requests survive revoke/delete as minimum evidence until reconciled.
- G203-A05: AI provider I/O occurs only after durable invocation marker and outside DB transaction.
- G203-A06: payment activation, renewal recovery, cancellation and close have deterministic fence precedence; delayed paid events are never silently lost or granted after close wins.
- G203-A07: canonical ExternalOperation identity/fingerprint/alias/fencing invariants from O150-01..08 remain intact.
- G203-A08: reminder authorization is serialized with revoke/disable/close; ambiguous Telegram outcomes become UNKNOWN.
- G203-A09: all UoWs use one connection; commit/rollback/close semantics are explicit and tested on SQLite and PostgreSQL.
- G203-A10: no nested legacy connection-owning helper is called inside a composed UoW.
- G203-A11: no transaction holds DB locks across Telegram or AI provider I/O.
- G203-A12: PostgreSQL mixed concurrency tests cover AI, payment, close, product and reminder paths.
- G203-A13: SQLite parity tests cover state transitions, rollback, lease expiry and stale fencing.
- G203-A14: schema/readiness gates fail closed; no startup auto-DDL or unapproved data deletion.
- G203-A15: retention, legal notice, processor/region, payment evidence and account-close policy are approved before production.

## 8. Unresolved prerequisites and non-actions

Open prerequisites remain: G34-O1..O5; D-01/D-02/D-04/D-05/D-08/D-09/D-10; O-113-01..10; exact AI payload/consent alignment; provider usage evidence and pricing; AI quota semantics; payment/refund provider evidence; reminder retention and UNKNOWN review policy. D-03 Model C direction, A2, B3, G148 Option A and O150-01..08 remain approved as previously recorded.

No retention periods or legal conclusions are invented. No source/test/schema/migration/database/Neon/Telegram/provider API/Actions/compile/production/deploy/merge/PR workflow changes were made. No test result or runtime readiness is claimed.

**Conclusion:** G203 provides a dependency-ordered design and six owner decisions. The next implementation gate is approval of O203-01..06 and closure of the required G34/legal/schema prerequisites. Until then, continue only static analysis and documentation.