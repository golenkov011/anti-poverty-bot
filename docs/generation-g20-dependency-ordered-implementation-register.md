# G20 — Generation Foundation: dependency-ordered implementation register

Дата: 23.12.2026
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21
Статус: consolidated implementation register from G0–G19. This document orders work; it does not authorize DB, runtime, production or release actions.

## 1. Verified baseline

G0–G1: pure generation models and backend-neutral generation repository contracts.
G2–G4: SQLite/PostgreSQL adapter, coordinator and concurrency designs.
G5: durable operation journal/recovery design.
G6–G14: product integration, tests, migration, readiness, function/table/callsite and external-side-effect maps.
G15: pure external-operation lifecycle model.
G16: external-operation Repository/UoW contracts and immutable lease/audit/outbox DTOs.
G17: external-operation coordinator with PRODUCT/PAYMENT/OPERATIONAL scope fences.
G18: static AI/reminder integration map.
G19: static diagnosis/profile/plans/tasks/paid financial flows map.

All G0–G19 artifacts are design/pure-code/static-audit scope. Concrete SQLite/PostgreSQL adapters, production schema, generation-scoped product storage, journal workers, provider integrations and full runtime proof remain outstanding. Test functions were added in several packages but have not been executed.

## 2. Dependency-ordered implementation sequence

### Phase A — pure domain and repository contract closure
A1. Freeze generation and external-operation state machines, identity/fingerprint rules and typed error taxonomy.
A2. Add common contract fixtures, deterministic clock/ID factories and synthetic provider fakes.
A3. Make every repository protocol explicit about lock ownership, CAS rowcounts, audit atomicity, unique keys, bounded scans and schema readiness.
A4. Add contract checks for immutable identity, operation/audit consistency and PRODUCT/PAYMENT lock separation.
Exit: all pure tests can run offline and contract semantics are internally consistent. No DB source required.

### Phase B — persistence adapter implementation
B1. Implement SQLite adapter with explicit connection factory, no-create/read-only schema check, BEGIN IMMEDIATE write UoW and exact CAS.
B2. Implement PostgreSQL adapter with injected psycopg factory, READ COMMITTED, persistent per-user mutex row, explicit row locks and exact CAS.
B3. Add disposable SQLite test DB contract suite; do not touch production SQLite file.
B4. Add isolated Neon/test-branch identity validation and PostgreSQL independent-connection concurrency suite only after D-08 and explicit test permission.
B5. Prove parity across both adapters, rollback on partial audit/outbox failure and stale-fence rejection.
Exit: backend contracts and real concurrency tests pass in isolated environments. Production remains inactive.

### Phase C — durable operation journal and recovery
C1. Implement operation, step, audit and outbox persistence with unique identities and append-only semantics.
C2. Implement leases, monotonic fencing, expiry-to-UNKNOWN and bounded reconciliation queues.
C3. Implement coordinator/close saga using the exact lock order and immutable context.
C4. Implement startup recovery gate and deletion-ledger replay before product workers.
C5. Implement notification outbox sender separately from business completion.
Exit: crash-window, retry, lease race, restore/replay and audit tests pass; no unresolved destructive lifecycle ambiguity.

### Phase D — generation-aware product data
D1. Complete table ownership manifest and exact CRUD/JOIN/UPSERT/delete/worker callsite coverage.
D2. Finalize legacy mapping/quarantine policy (D-07).
D3. Expand schema parent-first with generation composite keys/FKs for profile/progress/snapshots/plans/tasks/history/reminders/expense records.
D4. Backfill only after read-only source profile and explicit DB identity permission; quarantine ambiguous rows.
D5. Implement generation-aware repositories and dual-read parity checks.
D6. Propagate immutable context through diagnostic FSM, plan/task commands, expense FSM, debt/savings FSM and all data-bearing response delivery.
D7. Add final generation fences to every worker/provider result and user-facing response.
Exit: no user_id-only product writer/read path remains in the covered product scope; cross-generation isolation and deletion tests pass.

### Phase E — AI, reminders and external boundaries
E1. Correlate existing AI reservation request ID with external operation ID without double-counting quota/cost.
E2. Pass request correlation to provider only where explicitly supported; otherwise unknown outcomes require reconciliation/review.
E3. Keep prompt/profile/answer out of generic journal and audit.
E4. Generation-bind reminder queue occurrences and deterministic operation identity.
E5. Implement pre-send claim, post-send reconciliation and task schedule advancement under exact lease.
E6. Close D-05 and D-06 before live AI/reminder integration.
Exit: no blind retry after uncertain provider/Telegram outcome; revoke/close behavior follows approved in-flight policy.

### Phase F — legal, operational and release proof
F1. Close D-01/D-02/D-03/D-04/D-09/D-10.
F2. Verify retention, consent evidence, payment boundary, deletion ledger, key recovery, backup/restore and tax/consumer/legal model.
F3. Full SQLite/PostgreSQL regression, end-to-end flows, concurrency and crash injection.
F4. Operational monitoring, safe logs, support, rollback and backup restore rehearsal.
F5. Produce signed release evidence and owner Go/No-Go.
Exit: every agreed acceptance criterion passes, no known critical defects, all mandatory legal/payment/privacy/operational gates closed.

## 3. Work that can continue without owner decisions or live DB

Safe before D-01–D-10 are closed:
- pure domain model hardening and deterministic serialization/fingerprint tests;
- repository protocol refinement and fake UoW contract fixtures;
- synthetic race/state-machine tests that do not execute app runtime or external calls;
- static source audits and machine-readable manifest coverage;
- provider capability documentation based on official provider contracts supplied/verified separately;
- migration dry-run format and quarantine report fixtures using synthetic data;
- documentation of retention, deletion, key lifecycle and operational decisions;
- static validation/readback of code and docs through GitHub.

Not safe without specific gates:
- live DB profiling or DDL/migrations/backfill;
- creating or changing production/Neon/Infrlo environments;
- running runtime tests/Actions before permission window;
- activating generation-aware workers or external operations;
- changing payment retention/checkout/refund behavior;
- creating real HMAC keys or changing key custody;
- enabling real AI/Telegram send/retry behavior;
- destructive deletion or restore replay on real data.

## 4. Owner decision register (unchanged; no defaults assumed)

| ID | Required owner decision | Blocks |
|---|---|---|
| D-01 | deletion ledger provider, region and independent failure domain | deletion durability and restore replay |
| D-02 | HMAC/integrity key custody, versioning, rotation and recovery | tombstone authenticity and reference hashing |
| D-03 | consent evidence lifecycle, retention, access and audit rights | generation activation/revoke proof and legal retention |
| D-04 | payment retention and pending checkout treatment | safe separation of product deletion from charge/refund/recovery |
| D-05 | AI in-flight request, provider timeout, data retention and cost policy | AI provider lifecycle and revoke behavior |
| D-06 | Telegram reminder unknown-send and in-flight revoke policy | safe reminder retries and privacy race semantics |
| D-07 | deterministic legacy mapping versus quarantine | data backfill and generation assignment |
| D-08 | exact isolated test DB identity and permission | live DB profiling, adapters and concurrency validation |
| D-09 | backup/restore owner, access, replay ordering and recovery proof | no-resurrection guarantee |
| D-10 | legal, tax, consumer and operator/data-controller review | final consent, paid terms, refunds and commercial release |

Decisions must be explicit. Engineering must not substitute assumptions or hidden defaults.

## 5. Release dependency gates

- No production schema or production branch activation before Phases A–D and explicit owner approval.
- No worker starts before schema/journal readiness, key availability and deletion-ledger replay gates.
- No live AI send before D-02/D-03/D-05 and exact provider behavior review.
- No live reminder send lifecycle before D-02/D-03/D-06/D-07 and generation-aware queue migration.
- No destructive revoke/delete release before D-01/D-02/D-03/D-07/D-09.
- No real payments/commercial launch before D-04/D-10 and payment/legal reconciliation evidence.
- No release claim based solely on code presence or static readback.

## 6. Current branch and operational state

- Branch: integration/final-diagnostic-polling-postgres-2026-12-21.
- PR #8 remains open, Draft and unmerged; its stacked merge topology is unchanged.
- No PR merge/retarget/close/draft-state changes.
- No production, Neon, Infrlo, DB, DDL, secrets, Telegram/AI API, payment settings or deployment changed.
- Runtime tests and GitHub Actions were not run.

## 7. Next implementation slice

G21: continue safe Phase A work by adding a unified contract test harness for fake UoWs, audit atomicity expectations, scope lock ordering and stale-fence behavior. This remains pure/synthetic; do not execute tests until the existing permission gate allows it.
