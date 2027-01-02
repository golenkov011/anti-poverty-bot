# G262 — Integrated Fence-First Implementation Backlog and Release Gate Plan

Date: 2026-12-24
Branch: integration/final-diagnostic-polling-postgres-2026-12-21
Type: documentation-only integrated backlog; no implementation authorization.

## 1. Purpose

G262 consolidates G258-G261 into one dependency-ordered backlog. It is intended to prevent duplicate audits, keep independent workstreams parallel where safe, and expose the exact points at which owner decisions or separate implementation permissions are required.

The 2027-01-02 commercial launch target remains the project objective. It is not a reason to bypass payment, privacy, security, migration, concurrency or legal gates.

## 2. Current baseline and blockers

### Completed as documentation/static review
- O246-01..05 approved architecture recorded in G248/G249.
- Fence-first contract and ReminderOccurrence delta specified in G251.
- Transaction/persistence/migration dependency design specified in G252.
- G258 reconciles G34, fence and ExternalOperation contracts and marks the earlier G170 payment-first candidate order as superseded.
- G259 maps current runtime writers, readers and provider dispatchers to fence requirements.
- G260 maps transaction capabilities and identifies legacy nested-transaction boundaries.
- G261 records current local atomicity and cross-context split-transaction gaps.

### Existing source/test state that must be preserved
- P0 generic ExternalOperation model/repository/coordinator/UoW/readiness contracts were implemented under their earlier exact approval; seven isolated contract test files passed 64 tests in the previously authorized local run. This does not prove SQL adapters, PostgreSQL concurrency or runtime wiring.
- G181 AI reconciliation lock-order source fix and focused regression test were authored under exact approval; those focused tests were explicitly not run.
- Payment event finalization, invoice uncertainty handling and other exact payment patches exist under earlier approvals; their full payment/runtime acceptance is not established by this document.
- No concrete persistent SQLite/PostgreSQL ExternalOperation adapter or shared operational TransactionManager is wired into the runtime.
- No concrete UserAuthorizationFence persistence/runtime integration exists in the reviewed source surface.
- Reminder worker remains the legacy read-check-send-advance implementation without durable occurrence/ExternalOperation integration.
- G34 lifecycle coordinator/adapters/ledger/checkpoint runtime are not implemented.
- Current callsite manifest has a stale commercial.py fingerprint; AST validation against the exact working branch has not been executed.
- Global lock order remains NOT PROVEN.

## 3. Owner decisions and external gates

These are not implementation tasks and must not be silently decided by engineering work.

| Gate | Status | Blocks |
|---|---|---|
| G34-O1..O5 | OPEN | Lifecycle state model, retry, immutable procedure graphs, notification worker and legacy APPLIED quarantine |
| D-01 | OPEN | Provider/storage region and data-residency selection |
| D-02 | OPEN | HMAC/integrity key custody, rotation and operational recovery |
| D-03 | Model C approved; notice/retention details OPEN | Consent evidence text and retention |
| D-04 | OPEN | Payment evidence, unknown charge and entitlement retention |
| D-05 | OPEN | AI in-flight cost/timeout/revoke evidence and retention |
| D-06 | OPEN | Reminder revoke/timeout/UNKNOWN policy |
| D-07 | A2 direction approved; mapping detail OPEN | Legacy operation migration/quarantine |
| D-08 | OPEN | Isolated test DB identity and permissions |
| D-09 | OPEN | Backup/restore, deletion-ledger replay and recovery proof |
| D-10 | OPEN | Legal/tax/consumer/operator model |
| O-113-01..10 | OPEN | Qualified legal review of evidence/retention and related obligations |
| R241-D01..D07 | OPEN | Reminder timezone/display/overdue/worker product behavior |
| O203-06 detailed quota policy | OPEN | AI per-user quota semantics and separation from global project budget |

O246 approval does not close any row above.

## 4. Dependency-ordered work packages

### WP-00 — Baseline and callsite closure
Purpose: establish a trustworthy current-source map before changing transaction boundaries.

Tasks:
1. Re-fetch exact branch commit and source fingerprints immediately before implementation.
2. Execute the read-only AST caller validator only after its exact local checkout and execution path are authorized/available.
3. If validator output differs, stop. Do not regenerate manifest/G54/G132 without separate approval.
4. Close the remaining bounded callsite gaps for diagnostic snapshot writers, legacy quota APIs, product/reminder routes and any dynamic dispatch.
5. Produce one resource graph including SQL rows, advisory locks, payment mutexes, unique-index conflicts, UoW boundaries and provider effects.

Exit criteria:
- source fingerprint recorded;
- manifest current-source status known;
- each writer and provider dispatcher has an owning capability;
- no unclassified lock resource in the target slices.

Permission: static review only under current scope; validator execution/manifest regeneration remain separate gates.

### WP-01 — Owner contract closure
Purpose: freeze semantics before source/schema changes.

Tasks:
1. Obtain explicit owner decisions G34-O1..O5.
2. Resolve D-06 reminder revoke/timeout/UNKNOWN behavior.
3. Resolve the product-facing R241 choices needed by reminder schedule projection.
4. Resolve detailed O203-06 quota semantics without changing current UTC calendar-month behavior by inference.
5. Obtain qualified legal decisions for applicable O-113 and D-01/D-02/D-04/D-05/D-09/D-10 matters.

Exit criteria:
- lifecycle state/step vocabulary and graph fixed;
- evidence and retention purpose approved;
- reminder user-visible behavior fixed;
- AI quota policy fixed.

Permission: owner/legal decisions only; no source or schema permission follows automatically.

### WP-02 — Fence and transaction contract
Purpose: make the first serialization point enforceable by APIs, not caller convention.

Tasks:
1. Freeze exact UserAuthorizationFence DTO/repository contract from G251.
2. Freeze the narrow purpose-scoped operational UoW design from G252/G260.
3. Define atomic close initiation: fence block/version + G34 operation + generation ACTIVE→CLOSING in one commit.
4. Define explicit fence-first composition for Payment without hidden product-generation lock.
5. Define AI accounting composition preserving request → confirmation → usage order.
6. Define reminder dispatch composition binding fence, task/occurrence revision and ExternalOperation RUNNING.
7. Define outcome/reconciliation capability that can settle already-RUNNING effects after revoke/close without authorizing new dispatch.

Exit criteria:
- exact capability/method contract;
- one connection/one transaction boundary;
- no nested legacy helper;
- lock order candidate mapped to every affected writer.

Permission: separate exact source approval required before any code edit.

### WP-03 — Persistent transaction foundation
Purpose: implement storage only after legal/schema gates.

Tasks:
1. Add additive SQLite/PostgreSQL fence persistence and race-safe bootstrap.
2. Add/complete generic ExternalOperation persistent adapters, aliases, audit and evidence transitions.
3. Add a single transaction manager with explicit begin/commit/rollback/close and purpose-scoped capabilities.
4. Preserve payment-only isolation while enabling explicit fence-first composition.
5. Add migration version/readiness and operator-controlled migration path.
6. Define rollback that never resets authorization_version or loses RUNNING/UNKNOWN evidence.

Exit criteria:
- exact DDL parity and uniqueness constraints;
- read-only readiness;
- SQLite/PostgreSQL parity;
- backup/restore and rollback evidence;
- no schema mutation at ordinary startup unless separately approved.

Permission: separate schema/DDL/migration/DB approval plus exact source approval.

### WP-04 — Payment and account-close vertical slice
Purpose: eliminate the payment/account-close race and make cancellation/refund recoverable.

Tasks:
1. Convert payment mutation methods to connection-accepting repository operations.
2. Integrate fence-first payment intent/checkout/activation authorization.
3. Route subscription cancellation through one canonical ExternalOperation identity.
4. Route refund through a separate ExternalOperation correlated by workflow_id.
5. Integrate G34 account-delete cancellation step by opaque operation reference.
6. Make delayed payment after close evidence/review rather than automatic entitlement where the approved close precedence requires it.
7. Preserve paid-through entitlement and exact charge/chain semantics.

Exit criteria:
- no provider call before durable RUNNING;
- exact payment/chain synchronization and operation outcome atomic where required;
- UNKNOWN/reconciliation tests;
- account-close/payment two-session race evidence.

Permission: exact payment/G34 source list, schema, tests, provider/Telegram and isolated DB approvals separately.

### WP-05 — AI authorization/accounting vertical slice
Purpose: prevent post-revoke dispatch and preserve billable in-flight evidence.

Tasks:
1. Couple AI consent grant/revoke to fence version.
2. Couple request reservation to fence and AI accounting transaction.
3. Add durable invocation-start marker before AI provider call.
4. Keep provider call outside transaction.
5. Preserve minimal request/accounting evidence across revoke/delete until approved resolution.
6. Separate provider settlement from answer delivery; re-check current authorization before delivering answer.
7. Separate project-owned global budget accounting from deletable per-user rows only after owner/legal decision.

Exit criteria:
- revoke-before-marker prevents call;
- marker-before-revoke preserves evidence and suppresses unauthorized answer delivery;
- lock-order and deletion concurrency tests;
- provider timeout/crash recovery;
- quota semantics and budget accounting match approved policy.

Permission: exact AI source/test/schema and provider test permissions separately.

### WP-06 — Reminder occurrence vertical slice
Purpose: replace ambiguous legacy reminder sends with durable, fenced delivery.

Tasks:
1. Add schedule_revision and stable ReminderOccurrence projection.
2. Map legacy daily/task reminders in read-only shadow mode.
3. Bind occurrence to one generic ExternalOperation.
4. Implement one canonical lease/fencing authority.
5. Commit fence/consent/entitlement/opt-in/task/occurrence checks and RUNNING marker atomically.
6. Send Telegram only after commit.
7. Persist receipt/UNKNOWN and schedule revision CAS.
8. Replace legacy worker only after proving one active dispatcher and rollback behavior.

Exit criteria:
- no duplicate multi-worker send;
- no stale task/revision send;
- ambiguous result never blindly resent;
- no schedule overwrite after concurrent reschedule;
- approved timezone/overdue behavior;
- SQLite/PostgreSQL and crash/restart evidence.

Permission: exact reminder source/test/schema and Telegram/isolated DB permissions separately.

### WP-07 — Product and diagnostic lifecycle integration
Purpose: preserve current local atomicity while making all product writes close-aware.

Tasks:
1. Bind diagnostic progress and finalization to immutable UserDataContext/fence.
2. Bind plan/task/expense writes to the same user authorization boundary.
3. Preserve atomic task/reminder updates and carry-forward uniqueness.
4. Reject writes to closing/closed contexts.
5. Integrate product cleanup with G34 generation-scoped checkpoints only after ledger receipt.

Exit criteria:
- stale generation writes rejected;
- no task/reminder writer bypasses fence;
- carry-forward concurrency and no-orphan reminder proof;
- product cleanup postconditions verified.

Permission: exact product source/test/schema scope separately.

### WP-08 — Release verification and cutover
Tasks:
1. Run pure unit and SQLite suites.
2. Run isolated PostgreSQL integration and independent-session concurrency tests.
3. Run failure injection at every durable marker, provider timeout and local outcome commit.
4. Run privacy/delete/payment/AI/reminder cross-context race tests.
5. Verify backup/restore and migration rollback.
6. Verify one active worker/dispatcher and legacy path disabled before new dispatcher activation.
7. Capture operational metrics and reconciliation runbooks.
8. Obtain separate production/deployment approval.

Exit criteria:
- all mandatory acceptance tests pass;
- no unresolved critical/high blocker;
- legal, payment, privacy and security gates closed;
- production rollout and rollback documented and approved.

No production readiness claim is allowed before this gate.

## 5. Critical path and safe parallelism

Critical dependency chain:
WP-00 baseline → WP-01 owner contracts → WP-02 transaction contract → WP-03 persistent foundation → WP-04/WP-05/WP-06/WP-07 vertical integrations → WP-08 release verification.

Safe parallelism after WP-02 contract freeze:
- payment, AI, reminder and product adapter work may proceed as separate verticals;
- each vertical shares the same fence/UoW contract and must not invent its own lease or provider journal;
- G34 close handoff is cross-cutting and must be integrated with payment and product cleanup;
- tests may be authored in parallel only after exact test-authoring permission; execution is a separate permission.

Unsafe parallelism:
- implementing adapters before final transaction/lock contract;
- changing schema before retention/provider region/key decisions;
- running legacy and new reminder workers concurrently;
- implementing account deletion without G34 close and ExternalOperation handoff;
- deleting AI evidence before accounting handoff is proven;
- merging or deploying partial verticals as if the full system were ready.

## 6. Permission register

Current permissions remain:
- documentation/static analysis: allowed within existing project boundaries;
- prior exact P0 and G181 source/test scopes: only those previously approved and already used;
- current new UserAuthorizationFence/G34/operational-UoW/adapter/worker work: NOT APPROVED;
- new tests: NOT APPROVED unless an exact test-authoring request is separately approved;
- test execution/compile: NOT APPROVED unless separately approved;
- schema/DDL/migrations/DB/Neon: NOT APPROVED;
- Telegram/provider calls: NOT APPROVED;
- GitHub Actions: do not run before 2027-01-01 absent separate explicit permission;
- production/restart/deploy/merge/PR workflow: NOT APPROVED.

## 7. Release-date risk statement

As of this documentation snapshot, the 2027-01-02 launch target is at risk because critical shared transaction persistence, G34 lifecycle, payment handoff, AI invocation evidence and reminder delivery recovery are not yet integrated and runtime-verified. Existing source patches and passing isolated contract tests do not close these gates.

The correct response is to parallelize only independent work after the contracts are frozen and obtain owner decisions promptly. Do not declare launch readiness by treating documentation completion as implementation or by skipping acceptance evidence.

## 8. Non-actions

G262 is documentation-only:
- no source/test files changed or authored;
- no tests or compile run;
- no schema, DDL, migration, database or Neon operation;
- no Telegram/provider API call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge, retarget, close or PR workflow operation.
