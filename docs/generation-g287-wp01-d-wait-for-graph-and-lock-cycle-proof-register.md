# G287 — WP01-D wait-for graph and lock-cycle proof register

## 0. Status, baseline, and scope

- Repository: `golenkov011/anti-poverty-bot`
- Branch: `integration/final-diagnostic-polling-postgres-2026-12-21`
- Baseline HEAD: `da3642a8fd65530f8f696bf56bd8469f7b749207` (G286)
- Date: 2026-12-24
- Scope: documentation-only wait-for analysis for five cross-domain workflow pairs.
- No source code, tests, schemas, migrations, database/Neon, GitHub Actions, Telegram/provider calls, deployment, merge, or PR workflow changes.

This register distinguishes:
- **Observed source fact** — directly stated by the reviewed current interfaces/audit.
- **Conditional cycle** — a wait-for cycle that can occur if the stated lock acquisitions coexist in one execution and opposite ordering is present.
- **Target invariant** — a requirement from owner-approved architecture, not proof that current runtime implements it.
- **Unproven** — cannot be confirmed or ruled out without concrete adapters, full writer inventory, or concurrency evidence.

A wait-for graph edge (T_i \rightarrow T_j) means transaction (T_i) is waiting for a resource held by transaction (T_j). A cycle is a deadlock candidate only when every edge is simultaneously realizable against the same concrete resources. A list of logical capabilities alone does not establish that.

## 1. Governing approved decisions

The analysis incorporates, without expanding, the owner's approvals:
- O246-01: durable per-user UserAuthorizationFence with monotonic version/block state, distinct from G34 lifecycle.
- O246-02/O246-03 and O282-04: ExternalOperation is canonical for provider-effect identity/lease/fencing; ReminderOccurrence retains schedule identity/revision, not an independent provider-effect lease.
- O246-04/O246-05: authorization validation and invocation marker are atomic before provider I/O; commit order determines whether close/revoke blocks a new dispatch or must reconcile a potentially in-flight operation.
- O282-01: TransactionManager owns one session/transaction lifecycle for a composed workflow.
- O282-02: PaymentTransactionCapability is the sole payment-scope lock owner.
- O282-03: dispatch-capable UoWs share AuthorizationFenceCapability.
- O282-05: factory owns partial-allocation cleanup until successful session return; TransactionManager owns cleanup after return.
- O203-01..O203-05: previously approved fence placement, close/payment precedence, AI revoke-after-marker semantics, reminder authorization boundary, and provisional lock-order constraints.

Still unresolved:
- G34 O1..O5 lifecycle/retry/graph/worker/legacy-operation decisions.
- O203-06 AI quota semantics and the order of per-user quota versus global budget.
- Legal/retention decisions O-113-01..10.
- Concrete schema/adapter mapping, all legacy writer paths, provider semantics, and real two-session behavior.

## 2. Wait-for graph notation and evidence boundary

Logical resource labels used below:
- **F** — per-user AuthorizationFence row/serialization point.
- **P** — payment-scope lock and associated subscription/payment state.
- **C** — consent/entitlement state.
- **Q** — per-user AI quota.
- **B** — global AI budget.
- **G** — generation row/context.
- **T** — task row/revision.
- **R** — reminder occurrence/schedule revision.
- **E** — ExternalOperation identity/lease/fencing row.

These labels are not assertions that each item is already a distinct SQL row or lock. A concrete adapter may map more than one logical resource to one row, or one capability to multiple SQL statements. That mapping is not yet documented.

G285 confirms the current contract-level gaps:
1. Payment lock is declared on both PaymentTransactionCapability and PaymentExternalOperationCapability, contrary to O282-02.
2. ExternalOperationCoordinator._lock_scope() still acquires payment/product context locks, including from caller-owned `*_in` methods.
3. Standalone coordinator methods open their own repository UoW.
4. Reminder, Product, and Generation remain separate repository contracts; their shared physical transaction/order is not proven.
5. Current TransactionManager exposes payment/readiness compositions, not composed reminder/AI/product/task/generation UoWs.
6. A bounded runtime scan did not find direct ExternalOperationCoordinator wiring in bot.py, commercial.py, commercial_storage.py, main.py, or app/polling.py; this was not a repository-wide proof.

G286 records the target fence-first dispatch sequence and explicitly labels it a candidate, not a proven global order. G287 therefore does not report any deadlock as observed.

## 3. Scenario A — payment versus account close

### A.1 Target order

For dispatch-capable payment work, the approved target order is:

`F -> P -> payment/subscription state -> E`

The payment-scope lock is acquired once by PaymentTransactionCapability. ExternalOperation persistence runs in the same caller-owned transaction without reacquiring P. Account close/revoke must use the approved close/payment precedence and the same fence serialization point where it affects dispatch authorization.

### A.2 Conditional inversion

A possible cycle exists if a legacy payment path acquires P before F while a close path acquires F and then waits for P:

`T_payment holds P; waits F`
`T_close holds F; waits P`

Wait-for graph:
`T_payment -> T_close -> T_payment`

This is a **conditional cycle**, not a demonstrated current deadlock. It requires both paths to acquire the same concrete P and F resources in opposite order and overlap in time.

### A.3 Current evidence and status

- G285 proves duplicate payment-lock declarations and coordinator-owned payment lock acquisition remain in the current contracts.
- Earlier G202 audit recorded that account-data deletion's subscription update did not use the payment-user lock. This is a separate consistency gap; it does not by itself prove a P/F deadlock.
- Current shared fence participation across every payment and close writer is not proven.
- The exact close path's complete lock sequence and physical row mapping have not been re-established in G287.

**Status:** high-priority order/ownership defect; cycle is conditional and global freedom is unproven.

### A.4 What approved decisions resolve

O282-02 removes duplicate logical ownership of P. O246-01/O246-04 and O203 close/payment precedence require a shared fence-first authorization boundary for dispatch-capable work. If every relevant path actually follows the same order within one physical transaction, this specific inversion is prevented.

### A.5 Remaining proof

- Enumerate every payment-scope acquisition and account-close/subscription writer.
- Prove all dispatch-capable paths acquire F before P.
- Prove no legacy writer holds P and then requests F.
- Map F and P to concrete SQL locks/CAS operations.
- Prove deletion/close cannot mutate subscription state outside the approved payment precedence.
- Add two-session payment/close contention tests only after separate test permission.

## 4. Scenario B — consent revoke versus reminder send

### B.1 Target order

The approved target dispatch sequence is:

`F -> consent/entitlement -> G/T authorization -> R revision -> E lease/marker`

The invocation marker is committed before Telegram I/O. ExternalOperation owns provider-effect lease/fencing. ReminderOccurrence identifies the schedule occurrence and revision, but does not independently authorize the send.

### B.2 Conditional inversion

A possible cycle exists if a reminder worker first claims/locks R and then waits for F, while a revoke transaction holds F and later needs R to cancel or invalidate the occurrence:

`T_reminder holds R; waits F`
`T_revoke holds F; waits R`

Wait-for graph:
`T_reminder -> T_revoke -> T_reminder`

The cycle is conditional on revoke actually taking R and on both operations sharing the same concrete lock resources. If revoke only updates F/C and does not lock R, this particular cycle does not arise; stale occurrence authorization remains a separate correctness risk.

### B.3 Current evidence and status

- G285 identifies ReminderQueueRepository's independent claim/authorization/delivery/UNKNOWN/release methods and a ReminderLease model.
- G285 does not prove a composed manager-owned reminder UoW.
- O282-04/O246-02/O246-03 explicitly disallow an independent reminder lease as a second provider-effect authority.
- Current source does not establish that the reminder worker acquires F before R, nor that revoke and reminder use one session/transaction.

**Status:** current lease-ownership mismatch is established at the contract level; the specific R/F deadlock cycle is conditional; atomic revoke-versus-marker behavior is not yet proven in the runtime.

### B.4 What approved decisions resolve

O246-04/O246-05 require fence/version, consent, task state/revision, occurrence revision and ExternalOperation marker to be coordinated atomically before provider I/O. O282-03 requires the shared fence capability. O282-04 makes ExternalOperation lease/fencing canonical. If implemented as one UoW with F first, a legacy R-first path cannot remain in the dispatch composition.

### B.5 Remaining proof

- Identify every reminder claim, cancellation, reschedule, revoke and close writer.
- Decide whether any R lock is needed by revoke; if so, enforce F before R everywhere.
- Show R revision validation and E lease/marker share one transaction.
- Prove no Telegram call occurs before marker commit.
- Prove post-marker uncertainty is reconciled, never blindly resent.
- Resolve G34 lifecycle/worker decisions before implementing lifecycle-dependent cancellation.

## 5. Scenario C — AI request versus consent revoke

### C.1 Target order

The target request path is:

`F -> C -> entitlement -> Q/B (order unresolved) -> E marker`

The AI provider call occurs only after commit. Revoke must serialize against the invocation marker: revoke committed first blocks a new invocation; marker committed first means the request may be in flight and must be preserved/reconciled.

### C.2 Conditional inversion

One possible cycle arises if an older AI path holds Q (or a user/account row coupled to Q) while waiting for C/F, and revoke holds F/C while waiting for Q to settle or release:

`T_AI holds Q; waits C or F`
`T_revoke holds F/C; waits Q`

Wait-for graph:
`T_AI -> T_revoke -> T_AI`

This is a **candidate inversion**, not a proven current cycle. The exact AI request and revoke call chains and their database lock scopes must be inspected together before asserting the edges.

### C.3 Current evidence and status

- G202 previously identified AI settlement/revoke/account-deletion lock-inversion risk.
- G203 O203-03 approved the semantic boundary that revocation after invocation marker does not retroactively erase an already-started provider effect.
- G286 leaves the quota/budget order unresolved pending O203-06.
- Current TransactionManager composition does not expose a reviewed AI-purpose UoW; no shared fence/consent/quota/ExternalOperation transaction has been demonstrated.

**Status:** semantic ordering is approved; current atomic implementation and acyclic lock order are unproven.

### C.4 What approved decisions resolve

O246-01/O246-04 and O203-03 define the authorization/marker race. They do not determine Q/B ordering and do not prove that legacy AI settlement code follows F-first. The marker rule resolves the business outcome only when the marker and authorization checks are truly atomic.

### C.5 Remaining proof

- Inventory every AI request, quota reservation, settlement, failure release, consent revoke and response-delivery writer.
- Identify all locks held across quota settlement and whether provider I/O can occur while any transaction remains open.
- Ensure all new AI dispatches acquire F before C/Q/B/E.
- Decide O203-06 before selecting Q/B order.
- Prove revoke does not wait on a resource held by an AI path that is itself waiting on F/C.
- Add concurrency tests only after explicit approval and a working test environment.

## 6. Scenario D — AI quota settlement versus account deletion

### D.1 Target order

The future AI accounting design must define one deterministic order for:
- user/account lifecycle and authorization fence;
- per-user quota Q;
- global budget B;
- usage/settlement record;
- ExternalOperation state where provider-effect tracking applies.

O203-06 is still unresolved, so G287 deliberately does not choose an order for Q and B.

### D.2 Conditional inversion

A classic candidate cycle is:

`T_settle holds Q; waits account/user row U`
`T_delete holds U; waits Q`

Wait-for graph:
`T_settle -> T_delete -> T_settle`

A second candidate involves a global budget:
`T_settle holds Q; waits B`
`T_other_settle holds B; waits Q`

This second cycle requires different transactions to acquire Q and B in opposite orders. It is not established by the current record; it is an explicit proof obligation because quota and global budget semantics have not been finalized.

### D.3 Current evidence and status

- G202 identified a risk involving AI settlement, revoke and account deletion.
- G203 O203-06 left quota semantics unresolved.
- G286 explicitly deferred the Q/B order.
- The concrete schema, transaction boundaries and current writer ordering for Q, B and account deletion have not been proven in a shared adapter.

**Status:** unresolved architectural risk; both cycles are conditional, not observed deadlocks.

### D.4 What approved decisions resolve

The authorization fence provides a future serialization point for dispatch authorization and O246-05 defines close/revoke behavior around the invocation marker. Neither decision defines quota accounting ownership, deletion settlement policy, or Q/B acquisition order. No approved decision currently proves these cycles impossible.

### D.5 Remaining proof

- Resolve O203-06 with exact reservation, consumption, release, expiry, refund and global-budget semantics.
- Define whether deletion settles, forfeits, or preserves pending usage and how ambiguous provider outcomes are represented.
- Choose one total order for U/F/Q/B/settlement resources, or prove paths cannot overlap.
- Inventory every account deletion and AI settlement writer, including legacy storage helpers.
- Prove idempotency and uniqueness for settlement.
- Add two-session deletion/settlement and Q/B contention tests only after approval.

## 7. Scenario E — task mutation versus generation lifecycle

### E.1 Candidate target order

A possible consistent order is:

`G -> T -> product/task revision and dependent records`

For a dispatch-capable task mutation, the fence must precede the domain locks:

`F -> G -> T -> R/E (if dispatch authorization is part of the same transaction)`

This is a candidate only. G34 lifecycle decisions O1..O5 remain unresolved, so the exact meaning of generation close, task supersession, retries and notification ownership cannot be finalized here.

### E.2 Conditional inversion

If task mutation locks T then needs G, while generation lifecycle locks G then needs T:

`T_task holds T; waits G`
`T_generation holds G; waits T`

Wait-for graph:
`T_task -> T_generation -> T_task`

This is the standard two-resource inversion pattern. It is conditional on both paths locking the same generation/task rows and on the stated order being present in source.

### E.3 Current evidence and status

- G285 confirms Product and Generation are separate repository contracts and do not prove one physical transaction or common order.
- G286 records product/task mutation and generation lifecycle as separate candidate purposes, with exact ordering unresolved.
- G34 O1..O5 remain unapproved, including lifecycle vocabulary/transitions and immutable procedure-graph semantics.

**Status:** incompatible or unproven ownership/composition boundary; the specific cycle is conditional, not source-confirmed.

### E.4 What approved decisions resolve

O282-01 supplies the target single TransactionManager owner for composed operations. O246-04 requires task state/revision validation to be atomic with dispatch marker for dispatch-capable work. These do not decide G/T order for all non-dispatch lifecycle writers and do not replace G34 decisions.

### E.5 Remaining proof

- Resolve the relevant G34 lifecycle decisions.
- Enumerate all task create/update/supersede/complete and generation start/close/replace writers.
- Establish exact user/generation/task identity and row-version/CAS semantics.
- Select and enforce one G/T order across all writers, or prove paths cannot overlap.
- Prove product and generation capabilities use the same physical session when atomicity is required.
- Add two-session task/generation contention tests only after separate approval.

## 8. Consolidated wait-for graph register

| Scenario | Candidate cycle | Evidence status | Approved direction that helps | Unresolved blocker |
|---|---|---|---|---|
| Payment ↔ close | P→F versus F→P | Conditional; duplicate P ownership is source-confirmed, complete path order is not | O282-02, O246-01/O246-04, O203 close/payment precedence | Full payment/close writer inventory and concrete lock map |
| Revoke ↔ reminder | R→F versus F→R | Conditional; independent reminder lease contract is source-confirmed | O246-04/O246-05, O282-03/O282-04 | Composed reminder UoW, revoke/cancel writer order, G34 |
| AI ↔ revoke | Q→C/F versus F/C→Q | Candidate only; earlier audit records inversion risk | O203-03, O246-01/O246-04 | AI writer inventory, shared UoW, O203-06 |
| AI settlement ↔ deletion | Q→U versus U→Q; possibly Q↔B | Candidate only | Fence/close-marker semantics partially constrain dispatch | O203-06, deletion/settlement semantics, schema and writer inventory |
| Task mutation ↔ generation | T→G versus G→T | Conditional; separate repository contracts are source-confirmed | O282-01, O246-04 for dispatch-capable mutations | G34 O1..O5, shared adapter and all writer paths |

No row in this register is labeled an observed deadlock. The confirmed facts are interface/ownership gaps and unresolved composition; the cycles are conditional patterns that must be validated against concrete SQL lock acquisition.

## 9. Cross-scenario proof obligations

Before WP01-D can be closed, the implementation packet must provide:

1. **Complete writer inventory:** every lock, transaction-opening helper, row mutation and caller for F/P/C/Q/B/G/T/R/E, including legacy paths and account deletion.
2. **Concrete resource map:** table, primary/unique key, SQL statement, lock mode, isolation assumptions, CAS predicate and transaction boundary for every logical resource.
3. **Wait-for graph from source:** each edge tied to a specific function and statement; mark conditional edges and show whether paths can overlap.
4. **Cycle proof:** for every candidate cycle, either show a common enforced acquisition order or prove at least one edge cannot coexist.
5. **Composition proof:** all capabilities in one operation share one physical connection/session and one transaction; no nested UoW or hidden commit.
6. **Dispatch proof:** fence and authorization checks plus ExternalOperation marker commit atomically before network I/O; canonical lease/fencing prevents duplicate effects.
7. **Recovery proof:** provider uncertainty is represented as UNKNOWN/NEEDS_REVIEW and never blindly retried.
8. **Schema proof:** uniqueness, indexes, foreign keys and row-version/CAS constraints enforce the invariants under concurrent sessions.
9. **Concurrency evidence:** two-session race/deadlock tests for the five scenarios, plus backend parity tests where both SQLite and Postgres are supported.
10. **Owner gates:** G34, O203-06, legal/retention, provider semantics and exact source/test/schema/DB permissions are resolved independently.

## 10. WP01-D disposition and next step

G287 completes the **documentation-level conditional wait-for register** for the five requested competing paths. It does **not** close WP01-D, prove global deadlock freedom, or authorize implementation.

Recommended next documentation-only step: produce G288 as a source-to-edge traceability matrix. For every candidate edge in Sections 3–7, map the exact current function/call site and blob SHA, or explicitly mark it as a hypothetical target edge where current source does not prove it. Refresh fingerprints before making any claim that a previously audited source file is unchanged.

No Python source, tests, compilation, schema, database/Neon, Actions, provider, production, deployment, merge or PR workflow action is authorized by this document.
