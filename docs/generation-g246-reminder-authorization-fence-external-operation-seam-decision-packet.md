# G246 — Reminder Authorization Fence and ExternalOperation Seam Decision Packet

Date: 2026-12-24  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Type: documentation-only architecture decision packet.

## 1. Decision required

G245 found that the existing ReminderQueueRepository and ExternalOperation contracts cannot yet be safely composed for a reminder send. The missing seam is the ordering and transaction boundary between:
- per-user UserAuthorizationFence;
- G34 generation/close context;
- generic ExternalOperation claim and RUNNING marker;
- reminder occurrence lease and schedule revision;
- consent, subscription, user reminder settings and task state.

G203-O203-01 approved the conceptual per-user fence as the first serialization point, but did not settle whether its durable home is a separate per-user record or a field on the G34 lifecycle/generation record. O203-05 approved the proposed lock hierarchy only conditionally; the global proof remains open.

This packet presents the exact alternatives. No option is selected on the owner's behalf.

## 2. Current source facts

Exact fingerprints:
- external_operation.py: d7afd92a65e29467398a275a87151cdcceb94f18
- external_operation_repository.py: 867adee80fe546f68f925e91ed4a977c47937eb0
- external_operation_coordinator.py: faa62ff875b5e3e972dd9346408c81e161e06ba3
- transaction_uow.py: 17bc1a32b33e597d9d50897866a68a82e83bed50
- generation_models.py: d81ae490e2e7f8b9386bd45042cf7b33520f96e4
- reminder_repository.py: f32e4bdf562262ff705390bd94c5e53ce21717ab

Observed contracts:
1. ExternalOperationDomain contains PRODUCT, PAYMENT and OPERATIONAL.
2. A scoped OPERATIONAL envelope requires user_id and generation_id together. It cannot represent a user-scoped operation with no generation context.
3. ExternalOperationCoordinator._lock_scope requires UserDataContext for scoped OPERATIONAL and calls uow.lock_product_context(context).
4. ExternalOperationUnitOfWork exposes lock_product_context and lock_payment_scope; it has no lock_user_authorization_fence method.
5. The TransactionManager Protocol exposes payment_unit_of_work and readiness_unit_of_work; no concrete operational/reminder UoW is wired into the runtime.
6. UserDataContext contains user_id, generation_id, generation_no, consent_version and captured_at; it has no authorization_generation/fence_version field.
7. ReminderOccurrence and ReminderDeliveryAuthorization require UserDataContext. ReminderDeliveryAuthorization has an integer fence_version, but no current durable fence repository/transaction is connected to it.
8. The active commercial.py reminder worker still uses legacy get_due → checks → Telegram send → advance calls; it does not call ReminderQueueRepository or ExternalOperationCoordinator.

## 3. Why the seam matters

If the reminder operation first locks the generation context and only afterwards checks/locks the user authorization fence, it violates O203-05's candidate order and can race with revoke/close.

If a separate authorization fence is checked in one transaction and ExternalOperation RUNNING is written in another without a version/CAS handoff, a revoke or close can commit between them. The worker could then dispatch using stale authorization.

If a generic ExternalOperation operation lease and a reminder-specific lease are independent, their acquisition order can create a second lock-order cycle and two competing notions of ownership.

The target must have one clear linearization point:
- verify the current user authorization generation and lifecycle/consent conditions;
- verify exact reminder occurrence revision and lease;
- durably mark the generic ExternalOperation RUNNING (invocation may begin);
- commit;
- only then call Telegram outside the transaction.

The exact same transaction should bind the fence version, occurrence revision and operation identity, or use a rigorously specified durable CAS handoff that proves an intervening revoke/close invalidates dispatch.

## 4. Architecture alternatives

### Option A — Separate per-user UserAuthorizationFence record (recommended)

**Shape**
- A separate durable per-user fence record owns the monotonically increasing authorization version and close/revoke dispatch-block state.
- A purpose-scoped operational UoW exposes an explicit first operation such as lock_user_authorization_fence(user_id).
- The UoW then locks/validates G34 generation context if required, and then the canonical ExternalOperation lease/record and reminder/task rows.
- Reminder occurrence is a domain identity/revision correlated with the one generic ExternalOperation; no second external-operation journal.
- The same UoW commits authorization evidence and ExternalOperation RUNNING before Telegram I/O.

**Advantages**
- One user-wide serialization point across AI, payment, product, reminder and close flows.
- Fence is independent of whether a product generation row already exists.
- Keeps the G34 lifecycle state machine distinct from authorization epoch.
- Makes O203-04's send boundary explicit.

**Costs/risks**
- Requires a new durable per-user record, schema/migration, backfill/bootstrap policy and cross-backend CAS.
- Every mutating/authorizing path must acquire it first; partial adoption is unsafe.
- Need a safe initialization rule for existing users and no-generation legacy users.
- Physical schema and retention depend on D-01/D-02/D-08/D-09/O-113 and exact owner decisions.

**Required order**
1. user authorization fence;
2. G34 lifecycle row only where the operation participates in close/revoke;
3. one canonical domain/external-operation lease;
4. reminder settings/task/reminder schedule rows;
5. audit/outbox.

This remains a candidate until G215 proof.

### Option B — Store authorization fence fields on the G34 generation/lifecycle record

**Shape**
- The G34 generation row carries the monotonic authorization version and send/dispatch block state.
- Reminder authorization first locks the exact generation row, validates it is ACTIVE and not closing, then claims/finalizes the ExternalOperation and reminder occurrence.
- Revoke/account close increments or changes the same row atomically with its lifecycle transition.

**Advantages**
- Fewer durable tables and potentially one row for lifecycle and authorization transitions.
- Generation-scoped ReminderOccurrence already carries UserDataContext.
- Close and reminder send can serialize on the same row if all callers use it.

**Costs/risks**
- Every user-scoped operation must have a valid generation context, including users or legacy rows not yet migrated.
- Payment UoW currently explicitly avoids generation locks; this conflicts with making the generation row the universal first fence unless the UoW contract and payment/close handoff are redesigned.
- AI, consent, reminder and payment paths all need compatible generation binding.
- A G34 lifecycle proposal is still pending G34-O1..O5 and cannot be treated as an implemented state machine.
- Generation deletion/rotation semantics must not reset or reuse authorization versions.

**Required order**
1. exact generation/fence row;
2. one domain/external-operation lease;
3. reminder settings/task/reminder rows;
4. audit/outbox.

This option is viable only if the owner accepts the G34 row as the universal user fence and the Payment UoW conflict is resolved explicitly.

### Option C — Durable staged CAS handoff (fallback if one composed UoW is impossible)

**Shape**
- Phase 1 claims the occurrence and records a fence version plus generation/context snapshot.
- Phase 2, immediately before dispatch, performs a short transaction that compares the current fence version and occurrence lease/revision, then writes ExternalOperation RUNNING.
- Telegram is called only after phase 2 commits.
- A revoke/close that commits between phases increments the fence version, causing phase 2 to fail.
- After RUNNING commits, later revoke/close preserves the in-flight evidence and blocks subsequent occurrences.

**Advantages**
- Avoids a large cross-context UoW and can use durable handoffs.
- Each transaction is short; no network I/O under locks.
- Can preserve explicit phase evidence for crash recovery.

**Costs/risks**
- Requires the fence version to be durable and incremented by every invalidating writer.
- The second transaction must compare all exact identity/revision/lease fields; checking only a stale in-memory context is unsafe.
- If the ExternalOperation RUNNING marker cannot be committed atomically with the final fence CAS, the race remains.
- More intermediate states and recovery logic than Option A.

**Required order**
- Every phase acquires the fence before any domain lease.
- The dispatch-marker phase must CAS the exact fence version and occurrence revision in the same commit that marks the ExternalOperation RUNNING.
- A changed fence version means CANCELLED/SUPERSEDED; no Telegram call.

Option C is not permission to split authorization and invocation marker into unrelated commits.

## 5. Comparison

| Criterion | Option A: separate fence record | Option B: G34 row | Option C: staged CAS |
|---|---|---|---|
| User-wide fence independent of generation | Strong | No | Strong if separate fence is used |
| Fits current UserDataContext | Requires binding | Natural | Requires binding |
| Resolves payment UoW no-generation-lock conflict | Potentially, with explicit fence capability | No, conflict must be redesigned | Potentially, via CAS phases |
| Number of durable records | Adds fence record | Reuses lifecycle row | Adds fence plus phase/operation records |
| Atomic dispatch authorization | Same UoW target | Same UoW target | CAS marker transaction |
| Recovery complexity | Medium | Medium | Higher |
| Cross-context adoption cost | High but explicit | Very high | High |
| Recommendation | Preferred | Conditional alternative | Fallback only |

## 6. Recommended owner decision wording

**O246-01 — Durable home of UserAuthorizationFence**

Recommended: approve Option A, a separate per-user durable fence record, with a monotonic authorization version and a dispatch-block state. G34 remains a separate lifecycle state machine. The fence record is the first serialization point for all user-scoped authorizing/mutating work. Do not copy all lifecycle states into the fence.

**O246-02 — ExternalOperation ownership**

Recommended: one generic ExternalOperation record owns the Telegram provider effect, claim/fencing, RUNNING marker, terminal outcome and audit evidence. ReminderOccurrence owns schedule identity/revision and references the operation. Do not create a second reminder-only provider-operation journal.

**O246-03 — Lease ownership**

Recommended: one canonical lease/fencing authority for the provider effect. If ReminderQueueRepository retains a domain claim, it must either be the same lease as ExternalOperation or be acquired in a proven fixed order with no possibility of split ownership.

**O246-04 — Authorization and RUNNING atomicity**

Recommended: fence version check, current consent/entitlement/opt-in/task validation, exact occurrence revision check and ExternalOperation RUNNING marker must commit atomically. Telegram send begins only after commit.

**O246-05 — G34 close precedence**

Recommended: close/revoke transition that commits before the dispatch marker prevents the send. If the dispatch marker commits first, the in-flight operation is preserved as potentially accepted and must be reconciled; future occurrences are blocked by the newer fence version/close state.

These are recommendations only. No O246 decision is approved by the existing O203 approvals.

## 7. Dependencies and blockers

- G34-O1..O5 remain pending. G34's procedure states, retry semantics, notification worker and legacy APPLIED quarantine must be approved before lifecycle integration.
- D-06 is the direct reminder timeout/revoke policy gate.
- D-08 gates isolated database testing.
- D-01/D-02/D-09 and O-113 affect provider/region, HMAC/integrity key custody, backup/recovery and evidence retention.
- D-10 blocks production legal/operator model.
- O-113-01..10 remain pending qualified legal review; no retention duration is invented.
- G215 global lock order remains unproven.
- The concrete SQLite/PostgreSQL TransactionManager and ExternalOperation adapters do not exist in the reviewed runtime.
- The reminder worker has not been migrated from legacy flow.

## 8. Exact future implementation boundaries

After owner decision and separate permissions, work should be split:

1. Pure contracts: UserAuthorizationFence DTO/protocol and reminder occurrence/revision conformance. No schema.
2. Generic UoW: purpose-scoped operational capability exposing fence-first locking; preserve Payment UoW isolation.
3. ExternalOperation integration: one generic provider effect identity/lease/RUNNING marker/receipt.
4. Persistence: additive SQLite/PostgreSQL fence, occurrence and operation adapter schema/migrations, only after DB permission.
5. Runtime: replace legacy reminder worker after repository/worker tests and explicit source approval.
6. Tests: isolated pure, SQLite, PostgreSQL, two-worker and failure-injection suites, each separately authorized.

No source-file list or migration is approved by this packet. Exact files must be named after the chosen option and after the global lock-order proof.

## 9. Non-actions

G246 is documentation-only:
- no source or test files changed or authored;
- no tests or compile run;
- no schema/migration/database/Neon operation;
- no Telegram/provider call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge or PR workflow operation.

## 10. Next safe step

G247 should convert O246-01..05 into a concise owner response sheet and a source-backed dependency crosswalk. After the owner decides the durable fence home, the next step is to request the exact source/test/schema permissions. Do not implement Option A/B/C by inference from «Продолжай».
