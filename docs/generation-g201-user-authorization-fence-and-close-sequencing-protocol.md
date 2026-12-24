# G201 — User Authorization Fence, In-Flight AI Evidence and Close Sequencing Protocol

**Date:** 2026-12-24  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Status:** architecture-only protocol refinement; documentation change only; owner decisions and separate implementation approval required.  
**Inputs:** G148–G150, G170, G173, G183–G194, G199, G200.  
**Purpose:** convert the G194/G200 findings into a precise, decision-neutral sequence and transaction-boundary contract without selecting unresolved legal, retention, quota or lifecycle policy.

## 1. Executive decision

Use one logical per-user authorization fence to serialize consent changes, AI reservation/dispatch authorization and lifecycle close initiation. Keep the consent, AI accounting, ExternalOperation and G34 lifecycle state machines separate. The fence is a shared serialization boundary, not a new business ledger and not permission to retain all user data.

The critical rule is:

> A revoke or close may prevent future processing immediately, but it must not erase the minimum evidence required to determine whether an already-authorized external call incurred cost.

An AI request that has crossed its durable invocation marker is treated as potentially billable until trusted evidence establishes its outcome. An unstarted reservation can be cancelled only when the system has durable proof that provider invocation did not begin. UNKNOWN is never equivalent to not-started.

## 2. State dimensions — do not collapse into one status

The implementation must keep these dimensions independently representable:

| Dimension | Owner | Illustrative values | Meaning |
|---|---|---|---|
| Account lifecycle | G34 | ACTIVE, CLOSING, NEEDS_REVIEW, COMPLETED | Whether user-scoped work may be authorized and whether cleanup may progress |
| Privacy consent | Consent authority | CURRENT, REVOKED | Whether privacy-consent-dependent processing is authorized |
| AI consent | Consent authority | CURRENT, REVOKED | Whether AI processing is authorized |
| AI provider operation | AI accounting / provider-operation authority | RESERVED, INVOCATION_STARTED, SUCCEEDED, FAILED_CONFIRMED, UNKNOWN, NEEDS_REVIEW | Whether a provider effect may have occurred and what evidence exists |
| AI accounting | AI accounting authority | RESERVED, SETTLED, RELEASED, REVIEW_REQUIRED | How quota and cost are accounted for; exact quota policy remains open |
| Answer delivery | Delivery authority | NOT_CREATED, PENDING, DELIVERED, FAILED_CONFIRMED, UNKNOWN, SUPPRESSED | Whether a generated answer was sent; must not trigger another provider call |
| External payment operation | ExternalOperation | Existing approved contract states | Telegram payment-side effects such as auto-renew cancellation/refund |

These are conceptual state dimensions, not approved enum names or schema. Do not overload `ai_requests.status` with delivery state or lifecycle close state.

## 3. Shared fence contract

### 3.1 Required logical record

A durable per-user fence must support:
- stable account/user subject key;
- monotonic authorization generation or equivalent non-reusable CAS version;
- current privacy-consent generation/version and notice hash reference;
- current AI-consent generation/version;
- lifecycle close/revoke state sufficient to reject new work;
- row version/fencing token for stale-worker rejection.

Exact storage, key custody, evidence retention and schema remain subject to D-01..D-10, G34 and O-113 decisions. The fence must work across processes in PostgreSQL and provide equivalent serialization in SQLite. An in-process lock or handler preflight read is not sufficient.

### 3.2 Operations that must serialize

All of the following must acquire the same logical user fence in their durable transaction:
- privacy notice challenge consumption and privacy-consent acceptance;
- AI-consent acceptance;
- AI-only revoke;
- full privacy revoke;
- AI reservation/authorization;
- AI provider invocation marker;
- account-delete close initiation;
- authorization of any other new consent-dependent user-scoped processing.

Preflight reads may improve UX but cannot authorize a provider call. Each state-changing transaction must use conditional updates/CAS and verify exact rowcounts.

### 3.3 Linearization rules

1. If a revoke commits before reservation, no new AI reservation is created.
2. If reservation commits but the invocation marker has not, a revoke/close that wins the fence prevents provider invocation. The reservation may be released only after a durable not-started proof.
3. If the invocation marker commits first, the request is potentially in flight. A later revoke blocks new dispatches but preserves minimal cost/reconciliation evidence until outcome is resolved under the approved policy.
4. If full privacy revoke commits before AI-consent acceptance, AI consent cannot be recreated from a stale preflight result.
5. If account close commits first, no new user-scoped processing can be authorized against that closing account.
6. A stale worker with an old authorization generation cannot dispatch, deliver or overwrite a newer state.

## 4. AI request sequence and atomicity boundaries

### A — Reserve and authorize

One local transaction:
1. acquire user authorization fence;
2. require lifecycle open, current privacy consent, current AI consent and active entitlement;
3. bind request to exact consent-generation snapshot and provider/model/tariff identity;
4. create reservation and quota record under the approved quota semantics;
5. create request in a pre-invocation state;
6. commit.

No provider I/O in this transaction. If any authorization condition fails, no dispatchable reservation is created.

### B — Mark invocation boundary

Immediately before provider I/O, a second short local transaction:
1. reacquire user authorization fence;
2. validate request identity, current authorization generation and lifecycle state;
3. validate request is still pre-invocation and not cancelled/superseded;
4. persist invocation-start marker and fencing token;
5. commit.

Only after commit may provider I/O begin. A crash after commit is UNKNOWN unless trusted evidence proves no call began. A crash before commit means no provider call may have been started by a conforming worker.

### C — Record provider outcome and settle

After provider I/O, a separate local transaction:
1. load exact request and validate invocation fence;
2. persist provider outcome and any available provider request/usage evidence;
3. settle measured cost only under verified provider usage/pricing rules;
4. retain UNKNOWN/NEEDS_REVIEW when outcome or usage is inconclusive;
5. preserve the minimal approved accounting evidence;
6. commit.

This transaction must not restore consent or reopen a closing account. Missing/partial usage metadata must not silently become authoritative zero cost.

### D — Answer delivery

Provider completion and Telegram delivery are separate outcomes. If durable answer delivery is approved, write a minimal pending delivery record correlated by request ID and apply a current delivery authorization check before send. A delivery retry may resend the same approved answer but must never call the AI provider again. If send outcome is unknown, duplicate-send policy must be explicitly decided.

Do not persist answer text merely for convenience. If text persistence is rejected, document the weaker delivery guarantee and define the quota/refund/support policy for a settled but undelivered answer.

## 5. Revoke and close procedure matrix

| Operation | Fence effect | Consent effect | Existing AI requests | Payment/subscription effect | Cleanup rule |
|---|---|---|---|---|---|
| AI-only revoke | Serialize and increment authorization generation | Revoke AI consent only | Block pre-marker dispatch; preserve/reconcile post-marker evidence; suppress delivery according to approved policy | None | Do not delete diagnostics, unrelated data or paid subscription |
| Full privacy revoke | Serialize and increment authorization generation | Revoke privacy and AI consent | Same in-flight evidence protection; no new consent-dependent work | Preserve payment history/subscription; do not cancel auto-renew | Delete only approved personal/product categories; do not erase unresolved provider evidence |
| Account deletion | Create durable G34 close fence; reject all new user-scoped work | Revoke/close consent as procedure defines | Enumerate and resolve/block on in-flight and UNKNOWN operations under approved policy | Exact Telegram auto-renew cancellation through ExternalOperation; preserve required payment evidence | No cleanup before verified deletion-ledger receipt and all required operation gates |

Privacy revoke must never implicitly cancel a subscription. Account deletion is not equivalent to privacy revoke and must use its own immutable G34 procedure.

## 6. AI evidence retention and data minimization boundary

Classify data before any deletion implementation:

| Data class | Needed to resolve in-flight cost? | Candidate treatment | Open gate |
|---|---|---|---|
| Raw financial profile / diagnostic answers | Usually not needed after provider request is formed | Delete under approved product-data policy; do not copy into operation audit | D-03/D-05/D-10/O-113 |
| Raw user question / generated answer | Not generally needed for cost reconciliation | Do not retain by default; answer persistence is a separate decision | G199, D-10/O-113 |
| Request ID and opaque provider correlation | Potentially needed | Retain only minimal pseudonymous reference if legally approved | D-02/D-05/O-113 |
| Provider/model/tariff version and reservation amount | Needed for local accounting reconstruction | Minimal accounting evidence, subject to legal basis and duration | D-05/D-10/O-113 |
| Provider usage/cost evidence and outcome | Needed to settle/reconcile a potentially billable request | Preserve until resolved, then apply approved retention policy | D-05/O-113 |
| Consent generation/version reference | Needed to prove authorization snapshot | Store minimal versioned evidence, no unnecessary notice/user payload duplication | D-03/D-10/O-113 |
| Telegram charge ID / payment chain evidence | Needed for exact payment-side recovery | Keep only in payment-owned storage; do not copy to generic lifecycle audit | D-04/O-113 |

No retention duration is proposed. “Preserve until resolved” is an operational state requirement, not authorization for indefinite retention. The legal basis, maximum duration, deletion exceptions and backup behavior must be approved before schema or cleanup work.

## 7. G34 and ExternalOperation handoff

Account deletion must keep two state machines:
- G34 owns close intent, immutable procedure graph, lifecycle steps, deletion-ledger event/receipt, cleanup checkpoints, postconditions and final close state.
- ExternalOperation owns exact provider effect identity, claim/attempt, invocation marker, fencing, trusted Telegram evidence and UNKNOWN/reconciliation.

The lifecycle step may hold an opaque reference to the canonical ExternalOperation record. It is not a second dispatcher. PAYMENT operation identity remains unchanged: `generation_id = NULL`; no raw Telegram charge ID in generic lifecycle audit; cancellation and refund remain separate provider effects.

Candidate account-delete sequence:
1. acquire user fence and commit CLOSING intent;
2. stop all new user-scoped authorization;
3. enumerate in-flight AI and provider operations;
4. resolve or explicitly block on UNKNOWN operations according to approved policy;
5. prepare/claim exact Telegram cancellation ExternalOperation if subscription requires it;
6. invoke Telegram only after durable invocation marker;
7. synchronize exact local subscription state and ExternalOperation outcome atomically in its owning UoW;
8. append deletion-ledger event and verify exact receipt;
9. perform bounded, checkpointed cleanup;
10. verify postconditions and finalize G34; enqueue notification intent separately.

Steps 3–4 must not be interpreted as permission to wait forever or to delete evidence on timeout. G34-O1..O5 and D-01/D-04/D-09/D-10 determine terminal handling and recovery policy.

## 8. Transaction and lock-order requirements

G194 correctly left global lock order unresolved. This packet does not invent a final order. Before implementation, produce one source-backed resource graph covering:
- UserAuthorizationFence;
- G34 generation/operation/step rows;
- payment_user_locks and payment/intent/subscription/chain rows;
- ExternalOperation and identity aliases/audit;
- AI request, confirmation and usage rows;
- consent rows/challenges;
- product/reminder resources affected by close.

Then prove a deterministic order for every overlapping transaction. Existing high-level storage functions that open/commit their own connection must not be called inside a new UoW. No network I/O may occur while locks or DB transactions are held. If a common order cannot be proved, use short transactions and durable handoffs rather than a larger cross-context transaction.

Required verification later: independent-connection PostgreSQL concurrency tests, SQLite serialization/parity tests, rollback/failure injection, process-crash recovery, stale-worker fencing and exact rowcount assertions. No such tests are claimed as run here.

## 9. Acceptance matrix

- G201-A01: revoke wins before reservation; no reservation or provider call.
- G201-A02: reservation exists, no invocation marker; revoke wins and provider is never called.
- G201-A03: invocation marker wins; revoke blocks new calls but preserves minimal evidence.
- G201-A04: provider success after revoke settles without restoring consent.
- G201-A05: provider timeout/crash after marker becomes UNKNOWN; no blind retry or evidence deletion.
- G201-A06: AI consent acceptance cannot race after full privacy revoke.
- G201-A07: stale privacy challenge cannot recreate consent after revoke or notice update.
- G201-A08: AI-only revoke does not cancel paid subscription or delete diagnostic data.
- G201-A09: privacy revoke preserves subscription/payment records and does not call Telegram cancellation.
- G201-A10: account deletion blocks new work before provider/payment reconciliation and cleanup.
- G201-A11: Telegram cancellation success plus local sync failure remains recoverable and blocks dependent cleanup.
- G201-A12: deletion-ledger receipt must be verified before cleanup begins.
- G201-A13: unresolved UNKNOWN blocks only dependent steps under the approved procedure; no timeout-based blind release.
- G201-A14: answer send failure/retry does not create another AI provider request.
- G201-A15: consent revoke suppresses pending answer delivery according to approved policy.
- G201-A16: deletion removes approved product data but retains only legally approved minimal accounting evidence.
- G201-A17: concurrent revoke/reserve/dispatch/close transactions serialize consistently in PostgreSQL and SQLite.
- G201-A18: old workers cannot mutate state after authorization-generation or close-fence change.
- G201-A19: schema migration safely classifies legacy in-flight/reserved rows and orphan confirmations before constraints.
- G201-A20: restore/replay cannot reopen consent, repeat provider effects or bypass a close fence.

## 10. Owner decisions and implementation gates

Still open; no choice is inferred from “continue”:
- G34-O1..O5: lifecycle states, retry model, immutable procedure graphs, notification worker and legacy APPLIED quarantine;
- D-01: deletion-ledger provider/region;
- D-02: HMAC/integrity key custody, rotation and recovery;
- D-04: payment evidence and UNKNOWN semantics;
- D-05: AI in-flight cost, timeout and revoke treatment;
- D-08: test database identity/permissions;
- D-09: backup/restore and deletion-ledger replay;
- D-10 and O-113-01..10: legal, tax, consumer and retention review;
- exact answer-persistence and delivery policy;
- quota definition and provider usage evidence policy.

Already approved decisions remain unchanged: G148 Option A, O150-01..08, D-03 Model C direction, A2 and B3. These approvals do not authorize new source, tests, schema, database or production changes.

## 11. Explicit non-actions

Documentation only. No source or test files changed. No tests or compile ran. No schema/DDL/migration, DB/Neon, Telegram/provider API, GitHub Actions, production, deployment, merge or PR workflow was touched.

**Conclusion:** G201 defines a safe coordination contract but intentionally does not choose retention or legal policy. The next valid step is owner/legal decision closure and a source-backed global lock-order proof; only then can implementation be safely scoped.