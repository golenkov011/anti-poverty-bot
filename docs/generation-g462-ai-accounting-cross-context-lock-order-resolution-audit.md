# G462 — AI accounting cross-context lock-order resolution and proof-gap audit

Date: 2026-12-29  
Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Parent: `4ca2dd6e8ecf62ed6084d51a9751327f5fba26b6`  
Status: source-backed static audit; documentation-only.  
Related: G41, G42, G196, G198, G201–G207, G214, G459–G461.  
Scope: reconcile the earlier global-budget-first proposal with approved O203-05; trace current UoW, fence, AI and ExternalOperation lock boundaries; identify remaining proof gaps. No source, tests, SQL, schema, migration, database, provider, Telegram, Actions, merge or deployment changes.

## 1. Executive conclusion

The apparent conflict between G42 and G214/G203 is resolved at the **design-decision level**:

- G42 §6.1/§6.3 places the global budget lock before the per-user lifecycle mutex.
- G203 §3 and G204 O203-05 approve the per-user Authorization Fence as the first lock/CAS point. G203 §3.3 then places the period advisory lock after the fence.
- G207 §6.3 repeats the approved sequence: fence → period advisory lock → AI usage/request rows.
- G214 and G206 require fence validation before AI request locks and require evidence-only settlement to remain narrowly scoped after revoke/close.

Therefore the earlier G42 global-budget-first ordering is superseded for new design work. Do not implement that earlier order. Preserve G42's accounting invariants and ledger model, but apply the newer O203-05 first-lock hierarchy.

This resolves the document-level contradiction; it does **not** prove a safe physical lock order. There is still no complete PostgreSQL adapter, no AI ExternalOperation composition, and no independent-connection mixed concurrency evidence.

## 2. Source snapshot

All files were re-read from the active branch at parent `4ca2dd6e8ecf62ed6084d51a9751327f5fba26b6`.

| File | Blob SHA | Lock-relevant fact |
|---|---|---|
| `transaction_uow.py` | `3a3e417fcc79e1b6a903679839a2e17c51df3426` | TransactionPurpose has no AI accounting purpose; USER_DATA/Payment capability contracts are separate. |
| `transaction_manager.py` | `ef934fd8fc6e466353b9788d2d3de1381ff8b031` | USER_DATA composition exposes fence + AI consent and other user-data capabilities, not AI accounting + ExternalOperation + project budget as one set. |
| `sqlite_payment_capabilities.py` | `453051a722053ef47c912ca121c6153322699671` | Payment adapter documents fence-before-payment-lock; payment ExternalOperation has caller-owned UoW. |
| `sqlite_user_data_capabilities.py` | `4ab47c1ffdb3b70d88c1a43fc26f3c3f369aefe4` | AI reservation/dispatch and lifecycle deletion use the USER_DATA transaction; legacy AI usage/request rows remain user-owned. |
| `sqlite_transaction_session.py` | `769bae2b7c0806917f346b78f807817c8a8647fc` | Write UoW begins with SQLite BEGIN IMMEDIATE; this serializes writers at database level, not by proving the PostgreSQL row-lock graph. |
| `sqlite_transaction_lock_order.py` | `a03dcfb628a3487d8b17e9eb61e8289544e9fc5b` | In-memory order tracker records only fence user and payment user; no AI request, budget, operation or accounting lock state. |
| `user_authorization_fence.py` | `c9fb69d2c9a33e2ac044acd2b415d7454cb9bb2a` | Pure fence version/state contract; persistence adapter must provide cross-process serialization. |
| `external_operation.py` | `2e05591f9de8f427cd227d22ace19d49e714d3a0` | Domains remain PRODUCT, PAYMENT and OPERATIONAL. |
| `external_operation_coordinator.py` | `690b3d61d71437d3961c8566cfad4012cf360907` | PRODUCT and scoped OPERATIONAL route through product context; PAYMENT assumes caller acquired payment lock. No AI-specific lock path. |
| `external_operation_repository.py` | `31341316a8b609f90304b8034ef9c4d74caeb3bd` | Generic repository is a protocol; no concrete AI adapter. |
| `commercial_storage.py` | `c54f0f7b7cc9a7c509678ff845f08cb102aa1abf` | Legacy AI reserve/settle/reconcile/deletion SQL and lock patterns. |
| `G42` | `1a0619c6ed5b452628585a57126705e5b75eb92f` | Earlier global-budget-first candidate; accounting invariants remain relevant, lock order superseded. |
| `G203` | `905e9d774c31e4e9527621f3efc66cdcf9608f9e` | Approved conditional hierarchy: fence first, then one domain resource, then local domain rows. |
| `G204` | `84664f9ce068e4b16025c1e8a9d21e1a35b6764b` | Explicit owner record: O203-01..05 approved conditionally; O203-06 quota detail remains open. |
| `G206` | `fa78415ec00a612bfafc19ef73d892b3323de260` | Evidence-only AI completion must not reserve, dispatch, alter consent or deliver answer. |
| `G207` | `7531c4e1d4f0ae65c2c519160fd7cd901bdac9e3` | Repeats fence-first sequence and dependency gates. |
| `G214` | `806b4d7a20306b61ae30e3915967620672387206` | AI T1/T2/T3 boundaries and evidence retention; no source authorization. |

## 3. Approved design hierarchy and supersession

O203-05 is not a new decision in this audit. G204 records the owner's explicit approval of the G203 hierarchy, conditional on complete caller/adapter proof.

The design hierarchy to carry forward is:

1. **UserAuthorizationFence** — first lock/CAS for any user-scoped operation that authorizes, revokes, closes or mutates user-owned state.
2. **G34 lifecycle row** — only when the exact lifecycle step needs it; do not smuggle a generation lock into Payment UoW.
3. **One domain serialization resource** — for example period-scoped AI budget serialization, payment mutex, product context or reminder occurrence lease.
4. **Domain records in stable local order** — AI request/reconciliation/usage; payment intent/subscription/chain/payment; ExternalOperation records and aliases as specified by the owning adapter.
5. **Audit/outbox/accounting append rows** — after their owning state and idempotency conditions are validated, in the same transaction.

No transaction may acquire the user fence after a domain lock. No network I/O may occur while any transaction or lock is held.

### What remains from G42

Keep the G42 accounting model:
- project-owned global budget bucket and append-only accounting events;
- separate user quota, project provider spend and external invocation lifecycle;
- reservations, settled cost and UNKNOWN exposure remain separately measurable;
- deletion of user-owned rows cannot lower project-wide spend;
- duplicate accounting event identity applies at most once;
- UNKNOWN exposure is not released because of timeout, lease expiry, restart or deletion.

Do not keep G42's earlier lock-first sequence. For a transaction that needs both user fence and global budget serialization, acquire the fence first, then the global budget period lock/resource.

## 4. Current lock graph: what is implemented versus only specified

### 4.1 SQLite transaction boundary

The current SQLite transaction session uses:
- write: `BEGIN IMMEDIATE`;
- read-only: `PRAGMA query_only=ON` followed by `BEGIN`;
- one private connection per session;
- manager-owned commit/rollback/close.

`BEGIN IMMEDIATE` serializes competing SQLite writers before the first transaction read. This provides a coarse SQLite writer serialization point. It does not prove that the PostgreSQL implementation will use the approved fence-first order, and it does not prove fine-grained resource ordering.

The current `SQLiteTransactionLockOrder` records only:
- `fence_user_id`;
- `fence_dispatch_blocked`;
- `payment_user_id`.

It does not track:
- global budget/advisory lock;
- AI request or confirmation rows;
- `ai_usage`;
- ExternalOperation row/identity aliases/audit;
- project accounting bucket/event;
- G34 lifecycle row;
- reminder occurrence.

Therefore the helper currently enforces only a small portion of the intended cross-context order.

### 4.2 Authorization Fence and Payment

The SQLite Payment adapter's module contract explicitly requires the caller to acquire Authorization Fence before the payment scope lock. Its fence capability rejects acquisition if payment scope has already been acquired. Payment ExternalOperation remains caller-owned and is invoked only after payment lock acquisition.

This is consistent with O203-05:
`user fence → payment_user_locks → payment/intent/subscription/chain rows → ExternalOperation rows/aliases/audit`.

The Payment UoW must remain narrow. It must not gain Product/generation capabilities merely to satisfy lifecycle orchestration. G203/G207 require a separate composition proof for the fence + payment capabilities.

### 4.3 Current AI reservation and dispatch

The current SQLite USER_DATA UoW exposes Authorization Fence and AI consent/quota operations. The AI capability:
- requires the same user's fence to have been acquired first;
- checks current privacy consent, AI consent, active subscription and current fence;
- computes global monthly totals by summing user-owned `ai_usage`;
- updates `ai_usage` and inserts `ai_requests`;
- authorizes dispatch only while the exact request remains `reserved`.

This is not the approved target ledger. It has no project-owned budget bucket/event capability and no canonical AI ExternalOperation in the same UoW. The global total remains vulnerable to changes in user-owned rows, as G42/G459 describe.

The current AI capability does not acquire a distinct period-scoped advisory/bucket lock. SQLite's BEGIN IMMEDIATE serializes writes coarsely, but that is not the PostgreSQL design.

### 4.4 Current AI settlement/reconciliation and lifecycle deletion

Legacy storage paths documented in G196/G198/G202 use:
- ordinary settlement: exact AI request → usage;
- reconciliation preparation: request → confirmation;
- reconciliation finalization: request → confirmation → usage;
- reservation: period advisory lock → usage aggregate → insert new request;
- old revoke/delete: confirmation deletion → usage deletion → request deletion.

G203 explicitly corrects the deletion path: close the fence first, then lock affected requests in deterministic order, then confirmations, then usage. Do not begin by deleting confirmation or usage rows.

The current SQLite USER_DATA lifecycle implementation still contains deletion allowlists including `ai_usage` and `ai_requests`; it deletes reconciliation confirmations before iterating the user-data tables. Because SQLite BEGIN IMMEDIATE serializes writers, this does not establish a PostgreSQL deadlock, but it does not yet satisfy the intended in-flight evidence-preservation contract. G459/G460 remain relevant: post-marker accounting evidence must survive revoke/close until resolved under approved retention policy.

### 4.5 ExternalOperation composition

Current ExternalOperation contracts cannot yet be composed safely into AI accounting:
- AI is not an ExternalOperation domain.
- scoped OPERATIONAL requires a `UserDataContext` and routes through product-generation locking.
- PAYMENT requires a caller-owned payment lock and payment-specific identity semantics.
- the generic repository/UoW is a Protocol; no concrete persistent AI adapter is present.
- current TransactionPurpose has no AI accounting purpose.
- current USER_DATA composition lacks the ExternalOperation, project budget and immutable accounting-event capabilities.

An AI path must not use PRODUCT, PAYMENT or scoped OPERATIONAL as a shortcut.

## 5. Candidate lock sequence for the future AI UoW

This is a candidate refinement of already-approved O203-05, not an approved physical schema or implementation contract. It requires adapter-level proof before code.

### T1 — reserve a new AI request

1. Open one AI-accounting write UoW/connection.
2. Acquire and validate the user's Authorization Fence first.
3. Acquire the one canonical period/provider/model global-budget serialization resource (advisory lock or bucket-row lock; do not acquire two independent global locks without a proven need).
4. Validate consent, lifecycle, entitlement and the unresolved quota policy.
5. Create or lock the exact AI request identity in a deterministic order.
6. Prepare the canonical ExternalOperation and its HMAC aliases/audit under the same transaction.
7. Append the global reservation event and update the bucket projection with exact idempotency/CAS.
8. Commit once.

The relative order of AI request versus ExternalOperation versus accounting event/projection is a proposed stable local order; it must be implemented consistently by reserve, settlement, reconciliation and lifecycle handoff. No legacy helper that opens its own connection may be called inside this UoW.

### T2 — mark provider invocation

1. Acquire the same user fence first.
2. Revalidate exact authorization version, request identity and consent.
3. Acquire the exact request and operation in the same stable local order as T1.
4. Transition the canonical ExternalOperation to RUNNING and persist the AI invocation-start evidence/authorization snapshot.
5. Commit before provider network I/O.

The marker is the linearization point for potential provider cost. Before it, revoke/close may block dispatch; after it, the operation is potentially billable.

### N — provider call

No DB transaction, row lock, advisory lock, user fence or payment lock may be held across the provider call. No automatic retry after ambiguous timeout or process uncertainty.

### T3 — settle or hand off evidence

1. Acquire the existing user's fence first, even if it is blocked; use a narrowly scoped evidence-only capability for an exact previously started request.
2. Acquire the global budget period serialization resource.
3. Lock the exact AI request and ExternalOperation in the same order used by T1/T2.
4. Verify durable invocation marker, operation identity, lease/fencing version and provider evidence.
5. Append exactly one authoritative usage/no-charge/UNKNOWN accounting event and update the global bucket projection atomically.
6. Apply user-quota settlement only under the unresolved O203-06 policy and approved retention boundary.
7. Commit once.

Evidence-only completion must not create a request, reserve quota, call the provider, restore consent/fence, grant entitlement, write user product data or deliver an answer. If the retained fence/request evidence is absent or mismatched, fail closed to manual review; do not infer zero cost.

### T4 — answer delivery

1. Acquire user fence first.
2. Re-check current privacy/AI consent, lifecycle and exact authorization generation.
3. Create/claim the delivery intent with its own lease/fencing state.
4. Commit, then send Telegram outside the transaction.
5. Record confirmed or UNKNOWN delivery in a separate transaction.

Delivery is not part of provider-cost settlement and cannot cause another provider call.

### T5 — revoke/privacy delete/account close

1. Acquire user fence first and commit the required blocked/version transition.
2. Stop new reservations, invocation markers and answer deliveries.
3. Enumerate potentially in-flight AI operations by stable sorted identity.
4. For each post-marker operation, preserve minimal evidence and reconcile/hand off under the evidence-only contract.
5. For pre-marker operations, release reserve only with durable proof that provider dispatch did not start.
6. Only after required evidence handoff may approved user-owned data be deleted.
7. If a lifecycle transaction changes global reserve/unknown/settled balances, it must acquire the global budget resource after the fence and before request/operation/accounting rows. If it does not change global accounting, it must not take the global lock unnecessarily.

No transaction may wait on provider/Telegram network work while holding the fence or any database lock.

## 6. Wait-for graph and deadlock conditions

### 6.1 Edges that must be prohibited

| First resource held | Then waits for | Why prohibited |
|---|---|---|
| Global budget lock | User Authorization Fence | Reverses approved O203-05 and can cycle with fence-first reservation/settlement. |
| AI request/usage/confirmation row | User Authorization Fence | Reverses G203/G206; a lifecycle transaction may hold fence and wait for those rows. |
| Payment mutex or payment row | User Authorization Fence | Reverses the payment adapter contract and G203 hierarchy. |
| ExternalOperation row | AI request or user fence | Could conflict with T1/T2's user/request-first sequence; exact adapter lock order must be fixed. |
| AI usage/confirmation row | AI request row | Reverses request → confirmation → usage local order and recreates G196/G202 cycle. |
| Product generation lock | Payment mutex | Violates Payment UoW isolation and G203/G207 constraints. |
| Any DB lock/fence | Provider/Telegram network | Unbounded external wait while serializing user/domain mutations. |

### 6.2 Candidate wait-for graph

For any transaction touching both user fence and global AI budget:
`UserFence → GlobalBudgetPeriod → AIRequest → ExternalOperation → AccountingEvent/BucketProjection`.

For AI revoke/close that changes only user authorization and product-data state:
`UserFence → sorted AIRequest set → matching confirmations → user quota rows`.

For AI revoke/close that must also change global reserved/unknown accounting:
`UserFence → GlobalBudgetPeriod → sorted AIRequest set → ExternalOperation → accounting events/projection → user quota rows`.

For payment:
`UserFence → payment_user_locks → payment/intent/subscription/chain rows → ExternalOperation`.

For reminder delivery:
`UserFence → exact occurrence lease/receipt/schedule rows`.

For product:
`UserFence → exact generation context → product rows`.

These are candidate sequences derived from the approved hierarchy and current contracts. They are not yet a complete global graph because actual PostgreSQL adapters and several domain repositories are absent.

### 6.3 Deadlock proof obligations

Before source implementation, prove:
- all code paths that need both fence and global budget acquire fence first;
- no T3/evidence-only worker bypasses fence merely because dispatch is blocked;
- all operations that touch the same AI request use request → confirmation → usage;
- multi-request revoke/delete locks request IDs in one stable sorted order;
- every operation touching both AI request and ExternalOperation uses the same relative order;
- global budget row/advisory lock is one declared resource with one canonical acquisition point;
- project accounting events and bucket projection cannot be updated in opposite order by reserve vs settle;
- payment close handoff uses fence → payment mutex and never obtains a generation lock in Payment UoW;
- no UoW nests a legacy connection-owning storage helper;
- all provider/Telegram calls occur after commit;
- PostgreSQL tests use independent connections and mixed reserve/settle/revoke/close/payment interleavings.

## 7. Remaining source-level gaps and contradictions

1. **Reservation local order:** legacy `begin_ai_request()` obtains the period advisory lock, updates `ai_usage`, then inserts a new `ai_requests` row. Settlement uses request → usage. A new request has no pre-existing request row to lock, but the new AI UoW must define an exact insert/lock order and avoid reintroducing reverse locks through reconciliation or batch cleanup.
2. **Deletion evidence:** current SQLite lifecycle allowlists still delete `ai_usage` and `ai_requests`; confirmations are deleted before those rows. This does not meet the approved post-marker evidence-preservation requirement.
3. **No project budget capability:** current USER_DATA UoW still computes global totals from user-owned `ai_usage`; no project-owned bucket/event capability exists.
4. **No AI ExternalOperation adapter:** domain, identity/fingerprint allowlists, schema constraints, capability composition and lock scope do not support AI.
5. **No AI TransactionPurpose:** purpose-bound manager cannot yet construct an AI accounting UoW.
6. **Partial lock tracker:** SQLite order tracker covers only fence/payment and relies on BEGIN IMMEDIATE for coarse writer serialization.
7. **PostgreSQL adapter absence:** no concrete backend capability builder/AI adapter exists; no cross-process lock-order proof.
8. **Payment/G34 composition:** fence-before-payment is documented in adapter contracts, but the full close handoff and independent-connection proof remain open.
9. **O203-06:** quota counting semantics remain open; do not infer them from current request_count behavior.
10. **Legal/provider evidence:** D-05/O-113 retention, provider usage evidence, pricing identity and data-purpose policy remain release gates.

## 8. Required next work packages

1. **G463 — AI UoW local lock-order contract:** define canonical request/operation/accounting row order, including identity aliases, audit and event/projection writes; resolve reservation insert ordering and batch revoke ordering. Documentation only.
2. **G464 — AI UoW capability and purpose matrix:** exact minimal capabilities for T1–T3 and forbidden methods for evidence-only completion; no code/schema. Documentation only.
3. **G465 — cross-domain caller closure inventory:** verify every live AI, payment, lifecycle, product and reminder mutator's first-lock behavior against O203-05; separate concrete source from Protocol-only surfaces. Documentation only.
4. After those documents, produce one source implementation proposal split into small work packages. No code, tests, schema or DB changes until separately approved.

## 9. Non-actions

- No application source or tests changed.
- No tests, compile, lint or Actions were run.
- No SQLite/PostgreSQL/Neon database was opened.
- No AI provider or Telegram API was called.
- No environment, production, service, PR, merge or deployment action was performed.

**Conclusion:** G42's older global-budget-first order is superseded by the approved O203-05 fence-first hierarchy. The safe design direction is now consistent across G203/G204/G206/G207/G214, but the physical AI UoW lock graph remains unproven and requires the focused contracts and adapter proof listed above.
