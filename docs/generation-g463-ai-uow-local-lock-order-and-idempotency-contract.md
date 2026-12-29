# G463 — AI UoW local lock-order and idempotency contract

Date: 2026-12-29  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Parent: `f96b3985f7fafd654213909efe8d1c03eca7d52d`  
Status: documentation-only candidate contract; no source/schema/test authorization.  
Related: G41, G42, G181, G196, G198, G203–G207, G214, G459–G462.  
Scope: define one candidate local resource order for AI reservation, invocation, settlement, reconciliation and lifecycle handoff, including ExternalOperation identity/audit and project accounting. No application source, tests, SQL, schema, migration, database, provider, Telegram, Actions, merge or deployment changes.

## 1. Purpose and decision boundary

G462 resolved the historical ordering conflict at the design level: O203-05/G203/G204 require the user Authorization Fence first, and G42's older global-budget-first order is superseded.

G463 narrows the next question: after the fence and the global period serialization resource, what is the stable local order among AI request, reconciliation confirmation, ExternalOperation, identity aliases, user quota, accounting events and the global bucket projection?

This is a candidate contract for source and adapter design. It does not authorize implementation and does not close O203-06, provider evidence, schema, legal retention or PostgreSQL adapter gates.

## 2. Source facts that constrain the order

### 2.1 Existing legacy AI records

The current legacy schema has:
- `ai_requests`: primary key `request_id`, user_id, period, reserve, status and usage/cost fields;
- `ai_request_reconciliation_confirmations`: primary key `request_id`, admin/outcome/usage evidence;
- `ai_usage`: primary key `(user_id, period)`, request count, token totals and cost aggregate.

The request and confirmation tables are keyed by request identity; the usage aggregate is keyed by user and period. The current schema does not contain a project-owned global bucket or append-only accounting-event table.

### 2.2 Existing SQL acquisition patterns

- Legacy reservation: PostgreSQL period-scoped advisory lock → read/update `ai_usage` → insert new `ai_requests`; SQLite uses `BEGIN IMMEDIATE`.
- Ordinary settlement: PostgreSQL locks `ai_requests` then updates/locks `ai_usage`; SQLite uses `BEGIN IMMEDIATE`.
- Reconciliation preparation: request → confirmation.
- Reconciliation finalization: request → confirmation → usage in PostgreSQL. SQLite uses `BEGIN IMMEDIATE` and does not provide equivalent fine-grained row-lock evidence.
- Reconciliation claim updates confirmation only and does not subsequently acquire request/usage in that transaction.
- Current lifecycle deletion removes confirmation first, then user-owned usage/request rows. That order is not acceptable for the approved future evidence-preservation flow.

The current reserve order does not lock an existing request row because it inserts a new random request ID after updating usage. It is not proof that future idempotent reserve, reconciliation and deletion batches can safely use different orders.

### 2.3 Existing ExternalOperation constraints

- The coordinator's PAYMENT path requires caller-owned payment scope locking.
- PRODUCT and scoped OPERATIONAL paths route through product generation context.
- No AI domain, AI fingerprint schema, AI UoW or concrete persistent AI operation adapter exists.
- Generic operation persistence is a Protocol; actual insert/alias/audit row-lock behavior cannot be confirmed from a concrete AI adapter.
- The current operation schema constrains domains to PRODUCT/PAYMENT/OPERATIONAL.

## 3. Candidate canonical order

For any transaction that mutates a user-scoped AI operation and project budget, use this order:

1. **User Authorization Fence** — first lock/CAS; exact user and captured authorization version.
2. **Global AI budget period serialization resource** — one canonical resource per provider/model/period. Use either the period advisory lock or the bucket row as the serialization point; do not acquire two independent global locks without a separately proven reason.
3. **AI request rows** — exact request identity; for a multi-request lifecycle batch, sort by `request_id ASC`.
4. **Reconciliation confirmation rows** — only when the operation requires operator evidence; sort by the same `request_id ASC` order.
5. **Canonical ExternalOperation rows** — exact operation IDs; use one deterministic order when a transaction touches more than one operation.
6. **ExternalOperation identity aliases** — after the owning operation row; preserve the complete approved HMAC key-version alias set. Alias uniqueness conflicts are part of the transaction's wait graph.
7. **User quota projection rows** — exact user/period, sorted by `(user_id, period)`. This target projection must not be the source of project-wide spend.
8. **Append-only project accounting events** — insert unique event identities after validating exact operation and evidence.
9. **Project budget bucket projection** — update the locked provider/model/period projection with exact version/CAS, in the same transaction as the event insert.
10. **ExternalOperation audit/outbox rows** — append/update only after the operation transition is validated; never lock audit/outbox first and then request/operation.

This order deliberately separates the global serialization resource from the bucket projection row. The advisory lock (or the chosen bucket-row lock) is acquired early to protect the budget decision; the event and projection writes are applied late and atomically.

The relative order in items 3–10 is a proposed standardization for the future AI adapter, not an existing runtime guarantee. All paths must use the same order, including prepare, claim/start, settlement, reconciliation and lifecycle evidence handoff.

### Why request precedes confirmation

G181/G196/G198/G203 establish request → confirmation → usage as the required local order for settlement/reconciliation and future deletion. A confirmation-first path that later locks the request would recreate the prior inversion.

### Why ExternalOperation follows the request

The AI request is the business request/quota identity; ExternalOperation is the durable provider-effect lifecycle. T1 creates both atomically; T2/T3 operate on the exact pair. A path must never lock ExternalOperation and then reach backward to acquire its AI request. If a reconciliation-only command needs a confirmation row, it follows request → confirmation before operation/accounting writes.

### Why aliases and audit are ordered after the operation

The operation is the owner of aliases and transition evidence. The adapter must not acquire an alias or audit resource and then lock the owning operation/request. The exact SQL uniqueness strategy must be tested with concurrent prepare-or-get calls using the same alias set.

## 4. Phase-specific transaction contracts

### T1 — reserve

1. Open one AI-accounting write UoW.
2. Lock the user's Authorization Fence first; require active authorization, lifecycle and consent evidence.
3. Acquire the one global provider/model/period budget serialization resource.
4. Validate entitlement and O203-06 quota semantics.
5. Establish a stable request identity. For a retry of the same logical reservation, resolve the same identity; do not generate a second billable request merely because the caller retried.
6. Insert/lock the AI request in the defined request order.
7. Prepare/get the canonical ExternalOperation with AI-specific domain/identity/fingerprint contract.
8. Insert the exact HMAC aliases and operation audit evidence.
9. Append one global reservation event and update the project bucket projection.
10. Update the user quota projection according to the final quota policy.
11. Commit once.

No separate legacy helper that opens or commits its own connection may be called inside this UoW.

### T2 — invocation marker

1. Lock the same user fence first and validate the captured authorization version.
2. Lock the exact AI request.
3. Lock the exact ExternalOperation.
4. Verify PREPARED/CLAIMED state, lease, fencing version, request-to-operation correlation and no prior invocation marker.
5. Persist RUNNING plus minimal provider/model/pricing and authorization evidence.
6. Append the operation audit event.
7. Commit before provider network I/O.

The marker is the linearization point for potentially billable provider work. If the fence/revoke wins first, no provider call is made. If the marker wins first, later revoke blocks new dispatch but cannot erase the evidence needed to settle/reconcile this invocation.

### N — provider call

No database transaction, user fence lock, budget lock, request lock, operation lock or payment lock may be held across provider network I/O. Do not retry an ambiguous call unless authoritative provider semantics prove the retry safe.

### T3 — provider settlement or evidence-only completion

1. Lock the retained user's Authorization Fence first. A blocked fence is not a dispatch grant; the capability may proceed only in the narrowly scoped evidence-only mode for an exact previously started request.
2. Acquire the global period serialization resource because the operation changes reserved/settled/unknown global exposure.
3. Lock exact request → optional confirmation → exact ExternalOperation.
4. Validate the durable invocation marker, authorization snapshot, lease/fencing version and trusted provider usage/no-charge evidence.
5. Append one immutable settlement, confirmed-no-charge or UNKNOWN event.
6. Update the global bucket projection exactly once.
7. Update user quota only under the approved O203-06 policy and approved retention scope.
8. Transition ExternalOperation with exact expected state/version and append its audit event.
9. Commit once.

If the adapter chooses to write the ExternalOperation audit immediately after its state transition, it must still preserve the global event/projection atomicity and never reverse the request/operation order. The exact write order among append-only event tables and projection updates must be consistent across all AI UoW methods and tested under uniqueness conflicts.

Evidence-only completion must not create a request, reserve quota, call provider, change consent/fence, grant entitlement, restore product data or deliver an answer.

### T3 — unknown outcome

- Persist UNKNOWN/NEEDS_REVIEW on the exact operation and preserve conservative global exposure.
- Do not release reserve on timeout, lease expiry, process restart, account close or missing provider history.
- Reconciliation must use authoritative evidence or the separately approved operator-attestation boundary; operator input is not provider verification.
- Duplicate event identity or stale fencing version must produce no second accounting effect.

### T4 — answer delivery

Delivery is a separate purpose and UoW:
1. user fence;
2. current consent/lifecycle/authorization version;
3. exact delivery intent/lease;
4. commit;
5. Telegram call outside transaction;
6. exact receipt/UNKNOWN update in a new transaction.

No AI provider or accounting lock is held during Telegram send. Delivery failure never creates another provider request.

### T5 — revoke/privacy delete/account close

1. Acquire the user fence first and commit the required version/block transition.
2. Prevent new reservation, invocation marker and answer delivery.
3. Enumerate unresolved requests in stable `request_id ASC` order.
4. Lock requests before their matching confirmation rows; do not delete confirmations first.
5. If global reserved/unknown/settled balances must change, acquire the global period resource after the fence and before request/operation/accounting rows.
6. Preserve exact post-marker operation/accounting evidence for the approved evidence-only handoff.
7. Release a pre-marker reservation only with durable proof that provider invocation did not begin.
8. Delete only the user-owned data authorized by the approved retention policy after the evidence handoff is durable.

If a lifecycle action does not change global accounting balances, it must not take the global budget lock unnecessarily. It still must not acquire that lock after request/operation rows if a later phase in the same transaction needs it.

## 5. Idempotency and identity rules

### 5.1 One logical request, one provider operation

- One logical AI request has one stable request ID and one canonical ExternalOperation ID.
- The relation is immutable and unique in the AI accounting domain.
- A retried T1 must resolve the existing request/operation pair, not create a second provider operation.
- A new user question is a new request; no deduplication by raw prompt text.
- The provider idempotency key may be sent only if the selected provider documents support and semantics.

### 5.2 HMAC aliases and fingerprints

- Use the existing versioned HMAC alias infrastructure only after defining an AI-specific identity contract.
- Include only opaque provider reference identity, provider, operation type and exact user scope required by the approved data-purpose policy.
- Never store raw provider request IDs in the generic operation fingerprint or alias.
- Never include prompt, answer, financial profile, diagnostic response, Telegram ID or other free text in operation fingerprints or audit.
- AI fingerprint fields must have a separate static allowlist; do not widen the payment fingerprint allowlist.
- Key rotation must preserve dual-read aliases and one logical operation identity.

### 5.3 Event idempotency

- Every accounting event has an immutable event ID and a unique logical event key tied to the exact operation and event kind.
- A duplicate provider usage event cannot settle cost twice.
- A repeated settlement cannot release reserve twice or append a second terminal accounting event.
- A mismatch between event replay and bucket projection blocks new reservations pending reconciliation.

## 6. Deadlock and concurrency matrix

| Interleaving | Required serialization | Failure prevented |
|---|---|---|
| Two users reserve against one global budget | each user fence → same global period resource | global budget overrun |
| Same user double-clicks / retries T1 | same fence → stable request identity | duplicate reservation/provider operation |
| T1 versus AI revoke | same user fence first | reservation after revoke wins |
| T2 versus AI revoke/close | same fence before request/operation | provider dispatch after revoke wins |
| T3 versus revoke/close | fence → global resource → request/operation | evidence loss or inverse lock cycle |
| T3 versus admin reconciliation | request → confirmation → operation/accounting | duplicate or reversed settlement |
| Two lifecycle workers process same user's requests | same fence; sorted request IDs | batch deadlock |
| Two operations share a rotated alias set | same fence and alias unique constraints | duplicate logical operation |
| Reserve versus settlement | same global period resource before domain rows | budget projection race |
| Settlement versus project budget reconciliation | same global resource; event before projection replay | double-count/missed-count |
| Payment close versus payment mutation | fence → payment mutex → payment rows | entitlement mutation after close wins |
| Provider call versus any local mutation | no DB lock across network | lock held on slow provider |

These are acceptance scenarios, not tests run or runtime claims.

## 7. Unresolved physical decisions and proof gaps

1. **AI request schema:** current request IDs are random UUID hex generated inside the legacy helper; the future idempotent request identity and uniqueness constraint are not designed.
2. **AI ExternalOperation domain:** domain enum, envelope invariants, fingerprint allowlist, SQLite/PostgreSQL CHECK constraints and repository capability need an additive versioned design.
3. **Global lock implementation:** choose exactly one canonical serialization resource (period advisory lock or bucket-row lock) and prove that every reserve/settle/reconcile path acquires it after the user fence and before domain rows.
4. **User quota storage:** O203-06 is still open; do not assume that attempts, billable calls, successful provider responses or delivered answers consume quota.
5. **Accounting event/projection write order:** no physical schema or concrete adapter exists; uniqueness waits and projection CAS order need independent-connection proof.
6. **Legacy deletion:** current lifecycle paths still delete user-owned `ai_requests`/`ai_usage` and confirmations before them; they must not be carried into the post-marker evidence-preservation implementation unchanged.
7. **Evidence-only after deletion:** define which minimal request/operation linkage remains, under approved D-05/O-113 purpose and retention; absence of a user profile must not erase the provider-cost evidence.
8. **PostgreSQL:** no concrete AI adapter or independent-connection lock test exists. SQLite BEGIN IMMEDIATE is not a substitute.
9. **Legacy API closure:** full-repository callers of direct `begin_ai_request`, `_finish_ai_request`, reconciliation and deletion helpers must be inventoried before migration; no helper is removed by this document.

## 8. Required acceptance gates

- T1 creates exactly one request/operation/reservation tuple under concurrent duplicate calls.
- T2 commits exactly one invocation marker before network I/O.
- A revoke/close that wins before T2 prevents provider call and only releases with durable not-started proof.
- A T2 marker that wins before revoke preserves exact minimal evidence and allows only evidence-only T3.
- T3 appends one immutable event and updates global projection exactly once.
- UNKNOWN remains reserved/unknown exposure until authoritative reconciliation.
- Request → confirmation → ExternalOperation → quota/accounting ordering is consistent for all code paths that touch those resources.
- Multi-request lifecycle operations use sorted request IDs and do not lock confirmation/usage first.
- All code paths acquire user fence before global budget resource and before domain locks.
- All global budget mutators use one canonical period resource; no bypass path exists.
- Provider/Telegram network calls happen only after transaction commit.
- SQLite and PostgreSQL satisfy the same business outcomes under independent-connection and failure-injection tests.
- No AI operation or accounting record contains prompt, answer, financial profile or raw provider reference.

## 9. Non-actions

No application source, tests, SQL, schema or migrations changed. No test, compile, lint or Actions execution occurred. No database/Neon, provider or Telegram API was accessed. No production, service, PR, merge or deployment action was performed.

**Conclusion:** G463 proposes a single stable AI local order and idempotency boundary on top of the approved fence-first hierarchy. It makes the request/operation/accounting dependency explicit, but the physical adapter and PostgreSQL proof remain unimplemented and unverified.
