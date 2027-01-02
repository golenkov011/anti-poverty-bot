# G117 — implementation sequence and critical-path dependency graph

**Дата:** 2026-12-23  
**Ветка:** integration/final-diagnostic-polling-postgres-2026-12-21  
**Статус:** PLANNING ONLY / OWNER AND LEGAL GATES PRESERVED / NO IMPLEMENTATION  
**Основание:** G110–G116, approved A2/B3, approved D-03 model C; G34 and remaining D decisions are not assumed approved.

## 1. Objective

G117 упорядочивает будущую реализацию generation-scoped financial history, consent evidence, legacy archive isolation и deletion lifecycle. План ориентирован на критический путь, а не на механическое увеличение числа документов.

Документ:
- отделяет независимые работы от зависимых;
- определяет последовательность по критическим зависимостям;
- показывает, где нужны решения владельца, правовая проверка, source/schema approvals, тестовое окно и production approval;
- фиксирует минимальные доказательства завершения каждого этапа;
- не сокращает функциональный scope ради даты релиза.

Это планирование, не разрешение на выполнение source/DDL/DB/test/production действий.

## 2. Scope boundaries

### Included in target
1. Exact generation-bound financial snapshot write/read.
2. Composed consent + generation + product history read.
3. B3 consent accepted/revoked evidence and effective-state projection.
4. A2 isolated legacy archive, no ordinary runtime access.
5. Minimal deletion receipt distinct from G34 deletion ledger receipt.
6. G34 versioned privacy-revoke/account-delete lifecycle integration.
7. SQLite/PostgreSQL contract and concurrency parity.
8. Readiness, migration receipt, rollback and operational recovery evidence.
9. User-facing behavior consistent with approved privacy wording.

### Explicitly not authorized
- source code changes beyond the two previously approved pure modules;
- new source files or adapter implementations;
- DDL/schema creation or migration;
- production or test database reads/writes;
- Infrlo/Neon configuration changes;
- tests, compile, GitHub Actions before the permitted window or without separate approval;
- production deployment, merge or PR workflow changes;
- legal conclusions or arbitrary retention periods.

## 3. Critical path overview

```text
G113/G114 legal facts + owner retention decisions
                  |
                  v
      Final purpose/field/retention contract
                  |
                  +------------------------------+
                  |                              |
                  v                              v
       G34 lifecycle owner review        Consent subject/key design
                  |                              |
                  +---------------+--------------+
                                  |
                                  v
                     Final schema/API contract
                                  |
                   +--------------+---------------+
                   |                              |
                   v                              v
        Consent event/projection          Generation snapshot
        repository + lifecycle fence      adapter + UoW
                   |                              |
                   +--------------+---------------+
                                  |
                                  v
                       Composed read authorization
                       + /financial_history caller
                                  |
                                  v
                     A2 archive isolation/migration
                                  |
                                  v
                   G34 revoke/account-delete workflow
                                  |
                                  v
                SQLite/PostgreSQL parity + concurrency
                                  |
                                  v
                 Readiness + migration + rollback evidence
                                  |
                                  v
              Separate production approval and rollout
```

Archive migration can be designed independently of consent event adapter implementation, but it cannot be executed before retention, schema and production data approvals. The final caller cutover requires both the consent/generation authorization path and generation-scoped snapshot adapter.

## 4. Workstream decomposition

### WS-A — legal and retention decisions

| Task | Output | Dependencies | Gate |
|---|---|---|---|
| A-01 Verify operator, user, jurisdiction, provider and data-location facts | verified fact sheet | actual operator/provider information | owner participation |
| A-02 Obtain qualified legal review for R1–R6 | written legal conclusions | A-01 | legal review |
| A-03 Decide purpose/necessity per field | completed G114 field matrix | A-02 | owner sign-off |
| A-04 Decide trigger/duration/exceptions per category | final retention register | A-02/A-03 | owner sign-off |
| A-05 Decide subject_ref, key/unlink and deletion receipt necessity | privacy/security contract | A-02/A-03 | legal + owner |
| A-06 Approve user-facing privacy wording | reviewed notice/UX wording | A-02–A-05 | legal + owner |

**Critical-path output:** retention and data-minimization contract. Without it, final schema for archive/events/receipt and purge behavior remains blocked.

### WS-B — lifecycle semantics (G34 and D decisions)

| Task | Output | Dependencies | Gate |
|---|---|---|---|
| B-01 Resolve G34 aggregate state vocabulary | owner decision record | G34 review packet | explicit owner approval |
| B-02 Resolve G34 procedure graphs and skip rules | immutable procedure decision | B-01 | explicit owner approval |
| B-03 Resolve notification outbox boundary and recovery | delivery/recovery contract | B-01/B-02 | explicit owner approval |
| B-04 Resolve legacy APPLIED migration treatment | quarantine/review policy | B-01 | explicit owner approval |
| B-05 Close remaining D-01–D-10 decisions by scope | decision register | relevant packets | explicit owner approval |
| B-06 Reconcile G34 with B3 receipt and legal retention | lifecycle/evidence integration contract | A-02–A-05, B-01–B-05 | owner + legal |

**Critical-path output:** approved close/revoke/account-delete state machine and procedure version contract.

### WS-C — schema and application contracts

| Task | Output | Dependencies | Gate |
|---|---|---|---|
| C-01 Final entity/field contract for ConsentEvent/Projection | versioned schema spec | WS-A, WS-B | schema approval |
| C-02 Final generation snapshot ownership constraints | schema/API spec | D-03 + G116 | schema approval |
| C-03 Final A2 archive layout/access boundary | archive schema and access model | A-02–A-05 | schema/security approval |
| C-04 Final deletion receipt contract | minimal receipt schema | A-02–A-05, B-06 | schema approval |
| C-05 Define composed read/write UoW and ports | API/transaction contract | C-01/C-02, B-06 | source/API approval |
| C-06 Define readiness and migration receipt semantics | release/readiness contract | C-01–C-05 | architecture approval |

**Critical-path output:** one internally consistent schema/API contract; no physical schema yet.

### WS-D — implementation (future; not currently authorized)

| Task | Output | Dependencies | Gate |
|---|---|---|---|
| D-01 Implement consent event repository and projection | backend adapters | C-01/C-05 | source approval |
| D-02 Implement generation snapshot adapter | SQLite/Postgres adapters | C-02/C-05 | source approval |
| D-03 Implement composed read authorization | use case/service | D-01/D-02 | source approval |
| D-04 Migrate diagnostic and history callers | bot caller integration | D-03 | source approval |
| D-05 Implement archive maintenance capability | isolated archive adapter | C-03 | source + schema approval |
| D-06 Implement receipt and lifecycle coordinator integration | G34 application layer | C-04, B-06 | source approval |
| D-07 Implement retention expiry and deletion worker | bounded idempotent worker | A-04, D-05/D-06 | source approval |
| D-08 Integrate external provider/backup boundaries | provider-specific workflows | A-01/A-02, D-06/D-07 | provider/legal approval |

No D task is authorized by G117.

### WS-E — verification (future; timing restrictions apply)

| Task | Output | Dependencies | Gate |
|---|---|---|---|
| E-01 Pure contract/unit tests | deterministic test report | WS-D relevant modules | test approval |
| E-02 SQLite adapter tests | SQLite contract evidence | D-01–D-07 | test approval |
| E-03 PostgreSQL adapter tests | PostgreSQL contract evidence | D-01–D-07 | test approval |
| E-04 Concurrency/race tests | revoke/read, sequence, lease evidence | D-03/D-06 | test approval |
| E-05 Migration rehearsal on approved non-production target | migration receipt + rollback proof | schema + D-05 | explicit test DB approval |
| E-06 Security/privacy review | access and deletion findings | WS-D | review approval |
| E-07 Readiness and acceptance report | release gate evidence | E-01–E-06 | owner review |

No tests, compile, Actions or database operations were run for G117.

### WS-F — rollout

| Task | Output | Dependencies | Gate |
|---|---|---|---|
| F-01 Approve rollout window and backup/restore plan | release plan | E-07 | owner approval |
| F-02 Approve production schema/data migration | migration authorization | F-01 | explicit production approval |
| F-03 Execute additive migration and reconcile archive | signed migration receipt | F-02 | production action |
| F-04 Cut over callers under readiness gate | enabled new history path | F-03 | deployment approval |
| F-05 Verify postconditions and monitor | release evidence | F-04 | owner review |
| F-06 Retire legacy path only after evidence | deprecation record | F-05 and rollback window | separate approval |

## 5. Parallelization opportunities

The following documentation/review tasks can progress independently, provided they do not mutate systems:

1. Legal fact collection and provider inventory (WS-A).
2. G34 owner review and remaining D-decision packets (WS-B).
3. Static callsite inventory refresh and test-case refinement (WS-C/WS-E design).
4. Independent review of A2 archive isolation versus B3 evidence lifecycle.
5. User-facing UX copy draft, clearly marked not legally approved.

The following cannot safely be parallelized into implementation before their dependencies:
- consent event writes before subject/key/retention contract;
- archive copy/purge before retention policy and production approval;
- /financial_history cutover before composed read and generation adapter exist;
- deletion receipt before G34 outcome semantics and legal necessity are decided;
- production rollout before parity, rollback and readiness evidence.

## 6. Critical blockers and their release impact

| Blocker | Current state | Blocks |
|---|---|---|
| Legal basis and operator/provider facts | pending | all final retention/schema choices |
| Exact retention triggers/durations | pending | archive/events/receipt expiry and purge |
| Subject reference/key lifecycle | pending | consent events, unlink and deletion |
| G34 owner approval | pending | revoke/account-delete lifecycle implementation |
| Remaining D-01–D-10 decisions | not all approved | related generation/lifecycle implementation |
| Source/schema approval | not granted | implementation and DDL |
| Test/Actions timing and approval | restricted | verification |
| Production DB approval | not granted | archive migration and production schema |
| Deployment/merge approval | not granted | production cutover |

Deadline pressure does not remove any of these blockers. The scope is not reduced to claim an on-time release.

## 7. Definition of done by stage

A stage is complete only when its output is available and reviewed:

- **Legal/retention:** written conclusions, exact category matrix, approved trigger/duration/exceptions, provider treatment and owner sign-off.
- **Lifecycle:** approved G34 state machine/procedures, D decision register and immutable procedure versions.
- **Schema/API:** exact fields, constraints, ownership, access control, UoW boundaries, migration and rollback.
- **Implementation:** exact source diff, caller migration, no legacy fallback, source SHA recorded.
- **Verification:** SQLite/PostgreSQL parity, concurrency, failure/recovery, privacy, retention and rollback evidence.
- **Rollout:** separate production authorization, migration receipt, readiness pass and monitored postconditions.

A document or Protocol alone is not implementation completion.

## 8. Suggested critical-path execution order

1. Close WS-A legal/retention facts and WS-B lifecycle decisions in parallel.
2. Reconcile results into final schema/API contract (WS-C).
3. Obtain explicit source/schema approval before implementation (WS-D).
4. Implement consent and generation repositories, then composed read and caller migration.
5. Implement archive isolation and G34 deletion workflow.
6. Verify SQLite/PostgreSQL parity and concurrency within the authorized test window.
7. Rehearse migration and rollback on an explicitly approved non-production target.
8. Obtain separate production migration and deployment approvals.
9. Roll out incrementally and close acceptance criteria with evidence.

## 9. Current project status after G117

| Area | Status |
|---|---|
| A2/B3 architectural choice | APPROVED |
| D-03 model C | APPROVED |
| G112 schema/migration matrix | DOCUMENTED |
| G113 legal review worksheet | DOCUMENTED; legal answers pending |
| G114 retention decision matrix | DOCUMENTED; durations pending |
| G115 source gap audit | DOCUMENTED; critical gaps remain open |
| G116 field/caller/acceptance traceability | DOCUMENTED |
| G34 lifecycle design | owner review pending |
| Source implementation | not authorized |
| DDL/DB migration | not authorized |
| Tests/Actions | not run; existing restrictions remain |
| Production rollout | not authorized |

## 10. Next safe step

Continue with G118: refresh the complete repository caller inventory and map every user_id-only product/consent persistence call that must migrate, including callers beyond `/financial_history`. This remains read-only. Before any implementation, compare current source SHAs and confirm all callers, not just the previously known ones.

## 11. Execution record

- G117 created as a planning/dependency document only.
- No feature scope removed or deferred; all identified requirements remain in the target.
- No source code, SQL/DDL, schema, DB, production data, Neon, Infrlo, Telegram API, compile, tests, GitHub Actions, deployment, merge or PR workflow was changed or run.
- Existing explicit approval and timing restrictions remain in force.
