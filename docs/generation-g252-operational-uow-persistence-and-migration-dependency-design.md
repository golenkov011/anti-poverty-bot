# G252 — Operational UoW, Persistence and Migration Dependency Design

Date: 2026-12-24  
Branch: integration/final-diagnostic-polling-postgres-2026-12-21  
Type: documentation-only architecture and migration dependency design.

## 1. Purpose and boundaries

G252 converts approved O246 architecture and the proposed G251 interfaces into a dependency design for:
- fence-first transaction composition;
- concrete SQLite and PostgreSQL persistence;
- ExternalOperation and reminder occurrence ownership;
- schema/backfill/readiness/rollback sequencing;
- test and runtime cutover gates.

No source or schema is implemented. No migration is run. This document does not authorize code, test, database, production or deployment changes.

## 2. Approved architecture constraints

The design MUST preserve:
1. Separate per-user UserAuthorizationFence with monotonic authorization version.
2. G34 lifecycle remains a distinct state machine.
3. One generic ExternalOperation owns each external provider effect.
4. ReminderOccurrence owns schedule identity/revision and references the generic operation.
5. One canonical provider-effect lease/fence; no competing reminder lease.
6. Final authorization checks and durable ExternalOperation RUNNING marker commit atomically.
7. Telegram I/O occurs only after commit and outside database locks.
8. Close/revoke before RUNNING prevents dispatch; RUNNING first preserves in-flight evidence.
9. UNKNOWN is never blindly retried.
10. Payment UoW remains payment-scoped and gains explicit fence-first composition without hidden G34/product locks.
11. Readiness is genuinely read-only.
12. SQLite and PostgreSQL observable transitions must match.

## 3. Transaction capability decomposition

Avoid one unrestricted mega-UoW. Candidate capabilities:

### 3.1 UserAuthorizationFence capability
Owns:
- first-lock acquisition for a user;
- read current authorization_version and dispatch_blocked;
- compare-and-set version increment;
- atomic fence mutation with the domain transition that invalidates authorization.

Does not own:
- provider calls;
- payment amount/entitlement calculations;
- G34 procedure graph;
- reminder cadence calculations;
- AI provider accounting.

### 3.2 Operational dispatch capability
Composes:
- UserAuthorizationFence;
- optional G34 lifecycle context;
- generic ExternalOperation;
- reminder occurrence and optional task state;
- minimal audit/outbox evidence.

The composed transaction owns final authorization and ExternalOperation RUNNING marker. It commits before Telegram I/O.

### 3.3 Payment capability
Composes:
- UserAuthorizationFence first;
- payment_user_locks;
- payment intent/payment/subscription/chain rows;
- ExternalOperation for the exact provider effect;
- payment evidence/audit.

Must not acquire product-generation lock as a hidden side effect. Account close/payment precedence must use the same fence-first order.

### 3.4 AI accounting capability
Composes:
- UserAuthorizationFence first where authorization/dispatch/close is affected;
- AI period/accounting resource;
- ai_requests, confirmations, usage and project-owned global budget ledger;
- minimal evidence needed for in-flight/ambiguous billable operations.

Provider call remains outside transaction. Answer delivery remains separate from provider settlement.

### 3.5 Read-only capability
Exposes only SELECT/readiness operations. It cannot mutate fence, claim operation, write audit, settle quota or send provider requests. It must not be a writable UoW with a convention-only "read" label.

## 4. Transaction boundaries

| Transaction | Locks/resources | Commit payload | Network I/O |
|---|---|---|---|
| T-FENCE-CHANGE | UserAuthorizationFence first; consent/opt-in/close row(s) | incremented authorization_version + state transition + minimal audit | None |
| T-DISPATCH-AUTH | Fence → optional G34 context → ExternalOperation canonical lease/row → occurrence/task rows | exact auth snapshot + RUNNING marker + occurrence binding + audit | None |
| N-TELEGRAM | No DB transaction/locks | none | One Telegram request |
| T-OUTCOME | Fence only if required by terminal policy; exact ExternalOperation fence token; occurrence revision CAS | SUCCEEDED/definitive failure/UNKNOWN + minimal receipt + schedule update if revision still current + audit | None |
| T-RECONCILE | Evidence verifier output; ExternalOperation row/lease/fence; payment/reminder domain rows as applicable | evidence-backed terminal/review transition; no entitlement from reminder receipt | No provider call unless separate explicit query/reconciliation contract authorizes it |
| T-CLOSE-STEP | UserAuthorizationFence first → G34 lifecycle row → one domain resource → ExternalOperation | close-step checkpoint and correlated operation state | External call only between durable marker and outcome transactions |

No transaction spans a Telegram call. No transaction calls legacy storage helpers that open their own connection and commit.

## 5. SQLite and PostgreSQL implementation requirements

### 5.1 SQLite
- Explicit transaction begin/commit/rollback/close owned by one TransactionManager.
- Use an appropriate write-serialization strategy (e.g. BEGIN IMMEDIATE) for the fence-first transaction, but prove all writer paths use it consistently.
- Enforce foreign keys and required unique constraints on every connection.
- CAS updates must validate rowcount exactly.
- Avoid relying on process-local asyncio locks for cross-process safety.
- Verify crash/reopen behavior and rollback after every injected failure point.

### 5.2 PostgreSQL
- Explicit transaction boundaries on one connection.
- Row locks/CAS and unique constraints enforce the same identity and transition invariants.
- Use a single documented lock order; do not rely on advisory locks without mapping them into the same order.
- Test independent sessions for concurrent fence changes, claims, operation transitions and schedule revisions.
- Capture deadlock/serialization failures as controlled retry/reconciliation outcomes, not silent success.

### 5.3 Parity
Equivalent observable outcomes are required for:
- fence bootstrap and version increments;
- competing dispatch authorization;
- lease/fencing ownership;
- RUNNING marker and operation uniqueness;
- stale occurrence revision;
- UNKNOWN recovery;
- outcome commit failure;
- close/revoke precedence;
- rollback and restart recovery.

Passing SQLite tests alone is not PostgreSQL concurrency proof.

## 6. Schema and migration dependency groups

Physical table names/columns are intentionally not frozen here. They require a separate exact schema packet after G34 and legal dependencies are closed.

Candidate additive schema groups:

| Group | Logical contents | Depends on |
|---|---|---|
| S-FENCE | Per-user fence identity, authorization_version, blocked state, row version/timestamps | D-01/D-02/D-08/D-09, key/integrity design |
| S-EXTOP | Canonical generic ExternalOperation record, identity aliases, audit events, lease/fence, status/evidence | O150, G148, G34/O-113 retention policy |
| S-OCCURRENCE | Reminder occurrence ID, user/resource, schedule revision, due instant, cadence metadata, operation reference, domain projection | S-FENCE + S-EXTOP + R241 product decisions |
| S-AUTH-EVIDENCE | Minimal authorization version and lifecycle/context binding for dispatch marker | D-06, O-113, D-09 |
| S-READINESS | Migration version/readiness evidence, read-only status | D-08 and migration operator model |
| S-OUTBOX (conditional) | Notification/audit delivery projection if not already covered by approved generic outbox | G34-O4 and O-113 |

Do not create a second provider-effect journal. S-OCCURRENCE is a schedule projection only.

## 7. Migration phases and stop gates

### M0 — Preflight
- exact source/DDL inventory;
- live schema and backend identity only after explicit DB approval;
- backup/restore and rollback rehearsal;
- test DB identity/permissions;
- schema ownership and version baseline;
- no writes.

### M1 — Additive schema
- create additive structures/indexes only;
- no destructive rewrite;
- SQLite and PostgreSQL DDL parity;
- schema migration version recorded;
- startup path remains read-only with respect to migration unless a separate operator-approved migration process is chosen.

### M2 — Fence bootstrap
- establish deterministic initial fence version for existing users;
- define deleted/closed/legacy user behavior;
- verify concurrent bootstrap is idempotent;
- no user can dispatch without a current fence record;
- rollback plan preserves monotonicity and does not reset version.

### M3 — Generic ExternalOperation adapter
- identity aliases and key-version rotation;
- one canonical lease/fencing token;
- claim/RUNNING/terminal transitions;
- UNKNOWN and evidence-based reconciliation;
- append-only audit only within approved retention.

### M4 — Reminder occurrence projection
- stable occurrence identity and schedule_revision;
- map existing daily/task reminder rows without sending;
- establish operation references only when an operation is prepared;
- preserve user opt-in and existing cadence semantics;
- no duplicate delivery during shadow/read-only comparison.

### M5 — Dual-read / shadow verification
- compare legacy due candidates to new occurrence projection without provider sends;
- compare next_at and timezone semantics;
- detect missing/duplicate/orphan occurrences;
- shadow mode must not advance either schedule or send messages.

### M6 — Controlled runtime cutover
- requires passing tests and explicit source/runtime approval;
- one active dispatcher authority;
- no concurrent legacy and new worker sends;
- safe rollback/stop switch;
- production approval separate.

### M7 — Legacy cleanup
- only after stable observation and explicit approval;
- never delete old data or tables based solely on a successful shadow comparison.

## 8. Backfill and rollback safety

Backfill must:
- be idempotent and bounded;
- preserve existing user_reminders opt-in gate;
- preserve task due/repeat semantics unless owner approves a product change;
- avoid sending or advancing reminders;
- record deterministic source-to-occurrence mapping;
- quarantine ambiguous/duplicate legacy states instead of guessing;
- support dry-run counts and checksums;
- be restartable from checkpoints;
- prove no task reminder is orphaned and no occurrence maps to two active provider operations.

Rollback must:
- stop new dispatcher first;
- preserve all RUNNING/UNKNOWN/NEEDS_REVIEW operations;
- never blindly replay provider sends through the legacy worker;
- restore read path only after proving no in-flight operation is lost;
- retain migration evidence and audit per approved retention policy;
- not reset authorization_version or reuse a canonical operation identity.

## 9. Required acceptance and failure injection

- G252-A01: fence-first order enforced by the UoW API, not caller convention.
- G252-A02: no nested legacy get_db() helper.
- G252-A03: atomic fence mutation + consent/opt-in/close transition.
- G252-A04: atomic final authorization + ExternalOperation RUNNING marker.
- G252-A05: provider call occurs after transaction close.
- G252-A06: exact operation identity and one canonical lease under concurrent workers.
- G252-A07: stale authorization version rejected.
- G252-A08: stale occurrence/task revision rejected.
- G252-A09: success receipt + schedule CAS atomic.
- G252-A10: timeout/crash after RUNNING becomes UNKNOWN.
- G252-A11: no blind resend from UNKNOWN after process restart.
- G252-A12: close/revoke precedence under two sessions.
- G252-A13: account close vs delayed payment and auto-renew cancellation.
- G252-A14: SQLite/PostgreSQL parity and rollback.
- G252-A15: additive migration and idempotent bootstrap.
- G252-A16: backup/restore and deletion-ledger recovery.
- G252-A17: no accidental migration on ordinary startup.
- G252-A18: read-only readiness cannot mutate any domain state.
- G252-A19: shadow mode causes no Telegram call or schedule advancement.
- G252-A20: cutover/rollback leaves no duplicate active worker.

All tests are proposed. None were authored or run by G252.

## 10. Unresolved gates

- G34-O1..O5: OPEN.
- D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10: OPEN.
- O-113-01..10: OPEN.
- R241-D01..D07: OPEN.
- Global lock order: NOT PROVEN.
- Physical schema/migration: NOT APPROVED.
- Exact source/test/schema permission packets: NOT APPROVED.
- Production rollout: NOT APPROVED.

## 11. Non-actions

G252 is documentation-only:
- no source/test files changed or authored;
- no tests or compile run;
- no schema/migration/database/Neon operation;
- no Telegram/provider call;
- no GitHub Actions;
- no production configuration, restart or deployment;
- no merge or PR workflow operation.

## 12. Next safe step

G253 should be a source-free exact file/function delta map for the fence-first TransactionManager and current runtime writers. It should reconcile every legacy writer in G250 with the minimum adapter boundary and identify which owner decisions block each slice. Implementation begins only after separate explicit approvals for exact source, schema and test scopes.
