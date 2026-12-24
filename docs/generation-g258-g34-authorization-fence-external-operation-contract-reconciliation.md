# G258 — G34, UserAuthorizationFence and ExternalOperation Contract Reconciliation

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Type: documentation-only cross-context consistency audit; no implementation authorization.

## 1. Purpose and scope

G258 reconciles the approved O246 UserAuthorizationFence architecture with the still-open G34 lifecycle proposal and the generic ExternalOperation transaction seam. It focuses on the account-delete Telegram cancellation step and on the shared close/dispatch serialization boundary.

Reviewed source documents:
- G34: docs/generation-g34-lifecycle-state-machine-and-procedure-registry.md
- G170: docs/generation-g170-g34-external-operation-cross-context-transaction-contract.md
- G201: docs/generation-g201-user-authorization-fence-and-close-sequencing-protocol.md
- G203/G204: cross-context concurrency blueprint and recorded O203 owner decisions
- G248/G249: approved O246 architecture and owner-decision register
- G251/G252: proposed fence/occurrence contracts and operational UoW/migration dependencies
- G255/G256: lock-order proof obligations and G34 owner response sheet

This is a static document-to-document reconciliation. It does not inspect a live database, execute SQL, run tests, validate runtime lock behavior or change source.

## 2. Authority and decision precedence

The following decisions are approved and must be preserved:
- G148 Option A: one generic ExternalOperation mechanism owns provider effects; no separate payment-only provider journal.
- O150-01..08: approved generic identity, fingerprint, evidence, lease, transaction-capability and audit principles.
- O203-01..06: approved at architecture level. The detailed AI quota semantics under O203-06 remain open.
- O246-01..05: approved architecture. In particular, a separate per-user UserAuthorizationFence is the first serialization point; G34 remains a separate lifecycle state machine; one ExternalOperation owns each provider effect; a close/revoke committed before the invocation marker prevents dispatch; an invocation marker committed first preserves potentially in-flight evidence.

G34-O1..O5 remain OPEN. G256 contains the exact recommendations awaiting owner response. No approval is inferred from this reconciliation.

### Precedence correction for G170

G170 proposed a candidate cross-context order beginning with payment_user_locks and then the lifecycle fence. That proposal predates the explicit O246-01 approval and conflicts with the later fence-first architecture.

Therefore:
- G170 remains useful for its separation of lifecycle and provider-effect authorities, opaque operation reference, phased network boundary and evidence requirements.
- G170's payment-first candidate lock order is superseded as a normative proposal by the later approved fence-first architecture.
- This does NOT mean the final global order is now proven. G203/G215/G255 continue to mark it unproven, and the Payment UoW composition conflict remains unresolved.

## 3. Required ownership boundaries

| Concern | Canonical owner | Must not be delegated to |
|---|---|---|
| Per-user authorization version and dispatch-block state | UserAuthorizationFence | G34 aggregate or reminder occurrence |
| Revoke/account-delete procedure, immutable version, steps, ledger receipt, cleanup checkpoints and terminal lifecycle state | G34 lifecycle | ExternalOperation |
| Telegram cancellation provider identity, claim/fence, invocation marker, provider outcome and reconciliation evidence | Generic ExternalOperation | G34 step or a payment/reminder-only journal |
| Reminder schedule identity, occurrence and schedule revision | ReminderOccurrence / reminder domain | ExternalOperation provider-outcome state |
| Payment entitlement and exact subscription/chain synchronization | Payment domain/repository | G34 lifecycle aggregate |
| Lifecycle completion notification intent and delivery | G34 outbox intent plus separate notification worker | Lifecycle side-effect step retry |

A G34 step may hold an opaque ExternalOperation reference. That reference is correlation only; it is not permission to dispatch and must not copy raw Telegram charge identifiers into lifecycle records.

For account-delete auto-renew cancellation, the ExternalOperation remains PAYMENT-domain and preserves the approved PAYMENT identity/fingerprint constraints. It must not receive a G34 generation ID merely to correlate the lifecycle step.

## 4. Close initiation must participate in the authorization fence

G34 currently describes prepare_close_and_create_intent as one transaction that inserts the lifecycle operation and changes the generation from ACTIVE to CLOSING. O246-01 adds a separate durable UserAuthorizationFence, while O246-05 makes the committed close/revoke fence the dispatch-precedence boundary.

The combined target invariant is therefore:

1. Acquire the per-user UserAuthorizationFence as the first serialization resource.
2. Validate the expected fence version and current authorization state.
3. For close initiation, atomically persist the new monotonic fence version / dispatch-block state and the G34 close-intent plus generation ACTIVE-to-CLOSING transition.
4. Commit those changes together.
5. Only after commit may later dispatch transactions observe the new closed/blocked authorization state.

A generation CLOSING row alone is not a substitute for the separately approved UserAuthorizationFence. Conversely, changing the UserAuthorizationFence without the corresponding G34 close intent would leave the two authorities inconsistent. The target transaction must make the close boundary durable in both contexts.

This is a required contract consequence of O246; it is not implemented in the current runtime.

## 5. Account-delete Telegram cancellation handoff

The reconciled target sequence is:

### T1 — prepare close and provider-effect identity

In one short transaction:
- acquire UserAuthorizationFence first;
- validate expected fence version and user/lifecycle state;
- persist the close/dispatch-block transition and G34 account_delete operation/step;
- prepare-or-get the canonical ExternalOperation identity for the exact subscription auto-renew cancellation;
- store only the opaque ExternalOperation reference and expected operation type on the G34 step;
- append required local audit records;
- commit.

No Telegram call occurs in T1.

If an exact matching ExternalOperation already exists, reuse is allowed only after verifying its canonical identity, immutable fingerprint, current state and evidence. UNKNOWN/NEEDS_REVIEW blocks dispatch and lifecycle advancement.

### T2 — durable invocation authorization

Before Telegram I/O, one composed transaction must:
- acquire UserAuthorizationFence first and validate its current version/block state;
- validate the G34 operation and exact step are still eligible;
- acquire the payment-domain serialization resource in the globally approved order;
- validate exact subscription/chain identity and payment state;
- validate ExternalOperation lease token/fence and allowed state;
- persist the durable RUNNING/invocation marker and the minimum authorization evidence;
- commit.

Only after commit may the single canonical ExternalOperation gateway call Telegram.

No network request may run while database locks or transactions are held.

### T3 — outcome and exact local finalization

After Telegram returns or an outcome becomes uncertain, a new transaction must revalidate all exact identities and fences. It then:
- verifies provider evidence through the trusted verifier;
- synchronizes exact subscription/chain auto-renew state where authoritative evidence permits;
- records ExternalOperation SUCCEEDED, UNKNOWN or NEEDS_REVIEW;
- records the matching G34 step outcome only when the declared dependency is proven;
- commits payment-side and lifecycle-side finalization atomically where they share the composed UoW.

If the provider may have accepted the request but local finalization fails, preserve the unresolved operation and do not blindly retry.

### T4 — lifecycle continuation

G34 may append the deletion event only after the cancellation step is SUCCEEDED or has an explicitly approved, evidence-backed not_required_verified skip.

Cleanup remains blocked until the exact deletion-ledger receipt is verified. ExternalOperation success never means the account-delete lifecycle is complete.

## 6. Lock-order and transaction-composition conflict

The approved high-level rule is fence-first. The following candidate ordering is consistent with O246/O203 but is NOT a proven final global order:

1. UserAuthorizationFence.
2. G34 lifecycle/generation row when the transaction needs lifecycle state.
3. Exactly one domain serialization resource (for account-delete payment work: payment_user_locks; for other work: the corresponding AI, product or reminder resource).
4. Domain rows in their proven local order.
5. ExternalOperation record and identity aliases, following the approved payment-specific order where applicable.
6. Audit and outbox writes as final transactional writes.

The unresolved conflict is concrete:
- The existing P0 Payment UoW was intentionally scoped to Payment + ExternalOperation and must not silently acquire a product-generation lock.
- O246 requires UserAuthorizationFence to be first for dispatch authorization.
- G34 close initiation must atomically coordinate the fence and lifecycle transition.
- G170's cross-context account-delete handoff requires payment and lifecycle state to be synchronized, but its earlier payment-first ordering is no longer acceptable.
- Current TransactionManager definitions do not provide a concrete shared operational UoW that proves these capabilities can be composed on one connection without nested transactions or hidden locks.

Consequently, do not implement this by calling legacy commercial_storage helpers inside a new UoW: those helpers open/commit their own transactions. Do not solve it by holding a database transaction open across Telegram I/O. Do not add a hidden generation lock to the Payment-only UoW.

A dedicated, purpose-scoped operational transaction capability must be specified and separately approved. It must expose only the required fence, lifecycle, payment and ExternalOperation operations; use one connection and one commit/rollback boundary; and have an explicit resource acquisition order. Whether this is a new operational UoW or a narrowly composed transaction manager remains an implementation design choice, not decided by G258.

## 7. Static conformance matrix

| Requirement | Existing design evidence | Status |
|---|---|---|
| Separate UserAuthorizationFence from G34 | O246-01, G201, G248 | APPROVED architecture; no runtime implementation |
| Fence is first serialization resource | O203-01/05, O246-01, G248 | APPROVED principle; global lock proof OPEN |
| Close fence and G34 close intent commit together | G34 step 1 plus O246-01/05 | Required combined contract; adapter/UoW absent |
| One ExternalOperation owns Telegram effect | G148, O246-02, G170 | APPROVED architecture; persistent runtime adapter absent |
| Durable RUNNING before Telegram | O246-04/05, G170 phases B/C | Target invariant; not wired |
| No network inside transaction | G170, G248 | Approved design invariant; runtime verification absent |
| Exact payment synchronization shares outcome evidence | G170 phase C, payment contracts | Candidate only; composed UoW absent |
| G34 ledger receipt precedes cleanup | G34 sections 4/6, G172 | Proposed lifecycle invariant; G34 owner approval OPEN |
| UNKNOWN blocks blind retry and dependent progression | O150-04/05, O246-05, G34 | Architecture supported; concrete recovery adapter absent |
| Separate notification delivery worker | G34 section 8, G256 O4 | Owner decision OPEN; no worker contract approval |
| Global lock order proven | G215/G255 | NOT PROVEN |

## 8. Required proof obligations before implementation

The following are release-blocking proof obligations, not tasks to bypass:

- P258-01: prove every writer that changes authorization, privacy/AI consent, entitlement, task/reminder state or lifecycle close acquires UserAuthorizationFence first where required.
- P258-02: prove close initiation updates the fence and G34 close state atomically.
- P258-03: reconcile Payment UoW isolation with the account-delete cross-context transaction without hidden locks or nested commits.
- P258-04: derive a complete wait-for graph including advisory locks, row locks, unique-index conflicts, payment mutexes and ExternalOperation rows.
- P258-05: prove exact acquisition order for account-delete cancellation, user cancellation, admin cancellation, AI settlement/revoke and reminder dispatch.
- P258-06: prove that every provider call has a durable RUNNING marker committed before the call and no provider call occurs inside a transaction.
- P258-07: prove an ambiguous Telegram result remains recoverable and cannot be blindly retried.
- P258-08: prove payment entitlement and G34 progress cannot diverge after partial local failure.
- P258-09: prove SQLite and PostgreSQL have equivalent observable state transitions; SQLite serialization alone is insufficient.
- P258-10: obtain two-session PostgreSQL concurrency evidence and failure-injection evidence on an isolated approved test database.
- P258-11: confirm runtime worker/process topology and that no legacy handler can bypass the canonical gateway.
- P258-12: close relevant G34, D-04, D-08, D-09, D-10 and O-113 decisions before the associated schema, evidence-retention and production gates.

## 9. Next documentation-only sequence

Within existing permissions:
1. Build G259: a complete writer-to-fence coverage matrix for AI, payment, close/revoke, task/product and reminder routes, separating writers, readers and provider dispatchers.
2. Build G260: an operational UoW capability matrix showing which operations must share a transaction and which legacy helpers cannot be nested.
3. Update the lock-order proof ledger only after every writer and SQL resource is accounted for.
4. Prepare a narrow owner packet only if an unresolved architecture choice cannot be settled by the already-approved decisions.

No source or test edits are implied by this sequence.

## 10. Explicit non-actions and permission boundary

G258 is documentation-only:
- no source or test files changed or authored;
- no tests or compile run;
- no schema, DDL, migration, database or Neon operation;
- no Telegram/provider API call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge, retarget, close or PR workflow operation.

G34-O1..O5, D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10, O-113-01..10 and R241 reminder product decisions remain open as recorded in G249/G256. Exact source, test, schema, database and production permissions remain not granted.
