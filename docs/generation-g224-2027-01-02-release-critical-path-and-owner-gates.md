# G224 — 2027-01-02 release critical path and owner-gate register

**Status:** integrated planning and evidence review; no implementation or runtime execution  
**Branch:** `integration/final-diagnostic-polling-postgres-2026-12-21`  
**Planning date:** 2026-12-24  
**Target:** commercial launch decision by 2027-01-02

## 1. Schedule reality

There are nine calendar days from 2026-12-24 to the target date. The date remains a planning target, not a verified release commitment. Current work is not at final acceptance: static architecture and source maps exist, but key runtime, DB, legal, payment, AI and reminder gates remain open.

The target is achievable only if owner decisions and narrowly scoped permissions arrive early, test infrastructure is confirmed without touching production, and no new P0 defect or legal/provider blocker appears. A date must not override safety, legal or payment gates. If a mandatory gate remains open on 2027-01-02, the correct result is a launch hold rather than accepting real payments on an unverified system.

## 2. Critical path — dependency order

| Sequence | Workstream | Required outcome | Current evidence/status | Gate |
|---|---|---|---|---|
| CP-0 | Current caller inventory | Exact source hashes, current direct-call manifest, refreshed G54/G132 | G221–G223: hash drift confirmed; AST validation not run | Exact read-only validator permission / execution |
| CP-1 | Owner/legal decisions | G34-O1..O5, D-01/02/04/05/06/08/09/10, O-113-01..10, detailed O203-06 | Still open as recorded in G173/G203/G218 | Owner and qualified legal/provider decisions |
| CP-2 | Shared transaction/fence | One proven user authorization boundary, lock order, TransactionManager and concrete adapters | Protocols/design only; no full runtime adapter | Exact source/schema/test scope approval |
| CP-3 | AI lifecycle | Invocation marker, provider outcome classification, accounting separation, revoke/close safety, answer delivery | Static gaps in G199/G200/G213/G214 | AI policy + exact source/test/schema permission |
| CP-4 | Payment + close | Durable Telegram operation evidence, cancellation/refund recovery, payment/close race protection | P0 contracts exist; concrete persistence/adapters and runtime proof absent | Payment/provider semantics + exact source/schema/test approval |
| CP-5 | Reminder lifecycle | Durable occurrence identity/lease, authorization fence, UNKNOWN reconciliation | Current worker sends then independently advances schedule | Reminder policy + exact source/schema/test approval |
| CP-6 | Product/diagnostic lifecycle | Product writes carry immutable context and serialize with close; preserve agreed product scope | Static maps and Protocols; runtime adapters absent | Exact source/test/schema scope approval |
| CP-7 | Acceptance | Isolated unit + SQLite/Postgres integration + concurrency/failure injection + security/privacy checks | Seven P0 in-memory tests previously passed; G181 focused tests not run; payment/runtime tests not complete | Test DB identity and explicit execution permissions |
| CP-8 | Release review | Evidence ledger complete, rollback/recovery/support/operator readiness, production approval | Not ready | Separate explicit production/deployment approval |

## 3. P0 blockers that cannot be hidden by documentation

### 3.1 Legal/operator and retention
- D-10: seller/operator, jurisdiction, consumer/refund, support and tax model.
- O-113-01..10: field-level purposes, legal bases, retention triggers/durations, deletion exceptions and evidence policy.
- D-01/D-02/D-09: independent deletion ledger provider/region, key custody/rotation/recovery, backup restore and tombstone replay.
- D-03 Model C is approved as a design direction only; it does not approve legal wording, retention, schema or implementation.

### 3.2 Payment integrity
- D-04 and verified Telegram semantics for exact transaction/refund evidence and recurring-chain identity.
- Concrete ExternalOperation persistence and trusted evidence/proof issuers.
- Payment/close serialization, delayed paid-event handling and recovery of uncertain Telegram effects.
- No live paid acceptance until end-to-end payment reconciliation and failure-injection gates pass.

### 3.3 AI and reminders
- Detailed O203-06 quota semantics remain unselected; do not silently change current UTC calendar-month behavior.
- Exact-value AI provider payload vs anonymized-indicator consent wording must be resolved.
- Provider timeout/definitive rejection and billing evidence policy.
- Durable invocation and answer-delivery state; AI revoke/close must suppress delivery without deleting unresolved billable evidence.
- Reminder send outcome ambiguity and retry policy require durable occurrence identity and no blind resend.

### 3.4 Technical acceptance
- Global lock order remains a candidate, not proven.
- Concrete adapters/TransactionManager are not fully wired into runtime.
- G181 lock-order regression test has been authored but not executed.
- G203 P0 cross-context remediation is not implemented.
- PostgreSQL two-session concurrency proof, SQLite parity and failure-injection evidence are absent.

## 4. Owner decision and permission queue

This list is intentionally not a new approval request. It prevents broad «Продолжай» from being mistaken for specific technical or legal authorization.

| Gate | Owner action needed | What it unlocks |
|---|---|---|
| G34-O1..O5 | Explicit decision on lifecycle state vocabulary, retry, immutable procedure graph, notification worker and legacy APPLIED quarantine | Lifecycle source/schema design |
| D-01 / D-02 / D-09 | Choose deletion-ledger provider/region, key custody/rotation, restore/replay ownership | Durable deletion evidence and migration |
| D-04 | Confirm exact payment/refund/recurring evidence rules | Payment verifier and recovery |
| D-05 / D-06 | Confirm AI and reminder ambiguous-outcome policy | AI/reminder durable lifecycle |
| D-08 | Confirm disposable test DB identity/region/branch/role and permitted operations | DB integration/concurrency tests |
| D-10 / O-113 | Qualified legal/tax review and retention decisions | Production notices, retention schema and account-close policy |
| O203-06 | Select quota unit and period, including treatment of definitive rejection, ambiguous call, completed answer and undelivered answer | AI quota implementation |
| WP-01..WP-07 | Exact file/API/schema/test scopes per work package | Source and test implementation |
| Release | Separate production/deployment approval after all gates | Production activation |

Previously approved architecture choices remain design-only: G148 Option A, O150-01..08, O203-01..06 at the architectural level, D-03 Model C, A2 and B3. The detailed O203-06 quota policy is still open; do not infer a choice from the broad approval.

## 5. Execution strategy for the remaining calendar

1. **Now — inventory closure:** finish G223/G54/G132 current-source evidence and complete bounded callsite gaps. No code change.
2. **Immediately after exact permission:** run the pure AST validator on a clean exact-commit snapshot only; capture full output and verify source hashes. This is separate from tests/compile/Actions.
3. **Parallel owner track:** resolve legal/operator, retention, provider semantics, quota and test-DB identity. Technical design must not invent these decisions.
4. **Implementation track after scoped approvals:** prioritize the shared fence/transaction foundation, then AI/payment/reminder/product verticals in dependency order. Do not start a vertical on a fake adapter or claim completion while only Protocols exist.
5. **Acceptance track:** run approved isolated tests, then named disposable SQLite/PostgreSQL integration tests, then concurrency/failure injection. Preserve results and fix failures only under the relevant scope.
6. **Release track:** no production payment acceptance or deployment until evidence ledger, operator/legal readiness, rollback/recovery and explicit release approval are complete.

Parallel work is useful only where dependencies permit it. The user should not be interrupted for routine status; ask only for a decision or authorization that actually blocks the next operation.

## 6. Date-based decision rule

- **2026-12-26:** if owner/legal/test-DB decisions and implementation permissions are still unavailable, reforecast the target; do not compress mandatory tests.
- **2026-12-29:** require P0 implementation and core isolated/integration evidence to be materially complete before beginning final release verification.
- **2027-01-01:** Actions quota is expected to reset according to the existing account/project note; do not assume it has reset until verified and separately authorized.
- **2027-01-02:** launch only if all mandatory gates are evidenced and production approval is explicit. Otherwise report a precise hold list and safest next date.

These are planning checkpoints, not claims that the relevant operations have been performed.

## 7. Current honest readiness statement

**Status: NOT READY FOR COMMERCIAL PRODUCTION.**

This does not mean the product has no working features. It means the present evidence does not yet establish complete payment, AI, reminder, privacy-close, database-concurrency and legal/operator readiness. The seven isolated P0 in-memory tests previously passed, but they do not substitute for the missing DB/runtime acceptance.

No source, tests, schema, migration, database/Neon, provider API, Telegram API, compile, Actions, production, deployment, merge or PR workflow was changed or run for this packet.
