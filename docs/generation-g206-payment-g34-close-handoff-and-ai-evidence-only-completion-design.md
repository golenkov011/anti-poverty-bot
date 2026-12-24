# G206 — Payment–G34 Close Handoff and AI Evidence-Only Completion Design

**Date:** 2026-12-24  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Status:** documentation-only candidate design; no new owner decision or implementation approval requested/used.  
**Owner decisions applied:** O203-01..05 as approved in G204; O203-06 quota semantics remain open.  
**Related:** G148, G150–G152, G170–G175, G192–G205.  

## 1. Why this packet is needed

G205 exposed two integration problems that cannot be solved by adding a generic `lock_user()` call to existing functions:

1. Payment UoW intentionally exposes only Payment + ExternalOperation capabilities and excludes Product/generation locks. G34 account-close must nevertheless stop new user work and coordinate a Telegram auto-renew cancellation operation.
2. A provider call already started before AI revoke/account close may still be billable. Its accounting settlement must be allowed to finish without reopening consent, creating new work, mutating product data or sending a now-unauthorized answer.

This packet proposes narrow cross-context capability boundaries that preserve the approved separation between lifecycle, payment, AI accounting and provider operations.

## 2. Shared user fence is not a generation lock

Treat the O203-01 user authorization fence as a cross-cutting serialization primitive distinct from a Product generation lock.

Proposed properties:
- keyed by `user_id`, with monotonic authorization/fencing version and CAS row version;
- represents authorization/close state only; it is not the G34 deletion ledger and does not contain product data;
- can be acquired by consent, payment, AI, product and reminder transactions as their first user-scoped lock;
- exposes only narrow operations: read current authorization, compare-and-set transition, validate captured version, and authorize an explicitly scoped continuation;
- never exposes a raw DB connection or arbitrary SQL;
- no domain can silently advance the fence version or bypass a newer close/revoke transition.

Do not make `PaymentExternalOperationCapability` acquire a generation lock. Instead, if the final owner/schema design permits, compose a narrow `UserAuthorizationCapability` before the existing payment capability in the transaction adapter. The payment capability itself remains restricted to payment mutex + payment records + ExternalOperation.

Whether the fence lives in a separate table or is embedded in the G34 lifecycle aggregate remains a physical design choice. Either implementation must provide the same first-lock/CAS semantics. This document does not select the schema.

## 3. Payment and G34 close handoff

### 3.1 Required invariant

Once account close wins the user fence, no ordinary checkout, activation, renewal recovery, or new paid entitlement may begin. A Telegram-confirmed payment event must still be durably recorded and must not disappear merely because close has started. It is handled as evidence for review/reconciliation, not silently converted into access.

If payment activation committed before close won, G34 must observe the exact active subscription and perform the approved auto-renew cancellation and any required accounting/reconciliation before cleanup.

### 3.2 Candidate recoverable sequence

Use a recoverable saga rather than holding one database transaction across Telegram:

1. **Close initiation transaction:** acquire user fence first; CAS ACTIVE → CLOSING; persist G34 procedure/step identity and authorization version; commit. No Telegram call.
2. **Payment handoff preparation:** a payment-scoped transaction acquires user fence, then `payment_user_locks`, then exact subscription/payment rows and ExternalOperation. It is allowed to perform only the exact close-authorized cancellation step for the recorded G34 procedure. Ordinary checkout/activation paths reject CLOSING.
3. **Durable provider marker:** claim the exact ExternalOperation and persist RUNNING/invocation-started state; commit.
4. **Telegram call:** call `edit_user_star_subscription()` outside all DB transactions and row locks.
5. **Evidence/finalization transaction:** acquire user fence first, then payment mutex, then exact subscription/chain and ExternalOperation rows. Persist authoritative Telegram result, local auto-renew state and ExternalOperation terminal state. If timeout/ambiguous result, mark UNKNOWN and do not blind retry.
6. **G34 step completion:** record the exact ExternalOperation ID and evidence reference in the lifecycle step; only then allow dependent cleanup steps. If this linking transaction fails after payment finalization, deterministic ExternalOperation identity lets the lifecycle worker discover the existing operation and repair the link idempotently.
7. **Cleanup:** only after G34 deletion-ledger receipt and all required provider/payment steps are resolved.

### 3.3 Crash windows and recovery

| Crash point | Durable state expected | Recovery rule |
|---|---|---|
| Before close initiation commit | No close fence transition | User may retry; no external effect occurred. |
| After CLOSING commit, before payment operation prepare | G34 step pending | Worker resumes and prepares operation using deterministic identity. |
| After operation prepare, before claim | Operation CLAIMED/ready state | Re-read exact operation and continue only if lease and fence are current. |
| After RUNNING marker, before Telegram call | Potential invocation | Treat as potentially started unless durable not-started proof exists; no blind retry. |
| Telegram accepted, process crashed before local finalization | RUNNING/UNKNOWN after lease expiry | Reconcile authoritative Telegram state; do not repeat cancellation/refund blindly. |
| Payment finalization committed, G34 link not committed | ExternalOperation terminal with deterministic identity | G34 worker finds exact operation by identity and links it idempotently. |
| G34 link committed, cleanup not started | Step terminal, ledger/receipt gate pending | Resume cleanup only after all postconditions and deletion receipt checks pass. |

### 3.4 Critical unresolved point

The payment UoW and lifecycle UoW cannot simply be nested. A future adapter must define either:
- a purpose-bound composed UoW that shares one connection and explicitly permits only the user-fence capability plus Payment/ExternalOperation capabilities; or
- a recoverable two-transaction handoff with deterministic operation identity and explicit G34 reconciliation, as outlined above.

The second option is less coupled but requires the G34 worker and idempotent link-repair protocol. No final selection is made here.

## 4. AI evidence-only completion after revoke/close

### 4.1 Distinguish new authorization from already-started accounting

AI revoke or privacy revoke must prevent new work once the fence transition wins. However, if a durable invocation marker committed first, the provider may already have accepted the request and may bill it. Deleting its request/usage evidence would make settlement impossible.

Therefore use two separate capabilities:

- **AI dispatch capability:** requires current ACTIVE fence, privacy consent, AI consent, subscription, plan quota and budget. It can reserve and mark a new request as invocation-started.
- **AI evidence-only completion capability:** may settle/reconcile only an existing request with a durable invocation marker and exact captured authorization version. It cannot reserve a new request, call a provider, modify consent, write product data, change subscription or deliver a user-facing answer.

### 4.2 Candidate state sequence

1. `/ask` acquires user fence and verifies current privacy/AI consent, lifecycle ACTIVE, subscription and limits in the same reservation transaction.
2. It creates a durable AI request tied to `authorization_version` and reserves quota/cost according to the eventual owner-approved quota policy.
3. Before provider I/O, a separate short transaction revalidates the same fence version and persists `invocation_started` plus an exact request lease. If revoke/close already won, do not call provider; release only with durable proof the call never started.
4. Commit, then call provider outside DB locks.
5. Provider response or ambiguous timeout is recorded under the evidence-only capability. Lock order remains request → confirmation (if reconciliation) → usage. Any user-fence validation needed by this capability must happen before these AI rows are locked, never afterward.
6. Answer delivery performs a fresh user-fence and AI-consent check. If consent has been revoked or account close started, suppress delivery while preserving accounting settlement.
7. Reconciliation may only apply trusted evidence or separately approved operator-attested evidence; an admin-entered result is not provider verification.

### 4.3 How to avoid a new deadlock

All AI mutating paths must follow:

`user fence → (period advisory lock only for new reservation) → ai_requests → ai_request_reconciliation_confirmations → ai_usage`.

Important qualifications:
- `begin_ai_request()` currently takes the period advisory lock before usage/request writes. Add user-fence acquisition before that advisory lock; never take the advisory lock after an AI row lock.
- `_finish_ai_request()` currently locks request then usage. Its future fence read/authorization must precede request lock.
- `reconcile_ai_request()` must preserve the G181 order request → confirmation → usage.
- revoke/delete must acquire fence first, then lock affected requests in deterministic order, then confirmations, then usage; it must not start by deleting confirmation rows.
- If multiple requests exist for one user, lock them in stable sorted order (e.g. request_id ascending) before any per-request confirmation/usage work; otherwise different batches could create a new cycle.
- A close transaction must not hold the user fence while waiting on provider network I/O. It may mark close state and record pending steps, then release the DB transaction.

These are design rules, not source implementation. The exact locking strategy for multi-request batches and usage aggregates must be validated against schema constraints and independent PostgreSQL connections before approval.

## 5. Capability matrix

| Capability | Allowed while fence ACTIVE | Allowed after REVOKED/CLOSING | Forbidden always |
|---|---|---|---|
| UserAuthorization | read/CAS/authorize | read/CAS and scoped close transition | arbitrary domain SQL |
| Payment | checkout/activation/recovery/cancellation under policy | only exact G34 close-authorized operation and evidence reconciliation | new entitlement after close wins |
| ExternalOperation | prepare/claim/finalize/reconcile exact effect | finish/reconcile already-authorized exact operation | blind retry of UNKNOWN |
| AI dispatch | reserve + invocation marker | no new dispatch | provider call without marker |
| AI evidence-only | settle exact in-flight request | settle/reconcile only exact pre-authorized request | new reserve/provider call/answer delivery |
| Product | active generation writes | no product writes | recreate data after close |
| Reminder | settings and occurrence authorization | no new send authorization | automatic resend of UNKNOWN |
| G34 lifecycle | ordinary active operations | close steps, ledger, cleanup after receipts | cleanup before required receipt |

## 6. Required proof before implementation

- P206-01: every payment mutation and close path acquires user fence before `payment_user_locks` or payment rows.
- P206-02: no Payment UoW acquires a generation lock; G34 handoff remains recoverable and idempotent.
- P206-03: a delayed paid event after close is durably stored and routed to review without entitlement activation.
- P206-04: payment finalization can be linked to G34 after a crash without duplicate Telegram effect.
- P206-05: AI request reservation and invocation marker are tied to the exact fence version.
- P206-06: revocation before marker prevents provider call; marker before revocation preserves minimum evidence and permits accounting-only completion.
- P206-07: evidence-only completion cannot call provider, create a request, change consent or send an answer.
- P206-08: AI request/confirmation/usage locks follow one stable order including multi-request deletion batches.
- P206-09: no deadlock under mixed independent PostgreSQL connections: AI reserve/finish/reconcile/revoke/delete and payment activation/close/cancel.
- P206-10: SQLite parity, rollback and crash-recovery behavior match the approved state machine.
- P206-11: all Telegram/provider calls occur outside DB transactions.
- P206-12: G34 cleanup cannot proceed while payment or AI ExternalOperation is UNKNOWN/NEEDS_REVIEW where that operation is a required close step.

## 7. Decisions still required

1. Choose one of the two payment/G34 composition options in section 3.4 after the G34 procedure/step model is finalized.
2. Confirm whether evidence-only AI settlement after AI revoke is permitted as an accounting necessity, with answer delivery suppressed. This follows the recommended O203-03 direction but must be reflected in the final data-purpose/retention policy.
3. Define deterministic multi-request lock ordering and batch size after reviewing the actual indexes/FKs and PostgreSQL query plans; no DB inspection was performed.
4. Resolve O203-06 quota semantics before finalizing reservation release, retry and answer-delivery accounting.
5. Close D-01/D-02/D-04/D-05/D-08/D-09/D-10, G34-O1..O5 and O-113 legal/retention decisions before schema or production work.

## 8. Non-actions and conclusion

No source/test/schema/DDL/migration/database/Neon/Telegram/provider API/Actions/compile/production/deploy/merge/PR workflow changes were made. No test or runtime result is claimed.

G206 narrows two high-risk integration boundaries without weakening the approved Payment/ExternalOperation isolation: the user fence is a distinct first-lock capability, and already-started AI work receives a narrowly scoped accounting-only completion path. Both remain design candidates pending the decisions and proof above.