# G291 — WP01-D: remediation dependency sequence and approval gates

Дата: 2026-12-24  
Репозиторий: `golenkov011/anti-poverty-bot`  
Ветка: `integration/final-diagnostic-polling-postgres-2026-12-21`  
Исходный HEAD: `82206ccdc03502429e82747b5f6f60cfab291a2b` (G290)  
Тип работы: documentation-only; no implementation or test authorization.

## 0. Назначение

G291 превращает G290 invariant register I-01..I-10 в ограниченную dependency sequence. Он не переутверждает архитектуру, не выбирает открытые продуктовые/юридические решения и не разрешает исходный код, тесты, SQL/DDL, миграции, БД, provider API или production.

Нормативные основы:
- G262: `docs/generation-g262-integrated-fence-first-implementation-backlog-and-release-gates.md`, SHA `390d72331b3db6a6583cad6dfb10e13fd7b6f9dd`.
- G269: `docs/generation-g269-wp01-user-authorization-fence-transaction-manager-implementation-map.md`, SHA `c71cb553a726403a977c9a0ed058f1353d1c4cf3`.
- G282: `docs/generation-g282-cross-domain-transaction-capability-and-dispatch-seam-matrix.md`, SHA `0b6bbe9ed80a73877bf0c784d86899c1e52789ab`.
- G284: `docs/generation-g284-approved-o282-architecture-incorporation-and-implementation-dependency-map.md` (previously recorded commit `fdd3831a2600867fa679db36124d140c79c977f5`).
- G290: `docs/generation-g290-wp01-d-integrated-wait-for-graph-and-concurrency-acceptance-matrix.md`, SHA `da3a48f974b57d45e3d5576487e61f37fc99ab9f`.

## 1. Current foundation and exact boundary

### 1.1 Completed within previously approved narrow scopes

- WP01-A pure UserAuthorizationFence model and protocol surface exist.
- WP01-B1 DefaultTransactionManager and transaction lifecycle contract exist.
- WP01-C1 SQLite transaction-session adapter exists.
- WP01-C1-R1 corrected cleanup ownership.
- WP01-C1-T1 test file was authored under its exact approval; the authorized test command could not be executed because no local checkout/runtime was available. No pass result is claimed.
- G273 static review and later G277/G282–G290 documentation reconciled current contract/source gaps.

### 1.2 Not implemented or not proven

- No persistent SQLite/PostgreSQL adapters for UserAuthorizationFence, AI accounting, ReminderOccurrence or generic ExternalOperation are wired into the production runtime.
- TransactionManager currently composes payment/readiness only.
- Legacy `commercial_storage.py` paths still own their own connections and commits.
- AI admin reconciliation and privacy deletion retain the conditional Rq/Ac/U deadlock candidates from G290.
- Account deletion still bypasses payment lock P.
- Reminder worker remains read-check-send-advance and can recreate a deleted `user_reminders` row through `set_reminders(False)`.
- No shared runtime UoW composes fence + domain authorization + ExternalOperation invocation marker for AI/reminder/payment.
- Global lock order and PostgreSQL concurrency behavior are unproven.

## 2. Dependency order: mandatory gates first

| Stage | Required output | Must precede | Permission boundary |
|---|---|---|---|
| S0 — baseline/source closure | exact current fingerprints, complete caller/writer inventory, SQL resource map | any adapter or schema work | documentation/static review only |
| S1 — owner contract closure | G34 O1..O5; O203-06; reminder product choices; close/payment and deletion semantics; exact legacy quarantine policy | final transaction/lock contract | explicit owner decisions; no code permission |
| S2 — legal/retention/provider closure | O-113 and D-01/D-02/D-04/D-05/D-06/D-08/D-09/D-10 where applicable; provider refund/recurring evidence semantics | schema, persistence and recovery design | qualified legal/provider evidence; no code permission |
| S3 — transaction/composition contract | one fence-first order; domain-specific capability matrix; physical session ownership; caller-owned ExternalOperation methods; no nested UoW | concrete adapter implementation | separate exact architecture/source approval |
| S4 — schema and migration design | tables/keys/FKs/indexes/uniqueness, retention, versioning, migration/rollback, readiness | persistent adapter implementation | separate exact schema/DDL/migration approval |
| S5 — bounded implementation slices | one vertical slice at a time; legacy bypass closed for that slice | tests and isolated integration | separate exact source approval per file/scope |
| S6 — verification | unit/contract tests, SQLite behavior, PostgreSQL two-session concurrency, provider mocks/failure injection | release readiness | separate test-authoring and test-execution approvals |
| S7 — rollout/cutover | backup/restore, migration rehearsal, single-worker cutover, monitoring/rollback | production | separate explicit production/deployment approval |

A stage is not satisfied merely because its design document exists. Decisions and permissions are independent gates.

## 3. Work-package dependency graph

`WP-00 baseline/source closure`
→ `WP-01 owner/legal contract closure`
→ `WP01-D transaction composition contract`
→ `WP01-E reminder seam`, `WP01-F AI seam`, `WP01-G payment composition`
→ `WP01-H schema/adapter planning`
→ concrete backend adapters + one vertical slice at a time
→ isolated SQLite/PostgreSQL verification
→ release/cutover.

Cross-cutting G34 lifecycle work must be resolved before account-close orchestration and before any reminder/task lifecycle design assumes generation close semantics. WP01-H is planning only until exact schema permission is granted.

### 3.1 WP-00 — close the evidence baseline

Use G288–G290 as current evidence, but do not assume the inventory is globally complete. Remaining bounded closure:
1. refresh callsites and fingerprints on the exact branch immediately before implementation;
2. include diagnostic snapshot writers, all legacy AI aggregate helpers, all payment confirmation/refund/chain writers, all reminder setting/task writers, and startup backfills;
3. prove indirect callers and dynamic dispatch by read-only source scan;
4. map each SQL statement to its physical resource key, lock mode, transaction start/commit and isolation assumptions;
5. record every writer that bypasses F/P or commits independently.

Exit: one signed-off source-to-resource manifest with no unexplained writer in the chosen vertical slice. A repository-wide global proof is not implied by a bounded inventory.

### 3.2 WP-01 — close owner and legal contracts

Open decisions are prerequisites, not implementation tasks:

- **G34 O1..O5:** lifecycle state vocabulary/transitions; safe retry evidence; immutable versioned procedure graphs; separate notification worker; ambiguous legacy APPLIED quarantine.
- **O203-06:** exact AI quota accounting, monthly/user limits, reservation, settlement, failure, expiry and global project budget order.
- **D-06 / R241:** reminder revoke, timeout, UNKNOWN, timezone and user-visible schedule behavior.
- **D-04 / D-05 / O-113:** payment evidence retention; AI in-flight cost/timeout/revoke evidence and retention; audit and consent retention.
- **D-01 / D-02 / D-08 / D-09:** persistence identity, HMAC/key lifecycle, isolated test DB, backup/region/retention dependencies.
- **Provider semantics:** Telegram refund result/evidence, recurring chain identity, cancellation state and paid-through entitlement.
- **D-10 and remaining O-113:** deletion, legal hold, accounting retention and provider-side history boundary.

Exit: exact owner decisions and qualified legal/provider evidence recorded. No decision is inferred from a prior architecture approval.

### 3.3 WP01-D — freeze the cross-domain transaction contract

G290 defines current risks and acceptance scenarios. Before implementation, the contract must specify:

1. fence acquisition and monotonic version/block semantics for every close/revoke/dispatch path;
2. exact resource order for Payment, AI, Reminder, Task/Product and G34 lifecycle;
3. explicit AI request/confirmation/usage order resolving Rq/Ac/U candidate cycles;
4. account-close precedence relative to payment activation, recovery, cancellation and refund;
5. reminder stale-list behavior and the prohibition on recreating deleted settings;
6. exact session ownership for all capabilities and caller-owned ExternalOperation methods;
7. provider marker commit point and UNKNOWN recovery semantics;
8. the boundary between lifecycle state and authorization fence state.

Exit: one versioned transaction contract and one source-callsite-to-capability map. No SQL or code edits in this stage.

### 3.4 WP01-E — Reminder dispatch seam

Prerequisites: WP01-D, G34 decisions relevant to generation/task close, D-06/R241 reminder semantics, legal/retention decisions.

Required design:
- durable schedule revision and stable occurrence identity;
- stale occurrence invalidation on disable/revoke/task completion/reschedule;
- no independent provider-effect lease on ReminderOccurrence;
- one UoW containing F, consent, entitlement, task/generation revision, occurrence validation and ExternalOperation marker;
- no send after close/revoke wins; marker-first uncertain operation is reconciled, never blindly retried;
- `set_reminders(False)` behavior must not resurrect a row after privacy deletion.

Exit evidence: G290-REM-01..04 acceptance plan mapped to exact SQL rows and provider mock seam.

### 3.5 WP01-F — AI authorization/accounting seam

Prerequisites: WP01-D, O203-06, D-05, applicable O-113 retention, D-01/D-02 key/schema decisions.

Required design:
- all AI requests use one durable request lifecycle; aggregate-only legacy writers are either migrated or quarantined;
- fence + consent + entitlement + quota reservation + invocation marker are atomic before provider call;
- provider call never occurs inside an open DB transaction;
- deterministic Rq/Ac/U order shared by settlement, admin reconciliation, revoke and deletion;
- settlement and deletion have explicit winner semantics and no orphan confirmation rows;
- UNKNOWN provider outcomes remain reserved/UNKNOWN pending authoritative reconciliation.

Exit evidence: G290-AI-01..04 matrix plus invariant checks for request/usage totals.

### 3.6 WP01-G — Payment composition and account close

Prerequisites: WP01-D, G34 close handoff, provider refund/recurring semantics, D-04 and legal/accounting retention.

Required design:
- P has one owner: PaymentTransactionCapability;
- ExternalOperation caller-owned payment methods do not reacquire P;
- account close/deletion cannot update subscription/payment intent/confirmation outside approved F→P precedence;
- payment activation/recovery/refund/cancellation share exact charge/chain identity and a deterministic outcome relative to close;
- refund and subscription cancellation each use the generic ExternalOperation identity/lease as distinct effects, correlated by workflow_id where approved;
- delayed successful payment after close is reviewed/handled by approved precedence, not silently granted.

Exit evidence: G290-PAY-01..04 matrix and exact final-state assertions.

### 3.7 WP01-H — schema and adapter implementation planning

Prerequisites: WP01-D through WP01-G contracts, D-01/D-02/D-08/D-09, retention and key decisions.

Design only:
- dialect-specific SQL lock/CAS semantics for SQLite and PostgreSQL;
- constraints/indexes/foreign keys and identity uniqueness;
- migration version/readiness and operator-controlled migration;
- backup/restore and rollback;
- exact schema parity and safe coexistence with legacy storage;
- no ordinary-startup DDL or implicit migration.

No schema object or migration may be created under G291.

## 4. Invariant-to-work-package traceability

| G290 invariant | Required work packages | Mandatory proof before release |
|---|---|---|
| I-01 one authorization fence | WP01-D, WP01-E/F/G, WP-04 G34 close | every dispatch/close caller mapped; two-session marker-vs-close tests |
| I-02 one owner per lock | WP01-D, WP01-G, WP01-H | static callsite proof; no duplicate P acquisition; transaction ownership tests |
| I-03 one physical transaction | WP01-D, WP01-H, WP01-E/F/G | session identity assertion; no hidden commit/nested UoW; failure cleanup tests |
| I-04 canonical provider-effect lease | WP01-D, WP01-E/F/G | one ExternalOperation lease/fencing token; idempotent marker/reconcile tests |
| I-05 deterministic AI order/quota | WP-01 O203-06, WP01-F, WP01-H | Rq/Ac/U contention tests; usage ledger invariants; no aggregate-only bypass |
| I-06 payment close precedence | WP-01 G34/D-04/provider, WP01-G | activation/recovery/refund/delete two-session tests; final entitlement proof |
| I-07 no reminder resurrection | WP01-E, WP01-H | stale-list revoke test; no user_reminders/task_reminders recreation |
| I-08 task/generation lifecycle | G34 O1..O5, WP01-D, WP01-E, WP-07 | G/T mapping, CAS/version checks, task/generation concurrency tests |
| I-09 uncertain external result | WP01-D, WP01-E/F/G | injected timeout at every marker boundary; UNKNOWN never auto-claimed |
| I-10 privacy/retention | WP-01 legal, WP01-E/F/G/H, WP-08 | retention/deletion matrix, legal approval, audit/provider evidence controls |

## 5. Safe parallelism after prerequisite closure

Only after S1/S2 decisions are closed and WP01-D fixes the common transaction contract:
- payment provider evidence analysis and AI accounting policy detail may proceed as separate documentation tracks;
- SQLite and PostgreSQL adapter designs may be compared without creating schema;
- reminder schedule UX decisions can be finalized independently of payment ledger details, but not independently of G34 close/revoke semantics;
- test specifications can be refined as documentation.

Implementation of payment, AI, reminders and lifecycle may be split into bounded vertical slices, but all must use the same fence/transaction/ExternalOperation rules. Do not run old and new reminder dispatchers concurrently.

## 6. Permission register — unchanged

G291 grants no new permission.

| Activity | Current status |
|---|---|
| Documentation and static source review | permitted within existing scope |
| New source edits | not authorized by G291 |
| Test authoring | not authorized by G291 |
| Test execution / compile / lint / Actions | not authorized by G291; Actions quota restriction remains |
| SQL/DDL/schema/migrations | not authorized |
| Neon/DB operations | not authorized |
| Telegram/provider calls or live billing | not authorized |
| Infrlo/production config, restart, deployment | not authorized |
| Merge/PR retarget/close/workflow changes | not authorized |

Each implementation, test authoring, test execution, schema, DB, provider, production and rollout action requires its own exact approval. An approval of one slice does not transfer to adjacent files or phases.

## 7. Release and target-date statement

The 2027-01-02 launch target remains a project objective, not an acceptance criterion override. G291 does not claim that the date is achievable or that launch is ready. The current blockers are shared persistence/runtime composition, G34 lifecycle, payment-close handoff, AI invocation/accounting evidence, reminder dispatch recovery, legal/retention and independent PostgreSQL concurrency evidence.

If these gates cannot be closed in time, the correct status is "not ready" rather than shipping an unverified payment/privacy/concurrency path. Scope is not silently reduced.

## 8. WP01-D status

G290 and G291 provide a source-based risk graph, acceptance matrix and dependency-ordered remediation plan. WP01-D remains **not closed** until the cross-domain transaction contract, all applicable owner decisions and physical resource/session mapping are complete. No implementation permission follows from this document.
