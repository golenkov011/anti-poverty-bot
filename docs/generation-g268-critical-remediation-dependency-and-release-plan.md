# G268 — Critical Remediation Plan, Dependency Order and Release Gates

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Baseline commit: 2a0322cf8af861706a466e08044125a42d35682e
Type: integrated planning document; documentation-only; no implementation authorization.

## 1. Executive conclusion

The project has substantial domain functionality and a useful body of local tests, but it is not yet supported by evidence for a safe commercial production launch. The main blocker is not a missing feature list: it is the absence of a concrete, shared persistence/authorization layer connecting payments, AI, lifecycle close, product/task changes and reminder delivery.

The target date 2027-01-02 is close. It remains a planning target, not a basis for bypassing security, payment, legal, data-retention or concurrency gates. No agreed feature is removed or silently deferred by this plan. If all gates cannot be closed by the target date, the correct outcome is to move the commercial launch date rather than accept payments on an unverified system.

## 2. Governing owner decisions

Already approved at architecture level:
- O150-01..08: canonical ExternalOperation identity, fingerprint, workflow correlation, evidence, lease/fencing, transaction-purpose constraints and bounded audit principles.
- O203-01..06: approved architecture directions, while detailed quota semantics under O203-06 remain unresolved.
- O246-01..05: separate per-user UserAuthorizationFence, one generic ExternalOperation per provider effect, one canonical lease/fencing authority, atomic authorization plus RUNNING marker before network I/O, and close/revoke precedence determined by the committed fence/marker order.
- G148 Option A: one generic ExternalOperation mechanism, no separate payment-only journal.

Still open and blocking where applicable:
- G34-O1..O5 lifecycle model decisions.
- D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10.
- O-113-01..10 legal/retention decisions.
- Detailed O203-06 quota counting and period policy.
- Reminder product choices R241-D01..D07, including fall-back DST fold, displayed task date, overdue re-enable behavior and immediate effects of interval changes.
- Provider semantics requiring authoritative evidence, including exact refund amount representation and recurring-chain identity assumptions.

Approval of architecture does not authorize source, tests, schema, database, compile, Actions, provider API, Telegram, production, deployment, merge or PR workflow changes.

## 3. Work packages and critical path

### WP-00 — Evidence baseline and caller closure
Priority: P0; prerequisite for every implementation stream.

Deliverables:
1. Freeze exact branch HEAD and source blob fingerprints for every participating file.
2. Execute the read-only AST caller validator only after the required separate permission and an exact checkout are available.
3. Reconcile validator output with G54/G132 and the current source map; do not auto-regenerate artifacts without approval.
4. Close indirect/dynamic caller questions for payment, diagnostic, AI, task, reminder and deletion writers.
5. Produce the final source-to-writer-to-transaction-to-lock resource map.

Exit criteria:
- every relevant writer has an identified runtime caller or an explicitly bounded no-caller classification;
- every SQL writer has a transaction owner and lock/resource list;
- manifest discrepancies are explained and independently reviewed;
- no unexplained source fingerprint drift.

### WP-01 — Shared authorization fence and concrete transaction manager
Priority: P0; common foundation.

Implementation direction:
1. Implement the durable per-user UserAuthorizationFence as a separate serialization resource, distinct from G34 lifecycle state.
2. Add a concrete transaction manager with one connection per unit of work, explicit begin/commit/rollback/close and no nested legacy get_db()/commit wrappers.
3. Add purpose-bound capabilities for authorization fence, lifecycle, payment, AI accounting, product/task, reminders and ExternalOperation without granting unrelated mutation rights.
4. Define and prove the global lock order from the complete resource graph. The candidate fence-first order is not yet a proven order.
5. Preserve each existing domain-local atomic transaction while moving its writes behind connection-accepting repository methods.

Exit criteria:
- SQLite and PostgreSQL adapters implement the same contract;
- rollback and injected-failure tests pass;
- PostgreSQL two-session tests show no reverse lock cycle;
- no production caller uses a Protocol-only adapter.

### WP-02 — Payment and subscription integrity
Priority: P0; user’s payment-first commercial requirement.

Sequence:
1. Integrate payment prepare/claim/RUNNING/terminal transitions with the generic ExternalOperation coordinator.
2. Keep payment_user_locks as the payment-domain serialization resource, acquired after the user authorization fence.
3. Make invoice creation, auto-renew cancellation and refund distinct provider effects with stable idempotency identities.
4. Reserve cancellation/refund operations durably before the first provider effect; keep them correlated by workflow_id.
5. Make Telegram provider calls strictly post-commit; timeout/uncertain result becomes UNKNOWN and is reconciled from authoritative evidence.
6. Ensure payment event inbox finalization cannot mark an event processed without exact committed payment, intent, entitlement and chain evidence.
7. Serialize account-close payment handling against delayed successful_payment/recovery. A close fence winning first means later paid activity is retained for review, not silently restoring entitlement.
8. Preserve paid access through its valid expiry when auto-renew is cancelled; never infer a refund or access grant from ambiguous evidence.

Exit criteria:
- all payment/refund/cancellation acceptance cases pass on SQLite and isolated PostgreSQL;
- two-session activation-vs-close and refund-vs-cancel tests pass;
- no blind retry on uncertain Telegram results;
- payment reconciliation and audit evidence remain recoverable;
- no real charge is accepted until legal/payment/provider gates are closed.

### WP-03 — AI accounting, consent and answer delivery
Priority: P0/P1; may proceed in parallel with payment adapter work after WP-01 interfaces are stable.

Sequence:
1. Put AI reservation and provider-dispatch authorization behind UserAuthorizationFence.
2. Persist a distinct invocation-start marker before the provider call; call the provider only after commit.
3. Preserve minimum evidence for an in-flight or ambiguous billable request across privacy revoke/account deletion.
4. Separate project-owned global AI budget accounting from user-deletable profile usage records.
5. Resolve O203-06 precisely: per-user quota period/counting vs global calendar-month budget; no silent change from current UTC calendar-month behavior.
6. Align AI consent language with the actual payload. Either minimize/band financial values or accurately disclose exact values; no inaccurate anonymization claim.
7. Persist answer-delivery state separately from provider completion. A Telegram delivery retry must not call the AI provider again.
8. Define revoke behavior: before invocation marker, provider call is prevented; after marker, preserve and reconcile provider operation while suppressing answer delivery when authorization is revoked.

Exit criteria:
- AI revoke-vs-marker, deletion-vs-settlement and provider-timeout cases pass in SQLite/PostgreSQL;
- project budget cannot be reduced by deleting a user profile;
- answer delivery recovery never duplicates provider spend;
- quota semantics and consent wording are owner-approved.

### WP-04 — Reminder delivery and task authorization
Priority: P1; depends on WP-01 and generic ExternalOperation persistence.

Sequence:
1. Give each reminder occurrence a stable identity and schedule revision.
2. Use one canonical lease/fencing authority; ReminderOccurrence references the same ExternalOperation that owns the Telegram provider effect.
3. In one transaction: lock UserAuthorizationFence first; check consent, subscription, opt-in and current task/revision; claim lease; write RUNNING marker; commit.
4. Send Telegram only after commit.
5. Persist delivered, definitive failure or UNKNOWN separately; no blind resend on ambiguous outcome.
6. Advance schedule only with exact occurrence/revision CAS so stale workers cannot overwrite a reschedule.
7. Prove distributed claim behavior across two workers/processes; do not assume one worker from asyncio task structure.
8. Apply owner-approved timezone, DST fold, overdue re-enable and interval-change behavior.

Exit criteria:
- no send after a prior committed revoke/close/opt-out fence;
- one occurrence has one canonical claim;
- crash/timeout recovery is evidence-based;
- task completion/reschedule and reminder dispatch races pass on PostgreSQL two-session tests;
- all reminder product semantics are approved and tested.

### WP-05 — G34 revoke/account-delete lifecycle and cross-domain handoff
Priority: P0/P1; depends on G34-O1..O5 and WP-01.

Sequence:
1. Obtain explicit owner decisions G34-O1..O5.
2. Implement versioned immutable procedure graph and step-level lifecycle state transitions.
3. Ensure close/revoke fence is committed before cleanup begins.
4. Create deletion-ledger receipt and cleanup checkpoints before destructive deletion.
5. Hand provider effects to generic ExternalOperation; lifecycle step stores opaque operation reference and does not create a second provider journal.
6. UNKNOWN provider outcomes block dependent lifecycle steps until reconciled.
7. Preserve the explicit difference: privacy revoke does not silently cancel subscription; account deletion follows the approved subscription cancellation procedure.
8. Retain only minimum payment/AI/provider evidence required by approved legal retention rules.

Exit criteria:
- restart-safe revoke and account-delete sagas;
- no cleanup before verified ledger receipt;
- no provider call before durable invocation marker;
- no CLOSED state while required steps are unresolved;
- deletion, payment and AI evidence retention matches approved policy.

### WP-06 — Product/task consistency and remaining integration
Priority: P1; preserve existing product behavior.

Sequence:
1. Move diagnostic finalization, plan rebuild, task completion, reschedule, rebalance and carry-forward to connection-accepting repositories.
2. Acquire the same user fence first for operations that race with close/revoke/reminder delivery.
3. Preserve local atomicity: task plus reminder rows, task completion plus reminder disable, reschedule plus schedule event, carry-forward successor plus reminder.
4. Apply optimistic revision checks to task mutations and reminder occurrences.
5. Verify unique-index migration and concurrent carry-forward behavior on isolated PostgreSQL.
6. Keep completed history and existing plan semantics intact.

Exit criteria:
- existing SQLite and PostgreSQL product regression tests pass;
- no orphan reminder/task rows after conflict or rollback;
- close/revoke races cannot recreate deleted product data.

## 4. Parallel execution plan

After WP-00 has frozen the exact source baseline and WP-01 API/transaction contracts are agreed:
- Stream A: WP-02 payments.
- Stream B: WP-03 AI accounting and answer delivery.
- Stream C: WP-04 reminders.
- Stream D: WP-05 G34 lifecycle and WP-06 product/task integration.

The streams may proceed in parallel only on disjoint approved files and against frozen interfaces. Shared schema, transaction-manager, authorization-fence and migration changes are serialized through one integration owner. No parallel branch may independently invent lock order, lease ownership or schema names.

## 5. Verification ladder

1. Static source and caller verification.
2. Pure model and repository contract tests.
3. SQLite adapter tests with rollback/failure injection.
4. Isolated PostgreSQL schema and two-session concurrency tests.
5. Async Telegram/provider fake harness, including timeout, crash and restart.
6. Full cross-context regression suite.
7. Legal/privacy/payment review and owner sign-off.
8. Production-readiness review, backup/restore and operational monitoring.
9. Separate owner approval for production configuration, migration, Telegram/provider actions and deployment.

A passing layer does not imply the next layer is passed. No live payment or production reminder dispatch before all relevant gates are closed.

## 6. Release gates for 2027-01-02

The target date is retained as a planning objective, not a waiver. The release is NO-GO if any of the following remains:
- unresolved G34 owner decisions or mandatory legal/retention decisions;
- no proven authorization/transaction lock order;
- no concrete SQLite/PostgreSQL adapters;
- payment ExternalOperation recovery or payment-vs-close race not verified;
- AI in-flight evidence can be deleted or answer delivery can duplicate provider spend;
- reminder UNKNOWN/recovery or authorization race remains;
- required isolated PostgreSQL tests have not passed;
- no verified backup/restore and operational recovery process;
- any required source change is unreviewed or not tested.

No functionality is removed to meet the date. If all gates cannot be closed in time, keep the bot in controlled testing and move commercial payment activation to the first safe date.

## 7. Immediate next actions

1. Close WP-00 source/caller proof, including AST validator run after separate permission.
2. Prepare a single exact owner decision packet for G34-O1..O5 and unresolved legal/provider choices, without re-asking approved decisions.
3. Prepare the WP-01 exact source-file/API/DDL/test permission packet, separated into source authoring, test authoring, compile, test execution, schema and isolated DB permissions.
4. Prepare WP-02 payment integration packet as the first commercial vertical slice.
5. Do not start implementation on a work package whose prerequisite decision or permission is still open.

## 8. Non-actions and permission boundary

G268 is planning/documentation only:
- no source or test files changed or authored;
- no AST validator, compile or tests executed;
- no schema, DDL, migration, database or Neon operation;
- no Telegram/provider API calls;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge, retarget, close or PR workflow operation.

This document creates no new implementation permission. Existing narrow approvals remain limited to their exact scopes. G34-O1..O5, D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10, O-113-01..10, R241-D01..D07 and detailed O203-06 remain open.
