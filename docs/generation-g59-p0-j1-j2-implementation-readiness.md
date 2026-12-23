# G59 — P0/J1/J2 implementation readiness and first safe code slice

Дата: 23.12.2026  
Ветка: integration/final-diagnostic-polling-postgres-2026-12-21  
Статус: static gap matrix; no runtime source or database changed.

## 1. Purpose

G59 maps the planned P0/J1/J2 implementation against current source artifacts and identifies the first safe implementation slice that does not assume owner decisions or cross a runtime/DB permission gate.

## 2. Current source baseline

| Area | Existing artifact/source | Current status | Missing |
|---|---|---|---|
| Immutable context | generation_models.py — UserDataContext | Pure frozen dataclass exists with user_id, generation_id, generation_no, consent_version, captured_at | No app caller captures/passes it |
| Generation record/state | generation_models.py | Pure model/state transitions exist | No persistence adapter/coordinator wiring |
| Generation repository | generation_repository.py | Backend-neutral lifecycle Protocol exists | No SQLite/PostgreSQL adapter |
| External operation model | external_operation.py | Pure lifecycle DTO/state model exists | No durable DB adapter |
| External operation repository | external_operation_repository.py | Persistence Protocol exists | No adapter or worker |
| External operation coordinator | external_operation_coordinator.py | Coordinator over injected dependencies exists | No durable integration |
| Core product storage | storage.py | Current user_id-only profile/progress APIs | No generation-scoped product repository |
| Commercial product storage | commercial_storage.py | Current user_id-only snapshots/plans/tasks/reminders/expense APIs | No context-bound UoW |
| Callers | bot.py, commercial.py, main.py | G12 direct caller map; 140 rows/156 calls | No context capture/propagation/final delivery fence |
| Ownership | G25 manifest | Provisional 37-entry ownership proposal | D-01–D-10 open; several review/blocked rows |
| Schema | G49 JSON draft | 25 tables/181 columns/9 named indexes | No live catalog comparison; 22 PK nullability parity risks |
| Readiness | G46 contract; tools/generation_profiler.py | Contract + read-only profiler source | No version registry or checker integration |
| Migration | G8, G22, G23, G51 | Design and static dependency plan | No migration runner, registry or recovery implementation |
| Acceptance tests | G57/G58; multiple test modules | Test specifications and test functions exist | Tests not run; adapters absent |

## 3. P0/J1/J2 gap matrix

| Component | Required contract | Existing implementation | Gap | Gate |
|---|---|---|---|---|
| Context capture | One UserDataContext per scenario | Model only | Factory/coordinator must capture exact active generation once | G34/D-07 |
| Context validation | Exact generation ID/no/consent version/state | validate_context_record exists for generation record | No shared product repository enforcement | G34 |
| Product UoW | One transaction bound to context | None | New Protocol and adapters | G34/D-07 |
| Profile repository | Context-required CRUD/UPSERT | storage.py uses user_id only | Replace active caller paths with composite predicates | D-07 |
| Progress repository | Context-required resume/save/delete | storage.py uses user_id only | Generation-scoped persistence and FSM binding | D-07 |
| Diagnostic finalization | Atomic profile/snapshot/plan/tasks/reminders/link/progress | commercial_storage.finalize_diagnostic is atomic by user_id only | Bind context, stable operation ID, generation fence | G34/D-07 |
| Snapshot history | Composite owner filters/retention | user_id-only | Scope list/trim/delivery to generation | D-07/D-08 |
| Plan/task repository | Composite owner joins and conflict targets | user_id/task_id/plan_id only | New key shapes, UoW and CAS | D-07 |
| Schedule events | Same-generation task relationship | task_id + user_id joins | Add generation key to both sides | D-07 |
| Task reminders | Generation-bound queue and task joins | task_id + user_id | Add occurrence identity, generation, lease/fence | D-06/D-07/D-10 |
| Product delivery | Final generation/consent fence | No universal fence demonstrated | Delivery gateway/coordinator | G34/D-03/D-10 |
| SQLite adapter | no-create, BEGIN IMMEDIATE, rollback, exact CAS | Design only | Concrete adapter and contract suite | D-08/test permission |
| PostgreSQL adapter | row mutex, locks, CAS, rollback | Design only | Concrete adapter and concurrency suite | D-08/test permission |
| Schema registry | immutable migration IDs/checksum | Not present | Registry/migration runner | owner approval |
| Schema readiness | read-only manifest comparison | G46 design + profiler tool | Checker integration, report codes, startup gate | owner approval |
| PK parity | explicit nullability and composite final keys | G49/G50 design only | 22-key preflight/remediation | D-07/D-08 |
| AI/payment/consent | Separate bounded contexts | Current code exists with mixed boundaries | Keep out of P0/J1/J2 code slice until decisions close | D-01..D-10 |

## 4. First safe code slice — proposal

The earliest code slice that can be built without changing the current bot runtime is a pure, backend-neutral product repository contract package:

1. New ProductRepository/ProductUnitOfWork Protocols requiring UserDataContext.
2. Typed product DTOs for diagnostic progress, financial snapshots, plan revision, plan-diagnostic link, action task and schedule event, reusing existing models where possible.
3. Typed errors for stale/closed generation, ownership mismatch, optimistic conflict, missing record and persistence unavailable.
4. Pure composite-key value objects/builders that accept a UserDataContext and local ID, never a bare user_id.
5. Fake UoW contract fixtures that inject failures and record intended query ownership predicates without SQL.
6. No imports from bot.py/commercial.py, no default DB path, no env lookup, no SQL, no network, no side effects.

This slice is safe only as an isolated, unused package. It does not activate generation mode and cannot be called by the existing bot until G34/D-07 and repository adapters are approved. Do not edit storage.py/commercial_storage.py or caller flows in this slice.

## 5. What must not be built yet

- No physical schema/migration/registry DDL.
- No SQLite/PostgreSQL adapter connected to a real DB.
- No backfill or legacy mapping.
- No generation_id column rollout.
- No change to payment, AI, consent, deletion, reminder send or refund behavior.
- No worker activation or feature flag that changes live behavior.
- No new production dependencies or paid services.

## 6. First implementation exit criteria

The isolated pure package may be considered complete only when:
- every product repository method requires UserDataContext;
- no method exposes user_id-only ownership APIs;
- all composite key DTOs are immutable and deterministic;
- domain errors distinguish stale context from missing data;
- fake UoW proves transaction contract at the interface boundary;
- no SQL, DB connection, env or network side effect exists;
- no existing bot module imports the package yet;
- source readback confirms exact branch and unchanged current runtime files.

Runtime adapter implementation remains blocked by G34/D-07/D-08 and explicit test permission.

## 7. Critical path / schedule implications

G46–G59 have produced design, source inventories, manifests, parity findings, caller mapping, journey order and test specifications. They do not constitute concrete generation isolation in the running bot.

The critical path to Jan 2 remains:
1. Owner decisions G34/D-01–D-10 (especially D-07 generation mapping, D-08 test DB, D-03 consent, D-05 AI and D-06 reminders).
2. Pure repository contract closure.
3. Concrete SQLite/PostgreSQL adapters and schema registry.
4. Generation lifecycle journals/coordinator/deletion replay.
5. Product journey migration J1→J2→J3/J4→J5.
6. AI/payment/consent boundary implementation.
7. Authorized tests, concurrency/crash tests, full regression.
8. Legal/payment/operational release gates and owner Go/No-Go.

The Jan 2 target is retained, but the currently open owner decisions and absent adapters make the date high-risk. No scope is removed to hide that risk.

## 8. Next step — G60

If continuing without owner approvals, implement only the isolated pure ProductRepository protocol/DTO slice from section 4, with no runtime imports or database code. If an owner decision becomes necessary, stop at that boundary rather than inventing a default.

## 9. Restrictions retained

No DB connection/read, DDL/DML, migration, tests, GitHub Actions, production/service changes, deployment, PR merge/retarget/close/Draft status change, billing changes or secrets access. No old Infrlo SQLite data migration. No agreed feature removal or deferral.
